"""Turns the data and candidates.yaml into jobs: one per item, model and repeat.

A job's fingerprint holds what the model is sent (the prompt, the messages exactly as the
app builds them, and the output schema), the item's input fields and the settings. So a
change to a prompt, a message builder or a schema runs the item again. Gold labels, notes
and `reviewed` are left out on purpose: fixing a label must not make you pay to run the
models again. The report reads the labels fresh every time.
"""

from collections.abc import Iterable

from core.agents import load_prompt
from core.agents.evaluator import PROMPT_VERSION as EVALUATOR_PROMPT
from core.agents.evaluator import evaluation_request
from core.agents.interviewer import PROMPT_VERSION as INTERVIEWER_PROMPT
from core.agents.planner import PROMPT_VERSION as PLANNER_PROMPT
from core.agents.planner import planning_request
from core.schemas import InterviewPlan, MainQuestion, TurnVerdict
from evals import judges, tasks
from evals.config import Config
from evals.datasets import (
    answers,
    calibration,
    calibration_split,
    fact_checks,
    in_split,
    planner_topics,
    questions,
    situations,
)
from evals.runner import Job, cached

# Bump when tasks.py or judges.py changes how an item is run, so old results aren't reused.
TASK_VERSION = 1

PROMPTS = {
    "evaluator": EVALUATOR_PROMPT,
    "interviewer": INTERVIEWER_PROMPT,
    "planner": PLANNER_PROMPT,
}

# Store: every saved result, by (stage, model, key).
Store = dict[tuple[str, str, str], dict]


def item_key(item_id: str, repeat: int) -> str:
    return f"{item_id}/r{repeat}"


def role_items(role: str, split: str, size: str, limit: int | None = None) -> list:
    items = {"evaluator": answers, "interviewer": situations, "planner": planner_topics}[role]()
    chosen = in_split(items, split, size)
    return chosen[:limit] if limit else chosen


def generation_jobs(
    config: Config, role: str, models: Iterable[str], items: list, repeats: int
) -> list[Job]:
    prompt = load_prompt(PROMPTS[role])
    role_info = config.roles[role]
    jobs = []
    for model in models:
        effort = config.params(model, role_info.effort).get("reasoning_effort")
        for item in items:
            seen, work = _seen_and_work(role, item)
            for repeat in range(1, repeats + 1):
                jobs.append(
                    Job(
                        stage=role,
                        model=model,
                        key=item_key(item.id, repeat),
                        fingerprint={
                            "task": TASK_VERSION,
                            "prompt": prompt,
                            "seen": seen,
                            "effort": effort,
                            "repeat": repeat,
                        },
                        effort=effort,
                        work=work,
                    )
                )
    return jobs


def _seen_and_work(role: str, item):
    """What goes into a generation job's fingerprint, and the work the job does."""
    bank = questions()
    if role == "evaluator":
        seen = item.model_dump(include={"question", "part", "covered_before", "last_question"})
        seen |= {
            "answer": item.answer,
            "scheme": bank[item.question].model_dump(),
            "request": evaluation_request(tasks.answer_to_check(item)),
            "schema": TurnVerdict.model_json_schema(),
        }
        return seen, lambda model: tasks.run_evaluator(model, item)
    if role == "interviewer":
        seen = item.model_dump(exclude={"id", "split", "core", "tags", "notes", "reviewed"})
        seen["scheme"] = bank[item.question].model_dump()
        if item.next_question:
            seen["next_scheme"] = bank[item.next_question].model_dump()
        scene = tasks.build_scene(item)
        # The messages, and the leak guard's inputs, since the guard's result is saved too.
        seen |= {
            "history": scene.history,
            "message": scene.message,
            "hidden": scene.hidden,
            "heard": scene.heard,
        }
        return seen, lambda model: tasks.run_interviewer(model, item)
    seen = {
        "topic": item.topic,
        "level": item.level,
        "request": planning_request(item.topic, item.level),
        "schema": InterviewPlan.model_json_schema(),
    }
    return seen, lambda model: tasks.run_planner(model, item)


# --- Judge jobs ---


def _judge_job(config: Config, judge: str, stage: str, key: str, request: str, prompt: str, work):
    effort = config.params(judge, config.judge_effort).get("reasoning_effort")
    return Job(
        stage=stage,
        model=judge,
        key=key,
        fingerprint={"task": TASK_VERSION, "prompt": prompt, "request": request, "effort": effort},
        effort=effort,
        work=work,
    )


def reply_judge_jobs(config: Config, judge: str, store: Store, repeats: int) -> list[Job]:
    """The judge reads every interviewer reply that the store holds."""
    prompt = judges.judge_prompt(judges.INTERVIEWER_JUDGE)
    by_id = {item.id: item for item in situations()}
    jobs = []
    for (stage, model, key), record in sorted(store.items()):
        if stage != "interviewer" or record["status"] != "ok":
            continue
        item = by_id[key.split("/")[0]]
        reply = record["output"]["reply"]
        jobs += [
            _reply_job(config, judge, prompt, "judge-replies", f"{model}/{key}/j{j}", item, reply)
            for j in range(1, repeats + 1)
        ]
    return jobs


def calibration_judge_jobs(
    config: Config, judge: str, split: str, size: str, repeats: int
) -> list[Job]:
    """The judge reads the hand-labelled replies, to see if it agrees with the labels."""
    prompt = judges.judge_prompt(judges.INTERVIEWER_JUDGE)
    by_id = {item.id: item for item in situations()}
    return [
        _reply_job(
            config,
            judge,
            prompt,
            "judge-calibration",
            item_key(c.id, j),
            by_id[c.situation],
            c.reply,
        )
        for c in in_split(calibration(), calibration_split(split), size)
        for j in range(1, repeats + 1)
    ]


def _reply_job(config, judge, prompt, stage, key, item, reply) -> Job:
    scene = tasks.build_scene(item)
    request = judges.interviewer_request(scene, item.move, item.misconception, reply)
    return _judge_job(
        config,
        judge,
        stage,
        key,
        request,
        prompt,
        lambda model: judges.judge_reply(model, scene, item.move, item.misconception, reply),
    )


def plan_judge_jobs(config: Config, judge: str, store: Store) -> list[Job]:
    """The judge checks every key point of a plan in one call, for each saved plan."""
    prompt = judges.judge_prompt(judges.PLANNER_JUDGE)
    jobs = []
    for (stage, model, key), record in sorted(store.items()):
        if stage != "planner" or record["status"] != "ok":
            continue
        schemes = [
            judges.Scheme.of(MainQuestion(**data)) for data in record["output"]["plan"]["questions"]
        ]
        jobs.append(
            _judge_job(
                config,
                judge,
                "judge-plans",
                f"{model}/{key}",
                judges.points_request(schemes),
                prompt,
                lambda m, s=schemes: judges.judge_points(m, s),
            )
        )
    return jobs


def fact_judge_jobs(config: Config, judge: str) -> list[Job]:
    """The judge checks the hand-labelled key points in planner.yaml, in one call."""
    schemes = [judges.Scheme(c.question, tuple(p.text for p in c.points)) for c in fact_checks()]
    job = _judge_job(
        config,
        judge,
        "judge-facts",
        "facts",
        judges.points_request(schemes),
        judges.judge_prompt(judges.PLANNER_JUDGE),
        lambda m: judges.judge_points(m, schemes),
    )
    return [job]


def collect(jobs: Iterable[Job]) -> Store:
    """The saved results for these jobs. A job with no result yet is left out."""
    store: Store = {}
    for job in jobs:
        record = cached(job)
        if record:
            store[(job.stage, job.model, job.key)] = record
    return store
