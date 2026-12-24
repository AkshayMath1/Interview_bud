"""Step 4: compare models for each role on the golden dataset, and write one report.

Without --run it only shows what would run, what is already saved, and a cost estimate. It
makes no network call. See evals/README.md first: the gateway must use the evals profile.

Usage:
  uv run python -m scripts.run_evals                          # the plan and the estimate
  uv run python -m scripts.run_evals --run --limit 2          # smoke test: 2 items per role
  uv run python -m scripts.run_evals --run                    # the core set, dev split
  uv run python -m scripts.run_evals --run --size full        # every item (costs more)
  uv run python -m scripts.run_evals --run --role evaluator --models eval-openai-gpt-6-luna
  uv run python -m scripts.run_evals --report-only            # rebuild the report, no calls
  uv run python -m scripts.run_evals --run --split test --final --models <the chosen ones>
"""

import argparse
import sys

import httpx

from core.settings import get_settings
from evals import jobs as J
from evals.config import ROLES, Config, load_config
from evals.report import build_report, render, save_report
from evals.runner import Job, Runner, RunSummary, cached, paid_spend_so_far


def main() -> int:
    args = parse_args()
    config = load_config()
    if args.split in ("test", "all") and not args.final:
        print(
            "The test split (also part of --split all) is kept aside for one final check of "
            "the models you have already chosen on dev. Scores seen on it can't guide prompt "
            "changes any more. If that is what you want, add --final.",
            file=sys.stderr,
        )
        return 2
    models = chosen_models(config, args)
    gen_jobs = [
        job
        for role, names in models.items()
        for job in J.generation_jobs(
            config, role, names, J.role_items(role, args.split, args.size, args.limit), args.repeats
        )
    ]

    if args.report_only:
        return write_report(config, models, gen_jobs, args)

    estimate = show_plan(config, gen_jobs, args)
    spent = paid_spend_so_far(config)
    print(
        f"Paid so far, over all runs: ${spent:.2f} of the ${config.spend_limit:.2f} limit "
        f"(spend_limit in evals/candidates.yaml)."
    )
    if not args.run:
        print("\nNothing was run. Add --run to run it.")
        return 0
    if spent + estimate > config.spend_limit:
        print(
            f"\nNot run: ${spent:.2f} already spent plus about ${estimate:.2f} for this run would "
            f"pass the ${config.spend_limit:.2f} limit. Run less (--role, --models, --limit), "
            "or raise spend_limit on purpose.",
            file=sys.stderr,
        )
        return 2

    settings = get_settings()
    try:
        missing = models_missing_from_gateway(
            settings, {j.model for j in gen_jobs} | {config.judge}
        )
    except httpx.ConnectError:
        print(
            f"Can't reach the gateway at {settings.gateway_url}. Is Docker running? Start it, "
            "then `docker compose up -d gateway`. Nothing was run.",
            file=sys.stderr,
        )
        return 1
    if missing:
        print(
            "The gateway doesn't list: " + ", ".join(sorted(missing)) + ". Is it running with "
            "GATEWAY_PROFILE=evals? See evals/README.md.",
            file=sys.stderr,
        )
        return 1
    runner = Runner(settings, config, spent=spent)

    print("\nRunning the candidates...")
    summaries = [runner.run(gen_jobs)]
    if not args.no_judge and not summaries[-1].aborted:
        print(f"\nJudging with {config.judge}...")
        summaries.append(runner.run(judge_jobs(config, J.collect(gen_jobs), args)))
    show_summary(summaries)
    return write_report(config, models, gen_jobs, args)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--run", action="store_true", help="really call the models")
    parser.add_argument(
        "--report-only", action="store_true", help="rebuild the report from saved results"
    )
    parser.add_argument(
        "--role", action="append", choices=ROLES, help="repeat for several; default all"
    )
    parser.add_argument(
        "--models", help="comma-separated gateway names; default each role's candidates"
    )
    parser.add_argument(
        "--size",
        choices=["core", "full"],
        default="core",
        help="core: the small set (default); full: every item",
    )
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    parser.add_argument("--final", action="store_true", help="allow the held-out test split")
    parser.add_argument(
        "--limit", type=int, help="only the first N items of each role, for a smoke test"
    )
    parser.add_argument(
        "--repeats", type=int, default=1, help="run each item N times, to see consistency"
    )
    parser.add_argument(
        "--judge-repeats", type=int, default=1, help="judge each calibration reply N times"
    )
    parser.add_argument("--no-judge", action="store_true", help="skip the judge")
    return parser.parse_args()


def chosen_models(config: Config, args: argparse.Namespace) -> dict[str, list[str]]:
    roles = args.role or list(ROLES)
    wanted = args.models.split(",") if args.models else None
    if wanted:
        unknown = [m for m in wanted if m not in config.models]
        if unknown:
            raise SystemExit(f"Not in candidates.yaml: {', '.join(unknown)}")
    return {
        role: [m for m in config.roles[role].candidates if not wanted or m in wanted]
        for role in roles
    }


def judge_jobs(config: Config, store: J.Store, args) -> list[Job]:
    """The judge's work: the labelled replies first, then every reply, plan and fact check."""
    judge = config.judge
    jobs = J.calibration_judge_jobs(config, judge, args.split, args.size, args.judge_repeats)
    jobs += J.reply_judge_jobs(config, judge, store, 1)
    jobs += J.fact_judge_jobs(config, judge)
    jobs += J.plan_judge_jobs(config, judge, store)
    return jobs


# --- The plan and the estimate ---


def show_plan(config: Config, gen_jobs: list[Job], args) -> float:
    """Print what would run and what it would cost. Returns the paid estimate in dollars."""
    print(
        f"Size: {args.size}. Split: {args.split}. Repeats: {args.repeats}. Judge: {config.judge}.\n"
    )
    print(f"{'Stage':<13}{'Model':<28}{'Jobs':>5}{'Saved':>6}{'To run':>7}{'Cost':>9}  Pays")
    paid = free = 0.0

    def row(stage: str, model: str, jobs: int, saved: int, todo: int, cost: float) -> None:
        nonlocal paid, free
        is_free = config.models[model].free
        if is_free:
            free += cost
        else:
            paid += cost
        pays = "free tier" if is_free else "paid"
        print(f"{stage:<13}{model:<28}{jobs:>5}{saved:>6}{todo:>7}  ${cost:>6.3f}  {pays}")

    groups: dict[tuple[str, str], list[Job]] = {}
    for job in gen_jobs:
        groups.setdefault((job.stage, job.model), []).append(job)
    new_replies = new_plans = 0  # Still to be written, then judged.
    for (stage, model), jobs in groups.items():
        todo = [j for j in jobs if not cached(j)]
        tokens = typical_tokens(jobs, config.roles[stage].tokens)
        row(stage, model, len(jobs), len(jobs) - len(todo), len(todo),
            len(todo) * config.cost(model, *tokens))  # fmt: skip
        new_replies += len(todo) if stage == "interviewer" else 0
        new_plans += len(todo) if stage == "planner" else 0
    if not args.no_judge:
        judge = config.judge
        jobs = judge_jobs(config, J.collect(gen_jobs), args)
        plan_like = [j for j in jobs if j.stage in ("judge-plans", "judge-facts")]
        reply_like = [j for j in jobs if j not in plan_like]
        todo_replies = sum(not cached(j) for j in reply_like) + new_replies
        todo_plans = sum(not cached(j) for j in plan_like) + new_plans
        cost = todo_replies * config.cost(
            judge, *typical_tokens(reply_like, config.judge_tokens)
        ) + todo_plans * config.cost(judge, *typical_tokens(plan_like, config.plan_judge_tokens))
        todo = todo_replies + todo_plans
        row("judge", judge, todo, 0, todo, cost)
    print(
        f"\nEstimate: ${paid:.2f} paid (OpenAI). Free tier (Groq, Gemini): $0 while the keys "
        f"stay on it; ${free:.2f} at paid prices."
    )
    print(
        "Each job is at least one request; a retry adds more. Compare the free-tier jobs with "
        "your daily limits\n(Groq: console.groq.com; Gemini: aistudio.google.com, Rate limits)."
    )
    return paid


def typical_tokens(jobs: list[Job], guess: tuple[int, int]) -> tuple[float, float]:
    """Average tokens per job from saved results if there are any, else the guess."""
    records = [r for r in map(cached, jobs) if r]
    if not records:
        return guess
    n = len(records)
    return (
        sum(r["input_tokens"] for r in records) / n,
        sum(r["output_tokens"] for r in records) / n,
    )


def models_missing_from_gateway(settings, names: set[str]) -> set[str]:
    response = httpx.get(
        f"{settings.gateway_url.rstrip('/')}/v1/models",
        headers={"Authorization": f"Bearer {settings.gateway_api_key.get_secret_value()}"},
        timeout=10,
    )
    response.raise_for_status()
    listed = {entry["id"] for entry in response.json()["data"]}
    return names - listed


def show_summary(summaries: list[RunSummary]) -> None:
    done = sum(s.done for s in summaries)
    print(
        f"\nRan {done} jobs, reused {sum(s.reused for s in summaries)} saved ones, "
        f"{sum(s.model_failures for s in summaries)} failed by the model. "
        f"Cost of this run: ${sum(s.cost for s in summaries):.3f}."
    )
    for s in summaries:
        for model, why in s.skipped.items():
            print(f"Stopped {model}: {why}. Run again later to carry on.")
        if s.aborted:
            print(f"Aborted: {s.aborted}.")
    errors = [e for s in summaries for e in s.infrastructure_errors]
    if errors:
        print(
            f"{len(errors)} jobs hit an infrastructure problem. They weren't saved, so they run "
            "again next time."
        )


def write_report(config: Config, models, gen_jobs: list[Job], args) -> int:
    store = J.collect(gen_jobs)
    store |= J.collect(judge_jobs(config, store, args))
    report = build_report(
        store, models, config.judge, args.split, args.size, args.repeats, args.judge_repeats
    )
    path = save_report(report)
    print("\n" + render(report).split("## Summary")[1].split("\n## ")[0].strip())
    print(f"\nFull report: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
