"""The generation eval: are the planner's key points backed by the passages they cite?

  uv run python -m scripts.run_grounding_eval          # the plan and its cost; calls nothing
  uv run python -m scripts.run_grounding_eval --run    # run it

For each topic in evals/data/retrieval.yaml, the knowledge server's passages are fetched
once and saved, so every model plans from the same passages. Then each planner candidate
writes a grounded plan, and code checks it: its shape (as in step 4), how many key points
cite a passage, and whether any cited id was made up. Last, the judge reads each cited
point next to its passages and quotes the words that state it; code accepts "supported"
only if that quote really is in a cited passage.

The judge counts only if it agrees with the hand labels in support_calibration.yaml at
least 90% of the time, as in step 4.
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator
from strands.models import Model

from core import knowledge
from core.agents import data_block, load_prompt
from core.agents.planner import PROMPT_VERSION, plan_interview, planning_request, unknown_sources
from core.schemas import InterviewPlan
from core.settings import Settings
from evals import judges
from evals.config import Config
from evals.runner import RUNS, Job, cached
from evals.tasks import plan_problems
from mcp_servers.knowledge.contract import Passage, SearchResult

DATA = Path(__file__).parent / "data"
REPORTS = Path(__file__).parent / "reports"
SUPPORT_JUDGE = "support_judge_v1"
TASK_VERSION = 1  # Bump when this file changes how a job runs, so old results aren't reused.
TRUST_BAR = 0.90  # The judge's agreement with the labels needed before its verdicts count.


# --- Data ---


@dataclass(frozen=True)
class Topic:
    id: str
    topic: str
    level: str
    expect_grounded: bool


@dataclass(frozen=True)
class LabelledPair:
    id: str
    passage: str
    point: str
    supported: bool


def topics() -> list[Topic]:
    data = yaml.safe_load((DATA / "retrieval.yaml").read_text(encoding="utf-8"))
    return [Topic(t["id"], t["topic"], t["level"], t["expect_grounded"]) for t in data["topics"]]


def labelled_pairs() -> list[LabelledPair]:
    data = yaml.safe_load((DATA / "support_calibration.yaml").read_text(encoding="utf-8"))
    return [LabelledPair(p["id"], p["passage"], p["point"], p["supported"]) for p in data["pairs"]]


def passages_for(settings: Settings, topic: Topic) -> SearchResult:
    """The topic's passages, fetched once and kept, so every model and every rerun plans
    from the same ones. Delete evals/runs/passages/ to fetch them again."""
    path = RUNS / "passages" / f"{topic.id}.json"
    if path.exists():
        return SearchResult.model_validate_json(path.read_text(encoding="utf-8"))
    found = knowledge.search_docs(settings, topic.topic)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(found.model_dump_json(indent=1), encoding="utf-8")
    return found


# --- The planner, grounded ---


def run_grounded_planner(model: Model, topic: Topic, passages: list[Passage]) -> dict:
    plan = plan_interview(model, topic.topic, topic.level, passages)  # type: ignore[arg-type]
    return {
        "plan": plan.model_dump(),
        "problems": plan_problems(plan),
        "unknown_sources": unknown_sources(plan, passages),
    }


def all_points(plan: dict) -> list[tuple[str, str, list[str]]]:
    """(key, text, cited ids) for every key point: keys like 2-main-1, as in step 4."""
    found = []
    for number, main in enumerate(plan["questions"], 1):
        for part, points in (
            ("main", main["key_points"]),
            ("deeper", main["deeper"]["key_points"]),
        ):
            for n, point in enumerate(points, 1):
                found.append((f"{number}-{part}-{n}", point["text"], point.get("sources", [])))
    return found


# --- The judge ---


class SupportCheck(BaseModel):
    key: str = Field(description="The key point's key, exactly as given, e.g. 2-main-1.")
    quote: str | None = Field(
        default=None, description="Words copied exactly from a cited passage. Else null."
    )
    supported: bool

    @field_validator("quote", mode="before")
    @classmethod
    def no_words_mean_none(cls, value):
        if isinstance(value, str) and value.strip().strip(".").lower() in judges.NOTHING:
            return None
        return value


class SupportJudgement(BaseModel):
    checks: list[SupportCheck] = Field(description="One check for every key point listed.")


def support_request(
    passages: Sequence[Passage], points: Sequence[tuple[str, str, list[str]]]
) -> str:
    listed = "\n\n".join(f"[{p.id}] {p.heading}\n{p.text}" for p in passages)
    lines = [f"{key} (cites {', '.join(cites)}): {text}" for key, text, cites in points]
    return (
        data_block("reference_passages", listed)
        + "\n\n"
        + data_block("key_points", "\n".join(lines))
    )


def normalised(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def quote_found(quote: str | None, cited: Sequence[Passage]) -> bool:
    if not quote:
        return False
    wanted = normalised(quote.strip('"“” '))
    return any(wanted in normalised(p.text) for p in cited)


def judge_support(
    model: Model, passages: Sequence[Passage], points: Sequence[tuple[str, str, list[str]]]
) -> dict:
    """Each cited point: the judge's verdict, and whether its quote is really in a cited
    passage. A point counts as supported only if both are true."""
    judgement = judges._ask(  # noqa: SLF001 - the judges' shared retry loop.
        model, load_judge_prompt(), support_request(passages, points), SupportJudgement
    )
    by_id = {p.id: p for p in passages}
    found = {c.key: c for c in judgement.checks}
    checks = {}
    for key, _, cites in points:
        check = found.get(key)
        if check is None:
            continue
        cited = [by_id[c] for c in cites if c in by_id]
        quoted = quote_found(check.quote, cited)
        checks[key] = {
            "judge_says": check.supported,
            "quote": check.quote,
            "quote_found": quoted,
            "supported": check.supported and quoted,
        }
    return {"checks": checks, "unjudged": [key for key, _, _ in points if key not in found]}


def load_judge_prompt() -> str:
    return judges.judge_prompt(SUPPORT_JUDGE)


# --- Jobs ---


def planner_jobs(
    config: Config, models: Sequence[str], found: dict[str, SearchResult]
) -> list[Job]:
    prompt = load_prompt(PROMPT_VERSION)
    effort = config.roles["planner"].effort
    jobs = []
    for model in models:
        model_effort = config.params(model, effort).get("reasoning_effort")
        for topic in [t for t in topics() if t.id in found]:
            passages = found[topic.id].passages
            jobs.append(
                Job(
                    stage="grounded-planner",
                    model=model,
                    key=topic.id,
                    fingerprint={
                        "task": TASK_VERSION,
                        "prompt": prompt,
                        "request": planning_request(topic.topic, topic.level, passages),  # type: ignore[arg-type]
                        "schema": InterviewPlan.model_json_schema(),
                        "effort": model_effort,
                    },
                    effort=model_effort,
                    work=lambda m, t=topic, p=passages: run_grounded_planner(m, t, p),
                )
            )
    return jobs


def _judge_job(config: Config, stage: str, key: str, request: str, work) -> Job:
    effort = config.params(config.judge, config.judge_effort).get("reasoning_effort")
    return Job(
        stage=stage,
        model=config.judge,
        key=key,
        fingerprint={
            "task": TASK_VERSION,
            "prompt": load_judge_prompt(),
            "request": request,
            "effort": effort,
        },
        effort=effort,
        work=work,
    )


def calibration_job(config: Config) -> Job:
    """The judge on the hand-labelled pairs, all in one call: pair n is passage Sn."""
    pairs = labelled_pairs()
    passages = [
        Passage(
            id=f"S{n}",
            source="label",
            heading=pair.id,
            text=pair.passage,
            link="",
            licence="",
            score=0,
        )
        for n, pair in enumerate(pairs, 1)
    ]
    points = [(pair.id, pair.point, [f"S{n}"]) for n, pair in enumerate(pairs, 1)]
    return _judge_job(
        config,
        "judge-support-calibration",
        "pairs",
        support_request(passages, points),
        lambda m: judge_support(m, passages, points),
    )


def support_jobs(config: Config, plans: list[Job], found: dict[str, SearchResult]) -> list[Job]:
    """One judge call per saved plan that cites anything."""
    jobs = []
    for job in plans:
        record = cached(job)
        if not record or record["status"] != "ok":
            continue
        passages = found[job.key].passages
        points = [p for p in all_points(record["output"]["plan"]) if p[2]]
        if not points:
            continue
        jobs.append(
            _judge_job(
                config,
                "judge-support",
                f"{job.model}/{job.key}",
                support_request(passages, points),
                lambda m, ps=passages, pts=points: judge_support(m, ps, pts),
            )
        )
    return jobs


# --- Report ---


def calibration_result(job: Job) -> dict | None:
    record = cached(job)
    if not record or record["status"] != "ok":
        return None
    labels = {pair.id: pair.supported for pair in labelled_pairs()}
    checks = record["output"]["checks"]
    agree = [
        key for key, label in labels.items() if key in checks and checks[key]["supported"] == label
    ]
    disagree = [key for key in labels if key in checks and key not in agree]
    rate = len(agree) / len(labels)
    return {
        "agreement": rate,
        "trusted": rate >= TRUST_BAR,
        "disagree": disagree,
        "cost": record["cost"],
    }


def build_report(
    config: Config,
    plans: list[Job],
    supports: list[Job],
    calibration: Job,
    found: dict[str, SearchResult],
) -> dict:
    by_topic = {t.id: t for t in topics()}
    support_records = {job.key: cached(job) for job in supports}
    rows = {}
    for job in plans:
        record = cached(job)
        row = rows.setdefault(
            job.model,
            {
                "plans": 0,
                "failed": 0,
                "missing": 0,
                "shape_problems": 0,
                "points": 0,
                "cited": 0,
                "made_up_ids": 0,
                "judged": 0,
                "supported": 0,
                "quote_missing": 0,
                "cost": 0.0,
                "seconds": [],
                "ungrounded_with_citations": 0,
            },
        )
        if not record:
            row["missing"] += 1
            continue
        row["cost"] += record["cost"]
        if record["status"] != "ok":
            row["failed"] += 1
            continue
        row["plans"] += 1
        row["seconds"].append(record["seconds"])
        output = record["output"]
        row["shape_problems"] += len(output["problems"])
        points = all_points(output["plan"])
        if not found[job.key].grounded:
            row["ungrounded_with_citations"] += sum(1 for p in points if p[2])
            continue
        row["points"] += len(points)
        row["cited"] += sum(1 for p in points if p[2])
        row["made_up_ids"] += len(output["unknown_sources"])
        judged = support_records.get(f"{job.model}/{job.key}")
        if judged and judged["status"] == "ok":
            row["cost"] += judged["cost"]
            checks = judged["output"]["checks"].values()
            row["judged"] += len(checks)
            row["supported"] += sum(c["supported"] for c in checks)
            row["quote_missing"] += sum(c["judge_says"] and not c["quote_found"] for c in checks)
    for row in rows.values():
        seconds = sorted(row.pop("seconds"))
        row["median_seconds"] = seconds[len(seconds) // 2] if seconds else None
    return {
        "date": date.today().isoformat(),
        "judge": config.judge,
        "calibration": calibration_result(calibration),
        "topics": [
            {
                "id": t,
                "topic": by_topic[t].topic,
                "grounded": r.grounded,
                "best_score": r.best_score,
                "passages": len(r.passages),
                "expect_grounded": by_topic[t].expect_grounded,
            }
            for t, r in found.items()
        ],
        "models": rows,
    }


def markdown(report: dict) -> str:
    cal = report["calibration"]
    trust = (
        "not run yet"
        if cal is None
        else f"{cal['agreement']:.0%} agreement with the labels: "
        + ("trusted" if cal["trusted"] else "NOT trusted")
        + (f" (disagrees on {', '.join(cal['disagree'])})" if cal["disagree"] else "")
    )
    lines = [
        f"# Generation eval (grounded planner), {report['date']}",
        "",
        f"Judge: {report['judge']}, {trust}.",
        "",
        "## Topics and their passages",
        "",
        "| Topic | grounded | best score | passages | expected |",
        "|---|---|---|---|---|",
    ]
    for t in report["topics"]:
        best = "-" if t["best_score"] is None else f"{t['best_score']:.2f}"
        lines.append(
            f"| {t['topic']} | {'yes' if t['grounded'] else 'no'} | {best} | {t['passages']} "
            f"| {'yes' if t['expect_grounded'] else 'no'} |"
        )
    lines += [
        "",
        "## Per planner (grounded topics only, except the last column)",
        "",
        "| Model | plans | failed | shape problems | key points cited | made-up ids "
        "| cited points supported | judge said yes, quote not found "
        "| citations on ungrounded topics | median s | cost $ |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for model, r in report["models"].items():
        cited = (
            f"{r['cited']} of {r['points']} ({r['cited'] / r['points']:.0%})"
            if r["points"]
            else "-"
        )
        supported = (
            f"{r['supported']} of {r['judged']} ({r['supported'] / r['judged']:.0%})"
            if r["judged"]
            else "-"
        )
        lines.append(
            f"| {model} | {r['plans']} | {r['failed']} | {r['shape_problems']} | {cited} "
            f"| {r['made_up_ids']} "
            f"| {supported} | {r['quote_missing']} | {r['ungrounded_with_citations']} "
            f"| {r['median_seconds'] or '-'} | {r['cost']:.4f} |"
        )
    missing = {m: r["missing"] for m, r in report["models"].items() if r["missing"]}
    if missing:
        lines += ["", f"Not run yet: {missing}"]
    return "\n".join(lines).rstrip("\n") + "\n"


def write_report(report: dict) -> Path:
    folder = REPORTS / report["date"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "grounding.json").write_text(
        json.dumps(report, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    path = folder / "grounding.md"
    path.write_text(markdown(report), encoding="utf-8", newline="\n")
    return path
