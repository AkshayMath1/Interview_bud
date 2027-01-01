"""Start the knowledge server: python -m mcp_servers.knowledge

Docker Compose runs this in its own container (deploy/knowledge/Dockerfile).
"""

import uvicorn
from sqlalchemy import create_engine

from mcp_servers.knowledge.encoders import Encoders
from mcp_servers.knowledge.server import build_app
from mcp_servers.knowledge.settings import KnowledgeSettings


def main() -> None:
    settings = KnowledgeSettings()  # type: ignore[call-arg]  # Filled from the environment.
    engine = create_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)
    uploads_engine = (
        create_engine(settings.uploads_database_url.get_secret_value(), pool_pre_ping=True)
        if settings.uploads_database_url
        else None
    )
    app = build_app(
        engine,
        Encoders(),
        settings.knowledge_key.get_secret_value(),
        uploads_engine,
        settings.uploads_key.get_secret_value(),
    )
    try:
        # 0.0.0.0 inside the container; Compose publishes the port to this computer only.
        uvicorn.run(app, host="0.0.0.0", port=settings.port)  # noqa: S104
    finally:
        engine.dispose()
        if uploads_engine is not None:
            uploads_engine.dispose()


if __name__ == "__main__":
    main()
