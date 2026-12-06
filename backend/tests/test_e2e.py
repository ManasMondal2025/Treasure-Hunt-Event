"""End-to-end acceptance: the exact flows both integrated frontends now use."""
from fastapi.testclient import TestClient

from app.main import app
from conftest import known_token, login_org, login_team, reset_team, set_pin

PIN = "E2EPin1!"


def _start(client, org):
    r = client.post("/api/v1/organizer/event/start", json={"reason": "e2e"}, headers=org)
    assert r.status_code in (200, 409)


def test_serving_wiring(client):
    for path in ("/team", "/organizer", "/api-client.js", "/p27-team.js",
                 "/p27-organizer.js", "/api/docs", "/api/health"):
        r = client.get(path)
        assert r.status_code == 200, path
        if path in ("/team", "/organizer", "/api-client.js", "/p27-team.js",
                    "/p27-organizer.js"):
            assert r.headers["Cache-Control"] == "no-store", path
    assert "p27-team.js" in client.get("/team").text
    assert "p27-organizer.js" in client.get("/organizer").text
    assert "api-client.js" in client.get("/team").text


def test_organizer_edit_reaches_team_app(client):
    org = login_org(client)
    _start(client, org)
    reset_team("TH-01")
    set_pin("TH-01", PIN)
    r = client.put("/api/v1/organizer/teams/TH-01/puzzles/1",
                   json={"riddle_text": "E2E edited R1 question"}, headers=org)
    assert r.status_code == 200
    r = client.put("/api/v1/organizer/teams/TH-01/puzzles/1/clues/1",
                   json={"text": "E2E edited clue one"}, headers=org)
    assert r.status_code == 200
    h = login_team(client, "TH-01", PIN)
    st = client.get("/api/v1/team/state", headers=h).json()
    assert st["puzzles"][0]["riddle_text"] == "E2E edited R1 question"
    r = client.post("/api/v1/team/clues/reveal", json={"seq": 1, "n": 1}, headers=h)
    assert r.status_code == 200 and r.json()["text"] == "E2E edited clue one"


def test_two_sessions_observe_consistent_state(client):
    org = login_org(client)
    _start(client, org)
    reset_team("TH-02")
    set_pin("TH-02", PIN)
    ha = login_team(client, "TH-02", PIN)
    hb = login_team(client, "TH-02", PIN)  # second device/session, same team
    tok = known_token("TH-02", 1, "TOK-E2E-R1")
    assert client.post("/api/v1/team/checkpoints/verify",
                       json={"token": tok}, headers=ha).status_code == 200
    b = client.get("/api/v1/team/state", headers=hb).json()
    assert b["current_seq"] == 2 and b["score"] == 20
    # refresh = brand-new HTTP client reusing the Bearer session
    c2 = TestClient(app)
    me = c2.get("/api/v1/auth/team/me", headers=hb).json()
    assert me["current_seq"] == 2


def test_retry_without_duplicate_scoring(client):
    org = login_org(client)
    _start(client, org)
    reset_team("TH-03")
    set_pin("TH-03", PIN)
    h = {**login_team(client, "TH-03", PIN), "Idempotency-Key": "e2e-retry-1"}
    tok = known_token("TH-03", 1, "TOK-E2E-RT1")
    r1 = client.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
    r2 = client.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r2.json()["deduplicated"] is True
    assert client.get("/api/v1/team/score", headers=h).json()["score"] == 20


def test_pause_end_expiry_consistent_then_restore(client):
    org = login_org(client)
    _start(client, org)
    reset_team("TH-04")
    set_pin("TH-04", PIN)
    h = login_team(client, "TH-04", PIN)
    tok = known_token("TH-04", 1, "TOK-E2E-P1")
    client.post("/api/v1/organizer/event/pause", json={"reason": "e2e"}, headers=org)
    assert client.get("/api/v1/event/state", headers=h).json()["status"] == "paused"
    assert client.post("/api/v1/team/checkpoints/verify",
                       json={"token": tok}, headers=h).status_code == 422
    client.post("/api/v1/organizer/event/resume", json={"reason": "e2e"}, headers=org)
    assert client.post("/api/v1/team/checkpoints/verify",
                       json={"token": tok}, headers=h).status_code == 200
    client.post("/api/v1/organizer/event/end", json={"reason": "e2e done"}, headers=org)
    assert client.get("/api/v1/team/state", headers=h).json()["event"]["status"] == "ended"
    tok2 = known_token("TH-04", 2, "TOK-E2E-P2")
    assert client.post("/api/v1/team/checkpoints/verify",
                       json={"token": tok2}, headers=h).status_code == 422
    # leave the shared suite DB running for later files
    r = client.post("/api/v1/organizer/event/restart",
                    json={"reason": "e2e restore", "confirm": True}, headers=org)
    assert r.status_code == 200


def test_manual_action_audited_and_visible(client):
    org = login_org(client)
    _start(client, org)
    reset_team("TH-05")
    set_pin("TH-05", PIN)
    h = login_team(client, "TH-05", PIN)
    r = client.post("/api/v1/organizer/teams/TH-05/verify",
                    json={"team_id": "TH-05", "seq": 1, "reason": "e2e judge",
                          "confirm": True}, headers=org)
    assert r.status_code == 200
    st = client.get("/api/v1/team/state", headers=h).json()
    assert st["current_seq"] == 2 and st["score"] == 20
    audit = client.get("/api/v1/organizer/audit?limit=10", headers=org).json()["items"]
    assert any(a["action"] == "MANUAL_VERIFY" and "TH-05" in a["detail"] for a in audit)
