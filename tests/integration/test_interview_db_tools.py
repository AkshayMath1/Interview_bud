"""Contract tests for every interview-db tool, on a real Postgres, through a real MCP client.

The client talks to the server in-process here (no HTTP), so these test the tools and the
database. The keys and the HTTP endpoints are tested at the end, with Starlette's test client.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from mcp import Client
from opentelemetry import propagate, trace
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import ProgrammingError
from starlette.testclient import TestClient

from mcp_servers.interview_db.contract import (
    AGENT_TOOLS,
    CONTROLLER_TOOLS,
    LOCAL_USER_ID,
    RETRY_LATER,
    SESSION_ID_KEY,
    USER_ID_KEY,
)
from mcp_servers.interview_db.server import build_app, build_servers

NOW = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
RUBRIC = {"question": "Why cache?", "key_points": [{"text": "Reads get faster."}]}


def who(session_id: uuid.UUID, user_id: uuid.UUID = LOCAL_USER_ID) -> dict[str, str]:
    return {USER_ID_KEY: str(user_id), SESSION_ID_KEY: str(session_id)}


def new_session() -> dict[str, Any]:
    return {
        "topic": "Redis caching",
        "level": "mid",
        "deadline_at": (NOW + timedelta(minutes=30)).isoformat(),
        "prompt_versions": {"planner": "planner_v2"},
    }


def new_question(position: int, minute: int = 0) -> dict[str, Any]:
    started = NOW + timedelta(minutes=minute)
    return {
        "position": position,
        "text": f"Question {position}",
        "rubric": RUBRIC,
        "started_at": started.isoformat(),
    }


def new_turn(number: int, key: uuid.UUID | None = None, position: int = 1) -> dict[str, Any]:
    return {
        "idempotency_key": str(key or uuid.uuid4()),
        "position": position,
        "number": number,
        "move": "probe",
        "rule": "partial",
        "interviewer_text": "What happens when the key expires?",
        "guard": "pass",
        "answer_text": "It is read from the database again.",
        "said_at": NOW.isoformat(),
        "verdict": {
            "answer_type": "partial",
            "points_covered": [{"point": 1, "quote": "read from the database"}],
            "support_level": {"1": "unaided"},
            "confidence": 0.8,
            "latency_ms": 900,
        },
    }


@pytest.fixture
def servers(engine: Engine):
    return build_servers(engine)


@asynccontextmanager
async def clients(servers) -> AsyncIterator[tuple[Client, Client]]:
    """Open inside each test: a client opened in a fixture is closed in another task."""
    async with Client(servers[0]) as controller, Client(servers[1]) as agent:
        yield controller, agent


async def call(client: Client, tool: str, meta: dict[str, str], **arguments: Any):
    return await client.call_tool(tool, arguments, meta=meta)


async def started(controller: Client, questions: int = 1) -> uuid.UUID:
    """A new session with its first questions, ready for turns."""
    session_id = uuid.uuid4()
    await call(controller, "start_session", who(session_id), session=new_session())
    for position in range(1, questions + 1):
        await call(controller, "start_question", who(session_id), question=new_question(position))
    return session_id


def count(owner: Engine, sql: str, **params: Any) -> int:
    with owner.connect() as connection:
        return connection.execute(text(sql), params).scalar_one()


# --- Which tools each endpoint has ---


async def test_controller_has_every_tool_and_agents_only_read(servers):
    async with clients(servers) as (controller, agent):
        controller_tools = {tool.name for tool in (await controller.list_tools()).tools}
        agent_tools = {tool.name for tool in (await agent.list_tools()).tools}
        assert controller_tools == set(CONTROLLER_TOOLS)
        assert agent_tools == set(AGENT_TOOLS) == {"get_session_history"}


async def test_no_tool_takes_a_user_or_session_id_argument(servers):
    """Who is asking comes from _meta, so a model can never pass someone else's id."""
    async with clients(servers) as (controller, agent):
        for tool in (await controller.list_tools()).tools:
            schema = str(tool.input_schema)
            assert "user_id" not in schema and "session_id" not in schema


async def test_an_agent_cannot_call_a_write_tool(servers):
    async with clients(servers) as (controller, agent):
        session_id = await started(controller)
        result = await call(agent, "save_turn", who(session_id), turn=new_turn(1))
        assert result.is_error


# --- start_session ---


async def test_start_session_twice_makes_one_session(servers, owner):
    async with clients(servers) as (controller, agent):
        session_id = uuid.uuid4()
        first = await call(controller, "start_session", who(session_id), session=new_session())
        again = await call(controller, "start_session", who(session_id), session=new_session())
        assert first.structured_content["created"] is True
        assert again.structured_content["created"] is False
        assert count(owner, "SELECT count(*) FROM sessions WHERE id = :id", id=session_id) == 1


async def test_a_call_without_who_is_asking_is_refused(servers):
    async with clients(servers) as (controller, agent):
        result = await controller.call_tool("start_session", {"session": new_session()})
        assert result.is_error
        assert USER_ID_KEY in result.content[0].text


async def test_bad_arguments_are_refused(servers):
    async with clients(servers) as (controller, agent):
        bad = {**new_session(), "level": "expert"}
        result = await call(controller, "start_session", who(uuid.uuid4()), session=bad)
        assert result.is_error


# --- Ownership ---


async def test_another_users_session_looks_like_no_session(servers, other_user):
    async with clients(servers) as (controller, agent):
        session_id = await started(controller)
        for client in (controller, agent):
            result = await call(client, "get_session_history", who(session_id, other_user))
            assert result.is_error
            assert result.content[0].text.endswith("No such session.")
        taken = await call(controller, "save_turn", who(session_id, other_user), turn=new_turn(1))
        assert taken.is_error


# --- start_question ---


async def test_starting_a_question_closes_the_one_before(servers, owner):
    async with clients(servers) as (controller, agent):
        session_id = await started(controller)
        await call(
            controller, "start_question", who(session_id), question=new_question(2, minute=7)
        )
        ended = count(
            owner,
            "SELECT count(*) FROM main_questions WHERE session_id = :id AND position = 1 "
            "AND ended_at = :at",
            id=session_id,
            at=NOW + timedelta(minutes=7),
        )
        assert ended == 1


async def test_the_same_position_with_other_text_is_refused(servers):
    async with clients(servers) as (controller, agent):
        session_id = await started(controller)
        other = {**new_question(1), "text": "A different question"}
        result = await call(controller, "start_question", who(session_id), question=other)
        assert result.is_error


# --- save_turn: idempotency ---


async def test_saving_the_same_turn_twice_stores_one_row(servers, owner):
    async with clients(servers) as (controller, agent):
        session_id = await started(controller)
        turn = new_turn(1)
        first = await call(controller, "save_turn", who(session_id), turn=turn)
        retry = await call(controller, "save_turn", who(session_id), turn=turn)
        assert first.structured_content["created"] is True
        assert retry.structured_content == {**first.structured_content, "created": False}
        turn_id = int(first.structured_content["id"])
        assert count(owner, "SELECT count(*) FROM turns WHERE id = :id", id=turn_id) == 1
        assert count(owner, "SELECT count(*) FROM verdicts WHERE turn_id = :id", id=turn_id) == 1


async def test_the_same_turn_number_under_a_new_key_is_refused(servers, owner):
    async with clients(servers) as (controller, agent):
        session_id = await started(controller)
        await call(controller, "save_turn", who(session_id), turn=new_turn(1))
        second = await call(controller, "save_turn", who(session_id), turn=new_turn(1))
        assert second.is_error
        assert second.content[0].text.endswith("Turn 1 is already saved.")


async def test_a_key_reused_for_a_different_turn_is_refused(servers):
    async with clients(servers) as (controller, agent):
        session_id = await started(controller)
        key = uuid.uuid4()
        await call(controller, "save_turn", who(session_id), turn=new_turn(1, key))
        reused = await call(controller, "save_turn", who(session_id), turn=new_turn(2, key))
        assert reused.is_error


async def test_a_turn_and_its_verdict_are_saved_together_or_not_at_all(servers, owner):
    async with clients(servers) as (controller, agent):
        session_id = await started(controller)
        turn = new_turn(1)
        turn["verdict"]["confidence"] = 2  # Invalid, so the whole call is refused.
        result = await call(controller, "save_turn", who(session_id), turn=turn)
        assert result.is_error
        saved = count(
            owner,
            "SELECT count(*) FROM turns WHERE idempotency_key = :k",
            k=turn["idempotency_key"],
        )
        assert saved == 0


async def test_a_turn_for_a_question_not_started_is_refused(servers):
    async with clients(servers) as (controller, agent):
        session_id = await started(controller)
        result = await call(controller, "save_turn", who(session_id), turn=new_turn(1, position=2))
        assert result.is_error


# --- end_session ---


async def test_after_the_end_nothing_new_is_saved_but_retries_still_answer(servers):
    async with clients(servers) as (controller, agent):
        session_id = await started(controller)
        turn = new_turn(1)
        await call(controller, "save_turn", who(session_id), turn=turn)
        end = {"state": "finished", "reason": "all questions asked", "ended_at": NOW.isoformat()}
        first = await call(controller, "end_session", who(session_id), end=end)
        again = await call(controller, "end_session", who(session_id), end={**end, "state": "left"})
        assert (first.structured_content["created"], again.structured_content["created"]) == (
            True,
            False,
        )
        retry = await call(controller, "save_turn", who(session_id), turn=turn)
        assert retry.structured_content["created"] is False
        late = await call(controller, "save_turn", who(session_id), turn=new_turn(2))
        assert late.is_error and late.content[0].text.endswith("The session has ended.")


# --- get_session_history ---


async def test_history_returns_the_interview_in_order(servers):
    async with clients(servers) as (controller, agent):
        session_id = await started(controller)
        opening = {**new_turn(0), "answer_text": None, "verdict": None, "move": "open"}
        await call(controller, "save_turn", who(session_id), turn=opening)
        await call(controller, "save_turn", who(session_id), turn=new_turn(1))
        result = await call(agent, "get_session_history", who(session_id))
        history = result.structured_content
        assert history["state"] == "active"
        (question,) = history["questions"]
        assert question["rubric"] == RUBRIC
        assert [t["number"] for t in question["turns"]] == [0, 1]
        assert question["turns"][0]["verdict"] is None
        assert question["turns"][1]["verdict"]["answer_type"] == "partial"
        # What an agent reads, top to bottom: the answer, its verdict, then the reply after it.
        keys = list(question["turns"][1])
        assert keys.index("answer_text") < keys.index("verdict")
        assert keys.index("verdict") < keys.index("interviewer_reply_after")


# --- When the database itself is away ---


async def test_an_unreachable_database_answers_retry_later():
    """The server is up but can't reach Postgres. A plain error would look like a refusal,
    which the app drops; RETRY_LATER makes the app keep the save and send it again."""
    nowhere = create_engine(
        "postgresql+psycopg://nobody:nothing@127.0.0.1:1/none", connect_args={"connect_timeout": 2}
    )
    controller, _ = build_servers(nowhere)
    async with Client(controller) as client:
        result = await call(client, "start_session", who(uuid.uuid4()), session=new_session())
    nowhere.dispose()
    assert result.is_error
    assert RETRY_LATER in result.content[0].text


# --- Tracing ---


async def test_the_trace_continues_from_the_caller_to_the_insert(servers, spans):
    async with clients(servers) as (controller, agent):
        session_id = await started(controller)
        spans.clear()
        with trace.get_tracer("test").start_as_current_span("mcp.save_turn") as caller:
            meta = who(session_id)
            propagate.inject(meta)  # What the app's MCP client adds to _meta.
            await controller.call_tool("save_turn", {"turn": new_turn(1)}, meta=meta)
        finished = {span.name: span for span in spans.get_finished_spans()}
        tool_span, insert_span = finished["tools/call save_turn"], finished["postgres insert turns"]
        trace_id = caller.get_span_context().trace_id
        assert tool_span.context.trace_id == insert_span.context.trace_id == trace_id
        assert tool_span.parent.span_id == caller.get_span_context().span_id


# --- The server's database login ---


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM turns",
        "UPDATE turns SET answer_text = ''",
        "SELECT * FROM users",
        "DROP TABLE verdicts",
    ],
)
def test_the_servers_login_can_only_do_what_the_tools_need(engine, sql):
    with pytest.raises(ProgrammingError, match="permission denied|must be owner"):
        with engine.begin() as connection:
            connection.execute(text(sql))


def test_the_tables_match_the_migrations(migrated):
    """Fails if a table class changed without a migration for it."""
    command.check(Config("alembic.ini"))


# --- HTTP: the keys ---


@pytest.fixture
def http(engine):
    with TestClient(build_app(engine, "controller-key", "agent-key")) as client:
        yield client


def initialize(http: TestClient, path: str, key: str | None):
    headers = {"Accept": "application/json, text/event-stream"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return http.post(path, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "ping"})


@pytest.mark.parametrize(
    ("path", "key"),
    [
        ("/controller/mcp", None),
        ("/controller/mcp", "wrong"),
        ("/controller/mcp", "agent-key"),  # The agents' key can't reach the write tools.
        ("/agent/mcp", "controller-key"),
    ],
)
def test_a_missing_or_wrong_key_is_turned_away(http, path, key):
    assert initialize(http, path, key).status_code == 401


def test_the_right_key_gets_through(http):
    assert initialize(http, "/controller/mcp", "controller-key").status_code != 401
    assert initialize(http, "/agent/mcp", "agent-key").status_code != 401


def test_health_needs_no_key(http):
    assert http.get("/health").json() == {"status": "ok"}
