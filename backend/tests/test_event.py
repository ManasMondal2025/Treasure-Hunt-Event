"""Event clock: pause/resume math, expiry, restart rules, restart persistence."""
import time

from conftest import known_token, login_org, login_team, reset_team, set_pin

PIN = "EventPin1!"


def _org(client):
    return login_org(client)


def test_pause_resume_preserves_remaining(client):
    org = _org(client)
    client.post("/api/v1/organizer/event/start", json={"reason": "t"}, headers=org)
    s1 = client.get("/api/v1/organizer/dashboard", headers=org).json()["event"]
    assert s1["status"] == "running"
    r1 = s1["remaining_seconds"]
    time.sleep(1.1)
    client.post("/api/v1/organizer/event/pause", json={"reason": "hold"}, headers=org)
    p1 = client.get("/api/v1/organizer/dashboard", headers=org).json()["event"]
    assert p1["status"] == "paused"
    time.sleep(1.5)
    p2 = client.get("/api/v1/organizer/dashboard", headers=org).json()["event"]
    assert p2["remaining_seconds"] == p1["remaining_seconds"]  # frozen
    client.post("/api/v1/organizer/event/resume", json={"reason": "go"}, headers=org)
    s2 = client.get("/api/v1/organizer/dashboard", headers=org).json()["event"]
    assert s2["status"] == "running"
    assert abs(s2["remaining_seconds"] - p1["remaining_seconds"]) <= 2


def test_expiry_rejects_and_override_path(client):
    from app.core.db import SessionLocal
    from app.models import Event
    org = _org(client)
    db = SessionLocal()
    try:
        ev = db.query(Event).order_by(Event.id).first()
        ev.status = "running"
        from datetime import datetime, timezone, timedelta
        ev.started_at = datetime.now(timezone.utc) - timedelta(hours=3)
        ev.deadline_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()
    finally:
        db.close()
    reset_team("TH-05")
    set_pin("TH-05", PIN)
    h = login_team(client, "TH-05", PIN)
    tok = known_token("TH-05", 1, "TOK-EXP-R1")
    r = client.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
    assert r.status_code == 422  # expired
    # organiser override with reason still works
    r = client.post("/api/v1/organizer/teams/TH-05/verify",
                    json={"team_id": "TH-05", "seq": 1, "reason": "judge ruling",
                          "override": True, "confirm": True}, headers=org)
    assert r.status_code == 200, r.text
    # restart clock for later tests
    r = client.post("/api/v1/organizer/event/restart",
                    json={"reason": "tests continue", "confirm": True}, headers=org)
    assert r.status_code == 200
    # restart without confirm+reason rejected
    r = client.post("/api/v1/organizer/event/restart", json={}, headers=org)
    assert r.status_code == 422


def test_restart_persistence_across_engine_recreate(client):
    """Simulates backend restart: new engine on same file keeps everything."""
    reset_team("TH-06")
    set_pin("TH-06", PIN)
    h = login_team(client, "TH-06", PIN)
    org = _org(client)
    client.post("/api/v1/organizer/event/start", json={"reason": "t"}, headers=org)
    tok = known_token("TH-06", 1, "TOK-RST-R1")
    assert client.post("/api/v1/team/checkpoints/verify",
                       json={"token": tok}, headers=h).status_code == 200
    from app.core.db import engine
    engine.dispose()  # drop all pooled connections ≈ process restart
    me = client.get("/api/v1/auth/team/me", headers=h).json()
    assert me["current_seq"] == 2
    assert client.get("/api/v1/team/score", headers=h).json()["score"] == 20
    ev = client.get("/api/v1/event/state", headers=h).json()
    assert ev["status"] == "running" and ev["remaining_seconds"] > 0


def test_manual_override_keeps_next_incomplete_riddle(client):
    team_id = "TH-05"
    reset_team(team_id)
    set_pin(team_id, PIN)
    team = login_team(client, team_id, PIN)
    org = _org(client)
    client.post("/api/v1/organizer/event/start", json={"reason": "test"}, headers=org)
    route = f"/api/v1/organizer/teams/{team_id}/verify"
    body = {"team_id": team_id, "reason": "judge ruling", "override": True, "confirm": True}
    assert client.post(route, json={**body, "seq": 5}, headers=org).status_code == 422
    assert client.post(route, json={**body, "seq": 2}, headers=org).status_code == 200
    state = client.get("/api/v1/team/state", headers=team).json()
    assert state["current_seq"] == 1
    assert [p["seq"] for p in state["puzzles"] if p["solved"]] == [2]
    assert not state["finished"]
    token = known_token(team_id, 1, "TOK-OVERRIDE-R1")
    assert client.post("/api/v1/team/checkpoints/verify",
                       json={"token": token}, headers=team).status_code == 200
    assert client.get("/api/v1/team/state", headers=team).json()["current_seq"] == 3
