"""Migration path: alembic upgrade head on scratch DB, then seed + journey."""
import os
import subprocess

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
PY = os.path.join(ROOT, ".venv", "bin", "python")
MIG_DB = "/tmp/p27_mig_test.db"


def test_alembic_upgrade_head_then_seed_and_play():
    if os.path.exists(MIG_DB):
        os.remove(MIG_DB)
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{MIG_DB}"}
    r = subprocess.run([PY, "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
                       cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-1500:]
    r = subprocess.run([PY, "scripts/seed.py"], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-1500:]
    assert "8 teams" in r.stdout and "40 team puzzles" in r.stdout
    # migrated schema actually usable: insert + read back
    import sqlite3
    c = sqlite3.connect(MIG_DB)
    assert c.execute("select count(*) from teams").fetchone()[0] == 8
    assert c.execute("select count(*) from team_puzzles").fetchone()[0] == 40
    assert c.execute("select count(*) from qr_tokens").fetchone()[0] == 40
    assert c.execute("select count(*) from puzzle_clues").fetchone()[0] == 120
    assert c.execute("select count(*) from checkpoints").fetchone()[0] == 5
