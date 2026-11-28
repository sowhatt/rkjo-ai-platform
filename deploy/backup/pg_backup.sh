#!/bin/sh
# One PostgreSQL backup: pg_dump (custom format) -> local dir, optional S3 copy,
# then prune old local and remote copies. Exits non-zero on any failure, so it
# can run as a cron job (Railway cron service, compose loop, systemd timer).
#
# Required: DATABASE_URL
# Optional: BACKUP_DIR (default /backups), BACKUP_RETENTION_DAYS (default 14),
#           BACKUP_S3_BUCKET (e.g. s3://rkjo-backups/prod), BACKUP_S3_ENDPOINT
#           (for S3-compatible storage such as Railway buckets or R2), plus the
#           usual AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY / AWS_DEFAULT_REGION.
set -eu

: "${DATABASE_URL:?DATABASE_URL is required}"
BACKUP_DIR="${BACKUP_DIR:-/backups}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
FILE="$BACKUP_DIR/rkjo-$STAMP.dump"

mkdir -p "$BACKUP_DIR"

echo "rkjo-backup: dumping to $FILE"
pg_dump --format=custom --compress=6 --no-owner --no-privileges \
    --file="$FILE.partial" "$DATABASE_URL"
# A dump that pg_restore cannot list is not a backup.
pg_restore --list "$FILE.partial" > /dev/null
mv "$FILE.partial" "$FILE"
sha256sum "$FILE" > "$FILE.sha256"
echo "rkjo-backup: wrote $(du -h "$FILE" | cut -f1)"

if [ -n "${BACKUP_S3_BUCKET:-}" ]; then
    set -- s3
    if [ -n "${BACKUP_S3_ENDPOINT:-}" ]; then
        set -- --endpoint-url "$BACKUP_S3_ENDPOINT" s3
    fi
    aws "$@" cp "$FILE" "$BACKUP_S3_BUCKET/"
    aws "$@" cp "$FILE.sha256" "$BACKUP_S3_BUCKET/"
    echo "rkjo-backup: uploaded to $BACKUP_S3_BUCKET"

    CUTOFF="$(date -u -d "@$(( $(date +%s) - RETENTION_DAYS * 86400 ))" +%Y%m%dT%H%M%SZ)"
    aws "$@" ls "$BACKUP_S3_BUCKET/" | awk '{print $4}' | grep '^rkjo-.*\.dump' | while read -r key; do
        key_stamp="$(echo "$key" | sed -E 's/^rkjo-([0-9TZ]+)\.dump.*/\1/')"
        if [ "$key_stamp" \< "$CUTOFF" ]; then
            aws "$@" rm "$BACKUP_S3_BUCKET/$key"
        fi
    done
fi

find "$BACKUP_DIR" -name 'rkjo-*.dump*' -type f -mtime "+$RETENTION_DAYS" -delete
echo "rkjo-backup: done"
