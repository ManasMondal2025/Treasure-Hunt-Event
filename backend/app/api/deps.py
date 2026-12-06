"""Auth dependencies: Bearer-or-cookie sessions + CSRF + rate limits."""
from typing import Optional

from fastapi import Cookie, Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.db import SessionLocal
from ..core.ratelimit import limiter
from ..core.security import utcnow
from ..models import Organizer, OrganizerSession, Team, TeamSession


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _bearer(authorization: Optional[str]) -> Optional[str]:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    return None


def _valid_session(db: Session, model, token: Optional[str]):
    if not token:
        return None
    from ..core.security import as_aware, hash_token, utcnow
    s = db.query(model).filter(model.token_hash == hash_token(token)).first()
    if s is None or s.revoked or as_aware(s.expires_at) <= utcnow():
        return None
    return s


def _require_csrf(request: Request, session_csrf: str, via_cookie: bool):
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    # A selected Bearer session is not ambient browser authentication, even
    # when an unrelated login cookie is also present in the same browser.
    if via_cookie:
        got = request.headers.get("x-csrf-token", "")
        if not got or got != session_csrf:
            raise HTTPException(status_code=403, detail={"code": "forbidden",
                                                         "message": "CSRF token required"})


def current_team(request: Request, db: Session = Depends(get_db),
                 authorization: Optional[str] = Header(default=None),
                 p27_team: Optional[str] = Cookie(default=None)) -> Team:
    bearer = _bearer(authorization)
    tok = bearer or p27_team
    s = _valid_session(db, TeamSession, tok)
    if s is None:
        raise HTTPException(status_code=401, detail={"code": "auth",
                                                     "message": "team login required"})
    _require_csrf(request, s.csrf_token, via_cookie=not bool(bearer))
    team = db.get(Team, s.team_id)
    if team is None or team.status == "disabled":
        raise HTTPException(status_code=403, detail={"code": "forbidden",
                                                     "message": "team unavailable"})
    return team


def current_organizer(request: Request, db: Session = Depends(get_db),
                      authorization: Optional[str] = Header(default=None),
                      p27_org: Optional[str] = Cookie(default=None)) -> Organizer:
    bearer = _bearer(authorization)
    tok = bearer or p27_org
    s = _valid_session(db, OrganizerSession, tok)
    if s is None:
        raise HTTPException(status_code=401, detail={"code": "auth",
                                                     "message": "organizer login required"})
    _require_csrf(request, s.csrf_token, via_cookie=not bool(bearer))
    org = db.get(Organizer, s.organizer_id)
    if org is None or not org.active:
        raise HTTPException(status_code=403, detail={"code": "forbidden",
                                                     "message": "organizer inactive"})
    return org


def require_role(*roles: str):
    def check(org: Organizer = Depends(current_organizer)) -> Organizer:
        if org.role not in roles:
            raise HTTPException(status_code=403, detail={"code": "forbidden",
                                                         "message": "insufficient role"})
        return org
    return check


def check_rate(key: str, limit: int):
    if not limiter.allowed(key, limit):
        raise HTTPException(status_code=429, detail={"code": "rate_limited",
                                                     "message": "slow down and retry"})
