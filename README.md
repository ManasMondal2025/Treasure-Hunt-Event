# Perceptron'27 Treasure Hunt Platform

Production-oriented backend + two integrated frontends for an 8-team,
5-checkpoint, 2-hour campus treasure hunt. Server-authoritative scores,
sequential QR verification, clue ledger, event clock, organiser RBAC,
WebSocket dashboard, GPS panel (optional), exports/backups.

Participant app: five-step mission path, checkpoint unlock animation, and
optional sound/vibration feedback (off by default). Mission Control: a
full-screen event wall for eight teams, recent scans, and GPS accuracy circles
in Current Location mode. GPS circles show the phone's reported accuracy and
do not verify checkpoints.

Originals untouched at `../User Frontend/` and `../Organizer Frontend/`;
working copies live in `apps/`.

## Quickstart (macOS, local)
```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env   # then edit secrets
.venv/bin/alembic -c alembic.ini upgrade head
DATABASE_URL="sqlite:///./dev.db" .venv/bin/python scripts/seed.py
DATABASE_URL="sqlite:///./dev.db" .venv/bin/python -m uvicorn app.main:app --port 8127
# Team App:      http://127.0.0.1:8127/team
# Mission Control: http://127.0.0.1:8127/organizer
# API docs:      http://127.0.0.1:8127/api/docs
```

## Tests
```bash
cd backend && ../backend/.venv/bin/python -m pytest tests/ -q
```
41 tests: auth (8-team login, lockout, CSRF, RBAC), full journeys (100 and
50-point), duplicates/out-of-order/invalid/cross-team rejections, 8-thread
concurrency + idempotency, pause/resume math, expiry + override, restart
persistence, manual verify/audit, score clamp + R5 immutability, lock/unlock,
QR rotate/revoke/print-export, config validation, export redaction, tie-breaks,
GPS separation, WS snapshot/replay, migration-from-scratch, full route×role
contract matrix, QR secrecy sweep, e2e (edit→team-visible, two-session
consistency, refresh, retry-safety, pause/end consistency, audited manual
actions), api-client.js node tests, live serving wiring.

## Docs
`docs/architecture.md` (incl. QR credential model), `docs/api-contract.md`,
`docs/deployment.md` (VM), `docs/vercel-neon.md` (Vercel + Neon),
`docs/failure-recovery.md`, `docs/event-runbook.md`.

## Production
PostgreSQL via `DATABASE_URL`, `ENV=prod`, real secrets in `backend/.env`
(never committed), Caddy/NGINX TLS in front, `scripts/backup.sh` on cron.
Public hosting + real-device validation are pre-event tasks (see runbook).
