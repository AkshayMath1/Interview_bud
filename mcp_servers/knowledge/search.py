"""Search the trusted docs: by meaning, by keywords, both merged, then reranked.

Four methods, so the retrieval eval can show what each step adds:
  vector         nearest embeddings (cosine): finds the same meaning in other words
  keyword        Postgres full-text search: finds exact names, like "TaskGroup" or "EADDRINUSE"
  hybrid         both lists merged by reciprocal rank fusion
  hybrid_rerank  the merged list, reordered by a cross-encoder that reads query and chunk
                 together: slower, so it only sees the candidates
The server always uses hybrid_rerank; the others exist for the eval.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal, Protocol

from sqlalchemy import Engine, select, text

from db.tables import DocChunk, Document

Method = Literal["vector", "keyword", "hybrid", "hybrid_rerank"]
METHODS: tuple[Method, ...] = ("vector", "keyword", "hybrid", "hybrid_rerank")

# How many chunks each list contributes, and so how many the reranker reads. The reranker
# is the slow step (it reads every candidate with the query), and the eval shows whether a
# right chunk ranked below this is common enough to matter (recall@20 in the report).
CANDIDATES = 20

# How many entries the vector index (HNSW) looks at per search. With pgvector's default of
# 40, two big code files hid the right part for 3 of 6 test questions in doc-reader-lab; 200
# found the same top 20 as an exact search on all of them.
EF_SEARCH = 200

# Reciprocal rank fusion: a chunk scores 1 / (RRF_K + its rank) in each list, summed. 60 is
# the value from the paper that introduced it (Cormack, Clarke and Buettcher, SIGIR 2009),
# and the usual default: it keeps one list's top rank from outweighing agreement between
# both lists.
RRF_K = 60

# Words joined by OR, not AND: a question rarely uses every word that the right chunk has.
KEYWORD_SQL = text(
    """
    WITH q AS (SELECT replace(plainto_tsquery('english', :query)::text, '&', '|')::tsquery AS t)
    SELECT c.id, ts_rank_cd(c.search_vector, q.t) AS score
    FROM doc_chunks c, q
    WHERE c.search_vector @@ q.t
    ORDER BY score DESC, c.id
    LIMIT :limit
    """
)


class Encoders(Protocol):
    """The two models search needs (encoders.py); tests pass fakes."""

    def embed_query(self, query: str) -> list[float]: ...
    def rerank(self, query: str, texts: Sequence[str]) -> list[float]: ...


@dataclass(frozen=True)
class Hit:
    chunk_id: int
    source: str
    path: str
    heading: str
    text: str
    link: str
    licence: str
    score: float  # Its method's own score: cosine, keyword rank, fusion, or reranker.


def search(engine: Engine, encoders: Encoders, query: str, method: Method, limit: int) -> list[Hit]:
    """The best `limit` chunks for the query, best first."""
    with engine.connect() as connection:
        if method == "keyword":
            ranked = _keyword(connection, query, max(limit, CANDIDATES))
        else:
            vector = _vector(connection, encoders.embed_query(query), max(limit, CANDIDATES))
            if method == "vector":
                ranked = vector
            else:
                ranked = fuse([vector, _keyword(connection, query, CANDIDATES)])[:CANDIDATES]
        hits = _hits(connection, ranked)
    if method == "hybrid_rerank" and hits:
        scores = encoders.rerank(query, [hit.text for hit in hits])
        hits = sorted(
            (replace(hit, score=s) for hit, s in zip(hits, scores, strict=True)),
            key=lambda hit: -hit.score,
        )
    return hits[:limit]


def fuse(lists: Sequence[Sequence[tuple[int, float]]]) -> list[tuple[int, float]]:
    """Reciprocal rank fusion of ranked (chunk id, score) lists. Only ranks count, so
    scores on different scales (cosine, keyword rank) can be merged."""
    fused: dict[int, float] = {}
    for ranked in lists:
        for rank, (chunk_id, _) in enumerate(ranked, 1):
            fused[chunk_id] = fused.get(chunk_id, 0.0) + 1 / (RRF_K + rank)
    return sorted(fused.items(), key=lambda item: (-item[1], item[0]))


def widen_vector_search(connection) -> None:
    """For this transaction only."""
    connection.execute(text(f"SET LOCAL hnsw.ef_search = {EF_SEARCH}"))


def _vector(connection, embedding: list[float], limit: int) -> list[tuple[int, float]]:
    widen_vector_search(connection)
    distance = DocChunk.embedding.cosine_distance(embedding)
    rows = connection.execute(
        select(DocChunk.id, (1 - distance).label("score")).order_by(distance).limit(limit)
    )
    return [(row.id, float(row.score)) for row in rows]


def _keyword(connection, query: str, limit: int) -> list[tuple[int, float]]:
    rows = connection.execute(KEYWORD_SQL, {"query": query, "limit": limit})
    return [(row.id, float(row.score)) for row in rows]


def _hits(connection, ranked: list[tuple[int, float]]) -> list[Hit]:
    if not ranked:
        return []
    rows = connection.execute(
        select(
            DocChunk.id,
            DocChunk.heading,
            DocChunk.text,
            Document.source,
            Document.path,
            Document.link,
            Document.licence,
        )
        .join(Document, DocChunk.document_id == Document.id)
        .where(DocChunk.id.in_([chunk_id for chunk_id, _ in ranked]))
    )
    found = {row.id: row for row in rows}
    return [
        Hit(
            chunk_id=chunk_id,
            source=found[chunk_id].source,
            path=found[chunk_id].path,
            heading=found[chunk_id].heading,
            text=found[chunk_id].text,
            link=found[chunk_id].link,
            licence=found[chunk_id].licence,
            score=score,
        )
        for chunk_id, score in ranked
    ]
