#!/usr/bin/env bash
#
# Bootstrap of the GLAMOUR observability stack.
#
# Idempotent: it can be run as many times as needed. It applies:
#   1. Logs index template           (mappings of logs-glamour-*)
#   2. ISM policy                    (7d retention)
#   3. Prometheus datasource in OSD  (for metrics with PromQL)
#   4. Index patterns in OSD         (logs-glamour-*, otel-v1-apm-span-*)
#
# Usage:
#   ./ops/observability/bootstrap.sh
#
# Variables:
#   OPENSEARCH_URL   default http://localhost:9200
#   OSD_URL          default http://localhost:5601
#   PROMETHEUS_URL   default http://prometheus:9090   (resolved from OSD)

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

# wait_for <url> <name> [tries]
wait_for() {
  local url=$1 name=$2 tries=${3:-40}
  local i=0
  while (( i < tries )); do
    if curl -fsS -o /dev/null "$url" 2>/dev/null; then
      ok "$name is responding"
      return 0
    fi
    (( i++ ))
    sleep 3
  done
  err "$name did not respond after $(( tries * 3 ))s ($url)"
  (( FAILURES++ ))
  return 1
}

# saved_object_exists <type> <title>
#
# Lists ALL the saved objects of the type and compares titles in Python. The
# API's `search` parameter is not used: with titles that contain `*` (the
# index patterns) the wildcard is interpreted as a search wildcard and
# returns 0 results, which made the script create duplicates on
# every run.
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

# put_json <method> <url> <file> <description>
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

echo -e "${C_CYAN}═══ GLAMOUR observability bootstrap ═══${N}"
echo -e "${C_GRAY}  OpenSearch: ${OPENSEARCH_URL}${N}"
echo -e "${C_GRAY}  Dashboards: ${OSD_URL}${N}"

# ── 1. Wait for the services to be up ──────────────────────────────────────
step "Waiting for services"
wait_for "${OPENSEARCH_URL}/_cluster/health" "OpenSearch"
wait_for "${OSD_URL}/api/status" "OpenSearch Dashboards"

# ── 2. Logs index template ─────────────────────────────────────────────────
step "Logs index template"
put_json PUT "${OPENSEARCH_URL}/_index_template/logs-glamour" \
  "${SCRIPT_DIR}/opensearch/index-templates/logs-glamour.json" \
  "template logs-glamour applied"

# Sales: a separate index, WITHOUT the 7-day ISM policy — an accounting history
# cannot self-destruct every week.
put_json PUT "${OPENSEARCH_URL}/_index_template/ventas-glamour" \
  "${SCRIPT_DIR}/opensearch/index-templates/ventas-glamour.json" \
  "template ventas-glamour applied"

# Traces: force 0 replicas. Data Prepper creates its indices with 1, which in a
# single-node cluster stays unassigned and leaves the status at 'yellow'.
put_json PUT "${OPENSEARCH_URL}/_index_template/glamour-traces-replicas" \
  "${SCRIPT_DIR}/opensearch/index-templates/traces-replicas.json" \
  "trace replicas template applied"

# Indices already created do not inherit the template: they are adjusted live.
curl -sS -o /dev/null -X PUT "${OPENSEARCH_URL}/otel-v1-apm-span-*,otel-v1-apm-service-map/_settings" \
  -H 'Content-Type: application/json' \
  -d '{"index":{"number_of_replicas":0}}' 2>/dev/null \
  && ok "replicas adjusted on the existing trace indices"

# ── 3. ISM retention policy ────────────────────────────────────────────────
#
# The ISM API returns 409 if the policy already exists: in that case it has to
# be updated by passing seq_no/primary_term. It is solved by reading the current
# version and retrying with the concurrency parameters.
step "Retention policy (7d)"
ISM_URL="${OPENSEARCH_URL}/_plugins/_ism/policies/glamour-logs-retention"
ISM_FILE="${SCRIPT_DIR}/opensearch/ism-policies/logs-retention.json"

existing=$(curl -sS "$ISM_URL" 2>/dev/null)
if echo "$existing" | grep -q '"_seq_no"'; then
  seq_no=$(echo "$existing" | python3 -c 'import json,sys; print(json.load(sys.stdin)["_seq_no"])' 2>/dev/null)
  primary_term=$(echo "$existing" | python3 -c 'import json,sys; print(json.load(sys.stdin)["_primary_term"])' 2>/dev/null)
  if [[ -n "$seq_no" && -n "$primary_term" ]]; then
    put_json PUT "${ISM_URL}?if_seq_no=${seq_no}&if_primary_term=${primary_term}" \
      "$ISM_FILE" "policy updated (seq_no=${seq_no})"
  else
    warn "could not read seq_no; existing policy left unchanged"
  fi
else
  put_json PUT "$ISM_URL" "$ISM_FILE" "policy created"
fi

# ── 4. Prometheus datasource in OSD ────────────────────────────────────────
#
# Allows querying metrics with PromQL from the Metrics section of OSD.
# The saved object is of type `data-source`; it is looked up by title so it is
# not duplicated on every run.
step "Prometheus datasource in Dashboards"
if saved_object_exists "data-source" "glamour-prometheus"; then
  ok "Prometheus datasource already existed"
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
    ok "Prometheus datasource registered"
  else
    # Not fatal: the logs dashboards work just the same, and the datasource
    # can be created by hand in Dashboards → Data sources.
    warn "could not register the datasource (HTTP $code) — create it by hand in OSD"
    echo -e "    ${C_GRAY}$(head -c 300 /tmp/bootstrap-resp.json)${N}"
  fi
fi

# ── 5. Index patterns in OSD ───────────────────────────────────────────────
step "Index patterns"
create_index_pattern() {
  local pattern=$1 time_field=$2

  if saved_object_exists "index-pattern" "$pattern"; then
    ok "index pattern ${pattern} already existed"
    return 0
  fi

  local code
  code=$(curl -sS -o /tmp/bootstrap-resp.json -w '%{http_code}' \
    -X POST "${OSD_URL}/api/saved_objects/index-pattern" \
    -H 'Content-Type: application/json' \
    -H 'osd-xsrf: true' \
    -d "{\"attributes\":{\"title\":\"${pattern}\",\"timeFieldName\":\"${time_field}\"}}" 2>/dev/null)
  if [[ "$code" =~ ^2 ]]; then
    ok "index pattern ${pattern} created"
  else
    warn "index pattern ${pattern} not created (HTTP $code) — usually because there is no data yet"
  fi
}

create_index_pattern "logs-glamour-*" "timestamp"
create_index_pattern "ventas-glamour-*" "timestamp"
create_index_pattern "otel-v1-apm-span-*" "startTime"


# ── 6. Refresh the field list of the index patterns ────────────────────────
#
# OSD stores in the saved object a COPY of the index fields. Adding a
# field to the mapping does not update it: the panels that use it fail with
# "Could not locate that index-pattern-field (id: …)". It happens every time a
# new field is added (e.g. the business event ones), so the refresh
# goes here and not in a manual step that gets forgotten.
step "Refreshing index pattern fields"
refresh_fields() {
  local pattern=$1

  local id
  id=$(curl -sS -G "${OSD_URL}/api/saved_objects/_find" \
        --data-urlencode 'type=index-pattern' --data-urlencode 'per_page=1000' 2>/dev/null \
      | PATTERN="$pattern" python3 -c '
import json, os, sys
try:
    objs = json.load(sys.stdin).get("saved_objects", [])
except Exception:
    sys.exit(0)
want = os.environ["PATTERN"]
for o in objs:
    if o.get("attributes", {}).get("title") == want:
        print(o["id"]); break
')
  if [[ -z "$id" ]]; then
    warn "index pattern ${pattern} does not exist yet"
    return 0
  fi

  # Field list derived from the index's current mapping.
  local fields
  fields=$(curl -sS -G "${OSD_URL}/api/index_patterns/_fields_for_wildcard" \
            --data-urlencode "pattern=${pattern}" \
            --data-urlencode 'meta_fields=_source' --data-urlencode 'meta_fields=_id' \
            --data-urlencode 'meta_fields=_type' --data-urlencode 'meta_fields=_index' \
            --data-urlencode 'meta_fields=_score' 2>/dev/null \
          | python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["fields"]))' 2>/dev/null)
  if [[ -z "$fields" ]]; then
    warn "could not read the mapping of ${pattern} (no indices yet?)"
    return 0
  fi

  local n
  n=$(echo "$fields" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))')

  local code
  code=$(python3 -c '
import json, sys
print(json.dumps({"attributes": {"fields": sys.stdin.read()}}))
' <<< "$fields" | curl -sS -o /tmp/bootstrap-resp.json -w '%{http_code}' \
      -X PUT "${OSD_URL}/api/saved_objects/index-pattern/${id}" \
      -H 'Content-Type: application/json' -H 'osd-xsrf: true' --data-binary @- 2>/dev/null)

  if [[ "$code" =~ ^2 ]]; then
    ok "${pattern}: ${n} fields"
  else
    err "${pattern}: could not refresh (HTTP $code)"
    echo -e "    ${C_GRAY}$(head -c 300 /tmp/bootstrap-resp.json)${N}"
    (( FAILURES++ ))
  fi
}

refresh_fields "logs-glamour-*"
refresh_fields "ventas-glamour-*"
refresh_fields "otel-v1-apm-span-*"

# ── Summary ────────────────────────────────────────────────────────────────
echo
if (( FAILURES == 0 )); then
  echo -e "${C_GREEN}✓ Bootstrap complete${N}"
  echo -e "  ${C_CYAN}UI:${N} ${OSD_URL}"
else
  echo -e "${C_RED}✗ Bootstrap finished with ${FAILURES} error(s)${N}"
  exit 1
fi
