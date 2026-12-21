import pytest
from pydantic import ValidationError

from core.settings import Settings

SETTING_NAMES = [name.upper() for name in Settings.model_fields]


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """Keep the developer's own environment variables out of these tests."""
    for name in SETTING_NAMES:
        monkeypatch.delenv(name, raising=False)


def load() -> Settings:
    """Load settings without reading the real .env file."""
    return Settings(_env_file=None)


def test_defaults_need_no_key():
    assert load().llm_provider == "ollama"


@pytest.mark.parametrize("key", [None, "", "   "])
def test_openai_without_a_key_gives_a_clear_error(monkeypatch, key):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    if key is not None:
        monkeypatch.setenv("OPENAI_API_KEY", key)

    with pytest.raises(ValidationError, match="OPENAI_API_KEY is missing"):
        load()


def test_openai_with_a_key_loads(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-key")

    assert load().openai_api_key.get_secret_value() == "fake-key"


def test_key_is_hidden_when_settings_are_printed(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fake-key")

    assert "fake-key" not in repr(load())


def test_unknown_provider_is_rejected(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "typo")

    with pytest.raises(ValidationError, match="llm_provider"):
        load()


@pytest.mark.parametrize("name", ["LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"])
def test_one_langfuse_key_alone_gives_a_clear_error(monkeypatch, name):
    monkeypatch.setenv(name, "fake-key")

    with pytest.raises(ValidationError, match="Set both LANGFUSE_PUBLIC_KEY"):
        load()
