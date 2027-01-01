"""What the profiler reads out of a résumé or a job description.

A profile, not the text: the planner gets the projects and skills it needs, in a fixed
shape, and nothing else of the file. There is deliberately no field for contact details
or an address, so none can be stored even if the text still had them.
"""

from typing import Literal

from pydantic import BaseModel, Field


class Project(BaseModel):
    name: str = Field(description="The project's name as written, or a short label for it.")
    what: str = Field(description="What it is or does, in one sentence.")
    tech: list[str] = Field(default_factory=list, description="Tools, languages, services used.")
    role: str = Field(default="", description="What the candidate did in it, as the résumé says.")
    decisions: list[str] = Field(
        default_factory=list,
        description="Design choices the résumé states, such as 'moved jobs to a queue'.",
    )
    numbers: list[str] = Field(
        default_factory=list,
        description="Results with figures, copied as written, such as 'cut p95 latency 40%'.",
    )


class ResumeProfile(BaseModel):
    headline: str = Field(description="The kind of engineer, such as 'Backend engineer'. No name.")
    years_experience: float | None = Field(
        default=None, description="Total years of work, if the dates show it; else null."
    )
    skills: list[str] = Field(default_factory=list, description="Skills and tools listed.")
    roles: list[str] = Field(
        default_factory=list,
        description="Each job as 'title, organisation, years', most recent first.",
    )
    projects: list[Project] = Field(
        default_factory=list, max_length=10, description="Projects, most significant first."
    )


class JobProfile(BaseModel):
    title: str = Field(description="The role's title, such as 'Senior Data Engineer'.")
    level: Literal["junior", "mid", "senior"] | None = Field(
        default=None, description="The level the job asks for, if it says; else null."
    )
    required_skills: list[str] = Field(default_factory=list, description="Must-have skills.")
    nice_to_have: list[str] = Field(default_factory=list, description="Optional skills.")
    responsibilities: list[str] = Field(
        default_factory=list, description="What the person will do, one short line each."
    )
