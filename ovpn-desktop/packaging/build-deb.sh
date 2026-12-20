#!/bin/bash
# Build ovpn-desktop_<version>_all.deb  (needs: dpkg-deb, msgfmt)
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION=$(python3 -c "import re;print(re.search(r'__version__ = \"(.+?)\"', open('src/ovpn_desktop/__init__.py').read()).group(1))")
STAGE=build/deb/ovpn-desktop_${VERSION}_all
rm -rf "$STAGE"
install -d "$STAGE"/{DEBIAN,usr/bin,usr/lib/ovpn-desktop,usr/lib/python3/dist-packages,usr/share/applications,usr/share/polkit-1/actions,usr/share/doc/ovpn-desktop,usr/share/locale/fa/LC_MESSAGES}

# python package (no tests, no caches)
cp -r src/ovpn_desktop "$STAGE/usr/lib/python3/dist-packages/"
find "$STAGE" -name __pycache__ -type d -prune -exec rm -rf {} +
install -m 755 ovpn-desktop "$STAGE/usr/bin/ovpn-desktop"

# privileged helper + dns script: root owned, never writable by others
install -m 755 helper/ovpn-desktop-helper helper/ovpn-desktop-dns "$STAGE/usr/lib/ovpn-desktop/"

install -m 644 data/ovpn-desktop.desktop "$STAGE/usr/share/applications/"
install -m 644 data/org.ovpndesktop.policy "$STAGE/usr/share/polkit-1/actions/"
(cd data/icons && find hicolor -type f -name '*.svg' | while read -r f; do
   install -D -m 644 "$f" "$OLDPWD/$STAGE/usr/share/icons/$f"; done)
msgfmt -o "$STAGE/usr/share/locale/fa/LC_MESSAGES/ovpn-desktop.mo" po/fa.po
install -m 644 README.md "$STAGE/usr/share/doc/ovpn-desktop/README.md"
cat > "$STAGE/usr/share/doc/ovpn-desktop/copyright" <<'EOT'
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: ovpn-desktop

Files: *
Copyright: 2026 OVPN Desktop contributors
License: GPL-2+
 This program is free software; you can redistribute it and/or modify it under
 the terms of the GNU General Public License as published by the Free Software
 Foundation; either version 2 of the License, or (at your option) any later
 version.
 .
 On Debian systems, the full text of the GNU General Public License version 2
 can be found in the file /usr/share/common-licenses/GPL-2.
EOT
gzip -9n -c > "$STAGE/usr/share/doc/ovpn-desktop/changelog.gz" <<EOT
ovpn-desktop (${VERSION}) unstable; urgency=medium

  * Initial release.

 -- OVPN Desktop contributors <ovpn-desktop@localhost>  Sun, 20 Dec 2026 12:00:00 +0000
EOT

SIZE=$(du -sk "$STAGE" | cut -f1)
cat > "$STAGE/DEBIAN/control" <<EOT
Package: ovpn-desktop
Version: ${VERSION}
Section: net
Priority: optional
Architecture: all
Installed-Size: ${SIZE}
Depends: python3 (>= 3.10), python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, openvpn (>= 2.5), pkexec | policykit-1, iproute2, librsvg2-common
Recommends: gir1.2-ayatanaappindicator3-0.1, gir1.2-secret-1, gnome-keyring | kwalletmanager, adwaita-icon-theme, systemd-resolved | systemd
Maintainer: OVPN Desktop contributors <ovpn-desktop@localhost>
Description: graphical OpenVPN client
 A native GTK application to import .ovpn profiles, connect and disconnect,
 watch live traffic and logs, and answer password, token and challenge
 prompts. It controls OpenVPN through its management interface and runs the
 VPN process through polkit, so the application itself never runs as root.
 .
 Includes a Persian translation and right-to-left layout.
EOT
cat > "$STAGE/DEBIAN/postinst" <<'EOT'
#!/bin/sh
set -e
if [ "$1" = configure ]; then
  command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q /usr/share/applications || true
fi
exit 0
EOT
sed 's/\[ "\$1" = configure \]/[ "$1" = remove ] || [ "$1" = purge ]/' "$STAGE/DEBIAN/postinst" > "$STAGE/DEBIAN/postrm"; chmod 755 "$STAGE/DEBIAN/postinst" "$STAGE/DEBIAN/postrm"
(cd "$STAGE" && find usr -type f -exec md5sum {} + > DEBIAN/md5sums)
find "$STAGE" -type d -exec chmod 755 {} +
dpkg-deb --root-owner-group --build "$STAGE" "build/ovpn-desktop_${VERSION}_all.deb" >/dev/null
echo "built build/ovpn-desktop_${VERSION}_all.deb"
