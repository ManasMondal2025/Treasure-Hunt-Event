#!/bin/sh
# pg_dump backup. Usage: PG* env set, ./scripts/backup.sh [outdir]
set -eu
OUTDIR="${1:-./backups}"
mkdir -p "$OUTDIR"
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
pg_dump --format=custom --file="$OUTDIR/p27-$STAMP.dump" "$DATABASE_URL"
echo "wrote $OUTDIR/p27-$STAMP.dump — test-restore before relying on it"
