#!/bin/sh
# macOS / Linux / Git Bash launcher for install_grok.py.
# Uses Python 3.8+ when available; otherwise runs xAI's official installer directly.
cd "$(dirname "$0")" || exit 1

have_python() {
  command -v python3 >/dev/null 2>&1 || return 1
  # On macOS without the Command Line Tools, /usr/bin/python3 is only a stub
  # that opens an install dialog. Skip it in that case.
  if [ "$(uname -s)" = "Darwin" ] && [ "$(command -v python3)" = "/usr/bin/python3" ] \
     && ! xcode-select -p >/dev/null 2>&1; then
    return 1
  fi
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' >/dev/null 2>&1
}

if have_python; then
  exec python3 install_grok.py "$@"
fi

echo "[!] Python 3.8+ not found; running xAI's installer directly (https://x.ai/cli/install.sh)."
if ! command -v bash >/dev/null 2>&1; then
  echo "[x] bash is required. Install it (e.g. 'sudo apk add bash' on Alpine) and run this again." >&2
  exit 1
fi
if command -v curl >/dev/null 2>&1; then
  curl -fsSL https://x.ai/cli/install.sh | bash
elif command -v wget >/dev/null 2>&1; then
  wget -qO- https://x.ai/cli/install.sh | bash
else
  echo "[x] curl or wget is required. Install one with your package manager and run this again." >&2
  exit 1
fi
