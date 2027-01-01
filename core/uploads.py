"""The candidate's own files: from their folders to the database, and back out for planning.

The folders are uploads/resume/, uploads/jd/ and uploads/doc/ (UPLOADS_DIR). A future web
page will save uploaded files into the same folders, so this code stays as it is.

At the start of each interview, sync() makes the database match the folders:
  1. every file is hashed (SHA-256 of its bytes), and the hashes compared with the stored ones;
  2. a file that is new or changed is read (the reader service), cleaned of personal
     details (core/privacy.py), turned into a profile (résumé, job description) or into
     described, searchable parts (documents), and saved behind the knowledge server's
     uploads door, which embeds the parts;
  3. a stored file that is no longer in its folder is deleted, with its parts.
Only the newest résumé in its folder counts: there is one résumé per candidate. Job
descriptions and documents pile up; an interview uses the newest job description.

Then for_planning() gets what the planner needs: the résumé's profile, the newest job
description's profile, and the document parts that match the topic.
"""

import base64
import hashlib
import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from strands.tools.mcp import MCPClient

from core import privacy
from core.agents.describer import describe_picture
from core.agents.profiler import read_profile
from core.models import create_model
from core.settings import Settings
from mcp_servers.interview_db.contract import LOCAL_USER_ID, USER_ID_KEY
from mcp_servers.knowledge.uploads_contract import (
    DELETE_UPLOAD,
    GET_PROFILES,
    LIST_UPLOADS,
    SAVE_UPLOAD,
    SEARCH_UPLOADS,
    UPLOADS_PATH,
    DocPart,
    NewPart,
    NewUpload,
    PartsResult,
    Profiles,
    SaveResult,
    StoredUpload,
    UploadKind,
)
from reader.contract import MAX_FILE_BYTES, READ_PATH, SUPPORTED, Block, ReadRequest, ReadResult

logger = logging.getLogger(__name__)

KINDS: tuple[UploadKind, ...] = ("resume", "jd", "doc")
NAMES = {"resume": "résumé", "jd": "job description", "doc": "document"}

# Parts of the candidate's documents the planner gets: the same room as the trusted docs'
# passages (core/knowledge.py), about 2,000 tokens.
PLANNER_PARTS = 6

# Reading a file can be slow: the 30-page brochure took about 40 seconds in the reader,
# and a page with 35 diagrams takes longer. Saving embeds every part, on a CPU.
READ_TIMEOUT = timedelta(minutes=10)
SAVE_TIMEOUT = timedelta(minutes=10)


class UploadsUnavailable(Exception):
    """The reader or the uploads door couldn't be reached, or refused the call."""


# --- What is in the folders ---


@dataclass(frozen=True)
class LocalFile:
    kind: UploadKind
    path: Path
    content_hash: str
    modified: datetime

    @property
    def name(self) -> str:
        return self.path.name


def scan(root: Path) -> tuple[list[LocalFile], list[str]]:
    """Every readable file in the three folders, and a note for each one left out."""
    files: list[LocalFile] = []
    notes: list[str] = []
    for kind in KINDS:
        folder = root / kind
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if not path.is_file() or path.name.startswith((".", "~$")):  # Hidden, or Word's lock.
                continue
            if path.suffix.lower() not in SUPPORTED:
                notes.append(f"{kind}/{path.name}: can't read {path.suffix or 'this'} files.")
                continue
            if path.stat().st_size > MAX_FILE_BYTES:
                notes.append(f"{kind}/{path.name}: bigger than {MAX_FILE_BYTES // 2**20} MB.")
                continue
            files.append(
                LocalFile(
                    kind=kind,
                    path=path,
                    content_hash=hashlib.sha256(path.read_bytes()).hexdigest(),
                    modified=datetime.fromtimestamp(path.stat().st_mtime, UTC),
                )
            )
    return files, notes


@dataclass
class SyncPlan:
    add: list[LocalFile] = field(default_factory=list)  # New or changed: read and save.
    remove: list[StoredUpload] = field(default_factory=list)  # Gone from the folders.
    unchanged: list[StoredUpload] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def plan_sync(files: Sequence[LocalFile], stored: Sequence[StoredUpload]) -> SyncPlan:
    """What to read, delete and keep, so the database matches the folders. No I/O."""
    plan = SyncPlan()
    resumes = sorted((f for f in files if f.kind == "resume"), key=lambda f: f.modified)
    for older in resumes[:-1]:
        plan.notes.append(f"resume/{older.name}: not used, {resumes[-1].name} is newer.")
    wanted = [f for f in files if f.kind != "resume"] + resumes[-1:]
    by_key = {(s.kind, s.file_name): s for s in stored}
    for local in wanted:
        old = by_key.pop((local.kind, local.name), None)
        if old is not None and old.content_hash == local.content_hash:
            plan.unchanged.append(old)
        else:
            plan.add.append(local)  # Saving it replaces the old copy, if there is one.
    # A stored résumé under another name is replaced by the new one when it is saved.
    new_resume = any(f.kind == "resume" for f in plan.add)
    for (kind, _name), old in by_key.items():
        if not (kind == "resume" and new_resume):
            plan.remove.append(old)
    return plan


# --- The uploads door ---


class UploadsDoor:
    """Calls the knowledge server's uploads tools from code, for one user. Use with `with`."""

    def __init__(self, settings: Settings, user_id: uuid.UUID = LOCAL_USER_ID) -> None:
        key = settings.uploads_key.get_secret_value()
        if not key:
            raise ValueError("UPLOADS_KEY is missing. Set it in .env (see .env.example).")
        self.client = MCPClient(
            url=f"{settings.knowledge_url}{UPLOADS_PATH}",
            headers={"Authorization": f"Bearer {key}"},
            application_name="interview-bud uploads",
        )
        # Sent with every call, so the server knows whose files these are. The model never
        # calls these tools; code does.
        self.meta = {USER_ID_KEY: str(user_id)}

    def __enter__(self) -> "UploadsDoor":
        try:
            self.client.start()
        except Exception as error:
            raise UploadsUnavailable(f"can't reach the uploads door: {error}") from error
        return self

    def __exit__(self, *exc: object) -> None:
        self.client.stop(None, None, None)

    def call(self, tool: str, arguments: dict[str, Any], timeout: timedelta | None = None) -> Any:
        try:
            result = self.client.call_tool_sync(
                f"{tool}-{uuid.uuid4()}", tool, arguments, timeout, meta=self.meta
            )
        except Exception as error:
            raise UploadsUnavailable(f"{tool} failed: {error}") from error
        if result["status"] != "success":
            text = " ".join(part.get("text", "") for part in result["content"]).strip()
            raise UploadsUnavailable(text or f"{tool} failed")
        content = result.get("structuredContent") or {}
        # A tool that returns a list or a plain value has it wrapped as {"result": ...}.
        return content.get("result", content) if isinstance(content, dict) else content

    def stored(self) -> list[StoredUpload]:
        return [StoredUpload.model_validate(row) for row in self.call(LIST_UPLOADS, {})]

    def save(self, upload: NewUpload) -> SaveResult:
        arguments = {"upload": upload.model_dump(mode="json")}
        return SaveResult.model_validate(self.call(SAVE_UPLOAD, arguments, SAVE_TIMEOUT))

    def delete(self, upload_id: int) -> bool:
        return bool(self.call(DELETE_UPLOAD, {"upload_id": upload_id}))

    def profiles(self) -> Profiles:
        return Profiles.model_validate(self.call(GET_PROFILES, {}))

    def search(self, query: str, limit: int = PLANNER_PARTS) -> PartsResult:
        return PartsResult.model_validate(
            self.call(SEARCH_UPLOADS, {"query": query, "limit": limit})
        )


# --- Reading one file ---


def read_with_reader(settings: Settings, local: LocalFile) -> ReadResult:
    """Send the file to the reader service and get its blocks back."""
    key = settings.reader_key.get_secret_value()
    if not key:
        raise ValueError("READER_KEY is missing. Set it in .env (see .env.example).")
    request = ReadRequest(
        file_name=local.name,
        content_base64=base64.b64encode(local.path.read_bytes()).decode("ascii"),
        with_pictures=local.kind == "doc",  # A résumé or job description needs only its text.
    )
    try:
        response = httpx.post(
            f"{settings.reader_url}{READ_PATH}",
            content=request.model_dump_json(),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            timeout=READ_TIMEOUT.total_seconds(),
        )
    except httpx.HTTPError as error:
        raise UploadsUnavailable(f"can't reach the reader at {settings.reader_url}") from error
    if response.status_code != 200:
        try:
            reason = response.json().get("error", response.text)
        except ValueError:
            reason = response.text
        raise ValueError(f"the reader couldn't read it: {reason}")
    return ReadResult.model_validate_json(response.content)


def whole_text(blocks: Sequence[Block]) -> str:
    """A résumé's or job description's blocks as one text, headings included."""
    lines: list[str] = []
    for block in blocks:
        if block.kind == "picture":
            continue
        if block.headings and (not lines or lines[-1] != block.headings[-1]):
            lines.append(block.headings[-1])
        lines.append(block.text)
    return "\n\n".join(lines)


def picture_text(block: Block, description: str) -> str:
    """What is stored and searched for a picture: its description, and its exact words."""
    kind = (block.picture_class or "picture").replace("_", " ")
    text = f"Picture ({kind}, {block.origin}): {description}"
    words = ", ".join(block.labels) if block.labels else block.text.replace("\n", " ")
    if words.strip():
        text += f"\nWords in it: {words}"
    return text


def ingest(
    settings: Settings, local: LocalFile, door: UploadsDoor, say: Callable[[str], None]
) -> SaveResult:
    """Read, clean, profile or describe, and save one file."""
    name = settings.candidate_name.get_secret_value()
    read = read_with_reader(settings, local)
    for note in read.notes:
        say(f"    {note}")
    upload = NewUpload(
        kind=local.kind,
        file_name=local.name,
        content_hash=local.content_hash,
        file_modified_at=local.modified,
    )
    if local.kind in ("resume", "jd"):
        cleaned = privacy.clean(whole_text(read.blocks), local.kind, name)
        if cleaned.removed:
            removed = ", ".join(f"{count} {what}" for what, count in cleaned.removed.items())
            say(f"    removed before reading: {removed}")
        if not cleaned.text.strip():
            raise ValueError("no text found in it")
        profile = read_profile(create_model(settings, "profiler"), local.kind, cleaned.text)
        upload.profile = profile.model_dump()
    else:
        upload.parts = document_parts(settings, read.blocks, name, say)
    return door.save(upload)


def document_parts(
    settings: Settings, blocks: Sequence[Block], name: str, say: Callable[[str], None]
) -> list[NewPart]:
    """A document's blocks as parts to store: cleaned, and each picture described."""
    pictures = [b for b in blocks if b.kind == "picture"]
    if pictures:
        say(f"    describing {len(pictures)} pictures (about 10 seconds each)...")
    describer = create_model(settings, "describer") if pictures else None
    parts: list[NewPart] = []
    for block in blocks:
        text = block.text
        if block.kind == "picture":
            try:
                text = picture_text(block, describe_picture(describer, block))
            except Exception as error:  # One picture failing shouldn't lose the document.
                logger.warning("Couldn't describe %s: %s", block.origin, error)
                if not text.strip():
                    continue
                text = picture_text(block, "(not described)")
        text = privacy.clean(text, "doc", name).text
        if text.strip():
            parts.append(
                NewPart(
                    part_type=block.kind,
                    headings=[privacy.clean(h, "doc", name).text for h in block.headings],
                    text=text,
                    page=block.page,
                    origin=block.origin,
                )
            )
    return parts


# --- The whole sync, and what the planner gets ---


@dataclass
class SyncReport:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    unchanged: int = 0
    failed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def sync(settings: Settings, door: UploadsDoor, say: Callable[[str], None] = print) -> SyncReport:
    """Make the stored files match the folders. A file that can't be read is reported and
    skipped; the others still go in. Raises UploadsUnavailable if a service is away."""
    files, notes = scan(Path(settings.uploads_dir))
    plan = plan_sync(files, door.stored())
    report = SyncReport(unchanged=len(plan.unchanged), notes=notes + plan.notes)
    for old in plan.remove:
        door.delete(old.id)
        report.removed.append(f"{old.kind}/{old.file_name}")
    for local in plan.add:
        say(f"  reading {local.kind}/{local.name}...")
        try:
            saved = ingest(settings, local, door, say)
        except UploadsUnavailable:
            raise
        except Exception as error:  # A file the reader or profiler couldn't handle.
            report.failed.append(f"{local.kind}/{local.name}: {error}")
            continue
        report.added.append(f"{local.kind}/{local.name}")
        report.removed += [f"resume/{name}" for name in saved.replaced]
    return report


@dataclass
class PlanningInputs:
    resume: dict | None = None
    job: dict | None = None
    parts: list[DocPart] = field(default_factory=list)
    used: list[str] = field(default_factory=list)  # One line per thing used, for the screen.


def for_planning(door: UploadsDoor, topic: str) -> PlanningInputs:
    found = door.profiles()
    inputs = PlanningInputs()
    if found.resume:
        inputs.resume = found.resume.profile
        projects = len(found.resume.profile.get("projects", []))
        inputs.used.append(f"résumé {found.resume.file_name} ({projects} projects)")
    if found.job:
        inputs.job = found.job.profile
        inputs.used.append(f"job description {found.job.file_name}")
    inputs.parts = door.search(topic).parts
    if inputs.parts:
        files = sorted({p.file_name for p in inputs.parts})
        inputs.used.append(f"documents: {len(inputs.parts)} parts, from {', '.join(files)}")
    return inputs


def has_files(settings: Settings) -> bool:
    """True if any of the three folders has a file in it."""
    root = Path(settings.uploads_dir)
    folders = [root / kind for kind in KINDS if (root / kind).is_dir()]
    return any(path.is_file() for folder in folders for path in folder.iterdir())
