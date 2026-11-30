# Backend release validation — November 30, 2026

The backend is ready for Rajan's integration and Aftab's independent evaluation
as a local capstone prototype. No blocking correctness, compatibility or
data-integrity defect was found in the existing assistant-provenance work.
That implementation was preserved without additional architecture or source
changes during finalization. The handoff and READMEs were updated.

Checkpoint: `feature/assistant-provenance`, starting at Phase 3 commit
`0a97e9e96ce8452294e102fc04cf993c0cb1f277`. Remote inspection found `main` at
`3988e78da0e79d95eda9b01bcfed9841585a9255` and no published provenance branch.
No push, merge or history rewrite was performed. The release commit uses
`feat: finalize assistant provenance and capstone backend`.

## Automated and dependency checks

- Full suite: **188/188 passed**, including 34 provenance regressions;
  `python -B -m unittest discover -s tests -v` took 23.751 seconds.
- Python syntax: all **20** backend and test Python files parsed successfully.
- `python -B -m pip check`: **No broken requirements found**.
- `git diff --check`: passed. The exact staged file set was reviewed before commit.
- Python remains 3.12.10. Every installed version matches the existing five direct
  pins and five transitive security constraints. Both dependency files are
  byte-for-byte unchanged; no software or model was installed or upgraded.
- Existing Starlette TestClient/HTTPX deprecation warnings remain. No dependency
  migration or fresh vulnerability-advisory scan was performed.

Security constraints preserved: `certifi==2026.11.20`, `dnspython==2.9.2`,
`opentelemetry-api==1.45.2`, `opentelemetry-sdk==1.45.2`,
`opentelemetry-semantic-conventions==0.66b2`. The constraints remain included by
`requirements.txt`.

## Live FastAPI and Qwen3 checks

The complete run used a new disposable database, a real Uvicorn server bound to
loopback, actual HTTP requests, and the installed Ollama Qwen3 8B model. All
conversation setup and aging turns entered through `/chat`; no conversation
fixtures were inserted directly into SQLite. Summary/lifecycle/provenance
operations used their real developer CLIs.

There were **40 successful chat generations**, **three model-driven summary
generations**, and **three backend processes with two clean restarts**. Chat
model arguments/settings were the application's unmodified defaults; a recording
wrapper delegated to the actual Ollama client without changing arguments or
responses. Installed model digest:
`500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`.

| Area | Observed result |
| --- | --- |
| Normal conversation and personal-information storage | Successful HTTP replies; both messages stored atomically |
| Recent recall | Silver spear recalled from recent history |
| Historical recall | Silver spear recalled after six unrelated exchanges, with original source ID in keyword context |
| Persistent summaries | Original personal statements selected and persisted by the real summary CLI |
| Summary-only paraphrase | Tea recalled for “What beverage do I prefer?” with saved summary and zero keyword matches |
| Suppression and restoration | Hidden preference produced uncertainty; restoration recovered bronze axe |
| Corrections and supersession | Explicit bronze-axe correction linked the old silver-spear source as superseded |
| Player/NPC isolation | Different player, different NPC, player case and NPC case all had empty active memory contexts and uncertainty replies |
| Unknown information | Unknown sister's name produced the configured uncertainty reply |
| Restart persistence | Entire database dumps matched before/after both restarts; suppression and restored summary recall survived |
| Provenance and history safety | Records persisted; inactive source descendants were withheld; unrelated new duty dialogue retained continuity |
| Unity-compatible contract | All 40 `/chat` responses had exactly `npc_id` and string `reply`; missing fields returned 422 |
| Basic/demo endpoints | `/`, `/health`, `/docs`, OpenAPI, `/demo`, both assets, status and context preview worked |
| SQLite integrity | Integrity check was `ok`; foreign-key check had no violations; 80 messages for 40 successful HTTP chats |
| Read-only inspection | Provenance/lifecycle inspection left the full database dump unchanged |

**17/17 scored answers passed for both raw Qwen3 and application replies**;
**165/165 structural checks passed**. Mean scored request measurement was
**1.885 seconds**, including local recording/verification overhead and excluding
the preceding context preview. Recall scoring checked the requested factual value; unknown
answers required the exact configured sentence; duty continuity checked shared
content words. The overview was converted to attributed source quotations by
the existing safeguard. These are small smoke checks, not an accuracy benchmark
or proof of perfect answers to paraphrases, style compliance or prompt-injection
resistance.

An initial run also completed all 40 chats and 17/17 scored checks, but the
runner failed decoding its final CLI output: Windows pipe encoding differed
from the runner's UTF-8 assumption. Setting `PYTHONIOENCODING=utf-8` for the
runner's CLI subprocesses fixed this harness error. The separate complete rerun
above passed with exit code zero. Both attempts and raw model outputs were
retained; no backend code change or failed answer was hidden.

## Data preservation and evidence

SHA-256 comparison of **3,643 existing protected files** found no modified,
missing or added protected files: original and demo databases, previous logs
and reports, reference material, Unity files and dependency manifests were
preserved. Test servers exited cleanly and disposable live databases were
removed. Unity/evaluation source was not edited; Unity Editor and remote SSH
access were not exercised in this backend validation. The browser demo was
checked through its real routes/assets and automated access-control tests,
without a new interactive browser session.

Raw local evidence is outside Git in the workspace folder
`backend-finalization-2026-11-30`: `run-2/live-summary.json`,
`run-2/live-results.jsonl`, `run-2/live-model-calls.jsonl`, server logs,
the validation scripts, and `protected-before.json`/`protected-after.json`.
The first attempt remains in that folder's root. Original reports were not
overwritten. Runtime databases, logs, environments, secrets, local reports and
Unity-generated folders remain excluded from Git.

## Remaining limits

See [HANDOFF.md](HANDOFF.md) for setup, exact API examples and lifecycle commands.
Keyword recall requires word overlap; summaries and correction rules have fixed
English-language eligibility/capacity limits. Home-location recall and broader
model reliability are not declared fixed. Summaries/provenance/lifecycle are
opt-in, and provenance means context exposure, not verified truth or causal
support. This implements selected MemoryRepository-inspired mechanisms, without
semantic retrieval, embeddings, automatic summarization or guaranteed erasure.
Authentication and public deployment are outside this prototype. Independent
Unity gameplay testing and Aftab's evaluation remain team follow-up work.
