#!/usr/bin/env bash
# blyg-agora — one-shot verification (tests + demo + output checks).
# Run from the repo root:  bash verify.sh
# Exits non-zero on the first failing stage. No network, no LLM, no API keys.
set -euo pipefail

echo "== blyg-agora verify =="
python3 - <<'EOF'
import sys
if sys.version_info < (3, 10):
    sys.exit("python 3.10+ required, found %s" % sys.version)
print("python ok:", "%d.%d.%d" % sys.version_info[:3])
EOF

echo "-- stage 1: byte-compile all sources --"
python3 -m compileall -q grove grove.py tests
echo "   compile ok"

echo "-- stage 2: unit tests (stdlib unittest, no deps) --"
python3 -m unittest discover -s tests -v
echo "   tests ok"

echo "-- stage 3: LLM-less demo pipeline in a temp dir --"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
cp -r . "$TMP/repo"
cd "$TMP/repo"
python3 grove.py demo
for f in demo/site/index.html demo/site/data.js demo/blyg-out/blyg.json demo/blyg-out/feed.xml demo/state/state.json demo/state/ledger.json; do
  [ -f "$f" ] || { echo "MISSING OUTPUT: $f"; exit 1; }
done
echo "   demo outputs ok"

echo "-- stage 4: spec spot-checks on the published blyg --"
python3 - <<'EOF'
import json, re
from pathlib import Path

out = Path("demo/blyg-out")
m = json.loads((out / "blyg.json").read_text(encoding="utf-8"))
assert m["blyg"] == "0.3", m["blyg"]
assert m["level"] == 2 and m["items"] == "items/index.json" and m["feed"] == "feed.xml"

idx = json.loads((out / "items" / "index.json").read_text(encoding="utf-8"))
assert idx["items"] and isinstance(idx["items"][0], dict) and "created" in idx["items"][0]

item = json.loads((out / "items" / idx["items"][0]["id"] / (idx["items"][0]["id"] + ".json")).read_text(encoding="utf-8"))
assert item["blyg"] == "0.3" and item["kind"] == "thread"
assert item["content_hash"] == "sha256:" + __import__("hashlib").sha256(item["content_md"].encode()).hexdigest()
assert item["created"] and item["updated"]
pin = json.loads((out / "items" / item["id"] / "v1" / "v1.json").read_text(encoding="utf-8"))
assert pin["pinned"] is True and "changelog" not in pin and "page" not in pin

feed = (out / "feed.xml").read_text(encoding="utf-8")
for needle in ('xmlns:blyg="https://blygger.org/ns/0.1"', "<blyg:level>2</blyg:level>",
               "<blyg:manifest>", "<blyg:id>", "<blyg:item>", "blyg:%s:v1" % item["id"]):
    assert needle in feed, needle

html = Path("demo/site/index.html").read_text(encoding="utf-8")
assert "tab-map" in html and "window.GROVE_DATA" in Path("demo/site/data.js").read_text(encoding="utf-8")
print("   spec spot-checks ok (manifest/index/item/pin/feed/PWA)")
EOF

echo
echo "ALL GREEN — repo is submission-ready."
echo "Next: python3 grove.py init  # then edit config.json with your soils + LLM"
