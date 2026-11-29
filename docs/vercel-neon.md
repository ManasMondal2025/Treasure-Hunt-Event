# Vercel + Neon rehearsal deployment

This project serves the participant app at `/team`, Mission Control at
`/organizer`, and the API from one FastAPI app. If this project is the Git
repository root, leave the **Vercel Root Directory** at `./`. If importing an
enclosing repository, set it to `Perceptron27_Treasure_Hunt_Platform`.
The root `pyproject.toml` specifies the FastAPI entrypoint and Python 3.12.
Use a **separate Neon database for rehearsal**. The application must not use
Vercel's temporary filesystem as its database.

## 1. Prepare Neon

Create a Neon project in a region close to the event. In **Connection Details**,
copy the **pooled** connection string for the Vercel app and the **direct**
connection string for one-time migration, seed, and backups. Keep both private.
Change the scheme from `postgresql://` to `postgresql+psycopg://` for Python;
retain the host, database, user, password, and `sslmode=require` query.

Generate three secrets locally and store them in a password manager:

```bash
python3 -c 'import secrets; print(secrets.token_hex(32))'
```

Run this command three times: one for `JWT_SECRET`, one for `QR_PEPPER`, and
one for `SEED_ORGANIZER_PASSWORD`. Keep `QR_PEPPER` with the database backup;
changing it invalidates printed QR tokens. Use a dedicated organiser password
that is at least 12 characters long.

## 2. Migrate and seed the rehearsal database once

From this project's `backend/` directory, use the **direct** connection URL:

```bash
export DATABASE_URL='postgresql+psycopg://USER:PASSWORD@DIRECT_HOST/DB?sslmode=require'
export ENV=prod
export JWT_SECRET='YOUR_GENERATED_SECRET'
export QR_PEPPER='YOUR_GENERATED_PEPPER'
export SEED_ORGANIZER_PASSWORD='YOUR_GENERATED_PASSWORD'
.venv/bin/python -m alembic upgrade head
.venv/bin/python scripts/seed.py --print-tokens
```

Install `backend/requirements.txt` into `backend/.venv` first if it does not
exist. Record the printed team PINs and QR tokens privately. Never paste them
into the repository, an issue, or a screenshot. Do not run `seed.py --reset`
against an event database. Seeding must happen before the public deployment;
the Vercel function does not run migrations or seed on startup.

## 3. Configure Vercel

Create a Vercel project from the Git repository and set the Root Directory as
described above. Choose the FastAPI framework preset and **Fluid
compute**. In Project Settings → Environment Variables, set these for the
rehearsal deployment:

| Variable | Value |
| --- | --- |
| `DATABASE_URL` | Neon **pooled** URL with `postgresql+psycopg://` scheme |
| `ENV` | `prod` |
| `JWT_SECRET` | The generated JWT secret |
| `QR_PEPPER` | The exact pepper used while seeding |
| `SEED_ORGANIZER_ID` | `commander` (or the ID used while seeding) |
| `SEED_ORGANIZER_PASSWORD` | The exact organiser password used while seeding |
| `CORS_ORIGINS` | Empty; both apps use the same Vercel hostname |

The app's default event duration is 7200 seconds; set
`EVENT_DURATION_SECONDS` if the rehearsal needs another duration. Keep the
Neon direct URL out of Vercel unless a later feature explicitly needs it.
Deploy the selected branch from the Vercel dashboard. The code contains no
Vercel account or Neon credentials, so deployment requires those account steps.

## 4. Check the deployment

Run from the project root:

```bash
./scripts/healthcheck.sh https://YOUR-DEPLOYMENT.vercel.app
```

Then open `/organizer`, log in, and start a **rehearsal**. On one phone using
mobile data, open `/team`, log in, scan the printed R1 QR, and buy a clue.
On another network, confirm Mission Control updates and the team can close and
reopen the browser at R2 with the same score and elapsed time. Test all five
riddles, the campus map, and a database backup before using the event database.

Vercel's Fluid compute can serve the app's WebSocket, but connections close at
the function's maximum duration. Mission Control reconnects and refreshes from
the database. With Neon's pooled URL, the PostgreSQL `LISTEN` attempt may be
unavailable; the WebSocket then reads the durable outbox every second. Verify
actual update delay during rehearsal. A separate direct connection can be
added later if the polling load proves too high.

Vercel Hobby is for personal, non-commercial use; check that the event meets
its terms before using that plan. Free limits can change, so review both
dashboards before event day. A successful local test cannot verify a Vercel
build, Neon network access, or mobile carrier behavior.

References: [Vercel FastAPI deployment](https://vercel.com/docs/frameworks/backend/fastapi),
[Vercel WebSockets](https://vercel.com/changelog/websocket-support-is-now-generally-available),
[Vercel Hobby plan](https://vercel.com/docs/plans/hobby),
[Neon free plan](https://neon.com/blog/neon-free-plan-1-gb-per-project).
