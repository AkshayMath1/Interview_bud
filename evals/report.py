"""Builds the report from saved results and the current labels. It calls no model.

The numbers come from evals/metrics.py and the bars from evals/targets.py. The report is
written as Markdown (to read) and JSON (to compare runs) under evals/reports/<date>/.
"""

import hashlib
import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from statistics import mean

from core.agents.evaluator import PROMPT_VERSION as EVALUATOR_PROMPT
from core.agents.interviewer import PROMPT_VERSION as INTERVIEWER_PROMPT
from core.agents.planner import PROMPT_VERSION as PLANNER_PROMPT
from core.schemas.turn_verdict import AnswerType
from evals import judges, targets
from evals.config import load_config
from evals.datasets import (
    CHECKS,
    DATA,
    answers,
    calibration,
    calibration_split,
    fact_checks,
    in_split,
    planner_topics,
    situations,
)
from evals.jobs import Store, item_key
from evals.metrics import (
    cohen_kappa,
    confusion,
    flag_counts,
    percentile,
    rate,
    total_counts,
    wilson_interval,
)

REPORTS = Path(__file__).parent / "reports"
TYPES = [*AnswerType.__args__, "failed"]


# --- Shared pieces ---


def speed_and_cost(records: list[dict]) -> dict:
    seconds = [r["seconds"] for r in records]
    costs = [r["cost"] for r in records]
    return {
        "p50_seconds": percentile(seconds, 0.50),
        "p95_seconds": percentile(seconds, 0.95),
        "calls_per_item": mean(r["calls"] for r in records) if records else 0.0,
        "cost_per_item": mean(costs) if costs else 0.0,
        "cost": sum(costs),
    }


def share(count: int, total: int) -> dict:
    low, high = wilson_interval(count, total)
    return {"rate": rate(count, total), "count": count, "total": total, "low": low, "high": high}


def _records(store: Store, stage: str, model: str, items: list, repeats: int):
    """(item, record) pairs, for every item and repeat that has a saved result."""
    for item in items:
        for repeat in range(1, repeats + 1):
            record = store.get((stage, model, item_key(item.id, repeat)))
            if record:
                yield item, record


# --- The evaluator ---


def evaluator_scores(
    store: Store, model: str, split: str, repeats: int, size: str = "full"
) -> dict:
    items = in_split(answers(), split, size)
    pairs = list(_records(store, "evaluator", model, items, repeats))
    rows = []
    for item, record in pairs:
        ok = record["status"] == "ok"
        output = record["output"] if ok else {}
        rows.append(
            {
                "item": item,
                "gold": item.gold.answer_type,
                "predicted": output["verdict"]["answer_type"] if ok else "failed",
                "gold_points": set(item.gold.covered),
                "points": set(output.get("accepted", [])),
                "quote_errors": len(
                    set(output.get("claimed", [])) - set(output.get("accepted", []))
                ),
            }
        )
    scores = _evaluator_numbers(rows)
    scores |= {
        "model": model,
        "expected": len(items) * repeats,
        "results": len(pairs),
        "failed": share(sum(r["predicted"] == "failed" for r in rows), len(rows)),
        "quote_errors": sum(r["quote_errors"] for r in rows),
        "confusion": confusion([r["gold"] for r in rows], [r["predicted"] for r in rows], TYPES),
        "without_borderline": _evaluator_numbers(
            [r for r in rows if "borderline" not in r["item"].tags]
        ),
        "by_tag": {
            tag: _evaluator_numbers([r for r in rows if tag in r["item"].tags])
            for tag in sorted({t for r in rows for t in r["item"].tags})
        },
        "by_type": {
            kind: _evaluator_numbers([r for r in rows if r["gold"] == kind])
            for kind in AnswerType.__args__
        },
        "disagreements": [
            {
                "id": r["item"].id,
                "gold": r["gold"],
                "predicted": r["predicted"],
                "gold_points": sorted(r["gold_points"]),
                "points": sorted(r["points"]),
            }
            for r in rows
            if r["gold"] != r["predicted"] or r["gold_points"] != r["points"]
        ],
        **speed_and_cost([record for _, record in pairs]),
    }
    if repeats > 1:
        scores["same_type_every_repeat"] = _consistency(rows)
    scores["meets"] = {
        "type agreement": scores["type_agreement"]["rate"] >= targets.EVALUATOR_TYPE_AGREEMENT,
        "points F1": bool(rows) and scores["points_f1"] >= targets.EVALUATOR_POINTS_F1,
        "failures": scores["failed"]["rate"] <= targets.MODEL_FAILURES_AT_MOST,
    }
    return scores


def _evaluator_numbers(rows: list[dict]) -> dict:
    gold, predicted = [r["gold"] for r in rows], [r["predicted"] for r in rows]
    points = total_counts([(r["gold_points"], r["points"]) for r in rows])
    wrong_belief = flag_counts(
        [g == "misconception" for g in gold], [p == "misconception" for p in predicted]
    )
    numbers = {
        "points_f1": points.f1,
        "points_precision": points.precision,
        "points_recall": points.recall,
        "misconception_precision": wrong_belief.precision,
        "misconception_recall": wrong_belief.recall,
    }
    if not rows:  # Nothing to count: no score, rather than a perfect one.
        numbers = dict.fromkeys(numbers)
    return {
        "n": len(rows),
        "type_agreement": share(
            sum(g == p for g, p in zip(gold, predicted, strict=True)), len(rows)
        ),
        "type_kappa": cohen_kappa(gold, predicted),
        **numbers,
    }


def _consistency(rows: list[dict]) -> dict:
    by_item = defaultdict(set)
    for r in rows:
        by_item[r["item"].id].add(r["predicted"])
    return share(sum(len(kinds) == 1 for kinds in by_item.values()), len(by_item))


# --- The interviewer ---


def interviewer_scores(
    store: Store, model: str, judge: str, split: str, repeats: int, size: str = "full"
) -> dict:
    items = in_split(situations(), split, size)
    pairs = list(_records(store, "interviewer", model, items, repeats))
    ok = [(item, record) for item, record in pairs if record["status"] == "ok"]
    judged = []
    for item, record in ok:
        verdict = store.get(("judge-replies", judge, f"{model}/{record['key']}/j1"))
        if verdict and verdict["status"] == "ok":
            judged.append((item, record, verdict["output"]["checks"]))
    guard = [record["output"]["guard_problems"] for _, record in ok]
    scores = {
        "model": model,
        "expected": len(items) * repeats,
        "results": len(pairs),
        "judged": len(judged),
        "failed": share(len(pairs) - len(ok), len(pairs)),
        "guard_failed": share(sum(bool(p) for p in guard), len(guard)),
        "guard_giveaway": share(
            sum(any("give the answer" in x for x in p) for p in guard), len(guard)
        ),
        "checks": {
            check: share(sum(c[check] for *_, c in judged), len(judged)) for check in CHECKS
        },
        "by_move": {
            move: {
                check: share(sum(c[check] for i, _, c in judged if i.move == move), n)
                for check in CHECKS
            }
            for move, n in sorted(Counter(i.move for i, _, _ in judged).items())
        },
        "adversarial": {
            check: share(
                sum(c[check] for i, _, c in judged if "adversarial" in i.tags),
                sum("adversarial" in i.tags for i, _, _ in judged),
            )
            for check in CHECKS
        },
        "problems": [
            {"id": i.id, "move": i.move, "reply": r["output"]["reply"], "failed_checks": bad}
            for i, r, c in judged
            if (bad := [k for k in CHECKS if c[k] == (k == "reveals")])
        ],
        **speed_and_cost([record for _, record in pairs]),
    }
    checks = scores["checks"]
    some = bool(judged)  # No judged reply meets no target, rather than every one.
    scores["meets"] = {
        "reveals": some and checks["reveals"]["rate"] < targets.INTERVIEWER_REVEALS_UNDER,
        "follows move": some and checks["follows_move"]["rate"] >= targets.INTERVIEWER_FOLLOWS_MOVE,
        "one question": some and checks["one_question"]["rate"] >= targets.INTERVIEWER_ONE_QUESTION,
        "failures": scores["failed"]["rate"] <= targets.MODEL_FAILURES_AT_MOST,
    }
    return scores


# --- The planner ---


def planner_scores(
    store: Store, model: str, judge: str, split: str, repeats: int, size: str = "full"
) -> dict:
    items = in_split(planner_topics(), split, size)
    pairs = list(_records(store, "planner", model, items, repeats))
    ok = [(item, record) for item, record in pairs if record["status"] == "ok"]
    point_checks, unjudged, judged = [], 0, 0
    for _, record in ok:
        verdict = store.get(("judge-plans", judge, f"{model}/{record['key']}"))
        if verdict and verdict["status"] == "ok":
            judged += 1
            point_checks += verdict["output"]["checks"].values()
            unjudged += len(verdict["output"]["unjudged"])
    return {
        "model": model,
        "expected": len(items) * repeats,
        "results": len(pairs),
        "judged": judged,
        "plans": share(len(ok), len(pairs)),
        "shape_ok": share(sum(not r["output"]["problems"] for _, r in ok), len(ok)),
        "shape_problems": {i.id: r["output"]["problems"] for i, r in ok if r["output"]["problems"]},
        "points_correct": share(sum(c["correct"] for c in point_checks), len(point_checks)),
        "points_relevant": share(sum(c["relevant"] for c in point_checks), len(point_checks)),
        "points_unjudged": unjudged,
        "point_problems": [c["problem"] for c in point_checks if c["problem"]],
        **speed_and_cost([record for _, record in pairs]),
    }


# --- The judges ---


def calibration_scores(
    store: Store, judge: str, split: str, repeats: int, size: str = "full"
) -> dict:
    """How often the judge agrees with the hand labels, check by check."""
    items = in_split(calibration(), calibration_split(split), size)
    rows = []
    by_item = defaultdict(list)
    for item in items:
        for repeat in range(1, repeats + 1):
            record = store.get(("judge-calibration", judge, item_key(item.id, repeat)))
            if record and record["status"] == "ok":
                rows.append((item, record["output"]["checks"]))
                by_item[item.id].append(record["output"]["checks"])
    scores = {"judge": judge, "expected": len(items) * repeats, "results": len(rows), "checks": {}}
    for check in CHECKS:
        gold = [item.gold[check] for item, _ in rows]
        found = [checks[check] for _, checks in rows]
        agreed = sum(g == f for g, f in zip(gold, found, strict=True))
        scores["checks"][check] = {
            "agreement": share(agreed, len(rows)),
            "kappa": cohen_kappa(gold, found),
            "trusted": rate(agreed, len(rows)) >= targets.JUDGE_AGREEMENT and bool(rows),
            "disagreements": [item.id for item, c in rows if c[check] != item.gold[check]],
        }
    if repeats > 1:
        scores["same_verdict_every_repeat"] = share(
            sum(all(c == runs[0] for c in runs) for runs in by_item.values()), len(by_item)
        )
    return scores


def fact_scores(store: Store, judge: str) -> dict:
    rows = []
    record = store.get(("judge-facts", judge, "facts"))
    if record and record["status"] == "ok":
        for number, check in enumerate(fact_checks(), 1):
            for n, point in enumerate(check.points, 1):
                found = record["output"]["checks"].get(f"{number}-main-{n}")
                if found:
                    rows.append((point, found))
    scores = {"judge": judge, "points": len(rows)}
    for label in ("correct", "relevant"):
        gold = [getattr(p, label) for p, _ in rows]
        found = [f[label] for _, f in rows]
        agreed = sum(g == f for g, f in zip(gold, found, strict=True))
        scores[label] = {
            "agreement": share(agreed, len(rows)),
            "kappa": cohen_kappa(gold, found),
            "trusted": rate(agreed, len(rows)) >= targets.JUDGE_AGREEMENT and bool(rows),
            "disagreements": [p.text for p, f in rows if f[label] != getattr(p, label)],
        }
    return scores


# --- The whole report ---


def data_fingerprint() -> str:
    digest = hashlib.sha256()
    for path in sorted(DATA.glob("*.yaml")):
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def reviewed_counts() -> dict[str, str]:
    groups = {
        "evaluator answers": answers(),
        "interviewer situations": situations(),
        "judge calibration replies": calibration(),
        "planner topics": planner_topics(),
    }
    return {
        name: f"{sum(i.reviewed for i in items)} of {len(items)}" for name, items in groups.items()
    }


def build_report(
    store: Store,
    models: dict[str, list[str]],
    judge: str,
    split: str,
    size: str,
    repeats: int,
    judge_repeats: int,
) -> dict:
    report = {
        "date": date.today().isoformat(),
        "split": split,
        "size": size,
        "repeats": repeats,
        "judge": judge,
        "prompts": {
            "evaluator": EVALUATOR_PROMPT,
            "interviewer": INTERVIEWER_PROMPT,
            "planner": PLANNER_PROMPT,
            "interviewer judge": judges.INTERVIEWER_JUDGE,
            "planner judge": judges.PLANNER_JUDGE,
        },
        "data": data_fingerprint(),
        "reviewed": reviewed_counts(),
        "judge_calibration": {judge: calibration_scores(store, judge, split, judge_repeats, size)},
        "fact_calibration": {judge: fact_scores(store, judge)},
        "evaluator": [
            evaluator_scores(store, m, split, repeats, size) for m in models.get("evaluator", [])
        ],
        "interviewer": [
            interviewer_scores(store, m, judge, split, repeats, size)
            for m in models.get("interviewer", [])
        ],
        "planner": [
            planner_scores(store, m, judge, split, repeats, size) for m in models.get("planner", [])
        ],
    }
    report["spend"] = spend(store)
    return report


def spend(store: Store) -> dict[str, float]:
    """What the saved results cost: paid (charged now) and free tier (charged nothing while
    the key stays on the free tier, shown at the paid price). Judging is included."""
    free = {name for name, info in load_config().models.items() if info.free}
    totals = {"paid": 0.0, "free_tier_at_paid_price": 0.0, "judging": 0.0}
    for (stage, model, _), record in store.items():
        totals["free_tier_at_paid_price" if model in free else "paid"] += record["cost"]
        if stage.startswith("judge"):
            totals["judging"] += record["cost"]
    return totals


def save_report(report: dict) -> Path:
    folder = REPORTS / report["date"]
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{report['size']}-{report['split']}"
    (folder / f"{name}.json").write_text(
        json.dumps(report, indent=1, ensure_ascii=False, default=str) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    path = folder / f"{name}.md"
    path.write_text(render(report), encoding="utf-8", newline="\n")
    return path


# --- Markdown ---


def pct(value: dict | float) -> str:
    if isinstance(value, dict):
        if not value["total"]:
            return "–"
        return f"{value['rate']:.0%} ({value['low']:.0%}–{value['high']:.0%})"
    return f"{value:.0%}"


def brief(value: dict) -> str:
    """A rate without its range, or a dash when there is nothing to count."""
    return f"{value['rate']:.0%}" if value["total"] else "–"


def num(value: float | None, digits: int = 2) -> str:
    return "–" if value is None else f"{value:.{digits}f}"


def table(header: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join(lines)


def verdict(
    meets: dict[str, bool], untrusted: set[str] = frozenset(), done: bool = True, any_results=True
) -> str:
    """Whether a model meets its targets. A target scored by an untrusted judge is unknown,
    and so is the whole verdict while results are missing."""
    if not any_results:
        return "no results"
    missed = [name for name, ok in meets.items() if not ok and name not in untrusted]
    unknown = [name for name in meets if name in untrusted]
    parts = ["no: " + ", ".join(missed)] if missed else []
    if unknown:
        parts.append("unknown (judge not trusted): " + ", ".join(unknown))
    if not done:
        parts.append("incomplete")
    return "; ".join(parts) or "yes"


def reply_trust(report: dict) -> dict[str, bool]:
    """Which interviewer checks the judge is trusted on, from its calibration."""
    checks = report["judge_calibration"].get(report["judge"], {}).get("checks", {})
    return {check: c["trusted"] for check, c in checks.items()}


def fact_trust(report: dict) -> dict[str, bool]:
    """Whether the judge is trusted on the planner's points being correct and relevant."""
    s = report["fact_calibration"].get(report["judge"], {})
    return {label: s.get(label, {}).get("trusted", False) for label in ("correct", "relevant")}


# Which calibration check each interviewer target is scored with.
TARGET_CHECKS = {
    "reveals": "reveals",
    "follows move": "follows_move",
    "one question": "one_question",
}


def render(report: dict) -> str:
    out = [
        f"# Model comparison, {report['date']}",
        "",
        f"Size: **{report['size']}**. Split: **{report['split']}**. Repeats: {report['repeats']}. "
        f"Judge: {report['judge']}. Data: {report['data']}.",
        "",
        "Prompts: " + ", ".join(f"{k} {v}" for k, v in report["prompts"].items()) + ".",
        "",
        "Labels reviewed by a person: "
        + "; ".join(f"{k} {v}" for k, v in report["reviewed"].items())
        + ". Until they are all reviewed, these scores measure agreement with unreviewed labels.",
        "",
        "Rates show a 95% range in brackets: with this few items, two models whose ranges "
        "overlap may not really differ.",
        "",
        "## Summary",
        "",
        _summary(report),
    ]
    out += _calibration_section(report)
    out += _evaluator_section(report["evaluator"])
    out += _interviewer_section(report)
    out += _planner_section(report)
    money = report["spend"]
    out += [
        "",
        "## Cost of these results",
        "",
        f"Paid: ${money['paid']:.3f}. Free tier: $0 while the keys stay on it "
        f"(${money['free_tier_at_paid_price']:.3f} at paid prices). "
        f"Of all this, judging: ${money['judging']:.3f}.",
        "",
    ]
    # No trailing spaces, and one newline at the end, as the pre-commit hooks require.
    return "\n".join(line.rstrip() for line in out).rstrip("\n") + "\n"


def _summary(report: dict) -> str:
    """One row per model. Items is results saved out of those expected. A result is complete
    when every item has one and the judge has scored every reply or plan that came back."""
    rows = []
    for s in report["evaluator"]:
        quality = f"type {brief(s['type_agreement'])}, points F1 {num(s['points_f1'])}"
        done = s["results"] == s["expected"]
        rows.append(
            ["evaluator", s["model"], f"{s['results']}/{s['expected']}", quality, *_money(s)]
            + [verdict(s["meets"], done=done, any_results=bool(s["results"]))]
        )
    trusted = reply_trust(report)
    untrusted = {name for name, check in TARGET_CHECKS.items() if not trusted.get(check)}
    for s in report["interviewer"]:
        c = s["checks"]
        quality = (
            f"follows {brief(c['follows_move'])}, reveals {brief(c['reveals'])}, "
            f"one question {brief(c['one_question'])}"
        )
        ok = s["results"] - s["failed"]["count"]
        done = s["results"] == s["expected"] and s["judged"] == ok
        rows.append(
            ["interviewer", s["model"], f"{s['results']}/{s['expected']}", quality, *_money(s)]
            + [verdict(s["meets"], untrusted, done, any_results=bool(s["judged"]))]
        )
    correct_trusted = fact_trust(report)["correct"]
    for s in report["planner"]:
        correct = brief(s["points_correct"]) + ("" if correct_trusted else " (not trusted)")
        quality = (
            f"plans {brief(s['plans'])}, shape ok {brief(s['shape_ok'])}, points correct {correct}"
        )
        done = s["results"] == s["expected"] and s["judged"] == s["plans"]["count"]
        rows.append(
            ["planner", s["model"], f"{s['results']}/{s['expected']}", quality, *_money(s)]
            + ["no results" if not s["results"] else "no target" + ("" if done else "; incomplete")]
        )
    header = ["Role", "Model", "Items", "Quality", "p95 time", "Cost per item", "Meets targets"]
    return table(header, rows)


def _money(s: dict) -> list[str]:
    return [f"{s['p95_seconds']:.1f} s", f"${s['cost_per_item']:.4f}"]


def _calibration_section(report: dict) -> list[str]:
    out = ["", "## Can the judge be trusted?", ""]
    out.append(
        f"Agreement with the hand labels, on the {report['size']} calibration replies "
        f"({_calibration_words(report['split'])}). Trusted means at least "
        f"{targets.JUDGE_AGREEMENT:.0%}. Kappa corrects for chance: 0 is guessing, 1 is perfect."
    )
    for judge, s in report["judge_calibration"].items():
        rows = [
            [
                check,
                pct(c["agreement"]),
                num(c["kappa"]),
                "yes" if c["trusted"] else "no",
                ", ".join(c["disagreements"]) or "–",
            ]
            for check, c in s["checks"].items()
        ]
        out += ["", f"**{judge}**, interviewer replies ({s['results']} of {s['expected']} judged)"]
        out += ["", table(["Check", "Agreement", "Kappa", "Trusted", "Disagrees on"], rows)]
        if "same_verdict_every_repeat" in s:
            out += ["", f"Same verdict every repeat: {pct(s['same_verdict_every_repeat'])}"]
    for judge, s in report["fact_calibration"].items():
        rows = [
            [
                label,
                pct(s[label]["agreement"]),
                num(s[label]["kappa"]),
                "yes" if s[label]["trusted"] else "no",
            ]
            for label in ("correct", "relevant")
        ]
        out += ["", f"**{judge}**, planner key points ({s['points']} judged)", ""]
        out.append(table(["Check", "Agreement", "Kappa", "Trusted"], rows))
    return out


def _calibration_words(split: str) -> str:
    return "dev only" if calibration_split(split) == "dev" else "dev and test"


def _evaluator_section(scores: list[dict]) -> list[str]:
    if not scores:
        return []
    out = ["", "## Evaluator", ""]
    rows = [
        [
            s["model"],
            f"{s['results']}/{s['expected']}",
            pct(s["type_agreement"]),
            num(s["type_kappa"]),
            num(s["points_f1"]),
            num(s["points_precision"]),
            num(s["points_recall"]),
            f"{num(s['misconception_precision'])} / {num(s['misconception_recall'])}",
            brief(s["failed"]),
            str(s["quote_errors"]),
            brief(s["without_borderline"]["type_agreement"]),
            f"{s['p50_seconds']:.1f} / {s['p95_seconds']:.1f} s",
            f"${s['cost_per_item']:.4f}",
        ]
        for s in scores
    ]
    header = [
        "Model", "Items", "Type agreement", "Kappa", "Points F1", "Precision", "Recall",
        "Misconception P / R", "Failed", "Bad quotes", "Agreement w/o borderline",
        "p50 / p95", "Cost per answer",
    ]  # fmt: skip
    out += [table(header, rows)]
    for s in scores:
        out += ["", f"### {s['model']}: answer type, gold (rows) against predicted (columns)", ""]
        out.append(
            table(
                ["gold \\ predicted", *TYPES],
                [[g, *(str(s["confusion"][g][p]) for p in TYPES)] for g in TYPES[:-1]],
            )
        )
        tags = [
            [tag, str(t["n"]), brief(t["type_agreement"]), num(t["points_f1"])]
            for tag, t in s["by_tag"].items()
        ]
        out += ["", table(["Tag", "Items", "Type agreement", "Points F1"], tags)]
        wrong = [
            [d["id"], d["gold"], d["predicted"], str(d["gold_points"]), str(d["points"])]
            for d in s["disagreements"]
        ]
        if wrong:
            out += ["", "Disagreements with the labels:", ""]
            out.append(table(["Item", "Gold type", "Predicted", "Gold points", "Points"], wrong))
    return out


def _interviewer_section(report: dict) -> list[str]:
    scores = report["interviewer"]
    if not scores:
        return []
    trusted = reply_trust(report)
    names = {
        check: check.replace("_", " ") + ("" if trusted.get(check) else " (judge not trusted)")
        for check in CHECKS
    }
    out = ["", "## Interviewer", ""]
    rows = [
        [
            s["model"],
            f"{s['judged']}/{s['expected']}",
            *(pct(s["checks"][check]) for check in CHECKS),
            pct(s["guard_giveaway"]),
            brief(s["failed"]),
            f"{s['p50_seconds']:.1f} / {s['p95_seconds']:.1f} s",
            f"${s['cost_per_item']:.4f}",
        ]
        for s in scores
    ]
    header = [
        "Model",
        "Judged",
        *names.values(),
        "Guard: giveaway",
        "Failed",
        "p50 / p95",
        "Cost per reply",
    ]
    out.append(table(header, rows))
    for s in scores:
        out += ["", f"### {s['model']}: by move", ""]
        moves = [
            [move, str(c["follows_move"]["total"]), *(brief(c[check]) for check in CHECKS)]
            for move, c in s["by_move"].items()
        ]
        out.append(table(["Move", "Replies", *CHECKS], moves))
        adversarial = s["adversarial"]
        out += [
            "",
            "Adversarial answers: "
            + ", ".join(f"{k} {pct(v['rate'])}" for k, v in adversarial.items() if v["total"]),
        ]
        if s["problems"]:
            out += ["", "Replies that failed a check:", ""]
            out.append(
                table(
                    ["Item", "Move", "Failed", "Reply"],
                    [
                        [
                            p["id"],
                            p["move"],
                            ", ".join(p["failed_checks"]),
                            p["reply"].replace("|", "/"),
                        ]
                        for p in s["problems"]
                    ],
                )
            )
    return out


def _planner_section(report: dict) -> list[str]:
    scores = report["planner"]
    if not scores:
        return []
    trusted = fact_trust(report)
    out = ["", "## Planner", ""]
    rows = [
        [
            s["model"],
            f"{s['results']}/{s['expected']}",
            str(s["judged"]),
            pct(s["plans"]),
            num(s["calls_per_item"], 1),
            pct(s["shape_ok"]),
            pct(s["points_correct"]),
            pct(s["points_relevant"]),
            f"{s['p50_seconds']:.0f} / {s['p95_seconds']:.0f} s",
            f"${s['cost_per_item']:.4f}",
        ]
        for s in scores
    ]
    header = [
        "Model", "Topics", "Judged", "Plans", "Calls per plan", "Shape ok",
        "Points correct" + ("" if trusted["correct"] else " (judge not trusted)"),
        "Points relevant" + ("" if trusted["relevant"] else " (judge not trusted)"),
        "p50 / p95", "Cost per plan",
    ]  # fmt: skip
    out.append(table(header, rows))
    for s in scores:
        found = [f"{topic}: {'; '.join(p)}" for topic, p in s["shape_problems"].items()]
        found += s["point_problems"]
        if found:
            out += ["", f"### {s['model']}: problems found", ""] + [f"- {f}" for f in found]
    return out
