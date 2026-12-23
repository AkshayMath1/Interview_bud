"""The agents. Each has one job, one prompt file and, where it returns data, one output shape."""

from pathlib import Path

from openai import APIConnectionError, APIError, APIStatusError
from strands.models import Model
from strands.types.exceptions import (
    EventLoopException,
    MaxTokensReachedException,
    StructuredOutputException,
)

PROMPTS = Path(__file__).parent.parent / "prompts"

# A failed call is usually a one-off, such as a garbled tool call, so it is tried again.
TRIES = 2  # On the role's model.
BACKUP_TRIES = 2  # Then on the local backup, if the caller gives one.


def models_to_try(model: Model, backup: Model | None) -> list[Model]:
    """The role's model twice, then the backup twice."""
    return [model] * TRIES + [backup] * (BACKUP_TRIES if backup else 0)


def unwrap(error: Exception) -> Exception:
    """Strands sometimes wraps a model's error in its own EventLoopException."""
    return error.original_exception if isinstance(error, EventLoopException) else error


def worth_another_try(error: Exception) -> bool:
    """True for failures the gateway doesn't retry, because the model's reply was at fault.

    That is a reply that broke part-way (Groq's "tool_use_failed"), was rejected as a bad
    tool call (status 400), didn't fit the shape, or was cut off. Any other error status
    means the gateway already retried and fell back, and a connection error or timeout
    means it isn't answering: trying again would only multiply the wait.
    """
    if isinstance(error, APIConnectionError):
        return False
    if isinstance(error, APIStatusError):
        return error.status_code == 400
    return isinstance(error, APIError | StructuredOutputException | MaxTokensReachedException)


def load_prompt(version: str) -> str:
    return (PROMPTS / f"{version}.md").read_text(encoding="utf-8")


def data_block(tag: str, text: str) -> str:
    """Wrap untrusted text (the candidate's words) in a labelled block.

    Angle brackets inside are swapped for look-alikes, so the text can't close the block
    early and pretend that what follows is from us.
    """
    safe = text.replace("<", "‹").replace(">", "›")
    return f"<{tag}>\n{safe}\n</{tag}>"
