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

    # Every model call goes through the LLM gateway. Provider keys live only there.
    gateway_url: str = "http://localhost:4000"
    gateway_api_key: SecretStr = SecretStr("")

    # Interview records live behind the interview-db MCP server. Checked when first used,
    # not here, so the evals and unit tests don't need them.
    interview_db_url: str = "http://localhost:8100"
    interview_db_controller_key: SecretStr = SecretStr("")
    interview_db_agent_key: SecretStr = SecretStr("")

    # Step 6a: "docs" looks the topic up in the trusted docs before planning (the knowledge
    # server); "off" plans from the model's own knowledge. The URL and key are checked when
    # first used, as for interview-db.
    grounding: Literal["docs", "off"] = "docs"
    knowledge_url: str = "http://localhost:8300"
    knowledge_key: SecretStr = SecretStr("")

    # Tracing is off when both keys are empty.
    langfuse_public_key: str = ""
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_base_url: str = "https://cloud.langfuse.com"

    @model_validator(mode="after")
    def require_gateway_key(self) -> Self:
        """Fail at startup, not in the middle of an interview."""
        if not self.gateway_api_key.get_secret_value().strip():
            raise ValueError("GATEWAY_API_KEY is missing. Copy LITELLM_MASTER_KEY's value into it.")
        return self

    @model_validator(mode="after")
    def require_both_langfuse_keys(self) -> Self:
        """One key alone is a setup mistake, and traces would silently go missing."""
        if bool(self.langfuse_public_key) != bool(self.langfuse_secret_key.get_secret_value()):
            raise ValueError(
                "Set both LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY, or leave both empty."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """Load the settings once and share them."""
    return Settings()
