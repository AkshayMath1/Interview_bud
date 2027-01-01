"""The eval data is consistent: labels follow the rubric's hard rules, and the splits hold."""

from collections import Counter

from evals.config import load_config, provider
from evals.datasets import (
    CHECKS,
    answers,
    calibration,
    fact_checks,
    in_split,
    planner_topics,
    problems,
    questions,
    situations,
)


def test_the_data_has_no_problems():
    assert problems() == []


def test_twelve_answers_of_each_type():
    kinds = Counter(item.gold.answer_type for item in answers())
    assert kinds == dict.fromkeys(["full", "partial", "vague", "misconception", "stuck"], 12)


def test_about_a_third_of_each_set_is_held_out():
    for items in (answers(), situations(), calibration()):
        held_out = sum(item.split == "test" for item in items) / len(items)
        assert 0.25 <= held_out <= 0.40


def test_every_answer_type_appears_in_the_test_split():
    kinds = {item.gold.answer_type for item in answers() if item.split == "test"}
    assert len(kinds) == 5


def test_fifty_situations_cover_every_move():
    moves = Counter(item.move for item in situations())
    assert len(situations()) == 50
    assert set(moves) == {
        "open", "probe", "make_concrete", "scaffold", "counterexample", "deepen", "move_on", "close"
    }  # fmt: skip


def test_a_judge_that_always_says_yes_fails_every_check():
    for check in CHECKS:
        bad = sum(item.gold[check] == (check == "reveals") for item in calibration())
        assert bad >= 5, check


def test_twelve_questions_with_three_key_points_each():
    assert len(questions()) == 12
    assert all(len(q.key_points) == 3 for q in questions().values())


def test_planner_data():
    assert len(planner_topics()) == 8
    points = [p for check in fact_checks() for p in check.points]
    assert any(not p.correct for p in points) and any(not p.relevant for p in points)


def test_the_core_set_keeps_every_answer_type_and_move():
    core = in_split(answers(), "all", "core")
    assert Counter(i.gold.answer_type for i in core) == dict.fromkeys(
        ["full", "partial", "vague", "misconception", "stuck"], 4
    )
    assert {i.gold.answer_type for i in core if i.split == "test"} == {
        "full", "partial", "vague", "misconception", "stuck"
    }  # fmt: skip
    moves = Counter(i.move for i in in_split(situations(), "all", "core"))
    assert len(moves) == 8 and set(moves.values()) == {2}


def test_the_core_calibration_set_still_catches_a_judge_that_always_says_yes():
    core = in_split(calibration(), "dev", "core")
    for check in CHECKS:
        assert sum(item.gold[check] == (check == "reveals") for item in core) >= 2, check


def test_each_role_has_one_model_from_each_provider_and_the_judge_is_none_of_them():
    config = load_config()
    for name, role in config.roles.items():
        # The profiler reads résumés: personal data, which Gemini's free tier may use to
        # improve Google's products. The local model takes its place.
        wanted = ["groq", "local", "openai"] if name == "profiler" else ["gemini", "groq", "openai"]
        assert sorted(provider(m) for m in role.candidates) == wanted, name
        assert config.judge not in role.candidates  # A judge never marks its own work.
