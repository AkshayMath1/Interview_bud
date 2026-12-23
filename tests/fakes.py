"""Stand-ins that let tests run without a network or a real model."""

import copy
import json
from dataclasses import dataclass, field

from strands.models import Model

from core.settings import Settings


@dataclass
class ToolCall:
    """A reply in which the model calls a tool, as models do for structured output."""

    name: str
    input: dict = field(default_factory=dict)


class FakeModel(Model):
    """Returns prepared replies and remembers what it was sent.

    A reply is text, a ToolCall such as ToolCall("TurnVerdict", {...}), or an exception
    to raise in the middle of the reply, as a provider error does.
    """

    def __init__(self, *replies: str | ToolCall | Exception) -> None:
        self.replies = list(replies)
        self.calls = []

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        # Copied, because the agent keeps adding to the same list.
        self.calls.append(
            {
                "messages": copy.deepcopy(messages),
                "system_prompt": system_prompt,
                "tools": [spec["name"] for spec in tool_specs or []],
            }
        )
        reply = self.replies.pop(0)
        yield {"messageStart": {"role": "assistant"}}
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, ToolCall):
            yield {
                "contentBlockStart": {
                    "start": {
                        "toolUse": {"toolUseId": f"call-{len(self.calls)}", "name": reply.name}
                    }
                }
            }
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(reply.input)}}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}
        else:
            yield {"contentBlockDelta": {"delta": {"text": reply}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}
        yield {
            "metadata": {
                "usage": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15},
                "metrics": {"latencyMs": 1},
            }
        }

    def structured_output(self, output_model, prompt, system_prompt=None, **kwargs):
        raise NotImplementedError

    def get_config(self):
        return {"model_id": "fake"}

    def update_config(self, **model_config):
        raise NotImplementedError


def make_settings(**values) -> Settings:
    """Settings for tests: ignores the real .env file and fills in the required gateway key."""
    return Settings(_env_file=None, **{"gateway_api_key": "test-key", **values})
