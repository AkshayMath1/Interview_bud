import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from core.models import BACKUP_MODEL, ROLES, GatewayModel, create_backup_model, create_model
from tests.fakes import make_settings


@pytest.mark.parametrize("role", ROLES)
def test_every_role_goes_to_the_gateway(role):
    model = create_model(make_settings(gateway_url="http://gateway.test:4000/"), role)

    assert isinstance(model, GatewayModel)
    assert model.get_config()["model_id"] == role
    assert model.client_args["base_url"] == "http://gateway.test:4000/v1"
    assert model.client_args["api_key"] == "test-key"
    assert model.client_args["max_retries"] == 0


def test_the_backup_model_goes_to_the_gateway():
    model = create_backup_model(make_settings(gateway_url="http://gateway.test:4000/"))

    assert model.get_config()["model_id"] == BACKUP_MODEL == "local-backup"
    assert model.client_args["base_url"] == "http://gateway.test:4000/v1"


def test_unknown_role_is_rejected():
    with pytest.raises(ValueError, match="Unknown role 'writer'"):
        create_model(make_settings(), "writer")


def test_requests_carry_the_current_trace_id():
    model = create_model(make_settings(), "interviewer")
    messages = [{"role": "user", "content": [{"text": "Hi"}]}]

    with TracerProvider().get_tracer("test").start_as_current_span("chat") as span:
        request = model.format_request(messages)

    trace_id = trace.format_trace_id(span.get_span_context().trace_id)
    assert trace_id in request["extra_headers"]["traceparent"]


def test_no_trace_header_when_tracing_is_off():
    request = create_model(make_settings(), "interviewer").format_request(
        [{"role": "user", "content": [{"text": "Hi"}]}]
    )

    assert "extra_headers" not in request
