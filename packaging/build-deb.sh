#!/bin/sh
# Build a binary .deb with only dpkg-deb (no debhelper needed).
# Usage: packaging/build-deb.sh [output-dir]
set -eu
cd "$(dirname "$0")/.."
OUT="${1:-dist}"
VERSION=$(python3 -c 'import novarar; print(novarar.__version__)')
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
make install DESTDIR="$STAGE/root" PREFIX=/usr >/dev/null
install -d "$STAGE/root/usr/share/doc/novarar"
install -m 0644 debian/copyright "$STAGE/root/usr/share/doc/novarar/copyright"
install -d "$STAGE/root/DEBIAN"
SIZE=$(du -sk "$STAGE/root/usr" | cut -f1)
sed -e "s/@VERSION@/$VERSION/" -e "s/@SIZE@/$SIZE/" packaging/control.in > "$STAGE/root/DEBIAN/control"
mkdir -p "$OUT"
dpkg-deb --root-owner-group --build "$STAGE/root" "$OUT/novarar_${VERSION}_all.deb"
