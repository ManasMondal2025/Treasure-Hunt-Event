"""Phase-2 gate tests: file SQLite (thread-shared), seeded via scripts/seed.py.

PostgreSQL integration uses an explicitly selected, disposable test database.
"""
import os
import subprocess
import sys
import tempfile
from sqlalchemy.engine import make_url

PG_TEST_URL = os.environ.get("P27_TEST_DATABASE_URL", "")
_USE_SQLITE = not PG_TEST_URL
if PG_TEST_URL:
    url = make_url(PG_TEST_URL)
    if (url.get_backend_name() != "postgresql" or not url.database
            or not url.database.endswith("_test") or "dbname" in url.query):
        raise RuntimeError("P27_TEST_DATABASE_URL must point to a disposable PostgreSQL database ending in _test")
    os.environ["DATABASE_URL"] = PG_TEST_URL

if _USE_SQLITE:
    _test_directory = tempfile.TemporaryDirectory(prefix="p27-gate-")
    DB_PATH = os.path.join(_test_directory.name, "gate.db")
    DB = DB_PATH
    os.environ["DATABASE_URL"] = f"sqlite:///{DB}"
os.environ["JWT_SECRET"] = "test-secret-that-is-long-enough-for-tests"
os.environ["QR_PEPPER"] = "test-pepper"
os.environ["ENV"] = "dev"
os.environ["SEED_ORGANIZER_ID"] = "commander"
os.environ["SEED_ORGANIZER_PASSWORD"] = "change-me-immediately"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
PY = os.path.join(ROOT, ".venv", "bin", "python")


def _seed():
    r = subprocess.run([PY, "scripts/seed.py"], cwd=ROOT, env={**os.environ},
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]


if _USE_SQLITE:
    _seed()

from app.core.config import settings  # noqa: E402
# Rate limits are tested nowhere here; the suite logs in dozens of times
# from one test IP, so disable them (production keeps real limits).
settings.RATE_LOGIN = 100000
settings.RATE_VERIFY = 100000
settings.RATE_CLUE = 100000
from app.core.security import hash_pin  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Organizer, Team, TeamSession  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def set_pin(team_id: str, pin: str):
    db = SessionLocal()
    try:
        t = db.get(Team, team_id)
        t.pin_hash = hash_pin(pin)
        t.failed_attempts = 0
        t.locked_until = None
        t.status = "active"
        db.query(TeamSession).filter(TeamSession.team_id == team_id).update({"revoked": True})
        db.commit()
    finally:
        db.close()


def add_operator(org_id="op1"):
    db = SessionLocal()
    try:
        if db.get(Organizer, org_id) is None:
            db.add(Organizer(id=org_id, pin_hash=hash_pin("Oppass123"), role="operator",
                             active=True))
            db.commit()
    finally:
        db.close()


def login_team(client: TestClient, team_id: str, pin: str) -> dict:
    r = client.post("/api/v1/auth/team/login", json={"team_id": team_id, "pin": pin})
    assert r.status_code == 200, r.text
    tok = r.json()["session_token"]
    client.cookies.clear()  # Bearer-only from here; cookie would trigger CSRF
    return {"Authorization": f"Bearer {tok}"}


def login_org(client: TestClient, org_id="commander", pw="change-me-immediately") -> dict:
    r = client.post("/api/v1/auth/organizer/login",
                    json={"organizer_id": org_id, "password": pw})
    assert r.status_code == 200, r.text
    tok = r.json()["session_token"]
    client.cookies.clear()
    return {"Authorization": f"Bearer {tok}"}


def reset_team(team_id: str):
    """Wipe gameplay rows so a test starts from a clean slate."""
    from app.models import (CheckpointCompletion, ClueReveal, ScoreLedger, TeamProgress)
    db = SessionLocal()
    try:
        db.query(CheckpointCompletion).filter(
            CheckpointCompletion.team_id == team_id).delete()
        db.query(ClueReveal).filter(ClueReveal.team_id == team_id).delete()
        db.query(ScoreLedger).filter(ScoreLedger.team_id == team_id).delete()
        prog = db.get(TeamProgress, team_id)
        if prog:
            prog.current_seq = 1
            prog.finished = False
            prog.r5_completed_at = None
        db.commit()
    finally:
        db.close()


_token_counter = [0]


def known_token(team_id: str, seq: int, plaintext: str) -> str:
    """Insert a test-only credential with KNOWN plaintext for a team puzzle."""
    from app.core.security import hash_qr_token
    from app.models import QrToken, TeamPuzzle
    _token_counter[0] += 1
    plaintext = f"{plaintext}#{_token_counter[0]}"
    db = SessionLocal()
    try:
        tp = db.query(TeamPuzzle).filter(TeamPuzzle.team_id == team_id,
                                         TeamPuzzle.seq == seq).first()
        for t in db.query(QrToken).filter(QrToken.team_puzzle_id == tp.id,
                                           QrToken.status == "active").all():
            t.status = "revoked"  # same semantics as rotation
        row = QrToken(checkpoint_id=tp.checkpoint_id, team_puzzle_id=tp.id,
                      token_hash=hash_qr_token(plaintext), status="active", version=1)
        db.add(row)
        db.commit()
        return plaintext
    finally:
        db.close()
