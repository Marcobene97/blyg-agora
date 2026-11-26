#!/usr/bin/env bash
# Grove installer for Linux. Safe to run more than once.
#
#   ./install.sh              set up Grove and add it to your applications menu
#   ./install.sh --uninstall  remove the menu entry and downloaded files (asks before deleting your data)
#
# What it does:
#   1. checks for Python 3.10 or newer (Grove's server uses only the standard library)
#   2. downloads three.js (the 3D library) from npm and checks it against a pinned hash
#   3. looks for a local model server, and offers to set up Ollama if there is none
#   4. adds "Grove" to your applications menu
set -euo pipefail

THREE_VERSION="0.187.0"
THREE_INTEGRITY="sha512-Qiu7R+Cmh8CstZsY1uJOSWnVlfo7ZtNLV7mF8Jltk3LB3AtDu9cRZlcnRKkAk8Y4z6KKw35z7Y7Urd7jWY8etA=="
DEFAULT_MODEL="${GROVE_MODEL:-llama3.1:8b}"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENDOR="$HERE/web/vendor/three"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DATA="${GROVE_DATA:-${XDG_DATA_HOME:-$HOME/.local/share}/grove}"
DESKTOP="$APPS/grove.desktop"

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
say() { printf '  %s\n' "$*"; }
fail() { printf '\n  \033[31m%s\033[0m\n\n' "$*" >&2; exit 1; }
ask() {  # ask "question" default(y|n); without a terminal the answer is always no
  local reply
  if [[ "${GROVE_YES:-}" == 1 ]]; then [[ "${2:-n}" == y ]]; return; fi
  [[ -t 0 ]] || return 1
  read -r -p "  $1 " reply
  reply="${reply:-$2}"
  [[ "$reply" =~ ^[Yy] ]]
}
fetch() {  # fetch URL FILE
  if command -v curl >/dev/null; then curl -fsSL --retry 2 -o "$2" "$1"
  elif command -v wget >/dev/null; then wget -q -O "$2" "$1"
  else fail "Neither curl nor wget is installed. Install one of them and run this again."
  fi
}

if [[ "${1:-}" == "--uninstall" ]]; then
  bold "Removing Grove"
  rm -f "$DESKTOP" "$HOME/.local/bin/grove"
  rm -rf "$VENDOR"
  say "Menu entry and downloaded files removed."
  if [[ -d "$DATA" ]] && ask "Also delete your Grove data in $DATA? Your notes themselves are not touched. [y/N]" n; then
    rm -rf "$DATA"
    say "Data deleted."
  fi
  exit 0
fi

bold "Grove setup"

# 1. Python
PY="$(command -v python3 || true)"
[[ -n "$PY" ]] || fail "Python 3 is missing. On Debian or Ubuntu: sudo apt install python3"
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))' \
  || fail "Grove needs Python 3.10 or newer; this system has $("$PY" -V 2>&1)."
say "Python: $("$PY" -V 2>&1)"

# 2. three.js
if [[ -f "$VENDOR/.version" && "$(cat "$VENDOR/.version")" == "$THREE_VERSION" ]]; then
  say "3D library: three.js $THREE_VERSION already in place"
else
  say "Downloading three.js $THREE_VERSION…"
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  fetch "https://registry.npmjs.org/three/-/three-$THREE_VERSION.tgz" "$TMP/three.tgz"
  "$PY" - "$TMP/three.tgz" "$THREE_INTEGRITY" <<'PY' || fail "The download did not match the expected checksum. Nothing was installed."
import base64, hashlib, sys
algo, expected = sys.argv[2].split("-", 1)
digest = base64.b64encode(hashlib.new(algo, open(sys.argv[1], "rb").read()).digest()).decode()
sys.exit(digest != expected)
PY
  tar -xzf "$TMP/three.tgz" -C "$TMP" package/LICENSE package/build/three.module.js package/build/three.core.js \
      package/examples/jsm/controls package/examples/jsm/postprocessing package/examples/jsm/shaders package/examples/jsm/renderers
  rm -rf "$VENDOR"
  mkdir -p "$VENDOR/examples"
  mv "$TMP/package/build" "$TMP/package/LICENSE" "$VENDOR/"
  mv "$TMP/package/examples/jsm" "$VENDOR/examples/"
  echo "$THREE_VERSION" > "$VENDOR/.version"
  say "3D library: three.js $THREE_VERSION verified and installed"
fi

# 3. a model on this computer
LOCAL="$(cd "$HERE" && "$PY" -c 'from grove.brain import detect_local
for s in detect_local(): print(s["base_url"], ", ".join(s["models"][:3]))')"
if [[ -n "$LOCAL" ]]; then
  say "Local model server found: $LOCAL"
elif command -v ollama >/dev/null; then
  say "Ollama is installed but not answering."
  if ask "Start it and download $DEFAULT_MODEL (about 5 GB)? [Y/n]" y; then
    (ollama serve >/dev/null 2>&1 &) ; sleep 2
    ollama pull "$DEFAULT_MODEL"
  fi
else
  say "No local model found. Grove works without one (it groups notes by your own"
  say "tags and folders), or with an OpenAI or Anthropic key. For private AI sorting,"
  say "Ollama runs models on this computer: https://ollama.com/download/linux"
  if ask "Install Ollama now with its official installer? It will ask for your password. [y/N]" n; then
    fetch https://ollama.com/install.sh "${TMP:-/tmp}/ollama-install.sh"
    sh "${TMP:-/tmp}/ollama-install.sh"
    ollama pull "$DEFAULT_MODEL"
  fi
fi

# 4. menu entry
chmod +x "$HERE/grove.sh"
mkdir -p "$APPS" "$HOME/.local/bin"
cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=Grove
GenericName=Map of your thinking
Comment=See your notes and reading as a 3D tree of themes
Exec="$HERE/grove.sh"
Icon=$HERE/web/icon.svg
Terminal=false
Categories=Office;Education;
StartupWMClass=Grove
EOF
ln -sf "$HERE/grove.sh" "$HOME/.local/bin/grove"
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" >/dev/null 2>&1 || true
say "Added Grove to your applications menu."

bold "Done"
say "Open Grove from your applications menu any time."
if ask "Open it now? [Y/n]" y; then
  exec "$HERE/grove.sh"
fi
