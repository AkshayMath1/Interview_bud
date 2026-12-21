"""The interviewer agent: it talks to the candidate and asks follow-up questions."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from strands import Agent
from strands.models import Model

PROMPT_VERSION = "interviewer_v2"
PROMPT_FILE = Path(__file__).parent.parent / "prompts" / f"{PROMPT_VERSION}.md"


def create_interviewer(
    model: Model, session_id: str, on_event: Callable[..., Any] | None = None
) -> Agent:
    """Create an interviewer. It has no topic until the first message.

    `on_event` receives the reply piece by piece while the model writes it.
    """
    return Agent(
        name="interviewer",
        model=model,
        system_prompt=PROMPT_FILE.read_text(encoding="utf-8"),
        callback_handler=on_event,
        # Groups all the calls of one interview together in Langfuse.
        baggage_attributes={"session.id": session_id},
        trace_attributes={"prompt.version": PROMPT_VERSION},
    )


def opening_request(topic: str) -> str:
    """The first message to the interviewer, which makes it ask its first question.

    The topic is typed by the candidate, so it goes in a user message and not in the
    system prompt, which holds only our own instructions.
    """
    return f"I'm ready to start. The topic is: {topic}. Please ask me your first question."
