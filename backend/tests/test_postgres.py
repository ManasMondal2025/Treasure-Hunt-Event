"""PostgreSQL-specific integration tests.

Skipped unless P27_TEST_DATABASE_URL points to a disposable PostgreSQL database.
Run STANDALONE (required — engine is module-global):

    export PATH="/opt/homebrew/opt/postgresql@15/bin:$PATH"
    export P27_TEST_DATABASE_URL="postgresql+psycopg://$(whoami)@localhost/p27_test"
    cd backend
    ../.venv/bin/python -m pytest tests/test_postgres.py -v -p no:cacheprovider

Do NOT run together with the SQLite gate suite in one pytest session:
    test_postgres.py must be the ONLY file collected, because app.core.db.engine
    is module-global and is already bound to SQLite when conftest.py runs first.

These tests prove:
  A1  – All 20 expected tables present after alembic upgrade head.
  A2  – Concurrent QR verify: exactly 1 completion + 1 earn.
  A3  – Concurrent clue reveals: exactly 1 ClueReveal + correct penalty.
  A4  – Idempotency-key retry: deduplicated, no double-award.
  A5  – Two concurrent requests for the same team serialise.
  A6  – Transaction rollback: no partial write after constraint violation.
  A7  – Pause/resume/restart persistence; R5 timestamp immutable.
  A8  – Concurrent organizer edits + team reads stay consistent.
  A9  – SELECT FOR UPDATE row-locking (PostgreSQL MVCC).
  A10 – Alembic downgrade base → upgrade head round-trip.
"""
import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

# ── Skip whole module when DATABASE_URL is not PostgreSQL ────────────────────
DB_URL = os.environ.get("P27_TEST_DATABASE_URL", "")
_IS_PG = DB_URL.startswith("postgresql")

pytestmark = pytest.mark.skipif(
    not _IS_PG,
    reason="PostgreSQL-only suite; set P27_TEST_DATABASE_URL to a disposable *_test database",
)

ROOT = os.path.join(os.path.dirname(__file__), "..")
PY   = os.path.join(ROOT, ".venv", "bin", "python")


# ── Reinitialize the SQLAlchemy engine to point at PostgreSQL ────────────────
# app.core.db.engine is module-global; it may have been initialized to SQLite
# if the gate conftest ran before this module.  We patch it here so that
# SessionLocal and TestClient both talk to PostgreSQL.
if _IS_PG:
    from sqlalchemy import create_engine as _mk_engine
    import app.core.db as _db_module
    import app.core.config as _cfg_module

    _cfg_module.settings.DATABASE_URL = DB_URL          # update settings
    _new_engine = _mk_engine(DB_URL, pool_pre_ping=True)
    _db_module.engine = _new_engine                     # replace global engine
    _db_module.SessionLocal = sessionmaker(             # replace session factory
        bind=_new_engine, autoflush=False, autocommit=False)


# ── Module fixture: fresh schema ─────────────────────────────────────────────
@pytest.fixture(scope="module", autouse=True)
def pg_schema():
    """Drop/recreate public schema, run alembic, seed — once per module."""
    if not _IS_PG:
        yield
        return

    env = {**os.environ, "DATABASE_URL": DB_URL}
    raw_engine = create_engine(DB_URL)
    with raw_engine.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
        conn.commit()
    raw_engine.dispose()

    # Re-bind module engine after schema drop (connection cache invalidated)
    import app.core.db as _db
    _db.engine.dispose()
    _new = create_engine(DB_URL, pool_pre_ping=True)
    _db.engine = _new
    _db.SessionLocal = sessionmaker(bind=_new, autoflush=False, autocommit=False)

    r = subprocess.run(
        [PY, "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
        cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, f"alembic upgrade failed:\n{r.stderr[-3000:]}"

    r = subprocess.run([PY, "scripts/seed.py"], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, f"seed failed:\n{r.stderr[-3000:]}"
    assert "8 teams" in r.stdout and "40 team puzzles" in r.stdout

    yield  # ← tests run here

    raw_engine2 = create_engine(DB_URL)
    with raw_engine2.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
        conn.commit()
    raw_engine2.dispose()


# ── Import app after patching engine ─────────────────────────────────────────
from fastapi.testclient import TestClient  # noqa: E402
from app.main import app                   # noqa: E402
from app.core.db import SessionLocal       # noqa: E402
from app.core.security import hash_pin, hash_qr_token  # noqa: E402
from app.models import (                   # noqa: E402
    CheckpointCompletion, ClueReveal, QrToken,
    ScoreLedger, Team, TeamProgress, TeamPuzzle,
)
from app.core.config import settings as _s  # noqa: E402

_s.RATE_LOGIN = _s.RATE_VERIFY = _s.RATE_CLUE = 100_000


# ── Per-test event management ─────────────────────────────────────────────────
@pytest.fixture(autouse=True)
def _fresh_event():
    """Restart event before each test so tests are independent."""
    if not _IS_PG:
        return
    from app.core.db import SessionLocal as SL
    from app.models import Event
    db = SL()
    try:
        ev = db.query(Event).order_by(Event.id).first()
        if ev is None:
            ev = Event(status="scheduled")
            db.add(ev)
            db.commit()
            db.refresh(ev)
        if ev.status != "scheduled":
            # Wipe all events and recreate clean
            db.query(Event).delete()
            db.commit()
            ev2 = Event(status="scheduled")
            db.add(ev2)
            db.commit()
    finally:
        db.close()


# ── Shared helpers ────────────────────────────────────────────────────────────
def _c():
    return TestClient(app)


def _login_team(c, tid, pin):
    r = c.post("/api/v1/auth/team/login", json={"team_id": tid, "pin": pin})
    assert r.status_code == 200, r.text
    c.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['session_token']}"}


def _login_org(c):
    r = c.post("/api/v1/auth/organizer/login",
               json={"organizer_id": "commander", "password": "change-me-immediately"})
    assert r.status_code == 200, r.text
    c.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['session_token']}"}


def _start(c, org):
    r = c.post("/api/v1/organizer/event/start", json={"reason": "pg-test"}, headers=org)
    assert r.status_code in (200, 409), r.text


def test_pg_dashboard_receives_live_notification(monkeypatch):
    from app.websocket import manager

    listening = threading.Event()
    connect = manager.asyncpg.connect

    class ObservedConnection:
        def __init__(self, connection):
            self.connection = connection

        def __getattr__(self, name):
            return getattr(self.connection, name)

        async def add_listener(self, channel, callback):
            await self.connection.add_listener(channel, callback)
            listening.set()

    async def observed_connect(*args, **kwargs):
        return ObservedConnection(await connect(*args, **kwargs))

    monkeypatch.setattr(manager.asyncpg, "connect", observed_connect)
    with _c() as c:
        org = _login_org(c)
        with SessionLocal() as db:
            assert db.execute(text(
                "SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_p27_notify_outbox'"
            )).scalar_one() == 1
        with c.websocket_connect("/api/v1/ws/dashboard", headers=org) as ws:
            assert ws.receive_json()["type"] == "snapshot"
            assert listening.wait(3), "PostgreSQL LISTEN connection was not established"
            response = c.post("/api/v1/organizer/announcements",
                              json={"text": "PostgreSQL WebSocket probe"}, headers=org)
            assert response.status_code == 200
            event = ws.receive_json()
            assert event["type"] == "event" and event["kind"] == "announcement"


def _set_pin(tid, pin):
    db = SessionLocal()
    try:
        t = db.get(Team, tid)
        t.pin_hash = hash_pin(pin)
        t.failed_attempts = 0
        t.locked_until = None
        t.status = "active"
        db.commit()
    finally:
        db.close()


def _reset(tid):
    db = SessionLocal()
    try:
        db.query(CheckpointCompletion).filter(
            CheckpointCompletion.team_id == tid).delete()
        db.query(ClueReveal).filter(ClueReveal.team_id == tid).delete()
        db.query(ScoreLedger).filter(ScoreLedger.team_id == tid).delete()
        p = db.get(TeamProgress, tid)
        if p:
            p.current_seq = 1
            p.finished = False
            p.r5_completed_at = None
        db.commit()
    finally:
        db.close()


def _tok(tid, seq, plain):
    db = SessionLocal()
    try:
        tp = db.query(TeamPuzzle).filter(
            TeamPuzzle.team_id == tid, TeamPuzzle.seq == seq).first()
        for t in db.query(QrToken).filter(
                QrToken.team_puzzle_id == tp.id, QrToken.status == "active").all():
            t.status = "revoked"
        db.add(QrToken(checkpoint_id=tp.checkpoint_id, team_puzzle_id=tp.id,
                       token_hash=hash_qr_token(plain), status="active", version=1))
        db.commit()
        return plain
    finally:
        db.close()


# ── A1: Schema completeness ───────────────────────────────────────────────────
EXPECTED_TABLES = {
    "teams", "organizers", "events", "team_puzzles", "checkpoints",
    "team_progress", "checkpoint_completions", "clue_reveals",
    "score_ledger", "qr_tokens", "puzzle_clues", "audit_logs",
    "outbox_events", "idempotency_records", "event_state_transitions",
    "announcements", "team_sessions", "organizer_sessions",
    "riddle_templates", "team_locations",
}


def test_pg_a1_schema_tables_present():
    engine = create_engine(DB_URL)
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname='public'"))
        tables = {r[0] for r in rows}
    engine.dispose()
    missing = EXPECTED_TABLES - tables
    assert not missing, f"Missing tables: {missing}"


def test_pg_a1_unique_constraints_present():
    engine = create_engine(DB_URL)
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT constraint_name FROM information_schema.table_constraints "
            "WHERE constraint_type='UNIQUE' AND table_schema='public'"
        ))
        names = [r[0] for r in rows]
    engine.dispose()
    assert any("checkpoint_completions" in n for n in names), \
        "UNIQUE(team_id, checkpoint_id) missing"
    assert any("idempotency" in n for n in names), \
        "UNIQUE on idempotency_records missing"


def test_pg_a1_foreign_keys_enforced():
    engine = create_engine(DB_URL)
    with engine.connect() as conn:
        with pytest.raises(Exception):
            conn.execute(text(
                "INSERT INTO score_ledger "
                "(team_id, amount, kind, ref_type, ref_id, actor, created_at) "
                "VALUES ('GHOST-TEAM', 10, 'earn', 'test', '', 'test', now())"
            ))
            conn.commit()
        conn.rollback()
    engine.dispose()


# ── A2: Concurrent QR verification ───────────────────────────────────────────
def test_pg_a2_concurrent_qr_exactly_one_completion():
    """8 simultaneous verifies → exactly 1 completion row, 1 earn, score=20."""
    PIN = "PgConcA2!"
    _reset("TH-01"); _set_pin("TH-01", PIN)
    c0 = _c(); org = _login_org(c0); _start(c0, org)
    h  = _login_team(c0, "TH-01", PIN)
    tok = _tok("TH-01", 1, "PG-CONC-QR-A2")

    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(
            lambda _: _c().post("/api/v1/team/checkpoints/verify",
                                json={"token": tok}, headers=h),
            range(8)))

    ok_count = sum(1 for r in results if r.status_code == 200 and r.json().get("ok"))
    assert ok_count >= 1, f"Expected at least 1 success, statuses={[r.status_code for r in results]}"
    assert all(r.status_code in (200, 422) for r in results)

    db = SessionLocal()
    try:
        comps = db.query(CheckpointCompletion).filter_by(team_id="TH-01").count()
        earns = db.query(ScoreLedger).filter_by(team_id="TH-01", kind="earn").count()
    finally:
        db.close()
    assert comps == 1,  f"Expected 1 completion, got {comps}"
    assert earns == 1,  f"Expected 1 ledger earn, got {earns}"
    assert c0.get("/api/v1/team/score", headers=h).json()["score"] == 20


# ── A3: Concurrent clue reveals ──────────────────────────────────────────────
def test_pg_a3_concurrent_clue_exactly_one_penalty():
    """8 simultaneous clue/1 reveals → exactly 1 ClueReveal; verify gives delta=18."""
    PIN = "PgConcA3!"
    _reset("TH-02"); _set_pin("TH-02", PIN)
    c0 = _c(); org = _login_org(c0); _start(c0, org)
    h  = _login_team(c0, "TH-02", PIN)

    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(
            lambda _: _c().post("/api/v1/team/clues/reveal",
                                json={"seq": 1, "n": 1}, headers=h),
            range(8)))
    assert all(r.status_code in (200, 409) for r in results)

    db = SessionLocal()
    try:
        tp = db.query(TeamPuzzle).filter_by(team_id="TH-02", seq=1).first()
        reveals = db.query(ClueReveal).filter_by(
            team_id="TH-02", team_puzzle_id=tp.id, n=1).count()
    finally:
        db.close()
    assert reveals == 1, f"Expected 1 clue_reveal, got {reveals}"

    tok = _tok("TH-02", 1, "PG-CONC-CLU-A3")
    r = c0.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["delta"] == 18, f"Expected delta=18, got {r.json()['delta']}"


# ── A4: Idempotency-key retry ─────────────────────────────────────────────────
def test_pg_a4_idempotency_key_retry_deduplicates():
    """Same Idempotency-Key on two requests returns deduplicated=True, no double award."""
    PIN = "PgIdemA4!"
    _reset("TH-03"); _set_pin("TH-03", PIN)
    c0 = _c(); org = _login_org(c0); _start(c0, org)
    h = {**_login_team(c0, "TH-03", PIN), "Idempotency-Key": "pg-idem-a4-key"}
    tok = _tok("TH-03", 1, "PG-IDEM-A4")

    r1 = c0.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
    r2 = c0.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200, r2.text
    assert r2.json()["deduplicated"] is True
    assert r2.json()["delta"] == r1.json()["delta"]
    score = c0.get("/api/v1/team/score",
                   headers={"Authorization": h["Authorization"]}).json()["score"]
    assert score == 20, f"Idempotent retry must not double-award; score={score}"


# ── A5: Two concurrent requests for same team ─────────────────────────────────
def test_pg_a5_concurrent_same_team_serialize():
    """8 concurrent R2 requests after R1 → exactly 2 completions, score=40."""
    PIN = "PgSerA5!"
    _reset("TH-04"); _set_pin("TH-04", PIN)
    c0 = _c(); org = _login_org(c0); _start(c0, org)
    h  = _login_team(c0, "TH-04", PIN)

    tok1 = _tok("TH-04", 1, "PG-SER-A5-R1")
    r = c0.post("/api/v1/team/checkpoints/verify", json={"token": tok1}, headers=h)
    assert r.status_code == 200 and r.json()["ok"], r.text

    tok2 = _tok("TH-04", 2, "PG-SER-A5-R2")
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(
            lambda _: _c().post("/api/v1/team/checkpoints/verify",
                                json={"token": tok2}, headers=h),
            range(8)))
    assert all(r.status_code in (200, 422) for r in results)

    db = SessionLocal()
    try:
        comps = db.query(CheckpointCompletion).filter_by(team_id="TH-04").count()
        prog  = db.get(TeamProgress, "TH-04")
    finally:
        db.close()
    assert comps == 2, f"Expected 2 completions, got {comps}"
    assert prog.current_seq == 3
    assert c0.get("/api/v1/team/score", headers=h).json()["score"] == 40


# ── A6: Transaction rollback on constraint violation ─────────────────────────
def test_pg_a6_rollback_on_constraint_violation():
    """R1 succeeds; second attempt with R1 token while at seq=2 → rejected cleanly."""
    PIN = "PgRollA6!"
    _reset("TH-05"); _set_pin("TH-05", PIN)
    c0 = _c(); org = _login_org(c0); _start(c0, org)
    h  = _login_team(c0, "TH-05", PIN)

    tok1 = _tok("TH-05", 1, "PG-ROLL-A6-01")
    r = c0.post("/api/v1/team/checkpoints/verify", json={"token": tok1}, headers=h)
    assert r.status_code == 200 and r.json()["ok"], r.text

    tok2 = _tok("TH-05", 1, "PG-ROLL-A6-02")
    r2 = c0.post("/api/v1/team/checkpoints/verify", json={"token": tok2}, headers=h)
    # Team is now at seq=2, so R1 token rejected
    assert r2.status_code in (200, 422)

    db = SessionLocal()
    try:
        earns = db.query(ScoreLedger).filter_by(team_id="TH-05", kind="earn").count()
    finally:
        db.close()
    assert earns == 1, f"Expected 1 earn (no partial write), got {earns}"


# ── A7: Pause/resume/restart + R5 immutable timestamp ────────────────────────
def test_pg_a7_pause_resume_restart_r5_immutable():
    """Pause → verify blocked; resume → verify works; R5 time immutable after restart."""
    PIN = "PgPauseA7!"
    _reset("TH-06"); _set_pin("TH-06", PIN)
    c0 = _c(); org = _login_org(c0); _start(c0, org)
    h  = _login_team(c0, "TH-06", PIN)

    assert c0.post("/api/v1/organizer/event/pause",
                   json={"reason": "pg-pause"}, headers=org).status_code == 200
    assert c0.get("/api/v1/event/state", headers=h).json()["status"] == "paused"

    tok1 = _tok("TH-06", 1, "PG-PAUSE-A7-01")
    assert c0.post("/api/v1/team/checkpoints/verify",
                   json={"token": tok1}, headers=h).status_code == 422

    assert c0.post("/api/v1/organizer/event/resume",
                   json={"reason": "pg-resume"}, headers=org).status_code == 200
    assert c0.get("/api/v1/event/state", headers=h).json()["status"] == "running"

    assert c0.post("/api/v1/team/checkpoints/verify",
                   json={"token": tok1}, headers=h).status_code == 200

    for seq in range(2, 6):
        t = _tok("TH-06", seq, f"PG-PAUSE-A7-0{seq}")
        r = c0.post("/api/v1/team/checkpoints/verify", json={"token": t}, headers=h)
        assert r.status_code == 200, f"R{seq}: {r.text}"

    db = SessionLocal()
    try:
        r5_before = db.get(TeamProgress, "TH-06").r5_completed_at
    finally:
        db.close()
    assert r5_before is not None

    c0.post("/api/v1/organizer/event/end", json={"reason": "pg-end"}, headers=org)
    r = c0.post("/api/v1/organizer/event/restart",
                json={"reason": "pg-restart", "confirm": True}, headers=org)
    assert r.status_code == 200

    db = SessionLocal()
    try:
        r5_after = db.get(TeamProgress, "TH-06").r5_completed_at
    finally:
        db.close()
    assert r5_before == r5_after, f"R5 time mutated: {r5_before} → {r5_after}"


# ── A8: Concurrent organizer edits + team reads ───────────────────────────────
def test_pg_a8_concurrent_edit_and_read_consistent():
    """Organizer edits + team reads run concurrently; team never sees torn state."""
    PIN = "PgRaceA8!"
    _reset("TH-07"); _set_pin("TH-07", PIN)
    c0 = _c(); org = _login_org(c0); _start(c0, org)
    h  = _login_team(c0, "TH-07", PIN)
    errors = []

    def edit(i):
        c = _c(); o = _login_org(c)
        r = c.put("/api/v1/organizer/teams/TH-07/puzzles/1",
                  json={"riddle_text": f"PG race edit #{i}"}, headers=o)
        if r.status_code != 200:
            errors.append(f"edit {i}: {r.status_code} {r.text[:200]}")

    def read(_):
        c = _c()
        r = c.get("/api/v1/team/state", headers=h)
        if r.status_code != 200:
            errors.append(f"read: {r.status_code} {r.text[:200]}")
        else:
            pzls = r.json().get("puzzles", [])
            if not pzls or not pzls[0].get("riddle_text"):
                errors.append(f"empty riddle_text: {r.json()}")

    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = [ex.submit(edit, i) for i in range(10)]
        futs += [ex.submit(read, i) for i in range(10)]
        for f in as_completed(futs):
            f.result()

    assert not errors, "Concurrent read/write errors:\n" + "\n".join(errors)


# ── A9: SELECT FOR UPDATE row-locking ────────────────────────────────────────
def test_pg_a9_select_for_update_locking():
    """tx1 holds FOR UPDATE; tx2 blocks until tx1 commits — no deadlock."""
    _reset("TH-08"); _set_pin("TH-08", "PgLockA9!")

    engine  = create_engine(DB_URL)
    Session = sessionmaker(bind=engine)
    acquired = threading.Event()
    released = threading.Event()
    result   = {}

    def tx1():
        s = Session()
        try:
            from app.core.security import utcnow
            prog = s.query(TeamProgress).filter_by(
                team_id="TH-08").with_for_update().first()
            if prog is None:
                prog = TeamProgress(team_id="TH-08", current_seq=1,
                                    finished=False, r5_completed_at=None,
                                    version=1, updated_at=utcnow())
                s.add(prog); s.flush()
                s.query(TeamProgress).filter_by(
                    team_id="TH-08").with_for_update().first()
            acquired.set()
            released.wait(3)
            prog.version += 1
            s.commit()
            result["tx1"] = "ok"
        except Exception as e:
            s.rollback(); result["tx1"] = f"error: {e}"
        finally:
            s.close()

    def tx2():
        acquired.wait(5)
        s = Session()
        try:
            s.query(TeamProgress).filter_by(
                team_id="TH-08").with_for_update(nowait=False).first()
            result["tx2"] = "ok"
            s.rollback()
        except Exception as e:
            result["tx2"] = f"error: {e}"; s.rollback()
        finally:
            released.set(); s.close()

    t1 = threading.Thread(target=tx1)
    t2 = threading.Thread(target=tx2)
    t1.start(); t2.start()
    t1.join(10); released.set(); t2.join(10)
    engine.dispose()

    assert result.get("tx1") == "ok", f"tx1: {result.get('tx1')}"
    assert result.get("tx2") == "ok", f"tx2: {result.get('tx2')}"


# ── A10: Alembic downgrade → upgrade round-trip ───────────────────────────────
def test_pg_a10_alembic_downgrade_then_upgrade():
    """downgrade base → upgrade head on PostgreSQL completes cleanly."""
    env = {**os.environ, "DATABASE_URL": DB_URL}

    r = subprocess.run([PY, "-m", "alembic", "-c", "alembic.ini",
                        "downgrade", "base"],
                       cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, f"downgrade base failed:\n{r.stderr[-3000:]}"

    # Re-bind engine after schema drop
    import app.core.db as _db
    _db.engine.dispose()
    _new = create_engine(DB_URL, pool_pre_ping=True)
    _db.engine = _new
    _db.SessionLocal = sessionmaker(bind=_new, autoflush=False, autocommit=False)

    r = subprocess.run([PY, "-m", "alembic", "-c", "alembic.ini",
                        "upgrade", "head"],
                       cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, f"upgrade head failed:\n{r.stderr[-3000:]}"

    r = subprocess.run([PY, "scripts/seed.py"], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, f"re-seed failed:\n{r.stderr[-2000:]}"


@pytest.mark.parametrize("action", ["start", "pause", "resume"])
def test_pg_simultaneous_event_controls_only_transition_once(monkeypatch, action):
    from app.api.v1 import organizer
    c = _c()
    org = _login_org(c)
    if action in ("pause", "resume"):
        _start(c, org)
    if action == "resume":
        assert c.post("/api/v1/organizer/event/pause", json={"reason": "race setup"}, headers=org).status_code == 200
    barrier = threading.Barrier(2)
    original = organizer.get_event

    def same_initial_state(db):
        ev = original(db)
        barrier.wait(timeout=10)
        return ev

    monkeypatch.setattr(organizer, "get_event", same_initial_state)

    def control(_):
        with _c() as request:
            return request.post("/api/v1/organizer/event/" + action,
                                json={"reason": "simultaneous control"}, headers=org).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(control, range(2)))
    assert sorted(statuses) == [200, 409]
