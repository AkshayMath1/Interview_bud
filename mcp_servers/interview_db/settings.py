"""The server's settings. Docker Compose passes them in as environment variables."""

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class ServerSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)

    # The server's own login: it may read and write rows, but not change or drop tables.
    database_url: SecretStr
    interview_db_controller_key: SecretStr
    interview_db_agent_key: SecretStr
    port: int = 8100

    # Tracing is off when both keys are empty, as in the app.
    langfuse_public_key: str = ""
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_base_url: str = "https://cloud.langfuse.com"
