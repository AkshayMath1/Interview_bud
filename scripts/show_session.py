"""Print one saved interview, read back from the database through the interview-db server.

Usage:
  uv run python -m scripts.show_session SESSION_ID

The session ID is printed at the end of every interview. This reads through the agents'
read-only endpoint: showing an interview needs no right to change it.
"""

import argparse
import sys

from strands.types.exceptions import MCPClientInitializationError

from core import interview_db
from core.settings import get_settings
from mcp_servers.interview_db.contract import GET_SESSION_HISTORY, SessionHistory


def show(history: SessionHistory) -> str:
    lines = [
        f"{history.topic} ({history.level}), {history.state}"
        + (f": {history.ended_reason}" if history.ended_reason else ""),
    ]
    for question in history.questions:
        lines.append(f"\nQuestion {question.position}: {question.text}")
        for turn in question.turns:
            if turn.answer_text is not None:
                judged = f"  [{turn.verdict.answer_type}]" if turn.verdict else "  [not judged]"
                lines.append(f"  You: {turn.answer_text}{judged}")
            lines.append(f"  Interviewer ({turn.move}): {turn.interviewer_reply_after}")
    return "\n".join(lines)


def main() -> int:
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Print one saved interview.")
    parser.add_argument("session_id")
    args = parser.parse_args()

    settings = get_settings()
    try:
        client = interview_db.reader_client(settings).start()
    except (ValueError, MCPClientInitializationError) as error:
        print(error or "The interview database isn't answering.", file=sys.stderr)
        return 1
    try:
        result = interview_db.ToolCaller(client, args.session_id)(GET_SESSION_HISTORY, {})
        print(show(SessionHistory.model_validate(result)))
    except (interview_db.SaveRefused, interview_db.DatabaseUnavailable) as error:
        print(f"Couldn't read it: {error}", file=sys.stderr)
        return 1
    finally:
        client.stop(None, None, None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
