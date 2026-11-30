# LLM-Powered NPCs with Persistent Memory

A capstone prototype for NPC conversations with persistent player-provided facts. Python and FastAPI serve a local chat API and a buildless browser interface. Ollama runs `qwen3:8b` locally; SQLite stores conversations and explicitly generated memory summaries. No API key or hosted model service is required.

For Rajan's Unity integration and Aftab's evaluation, start with the concise
[backend handoff](backend/HANDOFF.md). It includes a fresh database setup with
summary context, controlled forgetting, corrections and assistant provenance,
the exact API contract, and restart commands. See [release validation](backend/VALIDATION.md)
for the November 30, 2026 checks. The implementation uses selected mechanisms
inspired by MemoryRepository; it does not reproduce the full research system.
The [repository quality audit](QUALITY_AUDIT.md) records final cleanup and Unity
issues requiring team review before a standalone game build.


## Architecture and implementation status

For each chat request, the backend reads the exact player/NPC pair's latest 10 messages, relevant older user excerpts, and optional saved summaries from one SQLite snapshot. It closes the read transaction before calling Ollama, applies narrow source-based reply safeguards, and saves both sides of the successful exchange atomically.


| Component | Implementation |
| --- | --- |
| backend/main.py | FastAPI /, /health, /chat; unchanged chat JSON format |
| backend/memory_store.py | Persistent history, isolation, historical keyword retrieval, consistent context reads |
| backend/summary_store.py, summarizer.py | Versioned, source-validated extractive summaries; explicit developer CLI |
| backend/memory_lifecycle.py | Opt-in suppression, restoration, protection and explicit correction links; no deletion |
| backend/assistant_provenance.py | Opt-in available-context records and filtering through assistant ancestors; no truth verification |
| backend/retention_policy.py, reply_safety.py | Personal-fact eligibility, bounded attributed overviews, narrow conflict safeguards |
| backend/demo.py, web/, run_demo.ps1 | Opt-in localhost browser demo and read-only memory inspector |
| backend/summary_audit.py | Read-only eligibility audit; no repair/delete mode |
| backend/tests/ | Automated tests with disposable databases and mocked model responses |

Historical retrieval, explicit summaries, controlled forgetting, explicit corrections, assistant provenance, and the browser prototype are implemented. Summary context is enabled by configuration; lifecycle and provenance require explicit schema initialization on a disposable database. Ordinary startup preserves legacy behavior. The Unity village client previously completed a local `/chat` round trip; this backend release does not rerun Unity Editor or change Unity/evaluation code. Persistent memory remains the backend's responsibility. Aftab's independent evaluation remains outstanding. See the [backend lifecycle guide](backend/README.md#phase-3-controlled-forgetting-without-deletion) for details. Semantic/vector retrieval is not implemented.


## Software requirements

- Python **3.12** (validated with 3.12.10), including `venv` and SQLite support.
- Git, Ollama, the `qwen3:8b` model, and a modern browser such as Chrome.
- Windows PowerShell for the supplied demo launcher. The Python backend can also be launched directly with Uvicorn.
- Enough local memory/disk for Qwen3 8B; the model download is several GB and generation speed depends on your hardware. Tests do not require the model.

The five direct Python dependencies are pinned in `backend/requirements.txt`. SQLite, the test runner, and the frontend need no additional packages or Node build step.


## Install and start Ollama

Install Ollama from [ollama.com](https://ollama.com/). Then use PowerShell:


```
ollama list
# If qwen3:8b is absent, download it explicitly:
ollama pull qwen3:8b
```

Check `http://127.0.0.1:11434/api/version`. If Ollama is not already serving, run `ollama serve` in a separate terminal and leave it running. Do not start a second server when the Ollama desktop service is already available.


## Install the backend

From the directory in which you want the checkout:


```
git clone https://github.com/karangit-hub/npc-memory-capstone.git
Set-Location .\npc-memory-capstone\backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\requirements.txt
```

For an ordinary backend instance, from `backend`:


```
.\.venv\Scripts\python.exe -B -m uvicorn main:app --host 127.0.0.1 --port 8000
```

This uses or creates `backend/conversation_memory.sqlite3` unless `NPC_DATABASE_PATH` is explicitly set. It preserves existing messages. Summary context and demo routes default to off. For safe personal testing, use the separate demo database below rather than an existing conversation database.

`POST /chat` accepts `{"player_id":"karan","npc_id":"Arthur","message":"Hello"}` and returns `{"npc_id":"Arthur","reply":"..."}`. IDs are case-sensitive.


## Run the isolated browser demo

From `backend`, with Ollama running:


```
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_demo.ps1
Start-Process "http://127.0.0.1:8001/demo"
```

The URL is **[http://127.0.0.1:8001/demo](http://127.0.0.1:8001/demo)**. Run `Start-Process` in another terminal while the launcher is running. The launcher binds only to loopback, enables summary context, and creates/reuses `npc-memory-browser-demo/demo.sqlite3` beside the checkout. It never resets history or migrates the original database. An explicit alternative is `-DatabasePath "C:\path\to\demo.sqlite3" -Port 8002`.

Select Karan, Rajan, or a custom player and Arthur or another NPC ID. Use Send or Enter; Shift+Enter adds a newline. Clear view only clears the displayed bubbles. The connection indicator reports backend/Ollama availability.

Open **Memory inspector** and refresh the preview to see actual recent message IDs, keyword excerpts, persisted summary entries, source IDs, eligibility decisions, and effective summary context. This previews the next request using the draft; it is not a trace of the previous model call. The inspector is read-only and provides no database-reset or summary-generation API.


## Historical retrieval and explicit summary generation

Older user messages remain in SQLite after leaving the recent 10-message window. Keyword retrieval ranks shared normalized, non-stopword tokens and returns at most three excerpts, with a 1,500-character total excerpt budget. It requires shared words and does not implement semantic search.

To test summaries, tell Arthur personal facts, then have at least six unrelated exchanges after the last fact. In another PowerShell terminal, from `backend`:


```
$demoDb = Join-Path (Split-Path (Get-Location).Path -Parent) '..\npc-memory-browser-demo\demo.sqlite3'
.\.venv\Scripts\python.exe -B .\summarizer.py --db $demoDb --player-id karan --npc-id Arthur
```

Use the exact custom path instead if you supplied `-DatabasePath`. Repeat until the result is `status: noop`, then refresh the inspector and ask about the facts. Generation is **explicit only**; ordinary chat never creates summaries. The CLI adds summary tables only to an existing disposable database and refuses the original database path. Stored statements are complete user messages with source IDs and hashes, not invented model paraphrases. Application rules reject general questions such as the blacksmith question even if the model labels them personal memories.

Stop the backend with Ctrl+C. Restart the same launcher and reuse the same database to verify persistence; switch players to verify isolation. Stop Ollama with Ctrl+C only if you started that separate process yourself.


## Run automated validation

From `backend`:


```
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -B -m pip check
```

Tests use temporary SQLite databases and mocked Ollama responses. They cover persistence, isolation, retrieval, source validation, summary publication, concurrent reads, attribution, API compatibility, and browser routes. A passing suite is not a guarantee of live-model answer accuracy.


## Known limitations and data safety

- Qwen3 sometimes abstains even when a supporting home-location fact is in summary context. This remains unresolved. Source-based overview safeguards do not repair every specific-fact answer.
- Keyword retrieval misses synonyms and some paraphrases. Personal-fact eligibility uses conservative English grammar rules, with false negatives and possible misinterpretations of complex language.
- Speaker/conflict safeguards cover bounded overviews, exact copied user statements, and simple conflicting claims. Complex paraphrases, conflicts, hallucination, and prompt injection remain model-behavior limitations.
- The backend currently gives every NPC a village-guard persona. Unity character roles do not customize the model prompt.
- Active summaries contain at most 16 complete personal source messages, 600 characters each, and 4,000 serialized context characters. Inactive entries remain archived and do not consume active capacity. Restoration checks both active limits atomically and never evicts data. Ignored sources are not automatically replayed. No background expiry runs.
- Local demo routes are development tools, not production authentication. Player IDs scope data but are not authenticated identities. Keep the server on `127.0.0.1`; this is not a public multiplayer service.
- Databases, logs, environments, secrets, and local reports are excluded from Git. Existing invalid summary rows are filtered and auditable; they are not physically repaired or deleted automatically.

See the backend guide for algorithms, configuration, schema, test coverage and read-only summary audit commands. Previously misclassified summary entries remain stored and are filtered from personal summary context.

## Unity game environment and FastAPI integration

The Unity front end and the existing FastAPI backend are connected. In the local integration, Unity sent a player message to FastAPI and displayed the NPC's response successfully. Unity handles the game world, movement, interaction, and dialogue display; FastAPI, SQLite, and Ollama continue to handle NPC replies and persistent memory.

### What the Unity scene contains

The village scene includes Arthur's home, the Lantern Inn, a blacksmith workshop, paths and a square, a fountain, benches, trees, porches, a forge, an anvil, a notice board, and an inn table. Its editor builder creates persistent materials under `Assets/Materials`, chooses a shader compatible with the active Built-in or URP renderer, and sets a procedural sky, ambient color gradient, and directional lighting.

The scene also includes a third-person player controller, orbit camera, dialogue panel, interaction prompt, inspectable objects, and overhead NPC name labels. Use **WASD** to move, point at a nearby NPC and press **E** or left-click to talk, press **E** near a prop to inspect, hold right mouse and drag to orbit the camera, and press **Escape** to close dialogue.

| Character | Stable `npc_id` | Role |
| --- | --- | --- |
| Arthur | `Arthur` | Village elder |
| Mira the Smith | `Blacksmith` | Blacksmith |
| Tomas | `TavernKeeper` | Innkeeper |
| Lena | `VillageGuard` | Guard |

NPCs wander locally and pause between walks. The NPC being spoken to stops while the dialogue panel is open, including while it waits for the backend response, then resumes when the panel closes. The supplied figures are 3D humanoid blockout meshes built from Unity primitives; they do not include rigged human models or animation clips.

### Start from GitHub and open the Unity project

The repository includes a Unity project at `unity/NPCMemoryVillage` and a `unity/NPCMemoryVillage-UnityProject.zip` archive. It was created with **Unity 6000.3.27f2**. Install that editor version when possible, extract the archive if needed, then in Unity Hub choose **Add/Open project** and select the `NPCMemoryVillage` folder. Do not select the `Assets` folder itself. The archive was excluded from the source audit; its contents were not compared with the project directory.

The project already includes `Assets`, `Packages`, `ProjectSettings`, the generated `Assets/Scenes/Village.unity` scene, and a configured `Assets/Config/BackendConfig.asset`. No Unity project creation, Assets-folder merge, or manual BackendConfig assignment is required for the supplied project. See Unity's [create-a-project guide](https://docs.unity3d.com/Manual/create-first-project.html) if you are importing the Assets package into a different project.

Wait for Unity to import and compile. The controller scripts use the legacy Input Manager API. In **Edit → Project Settings → Player → Active Input Handling**, select **Both** or **Input Manager (Old)**, then restart Unity if it requests it. See Unity's [input handling guide](https://docs.unity3d.com/Manual/UIE-Runtime-Event-System.html).

Open `Assets/Scenes/Village.unity` and press **Play**. If you are importing only the Assets package into a newly created **3D (URP)** project, preserve all `.meta` files, then choose **NPC Memory → Build Demo Village** only when you need to regenerate the scene and materials.

Before making a standalone build, Rajan should update the scene list in Unity's
Build Profiles. The checked-in `EditorBuildSettings.asset` still references the
missing `Assets/Scenes/SampleScene.unity`; it needs to select `Village.unity`.
The audit leaves teammate-owned Unity files unchanged.

### Connect the scene to FastAPI

The supplied scene already assigns `Assets/Config/BackendConfig.asset` to **NPC Backend Client**. Its defaults target the isolated browser-demo API on port 8001:

The documented API request is `POST /chat` with `{"player_id":"karan","npc_id":"Arthur","message":"Hello"}`; the API returns `{"npc_id":"Arthur","reply":"..."}`.

| `BackendConfig` field | Value |
| --- | --- |
| `baseUrl` | `http://127.0.0.1:8001` |
| `chatPath` | `/chat` |
| `playerIdField` | `player_id` |
| `npcIdField` | `npc_id` |
| `messageField` | `message` |
| `replyField` | `reply` |
| `playerId` | `karan` for the prior Karan/Arthur test |

These settings must match the request schema in FastAPI `/docs`. The Unity client has a reply-field fallback, but setting `replyField` to `reply` matches the documented response directly.

At Play, the startup screen is prefilled with the last player ID used on this computer or the `BackendConfig` value. Click the field, enter the desired ID, and choose **Enter Village**. The chosen ID is sent with every chat request and saved locally for the next run. The FastAPI server can stay stopped until you want backend replies.

### Start Ollama and FastAPI

1. Start Ollama and confirm the `qwen3:8b` model is installed with `ollama list`. If it is missing, run `ollama pull qwen3:8b`. Ensure the service is available at `http://127.0.0.1:11434`.
2. Start the backend in a separate terminal. On Windows, from the repository's `backend` directory, run the demo launcher and leave it running:

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_demo.ps1
   ```

   This starts the isolated demo API at port 8001 and uses `npc-memory-browser-demo/demo.sqlite3`. Confirm it is available at `http://127.0.0.1:8001/docs`.
3. On macOS or Linux, the repository's direct Uvicorn option can be used from `backend` if the Windows-only demo launcher is unavailable:

   ```bash
   python3.12 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   python -m uvicorn main:app --host 127.0.0.1 --port 8000
   ```

   For this direct launch, set Unity's `baseUrl` to `http://127.0.0.1:8000`. It uses the regular configured backend database (by default `backend/conversation_memory.sqlite3`); it is separate from the isolated browser-demo database on port 8001, and summary context may be disabled. Use the same API/database where the memories to test were recorded.
4. Keep Unity and the backend on the same computer when using `127.0.0.1`. Press **Play**, enter `karan`, approach Arthur, and send a message. The Unity chat panel displays FastAPI's returned reply. The backend's SQLite memory persists independently of Unity sessions.

### Test player and NPC memory scopes

To reuse Karan's earlier test, connect Unity to the same backend database and enter the exact case-sensitive player ID `karan`; talk to Arthur, whose `npc_id` is `Arthur`. Unity sends both IDs with every request. The backend scopes the conversation by the player/NPC pair. A different player ID selects a separate memory scope. Mira, Tomas, and Lena use separate NPC IDs and therefore separate histories; facts told to Arthur are not automatically shared with them. IDs are memory keys, not authentication, and Unity does not infer them from a real-world name or sign-in.

The local Unity-to-FastAPI chat round trip has been completed successfully: a message sent in Unity received and displayed an NPC response from FastAPI. The backend's persistence and player-isolation tests are documented above. To verify a particular memory in Unity, use the same backend database, player ID, and NPC ID that contain that memory, then ask the NPC about it after reopening the conversation.
