"""Typed application settings, read from environment variables and the .env file.

Every setting lives here, so no other module reads os.environ. Environment
variables win over .env, which lets Docker and CI override local values.
"""

from functools import lru_cache
from typing import Literal, Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # Pydantic prints the rejected input by default, which could expose a key.
        hide_input_in_errors=True,
    )

    llm_provider: Literal["ollama", "openai"] = "ollama"

    ollama_host: str = "http://localhost:11434"
    ollama_model: str = "qwen3.5:4b"

    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-6-luna"

    @model_validator(mode="after")
    def require_key_for_openai(self) -> Self:
        """Fail at startup, not in the middle of an interview."""
        if self.llm_provider != "openai":
            return self
        # A copied .env.example has "OPENAI_API_KEY=", which arrives as "".
        if self.openai_api_key is None or not self.openai_api_key.get_secret_value().strip():
            raise ValueError(
                "OPENAI_API_KEY is missing. Add it to .env, or set LLM_PROVIDER=ollama."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """Load the settings once and share them."""
    return Settings()
