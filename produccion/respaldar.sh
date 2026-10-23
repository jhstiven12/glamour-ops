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
#  GLAMOUR_RCLONE_DESTINO (p. ej. "s3:mi-bucket/glamour") copia cada respaldo
#  fuera del servidor con rclone: S3, Google Cloud Storage, Azure, Backblaze,
#  Object Storage de Oracle, Google Drive… Restaurar: DESPLIEGUE_PRODUCCION.md §8.
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail

PRODUCCION="${GLAMOUR_PRODUCCION:-/opt/glamour/ops/produccion}"
OPS="$(cd "$PRODUCCION/.." && pwd)"
RAIZ="$(cd "$OPS/.." && pwd)"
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
mkdir -p "$DESTINO_BASE" || fallar "no se pudo crear $DESTINO_BASE"

# Espacio: no llenar el disco con un respaldo (dejaría sin espacio a MongoDB).
libre_mb=$(df -Pm "$DESTINO_BASE" | awk 'NR==2 {print $4}')
(( libre_mb > 2048 )) || fallar "menos de 2 GB libres en $DESTINO_BASE ($libre_mb MB)"

mkdir -p "$DESTINO" || fallar "no se pudo crear $DESTINO"

log "MongoDB…"
if docker container inspect glamour-mongodb >/dev/null 2>&1; then
  docker exec glamour-mongodb mongodump --quiet \
    --uri "mongodb://mongoAdmin:${MONGO_ROOT_PASSWORD}@127.0.0.1:27017/?authSource=admin&directConnection=true" \
    --db glamour --archive --gzip > "$DESTINO/mongo-glamour.archive.gz" || fallar "mongodump del contenedor"
else
  mongodump --quiet --uri "mongodb://mongoAdmin:${MONGO_ROOT_PASSWORD}@127.0.0.1:27017/?authSource=admin&directConnection=true" \
    --db glamour --archive="$DESTINO/mongo-glamour.archive.gz" --gzip || fallar "mongodump"
fi

log "Authentik…"
docker exec glamour-authentik-postgres pg_dump -U authentik -d authentik --format=custom --compress=6 \
  > "$DESTINO/authentik.pgdump" || fallar "pg_dump de Authentik"

log "uploads…"
# tar sale con 1 si una foto cambió mientras la leía (p. ej. una carga en curso): no es fallo.
tar -C "$RAIZ" --warning=no-file-changed -czf "$DESTINO/uploads.tar.gz" uploads
(( $? <= 1 )) || fallar "tar de uploads"

log "secretos…"
tar -C "$RAIZ" -czf "$DESTINO/secretos.tar.gz" "${OPS##*/}/produccion/.env" glamour-go/.env || fallar "tar de secretos"

sha256sum "$DESTINO"/* > "$DESTINO/SHA256SUMS"
log "listo: $DESTINO ($(du -sh "$DESTINO" | cut -f1))"

if [[ -n "${GLAMOUR_RCLONE_DESTINO:-}" ]]; then
  if command -v rclone >/dev/null 2>&1; then
    log "copiando fuera del servidor ($GLAMOUR_RCLONE_DESTINO)…"
    rclone copy --immutable "$DESTINO" "${GLAMOUR_RCLONE_DESTINO%/}/$FECHA" \
      || log "AVISO: no se pudo copiar a $GLAMOUR_RCLONE_DESTINO"
  else
    log "AVISO: GLAMOUR_RCLONE_DESTINO definido pero falta rclone (apt install rclone; rclone config)"
  fi
fi

find "$DESTINO_BASE" -mindepth 1 -maxdepth 1 -type d -mtime +"$RETENCION_DIAS" -exec rm -rf {} + 2>/dev/null
log "retención: $(find "$DESTINO_BASE" -mindepth 1 -maxdepth 1 -type d | wc -l) respaldo(s) en $DESTINO_BASE"
