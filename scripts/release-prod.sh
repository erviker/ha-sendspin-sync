#!/usr/bin/env bash
# Install a tagged release on a Home Assistant OS host over SSH, for setups that
# do not use HACS. With HACS, install and update the integration from HACS instead.
#
#   scripts/release-prod.sh v0.3.1             copy the tag + config check (no restart)
#   scripts/release-prod.sh v0.3.1 --restart   copy + check + ONE core restart now
#
# Environment (no defaults for your host, set them yourself):
#   HA_HOST        required, ssh target, e.g. root@homeassistant.local
#   HA_SSH_PORT    ssh port (default 22222, the Home Assistant OS host SSH port)
#   HA_SSH_KEY     optional identity file; without it ssh uses your agent/ssh config
#   HA_CONFIG_DIR  HA config dir on the host (default /mnt/data/supervisor/homeassistant)
set -euo pipefail
TAG="${1:?usage: $0 <tag> [--restart]}"
RESTART="${2:-}"
HOST="${HA_HOST:?set HA_HOST}"
PORT="${HA_SSH_PORT:-22222}"
CONFIG="${HA_CONFIG_DIR:-/mnt/data/supervisor/homeassistant}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
SSH=(ssh -p "$PORT" -o BatchMode=yes)
if [ -n "${HA_SSH_KEY:-}" ]; then SSH+=(-i "$HA_SSH_KEY"); fi
SSH+=("$HOST")

cd "$REPO"
git rev-parse -q --verify "refs/tags/$TAG" >/dev/null || { echo "no tag $TAG" >&2; exit 1; }
version=$(git show "$TAG:custom_components/sendspin_sync/manifest.json" | python3 -c 'import sys,json; print(json.load(sys.stdin)["version"])')
[ "v$version" = "$TAG" ] || { echo "manifest version $version does not match $TAG" >&2; exit 1; }

# only plain absolute paths: the value ends up in a remote shell command
if ! [[ "$CONFIG" =~ ^/[A-Za-z0-9._/-]+$ ]]; then
  echo "HA_CONFIG_DIR must be an absolute path of letters, digits and ._/- only" >&2
  exit 1
fi
CC="$CONFIG/custom_components"

# upload into a fresh temp dir next to the live copy, then swap, so a failed
# upload changes nothing; keep the previous copy until the config check passed
git archive "$TAG" custom_components/sendspin_sync | "${SSH[@]}" "
  set -e
  mkdir -p '$CC'
  tmp=\$(mktemp -d '$CONFIG/.sendspin-sync-release.XXXXXX')
  trap 'rm -rf \"\$tmp\"' EXIT
  tar -x -C \"\$tmp\"
  rm -rf '$CC/sendspin_sync.old'
  if [ -d '$CC/sendspin_sync' ]; then mv '$CC/sendspin_sync' '$CC/sendspin_sync.old'; fi
  mv \"\$tmp/custom_components/sendspin_sync\" '$CC/sendspin_sync'
"
if ! "${SSH[@]}" "docker exec hassio_cli ha core check"; then
  echo "Config check failed: restoring the previous version" >&2
  "${SSH[@]}" "
    set -e
    if [ -d '$CC/sendspin_sync.old' ]; then
      rm -rf '$CC/sendspin_sync'
      mv '$CC/sendspin_sync.old' '$CC/sendspin_sync'
    fi
  "
  exit 1
fi
"${SSH[@]}" "rm -rf '$CC/sendspin_sync.old'"
echo "$TAG installed. It takes effect at the next Home Assistant restart."
if [ "$RESTART" = "--restart" ]; then
  "${SSH[@]}" "docker exec hassio_cli ha core restart"
  echo "Home Assistant restarted."
else
  echo "Restart once when convenient: $0 $TAG --restart"
fi
