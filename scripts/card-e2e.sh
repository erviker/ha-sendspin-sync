#!/usr/bin/env bash
# Headless browser end-to-end test of the calibration wizard (no speakers, no mic).
#   scripts/card-e2e.sh [musical|soft|noise]
# Needs chromium (CHROMIUM=...) and PYTHON with numpy for musical/soft.
set -euo pipefail
SIGNAL="${1:-musical}"
EXTRA="${2:-}"   # e.g. move=1
REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'kill $SERVER 2>/dev/null || true; rm -rf "$WORK"' EXIT
cp "$REPO/tests/browser/index.html" "$REPO/tests/browser/server.py" "$WORK/"
cp -r "$REPO/custom_components/sendspin_sync/frontend" "$WORK/frontend"
"${PYTHON:-python3}" -c "import sys; sys.path.insert(0, '$REPO/custom_components/sendspin_sync'); from core import signals; open('$WORK/signal.wav','wb').write(signals.render_short('$SIGNAL', 60))"
(cd "$WORK" && python3 server.py) & SERVER=$!
sleep 1
"${CHROMIUM:-chromium}" --headless --disable-gpu --no-sandbox --autoplay-policy=no-user-gesture-required \
  --dump-dom "http://127.0.0.1:18788/index.html?signal=$SIGNAL&$EXTRA" 2>/dev/null \
  | sed -n '/<pre id="out">/,/<\/pre>/p' | sed 's/&quot;/"/g;s/&lt;/</g;s/&gt;/>/g;s/&amp;/\&/g' \
  | python3 -c '
import sys, json, re
text = sys.stdin.read()
body = re.sub(r"</?pre[^>]*>", "", text.split("<pre id=\"out\">", 1)[-1])
r = json.loads(body.split("</pre>")[0])
print(json.dumps({k: r.get(k) for k in ("stopsBeforeFinish", "errors", "message", "qa", "qb", "qc", "blocked")}), json.dumps((r.get("summary") or {}).get("proposal")))
ok = not r.get("errors") and not r.get("stopsBeforeFinish") and (r.get("summary") or {}).get("proposal", {}).get("tB") in (61, 62, 63)
sys.exit(0 if ok else 1)
'
