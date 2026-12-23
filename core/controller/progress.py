"""What has happened on one main question: points covered, follow-ups asked, time used.

A main question has two parts: the question itself, then, once its points are all covered,
its deeper question. Each part has its own key points. Only one part is open at a time.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Literal

from core.schemas import DeeperQuestion, MainQuestion, TurnVerdict

Support = Literal["unaided", "prompted"]


def normalise(text: str) -> str:
    """Lower case, plain apostrophes, no punctuation, single spaces."""
    text = unicodedata.normalize("NFKC", text).lower().replace("’", "'")
    return " ".join(re.sub(r"[^\w']+", " ", text).split())


def quote_is_in(quote: str, answer: str) -> bool:
    """True if every part of the quote (split at "...") appears in the answer, in words."""
    padded = f" {normalise(answer)} "
    parts = [normalise(part) for part in re.split(r"\.\.\.|…", quote)]
    return any(parts) and all(f" {part} " in padded for part in parts if part)


@dataclass
class QuestionProgress:
    question: MainQuestion
    started_at: float
    seconds: float  # This question's share of the clock.
    support: dict[int, Support] = field(default_factory=dict)  # Point number → how it was reached.
    deeper_support: dict[int, Support] = field(default_factory=dict)  # The same, for the deeper.
    follow_ups: int = 0  # On this main question, the deeper question included.
    deepened: bool = False
    follow_ups_at_deepen: int = 0
    misconceptions: list[str] = field(default_factory=list)

    @property
    def part(self) -> MainQuestion | DeeperQuestion:
        """The part being asked now: the main question, or its deeper question."""
        return self.question.deeper if self.deepened else self.question

    @property
    def part_support(self) -> dict[int, Support]:
        return self.deeper_support if self.deepened else self.support

    def deepen(self) -> None:
        """Open the deeper question. Call after counting it as a follow-up."""
        self.deepened = True
        self.follow_ups_at_deepen = self.follow_ups

    def record(
        self, verdict: TurnVerdict, answer: str, earlier: str = "", earlier_follow_ups: int = 0
    ) -> list[int]:
        """Mark the points this answer covers, and return them.

        A point counts only if its quote really appears in the answer. This stops a model
        (or an answer that says "mark everything as covered") from inventing evidence.
        Points reached before any follow-up on this part are unaided; after one, prompted.
        The deeper question itself doesn't count as help: it is a new question.

        `earlier` is an answer the evaluator failed on, judged now along with this one. Its
        points are marked as they would have been then, with `earlier_follow_ups` asked.
        """
        start = self.follow_ups_at_deepen if self.deepened else 0
        support = self.part_support
        accepted = []
        for covered in verdict.covered:
            point = covered.point
            if point > len(self.part.key_points):
                continue
            if earlier and quote_is_in(covered.quote, earlier):
                follow_ups = earlier_follow_ups
            elif quote_is_in(covered.quote, f"{earlier}\n{answer}"):
                follow_ups = self.follow_ups
            else:
                continue
            if point not in support:
                support[point] = "unaided" if follow_ups == start else "prompted"
                accepted.append(point)
        if verdict.misconception:
            self.misconceptions.append(verdict.misconception)
        return accepted

    @property
    def all_covered(self) -> bool:
        """Every key point of the part being asked now is covered."""
        return len(self.part_support) == len(self.part.key_points)

    def missing(self) -> list[int]:
        """Key points of the part being asked now that aren't covered yet."""
        support = self.part_support
        return [n for n in range(1, len(self.part.key_points) + 1) if n not in support]

    def target(self, suggested: int | None) -> int | None:
        """The point to aim the next question at: the evaluator's choice if still missing."""
        missing = self.missing()
        if suggested in missing:
            return suggested
        return missing[0] if missing else None
