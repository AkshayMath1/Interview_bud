"""Saving an interview as it happens: what is sent, in what order, and what happens when the
database is away. A fake stands in for the interview-db server."""

import threading
from datetime import UTC, datetime

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from core import interview_db
from core.controller import Clock
from core.controller.saving import SavedInterview
from core.interview_db import DatabaseUnavailable, SaveRefused, ToolCaller
from core.session import InterviewSession, Turn
from mcp_servers.interview_db.contract import (
    GET_SESSION_HISTORY,
    LOCAL_USER_ID,
    RETRY_LATER,
    SESSION_ID_KEY,
    USER_ID_KEY,
    TurnHistory,
)
from tests.fakes import make_settings
from tests.unit.test_session import (
    PLAN,
    FakeInterviewer,
    FakeTime,
    ScriptedEvaluator,
    verdict,
)

NOW = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
WAIT = 5  # Seconds a test waits for the background worker; it needs far less.


class FakeServer:
    """Records each call. Raises the prepared errors first, then answers."""

    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)
        self.calls: list[tuple[str, dict]] = []
        self.trace_ids: list[int] = []

    def __call__(self, tool: str, arguments: dict) -> dict:
        self.calls.append((tool, arguments))
        self.trace_ids.append(trace.get_current_span().get_span_context().trace_id)
        if self.errors:
            raise self.errors.pop(0)
        return {"id": "1", "created": True}

    def tools(self) -> list[str]:
        return [tool for tool, _ in self.calls]


def saver(server) -> SavedInterview:
    return SavedInterview(server, now=lambda: NOW, retry_seconds=0)


def interview(server, *verdicts):
    store = saver(server)
    session = InterviewSession(
        PLAN,
        FakeInterviewer(),
        ScriptedEvaluator(*verdicts),
        "session-1",
        clock=Clock(now=FakeTime()),
        store=store,
    )
    store.start("topic", "mid", {"planner": "planner_v2"}, seconds=1800)
    return session, store


def test_every_question_and_turn_is_saved_in_order():
    server = FakeServer()
    session, store = interview(server, *[verdict("vague")] * 4)
    session.start("topic")
    for _ in range(4):
        session.answer("It depends.")  # Three follow-ups, then the fourth answer moves on.

    assert store.close(WAIT) == 0
    assert server.tools() == [
        "start_session",
        "start_question",
        "save_turn",  # The opening.
        "save_turn",
        "save_turn",
        "save_turn",
        "start_question",  # Question 2 is recorded before the turn that asks it.
        "save_turn",
    ]
    move_on = server.calls[-1][1]["turn"]
    assert move_on["move"] == "move_on"
    assert move_on["position"] == 1  # Filed under the question the answer was for.


def test_a_turn_carries_its_verdict_and_how_each_point_was_reached():
    server = FakeServer()
    full = verdict("full", covered=[(1, "first"), (2, "second"), (3, "third")])
    session, store = interview(server, full, verdict(covered=[(1, "if it fails")]))
    session.start("topic")
    session.answer("first, second and third")
    session.answer("If it fails, the first thing.")
    store.close(WAIT)

    first, deeper = [args["turn"] for tool, args in server.calls if tool == "save_turn"][1:]
    assert first["verdict"]["support_level"] == {"1": "unaided", "2": "unaided", "3": "unaided"}
    assert first["verdict"]["judged_part"] == "main"
    assert deeper["verdict"]["judged_part"] == "deeper"  # Point 1 of the deeper question.
    assert deeper["verdict"]["latency_ms"] >= 0


def test_the_rubric_is_copied_into_the_question_record():
    server = FakeServer()
    session, store = interview(server)
    session.start("topic")
    store.close(WAIT)

    question = server.calls[1][1]["question"]
    assert question["rubric"] == PLAN.questions[0].model_dump(mode="json")


def test_no_save_carries_a_user_or_session_id():
    """Who is asking goes in _meta (see ToolCaller), never in the arguments."""
    server = FakeServer()
    session, store = interview(server, verdict())
    session.start("topic")
    session.answer("An answer.")
    store.close(WAIT)

    for _, arguments in server.calls:
        assert "user_id" not in str(arguments) and "session-1" not in str(arguments)


def test_while_the_database_is_away_saves_wait_and_keep_their_order():
    server = FakeServer(*[DatabaseUnavailable("down")] * 3)
    session, store = interview(server, verdict())
    session.start("topic")
    session.answer("First answer.")

    assert store.close(WAIT) == 0
    assert server.tools()[:3] == ["start_session"] * 3  # The same save, tried until it went.
    assert server.tools()[3:] == ["start_session", "start_question", "save_turn", "save_turn"]


def test_an_answer_never_waits_for_the_database():
    released = threading.Event()

    def stuck(tool, arguments):
        released.wait(WAIT)  # A database that takes ages to answer.
        return {}

    session, store = interview(stuck, verdict())
    session.start("topic")
    session.answer("An answer.")  # Returns while every save is still stuck.

    assert store.waiting == 4  # start_session, start_question and two turns.
    released.set()
    assert store.close(WAIT) == 0


def test_a_retry_sends_the_same_idempotency_key():
    server = FakeServer(DatabaseUnavailable("down"))
    store = saver(server)
    store.started = True
    store.turn_taken(Turn(0, "open", "start", "Hello.", "pass"))
    store.close(WAIT)

    first_try, retry = server.calls
    assert first_try == retry
    assert first_try[1]["turn"]["idempotency_key"] == retry[1]["turn"]["idempotency_key"]


def test_a_late_save_still_joins_the_trace_of_the_turn_that_made_it():
    server = FakeServer(DatabaseUnavailable("down"))
    store = saver(server)
    store.started = True
    tracer = TracerProvider().get_tracer("test")
    with tracer.start_as_current_span("turn 1") as turn_span:
        store.turn_taken(Turn(1, "probe", "partial", "Why?", "pass"))
    store.close(WAIT)

    assert set(server.trace_ids) == {turn_span.get_span_context().trace_id}


def test_a_refused_save_is_kept_for_the_report_and_does_not_block_the_rest():
    server = FakeServer(SaveRefused("No such session."))
    session, store = interview(server, verdict())
    session.start("topic")

    assert store.close(WAIT) == 0
    assert store.refused == ["start_session: No such session."]
    assert server.tools()[1:] == ["start_question", "save_turn"]


def test_saves_still_queued_at_the_end_are_counted():
    server = FakeServer(*[DatabaseUnavailable("down")] * 1000)
    store = SavedInterview(server, now=lambda: NOW, retry_seconds=0.01)
    store.start("topic", "mid", {}, seconds=1800)
    store.end("left", "candidate left")

    assert store.close(0.1) == 2


def test_the_session_ends_once_and_only_after_it_started():
    server = FakeServer()
    store = saver(server)
    store.end("failed", "gateway down")  # Never started: nothing to end.
    store.start("topic", "mid", {}, seconds=1800)
    store.end("left", "candidate left")
    store.end("failed", "model call failed")
    store.close(WAIT)

    assert server.tools() == ["start_session", "end_session"]
    assert server.calls[1][1]["end"]["state"] == "left"


def test_the_last_turn_ends_the_session_as_finished():
    server = FakeServer()
    session, store = interview(server, *[verdict("vague")] * 16)
    session.start("topic")
    for _ in range(16):
        session.answer("It depends.")
    store.close(WAIT)

    assert server.tools()[-1] == "end_session"
    assert server.calls[-1][1]["end"]["reason"] == "all questions asked"


def test_the_deadline_is_the_session_length_from_now():
    server = FakeServer()
    store = saver(server)
    store.start("topic", "mid", {}, seconds=1800)
    store.close(WAIT)
    assert server.calls[0][1]["session"]["deadline_at"] == "2026-12-25T10:30:00Z"


# --- The MCP side, with a fake client ---


class FakeClient:
    def __init__(self, result: dict) -> None:
        self.result = result
        self.sent = []

    def call_tool_sync(self, tool_use_id, name, arguments, meta=None):
        self.sent.append((name, arguments, meta))
        return self.result


def test_the_caller_puts_who_is_asking_in_meta():
    client = FakeClient({"status": "success", "content": [], "structuredContent": {"id": "7"}})
    assert ToolCaller(client, "session-1")("save_turn", {"turn": {}}) == {"id": "7"}
    _, _, meta = client.sent[0]
    assert meta == {USER_ID_KEY: str(LOCAL_USER_ID), SESSION_ID_KEY: "session-1"}


@pytest.mark.parametrize(
    ("result", "error"),
    [
        (
            {"status": "error", "content": [{"text": "No such session."}], "isError": True},
            SaveRefused,
        ),
        ({"status": "error", "content": [{"text": "connection refused"}]}, DatabaseUnavailable),
        (
            # The server is up but its database isn't: the tool errors, marked RETRY_LATER.
            {
                "status": "error",
                "content": [
                    {
                        "text": f"Error executing tool save_turn: {RETRY_LATER} the database "
                        "can't be reached."
                    }
                ],
                "isError": True,
            },
            DatabaseUnavailable,
        ),
    ],
)
def test_a_refusal_and_an_outage_are_told_apart(result, error):
    """Only an outage is worth retrying; the server answers a refusal the same way each time."""
    with pytest.raises(error):
        ToolCaller(FakeClient(result), "session-1")("save_turn", {})


def test_a_turn_in_the_history_reads_in_the_order_it_happened():
    """Agents read the history top to bottom. Listing the reply before the answer made one
    pair an answer with the next question, which the reply had already asked."""
    fields = list(TurnHistory.model_fields)
    answer, verdict_at, reply = (
        fields.index(name) for name in ("answer_text", "verdict", "interviewer_reply_after")
    )
    assert answer < verdict_at < reply


# --- Which agents get which tools ---


def settings():
    return make_settings(interview_db_agent_key="agent-key", interview_db_controller_key="c-key")


@pytest.mark.parametrize("agent", ["evaluator", "interviewer", "planner"])
def test_the_evaluator_interviewer_and_planner_get_no_tools(agent):
    assert interview_db.agent_tools(settings(), agent, "session-1") is None


def test_the_judge_gets_only_the_read_only_history_for_its_session():
    client = interview_db.agent_tools(settings(), "judge", "session-1")
    assert client._tool_filters == {"allowed": [GET_SESSION_HISTORY]}
    assert client._meta == {USER_ID_KEY: str(LOCAL_USER_ID), SESSION_ID_KEY: "session-1"}


def test_a_missing_key_is_reported_before_any_call():
    with pytest.raises(ValueError, match="INTERVIEW_DB_CONTROLLER_KEY"):
        interview_db.controller_client(make_settings())
