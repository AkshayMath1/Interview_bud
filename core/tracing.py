"""Sends a trace of every agent call to Langfuse, using OpenTelemetry."""

import base64
import os

from strands.telemetry import StrandsTelemetry

from core.settings import Settings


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
    telemetry.setup_otlp_exporter(
        endpoint=f"{base_url}/api/public/otel/v1/traces",
        headers={
            "Authorization": f"Basic {login}",
            "x-langfuse-ingestion-version": "4",  # Without it, traces can appear 10 minutes late.
        },
    )
    return telemetry
