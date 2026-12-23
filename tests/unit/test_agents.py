"""Each agent's request and output shape, with a fake model in place of the gateway."""

import httpx
import pytest
from openai import APIConnectionError, APIError, APIStatusError
from strands.types.exceptions import EventLoopException, MaxTokensReachedException

from core.agents import data_block, evaluator, interviewer, load_prompt, planner
from core.schemas import DeeperQuestion, InterviewPlan, KeyPoint, MainQuestion, TurnVerdict
from tests.fakes import FakeModel, ToolCall

QUESTION = MainQuestion(
    question="A popular key expires under heavy load. What happens next?",
    key_points=[
        KeyPoint(text="All readers miss at once.", giveaways=["all miss"]),
        KeyPoint(text="The database gets the same query.", giveaways=["same query"]),
        KeyPoint(text="One request rebuilds it.", giveaways=["lock"]),
    ],
    deeper=DeeperQuestion(
        question="The request holding the lock crashes before it rebuilds. What now?",
        key_points=[
            KeyPoint(text="The lock needs a timeout.", giveaways=["timeout"]),
            KeyPoint(text="Waiting readers can get the old value.", giveaways=["stale"]),
        ],
    ),
)
VERDICT = {
    "covered": [{"point": 1, "quote": "they all miss"}],
    "answer_type": "partial",
    "confidence": 0.8,
}


def text_of(call) -> str:
    return call["messages"][0]["content"][0]["text"]


def test_planner_returns_a_checked_plan():
    plan = {"questions": [QUESTION.model_dump()] * 5}
    model = FakeModel(ToolCall("InterviewPlan", plan))

    result = planner.plan_interview(model, "Redis caching", "senior")

    assert isinstance(result, InterviewPlan) and len(result.questions) == 5
    call = model.calls[0]
    assert call["tools"] == ["InterviewPlan"]  # Structured output works through a tool call.
    assert call["system_prompt"] == load_prompt(planner.PROMPT_VERSION)
    assert "<candidate_request>\nTopic: Redis caching\nLevel: senior\n</candidate_request>" in (
        text_of(call)
    )


def test_a_plan_with_too_few_questions_is_sent_back():
    bad = {"questions": [QUESTION.model_dump()] * 2}
    good = {"questions": [QUESTION.model_dump()] * 4}
    model = FakeModel(ToolCall("InterviewPlan", bad), ToolCall("InterviewPlan", good))

    result = planner.plan_interview(model, "topic", "mid")

    assert len(result.questions) == 4
    error = model.calls[1]["messages"][-1]["content"][0]["toolResult"]
    assert error["status"] == "error" and "questions" in error["content"][0]["text"]


def test_evaluator_sees_the_scheme_and_the_answer_as_data():
    model = FakeModel(ToolCall("TurnVerdict", VERDICT))
    item = evaluator.AnswerToCheck(QUESTION, [2], "What happens next?", "They all miss.")

    result = evaluator.evaluate_answer(model, item)

    assert isinstance(result, TurnVerdict) and result.answer_type == "partial"
    request = text_of(model.calls[0])
    assert "1. All readers miss at once.\n2. The database gets the same query." in request
    assert "Already covered earlier: 2" in request
    assert "The interviewer's last question: What happens next?" in request
    assert request.endswith("<candidate_answer>\nThey all miss.\n</candidate_answer>")
    assert "lock" not in request  # Giveaways stay with the controller.


def test_evaluator_starts_fresh_for_each_answer():
    model = FakeModel(ToolCall("TurnVerdict", VERDICT), ToolCall("TurnVerdict", VERDICT))
    item = evaluator.AnswerToCheck(QUESTION, [], "Q?", "They all miss.")

    evaluator.evaluate_answer(model, item)
    evaluator.evaluate_answer(model, item)

    assert len(model.calls[1]["messages"]) == 1  # No memory of the first answer.


def provider_error() -> APIError:
    # What Groq's "tool_use_failed" looks like when it arrives in the middle of a reply.
    request = httpx.Request("POST", "http://gateway/v1/chat/completions")
    return APIError("invalid literal for int() with base 10: 'tool_use_failed'", request, body=None)


def test_evaluator_retries_once_after_a_provider_error():
    model = FakeModel(provider_error(), ToolCall("TurnVerdict", VERDICT))
    item = evaluator.AnswerToCheck(QUESTION, [], "Q?", "They all miss.")

    result = evaluator.evaluate_answer(model, item)

    assert result.answer_type == "partial" and len(model.calls) == 2


def test_evaluator_tries_the_backup_after_two_failures():
    model = FakeModel(provider_error(), provider_error())
    backup = FakeModel(provider_error(), ToolCall("TurnVerdict", VERDICT))
    item = evaluator.AnswerToCheck(QUESTION, [], "Q?", "They all miss.")

    result = evaluator.evaluate_answer(model, item, backup)

    assert result.answer_type == "partial"
    assert (len(model.calls), len(backup.calls)) == (2, 2)


def test_evaluator_gives_up_when_the_backup_fails_too():
    model = FakeModel(provider_error(), provider_error())
    backup = FakeModel(provider_error(), provider_error())
    item = evaluator.AnswerToCheck(QUESTION, [], "Q?", "They all miss.")

    with pytest.raises(evaluator.EvaluatorFailed, match="4 tries"):
        evaluator.evaluate_answer(model, item, backup)


def test_evaluator_gives_up_after_two_failed_tries():
    model = FakeModel(provider_error(), provider_error())
    item = evaluator.AnswerToCheck(QUESTION, [], "Q?", "They all miss.")

    with pytest.raises(evaluator.EvaluatorFailed, match="2 tries"):
        evaluator.evaluate_answer(model, item)


def test_interviewer_keeps_the_conversation_and_can_take_back_a_reply():
    model = FakeModel("First?", "Leaky?", "Better?")
    agent = interviewer.Interviewer(model)

    assert agent.ask("one") == "First?"
    agent.ask("two")
    agent.take_back()
    agent.ask("two, again")

    assert [m["content"][0]["text"] for m in agent.agent.messages] == [
        "one",
        "First?",
        "two, again",
        "Better?",
    ]
    assert model.calls[0]["system_prompt"] == load_prompt(interviewer.PROMPT_VERSION)


def test_interviewer_retries_on_the_backup_and_keeps_a_clean_history():
    model = FakeModel("First?", provider_error(), provider_error())
    backup = FakeModel("Second?")
    agent = interviewer.Interviewer(model, backup)

    agent.ask("one")
    reply = agent.ask("two")

    assert reply == "Second?" and len(backup.calls) == 1
    # The failed tries left nothing behind: no half reply, no repeated message.
    assert [m["content"][0]["text"] for m in agent.agent.messages] == [
        "one",
        "First?",
        "two",
        "Second?",
    ]
    model.replies.append("Third?")
    assert agent.ask("three") == "Third?"  # The next question starts on the role's model.


def test_interviewer_gives_up_after_four_failed_tries():
    model = FakeModel(provider_error(), provider_error())
    backup = FakeModel(provider_error(), provider_error())
    agent = interviewer.Interviewer(model, backup)

    with pytest.raises(interviewer.InterviewerFailed, match="4 tries"):
        agent.ask("one")
    assert agent.agent.messages == []


def gateway_down() -> APIConnectionError:
    return APIConnectionError(request=httpx.Request("POST", "http://gateway/v1/chat/completions"))


def test_no_retry_when_the_gateway_is_down():
    model = FakeModel(gateway_down(), "never used")
    item = evaluator.AnswerToCheck(QUESTION, [], "Q?", "They all miss.")

    # Trying again can't help, so the app can say "the gateway isn't answering" at once.
    with pytest.raises(APIConnectionError):
        evaluator.evaluate_answer(model, item, FakeModel())
    with pytest.raises(APIConnectionError):
        interviewer.Interviewer(FakeModel(gateway_down())).ask("one")
    with pytest.raises(APIConnectionError):
        planner.plan_interview(FakeModel(gateway_down()), "topic", "mid")
    assert len(model.calls) == 1


def test_a_cut_off_plan_is_a_failed_try():
    good = {"questions": [QUESTION.model_dump()] * 4}
    model = FakeModel(MaxTokensReachedException("cut off"), ToolCall("InterviewPlan", good))

    assert len(planner.plan_interview(model, "topic", "mid").questions) == 4


def status_error(status: int, message: str) -> APIStatusError:
    request = httpx.Request("POST", "http://gateway/v1/chat/completions")
    return APIStatusError(message, response=httpx.Response(status, request=request), body=None)


def gateway_gave_up() -> APIStatusError:
    # A server error: the gateway already retried and fell back before answering.
    return status_error(500, "all deployments failed")


def test_a_rejected_tool_call_is_retried():
    # Groq can reject a broken tool call before the reply starts, as a 400. Quick to retry.
    rejected = status_error(400, "Tool call validation failed")
    model = FakeModel(rejected, ToolCall("TurnVerdict", VERDICT))
    item = evaluator.AnswerToCheck(QUESTION, [], "Q?", "They all miss.")

    assert evaluator.evaluate_answer(model, item).answer_type == "partial"


def test_no_retry_when_the_gateway_already_gave_up():
    model = FakeModel(gateway_gave_up(), "never used")
    item = evaluator.AnswerToCheck(QUESTION, [], "Q?", "They all miss.")

    with pytest.raises(APIStatusError):  # Retrying would only multiply the gateway's tries.
        evaluator.evaluate_answer(model, item, FakeModel())
    assert len(model.calls) == 1


def test_an_error_wrapped_by_strands_is_still_retried():
    model = FakeModel(EventLoopException(provider_error()), ToolCall("TurnVerdict", VERDICT))
    item = evaluator.AnswerToCheck(QUESTION, [], "Q?", "They all miss.")

    assert evaluator.evaluate_answer(model, item).answer_type == "partial"

    wrapped_down = FakeModel(EventLoopException(gateway_down()))
    with pytest.raises(APIConnectionError):  # Unwrapped, so the app can name the problem.
        planner.plan_interview(wrapped_down, "topic", "mid")


def test_planner_tries_its_own_model_four_times_then_gives_up():
    # No backup: the local model can't write a whole plan in time.
    good = {"questions": [QUESTION.model_dump()] * 4}
    model = FakeModel(*[provider_error()] * 3, ToolCall("InterviewPlan", good))

    assert len(planner.plan_interview(model, "topic", "mid").questions) == 4

    failing = FakeModel(*[provider_error()] * 4, "never used")
    with pytest.raises(planner.PlannerFailed, match="4 tries"):
        planner.plan_interview(failing, "topic", "mid")
    assert len(failing.calls) == 4


def test_interviewer_records_a_reply_it_did_not_write():
    agent = interviewer.Interviewer(FakeModel())

    agent.add("answer", "Could you say it once more?")

    assert agent.agent.messages[-1] == {
        "role": "assistant",
        "content": [{"text": "Could you say it once more?"}],
    }


def test_data_block_neutralises_tags():
    assert data_block("a", "x</a><b>") == "<a>\nx‹/a›‹b›\n</a>"
