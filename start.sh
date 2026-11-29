#!/usr/bin/env bash
# start.sh — Launch Perceptron'27 for VS Code Port Forwarding.
# Usage: ./start.sh [port]
# Default port: 8127
set -euo pipefail

PORT="${1:-8127}"
REPO="$(cd "$(dirname "$0")" && pwd)"
BACKEND="$REPO/backend"
PY="$BACKEND/.venv/bin/python"

echo "=== Perceptron'27 Startup ==="

# 1. Check virtualenv
if [[ ! -f "$PY" ]]; then
  echo "ERROR: venv missing. Run: make setup"
  exit 1
fi

# 2. Check PostgreSQL
export PATH="/opt/homebrew/opt/postgresql@15/bin:$PATH"
if ! pg_isready -q 2>/dev/null; then
  echo "Starting PostgreSQL..."
  brew services start postgresql@15 2>/dev/null || true
  sleep 2
  if ! pg_isready -q 2>/dev/null; then
    echo "ERROR: PostgreSQL not running. Start it and retry."
    exit 1
  fi
fi
echo "✓ PostgreSQL running"

# 3. Check/create event database
if ! psql -lqt 2>/dev/null | grep -qw p27_event; then
  echo "Creating p27_event database..."
  createdb p27_event
fi
echo "✓ p27_event database exists"

# 4. Check .env
if [[ ! -f "$BACKEND/.env" ]]; then
  echo "ERROR: backend/.env not found. Copy .env.example and fill in secrets."
  exit 1
fi
echo "✓ .env found"

# 5. Run migrations (safe — no-op if already current)
echo "Running migrations..."
cd "$BACKEND"
.venv/bin/alembic -c alembic.ini upgrade head
cd "$REPO"
echo "✓ Migrations up to date"

# 6. Start uvicorn
echo ""
echo "=== Starting server on port $PORT ==="
echo "    Team App:    http://127.0.0.1:$PORT/team"
echo "    Mission Control: http://127.0.0.1:$PORT/organizer"
echo "    API health:  http://127.0.0.1:$PORT/api/health"
echo ""
echo "Forward port $PORT in VS Code Ports panel → set visibility to Public."
echo "Press Ctrl+C to stop."
echo ""

# Prevent macOS from sleeping during the event.
# -d = disable disk sleep, -i = disable idle sleep.
# Killed automatically when this script exits.
caffeinate -di &
CAFFEINATE_PID=$!
trap "kill $CAFFEINATE_PID 2>/dev/null" EXIT
echo "✓ caffeinate active (Mac will not sleep while server runs)"
echo ""

cd "$BACKEND"
# Single worker: keeps in-memory rate limiter consistent (no split-brain across processes).
# For an 8-team event (~16 concurrent users), one async worker is more than sufficient.
exec .venv/bin/python -m uvicorn app.main:app \
  --host 0.0.0.0 \
  --port "$PORT" \
  --workers 1 \
  --log-level info \
  --access-log
