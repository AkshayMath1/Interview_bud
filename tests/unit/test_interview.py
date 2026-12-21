import json

import pytest

from core.agents.interviewer import PROMPT_FILE, create_interviewer, opening_request
from scripts import interview
from tests.fakes import FakeModel


def answers(*lines):
    """Act like a candidate typing these lines."""
    remaining = iter(lines)
    return lambda: next(remaining)


def texts(messages):
    return [message["content"][0]["text"] for message in messages]


def test_first_question_comes_from_the_model_for_the_chosen_topic():
    model = FakeModel("What does HTTP stand for?")
    agent = create_interviewer(model, "session-1")

    interview.run_interview(agent, "HTTP basics", answers("exit"))

    call = model.calls[0]
    assert call["system_prompt"] == PROMPT_FILE.read_text(encoding="utf-8")
    assert texts(call["messages"]) == [opening_request("HTTP basics")]
    assert "HTTP basics" in opening_request("HTTP basics")


def test_second_call_remembers_the_first():
    model = FakeModel("First question?", "Follow-up?")
    agent = create_interviewer(model, "session-1")

    interview.run_interview(agent, "any topic", answers("My answer", "exit"))

    assert texts(model.calls[1]["messages"])[1:] == ["First question?", "My answer"]


def test_blank_answers_are_not_sent():
    model = FakeModel("First question?")

    interview.run_interview(create_interviewer(model, "s"), "topic", answers("", "   ", "EXIT"))

    assert len(model.calls) == 1  # Only the opening question.


@pytest.mark.parametrize("signal", [EOFError, KeyboardInterrupt])
def test_closing_the_terminal_ends_the_interview(signal):
    def read():
        raise signal

    interview.run_interview(create_interviewer(FakeModel("First question?"), "s"), "topic", read)


def test_topic_comes_from_the_command(monkeypatch):
    monkeypatch.setattr("sys.argv", ["interview", "Indian", "history"])

    assert interview.choose_topic() == "Indian history"


def test_topic_is_asked_until_one_is_given(monkeypatch):
    typed = answers("", "  ", "SQL joins")
    monkeypatch.setattr("sys.argv", ["interview"])
    monkeypatch.setattr("builtins.input", lambda prompt: typed())

    assert interview.choose_topic() == "SQL joins"


def test_transcript_is_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(interview, "TRANSCRIPTS", tmp_path / "transcripts")
    agent = create_interviewer(FakeModel("First question?", "Go on."), "session-1")
    interview.run_interview(agent, "topic", answers("My answer", "exit"))

    saved = json.loads(interview.save_transcript(agent, "session-1").read_text(encoding="utf-8"))

    assert saved["session_id"] == "session-1"
    assert texts(saved["messages"])[1:] == ["First question?", "My answer", "Go on."]
