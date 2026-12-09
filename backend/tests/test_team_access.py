"""Two-device team access and commander recovery controls."""
from conftest import add_operator, login_org, set_pin


def _login(client, pin, agent):
    r = client.post("/api/v1/auth/team/login", json={"team_id": "TH-01", "pin": pin},
                    headers={"User-Agent": agent})
    client.cookies.clear()
    return r


def test_team_access_limit_revoke_and_pin_rotation(client):
    set_pin("TH-01", "OriginalPin!")
    org = login_org(client)
    first = _login(client, "OriginalPin!", "Primary-Test-Phone")
    second = _login(client, "OriginalPin!", "Emergency-Test-Phone")
    assert first.status_code == second.status_code == 200
    first_h = {"Authorization": "Bearer " + first.json()["session_token"]}
    second_h = {"Authorization": "Bearer " + second.json()["session_token"]}
    third = _login(client, "OriginalPin!", "Unwanted-Test-Phone")
    assert third.status_code == 409
    assert third.json()["detail"]["code"] == "conflict"
    view = client.get("/api/v1/organizer/teams/TH-01/sessions", headers=org)
    assert view.status_code == 200
    data = view.json()
    assert data["active_count"] == 2
    assert [s["slot"] for s in data["items"]] == ["Primary", "Emergency"]
    assert [s["user_agent"] for s in data["items"]] == ["Primary-Test-Phone", "Emergency-Test-Phone"]
    assert all("token" not in str(s) and "pin" not in str(s) for s in data["items"])

    session_id = data["items"][1]["id"]
    removed = client.post(f"/api/v1/organizer/teams/TH-01/sessions/{session_id}/revoke",
                          json={"reason": "unwanted device"}, headers=org)
    assert removed.status_code == 200
    assert client.get("/api/v1/auth/team/me", headers=second_h).status_code == 401
    assert client.get("/api/v1/auth/team/me", headers=first_h).status_code == 200
    assert _login(client, "OriginalPin!", "Replacement-Test-Phone").status_code == 200

    changed = client.post("/api/v1/organizer/teams/TH-01/pin/rotate",
                          json={"reason": "credential exposed"}, headers=org)
    assert changed.status_code == 200
    assert changed.headers["Cache-Control"] == "no-store"
    new_pin = changed.json()["new_pin"]
    assert len(new_pin) == 10 and new_pin.isalnum() and new_pin == new_pin.upper()
    assert client.get("/api/v1/auth/team/me", headers=first_h).status_code == 401
    assert _login(client, "OriginalPin!", "Old-PIN-Phone").status_code == 401
    assert _login(client, new_pin, "New-PIN-Phone").status_code == 200
    audit = client.get("/api/v1/organizer/audit?limit=20", headers=org).json()["items"]
    assert any(a["action"] == "TEAM_PIN_ROTATE" for a in audit)
    assert all(new_pin not in a["detail"] for a in audit)


def test_team_access_commander_only_and_reason_required(client):
    set_pin("TH-01", "RolePin!")
    add_operator()
    op = login_org(client, "op1", "Oppass123")
    org = login_org(client)
    assert client.get("/api/v1/organizer/teams/TH-01/sessions", headers=op).status_code == 403
    assert client.post("/api/v1/organizer/teams/TH-01/pin/rotate",
                       json={"reason": "not allowed"}, headers=op).status_code == 403
    assert client.post("/api/v1/organizer/teams/TH-01/pin/rotate",
                       json={"reason": "  "}, headers=org).status_code == 422
    assert client.get("/api/v1/organizer/teams/NOPE/sessions", headers=org).status_code == 404


def test_reentering_pin_on_same_browser_reuses_session(client):
    from fastapi.testclient import TestClient
    from app.main import app
    set_pin("TH-02", "ReentryPin!")
    org = login_org(client)
    with TestClient(app) as browser:
        first = browser.post("/api/v1/auth/team/login",
                             json={"team_id": "TH-02", "pin": "ReentryPin!"})
        second = browser.post("/api/v1/auth/team/login",
                              json={"team_id": "TH-02", "pin": "ReentryPin!"})
        assert first.status_code == second.status_code == 200
        assert first.json()["session_token"] == second.json()["session_token"]
    view = client.get("/api/v1/organizer/teams/TH-02/sessions", headers=org).json()
    assert view["active_count"] == 1
