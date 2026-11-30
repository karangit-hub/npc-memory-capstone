# Repository quality audit — November 30, 2026

The backend is ready for local capstone integration and evaluation. This audit
found documentation drift and small cleanup items, without a blocking backend
defect. A standalone Unity build still needs the scene-list correction described
below; Unity interaction issues also require Rajan's review. This is not a
sign-off on a built game or Aftab's independent evaluation.

The backend release was already committed as `b463f29f97687d38fad145c4fb76d2a3108ccb84`
when this additional audit was requested. Its history is preserved; cleanup is
a separate local commit. Nothing was pushed or merged.

## Scope

Reviewed **74 existing text files**: 11 backend Python modules, nine test modules,
seven Markdown documents, three browser files, 12 Unity C# scripts, four backend
configuration/launcher files, and 28 Unity configuration/dependency files.
This audit report is one additional document.

The review covered source logic, comments/docstrings, test coverage and assertions,
documentation against the implementation, browser copy and DOM references,
dependency pins, Unity integration and project settings. All selected files were
read and scanned; generated configuration received structural/reference checks,
not a claim that every Unity editor setting was validated at runtime.

Excluded environments, caches, installed packages, binary assets and ZIP contents,
generated scenes/materials and `.meta` files, logs, databases and Git internals.
Unity configuration was inspected but not modified. No evaluation scripts or
independent evaluation reports were present in the repository; the backend's
release validation document was reviewed. Historical workspace reports were
preserved, not edited or represented as new evaluation results.

## Changes

| Files | Cleanup |
| --- | --- |
| `README.md` | Clearer project description; disclosed shared guard persona; removed unverified archive-equivalence wording; documented the missing Unity build scene and linked this audit |
| `backend/README.md` | Corrected context-helper name, configurable DB-path behavior, summary evidence labels, explicit-correction support, filtered history, CLI transaction wording and historical-result tense; replaced machine-specific examples; shortened an obsolete physical-repair proposal while retaining the recorded defect and disclosure that no repair occurred |
| `backend/HANDOFF.md` | Explained sequential-request precautions and linked Unity follow-up items |
| `backend/main.py` | Removed two comments that repeated the model constant and client construction |
| `backend/memory_store.py`, `backend/memory_lifecycle.py`, `backend/summary_store.py` | Updated comments/docstrings to describe retrieval, legacy filtering and schema compatibility accurately |
| `backend/tests/test_demo.py`, `backend/tests/test_memory_lifecycle.py`, `backend/tests/test_retention_policy.py` | Removed four confirmed unused imports; test bodies and expectations are unchanged |
| `backend/web/app.js`, `backend/web/index.html` | Replaced slogan-like copy with direct descriptions; corrected the claim that only saved messages appear, since pending/failed sends are also displayed |
| `QUALITY_AUDIT.md` | Added the audit findings and verification record |

Useful explanations of snapshots, atomic publication, source attribution,
correction chains and conservative filtering remain. AI/LLM terminology,
MemoryRepository scope, historical failures and development disclosures remain.
No authorship or contribution statement was removed or reassigned. No file was
classified as AI-generated from its writing style. Input hints, empty states,
intentional CLI JSON output and the Unity builder's completion log are useful
interface behavior, not leftover template/debug content.

## Team review items — Unity files unchanged

1. **Standalone build scene list:**
   [EditorBuildSettings.asset](unity/NPCMemoryVillage/ProjectSettings/EditorBuildSettings.asset)
   references `Assets/Scenes/SampleScene.unity`, which is absent. The included
   scene is `Assets/Scenes/Village.unity`. Rajan should select the village in
   Build Profiles before building and verify the resulting player. This is a
   confirmed repository-reference defect; no Unity build was run during the audit.
2. **Overlapping requests and late replies:**
   [DialoguePanel.cs](unity/NPCMemoryVillage/Assets/Scripts/UI/DialoguePanel.cs)
   disables the Send button but has no in-flight guard in `Send()`; the Return-key
   path can invoke it again. Its reply callback also lacks a conversation/session
   check, so closing/reopening dialogue with another NPC can append an earlier
   reply to the new transcript. Add a busy guard and scope callbacks to the
   conversation that created them. Until reviewed, send once and wait for the
   reply before switching NPCs. Backend storage remains scoped by request IDs.
3. **JSON handling:**
   [NpcBackendClient.cs](unity/NPCMemoryVillage/Assets/Scripts/Backend/NpcBackendClient.cs)
   constructs JSON manually and incompletely handles control characters and
   escaped response text. `Esc()` omits tabs; `Read()` handles `\n` but does not
   decode `\t`, `\r` or `\uXXXX` correctly. Rajan should use serializer-backed
   request/response DTOs and check escaped text. These are source-level findings,
   not claims of newly reproduced Unity runtime failures.
4. **Unity documentation:** `unity/NPCMemoryVillage/README.md` describes its
   directory as an Assets-only package even though it contains a complete
   project structure. Its ordinary-server prose says port 8000 while a command
   uses 8001. `Assets/README.md` is valid as Assets-import guidance but should
   distinguish that route from opening the complete project. The root README
   gives the complete-project workflow.
5. **Persona consistency:** the backend prompts every NPC as a guard, whereas
   Unity assigns Arthur the elder role and gives other NPCs distinct jobs.
   The limitation is now disclosed; changing persona behavior needs a separate
   team decision rather than a style-only edit.
6. **Presentation:** `ProjectSettings.asset` retains `companyName: DefaultCompany`.
   Several Unity scripts use dense single-line formatting. The Unity owner can
   set the agreed team identity and format those files without changing behavior.
   Neither item establishes incorrect authorship.

## Verification

- **188/188 automated tests passed** in 20.609 seconds, using disposable databases
  and mocked Ollama responses. No test was added, removed or weakened.
- All **20 Python files** passed syntax parsing. AST comparison confirmed that
  executable backend code is unchanged after excluding docstrings; test
  classes/functions and assertions are identical to the release commit.
- JavaScript changed one display string only. HTML changed copy and removed one
  decorative line break; element IDs, controls and attributes remain intact.
  CSS is unchanged and referenced DOM IDs exist.
- `pip check` passed; all ten installed direct/security pins match the unchanged
  requirement and constraint files. No package or model was upgraded.
- The complete cleanup diff and staged paths were reviewed. `git diff --check`
  passed. No sensitive or generated files were staged.
- SHA-256 checks preserved **3,674 protected files**, including existing databases,
  reports, logs, Unity files and the previous finalization evidence. The existing
  `backend/VALIDATION.md` release report is also unchanged.

The previous release's live Qwen3 results remain separate evidence: 40 actual
chat generations and 17/17 scored checks. Live generation was not repeated for
this comment/documentation cleanup; executable backend code, model prompts,
memory behavior and the API contract are unchanged. Unity was reviewed statically,
without compiling C#, running the Editor, rebuilding assets or changing settings.

The original 74-file inventory and audit check results are saved outside Git in
the workspace folder `quality-audit-2026-11-30`, alongside the test output and
protected-file manifests.
