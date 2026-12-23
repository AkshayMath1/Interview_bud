"""Sends a trace of every agent call to Langfuse, using OpenTelemetry."""

import base64
import os
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import baggage
from opentelemetry import context as otel_context
from opentelemetry.sdk.trace import SpanProcessor
from strands.telemetry import StrandsTelemetry

from core.settings import Settings


@contextmanager
def session_baggage(session_id: str) -> Iterator[None]:
    """Label every span started inside this block with the session ID.

    Langfuse groups the traces of one interview by it. The baggage processor (below)
    copies the label onto each span, ours and Strands' alike.
    """
    token = otel_context.attach(baggage.set_baggage("session.id", session_id))
    try:
        yield
    finally:
        otel_context.detach(token)


class CountModelCallsOnce(SpanProcessor):
    """The gateway adds its own span for each model call, with the real model, tokens and cost.

    Strands' "chat" span records the same tokens, so Langfuse would count them twice.
    Marking it as a plain span leaves the gateway's span as the one that counts.
    """

    def on_start(self, span, parent_context=None) -> None:
        if span.name == "chat":
            span.set_attribute("langfuse.observation.type", "span")


def setup_tracing(settings: Settings) -> StrandsTelemetry | None:
    """Turn tracing on if Langfuse keys are set. Call this before using any agent.

    Traces contain the candidate's answers, so leave the keys empty to keep them local.
    """
    secret_key = settings.langfuse_secret_key.get_secret_value()
    if not secret_key:
        return None

    base_url = settings.langfuse_base_url.rstrip("/")
    # Strands reads these two from the environment. Neither is a secret.
    os.environ["LANGFUSE_BASE_URL"] = base_url  # Makes it label agent spans for Langfuse.
    os.environ.setdefault("OTEL_SERVICE_NAME", "interview-bud")

    login = base64.b64encode(f"{settings.langfuse_public_key}:{secret_key}".encode()).decode()
    telemetry = StrandsTelemetry()
    telemetry.setup_baggage_processor(lambda key: key == "session.id")
    telemetry.tracer_provider.add_span_processor(CountModelCallsOnce())
    telemetry.setup_otlp_exporter(
        endpoint=f"{base_url}/api/public/otel/v1/traces",
        headers={
            "Authorization": f"Basic {login}",
            "x-langfuse-ingestion-version": "4",  # Without it, traces can appear 10 minutes late.
        },
    )
    return telemetry
