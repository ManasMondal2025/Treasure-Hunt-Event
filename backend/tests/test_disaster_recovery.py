"""Real PostgreSQL backup/restore rehearsals, only on a disposable *_test DB."""
import gzip
import os
from pathlib import Path
import subprocess

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from test_postgres import DB_URL, _IS_PG, pg_schema
from conftest import known_token, login_org, login_team, reset_team, set_pin

pytestmark = pytest.mark.skipif(not _IS_PG, reason="requires disposable PostgreSQL database")
ROOT = Path(__file__).resolve().parents[2]


def environment():
    return {**os.environ, "DATABASE_URL": DB_URL,
            "PATH": "/opt/homebrew/opt/postgresql@15/bin:" + os.environ["PATH"]}


def test_real_backup_restores_progress_score_clues_and_event_deadline(client, tmp_path):
    org = login_org(client)
    client.post("/api/v1/organizer/event/restart", json={"reason": "backup rehearsal", "confirm": True}, headers=org)
    reset_team("TH-01")
    set_pin("TH-01", "RestorePin!")
    team = login_team(client, "TH-01", "RestorePin!")
    token = known_token("TH-01", 1, "BACKUP-REAL")
    assert client.post("/api/v1/team/clues/reveal", json={"seq": 1, "n": 1}, headers=team).status_code == 200
    assert client.post("/api/v1/team/checkpoints/verify", json={"token": token}, headers=team).status_code == 200
    before = client.get("/api/v1/team/state", headers=team).json()
    engine = create_engine(DB_URL)
    with engine.connect() as db:
        deadline = db.execute(text("SELECT deadline_at FROM events ORDER BY id LIMIT 1")).scalar()
    result = subprocess.run([str(ROOT / "scripts/backup.sh"), str(tmp_path)], env=environment(), cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    backup = next(tmp_path.glob("p27_backup_*.sql.gz"))
    assert backup.stat().st_mode & 0o077 == 0
    with engine.begin() as db:
        db.execute(text("UPDATE score_ledger SET amount=0 WHERE team_id='TH-01'"))
    assert client.get("/api/v1/team/score", headers=team).json()["score"] == 0
    result = subprocess.run([str(ROOT / "scripts/restore.sh"), str(backup)], input="yes\n", env=environment(), cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    after = client.get("/api/v1/team/state", headers=team).json()
    for key in ["current_seq", "score", "finished", "puzzles", "last_verified"]:
        assert before[key] == after[key]
    with engine.connect() as db:
        assert db.execute(text("SELECT deadline_at FROM events ORDER BY id LIMIT 1")).scalar() == deadline
    engine.dispose()


@pytest.mark.parametrize("corruption", ["gzip", "sql"])
def test_corrupt_restore_preserves_existing_database(tmp_path, corruption):
    engine = create_engine(DB_URL)
    with engine.connect() as db:
        before = db.execute(text("SELECT id, name FROM teams ORDER BY id")).all()
    path = tmp_path / "corrupt.sql.gz"
    if corruption == "gzip":
        path.write_bytes(b"not gzip data")
    else:
        with gzip.open(path, "wt") as file:
            file.write("SELECT 1; THIS_IS_INVALID_SQL;")
    result = subprocess.run([str(ROOT / "scripts/restore.sh"), str(path)], input="yes\n", env=environment(), cwd=ROOT, capture_output=True, text=True)
    assert result.returncode != 0
    with engine.connect() as db:
        assert db.execute(text("SELECT id, name FROM teams ORDER BY id")).all() == before
    engine.dispose()


def test_failed_backup_never_leaves_a_success_named_file(tmp_path):
    bad_url = make_url(DB_URL).set(host="127.0.0.1", port=1, query={"connect_timeout": "1"})
    env = {**environment(), "DATABASE_URL": bad_url.render_as_string(hide_password=False)}
    result = subprocess.run([str(ROOT / "scripts/backup.sh"), str(tmp_path)], env=env, cwd=ROOT, capture_output=True, text=True)
    assert result.returncode != 0
    assert list(tmp_path.iterdir()) == []
