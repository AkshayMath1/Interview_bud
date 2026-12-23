"""The interviewer: the only agent the candidate hears. It makes the move the controller chose.

It keeps the whole conversation, because a 30-minute interview fits easily in the context
window. The history is only added to, never trimmed, so the provider can cache its start.
"""

from strands import Agent
from strands.models import Model

from core.agents import load_prompt, models_to_try, unwrap, worth_another_try

PROMPT_VERSION = "interviewer_v3"


class InterviewerFailed(Exception):
    """No reply, after every try."""


class Interviewer:
    def __init__(self, model: Model, backup: Model | None = None) -> None:
        self.models = models_to_try(model, backup)
        self.agent = Agent(
            name="interviewer",
            model=model,
            system_prompt=load_prompt(PROMPT_VERSION),
            callback_handler=None,  # Nothing is shown until the leak guard has checked it.
            context_manager=False,  # Never trim or summarise the history.
            trace_attributes={"prompt.version": PROMPT_VERSION},
        )

    def ask(self, message: str) -> str:
        """Send one message (answer and director's note) and return the reply.

        Two tries on the role's model, then two on the backup. Raises InterviewerFailed if
        every try fails. The same agent keeps the history; only its model changes.
        """
        start = len(self.agent.messages)
        for current in self.models:
            self.agent.model = current
            try:
                return str(self.agent(message)).strip()
            except Exception as caught:
                del self.agent.messages[start:]  # A failed try leaves nothing behind.
                failure = unwrap(caught)
                if not worth_another_try(failure):
                    raise failure from (caught if failure is not caught else None)
        raise InterviewerFailed(f"no reply after {len(self.models)} tries: {failure}") from failure

    def take_back(self) -> None:
        """Forget the last message and reply, so a rejected question leaves no trace.

        Only the end of the history changes, so the cached start stays valid.
        """
        del self.agent.messages[-2:]

    def add(self, message: str, reply: str) -> None:
        """Record an exchange the model didn't write, such as a safe fallback question."""
        self.agent.messages.append({"role": "user", "content": [{"text": message}]})
        self.agent.messages.append({"role": "assistant", "content": [{"text": reply}]})
