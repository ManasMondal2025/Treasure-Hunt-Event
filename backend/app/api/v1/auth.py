"""Login/logout/me for teams + organisers. Generic failures, lockout, audit."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from ...core.config import DEFAULT_ORGANIZER_PASSWORD, settings
from ...core.security import (
    as_aware, hash_pin, hash_token, make_jwt, new_session_token, utcnow, verify_pin,
)
from ...models import AuditLog, Organizer, OrganizerSession, Team, TeamSession
from ...schemas import LoginOut, OrgLoginIn, TeamLoginIn
from ..deps import _bearer, _valid_session, check_rate, current_organizer, current_team, get_db

router = APIRouter()
GENERIC = {"code": "auth", "message": "invalid credentials"}
LOCKOUT_AFTER = 5
LOCKOUT_SECONDS = 300


def _cookies(resp: Response, name: str, token: str, ttl: int):
    secure = settings.ENV == "prod"
    resp.set_cookie(name, token, max_age=ttl, httponly=True, secure=secure,
                    samesite="lax", path="/")


@router.post("/auth/team/login", response_model=LoginOut)
def team_login(body: TeamLoginIn, request: Request, response: Response,
               db: Session = Depends(get_db)):
    check_rate(f"login:{request.client.host if request.client else '?'}", settings.RATE_LOGIN)
    from ...services.engine import _retry_tx
    return _retry_tx(db, lambda: _team_login_once(body, request, response, db))


def _team_login_once(body: TeamLoginIn, request: Request, response: Response, db: Session):
    team_id = body.team_id.strip().upper()
    # Serialize concurrent logins and PIN rotations for the same team.
    team = db.query(Team).filter(Team.id == team_id).with_for_update().one_or_none()
    if team is None or team.status == "disabled":
        return _fail(response, db, None, team_id)
    if team.locked_until and as_aware(team.locked_until) > utcnow():
        return _fail(response, db, team, team_id, locked=True)
    if not verify_pin(team.pin_hash, body.pin):
        team.failed_attempts += 1
        if team.failed_attempts >= LOCKOUT_AFTER:
            from datetime import timezone
            team.locked_until = utcnow() + timedelta(seconds=LOCKOUT_SECONDS)
            team.failed_attempts = 0
        db.commit()
        return _fail(response, db, team, team_id)
    team.failed_attempts = 0
    team.locked_until = None
    # Re-entering the PIN on the same browser should not consume the backup slot.
    existing_raw = request.cookies.get("p27_team")
    existing = _valid_session(db, TeamSession, existing_raw)
    if existing is not None and existing.team_id == team.id:
        db.commit()
        return LoginOut(csrf_token=existing.csrf_token, role="team", session_token=existing_raw)
    active_count = db.query(TeamSession).filter(
        TeamSession.team_id == team.id, TeamSession.revoked.is_(False),
        TeamSession.expires_at > utcnow()).count()
    if active_count >= 2:
        db.add(AuditLog(actor_type="team", actor_id=team.id, action="LOGIN_LIMIT",
                        detail="two active sessions", created_at=utcnow()))
        db.commit()
        raise HTTPException(status_code=409, detail={
            "code": "conflict", "message": "Two devices are already signed in. Ask the organizer to remove one."})
    raw = new_session_token()
    csrf = new_session_token()[:32]
    ttl = settings.TEAM_TOKEN_TTL_SECONDS
    db.add(TeamSession(team_id=team.id, token_hash=hash_token(raw), csrf_token=csrf,
                       expires_at=utcnow() + timedelta(seconds=ttl),
                       revoked=False, created_at=utcnow(),
                       login_ip=(request.client.host or "")[:45] if request.client else None,
                       user_agent=request.headers.get("user-agent", "")[:255]))
    db.add(AuditLog(actor_type="team", actor_id=team.id, action="LOGIN",
                    detail="team session created", created_at=utcnow()))
    db.commit()
    _cookies(response, "p27_team", raw, ttl)
    return LoginOut(csrf_token=csrf, role="team", session_token=raw)


def _fail(response: Response, db: Session, team, team_id: str, locked: bool = False):
    from fastapi import HTTPException
    db.add(AuditLog(actor_type="team", actor_id=team_id, action="LOGIN_FAIL",
                    detail="locked" if locked else "bad credentials",
                    created_at=utcnow()))
    db.commit()
    raise HTTPException(status_code=401 if not locked else 423, detail=GENERIC)


@router.post("/auth/team/logout")
def team_logout(request: Request, response: Response, db: Session = Depends(get_db),
                team: Team = Depends(current_team)):
    _revoke(db, TeamSession, request)
    response.delete_cookie("p27_team", path="/")
    return {"ok": True}


@router.get("/auth/team/me")
def team_me(team: Team = Depends(current_team), db: Session = Depends(get_db)):
    from ...services.engine import _progress, team_score
    prog = _progress(db, team.id)
    return {"team_id": team.id, "name": team.name, "status": team.status,
            "current_seq": prog.current_seq, "finished": prog.finished,
            "r5_completed_at": prog.r5_completed_at.isoformat()
            if prog.r5_completed_at else None,
            "score": team_score(db, team.id)}


@router.get("/auth/team/csrf")
def team_csrf(request: Request, response: Response, db: Session = Depends(get_db),
              team: Team = Depends(current_team)):
    token = _bearer(request.headers.get("authorization")) or request.cookies.get("p27_team")
    session = _valid_session(db, TeamSession, token)
    response.headers["Cache-Control"] = "no-store"
    return {"csrf_token": session.csrf_token}


@router.post("/auth/organizer/login", response_model=LoginOut)
def org_login(body: OrgLoginIn, request: Request, response: Response,
              db: Session = Depends(get_db)):
    check_rate(f"ologin:{request.client.host if request.client else '?'}", settings.RATE_LOGIN)
    from ...services.engine import _retry_tx
    return _retry_tx(db, lambda: _org_login_once(body, response, db))


def _org_login_once(body: OrgLoginIn, response: Response, db: Session):
    org = db.get(Organizer, body.organizer_id.strip())
    default_password = settings.ENV == "prod" and body.password == DEFAULT_ORGANIZER_PASSWORD
    if default_password or org is None or not org.active or not verify_pin(org.pin_hash, body.password):
        db.add(AuditLog(actor_type="organizer", actor_id=body.organizer_id,
                        action="LOGIN_FAIL", detail="bad credentials",
                        created_at=utcnow()))
        db.commit()
        from fastapi import HTTPException
        raise HTTPException(status_code=401, detail=GENERIC)
    raw = new_session_token()
    csrf = new_session_token()[:32]
    ttl = settings.ORGANIZER_TOKEN_TTL_SECONDS
    db.add(OrganizerSession(organizer_id=org.id, token_hash=hash_token(raw),
                            csrf_token=csrf,
                            expires_at=utcnow() + timedelta(seconds=ttl),
                            revoked=False, created_at=utcnow()))
    db.add(AuditLog(actor_type="organizer", actor_id=org.id, action="LOGIN",
                    detail="organizer session created", created_at=utcnow()))
    db.commit()
    _cookies(response, "p27_org", raw, ttl)
    return LoginOut(csrf_token=csrf, role=org.role, session_token=raw)


@router.post("/auth/organizer/logout")
def org_logout(request: Request, response: Response, db: Session = Depends(get_db),
               org: Organizer = Depends(current_organizer)):
    _revoke(db, OrganizerSession, request)
    response.delete_cookie("p27_org", path="/")
    return {"ok": True}


@router.get("/auth/organizer/me")
def org_me(org: Organizer = Depends(current_organizer)):
    return {"organizer_id": org.id, "role": org.role}


@router.get("/auth/organizer/csrf")
def org_csrf(request: Request, response: Response, db: Session = Depends(get_db),
             org: Organizer = Depends(current_organizer)):
    token = _bearer(request.headers.get("authorization")) or request.cookies.get("p27_org")
    session = _valid_session(db, OrganizerSession, token)
    response.headers["Cache-Control"] = "no-store"
    return {"csrf_token": session.csrf_token}


def _revoke(db: Session, model, request: Request):
    auth = request.headers.get("authorization", "")
    cookie = "p27_team" if model is TeamSession else "p27_org"
    tok = request.cookies.get(cookie)
    if auth.lower().startswith("bearer "):
        tok = auth.split(" ", 1)[1]
    if not tok:
        return
    s = db.query(model).filter(model.token_hash == hash_token(tok)).first()
    if s:
        s.revoked = True
        db.commit()
