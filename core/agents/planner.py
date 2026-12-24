"""The planner: runs once, at the start, and writes the questions and their marking scheme."""

from strands import Agent
from strands.models import Model

from core.agents import data_block, load_prompt, unwrap, worth_another_try
from core.schemas import InterviewPlan, Level

PROMPT_VERSION = "planner_v3"

# The plan is one long tool call, and on Groq about 2 tries in 5 broke it (tool_use_failed,
# measured on 2026-12-23). A failed try costs about 40 seconds, so four tries usually cost
# under 3 minutes. No local backup: the local model took about 300 seconds and still
# couldn't finish a plan, so trying it would only add minutes before the same failure.
TRIES = 4


class PlannerFailed(Exception):
    """No plan, after every try. Without one the interview can't start."""


def planning_request(topic: str, level: Level) -> str:
    """The message the planner is sent. The topic is the candidate's text, so it is data."""
    request = data_block("candidate_request", f"Topic: {topic}\nLevel: {level}")
    return f"{request}\nPlan the interview."


def plan_interview(model: Model, topic: str, level: Level) -> InterviewPlan:
    """Plan the interview, with up to four tries on the role's model."""
    models = [model] * TRIES
    request = planning_request(topic, level)
    for attempt, current in enumerate(models, 1):
        agent = Agent(  # A fresh agent, so a failed try leaves nothing behind.
            name="planner",
            model=current,
            system_prompt=load_prompt(PROMPT_VERSION),
            callback_handler=None,
            trace_attributes={"prompt.version": PROMPT_VERSION, "attempt": attempt},
        )
        try:
            result = agent(request, structured_output_model=InterviewPlan)
            return result.structured_output
        except Exception as caught:
            failure = unwrap(caught)
            if not worth_another_try(failure):
                raise failure from (caught if failure is not caught else None)
    raise PlannerFailed(f"no plan after {len(models)} tries: {failure}") from failure
