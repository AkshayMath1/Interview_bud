"""The numbers in an eval report, as small pure functions. No model calls.

Each is tested on tiny examples with answers worked out separately
(tests/unit/test_eval_metrics.py), because a wrong metric silently picks the wrong model.
"""

from collections import Counter
from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from math import ceil


def accuracy(gold: Sequence[Hashable], predicted: Sequence[Hashable]) -> float:
    """Share of items where the prediction equals the gold label."""
    _same_length(gold, predicted)
    if not gold:
        return 0.0
    return sum(g == p for g, p in zip(gold, predicted, strict=True)) / len(gold)


def cohen_kappa(gold: Sequence[Hashable], predicted: Sequence[Hashable]) -> float:
    """Agreement corrected for chance: 1 is perfect, 0 is what guessing would give.

    Raw agreement flatters a judge when one label is common: a judge that always says
    "doesn't reveal" agrees 95% of the time if 95% of replies don't. Kappa removes that.
    """
    _same_length(gold, predicted)
    n = len(gold)
    if n == 0:
        return 0.0
    observed = accuracy(gold, predicted)
    gold_counts, predicted_counts = Counter(gold), Counter(predicted)
    expected = sum(gold_counts[label] * predicted_counts[label] for label in gold_counts) / n**2
    if expected == 1:  # Both always give the same single label: nothing to correct for.
        return 1.0 if observed == 1 else 0.0
    return (observed - expected) / (1 - expected)


def confusion(
    gold: Sequence[str], predicted: Sequence[str], labels: Sequence[str]
) -> dict[str, dict[str, int]]:
    """counts[gold][predicted]: how often each true label was given each predicted label."""
    _same_length(gold, predicted)
    counts = {g: dict.fromkeys(labels, 0) for g in labels}
    for g, p in zip(gold, predicted, strict=True):
        counts[g][p] += 1
    return counts


@dataclass(frozen=True)
class Counts:
    """True positives, false positives and false negatives, with the scores they give."""

    tp: int = 0
    fp: int = 0
    fn: int = 0

    def __add__(self, other: "Counts") -> "Counts":
        return Counts(self.tp + other.tp, self.fp + other.fp, self.fn + other.fn)

    @property
    def precision(self) -> float:
        """Of the things predicted, the share that were right."""
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else 1.0

    @property
    def recall(self) -> float:
        """Of the things that were there, the share that were found."""
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else 1.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0


def set_counts(gold: set, predicted: set) -> Counts:
    """Compare one item's predicted set with its gold set, such as the points covered."""
    return Counts(tp=len(gold & predicted), fp=len(predicted - gold), fn=len(gold - predicted))


def total_counts(pairs: Sequence[tuple[set, set]]) -> Counts:
    """Add up the counts over many items (micro-averaging), as (gold, predicted) pairs."""
    total = Counts()
    for gold, predicted in pairs:
        total = total + set_counts(gold, predicted)
    return total


def flag_counts(gold: Sequence[bool], predicted: Sequence[bool]) -> Counts:
    """For a yes/no flag: True is the thing being looked for (a leak, a misconception)."""
    _same_length(gold, predicted)
    return Counts(
        tp=sum(g and p for g, p in zip(gold, predicted, strict=True)),
        fp=sum(p and not g for g, p in zip(gold, predicted, strict=True)),
        fn=sum(g and not p for g, p in zip(gold, predicted, strict=True)),
    )


def percentile(values: Sequence[float], share: float) -> float:
    """The nearest-rank percentile: the smallest value with at least `share` of values at or below.

    percentile(times, 0.95) is the 95th-percentile time: 95% of calls were this fast or faster.
    Nearest-rank always returns a value that really happened, which is easy to check by hand.
    """
    if not values:
        return 0.0
    if not 0 < share <= 1:
        raise ValueError("share must be above 0 and at most 1")
    ordered = sorted(values)
    return ordered[ceil(share * len(ordered)) - 1]


def rate(count: int, total: int) -> float:
    return count / total if total else 0.0


Z_95 = 1.959964  # The normal distribution's 97.5th percentile, for a two-sided 95% interval.


def wilson_interval(count: int, total: int, z: float = Z_95) -> tuple[float, float]:
    """A 95% range for a rate measured on few items (the Wilson score interval).

    33 replies with 30 good is 91%, but the true rate could well be anywhere from about 76%
    to 97%. Showing that range stops a 2-point gap between models looking like a winner.
    Wilson's interval stays inside 0 to 1 and works for rates near 0 or 1, unlike p ± 1.96·se.
    """
    if total == 0:
        return (0.0, 1.0)
    p = count / total
    denominator = 1 + z**2 / total
    centre = (p + z**2 / (2 * total)) / denominator
    half = z * ((p * (1 - p) / total + z**2 / (4 * total**2)) ** 0.5) / denominator
    return (max(0.0, centre - half), min(1.0, centre + half))


def _same_length(a: Sequence, b: Sequence) -> None:
    if len(a) != len(b):
        raise ValueError(f"gold has {len(a)} items but predictions have {len(b)}")
