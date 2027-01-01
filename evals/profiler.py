"""Step 6b: the profiler eval. Which model reads a résumé or job description best?

Each model profiles the six sample files (evals/data/uploads/, fictional people), after the
same cleaning the app does (core/privacy.py). Code scores each profile against the hand-made
answer key (evals/data/profiler.yaml): no judge model, so no judge to trust or pay.

For a résumé:
  projects   how many of the expected projects it found (recall), and how many it listed
             that aren't projects (precision)
  skills     how many expected skills appear among its skills or its projects' tools
  numbers    how many results with figures it copied ("900 ms to 300 ms": 900 and 300)
  years      total years of work, within half a year
For a job description:
  title, level, and how many required and nice-to-have skills it found, in the right list
For both:
  leaks      any contact detail or name from the file found in the profile (should be none)
"""

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from core import privacy
from core.agents import load_prompt
from core.agents.profiler import PROMPT_VERSIONS, read_profile
from evals.config import Config
from evals.runner import Job, cached

DATA = Path(__file__).parent / "data"
SAMPLES = DATA / "uploads"
KEY = DATA / "profiler.yaml"
REPORTS = Path(__file__).parent / "reports"
TASK_VERSION = 1
YEARS_TOLERANCE = 0.5
# A project name counts as found if at least this share of its words appear in one of
# the profile's project names: "Order Service Rewrite" matches "Order service rewrite (FastAPI)".
NAME_OVERLAP = 0.6


@dataclass(frozen=True)
class Item:
    id: str
    kind: str
    text: str
    expected: dict[str, Any]


def items() -> list[Item]:
    data = yaml.safe_load(KEY.read_text(encoding="utf-8"))
    return [
        Item(
            id=entry["id"],
            kind=entry["kind"],
            text=(SAMPLES / entry["file"]).read_text(encoding="utf-8"),
            expected=entry,
        )
        for entry in data["items"]
    ]


def profiler_jobs(config: Config, models: list[str]) -> list[Job]:
    role = config.roles["profiler"]
    jobs = []
    for item in items():
        version = PROMPT_VERSIONS[item.kind]
        for model in models:
            effort = config.params(model, role.effort).get("reasoning_effort")

            def work(metered, item=item):
                cleaned = privacy.clean(item.text, item.kind, item.expected.get("name", ""))
                profile = read_profile(metered, item.kind, cleaned.text)
                return {"profile": profile.model_dump(), "removed": dict(cleaned.removed)}

            jobs.append(
                Job(
                    stage="profiler",
                    model=model,
                    key=item.id,
                    fingerprint={
                        "task": TASK_VERSION,
                        "text": item.text,
                        "name": item.expected.get("name", ""),
                        "prompt": load_prompt(version),
                        "effort": effort,
                    },
                    effort=effort,
                    work=work,
                )
            )
    return jobs


# --- Scoring, by code ---


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9+#]+", text.lower()))


def same_name(expected: str, found: str) -> bool:
    want = words(expected)
    return bool(want) and len(want & words(found)) / len(want) >= NAME_OVERLAP


def has_skill(skill: str, listed: list[str]) -> bool:
    """A skill counts as found if it is one of the listed names, or a whole word inside one
    ("PostgreSQL" in "PostgreSQL query tuning"). Whole words, so "C" isn't found in "CI"."""
    pattern = re.compile(rf"(?<![\w+#]){re.escape(skill.lower())}(?![\w+#])")
    return any(pattern.search(entry.lower()) for entry in listed)


def share(found: int, total: int) -> float | None:
    return round(found / total, 3) if total else None


def score(item: Item, profile: dict) -> dict[str, Any]:
    expected = item.expected
    as_text = json.dumps(profile, ensure_ascii=False).lower()
    secrets = [s for s in expected.get("personal", []) if s.lower() in as_text]
    name = expected.get("name")
    if name:
        secrets += [part for part in name.split() if part.lower() in words(as_text)]
    result: dict[str, Any] = {"leaks": sorted(set(secrets))}
    if item.kind == "resume":
        projects = profile.get("projects", [])
        names = [p.get("name", "") for p in projects]
        found = [e for e in expected["projects"] if any(same_name(e, n) for n in names)]
        real = [n for n in names if any(same_name(e, n) for e in expected["projects"])]
        listed = profile.get("skills", []) + [t for p in projects for t in p.get("tech", [])]
        numbers = " ".join(n for p in projects for n in p.get("numbers", []))
        years = profile.get("years_experience")
        allowed = {expected["years"], round(expected["years"])} if expected["years"] else set()
        result |= {
            "project_recall": share(len(found), len(expected["projects"])),
            "project_precision": share(len(real), len(names)),
            "missed_projects": [e for e in expected["projects"] if e not in found],
            "skill_recall": share(
                sum(has_skill(s, listed) for s in expected["skills"]), len(expected["skills"])
            ),
            "number_recall": share(
                sum(n in numbers for n in expected["numbers"]), len(expected["numbers"])
            ),
            "years_right": years is not None
            and any(abs(years - y) <= YEARS_TOLERANCE for y in allowed),
        }
    else:
        required = profile.get("required_skills", [])
        optional = profile.get("nice_to_have", [])
        result |= {
            "title_right": same_name(expected["title"], profile.get("title", "")),
            "level_right": profile.get("level") == expected["level"],
            "required_recall": share(
                sum(has_skill(s, required) for s in expected["required"]),
                len(expected["required"]),
            ),
            "optional_recall": share(
                sum(has_skill(s, optional) for s in expected["nice_to_have"]),
                len(expected["nice_to_have"]),
            ),
            "optional_listed_as_required": [
                s for s in expected["nice_to_have"] if has_skill(s, required)
            ],
        }
    return result


def mean(values: list) -> float | None:
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 3) if values else None


def build_report(jobs: list[Job]) -> dict[str, Any]:
    by_id = {item.id: item for item in items()}
    rows: dict[str, dict[str, Any]] = {}
    for job in jobs:
        record = cached(job)
        if record is None:
            continue
        row = rows.setdefault(
            job.model, {"items": {}, "seconds": [], "cost": 0.0, "failures": 0, "tokens": [0, 0]}
        )
        row["seconds"].append(record["seconds"])
        row["cost"] += record["cost"]
        row["tokens"][0] += record["input_tokens"]
        row["tokens"][1] += record["output_tokens"]
        if record["status"] != "ok":
            row["failures"] += 1
            row["items"][job.key] = {"failed": record["error"][:200]}
            continue
        row["items"][job.key] = score(by_id[job.key], record["output"]["profile"])
    summary = {}
    for model, row in rows.items():
        scored = [s for s in row["items"].values() if "failed" not in s]
        summary[model] = {
            "files": len(row["items"]),
            "failures": row["failures"],
            "project_recall": mean([s.get("project_recall") for s in scored]),
            "project_precision": mean([s.get("project_precision") for s in scored]),
            "skill_recall": mean([s.get("skill_recall") for s in scored]),
            "number_recall": mean([s.get("number_recall") for s in scored]),
            "years_right": sum(bool(s.get("years_right")) for s in scored if "years_right" in s),
            "title_right": sum(bool(s.get("title_right")) for s in scored if "title_right" in s),
            "level_right": sum(bool(s.get("level_right")) for s in scored if "level_right" in s),
            "required_recall": mean([s.get("required_recall") for s in scored]),
            "optional_recall": mean([s.get("optional_recall") for s in scored]),
            "leaks": sum(len(s["leaks"]) for s in scored),
            "median_seconds": sorted(row["seconds"])[len(row["seconds"]) // 2],
            "cost": round(row["cost"], 5),
            "tokens": row["tokens"],
        }
    return {"date": date.today().isoformat(), "summary": summary, "details": rows}


def save_report(report: dict[str, Any]) -> Path:
    folder = REPORTS / report["date"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "profiler.json").write_text(
        json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    path = folder / "profiler.md"
    path.write_text(markdown(report), encoding="utf-8", newline="\n")
    return path


def markdown(report: dict[str, Any]) -> str:
    resumes = sum(1 for i in items() if i.kind == "resume")
    jds = len(items()) - resumes
    lines = [
        f"# Profiler eval, {report['date']}",
        "",
        f"{resumes} résumés and {jds} job descriptions from evals/data/uploads/ (fictional), "
        "cleaned as the app cleans them, then profiled once by each model. Scored by code "
        "against evals/data/profiler.yaml. Recall and precision are averages over the files.",
        "",
        "| Model | Failed | Projects found | Projects real | Skills found | Numbers copied "
        f"| Years right (of {resumes}) | Title right (of {jds}) | Level right (of {jds}) "
        "| Required found | Nice-to-have found | Leaks | Median s | Cost $ |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for model, s in report["summary"].items():
        lines.append(
            f"| {model} | {s['failures']} | {s['project_recall']} | {s['project_precision']} "
            f"| {s['skill_recall']} | {s['number_recall']} | {s['years_right']} "
            f"| {s['title_right']} | {s['level_right']} | {s['required_recall']} "
            f"| {s['optional_recall']} | {s['leaks']} | {s['median_seconds']:.1f} "
            f"| {s['cost']:.4f} |"
        )
    lines += ["", "## Per file", ""]
    for model, row in report["details"].items():
        lines.append(f"### {model}")
        lines.append("")
        for key, scored in row["items"].items():
            shown = {k: v for k, v in scored.items() if v not in ([], None)}
            lines.append(f"- {key}: {json.dumps(shown, ensure_ascii=False)}")
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"
