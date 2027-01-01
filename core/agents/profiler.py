"""The profiler: reads a résumé or a job description once, when the file is new, and
returns its profile. The planner then gets the profile, never the file.

The text it reads has had contact details and the candidate's name removed already
(core/privacy.py). It has no tools.
"""

from typing import TypeVar

from pydantic import BaseModel
from strands import Agent
from strands.models import Model

from core.agents import TRIES, data_block, load_prompt, unwrap, worth_another_try
from core.schemas.profiles import JobProfile, ResumeProfile

PROMPT_VERSIONS = {"resume": "profiler_resume_v1", "jd": "profiler_job_v1"}
SHAPES: dict[str, type[BaseModel]] = {"resume": ResumeProfile, "jd": JobProfile}
P = TypeVar("P", bound=BaseModel)


class ProfilerFailed(Exception):
    """No profile, after every try."""


def profile_request(kind: str, text: str) -> str:
    tag = "resume" if kind == "resume" else "job_description"
    return f"{data_block(tag, text)}\nRead it into the profile."


def read_profile(model: Model, kind: str, text: str) -> BaseModel:
    """The profile of one résumé (kind "resume") or job description ("jd")."""
    version = PROMPT_VERSIONS[kind]
    for attempt in range(1, TRIES + 1):
        agent = Agent(  # A fresh agent, so a failed try leaves nothing behind.
            name="profiler",
            model=model,
            system_prompt=load_prompt(version),
            callback_handler=None,
            trace_attributes={"prompt.version": version, "attempt": attempt},
        )
        try:
            result = agent(profile_request(kind, text), structured_output_model=SHAPES[kind])
            return result.structured_output
        except Exception as caught:
            failure = unwrap(caught)
            if not worth_another_try(failure):
                raise failure from (caught if failure is not caught else None)
    raise ProfilerFailed(f"no profile after {TRIES} tries: {failure}") from failure
