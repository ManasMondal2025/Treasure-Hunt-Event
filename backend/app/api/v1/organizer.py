"""Organiser dashboard, config CRUD, QR ops, overrides, event control, export."""
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...core.security import as_aware, decrypt_qr_token, encrypt_qr_token, gen_pin, gen_qr_token, hash_pin, hash_qr_token, utcnow
from ...models import (
    Announcement, AuditLog, Checkpoint, CheckpointCompletion, OutboxEvent, PuzzleClue,
    QrToken, RiddleTemplate, ScoreLedger, Team, TeamLocation, TeamProgress, TeamPuzzle, TeamSession,
)
from ...schemas import (
    AnnounceIn, CheckpointCreate, CheckpointPut, CluePut, EventConfigPut, EventCtlIn,
    ManualVerifyIn, RiddleTemplatePut, ScoreAdjustIn, TeamLockIn, TeamPuzzlePut,
)
from ...services import engine
from ...services.clock import get_event, refresh_expiry, remaining_seconds, transition
from ..deps import get_db, require_role

router = APIRouter()
commander = require_role("commander")
staff = require_role("commander", "operator")
reader = require_role("commander", "operator", "viewer")


def _idem(request: Request) -> Optional[str]:
    return request.headers.get("Idempotency-Key")


def _gps_payload(location):
    if location is None:
        return None
    return {"lat": location.lat, "lng": location.lng, "accuracy_m": location.accuracy_m,
            "reported_at": as_aware(location.reported_at).isoformat()}


@router.get("/organizer/dashboard")
def dashboard(db: Session = Depends(get_db), org=Depends(reader)):
    ev = refresh_expiry(db, get_event(db))
    db.commit()
    latest_ids = db.query(func.max(TeamLocation.reported_at).label("reported_at"),
                          TeamLocation.team_id).group_by(TeamLocation.team_id).subquery()
    locations = {
        loc.team_id: _gps_payload(loc)
        for loc in db.query(TeamLocation).join(
            latest_ids, (TeamLocation.team_id == latest_ids.c.team_id)
            & (TeamLocation.reported_at == latest_ids.c.reported_at)
        ).order_by(TeamLocation.id)
    }
    teams = []
    for t in db.query(Team).order_by(Team.id).all():
        prog = db.get(TeamProgress, t.id)
        last = db.query(CheckpointCompletion).filter(
            CheckpointCompletion.team_id == t.id).order_by(
            CheckpointCompletion.created_at.desc()).first()
        teams.append({
            "team_id": t.id, "name": t.name, "status": t.status,
            "score": engine.team_score(db, t.id),
            "current_seq": prog.current_seq if prog else 1,
            "finished": bool(prog and prog.finished),
            "r5_completed_at": prog.r5_completed_at.isoformat()
            if prog and prog.r5_completed_at else None,
            "last_verified": {"checkpoint_id": last.checkpoint_id,
                              "at": as_aware(last.created_at).isoformat()} if last else None,
            "gps": locations.get(t.id),
        })
    return {"event": {"status": ev.status,
                      "remaining_seconds": remaining_seconds(ev),
                      "duration_seconds": ev.duration_seconds},
            "teams": teams, "leaderboard": engine.leaderboard(db)}


@router.get("/organizer/teams")
def teams(db: Session = Depends(get_db), org=Depends(reader)):
    return {"items": [
        {"team_id": t.id, "name": t.name, "status": t.status,
         "score": engine.team_score(db, t.id)}
        for t in db.query(Team).order_by(Team.id).all()]}


@router.get("/organizer/teams/{team_id}")
def team_detail(team_id: str, db: Session = Depends(get_db), org=Depends(reader)):
    t = db.get(Team, team_id.upper())
    if t is None:
        raise HTTPException(status_code=404, detail={"code": "not_found",
                                                     "message": "no such team"})
    prog = engine._progress(db, t.id)
    puzzles = []
    from ...models import CheckpointCompletion as _CC, ClueReveal as _CR
    verified_ids = [c.checkpoint_id for c in db.query(_CC).filter(
        _CC.team_id == t.id).all()]
    for seq in range(1, 6):
        tp = db.query(TeamPuzzle).filter(
            TeamPuzzle.team_id == t.id, TeamPuzzle.seq == seq).first()
        if tp is None:
            continue
        clues = db.query(PuzzleClue).filter(
            PuzzleClue.team_puzzle_id == tp.id).order_by(PuzzleClue.n).all()
        revealed = sorted(r.n for r in db.query(_CR).filter(
            _CR.team_puzzle_id == tp.id, _CR.team_id == t.id).all())
        cp = db.get(Checkpoint, tp.checkpoint_id)
        toks = db.query(QrToken).filter(QrToken.team_puzzle_id == tp.id).all()
        puzzles.append({
            "seq": seq, "riddle_text": tp.riddle_text,
            "organizer_notes": tp.organizer_notes, "enabled": tp.enabled,
            "version": tp.version, "solved": tp.checkpoint_id in verified_ids,
            "clues_revealed": revealed,
            "clues": [{"n": c.n, "text": c.text, "penalty": c.penalty} for c in clues],
            "checkpoint": {"id": cp.id, "code": cp.code, "name": cp.name,
                           "x_pct": cp.x_pct, "y_pct": cp.y_pct,
                           "enabled": cp.enabled} if cp else None,
            "qr": {"mode": "team-specific" if toks else "shared-physical",
                   "status": toks[0].status if toks else None,
                   "version": toks[0].version if toks else None},
        })
    loc = db.query(TeamLocation).filter(
        TeamLocation.team_id == t.id).order_by(
        TeamLocation.reported_at.desc(), TeamLocation.id.desc()).first()
    return {"team_id": t.id, "name": t.name, "status": t.status,
            "score": engine.team_score(db, t.id),
            "current_seq": prog.current_seq, "finished": prog.finished,
            "r5_completed_at": prog.r5_completed_at.isoformat()
            if prog.r5_completed_at else None,
            "verified_checkpoint_ids": verified_ids,
            "puzzles": puzzles,
            "gps": _gps_payload(loc)}


@router.get("/organizer/teams/{team_id}/sessions")
def team_sessions(team_id: str, db: Session = Depends(get_db), org=Depends(commander)):
    t = db.get(Team, team_id.upper())
    if t is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "no such team"})
    rows = db.query(TeamSession).filter(
        TeamSession.team_id == t.id, TeamSession.revoked.is_(False),
        TeamSession.expires_at > utcnow()).order_by(TeamSession.created_at, TeamSession.id).all()
    return {"team_id": t.id, "active_count": len(rows), "limit": 2,
            "items": [{"id": s.id, "slot": "Primary" if n == 0 else "Emergency" if n == 1 else "Extra",
                       "created_at": as_aware(s.created_at).isoformat(),
                       "expires_at": as_aware(s.expires_at).isoformat(),
                       "login_ip": s.login_ip, "user_agent": s.user_agent}
                      for n, s in enumerate(rows)]}


@router.post("/organizer/teams/{team_id}/sessions/{session_id}/revoke")
def revoke_team_session(team_id: str, session_id: int, body: TeamLockIn,
                        db: Session = Depends(get_db), org=Depends(commander)):
    t = db.query(Team).filter(Team.id == team_id.upper()).with_for_update().one_or_none()
    if t is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "no such team"})
    s = db.query(TeamSession).filter(TeamSession.id == session_id,
                                     TeamSession.team_id == t.id).one_or_none()
    if s is None or s.revoked or as_aware(s.expires_at) <= utcnow():
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "no active session"})
    s.revoked = True
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="TEAM_SESSION_REVOKE",
                    detail=f"{t.id} session {s.id}: {body.reason}", created_at=utcnow()))
    db.add(OutboxEvent(kind="team.session.revoked", payload={"team_id": t.id, "session_id": s.id},
                       created_at=utcnow()))
    db.commit()
    return {"ok": True, "team_id": t.id, "session_id": s.id}


@router.post("/organizer/teams/{team_id}/pin/rotate")
def rotate_team_pin(team_id: str, body: TeamLockIn,
                    response: Response, db: Session = Depends(get_db), org=Depends(commander)):
    t = db.query(Team).filter(Team.id == team_id.upper()).with_for_update().one_or_none()
    if t is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "no such team"})
    pin = gen_pin(10)
    t.pin_hash = hash_pin(pin)
    t.failed_attempts = 0
    t.locked_until = None
    db.query(TeamSession).filter(TeamSession.team_id == t.id,
                                 TeamSession.revoked.is_(False)).update({"revoked": True})
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="TEAM_PIN_ROTATE",
                    detail=f"{t.id}: {body.reason}; all sessions revoked", created_at=utcnow()))
    db.add(OutboxEvent(kind="team.pin.rotated", payload={"team_id": t.id},
                       created_at=utcnow()))
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"ok": True, "team_id": t.id, "new_pin": pin, "sessions_revoked": True}


@router.get("/organizer/audit")
def audit(limit: int = 100, offset: int = 0, db: Session = Depends(get_db),
          org=Depends(reader)):
    from ...models import AuditLog
    rows = db.query(AuditLog).order_by(AuditLog.id.desc()).offset(offset).limit(
        min(limit, 500)).all()
    return {"items": [{"id": a.id, "actor": f"{a.actor_type}:{a.actor_id}",
                       "action": a.action, "detail": a.detail,
                       "at": a.created_at.isoformat()} for a in rows]}


@router.get("/organizer/leaderboard")
def leaderboard(db: Session = Depends(get_db), org=Depends(reader)):
    return {"items": engine.leaderboard(db)}


# ---------- config CRUD (commander; operator read via dashboard) ----------

@router.put("/organizer/teams/{team_id}/puzzles/{seq}")
def put_puzzle(team_id: str, seq: int, body: TeamPuzzlePut,
               db: Session = Depends(get_db), org=Depends(commander)):
    if db.get(Team, team_id.upper()) is not None:
        engine._progress(db, team_id.upper(), lock=True)
    tp = db.query(TeamPuzzle).filter(
        TeamPuzzle.team_id == team_id.upper(), TeamPuzzle.seq == seq).first()
    if tp is None:
        raise HTTPException(status_code=404, detail={"code": "not_found",
                                                     "message": "no such puzzle"})
    if body.checkpoint_id and not db.get(Checkpoint, body.checkpoint_id):
        raise HTTPException(status_code=422, detail={"code": "validation",
                                                     "message": "unknown checkpoint"})
    if body.checkpoint_id and body.checkpoint_id != tp.checkpoint_id:
        if db.query(CheckpointCompletion).filter_by(team_puzzle_id=tp.id).first():
            raise HTTPException(status_code=409, detail={"code": "conflict",
                                                         "message": "verified checkpoint assignment is immutable"})
        if db.query(TeamPuzzle).filter(TeamPuzzle.team_id == tp.team_id,
                                      TeamPuzzle.id != tp.id,
                                      TeamPuzzle.checkpoint_id == body.checkpoint_id).first():
            raise HTTPException(status_code=409, detail={"code": "conflict",
                                                         "message": "checkpoint already assigned to this team"})
    changes = []
    if body.riddle_text is not None and body.riddle_text != tp.riddle_text:
        if not body.riddle_text.strip():
            raise HTTPException(status_code=422, detail={"code": "validation",
                                                         "message": "empty question"})
        tp.riddle_text = body.riddle_text
        changes.append("riddle_text")
    if body.organizer_notes is not None:
        tp.organizer_notes = body.organizer_notes
        changes.append("notes")
    if body.enabled is not None:
        tp.enabled = body.enabled
        changes.append(f"enabled={body.enabled}")
    if body.checkpoint_id:
        tp.checkpoint_id = body.checkpoint_id
        changes.append("checkpoint=" + body.checkpoint_id)
    tp.version += 1
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="PUZZLE_EDIT",
                    detail=f"{team_id.upper()}-R{seq}: {', '.join(changes) or 'no-op'}. "
                           "History preserved.", created_at=utcnow()))
    db.add(OutboxEvent(kind="puzzle.updated",
                       payload={"team_id": team_id.upper(), "seq": seq},
                       created_at=utcnow()))
    db.commit()
    return {"ok": True, "version": tp.version}


@router.put("/organizer/teams/{team_id}/puzzles/{seq}/clues/{n}")
def put_clue(team_id: str, seq: int, n: int, body: CluePut,
             db: Session = Depends(get_db), org=Depends(commander)):
    tp = db.query(TeamPuzzle).filter(
        TeamPuzzle.team_id == team_id.upper(), TeamPuzzle.seq == seq).first()
    if tp is None:
        raise HTTPException(status_code=404, detail={"code": "not_found",
                                                     "message": "no such puzzle"})
    clue = db.query(PuzzleClue).filter(
        PuzzleClue.team_puzzle_id == tp.id, PuzzleClue.n == n).first()
    if clue is None:
        raise HTTPException(status_code=404, detail={"code": "not_found",
                                                     "message": "no such clue"})
    if not body.text.strip():
        raise HTTPException(status_code=422, detail={"code": "validation",
                                                     "message": "empty clue"})
    clue.text = body.text  # future reveals only; past snapshots immutable
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="CLUE_EDIT",
                    detail=f"{team_id.upper()}-R{seq} clue {n} text updated. "
                           "Past reveals keep their snapshots.", created_at=utcnow()))
    db.add(OutboxEvent(kind="clue.updated",
                       payload={"team_id": team_id.upper(), "seq": seq, "n": n},
                       created_at=utcnow()))
    db.commit()
    return {"ok": True}


@router.put("/organizer/checkpoints/{checkpoint_id}")
def put_checkpoint(checkpoint_id: str, body: CheckpointPut,
                   db: Session = Depends(get_db), org=Depends(commander)):
    cp = db.get(Checkpoint, checkpoint_id)
    if cp is None:
        raise HTTPException(status_code=404, detail={"code": "not_found",
                                                     "message": "no such checkpoint"})
    if body.name is not None:
        if not body.name.strip():
            raise HTTPException(status_code=422, detail={"code": "validation",
                                                         "message": "empty name"})
        cp.name = body.name
    if body.x_pct is not None:
        cp.x_pct = body.x_pct
    if body.y_pct is not None:
        cp.y_pct = body.y_pct
    if body.enabled is not None:
        cp.enabled = body.enabled
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="CHECKPOINT_EDIT",
                    detail=f"{checkpoint_id} updated. History keeps checkpoint id.",
                    created_at=utcnow()))
    db.add(OutboxEvent(kind="checkpoint.updated",
                       payload={"checkpoint_id": checkpoint_id}, created_at=utcnow()))
    db.commit()
    return {"ok": True}


@router.get("/organizer/checkpoints")
def list_checkpoints(db: Session = Depends(get_db), org=Depends(reader)):
    return {"items": [{"id": c.id, "code": c.code, "name": c.name,
                       "x_pct": c.x_pct, "y_pct": c.y_pct, "enabled": c.enabled,
                       "scope": c.scope} for c in
                      db.query(Checkpoint).order_by(Checkpoint.id).all()]}


@router.post("/organizer/teams/{team_id}/puzzles/{seq}/qr-token/rotate")
def rotate_token(team_id: str, seq: int, db: Session = Depends(get_db),
                 org=Depends(commander)):
    """Revoke current credential(s) for this team puzzle, issue a fresh one.
    Returns plaintext ONCE for printing; history untouched."""
    tp = db.query(TeamPuzzle).filter(
        TeamPuzzle.team_id == team_id.upper(), TeamPuzzle.seq == seq).first()
    if tp is None:
        raise HTTPException(status_code=404, detail={"code": "not_found",
                                                     "message": "no such puzzle"})
    for t in db.query(QrToken).filter(QrToken.team_puzzle_id == tp.id,
                                       QrToken.status == "active").all():
        t.status = "revoked"
    plain = gen_qr_token()
    row = QrToken(checkpoint_id=tp.checkpoint_id, team_puzzle_id=tp.id,
                  token_hash=hash_qr_token(plain),
                  token_cipher=encrypt_qr_token(plain),
                  status="active", version=1)
    db.add(row)
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="QR_ROTATE",
                    detail=f"{team_id.upper()}-R{seq}: credential rotated "
                           "(value never logged). History preserved.",
                    created_at=utcnow()))
    db.add(OutboxEvent(kind="qr.rotated",
                       payload={"team_id": team_id.upper(), "seq": seq},
                       created_at=utcnow()))
    db.commit()
    return {"ok": True, "qr_token": plain,
            "warning": "store/print now; it cannot be retrieved again"}


@router.post("/organizer/teams/{team_id}/puzzles/{seq}/qr-token/revoke")
def revoke_token(team_id: str, seq: int, db: Session = Depends(get_db),
                 org=Depends(commander)):
    tp = db.query(TeamPuzzle).filter(
        TeamPuzzle.team_id == team_id.upper(), TeamPuzzle.seq == seq).first()
    if tp is None:
        raise HTTPException(status_code=404, detail={"code": "not_found",
                                                     "message": "no such puzzle"})
    n = 0
    for t in db.query(QrToken).filter(QrToken.team_puzzle_id == tp.id,
                                       QrToken.status == "active").all():
        t.status = "revoked"
        n += 1
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="QR_REVOKE",
                    detail=f"{team_id.upper()}-R{seq}: {n} credential(s) revoked.",
                    created_at=utcnow()))
    db.commit()
    return {"ok": True, "revoked": n}


# ---------- operations ----------

@router.post("/organizer/teams/{team_id}/verify")
def manual_verify(team_id: str, body: ManualVerifyIn, request: Request,
                  db: Session = Depends(get_db), org=Depends(commander)):
    if body.team_id.strip().upper() != team_id.upper():
        raise HTTPException(status_code=422, detail={"code": "validation", "message": "team does not match route"})
    if not body.confirm or not body.reason.strip():
        raise HTTPException(status_code=422, detail={"code": "validation",
                                                     "message": "reason+confirm required"})
    team = db.get(Team, team_id.upper())
    if team is None:
        raise HTTPException(status_code=404, detail={"code": "not_found",
                                                     "message": "no such team"})
    tp = db.query(TeamPuzzle).filter(
        TeamPuzzle.team_id == team.id, TeamPuzzle.seq == body.seq).first()
    if tp is None:
        raise HTTPException(status_code=404, detail={"code": "not_found",
                                                     "message": "no such puzzle"})
    # Manual path resolves the puzzle's CURRENT credential server-side; the
    # organiser never submits a raw token here.
    toks = db.query(QrToken).filter(QrToken.team_puzzle_id == tp.id,
                                    QrToken.status == "active").all()
    if not toks:
        raise HTTPException(status_code=422, detail={"code": "validation",
                                                     "message": "puzzle has no active credential"})
    # Direct service call with override semantics handled inside verify path:
    # emulate by verifying progression first, then recording via engine with a
    # synthetic token lookup. Simplest correct route: use engine on the token
    # id only — but tokens are secret. Instead enforce progression here and
    # call the shared commit helper.
    from ...services.engine import _penalties, _progress, team_score
    from ...services.clock import accepting
    ev = get_event(db)
    prog = _progress(db, team.id, lock=True)
    key = _idem(request)
    previous = engine._check_idempotency(db, "organizer", org.id, "manual_verify", key)
    if previous:
        return {**previous.response, "deduplicated": True}
    cp = db.get(Checkpoint, tp.checkpoint_id)
    if cp is None:
        raise HTTPException(status_code=422, detail={"code": "validation", "message": "checkpoint unavailable"})
    if not body.override and (team.status != "active" or not tp.enabled or not cp.enabled):
        raise HTTPException(status_code=422, detail={"code": "conflict", "message": "gameplay disabled; explicit override required"})
    if prog.finished:
        raise HTTPException(status_code=422, detail={"code": "conflict",
                                                     "message": "already finished"})
    if body.seq != prog.current_seq and (not body.override or body.seq == 5):
        raise HTTPException(status_code=422, detail={
            "code": "conflict",
            "message": f"out of sequence: expected R{prog.current_seq}"})
    if not accepting(ev) and not body.override:
        raise HTTPException(status_code=422, detail={"code": "expired",
                                                     "message": "event not accepting scans"})
    from ...models import CheckpointCompletion, ClueReveal
    if db.query(CheckpointCompletion).filter(
            CheckpointCompletion.team_id == team.id,
            CheckpointCompletion.checkpoint_id == tp.checkpoint_id).first():
        raise HTTPException(status_code=409, detail={"code": "conflict",
                                                     "message": "already verified"})
    penalties = _penalties(db, tp)
    delta = max(0, 20 - penalties)
    before = team_score(db, team.id)
    delta = max(0, min(delta, 100 - before))
    now = utcnow()
    cp = db.get(Checkpoint, tp.checkpoint_id)
    db.add(CheckpointCompletion(
        team_id=team.id, checkpoint_id=cp.id, team_puzzle_id=tp.id,
        qr_token_id=toks[0].id, via="manual", override=body.override,
        actor=org.id, reason=body.reason.strip(), delta=delta,
        clue_snapshot={"penalties": penalties,
                       "reveals": [{"n": r.n, "text": r.text_snapshot,
                                    "penalty": r.penalty_snapshot} for r in
                                   db.query(ClueReveal).filter(
                                       ClueReveal.team_puzzle_id == tp.id)]},
        created_at=now))
    db.add(ScoreLedger(team_id=team.id, amount=delta, kind="earn",
                       ref_type="completion", ref_id=f"{team.id}-R{body.seq}",
                       reason="manual verification", actor=org.id, created_at=now))
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="MANUAL_VERIFY",
                    detail=f"{team.id}-R{body.seq} override={body.override} +{delta}. "
                           f"Reason: {body.reason.strip()}", created_at=now))
    try:
        engine.record_progress(db, prog, body.seq, now)
        db.add(OutboxEvent(kind="checkpoint.verified",
                           payload={"team_id": team.id, "seq": body.seq,
                                    "checkpoint_id": cp.id, "delta": delta,
                                    "via": "manual", "score": before + delta,
                                    "finished": prog.finished}, created_at=now))
        result = {"ok": True, "delta": delta, "score": before + delta, "finished": prog.finished}
        engine._store_idempotency(db, "organizer", org.id, "manual_verify", key, 200, result)
        db.commit()
    except IntegrityError:
        db.rollback()
        previous = engine._check_idempotency(db, "organizer", org.id, "manual_verify", key)
        if previous:
            return {**previous.response, "deduplicated": True}
        raise HTTPException(status_code=409, detail={"code": "conflict",
                                                     "message": "already processed"})
    return result


@router.post("/organizer/teams/{team_id}/score-adjustments")
def score_adjust(team_id: str, body: ScoreAdjustIn, request: Request,
                 db: Session = Depends(get_db), org=Depends(commander)):
    if not body.confirm:
        raise HTTPException(status_code=422, detail={"code": "validation",
                                                     "message": "confirm required"})
    if db.get(Team, team_id.upper()) is None:
        raise HTTPException(status_code=404, detail={"code": "not_found",
                                                     "message": "no such team"})
    key = request.headers.get("Idempotency-Key")
    return engine.adjust_score(db, team_id.upper(), body.delta,
                               body.reason.strip(), org.id, key)


@router.post("/organizer/teams/{team_id}/lock")
def lock_team(team_id: str, body: TeamLockIn, db: Session = Depends(get_db),
              org=Depends(commander)):
    t = db.get(Team, team_id.upper())
    if t is None:
        raise HTTPException(status_code=404, detail={"code": "not_found",
                                                     "message": "no such team"})
    t.status = "locked"
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="TEAM_LOCK",
                    detail=f"{t.id}: {body.reason}", created_at=utcnow()))
    db.add(OutboxEvent(kind="team.locked", payload={"team_id": t.id},
                       created_at=utcnow()))
    db.commit()
    return {"ok": True}


@router.post("/organizer/teams/{team_id}/unlock")
def unlock_team(team_id: str, body: TeamLockIn, db: Session = Depends(get_db),
                org=Depends(commander)):
    t = db.get(Team, team_id.upper())
    if t is None:
        raise HTTPException(status_code=404, detail={"code": "not_found",
                                                     "message": "no such team"})
    t.status = "active"
    t.failed_attempts = 0
    t.locked_until = None
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="TEAM_UNLOCK",
                    detail=f"{t.id}: {body.reason}", created_at=utcnow()))
    db.add(OutboxEvent(kind="team.unlocked", payload={"team_id": t.id},
                       created_at=utcnow()))
    db.commit()
    return {"ok": True}


@router.post("/organizer/event/start")
def event_start(body: EventCtlIn, db: Session = Depends(get_db), org=Depends(commander)):
    ev = get_event(db)
    try:
        transition(db, ev, "running", org.id, body.reason)
    except ValueError as e:
        raise HTTPException(status_code=409, detail={"code": "conflict", "message": str(e)})
    return {"ok": True, "status": ev.status, "remaining_seconds": remaining_seconds(ev)}


@router.post("/organizer/event/pause")
def event_pause(body: EventCtlIn, db: Session = Depends(get_db), org=Depends(commander)):
    ev = get_event(db)
    try:
        transition(db, ev, "paused", org.id, body.reason)
    except ValueError as e:
        raise HTTPException(status_code=409, detail={"code": "conflict", "message": str(e)})
    return {"ok": True, "status": ev.status, "remaining_seconds": remaining_seconds(ev)}


@router.post("/organizer/event/resume")
def event_resume(body: EventCtlIn, db: Session = Depends(get_db), org=Depends(commander)):
    ev = get_event(db)
    try:
        transition(db, ev, "running", org.id, body.reason)
    except ValueError as e:
        raise HTTPException(status_code=409, detail={"code": "conflict", "message": str(e)})
    return {"ok": True, "status": ev.status, "remaining_seconds": remaining_seconds(ev)}


@router.post("/organizer/event/end")
def event_end(body: EventCtlIn, db: Session = Depends(get_db), org=Depends(commander)):
    ev = get_event(db)
    if ev.status not in ("running", "paused"):
        raise HTTPException(status_code=409, detail={"code": "conflict",
                                                     "message": "event not active"})
    try:
        transition(db, ev, "ended", org.id, body.reason)
    except ValueError as e:
        raise HTTPException(status_code=409, detail={"code": "conflict", "message": str(e)})
    return {"ok": True, "status": ev.status, "remaining_seconds": remaining_seconds(ev)}


@router.post("/organizer/event/restart")
def event_restart(body: EventCtlIn, db: Session = Depends(get_db), org=Depends(commander)):
    if not body.confirm or not body.reason.strip():
        raise HTTPException(status_code=422, detail={"code": "validation",
                                                     "message": "confirm + reason required"})
    ev = get_event(db)
    from ...core.security import utcnow as _now
    from datetime import timedelta
    ev.status = "running"
    ev.started_at = _now()
    ev.deadline_at = _now() + timedelta(seconds=ev.duration_seconds)
    ev.paused_remaining_seconds = None
    ev.version += 1
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="EVENT_RESTART",
                    detail="Clock restarted; team progress preserved. " + body.reason.strip(),
                    created_at=_now()))
    db.add(OutboxEvent(kind="event.restarted", payload={"reason": body.reason.strip()},
                       created_at=_now()))
    db.commit()
    return {"ok": True, "status": ev.status, "remaining_seconds": remaining_seconds(ev)}


@router.post("/organizer/announcements")
def announce(body: AnnounceIn, db: Session = Depends(get_db), org=Depends(staff)):
    if org.role not in ("commander", "operator"):
        from fastapi import HTTPException as H
        raise H(status_code=403, detail={"code": "forbidden", "message": "insufficient role"})
    a = Announcement(author_id=org.id, priority=body.priority[:16], text=body.text,
                     created_at=utcnow())
    db.add(a)
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="BROADCAST",
                    detail=body.text[:140], created_at=utcnow()))
    db.flush()
    db.add(OutboxEvent(kind="announcement",
                       payload={"id": a.id, "priority": a.priority, "text": body.text},
                       created_at=utcnow()))
    db.commit()
    return {"ok": True, "id": a.id}


@router.get("/organizer/riddles")
def list_riddle_templates(db: Session = Depends(get_db), org=Depends(reader)):
    return {"items": [{"id": r.id, "seq": r.seq, "title": r.title, "enabled": r.enabled,
                       "question": r.question, "clues": r.clues,
                       "checkpoint_id": r.checkpoint_id}
                      for r in db.query(RiddleTemplate).order_by(RiddleTemplate.seq).all()]}


@router.put("/organizer/riddles/{riddle_id}")
def put_riddle_template(riddle_id: str, body: RiddleTemplatePut,
                        db: Session = Depends(get_db), org=Depends(commander)):
    r = db.get(RiddleTemplate, riddle_id)
    if r is None:
        raise HTTPException(status_code=404, detail={"code": "not_found",
                                                     "message": "no such template"})
    if body.title is not None:
        if not body.title.strip():
            raise HTTPException(status_code=422, detail={"code": "validation",
                                                         "message": "empty title"})
        r.title = body.title
    if body.enabled is not None:
        r.enabled = body.enabled
    if body.question is not None:
        if not body.question.strip():
            raise HTTPException(status_code=422, detail={"code": "validation",
                                                         "message": "empty question"})
        r.question = body.question
    if body.clues is not None:
        if (not isinstance(body.clues, list) or len(body.clues) != 3
                or any(not isinstance(c, dict) or not str(c.get("text", "")).strip()
                       or not isinstance(c.get("penalty"), int)
                       or not 0 <= c["penalty"] <= 20 for c in body.clues)):
            raise HTTPException(status_code=422, detail={
                "code": "validation",
                "message": "exactly 3 clues required: {text, penalty 0..20}"})
        r.clues = [{"text": c["text"], "penalty": c["penalty"]} for c in body.clues]
    if body.checkpoint_id is not None:
        if not db.get(Checkpoint, body.checkpoint_id):
            raise HTTPException(status_code=422, detail={"code": "validation",
                                                         "message": "unknown checkpoint"})
        r.checkpoint_id = body.checkpoint_id
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="TEMPLATE_EDIT",
                    detail=f"{riddle_id} template updated (seeding default only).",
                    created_at=utcnow()))
    db.commit()
    return {"ok": True}


@router.put("/organizer/config")
def put_event_config(body: EventConfigPut, db: Session = Depends(get_db),
                     org=Depends(commander)):
    """Future-only tuning: new clue penalties apply to UNREVEALED clues;
    revealed snapshots are immutable. Duration adjusts a running deadline."""
    notes = []
    if body.clue_penalties is not None:
        if (len(body.clue_penalties) != 3
                or any(not isinstance(d, int) or d < 0 or d > 20
                       for d in body.clue_penalties)):
            raise HTTPException(status_code=422, detail={"code": "validation",
                                                         "message": "3 integer penalties 0..20"})
        from ...models import ClueReveal
        revealed_ids = {r[0] for r in db.query(ClueReveal.team_puzzle_id).distinct().all()}
        updated = 0
        for c in db.query(PuzzleClue).all():
            if c.team_puzzle_id in revealed_ids and db.query(ClueReveal).filter(
                    ClueReveal.team_puzzle_id == c.team_puzzle_id,
                    ClueReveal.n == c.n).first():
                continue  # already revealed somewhere: keep history exact
            if c.penalty != body.clue_penalties[c.n - 1]:
                c.penalty = body.clue_penalties[c.n - 1]
                updated += 1
        notes.append(f"penalties -> {body.clue_penalties} on {updated} unrevealed clues")
    if body.duration_seconds is not None:
        ev = get_event(db)
        delta = body.duration_seconds - ev.duration_seconds
        ev.duration_seconds = body.duration_seconds
        if ev.status == "running" and ev.deadline_at:
            from datetime import timedelta
            ev.deadline_at = as_aware(ev.deadline_at) + timedelta(seconds=delta)
        elif ev.status == "paused":
            ev.paused_remaining_seconds = max(0, (ev.paused_remaining_seconds or 0) + delta)
        notes.append(f"duration -> {body.duration_seconds}s")
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="CONFIG_EDIT",
                    detail="; ".join(notes) or "no-op", created_at=utcnow()))
    db.add(OutboxEvent(kind="config.updated", payload={"notes": notes},
                       created_at=utcnow()))
    db.commit()
    return {"ok": True, "notes": notes}


@router.post("/organizer/checkpoints")
def create_checkpoint(body: CheckpointCreate, db: Session = Depends(get_db),
                      org=Depends(commander)):
    if db.get(Checkpoint, body.id) is not None:
        raise HTTPException(status_code=409, detail={"code": "conflict",
                                                     "message": "checkpoint id exists"})
    if db.query(Checkpoint).filter(Checkpoint.code == body.code).first():
        raise HTTPException(status_code=409, detail={"code": "conflict",
                                                     "message": "checkpoint code exists"})
    db.add(Checkpoint(id=body.id, code=body.code, name=body.name,
                      x_pct=body.x_pct, y_pct=body.y_pct, enabled=True,
                      scope=body.scope))
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="CHECKPOINT_CREATE",
                    detail=f"{body.id} ({body.name}) created.", created_at=utcnow()))
    db.add(OutboxEvent(kind="checkpoint.created", payload={"checkpoint_id": body.id},
                       created_at=utcnow()))
    db.commit()
    return {"ok": True, "id": body.id}


@router.delete("/organizer/checkpoints/{checkpoint_id}")
def delete_checkpoint(checkpoint_id: str, db: Session = Depends(get_db),
                      org=Depends(commander)):
    from ...models import CheckpointCompletion
    cp = db.get(Checkpoint, checkpoint_id)
    if cp is None:
        raise HTTPException(status_code=404, detail={"code": "not_found",
                                                     "message": "no such checkpoint"})
    if db.query(CheckpointCompletion).filter(
            CheckpointCompletion.checkpoint_id == checkpoint_id).first():
        raise HTTPException(status_code=409, detail={
            "code": "conflict",
            "message": "historical verifications reference it — disable instead"})
    if db.query(TeamPuzzle).filter(TeamPuzzle.checkpoint_id == checkpoint_id).first():
        raise HTTPException(status_code=409, detail={
            "code": "conflict",
            "message": "team puzzles link here — relink them first"})
    db.delete(cp)
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="CHECKPOINT_DELETE",
                    detail=f"{checkpoint_id} deleted.", created_at=utcnow()))
    db.commit()
    return {"ok": True}


@router.get("/organizer/announcements")
def list_announcements(limit: int = 50, db: Session = Depends(get_db),
                       org=Depends(reader)):
    from ...models import Announcement as Ann
    rows = db.query(Ann).order_by(Ann.id.desc()).limit(min(limit, 200)).all()
    return {"items": [{"id": a.id, "priority": a.priority, "text": a.text,
                       "at": a.created_at.isoformat()} for a in rows]}


@router.post("/organizer/qr/export")
def qr_export(db: Session = Depends(get_db), org=Depends(commander)):
    """Sanctioned print flow: ALL active credentials in plaintext, commander-only.

    Call sparingly (printing). Audited WITHOUT values. Rotate afterwards if
    the printout may have been exposed.
    """
    items = []
    for t in db.query(QrToken).filter(QrToken.status == "active").all():
        if not t.token_cipher:
            continue  # legacy rows pre-cipher: rotate to reprint
        tp = db.get(TeamPuzzle, t.team_puzzle_id) if t.team_puzzle_id else None
        cp = db.get(Checkpoint, t.checkpoint_id)
        items.append({
            "team_puzzle_id": f"{tp.team_id}-R{tp.seq}" if tp else None,
            "checkpoint_id": t.checkpoint_id,
            "checkpoint_name": cp.name if cp else "",
            "qr_token": decrypt_qr_token(t.token_cipher),
        })
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="QR_EXPORT",
                    detail=f"exported {len(items)} active credentials for printing "
                           "(values never logged).", created_at=utcnow()))
    db.commit()
    return {"items": items, "count": len(items),
            "warning": "destroy this output after printing"}


@router.get("/organizer/export")
def export(db: Session = Depends(get_db), org=Depends(commander)):
    """Full archive WITHOUT secrets (no PINs, tokens, QR plaintext)."""
    from ...models import (AuditLog, CheckpointCompletion, ClueReveal, Event,
                           ScoreLedger, TeamLocation)
    return {
        "teams": [{"team_id": t.id, "name": t.name, "status": t.status}
                  for t in db.query(Team).order_by(Team.id).all()],
        "leaderboard": engine.leaderboard(db),
        "completions": [{"team_id": c.team_id, "checkpoint_id": c.checkpoint_id,
                         "seq": db.get(TeamPuzzle, c.team_puzzle_id).seq,
                         "via": c.via, "delta": c.delta,
                         "at": c.created_at.isoformat()}
                        for c in db.query(CheckpointCompletion).order_by(
                            CheckpointCompletion.id).all()],
        "clue_reveals": [{"team_id": r.team_id, "n": r.n,
                          "penalty": r.penalty_snapshot,
                          "at": r.created_at.isoformat()}
                         for r in db.query(ClueReveal).order_by(ClueReveal.id).all()],
        "ledger": [{"team_id": e.team_id, "amount": e.amount, "kind": e.kind,
                    "reason": e.reason, "actor": e.actor,
                    "at": e.created_at.isoformat()}
                   for e in db.query(ScoreLedger).order_by(ScoreLedger.id).all()],
        "audit": [{"actor": f"{a.actor_type}:{a.actor_id}", "action": a.action,
                   "detail": a.detail, "at": a.created_at.isoformat()}
                  for a in db.query(AuditLog).order_by(AuditLog.id).all()],
        "event": {"status": get_event(db).status},
    }
