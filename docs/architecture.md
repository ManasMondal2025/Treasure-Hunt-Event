# Perceptron'27 Treasure Hunt Platform — Architecture

## 1. QR credential model (decision, per Final Build Instructions §1)

Three distinct entities; **no duplicate physical checkpoint records**:

- **`checkpoints`** — physical campus locations. Shared freely: teams TH-01..TH-08
  may all be assigned to `CP-01`. Fields: stable id, code, name, map position
  (image-relative %, organiser-defined), enabled, scope.
- **`team_puzzles`** — assignment entity `(team_id, seq)` UNIQUE, 40 rows.
  Owns per-team riddle text, notes, enabled flag, `checkpoint_id` FK, version.
  `puzzle_clues` owns the 3 clue texts + fixed penalties (2/3/5).
- **`qr_tokens`** — the credential. Columns: `checkpoint_id` NOT NULL,
  `team_puzzle_id` NULLABLE UNIQUE, `token_hash` UNIQUE, `status`
  (active/revoked), `version`.
  - **Shared-physical mode** (`team_puzzle_id IS NULL`): one poster, one token.
    Validation: token must hash-match AND the authenticated team's **next
    eligible puzzle** must be assigned to that checkpoint. A scan can never
    unlock another team's puzzle because eligibility is evaluated against the
    authenticated team's own sequence.
  - **Team-specific mode** (`team_puzzle_id` set): token validates only for
    that exact team puzzle when it is next eligible. No extra checkpoint row.
- Rotation creates a new active row (old revoked, never deleted while history
  references it). History (`checkpoint_completions`) references token id +
  snapshots (checkpoint name, clue texts/deductions), so rotation never
  rewrites scoring. Plaintext is returned **once** at generation (organiser
  print flow) and never stored, logged, or sent to the Team App.

This preserves the event's intended workflow (walk to the physical
checkpoint, scan its poster) while making credentials unpredictable and
team-isolated at validation time.

## 2. System layout

```text
Team App (mobile data) ──HTTPS──┐
                                ├─► FastAPI (serves both frontends same-origin)
Organiser laptop (other net) ───┘         │         PostgreSQL (prod)
                                          │         SQLite (local dev/tests)
                                    WS fan-out (DB-backed outbox)
```

Same-origin serving ⇒ no hardcoded API URLs; httpOnly secure cookies + CSRF
for sessions (no `?user=` impersonation, cf. previous-year weakness).

## 3. Authoritative rules (server-enforced)

- 8 teams TH-01..TH-08, argon2 PINs, rate-limited login + lockout, revocable
  sessions, optional single-device binding.
- Sequential R1→R5 per team; next-eligible-only verification; unique
  completion per (team, checkpoint); idempotency keys + unique constraints make
  retries safe; row-level locking (Postgres `FOR UPDATE`, SQLite immediate txn
  + retry) for concurrent scans/clues.
- Scoring: `max(0, 20 − penalties)` per riddle, 100 cap, ledger-derived;
  clue reveals unique per (team, puzzle, clue), snapshot frozen at reveal;
  manual adjustments are separate ledger entries, never touch `r5_completed_at`.
- Event clock: `scheduled/ready/running/paused/ended/expired` in DB;
  remaining derived server-side; pause freezes, resume continues; restart is
  strongly-confirmed + audited; mutations accepted only if server validation
  time ≤ deadline. Restart never resets scores/progress/timer.
- Leaderboard: score DESC, real R5 time ASC, incomplete last (no fabricated
  timestamps), team_id final tiebreak.
- Mission Control switches between the last verified checkpoint and the latest
  device location. Team phones opt in and request a fix every 20 seconds while
  the page is visible. GPS fixes older than 90 seconds are shown as last seen.
  The local campus blueprint uses an approximate affine fit from OpenStreetMap
  pond and building features. GPS never verifies checkpoints or changes scores.

## 4. Previous-year backend verdict

`treasure-app(1)/treasure-app/app.py` (FastAPI + pandas + CSV): reusable ideas
are team-scoped QR matching and sequential enforcement. Not carried forward:
plaintext passwords, `?user=` identity, CSV races, local timestamps, no
auth/rate-limit/tests/migrations. Left untouched in place.

## 5. Environment notes

- Python 3.10 venv (`backend/.venv`); spec prefers 3.11/3.12 but neither is
  installed here — all pinned deps support 3.10.
- No Docker / local Postgres on this machine → local dev + tests on SQLite;
  production on PostgreSQL via `DATABASE_URL` + Alembic; `docker-compose.yml`
  provided for the VPS.
- PyPI reachable from the venv (system-python SSL failure bypassed by using
  the venv's certifi-backed pip; no verification disabled).
