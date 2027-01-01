"""Step 6b in the planner: the question mix, the candidate's files as data, and citations of
their parts (core/agents/planner.py)."""

import pytest

from core.agents import planner
from core.schemas import InterviewPlan, KeyPoint
from mcp_servers.knowledge.uploads_contract import DocPart
from tests.fakes import FakeModel, ToolCall
from tests.unit.test_agents import QUESTION, text_of

RESUME = {"headline": "Backend engineer", "projects": [{"name": "Order Service Rewrite"}]}
JOB = {"title": "Senior Backend Engineer", "required_skills": ["Kafka"]}
PART = DocPart(
    id="D1",
    file_name="caching_notes.html",
    part_type="text",
    heading="Caching notes > Stampede protection",
    text="A lock lets one request rebuild the value.",
    score=3.2,
)


def question(origin: str, sources: list[str] | None = None) -> dict:
    data = QUESTION.model_dump()
    data["origin"] = origin
    data["based_on"] = "x"
    data["key_points"][2]["sources"] = sources or []
    return data


def plan_with(*origins: str) -> dict:
    return {"questions": [question(origin) for origin in origins]}


@pytest.mark.parametrize(
    ("resume", "job", "mix"),
    [
        (False, False, {"topic": 5}),
        (True, False, {"topic": 2, "resume": 3}),
        (False, True, {"topic": 2, "job": 3}),
        (True, True, {"topic": 1, "resume": 2, "job": 2}),
    ],
)
def test_the_mix_follows_what_was_uploaded(resume, job, mix):
    assert planner.question_mix(resume, job) == mix
    assert sum(mix.values()) == planner.QUESTIONS


def test_profiles_and_parts_go_to_the_planner_as_data_with_the_counts_last():
    request = planner.planning_request("Redis", "mid", resume=RESUME, job=JOB, parts=[PART])

    assert "<candidate_profile>" in request and "Order Service Rewrite" in request
    assert "<job_profile>" in request and "Kafka" in request
    # data_block swaps ">" for "›" inside data, so the text cannot close the block early.
    assert "<candidate_documents>\n[D1] caching_notes.html: Caching notes › Stampede" in request
    assert request.endswith(
        "Plan the interview: five main questions, 1 with origin topic, "
        "2 with origin resume, 2 with origin job."
    )


def test_without_files_the_request_is_the_topic_alone():
    request = planner.planning_request("Redis", "mid")
    assert "<candidate_profile>" not in request and "<candidate_documents>" not in request
    assert request.endswith("five main questions, 5 with origin topic.")


def test_a_plan_off_the_mix_is_tried_again():
    wrong = plan_with("topic", "topic", "topic", "topic", "topic")
    right = plan_with("topic", "resume", "resume", "resume", "topic")
    model = FakeModel(ToolCall("InterviewPlan", wrong), ToolCall("InterviewPlan", right))

    plan = planner.plan_interview(model, "Redis", "mid", resume=RESUME)

    assert planner.mix_of(plan) == {"topic": 2, "resume": 3}
    assert len(model.calls) == 2


def test_if_no_try_keeps_to_the_mix_the_last_plan_is_still_used():
    wrong = plan_with("topic", "topic", "topic", "topic", "topic")
    model = FakeModel(*[ToolCall("InterviewPlan", wrong)] * planner.TRIES)

    plan = planner.plan_interview(model, "Redis", "mid", job=JOB)

    assert len(model.calls) == planner.TRIES
    assert not planner.keeps_to_mix(plan, planner.question_mix(False, True))


def test_a_four_question_plan_still_keeps_to_the_mix():
    plan = InterviewPlan.model_validate(plan_with("topic", "resume", "resume", "resume"))
    assert planner.keeps_to_mix(plan, planner.question_mix(True, False))


def test_cited_parts_are_checked_and_copied_into_the_question():
    plan = InterviewPlan.model_validate(
        {"questions": [question("topic", ["D1", "D9"])] + [question("topic")] * 3}
    )

    assert planner.unknown_sources(plan, [], [PART]) == ["D9"]
    plan = planner.drop_unknown_sources(plan, [], [PART])
    plan = planner.attach_references(plan, [], [PART])

    first = plan.questions[0]
    assert first.key_points[2].sources == ["D1"]
    assert first.references["D1"]["file_name"] == "caching_notes.html"
    assert plan.questions[1].references == {}
    assert "references" in first.model_dump()  # So the saved rubric keeps it.


def test_the_model_never_sees_the_references_field():
    assert "references" not in str(InterviewPlan.model_json_schema())


def test_a_key_point_may_cite_trusted_passages_and_document_parts():
    point = KeyPoint(text="One request rebuilds it.", giveaways=["lock"], sources=["S1", "D2"])
    assert point.sources == ["S1", "D2"]


def test_the_v5_prompt_states_how_resume_questions_are_marked():
    model = FakeModel(ToolCall("InterviewPlan", plan_with(*["topic"] * 5)))
    planner.plan_interview(model, "Redis", "mid")
    system = model.calls[0]["system_prompt"]
    assert "A résumé shows what to ask, never what is correct." in system
    assert text_of(model.calls[0]).startswith("<candidate_request>")
