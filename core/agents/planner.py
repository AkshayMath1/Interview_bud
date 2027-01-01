"""The planner: runs once, at the start, and writes the questions and their marking scheme.

Since step 6b it can also get the candidate's résumé profile, the newest job description's
profile and parts of the candidate's own documents. Code decides how many questions come
from each (question_mix) and checks the plan keeps to it.
"""

import json
from collections import Counter
from collections.abc import Sequence

from pydantic import BaseModel
from strands import Agent
from strands.models import Model

from core.agents import data_block, load_prompt, unwrap, worth_another_try
from core.schemas import InterviewPlan, Level, Origin
from mcp_servers.knowledge.contract import Passage
from mcp_servers.knowledge.uploads_contract import DocPart

PROMPT_VERSION = "planner_v5"

# The plan is one long tool call, and on Groq about 2 tries in 5 broke it (tool_use_failed,
# measured on 2026-12-23). A failed try costs about 40 seconds, so four tries usually cost
# under 3 minutes. No local backup: the local model took about 300 seconds and still
# couldn't finish a plan, so trying it would only add minutes before the same failure.
# A plan that breaks the question mix uses a try too. Since step 6b the planner runs on
# OpenAI's luna in the groq and evals profiles (Groq failed 10 of 11 tries with a profile in
# the request); luna made 5 of 5 plans, so four tries is now a margin, not the usual cost.
TRIES = 4

QUESTIONS = 5


class PlannerFailed(Exception):
    """No plan, after every try. Without one the interview can't start."""


def question_mix(has_resume: bool, has_job: bool) -> dict[Origin, int]:
    """How many of the five main questions come from each origin.

    Always at least one on the chosen topic: it is what the candidate asked for. With a job
    description, its questions are on skills the job needs; with a résumé too, on skills the
    job needs that the résumé doesn't show, which is where an interviewer would probe.
    """
    if has_resume and has_job:
        return {"topic": 1, "resume": 2, "job": 2}
    if has_resume:
        return {"topic": 2, "resume": 3}
    if has_job:
        return {"topic": 2, "job": 3}
    return {"topic": QUESTIONS}


def mix_of(plan: InterviewPlan) -> dict[str, int]:
    return dict(Counter(question.origin for question in plan.questions))


def keeps_to_mix(plan: InterviewPlan, wanted: dict[Origin, int]) -> bool:
    """Exactly the résumé and job questions asked for, and at least one on the topic. The
    topic count may be one short: a plan may have four questions (InterviewPlan), as before
    step 6b."""
    got = mix_of(plan)
    return got.get("topic", 0) >= 1 and all(
        got.get(origin, 0) == wanted.get(origin, 0) for origin in ("resume", "job")
    )


def mix_text(mix: dict[Origin, int]) -> str:
    names = {"topic": "on the topic", "resume": "on the résumé", "job": "on the job"}
    return ", ".join(f"{count} {names[origin]}" for origin, count in mix.items())


def planning_request(
    topic: str,
    level: Level,
    passages: Sequence[Passage] = (),
    resume: BaseModel | dict | None = None,
    job: BaseModel | dict | None = None,
    parts: Sequence[DocPart] = (),
) -> str:
    """The message the planner is sent. Everything but the mix is data: the topic is the
    candidate's text, the profiles and parts come from their files, the passages from docs."""
    request = data_block("candidate_request", f"Topic: {topic}\nLevel: {level}")
    if resume is not None:
        request += "\n" + data_block("candidate_profile", _json(resume))
    if job is not None:
        request += "\n" + data_block("job_profile", _json(job))
    if parts:
        listed = "\n\n".join(f"[{p.id}] {p.file_name}: {p.heading}\n{p.text}" for p in parts)
        request += "\n" + data_block("candidate_documents", listed)
    if passages:
        listed = "\n\n".join(f"[{p.id}] {p.heading}\n{p.text}" for p in passages)
        request += "\n" + data_block("reference_passages", listed)
    mix = question_mix(resume is not None, job is not None)
    counts = ", ".join(f"{count} with origin {origin}" for origin, count in mix.items())
    return f"{request}\nPlan the interview: five main questions, {counts}."


def _json(profile: BaseModel | dict) -> str:
    data = profile.model_dump() if isinstance(profile, BaseModel) else profile
    return json.dumps(data, ensure_ascii=False, indent=1)


def _ids(passages: Sequence[Passage], parts: Sequence[DocPart]) -> set[str]:
    return {p.id for p in passages} | {p.id for p in parts}


def unknown_sources(
    plan: InterviewPlan, passages: Sequence[Passage], parts: Sequence[DocPart] = ()
) -> list[str]:
    """Ids a key point cites that weren't given: a made-up citation."""
    given = _ids(passages, parts)
    return [
        source
        for main in plan.questions
        for point in [*main.key_points, *main.deeper.key_points]
        for source in point.sources
        if source not in given
    ]


def drop_unknown_sources(
    plan: InterviewPlan, passages: Sequence[Passage], parts: Sequence[DocPart] = ()
) -> InterviewPlan:
    """The plan with only citations of what it was given. A made-up id would point a reader
    at nothing, so it is removed (the eval counts them first, with unknown_sources)."""
    given = _ids(passages, parts)
    for main in plan.questions:
        for point in [*main.key_points, *main.deeper.key_points]:
            point.sources = [s for s in point.sources if s in given]
    return plan


def attach_references(
    plan: InterviewPlan, passages: Sequence[Passage], parts: Sequence[DocPart] = ()
) -> InterviewPlan:
    """Copy what each question's key points cite into the question itself. The question is
    saved whole (its rubric), so the record keeps its sources even when the file is gone."""
    by_id: dict[str, dict] = {p.id: p.model_dump() for p in passages}
    by_id |= {p.id: p.model_dump() for p in parts}
    for main in plan.questions:
        cited = {
            source
            for point in [*main.key_points, *main.deeper.key_points]
            for source in point.sources
        }
        main.references = {source: by_id[source] for source in sorted(cited) if source in by_id}
    return plan


def plan_interview(
    model: Model,
    topic: str,
    level: Level,
    passages: Sequence[Passage] = (),
    resume: BaseModel | dict | None = None,
    job: BaseModel | dict | None = None,
    parts: Sequence[DocPart] = (),
) -> InterviewPlan:
    """Plan the interview, with up to four tries on the role's model.

    A plan that doesn't keep to the mix of origins is tried again; if no try does, the last
    plan is still used (a plan with the wrong mix beats no interview), and the caller can
    see it with keeps_to_mix.
    """
    request = planning_request(topic, level, passages, resume, job, parts)
    wanted = question_mix(resume is not None, job is not None)
    last_plan: InterviewPlan | None = None
    failure: Exception | None = None
    for attempt in range(1, TRIES + 1):
        agent = Agent(  # A fresh agent, so a failed try leaves nothing behind.
            name="planner",
            model=model,
            system_prompt=load_prompt(PROMPT_VERSION),
            callback_handler=None,
            trace_attributes={"prompt.version": PROMPT_VERSION, "attempt": attempt},
        )
        try:
            plan = agent(request, structured_output_model=InterviewPlan).structured_output
        except Exception as caught:
            failure = unwrap(caught)
            if not worth_another_try(failure):
                raise failure from (caught if failure is not caught else None)
            continue
        if keeps_to_mix(plan, wanted):
            return plan
        last_plan = plan
    if last_plan is not None:
        return last_plan
    raise PlannerFailed(f"no plan after {TRIES} tries: {failure}") from failure
