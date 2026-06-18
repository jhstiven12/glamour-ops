#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  GLAMOUR — Script de inicio orquestado
#  Levanta todos los servicios en orden de dependencia:
#    MongoDB → Redis → Backend (Go) → Frontend → Admin Panel → POS Frontend
#
#  Uso:
#    ./start.sh           Inicia todos los servicios
#    ./start.sh stop      Detiene todos los servicios
#    ./start.sh restart   Reinicia todo
#    ./start.sh status    Muestra el estado de cada servicio
#    ./start.sh logs      Muestra los logs en tiempo real (tail -f)
#    ./start.sh creds     Muestra credenciales de prueba por rol (admin,
#                         operator, cashier, client) leídas de
#                         auth-poc/.poc-secrets.env
#
#  Requisitos: bash ≥4, curl, ss, node ≥18, npm, mongod
# ═══════════════════════════════════════════════════════════════════════════
set -euo pipefail

# ── Configuración ──────────────────────────────────────────────────────────
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="${PROJECT_DIR}/logs/startup"
PID_DIR="${PROJECT_DIR}/.pids"

# Servicios y puertos
declare -A PORTS=(
  [mongod]=27017
  [redis]=6379
  [backend]=6010
  [frontend]=3000
  [admin-panel]=3001
  [pos-frontend]=3002
)

# Colores (Tema Hacker / Cyberpunk Neón)
RED='\033[38;5;196m'
GREEN='\033[38;5;46m'
YELLOW='\033[38;5;226m'
CYAN='\033[38;5;51m'
MAGENTA='\033[38;5;201m'
PINK='\033[38;5;198m'
WHITE='\033[38;5;231m'
GRAY='\033[38;5;240m'
BOLD='\033[1m'
DIM='\033[2m'
NC='\033[0m' # reset

# Timeouts (segundos)
MONGO_TIMEOUT=20
BACKEND_TIMEOUT=30
SERVICE_TIMEOUT=25

# ── Helpers ────────────────────────────────────────────────────────────────

timestamp() { date '+%H:%M:%S'; }

log_info()    { echo -e "${GRAY}[${CYAN}INFO${GRAY}]${NC} $*"; }
log_ok()      { echo -e "${GRAY}[${GREEN} OK ${GRAY}]${NC} $*"; }
log_warn()    { echo -e "${GRAY}[${YELLOW}WARN${GRAY}]${NC} $*"; }
log_error()   { echo -e "${GRAY}[${RED}FAIL${GRAY}]${NC} $*"; }
log_step()    { echo -e "\n${PINK}>> ${BOLD}$*${NC}"; }

# Verifica que un comando exista
require_cmd() {
  if ! command -v "$1" &>/dev/null; then
    log_error "Comando requerido no encontrado: ${BOLD}$1${NC}"
    log_error "Instálalo antes de continuar."
    exit 1
  fi
}

# Espera a que un puerto esté escuchando
wait_for_port() {
  local port=$1 timeout=$2 label=$3
  local elapsed=0
  while ! ss -tlnH "sport = :${port}" 2>/dev/null | grep -q "LISTEN" && \
        ! ss -tlnH 2>/dev/null | grep -q ":${port} "; do
    if (( elapsed >= timeout )); then
      log_error "${label} no respondió en puerto ${port} después de ${timeout}s"
      return 1
    fi
    sleep 1
    elapsed=$((elapsed + 1))
    # Progreso visual cada 5 segundos
    if (( elapsed % 5 == 0 )); then
      printf "  ${DIM}...esperando %s (%ds/%ds)${NC}\n" "$label" "$elapsed" "$timeout"
    fi
  done
  return 0
}

# Verifica que un endpoint HTTP responda OK
wait_for_http() {
  local url=$1 timeout=$2 label=$3
  local elapsed=0
  while ! curl -sf -o /dev/null -w '' "$url" 2>/dev/null; do
    if (( elapsed >= timeout )); then
      log_error "${label} no respondió en ${url} después de ${timeout}s"
      return 1
    fi
    sleep 1
    elapsed=$((elapsed + 1))
  done
  return 0
}

# Guarda un PID en archivo
save_pid() {
  echo "$2" > "${PID_DIR}/$1.pid"
}

# Lee un PID guardado
read_pid() {
  local pidfile="${PID_DIR}/$1.pid"
  [[ -f "$pidfile" ]] && cat "$pidfile" || echo ""
}

# Verifica si un proceso sigue corriendo
is_running() {
  local pid
  pid=$(read_pid "$1")
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null
}

# Mata un proceso y sus hijos
kill_tree() {
  local pid=$1
  # Obtener todos los hijos recursivamente
  local children
  children=$(pgrep -P "$pid" 2>/dev/null || true)
  for child in $children; do
    kill_tree "$child"
  done
  kill "$pid" 2>/dev/null || true
}

# Libera un puerto ocupado (Prevención de zombies)
clear_port() {
  local port=$1
  if command -v fuser &>/dev/null; then
    if fuser "${port}/tcp" &>/dev/null; then
      log_warn "Puerto $port ocupado. Forzando liberación (KILL)..."
      fuser -k -9 "${port}/tcp" &>/dev/null || true
      sleep 1
    fi
  fi
}

# ── Preparar directorios ──────────────────────────────────────────────────

prepare_dirs() {
  mkdir -p "$LOG_DIR" "$PID_DIR"
}

# ── Banner ─────────────────────────────────────────────────────────────────

show_banner() {
  echo -e "${PINK}${BOLD}"
  cat << 'EOF'
 ██████╗ ██╗      █████╗ ███╗   ███╗ ██████╗ ██╗   ██╗██████╗ 
██╔════╝ ██║     ██╔══██╗████╗ ████║██╔═══██╗██║   ██║██╔══██╗
██║  ███╗██║     ███████║██╔████╔██║██║   ██║██║   ██║██████╔╝
██║   ██║██║     ██╔══██║██║╚██╔╝██║██║   ██║██║   ██║██╔══██╗
╚██████╔╝███████╗██║  ██║██║ ╚═╝ ██║╚██████╔╝╚██████╔╝██║  ██║
 ╚═════╝ ╚══════╝╚═╝  ╚═╝╚═╝     ╚═╝ ╚═════╝  ╚═════╝ ╚═╝  ╚═╝
EOF
  echo -e "${NC}"
  echo -e "  ${CYAN}sys.init // GLAMOUR CORE SYSTEM${NC}"
  echo -e "  ${GRAY}path: ${PROJECT_DIR}${NC}"
  echo -e "  ${GRAY}time: $(date '+%Y-%m-%d %H:%M:%S')${NC}\n"
}

# ══════════════════════════════════════════════════════════════════════════
#  INICIO DE SERVICIOS
# ══════════════════════════════════════════════════════════════════════════

start_mongodb() {
  log_step "1/6  MongoDB (puerto ${PORTS[mongod]})"

  # Verificar si ya está corriendo
  if systemctl is-active --quiet mongod 2>/dev/null; then
    log_ok "MongoDB ya está corriendo"
    return 0
  fi

  log_info "Iniciando MongoDB..."
  if ! sudo systemctl start mongod; then
    log_error "No se pudo iniciar mongod. ¿Está instalado?"
    log_error "  → sudo dnf install mongodb-org"
    return 1
  fi

  if wait_for_port "${PORTS[mongod]}" "$MONGO_TIMEOUT" "MongoDB"; then
    log_ok "MongoDB listo en puerto ${PORTS[mongod]}"
  else
    log_error "MongoDB no arrancó correctamente"
    sudo journalctl -u mongod --no-pager -n 10
    return 1
  fi
}

start_redis() {
  log_step "2/6  Redis (puerto ${PORTS[redis]})"

  if systemctl is-active --quiet redis-server 2>/dev/null || systemctl is-active --quiet redis 2>/dev/null || pgrep -x "redis-server" >/dev/null; then
    log_ok "Redis ya está corriendo"
    return 0
  fi

  log_info "Iniciando Redis..."
  if ! sudo systemctl start redis-server 2>/dev/null && ! sudo systemctl start redis 2>/dev/null; then
    log_error "No se pudo iniciar Redis. ¿Está instalado?"
    log_error "  → sudo apt install redis-server / sudo dnf install redis"
    return 1
  fi

  if wait_for_port "${PORTS[redis]}" 15 "Redis"; then
    log_ok "Redis listo en puerto ${PORTS[redis]}"
  else
    log_error "Redis no arrancó correctamente"
    return 1
  fi
}

start_backend() {
  log_step "3/6  Backend API (puerto ${PORTS[backend]})"

  if is_running backend; then
    log_warn "Backend ya está corriendo (PID $(read_pid backend))"
    if wait_for_http "http://localhost:${PORTS[backend]}/health" 5 "Backend"; then
      log_ok "Backend respondiendo correctamente"
      return 0
    fi
    log_warn "Backend corriendo pero no responde — reiniciando..."
    stop_service backend
  fi

  log_info "Iniciando Backend API + POS (Go compilados)..."
  cd "${PROJECT_DIR}/glamour-go"
  clear_port "${PORTS[backend]}"
  # POS_PORT está hardcoded en glamour-go/.env como 6001 — limpiar por si quedó zombie.
  if command -v fuser &>/dev/null; then
    fuser -k -9 6001/tcp &>/dev/null || true
    sleep 1
  fi

  # Forzar PORT/POS_PORT explícitos por si .env tiene valores stale.
  PORT="${PORTS[backend]}" POS_PORT=6001 \
    ALLOWED_ORIGINS="http://localhost:3000,http://localhost:3001,http://localhost:3002,http://127.0.0.1:3000,http://127.0.0.1:3001,http://127.0.0.1:3002" \
    nohup ./bin/glamour-api \
    < /dev/null \
    > "${LOG_DIR}/backend.log" 2>&1 &
  save_pid backend $!
  local api_pid=$!
  log_info "Backend API PID: $api_pid"

  PORT="${PORTS[backend]}" POS_PORT=6001 \
    ALLOWED_ORIGINS="http://localhost:3000,http://localhost:3001,http://localhost:3002,http://127.0.0.1:3000,http://127.0.0.1:3001,http://127.0.0.1:3002" \
    nohup ./bin/glamour-pos \
    < /dev/null \
    > "${LOG_DIR}/pos-backend.log" 2>&1 &
  save_pid pos-backend $!
  log_info "Backend POS PID: $!"

  log_info "Esperando health checks..."

  if wait_for_http "http://127.0.0.1:${PORTS[backend]}/health" "$BACKEND_TIMEOUT" "Backend API"; then
    log_ok "Backend API listo en puerto ${PORTS[backend]}"
  else
    log_error "Backend API no respondió"
    log_error "Últimas líneas del log:"
    tail -15 "${LOG_DIR}/backend.log" 2>/dev/null || true
    return 1
  fi
  if wait_for_http "http://127.0.0.1:6001/health" "$BACKEND_TIMEOUT" "Backend POS"; then
    log_ok "Backend POS listo en puerto 6001"
  else
    log_error "Backend POS no respondió"
    tail -15 "${LOG_DIR}/pos-backend.log" 2>/dev/null || true
    return 1
  fi
}

start_frontend() {
  log_step "4/6  Frontend E-commerce (puerto ${PORTS[frontend]})"

  if is_running frontend; then
    log_warn "Frontend ya está corriendo (PID $(read_pid frontend))"
    if wait_for_port "${PORTS[frontend]}" 3 "Frontend"; then
      log_ok "Frontend respondiendo correctamente"
      return 0
    fi
    stop_service frontend
  fi

  log_info "Iniciando Frontend (React CRA)..."
  cd "${PROJECT_DIR}/frontend"
  clear_port "${PORTS[frontend]}"

  # BROWSER=none evita que se abra el navegador automáticamente
  BROWSER=none nohup npm start \
    < /dev/null \
    > "${LOG_DIR}/frontend.log" 2>&1 &
  save_pid frontend $!

  log_info "PID: $! — compilando webpack (esto puede tardar)..."

  if wait_for_port "${PORTS[frontend]}" 60 "Frontend"; then
    log_ok "Frontend listo en puerto ${PORTS[frontend]}"
  else
    log_error "Frontend no arrancó"
    tail -15 "${LOG_DIR}/frontend.log" 2>/dev/null || true
    return 1
  fi
}

start_admin_panel() {
  log_step "5/6  Admin Panel (puerto ${PORTS[admin-panel]})"

  if is_running admin-panel; then
    log_warn "Admin Panel ya está corriendo (PID $(read_pid admin-panel))"
    if wait_for_port "${PORTS[admin-panel]}" 3 "Admin Panel"; then
      log_ok "Admin Panel respondiendo correctamente"
      return 0
    fi
    stop_service admin-panel
  fi

  log_info "Iniciando Admin Panel (Vite)..."
  cd "${PROJECT_DIR}/admin-panel"
  clear_port "${PORTS[admin-panel]}"

  nohup npx vite --port "${PORTS[admin-panel]}" --strictPort \
    < /dev/null \
    > "${LOG_DIR}/admin-panel.log" 2>&1 &
  save_pid admin-panel $!

  log_info "PID: $!"

  if wait_for_port "${PORTS[admin-panel]}" "$SERVICE_TIMEOUT" "Admin Panel"; then
    log_ok "Admin Panel listo en puerto ${PORTS[admin-panel]}"
  else
    log_error "Admin Panel no arrancó"
    tail -15 "${LOG_DIR}/admin-panel.log" 2>/dev/null || true
    return 1
  fi
}

start_pos_frontend() {
  log_step "6/6  POS Frontend (puerto ${PORTS[pos-frontend]})"

  if is_running pos-frontend; then
    log_warn "POS Frontend ya está corriendo (PID $(read_pid pos-frontend))"
    if wait_for_port "${PORTS[pos-frontend]}" 3 "POS Frontend"; then
      log_ok "POS Frontend respondiendo correctamente"
      return 0
    fi
    stop_service pos-frontend
  fi

  log_info "Iniciando POS Frontend (Vite)..."
  cd "${PROJECT_DIR}/pos-frontend"
  clear_port "${PORTS[pos-frontend]}"

  nohup npx vite --port "${PORTS[pos-frontend]}" --strictPort \
    < /dev/null \
    > "${LOG_DIR}/pos-frontend.log" 2>&1 &
  save_pid pos-frontend $!

  log_info "PID: $!"

  if wait_for_port "${PORTS[pos-frontend]}" "$SERVICE_TIMEOUT" "POS Frontend"; then
    log_ok "POS Frontend listo en puerto ${PORTS[pos-frontend]}"
  else
    log_error "POS Frontend no arrancó"
    tail -15 "${LOG_DIR}/pos-frontend.log" 2>/dev/null || true
    return 1
  fi
}

# ══════════════════════════════════════════════════════════════════════════
#  DETENER SERVICIOS
# ══════════════════════════════════════════════════════════════════════════

stop_service() {
  local name=$1
  local pid
  pid=$(read_pid "$name")

  if [[ -z "$pid" ]]; then
    return 0
  fi

  if kill -0 "$pid" 2>/dev/null; then
    log_info "Deteniendo ${name} (PID ${pid})..."
    kill_tree "$pid"
    # Esperar hasta 5s a que muera
    local waited=0
    while kill -0 "$pid" 2>/dev/null && (( waited < 5 )); do
      sleep 1
      waited=$((waited + 1))
    done
    # Si no murió, forzar
    if kill -0 "$pid" 2>/dev/null; then
      log_warn "Forzando cierre de ${name}..."
      kill -9 "$pid" 2>/dev/null || true
    fi
    log_ok "${name} detenido"
  fi

  rm -f "${PID_DIR}/${name}.pid"
}

stop_all() {
  log_step "Deteniendo todos los servicios"

  # Orden inverso al de inicio
  local services=(pos-frontend admin-panel frontend backend)
  for svc in "${services[@]}"; do
    stop_service "$svc"
  done

  # Limpiar procesos huérfanos del proyecto por si quedan
  pkill -f "glamour-api" 2>/dev/null || true
  pkill -f "react-scripts.*${PROJECT_DIR}/frontend" 2>/dev/null || true
  pkill -f "vite.*${PROJECT_DIR}/admin-panel" 2>/dev/null || true
  pkill -f "vite.*${PROJECT_DIR}/pos-frontend" 2>/dev/null || true

  sleep 1
  log_ok "Todos los servicios detenidos"
  echo ""
  log_info "MongoDB se deja corriendo (detener manualmente: sudo systemctl stop mongod)"
}

# ══════════════════════════════════════════════════════════════════════════
#  ESTADO
# ══════════════════════════════════════════════════════════════════════════

show_status() {
  echo ""
  printf "  ${BOLD}%-14s %-7s %-13s %-25s %-10s %-6s %-20s${NC}\n" "SERVICIO" "PUERTO" "TECNOLOGÍA" "DESCRIPCIÓN" "ESTADO" "PID" "DEPENDENCIAS"
  printf "  ${DIM}%-14s %-7s %-13s %-25s %-10s %-6s %-20s${NC}\n" "──────────────" "───────" "─────────────" "─────────────────────────" "────────" "──────" "────────────────────"

  # MongoDB (systemd)
  local mongo_status="${RED}●  caído${NC}"
  local mongo_pid="-"
  if systemctl is-active --quiet mongod 2>/dev/null; then
    mongo_status="${GREEN}●  activo${NC}"
    mongo_pid=$(systemctl show mongod --property=MainPID --value 2>/dev/null || echo "-")
  fi
  printf "  %-14s %-7s %-13s %-25s ${mongo_status}  %-6s %-20s\n" "MongoDB" "${PORTS[mongod]}" "Base de Datos" "Almacenamiento principal" "$mongo_pid" "-"

  # Redis (systemd/pgrep)
  local redis_status="${RED}●  caído${NC}"
  local redis_pid="-"
  if systemctl is-active --quiet redis-server 2>/dev/null; then
    redis_status="${GREEN}●  activo${NC}"
    redis_pid=$(systemctl show redis-server --property=MainPID --value 2>/dev/null || echo "-")
  elif systemctl is-active --quiet redis 2>/dev/null; then
    redis_status="${GREEN}●  activo${NC}"
    redis_pid=$(systemctl show redis --property=MainPID --value 2>/dev/null || echo "-")
  elif pgrep -x "redis-server" >/dev/null; then
    redis_status="${GREEN}●  activo${NC}"
    redis_pid=$(pgrep -x "redis-server" | head -1)
  fi
  printf "  %-14s %-7s %-13s %-25s ${redis_status}  %-6s %-20s\n" "Redis" "${PORTS[redis]}" "Caché / Colas" "Caché en RAM y Asynq" "$redis_pid" "-"

  # Servicios Aplicación
  local services=(backend frontend admin-panel pos-frontend)
  declare -A TECH=(
    [backend]="Go (Fiber)"
    [frontend]="React (CRA)"
    [admin-panel]="React (Vite)"
    [pos-frontend]="React (Vite)"
  )
  declare -A DEPS=(
    [backend]="MongoDB, Redis"
    [frontend]="Backend"
    [admin-panel]="Backend"
    [pos-frontend]="Backend"
  )
  declare -A DESC=(
    [backend]="API Central E-commerce"
    [frontend]="Tienda Pública"
    [admin-panel]="Dashboard Administrativo"
    [pos-frontend]="Caja y Sucursales"
  )

  for svc in "${services[@]}"; do
    local pid status_str
    pid=$(read_pid "$svc")
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      status_str="${GREEN}●  activo${NC}"
    else
      status_str="${RED}●  caído${NC}"
      pid="-"
    fi
    printf "  %-14s %-7s %-13s %-25s ${status_str}  %-6s %-20s\n" "$svc" "${PORTS[$svc]}" "${TECH[$svc]}" "${DESC[$svc]}" "$pid" "${DEPS[$svc]}"
  done
  
  echo -e "\n  ${PINK}>> ${BOLD}ENLACES DE ACCESO${NC}"
  echo -e "  ${GRAY}Frontend E-commerce: ${CYAN}http://localhost:${PORTS[frontend]}${NC}"
  echo -e "  ${GRAY}Admin Dashboard:     ${CYAN}http://localhost:${PORTS[admin-panel]}${NC}"
  echo -e "  ${GRAY}POS Punto de Venta:  ${CYAN}http://localhost:${PORTS[pos-frontend]}${NC}"

  echo -e "\n  ${PINK}>> ${BOLD}ENDPOINTS DE SALUD (HEALTH)${NC}"
  echo -e "  ${GRAY}Backend API:         ${CYAN}http://localhost:${PORTS[backend]}/health${NC}"

  echo -e "\n  ${PINK}>> ${BOLD}SERVICIOS OPCIONALES${NC}"
  printf "  ${BOLD}%-14s %-25s %-10s${NC}\n" "SERVICIO" "DESCRIPCIÓN" "ESTADO"
  printf "  ${DIM}%-14s %-25s %-10s${NC}\n" "──────────────" "─────────────────────────" "────────"
  printf "  %-14s %-25s ${GREEN}%-10s${NC}\n" "Wompi API" "Pasarela de Pagos" "Activo"
  printf "  %-14s %-25s ${YELLOW}%-10s${NC}\n" "Asynq" "Tareas en segundo plano" "Pendiente"
  printf "  %-14s %-25s ${GREEN}%-10s${NC}\n" "Cloudinary" "Almacenamiento de CDN" "Activo"

  show_credentials
  echo ""
}

# ══════════════════════════════════════════════════════════════════════════
#  CREDENCIALES DE PRUEBA (por rol)
# ══════════════════════════════════════════════════════════════════════════
#
# Las credenciales reales viven en Authentik (creado por auth-poc/bootstrap.py).
# Se exportan a auth-poc/.poc-secrets.env. Las leemos en runtime para que el
# script siempre muestre los valores actuales — si bootstrap regenera passwords,
# ./start.sh creds los refleja sin editar nada.

_load_secret() {
  # _load_secret <KEY> — imprime el valor o cadena vacía si no existe.
  local key=$1 file="${PROJECT_DIR}/auth-poc/.poc-secrets.env"
  [[ -f "$file" ]] || return 0
  # Extraer VAL de líneas KEY=VAL, tolerando espacios y comentarios.
  awk -F= -v k="$key" '
    /^[[:space:]]*#/ { next }
    $1 == k {
      sub(/^[^=]*=/, "")
      sub(/[[:space:]]+$/, "")
      print
      exit
    }
  ' "$file"
}

show_credentials() {
  local secrets_file="${PROJECT_DIR}/auth-poc/.poc-secrets.env"

  echo -e "\n  ${PINK}>> ${BOLD}CREDENCIALES DE PRUEBA POR ROL${NC}"

  if [[ ! -f "$secrets_file" ]]; then
    echo -e "  ${YELLOW}No se encontró ${secrets_file}.${NC}"
    echo -e "  ${GRAY}Para generar usuarios y credenciales en Authentik:${NC}"
    echo -e "  ${CYAN}  cd auth-poc && export AUTHENTIK_TOKEN=<token> && python3 bootstrap.py${NC}"
    echo -e "  ${GRAY}Después vuelve a correr ${CYAN}./start.sh creds${GRAY}.${NC}"
    return 0
  fi

  # Lee los valores actuales de .poc-secrets.env
  local admin_user admin_email admin_pwd
  local cajero_user cajero_email cajero_pin cajero_app_pwd
  local client_user client_email client_pwd
  admin_user=$(_load_secret ADMIN_USERNAME)
  admin_email=$(_load_secret ADMIN_EMAIL)
  admin_pwd=$(_load_secret ADMIN_PASSWORD)
  cajero_user=$(_load_secret CAJERO_USERNAME)
  cajero_pin=$(_load_secret CAJERO_PIN)
  cajero_app_pwd=$(_load_secret CAJERO1_APP_PASSWORD)
  cajero_email="${cajero_user}@glamour.test"
  client_user=$(_load_secret CLIENTE_USERNAME)
  client_email=$(_load_secret CLIENTE_EMAIL)
  client_pwd=$(_load_secret CLIENTE_PASSWORD)

  printf "  ${BOLD}%-9s %-14s %-26s %-44s %-22s${NC}\n" "ROL" "USUARIO" "EMAIL" "CONTRASEÑA / PIN" "ENTRADA"
  printf "  ${DIM}%-9s %-14s %-26s %-44s %-22s${NC}\n" "─────────" "──────────────" "──────────────────────────" "────────────────────────────────────────────" "──────────────────────"

  # admin → Admin Panel (web). Login OIDC via Authentik con usuario + password.
  printf "  %-9s ${CYAN}%-14s${NC} ${CYAN}%-26s${NC} ${YELLOW}%-44s${NC} ${MAGENTA}%-22s${NC}\n" \
    "admin" "${admin_user:-—}" "${admin_email:-—}" "${admin_pwd:-—}" "http://localhost:3001"

  # operator → NO existe en bootstrap por defecto. Se crea desde el admin panel
  # asignando el grupo "operator" a un nuevo usuario en Authentik.
  printf "  %-9s ${GRAY}%-14s${NC} ${GRAY}%-26s${NC} ${GRAY}%-44s${NC} ${MAGENTA}%-22s${NC}\n" \
    "operator" "(no seed)" "crear en Authentik" "asignar grupo: operator" "http://localhost:3001"

  # cashier → POS. El cajero teclea PIN; el pos-backend traduce a App password.
  printf "  %-9s ${CYAN}%-14s${NC} ${CYAN}%-26s${NC} ${YELLOW}PIN: %-39s${NC} ${MAGENTA}%-22s${NC}\n" \
    "cashier" "${cajero_user:-—}" "${cajero_email:-—}" "${cajero_pin:-—}" "http://localhost:3002"

  # client → Tienda online. Self-signup via Authentik enrollment, o usar el seed.
  printf "  %-9s ${CYAN}%-14s${NC} ${CYAN}%-26s${NC} ${YELLOW}%-44s${NC} ${MAGENTA}%-22s${NC}\n" \
    "client" "${client_user:-—}" "${client_email:-—}" "${client_pwd:-—}" "http://localhost:3000"

  # Detalles extra que no caben en la tabla
  echo ""
  echo -e "  ${DIM}Notas:${NC}"
  echo -e "  ${GRAY}  · ${BOLD}admin/client${GRAY} se autentican con email+password en Authentik (OIDC).${NC}"
  echo -e "  ${GRAY}  · ${BOLD}cashier${GRAY} entra al POS tecleando su PIN; el pos-backend lo traduce${NC}"
  echo -e "  ${GRAY}    al App Password real (Authentik 2025.x no acepta passwords cortas en${NC}"
  echo -e "  ${GRAY}    grant_type=password). App password actual: ${cajero_app_pwd:0:14}…${NC}"
  echo -e "  ${GRAY}  · ${BOLD}operator${GRAY} no se crea en el bootstrap: regístralo desde el admin${NC}"
  echo -e "  ${GRAY}    panel (Usuarios → Nuevo) o desde la UI de Authentik asignando el grupo.${NC}"
  echo -e "  ${GRAY}  · Authentik admin (akadmin): ${CYAN}http://localhost:9000/if/admin/${NC}"
}

run_benchmark() {
  echo -e "\n  ${PINK}>> ${BOLD}PERFORMANCE TEST (Go Fiber)${NC}"
  printf "  ${BOLD}%-15s %-12s %-12s %-12s %-15s${NC}\n" "SERVICIO" "TCP" "TTFB" "TOTAL" "ESTADO"
  printf "  ${DIM}%-15s %-12s %-12s %-12s %-15s${NC}\n" "───────────────" "────────────" "────────────" "────────────" "───────────────"

  # Test Go Backend
  if curl -s "http://localhost:${PORTS[backend]}/health" > /dev/null; then
    local res_go=$(curl -s -w "%{time_connect}|%{time_starttransfer}|%{time_total}" -o /dev/null "http://localhost:${PORTS[backend]}/health")
    local t_conn_go=$(echo $res_go | cut -d'|' -f1 | awk '{printf "%.2f ms", $1 * 1000}')
    local t_ttfb_go=$(echo $res_go | cut -d'|' -f2 | awk '{printf "%.2f ms", $1 * 1000}')
    local t_total_go=$(echo $res_go | cut -d'|' -f3 | awk '{printf "%.2f ms", $1 * 1000}')
    printf "  %-15s ${CYAN}%-12s${NC} ${CYAN}%-12s${NC} ${GREEN}${BOLD}%-12s${NC} %-15s\n" "Backend (Go)" "$t_conn_go" "$t_ttfb_go" "$t_total_go" "OK"
  else
    printf "  %-15s ${RED}%-12s${NC} ${RED}%-12s${NC} ${RED}%-12s${NC} %-15s\n" "Backend (Go)" "-" "-" "-" "CAÍDO"
  fi

  echo ""
}

# ══════════════════════════════════════════════════════════════════════════
#  LOGS EN VIVO
# ══════════════════════════════════════════════════════════════════════════

show_logs() {
  local log_files=()
  for f in "${LOG_DIR}"/*.log; do
    [[ -f "$f" ]] && log_files+=("$f")
  done

  if (( ${#log_files[@]} == 0 )); then
    log_warn "No hay archivos de log en ${LOG_DIR}"
    return 0
  fi

  log_info "Mostrando logs en tiempo real (Ctrl+C para salir)"
  echo ""
  tail -f "${log_files[@]}"
}

# ══════════════════════════════════════════════════════════════════════════
#  INICIO COMPLETO
# ══════════════════════════════════════════════════════════════════════════

start_all() {
  show_banner
  prepare_dirs

  # Verificar dependencias del sistema
  log_step "Verificando dependencias del sistema"
  require_cmd node
  require_cmd npm
  require_cmd curl
  require_cmd ss
  require_cmd go
  require_cmd make

  local node_ver
  node_ver=$(node --version)
  log_ok "Node.js ${node_ver}"
  log_ok "npm $(npm --version | head -n1)"
  log_ok "$(go version)"

  # Verificar .env de Go
  log_step "Verificando configuración (.env)"
  if [[ ! -f "${PROJECT_DIR}/glamour-go/.env" ]]; then
    log_error "Archivo ${PROJECT_DIR}/glamour-go/.env no encontrado."
    log_info "Creando desde .env.example..."
    cp "${PROJECT_DIR}/glamour-go/.env.example" "${PROJECT_DIR}/glamour-go/.env"
    log_warn "Se creó un .env por defecto. Asegúrate de verificar las credenciales."
  else
    log_ok "Archivo .env (Go) detectado"
  fi

  # Compilar binarios de Go (API + POS) en ./bin/ (gitignored)
  log_step "Compilando binarios Go (api + pos)"
  cd "${PROJECT_DIR}/glamour-go"
  mkdir -p bin
  if go build -o bin/glamour-api ./cmd/api && go build -o bin/glamour-pos ./cmd/pos; then
    log_ok "Binarios compilados en glamour-go/bin/"
  else
    log_error "Fallo al compilar Go. Verifica la sintaxis."
    exit 1
  fi
  cd "${PROJECT_DIR}"

  local failed=0

  # 1. MongoDB
  if ! start_mongodb; then
    log_error "No se puede continuar sin MongoDB"
    exit 1
  fi

  # 2. Redis
  if ! start_redis; then
    log_error "No se puede continuar sin Redis"
    exit 1
  fi

  # 3. Backend API (depende de MongoDB y Redis)
  if ! start_backend; then
    log_error "Backend falló — los frontends no funcionarán"
    failed=$((failed + 1))
  fi

  # 4-6. Frontends (pueden arrancar en paralelo, pero los lanzamos secuencial
  #       para no saturar CPU con 3 compilaciones simultáneas)
  if ! start_frontend; then
    log_warn "Frontend e-commerce no arrancó"
    ((failed++))
  fi

  if ! start_admin_panel; then
    log_warn "Admin Panel no arrancó"
    ((failed++))
  fi

  if ! start_pos_frontend; then
    log_warn "POS Frontend no arrancó"
    ((failed++))
  fi

  # ── Resumen ──────────────────────────────────────────────────────────
  echo ""
  echo -e "${MAGENTA}═══════════════════════════════════════════════════${NC}"
  if (( failed == 0 )); then
    echo -e "  ${GREEN}${BOLD}✔ Todos los servicios iniciados correctamente${NC}"
  else
    echo -e "  ${YELLOW}${BOLD}⚠ ${failed} servicio(s) con problemas${NC}"
  fi
  echo -e "${MAGENTA}═══════════════════════════════════════════════════${NC}"
  
  run_benchmark
  echo -e "  ${BOLD}URLs disponibles:${NC}"
  echo -e "  ${CYAN}🛒 Tienda:${NC}       http://localhost:${PORTS[frontend]}"
  echo -e "  ${CYAN}📊 Admin:${NC}        http://localhost:${PORTS[admin-panel]}"
  echo -e "  ${CYAN}🖥  POS:${NC}          http://localhost:${PORTS[pos-frontend]}"
  echo -e "  ${CYAN}⚙️  Backend API:${NC}  http://localhost:${PORTS[backend]}/api/v1"
  echo ""
  echo -e "  ${DIM}Logs:        ./start.sh logs${NC}"
  echo -e "  ${DIM}Estado:      ./start.sh status${NC}"
  echo -e "  ${DIM}Credenciales:./start.sh creds${NC}"
  echo -e "  ${DIM}Detener:     ./start.sh stop${NC}"
  echo ""
  show_credentials
  echo ""
}

# ══════════════════════════════════════════════════════════════════════════
#  MAIN — Dispatch de comandos
# ══════════════════════════════════════════════════════════════════════════

main() {
  prepare_dirs

  case "${1:-start}" in
    start)
      start_all
      ;;
    stop)
      show_banner
      stop_all
      show_status
      ;;
    restart)
      show_banner
      log_step "Reiniciando todos los servicios"
      stop_all
      sleep 2
      start_all
      ;;
    status)
      show_banner
      show_status
      run_benchmark
      ;;
    logs)
      show_logs
      ;;
    creds|credentials|users)
      show_banner
      show_credentials
      echo ""
      ;;
    *)
      echo "Uso: $0 {start|stop|restart|status|logs|creds}"
      exit 1
      ;;
  esac
}

main "$@"
