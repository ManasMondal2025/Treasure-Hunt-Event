# Failure recovery

## Ambiguous scan timeout (team unsure if scan counted)
1. Do NOT re-scan blindly — but re-scanning is safe: unique
   `(team, checkpoint)` + idempotency keys make retries return
   `deduplicated:true` with zero extra points.
2. Team App: pull-to-refresh `GET /api/v1/team/state` shows authoritative progress.
3. Organiser: check `GET /api/v1/organizer/teams/{id}` + audit `VERIFY_*`.

## Database
- From the project root, `scripts/backup.sh` writes a timestamped `.sql.gz` file.
- Restore to staging first with `scripts/restore.sh <backup.sql.gz>`. Verify the leaderboard and R5 times against the export.
- Connection loss mid-request: client retries with same Idempotency-Key; server never reports success before commit.
- Migration failure: `alembic history`; fix forward (no destructive downgrades in prod).

## Process restart
Event clock, scores, progress reconstruct from DB (tested). Paused stays
paused; expired stays expired. Verify with `/api/v1/event/state`.

## Organiser mistakes
- Bad config edit: re-PUT previous values (audit shows actor + before/after context); history/ledger/R5 untouched by design.
- Accidental reset: restore from backup (reset itself is confirm+reason+audited).
- Lost organiser password: provision a new commander via `scripts/provision_organizer.py` (server shell access required).
- Lost team session: team re-logs in with PIN (old session revoked on new login if single-device enabled; otherwise both valid until expiry).
- QR poster damaged: rotate that puzzle's credential, reprint single poster.

## Concurrency and retry coverage
Duplicate, out-of-order and revoked credentials are rejected or deduplicated
without extra points. The same Idempotency-Key can recover a committed scan
or manual verification after its response is lost. SQLite transactions use
an explicit BEGIN so releasing a savepoint cannot commit a partial operation.

## Expanded recovery rehearsal (2026-11-29)

The regression suites run against disposable databases and a live local API.
Browser tests use real Chromium. The QR pixel test feeds generated QR images
through the bundled decoder using a simulated video stream; it does not
replace the decoder or submit a manually entered token.

| Scenario | Expected outcome verified by tests |
| --- | --- |
| Close browser, clear its storage, sign in again | Same puzzle, points and purchased clues; event time continues |
| Refresh just after verification | No lost award or skipped next checkpoint |
| Finish and return later | Results and official R5 timestamp preserved |
| Lose scan or clue response | Retry/relogin recovers one committed result without duplicate points/penalties |
| Expired session or ended event | Login required, or gameplay locked; previous progress remains |
| Second phone or offline phone returns | Visible puzzle and score reconcile from server |
| Switch between team and organiser pages | Role-specific session storage preserves each login |
| Change device clock | Countdown uses monotonic elapsed time; official deadline stays server-side |
| Background during pause/end | Correct paused/expired state restored on foreground |
| Edit duration after pause | Duration delta preserves paused time |
| Late camera permission after leaving scanner | Returned camera tracks stopped immediately |
| Background scanner and return | Camera released while hidden and restarted on return |
| Kill and restart API process | Database progress and clock survive; organiser WebSocket reconnects |
| Inject failure before scan commit | No partial completion or score; retry succeeds once |
| Multiple teams at one checkpoint | Labels separated with connector lines and individually clickable |
| Invalid configuration or manual ruling | Reject duplicate checkpoint assignment, remapping completed checkpoints, blank reasons and mismatched team IDs |
| Actual PostgreSQL backup/restore | Scores, clues, progress and deadline restored; corrupt backup cannot damage existing database |
| Two organisers issue the same event command simultaneously | One transition succeeds, the other returns a conflict after a locked state recheck |

Final audit results: 75 backend checks, 35 browser checks and 44 PostgreSQL
checks passed, covering 130 distinct cases (the PostgreSQL run repeats 24
backend cases). The 20 PostgreSQL-only checks skipped by the default backend
run all passed in the separate PostgreSQL run. These are test results for the
local application, not a guarantee covering every device or hosting service.

Six deterministic generated journeys each mix 100 scan/clue/retry actions and
compare the API against an independent score/progress model after every action.
Both SQLite and PostgreSQL run this model.

Run from `backend/` after installing the backend and browser test dependencies:

```bash
.venv/bin/python -m pip install playwright==1.49.1 qrcode==8.2
.venv/bin/python -m playwright install chromium
.venv/bin/python -m pytest tests -q -p no:cacheprovider
```

The optional `qrcode` package is needed only for the camera pixel test. Without
it that test is skipped; do not count that as a camera pass. PostgreSQL checks
are skipped in the default run and must be run separately against an explicitly
selected disposable database ending in `_test`:

```bash
P27_TEST_DATABASE_URL='postgresql+psycopg://USER@HOST/p27_test' \
  .venv/bin/python -m pytest tests/test_postgres.py tests/test_edge_boundaries.py tests/test_disaster_recovery.py -q
```

The PostgreSQL tests recreate their test database's public schema. Never point
them at the event database. Backup/restore tests require matching PostgreSQL
client tools (`pg_dump`, `psql`) in PATH.

### Remaining event rehearsal

These tests establish the covered application behaviours, not every possible
failure. Before the event, repeat a complete journey on the final hosted URL,
including function-duration reconnects if using serverless hosting. Use actual
Android and iOS phones on separate mobile networks for camera permission,
lighting/focus, GPS accuracy and calibration, locked-screen suspension, and
interrupted connectivity. Confirm the production backup location and restore
procedure. A local simulated video stream cannot certify physical cameras.
