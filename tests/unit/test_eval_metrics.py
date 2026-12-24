"""The eval's numbers, on tiny examples worked out by hand."""

import pytest

from evals.metrics import (
    Counts,
    accuracy,
    cohen_kappa,
    confusion,
    flag_counts,
    percentile,
    set_counts,
    total_counts,
    wilson_interval,
)


def test_accuracy_is_the_share_of_matches():
    assert accuracy(["a", "a", "b", "b"], ["a", "b", "b", "b"]) == 0.75


def test_kappa_removes_the_agreement_guessing_would_give():
    # Observed 3/4. Gold is a,a,b,b; predicted a,b,b,b. Chance of agreeing on a: 2/4 * 1/4,
    # on b: 2/4 * 3/4, so 0.5 in all. Kappa = (0.75 - 0.5) / (1 - 0.5) = 0.5.
    assert cohen_kappa(["a", "a", "b", "b"], ["a", "b", "b", "b"]) == 0.5


def test_kappa_of_always_saying_the_common_label_is_zero():
    gold = [False] * 9 + [True]
    assert accuracy(gold, [False] * 10) == 0.9
    assert cohen_kappa(gold, [False] * 10) == 0.0


def test_kappa_when_both_only_ever_give_one_label():
    assert cohen_kappa(["a", "a"], ["a", "a"]) == 1.0


def test_lengths_must_match():
    with pytest.raises(ValueError, match="2 items"):
        accuracy(["a", "b"], ["a"])


def test_confusion_counts_gold_against_predicted():
    counts = confusion(["a", "a", "b"], ["a", "b", "b"], ["a", "b"])
    assert counts == {"a": {"a": 1, "b": 1}, "b": {"a": 0, "b": 1}}


def test_points_found_give_precision_recall_and_f1():
    counts = set_counts(gold={1, 2}, predicted={2, 3})
    assert counts == Counts(tp=1, fp=1, fn=1)
    assert (counts.precision, counts.recall, counts.f1) == (0.5, 0.5, 0.5)


def test_counts_add_up_over_items():
    total = total_counts([({1, 2}, {1, 2}), ({3}, set()), (set(), {1})])
    assert total == Counts(tp=2, fp=1, fn=1)
    assert total.f1 == pytest.approx(2 / 3)


def test_nothing_to_find_and_nothing_found_is_perfect():
    assert (Counts().precision, Counts().recall, Counts().f1) == (1.0, 1.0, 1.0)


def test_flag_counts_treat_true_as_the_thing_looked_for():
    assert flag_counts([True, True, False, False], [True, False, True, False]) == Counts(1, 1, 1)


def test_percentile_is_a_value_that_really_happened():
    times = list(range(1, 21))  # 1 to 20 seconds
    assert percentile(times, 0.95) == 19  # 19 of the 20 (95%) are at or below 19
    assert percentile([4, 1, 3, 2], 0.5) == 2
    assert percentile([], 0.95) == 0.0


def test_wilson_interval():
    low, high = wilson_interval(8, 10)
    assert (round(low, 4), round(high, 4)) == (0.4902, 0.9433)
    low, high = wilson_interval(30, 33)
    assert (round(low, 2), round(high, 2)) == (0.76, 0.97)  # The docstring's example.
    assert wilson_interval(0, 33)[0] == 0.0
    assert wilson_interval(0, 0) == (0.0, 1.0)
