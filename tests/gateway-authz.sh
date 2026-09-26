#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  gateway-authz.sh — matriz de autorización contra Kong (:8000)
#
#  Comprueba que el gateway es deny-by-default y que valida audiencia, vida
#  máxima, firma y el token en la URL. Distingue quién rechazó mirando
#  X-Kong-Upstream-Latency: si falta, la petición NO llegó al backend.
#
#    ops/tests/gateway-authz.sh                 # contra localhost:8000
#    DIRECTO=1 ops/tests/gateway-authz.sh       # además prueba el bypass a :6010/:6001
#
#  Pide tokens por client_credentials a Authentik con los secretos de
#  glamour-go/.env (no imprime ninguno).
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail

RAIZ="$(cd "$(dirname "$0")/../.." && pwd)"
GW="${GW:-http://localhost:8000}"
IDP="${IDP:-http://localhost:9000}"
ORIGEN="${ORIGEN:-http://localhost:3000}"

leer_env() {
  local clave="$1"
  grep -E "^${clave}=" "$RAIZ/glamour-go/.env" | tail -1 | cut -d= -f2-
}

token_cc() {
  local cliente="$1" secreto="$2" scope="${3:-openid}"
  curl -fsS -m 10 -X POST "$IDP/application/o/token/" \
    -d grant_type=client_credentials -d client_id="$cliente" \
    --data-urlencode client_secret="$secreto" -d scope="$scope" |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}

fallos=0
total=0

# comprobar <descripción> <status esperado> <llega al backend: si|no|-> <curl args…>
comprobar() {
  local desc="$1" quiere="$2" upstream="$3"
  shift 3
  local cab status llego
  cab=$(curl -s -o /dev/null -D - -m 15 "$@")
  status=$(printf '%s' "$cab" | awk 'NR==1{print $2}')
  if printf '%s' "$cab" | grep -qi '^x-kong-upstream-latency'; then llego=si; else llego=no; fi
  total=$((total + 1))
  if [[ ( "$quiere" == "-" || "$status" == "$quiere" ) && ( "$upstream" == "-" || "$upstream" == "$llego" ) ]]; then
    printf '  ok   %-68s %s (backend: %s)\n' "$desc" "$status" "$llego"
  else
    printf '  FALLA %-67s %s (backend: %s) — quería %s (backend: %s)\n' "$desc" "$status" "$llego" "$quiere" "$upstream"
    fallos=$((fallos + 1))
  fi
}

echo "→ tokens de prueba (client_credentials)"
TK_API_NO_PERMITIDO=$(token_cc glamour-api "$(leer_env OIDC_CLIENT_SECRET)") || { echo "no se pudo obtener token glamour-api"; exit 1; }
TK_S2S=$(token_cc "$(leer_env S2S_CLIENT_ID)" "$(leer_env S2S_CLIENT_SECRET)") || { echo "no se pudo obtener token S2S"; exit 1; }
TK_POS=$(token_cc "$(leer_env POS_CLIENT_ID)" "$(leer_env POS_CLIENT_SECRET)") || { echo "no se pudo obtener token POS"; exit 1; }
# Firma alterada: mismo header y payload, firma de otro token.
TK_FALSO="${TK_S2S%.*}.${TK_POS##*.}"

echo
echo "── API: deny-by-default ──"
comprobar "GET público de catálogo sin token"                 200 si  "$GW/api/v1/categories"
comprobar "GET opcional sin token (productos)"                200 si  "$GW/api/v1/products?limit=1"
comprobar "POST de producto sin token → Kong corta"           401 no  -X POST "$GW/api/v1/products" -H 'Content-Type: application/json' -d '{}'
comprobar "DELETE de marca sin token → Kong corta"            401 no  -X DELETE "$GW/api/v1/brands/6a0000000000000000000001"
comprobar "PUT de configuración sin token → Kong corta"       401 no  -X PUT "$GW/api/v1/settings/checkout" -d '{}'
comprobar "GET admin bajo prefijo público (/articles/admin)"  401 no  "$GW/api/v1/articles/admin"
comprobar "GET admin dentro de /products (barcodes)"          401 no  "$GW/api/v1/products/6a0000000000000000000001/barcodes"
comprobar "ruta que no existe en Go: igual exige token"       401 no  "$GW/api/v1/no-existe"

echo
echo "── API: validación del token ──"
comprobar "token de app no permitida (glamour-api)"           401 no  -H "Authorization: Bearer $TK_API_NO_PERMITIDO" "$GW/api/v1/users"
comprobar "token del POS en la API de la tienda"              401 no  -H "Authorization: Bearer $TK_POS" "$GW/api/v1/users"
comprobar "firma alterada"                                    401 no  -H "Authorization: Bearer $TK_FALSO" "$GW/api/v1/users"
comprobar "token S2S permitido: Kong deja pasar (Go decide)"  -   si  -H "Authorization: Bearer $TK_S2S" "$GW/api/v1/users"
comprobar "token en la URL fuera del SSE → rechazado"         400 no  "$GW/api/v1/categories?token=$TK_S2S"
comprobar "opcional con token de app no permitida"            401 no  -H "Authorization: Bearer $TK_POS" "$GW/api/v1/products?limit=1"
comprobar "SSE sin token"                                     401 no  "$GW/api/v1/inventory/events"

echo
echo "── POS ──"
comprobar "operadores (público)"                              200 si  "$GW/pos/auth/operators"
comprobar "ventas sin token"                                  401 no  "$GW/pos/sales"
comprobar "token S2S de la API en el POS"                     401 no  -H "Authorization: Bearer $TK_S2S" "$GW/pos/sales"
comprobar "token de la caja: Kong deja pasar (Go decide)"     -   si  -H "Authorization: Bearer $TK_POS" "$GW/pos/sales"

echo
echo "── CORS (preflight: curl no lo hace solo) ──"
for origen in http://localhost:3000 http://localhost:3001 http://localhost:3002; do
  comprobar "preflight $origen con Authorization+Idempotency-Key" 200 no -X OPTIONS "$GW/api/v1/orders" \
    -H "Origin: $origen" -H 'Access-Control-Request-Method: POST' \
    -H 'Access-Control-Request-Headers: authorization,content-type,idempotency-key,x-request-id,x-session-id'
done

echo
echo "── Cabeceras de seguridad ──"
cab=$(curl -s -o /dev/null -D - "$GW/api/v1/categories")
for h in X-Content-Type-Options Referrer-Policy X-Frame-Options; do
  total=$((total + 1))
  if printf '%s' "$cab" | grep -qi "^$h:"; then echo "  ok   $h"; else echo "  FALLA falta $h"; fallos=$((fallos + 1)); fi
done

if [[ "${DIRECTO:-0}" == "1" ]]; then
  echo
  echo "── Bypass del gateway (REQUIRE_GATEWAY=true en los backends) ──"
  comprobar "API directo al puerto, sin X-Gateway-Auth"       403 -   "http://localhost:6010/api/v1/categories"
  comprobar "API directo con cabecera falsa"                  403 -   -H 'X-Gateway-Auth: adivinado' "http://localhost:6010/api/v1/categories"
  comprobar "POS directo al puerto"                           403 -   "http://localhost:6001/auth/operators"
  comprobar "health local sigue abierto (start.sh)"           200 -   "http://127.0.0.1:6010/health"
fi

echo
echo "$((total - fallos))/$total comprobaciones correctas"
exit $(( fallos > 0 ? 1 : 0 ))
