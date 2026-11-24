#!/usr/bin/env bash
# Prepares a Fedora Workstation PC for a branch employee (operator in the admin
# panel, cashier in the POS): a standard user with a GNOME desktop, a macOS-like
# dock with the GLAMOUR apps, Brave, OnlyOffice and the print agent.
#
#   sudo ./install.sh                         # menu: install, change addresses, repair…
#   sudo ./install.sh --user caja --name "Caja Centro" --password-file /root/pw \
#        --pos https://pos.midominio.com --admin https://admin.midominio.com/admin --yes
#   sudo ./install.sh --check | --repair | --printer | --uninstall [--purge]   (with --user)
#
# Options:
#   --user <login>          Linux account to create (default: caja)
#   --name <text>           name shown on the sign-in screen
#   --password-file <file>  file whose first line is the account password
#   --pos <url>             POS address
#   --admin <url>           admin panel address
#   --autologin             sign in without a password when the PC starts
#   --wallpaper <file>      use this image instead of the bundled one
#   --timezone <zone>       default America/Bogota
#   --existing-user         allow configuring an account this installer did not create
#   --no-agent              skip the print agent
#   --yes                   no questions; fails if something required is missing
#   --text                  menu and questions in the terminal, without windows
#   --uninstall             remove what this installer set up for --user
#   --purge                 with --uninstall: also remove Brave, OnlyOffice and the agent
#                           when this installer was the one that installed them
#
# Safe to run again: every step checks what is already in place.
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE_DIR=/var/lib/glamour-workstation
CONFIG_DIR=/etc/glamour-workstation
CONFIG_FILE=$CONFIG_DIR/config
LAUNCHER=/usr/local/bin/glamour-app
ICON_DIR=/usr/share/icons/hicolor/scalable/apps
BACKGROUND_DIR=/usr/share/backgrounds/glamour
ICON_THEME=WhiteSur
ICON_THEME_DIR=/usr/share/icons/$ICON_THEME
BACKGROUND=$BACKGROUND_DIR/wallpaper.jpg
GDM_CONF=/etc/gdm/custom.conf
DOCK_EXTENSION=dash-to-dock@micxgx.gmail.com
OFFICE_APP=org.onlyoffice.desktopeditors
BRAVE_REPO=https://brave-browser-rpm-release.s3.brave.com/brave-browser.repo
AGENT_UNIT=glamour-print-agent.service
APPS=(pos admin music whatsapp instagram tiktok)
MUSIC_URL="https://music.youtube.com/"
WHATSAPP_URL="https://web.whatsapp.com/"
INSTAGRAM_URL="https://www.instagram.com/"
TIKTOK_URL="https://www.tiktok.com/"

LOGIN="caja"
FULL_NAME=""
PASSWORD=""
PASSWORD_FILE=""
POS_URL=""
ADMIN_URL=""
AUTO_SIGN_IN=0
WALLPAPER=""
TIMEZONE="America/Bogota"
EXISTING_USER=0
WITH_AGENT=1
ASSUME_YES=0
PURGE=0
ACTION=""
TEXT_ONLY=0
PROGRESS_FD=""
PENDING=()

log() { printf '\033[1;35m[glamour]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[glamour]\033[0m %s\n' "$*"; }
fail() {
  printf '\033[1;31m[glamour][error]\033[0m %s\n' "$*" >&2
  if gui; then dialog --error --title="GLAMOUR" --width=420 --text="$*"; fi
  exit 1
}

ARGS=("$@")

usage() { sed -n '2,28p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

need_value() { [[ $# -ge 2 ]] || { echo "$1 necesita un valor" >&2; exit 2; }; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --user) need_value "$@"; LOGIN=$2; shift 2 ;;
    --name) need_value "$@"; FULL_NAME=$2; shift 2 ;;
    --password-file) need_value "$@"; PASSWORD_FILE=$2; shift 2 ;;
    --pos) need_value "$@"; POS_URL=$2; shift 2 ;;
    --admin) need_value "$@"; ADMIN_URL=$2; shift 2 ;;
    --wallpaper) need_value "$@"; WALLPAPER=$2; shift 2 ;;
    --timezone) need_value "$@"; TIMEZONE=$2; shift 2 ;;
    --autologin) AUTO_SIGN_IN=1; shift ;;
    --existing-user) EXISTING_USER=1; shift ;;
    --no-agent) WITH_AGENT=0; shift ;;
    --yes|-y) ASSUME_YES=1; shift ;;
    --text) TEXT_ONLY=1; shift ;;
    --uninstall) ACTION=uninstall; shift ;;
    --printer) ACTION=printer; shift ;;
    --check) ACTION=check; shift ;;
    --repair) ACTION=repair; shift ;;
    --purge) PURGE=1; shift ;;
    -h|--help) usage 0 ;;
    *) echo "opción desconocida: $1" >&2; usage 2 ;;
  esac
done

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

if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
  become_root "${ARGS[@]}"
fi

# ── Graphical dialogs ───────────────────────────────────────────────────────
# The installer runs as root, but the dialogs belong to the desktop of whoever
# called it, so zenity is started as that person inside their session.
CALLER=${SUDO_USER:-}
[[ -z "$CALLER" && -n "${PKEXEC_UID:-}" ]] && CALLER=$(id -un "$PKEXEC_UID" 2>/dev/null)
CALLER_UID=""
CALLER_DISPLAY=()
GUI=0

find_display() {
  [[ -n "$CALLER" && "$CALLER" != root ]] || return 1
  CALLER_UID=$(id -u "$CALLER" 2>/dev/null) || return 1
  local runtime=/run/user/$CALLER_UID socket
  socket=$(find "$runtime" -maxdepth 1 -name 'wayland-[0-9]*' ! -name '*.lock' 2>/dev/null | head -1)
  if [[ -n "$socket" ]]; then
    CALLER_DISPLAY=(XDG_RUNTIME_DIR="$runtime" WAYLAND_DISPLAY="$(basename "$socket")")
  elif [[ -n "${DISPLAY:-}" ]]; then
    CALLER_DISPLAY=(XDG_RUNTIME_DIR="$runtime" DISPLAY="$DISPLAY")
  else
    return 1
  fi
}

gui() { ((GUI)); }
dialog() { runuser -u "$CALLER" -- env "${CALLER_DISPLAY[@]}" zenity "$@" 2>/dev/null; }

start_gui() {
  ((ASSUME_YES || TEXT_ONLY)) && return 0
  find_display || return 0
  if ! command -v zenity >/dev/null 2>&1; then
    log "preparando el asistente…"
    dnf install -y -q zenity >/dev/null 2>&1 || return 0
  fi
  GUI=1
}

ask() { # ask "question" [default] → answer on stdout
  local reply
  if ((ASSUME_YES)) || [[ ! -t 0 ]]; then printf '%s' "${2:-}"; return; fi
  read -r -p "$1 " reply
  printf '%s' "${reply:-${2:-}}"
}

confirm() { # confirm "question" → 0 on yes
  ((ASSUME_YES)) && return 0
  if gui; then dialog --question --title="GLAMOUR" --width=420 --text="$1"; return; fi
  [[ -t 0 ]] || return 1
  local reply
  read -r -p "$1 [s/N] " reply
  [[ "$reply" =~ ^[sSyY] ]]
}

step() { # step <percent> "what is happening"
  log "$2"
  [[ -n "$PROGRESS_FD" ]] && printf '%s\n# %s\n' "$1" "$2" >&"$PROGRESS_FD" 2>/dev/null
  return 0
}

mark() { mkdir -p "$STATE_DIR" && touch "$STATE_DIR/$1"; }
marked() { [[ -e "$STATE_DIR/$1" ]]; }
user_home() { getent passwd "$LOGIN" | cut -d: -f6; }
# A clean environment: root's XDG_RUNTIME_DIR and D-Bus address must not leak
# into commands that write the user's own settings.
as_user() {
  runuser -u "$LOGIN" -- env -i HOME="$(user_home)" USER="$LOGIN" LOGNAME="$LOGIN" \
    PATH=/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 "$@"
}
origin_of() { printf '%s' "$1" | sed -E 's#^(https?://[^/]+).*#\1#'; }

app_url() {
  case "$1" in
    pos) printf '%s' "$POS_URL" ;;
    admin) printf '%s' "$ADMIN_URL" ;;
    music) printf '%s' "$MUSIC_URL" ;;
    whatsapp) printf '%s' "$WHATSAPP_URL" ;;
    instagram) printf '%s' "$INSTAGRAM_URL" ;;
    tiktok) printf '%s' "$TIKTOK_URL" ;;
  esac
}

# Brave names an app window after its address (host, "_", path with "/" as "_"),
# and the dock ties a running window to its launcher through that name.
window_class() {
  local rest=${1#*://} host path
  host=${rest%%[/?#]*}
  host=${host%%:*}
  path=${rest#"${rest%%[/?#]*}"}
  path=${path%%[?#]*}
  path=${path:-/}
  printf 'brave-%s_%s-Default' "$host" "${path//\//_}"
}

valid_login() { [[ "$1" =~ ^[a-z][a-z0-9_-]{1,30}$ ]]; }
valid_url() { [[ "$1" =~ ^https?://[^[:space:]/]+ ]]; }

# ── Wizard ──────────────────────────────────────────────────────────────────
wizard_gui() {
  local answer
  answer=$(dialog --forms --title="GLAMOUR · Paso 1 de 3" --width=460 \
    --text="¿Quién va a usar este equipo?" --separator=$'\t' \
    --add-entry="Nombre (ej. Caja Centro)" \
    --add-entry="Usuario del equipo [$LOGIN]" \
    --add-password="Contraseña del equipo") || return 1
  local typed_name typed_login typed_password
  IFS=$'\t' read -r typed_name typed_login typed_password <<<"$answer"
  FULL_NAME=${typed_name:-$FULL_NAME}
  LOGIN=${typed_login:-$LOGIN}
  PASSWORD=${typed_password:-$PASSWORD}
  if dialog --question --title="GLAMOUR · Paso 1 de 3" --width=460 \
      --text="¿Entrar al escritorio sin pedir contraseña al encender?\n\nCómodo para una caja. Cualquiera que encienda el equipo queda dentro." \
      --ok-label="Sí, entrar directo" --cancel-label="No, pedir contraseña"; then
    AUTO_SIGN_IN=1
  fi
  answer=$(dialog --forms --title="GLAMOUR · Paso 2 de 3" --width=520 \
    --text="Direcciones del sistema, tal como se escriben en el navegador." --separator=$'\t' \
    --add-entry="POS${POS_URL:+ [$POS_URL]}" \
    --add-entry="Panel admin${ADMIN_URL:+ [$ADMIN_URL]}") || return 1
  local typed_pos typed_admin
  IFS=$'\t' read -r typed_pos typed_admin <<<"$answer"
  POS_URL=${typed_pos:-$POS_URL}
  ADMIN_URL=${typed_admin:-$ADMIN_URL}
}

wizard_text() {
  FULL_NAME=$(ask "Nombre de quien usa el equipo [${FULL_NAME:-Caja}]:" "${FULL_NAME:-Caja}")
  LOGIN=$(ask "Usuario del equipo [$LOGIN]:" "$LOGIN")
  if [[ -z "$PASSWORD" && -t 0 ]] && ! id "$LOGIN" >/dev/null 2>&1; then
    read -r -s -p "Contraseña del equipo: " PASSWORD; echo
  fi
  [[ -n "$POS_URL" ]] || POS_URL=$(ask "Dirección del POS:" "")
  [[ -n "$ADMIN_URL" ]] || ADMIN_URL=$(ask "Dirección del panel admin:" "")
}

collect_answers() {
  if [[ -n "$PASSWORD_FILE" ]]; then
    [[ -r "$PASSWORD_FILE" ]] || fail "no puedo leer $PASSWORD_FILE"
    IFS= read -r PASSWORD <"$PASSWORD_FILE"
  fi
  if gui; then wizard_gui || return 1; elif ! ((ASSUME_YES)); then wizard_text; fi
  FULL_NAME=${FULL_NAME:-Caja}

  valid_login "$LOGIN" || fail "El usuario «$LOGIN» no sirve: usa minúsculas, números y guiones, empezando por letra."
  valid_url "$POS_URL" || fail "La dirección del POS debe empezar por http:// o https://"
  valid_url "$ADMIN_URL" || fail "La dirección del panel debe empezar por http:// o https://"
  if id "$LOGIN" >/dev/null 2>&1; then
    if ! marked "user-$LOGIN" && ! ((EXISTING_USER)); then
      fail "El usuario «$LOGIN» ya existe y no lo creó este instalador. Elige otro nombre, o usa --existing-user si de verdad quieres cambiarle el escritorio."
    fi
  else
    [[ -n "$PASSWORD" ]] || fail "Falta la contraseña del usuario «$LOGIN»."
  fi

  local summary="Se va a preparar este equipo para «$FULL_NAME» (usuario $LOGIN):

 • Escritorio con barra de aplicaciones abajo
 • GLAMOUR POS → $POS_URL
 • GLAMOUR Admin → $ADMIN_URL
 • WhatsApp, Instagram, TikTok y música
 • Brave y OnlyOffice
 • Agente de impresoras
 • $( ((AUTO_SIGN_IN)) && echo 'Entra directo al encender' || echo 'Pide contraseña al encender')

Tarda entre 5 y 15 minutos según la conexión."
  if gui; then
    dialog --question --title="GLAMOUR · Paso 3 de 3" --width=520 --text="$summary" \
      --ok-label="Instalar" --cancel-label="Cancelar" || return 1
  else
    printf '\n%s\n\n' "$summary"
    confirm "¿Instalar?" || return 1
  fi
}

# ── Steps ───────────────────────────────────────────────────────────────────
check_system() {
  [[ -r /etc/os-release ]] || fail "No reconozco este sistema."
  # shellcheck source=/dev/null
  . /etc/os-release
  [[ "${ID:-}" == fedora ]] || fail "Este instalador es para Fedora y este equipo tiene ${PRETTY_NAME:-otro sistema}."
  ((${VERSION_ID%%.*} >= 42)) || warn "Probado en Fedora 42 o superior; este equipo tiene Fedora $VERSION_ID."
  command -v dnf >/dev/null 2>&1 || fail "No encuentro dnf."
  local free_mb
  free_mb=$(df --output=avail -BM / | tail -1 | tr -dc '0-9')
  ((free_mb >= 3000)) || fail "Hay poco espacio en disco (${free_mb} MB libres); se necesitan unos 3 GB."
}

install_packages() {
  local -a missing=()
  local package
  for package in gnome-shell gnome-session gdm nautilus gnome-shell-extension-dash-to-dock \
                 glibc-langpack-es flatpak curl dbus-daemon dconf; do
    rpm -q "$package" >/dev/null 2>&1 || missing+=("$package")
  done
  ((${#missing[@]})) || return 0
  curl -fsS --max-time 10 -o /dev/null https://mirrors.fedoraproject.org/ 2>/dev/null \
    || fail "No hay conexión a internet. Conecta el equipo y vuelve a intentarlo."
  dnf install -y "${missing[@]}" || fail "No se pudieron instalar: ${missing[*]}"
}

create_user() {
  if id "$LOGIN" >/dev/null 2>&1; then
    log "el usuario $LOGIN ya existe; se conserva su contraseña"
  else
    useradd --create-home --shell /bin/bash --comment "$FULL_NAME" "$LOGIN" || fail "No se pudo crear el usuario $LOGIN."
    printf '%s:%s\n' "$LOGIN" "$PASSWORD" | chpasswd || fail "No se pudo fijar la contraseña."
    mark "user-$LOGIN"
  fi
  # GDM offers the last session used on this PC; without this file a new
  # account would inherit whatever the owner of the machine runs.
  install -d -m 0755 /var/lib/AccountsService/users
  cat >"/var/lib/AccountsService/users/$LOGIN" <<EOF
[User]
Session=gnome
Language=es_CO.UTF-8
SystemAccount=false
EOF
  local home
  home=$(user_home)
  as_user mkdir -p "$home/.config"
  # Skips the first-run questionnaire of GNOME for this account.
  as_user sh -c "printf yes > '$home/.config/gnome-initial-setup-done'"
}

write_auto_sign_in() {
  [[ -f "$GDM_CONF" ]] || { PENDING+=("No encontré $GDM_CONF: el inicio automático quedó sin configurar."); return 0; }
  [[ -e "$GDM_CONF.glamour-backup" ]] || cp -p "$GDM_CONF" "$GDM_CONF.glamour-backup"
  local tmp
  tmp=$(mktemp)
  awk -v user="$LOGIN" -v on="$AUTO_SIGN_IN" '
    /^[[:space:]]*AutomaticLogin(Enable)?[[:space:]]*=/ { next }
    { print }
    /^\[daemon\]/ && on == 1 { print "AutomaticLoginEnable=True"; print "AutomaticLogin=" user }
  ' "$GDM_CONF" >"$tmp" && cat "$tmp" >"$GDM_CONF"
  rm -f "$tmp"
}

# Only touches the automatic sign-in when it was asked for, or when a previous
# run of this installer was the one that turned it on.
configure_auto_sign_in() {
  if ((AUTO_SIGN_IN)); then
    write_auto_sign_in && mark autologin
  elif marked autologin; then
    write_auto_sign_in && rm -f "$STATE_DIR/autologin"
  fi
}

set_timezone() {
  [[ "$(timedatectl show -p Timezone --value 2>/dev/null)" == "$TIMEZONE" ]] && return 0
  timedatectl set-timezone "$TIMEZONE" || PENDING+=("No se pudo poner la zona horaria $TIMEZONE.")
}

install_brave() {
  command -v brave-browser >/dev/null 2>&1 && return 0
  if [[ ! -e /etc/yum.repos.d/brave-browser.repo ]]; then
    curl -fsSL --max-time 30 -o /etc/yum.repos.d/brave-browser.repo "$BRAVE_REPO" \
      || fail "No se pudo descargar el repositorio de Brave."
  fi
  dnf install -y brave-browser || fail "No se pudo instalar Brave."
  mark installed-brave
}

browser_entry() { # desktop entry of the Brave installed on this PC
  local id
  for id in brave-browser com.brave.Browser brave-browser-beta com.brave.Browser.beta brave-browser-nightly; do
    [[ -e /usr/share/applications/$id.desktop ]] && { printf '%s.desktop' "$id"; return; }
  done
  printf 'brave-browser.desktop'
}

install_office() {
  flatpak info --system "$OFFICE_APP" >/dev/null 2>&1 && return 0
  flatpak remote-add --system --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo || fail "No se pudo agregar Flathub."
  # Fedora ships Flathub filtered and disabled until third-party sources are accepted.
  flatpak remote-modify --system --no-filter --enable flathub >/dev/null 2>&1
  flatpak install --system -y --noninteractive flathub "$OFFICE_APP" || fail "No se pudo instalar OnlyOffice."
  mark installed-office
}

install_files() {
  install -D -m 0755 "$DIR/launcher/glamour-app" "$LAUNCHER"
  local app
  for app in "${APPS[@]}"; do
    install -D -m 0644 "$DIR/assets/glamour-$app.svg" "$ICON_DIR/glamour-$app.svg"
  done
  gtk-update-icon-cache -q -f /usr/share/icons/hicolor >/dev/null 2>&1
  if [[ -d "$DIR/icons/$ICON_THEME" ]]; then
    rm -rf "${ICON_THEME_DIR:?}"
    cp -r "$DIR/icons/$ICON_THEME" "$ICON_THEME_DIR" && chmod -R a+rX "$ICON_THEME_DIR"
    gtk-update-icon-cache -q -f "$ICON_THEME_DIR" >/dev/null 2>&1
    command -v restorecon >/dev/null 2>&1 && restorecon -R "$ICON_THEME_DIR" >/dev/null 2>&1
    mark installed-icons
  fi
  install -D -m 0644 "${WALLPAPER:-$DIR/assets/wallpaper.jpg}" "$BACKGROUND" || fail "No se pudo copiar el fondo de pantalla."
  install -d -m 0755 "$CONFIG_DIR"
  cat >"$CONFIG_FILE" <<EOF
POS_URL='$POS_URL'
ADMIN_URL='$ADMIN_URL'
MUSIC_URL='$MUSIC_URL'
EOF
  chmod 0644 "$CONFIG_FILE"
  command -v restorecon >/dev/null 2>&1 && restorecon -R "$LAUNCHER" "$CONFIG_DIR" "$BACKGROUND_DIR" >/dev/null 2>&1

  local home applications
  home=$(user_home)
  applications=$home/.local/share/applications
  as_user mkdir -p "$applications"
  for app in "${APPS[@]}"; do
    sed "s|@WM_CLASS@|$(window_class "$(app_url "$app")")|" "$DIR/desktop/glamour-$app.desktop" \
      >"$applications/glamour-$app.desktop"
    chown "$LOGIN:$(id -gn "$LOGIN")" "$applications/glamour-$app.desktop"
    chmod 0644 "$applications/glamour-$app.desktop"
  done
}

dock_favorites() {
  local -a entries=(glamour-pos.desktop glamour-admin.desktop glamour-whatsapp.desktop
                    glamour-instagram.desktop glamour-tiktok.desktop glamour-music.desktop
                    "$(browser_entry)" "$OFFICE_APP.desktop" org.gnome.Nautilus.desktop)
  [[ -e /usr/share/applications/glamour-print-agent.desktop ]] && entries+=(glamour-print-agent.desktop)
  local list="" entry
  for entry in "${entries[@]}"; do list+="${list:+, }'$entry'"; done
  printf '[%s]' "$list"
}

configure_desktop() {
  as_user dbus-run-session -- dconf load / 2>/dev/null <<EOF || PENDING+=("No se pudo aplicar la configuración del escritorio.")
[org/gnome/shell]
enabled-extensions=['$DOCK_EXTENSION']
disable-user-extensions=false
favorite-apps=$(dock_favorites)
welcome-dialog-last-shown-version='999'

[org/gnome/shell/extensions/dash-to-dock]
dock-position='BOTTOM'
extend-height=false
dock-fixed=true
dash-max-icon-size=56
transparency-mode='FIXED'
background-opacity=0.4
custom-theme-shrink=false
running-indicator-style='DOTS'
click-action='minimize-or-previews'
show-trash=false
show-mounts=false
show-apps-at-top=false
disable-overview-on-startup=true
multi-monitor=true
hot-keys=false

[org/gnome/desktop/background]
picture-uri='file://$BACKGROUND'
picture-uri-dark='file://$BACKGROUND'
picture-options='zoom'

[org/gnome/desktop/screensaver]
picture-uri='file://$BACKGROUND'

[org/gnome/desktop/wm/preferences]
button-layout='appmenu:minimize,maximize,close'

[org/gnome/desktop/interface]
enable-hot-corners=false
$( [[ -f "$ICON_THEME_DIR/index.theme" ]] && printf "icon-theme='%s'" "$ICON_THEME" )
clock-format='12h'

[org/gnome/system/locale]
region='es_CO.UTF-8'
EOF
}

bundled_agent() { # path of the print agent installer shipped with this one
  local candidate
  for candidate in "$DIR"/glamour-print-agent-*.run "$DIR"/../../print-agent/dist/glamour-print-agent-*-linux-amd64.run; do
    [[ -f "$candidate" ]] && { printf '%s' "$candidate"; return 0; }
  done
  return 1
}

install_agent() {
  ((WITH_AGENT)) || return 0
  if systemctl cat "$AGENT_UNIT" >/dev/null 2>&1; then
    log "el agente de impresoras ya está instalado; no se toca"
    return 0
  fi
  local package
  package=$(bundled_agent) || { PENDING+=("Este instalador no trae el agente de impresoras: instálalo aparte."); return 0; }
  if bash "$package" --pos "$(origin_of "$POS_URL")" --admin "$(origin_of "$ADMIN_URL")" --si; then
    mark installed-agent
  else
    PENDING+=("El agente de impresoras no quedó instalado; vuelve a correr este instalador.")
  fi
}

verify() {
  local failures=0 home
  home=$(user_home)
  check() { # check "what" command…
    local what=$1; shift
    if "$@" >/dev/null 2>&1; then printf '   \033[32m✓\033[0m %s\n' "$what"
    else printf '   \033[31m✗\033[0m %s\n' "$what"; PENDING+=("Falló: $what"); failures=$((failures + 1)); fi
  }
  not_admin() { ! id -nG "$LOGIN" | tr ' ' '\n' | grep -qx wheel; }
  setting_has() { as_user dbus-run-session -- dconf read "$1" 2>/dev/null | grep -q -- "$2"; }
  check "usuario $LOGIN creado" id "$LOGIN"
  check "usuario sin permisos de administrador" not_admin
  check "sesión GNOME para $LOGIN" grep -q '^Session=gnome$' "/var/lib/AccountsService/users/$LOGIN"
  check "barra de aplicaciones activada" setting_has /org/gnome/shell/enabled-extensions "$DOCK_EXTENSION"
  check "accesos en la barra" setting_has /org/gnome/shell/favorite-apps glamour-pos.desktop
  check "fondo de pantalla" setting_has /org/gnome/desktop/background/picture-uri "$BACKGROUND"
  if [[ -d "$DIR/icons/$ICON_THEME" ]]; then
    check "iconos estilo macOS" setting_has /org/gnome/desktop/interface/icon-theme "$ICON_THEME"
  fi
  check "acceso GLAMOUR POS" test -f "$home/.local/share/applications/glamour-pos.desktop"
  check "acceso GLAMOUR Admin" test -f "$home/.local/share/applications/glamour-admin.desktop"
  check "lanzador de las apps" test -x "$LAUNCHER"
  check "Brave" command -v brave-browser
  check "OnlyOffice" flatpak info --system "$OFFICE_APP"
  if ((WITH_AGENT)); then
    check "agente de impresoras en marcha" systemctl is-active --quiet "$AGENT_UNIT"
  fi
  return "$failures"
}

finish() {
  local text="Listo. El equipo quedó preparado para «$FULL_NAME».

Ahora:
 1. Cierra esta sesión y entra con el usuario «$LOGIN».
 2. Abre GLAMOUR POS o GLAMOUR Admin desde la barra de abajo e inicia sesión.
 3. Para la impresora: en el POS entra a Impresoras y sigue «Emparejar»."
  if ((${#PENDING[@]})); then
    text+=$'\n\nQuedó pendiente:'
    local item
    for item in "${PENDING[@]}"; do text+=$'\n • '"$item"; done
  fi
  printf '\n%s\n\n' "$text"
  if gui; then
    if ((${#PENDING[@]})); then dialog --warning --title="GLAMOUR" --width=520 --text="$text"
    else dialog --info --title="GLAMOUR" --width=520 --text="$text"; fi
  fi
}

run_install() {
  step 3 "Revisando el equipo…"; check_system
  step 8 "Instalando lo que falta del escritorio…"; install_packages
  step 30 "Creando el usuario…"; create_user; configure_auto_sign_in; set_timezone
  step 38 "Instalando el navegador Brave…"; install_brave
  step 55 "Instalando OnlyOffice…"; install_office
  step 80 "Poniendo los accesos y el fondo de pantalla…"; install_files
  step 88 "Instalando el agente de impresoras…"; install_agent
  step 94 "Armando la barra de aplicaciones…"; configure_desktop
  step 98 "Comprobando que todo quedó bien…"; verify
  step 100 "Listo"
}

# ── Uninstall ───────────────────────────────────────────────────────────────
uninstall() {
  valid_login "$LOGIN" || fail "usuario inválido: $LOGIN"
  if id "$LOGIN" >/dev/null 2>&1; then
    if marked "user-$LOGIN"; then
      if confirm "¿Borrar el usuario «$LOGIN» con todos sus archivos?"; then
        loginctl terminate-user "$LOGIN" >/dev/null 2>&1
        userdel --remove "$LOGIN" && log "usuario $LOGIN borrado"
        rm -f "/var/lib/AccountsService/users/$LOGIN" "$STATE_DIR/user-$LOGIN"
      fi
    else
      local home app
      home=$(user_home)
      for app in "${APPS[@]}"; do rm -f "$home/.local/share/applications/glamour-$app.desktop"; done
      as_user dbus-run-session -- dconf reset -f /org/gnome/shell/extensions/dash-to-dock/ 2>/dev/null
      log "accesos de $LOGIN quitados; el usuario no lo creó este instalador y se conserva"
    fi
  fi
  if marked autologin; then AUTO_SIGN_IN=0; write_auto_sign_in; rm -f "$STATE_DIR/autologin"; fi

  local others
  others=$(find "$STATE_DIR" -maxdepth 1 -name 'user-*' 2>/dev/null | head -1)
  if [[ -z "$others" ]]; then
    local app
    rm -f "$LAUNCHER"
    for app in "${APPS[@]}"; do rm -f "$ICON_DIR/glamour-$app.svg"; done
    rm -rf "$CONFIG_DIR" "$BACKGROUND_DIR"
    if marked installed-icons; then rm -rf "${ICON_THEME_DIR:?}"; rm -f "$STATE_DIR/installed-icons"; fi
    gtk-update-icon-cache -q -f /usr/share/icons/hicolor >/dev/null 2>&1
    if ((PURGE)); then
      if marked installed-brave; then dnf remove -y brave-browser && rm -f /etc/yum.repos.d/brave-browser.repo; fi
      if marked installed-office; then flatpak uninstall --system -y --noninteractive "$OFFICE_APP"; fi
      if marked installed-agent; then
        local package
        package=$(bundled_agent) && bash "$package" --desinstalar --si
      fi
      rm -rf "$STATE_DIR"
    fi
  fi
  log "desinstalación terminada"
}

# ── Menu ────────────────────────────────────────────────────────────────────
MENU_KEYS=(install addresses repair printer check uninstall quit)
MENU_LABELS=(
  "Instalar todo en este equipo (recomendado)"
  "Cambiar las direcciones del POS y del panel"
  "Reparar los accesos y la barra de un usuario"
  "Impresoras: instalar el agente o agregar la etiquetadora"
  "Comprobar que todo está bien"
  "Desinstalar"
  "Salir"
)

load_previous() { # defaults from an earlier run of this installer
  local marker
  marker=$(find "$STATE_DIR" -maxdepth 1 -name 'user-*' 2>/dev/null | sort | head -1)
  [[ -n "$marker" && "$LOGIN" == caja ]] && LOGIN=${marker##*/user-}
  if [[ -r "$CONFIG_FILE" ]]; then
    local saved_pos saved_admin
    saved_pos=$(sed -n "s/^POS_URL='\(.*\)'$/\1/p" "$CONFIG_FILE")
    saved_admin=$(sed -n "s/^ADMIN_URL='\(.*\)'$/\1/p" "$CONFIG_FILE")
    POS_URL=${POS_URL:-$saved_pos}
    ADMIN_URL=${ADMIN_URL:-$saved_admin}
  fi
}

choose_action() { # → one of MENU_KEYS on stdout
  local i picked
  if gui; then
    local -a rows=()
    for i in "${!MENU_KEYS[@]}"; do rows+=("${MENU_KEYS[$i]}" "${MENU_LABELS[$i]}"); done
    picked=$(dialog --list --title="GLAMOUR · Instalador del equipo" --width=560 --height=380 \
      --text="¿Qué quieres hacer?" --column=key --column="Opción" --hide-column=1 --print-column=1 \
      --hide-header --ok-label="Continuar" --cancel-label="Salir" "${rows[@]}") || picked=quit
    printf '%s' "${picked:-quit}"
    return
  fi
  {
    printf '\n\033[1;35m  GLAMOUR · Instalador del equipo\033[0m\n\n'
    for i in "${!MENU_KEYS[@]}"; do printf '   %d) %s\n' "$((i + 1))" "${MENU_LABELS[$i]}"; done
    printf '\n'
  } >&2
  read -r -p "  Elige una opción [1]: " picked
  picked=${picked:-1}
  if [[ "$picked" =~ ^[0-9]+$ ]] && ((picked >= 1 && picked <= ${#MENU_KEYS[@]})); then
    printf '%s' "${MENU_KEYS[$((picked - 1))]}"
  else
    printf 'invalid'
  fi
}

notify() { # notify "text": a result the person has to read
  printf '\n%s\n' "$1"
  if gui; then dialog --info --title="GLAMOUR" --width=520 --text="$1"; fi
}

require_user() { # the account the other options work on
  if ! gui && ! ((ASSUME_YES)); then LOGIN=$(ask "Usuario del equipo [$LOGIN]:" "$LOGIN"); fi
  valid_login "$LOGIN" && id "$LOGIN" >/dev/null 2>&1 && return 0
  notify "El usuario «$LOGIN» no existe en este equipo. Usa primero «Instalar todo»."
  return 1
}

install_all() {
  PENDING=()
  collect_answers || return 1
  if gui; then
    exec {PROGRESS_FD}> >(dialog --progress --title="GLAMOUR" --width=460 --no-cancel --auto-close \
      --text="Empezando…" --percentage=0)
  fi
  run_install
  if [[ -n "$PROGRESS_FD" ]]; then exec {PROGRESS_FD}>&-; PROGRESS_FD=""; fi
  finish
  ((${#PENDING[@]} == 0))
}

change_addresses() {
  require_user || return 1
  if gui; then
    local answer typed_pos typed_admin
    answer=$(dialog --forms --title="GLAMOUR · Direcciones" --width=520 --separator=$'\t' \
      --text="Deja en blanco la que no cambia.\n\nPOS: $POS_URL\nPanel: $ADMIN_URL" \
      --add-entry="POS" --add-entry="Panel admin") || return 1
    IFS=$'\t' read -r typed_pos typed_admin <<<"$answer"
    POS_URL=${typed_pos:-$POS_URL}
    ADMIN_URL=${typed_admin:-$ADMIN_URL}
  else
    POS_URL=$(ask "Dirección del POS [$POS_URL]:" "$POS_URL")
    ADMIN_URL=$(ask "Dirección del panel admin [$ADMIN_URL]:" "$ADMIN_URL")
  fi
  if ! valid_url "$POS_URL" || ! valid_url "$ADMIN_URL"; then
    notify "Las direcciones deben empezar por http:// o https://. No se cambió nada."
    return 1
  fi
  install_files
  notify "Direcciones guardadas. Cierra las ventanas del POS y del panel y vuelve a abrirlas."
}

repair_desktop() {
  require_user || return 1
  if ! valid_url "$POS_URL" || ! valid_url "$ADMIN_URL"; then
    notify "Faltan las direcciones del POS y del panel. Usa «Cambiar las direcciones» primero."
    return 1
  fi
  PENDING=()
  install_files
  configure_desktop
  if ((${#PENDING[@]})); then notify "No se pudo reparar: ${PENDING[*]}"; return 1; fi
  notify "Accesos y barra de «$LOGIN» reparados. Se ven al volver a iniciar sesión."
}

printer_setup() {
  local package
  if ! systemctl cat "$AGENT_UNIT" >/dev/null 2>&1; then
    if ! valid_url "$POS_URL" || ! valid_url "$ADMIN_URL"; then
      notify "Faltan las direcciones del POS y del panel. Usa «Cambiar las direcciones» primero."
      return 1
    fi
    PENDING=()
    WITH_AGENT=1
    install_agent
    if ((${#PENDING[@]})); then notify "${PENDING[*]}"; return 1; fi
    notify "Agente de impresoras instalado. Empareja la impresora desde el POS → Impresoras."
    return 0
  fi
  package=$(bundled_agent) || { notify "Este instalador no trae el agente de impresoras."; return 1; }
  if [[ -t 0 ]]; then
    bash "$package" --impresora
  else
    notify "Conecta y enciende la etiquetadora, abre una terminal y ejecuta:\n\nsudo bash $0 --printer"
  fi
}

check_all() {
  require_user || return 1
  PENDING=()
  local report
  report=$(verify 2>&1 | sed 's/\x1b\[[0-9;]*m//g')
  if ((${#PENDING[@]} == 0)) && ! grep -q '✗' <<<"$report"; then
    notify "Todo está bien en este equipo para «$LOGIN»."$'\n\n'"$report"
  else
    notify "Hay cosas por arreglar. Prueba «Reparar los accesos y la barra»."$'\n\n'"$report"
    return 1
  fi
}

run_action() {
  case "$1" in
    install) install_all ;;
    addresses) change_addresses ;;
    repair) repair_desktop ;;
    printer) printer_setup ;;
    check) check_all ;;
    uninstall) require_user && uninstall ;;
    invalid) warn "opción no válida" ;;
  esac
}

# ── Main ────────────────────────────────────────────────────────────────────
load_previous

if [[ -n "$ACTION" ]]; then
  ((ASSUME_YES)) || start_gui
  run_action "$ACTION"
  exit $?
fi

if ((ASSUME_YES)) || [[ ! -t 0 && -z "$CALLER" ]]; then
  install_all
  exit $?
fi

start_gui
while true; do
  action=$(choose_action)
  [[ "$action" == quit ]] && break
  run_action "$action"
done
