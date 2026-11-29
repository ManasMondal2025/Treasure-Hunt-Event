"""Concurrency & Load test: All 8 teams playing concurrently."""
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from app.main import app
from conftest import known_token, login_org, login_team, reset_team, set_pin

PINS = {f"TH-0{i}": f"LoadPin{i}!" for i in range(1, 9)}


def _client():
    return TestClient(app)


def test_all_eight_teams_concurrent_journey(client):
    """Simulate all 8 teams logging in, getting clue 1, and verifying R1 simultaneously."""
    org = login_org(client)
    r = client.post("/api/v1/organizer/event/start", json={"reason": "8-team load"}, headers=org)
    assert r.status_code in (200, 409)

    team_ids = [f"TH-0{i}" for i in range(1, 9)]
    for tid in team_ids:
        reset_team(tid)
        set_pin(tid, PINS[tid])

    tokens = {tid: known_token(tid, 1, f"TOK-8LOAD-{tid}-R1") for tid in team_ids}

    # Step 1: All 8 teams log in concurrently
    def team_login_task(tid):
        c = _client()
        h = login_team(c, tid, PINS[tid])
        return tid, (c, h)

    with ThreadPoolExecutor(max_workers=8) as ex:
        login_results = dict(ex.map(team_login_task, team_ids))

    assert len(login_results) == 8
    for tid in team_ids:
        assert tid in login_results

    # Step 2: All 8 teams request Clue 1 concurrently
    def clue_task(tid):
        c, h = login_results[tid]
        r = c.post("/api/v1/team/clues/reveal", json={"seq": 1, "n": 1}, headers=h)
        return tid, (r.status_code, r.json())

    with ThreadPoolExecutor(max_workers=8) as ex:
        clue_results = dict(ex.map(clue_task, team_ids))

    for tid, (status, data) in clue_results.items():
        assert status == 200, f"Team {tid} failed clue: {data}"
        assert data["ok"] is True
        assert data["penalty"] == 2

    # Step 3: All 8 teams verify Checkpoint 1 concurrently
    def verify_task(tid):
        c, h = login_results[tid]
        tok = tokens[tid]
        r = c.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
        return tid, (r.status_code, r.json())

    with ThreadPoolExecutor(max_workers=8) as ex:
        verify_results = dict(ex.map(verify_task, team_ids))

    for tid, (status, data) in verify_results.items():
        assert status == 200, f"Team {tid} failed verify: {data}"
        assert data["seq"] == 1
        assert data["delta"] == 18  # 20 base - 2 clue penalty

    # Step 4: Verify scores and leaderboard
    def check_score_task(tid):
        c, h = login_results[tid]
        r = c.get("/api/v1/team/score", headers=h)
        return tid, (r.status_code, r.json()["score"])

    with ThreadPoolExecutor(max_workers=8) as ex:
        score_results = dict(ex.map(check_score_task, team_ids))

    for tid, (status, score) in score_results.items():
        assert status == 200
        assert score == 18, f"Team {tid} unexpected score: {score}"

    # Step 5: Leaderboard must reflect all 8 teams with 1 solved and 18 score
    lb_res = client.get("/api/v1/leaderboard", headers=login_results["TH-01"][1])
    assert lb_res.status_code == 200
    items = lb_res.json()["items"]
    assert len(items) == 8
    for row in items:
        assert row["score"] == 18
        assert row["solved"] == 1
