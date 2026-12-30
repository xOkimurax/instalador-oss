#!/bin/bash
# Instala el Instalador para el usuario actual (sin sudo). Volver a correrlo lo actualiza.
set -e
src=$(dirname "$(readlink -f "$0")")
data=${XDG_DATA_HOME:-$HOME/.local/share}
dest=$data/instalador
id=online.matias.Instalador

mkdir -p "$dest" "$data/applications" "$data/mime/packages"
install -m 755 "$src/instalador.py" "$dest/"
install -m 644 "$src/core.py" "$src/installed.py" "$src/installed_view.py" "$src/jobs.py" "$src/root.py" "$dest/"

install -m 644 "$src/data/instalador.xml" "$data/mime/packages/"
update-mime-database "$data/mime"

# Doble clic: solo formatos que sirven para instalar.
main="application/vnd.debian.binary-package application/x-deb application/vnd.snap
application/vnd.appimage application/x-iso9660-appimage application/vnd.flatpak
application/vnd.flatpak.ref application/x-rpm application/x-redhat-package-manager
application/x-run-installer"
# Comprimidos y scripts solo aparecen en "Abrir con".
sed "s|@DIR@|$dest|" "$src/data/$id.desktop" > "$data/applications/$id.desktop"
update-desktop-database "$data/applications"
for type in $main; do xdg-mime default "$id.desktop" "$type"; done
echo "Listo: Instalador quedó en tu menú de aplicaciones."
