"""Creates the model for a role. Every call goes through the LLM gateway.

The app never names a real model or holds a provider key. It asks for a role, and the
gateway's config decides which model serves it (see deploy/litellm/).
"""

from typing import Any, Literal, TypeVar, get_args

from opentelemetry import propagate
from strands.models.openai import OpenAIModel

from core.settings import Settings

Role = Literal[
    "planner",
    "evaluator",
    "interviewer",
    "judge",
    "curator",
    "profiler",  # Step 6b: reads a résumé or job description into a profile.
    "describer",  # Step 6b: describes a picture from a document (a model that can see).
]
ROLES: tuple[Role, ...] = get_args(Role)

# Longer than the gateway's worst case (every try timing out, then the fallback), so the
# gateway always finishes first. tests/unit/test_gateway_config.py checks this.
TIMEOUT_SECONDS = 660


class GatewayModel(OpenAIModel):
    """The gateway speaks the OpenAI API, so this is Strands' OpenAI model with one addition."""

    def format_request(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        request = super().format_request(*args, **kwargs)
        # Pass on the current trace id (W3C "traceparent" header). The gateway then puts
        # its own span, with the real model and the cost, inside the same trace.
        headers: dict[str, str] = {}
        propagate.inject(headers)
        if headers:
            request["extra_headers"] = {**request.get("extra_headers", {}), **headers}
        return request


def create_model(settings: Settings, role: Role) -> GatewayModel:
    if role not in ROLES:
        raise ValueError(f"Unknown role {role!r}. Choose one of: {', '.join(ROLES)}.")
    return _gateway_model(settings, role)


# The gateway's local model, which every profile defines as the roles' fallback. The gateway
# can fall back only before a reply starts; this lets the app try it after a reply failed.
BACKUP_MODEL = "local-backup"


def create_backup_model(settings: Settings) -> GatewayModel:
    return _gateway_model(settings, BACKUP_MODEL)


M = TypeVar("M", bound=GatewayModel)


def gateway_model(
    settings: Settings,
    model_id: str,
    params: dict[str, Any] | None = None,
    model_class: type[M] = GatewayModel,
) -> M:
    """Any model the gateway lists, by name, such as an eval candidate (deploy/litellm/).

    `params` go into every request, for example {"reasoning_effort": "low"}.
    """
    return model_class(
        client_args={
            "api_key": settings.gateway_api_key.get_secret_value(),
            "base_url": f"{settings.gateway_url.rstrip('/')}/v1",
            "timeout": TIMEOUT_SECONDS,
            "max_retries": 0,  # The gateway retries and falls back. Retrying here too multiplies.
        },
        model_id=model_id,
        params=params or {},
    )


def _gateway_model(settings: Settings, model_id: str) -> GatewayModel:
    return gateway_model(settings, model_id)
