"""The knowledge MCP server: one read-only tool, search_docs, over the trusted docs.

It logs in as knowledge_reader, which can read the docs tables and nothing else, and it
needs its own key. Like interview-db, there is no generic SQL tool.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field
from sqlalchemy import Engine
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from mcp_servers.interview_db.server import RequireKey
from mcp_servers.knowledge.contract import MAX_PASSAGES, SEARCH_PATH, Passage, SearchResult
from mcp_servers.knowledge.search import Encoders, Hit, search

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


def build_app(engine: Engine, encoders: Encoders, key: str) -> Starlette:
    server = build_server(engine, encoders)
    security = TransportSecuritySettings(
        allowed_hosts=ALLOWED_HOSTS,
        allowed_origins=[f"http://{host}" for host in ALLOWED_HOSTS],
    )
    app = server.streamable_http_app(transport_security=security)

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        async with server.session_manager.run():  # Starlette doesn't start a mounted app's.
            yield

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    return Starlette(
        routes=[
            Route("/health", health),
            Mount(SEARCH_PATH.removesuffix("/mcp"), RequireKey(app, key)),
        ],
        lifespan=lifespan,
    )
