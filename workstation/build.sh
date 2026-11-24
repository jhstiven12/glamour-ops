#!/usr/bin/env bash
# Builds the single-file workstation installer:
#
#   VERSION=1.0.0 workstation/build.sh
#
# Leaves dist/glamour-workstation-<version>.run, which carries install.sh, the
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

rm -rf "$package_dir"
mkdir -p "$package_dir"
cp -r "$here/assets" "$here/desktop" "$here/launcher" "$package_dir/"
install -m 0755 "$here/install.sh" "$package_dir/"
install -m 0644 "$agent_run" "$package_dir/"

tar -C "$dist" --owner=0 --group=0 -czf "$dist/$name.tar.gz" "$name" || { echo "✗ could not package" >&2; exit 1; }
rm -rf "$package_dir"

sha=$(sha256sum "$dist/$name.tar.gz" | cut -d' ' -f1)
run="$dist/$name.run"
sed -e "s/@VERSION@/$version/g" -e "s/@NAME@/$name/g" -e "s/@SHA256@/$sha/g" \
    "$here/self-extract-header.sh" >"$run" \
  && cat "$dist/$name.tar.gz" >>"$run" && chmod 0755 "$run" \
  || { echo "✗ could not assemble the single-file installer" >&2; exit 1; }
rm -f "$dist/$name.tar.gz"

(cd "$dist" && sha256sum "$name.run" >SHA256SUMS.txt)
ls -la "$run"
echo "agent: $(basename "$agent_run")"
