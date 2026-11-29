#!/usr/bin/env bash
# backup.sh — PostgreSQL point-in-time backup for Perceptron'27.
# Usage: ./scripts/backup.sh [output_dir]
# Output: timestamped .sql.gz in the specified directory (default: ./backups/).
# Schedule with cron: */30 * * * * /opt/p27/...path.../scripts/backup.sh >> /var/log/p27-backup.log 2>&1
set -euo pipefail

OUTDIR="${1:-./backups}"
mkdir -p "$OUTDIR"

TIMESTAMP=$(date +%Y%m%d_%H%M%S)
OUTFILE="$OUTDIR/p27_backup_${TIMESTAMP}.sql.gz"
umask 077

# Source .env for DATABASE_URL if running locally
if [[ -f "$(dirname "$0")/../backend/.env" ]]; then
    # shellcheck disable=SC1091
    set -o allexport
    source "$(dirname "$0")/../backend/.env"
    set +o allexport
fi

if [[ -z "${DATABASE_URL:-}" ]]; then
    echo "ERROR: DATABASE_URL is not set. Source backend/.env or export it." >&2
    exit 1
fi

# Parse PostgreSQL URL: postgresql+psycopg://user:pass@host:port/dbname
# Strip driver prefix for pg_dump compatibility
PG_URL="${DATABASE_URL/postgresql+psycopg:\/\//postgresql://}"
PG_URL="${PG_URL/postgresql+psycopg2:\/\//postgresql://}"

TEMP_BACKUP=$(mktemp "$OUTDIR/.p27-backup.XXXXXXXX")
trap 'rm -f "$TEMP_BACKUP"' EXIT
pg_dump "$PG_URL" --format=plain --no-owner --no-privileges \
    | gzip -9 > "$TEMP_BACKUP"
mv "$TEMP_BACKUP" "$OUTFILE"

SIZE=$(du -sh "$OUTFILE" | cut -f1)
echo "[$(date -u +%FT%TZ)] Backup written: $OUTFILE ($SIZE)"

# Prune backups older than 7 days
find "$OUTDIR" -name "p27_backup_*.sql.gz" -mtime +7 -delete
echo "[$(date -u +%FT%TZ)] Old backups pruned (>7 days)"
