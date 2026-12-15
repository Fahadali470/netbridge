#!/usr/bin/env bash
# Sets up the desktop development environment on Debian/Ubuntu/Kali (any Linux with Python 3.11+).
# Usage: scripts/setup_linux.sh [--no-checks]
set -euo pipefail

cd "$(dirname "$0")/../desktop"
PY="${PYTHON:-python3}"

if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "Python 3.11 or newer is required (found: $("$PY" --version 2>&1))." >&2
  exit 1
fi
if ! "$PY" -c 'import venv, ensurepip' 2>/dev/null; then
  echo "The venv module is missing. On Debian/Ubuntu/Kali: sudo apt install python3-venv python3-pip" >&2
  exit 1
fi

if [ ! -d .venv ]; then
  "$PY" -m venv .venv
fi
# shellcheck disable=SC1091
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

if command -v ldconfig >/dev/null 2>&1 && ! ldconfig -p | grep -q libxcb-cursor; then
  echo
  echo "Note: the window needs a few system libraries that Qt 6 loads. If 'python -m netbridge' fails with a"
  echo "'Could not load the Qt platform plugin \"xcb\"' message, run:"
  echo "  sudo apt install libxcb-cursor0 libegl1 libxkbcommon-x11-0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-shape0"
fi

if [ "${1:-}" != "--no-checks" ]; then
  echo "== ruff ==";  ruff check . && ruff format --check .
  echo "== mypy ==";  mypy
  echo "== pytest ==" ; QT_QPA_PLATFORM=offscreen python -m pytest -q
fi
echo
echo "Done. Activate with: source desktop/.venv/bin/activate"
