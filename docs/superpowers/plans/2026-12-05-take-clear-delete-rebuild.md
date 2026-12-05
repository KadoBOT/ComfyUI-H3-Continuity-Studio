# Clip Take Clear, Delete Current Take, and Mobile Rebuild Button Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add "Start new take" (archive active clip take and vacate clip), "Delete current take" (permanently delete active clip take files and vacate clip), and a companion Rebuild-ending button next to `Generate clip` matching `Ctrl+Click` on mobile and desktop.

**Architecture:** `h3_continuity/store.py` automatically clears `manifest["vacated"]` entries whenever a segment is written for a box, while `h3_continuity/takes.py` and `routes.py` expose `/h3c/timeline/takes/clear` and `takes.delete(scope="current")` and skip vacated boxes in `_follow_sequence` / `takes.status`. On the frontend, `web/h3c_takes.mjs` adds `New take` and `Delete` buttons to the clip `In use:` row, and `web/h3c_timeline_editor.mjs` adds `boxRebuildButton` right next to `boxRenderButton` sharing the exact `queueBox(..., {rebuild: true})` path.

**Tech Stack:** Python (`unittest`, `aiohttp` routes), JavaScript ESM (`node:test`), `tools/module_versions.mjs`.

**Spec:** [2026-12-05-take-clear-delete-rebuild-design.md](../specs/2026-12-05-take-clear-delete-rebuild-design.md)

## Global Constraints

- Windows-safe take mutations: frontend must dispatch `h3c-takes-changing` before moving/deleting take files and `h3c-takes-changed` + `editor.host.refresh?.()` after.
- Checkpoint/split/comp safety: `takes.delete(scope="current")` must never delete files whose `entry["created"]` is in `project_store.referenced_takes` or the posted timeline's `source_take` references.
- Zero module-version drift: run `node tools/module_versions.mjs --write` and verify `node tools/module_versions.mjs --check` passes.
- Verification commands: `node tools/module_versions.mjs --check`, `node tests/run.mjs`, `git diff --check`.

## Review Focus

1. **Auto-follow resurrection after Clear or Delete-current:** Status poll with `follow: true` immediately after clearing or deleting the current take (when another saved take with the same seed exists in `takes/`) must keep the clip empty instead of putting a take back.
2. **Re-enabling auto-follow / restoring after Clear:** Clicking `Use` on an archived take (or saving a new render) must remove the box from `manifest["vacated"]` so normal take behavior resumes cleanly.
3. **Protected active take on Delete-current:** Attempting `delete(scope="current", apply=True)` on an active take referenced by a checkpoint or active `source_take`/comp must keep files intact, return `count=0, protected_by_checkpoints=1`, and in the UI suggest using `New take`.
4. **Busy sequence rejection:** Both `takes.clear` and `takes.delete(scope="current")` must return `{ok: False, error: takes.BUSY}` when `takes.busy(folder)` is True.
5. **Rebuild button state transitions:** `boxRebuildButton` must hide when `!keptEnding` or when a layer is selected, disable whenever `boxRenderButton` is disabled or during `queueBatchTarget`, and trigger `queueBox(takeCount, {rebuild: true})`.

---

### Task 1: Backend `vacated` Guard, `takes.clear`, `takes.delete(scope="current")`, and Route

**Files:**
- Modify: `h3_continuity/store.py` (`write_manifest`)
- Modify: `h3_continuity/takes.py` (`_follow_sequence`, `status`, `clear`, `delete`, `_delete_current`)
- Modify: `h3_continuity/routes.py` (`CLEAR_TAKE_ROUTE`, `timeline_clear_take`, route registration)
- Create: `tests/python/test_take_clear_and_delete_current.py`

**Interfaces:**
- Produces:
  - `POST /h3c/timeline/takes/clear` -> `takes.clear(body)` returning `{"ok": True, "archived": bool, "folder"?: str}` or `{"ok": False, "error": str}`
  - `POST /h3c/timeline/takes/delete` with `scope: "current", box: box_id, apply: bool` -> `{"ok": True, "count": int, "bytes": int, "protected_by_checkpoints": int, "protected_note"?: str}` or `{"ok": False, "error": str}`
  - `store.write_manifest(folder, manifest)` automatically removes any active `manifest["segments"]` box ID from `manifest["vacated"]`.

- [ ] **Step 1: Write failing backend tests** in `tests/python/test_take_clear_and_delete_current.py` covering:
  - `takes.clear` archives the active segment into `takes/`, removes it from `manifest["segments"]`, clears `full_video`/`preview_video`/`partial_video`, adds `box_id` to `manifest["vacated"]`, and subsequent `takes.status(..., follow=True)` does NOT put the archived take back.
  - `takes.use` on the archived take restores it and `store.write_manifest` automatically drops `box_id` from `manifest["vacated"]`.
  - Saving a fresh segment (`store.write_manifest` with `box_id` in `segments`) automatically drops `box_id` from `manifest["vacated"]`.
  - `takes.delete` with `scope="current"` supports `apply=False` (dry-run returns `count=1, bytes>0`, files remain) and `apply=True` (removes `<stem>.*`/`<stem>_*` files, removes segment from manifest, clears assembled videos, marks `vacated`, prevents follow from resurrecting another same-seed take).
  - `takes.delete(scope="current")` refuses to delete when `entry["created"]` is protected by timeline `source_take`/comp or `project_store.referenced_takes`, returning `count=0, protected_by_checkpoints=1` with files untouched.
  - Both `takes.clear` and `takes.delete(scope="current")` reject when `takes.busy` is True.
  - `routes.CLEAR_TAKE_ROUTE == "/h3c/timeline/takes/clear"` and `routes.timeline_clear_take` delegates to `takes.clear`.

- [ ] **Step 2: Run the new Python test file and verify it fails**
  - Run: `COMFY_ROOT=C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest tests/python/test_take_clear_and_delete_current.py -v`
  - Expected: FAIL (`AttributeError: module 'h3_continuity.takes' has no attribute 'clear'`, missing `scope="current"`, missing `CLEAR_TAKE_ROUTE`).

- [ ] **Step 3: Implement backend changes**
  - `h3_continuity/store.py`: in `write_manifest(folder, manifest)`, prune any `box_id` present in `{box_of(item) for item in manifest.get("segments", [])}` from `manifest["vacated"]` and pop `"vacated"` when empty.
  - `h3_continuity/takes.py`:
    - Skip `item.id in set(sequence.manifest.get("vacated") or ())` in `_follow_sequence` and in `status`'s optimistic read-lock check.
    - Add `clear(body)` using `sequence_lock`, `authorize_sequence(..., "take_clear")`, `busy`, `store.archive_box`, popping `full_video`/`draft_video`/`preview_video`/`partial_video`, adding `box_id` to `manifest["vacated"]`, writing manifest, reloading.
    - Handle `scope == "current"` in `delete(body)` before `_chosen`: look up `sequence.in_use("box", box_id)`, run the same `protected` check, sum bytes of `store._stem_files(folder, current["stem"])`, and when `apply is True` verify every file's `realpath` sits directly inside `sequence.folder`, remove files, remove segment from `manifest["segments"]`, pop assembled video keys, add `box_id` to `manifest["vacated"]`, write manifest, reload.
  - `h3_continuity/routes.py`: add `CLEAR_TAKE_ROUTE = "/h3c/timeline/takes/clear"`, `timeline_clear_take`, and register `routes.post(CLEAR_TAKE_ROUTE)(timeline_clear_take)`.

- [ ] **Step 4: Run targeted Python tests and verify PASS**
  - Run: `COMFY_ROOT=C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest tests/python/test_take_clear_and_delete_current.py tests/test_take_rating.py -v`
  - Expected: all tests PASS.

---

### Task 2: Frontend `TakesPanel` `New take` & `Delete` Current Take Actions + `h3c_timeline.js` Guard

**Files:**
- Modify: `web/h3c_takes.mjs` (`TAKES_URLS`, `.h3ctk-in-use` layout CSS, `Section.show`, `TakesPanel.clearCurrent`, `TakesPanel.remove`, `TakesPanel.removeNow`)
- Modify: `web/h3c_timeline.js` (`this.takesClient` project-attached `/clear` guard)
- Modify: `tests/js/take_marks.test.mjs` (or add `tests/js/take_clear_delete_ui.test.mjs`)

**Interfaces:**
- Consumes: Task 1's `POST /h3c/timeline/takes/clear` and `POST /h3c/timeline/takes/delete` (`scope: "current"`).
- Produces:
  - `TakesClient.send('clear', {box})` -> POSTs to `/h3c/timeline/takes/clear`.
  - `TakesPanel.clearCurrent(section)` -> dispatches `h3c-takes-changing` / `h3c-takes-changed`, clears clip `source_take`/`source_box`/`freeze`/`imported`/`import_name` if present, refreshes host status and takes list.
  - `TakesPanel.remove(section, {scope: 'current'})` -> dry-run confirm flow; if protected, notes checkpoint/comp protection and suggests `New take`; on confirm deletes current take, clears clip import/source_take flags if present, refreshes host status and takes list.

- [ ] **Step 1: Write failing JS tests** in `tests/js/take_clear_delete_ui.test.mjs`:
  - `TakesClient.send('clear', {box: 'b1'})` posts to `/h3c/timeline/takes/clear`.
  - `TakesPanel` renders `New take` and `Delete` buttons on the clip `In use:` row when `in_use` is present and `projectAttached !== true`, and hides them when `projectAttached === true` or for bridge/patch sections.
  - Clicking `New take` sends `takes('clear', {box})`, dispatches `h3c-takes-changing` and `h3c-takes-changed`, clears `imported`/`source_take`/`freeze` on the box, calls `editor.host.refresh()`, and re-lists takes.
  - Clicking `Delete` on `In use:` runs `delete` dry-run with `{scope: 'current', box, apply: false}`, shows inline confirmation (`Delete current take (...)? This can’t be undone.`), and confirming sends `apply: true`, dispatches `h3c-takes-changing`/`h3c-takes-changed`, calls `editor.host.refresh()`, and re-lists takes.
  - When `delete(scope: 'current', apply: false)` returns `count: 0, protected_by_checkpoints: 1`, no confirm dialog appears and the status note explains it is protected and suggests `New take`.

- [ ] **Step 2: Run the JS test file and verify it fails**
  - Run: `node --test tests/js/take_clear_delete_ui.test.mjs`
  - Expected: FAIL (`clear` URL undefined, buttons missing).

- [ ] **Step 3: Implement frontend takes changes**
  - `web/h3c_takes.mjs`:
    - Add `clear: '/h3c/timeline/takes/clear'` to `TAKES_URLS`.
    - Make `.h3ctk-in-use` a flex-wrap row (`display: flex; align-items: center; gap: 6px; flex-wrap: wrap;`) so inline buttons align cleanly on desktop and mobile.
    - In `Section.show`, when `inUse` is present and `projectAttached !== true` and `this.kind === 'box'`, append `New take` (`panel.clearCurrent(this)`) and `Delete` (`panel.remove(this, {scope: 'current'})`) buttons, disabled when `!!off`.
    - Add helper `_clearClipSourceState(boxId)` to delete `source_take`, `source_box`, `freeze`, `imported`, `import_name` if present and call `editor.commit()`.
    - Implement `clearCurrent(section)`: checks `waiting(section)`, runs `this.change(section, 'clear', {box: boxId}, ...)` with undoStep if clip fields changed, calls `editor.host.refresh?.()` and `this.ask(boxId)`.
    - Update `remove` / `removeNow`: include `{box: boxId}` for `scope === 'current'`, customize protected-current note to suggest `New take`, customize confirm prompt for `scope === 'current'`, and on `scope === 'current'` success clear clip source state and call `editor.host.refresh?.()`.
  - `web/h3c_timeline.js`: reject `/clear` cleanly when `this.project` is attached (matching `/rate`).

- [ ] **Step 4: Run targeted JS tests and verify PASS**
  - Run: `node --test tests/js/take_clear_delete_ui.test.mjs tests/js/take_marks.test.mjs`
  - Expected: PASS.

---

### Task 3: Companion Rebuild-Ending Button Next to `Generate clip` (`boxRebuildButton`)

**Files:**
- Modify: `web/h3c_timeline_editor.mjs` (`boxRebuildButton` creation, `runGenerate`, `decorateIcon`, `queueBatchTarget`, `renderPanelInfo`)
- Modify: `tests/js/regeneration.test.mjs` (add tests for `boxRebuildButton` visibility, disabled sync, and `{rebuild: true}` queueing)

**Interfaces:**
- Consumes: `TimelineEditor.prototype.queueBox(count, {rebuild: true})`.
- Produces: `editor.boxRebuildButton` beside `editor.boxRenderButton` inside `.h3ctk-render`, visible when `keptEnding && !layer`, disabled in sync with `boxRenderButton` and `queueBatchTarget`.

- [ ] **Step 1: Write failing JS tests** in `tests/js/regeneration.test.mjs` (or `tests/js/take_clear_delete_ui.test.mjs`):
  - `boxRebuildButton` sits directly next to `boxRenderButton` inside `.h3ctk-render`.
  - When a following rendered clip continues from the selected clip (`keptEnding === true`), `boxRebuildButton.hidden` is `false` and clicking it calls `queueBox(takeCount, {rebuild: true})` (exact same path as `Ctrl+Click` on `boxRenderButton`, including resetting `countInput` on completion).
  - When there is no following rendered continuation clip (e.g. last clip, or next clip is a Cut, or next clip has no take), or when a layer is picked, `boxRebuildButton.hidden` is `true`.
  - `boxRebuildButton.disabled` mirrors `boxRenderButton.disabled` (including during `queueBatchTarget`).

- [ ] **Step 2: Run the JS test file and verify it fails**
  - Run: `node --test tests/js/take_clear_delete_ui.test.mjs tests/js/regeneration.test.mjs`
  - Expected: FAIL (`boxRebuildButton` undefined).

- [ ] **Step 3: Implement `boxRebuildButton` in `web/h3c_timeline_editor.mjs`**
  - Extract shared `runGenerate = async (rebuild) => { ... }` inside constructor for both `boxRenderButton` (`!!(event.ctrlKey || event.metaKey)`) and `boxRebuildButton` (`true`).
  - Append `this.boxRebuildButton` right after `this.boxRenderButton` inside `render` (`.h3ctk-render`).
  - Decorate `this.boxRebuildButton` with `decorateIcon(this.boxRebuildButton, 'rewrite', 'New ending')` (or `[this.boxRebuildButton, 'rewrite', 'New ending']` in the icon loop at line 1134).
  - Disable `this.boxRebuildButton` alongside `this.boxRenderButton` in `queueBatchTarget`.
  - In `renderPanelInfo()`, set `this.boxRebuildButton.hidden = !keptEnding || !!layer`, `this.boxRebuildButton.disabled = this.boxRenderButton.disabled`, and a clear tooltip naming clip `this.selected + 1` and following clip `following + 1` (same as `Ctrl+click`).

- [ ] **Step 4: Update module versions and run full verification suite**
  - Run: `node tools/module_versions.mjs --write`
  - Run: `node tools/module_versions.mjs --check`
  - Run: `node tests/run.mjs`
  - Run: `git diff --check`
  - Expected: 0 drift, 0 failures across all JS + Python tests, clean diff.
