#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  sync-jwks.sh — baja la clave pública de Authentik y la deja en PEM para
#  el plugin `jwt` de Kong.
#
#  El plugin jwt de Kong OSS no sabe leer un JWKS remoto (eso es
#  openid-connect, que es Enterprise): exige la clave pública ya materializada
#  como credencial declarativa. Este script es el puente — se vuelve a correr
#  cuando Authentik rota su certificado de firma.
#
#    ./sync-jwks.sh          # regenera keys/authentik.pem
#    ./sync-jwks.sh --reload # además recarga Kong sin cortar tráfico
#
#  Si el PEM cambia y no se recarga Kong, TODO endpoint protegido devuelve
#  401 en el gateway aunque el backend aceptaría el token. Ese es el modo de
#  fallo a vigilar tras una rotación.
# ═══════════════════════════════════════════════════════════════════════════
set -euo pipefail
cd "$(dirname "$0")"

JWKS_URL="${JWKS_URL:-http://localhost:9000/application/o/glamour-api/jwks/}"
OUT="keys/authentik.pem"

echo "→ JWKS: $JWKS_URL"
jwks=$(curl -fsS -m 10 "$JWKS_URL")

# x5c[0] es el certificado DER en base64; openssl saca de ahí la clave pública.
# Se prefiere sobre reconstruirla desde n/e porque no necesita más que openssl.
cert=$(printf '%s' "$jwks" | python3 -c 'import json,sys; print(json.load(sys.stdin)["keys"][0]["x5c"][0])')
kid=$(printf '%s' "$jwks" | python3 -c 'import json,sys; print(json.load(sys.stdin)["keys"][0]["kid"])')

{
  echo "-----BEGIN CERTIFICATE-----"
  printf '%s' "$cert" | fold -w 64
  echo
  echo "-----END CERTIFICATE-----"
} | openssl x509 -pubkey -noout > "$OUT"

echo "→ kid=$kid  →  $OUT"
openssl pkey -pubin -in "$OUT" -noout -text | head -2

python3 "$(dirname "$0")/inject_key.py"

if [[ "${1:-}" == "--reload" ]]; then
  echo "→ recargando Kong…"
  docker exec glamour-kong kong reload
fi
