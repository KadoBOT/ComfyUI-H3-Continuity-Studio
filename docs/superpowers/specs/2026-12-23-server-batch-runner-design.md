# Server-Side Studio Batch Runner & Cross-Workflow Isolation — Design Specification

Date: 2026-12-23  
Status: Ready for Approval (Builder Check passed & incorporated)

## 1. Intent & Why

Multi-hour Studio batch renders (100–200+ clips, video layers, and bridges) currently rely on the browser-side `QueueFeed` (`web/h3c_queue_feed.mjs`, hosted in `TimelineHost.feed` inside `web/h3c_timeline.js`). This architecture has three structural failure modes when a user works across workflows or browser tabs:

1. **Browser-memory coupling:** The remaining step queue lives exclusively in one browser tab's memory, and every subsequent step calls `app.graphToPrompt()` on whichever workflow canvas happens to be active in ComfyUI. Reloading, closing, discarding (Chrome Memory Saver), or switching to another workflow tab destroys the batch or causes Step `i+1` to snapshot the wrong workflow.
2. **Shared WebSocket `clientId`:** Opening or duplicating another ComfyUI tab with the same `window.name` / `sessionStorage` `clientId` causes ComfyUI (`server.py`) to drop the older tab's WebSocket socket.
3. **Global Stop & global progress:** Clicking Stop in `TimelineHost.stop()` (`web/h3c_timeline.js`) calls global `api.clearItems('queue')` and global `api.interrupt()` (with no `prompt_id`), clearing and interrupting *other* workflows' queued work. Meanwhile, `watch` (`web/h3c_render_watch.mjs`) is page-global without `prompt_id` attribution, so an unrelated workflow tab can display another workflow's render progress.

Moving Studio batch orchestration onto the ComfyUI server — backed by SQLite persistence in `studio.sqlite3` — removes all UI lifecycle dependence after submission, survives browser closes, tab switches, and ComfyUI restarts (recovering safely as `paused`), and enforces strict per-workflow isolation including scoped Stop, Pause, and Resume.

## 2. Goals, Non-Goals, & Anti-Goals

### Goals
- **Server-owned batch execution:** Move all multi-step Studio batch renders (`Render all` unrendered batches and ordered outdated+unrendered batches from the review dialog) onto a ComfyUI server coordinator (`h3_continuity/studio_batches.py`) backed by `studio.sqlite3`.
- **Frozen per-batch workflow graph:** Capture a workflow's isolated API prompt graph (`prompt`, `outputs`, `timeline_node`, `workflow` PNG metadata, `context_frames`, `project_id`, `sequence`) once at submission time; never call `app.graphToPrompt()` again for subsequent steps.
- **Cross-workflow isolation & fair GPU sharing:**
  - At most **one** non-terminal (`queued` / `running` / `paused`) batch per `sequence`. Multiple tabs viewing the same sequence observe and control the same live server batch and cannot double-queue it.
  - Different workflows/sequences may each have their own server batch; batches execute **FIFO** on the server with **at most one active server-batch prompt** in ComfyUI's `prompt_queue` at a time.
  - Because only 1 batch prompt sits in `prompt_queue`, ad-hoc renders triggered in Workflow B (manual ComfyUI Queue Prompt, single-clip Generate, still generation) naturally slot into ComfyUI's queue right after Workflow A's active clip, and Workflow A's batch resumes automatically afterward.
  - Users can switch stories in Studio (`switchProject` / `newProject`) while a server batch runs on Story A; Story A's batch continues undisturbed on the server.
- **Scoped Stop / Pause / Cancel & per-sequence attribution:**
  - Stopping a batch cancels **only** that batch and its own `current_prompt_id` via `prompt_queue.delete_queue_item` + `prompt_queue.interrupt_if_running(prompt_id)`.
  - Stopping a single non-batch render cancels **only** prompts belonging to that sequence/host via `POST /queue {"delete": [...]}` and `POST /interrupt {"prompt_id": ...}` — never calling global queue clear or un-targeted global interrupt.
  - Progress and live viewer previews in `TimelineHost` / `Studio` attribute live ComfyUI step progress (`step X of Y`) to a host only when the running `prompt_id` belongs to that sequence (via its server batch, `ownPromptIds`, or server-detected active non-batch prompts matching `sequence`), while keeping `H3C_StoryTurn` holds (`watch.turn`) visible.
- **Unified lazy per-step trim & seed preparation on the server:** For **both** `mode = "steps"` and `mode = "unrendered"`, trim-baking (`trim_in`/`trim_out` -> `frames`) and random seed allocation (`seed_mode == 'randomize'` or `seed is None`) happen lazily on the server right before each step is submitted (never upfront in the browser for clips 2..N), with pre-enqueue rollback on validation failure and targeted field-level write-back to `project_store` so concurrent edits to other clips or guides are never clobbered.
- **Crash/restart safety with Pause/Resume:** Persist batches in `studio.sqlite3`. On ComfyUI startup, any unfinished `running`/`queued` batch recovers as **`paused`** (never auto-starting GPU work on boot) with one-click **Resume** and **Cancel** in Studio UI and MCP.
- **Full MCP & documentation parity:** Expose all new `/h3c/timeline/batches*` routes through typed MCP tools (`h3_batch_jobs`, `JobHandle(kind='batch')` support in `h3_job_status` / `h3_cancel_job` / `h3_resume_job`, and `server_batch: bool = False` on `h3_plan_video` / `h3_render_video`), update `coverage.json`, `docs/MCP.md`, `guide/automation/mcp.md`, `guide/build/timeline.md`, and `skills/h3-continuity-api/SKILL.md`.

### Non-Goals
- Replacing or altering the Managed Timeline API (`/h3c/api/v1`, `h3_continuity/timeline_api/jobs.py`, `records.sqlite3`). Managed API projects continue to use their existing `TimelineAPI` job loop unchanged.
- Routing single-step (`total == 1`) direct Studio renders or multi-take (`queueBatchTarget`) single-clip renders through `studio_batches` (they continue posting directly to `/prompt` for zero overhead, while gaining scoped `prompt_id` tracking and sequence-matched hydration for Stop and progress attribution).
- Moving `StillBatchClient` or `ReferenceClient` onto the server (separate scope).
- Deleting `web/h3c_queue_feed.mjs` (keep exported for backwards compatibility and unit test stability).

### Anti-Goals
- **Never** auto-start GPU execution on ComfyUI startup without explicit user Resume.
- **Never** issue global `api.clearItems('queue')` or un-targeted `api.interrupt()` from Studio Stop.
- **Never** overwrite concurrent user edits, generated still guides, or approved references when a running batch writes back a single clip's baked trim or rolled random seed.
- **Never** double-submit an ambiguous prompt whose outcome is unconfirmed; on crash recovery, resume retries from `current_index` only after ComfyUI's fresh boot guarantees the previous process's in-memory `prompt_queue` is gone.
- **Never** bloat `studio.sqlite3` with unbounded historical 4–5 MB workflow graphs — strip `graph_json` and `base_timeline_json` upon reaching terminal states and prune old terminal history rows.

## 3. Constraints

- **Arbitrary ComfyUI workflows:** Must work with any user workflow graph containing an `H3C_Timeline` node (custom nodes, linked resolution widgets such as `OrreryRenderConfig`, multi-output graphs, `OrreryRefinementResult`, `H3C_SaveSegment`, `VHS_VideoCombine`, etc.), preserving `outputs_to_execute` (`partial_execution_targets`) and `extra_pnginfo.workflow`.
- **Windows + SQLite discipline:** Use `h3_continuity/studio_db.py`'s short-lived connections (`connect()` / `transaction()` with `BEGIN IMMEDIATE`, WAL mode, `PRAGMA busy_timeout=5000`, `RLock` per DB path) so Windows temp-dir cleanup and concurrent HTTP/background tasks never leak handles or raise `database is locked`.
- **ComfyUI prompt queue internals:** Inspect `PromptServer.instance.prompt_queue` directly in Python (`get_current_queue_volatile()` + `get_history(prompt_id)` under `prompt_queue.mutex`) rather than self-HTTP requests, and invoke `story_vram.enqueue_release_gate_if_needed(...)` before enqueueing each GPU prompt so resident local Story LLMs release VRAM cleanly.
- **MCP adapter isolation (`AGENTS.md`):** Zero ComfyUI/`torch`/`folder_paths`/`av` imports inside `mcp_adapter/`, resilient startup when ComfyUI is offline, and strict route/doc/test parity (`test_mcp_coverage_guardrail.py`, `mcp_adapter/tests`, `mkdocs build --strict`, `node tools/module_versions.mjs --check`).

## 4. Approaches Considered

### Approach A — Dedicated Studio Batch Runner on the ComfyUI Server (`h3_continuity/studio_batches.py` + `studio.sqlite3`) *(Selected)*
A focused server-side batch coordinator backed by a `studio_batches` table in `studio.sqlite3` and an `asyncio` background task attached to `PromptServer.instance.app.on_startup` / `on_cleanup`. The browser captures the isolated workflow graph once at click time and submits `{sequence, project_id, mode, steps, prompt, outputs, workflow, base_timeline}` to `/h3c/timeline/batches`. The server validates Step 0 synchronously, runs steps sequentially with lazy Python trim/seed prep, broadcasts `h3c-batch-updated` over WebSocket, provides scoped Pause/Resume/Cancel, and recovers unfinished jobs as `paused` on ComfyUI restart.

- **Pros:** Works with arbitrary ComfyUI workflows with zero profile restrictions; preserves lazy per-step trim/seed prep; true cross-workflow isolation; survives browser closes, tab switches, and ComfyUI restarts; clean separation from Managed API.
- **Cons:** Introduces a second server job coordinator alongside `timeline_api/jobs.py` and mirrors lazy trim/seed preparation in Python (~400–500 lines total).

### Approach B — Route Studio Batches Through the Managed Timeline API (`h3_continuity/timeline_api/jobs.py`)
Auto-register Studio workflows as Managed API profiles/projects in `records.sqlite3` and submit batches to `/h3c/api/v1/projects/{id}/jobs`.

- **Why rejected:** `timeline_api/native_queue.py:admission()` blocks normal `/prompt` runs on Managed API sequences, `timeline_api/profiles.py` restricts workflow topology and settings, and Managed API does not support `render_layer`, `unfreeze_ending`, arbitrary multi-output graphs, or lazy per-step trim/seed edits without eroding its strict external contract.

### Approach C — Dumb Server Feeder with Client Pre-Baked Steps
Browser pre-bakes trims and random seeds for all N steps upfront and uploads a template + N pre-baked timeline strings for a thin server loop to submit verbatim.

- **Why rejected:** Violates lazy per-step preparation — if clip 10 fails (e.g. OOM), clips 11–140 would already have trims permanently baked and random seeds overwritten before running, and pausing to edit a later clip would leave stale pre-baked steps.

**Decision:** Approach A was selected by the user ("go with the most scalable one, the recommended" / "LGTM").

## 5. Detailed Architecture (Approach A)

### 5.1 SQLite Schema (`h3_continuity/studio_db.py`)

Add the `studio_batches` table to `_SCHEMA_SQL` in `studio_db.py` (idempotent `CREATE TABLE IF NOT EXISTS`, automatically created on existing `studio.sqlite3` databases when `_ensure_schema` runs):

```sql
CREATE TABLE IF NOT EXISTS studio_batches (
    id TEXT PRIMARY KEY,
    sequence TEXT NOT NULL,
    project_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,                  -- queued | running | paused | succeeded | failed | cancelled
    mode TEXT NOT NULL,                   -- steps | unrendered
    timeline_node TEXT NOT NULL,
    context_frames INTEGER NOT NULL DEFAULT 39,
    total_steps INTEGER NOT NULL,
    current_index INTEGER NOT NULL DEFAULT 0,
    completed_steps INTEGER NOT NULL DEFAULT 0,
    current_prompt_id TEXT,
    pause_requested INTEGER NOT NULL DEFAULT 0,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    pause_reason TEXT NOT NULL DEFAULT '',
    request_key TEXT,                     -- optional idempotency key (MCP / retries)
    request_digest TEXT,                  -- canonical SHA-256 of request payload for request_key
    error_json TEXT,                      -- {"code", "message", "node_id"?, "node_type"?, "step_index"?}
    steps_json TEXT NOT NULL,             -- JSON list of step dicts with per-step state/prompt_id/error
    graph_json TEXT NOT NULL,             -- {"prompt": {...}, "outputs": [...], "workflow": {...} | null}
    base_timeline_json TEXT NOT NULL,     -- Current timeline JSON string carried by the batch
    created REAL NOT NULL,
    updated REAL NOT NULL,
    finished REAL
);
CREATE INDEX IF NOT EXISTS idx_studio_batches_state ON studio_batches(state, created ASC);
CREATE INDEX IF NOT EXISTS idx_studio_batches_sequence ON studio_batches(sequence, updated DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_studio_batches_request_key
    ON studio_batches(request_key) WHERE request_key IS NOT NULL AND request_key != '';
```

**Storage, idempotency, & pruning policy (builder calls marked):**
- Terminal states: `succeeded`, `failed`, `cancelled`.
- Non-terminal states: `queued`, `running`, `paused`.
- **Server-side idempotency (`request_key`):** *(Design call)* When `POST /h3c/timeline/batches` supplies `request_key` (body field or `Idempotency-Key` header), check inside `studio_db.transaction()` before per-sequence uniqueness:
  - If `request_key` exists with matching `request_digest`, return `200` with that existing batch summary (handles dropped HTTP responses cleanly without hitting `409 sequence_batch_active`).
  - If `request_key` exists with a different `request_digest`, return `409` (`code = "idempotency_conflict"`).
- **Per-sequence uniqueness:** Inside the same `studio_db.transaction()`, `create_batch` checks for any existing row for the same `sequence` with `state IN ('queued', 'running', 'paused')`. If found, raises a conflict (`409`, `code = "sequence_batch_active"`, returning the existing batch summary).
- **Graph pruning:** Whenever a batch transitions into a terminal state (`succeeded`, `failed`, `cancelled`), `graph_json` is overwritten with `'{}'` and `base_timeline_json` with `'{}'` so historical rows stay tiny (~2 KB instead of ~5 MB). Keep at most the 20 most recent terminal rows per sequence (never pruning a row that still carries an explicit `request_key` within the last 100 keyed rows), deleting older terminal rows in the same transaction.

### 5.2 Step Schema, Unified Lazy Prep, & Safe Write-Back

Each entry in `steps_json` is a JSON object:

```json
{
  "index": 0,
  "kind": "box",
  "id": "b010",
  "number": 9,
  "box_id": null,
  "box_number": null,
  "label": "Clip 9",
  "role": "forced_outdated",
  "reason": "Visual memory changed",
  "unfreeze_ending": true,
  "defer_full_video": true,
  "state": "pending",
  "prompt_id": null,
  "error": null
}
```

Supported `mode` values:
1. **`mode = "steps"`** (ordered explicit batch from `queueSteps(steps)` / outdated review dialog / MCP `server_batch=True`):
   - `steps` contains `kind` in `("box", "layer", "bridge")`, non-empty.
   - Before submitting step `i`, the server runs Python lazy preparation (`prepare_batch_step`) against `base_timeline`:
     - `box`: finds box by `id` in `base_timeline["boxes"]`; verifies batch eligibility (not `imported`, no non-empty `source_take`, no `freeze`); if `has_renderable_clip_edits` (non-zero `trim_in` or `trim_out < rendered_frames`), bakes trim into `frames` using the exact grid/continuation snapping rules from `web/h3c_timeline_model.mjs:commitClipEditsForRender` & `h3_continuity/timeline.py` and rebases patches/shots; if `seed_mode == 'randomize'` or `seed is None`, allocates a fresh uint64 seed distinct from the previous seed. Sets transient request keys: `render_box = idx + 1`, `unfreeze_ending = True` (only if `step["unfreeze_ending"]` is truthy), `defer_full_video = (i < total_steps - 1)`.
     - `layer`: finds parent box by `box_id` (verifying eligibility) and layer by `id`; if effective `seed_mode == 'randomize'` or `layer.seed is None`, rolls a fresh distinct uint64 seed. Sets `render_layer = layer["id"]`, `defer_full_video = (i < total_steps - 1)`.
     - `bridge`: verifies a non-bypassed kept bridge exists before `step["id"]` (`bridges` entry with `before == step["id"]` and `bypass is not True`, matching `keptBridges`). Sets `render_bridge = step["id"]`, `defer_full_video = (i < total_steps - 1)`.
2. **`mode = "unrendered"`** (`Render all` when no outdated clips are selected, or "Skip outdated"):
   - *(Design call)* `editor.submit()` stops pre-baking trims and pre-rolling random seeds upfront in the browser for multi-step `Render all` (`count >= 2`, whole-sequence). Instead, `steps` holds `total_steps` dynamic slots of `{"kind": "next", "label": f"Run {i+1}", "defer_full_video": i < total_steps - 1}`.
   - Right before submitting step `i` on the server, the server calls `batch_plan.plan(...)` (using the frozen workflow graph + `base_timeline` + `sequence`) to identify the next unrendered item in canonical order (`unrendered` box, layer, or bridge):
     - If **0** unrendered items remain on disk (e.g., user rendered one manually while paused), mark remaining `'next'` slots as `skipped` and transition the batch cleanly to `succeeded`!
     - Otherwise, record that resolved target (`label`, `id`, `kind`) on step `i` for live UI progress, run the **exact same `prepare_batch_step`** lazily for that 1 resolved item (baking its trim / rolling its random seed if needed!), and set `defer_full_video = (remaining_unrendered_count > 1 and i < total_steps - 1)` so the final unrendered item automatically builds the full video even if the batch finishes early!
     - Target the resolved item using the same transient request keys (`render_box` / `render_layer` / `render_bridge`, never `unfreeze_ending` for unrendered-only mode) so both modes share one unified lazy-prep path.

**Concurrent-Edit Safe Write-Back & Pre-Enqueue Rollback *(Design call)*:**
- While a batch is `queued` or `running`, users remain free to edit other clips, generate stills, or approve references in Studio.
- The batch keeps `base_timeline_json` frozen for execution during `queued`/`running` (refreshed only on explicit `POST /resume`), so unrelated UI edits mid-flight cannot destabilize in-progress steps.
- When `prepare_batch_step` mutates a single box (trim bake and/or rolled seed) or layer (rolled seed):
  1. Validation (`validate_prompt`) and queueing (`prompt_queue.put`) run **before** persisting any mutation. If validation/enqueue fails, the mutation is rolled back cleanly (neither `studio_batches.base_timeline_json` nor `projects` is modified).
  2. Once enqueued, the server saves updated `base_timeline_json` in `studio_batches`.
  3. If `project_id` is non-empty, the server performs a **targeted field-level merge** inside a retry-safe `project_store` read-modify-write (`expected_revision = latest["revision"]`, up to 2 retries on concurrent revision race):
     - Loads the latest `projects.timeline_json` from `studio.sqlite3` (verifying `sequence` matches).
     - Locates the specific mutated box by `id` (or layer by `(box_id, layer_id)`) in the *latest* saved project timeline.
     - Patches **only** the prepared fields on that single box (`frames`, `exact`, `trim_in`, `trim_out`, `patches`, `seed` — omitting trim keys if deleted) or layer (`seed`), leaving every other clip, prompt, still receipt, and reference untouched!
     - Calls `project_store.save_current(..., expected_revision=latest_rev, client_id="h3c-server-batch", _notify=True)` so open browser tabs receive `h3c-project-updated` and cleanly sync the updated seed/trim without clobbering any edits made to other clips!
     - If the box/layer no longer exists on disk or retries exhaust, log a warning and continue — never fail an already-enqueued GPU run.

### 5.3 Batch State Machine, Server Coordinator, & Busy Guards (`h3_continuity/studio_batches.py`)

```
                    POST /batches (no active batch)
                  +----------------------------------+
                  |                                  v
  POST /batches --+---> [queued] ---(FIFO turn)---> [running]
                                                        |
         +----------------------------------------------+------------------+
         |                      |                       |                  |
   all steps ok         step error /               pause_requested    cancel_requested /
         |           validation error             or server reboot     external interrupt
         v                      |                       |                  |
   [succeeded]                  v                       v                  v
                            [failed]                [paused]          [cancelled]
                                                        |
                                   +--------------------+--------------------+
                                   | POST /resume                            | POST /cancel
                                   v                                         v
                               [queued]                                 [cancelled]
```

**Coordinator (`StudioBatchRunner`):**
- Singleton attached to `PromptServer.instance` (`instance._h3c_studio_batches = runner`) during `h3_continuity/routes.py:register()`.
- Registers `instance.app.on_startup.append(runner.start)` and `instance.app.on_cleanup.append(runner.close)` when `hasattr(instance, "app")`.
- Uses an `asyncio.Lock` (`self._lock`) and `asyncio.Event` (`self._wake`), polling on a `1.0s` interval (waking immediately on HTTP mutations: create / pause / resume / cancel).
- **Startup recovery (`recover_on_startup()`):**
  - Runs once before the tick loop starts.
  - Queries all rows with `state IN ('running', 'queued')`.
  - Transitions every such row to `state = 'paused'`, `current_prompt_id = None`, `pause_requested = 0`, `cancel_requested = 0`, `pause_reason = 'server_restarted'`, keeping `current_index` at the step that had not yet been confirmed `succeeded` (and resetting that step's status from `'running'`/`'queued'` back to `'pending'`, `prompt_id = None`).
  - Never submits anything to `prompt_queue` during startup recovery.
- **Synchronous Step 0 validation on `POST /h3c/timeline/batches`:**
  - Validates request schema (`sequence`, `mode`, `steps`, `timeline_node`, `prompt` dict containing `timeline_node` with `class_type == 'H3C_Timeline'` and string `timeline` input, non-empty `outputs` list).
  - Builds the Step 0 effective prompt (without committing mutations yet) and runs `validate_prompt` via `PromptServer` (`trigger_on_prompt` + `node_replace_manager.apply_replacements` + `execution.validate_prompt`) so invalid graphs fail synchronously with HTTP `400`/`422` at click time.
  - Saves the batch as `state = 'queued'` inside `studio_db.transaction()` (enforcing `request_key` idempotency first, then per-sequence uniqueness -> `409` if conflict).
  - Wakes the runner (and awaits one immediate `tick()` so if no other batch is currently `running`, Step 0 is already submitted into `prompt_queue` and the returned batch summary already reflects `state = 'running'` + `current_prompt_id`).
- **FIFO Scheduling & Single-GPU Interleaving:**
  - Only **one** batch is `running` at a time.
  - When a `running` batch has `current_prompt_id`:
    - Inspect `prompt_queue` under `prompt_queue.mutex`:
      1. Check `currently_running` and `queue` (pending) for `row[1] == current_prompt_id`. If found -> reset `_missing_strikes[batch_id] = 0`; handle pending `cancel_requested` (targeted `delete_queue_item` + `interrupt_if_running`) or pending `pause_requested` if still in `queue` (not yet started on GPU -> remove from `queue` and enter `paused` immediately).
      2. Else check `prompt_queue.get_history(prompt_id=current_prompt_id)`.
         - `status_str == 'success'` and `completed is True`:
           - Mark step `current_index` `succeeded`, `completed_steps += 1`, `current_index += 1`, `current_prompt_id = None`.
           - If `cancel_requested` -> `cancelled` (prune graph).
           - Else if `pause_requested` -> `paused` (`pause_reason = 'user_paused'`).
           - Else if `current_index >= total_steps` -> `succeeded` (prune graph).
           - Else -> submit next step (`current_index`) into `prompt_queue`. (Ad-hoc prompts queued by other workflows while step `i` ran are already ahead in `prompt_queue`, so they run first and step `i+1` runs cleanly right after.)
         - `execution_error` in messages or `status_str == 'error'`:
           - Extract `{node_id, node_type, exception_message}` from history `status.messages`.
           - Mark step `current_index` `failed`, batch `failed` with `error_json`, `current_prompt_id = None`, prune graph.
         - `execution_interrupted` in messages:
           - If `pause_requested` (immediate pause) -> reset step `current_index` to `pending`, set batch `paused` (`pause_reason = 'user_paused'`), `current_prompt_id = None`.
           - Else -> mark step `current_index` `cancelled`, batch `cancelled` with `error_json` (`code = 'interrupted'` if not `cancel_requested`, else `code = 'cancelled'`), `current_prompt_id = None`, prune graph.
      3. Neither in queue nor in history:
         - Increment `_missing_strikes[batch_id]`. After **2** consecutive missing ticks (~2s):
           - If `cancel_requested` -> `cancelled`.
           - Else if `pause_requested` -> `paused` (reset step to `pending`).
           - Else -> `cancelled` with `error_json = {"code": "removed_from_queue", "message": "Stopped: the queued run was removed from ComfyUI's queue."}`, prune graph.
  - When no batch is `running`:
    - Pick the oldest batch with `state == 'queued'` (`ORDER BY created ASC LIMIT 1`).
    - If `cancel_requested` -> mark `cancelled`, continue.
    - If `pause_requested` -> mark `paused` (`pause_reason = 'user_paused'`), continue.
    - Otherwise transition to `running` and submit `current_index`.
- **Scoped Cancel & Pause Mechanics:**
  - `cancel_prompt(prompt_id)`:
    1. Calls `prompt_queue.delete_queue_item(lambda row: len(row) > 1 and row[1] == prompt_id)` (removes from pending queue without touching any other prompt).
    2. Checks if `prompt_id` is currently running:
       - If `hasattr(prompt_queue, "interrupt_if_running")`: calls `prompt_queue.interrupt_if_running(prompt_id)` (ComfyUI's atomic per-prompt interrupt).
       - Fallback for older ComfyUI without `interrupt_if_running`: under `prompt_queue.mutex`, only call `nodes.interrupt_processing()` if `currently_running` has exactly 1 entry and `entry[1] == prompt_id`.
  - **Pause (`POST /h3c/timeline/batches/{id}/pause`, body `{immediate?: bool}`):**
    - On `queued` batch -> immediately transitions to `paused` (`pause_reason = 'user_paused'`).
    - On `running` batch:
      - Sets `pause_requested = 1`.
      - If `current_prompt_id` is pending (not yet executing on GPU): deletes it via `delete_queue_item` and immediately enters `paused` at `current_index`.
      - If `current_prompt_id` is actively executing on GPU:
        - `immediate = false` (default): lets the active clip finish cleanly so GPU work isn't wasted, then enters `paused` before the next step.
        - `immediate = true`: calls `cancel_prompt(current_prompt_id)` so the tick loop transitions it to `paused` at `current_index` once interrupted.
  - **Resume (`POST /h3c/timeline/batches/{id}/resume`):**
    - Only valid when `state == 'paused'` (else `409`).
    - If `project_id` is set and exists in `project_store.load_current(project_id)` with matching `sequence`, refreshes `base_timeline_json` from disk so any edits/stills/references saved while paused apply to remaining steps.
    - For `mode == 'steps'`, validates that step `current_index` still resolves cleanly (clip/layer/bridge exists and is batch-eligible) before moving to `queued`; if not, returns `409` with an actionable error message and keeps the batch `paused` so the user can fix or cancel it.
    - Transitions `paused` -> `queued`, clears `pause_requested` / `pause_reason`, wakes the runner loop, and returns the updated summary.
- **Server-Side Busy Guards & Project Deletion *(Design call)*:**
  - `h3_continuity/takes.py:busy(folder)` checks both ComfyUI's `prompt_queue` AND `studio_batches.has_active_batch(sequence)` (returning `True` when a `queued` or `running` batch exists for that sequence, and `False` when `paused` so users can switch/clear/delete takes or render single clips manually while paused!).
  - When `project_store.delete_project` (or `library_service` delete) deletes a project whose sequence has a `paused` batch, it auto-cancels that paused batch cleanly (so no orphaned paused batch remains). If the sequence has a `queued` or `running` batch, `takes.busy` already blocks deletion with a clear busy error.
- **Prompt Submission Details:**
  - Calls `instance.trigger_on_prompt(...)`, `instance.node_replace_manager.apply_replacements(...)`, `await execution.validate_prompt(prompt_id, effective_prompt, outputs)`.
  - Calls `story_vram.enqueue_release_gate_if_needed(instance, prompt_id, effective_prompt, outputs_to_execute=outputs_to_execute, assigned_number=number)` before `prompt_queue.put(...)`.
  - Sets `extra_data = {"extra_pnginfo": {"workflow": workflow_meta}, "h3c_batch": {"batch_id": batch_id, "sequence": sequence, "step_index": step_index}, "create_time": int(time.time() * 1000)}`. Does **not** set `client_id` so prompts are never bound to any single browser tab's WebSocket session.
  - Note on `timeline_api/native_queue.py:admission()`: `admission()` already allows native (non-Managed-API) sequences and rejects Managed-API-owned sequences — running `trigger_on_prompt` preserves that safety barrier automatically.
- **Active Non-Batch Sequence Prompt Discovery *(Design call)*:**
  - Helper `active_sequence_prompts(instance, sequence, *, exclude_ids=()) -> list[str]` inspects `prompt_queue.get_current_queue_volatile()` under `prompt_queue.mutex` and returns the `prompt_id`s of any running or pending prompts whose graph contains an `H3C_Timeline` node targeting `sequence` (resolving literal or `PrimitiveString` inputs, matching `takes.py:busy`), excluding prompts already tracked as a batch's `current_prompt_id`.
  - Returned as `sequence_prompts` in `GET /h3c/timeline/batches?sequence=<seq>` so Studio retains live progress, live viewer previews, and scoped Stop for manual ComfyUI `Queue Prompt` runs and post-reload single-clip / multi-take renders without leaking across workflows!
- **WebSocket Broadcast (`h3c-batch-updated`):**
  - On every batch state transition or step advancement, calls:
    ```python
    instance.send_sync("h3c-batch-updated", {
        "batch_id": summary["id"],
        "sequence": summary["sequence"],
        "project_id": summary["project_id"],
        "state": summary["state"],
        "mode": summary["mode"],
        "current_index": summary["current_index"],
        "completed_steps": summary["completed_steps"],
        "total_steps": summary["total_steps"],
        "current_prompt_id": summary["current_prompt_id"],
        "current_label": summary["current_label"],
        "pause_requested": summary["pause_requested"],
        "pause_reason": summary["pause_reason"],
        "step_completed": bool(step_completed),
        "error": summary["error"],
    })
    ```
  - Broadcast with `sid=None` so every open browser tab receives updates; each `TimelineHost` matches strictly by `event.detail?.sequence === this.sequenceName()`.

### 5.4 HTTP Routes (`h3_continuity/routes.py`)

| Method | Path | Purpose | Status Codes |
|---|---|---|---|
| `GET` | `/h3c/timeline/batches` | List server batches (`?sequence=...&include_finished=0\|1`). Returns `{ok, batches, active_batch_id, sequence_prompts?}` (`sequence_prompts` included when `sequence` is given). Never includes `graph_json`. | `200` |
| `POST` | `/h3c/timeline/batches` | Create & enqueue a server batch (validates Step 0 synchronously; supports optional `request_key` / `Idempotency-Key`). Returns `{ok, batch}`. | `201`, `200` (idempotent replay), `400`, `409`, `422` |
| `GET` | `/h3c/timeline/batches/{id}` | Get full batch summary including per-step status list (still excludes `graph_json`). Returns `{ok, batch}`. | `200`, `404` |
| `POST` | `/h3c/timeline/batches/{id}/pause` | Pause a `queued`/`running` batch (`{immediate?: bool}`). Returns `{ok, batch}`. | `200`, `404`, `409` |
| `POST` | `/h3c/timeline/batches/{id}/resume` | Resume a `paused` batch (refreshing project timeline if saved). Returns `{ok, batch}`. | `200`, `404`, `409`, `422` |
| `POST` | `/h3c/timeline/batches/{id}/cancel` | Scoped cancel/stop of this batch only (`delete_queue_item` + `interrupt_if_running`). Idempotent on terminal batches. Returns `{ok, batch}`. | `200`, `404` |

### 5.5 Frontend & Studio UI (`web/`)

1. **New pure module `web/h3c_batch_client.mjs`** (zero ComfyUI imports, Node-testable):
   - API helpers (`listBatches`, `createBatch`, `getBatch`, `pauseBatch`, `resumeBatch`, `cancelBatch`) taking an injected `fetchImpl`.
   - `batchProgressText(batch, watch)` — produces clear human-readable status text:
     - `running` (with `pause_requested`): `"Pausing after current clip (6/139 · Clip 15 · step 4 of 8)…"`
     - `running`: `"Batch 6/139 · Clip 15 · step 4 of 8"` (live step count included ONLY when `watch.promptId === batch.current_prompt_id`)
     - `queued`: `"Batch queued (139 runs) · waiting for another workflow"`
     - `paused` (`pause_reason === 'server_restarted'`): `"Batch paused after ComfyUI restart (6/139 done). Resume or cancel."`
     - `paused` (user paused): `"Batch paused (6/139 done). Resume or cancel."`
     - `failed`: `"Batch stopped after a failed run (Clip 7: <message>). 133 runs left; press Render to carry on."`
     - `cancelled` (`interrupted` / `removed_from_queue`): `"Batch stopped: <reason>. 133 runs left; press Render to carry on."`
     - `cancelled` (user cancelled) / `succeeded`: `null` (cleared cleanly).
2. **Per-prompt attribution in `web/h3c_render_watch.mjs`:**
   - Extend `watch` state with `promptId: null`:
     - `execution_start`: captures `promptId: detail?.prompt_id ?? null`.
     - `progress`: preserves/updates `promptId: detail?.prompt_id ?? watch.promptId`.
     - `execution_success` / `execution_error` / `execution_interrupted`: clears `running` & `promptId` when matching (or clears on `executing === null`).
   - Add helper `watchForPrompt(watch, promptIds)` returning a scoped view:
     - Always preserves `watch.turn` (`H3C_StoryTurn` Story holds remain visible).
     - Active `running`/`step`/`total`/`preview`/`failure`/`stopped` are exposed **only** when `watch.promptId` is in `promptIds` (the host's `serverBatch.current_prompt_id` + `ownPromptIds`), otherwise returns an idle view so Workflow B never shows Workflow A's live sampler steps, preview, or Stop button!
3. **`TimelineHost` (`web/h3c_timeline.js`):**
   - Tracks `this.serverBatch = null` (latest active/paused batch, or un-dismissed terminal error/cancel notice for `this.sequenceName()`) and `this.ownPromptIds = new Set()` (populated by direct `/prompt` submissions AND hydrated from `sequence_prompts` returned by `GET /h3c/timeline/batches?sequence=<seq>`).
   - **`queueSteps(steps)`:**
     - `steps.length === 1`: keeps fast direct `postStep(0)` path (adds returned `prompt_id` to `this.ownPromptIds`).
     - `steps.length >= 2`: captures isolated prompt graph once via `this.captureBatchGraph()` (reusing `app.graphToPrompt`, `captureTimelineId`, `saveWorkflowSnapshot`, `videoOutputs`, `isolateVideoPrompt`) and calls `POST /h3c/timeline/batches` with `mode: 'steps'`. Attaches returned batch to `this.serverBatch`.
   - **`queue(count, box, bridge, receipt, layer, patch, options)`:**
     - When `!this.project && count >= 2 && box == null && bridge == null && layer == null && patch == null && options?.flatten == null` (`Render all` unrendered batch): captures isolated graph once and calls `POST /h3c/timeline/batches` with `mode: 'unrendered'` and `count` `'next'` steps (with **no** upfront trim/seed mutation in `editor.submit()`!).
     - Otherwise (single clip/layer/patch/bridge/flatten/multi-take): posts directly to `/prompt` and adds `prompt_id` to `this.ownPromptIds` (pruned when `RUN_ENDS` fires for that `prompt_id`).
   - **Hydration & WebSocket sync:**
     - `syncServerBatch()` fetches `GET /h3c/timeline/batches?sequence=<seq>&include_finished=1` on host mount, `onConfigure`, `switchProject`, `openStudio`, `visibilitychange` (when tab becomes visible), and when an unknown `execution_start` fires (so a manual ComfyUI `Queue Prompt` run targeting this sequence is immediately attributed into `ownPromptIds`!).
     - Global `setup()` listens to `api.addEventListener('h3c-batch-updated', ...)`: for each mounted `host` whose `sequenceName() === detail.sequence`, updates `host.serverBatch`, triggers `host.schedule(0, {force: true})` when `detail.step_completed` or state transitions to terminal, and refreshes UI (`host.editor.renderHead()` + `host.showProgress()`).
   - **Scoped `stop()`, `pauseBatch()`, `resumeBatch()`, & `newProjectBusy()`:**
     - `host.stop()`:
       - If `this.serverBatch` is non-terminal (`queued` / `running` / `paused`): calls `POST /h3c/timeline/batches/{id}/cancel` (scoped strictly to this batch).
       - Else if `this.ownPromptIds.size > 0`: calls `POST /queue {"delete": [...this.ownPromptIds]}` and for each `id` in `this.ownPromptIds`, calls `POST /interrupt {"prompt_id": id}` — **never** calling global `api.clearItems('queue')` or un-targeted `api.interrupt()`.
       - Always stops `this.stillBatchClient?.stopAfterCurrent()`.
     - `host.pauseBatch({immediate = false} = {})`: calls `POST /h3c/timeline/batches/{id}/pause`.
     - `host.resumeBatch()`: calls `POST /h3c/timeline/batches/{id}/resume`.
     - `host.feeding()`: returns `Boolean(this.serverBatch && ['queued', 'running', 'paused'].includes(this.serverBatch.state))` (plus `Boolean(this.feed)` for backwards test compat).
     - `host.batchActive()` (non-paused running/queued): returns `Boolean(this.serverBatch && ['queued', 'running'].includes(this.serverBatch.state))`.
     - `host.newProjectBusy()`: *(Design call)* only blocks switching/creating/deleting a story while **this** host is mid-submit or has an active non-batch prompt in `this.ownPromptIds` — **does NOT block** switching to another story when a server batch is running on Story A (or when another workflow is running on ComfyUI)! Deleting the *currently active* story while its own server batch is `queued`/`running` is still rejected cleanly by the server's `takes.busy` guard.
     - `onRemoved`: calls `this.feed?.close()` (cleanup) without touching the server batch (which keeps running independently on the server).
4. **Studio Header, Editor Actions, & Node Face UI (`web/h3c_studio.mjs`, `web/h3c_timeline_face.mjs`, `web/h3c_timeline_editor.mjs`):**
   - **Studio activity bar:**
     - When `serverBatch.state` is `'running'` or `'queued'`: shows live batch progress text, a **Pause** button (`Pause after current clip`; disabled + labeled `"Pausing…"` once `pause_requested`), and the scoped **Stop** button (updated tooltip: `"Stop only this workflow's active render/batch without affecting other workflows"`).
     - When `serverBatch.state === 'paused'`: shows amber warning text (including restart notice if `pause_reason === 'server_restarted'`), a primary **Resume** button, and a **Cancel batch** button.
     - When `serverBatch.state` is `'failed'` or externally `'cancelled'`: shows amber warning text in `progressEl` with `h3cx-progress-warn`.
     - When a direct non-batch render for THIS sequence is running (`ownPromptIds` matches `watch.promptId`): shows live progress, live viewer preview, and scoped **Stop** button.
     - When ANOTHER workflow is running on ComfyUI (neither `serverBatch` nor `ownPromptIds` matches, and `!watch.turn`): this Studio tab stays idle and its Stop button stays hidden.
   - **Timeline node face (`web/h3c_timeline_face.mjs`):**
     - Displays the same batch progress / paused notice in `progressEl`, disables Render buttons while `host.feeding()` is true, and exposes compact **Resume** / **Pause** / **Stop** controls when a server batch is active or paused so users can control or resume batches directly from the canvas after a ComfyUI restart.
   - **Editor render controls (`web/h3c_timeline_editor.mjs`):**
     - `Render` / `Render next` disable while `host.feeding()` is true (`queued`, `running`, or `paused`, with clear tooltip).
     - Single-clip/layer/bridge/patch `Generate` (`queueBatchTarget`, `queueBridge`, `boxRenderButton`) disable while `host.batchActive()` (`queued` or `running`), and remain **enabled** when `paused` so users can render/tweak a single clip while a batch is paused!

### 5.6 MCP & Documentation Parity (`mcp_adapter/`, `h3_continuity/agent_api/coverage.json`, `docs/`, `guide/`, `skills/`)

1. **`mcp_adapter/src/h3c_mcp/context.py`:**
   - Extend `JobHandle.kind` to `Literal['managed', 'video', 'story', 'still', 'reference', 'batch']`.
2. **`mcp_adapter/src/h3c_mcp/tools/jobs.py`:** *(Design calls)*
   - `JobHandle(kind='batch', id=batch_id)` routes directly to `/h3c/timeline/batches/{id}*` by `job.id` without requiring a local `ReceiptStore` entry (like `kind='managed'`), so batches started in Studio UI or discovered via `h3_batch_jobs(action='list')` can be monitored and controlled seamlessly:
     - `h3_job_status`: add route `'GET /h3c/timeline/batches/{id}'`; polls batch summary and supports `wait_seconds` (treating `queued`/`running` as active, `paused`/`succeeded`/`failed`/`cancelled` as settled).
     - `h3_cancel_job`: add route `'POST /h3c/timeline/batches/{id}/cancel'`; performs scoped cancel.
     - `h3_resume_job`: add route `'POST /h3c/timeline/batches/{id}/resume'`; resumes a paused batch.
   - Add single authoritative typed tool **`h3_batch_jobs`** (`action: Literal['list', 'get', 'pause', 'resume', 'cancel']`, `batch_id: str | None = None`, `sequence: str | None = None`, `immediate: bool = False`, `include_finished: bool = False`) covering:
     - `GET /h3c/timeline/batches`
     - `GET /h3c/timeline/batches/{id}`
     - `POST /h3c/timeline/batches/{id}/pause`
     - `POST /h3c/timeline/batches/{id}/resume`
     - `POST /h3c/timeline/batches/{id}/cancel`
3. **`mcp_adapter/src/h3c_mcp/tools/timeline.py` & `mcp_adapter/src/h3c_mcp/jobs.py`:** *(Design calls)*
   - `h3_plan_video`: add optional `server_batch: bool = False`. When `target.kind == 'native'` and `selection.kind == 'all'` and `(selection.include_outdated or server_batch)`, calls `/h3c/timeline/batch-plan` and includes the resolved multi-step plan + `skip_outdated_blocked` in `plan_sha256` (keeping `server_batch=False, include_outdated=False` 100% backwards-compatible).
   - `h3_render_video`: add route `'POST /h3c/timeline/batches'` and optional `server_batch: bool = False`:
     - Allowed strictly with `target.kind == 'native'`, `selection.kind == 'all'`, `takes_count == 1` (otherwise raises `StudioError(..., code='unsupported_target_operation')`).
     - When `include_outdated=False` and `skip_outdated_blocked.blocked` is `True`, rejects with `StudioError` listing the blockers.
     - Always submits to `POST /h3c/timeline/batches` (passing `request_key` for server-side idempotency, even when `total_steps == 1`) and returns `JobHandle(kind='batch', id=batch_id, target=target.wire(), request_key=request_key)`.
     - Default `server_batch=False` preserves 100% backwards compatibility with existing single-unit MCP tests.
4. **Coverage & Docs Sync:**
   - Add all 6 routes to `h3_continuity/agent_api/coverage.json` as `"status": "mcp_covered"` with matching `"tools"` arrays.
   - Update `docs/MCP.md`, `guide/automation/mcp.md`, `guide/build/timeline.md`, and `skills/h3-continuity-api/SKILL.md`.
   - Restamp JS `?v=` imports with `node tools/module_versions.mjs --write`.

## 6. Verification Plan

1. **Python unit & integration tests (`tests/python/test_studio_batches.py`):**
   - SQLite persistence, schema creation on existing DB, `request_key` idempotency (`200` replay, `409` mismatch), per-sequence uniqueness (`409`), terminal graph pruning & retention limit.
   - Sequential step execution with fake `PromptServer` / `prompt_queue`: `steps` mode (`box`, `layer`, `bridge`, `unfreeze_ending`, `defer_full_video`), `unrendered` mode (lazy next-step resolution, lazy trim/seed prep, early completion when remaining drops to 0).
   - Lazy per-step trim baking + random seed allocation, targeted field-level write-back to `project_store` preserving concurrent edits to other clips/guides, `h3c-project-updated` broadcast, and pre-enqueue rollback on validation failure.
   - Cross-workflow isolation: two different sequences queue FIFO; ad-hoc external prompt in `prompt_queue` is untouched by scoped `cancel` / `pause` and interleaves cleanly between steps; `active_sequence_prompts` returns only matching sequence prompts.
   - `takes.busy(folder)` returns `True` for `queued`/`running` batches and `False` for `paused` batches; `delete_project` rejects active batches and auto-cancels paused batches.
   - Graceful `pause` (after current clip) vs `immediate=True` pause vs `resume` (refreshing edited timeline from `project_store` and failing cleanly with `409` if a pending step was deleted).
   - Startup recovery: `running` and `queued` batches recover as `paused` (`pause_reason='server_restarted'`), zero prompts submitted on boot, resume continues cleanly from `current_index`.
   - Failure & external interrupt/removal handling (`2`-strike confirmation for missing queue items).
   - Route handlers (`GET/POST /h3c/timeline/batches`, `GET/POST pause/resume/cancel`).
2. **Web/JS unit tests (`tests/web/batch_client.test.mjs`, `tests/web/render_watch.test.mjs`, `tests/web/batch_render.test.mjs`):**
   - `BatchClient` requests, `batchProgressText` for all states (`running`, `queued`, `pausing`, `paused`, `server_restarted`, `failed`, `cancelled`).
   - `watchForPrompt` cross-workflow isolation (Workflow B does not display Workflow A's sampler steps, live preview, or Stop button; `watch.turn` stays visible; manual `Queue Prompt` / post-reload prompts attributed via `sequence_prompts`).
   - Scoped `TimelineHost.stop()` (cancels server batch or only `ownPromptIds`, never global queue clear/interrupt) and non-blocking `newProjectBusy()` when switching away from a running server batch.
   - `editor.submit()` skips upfront trim/seed mutation for multi-step `Render all`; single-clip Generate blocked during `queued`/`running` and allowed during `paused`.
   - Studio activity bar & node face rendering for Pause / Resume / Cancel controls.
3. **MCP tests (`mcp_adapter/tests/`):**
   - `h3_batch_jobs` (`list`/`get`/`pause`/`resume`/`cancel`), `JobHandle(kind='batch')` via `h3_job_status`/`h3_cancel_job`/`h3_resume_job`, `h3_plan_video`/`h3_render_video(server_batch=True)` with `request_key` and blocker checks, plus bidirectional `test_documentation.py` parity.
4. **Required repo verification gates (`AGENTS.md`):**
   - `node tools/module_versions.mjs --check`
   - `node tests/run.mjs`
   - `python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v`
   - `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`
   - `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site`

## 7. Left to the Builder

- Exact CSS class names and compact button layout in `web/h3c_studio.mjs` and `web/h3c_timeline_face.mjs` (matching existing Studio visual language).
- Exact helper factoring between `h3_continuity/timeline.py` and `h3_continuity/studio_batches.py` for trim-baking / patch rebasing (avoiding duplicate frame-snapping math where `timeline.py` already provides primitives).
- Exact error message phrasing for validation/409 responses as long as they name the conflicting sequence/step cleanly.
- Test fixture helpers in `tests/python/test_studio_batches.py` and `mcp_adapter/tests/`.
