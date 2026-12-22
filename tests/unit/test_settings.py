import pytest
from pydantic import ValidationError

from core.settings import Settings

SETTING_NAMES = [name.upper() for name in Settings.model_fields]


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """Keep the developer's own environment variables out of these tests."""
    for name in SETTING_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GATEWAY_API_KEY", "fake-key")


def load() -> Settings:
    """Load settings without reading the real .env file."""
    return Settings(_env_file=None)


def test_defaults_point_at_the_local_gateway():
    assert load().gateway_url == "http://localhost:4000"


@pytest.mark.parametrize("key", [None, "", "   "])
def test_missing_gateway_key_gives_a_clear_error(monkeypatch, key):
    monkeypatch.delenv("GATEWAY_API_KEY")
    if key is not None:
        monkeypatch.setenv("GATEWAY_API_KEY", key)

    with pytest.raises(ValidationError, match="GATEWAY_API_KEY is missing"):
        load()


def test_key_is_hidden_when_settings_are_printed():
    assert "fake-key" not in repr(load())


def test_the_app_does_not_read_provider_keys(monkeypatch):
    """Provider keys belong to the gateway. The app has no setting that could hold one."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-provider-key")

    assert "sk-provider-key" not in str(load().model_dump())


@pytest.mark.parametrize("name", ["LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"])
def test_one_langfuse_key_alone_gives_a_clear_error(monkeypatch, name):
    monkeypatch.setenv(name, "fake-key")

    with pytest.raises(ValidationError, match="Set both LANGFUSE_PUBLIC_KEY"):
        load()
