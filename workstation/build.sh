#!/usr/bin/env bash
# Builds the single-file workstation installer:
#
#   VERSION=1.0.0 workstation/build.sh
#
# Leaves dist/glamour-workstation-<version>.sh, which carries install.sh, the
# launcher, the shortcuts, the wallpaper and the print agent installer found in
# ../print-agent/dist (override with AGENT_RUN=<file>).
set -uo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
version="${VERSION:-0.0.0}"
name="glamour-workstation-$version"
dist="$here/dist"
package_dir="$dist/$name"

agent_run="${AGENT_RUN:-$(find "$here/../../print-agent/dist" -maxdepth 1 -name 'glamour-print-agent-*-linux-amd64.run' 2>/dev/null | sort -V | tail -1)}"
[[ -f "$agent_run" ]] || { echo "✗ print agent installer not found; build it with print-agent/scripts/build-linux.sh" >&2; exit 1; }

# macOS-style icons: WhiteSur (GPL-3.0), pinned to one commit. ICON_THEME_SRC
# points to a checkout already on disk; otherwise that commit is downloaded.
icon_commit=73d8040da51a9ed74e47c7366e7e9ff437601a5c
icon_src="${ICON_THEME_SRC:-$dist/.cache/WhiteSur-icon-theme-$icon_commit}"
if [[ ! -f "$icon_src/src/index.theme" ]]; then
  mkdir -p "$dist/.cache"
  curl -fsSL "https://github.com/vinceliuice/WhiteSur-icon-theme/archive/$icon_commit.tar.gz" \
    | tar -xz -C "$dist/.cache" || { echo "✗ could not download the icon theme" >&2; exit 1; }
fi

rm -rf "$package_dir"
mkdir -p "$package_dir"

# Same layout the theme's own installer produces for its default variant.
theme_dir="$package_dir/icons/WhiteSur"
mkdir -p "$theme_dir/status"
sed 's/^Inherits=.*/Inherits=Adwaita,hicolor/' "$icon_src/src/index.theme" >"$theme_dir/index.theme"
cp -r "$icon_src"/src/{actions,animations,apps,categories,devices,emotes,emblems,mimes,places,preferences} "$theme_dir"
cp -r "$icon_src"/src/status/{16,22,24,32,symbolic} "$theme_dir/status"
rm -f "$theme_dir"/places/scalable/user-trash{,-full}-dark.svg
cp -r "$icon_src"/links/{actions,apps,categories,devices,emotes,emblems,mimes,places,status,preferences} "$theme_dir"
cp "$icon_src"/{COPYING,AUTHORS} "$theme_dir"
# The GLAMOUR shortcuts use the theme's drawing where it has one.
ln -sf whatsapp.svg "$theme_dir/apps/scalable/glamour-whatsapp.svg"
ln -sf instagram.svg "$theme_dir/apps/scalable/glamour-instagram.svg"
# A plain folder for the file manager instead of the theme's Finder face.
ln -sf ../../places/scalable/folder.svg "$theme_dir/apps/scalable/org.gnome.Nautilus.svg"
ln -sf youtube.svg "$theme_dir/apps/scalable/glamour-youtube.svg"
# ChatGPT in black and white instead of the theme's green.
sed -e 's/#1fe0aa/#2c2c2e/' -e 's/#b2ff85/#000000/' "$icon_src/src/apps/scalable/openai.svg" \
  >"$theme_dir/apps/scalable/glamour-chatgpt.svg"
ln -sf printer.svg "$theme_dir/apps/scalable/glamour-printers.svg"
ln -sf ms-word.svg "$theme_dir/apps/scalable/glamour-word.svg"
ln -sf ms-excel.svg "$theme_dir/apps/scalable/glamour-excel.svg"
ln -sf ms-powerpoint.svg "$theme_dir/apps/scalable/glamour-powerpoint.svg"
cp -r "$here/assets" "$here/desktop" "$here/launcher" "$package_dir/"
install -m 0755 "$here/install.sh" "$package_dir/"
printf '%s\n' "$version" >"$package_dir/VERSION"
install -m 0644 "$agent_run" "$package_dir/"

tar -C "$dist" --owner=0 --group=0 -czf "$dist/$name.tar.gz" "$name" || { echo "✗ could not package" >&2; exit 1; }
rm -rf "$package_dir"

sha=$(sha256sum "$dist/$name.tar.gz" | cut -d' ' -f1)
run="$dist/$name.sh"
sed -e "s/@VERSION@/$version/g" -e "s/@NAME@/$name/g" -e "s/@SHA256@/$sha/g" \
    "$here/self-extract-header.sh" >"$run" \
  && cat "$dist/$name.tar.gz" >>"$run" && chmod 0755 "$run" \
  || { echo "✗ could not assemble the single-file installer" >&2; exit 1; }
rm -f "$dist/$name.tar.gz"

(cd "$dist" && sha256sum "$name.sh" >SHA256SUMS.txt)
ls -la "$run"
echo "agent: $(basename "$agent_run")"
