# Backup job image: PostgreSQL 16 client tools + AWS CLI for off-site copies.
FROM postgres:16-alpine

RUN apk add --no-cache aws-cli coreutils

# Installed under rkjo-* names: a script named pg_restore would shadow the real
# PostgreSQL tool on PATH and call itself.
COPY pg_backup.sh /usr/local/bin/rkjo-backup
COPY pg_restore.sh /usr/local/bin/rkjo-restore
COPY pg_backup_daily.sh /usr/local/bin/rkjo-backup-daily
RUN chmod +x /usr/local/bin/rkjo-backup /usr/local/bin/rkjo-restore /usr/local/bin/rkjo-backup-daily

# Default: one backup, then exit (fits a cron scheduler such as Railway cron).
# compose.prod.yml overrides this with a daily loop.
CMD ["rkjo-backup"]
