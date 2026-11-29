#!/bin/sh
# Restore a pg_dump custom-format backup into the configured database.
# Usage: ./scripts/restore.sh <backup.dump>   (STAGING first, then prod)
set -eu
[ $# -eq 1 ] || { echo "usage: restore.sh <backup.dump>"; exit 1; }
pg_restore --clean --if-exists --dbname="$DATABASE_URL" "$1"
echo "restored $1 — verify leaderboard + R5 times against the export"
