# The app's scripts (interview, evals, tests) on Linux. Optional: for when Windows blocks
# Python packages' compiled files. docker compose run --rm app python -m scripts.interview
FROM python:3.11-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.3 /uv /bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project

# Everything .dockerignore leaves: no .env, no .venv, no transcripts.
COPY . .
RUN useradd --system --uid 10001 app && mkdir -p transcripts && chown app transcripts
USER app
CMD ["python", "-m", "scripts.interview"]
