"""The knowledge MCP server, with two doors, each with its own key and database login.

/search/mcp: one read-only tool, search_docs, over the trusted docs (step 6a). It logs in as
knowledge_reader, which can read the docs tables and nothing else.

/uploads/mcp (step 6b): the candidate's own files, saved, listed, deleted and searched. It
logs in as uploads_app, which can read and write the uploads tables and nothing else. The
user comes from each request's _meta, as for interview-db.

Like interview-db, there is no generic SQL tool.
"""

import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any, TypeVar

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field
from sqlalchemy import Engine
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from mcp_servers.interview_db.contract import RETRY_LATER, USER_ID_KEY
from mcp_servers.interview_db.server import RequireKey
from mcp_servers.knowledge import uploads
from mcp_servers.knowledge.contract import MAX_PASSAGES, SEARCH_PATH, Passage, SearchResult
from mcp_servers.knowledge.search import Encoders, Hit, search
from mcp_servers.knowledge.uploads_contract import (
    MAX_PARTS,
    UPLOADS_PATH,
    DocPart,
    NewUpload,
    PartsResult,
    Profiles,
    SaveResult,
    StoredUpload,
)

logger = logging.getLogger(__name__)
T = TypeVar("T")

ALLOWED_HOSTS = ["127.0.0.1:*", "localhost:*", "knowledge:*"]

# The reranker score below which the docs are taken not to cover a query. Chosen by the
# retrieval eval on its 35 dev questions (evals/reports/2026-12-27/retrieval.md): halfway
# between the best-scoring question the docs can't answer (-3.82) and the next answerable
# one above it (-1.12). The reranker's scores are raw logits, so they can be negative.
MIN_SCORE = -2.47

# At most this many passages from one page, so one long page can't fill every slot and
# the planner sees more than one corner of the topic.
PER_PAGE = 2


def pick(hits: list[Hit], limit: int) -> list[Hit]:
    """The best hits, at most PER_PAGE from any one page."""
    chosen: list[Hit] = []
    per_page: dict[str, int] = {}
    for hit in hits:
        if per_page.get(hit.link, 0) < PER_PAGE:
            chosen.append(hit)
            per_page[hit.link] = per_page.get(hit.link, 0) + 1
        if len(chosen) == limit:
            break
    return chosen


def find(engine: Engine, encoders: Encoders, query: str, limit: int) -> SearchResult:
    hits = search(engine, encoders, query, "hybrid_rerank", MAX_PASSAGES * PER_PAGE)
    best = hits[0].score if hits else None
    # Each passage must pass the cut-off on its own: one good match doesn't vouch for the rest.
    hits = [hit for hit in hits if hit.score >= MIN_SCORE]
    grounded = bool(hits)
    passages = [
        Passage(
            id=f"S{n}",
            source=hit.source,
            heading=hit.heading,
            text=hit.text,
            link=hit.link,
            licence=hit.licence,
            score=round(hit.score, 3),
        )
        for n, hit in enumerate(pick(hits, limit), 1)
    ]
    return SearchResult(
        query=query, grounded=grounded, best_score=best, min_score=MIN_SCORE, passages=passages
    )


def build_server(engine: Engine, encoders: Encoders) -> MCPServer:
    server = MCPServer("knowledge", log_level="WARNING")

    @server.tool()
    def search_docs(
        query: str = Field(min_length=1, max_length=500),
        limit: int = Field(default=6, ge=1, le=MAX_PASSAGES),
    ) -> SearchResult:
        """Search the trusted docs (Python asyncio, Kubernetes, scikit-learn, transformers,
        FastAPI, Zephyr, Yosys) for passages about the query, best first, each with its link
        and licence. If none is a good enough match, grounded is false and no passages are
        returned. Read-only."""
        return find(engine, encoders, query, limit)

    return server


# --- The uploads door (step 6b) ---

# At most this many parts from one file, so one long file can't fill every slot.
PER_FILE = 2


def find_parts(
    engine: Engine, encoders: uploads.PartEncoders, user_id: uuid.UUID, query: str, limit: int
) -> PartsResult:
    """The user's document parts about the query, best first, each passing the cut-off.

    The cut-off is the trusted docs' (MIN_SCORE): the same reranker scores both. It was
    chosen on public docs, not on anyone's own files, so it is a starting point; the planner
    is also told to use a part only where it fits the topic.
    """
    hits = uploads.search_parts(engine, encoders, user_id, query, MAX_PARTS * PER_FILE)
    best = hits[0].score if hits else None
    chosen: list[uploads.PartHit] = []
    per_file: dict[str, int] = {}
    for hit in hits:
        if hit.score < MIN_SCORE or per_file.get(hit.file_name, 0) >= PER_FILE:
            continue
        chosen.append(hit)
        per_file[hit.file_name] = per_file.get(hit.file_name, 0) + 1
        if len(chosen) == limit:
            break
    parts = [
        DocPart(
            id=f"D{n}",
            file_name=hit.file_name,
            part_type=hit.part_type,
            heading=hit.heading,
            page=hit.page,
            origin=hit.origin,
            text=hit.text,
            score=round(hit.score, 3),
        )
        for n, hit in enumerate(chosen, 1)
    ]
    return PartsResult(query=query, best_score=best, min_score=MIN_SCORE, parts=parts)


def _user(ctx: Context) -> uuid.UUID:
    """The user the app put in _meta. Tool arguments never carry it."""
    meta: dict[str, Any] = ctx.request_context.meta or {}
    try:
        return uuid.UUID(str(meta[USER_ID_KEY]))
    except (KeyError, ValueError) as error:
        raise ToolError(f"The request must carry {USER_ID_KEY}.") from error


def _for_user(ctx: Context, action: Callable[[uuid.UUID], T]) -> T:
    """Run a storage function for the caller. A lost database becomes a tool error marked
    RETRY_LATER, as in interview-db."""
    user_id = _user(ctx)
    try:
        return action(user_id)
    except (OperationalError, InterfaceError, PoolTimeoutError) as error:
        logger.warning("The database can't be reached: %s", error)
        raise ToolError(f"{RETRY_LATER} the database can't be reached.") from error


def build_uploads_server(engine: Engine, encoders: uploads.PartEncoders) -> MCPServer:
    server = MCPServer("knowledge (uploads)", log_level="WARNING")

    @server.tool()
    def list_uploads(ctx: Context) -> list[StoredUpload]:
        """The candidate's stored files: kind, name, content hash, and how many parts."""
        return _for_user(ctx, lambda user: uploads.list_uploads(engine, user))

    @server.tool()
    def save_upload(upload: NewUpload, ctx: Context) -> SaveResult:
        """Store one file: split its parts to fit, embed them, and replace the same file's
        old copy. A résumé also replaces the old résumé: there is one per candidate."""
        return _for_user(ctx, lambda user: uploads.save_upload(engine, encoders, user, upload))

    @server.tool()
    def delete_upload(upload_id: int, ctx: Context) -> bool:
        """Remove one of the candidate's files and its parts. False if there is no such file."""
        return _for_user(ctx, lambda user: uploads.delete_upload(engine, user, upload_id))

    @server.tool()
    def get_profiles(ctx: Context) -> Profiles:
        """The résumé's profile and the newest job description's, where they exist."""
        return _for_user(ctx, lambda user: uploads.profiles(engine, user))

    @server.tool()
    def search_uploads(
        ctx: Context,
        query: str = Field(min_length=1, max_length=500),
        limit: int = Field(default=6, ge=1, le=MAX_PARTS),
    ) -> PartsResult:
        """Search the candidate's documents for parts about the query, best first."""
        return _for_user(ctx, lambda user: find_parts(engine, encoders, user, query, limit))

    return server


def build_app(
    engine: Engine,
    encoders: Encoders,
    key: str,
    uploads_engine: Engine | None = None,
    uploads_key: str = "",
) -> Starlette:
    """The search door, and the uploads door when its engine is given, plus /health."""
    security = TransportSecuritySettings(
        allowed_hosts=ALLOWED_HOSTS,
        allowed_origins=[f"http://{host}" for host in ALLOWED_HOSTS],
    )
    doors = [(SEARCH_PATH, build_server(engine, encoders), key)]
    if uploads_engine is not None:
        if not uploads_key:
            raise ValueError("UPLOADS_KEY is missing. Set it in .env (see .env.example).")
        doors.append((UPLOADS_PATH, build_uploads_server(uploads_engine, encoders), uploads_key))

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        # Starlette doesn't start a mounted app's own startup code, so start each door's here.
        async with AsyncExitStack() as stack:
            for _path, server, _key in doors:
                await stack.enter_async_context(server.session_manager.run())
            yield

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    routes: list[Route | Mount] = [Route("/health", health)]
    for path, server, door_key in doors:
        app = server.streamable_http_app(transport_security=security)
        routes.append(Mount(path.removesuffix("/mcp"), RequireKey(app, door_key)))
    return Starlette(routes=routes, lifespan=lifespan)
