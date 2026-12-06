"""Replace all 40 team QR credentials before an event; write a private print list.

Run from backend/: python scripts/rotate_all_qr_tokens.py ~/p27-qr-codes-short.txt
Refuses to run after the hunt has started or a checkpoint has been verified.
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.db import SessionLocal  # noqa: E402
from app.core.security import encrypt_qr_token, gen_qr_token, hash_qr_token, utcnow  # noqa: E402
from app.models import AuditLog, CheckpointCompletion, Event, EventTransition, QrToken, TeamPuzzle  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new private file for the 40 codes")
    args = parser.parse_args()
    output = args.output.expanduser()
    if output.exists():
        parser.error("output already exists; choose a new filename")

    with SessionLocal() as db:
        event = db.query(Event).first()
        if (event is None or event.status != "scheduled"
                or db.query(EventTransition).first() is not None
                or db.query(CheckpointCompletion).first() is not None):
            parser.error("rotation requires an unstarted event with no verified checkpoints")
        puzzles = db.query(TeamPuzzle).order_by(TeamPuzzle.team_id, TeamPuzzle.seq).all()
        active = db.query(QrToken).filter(QrToken.status == "active").all()
        if (len(puzzles) != 40 or len(active) != 40
                or {t.team_puzzle_id for t in active} != {p.id for p in puzzles}):
            parser.error("expected exactly one active QR credential for each of 40 team puzzles")

        fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            by_puzzle = {t.team_puzzle_id: t for t in active}
            for token in active:
                token.status = "revoked"
            db.flush()
            rows = []
            for puzzle in puzzles:
                plain = gen_qr_token()
                db.add(QrToken(checkpoint_id=by_puzzle[puzzle.id].checkpoint_id,
                               team_puzzle_id=puzzle.id, token_hash=hash_qr_token(plain),
                               token_cipher=encrypt_qr_token(plain), status="active", version=1))
                rows.append(f"{puzzle.team_id}-R{puzzle.seq}: {plain}\n")
            db.add(AuditLog(actor_type="system", actor_id="deployment",
                            action="QR_BULK_ROTATE", detail="40 credentials rotated; values omitted",
                            created_at=utcnow()))
            with os.fdopen(fd, "w") as handle:
                fd = -1
                handle.writelines(rows)
                handle.flush()
                os.fsync(handle.fileno())
            db.commit()
        except BaseException:
            if fd >= 0:
                os.close(fd)
            output.unlink(missing_ok=True)
            raise
    print(f"Rotated 40 QR codes; private list saved to {output}")


if __name__ == "__main__":
    main()
