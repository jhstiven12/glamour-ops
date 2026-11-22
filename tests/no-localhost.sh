#!/usr/bin/env bash
# Does any production frontend send the browser to localhost?
#
# Builds admin, POS and store the way the Dockerfiles do —with the args from
# ops/produccion/docker-compose.prod.yml and without the local .env files, which
# .dockerignore leaves out— and lists every http://localhost or 127.0.0.1 that
# stays baked into what the browser downloads. That is how the hand-written
# links to the POS and to the store in the admin were found (2026-10-27).
#
# Usage (from the GLAMOUR root, with node_modules installed and docker compose):
#   ops/tests/no-localhost.sh               all three
#   ops/tests/no-localhost.sh admin pos     only those
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
DOMAIN=glamour.test
# The print agent runs on the cashier's own computer: it is legitimate.
# Dummy library bases used to PARSE URLs (oidc-client-ts, axios,
# react-router): in a real browser they always use location.origin and never
# navigate to localhost. Vite 8 (rolldown) emits backticks: hence ["'`].
ALLOWED='127\.0\.0\.1:9123|new URL\([a-zA-Z_$]+,["'\''`]http://127\.0\.0\.1["'\''`]\)|location\.href\|\|["'\''`]http://localhost["'\''`]|new URL\(["'\''`]http://localhost["'\''`]\)|=["'\''`]http://localhost["'\''`];[a-zA-Z_$]+&&\([a-zA-Z_$]+=[a-zA-Z_$]+\.location\.'
FAILURES=0

build_args() {
  (cd "$ROOT/ops/produccion" && DOMINIO_BASE=$DOMAIN docker compose -f docker-compose.prod.yml config --format json 2>/dev/null) |
    python3 -c "import json,sys; c=json.load(sys.stdin); a=c['services'][sys.argv[1]].get('build',{}).get('args',{}); print('\n'.join(f'{k}={v}' for k,v in a.items()))" "$1"
}

copy_repo() {
  local repo=$1
  rm -rf "${TMP:?}/$repo"; mkdir -p "$TMP/$repo"
  rsync -a --exclude node_modules --exclude dist --exclude .next --exclude .git --exclude '.env*' \
    --exclude '__formularios_revision*' "$ROOT/$repo/" "$TMP/$repo/"
  ln -s "$ROOT/$repo/node_modules" "$TMP/$repo/node_modules"
}

search() {
  local name=$1; shift
  local findings raw
  # GNU grep in the C locale: this shell's grep is ugrep, which aborts with this
  # expression ("exceeds complexity limits") and left a false GREEN.
  raw=$(LC_ALL=C command grep -rhoE ".{0,80}https?://(localhost|127\.0\.0\.1)[:/0-9a-zA-Z._-]*.{0,20}" "$@" \
    --include=*.js --include=*.html)
  if (( $? > 1 )); then echo "search FAILED in $name"; FAILURES=$((FAILURES + 1)); return; fi
  findings=$(printf '%s\n' "$raw" | LC_ALL=C command grep -vE "$ALLOWED" | command grep -v '^$' | sort -u)
  if [[ -n "$findings" ]]; then
    FAILURES=$((FAILURES + 1))
    echo "RED   $name: $(printf '%s\n' "$findings" | wc -l) URL(s) to localhost"
    printf '%s\n' "$findings" | sed 's/^/      · /' | cut -c1-200
  else
    echo "GREEN $name: nothing points to localhost"
  fi
}

build_vite() {
  local repo=$1 service=$2 vars=()
  copy_repo "$repo"
  mapfile -t vars < <(build_args "$service" | command grep -v "^$")
  if ! (cd "$TMP/$repo" && env -i PATH="$PATH" HOME="$HOME" NODE_ENV=production "${vars[@]}" \
        npx vite build --logLevel error >"$TMP/$repo.log" 2>&1); then
    echo "build of $repo FAILED"; tail -5 "$TMP/$repo.log"; FAILURES=$((FAILURES + 1)); return
  fi
  search "$repo" "$TMP/$repo/dist"
}

build_next() {
  local vars=()
  copy_repo storefront-next
  # Turbopack does not accept node_modules linked outside the project root.
  sed -i "s#^const nextConfig = {#const nextConfig = {\n  turbopack: { root: '/' },#" "$TMP/storefront-next/next.config.mjs"
  mapfile -t vars < <(build_args storefront | command grep -v "^$")
  if ! (cd "$TMP/storefront-next" && env -i PATH="$PATH" HOME="$HOME" NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 "${vars[@]}" \
        npx next build >"$TMP/storefront-next.log" 2>&1); then
    echo "build of the store FAILED"; tail -15 "$TMP/storefront-next.log"; FAILURES=$((FAILURES + 1)); return
  fi
  search "store (browser)" "$TMP/storefront-next/.next/static"
}

for target in "${@:-admin pos tienda}"; do
  for o in $target; do
    case $o in
      admin)  build_vite admin-panel admin-panel ;;
      pos)    build_vite pos-frontend pos-frontend ;;
      tienda) build_next ;;
    esac
  done
done
(( FAILURES == 0 )) && echo "GREEN: no production frontend points to localhost" || echo "RED: $FAILURES frontend(s) point to localhost"
exit $(( FAILURES > 0 ))
