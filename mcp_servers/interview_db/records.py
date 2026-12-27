"""Reads and writes for the interview-db tools. Each function is one database transaction.

Every function takes the caller's user and session from the request's _meta (see
server.py) and checks that the session belongs to that user before touching anything.
"""

import uuid
from typing import Any

from opentelemetry import trace
from sqlalchemy import Engine, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession

from db.tables import MainQuestion, Session, Turn, Verdict
from mcp_servers.interview_db.contract import (
    NewQuestion,
    NewSession,
    QuestionHistory,
    Saved,
    SessionEnd,
    SessionHistory,
    TurnHistory,
    TurnRecord,
    VerdictRecord,
)

tracer = trace.get_tracer("interview-db")


class Refused(Exception):
    """A request the tool turns down. Its message is sent back to the caller."""


def _span(operation: str, table: str):
    """One span per database statement group, under the MCP tool call's span."""
    return tracer.start_as_current_span(
        f"postgres {operation} {table}",
        attributes={"db.system.name": "postgresql", "db.operation.name": operation},
    )


def _owned_session(db: DbSession, user_id: uuid.UUID, session_id: uuid.UUID) -> Session:
    """The session, if it belongs to this user. Someone else's looks the same as none."""
    session = db.get(Session, session_id)
    if session is None or session.user_id != user_id:
        raise Refused("No such session.")
    return session


def _question(db: DbSession, session_id: uuid.UUID, position: int) -> MainQuestion | None:
    return db.scalar(
        select(MainQuestion).where(
            MainQuestion.session_id == session_id, MainQuestion.position == position
        )
    )


def start_session(
    engine: Engine, user_id: uuid.UUID, session_id: uuid.UUID, new: NewSession
) -> Saved:
    with DbSession(engine) as db, db.begin(), _span("insert", "sessions"):
        created = db.scalar(
            insert(Session)
            .values(id=session_id, user_id=user_id, state="active", **new.model_dump())
            .on_conflict_do_nothing(index_elements=[Session.id])
            .returning(Session.id)
        )
        if created is None:
            _owned_session(db, user_id, session_id)  # Saved already, by this user.
        return Saved(id=str(session_id), created=created is not None)


def start_question(
    engine: Engine, user_id: uuid.UUID, session_id: uuid.UUID, new: NewQuestion
) -> Saved:
    """Add a main question and close the one before it, together."""
    with DbSession(engine) as db, db.begin():
        session = _owned_session(db, user_id, session_id)
        existing = _question(db, session_id, new.position)
        if existing is not None:
            if existing.text != new.text:
                raise Refused(f"Question {new.position} is already saved with other text.")
            return Saved(id=str(existing.id), created=False)
        if session.state != "active":
            raise Refused("The session has ended.")
        with _span("insert", "main_questions"):
            question_id = db.scalar(
                insert(MainQuestion)
                .values(session_id=session_id, **new.model_dump())
                .returning(MainQuestion.id)
            )
            db.execute(
                update(MainQuestion)
                .where(
                    MainQuestion.session_id == session_id,
                    MainQuestion.position == new.position - 1,
                    MainQuestion.ended_at.is_(None),
                )
                .values(ended_at=new.started_at)
            )
        return Saved(id=str(question_id), created=True)


def save_turn(engine: Engine, user_id: uuid.UUID, session_id: uuid.UUID, turn: TurnRecord) -> Saved:
    """Save a turn and its verdict in one transaction: both are stored, or neither is."""
    with DbSession(engine) as db, db.begin():
        session = _owned_session(db, user_id, session_id)
        question = _question(db, session_id, turn.position)
        if question is None:
            raise Refused(f"Question {turn.position} hasn't been started.")

        # A retry of a save that already worked: return the row it made.
        existing = db.scalar(select(Turn).where(Turn.idempotency_key == turn.idempotency_key))
        if existing is not None:
            if (existing.main_question_id, existing.number) != (question.id, turn.number):
                raise Refused("This idempotency key belongs to a different turn.")
            return Saved(id=str(existing.id), created=False)
        if session.state != "active":
            raise Refused("The session has ended.")

        fields = turn.model_dump(exclude={"idempotency_key", "position", "verdict"})
        try:
            with _span("insert", "turns"):
                turn_id = db.scalar(
                    insert(Turn)
                    .values(
                        main_question_id=question.id,
                        idempotency_key=turn.idempotency_key,
                        **fields,
                    )
                    # Two retries racing: the second waits for the first, then inserts nothing.
                    .on_conflict_do_nothing(index_elements=[Turn.idempotency_key])
                    .returning(Turn.id)
                )
        except IntegrityError as error:
            # Same number, different key: a second, different save of this turn.
            raise Refused(f"Turn {turn.number} is already saved.") from error
        if turn_id is None:
            winner = db.scalar(select(Turn.id).where(Turn.idempotency_key == turn.idempotency_key))
            return Saved(id=str(winner), created=False)
        if turn.verdict is not None:
            with _span("insert", "verdicts"):
                db.execute(insert(Verdict).values(turn_id=turn_id, **turn.verdict.model_dump()))
        return Saved(id=str(turn_id), created=True)


def end_session(
    engine: Engine, user_id: uuid.UUID, session_id: uuid.UUID, end: SessionEnd
) -> Saved:
    """Mark the session ended. The first end counts; repeating it changes nothing."""
    with DbSession(engine) as db, db.begin():
        session = _owned_session(db, user_id, session_id)
        if session.state != "active":
            return Saved(id=str(session_id), created=False)
        with _span("update", "sessions"):
            session.state, session.ended_reason, session.ended_at = (
                end.state,
                end.reason,
                end.ended_at,
            )
            db.execute(
                update(MainQuestion)
                .where(MainQuestion.session_id == session_id, MainQuestion.ended_at.is_(None))
                .values(ended_at=end.ended_at)
            )
        return Saved(id=str(session_id), created=True)


def session_history(engine: Engine, user_id: uuid.UUID, session_id: uuid.UUID) -> SessionHistory:
    """One session, question by question, turn by turn. Reads only."""
    with DbSession(engine) as db, _span("select", "sessions"):
        session = _owned_session(db, user_id, session_id)
        questions = db.scalars(
            select(MainQuestion)
            .where(MainQuestion.session_id == session_id)
            .order_by(MainQuestion.position)
        ).all()
        rows = db.execute(
            select(Turn, Verdict)
            .join(Verdict, Verdict.turn_id == Turn.id, isouter=True)
            .where(Turn.main_question_id.in_([q.id for q in questions]))
            .order_by(Turn.number)
        ).all()
        turns: dict[int, list[TurnHistory]] = {q.id: [] for q in questions}
        for turn, verdict in rows:
            turns[turn.main_question_id].append(_turn_history(turn, verdict))
        return SessionHistory(
            session_id=str(session.id),
            topic=session.topic,
            level=session.level,
            state=session.state,
            ended_reason=session.ended_reason,
            created_at=session.created_at,
            questions=[
                QuestionHistory(
                    position=q.position,
                    text=q.text,
                    rubric=q.rubric,
                    started_at=q.started_at,
                    ended_at=q.ended_at,
                    turns=turns[q.id],
                )
                for q in questions
            ],
        )


def _turn_history(turn: Turn, verdict: Verdict | None) -> TurnHistory:
    verdict_fields: dict[str, Any] | None = None
    if verdict is not None:
        verdict_fields = {name: getattr(verdict, name) for name in VerdictRecord.model_fields}
    return TurnHistory(
        number=turn.number,
        answer_text=turn.answer_text,
        verdict=VerdictRecord(**verdict_fields) if verdict_fields else None,
        move=turn.move,
        rule=turn.rule,
        interviewer_reply_after=turn.interviewer_text,
    )
