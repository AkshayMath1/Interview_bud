"""Ask an agent about one saved interview. A preview of how later agents get their tools.

Usage:
  uv run python -m scripts.ask_about_session SESSION_ID "Which key points did I miss?"

The agent gets one read-only tool, get_session_history, and the session ID travels in the
request's _meta, outside the model's view. Asking it to open another session can't work:
the tool takes no session argument at all.
"""

import argparse
import sys

from strands import Agent

from core import interview_db
from core.models import create_model
from core.settings import get_settings

# A demo, not a product prompt, so it isn't versioned in core/prompts.
SYSTEM_PROMPT = (
    "You answer a candidate's questions about their own interview. Call get_session_history "
    "to read it, and answer only from what it returns. Key points are in each question's "
    "rubric; a verdict's points_covered lists the ones the answer covered. Be brief."
)


def main() -> int:
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Ask about one saved interview.")
    parser.add_argument("session_id")
    parser.add_argument("question", nargs="+")
    args = parser.parse_args()

    settings = get_settings()
    tools = interview_db.agent_tools(settings, "judge", args.session_id)
    agent = Agent(
        name="judge",
        model=create_model(settings, "judge"),
        system_prompt=SYSTEM_PROMPT,
        tools=[tools] if tools else [],
        callback_handler=None,
    )
    print(agent(" ".join(args.question)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
