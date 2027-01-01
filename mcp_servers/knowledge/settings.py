"""The knowledge server's settings, and the loader's. Docker Compose passes them in."""

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class KnowledgeSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)

    # The server logs in as knowledge_reader (read the docs, nothing else); the loader, as
    # the owner, because it replaces a source's rows.
    database_url: SecretStr
    knowledge_key: SecretStr = SecretStr("")  # The search door's key. The loader needs none.
    # Step 6b: the uploads door, as uploads_app (the uploads tables, nothing else). Without
    # an address the server opens only the search door.
    uploads_database_url: SecretStr | None = None
    uploads_key: SecretStr = SecretStr("")
    port: int = 8300
    # Downloaded pages, so loading again doesn't fetch them again. A Docker volume.
    cache_dir: str = "/cache"
