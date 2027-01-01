"""The shapes that agents must return. Strands checks every reply against them."""

from core.schemas.interview_plan import (
    DeeperQuestion,
    InterviewPlan,
    KeyPoint,
    Level,
    MainQuestion,
    Origin,
)
from core.schemas.profiles import JobProfile, Project, ResumeProfile
from core.schemas.turn_verdict import AnswerType, CoveredPoint, TurnVerdict

__all__ = [
    "AnswerType",
    "CoveredPoint",
    "DeeperQuestion",
    "InterviewPlan",
    "JobProfile",
    "KeyPoint",
    "Level",
    "MainQuestion",
    "Origin",
    "Project",
    "ResumeProfile",
    "TurnVerdict",
]
