import pytest
from strands.models.ollama import OllamaModel
from strands.models.openai import OpenAIModel

from core.models import create_model
from core.settings import Settings


@pytest.mark.parametrize(
    ("provider", "model_class", "model_id"),
    [("ollama", OllamaModel, "local-model"), ("openai", OpenAIModel, "cloud-model")],
)
def test_settings_choose_the_model(provider, model_class, model_id):
    model = create_model(
        Settings(
            _env_file=None,
            llm_provider=provider,
            ollama_model="local-model",
            openai_model="cloud-model",
            openai_api_key="fake-key",
        )
    )

    assert isinstance(model, model_class)
    assert model.get_config()["model_id"] == model_id
