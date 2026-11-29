# Deployment on a Linux VM

## 1. Provision
- One Linux VM with Python 3.10 or newer. Install PostgreSQL 15+ on the VM or
  use an existing PostgreSQL server. Create the `p27` database and its owner.
- Point one DNS hostname at the VM. Open TCP 80 and 443 for Caddy. Keep
  Uvicorn on loopback and restrict PostgreSQL to the application host.

## 2. Build
```bash
cd Perceptron27_Treasure_Hunt_Platform
python3 -m venv backend/.venv && backend/.venv/bin/pip install -r backend/requirements.txt
```

## 3. Configure (`backend/.env`, never committed)
Copy `backend/.env.prod.example` to `backend/.env` and fill in its values.
Use `ENV=prod`, a `postgresql+psycopg://` URL with any special characters in
the credentials URL encoded, a generated QR pepper, and a unique organiser
password. Leave `CORS_ORIGINS` empty for this single hostname setup. Preserve
the QR pepper with database backups so restored credentials still work.

## 4. Migrate + seed + provision
```bash
cd backend
.venv/bin/python -m alembic upgrade head
.venv/bin/python scripts/seed.py --print-tokens
```

The seed prints newly created team PINs and the active QR credentials.
You can reprint the QR credentials with the same command.

## 5. Serve

From `backend/`, run a smoke test with:

```bash
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

For the service, set the user, working directory, and paths in
`infrastructure/p27.service` to match the VM, then install it in systemd.
In `infrastructure/Caddyfile`, replace `p27.example.com` with your hostname
and ensure the Caddy user can write to the configured log directory. Validate
the config with `caddy validate --config infrastructure/Caddyfile --adapter caddyfile`.
Share the same HTTPS hostname with `/team` for participants and
`/organizer` for organisers.

## 6. Pre-event connectivity test (mandatory)
Use a disposable rehearsal database. Log in to Mission Control and press
**Start Hunt**. On a phone using mobile data, open `/team`, log in and scan
a test poster using the camera. Confirm Mission Control on a second network
updates automatically. Run `./scripts/healthcheck.sh https://your-hostname`
from the project root, then take and verify a backup.

## 7. Rollback
Restore the previous release and its matching database backup together. Run
`./scripts/restore.sh <backup.sql.gz>` from the project root against staging
first. The restore replaces the database's public schema in one transaction.
