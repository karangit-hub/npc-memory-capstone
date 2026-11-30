# Persistent-memory NPC backend

This is the Python backend for the **Persistent Memory for LLM-Powered NPCs** capstone. It provides local NPC conversations using FastAPI, Ollama `qwen3:8b`, and SQLite. The Unity game sends messages to `POST /chat`; the backend handles replies and stores memory separately for each player/NPC pair.

The project implements selected ideas from *MemoryRepository for AI NPC*, not a full reproduction of the paper.

## Start here

- [Project setup and Unity overview](../README.md)
- [Team handoff: complete Windows setup, API contract, and memory commands](HANDOFF.md)
- [Release validation: automated and live-model results](VALIDATION.md)

For a full-featured demonstration, **follow `HANDOFF.md`** to create a fresh, isolated database and explicitly initialize summaries, memory lifecycle, and provenance. The ordinary server and browser launcher do not automatically enable every feature.

## Backend files

| Path | Purpose |
| --- | --- |
| `main.py` | FastAPI endpoints, Qwen3 request, response handling |
| `memory_store.py` | SQLite chat history, player/NPC isolation, historical keyword retrieval, atomic writes |
| `memory_prompt.py` | NPC instructions and model-facing summary labels |
| `summary_store.py` | Persistent, source-validated summaries and capacity rules |
| `summarizer.py` | Explicit Qwen3-assisted summary generation |
| `retention_policy.py` | Filters which user statements qualify as personal memory |
| `memory_lifecycle.py` | Suppression, restoration, protection, correction links, and inspection |
| `assistant_provenance.py` | Tracks which source messages were available to assistant replies |
| `reply_safety.py` | Narrow evidence and reply-consistency safeguards |
| `summary_audit.py` | Read-only audit of saved summary entries |
| `demo.py`, `web/`, `run_demo.ps1` | Local browser chat and memory inspector |
| `tests/` | Automated backend and demo regression tests |
| `requirements.txt`, `security-constraints.txt` | Pinned dependencies and security constraints |

These modules serve different purposes. In particular, `summary_audit.py` and the test files are not required for ordinary gameplay, but help inspect and verify the memory implementation.

## Installation and basic server

Use **Python 3.12**, Ollama with `qwen3:8b`, and a local virtual environment. From this `backend` directory in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
ollama list
# Run this once if the model is not present:
ollama pull qwen3:8b
.\.venv\Scripts\python.exe -B -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Ollama must already be running at `http://127.0.0.1:11434`. Do not start a second `ollama serve` if the desktop service is active.

Without configuration, the backend uses `conversation_memory.sqlite3` beside `main.py`. Set `NPC_DATABASE_PATH` to an intentional, separate location when testing. Restart with the **same path** to keep the same memory. Do not use your existing personal/demo databases for experimental schema initialization.

### API

`GET /` confirms that the backend process is running. `GET /health` reports backend status only; it does **not** verify Ollama/model readiness.

`POST /chat` accepts:

```json
{"player_id":"karan","npc_id":"Arthur","message":"Hello"}
```

A successful response has this shape (the reply varies):

```json
{"npc_id":"Arthur","reply":"Hello, traveler!"}
```

Both identifiers are exact and case-sensitive. Missing fields receive HTTP 422; Ollama transport/model problems return 502. The API has no authentication and must not be exposed to the public internet.

Unity's current local configuration targets port **8001**, not this ordinary port-8000 example. Match its `BackendConfig` to whichever backend instance is actually running. For the team integration workflow, use the [handoff](HANDOFF.md).

## How a chat uses memory

For each request:

1. The backend reads the most recent **10 individual messages** for the exact player/NPC pair from SQLite.
2. It searches **older user messages** for overlapping keywords with the question, excluding the recent window. It can also read active saved summaries if enabled. The memory reads use a consistent SQLite snapshot and finish before model generation.
3. The application sends recent dialogue, bounded historical excerpts, any enabled summary, and the current message to local Qwen3 8B.
4. After a successful response, it saves the user message and NPC reply together in one transaction. Where initialized, lifecycle and provenance metadata are published atomically with the exchange.

Assistant replies are not candidates for historical *player-fact* retrieval. A separate response-provenance filter helps keep replies exposed to inactive sources out of later context.

### Historical keyword retrieval

The retriever normalizes punctuation and case, removes a small English stopword list, and ranks older player statements by the number of distinct shared tokens (then recency). It returns up to **three excerpts**, at most **500 characters each** and **1,500 excerpt characters total**.

This is lexical retrieval, **not semantic/vector search**. It can miss synonyms or paraphrases with no shared keywords. A miss is not evidence that the player never mentioned a fact, and the NPC is instructed not to invent unsupported personal details.

### Extractive memory summaries

Summaries are generated only when a developer invokes `summarizer.py`. Qwen3 selects source-message IDs; application checks validate the source, attribution, eligibility, and content. Stored entries retain complete original player statements with source IDs and hashes, rather than new factual claims written by the model.

Active summary limits are **16 source statements**, **600 characters per entry**, and **4,000 serialized context characters**. Summary context is opt-in through `NPC_SUMMARY_CONTEXT=1`, and the summary schema must be initialized explicitly on a suitable disposable database.

The CLI and database initialization steps are documented in [HANDOFF.md](HANDOFF.md).

## Phase 3: controlled forgetting without deletion

`memory_lifecycle.py` provides non-destructive visibility controls for saved sources:

| State or flag | Meaning |
| --- | --- |
| Active | Eligible for memory context |
| Suppressed | Retained in storage but excluded from active context |
| Superseded | Earlier source replaced by a supported explicit correction |
| Protected | Separate flag that exempts a source from an optional age-based sweep |

Suppression does **not** erase historical messages. Restoring a source does not override a later correction. An age-based sweep does not run in the background.

Lifecycle tables are additive and initialized **explicitly**, not automatically on ordinary startup. Supported simple English corrections can update visibility when lifecycle is enabled; more complex changes may require clarification.

## Assistant-response provenance

`assistant_provenance.py` records the source IDs, roles, origins and hashes **available to an assistant response**. It does not prove which source caused an answer or that a source's contents are true.

When lifecycle and provenance data are present, the backend filters later assistant context exposed to inactive sources or affected assistant ancestors. Older replies without provenance are treated conservatively. In-flight generations cannot be revoked, and this is **not** guaranteed erasure of a fact.

Provenance initialization and read-only inspection are explicit developer operations, described in [HANDOFF.md](HANDOFF.md).

## Local browser demo

For a separate local browser demo on port **8001**, run:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_demo.ps1
```

Open [http://127.0.0.1:8001/demo](http://127.0.0.1:8001/demo). The interface supports chat, exact player/NPC selection, connection status and a read-only memory inspector. Clearing the **view** does not delete SQLite history.

This launcher uses a separate database and enables summary context, but **does not initialize lifecycle or provenance tables automatically**. To demonstrate all features together, follow the fresh-database setup in [HANDOFF.md](HANDOFF.md).

## Tests and release evidence

From `backend`:

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -B -m pip check
```

The release validation on **November 30, 2026** reported **188 passing automated tests**, 40 live Qwen3 chat generations, three summary generations, and 17/17 scored smoke checks. These results are documented in [VALIDATION.md](VALIDATION.md); they are **not** a full ablation study or general model-accuracy benchmark.

Tests use isolated databases and mocked model responses. The live-model validation used a separate disposable database. No new runtime tests were performed solely for this documentation cleanup.

## Known limitations

- Keyword retrieval is not semantic search and may miss paraphrases.
- Summary selection, retention, and correction handling use bounded, English-oriented rules.
- Qwen3 may hallucinate or abstain despite relevant context; home-location recall remains imperfect.
- All Unity NPCs currently receive a shared guard persona from the backend prompt, although the scene assigns different roles.
- Memory records and provenance grow with use; no background pruning or scheduled expiry is implemented.
- The API and browser inspector are for **local development**, not authenticated multiplayer or public deployment.
- Aftab's independent comparative evaluation and a standalone Unity build are separate team deliverables.

Keep the existing Python code, tests and Unity project unchanged when reorganizing documentation; use [HANDOFF.md](HANDOFF.md) for the precise setup that was validated for teammates.
