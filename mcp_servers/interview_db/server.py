"""The interview-db MCP server: interview records in Postgres, behind a few domain tools.

Two endpoints, each with its own key:
  /controller/mcp  the controller's code: start and save tools, and the history
  /agent/mcp       agents: the history only, read-only
A write tool doesn't exist on the agent endpoint, so no prompt can get an agent to call it.
There is no generic SQL tool: one injected sentence could then read every user's data.
"""

import hmac
import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any, TypeVar

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import Engine
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
from starlette.types import ASGIApp, Receive, Scope, Send

from mcp_servers.interview_db import records
from mcp_servers.interview_db.contract import (
    AGENT_PATH,
    CONTROLLER_PATH,
    RETRY_LATER,
    SESSION_ID_KEY,
    USER_ID_KEY,
    NewQuestion,
    NewSession,
    Saved,
    SessionEnd,
    SessionHistory,
    TurnRecord,
)

T = TypeVar("T")

logger = logging.getLogger(__name__)

# Callers: this computer (the app, tests, MCP Inspector) and, later, other containers.
ALLOWED_HOSTS = ["127.0.0.1:*", "localhost:*", "interview-db:*"]


def _caller(ctx: Context) -> tuple[uuid.UUID, uuid.UUID]:
    """The user and session the controller put in _meta. Tool arguments never carry them."""
    meta: dict[str, Any] = ctx.request_context.meta or {}
    try:
        return uuid.UUID(str(meta[USER_ID_KEY])), uuid.UUID(str(meta[SESSION_ID_KEY]))
    except (KeyError, ValueError) as error:
        raise ToolError(f"The request must carry {USER_ID_KEY} and {SESSION_ID_KEY}.") from error


def _run(ctx: Context, action: Callable[[uuid.UUID, uuid.UUID], T]) -> T:
    """Run a records function for the caller. A refusal becomes a tool error; so does a lost
    database, but marked RETRY_LATER, so the caller keeps the save and sends it again."""
    user_id, session_id = _caller(ctx)
    try:
        return action(user_id, session_id)
    except records.Refused as refusal:
        raise ToolError(str(refusal)) from refusal
    except (OperationalError, InterfaceError, PoolTimeoutError) as error:
        # Usually nothing was saved. If the connection broke during the commit, the row may be
        # there: a retry with the same idempotency key then finds it. Either way, retry is safe.
        logger.warning("The database can't be reached: %s", error)
        raise ToolError(f"{RETRY_LATER} the database can't be reached.") from error


def build_servers(engine: Engine) -> tuple[MCPServer, MCPServer]:
    """The controller's server and the agents' server, over the same database."""
    controller = MCPServer("interview-db (controller)", log_level="WARNING")
    agent = MCPServer("interview-db (agents)", log_level="WARNING")

    def get_session_history(ctx: Context) -> SessionHistory:
        """The current interview session: each main question with its rubric and its turns.
        A turn lists the candidate's answer, the verdict on it, then what the interviewer said
        next; the next turn's answer replies to that. A main question with no turns was never
        answered. Read-only."""
        return _run(ctx, lambda user, session: records.session_history(engine, user, session))

    for server in (controller, agent):
        server.tool()(get_session_history)

    @controller.tool()
    def start_session(session: NewSession, ctx: Context) -> Saved:
        """Record a new interview session. Saving the same session again changes nothing."""
        return _run(ctx, lambda user, sid: records.start_session(engine, user, sid, session))

    @controller.tool()
    def start_question(question: NewQuestion, ctx: Context) -> Saved:
        """Record the next main question, with a copy of its rubric, and close the one before."""
        return _run(ctx, lambda user, sid: records.start_question(engine, user, sid, question))

    @controller.tool()
    def save_turn(turn: TurnRecord, ctx: Context) -> Saved:
        """Record one turn and its verdict. A retry with the same idempotency key saves nothing
        new and returns the first save's row."""
        return _run(ctx, lambda user, sid: records.save_turn(engine, user, sid, turn))

    @controller.tool()
    def end_session(end: SessionEnd, ctx: Context) -> Saved:
        """Mark the session finished, left or failed. Only the first end counts."""
        return _run(ctx, lambda user, sid: records.end_session(engine, user, sid, end))

    return controller, agent


class RequireKey:
    """Lets a request through only if it carries this endpoint's key, as a bearer token."""

    def __init__(self, app: ASGIApp, key: str) -> None:
        if not key:
            raise ValueError("An endpoint key can't be empty.")
        self.app = app
        self.expected = f"Bearer {key}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            sent = dict(scope["headers"]).get(b"authorization", b"")
            # compare_digest takes the same time wherever the first wrong byte is.
            if not hmac.compare_digest(sent, self.expected):
                await JSONResponse({"error": "missing or wrong key"}, status_code=401)(
                    scope, receive, send
                )
                return
        await self.app(scope, receive, send)


def build_app(engine: Engine, controller_key: str, agent_key: str) -> Starlette:
    """Both endpoints in one web app, plus /health for Docker."""
    controller, agent = build_servers(engine)
    security = TransportSecuritySettings(
        allowed_hosts=ALLOWED_HOSTS,
        allowed_origins=[f"http://{host}" for host in ALLOWED_HOSTS],
    )
    controller_app = controller.streamable_http_app(transport_security=security)
    agent_app = agent.streamable_http_app(transport_security=security)

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        # Starlette doesn't start a mounted app's own startup code, so start both here.
        async with AsyncExitStack() as stack:
            for server in (controller, agent):
                await stack.enter_async_context(server.session_manager.run())
            yield

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    prefix = "/mcp"
    return Starlette(
        routes=[
            Route("/health", health),
            Mount(CONTROLLER_PATH.removesuffix(prefix), RequireKey(controller_app, controller_key)),
            Mount(AGENT_PATH.removesuffix(prefix), RequireKey(agent_app, agent_key)),
        ],
        lifespan=lifespan,
    )
