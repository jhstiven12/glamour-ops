#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  GLAMOUR — PRODUCTION install on Ubuntu 22.04/24.04 or Oracle Linux 9.8+
#  (x86_64 or arm64 on Ubuntu; x86_64/RHCK on Oracle Linux).
#  Guide: DESPLIEGUE_PRODUCCION.md
#
#    sudo ./install.sh                 # everything, from step 1 to 14
#    sudo ./install.sh --desde 9       # resume at a step
#    sudo ./install.sh --solo 13       # repeat one step (e.g. verification)
#    sudo ./install.sh --lista         # list the steps
#
#  Reads ops/produccion/datos.env (copy of .env.prod.example). Generates and stores:
#    ops/produccion/.env            stack secrets (600)
#    glamour-go/.env                backend config (600)
#    /root/glamour-credenciales.txt passwords for people (600)
#
#  It is idempotent: repeating it neither duplicates users nor changes passwords.
#  The database stays EMPTY except for the base admin and the technical identity
#  of the POS backend (pos-backend-svc). It never runs seed-data nor demo data.
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OPS="$(cd "$HERE/.." && pwd)"
ROOT="$(cd "$OPS/.." && pwd)"
DATA_FILE="$HERE/datos.env"
SECRETS_FILE="$HERE/.env"
GO_ENV="$ROOT/glamour-go/.env"
CREDENTIALS_FILE="/root/glamour-credenciales.txt"
GENERATED="$HERE/generado"
LOG="/var/log/glamour-instalacion.log"
API_UID=10001
COMPOSE=(docker compose --project-directory "$HERE" --env-file "$SECRETS_FILE" -f "$HERE/docker-compose.prod.yml")

# ── Utilities ──────────────────────────────────────────────────────────────
C_OK=$'\e[32m'; C_ERR=$'\e[31m'; C_WARN=$'\e[33m'; C_T=$'\e[1;36m'; N=$'\e[0m'
step_title() { printf '\n%s━━ Step %s · %s%s\n' "$C_T" "$1" "$2" "$N" | tee -a "$LOG"; }
ok()    { printf '  %s✓%s %s\n' "$C_OK" "$N" "$*" | tee -a "$LOG"; }
warn()  { printf '  %s!%s %s\n' "$C_WARN" "$N" "$*" | tee -a "$LOG"; }
info()  { printf '  · %s\n' "$*" | tee -a "$LOG"; }
fail()  { printf '\n  %s✗ %s%s\n  Check %s and resume with: sudo %s --desde %s\n' "$C_ERR" "$*" "$N" "$LOG" "$0" "${CURRENT_STEP:-1}" >&2; exit 1; }

require_cmd() { command -v "$1" >/dev/null 2>&1 || fail "command $1 is missing"; }

# Waits until the command answers successfully (one attempt every 5 s).
wait_for() {
  local description="$1" attempts="$2"; shift 2
  local i
  for ((i = 1; i <= attempts; i++)); do
    if "$@" >/dev/null 2>&1; then ok "$description"; return 0; fi
    sleep 5
  done
  fail "$description: no answer within $((attempts * 5)) s"
}

container_health() {
  [[ "$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$1" 2>/dev/null)" =~ ^(healthy|running)$ ]]
}
is_healthy() { [[ "$(docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null)" == healthy ]]; }

random_hex() { openssl rand -hex "$1"; }
random_password() { openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c "$1"; }

# Reads KEY from a KEY=VALUE file without executing it.
read_var() {
  local file="$1" key="$2"
  [[ -f "$file" ]] || return 0
  grep -E "^${key}=" "$file" | tail -1 | cut -d= -f2-
}

# Writes or replaces KEY=VALUE in a 600 file.
set_var() {
  local file="$1" key="$2" value="$3" tmp
  touch "$file"; chmod 600 "$file"
  tmp="$(mktemp)"
  grep -vE "^${key}=" "$file" > "$tmp" || true
  printf '%s=%s\n' "$key" "$value" >> "$tmp"
  cat "$tmp" > "$file"; rm -f "$tmp"
}

# Web Push (sales notices of the panel): a P-256 pair in base64url, as the
# browsers and the API expect it. Generated only once: rotating it would
# unsubscribe every phone that already turned the notices on.
ensure_vapid_keys() {
  local public private der
  public="$(read_var "$SECRETS_FILE" VAPID_PUBLIC_KEY)"
  private="$(read_var "$SECRETS_FILE" VAPID_PRIVATE_KEY)"
  if [[ -z "$public" || -z "$private" ]]; then
    der="$(mktemp)"
    # SEC1 DER of prime256v1: 121 bytes, the private scalar in 8-39 and the
    # uncompressed public point in the last 65.
    openssl ecparam -name prime256v1 -genkey -noout -outform DER -out "$der" 2>>"$LOG" \
      && [[ "$(wc -c < "$der")" -eq 121 ]] || { rm -f "$der"; fail "the VAPID keys could not be generated"; }
    private="$(head -c 39 "$der" | tail -c 32 | base64 -w0 | tr '+/' '-_' | tr -d '=')"
    public="$(tail -c 65 "$der" | base64 -w0 | tr '+/' '-_' | tr -d '=')"
    rm -f "$der"
    set_var "$SECRETS_FILE" VAPID_PUBLIC_KEY "$public"
    set_var "$SECRETS_FILE" VAPID_PRIVATE_KEY "$private"
  fi
  VAPID_PUBLIC_KEY="$public"; VAPID_PRIVATE_KEY="$private"
  export VAPID_PUBLIC_KEY VAPID_PRIVATE_KEY
}

# Generates the secret only if it does not exist: repeating the install rotates nothing.
ensure_secret() {
  local key="$1" generator="$2" current
  current="$(read_var "$SECRETS_FILE" "$key")"
  if [[ -z "$current" ]]; then
    current="$($generator)"
    set_var "$SECRETS_FILE" "$key" "$current"
  fi
  printf -v "$key" '%s' "$current"
  export "${key?}"
}

load_data() {
  [[ -f "$DATA_FILE" ]] || fail "$DATA_FILE is missing (copy it from .env.prod.example and fill it in)"
  local key value
  while IFS='=' read -r key value; do
    [[ "$key" =~ ^[A-Z_]+$ ]] || continue
    printf -v "$key" '%s' "$value"
    export "${key?}"
  done < <(grep -vE '^\s*(#|$)' "$DATA_FILE")
  if [[ -z "${IP_PUBLICA:-}" ]]; then
    # Empty in datos.env: ask the internet (it also works behind NAT,
    # as on AWS or Google Cloud, where the interface only has the private IP).
    IP_PUBLICA="$(curl -4 -fsS --max-time 10 https://api.ipify.org 2>/dev/null || curl -4 -fsS --max-time 10 https://ifconfig.me 2>/dev/null || true)"
    [[ -n "$IP_PUBLICA" ]] || fail "could not detect the public IP: write it in IP_PUBLICA (datos.env)"
    export IP_PUBLICA
  fi
  [[ "$IP_PUBLICA" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "IP_PUBLICA does not look like an IPv4: $IP_PUBLICA"
  [[ -n "${ADMIN_EMAIL:-}" && "$ADMIN_EMAIL" == *@*.* ]] || fail "ADMIN_EMAIL empty or invalid in datos.env"
  [[ -n "${CORREO_LETSENCRYPT:-}" ]] || CORREO_LETSENCRYPT="$ADMIN_EMAIL"
  ADMIN_USUARIO="$(printf '%s' "${ADMIN_USUARIO:-admin}" | tr 'A-Z' 'a-z')"
  [[ "$ADMIN_USUARIO" =~ ^[a-z0-9._-]{3,40}$ ]] || fail "invalid ADMIN_USUARIO (a-z, 0-9, . _ -)"
  ADMIN_NOMBRE="${ADMIN_NOMBRE:-Administrador GLAMOUR}"
  if [[ -z "${DOMINIO_BASE:-}" ]]; then DOMINIO_BASE="${IP_PUBLICA//./-}.sslip.io"; fi
  DOMINIO_BASE="$(printf '%s' "$DOMINIO_BASE" | tr 'A-Z' 'a-z')"
  export CORREO_LETSENCRYPT ADMIN_USUARIO ADMIN_NOMBRE DOMINIO_BASE
  URL_STORE="https://tienda.$DOMINIO_BASE"; URL_ADMIN="https://admin.$DOMINIO_BASE"
  URL_POS="https://pos.$DOMINIO_BASE";      URL_AUTH="https://auth.$DOMINIO_BASE"
  URL_API="https://api.$DOMINIO_BASE"
}

# Cloud provider, only to give the right notice about its firewall.
detect_provider() {
  local dmi
  dmi="$(cat /sys/class/dmi/id/sys_vendor /sys/class/dmi/id/chassis_asset_tag /sys/class/dmi/id/bios_vendor /sys/class/dmi/id/product_name 2>/dev/null | tr '\n' ' ')"
  case "$dmi" in
    *OracleCloud*|*Oracle*) echo oracle ;;
    *Amazon*|*EC2*)         echo aws ;;
    *Google*)               echo gcp ;;
    *Microsoft*)            echo azure ;;
    *DigitalOcean*)         echo digitalocean ;;
    *Hetzner*)              echo hetzner ;;
    *Vultr*)                echo vultr ;;
    *)                      echo otro ;;
  esac
}

warn_provider_firewall() {
  case "$(detect_provider)" in
    oracle)       warn "Oracle Cloud: the subnet's Security List (or NSG) must allow TCP 80 and 443 from 0.0.0.0/0" ;;
    aws)          warn "AWS: the instance's Security Group must allow TCP 80 and 443 from 0.0.0.0/0" ;;
    gcp)          warn "Google Cloud: check «Allow HTTP/HTTPS traffic» on the VM or create a firewall rule for TCP 80 and 443" ;;
    azure)        warn "Azure: the Network Security Group must allow TCP 80 and 443 from the Internet" ;;
    digitalocean) warn "DigitalOcean: if you use Cloud Firewall, it must allow TCP 80 and 443" ;;
    hetzner)      warn "Hetzner: if you use the Hetzner Cloud Firewall, it must allow TCP 80 and 443" ;;
    *)            warn "if your provider has a firewall in its panel, it must allow TCP 80 and 443 from the internet" ;;
  esac
}

# The public values that docker compose interpolates also go in .env.
sync_public_values() {
  local key
  for key in DOMINIO_BASE CORREO_LETSENCRYPT ADMIN_EMAIL WHATSAPP_CHECKOUT_NUMBER; do
    set_var "$SECRETS_FILE" "$key" "${!key:-}"
  done
  set_var "$SECRETS_FILE" AUTHENTIK_TAG "${AUTHENTIK_TAG:-2025.10}"
  # Threads for Go and Kong: the server's, capped at 2 (memory rules).
  local cpus; cpus=$(nproc 2>/dev/null || echo 1)
  (( cpus > 2 )) && cpus=2
  set_var "$SECRETS_FILE" GLAMOUR_CPUS "$cpus"
}

load_secrets() {
  [[ -f "$SECRETS_FILE" ]] || return 0
  local key value
  while IFS='=' read -r key value; do
    [[ "$key" =~ ^[A-Z_0-9]+$ ]] || continue
    printf -v "$key" '%s' "$value"
    export "${key?}"
  done < <(grep -vE '^\s*(#|$)' "$SECRETS_FILE")
}

mongo_admin() {
  mongo_shell "mongodb://mongoAdmin:${MONGO_ROOT_PASSWORD}@127.0.0.1:27017/admin?directConnection=true" "$@"
}

mongo_in_container() {
  docker container inspect glamour-mongodb >/dev/null 2>&1
}

mongo_shell() {
  if mongo_in_container; then
    docker exec glamour-mongodb mongosh --quiet "$@"
  else
    mongosh --quiet "$@"
  fi
}

mongo_version() {
  if mongo_in_container; then
    docker exec glamour-mongodb mongod --version
  else
    mongod --version
  fi
}

# ── Steps ──────────────────────────────────────────────────────────────────
STEPS=(
  "Server requirements"
  "System: swap, time zone, automatic patches"
  "Server firewall (firewalld, ufw or iptables)"
  "Docker Engine and Compose"
  "Code: repos at the chosen version"
  "Native MongoDB with replica set and authentication"
  "Secrets and configuration"
  "Authentik (identity)"
  "Configure Authentik: apps, groups and base admin"
  "HTTPS with Caddy"
  "Gateway, backends and frontends"
  "Users in MongoDB: base admin and POS identity"
  "Scheduled tasks: JWKS keys and backups"
  "Final verification"
)

step_1() {
  [[ "$(id -u)" -eq 0 ]] || fail "run with sudo"
  # shellcheck source=/dev/null
  . /etc/os-release
  local os_name
  if [[ "$ID" == ubuntu && "$VERSION_ID" =~ ^(22\.04|24\.04)$ ]]; then
    os_name="Ubuntu $VERSION_ID"
  elif [[ "$ID" == ol && "$VERSION_ID" =~ ^9\.[0-9]+$ ]]; then
    os_name="Oracle Linux $VERSION_ID"
    if [[ "$(uname -m)" == aarch64 ]]; then
      warn "Oracle Linux ARM64: MongoDB will run on the official mongo:8.0 image; MongoDB does not certify Oracle Linux ARM64 nor UEK"
    elif [[ "$(uname -m)" == x86_64 ]]; then
      [[ "$(uname -r)" != *uek* ]] || fail "MongoDB Community on Oracle Linux x86_64 requires RHCK; boot with the Red Hat Compatible Kernel and run the installer again"
    else
      fail "Oracle Linux requires x86_64 or aarch64; detected architecture: $(uname -m)"
    fi
  else
    fail "Ubuntu 22.04/24.04 or Oracle Linux 9.x expected (it is $PRETTY_NAME)"
  fi
  [[ "$(uname -m)" =~ ^(x86_64|aarch64)$ ]] || fail "architecture $(uname -m) not supported (x86_64 or aarch64)"
  local ram_mb; ram_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
  (( ram_mb >= 3800 )) || fail "RAM ${ram_mb} MB: at least 4 GB are needed (6 GB recommended)"
  (( ram_mb >= 5800 )) || warn "RAM ${ram_mb} MB: it works, but tight; swap will act as a cushion (6 GB recommended)"
  local disk_gb; disk_gb=$(df -BG --output=avail / | tail -1 | tr -dc 0-9)
  (( disk_gb >= 20 )) || fail "free disk ${disk_gb} GB: at least 20 GB are needed"
  load_data
  ok "$os_name $(uname -m) · $(nproc) CPU · RAM ${ram_mb} MB · free disk ${disk_gb} GB · provider: $(detect_provider)"
  ok "base domain: $DOMINIO_BASE"
  if ! getent hosts "auth.$DOMINIO_BASE" | grep -q "$IP_PUBLICA"; then
    warn "auth.$DOMINIO_BASE does not resolve to $IP_PUBLICA yet (with your own domain, check the A records)"
  fi
}

step_2() {
  # shellcheck source=/dev/null
  . /etc/os-release
  if [[ "$ID" == ol ]]; then
    dnf -q makecache >>"$LOG" 2>&1 || fail "dnf makecache"
    dnf install -y -q git curl jq python3 openssl ca-certificates gnupg2 chrony \
      dnf-plugins-core firewalld >>"$LOG" 2>&1 || fail "the base packages were not installed"
    systemctl enable --now chronyd >/dev/null 2>&1 || fail "chronyd did not start"
  else
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq >>"$LOG" 2>&1 || fail "apt-get update"
    apt-get install -y -qq git curl jq python3 openssl ca-certificates gnupg \
      unattended-upgrades chrony >>"$LOG" 2>&1 || fail "the base packages were not installed"
  fi
  local swap_mb ram_mb swap_size
  swap_mb=$(free -m | awk '/^Swap:/ {print $2}')
  ram_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
  # With little RAM, more cushion; if the provider already brings enough swap, that one is used.
  swap_size=3G; (( ram_mb >= 8000 )) && swap_size=2G
  if (( swap_mb < 1900 )) && ! swapon --show | grep -q /swapfile; then
    fallocate -l "$swap_size" /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile || fail "could not create the swap"
    grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi
  cat > /etc/sysctl.d/90-glamour.conf <<'EOF'
# Swap only as a cushion: RAM first.
vm.swappiness=10
vm.vfs_cache_pressure=50
# Redis recommends overcommit for its snapshots.
vm.overcommit_memory=1
EOF
  sysctl -q --system
  timedatectl set-timezone America/Bogota
  if [[ "$ID" == ubuntu ]]; then
    dpkg-reconfigure -f noninteractive unattended-upgrades >>"$LOG" 2>&1 || true
  fi
  ok "swap $(swapon --show --noheadings --bytes | awk '{printf "%.1f GB", $3/1073741824}') · swappiness 10 · $(timedatectl show -p Timezone --value)"
}

step_3() {
  # 80/443 to the world and 27017 only from the Docker networks (backends → mongod).
  # Ports published by Docker do not go through INPUT, but the traffic from
  # the containers to mongod on the host does.
  if [[ -f /etc/oracle-release ]] || [[ "${ID:-}" == ol ]]; then
    systemctl enable --now firewalld >/dev/null 2>&1 || fail "firewalld did not start"
    local zone
    zone=$(firewall-cmd --get-default-zone 2>/dev/null) || fail "firewalld is not available"
    firewall-cmd --zone="$zone" --add-service=ssh >/dev/null \
      && firewall-cmd --permanent --zone="$zone" --add-service=ssh >/dev/null \
      && firewall-cmd --permanent --zone="$zone" --add-port=80/tcp >/dev/null \
      && firewall-cmd --permanent --zone="$zone" --add-port=443/tcp >/dev/null \
      && firewall-cmd --permanent --zone="$zone" --add-port=443/udp >/dev/null \
      && firewall-cmd --permanent --zone="$zone" --add-rich-rule='rule family="ipv4" source address="172.16.0.0/12" port port="27017" protocol="tcp" accept' >/dev/null \
      && firewall-cmd --reload >/dev/null || fail "firewalld: the network rules were not applied"
    ok "firewalld ($zone): SSH, 80/tcp, 443/tcp+udp and 27017 only from Docker"
  elif command -v ufw >/dev/null 2>&1 && ufw status | grep -q '^Status: active'; then
    ufw allow 80/tcp >/dev/null && ufw allow 443/tcp >/dev/null && ufw allow 443/udp >/dev/null \
      && ufw allow from 172.16.0.0/12 to any port 27017 proto tcp >/dev/null || fail "ufw: the rules were not added"
    ok "ufw: 80/tcp, 443/tcp+udp open; 27017 only from Docker"
  else
    local policy reject_line rule added=0
    policy=$(iptables -S INPUT | awk '$1 == "-P" {print $3}')
    reject_line=$(iptables -L INPUT --line-numbers -n | awk '$2 == "REJECT" || $2 == "DROP" {print $1; exit}')
    if [[ "$policy" == ACCEPT && -z "$reject_line" ]]; then
      ok "iptables without blocks on INPUT: nothing to open"
    else
      # Images like Oracle's ship a REJECT after SSH: open before it.
      for rule in "-p tcp --dport 80" "-p tcp --dport 443" "-p udp --dport 443" "-s 172.16.0.0/12 -p tcp --dport 27017"; do
        # shellcheck disable=SC2086
        iptables -C INPUT $rule -m conntrack --ctstate NEW -j ACCEPT >/dev/null 2>&1 && continue
        reject_line=$(iptables -L INPUT --line-numbers -n | awk '$2 == "REJECT" || $2 == "DROP" {print $1; exit}')
        if [[ -n "$reject_line" ]]; then
          # shellcheck disable=SC2086
          iptables -I INPUT "$reject_line" $rule -m conntrack --ctstate NEW -j ACCEPT || fail "iptables: $rule"
        else
          # shellcheck disable=SC2086
          iptables -A INPUT $rule -m conntrack --ctstate NEW -j ACCEPT || fail "iptables: $rule"
        fi
        added=$((added + 1))
      done
      if (( added > 0 )); then
        # Persist only if ufw is not installed: iptables-persistent uninstalls it.
        if ! command -v ufw >/dev/null 2>&1; then
          DEBIAN_FRONTEND=noninteractive apt-get install -y -qq iptables-persistent >>"$LOG" 2>&1 || fail "iptables-persistent was not installed"
          netfilter-persistent save >>"$LOG" 2>&1 || fail "the rules were not saved"
        else
          warn "ufw installed but inactive: the iptables rules do not survive a reboot; enable ufw or repeat this step after rebooting"
        fi
      fi
      ok "iptables: 80/tcp, 443/tcp+udp open; 27017 only from Docker"
    fi
  fi
  warn_provider_firewall
}

step_4() {
  if ! command -v docker >/dev/null 2>&1; then
    . /etc/os-release
    if [[ "$ID" == ol ]]; then
      dnf config-manager --add-repo https://download.docker.com/linux/rhel/docker-ce.repo >>"$LOG" 2>&1 || fail "the Docker repository for RHEL was not added"
      dnf install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >>"$LOG" 2>&1 || fail "Docker was not installed"
    else
      install -m 0755 -d /etc/apt/keyrings
      curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc || fail "Docker key"
      chmod a+r /etc/apt/keyrings/docker.asc
      echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $VERSION_CODENAME stable" > /etc/apt/sources.list.d/docker.list
      apt-get update -qq >>"$LOG" 2>&1
      apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >>"$LOG" 2>&1 || fail "Docker was not installed"
    fi
  fi
  mkdir -p /etc/docker
  if [[ ! -f /etc/docker/daemon.json ]]; then
    cat > /etc/docker/daemon.json <<'EOF'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" },
  "live-restore": true
}
EOF
    systemctl restart docker
  fi
  systemctl enable --now docker >/dev/null 2>&1
  docker compose version >/dev/null 2>&1 || fail "docker compose v2 not available"
  ok "$(docker --version | cut -d, -f1) · $(docker compose version --short)"
}

clone_repo() {
  local repo="$1" folder="$2" ref="$3" url target="$ROOT/$2"
  url="https://github.com/jhstiven12/$repo.git"
  if [[ ! -d "$target/.git" ]]; then
    [[ -n "${GITHUB_TOKEN:-}" ]] || fail "the repos are private: export GITHUB_TOKEN (read-only) before running step 5"
    git clone -q "https://x-access-token:${GITHUB_TOKEN}@github.com/jhstiven12/$repo.git" "$target" >>"$LOG" 2>&1 || fail "could not clone $repo"
    # The token is not left stored in the remote.
    git -C "$target" remote set-url origin "$url"
  fi
  if [[ -n "${GITHUB_TOKEN:-}" ]]; then
    git -C "$target" -c "http.extraHeader=Authorization: Basic $(printf 'x-access-token:%s' "$GITHUB_TOKEN" | base64 -w0)" fetch -q --tags origin >>"$LOG" 2>&1 || fail "could not update $repo"
  else
    git -C "$target" fetch -q --tags origin >>"$LOG" 2>&1 || warn "$repo: without GITHUB_TOKEN it could not be updated; using what is already there"
  fi
  if git -C "$target" rev-parse -q --verify "origin/$ref" >/dev/null; then
    git -C "$target" checkout -q -B "$ref" "origin/$ref" || fail "$repo: checkout $ref"
  else
    git -C "$target" checkout -q "$ref" || fail "$repo: branch or tag $ref does not exist"
  fi
  ok "$repo → $folder @ $ref ($(git -C "$target" rev-parse --short HEAD))"
}

# The print agent installer is served by the admin and the POS at /descargas/,
# so a new till or label PC only needs the site's address to get it. Fedora is
# built here from the tag; a Windows setup dropped in the same folder as
# glamour-print-agent-setup.exe is served too.
build_print_agent() {
  local ref="${REF_PRINT_AGENT:-}" downloads="$GENERATED/descargas" version
  mkdir -p "$downloads"
  if [[ -z "$ref" ]]; then
    warn "REF_PRINT_AGENT is not set: /descargas/ will not offer the print agent"
    return 0
  fi
  clone_repo glamour-print-agent print-agent "$ref"
  version="${ref#v}"; version="${version%-stable}"
  [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || version="0.0.0"
  docker run --rm -v "$ROOT/print-agent:/src:z" -w /src -e VERSION="$version" -e GOFLAGS=-buildvcs=false \
    -e ALLOWED_ORIGINS="$URL_POS,$URL_ADMIN" \
    "${PRINT_AGENT_GO_IMAGE:-golang:1.26}" bash scripts/build-linux.sh >>"$LOG" 2>&1 \
    || fail "could not build the print agent installer ($ref)"
  install -m 0644 "$ROOT/print-agent/dist/glamour-print-agent-$version-linux-amd64.run" \
    "$downloads/glamour-print-agent-linux-amd64.run" || fail "print agent installer not found after the build"
  ok "print agent $version → /descargas/glamour-print-agent-linux-amd64.run"
  # The Fedora package (double-click install) is extra: without it the POS
  # falls back to the pasted command.
  rm -f "$downloads/glamour-print-agent-linux-x86_64.rpm"
  if docker run --rm -v "$ROOT/print-agent:/src:z" -w /src -e VERSION="$version" \
      "${PRINT_AGENT_RPM_IMAGE:-fedora:43}" bash -c 'dnf install -y -q rpm-build && bash scripts/build-rpm.sh' >>"$LOG" 2>&1 \
    && install -m 0644 "$ROOT/print-agent/dist/glamour-print-agent-$version-linux-x86_64.rpm" "$downloads/glamour-print-agent-linux-x86_64.rpm"; then
    ok "print agent $version → /descargas/glamour-print-agent-linux-x86_64.rpm"
  else
    warn "could not build the print agent .rpm: /descargas/ offers only the .run installer"
  fi
}

step_5() {
  load_data
  clone_repo glamour-api        glamour-go       "${REF_GLAMOUR_API:-main}"
  clone_repo glamour-storefront storefront-next  "${REF_STOREFRONT:-main}"
  clone_repo glamour-admin      admin-panel      "${REF_ADMIN:-main}"
  clone_repo glamour-pos        pos-frontend     "${REF_POS:-main}"
  build_print_agent
  info "ops (this repo) is used as it is in $OPS ($(git -C "$OPS" rev-parse --short HEAD 2>/dev/null || echo 'no git'))"
  mkdir -p "$ROOT/uploads"
  chmod 755 "$ROOT/uploads"
  chown -R "$API_UID:$API_UID" "$ROOT/uploads"
}

step_6() {
  load_data
  ensure_secret MONGO_ROOT_PASSWORD "random_password 32"
  ensure_secret MONGO_APP_PASSWORD "random_password 32"
  # shellcheck source=/dev/null
  . /etc/os-release
  local series="7.0"
  # MongoDB 7.0 publishes no packages for Ubuntu 24.04; Oracle Linux 9 uses the 8.0 RPM.
  [[ "$ID" == ubuntu && "$VERSION_ID" == 24.04 ]] && series="8.0"
  [[ "$ID" == ol ]] && series="8.0"
  local arch; arch=$(uname -m)
  if [[ "$ID" == ol && "$arch" == aarch64 ]]; then
    local mongo_image=mongo:8.0 conf_file="$GENERATED/mongodb-arm64.conf" key_file="$GENERATED/mongodb-arm64.key"
    mkdir -p "$GENERATED"
    docker pull "$mongo_image" >>"$LOG" 2>&1 || fail "the official image $mongo_image was not downloaded"
    docker volume create glamour-mongodb-data >/dev/null || fail "the persistent MongoDB volume was not created"
    if [[ ! -f "$key_file" ]]; then
      openssl rand -base64 756 > "$key_file"
      chmod 600 "$key_file"
    fi
    cat > "$conf_file" <<'EOF'
storage:
  dbPath: /data/db
  wiredTiger:
    engineConfig:
      cacheSizeGB: 0.4
net:
  port: 27017
  bindIpAll: true
replication:
  replSetName: rs0
security:
  authorization: enabled
  keyFile: /data/db/mongod.key
EOF
    chmod 644 "$conf_file"
    if ! docker container inspect glamour-mongodb >/dev/null 2>&1; then
      docker run --rm --user 0 \
        --mount source=glamour-mongodb-data,target=/data/db \
        --volume "$key_file:/tmp/mongod.key:ro,Z" \
        --entrypoint sh "$mongo_image" -c 'install -o mongodb -g mongodb -m 400 /tmp/mongod.key /data/db/mongod.key' \
        >>"$LOG" 2>&1 || fail "the MongoDB replica key was not prepared"
      local docker_ip; docker_ip=$(ip -4 addr show docker0 | awk '/inet / {print $2}' | cut -d/ -f1)
      [[ -n "$docker_ip" ]] || fail "there is no docker0 interface"
      docker run -d --name glamour-mongodb --restart unless-stopped --memory 700m \
        --log-opt max-size=10m --log-opt max-file=3 \
        --publish 127.0.0.1:27017:27017 --publish "$docker_ip:27017:27017" \
        --mount source=glamour-mongodb-data,target=/data/db \
        --volume "$conf_file:/etc/mongod.conf:ro,Z" \
        "$mongo_image" mongod --config /etc/mongod.conf >>"$LOG" 2>&1 \
        || fail "the glamour-mongodb container did not start"
    else
      if [[ "$(docker inspect -f '{{.State.Running}}' glamour-mongodb 2>/dev/null)" != true ]]; then
        docker start glamour-mongodb >>"$LOG" 2>&1 || fail "the glamour-mongodb container was not started"
      fi
    fi
    wait_for "MongoDB ARM64 in a container" 36 mongo_shell --eval 'db.runCommand({ping:1})'
    if ! mongo_admin --eval 'db.runCommand({ping:1})' >/dev/null 2>&1; then
      mongo_shell --eval 'try { rs.status().ok } catch (e) { rs.initiate({_id:"rs0", members:[{_id:0, host:"127.0.0.1:27017"}]}) }' >>"$LOG" 2>&1
      wait_for "replica set rs0 primary" 24 mongo_shell --eval 'if (!db.hello().isWritablePrimary) quit(1)'
      mongo_shell admin --eval "
        db.createUser({user:'mongoAdmin', pwd:'${MONGO_ROOT_PASSWORD}', roles:['root']});
      " >>"$LOG" 2>&1 || fail "the MongoDB admin user was not created"
    fi
    wait_for "MongoDB ARM64 authenticated" 24 mongo_admin --eval 'if (!db.hello().isWritablePrimary) quit(1)'
    mongo_admin --eval "
      const g = db.getSiblingDB('glamour');
      if (!g.getUser('glamour')) g.createUser({user:'glamour', pwd:'${MONGO_APP_PASSWORD}', roles:[{role:'readWrite', db:'glamour'}]});
    " >>"$LOG" 2>&1 || fail "the MongoDB application user was not created"
    ok "MongoDB $(mongo_version | awk 'NR==1 {print $3}') · image $mongo_image · persistent volume · rs0 · auth"
    info "glamour database: $(mongo_admin --eval 'db.getSiblingDB("glamour").getCollectionNames().length') collections"
    return 0
  fi
  local mongo_user=mongodb mongo_dbpath=/var/lib/mongodb mongo_keyfile=/etc/mongod.key
  if [[ "$ID" == ol ]]; then
    mongo_user=mongod
    mongo_dbpath=/var/lib/mongo
    mongo_keyfile="$mongo_dbpath/mongod.key"
  fi
  if ! command -v mongod >/dev/null 2>&1; then
    if [[ "$ID" == ol ]]; then
      cat > "/etc/yum.repos.d/mongodb-org-${series}.repo" <<EOF
[mongodb-org-${series}]
name=MongoDB Repository
baseurl=https://repo.mongodb.org/yum/redhat/9/mongodb-org/${series}/x86_64/
gpgcheck=1
enabled=1
gpgkey=https://pgp.mongodb.com/server-${series}.asc
EOF
      dnf install -y -q mongodb-org >>"$LOG" 2>&1 || fail "mongodb-org ${series} was not installed"
    else
      curl -fsSL "https://pgp.mongodb.com/server-${series}.asc" | gpg --dearmor -o "/usr/share/keyrings/mongodb-server-${series}.gpg" || fail "MongoDB key"
      echo "deb [ arch=arm64,amd64 signed-by=/usr/share/keyrings/mongodb-server-${series}.gpg ] https://repo.mongodb.org/apt/ubuntu ${VERSION_CODENAME}/mongodb-org/${series} multiverse" \
        > "/etc/apt/sources.list.d/mongodb-org-${series}.list"
      apt-get update -qq >>"$LOG" 2>&1
      apt-get install -y -qq mongodb-org >>"$LOG" 2>&1 || fail "mongodb-org ${series} was not installed"
    fi
  fi
  # docker0 exists since step 4; mongod listens there for the containers.
  local docker_ip; docker_ip=$(ip -4 addr show docker0 | awk '/inet / {print $2}' | cut -d/ -f1)
  [[ -n "$docker_ip" ]] || fail "there is no docker0 interface"
  if [[ ! -f "$mongo_keyfile" ]]; then
    openssl rand -base64 756 > "$mongo_keyfile"
    chown "$mongo_user:$mongo_user" "$mongo_keyfile"; chmod 400 "$mongo_keyfile"
  fi
  local auth_enabled=0
  grep -q 'authorization: enabled' /etc/mongod.conf 2>/dev/null && auth_enabled=1
  write_mongod_conf() {
    local security_block=""
    if [[ "$1" == 1 ]]; then
      security_block=$(printf 'security:\n  authorization: enabled\n  keyFile: %s' "$mongo_keyfile")
    fi
    cat > /etc/mongod.conf <<EOF
# GLAMOUR production — generated by install.sh
storage:
  dbPath: ${mongo_dbpath}
  wiredTiger:
    engineConfig:
      cacheSizeGB: 0.4
systemLog:
  destination: file
  logAppend: true
  path: /var/log/mongodb/mongod.log
  logRotate: reopen
net:
  port: 27017
  bindIp: 127.0.0.1,${docker_ip}
processManagement:
  timeZoneInfo: /usr/share/zoneinfo
replication:
  replSetName: rs0
${security_block}
EOF
  }
  # mongod needs docker0 when it starts after a reboot.
  mkdir -p /etc/systemd/system/mongod.service.d
  cat > /etc/systemd/system/mongod.service.d/glamour.conf <<'EOF'
[Unit]
After=docker.service
Wants=docker.service
[Service]
Restart=on-failure
RestartSec=5
EOF
  systemctl daemon-reload
  if [[ "$auth_enabled" == 0 ]]; then
    write_mongod_conf 0
    systemctl enable --now mongod >/dev/null 2>&1; systemctl restart mongod
    wait_for "mongod up" 24 mongo_shell --eval 'db.runCommand({ping:1})'
    mongo_shell --eval 'try { rs.status().ok } catch (e) { rs.initiate({_id:"rs0", members:[{_id:0, host:"127.0.0.1:27017"}]}) }' >>"$LOG" 2>&1
    wait_for "replica set rs0 primary" 24 mongo_shell --eval 'if (!db.hello().isWritablePrimary) quit(1)'
    mongo_shell admin --eval "
      db.createUser({user:'mongoAdmin', pwd:'${MONGO_ROOT_PASSWORD}', roles:['root']});
    " >>"$LOG" 2>&1 || fail "the MongoDB admin user was not created"
    write_mongod_conf 1
    systemctl restart mongod
  fi
  wait_for "MongoDB with authentication" 24 mongo_admin --eval 'if (!db.hello().isWritablePrimary) quit(1)'
  mongo_admin --eval "
    const g = db.getSiblingDB('glamour');
    if (!g.getUser('glamour')) g.createUser({user:'glamour', pwd:'${MONGO_APP_PASSWORD}', roles:[{role:'readWrite', db:'glamour'}]});
  " >>"$LOG" 2>&1 || fail "the MongoDB application user was not created"
  local collections
  collections=$(mongo_admin --eval 'db.getSiblingDB("glamour").getCollectionNames().length')
  ok "MongoDB $(mongod --version | awk 'NR==1 {print $3}') · rs0 · auth · listening on 127.0.0.1 and ${docker_ip}"
  info "glamour database: ${collections} collections (empty at install time; the API creates indexes when it starts)"
}

step_7() {
  load_data
  touch "$SECRETS_FILE"; chmod 600 "$SECRETS_FILE"
  ensure_secret MONGO_ROOT_PASSWORD "random_password 32"
  ensure_secret MONGO_APP_PASSWORD "random_password 32"
  ensure_secret GATEWAY_SHARED_SECRET "random_hex 32"
  ensure_secret MEILI_MASTER_KEY "random_hex 32"
  ensure_secret TELEMETRY_SALT "random_hex 32"
  # Encrypts the register credentials in the database (AES-256). If it is lost, the POS
  # asks Authentik for them again on each cashier's next login.
  ensure_secret POS_CREDENTIAL_KEY "random_hex 32"
  ensure_vapid_keys
  ensure_secret AUTHENTIK_PG_PASSWORD "random_password 40"
  ensure_secret AUTHENTIK_SECRET_KEY "random_password 60"
  ensure_secret AUTHENTIK_BOOTSTRAP_PASSWORD "random_password 24"
  ensure_secret AUTHENTIK_BOOTSTRAP_TOKEN "random_password 60"
  ensure_secret ADMIN_PASSWORD "random_password 20"
  sync_public_values

  if [[ ! -f "$CREDENTIALS_FILE" ]]; then
    install -m 600 /dev/null "$CREDENTIALS_FILE"
  fi
  cat > "$CREDENTIALS_FILE" <<EOF
# GLAMOUR — credenciales de producción (NO compartir, NO commitear)
# Generado por install.sh el $(date '+%Y-%m-%d %H:%M')

Tienda .......... $URL_STORE
Panel admin ..... $URL_ADMIN
POS ............. $URL_POS
Identidad ....... $URL_AUTH

ADMIN BASE (panel, y POS tras crear su PIN en Cajeros)
  correo ........ $ADMIN_EMAIL
  usuario ....... $ADMIN_USUARIO
  contraseña .... $ADMIN_PASSWORD

SUPERUSUARIO DE AUTHENTIK (solo mantenimiento de identidades: $URL_AUTH/if/admin/)
  usuario ....... akadmin
  contraseña .... $AUTHENTIK_BOOTSTRAP_PASSWORD

MONGODB (solo desde el servidor)
  mongoAdmin .... $MONGO_ROOT_PASSWORD
  glamour (app) . $MONGO_APP_PASSWORD
EOF
  chmod 600 "$CREDENTIALS_FILE"
  ok "secrets in $SECRETS_FILE (600) · credentials in $CREDENTIALS_FILE (600)"
}

# glamour-go/.env: what does not go in the compose file. Rewritten in full every time.
write_go_env() {
  load_secrets
  local tmp; tmp="$(mktemp)"
  cat > "$tmp" <<EOF
# Generated by ops/produccion/install.sh — do NOT commit, do NOT edit by hand.
# What depends on the network (URLs, Mongo, Redis, Meili) is in
# ops/produccion/docker-compose.prod.yml and takes precedence over this.
ENV=production
LOG_LEVEL=info
RELEASE=v1.0.0
PAGOS_ONLINE=false
CORREO=false
TELEMETRY_SALT=${TELEMETRY_SALT}
GATEWAY_SHARED_SECRET=${GATEWAY_SHARED_SECRET}
REQUIRE_GATEWAY=true

OIDC_ALLOWED_CLIENTS=glamour-store,glamour-admin-panel,pos-backend-svc
OIDC_ALLOWED_CLIENTS_POS=glamour-pos,glamour-admin-panel
OIDC_CLIENT_ID=glamour-api
OIDC_CLIENT_SECRET=${OIDC_CLIENT_SECRET:-}
S2S_CLIENT_ID=pos-backend-svc
S2S_CLIENT_SECRET=${S2S_CLIENT_SECRET:-}
S2S_SCOPE=glamour-pos
POS_CLIENT_ID=glamour-pos
POS_CLIENT_SECRET=${POS_CLIENT_SECRET:-}
POS_CREDENTIAL_KEY=${POS_CREDENTIAL_KEY}

VAPID_PUBLIC_KEY=${VAPID_PUBLIC_KEY:-}
VAPID_PRIVATE_KEY=${VAPID_PRIVATE_KEY:-}
VAPID_SUBJECT=mailto:${ADMIN_EMAIL}

AUTHENTIK_TOKEN=${AUTHENTIK_TOKEN_CONSULTA:-}
AUTHENTIK_TOKEN_POS=${AUTHENTIK_TOKEN_POS:-}
AUTHENTIK_PROVEEDOR=glamour-api
AUTHENTIK_PROVEEDOR_POS=glamour-pos
EOF
  install -m 600 "$tmp" "$GO_ENV"; rm -f "$tmp"
}

step_8() {
  load_data; load_secrets
  [[ -n "${AUTHENTIK_SECRET_KEY:-}" ]] || fail "secrets are missing: run step 7"
  write_go_env
  chown -R 1000:1000 "$HERE/authentik/media" 2>/dev/null || true
  "${COMPOSE[@]}" up -d redis authentik-postgres authentik-server authentik-worker >>"$LOG" 2>&1 || fail "Authentik did not start"
  info "Authentik first start: it migrates the database (2 to 5 min with 1 CPU)…"
  wait_for "Authentik ready" 90 is_healthy glamour-authentik-server
}

# The base admin only serves for the first access. If there is already another active
# administrator and the base one is gone, the owner deleted it: it is not recreated.
# On any doubt (Mongo not answering, empty database) it is created, as always.
keep_base_admin() {
  local others base
  others=$(mongo_admin --eval "db.getSiblingDB('glamour').users.countDocuments({role: 'admin', active: true, email: {\$ne: 'svc-pos-backend@glamour.internal'}, externalId: {\$ne: '${ADMIN_USUARIO}'}})" 2>/dev/null) || return 0
  base=$(mongo_admin --eval "db.getSiblingDB('glamour').users.countDocuments({externalId: '${ADMIN_USUARIO}'})" 2>/dev/null) || return 0
  [[ "$others" =~ ^[0-9]+$ && "$base" =~ ^[0-9]+$ ]] || return 0
  (( others == 0 || base > 0 ))
}

step_9() {
  load_data; load_secrets
  CREATE_BASE_ADMIN=1
  keep_base_admin || CREATE_BASE_ADMIN=0
  mkdir -p "$GENERATED"
  local output_file="$GENERATED/authentik-secretos.env"
  # Runs in a container on the stack network: Authentik publishes no ports.
  # The worker creates the default flows after the server answers:
  # it is retried until they exist (the script is idempotent).
  local attempt
  for attempt in 1 2 3 4 5 6 7 8 9 10; do
    configure_authentik && break
    (( attempt == 10 )) && fail "configure_authentik.py failed 10 times (see $LOG)"
    info "Authentik is still preparing its flows; retrying in 30 s ($attempt/10)…"
    sleep 30
  done
  [[ -s "$output_file" ]] || fail "configure_authentik.py left no secrets"
  local key
  for key in OIDC_CLIENT_SECRET POS_CLIENT_SECRET S2S_CLIENT_SECRET; do
    set_var "$SECRETS_FILE" "$key" "$(read_var "$output_file" "$key")"
  done
  rm -f "$output_file"
  if [[ "$CREATE_BASE_ADMIN" == 1 ]]; then
    ok "apps, groups, brand and base admin ($ADMIN_EMAIL) in Authentik"
  else
    ok "apps, groups and brand in Authentik (base admin skipped: there are other administrators already)"
  fi
  create_service_accounts
}

configure_authentik() {
  docker run --rm --network glamour_default \
    -v "$HERE/authentik:/w:ro" -v "$GENERATED:/salida" \
    -e AUTHENTIK_URL=http://glamour-authentik-server:9000 \
    -e AUTHENTIK_TOKEN="$AUTHENTIK_BOOTSTRAP_TOKEN" \
    -e ADMIN_URL="$URL_ADMIN" -e POS_URL="$URL_POS" -e STORE_URL="$URL_STORE" -e API_URL="$URL_API" \
    -e ADMIN_USUARIO="$ADMIN_USUARIO" -e ADMIN_EMAIL="$ADMIN_EMAIL" -e ADMIN_NOMBRE="$ADMIN_NOMBRE" \
    -e ADMIN_PASSWORD="$ADMIN_PASSWORD" -e CREAR_ADMIN_BASE="${CREATE_BASE_ADMIN:-1}" \
    -e SALIDA=/salida/authentik-secretos.env \
    python:3.12-alpine python /w/configure_authentik.py >>"$LOG" 2>&1
}

create_service_accounts() {
  docker cp "$HERE/authentik/service_accounts.py" glamour-authentik-server:/tmp/cs.py
  docker exec glamour-authentik-server ak shell -c "exec(open('/tmp/cs.py').read())" >>"$LOG" 2>&1 || fail "service_accounts.py failed"
  set_var "$SECRETS_FILE" AUTHENTIK_TOKEN_CONSULTA "$(docker exec glamour-authentik-server cat /tmp/glamour-token-consulta.key)"
  set_var "$SECRETS_FILE" AUTHENTIK_TOKEN_POS "$(docker exec glamour-authentik-server cat /tmp/glamour-token-pos.key)"
  docker exec -u 0 glamour-authentik-server rm -f /tmp/cs.py /tmp/glamour-token-consulta.key /tmp/glamour-token-pos.key \
    || fail "the sensitive Authentik temporary files could not be deleted"
  write_go_env
  ok "service accounts: glamour-consulta-identidades and glamour-pos-provisioner"
}

step_10() {
  load_data; load_secrets
  "${COMPOSE[@]}" up -d caddy >>"$LOG" 2>&1 || fail "Caddy did not start"
  local host="auth.$DOMINIO_BASE" i
  info "Waiting for Caddy HTTPS (5 minutes at most; local validation, without depending on the hairpin to the public IP)…"
  for ((i = 1; i <= 60; i++)); do
    if curl --resolve "$host:443:127.0.0.1" --connect-timeout 1 --max-time 2 \
      -fsS -o /dev/null "https://$host/-/health/live/"; then
      ok "valid HTTPS on $URL_AUTH"
      return 0
    fi
    if (( i % 6 == 0 )); then
      info "Caddy is still waiting for the certificate or Authentik; $(($i * 5)) s elapsed…"
    fi
    sleep 3
  done
  docker logs --tail 40 glamour-caddy 2>&1 | tee -a "$LOG" >&2
  fail "Caddy HTTPS was not ready within 5 minutes. Check inbound TCP 80/443 in the Oracle Cloud Security List/NSG and review $LOG"
}

step_11() {
  load_data; load_secrets
  mkdir -p "$GENERATED/gateway/keys"
  python3 "$HERE/generate_kong.py" "$OPS/gateway/kong.yml" "$GENERATED/gateway/kong.yml" "$DOMINIO_BASE" >>"$LOG" 2>&1 || fail "generate_kong.py failed"
  cp "$OPS/gateway/render.sh" "$OPS/gateway/sync-jwks.sh" "$OPS/gateway/inject_key.py" "$GENERATED/gateway/"
  chmod +x "$GENERATED/gateway/render.sh" "$GENERATED/gateway/sync-jwks.sh"
  # Real IdP keys before Kong starts (the block comes empty).
  AUTHENTIK_URL="$URL_AUTH" "$GENERATED/gateway/sync-jwks.sh" --prune >>"$LOG" 2>&1 || fail "sync-jwks.sh could not read the keys from $URL_AUTH"
  ok "production kong.yml with the Authentik keys"

  # nginx for admin and POS: the repo's one, forwarding the https that Caddy sees.
  sed 's/X-Forwarded-Proto \$scheme/X-Forwarded-Proto $http_x_forwarded_proto/' "$ROOT/admin-panel/nginx.conf" > "$GENERATED/admin-nginx.conf"
  sed 's/X-Forwarded-Proto \$scheme/X-Forwarded-Proto $http_x_forwarded_proto/' "$ROOT/pos-frontend/nginx.conf" > "$GENERATED/pos-nginx.conf"

  mkdir -p "$GENERATED/descargas"
  write_go_env
  info "building images one by one (20 to 30 min with 1 CPU; progress in $LOG)…"
  local service
  for service in glamour-api admin-panel pos-frontend storefront; do
    COMPOSE_PARALLEL_LIMIT=1 "${COMPOSE[@]}" build "$service" >>"$LOG" 2>&1 || fail "build of $service failed (memory? look at the end of $LOG)"
    ok "image $service"
  done
  docker builder prune -af >>"$LOG" 2>&1 || true
  "${COMPOSE[@]}" up -d >>"$LOG" 2>&1 || fail "the stack did not start"
  # Kong keeps the backends' IP: if they were recreated, it would keep going to the old one (502).
  "${COMPOSE[@]}" restart kong >>"$LOG" 2>&1 || fail "Kong could not be restarted"
  local c
  for c in glamour-meili glamour-kong glamour-api glamour-pos glamour-storefront; do
    wait_for "$c healthy" 60 is_healthy "$c"
  done
  wait_for "admin serving" 24 container_health glamour-admin
  wait_for "POS serving" 24 container_health glamour-pos-frontend
}

step_12() {
  load_data; load_secrets
  # Base admin: externalId = username because the providers use
  # sub_mode=user_username (the token's `sub` is the username).
  if ! keep_base_admin; then
    ok "base admin skipped in MongoDB: there are other administrators already"
  else
  mongo_admin --eval "
    const g = db.getSiblingDB('glamour');
    const now = new Date();
    g.users.updateOne(
      { externalId: '${ADMIN_USUARIO}' },
      { \$set: { name: '${ADMIN_NOMBRE//\'/}', email: '${ADMIN_EMAIL}', role: 'admin', active: true, updatedAt: now },
        \$setOnInsert: { phone: '', addresses: [], avatar: '', wishlist: [], loyaltyPoints: 0, createdAt: now } },
      { upsert: true });
  " >>"$LOG" 2>&1 || fail "the admin was not created in MongoDB"
  ok "base admin in MongoDB (externalId=$ADMIN_USUARIO, role=admin)"
  fi

  # Technical identity of the POS backend: its client_credentials token carries a
  # `sub` that the API looks up in users. It is not a person and does not log in.
  local token sub
  token=$(curl -fsS -X POST "$URL_AUTH/application/o/token/" \
    -u "pos-backend-svc:${S2S_CLIENT_SECRET}" \
    -d grant_type=client_credentials -d scope=glamour-pos | jq -r .access_token) || fail "the S2S token was not obtained"
  sub=$(python3 -c 'import sys,json,base64;p=sys.argv[1].split(".")[1];print(json.loads(base64.urlsafe_b64decode(p+"="*(-len(p)%4)))["sub"])' "$token" 2>/dev/null)
  [[ -n "$sub" && "$sub" != null ]] || fail "could not read the sub of the S2S token"
  mongo_admin --eval "
    const g = db.getSiblingDB('glamour');
    const now = new Date();
    g.users.updateOne(
      { email: 'svc-pos-backend@glamour.internal' },
      { \$set: { name: 'POS Backend Service', role: 'admin', active: true, externalId: '${sub}', updatedAt: now },
        \$setOnInsert: { email: 'svc-pos-backend@glamour.internal', phone: '', addresses: [], avatar: '', wishlist: [], loyaltyPoints: 0, createdAt: now } },
      { upsert: true });
  " >>"$LOG" 2>&1 || fail "the POS technical identity was not created"
  ok "POS technical identity (sub=$sub)"

  # Empty search index with its configuration.
  "${COMPOSE[@]}" exec -T glamour-api /app/reindex >>"$LOG" 2>&1 && ok "Meilisearch reindexed" || warn "reindex failed (not critical without products); repeat it after loading the catalog"
}

step_13() {
  load_data; load_secrets
  cat > /etc/systemd/system/glamour-sync-jwks.service <<EOF
[Unit]
Description=GLAMOUR — sincroniza las claves de Authentik en Kong
After=docker.service
Wants=docker.service

[Service]
Type=oneshot
Environment=AUTHENTIK_URL=${URL_AUTH}
WorkingDirectory=${GENERATED}/gateway
# Through bash and not directly: with SELinux, systemd (init_t) cannot execute a
# script that lives under /root (admin_home_t) and the timer failed with 203/EXEC.
ExecStart=/bin/bash ${GENERATED}/gateway/sync-jwks.sh --reload
EOF
  cp "$OPS/gateway/glamour-sync-jwks.timer" /etc/systemd/system/
  install -m 750 "$HERE/backup.sh" /usr/local/sbin/glamour-respaldar
  cat > /etc/cron.d/glamour-respaldo <<EOF
# Daily GLAMOUR backup (MongoDB, Authentik and uploads), 7-day retention.
0 3 * * * root GLAMOUR_PRODUCCION=${HERE} /usr/local/sbin/glamour-respaldar >> /var/log/glamour-respaldo.log 2>&1
EOF
  systemctl daemon-reload
  systemctl enable --now glamour-sync-jwks.timer >/dev/null 2>&1 || fail "JWKS timer"
  ok "JWKS keys timer every 15 min · daily backup 03:00 in /var/backups/glamour"
  GLAMOUR_PRODUCCION="$HERE" /usr/local/sbin/glamour-respaldar >>"$LOG" 2>&1 && ok "first backup done" || warn "the first backup failed: check /usr/local/sbin/glamour-respaldar"
}

step_14() {
  load_data; load_secrets
  local errors=0 url code
  for url in "$URL_STORE" "$URL_ADMIN" "$URL_POS" "$URL_AUTH/-/health/live/" "$URL_API/api/v1/health" "$URL_API/pos/health"; do
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$url")
    if [[ "$code" =~ ^(200|204)$ ]]; then ok "$url → $code"; else warn "$url → $code"; errors=$((errors + 1)); fi
  done
  local people technical other_counts
  people=$(mongo_admin --eval 'db.getSiblingDB("glamour").users.countDocuments({email: {$ne: "svc-pos-backend@glamour.internal"}})')
  technical=$(mongo_admin --eval 'db.getSiblingDB("glamour").users.countDocuments({email: "svc-pos-backend@glamour.internal"})')
  other_counts=$(mongo_admin --eval 'const g=db.getSiblingDB("glamour"); ["products","pos_sales","orders","pos_cashiers","branches"].map(c=>c+"="+g.getCollection(c).countDocuments()).join(" ")')
  info "users: ${people} person(s) + ${technical} technical identity · ${other_counts}"
  [[ "$people" == 1 ]] || { warn "exactly 1 person was expected (the base admin)"; errors=$((errors + 1)); }
  # Nothing but 22/80/443 towards the outside.
  local exposed
  exposed=$(ss -Htlnp | awk '{print $4}' | grep -vE '^(127\.|\[::1\]|172\.|\[::ffff:127)' | grep -oE '[0-9]+$' | sort -un | tr '\n' ' ')
  info "TCP ports listening outside the loopback: ${exposed}"
  info "memory:"; docker stats --no-stream --format '    {{.Name}}\t{{.MemUsage}}' | sort | tee -a "$LOG"
  free -m | awk 'NR==2 {printf "    RAM used %d MB of %d MB · available %d MB\n", $3, $2, $7}' | tee -a "$LOG"
  if (( errors > 0 )); then
    warn "verification with ${errors} warning(s): review above before handing over"
    return 1
  fi
  printf '\n%s✓ GLAMOUR in production.%s Credentials: %s\n' "$C_OK" "$N" "$CREDENTIALS_FILE"
  printf '  Next: log in to %s with %s, create the branch and the admin register access (DESPLIEGUE_PRODUCCION.md §6).\n' "$URL_ADMIN" "$ADMIN_EMAIL"
}

# ── Main ───────────────────────────────────────────────────────────────────
from_step=1; to_step=${#STEPS[@]}
while [[ $# -gt 0 ]]; do
  case "$1" in
    --desde) from_step="$2"; shift 2 ;;
    --solo)  from_step="$2"; to_step="$2"; shift 2 ;;
    --lista) for i in "${!STEPS[@]}"; do printf '%2d. %s\n' $((i + 1)) "${STEPS[$i]}"; done; exit 0 ;;
    -h|--help) sed -n '2,21p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
[[ "$from_step" =~ ^[0-9]+$ && "$to_step" =~ ^[0-9]+$ ]] || { echo "--desde/--solo need a number" >&2; exit 2; }
(( from_step >= 1 && to_step <= ${#STEPS[@]} && from_step <= to_step )) || { echo "step out of range (1-${#STEPS[@]})" >&2; exit 2; }

[[ "$(id -u)" -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
touch "$LOG"; chmod 600 "$LOG"
require_cmd awk
for ((CURRENT_STEP = from_step; CURRENT_STEP <= to_step; CURRENT_STEP++)); do
  step_title "$CURRENT_STEP" "${STEPS[$((CURRENT_STEP - 1))]}"
  "step_${CURRENT_STEP}" || fail "step ${CURRENT_STEP} ended with an error"
done
