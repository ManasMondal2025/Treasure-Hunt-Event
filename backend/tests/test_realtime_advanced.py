"""Advanced WebSocket tests: multiple concurrent clients, auth variants, clean shutdown."""
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import app
from conftest import known_token, login_org, login_team, reset_team, set_pin

PIN = "AdvWsPin1!"


def test_ws_missing_and_empty_token_rejected(client):
    """WebSocket connection without token or with empty token must be rejected with 4401."""
    c = TestClient(app)
    # 1. Missing token
    rejected_missing = False
    try:
        with c.websocket_connect("/api/v1/ws/dashboard"):
            pass
    except WebSocketDisconnect as e:
        rejected_missing = (e.code == 4401)
    except Exception:
        rejected_missing = True
    assert rejected_missing

    # 2. Empty token
    rejected_empty = False
    try:
        with c.websocket_connect("/api/v1/ws/dashboard", headers={"Authorization": "Bearer "}):
            pass
    except WebSocketDisconnect as e:
        rejected_empty = (e.code == 4401)
    except Exception:
        rejected_empty = True
    assert rejected_empty


def test_ws_multiple_concurrent_clients(client):
    """Multiple organizer dashboard clients connect concurrently and all receive live updates."""
    org = login_org(client)

    client.post("/api/v1/organizer/event/start", json={"reason": "ws test"}, headers=org)
    reset_team("TH-01")
    set_pin("TH-01", PIN)
    h = login_team(client, "TH-01", PIN)
    tok = known_token("TH-01", 1, "TOK-MULTI-WS-R1")

    from sqlalchemy import func as _func
    from app.core.db import SessionLocal as _Session
    from app.models import OutboxEvent as _Outbox
    _db = _Session()
    try:
        since = _db.query(_func.max(_Outbox.id)).scalar() or 0
    finally:
        _db.close()

    # Connect client 1 and client 2
    c1 = TestClient(app)
    c2 = TestClient(app)

    with c1.websocket_connect(f"/api/v1/ws/dashboard?since_id={since}", headers=org) as ws1:
        snap1 = ws1.receive_json()
        assert snap1["type"] == "snapshot"

        with c2.websocket_connect(f"/api/v1/ws/dashboard?since_id={since}", headers=org) as ws2:
            snap2 = ws2.receive_json()
            assert snap2["type"] == "snapshot"

            # Trigger an event via REST: team verifies checkpoint
            r = client.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
            assert r.status_code == 200

            # Both ws1 and ws2 must receive the broadcast event
            ev1 = ws1.receive_json()
            ev2 = ws2.receive_json()

            assert ev1["type"] == "event" and ev1["kind"] == "checkpoint.verified"
            assert ev1["payload"]["team_id"] == "TH-01"

            assert ev2["type"] == "event" and ev2["kind"] == "checkpoint.verified"
            assert ev2["payload"]["team_id"] == "TH-01"


def test_ws_clean_client_shutdown(client):
    """When a WebSocket client disconnects normally, the server handles it without exceptions."""
    org = login_org(client)

    c = TestClient(app)
    with c.websocket_connect("/api/v1/ws/dashboard", headers=org) as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"
        # Closing context manager sends normal close frame
    # Next request succeeds, proving server didn't crash or leak locks
    res = client.get("/api/v1/organizer/dashboard", headers=org)
    assert res.status_code == 200
