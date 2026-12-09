"""Core gameplay: full journeys, clues, sequencing, rejections, isolation."""
import time

from conftest import known_token, login_org, login_team, reset_team, set_pin

PIN = "GamePin1!"


def _fresh_team(client, tid):
    reset_team(tid)
    set_pin(tid, PIN)
    return login_team(client, tid, PIN)


def _start_event(client):
    org = login_org(client)
    r = client.post("/api/v1/organizer/event/start", json={"reason": "test"}, headers=org)
    assert r.status_code in (200, 409)
    return org


def _tokens(tid):
    return [known_token(tid, s, f"TOK-{tid}-R{s}") for s in range(1, 6)]


def test_checkpoint_names_hidden_until_each_verification(client):
    h = _fresh_team(client, "TH-08")
    org = _start_event(client)
    checkpoints = client.get("/api/v1/organizer/checkpoints", headers=org).json()["items"]
    assert checkpoints and all(c["name"] for c in checkpoints)
    names = {c["name"] for c in checkpoints}
    for seq, token in enumerate(_tokens("TH-08"), start=1):
        puzzles = client.get("/api/v1/team/state", headers=h).json()["puzzles"]
        for p in puzzles:
            if p["seq"] < seq:
                assert p["checkpoint"]["name"] in names
            else:
                assert p["checkpoint"] is None  # current and future locations stay hidden
        assert puzzles[seq - 1]["riddle_text"]
        r = client.post("/api/v1/team/checkpoints/verify", json={"token": token}, headers=h)
        assert r.status_code == 200, r.text
        # A new login restores verified names, without exposing the next answer.
        assert client.post("/api/v1/auth/team/logout", headers=h).status_code == 200
        h = login_team(client, "TH-08", PIN)
        after = client.get("/api/v1/team/state", headers=h).json()
        assert after["puzzles"][seq - 1]["checkpoint"]["name"] in names
        assert all(p["checkpoint"] is None for p in after["puzzles"][seq:])
    assert after["finished"] and after["score"] == 100
    assert client.get("/api/v1/organizer/checkpoints", headers=org).json()["items"] == checkpoints


def test_full_journey_no_clues_reaches_100(client):
    h = _fresh_team(client, "TH-01")
    _start_event(client)
    toks = _tokens("TH-01")
    for i, tok in enumerate(toks, start=1):
        r = client.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
        assert r.status_code == 200, r.text
        assert r.json()["seq"] == i
    r = client.get("/api/v1/team/score", headers=h)
    assert r.json()["score"] == 100
    me = client.get("/api/v1/auth/team/me", headers=h).json()
    assert me["finished"] is True
    assert me["r5_completed_at"] is not None


def test_all_clues_reduced_score(client):
    h = _fresh_team(client, "TH-02")
    _start_event(client)
    toks = _tokens("TH-02")
    for i, tok in enumerate(toks, start=1):
        for n in (1, 2, 3):
            r = client.post("/api/v1/team/clues/reveal", json={"seq": i, "n": n}, headers=h)
            assert r.status_code == 200, r.text
        r = client.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
        assert r.json()["delta"] == 10  # 20 - (2+3+5)
    assert client.get("/api/v1/team/score", headers=h).json()["score"] == 50


def test_clues_must_be_revealed_in_order(client):
    h = _fresh_team(client, "TH-06")
    _start_event(client)
    endpoint = "/api/v1/team/clues/reveal"
    for n, expected in ((3, 1), (2, 1)):
        r = client.post(endpoint, json={"seq": 1, "n": n}, headers=h)
        assert r.status_code == 422
        assert f"clue {expected} first" in r.json()["detail"]["message"]
    assert client.post(endpoint, json={"seq": 1, "n": 1}, headers=h).status_code == 200
    r = client.post(endpoint, json={"seq": 1, "n": 3}, headers=h)
    assert r.status_code == 422
    assert "clue 2 first" in r.json()["detail"]["message"]
    assert client.post(endpoint, json={"seq": 1, "n": 2}, headers=h).status_code == 200
    assert client.post(endpoint, json={"seq": 1, "n": 3}, headers=h).status_code == 200
    state = client.get("/api/v1/team/state", headers=h).json()
    assert [c["n"] for c in state["puzzles"][0]["clues"] if c["revealed"]] == [1, 2, 3]


def test_duplicate_out_of_order_invalid(client):
    h = _fresh_team(client, "TH-03")
    _start_event(client)
    toks = _tokens("TH-03")
    assert client.post("/api/v1/team/checkpoints/verify",
                       json={"token": toks[0]}, headers=h).status_code == 200
    # duplicate
    r = client.post("/api/v1/team/checkpoints/verify",
                    json={"token": toks[0]}, headers=h)
    assert r.status_code == 422
    assert client.get("/api/v1/team/score", headers=h).json()["score"] == 20
    # out of order (R3 while R2 pending)
    r = client.post("/api/v1/team/checkpoints/verify",
                    json={"token": toks[2]}, headers=h)
    assert r.status_code == 422
    # invalid
    r = client.post("/api/v1/team/checkpoints/verify",
                    json={"token": "P27-NONSENSE"}, headers=h)
    assert r.status_code == 422
    # other checkpoint's token (R2 token is for R2... check R4 token rejected now)
    r = client.post("/api/v1/team/checkpoints/verify",
                    json={"token": toks[3]}, headers=h)
    assert r.status_code == 422


def test_cross_team_token_rejected_and_isolation(client):
    ha = _fresh_team(client, "TH-04")
    hb = _fresh_team(client, "TH-05")
    _start_event(client)
    ta = _tokens("TH-04")
    tb = _tokens("TH-05")
    # B's token means nothing to A
    r = client.post("/api/v1/team/checkpoints/verify",
                    json={"token": tb[0]}, headers=ha)
    assert r.status_code == 422
    assert client.get("/api/v1/team/score", headers=ha).json()["score"] == 0
    # A's own progress untouched by B verifying
    assert client.post("/api/v1/team/checkpoints/verify",
                       json={"token": tb[0]}, headers=hb).status_code == 200
    assert client.get("/api/v1/team/score", headers=ha).json()["score"] == 0
    # A cannot read B's state; B's ledger has 1 entry, A's has 0
    assert len(client.get("/api/v1/team/score", headers=hb).json()["ledger"]) == 1
    assert client.get("/api/v1/team/score", headers=ha).json()["ledger"] == []


def test_unauthenticated_cannot_verify(client):
    r = client.post("/api/v1/team/checkpoints/verify", json={"token": "x"})
    assert r.status_code == 401


def test_completed_cannot_repeat(client):
    h = _fresh_team(client, "TH-06")
    _start_event(client)
    toks = _tokens("TH-06")
    for tok in toks:
        client.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
    r = client.post("/api/v1/team/checkpoints/verify",
                    json={"token": toks[4]}, headers=h)
    assert r.status_code == 422
    time.sleep(0.01)
