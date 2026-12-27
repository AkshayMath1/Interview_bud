"""What the planner returns: the main questions, each with its marking scheme."""

from typing import Literal

from pydantic import BaseModel, Field

Level = Literal["junior", "mid", "senior"]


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
    # Step 6a. Ids of the passages the planner was given (S1, S2...), not links: a model
    # copies a short id reliably, and code maps it to the passage's link.
    sources: list[str] = Field(
        default_factory=list,
        max_length=3,
        description=(
            "The ids of the reference passages that state this fact, such as S2. Empty if "
            "no passage states it, or if no passages were given."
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


class InterviewPlan(BaseModel):
    """The questions for one interview. A coding task joins them in step 10."""

    questions: list[MainQuestion] = Field(
        min_length=4, max_length=5, description="Five main questions, from basic to harder."
    )
