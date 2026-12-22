"""Stand-ins that let tests run without a network or a real model."""

import copy

from strands.models import Model

from core.settings import Settings


class FakeModel(Model):
    """Returns prepared replies and remembers what it was sent."""

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.calls = []

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        # Copied, because the agent keeps adding to the same list.
        self.calls.append({"messages": copy.deepcopy(messages), "system_prompt": system_prompt})
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockDelta": {"delta": {"text": self.replies.pop(0)}}}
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
