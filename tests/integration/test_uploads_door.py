"""Contract tests for the uploads door (step 6b), on a real Postgres, through a real MCP client.

The embedder is a fake: each word adds 1 to one of 384 slots, so texts that share words point
the same way. That is enough to test storage, filtering and replacement; how well the real
models find things is a question for an eval, not for these tests.
"""

import hashlib
import os
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from mcp import Client
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import ProgrammingError
from starlette.testclient import TestClient

from db.tables import EMBEDDING_DIMENSIONS
from mcp_servers.interview_db.contract import LOCAL_USER_ID, USER_ID_KEY
from mcp_servers.knowledge.server import build_app, build_uploads_server
from tests.integration.conftest import TEST_DB

WHEN = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)


class FakeEncoders:
    def count_tokens(self, text: str) -> int:
        return len(text.split())

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * EMBEDDING_DIMENSIONS
        for word in text.lower().split():
            vector[int(hashlib.sha256(word.encode()).hexdigest(), 16) % EMBEDDING_DIMENSIONS] += 1
        vector[0] += 0.01  # Never all zeros: cosine distance needs a length.
        return vector

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, query: str) -> list[float]:
        return self._vector(query)

    def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
        words = set(query.lower().split())
        return [float(len(words & set(t.lower().split()))) for t in texts]


@pytest.fixture(scope="module")
def uploads_engine(migrated: None) -> Iterator[Engine]:
    """Connected as uploads_app, the door's own login."""
    engine = create_engine(f"{os.environ['TEST_UPLOADS_URL']}/{TEST_DB}")
    yield engine
    engine.dispose()


@pytest.fixture
def server(uploads_engine: Engine, owner: Engine):
    with owner.begin() as connection:  # Each test starts with no files.
        connection.execute(text("DELETE FROM uploads"))
    return build_uploads_server(uploads_engine, FakeEncoders())


def me(user_id: uuid.UUID = LOCAL_USER_ID) -> dict[str, str]:
    return {USER_ID_KEY: str(user_id)}


def upload(kind: str, name: str, *, parts: list[dict] | None = None, minutes: int = 0, **extra):
    return {
        "kind": kind,
        "file_name": name,
        "content_hash": hashlib.sha256(f"{name}{minutes}".encode()).hexdigest(),
        "file_modified_at": (WHEN + timedelta(minutes=minutes)).isoformat(),
        "parts": parts or [],
        **extra,
    }


NOTES = [
    {"part_type": "text", "headings": ["Caching", "Expiry"], "text": "A key expires at its TTL."},
    {"part_type": "code", "headings": ["Caching", "Example"], "text": "cache.set(key, value, ttl)"},
    {
        "part_type": "picture",
        "headings": ["Caching"],
        "text": "Picture (flow chart, diagram 1): the app reads the cache, then the database.",
        "origin": "diagram 1",
    },
]


async def call(client: Client, tool: str, meta: dict[str, str], **arguments: Any) -> Any:
    result = await client.call_tool(tool, arguments, meta=meta)
    assert not result.is_error, result.content
    content = result.structured_content or {}
    return content.get("result", content)


# --- Saving, listing, searching ---


async def test_a_document_is_stored_as_parts_and_found_by_its_owner(server):
    async with Client(server) as client:
        notes = upload("doc", "notes.md", parts=NOTES)
        saved = await call(client, "save_upload", me(), upload=notes)
        listed = await call(client, "list_uploads", me())
        found = await call(client, "search_uploads", me(), query="key expires ttl")

    assert saved["parts"] == 3 and saved["replaced"] == []
    assert [(u["kind"], u["file_name"], u["parts"]) for u in listed] == [("doc", "notes.md", 3)]
    best = found["parts"][0]
    assert best["id"] == "D1" and best["file_name"] == "notes.md"
    assert best["heading"] == "Caching > Expiry" and best["text"].startswith("Caching > Expiry\n")


async def test_another_user_sees_none_of_it(server, other_user):
    async with Client(server) as client:
        notes = upload("doc", "notes.md", parts=NOTES)
        await call(client, "save_upload", me(), upload=notes)
        listed = await call(client, "list_uploads", me(other_user))
        found = await call(client, "search_uploads", me(other_user), query="key expires ttl")
        profiles = await call(client, "get_profiles", me(other_user))

    assert listed == [] and found["parts"] == []
    assert profiles == {"resume": None, "job": None}


async def test_saving_the_same_file_again_replaces_it(server, owner):
    async with Client(server) as client:
        await call(client, "save_upload", me(), upload=upload("doc", "notes.md", parts=NOTES))
        again = upload("doc", "notes.md", parts=NOTES[:1], minutes=5)
        saved = await call(client, "save_upload", me(), upload=again)

    assert saved["parts"] == 1
    with owner.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM upload_parts")).scalar_one() == 1


async def test_a_new_resume_replaces_the_old_one(server):
    profile = {"headline": "Backend engineer", "projects": []}
    async with Client(server) as client:
        await call(client, "save_upload", me(), upload=upload("resume", "old.pdf", profile=profile))
        newer = upload("resume", "new.pdf", profile=profile, minutes=10)
        saved = await call(client, "save_upload", me(), upload=newer)
        listed = await call(client, "list_uploads", me())

    assert saved["replaced"] == ["old.pdf"]
    assert [u["file_name"] for u in listed] == ["new.pdf"]


async def test_job_descriptions_pile_up_and_the_newest_is_used(server):
    async with Client(server) as client:
        newest = upload("jd", "b.txt", profile={"title": "Senior"}, minutes=30)
        await call(client, "save_upload", me(), upload=newest)
        older = upload("jd", "a.txt", profile={"title": "Junior"}, minutes=1)
        await call(client, "save_upload", me(), upload=older)  # Saved later, but older.
        listed = await call(client, "list_uploads", me())
        profiles = await call(client, "get_profiles", me())

    assert [u["file_name"] for u in listed] == ["a.txt", "b.txt"]
    assert profiles["job"]["file_name"] == "b.txt" and profiles["job"]["profile"] == {
        "title": "Senior"
    }


async def test_search_never_returns_resume_or_job_text(server):
    """Only documents are searched: a résumé is used through its profile."""
    async with Client(server) as client:
        resume = upload("resume", "cv.pdf", profile={}, parts=NOTES)
        await call(client, "save_upload", me(), upload=resume)
        found = await call(client, "search_uploads", me(), query="key expires ttl")

    assert found["parts"] == []


async def test_only_the_owner_can_delete_and_the_parts_go_too(server, owner, other_user):
    async with Client(server) as client:
        notes = upload("doc", "notes.md", parts=NOTES)
        saved = await call(client, "save_upload", me(), upload=notes)
        theirs = await call(client, "delete_upload", me(other_user), upload_id=saved["upload_id"])
        mine = await call(client, "delete_upload", me(), upload_id=saved["upload_id"])

    assert theirs is False and mine is True
    with owner.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM upload_parts")).scalar_one() == 0


async def test_a_call_without_the_user_is_refused(server):
    async with Client(server) as client:
        result = await client.call_tool("list_uploads", {})
    assert result.is_error and USER_ID_KEY in result.content[0].text


def test_a_long_table_is_cut_between_rows_with_its_header_each_time():
    from mcp_servers.knowledge.uploads import table_pieces

    rows = "\n".join(f"| run {n} | {n / 10} |" for n in range(40))
    table = f"| run | score |\n|---|---|\n{rows}"
    pieces = table_pieces("results.csv", table, lambda t: len(t.split()), 60)

    assert len(pieces) > 1
    assert all(p.startswith("results.csv\n| run | score |\n|---|---|\n") for p in pieces)
    assert sum(p.count("| run ") - 1 for p in pieces) == 40  # Every row once, header aside.


# --- The door's database login ---


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM doc_chunks",
        "SELECT * FROM sessions",
        "SELECT * FROM users",
        "DROP TABLE upload_parts",
    ],
)
def test_the_doors_login_reaches_only_the_uploads_tables(uploads_engine, sql):
    with pytest.raises(ProgrammingError, match="permission denied|must be owner"):
        with uploads_engine.begin() as connection:
            connection.execute(text(sql))


# --- HTTP: each door has its own key ---


@pytest.fixture
def http(engine, uploads_engine):
    app = build_app(engine, FakeEncoders(), "search-key", uploads_engine, "uploads-key")
    with TestClient(app) as client:
        yield client


def ping(http: TestClient, path: str, key: str | None):
    headers = {"Accept": "application/json, text/event-stream"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return http.post(path, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "ping"})


@pytest.mark.parametrize(
    ("path", "key"),
    [("/uploads/mcp", None), ("/uploads/mcp", "search-key"), ("/search/mcp", "uploads-key")],
)
def test_one_doors_key_doesnt_open_the_other(http, path, key):
    assert ping(http, path, key).status_code == 401


def test_each_door_opens_with_its_own_key(http):
    assert ping(http, "/uploads/mcp", "uploads-key").status_code != 401
    assert ping(http, "/search/mcp", "search-key").status_code != 401
