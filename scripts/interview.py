"""Run a text interview in the terminal.

Usage: uv run python -m scripts.interview "your topic"
"""

import json
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import openai
from strands import Agent
from strands.types.exceptions import ModelThrottledException

from core.agents.interviewer import PROMPT_VERSION, create_interviewer, opening_request
from core.models import create_model
from core.settings import Settings, get_settings
from core.tracing import setup_tracing

TRANSCRIPTS = Path("transcripts")
EXIT_WORDS = {"exit", "quit"}


def run_interview(agent: Agent, topic: str, read_answer: Callable[[], str]) -> None:
    """Ask the first question, then pass each answer to the agent until the candidate leaves."""
    agent(opening_request(topic))
    while True:
        try:
            answer = read_answer().strip()
        except (EOFError, KeyboardInterrupt):
            return
        if answer.lower() in EXIT_WORDS:
            return
        if answer:
            agent(answer)


def save_transcript(agent: Agent, session_id: str) -> Path:
    TRANSCRIPTS.mkdir(exist_ok=True)
    path = TRANSCRIPTS / f"{datetime.now():%Y-%m-%d_%H%M%S}.json"
    transcript = {
        "session_id": session_id,
        "prompt_version": PROMPT_VERSION,
        "model": agent.model.get_config()["model_id"],
        "messages": agent.messages,
    }
    path.write_text(json.dumps(transcript, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def choose_topic() -> str:
    """Use the topic from the command, or ask for one."""
    topic = " ".join(sys.argv[1:]).strip()
    while not topic:
        topic = input("Which topic should I interview you on? ").strip()
    return topic


def read_from_terminal() -> str:
    return input("\n\nYou: ")


def print_reply(**event) -> None:
    """Show the reply while the model is still writing it."""
    if event.get("init_event_loop"):
        print("\nInterviewer: ", end="", flush=True)
    print(event.get("data", ""), end="", flush=True)


def gateway_down(settings: Settings) -> str:
    return (
        f"The LLM gateway isn't answering at {settings.gateway_url}. "
        "Start it with: docker compose up -d gateway"
    )


def main() -> int:
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")  # Windows consoles may not default to UTF-8.

    settings = get_settings()
    telemetry = setup_tracing(settings)
    session_id = str(uuid4())
    agent = create_interviewer(
        create_model(settings, "interviewer"), session_id, on_event=print_reply
    )

    try:
        topic = choose_topic()
    except (EOFError, KeyboardInterrupt):
        return 0
    print(f"Tracing: {'on' if telemetry else 'off'}. Type 'exit' to finish.")

    exit_code = 0
    try:
        run_interview(agent, topic, read_from_terminal)
    except openai.APIConnectionError:
        print(f"\n{gateway_down(settings)}", file=sys.stderr)
        exit_code = 1
    except (openai.OpenAIError, ModelThrottledException) as error:
        print(f"\nThe model call failed: {error}", file=sys.stderr)
        exit_code = 1
    finally:
        print(f"\n\nTranscript: {save_transcript(agent, session_id)}")
        if telemetry:
            telemetry.tracer_provider.shutdown()  # Sends any traces still waiting.
            print(f"Langfuse session: {session_id}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
