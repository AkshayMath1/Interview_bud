"""The interview clock. Code owns it, so the interview ends on time whatever a model does."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field

SESSION_SECONDS = 30 * 60
CLOSE_SECONDS = 2 * 60  # Kept free at the end for the closing words.


@dataclass
class Clock:
    """Counts down from the moment it starts. Pass `now` to control time in tests."""

    now: Callable[[], float] = time.monotonic
    session_seconds: float = SESSION_SECONDS
    close_seconds: float = CLOSE_SECONDS
    started_at: float = field(init=False)

    def __post_init__(self) -> None:
        self.started_at = self.now()

    def seconds_left(self) -> float:
        """Time left for questions, before the closing minutes."""
        return self.session_seconds - self.close_seconds - (self.now() - self.started_at)

    def slot_for_next_question(self, questions_left: int) -> float:
        """Share the remaining time equally between the questions still to ask."""
        return max(self.seconds_left(), 0) / max(questions_left, 1)
