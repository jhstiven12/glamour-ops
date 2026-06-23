#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  GLAMOUR — Script de inicio orquestado v3 (Docker Compose)
#
#  Levanta TODO el stack con docker compose:
#    mongo, redis, meilisearch, loki, grafana, asynqmon,
#    glamour-api, glamour-pos, storefront, admin-panel, pos-frontend
#
#  Uso:
#    ./start.sh                       Inicia todos los servicios (build prod)
#    ./start.sh dev                   Modo desarrollo (hot reload)
#    ./start.sh stop                  Detiene todos los servicios
#    ./start.sh restart               Reinicia todo
#    ./start.sh status                Muestra estado de cada servicio + health
#    ./start.sh logs                  tail -f de TODOS los servicios
#    ./start.sh logs <servicio>       tail -f de un servicio
#    ./start.sh health                Health check rápido
#    ./start.sh creds                 Credenciales de prueba por rol
#    ./start.sh build                 Reconstruye imágenes (sin cache con --no-cache)
#
#  Requisitos: bash ≥4, docker, docker compose v2, curl, python3
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail

# ── Configuración ──────────────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOG_DIR="${PROJECT_DIR}/logs/startup"
ORCHESTRATOR_LOG="${LOG_DIR}/orchestrator.log"
ORCH_RETENTION=5

cd "$PROJECT_DIR"

# Mapa servicio compose → nombre contenedor (para logs y status)
declare -A COMPOSE_SVC=(
  [mongo]=glamour-mongo
  [redis]=glamour-redis
  [meilisearch]=glamour-meili
  [loki]=glamour-loki
  [grafana]=glamour-grafana
  [asynqmon]=glamour-asynqmon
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
  [orchestrator]=orch
  [orch]=orch
)

# Puertos para health checks HTTP
declare -A PORTS=(
  [mongo]=27017
  [redis]=6379
  [meilisearch]=7700
  [loki]=3100
  [grafana]=3050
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
  echo -e "  ${C_CYAN}sys.init // GLAMOUR CORE SYSTEM v3 (Docker Compose)${N}"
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

  step "Construyendo imágenes $([[ "${DEV_MODE:-0}" == 1 ]] && echo '(dev)'  || echo '(prod)')"
  if dc build --quiet 2>&1 | tail -5; then
    ok "Imágenes construidas"
  else
    fail "Error construyendo imágenes"
    fail "  → revisa el output de: dc build"
    return 1
  fi

  step "Levantando stack completo"
  info "docker compose up -d..."
  if ! dc up -d 2>&1; then
    fail "docker compose up falló"
    return 1
  fi

  step "Esperando health checks (puede tardar 30-60s)"
  local checks=(
    "loki        http://localhost:${PORTS[loki]}/ready        60"
    "grafana     http://localhost:${PORTS[grafana]}/api/health 60"
    "meilisearch http://localhost:${PORTS[meilisearch]}/health 30"
    "api         http://localhost:${PORTS[api]}/health       30"
    "pos         http://localhost:${PORTS[pos]}/health        30"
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
  echo -e "  ${C_CYAN}⚙️  API:${N}         http://localhost:${PORTS[api]}/api/v1"
  echo -e "  ${C_CYAN}🔍 Búsqueda:${N}    http://localhost:${PORTS[meilisearch]}"
  echo -e "  ${C_CYAN}📈 Grafana:${N}     http://localhost:${PORTS[grafana]}"
  echo ""
  echo -e "  ${D}./start.sh status | logs <svc> | health | creds | stop | restart | build${N}"
  echo ""

  orch_log ok lifecycle "stack started, failed=${failed}"
}

# ══════════════════════════════════════════════════════════════════════════
#  STOP
# ══════════════════════════════════════════════════════════════════════════

stop_all() {
  step "Deteniendo todos los servicios"
  info "docker compose down..."
  if dc down --remove-orphans 2>&1; then
    ok "Stack detenido"
  else
    fail "docker compose down falló"
  fi
  orch_log info lifecycle "stack stopped"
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
    [loki]="Loki 3.5"
    [grafana]="Grafana 11"
    [asynqmon]="Asynqmon"
    [api]="Go (Fiber v2)"
    [pos]="Go (Fiber v2)"
    [storefront]="Next.js 15"
    [admin]="React (Vite)"
    [pos-frontend]="React (Vite)"
  )

  local svc_order=(mongo redis meilisearch loki grafana asynqmon api pos storefront admin pos-frontend)

  for svc in "${svc_order[@]}"; do
    local container="${COMPOSE_SVC[$svc]}"
    local port="${PORTS[$svc]:-—}"
    local tech="${TECH[$svc]:-—}"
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
  echo -e "  ${C_GRAY}Backend API:   ${C_CYAN}http://localhost:${PORTS[api]}/health${N}"
  echo -e "  ${C_GRAY}Grafana:       ${C_CYAN}http://localhost:${PORTS[grafana]}${N}"
  echo -e "  ${C_GRAY}Loki:          ${C_CYAN}http://localhost:${PORTS[loki]}/ready${N}"
  echo -e "  ${C_GRAY}Meilisearch:   ${C_CYAN}http://localhost:${PORTS[meilisearch]}/health${N}"
  echo -e "  ${C_GRAY}Asynqmon:      ${C_CYAN}http://localhost:8080${N}"

  echo ""
  echo -e "  ${D}Logs: ./start.sh logs <servicio>  (api, pos, storefront, admin, pos-frontend, ...)${N}"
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
    [loki]="http://localhost:${PORTS[loki]}/ready"
    [grafana]="http://localhost:${PORTS[grafana]}/api/health"
    [api]="http://localhost:${PORTS[api]}/health"
    [pos]="http://localhost:${PORTS[pos]}/health"
    [storefront]="http://localhost:${PORTS[storefront]}"
    [admin]="http://localhost:${PORTS[admin]}"
    [pos-frontend]="http://localhost:${PORTS[pos-frontend]}"
  )

  for svc in mongo redis meilisearch loki grafana api pos storefront admin pos-frontend; do
    local url="${HEALTH_URLS[$svc]}"
    local port="${PORTS[$svc]:-—}"
    local stat_str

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
  local cajero_user cajero_pin cajero_app_pwd
  local client_user client_email client_pwd
  admin_user=$(_load_secret ADMIN_USERNAME); admin_email=$(_load_secret ADMIN_EMAIL); admin_pwd=$(_load_secret ADMIN_PASSWORD)
  cajero_user=$(_load_secret CAJERO_USERNAME); cajero_pin=$(_load_secret CAJERO_PIN); cajero_app_pwd=$(_load_secret CAJERO1_APP_PASSWORD)
  client_user=$(_load_secret CLIENTE_USERNAME); client_email=$(_load_secret CLIENTE_EMAIL); client_pwd=$(_load_secret CLIENTE_PASSWORD)

  printf "  ${B}%-9s %-14s %-26s %-44s %s${N}\n" "ROL" "USUARIO" "EMAIL" "CONTRASEÑA / PIN" "ENTRADA"
  printf "  ${D}%-9s %-14s %-26s %-44s %s${N}\n" "─────────" "──────────────" "──────────────────────────" "────────────────────────────────────────────" "──────────────────────"

  printf "  %-9s ${C_CYAN}%-14s${N} ${C_CYAN}%-26s${N} ${C_YELLOW}%-44s${N} ${C_MAGENTA}%-22s${N}\n" \
    "admin" "${admin_user:-—}" "${admin_email:-—}" "${admin_pwd:-—}" "http://localhost:${PORTS[admin]}"
  printf "  %-9s ${C_GRAY}%-14s${N} ${C_GRAY}%-26s${N} ${C_GRAY}%-44s${N} ${C_MAGENTA}%-22s${N}\n" \
    "operator" "(no seed)" "crear en Authentik" "asignar grupo: operator" "http://localhost:${PORTS[admin]}"
  printf "  %-9s ${C_CYAN}%-14s${N} ${C_CYAN}%-26s${N} ${C_YELLOW}PIN: %-39s${N} ${C_MAGENTA}%-22s${N}\n" \
    "cashier" "${cajero_user:-—}" "${cajero_user:-—}@glamour.test" "${cajero_pin:-—}" "http://localhost:${PORTS[pos-frontend]}"
  printf "  %-9s ${C_CYAN}%-14s${N} ${C_CYAN}%-26s${N} ${C_YELLOW}%-44s${N} ${C_MAGENTA}%-22s${N}\n" \
    "client" "${client_user:-—}" "${client_email:-—}" "${client_pwd:-—}" "http://localhost:${PORTS[storefront]}"

  echo ""
  echo -e "  ${D}Notas:${N}"
  echo -e "  ${C_GRAY}  · admin/client se autentican con OIDC (Authentik).${N}"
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
    *)
      echo "Uso: $0 {start|dev|stop|restart [dev]|status|health|logs [svc]|creds|build [--no-cache]}"
      exit 1 ;;
  esac
}

main "$@"