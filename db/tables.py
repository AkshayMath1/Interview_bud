"""The interview records in Postgres, as SQLAlchemy tables.

Alembic compares these classes with the database to write each migration (db/migrations/).
Only the interview-db MCP server opens connections; the app goes through its tools.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SESSION_STATES = ("active", "finished", "left", "failed")


class Base(DeclarativeBase):
    # Fixed names for constraints, so a later migration can find and change them by name.
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str | None] = mapped_column(Text)  # Empty until login exists.
    role: Mapped[str] = mapped_column(String(20), default="candidate")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Session(Base):
    """One interview. Its id is also the Langfuse session id, so the two can be joined."""

    __tablename__ = "sessions"
    __table_args__ = (CheckConstraint(f"state IN {SESSION_STATES}", name="state"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    topic: Mapped[str] = mapped_column(Text)
    level: Mapped[str] = mapped_column(String(20))
    state: Mapped[str] = mapped_column(String(20), default="active")
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_reason: Mapped[str | None] = mapped_column(Text)
    cost_usd: Mapped[float | None] = mapped_column(Numeric(10, 6))  # Filled once cost is tracked.
    # One version per prompt (planner, evaluator, interviewer), not one for the session.
    prompt_versions: Mapped[dict[str, str]] = mapped_column(JSONB)
    trace_id: Mapped[str | None] = mapped_column(String(32))  # The planning call's trace.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MainQuestion(Base):
    __tablename__ = "main_questions"
    __table_args__ = (UniqueConstraint("session_id", "position"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"))
    position: Mapped[int] = mapped_column(Integer)  # 1 for the first question.
    question_ref: Mapped[str | None] = mapped_column(Text)  # The question bank entry, once used.
    text: Mapped[str] = mapped_column(Text)
    # A copy, not a link: if the question is improved later, old reports still show what the
    # candidate was judged against.
    rubric: Mapped[dict[str, Any]] = mapped_column(JSONB)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Turn(Base):
    """One answer and the interviewer's reply. The opening turn has a reply only."""

    __tablename__ = "turns"
    # The same turn number twice in one question is a bug, whatever the idempotency key says.
    __table_args__ = (UniqueConstraint("main_question_id", "number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    main_question_id: Mapped[int] = mapped_column(ForeignKey("main_questions.id"))
    number: Mapped[int] = mapped_column(Integer)  # 0 for the opening, counted across the session.
    move: Mapped[str] = mapped_column(String(30))
    rule: Mapped[str] = mapped_column(Text)
    interviewer_text: Mapped[str] = mapped_column(Text)
    guard: Mapped[str] = mapped_column(String(20))  # pass, regenerated or fallback
    answer_text: Mapped[str | None] = mapped_column(Text)
    stt_confidence: Mapped[float | None] = mapped_column(Float)
    was_edited: Mapped[bool] = mapped_column(default=False)  # Voice transcripts, from step 9.
    trace_id: Mapped[str | None] = mapped_column(String(32))  # Each turn is its own trace.
    said_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The client makes one per save and sends the same one on every retry of that save.
    idempotency_key: Mapped[uuid.UUID] = mapped_column(unique=True)


class Verdict(Base):
    __tablename__ = "verdicts"

    id: Mapped[int] = mapped_column(primary_key=True)
    turn_id: Mapped[int] = mapped_column(ForeignKey("turns.id"), unique=True)
    answer_type: Mapped[str] = mapped_column(String(20))
    points_covered: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)  # [{point, quote}]
    # The points this answer added, and how: {"2": "unaided", "3": "prompted"}.
    support_level: Mapped[dict[str, str]] = mapped_column(JSONB)
    # Point numbers count within this part: the main question, or its deeper question.
    judged_part: Mapped[str] = mapped_column(String(10))
    misconception: Mapped[str | None] = mapped_column(Text)
    best_missing_point: Mapped[int | None] = mapped_column(Integer)
    confidence: Mapped[float] = mapped_column(Float)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
