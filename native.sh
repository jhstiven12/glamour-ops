#!/usr/bin/env bash
# GLAMOUR — arranque completo sin Docker.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
GO_DIR="${PROJECT_DIR}/glamour-go"
PID_DIR="${NATIVE_RUNTIME_DIR:-${PROJECT_DIR}/logs/native}"
LOG_DIR="${PID_DIR}"
ENV_FILE="${GO_DIR}/.env"
MONGO_SERVICE="${MONGO_SERVICE:-mongod}"

mkdir -p "$PID_DIR"

log() { printf '[native] %s\n' "$*"; }
fail() { printf '[native][error] %s\n' "$*" >&2; }

sudo_run() {
  if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then "$@"; else sudo "$@"; fi
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || { fail "Comando requerido no encontrado: $1"; return 1; }
}

pid_file() { printf '%s/%s.pid' "$PID_DIR" "$1"; }
log_file() { printf '%s/%s.log' "$LOG_DIR" "$1"; }

running() {
  local name=$1 pid
  [[ -f "$(pid_file "$name")" ]] || return 1
  pid=$(cat "$(pid_file "$name")" 2>/dev/null || true)
  [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null
}

launch() {
  local name=$1 directorio=$2; shift 2
  if running "$name"; then log "$name ya está activo"; return 0; fi
  log "iniciando $name"
  (cd "$directorio" && exec setsid bash -c 'exec "$@"' bash "$@") >>"$(log_file "$name")" 2>&1 &
  echo $! >"$(pid_file "$name")"
  sleep 1
  if ! running "$name"; then
    fail "$name terminó; revisa $(log_file "$name")"
    return 1
  fi
}

stop_one() {
  local name=$1 pid
  if ! running "$name"; then rm -f "$(pid_file "$name")"; return 0; fi
  pid=$(cat "$(pid_file "$name")")
  log "deteniendo $name (pid $pid)"
  kill -- "-$pid" 2>/dev/null || kill "$pid" 2>/dev/null || true
  for _ in {1..20}; do running "$name" || break; sleep .25; done
  if running "$name"; then kill -9 -- "-$pid" 2>/dev/null || kill -9 "$pid" 2>/dev/null || true; fi
  rm -f "$(pid_file "$name")"
}

native_env() {
  local archivo clave valor
  if [[ -f "$ENV_FILE" ]]; then
    archivo=$(mktemp "$PID_DIR/env.XXXXXX") || return 1
    if ! python3 - "$ENV_FILE" >"$archivo" <<'PYENV'
import re
import shlex
import sys
from pathlib import Path

for numero, linea in enumerate(Path(sys.argv[1]).read_text().splitlines(), 1):
    linea = linea.strip()
    if not linea or linea.startswith('#'):
        continue
    if linea.startswith('export '):
        linea = linea[7:].lstrip()
    clave, separador, valor = linea.partition('=')
    clave = clave.strip()
    if not separador or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', clave):
        sys.exit(f'.env inválido en la línea {numero}')
    valor = valor.strip()
    if valor.startswith(('"', "'")):
        try:
            partes = shlex.split(valor, comments=True)
        except ValueError:
            sys.exit(f'.env inválido en la línea {numero}')
        if len(partes) != 1:
            sys.exit(f'.env inválido en la línea {numero}')
        valor = partes[0]
    else:
        valor = re.split(r'\s+#', valor, maxsplit=1)[0].rstrip()
    sys.stdout.buffer.write(clave.encode() + b'\0' + valor.encode() + b'\0')
PYENV
    then
      rm -f "$archivo"
      return 1
    fi
    while IFS= read -r -d '' clave && IFS= read -r -d '' valor; do
      export "$clave=$valor"
    done <"$archivo"
    rm -f "$archivo"
  fi
  export MONGODB_URI="${MONGODB_URI:-mongodb://127.0.0.1:27017/glamour?replicaSet=rs0}"
  export REDIS_URL="${REDIS_URL:-redis://127.0.0.1:6379}"
  export MEILI_HOST="${MEILI_HOST-http://127.0.0.1:7700}"
  export MAIN_API_URL=http://127.0.0.1:6010/api/v1
  export SMTP_HOST="${SMTP_HOST:-127.0.0.1}"
  export SMTP_PORT="${SMTP_PORT:-1025}"
}

cliente_redis() {
  if command -v redis-cli >/dev/null 2>&1; then
    redis-cli "$@"
  elif command -v valkey-cli >/dev/null 2>&1; then
    valkey-cli "$@"
  else
    fail "Falta Redis/Valkey. En Fedora instala: sudo dnf install valkey"
    return 1
  fi
}

servidor_redis() {
  if command -v redis-server >/dev/null 2>&1; then
    redis-server "$@"
  elif command -v valkey-server >/dev/null 2>&1; then
    valkey-server "$@"
  else
    fail "Falta el servidor Redis/Valkey. En Fedora instala: sudo dnf install valkey"
    return 1
  fi
}

prepare_infra() {
  require_cmd systemctl || return 1
  require_cmd mongosh || return 1
  if ! systemctl is-active --quiet "$MONGO_SERVICE" || ! mongosh --quiet --port 27017 --eval 'db.adminCommand("ping").ok' >/dev/null 2>&1; then
    log "preparando MongoDB nativo"
    "$SCRIPT_DIR/start.sh" db || return 1
  fi

  if ! cliente_redis -u "$REDIS_URL" ping >/dev/null 2>&1; then
    if [[ "$REDIS_URL" != "redis://127.0.0.1:6379" && "$REDIS_URL" != "redis://localhost:6379" ]]; then
      fail "Redis configurado no responde"; return 1
    fi
    log "iniciando Redis nativo"
    mkdir -p "$PID_DIR/redis"
    servidor_redis --daemonize yes --bind 127.0.0.1 --port 6379 --dir "$PID_DIR/redis" --logfile "$LOG_DIR/redis.log" || return 1
  fi
  cliente_redis -u "$REDIS_URL" ping >/dev/null 2>&1 || { fail "Redis no responde"; return 1; }

  if [[ -n "$MEILI_HOST" ]] && ! curl -fsS --max-time 3 "$MEILI_HOST/health" >/dev/null 2>&1; then
    if [[ "$MEILI_HOST" != "http://127.0.0.1:7700" && "$MEILI_HOST" != "http://localhost:7700" ]]; then
      fail "Meilisearch configurado no responde"; return 1
    fi
    require_cmd meilisearch || return 1
    mkdir -p "$PID_DIR/meilisearch"
    MEILI_ENV="${MEILI_ENV:-development}" MEILI_MASTER_KEY="${MEILI_API_KEY:-}" \
      launch meilisearch "$PID_DIR/meilisearch" meilisearch --http-addr 127.0.0.1:7700 || return 1
    esperar_http meilisearch "$MEILI_HOST/health" || return 1
  fi
}

verificar_puertos() {
  local nombre puerto
  local -A puertos=([api]=6010 [pos]=6001 [wompi-mock]=3101 [mercadopago-mock]=3102 [storefront]=3000 [admin]=3001 [pos-frontend]=3002)
  for nombre in "${!puertos[@]}"; do
    puerto=${puertos[$nombre]}
    if ! running "$nombre" && [[ -n "$(ss -H -ltn "sport = :$puerto")" ]]; then
      fail "Puerto $puerto de $nombre ocupado por otro proceso. Si está activo el stack Docker, detenlo con ops/start.sh stop antes de iniciar el nativo."
      return 1
    fi
  done
}

esperar_http() {
  local nombre=$1 url=$2 limite=$((SECONDS + ${NATIVE_START_TIMEOUT:-120}))
  while (( SECONDS < limite )); do
    if ! running "$nombre"; then
      fail "$nombre terminó; revisa $(log_file "$nombre")"; return 1
    fi
    if curl -fsS --connect-timeout 2 --max-time 3 "$url" >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  fail "$nombre no respondió a tiempo; revisa $(log_file "$nombre")"
  return 1
}

sincronizar_catalogo() {
  [[ -z "${MEILI_HOST:-}" ]] && return 0
  log "sincronizando catálogo de búsqueda desde MongoDB"
  if ! (cd "$GO_DIR" && go run ./cmd/reindex) >>"$(log_file reindex)" 2>&1; then
    fail "No se pudo preparar el catálogo; revisa $(log_file reindex)"
    return 1
  fi
}

start_all() {
  local comando
  for comando in go npm curl setsid ss python3; do require_cmd "$comando" || return 1; done
  verificar_puertos || return 1
  native_env || return 1
  prepare_infra || return 1
  sincronizar_catalogo || return 1

  local api_env=(env PORT=6010 MERCADOPAGO_ACCESS_TOKEN=TEST-mock-mercadopago MERCADOPAGO_SANDBOX=true MERCADOPAGO_API_BASE_URL=http://127.0.0.1:3102 MERCADOPAGO_WEBHOOK_URL=http://127.0.0.1:6010/api/v1/payments/mercadopago MERCADOPAGO_WEBHOOK_SECRET=mock-mercadopago-webhook-local)
  launch wompi-mock "$GO_DIR" go run ./cmd/wompi-mock || return 1
  esperar_http wompi-mock http://127.0.0.1:3101/health || return 1
  launch mercadopago-mock "$GO_DIR" "${api_env[@]}" go run ./cmd/mercadopago-mock || return 1
  esperar_http mercadopago-mock http://127.0.0.1:3102/health || return 1
  launch api "$GO_DIR" "${api_env[@]}" go run ./cmd/api || return 1
  esperar_http api http://127.0.0.1:6010/health || return 1
  launch pos "$GO_DIR" env PORT=6001 POS_PORT=6001 go run ./cmd/pos || return 1
  esperar_http pos http://127.0.0.1:6001/health || return 1

  launch storefront "$PROJECT_DIR/storefront-next" env API_URL=http://127.0.0.1:6010/api/v1 NEXT_PUBLIC_API_URL=http://localhost:6010/api/v1 IMAGE_HOST=http://127.0.0.1:6010 NEXT_PUBLIC_IMAGE_HOST=http://localhost:6010 npm run dev -- --hostname 0.0.0.0 --port 3000 || return 1
  esperar_http storefront http://127.0.0.1:3000 || return 1
  launch admin "$PROJECT_DIR/admin-panel" env GLAMOUR_NATIVE=1 npm run dev -- --host 0.0.0.0 --port 3001 --strictPort || return 1
  esperar_http admin http://127.0.0.1:3001 || return 1
  launch pos-frontend "$PROJECT_DIR/pos-frontend" env GLAMOUR_NATIVE=1 npm run dev -- --host 0.0.0.0 --port 3002 --strictPort || return 1
  esperar_http pos-frontend http://127.0.0.1:3002 || return 1

  log "stack nativo listo: tienda :3000, admin :3001, POS :3002, API :6010, mock MP :3102"
}

stop_all() {
  for name in pos-frontend admin storefront pos api mercadopago-mock wompi-mock meilisearch; do stop_one "$name"; done
  log "MongoDB y Redis nativos permanecen activos; usa native.sh stop-infra para detenerlos"
}

stop_infra() {
  stop_one meilisearch
  cliente_redis shutdown nosave >/dev/null 2>&1 || true
  sudo_run systemctl stop "$MONGO_SERVICE"
}

status_all() {
  for name in wompi-mock mercadopago-mock api pos storefront admin pos-frontend meilisearch; do
    if running "$name"; then printf '%-18s running\n' "$name"; else printf '%-18s stopped\n' "$name"; fi
  done
  printf '%-18s %s\n' mongo "$(systemctl is-active "$MONGO_SERVICE" 2>/dev/null || echo stopped)"
  printf '%-18s %s\n' redis "$(cliente_redis ping 2>/dev/null || echo stopped)"
}

main() {
case "${1:-start}" in
  start) start_all ;;
  stop) stop_all ;;
  restart) stop_all; start_all ;;
  stop-infra) stop_infra ;;
  status) status_all ;;
  creds|credentials|users) exec "$SCRIPT_DIR/start.sh" creds ;;
  logs)
    name=${2:-api}; tail -f "$(log_file "$name")" ;;
  *) echo "Uso: $0 {start|stop|restart|stop-infra|status|creds|logs [servicio]}" >&2; exit 2 ;;
esac

}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi
