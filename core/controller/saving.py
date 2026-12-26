"""Saving the interview as it happens, by calling the interview-db tools from code.

No model decides what is saved: the controller saves every question and turn itself.
Saves go to one background worker, so a candidate never waits for the database. The worker
sends them in order, and if the database can't be reached it keeps the rest waiting and
tries again. Every save carries an idempotency key, so a retry of a save that did reach the
database stores nothing twice.
"""

import logging
import queue
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from opentelemetry import context as otel_context
from opentelemetry import trace

from core.interview_db import DatabaseUnavailable, SaveRefused
from core.schemas import MainQuestion
from mcp_servers.interview_db.contract import (
    END_SESSION,
    SAVE_TURN,
    START_QUESTION,
    START_SESSION,
    NewQuestion,
    NewSession,
    SessionEnd,
    TurnRecord,
    VerdictRecord,
)

logger = logging.getLogger(__name__)

CallTool = Callable[[str, dict[str, Any]], dict[str, Any]]
EndState = Literal["finished", "left", "failed"]

# While the database is away, how long the worker waits between tries. Each failed try already
# takes seconds (the MCP client reconnects with its own backoff), so trying more often would
# only add load on a server that is starting up.
RETRY_SECONDS = 5.0


class TurnLike(Protocol):
    """What saving needs from core.session.Turn (not imported, to avoid an import loop)."""

    number: int
    move: str
    rule: str
    reply: str
    guard: str
    answer: str | None
    speech_confidence: float | None
    verdict: Any
    accepted_support: dict[int, str]
    verdict_ms: int | None
    judged_part: str | None
    answer_for: int | None
    question_number: int
    finished: bool


class InterviewStore(Protocol):
    """Where the session reports what happened. The session never knows how it is stored."""

    def question_started(self, position: int, question: MainQuestion) -> None: ...
    def turn_taken(self, turn: TurnLike) -> None: ...


class NoStore:
    """Stores nothing. For tests, evals and scripts that don't need records."""

    def question_started(self, position: int, question: MainQuestion) -> None:
        pass

    def turn_taken(self, turn: TurnLike) -> None:
        pass


def current_trace_id() -> str | None:
    """The trace ID of the span in progress, as Langfuse shows it, or None when not tracing."""
    context = trace.get_current_span().get_span_context()
    return format(context.trace_id, "032x") if context.is_valid else None


def turn_record(turn: TurnLike, said_at: datetime) -> TurnRecord:
    verdict = None
    if turn.verdict is not None:
        verdict = VerdictRecord(
            answer_type=turn.verdict.answer_type,
            points_covered=[point.model_dump() for point in turn.verdict.covered],
            support_level={str(point): level for point, level in turn.accepted_support.items()},
            judged_part=turn.judged_part or "main",
            misconception=turn.verdict.misconception,
            best_missing_point=turn.verdict.best_missing_point,
            confidence=turn.verdict.confidence,
            latency_ms=turn.verdict_ms,
        )
    return TurnRecord(
        idempotency_key=uuid.uuid4(),  # Made once; every retry of this save reuses it.
        # The question the answer was for. The opening turn has no answer: it asks question 1.
        position=turn.answer_for or turn.question_number,
        number=turn.number,
        move=turn.move,
        rule=turn.rule,
        interviewer_text=turn.reply,
        guard=turn.guard,
        answer_text=turn.answer,
        stt_confidence=turn.speech_confidence,
        trace_id=current_trace_id(),
        said_at=said_at,
        verdict=verdict,
    )


class SavedInterview:
    """Saves one session through the interview-db tools, in order, without making anyone wait.

    Call close() at the end: it waits a while for saves still in the queue.
    """

    def __init__(
        self,
        call: CallTool,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        retry_seconds: float = RETRY_SECONDS,
    ) -> None:
        self.call = call
        self.now = now
        self.retry_seconds = retry_seconds
        self.refused: list[str] = []  # Saves the server turned down: bugs to look at.
        self.started = self.ended = False
        # Each item keeps the trace context of the turn that made it, so its spans join that
        # turn's trace, however late it is sent.
        self._queue: queue.Queue[tuple[str, dict[str, Any], otel_context.Context]] = queue.Queue()
        self._closing = threading.Event()
        self._worker = threading.Thread(target=self._send_in_order, daemon=True)
        self._worker.start()

    def start(
        self, topic: str, level: str, prompt_versions: dict[str, str], seconds: float
    ) -> None:
        """Record the session. Call before the first question; seconds is the session's length."""
        session = NewSession(
            topic=topic,
            level=level,
            deadline_at=self.now() + timedelta(seconds=seconds),
            prompt_versions=prompt_versions,
            trace_id=current_trace_id(),
        )
        self.started = True
        self._save(START_SESSION, {"session": session})

    def question_started(self, position: int, question: MainQuestion) -> None:
        record = NewQuestion(
            position=position,
            text=question.question,
            rubric=question.model_dump(),  # A copy, so later edits can't change what was asked.
            started_at=self.now(),
        )
        self._save(START_QUESTION, {"question": record})

    def turn_taken(self, turn: TurnLike) -> None:
        self._save(SAVE_TURN, {"turn": turn_record(turn, self.now())})
        if turn.finished:
            reason = "time is up" if turn.rule == "session time is up" else "all questions asked"
            self.end("finished", reason)

    def end(self, state: EndState, reason: str) -> None:
        """Record how the session ended. Only the first call counts, and only once started."""
        if self.started and not self.ended:
            self.ended = True
            self._save(
                END_SESSION, {"end": SessionEnd(state=state, reason=reason, ended_at=self.now())}
            )

    @property
    def waiting(self) -> int:
        """Saves not yet confirmed by the database, including one being sent."""
        return self._queue.unfinished_tasks

    def close(self, wait_seconds: float) -> int:
        """Wait up to wait_seconds for the queue to empty, then stop. Returns the saves left."""
        deadline = time.monotonic() + wait_seconds
        with self._queue.all_tasks_done:
            while self._queue.unfinished_tasks and time.monotonic() < deadline:
                self._queue.all_tasks_done.wait(deadline - time.monotonic())
        left = self.waiting
        self._closing.set()  # Anything still queued now is dropped, unsent.
        return left

    def _save(self, tool: str, arguments: dict[str, Any]) -> None:
        # Turned into JSON now, once: every retry then sends the same idempotency key.
        payload = {name: value.model_dump(mode="json") for name, value in arguments.items()}
        self._queue.put((tool, payload, otel_context.get_current()))

    def _send_in_order(self) -> None:
        """The worker: one save at a time, oldest first. A save that didn't arrive is tried
        again before any later one, because later saves depend on it (a turn needs its question).
        """
        while True:
            tool, arguments, trace_context = self._queue.get()
            token = otel_context.attach(trace_context)
            try:
                self._send(tool, arguments)
            finally:
                otel_context.detach(token)
                self._queue.task_done()

    def _send(self, tool: str, arguments: dict[str, Any]) -> None:
        failed_before = False
        while not self._closing.is_set():
            try:
                self.call(tool, arguments)
                if failed_before:
                    logger.warning("The interview database is back; saving again.")
                return
            except SaveRefused as error:
                self.refused.append(f"{tool}: {error}")
                logger.error("%s refused: %s", tool, error)
                return
            except DatabaseUnavailable as error:
                if not failed_before:
                    logger.warning(
                        "Can't reach the interview database (%s). The interview goes on; "
                        "saves will wait and be retried.",
                        error,
                    )
                failed_before = True
                self._closing.wait(self.retry_seconds)
