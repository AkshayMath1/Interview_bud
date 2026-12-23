"""Step 3's "done when": the six answer types from the plan get the right move, run after run.

Uses the real evaluator (through the gateway) and the real controller. The interviewer is a
stand-in, because only the move is checked here, not its wording.

Usage:
  uv run python -m scripts.check_moves            # 3 runs
  uv run python -m scripts.check_moves --runs 5
"""

import argparse
import sys
from uuid import uuid4

from core.agents.evaluator import evaluate_answer
from core.controller import Move
from core.models import create_backup_model, create_model
from core.schemas import DeeperQuestion, InterviewPlan, KeyPoint, MainQuestion
from core.session import InterviewSession
from core.settings import get_settings
from core.tracing import setup_tracing

STAMPEDE = MainQuestion(
    question=(
        "A popular key in your Redis cache expires while 5,000 requests a second are reading "
        "it. What happens next?"
    ),
    key_points=[
        KeyPoint(text="All readers miss the cache at the same moment.", giveaways=["all miss"]),
        KeyPoint(text="They all send the same query to the database.", giveaways=["same query"]),
        KeyPoint(
            text="Only one request should rebuild the key, behind a lock.",
            giveaways=["lock", "single flight"],
        ),
    ],
    deeper=DeeperQuestion(
        question=(
            "The request holding the lock crashes before it rebuilds the key. What happens to "
            "the requests waiting for it?"
        ),
        key_points=[
            KeyPoint(
                text="The lock needs a timeout, so a crashed holder can't block others.",
                giveaways=["timeout"],
            ),
            KeyPoint(
                text="Waiting requests can be served the old value meanwhile.", giveaways=["stale"]
            ),
        ],
    ),
)
# The other three questions are never reached; a plan needs at least four.
PLAN = InterviewPlan(questions=[STAMPEDE] * 4)

# Name, answer, speech confidence, expected move. From the plan's "See one turn" section.
CASES = [
    (
        "Partly right",
        "The requests go to the database instead, so everything gets slower.",
        None,
        Move.PROBE,
    ),
    (
        "Complete",
        "They all miss together and hit Postgres with the same query. I'd let one request "
        "rebuild it behind a lock, and add jitter to the TTLs.",
        None,
        Move.DEEPEN,
    ),
    (
        "Misconception",
        "Redis keeps returning the old value until a new one is written.",
        None,
        Move.COUNTEREXAMPLE,
    ),
    ("Vague", "It depends. There might be some load issues, I guess.", None, Move.MAKE_CONCRETE),
    ("Stuck", "I'm not sure. I haven't dealt with that.", None, Move.SCAFFOLD),
    (
        "Unclear audio",
        "The radius key gets a victim and the post grass takes it.",
        0.48,
        Move.CLARIFY,
    ),
]


class StandInInterviewer:
    """Says the same safe line every time. Only the controller's move is under test."""

    def ask(self, message: str) -> str:
        return "Go on?"

    def take_back(self) -> None: ...

    def add(self, message: str, reply: str) -> None: ...


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=3)
    runs = parser.parse_args().runs

    settings = get_settings()
    telemetry = setup_tracing(settings)
    model = create_model(settings, "evaluator")
    backup = create_backup_model(settings)
    failures = 0
    print(f"{'Answer':<15}{'Expected':<16}Got, run by run")
    for name, answer, confidence, expected in CASES:
        got = []
        for _ in range(runs):
            session = InterviewSession(
                PLAN,
                StandInInterviewer(),
                lambda item: evaluate_answer(model, item, backup),
                str(uuid4()),
            )
            session.start("Redis caching")
            turn = session.answer(answer, confidence)
            verdict = turn.verdict.answer_type if turn.verdict else "-"
            got.append(f"{turn.move} ({verdict}, points {turn.accepted_points or '-'})")
            failures += turn.move != expected
        print(f"{name:<15}{expected.value:<16}" + " | ".join(got))

    if telemetry:
        telemetry.tracer_provider.shutdown()
    total = len(CASES) * runs
    print(f"\n{total - failures} of {total} right." + (" Done." if not failures else ""))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
