"""Leaderboard determinism + GPS separation."""
import time

from conftest import known_token, login_org, login_team, reset_team, set_pin

PIN = "LbPin1!"


def _start(client, org):
    r = client.post("/api/v1/organizer/event/start", json={"reason": "t"}, headers=org)
    assert r.status_code in (200, 409)


def test_tiebreak_uses_real_r5_time(client):
    org = login_org(client)
    _start(client, org)
    # TH-04 finishes first, TH-05 second, equal 100s → TH-04 ranks first.
    for tid in ("TH-04", "TH-05"):
        reset_team(tid)
        set_pin(tid, PIN)
    h4 = login_team(client, "TH-04", PIN)
    toks4 = [known_token("TH-04", s, f"TOK-LB4-R{s}") for s in range(1, 6)]
    for tok in toks4:
        assert client.post("/api/v1/team/checkpoints/verify",
                           json={"token": tok}, headers=h4).status_code == 200
    time.sleep(0.05)
    h5 = login_team(client, "TH-05", PIN)
    toks5 = [known_token("TH-05", s, f"TOK-LB5-R{s}") for s in range(1, 6)]
    for tok in toks5:
        assert client.post("/api/v1/team/checkpoints/verify",
                           json={"token": tok}, headers=h5).status_code == 200
    items = client.get("/api/v1/leaderboard", headers=h4).json()["items"]
    top = [i for i in items if i["team_id"] in ("TH-04", "TH-05")]
    assert top[0]["team_id"] == "TH-04" and top[1]["team_id"] == "TH-05"
    assert top[0]["r5_completed_at"] < top[1]["r5_completed_at"]
    # sister invariant: incomplete teams (solved<5) carry no timestamp at all;
    # completed teams — even with clue-reduced scores — always have a real one.
    for i in items:
        if i["solved"] < 5:
            assert i["r5_completed_at"] is None, i
        else:
            assert i["r5_completed_at"] is not None, i


def test_gps_never_verifies_and_stays_separate(client):
    org = login_org(client)
    _start(client, org)
    reset_team("TH-06")
    set_pin("TH-06", PIN)
    h = login_team(client, "TH-06", PIN)
    tok = known_token("TH-06", 1, "TOK-GPS-R1")
    assert client.post("/api/v1/team/checkpoints/verify",
                       json={"token": tok}, headers=h).status_code == 200
    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    r = client.post("/api/v1/team/location",
                    json={"lat": 22.63, "lng": 88.35, "accuracy_m": 12,
                          "reported_at": now.isoformat()}, headers=h)
    assert r.status_code == 200 and r.json()["stored"] is True
    # malformed + future rejected
    assert client.post("/api/v1/team/location",
                       json={"lat": 999, "lng": 0, "accuracy_m": 1,
                             "reported_at": now.isoformat()}, headers=h).status_code == 422
    assert client.post("/api/v1/team/location",
                       json={"lat": 22.0, "lng": 88.0, "accuracy_m": 1,
                             "reported_at": "2999-01-01T00:00:00+00:00"},
                       headers=h).status_code == 422
    # GPS moved nothing: still R2 pending, score still 20
    me = client.get("/api/v1/auth/team/me", headers=h).json()
    assert me["current_seq"] == 2
    assert client.get("/api/v1/team/score", headers=h).json()["score"] == 20
    dash = client.get("/api/v1/organizer/teams/TH-06", headers=org).json()
    assert dash["gps"]["lat"] == 22.63
    assert dash["puzzles"][0]["checkpoint"] is not None  # last verified intact
