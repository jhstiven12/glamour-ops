#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  GLAMOUR — Script de inicio orquestado v2
#  Levanta todos los servicios en orden de dependencia:
#    MongoDB → Redis → Meilisearch → Backend (Go) → Storefront → Admin → POS
#
#  Uso:
#    ./start.sh              Inicia todos los servicios
#    ./start.sh stop         Detiene todos los servicios
#    ./start.sh restart      Reinicia todo (fuerza kill + verify ports free)
#    ./start.sh status       Muestra estado de cada servicio + health checks
#    ./start.sh logs         Muestra los logs en tiempo real (tail -f)
#    ./start.sh creds        Muestra credenciales de prueba por rol
#    ./start.sh health       Health check rápido de todos los servicios
#
#  Requisitos: bash ≥4, curl, ss, node ≥18, npm, go
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail

# ── Configuración ──────────────────────────────────────────────────────────
# El script vive en ops/ — la raíz del proyecto es un nivel arriba
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOG_DIR="${PROJECT_DIR}/logs/startup"
PID_DIR="${PROJECT_DIR}/.pids"

# Servicios y puertos
declare -A PORTS=(
  [mongod]=27017
  [redis]=6379
  [meilisearch]=7700
  [loki]=3100
  [grafana]=3050
  [backend]=6010
  [pos-backend]=6001
  [storefront]=3000
  [admin-panel]=3001
  [pos-frontend]=3002
)

# Colores
C_RED='\033[38;5;196m'; C_GREEN='\033[38;5;46m'; C_YELLOW='\033[38;5;226m'
C_CYAN='\033[38;5;51m'; C_MAGENTA='\033[38;5;201m'; C_PINK='\033[38;5;198m'
C_WHITE='\033[38;5;231m'; C_GRAY='\033[38;5;240m'
B='\033[1m'; D='\033[2m'; N='\033[0m'

# Timeouts
MONGO_TIMEOUT=20; REDIS_TIMEOUT=15; MEILI_TIMEOUT=15
BACKEND_TIMEOUT=30; SERVICE_TIMEOUT=30

# ── Helpers ────────────────────────────────────────────────────────────────
time_stamp() { date '+%H:%M:%S'; }
info()  { echo -e "${C_GRAY}[${C_CYAN}INFO${C_GRAY}]${N} $*"; }
ok()    { echo -e "${C_GRAY}[${C_GREEN} OK ${C_GRAY}]${N} $*"; }
warn()  { echo -e "${C_GRAY}[${C_YELLOW}WARN${C_GRAY}]${N} $*"; }
fail()  { echo -e "${C_GRAY}[${C_RED}FAIL${C_GRAY}]${N} $*"; }
step()  { echo -e "\n${C_PINK}>> ${B}$*${N}"; }

require_cmd() {
  if ! command -v "$1" &>/dev/null; then
    fail "Comando requerido no encontrado: ${B}$1${N}"
    fail "Instálalo antes de continuar."
    exit 1
  fi
}

# Verifica puerto TCP abierto (sin depender de ss -H que cambia entre distros)
port_open() {
  local port=$1
  ss -tln 2>/dev/null | grep -q ":${port} " || \
  ( command -v lsof &>/dev/null && lsof -i ":${port}" -sTCP:LISTEN &>/dev/null )
}

wait_port() {
  local port=$1 timeout=$2 label=$3 elapsed=0
  while ! port_open "$port"; do
    if (( elapsed >= timeout )); then
      fail "${label} no respondió en puerto ${port} después de ${timeout}s"
      return 1
    fi
    sleep 1; elapsed=$((elapsed + 1))
    if (( elapsed % 5 == 0 )); then
      echo -e "  ${D}...esperando ${label} (${elapsed}s/${timeout}s)${N}"
    fi
  done
  return 0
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

save_pid() { echo "$2" > "${PID_DIR}/$1.pid"; }
read_pid() { [[ -f "${PID_DIR}/$1.pid" ]] && cat "${PID_DIR}/$1.pid" || echo ""; }
is_running() { local p; p=$(read_pid "$1"); [[ -n "$p" ]] && kill -0 "$p" 2>/dev/null; }

# Mata proceso + sus hijos recursivamente
kill_tree() {
  local pid=$1
  for child in $(pgrep -P "$pid" 2>/dev/null || true); do
    kill_tree "$child"
  done
  kill "$pid" 2>/dev/null || true
}

# Fuerza liberación de un puerto
force_free_port() {
  local port=$1 timeout=${2:-5} waited=0
  if port_open "$port"; then
    warn "Puerto ${port} ocupado — forzando liberación..."
    if command -v fuser &>/dev/null; then
      fuser -k -9 "${port}/tcp" &>/dev/null || true
    fi
    while port_open "$port" && (( waited < timeout )); do
      sleep 1; waited=$((waited+1))
    done
    if port_open "$port"; then
      fail "No se pudo liberar el puerto ${port}"
      return 1
    fi
    ok "Puerto ${port} liberado"
  fi
}

prepare_dirs() { mkdir -p "$LOG_DIR" "$PID_DIR"; }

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
  echo -e "  ${C_CYAN}sys.init // GLAMOUR CORE SYSTEM v2${N}"
  echo -e "  ${C_GRAY}path: ${PROJECT_DIR}${N}"
  echo -e "  ${C_GRAY}time: $(date '+%Y-%m-%d %H:%M:%S')${N}\n"
}

# ══════════════════════════════════════════════════════════════════════════
#  HEALTH CHECK — verifica cada servicio via HTTP/port
# ══════════════════════════════════════════════════════════════════════════

health_check_single() {
  local name=$1 port=$2 url=${3:-} timeout=${4:-5}
  local ok_str="${C_GREEN}✓ vivo${N}" fail_str="${C_RED}✗ caído${N}"

  if [[ -n "$url" ]]; then
    if wait_http "$url" "$timeout" "$name" 2>/dev/null; then
      echo -e "$ok_str"
    else
      echo -e "$fail_str"
    fi
  elif port_open "$port"; then
    echo -e "$ok_str"
  else
    echo -e "$fail_str"
  fi
}

run_health() {
  echo ""
  printf "  ${B}%-18s %-7s %-16s %s${N}\n" "SERVICIO" "PUERTO" "TIPO" "ESTADO"
  printf "  ${D}%-18s %-7s %-16s %s${N}\n" "──────────────────" "───────" "────────────────" "──────────"

  printf "  %-18s %-7s %-16s %s\n" "MongoDB" "${PORTS[mongod]}" "Base de Datos" "$(health_check_single "MongoDB" "${PORTS[mongod]}")"
  printf "  %-18s %-7s %-16s %s\n" "Redis" "${PORTS[redis]}" "Caché / Colas" "$(health_check_single "Redis" "${PORTS[redis]}")"
  printf "  %-18s %-7s %-16s %s\n" "Meilisearch" "${PORTS[meilisearch]}" "Búsqueda" "$(health_check_single "Meilisearch" "${PORTS[meilisearch]}" "http://localhost:${PORTS[meilisearch]}/health")"
  printf "  %-18s %-7s %-16s %s\n" "Loki" "${PORTS[loki]}" "Log store" "$(health_check_single "Loki" "${PORTS[loki]}" "http://localhost:${PORTS[loki]}/ready" 5)"
  printf "  %-18s %-7s %-16s %s\n" "Grafana" "${PORTS[grafana]}" "Observabilidad UI" "$(health_check_single "Grafana" "${PORTS[grafana]}" "http://localhost:${PORTS[grafana]}/api/health" 10)"
  printf "  %-18s %-7s %-16s %s\n" "Backend API" "${PORTS[backend]}" "Go (Fiber)" "$(health_check_single "Backend" "${PORTS[backend]}" "http://localhost:${PORTS[backend]}/health")"
  printf "  %-18s %-7s %-16s %s\n" "Storefront" "${PORTS[storefront]}" "Next.js" "$(health_check_single "Storefront" "${PORTS[storefront]}" "http://localhost:${PORTS[storefront]}" 3)"
  printf "  %-18s %-7s %-16s %s\n" "Admin Panel" "${PORTS[admin-panel]}" "React (Vite)" "$(health_check_single "Admin" "${PORTS[admin-panel]}" "http://localhost:${PORTS[admin-panel]}" 3)"
  printf "  %-18s %-7s %-16s %s\n" "POS Frontend" "${PORTS[pos-frontend]}" "React (Vite)" "$(health_check_single "POS" "${PORTS[pos-frontend]}" "http://localhost:${PORTS[pos-frontend]}" 3)"
  echo ""
}

# ══════════════════════════════════════════════════════════════════════════
#  INICIO DE SERVICIOS
# ══════════════════════════════════════════════════════════════════════════

start_observability() {
  step "0/7  Loki + Grafana (puertos ${PORTS[loki]}/${PORTS[grafana]})"
  if port_open "${PORTS[loki]}" 2>/dev/null && port_open "${PORTS[grafana]}" 2>/dev/null; then
    ok "Loki + Grafana ya están corriendo"
    return 0
  fi
  if ! command -v docker &>/dev/null; then
    warn "docker no disponible — saltando observability (los logs del backend se quedan solo en stdout)"
    warn "  → instala docker y vuelve a correr este script"
    return 0
  fi
  info "Iniciando Loki + Grafana (Docker)..."
  if ! (cd "${PROJECT_DIR}/glamour-go" && docker compose up -d loki grafana); then
    fail "No se pudo iniciar observability"
    return 1
  fi
  if wait_http "http://localhost:${PORTS[loki]}/ready" 60 "Loki"; then
    ok "Loki listo en puerto ${PORTS[loki]}"
  else
    fail "Loki no respondió"
    return 1
  fi
  if wait_http "http://localhost:${PORTS[grafana]}/api/health" 60 "Grafana"; then
    ok "Grafana listo en puerto ${PORTS[grafana]}"
  else
    fail "Grafana no respondió"
    return 1
  fi
}

start_mongodb() {
  step "1/7  MongoDB (puerto ${PORTS[mongod]})"
  if systemctl is-active --quiet mongod 2>/dev/null; then
    ok "MongoDB ya está corriendo"
    return 0
  fi
  info "Iniciando MongoDB..."
  if ! sudo systemctl start mongod; then
    fail "No se pudo iniciar mongod. ¿Está instalado?"
    fail "  → sudo dnf install mongodb-org"
    return 1
  fi
  wait_port "${PORTS[mongod]}" "$MONGO_TIMEOUT" "MongoDB" && ok "MongoDB listo" || return 1
}

start_redis() {
  step "2/7  Redis (puerto ${PORTS[redis]})"
  if pgrep -x "redis-server" &>/dev/null || port_open "${PORTS[redis]}"; then
    ok "Redis ya está corriendo"
    return 0
  fi
  info "Iniciando Redis..."
  sudo systemctl start redis-server 2>/dev/null || sudo systemctl start redis 2>/dev/null || {
    fail "No se pudo iniciar Redis."
    fail "  → sudo apt install redis-server / sudo dnf install redis"
    return 1
  }
  wait_port "${PORTS[redis]}" "$REDIS_TIMEOUT" "Redis" && ok "Redis listo" || return 1
}

start_meilisearch() {
  step "3/7  Meilisearch (puerto ${PORTS[meilisearch]})"
  if port_open "${PORTS[meilisearch]}" && curl -sf http://localhost:${PORTS[meilisearch]}/health &>/dev/null; then
    ok "Meilisearch ya está corriendo (Docker)"
    return 0
  fi
  # Intentar iniciar contenedor Docker
  if docker ps -a --filter name=glamour-meili --format '{{.Names}}' | grep -q glamour-meili; then
    info "Iniciando contenedor Docker glamour-meili..."
    docker start glamour-meili &>/dev/null || true
  elif command -v meilisearch &>/dev/null; then
    info "Iniciando Meilisearch (binario)..."
    nohup meilisearch --master-key "${MEILI_API_KEY:-dev-key}" &
  fi
  wait_http "http://localhost:${PORTS[meilisearch]}/health" "$MEILI_TIMEOUT" "Meilisearch" && ok "Meilisearch listo" || {
    warn "Meilisearch no disponible — la búsqueda no funcionará"
    return 1
  }
}

start_backend() {
  step "4/7  Backend API + POS (puertos ${PORTS[backend]}, ${PORTS[pos-backend]})"

  # Si ya responde health, no reiniciar
  if wait_http "http://localhost:${PORTS[backend]}/health" 3 "Backend" 2>/dev/null && \
     wait_http "http://localhost:${PORTS[pos-backend]}/health" 3 "POS Backend" 2>/dev/null; then
    ok "Backend API + POS ya están corriendo y saludables"
    return 0
  fi

  # Matar instancias previas si existen pero no responden
  if is_running backend; then
    warn "Backend corriendo pero sin responder — reiniciando..."
    kill_tree "$(read_pid backend)"
    rm -f "${PID_DIR}/backend.pid"
  fi
  if is_running pos-backend; then
    kill_tree "$(read_pid pos-backend)"
    rm -f "${PID_DIR}/pos-backend.pid"
  fi

  force_free_port "${PORTS[backend]}"
  force_free_port "${PORTS[pos-backend]}"

  info "Compilando binarios Go..."
  cd "${PROJECT_DIR}/glamour-go"
  mkdir -p bin
  if ! go build -o bin/glamour-api ./cmd/api; then
    fail "Fallo al compilar glamour-api"
    cd "${PROJECT_DIR}"; return 1
  fi
  if ! go build -o bin/glamour-pos ./cmd/pos; then
    fail "Fallo al compilar glamour-pos"
    cd "${PROJECT_DIR}"; return 1
  fi
  ok "Binarios compilados"

  # Arrancar API con variables explícitas (por si .env tiene stale values)
  PORT="${PORTS[backend]}" \
    ALLOWED_ORIGINS="http://localhost:3000,http://localhost:3001,http://localhost:3002" \
    nohup ./bin/glamour-api < /dev/null > "${LOG_DIR}/backend.log" 2>&1 &
  save_pid backend $!
  info "Backend API PID: $(read_pid backend)"

  PORT="${PORTS[backend]}" POS_PORT="${PORTS[pos-backend]}" \
    ALLOWED_ORIGINS="http://localhost:3000,http://localhost:3001,http://localhost:3002" \
    nohup ./bin/glamour-pos < /dev/null > "${LOG_DIR}/pos-backend.log" 2>&1 &
  save_pid pos-backend $!
  info "Backend POS PID: $(read_pid pos-backend)"

  cd "${PROJECT_DIR}"

  info "Esperando health checks..."
  local ok_api=0 ok_pos=0
  wait_http "http://localhost:${PORTS[backend]}/health" "$BACKEND_TIMEOUT" "Backend API" && ok_api=1
  wait_http "http://localhost:${PORTS[pos-backend]}/health" "$BACKEND_TIMEOUT" "Backend POS" && ok_pos=1
  if (( ok_api )); then ok "Backend API listo en puerto ${PORTS[backend]}"; else
    fail "Backend API no respondió — revisa ${LOG_DIR}/backend.log"; return 1; fi
  if (( ok_pos )); then ok "Backend POS listo en puerto ${PORTS[pos-backend]}"; else
    fail "Backend POS no respondió — revisa ${LOG_DIR}/pos-backend.log"; return 1; fi
}

start_storefront() {
  step "5/7  Storefront Next.js (puerto ${PORTS[storefront]})"

  if is_running storefront && wait_http "http://localhost:${PORTS[storefront]}" 3 "Storefront" 2>/dev/null; then
    ok "Storefront ya está corriendo"
    return 0
  fi
  if is_running storefront; then
    warn "Storefront corriendo pero sin responder — reiniciando..."
    kill_tree "$(read_pid storefront)"
    rm -f "${PID_DIR}/storefront.pid"
  fi

  force_free_port "${PORTS[storefront]}"
  info "Iniciando Storefront (Next.js dev)..."
  cd "${PROJECT_DIR}/storefront-next"

  nohup npx next dev --port "${PORTS[storefront]}" \
    < /dev/null > "${LOG_DIR}/storefront.log" 2>&1 &
  save_pid storefront $!
  info "PID: $(read_pid storefront) — compilando Next.js (esto puede tardar)..."

  cd "${PROJECT_DIR}"
  if wait_http "http://localhost:${PORTS[storefront]}" "$SERVICE_TIMEOUT" "Storefront"; then
    ok "Storefront listo en puerto ${PORTS[storefront]}"
  else
    fail "Storefront no arrancó — revisa ${LOG_DIR}/storefront.log"
    return 1
  fi
}

start_admin_panel() {
  step "6/7  Admin Panel (puerto ${PORTS[admin-panel]})"

  if is_running admin-panel && wait_http "http://localhost:${PORTS[admin-panel]}" 3 "Admin" 2>/dev/null; then
    ok "Admin Panel ya está corriendo"
    return 0
  fi
  if is_running admin-panel; then
    warn "Admin Panel corriendo pero sin responder — reiniciando..."
    kill_tree "$(read_pid admin-panel)"
    rm -f "${PID_DIR}/admin-panel.pid"
  fi

  force_free_port "${PORTS[admin-panel]}"
  info "Iniciando Admin Panel (Vite)..."
  cd "${PROJECT_DIR}/admin-panel"

  nohup npx vite --port "${PORTS[admin-panel]}" --strictPort \
    < /dev/null > "${LOG_DIR}/admin-panel.log" 2>&1 &
  save_pid admin-panel $!
  info "PID: $(read_pid admin-panel)"

  cd "${PROJECT_DIR}"
  if wait_http "http://localhost:${PORTS[admin-panel]}" "$SERVICE_TIMEOUT" "Admin Panel"; then
    ok "Admin Panel listo en puerto ${PORTS[admin-panel]}"
  else
    fail "Admin Panel no arrancó — revisa ${LOG_DIR}/admin-panel.log"
    return 1
  fi
}

start_pos_frontend() {
  step "7/7  POS Frontend (puerto ${PORTS[pos-frontend]})"

  if is_running pos-frontend && wait_http "http://localhost:${PORTS[pos-frontend]}" 3 "POS" 2>/dev/null; then
    ok "POS Frontend ya está corriendo"
    return 0
  fi
  if is_running pos-frontend; then
    warn "POS Frontend corriendo pero sin responder — reiniciando..."
    kill_tree "$(read_pid pos-frontend)"
    rm -f "${PID_DIR}/pos-frontend.pid"
  fi

  force_free_port "${PORTS[pos-frontend]}"
  info "Iniciando POS Frontend (Vite)..."
  cd "${PROJECT_DIR}/pos-frontend"

  nohup npx vite --port "${PORTS[pos-frontend]}" --strictPort \
    < /dev/null > "${LOG_DIR}/pos-frontend.log" 2>&1 &
  save_pid pos-frontend $!
  info "PID: $(read_pid pos-frontend)"

  cd "${PROJECT_DIR}"
  if wait_http "http://localhost:${PORTS[pos-frontend]}" "$SERVICE_TIMEOUT" "POS Frontend"; then
    ok "POS Frontend listo en puerto ${PORTS[pos-frontend]}"
  else
    fail "POS Frontend no arrancó — revisa ${LOG_DIR}/pos-frontend.log"
    return 1
  fi
}

# ══════════════════════════════════════════════════════════════════════════
#  DETENER SERVICIOS
# ══════════════════════════════════════════════════════════════════════════

stop_service() {
  local name=$1 pid port=$2
  pid=$(read_pid "$name")

  # También matar por nombre si no hay PID file
  if [[ -z "$pid" ]]; then
    pkill -f "glamour-api" 2>/dev/null || true
    pkill -f "glamour-pos" 2>/dev/null || true
    pkill -f "next dev.*${PROJECT_DIR}/storefront-next" 2>/dev/null || true
    pkill -f "vite.*${PROJECT_DIR}/admin-panel" 2>/dev/null || true
    pkill -f "vite.*${PROJECT_DIR}/pos-frontend" 2>/dev/null || true
    rm -f "${PID_DIR}/${name}.pid"
    return 0
  fi

  if kill -0 "$pid" 2>/dev/null; then
    info "Deteniendo ${name} (PID ${pid})..."
    kill_tree "$pid"
    local waited=0
    while kill -0 "$pid" 2>/dev/null && (( waited < 5 )); do
      sleep 1; waited=$((waited + 1))
    done
    if kill -0 "$pid" 2>/dev/null; then
      warn "Forzando cierre de ${name}..."
      kill -9 "$pid" 2>/dev/null || true
      sleep 1
    fi
    ok "${name} detenido"
  fi
  [[ -n "$port" ]] && force_free_port "$port" 2>/dev/null
  rm -f "${PID_DIR}/${name}.pid"
}

stop_all() {
  step "Deteniendo todos los servicios"

  # Detener en orden inverso
  stop_service pos-frontend "${PORTS[pos-frontend]}"
  stop_service admin-panel  "${PORTS[admin-panel]}"
  stop_service storefront   "${PORTS[storefront]}"
  stop_service backend      "${PORTS[backend]}"
  stop_service pos-backend  "${PORTS[pos-backend]}"

  # Limpiar huérfanos con pkill (patrones de proceso)
  pkill -f "glamour-api" 2>/dev/null || true
  pkill -f "glamour-pos" 2>/dev/null || true
  pkill -f "next dev" 2>/dev/null || true
  pkill -f "vite" 2>/dev/null || true

  # Forzar liberación de todos los puertos de app
  for p in "${PORTS[backend]}" "${PORTS[pos-backend]}" "${PORTS[storefront]}" "${PORTS[admin-panel]}" "${PORTS[pos-frontend]}"; do
    force_free_port "$p" 3 2>/dev/null || true
  done

  sleep 1
  ok "Todos los servicios detenidos"
  echo ""
  info "MongoDB / Redis / Meilisearch se dejan corriendo (detener manualmente si se desea)"
}

# ══════════════════════════════════════════════════════════════════════════
#  ESTADO
# ══════════════════════════════════════════════════════════════════════════

show_status() {
  echo ""
  printf "  ${B}%-14s %-7s %-16s %-28s %-10s %-6s %s${N}\n" \
    "SERVICIO" "PUERTO" "TECNOLOGÍA" "DESCRIPCIÓN" "ESTADO" "PID" "DEPENDENCIAS"
  printf "  ${D}%-14s %-7s %-16s %-28s %-10s %-6s %s${N}\n" \
    "──────────────" "───────" "────────────────" "────────────────────────────" "────────" "──────" "────────────────────"

  # MongoDB
  local mongo_stat="${C_RED}✗ caído${N}" mongo_pid="-"
  if systemctl is-active --quiet mongod 2>/dev/null; then
    mongo_stat="${C_GREEN}✓ activo${N}"
    mongo_pid=$(systemctl show mongod --property=MainPID --value 2>/dev/null || echo "-")
  fi
  printf "  %-14s %-7s %-16s %-28s ${mongo_stat}  %-6s %s\n" \
    "MongoDB" "${PORTS[mongod]}" "Base de Datos" "Almacenamiento principal" "$mongo_pid" "-"

  # Redis
  local redis_stat="${C_RED}✗ caído${N}" redis_pid="-"
  if pgrep -x "redis-server" &>/dev/null || port_open "${PORTS[redis]}"; then
    redis_stat="${C_GREEN}✓ activo${N}"
    redis_pid=$(pgrep -x "redis-server" 2>/dev/null | head -1 || echo "-")
  fi
  printf "  %-14s %-7s %-16s %-28s ${redis_stat}  %-6s %s\n" \
    "Redis" "${PORTS[redis]}" "Caché / Colas" "Caché RAM + Asynq" "$redis_pid" "-"

  # Meilisearch
  local meili_stat="${C_RED}✗ caído${N}" meili_pid="-"
  if port_open "${PORTS[meilisearch]}"; then
    meili_stat="${C_GREEN}✓ activo${N}"
  fi
  printf "  %-14s %-7s %-16s %-28s ${meili_stat}  %-6s %s\n" \
    "Meilisearch" "${PORTS[meilisearch]}" "Motor Búsqueda" "Full-text search (Docker)" "$meili_pid" "-"

  # Servicios de aplicación
  declare -A TECH=(
    [backend]="Go (Fiber v2)"     [pos-backend]="Go (Fiber v2)"
    [storefront]="Next.js 15"    [admin-panel]="React (Vite)"
    [pos-frontend]="React (Vite)"
  )
  declare -A DEPS=(
    [backend]="Mongo, Redis, Meili" [pos-backend]="Mongo, API"
    [storefront]="Backend API"      [admin-panel]="Backend API"
    [pos-frontend]="POS Backend"
  )
  declare -A DESC=(
    [backend]="API Central E-commerce"   [pos-backend]="API POS Sucursales"
    [storefront]="Tienda Online Pública" [admin-panel]="Dashboard Administrativo"
    [pos-frontend]="Caja y Punto de Venta"
  )

  for svc in backend pos-backend storefront admin-panel pos-frontend; do
    local pid stat
    pid=$(read_pid "$svc")
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      stat="${C_GREEN}✓ activo${N}"
    elif port_open "${PORTS[$svc]}"; then
      stat="${C_YELLOW}⚠ zombie${N}"
      pid="-"
    else
      stat="${C_RED}✗ caído${N}"
      pid="-"
    fi
    printf "  %-14s %-7s %-16s %-28s ${stat}  %-6s %s\n" \
      "$svc" "${PORTS[$svc]}" "${TECH[$svc]}" "${DESC[$svc]}" "$pid" "${DEPS[$svc]}"
  done

  echo -e "\n  ${C_PINK}>> ${B}ENLACES DE ACCESO${N}"
  echo -e "  ${C_GRAY}Storefront:    ${C_CYAN}http://localhost:${PORTS[storefront]}${N}"
  echo -e "  ${C_GRAY}Admin Panel:   ${C_CYAN}http://localhost:${PORTS[admin-panel]}${N}"
  echo -e "  ${C_GRAY}POS Frontend:  ${C_CYAN}http://localhost:${PORTS[pos-frontend]}${N}"
  echo -e "  ${C_GRAY}Backend API:   ${C_CYAN}http://localhost:${PORTS[backend]}/health${N}"
  echo -e "  ${C_GRAY}Meilisearch:   ${C_CYAN}http://localhost:${PORTS[meilisearch]}/health${N}"

  echo -e "\n  ${C_PINK}>> ${B}REPOSITORIOS DE CÓDIGO FUENTE${N}"
  printf "  ${B}%-18s %s${N}\n" "COMPONENTE" "REPO"
  printf "  ${D}%-18s %s${N}\n" "──────────────────" "────────────────────────────────────────"
  printf "  %-18s ${C_CYAN}%s${N}\n" "Backend API"    "github.com/jhstiven12/glamour-api"
  printf "  %-18s ${C_CYAN}%s${N}\n" "Storefront"     "github.com/jhstiven12/glamour-storefront"
  printf "  %-18s ${C_CYAN}%s${N}\n" "Admin Panel"    "github.com/jhstiven12/glamour-admin"
  printf "  %-18s ${C_CYAN}%s${N}\n" "POS Frontend"   "github.com/jhstiven12/glamour-pos"
  printf "  %-18s ${C_CYAN}%s${N}\n" "Ops / Scripts"  "github.com/jhstiven12/glamour-ops"

  echo -e "\n  ${C_PINK}>> ${B}SERVICIOS EXTERNOS${N}"
  printf "  ${B}%-14s %-25s %s${N}\n" "SERVICIO" "DESCRIPCIÓN" "ESTADO"
  printf "  ${D}%-14s %-25s %s${N}\n" "──────────────" "─────────────────────────" "────────"
  printf "  %-14s %-25s ${C_GREEN}%-10s${N}\n" "Wompi API" "Pasarela de Pagos" "Disponible"
  printf "  %-14s %-25s ${C_GREEN}%-10s${N}\n" "Authentik" "Auth (OIDC)" "Disponible"

  show_credentials
  echo ""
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
  local cajero_user cajero_pin cajero_app_pwd
  local client_user client_email client_pwd
  admin_user=$(_load_secret ADMIN_USERNAME); admin_email=$(_load_secret ADMIN_EMAIL); admin_pwd=$(_load_secret ADMIN_PASSWORD)
  cajero_user=$(_load_secret CAJERO_USERNAME); cajero_pin=$(_load_secret CAJERO_PIN); cajero_app_pwd=$(_load_secret CAJERO1_APP_PASSWORD)
  client_user=$(_load_secret CLIENTE_USERNAME); client_email=$(_load_secret CLIENTE_EMAIL); client_pwd=$(_load_secret CLIENTE_PASSWORD)

  printf "  ${B}%-9s %-14s %-26s %-44s %s${N}\n" "ROL" "USUARIO" "EMAIL" "CONTRASEÑA / PIN" "ENTRADA"
  printf "  ${D}%-9s %-14s %-26s %-44s %s${N}\n" "─────────" "──────────────" "──────────────────────────" "────────────────────────────────────────────" "──────────────────────"

  printf "  %-9s ${C_CYAN}%-14s${N} ${C_CYAN}%-26s${N} ${C_YELLOW}%-44s${N} ${C_MAGENTA}%-22s${N}\n" \
    "admin" "${admin_user:-—}" "${admin_email:-—}" "${admin_pwd:-—}" "http://localhost:3001"
  printf "  %-9s ${C_GRAY}%-14s${N} ${C_GRAY}%-26s${N} ${C_GRAY}%-44s${N} ${C_MAGENTA}%-22s${N}\n" \
    "operator" "(no seed)" "crear en Authentik" "asignar grupo: operator" "http://localhost:3001"
  printf "  %-9s ${C_CYAN}%-14s${N} ${C_CYAN}%-26s${N} ${C_YELLOW}PIN: %-39s${N} ${C_MAGENTA}%-22s${N}\n" \
    "cashier" "${cajero_user:-—}" "${cajero_user:-—}@glamour.test" "${cajero_pin:-—}" "http://localhost:3002"
  printf "  %-9s ${C_CYAN}%-14s${N} ${C_CYAN}%-26s${N} ${C_YELLOW}%-44s${N} ${C_MAGENTA}%-22s${N}\n" \
    "client" "${client_user:-—}" "${client_email:-—}" "${client_pwd:-—}" "http://localhost:3000"

  echo ""
  echo -e "  ${D}Notas:${N}"
  echo -e "  ${C_GRAY}  · admin/client se autentican con OIDC (Authentik).${N}"
  echo -e "  ${C_GRAY}  · cashier teclea PIN en el POS; el backend traduce al App Password.${N}"
  echo -e "  ${C_GRAY}  · Authentik admin: ${C_CYAN}http://localhost:9000/if/admin/${N}"
}

# ══════════════════════════════════════════════════════════════════════════
#  INICIO COMPLETO
# ══════════════════════════════════════════════════════════════════════════

start_all() {
  show_banner
  prepare_dirs

  step "Verificando dependencias del sistema"
  require_cmd node;  require_cmd npm;  require_cmd curl
  require_cmd ss;    require_cmd go;   require_cmd make
  local node_ver; node_ver=$(node --version)
  ok "Node.js ${node_ver}" && ok "npm $(npm --version)" && ok "$(go version)"

  step "Verificando configuración (.env)"
  if [[ ! -f "${PROJECT_DIR}/glamour-go/.env" ]]; then
    fail "Archivo glamour-go/.env no encontrado."
    info "Creando desde .env.example..."
    cp "${PROJECT_DIR}/glamour-go/.env.example" "${PROJECT_DIR}/glamour-go/.env"
    warn "Se creó un .env por defecto. Verifica las credenciales."
  else
    ok "Archivo .env detectado"
  fi

  local failed=0

  start_mongodb       || { fail "MongoDB es crítico — abortando"; exit 1; }
  start_redis         || { fail "Redis es crítico — abortando"; exit 1; }
  start_meilisearch   || warn "Meilisearch no arrancó — la búsqueda estará caída"
  start_observability || warn "Loki/Grafana no arrancó — los logs del backend se quedan solo en stdout"

  start_backend       || { ((failed++)); warn "Backend falló — los frontends no servirán datos"; }

  # Frontends (secuencial para no saturar CPU)
  start_storefront    || { ((failed++)); warn "Storefront no arrancó"; }
  start_admin_panel   || { ((failed++)); warn "Admin Panel no arrancó"; }
  start_pos_frontend  || { ((failed++)); warn "POS Frontend no arrancó"; }

  # ── Resumen ──────────────────────────────────────────────────────────
  echo ""; echo -e "${C_MAGENTA}═══════════════════════════════════════════════════${N}"
  if (( failed == 0 )); then
    echo -e "  ${C_GREEN}${B}✔ Todos los servicios iniciados correctamente${N}"
  else
    echo -e "  ${C_YELLOW}${B}⚠ ${failed} servicio(s) con problemas${N}"
  fi
  echo -e "${C_MAGENTA}═══════════════════════════════════════════════════${N}"

  echo -e "  ${B}URLs:${N}"
  echo -e "  ${C_CYAN}🛒 Tienda:${N}      http://localhost:${PORTS[storefront]}"
  echo -e "  ${C_CYAN}📊 Admin:${N}       http://localhost:${PORTS[admin-panel]}"
  echo -e "  ${C_CYAN}🖥  POS:${N}         http://localhost:${PORTS[pos-frontend]}"
  echo -e "  ${C_CYAN}⚙️  API:${N}         http://localhost:${PORTS[backend]}/api/v1"
  echo -e "  ${C_CYAN}🔍 Búsqueda:${N}    http://localhost:${PORTS[meilisearch]}"
  echo ""
  echo -e "  ${D}./start.sh status | logs | health | creds | stop | restart${N}"
  echo ""
  show_credentials
  echo ""
}

# ══════════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════════

main() {
  prepare_dirs

  case "${1:-start}" in
    start)
      start_all ;;
    stop)
      show_banner; stop_all; show_status ;;
    restart)
      show_banner
      step ">>> REINICIANDO TODOS LOS SERVICIOS <<<"
      stop_all
      # Verificar que todos los puertos de app estén liberados
      local all_free=0 retries=0
      while (( retries < 8 )); do
        all_free=0
        for p in "${PORTS[backend]}" "${PORTS[pos-backend]}" "${PORTS[storefront]}" "${PORTS[admin-panel]}" "${PORTS[pos-frontend]}"; do
          port_open "$p" && { all_free=1; break; }
        done
        (( all_free == 0 )) && break
        warn "Esperando liberación de puertos (intento $((retries+1)))..."
        sleep 2; retries=$((retries+1))
      done
      ok "Puertos liberados — iniciando servicios..."
      start_all ;;
    status)
      show_banner; show_status ;;
    health|check)
      show_banner; run_health ;;
    logs)
      local log_files=("${LOG_DIR}"/*.log)
      if compgen -G "${LOG_DIR}/*.log" >/dev/null; then
        info "Mostrando logs en tiempo real (Ctrl+C para salir)"; echo ""
        tail -f "${LOG_DIR}"/*.log
      else
        warn "No hay archivos de log en ${LOG_DIR}"
      fi ;;
    creds|credentials|users)
      show_banner; show_credentials; echo "" ;;
    *)
      echo "Uso: $0 {start|stop|restart|status|health|logs|creds}"; exit 1 ;;
  esac
}

main "$@"
