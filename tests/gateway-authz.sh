#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  gateway-authz.sh — authorization matrix against Kong (:8000)
#
#  Checks that the gateway is deny-by-default and that it validates audience,
#  maximum lifetime, signature and the token in the URL. It tells who rejected
#  by looking at X-Kong-Upstream-Latency: if missing, the request did NOT reach the backend.
#
#    ops/tests/gateway-authz.sh                 # against localhost:8000
#    DIRECTO=1 ops/tests/gateway-authz.sh       # also tests the bypass to :6010/:6001
#
#  Requests tokens via client_credentials from Authentik with the secrets in
#  glamour-go/.env (it prints none of them).
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
GW="${GW:-http://localhost:8000}"
IDP="${IDP:-http://localhost:9000}"
ORIGIN="${ORIGIN:-http://localhost:3000}"

read_env() {
  local key="$1"
  grep -E "^${key}=" "$ROOT/glamour-go/.env" | tail -1 | cut -d= -f2-
}

token_cc() {
  local client="$1" secret="$2" scope="${3:-openid}"
  curl -fsS -m 10 -X POST "$IDP/application/o/token/" \
    -d grant_type=client_credentials -d client_id="$client" \
    --data-urlencode client_secret="$secret" -d scope="$scope" |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}

failures=0
total=0

# check <description> <expected status> <reaches the backend: yes|no|-> <curl args…>
check() {
  local desc="$1" want="$2" upstream="$3"
  shift 3
  local headers status reached
  headers=$(curl -s -o /dev/null -D - -m 15 "$@")
  status=$(printf '%s' "$headers" | awk 'NR==1{print $2}')
  if printf '%s' "$headers" | grep -qi '^x-kong-upstream-latency'; then reached=yes; else reached=no; fi
  total=$((total + 1))
  if [[ ( "$want" == "-" || "$status" == "$want" ) && ( "$upstream" == "-" || "$upstream" == "$reached" ) ]]; then
    printf '  ok   %-68s %s (backend: %s)\n' "$desc" "$status" "$reached"
  else
    printf '  FAIL  %-67s %s (backend: %s) — wanted %s (backend: %s)\n' "$desc" "$status" "$reached" "$want" "$upstream"
    failures=$((failures + 1))
  fi
}

echo "→ test tokens (client_credentials)"
TK_API_NOT_ALLOWED=$(token_cc glamour-api "$(read_env OIDC_CLIENT_SECRET)") || { echo "could not get glamour-api token"; exit 1; }
TK_S2S=$(token_cc "$(read_env S2S_CLIENT_ID)" "$(read_env S2S_CLIENT_SECRET)") || { echo "could not get S2S token"; exit 1; }
TK_POS=$(token_cc "$(read_env POS_CLIENT_ID)" "$(read_env POS_CLIENT_SECRET)") || { echo "could not get POS token"; exit 1; }
# Tampered signature: same header and payload, signature of another token.
TK_FORGED="${TK_S2S%.*}.${TK_POS##*.}"

echo
echo "── API: deny-by-default ──"
check "public catalog GET without token"                       200 yes "$GW/api/v1/categories"
check "optional GET without token (products)"                  200 yes "$GW/api/v1/products?limit=1"
check "product POST without token → Kong cuts it"              401 no  -X POST "$GW/api/v1/products" -H 'Content-Type: application/json' -d '{}'
check "brand DELETE without token → Kong cuts it"              401 no  -X DELETE "$GW/api/v1/brands/6a0000000000000000000001"
check "settings PUT without token → Kong cuts it"              401 no  -X PUT "$GW/api/v1/settings/checkout" -d '{}'
check "admin GET under public prefix (/articles/admin)"        401 no  "$GW/api/v1/articles/admin"
check "admin GET inside /products (barcodes)"                  401 no  "$GW/api/v1/products/6a0000000000000000000001/barcodes"
check "route that does not exist in Go: still requires token"  401 no  "$GW/api/v1/no-existe"

echo
echo "── API: token validation ──"
check "token of a non-allowed app (glamour-api)"               401 no  -H "Authorization: Bearer $TK_API_NOT_ALLOWED" "$GW/api/v1/users"
check "POS token on the store API"                             401 no  -H "Authorization: Bearer $TK_POS" "$GW/api/v1/users"
check "tampered signature"                                     401 no  -H "Authorization: Bearer $TK_FORGED" "$GW/api/v1/users"
check "allowed S2S token: Kong lets it through (Go decides)"   -   yes -H "Authorization: Bearer $TK_S2S" "$GW/api/v1/users"
check "token in the URL outside SSE → rejected"                400 no  "$GW/api/v1/categories?token=$TK_S2S"
check "optional with a non-allowed app token"                  401 no  -H "Authorization: Bearer $TK_POS" "$GW/api/v1/products?limit=1"
check "SSE without token"                                      401 no  "$GW/api/v1/inventory/events"

echo
echo "── POS ──"
check "operators (public)"                                     200 yes "$GW/pos/auth/operators"
check "sales without token"                                    401 no  "$GW/pos/sales"
check "API S2S token on the POS"                               401 no  -H "Authorization: Bearer $TK_S2S" "$GW/pos/sales"
check "register token: Kong lets it through (Go decides)"      -   yes -H "Authorization: Bearer $TK_POS" "$GW/pos/sales"

echo
echo "── CORS (preflight: curl does not do it by itself) ──"
for origin in http://localhost:3000 http://localhost:3001 http://localhost:3002; do
  check "preflight $origin with Authorization+Idempotency-Key" 200 no -X OPTIONS "$GW/api/v1/orders" \
    -H "Origin: $origin" -H 'Access-Control-Request-Method: POST' \
    -H 'Access-Control-Request-Headers: authorization,content-type,idempotency-key,x-request-id,x-session-id'
done

echo
echo "── Security headers ──"
headers=$(curl -s -o /dev/null -D - "$GW/api/v1/categories")
for h in X-Content-Type-Options Referrer-Policy X-Frame-Options; do
  total=$((total + 1))
  if printf '%s' "$headers" | grep -qi "^$h:"; then echo "  ok   $h"; else echo "  FAIL  missing $h"; failures=$((failures + 1)); fi
done

if [[ "${DIRECTO:-0}" == "1" ]]; then
  echo
  echo "── Gateway bypass (REQUIRE_GATEWAY=true in the backends) ──"
  check "API straight to the port, without X-Gateway-Auth"       403 -   "http://localhost:6010/api/v1/categories"
  check "API straight with a forged header"                      403 -   -H 'X-Gateway-Auth: adivinado' "http://localhost:6010/api/v1/categories"
  check "POS straight to the port"                               403 -   "http://localhost:6001/auth/operators"
  check "local health stays open (start.sh)"                     200 -   "http://127.0.0.1:6010/health"
fi

echo
echo "$((total - failures))/$total checks passed"
exit $(( failures > 0 ? 1 : 0 ))
