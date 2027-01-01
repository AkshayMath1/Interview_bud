# Interview Bud

A voice and coding interview agent. It finds the gap in your answer and asks a better question instead of correcting you, then scores each main question at the end.

**Status:** step 6b of 17, a text interview in the terminal. A planner writes the questions and their marking scheme, an evaluator judges each answer, and plain Python code chooses the next move. Every model call goes through an LLM gateway, evals compare models on a golden dataset (`evals/`), and every question, answer and verdict is saved in Postgres through the project's own MCP server. Step 6b plans from the candidate's own files too: a résumé, job descriptions and study documents in any of PDF, Word, HTML, Markdown, CSV, text or images, read with their tables, code and pictures ([Your own files](#your-own-files-step-6b)). Step 6a built grounding in trusted docs and measured it; it is switched off by default, for the reasons in [Grounding in trusted docs](#grounding-in-trusted-docs-step-6a-built-measured-switched-off).

## Set up

You need [uv](https://docs.astral.sh/uv/), [Ollama](https://ollama.com/) and Docker Desktop.

```powershell
uv sync                       # create .venv from uv.lock
Copy-Item .env.example .env   # then fill in the keys and passwords (the file says how)
winget install Gitleaks.Gitleaks  # finds secrets before they are committed
ollama pull qwen3.5:4b        # local development model, 3.3 GB
uv run python -m pre_commit install  # check every commit for secrets and style
docker compose up -d --build  # gateway, Postgres, migrations, interview-db, knowledge and reader
docker compose run --rm knowledge-tools  # optional: load the trusted docs (12 minutes), only for GROUNDING=docs and its evals
```

`--build` matters after any change to `db/`, `mcp_servers/` or `reader/`: without it, Docker reuses the old image, and new migrations don't run. The first build of the reader takes about 15 minutes (PyTorch, Docling's models and a browser: about 3.9 GB).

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

## Your own files (step 6b)

Put files in three folders under `uploads/` (git ignores it, and Docker images never contain it). A future web page will save uploads into the same folders.

| Folder | What | Rule |
|---|---|---|
| `uploads/resume/` | Your résumé | One counts: the newest file. A new one replaces the old. |
| `uploads/jd/` | Job descriptions | They pile up; an interview uses the newest. |
| `uploads/doc/` | Study notes, guides, code, results | They pile up; each interview searches them for the topic. |

Every folder is optional. At the start of each interview the app syncs them: it hashes each file, reads only new or changed ones, and deletes what you removed. Then the five main questions are split by what is there:

| You gave | Questions |
|---|---|
| Nothing | 5 on the topic |
| A résumé | 2 on the topic, 3 on your projects |
| A job description | 2 on the topic, 3 on skills the job needs |
| Both | 1 on the topic, 2 on your projects, 2 on skills the job needs that the résumé doesn't show |

Code checks the plan keeps to this, and asks again if not. Documents don't change the counts: their parts feed the questions where they fit, and a key point built on one cites it (D1, D2...). The cited text is saved with the question, so the record keeps it even after the file is deleted. A résumé shows what to ask, never what is correct: questions on your projects are marked on reasoning and trade-offs, not on facts only you know.

How a file is read:

1. The **reader** service (`reader/`, its own container) turns the file into blocks: text under its headings, tables (as Markdown), code (kept whole), and pictures. It uses [Docling](https://github.com/docling-project/docling) for PDF, Word, HTML, Markdown and CSV; its own code for `.txt` (Docling garbled or crashed on code in text files); RapidOCR for words inside pictures; and a headless Chromium for the diagrams in HTML pages (Docling drops `<svg>` and `<canvas>`). Pictures written into a Markdown file are taken out of it, and charts made in Word are read from their own numbers, as tables. In a PDF, a page with almost no text, or little text and a big picture, has its pictures read with OCR; other pages keep their exact text. Logos, icons and photos are skipped by Docling's picture classifier. The browser blocks every network request, so reading a page sends nothing anywhere. The work runs in a process of its own (`reader/worker.py`), replaced when it grows past 2.5 GB: a big scan can need about 3.2 GB, and if Docker runs out, that file is reported and the service stays up.
2. **Personal details out** (`core/privacy.py`): e-mail addresses, phone numbers, links and your name (`CANDIDATE_NAME` in `.env`) are replaced by code before any cloud model reads the text. Documents keep their links and phone numbers, and their pictures are described by the local model before cleaning.
3. A résumé or job description goes to the **profiler** (a model), which fills a fixed profile: projects with their tools, decisions and numbers, skills, years; or title, level and skills. Only the profile is stored, and it has no field for contact details. A document's pictures go to the **describer** (a model that can see), with their heading, caption and exact words, and are stored as descriptions. The pictures themselves stay in your folder.
4. The **knowledge server's uploads door** stores it: it cuts documents into parts of at most 350 tokens, embeds them, and searches them (meaning plus keywords, then reranked) only within your own files.

Tried on 12 real study files (a 30-page PDF brochure, four HTML guides, two Word files, Markdown, CSV, three code files): all read; of the brochure's 81 pictures the 3 with content were kept and 78 logos, icons and photos skipped, the same split as labelling them by hand; all 38 diagrams and charts in the HTML guides were captured. Reading took 3 to 74 seconds a file; describing their 41 pictures took about 7 seconds each on the local model (5 to 30), once per file. The first sync of all 12, with a résumé and a job description, took about 11 minutes, from starting the app to planning; the next interview found all 14 unchanged and went straight to planning.

```powershell
docker compose run --rm --build app python -m scripts.interview "Redis caching"   # syncs, then plans
```

## Where records live

The app never opens a database connection. It calls the **interview-db** MCP server (`mcp_servers/interview_db/`), which has two endpoints, each with its own key:

| Endpoint | Tools | Used by |
|---|---|---|
| `/controller/mcp` | `start_session`, `start_question`, `save_turn`, `end_session`, `get_session_history` | The controller's code |
| `/agent/mcp` | `get_session_history` (read-only) | Agents, through `core/interview_db.py`, each filtered to its own row |

Whose session a call is for travels in the request's `_meta`, never in a tool's arguments, so a model can't ask for someone else's. Every save carries an idempotency key, so a retry never stores a turn twice. The server logs in to Postgres as `interview_db_app`, which can read and add rows but can't delete them or change tables; Alembic migrations (`db/migrations/`) run as the tables' owner.

The candidate's files live behind the **knowledge** server's second door, `/uploads/mcp` (`mcp_servers/knowledge/`), with its own key (`UPLOADS_KEY`): `list_uploads`, `save_upload`, `delete_upload`, `get_profiles` and `search_uploads`. Code calls them, never a model. The user comes in `_meta` here too, and every query filters by it, so one user's files never reach another's interview. That door logs in as `uploads_app`, which can read and write the `uploads` and `upload_parts` tables and nothing else. Deleting a file deletes its parts with it.

## Grounding in trusted docs (step 6a): built, measured, switched off

**How it works.** With `GROUNDING=docs`, the planner's code calls `search_docs` on the **knowledge** MCP server (`mcp_servers/knowledge/`) before planning. The server searches seven documentation sets, each pinned to a release and listed with its licence in `mcp_servers/knowledge/sources.yaml`: by meaning (bge-small embeddings in pgvector) and by keywords (Postgres full-text search), merges the two rankings, and reranks the result with a small cross-encoder. Passages that score below a cut-off are dropped; if none is left, the planner works from the model alone and the terminal says the questions aren't grounded. Each key point lists the ids of the passages it came from (`S1`, `S2`...), and the terminal lists their links. Known limit: the saved plan keeps those ids, but not the passages they point to, so a session read back later can't be traced to its sources.

**It is off by default (`GROUNDING=off`), since step 6b.** The planner works from the model alone. To turn it back on, set `GROUNDING=docs` in `.env`; nothing else changes.

### Why it is off

The numbers are from `evals/reports/2026-12-27/` (`retrieval.md` and `grounding.md`).

1. **Coverage can't follow the candidate.** The topic is free text, and seven doc sets cover a handful of topics. Every new source means reading its licence, pinning a release, writing gold questions and loading it again. Topics off the list get nothing, and topics close to the list are the dangerous case (next point).
2. **One cut-off can't tell a near topic from a covered one.** It was perfect on dev (0 of 7 off-topic questions let through), but on test 1 of 3 got through: a JVM garbage-collection question matched Kubernetes garbage collection (score −0.22, cut-off −2.47). Among the planner's topics, "Redis caching" was grounded on one transformers passage about caching (−1.94). A wrong grounding is worse than none, because the plan looks sourced.
3. **Searching by the topic's name finds overview pages.** For "Python asyncio" the six passages were the free-threading page, the command-line tools, the library's index and "Extending". The plan followed them into niche questions: the passages steered the interview instead of checking it.
4. **Citations are few and loose.** Sol cited a passage for 60 of its 216 key points (28%), and the cited passage stated the point for 38 of those 60 (63%). Groq: 80 of 210 cited (38%), 30 of those 80 stated (38%). So only about 18% of Sol's key points and 14% of Groq's end with a checked source. Most of the rest were loose rather than false: "Use an asyncio.Queue to hand jobs from producers to workers" cited a passage that only says asyncio can "distribute tasks via queues".
5. **The model alone already did well.** In step 4, without passages, the judge found 100% of Sol's key points correct (90% for Groq, 74% for Gemini). That is only 2 or 3 plans per model, but it gives no sign that Sol needed the docs for topics like these.
6. **It costs a whole service.** A 1.9 GB image with two models, a 12-minute load, 0.75 to 1.3 s per search for the reranker on this laptop's CPU, about 29 MB in Postgres, and one more key and database login. Passages also make the planner's message two to three times longer: Sol's grounded requests were 1,366 to 2,611 input tokens, against about 850 without passages in step 4. That counts against Groq's free limit of 8,000 tokens a minute. Groq failed 1 of 8 grounded plans with broken JSON on all 4 tries; it fails that way without passages too, so that alone proves nothing.

### What the measurement itself can't show

- **The samples are small:** 50 retrieval questions, 8 topics, one plan per topic and model. Read every percentage as rough.
- **The labels were written by the person who built the search, and nobody has reviewed them** (`reviewed: false` throughout).
- **One judge, from OpenAI,** checked plans from an OpenAI planner among others, after agreeing with only 20 labelled pairs.
- **"Supported" means the cited passage states the point, not that the point is true.** A true point with a loose citation counts as unsupported.
- **No run compared plans with and without passages,** by choice. So this doesn't show that grounding makes plans better or worse; only that its citations are thin and its retrieval misfires on near topics.
- **Gemini wasn't measured:** Google returned errors all day.
- **The cut-off rests on 35 dev questions with 7 off-topic ones.** One different off-topic question could move it.

### When it would be worth turning on

For a narrow, fixed domain whose documents you own or may use, such as a company's internal docs or a certification syllabus. Coverage is then known, so the topic can be routed to its source instead of trusting one threshold. Search with real questions rather than the topic's name (the retrieval eval's questions found the right section in the top 5 every time). And save the cited passages with the plan, so a session stays traceable.

### What stays

The code, the tables, the loaded docs and both evals. Two evals measure it (see `evals/README.md`); they call the knowledge server directly, so they work with grounding off:

```powershell
docker compose run --rm --build knowledge-tools python -m evals.retrieval  # does search find the right section? free
uv run python -m scripts.run_grounding_eval        # plan and cost only; add --run to run it (GATEWAY_PROFILE=evals)
```

The knowledge server keeps running: step 6b reuses its chunking, embedding and search for the candidate's own uploads.

## How a turn works

1. The **evaluator** checks the answer against the question's key points. Each point it claims needs a quote from the answer, and code checks that the quote is really there.
2. The **controller** (`core/controller/`, no model calls) picks the next move from a fixed table: probe, deepen, make it concrete, counterexample, scaffold, clarify or move on. It also owns the 30-minute clock and the limit of three follow-ups.
3. The **interviewer** gets only the move and at most one target point, never the whole marking scheme.
4. The **leak guard** checks the question before it is shown. If it gives the answer away, asks two things or runs past 60 words, it is rewritten once, then replaced by the main question, asked again.

## Models, roles and the gateway

The app never names a model. Each agent asks the gateway for a role: `planner`, `evaluator`, `interviewer`, `judge`, `curator`, or, from step 6b, `profiler` (reads a résumé or job description) and `describer` (describes a picture; the local model in every profile, so pictures stay on your computer). A profile in `deploy/litellm/` maps each role to a model, with a timeout, a daily budget for paid models, and a fallback to the local model.

| Profile | Roles run on |
|---|---|
| `dev` (default) | Local Ollama, except the judge, which uses OpenAI and falls back to Ollama |
| `groq` | Open models on Groq (free tier, needs `GROQ_API_KEY`), falling back to Ollama. From step 6b, the profiler and the planner use OpenAI's luna (needs `OPENAI_API_KEY`): Groq broke on every résumé in the profiler eval (`evals/README.md`), and on 10 of 11 plans that had a résumé or job profile in them |
| `openai` | OpenAI, one model per role, falling back to Ollama |

To switch, set `GATEWAY_PROFILE` in `.env` and run `docker compose up -d gateway` again. Provider keys such as `OPENAI_API_KEY` and `GROQ_API_KEY` are read only by the gateway container, never by the app.

## Layout

| Path | Purpose |
|---|---|
| `core/settings.py` | All settings, typed and checked at startup |
| `core/models.py` | Creates the model for a role, which calls the gateway |
| `core/tracing.py` | Sends traces to Langfuse |
| `core/agents/` | The AI agents: planner, evaluator, interviewer, profiler, describer |
| `core/prompts/` | Their instructions, one file per version |
| `core/schemas/` | The shapes agents must return: `InterviewPlan`, `TurnVerdict`, `ResumeProfile`, `JobProfile` |
| `core/controller/` | Next-move rules, the clock, progress on each question. No model calls |
| `core/guardrails/` | The leak guard |
| `core/session.py` | One interview, turn by turn: evaluate, decide, ask, check |
| `core/controller/saving.py` | Saves each question and turn as it happens, and queues saves while the database is away |
| `core/interview_db.py` | The app's MCP clients for interview-db, and which agent gets which tool |
| `core/knowledge.py` | The app's client for the knowledge server: one search before planning |
| `core/uploads.py` | The candidate's folders: sync with the database, read, profile, describe, and what the planner gets |
| `core/privacy.py` | Removes contact details and the candidate's name before a model reads a file |
| `reader/` | The reader service: one file in, blocks out (Docling, RapidOCR, a headless browser) |
| `mcp_servers/interview_db/` | The interview-db MCP server: its tools, and the contract the app shares with it |
| `mcp_servers/knowledge/` | The knowledge MCP server, with two doors: search over the trusted docs (and their loader and list of sources), and the candidate's uploads (`uploads.py`) |
| `db/` | The Postgres tables, and their Alembic migrations |
| `evals/` | Golden datasets, model comparisons and their reports (see `evals/README.md`) |
| `compose.yaml` | Services that run in Docker: gateway, Postgres, interview-db, knowledge, reader, and test, loader and app runners |
| `deploy/litellm/` | Gateway profiles: which model serves each role |
| `deploy/interview-db/`, `deploy/knowledge/`, `deploy/reader/`, `deploy/app/`, `deploy/postgres/` | Dockerfiles, the reader's pinned packages, and the script that creates interview-db's database login (the knowledge server's two logins are made by migrations 0002 and 0003) |
| `scripts/` | Small commands to run by hand |
| `tests/unit/` | Fast tests with no network |
| `tests/contract/` | Tests against the running gateway (`-m gateway`) and interview-db server (`-m interview_db`) |
| `tests/integration/` | Every database tool on a real Postgres; run in Docker |

Other folders are added by the step that first needs them.
