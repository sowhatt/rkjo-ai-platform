#!/bin/sh
# Run rkjo-backup (pg_backup.sh) once a day at BACKUP_HOUR:00 UTC, forever (compose service).
# A failed backup is logged and retried the next day; the loop never exits.
set -u

HOUR="${BACKUP_HOUR:-03}"

while true; do
    now="$(date -u +%s)"
    next="$(date -u -d "$(date -u +%F) $HOUR:00" +%s)"
    if [ "$next" -le "$now" ]; then
        next=$((next + 86400))
    fi
    echo "rkjo-backup-daily: next backup at $(date -u -d "@$next" '+%F %H:%M') UTC"
    sleep $((next - now))
    rkjo-backup || echo "rkjo-backup-daily: backup FAILED" >&2
done
