"""Puzzles, checkpoints, QR credentials, progress, ledger."""
from datetime import datetime
from typing import Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin


class RiddleTemplate(Base, TimestampMixin):
    __tablename__ = "riddle_templates"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)  # R1..R5
    seq: Mapped[int] = mapped_column(Integer, unique=True)
    title: Mapped[str] = mapped_column(String(128))
    # Seed content only (team puzzles are authoritative once created).
    question: Mapped[str] = mapped_column(Text, default="")
    clues: Mapped[list] = mapped_column(JSON, default=list)  # [{text, penalty}]
    checkpoint_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("checkpoints.id", ondelete="SET NULL"), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class Checkpoint(Base, TimestampMixin):
    __tablename__ = "checkpoints"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # CP-01..
    code: Mapped[str] = mapped_column(String(16), unique=True)  # R1..R5 display code
    name: Mapped[str] = mapped_column(String(128))
    x_pct: Mapped[float] = mapped_column(Float, default=50.0)  # image-relative %
    y_pct: Mapped[float] = mapped_column(Float, default=50.0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    scope: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)  # NULL=shared


class TeamPuzzle(Base, TimestampMixin):
    """One team's puzzle assignment. UNIQUE(team_id, seq) ⇒ exactly R1..R5."""

    __tablename__ = "team_puzzles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    team_id: Mapped[str] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    riddle_text: Mapped[str] = mapped_column(Text)
    organizer_notes: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    checkpoint_id: Mapped[str] = mapped_column(ForeignKey("checkpoints.id", ondelete="RESTRICT"))
    version: Mapped[int] = mapped_column(Integer, default=1)

    __table_args__ = (UniqueConstraint("team_id", "seq"),)


class PuzzleClue(Base):
    __tablename__ = "puzzle_clues"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    team_puzzle_id: Mapped[int] = mapped_column(
        ForeignKey("team_puzzles.id", ondelete="CASCADE"), index=True
    )
    n: Mapped[int] = mapped_column(Integer)  # 1..3
    text: Mapped[str] = mapped_column(Text, default="")
    penalty: Mapped[int] = mapped_column(Integer, default=0)

    __table_args__ = (UniqueConstraint("team_puzzle_id", "n"),)


class QrToken(Base, TimestampMixin):
    """Credential. team_puzzle_id NULL ⇒ shared-physical poster for checkpoint;
    set ⇒ bound to that exact team puzzle. Hash-only storage."""

    __tablename__ = "qr_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    checkpoint_id: Mapped[str] = mapped_column(
        ForeignKey("checkpoints.id", ondelete="RESTRICT"), index=True
    )
    team_puzzle_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("team_puzzles.id", ondelete="CASCADE"), nullable=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    # Reversible copy for the sanctioned commander-only print flow (Fernet,
    # server key). Validation uses token_hash only; this column is never
    # logged, audited, or sent to teams.
    token_cipher: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|revoked
    version: Mapped[int] = mapped_column(Integer, default=1)

    __table_args__ = (
        # Exactly one ACTIVE credential per team puzzle; history retained.
        Index("uq_qr_active_per_puzzle", "team_puzzle_id", unique=True,
              sqlite_where=(status == "active"),
              postgresql_where=(status == "active")),
    )


class TeamProgress(Base):
    __tablename__ = "team_progress"

    team_id: Mapped[str] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True
    )
    current_seq: Mapped[int] = mapped_column(Integer, default=1)  # next expected; 6=done
    finished: Mapped[bool] = mapped_column(Boolean, default=False)
    r5_completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )  # set ONCE, never rewritten
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CheckpointCompletion(Base):
    __tablename__ = "checkpoint_completions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    team_id: Mapped[str] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    checkpoint_id: Mapped[str] = mapped_column(ForeignKey("checkpoints.id", ondelete="RESTRICT"))
    team_puzzle_id: Mapped[int] = mapped_column(ForeignKey("team_puzzles.id", ondelete="RESTRICT"))
    qr_token_id: Mapped[int] = mapped_column(ForeignKey("qr_tokens.id", ondelete="RESTRICT"))
    via: Mapped[str] = mapped_column(String(16), default="qr")  # qr|manual|import
    override: Mapped[bool] = mapped_column(Boolean, default=False)
    actor: Mapped[str] = mapped_column(String(64), default="")
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    delta: Mapped[int] = mapped_column(Integer)
    clue_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

    __table_args__ = (UniqueConstraint("team_id", "checkpoint_id"),)


class ClueReveal(Base):
    __tablename__ = "clue_reveals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    team_id: Mapped[str] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    team_puzzle_id: Mapped[int] = mapped_column(
        ForeignKey("team_puzzles.id", ondelete="RESTRICT"), index=True
    )
    n: Mapped[int] = mapped_column(Integer)
    text_snapshot: Mapped[str] = mapped_column(Text)
    penalty_snapshot: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

    __table_args__ = (UniqueConstraint("team_id", "team_puzzle_id", "n"),)


class ScoreLedger(Base):
    """Official score = SUM(amount) per team. earn|adjust. Never edited."""

    __tablename__ = "score_ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    team_id: Mapped[str] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    amount: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))  # earn|adjust
    ref_type: Mapped[str] = mapped_column(String(32), default="")  # completion|manual
    ref_id: Mapped[str] = mapped_column(String(64), default="")
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    actor: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
