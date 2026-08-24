#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  diag_logs.sh — diagnóstico rápido del pipeline de observabilidad
#
#  Comprueba, en orden de flujo:
#    1. Los contenedores del stack están arriba y sanos
#    2. Los backends Go exportan (sink OTel + tracer habilitados)
#    3. Vector recibe y entrega (contadores de su API GraphQL)
#    4. Los logs llegan a OpenSearch (conteo por servicio, últimos 5 min)
#    5. Las métricas llegan a Prometheus
#    6. Las trazas llegan a OpenSearch y correlacionan con los logs
#
#  Uso:
#    ./diag_logs.sh            # solo diagnóstico
#    ./diag_logs.sh --traffic  # diagnóstico + generar tráfico de prueba
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail

C_RED=$'\033[38;5;196m'; C_GREEN=$'\033[38;5;46m'; C_YELLOW=$'\033[38;5;226m'
C_CYAN=$'\033[38;5;51m'; C_GRAY=$'\033[38;5;240m'; B=$'\033[1m'; N=$'\033[0m'

OPENSEARCH_URL="${OPENSEARCH_URL:-http://localhost:9200}"
OSD_URL="${OSD_URL:-http://localhost:5601}"
PROMETHEUS_URL="${PROMETHEUS_URL:-http://localhost:9090}"
VECTOR_API="${VECTOR_API:-http://localhost:8686}"
API_URL="${API_URL:-http://localhost:6010}"
POS_URL="${POS_URL:-http://localhost:6001}"

ok()   { echo -e "  ${C_GREEN}✓${N} $*"; }
bad()  { echo -e "  ${C_RED}✗${N} $*"; }
warn() { echo -e "  ${C_YELLOW}!${N} $*"; }
head_() { echo -e "\n${C_CYAN}${B}▸ $*${N}"; }

# jq_get <expresión python sobre `d`> — evita depender de jq
jq_get() { python3 -c "import json,sys
try:
    d=json.load(sys.stdin)
    print($1)
except Exception:
    print('')" 2>/dev/null; }

echo -e "${C_CYAN}${B}═══ Diagnóstico de observabilidad — GLAMOUR ═══${N}"

# ── 1. Contenedores ────────────────────────────────────────────────────────
head_ "Contenedores"
for c in glamour-opensearch glamour-osd glamour-vector glamour-prometheus glamour-data-prepper; do
  state=$(docker inspect "$c" --format '{{.State.Status}}' 2>/dev/null)
  health=$(docker inspect "$c" --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}sin healthcheck{{end}}' 2>/dev/null)
  if [[ "$state" == "running" ]]; then
    ok "$c — $health"
  else
    bad "$c — ${state:-no existe}"
  fi
done

# ── 2. Backends Go ─────────────────────────────────────────────────────────
head_ "Backends Go"
for pair in "api:${API_URL}" "pos:${POS_URL}"; do
  name="${pair%%:*}"; url="${pair#*:}"
  if curl -fsS -o /dev/null --max-time 5 "${url}/health" 2>/dev/null; then
    ok "glamour-${name} responde en ${url}"
  else
    bad "glamour-${name} NO responde en ${url}"
  fi
done
echo -e "  ${C_GRAY}(el sink OTel y el tracer se loguean al arrancar: 'otel sink enabled' / 'otel tracing enabled')${N}"

# ── 3. Vector ──────────────────────────────────────────────────────────────
head_ "Vector"
if curl -fsS --max-time 5 "${VECTOR_API}/health" >/dev/null 2>&1; then
  ok "API de Vector viva"
  curl -sS -X POST "${VECTOR_API}/graphql" -H 'Content-Type: application/json' \
    -d '{"query":"{ sources { edges { node { componentId metrics { receivedEventsTotal { receivedEventsTotal } } } } } sinks { edges { node { componentId metrics { receivedEventsTotal { receivedEventsTotal } } } } } }"}' \
    2>/dev/null | python3 -c "
import json,sys
try: d=json.load(sys.stdin)['data']
except Exception: sys.exit()
for kind in ('sources','sinks'):
    for e in d[kind]['edges']:
        n=e['node']; m=(n['metrics'].get('receivedEventsTotal') or {}).get('receivedEventsTotal')
        print(f'    {kind[:-1]:8} {n[\"componentId\"]:18} eventos={m}')" 2>/dev/null
  errs=$(docker logs --since 10m glamour-vector 2>&1 | grep -ci 'timed out' || true)
  [[ "${errs:-0}" -gt 0 ]] && warn "${errs} timeouts del sink en los últimos 10 min" || ok "sin timeouts del sink (10 min)"
else
  bad "API de Vector no responde en ${VECTOR_API}"
fi

# ── 4. Logs en OpenSearch ──────────────────────────────────────────────────
head_ "Logs en OpenSearch"
health=$(curl -sS --max-time 5 "${OPENSEARCH_URL}/_cluster/health" 2>/dev/null | jq_get 'd["status"]')
[[ -n "$health" ]] && ok "cluster: ${health}" || bad "OpenSearch no responde en ${OPENSEARCH_URL}"

total=$(curl -sS "${OPENSEARCH_URL}/logs-glamour-*/_count" 2>/dev/null | jq_get 'd["count"]')
[[ -n "$total" && "$total" != "0" ]] && ok "${total} documentos en logs-glamour-*" || warn "sin documentos en logs-glamour-*"

echo -e "  ${C_GRAY}últimos 5 minutos, por servicio:${N}"
curl -sS "${OPENSEARCH_URL}/logs-glamour-*/_search" -H 'Content-Type: application/json' \
  -d '{"size":0,"query":{"range":{"timestamp":{"gte":"now-5m"}}},"aggs":{"s":{"terms":{"field":"service"}},"l":{"terms":{"field":"level"}}}}' \
  2>/dev/null | python3 -c "
import json,sys
try: a=json.load(sys.stdin)['aggregations']
except Exception: sys.exit()
svc={b['key']:b['doc_count'] for b in a['s']['buckets']}
lvl={b['key']:b['doc_count'] for b in a['l']['buckets']}
print('    servicios:', svc or '(nada)')
print('    niveles:  ', lvl or '(nada)')" 2>/dev/null

# ── 5. Métricas ────────────────────────────────────────────────────────────
head_ "Métricas en Prometheus"
n=$(curl -sS --max-time 5 "${PROMETHEUS_URL}/api/v1/query?query=http_request_duration_seconds_count" 2>/dev/null | jq_get 'len(d["data"]["result"])')
[[ -n "$n" && "$n" != "0" ]] && ok "${n} series de http_request_duration_seconds_count" || warn "sin series (¿Vector alcanza /metrics de los backends?)"

# ── 6. Trazas ──────────────────────────────────────────────────────────────
head_ "Trazas"
spans=$(curl -sS "${OPENSEARCH_URL}/otel-v1-apm-span-*/_count" 2>/dev/null | jq_get 'd["count"]')
[[ -n "$spans" && "$spans" != "0" ]] && ok "${spans} spans" || warn "sin spans (¿OTEL_EXPORTER_OTLP_TRACES_ENDPOINT configurado?)"
edges=$(curl -sS "${OPENSEARCH_URL}/otel-v1-apm-service-map/_count" 2>/dev/null | jq_get 'd["count"]')
[[ -n "$edges" && "$edges" != "0" ]] && ok "${edges} entradas en el mapa de servicios" || warn "mapa de servicios vacío"

tid=$(curl -sS "${OPENSEARCH_URL}/logs-glamour-*/_search" -H 'Content-Type: application/json' \
  -d '{"size":1,"query":{"exists":{"field":"trace_id"}},"_source":["trace_id"]}' 2>/dev/null \
  | jq_get 'd["hits"]["hits"][0]["_source"]["trace_id"]')
if [[ -n "$tid" ]]; then
  n=$(curl -sS "${OPENSEARCH_URL}/otel-v1-apm-span-*/_search" -H 'Content-Type: application/json' \
      -d "{\"query\":{\"term\":{\"traceId\":\"${tid}\"}}}" 2>/dev/null | jq_get 'd["hits"]["total"]["value"]')
  [[ -n "$n" && "$n" != "0" ]] && ok "correlación log→traza OK (${tid} → ${n} spans)" \
                               || warn "hay trace_id en logs pero no spans que coincidan"
else
  warn "ningún log lleva trace_id"
fi

# ── 7. Tráfico de prueba ───────────────────────────────────────────────────
if [[ "${1:-}" == "--traffic" ]]; then
  head_ "Generando tráfico de prueba"
  for _ in $(seq 1 10); do
    curl -s -o /dev/null "${API_URL}/api/v1/brands"
    curl -s -o /dev/null "${API_URL}/api/v1/products?limit=3"
  done
  curl -s -o /dev/null "${API_URL}/api/v1/noexiste-404"   # genera un 404
  curl -s -o /dev/null "${API_URL}/api/v1/users"          # genera un 401
  ok "22 peticiones enviadas (incluye un 404 y un 401)"
  echo -e "  ${C_GRAY}esperar ~15s a que Vector haga el batch y OpenSearch refresque${N}"
fi

# ── URLs ───────────────────────────────────────────────────────────────────
head_ "Dónde mirar"
echo -e "  ${C_CYAN}UI (Dashboards):${N}  ${OSD_URL}"
echo -e "  ${C_GRAY}  Discover        → buscar en logs-glamour-*${N}"
echo -e "  ${C_GRAY}  Trace Analytics → waterfall y mapa de servicios${N}"
echo -e "  ${C_GRAY}  Alerting        → 11 monitors${N}"
echo -e "  ${C_CYAN}OpenSearch:${N}       ${OPENSEARCH_URL}"
echo -e "  ${C_CYAN}Prometheus:${N}       ${PROMETHEUS_URL}"
echo -e "  ${C_CYAN}Vector:${N}           ${VECTOR_API}"
echo
echo -e "  ${C_GRAY}Ver el pipeline en vivo:${N}"
echo -e "  ${C_GRAY}  docker exec glamour-vector vector top --url http://localhost:8686/graphql${N}"
echo -e "  ${C_GRAY}  docker exec glamour-vector vector tap --url http://localhost:8686/graphql redact${N}"
