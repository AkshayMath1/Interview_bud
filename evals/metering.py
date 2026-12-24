"""A gateway model that counts its calls and their tokens, so each result knows its cost.

It wraps the same GatewayModel the app uses and changes nothing about the request.
"""

import threading
from collections.abc import AsyncGenerator
from typing import Any

from core.models import GatewayModel


class MeteredModel(GatewayModel):
    """Counts model calls and sums the tokens the gateway reports for each one."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._lock = threading.Lock()
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0

    async def stream(self, *args: Any, **kwargs: Any) -> AsyncGenerator[Any, None]:
        with self._lock:
            self.calls += 1
        async for event in super().stream(*args, **kwargs):
            usage = event.get("metadata", {}).get("usage") if isinstance(event, dict) else None
            if usage:
                with self._lock:
                    self.input_tokens += usage.get("inputTokens", 0)
                    self.output_tokens += usage.get("outputTokens", 0)
            yield event
