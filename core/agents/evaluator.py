"""The evaluator: checks every answer against the marking scheme. The candidate never sees it.

It starts fresh for each answer, with no memory of earlier ones, so one answer can't bias
the next verdict. It has no tools, so an injected instruction has nothing to call.
"""

from dataclasses import dataclass

from strands import Agent
from strands.models import Model

from core.agents import data_block, load_prompt, models_to_try, unwrap, worth_another_try
from core.schemas import DeeperQuestion, MainQuestion, TurnVerdict

PROMPT_VERSION = "evaluator_v2"


class EvaluatorFailed(Exception):
    """The evaluator gave no usable verdict, after every try."""


@dataclass(frozen=True)
class AnswerToCheck:
    question: MainQuestion | DeeperQuestion
    covered_before: list[int]
    last_question: str
    answer: str


def evaluation_request(item: AnswerToCheck) -> str:
    points = "\n".join(
        f"{number}. {point.text}" for number, point in enumerate(item.question.key_points, 1)
    )
    before = ", ".join(map(str, item.covered_before)) or "none"
    return (
        f"Question: {item.question.question}\n\n"
        f"Key points:\n{points}\n\n"
        f"Already covered earlier: {before}\n\n"
        f"The interviewer's last question: {item.last_question}\n\n"
        f"{data_block('candidate_answer', item.answer)}"
    )


def evaluate_answer(model: Model, item: AnswerToCheck, backup: Model | None = None) -> TurnVerdict:
    """Judge one answer: two tries on the role's model, then two on the backup if given.

    Raises EvaluatorFailed if no try gives a verdict.
    """
    models = models_to_try(model, backup)
    for attempt, current in enumerate(models, 1):
        agent = Agent(  # A fresh agent, so a failed try leaves nothing behind.
            name="evaluator",
            model=current,
            system_prompt=load_prompt(PROMPT_VERSION),
            callback_handler=None,
            trace_attributes={"prompt.version": PROMPT_VERSION, "attempt": attempt},
        )
        try:
            result = agent(evaluation_request(item), structured_output_model=TurnVerdict)
            return result.structured_output
        except Exception as caught:
            failure = unwrap(caught)
            if not worth_another_try(failure):
                raise failure from (caught if failure is not caught else None)
    raise EvaluatorFailed(f"no verdict after {len(models)} tries: {failure}") from failure
