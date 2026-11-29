"""Create/reset an organiser (server shell only). Usage:
python scripts/provision_organizer.py <id> <role>   # password printed once
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.db import SessionLocal  # noqa: E402
from app.core.security import gen_pin, hash_pin  # noqa: E402
from app.models import Organizer, OrganizerSession  # noqa: E402

oid, role = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "operator"
assert role in ("commander", "operator", "viewer")
pw = gen_pin(20)
db = SessionLocal()
org = db.get(Organizer, oid)
if org is None:
    db.add(Organizer(id=oid, pin_hash=hash_pin(pw), role=role, active=True))
else:
    org.pin_hash = hash_pin(pw)
    org.role = role
    org.active = True
    db.query(OrganizerSession).filter_by(organizer_id=oid).update({"revoked": True})
db.commit()
print(f"organizer {oid} ({role}) password (once): {pw}")
