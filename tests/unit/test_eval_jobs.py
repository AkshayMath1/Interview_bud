"""The job fingerprints: what makes a saved result stale, and what must not."""

import os
import subprocess
import sys
from pathlib import Path

from evals import jobs, tasks
from evals.config import load_config
from evals.datasets import answers, planner_topics, situations

ROOT = Path(__file__).resolve().parents[2]
MODEL = "eval-groq-gpt-oss-120b"


def digest(role: str, item) -> str:
    [job] = jobs.generation_jobs(load_config(), role, [MODEL], [item], repeats=1)
    return job.digest


def test_fixing_a_label_does_not_make_a_job_run_again():
    item = answers()[0]
    relabelled = item.model_copy(update={"why": "changed", "reviewed": not item.reviewed})
    assert digest("evaluator", item) == digest("evaluator", relabelled)


def test_the_fingerprint_holds_the_messages_the_app_builds():
    answer, situation, topic = answers()[0], situations()[0], planner_topics()[0]
    [evaluator] = jobs.generation_jobs(load_config(), "evaluator", [MODEL], [answer], 1)
    [interviewer] = jobs.generation_jobs(load_config(), "interviewer", [MODEL], [situation], 1)
    [planner] = jobs.generation_jobs(load_config(), "planner", [MODEL], [topic], 1)
    assert answer.answer in evaluator.fingerprint["seen"]["request"]
    assert interviewer.fingerprint["seen"]["message"] == tasks.build_scene(situation).message
    assert topic.topic in planner.fingerprint["seen"]["request"]


def test_changing_a_message_builder_makes_the_job_run_again(monkeypatch):
    item = situations()[0]
    before = digest("interviewer", item)
    monkeypatch.setattr(tasks, "director_message", lambda said, note, hidden: "changed")
    assert digest("interviewer", item) != before


def test_fingerprints_are_the_same_in_every_process():
    """A digest that changed between runs would make every job run, and be paid for, again."""
    script = """
from evals import jobs
from evals.config import load_config

config = load_config()
for role in ("evaluator", "interviewer", "planner"):
    items = jobs.role_items(role, "all", "full")
    for job in jobs.generation_jobs(config, role, ["eval-groq-gpt-oss-120b"], items, 1):
        print(job.digest)
"""
    runs = [
        subprocess.run(  # noqa: S603 - runs this test's own script.
            [sys.executable, "-c", script],
            cwd=ROOT,
            env=os.environ | {"PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for seed in ("1", "2")
    ]
    assert runs[0] == runs[1]
    assert runs[0].strip()
