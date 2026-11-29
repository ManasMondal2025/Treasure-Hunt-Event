# Event-day runbook — Perceptron'27 Treasure Hunt (8 teams × 5 checkpoints, 2 h)

## Before (day −1)
- [ ] `alembic upgrade head`; seed verified: 8 teams / 40 puzzles / 120 clues / 40 credentials.
- [ ] 8 team PINs distributed privately and commander password verified.
- [ ] 40 QR posters printed from ONE `--print-tokens` run; each scanned + test-verified against a staging event, then staging DB wiped.
- [ ] HTTPS reachable from mobile data AND a second network (`/team`, `/organizer`, `/api/docs`).
- [ ] Server clock sane; `EVENT_DURATION_SECONDS=7200`; simulation/dev flags OFF (`ENV=prod`).
- [ ] Full backup exported (`/organizer/export` + `backup.sh`); runbook printed.

## During
- Start via Mission Control (audited). Monitor dashboard sync time + remaining.
- Failed scan: check team detail/audit first (safe to retry — idempotent).
- Disconnected team: re-login with PIN; progress reloads from server.
- Emergency override: manual verify or score adjustment with a reason. R5 requires R1–R4 even when using an override.
- Pause only for safety holds (freezes remaining); resume continues.
- In Mission Control, use **Last Checkpoint Location** for QR progress and
  **Current Location** for GPS. Have one phone per team tap **Share location**
  and allow location access. Keep the Team App visible for updates.
- During rehearsal, compare a phone's GPS pin against known campus landmarks.
  Use QR scans for verification. GPS pins are approximate and show **Last seen**
  after 90 seconds without a fix.

## After
- Freeze: END event. Confirm R5 timestamps, tie-breaks (score → R5 time → team id).
- Export leaderboard + audit + archive JSON; `backup.sh`; preserve DB dump.
- Revoke the event's sessions in the database before reusing a public deployment. Archive data securely.
