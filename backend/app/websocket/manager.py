"""Authenticated organiser WebSocket with snapshots and outbox replay."""
import asyncio
import logging

import asyncpg
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from sqlalchemy import func
from sqlalchemy.engine import make_url
from starlette.concurrency import run_in_threadpool

from ..api.deps import _bearer, _valid_session
from ..core.config import settings
from ..core.db import SessionLocal, is_postgres
from ..core.security import utcnow
from ..models import Organizer, OrganizerSession, OutboxEvent
from ..services import engine
from ..services.clock import get_event, refresh_expiry, remaining_seconds

router = APIRouter()
log = logging.getLogger(__name__)
_CHANNEL = "p27_outbox"
_BATCH_SIZE = 100


def _organizer_active(db, token):
    session = _valid_session(db, OrganizerSession, token)
    organizer = db.get(Organizer, session.organizer_id) if session else None
    return bool(organizer and organizer.active)


def _initial_state(token, since_id):
    with SessionLocal() as db:
        if not _organizer_active(db, token):
            return None
        if since_id is None:
            since_id = db.query(func.max(OutboxEvent.id)).scalar() or 0
        ev = refresh_expiry(db, get_event(db))
        return since_id, {
            "type": "snapshot", "server_time": utcnow().isoformat(),
            "event": {"status": ev.status, "remaining_seconds": remaining_seconds(ev)},
            "leaderboard": engine.leaderboard(db),
        }


def _outbox_batch(token, last):
    with SessionLocal() as db:
        if not _organizer_active(db, token):
            return None
        rows = db.query(OutboxEvent).filter(OutboxEvent.id > last).order_by(
            OutboxEvent.id).limit(_BATCH_SIZE).all()
        return [
            {"type": "event", "id": row.id, "kind": row.kind, "payload": row.payload,
             "server_time": utcnow().isoformat()}
            for row in rows
        ]


async def _wait_for_disconnect(websocket):
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass


@router.websocket("/ws/dashboard")
async def dashboard_ws(websocket: WebSocket, since_id: int | None = Query(None, ge=0)):
    token = _bearer(websocket.headers.get("authorization"))
    if not token:
        scheme = "https" if websocket.url.scheme == "wss" else "http"
        expected_origin = f"{scheme}://{websocket.headers.get('host')}"
        if websocket.headers.get("origin") == expected_origin:
            token = websocket.cookies.get("p27_org")
    initial = await run_in_threadpool(_initial_state, token, since_id) if token else None
    if initial is None:
        await websocket.close(code=4401)
        return

    last, snapshot = initial
    await websocket.accept()
    disconnect = asyncio.create_task(_wait_for_disconnect(websocket))
    conn = None
    notified = asyncio.Event()
    try:
        await websocket.send_json(snapshot)
        if is_postgres():
            try:
                dsn = make_url(settings.DATABASE_URL).set(drivername="postgresql")
                conn = await asyncpg.connect(dsn.render_as_string(hide_password=False), timeout=3)
                await conn.add_listener(_CHANNEL, lambda *_: notified.set())
            except (OSError, ValueError, asyncpg.PostgresError, asyncio.TimeoutError) as exc:
                log.warning("PostgreSQL notification listener unavailable (%s); polling", type(exc).__name__)
                if conn is not None:
                    conn.terminate()
                    conn = None

        while not disconnect.done():
            timeout = 5 if conn and not conn.is_closed() else 1
            wake = asyncio.create_task(notified.wait())
            try:
                await asyncio.wait((disconnect, wake), timeout=timeout,
                                   return_when=asyncio.FIRST_COMPLETED)
            finally:
                wake.cancel()
            if disconnect.done():
                return
            received_notification = notified.is_set()
            notified.clear()
            sent = False
            while True:
                batch = await run_in_threadpool(_outbox_batch, token, last)
                if batch is None:
                    await websocket.close(code=4401)
                    return
                for item in batch:
                    await websocket.send_json(item)
                    last = item["id"]
                    sent = True
                if len(batch) < _BATCH_SIZE:
                    break
            if not sent:
                # PostgreSQL IDs can be allocated in a different order from commits.
                # An older ID that commits late still tells the dashboard to refresh.
                kind = "refresh" if received_notification else "ping"
                await websocket.send_json({"type": kind, "server_time": utcnow().isoformat()})
    except (WebSocketDisconnect, OSError):
        return
    finally:
        disconnect.cancel()
        if conn is not None:
            conn.terminate()
