"""The candidate's files in Postgres: save, list, delete, read profiles, and search parts.

Every function takes the user it works for, and every query filters by that user, so one
user's files never show up in another's interview. The uploads door (server.py) passes the
user from the request's _meta.
"""

import re
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Protocol

from sqlalchemy import Engine, delete, func, select, text

from db.tables import Upload, UploadPart
from mcp_servers.knowledge.encoders import CHUNK_TOKENS
from mcp_servers.knowledge.search import CANDIDATES, fuse, widen_vector_search
from mcp_servers.knowledge.splitting import Section, chunks_of, cut_to_fit
from mcp_servers.knowledge.uploads_contract import (
    NewPart,
    NewUpload,
    Profiles,
    SaveResult,
    StoredProfile,
    StoredUpload,
)


class PartEncoders(Protocol):
    """The models saving and searching need (encoders.py); tests pass fakes."""

    def count_tokens(self, text: str) -> int: ...
    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]: ...
    def embed_query(self, query: str) -> list[float]: ...
    def rerank(self, query: str, texts: Sequence[str]) -> list[float]: ...


@dataclass(frozen=True)
class Piece:
    part_type: str
    heading: str
    text: str
    page: int | None
    origin: str | None


# --- Splitting parts to fit the embedder ---

TABLE_SEPARATOR = re.compile(r"^\|?\s*:?-{3,}")
TABLE_RULE = re.compile(r"^\s*\|?(\s*:?-{3,}:?\s*\|)*\s*(:?-{3,}:?)?\s*$")  # That whole line.


def compact_table(table: str) -> str:
    """The table without the padding that lines its columns up. bge-small counts every dash
    as a token: under one wide cell, the |---| line alone filled all 512 it reads, and the
    rows after it were never embedded."""
    lines = table.splitlines()
    for i, line in enumerate(lines):
        if not line.lstrip().startswith("|"):
            continue  # A caption.
        if i and TABLE_RULE.match(line):
            line = re.sub(r"-{3,}", "---", line)
        lines[i] = re.sub(r" {2,}", " ", line)
    return "\n".join(lines)


def table_pieces(heading: str, table: str, count: Callable[[str], int], limit: int) -> list[str]:
    """A table cut between rows, each piece with the table's header row again, so a piece
    from the middle still says what its columns mean. A row too long for one piece is cut
    between words."""
    head = heading + "\n"
    table = compact_table(table)
    if count(head + table) <= limit:
        return [head + table]
    lines = table.splitlines()
    start = next(
        (i for i in range(len(lines) - 1) if TABLE_SEPARATOR.match(lines[i + 1].strip())), None
    )
    if start is None:  # Not a Markdown table after all: cut it like text.
        return [c.text for c in chunks_of([Section((heading,), table)], count, limit)]
    header = "\n".join(lines[: start + 2])  # A caption, if any, the header and the |---| line.
    pieces: list[str] = []
    rows: list[str] = []
    room = limit - count(head + header)
    for row in lines[start + 2 :]:
        if room > 0 and count(head + header + "\n" + row) > limit:  # Too long on its own.
            if rows:
                pieces.append(head + header + "\n" + "\n".join(rows))
                rows = []
            pieces += [head + header + "\n" + part for part in cut_to_fit(row, count, room)]
            continue
        if rows and count(head + header + "\n" + "\n".join([*rows, row])) > limit:
            pieces.append(head + header + "\n" + "\n".join(rows))
            rows = []
        rows.append(row)
    if rows:
        pieces.append(head + header + "\n" + "\n".join(rows))
    return pieces


def pieces_of(parts: Sequence[NewPart], file_name: str, count: Callable[[str], int]) -> list[Piece]:
    """Each part as one or more pieces of at most CHUNK_TOKENS, its heading on top."""
    pieces: list[Piece] = []
    for part in parts:
        headings = tuple(part.headings) or (file_name,)
        heading = " > ".join(headings)
        if part.part_type == "table":
            texts = table_pieces(heading, part.text, count, CHUNK_TOKENS)
        else:
            texts = [c.text for c in chunks_of([Section(headings, part.text)], count, CHUNK_TOKENS)]
        pieces += [Piece(part.part_type, heading, t, part.page, part.origin) for t in texts]
    return pieces


# --- Saving and listing ---


def list_uploads(engine: Engine, user_id: uuid.UUID) -> list[StoredUpload]:
    parts = (
        select(UploadPart.upload_id, func.count().label("parts"))
        .group_by(UploadPart.upload_id)
        .subquery()
    )
    with engine.connect() as connection:
        rows = connection.execute(
            select(
                Upload.id,
                Upload.kind,
                Upload.file_name,
                Upload.content_hash,
                Upload.file_modified_at,
                Upload.loaded_at,
                func.coalesce(parts.c.parts, 0).label("parts"),
            )
            .outerjoin(parts, parts.c.upload_id == Upload.id)
            .where(Upload.user_id == user_id)
            .order_by(Upload.kind, Upload.file_name)
        )
        return [StoredUpload(**row._asdict()) for row in rows]


def save_upload(
    engine: Engine, encoders: PartEncoders, user_id: uuid.UUID, new: NewUpload
) -> SaveResult:
    """Store one file, replacing the same file's old copy and, for a résumé, the old résumé.

    Splitting and embedding happen first; the database changes happen in one transaction, so
    a failure leaves the old copy in place rather than half of the new one.
    """
    pieces = pieces_of(new.parts, new.file_name, encoders.count_tokens)
    vectors = encoders.embed_passages([p.text for p in pieces]) if pieces else []
    with engine.begin() as connection:
        same_file = (Upload.kind == new.kind) & (Upload.file_name == new.file_name)
        old = same_file | (Upload.kind == "resume") if new.kind == "resume" else same_file
        replaced = connection.execute(
            delete(Upload).where((Upload.user_id == user_id) & old).returning(Upload.file_name)
        ).scalars()
        replaced_names = [name for name in replaced if name != new.file_name]
        upload_id = connection.execute(
            Upload.__table__.insert()
            .values(
                user_id=user_id,
                kind=new.kind,
                file_name=new.file_name,
                content_hash=new.content_hash,
                file_modified_at=new.file_modified_at,
                profile=new.profile,
            )
            .returning(Upload.id)
        ).scalar_one()
        if pieces:
            connection.execute(
                UploadPart.__table__.insert(),
                [
                    {
                        "upload_id": upload_id,
                        "position": n,
                        "part_type": piece.part_type,
                        "heading": piece.heading,
                        "page": piece.page,
                        "origin": piece.origin,
                        "text": piece.text,
                        "tokens": encoders.count_tokens(piece.text),
                        "embedding": vector,
                    }
                    for n, (piece, vector) in enumerate(zip(pieces, vectors, strict=True))
                ],
            )
    return SaveResult(upload_id=upload_id, parts=len(pieces), replaced=replaced_names)


def delete_upload(engine: Engine, user_id: uuid.UUID, upload_id: int) -> bool:
    """Remove one of the user's files and its parts (they go with it: ON DELETE CASCADE).
    False if the user has no such file."""
    with engine.begin() as connection:
        gone = connection.execute(
            delete(Upload).where((Upload.id == upload_id) & (Upload.user_id == user_id))
        )
        return gone.rowcount == 1


def profiles(engine: Engine, user_id: uuid.UUID) -> Profiles:
    def newest(kind: str) -> StoredProfile | None:
        row = connection.execute(
            select(Upload.file_name, Upload.file_modified_at, Upload.profile)
            .where((Upload.user_id == user_id) & (Upload.kind == kind))
            .where(Upload.profile.is_not(None))
            .order_by(Upload.file_modified_at.desc(), Upload.id.desc())
            .limit(1)
        ).first()
        return StoredProfile(**row._asdict()) if row else None

    with engine.connect() as connection:
        return Profiles(resume=newest("resume"), job=newest("jd"))


# --- Search ---

# Like the trusted docs' KEYWORD_SQL (search.py), but over this user's documents only.
KEYWORD_SQL = text(
    """
    WITH q AS (SELECT replace(plainto_tsquery('english', :query)::text, '&', '|')::tsquery AS t)
    SELECT p.id, ts_rank_cd(p.search_vector, q.t) AS score
    FROM upload_parts p JOIN uploads u ON u.id = p.upload_id, q
    WHERE u.user_id = :user_id AND u.kind = 'doc' AND p.search_vector @@ q.t
    ORDER BY score DESC, p.id
    LIMIT :limit
    """
)


@dataclass(frozen=True)
class PartHit:
    part_id: int
    file_name: str
    part_type: str
    heading: str
    page: int | None
    origin: str | None
    text: str
    score: float


def search_parts(
    engine: Engine, encoders: PartEncoders, user_id: uuid.UUID, query: str, limit: int
) -> list[PartHit]:
    """The user's best document parts for the query: by meaning and by keywords, merged,
    then reranked. The same method as the trusted docs' search (search.py)."""
    embedding = encoders.embed_query(query)
    with engine.begin() as connection:
        # The vector index finds near neighbours across every user's parts, and the user
        # filter comes after. With many users, the first neighbours found may all belong to
        # others; this setting makes pgvector (0.8 and later) keep searching until enough of
        # this user's are found.
        connection.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        widen_vector_search(connection)
        distance = UploadPart.embedding.cosine_distance(embedding)
        vector = [
            (row.id, float(row.score))
            for row in connection.execute(
                select(UploadPart.id, (1 - distance).label("score"))
                .join(Upload, Upload.id == UploadPart.upload_id)
                .where((Upload.user_id == user_id) & (Upload.kind == "doc"))
                .order_by(distance)
                .limit(CANDIDATES)
            )
        ]
        keyword = [
            (row.id, float(row.score))
            for row in connection.execute(
                KEYWORD_SQL, {"query": query, "user_id": user_id, "limit": CANDIDATES}
            )
        ]
        ranked = fuse([vector, keyword])[:CANDIDATES]
        hits = _part_hits(connection, ranked)
    if not hits:
        return []
    scores = encoders.rerank(query, [hit.text for hit in hits])
    hits = sorted(
        (replace(hit, score=s) for hit, s in zip(hits, scores, strict=True)),
        key=lambda hit: -hit.score,
    )
    return hits[:limit]


def _part_hits(connection, ranked: list[tuple[int, float]]) -> list[PartHit]:
    if not ranked:
        return []
    rows = connection.execute(
        select(
            UploadPart.id,
            UploadPart.part_type,
            UploadPart.heading,
            UploadPart.page,
            UploadPart.origin,
            UploadPart.text,
            Upload.file_name,
        )
        .join(Upload, Upload.id == UploadPart.upload_id)
        .where(UploadPart.id.in_([part_id for part_id, _ in ranked]))
    )
    found = {row.id: row for row in rows}
    return [
        PartHit(
            part_id=part_id,
            file_name=found[part_id].file_name,
            part_type=found[part_id].part_type,
            heading=found[part_id].heading,
            page=found[part_id].page,
            origin=found[part_id].origin,
            text=found[part_id].text,
            score=score,
        )
        for part_id, score in ranked
    ]
