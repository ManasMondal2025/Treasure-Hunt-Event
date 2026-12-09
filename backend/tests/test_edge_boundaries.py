"""Boundary checks: configuration, credentials, snapshots and generated journeys."""
from datetime import timedelta
import random

import pytest

from app.core.db import SessionLocal
from app.core.security import utcnow
from app.models import Checkpoint, CheckpointCompletion, ClueReveal, Event, ScoreLedger, TeamPuzzle
from conftest import known_token, login_org, login_team, reset_team, set_pin
from test_postgres import pg_schema


@pytest.fixture()
def scenario(client):
    org = login_org(client)
    assert client.post("/api/v1/organizer/event/restart", json={"reason": "boundary tests", "confirm": True}, headers=org).status_code == 200
    reset_team("TH-08")
    set_pin("TH-08", "BoundaryPin!")
    with SessionLocal() as db:
        for seq in range(1, 6):
            tp = db.query(TeamPuzzle).filter_by(team_id="TH-08", seq=seq).one()
            tp.enabled = True
            tp.checkpoint_id = f"CP-{seq:02d}"
            db.get(Checkpoint, tp.checkpoint_id).enabled = True
        db.commit()
    team = login_team(client, "TH-08", "BoundaryPin!")
    tokens = {seq: known_token("TH-08", seq, f"BOUNDARY-{seq}") for seq in range(1, 6)}
    yield org, team, tokens
    with SessionLocal() as db:
        for cp in db.query(Checkpoint).all():
            cp.enabled = True
        for tp in db.query(TeamPuzzle).filter_by(team_id="TH-08"):
            tp.enabled = True
            tp.checkpoint_id = f"CP-{tp.seq:02d}"
        db.commit()


@pytest.mark.parametrize("checkpoint,expected", [("missing-checkpoint", 422), ("CP-02", 409)])
def test_invalid_or_reused_checkpoint_assignment_is_rejected(client, scenario, checkpoint, expected):
    org, _, _ = scenario
    r = client.put("/api/v1/organizer/teams/TH-08/puzzles/1", json={"checkpoint_id": checkpoint}, headers=org)
    assert r.status_code == expected
    with SessionLocal() as db:
        assert db.query(TeamPuzzle).filter_by(team_id="TH-08", seq=1).one().checkpoint_id == "CP-01"


def test_verified_checkpoint_assignment_cannot_rewrite_history(client, scenario):
    org, team, tokens = scenario
    assert client.post("/api/v1/team/checkpoints/verify", json={"token": tokens[1]}, headers=team).status_code == 200
    assert client.post("/api/v1/organizer/checkpoints", json={"id": "CP-AUDIT", "code": "AUDIT", "name": "Audit point", "x_pct": 10, "y_pct": 10}, headers=org).status_code in (200, 409)
    r = client.put("/api/v1/organizer/teams/TH-08/puzzles/1", json={"checkpoint_id": "CP-AUDIT"}, headers=org)
    assert r.status_code == 409


@pytest.mark.parametrize("disabled", ["puzzle", "checkpoint"])
def test_disabled_assignment_cannot_charge_for_clues(client, scenario, disabled):
    org, team, _ = scenario
    route = "/api/v1/organizer/teams/TH-08/puzzles/1" if disabled == "puzzle" else "/api/v1/organizer/checkpoints/CP-01"
    assert client.put(route, json={"enabled": False}, headers=org).status_code == 200
    assert client.post("/api/v1/team/clues/reveal", json={"seq": 1, "n": 1}, headers=team).status_code == 422
    with SessionLocal() as db:
        assert db.query(ClueReveal).filter_by(team_id="TH-08").count() == 0


def test_manual_verify_retries_are_idempotent(client, scenario):
    org, team, _ = scenario
    body = {"team_id": "TH-08", "seq": 1, "reason": "retry rehearsal", "confirm": True}
    headers = {**org, "Idempotency-Key": "boundary-manual-retry"}
    first = client.post("/api/v1/organizer/teams/TH-08/verify", json=body, headers=headers)
    again = client.post("/api/v1/organizer/teams/TH-08/verify", json=body, headers=headers)
    assert first.status_code == again.status_code == 200
    assert again.json()["deduplicated"] is True
    assert client.get("/api/v1/team/score", headers=team).json()["score"] == 20


@pytest.mark.parametrize("kind", ["locked", "disabled-puzzle", "disabled-checkpoint"])
def test_manual_verification_needs_explicit_override_for_disabled_gameplay(client, scenario, kind):
    org, _, _ = scenario
    if kind == "locked":
        client.post("/api/v1/organizer/teams/TH-08/lock", json={"reason": "test hold"}, headers=org)
    else:
        route = "/api/v1/organizer/teams/TH-08/puzzles/1" if kind == "disabled-puzzle" else "/api/v1/organizer/checkpoints/CP-01"
        client.put(route, json={"enabled": False}, headers=org)
    body = {"team_id": "TH-08", "seq": 1, "reason": "test ruling", "confirm": True}
    assert client.post("/api/v1/organizer/teams/TH-08/verify", json=body, headers=org).status_code == 422


@pytest.mark.parametrize("path,body", [
    ("score-adjustments", {"delta": 5, "reason": "   ", "confirm": True}),
    ("lock", {"reason": "   "}),
    ("verify", {"team_id": "TH-01", "seq": 1, "reason": "wrong team", "confirm": True}),
])
def test_invalid_admin_ruling_rejected(client, scenario, path, body):
    org, _, _ = scenario
    assert client.post("/api/v1/organizer/teams/TH-08/" + path, json=body, headers=org).status_code == 422


def test_clue_snapshot_survives_edit_and_retry(client, scenario):
    org, team, tokens = scenario
    first = client.post("/api/v1/team/clues/reveal", json={"seq": 1, "n": 1}, headers=team).json()
    assert client.put("/api/v1/organizer/teams/TH-08/puzzles/1/clues/1", json={"text": "New text for future teams"}, headers=org).status_code == 200
    retry = client.post("/api/v1/team/clues/reveal", json={"seq": 1, "n": 1}, headers=team).json()
    assert retry["text"] == first["text"] and retry["penalty"] == first["penalty"]
    client.post("/api/v1/team/checkpoints/verify", json={"token": tokens[1]}, headers=team)
    assert client.get("/api/v1/team/score", headers=team).json()["score"] == 20 - first["penalty"]


def test_exact_expiry_boundary_does_not_accept_scan(client, scenario):
    _, team, tokens = scenario
    with SessionLocal() as db:
        event = db.query(Event).order_by(Event.id).first()
        event.deadline_at = utcnow() - timedelta(milliseconds=1)
        db.commit()
    assert client.post("/api/v1/team/checkpoints/verify", json={"token": tokens[1]}, headers=team).status_code == 422
    assert client.get("/api/v1/team/score", headers=team).json()["score"] == 0
    with SessionLocal() as db:
        assert db.query(CheckpointCompletion).filter_by(team_id="TH-08").count() == 0


def test_manual_override_is_reported_as_solved_even_out_of_sequence(client, scenario):
    org, _, _ = scenario
    body = {"team_id": "TH-08", "seq": 3, "reason": "out of order ruling", "override": True, "confirm": True}
    assert client.post("/api/v1/organizer/teams/TH-08/verify", json=body, headers=org).status_code == 200
    data = client.get("/api/v1/organizer/teams/TH-08", headers=org).json()
    puzzles = {p["seq"]: p for p in data["puzzles"]}
    assert data["current_seq"] == 1
    assert puzzles[3]["solved"] is True and puzzles[1]["solved"] is False


def test_write_failure_cannot_partially_commit_checkpoint(client, scenario, monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import OperationalError
    from app.main import app
    from app.services import engine
    _, team, tokens = scenario
    original = engine._store_idempotency

    def fail_before_commit(*args, **kwargs):
        raise OperationalError("simulated commit failure", {}, Exception("disk full"))

    monkeypatch.setattr(engine, "_store_idempotency", fail_before_commit)
    with TestClient(app, raise_server_exceptions=False) as failed:
        response = failed.post("/api/v1/team/checkpoints/verify", json={"token": tokens[1]}, headers={**team, "Idempotency-Key": "fault-before-commit"})
    assert response.status_code == 500
    with SessionLocal() as db:
        assert db.query(CheckpointCompletion).filter_by(team_id="TH-08").count() == 0
        assert db.query(ScoreLedger).filter_by(team_id="TH-08").count() == 0
    monkeypatch.setattr(engine, "_store_idempotency", original)
    response = client.post("/api/v1/team/checkpoints/verify", json={"token": tokens[1]}, headers={**team, "Idempotency-Key": "fault-before-commit"})
    assert response.status_code == 200 and response.json()["score"] == 20


@pytest.mark.parametrize("status", ["running", "paused"])
def test_duration_edit_preserves_time_added_by_pause(client, scenario, status):
    org, team, _ = scenario
    with SessionLocal() as db:
        event = db.query(Event).order_by(Event.id).first()
        event.duration_seconds = 7200
        event.status = status
        event.started_at = utcnow() - timedelta(seconds=200)
        event.deadline_at = utcnow() + timedelta(seconds=7100)
        event.paused_remaining_seconds = 7100 if status == "paused" else None
        db.commit()
    before = client.get("/api/v1/event/state", headers=team).json()["remaining_seconds"]
    r = client.put("/api/v1/organizer/config", json={"duration_seconds": 7800}, headers=org)
    assert r.status_code == 200
    after = client.get("/api/v1/event/state", headers=team).json()["remaining_seconds"]
    assert abs(after - (before + 600)) <= 1


@pytest.mark.parametrize("seed", range(6))
def test_generated_journeys_preserve_score_progress_and_uniqueness(client, scenario, seed):
    """Independent model: mixed valid/bad/duplicate/out-of-order and clue actions."""
    _, team, tokens = scenario
    rng = random.Random(seed)
    solved, revealed, score = set(), {}, 0
    for _ in range(100):
        seq = next((n for n in range(1, 6) if n not in solved), 6)
        action = rng.choice(["scan", "clue", "bad", "future", "repeat"])
        if action == "clue":
            # Clues must be requested in order; repeats of already seen clues are valid.
            n = rng.randint(1, min(3, len(revealed.get(seq, {})) + 1))
            r = client.post("/api/v1/team/clues/reveal", json={"seq": min(seq, 5), "n": n}, headers=team)
            if seq <= 5:
                assert r.status_code == 200
                revealed.setdefault(seq, {})[n] = r.json()["penalty"]
            else:
                assert r.status_code == 422
        else:
            target = seq if action == "scan" else rng.choice(sorted(solved)) if action == "repeat" and solved else min(seq + 1, 5)
            token = "INVALID-MODEL-TOKEN" if action == "bad" else tokens.get(target, tokens[5])
            r = client.post("/api/v1/team/checkpoints/verify", json={"token": token}, headers=team)
            if token == tokens.get(seq) and seq <= 5:
                assert r.status_code == 200
                score += max(0, 20 - sum(revealed.get(seq, {}).values()))
                solved.add(seq)
            else:
                assert r.status_code == 422
        actual = client.get("/api/v1/team/state", headers=team).json()
        assert actual["score"] == score
        assert actual["current_seq"] == next((n for n in range(1, 6) if n not in solved), 6)
        assert actual["finished"] == (len(solved) == 5)
        with SessionLocal() as db:
            assert db.query(CheckpointCompletion).filter_by(team_id="TH-08").count() == len(solved)
            assert db.query(ScoreLedger).filter_by(team_id="TH-08", kind="earn").count() == len(solved)
