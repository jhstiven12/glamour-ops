#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  GLAMOUR — orchestrated startup script v4 (Docker Compose + native Mongo)
#
#  The DATABASE (MongoDB) is NOT containerized: it runs as a native Linux
#  service managed by systemd (`mongod.service`). start.sh prepares it
#  (config + replica set rs0 + health) and then brings up the rest of the stack with
#  docker compose:
#    Native (systemd): mongo
#    Docker:           redis, meilisearch, asynqmon, mailpit, wompi-mock, mercadopago-mock,
#                      gateway (Kong, separate compose),
#                      glamour-api, glamour-pos, storefront, admin-panel,
#                      pos-frontend
#  The containers reach Mongo via host.docker.internal:27017.
#
#  Usage:
#    ./start.sh                       Starts every service (prod build)
#    ./start.sh dev                   Development mode (hot reload)
#    ./start.sh stop                  Stops the Docker stack (Mongo stays up)
#    ./start.sh restart               Restarts everything
#    ./start.sh status                Shows the status of each service + health
#    ./start.sh logs                  tail -f of ALL the Docker services
#    ./start.sh logs <service>        tail -f of one service (incl. mongo)
#    ./start.sh health                Quick health check
#    ./start.sh creds                 Test credentials per role
#    ./start.sh build                 Rebuilds images (without cache with --no-cache)
#    ./start.sh db                    Prepares/checks only the native MongoDB
#
#  The GATEWAY (Kong, :8000) has been the entry point of the three frontends since
#  the 2026-09-09 migration: the panels have it as the target of the vite
#  proxy and the store in its .env.local. That is why startup waits for it to answer
#  and aborts if it does not; 6010/6001 stay open, but they are only useful for
#  debugging now. To start without it (plain backend work):
#  GATEWAY_OPTIONAL=1 ./start.sh — the frontends will have no API.
#
#  Requirements: bash ≥4, docker, docker compose v2, curl, python3,
#                mongod + mongosh (mongodb-org package), systemd, sudo
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail

# ── Configuration ──────────────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOG_DIR="${PROJECT_DIR}/logs/startup"
ORCHESTRATOR_LOG="${LOG_DIR}/orchestrator.log"
ORCH_RETENTION=5

cd "$PROJECT_DIR"

# ── Native MongoDB (NOT containerized) ──────────────────────────────────────
# Mongo runs as a Linux service (systemd). start.sh guarantees config +
# replica set + startup before bringing up the Docker stack.
MONGO_SERVICE="mongod"                 # systemd unit
MONGO_PORT=27017
MONGO_RS="rs0"                         # single-node replica set (transactions)
MONGO_CONF="/etc/mongod.conf"
MONGO_LOG="/var/log/mongodb/mongod.log"

# Map compose service → container name (for logs and status).
# Mongo is NOT here: it is native and managed separately.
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

# Map friendly name → compose service (for `logs <name>`)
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

# Ports for HTTP health checks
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

# Colors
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
    fail "Required command not found: ${B}$1${N}"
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
      fail "${label} did not answer (${url} → HTTP ${code}) after ${timeout}s"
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

# The observability stack (Vector + OpenSearch + Prometheus + Data Prepper)
# lives in its own compose because it has a different lifecycle: it can be
# restarted without touching the store, and it starts much more slowly (JVM).
dco() {
  docker compose -f "${SCRIPT_DIR}/observability/docker-compose.yml" "$@"
}

# Kong lives in its own compose, but it is NO LONGER optional: since the migration
# of the frontends (2026-09-09) all three talk to the API through :8000 —vite
# proxy in the two panels, .env.local in the store—, so without the gateway the
# three UIs have no API. The direct ports (6010/6001) stay open,
# but only for debugging by hand.
dcg() {
  docker compose -f "${SCRIPT_DIR}/gateway/docker-compose.yml" "$@"
}

# Gateway logs: it is not in the main compose, and its service there is called
# `kong` (the container is glamour-kong). Without this, `logs gateway` tried
# `docker compose logs gateway` against the store's compose and failed.
gateway_logs() {
  dcg logs -f --tail=50 kong
}

# Checks whether a container is running + healthy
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

# ── Native MongoDB (systemd) ─────────────────────────────────────────────────
# Runs a command with privileges: directly if we are already root, via sudo otherwise.
sudo_run() {
  if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
    "$@"
  else
    sudo "$@"
  fi
}

# Local mongosh (to the host port). Quiet, returns the exit code of the eval.
mongo_eval() {
  mongosh --quiet --port "$MONGO_PORT" --eval "$1" "${@:2}"
}

mongo_service_active() { systemctl is-active --quiet "$MONGO_SERVICE"; }

# Does the daemon accept connections on the port?
mongo_ping() {
  mongo_eval 'db.adminCommand("ping").ok' &>/dev/null
}

# Waits for Mongo to accept connections.
wait_mongo() {
  local timeout=${1:-30} elapsed=0
  while ! mongo_ping; do
    if (( elapsed >= timeout )); then
      fail "MongoDB did not answer within ${timeout}s (port ${MONGO_PORT})"
      return 1
    fi
    sleep 1; elapsed=$((elapsed + 1))
  done
  return 0
}

# Makes sure /etc/mongod.conf has replSet rs0 and a bind reachable from Docker.
# Idempotent: it only writes (and asks for a restart) if something is missing. Makes a .bak backup.
# Returns 0 = no changes, 1 = config modified (restart required).
ensure_mongo_config() {
  if [[ ! -f "$MONGO_CONF" ]]; then
    warn "${MONGO_CONF} does not exist; config adjustment skipped (the daemon defaults apply)"
    return 0
  fi

  local need_replset=1 need_bind=1
  grep -qE "^\s*replSetName:\s*${MONGO_RS}\b" "$MONGO_CONF" && need_replset=0
  # the bind is correct if it listens on every interface (0.0.0.0 or bindIpAll)
  grep -qE '^\s*bindIp:\s*0\.0\.0\.0' "$MONGO_CONF" && need_bind=0
  grep -qE '^\s*bindIpAll:\s*true'    "$MONGO_CONF" && need_bind=0

  if (( need_replset == 0 && need_bind == 0 )); then
    return 0
  fi

  step "Adjusting ${MONGO_CONF} (replica set + bind for Docker)"
  local tmp backup
  tmp=$(mktemp)
  cp "$MONGO_CONF" "$tmp"

  if (( need_bind )); then
    # Mongo must listen on the Docker bridge interface so that the
    # containers reach it via host.docker.internal. 0.0.0.0 = local dev only
    # (same exposure the container had with the published port).
    sed -i -E 's/^(\s*bindIp:\s*).*/\10.0.0.0/' "$tmp"
    info "bindIp → 0.0.0.0 (reachable from containers)"
  fi

  if (( need_replset )); then
    # Top-level replication block. The template's '#replication:' is
    # commented out, so we append a real one at the end (valid YAML).
    printf '\n# Added by start.sh: single-node replica set for transactions\nreplication:\n  replSetName: %s\n' "$MONGO_RS" >> "$tmp"
    info "replication.replSetName → ${MONGO_RS}"
  fi

  backup="${MONGO_CONF}.bak.$(date '+%Y%m%d-%H%M%S')"
  sudo_run cp "$MONGO_CONF" "$backup"
  sudo_run cp "$tmp" "$MONGO_CONF"
  rm -f "$tmp"
  ok "Config updated (backup: ${backup})"
  return 1
}

# Starts/enables mongod; restarts it if the config changed.
ensure_mongo_running() {
  local config_changed=$1
  if mongo_service_active; then
    if (( config_changed )); then
      info "Restarting ${MONGO_SERVICE} (config modified)..."
      sudo_run systemctl restart "$MONGO_SERVICE"
    else
      ok "${MONGO_SERVICE} is already active"
    fi
  else
    info "Starting ${MONGO_SERVICE}..."
    sudo_run systemctl start "$MONGO_SERVICE"
  fi
  # So that it survives reboots of the machine.
  systemctl is-enabled --quiet "$MONGO_SERVICE" 2>/dev/null || sudo_run systemctl enable "$MONGO_SERVICE" &>/dev/null || true

  if ! wait_mongo 30; then
    fail "MongoDB did not become available. Check: sudo journalctl -u ${MONGO_SERVICE} -n 50"
    return 1
  fi
  ok "MongoDB listening on localhost:${MONGO_PORT}"
}

# Initializes the rs0 replica set if it is not configured yet.
ensure_mongo_replset() {
  # rs.status().ok == 1 → already initialized and with a member.
  if mongo_eval 'quit(rs.status().ok === 1 ? 0 : 1)' &>/dev/null; then
    ok "Replica set ${MONGO_RS} already initialized"
    return 0
  fi
  info "Initializing replica set ${MONGO_RS} (single node)..."
  if ! mongo_eval "rs.initiate({_id:'${MONGO_RS}',members:[{_id:0,host:'127.0.0.1:${MONGO_PORT}'}]})" &>/dev/null; then
    warn "rs.initiate failed (replication not enabled in ${MONGO_CONF}?)"
    warn "The app will run in standalone mode (no atomic transactions)"
    return 0
  fi
  # Wait for the node to become PRIMARY.
  local i
  for i in $(seq 1 30); do
    if mongo_eval 'quit(db.hello().isWritablePrimary ? 0 : 1)' &>/dev/null; then
      ok "Replica set ${MONGO_RS} ready (PRIMARY node)"
      return 0
    fi
    sleep 1
  done
  warn "The replica set was initiated but did not reach PRIMARY state in time"
}

# Orchestrates the whole native Mongo preparation.
ensure_mongo() {
  step "Preparing MongoDB (native Linux service, NOT containerized)"
  require_cmd mongosh
  require_cmd systemctl

  if ! command -v mongod &>/dev/null && ! systemctl list-unit-files "${MONGO_SERVICE}.service" &>/dev/null; then
    fail "MongoDB is not installed as a native service"
    fail "  → install the mongodb-org package and enable ${MONGO_SERVICE}.service"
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
  echo -e "  ${C_CYAN}sys.init // GLAMOUR CORE SYSTEM v4 (Docker + native Mongo)${N}"
  if [[ "${DEV_MODE:-0}" == 1 ]]; then
    echo -e "  ${C_YELLOW}MODE: DEVELOPMENT (hot reload)${N}"
  else
    echo -e "  ${C_GREEN}MODE: PRODUCTION (build)${N}"
  fi
  echo -e "  ${C_GRAY}path: ${PROJECT_DIR}${N}"
  echo -e "  ${C_GRAY}time: $(date '+%Y-%m-%d %H:%M:%S')${N}\n"
}

# ══════════════════════════════════════════════════════════════════════════
#  START
# ══════════════════════════════════════════════════════════════════════════

start_all() {
  show_banner
  prepare_dirs
  rotate_orchestrator_log

  step "Checking dependencies"
  require_cmd docker
  require_cmd curl
  require_cmd python3

  if ! docker compose version &>/dev/null; then
    fail "docker compose v2 not available"
    fail "  → install: sudo dnf install docker-compose-plugin"
    exit 1
  fi
  ok "Docker + Compose v2 detected"

  step "Checking .env"
  if [[ ! -f "${PROJECT_DIR}/glamour-go/.env" ]]; then
    fail "glamour-go/.env not found"
    info "Copying from .env.example..."
    cp "${PROJECT_DIR}/glamour-go/.env.example" "${PROJECT_DIR}/glamour-go/.env" 2>/dev/null || true
    warn "A default .env was created — check the credentials"
  else
    ok ".env detected"
  fi

  # Mongo is native (systemd): it must be ready BEFORE bringing up the stack,
  # because the backends no longer wait for the container (we removed depends_on).
  if ! ensure_mongo; then
    fail "Could not prepare the native MongoDB — aborting"
    return 1
  fi

  step "Building images $([[ "${DEV_MODE:-0}" == 1 ]] && echo '(dev)'  || echo '(prod)')"
  if dc build --quiet 2>&1 | tail -5; then
    ok "Images built"
  else
    fail "Error building images"
    fail "  → check the output of: dc build"
    return 1
  fi

  step "Bringing up the observability stack"
  info "docker compose -f observability/docker-compose.yml up -d..."
  if dco up -d 2>&1; then
    ok "Observability up"
  else
    # Not fatal: the store works without observability (the OTel sink and the
    # tracer stay as noop if there is no backend to export to).
    warn "observability did not come up — the stack continues without telemetry"
  fi

  step "Bringing up the full stack"
  info "docker compose up -d..."
  if ! dc up -d 2>&1; then
    fail "docker compose up failed"
    return 1
  fi

  # It goes AFTER `dc up -d` on purpose: Kong's compose declares
  # `glamour_default` as an external network and the main stack is the one that creates it.
  # Moving it earlier breaks the first start on a clean machine (and pre-creating the
  # network by hand makes compose complain about the labels later).
  step "Bringing up the gateway (Kong)"
  info "docker compose -f gateway/docker-compose.yml up -d..."
  if dcg up -d 2>&1 && wait_http "http://localhost:8100/status" 40 "gateway"; then
    ok "Gateway up → http://localhost:${PORTS[gateway]}"
  elif [[ "${GATEWAY_OPTIONAL:-0}" == 1 ]]; then
    warn "gateway did not come up — GATEWAY_OPTIONAL=1: continuing, but the frontends have no API"
  else
    # This used to be a warn ("the stack continues through the direct ports"): it
    # stopped being true when the frontends were migrated to the gateway.
    fail "The gateway did not come up and the three frontends depend on it (:8000)"
    fail "  → logs:  docker compose -f ops/gateway/docker-compose.yml logs kong"
    fail "  → usual cause: invalid kong.yml (the container stays unhealthy)"
    fail "  → start anyway: GATEWAY_OPTIONAL=1 ./start.sh"
    return 1
  fi

  step "Waiting for health checks (may take 30-60s)"
  local checks=(
    "observability http://localhost:${PORTS[observability]}/api/status  90"
    "meilisearch http://localhost:${PORTS[meilisearch]}/health 30"
    # Mailpit is the dev mailbox: if it is missing, transactional e-mails are
    # silently lost (the mailer does not blow up, it just does not deliver).
    "mailpit     http://localhost:${PORTS[mailpit]}/livez     20"
    "mercadopago-mock http://localhost:${PORTS[mercadopago-mock]}/health 20"
    "api         http://localhost:${PORTS[api]}/health       30"
    "pos         http://localhost:${PORTS[pos]}/health        30"
    # The same two backends, but through the frontends' entry point. If the
    # direct one answers and the gateway one does not, the fault is in the routes of
    # kong.yml, not in Go.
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
    info "Waiting for ${name}..."
    if wait_http "$url" "$timeout" "$name" 2>/dev/null; then
      ok "${name} ready → ${url}"
    else
      warn "${name} did not answer within ${timeout}s"
      ((failed++))
    fi
  done

  # ── Summary ──────────────────────────────────────────────────────────
  echo ""; echo -e "${C_MAGENTA}═══════════════════════════════════════════════════${N}"
  if (( failed == 0 )); then
    echo -e "  ${C_GREEN}${B}✔ All services started successfully${N}"
  else
    echo -e "  ${C_YELLOW}${B}⚠ ${failed} service(s) with problems${N}"
    info "Check: ./start.sh logs <service>"
  fi
  echo -e "${C_MAGENTA}═══════════════════════════════════════════════════${N}"

  echo -e "  ${B}URLs:${N}"
  echo -e "  ${C_CYAN}🛒 Store:${N}       http://localhost:${PORTS[storefront]}"
  echo -e "  ${C_CYAN}📊 Admin:${N}       http://localhost:${PORTS[admin]}"
  echo -e "  ${C_CYAN}🖥  POS:${N}         http://localhost:${PORTS[pos-frontend]}"
  echo -e "  ${C_CYAN}⚙️  API:${N}         http://localhost:${PORTS[gateway]}/api/v1 ${D}(through the gateway · direct :${PORTS[api]} for debugging)${N}"
  echo -e "  ${C_CYAN}🔍 Search:${N}      http://localhost:${PORTS[meilisearch]}"
  echo -e "  ${C_CYAN}📈 Observability:${N} http://localhost:${PORTS[observability]}"
  echo -e "  ${C_CYAN}📧 Mail (mock):${N}    http://localhost:${PORTS[mailpit]} ${D}(Mailpit · SMTP :1025)${N}"
  echo -e "  ${C_CYAN}🚪 Gateway:${N}     http://localhost:${PORTS[gateway]} ${D}(Kong · entry point of the 3 frontends)${N}"
  echo -e "  ${C_CYAN}🗄  MongoDB:${N}     mongodb://localhost:${MONGO_PORT} ${D}(native, systemd)${N}"
  echo ""
  echo -e "  ${D}./start.sh status | logs <svc> | health | creds | stop | restart | build${N}"
  echo ""

  orch_log ok lifecycle "stack started, failed=${failed}"
}

# ══════════════════════════════════════════════════════════════════════════
#  STOP
# ══════════════════════════════════════════════════════════════════════════

stop_all() {
  step "Stopping the Docker stack"
  info "docker compose down..."
  if dc down --remove-orphans 2>&1; then
    ok "Docker stack stopped"
  else
    fail "docker compose down failed"
  fi
  info "stopping the gateway..."
  if dcg down --remove-orphans 2>&1; then
    ok "Gateway stopped"
  else
    warn "could not stop the gateway"
  fi
  info "stopping observability..."
  if dco down --remove-orphans 2>&1; then
    ok "Observability stopped"
  else
    warn "could not stop observability"
  fi
  # MongoDB is a Linux service, it is NOT stopped with the stack. It stays active
  # so that data availability is not lost nor other consumers interrupted.
  if mongo_service_active; then
    info "MongoDB (native) stays active — stop it separately with: sudo systemctl stop ${MONGO_SERVICE}"
  fi
  orch_log info lifecycle "docker stack stopped (native mongo left running)"
}

# ══════════════════════════════════════════════════════════════════════════
#  STATUS
# ══════════════════════════════════════════════════════════════════════════

show_status() {
  echo ""
  printf "  ${B}%-16s %-7s %-20s %-12s %-10s %s${N}\n" \
    "SERVICE" "PORT" "CONTAINER" "TECHNOLOGY" "STATUS" "HEALTH"
  printf "  ${D}%-16s %-7s %-20s %-12s %-10s %s${N}\n" \
    "────────────────" "───────" "────────────────────" "────────────" "──────────" "──────────"

  declare -A TECH=(
    [mongo]="MongoDB 7"
    [redis]="Redis 7"
    [meilisearch]="Meilisearch"
    [observability]="Observability (Vector + OpenSearch)"
    [gateway]="Kong 3.9 (gateway)"
    [asynqmon]="Asynqmon"
    [mailpit]="Mailpit (mail mock)"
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

    # Mongo is not a container: we report it as a native systemd service.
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
  echo -e "  ${C_PINK}>> ${B}ACCESS LINKS${N}"
  echo -e "  ${C_GRAY}Storefront:    ${C_CYAN}http://localhost:${PORTS[storefront]}${N}"
  echo -e "  ${C_GRAY}Admin Panel:   ${C_CYAN}http://localhost:${PORTS[admin]}${N}"
  echo -e "  ${C_GRAY}POS Frontend:  ${C_CYAN}http://localhost:${PORTS[pos-frontend]}${N}"
  echo -e "  ${C_GRAY}Backend API:   ${C_CYAN}http://localhost:${PORTS[gateway]}/health ${D}· direct :${PORTS[api]}/health (debugging)${N}"
  echo -e "  ${C_GRAY}Observability: ${C_CYAN}http://localhost:${PORTS[observability]}${N}"
  echo -e "  ${C_GRAY}Gateway (Kong):${C_CYAN} http://localhost:${PORTS[gateway]} ${D}· metrics :8100/metrics · used by the 3 frontends${N}"
  echo -e "  ${C_GRAY}Meilisearch:   ${C_CYAN}http://localhost:${PORTS[meilisearch]}/health${N}"
  echo -e "  ${C_GRAY}Asynqmon:      ${C_CYAN}http://localhost:8081${N}"
  echo -e "  ${C_GRAY}Mailpit:       ${C_CYAN}http://localhost:${PORTS[mailpit]} ${D}· SMTP localhost:1025 (all dev mail lands here)${N}"
  echo -e "  ${C_GRAY}Mercado Pago:  ${C_CYAN}http://localhost:${PORTS[mercadopago-mock]}/checkout ${D}· Checkout Pro mock${N}"
  echo -e "  ${C_GRAY}MongoDB:       ${C_CYAN}mongodb://localhost:${MONGO_PORT} ${D}(native · systemd:${MONGO_SERVICE})${N}"

  echo ""
  echo -e "  ${D}Logs: ./start.sh logs <service>  (api, pos, mercadopago, storefront, admin, ...)${N}"
  echo -e "  ${D}Mode: $([[ "${DEV_MODE:-0}" == 1 ]] && echo 'development' || echo 'production')${N}"
}

# ══════════════════════════════════════════════════════════════════════════
#  HEALTH — checks every HTTP endpoint
# ══════════════════════════════════════════════════════════════════════════

run_health() {
  echo ""
  printf "  ${B}%-16s %-7s %-30s %s${N}\n" "SERVICE" "PORT" "URL" "STATUS"
  printf "  ${D}%-16s %-7s %-30s %s${N}\n" "────────────────" "───────" "──────────────────────────────" "──────────"

  declare -A HEALTH_URLS=(
    [mongo]=""
    [redis]=""
    [meilisearch]="http://localhost:${PORTS[meilisearch]}/health"
    [observability]="http://localhost:${PORTS[observability]}/api/status"
    [gateway]="http://localhost:8100/status"
    # A live gateway does not mean it routes: these two rows walk the same
    # path as the frontends (catch-all /api/v1 and the /pos prefix).
    [gateway:api]="http://localhost:${PORTS[gateway]}/health"
    [gateway:pos]="http://localhost:${PORTS[gateway]}/pos/health"
    # Mailpit: /livez answers 200 as soon as the mailbox accepts SMTP.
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

    # Mongo: native service, checked with mongosh (it is not a container).
    if [[ "$svc" == "mongo" ]]; then
      if mongo_ping; then
        stat_str="${C_GREEN}✓ ping ok${N}"
      elif mongo_service_active; then
        stat_str="${C_YELLOW}⚠ active, not answering${N}"
      else
        stat_str="${C_RED}✗ down${N}"
      fi
      printf "  %-16s %-7s %-30s %b\n" "$svc" "$port" "(systemd:${MONGO_SERVICE})" "$stat_str"
      continue
    fi

    if [[ -z "$url" ]]; then
      # No HTTP endpoint — check by container state
      local container="${COMPOSE_SVC[$svc]}"
      if container_healthy "$container"; then
        stat_str="${C_GREEN}✓ healthy${N}"
      elif container_running "$container"; then
        stat_str="${C_YELLOW}⚠ running${N}"
      else
        stat_str="${C_RED}✗ down${N}"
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
    info "Showing the logs of every service (Ctrl+C to exit)"
    echo ""
    dc logs -f --tail=50
    return
  fi

  # Resolve alias → compose service
  local svc
  if [[ -n "${LOG_ALIASES[$target]:-}" ]]; then
    svc="${LOG_ALIASES[$target]}"
  else
    svc="$target"
  fi

  if [[ "$svc" == "orch" ]]; then
    if [[ -f "$ORCHESTRATOR_LOG" ]]; then
      info "Showing $ORCHESTRATOR_LOG (Ctrl+C to exit)"
      tail -f "$ORCHESTRATOR_LOG"
    else
      fail "The orchestrator log does not exist: $ORCHESTRATOR_LOG"
      exit 1
    fi
    return
  fi

  # Mongo: native service. Its logs go to systemd/journal or to the log file.
  if [[ "$svc" == "mongo" ]]; then
    info "Showing the native MongoDB logs (Ctrl+C to exit)"
    echo ""
    if systemctl list-unit-files "${MONGO_SERVICE}.service" &>/dev/null; then
      sudo_run journalctl -u "$MONGO_SERVICE" -f -n 50
    elif [[ -f "$MONGO_LOG" ]]; then
      sudo_run tail -f -n 50 "$MONGO_LOG"
    else
      fail "No Mongo logs found (neither journal nor ${MONGO_LOG})"
      exit 1
    fi
    return
  fi

  # The gateway is in ops/gateway/docker-compose.yml, with the `kong` service.
  if [[ "$svc" == "gateway" ]]; then
    info "Showing the gateway (Kong) logs (Ctrl+C to exit)"
    echo ""
    gateway_logs
    return
  fi

  if [[ -z "${COMPOSE_SVC[$svc]:-}" ]]; then
    fail "Unknown service: $svc"
    info "Available: ${!COMPOSE_SVC[*]} (aliases: ${!LOG_ALIASES[*]})"
    exit 1
  fi

  info "Showing the logs of $svc (Ctrl+C to exit)"
  echo ""
  dc logs -f --tail=50 "$svc"
}

# ══════════════════════════════════════════════════════════════════════════
#  TEST CREDENTIALS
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
  echo -e "\n  ${C_PINK}>> ${B}TEST CREDENTIALS PER ROLE${N}"

  if [[ ! -f "$secrets_file" ]]; then
    echo -e "  ${C_YELLOW}${secrets_file} not found.${N}"
    echo -e "  ${C_GRAY}Generate users with: ${C_CYAN}cd auth-poc && python3 bootstrap.py${N}"
    return 0
  fi

  local admin_user admin_email admin_pwd
  local oper_user oper_email oper_pwd
  local cashier_user cashier_pin cashier_app_pwd
  local client_user client_email client_pwd
  admin_user=$(_load_secret ADMIN_USERNAME); admin_email=$(_load_secret ADMIN_EMAIL); admin_pwd=$(_load_secret ADMIN_PASSWORD)
  oper_user=$(_load_secret OPERADOR_USERNAME); oper_email=$(_load_secret OPERADOR_EMAIL); oper_pwd=$(_load_secret OPERADOR_PASSWORD)
  cashier_user=$(_load_secret CAJERO_USERNAME); cashier_pin=$(_load_secret CAJERO_PIN); cashier_app_pwd=$(_load_secret CAJERO1_APP_PASSWORD)
  client_user=$(_load_secret CLIENTE_USERNAME); client_email=$(_load_secret CLIENTE_EMAIL); client_pwd=$(_load_secret CLIENTE_PASSWORD)

  printf "  ${B}%-9s %-14s %-26s %-44s %s${N}\n" "ROLE" "USERNAME" "EMAIL" "PASSWORD / PIN" "ENTRY"
  printf "  ${D}%-9s %-14s %-26s %-44s %s${N}\n" "─────────" "──────────────" "──────────────────────────" "────────────────────────────────────────────" "──────────────────────"

  printf "  %-9s ${C_CYAN}%-14s${N} ${C_CYAN}%-26s${N} ${C_YELLOW}%-44s${N} ${C_MAGENTA}%-22s${N}\n" \
    "admin" "${admin_user:-—}" "${admin_email:-—}" "${admin_pwd:-—}" "http://localhost:${PORTS[admin]}"
  if [[ -n "$oper_user" ]]; then
    printf "  %-9s ${C_CYAN}%-14s${N} ${C_CYAN}%-26s${N} ${C_YELLOW}%-44s${N} ${C_MAGENTA}%-22s${N}\n" \
      "operator" "$oper_user" "${oper_email:-—}" "${oper_pwd:-—}" "http://localhost:${PORTS[admin]}"
  else
    # Secrets from before bootstrap.py seeded the operator: a credential that does
    # not exist is not made up; it says how to get it.
    printf "  %-9s ${C_GRAY}%-14s${N} ${C_GRAY}%-26s${N} ${C_GRAY}%-44s${N} ${C_MAGENTA}%-22s${N}\n" \
      "operator" "(not seeded)" "re-run the bootstrap" "cd auth-poc && python3 bootstrap.py" "http://localhost:${PORTS[admin]}"
  fi
  printf "  %-9s ${C_CYAN}%-14s${N} ${C_CYAN}%-26s${N} ${C_YELLOW}PIN: %-39s${N} ${C_MAGENTA}%-22s${N}\n" \
    "cashier" "${cashier_user:-—}" "${cashier_user:-—}@glamour.test" "${cashier_pin:-—}" "http://localhost:${PORTS[pos-frontend]}"
  printf "  %-9s ${C_CYAN}%-14s${N} ${C_CYAN}%-26s${N} ${C_YELLOW}%-44s${N} ${C_MAGENTA}%-22s${N}\n" \
    "client" "${client_user:-—}" "${client_email:-—}" "${client_pwd:-—}" "http://localhost:${PORTS[storefront]}"

  echo ""
  echo -e "  ${D}Notes:${N}"
  echo -e "  ${C_GRAY}  · admin/operator/client authenticate with OIDC (Authentik).${N}"
  echo -e "  ${C_GRAY}  · operator enters the SAME panel as admin, without the adminOnly items:${N}"
  echo -e "  ${C_GRAY}    sells, voids, opens any session and adjusts inventory.${N}"
  echo -e "  ${C_GRAY}  · cashier types a PIN in the POS; the backend translates it to the App Password.${N}"
  echo -e "  ${C_GRAY}  · Authentik admin: ${C_CYAN}http://localhost:9000/if/admin/${N}"
}

# ══════════════════════════════════════════════════════════════════════════
#  BUILD
# ══════════════════════════════════════════════════════════════════════════

build_all() {
  show_banner
  local no_cache=""
  [[ "${1:-}" == "--no-cache" ]] && no_cache="--no-cache"
  step "Rebuilding images $([[ -n "$no_cache" ]] && echo 'without cache' || echo 'with cache')"
  if dc build $no_cache 2>&1; then
    ok "Build completed"
  else
    fail "Build failed"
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
      step ">>> RESTARTING STACK <<<"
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
        ok "Native MongoDB ready on localhost:${MONGO_PORT} (replica set ${MONGO_RS})"
      else
        exit 1
      fi ;;
    *)
      echo "Usage: $0 {start|dev|stop|restart [dev]|status|health|logs [svc]|creds|build [--no-cache]|db}"
      exit 1 ;;
  esac
}

main "$@"