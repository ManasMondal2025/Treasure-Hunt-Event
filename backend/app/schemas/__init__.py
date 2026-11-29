"""Pydantic v2 request/response schemas with stable error codes."""
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator


class ErrorBody(BaseModel):
    code: Literal[
        "auth", "forbidden", "validation", "conflict", "expired",
        "rate_limited", "not_found", "server",
    ]
    message: str
    detail: Optional[Any] = None


class TeamLoginIn(BaseModel):
    team_id: str = Field(min_length=1, max_length=16)
    pin: str = Field(min_length=1, max_length=64)


class OrgLoginIn(BaseModel):
    organizer_id: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class LoginOut(BaseModel):
    ok: bool = True
    csrf_token: str
    role: str
    # Bearer token for non-cookie API clients (tests, scripts).
    # Cookie clients should ignore it and rely on the httpOnly cookie.
    session_token: str = ""


class VerifyIn(BaseModel):
    token: str = Field(min_length=1, max_length=256)


class VerifyOut(BaseModel):
    ok: bool
    deduplicated: bool = False
    team_puzzle_id: Optional[str] = None
    seq: Optional[int] = None
    delta: int = 0
    score: int = 0
    finished: bool = False
    message: str = ""


class ClueRevealIn(BaseModel):
    seq: int = Field(ge=1, le=5)
    n: int = Field(ge=1, le=3)


class ClueRevealOut(BaseModel):
    ok: bool
    deduplicated: bool = False
    text: str = ""
    penalty: int = 0
    score: int = 0


class LocationIn(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    accuracy_m: float = Field(default=9999.0, ge=0, le=100000)
    reported_at: datetime


class ReasonRequired(BaseModel):
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def meaningful_reason(cls, value):
        value = value.strip()
        if len(value) < 3:
            raise ValueError("reason must contain at least three non-padding characters")
        return value


class ManualVerifyIn(ReasonRequired):
    team_id: str
    seq: int = Field(ge=1, le=5)
    reason: str = Field(min_length=3, max_length=500)
    override: bool = False
    confirm: bool = True


class ScoreAdjustIn(ReasonRequired):
    delta: int = Field(ge=-100, le=100)
    reason: str = Field(min_length=3, max_length=500)
    confirm: bool = True


class TeamLockIn(ReasonRequired):
    reason: str = Field(min_length=3, max_length=500)


class EventCtlIn(BaseModel):
    reason: str = Field(default="", max_length=500)
    confirm: bool = True


class TeamPuzzlePut(BaseModel):
    riddle_text: Optional[str] = Field(default=None, max_length=2000)
    organizer_notes: Optional[str] = Field(default=None, max_length=2000)
    enabled: Optional[bool] = None
    checkpoint_id: Optional[str] = None


class CluePut(BaseModel):
    text: str = Field(max_length=2000)


class CheckpointPut(BaseModel):
    name: Optional[str] = Field(default=None, max_length=128)
    x_pct: Optional[float] = Field(default=None, ge=0, le=100)
    y_pct: Optional[float] = Field(default=None, ge=0, le=100)
    enabled: Optional[bool] = None


class CheckpointCreate(BaseModel):
    id: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    code: str = Field(min_length=1, max_length=16)
    name: str = Field(min_length=1, max_length=128)
    x_pct: float = Field(ge=0, le=100)
    y_pct: float = Field(ge=0, le=100)
    scope: Optional[str] = Field(default=None, max_length=16)


class RiddleTemplatePut(BaseModel):
    title: Optional[str] = Field(default=None, max_length=128)
    enabled: Optional[bool] = None
    question: Optional[str] = Field(default=None, max_length=2000)
    clues: Optional[list] = None  # [{text, penalty}]
    checkpoint_id: Optional[str] = None


class EventConfigPut(BaseModel):
    clue_penalties: Optional[list[int]] = None  # exactly 3 ints 0..20
    duration_seconds: Optional[int] = Field(default=None, ge=600, le=21600)


class AnnounceIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    priority: str = Field(default="INFO", max_length=16)
