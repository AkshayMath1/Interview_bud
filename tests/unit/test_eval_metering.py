"""MeteredModel counts every call and the tokens the gateway reports, and changes nothing."""

import asyncio

from core.models import GatewayModel, gateway_model
from evals.metering import MeteredModel
from tests.fakes import make_settings

EVENTS = [
    {"contentBlockDelta": {"delta": {"text": "Hi"}}},
    {"metadata": {"usage": {"inputTokens": 120, "outputTokens": 30, "totalTokens": 150}}},
]


async def fake_stream(self, *args, **kwargs):
    for event in EVENTS:
        yield event


async def read(model: MeteredModel) -> list:
    return [event async for event in model.stream([])]


def test_calls_and_tokens_are_counted_and_events_pass_through(monkeypatch):
    monkeypatch.setattr(GatewayModel, "stream", fake_stream)
    model = gateway_model(make_settings(), "eval-x", {}, MeteredModel)
    assert asyncio.run(read(model)) == EVENTS
    asyncio.run(read(model))
    assert (model.calls, model.input_tokens, model.output_tokens) == (2, 240, 60)


def test_a_call_with_no_usage_counts_as_a_call_with_no_tokens(monkeypatch):
    async def no_usage(self, *args, **kwargs):
        yield {"contentBlockDelta": {"delta": {"text": "Hi"}}}

    monkeypatch.setattr(GatewayModel, "stream", no_usage)
    model = gateway_model(make_settings(), "eval-x", {}, MeteredModel)
    asyncio.run(read(model))
    assert (model.calls, model.input_tokens, model.output_tokens) == (1, 0, 0)
