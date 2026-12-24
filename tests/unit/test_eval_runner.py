"""The runner saves results, reuses them, and keeps infrastructure failures apart."""

import json

import httpx
import pytest
from openai import APIConnectionError, APIStatusError

from core.agents.evaluator import EvaluatorFailed
from evals import runner as runner_module
from evals.config import load_config
from evals.datasets import answers
from evals.jobs import item_key
from evals.report import build_report, evaluator_scores, render, spend, verdict
from evals.runner import Job, Runner, cached, infrastructure_problem, paid_spend_so_far
from tests.fakes import make_settings

MODEL = "eval-openai-gpt-6-luna"


def status_error(code: int, message: str = "error") -> APIStatusError:
    request = httpx.Request("POST", "http://gateway/v1/chat/completions")
    return APIStatusError(message, response=httpx.Response(code, request=request), body=None)


@pytest.fixture(autouse=True)
def runs_in_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(runner_module, "RUNS", tmp_path)
    monkeypatch.setattr(runner_module, "RATE_LIMIT_WAIT_SECONDS", 0)


def job(key: str, work, fingerprint=None) -> Job:
    return Job("evaluator", MODEL, key, fingerprint or {"key": key}, effort=None, work=work)


def run(*jobs: Job):
    lines: list[str] = []
    summary = Runner(make_settings(), load_config(), echo=lines.append).run(list(jobs))
    return summary, lines


def test_a_result_is_saved_and_then_reused():
    calls = []
    first = job("a/r1", lambda model: calls.append(1) or {"answer": 42})
    summary, _ = run(first)
    assert summary.done == 1 and cached(first)["output"] == {"answer": 42}
    summary, _ = run(first)
    assert summary.reused == 1 and len(calls) == 1


def test_a_changed_input_runs_again():
    run(job("a/r1", lambda model: {"v": 1}, {"prompt": "v1"}))
    assert cached(job("a/r1", lambda model: {}, {"prompt": "v2"})) is None


def test_a_model_failure_is_saved_and_counted():
    def fails(model):
        raise EvaluatorFailed("no verdict after 2 tries")

    summary, _ = run(job("a/r1", fails))
    record = cached(job("a/r1", fails))
    assert summary.model_failures == 1
    assert record["status"] == "model_failure" and "no verdict" in record["error"]


def test_a_rate_limit_is_waited_out_when_it_clears():
    tries = []

    def limited_once(model):
        tries.append(1)
        if len(tries) == 1:
            raise EvaluatorFailed("no verdict") from status_error(429, "rate limited")
        return {"ok": True}

    summary, _ = run(job("a/r1", limited_once))
    assert len(tries) == 2 and summary.done == 1 and not summary.skipped


def test_a_bug_in_the_eval_is_not_blamed_on_the_model():
    def broken(model):
        return {}["missing"]

    summary, _ = run(job("a/r1", broken))
    assert cached(job("a/r1", broken)) is None
    assert summary.model_failures == 0
    assert "KeyError" in summary.aborted


def test_a_rate_limit_that_lasts_is_not_saved_and_stops_the_model():
    started = set()

    def limited(n):
        def work(model):
            started.add(n)
            raise EvaluatorFailed("no verdict") from status_error(429, "rate limited")

        return work

    jobs = [job(f"x{n}/r1", limited(n)) for n in range(6)]
    summary, _ = run(*jobs)
    assert cached(jobs[0]) is None
    assert MODEL in summary.skipped
    assert len(started) < 6  # The rest were skipped. Workers already busy may finish.


def test_after_a_spent_budget_the_next_run_does_only_what_is_pending():
    budget_error = status_error(500, "No deployments available - crossed budget: Exceeded budget")
    keys = [f"x{n}/r1" for n in range(6)]

    def first_try(n):
        def work(model):
            if n >= 3:
                raise EvaluatorFailed("no verdict") from budget_error
            return {"n": n}

        return work

    summary, _ = run(*[job(key, first_try(n)) for n, key in enumerate(keys)])
    assert summary.skipped[MODEL].startswith("budget")
    saved = {n for n, key in enumerate(keys) if cached(job(key, None)) is not None}
    assert saved <= {0, 1, 2}  # Jobs run 4 at a time, so the stop may come before one starts.

    ran_again = []

    def second_try(n):  # The budget was raised, or the gateway restarted.
        def work(model):
            ran_again.append(n)
            return {"n": n}

        return work

    summary, _ = run(*[job(key, second_try(n)) for n, key in enumerate(keys)])
    assert sorted(ran_again) == sorted(set(range(6)) - saved)
    assert MODEL not in summary.skipped
    assert all(cached(job(key, None)) is not None for key in keys)


def test_at_the_spend_limit_paid_models_stop_and_free_ones_carry_on():
    config = load_config()
    calls = []
    paid = job("p/r1", lambda model: calls.append("paid") or {})
    free = Job("evaluator", "eval-groq-gpt-oss-120b", "f/r1", {"key": "f"}, None,
               lambda model: calls.append("free") or {})  # fmt: skip
    summary = Runner(make_settings(), config, echo=lambda _: None, spent=config.spend_limit).run(
        [paid, free]
    )
    assert calls == ["free"]
    assert "spend limit" in summary.skipped[MODEL]
    assert cached(paid) is None  # Not run, so it runs once there is budget again.


def test_spend_so_far_counts_paid_models_only(tmp_path):
    def save(model: str, key: str, cost: float) -> None:
        path = tmp_path / "evaluator" / model / f"{key}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"model": model, "cost": cost}), encoding="utf-8")

    save(MODEL, "a", 0.25)
    save(MODEL, "b", 0.5)
    save("eval-groq-gpt-oss-120b", "c", 9.0)  # Free tier: charged nothing.
    save("eval-retired-model", "d", 0.125)  # No longer listed: counted, to be safe.
    assert paid_spend_so_far(load_config()) == 0.875


def test_a_rerun_that_replaces_a_result_still_counts_what_the_old_one_cost(monkeypatch):
    config = load_config()
    runner = Runner(make_settings(), config, echo=lambda _: None)
    monkeypatch.setattr(type(config), "cost", lambda self, *args: 0.25)
    runner.run([job("a", lambda model: {"verdict": 1}, {"prompt": "v1"})])
    runner.run([job("a", lambda model: {"verdict": 2}, {"prompt": "v2"})])  # Replaces it.
    assert paid_spend_so_far(config) == 0.5


@pytest.mark.parametrize(
    ("error", "problem"),
    [
        (status_error(500, "No deployments available - crossed budget: Exceeded"), "budget"),
        (status_error(429), "rate_limited"),
        (status_error(404), "setup"),
        (status_error(422), "setup"),
        (status_error(408, "litellm.Timeout: Read timed out"), "server"),
        (status_error(413), "setup"),
        (status_error(503), "server"),
        (status_error(400, "Exceeded budget for deployment model_name: eval-x"), "budget"),
        # A model's reply quoted in an error is the model's failure, whatever words it uses.
        (EvaluatorFailed("no verdict: the reply said 'keep within the latency budget'"), None),
        (APIConnectionError(request=httpx.Request("POST", "http://gateway")), "connection"),
        (status_error(400, "Failed to parse tool call arguments as JSON"), None),
        (ValueError("bad shape"), None),
    ],
)
def test_infrastructure_problems_are_told_apart_from_model_failures(error, problem):
    assert infrastructure_problem(error) == problem


def test_a_bad_reply_the_app_gave_up_on_is_the_models_failure():
    try:
        try:
            raise status_error(400, "tool_use_failed")
        except APIStatusError as inner:
            raise EvaluatorFailed("no verdict after 2 tries") from inner
    except EvaluatorFailed as outer:
        assert infrastructure_problem(outer) is None


def test_a_cause_deep_in_the_chain_is_found():
    try:
        try:
            raise status_error(429)
        except APIStatusError as inner:
            raise EvaluatorFailed("no verdict") from inner
    except EvaluatorFailed as outer:
        assert infrastructure_problem(outer) == "rate_limited"


# --- The report, from a made-up store ---


def perfect_store(model: str) -> dict:
    """A store in which the model gave every dev answer exactly its gold label."""
    store = {}
    for item in answers():
        if item.split != "dev":
            continue
        store[("evaluator", model, item_key(item.id, 1))] = {
            "key": item_key(item.id, 1),
            "status": "ok",
            "output": {
                "verdict": {"answer_type": item.gold.answer_type},
                "claimed": item.gold.covered,
                "accepted": item.gold.covered,
            },
            "calls": 1,
            "seconds": 2.0,
            "cost": 0.001,
        }
    return store


def test_a_perfect_evaluator_meets_every_target():
    scores = evaluator_scores(perfect_store(MODEL), MODEL, "dev", repeats=1)
    assert scores["results"] == scores["expected"] == 40
    assert scores["type_agreement"]["rate"] == 1.0 and scores["points_f1"] == 1.0
    assert all(scores["meets"].values())
    assert scores["disagreements"] == []


def test_a_missing_result_is_not_counted_as_right_or_wrong():
    store = perfect_store(MODEL)
    store.pop(next(iter(store)))
    scores = evaluator_scores(store, MODEL, "dev", repeats=1)
    assert scores["results"] == 39 and scores["type_agreement"]["rate"] == 1.0


def test_the_report_renders_with_no_results():
    report = build_report(
        {}, {"evaluator": [MODEL], "interviewer": [MODEL], "planner": [MODEL]},
        "eval-openai-gpt-6.1-terra", "dev", "core", 1, 1,
    )  # fmt: skip
    text = render(report)
    assert "## Summary" in text and "## Evaluator" in text and "## Planner" in text
    assert report["spend"] == {"paid": 0.0, "free_tier_at_paid_price": 0.0, "judging": 0.0}
    # With nothing scored, no target is called met or missed.
    assert text.count("| no results |") == 3  # one model per role
    assert "points correct – (not trusted)" in text
    assert "points F1 –" in text
    assert text.endswith("\n") and not text.endswith("\n\n")
    assert not any(line != line.rstrip() for line in text.splitlines())  # The hooks reject it.


def test_a_target_scored_by_an_untrusted_judge_is_unknown_not_missed():
    meets = {"reveals": False, "follows move": True, "failures": False}
    assert verdict(meets) == "no: reveals, failures"
    assert verdict(meets, {"reveals"}) == "no: failures; unknown (judge not trusted): reveals"
    assert verdict({"failures": True}, done=False) == "incomplete"
    assert verdict({"failures": True}) == "yes"
    assert verdict({"failures": False}, any_results=False) == "no results"


def test_spend_separates_paid_from_free_tier():
    store = perfect_store(MODEL)  # OpenAI: paid
    store[("judge-facts", "eval-openai-gpt-6.1-terra", "facts")] = {"cost": 0.5}
    store[("planner", "eval-gemini-4-hydrogen", "p-01/r1")] = {"cost": 0.25}
    money = spend(store)
    assert money["paid"] == pytest.approx(0.54)  # 40 answers at $0.001, and the judge
    assert money["free_tier_at_paid_price"] == 0.25 and money["judging"] == 0.5
