"""Contract tests for the running interview-db server, over HTTP, through the app's own client.

tests/integration test every tool in detail inside Docker. These check the deployed server:
its keys, its two endpoints, and one save and read-back. Skipped by default. Run them with:
  docker compose up -d
  uv run python -m pytest -m interview_db
They make test sessions for the local user, with the topic "contract test".
"""

import uuid
from datetime import UTC, datetime

import httpx
import pytest
from strands.tools.mcp import MCPClient

from core import interview_db
from core.controller.saving import SavedInterview
from core.settings import get_settings
from mcp_servers.interview_db.contract import (
    AGENT_PATH,
    AGENT_TOOLS,
    CONTROLLER_PATH,
    CONTROLLER_TOOLS,
    GET_SESSION_HISTORY,
    SAVE_TURN,
    TurnRecord,
)

pytestmark = pytest.mark.interview_db


@pytest.fixture(scope="module")
def controller():
    client = interview_db.controller_client(get_settings()).start()
    yield client
    client.stop(None, None, None)


def tool_names(client: MCPClient) -> set[str]:
    return {tool.tool_name for tool in client.list_tools_sync()}


@pytest.mark.parametrize(
    ("path", "key"),
    [(CONTROLLER_PATH, None), (CONTROLLER_PATH, "wrong"), (AGENT_PATH, None)],
)
def test_a_request_without_the_right_key_is_turned_away(path, key):
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    response = httpx.post(f"{get_settings().interview_db_url}{path}", headers=headers, json={})
    assert response.status_code == 401


def test_each_endpoint_offers_only_its_tools(controller):
    agent = interview_db.reader_client(get_settings()).start()
    try:
        assert tool_names(controller) == set(CONTROLLER_TOOLS)
        assert tool_names(agent) == set(AGENT_TOOLS)
    finally:
        agent.stop(None, None, None)


def test_a_judges_tools_are_filtered_to_its_row():
    judge = interview_db.agent_tools(get_settings(), "judge", str(uuid.uuid4()))
    with judge:
        assert tool_names(judge) == {GET_SESSION_HISTORY}


def test_a_session_saved_twice_reads_back_once(controller):
    session_id = str(uuid.uuid4())
    call = interview_db.ToolCaller(controller, session_id)
    store = SavedInterview(call)
    store.start("contract test", "mid", {"planner": "test"}, seconds=60)
    assert store.close(wait_seconds=10) == 0
    turn = TurnRecord(
        idempotency_key=uuid.uuid4(),
        position=1,
        number=0,
        move="open",
        rule="start",
        interviewer_text="Hello.",
        guard="pass",
        said_at=datetime.now(UTC),
    )
    call(
        "start_question",
        {
            "question": {
                "position": 1,
                "text": "Why cache?",
                "rubric": {},
                "started_at": datetime.now(UTC).isoformat(),
            }
        },
    )
    arguments = {"turn": turn.model_dump(mode="json")}

    first = call(SAVE_TURN, arguments)
    retry = call(SAVE_TURN, arguments)  # As if the first answer had been lost on the way back.

    assert (first["created"], retry["created"], retry["id"]) == (True, False, first["id"])
    history = call(GET_SESSION_HISTORY, {})
    assert [turn["number"] for turn in history["questions"][0]["turns"]] == [0]


def test_someone_elses_session_cannot_be_read(controller):
    with pytest.raises(interview_db.SaveRefused, match="No such session"):
        interview_db.ToolCaller(controller, str(uuid.uuid4()))(GET_SESSION_HISTORY, {})
