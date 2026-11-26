#!/usr/bin/env bash
# Opens Grove: starts its local server if it is not already running, then opens
# an app window. This is what the "Grove" menu entry runs.
set -euo pipefail

HERE="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
DATA="${GROVE_DATA:-${XDG_DATA_HOME:-$HOME/.local/share}/grove}"

if [[ ! -f "$HERE/web/vendor/three/build/three.module.js" ]]; then
  msg="Grove is not set up yet. Run install.sh in $HERE first."
  command -v notify-send >/dev/null && notify-send "Grove" "$msg"
  echo "$msg" >&2
  exit 1
fi

running_port() {
  python3 - "$DATA/server.json" <<'PY' 2>/dev/null
import json, sys, urllib.request
port = json.load(open(sys.argv[1]))["port"]
urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1)
print(port)
PY
}

port="$(running_port || true)"
if [[ -z "$port" ]]; then
  mkdir -p "$DATA"
  rm -f "$DATA/server.json"
  (cd "$HERE" && nohup python3 -m grove >"$DATA/server.log" 2>&1 &)
  for _ in $(seq 1 60); do
    sleep 0.1
    port="$(running_port || true)"
    [[ -n "$port" ]] && break
  done
fi
[[ -n "$port" ]] || { echo "Grove did not start; see $DATA/server.log" >&2; exit 1; }

url="http://127.0.0.1:$port/"
[[ "${GROVE_NO_BROWSER:-}" == 1 ]] && { echo "$url"; exit 0; }
for browser in chromium chromium-browser google-chrome google-chrome-stable brave-browser microsoft-edge; do
  if command -v "$browser" >/dev/null; then
    nohup "$browser" --app="$url" --class=Grove >/dev/null 2>&1 &
    exit 0
  fi
done
xdg-open "$url" >/dev/null 2>&1 &
