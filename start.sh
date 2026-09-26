#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  GLAMOUR — Script de inicio orquestado v4 (Docker Compose + Mongo nativo)
#
#  La BASE DE DATOS (MongoDB) NO se conteneriza: corre como servicio nativo de
#  Linux gestionado por systemd (`mongod.service`). start.sh la prepara
#  (config + replica set rs0 + health) y luego levanta el resto del stack con
#  docker compose:
#    Nativo (systemd): mongo
#    Docker:           redis, meilisearch, asynqmon, mailpit, wompi-mock, mercadopago-mock,
#                      gateway (Kong, compose aparte),
#                      glamour-api, glamour-pos, storefront, admin-panel,
#                      pos-frontend
#  Los contenedores acceden a Mongo vía host.docker.internal:27017.
#
#  Uso:
#    ./start.sh                       Inicia todos los servicios (build prod)
#    ./start.sh dev                   Modo desarrollo (hot reload)
#    ./start.sh stop                  Detiene el stack Docker (Mongo sigue activo)
#    ./start.sh restart               Reinicia todo
#    ./start.sh status                Muestra estado de cada servicio + health
#    ./start.sh logs                  tail -f de TODOS los servicios Docker
#    ./start.sh logs <servicio>       tail -f de un servicio (incl. mongo)
#    ./start.sh health                Health check rápido
#    ./start.sh creds                 Credenciales de prueba por rol
#    ./start.sh build                 Reconstruye imágenes (sin cache con --no-cache)
#    ./start.sh db                    Prepara/verifica solo MongoDB nativo
#
#  El GATEWAY (Kong, :8000) es la entrada de los tres frontends desde la
#  migración del 2026-09-09: los paneles lo tienen como target del proxy de
#  vite y la tienda en su .env.local. Por eso el arranque espera a que responda
#  y aborta si no lo hace; 6010/6001 siguen abiertos, pero ya solo sirven para
#  depurar. Para arrancar sin él (trabajo de backend a secas):
#  GATEWAY_OPTIONAL=1 ./start.sh — los frontends quedarán sin API.
#
#  Requisitos: bash ≥4, docker, docker compose v2, curl, python3,
#              mongod + mongosh (paquete mongodb-org), systemd, sudo
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail

# ── Configuración ──────────────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOG_DIR="${PROJECT_DIR}/logs/startup"
ORCHESTRATOR_LOG="${LOG_DIR}/orchestrator.log"
ORCH_RETENTION=5

cd "$PROJECT_DIR"

# ── MongoDB nativo (NO contenerizado) ───────────────────────────────────────
# Mongo corre como servicio de Linux (systemd). start.sh garantiza config +
# replica set + arranque antes de levantar el stack Docker.
MONGO_SERVICE="mongod"                 # unit de systemd
MONGO_PORT=27017
MONGO_RS="rs0"                         # replica set de un solo nodo (transacciones)
MONGO_CONF="/etc/mongod.conf"
MONGO_LOG="/var/log/mongodb/mongod.log"

# Mapa servicio compose → nombre contenedor (para logs y status).
# Mongo NO está aquí: es nativo y se gestiona aparte.
declare -A COMPOSE_SVC=(
  [redis]=glamour-redis
  [meilisearch]=glamour-meili
  [observability]=glamour-opensearch
  [gateway]=glamour-kong
  [asynqmon]=glamour-asynqmon
  [mailpit]=glamour-mailpit
  [mercadopago-mock]=glamour-mercadopago-mock
  [api]=glamour-api
  [pos]=glamour-pos
  [storefront]=glamour-storefront
  [admin]=glamour-admin
  [pos-frontend]=glamour-pos-frontend
)

# Mapa nombre amigable → servicio compose (para `logs <nombre>`)
declare -A LOG_ALIASES=(
  [backend]=api
  [pos-backend]=pos
  [admin-panel]=admin
  [kong]=gateway
  [mail]=mailpit
  [correo]=mailpit
  [smtp]=mailpit
  [mercadopago]=mercadopago-mock
  [orchestrator]=orch
  [orch]=orch
  [mongo]=mongo
  [mongodb]=mongo
  [db]=mongo
)

# Puertos para health checks HTTP
declare -A PORTS=(
  [mongo]=27017
  [redis]=6379
  [meilisearch]=7700
  [observability]=5601
  [gateway]=8000
  [mailpit]=8025
  [mercadopago-mock]=3102
  [api]=6010
  [pos]=6001
  [storefront]=3000
  [admin]=3001
  [pos-frontend]=3002
)

# Colores
C_RED='\033[38;5;196m'; C_GREEN='\033[38;5;46m'; C_YELLOW='\033[38;5;226m'
C_CYAN='\033[38;5;51m'; C_MAGENTA='\033[38;5;201m'; C_PINK='\033[38;5;198m'
C_WHITE='\033[38;5;231m'; C_GRAY='\033[38;5;240m'
B='\033[1m'; D='\033[2m'; N='\033[0m'

# ── Helpers ────────────────────────────────────────────────────────────────
time_stamp() { date '+%H:%M:%S'; }
iso_now() { date -u '+%Y-%m-%dT%H:%M:%S.%3NZ'; }

orch_log() {
  local level=$1 component=$2
  shift 2
  local message="$*"
  local ts
  ts=$(iso_now)
  local safe
  safe=$(printf '%s' "$message" | python3 -c 'import sys,json; print(json.dumps(sys.stdin.read())[1:-1])' 2>/dev/null || printf '%s' "$message" | sed 's/"/\\"/g; s/\\/\\\\/g')
  printf '{"_timestamp":"%s","level":"%s","service":"orchestrator","component":"%s","message":"%s"}\n' \
    "$ts" "$level" "$component" "$safe" >> "$ORCHESTRATOR_LOG"
}

info()  { echo -e "${C_GRAY}[${C_CYAN}INFO${C_GRAY}]${N} $*"; orch_log info lifecycle "$*"; }
ok()    { echo -e "${C_GRAY}[${C_GREEN} OK ${C_GRAY}]${N} $*"; orch_log ok lifecycle "$*"; }
warn()  { echo -e "${C_GRAY}[${C_YELLOW}WARN${C_GRAY}]${N} $*"; orch_log warn lifecycle "$*"; }
fail()  { echo -e "${C_GRAY}[${C_RED}FAIL${C_GRAY}]${N} $*"; orch_log error lifecycle "$*"; }
step()  { echo -e "\n${C_PINK}>> ${B}$*${N}"; orch_log info lifecycle "step: $*"; }

require_cmd() {
  if ! command -v "$1" &>/dev/null; then
    fail "Comando requerido no encontrado: ${B}$1${N}"
    exit 1
  fi
}

wait_http() {
  local url=$1 timeout=$2 label=$3 elapsed=0 code
  while true; do
    code=$(curl -sf -o /dev/null -w '%{http_code}' --connect-timeout 3 "$url" 2>/dev/null || echo "000")
    if [[ "$code" =~ ^(200|204|301|302|307|308)$ ]]; then
      return 0
    fi
    if (( elapsed >= timeout )); then
      fail "${label} no respondió (${url} → HTTP ${code}) después de ${timeout}s"
      return 1
    fi
    sleep 1; elapsed=$((elapsed + 1))
  done
}

port_open() {
  local port=$1
  if command -v ss &>/dev/null; then
    ss -tln 2>/dev/null | grep -q ":${port} " && return 0
  fi
  if command -v docker &>/dev/null; then
    docker ps --format '{{.Ports}}' 2>/dev/null | grep -q ":${port}->" && return 0
  fi
  return 1
}

prepare_dirs() { mkdir -p "$LOG_DIR"; }

rotate_orchestrator_log() {
  [[ ! -f "$ORCHESTRATOR_LOG" ]] && return 0
  local size=0 rotated
  size=$(stat -c '%s' "$ORCHESTRATOR_LOG" 2>/dev/null || echo 0)
  if (( size < 1024 )); then
    return 0
  fi
  rotated="${LOG_DIR}/orchestrator-$(date '+%Y%m%d-%H%M%S').log"
  mv "$ORCHESTRATOR_LOG" "$rotated"
  local -a old
  mapfile -t old < <(ls -1t "${LOG_DIR}"/orchestrator-*.log 2>/dev/null | tail -n +$((ORCH_RETENTION + 1)))
  for f in "${old[@]}"; do rm -f "$f"; done
  orch_log info rotate "rotated previous log to $(basename "$rotated") (${size}B)"
}

# ── Compose helpers ────────────────────────────────────────────────────────

dc() {
  local compose_args=(--project-directory "$PROJECT_DIR" -f "${SCRIPT_DIR}/docker-compose.yml")
  if [[ "${DEV_MODE:-0}" == 1 ]]; then
    compose_args+=(-f "${SCRIPT_DIR}/docker-compose.dev.yml")
  fi
  docker compose "${compose_args[@]}" "$@"
}

# El stack de observabilidad (Vector + OpenSearch + Prometheus + Data Prepper)
# vive en su propio compose porque tiene un ciclo de vida distinto: se puede
# reiniciar sin tocar la tienda, y arranca mucho más lento (JVM).
dco() {
  docker compose -f "${SCRIPT_DIR}/observability/docker-compose.yml" "$@"
}

# Kong vive en su propio compose, pero YA NO es opcional: desde la migración
# de los frontends (2026-09-09) los tres hablan con la API por :8000 —proxy de
# vite en los dos paneles, .env.local en la tienda—, así que sin gateway las
# tres UIs se quedan sin API. Los puertos directos (6010/6001) siguen abiertos,
# pero solo para depurar a mano.
dcg() {
  docker compose -f "${SCRIPT_DIR}/gateway/docker-compose.yml" "$@"
}

# Logs del gateway: no está en el compose principal, y su servicio ahí se llama
# `kong` (el contenedor es glamour-kong). Sin esto, `logs gateway` intentaba
# `docker compose logs gateway` contra el compose de la tienda y fallaba.
gateway_logs() {
  dcg logs -f --tail=50 kong
}

# Verifica si un contenedor está running + healthy
container_healthy() {
  local name=$1
  local status
  status=$(docker inspect --format '{{.State.Status}}/{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$name" 2>/dev/null || echo "missing")
  if [[ "$status" == "running/healthy" || "$status" == "running/none" ]]; then
    return 0
  fi
  return 1
}

container_running() {
  [[ "$(docker inspect --format '{{.State.Status}}' "$1" 2>/dev/null || echo "missing")" == "running" ]]
}

# ── MongoDB nativo (systemd) ─────────────────────────────────────────────────
# Ejecuta un comando con privilegios: directo si ya somos root, vía sudo si no.
sudo_run() {
  if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
    "$@"
  else
    sudo "$@"
  fi
}

# mongosh local (al puerto del host). Silencioso, devuelve el exit code del eval.
mongo_eval() {
  mongosh --quiet --port "$MONGO_PORT" --eval "$1" "${@:2}"
}

mongo_service_active() { systemctl is-active --quiet "$MONGO_SERVICE"; }

# ¿El daemon acepta conexiones en el puerto?
mongo_ping() {
  mongo_eval 'db.adminCommand("ping").ok' &>/dev/null
}

# Espera a que Mongo acepte conexiones.
wait_mongo() {
  local timeout=${1:-30} elapsed=0
  while ! mongo_ping; do
    if (( elapsed >= timeout )); then
      fail "MongoDB no respondió en ${timeout}s (puerto ${MONGO_PORT})"
      return 1
    fi
    sleep 1; elapsed=$((elapsed + 1))
  done
  return 0
}

# Asegura que /etc/mongod.conf tenga replSet rs0 y bind accesible desde Docker.
# Idempotente: solo escribe (y pide restart) si falta algo. Hace backup .bak.
# Devuelve 0 = sin cambios, 1 = config modificada (requiere restart).
ensure_mongo_config() {
  if [[ ! -f "$MONGO_CONF" ]]; then
    warn "No existe ${MONGO_CONF}; se omite ajuste de config (usa defaults del daemon)"
    return 0
  fi

  local need_replset=1 need_bind=1
  grep -qE "^\s*replSetName:\s*${MONGO_RS}\b" "$MONGO_CONF" && need_replset=0
  # bind correcto si escucha en todas las interfaces (0.0.0.0 o bindIpAll)
  grep -qE '^\s*bindIp:\s*0\.0\.0\.0' "$MONGO_CONF" && need_bind=0
  grep -qE '^\s*bindIpAll:\s*true'    "$MONGO_CONF" && need_bind=0

  if (( need_replset == 0 && need_bind == 0 )); then
    return 0
  fi

  step "Ajustando ${MONGO_CONF} (replica set + bind para Docker)"
  local tmp backup
  tmp=$(mktemp)
  cp "$MONGO_CONF" "$tmp"

  if (( need_bind )); then
    # Mongo debe escuchar en la interfaz del bridge de Docker para que los
    # contenedores lleguen vía host.docker.internal. 0.0.0.0 = solo dev local
    # (misma exposición que tenía el contenedor con el puerto publicado).
    sed -i -E 's/^(\s*bindIp:\s*).*/\10.0.0.0/' "$tmp"
    info "bindIp → 0.0.0.0 (accesible desde contenedores)"
  fi

  if (( need_replset )); then
    # Bloque replication de nivel superior. El '#replication:' del template
    # está comentado, así que añadimos uno real al final (YAML válido).
    printf '\n# Añadido por start.sh: replica set de un nodo para transacciones\nreplication:\n  replSetName: %s\n' "$MONGO_RS" >> "$tmp"
    info "replication.replSetName → ${MONGO_RS}"
  fi

  backup="${MONGO_CONF}.bak.$(date '+%Y%m%d-%H%M%S')"
  sudo_run cp "$MONGO_CONF" "$backup"
  sudo_run cp "$tmp" "$MONGO_CONF"
  rm -f "$tmp"
  ok "Config actualizada (backup: ${backup})"
  return 1
}

# Inicia/habilita mongod; reinicia si la config cambió.
ensure_mongo_running() {
  local config_changed=$1
  if mongo_service_active; then
    if (( config_changed )); then
      info "Reiniciando ${MONGO_SERVICE} (config modificada)..."
      sudo_run systemctl restart "$MONGO_SERVICE"
    else
      ok "${MONGO_SERVICE} ya está activo"
    fi
  else
    info "Arrancando ${MONGO_SERVICE}..."
    sudo_run systemctl start "$MONGO_SERVICE"
  fi
  # Que sobreviva a reinicios del equipo.
  systemctl is-enabled --quiet "$MONGO_SERVICE" 2>/dev/null || sudo_run systemctl enable "$MONGO_SERVICE" &>/dev/null || true

  if ! wait_mongo 30; then
    fail "MongoDB no quedó disponible. Revisa: sudo journalctl -u ${MONGO_SERVICE} -n 50"
    return 1
  fi
  ok "MongoDB escuchando en localhost:${MONGO_PORT}"
}

# Inicializa el replica set rs0 si aún no está configurado.
ensure_mongo_replset() {
  # rs.status().ok == 1 → ya inicializado y con miembro.
  if mongo_eval 'quit(rs.status().ok === 1 ? 0 : 1)' &>/dev/null; then
    ok "Replica set ${MONGO_RS} ya inicializado"
    return 0
  fi
  info "Inicializando replica set ${MONGO_RS} (nodo único)..."
  if ! mongo_eval "rs.initiate({_id:'${MONGO_RS}',members:[{_id:0,host:'127.0.0.1:${MONGO_PORT}'}]})" &>/dev/null; then
    warn "rs.initiate falló (¿replicación no habilitada en ${MONGO_CONF}?)"
    warn "La app funcionará en modo standalone (sin transacciones atómicas)"
    return 0
  fi
  # Esperar a que el nodo sea PRIMARY.
  local i
  for i in $(seq 1 30); do
    if mongo_eval 'quit(db.hello().isWritablePrimary ? 0 : 1)' &>/dev/null; then
      ok "Replica set ${MONGO_RS} listo (nodo PRIMARY)"
      return 0
    fi
    sleep 1
  done
  warn "El replica set se inició pero no alcanzó estado PRIMARY a tiempo"
}

# Orquesta toda la preparación de Mongo nativo.
ensure_mongo() {
  step "Preparando MongoDB (servicio nativo de Linux, NO contenerizado)"
  require_cmd mongosh
  require_cmd systemctl

  if ! command -v mongod &>/dev/null && ! systemctl list-unit-files "${MONGO_SERVICE}.service" &>/dev/null; then
    fail "MongoDB no está instalado como servicio nativo"
    fail "  → instala el paquete mongodb-org y habilita ${MONGO_SERVICE}.service"
    fail "  → docs: https://www.mongodb.com/docs/manual/installation/"
    return 1
  fi

  local config_changed=0
  ensure_mongo_config || config_changed=1
  ensure_mongo_running "$config_changed" || return 1
  ensure_mongo_replset
  orch_log ok lifecycle "native mongo ready on :${MONGO_PORT} (rs=${MONGO_RS})"
}

# ── Banner ─────────────────────────────────────────────────────────────────
show_banner() {
  echo -e "${C_PINK}${B}"
  cat << 'EOF'
 ██████╗ ██╗      █████╗ ███╗   ███╗ ██████╗ ██╗   ██╗██████╗
██╔════╝ ██║     ██╔══██╗████╗ ████║██╔═══██╗██║   ██║██╔══██╗
██║  ███╗██║     ███████║██╔████╔██║██║   ██║██║   ██║██████╔╝
██║   ██║██║     ██╔══██║██║╚██╔╝██║██║   ██║██║   ██║██╔══██╗
╚██████╔╝███████╗██║  ██║██║ ╚═╝ ██║╚██████╔╝╚██████╔╝██║  ██║
 ╚═════╝ ╚══════╝╚═╝  ╚═╝╚═╝     ╚═╝ ╚═════╝  ╚═════╝ ╚═╝  ╚═╝
EOF
  echo -e "${N}"
  echo -e "  ${C_CYAN}sys.init // GLAMOUR CORE SYSTEM v4 (Docker + Mongo nativo)${N}"
  if [[ "${DEV_MODE:-0}" == 1 ]]; then
    echo -e "  ${C_YELLOW}MODE: DEVELOPMENT (hot reload)${N}"
  else
    echo -e "  ${C_GREEN}MODE: PRODUCTION (build)${N}"
  fi
  echo -e "  ${C_GRAY}path: ${PROJECT_DIR}${N}"
  echo -e "  ${C_GRAY}time: $(date '+%Y-%m-%d %H:%M:%S')${N}\n"
}

# ══════════════════════════════════════════════════════════════════════════
#  INICIO
# ══════════════════════════════════════════════════════════════════════════

start_all() {
  show_banner
  prepare_dirs
  rotate_orchestrator_log

  step "Verificando dependencias"
  require_cmd docker
  require_cmd curl
  require_cmd python3

  if ! docker compose version &>/dev/null; then
    fail "docker compose v2 no disponible"
    fail "  → instala: sudo dnf install docker-compose-plugin"
    exit 1
  fi
  ok "Docker + Compose v2 detectados"

  step "Verificando .env"
  if [[ ! -f "${PROJECT_DIR}/glamour-go/.env" ]]; then
    fail "glamour-go/.env no encontrado"
    info "Copiando desde .env.example..."
    cp "${PROJECT_DIR}/glamour-go/.env.example" "${PROJECT_DIR}/glamour-go/.env" 2>/dev/null || true
    warn "Se creó .env por defecto — verifica credenciales"
  else
    ok ".env detectado"
  fi

  # Mongo es nativo (systemd): debe estar listo ANTES de levantar el stack,
  # porque los backends ya no esperan al contenedor (depends_on lo quitamos).
  if ! ensure_mongo; then
    fail "No se pudo preparar MongoDB nativo — abortando"
    return 1
  fi

  step "Construyendo imágenes $([[ "${DEV_MODE:-0}" == 1 ]] && echo '(dev)'  || echo '(prod)')"
  if dc build --quiet 2>&1 | tail -5; then
    ok "Imágenes construidas"
  else
    fail "Error construyendo imágenes"
    fail "  → revisa el output de: dc build"
    return 1
  fi

  step "Levantando stack de observabilidad"
  info "docker compose -f observability/docker-compose.yml up -d..."
  if dco up -d 2>&1; then
    ok "Observabilidad levantada"
  else
    # No es fatal: la tienda funciona sin observabilidad (el sink OTel y el
    # tracer quedan en noop si no hay backend al que exportar).
    warn "observabilidad no levantó — el stack sigue sin telemetría"
  fi

  step "Levantando stack completo"
  info "docker compose up -d..."
  if ! dc up -d 2>&1; then
    fail "docker compose up falló"
    return 1
  fi

  # Va DESPUÉS de `dc up -d` a propósito: el compose de Kong declara
  # `glamour_default` como red externa y quien la crea es el stack principal.
  # Adelantarlo rompe el primer arranque en una máquina limpia (y precrear la
  # red a mano hace que compose luego se queje de las labels).
  step "Levantando gateway (Kong)"
  info "docker compose -f gateway/docker-compose.yml up -d..."
  if dcg up -d 2>&1 && wait_http "http://localhost:8100/status" 40 "gateway"; then
    ok "Gateway levantado → http://localhost:${PORTS[gateway]}"
  elif [[ "${GATEWAY_OPTIONAL:-0}" == 1 ]]; then
    warn "gateway no levantó — GATEWAY_OPTIONAL=1: sigo, pero los frontends se quedan sin API"
  else
    # Antes esto era un warn ("el stack sigue por los puertos directos"): dejó
    # de ser cierto cuando los frontends se migraron al gateway.
    fail "El gateway no levantó y los tres frontends dependen de él (:8000)"
    fail "  → logs:  docker compose -f ops/gateway/docker-compose.yml logs kong"
    fail "  → causa habitual: kong.yml inválido (el contenedor queda unhealthy)"
    fail "  → arrancar igualmente: GATEWAY_OPTIONAL=1 ./start.sh"
    return 1
  fi

  step "Esperando health checks (puede tardar 30-60s)"
  local checks=(
    "observability http://localhost:${PORTS[observability]}/api/status  90"
    "meilisearch http://localhost:${PORTS[meilisearch]}/health 30"
    # Mailpit es el buzón de dev: si no está, los correos transaccionales se
    # pierden en silencio (el mailer no revienta, solo no entrega).
    "mailpit     http://localhost:${PORTS[mailpit]}/livez     20"
    "mercadopago-mock http://localhost:${PORTS[mercadopago-mock]}/health 20"
    "api         http://localhost:${PORTS[api]}/health       30"
    "pos         http://localhost:${PORTS[pos]}/health        30"
    # Los mismos dos backends, pero por donde entran los frontends. Si el
    # directo responde y el del gateway no, el fallo está en las rutas de
    # kong.yml, no en Go.
    "gw:api      http://localhost:${PORTS[gateway]}/health      20"
    "gw:pos      http://localhost:${PORTS[gateway]}/pos/health  20"
    "storefront  http://localhost:${PORTS[storefront]}        30"
    "admin       http://localhost:${PORTS[admin]}             30"
    "pos-frontend http://localhost:${PORTS[pos-frontend]}     30"
  )
  local failed=0
  for chk in "${checks[@]}"; do
    local name url timeout
    read -r name url timeout <<< "$chk"
    info "Esperando ${name}..."
    if wait_http "$url" "$timeout" "$name" 2>/dev/null; then
      ok "${name} listo → ${url}"
    else
      warn "${name} no respondió en ${timeout}s"
      ((failed++))
    fi
  done

  # ── Resumen ──────────────────────────────────────────────────────────
  echo ""; echo -e "${C_MAGENTA}═══════════════════════════════════════════════════${N}"
  if (( failed == 0 )); then
    echo -e "  ${C_GREEN}${B}✔ Todos los servicios iniciados correctamente${N}"
  else
    echo -e "  ${C_YELLOW}${B}⚠ ${failed} servicio(s) con problemas${N}"
    info "Revisa: ./start.sh logs <servicio>"
  fi
  echo -e "${C_MAGENTA}═══════════════════════════════════════════════════${N}"

  echo -e "  ${B}URLs:${N}"
  echo -e "  ${C_CYAN}🛒 Tienda:${N}      http://localhost:${PORTS[storefront]}"
  echo -e "  ${C_CYAN}📊 Admin:${N}       http://localhost:${PORTS[admin]}"
  echo -e "  ${C_CYAN}🖥  POS:${N}         http://localhost:${PORTS[pos-frontend]}"
  echo -e "  ${C_CYAN}⚙️  API:${N}         http://localhost:${PORTS[gateway]}/api/v1 ${D}(por el gateway · directo :${PORTS[api]} para depurar)${N}"
  echo -e "  ${C_CYAN}🔍 Búsqueda:${N}    http://localhost:${PORTS[meilisearch]}"
  echo -e "  ${C_CYAN}📈 Observabilidad:${N} http://localhost:${PORTS[observability]}"
  echo -e "  ${C_CYAN}📧 Correo (mock):${N}  http://localhost:${PORTS[mailpit]} ${D}(Mailpit · SMTP :1025)${N}"
  echo -e "  ${C_CYAN}🚪 Gateway:${N}     http://localhost:${PORTS[gateway]} ${D}(Kong · entrada de los 3 frontends)${N}"
  echo -e "  ${C_CYAN}🗄  MongoDB:${N}     mongodb://localhost:${MONGO_PORT} ${D}(nativo, systemd)${N}"
  echo ""
  echo -e "  ${D}./start.sh status | logs <svc> | health | creds | stop | restart | build${N}"
  echo ""

  orch_log ok lifecycle "stack started, failed=${failed}"
}

# ══════════════════════════════════════════════════════════════════════════
#  STOP
# ══════════════════════════════════════════════════════════════════════════

stop_all() {
  step "Deteniendo el stack Docker"
  info "docker compose down..."
  if dc down --remove-orphans 2>&1; then
    ok "Stack Docker detenido"
  else
    fail "docker compose down falló"
  fi
  info "deteniendo gateway..."
  if dcg down --remove-orphans 2>&1; then
    ok "Gateway detenido"
  else
    warn "no se pudo detener el gateway"
  fi
  info "deteniendo observabilidad..."
  if dco down --remove-orphans 2>&1; then
    ok "Observabilidad detenida"
  else
    warn "no se pudo detener la observabilidad"
  fi
  # MongoDB es un servicio de Linux, NO se detiene con el stack. Sigue activo
  # para no perder disponibilidad de datos ni interrumpir otros consumidores.
  if mongo_service_active; then
    info "MongoDB (nativo) sigue activo — detenlo aparte con: sudo systemctl stop ${MONGO_SERVICE}"
  fi
  orch_log info lifecycle "docker stack stopped (native mongo left running)"
}

# ══════════════════════════════════════════════════════════════════════════
#  STATUS
# ══════════════════════════════════════════════════════════════════════════

show_status() {
  echo ""
  printf "  ${B}%-16s %-7s %-20s %-12s %-10s %s${N}\n" \
    "SERVICIO" "PUERTO" "CONTENEDOR" "TECNOLOGÍA" "ESTADO" "HEALTH"
  printf "  ${D}%-16s %-7s %-20s %-12s %-10s %s${N}\n" \
    "────────────────" "───────" "────────────────────" "────────────" "──────────" "──────────"

  declare -A TECH=(
    [mongo]="MongoDB 7"
    [redis]="Redis 7"
    [meilisearch]="Meilisearch"
    [observability]="Observabilidad (Vector + OpenSearch)"
    [gateway]="Kong 3.9 (gateway)"
    [asynqmon]="Asynqmon"
    [mailpit]="Mailpit (mock correo)"
    [mercadopago-mock]="Mercado Pago (mock)"
    [api]="Go (Fiber v2)"
    [pos]="Go (Fiber v2)"
    [storefront]="Next.js 15"
    [admin]="React (Vite)"
    [pos-frontend]="React (Vite)"
  )

  local svc_order=(mongo redis meilisearch observability gateway asynqmon mailpit mercadopago-mock api pos storefront admin pos-frontend)

  for svc in "${svc_order[@]}"; do
    local port="${PORTS[$svc]:-—}"
    local tech="${TECH[$svc]:-—}"

    # Mongo no es un contenedor: lo reportamos como servicio systemd nativo.
    if [[ "$svc" == "mongo" ]]; then
      local m_state m_health
      if mongo_service_active; then
        m_state="${C_GREEN}✓ running${N}"
      else
        m_state="${C_RED}✗ inactive${N}"
      fi
      if mongo_ping; then
        m_health="${C_GREEN}healthy${N}"
      else
        m_health="${C_RED}down${N}"
      fi
      printf "  %-16s %-7s %-20s %-12s ${m_state}  ${m_health}\n" \
        "$svc" "$port" "systemd:${MONGO_SERVICE}" "$tech"
      continue
    fi

    local container="${COMPOSE_SVC[$svc]}"
    local state health

    state=$(docker inspect --format '{{.State.Status}}' "$container" 2>/dev/null || echo "missing")
    health=$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}—{{end}}' "$container" 2>/dev/null || echo "—")

    local stat_str
    case "$state" in
      running)  stat_str="${C_GREEN}✓ running${N}" ;;
      created)  stat_str="${C_YELLOW}⚠ created${N}" ;;
      exited)   stat_str="${C_RED}✗ exited${N}"  ;;
      missing)  stat_str="${C_RED}✗ absent${N}"  ;;
      *)        stat_str="${C_YELLOW}? ${state}${N}" ;;
    esac

    local health_str
    case "$health" in
      healthy)   health_str="${C_GREEN}healthy${N}" ;;
      unhealthy) health_str="${C_RED}unhealthy${N}" ;;
      starting)  health_str="${C_YELLOW}starting${N}" ;;
      *)         health_str="${C_GRAY}${health}${N}" ;;
    esac

    printf "  %-16s %-7s %-20s %-12s ${stat_str}  ${health_str}\n" \
      "$svc" "$port" "$container" "$tech"
  done

  echo ""
  echo -e "  ${C_PINK}>> ${B}ENLACES DE ACCESO${N}"
  echo -e "  ${C_GRAY}Storefront:    ${C_CYAN}http://localhost:${PORTS[storefront]}${N}"
  echo -e "  ${C_GRAY}Admin Panel:   ${C_CYAN}http://localhost:${PORTS[admin]}${N}"
  echo -e "  ${C_GRAY}POS Frontend:  ${C_CYAN}http://localhost:${PORTS[pos-frontend]}${N}"
  echo -e "  ${C_GRAY}Backend API:   ${C_CYAN}http://localhost:${PORTS[gateway]}/health ${D}· directo :${PORTS[api]}/health (depuración)${N}"
  echo -e "  ${C_GRAY}Observabilidad:${C_CYAN} http://localhost:${PORTS[observability]}${N}"
  echo -e "  ${C_GRAY}Gateway (Kong):${C_CYAN} http://localhost:${PORTS[gateway]} ${D}· métricas :8100/metrics · lo usan los 3 frontends${N}"
  echo -e "  ${C_GRAY}Meilisearch:   ${C_CYAN}http://localhost:${PORTS[meilisearch]}/health${N}"
  echo -e "  ${C_GRAY}Asynqmon:      ${C_CYAN}http://localhost:8081${N}"
  echo -e "  ${C_GRAY}Mailpit:       ${C_CYAN}http://localhost:${PORTS[mailpit]} ${D}· SMTP localhost:1025 (todo el correo de dev cae aquí)${N}"
  echo -e "  ${C_GRAY}Mercado Pago:  ${C_CYAN}http://localhost:${PORTS[mercadopago-mock]}/checkout ${D}· mock de Checkout Pro${N}"
  echo -e "  ${C_GRAY}MongoDB:       ${C_CYAN}mongodb://localhost:${MONGO_PORT} ${D}(nativo · systemd:${MONGO_SERVICE})${N}"

  echo ""
  echo -e "  ${D}Logs: ./start.sh logs <servicio>  (api, pos, mercadopago, storefront, admin, ...)${N}"
  echo -e "  ${D}Mode: $([[ "${DEV_MODE:-0}" == 1 ]] && echo 'development' || echo 'production')${N}"
}

# ══════════════════════════════════════════════════════════════════════════
#  HEALTH — verifica todos los endpoints HTTP
# ══════════════════════════════════════════════════════════════════════════

run_health() {
  echo ""
  printf "  ${B}%-16s %-7s %-30s %s${N}\n" "SERVICIO" "PUERTO" "URL" "ESTADO"
  printf "  ${D}%-16s %-7s %-30s %s${N}\n" "────────────────" "───────" "──────────────────────────────" "──────────"

  declare -A HEALTH_URLS=(
    [mongo]=""
    [redis]=""
    [meilisearch]="http://localhost:${PORTS[meilisearch]}/health"
    [observability]="http://localhost:${PORTS[observability]}/api/status"
    [gateway]="http://localhost:8100/status"
    # El gateway vivo no implica que enrute: estas dos filas recorren el mismo
    # camino que los frontends (catch-all /api/v1 y prefijo /pos).
    [gateway:api]="http://localhost:${PORTS[gateway]}/health"
    [gateway:pos]="http://localhost:${PORTS[gateway]}/pos/health"
    # Mailpit: /livez responde 200 en cuanto la bandeja acepta SMTP.
    [mailpit]="http://localhost:${PORTS[mailpit]}/livez"
    [mercadopago-mock]="http://localhost:${PORTS[mercadopago-mock]}/health"
    [api]="http://localhost:${PORTS[api]}/health"
    [pos]="http://localhost:${PORTS[pos]}/health"
    [storefront]="http://localhost:${PORTS[storefront]}"
    [admin]="http://localhost:${PORTS[admin]}"
    [pos-frontend]="http://localhost:${PORTS[pos-frontend]}"
  )

  for svc in mongo redis meilisearch observability gateway gateway:api gateway:pos mailpit mercadopago-mock api pos storefront admin pos-frontend; do
    local url="${HEALTH_URLS[$svc]}"
    local port="${PORTS[$svc]:-—}"
    [[ "$svc" == gateway:* ]] && port="${PORTS[gateway]}"
    local stat_str

    # Mongo: servicio nativo, se chequea con mongosh (no es contenedor).
    if [[ "$svc" == "mongo" ]]; then
      if mongo_ping; then
        stat_str="${C_GREEN}✓ ping ok${N}"
      elif mongo_service_active; then
        stat_str="${C_YELLOW}⚠ activo, sin responder${N}"
      else
        stat_str="${C_RED}✗ caído${N}"
      fi
      printf "  %-16s %-7s %-30s %b\n" "$svc" "$port" "(systemd:${MONGO_SERVICE})" "$stat_str"
      continue
    fi

    if [[ -z "$url" ]]; then
      # Sin HTTP endpoint — verificar por container state
      local container="${COMPOSE_SVC[$svc]}"
      if container_healthy "$container"; then
        stat_str="${C_GREEN}✓ healthy${N}"
      elif container_running "$container"; then
        stat_str="${C_YELLOW}⚠ running${N}"
      else
        stat_str="${C_RED}✗ caído${N}"
      fi
      printf "  %-16s %-7s %-30s %b\n" "$svc" "$port" "(container)" "$stat_str"
    else
      local code
      code=$(curl -sf -o /dev/null -w '%{http_code}' --connect-timeout 3 "$url" 2>/dev/null || echo "000")
      if [[ "$code" =~ ^(200|204|301|302)$ ]]; then
        stat_str="${C_GREEN}✓ HTTP ${code}${N}"
      else
        stat_str="${C_RED}✗ HTTP ${code}${N}"
      fi
      printf "  %-16s %-7s %-30s %b\n" "$svc" "$port" "$url" "$stat_str"
    fi
  done
  echo ""
}

# ══════════════════════════════════════════════════════════════════════════
#  LOGS
# ══════════════════════════════════════════════════════════════════════════

show_logs() {
  local target="${1:-}"

  if [[ -z "$target" ]]; then
    info "Mostrando logs de todos los servicios (Ctrl+C para salir)"
    echo ""
    dc logs -f --tail=50
    return
  fi

  # Resolvar alias → servicio compose
  local svc
  if [[ -n "${LOG_ALIASES[$target]:-}" ]]; then
    svc="${LOG_ALIASES[$target]}"
  else
    svc="$target"
  fi

  if [[ "$svc" == "orch" ]]; then
    if [[ -f "$ORCHESTRATOR_LOG" ]]; then
      info "Mostrando $ORCHESTRATOR_LOG (Ctrl+C para salir)"
      tail -f "$ORCHESTRATOR_LOG"
    else
      fail "No existe el log del orquestador: $ORCHESTRATOR_LOG"
      exit 1
    fi
    return
  fi

  # Mongo: servicio nativo. Sus logs van a systemd/journal o al archivo de log.
  if [[ "$svc" == "mongo" ]]; then
    info "Mostrando logs de MongoDB nativo (Ctrl+C para salir)"
    echo ""
    if systemctl list-unit-files "${MONGO_SERVICE}.service" &>/dev/null; then
      sudo_run journalctl -u "$MONGO_SERVICE" -f -n 50
    elif [[ -f "$MONGO_LOG" ]]; then
      sudo_run tail -f -n 50 "$MONGO_LOG"
    else
      fail "No encuentro logs de Mongo (ni journal ni ${MONGO_LOG})"
      exit 1
    fi
    return
  fi

  # El gateway está en ops/gateway/docker-compose.yml, con el servicio `kong`.
  if [[ "$svc" == "gateway" ]]; then
    info "Mostrando logs del gateway (Kong) (Ctrl+C para salir)"
    echo ""
    gateway_logs
    return
  fi

  if [[ -z "${COMPOSE_SVC[$svc]:-}" ]]; then
    fail "Servicio desconocido: $svc"
    info "Disponibles: ${!COMPOSE_SVC[*]} (aliases: ${!LOG_ALIASES[*]})"
    exit 1
  fi

  info "Mostrando logs de $svc (Ctrl+C para salir)"
  echo ""
  dc logs -f --tail=50 "$svc"
}

# ══════════════════════════════════════════════════════════════════════════
#  CREDENCIALES DE PRUEBA
# ══════════════════════════════════════════════════════════════════════════

_load_secret() {
  local key=$1 file="${PROJECT_DIR}/auth-poc/.poc-secrets.env"
  [[ -f "$file" ]] || return 0
  awk -F= -v k="$key" '
    /^[[:space:]]*#/ { next }
    $1 == k { sub(/^[^=]*=/, ""); sub(/[[:space:]]+$/, ""); print; exit }
  ' "$file"
}

show_credentials() {
  local secrets_file="${PROJECT_DIR}/auth-poc/.poc-secrets.env"
  echo -e "\n  ${C_PINK}>> ${B}CREDENCIALES DE PRUEBA POR ROL${N}"

  if [[ ! -f "$secrets_file" ]]; then
    echo -e "  ${C_YELLOW}No se encontró ${secrets_file}.${N}"
    echo -e "  ${C_GRAY}Genera usuarios con: ${C_CYAN}cd auth-poc && python3 bootstrap.py${N}"
    return 0
  fi

  local admin_user admin_email admin_pwd
  local oper_user oper_email oper_pwd
  local cajero_user cajero_pin cajero_app_pwd
  local client_user client_email client_pwd
  admin_user=$(_load_secret ADMIN_USERNAME); admin_email=$(_load_secret ADMIN_EMAIL); admin_pwd=$(_load_secret ADMIN_PASSWORD)
  oper_user=$(_load_secret OPERADOR_USERNAME); oper_email=$(_load_secret OPERADOR_EMAIL); oper_pwd=$(_load_secret OPERADOR_PASSWORD)
  cajero_user=$(_load_secret CAJERO_USERNAME); cajero_pin=$(_load_secret CAJERO_PIN); cajero_app_pwd=$(_load_secret CAJERO1_APP_PASSWORD)
  client_user=$(_load_secret CLIENTE_USERNAME); client_email=$(_load_secret CLIENTE_EMAIL); client_pwd=$(_load_secret CLIENTE_PASSWORD)

  printf "  ${B}%-9s %-14s %-26s %-44s %s${N}\n" "ROL" "USUARIO" "EMAIL" "CONTRASEÑA / PIN" "ENTRADA"
  printf "  ${D}%-9s %-14s %-26s %-44s %s${N}\n" "─────────" "──────────────" "──────────────────────────" "────────────────────────────────────────────" "──────────────────────"

  printf "  %-9s ${C_CYAN}%-14s${N} ${C_CYAN}%-26s${N} ${C_YELLOW}%-44s${N} ${C_MAGENTA}%-22s${N}\n" \
    "admin" "${admin_user:-—}" "${admin_email:-—}" "${admin_pwd:-—}" "http://localhost:${PORTS[admin]}"
  if [[ -n "$oper_user" ]]; then
    printf "  %-9s ${C_CYAN}%-14s${N} ${C_CYAN}%-26s${N} ${C_YELLOW}%-44s${N} ${C_MAGENTA}%-22s${N}\n" \
      "operator" "$oper_user" "${oper_email:-—}" "${oper_pwd:-—}" "http://localhost:${PORTS[admin]}"
  else
    # Secretos anteriores a que bootstrap.py sembrara el operador: no se
    # inventa una credencial que no existe, se dice cómo conseguirla.
    printf "  %-9s ${C_GRAY}%-14s${N} ${C_GRAY}%-26s${N} ${C_GRAY}%-44s${N} ${C_MAGENTA}%-22s${N}\n" \
      "operator" "(sin sembrar)" "re-ejecuta el bootstrap" "cd auth-poc && python3 bootstrap.py" "http://localhost:${PORTS[admin]}"
  fi
  printf "  %-9s ${C_CYAN}%-14s${N} ${C_CYAN}%-26s${N} ${C_YELLOW}PIN: %-39s${N} ${C_MAGENTA}%-22s${N}\n" \
    "cashier" "${cajero_user:-—}" "${cajero_user:-—}@glamour.test" "${cajero_pin:-—}" "http://localhost:${PORTS[pos-frontend]}"
  printf "  %-9s ${C_CYAN}%-14s${N} ${C_CYAN}%-26s${N} ${C_YELLOW}%-44s${N} ${C_MAGENTA}%-22s${N}\n" \
    "client" "${client_user:-—}" "${client_email:-—}" "${client_pwd:-—}" "http://localhost:${PORTS[storefront]}"

  echo ""
  echo -e "  ${D}Notas:${N}"
  echo -e "  ${C_GRAY}  · admin/operator/client se autentican con OIDC (Authentik).${N}"
  echo -e "  ${C_GRAY}  · operator entra al MISMO panel que admin, sin los ítems adminOnly:${N}"
  echo -e "  ${C_GRAY}    vende, anula, abre cualquier turno y ajusta inventario.${N}"
  echo -e "  ${C_GRAY}  · cashier teclea PIN en el POS; el backend traduce al App Password.${N}"
  echo -e "  ${C_GRAY}  · Authentik admin: ${C_CYAN}http://localhost:9000/if/admin/${N}"
}

# ══════════════════════════════════════════════════════════════════════════
#  BUILD
# ══════════════════════════════════════════════════════════════════════════

build_all() {
  show_banner
  local no_cache=""
  [[ "${1:-}" == "--no-cache" ]] && no_cache="--no-cache"
  step "Reconstruyendo imágenes $([[ -n "$no_cache" ]] && echo 'sin cache' || echo 'con cache')"
  if dc build $no_cache 2>&1; then
    ok "Build completado"
  else
    fail "Build falló"
    return 1
  fi
}

# ══════════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════════

main() {
  prepare_dirs

  case "${1:-start}" in
    start)
      DEV_MODE=0 start_all ;;
    dev)
      DEV_MODE=1 start_all ;;
    stop)
      show_banner; stop_all ;;
    restart)
      show_banner
      step ">>> REINICIANDO STACK <<<"
      stop_all
      sleep 2
      if [[ "${2:-}" == "dev" ]]; then
        DEV_MODE=1 start_all
      else
        DEV_MODE="${DEV_MODE:-0}" start_all
      fi ;;
    status)
      show_banner; show_status ;;
    health|check)
      show_banner; run_health ;;
    logs)
      show_logs "${2:-}" ;;
    creds|credentials|users)
      show_banner; show_credentials; echo "" ;;
    build)
      build_all "${2:-}" ;;
    db|mongo|database)
      show_banner
      if ensure_mongo; then
        ok "MongoDB nativo listo en localhost:${MONGO_PORT} (replica set ${MONGO_RS})"
      else
        exit 1
      fi ;;
    *)
      echo "Uso: $0 {start|dev|stop|restart [dev]|status|health|logs [svc]|creds|build [--no-cache]|db}"
      exit 1 ;;
  esac
}

main "$@"