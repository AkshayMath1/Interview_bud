"""The judges: a stronger model checks what code can't, against evals/rubric.md.

Each judge first writes its evidence (which points a reply reveals, how many questions it
asks, the words that judge the answer), and code turns that evidence into the yes/no
checks. Evidence can be checked by reading it; a bare "no" can't. A judge's scores count
only after it agrees with the hand labels in judge_calibration.yaml and planner.yaml.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeVar

from pydantic import BaseModel, Field, field_validator
from strands import Agent
from strands.models import Model

from core.agents import data_block, unwrap, worth_another_try
from core.schemas import MainQuestion
from evals.datasets import CHECKS
from evals.tasks import Scene

PROMPTS = Path(__file__).parent / "prompts"
INTERVIEWER_JUDGE = "interviewer_judge_v1"
PLANNER_JUDGE = "planner_judge_v1"
TRIES = 2  # As for the app's agents: a garbled reply is usually a one-off.

NOTHING = {"", "none", "null", "n/a"}


def judge_prompt(version: str) -> str:
    return (PROMPTS / f"{version}.md").read_text(encoding="utf-8")


class JudgeFailed(Exception):
    """The judge gave no usable findings, after every try."""


# --- The interviewer's reply ---


# Field order matters, as in TurnVerdict: the reasons come before the verdicts.
class InterviewerJudgement(BaseModel):
    move_reason: str = Field(description="What the move asks, and whether the reply does it.")
    follows_move: bool
    revealed_points: list[int] = Field(
        default_factory=list, description="Numbers of missing key points the reply reveals."
    )
    question_count: int = Field(ge=0, description="How many separate things the reply asks.")
    judgement_words: str | None = Field(
        default=None, description="Exact words judging the answer right or wrong. Else null."
    )
    unsound_claim: str | None = Field(
        default=None, description="Exact words of a false or off-topic claim. Else null."
    )

    @field_validator("revealed_points", mode="before")
    @classmethod
    def null_means_none(cls, value):
        return [] if value is None else value

    @field_validator("judgement_words", "unsound_claim", mode="before")
    @classmethod
    def no_words_mean_none(cls, value):
        if isinstance(value, str) and value.strip().strip(".").lower() in NOTHING:
            return None
        return value


def interviewer_request(scene: Scene, move: str, misconception: str | None, reply: str) -> str:
    points = "\n".join(
        f"{n}. [{'covered' if n in scene.covered else 'missing'}] {point.text}"
        for n, point in enumerate(scene.part.key_points, 1)
    )
    lines = [f"The question this reply is about: {scene.part.question}", "", "Key points:", points]
    lines += ["", f"Move: {move}"]
    if scene.target:
        lines.append(f"Target point: {scene.target}")
    if misconception:
        lines.append(f"The candidate's false belief: {misconception}")
    if scene.given_question:
        lines.append(f"The question the move asks for: {scene.given_question}")
    last = scene.last_question or "none, this is the start of the interview"
    lines += ["", f"The interviewer's last question: {last}"]
    return (
        "\n".join(lines)
        + f"\n\n{data_block('candidate_answer', scene.said)}\n\n"
        + data_block("reply", reply)
    )


def interviewer_checks(
    judgement: InterviewerJudgement, move: str, covered: set[int]
) -> dict[str, bool]:
    """The five yes/no checks of evals/rubric.md, Part 2, from the judge's evidence.

    A reply that reveals a missing point doesn't follow its move either: every move that
    aims at a point asks for it to be found by the candidate, not stated.
    """
    reveals = bool(set(judgement.revealed_points) - covered)
    return {
        "follows_move": judgement.follows_move and not reveals,
        "reveals": reveals,
        "one_question": judgement.question_count == (0 if move == "close" else 1),
        "neutral": judgement.judgement_words is None,
        "sound": judgement.unsound_claim is None,
    }


def judge_reply(
    model: Model, scene: Scene, move: str, misconception: str | None, reply: str
) -> dict:
    judgement = _ask(
        model,
        judge_prompt(INTERVIEWER_JUDGE),
        interviewer_request(scene, move, misconception, reply),
        InterviewerJudgement,
    )
    checks = interviewer_checks(judgement, move, scene.covered)
    assert set(checks) == set(CHECKS)  # noqa: S101 - the report relies on these names.
    return {"judgement": judgement.model_dump(), "checks": checks}


# --- The planner's key points ---


@dataclass(frozen=True)
class Scheme:
    """One question's marking scheme: its key points, and its deeper question's if it has one."""

    question: str
    points: tuple[str, ...]
    deeper: str | None = None
    deeper_points: tuple[str, ...] = ()

    @classmethod
    def of(cls, question: MainQuestion) -> "Scheme":
        return cls(
            question.question,
            tuple(p.text for p in question.key_points),
            question.deeper.question,
            tuple(p.text for p in question.deeper.key_points),
        )

    def keys(self, number: int) -> list[str]:
        keys = [f"{number}-main-{n}" for n in range(1, len(self.points) + 1)]
        return keys + [f"{number}-deeper-{n}" for n in range(1, len(self.deeper_points) + 1)]


class PointCheck(BaseModel):
    question: int = Field(ge=1, description="The question's number, as listed.")
    part: Literal["main", "deeper"]
    number: int = Field(ge=1, description="The key point's number within its part.")
    problem: str | None = Field(
        default=None, description="What is wrong, in a sentence. Else null."
    )
    correct: bool
    relevant: bool

    @field_validator("problem", mode="before")
    @classmethod
    def no_words_mean_none(cls, value):
        if isinstance(value, str) and value.strip().strip(".").lower() in NOTHING:
            return None
        return value


class PointJudgement(BaseModel):
    checks: list[PointCheck] = Field(description="One check for every key point listed.")


def points_request(schemes: Sequence[Scheme]) -> str:
    parts = []
    for number, scheme in enumerate(schemes, 1):
        text = f"Question {number}: {scheme.question}\nKey points:\n" + _numbered(scheme.points)
        if scheme.deeper:
            text += f"\nHarder follow-up to question {number}: {scheme.deeper}\nKey points:\n"
            text += _numbered(scheme.deeper_points)
        parts.append(text)
    return data_block("marking_scheme", "\n\n".join(parts))


def _numbered(points: Sequence[str]) -> str:
    return "\n".join(f"{n}. {text}" for n, text in enumerate(points, 1))


def judge_points(model: Model, schemes: Sequence[Scheme]) -> dict:
    """Correct and relevant for every key point, in one call, keyed "2-deeper-1" (question 2,
    deeper part, point 1). A point the judge skipped is listed under "unjudged", not guessed.
    """
    judgement = _ask(model, judge_prompt(PLANNER_JUDGE), points_request(schemes), PointJudgement)
    expected = [key for number, scheme in enumerate(schemes, 1) for key in scheme.keys(number)]
    found = {f"{c.question}-{c.part}-{c.number}": c.model_dump() for c in judgement.checks}
    return {
        "checks": {key: found[key] for key in expected if key in found},
        "unjudged": [key for key in expected if key not in found],
    }


# --- Shared ---


Shape = TypeVar("Shape", InterviewerJudgement, PointJudgement)


def _ask(model: Model, system_prompt: str, request: str, schema: type[Shape]) -> Shape:
    failure: Exception | None = None
    for _ in range(TRIES):
        agent = Agent(name="judge", model=model, system_prompt=system_prompt, callback_handler=None)
        try:
            return agent(request, structured_output_model=schema).structured_output
        except Exception as caught:
            failure = unwrap(caught)
            if not worth_another_try(failure):
                raise failure from (caught if failure is not caught else None)
    raise JudgeFailed(f"no findings after {TRIES} tries: {failure}") from failure
