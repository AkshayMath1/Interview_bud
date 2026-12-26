"""Shared test setup."""

import os

# tests/integration need Postgres and its driver, which Windows Smart App Control blocks here.
# They run in Docker, where TEST_OWNER_URL is set:
#   docker compose run --rm --build interview-db-tests
collect_ignore = [] if os.environ.get("TEST_OWNER_URL") else ["integration"]


def pytest_report_header(config) -> str | None:
    if collect_ignore:
        return "tests/integration not run here: docker compose run --rm --build interview-db-tests"
    return None
