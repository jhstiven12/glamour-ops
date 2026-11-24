#!/usr/bin/env bash
# GLAMOUR workstation @VERSION@: single-file installer for Fedora.
#
#   sudo bash @NAME@.run                 # wizard: asks what it needs
#   sudo bash @NAME@.run --uninstall --user caja
#   bash @NAME@.run --help               # every option
#
# It carries the package built by build.sh, checks it and hands over to
# install.sh.
set -uo pipefail

PAYLOAD_SHA256=@SHA256@

stop() { printf '\033[1;31m[glamour][error]\033[0m %s\n' "$*" >&2; exit 1; }

[[ "$(uname -s)" == Linux ]] || stop "este instalador es para Linux"
[[ "$(uname -m)" == x86_64 ]] || stop "este instalador es para equipos x86_64 y este PC es $(uname -m)"

if [[ "${EUID:-$(id -u)}" -ne 0 && "${1:-}" != "--help" && "${1:-}" != "-h" ]]; then
  exec sudo -- bash "$0" "$@"
fi

start_line=$(awk '/^__PAYLOAD__$/ { print NR + 1; exit }' "$0")
[[ -n "$start_line" ]] || stop "archivo incompleto: vuelve a copiarlo"
actual=$(tail -n +"$start_line" "$0" | sha256sum | cut -d' ' -f1)
[[ "$actual" == "$PAYLOAD_SHA256" ]] || stop "el archivo está dañado o incompleto: vuelve a copiarlo"

work_dir=$(mktemp -d) || stop "no se pudo crear una carpeta temporal"
trap 'rm -rf "$work_dir"' EXIT
tail -n +"$start_line" "$0" | tar -xz -C "$work_dir" || stop "no se pudo descomprimir"
chmod -R a+rX "$work_dir"
bash "$work_dir/@NAME@/install.sh" "$@"
exit $?
__PAYLOAD__
