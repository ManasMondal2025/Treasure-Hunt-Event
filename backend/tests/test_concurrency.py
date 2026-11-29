"""Concurrency + idempotency: one authoritative completion, no double charge."""
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from app.main import app
from conftest import known_token, login_org, login_team, reset_team, set_pin

PIN = "ConcPin1!"


def _client():
    return TestClient(app)


def _start(client):
    org = login_org(client)
    r = client.post("/api/v1/organizer/event/start", json={"reason": "test"}, headers=org)
    assert r.status_code in (200, 409)


def test_simultaneous_scans_single_completion():
    reset_team("TH-07")
    set_pin("TH-07", PIN)
    c0 = _client()
    h = login_team(c0, "TH-07", PIN)
    _start(c0)
    tok = known_token("TH-07", 1, "TOK-CONC-R1")

    def attempt(_):
        c = _client()
        return c.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)

    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(attempt, range(8)))
    oks = [r for r in results if r.status_code == 200]
    assert len(oks) >= 1
    assert all(r.status_code in (200, 422) for r in results)
    score = c0.get("/api/v1/team/score", headers=h).json()["score"]
    assert score == 20  # exactly one reward, never 8x20
    ledger = c0.get("/api/v1/team/score", headers=h).json()["ledger"]
    assert len([e for e in ledger if e["kind"] == "earn"]) == 1


def test_simultaneous_clue_single_charge():
    reset_team("TH-08")
    set_pin("TH-08", PIN)
    c0 = _client()
    h = login_team(c0, "TH-08", PIN)
    _start(c0)
    tok = known_token("TH-08", 1, "TOK-CONC-C1")

    def attempt(_):
        c = _client()
        return c.post("/api/v1/team/clues/reveal", json={"seq": 1, "n": 1}, headers=h)

    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(attempt, range(8)))
    assert all(r.status_code in (200, 409) for r in results), [r.text for r in results]
    # Exactly one -2 penalty: verify R1 and expect 18.
    r = c0.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
    assert r.status_code == 200
    assert r.json()["delta"] == 18


def test_idempotency_key_retry_returns_original():
    reset_team("TH-07")
    set_pin("TH-07", PIN)
    c0 = _client()
    h = {**login_team(c0, "TH-07", PIN), "Idempotency-Key": "retry-123"}
    _start(c0)
    tok = known_token("TH-07", 1, "TOK-IDEM-R1")
    # Same request twice with the same idempotency key: second returns the
    # ORIGINAL result with deduplicated=true and no extra points.
    r1 = c0.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
    r2 = c0.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r2.json()["deduplicated"] is True
    assert r2.json()["delta"] == r1.json()["delta"]
    assert c0.get("/api/v1/team/score",
                  headers={"Authorization": h["Authorization"]}).json()["score"] == 20
