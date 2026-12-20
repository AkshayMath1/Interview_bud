# Interview Bud

A voice and coding interview agent. It finds the gap in your answer and asks a better question instead of correcting you, then scores each main question at the end.

**Status:** step 0 of 17, foundation.

## Set up

You need [uv](https://docs.astral.sh/uv/), [Ollama](https://ollama.com/) and Docker Desktop.

```powershell
uv sync                       # create .venv from uv.lock
Copy-Item .env.example .env   # then edit .env if you want to use OpenAI
winget install Gitleaks.Gitleaks  # finds secrets before they are committed
ollama pull qwen3.5:4b        # local development model, 3.3 GB
uv run python -m pre_commit install  # check every commit for secrets and style
```

## Check it

```powershell
uv run python -m pytest
uv run ruff check
uv run python -m scripts.ask_model "What is a cache stampede?"
```

On Windows with Smart App Control on, `uv run pytest` is blocked because its launcher file is unsigned. The `python -m` form above works everywhere.

## Layout

| Path | Purpose |
|---|---|
| `core/settings.py` | All settings, typed and checked at startup |
| `scripts/` | Small commands to run by hand |
| `tests/unit/` | Fast tests with no network |

Other folders are added by the step that first needs them.
