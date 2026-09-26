#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  sync-jwks.sh — baja las claves públicas de Authentik y las deja en PEM
#  para el plugin `jwt` de Kong, una credencial por `kid`.
#
#  El plugin jwt de Kong OSS no sabe leer un JWKS remoto (eso es
#  openid-connect, que es Enterprise): exige cada clave ya materializada como
#  credencial declarativa. Kong la busca por `key_claim_name: kid`, que lee de
#  la cabecera del token — así pueden convivir la clave vieja y la nueva
#  durante una rotación, y un token firmado con cualquiera de las dos valida.
#
#    ./sync-jwks.sh            # regenera keys/*.pem y el bloque de kong.yml
#    ./sync-jwks.sh --reload   # además recarga Kong, SOLO si algo cambió
#    ./sync-jwks.sh --prune    # retira las claves que ya no publica el IdP
#
#  Sin --prune nunca se borra una clave: tras una rotación, los tokens
#  emitidos con la anterior siguen vivos hasta su `exp`. Se purga cuando ya
#  pasó la vida máxima del token (1 h, ver maximum_expiration en kong.yml).
#
#  Pensado para correr en un timer (cada 15 min, ver README): si el IdP rota
#  y nadie sincroniza, todo endpoint protegido devuelve 401 en el gateway.
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail
cd "$(dirname "$0")"

AUTHENTIK_URL="${AUTHENTIK_URL:-http://localhost:9000}"
# Todas las apps firman hoy con la misma clave, pero se consultan todas: si
# alguna pasa a tener certificado propio, su clave entra sola. Son SLUGS de
# aplicación (glamour-admin), no client_id (glamour-admin-panel).
APPS="${JWKS_APPS:-glamour-api glamour-store glamour-admin glamour-pos pos-backend-svc}"
RECARGAR=0
PURGAR=0
for arg in "$@"; do
  case "$arg" in
    --reload) RECARGAR=1 ;;
    --prune)  PURGAR=1 ;;
    *) echo "argumento desconocido: $arg" >&2; exit 2 ;;
  esac
done

mkdir -p keys
declare -A publicadas=()

bajar_claves() {
  local app="$1" url jwks
  url="${AUTHENTIK_URL%/}/application/o/${app}/jwks/"
  if ! jwks=$(curl -fsS -m 10 "$url"); then
    echo "  ! $app: no se pudo leer $url" >&2
    return 1
  fi
  # kid<TAB>x5c por línea. x5c[0] es el certificado DER en base64; openssl
  # saca de ahí la clave pública sin reconstruirla desde n/e.
  printf '%s' "$jwks" | python3 -c '
import json, sys
for k in json.load(sys.stdin).get("keys", []):
    if k.get("kty") == "RSA" and k.get("x5c"):
        print(k["kid"] + "\t" + k["x5c"][0])
'
}

errores=0
for app in $APPS; do
  if ! salida=$(bajar_claves "$app"); then
    errores=$((errores + 1))
    continue
  fi
  while IFS=$'\t' read -r kid cert; do
    [[ -z "$kid" ]] && continue
    publicadas["$kid"]=1
    {
      echo "-----BEGIN CERTIFICATE-----"
      printf '%s' "$cert" | fold -w 64
      echo
      echo "-----END CERTIFICATE-----"
    } | openssl x509 -pubkey -noout > "keys/${kid}.pem.tmp" && mv "keys/${kid}.pem.tmp" "keys/${kid}.pem"
  done <<< "$salida"
done

if [[ ${#publicadas[@]} -eq 0 ]]; then
  echo "✗ el IdP no publicó ninguna clave: no se toca kong.yml" >&2
  exit 1
fi
echo "→ claves publicadas: ${!publicadas[*]}"

# El PEM de la versión anterior de este script (una sola clave, sin kid).
rm -f keys/authentik.pem

if [[ $PURGAR -eq 1 ]]; then
  for pem in keys/*.pem; do
    local_kid=$(basename "$pem" .pem)
    if [[ -z "${publicadas[$local_kid]:-}" ]]; then
      echo "→ purgando clave retirada: $local_kid"
      rm -f "$pem"
    fi
  done
fi

antes=$(sha256sum kong.yml | cut -d' ' -f1)
python3 inject_key.py || exit 1
despues=$(sha256sum kong.yml | cut -d' ' -f1)

if [[ "$antes" == "$despues" ]]; then
  echo "→ sin cambios en las claves"
  exit $(( errores > 0 ? 1 : 0 ))
fi
echo "→ kong.yml actualizado"

if [[ $RECARGAR -eq 1 ]]; then
  echo "→ recargando Kong…"
  # kong.yml es una plantilla: el contenedor la renderiza (secreto del
  # gateway) antes de que Kong la lea.
  docker exec glamour-kong sh -c '/kong/render.sh && kong reload'
fi
exit $(( errores > 0 ? 1 : 0 ))
