# Interview Bud

A voice and coding interview agent. It finds the gap in your answer and asks a better question instead of correcting you, then scores each main question at the end.

**Status:** step 1 of 17, a text interview in the terminal.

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

## Run an interview

```powershell
uv run python -m scripts.interview "system design"
```

Use any topic you like. The model asks the first question. Type your answers, and `exit` to finish. The conversation is saved in `transcripts/`, which git ignores. If your Langfuse keys are in `.env`, every model call is also traced there, including your answers.

## Layout

| Path | Purpose |
|---|---|
| `core/settings.py` | All settings, typed and checked at startup |
| `core/models.py` | Creates the Ollama or OpenAI model chosen in the settings |
| `core/tracing.py` | Sends traces to Langfuse |
| `core/agents/` | The AI agents |
| `core/prompts/` | Their instructions, one file per version |
| `scripts/` | Small commands to run by hand |
| `tests/unit/` | Fast tests with no network |

Other folders are added by the step that first needs them.
