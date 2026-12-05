#!/usr/bin/env bash
# Install a tagged release on a production Home Assistant OS host over SSH.
# (HACS only installs from GitHub; until the repo is published there, use this.)
#
#   scripts/release-prod.sh v0.2.0             copy the tag + config check (no restart)
#   scripts/release-prod.sh v0.2.0 --restart   copy + check + ONE core restart now
#
# Environment: HA_HOST (e.g. root@homeassistant.local), HA_SSH_PORT (22222 for the
# SSH add-on/host), HA_SSH_KEY, HA_CONFIG_DIR (default /mnt/data/supervisor/homeassistant).
set -euo pipefail
TAG="${1:?usage: $0 <tag> [--restart]}"
RESTART="${2:-}"
HOST="${HA_HOST:?set HA_HOST}"
PORT="${HA_SSH_PORT:-22222}"
KEY="${HA_SSH_KEY:-$HOME/.ssh/id_ed25519}"
CONFIG="${HA_CONFIG_DIR:-/mnt/data/supervisor/homeassistant}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
SSH=(ssh -i "$KEY" -p "$PORT" -o BatchMode=yes "$HOST")

cd "$REPO"
git rev-parse -q --verify "refs/tags/$TAG" >/dev/null || { echo "no tag $TAG" >&2; exit 1; }
version=$(git show "$TAG:custom_components/sendspin_sync/manifest.json" | python3 -c 'import sys,json; print(json.load(sys.stdin)["version"])')
[ "v$version" = "$TAG" ] || { echo "manifest version $version does not match $TAG" >&2; exit 1; }

# upload next to the live copy, then swap, so a failed upload changes nothing
git archive "$TAG" custom_components/sendspin_sync | "${SSH[@]}" "
  set -e
  rm -rf /tmp/sss-release && mkdir -p /tmp/sss-release && tar -x -C /tmp/sss-release
  rm -rf '$CONFIG/custom_components/sendspin_sync.old'
  [ -d '$CONFIG/custom_components/sendspin_sync' ] && mv '$CONFIG/custom_components/sendspin_sync' '$CONFIG/custom_components/sendspin_sync.old'
  mkdir -p '$CONFIG/custom_components'
  mv /tmp/sss-release/custom_components/sendspin_sync '$CONFIG/custom_components/sendspin_sync'
  rm -rf /tmp/sss-release '$CONFIG/custom_components/sendspin_sync.old'
"
"${SSH[@]}" "docker exec hassio_cli ha core check"
echo "$TAG installed. It takes effect at the next Home Assistant restart."
if [ "$RESTART" = "--restart" ]; then
  "${SSH[@]}" "docker exec hassio_cli ha core restart"
  echo "Home Assistant restarted."
else
  echo "Restart once, at night: $0 $TAG --restart"
fi
