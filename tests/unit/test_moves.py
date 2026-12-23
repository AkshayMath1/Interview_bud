"""The next-move table, row by row. Plain data in, a rule out: no model, no network."""

import pytest

from core.controller import MAX_FOLLOW_UPS, Move, Situation, decide


def situation(**changes) -> Situation:
    """A fresh first answer with plenty of time. Each test changes only what it is about."""
    values = {
        "session_seconds_left": 1200,
        "question_seconds_left": 300,
        "follow_ups_used": 0,
        "deepened": False,
        "answer_type": "partial",
    }
    return Situation(**{**values, **changes})


@pytest.mark.parametrize(
    ("changes", "move", "rule"),
    [
        ({"answer_type": "full", "all_points_covered": True}, Move.DEEPEN, "full"),
        (
            {"answer_type": "full", "all_points_covered": True, "deepened": True},
            Move.MOVE_ON,
            "deeper question covered",
        ),
        ({"answer_type": "partial"}, Move.PROBE, "partial"),
        ({"answer_type": "vague"}, Move.MAKE_CONCRETE, "vague"),
        ({"answer_type": "misconception"}, Move.COUNTEREXAMPLE, "misconception"),
        ({"answer_type": "stuck"}, Move.SCAFFOLD, "stuck"),
        ({"speech_confidence": 0.48, "answer_type": None}, Move.CLARIFY, "speech unclear"),
        ({"answer_type": None}, Move.PROBE, "answer not judged"),
        ({"follow_ups_used": MAX_FOLLOW_UPS}, Move.MOVE_ON, "follow-ups used up"),
        ({"question_seconds_left": 0}, Move.MOVE_ON, "question time is up"),
        ({"session_seconds_left": 0}, Move.MOVE_ON, "session time is up"),
    ],
)
def test_each_row_of_the_move_table(changes, move, rule):
    chosen = decide(situation(**changes))

    assert (chosen.move, chosen.name) == (move, rule)


def test_evaluator_says_full_but_quotes_did_not_check_out():
    # The evaluator's label isn't trusted on its own: only checked points count.
    assert decide(situation(answer_type="full", all_points_covered=False)).move is Move.PROBE


def test_a_wrong_belief_is_fixed_before_missing_points():
    assert decide(situation(answer_type="misconception", all_points_covered=True)).move is (
        Move.COUNTEREXAMPLE
    )


def test_clear_speech_is_not_clarified():
    assert decide(situation(speech_confidence=0.70)).move is Move.PROBE


@pytest.mark.parametrize(
    ("changes", "rule"),
    [
        # Time beats everything, even unclear speech.
        ({"session_seconds_left": 0, "speech_confidence": 0.3}, "session time is up"),
        # Unclear speech is asked again even when follow-ups are used up: it never counted.
        ({"speech_confidence": 0.3, "follow_ups_used": MAX_FOLLOW_UPS}, "speech unclear"),
        # The follow-up limit beats a good answer: no extra deepen after three.
        (
            {"follow_ups_used": MAX_FOLLOW_UPS, "answer_type": "full", "all_points_covered": True},
            "follow-ups used up",
        ),
    ],
)
def test_rules_are_checked_in_order(changes, rule):
    assert decide(situation(**changes)).name == rule
