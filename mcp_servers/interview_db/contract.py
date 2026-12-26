"""What the interview-db server and its callers agree on: tool names, inputs and outputs.

The app imports this file and so does the server, so the two can't drift apart. It needs
only Pydantic: no database code, no agent code.
"""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

# Who is asking travels in the request's _meta, never in a tool's arguments. A model writes
# the arguments of the tools it calls, so it can never choose whose records it reads.
USER_ID_KEY = "interview-bud/user_id"
SESSION_ID_KEY = "interview-bud/session_id"

# The only user until login exists. The first migration creates it.
LOCAL_USER_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")

# Two endpoints with different keys. The agent endpoint has no write tools at all.
CONTROLLER_PATH = "/controller/mcp"
AGENT_PATH = "/agent/mcp"

# Tool names, in one place.
START_SESSION = "start_session"
START_QUESTION = "start_question"
SAVE_TURN = "save_turn"
END_SESSION = "end_session"
GET_SESSION_HISTORY = "get_session_history"

CONTROLLER_TOOLS = (START_SESSION, START_QUESTION, SAVE_TURN, END_SESSION, GET_SESSION_HISTORY)
AGENT_TOOLS = (GET_SESSION_HISTORY,)


class NewSession(BaseModel):
    topic: str = Field(min_length=1)
    level: Literal["junior", "mid", "senior"]
    deadline_at: datetime
    prompt_versions: dict[str, str]
    trace_id: str | None = None


class NewQuestion(BaseModel):
    position: int = Field(ge=1, description="1 for the first main question.")
    text: str = Field(min_length=1)
    rubric: dict[str, Any] = Field(
        description="The planner's question, key points and deeper part."
    )
    started_at: datetime


class VerdictRecord(BaseModel):
    answer_type: str
    points_covered: list[dict[str, Any]]
    support_level: dict[str, str]
    # Point numbers count within the part being asked: the main question or its deeper one.
    judged_part: Literal["main", "deeper"] = "main"
    misconception: str | None = None
    best_missing_point: int | None = None
    confidence: float = Field(ge=0, le=1)
    latency_ms: int | None = Field(default=None, ge=0)


class TurnRecord(BaseModel):
    idempotency_key: uuid.UUID = Field(description="The same key on every retry of this save.")
    position: int = Field(ge=1, description="The main question the answer was for.")
    number: int = Field(ge=0, description="0 for the opening, counted across the session.")
    move: str
    rule: str
    interviewer_text: str
    guard: str
    answer_text: str | None = None
    stt_confidence: float | None = Field(default=None, ge=0, le=1)
    trace_id: str | None = None
    said_at: datetime
    verdict: VerdictRecord | None = None


class SessionEnd(BaseModel):
    state: Literal["finished", "left", "failed"]
    reason: str = Field(min_length=1)
    ended_at: datetime


class Saved(BaseModel):
    """The row's id, and whether this call created it (False: it was already there)."""

    id: str
    created: bool


class TurnHistory(BaseModel):
    number: int
    move: str
    rule: str
    interviewer_text: str
    answer_text: str | None
    verdict: VerdictRecord | None


class QuestionHistory(BaseModel):
    position: int
    text: str
    rubric: dict[str, Any]
    started_at: datetime
    ended_at: datetime | None
    turns: list[TurnHistory]


class SessionHistory(BaseModel):
    session_id: str
    topic: str
    level: str
    state: str
    ended_reason: str | None
    created_at: datetime
    questions: list[QuestionHistory]
