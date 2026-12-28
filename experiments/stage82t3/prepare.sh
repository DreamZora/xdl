#!/bin/sh
# Fetch only the pinned upstream .deb and the nine public ORFS platform files.
set -eu
dest=$1
manifest=$(dirname "$0")/inputs.sha256
mkdir "$dest"
mkdir -p "$dest/pdk/lef" "$dest/pdk/lib"
tag=26Q4-4932-g463a21e510
release=https://github.com/The-OpenROAD-Project/OpenROAD/releases/download
source=https://raw.githubusercontent.com/The-OpenROAD-Project/OpenROAD-flow-scripts
commit=2a86cf5bcbc6a0161dcda6ec0f0cb5d55ad8714c
curl -fsSL --retry 2 "$release/$tag/openroad_${tag}_amd64.deb" -o "$dest/openroad.deb"
(cd "$dest" && echo '105a6f71398ab0f8583d79d0e8b6f6982cf83eaca1510178b5f585cc90e55567  openroad.deb' | sha256sum -c -)
dpkg-deb -x "$dest/openroad.deb" "$dest/tools"
while read -r digest path; do
    case "$path" in
        pdk/*)
            file=$(echo "$path" | cut -c 5-)
            curl -fsSL --retry 2 "$source/$commit/flow/platforms/ihp-sg13g2/$file" -o "$dest/$path" ;;
    esac
done < "$manifest"
(cd "$dest" && sha256sum -c -) < "$manifest"
