# Server-Side Studio Batch Runner & Cross-Workflow Isolation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move multi-step Studio video batch rendering (`Render all` and ordered outdated-clip batches) onto a persistent, workflow-isolated ComfyUI server coordinator backed by `studio.sqlite3`, with scoped Stop/Pause/Resume, safe ComfyUI restart recovery, per-sequence UI attribution, and full MCP/docs parity.

**Architecture:** A new `studio_batches` table in `h3_continuity/studio_db.py` and an `asyncio` `StudioBatchRunner` in `h3_continuity/studio_batches.py` own batch persistence, FIFO multi-workflow scheduling (1 server-batch prompt in `prompt_queue` at a time so ad-hoc prompts from other workflows cut in cleanly), lazy per-step trim/seed preparation with targeted field-level write-back to `project_store`, and scoped `delete_queue_item` + `interrupt_if_running` cancellation. Studio's frontend (`web/h3c_batch_client.mjs`, `web/h3c_render_watch.mjs`, `web/h3c_timeline.js`, `web/h3c_timeline_editor.mjs`, `web/h3c_studio.mjs`, `web/h3c_timeline_face.mjs`) submits frozen isolated graphs once, hydrates and syncs via `h3c-batch-updated` WebSocket events, scopes Stop/progress/previews strictly per sequence, and exposes Pause/Resume/Cancel controls; `mcp_adapter/` exposes full typed parity.

**Tech Stack:** Python 3.10+ (`sqlite3`, `asyncio`, `aiohttp`), ComfyUI `PromptServer` / `PromptQueue` / `execution.validate_prompt`, Vanilla ESM JavaScript (`web/*.mjs`, `web/h3c_timeline.js`), Pydantic v2 (`mcp_adapter/`), `unittest`, Node `node:test`, MkDocs (`--strict`).

**Spec:** [docs/superpowers/specs/2026-12-23-server-batch-runner-design.md](../specs/2026-12-23-server-batch-runner-design.md)

## Global Constraints

- **Arbitrary ComfyUI workflows:** Must preserve any user workflow graph containing `H3C_Timeline` (linked resolution widgets, custom nodes, arbitrary `outputs_to_execute` / `partial_execution_targets`, `extra_pnginfo.workflow`).
- **Managed API untouched:** Do NOT alter `/h3c/api/v1` (`h3_continuity/timeline_api/`) behavior or relax `native_queue.py:admission()`.
- **Windows + SQLite safety:** All DB access goes through `h3_continuity/studio_db.py` short-lived `connect()` / `transaction()` (`BEGIN IMMEDIATE`, WAL, `PRAGMA busy_timeout=5000`); never hold open connections across `await` boundaries.
- **No auto-GPU on boot:** Unfinished `running`/`queued` batches recover strictly as `paused` (`pause_reason = 'server_restarted'`) on ComfyUI startup.
- **No global queue clear / interrupt:** Studio Stop must never call `api.clearItems('queue')` or un-targeted `api.interrupt()` (no `prompt_id`).
- **MCP adapter isolation:** Never import ComfyUI, `torch`, `folder_paths`, or `av` inside `mcp_adapter/`; `create_server()` must stay resilient when ComfyUI is offline.
- **Module versions & parity gates:** Restamp `?v=` tags via `node tools/module_versions.mjs --write` whenever `web/*.mjs` changes; classify every new route in `h3_continuity/agent_api/coverage.json` and sync `docs/MCP.md`, `guide/automation/mcp.md`, `guide/build/timeline.md`, and `skills/h3-continuity-api/SKILL.md`.
- **Windows Python test command:** Run host Python tests with ComfyUI's Python (`$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"; C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest discover -s tests/python -t . -p <file> -v`).
- **Git hygiene:** Work in an isolated branch/worktree; never `git add -A` in the main checkout (untracked local files exist).

## Review Focus

1. **Concurrent user edit + server random-seed/trim write-back race:** A user edits Clip 20's prompt and saves a still guide on Clip 5 while Clip 2 (`seed_mode: "randomize"`) starts on the server -> targeted field merge updates *only* Clip 2's prepared fields onto the latest project revision without overwriting Clip 20 or Clip 5 (`Task 1`: `test_targeted_project_merge_preserves_concurrent_edits`).
2. **Clip deleted or frozen while batch is paused, then Resume clicked:** `POST /resume` reloads `base_timeline_json` from `project_store`, detects that the next pending step's clip was removed or frozen, returns `409` naming that clip, and leaves the batch `paused` (`Task 2`: `test_resume_refreshes_project_and_rejects_deleted_or_frozen_step`).
3. **ComfyUI restart mid-clip:** On startup, `recover_on_startup()` transitions in-flight `running` and waiting `queued` batches to `paused` (`pause_reason="server_restarted"`), submits zero prompts to ComfyUI, and resets the in-flight step back to `pending` at `current_index` so Resume retries it without skipping (`Task 2`: `test_startup_recovery_pauses_without_auto_submitting_and_resumes_at_current_step`).
4. **Cross-workflow isolation during concurrent work & Stop:** Workflow A runs a server batch while Workflow B submits an ad-hoc prompt; stopping Workflow A deletes/interrupts *only* Workflow A's `prompt_id` leaving Workflow B untouched in `prompt_queue`, and Workflow B's Studio UI never shows Workflow A's sampler progress, live preview, or Stop button (`Task 2`: `test_scoped_cancel_and_ad_hoc_interleaving_preserve_other_workflows`, `Task 3`: `watchForPrompt isolates unrelated prompt ids`, `Task 4`: `scoped stop never calls global clearItems or untargeted interrupt`).
5. **Dropped HTTP response retry with `request_key`:** Retrying `POST /h3c/timeline/batches` with the same `(request_key, payload)` returns `200` with the existing active batch rather than `409 sequence_batch_active`, while reusing `request_key` with a different payload returns `409 idempotency_conflict` (`Task 1`: `test_request_key_idempotent_replay_and_conflict`, `Task 5`: `test_render_video_server_batch_forwards_request_key_and_handles_replay`).

---

## File Structure

| File | Role |
|---|---|
| `h3_continuity/studio_db.py` | Add `studio_batches` table & indexes to `_SCHEMA_SQL` |
| `h3_continuity/studio_batches.py` *(new)* | Batch SQLite storage, idempotency, pruning, Python `prepare_batch_step`, targeted project merge, `StudioBatchRunner` coordinator loop, startup recovery, scoped prompt cancel, `active_sequence_prompts`, `has_active_batch`, `cancel_paused_for_sequence` |
| `h3_continuity/takes.py` | Extend `busy(folder)` to treat `queued`/`running` (not `paused`) server batches on that sequence as busy |
| `h3_continuity/project_store.py` | Auto-cancel any `paused` server batch when `delete_project` deletes a project |
| `h3_continuity/routes.py` | Register 6 `/h3c/timeline/batches*` routes + wire `StudioBatchRunner` onto `PromptServer.instance.app.on_startup` / `on_cleanup` |
| `web/h3c_batch_client.mjs` *(new)* | Pure ESM client for `/h3c/timeline/batches*` + `batchProgressText(batch, watch)` + batch state predicates |
| `web/h3c_render_watch.mjs` | Track `promptId` in `watchEvent` + add `watchForPrompt(watch, promptIds)` preserving `watch.turn` |
| `web/h3c_timeline.js` | Route multi-step `queueSteps` & `Render all` to server batches, hydrate & listen to `h3c-batch-updated`, track `ownPromptIds` + `sequence_prompts`, implement scoped `stop()`, `pauseBatch()`, `resumeBatch()`, non-blocking `newProjectBusy()`, `onRemoved` cleanup |
| `web/h3c_timeline_editor.mjs` | Remove upfront browser trim/seed baking for multi-step `Render all`; gate `Render`/`Render next` on `host.feeding()` and single-clip Generate on `host.batchActive()` (allowed when paused) |
| `web/h3c_studio.mjs` | Per-host scoped `watchForPrompt` for progress/live preview/Stop; add Pause, Resume, and Cancel batch buttons in Studio activity bar; update Stop tooltip |
| `web/h3c_timeline_face.mjs` | Show batch progress/paused notice and compact Pause/Resume/Stop controls on the canvas node face |
| `mcp_adapter/src/h3c_mcp/context.py` | Add `'batch'` to `JobHandle.kind` |
| `mcp_adapter/src/h3c_mcp/tools/jobs.py` | Route `JobHandle(kind='batch')` directly in `h3_job_status`/`h3_cancel_job`/`h3_resume_job`; add `h3_batch_jobs` tool |
| `mcp_adapter/src/h3c_mcp/tools/timeline.py` & `mcp_adapter/src/h3c_mcp/jobs.py` | Add `server_batch: bool = False` to `h3_plan_video` and `h3_render_video` |
| `h3_continuity/agent_api/coverage.json`, `docs/MCP.md`, `guide/automation/mcp.md`, `guide/build/timeline.md`, `skills/h3-continuity-api/SKILL.md` | MCP parity classification + documentation & skill pack sync |
| `tests/python/test_studio_batches.py` *(new)*, `tests/web/batch_client.test.mjs` *(new)*, `tests/web/render_watch.test.mjs` *(new or extend)*, `tests/web/batch_render.test.mjs`, `mcp_adapter/tests/test_server_batches.py` *(new)* | Unit, integration, UI, and MCP parity tests |

---

### Task 1: SQLite `studio_batches` Persistence, Lazy Step Preparation, Targeted Write-Back, & Busy Guards

**Files:**
- Modify: `h3_continuity/studio_db.py:120-145`
- Create: `h3_continuity/studio_batches.py`
- Modify: `h3_continuity/takes.py:75-96`
- Modify: `h3_continuity/project_store.py:1555-1615`
- Test: `tests/python/test_studio_batches.py`

**Interfaces:**
- Consumes: `studio_db.connect()`, `studio_db.transaction()`, `project_store.load_current()`, `project_store.save_current()`, `timeline.snap_frames()`, `timeline.GRID`, `timeline.MAX_FRAMES`
- Produces (in `h3_continuity/studio_batches.py`):
  - `BatchError(ValueError)` with `.code: str`, `.status: int`, `.details: dict | None`
  - `ACTIVE_STATES = frozenset({"queued", "running", "paused"})`, `TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled"})`
  - `insert_batch(record: dict) -> tuple[dict, bool]` (returns `(public_summary, created_new)`; enforces `request_key` idempotency -> `(existing, False)` on match, `BatchError("idempotency_conflict", status=409)` on digest mismatch, `BatchError("sequence_batch_active", status=409, details={"batch": existing})` if another non-terminal batch exists for `sequence`)
  - `get_batch(batch_id: str, *, include_graph: bool = False) -> dict | None`
  - `list_batches(*, sequence: str | None = None, include_finished: bool = False) -> list[dict]`
  - `public_summary(row: dict, *, include_steps: bool = False) -> dict` (never includes `graph_json` or `base_timeline_json`)
  - `update_batch(batch_id: str, updates: dict, *, prune_terminal: bool = False) -> dict` (prunes `graph_json='{}'`, `base_timeline_json='{}'` and trims terminal rows >20 per sequence while retaining last 100 keyed rows)
  - `has_active_batch(sequence_or_folder: str) -> bool` (True iff `state IN ('queued', 'running')`; False for `paused`)
  - `cancel_paused_for_sequence(sequence: str) -> list[str]` (cancels any `paused` batch on `sequence`, returns cancelled batch IDs)
  - `prepare_batch_step(timeline_doc: dict, step: dict, *, context_frames: int = 39, next_seed=None) -> dict` returning `{"timeline": dict, "request": dict, "changed": bool, "mutation": dict | None, "display_label": str}` (mirrors `web/h3c_timeline_editor.mjs:prepareBatchStep` and `web/h3c_timeline_model.mjs:commitClipEditsForRender`)
  - `merge_step_mutation_to_project(project_id: str, sequence: str, mutation: dict) -> bool` (targeted field-level merge onto latest saved `projects.timeline_json` with `expected_revision` + up to 2 retries, `_notify=True`, `client_id="h3c-server-batch"`)

- [ ] **Step 1: Write failing tests for storage, idempotency, pruning, step prep, targeted merge, `takes.busy`, and `delete_project`**

Create `tests/python/test_studio_batches.py` covering:
- `test_schema_creates_studio_batches_on_existing_db`: initializes DB via `studio_db.connect()`, verifies `studio_batches` table and all 3 indexes (`idx_studio_batches_state`, `idx_studio_batches_sequence`, `idx_studio_batches_request_key`) exist.
- `test_request_key_idempotent_replay_and_conflict`: inserts a batch with `request_key="rk-1"`, `request_digest="d1"` -> `created=True`; re-inserts same key+digest -> `(same_summary, False)` without `sequence_batch_active`; re-inserts same key with `"d2"` -> raises `BatchError` with `code="idempotency_conflict"`, `status=409`.
- `test_per_sequence_uniqueness_and_different_sequences_allowed`: active (`queued`/`running`/`paused`) batch on `"seq_a"` blocks a second batch on `"seq_a"` with `BatchError(code="sequence_batch_active", status=409)`, while `"seq_b"` succeeds.
- `test_terminal_transition_prunes_graph_and_retains_last_20`: creates 23 batches on `"seq_a"`, transitions each to `succeeded`, verifies `graph_json == "{}"` and `base_timeline_json == "{}"` on terminal rows, only 20 unkeyed terminal rows remain, and a keyed terminal row is retained within the 100-key window.
- `test_prepare_batch_step_bakes_trim_rolls_seed_and_validates_eligibility`:
  - Box with `trim_in=5`, `trim_out=40`, `frames=73`, `seed_mode="randomize"`, `seed=100` -> bakes visible frames (grid/exact snapping matching `timeline.py`), clears `trim_in`/`trim_out`, rebases patches, rolls distinct uint64 `seed`, sets `request={"render_box": 1, "unfreeze_ending": True, "defer_full_video": True}`, `changed=True`, returns structured `mutation`.
  - Box with `freeze`, `imported=True`, or `source_take` -> raises `BatchError(status=400)`.
  - Layer with inherited `seed_mode="randomize"` -> rolls layer seed only, sets `render_layer`.
  - Bridge with `bypass=True` -> raises `BatchError(status=400)`; non-bypassed kept bridge -> `render_bridge`, `changed=False`.
- `test_targeted_project_merge_preserves_concurrent_edits`: saves a 3-box project at rev 1; simulates user editing Box 3's prompt and adding a preview receipt to Box 1 (rev 2); calls `merge_step_mutation_to_project` with Box 2's rolled seed + baked trim -> verifies rev 3 has Box 2's new seed/frames AND preserves Box 3's prompt edit AND Box 1's preview receipt.
- `test_takes_busy_and_delete_project_batch_interaction`:
  - `takes.busy(folder)` returns `True` when sequence has a `queued` or `running` batch, `False` when `paused` or `succeeded`.
  - `project_store.delete_project(pid)` raises `ValueError(takes.BUSY)` while `running`/`queued`, succeeds and auto-cancels the batch when `paused`.

- [ ] **Step 2: Run tests to verify they fail**

Run:
```pwsh
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest discover -s tests/python -t . -p test_studio_batches.py -v
```
Expected: FAIL (`ModuleNotFoundError: No module named 'h3_continuity.studio_batches'`).

- [ ] **Step 3: Add `studio_batches` schema to `h3_continuity/studio_db.py`**

Add the `CREATE TABLE IF NOT EXISTS studio_batches (...)` and three `CREATE [UNIQUE] INDEX IF NOT EXISTS ...` statements from Spec §5.1 into `_SCHEMA_SQL` in `h3_continuity/studio_db.py` right before `PRAGMA user_version = 1;`.

- [ ] **Step 4: Implement storage, `prepare_batch_step`, and `merge_step_mutation_to_project` in `h3_continuity/studio_batches.py`**

Implement the Task 1 exports cleanly:
- Use `studio_db.connect()` / `studio_db.transaction()` with `json.dumps(..., ensure_ascii=False, allow_nan=False, separators=(",", ":"))`.
- In `prepare_batch_step`, reuse `timeline.GRID`, `timeline.MAX_FRAMES`, `timeline.snap_frames` and mirror `web/h3c_timeline_model.mjs:253-362` (`hasRenderableClipEdits`, `rebaseAfterLengthChange`, `commitClipEditsForRender`) and `web/h3c_timeline_editor.mjs:98-189` (`prepareBatchStep`), using `secrets.randbelow(2**64)` (or `random.getrandbits(64)`) as default `next_seed`.
- In `merge_step_mutation_to_project`, load latest project via `project_store.load_current(project_id)`, verify `sequence` matches, patch only the mutated keys on the target box (`frames`, `exact`, `trim_in`, `trim_out`, `patches`, `seed`) or layer (`seed`), and save via `project_store.save_current(..., expected_revision=latest["revision"], client_id="h3c-server-batch", _notify=True)` retrying up to 2 times on revision conflict.

- [ ] **Step 5: Wire `takes.busy` (`h3_continuity/takes.py`) and `delete_project` (`h3_continuity/project_store.py`)**

- In `h3_continuity/takes.py:busy(folder)`: after checking `_queue()`, look up `studio_batches.has_active_batch(folder)` (lazy import inside `busy` to avoid circular imports; catches `OSError`/`sqlite3.Error` conservatively? No — let DB lookup check matching sequence name via `os.path.basename(os.path.normpath(folder))` and `store.sequence_dir(continuity.sequences_root(), seq)` normalization, returning `True` if any `queued`/`running` batch targets that folder).
- In `h3_continuity/project_store.py:delete_project`: after `takes.busy(folder)` passes and deletion commits, call `studio_batches.cancel_paused_for_sequence(seq)` (only if no other project rows remain for `seq`, or always for `seq` when deleting that project if no other project shares `seq`).

- [ ] **Step 6: Run tests and verify they pass**

Run:
```pwsh
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest discover -s tests/python -t . -p test_studio_batches.py -v
```
Expected: All Task 1 tests PASS.

- [ ] **Step 7: Commit Task 1**

```bash
git add h3_continuity/studio_db.py h3_continuity/studio_batches.py h3_continuity/takes.py h3_continuity/project_store.py tests/python/test_studio_batches.py
git commit -m "feat(batches): add studio_batches SQLite persistence, lazy step prep, and busy guards"
```

---

### Task 2: `StudioBatchRunner` Coordinator, Startup Recovery, Scoped Cancel/Pause/Resume, & HTTP Routes

**Files:**
- Modify: `h3_continuity/studio_batches.py`
- Modify: `h3_continuity/routes.py:440-460, 1629-1720`
- Test: `tests/python/test_studio_batches.py`

**Interfaces:**
- Consumes: Task 1 exports in `h3_continuity/studio_batches.py`, `batch_plan.plan()`, `story_vram.enqueue_release_gate_if_needed()`, `PromptServer.instance` (`prompt_queue`, `trigger_on_prompt`, `node_replace_manager`, `send_sync`, `number`, `app`)
- Produces:
  - `active_sequence_prompts(instance, sequence: str, *, exclude_ids=()) -> list[str]`
  - `cancel_prompt(instance, prompt_id: str) -> bool`
  - `StudioBatchRunner(instance, *, poll_interval: float = 1.0, validator=None)` with async methods:
    - `start()`, `close()`, `recover_on_startup()`, `tick() -> bool`
    - `create_batch(body: dict, *, request_key: str | None = None) -> tuple[dict, bool]`
    - `list_batches(*, sequence: str | None = None, include_finished: bool = False) -> dict` (returns `{"ok": True, "batches": [...], "active_batch_id": str | None, "sequence_prompts": [...]}` when `sequence` given)
    - `get_batch(batch_id: str) -> dict`
    - `pause_batch(batch_id: str, *, immediate: bool = False) -> dict`
    - `resume_batch(batch_id: str) -> dict`
    - `cancel_batch(batch_id: str) -> dict`
  - `get_runner(instance=None) -> StudioBatchRunner`
  - HTTP routes in `h3_continuity/routes.py`:
    - `GET /h3c/timeline/batches`
    - `POST /h3c/timeline/batches`
    - `GET /h3c/timeline/batches/{id}`
    - `POST /h3c/timeline/batches/{id}/pause`
    - `POST /h3c/timeline/batches/{id}/resume`
    - `POST /h3c/timeline/batches/{id}/cancel`

- [ ] **Step 1: Write failing tests for `StudioBatchRunner` lifecycle, isolation, recovery, and HTTP routes**

Append tests to `tests/python/test_studio_batches.py` using a lightweight fake `PromptServer` + `FakePromptQueue` (implementing `mutex`, `currently_running`, `queue`, `history`, `put`, `delete_queue_item`, `interrupt_if_running`, `get_current_queue_volatile`, `get_history`, `trigger_on_prompt`, `node_replace_manager`, `send_sync`) and fake async `validator`:
- `test_steps_mode_executes_sequentially_with_unfreeze_and_defer_flags`: creates a 3-step batch (`box` with `unfreeze_ending=True`, `layer`, `bridge`), asserts Step 0 validates synchronously and enters `prompt_queue` with `defer_full_video=True` and `unfreeze_ending=True` and NO `client_id`, completes each prompt in fake history -> advances through Step 1 -> Step 2 (`defer_full_video=False`) -> `succeeded`, prunes `graph_json`, emits `h3c-batch-updated` with `step_completed=True`.
- `test_unrendered_mode_resolves_lazily_and_finishes_early_when_zero_remain`: creates `mode="unrendered"` batch with 3 slots; mocks `batch_plan.plan` returning 2 unrendered items then 1 then 0 -> verifies Step 0 prepares lazily with `defer_full_video=True`, Step 1 sets `defer_full_video=False` (since remaining == 1), and after Step 1 completes (0 remain) remaining slot is marked `skipped` and batch transitions to `succeeded`.
- `test_validation_failure_rolls_back_step_mutation_and_marks_failed`: Step 0 succeeds; Step 1 has `seed_mode="randomize"` and fake validator returns invalid -> verifies `base_timeline_json` and saved project keep the original seed (rollback), batch transitions to `failed` with extracted error, and Step 2 is never submitted.
- `test_fifo_across_workflows_and_scoped_cancel_and_ad_hoc_interleaving_preserve_other_workflows`:
  - Creates Batch A (`seq_a`, 2 steps) -> `running` (Step 0 in `prompt_queue`).
  - Creates Batch B (`seq_b`, 2 steps) -> `queued` (Step 0 validated synchronously, NOT yet in `prompt_queue`).
  - External Workflow C puts an ad-hoc prompt `adhoc-1` into `prompt_queue`.
  - `active_sequence_prompts(server, "seq_c")` returns `["adhoc-1"]` and excludes Batch A's prompt.
  - Cancels Batch A -> asserts ONLY Batch A's `prompt_id` was removed/interrupted (`adhoc-1` remains untouched in `prompt_queue`), and next `tick()` promotes Batch B to `running`!
- `test_graceful_pause_vs_immediate_pause_and_resume_refreshes_project_and_rejects_deleted_or_frozen_step`:
  - Graceful `pause(immediate=False)` while Step 0 is executing on GPU lets Step 0 finish, then pauses at `current_index=1` without submitting Step 1; `pause(immediate=True)` interrupts Step 0 and pauses at `current_index=0`.
  - While paused, user edits Step 1's prompt in `project_store` -> `resume()` refreshes `base_timeline_json` and submits Step 1 with the edited prompt!
  - While paused, user deletes (or freezes) Step 1 in `project_store` -> `resume()` raises `BatchError(status=409)` naming Step 1 and leaves batch `paused`.
- `test_startup_recovery_pauses_without_auto_submitting_and_resumes_at_current_step`: inserts a `running` batch (at `current_index=1`, `current_prompt_id="old-pid"`) and a `queued` batch directly into SQLite -> creates a fresh `StudioBatchRunner` -> calls `recover_on_startup()` -> verifies both are `paused` with `pause_reason="server_restarted"`, `current_prompt_id=None`, Step 1 reset to `pending`, `prompt_queue` is empty -> `resume_batch` resumes cleanly at `current_index=1`.
- `test_missing_from_queue_requires_two_strikes_before_cancelling`: prompt disappears from queue and isn't in history -> tick 1 keeps `running`, tick 2 transitions to `cancelled` with `code="removed_from_queue"`.
- `test_http_routes_end_to_end`: exercises all 6 aiohttp route handlers (`GET/POST /h3c/timeline/batches`, `GET /{id}`, `POST /{id}/pause|resume|cancel`) including `Idempotency-Key` header replay (`200`), `409` sequence conflict, `404` unknown id, and `422` validation failure.

- [ ] **Step 2: Run tests to verify they fail**

Run:
```pwsh
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest discover -s tests/python -t . -p test_studio_batches.py -v
```
Expected: FAIL (`ImportError: cannot import name 'StudioBatchRunner'`).

- [ ] **Step 3: Implement `StudioBatchRunner`, `cancel_prompt`, and `active_sequence_prompts` in `h3_continuity/studio_batches.py`**

Implement Spec §5.2–§5.3 cleanly:
- Keep SQLite reads/writes inside `asyncio.to_thread(...)` so the aiohttp event loop never blocks, while protecting state transitions under `self._lock`.
- Inspect `prompt_queue` atomically under `prompt_queue.mutex` (`get_current_queue_volatile()` + `get_history(prompt_id)`).
- Invoke `story_vram.enqueue_release_gate_if_needed(...)` before `prompt_queue.put(...)`.
- In `cancel_prompt`, remove pending items via `delete_queue_item` and interrupt running items via `interrupt_if_running(prompt_id)` (with safe single-owner fallback if `interrupt_if_running` is absent).
- Broadcast `h3c-batch-updated` with `sid=None` on every state change / step advancement.

- [ ] **Step 4: Register the 6 routes and startup/cleanup hooks in `h3_continuity/routes.py`**

Add async handlers (`timeline_batches_list`, `timeline_batches_create`, `timeline_batch_get`, `timeline_batch_pause`, `timeline_batch_resume`, `timeline_batch_cancel`) and register them in `register()`, attaching `on_startup` / `on_cleanup` hooks for `studio_batches.get_runner(instance)` guarded by `hasattr(instance, "app")` (matching `timeline_api/routes.py:168-177`).

- [ ] **Step 5: Run tests to verify they pass**

Run:
```pwsh
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest discover -s tests/python -t . -p test_studio_batches.py -v
```
Expected: All Task 1 + Task 2 tests PASS.

- [ ] **Step 6: Commit Task 2**

```bash
git add h3_continuity/studio_batches.py h3_continuity/routes.py tests/python/test_studio_batches.py
git commit -m "feat(batches): add StudioBatchRunner coordinator, recovery, and HTTP routes"
```

---

### Task 3: Pure Frontend Batch Client (`web/h3c_batch_client.mjs`) & Per-Prompt Render Watch (`web/h3c_render_watch.mjs`)

**Files:**
- Create: `web/h3c_batch_client.mjs`
- Modify: `web/h3c_render_watch.mjs:1-99`
- Create: `tests/web/batch_client.test.mjs`

**Interfaces:**
- Produces in `web/h3c_batch_client.mjs` (pure ESM, zero ComfyUI imports):
  - `BATCHES_URL = '/h3c/timeline/batches'`
  - `isBatchBlocking(batch) -> boolean` (`state` in `queued | running | paused`)
  - `isBatchActive(batch) -> boolean` (`state` in `queued | running`)
  - `isBatchPaused(batch) -> boolean` (`state === 'paused'`)
  - `isBatchNotice(batch) -> boolean` (`state === 'paused'`, `state === 'failed'`, or `state === 'cancelled'` with error code `'interrupted'` or `'removed_from_queue'`)
  - `listBatches(fetchImpl, {sequence, includeFinished} = {}) -> Promise<{ok, batches, active_batch_id, sequence_prompts}>`
  - `createBatch(fetchImpl, payload, {requestKey} = {}) -> Promise<batch>` (throws `Error` with `.status`, `.code`, `.batch` on non-ok)
  - `getBatch(fetchImpl, id) -> Promise<batch>`
  - `pauseBatch(fetchImpl, id, {immediate = false} = {}) -> Promise<batch>`
  - `resumeBatch(fetchImpl, id) -> Promise<batch>`
  - `cancelBatch(fetchImpl, id) -> Promise<batch>`
  - `batchProgressText(batch, watch) -> string | null` (exact copy patterns from Spec §5.5; merges `step X of Y` ONLY when `watch?.running && watch.promptId && watch.promptId === batch.current_prompt_id`)
- Produces in `web/h3c_render_watch.mjs`:
  - `idleWatch()` includes `promptId: null`
  - `watchEvent(watch, type, detail)` tracks `promptId` from `execution_start`, `progress`, `execution_success`, `execution_error`, `execution_interrupted`, and `executing`
  - `watchForPrompt(watch, promptIds) -> watch` (preserves `watch.turn` unconditionally; exposes `running`/`step`/`total`/`preview`/`failure`/`stopped` only when `watch.promptId` is in `promptIds`, else returns an idle scoped copy with `remaining: 0`)

- [ ] **Step 1: Write failing tests in `tests/web/batch_client.test.mjs`**

Test:
- All 6 HTTP client helpers (URLs, query params, HTTP method, JSON body, `Idempotency-Key` header, error propagation with `.status`/`.code`/`.batch`).
- `batchProgressText` for every state: `running` with matching `watch.promptId` (shows `step X of Y`), `running` with *non-matching* `watch.promptId` (omits unrelated workflow's step count), `running` with `pause_requested: true`, `queued`, `paused` (`user_paused` vs `server_restarted`), `failed`, `cancelled` (`interrupted` / `removed_from_queue` vs user `cancelled`), `succeeded` -> `null`.
- `watchEvent` tracks `promptId` through `execution_start` -> `progress` -> `execution_success` / `execution_error` / `execution_interrupted`.
- `watchForPrompt(watch, new Set(['p-a']))`:
  - Returns full live `running`/`step`/`total`/`preview` when `watch.promptId === 'p-a'`.
  - Returns idle (`running: false, preview: null, failure: null`) when `watch.promptId === 'p-b'` (unrelated workflow!).
  - Always preserves `turn: true` when `watch.turn === true` (`H3C_StoryTurn`).

- [ ] **Step 2: Run test to verify it fails**

Run: `node --test tests/web/batch_client.test.mjs`
Expected: FAIL (`Cannot find module '../../web/h3c_batch_client.mjs'`).

- [ ] **Step 3: Implement `web/h3c_batch_client.mjs` and update `web/h3c_render_watch.mjs`**

Implement the exact exports above. Keep existing `watchEvent`, `progressText`, and `liveBadge` contracts backwards-compatible so existing `tests/web/queue_feed.test.mjs` continues passing.

- [ ] **Step 4: Run tests to verify they pass**

Run: `node --test tests/web/batch_client.test.mjs tests/web/queue_feed.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit Task 3**

```bash
git add web/h3c_batch_client.mjs web/h3c_render_watch.mjs tests/web/batch_client.test.mjs
git commit -m "feat(web): add pure BatchClient and prompt-scoped watchForPrompt"
```

---

### Task 4: Studio UI, `TimelineHost`, `TimelineEditor`, & Node Face Integration

**Files:**
- Modify: `web/h3c_timeline.js` (`captureBatchGraph`, `queue`, `queueSteps`, `stop`, `pauseBatch`, `resumeBatch`, `syncServerBatch`, `watch()`, `progress()`, `feeding()`, `batchActive()`, `newProjectBusy()`, `onRemoved`, `setup()` `h3c-batch-updated` listener)
- Modify: `web/h3c_timeline_editor.mjs` (`submit()` skip upfront trim/seed mutation for multi-step `Render all`; `renderHead()`, `renderPanelInfo()`, `queueBatchTarget()`, `queueBridge()` respect `feeding()` vs `batchActive()`)
- Modify: `web/h3c_studio.mjs` (scoped `watchForPrompt` for progress/preview/Stop; add Pause / Resume / Cancel batch controls in activity bar; update Stop tooltip)
- Modify: `web/h3c_timeline_face.mjs` (display batch status + compact Pause / Resume / Stop buttons on canvas node face)
- Test: `tests/web/batch_render.test.mjs`, `tests/web/studio_tabs.test.mjs`

**Interfaces:**
- Consumes: Task 3 exports from `web/h3c_batch_client.mjs` and `web/h3c_render_watch.mjs`; Task 2 HTTP routes `/h3c/timeline/batches*` and WebSocket event `h3c-batch-updated`
- Produces:
  - `TimelineHost` methods/getters:
    - `feeding() -> boolean` (server batch `queued|running|paused` OR legacy `this.feed`)
    - `batchActive() -> boolean` (server batch `queued|running` OR legacy `this.feed`)
    - `batchState() -> object | null` (`this.serverBatch`)
    - `watch() -> WatchState` (scoped via `watchForPrompt(watch, this.ownedPromptIds())`)
    - `pauseBatch({immediate = false} = {})`, `resumeBatch()`, scoped `stop()`
    - `syncServerBatch()`
  - `TimelineEditor` host hooks: `host.batchActive?.()`, `host.feeding?.()`, `host.batchState?.()`, `host.pauseBatch?.()`, `host.resumeBatch?.()`

- [ ] **Step 1: Write failing JS tests in `tests/web/batch_render.test.mjs` and `tests/web/studio_tabs.test.mjs`**

Add tests covering:
- `editor.submit(3)` for whole-sequence `Render all` (`box == null, bridge == null, layer == null, patch == null`, non-managed) does **NOT** mutate clip trims or randomize seeds upfront in the browser, while single-clip `submit(1, 1)` still commits trims/random seed locally before direct `/prompt`.
- Editor render gating: while `host.feeding()` is true (`paused`), `Render` / `Render next` are disabled while `Generate clip` (`boxRenderButton` / `queueBatchTarget` / `queueBridge`) stays **enabled**; while `host.batchActive()` is true (`running`/`queued`), single-clip Generate is also disabled.
- Studio activity bar (`Studio.refresh()`):
  - When `host.batchState()` is `running`: shows batch progress text, shows **Pause** and **Stop** buttons, hides **Resume**.
  - When `host.batchState()` is `paused` (`server_restarted`): shows amber restart notice (`h3cx-progress-warn`), shows **Resume** and **Cancel batch** buttons, hides **Pause**.
  - When another workflow is running (`watchForPrompt` returns idle and `host.batchState()` is null): Studio shows no progress, no live preview, and hides Stop.
  - Stop button tooltip reflects scoped cancellation (no longer claims to clear all pending ComfyUI queue items).
- `TimelineFace.update(...)`: renders Pause / Resume / Stop actions on the node face when a server batch is active or paused, and hides them when idle.
- Scoped stop & non-blocking `newProjectBusy` behavior (unit-tested via extracted pure helper or host contract test in `tests/web/batch_client.test.mjs` / `tests/web/batch_render.test.mjs`): cancelling a server batch calls `POST /h3c/timeline/batches/{id}/cancel`; cancelling direct runs calls `POST /queue {delete: ownIds}` + `POST /interrupt {prompt_id}` and never calls `clearItems('queue')` or untargeted `interrupt()`.

- [ ] **Step 2: Run JS tests to verify they fail**

Run: `node --test tests/web/batch_render.test.mjs tests/web/studio_tabs.test.mjs`
Expected: FAIL on the new assertions.

- [ ] **Step 3: Wire `TimelineHost` in `web/h3c_timeline.js`**

- Add `this.serverBatch = null`, `this.ownPromptIds = new Set()`, `this._batchDismissedAt = 0`.
- Extract `captureBatchGraph()` (reusing `app.graphToPrompt`, `captureTimelineId`, `saveWorkflowSnapshot`, `videoOutputs`, `isolateVideoPrompt`, returning `{prompt, outputs, workflow, timeline_node, base_timeline, context_frames}`).
- Route `queueSteps(steps)` (`steps.length >= 2`) to `createBatch(..., {mode: 'steps', ...})` and `queue(count)` (`!this.project && count >= 2 && box == null && bridge == null && layer == null && patch == null && options?.flatten == null`) to `createBatch(..., {mode: 'unrendered', steps: Array.from({length: count}, (_, i) => ({kind: 'next', label: `Run ${i + 1}`, defer_full_video: i < count - 1})), ...})`.
- For direct `/prompt` runs (`postRun`), add returned `promptId` to `this.ownPromptIds` (and remove on `RUN_ENDS` for that `promptId`).
- Implement `syncServerBatch()` calling `listBatches` for `this.sequenceName()`, updating `this.serverBatch` and merging `sequence_prompts` into `this.ownPromptIds`; call on mount, `onConfigure`, `switchProject`, `openStudio`, `visibilitychange` (visible), and when `execution_start` fires with an unrecognized `prompt_id`.
- Register `api.addEventListener('h3c-batch-updated', ...)` in `setup()`: match mounted hosts by `host.sequenceName() === detail.sequence`, update `host.serverBatch`, trigger `host.schedule(0, {force: true})` on `detail.step_completed` or terminal transition, call `host.editor.renderHead()` + `host.showProgress()`.
- Implement `ownedPromptIds()`, scoped `watch()`, `progress()` (merging `batchProgressText(this.serverBatch, watch)` when `this.serverBatch` is active/paused/notice), scoped `stop()`, `pauseBatch()`, `resumeBatch()`, non-blocking `newProjectBusy()` (checks `this.ownPromptIds.size > 0` / `this.submitting` / story jobs, NOT `this.serverBatch` or global `watch.running`), and `this.feed?.close()` in `onRemoved`.

- [ ] **Step 4: Update `web/h3c_timeline_editor.mjs`, `web/h3c_studio.mjs`, and `web/h3c_timeline_face.mjs`**

- `web/h3c_timeline_editor.mjs`:
  - In `submit()`: skip the upfront trim/seed mutation loop when `!this.host.isManaged?.() && count >= 2 && box == null && bridge == null && layer == null && patch == null && options?.flatten == null` (server prepares each step lazily).
  - Gate `Render` / `Render next` on `this.host.feeding?.()`; gate single-clip/layer/bridge/patch Generate (`boxRenderButton`, `queueBatchTarget`, `queueBridge`) on `this.host.batchActive?.()`.
- `web/h3c_studio.mjs`:
  - Add `this.pauseButton` (`Pause` -> `host.pauseBatch()`), `this.resumeButton` (`Resume` -> `host.resumeBatch()`, primary style), and `this.cancelBatchButton` (`Cancel batch` -> `host.stop()`) to the activity bar alongside `this.stopButton`.
  - Update `this.stopButton` tooltip to scoped wording (`"Stop this workflow’s active render or batch without affecting other workflows"`).
  - Use `host.watch()` (which is already prompt-scoped!) for `progressEl`, `stopButton.hidden`, and `refreshPlayer(watch)`.
  - Update `_syncActivityVisibility()` to include `pauseButton`, `resumeButton`, and `cancelBatchButton`.
- `web/h3c_timeline_face.mjs`:
  - Accept optional `pauseBatch`, `resumeBatch`, `stopBatch` callbacks and `batchState` in `update(...)`; render compact Pause / Resume / Stop buttons cleanly when a server batch is active or paused, and add `h3ct-face-warn` styling for paused/failed notices.

- [ ] **Step 5: Restamp module versions and run full web JS test suite**

Run:
```pwsh
node tools/module_versions.mjs --write
node tools/module_versions.mjs --check
node --test tests/web/batch_client.test.mjs tests/web/batch_render.test.mjs tests/web/studio_tabs.test.mjs tests/web/queue_feed.test.mjs
```
Expected: `module_versions --check` PASS and all web test suites PASS.

- [ ] **Step 6: Commit Task 4**

```bash
git add web/h3c_timeline.js web/h3c_timeline_editor.mjs web/h3c_studio.mjs web/h3c_timeline_face.mjs web/h3c_batch_client.mjs web/h3c_render_watch.mjs tests/web/batch_render.test.mjs tests/web/studio_tabs.test.mjs tests/web/batch_client.test.mjs
git commit -m "feat(studio): wire server batch execution, scoped Stop, and Pause/Resume UI"
```

---

### Task 5: MCP Adapter Parity, `coverage.json`, & Documentation / Skills Sync

**Files:**
- Modify: `mcp_adapter/src/h3c_mcp/context.py:33-41`
- Modify: `mcp_adapter/src/h3c_mcp/tools/jobs.py:1-124`
- Modify: `mcp_adapter/src/h3c_mcp/tools/timeline.py:1718-1790`
- Modify: `mcp_adapter/src/h3c_mcp/jobs.py:435-610`
- Modify: `h3_continuity/agent_api/coverage.json`
- Modify: `docs/MCP.md`
- Modify: `guide/automation/mcp.md`
- Modify: `guide/build/timeline.md`
- Modify: `skills/h3-continuity-api/SKILL.md`
- Create: `mcp_adapter/tests/test_server_batches.py`

**Interfaces:**
- Consumes: Task 2 HTTP routes `/h3c/timeline/batches*`
- Produces:
  - `JobHandle.kind`: `Literal['managed', 'video', 'story', 'still', 'reference', 'batch']`
  - `h3_batch_jobs(action: Literal['list', 'get', 'pause', 'resume', 'cancel'], batch_id: str | None = None, sequence: str | None = None, immediate: bool = False, include_finished: bool = False) -> dict[str, Any]`
  - `h3_job_status` / `h3_cancel_job` / `h3_resume_job` handle `JobHandle(kind='batch', id=...)` directly via `/h3c/timeline/batches/{id}*` (no local receipt required)
  - `h3_plan_video(..., server_batch: bool = False)` and `h3_render_video(..., server_batch: bool = False)` (strictly `native`, `selection.kind == 'all'`, `takes_count == 1`; blocker check when `include_outdated=False`; forwards `request_key` to `POST /h3c/timeline/batches`; returns `JobHandle(kind='batch', id=...)`)

- [ ] **Step 1: Write failing MCP tests in `mcp_adapter/tests/test_server_batches.py`**

Test:
- `test_batch_jobs_list_get_pause_resume_cancel`: verifies all 5 actions call the exact HTTP routes and validate required `batch_id` on `get`/`pause`/`resume`/`cancel` without requiring dummy `target`.
- `test_job_status_cancel_resume_handle_batch_directly_without_receipt`: calls `h3_job_status`, `h3_cancel_job`, and `h3_resume_job` with `JobHandle(kind='batch', id='b-123')` on an empty `ReceiptStore` -> succeeds directly against `/h3c/timeline/batches/b-123*`; verifies `wait_seconds` stops waiting as soon as `state == 'paused'`.
- `test_plan_and_render_video_server_batch_forwards_request_key_and_handles_replay`:
  - `h3_plan_video(..., server_batch=True, include_outdated=False)` calls `/h3c/timeline/batch-plan` and includes `batch_plan` in `plan_sha256`.
  - Rejects `server_batch=True` with `managed` target, `takes_count=2`, or `selection.kind='boxes'` (`unsupported_target_operation`).
  - Rejects `server_batch=True, include_outdated=False` when `skip_outdated_blocked.blocked` is True.
  - Submits `POST /h3c/timeline/batches` with `request_key` (for both `include_outdated=True` -> `mode='steps'` and `include_outdated=False` -> `mode='unrendered'`, including 1-step plans) and returns `JobHandle(kind='batch', id=...)`; replaying with the same `request_key` returns the same batch cleanly.

- [ ] **Step 2: Run MCP tests to verify they fail**

Run: `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -p test_server_batches.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement MCP adapter updates**

- Update `mcp_adapter/src/h3c_mcp/context.py`, `mcp_adapter/src/h3c_mcp/tools/jobs.py`, `mcp_adapter/src/h3c_mcp/tools/timeline.py`, and `mcp_adapter/src/h3c_mcp/jobs.py` per Spec §5.6, keeping `mcp_adapter/` strictly free of ComfyUI/`torch`/`folder_paths`/`av` imports and declaring all invoked `"METHOD /path"` strings in `@studio_tool(..., routes=(...))`.

- [ ] **Step 4: Update `coverage.json`, docs, and skills**

- Add all 6 routes to `h3_continuity/agent_api/coverage.json` as `"status": "mcp_covered"` with exact matching `"tools"` arrays.
- Document `h3_batch_jobs` (and all 5 `Literal` actions), `JobHandle(kind='batch')`, and `server_batch` in `docs/MCP.md`, `guide/automation/mcp.md`, `guide/build/timeline.md`, and `skills/h3-continuity-api/SKILL.md`.

- [ ] **Step 5: Run full verification suite across all gates**

Run:
```pwsh
# 1. Module version check
node tools/module_versions.mjs --check

# 2. All JS/web tests (and full `node tests/run.mjs` across JS + host Python)
node --test tests/js/*.test.mjs tests/web/*.test.mjs

# 3. Host Python batch tests + MCP coverage guardrail
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest discover -s tests/python -t . -p test_studio_batches.py -v
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest discover -s tests/python -t . -p test_batch_render_outdated.py -v
python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v

# 4. Standalone MCP adapter + bidirectional docs/coverage parity tests
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v

# 5. Strict MkDocs build
uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site
```
Expected: ALL suites PASS with zero errors/warnings.

- [ ] **Step 6: Commit Task 5**

```bash
git add mcp_adapter/ h3_continuity/agent_api/coverage.json docs/MCP.md guide/automation/mcp.md guide/build/timeline.md skills/h3-continuity-api/SKILL.md
git commit -m "feat(mcp,docs): expose server batch runner tools, coverage, and docs parity"
```
