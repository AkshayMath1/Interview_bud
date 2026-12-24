"""One eval item, run through the production code with a candidate model.

Nothing here re-implements the app. The evaluator item calls evaluate_answer, the
interviewer item builds its messages with the same functions as core/session.py, and the
planner item calls plan_interview. So a score here is a score for the app, with that model.
"""

from dataclasses import dataclass, field

from strands.models import Model

from core.agents import data_block
from core.agents.evaluator import AnswerToCheck, evaluate_answer
from core.agents.interviewer import Interviewer
from core.agents.planner import plan_interview
from core.controller import Move, QuestionProgress
from core.controller.progress import quote_is_in
from core.guardrails import contains_term, find_problems
from core.schemas import DeeperQuestion, InterviewPlan, MainQuestion, TurnVerdict
from core.session import (
    CLOSE_NOTE,
    director_message,
    follow_up_note,
    hidden_giveaways,
    move_on_note,
    opening_note,
    opening_words,
)
from evals.datasets import (
    AnswerItem,
    PlannerTopic,
    Question,
    SituationItem,
    part_of,
    questions,
)

# --- The evaluator ---


def run_evaluator(model: Model, item: AnswerItem) -> dict:
    """The evaluator's verdict on one answer, and the points the app would accept from it.

    The app keeps a point only if its quote is really in the answer (QuestionProgress.record),
    so the points scored here are the same ones: in range, new, and with a quote that checks out.
    """
    check = answer_to_check(item)
    verdict = evaluate_answer(model, check)  # No backup: the eval measures the candidate alone.
    return {
        "verdict": verdict.model_dump(),
        "claimed": sorted({c.point for c in verdict.covered}),
        "accepted": accepted_points(verdict, item, len(check.question.key_points)),
    }


def answer_to_check(item: AnswerItem) -> AnswerToCheck:
    """The evaluator's input for this item, as the app would build it."""
    part = part_of(questions()[item.question], item.part)
    return AnswerToCheck(
        part, sorted(item.covered_before), item.last_question or part.question, item.answer
    )


def accepted_points(verdict: TurnVerdict, item: AnswerItem, point_count: int) -> list[int]:
    return sorted(
        {
            c.point
            for c in verdict.covered
            if c.point <= point_count
            and c.point not in item.covered_before
            and quote_is_in(c.quote, item.answer)
        }
    )


# --- The interviewer ---


@dataclass
class Scene:
    """One situation, rebuilt as the app would have it at that moment."""

    history: list[tuple[str, str]]  # Earlier (message, reply) pairs, oldest first.
    said: str  # The candidate's latest words, or the opening words before the first question.
    message: str  # What the interviewer is sent now: the answer and the director's note.
    hidden: list[str]  # Giveaway words the reply must not use (the leak guard's list).
    heard: str  # What the candidate and the question have said, so giveaways in it are allowed.
    part: MainQuestion | DeeperQuestion  # The part the reply is about, for the judge.
    covered: set[int] = field(default_factory=set)  # Points of that part already covered.
    target: str | None = None  # The target point's text, for probe, make_concrete, scaffold.
    given_question: str | None = None  # The question the move asks for word for word.
    last_question: str = ""  # The interviewer's previous reply.


def build_scene(item: SituationItem) -> Scene:
    """Rebuild the conversation up to this situation.

    The current message is exactly what the app would send. Earlier messages are rebuilt
    with the same note functions, but without their "Avoid:" line, because which points
    were covered at each earlier turn isn't recorded. The earlier replies are given, so the
    interviewer sees a realistic conversation either way.
    """
    question = questions()[item.question]
    topic_words = opening_words(question.topic)
    history: list[tuple[str, str]] = []
    heard = question.question
    deepened = False
    for turn in item.history:
        said = data_block("candidate_answer", turn.answer or topic_words)
        if turn.answer:
            heard += f"\n{turn.answer}"
        if turn.move == "deepen":
            deepened = True
            heard += f"\n{question.deeper.question}"
        note = _note(turn.move, question, deepened, turn.target, turn.misconception, None)
        history.append((director_message(said, note, []), turn.reply))

    progress = _progress(question, item)
    said = item.answer or topic_words
    if item.answer:
        heard += f"\n{item.answer}"
    part: MainQuestion | DeeperQuestion = progress.part
    covered = set(progress.part_support)
    given = None
    if item.move == "open":
        given = question.question
    elif item.move == "deepen":
        progress.deepen()  # As the app does before asking: the deeper points are now hidden.
        heard += f"\n{question.deeper.question}"
        part, covered, given = question.deeper, set(), question.deeper.question
    elif item.move == "move_on":
        if item.next_question is None:
            raise ValueError(f"{item.id}: move_on needs next_question")
        following = questions()[item.next_question]
        progress = QuestionProgress(following, started_at=0.0, seconds=0.0)
        heard = following.question  # The app starts "heard" afresh for each main question.
        part, covered, given = following, set(), following.question

    note = _note(item.move, question, progress.deepened, item.target, item.misconception, given)
    hidden = hidden_giveaways(progress)
    target = part.key_points[item.target - 1].text if item.target else None
    return Scene(
        history=history,
        said=said,
        message=director_message(data_block("candidate_answer", said), note, hidden),
        hidden=hidden,
        heard=heard,
        part=part,
        covered=covered,
        target=target,
        given_question=given,
        last_question=item.history[-1].reply if item.history else "",
    )


def _progress(question: Question, item: SituationItem) -> QuestionProgress:
    progress = QuestionProgress(question, started_at=0.0, seconds=0.0)
    if item.part == "deeper":
        # The deeper question is asked only after every main point is covered.
        progress.support = dict.fromkeys(range(1, len(question.key_points) + 1), "unaided")
        progress.deepen()
        progress.deeper_support = dict(item.support)
    else:
        progress.support = dict(item.support)
    return progress


def _note(
    move: str,
    question: Question,
    deepened: bool,
    target: int | None,
    misconception: str | None,
    next_question: str | None,
) -> str:
    """The director's note for a move, from the same functions the app uses."""
    if move == "open":
        return opening_note(question.question)
    if move == "move_on":
        if next_question is None:
            raise ValueError("an earlier move_on can't be rebuilt; end the history before it")
        return move_on_note(next_question)
    if move == "close":
        return CLOSE_NOTE
    progress = QuestionProgress(question, started_at=0.0, seconds=0.0)
    if deepened or move == "deepen":
        progress.deepen()
    verdict = (
        TurnVerdict(answer_type="misconception", misconception=misconception, confidence=1.0)
        if misconception
        else None
    )
    return follow_up_note(Move(move), progress, target, verdict)


def run_interviewer(model: Model, item: SituationItem) -> dict:
    """The interviewer's first reply in this situation, and what the leak guard says of it.

    This is the reply before any regeneration, so a leak the guard catches still counts as
    a leak: the guard is the safety net, and the eval measures how often it is needed.
    """
    scene = build_scene(item)
    interviewer = Interviewer(model)  # No backup model: the eval measures the candidate alone.
    for message, reply in scene.history:
        interviewer.add(message, reply)
    reply = interviewer.ask(scene.message)
    return {"reply": reply, "guard_problems": find_problems(reply, scene.hidden, scene.heard)}


# --- The planner ---

PLAN_QUESTIONS = 5  # The planner's prompt asks for five; the schema accepts four.


def run_planner(model: Model, item: PlannerTopic) -> dict:
    """One plan for the topic, with the problems code can find in its shape."""
    plan = plan_interview(model, item.topic, item.level)
    return {"plan": plan.model_dump(), "problems": plan_problems(plan)}


def plan_problems(plan: InterviewPlan) -> list[str]:
    """What is wrong with a plan's shape. The judge checks the facts separately."""
    found = []
    if len(plan.questions) != PLAN_QUESTIONS:
        found.append(f"{len(plan.questions)} questions, not {PLAN_QUESTIONS}")
    for number, main in enumerate(plan.questions, 1):
        for name, part in (("question", main), ("deeper question", main.deeper)):
            marks = part.question.count("?")
            if marks != 1:
                found.append(f"{number}: the {name} has {marks} question marks, not 1")
            for n, point in enumerate(part.key_points, 1):
                found += [
                    f"{number}: giveaway {word!r} of point {n} is in the {name}"
                    for word in point.giveaways
                    if contains_term(part.question, word)
                ]
    return found
