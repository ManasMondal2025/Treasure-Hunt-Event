# API Contract — `/api/v1/` (OpenAPI also at `/api/docs`)

Auth: `Authorization: Bearer <session_token>` everywhere. Cookie sessions
(`p27_team`/`p27_org`, httpOnly) also work same-origin but then mutations
require `X-CSRF-Token`. Retry-sensitive mutations accept `Idempotency-Key`.

Error envelope (HTTP status + body): `{code, message, detail?}` with
`code ∈ {auth, forbidden, validation, conflict, expired, rate_limited,
not_found, server}`. No stack traces or secrets are ever returned.

## Auth
- `POST /api/v1/auth/team/login {team_id, pin}` → `{csrf_token, role, session_token}` (429 after 10/min/IP; 5 bad PINs ⇒ 423 lockout 5 min; generic messages)
- `POST /api/v1/auth/team/logout`, `GET /api/v1/auth/team/me` (progress+score)
- `POST /api/v1/auth/organizer/login`, `.../logout`, `GET /api/v1/auth/organizer/me`

## Team gameplay (team session)
- `GET /api/v1/team/state` — current seq, finished, score; riddle text for current
  and solved puzzles, purchased clues (all clues after solving), checkpoint names
  only after verification; last verified, GPS, event
- `GET /api/v1/team/riddles/current`, `POST /api/v1/team/clues/reveal {seq,n}`
  → `{text, penalty, score}` (409 already revealed)
- `POST /api/v1/team/checkpoints/verify {token}` → `{seq, delta, score,
  finished, deduplicated}` (422 invalid/out-of-order/duplicate/expired/disabled)
- `GET /api/v1/team/score` (ledger), `GET /api/v1/leaderboard`,
  `GET /api/v1/event/state`, `POST /api/v1/team/location {lat,lng,accuracy_m,reported_at}`,
  `GET /api/v1/team/announcements?since_id=`
- **Never returned to teams:** QR plaintexts/hashes, other teams' data, PINs.

## Organiser (roles: commander > operator > viewer(read))
- `GET /api/v1/organizer/dashboard|teams|teams/{id}|leaderboard|audit?limit&offset|checkpoints|export`
- `PUT /api/v1/organizer/teams/{id}/puzzles/{seq} {riddle_text?,notes?,enabled?,checkpoint_id?}`
- `PUT /api/v1/organizer/teams/{id}/puzzles/{seq}/clues/{n} {text}` (future reveals only)
- `PUT /api/v1/organizer/checkpoints/{id} {name?,x_pct?,y_pct?,enabled?}`
- `POST /api/v1/organizer/teams/{id}/puzzles/{seq}/qr-token/rotate` → `{qr_token}` **once**
- `POST .../qr-token/revoke`, `POST /api/v1/organizer/qr/export` → all 40
  active credentials in plaintext (**commander-only sanctioned print flow**,
  audited without values; destroy output after printing)
- `POST /api/v1/organizer/checkpoints {id,code,name,x_pct,y_pct,scope?}`
  (409 on duplicate id/code)
- `DELETE /api/v1/organizer/checkpoints/{id}` (409 when history or puzzles
  reference it — disable instead; history is never rewritten)
- `GET /api/v1/organizer/riddles`, `PUT /api/v1/organizer/riddles/{id}`
  `{title?,enabled?,question?,clues?[{text,penalty}],checkpoint_id?}`
  (seed template only; team puzzles are authoritative per team)
- `PUT /api/v1/organizer/config {clue_penalties?[3 ints 0..20], duration_seconds?}`
  — future-only: retunes UNREVEALED clues, adjusts a running deadline.
- `GET /api/v1/organizer/announcements?limit=`
- `POST .../qr-token/revoke`, `POST /api/v1/organizer/teams/{id}/{verify,score-adjustments,lock,unlock}` (reason+confirm required)
- `POST /api/v1/organizer/event/{start,pause,resume,end,restart}` (restart: confirm+reason, keeps progress)
- `POST /api/v1/organizer/announcements`

## Realtime
- `WS /api/v1/ws/dashboard?since_id=` (organiser) uses the session cookie from
  the same origin or an Authorization Bearer header. The first message is a snapshot,
  then `checkpoint.verified|clue.revealed|score.adjusted|event.*|qr.rotated|announcement|gps.updated|team.locked`.
  Reconnect replays missed rows from `outbox_events`. "LIVE" UI must reflect
  last-sync time, never socket existence.
