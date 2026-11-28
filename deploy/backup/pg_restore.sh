#!/bin/sh
# Restore a backup made by pg_backup.sh into the database at DATABASE_URL.
#   rkjo-restore /backups/rkjo-20261128T030000Z.dump
# Restore into an EMPTY database first (a staging copy) and check it before
# pointing production at it. --clean drops existing objects it restores.
set -eu

: "${DATABASE_URL:?DATABASE_URL is required}"
FILE="${1:?usage: rkjo-restore <file.dump>}"

if [ -f "$FILE.sha256" ]; then
    sha256sum -c "$FILE.sha256"
fi

psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c 'CREATE EXTENSION IF NOT EXISTS vector;'
pg_restore --clean --if-exists --no-owner --no-privileges \
    --exit-on-error --dbname="$DATABASE_URL" "$FILE"
echo "rkjo-restore: restored $FILE"
