#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  diag_logs.sh — diagnóstico rápido del pipeline de logs
#
#  Comprueba:
#    1. HyperDX + ClickHouse + OTel collector están corriendo
#    2. Los backends Go están exportando vía OTLP
#    3. Los logs llegan a ClickHouse (conteos por servicio en los
#       últimos 5 min)
#    4. Genera tráfico de prueba si --traffic
#    5. Imprime las URLs de la UI y los endpoints de debugging
#
#  Uso:
#    ./diag_logs.sh            # solo diagnóstico
#    ./diag_logs.sh --traffic  # diagnóstico + generar tráfico de prueba
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail

C_RED='\033[38;5;196m'; C_GREEN='\033[38;5;46m'; C_YELLOW='\033[38;5;226m'
C_CYAN='\033[38;5;51m'; C_GRAY='\033[38;5;240m'; B='\033[1m'; N='\033[0m'

HYPERDX_URL="${HYPERDX_URL:-http://localhost:8080}"
HYPERDX_API="${HYPERDX_API:-http://localhost:8000}"
CLICKHOUSE_URL="${CLICKHOUSE_URL:-http://localhost:8123}"
OTEL_INGEST="${OTEL_INGEST:-http://localhost:4318}"

ok()   { echo -e "${C_GREEN}  ✓${N} $*"; }
fail() { echo -e "${C_RED}  ✗${N} $*"; }
warn() { echo -e "${C_YELLOW}  !${N} $*"; }
info() { echo -e "${C_GRAY}  ·${N} $*"; }

echo ""
echo -e "${B}GLAMOUR — Diagnóstico de logs (HyperDX + OTel)${N}"
echo -e "${C_GRAY}  HyperDX UI:    ${HYPERDX_URL}${N}"
echo -e "${C_GRAY}  HyperDX API:   ${HYPERDX_API}${N}"
echo -e "${C_GRAY}  ClickHouse:    ${CLICKHOUSE_URL}${N}"
echo -e "${C_GRAY}  OTel ingest:   ${OTEL_INGEST}${N}"
echo ""

# 1. Contenedores
echo -e "${B}1. Contenedores de observabilidad${N}"
for c in glamour-hyperdx; do
  if docker ps --format '{{.Names}}' 2>/dev/null | grep -q "^${c}$"; then
    status=$(docker ps --format '{{.Status}}' --filter "name=^${c}$")
    ok "$c ($status)"
  else
    fail "$c NO corriendo"
  fi
done
echo ""

# 2. OTLP endpoint
echo -e "${B}2. OpenTelemetry collector${N}"
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "${OTEL_INGEST}/v1/logs" 2>&1 || echo 000)
if [[ "$code" == "405" || "$code" == "415" || "$code" == "400" ]]; then
  ok "OTLP HTTP en :4318 responde (cualquier 4xx confirma que el endpoint está vivo)"
else
  fail "OTLP collector no responde (HTTP $code)"
fi
echo ""

# 3. ClickHouse directo
echo -e "${B}3. ClickHouse${N}"
count=$(curl -s "${CLICKHOUSE_URL}/" --data "SELECT count() FROM otel_logs" 2>/dev/null)
if [[ -n "$count" && "$count" != "0" ]]; then
  ok "ClickHouse: $count logs totales en otel_logs"
else
  warn "ClickHouse: 0 logs (normal en stack recién levantado)"
fi
echo ""

# 4. Conteos por servicio (últimos 5 min)
echo -e "${B}4. Logs por servicio (últimos 5 min)${N}"
NOW=$(date +%s); START=$((NOW-300))
for svc in glamour-api glamour-pos; do
  c=$(curl -s "${CLICKHOUSE_URL}/" --data "
    SELECT count()
    FROM otel_logs
    WHERE ServiceName = '${svc}'
      AND Timestamp >= toDateTime(${START})
  " 2>/dev/null)
  if [[ -n "$c" && "$c" -gt 0 ]] 2>/dev/null; then
    ok "${svc}: ${c} logs"
  else
    fail "${svc}: ${c} logs — backend no está emitiendo!"
  fi
done
echo ""

# 5. Tráfico opcional
if [[ "${1:-}" == "--traffic" ]]; then
  echo -e "${B}5. Generando tráfico de prueba${N}"
  for i in 1 2 3 4 5; do
    curl -sf "http://localhost:6010/api/v1/products?limit=1" -o /dev/null && ok "GET /api/v1/products (6010)" || fail "GET 6010"
    curl -sf "http://localhost:6001/api/v1/products?limit=1" -o /dev/null && ok "GET /api/v1/products (6001)" || fail "GET 6001"
    curl -sf "http://localhost:6010/health" -o /dev/null && ok "GET /health (6010)" || true
  done
  sleep 5
  echo ""
fi

# 6. URLs
echo -e "${B}6. UI + endpoints útiles${N}"
ok "HyperDX UI:        ${HYPERDX_URL}/"
ok "HyperDX Search:    ${HYPERDX_URL}/search"
ok "HyperDX Dashboards: ${HYPERDX_URL}/dashboards"
ok "ClickHouse:        ${CLICKHOUSE_URL}/ (SELECT sobre otel_logs)"
ok "OTLP HTTP ingest:  ${OTEL_INGEST}/v1/logs"
echo ""

# 7. Resumen
echo -e "${B}¿Algo falló?${N}"
echo -e "  1. Si el sink está disabled: verifica OTEL_EXPORTER_OTLP_ENDPOINT en glamour-go/.env"
echo -e "  2. Si no ves logs: abre ${HYPERDX_URL}/search y verifica time range (1h)"
echo -e "  3. Si los backends no arrancan: ./start.sh restart"
echo -e "  4. Para queries SQL directas: curl '${CLICKHOUSE_URL}/' --data 'SELECT count() FROM otel_logs'"
echo ""
