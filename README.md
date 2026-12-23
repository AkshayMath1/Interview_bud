# Interview Bud

A voice and coding interview agent. It finds the gap in your answer and asks a better question instead of correcting you, then scores each main question at the end.

**Status:** step 3 of 17, a text interview in the terminal. A planner writes the questions and their marking scheme, an evaluator judges each answer, and plain Python code chooses the next move. Every model call goes through an LLM gateway.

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
uv run python -m scripts.check_moves      # six sample answers must get the right move, 3 runs each
```

On Windows with Smart App Control on, `uv run pytest` is blocked because its launcher file is unsigned. The `python -m` form above works everywhere.

## Run an interview

```powershell
uv run python -m scripts.interview "system design"
uv run python -m scripts.interview "Redis caching" --level senior --reveal
```

Use any topic you like, at `junior`, `mid` (the default) or `senior` level. Type your answers, and `exit` to finish; the interview also ends by itself after the last question or 30 minutes. `--reveal` shows what the candidate normally never sees: the verdict, the rule that fired and the move. Start an answer with `/unclear` to act as if speech recognition misheard it.

Everything is saved in `transcripts/`, which git ignores: the plan, each verdict and move, and which points were reached unaided or after a prompt. If your Langfuse keys are in `.env`, each turn is also traced there, including your answers.

## How a turn works

1. The **evaluator** checks the answer against the question's key points. Each point it claims needs a quote from the answer, and code checks that the quote is really there.
2. The **controller** (`core/controller/`, no model calls) picks the next move from a fixed table: probe, deepen, make it concrete, counterexample, scaffold, clarify or move on. It also owns the 30-minute clock and the limit of three follow-ups.
3. The **interviewer** gets only the move and at most one target point, never the whole marking scheme.
4. The **leak guard** checks the question before it is shown. If it gives the answer away, asks two things or runs past 60 words, it is rewritten once, then replaced by the main question, asked again.

## Models, roles and the gateway

The app never names a model. Each agent asks the gateway for a role: `planner`, `evaluator`, `interviewer`, `judge` or `curator`. A profile in `deploy/litellm/` maps each role to a model, with a timeout, a daily budget for paid models, and a fallback to the local model.

| Profile | Roles run on |
|---|---|
| `dev` (default) | Local Ollama, except the judge, which uses OpenAI and falls back to Ollama |
| `groq` | Open models on Groq (free tier, needs `GROQ_API_KEY`), falling back to Ollama |
| `openai` | OpenAI, one model per role, falling back to Ollama |

To switch, set `GATEWAY_PROFILE` in `.env` and run `docker compose up -d gateway` again. Provider keys such as `OPENAI_API_KEY` and `GROQ_API_KEY` are read only by the gateway container, never by the app.

## Layout

| Path | Purpose |
|---|---|
| `core/settings.py` | All settings, typed and checked at startup |
| `core/models.py` | Creates the model for a role, which calls the gateway |
| `core/tracing.py` | Sends traces to Langfuse |
| `core/agents/` | The AI agents: planner, evaluator, interviewer |
| `core/prompts/` | Their instructions, one file per version |
| `core/schemas/` | The shapes agents must return: `InterviewPlan`, `TurnVerdict` |
| `core/controller/` | Next-move rules, the clock, progress on each question. No model calls |
| `core/guardrails/` | The leak guard |
| `core/session.py` | One interview, turn by turn: evaluate, decide, ask, check |
| `compose.yaml` | Services that run in Docker: for now, the gateway |
| `deploy/litellm/` | Gateway profiles: which model serves each role |
| `scripts/` | Small commands to run by hand |
| `tests/unit/` | Fast tests with no network |
| `tests/contract/` | Tests against the running gateway, run with `-m gateway` |

Other folders are added by the step that first needs them.
