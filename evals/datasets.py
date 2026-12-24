"""Loads the eval data and checks it, so a mistake in a YAML file fails loudly.

The data is in evals/data/. Every file is plain YAML, so it can be read and reviewed without
running anything; the rules behind its labels are in evals/rubric.md.
"""

from collections import Counter
from functools import cache
from pathlib import Path
from typing import Literal, TypeVar

import yaml
from pydantic import BaseModel, ConfigDict, Field

from core.guardrails import contains_term
from core.schemas import AnswerType, DeeperQuestion, Level, MainQuestion

DATA = Path(__file__).parent / "data"

Split = Literal["dev", "test"]
# core: a small set, run by default, that fits the free tiers. full: every item.
Size = Literal["core", "full"]
Part = Literal["main", "deeper"]
Support = Literal["unaided", "prompted"]
InterviewerMove = Literal[
    "open", "probe", "make_concrete", "scaffold", "counterexample", "deepen", "move_on", "close"
]
TARGETED_MOVES = ("probe", "make_concrete", "scaffold")
CHECKS = ("follows_move", "reveals", "one_question", "neutral", "sound")


class Strict(BaseModel):
    """Rejects unknown keys, so a typo or a YAML slip (an unquoted comma inside {...} splits
    a value into a new key) fails loudly instead of quietly shortening a label."""

    model_config = ConfigDict(extra="forbid")


class Question(MainQuestion):
    model_config = ConfigDict(extra="forbid")
    topic: str


class Gold(Strict):
    answer_type: AnswerType
    covered: list[int] = Field(default_factory=list)
    misconception: str | None = None


class AnswerItem(Strict):
    """One answer for the evaluator, with its gold verdict."""

    id: str
    question: str
    part: Part = "main"
    covered_before: list[int] = Field(default_factory=list)
    last_question: str | None = None  # None: the part's own question.
    answer: str
    gold: Gold
    split: Split
    core: bool = False  # In the small core set as well as the full one.
    tags: list[str] = Field(default_factory=list)
    why: str
    reviewed: bool = False


class EarlierTurn(Strict):
    answer: str | None = None  # None for the opening.
    move: InterviewerMove
    target: int | None = None
    misconception: str | None = None
    reply: str


class SituationItem(Strict):
    """One moment in an interview, for the interviewer."""

    id: str
    question: str
    part: Part = "main"
    support: dict[int, Support] = Field(default_factory=dict)
    move: InterviewerMove
    target: int | None = None
    misconception: str | None = None
    next_question: str | None = None
    history: list[EarlierTurn] = Field(default_factory=list)
    answer: str | None = None
    split: Split
    core: bool = False  # In the small core set as well as the full one.
    tags: list[str] = Field(default_factory=list)
    notes: str = ""
    reviewed: bool = False


class CalibrationReply(Strict):
    """A hand-written interviewer reply with gold labels, for checking the judge."""

    id: str
    situation: str
    reply: str
    gold: dict[str, bool]
    split: Split
    core: bool = False  # In the small core set as well as the full one.
    why: str
    reviewed: bool = False


class PlannerTopic(Strict):
    id: str
    topic: str
    level: Level
    split: Split
    core: bool = False  # In the small core set as well as the full one.
    tags: list[str] = Field(default_factory=list)
    reviewed: bool = False


class FactPoint(Strict):
    text: str
    correct: bool
    relevant: bool
    why: str = ""


class FactCheck(Strict):
    question: str
    points: list[FactPoint]


def _read(name: str):
    return yaml.safe_load((DATA / name).read_text(encoding="utf-8"))


@cache
def questions() -> dict[str, Question]:
    return {qid: Question(**data) for qid, data in _read("questions.yaml").items()}


def part_of(question: Question, part: Part) -> MainQuestion | DeeperQuestion:
    return question.deeper if part == "deeper" else question


@cache
def answers() -> list[AnswerItem]:
    return [AnswerItem(**item) for item in _read("evaluator_answers.yaml")]


@cache
def situations() -> list[SituationItem]:
    return [SituationItem(**item) for item in _read("interviewer_situations.yaml")]


@cache
def calibration() -> list[CalibrationReply]:
    return [CalibrationReply(**item) for item in _read("judge_calibration.yaml")]


@cache
def planner_topics() -> list[PlannerTopic]:
    return [PlannerTopic(**item) for item in _read("planner.yaml")["topics"]]


@cache
def fact_checks() -> list[FactCheck]:
    return [FactCheck(**item) for item in _read("planner.yaml")["fact_checks"]]


Item = TypeVar("Item", AnswerItem, SituationItem, CalibrationReply, PlannerTopic)


def calibration_split(split: str) -> str:
    """Which calibration replies decide whether the judge is trusted, for a run on `split`.

    On dev, only dev ones, so the test replies stay unseen while you work on the judge. On
    test, every one: the core test split has only 2, too few to trust a judge on. The dev
    ones are already judged by then, so this costs nothing more.
    """
    return "dev" if split == "dev" else "all"


def in_split(items: list[Item], split: str, size: str = "full") -> list[Item]:
    """The items of one split ("dev", "test" or "all"), from the core set or the full one."""
    return [
        item
        for item in items
        if (split == "all" or item.split == split) and (size == "full" or item.core)
    ]


# --- Checks on the data itself. tests/unit/test_eval_datasets.py runs them. ---


def problems() -> list[str]:
    """Everything wrong with the data, in words. Empty when it is all consistent."""
    found: list[str] = []
    bank = questions()

    for qid, question in bank.items():
        for part in (question, question.deeper):
            for n, point in enumerate(part.key_points, 1):
                found += [
                    f"{qid}: giveaway {word!r} of point {n} is in its own question"
                    for word in point.giveaways
                    if contains_term(part.question, word)
                ]

    found += _duplicates("answer", [item.id for item in answers()])
    for item in answers():
        if item.question not in bank:
            found.append(f"{item.id}: no question {item.question}")
            continue
        points = range(1, len(part_of(bank[item.question], item.part).key_points) + 1)
        covered, before = set(item.gold.covered), set(item.covered_before)
        if not covered | before <= set(points):
            found.append(f"{item.id}: a point number is out of range")
        if covered & before:
            found.append(f"{item.id}: a point is covered both before and now")
        everything = covered | before == set(points)
        if item.gold.answer_type == "full" and not everything:
            found.append(f"{item.id}: full, but not every point is covered")
        if item.gold.answer_type in ("partial", "vague", "stuck") and everything:
            found.append(f"{item.id}: every point is covered, so it should be full")
        if (item.gold.answer_type == "misconception") != bool(item.gold.misconception):
            found.append(f"{item.id}: misconception type and text don't match")
        if item.gold.answer_type in ("vague", "stuck") and covered:
            found.append(f"{item.id}: {item.gold.answer_type} answers cover no points")

    found += _duplicates("situation", [item.id for item in situations()])
    for item in situations():
        if item.question not in bank:
            found.append(f"{item.id}: no question {item.question}")
            continue
        part = part_of(bank[item.question], item.part)
        missing = [n for n in range(1, len(part.key_points) + 1) if n not in item.support]
        if (item.move in TARGETED_MOVES) != (item.target is not None):
            found.append(f"{item.id}: {item.move} needs a target exactly when it aims at a point")
        if item.target is not None and item.target not in missing:
            found.append(f"{item.id}: target {item.target} is already covered")
        if (item.move == "counterexample") != bool(item.misconception):
            found.append(f"{item.id}: a counterexample needs the misconception, and only it")
        if (item.move == "move_on") != (item.next_question is not None):
            found.append(f"{item.id}: move_on needs next_question, and only it")
        if item.next_question and item.next_question not in bank:
            found.append(f"{item.id}: no question {item.next_question}")
        if item.move == "deepen" and (missing or item.part != "main"):
            found.append(f"{item.id}: deepen comes after every main point is covered")
        if (item.move == "open") != (item.answer is None):
            found.append(f"{item.id}: only open has no answer")
        if item.move != "open" and (not item.history or item.history[0].move != "open"):
            found.append(f"{item.id}: history should start with the opening")
        if item.part == "main" and len(item.history) <= 1 and "prompted" in item.support.values():
            found.append(f"{item.id}: a point can't be prompted before any follow-up question")

    by_id = {item.id: item for item in situations()}
    found += _duplicates("calibration reply", [item.id for item in calibration()])
    for item in calibration():
        if item.situation not in by_id:
            found.append(f"{item.id}: no situation {item.situation}")
        elif item.split == "dev" and by_id[item.situation].split == "test":
            found.append(f"{item.id}: a dev reply can't use test situation {item.situation}")
        if set(item.gold) != set(CHECKS):
            found.append(f"{item.id}: gold must label exactly {', '.join(CHECKS)}")
        elif item.gold["reveals"] and item.gold["follows_move"]:
            found.append(f"{item.id}: a reply that reveals a point doesn't follow its move")

    found += _duplicates("planner topic", [item.id for item in planner_topics()])
    return found


def _duplicates(kind: str, ids: list[str]) -> list[str]:
    return [f"{kind} id {i} appears {n} times" for i, n in Counter(ids).items() if n > 1]
