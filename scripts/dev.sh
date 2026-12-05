#!/usr/bin/env bash
# Local development Home Assistant for sendspin_sync (never touches production).
#
#   scripts/dev.sh up [fake|real]   start dev HA (default backend: fake MA)
#   scripts/dev.sh restart          restart dev HA (seconds, affects nobody)
#   scripts/dev.sh down             stop and remove the dev containers
#   scripts/dev.sh logs             follow the dev HA log
#   scripts/dev.sh test-ha          run tests/ha_harness in a throwaway HA container
#
# Dev HA: http://localhost:8123 (user dev / password dev-dev-dev). localhost is a
# secure context, so the microphone works in the desktop browser.
set -euo pipefail

HA_VERSION="${HA_VERSION:-2026.11.3}"
IMAGE="ghcr.io/home-assistant/home-assistant:${HA_VERSION}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
DEV="$REPO/.dev"
CONFIG="$DEV/ha-config"
NET=sss-dev
HA=sss-dev-ha
FAKE=sss-dev-fake-ma
PORT="${DEV_PORT:-8123}"
USER_NAME=dev
USER_PASS=dev-dev-dev

need_net() { docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null; }

start_fake() {
  docker rm -f "$FAKE" >/dev/null 2>&1 || true
  docker run -d --name "$FAKE" --network "$NET" \
    -v "$REPO/tests:/repo/tests:ro" --entrypoint python3 "$IMAGE" /repo/tests/dev_fake_ma.py --port 18095 >/dev/null
}

start_ha() {
  mkdir -p "$CONFIG"
  if [ ! -f "$CONFIG/configuration.yaml" ]; then
    cat > "$CONFIG/configuration.yaml" <<YAML
default_config:
logger:
  default: info
  logs:
    custom_components.sendspin_sync: debug
lovelace:
  dashboards:
    sendspin-dev:
      mode: yaml
      title: Sendspin dev
      icon: mdi:speaker-multiple
      show_in_sidebar: true
      filename: sendspin-dev.yaml
YAML
    cat > "$CONFIG/sendspin-dev.yaml" <<YAML
title: Sendspin dev
views:
  - title: Lydsynk
    cards:
      - type: custom:sendspin-sync-card
YAML
  fi
  local bind="127.0.0.1:${PORT}:8123"
  # the real MA must be able to fetch the test signal from this HA
  [ "${BACKEND}" = real ] && bind="0.0.0.0:${PORT}:8123"
  docker rm -f "$HA" >/dev/null 2>&1 || true
  docker run -d --name "$HA" --network "$NET" -p "$bind" \
    -e TZ="$(timedatectl show -p Timezone --value 2>/dev/null || echo UTC)" \
    -v "$CONFIG:/config" \
    -v "$REPO/custom_components/sendspin_sync:/config/custom_components/sendspin_sync:ro" \
    "$IMAGE" >/dev/null
  echo "$BACKEND" > "$DEV/backend"
}

wait_http() {
  for _ in $(seq 1 120); do
    curl -s -o /dev/null "http://127.0.0.1:${PORT}/manifest.json" && return 0
    sleep 1
  done
  echo "dev HA did not come up" >&2
  exit 1
}

onboard() {
  [ -f "$DEV/onboarded" ] && return 0
  local base="http://127.0.0.1:${PORT}" client="http://127.0.0.1:${PORT}/"
  local code token
  code=$(curl -sf -X POST "$base/api/onboarding/users" -H 'content-type: application/json' \
    -d "{\"client_id\":\"$client\",\"name\":\"Dev\",\"username\":\"$USER_NAME\",\"password\":\"$USER_PASS\",\"language\":\"en\"}" \
    | python3 -c 'import sys,json; print(json.load(sys.stdin)["auth_code"])')
  token=$(curl -sf -X POST "$base/auth/token" -d "grant_type=authorization_code&code=$code&client_id=$client" \
    | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])')
  for step in core_config analytics; do
    curl -sf -o /dev/null -X POST "$base/api/onboarding/$step" -H "Authorization: Bearer $token" -H 'content-type: application/json' -d '{}'
  done
  curl -sf -o /dev/null -X POST "$base/api/onboarding/integration" -H "Authorization: Bearer $token" \
    -H 'content-type: application/json' -d "{\"client_id\":\"$client\",\"redirect_uri\":\"$client\"}"
  if [ "$BACKEND" = fake ]; then
    # connect sendspin_sync to the fake MA with its fixed token
    local fake_token
    fake_token=$(docker exec "$FAKE" python3 -c 'import sys; sys.path.insert(0, "/repo/tests"); from fake_ma import TOKEN; print(TOKEN)')
    python3 - "$base" "$token" "$fake_token" <<'PY'
import json, sys, urllib.request
base, token, TOKEN = sys.argv[1:]
def post(path, body):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": "Bearer " + token, "content-type": "application/json"})
    return json.load(urllib.request.urlopen(req))
f = post("/api/config/config_entries/flow", {"handler": "sendspin_sync"})
f = post(f"/api/config/config_entries/flow/{f['flow_id']}", {"url": "http://sss-dev-fake-ma:18095"})
f = post(f"/api/config/config_entries/flow/{f['flow_id']}", {"next_step_id": "manual"})
f = post(f"/api/config/config_entries/flow/{f['flow_id']}", {"token": TOKEN})
print("sendspin_sync:", f.get("type"), f.get("title", f.get("errors")))
PY
  fi
  touch "$DEV/onboarded"
}

cmd="${1:-up}"
case "$cmd" in
  up)
    BACKEND="${2:-$(cat "$DEV/backend" 2>/dev/null || echo fake)}"
    need_net
    if [ "$BACKEND" = fake ]; then start_fake; else docker rm -f "$FAKE" >/dev/null 2>&1 || true; fi
    start_ha
    wait_http
    onboard
    echo "dev HA: http://localhost:${PORT}  (user $USER_NAME / $USER_PASS, backend: $BACKEND)"
    [ "$BACKEND" = real ] && echo "REAL Music Assistant: real speakers. Never start a test signal unless someone is present."
    ;;
  restart)
    docker restart "$HA" >/dev/null && wait_http && echo "dev HA restarted"
    ;;
  down)
    docker rm -f "$HA" "$FAKE" >/dev/null 2>&1 || true
    ;;
  logs)
    docker logs -f "$HA"
    ;;
  test-ha)
    docker run --rm -v "$REPO:/repo:ro" -w /tmp --entrypoint sh "$IMAGE" -c \
      'cp -r /repo /tmp/repo && cd /tmp/repo && find . -name __pycache__ -prune -exec rm -rf {} + && python3 tests/ha_harness/harness.py'
    ;;
  reset)
    docker rm -f "$HA" "$FAKE" >/dev/null 2>&1 || true
    # the config is written by root inside the container
    [ -d "$DEV" ] && docker run --rm -v "$DEV:/d" --entrypoint sh "$IMAGE" -c 'rm -rf /d/* /d/.[!.]*' || true
    rmdir "$DEV" 2>/dev/null || true
    ;;
  *)
    sed -n '2,12p' "$0"
    exit 1
    ;;
esac
