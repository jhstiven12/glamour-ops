#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  GLAMOUR — respaldo diario de producción (lo instala instalar.sh en cron,
#  03:00, como /usr/local/sbin/glamour-respaldar).
#
#    MongoDB (glamour)  → mongodump --archive --gzip
#    Authentik          → pg_dump comprimido (identidades, apps, claves)
#    uploads/           → tar.gz (fotos de producto)
#    secretos           → copia de ops/produccion/.env y glamour-go/.env
#
#  Guarda en /var/backups/glamour/<fecha>/ y conserva 7 días. Opcional: con
#  OCI_BUCKET definido (y oci-cli configurado) sube cada respaldo al Object
#  Storage de Oracle (10 GB gratis). Restaurar: DESPLIEGUE_PRODUCCION.md §8.
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail

PRODUCCION="${GLAMOUR_PRODUCCION:-/opt/glamour/ops/produccion}"
RAIZ="$(cd "$PRODUCCION/../.." && pwd)"
DESTINO_BASE="${GLAMOUR_RESPALDOS:-/var/backups/glamour}"
RETENCION_DIAS="${GLAMOUR_RETENCION_DIAS:-7}"
FECHA="$(date +%Y%m%d-%H%M)"
DESTINO="$DESTINO_BASE/$FECHA"

log() { printf '[%s] %s\n' "$(date '+%F %T')" "$*"; }
fallar() { log "ERROR: $*"; exit 1; }

leer_var() { grep -E "^$2=" "$1" 2>/dev/null | tail -1 | cut -d= -f2-; }

[[ "$(id -u)" -eq 0 ]] || fallar "ejecuta como root"
MONGO_ROOT_PASSWORD="$(leer_var "$PRODUCCION/.env" MONGO_ROOT_PASSWORD)"
[[ -n "$MONGO_ROOT_PASSWORD" ]] || fallar "no encuentro MONGO_ROOT_PASSWORD en $PRODUCCION/.env"

umask 077
mkdir -p "$DESTINO" || fallar "no se pudo crear $DESTINO"

# Espacio: no llenar el disco con un respaldo (dejaría sin espacio a MongoDB).
libre_mb=$(df -Pm "$DESTINO_BASE" | awk 'NR==2 {print $4}')
(( libre_mb > 2048 )) || fallar "menos de 2 GB libres en $DESTINO_BASE ($libre_mb MB)"

log "MongoDB…"
mongodump --quiet --uri "mongodb://mongoAdmin:${MONGO_ROOT_PASSWORD}@127.0.0.1:27017/?authSource=admin&directConnection=true" \
  --db glamour --archive="$DESTINO/mongo-glamour.archive.gz" --gzip || fallar "mongodump"

log "Authentik…"
docker exec glamour-authentik-postgres pg_dump -U authentik -d authentik --format=custom --compress=6 \
  > "$DESTINO/authentik.pgdump" || fallar "pg_dump de Authentik"

log "uploads…"
tar -C "$RAIZ" -czf "$DESTINO/uploads.tar.gz" uploads || fallar "tar de uploads"

log "secretos…"
tar -C "$RAIZ" -czf "$DESTINO/secretos.tar.gz" ops/produccion/.env glamour-go/.env || fallar "tar de secretos"

sha256sum "$DESTINO"/* > "$DESTINO/SHA256SUMS"
log "listo: $DESTINO ($(du -sh "$DESTINO" | cut -f1))"

if [[ -n "${OCI_BUCKET:-}" ]]; then
  if command -v oci >/dev/null 2>&1; then
    log "subiendo a Object Storage ($OCI_BUCKET)…"
    oci os object bulk-upload --bucket-name "$OCI_BUCKET" --src-dir "$DESTINO" --object-prefix "glamour/$FECHA/" \
      --no-overwrite >/dev/null || log "AVISO: no se pudo subir a Object Storage"
  else
    log "AVISO: OCI_BUCKET definido pero falta oci-cli"
  fi
fi

find "$DESTINO_BASE" -mindepth 1 -maxdepth 1 -type d -mtime +"$RETENCION_DIAS" -exec rm -rf {} + 2>/dev/null
log "retención: $(find "$DESTINO_BASE" -mindepth 1 -maxdepth 1 -type d | wc -l) respaldo(s) en $DESTINO_BASE"
