"""What the evaluator returns for one answer. The candidate never sees it."""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

AnswerType = Literal["full", "partial", "vague", "misconception", "stuck"]


class CoveredPoint(BaseModel):
    point: int = Field(ge=1, description="The number of the key point, as listed.")
    quote: str = Field(
        min_length=3, description="The exact words from the answer that show this point."
    )


# Field order matters: the model writes the evidence (quotes, misconception) before the
# label, so the label is based on what it just found rather than on a first impression.
class TurnVerdict(BaseModel):
    covered: list[CoveredPoint] = Field(
        default_factory=list,
        description="Key points this answer states, each with a quote. Empty if none.",
    )
    misconception: str | None = Field(
        default=None, description="A wrong belief the answer states, in one sentence. Else null."
    )
    best_missing_point: int | None = Field(
        default=None, ge=1, description="The most important key point still missing. Else null."
    )
    answer_type: AnswerType = Field(
        description=(
            "misconception: makes a false claim. stuck: says they don't know. full: every key "
            "point is now covered. partial: at least one true, specific claim. vague: none."
        )
    )
    confidence: float = Field(ge=0, le=1, description="How sure you are of this verdict, 0 to 1.")

    # gpt-oss on Groq writes "covered": null when nothing is covered. Rejecting that cost a
    # retry, a whole extra model call, on every such answer. Null means "none", so accept it.
    @field_validator("covered", mode="before")
    @classmethod
    def null_means_none_covered(cls, value):
        return [] if value is None else value

    # Seen on 2026-12-24: gpt-oss wrote the word "None" instead of null, and it was saved as a
    # real misconception for the judge to read. Words that only mean "no misconception" count
    # as none.
    @field_validator("misconception", mode="before")
    @classmethod
    def no_misconception_words_mean_none(cls, value):
        if isinstance(value, str) and value.strip().strip(".").lower() in NO_MISCONCEPTION:
            return None
        return value


NO_MISCONCEPTION = {"", "none", "null", "n/a", "no misconception"}
