#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  diag_logs.sh — diagnóstico rápido del pipeline de logs
#
#  Comprueba:
#   1. Loki y Grafana están corriendo
#   2. El sink de cada backend Go está habilitado
#   3. El middleware de Observability está instalado (busca "loki sink enabled")
#   4. Los procesos de backend están vivos
#   5. Conteos en vivo por servicio (5 min)
#   6. Genera tráfico de prueba si --traffic
#   7. Imprime las URLs de los dashboards
#
#  Uso:
#    ./diag_logs.sh            # solo diagnóstico
#    ./diag_logs.sh --traffic  # diagnóstico + generar tráfico de prueba
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail

C_RED='\033[38;5;196m'; C_GREEN='\033[38;5;46m'; C_YELLOW='\033[38;5;226m'
C_CYAN='\033[38;5;51m'; C_GRAY='\033[38;5;240m'; B='\033[1m'; N='\033[0m'

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR="${PROJECT_DIR}/logs"
PID_DIR="${PROJECT_DIR}/.pids"
LOKI_URL="${LOKI_URL:-http://localhost:3100}"
GRAFANA_URL="${GRAFANA_URL:-http://localhost:3050}"
START_SCRIPT="${PROJECT_DIR}/ops/start.sh"

ok()   { echo -e "${C_GREEN}  ✓${N} $*"; }
fail() { echo -e "${C_RED}  ✗${N} $*"; }
warn() { echo -e "${C_YELLOW}  !${N} $*"; }
info() { echo -e "${C_GRAY}  ·${N} $*"; }

echo ""
echo -e "${B}GLAMOUR — Diagnóstico de logs${N}"
echo -e "${C_GRAY}  Loki:    ${LOKI_URL}${N}"
echo -e "${C_GRAY}  Grafana: ${GRAFANA_URL}${N}"
echo ""

# 1. Contenedores
echo -e "${B}1. Contenedores Docker${N}"
for c in glamour-loki glamour-grafana; do
  if docker ps --format '{{.Names}}' 2>/dev/null | grep -q "^${c}$"; then
    ok "$c corriendo"
  else
    fail "$c NO corriendo"
  fi
done
echo ""

# 2. Servicios del orquestador
echo -e "${B}2. Servicios del orquestador${N}"
for s in backend pos-backend storefront admin-panel pos-frontend; do
  pid_file="${PID_DIR}/${s}.pid"
  pid=$(cat "$pid_file" 2>/dev/null)
  if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
    ok "$s (PID $pid)"
  else
    fail "$s (no PID file o proceso muerto)"
  fi
done
echo ""

# 3. Sink habilitado en cada backend
echo -e "${B}3. Loki sink habilitado en cada backend${N}"
for s in backend pos-backend; do
  log_file="${LOG_DIR}/${s}.log"
  if [[ -f "$log_file" ]]; then
    if grep -q "loki sink enabled" "$log_file"; then
      ok "${s}: sink enabled"
    elif grep -q "loki sink disabled" "$log_file"; then
      fail "${s}: sink DISABLED (LOKI_URL vacía en .env)"
    else
      warn "${s}: no se encontro 'loki sink' en boot (binario desactualizado?)"
    fi
  else
    warn "${s}: no hay log file"
  fi
done
echo ""

# 4. Conteos en vivo
echo -e "${B}4. Conteos en vivo (últimos 5 min)${N}"
NOW=$(date +%s); START=$((NOW-300))
for svc in glamour-api glamour-pos storefront-next admin-panel pos-frontend orchestrator; do
  url="{\"query\":\"{service=\\\"${svc}\\\"}\",\"start\":\"${START}\",\"end\":\"${NOW}\",\"limit\":1}"
  count=$(curl -s -G "${LOKI_URL}/loki/api/v1/query_range" \
    --data-urlencode "query={service=\"${svc}\"}" \
    --data-urlencode "start=${START}" \
    --data-urlencode "end=${NOW}" 2>/dev/null | python3 -c "
import json,sys
try:
  d=json.load(sys.stdin); r=d.get('data',{}).get('result',[])
  print(sum(len(x.get('values',[])) for x in r))
except: print(0)
" 2>/dev/null)
  if [[ "$count" -gt 0 ]]; then
    ok "${svc}: ${count} logs"
  elif [[ "$svc" == "storefront-next" || "$svc" == "admin-panel" || "$svc" == "pos-frontend" || "$svc" == "orchestrator" ]]; then
    info "${svc}: ${count} logs (esperado si no hay trafico del browser)"
  else
    fail "${svc}: ${count} logs — backend no esta emitiendo!"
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
  sleep 4
  echo ""
fi

# 6. Dashboards
echo -e "${B}6. Dashboards Grafana${N}"
ok "Command Center:  ${GRAFANA_URL}/d/glamour-command-center"
ok "Live Logs:       ${GRAFANA_URL}/d/glamour-logs"
ok "Requests:        ${GRAFANA_URL}/d/glamour-requests"
ok "Errors:          ${GRAFANA_URL}/d/glamour-errors"
ok "Services:        ${GRAFANA_URL}/d/glamour-services"
ok "Business KPIs:   ${GRAFANA_URL}/d/glamour-business"
ok "PII Audit:       ${GRAFANA_URL}/d/glamour-pii"
ok "Sink Health:     ${GRAFANA_URL}/d/glamour-sink"
ok "Funnel:          ${GRAFANA_URL}/d/glamour-funnel"
echo ""

# 7. Resumen
echo -e "${B}¿Algo fallo?${N}"
echo -e "  1. Si el sink esta disabled: verifica ${PROJECT_DIR}/glamour-go/.env (LOKI_URL)"
echo -e "  2. Si el binario esta desactualizado: cd ${PROJECT_DIR}/glamour-go && go build -o bin/glamour-{api,pos} ./cmd/{api,pos}"
echo -e "  3. Si un servicio no arranca: ./start.sh restart"
echo -e "  4. Si no ves logs en Grafana: abre el dashboard 'Live Logs' y verifica el time range (1h)"
echo ""
