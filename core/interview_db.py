"""The app's side of the interview-db MCP server: one client for the controller's code, and
filtered, read-only clients for agents.

The user and session go in each request's _meta, which the server reads to check ownership.
A model writes only a tool's arguments, so it can't ask for another session.
"""

import uuid
from typing import Any

from opentelemetry import trace
from strands.tools.mcp import MCPClient

from core.settings import Settings
from mcp_servers.interview_db.contract import (
    AGENT_PATH,
    CONTROLLER_PATH,
    GET_SESSION_HISTORY,
    LOCAL_USER_ID,
    RETRY_LATER,
    SESSION_ID_KEY,
    USER_ID_KEY,
)

# Each agent's row in the plan's tool table. An agent not listed gets no tools: the
# evaluator and interviewer never do, which keeps them fast and gives injected text nothing
# to call. The planner's find_questions arrives with the question bank.
TOOLS_BY_AGENT: dict[str, tuple[str, ...]] = {
    "judge": (GET_SESSION_HISTORY,),
    "curator": (GET_SESSION_HISTORY,),
}

tracer = trace.get_tracer("interview-bud")


class DatabaseUnavailable(Exception):
    """The server couldn't be reached, or it couldn't reach the database (RETRY_LATER).
    Safe to retry: every save is idempotent."""


class SaveRefused(Exception):
    """The server answered and turned the call down. Retrying would get the same answer."""


def who(session_id: str, user_id: uuid.UUID = LOCAL_USER_ID) -> dict[str, str]:
    """The _meta that says whose session a call is for. Login will supply the user later."""
    return {USER_ID_KEY: str(user_id), SESSION_ID_KEY: session_id}


def _key(secret: str, name: str) -> dict[str, str]:
    if not secret:
        raise ValueError(f"{name} is missing. Set it in .env (see .env.example).")
    return {"Authorization": f"Bearer {secret}"}


def controller_client(settings: Settings) -> MCPClient:
    """The controller's connection. Start it with .start() and stop it with .stop()."""
    return MCPClient(
        url=f"{settings.interview_db_url}{CONTROLLER_PATH}",
        headers=_key(
            settings.interview_db_controller_key.get_secret_value(), "INTERVIEW_DB_CONTROLLER_KEY"
        ),
        # If the server restarts, reconnect and send the call once more. Safe only because
        # every tool here gives the same result when a call is repeated.
        auto_reconnect=True,
        application_name="interview-bud controller",
    )


def reader_client(settings: Settings) -> MCPClient:
    """A read-only connection for code, on the agents' endpoint: it has no write tools."""
    return _agent_endpoint(settings, application_name="interview-bud reader")


def agent_tools(settings: Settings, agent: str, session_id: str) -> MCPClient | None:
    """Tools for one agent, on one session: only its row of TOOLS_BY_AGENT, read-only.

    Pass the result to Agent(tools=[...]). None means the agent gets no tools.
    """
    allowed = TOOLS_BY_AGENT.get(agent, ())
    if not allowed:
        return None
    return _agent_endpoint(
        settings,
        tool_filters={"allowed": list(allowed)},
        meta=who(session_id),  # Sent with every call the model makes; the model never sees it.
        application_name=f"interview-bud {agent}",
    )


def _agent_endpoint(settings: Settings, **options: Any) -> MCPClient:
    return MCPClient(
        url=f"{settings.interview_db_url}{AGENT_PATH}",
        headers=_key(settings.interview_db_agent_key.get_secret_value(), "INTERVIEW_DB_AGENT_KEY"),
        **options,
    )


class ToolCaller:
    """Calls interview-db tools from code, for one session, and returns their structured result."""

    def __init__(self, client: MCPClient, session_id: str) -> None:
        self.client = client
        self.meta = who(session_id)

    def __call__(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        # The client adds this span's trace ID to _meta, so the server's spans join this trace.
        with tracer.start_as_current_span(f"mcp.{tool}") as span:
            result = self.client.call_tool_sync(
                f"{tool}-{uuid.uuid4()}", tool, arguments, meta=self.meta
            )
            if result["status"] == "success":
                return result.get("structuredContent") or {}
            message = " ".join(part.get("text", "") for part in result["content"]).strip()
            span.set_attribute("error", message)
            # The tool ran and said no, unless it said the database is away for now.
            if result.get("isError") and RETRY_LATER not in message:
                raise SaveRefused(message)
            raise DatabaseUnavailable(message)
