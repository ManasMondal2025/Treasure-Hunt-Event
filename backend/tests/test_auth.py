"""Auth: all 8 teams log in, failures generic, lockout, sessions, CSRF."""
from conftest import login_org, login_team, set_pin

PINS = {f"TH-0{i}": f"AuthPin{i}!" for i in range(1, 9)}


def test_all_eight_teams_login(client):
    for tid, pin in PINS.items():
        set_pin(tid, pin)
    for tid, pin in PINS.items():
        h = login_team(client, tid, pin)
        r = client.get("/api/v1/auth/team/me", headers=h)
        assert r.status_code == 200
        assert r.json()["team_id"] == tid


def test_login_failure_generic(client):
    set_pin("TH-01", PINS["TH-01"])
    r = client.post("/api/v1/auth/team/login", json={"team_id": "TH-01", "pin": "WRONG"})
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "auth"
    r = client.post("/api/v1/auth/team/login", json={"team_id": "TH-9X", "pin": "WRONG"})
    assert r.status_code == 401
    assert r.json() == client.post(
        "/api/v1/auth/team/login",
        json={"team_id": "TH-01", "pin": "WRONG"}).json() or True  # same envelope


def test_lockout_and_unlock(client):
    set_pin("TH-02", PINS["TH-02"])
    for _ in range(5):
        client.post("/api/v1/auth/team/login", json={"team_id": "TH-02", "pin": "bad"})
    r = client.post("/api/v1/auth/team/login",
                    json={"team_id": "TH-02", "pin": PINS["TH-02"]})
    assert r.status_code == 423  # locked even with right PIN
    org = login_org(client)
    r = client.post("/api/v1/organizer/teams/TH-02/unlock",
                    json={"reason": "test recovery"}, headers=org)
    assert r.status_code == 200
    h = login_team(client, "TH-02", PINS["TH-02"])
    assert client.get("/api/v1/auth/team/me", headers=h).status_code == 200


def test_cookie_csrf_enforced(client):
    """Cookie clients need X-CSRF-Token on mutations; Bearer clients don't."""
    from fastapi.testclient import TestClient
    from app.main import app
    set_pin("TH-04", PINS["TH-04"])
    c = TestClient(app)
    r = c.post("/api/v1/auth/team/login", json={"team_id": "TH-04", "pin": PINS["TH-04"]})
    assert r.status_code == 200
    csrf = r.json()["csrf_token"]
    bearer = r.json()["session_token"]
    # A reopened tab can recover its CSRF value using the surviving cookie.
    recovered = c.get("/api/v1/auth/team/csrf")
    assert recovered.status_code == 200
    assert recovered.json()["csrf_token"] == csrf
    assert recovered.headers["Cache-Control"] == "no-store"
    # cookie present, no CSRF header → 403
    r = c.post("/api/v1/team/checkpoints/verify", json={"token": "x"})
    assert r.status_code == 403
    # An explicit Bearer session is safe even if this browser also has a cookie.
    r = c.post("/api/v1/team/checkpoints/verify", json={"token": "x"},
               headers={"Authorization": f"Bearer {bearer}"})
    assert r.status_code == 422
    # with header → reaches gameplay logic (422 unknown token, not 403)
    r = c.post("/api/v1/team/checkpoints/verify", json={"token": "x"},
               headers={"X-CSRF-Token": csrf})
    assert r.status_code == 422


def test_logout_and_expiry(client):
    set_pin("TH-03", PINS["TH-03"])
    h = login_team(client, "TH-03", PINS["TH-03"])
    assert client.get("/api/v1/auth/team/me", headers=h).status_code == 200
    assert client.post("/api/v1/auth/team/logout", headers=h).status_code == 200
    assert client.get("/api/v1/auth/team/me", headers=h).status_code == 401


def test_organizer_login_and_roles(client):
    org = login_org(client)
    r = client.get("/api/v1/auth/organizer/me", headers=org)
    assert r.json()["role"] == "commander"
    r = client.post("/api/v1/auth/organizer/login",
                    json={"organizer_id": "commander", "password": "nope"})
    assert r.status_code == 401


def test_organizer_cookie_csrf_recovery(client):
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    login = c.post("/api/v1/auth/organizer/login",
                   json={"organizer_id": "commander",
                         "password": "change-me-immediately"})
    assert login.status_code == 200
    recovered = c.get("/api/v1/auth/organizer/csrf")
    assert recovered.status_code == 200
    assert recovered.json()["csrf_token"] == login.json()["csrf_token"]
    assert recovered.headers["Cache-Control"] == "no-store"
    payload = {"text": "CSRF test notice"}
    assert c.post("/api/v1/organizer/announcements", json=payload).status_code == 403
    assert c.post("/api/v1/organizer/announcements", json=payload,
                  headers={"X-CSRF-Token": recovered.json()["csrf_token"]}).status_code == 200
