#!/usr/bin/env bash
#
# Configura Connection (ClickHouse) y 4 Sources OTel en HyperDX v2 self-hosted.
# Idempotente: si ya existe la connection Default, la reutiliza; las sources
# siempre se recrean con los IDs correctos.
#
set -euo pipefail

HYPERDX_URL="${HYPERDX_URL:-http://localhost:8000}"
HYPERDX_API_KEY="${HYPERDX_API_KEY:?export HYPERDX_API_KEY primero}"
CH_HOST="${CH_HOST:-http://hyperdx-clickhouse:8123}"
CH_USER="${CH_USER:-default}"
CH_PASS="${CH_PASS:-}"
DB="${DB:-default}"

auth=(-H "Authorization: Bearer ${HYPERDX_API_KEY}" -H "Content-Type: application/json")
api() { curl -fsS "${auth[@]}" "$@"; }
jsql() { jq -r "$1" 2>/dev/null; }

echo "== health =="
api "${HYPERDX_URL}/api/health" | jq -c .
echo

echo "== connections existentes =="
existing=$(api "${HYPERDX_URL}/api/v2/connections")
echo "$existing" | jq '.data | map({id, name, host})'
echo

CONN_ID=$(echo "$existing" | jsql ".data[] | select(.host == \"${CH_HOST}\" and .username == \"${CH_USER}\") | .id" | head -1)

if [[ -z "${CONN_ID}" || "${CONN_ID}" == "null" ]]; then
  echo "== creando connection Default -> ${CH_HOST} =="
  CONN_ID=$(api "${HYPERDX_URL}/api/v2/connections" -X POST -d "$(cat <<EOF
{
  "name": "Default",
  "host": "${CH_HOST}",
  "username": "${CH_USER}",
  "password": "${CH_PASS}"
}
EOF
)" | jsql '.data.id')
  echo "  -> id=${CONN_ID}"
else
  echo "== connection Default ya existe: ${CONN_ID} =="
fi

echo
echo "== purgando sources existentes =="
api "${HYPERDX_URL}/api/v2/sources" | jq -r '.data[].id' | while read -r id; do
  [[ -n "$id" && "$id" != "null" ]] && api -X DELETE "${HYPERDX_URL}/api/v2/sources/${id}" >/dev/null && echo "  - deleted ${id}"
done
echo

create() {
  local kind="$1" name="$2" body="$3"
  local id
  id=$(api "${HYPERDX_URL}/api/v2/sources" -X POST -d "$body" | jsql '.data.id // empty')
  printf "  + %-8s %-10s -> %s\n" "$kind" "$name" "${id:-ERROR}"
}

echo "== creando sources =="

create log Logs "$(cat <<EOF
{
  "name": "Logs",
  "kind": "log",
  "connection": "${CONN_ID}",
  "from": { "databaseName": "${DB}", "tableName": "otel_logs" },
  "defaultTableSelectExpression": "Timestamp, ServiceName, SeverityText, Body",
  "timestampValueExpression": "Timestamp",
  "serviceNameExpression": "ServiceName",
  "severityTextExpression": "SeverityText",
  "bodyExpression": "Body",
  "implicitColumnExpression": "Body",
  "eventAttributesExpression": "LogAttributes",
  "resourceAttributesExpression": "ResourceAttributes",
  "traceIdExpression": "TraceId",
  "spanIdExpression": "SpanId"
}
EOF
)"

create trace Traces "$(cat <<EOF
{
  "name": "Traces",
  "kind": "trace",
  "connection": "${CONN_ID}",
  "from": { "databaseName": "${DB}", "tableName": "otel_traces" },
  "defaultTableSelectExpression": "Timestamp, ServiceName, SpanName, Duration, StatusCode",
  "timestampValueExpression": "Timestamp",
  "durationExpression": "Duration",
  "durationPrecision": "ns",
  "traceIdExpression": "TraceId",
  "spanIdExpression": "SpanId",
  "parentSpanIdExpression": "ParentSpanId",
  "spanNameExpression": "SpanName",
  "serviceNameExpression": "ServiceName",
  "statusCodeExpression": "StatusCode",
  "statusMessageExpression": "StatusMessage",
  "spanAttributesExpression": "SpanAttributes",
  "resourceAttributesExpression": "ResourceAttributes",
  "implicitColumnExpression": "SpanName"
}
EOF
)"

create metric Metrics "$(cat <<EOF
{
  "name": "Metrics",
  "kind": "metric",
  "connection": "${CONN_ID}",
  "from": { "databaseName": "${DB}" },
  "metricTables": {
    "gauge": "otel_metrics_gauge",
    "sum": "otel_metrics_sum",
    "histogram": "otel_metrics_histogram",
    "summary": "otel_metrics_summary",
    "exponential histogram": "otel_metrics_exponential_histogram"
  },
  "timestampValueExpression": "TimeUnix",
  "resourceAttributesExpression": "ResourceAttributes"
}
EOF
)"

create session Sessions "$(cat <<EOF
{
  "name": "Sessions",
  "kind": "session",
  "connection": "${CONN_ID}",
  "from": { "databaseName": "${DB}", "tableName": "hyperdx_sessions" },
  "defaultTableSelectExpression": "TimestampTime, ServiceName, SessionId, UserId",
  "timestampValueExpression": "TimestampTime"
}
EOF
)"

echo
echo "== estado final =="
api "${HYPERDX_URL}/api/v2/sources" | jq '.data | map({id, kind, name, from: .from.tableName // "-"})'
