#!/usr/bin/env bash
#
# Build a Linux AppImage for eQSL Card Downloader.
#
# Dependencies (PyInstaller, Pillow) are installed into a throwaway virtualenv
# under build/, so the system Python is never touched. appimagetool is used
# from PATH if available, otherwise downloaded. Runs on CI without FUSE thanks
# to APPIMAGE_EXTRACT_AND_RUN=1.
#
# Usage:  packaging/linux/build_appimage.sh
# Env:    APPIMAGETOOL=/path/to/appimagetool   (optional override)
#         ARCH=x86_64                          (optional, default x86_64)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT"

APP="eqsl-card-downloader"
DESKTOP_ID="io.github.fsclavo.EQSL-Card-Downloader"
ARCH="${ARCH:-x86_64}"
VERSION="$(tr -d '[:space:]' < "$ROOT/VERSION" 2>/dev/null || echo 0.0.0)"

BUILD="$ROOT/build/appimage"
DIST="$ROOT/dist"
APPDIR="$BUILD/${APP}.AppDir"

echo ">> Building PyInstaller bundle"
bash "$SCRIPT_DIR/build_bundle.sh"

echo ">> Assembling AppDir"
rm -rf "$BUILD"
mkdir -p "$BUILD"
rm -rf "$APPDIR"
mkdir -p \
  "$APPDIR/usr/bin" \
  "$APPDIR/usr/share/applications" \
  "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp -a "$DIST/$APP/." "$APPDIR/usr/bin/"
cp "$SCRIPT_DIR/AppRun" "$APPDIR/AppRun"
chmod +x "$APPDIR/AppRun"
cp "$SCRIPT_DIR/$DESKTOP_ID.desktop" "$APPDIR/$DESKTOP_ID.desktop"
cp "$SCRIPT_DIR/$DESKTOP_ID.desktop" "$APPDIR/usr/share/applications/$DESKTOP_ID.desktop"
cp "$ROOT/assets/$APP.png" "$APPDIR/$APP.png"
cp "$ROOT/assets/$APP.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/$APP.png"

# AppStream metadata (with the current version/date). Provide both suffixes:
# modern tools look for .metainfo.xml, some older ones for .appdata.xml.
METAINFO_TEMPLATE="$SCRIPT_DIR/$APP.metainfo.xml.in"
if [ -f "$METAINFO_TEMPLATE" ]; then
  mkdir -p "$APPDIR/usr/share/metainfo"
  for ext in metainfo appdata; do
    sed -e "s/@VERSION@/${VERSION}/" -e "s/@DATE@/$(date +%Y-%m-%d)/" \
      "$METAINFO_TEMPLATE" > "$APPDIR/usr/share/metainfo/$DESKTOP_ID.$ext.xml"
  done
fi

# --- appimagetool ---
TOOL="${APPIMAGETOOL:-}"
if [ -z "$TOOL" ] && command -v appimagetool >/dev/null 2>&1; then
  TOOL="appimagetool"
fi
if [ -z "$TOOL" ]; then
  echo ">> appimagetool not found; downloading"
  TOOL="$BUILD/appimagetool"
  curl -fsSL -o "$TOOL" \
    "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
  chmod +x "$TOOL"
fi

mkdir -p "$ROOT/Releases"
OUT="$ROOT/Releases/${APP}-${VERSION}-${ARCH}.AppImage"
echo ">> Building AppImage -> $OUT"
ARCH="$ARCH" VERSION="$VERSION" APPIMAGE_EXTRACT_AND_RUN=1 \
  "$TOOL" "$APPDIR" "$OUT"
chmod +x "$OUT"

echo ">> Done: $OUT"
