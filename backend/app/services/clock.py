"""Authoritative event clock. All timestamps UTC; device clocks never trusted."""
from datetime import timedelta

from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.security import as_aware, utcnow
from ..models import AuditLog, Event, EventTransition, OutboxEvent

VALID = {
    "scheduled": ("ready", "running"),  # organiser START works from fresh/scheduled
    "ready": ("running", "scheduled"),
    "running": ("paused", "ended", "expired"),
    "paused": ("running", "ended"),
    "ended": (),
    "expired": (),
}


def get_event(db: Session) -> Event:
    ev = db.query(Event).order_by(Event.id).first()
    if ev is None:
        ev = Event(status="scheduled", duration_seconds=settings.EVENT_DURATION_SECONDS)
        db.add(ev)
        db.commit()
        db.refresh(ev)
    return ev


def remaining_seconds(ev: Event, now=None) -> int:
    now = now or utcnow()
    if ev.status == "paused":
        return max(0, ev.paused_remaining_seconds or 0)
    if ev.status in ("running",) and ev.deadline_at:
        return max(0, int((as_aware(ev.deadline_at) - now).total_seconds()))
    if ev.status in ("ended", "expired"):
        return 0
    return ev.duration_seconds


def refresh_expiry(db: Session, ev: Event) -> Event:
    """Cron-safe: running past deadline becomes expired (persisted)."""
    if ev.status == "running" and ev.deadline_at and utcnow() >= as_aware(ev.deadline_at):
        transition(db, ev, "expired", "system", "deadline reached")
    return ev


def accepting(ev: Event) -> bool:
    return ev.status == "running" and remaining_seconds(ev) > 0


def transition(db: Session, ev: Event, to: str, actor: str, reason: str = "") -> Event:
    from .engine import _retry_tx
    return _retry_tx(db, lambda: _transition_once(db, ev, to, actor, reason))


def _transition_once(db: Session, ev: Event, to: str, actor: str, reason: str) -> Event:
    # Re-read under the row lock: two organisers may have read the same old
    # state before either command acquired the lock.
    db.refresh(ev, with_for_update=True)
    if to == "expired" and actor == "system":
        if ev.status != "running" or remaining_seconds(ev) > 0:
            return ev  # another request already expired, paused or extended it
    if to not in VALID.get(ev.status, ()):
        raise ValueError(f"illegal transition {ev.status} -> {to}")
    now = utcnow()
    frm = ev.status
    if to == "running" and frm in ("ready", "scheduled"):
        ev.started_at = now
        ev.deadline_at = now + timedelta(seconds=ev.duration_seconds)
    elif to == "paused" and frm == "running":
        ev.paused_remaining_seconds = remaining_seconds(ev, now)
    elif to == "running" and frm == "paused":
        ev.deadline_at = now + timedelta(seconds=ev.paused_remaining_seconds or 0)
        ev.paused_remaining_seconds = None
    ev.status = to
    ev.version += 1
    db.add(EventTransition(from_status=frm, to_status=to, actor=actor, reason=reason, created_at=now))
    db.add(AuditLog(actor_type="organizer" if actor != "system" else "system",
                    actor_id=actor, action="EVENT_" + to.upper(),
                    detail=f"{frm} -> {to}. {reason}".strip(), created_at=now))
    db.add(OutboxEvent(kind="event." + to, payload={"from": frm, "to": to, "reason": reason},
                       created_at=now))
    db.commit()
    db.refresh(ev)
    return ev
