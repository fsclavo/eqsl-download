#!/usr/bin/env bash
#
# Build a Debian/Ubuntu .deb from the PyInstaller onedir bundle.
#
# The bundle is installed under /usr/lib/eqsl-card-downloader and a small
# wrapper is placed in /usr/bin, together with the desktop file, icon and
# AppStream metadata. The result lands in Releases/.
#
# Usage:  packaging/linux/build_deb.sh [--reuse-bundle]
# Env:    ARCH=x86_64   (optional; amd64/x86_64, arm64/aarch64 or i386/i686)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT"

APP="eqsl-card-downloader"
DESKTOP_ID="io.github.fsclavo.EQSL-Card-Downloader"
VERSION="$(tr -d '[:space:]' < "$ROOT/VERSION" 2>/dev/null || true)"
ARCH="${ARCH:-x86_64}"
BUILD="$ROOT/build/deb"
DIST="$ROOT/dist/$APP"
REUSE_BUNDLE=0

for arg in "$@"; do
  case "$arg" in
    --reuse-bundle) REUSE_BUNDLE=1 ;;
    -h|--help)
      sed -n '2,12p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

if [ -z "$VERSION" ]; then
  echo "ERROR: VERSION is empty or missing." >&2
  exit 1
fi

case "$ARCH" in
  x86_64|amd64) DEB_ARCH=amd64; CANON_ARCH=x86_64 ;;
  aarch64|arm64) DEB_ARCH=arm64; CANON_ARCH=aarch64 ;;
  i386|i686) DEB_ARCH=i386; CANON_ARCH=i386 ;;
  *)
    echo "ERROR: unsupported ARCH '$ARCH'." >&2
    exit 1
    ;;
esac

HOST_ARCH="$(uname -m)"
case "$HOST_ARCH" in
  amd64) HOST_ARCH=x86_64 ;;
  arm64) HOST_ARCH=aarch64 ;;
esac
if [ "$CANON_ARCH" != "$HOST_ARCH" ]; then
  echo "ERROR: ARCH=$ARCH does not match build host ($HOST_ARCH); PyInstaller cannot cross-compile." >&2
  exit 1
fi

if [ "$REUSE_BUNDLE" -eq 0 ]; then
  echo ">> Building PyInstaller bundle"
  bash "$SCRIPT_DIR/build_bundle.sh"
fi

if [ ! -x "$DIST/$APP" ]; then
  echo "ERROR: missing bundle at $DIST/$APP." >&2
  echo "       Run packaging/linux/build_bundle.sh first, or omit --reuse-bundle." >&2
  exit 1
fi

BUNDLE_VERSION_FILE=""
for candidate in "$DIST/_internal/VERSION" "$DIST/VERSION"; do
  if [ -f "$candidate" ]; then
    BUNDLE_VERSION_FILE="$candidate"
    break
  fi
done
if [ -z "$BUNDLE_VERSION_FILE" ]; then
  echo "ERROR: bundle does not contain a VERSION file." >&2
  exit 1
fi
BUNDLE_VERSION="$(tr -d '[:space:]' < "$BUNDLE_VERSION_FILE")"
if [ "$BUNDLE_VERSION" != "$VERSION" ]; then
  echo "ERROR: bundle version '$BUNDLE_VERSION' does not match VERSION '$VERSION' (stale --reuse-bundle?)." >&2
  exit 1
fi

# Find the strongest glibc symbol version in the bundle so the dependency is
# honest when the package is built on a newer distribution than Ubuntu 22.04.
GLIBC_MIN="2.35"
if command -v objdump >/dev/null 2>&1; then
  discovered_glibc="$(find "$DIST" -type f -exec objdump -T {} + 2>/dev/null \
    | grep -o 'GLIBC_[0-9.]*' \
    | sed 's/^GLIBC_//' \
    | sort -V \
    | tail -1 || true)"
  if [ -n "$discovered_glibc" ]; then
    GLIBC_MIN="$discovered_glibc"
  fi
fi

PKG="${APP}_${VERSION}_${DEB_ARCH}"
PKGROOT="$BUILD/$PKG"
rm -rf "$BUILD"
mkdir -p \
  "$PKGROOT/DEBIAN" \
  "$PKGROOT/usr/bin" \
  "$PKGROOT/usr/lib/$APP" \
  "$PKGROOT/usr/share/applications" \
  "$PKGROOT/usr/share/icons/hicolor/256x256/apps" \
  "$PKGROOT/usr/share/metainfo" \
  "$PKGROOT/usr/share/doc/$APP"

cp -a "$DIST/." "$PKGROOT/usr/lib/$APP/"

cat > "$PKGROOT/usr/bin/$APP" <<EOF
#!/bin/sh
exec /usr/lib/$APP/$APP "\$@"
EOF
chmod 0755 "$PKGROOT/usr/bin/$APP"

install -m 0644 \
  "$SCRIPT_DIR/$DESKTOP_ID.desktop" \
  "$PKGROOT/usr/share/applications/$DESKTOP_ID.desktop"
install -m 0644 \
  "$ROOT/assets/$APP.png" \
  "$PKGROOT/usr/share/icons/hicolor/256x256/apps/$APP.png"
install -m 0644 "$ROOT/LICENSE" "$PKGROOT/usr/share/doc/$APP/copyright"
install -m 0644 "$ROOT/README.md" "$PKGROOT/usr/share/doc/$APP/README.md"

METAINFO_TEMPLATE="$SCRIPT_DIR/$APP.metainfo.xml.in"
for ext in metainfo appdata; do
  sed -e "s/@VERSION@/${VERSION}/" -e "s/@DATE@/$(date +%Y-%m-%d)/" \
    "$METAINFO_TEMPLATE" > "$PKGROOT/usr/share/metainfo/$DESKTOP_ID.$ext.xml"
done

# Normalise package modes: root-owned, world-readable, no group writes.
chmod 0755 "$PKGROOT"
chmod -R u=rwX,go=rX "$PKGROOT/usr"

INSTALLED_SIZE="$(du -sk "$PKGROOT" | cut -f1)"
# Tk needs fontconfig's default config (and a font) even on minimal systems;
# without it the GUI aborts with "failed to allocate font" on a clean install.
cat > "$PKGROOT/DEBIAN/control" <<EOF
Package: $APP
Version: $VERSION
Architecture: $DEB_ARCH
Maintainer: Fernando Sclavo (LU2EFI) <fernando.sclavo@ingenia.la>
Installed-Size: $INSTALLED_SIZE
Depends: libc6 (>= $GLIBC_MIN), libxcb1, fontconfig-config, xdg-utils
Section: hamradio
Priority: optional
Homepage: https://github.com/fsclavo/eqsl-download
Description: eQSL.cc QSL card downloader
 Desktop and command-line tool that downloads QSL card images from eQSL.cc
 for a QSO date range. It skips valid local files, re-downloads corrupt ones
 and rate-limits GeteQSL requests.
EOF

# Generate the standard md5sums manifest, excluding the control files.
(
  cd "$PKGROOT"
  find . -path ./DEBIAN -prune -o -type f -print0 \
    | sort -z \
    | xargs -0 -r md5sum \
    | sed 's#  \./#  #' > DEBIAN/md5sums
)
chmod 0755 "$PKGROOT/DEBIAN"
chmod 0644 "$PKGROOT/DEBIAN/control" "$PKGROOT/DEBIAN/md5sums"

mkdir -p "$ROOT/Releases"
OUT="$ROOT/Releases/${PKG}.deb"
echo ">> Building .deb -> $OUT"
dpkg-deb --build --root-owner-group "$PKGROOT" "$OUT"
chmod 0644 "$OUT"

echo ">> Done: $OUT"
