"""Step 6b: the profiler eval. Which model reads a résumé or job description best?

Needs the gateway on the evals profile (GATEWAY_PROFILE=evals in .env, then
docker compose up -d gateway), and Ollama running for the local candidate.

Usage:
  uv run python -m scripts.run_profiler_eval                # the plan and the cost; calls nothing
  uv run python -m scripts.run_profiler_eval --run          # every file and model
  uv run python -m scripts.run_profiler_eval --report-only  # rebuild the report, no calls
"""

import argparse
import sys

from core.settings import get_settings
from evals import profiler as P
from evals.config import load_config
from evals.runner import Runner, cached, paid_spend_so_far
from scripts.run_evals import models_missing_from_gateway, show_summary, typical_tokens


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", action="store_true", help="call the models")
    parser.add_argument("--report-only", action="store_true", help="rebuild the report")
    parser.add_argument("--models", help="comma-separated gateway names; default all")
    args = parser.parse_args()

    config = load_config()
    settings = get_settings()
    models = args.models.split(",") if args.models else list(config.roles["profiler"].candidates)
    jobs = P.profiler_jobs(config, models)
    if args.report_only:
        print(f"Report: {P.save_report(P.build_report(jobs))}")
        return 0

    todo = [job for job in jobs if not cached(job)]
    tokens = typical_tokens(jobs, config.roles["profiler"].tokens)
    estimate = sum(
        config.cost(job.model, *tokens) for job in todo if not config.models[job.model].free
    )
    print(f"{len(jobs)} jobs, {len(todo)} not run yet. Paid models, about ${estimate:.4f}.")
    spent = paid_spend_so_far(config)
    print(f"Paid so far, over all runs: ${spent:.2f} of the ${config.spend_limit:.2f} limit.")
    if not args.run:
        print("\nNothing was run. Add --run to run it.")
        return 0
    if spent + estimate > config.spend_limit:
        print(f"\nNot run: ${spent:.2f} plus about ${estimate:.4f} would pass the limit.")
        return 2
    missing = models_missing_from_gateway(settings, set(models))
    if missing:
        print(f"The gateway doesn't list {sorted(missing)}: is GATEWAY_PROFILE=evals?")
        return 1
    summary = Runner(settings, config, spent=spent).run(jobs)
    show_summary([summary])
    print(f"Report: {P.save_report(P.build_report(jobs))}")
    return 0 if summary.aborted is None else 1


if __name__ == "__main__":
    sys.exit(main())
