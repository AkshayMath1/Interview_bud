"""The next-move table. Plain rules, checked in order; the first that matches decides.

The model judges the answer (the evaluator). This code decides what happens next, so the
interview is predictable, ends on time and can be tested without a model.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from core.schemas import AnswerType

MAX_FOLLOW_UPS = 3
MIN_SPEECH_CONFIDENCE = 0.70  # Below this the transcript can't be trusted (speech: step 9).


class Move(StrEnum):
    DEEPEN = "deepen"
    PROBE = "probe"
    MAKE_CONCRETE = "make_concrete"
    COUNTEREXAMPLE = "counterexample"
    SCAFFOLD = "scaffold"
    CLARIFY = "clarify"
    MOVE_ON = "move_on"


@dataclass(frozen=True)
class Situation:
    """Everything the rules may look at. The answer itself is not here: only the verdict."""

    session_seconds_left: float
    question_seconds_left: float
    follow_ups_used: int
    deepened: bool
    speech_confidence: float | None = None  # None for typed answers.
    answer_type: AnswerType | None = None  # None when the answer wasn't evaluated.
    all_points_covered: bool = False  # Of the part being asked: main or deeper question.


@dataclass(frozen=True)
class Rule:
    name: str
    applies: Callable[[Situation], bool]
    move: Move


RULES: tuple[Rule, ...] = (
    Rule("session time is up", lambda s: s.session_seconds_left <= 0, Move.MOVE_ON),
    Rule(
        "speech unclear",
        lambda s: s.speech_confidence is not None and s.speech_confidence < MIN_SPEECH_CONFIDENCE,
        Move.CLARIFY,
    ),
    Rule("question time is up", lambda s: s.question_seconds_left <= 0, Move.MOVE_ON),
    Rule("follow-ups used up", lambda s: s.follow_ups_used >= MAX_FOLLOW_UPS, Move.MOVE_ON),
    # The evaluator failed every try, so there is no verdict to act on: probe the first
    # missing point. The failed answer is judged again with the next one.
    Rule("answer not judged", lambda s: s.answer_type is None, Move.PROBE),
    # A wrong belief is fixed before probing for missing points.
    Rule("misconception", lambda s: s.answer_type == "misconception", Move.COUNTEREXAMPLE),
    # After a deepen, "all points covered" means the deeper question's own points.
    Rule("deeper question covered", lambda s: s.all_points_covered and s.deepened, Move.MOVE_ON),
    Rule("full", lambda s: s.all_points_covered, Move.DEEPEN),
    Rule("vague", lambda s: s.answer_type == "vague", Move.MAKE_CONCRETE),
    Rule("stuck", lambda s: s.answer_type == "stuck", Move.SCAFFOLD),
    # Also catches "full" from the evaluator when some of its quotes didn't check out.
    Rule("partial", lambda s: True, Move.PROBE),
)


def decide(situation: Situation) -> Rule:
    """Return the first rule that applies. The last rule always applies."""
    return next(rule for rule in RULES if rule.applies(situation))
