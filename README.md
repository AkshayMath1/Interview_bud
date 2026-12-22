# Interview Bud

A voice and coding interview agent. It finds the gap in your answer and asks a better question instead of correcting you, then scores each main question at the end.

**Status:** step 2 of 17, a text interview in the terminal, with every model call going through an LLM gateway.

## Set up

You need [uv](https://docs.astral.sh/uv/), [Ollama](https://ollama.com/) and Docker Desktop.

```powershell
uv sync                       # create .venv from uv.lock
Copy-Item .env.example .env   # then set LITELLM_MASTER_KEY and GATEWAY_API_KEY (see the file)
winget install Gitleaks.Gitleaks  # finds secrets before they are committed
ollama pull qwen3.5:4b        # local development model, 3.3 GB
uv run python -m pre_commit install  # check every commit for secrets and style
docker compose up -d gateway  # start the LLM gateway (LiteLLM) on localhost:4000
```

## Check it

```powershell
uv run python -m pytest                   # fast tests, no network
uv run python -m pytest -m gateway        # contract tests through the running gateway
uv run ruff check
uv run python -m scripts.ask_model --all  # ask every role, and see which model answered
```

On Windows with Smart App Control on, `uv run pytest` is blocked because its launcher file is unsigned. The `python -m` form above works everywhere.

## Run an interview

```powershell
uv run python -m scripts.interview "system design"
```

Use any topic you like. The model asks the first question. Type your answers, and `exit` to finish. The conversation is saved in `transcripts/`, which git ignores. If your Langfuse keys are in `.env`, every model call is also traced there, including your answers.

## Models, roles and the gateway

The app never names a model. Each agent asks the gateway for a role: `planner`, `evaluator`, `interviewer`, `judge` or `curator`. A profile in `deploy/litellm/` maps each role to a model, with a timeout, a daily budget for paid models, and a fallback to the local model.

| Profile | Roles run on |
|---|---|
| `dev` (default) | Local Ollama, except the judge, which uses OpenAI and falls back to Ollama |
| `openai` | OpenAI, one model per role, falling back to Ollama |

To switch, set `GATEWAY_PROFILE` in `.env` and run `docker compose up -d gateway` again. Provider keys such as `OPENAI_API_KEY` are read only by the gateway container, never by the app.

## Layout

| Path | Purpose |
|---|---|
| `core/settings.py` | All settings, typed and checked at startup |
| `core/models.py` | Creates the model for a role, which calls the gateway |
| `core/tracing.py` | Sends traces to Langfuse |
| `core/agents/` | The AI agents |
| `core/prompts/` | Their instructions, one file per version |
| `compose.yaml` | Services that run in Docker: for now, the gateway |
| `deploy/litellm/` | Gateway profiles: which model serves each role |
| `scripts/` | Small commands to run by hand |
| `tests/unit/` | Fast tests with no network |
| `tests/contract/` | Tests against the running gateway, run with `-m gateway` |

Other folders are added by the step that first needs them.
