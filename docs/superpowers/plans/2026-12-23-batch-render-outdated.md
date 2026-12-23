# Batch Render Outdated Clips Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Detect outdated clips and video layers when batch render is triggered, let users review and selectively include them (with bidirectional prerequisite safety) in a native `<dialog>`, and execute the resulting mixed batch in canonical render order with full MCP parity.

**Architecture:** A read-only backend preflight (`POST /h3c/timeline/batch-plan`) computes canonical `rules.render_order` metadata, immediate incompatible-continuation edges, upstream runtime prerequisites, and soft memory/loop dependents. Identical bidirectional fixed-point resolvers in Python (`h3_continuity/batch_plan.py`) and JS (`web/h3c_batch_render.mjs`) power both the live-updating review dialog and MCP `h3_plan_video(selection={"kind": "all", "include_outdated": True})`. Execution uses a transient `unfreeze_ending` per-run key on `H3TimelineNode` and sequential `QueueFeed` (`ahead: 1`) with lazy per-step trim/seed preparation so failures leave untouched takes and edits intact.

**Tech Stack:** Python 3 (ComfyUI custom node + `unittest`), vanilla ES Modules (`web/*.mjs`, `node --test` with `fake_dom.mjs`), Pydantic v2 MCP adapter (`mcp_adapter/`, `uv run`), MkDocs (`--strict`).

**Spec:** [2026-12-23-batch-render-outdated-design.md](../specs/2026-12-23-batch-render-outdated-design.md)

## Global Constraints

- Never pre-archive outdated takes before GPU execution starts.
- Never persist `unfreeze_ending` into saved timelines, manifests, or managed project documents.
- Exclude imported clips (`imported: true`), missing imported media (`status === 'missing'`), and pinned editorial clips (`source_take` / `freeze`) from batch auto-inclusion and auto-pulling.
- Keep `Render next` strictly for the next *unrendered* item (disabled when `remaining === 0`).
- Do not auto-include `status === 'done'` clips that only carry a soft `tail_changed` seam warning.
- Explicit mixed/re-render step plans run through `QueueFeed` with `ahead = 1` and lazy per-step `commitClipEditsForRender()` + randomized seed rolling right before each step posts.
- Keep `mcp_adapter/` free of ComfyUI, `torch`, `folder_paths`, and `av` imports, and keep `h3c-mcp` startup resilient when ComfyUI is offline.
- Restamp `?v=` query parameters via `node tools/module_versions.mjs` whenever modifying or adding `web/*.mjs` files.
- Keep `h3_continuity/agent_api/coverage.json`, `docs/MCP.md`, `guide/automation/mcp.md`, `guide/build/timeline.md`, `guide/getting-started/first-sequence.md`, and `skills/h3-continuity-api/SKILL.md` in sync.

## Review Focus

1. **Chained upstream/downstream locks without deadlock:** When `unrendered_count === 0` and Clip 1 (outdated, resolution changed) ← Clip 2 (outdated, continues Clip 1), clicking `Select none` must unlock both checkboxes cleanly; when `pending` Clip 3 depends transitively on Clip 2 → Clip 1, both stay locked and `Skip outdated` is disabled with an explanation. *(Pinned in Task 2 & Task 3)*
2. **Trimmed outdated clip whose post-commit length breaks overlap:** Preflight must evaluate post-commit length for trimmed clips (`trim_in`/`trim_out`) so overlap incompatibility is detected before queuing; and if Step 0 fails to post or fails in ComfyUI, later trimmed clips in `steps[1:]` must retain their `trim_in`/`trim_out` untouched. *(Pinned in Task 2 & Task 4)*
3. **Timeline mutated while dialog is open or mid-batch:** Snapshot mismatch after dialog confirmation rejects stale queuing cleanly; deleting a clip before Step `k` posts raises a clear error from `postStep(k)` instead of targeting a shifted index. *(Pinned in Task 4)*
4. **Track-mode out-of-array-order clips + `loop_to_start`:** Both `batch_plan.py` and `H3TimelineNode.execute()` (`unfreeze_ending` / `scheduled_next`) must follow `rules.render_order(parsed)` and `rules.following_index(parsed, idx)`, never assuming `index + 1`. *(Pinned in Task 1 & Task 2)*
5. **All outdated unchecked while `unrendered > 0` vs `unrendered === 0`:** Unchecking every outdated item when `unrendered > 0` (and `skip_outdated_blocked` is false) falls back cleanly to the unrendered-only render path with no `unfreeze_ending` flags; when `unrendered === 0`, unchecking every item disables the primary button cleanly. *(Pinned in Task 3 & Task 4)*

---

## File Structure

- **Modify:** `h3_continuity/nodes.py` — add `"unfreeze_ending"` to `UNSAVED`.
- **Modify:** `h3_continuity/timeline_node.py` — parse/validate transient `unfreeze_ending`, wire `scheduled_next` (using `rules.following_index`) and `rebuilding_next` to generate unfrozen endings without archiving follower takes.
- **Modify:** `h3_continuity/timeline_api/contracts.py`, `h3_continuity/timeline_api/planning.py` — forbid `unfreeze_ending` in stored managed timelines and strip it in `selected_graph()`.
- **Create:** `h3_continuity/batch_plan.py` — read-only preflight inspection, post-commit trim length simulation, immediate incompatible continuation check, upstream hard prerequisite checks, soft memory/loop dependent detection, and deterministic bidirectional `resolve_steps()`.
- **Modify:** `h3_continuity/routes.py` — register `POST /h3c/timeline/batch-plan`.
- **Create:** `web/h3c_batch_render.mjs` — JS mirror `resolveBatchSteps(plan, selectedKeys)` and native `<dialog class="h3cb-batch-dialog">` `openBatchRenderDialog({plan, mount, opener})`.
- **Modify:** `web/h3c_queue_feed.mjs` — pass `this.posted` step index into `this.post(this.posted)`.
- **Modify:** `web/h3c_timeline_editor.mjs` — `buildRunRequest({unfreezeEnding})`, `outdatedCount()`, updated `renderHead()` labels/disabled states, `queue()` preflight/dialog orchestration, `submitSteps(steps)`.
- **Modify:** `web/h3c_timeline_face.mjs` — accept `canRenderNext` and `canRenderAll` (backward-compatible with `canRender`).
- **Modify:** `web/h3c_timeline.js` — `batchPreflight()`, `queueSteps(steps)` with lazy per-step trim/seed prep + rollback + `QueueFeed(ahead: 1)`, `showProgress()` passing `canRenderNext`/`canRenderAll`, `isManaged()`.
- **Modify:** `h3_continuity/agent_api/coverage.json`, `mcp_adapter/src/h3c_mcp/context.py`, `mcp_adapter/src/h3c_mcp/jobs.py`, `mcp_adapter/src/h3c_mcp/tools/timeline.py` — MCP parity (`VideoSelection.include_outdated`, `VideoSelection.unfreeze_ending`, `h3_plan_video` using `POST /h3c/timeline/batch-plan`).
- **Modify:** `docs/MCP.md`, `guide/automation/mcp.md`, `guide/build/timeline.md`, `guide/getting-started/first-sequence.md`, `skills/h3-continuity-api/SKILL.md` — user & agent documentation sync.
- **Create:** `tests/python/test_batch_render_outdated.py`, `tests/web/batch_render.test.mjs`.
- **Modify:** `tests/web/queue_feed.test.mjs`, `mcp_adapter/tests/test_native_jobs.py`.

---

### Task 1: Backend `unfreeze_ending` Transient Key & Continuity Bypass

**Files:**
- Modify: `h3_continuity/nodes.py:142-161`
- Modify: `h3_continuity/timeline_node.py:2645-2725,3050-3105`
- Modify: `h3_continuity/timeline_api/contracts.py:233-236`
- Modify: `h3_continuity/timeline_api/planning.py:410-420`
- Test: `tests/python/test_batch_render_outdated.py`

**Interfaces:**
- Consumes: `rules.following_index(parsed, index)` in `h3_continuity/timeline.py`, `regeneration.inspect(...)` in `h3_continuity/regeneration.py`.
- Produces: Transient boolean timeline input key `"unfreeze_ending"` accepted by `H3TimelineNode.execute()`, listed in `nodes.UNSAVED`, rejected in managed stored timelines by `contracts.timeline_schema()`, stripped by `Planner.selected_graph()`.

- [ ] **Step 1: Write failing tests for `unfreeze_ending` in `tests/python/test_batch_render_outdated.py`**

Create `tests/python/test_batch_render_outdated.py` (reusing the synthetic latent/manifest/fake-CLIP/VAE test style from `tests/python/test_regeneration.py`) with test cases:
- `test_unfreeze_ending_is_in_unsaved_and_forbidden_in_managed_schema`: asserts `"unfreeze_ending" in nodes.UNSAVED` and `contracts.validate_timeline({..., "unfreeze_ending": True})` raises `APIError`.
- `test_unfreeze_ending_validation_errors`: asserts `H3TimelineNode.execute(...)` raises `ValueError` with `"unfreeze_ending must be true or false"` when passed `"yes"`, `"unfreeze_ending requires render_box"` when `render_box` is omitted, and `"unfreeze_ending cannot be combined with rebuild_continuity"` when both are set.
- `test_unfreeze_ending_generates_unfrozen_end_and_preserves_follower_on_disk`: with Box 1 (length changed so overlap with continuing Box 2 is incompatible) and Box 2 (saved take on disk), executing `render_box=1, unfreeze_ending=True` succeeds without `rebuild_continuity`, sets `segment.ending_video is None`, `segment.preserve_following is True`, `"ending_context_frames" not in segment.timeline`, `"unfreeze_ending" not in segment.timeline`, appends `"Following continuation is scheduled for rebuilding in this batch."` to info/notes, and leaves Box 2's saved files untouched on disk.
- `test_unfreeze_ending_track_mode_uses_following_index`: in Track mode where Box 1 is at `start=50` and Box 2 is at `start=0` (continuing order Box 2 → Box 1, so `following_index(1) == 0 != 1 + 1`), executing `render_box=2, unfreeze_ending=True` succeeds with an unfrozen ending while preserving Box 1 on disk.
- `test_planner_selected_graph_strips_unfreeze_ending`: asserts `Planner.selected_graph()` never emits `"unfreeze_ending"`.

- [ ] **Step 2: Run the tests to verify they fail**

Run:
```sh
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"; C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest tests.python.test_batch_render_outdated -v
```
Expected: FAIL (`unfreeze_ending` not in `UNSAVED`, not validated, and `execute()` raises regeneration error or freezes ending).

- [ ] **Step 3: Implement `unfreeze_ending` parsing, validation, runtime handling, and persistence guards**

1. `h3_continuity/nodes.py`: add `"unfreeze_ending"` to `UNSAVED`.
2. `h3_continuity/timeline_node.py`:
   - In `H3TimelineNode.execute()`, parse `raw_timeline = json.loads(timeline)` once; read `unfreeze_ending = raw_timeline.get("unfreeze_ending", False)`.
   - Validate:
     - `if type(unfreeze_ending) is not bool: raise ValueError("H3 Timeline: unfreeze_ending must be true or false")`
     - `if unfreeze_ending and parsed.render_box is None: raise ValueError("H3 Timeline: unfreeze_ending requires render_box")`
     - `if unfreeze_ending and receipt is not None: raise ValueError("H3 Timeline: unfreeze_ending cannot be combined with rebuild_continuity")`
   - Compute `scheduled_following = rules.following_index(parsed, parsed.render_box - 1) if parsed.render_box is not None else None`.
   - Set `scheduled_next = bool(unfreeze_ending) or bool(owner_job and scheduled_following is not None and any(attempt["unit_id"] == "box:" + parsed.boxes[scheduled_following].id and attempt["state"] == "pending" for attempt in owner_job["attempts"]))`.
   - At line 3057 (`rebuilding_next`): set `rebuilding_next_job = bool(owner_job and ...)` and `rebuilding_next = bool(unfreeze_ending) or rebuilding_next_job`; when `rebuilding_next and not cut`, append `"Following continuation is scheduled for rebuilding in this batch."` if `unfreeze_ending` else the existing project job note, and skip `latents.build_ending(...)`.
3. `h3_continuity/timeline_api/contracts.py`: add `{"required": ["unfreeze_ending"]}` to `line["not"]["anyOf"]`.
4. `h3_continuity/timeline_api/planning.py`: pop `"unfreeze_ending"` in `selected_graph()`.

- [ ] **Step 4: Run tests to verify Task 1 passes**

Run:
```sh
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"; C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest tests.python.test_batch_render_outdated tests.python.test_regeneration -v
```
Expected: PASS (0 failures, 0 errors).

- [ ] **Step 5: Commit Task 1**

```sh
git add h3_continuity/nodes.py h3_continuity/timeline_node.py h3_continuity/timeline_api/contracts.py h3_continuity/timeline_api/planning.py tests/python/test_batch_render_outdated.py
git commit -m "feat(timeline): add transient unfreeze_ending flag for ordered batch rebuilds"
```

---

### Task 2: Backend Read-Only Batch Planner & `POST /h3c/timeline/batch-plan` Route

**Files:**
- Create: `h3_continuity/batch_plan.py`
- Modify: `h3_continuity/routes.py:143-155,432-446,1630-1645`
- Test: `tests/python/test_batch_render_outdated.py`

**Interfaces:**
- Consumes: `timeline_node.read_request`, `timeline_node.status_test`, `regeneration._reason`, `regeneration._settings`, `rules.render_order`, `rules.following_index`, `rules.previous_index`, `rules.memory_sources`, `rules.is_loop_closing`, `rules.first_clip_index`, `stacks._box_source_take`, `stacks._box_freeze`, `stacks._box_trim`, `layers.states`, `bridges.states`, `replacement_candidates.states`, `timeline_prepare.scalar`.
- Produces:
  - `h3_continuity/batch_plan.py`:
    - `resolve_steps(order: list[str], box_meta: dict[str, dict], layers_meta: list[dict], bridges_meta: list[dict], selected_outdated: set[str]) -> dict` returning `{"steps", "locked_required", "auto_dependents", "skip_outdated_blocked", "affected_replacements"}`.
    - `inspect(folder: str, parsed, known: dict, *, selected_outdated: list[str] | None = None, pin_target_audio: bool = False) -> dict` returning the full `POST /h3c/timeline/batch-plan` response dict.
    - `request(body: dict, *, cancelled=None) -> dict` (thread-pool entry point for `routes.py`).
  - HTTP route `POST /h3c/timeline/batch-plan` (`BATCH_PLAN_ROUTE`).

- [ ] **Step 1: Add failing tests for `batch_plan` and `POST /h3c/timeline/batch-plan` to `tests/python/test_batch_render_outdated.py`**

Add tests covering every spec invariant and Review Focus item:
- `test_batch_plan_preserves_compatible_continuing_clip`: Clip 1 `done`, Clip 2 `outdated` (prompt changed, overlap with continuing `done` Clip 3 compatible), Clip 4 `pending` → `steps` is `[Clip 2 (unfreeze_ending=False), Clip 4 (pending)]`; Clip 3 is NOT in `steps` and `defer_full_video` is `[True, False]`.
- `test_batch_plan_unfreezes_when_follower_also_outdated`: Clip 2 `outdated` and continuing Clip 3 `outdated` (both selected) → `steps` is `[Clip 2 (unfreeze_ending=True), Clip 3 (unfreeze_ending=False)]`.
- `test_batch_plan_immediate_incompatible_follower_only`: Clip 2 `outdated` (length changed, incompatible with continuing `done` Clip 3), Clip 4 continues Clip 3 (`done`, overlap with Clip 3 compatible) → `required_continuations == ["b3"]`, `steps` is `[Clip 2 (unfreeze_ending=True), Clip 3 (forced, unfreeze_ending=False)]`, Clip 4 preserved untouched.
- `test_batch_plan_upstream_hard_prerequisites_lock_and_block_skip`:
  - Subtests for continuing predecessor guards (resolution mismatch, `guide_chain`, `plate_chain`, `text_chain`, predecessor visual memory outdated, `context_frames` > predecessor saved frames) and visual-memory source guards (continuing clip with outdated source, Cut clip with resolution-mismatched memory source).
  - When a `pending` clip requires outdated Clip 1: `locked_required["b1"]["direction"] == "upstream"`, `skip_outdated_blocked["blocked"] is True` with non-empty `blockers`.
  - **Review Focus #1 (No lock deadlock):** When `unrendered_count == 0`, Clip 1 (outdated, resolution changed) ← Clip 2 (outdated, continues Clip 1): with `selected_outdated=["box:b1", "box:b2"]`, Clip 1 is in `locked_required` (`caused_by_id="b2"`); with `selected_outdated=[]`, `locked_required == {}` and `steps == []`.
- `test_batch_plan_memory_and_loop_dependents_soft_vs_done`: Clip 1 `outdated`, Clip 3 (`done`, Cut, `loop_to_start=True` or `memory="selected"` referencing Clip 1) → Clip 3 is auto-pulled into `auto_dependents` and `steps`. When Clip 3 is itself `outdated` and omitted from `selected_outdated`, Clip 3 is NOT locked into `locked_required` and NOT forced into `steps`.
- `test_batch_plan_excludes_imported_source_take_and_freeze`: Imported clip, split clip (`source_take`), and freeze clip (`freeze`) carrying `memory`/`loop_to_start` are excluded from `outdated_items`, `box_meta`, `locked_required`, `auto_dependents`, and `steps`.
- `test_batch_plan_trimmed_outdated_clip_simulates_post_commit_length`: **(Review Focus #2)** Outdated Clip 1 with `trim_out` shortening it so post-commit length fails `regeneration._reason` against continuing `done` Clip 2 → `incompatible_rebuild is True` and Clip 2 is pulled into `locked_required` even before `commitClipEditsForRender` runs.
- `test_batch_plan_track_mode_order_layers_and_affected_bridges`: **(Review Focus #4)** Track mode with out-of-array-order clips + `loop_to_start` + outdated video layer + `done` bridge touching an outdated clip + `done` replacement bridge touching an outdated clip → `steps` follows `rules.render_order`, places the outdated layer right after its parent clip, appends the affected `done` bridge at the end, and lists the replacement bridge in `affected_replacements` without queueing it.
- `test_batch_plan_deferred_when_settings_unresolved`: Passing `width=None` without workflow producer marks `deferred=True` and `incompatible_rebuild=False` without crashing.
- `test_batch_plan_route_registered`: Asserts `routes.BATCH_PLAN_ROUTE == "/h3c/timeline/batch-plan"` and `timeline_batch_plan` returns `400` on non-object JSON body.

- [ ] **Step 2: Run the tests to verify they fail**

Run:
```sh
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"; C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest tests.python.test_batch_render_outdated -v
```
Expected: FAIL (`ImportError: cannot import name 'batch_plan'`).

- [ ] **Step 3: Implement `h3_continuity/batch_plan.py` and register `POST /h3c/timeline/batch-plan` in `h3_continuity/routes.py`**

Implement `h3_continuity/batch_plan.py` cleanly per Spec Section 4.2:
- Helper `_simulate_post_commit_parsed(parsed, index, context)`: clones `parsed` for box `index` when `trim_in > 0` or `trim_out is not None`, computing visible frames and applying the exact `fitExact` / `snapFrames` / `exact` rules from `web/h3c_timeline_model.mjs:320-352` so `regeneration._reason` checks post-commit length.
- Helper `_upstream_prerequisites(folder, parsed, idx, entries, done, eligible, known, eff_ctx)` implementing the 6 continuing-predecessor checks (`latents.py:108`, `timeline_node.py:2939-2947`, `timeline_node.py:1406-1410`/`latents.py:112`) and 2 visual-memory checks (`visual_memory.py:62-69`).
- Helper `_memory_loop_dependents(parsed, idx, entries, eligible)` computing direct `loop` and `memory` saved eligible dependents of box `idx`.
- Pure `resolve_steps(order, box_meta, layers_meta, bridges_meta, selected_outdated)` implementing the exact bidirectional `expand(seed_boxes)` closure, per-checkbox lock check `X in expand(unrendered_seeds | (user_selected_boxes - {X}))`, `skip_outdated_blocked`, ordered `steps` (box → its layers → active pending/affected bridges), and `defer_full_video` tagging (`True` on all but last).
- `inspect(...)` and `request(body, *, cancelled=None)` running read-only under `nodes.sequence_read_lock(folder)` (resolving linked scalar producers via `timeline_prepare.scalar` identically to `regeneration.request`, and forwarding `pin_target_audio=bool(settings.get("pin_target_audio", False))` into `bridges.states(...)`).
- Register `BATCH_PLAN_ROUTE = "/h3c/timeline/batch-plan"` and `async def timeline_batch_plan(request)` in `h3_continuity/routes.py` using `_run_cancellable(_SEQUENCE_EXECUTOR, batch_plan.request, body)`.

- [ ] **Step 4: Run Task 2 tests to verify they pass**

Run:
```sh
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"; C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest tests.python.test_batch_render_outdated -v
```
Expected: PASS.

- [ ] **Step 5: Commit Task 2**

```sh
git add h3_continuity/batch_plan.py h3_continuity/routes.py tests/python/test_batch_render_outdated.py
git commit -m "feat(timeline): add read-only batch-plan preflight endpoint"
```

---

### Task 3: Frontend Batch Step Resolver, Review Dialog & Indexed `QueueFeed`

**Files:**
- Create: `web/h3c_batch_render.mjs`
- Modify: `web/h3c_queue_feed.mjs:131-162`
- Modify: `web/h3c_timeline_editor.mjs:67-88` (`buildRunRequest`)
- Test: `tests/web/batch_render.test.mjs`, `tests/web/queue_feed.test.mjs`

**Interfaces:**
- Consumes: `POST /h3c/timeline/batch-plan` JSON payload shape from Task 2.
- Produces:
  - `web/h3c_batch_render.mjs`:
    - `resolveBatchSteps(plan, selectedKeys)` returning `{steps, locked_required, auto_dependents, skip_outdated_blocked, affected_replacements, unrendered_step_count, soft_warnings}`.
    - `openBatchRenderDialog({plan, mount = document.body, opener = null})` returning `Promise<{action: 'render' | 'skip_outdated' | 'cancel', steps?: Array, selectedKeys?: Set<string>}>`.
  - `web/h3c_queue_feed.mjs`: `QueueFeed._postNext()` calls `this.post(this.posted)`.
  - `web/h3c_timeline_editor.mjs`: `buildRunRequest({..., unfreezeEnding = false})` sets `request.unfreeze_ending = true` when truthy.

- [ ] **Step 1: Write failing JS tests in `tests/web/batch_render.test.mjs` and `tests/web/queue_feed.test.mjs`**

1. In `tests/web/queue_feed.test.mjs`:
   - Add test `'post receives the 0-based step index and ahead: 1 never posts step 2 after step 1 fails'`: asserts `post` is called with `0`, then `1` only after `execution_success` on run 0, and stops immediately on `execution_error` on run 1 without ever calling `post(2)`.
2. Create `tests/web/batch_render.test.mjs` (using `tests/web/fake_dom.mjs`):
   - `buildRunRequest` emits `unfreeze_ending: true` when `unfreezeEnding: true` and omits it when false/unset.
   - `resolveBatchSteps` mirrors Python `resolve_steps`:
     - Compatible continuing clip preserved (`unfreeze_ending: false`); both outdated → `unfreeze_ending: true` on earlier clip.
     - Incompatible continuation locks immediate follower only (`locked_required`), unlocks when parent unchecked.
     - **Review Focus #1 (No lock deadlock):** Outdated Clip 1 ← Outdated Clip 2 (`unrendered_count: 0`): initially Clip 1 is locked by Clip 2; unchecking Clip 2 unlocks Clip 1; clearing `selectedKeys` leaves `locked_required` empty and `steps` empty. When `pending` Clip 3 depends on Clip 2 → Clip 1, clearing `selectedKeys` keeps both Clip 1 & Clip 2 locked and sets `skip_outdated_blocked.blocked === true`.
     - **Review Focus #5:** Unchecking all outdated items when `unrendered > 0` and not blocked produces only unrendered steps with zero `unfreeze_ending` flags; when `unrendered === 0`, produces `steps.length === 0`.
     - Soft memory/loop dependent that is `done` auto-pulls into `auto_dependents`; if `outdated` and unchecked, emits a `soft_warnings` entry instead of locking.
     - `defer_full_video` is `true` on steps `0..N-2` and `false` on step `N-1`.
   - `openBatchRenderDialog` DOM tests (install fake `document`, `showModal`, `close`):
     - Renders all outdated items checked by default with reasons, deferred badge, required badge, indented `↳ Also rebuilds / Also updates` sub-rows, affected replacement notice, and live render-order strip.
     - Toggling checkboxes live-updates the render-order strip and primary button label (`Render N in order` / `Re-render N in order`).
     - `Select none` unchecks all unlocked items; when `unrendered === 0`, primary button becomes `disabled`.
     - `Skip outdated (M)` button is shown when `unrendered > 0`, hidden when `unrendered === 0`, and `disabled` with explanatory `title` when `skip_outdated_blocked.blocked === true`.
     - Clicking primary button resolves `{action: 'render', steps}`, clicking `Skip outdated` resolves `{action: 'skip_outdated'}`, clicking `Cancel` / pressing `Escape` / backdrop click resolves `{action: 'cancel'}` and removes the dialog.

- [ ] **Step 2: Run JS tests to verify they fail**

Run:
```sh
node --test tests/web/batch_render.test.mjs tests/web/queue_feed.test.mjs
```
Expected: FAIL (`Cannot find module '../../web/h3c_batch_render.mjs'`, missing `unfreeze_ending` / index arg).

- [ ] **Step 3: Implement `web/h3c_batch_render.mjs`, `web/h3c_queue_feed.mjs`, and `buildRunRequest`**

1. `web/h3c_queue_feed.mjs`: change `return await this.post();` in `_postNext()` to `return await this.post(this.posted);`.
2. `web/h3c_timeline_editor.mjs`: add `unfreezeEnding = false` parameter to `buildRunRequest(...)` and set `if (unfreezeEnding) request.unfreeze_ending = true;`.
3. `web/h3c_batch_render.mjs`:
   - Implement `resolveBatchSteps(plan, selectedKeys)` matching `h3_continuity/batch_plan.py:resolve_steps` verbatim (plus `unrendered_step_count` and `soft_warnings` map for unchecked outdated memory/loop dependents).
   - Inject dark-theme modal CSS (`STYLE_ID = 'h3cb-batch-style'`, matching `h3cl-dialog` colors `#1d2027` / `#2c313c` / `#dfe3ea` / `#3d6bb8` / `#f0c47a`, `z-index: 1600`, `::backdrop`).
   - Implement `openBatchRenderDialog({plan, mount, opener})` using native `<dialog class="h3cb-batch-dialog">`, full keyboard (`Escape`, stopPropagation) & backdrop dismiss handling, live re-render of rows/badges/order strip/footer buttons on checkbox toggle or `Select all`/`Select none`, and focus restoration to `opener` on close.

- [ ] **Step 4: Run JS tests to verify Task 3 passes**

Run:
```sh
node --test tests/web/batch_render.test.mjs tests/web/queue_feed.test.mjs
```
Expected: PASS.

- [ ] **Step 5: Commit Task 3**

```sh
git add web/h3c_batch_render.mjs web/h3c_queue_feed.mjs web/h3c_timeline_editor.mjs tests/web/batch_render.test.mjs tests/web/queue_feed.test.mjs
git commit -m "feat(ui): add batch render review dialog, step resolver, and indexed QueueFeed"
```

---

### Task 4: Studio Toolbar, Node Face & Lazy Per-Step `queueSteps` Wiring

**Files:**
- Modify: `web/h3c_timeline_editor.mjs:1530-1565,3217-3430,4032-4080`
- Modify: `web/h3c_timeline_face.mjs:128-138`
- Modify: `web/h3c_timeline.js:270-360,1938-1955,2740-2820`
- Test: `tests/web/batch_render.test.mjs`

**Interfaces:**
- Consumes: `resolveBatchSteps`, `openBatchRenderDialog` from `web/h3c_batch_render.mjs`; `QueueFeed` from `web/h3c_queue_feed.mjs`; `POST /h3c/timeline/batch-plan` from Task 2.
- Produces:
  - `TimelineEditor.outdatedCount() -> number`
  - `TimelineEditor.queue()` (orchestrates managed bypass, fast-path when `outdated === 0`, preflight + dialog + snapshot check + `submitSteps(steps)`)
  - `TimelineEditor.submitSteps(steps)` calling `host.queueSteps(steps)`
  - `TimelineFace.update({summary, progress, allLabel, canRender, canRenderNext, canRenderAll})`
  - `TimelineHost.batchPreflight()`, `TimelineHost.queueSteps(steps)`, `TimelineHost.isManaged()`.

- [ ] **Step 1: Add failing UI integration tests to `tests/web/batch_render.test.mjs`**

Add tests exercising `TimelineEditor`, `TimelineFace`, and `queueSteps` behavior:
- `test_render_head_and_face_states_across_all_four_combinations`: verifies `renderButton` label, `renderButton.disabled`, `renderNextButton.disabled`, and `TimelineFace.update({canRenderNext, canRenderAll})` for:
  1. `(remaining=0, outdated=0)` → `'All rendered'`, both disabled.
  2. `(remaining=3, outdated=0)` → `'Render 3 remaining'`, both enabled.
  3. `(remaining=3, outdated=2)` → `'Render 3 remaining (+2 outdated)'`, both enabled.
  4. `(remaining=0, outdated=2)` → `'Re-render 2 outdated'`, `renderButton` enabled, `renderNextButton` disabled; imported / `source_take` / `freeze` clips are excluded from `outdatedCount()`.
- `test_editor_queue_fast_path_when_no_outdated`: when `outdated === 0`, `editor.queue()` calls `host.queue(remaining)` directly and never calls `host.batchPreflight`.
- `test_editor_queue_managed_submits_directly`: when `host.isManaged()` returns `true` and `(remaining=0, outdated=2)`, `editor.queue()` submits without opening the native dialog.
- `test_editor_queue_dialog_paths_and_snapshot_guard`:
  - `'cancel'` → queues nothing.
  - `'skip_outdated'` → calls `host.queue(remaining)`.
  - `'render'` with all outdated unchecked (`unrendered > 0`, **Review Focus #5**) → falls back to `host.queue(remaining)` (untargeted, no `unfreeze_ending`).
  - `'render'` with mixed steps → calls `host.queueSteps(steps)` in exact order.
  - **Review Focus #3 (Snapshot mismatch):** mutating timeline snapshot while dialog is open causes `editor.queue()` to report an error in `status` and queue nothing.
- `test_lazy_per_step_preparation_and_rollback`: **(Review Focus #2 & #3)** Unit-test the extracted `prepareStepForPost` / `queueSteps` flow (export a testable helper from `web/h3c_batch_render.mjs` or `web/h3c_timeline_editor.mjs` so Node tests execute the exact code without needing ComfyUI's `app` singleton):
  - Two trimmed clips `[b1, b2]` with `seed_mode: 'randomize'`: before Step 0 posts, ONLY `b1` has `commitClipEditsForRender` and seed roll applied while `b2` retains its `trim_out` and original seed.
  - If Step 0 fails before ComfyUI accepts `/prompt`, `b1`'s `editBackup` is restored and `b2` is untouched.
  - If Step 0 succeeds and `b2` was deleted from `state.boxes` before Step 1 posts, Step 1 throws a clear error naming the missing clip instead of targeting a wrong index.

- [ ] **Step 2: Run JS tests to verify they fail**

Run:
```sh
node --test tests/web/batch_render.test.mjs
```
Expected: FAIL (`outdatedCount` undefined, `renderButton.disabled` is `true` when `remaining === 0 && outdated > 0`, etc.).

- [ ] **Step 3: Implement wiring in `web/h3c_timeline_editor.mjs`, `web/h3c_timeline_face.mjs`, and `web/h3c_timeline.js`, then restamp module versions**

1. `web/h3c_timeline_editor.mjs`:
   - Import `{openBatchRenderDialog}` from `./h3c_batch_render.mjs` (and export pure `prepareBatchStep({state, step, context, undoStep, commit})` helper so `TimelineHost.queueSteps` and Node tests share the exact lazy per-step trim/seed + rollback logic!).
   - Add `outdatedCount()` counting eligible (non-imported, non-`source_take`, non-`freeze`) outdated boxes and outdated video layers of eligible boxes.
   - Update `renderHead()` labels, tooltips, and independent disabled state for `this.renderButton` vs `this.renderNextButton` (also disabling both while `this.batchBusy` is true during async preflight/dialog).
   - Update `queue()` per Spec Section 4.3 (managed bypass, `!outdated` fast-path, `batchBusy` guard set in `try/finally` around preflight + dialog, `host.batchPreflight()`, `openBatchRenderDialog`, snapshot check, `'skip_outdated'` / `'render'` fallback / `submitSteps(steps)`).
   - Add `submitSteps(steps)` guarding `promptDraftsReady` / `readOnly` / `queuing` / `seedInput.validity` and delegating to `this.host.queueSteps(steps)`.
2. `web/h3c_timeline_face.mjs`:
   - In `update({summary, progress, allLabel, canRender, canRenderNext, canRenderAll})`, set `this.nextButton.disabled = !(canRenderNext ?? canRender)` and `this.allButton.disabled = !(canRenderAll ?? canRender)`.
3. `web/h3c_timeline.js`:
   - Expose `isManaged: () => Boolean(this.project)`, `batchPreflight: () => this.batchPreflight()`, `queueSteps: (steps) => this.queueSteps(steps)` on the editor host object.
   - Implement `batchPreflight()`: flushes unsaved edits (`project.save()` / `saved.flush({ifDirty: true})`), captures snapshot, resolves linked workflow snapshot if any setting in `requestBody().settings` is `null` (same pattern as `prepareRegeneration`), POSTs `/h3c/timeline/batch-plan`, and returns `{plan, snapshot, isUnchanged: () => stringifyJSON([this.requestBody(), this.project?.project?.revision]) === snapshot}`.
   - Update `postRun(definitions, box, bridge, one, receipt, layer = null, { patch = null, flatten = null, seedOverride = null, deferFullVideo = false, unfreezeEnding = false } = {})` to forward `unfreezeEnding` into `buildRunRequest(...)`.
   - Implement `queueSteps(steps)`: uses `prepareBatchStep` lazily inside `postStep(stepIndex)`, passes `unfreezeEnding: Boolean(step.unfreeze_ending)` and `deferFullVideo: stepIndex < steps.length - 1` into `postRun(...)`, updates `this.requested` / `this.requestedBridge`, restores `editBackup` if `postRun` throws, and runs `steps.length === 1` directly or `new QueueFeed({total: steps.length, ahead: 1, post: postStep, ...})` for `steps.length > 1`.
   - In `showProgress()`, pass `canRenderNext: !editor.renderNextButton.disabled` and `canRenderAll: !editor.renderButton.disabled` to `this.face.update(...)`.
4. Run `node tools/module_versions.mjs` to stamp `?v=` cache-busting hashes on all modified/new `.mjs` imports.

- [ ] **Step 4: Run JS test suite + module version check**

Run:
```sh
node tools/module_versions.mjs --check && node --test tests/js/*.test.mjs tests/web/*.test.mjs
```
Expected: PASS (all JS tests + module version check green).

- [ ] **Step 5: Commit Task 4**

```sh
git add web/h3c_batch_render.mjs web/h3c_queue_feed.mjs web/h3c_timeline_editor.mjs web/h3c_timeline_face.mjs web/h3c_timeline.js tests/web/batch_render.test.mjs
git commit -m "feat(studio): wire batch render outdated review dialog and sequential step execution"
```

---

### Task 5: MCP Parity, Coverage Guardrails, Docs & Shipped Skills

**Files:**
- Modify: `h3_continuity/agent_api/coverage.json`
- Modify: `mcp_adapter/src/h3c_mcp/context.py:42-72`
- Modify: `mcp_adapter/src/h3c_mcp/jobs.py:30-38,420-505`
- Modify: `mcp_adapter/src/h3c_mcp/tools/timeline.py:1720-1782`
- Modify: `docs/MCP.md:194-205`
- Modify: `guide/automation/mcp.md`
- Modify: `guide/build/timeline.md:75-115`
- Modify: `guide/getting-started/first-sequence.md:75-85`
- Modify: `skills/h3-continuity-api/SKILL.md`
- Test: `mcp_adapter/tests/test_native_jobs.py`

**Interfaces:**
- Consumes: `POST /h3c/timeline/batch-plan` from Task 2; transient `unfreeze_ending` key from Task 1.
- Produces:
  - `VideoSelection(kind, ids, rerender, rebuild_continuity, defer_full_video, include_outdated=False, unfreeze_ending=False)`.
  - `h3_plan_video` route declaration including `'POST /h3c/timeline/batch-plan'`.
  - Coverage classification `"POST /h3c/timeline/batch-plan": {"status": "mcp_covered", "tools": ["h3_plan_video"]}`.

- [ ] **Step 1: Write failing MCP tests in `mcp_adapter/tests/test_native_jobs.py`**

Add tests covering:
- `test_all_selection_with_include_outdated_uses_batch_plan_and_sets_unfreeze_ending`: stubs `POST /h3c/timeline/batch-plan` returning a multi-step plan whose first step is `{kind: 'box', id: 'a', number: 1, role: 'outdated', unfreeze_ending: True, defer_full_video: True}` followed by Clip 2; asserts `h3_plan_video` / `NativeJobs.prepare` with `selection={'kind': 'all', 'include_outdated': True}` selects unit `a`, attaches `batch_plan` summary to `plan`, skips blocking regeneration preflight, and injects `render_box: 1` + `unfreeze_ending: True` into the submitted prompt without mutating `self.line`.
- `test_boxes_selection_with_unfreeze_ending_and_conflict_with_rebuild_continuity`: asserts `selection={'kind': 'boxes', 'ids': ['a'], 'unfreeze_ending': True}` injects `unfreeze_ending: True` and bypasses continuity preflight, while passing both `unfreeze_ending: True` and `rebuild_continuity` raises `StudioError(code='invalid_arguments')`.
- `test_managed_selection_rejects_unfreeze_ending_and_accepts_include_outdated`: asserts `VideoSelection(kind='all', include_outdated=True).wire_managed()` returns `{'kind': 'all'}` and `VideoSelection(kind='boxes', ids=['a'], unfreeze_ending=True).wire_managed()` raises `StudioError(code='unsupported_target_operation')`.

- [ ] **Step 2: Run MCP adapter tests + coverage guardrail to verify they fail**

Run:
```sh
python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v
```
Expected: FAIL (`POST /h3c/timeline/batch-plan` unclassified in `coverage.json`; new `test_native_jobs.py` tests fail).

- [ ] **Step 3: Implement MCP parity, coverage classification, docs, and skills**

1. `h3_continuity/agent_api/coverage.json`: classify `"POST /h3c/timeline/batch-plan"` as `"status": "mcp_covered"`, `"tools": ["h3_plan_video"]`.
2. `mcp_adapter/src/h3c_mcp/context.py`: add `include_outdated: bool = False` and `unfreeze_ending: bool = False` to `VideoSelection`; update `wire_native()` and `wire_managed()` (raising `StudioError(..., code='unsupported_target_operation')` on `unfreeze_ending=True` in `wire_managed()`).
3. `mcp_adapter/src/h3c_mcp/jobs.py`:
   - Add `'unfreeze_ending'` to `_TRANSIENT_RENDER_KEYS`.
   - In `NativeJobs._prepare(...)`:
     - If `selection.get('unfreeze_ending') and selection.get('rebuild_continuity') is not None`: raise `StudioError('unfreeze_ending cannot be combined with rebuild_continuity.', code='invalid_arguments')`.
     - If `kind == 'all' and selection.get('include_outdated')`: POST `/h3c/timeline/batch-plan` with `{name, timeline: encoded(line).decode(), settings: context['settings'], workflow: api, timeline_node: node}`; if `not bp.get('ok')`, raise `StudioError(...)`; pick `first_step = (bp.get('steps') or [None])[0]`; map `first_step` (`box` / `layer` / `bridge`) to `unit`, attach `batch_plan` summary (`total_steps`, `outdated_count`, `steps`, `affected_replacements`, `skip_outdated_blocked`) to `plan`, and record `use_unfreeze = bool(first_step and first_step.get('kind') == 'box' and first_step.get('unfreeze_ending'))`.
     - When `kind == 'boxes' and selection.get('unfreeze_ending')`: set `use_unfreeze = True`.
     - When `use_unfreeze` is True on a box `unit`: skip `/h3c/timeline/regeneration` preflight (`blocked = False`) and set `line['unfreeze_ending'] = True`.
4. `mcp_adapter/src/h3c_mcp/tools/timeline.py`: add `'POST /h3c/timeline/batch-plan'` to `h3_plan_video`'s `routes` tuple and update docstrings of `h3_plan_video` and `h3_render_video`.
5. Docs & skills:
   - `docs/MCP.md`: update `h3_plan_video` and `h3_render_video` `VideoSelection` parameter lists, routes (`POST /h3c/timeline/batch-plan`), and behavior text for `include_outdated` and `unfreeze_ending`.
   - `guide/automation/mcp.md`: mention `include_outdated` in the plan/render workflow note.
   - `guide/build/timeline.md` & `guide/getting-started/first-sequence.md`: update `▶ Render N remaining` / `Re-render N outdated` and Outdated clips sections to describe the batch review dialog, selective inclusion, prerequisite locking, and order preservation.
   - `skills/h3-continuity-api/SKILL.md`: note `selection.include_outdated=True` and `selection.unfreeze_ending=True` on `h3_plan_video`/`h3_render_video`.

- [ ] **Step 4: Run ALL required verification gates**

Run:
```sh
node tools/module_versions.mjs --check
node tests/run.mjs
python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v
uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site
```
Expected: All 5 commands PASS cleanly (note any pre-existing unrelated `test_ph3_image_lazy.py` failures if present on this host, zero new failures).

- [ ] **Step 5: Commit Task 5**

```sh
git add h3_continuity/agent_api/coverage.json mcp_adapter/ docs/MCP.md guide/ skills/h3-continuity-api/SKILL.md
git commit -m "feat(mcp,docs): add include_outdated/unfreeze_ending parity and sync docs"
```
