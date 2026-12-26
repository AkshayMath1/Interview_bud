"""Start the interview-db server: python -m mcp_servers.interview_db

Docker Compose runs this in its own container (deploy/interview-db/Dockerfile).
"""

import base64

import uvicorn
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from sqlalchemy import create_engine

from mcp_servers.interview_db.server import build_app
from mcp_servers.interview_db.settings import ServerSettings


def setup_tracing(settings: ServerSettings) -> TracerProvider | None:
    """Send this server's spans to Langfuse. The MCP SDK reads the caller's trace ID from each
    request's _meta, so these spans join the app's trace instead of starting new ones."""
    secret_key = settings.langfuse_secret_key.get_secret_value()
    if not (settings.langfuse_public_key and secret_key):
        return None
    login = base64.b64encode(f"{settings.langfuse_public_key}:{secret_key}".encode()).decode()
    provider = TracerProvider(resource=Resource.create({"service.name": "interview-db"}))
    provider.add_span_processor(
        BatchSpanProcessor(
            OTLPSpanExporter(
                endpoint=f"{settings.langfuse_base_url.rstrip('/')}/api/public/otel/v1/traces",
                headers={"Authorization": f"Basic {login}", "x-langfuse-ingestion-version": "4"},
            )
        )
    )
    trace.set_tracer_provider(provider)
    return provider


def main() -> None:
    settings = ServerSettings()  # type: ignore[call-arg]  # Filled from the environment.
    provider = setup_tracing(settings)
    # pool_pre_ping: after Postgres restarts, test each pooled connection before using it.
    engine = create_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)
    app = build_app(
        engine,
        settings.interview_db_controller_key.get_secret_value(),
        settings.interview_db_agent_key.get_secret_value(),
    )
    try:
        # 0.0.0.0 inside the container; Compose publishes the port to this computer only.
        uvicorn.run(app, host="0.0.0.0", port=settings.port)  # noqa: S104
    finally:
        engine.dispose()
        if provider:
            provider.shutdown()  # Sends any spans still waiting.


if __name__ == "__main__":
    main()
