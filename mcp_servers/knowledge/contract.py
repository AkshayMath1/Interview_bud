"""What the knowledge server and its callers agree on: the path, the tool and its result."""

from pydantic import BaseModel, Field

SEARCH_PATH = "/search/mcp"
SEARCH_DOCS = "search_docs"

# The most passages one search returns. The planner asks for fewer (core/knowledge.py).
MAX_PASSAGES = 10


class Passage(BaseModel):
    """One chunk of a trusted page, as the planner sees it and cites it."""

    id: str = Field(description="S1, S2... in order of score: what a key point cites.")
    source: str = Field(description="The source's name in sources.yaml, e.g. python-asyncio.")
    heading: str = Field(description="The headings above the chunk, from the page title down.")
    text: str
    link: str = Field(description="Where a person can read the page: the attribution.")
    licence: str
    score: float = Field(description="The reranker's score: higher is a better match.")


class SearchResult(BaseModel):
    query: str
    grounded: bool = Field(
        description="True if the best passage scored at least min_score: the docs cover the "
        "query. False means no passages are returned, so nothing weak gets cited."
    )
    best_score: float | None = Field(description="The best passage's score, even when too low.")
    min_score: float = Field(description="The cut-off, chosen by the retrieval eval.")
    passages: list[Passage] = Field(default_factory=list)
