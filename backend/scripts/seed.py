"""Seed: 8 teams, 5 checkpoints, templates, 40 team puzzles + team QR tokens.

Usage (from backend/ with .venv active):
    python scripts/seed.py [--reset] [--print-tokens]
Prints new team PINs and, on request, active QR credentials for printing.
With --reset, existing rows are replaced (dev only; production uses backups).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.db import SessionLocal, engine  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.security import decrypt_qr_token, encrypt_qr_token, gen_pin, gen_qr_token, hash_pin, hash_qr_token, utcnow  # noqa: E402
from app.models import (  # noqa: E402
    Base, Checkpoint, Organizer, PuzzleClue, QrToken, RiddleTemplate, Team,
    TeamProgress, TeamPuzzle,
)
from scripts.seed_content import CHECKPOINTS, RIDDLES, TEAMS  # noqa: E402

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--print-tokens", action="store_true")
    args = ap.parse_args()
    if args.reset and settings.ENV == "prod":
        ap.error("--reset is only available in development")

    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        if args.reset:
            for m in (QrToken, PuzzleClue, TeamPuzzle, RiddleTemplate, Checkpoint,
                      TeamProgress, Team):
                db.query(m).delete()
            db.commit()

        pins: dict[str, str] = {}
        token_count = 0
        for tid, name in TEAMS:
            t = db.get(Team, tid)
            if t is None:
                pin = gen_pin()
                pins[tid] = pin
                db.add(Team(id=tid, name=name, pin_hash=hash_pin(pin), status="active"))
                db.add(TeamProgress(team_id=tid, current_seq=1, finished=False,
                                    r5_completed_at=None, version=1, updated_at=utcnow()))
        for cid, code, name, x, y in CHECKPOINTS:
            if db.get(Checkpoint, cid) is None:
                db.add(Checkpoint(id=cid, code=code, name=name, x_pct=x, y_pct=y,
                                  enabled=True, scope=None))
        for seq, title, question, clues, cp_id in RIDDLES:
            tpl = db.query(RiddleTemplate).filter(RiddleTemplate.seq == seq).first()
            if tpl is None:
                db.add(RiddleTemplate(id=f"R{seq}", seq=seq, title=title, enabled=True,
                                      question=question,
                                      clues=[{"text": t, "penalty": d} for t, d in clues],
                                      checkpoint_id=cp_id))
        # 40 team puzzles + team-specific QR credentials.
        for tid, _name in TEAMS:
            for seq, _title, question, clues, cp_id in RIDDLES:
                tp = db.query(TeamPuzzle).filter(
                    TeamPuzzle.team_id == tid, TeamPuzzle.seq == seq).first()
                if tp is None:
                    tp = TeamPuzzle(team_id=tid, seq=seq, riddle_text=question,
                                    organizer_notes="", enabled=True,
                                    checkpoint_id=cp_id, version=1)
                    db.add(tp)
                    db.flush()
                    for i, (text, penalty) in enumerate(clues, start=1):
                        db.add(PuzzleClue(team_puzzle_id=tp.id, n=i, text=text,
                                          penalty=penalty))
                    plain = gen_qr_token()
                    token_count += 1
                    db.add(QrToken(checkpoint_id=cp_id, team_puzzle_id=tp.id,
                                   token_hash=hash_qr_token(plain),
                                   token_cipher=encrypt_qr_token(plain),
                                   status="active", version=1))
        if db.get(Organizer, settings.SEED_ORGANIZER_ID) is None:
            db.add(Organizer(id=settings.SEED_ORGANIZER_ID,
                             pin_hash=hash_pin(settings.SEED_ORGANIZER_PASSWORD),
                             role="commander", active=True))
        db.commit()

        print("Seeded 8 teams, 5 checkpoints, 40 team puzzles + credentials.")
        if pins:
            print("--- TEAM PINS (distribute privately, never commit) ---")
            for tid, pin in pins.items():
                print(f"{tid}: {pin}")
        if args.print_tokens:
            rows = db.query(TeamPuzzle, QrToken).join(
                QrToken, QrToken.team_puzzle_id == TeamPuzzle.id
            ).filter(QrToken.status == "active").order_by(TeamPuzzle.team_id, TeamPuzzle.seq)
            items = []
            for puzzle, token in rows:
                label = f"{puzzle.team_id}-R{puzzle.seq}"
                if token.token_cipher is None:
                    print(f"{label}: active credential has no printable copy; rotate it to reprint.", file=sys.stderr)
                    continue
                items.append((label, decrypt_qr_token(token.token_cipher)))
            print("--- QR TOKENS (keep private and destroy this output after printing) ---")
            for label, token in items:
                print(f"{label}: {token}")
        elif token_count:
            print(f"({token_count} new QR tokens generated; use --print-tokens to print active credentials.)")
    finally:
        db.close()


if __name__ == "__main__":
    main()
