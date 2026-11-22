#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  GLAMOUR — daily production backup (install.sh installs it in cron,
#  03:00, as /usr/local/sbin/glamour-respaldar).
#
#    MongoDB (glamour)  → mongodump --archive --gzip
#    Authentik          → compressed pg_dump (identities, apps, keys)
#    uploads/           → tar.gz (product photos)
#    secrets            → copy of ops/produccion/.env and glamour-go/.env
#
#  Stores in /var/backups/glamour/<date>/ and keeps 7 days. Optional: with
#  GLAMOUR_RCLONE_DESTINO (e.g. "s3:my-bucket/glamour") it copies every backup
#  off the server with rclone: S3, Google Cloud Storage, Azure, Backblaze,
#  Oracle Object Storage, Google Drive… Restore: DESPLIEGUE_PRODUCCION.md §8.
# ═══════════════════════════════════════════════════════════════════════════
set -uo pipefail

PRODUCTION_DIR="${GLAMOUR_PRODUCCION:-/opt/glamour/ops/produccion}"
OPS="$(cd "$PRODUCTION_DIR/.." && pwd)"
ROOT="$(cd "$OPS/.." && pwd)"
BACKUP_ROOT="${GLAMOUR_RESPALDOS:-/var/backups/glamour}"
RETENTION_DAYS="${GLAMOUR_RETENCION_DIAS:-7}"
STAMP="$(date +%Y%m%d-%H%M)"
TARGET="$BACKUP_ROOT/$STAMP"

log() { printf '[%s] %s\n' "$(date '+%F %T')" "$*"; }
fail() { log "ERROR: $*"; exit 1; }

read_var() { grep -E "^$2=" "$1" 2>/dev/null | tail -1 | cut -d= -f2-; }

[[ "$(id -u)" -eq 0 ]] || fail "run as root"
MONGO_ROOT_PASSWORD="$(read_var "$PRODUCTION_DIR/.env" MONGO_ROOT_PASSWORD)"
[[ -n "$MONGO_ROOT_PASSWORD" ]] || fail "MONGO_ROOT_PASSWORD not found in $PRODUCTION_DIR/.env"

umask 077
mkdir -p "$BACKUP_ROOT" || fail "could not create $BACKUP_ROOT"

# Space: do not fill the disk with a backup (it would leave MongoDB without space).
free_mb=$(df -Pm "$BACKUP_ROOT" | awk 'NR==2 {print $4}')
(( free_mb > 2048 )) || fail "less than 2 GB free in $BACKUP_ROOT ($free_mb MB)"

mkdir -p "$TARGET" || fail "could not create $TARGET"

log "MongoDB…"
if docker container inspect glamour-mongodb >/dev/null 2>&1; then
  docker exec glamour-mongodb mongodump --quiet \
    --uri "mongodb://mongoAdmin:${MONGO_ROOT_PASSWORD}@127.0.0.1:27017/?authSource=admin&directConnection=true" \
    --db glamour --archive --gzip > "$TARGET/mongo-glamour.archive.gz" || fail "container mongodump"
else
  mongodump --quiet --uri "mongodb://mongoAdmin:${MONGO_ROOT_PASSWORD}@127.0.0.1:27017/?authSource=admin&directConnection=true" \
    --db glamour --archive="$TARGET/mongo-glamour.archive.gz" --gzip || fail "mongodump"
fi

log "Authentik…"
docker exec glamour-authentik-postgres pg_dump -U authentik -d authentik --format=custom --compress=6 \
  > "$TARGET/authentik.pgdump" || fail "Authentik pg_dump"

log "uploads…"
# tar exits with 1 if a photo changed while it was reading it (e.g. an upload in progress): not a failure.
tar -C "$ROOT" --warning=no-file-changed -czf "$TARGET/uploads.tar.gz" uploads
(( $? <= 1 )) || fail "uploads tar"

log "secrets…"
tar -C "$ROOT" -czf "$TARGET/secretos.tar.gz" "${OPS##*/}/produccion/.env" glamour-go/.env || fail "secrets tar"

sha256sum "$TARGET"/* > "$TARGET/SHA256SUMS"
log "done: $TARGET ($(du -sh "$TARGET" | cut -f1))"

if [[ -n "${GLAMOUR_RCLONE_DESTINO:-}" ]]; then
  if command -v rclone >/dev/null 2>&1; then
    log "copying off the server ($GLAMOUR_RCLONE_DESTINO)…"
    rclone copy --immutable "$TARGET" "${GLAMOUR_RCLONE_DESTINO%/}/$STAMP" \
      || log "WARNING: could not copy to $GLAMOUR_RCLONE_DESTINO"
  else
    log "WARNING: GLAMOUR_RCLONE_DESTINO is set but rclone is missing (apt install rclone; rclone config)"
  fi
fi

find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -mtime +"$RETENTION_DAYS" -exec rm -rf {} + 2>/dev/null
log "retention: $(find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d | wc -l) backup(s) in $BACKUP_ROOT"
