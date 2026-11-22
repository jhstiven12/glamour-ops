#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  sync-jwks.sh — downloads Authentik's public keys and stores them as PEM
#  for Kong's `jwt` plugin, one credential per `kid`.
#
#  Kong OSS's jwt plugin cannot read a remote JWKS (that is
#  openid-connect, which is Enterprise): it requires every key already
#  materialized as a declarative credential. Kong looks it up by
#  `key_claim_name: kid`, which it reads from the token header — that way the
#  old key and the new one can coexist during a rotation, and a token signed
#  with either of them validates.
#
#    ./sync-jwks.sh            # regenerates keys/*.pem and the kong.yml block
#    ./sync-jwks.sh --reload   # also reloads Kong, ONLY if something changed
#    ./sync-jwks.sh --prune    # removes the keys the IdP no longer publishes
#
#  Without --prune a key is never deleted: after a rotation, the tokens
#  issued with the previous one stay alive until their `exp`. Prune once the
#  token's maximum lifetime has passed (1 h, see maximum_expiration in kong.yml).
#
#  Meant to run on a timer (every 15 min, see README): if the IdP rotates
#  and nobody syncs, every protected endpoint returns 401 at the gateway.
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail
cd "$(dirname "$0")"

AUTHENTIK_URL="${AUTHENTIK_URL:-http://localhost:9000}"
# Today all apps sign with the same key, but all of them are queried: if
# one ends up with its own certificate, its key comes in by itself. These are
# application SLUGS (glamour-admin), not client_id (glamour-admin-panel).
APPS="${JWKS_APPS:-glamour-api glamour-store glamour-admin glamour-pos pos-backend-svc}"
RELOAD=0
PRUNE=0
for arg in "$@"; do
  case "$arg" in
    --reload) RELOAD=1 ;;
    --prune)  PRUNE=1 ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done

mkdir -p keys
declare -A published=()

fetch_keys() {
  local app="$1" url jwks
  url="${AUTHENTIK_URL%/}/application/o/${app}/jwks/"
  if ! jwks=$(curl -fsS -m 10 "$url"); then
    echo "  ! $app: could not read $url" >&2
    return 1
  fi
  # kid<TAB>x5c per line. x5c[0] is the base64 DER certificate; openssl
  # extracts the public key from it without rebuilding it from n/e.
  printf '%s' "$jwks" | python3 -c '
import json, sys
for k in json.load(sys.stdin).get("keys", []):
    if k.get("kty") == "RSA" and k.get("x5c"):
        print(k["kid"] + "\t" + k["x5c"][0])
'
}

errors=0
for app in $APPS; do
  if ! output=$(fetch_keys "$app"); then
    errors=$((errors + 1))
    continue
  fi
  while IFS=$'\t' read -r kid cert; do
    [[ -z "$kid" ]] && continue
    published["$kid"]=1
    {
      echo "-----BEGIN CERTIFICATE-----"
      printf '%s' "$cert" | fold -w 64
      echo
      echo "-----END CERTIFICATE-----"
    } | openssl x509 -pubkey -noout > "keys/${kid}.pem.tmp" && mv "keys/${kid}.pem.tmp" "keys/${kid}.pem"
  done <<< "$output"
done

if [[ ${#published[@]} -eq 0 ]]; then
  echo "✗ the IdP published no key: kong.yml is left untouched" >&2
  exit 1
fi
echo "→ published keys: ${!published[*]}"

# The PEM from the previous version of this script (a single key, no kid).
rm -f keys/authentik.pem

if [[ $PRUNE -eq 1 ]]; then
  for pem in keys/*.pem; do
    local_kid=$(basename "$pem" .pem)
    if [[ -z "${published[$local_kid]:-}" ]]; then
      echo "→ pruning retired key: $local_kid"
      rm -f "$pem"
    fi
  done
fi

before=$(sha256sum kong.yml | cut -d' ' -f1)
python3 inject_key.py || exit 1
after=$(sha256sum kong.yml | cut -d' ' -f1)

if [[ "$before" == "$after" ]]; then
  echo "→ no changes in the keys"
  exit $(( errors > 0 ? 1 : 0 ))
fi
echo "→ kong.yml updated"

if [[ $RELOAD -eq 1 ]]; then
  echo "→ reloading Kong…"
  # kong.yml is a template: the container renders it (gateway secret)
  # before Kong reads it.
  docker exec glamour-kong sh -c '/kong/render.sh && kong reload'
fi
exit $(( errors > 0 ? 1 : 0 ))
