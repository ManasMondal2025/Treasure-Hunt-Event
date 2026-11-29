#!/usr/bin/env bash
# restore.sh — Restore a PostgreSQL backup for Perceptron'27.
# Usage: ./scripts/restore.sh <backup_file.sql.gz>
# WARNING: This DROPS and recreates the public schema — all current data is lost.
set -euo pipefail

BACKUP="${1:-}"
if [[ -z "$BACKUP" || ! -f "$BACKUP" ]]; then
    echo "Usage: $0 <backup_file.sql.gz>" >&2
    exit 1
fi

if [[ -f "$(dirname "$0")/../backend/.env" ]]; then
    set -o allexport
    # shellcheck disable=SC1091
    source "$(dirname "$0")/../backend/.env"
    set +o allexport
fi

if [[ -z "${DATABASE_URL:-}" ]]; then
    echo "ERROR: DATABASE_URL is not set." >&2
    exit 1
fi

PG_URL="${DATABASE_URL/postgresql+psycopg:\/\//postgresql://}"
PG_URL="${PG_URL/postgresql+psycopg2:\/\//postgresql://}"

# Decompress successfully before making any database changes.
RESTORE_SQL=$(mktemp)
trap 'rm -f "$RESTORE_SQL"' EXIT
gunzip -c "$BACKUP" > "$RESTORE_SQL"

echo "⚠  This will DESTROY all data in the target database and restore from:"
echo "   $BACKUP"
echo "   Target: database configured in DATABASE_URL"
read -r -p "Type 'yes' to confirm: " CONFIRM
[[ "$CONFIRM" == "yes" ]] || { echo "Aborted."; exit 1; }

echo "[$(date -u +%FT%TZ)] Restoring from $BACKUP ..."
psql --no-psqlrc --set=ON_ERROR_STOP=1 --single-transaction \
    -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;" \
    -f "$RESTORE_SQL" "$PG_URL"

echo "[$(date -u +%FT%TZ)] Restore complete."
