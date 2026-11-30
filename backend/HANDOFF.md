# Backend handoff for Rajan and Aftab

This is a local university prototype using FastAPI, SQLite and Ollama `qwen3:8b`.
It implements selected memory mechanisms inspired by MemoryRepository, not the
full research architecture. Unity and evaluation code are unchanged by this release.

## Install on Windows

Use Python 3.12 (validated with 3.12.10), Git and Ollama. From the repository root:

```powershell
Set-Location .\backend
# Create the environment only if it does not already exist.
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\requirements.txt
.\.venv\Scripts\python.exe -m pip check
ollama list
```

`requirements.txt` includes `security-constraints.txt`; keep both files together.
Do not upgrade the validated environment. If Qwen3 is absent on a new machine,
install Ollama from <https://ollama.com/> and run `ollama pull qwen3:8b` once.
If the desktop service is not running, use `ollama serve` in another terminal.
Check `http://127.0.0.1:11434/api/version`; do not start a second Ollama server.

## Start a fresh integration database with all memory features

Run from `backend`. These commands create a unique database and do not select
the original or existing browser-demo database. Keep the printed path to reuse
the same memories after restarting. Do not repeat the unique-path assignment
when you mean to reopen an existing session.

```powershell
New-Item -ItemType Directory -Path .\demo-data -Force | Out-Null
$env:NPC_DATABASE_PATH = Join-Path (Get-Location).Path ('demo-data\team-' + [guid]::NewGuid().ToString('N') + '.sqlite3')
$env:NPC_SUMMARY_CONTEXT = '1'
$env:NPC_DEMO_ENABLED = '1'
$env:NPC_DATABASE_PATH
.\.venv\Scripts\python.exe -B -c "import os; from memory_store import init_db; from summary_store import init_summary_schema; p=os.environ['NPC_DATABASE_PATH']; init_db(p); init_summary_schema(p)"
.\.venv\Scripts\python.exe -B .\memory_lifecycle.py --db $env:NPC_DATABASE_PATH --player-id karan --npc-id Arthur init
.\.venv\Scripts\python.exe -B .\assistant_provenance.py --db $env:NPC_DATABASE_PATH --player-id karan --npc-id Arthur init
.\.venv\Scripts\python.exe -B -m uvicorn main:app --host 127.0.0.1 --port 8001 --no-proxy-headers
```

Base URL: **http://127.0.0.1:8001**. API docs: `/docs`. Browser demo: `/demo`.
Leave that terminal running. The ordinary backend without these flags defaults
to port 8000 when launched with `--port 8000`, uses
`backend/conversation_memory.sqlite3`, and does not enable summaries or the demo.
Lifecycle/provenance tables require explicit initialization, never automatic
startup migration. Once their tables exist, new chat exchanges for all pairs
receive lifecycle/provenance records; old assistant replies remain legacy/unknown.
The lifecycle/provenance CLIs refuse the protected original and known old demo DB.

For the existing browser demo alone, `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_demo.ps1`
uses the separate existing `npc-memory-browser-demo/demo.sqlite3` on port 8001.
It enables summary context but does not initialize lifecycle/provenance tables.
Use the fresh workflow above for evaluating all features together.

## Unity API contract

Send `POST http://127.0.0.1:8001/chat` with `Content-Type: application/json`:

```json
{"player_id":"karan","npc_id":"Arthur","message":"Hello"}
```

Success is HTTP 200 with exactly these fields (reply text varies):

```json
{"npc_id":"Arthur","reply":"Welcome, traveler!"}
```

All three request fields are strings and required. Missing/invalid fields return
422. Ollama transport/model errors or a missing reply return 502. Detected invalid
summary, lifecycle or provenance metadata returns 503. Failed requests do not
publish a partial exchange. `/health` returns `{"status":"healthy"}` for the
backend only; check `/demo/api/status` for Ollama and installed-model availability.
`/` returns `{"message":"NPC Memory Backend is running!"}`.

PowerShell smoke request, in a second terminal:

```powershell
$body = @{player_id='karan'; npc_id='Arthur'; message='Hello'} | ConvertTo-Json
Invoke-RestMethod -Uri 'http://127.0.0.1:8001/chat' -Method Post -ContentType 'application/json' -Body $body
```

On the same computer, Unity's `BackendConfig` uses `baseUrl=http://127.0.0.1:8001`,
`chatPath=/chat`, fields `player_id`, `npc_id`, `message`, and `replyField=reply`.
These match the existing client. Send one request at a time and wait for its
reply before switching NPCs: the current Unity dialogue panel does not guard
against overlapping requests or stale callbacks. Before making a standalone Unity build, Rajan should also correct the Build Settings
scene reference from missing `Assets/Scenes/SampleScene.unity` to the included
`Assets/Scenes/Village.unity` and verify the build.
Generation can be slow on a cold model. The existing Unity timeout is 120 seconds.
Unity Editor gameplay was not rerun during this backend release validation.

IDs are exact, case-sensitive memory keys, not authentication. `karan` and `Karan`
are different players; `Arthur` and `arthur` are different NPCs. Reuse the same
database and both IDs for recall. NPC IDs in the existing village include
`Arthur`, `Blacksmith`, `TavernKeeper`, and `VillageGuard`.

## Browser demo and summaries

Open `/demo`, select the exact player/NPC pair, and send messages. Memory inspector
previews the next request's active recent history, older keyword matches, saved
summary, lifecycle state and recent assistant provenance. It can inspect archived
text. Clear view clears bubbles only. The demo has no memory mutation HTTP routes.

Tell Arthur `My favorite weapon is a silver spear.`, then ask about the weapon.
After six unrelated exchanges, ask again to exercise historical keyword recall.
Only the latest ten individual messages form the recent window; all stored
messages remain in SQLite. Keyword search needs shared words.

In another terminal, from `backend`, set the exact database path printed earlier:

```powershell
$env:NPC_DATABASE_PATH = 'C:\replace-with-the-printed-path\team-session.sqlite3'
.\.venv\Scripts\python.exe -B .\summarizer.py --db $env:NPC_DATABASE_PATH --player-id karan --npc-id Arthur
```

Repeat until `status` is `noop` to process all eligible batches. Summaries are
explicit only, persist across restarts, and contain complete user statements
selected by Qwen3 and validated by application rules. They do not contain
assistant claims. Chat does not automatically create summaries.

## Lifecycle commands

Use the inspector or `inspect` below to identify an **original user message ID**;
replace `123` with that ID. All commands target the same disposable database.

```powershell
.\.venv\Scripts\python.exe -B .\memory_lifecycle.py --db $env:NPC_DATABASE_PATH --player-id karan --npc-id Arthur inspect
.\.venv\Scripts\python.exe -B .\memory_lifecycle.py --db $env:NPC_DATABASE_PATH --player-id karan --npc-id Arthur suppress --source-id 123
.\.venv\Scripts\python.exe -B .\memory_lifecycle.py --db $env:NPC_DATABASE_PATH --player-id karan --npc-id Arthur restore --source-id 123
.\.venv\Scripts\python.exe -B .\memory_lifecycle.py --db $env:NPC_DATABASE_PATH --player-id karan --npc-id Arthur protect --source-id 123
.\.venv\Scripts\python.exe -B .\assistant_provenance.py --db $env:NPC_DATABASE_PATH --player-id karan --npc-id Arthur inspect
```

`unprotect` removes protection. Protection prevents optional expiry, not deliberate
suppression. `expire --older-than-days 30 --source-id 123` considers only explicitly
reviewed, enrolled, non-personal, unprotected sources; age means enrollment age.
No background expiry runs. Suppression filters context without deleting storage.
Restoration preserves supersession and can fail atomically if summary capacity
would be exceeded. Read-only inspection can still show hidden text.

Send `Actually, my favorite weapon is a bronze axe.` through `/chat` for an
explicit correction. Supported simple `My ... is/are ...` claims supersede older
conflicting claims when lifecycle is enabled. Without an explicit correction,
conflicting claims remain uncertain. The advanced `supersede` command requires
`--source-id OLD --replacement-id NEW`, where NEW is a later matching correction.

Stop with Ctrl+C. To restart, set the same database path and the two feature flags,
then rerun the Uvicorn command. All messages, summaries and metadata persist.

## Tests and release evidence

From `backend`:

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -B -m pip check
git diff --check
```

Automated tests use disposable databases and mocked model responses. See
[VALIDATION.md](VALIDATION.md) for this release's separate live endpoint/model
results, including any failures. Aftab should use a new database and record exact
IDs, prompts, raw answers and application answers for independent evaluation.

## A different machine

Keep FastAPI and Ollama bound to loopback on the backend computer. If authenticated
SSH access over a trusted private network is already configured, the client
computer can run the following, substituting the account and private address:

```powershell
ssh -N -L 18001:127.0.0.1:8001 windows-user@PRIVATE_BACKEND_IP
```

Keep the tunnel open and set that computer's Unity base URL to
`http://127.0.0.1:18001`. The connection is authenticated by SSH; `/chat` itself
has no authentication. Do not publish ports 8000, 8001 or 11434, forward them on
a public router, or bind the unauthenticated API to a public interface. SSH server
installation, account access and firewall changes are outside this handoff and
were not performed or tested here. The browser inspector is intended for local use.

## Limits

- Keyword retrieval misses synonyms. No embeddings, vector search, additional
  model, automatic summarization or full MemoryRepository implementation exists.
- Qwen3 can hallucinate, abstain despite evidence or follow complex injected
  instructions. English eligibility/correction rules and reply guards are narrow.
- Summaries have 16 active source messages, 600 characters per entry and a
  4,000-character context budget. Capacity errors preserve stored data.
- Provenance records available context, not verified truth or causal support.
  Conservative filtering follows assistant ancestors; legacy replies lack these
  records. This is not guaranteed erasure of facts, paraphrases or in-flight replies.
- `/health` does not prove model readiness. There is no production authentication,
  public multiplayer access control, background cleanup or bounded archive growth.
