#!/usr/bin/env sh
# Linux launcher: runs the local LLM setup with Python 3.
cd "$(dirname "$0")" || exit 1
if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required (e.g. 'sudo apt install python3' or 'sudo pacman -S python')." >&2
  exit 1
fi
exec python3 setup_local_llm.py "$@"
