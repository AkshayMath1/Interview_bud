"""Run a text interview in the terminal.

Usage:
  uv run python -m scripts.interview "Redis caching"
  uv run python -m scripts.interview "Redis caching" --level senior --reveal

--reveal shows what the candidate normally never sees: the verdict, the rule and the move.
Start an answer with /unclear to act as if speech recognition misheard it (voice: step 9).
"""

import argparse
import json
import logging
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import openai
from opentelemetry import trace
from strands.types.exceptions import (
    MCPClientInitializationError,
    ModelThrottledException,
    StructuredOutputException,
)

from core import interview_db, knowledge, uploads
from core.agents import evaluator, interviewer, planner
from core.controller import Clock
from core.controller.saving import SavedInterview
from core.models import create_backup_model, create_model
from core.schemas import Level
from core.session import InterviewSession, Turn
from core.settings import Settings, get_settings
from core.tracing import session_baggage, setup_tracing

TRANSCRIPTS = Path("transcripts")
EXIT_WORDS = {"exit", "quit"}
UNCLEAR = "/unclear"
UNCLEAR_CONFIDENCE = 0.48  # What a misheard answer might score, below the 0.70 limit.
# At the end, how long to wait for saves still queued while the database was away. The
# transcript file has the whole interview either way.
FINAL_SAVE_WAIT_SECONDS = 30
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
) -> bool:
    """Ask the first question, then answer by answer, until the session ends or they leave.

    Returns True if the interview finished, False if the candidate left.
    """
    show(session.start(topic))
    while not session.finished:
        try:
            typed = read_answer().strip()
        except (EOFError, KeyboardInterrupt):
            return False
        if typed.lower() in EXIT_WORDS:
            return False
        if typed:
            print("(thinking about your answer...)", flush=True)
            show(session.answer(*split_unclear(typed)))
    return True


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


def database_down(settings: Settings) -> str:
    return (
        f"The interview database isn't answering at {settings.interview_db_url}. "
        "Start it with: docker compose up -d"
    )


def start_session(
    settings: Settings, topic: str, level: Level, session_id: str, store: SavedInterview
) -> InterviewSession:
    """Plan the interview, record the session, then set up the agents that run it."""
    clock = Clock()
    with (
        session_baggage(session_id),
        trace.get_tracer("interview-bud").start_as_current_span("planning"),
    ):
        mine = candidate_files(settings, topic)
        found = knowledge.grounding_for(settings, topic)
        passages = found.passages if found else []
        plan = planner.plan_interview(
            create_model(settings, "planner"),
            topic,
            level,
            passages,
            resume=mine.resume,
            job=mine.job,
            parts=mine.parts,
        )
        plan = planner.drop_unknown_sources(plan, passages, mine.parts)
        plan = planner.attach_references(plan, passages, mine.parts)
        store.start(topic, level, PROMPT_VERSIONS, clock.session_seconds)
    if settings.grounding == "docs":
        print(grounding_note(settings, found), flush=True)
    print(mix_note(plan, mine), flush=True)
    backup = create_backup_model(settings)  # For the interviewer and evaluator, not the planner.
    evaluator_model = create_model(settings, "evaluator")
    return InterviewSession(
        plan,
        interviewer.Interviewer(create_model(settings, "interviewer"), backup),
        lambda item: evaluator.evaluate_answer(evaluator_model, item, backup),
        session_id,
        clock=clock,
        store=store,
    )


def candidate_files(settings: Settings, topic: str) -> uploads.PlanningInputs:
    """Bring the stored files up to date with the folders, then get what the planner uses.

    Without the uploads door's key, or with the door away, the interview goes on from the
    topic alone, and says so if there were files to use.
    """
    if not settings.uploads_key.get_secret_value():
        if uploads.has_files(settings):
            print("Your files weren't used: set UPLOADS_KEY in .env (see .env.example).")
        return uploads.PlanningInputs()
    try:
        with uploads.UploadsDoor(settings) as door:
            report = uploads.sync(settings, door)
            print(sync_note(report), flush=True)
            mine = uploads.for_planning(door, topic)
    except uploads.UploadsUnavailable as error:
        if uploads.has_files(settings):
            print(f"Your files weren't used: {error}. Start it with: docker compose up -d")
        return uploads.PlanningInputs()
    for line in mine.used:
        print(f"Using your {line}")
    return mine


def sync_note(report: uploads.SyncReport) -> str:
    """What changed in the stored files, in a few lines."""
    counts = [f"{len(report.added)} read", f"{len(report.removed)} removed"]
    lines = [f"Your files: {', '.join(counts)}, {report.unchanged} unchanged."]
    lines += [f"  Couldn't use {failure}" for failure in report.failed]
    lines += [f"  {note}" for note in report.notes]
    return "\n".join(lines)


def mix_note(plan, mine: uploads.PlanningInputs) -> str:
    """Where the questions come from, as code asked for and as the plan came out."""
    wanted = planner.question_mix(mine.resume is not None, mine.job is not None)
    line = f"Questions: {planner.mix_text(planner.mix_of(plan))}."
    if not planner.keeps_to_mix(plan, wanted):
        line += f" (Asked for {planner.mix_text(wanted)}; the planner didn't keep to it.)"
    return line


def grounding_note(settings: Settings, found) -> str:
    """With GROUNDING=docs (step 6a), one line on what the trusted docs gave."""
    if found is None:
        return "Not grounded: the trusted docs couldn't be reached. Verify the questions."
    if not found.grounded:
        return "Not grounded: the trusted docs don't cover this topic. Verify the questions."
    pages = sorted({p.link for p in found.passages})
    return f"Grounded in {len(found.passages)} passages from:\n" + "\n".join(
        f"  {link}" for link in pages
    )


def report_saving(store: SavedInterview, session_id: str) -> None:
    """Wait for the last saves, then say whether everything reached the database."""
    if store.waiting:
        print("(saving the last turns...)", flush=True)
    left = store.close(FINAL_SAVE_WAIT_SECONDS)
    if left:
        print(
            f"{left} saves didn't reach the interview database. The transcript file has the "
            "whole interview.",
            file=sys.stderr,
        )
    for refusal in store.refused:
        print(f"Not saved: {refusal}", file=sys.stderr)
    if not left and not store.refused:
        print(f"Saved. See it with: uv run python -m scripts.show_session {session_id}")


def main() -> int:
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")  # Windows consoles may not default to UTF-8.

    args = parse_args(sys.argv[1:])
    # While the database is down, Strands logs a full traceback for every save that fails.
    # Saving already reports each one in a line, so keep the candidate's screen readable.
    logging.getLogger("strands.tools.mcp.mcp_client").setLevel(logging.CRITICAL)
    settings = get_settings()
    telemetry = setup_tracing(settings)
    session_id = str(uuid4())
    try:
        topic = choose_topic(args.topic)
    except (EOFError, KeyboardInterrupt):
        return 0

    # Connect to the database first: an interview that can't be saved isn't started.
    try:
        database = interview_db.controller_client(settings).start()
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    except MCPClientInitializationError:
        print(database_down(settings), file=sys.stderr)
        return 1
    store = SavedInterview(interview_db.ToolCaller(database, session_id))

    session = None
    exit_code = 0
    try:
        print("Planning your interview (the first call can take a minute)...", flush=True)
        session = start_session(settings, topic, args.level, session_id, store)
        print(f"Tracing: {'on' if telemetry else 'off'}. Type 'exit' to finish.")
        if not run_interview(session, topic, read_from_terminal, printer(args.reveal)):
            store.end("left", "candidate left")
    except openai.APIConnectionError:
        print(f"\n{gateway_down(settings)}", file=sys.stderr)
        store.end("failed", "gateway down")
        exit_code = 1
    except planner.PlannerFailed as error:
        print(f"\nCouldn't plan the interview: {error}", file=sys.stderr)
        exit_code = 1
    except (openai.OpenAIError, ModelThrottledException, StructuredOutputException) as error:
        print(f"\nThe model call failed: {error}", file=sys.stderr)
        store.end("failed", "model call failed")
        exit_code = 1
    finally:
        if session:
            print(f"\nTranscript: {save_transcript(session)}")
            report_saving(store, session_id)
        database.stop(None, None, None)
        if telemetry:
            telemetry.tracer_provider.shutdown()  # Sends any traces still waiting.
            print(f"Langfuse session: {session_id}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
