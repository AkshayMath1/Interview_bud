"""What the planner returns: the main questions, each with its marking scheme."""

from typing import Any, Literal

from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema

Level = Literal["junior", "mid", "senior"]
# Step 6b: what a main question is built on. The planner is told how many of each to write
# (core/agents/planner.py, question_mix), and code checks it did.
Origin = Literal["topic", "resume", "job"]


class KeyPoint(BaseModel):
    """One fact that a full answer must contain."""

    text: str = Field(min_length=5, description="The fact, as one short sentence.")
    giveaways: list[str] = Field(
        min_length=1,
        max_length=5,
        description=(
            "One to five words or short phrases that would reveal this fact if the "
            "interviewer said them. None of them may appear in the question."
        ),
    )
    # Ids of what the planner was given (S1... trusted docs, step 6a; D1... the candidate's
    # documents, step 6b), not links or file names: a model copies a short id reliably, and
    # code maps it back.
    sources: list[str] = Field(
        default_factory=list,
        max_length=3,
        description=(
            "The ids of the given passages or document parts that state this fact, such as "
            "S2 or D3. Empty if none states it, or if none were given."
        ),
    )


class DeeperQuestion(BaseModel):
    """One harder follow-up, asked once the main question is fully answered."""

    question: str = Field(
        min_length=15,
        description=(
            "A harder follow-up on the same scenario: a failure case, a scale twist or a "
            "trade-off. One or two sentences, with one question mark."
        ),
    )
    key_points: list[KeyPoint] = Field(
        min_length=2,
        max_length=3,
        description="Two or three facts that a full answer to this follow-up contains.",
    )


class MainQuestion(BaseModel):
    # Step 6b. Defaults keep plans from before it (topic only) valid.
    origin: Origin = Field(
        default="topic",
        description=(
            "What the question is built on: topic (the chosen topic), resume (one of the "
            "candidate's projects) or job (a skill the job description asks for)."
        ),
    )
    based_on: str = Field(
        default="",
        description=(
            "For resume: the project's name. For job: the skill. For topic: the sub-topic."
        ),
    )
    question: str = Field(
        min_length=15, description="An open question, one or two sentences, with one question mark."
    )
    # Exactly three: with 3 to 5 allowed, the model always wrote 5, so the harder follow-up
    # (asked only once every point is covered) was out of reach within 3 follow-ups.
    key_points: list[KeyPoint] = Field(
        min_length=3,
        max_length=3,
        description="The three must-have facts that a full answer contains.",
    )
    deeper: DeeperQuestion = Field(
        description="The harder follow-up, with its own key points, for a candidate who knows this."
    )
    # Filled by code after planning, never by the model (hidden from the shape it is shown):
    # each cited id with the text it stood for, so the saved question shows its sources
    # even after the file they came from is deleted.
    references: SkipJsonSchema[dict[str, dict[str, Any]]] = Field(default_factory=dict)


class InterviewPlan(BaseModel):
    """The questions for one interview. A coding task joins them in step 10."""

    questions: list[MainQuestion] = Field(
        min_length=4, max_length=5, description="Five main questions, from basic to harder."
    )
