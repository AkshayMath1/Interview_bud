"""Load the trusted docs into Postgres: fetch, split, embed, store.

  docker compose run --rm --build knowledge-tools python -m mcp_servers.knowledge.load
  ... python -m mcp_servers.knowledge.load --source python-asyncio   # one source only

For each source in sources.yaml: list its files at the pinned release (one GitHub API call),
download each page (kept in /cache, so a second load downloads nothing), split it into
chunks, embed them, then replace that source's rows in one transaction. A failed load
leaves the old rows as they were.
"""

import argparse
import fnmatch
import json
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import yaml
from sqlalchemy import Engine, create_engine, delete, func, select
from sqlalchemy.orm import Session

from db.tables import DocChunk, Document
from mcp_servers.knowledge.encoders import CHUNK_TOKENS, Encoders
from mcp_servers.knowledge.settings import KnowledgeSettings
from mcp_servers.knowledge.splitting import chunks_of, sections_of

SOURCES = Path(__file__).parent / "sources.yaml"
GITHUB_API = "https://api.github.com"
GITHUB_RAW = "https://raw.githubusercontent.com"
EMBED_BATCH = 64  # Chunks embedded per call; fastembed's own default batch size.


@dataclass(frozen=True)
class Source:
    name: str
    repo: str
    ref: str
    folder: str
    include: tuple[str, ...]
    licence: str
    topic: str
    site: str | None = None

    def link(self, path: str) -> str:
        """Where a person reads the page: the docs site if it has one, else GitHub at ref."""
        if self.site:
            return self.site + Path(path).with_suffix(".html").name
        return f"https://github.com/{self.repo}/blob/{self.ref}/{self.folder}/{path}"


def read_sources(path: Path = SOURCES) -> list[Source]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [Source(**{**s, "include": tuple(s["include"])}) for s in data["sources"]]


def included(path: str, patterns: tuple[str, ...]) -> bool:
    """fnmatch, except that * stays within one folder level."""
    depth = path.count("/")
    return any(fnmatch.fnmatch(path, p) and p.count("/") == depth for p in patterns)


def list_files(source: Source) -> list[str]:
    tree = _get_json(
        f"{GITHUB_API}/repos/{source.repo}/git/trees/{source.ref}:{source.folder}?recursive=1"
    )
    if tree.get("truncated"):
        raise RuntimeError(f"{source.name}: GitHub cut the file list short; narrow the folder.")
    return sorted(
        entry["path"]
        for entry in tree["tree"]
        if entry["type"] == "blob" and included(entry["path"], source.include)
    )


def fetch(source: Source, path: str, cache: Path) -> str:
    cached = cache / source.name / source.ref / path
    if cached.exists():
        return cached.read_text(encoding="utf-8")
    url = f"{GITHUB_RAW}/{source.repo}/{source.ref}/{urllib.parse.quote(f'{source.folder}/{path}')}"
    with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310 - fixed https host
        page = response.read().decode("utf-8")
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_text(page, encoding="utf-8")
    return page


def _get_json(url: str) -> dict:
    request = urllib.request.Request(  # noqa: S310 - fixed https host
        url, headers={"Accept": "application/vnd.github+json"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed https host
        return json.load(response)


def load_source(engine: Engine, encoders: Encoders, source: Source, cache: Path) -> tuple[int, int]:
    """Replace one source's rows. Returns (pages, chunks)."""
    pages = []
    for path in list_files(source):
        chunks = chunks_of(
            sections_of(path, fetch(source, path, cache)), encoders.count_tokens, CHUNK_TOKENS
        )
        if chunks:
            pages.append((path, chunks))
    texts = [chunk.text for _, chunks in pages for chunk in chunks]
    vectors = iter(
        v
        for start in range(0, len(texts), EMBED_BATCH)
        for v in encoders.embed_passages(texts[start : start + EMBED_BATCH])
    )
    with Session(engine) as session, session.begin():
        session.execute(delete(Document).where(Document.source == source.name))
        for path, chunks in pages:
            document = Document(
                source=source.name,
                path=path,
                ref=source.ref,
                link=source.link(path),
                licence=source.licence,
            )
            session.add(document)
            session.flush()  # Gives the document its id.
            session.add_all(
                DocChunk(
                    document_id=document.id,
                    position=chunk.position,
                    heading=chunk.heading,
                    text=chunk.text,
                    tokens=encoders.count_tokens(chunk.text),
                    embedding=next(vectors),
                )
                for chunk in chunks
            )
    return len(pages), len(texts)


def main() -> None:
    parser = argparse.ArgumentParser(description="Load the trusted docs.")
    parser.add_argument("--source", help="load only this source (its name in sources.yaml)")
    args = parser.parse_args()
    settings = KnowledgeSettings()  # type: ignore[call-arg]  # Filled from the environment.
    sources = [s for s in read_sources() if args.source in (None, s.name)]
    if not sources:
        raise SystemExit(f"No source named {args.source} in {SOURCES.name}.")
    engine = create_engine(settings.database_url.get_secret_value())
    encoders = Encoders(with_reranker=False)
    for source in sources:
        started = time.perf_counter()
        pages, chunks = load_source(engine, encoders, source, Path(settings.cache_dir))
        print(
            f"{source.name:<22} {source.ref:<14} {pages:>4} pages {chunks:>6} chunks "
            f"{time.perf_counter() - started:>6.0f} s",
            flush=True,
        )
    with Session(engine) as session:
        total = session.scalar(select(func.count()).select_from(DocChunk))
    print(f"In the database now: {total} chunks.")
    engine.dispose()


if __name__ == "__main__":
    main()
