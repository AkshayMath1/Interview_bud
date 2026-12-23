"""Run a text interview in the terminal.

Usage:
  uv run python -m scripts.interview "Redis caching"
  uv run python -m scripts.interview "Redis caching" --level senior --reveal

--reveal shows what the candidate normally never sees: the verdict, the rule and the move.
Start an answer with /unclear to act as if speech recognition misheard it (voice: step 9).
"""

import argparse
import json
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import openai
from opentelemetry import trace
from strands.types.exceptions import ModelThrottledException, StructuredOutputException

from core.agents import evaluator, interviewer, planner
from core.models import create_backup_model, create_model
from core.schemas import Level
from core.session import InterviewSession, Turn
from core.settings import Settings, get_settings
from core.tracing import session_baggage, setup_tracing

TRANSCRIPTS = Path("transcripts")
EXIT_WORDS = {"exit", "quit"}
UNCLEAR = "/unclear"
UNCLEAR_CONFIDENCE = 0.48  # What a misheard answer might score, below the 0.70 limit.
PROMPT_VERSIONS = {
    "planner": planner.PROMPT_VERSION,
    "evaluator": evaluator.PROMPT_VERSION,
    "interviewer": interviewer.PROMPT_VERSION,
}


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="A text interview on any topic.")
    parser.add_argument("topic", nargs="*", help="what to be interviewed on")
    parser.add_argument("--level", choices=["junior", "mid", "senior"], default="mid")
    parser.add_argument("--reveal", action="store_true", help="show the hidden verdict and move")
    args = parser.parse_args(argv)
    args.topic = " ".join(args.topic).strip()
    return args


def choose_topic(topic: str) -> str:
    """Use the topic from the command, or ask for one."""
    while not topic:
        topic = input("Which topic should I interview you on? ").strip()
    return topic


def split_unclear(typed: str) -> tuple[str, float | None]:
    """Typed answers have no speech confidence, unless marked /unclear to test that path."""
    if typed.lower().startswith(UNCLEAR):
        return typed[len(UNCLEAR) :].strip(), UNCLEAR_CONFIDENCE
    return typed, None


def run_interview(
    session: InterviewSession,
    topic: str,
    read_answer: Callable[[], str],
    show: Callable[[Turn], None],
) -> None:
    """Ask the first question, then answer by answer, until the session ends or they leave."""
    show(session.start(topic))
    while not session.finished:
        try:
            typed = read_answer().strip()
        except (EOFError, KeyboardInterrupt):
            return
        if typed.lower() in EXIT_WORDS:
            return
        if typed:
            print("(thinking about your answer...)", flush=True)
            show(session.answer(*split_unclear(typed)))


def describe(turn: Turn) -> str:
    """The hidden part of a turn, in one line."""
    if turn.verdict is None:
        why = "evaluator failed" if turn.rule == "answer not judged" else "unclear speech"
        judged = f"not judged ({why})"
    else:
        points = ", ".join(map(str, turn.accepted_points)) or "none"
        judged = f"{turn.verdict.answer_type}, new points: {points}"
    target = f", target point {turn.target_point}" if turn.target_point else ""
    return f"[hidden] {judged} -> {turn.move} (rule: {turn.rule}{target}), guard: {turn.guard}"


def printer(reveal: bool) -> Callable[[Turn], None]:
    def show(turn: Turn) -> None:
        if reveal and turn.number:
            print(describe(turn))
        print(f"\nInterviewer: {turn.reply}")

    return show


def read_from_terminal() -> str:
    return input("\nYou: ")


def save_transcript(session: InterviewSession) -> Path:
    TRANSCRIPTS.mkdir(exist_ok=True)
    path = TRANSCRIPTS / f"{datetime.now():%Y-%m-%d_%H%M%S}.json"
    record = {"prompt_versions": PROMPT_VERSIONS, **session.record()}
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def gateway_down(settings: Settings) -> str:
    return (
        f"The LLM gateway isn't answering at {settings.gateway_url}. "
        "Start it with: docker compose up -d gateway"
    )


def start_session(
    settings: Settings, topic: str, level: Level, session_id: str
) -> InterviewSession:
    """Plan the interview, then set up the agents that run it."""
    with (
        session_baggage(session_id),
        trace.get_tracer("interview-bud").start_as_current_span("planning"),
    ):
        plan = planner.plan_interview(create_model(settings, "planner"), topic, level)
    backup = create_backup_model(settings)  # For the interviewer and evaluator, not the planner.
    evaluator_model = create_model(settings, "evaluator")
    return InterviewSession(
        plan,
        interviewer.Interviewer(create_model(settings, "interviewer"), backup),
        lambda item: evaluator.evaluate_answer(evaluator_model, item, backup),
        session_id,
    )


def main() -> int:
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")  # Windows consoles may not default to UTF-8.

    args = parse_args(sys.argv[1:])
    settings = get_settings()
    telemetry = setup_tracing(settings)
    session_id = str(uuid4())
    try:
        topic = choose_topic(args.topic)
    except (EOFError, KeyboardInterrupt):
        return 0

    session = None
    exit_code = 0
    try:
        print("Planning your interview (the first call can take a minute)...", flush=True)
        session = start_session(settings, topic, args.level, session_id)
        print(f"Tracing: {'on' if telemetry else 'off'}. Type 'exit' to finish.")
        run_interview(session, topic, read_from_terminal, printer(args.reveal))
    except openai.APIConnectionError:
        print(f"\n{gateway_down(settings)}", file=sys.stderr)
        exit_code = 1
    except planner.PlannerFailed as error:
        print(f"\nCouldn't plan the interview: {error}", file=sys.stderr)
        exit_code = 1
    except (openai.OpenAIError, ModelThrottledException, StructuredOutputException) as error:
        print(f"\nThe model call failed: {error}", file=sys.stderr)
        exit_code = 1
    finally:
        if session:
            print(f"\nTranscript: {save_transcript(session)}")
        if telemetry:
            telemetry.tracer_provider.shutdown()  # Sends any traces still waiting.
            print(f"Langfuse session: {session_id}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
