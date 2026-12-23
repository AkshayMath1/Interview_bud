"""Contract tests: each role returns a valid structure, whatever model serves it.

They call the real gateway, so they are skipped by default. Run them with:
  docker compose up -d gateway
  uv run python -m pytest -m gateway
Run them again after switching GATEWAY_PROFILE, to check the other provider.
"""

from typing import Literal

import pytest
from pydantic import BaseModel, Field
from strands import Agent

from core.agents.evaluator import AnswerToCheck, evaluate_answer
from core.agents.planner import plan_interview
from core.models import ROLES, create_model
from core.schemas import InterviewPlan, TurnVerdict
from core.settings import get_settings
from scripts.check_moves import CASES, STAMPEDE

pytestmark = pytest.mark.gateway


class FollowUp(BaseModel):
    """The kind of small structured reply the agents will produce from step 3 on."""

    question: str = Field(min_length=10, description="One follow-up question for the candidate")
    gap: str = Field(min_length=3, description="What the answer was missing, in a few words")
    difficulty: Literal["easy", "medium", "hard"]


ANSWER = (
    "Question: what is a cache stampede? "
    "Answer: it's when the cache is slow, so you add more cache servers."
)


@pytest.mark.parametrize("role", ROLES)
def test_role_returns_a_valid_follow_up(role):
    agent = Agent(model=create_model(get_settings(), role), callback_handler=None)

    result = agent(
        f"{ANSWER}\nReturn one follow-up question that probes the gap.",
        structured_output_model=FollowUp,
    )

    assert isinstance(result.structured_output, FollowUp)


# The real shapes, from the real agents, on whichever profile is running.


def test_planner_returns_an_interview_plan():
    plan = plan_interview(create_model(get_settings(), "planner"), "Redis caching", "mid")

    assert isinstance(plan, InterviewPlan)


def test_evaluator_returns_a_turn_verdict():
    _, answer, _, _ = CASES[0]
    item = AnswerToCheck(STAMPEDE, [], STAMPEDE.question, answer)

    verdict = evaluate_answer(create_model(get_settings(), "evaluator"), item)

    assert isinstance(verdict, TurnVerdict)
