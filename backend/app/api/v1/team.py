"""Participant gameplay: state, riddles, clues, verify, score, GPS, announcements."""
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.orm import Session

from ...core.config import settings
from ...core.security import as_aware, utcnow
from ...models import (
    Announcement, AuditLog, Checkpoint, OutboxEvent, PuzzleClue, TeamLocation,
    TeamProgress, TeamPuzzle,
)
from ...schemas import ClueRevealIn, ClueRevealOut, LocationIn, VerifyIn, VerifyOut
from ...services import engine
from ...services.clock import get_event, refresh_expiry, remaining_seconds
from ..deps import check_rate, current_team, get_db

router = APIRouter()


def _idem(request: Request) -> Optional[str]:
    return request.headers.get("Idempotency-Key")


@router.get("/team/state")
def team_state(request: Request, db: Session = Depends(get_db),
               team=Depends(current_team)):
    ev = refresh_expiry(db, get_event(db))
    db.commit()
    prog = engine._progress(db, team.id)
    puzzles = []
    from ...models import CheckpointCompletion as _CC
    earned_by_puzzle = {c.team_puzzle_id: c.delta for c in db.query(_CC).filter(
        _CC.team_id == team.id).all()}
    for seq in range(1, 6):
        tp = db.query(TeamPuzzle).filter(
            TeamPuzzle.team_id == team.id, TeamPuzzle.seq == seq).first()
        if tp is None:
            continue
        cp = db.get(Checkpoint, tp.checkpoint_id)
        from ...models import ClueReveal
        revealed = {r.n: r for r in db.query(ClueReveal).filter(
            ClueReveal.team_puzzle_id == tp.id, ClueReveal.team_id == team.id).all()}
        clues = db.query(PuzzleClue).filter(
            PuzzleClue.team_puzzle_id == tp.id).order_by(PuzzleClue.n).all()
        solved = tp.id in earned_by_puzzle
        visible = solved or seq == prog.current_seq
        puzzles.append({
            "seq": seq, "riddle_text": tp.riddle_text if visible else None,
            "enabled": tp.enabled, "solved": solved,
            "earned": earned_by_puzzle.get(tp.id, 0),
            "clues": [{"n": c.n,
                       "text": revealed[n].text_snapshot if n in revealed else c.text if solved else None,
                       "revealed": n in revealed,
                       "penalty": revealed[n].penalty_snapshot if n in revealed else c.penalty}
                      for c in clues for n in [c.n]],
            # The riddle and purchased clues are the intended location hints.
            "checkpoint": {"name": cp.name} if cp and solved else None,
        })
    last = db.query(engine.CheckpointCompletion).filter(
        engine.CheckpointCompletion.team_id == team.id).order_by(
        engine.CheckpointCompletion.created_at.desc()).first()
    loc = db.query(TeamLocation).filter(
        TeamLocation.team_id == team.id).order_by(
        TeamLocation.reported_at.desc()).first()
    return {
        "team_id": team.id, "name": team.name,
        "current_seq": prog.current_seq, "finished": prog.finished,
        "score": engine.team_score(db, team.id),
        "r5_completed_at": prog.r5_completed_at.isoformat() if prog.r5_completed_at else None,
        "puzzles": puzzles,
        "last_verified": {"checkpoint_id": last.checkpoint_id,
                          "at": last.created_at.isoformat()} if last else None,
        "gps": {"lat": loc.lat, "lng": loc.lng, "reported_at": loc.reported_at.isoformat()}
        if loc else None,
        "event": {"status": ev.status, "remaining_seconds": remaining_seconds(ev),
                  "duration_seconds": ev.duration_seconds},
    }


@router.get("/team/riddles/current")
def current_riddle(db: Session = Depends(get_db), team=Depends(current_team)):
    prog = engine._progress(db, team.id)
    if prog.finished:
        return {"finished": True}
    tp = db.query(TeamPuzzle).filter(
        TeamPuzzle.team_id == team.id, TeamPuzzle.seq == prog.current_seq).first()
    clues = db.query(PuzzleClue).filter(
        PuzzleClue.team_puzzle_id == tp.id).order_by(PuzzleClue.n).all()
    from ...models import ClueReveal
    revealed = {r.n for r in db.query(ClueReveal).filter(
        ClueReveal.team_puzzle_id == tp.id, ClueReveal.team_id == team.id).all()}
    return {"finished": False, "seq": tp.seq, "riddle_text": tp.riddle_text,
            "clues": [{"n": c.n, "revealed": c.n in revealed,
                       "text": c.text if c.n in revealed else None,
                       "penalty": c.penalty} for c in clues]}


@router.post("/team/clues/reveal", response_model=ClueRevealOut)
def clue_reveal(body: ClueRevealIn, request: Request, db: Session = Depends(get_db),
                team=Depends(current_team)):
    check_rate(f"clue:{team.id}", settings.RATE_CLUE)
    out = engine.reveal_clue(db, team, body.seq, body.n, _idem(request))
    if not out.get("ok"):
        from fastapi import HTTPException
        raise HTTPException(status_code=409 if "already" in out.get("message", "") else 422,
                            detail={"code": "conflict" if "already" in out.get("message", "")
                                    else "validation", "message": out["message"]})
    return out


@router.post("/team/checkpoints/verify", response_model=VerifyOut)
def checkpoint_verify(body: VerifyIn, request: Request, db: Session = Depends(get_db),
                      team=Depends(current_team)):
    check_rate(f"verify:{team.id}", settings.RATE_VERIFY)
    out = engine.verify_checkpoint(db, team, body.token, via="qr",
                                   actor=team.id, idem_key=_idem(request))
    if not out.get("ok"):
        from fastapi import HTTPException
        raise HTTPException(status_code=422, detail={"code": "conflict",
                                                     "message": out["message"]})
    return out


@router.get("/team/score")
def score(db: Session = Depends(get_db), team=Depends(current_team)):
    from ...models import ScoreLedger
    entries = db.query(ScoreLedger).filter(
        ScoreLedger.team_id == team.id).order_by(ScoreLedger.id).all()
    return {"score": engine.team_score(db, team.id),
            "ledger": [{"amount": e.amount, "kind": e.kind, "reason": e.reason,
                        "at": e.created_at.isoformat()} for e in entries]}


@router.post("/team/location")
def report_location(body: LocationIn, db: Session = Depends(get_db),
                    team=Depends(current_team)):
    now = utcnow()
    reported_at = as_aware(body.reported_at)
    if reported_at > now + timedelta(seconds=10):
        from fastapi import HTTPException
        raise HTTPException(status_code=422, detail={"code": "validation",
                                                     "message": "future timestamp"})
    latest = db.query(TeamLocation).filter(
        TeamLocation.team_id == team.id).order_by(
        TeamLocation.reported_at.desc()).first()
    reported_at = min(reported_at, now)
    if latest and reported_at <= as_aware(latest.reported_at):
        return {"ok": True, "stored": False, "message": "stale report ignored"}
    db.add(TeamLocation(team_id=team.id, lat=body.lat, lng=body.lng,
                        accuracy_m=body.accuracy_m, reported_at=reported_at,
                        source="gps"))
    db.add(OutboxEvent(kind="gps.updated",
                       payload={"team_id": team.id, "lat": body.lat, "lng": body.lng,
                                "accuracy_m": body.accuracy_m, "reported_at": reported_at.isoformat()},
                       created_at=now))
    db.commit()
    return {"ok": True, "stored": True}


@router.get("/team/announcements")
def announcements(since_id: int = 0, db: Session = Depends(get_db),
                  team=Depends(current_team)):
    rows = db.query(Announcement).filter(Announcement.id > since_id).order_by(
        Announcement.id).limit(50).all()
    return {"items": [{"id": a.id, "priority": a.priority, "text": a.text,
                       "at": a.created_at.isoformat()} for a in rows]}


@router.get("/leaderboard")
def leaderboard(db: Session = Depends(get_db), team=Depends(current_team)):
    return {"items": engine.leaderboard(db)}


@router.get("/event/state")
def event_state(db: Session = Depends(get_db), team=Depends(current_team)):
    ev = refresh_expiry(db, get_event(db))
    db.commit()
    return {"status": ev.status, "remaining_seconds": remaining_seconds(ev),
            "duration_seconds": ev.duration_seconds}
