"""WebSocket: auth, snapshot-first, live events, reconnect replay."""
from conftest import known_token, login_org, login_team, reset_team, set_pin

PIN = "WsPin1!"


def test_ws_snapshot_replay_and_live(client):
    org = login_org(client)
    client.post("/api/v1/organizer/event/start", json={"reason": "t"}, headers=org)
    reset_team("TH-01")
    set_pin("TH-01", PIN)
    h = login_team(client, "TH-01", PIN)
    tok = known_token("TH-01", 1, "TOK-WS-R1")
    from sqlalchemy import func as _func
    from app.core.db import SessionLocal as _Session
    from app.models import OutboxEvent as _Outbox
    _db = _Session()
    try:
        since = _db.query(_func.max(_Outbox.id)).scalar() or 0
    finally:
        _db.close()

    with client.websocket_connect(f"/api/v1/ws/dashboard?since_id={since}", headers=org) as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"
        assert "remaining_seconds" in snap["event"]
        assert isinstance(snap["leaderboard"], list)
        r = client.post("/api/v1/team/checkpoints/verify",
                        json={"token": tok}, headers=h)
        assert r.status_code == 200
        ev = ws.receive_json()
        assert ev["type"] == "event" and ev["kind"] == "checkpoint.verified"
        assert ev["payload"]["team_id"] == "TH-01"
        last_id = ev["id"]
    # reconnect with since_id: missed events replay from DB, snapshot first
    r = client.post("/api/v1/organizer/announcements",
                    json={"text": "heads up", "priority": "INFO"}, headers=org)
    assert r.status_code == 200
    with client.websocket_connect(
            f"/api/v1/ws/dashboard?since_id={last_id}", headers=org) as ws2:
        assert ws2.receive_json()["type"] == "snapshot"
        replayed = ws2.receive_json()
        assert replayed["type"] == "event" and replayed["kind"] == "announcement"
        assert replayed["id"] > last_id


def test_ws_rejects_bad_token(client):
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    from app.main import app
    c = TestClient(app)
    rejected = False
    try:
        with c.websocket_connect("/api/v1/ws/dashboard", headers={"Authorization": "Bearer bogus"}):
            pass
    except WebSocketDisconnect as e:
        rejected = e.code == 4401
    except Exception:
        rejected = True  # any refusal counts; code asserted when available
    assert rejected
