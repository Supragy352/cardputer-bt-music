#!/usr/bin/env bash
# Build the BT Music .deb (pure Python, so it builds on any machine, including the Cardputer).
set -euo pipefail
cd "$(dirname "$0")"
VERSION="${VERSION:-$(cat VERSION)}"
PKG=btmusic
STAGE=build/deb-root
OUT="dist/${PKG}_${VERSION}-1_arm64.deb"
rm -rf "$STAGE" && mkdir -p "$STAGE/DEBIAN" dist
install -Dm755 src/btmusic.py        "$STAGE/usr/share/APPLaunch/bin/btmusic"
install -Dm644 packaging/btmusic.desktop "$STAGE/usr/share/APPLaunch/applications/btmusic.desktop"
install -Dm644 packaging/images/btmusic.png "$STAGE/usr/share/APPLaunch/share/images/btmusic.png"
cat > "$STAGE/DEBIAN/control" <<CTRL
Package: ${PKG}
Version: ${VERSION}-1
Architecture: arm64
Maintainer: Supragy Mishra <noreply@github.com>
Section: APPLaunch
Priority: optional
Depends: python3, python3-dbus, python3-gi, bluez, bluez-obexd
Recommends: mpg123
Suggests: mpv
Homepage: https://github.com/Supragy352/cardputer-bt-music
Description: Receive music from your phone over Bluetooth (CardputerZero)
 Makes the CardputerZero visible over Bluetooth, confirms pairing on screen
 and saves files sent with Android Share > Bluetooth to ~/Music/Bluetooth.
CTRL
dpkg-deb --root-owner-group -b "$STAGE" "$OUT" >/dev/null
echo "Built $OUT"
