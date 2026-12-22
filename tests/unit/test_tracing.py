import base64

from opentelemetry.sdk.trace import TracerProvider

from core import tracing
from tests.fakes import make_settings as settings


def test_tracing_is_off_without_keys(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)

    assert tracing.setup_tracing(settings()) is None


def test_traces_go_to_langfuse_with_the_keys(monkeypatch):
    sent = {}

    class FakeTelemetry:
        class tracer_provider:  # Stands in for the real attribute of the same name.
            @staticmethod
            def add_span_processor(processor):
                sent["processor"] = type(processor).__name__

        def setup_baggage_processor(self, predicate):
            sent["copies"] = [key for key in ("session.id", "password") if predicate(key)]

        def setup_otlp_exporter(self, **options):
            sent.update(options)

    monkeypatch.setattr(tracing, "StrandsTelemetry", FakeTelemetry)
    monkeypatch.setenv("LANGFUSE_BASE_URL", "")  # Restored after the test.
    monkeypatch.setenv("OTEL_SERVICE_NAME", "test")

    tracing.setup_tracing(
        settings(
            langfuse_public_key="pk",
            langfuse_secret_key="sk",
            langfuse_base_url="https://langfuse.test/",
        )
    )

    assert sent["endpoint"] == "https://langfuse.test/api/public/otel/v1/traces"
    assert sent["headers"]["Authorization"] == "Basic " + base64.b64encode(b"pk:sk").decode()
    assert sent["copies"] == ["session.id"]
    assert sent["processor"] == "CountModelCallsOnce"


def test_strands_chat_span_does_not_count_tokens_again():
    provider = TracerProvider()
    provider.add_span_processor(tracing.CountModelCallsOnce())
    tracer = provider.get_tracer("test")

    with tracer.start_as_current_span("chat") as chat:
        pass
    with tracer.start_as_current_span("other") as other:
        pass

    assert chat.attributes["langfuse.observation.type"] == "span"
    assert "langfuse.observation.type" not in other.attributes
