#!/usr/bin/env bash
#
# Bootstrap del stack de observabilidad de GLAMOUR.
#
# Idempotente: se puede correr las veces que haga falta. Aplica:
#   1. Index template de logs        (mappings de logs-glamour-*)
#   2. Política ISM                  (retención 7d)
#   3. Datasource Prometheus en OSD  (para métricas con PromQL)
#   4. Index patterns en OSD         (logs-glamour-*, otel-v1-apm-span-*)
#
# Uso:
#   ./ops/observability/bootstrap.sh
#
# Variables:
#   OPENSEARCH_URL   default http://localhost:9200
#   OSD_URL          default http://localhost:5601
#   PROMETHEUS_URL   default http://prometheus:9090   (resuelto desde OSD)

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

OPENSEARCH_URL="${OPENSEARCH_URL:-http://localhost:9200}"
OSD_URL="${OSD_URL:-http://localhost:5601}"
PROMETHEUS_URL="${PROMETHEUS_URL:-http://prometheus:9090}"

C_GREEN=$'\033[0;32m'; C_RED=$'\033[0;31m'; C_YELLOW=$'\033[0;33m'
C_CYAN=$'\033[0;36m';  C_GRAY=$'\033[0;90m'; N=$'\033[0m'

ok()   { echo -e "  ${C_GREEN}✓${N} $*"; }
warn() { echo -e "  ${C_YELLOW}!${N} $*"; }
err()  { echo -e "  ${C_RED}✗${N} $*"; }
step() { echo -e "\n${C_CYAN}▸ $*${N}"; }

FAILURES=0

# wait_for <url> <nombre> [intentos]
wait_for() {
  local url=$1 name=$2 tries=${3:-40}
  local i=0
  while (( i < tries )); do
    if curl -fsS -o /dev/null "$url" 2>/dev/null; then
      ok "$name responde"
      return 0
    fi
    (( i++ ))
    sleep 3
  done
  err "$name no respondió tras $(( tries * 3 ))s ($url)"
  (( FAILURES++ ))
  return 1
}

# saved_object_exists <tipo> <título>
#
# Lista TODOS los saved objects del tipo y compara títulos en Python. No se
# usa el parámetro `search` de la API: con títulos que contienen `*` (los
# index patterns) el wildcard se interpreta como comodín de búsqueda y
# devuelve 0 resultados, lo que hacía que el script creara duplicados en
# cada corrida.
saved_object_exists() {
  local type=$1 title=$2
  curl -sS -G "${OSD_URL}/api/saved_objects/_find" \
    --data-urlencode "type=${type}" \
    --data-urlencode 'per_page=1000' 2>/dev/null \
  | TITLE="$title" python3 -c '
import json, os, sys
try:
    objs = json.load(sys.stdin).get("saved_objects", [])
except Exception:
    sys.exit(2)
want = os.environ["TITLE"]
sys.exit(0 if any(o.get("attributes", {}).get("title") == want for o in objs) else 1)
'
}

# put_json <método> <url> <archivo> <descripción>
put_json() {
  local method=$1 url=$2 file=$3 desc=$4
  local code
  code=$(curl -sS -o /tmp/bootstrap-resp.json -w '%{http_code}' \
    -X "$method" "$url" \
    -H 'Content-Type: application/json' \
    --data-binary "@${file}" 2>/dev/null)
  if [[ "$code" =~ ^2 ]]; then
    ok "$desc"
    return 0
  fi
  err "$desc (HTTP $code)"
  echo -e "    ${C_GRAY}$(head -c 400 /tmp/bootstrap-resp.json)${N}"
  (( FAILURES++ ))
  return 1
}

echo -e "${C_CYAN}═══ Bootstrap observabilidad GLAMOUR ═══${N}"
echo -e "${C_GRAY}  OpenSearch: ${OPENSEARCH_URL}${N}"
echo -e "${C_GRAY}  Dashboards: ${OSD_URL}${N}"

# ── 1. Esperar a que los servicios estén arriba ────────────────────────────
step "Esperando servicios"
wait_for "${OPENSEARCH_URL}/_cluster/health" "OpenSearch"
wait_for "${OSD_URL}/api/status" "OpenSearch Dashboards"

# ── 2. Index template de logs ──────────────────────────────────────────────
step "Index template de logs"
put_json PUT "${OPENSEARCH_URL}/_index_template/logs-glamour" \
  "${SCRIPT_DIR}/opensearch/index-templates/logs-glamour.json" \
  "template logs-glamour aplicado"

# Ventas: índice aparte, SIN la política ISM de 7 días — un histórico contable
# no puede autodestruirse cada semana.
put_json PUT "${OPENSEARCH_URL}/_index_template/ventas-glamour" \
  "${SCRIPT_DIR}/opensearch/index-templates/ventas-glamour.json" \
  "template ventas-glamour aplicado"

# Trazas: forzar 0 réplicas. Data Prepper crea sus índices con 1, que en un
# cluster de un solo nodo queda sin asignar y deja el estado en 'yellow'.
put_json PUT "${OPENSEARCH_URL}/_index_template/glamour-traces-replicas" \
  "${SCRIPT_DIR}/opensearch/index-templates/traces-replicas.json" \
  "template de réplicas de trazas aplicado"

# Los índices ya creados no heredan la plantilla: se ajustan en caliente.
curl -sS -o /dev/null -X PUT "${OPENSEARCH_URL}/otel-v1-apm-span-*,otel-v1-apm-service-map/_settings" \
  -H 'Content-Type: application/json' \
  -d '{"index":{"number_of_replicas":0}}' 2>/dev/null \
  && ok "réplicas ajustadas en los índices de trazas existentes"

# ── 3. Política ISM de retención ───────────────────────────────────────────
#
# La API de ISM devuelve 409 si la política ya existe: en ese caso hay que
# actualizarla pasando seq_no/primary_term. Se resuelve leyendo la versión
# actual y reintentando con los parámetros de concurrencia.
step "Política de retención (7d)"
ISM_URL="${OPENSEARCH_URL}/_plugins/_ism/policies/glamour-logs-retention"
ISM_FILE="${SCRIPT_DIR}/opensearch/ism-policies/logs-retention.json"

existing=$(curl -sS "$ISM_URL" 2>/dev/null)
if echo "$existing" | grep -q '"_seq_no"'; then
  seq_no=$(echo "$existing" | python3 -c 'import json,sys; print(json.load(sys.stdin)["_seq_no"])' 2>/dev/null)
  primary_term=$(echo "$existing" | python3 -c 'import json,sys; print(json.load(sys.stdin)["_primary_term"])' 2>/dev/null)
  if [[ -n "$seq_no" && -n "$primary_term" ]]; then
    put_json PUT "${ISM_URL}?if_seq_no=${seq_no}&if_primary_term=${primary_term}" \
      "$ISM_FILE" "política actualizada (seq_no=${seq_no})"
  else
    warn "no se pudo leer seq_no; política existente sin cambios"
  fi
else
  put_json PUT "$ISM_URL" "$ISM_FILE" "política creada"
fi

# ── 4. Datasource Prometheus en OSD ────────────────────────────────────────
#
# Permite consultar métricas con PromQL desde la sección Metrics de OSD.
# El saved object es de tipo `data-source`; se busca por título para no
# duplicarlo en cada corrida.
step "Datasource Prometheus en Dashboards"
if saved_object_exists "data-source" "glamour-prometheus"; then
  ok "datasource Prometheus ya existía"
else
  code=$(curl -sS -o /tmp/bootstrap-resp.json -w '%{http_code}' \
    -X POST "${OSD_URL}/api/saved_objects/data-source" \
    -H 'Content-Type: application/json' \
    -H 'osd-xsrf: true' \
    -d "{
      \"attributes\": {
        \"title\": \"glamour-prometheus\",
        \"description\": \"Métricas de glamour-api y glamour-pos vía Vector\",
        \"endpoint\": \"${PROMETHEUS_URL}\",
        \"dataSourceEngineType\": \"Prometheus\",
        \"auth\": { \"type\": \"no_auth\", \"credentials\": {} }
      }
    }" 2>/dev/null)
  if [[ "$code" =~ ^2 ]]; then
    ok "datasource Prometheus registrado"
  else
    # No es fatal: los dashboards de logs funcionan igual, y el datasource
    # se puede crear a mano en Dashboards → Data sources.
    warn "no se pudo registrar el datasource (HTTP $code) — crearlo a mano en OSD"
    echo -e "    ${C_GRAY}$(head -c 300 /tmp/bootstrap-resp.json)${N}"
  fi
fi

# ── 5. Index patterns en OSD ───────────────────────────────────────────────
step "Index patterns"
create_index_pattern() {
  local pattern=$1 time_field=$2

  if saved_object_exists "index-pattern" "$pattern"; then
    ok "index pattern ${pattern} ya existía"
    return 0
  fi

  local code
  code=$(curl -sS -o /tmp/bootstrap-resp.json -w '%{http_code}' \
    -X POST "${OSD_URL}/api/saved_objects/index-pattern" \
    -H 'Content-Type: application/json' \
    -H 'osd-xsrf: true' \
    -d "{\"attributes\":{\"title\":\"${pattern}\",\"timeFieldName\":\"${time_field}\"}}" 2>/dev/null)
  if [[ "$code" =~ ^2 ]]; then
    ok "index pattern ${pattern} creado"
  else
    warn "index pattern ${pattern} no creado (HTTP $code) — suele ser porque aún no hay datos"
  fi
}

create_index_pattern "logs-glamour-*" "timestamp"
create_index_pattern "ventas-glamour-*" "timestamp"
create_index_pattern "otel-v1-apm-span-*" "startTime"


# ── 6. Refrescar la lista de campos de los index patterns ──────────────────
#
# OSD guarda en el saved object una COPIA de los campos del índice. Añadir un
# campo al mapping no la actualiza: los paneles que lo usen fallan con
# "Could not locate that index-pattern-field (id: …)". Pasa cada vez que se
# añade un campo nuevo (p. ej. los de eventos de negocio), así que el refresco
# va aquí y no en un paso manual que se olvida.
step "Refrescando campos de los index patterns"
refrescar_campos() {
  local patron=$1

  local id
  id=$(curl -sS -G "${OSD_URL}/api/saved_objects/_find" \
        --data-urlencode 'type=index-pattern' --data-urlencode 'per_page=1000' 2>/dev/null \
      | PATRON="$patron" python3 -c '
import json, os, sys
try:
    objs = json.load(sys.stdin).get("saved_objects", [])
except Exception:
    sys.exit(0)
want = os.environ["PATRON"]
for o in objs:
    if o.get("attributes", {}).get("title") == want:
        print(o["id"]); break
')
  if [[ -z "$id" ]]; then
    warn "index pattern ${patron} no existe todavía"
    return 0
  fi

  # Lista de campos derivada del mapping actual del índice.
  local campos
  campos=$(curl -sS -G "${OSD_URL}/api/index_patterns/_fields_for_wildcard" \
            --data-urlencode "pattern=${patron}" \
            --data-urlencode 'meta_fields=_source' --data-urlencode 'meta_fields=_id' \
            --data-urlencode 'meta_fields=_type' --data-urlencode 'meta_fields=_index' \
            --data-urlencode 'meta_fields=_score' 2>/dev/null \
          | python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["fields"]))' 2>/dev/null)
  if [[ -z "$campos" ]]; then
    warn "no se pudo leer el mapping de ${patron} (¿aún sin índices?)"
    return 0
  fi

  local n
  n=$(echo "$campos" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))')

  local code
  code=$(python3 -c '
import json, sys
print(json.dumps({"attributes": {"fields": sys.stdin.read()}}))
' <<< "$campos" | curl -sS -o /tmp/bootstrap-resp.json -w '%{http_code}' \
      -X PUT "${OSD_URL}/api/saved_objects/index-pattern/${id}" \
      -H 'Content-Type: application/json' -H 'osd-xsrf: true' --data-binary @- 2>/dev/null)

  if [[ "$code" =~ ^2 ]]; then
    ok "${patron}: ${n} campos"
  else
    err "${patron}: no se pudo refrescar (HTTP $code)"
    echo -e "    ${C_GRAY}$(head -c 300 /tmp/bootstrap-resp.json)${N}"
    (( FAILURES++ ))
  fi
}

refrescar_campos "logs-glamour-*"
refrescar_campos "ventas-glamour-*"
refrescar_campos "otel-v1-apm-span-*"

# ── Resumen ────────────────────────────────────────────────────────────────
echo
if (( FAILURES == 0 )); then
  echo -e "${C_GREEN}✓ Bootstrap completo${N}"
  echo -e "  ${C_CYAN}UI:${N} ${OSD_URL}"
else
  echo -e "${C_RED}✗ Bootstrap terminó con ${FAILURES} error(es)${N}"
  exit 1
fi
