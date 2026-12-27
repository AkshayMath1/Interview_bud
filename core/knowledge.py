"""The app's side of the knowledge server: look a topic up in the trusted docs.

Code calls search_docs, not the planner agent: one search per interview, always the same
call, and no extra tool call for a model to get wrong. The planner then gets the passages
in its message.
"""

import logging
import uuid

from strands.tools.mcp import MCPClient

from core.settings import Settings
from mcp_servers.knowledge.contract import SEARCH_DOCS, SEARCH_PATH, SearchResult

logger = logging.getLogger(__name__)

# Passages the planner gets. Six fit five questions with room to choose, and stay near
# 2,000 tokens (mcp_servers/knowledge/encoders.py, CHUNK_TOKENS).
PLANNER_PASSAGES = 6


class KnowledgeUnavailable(Exception):
    """The knowledge server couldn't be reached or refused the call."""


def knowledge_client(settings: Settings) -> MCPClient:
    key = settings.knowledge_key.get_secret_value()
    if not key:
        raise ValueError("KNOWLEDGE_KEY is missing. Set it in .env (see .env.example).")
    return MCPClient(
        url=f"{settings.knowledge_url}{SEARCH_PATH}",
        headers={"Authorization": f"Bearer {key}"},
        application_name="interview-bud planner",
    )


def search_docs(settings: Settings, query: str, limit: int = PLANNER_PASSAGES) -> SearchResult:
    """One search, on a connection opened and closed for it."""
    try:
        with knowledge_client(settings) as client:
            result = client.call_tool_sync(
                f"search-{uuid.uuid4()}", SEARCH_DOCS, {"query": query, "limit": limit}
            )
    except ValueError:
        raise
    except Exception as error:  # Connection refused, wrong key (401), timeout...
        raise KnowledgeUnavailable(f"can't reach the knowledge server: {error}") from error
    if result["status"] != "success":
        text = " ".join(part.get("text", "") for part in result["content"]).strip()
        raise KnowledgeUnavailable(text or "search_docs failed")
    return SearchResult.model_validate(result["structuredContent"])


def grounding_for(settings: Settings, topic: str) -> SearchResult | None:
    """The passages to plan from, or None when grounding is off or the server is away.

    A missing server doesn't stop the interview: the plan is then made from the model's
    own knowledge and marked as not grounded, the same as for a topic the docs don't cover.
    """
    if settings.grounding == "off":
        return None
    try:
        return search_docs(settings, topic)
    except KnowledgeUnavailable as error:
        logger.warning("Planning without the trusted docs: %s", error)
        return None
