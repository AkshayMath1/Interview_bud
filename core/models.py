"""Creates the language model chosen in the settings."""

from strands.models import Model
from strands.models.ollama import OllamaModel
from strands.models.openai import OpenAIModel

from core.settings import Settings

TIMEOUT_SECONDS = 300  # The first local call also loads the model.


def create_model(settings: Settings) -> Model:
    if settings.llm_provider == "openai":
        return OpenAIModel(
            client_args={
                "api_key": settings.openai_api_key.get_secret_value(),
                "timeout": TIMEOUT_SECONDS,
            },
            model_id=settings.openai_model,
        )
    return OllamaModel(
        host=settings.ollama_host,
        ollama_client_args={"timeout": TIMEOUT_SECONDS},
        model_id=settings.ollama_model,
        # Qwen can write long hidden reasoning first, which is too slow for a conversation.
        additional_args={"think": False},
    )
