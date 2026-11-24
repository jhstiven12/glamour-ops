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

# An account without administrator rights cannot use sudo; polkit can still ask
# for the password of someone who is an administrator on this PC.
become_root() {
  local self
  self=$(readlink -f "$0")
  if id -nG | tr ' ' '\n' | grep -qx wheel; then
    exec sudo -- bash "$self" "$@"
  fi
  if command -v pkexec >/dev/null 2>&1; then
    printf '\033[1;35m[glamour]\033[0m %s\n' "Esta cuenta no es administradora: escribe la contraseña de quien administra el equipo."
    pkexec bash "$self" "$@"
    local status=$?
    ((status == 126 || status == 127)) || exit "$status"
  fi
  printf '\033[1;31m[glamour][error]\033[0m %s\n' "Hace falta una cuenta administradora. Entra con ella y ejecuta: sudo bash $self" >&2
  exit 1
}

if [[ "${EUID:-$(id -u)}" -ne 0 && "${1:-}" != "--help" && "${1:-}" != "-h" ]]; then
  become_root "$@"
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
