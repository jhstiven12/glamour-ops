#!/usr/bin/env bash
# ¿Algún frontend de producción manda al navegador a localhost?
#
# Construye admin, POS y tienda como lo hacen los Dockerfiles —con los args de
# ops/produccion/docker-compose.prod.yml y sin los .env locales, que
# .dockerignore deja fuera— y lista cada http://localhost o 127.0.0.1 que
# quede horneado en lo que descarga el navegador. Así se encontraron los
# enlaces al POS y a la tienda escritos a mano en el admin (2026-10-27).
#
# Uso (desde la raíz de GLAMOUR, con node_modules instalados y docker compose):
#   ops/tests/sin-localhost.sh               los tres
#   ops/tests/sin-localhost.sh admin pos     solo esos
set -uo pipefail
RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
DOMINIO=glamour.test
# El agente de impresión corre en el propio computador del cajero: es legítimo.
# Bases ficticias de librerías para PARSEAR URLs (oidc-client-ts, axios,
# react-router): en un navegador real siempre usan location.origin y nunca
# navegan a localhost. Vite 8 (rolldown) emite backticks: por eso ["'`].
PERMITIDOS='127\.0\.0\.1:9123|new URL\([a-zA-Z_$]+,["'\''`]http://127\.0\.0\.1["'\''`]\)|location\.href\|\|["'\''`]http://localhost["'\''`]|new URL\(["'\''`]http://localhost["'\''`]\)|=["'\''`]http://localhost["'\''`];[a-zA-Z_$]+&&\([a-zA-Z_$]+=[a-zA-Z_$]+\.location\.'
ROJOS=0

args_de() {
  (cd "$RAIZ/ops/produccion" && DOMINIO_BASE=$DOMINIO docker compose -f docker-compose.prod.yml config --format json 2>/dev/null) |
    python3 -c "import json,sys; c=json.load(sys.stdin); a=c['services'][sys.argv[1]].get('build',{}).get('args',{}); print('\n'.join(f'{k}={v}' for k,v in a.items()))" "$1"
}

copiar() {
  local repo=$1
  rm -rf "${TMP:?}/$repo"; mkdir -p "$TMP/$repo"
  rsync -a --exclude node_modules --exclude dist --exclude .next --exclude .git --exclude '.env*' \
    --exclude '__formularios_revision*' "$RAIZ/$repo/" "$TMP/$repo/"
  ln -s "$RAIZ/$repo/node_modules" "$TMP/$repo/node_modules"
}

buscar() {
  local nombre=$1; shift
  local hallazgos crudo
  # GNU grep en locale C: el grep de esta shell es ugrep, que aborta con esta
  # expresión ("exceeds complexity limits") y dejaba un VERDE falso.
  crudo=$(LC_ALL=C command grep -rhoE ".{0,80}https?://(localhost|127\.0\.0\.1)[:/0-9a-zA-Z._-]*.{0,20}" "$@" \
    --include=*.js --include=*.html)
  if (( $? > 1 )); then echo "FALLÓ la búsqueda en $nombre"; ROJOS=$((ROJOS + 1)); return; fi
  hallazgos=$(printf '%s\n' "$crudo" | LC_ALL=C command grep -vE "$PERMITIDOS" | command grep -v '^$' | sort -u)
  if [[ -n "$hallazgos" ]]; then
    ROJOS=$((ROJOS + 1))
    echo "ROJO  $nombre: $(printf '%s\n' "$hallazgos" | wc -l) URL(s) a localhost"
    printf '%s\n' "$hallazgos" | sed 's/^/      · /' | cut -c1-200
  else
    echo "VERDE $nombre: nada apunta a localhost"
  fi
}

construir_vite() {
  local repo=$1 servicio=$2 vars=()
  copiar "$repo"
  mapfile -t vars < <(args_de "$servicio" | command grep -v "^$")
  if ! (cd "$TMP/$repo" && env -i PATH="$PATH" HOME="$HOME" NODE_ENV=production "${vars[@]}" \
        npx vite build --logLevel error >"$TMP/$repo.log" 2>&1); then
    echo "FALLÓ el build de $repo"; tail -5 "$TMP/$repo.log"; ROJOS=$((ROJOS + 1)); return
  fi
  buscar "$repo" "$TMP/$repo/dist"
}

construir_next() {
  local vars=()
  copiar storefront-next
  # Turbopack no acepta node_modules enlazado fuera de la raíz del proyecto.
  sed -i "s#^const nextConfig = {#const nextConfig = {\n  turbopack: { root: '/' },#" "$TMP/storefront-next/next.config.mjs"
  mapfile -t vars < <(args_de storefront | command grep -v "^$")
  if ! (cd "$TMP/storefront-next" && env -i PATH="$PATH" HOME="$HOME" NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 "${vars[@]}" \
        npx next build >"$TMP/storefront-next.log" 2>&1); then
    echo "FALLÓ el build de la tienda"; tail -15 "$TMP/storefront-next.log"; ROJOS=$((ROJOS + 1)); return
  fi
  buscar "tienda (navegador)" "$TMP/storefront-next/.next/static"
}

for objetivo in "${@:-admin pos tienda}"; do
  for o in $objetivo; do
    case $o in
      admin)  construir_vite admin-panel admin-panel ;;
      pos)    construir_vite pos-frontend pos-frontend ;;
      tienda) construir_next ;;
    esac
  done
done
(( ROJOS == 0 )) && echo "VERDE: ningún frontend de producción apunta a localhost" || echo "ROJO: $ROJOS frontend(s) apuntan a localhost"
exit $(( ROJOS > 0 ))
