# Interview Bud

A voice and coding interview agent. It finds the gap in your answer and asks a better question instead of correcting you, then scores each main question at the end.

**Status:** step 6a of 17, a text interview in the terminal. A planner writes the questions and their marking scheme, an evaluator judges each answer, and plain Python code chooses the next move. Every model call goes through an LLM gateway, evals compare models on a golden dataset (`evals/`), and every question, answer and verdict is saved in Postgres through the project's own MCP server. Optionally (`GROUNDING=docs`), the planner first looks the topic up in seven trusted, pinned documentation sets and cites the passage behind each key point.

## Set up

You need [uv](https://docs.astral.sh/uv/), [Ollama](https://ollama.com/) and Docker Desktop.

```powershell
uv sync                       # create .venv from uv.lock
Copy-Item .env.example .env   # then fill in the keys and passwords (the file says how)
winget install Gitleaks.Gitleaks  # finds secrets before they are committed
ollama pull qwen3.5:4b        # local development model, 3.3 GB
uv run python -m pre_commit install  # check every commit for secrets and style
docker compose up -d --build  # gateway, Postgres, migrations, interview-db and knowledge servers
docker compose run --rm knowledge-tools  # load the trusted docs once (about 12 minutes)
```

`--build` matters after any change to `db/` or `mcp_servers/`: without it, Docker reuses the old image, and new migrations don't run.

## Check it

```powershell
uv run python -m pytest                   # fast tests, no network
uv run python -m pytest -m gateway        # contract tests through the running gateway
uv run python -m pytest -m interview_db   # contract tests through the running interview-db server
docker compose run --rm --build interview-db-tests  # every database tool, on a fresh test database
uv run ruff check
uv run python -m scripts.ask_model --all  # ask every role, and see which model answered
uv run python -m scripts.check_moves      # six sample answers must get the right move, 3 runs each
```

On Windows with Smart App Control on, `uv run pytest` is blocked because its launcher file is unsigned; the `python -m` form above avoids that. Smart App Control can also block compiled parts of Python packages (seen with `psycopg`, `sqlalchemy` and `jiter`). That's why the database tests run in Docker, and why the scripts can run there too:

```powershell
docker compose run --rm --build app python -m scripts.interview "Redis caching" --reveal
```

## Run an interview

```powershell
uv run python -m scripts.interview "system design"
uv run python -m scripts.interview "Redis caching" --level senior --reveal
```

Use any topic you like, at `junior`, `mid` (the default) or `senior` level. Type your answers, and `exit` to finish; the interview also ends by itself after the last question or 30 minutes. `--reveal` shows what the candidate normally never sees: the verdict, the rule that fired and the move. Start an answer with `/unclear` to act as if speech recognition misheard it.

Each question, turn and verdict is saved in Postgres as it happens, with a copy of the question's marking scheme. If the database is down, the interview goes on and the saves wait, in order, until it is back. Read an interview back, or ask an agent about it:

```powershell
uv run python -m scripts.show_session SESSION_ID
uv run python -m scripts.ask_about_session SESSION_ID "Which key points did I miss?"
```

A copy is also written to `transcripts/`, which git ignores. If your Langfuse keys are in `.env`, each turn is traced there, including your answers, from the controller through the MCP server to each database insert.

## Where records live

The app never opens a database connection. It calls the **interview-db** MCP server (`mcp_servers/interview_db/`), which has two endpoints, each with its own key:

| Endpoint | Tools | Used by |
|---|---|---|
| `/controller/mcp` | `start_session`, `start_question`, `save_turn`, `end_session`, `get_session_history` | The controller's code |
| `/agent/mcp` | `get_session_history` (read-only) | Agents, through `core/interview_db.py`, each filtered to its own row |

Whose session a call is for travels in the request's `_meta`, never in a tool's arguments, so a model can't ask for someone else's. Every save carries an idempotency key, so a retry never stores a turn twice. The server logs in to Postgres as `interview_db_app`, which can read and add rows but can't delete them or change tables; Alembic migrations (`db/migrations/`) run as the tables' owner.

## Grounding in trusted docs (step 6a, optional)

With `GROUNDING=docs`, the planner's code calls `search_docs` on the **knowledge** MCP server (`mcp_servers/knowledge/`) before planning. The server searches seven documentation sets, each pinned to a release and listed with its licence in `mcp_servers/knowledge/sources.yaml`: by meaning (bge-small embeddings in pgvector) and by keywords (Postgres full-text search), merges the two rankings, and reranks the result with a small cross-encoder. Passages that score below a cut-off are dropped; if none is left, the planner works from the model alone and the terminal says the questions aren't grounded. Each key point lists the ids of the passages it came from (`S1`, `S2`...), and the terminal lists their links. `GROUNDING=off` skips all of it. Known limit: the saved plan keeps those ids, but the passages they point to are not saved, so a session read back later can't be traced to its sources. Two evals measure it (see `evals/README.md`):

```powershell
docker compose run --rm --build knowledge-tools python -m evals.retrieval  # does search find the right section? free
uv run python -m scripts.run_grounding_eval        # plan and cost only; add --run to run it (GATEWAY_PROFILE=evals)
```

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
| `core/controller/saving.py` | Saves each question and turn as it happens, and queues saves while the database is away |
| `core/interview_db.py` | The app's MCP clients for interview-db, and which agent gets which tool |
| `core/knowledge.py` | The app's client for the knowledge server: one search before planning |
| `mcp_servers/interview_db/` | The interview-db MCP server: its tools, and the contract the app shares with it |
| `mcp_servers/knowledge/` | The knowledge MCP server, its search, the docs loader, and the list of trusted sources |
| `db/` | The Postgres tables, and their Alembic migrations |
| `evals/` | Golden datasets, model comparisons and their reports (see `evals/README.md`) |
| `compose.yaml` | Services that run in Docker: gateway, Postgres, interview-db, knowledge, and test, loader and app runners |
| `deploy/litellm/` | Gateway profiles: which model serves each role |
| `deploy/interview-db/`, `deploy/knowledge/`, `deploy/app/`, `deploy/postgres/` | Dockerfiles, and the script that creates interview-db's database login (the knowledge server's read-only login is made by migration 0002) |
| `scripts/` | Small commands to run by hand |
| `tests/unit/` | Fast tests with no network |
| `tests/contract/` | Tests against the running gateway (`-m gateway`) and interview-db server (`-m interview_db`) |
| `tests/integration/` | Every database tool on a real Postgres; run in Docker |

Other folders are added by the step that first needs them.
