#!/usr/bin/env bash
# Prepares a Fedora Workstation PC for a branch employee (operator in the admin
# panel, cashier in the POS): a standard user with a macOS-like GNOME desktop,
# a dock with the GLAMOUR apps, Google Chrome, OnlyOffice and the print agent.
#
#   sudo ./install.sh                         # terminal menu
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
#   --no-ad-blocker         do not force the ad blocker into Chrome (it is a
#                           system policy: it reaches every account on the PC)
#   --yes                   no questions; fails if something required is missing
#   --uninstall             remove what this installer set up for --user
#   --purge                 with --uninstall: also remove Chrome, OnlyOffice and the
#                           agent when this installer was the one that installed them
#
# Safe to run again: every step checks what is already in place.
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE_DIR=/var/lib/glamour-workstation
CONFIG_DIR=/etc/glamour-workstation
CONFIG_FILE=$CONFIG_DIR/config
LOG=/var/log/glamour-workstation.log
LAUNCHER=/usr/local/bin/glamour-app
ICON_DIR=/usr/share/icons/hicolor/scalable/apps
ICON_THEME=WhiteSur
ICON_THEME_DIR=/usr/share/icons/$ICON_THEME
BACKGROUND_DIR=/usr/share/backgrounds/glamour
BACKGROUND=$BACKGROUND_DIR/wallpaper.jpg
GDM_CONF=/etc/gdm/custom.conf
SHELL_EXTENSIONS=(dash-to-dock@micxgx.gmail.com blur-my-shell@aunetx just-perfection-desktop@just-perfection)
OFFICE_APP=org.onlyoffice.desktopeditors
CHROME_SOURCE=/etc/yum.repos.d/google-chrome.repo
CHROME_POLICY=/etc/opt/chrome/policies/managed/glamour-workstation.json
AD_BLOCKER="ddkjiahejlhfcafbddmgiahcphecmpfh;https://clients2.google.com/service/update2/crx"
AGENT_UNIT=glamour-print-agent.service
APPS=(pos admin whatsapp instagram tiktok chatgpt youtube printers)
WHATSAPP_URL="https://web.whatsapp.com/"
INSTAGRAM_URL="https://www.instagram.com/"
TIKTOK_URL="https://www.tiktok.com/"
ASSISTANT_URL="https://chatgpt.com/"
VIDEO_URL="https://www.youtube.com/"
PRINTERS_URL="http://127.0.0.1:9123/"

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
WITH_AD_BLOCKER=1
ASSUME_YES=0
PURGE=0
ACTION=""
PENDING=()
STEP_INDEX=0
STEP_TOTAL=9

BOLD=$'\033[1m'; DIM=$'\033[2m'; PINK=$'\033[1;35m'; GREEN=$'\033[32m'; RED=$'\033[31m'; YELLOW=$'\033[33m'; RESET=$'\033[0m'

# The terminal the person is looking at. Step output goes to the log, so
# messages for the person are written here.
exec 3>&1

say() { printf '%s\n' "$*" >&3; }
log() { printf '  %s\n' "$*" >&3; }
warn() { printf '  %s!%s %s\n' "$YELLOW" "$RESET" "$*" >&3; }
fail() { printf '\n  %s✗ %s%s\n\n' "$RED" "$*" "$RESET" >&3; exit 1; }

ARGS=("$@")

usage() { sed -n '2,29p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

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
    --no-ad-blocker) WITH_AD_BLOCKER=0; shift ;;
    --yes|-y) ASSUME_YES=1; shift ;;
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
    say "  Esta cuenta no es administradora: escribe la contraseña de quien administra el equipo."
    pkexec bash "$self" "$@"
    local status=$?
    ((status == 126 || status == 127)) || exit "$status"
  fi
  fail "Hace falta una cuenta administradora. Entra con ella y ejecuta: sudo bash $self"
}

if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
  become_root "${ARGS[@]}"
fi

# ── Helpers ─────────────────────────────────────────────────────────────────
ask() { # ask "question" [default] → answer on stdout
  local reply
  if ((ASSUME_YES)) || [[ ! -t 0 ]]; then printf '%s' "${2:-}"; return; fi
  read -r -p "  $1 " reply
  printf '%s' "${reply:-${2:-}}"
}

confirm() { # confirm "question" → 0 on yes
  ((ASSUME_YES)) && return 0
  [[ -t 0 ]] || return 1
  local reply
  read -r -p "  $1 [s/N] " reply
  [[ "$reply" =~ ^[sSyY] ]]
}

notify() { printf '\n  %s\n' "$1" >&3; }

mark() { mkdir -p "$STATE_DIR" && touch "$STATE_DIR/$1"; }
marked() { [[ -e "$STATE_DIR/$1" ]]; }
user_home() { getent passwd "$LOGIN" | cut -d: -f6; }
# A clean environment: root's XDG_RUNTIME_DIR and D-Bus address must not leak
# into commands that write the user's own settings.
as_user() {
  runuser -u "$LOGIN" -- env -i HOME="$(user_home)" USER="$LOGIN" LOGNAME="$LOGIN" \
    PATH=/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 "$@"
}
# Runs a settings command as the user. While the account is signed in, the
# running session owns its settings and overwrites anything written behind its
# back, so the command has to go through that session's own bus.
user_settings() {
  local runtime
  runtime=/run/user/$(id -u "$LOGIN")
  if [[ -S "$runtime/bus" ]]; then
    runuser -u "$LOGIN" -- env -i HOME="$(user_home)" USER="$LOGIN" LOGNAME="$LOGIN" \
      PATH=/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 XDG_RUNTIME_DIR="$runtime" \
      DBUS_SESSION_BUS_ADDRESS="unix:path=$runtime/bus" "$@"
  else
    as_user dbus-run-session -- "$@"
  fi
}
origin_of() { printf '%s' "$1" | sed -E 's#^(https?://[^/]+).*#\1#'; }

app_url() {
  case "$1" in
    pos) printf '%s' "$POS_URL" ;;
    admin) printf '%s' "$ADMIN_URL" ;;
    whatsapp) printf '%s' "$WHATSAPP_URL" ;;
    instagram) printf '%s' "$INSTAGRAM_URL" ;;
    tiktok) printf '%s' "$TIKTOK_URL" ;;
    chatgpt) printf '%s' "$ASSISTANT_URL" ;;
    youtube) printf '%s' "$VIDEO_URL" ;;
    printers) printf '%s' "$PRINTERS_URL" ;;
  esac
}

# Chrome names an app window after its address (host, "_", path with "/" as
# "_"), and the dock ties a running window to its launcher through that name.
window_class() {
  local rest=${1#*://} host path
  host=${rest%%[/?#]*}
  host=${host%%:*}
  path=${rest#"${rest%%[/?#]*}"}
  path=${path%%[?#]*}
  path=${path:-/}
  printf 'chrome-%s_%s-Default' "$host" "${path//\//_}"
}

valid_login() { [[ "$1" =~ ^[a-z][a-z0-9_-]{1,30}$ ]]; }
valid_url() { [[ "$1" =~ ^https?://[^[:space:]/]+ ]]; }

banner() {
  local version="dev"
  [[ -r "$DIR/VERSION" ]] && version=$(<"$DIR/VERSION")
  {
    printf '\n  %s╭────────────────────────────────────────────────╮%s\n' "$PINK" "$RESET"
    printf '  %s│%s   %sGLAMOUR%s · Instalador del equipo   %s%-10s%s %s│%s\n' \
      "$PINK" "$RESET" "$BOLD" "$RESET" "$DIM" "v$version" "$RESET" "$PINK" "$RESET"
    printf '  %s╰────────────────────────────────────────────────╯%s\n\n' "$PINK" "$RESET"
  } >&3
}

run_step() { # run_step "what is happening" function
  STEP_INDEX=$((STEP_INDEX + 1))
  printf '  %s[%d/%d]%s %s… ' "$DIM" "$STEP_INDEX" "$STEP_TOTAL" "$RESET" "$1" >&3
  printf '\n== %s ==\n' "$1" >>"$LOG"
  if "$2" >>"$LOG" 2>&1; then printf '%s✓%s\n' "$GREEN" "$RESET" >&3
  else printf '%s✗%s\n' "$RED" "$RESET" >&3; fi
}

# ── Questions ───────────────────────────────────────────────────────────────
collect_answers() {
  if [[ -n "$PASSWORD_FILE" ]]; then
    [[ -r "$PASSWORD_FILE" ]] || fail "no puedo leer $PASSWORD_FILE"
    IFS= read -r PASSWORD <"$PASSWORD_FILE"
  fi
  if ! ((ASSUME_YES)); then
    say "  ${BOLD}1 de 3 · ¿Quién va a usar este equipo?${RESET}"
    FULL_NAME=$(ask "Nombre [${FULL_NAME:-Caja}]:" "${FULL_NAME:-Caja}")
    LOGIN=$(ask "Usuario del equipo [$LOGIN]:" "$LOGIN")
    if [[ -z "$PASSWORD" && -t 0 ]] && ! id "$LOGIN" >/dev/null 2>&1; then
      local again
      read -r -s -p "  Contraseña del equipo: " PASSWORD; echo
      read -r -s -p "  Repite la contraseña: " again; echo
      [[ "$PASSWORD" == "$again" ]] || { notify "Las contraseñas no coinciden. No se instaló nada."; return 1; }
    fi
    if confirm "¿Entrar al escritorio sin pedir contraseña al encender?"; then AUTO_SIGN_IN=1; fi
    say ""
    say "  ${BOLD}2 de 3 · Direcciones del sistema${RESET}"
    POS_URL=$(ask "POS${POS_URL:+ [$POS_URL]}:" "$POS_URL")
    ADMIN_URL=$(ask "Panel admin${ADMIN_URL:+ [$ADMIN_URL]}:" "$ADMIN_URL")
  fi
  FULL_NAME=${FULL_NAME:-Caja}

  valid_login "$LOGIN" || { notify "El usuario «$LOGIN» no sirve: usa minúsculas, números y guiones, empezando por letra."; return 1; }
  valid_url "$POS_URL" || { notify "La dirección del POS debe empezar por http:// o https://"; return 1; }
  valid_url "$ADMIN_URL" || { notify "La dirección del panel debe empezar por http:// o https://"; return 1; }
  if id "$LOGIN" >/dev/null 2>&1; then
    if ! marked "user-$LOGIN" && ! ((EXISTING_USER)); then
      notify "El usuario «$LOGIN» ya existe y no lo creó este instalador. Elige otro nombre, o usa --existing-user si de verdad quieres cambiarle el escritorio."
      return 1
    fi
  else
    [[ -n "$PASSWORD" ]] || { notify "Falta la contraseña del usuario «$LOGIN»."; return 1; }
  fi

  say ""
  say "  ${BOLD}3 de 3 · Resumen${RESET}"
  say "    Persona      $FULL_NAME (usuario $LOGIN)"
  say "    POS          $POS_URL"
  say "    Panel        $ADMIN_URL"
  say "    Apps         WhatsApp, Instagram, TikTok, ChatGPT, YouTube"
  say "    Programas    Google Chrome, OnlyOffice, agente de impresoras"
  say "    Al encender  $( ((AUTO_SIGN_IN)) && echo 'entra directo' || echo 'pide contraseña')"
  say ""
  say "    ${DIM}Tarda entre 5 y 15 minutos según la conexión.${RESET}"
  say ""
  confirm "¿Instalar?"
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
  for package in gnome-shell gnome-session gdm nautilus glibc-langpack-es flatpak curl dbus-daemon dconf \
                 gnome-shell-extension-dash-to-dock gnome-shell-extension-blur-my-shell \
                 gnome-shell-extension-just-perfection rsms-inter-fonts; do
    rpm -q "$package" >/dev/null 2>&1 || missing+=("$package")
  done
  ((${#missing[@]})) || return 0
  curl -fsS --max-time 10 -o /dev/null https://mirrors.fedoraproject.org/ 2>/dev/null \
    || fail "No hay conexión a internet. Conecta el equipo y vuelve a intentarlo."
  dnf install -y "${missing[@]}" || fail "No se pudieron instalar: ${missing[*]}"
}

create_user() {
  if id "$LOGIN" >/dev/null 2>&1; then
    echo "user $LOGIN already exists; password kept"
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
  configure_auto_sign_in
  set_timezone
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

chrome_binary() { command -v google-chrome-stable || command -v google-chrome; }

install_chrome() {
  if ! chrome_binary >/dev/null 2>&1; then
    if [[ ! -e "$CHROME_SOURCE" ]]; then
      cat >"$CHROME_SOURCE" <<'EOF'
[google-chrome]
name=google-chrome
baseurl=https://dl.google.com/linux/chrome/rpm/stable/x86_64
enabled=1
gpgcheck=1
gpgkey=https://dl.google.com/linux/linux_signing_key.pub
EOF
    fi
    dnf install -y --enablerepo=google-chrome google-chrome-stable || fail "No se pudo instalar Google Chrome."
    mark installed-chrome
  fi
  # Chrome has no ad blocker of its own and takes forced extensions only from
  # a system policy, so this one reaches every account on the PC.
  if ((WITH_AD_BLOCKER)); then
    install -d -m 0755 "$(dirname "$CHROME_POLICY")"
    printf '{\n  "ExtensionInstallForcelist": ["%s"]\n}\n' "$AD_BLOCKER" >"$CHROME_POLICY"
    chmod 0644 "$CHROME_POLICY"
    mark ad-blocker
  fi
}

install_office() {
  flatpak info --system "$OFFICE_APP" >/dev/null 2>&1 && return 0
  flatpak remote-add --system --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo \
    || fail "No se pudo agregar Flathub."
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
EOF
  chmod 0644 "$CONFIG_FILE"
  command -v restorecon >/dev/null 2>&1 && restorecon -R "$LAUNCHER" "$CONFIG_DIR" "$BACKGROUND_DIR" >/dev/null 2>&1

  local home applications
  home=$(user_home)
  applications=$home/.local/share/applications
  as_user mkdir -p "$applications"
  rm -f "$applications"/glamour-*.desktop
  for app in "${APPS[@]}"; do
    sed "s|@WM_CLASS@|$(window_class "$(app_url "$app")")|" "$DIR/desktop/glamour-$app.desktop" \
      >"$applications/glamour-$app.desktop"
    chown "$LOGIN:$(id -gn "$LOGIN")" "$applications/glamour-$app.desktop"
    chmod 0644 "$applications/glamour-$app.desktop"
  done
  # Same id as Chrome's own launcher, so this one replaces it for the account
  # and plain Chrome also starts with the flags that keep its storage small.
  sed -e 's|^Exec=/usr/bin/google-chrome-stable|Exec=/usr/local/bin/glamour-app browser|' \
    /usr/share/applications/google-chrome.desktop >"$applications/google-chrome.desktop" 2>/dev/null
  chown "$LOGIN:$(id -gn "$LOGIN")" "$applications/google-chrome.desktop"
  limit_storage
}

# Keeps what the account stores small: one Chrome profile for every app (earlier
# versions kept one per app) and a weekly sweep of ~/.cache.
limit_storage() {
  local home
  home=$(user_home)
  if ! pgrep -u "$LOGIN" -f 'glamour-workstation/' >/dev/null 2>&1; then
    rm -rf "$home/.local/share/glamour-workstation"
  fi
  as_user mkdir -p "$home/.config/user-tmpfiles.d" "$home/.config/systemd/user/timers.target.wants"
  as_user sh -c "printf 'e %%h/.cache - - - 7d\n' > '$home/.config/user-tmpfiles.d/glamour-workstation.conf'"
  as_user ln -sf /usr/lib/systemd/user/systemd-tmpfiles-clean.timer \
    "$home/.config/systemd/user/timers.target.wants/systemd-tmpfiles-clean.timer"
  dnf clean packages >/dev/null 2>&1
  return 0
}

quoted_list() { # quoted_list a b c → ['a', 'b', 'c']
  local list="" item
  for item in "$@"; do list+="${list:+, }'$item'"; done
  printf '[%s]' "$list"
}

dock_favorites() {
  local -a entries=(org.gnome.Nautilus.desktop glamour-pos.desktop glamour-admin.desktop
                    glamour-whatsapp.desktop glamour-instagram.desktop glamour-tiktok.desktop
                    glamour-chatgpt.desktop glamour-youtube.desktop
                    google-chrome.desktop "$OFFICE_APP.desktop" glamour-printers.desktop)
  quoted_list "${entries[@]}"
}

# The look: always dark and spare. A small blurred dock, a translucent top bar
# with only the clock and the status menu, window buttons on the right, Inter.
configure_desktop() {
  user_settings dconf load / 2>/dev/null <<EOF || PENDING+=("No se pudo aplicar la configuración del escritorio.")
[org/gnome/shell]
enabled-extensions=$(quoted_list "${SHELL_EXTENSIONS[@]}")
disable-user-extensions=false
favorite-apps=$(dock_favorites)
welcome-dialog-last-shown-version='999'

[org/gnome/shell/extensions/dash-to-dock]
dock-position='BOTTOM'
extend-height=false
dock-fixed=true
dash-max-icon-size=46
icon-size-fixed=true
always-center-icons=true
transparency-mode='FIXED'
custom-background-color=true
background-color='rgb(14,14,18)'
background-opacity=0.45
custom-theme-shrink=true
running-indicator-style='DOTS'
custom-theme-customize-running-dots=true
custom-theme-running-dots-color='#ffffff'
custom-theme-running-dots-border-width=0
click-action='minimize-or-previews'
scroll-action='cycle-windows'
show-trash=false
show-mounts=false
show-show-apps-button=true
show-apps-at-top=false
show-icons-emblems=false
disable-overview-on-startup=true
multi-monitor=true
hot-keys=false

[org/gnome/shell/extensions/blur-my-shell/dash-to-dock]
blur=true
override-background=true
style-dash-to-dock=0
static-blur=true

[org/gnome/shell/extensions/blur-my-shell/panel]
blur=true
override-background=true
static-blur=true

[org/gnome/shell/extensions/just-perfection]
clock-menu-position=1
clock-menu-position-offset=20
activities-button=false
keyboard-layout=false
accessibility-menu=false
quick-settings-dark-mode=false
world-clock=false
weather=false
window-demands-attention-focus=true
startup-status=0
support-notifier-type=0

[org/gnome/desktop/background]
picture-uri='file://$BACKGROUND'
picture-uri-dark='file://$BACKGROUND'
picture-options='zoom'

[org/gnome/desktop/screensaver]
picture-uri='file://$BACKGROUND'

[org/gnome/desktop/wm/preferences]
button-layout='appmenu:minimize,maximize,close'
titlebar-font='Inter Semi-Bold 11'

[org/gnome/mutter]
center-new-windows=true
edge-tiling=true

[org/gnome/desktop/interface]
enable-hot-corners=false
clock-format='12h'
clock-show-weekday=true
font-name='Inter 11'
document-font-name='Inter 11'
accent-color='slate'
color-scheme='prefer-dark'
gtk-theme='Adwaita-dark'
$( [[ -f "$ICON_THEME_DIR/index.theme" ]] && printf "icon-theme='%s'" "$ICON_THEME" )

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
    echo "print agent already installed; left as it is"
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
    if "$@" >/dev/null 2>&1; then printf '    %s✓%s %s\n' "$GREEN" "$RESET" "$what" >&3
    else printf '    %s✗%s %s\n' "$RED" "$RESET" "$what" >&3; PENDING+=("Falló: $what"); failures=$((failures + 1)); fi
  }
  not_admin() { ! id -nG "$LOGIN" | tr ' ' '\n' | grep -qx wheel; }
  setting_has() { user_settings dconf read "$1" 2>/dev/null | grep -q -- "$2"; }
  check "usuario $LOGIN creado" id "$LOGIN"
  check "usuario sin permisos de administrador" not_admin
  check "sesión GNOME para $LOGIN" grep -q '^Session=gnome$' "/var/lib/AccountsService/users/$LOGIN"
  check "barra de aplicaciones activada" setting_has /org/gnome/shell/enabled-extensions "${SHELL_EXTENSIONS[0]}"
  check "accesos en la barra" setting_has /org/gnome/shell/favorite-apps glamour-pos.desktop
  check "fondo de pantalla" setting_has /org/gnome/desktop/background/picture-uri "$BACKGROUND"
  if [[ -d "$DIR/icons/$ICON_THEME" ]]; then
    check "iconos estilo macOS" setting_has /org/gnome/desktop/interface/icon-theme "$ICON_THEME"
  fi
  local app
  for app in "${APPS[@]}"; do
    check "acceso $app" test -f "$home/.local/share/applications/glamour-$app.desktop"
  done
  check "lanzador de las apps" test -x "$LAUNCHER"
  check "Google Chrome" chrome_binary
  check "OnlyOffice" flatpak info --system "$OFFICE_APP"
  if ((WITH_AGENT)); then
    check "agente de impresoras en marcha" systemctl is-active --quiet "$AGENT_UNIT"
  fi
  return "$failures"
}

finish() {
  say ""
  if ((${#PENDING[@]})); then
    say "  ${YELLOW}Terminó con pendientes:${RESET}"
    local item
    for item in "${PENDING[@]}"; do say "    • $item"; done
    say "    ${DIM}Detalle en $LOG${RESET}"
  else
    say "  ${GREEN}${BOLD}Listo.${RESET} El equipo quedó preparado para «$FULL_NAME»."
  fi
  say ""
  say "  Ahora:"
  say "    1. Cierra esta sesión y entra con el usuario «$LOGIN»."
  say "    2. Abre GLAMOUR POS o GLAMOUR Admin desde la barra de abajo."
  say "    3. Para la impresora: en el POS entra a Impresoras → Emparejar."
  say ""
}

run_install() {
  STEP_INDEX=0
  run_step "Revisando el equipo" check_system
  run_step "Instalando el escritorio" install_packages
  run_step "Creando el usuario" create_user
  run_step "Instalando Google Chrome" install_chrome
  run_step "Instalando OnlyOffice" install_office
  run_step "Poniendo accesos, iconos y fondo" install_files
  run_step "Instalando el agente de impresoras" install_agent
  run_step "Armando el escritorio" configure_desktop
  STEP_INDEX=$((STEP_INDEX + 1))
  say "  ${DIM}[$STEP_INDEX/$STEP_TOTAL]${RESET} Comprobando:"
  verify
}

# ── Uninstall ───────────────────────────────────────────────────────────────
uninstall() {
  valid_login "$LOGIN" || fail "usuario inválido: $LOGIN"
  if id "$LOGIN" >/dev/null 2>&1; then
    if marked "user-$LOGIN"; then
      if confirm "¿Borrar el usuario «$LOGIN» con todos sus archivos?"; then
        loginctl terminate-user "$LOGIN" >/dev/null 2>&1
        userdel --remove "$LOGIN" >>"$LOG" 2>&1 && log "usuario $LOGIN borrado"
        rm -f "/var/lib/AccountsService/users/$LOGIN" "$STATE_DIR/user-$LOGIN"
      fi
    else
      local home
      home=$(user_home)
      rm -f "$home"/.local/share/applications/glamour-*.desktop "$home/.local/share/applications/google-chrome.desktop" \
            "$home/.config/user-tmpfiles.d/glamour-workstation.conf"
      user_settings dconf reset -f /org/gnome/shell/extensions/dash-to-dock/ 2>/dev/null
      log "accesos de $LOGIN quitados; el usuario no lo creó este instalador y se conserva"
    fi
  fi
  if marked autologin; then AUTO_SIGN_IN=0; write_auto_sign_in; rm -f "$STATE_DIR/autologin"; fi

  local others
  others=$(find "$STATE_DIR" -maxdepth 1 -name 'user-*' 2>/dev/null | head -1)
  if [[ -z "$others" ]]; then
    rm -f "$LAUNCHER" "$ICON_DIR"/glamour-*.svg
    rm -rf "$CONFIG_DIR" "$BACKGROUND_DIR"
    if marked installed-icons; then rm -rf "${ICON_THEME_DIR:?}"; rm -f "$STATE_DIR/installed-icons"; fi
    if marked ad-blocker; then rm -f "$CHROME_POLICY" "$STATE_DIR/ad-blocker"; fi
    gtk-update-icon-cache -q -f /usr/share/icons/hicolor >/dev/null 2>&1
    if ((PURGE)); then
      if marked installed-chrome; then dnf remove -y google-chrome-stable >>"$LOG" 2>&1; fi
      if marked installed-office; then flatpak uninstall --system -y --noninteractive "$OFFICE_APP" >>"$LOG" 2>&1; fi
      if marked installed-agent; then
        local package
        package=$(bundled_agent) && bash "$package" --desinstalar --si >>"$LOG" 2>&1
      fi
      rm -rf "$STATE_DIR"
    fi
  fi
  log "desinstalación terminada"
}

# ── Menu ────────────────────────────────────────────────────────────────────
MENU_KEYS=(install addresses repair printer check uninstall quit)
MENU_LABELS=(
  "Instalar todo en este equipo"
  "Cambiar las direcciones del POS y del panel"
  "Reparar los accesos y el escritorio de un usuario"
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
  {
    for i in "${!MENU_KEYS[@]}"; do
      printf '   %s%d%s  %s\n' "$PINK" "$((i + 1))" "$RESET" "${MENU_LABELS[$i]}"
    done
    printf '\n'
  } >&3
  read -r -p "  Elige una opción [1]: " picked
  picked=${picked:-1}
  if [[ "$picked" =~ ^[0-9]+$ ]] && ((picked >= 1 && picked <= ${#MENU_KEYS[@]})); then
    printf '%s' "${MENU_KEYS[$((picked - 1))]}"
  else
    printf 'invalid'
  fi
}

require_user() { # the account the other options work on
  if ! ((ASSUME_YES)); then LOGIN=$(ask "Usuario del equipo [$LOGIN]:" "$LOGIN"); fi
  valid_login "$LOGIN" && id "$LOGIN" >/dev/null 2>&1 && return 0
  notify "El usuario «$LOGIN» no existe en este equipo. Usa primero «Instalar todo»."
  return 1
}

install_all() {
  PENDING=()
  collect_answers || return 1
  say ""
  run_install
  finish
  ((${#PENDING[@]} == 0))
}

change_addresses() {
  require_user || return 1
  POS_URL=$(ask "Dirección del POS [$POS_URL]:" "$POS_URL")
  ADMIN_URL=$(ask "Dirección del panel admin [$ADMIN_URL]:" "$ADMIN_URL")
  if ! valid_url "$POS_URL" || ! valid_url "$ADMIN_URL"; then
    notify "Las direcciones deben empezar por http:// o https://. No se cambió nada."
    return 1
  fi
  install_files >>"$LOG" 2>&1
  notify "Direcciones guardadas. Cierra las ventanas del POS y del panel y vuelve a abrirlas."
}

repair_desktop() {
  require_user || return 1
  if ! valid_url "$POS_URL" || ! valid_url "$ADMIN_URL"; then
    notify "Faltan las direcciones del POS y del panel. Usa «Cambiar las direcciones» primero."
    return 1
  fi
  PENDING=()
  {
    install_packages
    install_chrome
    install_files
    configure_desktop
  } >>"$LOG" 2>&1
  if ((${#PENDING[@]})); then notify "No se pudo reparar: ${PENDING[*]}"; return 1; fi
  notify "Accesos y escritorio de «$LOGIN» reparados. Si algo no cambia, cierra la sesión y vuelve a entrar."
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
    install_agent >>"$LOG" 2>&1
    if ((${#PENDING[@]})); then notify "${PENDING[*]}"; return 1; fi
    notify "Agente de impresoras instalado. Empareja la impresora desde el POS → Impresoras."
    return 0
  fi
  package=$(bundled_agent) || { notify "Este instalador no trae el agente de impresoras."; return 1; }
  if [[ -t 0 ]]; then
    bash "$package" --impresora
  else
    notify "Conecta y enciende la etiquetadora y ejecuta en una terminal: sudo bash $0 --printer"
  fi
}

check_all() {
  require_user || return 1
  PENDING=()
  say ""
  if verify; then notify "Todo está bien en este equipo para «$LOGIN»."
  else notify "Hay cosas por arreglar. Prueba «Reparar los accesos y el escritorio»."; return 1; fi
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
touch "$LOG" 2>/dev/null || LOG=/dev/null
load_previous

if [[ -n "$ACTION" ]]; then
  run_action "$ACTION"
  exit $?
fi

if ((ASSUME_YES)); then
  install_all
  exit $?
fi

[[ -t 0 ]] || fail "Abre una terminal y ejecuta: sudo bash $(readlink -f "$0")"

while true; do
  banner
  action=$(choose_action)
  [[ "$action" == quit ]] && break
  run_action "$action"
  read -r -p "  Enter para volver al menú… " _
done
