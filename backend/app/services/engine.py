"""Authoritative gameplay engine: verify + clue + ledger + leaderboard.

All mutations run in one DB transaction with uniqueness constraints so
concurrent duplicate requests collapse to a single committed result.
Transient lock contention (SQLite busy, Postgres deadlock) is retried with
backoff; constraint violations are authoritative deduplication signals.
"""
import random
import time
from typing import Optional

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from ..core.security import utcnow
from ..models import (
    AuditLog,
    Checkpoint,
    CheckpointCompletion,
    ClueReveal,
    OutboxEvent,
    PuzzleClue,
    QrToken,
    ScoreLedger,
    Team,
    TeamProgress,
    TeamPuzzle,
)
from .clock import accepting, get_event, refresh_expiry
from ..core.db import SessionLocal

BASE_POINTS = 20
TOTAL_CAP = 100


class EngineError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def team_score(db: Session, team_id: str) -> int:
    total = db.query(func.coalesce(func.sum(ScoreLedger.amount), 0)).filter(
        ScoreLedger.team_id == team_id
    ).scalar()
    return max(0, min(TOTAL_CAP, int(total or 0)))


def _progress(db: Session, team_id: str, *, lock: bool = False) -> TeamProgress:
    prog = db.get(TeamProgress, team_id, with_for_update=lock, populate_existing=lock)
    if prog is None:
        prog = TeamProgress(team_id=team_id, current_seq=1, finished=False,
                            r5_completed_at=None, version=1, updated_at=utcnow())
        db.add(prog)
        db.flush()
    return prog


def record_progress(db: Session, prog: TeamProgress, seq: int, now):
    """Advance to the first incomplete puzzle, including after a manual override."""
    db.flush()
    solved = {value for (value,) in db.query(TeamPuzzle.seq).join(
        CheckpointCompletion, CheckpointCompletion.team_puzzle_id == TeamPuzzle.id
    ).filter(CheckpointCompletion.team_id == prog.team_id).all()}
    prog.current_seq = next((n for n in range(1, 6) if n not in solved), 6)
    prog.finished = prog.current_seq == 6
    if seq == 5 and prog.r5_completed_at is None:
        prog.r5_completed_at = now
    prog.version += 1
    prog.updated_at = now


def _puzzle(db: Session, team_id: str, seq: int) -> TeamPuzzle:
    p = db.query(TeamPuzzle).filter(
        TeamPuzzle.team_id == team_id, TeamPuzzle.seq == seq).first()
    if p is None:
        raise EngineError("validation", f"no puzzle R{seq} for {team_id}")
    return p


def _penalties(db: Session, tp: TeamPuzzle) -> int:
    reveals = db.query(ClueReveal).filter(ClueReveal.team_puzzle_id == tp.id).all()
    return sum(r.penalty_snapshot for r in reveals)


def leaderboard(db: Session) -> list[dict]:
    rows = []
    for (tid, name) in db.query(Team.id, Team.name).order_by(Team.id).all():
        prog = db.get(TeamProgress, tid)
        solved = db.query(CheckpointCompletion).filter(
            CheckpointCompletion.team_id == tid).count()
        last = db.query(CheckpointCompletion).filter(
            CheckpointCompletion.team_id == tid).order_by(
            CheckpointCompletion.created_at.desc()).first()
        rows.append({
            "team_id": tid, "name": name, "score": team_score(db, tid),
            "solved": solved,
            "last_verified_at": last.created_at.isoformat() if last else None,
            "last_checkpoint": last.checkpoint_id if last else None,
            "r5_completed_at": prog.r5_completed_at.isoformat()
            if prog and prog.r5_completed_at else None,
            "finished": bool(prog and prog.finished),
        })

    def key(r):
        # score DESC; real R5 time ASC; unfinished (None) sort after finished
        # at equal score; team_id final deterministic tiebreak.
        finish_time = r["r5_completed_at"] if r["finished"] else None
        return (-r["score"], finish_time is None, finish_time or "", r["team_id"])

    return sorted(rows, key=key)


def _check_idempotency(db: Session, ptype: str, pid: str, op: str, key: Optional[str]):
    from ..models import IdempotencyRecord
    if not key:
        return None
    return db.query(IdempotencyRecord).filter(
        IdempotencyRecord.principal_type == ptype,
        IdempotencyRecord.principal_id == pid,
        IdempotencyRecord.op == op,
        IdempotencyRecord.key == key).first()


def _store_idempotency(db: Session, ptype: str, pid: str, op: str, key: Optional[str],
                       status: int, response: dict):
    from ..models import IdempotencyRecord
    if not key:
        return
    db.add(IdempotencyRecord(principal_type=ptype, principal_id=pid, op=op,
                             key=key, status_code=status, response=response,
                             created_at=utcnow()))


def _is_transient_lock(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg or "deadlock" in msg or "timeout" in msg


def _retry_tx(db: Session, fn, attempts: int = 8):
    """Re-run fn() until it returns; transient lock errors back off + retry.

    IntegrityError is NOT retried here — callers treat it as the
    authoritative duplicate signal.
    """
    last = None
    for i in range(attempts):
        try:
            return fn()
        except OperationalError as e:
            db.rollback()
            last = e
            if not _is_transient_lock(e) or i == attempts - 1:
                raise
            time.sleep(0.02 * (2 ** i) + random.random() * 0.02)
    raise last  # pragma: no cover


def verify_checkpoint(db: Session, team: Team, raw_token: str, *,
                      via: str = "qr", actor: str = "", reason: Optional[str] = None,
                      override: bool = False, idem_key: Optional[str] = None) -> dict:
    return _retry_tx(db, lambda: _verify_once(
        db, team, raw_token, via=via, actor=actor, reason=reason,
        override=override, idem_key=idem_key))


def _verify_once(db: Session, team: Team, raw_token: str, *,
                 via: str = "qr", actor: str = "", reason: Optional[str] = None,
                 override: bool = False, idem_key: Optional[str] = None) -> dict:
    """One transaction: authenticate→deadline→eligibility→token→dedupe→commit.

    Returns dict with ok/deduplicated/... Never raises for gameplay rejections
    (those return ok=False); raises EngineError only for programming errors.
    """
    token = (raw_token or "").strip()
    if not token:
        return {"ok": False, "message": "empty token"}
    ev = refresh_expiry(db, get_event(db))
    prog = _progress(db, team.id, lock=True)
    existing = _check_idempotency(db, "team", team.id, "verify", idem_key)
    if existing:
        resp = dict(existing.response)
        resp["deduplicated"] = True
        return resp

    if team.status != "active":
        return {"ok": False, "message": f"team {team.status}"}
    if prog.finished:
        return {"ok": False, "message": "already finished"}
    if not accepting(ev) and not override:
        return {"ok": False, "message": "event not accepting scans"}
    if via == "manual" and not reason:
        return {"ok": False, "message": "manual verification requires a reason"}

    # Match token within THIS team's puzzles only (hash compare, constant-time).
    from ..core.security import qr_matches
    match_tp = None
    match_token_id = None
    for seq in range(1, 6):
        tp = db.query(TeamPuzzle).filter(
            TeamPuzzle.team_id == team.id, TeamPuzzle.seq == seq).first()
        if tp is None or (tp.enabled is False and not override):
            continue
        toks = db.query(QrToken).filter(
            QrToken.team_puzzle_id == tp.id, QrToken.status == "active").all()
        for t in toks:
            if qr_matches(token, t.token_hash):
                match_tp, match_seq, match_token_id = tp, seq, t.id
                break
        if match_tp is not None:
            break
    # Shared-physical fallback: token bound to a checkpoint (team_puzzle NULL).
    shared_cp = None
    if match_tp is None:
        for t in db.query(QrToken).filter(
                QrToken.team_puzzle_id.is_(None), QrToken.status == "active").all():
            if qr_matches(token, t.token_hash):
                shared_cp = db.get(Checkpoint, t.checkpoint_id)
                match_token_id = t.id
                break
        if shared_cp is None:
            return {"ok": False, "message": "unknown token"}

    if match_tp is not None:
        seq, tp = match_seq, match_tp
        cp = db.get(Checkpoint, tp.checkpoint_id)
    else:
        # Shared poster: must be this team's NEXT eligible assignment.
        tp = db.query(TeamPuzzle).filter(
            TeamPuzzle.team_id == team.id, TeamPuzzle.seq == prog.current_seq,
            TeamPuzzle.checkpoint_id == shared_cp.id).first()
        if tp is None and not override:
            return {"ok": False, "message": "token not valid for next puzzle"}
        if tp is None:  # override path resolves seq from current pointer
            tp = _puzzle(db, team.id, min(prog.current_seq, 5))
        seq, cp = tp.seq, db.get(Checkpoint, tp.checkpoint_id)

    if seq != prog.current_seq and not override:
        return {"ok": False, "message": f"out of sequence: expected R{prog.current_seq}"}
    if cp is None or (cp.enabled is False and not override):
        return {"ok": False, "message": "checkpoint disabled"}

    # Resolve a valid foreign key for qr_token_id before insert
    used_id = match_token_id
    if not used_id:
        tok_row = db.query(QrToken).filter(QrToken.status == "active").all()
        used_id = next((t.id for t in tok_row if qr_matches(token, t.token_hash)), None)
    if not used_id:
        t_fallback = db.query(QrToken).filter(QrToken.team_puzzle_id == tp.id).first()
        if not t_fallback:
            t_fallback = db.query(QrToken).first()
        used_id = t_fallback.id if t_fallback else 1

    penalties = _penalties(db, tp)
    delta = max(0, BASE_POINTS - penalties)
    now = utcnow()
    try:
        with db.begin_nested():
            comp = CheckpointCompletion(
                team_id=team.id, checkpoint_id=cp.id, team_puzzle_id=tp.id,
                qr_token_id=used_id, via=via, override=override, actor=actor,
                reason=reason, delta=0,  # set after cap computation below
                clue_snapshot={"penalties": penalties,
                               "reveals": [{"n": r.n, "text": r.text_snapshot,
                                            "penalty": r.penalty_snapshot}
                                           for r in db.query(ClueReveal).filter(
                                               ClueReveal.team_puzzle_id == tp.id)]},
                created_at=now)
            db.add(comp)
            db.flush()
            # Cap AFTER insert-attempt ordering would double-count on retry, so
            # compute from committed ledger only.
            current = team_score(db, team.id)
            capped = max(0, min(delta, TOTAL_CAP - current))
            comp.delta = capped
            db.add(ScoreLedger(team_id=team.id, amount=capped, kind="earn",
                               ref_type="completion", ref_id=str(comp.id),
                               reason=f"R{seq} verified ({via})",
                               actor=actor or team.id, created_at=now))
            record_progress(db, prog, seq, now)
            db.add(AuditLog(actor_type="team" if via == "qr" else "organizer",
                            actor_id=actor or team.id,
                            action="VERIFY_" + via.upper(),
                            detail=f"{team.id} R{seq} @{cp.id} +{capped}"
                                   + (" [OVERRIDE] " + (reason or "") if override else ""),
                            created_at=now))
            db.add(OutboxEvent(kind="checkpoint.verified",
                               payload={"team_id": team.id, "seq": seq,
                                        "checkpoint_id": cp.id, "delta": capped,
                                        "score": min(TOTAL_CAP, current + capped),
                                        "finished": prog.finished},
                               created_at=now))
        resp = {"ok": True, "deduplicated": False, "team_puzzle_id": f"{team.id}-R{seq}",
                "seq": seq, "delta": capped, "score": team_score(db, team.id),
                "finished": prog.finished, "message": "verified"}
        _store_idempotency(db, "team", team.id, "verify", idem_key, 200, resp)
        db.commit()
        return resp
    except IntegrityError:
        db.rollback()
        # Lost a race OR true duplicate: return the committed result, no points.
        # Use a fresh session with retry so PostgreSQL READ COMMITTED sees the other
        # connection's committed row when racing under concurrency.
        fresh = SessionLocal()
        try:
            existing = _check_idempotency(fresh, "team", team.id, "verify", idem_key)
            if existing:
                return {**existing.response, "deduplicated": True}
            comp = None
            for _ in range(10):
                comp = fresh.query(CheckpointCompletion).filter(
                    CheckpointCompletion.team_id == team.id,
                    CheckpointCompletion.checkpoint_id == cp.id).first()
                if comp is not None:
                    break
                time.sleep(0.02)
            if comp is None:
                return {"ok": False, "message": "conflict, retry with idempotency key"}
            resp = {"ok": True, "deduplicated": True, "team_puzzle_id": f"{team.id}-R{seq}",
                    "seq": seq, "delta": 0, "score": team_score(fresh, team.id),
                    "finished": bool(_progress(fresh, team.id).finished),
                    "message": "already processed"}
            _store_idempotency(db, "team", team.id, "verify", idem_key, 200, resp)
            db.commit()
            return resp
        finally:
            fresh.close()

def reveal_clue(db: Session, team: Team, seq: int, n: int,
                idem_key: Optional[str] = None) -> dict:
    return _retry_tx(db, lambda: _reveal_once(db, team, seq, n, idem_key))


def _reveal_once(db: Session, team: Team, seq: int, n: int,
                 idem_key: Optional[str] = None) -> dict:
    ev = refresh_expiry(db, get_event(db))
    prog = _progress(db, team.id, lock=True)
    existing = _check_idempotency(db, "team", team.id, "clue", idem_key)
    if existing:
        resp = dict(existing.response)
        resp["deduplicated"] = True
        return resp
    if team.status != "active":
        return {"ok": False, "message": f"team {team.status}"}
    if not accepting(ev):
        return {"ok": False, "message": "event not accepting clue requests"}
    if seq != prog.current_seq or prog.finished:
        return {"ok": False, "message": "riddle not currently unlocked"}
    tp = _puzzle(db, team.id, seq)
    cp = db.get(Checkpoint, tp.checkpoint_id)
    if not tp.enabled or cp is None or not cp.enabled:
        return {"ok": False, "message": "puzzle or checkpoint disabled"}
    clue = db.query(PuzzleClue).filter(
        PuzzleClue.team_puzzle_id == tp.id, PuzzleClue.n == n).first()
    if clue is None:
        return {"ok": False, "message": "no such clue"}
    revealed = {row.n for row in db.query(ClueReveal.n).filter(
        ClueReveal.team_id == team.id,
        ClueReveal.team_puzzle_id == tp.id).all()}
    if n not in revealed:
        missing_prior = next((prior for prior in range(1, n)
                              if prior not in revealed), None)
        if missing_prior is not None:
            return {"ok": False,
                    "message": f"reveal clue {missing_prior} first"}
    now = utcnow()
    try:
        with db.begin_nested():
            db.add(ClueReveal(team_id=team.id, team_puzzle_id=tp.id, n=n,
                              text_snapshot=clue.text, penalty_snapshot=clue.penalty,
                              created_at=now))
            db.add(AuditLog(actor_type="team", actor_id=team.id, action="CLUE_REVEAL",
                            detail=f"{team.id} R{seq} clue {n} (-{clue.penalty})",
                            created_at=now))
            db.add(OutboxEvent(kind="clue.revealed",
                               payload={"team_id": team.id, "seq": seq, "n": n,
                                        "penalty": clue.penalty}, created_at=now))
        db.commit()
    except IntegrityError:
        db.rollback()
        fresh = SessionLocal()
        try:
            got = None
            for _ in range(10):
                got = fresh.query(ClueReveal).filter(
                    ClueReveal.team_id == team.id, ClueReveal.team_puzzle_id == tp.id,
                    ClueReveal.n == n).first()
                if got is not None:
                    break
                time.sleep(0.02)
            if got is None:
                return {"ok": False, "message": "conflict, retry"}
            resp = {"ok": True, "deduplicated": True, "text": got.text_snapshot,
                    "penalty": got.penalty_snapshot, "score": team_score(fresh, team.id)}
            _store_idempotency(db, "team", team.id, "clue", idem_key, 200, resp)
            db.commit()
            return resp
        finally:
            fresh.close()
    resp = {"ok": True, "deduplicated": False, "text": clue.text,
            "penalty": clue.penalty, "score": team_score(db, team.id)}
    _store_idempotency(db, "team", team.id, "clue", idem_key, 200, resp)
    db.commit()
    return resp


def adjust_score(db: Session, team_id: str, delta: int, reason: str, actor: str,
                 idem_key: Optional[str] = None) -> dict:
    _progress(db, team_id, lock=True)
    existing = _check_idempotency(db, "organizer", actor, "adjust", idem_key)
    if existing:
        resp = dict(existing.response)
        resp["deduplicated"] = True
        return resp
    before = team_score(db, team_id)
    clamped = max(-before, min(delta, TOTAL_CAP - before)) if delta else 0
    # Manual clamp to [0,100] total; R5 timestamp untouched by construction.
    if before + delta > TOTAL_CAP:
        clamped = TOTAL_CAP - before
    if before + delta < 0:
        clamped = -before
    now = utcnow()
    db.add(ScoreLedger(team_id=team_id, amount=clamped, kind="adjust",
                       ref_type="manual", ref_id="", reason=reason,
                       actor=actor, created_at=now))
    db.add(AuditLog(actor_type="organizer", actor_id=actor, action="SCORE_ADJUST",
                    detail=f"{team_id} {before}->{before + clamped}. R5 untouched. {reason}",
                    created_at=now))
    db.add(OutboxEvent(kind="score.adjusted",
                       payload={"team_id": team_id, "delta": clamped,
                                "score": before + clamped}, created_at=now))
    resp = {"ok": True, "deduplicated": False, "delta": clamped,
            "score": before + clamped}
    _store_idempotency(db, "organizer", actor, "adjust", idem_key, 200, resp)
    db.commit()
    return resp
