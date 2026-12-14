#!/usr/bin/env bash
#
# Build a Linux AppImage for eQSL Card Downloader.
#
# Dependencies (PyInstaller, Pillow) are installed into a throwaway virtualenv
# under build/, so the system Python is never touched. A pinned appimagetool is
# downloaded and checksum-verified. Runs on CI without FUSE thanks to
# APPIMAGE_EXTRACT_AND_RUN=1.
#
# Usage:  packaging/linux/build_appimage.sh
# Env:    APPIMAGETOOL=/path/to/appimagetool   (optional override)
#         APPIMAGETOOL_VERSION=1.9.1           (optional override)
#         APPIMAGETOOL_SHA256=<sha256>         (optional override)
#         ARCH=x86_64|aarch64                  (optional, default x86_64)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT"

APP="eqsl-card-downloader"
DESKTOP_ID="io.github.fsclavo.EQSL-Card-Downloader"
ARCH="${ARCH:-x86_64}"
VERSION="$(tr -d '[:space:]' < "$ROOT/VERSION" 2>/dev/null || true)"
if [ -z "$VERSION" ]; then
  echo "ERROR: VERSION is empty or missing." >&2
  exit 1
fi
APPIMAGETOOL_VERSION="${APPIMAGETOOL_VERSION:-1.9.1}"

case "$ARCH" in
  x86_64|amd64)
    APPIMAGETOOL_ARCH="x86_64"
    DEFAULT_APPIMAGETOOL_SHA256="ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0"
    ;;
  aarch64|arm64)
    APPIMAGETOOL_ARCH="aarch64"
    DEFAULT_APPIMAGETOOL_SHA256="f0837e7448a0c1e4e650a93bb3e85802546e60654ef287576f46c71c126a9158"
    ;;
  *)
    APPIMAGETOOL_ARCH=""
    DEFAULT_APPIMAGETOOL_SHA256=""
    if [ -z "${APPIMAGETOOL:-}" ]; then
      echo "ERROR: no pinned appimagetool for ARCH=$ARCH." >&2
      echo "       Set APPIMAGETOOL to a compatible binary." >&2
      exit 1
    fi
    ;;
esac
APPIMAGETOOL_SHA256="${APPIMAGETOOL_SHA256:-$DEFAULT_APPIMAGETOOL_SHA256}"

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
# Only an explicit APPIMAGETOOL override bypasses the pinned download.
TOOL="${APPIMAGETOOL:-}"
if [ -z "$TOOL" ]; then
  echo ">> appimagetool not found; downloading $APPIMAGETOOL_VERSION"
  TOOL="$BUILD/appimagetool"
  curl -fsSL -o "$TOOL" \
    "https://github.com/AppImage/appimagetool/releases/download/${APPIMAGETOOL_VERSION}/appimagetool-${APPIMAGETOOL_ARCH}.AppImage"
  echo "${APPIMAGETOOL_SHA256}  ${TOOL}" | sha256sum -c -
  chmod +x "$TOOL"
fi

mkdir -p "$ROOT/Releases"
OUT="$ROOT/Releases/${APP}-${VERSION}-${ARCH}.AppImage"
echo ">> Building AppImage -> $OUT"
ARCH="${APPIMAGETOOL_ARCH:-$ARCH}" VERSION="$VERSION" APPIMAGE_EXTRACT_AND_RUN=1 \
  "$TOOL" "$APPDIR" "$OUT"
chmod +x "$OUT"

echo ">> Done: $OUT"
