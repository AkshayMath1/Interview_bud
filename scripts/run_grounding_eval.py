"""Step 6a: the generation eval. Are the planner's key points backed by what they cite?

Needs the knowledge server (docker compose up -d) with the docs loaded, and the gateway on
the evals profile (GATEWAY_PROFILE=evals in .env, then docker compose up -d gateway).

Usage:
  uv run python -m scripts.run_grounding_eval                 # the plan and the cost; calls nothing
  uv run python -m scripts.run_grounding_eval --run --limit 1 # smoke test: 1 topic per model
  uv run python -m scripts.run_grounding_eval --run           # every topic and model
  uv run python -m scripts.run_grounding_eval --report-only   # rebuild the report, no calls
"""

import argparse
import sys

from core.knowledge import KnowledgeUnavailable
from core.settings import get_settings
from evals import grounding as G
from evals.config import load_config
from evals.runner import Job, Runner, cached, paid_spend_so_far
from scripts.run_evals import models_missing_from_gateway, show_summary, typical_tokens

# Guesses per call for the estimate, [input, output] tokens, until results are saved. Step 4
# measured sol's plans at about 850 in and 1,300 out; six passages add about 2,000 in and
# the sources fields a little out. Step 4's judge read 1,300 to 1,800 tokens a plan and
# wrote 1,300 to 2,500; here it reads the passages too.
PLAN_TOKENS = (3100, 1500)
SUPPORT_TOKENS = (3500, 2200)


def main() -> int:
    args = parse_args()
    config = load_config()
    settings = get_settings()
    models = args.models.split(",") if args.models else list(config.roles["planner"].candidates)
    topics = G.topics()[: args.limit] if args.limit else G.topics()
    try:
        found = {t.id: G.passages_for(settings, t) for t in topics}
    except KnowledgeUnavailable as error:
        print(f"{error}. Start it with: docker compose up -d knowledge", file=sys.stderr)
        return 1
    plans = G.planner_jobs(config, models, found)
    calibration = G.calibration_job(config)

    if args.report_only:
        return report(config, plans, found, calibration)

    estimate = show_plan(config, plans, calibration, found)
    spent = paid_spend_so_far(config)
    print(f"Paid so far, over all runs: ${spent:.2f} of the ${config.spend_limit:.2f} limit.")
    if not args.run:
        print("\nNothing was run. Add --run to run it.")
        return 0
    if spent + estimate > config.spend_limit:
        print(
            f"\nNot run: ${spent:.2f} spent plus about ${estimate:.2f} would pass the limit.",
            file=sys.stderr,
        )
        return 2
    missing = models_missing_from_gateway(settings, set(models) | {config.judge})
    if missing:
        print(
            "The gateway doesn't list: "
            + ", ".join(sorted(missing))
            + ". Is GATEWAY_PROFILE=evals?",
            file=sys.stderr,
        )
        return 1

    runner = Runner(settings, config, spent=spent)
    print(f"\nChecking the judge on the labelled pairs ({config.judge})...")
    summaries = [runner.run([calibration])]
    print("\nPlanning...")
    summaries.append(runner.run(plans))
    print(f"\nJudging support ({config.judge})...")
    summaries.append(runner.run(G.support_jobs(config, plans, found)))
    show_summary(summaries)
    return report(config, plans, found, calibration)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--run", action="store_true", help="run it (without: only the plan)")
    parser.add_argument("--limit", type=int, help="only the first N topics")
    parser.add_argument("--models", help="comma-separated planner candidates")
    parser.add_argument("--report-only", action="store_true", help="rebuild the report")
    return parser.parse_args()


def show_plan(config, plans: list[Job], calibration: Job, found) -> float:
    """Print what would run and its paid cost. Returns the paid estimate in dollars."""
    paid = 0.0
    print(f"{'Stage':<28}{'Model':<30}{'jobs':>5}{'saved':>7}{'paid $':>9}")
    groups: dict[str, list[Job]] = {}
    for job in plans:
        groups.setdefault(job.model, []).append(job)
    rows = [("grounded-planner", m, js, PLAN_TOKENS) for m, js in groups.items()]
    grounded_topics = sum(1 for r in found.values() if r.grounded)
    # One judge call per grounded plan, saved or still to come. Only saved plans have judge
    # jobs yet, so the ones already judged are counted from those.
    judged = sum(1 for j in G.support_jobs(config, plans, found) if cached(j))
    judge_guess = [
        ("judge-support", config.judge, (grounded_topics * len(groups), judged), SUPPORT_TOKENS),
        ("judge-support-calibration", config.judge, [calibration], SUPPORT_TOKENS),
    ]
    for stage, model, jobs, guess in rows + judge_guess:
        if isinstance(jobs, tuple):
            (count, saved), todo_tokens = jobs, guess
        else:
            count = len(jobs)
            saved = sum(1 for j in jobs if cached(j))
            todo_tokens = typical_tokens(jobs, guess)
        todo = count - saved
        cost = 0.0 if config.models[model].free else todo * config.cost(model, *todo_tokens)
        paid += cost
        print(f"{stage:<28}{model:<30}{count:>5}{saved:>7}{cost:>9.3f}")
    print(f"Paid estimate for what isn't saved yet: ${paid:.2f}")
    return paid


def report(config, plans, found, calibration) -> int:
    built = G.build_report(config, plans, G.support_jobs(config, plans, found), calibration, found)
    path = G.write_report(built)
    print("\n" + G.markdown(built))
    print(f"Report: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
