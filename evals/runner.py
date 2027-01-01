"""Runs eval jobs against the gateway, saves each result, and never pays twice for one.

Every finished job is saved as JSON under evals/runs/ (git-ignored). A job runs again only
if anything that could change its result changes: the item, the prompt text, the settings.
So an interrupted run resumes where it stopped, and a report can be rebuilt for free.

Three kinds of failure are kept apart, because they mean different things:
- the model failed (no usable reply after its tries): saved, and counted against the model;
- the infrastructure failed (rate limit, budget, gateway down): not saved, so the next run
  tries again, and never counted against the model;
- anything else is a bug in the eval: not saved, and the run stops so it can be fixed.
"""

import hashlib
import json
import re
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from openai import APIConnectionError, APIStatusError

from core.agents.evaluator import EvaluatorFailed
from core.agents.interviewer import InterviewerFailed
from core.agents.planner import PlannerFailed
from core.agents.profiler import ProfilerFailed
from core.models import gateway_model
from core.settings import Settings
from evals.config import Config
from evals.judges import JudgeFailed
from evals.metering import MeteredModel

RUNS = Path(__file__).parent / "runs"

# A model that hits the same infrastructure problem this many times in one run is stopped,
# because more calls would only hit it again. One server error can be a blip; three in a
# run is a pattern.
SERVER_ERRORS_BEFORE_STOP = 3

# Free tiers limit requests per minute as well as per day. A per-minute limit clears if we
# wait a minute; a daily one doesn't. So on a rate limit, wait and try the job again, twice,
# and only then stop the model until the next run.
RATE_LIMIT_WAIT_SECONDS = 60
RATE_LIMIT_RETRIES = 2

# The app's own "no usable reply after every try". Only these count against a model. Any
# other error is a bug in the eval itself, and must not be saved as the model's failure.
MODEL_FAILURES = (EvaluatorFailed, InterviewerFailed, PlannerFailed, ProfilerFailed, JudgeFailed)

# How the gateway says a candidate's daily budget is spent. LiteLLM 1.114.2 raises a plain
# ValueError, "No deployments available - crossed budget: Exceeded budget for deployment ..."
# (router_strategy/budget_limiter.py), which the proxy sends as a 500. Matched as phrases,
# not the bare word: an error can quote a model's reply, and a reply may say "latency budget".
BUDGET_SPENT = re.compile(r"crossed budget|exceeded budget", re.IGNORECASE)


@dataclass(frozen=True)
class Job:
    """One call of a role's production code (or a judge) on one item."""

    stage: str  # evaluator, interviewer, planner, or a judge stage.
    model: str  # The gateway entry that is called.
    key: str  # Unique within stage and model, such as "nn-01/r1".
    fingerprint: dict[str, Any]  # Everything that could change the result.
    effort: str | None
    work: Callable[[MeteredModel], dict] = field(compare=False)

    @property
    def path(self) -> Path:
        return RUNS / self.stage / self.model / f"{self.key}.json"

    @property
    def digest(self) -> str:
        text = json.dumps(self.fingerprint, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(text.encode()).hexdigest()


_LEDGER_LOCK = threading.Lock()


def spend_ledger() -> Path:
    """Every finished call's cost, one JSON line each, only ever added to.

    A saved result is replaced when its job runs again (a new prompt, say), so the saved
    results alone would forget what the old ones cost. This file doesn't.
    """
    return RUNS / "spend.jsonl"


def record_spend(record: dict) -> None:
    line = {k: record[k] for k in ("stage", "model", "key", "cost", "finished_at")}
    with _LEDGER_LOCK:
        spend_ledger().parent.mkdir(parents=True, exist_ok=True)
        with spend_ledger().open("a", encoding="utf-8") as ledger:
            ledger.write(json.dumps(line) + "\n")


def paid_spend_so_far(config: Config) -> float:
    """What all runs have cost on paid models, in US dollars: retries, reruns and replaced
    results included. A model that candidates.yaml no longer lists counts as paid.

    Read from the spend ledger. Without one (results from before it existed), the saved
    results are summed instead, which misses any result a rerun replaced.
    """
    if spend_ledger().exists():
        lines = spend_ledger().read_text(encoding="utf-8").splitlines()
        records = [json.loads(line) for line in lines if line.strip()]
    else:
        records = [json.loads(p.read_text(encoding="utf-8")) for p in RUNS.rglob("*.json")]
    total = 0.0
    for record in records:
        info = config.models.get(record["model"])
        if info is None or not info.free:
            total += record["cost"]
    return total


def cached(job: Job) -> dict | None:
    """The saved result for this job, if one exists for exactly these inputs."""
    if not job.path.exists():
        return None
    record = json.loads(job.path.read_text(encoding="utf-8"))
    return record if record.get("digest") == job.digest else None


def infrastructure_problem(error: BaseException) -> str | None:
    """Name the infrastructure problem behind an error, or None if the model is at fault.

    Looks through the whole chain of causes, because the app's agents wrap the last error
    (for example EvaluatorFailed from a 429).
    """
    for current in _causes(error):
        # First, because the gateway sends a spent budget as a 500 (see BUDGET_SPENT).
        if BUDGET_SPENT.search(str(current)):
            return "budget"
        if isinstance(current, APIConnectionError):  # Includes timeouts.
            return "connection"
        if isinstance(current, APIStatusError):
            if current.status_code == 429:
                return "rate_limited"
            # A timeout (408) is a passing problem, like a server error: the gateway sends one
            # when the provider is slow to answer. 400 is left out: it is a reply the model got
            # wrong (worth_another_try), and the app's tries already turned it into a model
            # failure. Any other 4xx (a bad or expired key, an unknown model, a request the
            # provider refuses) fails every call the same way.
            if current.status_code == 408 or current.status_code >= 500:
                return "server"
            if 400 < current.status_code < 500:
                return "setup"
    return None


def _causes(error: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


@dataclass
class RunSummary:
    done: int = 0
    reused: int = 0
    model_failures: int = 0
    skipped: dict[str, str] = field(default_factory=dict)  # model -> why it was stopped
    infrastructure_errors: list[str] = field(default_factory=list)
    cost: float = 0.0
    aborted: str | None = None


class Runner:
    def __init__(
        self,
        settings: Settings,
        config: Config,
        echo: Callable[[str], None] = print,
        spent: float = 0.0,
    ):
        """`spent` is what paid models have already cost (paid_spend_so_far). Once it reaches
        config.spend_limit, paid models get no more calls; free ones carry on."""
        self.settings = settings
        self.config = config
        self.echo = echo
        self.spent = spent
        self._lock = threading.Lock()

    def run(self, jobs: list[Job]) -> RunSummary:
        """Run every job that has no saved result. Models run side by side, each with its
        own number of workers (candidates.yaml), so a slow model doesn't hold up the rest.
        """
        summary = RunSummary()
        todo: dict[str, list[Job]] = {}
        for job in jobs:
            if cached(job):
                summary.reused += 1
            else:
                todo.setdefault(job.model, []).append(job)
        if not todo:
            return summary
        abort = threading.Event()
        with ThreadPoolExecutor(max_workers=len(todo)) as pool:
            futures = [
                pool.submit(self._run_model, model, model_jobs, summary, abort)
                for model, model_jobs in todo.items()
            ]
        for future in futures:
            future.result()  # Re-raise anything that went wrong outside a job.
        return summary

    def _run_model(self, model: str, jobs: list[Job], summary: RunSummary, abort) -> None:
        stop = threading.Event()
        server_errors = [0]
        paid = not self.config.models[model].free

        def one(job: Job) -> None:
            if stop.is_set() or abort.is_set():
                return
            if paid:
                with self._lock:
                    if self.spent >= self.config.spend_limit:
                        summary.skipped[model] = (
                            f"the spend limit is reached: ${self.spent:.2f} of "
                            f"${self.config.spend_limit:.2f} (spend_limit in candidates.yaml)"
                        )
                        stop.set()
                        return
            record, problem = self._run_job(job)
            for _ in range(RATE_LIMIT_RETRIES):
                if problem != "rate_limited" or stop.is_set() or abort.is_set():
                    break
                self.echo(f"  {job.stage:<20} {model:<28} {job.key:<22} rate limited, waiting")
                time.sleep(RATE_LIMIT_WAIT_SECONDS)
                record, problem = self._run_job(job)
            with self._lock:
                if paid:  # Counted even when the job failed: its tokens were still paid for.
                    self.spent += record["cost"]
                if problem is None:
                    summary.done += 1
                    summary.cost += record["cost"]
                    summary.model_failures += record["status"] == "model_failure"
                    self.echo(_line(job, record))
                    return
                summary.infrastructure_errors.append(f"{model} {job.key}: {problem}")
                self.echo(f"  {job.stage:<20} {model:<28} {job.key:<22} {problem}")
                if problem == "connection":
                    summary.aborted = f"can't reach the gateway ({record['error']})"
                    abort.set()
                elif problem == "bug":
                    summary.aborted = f"an error in the eval code: {record['error']}"
                    abort.set()
                elif problem == "server":
                    server_errors[0] += 1
                    if server_errors[0] >= SERVER_ERRORS_BEFORE_STOP:
                        summary.skipped[model] = f"{server_errors[0]} server errors"
                        stop.set()
                else:  # rate_limited, budget, setup: the next call would fail the same way.
                    summary.skipped[model] = f"{problem}: {record['error'][:200]}"
                    stop.set()

        with ThreadPoolExecutor(max_workers=self.config.models[model].workers) as pool:
            list(pool.map(one, jobs))

    def _run_job(self, job: Job) -> tuple[dict, str | None]:
        params = {"reasoning_effort": job.effort} if job.effort else {}
        metered = gateway_model(self.settings, job.model, params, MeteredModel)
        started = time.perf_counter()
        output, status, error, problem = None, "ok", None, None
        try:
            output = job.work(metered)
        except Exception as caught:  # Sorted: the infrastructure's fault, the model's, or ours.
            error = f"{type(caught).__name__}: {caught}"
            problem = infrastructure_problem(caught)
            if problem is None and not isinstance(caught, MODEL_FAILURES):
                problem = "bug"
                error += "\n" + "".join(traceback.format_exception(caught))[-3000:]
            status = "model_failure"
        record = {
            "stage": job.stage,
            "model": job.model,
            "key": job.key,
            "digest": job.digest,
            "status": status,
            "output": output,
            "error": error,
            "calls": metered.calls,
            "input_tokens": metered.input_tokens,
            "output_tokens": metered.output_tokens,
            "cost": self.config.cost(job.model, metered.input_tokens, metered.output_tokens),
            "seconds": round(time.perf_counter() - started, 3),
            "effort": job.effort,
            "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        record_spend(record)  # Even if not saved: a failed call can still have been charged.
        if problem is None:  # Infrastructure failures aren't saved, so they are tried again.
            job.path.parent.mkdir(parents=True, exist_ok=True)
            job.path.write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")
        return record, problem


def _line(job: Job, record: dict) -> str:
    status = "ok" if record["status"] == "ok" else "FAILED"
    return (
        f"  {job.stage:<20} {job.model:<28} {job.key:<22} {status:<6} "
        f"{record['seconds']:>6.1f} s  ${record['cost']:.4f}"
    )
