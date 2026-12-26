"""One interview, turn by turn: evaluate the answer, choose the move, have it asked, check it.

Models do the language (judging an answer, phrasing a question). Code decides everything
else: the clock, the question list and the next move. The candidate sees only the
interviewer's checked reply.
"""

import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from opentelemetry import trace

from core.agents import data_block
from core.agents.evaluator import AnswerToCheck, EvaluatorFailed
from core.agents.interviewer import Interviewer, InterviewerFailed
from core.controller import Clock, Move, QuestionProgress, Situation, decide
from core.controller.moves import MIN_SPEECH_CONFIDENCE
from core.controller.saving import InterviewStore, NoStore
from core.guardrails import find_problems
from core.schemas import InterviewPlan, TurnVerdict
from core.tracing import session_baggage

Evaluate = Callable[[AnswerToCheck], TurnVerdict]

OPEN, CLOSE = "open", "close"  # Not moves inside a question, but the interviewer makes them too.

# Fixed words, used without a model: asking to repeat, and the close if its reply fails
# the leak guard twice.
SAFE_REPLIES = {
    Move.CLARIFY: "I didn't catch all of that. Could you say it once more?",
    CLOSE: "That's all my questions. Thank you for your time today.",
}


@dataclass
class Turn:
    """One step of the interview, as recorded. Only `reply` is shown to the candidate."""

    number: int
    move: str
    rule: str
    reply: str
    guard: str  # pass, regenerated or fallback
    answer: str | None = None
    speech_confidence: float | None = None
    verdict: TurnVerdict | None = None
    accepted_points: list[int] = field(default_factory=list)
    accepted_support: dict[int, str] = field(default_factory=dict)  # Point → unaided or prompted.
    verdict_ms: int | None = None  # How long the evaluator took.
    judged_part: str | None = None  # main or deeper: which part's key points the verdict used.
    target_point: int | None = None
    answer_for: int | None = None  # The main question the answer was for. None on the opening.
    question_number: int = 1  # The main question the reply is about.
    finished: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["verdict"] = self.verdict.model_dump() if self.verdict else None
        return data


class InterviewSession:
    def __init__(
        self,
        plan: InterviewPlan,
        interviewer: Interviewer,
        evaluate: Evaluate,
        session_id: str,
        clock: Clock | None = None,
        tracer: trace.Tracer | None = None,
        store: InterviewStore | None = None,
    ) -> None:
        self.plan = plan
        self.interviewer = interviewer
        self.evaluate = evaluate
        self.session_id = session_id
        self.clock = clock or Clock()
        self.tracer = tracer or trace.get_tracer("interview-bud")
        self.store = store or NoStore()  # Told about each question and turn as it happens.
        self.questions: list[QuestionProgress] = []
        self.turns: list[Turn] = []
        self.heard = ""  # The main question and the answers to it, so far.
        # An answer the evaluator failed on, and the follow-ups asked before it. It is
        # judged again with the next answer, so its points still count, and fairly.
        self.unjudged, self.unjudged_follow_ups = "", 0
        self.last_question = ""
        self.finished = False

    @property
    def current(self) -> QuestionProgress:
        return self.questions[-1]

    def start(self, topic: str) -> Turn:
        """Greet the candidate and ask the first main question."""
        with session_baggage(self.session_id), self.tracer.start_as_current_span("opening"):
            question = self._begin_next_question()
            said = data_block("candidate_answer", opening_words(topic))
            reply, guard = self._speak(
                said, opening_note(question), fallback=f"Let's begin. {question}"
            )
            return self._record(Turn(0, OPEN, "start", reply, guard))

    def answer(self, text: str, speech_confidence: float | None = None) -> Turn:
        """Take one answer and return the interviewer's next words."""
        if self.finished:
            raise RuntimeError("The interview has finished.")
        number = len(self.turns)
        with (
            session_baggage(self.session_id),
            self.tracer.start_as_current_span(f"turn {number}") as span,
        ):
            progress = self.current
            answer_for = len(self.questions)
            judged_part = "deeper" if progress.deepened else "main"
            heard_clearly = speech_confidence is None or speech_confidence >= MIN_SPEECH_CONFIDENCE
            verdict, accepted, support, verdict_ms = None, [], {}, None
            if heard_clearly:  # A transcript that can't be trusted is never judged.
                self.heard += f"\n{text}"
                to_judge = f"{self.unjudged}\n{text}".strip()
                try:
                    asked_at = time.perf_counter()
                    verdict = self.evaluate(
                        AnswerToCheck(  # The part being asked: main or deeper question.
                            progress.part,
                            sorted(progress.part_support),
                            self.last_question,
                            to_judge,
                        )
                    )
                    verdict_ms = round((time.perf_counter() - asked_at) * 1000)
                    accepted = progress.record(
                        verdict, text, self.unjudged, self.unjudged_follow_ups
                    )
                    support = {point: progress.part_support[point] for point in accepted}
                    self.unjudged = ""
                except EvaluatorFailed as error:
                    # Keep the interview going without a verdict; the trace shows why.
                    if not self.unjudged:
                        self.unjudged_follow_ups = progress.follow_ups
                    self.unjudged = to_judge
                    span.set_attribute("evaluator.error", str(error))

            rule = self._choose(progress, verdict, speech_confidence)
            turn = Turn(
                number,
                rule.move,
                rule.name,
                reply="",
                guard="",
                answer=text,
                speech_confidence=speech_confidence,
                verdict=verdict,
                accepted_points=accepted,
                accepted_support=support,
                verdict_ms=verdict_ms,
                judged_part=judged_part if verdict else None,
                answer_for=answer_for,
                question_number=answer_for,
            )
            said = data_block("candidate_answer", text)
            if rule.move is Move.MOVE_ON:
                self._move_on(turn, said, session_over=rule.name == "session time is up")
            else:
                self._follow_up(turn, said, progress, verdict)
            span.set_attributes({"move": turn.move, "rule": turn.rule, "guard": turn.guard})
            return self._record(turn)

    def record(self) -> dict[str, Any]:
        """Everything that happened, for the transcript file."""
        return {
            "session_id": self.session_id,
            "plan": self.plan.model_dump(),
            "questions": [
                {
                    "question": progress.question.question,
                    "support": progress.support,
                    "missed": missed(progress.support, progress.question.key_points),
                    "deeper_asked": progress.deepened,
                    "deeper_support": progress.deeper_support,
                    "misconceptions": progress.misconceptions,
                    "follow_ups": progress.follow_ups,
                }
                for progress in self.questions
            ],
            "turns": [turn.to_dict() for turn in self.turns],
        }

    # --- Steps of a turn ---

    def _choose(self, progress: QuestionProgress, verdict: TurnVerdict | None, confidence):
        situation = Situation(
            session_seconds_left=self.clock.seconds_left(),
            question_seconds_left=progress.seconds - (self.clock.now() - progress.started_at),
            follow_ups_used=progress.follow_ups,
            deepened=progress.deepened,
            speech_confidence=confidence,
            answer_type=verdict.answer_type if verdict else None,
            all_points_covered=progress.all_covered,
        )
        with self.tracer.start_as_current_span("policy.next_move") as span:
            rule = decide(situation)
            span.set_attributes(
                {
                    "rule": rule.name,
                    "move": rule.move.value,
                    "answer_type": situation.answer_type or "not evaluated",
                    "all_points_covered": situation.all_points_covered,
                    "follow_ups_used": situation.follow_ups_used,
                    "question_seconds_left": round(situation.question_seconds_left),
                    "session_seconds_left": round(situation.session_seconds_left),
                }
            )
        return rule

    def _follow_up(self, turn: Turn, said: str, progress: QuestionProgress, verdict) -> None:
        move = Move(turn.move)
        if move is Move.CLARIFY:  # Fixed words, no model call. Doesn't use up a follow-up.
            turn.reply, turn.guard = SAFE_REPLIES[move], "pass"
            self.interviewer.add(said, turn.reply)
            return
        progress.follow_ups += 1
        if move is Move.DEEPEN:
            # From now on, answers are judged against the deeper question's own key points.
            progress.deepen()
            self.heard += f"\n{progress.part.question}"
        target = progress.target(verdict.best_missing_point if verdict else None)
        turn.target_point = (
            target if move in (Move.PROBE, Move.MAKE_CONCRETE, Move.SCAFFOLD) else None
        )
        note = follow_up_note(move, progress, turn.target_point, verdict)
        # If both tries leak, ask the planner's own words for this part: always on topic, and
        # the planner kept its giveaways out of them.
        question = progress.part.question
        fallback = (
            question if move is Move.DEEPEN else f"Let's come back to the question. {question}"
        )
        turn.reply, turn.guard = self._speak(said, note, fallback=fallback)

    def _move_on(self, turn: Turn, said: str, session_over: bool) -> None:
        if session_over or len(self.questions) == len(self.plan.questions):
            turn.reply, turn.guard = self._speak(said, CLOSE_NOTE, fallback=SAFE_REPLIES[CLOSE])
            turn.finished = self.finished = True
            return
        question = self._begin_next_question()
        turn.question_number = len(self.questions)
        turn.reply, turn.guard = self._speak(said, move_on_note(question), fallback=question)

    def _begin_next_question(self) -> str:
        question = self.plan.questions[len(self.questions)]
        questions_left = len(self.plan.questions) - len(self.questions)
        self.questions.append(
            QuestionProgress(
                question, self.clock.now(), self.clock.slot_for_next_question(questions_left)
            )
        )
        self.heard = question.question
        self.unjudged = ""
        self.store.question_started(len(self.questions), question)
        return question.question

    def _speak(self, said: str, note: str, fallback: str) -> tuple[str, str]:
        """Ask the interviewer, check the reply, and retry once before using the fallback.

        The fallback is also used if the interviewer's model fails every try.
        """
        hidden = hidden_giveaways(self.current)
        message = director_message(said, note, hidden)

        with self.tracer.start_as_current_span("guard.leak_check") as span:
            problems: list[str] = []
            try:
                reply = self.interviewer.ask(message)
                problems = find_problems(reply, hidden, self.heard)
                result = "pass"
                if problems:
                    self.interviewer.take_back()
                    # The rejected reply is gone from the history, so don't mention it: just
                    # say what the reply must avoid.
                    retry = (
                        f"{message}\n<director_note>\nA reply with these problems can't be "
                        f"used: {'; '.join(problems)}.\n</director_note>"
                    )
                    reply = self.interviewer.ask(retry)
                    result = "regenerated"
                    if find_problems(reply, hidden, self.heard):
                        self.interviewer.take_back()
                        reply, result = fallback, "fallback"
                        self.interviewer.add(message, reply)
            except InterviewerFailed as error:
                # A failed try leaves nothing in the history, so record the fallback as said.
                reply, result = fallback, "fallback"
                self.interviewer.add(message, reply)
                span.set_attribute("interviewer.error", str(error))
            span.set_attributes({"result": result, "problems": "; ".join(problems)})
        self.last_question = reply
        return reply, result

    def _record(self, turn: Turn) -> Turn:
        self.turns.append(turn)
        self.store.turn_taken(turn)  # Inside the turn's span, so the save joins its trace.
        return turn


# --- What the interviewer is sent. The evals (evals/) build its messages with these too. ---


def opening_words(topic: str) -> str:
    """What stands in for the candidate's words before the first question."""
    return f"I'm ready. The topic is: {topic}."


def opening_note(question: str) -> str:
    return (
        "Move: open. Welcome the candidate in one short sentence, then ask this first "
        f'main question, keeping its meaning: "{question}"'
    )


def move_on_note(question: str) -> str:
    return (
        "Move: move on. Don't say whether the last answer was right. Make a short, neutral "
        f'transition, then ask this next main question, keeping its meaning: "{question}"'
    )


CLOSE_NOTE = (
    "Move: close. The interview is over. Thank the candidate warmly in one or two "
    "sentences. Don't ask a question and don't comment on their answers."
)


def hidden_giveaways(progress: QuestionProgress) -> list[str]:
    """Giveaway words of the points still missing on the part being asked."""
    return [word for n in progress.missing() for word in progress.part.key_points[n - 1].giveaways]


def director_message(said: str, note: str, hidden: list[str]) -> str:
    """The candidate's words, then the private note, with the words to avoid."""
    if hidden:
        note += f"\nAvoid: {', '.join(hidden)}."
    return f"{said}\n<director_note>\n{note}\n</director_note>"


def missed(support: dict, key_points: list) -> list[int]:
    return [n for n in range(1, len(key_points) + 1) if n not in support]


def follow_up_note(move: Move, progress: QuestionProgress, target: int | None, verdict) -> str:
    """The director's note for a follow-up: one move, and at most one target point."""
    point = progress.part.key_points[target - 1].text if target else ""
    if move is Move.DEEPEN:
        return (
            "Move: deepen. The candidate has covered the main question. Ask this harder "
            f'follow-up, keeping its meaning: "{progress.part.question}"'
        )
    if move is Move.COUNTEREXAMPLE:
        belief = verdict.misconception if verdict and verdict.misconception else "their last claim"
        return (
            f'Move: counterexample. The candidate believes: "{belief}". Describe a tiny, '
            "concrete scenario where this belief breaks, and ask what would happen. Don't say "
            "they are wrong."
        )
    if move is Move.MAKE_CONCRETE:
        return (
            "Move: make it concrete. The answer was vague. Ask the candidate to walk through one "
            f'specific case, step by step, in a way that leads toward: "{point}"'
        )
    if move is Move.SCAFFOLD:
        return (
            "Move: scaffold. The candidate is stuck. Offer an everyday analogy or a simpler "
            f'version of the question that leads toward: "{point}". Then ask it.'
        )
    return (
        "Move: probe. Ask one question that leads the candidate toward this missing point, "
        f'without stating it: "{point}"'
    )
