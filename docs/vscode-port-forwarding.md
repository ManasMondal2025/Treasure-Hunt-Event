# VS Code Port Forwarding — Perceptron'27 Hosting Guide

Use this guide to run the platform on your Mac M4 and make it accessible to
participants over the internet using **VS Code's built-in Port Forwarding**
(no ngrok, no Cloudflare, no paid hosting required).

---

## Prerequisites (one-time setup)

| Requirement | Check |
|-------------|-------|
| Python 3.10+ venv | `backend/.venv/bin/python --version` |
| PostgreSQL 15 installed | `pg_isready` returns OK |
| VS Code with GitHub account signed in | Required for port forwarding |
| `.env` file present | `ls backend/.env` |

**Install the venv once (if missing):**
```bash
make setup
```

---

## Event-Day Startup (every time)

### 1. Start PostgreSQL
```bash
export PATH="/opt/homebrew/opt/postgresql@15/bin:$PATH"
brew services start postgresql@15
# Confirm: pg_isready
```

### 2. Launch the Application
```bash
cd /path/to/Perceptron27_Treasure_Hunt_Platform
./start.sh
```

This single command:
- Confirms PostgreSQL is running
- Ensures the `p27_event` database exists
- Applies any pending Alembic migrations (safe no-op if already up)
- Starts the FastAPI backend on port `8127` with one worker

### 3. Forward the Port in VS Code

1. In VS Code, open the **Ports** panel (`View → Ports` or the bottom status bar).
2. Click **Forward a Port**.
3. Enter port **`8127`**.
4. Right-click the forwarded port row → **Port Visibility → Public**.
5. Hover the row to reveal the **copy icon** → copy the forwarded URL.
   It will look like: `https://XXXX-XXXX-XXXX.app.github.dev`

> **The actual URL is assigned by VS Code and changes each session.**
> There is no way to predict or hardcode it. Copy it fresh every time.

### 4. Share the URL with Participants

| Audience | Path to share |
|----------|---------------|
| Team participants | `<forwarded-URL>/team` |
| Organizers (Mission Control) | `<forwarded-URL>/organizer` |

### 5. Test from an External Device
Open **`<forwarded-URL>/team`** on a phone using **mobile data** (not the same Wi-Fi as your Mac).
- Login with a team ID and PIN (printed from seed).
- Verify the event state shows "scheduled".
- Confirm API calls reach the backend (browser dev tools, Network tab).

---

## How It Works (No CORS, No Hardcoded URLs)

The frontend HTML files (`/team`, `/organizer`) are **served directly by the
same FastAPI process** on the same port. There is no separate frontend server.

- `api-client.js` automatically uses the **same origin** for all API requests.
- WebSocket (`/api/v1/ws/dashboard`) uses `location.host` — automatically
  correct regardless of what VS Code assigns as the forwarding URL.
- There are **no hardcoded localhost URLs** to update when the forwarded URL changes.
- The only thing to do when VS Code assigns a new URL: **copy and share it again**.

---

## Starting the Event

Once all teams are connected and you've confirmed the system works:

1. Open `<forwarded-URL>/organizer` on the organiser laptop.
2. Log in as `commander` with the password from `backend/.env` (`SEED_ORGANIZER_PASSWORD`).
3. Click **Start Event** to begin the countdown timer.
4. Verify the Team App shows "running" event state.

---

## Keeping the Mac Awake (Critical)

```bash
# Prevent sleep for 4 hours (adjust as needed):
caffeinate -d -t 14400 &

# Or in System Settings: Display → Sleep → Never (during event only)
```

Also:
- Keep Mac plugged into power.
- Close unnecessary applications to free memory.
- Keep VS Code as the active window (some systems throttle background processes).

---

## Monitoring During the Event

```bash
# Check PostgreSQL
pg_isready

# Check the backend is running
curl http://127.0.0.1:8127/api/health

# Watch live logs (if start.sh is running in another terminal)
# Logs appear in the terminal where start.sh was launched.

# Check port forwarding: VS Code Ports panel shows active connections.
```

---

## Graceful Shutdown

```bash
# Stop the backend (press Ctrl+C in the terminal running start.sh)
# OR kill by PID:
pkill -f "uvicorn app.main:app"

# Stop PostgreSQL (after the event is over):
brew services stop postgresql@15
```

**Event data is safe**: all scores, completions, and progress are in PostgreSQL.
Stopping the server does not delete any data.

---

## Database Backup (run before and during the event)

```bash
./scripts/backup.sh
# Creates timestamped .sql.gz in ./backups/ with 7-day retention.
```

Schedule during the event:
```bash
# Every 30 minutes (run in a separate terminal):
while true; do ./scripts/backup.sh; sleep 1800; done
```

---

## Recovery Scenarios

### VS Code forwarded URL changed
Nothing to reconfigure. Just:
1. Copy the new URL from the VS Code Ports panel.
2. Share updated `/team` and `/organizer` links to participants.
3. Existing sessions continue working (tokens are stored in the browser/app).

### Backend crashed
```bash
./start.sh    # restart — migrations are no-ops, data is intact
```

### PostgreSQL stopped
```bash
brew services start postgresql@15
./start.sh
```
All data is preserved in the PostgreSQL data directory.

### VS Code Port Forwarding stopped
1. Re-open the Ports panel.
2. The port may re-forward automatically. If not, add port 8127 again.
3. Set visibility to Public.
4. Share the (possibly new) URL.

### Full Mac restart during event
```bash
export PATH="/opt/homebrew/opt/postgresql@15/bin:$PATH"
brew services start postgresql@15
cd /path/to/Perceptron27_Treasure_Hunt_Platform
./start.sh
# Re-forward port 8127 in VS Code Ports panel.
```

---

## Troubleshooting

### "Cannot connect" on participant phone
- Confirm port visibility is **Public** (not Private) in VS Code Ports panel.
- Confirm phone is on **mobile data**, not the same Wi-Fi as the Mac.
- Test: `curl https://<forwarded-URL>/api/health` from any other machine.

### Database connection error on startup
```bash
export PATH="/opt/homebrew/opt/postgresql@15/bin:$PATH"
pg_isready         # should say "accepting connections"
psql -lqt | grep p27_event   # should list the database
```

### "Team frontend not deployed"
The `apps/team-frontend/code.html` file must exist. It should already be there.
```bash
ls apps/team-frontend/code.html
```

### WebSocket not connecting (Mission Control dashboard)
- Confirm `wss://` is used (HTTPS from VS Code forwarding → secure WebSocket).
- The WebSocket URL is built from `location.host` in `api-client.js` — no manual config needed.
- Check organiser token is valid (re-login if session expired).

### CORS errors in browser console
- These should not occur (same-origin serving). If they do:
  - Confirm you are accessing via the VS Code forwarded URL (not `localhost`).
  - Confirm `CORS_ORIGINS` in `backend/.env` is blank.

### "Rate limit exceeded" during testing
Temporarily raise limits in `backend/.env`:
```
RATE_LOGIN=100
RATE_VERIFY=100
RATE_CLUE=100
```
Then restart the server. Restore to 10/30/30 for the actual event.

---

## What Requires Manual Steps (Cannot Be Automated)

| Item | Action required |
|------|-----------------|
| VS Code forwarding URL | Copy from Ports panel each session |
| Port visibility | Must be set to Public manually |
| Team PIN distribution | Print from `seed.py` output; distribute physically |
| QR token printing | Run `seed.py --print-tokens`, print, destroy terminal output |
| `SEED_ORGANIZER_PASSWORD` change | Login to `/organizer` and change via UI |
| Mac sleep prevention | Run `caffeinate` or change System Settings |
| Event start | Organizer must click "Start Event" in Mission Control |

---

## Quick Reference

```bash
# First-time setup
make setup

# Start everything (event day)
./start.sh

# Forward port in VS Code → set Public → copy URL

# Share with participants:
#   Teams:     https://<URL>/team
#   Organizer: https://<URL>/organizer

# Backup
./scripts/backup.sh

# Stop
Ctrl+C  (in start.sh terminal)
```
