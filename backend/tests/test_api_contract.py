"""Contract: every route × every role; envelopes; QR secrecy outside print flow."""
from conftest import add_operator, login_org, login_team, reset_team, set_pin

PIN = "CtxPin1!"

READS = [
    ("GET", "/api/v1/organizer/dashboard", None),
    ("GET", "/api/v1/organizer/teams", None),
    ("GET", "/api/v1/organizer/teams/TH-01", None),
    ("GET", "/api/v1/organizer/audit?limit=5", None),
    ("GET", "/api/v1/organizer/leaderboard", None),
    ("GET", "/api/v1/organizer/checkpoints", None),
    ("GET", "/api/v1/organizer/riddles", None),
    ("GET", "/api/v1/organizer/announcements", None),
    ("GET", "/api/v1/leaderboard", None),
    ("GET", "/api/v1/event/state", None),
    ("GET", "/api/v1/team/state", None),
    ("GET", "/api/v1/team/riddles/current", None),
    ("GET", "/api/v1/team/score", None),
    ("GET", "/api/v1/auth/team/me", None),
    ("GET", "/api/v1/auth/organizer/me", None),
]
# team-only endpoints (organizer sessions must NOT pass team auth and vice versa)
TEAM_WRITES = [
    ("POST", "/api/v1/team/clues/reveal", {"seq": 1, "n": 1}),
    ("POST", "/api/v1/team/checkpoints/verify", {"token": "x"}),
    ("POST", "/api/v1/team/location", {"lat": 22.0, "lng": 88.0, "accuracy_m": 5,
                                       "reported_at": "2026-01-01T00:00:00+00:00"}),
]
ORG_WRITES = [
    ("PUT", "/api/v1/organizer/teams/TH-01/puzzles/1", {"riddle_text": "contract probe"}),
    ("PUT", "/api/v1/organizer/teams/TH-01/puzzles/1/clues/1", {"text": "c1"}),
    ("PUT", "/api/v1/organizer/checkpoints/CP-01", {"name": "CP probe"}),
    ("PUT", "/api/v1/organizer/riddles/R1", {"title": "T probe"}),
    ("POST", "/api/v1/organizer/checkpoints",
     {"id": "CP-CT1", "code": "CT1", "name": "Contract Probe", "x_pct": 10, "y_pct": 10}),
    ("POST", "/api/v1/organizer/teams/TH-02/puzzles/2/qr-token/rotate", None),
    ("POST", "/api/v1/organizer/teams/TH-02/puzzles/2/qr-token/revoke", None),
    ("POST", "/api/v1/organizer/teams/TH-02/verify",
     {"team_id": "TH-02", "seq": 1, "reason": "contract probe", "confirm": True}),
    ("POST", "/api/v1/organizer/teams/TH-02/score-adjustments",
     {"delta": 1, "reason": "contract probe", "confirm": True}),
    ("POST", "/api/v1/organizer/teams/TH-02/lock", {"reason": "contract probe"}),
    ("POST", "/api/v1/organizer/teams/TH-02/unlock", {"reason": "contract probe"}),
    ("POST", "/api/v1/organizer/event/pause", {"reason": "contract"}),
    ("POST", "/api/v1/organizer/announcements", {"text": "contract probe"}),
    ("POST", "/api/v1/organizer/qr/export", None),
    ("GET", "/api/v1/organizer/export", None),
]


def _call(client, method, path, body, headers):
    if body is None:
        return client.request(method, path, headers=headers)
    return client.request(method, path, json=body, headers=headers)


def _roles(client):
    from app.core.db import SessionLocal
    from app.models import Organizer
    from app.core.security import hash_pin
    db = SessionLocal()
    try:
        if db.get(Organizer, "viewer1") is None:
            db.add(Organizer(id="viewer1", pin_hash=hash_pin("Viewpass1"), role="viewer",
                             active=True))
            db.commit()
    finally:
        db.close()
    add_operator()
    reset_team("TH-01")
    set_pin("TH-01", PIN)
    return {
        "team": login_team(client, "TH-01", PIN),
        "viewer": login_org(client, "viewer1", "Viewpass1"),
        "operator": login_org(client, "op1", "Oppass123"),
        "commander": login_org(client),
    }


def test_anon_gets_401_everywhere(client):
    for method, path, body in READS + TEAM_WRITES + ORG_WRITES:
        r = _call(client, method, path, body, {})
        assert r.status_code == 401, (method, path, r.status_code)
        assert r.json()["detail"]["code"] == "auth"


def test_team_cannot_touch_organizer_routes(client):
    roles = _roles(client)
    for method, path, body in [r for r in READS + ORG_WRITES if "/organizer" in r[1]]:
        r = _call(client, method, path, body, roles["team"])
        assert r.status_code == 401, (method, path, r.status_code)


def test_viewer_reads_but_never_writes(client):
    roles = _roles(client)
    for method, path, body in READS:
        if path in ("/api/v1/auth/organizer/me", "/api/v1/auth/team/me"):
            continue  # identity endpoints need their own session kind
        if path.startswith("/api/v1/team/") or path in ("/api/v1/leaderboard",
                                                         "/api/v1/event/state"):
            continue  # team-scoped routes need team session
        r = _call(client, method, path, body, roles["viewer"])
        assert r.status_code == 200, (method, path, r.status_code, r.text[:150])
    for method, path, body in ORG_WRITES:
        if method == "GET":
            continue
        r = _call(client, method, path, body, roles["viewer"])
        assert r.status_code == 403, (method, path, r.status_code)


def test_operator_allowed_and_denied(client):
    roles = _roles(client)
    for method, path, body in [("POST", "/api/v1/organizer/announcements",
                                {"text": "op probe"})]:
        assert _call(client, method, path, body, roles["operator"]).status_code == 200
    for method, path, body in ORG_WRITES:
        if path.endswith("/announcements") or method == "GET":
            continue
        r = _call(client, method, path, body, roles["operator"])
        assert r.status_code == 403, (method, path, r.status_code)


def test_commander_full_matrix_and_envelopes(client):
    roles = _roles(client)
    org = roles["commander"]
    client.post("/api/v1/organizer/event/start", json={"reason": "t"}, headers=org)
    for method, path, body in READS:
        if path.startswith("/api/v1/team/") or path in ("/api/v1/leaderboard",
                                                         "/api/v1/event/state"):
            continue
        if path == "/api/v1/auth/team/me":
            continue
        r = _call(client, method, path, body, org)
        assert r.status_code == 200, (method, path, r.status_code, r.text[:200])
    # writes incl. create+delete round-trip of probe checkpoint
    for method, path, body in ORG_WRITES:
        if method == "GET":
            continue
        r = _call(client, method, path, body, org)
        assert r.status_code in (200, 409, 422), (method, path, r.status_code, r.text[:200])
    r = client.delete("/api/v1/organizer/checkpoints/CP-CT1", headers=org)
    assert r.status_code == 200, r.text
    r = client.delete("/api/v1/organizer/checkpoints/CP-01", headers=org)
    assert r.status_code == 409  # referenced by puzzles/history
    # error envelopes are consistent
    r = client.get("/api/v1/organizer/teams/TH-99", headers=org)
    assert r.status_code == 404 and r.json()["detail"]["code"] == "not_found"
    r = client.post("/api/v1/auth/team/login", json={"team_id": "TH-01"})
    assert r.status_code == 422 and r.json()["code"] == "validation"


def test_qr_secrets_only_in_print_flow(client):
    roles = _roles(client)
    org = roles["commander"]
    exp = client.post("/api/v1/organizer/qr/export", headers=org).json()
    assert exp["count"] >= 30  # 40 seeded; earlier matrix tests may revoke one
    assert all(set(i) == {"team_puzzle_id", "checkpoint_id", "checkpoint_name",
                          "qr_token"} for i in exp["items"])
    sample = exp["items"][0]["qr_token"]
    assert len(sample) >= 12
    probes = [
        client.get("/api/v1/team/state", headers=roles["team"]).text,
        client.get("/api/v1/team/riddles/current", headers=roles["team"]).text,
        client.get("/api/v1/team/score", headers=roles["team"]).text,
        client.get("/api/v1/leaderboard", headers=roles["team"]).text,
        client.get("/api/v1/organizer/teams/TH-01", headers=org).text,
        client.get("/api/v1/organizer/export", headers=org).text,
        client.get("/api/v1/organizer/audit?limit=200", headers=org).text,
    ]
    for blob in probes:
        assert sample not in blob
    assert "qr_token" not in client.get("/api/v1/organizer/export", headers=org).text
