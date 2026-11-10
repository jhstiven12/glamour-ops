#!/usr/bin/env bash
# GLAMOUR — arranque completo sin Docker (desarrollo).
#
#   ./ops/native.sh start | stop | status | logs [servicio]
#   ./ops/native.sh restart            # todo el stack
#   ./ops/native.sh restart <servicio> # solo uno: api, pos, storefront, admin…
#   ./ops/native.sh help
#
# Recarga automática: los frontends (Next/Vite) recargan solos; api y pos
# recompilan y se reinician solos al guardar cambios en glamour-go (*.go,
# go.mod, .env). Si no compila, sigue la versión anterior y el error queda en
# `logs <servicio>`. GO_RECARGA=0 vuelve al `go run` sin vigilancia.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
GO_DIR="${PROJECT_DIR}/glamour-go"
PID_DIR="${NATIVE_RUNTIME_DIR:-${PROJECT_DIR}/logs/native}"
LOG_DIR="${PID_DIR}"
ENV_FILE="${GO_DIR}/.env"
MONGO_SERVICE="${MONGO_SERVICE:-mongod}"
# Authentik (IdP OIDC) no tiene instalación nativa razonable: corre con el
# compose de auth-poc/ (postgres + redis + server + worker). AUTHENTIK=0 lo salta.
AUTHENTIK="${AUTHENTIK:-1}"
AUTHENTIK_DIR="${PROJECT_DIR}/auth-poc"
AUTHENTIK_URL_SALUD="http://127.0.0.1:9000/-/health/ready/"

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

# Instante de arranque del proceso (campo 22 de /proc/<pid>/stat). Junto con el
# pid identifica al proceso: tras un reinicio del equipo el pid puede
# pertenecer a otro programa y no debe tomarse como servicio activo.
inicio_proceso() {
  local stat
  stat=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
  stat=${stat##*) }
  set -- $stat
  printf '%s' "${20:-}"
}

leer_pid() {
  local pid inicio
  [[ -f "$(pid_file "$1")" ]] || return 1
  read -r pid inicio <"$(pid_file "$1")" 2>/dev/null || true
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  if [[ -n "${inicio:-}" && -r "/proc/$pid/stat" && "$(inicio_proceso "$pid")" != "$inicio" ]]; then
    return 1
  fi
  printf '%s' "$pid"
}

running() {
  local pid
  pid=$(leer_pid "$1") && kill -0 "$pid" 2>/dev/null
}

# Evita que los logs crezcan sin límite entre arranques: al superar
# NATIVE_LOG_MAX_MB se conserva una copia (.1) y se empieza uno nuevo.
rotar_log() {
  local archivo limite
  archivo=$(log_file "$1")
  limite=$(( ${NATIVE_LOG_MAX_MB:-20} * 1024 * 1024 ))
  [[ -f "$archivo" ]] || return 0
  (( $(stat -c %s "$archivo" 2>/dev/null || echo 0) > limite )) && mv -f "$archivo" "$archivo.1"
  return 0
}

launch() {
  local name=$1 directorio=$2; shift 2
  if running "$name"; then log "$name ya está activo"; return 0; fi
  log "iniciando $name"
  rotar_log "$name"
  (cd "$directorio" && exec setsid bash -c 'exec "$@"' bash "$@") >>"$(log_file "$name")" 2>&1 &
  local pid=$!
  printf '%s %s\n' "$pid" "$(inicio_proceso "$pid")" >"$(pid_file "$name")"
  sleep 1
  if ! running "$name"; then
    fail "$name terminó; revisa $(log_file "$name")"
    return 1
  fi
}

stop_one() {
  local name=$1 pid
  if ! running "$name"; then rm -f "$(pid_file "$name")"; return 0; fi
  pid=$(leer_pid "$name")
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

authentik_compose() {
  docker compose --project-directory "$AUTHENTIK_DIR" -f "$AUTHENTIK_DIR/docker-compose.yml" "$@"
}

preparar_authentik() {
  [[ "$AUTHENTIK" == "1" ]] || { log "Authentik omitido (AUTHENTIK=0)"; return 0; }
  if curl -fsS --max-time 3 "$AUTHENTIK_URL_SALUD" >/dev/null 2>&1; then return 0; fi
  require_cmd docker || { fail "Authentik necesita Docker (o AUTHENTIK=0 para omitirlo)"; return 1; }
  [[ -f "$AUTHENTIK_DIR/.env" ]] || { fail "Falta $AUTHENTIK_DIR/.env (copia .env.example y genera PG_PASS y AUTHENTIK_SECRET_KEY)"; return 1; }
  log "iniciando Authentik (docker compose en auth-poc)"
  authentik_compose up -d >>"$(log_file authentik)" 2>&1 || { fail "docker compose de Authentik falló; revisa $(log_file authentik)"; return 1; }
  # El primer arranque migra la base y tarda bastante más que el resto.
  local limite=$((SECONDS + ${AUTHENTIK_TIMEOUT:-240}))
  while (( SECONDS < limite )); do
    curl -fsS --max-time 3 "$AUTHENTIK_URL_SALUD" >/dev/null 2>&1 && { log "Authentik listo en :9000"; return 0; }
    sleep 2
  done
  fail "Authentik no respondió a tiempo; revisa: docker logs authpoc-server"
  return 1
}

declare -A PUERTOS=([api]=6010 [pos]=6001 [wompi-mock]=3101 [mercadopago-mock]=3102 [storefront]=3000 [admin]=3001 [pos-frontend]=3002 [meilisearch]=7700)
declare -A SALUD=([api]=/health [pos]=/health [wompi-mock]=/health [mercadopago-mock]=/health [meilisearch]=/health [storefront]=/ [admin]=/ [pos-frontend]=/)

puerto_libre() {
  [[ -z "$(ss -H -ltn "sport = :$1")" ]]
}

verificar_puertos() {
  local nombre puerto
  for nombre in "${SERVICIOS[@]}"; do
    puerto=${PUERTOS[$nombre]}
    if ! running "$nombre" && ! puerto_libre "$puerto"; then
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

# ── Recarga en caliente del backend Go ──────────────────────────────────────
# `go run` no vigila cambios: cada edición en glamour-go obligaba a reiniciar.
# Ahora api y pos corren bajo vigilar_go: compila un binario, lo ejecuta y cada
# ${GO_RECARGA_INTERVALO}s busca cambios en *.go, go.mod, go.sum y .env. Si hay
# cambios, recompila y reemplaza el proceso; si la compilación falla, sigue
# corriendo la versión anterior y el error queda en el log del servicio.
# Sin dependencias (ni air ni entr): find + go build. GO_RECARGA=0 lo apaga.
GO_RECARGA="${GO_RECARGA:-1}"
GO_RECARGA_INTERVALO="${GO_RECARGA_INTERVALO:-1.5}"
GO_RECARGA_ESPERA="${GO_RECARGA_ESPERA:-0.5}"

# Huella del código: rutas + fecha de modificación. A diferencia de
# `find -newer`, detecta también archivos borrados o renombrados.
huella_go() {
  find "$GO_DIR" \( -path "$GO_DIR/vendor" -o -path "$GO_DIR/.git" \) -prune -o \
      \( -name '*.go' -o -name go.mod -o -name go.sum -o -name .env \) -printf '%p %T@\n' 2>/dev/null |
    sort | md5sum | cut -d' ' -f1
}

# Espera a que la huella deje de cambiar (guardados en ráfaga, formateadores,
# git checkout) para no compilar un árbol a medio escribir. Imprime la huella.
huella_estable() {
  local previa actual
  actual=$(huella_go)
  for _ in {1..20}; do
    previa=$actual
    sleep "$GO_RECARGA_ESPERA"
    actual=$(huella_go)
    [[ "$actual" == "$previa" ]] && break
  done
  printf '%s' "$actual"
}

# vigilar_go <nombre> <paquete> [VAR=valor…]  — corre en primer plano: es el
# proceso que launch() registra, así que stop_one lo detiene con su hijo.
vigilar_go() {
  local nombre=$1 paquete=$2; shift 2
  local extra=("$@") bin="$PID_DIR/bin/$nombre" huella="" hijo="" puerto="" var inicio
  for var in "${extra[@]}"; do [[ "$var" == PORT=* ]] && puerto=${var#PORT=}; done
  mkdir -p "$PID_DIR/bin"
  compilar() {
    inicio=$SECONDS
    (cd "$GO_DIR" && go build -o "$bin.nuevo" "$paquete") && mv -f "$bin.nuevo" "$bin"
  }
  confirmar_salud() {
    [[ -n "$puerto" ]] || return 0
    local limite=$((SECONDS + 30))
    while (( SECONDS < limite )); do
      kill -0 "$hijo" 2>/dev/null || { fail "[$nombre] terminó justo después de recargar"; return 1; }
      curl -fsS --connect-timeout 1 --max-time 2 "http://127.0.0.1:$puerto/health" >/dev/null 2>&1 && return 0
      sleep .5
    done
    fail "[$nombre] recargado pero /health no responde"
    return 1
  }
  arrancar() {
    native_env || { log "[$nombre] .env inválido; se mantiene el entorno anterior"; }
    (cd "$GO_DIR" && exec env "${extra[@]}" "$bin") &
    hijo=$!
  }
  detener_hijo() {
    [[ -z "$hijo" ]] && return 0
    kill "$hijo" 2>/dev/null
    for _ in {1..40}; do kill -0 "$hijo" 2>/dev/null || break; sleep .25; done
    kill -9 "$hijo" 2>/dev/null
    wait "$hijo" 2>/dev/null
    hijo=""
  }
  trap 'detener_hijo; exit 0' TERM INT
  huella=$(huella_go)
  log "[$nombre] compilando $paquete"
  compilar || { fail "[$nombre] no compila; revisa este log"; exit 1; }
  arrancar
  while true; do
    sleep "$GO_RECARGA_INTERVALO"
    if ! kill -0 "$hijo" 2>/dev/null; then
      # Se cayó solo (panic, puerto ocupado…): espera un cambio para reintentar.
      wait "$hijo" 2>/dev/null
      log "[$nombre] el proceso terminó; se reintenta al detectar un cambio"
      until [[ "$(huella_go)" != "$huella" ]]; do sleep "$GO_RECARGA_INTERVALO"; done
    fi
    local actual
    actual=$(huella_go)
    [[ "$actual" == "$huella" ]] && kill -0 "$hijo" 2>/dev/null && continue
    huella=$(huella_estable)
    log "[$nombre] cambio detectado: recompilando"
    if compilar; then
      detener_hijo
      arrancar
      confirmar_salud && log "[$nombre] recargado ($((SECONDS - inicio))s)"
    else
      fail "[$nombre] la compilación falló: sigue corriendo la versión anterior"
    fi
  done
}

# Instala dependencias npm si faltan o si el lockfile cambió desde la última
# instalación (git pull con paquetes nuevos). Así `npm run dev` no falla con
# «command not found» ni con módulos desactualizados.
asegurar_npm() {
  local directorio=$1 marca
  [[ -f "$directorio/package.json" ]] || { fail "No existe $directorio/package.json"; return 1; }
  marca="$directorio/node_modules/.package-lock.json"
  if [[ -d "$directorio/node_modules" ]] && [[ ! -f "$marca" || ! "$directorio/package-lock.json" -nt "$marca" ]]; then
    return 0
  fi
  [[ "${NATIVE_NPM_INSTALL:-1}" == "1" ]] || { fail "Dependencias npm desactualizadas en $directorio (NATIVE_NPM_INSTALL=0)"; return 1; }
  log "instalando dependencias npm en ${directorio##*/}"
  if [[ -f "$directorio/package-lock.json" ]]; then
    # --legacy-peer-deps: con React 19 varios paquetes declaran peers de React
    # 18 y sin la bandera npm aborta con ERESOLVE (el frontend no arrancaba).
    (cd "$directorio" && npm ci --legacy-peer-deps --no-audit --no-fund) >>"$(log_file npm)" 2>&1
  else
    (cd "$directorio" && npm install --legacy-peer-deps --no-audit --no-fund) >>"$(log_file npm)" 2>&1
  fi || { fail "npm no pudo instalar dependencias en $directorio; revisa $(log_file npm)"; return 1; }
}

verificar_proyecto() {
  [[ -f "$GO_DIR/go.mod" ]] || { fail "No se encontró glamour-go en $GO_DIR"; return 1; }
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
  verificar_proyecto || return 1
  verificar_puertos || return 1
  native_env || return 1
  prepare_infra || return 1
  preparar_authentik || return 1
  sincronizar_catalogo || return 1

  local servicio
  local inicio=$SECONDS
  for servicio in "${SERVICIOS[@]}"; do
    if ! lanzar_servicio "$servicio"; then
      fail "arranque incompleto en $servicio; detén lo iniciado con: $0 stop"
      return 1
    fi
  done

  log "stack nativo listo en $((SECONDS - inicio))s: tienda :3000, admin :3001, POS :3002, API :6010, POS API :6001, mocks Wompi :3101 / MP :3102, Authentik :9000"
  [[ "$GO_RECARGA" == "1" ]] && log "api y pos se recargan solos al guardar cambios en glamour-go (GO_RECARGA=0 lo apaga)"
  return 0
}

# Orden de arranque (la API necesita los mocks; los frontends, la API).
SERVICIOS=(wompi-mock mercadopago-mock api pos storefront admin pos-frontend)

API_ENV=(PORT=6010 MERCADOPAGO_ACCESS_TOKEN=TEST-mock-mercadopago MERCADOPAGO_SANDBOX=true MERCADOPAGO_API_BASE_URL=http://127.0.0.1:3102 MERCADOPAGO_WEBHOOK_URL=http://127.0.0.1:6010/api/v1/payments/mercadopago MERCADOPAGO_WEBHOOK_SECRET=mock-mercadopago-webhook-local)
POS_ENV=(PORT=6001 POS_PORT=6001)

# lanzar_servicio <nombre>: arranca uno y espera a que responda.
lanzar_servicio() {
  case "$1" in
    wompi-mock)
      # Sin WOMPI_MOCK_WEBHOOK_URL el mock aprueba el pago pero nunca avisa a
      # la API, y el pedido se queda «en verificación» (en Docker ya se pasaba).
      launch wompi-mock "$GO_DIR" env WOMPI_MOCK_WEBHOOK_URL=http://127.0.0.1:6010/api/v1/payments/webhook go run ./cmd/wompi-mock || return 1
      esperar_http wompi-mock http://127.0.0.1:3101/health ;;
    mercadopago-mock)
      launch mercadopago-mock "$GO_DIR" env "${API_ENV[@]}" go run ./cmd/mercadopago-mock || return 1
      esperar_http mercadopago-mock http://127.0.0.1:3102/health ;;
    api|pos)
      local paquete=./cmd/$1 puerto=6010 vars=("${API_ENV[@]}")
      [[ "$1" == "pos" ]] && { puerto=6001; vars=("${POS_ENV[@]}"); }
      if [[ "$GO_RECARGA" == "1" ]]; then
        launch "$1" "$GO_DIR" bash "$SCRIPT_DIR/native.sh" __vigilar-go "$1" "$paquete" "${vars[@]}" || return 1
      else
        launch "$1" "$GO_DIR" env "${vars[@]}" go run "$paquete" || return 1
      fi
      esperar_http "$1" "http://127.0.0.1:$puerto/health" ;;
    storefront)
      running storefront || asegurar_npm "$PROJECT_DIR/storefront-next" || return 1
      launch storefront "$PROJECT_DIR/storefront-next" env API_URL=http://127.0.0.1:6010/api/v1 NEXT_PUBLIC_API_URL=http://localhost:6010/api/v1 IMAGE_HOST=http://127.0.0.1:6010 NEXT_PUBLIC_IMAGE_HOST=http://localhost:6010 npm run dev -- --hostname 0.0.0.0 --port 3000 || return 1
      esperar_http storefront http://127.0.0.1:3000 ;;
    admin)
      running admin || asegurar_npm "$PROJECT_DIR/admin-panel" || return 1
      launch admin "$PROJECT_DIR/admin-panel" env GLAMOUR_NATIVE=1 npm run dev -- --host 0.0.0.0 --port 3001 --strictPort || return 1
      esperar_http admin http://127.0.0.1:3001 ;;
    pos-frontend)
      running pos-frontend || asegurar_npm "$PROJECT_DIR/pos-frontend" || return 1
      launch pos-frontend "$PROJECT_DIR/pos-frontend" env GLAMOUR_NATIVE=1 npm run dev -- --host 0.0.0.0 --port 3002 --strictPort || return 1
      esperar_http pos-frontend http://127.0.0.1:3002 ;;
    *) fail "Servicio desconocido: $1 (válidos: ${SERVICIOS[*]})"; return 2 ;;
  esac
}

# restart <servicio>: reinicia solo ese, sin tocar el resto del stack.
servicio_valido() {
  local servicio
  for servicio in "${SERVICIOS[@]}" meilisearch; do [[ "$servicio" == "$1" ]] && return 0; done
  fail "Servicio desconocido: $1 (válidos: ${SERVICIOS[*]} meilisearch)"
  return 2
}

restart_one() {
  local nombre=$1
  servicio_valido "$nombre" || return 2
  require_cmd go && require_cmd npm || return 1
  native_env || return 1
  stop_one "$nombre"
  if [[ "$nombre" == meilisearch ]]; then prepare_infra; return; fi
  if ! puerto_libre "${PUERTOS[$nombre]}"; then
    fail "Puerto ${PUERTOS[$nombre]} de $nombre ocupado por otro proceso"
    return 1
  fi
  lanzar_servicio "$nombre"
}

stop_all() {
  local name
  for name in pos-frontend admin storefront pos api mercadopago-mock wompi-mock meilisearch; do stop_one "$name"; done
  log "MongoDB, Redis y Authentik permanecen activos; usa native.sh stop-infra para detenerlos"
}

stop_infra() {
  native_env || true
  stop_one meilisearch
  if command -v docker >/dev/null 2>&1 && [[ -f "$AUTHENTIK_DIR/docker-compose.yml" ]]; then
    log "deteniendo Authentik"
    authentik_compose stop >>"$(log_file authentik)" 2>&1 || true
  fi
  cliente_redis -u "$REDIS_URL" shutdown nosave >/dev/null 2>&1 || true
  sudo_run systemctl stop "$MONGO_SERVICE"
}

# Estado por servicio: proceso, pid, puerto y respuesta HTTP. Termina con
# código 1 si algo iniciado no responde, útil en scripts (`status && …`).
status_all() {
  local name estado pid puerto salud problemas=0
  native_env >/dev/null 2>&1 || true
  printf '%-18s %-9s %-8s %-6s %s\n' SERVICIO ESTADO PID PUERTO SALUD
  for name in "${SERVICIOS[@]}" meilisearch; do
    puerto=${PUERTOS[$name]}
    pid=-; salud=-
    if running "$name"; then
      estado=running; pid=$(leer_pid "$name")
      if curl -fsS --connect-timeout 1 --max-time 3 "http://127.0.0.1:$puerto${SALUD[$name]}" >/dev/null 2>&1; then
        salud=ok
      else
        salud=sin-respuesta; problemas=1
      fi
    elif ! puerto_libre "$puerto" 2>/dev/null; then
      estado=ajeno
    else
      estado=stopped
    fi
    printf '%-18s %-9s %-8s %-6s %s\n' "$name" "$estado" "$pid" "$puerto" "$salud"
  done
  printf '%-18s %s\n' mongo "$(systemctl is-active "$MONGO_SERVICE" 2>/dev/null || echo stopped)"
  printf '%-18s %s\n' redis "$(cliente_redis -u "${REDIS_URL:-redis://127.0.0.1:6379}" ping 2>/dev/null || echo stopped)"
  if curl -fsS --max-time 3 "$AUTHENTIK_URL_SALUD" >/dev/null 2>&1; then
    printf '%-18s running\n' authentik
  else
    printf '%-18s stopped\n' authentik
  fi
  [[ "$GO_RECARGA" == "1" ]] && printf 'recarga Go: activa (GO_RECARGA=0 la apaga)\n'
  return "$problemas"
}

mostrar_logs() {
  local name=${1:-api} archivo
  [[ "$name" == npm || "$name" == reindex || "$name" == redis ]] || servicio_valido "$name" || return 2
  archivo=$(log_file "$name")
  [[ -f "$archivo" ]] || { fail "Aún no hay log de $name ($archivo)"; return 1; }
  tail -n "${NATIVE_LOG_LINEAS:-200}" -F "$archivo"
}

uso() {
  cat <<EOF
Uso: $0 <comando> [servicio]

  start                 inicia infraestructura y todo el stack
  stop                  detiene los procesos del stack (Mongo y Redis siguen)
  restart [servicio]    reinicia todo o solo un servicio
  status                estado, pid, puerto y salud HTTP de cada servicio
  logs [servicio]       sigue el log (por defecto api)
  stop-infra            detiene MongoDB, Redis y Meilisearch
  creds                 credenciales de prueba por rol

Servicios: ${SERVICIOS[*]} meilisearch
           (restart authentik y logs authentik también funcionan)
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
      authentik_compose restart >>"$(log_file authentik)" 2>&1 && preparar_authentik
    elif [[ -n "${2:-}" ]]; then restart_one "$2"; else stop_all; start_all; fi ;;
  __vigilar-go)
    shift; native_env || exit 1; vigilar_go "$@" ;;
  stop-infra) stop_infra ;;
  status) status_all ;;
  creds|credentials|users) exec "$SCRIPT_DIR/start.sh" creds ;;
  logs)
    if [[ "${2:-}" == "authentik" ]]; then authentik_compose logs -f --tail 100 server worker; exit; fi
    mostrar_logs "${2:-api}" ;;
  help|-h|--help) uso ;;
  *) uso >&2; exit 2 ;;
esac

}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi
