#!/bin/bash
# Arma dist/instalador_<versión>_all.deb
set -e
src=$(dirname "$(readlink -f "$0")")
umask 022
version=$(cat "$src/VERSION")
id=online.matias.Instalador
root=$(mktemp -d); trap 'rm -rf "$root"' EXIT
chmod 755 "$root"
install -d "$root"/{DEBIAN,usr/share/{instalador,applications,mime/packages}}
install -m 755 "$src/instalador.py" "$root/usr/share/instalador/"
install -m 644 "$src"/{core,installed,installed_view,jobs,root}.py "$root/usr/share/instalador/"
install -m 644 "$src/data/instalador.xml" "$root/usr/share/mime/packages/"
sed "s|@DIR@|/usr/share/instalador|" "$src/data/$id.desktop" > "$root/usr/share/applications/$id.desktop"
cat > "$root/DEBIAN/control" <<CONTROL
Package: instalador
Version: $version
Architecture: all
Maintainer: xOkimurax <noreply@github.com>
Depends: python3, python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.6), pkexec, xdg-utils, squashfs-tools
Recommends: gir1.2-flatpak-1.0, libfuse2t64
Section: admin
Priority: optional
Description: Instala, actualiza y desinstala programas con doble clic
 Abre .deb, .AppImage, .snap, .flatpak, .rpm, .run, .sh y comprimidos.
CONTROL
mkdir -p "$src/dist"
dpkg-deb --root-owner-group -b "$root" "$src/dist/instalador_${version}_all.deb"
