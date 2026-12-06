#!/usr/bin/env bash
# Local development Home Assistant for sendspin_sync (never touches production).
#
#   scripts/dev.sh up [fake|real] [--lan]   start dev HA (default backend: fake MA)
#   scripts/dev.sh restart                  restart dev HA (seconds, affects nobody)
#   scripts/dev.sh down                     stop and remove the dev containers
#   scripts/dev.sh logs                     follow the dev HA log
#   scripts/dev.sh test-ha                  run tests/ha_harness in a throwaway HA container
#
# Dev HA: http://localhost:8123, user dev. Every `up` sets a new random password
# and prints it. localhost is a secure context, so the microphone works there.
# The port is bound to 127.0.0.1 only; `--lan` (or DEV_LAN=1) binds all
# interfaces, e.g. so a real Music Assistant elsewhere can fetch the test signal.
# Onboarding happens before the port is published.
#
# Environment: HA_VERSION, DEV_PORT, DEV_DIR (default .dev), DEV_PREFIX
# (container/network name prefix, default sss-dev).
set -euo pipefail

HA_VERSION="${HA_VERSION:-2026.11.3}"
IMAGE="ghcr.io/home-assistant/home-assistant:${HA_VERSION}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
DEV="${DEV_DIR:-$REPO/.dev}"
CONFIG="$DEV/ha-config"
PREFIX="${DEV_PREFIX:-sss-dev}"
NET="$PREFIX"
HA="$PREFIX-ha"
FAKE="$PREFIX-fake-ma"
PORT="${DEV_PORT:-8123}"
USER_NAME=dev
LAN="${DEV_LAN:-0}"

need_net() { docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null; }

start_fake() {
  docker rm -f "$FAKE" >/dev/null 2>&1 || true
  docker run -d --name "$FAKE" --network "$NET" \
    -v "$REPO/tests:/repo/tests:ro" --entrypoint python3 "$IMAGE" /repo/tests/dev_fake_ma.py --port 18095 >/dev/null
}

write_config() {
  mkdir -p "$CONFIG"
  [ -f "$CONFIG/configuration.yaml" ] && return 0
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
}

# stop gracefully first: HA writes pending .storage changes (config entries,
# onboarding) on shutdown, a kill would lose them
stop_ha() {
  docker stop -t 60 "$HA" >/dev/null 2>&1 || true
  docker rm -f "$HA" >/dev/null 2>&1 || true
}

# run_ha [publish]: the HA container, with the port published only when asked
run_ha() {
  local publish=()
  if [ "${1:-}" = publish ]; then
    local addr=127.0.0.1
    [ "$LAN" = 1 ] && addr=0.0.0.0
    publish=(-p "$addr:${PORT}:8123")
  fi
  stop_ha
  docker run -d --name "$HA" --network "$NET" "${publish[@]}" \
    -e TZ="$(timedatectl show -p Timezone --value 2>/dev/null || echo UTC)" \
    -v "$CONFIG:/config" \
    -v "$REPO/custom_components/sendspin_sync:/config/custom_components/sendspin_sync:ro" \
    "$IMAGE" >/dev/null
}

# wait from inside the container, so nothing needs a published port
wait_http() {
  for _ in $(seq 1 120); do
    docker exec "$HA" python3 -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8123/manifest.json", timeout=2)' \
      >/dev/null 2>&1 && return 0
    sleep 1
  done
  echo "dev HA did not come up" >&2
  exit 1
}

wait_host() {
  for _ in $(seq 1 60); do
    curl -s -o /dev/null "http://127.0.0.1:${PORT}/manifest.json" && return 0
    sleep 1
  done
  echo "dev HA is not reachable on port ${PORT}" >&2
  exit 1
}

new_password() { python3 -c 'import secrets; print(secrets.token_urlsafe(18))'; }

# set the dev user's password while HA is stopped (the auth script edits .storage)
set_password() {
  docker run --rm -e NEW_PASSWORD="$1" -v "$CONFIG:/config" --entrypoint sh "$IMAGE" -c \
    "python3 -m homeassistant --script auth -c /config change_password $USER_NAME \"\$NEW_PASSWORD\"" >/dev/null
}

# onboarding through docker exec, before the port is published
onboard() {
  local password="$1" fake_token=""
  if [ "$BACKEND" = fake ]; then
    fake_token=$(docker exec "$FAKE" python3 -c 'import sys; sys.path.insert(0, "/repo/tests"); from fake_ma import TOKEN; print(TOKEN)')
  fi
  docker exec -i -e DEV_USER="$USER_NAME" -e DEV_PASSWORD="$password" -e FAKE_TOKEN="$fake_token" \
    -e FAKE_URL="http://$FAKE:18095" "$HA" python3 - <<'PY'
import json, os, urllib.parse, urllib.request
base = "http://127.0.0.1:8123"
client = base + "/"

def post(path, body, token=None, form=False):
    data = urllib.parse.urlencode(body).encode() if form else json.dumps(body).encode()
    headers = {"content-type": "application/x-www-form-urlencoded" if form else "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    with urllib.request.urlopen(urllib.request.Request(base + path, data=data, headers=headers, method="POST")) as resp:
        text = resp.read()
    return json.loads(text) if text else {}

code = post("/api/onboarding/users", {"client_id": client, "name": "Dev", "username": os.environ["DEV_USER"],
                                       "password": os.environ["DEV_PASSWORD"], "language": "en"})["auth_code"]
token = post("/auth/token", {"grant_type": "authorization_code", "code": code, "client_id": client}, form=True)["access_token"]
for step in ("core_config", "analytics"):
    post(f"/api/onboarding/{step}", {}, token)
post("/api/onboarding/integration", {"client_id": client, "redirect_uri": client}, token)
if os.environ.get("FAKE_TOKEN"):
    # connect sendspin_sync to the fake MA with its fixed token
    f = post("/api/config/config_entries/flow", {"handler": "sendspin_sync"}, token)
    f = post(f"/api/config/config_entries/flow/{f['flow_id']}", {"url": os.environ["FAKE_URL"]}, token)
    if f.get("step_id") == "insecure":
        f = post(f"/api/config/config_entries/flow/{f['flow_id']}", {}, token)
    f = post(f"/api/config/config_entries/flow/{f['flow_id']}", {"next_step_id": "manual"}, token)
    f = post(f"/api/config/config_entries/flow/{f['flow_id']}", {"token": os.environ["FAKE_TOKEN"]}, token)
    print("sendspin_sync:", f.get("type"), f.get("title", f.get("errors")))
PY
  # HA writes .storage with a delay: wait until it is on disk before the restart
  local entry=""
  [ "$BACKEND" = fake ] && entry=sendspin_sync
  docker exec -e ENTRY="$entry" "$HA" sh -c '
    for _ in $(seq 1 60); do
      if grep -q "\"integration\"" /config/.storage/onboarding 2>/dev/null; then
        [ -z "$ENTRY" ] && exit 0
        grep -q "\"$ENTRY\"" /config/.storage/core.config_entries 2>/dev/null && exit 0
      fi
      sleep 1
    done
    echo "onboarding was not saved" >&2; exit 1'
  touch "$DEV/onboarded"
}

cmd="${1:-up}"
case "$cmd" in
  up)
    BACKEND="${2:-$(cat "$DEV/backend" 2>/dev/null || echo fake)}"
    [ "${3:-}" = "--lan" ] && LAN=1
    need_net
    if [ "$BACKEND" = fake ]; then start_fake; else docker rm -f "$FAKE" >/dev/null 2>&1 || true; fi
    write_config
    password="$(new_password)"
    if [ -f "$DEV/onboarded" ]; then
      stop_ha
      set_password "$password"
    else
      run_ha
      wait_http
      onboard "$password"
    fi
    run_ha publish
    wait_http
    wait_host
    echo "$BACKEND" > "$DEV/backend"
    bind=127.0.0.1
    [ "$LAN" = 1 ] && bind="0.0.0.0 (all interfaces)"
    echo "dev HA: http://localhost:${PORT}  (user $USER_NAME / $password, bound to $bind, backend: $BACKEND)"
    if [ "$BACKEND" = real ]; then
      echo "REAL Music Assistant: real speakers. Never start a test signal unless someone is present."
      [ "$LAN" = 1 ] || echo "Bound to localhost: a Music Assistant on another host cannot fetch the test signal (use --lan)."
    fi
    ;;
  restart)
    docker restart "$HA" >/dev/null && wait_http && echo "dev HA restarted"
    ;;
  down)
    stop_ha
    docker rm -f "$FAKE" >/dev/null 2>&1 || true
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
    sed -n '2,17p' "$0"
    exit 1
    ;;
esac
