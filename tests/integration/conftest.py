"""A fresh test database for every run: created, migrated to the latest version, then used
through the server's own login, exactly as in production."""

import os
import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import Engine, create_engine, text

TEST_DB = "interview_bud_test"
SPANS = InMemorySpanExporter()


@pytest.fixture(scope="session", autouse=True)
def spans() -> InMemorySpanExporter:
    """Keep every span in memory, so tests can check the trace. Set once per process."""
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(SPANS))
    trace.set_tracer_provider(provider)
    return SPANS


@pytest.fixture(scope="session")
def owner_url() -> str:
    return f"{os.environ['TEST_OWNER_URL']}/{TEST_DB}"


@pytest.fixture(scope="session")
def migrated(owner_url: str) -> Iterator[None]:
    """Drop and recreate the test database, then run every migration on it."""
    admin = create_engine(f"{os.environ['TEST_OWNER_URL']}/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
        connection.execute(text(f"CREATE DATABASE {TEST_DB}"))
    admin.dispose()
    os.environ["MIGRATION_DATABASE_URL"] = owner_url
    command.upgrade(Config("alembic.ini"), "head")
    yield


@pytest.fixture(scope="session")
def engine(migrated: None) -> Iterator[Engine]:
    """Connected as the server's login, which can't drop tables or delete rows."""
    engine = create_engine(f"{os.environ['TEST_APP_URL']}/{TEST_DB}")
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def owner(migrated: None, owner_url: str) -> Iterator[Engine]:
    """Connected as the owner, to count rows and add a second user."""
    engine = create_engine(owner_url)
    yield engine
    engine.dispose()


@pytest.fixture
def other_user(owner: Engine) -> uuid.UUID:
    user_id = uuid.uuid4()
    with owner.begin() as connection:
        connection.execute(
            text("INSERT INTO users (id, email, role) VALUES (:id, :email, 'candidate')"),
            {"id": user_id, "email": f"{user_id}@test.invalid"},
        )
    return user_id
