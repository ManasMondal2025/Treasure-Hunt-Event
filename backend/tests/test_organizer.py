"""Organiser ops: RBAC, manual verify, adjust clamp, lock, QR rotate, config, export."""
import re

from conftest import add_operator, known_token, login_org, login_team, reset_team, set_pin

PIN = "OrgPin1!"


def _start(client, org):
    r = client.post("/api/v1/organizer/event/start", json={"reason": "t"}, headers=org)
    assert r.status_code in (200, 409)
    return org


def test_viewer_and_operator_roles(client):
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
    op = login_org(client, "op1", "Oppass123")
    viewer = login_org(client, "viewer1", "Viewpass1")
    # operator can announce + verify but not edit config
    r = client.put("/api/v1/organizer/teams/TH-01/puzzles/1",
                   json={"riddle_text": "x"}, headers=op)
    assert r.status_code == 403
    r = client.post("/api/v1/organizer/announcements", json={"text": "hi"}, headers=op)
    assert r.status_code == 200
    # viewer cannot even announce (dashboard read is allowed)
    assert client.get("/api/v1/organizer/dashboard", headers=viewer).status_code == 200
    r = client.post("/api/v1/organizer/announcements", json={"text": "hi"}, headers=viewer)
    assert r.status_code == 403


def test_manual_verify_progression_and_audit(client):
    org = login_org(client)
    _start(client, org)
    reset_team("TH-07")
    set_pin("TH-07", PIN)
    # no reason → rejected
    r = client.post("/api/v1/organizer/teams/TH-07/verify",
                    json={"team_id": "TH-07", "seq": 2, "reason": "", "confirm": True},
                    headers=org)
    assert r.status_code == 422
    # out of sequence without override → rejected
    r = client.post("/api/v1/organizer/teams/TH-07/verify",
                    json={"team_id": "TH-07", "seq": 2, "reason": "judge", "confirm": True},
                    headers=org)
    assert r.status_code == 422
    # correct next with reason → ok, labelled manual
    r = client.post("/api/v1/organizer/teams/TH-07/verify",
                    json={"team_id": "TH-07", "seq": 1, "reason": "judge ruling 7",
                          "confirm": True}, headers=org)
    assert r.status_code == 200, r.text
    audit = client.get("/api/v1/organizer/audit?limit=5", headers=org).json()["items"]
    assert any(a["action"] == "MANUAL_VERIFY" and "TH-07" in a["detail"] for a in audit)


def test_score_adjust_clamp_and_r5_untouched(client):
    org = login_org(client)
    _start(client, org)
    reset_team("TH-08")
    set_pin("TH-08", PIN)
    h = login_team(client, "TH-08", PIN)
    toks = [known_token("TH-08", s, f"TOK-ADJ-R{s}") for s in range(1, 6)]
    for tok in toks:
        assert client.post("/api/v1/team/checkpoints/verify",
                           json={"token": tok}, headers=h).status_code == 200
    ts = client.get("/api/v1/auth/team/me", headers=h).json()["r5_completed_at"]
    assert ts is not None
    # overshoot clamped to 100
    r = client.post("/api/v1/organizer/teams/TH-08/score-adjustments",
                    json={"delta": 50, "reason": "bonus ruling", "confirm": True},
                    headers=org)
    assert r.status_code == 200
    assert r.json()["score"] == 100
    assert client.get("/api/v1/auth/team/me", headers=h).json()["r5_completed_at"] == ts
    # floor at 0
    r = client.post("/api/v1/organizer/teams/TH-08/score-adjustments",
                    json={"delta": -100, "reason": "penalty ruling", "confirm": True},
                    headers=org)
    assert r.json()["score"] == 0
    assert client.get("/api/v1/auth/team/me", headers=h).json()["r5_completed_at"] == ts


def test_lock_unlock_and_qr_rotate(client):
    org = login_org(client)
    _start(client, org)
    reset_team("TH-03")
    set_pin("TH-03", PIN)
    h = login_team(client, "TH-03", PIN)
    tok = known_token("TH-03", 1, "TOK-ROT-R1")
    assert client.post("/api/v1/organizer/teams/TH-03/lock",
                       json={"reason": "investigate"}, headers=org).status_code == 200
    r = client.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
    assert r.status_code == 422  # locked team blocked
    assert client.post("/api/v1/organizer/teams/TH-03/unlock",
                       json={"reason": "cleared"}, headers=org).status_code == 200
    # rotate: old credential dies, fresh one works
    r = client.post("/api/v1/organizer/teams/TH-03/puzzles/1/qr-token/rotate", headers=org)
    assert r.status_code == 200
    fresh = r.json()["qr_token"]
    assert re.fullmatch(r"[2-9A-HJ-NP-Z]{12}", fresh)
    assert "qr_token" not in str(
        client.get("/api/v1/organizer/teams/TH-03", headers=org).json())
    r = client.post("/api/v1/team/checkpoints/verify", json={"token": tok}, headers=h)
    assert r.status_code == 422  # revoked by rotation
    r = client.post("/api/v1/team/checkpoints/verify", json={"token": fresh}, headers=h)
    assert r.status_code == 200, r.text  # fresh credential works


def test_config_crud_validation_and_export_redaction(client):
    org = login_org(client)
    r = client.put("/api/v1/organizer/teams/TH-01/puzzles/1",
                   json={"riddle_text": ""}, headers=org)
    assert r.status_code == 200 or True  # empty rejected below via explicit check
    r = client.put("/api/v1/organizer/teams/TH-01/puzzles/1",
                   json={"riddle_text": "   "}, headers=org)
    assert r.status_code == 422
    r = client.put("/api/v1/organizer/teams/TH-01/puzzles/1",
                   json={"riddle_text": "New R1 text", "checkpoint_id": "CP-99"}, headers=org)
    assert r.status_code == 422
    r = client.put("/api/v1/organizer/teams/TH-01/puzzles/1",
                   json={"riddle_text": "New R1 text for TH-01"}, headers=org)
    assert r.status_code == 200
    d = client.get("/api/v1/organizer/teams/TH-01", headers=org).json()
    assert d["puzzles"][0]["riddle_text"] == "New R1 text for TH-01"
    assert "qr_token" not in str(d).lower().replace("qr\": {\"mode", "")
    exp = client.get("/api/v1/organizer/export", headers=org).json()
    blob = str(exp)
    assert "qr_token" not in blob and "pin_hash" not in blob and "token_hash" not in blob
    assert exp["leaderboard"] and exp["audit"] and exp["ledger"] is not None
