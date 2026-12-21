import base64

from core import tracing
from core.settings import Settings


def settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


def test_tracing_is_off_without_keys(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)

    assert tracing.setup_tracing(settings()) is None


def test_traces_go_to_langfuse_with_the_keys(monkeypatch):
    sent = {}

    class FakeTelemetry:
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
