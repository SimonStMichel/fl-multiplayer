#!/bin/bash
# Build "FL Multiplayer.app" on your own Mac.
#   ./scripts/build_mac.sh                      # uses bridge/default_server.txt
#   FLM_SERVER=wss://example.com ./scripts/build_mac.sh
# Needs Python 3.10+ with Tk (the python.org installer has it; with Homebrew: brew install python-tk).
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -c "import tkinter" || { echo "Python is missing Tk. Install Python from python.org, or: brew install python-tk"; exit 1; }
python3 -m venv .build-venv
. .build-venv/bin/activate
pip install --quiet --upgrade pip
pip install --quiet pyinstaller websockets mido python-rtmidi certifi
if [ -n "${FLM_SERVER:-}" ]; then echo "$FLM_SERVER" > bridge/default_server.txt; fi
echo "Server built in: $(cat bridge/default_server.txt 2>/dev/null || echo '(none)')"
pyinstaller --noconfirm --windowed --name "FL Multiplayer" \
  --add-data "fl_scripts:fl_scripts" \
  --add-data "docs/first-time-setup.md:docs" \
  --add-data "bridge/default_server.txt:." \
  --hidden-import mido.backends.rtmidi --collect-submodules websockets --collect-all certifi \
  --paths bridge bridge/flm_app.py
echo
echo "Done: dist/FL Multiplayer.app"
echo "Open it with right-click > Open the first time (it isn't signed)."
