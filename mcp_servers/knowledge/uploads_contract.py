"""What the uploads door and the app agree on: the path, the tools and their shapes.

The door is the knowledge server's second endpoint, with its own key and its own database
login. The user each call is for travels in the request's _meta (as for interview-db),
never in a tool's arguments, so one user's call can't reach another user's files.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

UPLOADS_PATH = "/uploads/mcp"
LIST_UPLOADS = "list_uploads"
SAVE_UPLOAD = "save_upload"
DELETE_UPLOAD = "delete_upload"
GET_PROFILES = "get_profiles"
SEARCH_UPLOADS = "search_uploads"

UploadKind = Literal["resume", "jd", "doc"]
PartType = Literal["text", "table", "code", "picture"]

# The most parts one search returns. The planner asks for fewer (core/uploads.py).
MAX_PARTS = 10


class StoredUpload(BaseModel):
    id: int
    kind: UploadKind
    file_name: str
    content_hash: str
    file_modified_at: datetime
    parts: int
    loaded_at: datetime


class NewPart(BaseModel):
    """One block from the reader, after the app has removed personal details and replaced
    each picture with its description."""

    part_type: PartType
    headings: list[str]
    text: str = Field(min_length=1)
    page: int | None = None
    origin: str | None = None


class NewUpload(BaseModel):
    kind: UploadKind
    file_name: str = Field(min_length=1, max_length=255)
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    file_modified_at: datetime
    profile: dict[str, Any] | None = None  # Résumés and job descriptions.
    parts: list[NewPart] = Field(default_factory=list)  # Documents.


class SaveResult(BaseModel):
    upload_id: int
    parts: int = Field(description="How many searchable parts the file became.")
    replaced: list[str] = Field(description="Files this one replaced, such as an older résumé.")


class StoredProfile(BaseModel):
    file_name: str
    file_modified_at: datetime
    profile: dict[str, Any]


class Profiles(BaseModel):
    resume: StoredProfile | None = None
    job: StoredProfile | None = Field(
        default=None, description="The newest job description, by the file's own date."
    )


class DocPart(BaseModel):
    """One part of the candidate's documents, as the planner sees it and cites it."""

    id: str = Field(description="D1, D2... in order of score: what a key point cites.")
    file_name: str
    part_type: PartType
    heading: str
    page: int | None = None
    origin: str | None = None
    text: str
    score: float = Field(description="The reranker's score: higher is a better match.")


class PartsResult(BaseModel):
    query: str
    best_score: float | None
    min_score: float
    parts: list[DocPart] = Field(default_factory=list)
