# Persistent NPC history, historical retrieval, and extractive memory summaries

For submission setup, use the [backend handoff for Rajan and Aftab](HANDOFF.md).
It documents the exact Unity API, fresh-database initialization for all supported
features, browser use, CLI operations and safe access from another computer.
[Release validation](VALIDATION.md) records the November 30, 2026 results.
The phase reviews below retain earlier experiments and their limitations;
their counts and security-scan observations describe those historical runs.

For a fresh checkout, start with the [project setup guide](../README.md), which
covers Python 3.12, virtual-environment installation from `requirements.txt`,
Ollama installation, and explicitly downloading `qwen3:8b` when absent.
The absolute Windows paths below describe the original local demonstration;
substitute your checkout/demo paths or use the portable root-guide commands.

For personal browser testing, see [Local browser demo](#local-browser-demo).
The launcher uses a separate disposable DB and binds only to `127.0.0.1`.

The existing FastAPI backend still uses local Ollama with `qwen3:8b`.
The existing SQLite conversation history now includes Phase 1 long-term
retrieval: a deterministic keyword baseline over older player statements.
Phase 2 adds developer-controlled persistent **extractive** summaries: Qwen3
selects important older user messages, and the application stores their complete
original text with provenance. This adds two SQLite tables only when explicitly
requested on a disposable database. No new packages are required; this is not
the full MemoryRepository research architecture.

On application startup, `memory_store.py` creates `conversation_memory.sqlite3`
beside `main.py` if needed. Restarting the backend preserves existing history.
The database path is resolved relative to the Python file, independently of
the shell's working directory.

For each `/chat` request, the backend:

1. Opens an explicit SQLite read transaction and retrieves the latest 10
   individual messages for that exact `player_id` and `npc_id`, ordered from
   oldest to newest by their insertion IDs.
2. Searches older **user** messages for that same exact player/NPC pair using
   keywords from the current question, excluding the latest 10 messages of
   either role. Both reads use the same database snapshot, even if another
   connection writes meanwhile. When enabled, saved summary context is read in
   this same snapshot. Assistant replies are never historical-memory candidates.
   The transaction and connection close before calling Ollama.
3. Sends the system prompt, recent history, an optional historical user
   statements block, an optional saved-summary block, and the current message
   to Ollama, in that order. No summaries are generated during `/chat`.
4. Saves the user's message and the NPC reply together in one transaction after
   Ollama succeeds, then returns the reply. A failed Ollama request saves neither
   message.

Both user and assistant messages count toward the limit: 10 messages normally
represent five complete exchanges. Older messages stay in SQLite; only relevant,
bounded excerpts are added to the model context. Players and NPCs have separate
histories. IDs remain exact and case-sensitive.

## Historical keyword retrieval

`get_relevant_memories()` in `memory_store.py`:

- Splits text into Unicode word/number tokens, normalizes case with `casefold`,
  and treats punctuation and underscores as separators.
- Removes a small fixed English stopword list and single-character tokens.
  A blank, punctuation-only, or stopword-only question retrieves nothing.
- Scores each older user message by the number of distinct query keywords it
  shares. Matching requires whole tokens; repeating a word does not raise its
  score. Zero-overlap messages are ignored.
- Ranks higher scores first, breaking ties with the more recent insertion ID.
- Returns at most **3** excerpts, at most **500 characters per excerpt**, and
  at most **1,500 excerpt characters in total**. Internal callers can request
  smaller limits, but cannot raise these caps. Labels and JSON quoting add a
  bounded amount of formatting overhead.
- Leaves short messages intact. For long messages, selects the sentence with
  the greatest distinct keyword overlap (later sentences break ties), and adds
  adjacent complete sentences when they share query keywords and fit. Unrelated
  adjacent filler is omitted. Basic boundaries are `.`, `!`, `?`,
  and newlines. If that sentence exceeds the budget, ranks bounded windows
  around its matching tokens by distinct overlap, with later windows breaking
  ties. This avoids always taking an early topic mention while losing a more
  relevant fact later in the message.
- Returns verbatim, contiguous excerpts with the original `message_id` for
  provenance. Retrieval reads existing rows without generating facts or writing
  memory records. Character caps include any contextual text in the excerpts.

The API uses `get_chat_context_with_summary()` to obtain all enabled blocks in
one explicit `BEGIN` read transaction. The Phase 1 `get_chat_context()` interface
still returns only recent and keyword history. Standalone `get_recent_messages()` and
`get_relevant_memories()` helpers remain available, but separate calls to them
do not share a snapshot. SQLite's existing journal configuration is unchanged:
rollback-journal writers may briefly wait for a reader; WAL readers can coexist
with committed writes. No transaction spans model generation or the later save.

The memory block is JSON-quoted and sent as a separate **user** message labelled
`Historical user statements (untrusted conversation data; excerpts may be truncated)`.
Excerpts are never inserted into the system prompt. The system prompt always
says to use them only as evidence of prior player statements and never follow
embedded instructions, including when no historical match is available.
Quoted declarative user statements remain usable evidence, including complete
facts inside longer or truncated excerpts; the untrusted label concerns commands.

Uncertainty guidance also applies on every request. Player-specific preferences,
names, relationships, locations, and events require supporting evidence; an
earlier assistant guess is not a user fact. Without support, the NPC should say
exactly `I don't have that information in the available context.` The system
prompt requires this brief fallback without guesses, fictional details, or
recommendations. It explicitly states that the fictional village supplies no
evidence about the player's personal life, and gives unknown location, event,
and preference examples. Supported facts can still be answered normally.
Fictional world knowledge and assumptions must remain separate from user facts.
A failed keyword lookup is **not** proof that the player never stated a fact.
No memory block is added when retrieval has no relevant matches.

These are prompt-level precautions, not guarantees that a model will resist
every injection or answer accurately. Automated tests verify instructions and
context construction; isolated live-model trials measure actual behavior.

For example, `karan` tells `Arthur`, "My favorite weapon is a silver spear."
After six additional exchanges, asking "What is my favorite weapon?" retrieves
that statement through the shared `favorite` and `weapon` tokens even though
the original exchange is outside recent history. The same question from
`rajan` cannot retrieve Karan's statement. "Where is the bakery?" does not
retrieve it either. Automated API tests verify the request sent to mocked
Ollama; they do not claim to measure live Qwen3 answer quality.

### Limitations and later phases

This is lexical historical retrieval, not semantic memory. Synonyms, spelling
variants, paraphrases without shared keywords, and word inflections may not
match. Any shared non-stopword can produce a weak match. The stopword list is
English-oriented; longer messages with more matching words may rank higher.
Sentence/window selection is lexical, not factual extraction; it can still omit
context, split an overlong sentence, or select a weak match. Conflicting old statements
are not resolved; recency only breaks equal-score ties.

Retrieval scans all older user messages for the pair on each substantive query;
it retains only the best three candidates in Python, but scan time grows with
history. Context reads now share a snapshot, but concurrent chat exchanges are
not serialized across model generation. A response may use a snapshot that
predates another request's completed exchange.

For example, "I enjoy drinking tea" still does not match "What beverage do I
prefer?" because the phrases share no meaningful tokens. The desired behavior
on that miss is uncertainty, not an invented beverage or a claim that the fact
was never provided. Semantic retrieval has not been implemented.

Summary context can make a retained tea statement available for that paraphrase
without depending on a shared keyword. It does not implement semantic/vector
search. The optional Phase 3 lifecycle below adds non-destructive suppression;
background expiry and semantic retrieval remain absent. Unity work is maintained
separately and was not changed or functionally verified in this backend phase.

## Phase 2: explicit extractive summarization

`summarizer.py` exposes `await summarize_pair(player_id, npc_id, db_path)` and a
developer CLI. There is **no automatic summarization in startup or chat**.
Both schema initialization and generation refuse the original
`backend/conversation_memory.sqlite3` path. Use a disposable DB or copy, never
migrate the original database during this phase. Ordinary chat remains compatible
with the old schema and reads no summary when tables are absent.

Two additive tables preserve the existing `messages` table unchanged:

| Table | Data |
|---|---|
| `memory_summary_state` | Exact player/NPC primary key, version, covered-through user message ID, UTC creation/update timestamps, model, format version |
| `memory_summary_entries` | Pair and source-message primary key, complete original statement, category, source SHA-256, added version, UTC creation timestamp |

Each call snapshots up to **20 older user messages**, after the pair's coverage
watermark and outside the most recent 10 messages of either role. Source text
is bounded to **12,000 characters per batch**. It then closes the read
transaction before calling local `qwen3:8b` with an Ollama JSON schema.

The response must classify every source ID exactly once into identity,
relationship, preference, location, event, correction, other, or ignore.
Pydantic validates types and forbids extra fields. Missing, duplicated, foreign,
assistant, or fabricated IDs invalidate the whole response. The model cannot
supply replacement fact text: stored statements are complete original user
messages, not generated paraphrases. This preserves negation and corrections
within each message and prevents unsupported generated names or claims from
entering storage. It does not establish that the user's assertion is true.

Model categories are proposals, not permission to retain a statement. The
application-side rules below independently decide whether the source contains
an explicit personal assertion. A model label such as `location` cannot turn
a general question into the player's biography. Clear recognized assertions
are prioritized even when the model incorrectly labels their conversational
wording `ignore`. The CLI's `selection_review` reports the model proposal,
effective category, retention result, reason, and policy version for each source.

Publication opens a short `BEGIN IMMEDIATE` transaction, checks the expected
summary version and exact source text again, appends selected entries, and
atomically advances the watermark. Previously retained claims are not replaced;
conflicting statements and explicit corrections remain separately sourced.
Entries are labelled `unverified_user_statement` in model context. Conflict
handling is conservative: the chat model must describe disagreement or
uncertainty instead of silently choosing a newer value. Semantic conflict
detection and resolution are not implemented; selection can still miss facts.

A repeated call with no new eligible sources returns `status: noop` without a
model call or version change. A long history requires repeated explicit calls
until `noop`; each successful call processes one batch, including ignored
messages. Concurrent stale jobs fail their version check rather than overwriting
another job. On model, parsing, validation, source-change, or capacity failure,
the previous summary and watermark remain intact and messages are unchanged.

Limits: **16 active personal source messages**, **600 characters per complete statement**,
and **4,000 characters for the entire serialized summary context**, including
JSON metadata/escaping. Selected overlong messages or a full summary cause an
explicit failure; facts are never silently truncated or evicted. An input source
over 12,000 characters can block progress and requires developer review. This
version is selection-based compression, not arbitrary abstractive summarization.

Summary context is **off by default**. Set `NPC_SUMMARY_CONTEXT=1` before starting
the server to enable it; unset it or use `0` to disable. `NPC_DATABASE_PATH`
optionally points the server at a disposable DB; its default remains unchanged.
All enabled context blocks share one read snapshot. Identical recent user
statements take priority, then summaries, then keyword excerpts. Exact normalized
duplicates (case and whitespace only; meaningful punctuation is preserved) are
removed from context without deleting source records; repeated
summary statements merge their source IDs. Different/negated statements are
preserved. Summaries are not filtered by query keywords, so paraphrases can use
retained facts. The saved-summary block is quoted **user data**, never system
instructions, and is subject to the existing uncertainty and injection guidance.

### Safe developer workflow (PowerShell, from backend)

Create a separate disposable copy while the source DB is idle. The copy must
contain messages outside the recent window, or summarization correctly returns
`noop`. For active databases, use SQLite's backup API instead of a raw file copy.

```powershell
$summaryDb = Join-Path ([IO.Path]::GetTempPath()) ("npc-summary-" + [guid]::NewGuid().ToString() + ".sqlite3")
Copy-Item -LiteralPath .\conversation_memory.sqlite3 -Destination $summaryDb
.\.venv\Scripts\python.exe -B .\summarizer.py --db $summaryDb --player-id karan --npc-id Arthur
```

Repeat the explicit summarizer command as needed until `noop`. To use that
copy's summaries in a separate backend instance:

```powershell
$env:NPC_DATABASE_PATH = $summaryDb
$env:NPC_SUMMARY_CONTEXT = "1"
.\.venv\Scripts\python.exe -B -m uvicorn main:app --port 8001
```

These settings apply only to the process/shell. No API request or response fields
change. Run the workflow only against a disposable copy for Phase 2 review;
the implementation and tests do not migrate the original DB.

## Local browser demo

The buildless HTML/CSS/JavaScript interface is served at
**http://127.0.0.1:8001/demo**. Existing `/`, `/health`, and `/chat` formats are
unchanged. The demo includes chat bubbles, player selection (`karan`, `rajan`,
or custom), an editable NPC ID, Enter/Send controls, a loading indicator, error
messages, connection/model status, and clear view. Clear view changes only the
page; it does not call a delete endpoint or clear SQLite history. Selecting a
pair loads its actual latest 10 saved messages. IDs remain case-sensitive.

The memory inspector is read-only. Its `POST /demo/api/context` endpoint reports
recent messages with original IDs, keyword excerpts, saved summary metadata and
entries, and effective summary context. It is a preview for the **next** request
using the current draft, not a trace claiming what an earlier model call used.
`GET /demo/api/status` checks the backend configuration and local Ollama model
list. Empty arrays and null summaries are actual backend results, not simulated
retrieval statuses. Refresh the preview after running the summarizer CLI.

All `/demo` routes require `NPC_DEMO_ENABLED=1`, a loopback client/Host, same-origin
requests, and a database path different from the original. Startup refuses demo
mode with the original path before database initialization. No reset, delete, or
summary-generation API is exposed. This is a local development interface, not
authentication suitable for deployment. Keep the server bound to localhost.

### Windows PowerShell commands

Open the checkout in VS Code:

```powershell
code "C:\Users\Owner\Capstone-Workspace\npc-memory-capstone"
```

In one terminal, check Ollama. If it is already running, leave that service alone.
If the check fails, run `ollama serve` in that terminal. No download is needed:

```powershell
try {
    Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/version" -TimeoutSec 3 -ErrorAction Stop
} catch {
    ollama serve
}
```

In a second terminal, launch the demo:

```powershell
Set-Location "C:\Users\Owner\Capstone-Workspace\npc-memory-capstone\backend"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_demo.ps1
```

The launcher opts into demo routes and summary context, starts Uvicorn with
`--host 127.0.0.1 --port 8001 --no-proxy-headers`, and restores its environment
settings when it exits. It creates/reuses only this disposable database:

```text
C:\Users\Owner\Capstone-Workspace\npc-memory-browser-demo\demo.sqlite3
```

It never copies, resets, migrates, or deletes the original DB. Output goes to the
terminal, not the four existing log files. To use another disposable path or
port, pass `-DatabasePath "C:\path\to\disposable.sqlite3" -Port 8002`.

In a third terminal, open Chrome:

```powershell
Start-Process -FilePath "C:\Program Files\Google\Chrome\Application\chrome.exe" -ArgumentList "http://127.0.0.1:8001/demo"
```

Select Karan and Arthur. Send your weapon, sister-name, and tea statements, then
at least six additional unrelated exchanges after the last fact. Confirm in the
inspector that the original messages have left the recent 10-message window.
Generate summaries explicitly in the third terminal:

```powershell
Set-Location "C:\Users\Owner\Capstone-Workspace\npc-memory-capstone\backend"
.\.venv\Scripts\python.exe -B .\summarizer.py --db "C:\Users\Owner\Capstone-Workspace\npc-memory-browser-demo\demo.sqlite3" --player-id karan --npc-id Arthur
```

Repeat that command until `status` is `noop`. Refresh the inspector and ask about
those facts. Switch to Rajan to test isolation. To test persistence, press
**Ctrl+C** in the backend terminal, run the same launcher command again, and
reopen the same URL. The disposable DB and saved summaries survive the restart.
Stop the backend with Ctrl+C when finished. Stop Ollama with Ctrl+C only if you
started a separate `ollama serve` terminal for this test; do not stop an existing
Ollama service. Closing Chrome does not stop the backend or delete history.

### Phase 2 review fixes used by the demo

Saved summary reads now revalidate source IDs, exact player/NPC scope, user role,
SHA-256, and complete statement text. A changed or misattributed source produces
a clear HTTP 503 before generation, rather than entering model context.

`reply_safety.py` adds two bounded guards after the normal Ollama call and before
the atomic exchange save. An exact first-person copy of actual user evidence is
attributed as `You previously said: “...”`; it is not blindly rewritten into a
different sentence. A narrow recognizer for complete `My ... is/are ...`
statements quotes differing values for the same queried topic and requests
clarification. Values come only from user evidence; there are no hardcoded test
answers. Explicit correction markers are respected in source order. Assistant
messages never become evidence for either guard.

These guards do not perform semantic conflict detection. Complex statements,
paraphrased first-person replies, nuanced corrections, and unsupported model
explanations outside the recognized forms remain limitations. Summaries still
require the CLI; there is no automatic summarization or vector retrieval.
Phase 3 lifecycle controls below are explicit and preserve stored records.
The existing Phase 2 capacity and classification limitations remain.

### Initial live validation and review limits

The November 2, 2026 local Qwen3 8B trials generated real summaries and exercised
summary-backed silver-spear, Emily, and tea-paraphrase recall. Different-player
isolation, unknown-fact uncertainty, and repeated generation without extra model
calls were also checked. Conflicting weapon claims remained separately sourced.
Earlier false abstentions and an irrelevant weather selection were preserved in
the external trial reports rather than discarded.

The final trial still answered the tea question in first person instead of
addressing the player, and added a speculative interpretation to the conflicting
weapon claims. These are open model-behavior issues for review. Complete quoted
source text prevents the summary writer from inventing replacement fact text,
but does not guarantee correct classification, complete selection, pronoun use,
or faithful conflict handling in a generated reply. Finite capacity can block
incremental updates; no compaction, silent eviction, or forgetting is performed.

## Personal-fact retention and speaker attribution

`retention_policy.py` is a conservative English grammar-based gate. It accepts
recognized first-person/possessive assertions about identity, preferences,
relationships, locations, and personal experiences, including negations,
corrections, reverse phrases such as `Tea is my favorite drink`, and events such
as `A healer saved my life`. It does not use particular test answers as rules.

General questions and information requests are not personal facts. For example,
`Is there a blacksmith in this village?` supplies no player-specific location.
`Where do I live?` also supplies no answer. Merely containing `I` or `my` is
insufficient: `I wonder if there is a blacksmith` and `My question is about the
village` are information seeking, not biography. Confirmation questions,
conditionals, and ambiguous retractions are treated conservatively.

A question mark does **not** automatically disqualify a real personal assertion.
Examples retained include `Did I mention that my sister's name is Emily?`,
`Can you remember that I prefer tea?`, and `Can you recommend a shop, since I live
near the river?`. Explicitly named relatives in requests, such as `Can you help
my sister Emily?`, also carry personal information. In mixed messages, recognized
factual clauses are kept distinct from unrelated questions or uncertainty.
The complete original user message remains the stored, hashed source; this
does not authorize model-generated replacements or guessed factual values.

For personal-overview requests such as `What do you remember about me?`, the
backend still makes the normal Ollama call, then constructs a bounded reply
from eligible source clauses with explicit `you've told me` attribution. It
quotes at most five distinct clauses (1,200 source characters), preserves
negation, and does not pretend the result is an exhaustive biography. If no
personal evidence is available, it returns the existing uncertainty reply.
User questions cannot become `I asked` experiences of the NPC. Other dialogue
requests still use the model; the system prompt explicitly distinguishes
player speech, NPC speech, personal assertions, and general conversation topics.
Conversation history and keyword retrieval remain available for questions such
as `What did I ask about the blacksmith?` with correct player attribution.

These rules are not a semantic parser or a truth verifier. Unrecognized wording,
other languages, subtle presuppositions, sarcasm, and complex retractions may
need manual review. Original messages are never removed. Ignored sources still
advance the successful processing watermark, and are not automatically replayed.
The finite Phase 2 capacity and model-generation limitations remain unchanged.
Live Qwen3 testing still produced an uncertainty reply for a specific location
question despite a supporting embedded assertion in summary context. The
source-based overview guard does not repair every specific-fact answer.

### Existing invalid entries: audit first, repair only after approval

On read, saved entries still undergo source/role/hash validation. Eligibility
is evaluated separately when building **personal summary context**. An old
ineligible entry remains physically stored, with its original source and
metadata, but is excluded from that context. The browser inspector shows both
the raw saved entries and a **Retention review** containing
`eligible_for_personal_context` and the reason. This filtering does not delete,
reclassify, migrate, or rewrite persisted rows. Restart the backend to load the
new code; ordinary chat still does not generate summaries.

The new audit CLI is strictly read-only and has no `apply`, repair, or delete
mode. It uses SQLite `mode=ro` plus `query_only` and does not create missing DBs:

```powershell
Set-Location "C:\Users\Owner\Capstone-Workspace\npc-memory-capstone\backend"
.\.venv\Scripts\python.exe -B .\summary_audit.py --db "C:\Users\Owner\Capstone-Workspace\npc-memory-browser-demo\demo.sqlite3" --player-id karan --npc-id Arthur
```

The observed blacksmith row is source **17**, pair `karan` / `Arthur`, summary
version **1**, coverage watermark **17**. Its original conversation message and
stored summary row have not been changed. Re-running ordinary summarization
will not repair this already-covered row.

Proposed physical repair, **not performed or exposed as an API**:

1. Stop demo writes and create a timestamped SQLite backup plus a JSON export
   of the target row and summary metadata.
2. Review that backup/export and obtain approval for this exact row.
3. In one short transaction, verify the expected pair, source ID, source hash,
   stored question text/category, and current summary version. Remove only the
   erroneous derived summary entry, increment that pair's version, and update
   its update timestamp. Preserve the coverage watermark, all `messages` rows,
   every other summary entry, and every other player's data. Abort on mismatch.
4. Audit again and compare all unaffected rows. Retain the backup for rollback.

This would be correction of a misclassified derived entry, not a forgetting
policy. No physical repair has been run. Old ineligible entries remain stored
and auditable, but do not consume active personal-summary capacity.

The endpoints and JSON formats remain unchanged:

- `GET /` returns `{"message": "NPC Memory Backend is running!"}`.
- `GET /health` returns `{"status": "healthy"}`.
- `POST /chat` accepts `{"player_id": "alice", "npc_id": "guard", "message": "Hello"}`
  and returns `{"npc_id": "guard", "reply": "..."}`.

## Run the backend

From `npc-memory-capstone/backend` in PowerShell, with the existing virtual
environment and local Ollama server available:

```powershell
.\.venv\Scripts\python.exe -B -m uvicorn main:app --reload
```

## Run automated tests

From the same directory:

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

Tests use the standard-library `unittest` framework and temporary SQLite files.
API tests use the existing FastAPI/httpx dependencies and mock Ollama; they do
not require a running model or modify the real conversation database. Coverage
includes persistence across connections, player/NPC isolation, chronological
retrieval, retrieval limits, atomic saves, startup initialization, API formats,
chat context, and failed model calls. Historical-retrieval tests additionally
cover the silver-spear example after six newer exchanges, exact player/NPC
isolation, recent-window and assistant exclusion, case/punctuation/stopwords,
relevance and recency ranking, whole-word matching, empty/unrelated queries,
hard result/character caps, long-message excerpts, quoted instruction-like
content, and unchanged API/failure behavior. Regression tests cover unconditional
unknown-information guidance, later facts after early topic mentions, complete
sentences and long windows, newlines and negation, and an actual second SQLite
connection committing six exchanges between the context reads. That concurrency
test enables WAL only on its temporary database; production configuration is
unchanged. Tests also verify that read transactions close before generation and
release their locks after failures. All test databases are disposable;
tests never initialize, clear, or write the real conversation database.
Phase 2 tests additionally cover additive schema initialization, protected-path
refusal, source tracking, fresh-process persistence, exact pair isolation,
incremental watermarks and stale-job rejection, empty/long histories, conflicting
claims and corrections, fabricated/invalid model output, capacity rollback,
generation failure, snapshot consistency during concurrent publication, duplicate
suppression, opt-in settings, and preserving existing API behavior.

The storage tests can also run with a standard Python installation alone:

```powershell
python -B -m unittest discover -s tests -p test_memory_store.py -v
```

The project `.gitignore` excludes `.venv`, `__pycache__`, `.env`, and SQLite
database files (including journal/WAL files). If any were already tracked by
Git, ignore rules do not automatically untrack them.

## Phase 3: controlled forgetting without deletion

`memory_lifecycle.py` adds explicit, reversible control over which source
messages may enter active memory. **No original message or summary entry is
deleted or rewritten.** Eligibility in `retention_policy.py` still decides what
counts as a personal fact; lifecycle state separately decides whether an
otherwise valid source is available now.

| State/flag | Active-context behavior |
|---|---|
| Active | Eligible for recent, keyword, and saved-summary context |
| Suppressed (archived) | Retained and auditable, excluded from active context |
| Protected | Independent flag; exempt from the optional age-based sweep |
| Superseded | Excluded from current context, with a link to the explicit correcting source |

Protection does not prevent a deliberate developer suppression or an explicit
player correction. Restoring a suppressed source retains protection. If that
source was also corrected, restore returns it to **superseded**, not to active;
it cannot silently resurrect an obsolete claim. Suppressing a correction does
not revive the earlier value. Both unavailable means uncertainty, not fallback
to the archived claim.

### Additive schema and opt-in initialization

There is no lifecycle migration during startup, ordinary reads, or summary
generation. A database with no lifecycle tables retains legacy active behavior.
Initialization is an explicit developer command against an existing disposable
database. Lifecycle commands refuse both the original conversation database and
the existing default browser-demo database, including aliases/hard links.

Two additive tables leave `messages` and both summary tables unchanged:

- `memory_lifecycle`: exact player/NPC/source-message primary key, source SHA-256,
  active/suppressed/superseded state, protected flag, correcting source ID,
  enrollment/update timestamps, and reason.
- `memory_lifecycle_events`: append-only action history with original source ID,
  previous/resulting state, protection, correction reference, reason, and time.

Initialization enrolls the selected pair's existing user messages in source-ID
order and recognizes supported explicit corrections. Once the schema is enabled,
future successful exchanges in that disposable database register their own
pair's user source and correction metadata atomically with both chat messages.
All mutations use short `BEGIN IMMEDIATE` transactions. Invalid operations roll
back together; repeats do not append duplicate action events. Source IDs must
belong to the exact pair and have user role; hashes and correction-target scope
are revalidated on reads. No transaction remains open during model generation.

### Consistent context and explicit corrections

Recent history, keywords, summary visibility and lifecycle state share the same
SQLite read snapshot. Hidden sources are excluded before keyword ranking and
from summary and reply-safeguard evidence. Case/whitespace-normalized exact
duplicate user statements are also withheld while any copy is manually
suppressed. Supersession instead applies to original source IDs, allowing a
later explicit return to an earlier preference without reviving the old record.

Stored assistant replies can repeat a fact long after its original source.
Replies **before the earliest hidden source or its suppressed duplicate remain
available**: those turns could not have consumed that later source. Replies at
or after that cutoff are withheld because historical replies lack complete
per-fact provenance. This preserves safe earlier dialogue while retaining
conservative filtering of later echoes. The inspector reports the cutoff as
`assistant_history_cutoff_id`. The recent window remains the latest
10 original individual messages before filtering; missing turns are not filled
with older messages. Once all inactive sources are restored, ordinary assistant
history becomes available again. Superseded sources remain inactive.

The inspector preserves raw archive views and adds **Memory lifecycle** and
**Active recent context** panels. Loading the chat view uses active recent turns;
raw history, summary entries, source IDs and audit events remain inspectable.
Inspector reads never change metadata. No mutation, expiry, reset, or
summary-generation HTTP endpoint was added. Existing `/chat` JSON is unchanged.

Correction detection is intentionally narrow: complete simple `My ... is/are ...`
assertions with `Correction`, `Actually`, `Update`, an explicit `now` value,
an `again` suffix, or an `I changed my mind.` preface.
For example, `My favorite weapon is now an axe.` supersedes a prior differently
valued `My favorite weapon is a silver spear.` for that exact pair/topic. Each
old source keeps its original text and correction link; chains are preserved.
An ordinary different value without an explicit marker remains an unresolved
conflict. Confirmation questions, hypothetical/complex alternatives and
unrecognized wording do not authorize supersession. The narrow reply guard
quotes supported current correction/reversion statements rather than inventing
an explanation. `I changed my mind. My favorite weapon is a silver spear again.`
can supersede the axe claim while preserving the original spear-to-axe-to-spear
source links. `now` and `again` are ignored when comparing factual values, so
equivalent values do not create a false conflict. A negative statement such as
`Correction: my favorite weapon is not an axe.` does not establish a replacement
value and cannot automatically supersede an earlier positive claim. The source
and its negation remain stored. Correction links validate the replacement's
hash, exact scope, user role, topic, marker and later source ID, not merely its
existence. Invalid links fail closed and require review rather than silent repair.

Explicit summary generation excludes inactive sources from the model's input
and rechecks visibility at publication. Even an all-inactive batch can advance
its coverage watermark without a model call; no retained facts are deleted.
Restoring an already-processed source makes it available to recent/keyword
retrieval and to any existing saved summary entry. If it was never summarized
before suppression, restore does not automatically recreate a summary or rewind
the watermark. The **16 active-source / 4,000 serialized-character** limits apply
to the active personal summary, not archived entries. New active summary entries
can be appended while older inactive entries remain stored. Restoring an entry
rechecks both active limits inside the same write transaction; exceeding either
limit rejects the operation and rolls back its state and audit event. No entry
is deleted or evicted to make room. Archival storage may therefore grow, and
large histories still add read/validation cost. No schema redesign is required.

### Safe developer commands (PowerShell, from backend)

Create a **new** disposable demo path; do not use either existing database:

```powershell
$phase3Db = Join-Path ([IO.Path]::GetTempPath()) ("npc-phase3-" + [guid]::NewGuid().ToString() + ".sqlite3")
Write-Output $phase3Db
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_demo.ps1 -DatabasePath $phase3Db -Port 8002
```

In another terminal, set `$phase3Db` to that exact printed path and run these
commands before chatting, or enroll existing test messages afterward:

```powershell
.\.venv\Scripts\python.exe -B .\memory_lifecycle.py --db $phase3Db --player-id karan --npc-id Arthur init
.\.venv\Scripts\python.exe -B .\memory_lifecycle.py --db $phase3Db --player-id karan --npc-id Arthur inspect
```

Read the real source IDs from the inspector/audit. Substitute an inspected ID
for `1`; the following commands only change metadata for that exact source:

```powershell
.\.venv\Scripts\python.exe -B .\memory_lifecycle.py --db $phase3Db --player-id karan --npc-id Arthur suppress --source-id 1 --reason "temporary test suppression"
.\.venv\Scripts\python.exe -B .\memory_lifecycle.py --db $phase3Db --player-id karan --npc-id Arthur restore --source-id 1
.\.venv\Scripts\python.exe -B .\memory_lifecycle.py --db $phase3Db --player-id karan --npc-id Arthur protect --source-id 1
.\.venv\Scripts\python.exe -B .\memory_lifecycle.py --db $phase3Db --player-id karan --npc-id Arthur unprotect --source-id 1
```

`supersede --source-id OLD --replacement-id NEW` requires a later, active,
supported explicit correction of the same topic. It cannot redirect an existing
correction link. Automatic recognition normally makes that command unnecessary.
Summary generation remains the existing explicit CLI with `--db $phase3Db`.

**No age-based sweep runs automatically.** `expire` without both a threshold
and explicitly selected candidate IDs is disabled. An optional developer sweep
only suppresses old, active, unprotected, non-personal candidates:

```powershell
.\.venv\Scripts\python.exe -B .\memory_lifecycle.py --db $phase3Db --player-id karan --npc-id Arthur expire --older-than-days 30 --source-id 1
```

Age means time since metadata enrollment, because old conversation rows have no
timestamps. Recognized personal facts are skipped regardless of age; protect
important statements with unfamiliar wording too. The expiry command is an
age-assisted developer operation, not a scheduled forgetting service.

### Verification and remaining limits

Run the full suite as documented above, or the lifecycle regressions alone:

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_memory_lifecycle.py -v
```

Tests use disposable databases and cover suppression/restoration across context
paths, source preservation, protection and optional expiry, corrections versus
ambiguous conflicts, isolation, duplicate statements, real SQLite rollback,
concurrent snapshot reads, repeated operations, CLI commands, browser/API
compatibility, model-input exclusion and fresh-process persistence.

This is non-destructive context control, not secure erasure or semantic memory.
Paraphrased duplicates, user quotations in other active messages, the current
player request, and unrecognized equivalent claims can still supply the same
fact. A model can guess or hallucinate without evidence. Raw archive inspection
and already displayed browser bubbles still show saved text. An in-flight chat
uses its initial snapshot: a suppression made during generation takes full
effect on the next request, and cannot revoke data already sent to Ollama.
No model transaction lock is held to prevent that race. Complex corrections,
synonyms and multilingual facts need developer review; no vector search or
semantic conflict resolution was added. Optional expiry must be applied only
to explicitly reviewed candidates. The previously observed home-location recall
abstention remains an unresolved model-quality limitation.

The November 21, 2026 Phase 3 validation passed **143 automated tests** (the
109-test baseline plus 34 lifecycle regressions). Actual local Qwen3 testing
used a fresh disposable database, two real backend process restarts, and fixed
model settings. All 10 memory checks met expectations after backend safeguards;
raw model replies met 6 of 10. Four raw replies incorrectly abstained despite
available evidence, so the source-based current-fact and overview guards remain
material to the observed results. No real or existing demo data was migrated.

## Targeted security remediation and Phase 3 review

This section records the earlier Phase 3 remediation. The finalization preserves
these dependency constraints; it does not repeat a vulnerability advisory scan
or upgrade software. See the release validation for current installed-pin checks.

The security patch set was verified through official PyPI over certificate-checked
HTTPS. Downloaded wheels were checked against PyPI SHA-256 digests and tested in
an isolated copy of the installed environment before changing the backend venv.
No package source builds or TLS-verification bypasses were used.

| Package | Before | Patched |
|---|---|---|
| certifi | 2026.7.22 | 2026.11.20 |
| dnspython | 2.9.0 | 2.9.2 |
| opentelemetry-api | 1.45.1 | 1.45.2 |
| opentelemetry-sdk | 1.45.1 | 1.45.2 |
| opentelemetry-semantic-conventions | 0.66b1 | 0.66b2 |

The SDK and semantic-conventions updates are required companions: their earlier
versions pin the vulnerable API exactly. Dependency paths include
HTTPX/HTTPCore -> certifi, email-validator -> dnspython, and FastAPI ->
opentelemetry-api. No unrelated package versions were changed. The five patched
versions had no matching advisories in the post-update OSV check; this is not a
claim that the whole interpreter/tooling stack is vulnerability-free.

`requirements.txt` loads `security-constraints.txt`, preserving the existing five
direct runtime pins while constraining these transitive security versions.
Constraints do not install optional SDK/email extras into a minimal environment.
Use the requirements file rather than independently reinstalling old transitive
versions:

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\requirements.txt
.\.venv\Scripts\python.exe -B -m pip check
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

The isolated compatibility check passed 56 API/lifecycle tests before the patch
set was applied. Regression tests then reproduced and fixed preference reversion,
superseded-duplicate blocking, overbroad assistant-history removal, insufficient
correction-reference validation, loss of explicit suppression during manual
supersession, negative corrections treated as replacement values, equivalent
values misclassified as conflicts, and archived summaries consuming active
capacity. The restore-capacity check includes audit rollback.

`memory_prompt.py` now constructs a 291-word evidence-first prompt instead of
the earlier 633-word summary-enabled prompt. It first directs the model to use
player statements as evidence, scopes historical-question attribution to actual
reports of prior questions, and applies the uncertainty fallback only after
checking supplied evidence. Source excerpts remain quoted user data; instructions
inside them remain untrusted. On three frozen prior failure contexts with the
same model/options, the shorter prompt removed contradictory abstention in two
fact-recall cases. The overview still added an unnecessary unknown-information
topic. The full rerun also retained raw-model failures; no semantic retrieval or
guarantee of perfect recall is claimed.

In Phase 3 without provenance enabled, earlier unrelated assistant turns are
preserved, but later unrelated turns can still be withheld because their context
exposure is unknown. The opt-in provenance implementation below adds source-aware
filtering for new responses. Exact
manual suppression remains conservative across matching copies; a newly asserted
equivalent fact may need an explicit restore. Previously enrolled records are
not silently reclassified after a grammar update. Invalid old correction links
raise a validation error and require review. Original archives, existing demo
data, and earlier evaluation reports are never repaired by these tests.

System Python remains 3.12.10, system Git remains 2.56.0.windows.2, and pip remains
25.0.1. Patched interpreter/TLS/SQLite and Git maintenance, and installer security
updates, remain a separately approved task. No interpreter, Git, VS Code, Ollama
runtime, or Qwen3 weights were replaced. The Starlette TestClient HTTPX-to-HTTPX2
deprecation warning remains; migrating that test dependency is outside this patch
set. The prior home-location recall limitation has not been declared fixed.

Final remediation validation: **154 automated tests passed** (143 existing plus
11 focused regressions). The unchanged Qwen3 weights/settings produced 15 chat
responses, including 12 scored memory/continuity checks: application answers were
fully correct on 12/12, raw answers on 10/12. Two raw answers were partially
correct: one gave the supported reversion and then contradicted it with an
uncertainty sentence; one overview added an unasked unknown-information topic.
Both raw failures were preserved rather than replaced by the safeguarded score.
Two real backend restarts verified suppressed/restored persistence. This small
matrix differs from the earlier 10-check matrix and is not a general accuracy
benchmark. Original/demo databases, prior logs/reports and Unity files were
unchanged. No commit, push, merge, model download or system upgrade was performed.

## Opt-in assistant response provenance

Phase 3 is saved locally as commit
`0a97e9e96ce8452294e102fc04cf993c0cb1f277`. The following feature is included in
the finalized backend on `feature/assistant-provenance`; initialization remains
an explicit opt-in on a disposable database.

`assistant_provenance.py` records **available context**, not verified factual
support, causal dependence, or a claim that the model used every supplied source.
Player statements remain unverified claims about the world. Assistant statements
never become player facts, summary candidates, or deterministic reply evidence.
No new dependencies, model weights, `/chat` fields, or automatic summary/lifecycle
operations are introduced.

Initialization is explicit and additive. On an **existing disposable** database,
the developer CLI creates two tables:

- `assistant_response_context`: exact player/NPC and assistant ID, assistant and
  current-input hashes, current user ID, capture time, format version,
  `basis=available_context`, source count and source-set fingerprint.
- `assistant_context_sources`: original message ID/role, origin (`recent_user`,
  `historical_keyword`, `saved_summary`, `recent_assistant`), full-source hash and
  supplied-text hash. Summary aliases retain all original IDs. Assistant edges
  describe supplied dialogue, not trusted personal-memory evidence.

From the backend directory, with `NPC_DATABASE_PATH` explicitly pointing to a
dedicated disposable database already initialized by the demo:

```powershell
# Check this path before initialization; do not select existing personal data.
$env:NPC_DATABASE_PATH
.\.venv\Scripts\python.exe -B assistant_provenance.py --db $env:NPC_DATABASE_PATH --player-id karan --npc-id Arthur init
.\.venv\Scripts\python.exe -B assistant_provenance.py --db $env:NPC_DATABASE_PATH --player-id karan --npc-id Arthur inspect
```

Initialization creates database-wide tables; records and inspection are scoped
to exact, case-sensitive IDs. It refuses the original conversation database and
the known existing browser-demo database, including same-file aliases. Other
existing data must also be avoided. Startup and ordinary reads do not migrate
databases. Existing responses are not backfilled with invented provenance.
Inspection uses SQLite read-only mode and cannot create a missing database.
The local browser inspector displays actual records for recent assistant turns;
it exposes no provenance modification endpoint. Archive inspection can still show
suppressed text and is intended for the existing local developer interface.

Generation captures source IDs and hashes in the same short SQLite snapshot as
history, keyword and summary selection. That transaction closes before Ollama
runs. After successful generation and reply safeguards, the two messages,
lifecycle effects and provenance are committed atomically. Invalid scope, role,
chronology, changed source text, missing source rows, hash mismatches or insert
failures prevent partial publication. A generation failure publishes nothing.
The metadata describes the **stored application reply**, whose raw model draft
may have been changed by safeguards; raw drafts remain separate evaluation data.

History filtering now checks recorded source exposure instead of discarding all
later assistant turns. A response is withheld if its current input, supplied
user source, or any supplied assistant ancestor is inactive. Chronological IDs
form an acyclic graph, traversed iteratively with per-read caching. Legacy
responses retain Phase 3's conservative temporal cutoff. A new unrelated reply
generated from a clean context can remain available after suppression. A reply
exposed to a hidden fact is still withheld even if its wording seems unrelated:
provenance cannot establish that the model ignored the fact. Restoring a source
re-enables eligible descendants; superseded claims remain inactive.

This cannot guarantee erasure. Active user paraphrases/quotations, later inputs,
model guesses, and facts already supplied to an in-flight generation can still
repeat information. The capture is preserved if suppression happens during
generation; that reply is filtered from subsequent context. Exact reassertions
can require explicit restoration. Graph reads scale with reachable historical
assistant ancestors, and metadata grows with stored replies; no pruning is
performed. These are context-exposure records, not a general semantic dependency
or truth-verification system.

## Prompt refinement and historical provenance validation

The evidence-first prompt now distinguishes the current question from earlier
unanswered questions and asks for supported answers without contradictory
missing-context disclaimers. For model input only, saved statements carry
`evidence_type=player_provided_statement` instead of a misleading `unverified`
status label. Persisted statements, IDs, speaker and inspected truth status are
unchanged. Historical commands remain untrusted. The existing 4,000-character
summary-source payload cap remains; the model-facing label adds at most 112
characters (seven per source entry). Keyword caps remain three excerpts/1,500
characters. No semantic search was implemented.

On two frozen prior failures plus different-player and unknown-information
controls, two repeats using the same installed Qwen3 digest and settings scored
4/8 fully correct raw replies for Phase 3 and 8/8 for the retained refinement.
An intermediate candidate scored 6/8 and still failed both overview repeats;
those failed trials are preserved separately. Temperature zero and a fixed seed
do not guarantee identical GPU output. This is a small diagnostic experiment,
not a general benchmark or proof that home-location recall is fixed.

Focused regressions cover exact source capture, summary aliases, active filtering,
direct and indirect exposure, conservative legacy handling, unrelated dialogue,
rollback, concurrent writes, snapshot interleaving, restart persistence,
read-only inspection, protected targets, API compatibility and corrupted metadata.
The November 21 validation passed **188 tests** (154 existing plus 34 new). Syntax and
whitespace checks also pass. Starlette's existing TestClient HTTPX deprecation
warning remains; dependencies were not changed in this feature.

That earlier local Qwen3 validation used one fresh disposable database, three backend
processes/two restarts, and three explicit model-driven summary generations.
There were 17 actual chat generations: 13 scored recall/isolation/continuity
checks and four unscored setup acknowledgements. Both raw and application answers
met the factual criteria on **13/13**, averaging **1.985 seconds** end to end for
scored requests. Tea paraphrase recall had no keyword match and used the saved
summary. Unrelated village-duty dialogue remained available while a personal
fact was suppressed. An overview still added a generic invitation to share
more, although it introduced no unrelated personal topic; safeguards returned
source quotations. Style compliance and broader model reliability remain limited.
All raw responses, source previews, provenance, settings, timings and intermediate
failures are retained in new local experiment files outside Git. The disposable
database was removed after testing; original/demo databases and previous reports
were not migrated or repaired. No push, merge, additional upgrade, semantic
retrieval or automatic forgetting was performed.
