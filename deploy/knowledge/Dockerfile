# The knowledge server, and the tools beside it: the loader and the retrieval eval.
# Like interview-db's image, but with the knowledge group's packages (fastembed) and the two
# local models baked in, so nothing is downloaded when a container starts.
FROM python:3.11-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.3 /uv /bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --group knowledge --no-install-project

# The models next: about 150 MB, downloaded once, and kept while only code changes.
COPY mcp_servers/__init__.py mcp_servers/
COPY mcp_servers/knowledge/__init__.py mcp_servers/knowledge/encoders.py mcp_servers/knowledge/
RUN python -c "from mcp_servers.knowledge.encoders import Encoders; Encoders()"

# Only what the server, loader and retrieval eval use: no agents, no prompts, no .env.
COPY db/ db/
COPY mcp_servers/ mcp_servers/
COPY evals/__init__.py evals/retrieval.py evals/
COPY evals/data/retrieval.yaml evals/data/

# Not root. /cache is where the loader keeps downloaded pages (a volume in compose.yaml).
RUN useradd --system --uid 10001 server && mkdir /cache && chown -R server /cache /models
USER server
EXPOSE 8300
CMD ["python", "-m", "mcp_servers.knowledge"]
