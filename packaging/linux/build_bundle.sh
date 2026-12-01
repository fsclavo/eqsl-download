#!/usr/bin/env bash
#
# Build the PyInstaller onedir bundle shared by the AppImage and .deb builds.
#
# Dependencies (PyInstaller, Pillow) are installed into a throwaway virtualenv
# under build/, so the system Python is never touched. The resulting bundle is
# written to dist/eqsl-card-downloader/.
#
# Usage:  packaging/linux/build_bundle.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT"

APP="eqsl-card-downloader"
BUILD="$ROOT/build/bundle"
DIST="$ROOT/dist"
VENV="$BUILD/venv"

if command -v python3 >/dev/null 2>&1; then PY=python3; else PY=python; fi

echo ">> Cleaning previous bundle"
rm -rf "$BUILD" "$DIST/$APP"
mkdir -p "$BUILD"

echo ">> Creating build virtualenv"
"$PY" -m venv "$VENV"
"$VENV/bin/python" -m pip install --quiet --upgrade pip
"$VENV/bin/python" -m pip install --quiet -r "$ROOT/requirements.txt" pyinstaller pillow

echo ">> Checking tkinter availability"
if ! "$VENV/bin/python" -c "import tkinter" 2>/dev/null; then
  echo "ERROR: tkinter is not available for $PY." >&2
  echo "       Install it (e.g. 'sudo apt install python3-tk') and retry." >&2
  exit 1
fi

echo ">> Generating icons"
"$VENV/bin/python" "$ROOT/packaging/make_icons.py"

echo ">> Running PyInstaller (onedir)"
"$VENV/bin/python" -m PyInstaller \
  --noconfirm --clean --windowed \
  --name "$APP" \
  --distpath "$DIST" \
  --workpath "$BUILD/pyinstaller" \
  --specpath "$BUILD" \
  --icon "$ROOT/assets/$APP.png" \
  --add-data "$ROOT/assets/$APP.png:assets" \
  --add-data "$ROOT/assets/$APP-512.png:assets" \
  --add-data "$ROOT/assets/$APP.ico:assets" \
  --add-data "$ROOT/VERSION:." \
  --hidden-import multiprocessing \
  --hidden-import multiprocessing.spawn \
  --hidden-import eqsl_core \
  --hidden-import eqsl_download \
  --collect-submodules multiprocessing \
  "$ROOT/eqsl_gui.py"

echo ">> Bundle ready: $DIST/$APP"
