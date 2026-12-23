"""The terminal script: arguments, the answer loop and the transcript."""

import json

import pytest

from scripts import interview
from tests.unit.test_session import make_session, verdict


def answers(*lines):
    """Act like a candidate typing these lines."""
    remaining = iter(lines)
    return lambda: next(remaining)


def run(session, *typed):
    shown = []
    interview.run_interview(session, "Redis", answers(*typed), shown.append)
    return shown


def test_arguments():
    args = interview.parse_args(["Indian", "history", "--level", "senior", "--reveal"])

    assert (args.topic, args.level, args.reveal) == ("Indian history", "senior", True)
    assert interview.parse_args([]).level == "mid"


def test_topic_is_asked_until_one_is_given(monkeypatch):
    typed = answers("", "  ", "SQL joins")
    monkeypatch.setattr("builtins.input", lambda prompt: typed())

    assert interview.choose_topic("") == "SQL joins"


def test_each_answer_gets_a_turn_and_exit_stops():
    session, _ = make_session(verdict(), verdict())

    shown = run(session, "First answer", "", "  ", "Second answer", "exit")

    assert [turn.number for turn in shown] == [0, 1, 2]  # Blank lines were skipped.


@pytest.mark.parametrize("signal", [EOFError, KeyboardInterrupt])
def test_closing_the_terminal_ends_the_interview(signal):
    def read():
        raise signal

    session, _ = make_session()
    interview.run_interview(session, "topic", read, lambda turn: None)


def test_unclear_marker_sets_low_speech_confidence():
    assert interview.split_unclear("/unclear the radius key") == ("the radius key", 0.48)
    assert interview.split_unclear("a clear answer") == ("a clear answer", None)


def test_the_loop_stops_when_the_interview_closes():
    session, _ = make_session(*[verdict("vague")] * 16)

    shown = run(session, *["It depends."] * 16)  # No "exit" needed.

    assert shown[-1].finished


def test_reveal_line_shows_the_hidden_decision():
    session, _ = make_session(verdict(covered=[(1, "first")], best=2))
    session.start("topic")
    turn = session.answer("The first one.")

    line = interview.describe(turn)

    assert (
        line
        == "[hidden] partial, new points: 1 -> probe (rule: partial, target point 2), guard: pass"
    )


def test_transcript_is_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(interview, "TRANSCRIPTS", tmp_path / "transcripts")
    session, _ = make_session(verdict())
    run(session, "My answer", "exit")

    saved = json.loads(interview.save_transcript(session).read_text(encoding="utf-8"))

    assert saved["session_id"] == "session-1"
    assert saved["prompt_versions"]["evaluator"] == "evaluator_v2"
    assert [turn["answer"] for turn in saved["turns"]] == [None, "My answer"]
