"""The planner: runs once, at the start, and writes the questions and their marking scheme."""

from collections.abc import Sequence

from strands import Agent
from strands.models import Model

from core.agents import data_block, load_prompt, unwrap, worth_another_try
from core.schemas import InterviewPlan, Level
from mcp_servers.knowledge.contract import Passage

PROMPT_VERSION = "planner_v4"

# The plan is one long tool call, and on Groq about 2 tries in 5 broke it (tool_use_failed,
# measured on 2026-12-23). A failed try costs about 40 seconds, so four tries usually cost
# under 3 minutes. No local backup: the local model took about 300 seconds and still
# couldn't finish a plan, so trying it would only add minutes before the same failure.
TRIES = 4


class PlannerFailed(Exception):
    """No plan, after every try. Without one the interview can't start."""


def planning_request(topic: str, level: Level, passages: Sequence[Passage] = ()) -> str:
    """The message the planner is sent. The topic is the candidate's text, and the passages
    come from public docs, so both are data."""
    request = data_block("candidate_request", f"Topic: {topic}\nLevel: {level}")
    if passages:
        listed = "\n\n".join(f"[{p.id}] {p.heading}\n{p.text}" for p in passages)
        request += "\n" + data_block("reference_passages", listed)
    return f"{request}\nPlan the interview."


def unknown_sources(plan: InterviewPlan, passages: Sequence[Passage]) -> list[str]:
    """Ids a key point cites that weren't among the passages: a made-up citation."""
    given = {p.id for p in passages}
    return [
        source
        for main in plan.questions
        for point in [*main.key_points, *main.deeper.key_points]
        for source in point.sources
        if source not in given
    ]


def drop_unknown_sources(plan: InterviewPlan, passages: Sequence[Passage]) -> InterviewPlan:
    """The plan with only citations of passages it was given. A made-up id would point a
    reader at nothing, so it is removed (the eval counts them first, with unknown_sources)."""
    given = {p.id for p in passages}
    for main in plan.questions:
        for point in [*main.key_points, *main.deeper.key_points]:
            point.sources = [s for s in point.sources if s in given]
    return plan


def plan_interview(
    model: Model, topic: str, level: Level, passages: Sequence[Passage] = ()
) -> InterviewPlan:
    """Plan the interview, with up to four tries on the role's model. With passages, each
    key point cites the ones that state it (KeyPoint.sources)."""
    models = [model] * TRIES
    request = planning_request(topic, level, passages)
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
