#!/usr/bin/env bash
# GLAMOUR — full startup without Docker (development).
#
#   ./ops/native.sh start | stop | status | logs [service]
#   ./ops/native.sh restart            # the whole stack
#   ./ops/native.sh restart <service>  # just one: api, pos, storefront, admin…
#   ./ops/native.sh help
#
# Automatic reload: the frontends (Next/Vite) reload by themselves; api and pos
# rebuild and restart by themselves when changes are saved in glamour-go (*.go,
# go.mod, .env). If it does not compile, the previous version keeps running and the
# error is in `logs <service>`. GO_RECARGA=0 goes back to `go run` without watching.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
GO_DIR="${PROJECT_DIR}/glamour-go"
PID_DIR="${NATIVE_RUNTIME_DIR:-${PROJECT_DIR}/logs/native}"
LOG_DIR="${PID_DIR}"
ENV_FILE="${GO_DIR}/.env"
MONGO_SERVICE="${MONGO_SERVICE:-mongod}"
# Authentik (OIDC IdP) has no reasonable native install: it runs with the
# auth-poc/ compose (postgres + redis + server + worker). AUTHENTIK=0 skips it.
AUTHENTIK="${AUTHENTIK:-1}"
AUTHENTIK_DIR="${PROJECT_DIR}/auth-poc"
AUTHENTIK_HEALTH_URL="http://127.0.0.1:9000/-/health/ready/"

mkdir -p "$PID_DIR"

log() { printf '[native] %s\n' "$*"; }
fail() { printf '[native][error] %s\n' "$*" >&2; }

sudo_run() {
  if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then "$@"; else sudo "$@"; fi
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || { fail "Required command not found: $1"; return 1; }
}

pid_file() { printf '%s/%s.pid' "$PID_DIR" "$1"; }
log_file() { printf '%s/%s.log' "$LOG_DIR" "$1"; }

# Process start time (field 22 of /proc/<pid>/stat). Together with the
# pid it identifies the process: after a machine reboot the pid may
# belong to another program and must not be taken as a running service.
process_start_time() {
  local stat
  stat=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
  stat=${stat##*) }
  set -- $stat
  printf '%s' "${20:-}"
}

read_pid() {
  local pid start_time
  [[ -f "$(pid_file "$1")" ]] || return 1
  read -r pid start_time <"$(pid_file "$1")" 2>/dev/null || true
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  if [[ -n "${start_time:-}" && -r "/proc/$pid/stat" && "$(process_start_time "$pid")" != "$start_time" ]]; then
    return 1
  fi
  printf '%s' "$pid"
}

running() {
  local pid
  pid=$(read_pid "$1") && kill -0 "$pid" 2>/dev/null
}

# Keeps the logs from growing without limit between starts: once over
# NATIVE_LOG_MAX_MB the tail of it is kept as a copy (.1), itself capped at
# that size, and a new one is started.
rotate_log() {
  local file limit
  file=$(log_file "$1")
  limit=$(( ${NATIVE_LOG_MAX_MB:-20} * 1024 * 1024 ))
  [[ -f "$file" ]] || return 0
  if (( $(stat -c %s "$file" 2>/dev/null || echo 0) > limit )); then
    tail -c "$(( limit > 0 ? limit : 1048576 ))" "$file" > "$file.1"
    rm -f "$file"
  fi
  return 0
}

launch() {
  local name=$1 dir=$2; shift 2
  if running "$name"; then log "$name is already running"; return 0; fi
  log "starting $name"
  rotate_log "$name"
  (cd "$dir" && exec setsid bash -c 'exec "$@"' bash "$@") >>"$(log_file "$name")" 2>&1 &
  local pid=$!
  printf '%s %s\n' "$pid" "$(process_start_time "$pid")" >"$(pid_file "$name")"
  sleep 1
  if ! running "$name"; then
    fail "$name exited; check $(log_file "$name")"
    return 1
  fi
}

stop_one() {
  local name=$1 pid
  if ! running "$name"; then rm -f "$(pid_file "$name")"; return 0; fi
  pid=$(read_pid "$name")
  log "stopping $name (pid $pid)"
  kill -- "-$pid" 2>/dev/null || kill "$pid" 2>/dev/null || true
  for _ in {1..20}; do running "$name" || break; sleep .25; done
  if running "$name"; then kill -9 -- "-$pid" 2>/dev/null || kill -9 "$pid" 2>/dev/null || true; fi
  rm -f "$(pid_file "$name")"
}

native_env() {
  local file key value
  if [[ -f "$ENV_FILE" ]]; then
    file=$(mktemp "$PID_DIR/env.XXXXXX") || return 1
    if ! python3 - "$ENV_FILE" >"$file" <<'PYENV'
import re
import shlex
import sys
from pathlib import Path

for number, line in enumerate(Path(sys.argv[1]).read_text().splitlines(), 1):
    line = line.strip()
    if not line or line.startswith('#'):
        continue
    if line.startswith('export '):
        line = line[7:].lstrip()
    key, separator, value = line.partition('=')
    key = key.strip()
    if not separator or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key):
        sys.exit(f'invalid .env at line {number}')
    value = value.strip()
    if value.startswith(('"', "'")):
        try:
            parts = shlex.split(value, comments=True)
        except ValueError:
            sys.exit(f'invalid .env at line {number}')
        if len(parts) != 1:
            sys.exit(f'invalid .env at line {number}')
        value = parts[0]
    else:
        value = re.split(r'\s+#', value, maxsplit=1)[0].rstrip()
    sys.stdout.buffer.write(key.encode() + b'\0' + value.encode() + b'\0')
PYENV
    then
      rm -f "$file"
      return 1
    fi
    while IFS= read -r -d '' key && IFS= read -r -d '' value; do
      export "$key=$value"
    done <"$file"
    rm -f "$file"
  fi
  export MONGODB_URI="${MONGODB_URI:-mongodb://127.0.0.1:27017/glamour?replicaSet=rs0}"
  export REDIS_URL="${REDIS_URL:-redis://127.0.0.1:6379}"
  export MEILI_HOST="${MEILI_HOST-http://127.0.0.1:7700}"
  export MAIN_API_URL=http://127.0.0.1:6010/api/v1
  export SMTP_HOST="${SMTP_HOST:-127.0.0.1}"
  export SMTP_PORT="${SMTP_PORT:-1025}"
}

redis_client() {
  if command -v redis-cli >/dev/null 2>&1; then
    redis-cli "$@"
  elif command -v valkey-cli >/dev/null 2>&1; then
    valkey-cli "$@"
  else
    fail "Redis/Valkey is missing. On Fedora install it with: sudo dnf install valkey"
    return 1
  fi
}

redis_server() {
  if command -v redis-server >/dev/null 2>&1; then
    redis-server "$@"
  elif command -v valkey-server >/dev/null 2>&1; then
    valkey-server "$@"
  else
    fail "The Redis/Valkey server is missing. On Fedora install it with: sudo dnf install valkey"
    return 1
  fi
}

prepare_infra() {
  require_cmd systemctl || return 1
  require_cmd mongosh || return 1
  if ! systemctl is-active --quiet "$MONGO_SERVICE" || ! mongosh --quiet --port 27017 --eval 'db.adminCommand("ping").ok' >/dev/null 2>&1; then
    log "preparing native MongoDB"
    "$SCRIPT_DIR/start.sh" db || return 1
  fi

  if ! redis_client -u "$REDIS_URL" ping >/dev/null 2>&1; then
    if [[ "$REDIS_URL" != "redis://127.0.0.1:6379" && "$REDIS_URL" != "redis://localhost:6379" ]]; then
      fail "The configured Redis does not answer"; return 1
    fi
    log "starting native Redis"
    mkdir -p "$PID_DIR/redis"
    redis_server --daemonize yes --bind 127.0.0.1 --port 6379 --dir "$PID_DIR/redis" --logfile "$LOG_DIR/redis.log" || return 1
  fi
  redis_client -u "$REDIS_URL" ping >/dev/null 2>&1 || { fail "Redis does not answer"; return 1; }

  if [[ -n "$MEILI_HOST" ]] && ! curl -fsS --max-time 3 "$MEILI_HOST/health" >/dev/null 2>&1; then
    if [[ "$MEILI_HOST" != "http://127.0.0.1:7700" && "$MEILI_HOST" != "http://localhost:7700" ]]; then
      fail "The configured Meilisearch does not answer"; return 1
    fi
    require_cmd meilisearch || return 1
    mkdir -p "$PID_DIR/meilisearch"
    MEILI_ENV="${MEILI_ENV:-development}" MEILI_MASTER_KEY="${MEILI_API_KEY:-}" \
      launch meilisearch "$PID_DIR/meilisearch" meilisearch --http-addr 127.0.0.1:7700 || return 1
    wait_http meilisearch "$MEILI_HOST/health" || return 1
  fi
}

authentik_compose() {
  docker compose --project-directory "$AUTHENTIK_DIR" -f "$AUTHENTIK_DIR/docker-compose.yml" "$@"
}

prepare_authentik() {
  [[ "$AUTHENTIK" == "1" ]] || { log "Authentik skipped (AUTHENTIK=0)"; return 0; }
  if curl -fsS --max-time 3 "$AUTHENTIK_HEALTH_URL" >/dev/null 2>&1; then return 0; fi
  require_cmd docker || { fail "Authentik needs Docker (or AUTHENTIK=0 to skip it)"; return 1; }
  [[ -f "$AUTHENTIK_DIR/.env" ]] || { fail "$AUTHENTIK_DIR/.env is missing (copy .env.example and generate PG_PASS and AUTHENTIK_SECRET_KEY)"; return 1; }
  log "starting Authentik (docker compose in auth-poc)"
  authentik_compose up -d >>"$(log_file authentik)" 2>&1 || { fail "Authentik docker compose failed; check $(log_file authentik)"; return 1; }
  # The first start migrates the database and takes much longer than the rest.
  local limit=$((SECONDS + ${AUTHENTIK_TIMEOUT:-240}))
  while (( SECONDS < limit )); do
    curl -fsS --max-time 3 "$AUTHENTIK_HEALTH_URL" >/dev/null 2>&1 && { log "Authentik ready on :9000"; return 0; }
    sleep 2
  done
  fail "Authentik did not answer in time; check: docker logs authpoc-server"
  return 1
}

declare -A PORTS=([api]=6010 [pos]=6001 [wompi-mock]=3101 [mercadopago-mock]=3102 [storefront]=3000 [admin]=3001 [pos-frontend]=3002 [meilisearch]=7700)
declare -A HEALTH_PATHS=([api]=/health [pos]=/health [wompi-mock]=/health [mercadopago-mock]=/health [meilisearch]=/health [storefront]=/ [admin]=/ [pos-frontend]=/)

port_free() {
  [[ -z "$(ss -H -ltn "sport = :$1")" ]]
}

check_ports() {
  local name port
  for name in "${SERVICES[@]}"; do
    port=${PORTS[$name]}
    if ! running "$name" && ! port_free "$port"; then
      fail "Port $port of $name is taken by another process. If the Docker stack is running, stop it with ops/start.sh stop before starting the native one."
      return 1
    fi
  done
}

wait_http() {
  local name=$1 url=$2 limit=$((SECONDS + ${NATIVE_START_TIMEOUT:-120}))
  while (( SECONDS < limit )); do
    if ! running "$name"; then
      fail "$name exited; check $(log_file "$name")"; return 1
    fi
    if curl -fsS --connect-timeout 2 --max-time 3 "$url" >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  fail "$name did not answer in time; check $(log_file "$name")"
  return 1
}

# ── Hot reload of the Go backend ───────────────────────────────────────────
# `go run` does not watch for changes: every edit in glamour-go forced a restart.
# Now api and pos run under watch_go: it builds a binary, runs it and every
# ${GO_RECARGA_INTERVALO}s looks for changes in *.go, go.mod, go.sum and .env. If there
# are changes, it rebuilds and replaces the process; if the build fails, the
# previous version keeps running and the error is in the service log.
# No dependencies (neither air nor entr): find + go build. GO_RECARGA=0 turns it off.
GO_RECARGA="${GO_RECARGA:-1}"
GO_RECARGA_INTERVALO="${GO_RECARGA_INTERVALO:-1.5}"
GO_RECARGA_ESPERA="${GO_RECARGA_ESPERA:-0.5}"

# Code fingerprint: paths + modification time. Unlike
# `find -newer`, it also detects deleted or renamed files.
go_fingerprint() {
  find "$GO_DIR" \( -path "$GO_DIR/vendor" -o -path "$GO_DIR/.git" \) -prune -o \
      \( -name '*.go' -o -name go.mod -o -name go.sum -o -name .env \) -printf '%p %T@\n' 2>/dev/null |
    sort | md5sum | cut -d' ' -f1
}

# Waits for the fingerprint to stop changing (burst saves, formatters,
# git checkout) so a half-written tree is not built. Prints the fingerprint.
stable_fingerprint() {
  local previous current
  current=$(go_fingerprint)
  for _ in {1..20}; do
    previous=$current
    sleep "$GO_RECARGA_ESPERA"
    current=$(go_fingerprint)
    [[ "$current" == "$previous" ]] && break
  done
  printf '%s' "$current"
}

# watch_go <name> <package> [VAR=value…]  — runs in the foreground: it is the
# process that launch() records, so stop_one stops it together with its child.
watch_go() {
  local name=$1 package=$2; shift 2
  local extra=("$@") bin="$PID_DIR/bin/$name" fingerprint="" child="" port="" var start_time
  for var in "${extra[@]}"; do [[ "$var" == PORT=* ]] && port=${var#PORT=}; done
  mkdir -p "$PID_DIR/bin"
  build_binary() {
    start_time=$SECONDS
    (cd "$GO_DIR" && go build -o "$bin.nuevo" "$package") && mv -f "$bin.nuevo" "$bin"
  }
  confirm_health() {
    [[ -n "$port" ]] || return 0
    local limit=$((SECONDS + 30))
    while (( SECONDS < limit )); do
      kill -0 "$child" 2>/dev/null || { fail "[$name] exited right after reloading"; return 1; }
      curl -fsS --connect-timeout 1 --max-time 2 "http://127.0.0.1:$port/health" >/dev/null 2>&1 && return 0
      sleep .5
    done
    fail "[$name] reloaded but /health does not answer"
    return 1
  }
  start_child() {
    native_env || { log "[$name] invalid .env; the previous environment is kept"; }
    (cd "$GO_DIR" && exec env "${extra[@]}" "$bin") &
    child=$!
  }
  stop_child() {
    [[ -z "$child" ]] && return 0
    kill "$child" 2>/dev/null
    for _ in {1..40}; do kill -0 "$child" 2>/dev/null || break; sleep .25; done
    kill -9 "$child" 2>/dev/null
    wait "$child" 2>/dev/null
    child=""
  }
  trap 'stop_child; exit 0' TERM INT
  fingerprint=$(go_fingerprint)
  log "[$name] building $package"
  build_binary || { fail "[$name] does not compile; check this log"; exit 1; }
  start_child
  while true; do
    sleep "$GO_RECARGA_INTERVALO"
    if ! kill -0 "$child" 2>/dev/null; then
      # It went down by itself (panic, port taken…): wait for a change to retry.
      wait "$child" 2>/dev/null
      log "[$name] the process exited; it is retried when a change is detected"
      until [[ "$(go_fingerprint)" != "$fingerprint" ]]; do sleep "$GO_RECARGA_INTERVALO"; done
    fi
    local current
    current=$(go_fingerprint)
    [[ "$current" == "$fingerprint" ]] && kill -0 "$child" 2>/dev/null && continue
    fingerprint=$(stable_fingerprint)
    log "[$name] change detected: rebuilding"
    if build_binary; then
      stop_child
      start_child
      confirm_health && log "[$name] reloaded ($((SECONDS - start_time))s)"
    else
      fail "[$name] the build failed: the previous version keeps running"
    fi
  done
}

# Installs npm dependencies if they are missing or if the lockfile changed since the last
# install (git pull with new packages). That way `npm run dev` does not fail with
# «command not found» nor with outdated modules.
ensure_npm() {
  local dir=$1 marker
  [[ -f "$dir/package.json" ]] || { fail "$dir/package.json does not exist"; return 1; }
  marker="$dir/node_modules/.package-lock.json"
  if [[ -d "$dir/node_modules" ]] && [[ ! -f "$marker" || ! "$dir/package-lock.json" -nt "$marker" ]]; then
    return 0
  fi
  [[ "${NATIVE_NPM_INSTALL:-1}" == "1" ]] || { fail "Outdated npm dependencies in $dir (NATIVE_NPM_INSTALL=0)"; return 1; }
  log "installing npm dependencies in ${dir##*/}"
  if [[ -f "$dir/package-lock.json" ]]; then
    # --legacy-peer-deps: with React 19 several packages declare React 18
    # peers and without the flag npm aborts with ERESOLVE (the frontend did not start).
    (cd "$dir" && npm ci --legacy-peer-deps --no-audit --no-fund) >>"$(log_file npm)" 2>&1
  else
    (cd "$dir" && npm install --legacy-peer-deps --no-audit --no-fund) >>"$(log_file npm)" 2>&1
  fi || { fail "npm could not install dependencies in $dir; check $(log_file npm)"; return 1; }
}

check_project() {
  [[ -f "$GO_DIR/go.mod" ]] || { fail "glamour-go not found in $GO_DIR"; return 1; }
}

sync_catalog() {
  [[ -z "${MEILI_HOST:-}" ]] && return 0
  log "syncing the search catalog from MongoDB"
  if ! (cd "$GO_DIR" && go run ./cmd/reindex) >>"$(log_file reindex)" 2>&1; then
    fail "Could not prepare the catalog; check $(log_file reindex)"
    return 1
  fi
}

start_all() {
  local cmd
  for cmd in go npm curl setsid ss python3; do require_cmd "$cmd" || return 1; done
  check_project || return 1
  check_ports || return 1
  native_env || return 1
  prepare_infra || return 1
  prepare_authentik || return 1
  sync_catalog || return 1

  local service
  local start_time=$SECONDS
  for service in "${SERVICES[@]}"; do
    if ! launch_service "$service"; then
      fail "incomplete startup at $service; stop what was started with: $0 stop"
      return 1
    fi
  done

  log "native stack ready in $((SECONDS - start_time))s: store :3000, admin :3001, POS :3002, API :6010, POS API :6001, mocks Wompi :3101 / MP :3102, Authentik :9000"
  [[ "$GO_RECARGA" == "1" ]] && log "api and pos reload by themselves when changes are saved in glamour-go (GO_RECARGA=0 turns it off)"
  return 0
}

# Startup order (the API needs the mocks; the frontends, the API).
SERVICES=(wompi-mock mercadopago-mock api pos storefront admin pos-frontend)

API_ENV=(PORT=6010 MERCADOPAGO_ACCESS_TOKEN=TEST-mock-mercadopago MERCADOPAGO_SANDBOX=true MERCADOPAGO_API_BASE_URL=http://127.0.0.1:3102 MERCADOPAGO_WEBHOOK_URL=http://127.0.0.1:6010/api/v1/payments/mercadopago MERCADOPAGO_WEBHOOK_SECRET=mock-mercadopago-webhook-local)
POS_ENV=(PORT=6001 POS_PORT=6001)

# launch_service <name>: starts one and waits for it to answer.
launch_service() {
  case "$1" in
    wompi-mock)
      # Without WOMPI_MOCK_WEBHOOK_URL the mock approves the payment but never notifies
      # the API, and the order stays in the "verifying" status (in Docker it was already passed).
      launch wompi-mock "$GO_DIR" env WOMPI_MOCK_WEBHOOK_URL=http://127.0.0.1:6010/api/v1/payments/webhook go run ./cmd/wompi-mock || return 1
      wait_http wompi-mock http://127.0.0.1:3101/health ;;
    mercadopago-mock)
      launch mercadopago-mock "$GO_DIR" env "${API_ENV[@]}" go run ./cmd/mercadopago-mock || return 1
      wait_http mercadopago-mock http://127.0.0.1:3102/health ;;
    api|pos)
      local package=./cmd/$1 port=6010 vars=("${API_ENV[@]}")
      [[ "$1" == "pos" ]] && { port=6001; vars=("${POS_ENV[@]}"); }
      if [[ "$GO_RECARGA" == "1" ]]; then
        launch "$1" "$GO_DIR" bash "$SCRIPT_DIR/native.sh" __watch-go "$1" "$package" "${vars[@]}" || return 1
      else
        launch "$1" "$GO_DIR" env "${vars[@]}" go run "$package" || return 1
      fi
      wait_http "$1" "http://127.0.0.1:$port/health" ;;
    storefront)
      running storefront || ensure_npm "$PROJECT_DIR/storefront-next" || return 1
      launch storefront "$PROJECT_DIR/storefront-next" env API_URL=http://127.0.0.1:6010/api/v1 NEXT_PUBLIC_API_URL=http://localhost:6010/api/v1 IMAGE_HOST=http://127.0.0.1:6010 NEXT_PUBLIC_IMAGE_HOST=http://localhost:6010 npm run dev -- --hostname 0.0.0.0 --port 3000 || return 1
      wait_http storefront http://127.0.0.1:3000 ;;
    admin)
      running admin || ensure_npm "$PROJECT_DIR/admin-panel" || return 1
      launch admin "$PROJECT_DIR/admin-panel" env GLAMOUR_NATIVE=1 npm run dev -- --host 0.0.0.0 --port 3001 --strictPort || return 1
      wait_http admin http://127.0.0.1:3001 ;;
    pos-frontend)
      running pos-frontend || ensure_npm "$PROJECT_DIR/pos-frontend" || return 1
      launch pos-frontend "$PROJECT_DIR/pos-frontend" env GLAMOUR_NATIVE=1 npm run dev -- --host 0.0.0.0 --port 3002 --strictPort || return 1
      wait_http pos-frontend http://127.0.0.1:3002 ;;
    *) fail "Unknown service: $1 (valid: ${SERVICES[*]})"; return 2 ;;
  esac
}

# restart <service>: restarts only that one, without touching the rest of the stack.
valid_service() {
  local service
  for service in "${SERVICES[@]}" meilisearch; do [[ "$service" == "$1" ]] && return 0; done
  fail "Unknown service: $1 (valid: ${SERVICES[*]} meilisearch)"
  return 2
}

restart_one() {
  local name=$1
  valid_service "$name" || return 2
  require_cmd go && require_cmd npm || return 1
  native_env || return 1
  stop_one "$name"
  if [[ "$name" == meilisearch ]]; then prepare_infra; return; fi
  if ! port_free "${PORTS[$name]}"; then
    fail "Port ${PORTS[$name]} of $name is taken by another process"
    return 1
  fi
  launch_service "$name"
}

stop_all() {
  local name
  for name in pos-frontend admin storefront pos api mercadopago-mock wompi-mock meilisearch; do stop_one "$name"; done
  log "MongoDB, Redis and Authentik stay running; use native.sh stop-infra to stop them"
}

stop_infra() {
  native_env || true
  stop_one meilisearch
  if command -v docker >/dev/null 2>&1 && [[ -f "$AUTHENTIK_DIR/docker-compose.yml" ]]; then
    log "stopping Authentik"
    authentik_compose stop >>"$(log_file authentik)" 2>&1 || true
  fi
  redis_client -u "$REDIS_URL" shutdown nosave >/dev/null 2>&1 || true
  sudo_run systemctl stop "$MONGO_SERVICE"
}

# Status per service: process, pid, port and HTTP answer. Exits with
# code 1 if something started does not answer, useful in scripts (`status && …`).
status_all() {
  local name state pid port health problems=0
  native_env >/dev/null 2>&1 || true
  printf '%-18s %-9s %-8s %-6s %s\n' SERVICE STATE PID PORT HEALTH
  for name in "${SERVICES[@]}" meilisearch; do
    port=${PORTS[$name]}
    pid=-; health=-
    if running "$name"; then
      state=running; pid=$(read_pid "$name")
      if curl -fsS --connect-timeout 1 --max-time 3 "http://127.0.0.1:$port${HEALTH_PATHS[$name]}" >/dev/null 2>&1; then
        health=ok
      else
        health=no-answer; problems=1
      fi
    elif ! port_free "$port" 2>/dev/null; then
      state=foreign
    else
      state=stopped
    fi
    printf '%-18s %-9s %-8s %-6s %s\n' "$name" "$state" "$pid" "$port" "$health"
  done
  printf '%-18s %s\n' mongo "$(systemctl is-active "$MONGO_SERVICE" 2>/dev/null || echo stopped)"
  printf '%-18s %s\n' redis "$(redis_client -u "${REDIS_URL:-redis://127.0.0.1:6379}" ping 2>/dev/null || echo stopped)"
  if curl -fsS --max-time 3 "$AUTHENTIK_HEALTH_URL" >/dev/null 2>&1; then
    printf '%-18s running\n' authentik
  else
    printf '%-18s stopped\n' authentik
  fi
  [[ "$GO_RECARGA" == "1" ]] && printf 'Go reload: on (GO_RECARGA=0 turns it off)\n'
  return "$problems"
}

show_logs() {
  local name=${1:-api} file
  [[ "$name" == npm || "$name" == reindex || "$name" == redis ]] || valid_service "$name" || return 2
  file=$(log_file "$name")
  [[ -f "$file" ]] || { fail "There is no log for $name yet ($file)"; return 1; }
  tail -n "${NATIVE_LOG_LINEAS:-200}" -F "$file"
}

usage() {
  cat <<EOF
Usage: $0 <command> [service]

  start                 starts the infrastructure and the whole stack
  stop                  stops the stack processes (Mongo and Redis keep running)
  restart [service]     restarts everything or just one service
  status                state, pid, port and HTTP health of each service
  logs [service]        follows the log (api by default)
  stop-infra            stops MongoDB, Redis and Meilisearch
  creds                 test credentials per role

Services: ${SERVICES[*]} meilisearch
          (restart authentik and logs authentik also work)
Variables: GO_RECARGA=0, GO_RECARGA_INTERVALO, NATIVE_START_TIMEOUT,
           NATIVE_NPM_INSTALL=0, NATIVE_LOG_MAX_MB, NATIVE_RUNTIME_DIR,
           AUTHENTIK=0, AUTHENTIK_TIMEOUT
EOF
}

main() {
case "${1:-start}" in
  start) start_all ;;
  stop) stop_all ;;
  restart)
    if [[ "${2:-}" == "authentik" ]]; then
      authentik_compose restart >>"$(log_file authentik)" 2>&1 && prepare_authentik
    elif [[ -n "${2:-}" ]]; then restart_one "$2"; else stop_all; start_all; fi ;;
  __watch-go)
    shift; native_env || exit 1; watch_go "$@" ;;
  stop-infra) stop_infra ;;
  status) status_all ;;
  creds|credentials|users) exec "$SCRIPT_DIR/start.sh" creds ;;
  logs)
    if [[ "${2:-}" == "authentik" ]]; then authentik_compose logs -f --tail 100 server worker; exit; fi
    show_logs "${2:-api}" ;;
  help|-h|--help) usage ;;
  *) usage >&2; exit 2 ;;
esac

}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi
