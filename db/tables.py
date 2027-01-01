"""Interview records, trusted docs and the candidate's files in Postgres, as SQLAlchemy tables.

Alembic compares these classes with the database to write each migration (db/migrations/).
Only the MCP servers open connections (interview-db for the records, knowledge for the docs
and the uploads); the app goes through their tools.
"""

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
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


# --- The trusted docs (step 6a) ---

# bge-small-en-v1.5 turns text into 384 numbers. Another model means a new migration.
EMBEDDING_DIMENSIONS = 384


class Document(Base):
    """One docs page from one pinned source, such as Doc/library/asyncio-task.rst."""

    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("source", "path"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(100))  # Its name in sources.yaml.
    path: Mapped[str] = mapped_column(Text)  # Within the repo.
    ref: Mapped[str] = mapped_column(String(100))  # The release or commit it was read at.
    link: Mapped[str] = mapped_column(Text)  # Where a person can read it: the attribution.
    licence: Mapped[str] = mapped_column(String(50))
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DocChunk(Base):
    """One section of a page (or part of a long one), with its embedding and keyword index."""

    __tablename__ = "doc_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "position"),
        # Nearest-neighbour search by cosine distance. HNSW is an approximate index: fast,
        # and it may miss a close match now and then, which the retrieval eval would show.
        Index(
            "ix_doc_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_doc_chunks_search_vector", "search_vector", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)  # 0 for the page's first chunk.
    heading: Mapped[str] = mapped_column(Text)  # "asyncio > Coroutines and Tasks > Sleeping"
    text: Mapped[str] = mapped_column(Text)
    tokens: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    # Postgres fills this itself from the text: the words reduced to their stems, for
    # keyword search. "running tasks" is stored as 'run' and 'task'.
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', text)", persisted=True)
    )


# --- The candidate's own files (step 6b) ---

UPLOAD_KINDS = ("resume", "jd", "doc")
PART_TYPES = ("text", "table", "code", "picture")


class Upload(Base):
    """One file the candidate gave: their résumé, a job description, or a document.

    A résumé or job description is kept as its profile (what a model read out of it), not as
    text. A document is kept as parts (UploadPart), for search.
    """

    __tablename__ = "uploads"
    __table_args__ = (
        CheckConstraint(f"kind IN {UPLOAD_KINDS}", name="kind"),
        # The same file name twice in one folder is the same file, changed.
        UniqueConstraint("user_id", "kind", "file_name"),
        # One résumé per user: a new one replaces the old. Job descriptions and documents pile up.
        Index(
            "uq_uploads_one_resume",
            "user_id",
            unique=True,
            postgresql_where="kind = 'resume'",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    file_name: Mapped[str] = mapped_column(Text)
    # SHA-256 of the file's bytes: the same hash means nothing changed, so nothing is read again.
    content_hash: Mapped[str] = mapped_column(String(64))
    # When the file was last changed, as its folder says: the newest job description is used.
    file_modified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # Résumés and job descriptions.
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UploadPart(Base):
    """One searchable piece of a document: text, a table, code, or a picture's description."""

    __tablename__ = "upload_parts"
    __table_args__ = (
        CheckConstraint(f"part_type IN {PART_TYPES}", name="part_type"),
        UniqueConstraint("upload_id", "position"),
        Index(
            "ix_upload_parts_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_upload_parts_search_vector", "search_vector", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    upload_id: Mapped[int] = mapped_column(ForeignKey("uploads.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)  # 0 for the file's first part.
    part_type: Mapped[str] = mapped_column(String(10))
    heading: Mapped[str] = mapped_column(Text)  # "Model Metrics > Precision and recall"
    page: Mapped[int | None] = mapped_column(Integer)  # PDFs only.
    # Where a picture came from, such as "picture 3 on page 7": the picture itself isn't kept,
    # the file in the candidate's folder is.
    origin: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    tokens: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', text)", persisted=True)
    )
