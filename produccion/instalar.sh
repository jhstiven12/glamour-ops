#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  GLAMOUR — instalación de PRODUCCIÓN en Ubuntu 22.04/24.04 o Oracle Linux 9.8+
#  (x86_64 o arm64 en Ubuntu; x86_64/RHCK en Oracle Linux).
#  Guía: DESPLIEGUE_PRODUCCION.md
#
#    sudo ./instalar.sh                 # todo, del paso 1 al 14
#    sudo ./instalar.sh --desde 9       # retomar en un paso
#    sudo ./instalar.sh --solo 13       # repetir un paso (p. ej. verificación)
#    sudo ./instalar.sh --lista         # ver los pasos
#
#  Lee ops/produccion/datos.env (copia de .env.prod.example). Genera y guarda:
#    ops/produccion/.env            secretos del stack (600)
#    glamour-go/.env                config de los backends (600)
#    /root/glamour-credenciales.txt contraseñas para personas (600)
#
#  Es idempotente: repetirlo no duplica usuarios ni cambia contraseñas.
#  La base de datos queda VACÍA salvo el admin base y la identidad técnica del
#  backend POS (pos-backend-svc). Nunca ejecuta seed-data ni datos de demo.
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail

AQUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OPS="$(cd "$AQUI/.." && pwd)"
RAIZ="$(cd "$OPS/.." && pwd)"
DATOS="$AQUI/datos.env"
SECRETOS="$AQUI/.env"
GO_ENV="$RAIZ/glamour-go/.env"
CREDENCIALES="/root/glamour-credenciales.txt"
GENERADO="$AQUI/generado"
LOG="/var/log/glamour-instalacion.log"
COMPOSE=(docker compose --project-directory "$AQUI" --env-file "$SECRETOS" -f "$AQUI/docker-compose.prod.yml")

# ── Utilidades ─────────────────────────────────────────────────────────────
C_OK=$'\e[32m'; C_ERR=$'\e[31m'; C_AV=$'\e[33m'; C_T=$'\e[1;36m'; N=$'\e[0m'
paso_titulo() { printf '\n%s━━ Paso %s · %s%s\n' "$C_T" "$1" "$2" "$N" | tee -a "$LOG"; }
ok()    { printf '  %s✓%s %s\n' "$C_OK" "$N" "$*" | tee -a "$LOG"; }
aviso() { printf '  %s!%s %s\n' "$C_AV" "$N" "$*" | tee -a "$LOG"; }
info()  { printf '  · %s\n' "$*" | tee -a "$LOG"; }
fallar() { printf '\n  %s✗ %s%s\n  Revisa %s y retoma con: sudo %s --desde %s\n' "$C_ERR" "$*" "$N" "$LOG" "$0" "${PASO_ACTUAL:-1}" >&2; exit 1; }

requerir_cmd() { command -v "$1" >/dev/null 2>&1 || fallar "falta el comando $1"; }

# Espera hasta que el comando responda bien (intentos cada 5 s).
esperar() {
  local descripcion="$1" intentos="$2"; shift 2
  local i
  for ((i = 1; i <= intentos; i++)); do
    if "$@" >/dev/null 2>&1; then ok "$descripcion"; return 0; fi
    sleep 5
  done
  fallar "$descripcion: no respondió en $((intentos * 5)) s"
}

salud_contenedor() {
  [[ "$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$1" 2>/dev/null)" =~ ^(healthy|running)$ ]]
}
sano() { [[ "$(docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null)" == healthy ]]; }

aleatorio_hex() { openssl rand -hex "$1"; }
aleatorio_clave() { openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c "$1"; }

# Lee KEY de un archivo KEY=VALUE sin ejecutarlo.
leer_var() {
  local archivo="$1" clave="$2"
  [[ -f "$archivo" ]] || return 0
  grep -E "^${clave}=" "$archivo" | tail -1 | cut -d= -f2-
}

# Escribe o reemplaza KEY=VALUE en un archivo 600.
poner_var() {
  local archivo="$1" clave="$2" valor="$3" tmp
  touch "$archivo"; chmod 600 "$archivo"
  tmp="$(mktemp)"
  grep -vE "^${clave}=" "$archivo" > "$tmp" || true
  printf '%s=%s\n' "$clave" "$valor" >> "$tmp"
  cat "$tmp" > "$archivo"; rm -f "$tmp"
}

# Genera el secreto solo si no existe: repetir la instalación no rota nada.
secreto() {
  local clave="$1" generador="$2" actual
  actual="$(leer_var "$SECRETOS" "$clave")"
  if [[ -z "$actual" ]]; then
    actual="$($generador)"
    poner_var "$SECRETOS" "$clave" "$actual"
  fi
  printf -v "$clave" '%s' "$actual"
  export "${clave?}"
}

cargar_datos() {
  [[ -f "$DATOS" ]] || fallar "falta $DATOS (cópialo de .env.prod.example y llénalo)"
  local clave valor
  while IFS='=' read -r clave valor; do
    [[ "$clave" =~ ^[A-Z_]+$ ]] || continue
    printf -v "$clave" '%s' "$valor"
    export "${clave?}"
  done < <(grep -vE '^\s*(#|$)' "$DATOS")
  if [[ -z "${IP_PUBLICA:-}" ]]; then
    # Vacía en datos.env: se pregunta a internet (sirve también detrás de NAT,
    # como en AWS o Google Cloud, donde la interfaz solo tiene la IP privada).
    IP_PUBLICA="$(curl -4 -fsS --max-time 10 https://api.ipify.org 2>/dev/null || curl -4 -fsS --max-time 10 https://ifconfig.me 2>/dev/null || true)"
    [[ -n "$IP_PUBLICA" ]] || fallar "no se pudo detectar la IP pública: escríbela en IP_PUBLICA (datos.env)"
    export IP_PUBLICA
  fi
  [[ "$IP_PUBLICA" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || fallar "IP_PUBLICA no parece una IPv4: $IP_PUBLICA"
  [[ -n "${ADMIN_EMAIL:-}" && "$ADMIN_EMAIL" == *@*.* ]] || fallar "ADMIN_EMAIL vacío o inválido en datos.env"
  [[ -n "${CORREO_LETSENCRYPT:-}" ]] || CORREO_LETSENCRYPT="$ADMIN_EMAIL"
  ADMIN_USUARIO="$(printf '%s' "${ADMIN_USUARIO:-admin}" | tr 'A-Z' 'a-z')"
  [[ "$ADMIN_USUARIO" =~ ^[a-z0-9._-]{3,40}$ ]] || fallar "ADMIN_USUARIO inválido (a-z, 0-9, . _ -)"
  ADMIN_NOMBRE="${ADMIN_NOMBRE:-Administrador GLAMOUR}"
  if [[ -z "${DOMINIO_BASE:-}" ]]; then DOMINIO_BASE="${IP_PUBLICA//./-}.sslip.io"; fi
  DOMINIO_BASE="$(printf '%s' "$DOMINIO_BASE" | tr 'A-Z' 'a-z')"
  export CORREO_LETSENCRYPT ADMIN_USUARIO ADMIN_NOMBRE DOMINIO_BASE
  URL_TIENDA="https://tienda.$DOMINIO_BASE"; URL_ADMIN="https://admin.$DOMINIO_BASE"
  URL_POS="https://pos.$DOMINIO_BASE";       URL_AUTH="https://auth.$DOMINIO_BASE"
  URL_API="https://api.$DOMINIO_BASE"
}

# Proveedor de nube, solo para dar el aviso correcto sobre su firewall.
detectar_proveedor() {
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

aviso_firewall_proveedor() {
  case "$(detectar_proveedor)" in
    oracle)       aviso "Oracle Cloud: la Security List (o NSG) de la subred debe permitir TCP 80 y 443 desde 0.0.0.0/0" ;;
    aws)          aviso "AWS: el Security Group de la instancia debe permitir TCP 80 y 443 desde 0.0.0.0/0" ;;
    gcp)          aviso "Google Cloud: marca «Permitir tráfico HTTP/HTTPS» en la VM o crea una regla de firewall para TCP 80 y 443" ;;
    azure)        aviso "Azure: el Network Security Group debe permitir TCP 80 y 443 desde Internet" ;;
    digitalocean) aviso "DigitalOcean: si usas Cloud Firewall, debe permitir TCP 80 y 443" ;;
    hetzner)      aviso "Hetzner: si usas Firewall de Hetzner Cloud, debe permitir TCP 80 y 443" ;;
    *)            aviso "si tu proveedor tiene un firewall en su panel, debe permitir TCP 80 y 443 desde internet" ;;
  esac
}

# Los valores públicos que docker compose interpola van también en .env.
sincronizar_publicos() {
  local clave
  for clave in DOMINIO_BASE CORREO_LETSENCRYPT ADMIN_EMAIL WHATSAPP_CHECKOUT_NUMBER; do
    poner_var "$SECRETOS" "$clave" "${!clave:-}"
  done
  poner_var "$SECRETOS" AUTHENTIK_TAG "${AUTHENTIK_TAG:-2025.10}"
  # Hilos para Go y Kong: los del servidor, con techo de 2 (la memoria manda).
  local cpus; cpus=$(nproc 2>/dev/null || echo 1)
  (( cpus > 2 )) && cpus=2
  poner_var "$SECRETOS" GLAMOUR_CPUS "$cpus"
}

cargar_secretos() {
  [[ -f "$SECRETOS" ]] || return 0
  local clave valor
  while IFS='=' read -r clave valor; do
    [[ "$clave" =~ ^[A-Z_0-9]+$ ]] || continue
    printf -v "$clave" '%s' "$valor"
    export "${clave?}"
  done < <(grep -vE '^\s*(#|$)' "$SECRETOS")
}

mongo_admin() {
  mongo_shell "mongodb://mongoAdmin:${MONGO_ROOT_PASSWORD}@127.0.0.1:27017/admin?directConnection=true" "$@"
}

mongo_en_contenedor() {
  docker container inspect glamour-mongodb >/dev/null 2>&1
}

mongo_shell() {
  if mongo_en_contenedor; then
    docker exec glamour-mongodb mongosh --quiet "$@"
  else
    mongosh --quiet "$@"
  fi
}

mongo_version() {
  if mongo_en_contenedor; then
    docker exec glamour-mongodb mongod --version
  else
    mongod --version
  fi
}

# ── Pasos ──────────────────────────────────────────────────────────────────
PASOS=(
  "Requisitos del servidor"
  "Sistema: swap, zona horaria, parches automáticos"
  "Firewall del servidor (firewalld, ufw o iptables)"
  "Docker Engine y Compose"
  "Código: repos en la versión elegida"
  "MongoDB nativo con replica set y autenticación"
  "Secretos y configuración"
  "Authentik (identidad)"
  "Configurar Authentik: apps, grupos y admin base"
  "HTTPS con Caddy"
  "Gateway, backends y frontends"
  "Usuarios en MongoDB: admin base e identidad del POS"
  "Tareas programadas: claves JWKS y respaldos"
  "Verificación final"
)

paso_1() {
  [[ "$(id -u)" -eq 0 ]] || fallar "ejecuta con sudo"
  # shellcheck source=/dev/null
  . /etc/os-release
  local sistema
  if [[ "$ID" == ubuntu && "$VERSION_ID" =~ ^(22\.04|24\.04)$ ]]; then
    sistema="Ubuntu $VERSION_ID"
  elif [[ "$ID" == ol && "$VERSION_ID" =~ ^9\.[0-9]+$ ]]; then
    sistema="Oracle Linux $VERSION_ID"
    if [[ "$(uname -m)" == aarch64 ]]; then
      aviso "Oracle Linux ARM64: MongoDB se ejecutará en la imagen oficial mongo:8.0; MongoDB no certifica Oracle Linux ARM64 ni UEK"
    elif [[ "$(uname -m)" == x86_64 ]]; then
      [[ "$(uname -r)" != *uek* ]] || fallar "MongoDB Community en Oracle Linux x86_64 requiere RHCK; arranca con Red Hat Compatible Kernel y vuelve a ejecutar el instalador"
    else
      fallar "Oracle Linux requiere x86_64 o aarch64; arquitectura detectada: $(uname -m)"
    fi
  else
    fallar "se espera Ubuntu 22.04/24.04 u Oracle Linux 9.x (es $PRETTY_NAME)"
  fi
  [[ "$(uname -m)" =~ ^(x86_64|aarch64)$ ]] || fallar "arquitectura $(uname -m) no soportada (x86_64 o aarch64)"
  local ram_mb; ram_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
  (( ram_mb >= 3800 )) || fallar "RAM ${ram_mb} MB: se necesitan al menos 4 GB (recomendado 6 GB)"
  (( ram_mb >= 5800 )) || aviso "RAM ${ram_mb} MB: funciona, pero ajustado; el swap hará de colchón (recomendado 6 GB)"
  local disco_gb; disco_gb=$(df -BG --output=avail / | tail -1 | tr -dc 0-9)
  (( disco_gb >= 20 )) || fallar "disco libre ${disco_gb} GB: se necesitan al menos 20 GB"
  cargar_datos
  ok "$sistema $(uname -m) · $(nproc) CPU · RAM ${ram_mb} MB · disco libre ${disco_gb} GB · proveedor: $(detectar_proveedor)"
  ok "dominio base: $DOMINIO_BASE"
  if ! getent hosts "auth.$DOMINIO_BASE" | grep -q "$IP_PUBLICA"; then
    aviso "auth.$DOMINIO_BASE no resuelve aún a $IP_PUBLICA (con dominio propio, revisa los registros A)"
  fi
}

paso_2() {
  # shellcheck source=/dev/null
  . /etc/os-release
  if [[ "$ID" == ol ]]; then
    dnf -q makecache >>"$LOG" 2>&1 || fallar "dnf makecache"
    dnf install -y -q git curl jq python3 openssl ca-certificates gnupg2 chrony \
      dnf-plugins-core firewalld >>"$LOG" 2>&1 || fallar "no se instalaron los paquetes base"
    systemctl enable --now chronyd >/dev/null 2>&1 || fallar "no se inició chronyd"
  else
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq >>"$LOG" 2>&1 || fallar "apt-get update"
    apt-get install -y -qq git curl jq python3 openssl ca-certificates gnupg \
      unattended-upgrades chrony >>"$LOG" 2>&1 || fallar "no se instalaron los paquetes base"
  fi
  local swap_mb ram_mb tam
  swap_mb=$(free -m | awk '/^Swap:/ {print $2}')
  ram_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
  # Con poca RAM más colchón; si el proveedor ya trae swap suficiente, se usa ese.
  tam=3G; (( ram_mb >= 8000 )) && tam=2G
  if (( swap_mb < 1900 )) && ! swapon --show | grep -q /swapfile; then
    fallocate -l "$tam" /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile || fallar "no se pudo crear el swap"
    grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi
  cat > /etc/sysctl.d/90-glamour.conf <<'EOF'
# Swap solo como colchón: la RAM primero.
vm.swappiness=10
vm.vfs_cache_pressure=50
# Redis recomienda overcommit para sus snapshots.
vm.overcommit_memory=1
EOF
  sysctl -q --system
  timedatectl set-timezone America/Bogota
  if [[ "$ID" == ubuntu ]]; then
    dpkg-reconfigure -f noninteractive unattended-upgrades >>"$LOG" 2>&1 || true
  fi
  ok "swap $(swapon --show --noheadings --bytes | awk '{printf "%.1f GB", $3/1073741824}') · swappiness 10 · $(timedatectl show -p Timezone --value)"
}

paso_3() {
  # 80/443 al mundo y 27017 solo desde las redes de Docker (backends → mongod).
  # Los puertos publicados por Docker no pasan por INPUT, pero el tráfico de
  # los contenedores hacia mongod en el host sí.
  if [[ -f /etc/oracle-release ]] || [[ "${ID:-}" == ol ]]; then
    systemctl enable --now firewalld >/dev/null 2>&1 || fallar "no se inició firewalld"
    local zona
    zona=$(firewall-cmd --get-default-zone 2>/dev/null) || fallar "firewalld no está disponible"
    firewall-cmd --zone="$zona" --add-service=ssh >/dev/null \
      && firewall-cmd --permanent --zone="$zona" --add-service=ssh >/dev/null \
      && firewall-cmd --permanent --zone="$zona" --add-port=80/tcp >/dev/null \
      && firewall-cmd --permanent --zone="$zona" --add-port=443/tcp >/dev/null \
      && firewall-cmd --permanent --zone="$zona" --add-port=443/udp >/dev/null \
      && firewall-cmd --permanent --zone="$zona" --add-rich-rule='rule family="ipv4" source address="172.16.0.0/12" port port="27017" protocol="tcp" accept' >/dev/null \
      && firewall-cmd --reload >/dev/null || fallar "firewalld: no se aplicaron las reglas de red"
    ok "firewalld ($zona): SSH, 80/tcp, 443/tcp+udp y 27017 solo desde Docker"
  elif command -v ufw >/dev/null 2>&1 && ufw status | grep -q '^Status: active'; then
    ufw allow 80/tcp >/dev/null && ufw allow 443/tcp >/dev/null && ufw allow 443/udp >/dev/null \
      && ufw allow from 172.16.0.0/12 to any port 27017 proto tcp >/dev/null || fallar "ufw: no se agregaron las reglas"
    ok "ufw: abiertos 80/tcp, 443/tcp+udp; 27017 solo desde Docker"
  else
    local politica rechazo regla agregadas=0
    politica=$(iptables -S INPUT | awk '$1 == "-P" {print $3}')
    rechazo=$(iptables -L INPUT --line-numbers -n | awk '$2 == "REJECT" || $2 == "DROP" {print $1; exit}')
    if [[ "$politica" == ACCEPT && -z "$rechazo" ]]; then
      ok "iptables sin bloqueos en INPUT: nada que abrir"
    else
      # Imágenes como las de Oracle traen un REJECT tras SSH: se abre antes.
      for regla in "-p tcp --dport 80" "-p tcp --dport 443" "-p udp --dport 443" "-s 172.16.0.0/12 -p tcp --dport 27017"; do
        # shellcheck disable=SC2086
        iptables -C INPUT $regla -m conntrack --ctstate NEW -j ACCEPT >/dev/null 2>&1 && continue
        rechazo=$(iptables -L INPUT --line-numbers -n | awk '$2 == "REJECT" || $2 == "DROP" {print $1; exit}')
        if [[ -n "$rechazo" ]]; then
          # shellcheck disable=SC2086
          iptables -I INPUT "$rechazo" $regla -m conntrack --ctstate NEW -j ACCEPT || fallar "iptables: $regla"
        else
          # shellcheck disable=SC2086
          iptables -A INPUT $regla -m conntrack --ctstate NEW -j ACCEPT || fallar "iptables: $regla"
        fi
        agregadas=$((agregadas + 1))
      done
      if (( agregadas > 0 )); then
        # Persistir solo si no hay ufw instalado: iptables-persistent lo desinstala.
        if ! command -v ufw >/dev/null 2>&1; then
          DEBIAN_FRONTEND=noninteractive apt-get install -y -qq iptables-persistent >>"$LOG" 2>&1 || fallar "no se instaló iptables-persistent"
          netfilter-persistent save >>"$LOG" 2>&1 || fallar "no se guardaron las reglas"
        else
          aviso "ufw instalado pero inactivo: las reglas de iptables no sobreviven un reinicio; activa ufw o repite este paso tras reiniciar"
        fi
      fi
      ok "iptables: abiertos 80/tcp, 443/tcp+udp; 27017 solo desde Docker"
    fi
  fi
  aviso_firewall_proveedor
}

paso_4() {
  if ! command -v docker >/dev/null 2>&1; then
    . /etc/os-release
    if [[ "$ID" == ol ]]; then
      dnf config-manager --add-repo https://download.docker.com/linux/rhel/docker-ce.repo >>"$LOG" 2>&1 || fallar "no se agregó el repositorio de Docker para RHEL"
      dnf install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >>"$LOG" 2>&1 || fallar "no se instaló Docker"
    else
      install -m 0755 -d /etc/apt/keyrings
      curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc || fallar "clave de Docker"
      chmod a+r /etc/apt/keyrings/docker.asc
      echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $VERSION_CODENAME stable" > /etc/apt/sources.list.d/docker.list
      apt-get update -qq >>"$LOG" 2>&1
      apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >>"$LOG" 2>&1 || fallar "no se instaló Docker"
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
  docker compose version >/dev/null 2>&1 || fallar "docker compose v2 no disponible"
  ok "$(docker --version | cut -d, -f1) · $(docker compose version --short)"
}

clonar() {
  local repo="$1" carpeta="$2" ref="$3" url destino="$RAIZ/$2"
  url="https://github.com/jhstiven12/$repo.git"
  if [[ ! -d "$destino/.git" ]]; then
    [[ -n "${GITHUB_TOKEN:-}" ]] || fallar "los repos son privados: exporta GITHUB_TOKEN (solo lectura) antes de correr el paso 5"
    git clone -q "https://x-access-token:${GITHUB_TOKEN}@github.com/jhstiven12/$repo.git" "$destino" >>"$LOG" 2>&1 || fallar "no se pudo clonar $repo"
    # El token no queda guardado en el remoto.
    git -C "$destino" remote set-url origin "$url"
  fi
  if [[ -n "${GITHUB_TOKEN:-}" ]]; then
    git -C "$destino" -c "http.extraHeader=Authorization: Basic $(printf 'x-access-token:%s' "$GITHUB_TOKEN" | base64 -w0)" fetch -q --tags origin >>"$LOG" 2>&1 || fallar "no se pudo actualizar $repo"
  else
    git -C "$destino" fetch -q --tags origin >>"$LOG" 2>&1 || aviso "$repo: sin GITHUB_TOKEN no se pudo actualizar; se usa lo que ya hay"
  fi
  if git -C "$destino" rev-parse -q --verify "origin/$ref" >/dev/null; then
    git -C "$destino" checkout -q -B "$ref" "origin/$ref" || fallar "$repo: checkout $ref"
  else
    git -C "$destino" checkout -q "$ref" || fallar "$repo: no existe la rama o tag $ref"
  fi
  ok "$repo → $carpeta @ $ref ($(git -C "$destino" rev-parse --short HEAD))"
}

paso_5() {
  cargar_datos
  clonar glamour-api        glamour-go       "${REF_GLAMOUR_API:-main}"
  clonar glamour-storefront storefront-next  "${REF_STOREFRONT:-main}"
  clonar glamour-admin      admin-panel      "${REF_ADMIN:-main}"
  clonar glamour-pos        pos-frontend     "${REF_POS:-main}"
  info "ops (este repo) se usa tal como está en $OPS ($(git -C "$OPS" rev-parse --short HEAD 2>/dev/null || echo 'sin git'))"
  mkdir -p "$RAIZ/uploads"
  chmod 755 "$RAIZ/uploads"
}

paso_6() {
  cargar_datos
  secreto MONGO_ROOT_PASSWORD "aleatorio_clave 32"
  secreto MONGO_APP_PASSWORD "aleatorio_clave 32"
  # shellcheck source=/dev/null
  . /etc/os-release
  local serie="7.0"
  # MongoDB 7.0 no publica paquetes para Ubuntu 24.04; Oracle Linux 9 usa RPM 8.0.
  [[ "$ID" == ubuntu && "$VERSION_ID" == 24.04 ]] && serie="8.0"
  [[ "$ID" == ol ]] && serie="8.0"
  local arquitectura; arquitectura=$(uname -m)
  if [[ "$ID" == ol && "$arquitectura" == aarch64 ]]; then
    local imagen_mongo=mongo:8.0 archivo_conf="$GENERADO/mongodb-arm64.conf" archivo_clave="$GENERADO/mongodb-arm64.key"
    mkdir -p "$GENERADO"
    docker pull "$imagen_mongo" >>"$LOG" 2>&1 || fallar "no se descargó la imagen oficial $imagen_mongo"
    docker volume create glamour-mongodb-data >/dev/null || fallar "no se creó el volumen persistente de MongoDB"
    if [[ ! -f "$archivo_clave" ]]; then
      openssl rand -base64 756 > "$archivo_clave"
      chmod 600 "$archivo_clave"
    fi
    cat > "$archivo_conf" <<'EOF'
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
    chmod 644 "$archivo_conf"
    if ! docker container inspect glamour-mongodb >/dev/null 2>&1; then
      docker run --rm --user 0 \
        --mount source=glamour-mongodb-data,target=/data/db \
        --volume "$archivo_clave:/tmp/mongod.key:ro,Z" \
        --entrypoint sh "$imagen_mongo" -c 'install -o mongodb -g mongodb -m 400 /tmp/mongod.key /data/db/mongod.key' \
        >>"$LOG" 2>&1 || fallar "no se preparó la clave de réplica de MongoDB"
      local ip_docker; ip_docker=$(ip -4 addr show docker0 | awk '/inet / {print $2}' | cut -d/ -f1)
      [[ -n "$ip_docker" ]] || fallar "no hay interfaz docker0"
      docker run -d --name glamour-mongodb --restart unless-stopped --memory 700m \
        --log-opt max-size=10m --log-opt max-file=3 \
        --publish 127.0.0.1:27017:27017 --publish "$ip_docker:27017:27017" \
        --mount source=glamour-mongodb-data,target=/data/db \
        --volume "$archivo_conf:/etc/mongod.conf:ro,Z" \
        "$imagen_mongo" mongod --config /etc/mongod.conf >>"$LOG" 2>&1 \
        || fallar "no arrancó el contenedor glamour-mongodb"
    else
      if [[ "$(docker inspect -f '{{.State.Running}}' glamour-mongodb 2>/dev/null)" != true ]]; then
        docker start glamour-mongodb >>"$LOG" 2>&1 || fallar "no se inició el contenedor glamour-mongodb"
      fi
    fi
    esperar "MongoDB ARM64 en contenedor" 36 mongo_shell --eval 'db.runCommand({ping:1})'
    if ! mongo_admin --eval 'db.runCommand({ping:1})' >/dev/null 2>&1; then
      mongo_shell --eval 'try { rs.status().ok } catch (e) { rs.initiate({_id:"rs0", members:[{_id:0, host:"127.0.0.1:27017"}]}) }' >>"$LOG" 2>&1
      esperar "replica set rs0 primario" 24 mongo_shell --eval 'if (!db.hello().isWritablePrimary) quit(1)'
      mongo_shell admin --eval "
        db.createUser({user:'mongoAdmin', pwd:'${MONGO_ROOT_PASSWORD}', roles:['root']});
      " >>"$LOG" 2>&1 || fallar "no se creó el usuario administrador de MongoDB"
    fi
    esperar "MongoDB ARM64 autenticado" 24 mongo_admin --eval 'if (!db.hello().isWritablePrimary) quit(1)'
    mongo_admin --eval "
      const g = db.getSiblingDB('glamour');
      if (!g.getUser('glamour')) g.createUser({user:'glamour', pwd:'${MONGO_APP_PASSWORD}', roles:[{role:'readWrite', db:'glamour'}]});
    " >>"$LOG" 2>&1 || fallar "no se creó el usuario de aplicación de MongoDB"
    ok "MongoDB $(mongo_version | awk 'NR==1 {print $3}') · imagen $imagen_mongo · volumen persistente · rs0 · auth"
    info "base glamour: $(mongo_admin --eval 'db.getSiblingDB("glamour").getCollectionNames().length') colecciones"
    return 0
  fi
  local mongo_usuario=mongodb mongo_dbpath=/var/lib/mongodb mongo_keyfile=/etc/mongod.key
  if [[ "$ID" == ol ]]; then
    mongo_usuario=mongod
    mongo_dbpath=/var/lib/mongo
    mongo_keyfile="$mongo_dbpath/mongod.key"
  fi
  if ! command -v mongod >/dev/null 2>&1; then
    if [[ "$ID" == ol ]]; then
      cat > "/etc/yum.repos.d/mongodb-org-${serie}.repo" <<EOF
[mongodb-org-${serie}]
name=MongoDB Repository
baseurl=https://repo.mongodb.org/yum/redhat/9/mongodb-org/${serie}/x86_64/
gpgcheck=1
enabled=1
gpgkey=https://pgp.mongodb.com/server-${serie}.asc
EOF
      dnf install -y -q mongodb-org >>"$LOG" 2>&1 || fallar "no se instaló mongodb-org ${serie}"
    else
      curl -fsSL "https://pgp.mongodb.com/server-${serie}.asc" | gpg --dearmor -o "/usr/share/keyrings/mongodb-server-${serie}.gpg" || fallar "clave de MongoDB"
      echo "deb [ arch=arm64,amd64 signed-by=/usr/share/keyrings/mongodb-server-${serie}.gpg ] https://repo.mongodb.org/apt/ubuntu ${VERSION_CODENAME}/mongodb-org/${serie} multiverse" \
        > "/etc/apt/sources.list.d/mongodb-org-${serie}.list"
      apt-get update -qq >>"$LOG" 2>&1
      apt-get install -y -qq mongodb-org >>"$LOG" 2>&1 || fallar "no se instaló mongodb-org ${serie}"
    fi
  fi
  # docker0 existe desde el paso 4; mongod escucha ahí para los contenedores.
  local ip_docker; ip_docker=$(ip -4 addr show docker0 | awk '/inet / {print $2}' | cut -d/ -f1)
  [[ -n "$ip_docker" ]] || fallar "no hay interfaz docker0"
  if [[ ! -f "$mongo_keyfile" ]]; then
    openssl rand -base64 756 > "$mongo_keyfile"
    chown "$mongo_usuario:$mongo_usuario" "$mongo_keyfile"; chmod 400 "$mongo_keyfile"
  fi
  local con_auth=0
  grep -q 'authorization: enabled' /etc/mongod.conf 2>/dev/null && con_auth=1
  escribir_mongod_conf() {
    local seguridad=""
    if [[ "$1" == 1 ]]; then
      seguridad=$(printf 'security:\n  authorization: enabled\n  keyFile: %s' "$mongo_keyfile")
    fi
    cat > /etc/mongod.conf <<EOF
# GLAMOUR producción — generado por instalar.sh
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
  bindIp: 127.0.0.1,${ip_docker}
processManagement:
  timeZoneInfo: /usr/share/zoneinfo
replication:
  replSetName: rs0
${seguridad}
EOF
  }
  # mongod necesita docker0 al arrancar tras un reinicio.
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
  if [[ "$con_auth" == 0 ]]; then
    escribir_mongod_conf 0
    systemctl enable --now mongod >/dev/null 2>&1; systemctl restart mongod
    esperar "mongod arriba" 24 mongo_shell --eval 'db.runCommand({ping:1})'
    mongo_shell --eval 'try { rs.status().ok } catch (e) { rs.initiate({_id:"rs0", members:[{_id:0, host:"127.0.0.1:27017"}]}) }' >>"$LOG" 2>&1
    esperar "replica set rs0 primario" 24 mongo_shell --eval 'if (!db.hello().isWritablePrimary) quit(1)'
    mongo_shell admin --eval "
      db.createUser({user:'mongoAdmin', pwd:'${MONGO_ROOT_PASSWORD}', roles:['root']});
    " >>"$LOG" 2>&1 || fallar "no se creó el usuario administrador de MongoDB"
    escribir_mongod_conf 1
    systemctl restart mongod
  fi
  esperar "MongoDB con autenticación" 24 mongo_admin --eval 'if (!db.hello().isWritablePrimary) quit(1)'
  mongo_admin --eval "
    const g = db.getSiblingDB('glamour');
    if (!g.getUser('glamour')) g.createUser({user:'glamour', pwd:'${MONGO_APP_PASSWORD}', roles:[{role:'readWrite', db:'glamour'}]});
  " >>"$LOG" 2>&1 || fallar "no se creó el usuario de aplicación de MongoDB"
  local colecciones
  colecciones=$(mongo_admin --eval 'db.getSiblingDB("glamour").getCollectionNames().length')
  ok "MongoDB $(mongod --version | awk 'NR==1 {print $3}') · rs0 · auth · escucha en 127.0.0.1 y ${ip_docker}"
  info "base glamour: ${colecciones} colecciones (vacía al instalar; la API crea índices al arrancar)"
}

paso_7() {
  cargar_datos
  touch "$SECRETOS"; chmod 600 "$SECRETOS"
  secreto MONGO_ROOT_PASSWORD "aleatorio_clave 32"
  secreto MONGO_APP_PASSWORD "aleatorio_clave 32"
  secreto GATEWAY_SHARED_SECRET "aleatorio_hex 32"
  secreto MEILI_MASTER_KEY "aleatorio_hex 32"
  secreto TELEMETRY_SALT "aleatorio_hex 32"
  # Cifra en la base las credenciales de caja (AES-256). Si se pierde, el POS
  # las vuelve a pedir a Authentik en el siguiente inicio de cada cajero.
  secreto POS_CREDENTIAL_KEY "aleatorio_hex 32"
  secreto AUTHENTIK_PG_PASSWORD "aleatorio_clave 40"
  secreto AUTHENTIK_SECRET_KEY "aleatorio_clave 60"
  secreto AUTHENTIK_BOOTSTRAP_PASSWORD "aleatorio_clave 24"
  secreto AUTHENTIK_BOOTSTRAP_TOKEN "aleatorio_clave 60"
  secreto ADMIN_PASSWORD "aleatorio_clave 20"
  sincronizar_publicos

  if [[ ! -f "$CREDENCIALES" ]]; then
    install -m 600 /dev/null "$CREDENCIALES"
  fi
  cat > "$CREDENCIALES" <<EOF
# GLAMOUR — credenciales de producción (NO compartir, NO commitear)
# Generado por instalar.sh el $(date '+%Y-%m-%d %H:%M')

Tienda .......... $URL_TIENDA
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
  chmod 600 "$CREDENCIALES"
  ok "secretos en $SECRETOS (600) · credenciales en $CREDENCIALES (600)"
}

# glamour-go/.env: lo que no va en el compose. Se reescribe entero cada vez.
escribir_go_env() {
  cargar_secretos
  local tmp; tmp="$(mktemp)"
  cat > "$tmp" <<EOF
# Generado por ops/produccion/instalar.sh — NO commitear, NO editar a mano.
# Lo que depende de la red (URLs, Mongo, Redis, Meili) está en
# ops/produccion/docker-compose.prod.yml y tiene prioridad sobre esto.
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

AUTHENTIK_TOKEN=${AUTHENTIK_TOKEN_CONSULTA:-}
AUTHENTIK_TOKEN_POS=${AUTHENTIK_TOKEN_POS:-}
AUTHENTIK_PROVEEDOR=glamour-api
AUTHENTIK_PROVEEDOR_POS=glamour-pos
EOF
  install -m 600 "$tmp" "$GO_ENV"; rm -f "$tmp"
}

paso_8() {
  cargar_datos; cargar_secretos
  [[ -n "${AUTHENTIK_SECRET_KEY:-}" ]] || fallar "faltan secretos: corre el paso 7"
  escribir_go_env
  chown -R 1000:1000 "$AQUI/authentik/media" 2>/dev/null || true
  "${COMPOSE[@]}" up -d redis authentik-postgres authentik-server authentik-worker >>"$LOG" 2>&1 || fallar "no arrancó Authentik"
  info "primer arranque de Authentik: migra la base (2 a 5 min con 1 CPU)…"
  esperar "Authentik listo" 90 sano glamour-authentik-server
}

# El admin base solo sirve para el primer acceso. Si ya hay otro administrador
# activo y el base no está, es que la persona dueña lo borró: no se recrea.
# Ante cualquier duda (Mongo sin responder, base vacía) se crea, como siempre.
conservar_admin_base() {
  local otros base
  otros=$(mongo_admin --eval "db.getSiblingDB('glamour').users.countDocuments({role: 'admin', active: true, email: {\$ne: 'svc-pos-backend@glamour.internal'}, externalId: {\$ne: '${ADMIN_USUARIO}'}})" 2>/dev/null) || return 0
  base=$(mongo_admin --eval "db.getSiblingDB('glamour').users.countDocuments({externalId: '${ADMIN_USUARIO}'})" 2>/dev/null) || return 0
  [[ "$otros" =~ ^[0-9]+$ && "$base" =~ ^[0-9]+$ ]] || return 0
  (( otros == 0 || base > 0 ))
}

paso_9() {
  cargar_datos; cargar_secretos
  CREAR_ADMIN_BASE=1
  conservar_admin_base || CREAR_ADMIN_BASE=0
  mkdir -p "$GENERADO"
  local salida="$GENERADO/authentik-secretos.env"
  # Corre en un contenedor de la red del stack: Authentik no publica puertos.
  # El worker crea los flujos por defecto después de que el servidor responde:
  # se reintenta hasta que existan (el script es idempotente).
  local intento
  for intento in 1 2 3 4 5 6 7 8 9 10; do
    configurar_authentik && break
    (( intento == 10 )) && fallar "configurar_authentik.py falló 10 veces (mira $LOG)"
    info "Authentik aún prepara sus flujos; reintento en 30 s ($intento/10)…"
    sleep 30
  done
  [[ -s "$salida" ]] || fallar "configurar_authentik.py no dejó secretos"
  local clave
  for clave in OIDC_CLIENT_SECRET POS_CLIENT_SECRET S2S_CLIENT_SECRET; do
    poner_var "$SECRETOS" "$clave" "$(leer_var "$salida" "$clave")"
  done
  rm -f "$salida"
  if [[ "$CREAR_ADMIN_BASE" == 1 ]]; then
    ok "apps, grupos, marca y admin base ($ADMIN_EMAIL) en Authentik"
  else
    ok "apps, grupos y marca en Authentik (admin base omitido: ya hay otros administradores)"
  fi
  cuentas_de_servicio
}

configurar_authentik() {
  docker run --rm --network glamour_default \
    -v "$AQUI/authentik:/w:ro" -v "$GENERADO:/salida" \
    -e AUTHENTIK_URL=http://glamour-authentik-server:9000 \
    -e AUTHENTIK_TOKEN="$AUTHENTIK_BOOTSTRAP_TOKEN" \
    -e ADMIN_URL="$URL_ADMIN" -e POS_URL="$URL_POS" -e STORE_URL="$URL_TIENDA" -e API_URL="$URL_API" \
    -e ADMIN_USUARIO="$ADMIN_USUARIO" -e ADMIN_EMAIL="$ADMIN_EMAIL" -e ADMIN_NOMBRE="$ADMIN_NOMBRE" \
    -e ADMIN_PASSWORD="$ADMIN_PASSWORD" -e CREAR_ADMIN_BASE="${CREAR_ADMIN_BASE:-1}" \
    -e SALIDA=/salida/authentik-secretos.env \
    python:3.12-alpine python /w/configurar_authentik.py >>"$LOG" 2>&1
}

cuentas_de_servicio() {
  docker cp "$AQUI/authentik/cuentas_servicio.py" glamour-authentik-server:/tmp/cs.py
  docker exec glamour-authentik-server ak shell -c "exec(open('/tmp/cs.py').read())" >>"$LOG" 2>&1 || fallar "cuentas_servicio.py falló"
  poner_var "$SECRETOS" AUTHENTIK_TOKEN_CONSULTA "$(docker exec glamour-authentik-server cat /tmp/glamour-token-consulta.key)"
  poner_var "$SECRETOS" AUTHENTIK_TOKEN_POS "$(docker exec glamour-authentik-server cat /tmp/glamour-token-pos.key)"
  docker exec -u 0 glamour-authentik-server rm -f /tmp/cs.py /tmp/glamour-token-consulta.key /tmp/glamour-token-pos.key \
    || fallar "no se pudieron borrar los temporales sensibles de Authentik"
  escribir_go_env
  ok "cuentas de servicio: glamour-consulta-identidades y glamour-pos-provisioner"
}

paso_10() {
  cargar_datos; cargar_secretos
  "${COMPOSE[@]}" up -d caddy >>"$LOG" 2>&1 || fallar "no arrancó Caddy"
  local host="auth.$DOMINIO_BASE" i
  info "Esperando HTTPS de Caddy (máximo 5 minutos; validación local, sin depender del retorno a la IP pública)…"
  for ((i = 1; i <= 60; i++)); do
    if curl --resolve "$host:443:127.0.0.1" --connect-timeout 1 --max-time 2 \
      -fsS -o /dev/null "https://$host/-/health/live/"; then
      ok "HTTPS válido en $URL_AUTH"
      return 0
    fi
    if (( i % 6 == 0 )); then
      info "Caddy sigue esperando el certificado o Authentik; $(($i * 5)) s transcurridos…"
    fi
    sleep 3
  done
  docker logs --tail 40 glamour-caddy 2>&1 | tee -a "$LOG" >&2
  fallar "HTTPS de Caddy no estuvo listo en 5 minutos. Verifica entrada TCP 80/443 en la Security List/NSG de Oracle Cloud y revisa $LOG"
}

paso_11() {
  cargar_datos; cargar_secretos
  mkdir -p "$GENERADO/gateway/keys"
  python3 "$AQUI/generar_kong.py" "$OPS/gateway/kong.yml" "$GENERADO/gateway/kong.yml" "$DOMINIO_BASE" >>"$LOG" 2>&1 || fallar "generar_kong.py falló"
  cp "$OPS/gateway/render.sh" "$OPS/gateway/sync-jwks.sh" "$OPS/gateway/inject_key.py" "$GENERADO/gateway/"
  chmod +x "$GENERADO/gateway/render.sh" "$GENERADO/gateway/sync-jwks.sh"
  # Claves reales del IdP antes de arrancar Kong (el bloque viene vacío).
  AUTHENTIK_URL="$URL_AUTH" "$GENERADO/gateway/sync-jwks.sh" --prune >>"$LOG" 2>&1 || fallar "sync-jwks.sh no pudo leer las claves de $URL_AUTH"
  ok "kong.yml de producción con las claves de Authentik"

  # nginx de admin y POS: el del repo, reenviando el https que ve Caddy.
  sed 's/X-Forwarded-Proto \$scheme/X-Forwarded-Proto $http_x_forwarded_proto/' "$RAIZ/admin-panel/nginx.conf" > "$GENERADO/admin-nginx.conf"
  sed 's/X-Forwarded-Proto \$scheme/X-Forwarded-Proto $http_x_forwarded_proto/' "$RAIZ/pos-frontend/nginx.conf" > "$GENERADO/pos-nginx.conf"

  escribir_go_env
  info "compilando imágenes una por una (20 a 30 min con 1 CPU; progreso en $LOG)…"
  local servicio
  for servicio in glamour-api admin-panel pos-frontend storefront; do
    COMPOSE_PARALLEL_LIMIT=1 "${COMPOSE[@]}" build "$servicio" >>"$LOG" 2>&1 || fallar "falló la compilación de $servicio (¿memoria? mira el final de $LOG)"
    ok "imagen $servicio"
  done
  docker builder prune -af >>"$LOG" 2>&1 || true
  "${COMPOSE[@]}" up -d >>"$LOG" 2>&1 || fallar "no arrancó el stack"
  # Kong guarda la IP de los backends: si se recrearon, seguiría yendo a la vieja (502).
  "${COMPOSE[@]}" restart kong >>"$LOG" 2>&1 || fallar "no se pudo reiniciar Kong"
  local c
  for c in glamour-meili glamour-kong glamour-api glamour-pos glamour-storefront; do
    esperar "$c sano" 60 sano "$c"
  done
  esperar "admin sirviendo" 24 salud_contenedor glamour-admin
  esperar "POS sirviendo" 24 salud_contenedor glamour-pos-frontend
}

paso_12() {
  cargar_datos; cargar_secretos
  # Admin base: externalId = username porque los providers usan
  # sub_mode=user_username (el `sub` del token es el username).
  if ! conservar_admin_base; then
    ok "admin base omitido en MongoDB: ya hay otros administradores"
  else
  mongo_admin --eval "
    const g = db.getSiblingDB('glamour');
    const ahora = new Date();
    g.users.updateOne(
      { externalId: '${ADMIN_USUARIO}' },
      { \$set: { name: '${ADMIN_NOMBRE//\'/}', email: '${ADMIN_EMAIL}', role: 'admin', active: true, updatedAt: ahora },
        \$setOnInsert: { phone: '', addresses: [], avatar: '', wishlist: [], loyaltyPoints: 0, createdAt: ahora } },
      { upsert: true });
  " >>"$LOG" 2>&1 || fallar "no se creó el admin en MongoDB"
  ok "admin base en MongoDB (externalId=$ADMIN_USUARIO, role=admin)"
  fi

  # Identidad técnica del backend POS: su token client_credentials trae un
  # `sub` que la API busca en users. No es una persona y no inicia sesión.
  local token sub
  token=$(curl -fsS -X POST "$URL_AUTH/application/o/token/" \
    -u "pos-backend-svc:${S2S_CLIENT_SECRET}" \
    -d grant_type=client_credentials -d scope=glamour-pos | jq -r .access_token) || fallar "no se obtuvo el token S2S"
  sub=$(python3 -c 'import sys,json,base64;p=sys.argv[1].split(".")[1];print(json.loads(base64.urlsafe_b64decode(p+"="*(-len(p)%4)))["sub"])' "$token" 2>/dev/null)
  [[ -n "$sub" && "$sub" != null ]] || fallar "no se pudo leer el sub del token S2S"
  mongo_admin --eval "
    const g = db.getSiblingDB('glamour');
    const ahora = new Date();
    g.users.updateOne(
      { email: 'svc-pos-backend@glamour.internal' },
      { \$set: { name: 'POS Backend Service', role: 'admin', active: true, externalId: '${sub}', updatedAt: ahora },
        \$setOnInsert: { email: 'svc-pos-backend@glamour.internal', phone: '', addresses: [], avatar: '', wishlist: [], loyaltyPoints: 0, createdAt: ahora } },
      { upsert: true });
  " >>"$LOG" 2>&1 || fallar "no se creó la identidad técnica del POS"
  ok "identidad técnica del POS (sub=$sub)"

  # Índice de búsqueda vacío con su configuración.
  "${COMPOSE[@]}" exec -T glamour-api /app/reindex >>"$LOG" 2>&1 && ok "Meilisearch reindexado" || aviso "reindex falló (sin productos no es crítico); repítelo tras cargar el catálogo"
}

paso_13() {
  cargar_datos; cargar_secretos
  cat > /etc/systemd/system/glamour-sync-jwks.service <<EOF
[Unit]
Description=GLAMOUR — sincroniza las claves de Authentik en Kong
After=docker.service
Wants=docker.service

[Service]
Type=oneshot
Environment=AUTHENTIK_URL=${URL_AUTH}
WorkingDirectory=${GENERADO}/gateway
# Por bash y no directo: con SELinux, systemd (init_t) no puede ejecutar un
# script que vive bajo /root (admin_home_t) y el timer fallaba con 203/EXEC.
ExecStart=/bin/bash ${GENERADO}/gateway/sync-jwks.sh --reload
EOF
  cp "$OPS/gateway/glamour-sync-jwks.timer" /etc/systemd/system/
  install -m 750 "$AQUI/respaldar.sh" /usr/local/sbin/glamour-respaldar
  cat > /etc/cron.d/glamour-respaldo <<EOF
# Respaldo diario de GLAMOUR (MongoDB, Authentik y uploads), 7 días de retención.
0 3 * * * root GLAMOUR_PRODUCCION=${AQUI} /usr/local/sbin/glamour-respaldar >> /var/log/glamour-respaldo.log 2>&1
EOF
  systemctl daemon-reload
  systemctl enable --now glamour-sync-jwks.timer >/dev/null 2>&1 || fallar "timer de JWKS"
  ok "timer de claves JWKS cada 15 min · respaldo diario 03:00 en /var/backups/glamour"
  GLAMOUR_PRODUCCION="$AQUI" /usr/local/sbin/glamour-respaldar >>"$LOG" 2>&1 && ok "primer respaldo hecho" || aviso "el primer respaldo falló: revisa /usr/local/sbin/glamour-respaldar"
}

paso_14() {
  cargar_datos; cargar_secretos
  local errores=0 url codigo
  for url in "$URL_TIENDA" "$URL_ADMIN" "$URL_POS" "$URL_AUTH/-/health/live/" "$URL_API/api/v1/health" "$URL_API/pos/health"; do
    codigo=$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$url")
    if [[ "$codigo" =~ ^(200|204)$ ]]; then ok "$url → $codigo"; else aviso "$url → $codigo"; errores=$((errores + 1)); fi
  done
  local personas tecnicos otras
  personas=$(mongo_admin --eval 'db.getSiblingDB("glamour").users.countDocuments({email: {$ne: "svc-pos-backend@glamour.internal"}})')
  tecnicos=$(mongo_admin --eval 'db.getSiblingDB("glamour").users.countDocuments({email: "svc-pos-backend@glamour.internal"})')
  otras=$(mongo_admin --eval 'const g=db.getSiblingDB("glamour"); ["products","pos_sales","orders","pos_cashiers","branches"].map(c=>c+"="+g.getCollection(c).countDocuments()).join(" ")')
  info "usuarios: ${personas} persona(s) + ${tecnicos} identidad técnica · ${otras}"
  [[ "$personas" == 1 ]] || { aviso "se esperaba exactamente 1 persona (el admin base)"; errores=$((errores + 1)); }
  # Nada más que 22/80/443 hacia fuera.
  local expuestos
  expuestos=$(ss -Htlnp | awk '{print $4}' | grep -vE '^(127\.|\[::1\]|172\.|\[::ffff:127)' | grep -oE '[0-9]+$' | sort -un | tr '\n' ' ')
  info "puertos TCP escuchando fuera del loopback: ${expuestos}"
  info "memoria:"; docker stats --no-stream --format '    {{.Name}}\t{{.MemUsage}}' | sort | tee -a "$LOG"
  free -m | awk 'NR==2 {printf "    RAM usada %d MB de %d MB · disponible %d MB\n", $3, $2, $7}' | tee -a "$LOG"
  if (( errores > 0 )); then
    aviso "verificación con ${errores} aviso(s): revisa arriba antes de entregar"
    return 1
  fi
  printf '\n%s✓ GLAMOUR en producción.%s Credenciales: %s\n' "$C_OK" "$N" "$CREDENCIALES"
  printf '  Siguiente: entrar a %s con %s, crear la sucursal y el acceso a caja del admin (DESPLIEGUE_PRODUCCION.md §6).\n' "$URL_ADMIN" "$ADMIN_EMAIL"
}

# ── Principal ──────────────────────────────────────────────────────────────
desde=1; hasta=${#PASOS[@]}
while [[ $# -gt 0 ]]; do
  case "$1" in
    --desde) desde="$2"; shift 2 ;;
    --solo)  desde="$2"; hasta="$2"; shift 2 ;;
    --lista) for i in "${!PASOS[@]}"; do printf '%2d. %s\n' $((i + 1)) "${PASOS[$i]}"; done; exit 0 ;;
    -h|--help) sed -n '2,21p' "$0"; exit 0 ;;
    *) echo "opción desconocida: $1" >&2; exit 2 ;;
  esac
done
[[ "$desde" =~ ^[0-9]+$ && "$hasta" =~ ^[0-9]+$ ]] || { echo "--desde/--solo necesitan un número" >&2; exit 2; }
(( desde >= 1 && hasta <= ${#PASOS[@]} && desde <= hasta )) || { echo "paso fuera de rango (1-${#PASOS[@]})" >&2; exit 2; }

[[ "$(id -u)" -eq 0 ]] || { echo "ejecuta con sudo" >&2; exit 1; }
touch "$LOG"; chmod 600 "$LOG"
requerir_cmd awk
for ((PASO_ACTUAL = desde; PASO_ACTUAL <= hasta; PASO_ACTUAL++)); do
  paso_titulo "$PASO_ACTUAL" "${PASOS[$((PASO_ACTUAL - 1))]}"
  "paso_${PASO_ACTUAL}" || fallar "el paso ${PASO_ACTUAL} terminó con error"
done
