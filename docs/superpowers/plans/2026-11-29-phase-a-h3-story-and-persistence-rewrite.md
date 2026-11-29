# Phase A: H3-Story & Unified Persistence Rewrite Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the ~12,700-LOC legacy H3-Story and 4-layer persistence stack with a Studio-native living-beats Story writer, a unified dual AI backend (ComfyUI native `Generate Text` node + single OpenAI-compatible HTTP endpoint), a pure Cast Entity Registry, and a single overwriting `h3c_projects/` store with lightweight JSON checkpoints.

**Architecture:** `H3C_Timeline` owns the project identity (`project_id`), per-clip narrative fields (`beat`, `ending_summary`, `story_outdated`, `prompt_origin`), and a lazy `text_generator` (`STRING`, `raw_link=True, lazy=True`) socket. A single `story_backend.generate_text(system, user, images) -> str` facade routes to either the wired ComfyUI text node (reusing `story_inputs.py`) or one HTTP provider (consuming `llm.ChatError` refusal flags), feeding a lenient flat-JSON/prose writer with 1 retry and zero cascade blocking; persistence collapses into `user/__system/h3c_projects/<project_id>/` (`current.json`, optional `workflow_snapshot.json`, KB-sized `checkpoints/<id>.json` keying `active_takes` by each take's immutable `entry["created"]` metadata ID across `manifest.json` + `takes/<timestamp>/` with zero file moves on save).

**Tech Stack:** Python 3.11+ (ComfyUI `comfy_api.latest`, `aiohttp`, `unittest`), Vanilla ES Modules in `web/` (`node --test`, zero bundler/CDN), MCP adapter (`uv run --project mcp_adapter python -m unittest`).

**Spec:** `docs/superpowers/specs/2026-11-29-h3-story-rewrite-and-magnetic-cut-design.md`

## Global Constraints

- Do not alter MiniMax H3's render engine, `17k+5`/`17k` frame grid, latent carry, continuity protection (`h3_continuity/protection.py`), or video output bytes (`PRODUCT.md:22, 39`).
- Vanilla ES Modules in `web/` (zero bundler, zero npm runtime deps, zero external CDN URLs); run `node tools/module_versions.mjs --write` after any `web/` edit.
- Managed Project store (`/h3c/api/v1/projects`, `h3_continuity/timeline_api/`) stays completely separate and untouched.
- `H3C_Timeline.text_generator` MUST be `raw_link=True, lazy=True` and omitted from `check_lazy_status()` so video renders never evaluate text generation.
- `prompt_fields.py` and `h3c_prompt_fields.mjs` MUST keep full round-trip parsing/emission for all 37 `SHOT_FIELDS` plus 5 structured sections (including `Shot size:` and `Camera position:`).
- Never silently overwrite `prompt_origin == "manual"` or already-rendered clips without explicit user confirmation; never deep-copy `.mp4`/`.safetensors` on checkpoint save or restore, and never move active `seg_NNNN.*` out of playback on checkpoint save.
- All Python root tests run via `python -m unittest discover -s tests -t . -p <pattern> -v` (using `$H3_PYTHON` / ComfyUI embedded Python); JS tests via `node --test`; MCP tests via `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`.

## Review Focus

1. **Zero-move checkpoint save, repeatable/shared restore & rollback:** Saving a checkpoint must perform zero file moves (active `seg_NNNN.*` stays playable), restoring the same checkpoint twice or restoring across two checkpoints sharing a take must succeed via immutable `entry["created"]` lookup across `manifest.json` + `takes.saved_takes(folder)`, and if a referenced take is missing or a swap fails mid-restore, restore must roll back active takes atomically (`store.undo_moves`) without losing the automatic `"Before restore"` safety checkpoint — pinned in Task 1 (`test_checkpoint_save_zero_moves_and_repeatable_shared_restore`, `test_checkpoint_restore_rolls_back_on_missing_take`).
2. **ComfyUI `TextGenerateV2` with truncated MiniMax H3 CLIP or default `max_length=512`:** Wiring a node whose `max_length` is left at default `512` on a multi-clip outline must auto-raise to `>= 2048` on the cloned prompt (without mutating the user's node), and video rendering must NEVER trigger `text_generator` — pinned in Task 2 (`test_comfy_node_raises_outline_max_length_and_stays_lazy`).
3. **LLM refuses `json_schema`/`reasoning_effort` or emits plain prose on retry:** An HTTP provider returning HTTP 400 with `refuses_format` / `refuses_thinking`, or a local `TextGenerateV2` returning non-JSON prose twice, must NOT fail the box — fallback drops refused params and accepts clean prose as `prompt` — pinned in Task 3 (`test_writer_falls_back_on_provider_refusal_and_prose_retry`).
4. **Downstream ripple vs manual/rendered clip protection:** Editing clip 1's `beat` when clip 2 is hand-edited (`prompt_origin="manual"`) and clip 3 is rendered must flag both `story_outdated=True`, and `ripple` without `include_protected=True` must skip both while rewriting only eligible AI-owned unrendered clips — pinned in Task 3 (`test_ripple_protects_manual_and_rendered_clips`).
5. **Take pruning vs checkpoint references:** Calling `takes.delete` (`scope="other"` or `"unusable"`) must skip any take whose immutable `entry["created"]` ID is referenced by a saved checkpoint in `h3c_projects/` and report the protected count — pinned in Task 1 (`test_take_prune_skips_checkpoint_referenced_takes`).

---

## File Structure

### Created
- `h3_continuity/project_store.py` — Unified `user/__system/h3c_projects/<project_id>/` persistence (`current.json`, `workflow_snapshot.json`, `checkpoints/<id>.json`, image-description cache, `Duplicate project`, lightweight JSON Export/Import, one-way legacy `h3c_state` import).
- `h3_continuity/story_backend.py` — Unified dual AI provider (`generate_text(system, user, images, *, config, snapshot, timeline_id, ...) -> str`): ComfyUI lazy `text_generator` runner (via `story_inputs.py` + `H3C_StillImageSource`) and single HTTP provider (with `llm.ChatError` refusal fallbacks + `story_vram.py`).
- `h3_continuity/story_writer.py` — Living-beats Story engine: `outline()`, `expand_clip()`, `ripple_downstream()`, flat 4–5 field JSON parser + lenient prose fallback + 1 retry, non-blocking error notes, `@mention`/`<d>` hygiene.
- `web/h3c_project_store.mjs` — Frontend project persistence client (debounced `current.json` overwrite, non-blocking canvas-vs-disk conflict banner, lightweight checkpoint popover API, Duplicate, Export/Import JSON).
- `web/h3c_story_client.mjs` — Frontend Story authoring client (outline, expand clip, ripple downstream, dual-backend source selector, single HTTP settings).
- Tests: `tests/python/test_project_store.py`, `tests/python/test_story_backend.py`, `tests/python/test_story_writer.py`, `tests/python/test_story_helpers_ported.py`, `tests/js/project_store.test.mjs`, `tests/js/story_client.test.mjs`.

### Modified
- `h3_continuity/timeline.py` & `web/h3c_timeline_model.mjs` — Parse/serialize top-level `story` (`title`, `premise`, `rules`, `template`, `idea_images`, `continuity_notes`) and per-box `beat`, `ending_summary`, `story_outdated`, `prompt_origin`.
- `h3_continuity/timeline_node.py` — Add optional `project_id` (`STRING`, default `""`) and lazy `text_generator` (`STRING`, `raw_link=True, lazy=True`, omitted from `check_lazy_status()`).
- `h3_continuity/takes.py` — Skip any take whose immutable `entry["created"]` ID is in `project_store.referenced_takes(sequence)` during `delete()`, returning `protected_by_checkpoints` count.
- `h3_continuity/timeline_prepare.py` — Move `GUIDE`, `H3_WRITING_GUIDANCE`, `TRANSITION_GUIDANCE` constants out of `story_prompts.py` (imported at line 29) before deleting `story_prompts.py` in Task 3.
- `h3_continuity/h3_prompt_validate.py` & `h3_continuity/h3_prompt_schema.py` — Keep `h3_prompt_validate.py` and ALL live symbols imported by `prompt_fields.py:7` and `h3_prompt_compile.py:5`; delete ONLY retired `validate_analysis`, `validate_prompt`, `_settle`, `_settle_analysis`, `analysis_schema`, `prompt_schema`.
- `h3_continuity/routes.py` — Register `/h3c/projects/*` (Task 1) and simplified `/h3c/story/*` routes (Tasks 2–3); remove retired `/h3c/state`, `/h3c/stories/*`, `/h3c/generations/*` routes in Task 6 once their final callers migrate.
- `h3_continuity/story_bible.py` & `web/h3c_cast.mjs` — Pure Entity Registry (`entities`, `style`, `looks`, `pins`, `voice_clip`, `box.schedule`); remove `box.source` compilation, `recompile`, `build`, `link`, `differs`, `reworded`.
- `h3_continuity/story_node.py` & `web/h3c_story.js` — Thin deprecated `H3C_Story` backward-compat shim + one-way legacy workflow import.
- `h3_continuity/story_templates.py` — Drop bible/non-bible branching; expose single `load_prompt_block(template_id)`.
- `h3_continuity/still_prompt_preparation.py`, `h3_continuity/image_descriptions.py`, `h3_continuity/story_check.py` — Port onto `story_backend.generate_text` (no `H3C_Story` or `box.source` dependency; `image_descriptions` cache moved to `h3c_projects/`).
- `h3_continuity/story_job.py` — Slim job runner wrapping `story_writer`, `story_check`, `still_prompt_preparation` without cascade-blocking or `saved_state`/`story_library` writes.
- `h3_continuity/agent_api/projects.py` & `mcp_adapter/src/h3c_mcp/{tools.py, jobs.py, receipts.py}` — Point at `project_store` + clean Story/Project routes (remove `story_node` from `Target`, replace `feedback` & `bible:build,link,recompile` with `outline`/`expand`/`ripple`, remove `generation_*`).
- `web/h3c_timeline.js`, `web/h3c_studio.mjs` — Wire `h3c_project_store.mjs` and `h3c_story_client.mjs` cleanly for Phase A and remove all imports of retired JS storage/generation modules in Task 5 (full Magnetic Cut redesign happens in Phase B).

### Deleted (Sequenced So Every Task Commit Stays Green)
- Task 3: `h3_continuity/story_stages.py`, `h3_continuity/story_audio.py`, `h3_continuity/story_guide.py`, `h3_continuity/story_edits.py`, `h3_continuity/story_fast.py`, `h3_continuity/story_bible_write.py`, `h3_continuity/story_prompts.py`, `h3_continuity/story_instructions.py`, `h3_continuity/story_context.py`, `h3_continuity/story_vision.py`, `h3_continuity/story_idea_refs.py`, `web/h3c_story_panel.mjs`, `web/h3c_story_model.mjs`, `web/h3c_story_inputs.mjs` (plus retired functions inside `h3_prompt_validate.py` / `h3_prompt_schema.py` — never delete `h3_prompt_validate.py` itself).
- Task 5 (after `web/h3c_timeline.js` & `web/h3c_studio.mjs` drop legacy imports): `web/h3c_saved_state.mjs`, `web/h3c_story_library.mjs`, `web/h3c_story_groups.mjs`, `web/h3c_story_archive.mjs`, `web/h3c_generation_archive.mjs`, `web/h3c_generations.mjs`.
- Task 6 (after `agent_api/projects.py` & `routes.py` drop legacy imports): `h3_continuity/saved_state.py`, `h3_continuity/story_library.py`, `h3_continuity/story_checkpoints.py`, `h3_continuity/story_names.py`, `h3_continuity/generations.py`.
- Task 6 obsolete tests for deleted subsystems (replaced by the new focused test files above): `tests/test_story_checkpoints.py`, `tests/test_story_names.py`, `tests/python/test_generations.py`, `tests/python/test_ph3_story_instructions.py`, `tests/js/saved_state.test.mjs`, `tests/js/story_groups.test.mjs`, `tests/js/story_library_groups.test.mjs`, `tests/js/generations.test.mjs`, `tests/js/durable_stories.test.mjs`, `tests/js/saved_story_recovery.test.mjs`, `tests/js/story_any_workflow.test.mjs`, `tests/web/saved_state_idle.test.mjs`, `tests/browser/new_generation.py`. *(Note: `tests/browser/read_only_timeline.py` and `tests/browser/studio_workspace_capture.py` stay intact through Phase A and are explicitly owned/migrated by Plan B Task 4 `MU4`.)*

---

## Tasks

### Task 1 (HS1): Unified Project & Persistence Store + Lightweight Checkpoints

**Files:**
- Create: `h3_continuity/project_store.py`, `web/h3c_project_store.mjs`
- Modify: `h3_continuity/takes.py:515-564`, `h3_continuity/timeline_node.py:591-630`, `h3_continuity/routes.py:32-145, 391-420, 474-483`
- Note on deletion ordering: Do **NOT** delete legacy Python/JS persistence modules (`saved_state.py`, `story_library.py`, `story_checkpoints.py`, `story_names.py`, `generations.py`, `h3c_saved_state.mjs`, `h3c_story_library.mjs`, `h3c_story_groups.mjs`, `h3c_story_archive.mjs`, `h3c_generation_archive.mjs`, `web/h3c_generations.mjs`) in Task 1 — `image_descriptions.py`, `agent_api/projects.py`, and `web/h3c_timeline.js` still import them until Tasks 5–6. Keep legacy routes/modules intact alongside `/h3c/projects/*` through Tasks 1–4, then delete JS modules in Task 5 and Python modules/routes in Task 6 so every task commit stays green.
- Test: `tests/python/test_project_store.py`, `tests/js/project_store.test.mjs`

**Interfaces:**
- Consumes: `store.load_manifest`, `store.write_manifest`, `store.move_take`, `store.put_back_take`, `store.undo_moves`, `takes.saved_takes`, `folder_paths.get_system_user_directory("h3c_projects")`.
- Produces (Python `h3_continuity.project_store`):
  - `save_current(project_id, *, title, sequence, timeline, story_settings=None, expected_revision=None) -> dict` (atomic overwrite of `current.json`; returns `{id, revision, updated, conflict?}`)
  - `load_current(project_id) -> dict | None`
  - `save_workflow_snapshot(project_id, workflow_ui, workflow_api) -> dict` (writes `workflow_snapshot.json` ONLY on explicit Render/Save)
  - `list_projects() -> list[dict]`
  - `save_checkpoint(project_id, name, *, timeline, sequence) -> dict` (**zero file moves** — reads `manifest.json` and writes KB-sized `checkpoints/<id>.json` with `active_takes: {box_id: entry["created"]}` covering active clips, bridges, and layers; leaves active `seg_NNNN.*` completely untouched on disk for live playback)
  - `list_checkpoints(project_id) -> list[dict]`
  - `restore_checkpoint(project_id, checkpoint_id) -> dict` (auto-saves `"Before restore"` JSON safety checkpoint first; skips any target already active with matching `entry["created"]`; locates remaining required takes across `manifest.json` + `takes.saved_takes(folder)` by immutable `entry["created"]` and swaps them in via `store.put_back_take`, archiving displaced/extra active takes into `takes/<ts>/` via instant `os.replace` where they stay findable by their own `created` ID; rolls back via `store.undo_moves` on missing take or swap error)
  - `delete_checkpoint(project_id, checkpoint_id) -> dict`
  - `referenced_takes(sequence) -> set[str]` (returns protected `entry["created"]` IDs across all checkpoints for `sequence`; used by `takes.delete` to protect checkpoint takes)
  - `duplicate_project(project_id, new_title) -> dict` (explicit full copy into new `project_id` + new sequence folder)
  - `export_json(project_id) -> dict` / `import_json(payload) -> dict` (lightweight JSON only: metadata + `story_settings` + `timeline` + `bible`)
  - `import_legacy_h3c_state() -> list[dict]` (read-only best-effort migration from `user/__system/h3c_state/`)
- Produces (HTTP routes in `routes.py`, consumed by Phase B `Magnetic Cut` and Task 6 `agent_api`/`mcp_adapter`):
  - `GET /h3c/projects` -> `{projects}`
  - `GET /h3c/projects/{id}` -> `{project, checkpoints, workflow_snapshot?}`
  - `POST /h3c/projects/{id}/save` -> `{id, revision, updated, conflict?}`
  - `POST /h3c/projects/{id}/snapshot` -> `{ok: true}` (explicit Render/Save workflow capture)
  - `POST /h3c/projects/{id}/checkpoints` -> `{checkpoint}`
  - `POST /h3c/projects/{id}/checkpoints/{cid}/restore` -> `{project, safety_checkpoint, checkpoints}`
  - `DELETE /h3c/projects/{id}/checkpoints/{cid}` -> `{ok: true}`
  - `POST /h3c/projects/{id}/duplicate` -> `{project}`
  - `GET /h3c/projects/{id}/export` / `POST /h3c/projects/import` -> lightweight JSON archive
  - `POST /h3c/projects/migrate-legacy` -> `{imported}`
- Produces (`web/h3c_project_store.mjs`): `ProjectStoreClient` (`listProjects()`, `loadProject(id)`, `bind(projectId)`, `scheduleSave(payload)`, `saveNow(payload)`, `saveWorkflowSnapshot(ui, api)`, `checkMismatch(canvasTimeline, canvasRevision)`, `saveCheckpoint(name)`, `restoreCheckpoint(cid)`, `deleteCheckpoint(cid)`, `duplicate(title)`, `exportJson()`, `importJson(data)`).

- [ ] **Step 1: Write failing Python tests for `project_store` and take protection**

In `tests/python/test_project_store.py`:
```python
def test_autosave_overwrites_single_current_json_without_growth():
    # Calling save_current 10 times keeps exactly 1 current.json and increments revision 1..10.
def test_checkpoint_save_zero_moves_and_repeatable_shared_restore():
    # Create sequence with seg_0001.mp4 + .safetensors (entry["created"] == T1) and seg_0002 (T2).
    # Save checkpoint C1 -> assert ZERO file moves (seg_0001 and seg_0002 stay in active folder with identical path/inode/size, zero extra bytes).
    # Replace seg_0002 with T3 (archiving T2 into takes/), save checkpoint C2 (which shares T1 with C1 and references T3).
    # Restore C1 -> auto-creates "Before restore" safety checkpoint, leaves already-active T1 untouched, restores T2 (archiving T3).
    # Restore C2 -> restores T3 while keeping shared T1 intact; then restore C1 a SECOND time -> still succeeds identically!
def test_checkpoint_restore_rolls_back_on_missing_take():
    # Delete archived take holding required entry["created"] on disk; assert restore_checkpoint raises ValueError, active seg_0001 remains untouched, and "Before restore" checkpoint exists.
def test_take_prune_skips_checkpoint_referenced_takes():
    # Save checkpoint referencing take entry["created"] T1, replace active take so T1 lives in takes/<ts>/;
    # call takes.delete(scope="other", apply=True); assert T1 remains on disk and result reports protected_by_checkpoints >= 1.
def test_export_import_json_lightweight_and_no_h3c_state_or_timeline_api_mutation():
    # export_json returns < 50 KB dict with timeline+story_settings+bible and zero media file entries; import_json creates independent project_id; Managed API store untouched.
def test_import_legacy_h3c_state_read_only():
    # Seed synthetic user/__system/h3c_state/ h3-library JSON; import_legacy_h3c_state creates h3c_projects/<id>/current.json while leaving legacy file intact.
```

- [ ] **Step 2: Run Python tests to verify failure**

Run: `python -m unittest discover -s tests/python -t . -p test_project_store.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'h3_continuity.project_store'`)

- [ ] **Step 3: Implement `h3_continuity/project_store.py`, `takes.py` protection, `timeline_node.py` `project_id`, and `/h3c/projects/*` routes**

- Implement `project_store.py` with the exact signatures in **Interfaces** under one `threading.RLock()` and atomic `mkstemp` + `fsync` + `os.replace`. Key `active_takes` by each manifest entry's immutable `entry["created"]` (clips, bridges, layers); `save_checkpoint` performs zero file moves; `restore_checkpoint` writes `"Before restore"` first, skips already-active matching `created` IDs, finds others across `manifest.json` + `takes.saved_takes(folder)` by `entry["created"]`, swaps via `store.put_back_take` (archiving displaced/extra active takes via `os.replace`), and rolls back via `store.undo_moves` on failure.
- In `h3_continuity/takes.py:528`, filter `chosen` against `project_store.referenced_takes(sequence)` by `entry["created"]` and return `protected_by_checkpoints` in the response dict.
- Add optional `io.String.Input("project_id", default="", optional=True, advanced=True)` on `H3C_Timeline` in `timeline_node.py`.
- Register `/h3c/projects/*` in `routes.py` (leaving legacy routes/modules intact until Tasks 5–6 so zero callers break mid-phase).

- [ ] **Step 4: Write failing JS tests and implement `web/h3c_project_store.mjs`**

In `tests/js/project_store.test.mjs`:
- `test_debounced_save_overwrites_without_polling_timer`: verifies edits trigger one debounced POST to `/h3c/projects/{id}/save` (no 1s/5s `setInterval`).
- `test_mismatch_returns_non_blocking_choice`: verifies canvas revision < server revision yields `{mismatch: true, actions: ['keep_saved', 'load_workflow']}` without throwing or locking.
- `test_list_load_and_snapshot_methods`: verifies `listProjects()`, `loadProject(id)`, and `saveWorkflowSnapshot(ui, api)` call `/h3c/projects`, `/h3c/projects/{id}`, and `/h3c/projects/{id}/snapshot`.
Implement `ProjectStoreClient` in `web/h3c_project_store.mjs` and run `node tools/module_versions.mjs --write`.

- [ ] **Step 5: Run tests to verify pass**

Run: `python -m unittest discover -s tests/python -t . -p test_project_store.py -v && node --test tests/js/project_store.test.mjs`
Expected: PASS (0 failures)

- [ ] **Step 6: Commit**

```bash
git add h3_continuity/project_store.py h3_continuity/takes.py h3_continuity/timeline_node.py h3_continuity/routes.py web/h3c_project_store.mjs tests/python/test_project_store.py tests/js/project_store.test.mjs
git commit -m "feat(phase-a): add unified h3c_projects store and lightweight checkpoints"
```

---

### Task 2 (HS2): Unified Dual AI Backend (`text_generator` Lazy Node + Single HTTP Endpoint)

**Files:**
- Create: `h3_continuity/story_backend.py`
- Modify: `h3_continuity/timeline_node.py:605-695`, `h3_continuity/llm.py:192-247`, `h3_continuity/story_inputs.py:17-99`, `h3_continuity/routes.py`
- Test: `tests/python/test_story_backend.py`

**Interfaces:**
- Consumes: `story_inputs._needed`, `story_inputs.resolve`, `llm.complete`, `llm.ChatError`, `story_keys.key_for`, `story_keys.save`, `story_vram.on_this_pc`, `story_vram.take_turn`, `story_vram.unload`, `story_vram.end_turn`, `H3C_StillImageSource`.
- Produces (`h3_continuity.story_backend`):
  - `load_ai_settings() -> dict` / `save_ai_settings(data: dict) -> dict` (persisted in `user/__system/h3c_projects/_ai_settings.json`: `{base_url, model, pictures, thinking, preferred_backend}`; API keys stay in `story_keys.py` by host)
  - `detect_text_generator(snapshot: dict, timeline_id: str) -> dict | None` (resolves `H3C_Timeline.text_generator` raw link -> `{node_id, output_slot, class_type, supports_system_prompt, supports_images, max_length}`)
  - `resolve_backend(snapshot, timeline_id, settings) -> Literal["comfy_node", "http"]` (auto-selects `"comfy_node"` when wired unless `settings["preferred_backend"] == "http"` and HTTP `base_url`/`model` are set)
  - `async generate_text(system: str, user: str, images: list[dict] = (), *, snapshot=None, timeline_id=None, settings=None, comfy=None, job=None, response_format=None, min_max_length: int | None = None, seed_offset: int = 0) -> str`
- Produces (HTTP routes): `GET /h3c/story/settings`, `POST /h3c/story/settings` (single AI config + host key status + detected wired node info), `POST /h3c/story/key` (existing host-key save/forget).

- [ ] **Step 1: Write failing tests for both backends, lazy socket, and refusal fallbacks**

In `tests/python/test_story_backend.py`:
```python
def test_comfy_node_raises_outline_max_length_and_stays_lazy():
    # Verify H3C_Timeline schema defines text_generator with raw_link=True, lazy=True and check_lazy_status omits it.
    # Clone a TextGenerateV2 graph with default max_length=512 and min_max_length=2048: cloned prompt has max_length=2048,
    # system_prompt injected, prompt injected, seed incremented by seed_offset when sampling_mode=='on', PreviewAny attached, original snapshot unmutated.
def test_comfy_node_supports_api_node_and_custom_prompt_fallback_and_images():
    # OpenAIChatNode / custom node without system_prompt prepends system to prompt; TextGenerateV2 with images wires H3C_StillImageSource into images.image1..
def test_http_backend_consumes_refuses_format_thinking_stream_pictures_flags():
    # Mock llm.complete raising ChatError(refuses_format=True), then ChatError(refuses_thinking=True), then ChatError(refuses_stream=True), then returning text;
    # assert generate_text strips each refused parameter and succeeds without failing.
def test_backend_selection_prefers_wired_node_unless_explicitly_toggled_http():
    # Wired text_generator + configured HTTP -> selects 'comfy_node' by default; preferred_backend='http' selects 'http'.
```

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m unittest discover -s tests/python -t . -p test_story_backend.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'h3_continuity.story_backend'`)

- [ ] **Step 3: Implement `H3C_Timeline.text_generator` and `h3_continuity/story_backend.py`**

- Add `io.String.Input("text_generator", optional=True, raw_link=True, lazy=True, tooltip="Optional Generate Text (TextGenerateV2) or LLM node for Studio Story writing. Video rendering never evaluates it. Note: MiniMax H3's CLIP is truncated at layer 50; wire a generative CLIP such as Qwen3-VL or Gemma into Generate Text.")` to `H3C_Timeline.define_schema()` and ensure `check_lazy_status()` omits `text_generator`.
- Implement `story_backend.py`:
  - ComfyUI path: clone upstream ancestry via `story_inputs._needed`, inject `system_prompt` (if present on target class schema or `TextGenerateV2`/`TextGenerate`) else prepend to `prompt` (fallback `text`/`user_prompt`), wire `images` via `H3C_StillImageSource` for `TextGenerateV2`/`TextGenerate`, auto-raise `max_length` from `512` to `min_max_length` when requested, bump `seed` by `seed_offset`, attach `PreviewAny`, run via `story_inputs.resolve(..., front=True)`.
  - HTTP path: loop stripping refused options when `llm.ChatError` has `refuses_format`, `refuses_thinking`, `refuses_stream`, or `refuses_pictures`; use `story_vram` turn-taking ONLY when `story_vram.on_this_pc(base_url)` is True.
- Register `GET/POST /h3c/story/settings` in `routes.py`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest discover -s tests/python -t . -p test_story_backend.py -v`
Expected: PASS (0 failures)

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/story_backend.py h3_continuity/timeline_node.py h3_continuity/routes.py tests/python/test_story_backend.py
git commit -m "feat(phase-a): add unified dual AI backend with lazy ComfyUI text_generator"
```

---

### Task 3 (HS3): Living Per-Clip Beats, Non-Destructive Ripple & Simplified AI Story Writer

**Files:**
- Create: `h3_continuity/story_writer.py`, `web/h3c_story_client.mjs`
- Modify: `h3_continuity/timeline.py:44-117, 182-320`, `web/h3c_timeline_model.mjs`, `h3_continuity/timeline_prepare.py:29`, `h3_continuity/story_job.py`, `h3_continuity/routes.py`, `h3_continuity/h3_prompt_validate.py`, `h3_continuity/h3_prompt_schema.py`
- Delete: `h3_continuity/story_stages.py`, `h3_continuity/story_audio.py`, `h3_continuity/story_guide.py`, `h3_continuity/story_edits.py`, `h3_continuity/story_fast.py`, `h3_continuity/story_bible_write.py`, `h3_continuity/story_prompts.py`, `h3_continuity/story_instructions.py`, `h3_continuity/story_context.py`, `h3_continuity/story_vision.py`, `h3_continuity/story_idea_refs.py`, `web/h3c_story_panel.mjs`, `web/h3c_story_model.mjs`, `web/h3c_story_inputs.mjs`
- Test: `tests/python/test_story_writer.py`, `tests/js/story_client.test.mjs`

**Interfaces:**
- Consumes: `story_backend.generate_text`, `story_lengths.fit`, `story_lengths.planned_timeline`, `story_templates.load_prompt_block`, `timeline.parse`, `timeline.previous_index`, `timeline.following_index`, `timeline.box_slots`.
- Produces (`timeline` JSON schema extensions in `timeline.py` & `h3c_timeline_model.mjs`):
  - Top-level `story`: `{title: str, premise: str, rules: str, template: str, idea_images: list[dict], continuity_notes: str}`
  - Per-box fields: `beat: str`, `ending_summary: str`, `story_outdated: bool`, `prompt_origin: "ai" | "manual"`
- Produces (`h3_continuity.story_writer`):
  - `mark_downstream_outdated(timeline_dict: dict, changed_box_id: str) -> list[str]` (flags continuing clips until next `new_scene`, returning flagged box IDs)
  - `async outline(timeline_dict, *, total_seconds=0, context_frames=39, backend_ctx) -> dict` (populates/creates beats on the exact same model; passes `min_max_length=2048` to `generate_text`)
  - `async expand_clip(timeline_dict, box_id, *, backend_ctx, force=False) -> dict` (reads live preceding track boxes' `beat`/`prompt`/`ending_summary` + Cast + optional rendered last-frame; flat 4–5 field JSON `{prompt, ending_summary, cast, place, sound_note}` + lenient extraction + 1 retry + plain-prose fallback; strips unknown `@slots` and trims over-limit refs with notes instead of raising)
  - `async ripple_downstream(timeline_dict, from_box_id, *, rendered_ids=(), include_protected=False, backend_ctx) -> dict` (rewrites eligible downstream `story_outdated` clips without cascade-blocking on a single failure; skips `prompt_origin=="manual"` and `box_id in rendered_ids` unless `include_protected=True`)
- Produces (HTTP routes in `routes.py`, consumed by Phase B and MCP):
  - `POST /h3c/story/outline` -> `{ok, job}`
  - `POST /h3c/story/expand` -> `{ok, job}` (`{project_id, timeline, box_id, force?, workflow?}`)
  - `POST /h3c/story/ripple` -> `{ok, job}` (`{project_id, timeline, from_box_id, include_protected?, workflow?}`)
  - `GET /h3c/story/job?id=...`, `POST /h3c/story/cancel`, `GET /h3c/story/templates`
- Produces (`web/h3c_story_client.mjs`): `outline`, `expandClip`, `rippleDownstream`, `pollJob(id, onProgress)`, `cancel`, `getTemplates()`, `loadSettings`, `saveSettings`.

- [ ] **Step 1: Write failing tests for living beats, prose fallback, non-cascade, and ripple protection**

In `tests/python/test_story_writer.py`:
```python
def test_writer_falls_back_on_provider_refusal_and_prose_retry():
    # Mock generate_text returning malformed non-JSON twice ("Wide shot of Elena on the porch, warm lamp light.");
    # assert expand_clip retries exactly once (seed_offset=1) and accepts the clean prose as prompt without raising.
def test_writer_strips_unknown_mentions_and_caps_ref_slots_without_failing():
    # Mock reply mentioning @image99 and 11 image slots; assert clip succeeds, @image99 stripped with warning note, slots <= 9.
def test_ripple_protects_manual_and_rendered_clips():
    # 4 continuing clips: edit clip 1 beat -> mark_downstream_outdated flags clips 2, 3, 4.
    # Clip 2 has prompt_origin="manual", clip 3 is in rendered_ids, clip 4 is AI unrendered.
    # ripple_downstream(include_protected=False) rewrites ONLY clip 4, leaves clips 2 & 3 untouched with clear skipped list.
def test_single_box_failure_never_cascade_blocks_following_clips():
    # Mock clip 2 raising RuntimeError, clip 3 succeeding; assert ripple returns clip 3 written + clip 2 note (no cascade block).
def test_outline_populates_same_beat_model_and_survives_box_reorder():
    # Run outline on empty timeline -> creates snapped boxes with beats; reorder/insert a manual box -> expand_clip still works using live preceding boxes (zero plan invalidation).
```

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m unittest discover -s tests/python -t . -p test_story_writer.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'h3_continuity.story_writer'`)

- [ ] **Step 3: Implement `timeline.py` / `h3c_timeline_model.mjs` beat fields, `story_writer.py`, slim `story_job.py`, and delete obsolete Story modules**

- Add `story` + per-box `beat`, `ending_summary`, `story_outdated`, `prompt_origin` to `timeline.py` and `web/h3c_timeline_model.mjs`.
- Move `GUIDE`, `H3_WRITING_GUIDANCE`, and `TRANSITION_GUIDANCE` out of `story_prompts.py` into `h3_continuity/timeline_prepare.py` (or a tiny shared prompt-guidance constant block imported by `timeline_prepare.py:29`) BEFORE deleting `story_prompts.py`.
- Implement `story_writer.py` with compact Ref2VA `subject_definitions:` / `[Shot N]` injection only when `@image` Cast bindings or multi-shot apply (never rejecting plain prose).
- Strip ONLY retired dead legacy functions (`validate_analysis`, `validate_prompt`, `_settle`, `_settle_analysis`, `analysis_schema`, `prompt_schema`) from `h3_prompt_validate.py` / `h3_prompt_schema.py` — **keep `h3_prompt_validate.py` and ALL live symbols imported by `h3_continuity/prompt_fields.py:7` and `h3_continuity/h3_prompt_compile.py:5`** (`lint_screen_fx`, `lint_continuation_pair`, field/format helpers, etc.). Delete the 11 retired Python + 3 retired JS Story modules.
- Implement `web/h3c_story_client.mjs` (`outline`, `expandClip`, `rippleDownstream`, `pollJob(id, onProgress)`, `cancel`, `getTemplates()`, `loadSettings`, `saveSettings`) + `tests/js/story_client.test.mjs`, and run `node tools/module_versions.mjs --write`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest discover -s tests/python -t . -p test_story_writer.py -v && node --test tests/js/story_client.test.mjs`
Expected: PASS (0 failures)

- [ ] **Step 5: Commit**

```bash
git add -A h3_continuity web tests/python/test_story_writer.py tests/js/story_client.test.mjs
git commit -m "feat(phase-a): rewrite Story writer with living beats, lenient fallback and ripple"
```

---

### Task 4 (HS4): Cast as Pure Entity Registry

**Files:**
- Modify: `h3_continuity/story_bible.py`, `h3_continuity/cast_memory.py:93-134`, `h3_continuity/stills.py:194`, `h3_continuity/reference_assets.py:520-526`, `h3_continuity/routes.py:290-294`, `web/h3c_cast.mjs`
- Test: `tests/python/test_cast_assignment.py`

**Interfaces:**
- Consumes: `timeline.parse`, `reference_assets`, `cast_memory.windows`.
- Produces (`h3_continuity.story_bible` & `POST /h3c/timeline/bible`):
  - Actions retained: `status` (entities, `in_force` looks, pins, voice clips — no `sources`/`differs`), `apply` (updates `bible` entities/looks/pins/style/voice_clip cleanly WITHOUT recompiling `box.source` or mutating hand-edited prompts), `assign` (adds one entity to a clip's `schedule` and inserts its `@imageN` / `<Subject N>` line on explicit click).
  - Actions removed: `build`, `link`, `recompile`, `box.source` validation/refit/merge, `differs`/`reworded` prose patching.

- [ ] **Step 1: Write failing tests verifying pure Entity Registry behavior**

In `tests/python/test_cast_assignment.py`:
```python
def test_cast_apply_never_overwrites_manual_clip_prompt():
    # Edit an entity description in bible via story_bible.apply(); assert existing box.prompt is byte-for-byte unchanged and no box.source is required or mutated.
def test_cast_memory_works_without_box_source():
    # Timeline with bible entities, pins, looks, box.schedule, and NO box.source -> cast_memory.windows() returns expected pin and _near_end windows.
def test_removed_bible_compiler_actions_rejected():
    # story_bible.handle({"action": "recompile", ...}) and "build"/"link" return ok=False with clear message.
```

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m unittest discover -s tests/python -t . -p test_cast_assignment.py -v`
Expected: FAIL (existing `apply` still mutates compiled prompts / `recompile` still accepted)

- [ ] **Step 3: Strip `box.source` compilation from `story_bible.py`, `cast_memory.py`, `stills.py`, `reference_assets.py`, and `web/h3c_cast.mjs`**

- Remove `build`, `link`, `recompile`, `source` validation/refit/merge, and `differs`/`reworded` from `story_bible.py`.
- Remove `_shot_middle` `box.source` lookup from `cast_memory.py` (use pins or `_near_end` directly) and remove `story_bible_write.compiled` calls from `stills.py:194`.
- Update `web/h3c_cast.mjs` to remove `Build bible`, `Recompile from source`, and `differs` warnings while keeping entity CRUD, `@image` assignment, reference-sheet prep (`ReferencePreparationPanel`), voice clips, frame pins, and per-clip looks; run `node tools/module_versions.mjs --write`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest discover -s tests/python -t . -p test_cast_assignment.py -v`
Expected: PASS (0 failures)

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/story_bible.py h3_continuity/cast_memory.py h3_continuity/stills.py h3_continuity/reference_assets.py web/h3c_cast.mjs tests/python/test_cast_assignment.py
git commit -m "refactor(phase-a): simplify Cast/Bible into pure Entity Registry"
```

---

### Task 5 (HS5): Thin `H3C_Story` Compatibility Shim & Ported Coupled AI Helpers

**Files:**
- Modify: `h3_continuity/story_node.py`, `web/h3c_story.js`, `h3_continuity/story_templates.py`, `h3_continuity/still_prompt_preparation.py`, `h3_continuity/image_descriptions.py`, `h3_continuity/story_check.py`, `web/h3c_timeline.js`, `web/h3c_studio.mjs`
- Delete (after `web/h3c_timeline.js` & `web/h3c_studio.mjs` drop all legacy imports): `web/h3c_saved_state.mjs`, `web/h3c_story_library.mjs`, `web/h3c_story_groups.mjs`, `web/h3c_story_archive.mjs`, `web/h3c_generation_archive.mjs`, `web/h3c_generations.mjs`
- Test: `tests/python/test_story_helpers_ported.py`

**Interfaces:**
- Consumes: `story_backend.generate_text`, `project_store` (image description cache at `user/__system/h3c_projects/_image_descriptions.json`), `story_bible.entities`.
- Produces:
  - `H3C_Story` (`story_node.py`): deprecated pass-through node preserving saved-workflow socket compatibility; `extract_legacy_story(workflow, timeline_id) -> dict` migrates `idea`, `guide`, `idea_images`, `descriptions` (`@audioN`/`@videoN`/`@video_audioN`), `base_url`, `model`, `template`, and `state.outline` into Studio once.
  - `story_templates.load_prompt_block(template_id: str) -> str` (single prompt block without bible/non-bible branching).
  - `still_prompt_preparation.convert(job, backend_ctx)` — uses `story_backend.generate_text` directly on live `box.prompt`/`beat`/Cast (no `H3C_Story` or `box.source`).
  - `image_descriptions.handle(body)` — uses `story_backend.generate_text` (supports multimodal `TextGenerateV2` or HTTP vision) and caches in `h3c_projects/_image_descriptions.json`.
  - `story_check.run(jobs, job)` — uses `story_backend.generate_text` with lenient JSON parsing (no `H3C_Story` dependency; writes `checks.json`).

- [ ] **Step 1: Write failing tests for legacy shim + all 3 ported AI helpers**

In `tests/python/test_story_helpers_ported.py`:
```python
def test_legacy_h3c_story_shim_extracts_inputs_and_descriptions():
    # Legacy workflow containing H3C_Story with idea, guide, idea_images, descriptions.audio1, state.outline -> extract_legacy_story populates story + reference_descriptions.
def test_still_prompt_preparation_works_via_generate_text_without_story_node_or_box_source():
    # Timeline with plain box.prompt + Cast entities, NO H3C_Story node, mocked story_backend.generate_text -> produces valid still prompts.
def test_image_descriptions_uses_dual_backend_and_h3c_projects_cache():
    # Mock story_backend.generate_text (simulating TextGenerateV2); assert description is cached in h3c_projects/_image_descriptions.json and returned on cache hit.
def test_story_check_uses_dual_backend_and_lenient_json():
    # Mock story_backend.generate_text returning fenced JSON with extra keys -> writes valid checks.json without H3C_Story node.
```

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m unittest discover -s tests/python -t . -p test_story_helpers_ported.py -v`
Expected: FAIL (helpers still import `story_context` / `saved_state` / require `H3C_Story`)

- [ ] **Step 3: Implement shim, simplify `story_templates.py`, port the 3 AI helpers, and wire Studio/Timeline Phase A bridge**

- Slim `story_node.py` + `web/h3c_story.js` to a deprecated banner ("Story now lives in Studio; settings migrated automatically") and one-way import helper.
- Simplify `story_templates.py` (`load_prompt_block`).
- Port `still_prompt_preparation.py`, `image_descriptions.py`, and `story_check.py` onto `story_backend.generate_text` and `project_store` cache.
- Wire `h3c_project_store.mjs` and `h3c_story_client.mjs` into `web/h3c_timeline.js` and `web/h3c_studio.mjs` (interim Phase A wiring so the app works end-to-end before Phase B replaces the Studio UI), remove all legacy imports (`h3c_saved_state.mjs`, `h3c_story_library.mjs`, `h3c_story_groups.mjs`, `h3c_story_archive.mjs`, `h3c_generation_archive.mjs`, `h3c_generations.mjs`) from `web/h3c_timeline.js` and `web/h3c_studio.mjs`, delete those 6 retired JS modules, and run `node tools/module_versions.mjs --write`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest discover -s tests/python -t . -p test_story_helpers_ported.py -v`
Expected: PASS (0 failures)

- [ ] **Step 5: Commit**

```bash
git add -A h3_continuity/story_node.py h3_continuity/story_templates.py h3_continuity/still_prompt_preparation.py h3_continuity/image_descriptions.py h3_continuity/story_check.py web tests/python/test_story_helpers_ported.py
git commit -m "feat(phase-a): shim H3C_Story, port AI helpers, and retire legacy JS storage"
```

---

### Task 6 (HS6): Clean `agent_api`, `mcp_adapter`, Retired Python Storage Removal & Full Phase A Verification

**Files:**
- Modify: `h3_continuity/agent_api/projects.py`, `h3_continuity/routes.py`, `mcp_adapter/src/h3c_mcp/tools.py`, `mcp_adapter/src/h3c_mcp/jobs.py`, `mcp_adapter/src/h3c_mcp/receipts.py`, `docs/MCP.md`
- Delete (now that final callers `image_descriptions.py`, `agent_api/projects.py`, and `routes.py` are migrated): `h3_continuity/saved_state.py`, `h3_continuity/story_library.py`, `h3_continuity/story_checkpoints.py`, `h3_continuity/story_names.py`, `h3_continuity/generations.py`
- Update tests: `tests/test_agent_projects.py`, `tests/test_agent_story_receipts.py`, `mcp_adapter/tests/test_domain_tools.py`, `mcp_adapter/tests/test_story_jobs.py`, `mcp_adapter/tests/test_native_jobs.py`, `mcp_adapter/tests/test_documentation.py`, `mcp_adapter/tests/support.py`
- Delete/retire obsolete legacy tests (Plan A Task 6 ownership):
  - Core deleted-subsystem tests: `tests/test_story_checkpoints.py`, `tests/test_story_names.py`, `tests/python/test_generations.py`, `tests/js/saved_state.test.mjs`, `tests/js/story_groups.test.mjs`, `tests/js/story_library_groups.test.mjs`, `tests/js/generations.test.mjs`
  - Extra legacy tests importing deleted modules: `tests/python/test_ph3_story_instructions.py` (delete — superseded by `test_story_writer.py`), `tests/js/durable_stories.test.mjs` (delete — superseded by `project_store.test.mjs`), `tests/js/saved_story_recovery.test.mjs` (delete — superseded by `project_store.test.mjs`), `tests/js/story_any_workflow.test.mjs` (delete — superseded by `test_story_helpers_ported.py` shim test + `story_client.test.mjs`), `tests/web/saved_state_idle.test.mjs` (delete — superseded by `project_store.test.mjs`), `tests/browser/new_generation.py` (delete — retired `generations.py` / `web/h3c_generations.mjs`)
  - **Deferred to Plan B Task 4 (`MU4`):** `tests/browser/read_only_timeline.py` and `tests/browser/studio_workspace_capture.py` stay intact here and are migrated to the `Magnetic Cut` DOM in Plan B Task 4.

**Interfaces:**
- Consumes: `project_store` (`load_current`, `save_current`, `list_projects`, `save_workflow_snapshot`, `save_checkpoint`, `restore_checkpoint`, `duplicate_project`, `export_json`, `import_json`), `/h3c/story/{outline,expand,ripple,check,settings,templates,job,cancel}`, `/h3c/projects/*`.
- Produces (clean MCP contracts — no legacy shims):
  - `Target` (native): `{kind: "native", project_id, timeline_node}` (`story_node` removed).
  - `h3_story`: actions `outline`, `expand`, `ripple`, `check`, `still_prompts`, `templates`, `settings`, `bible` (`status`/`apply`/`assign` only).
  - `h3_library`: actions `list`, `load`, `delete`, `checkpoint`, `restore`, `duplicate`, `export_json`, `import_json` (all `generation_*` actions removed).

- [ ] **Step 1: Update `test_agent_projects.py`, `test_agent_story_receipts.py`, and `mcp_adapter/tests/` to assert the new clean contracts**

- Update `support.py` fixture routes to `/h3c/projects/*` and `/h3c/story/{outline,expand,ripple,settings}`.
- Update tests to expect `story_node` absent from `Target`, `outline`/`expand`/`ripple` on `h3_story`, and lightweight `export_json`/`import_json` (no `generation_*`) on `h3_library`.

- [ ] **Step 2: Run agent & MCP tests to verify failures against old adapter code**

Run: `python -m unittest discover -s tests -t . -p 'test_agent_*.py' -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`
Expected: FAIL (old `story_library`/`saved_state` imports and legacy MCP actions)

- [ ] **Step 3: Refactor `h3_continuity/agent_api/projects.py`, `routes.py`, `mcp_adapter/src/h3c_mcp/*`, and `docs/MCP.md`, and remove retired Python storage modules & obsolete tests**

- Rewire `agent_api/projects.py` to read/write `project_store` (`current.json` + `workflow_snapshot.json`), dropping all `story_library`/`saved_state` imports.
- Remove retired `/h3c/state`, `/h3c/stories/*`, `/h3c/generations/*` routes from `h3_continuity/routes.py` and delete `h3_continuity/saved_state.py`, `h3_continuity/story_library.py`, `h3_continuity/story_checkpoints.py`, `h3_continuity/story_names.py`, `h3_continuity/generations.py`.
- Update `mcp_adapter/src/h3c_mcp/{tools.py, jobs.py, receipts.py}` and `docs/MCP.md` to match the new `Target`, `h3_story`, and `h3_library` actions cleanly.
- Remove all 13 obsolete deleted-subsystem test files owned by Plan A Task 6 above (leaving `tests/browser/read_only_timeline.py` and `tests/browser/studio_workspace_capture.py` intact for Plan B Task 4) and run `node tools/module_versions.mjs --write`.

- [ ] **Step 4: Run complete verification gate (JS + Python + MCP + strict docs + diff check)**

Run:
```bash
node tests/run.mjs
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v
uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/phase-a-docs
git diff --check
```
Expected: All JS, Python, and MCP suites PASS with 0 failures; `mkdocs build --strict` exits 0; `git diff --check` exits 0.

- [ ] **Step 5: Commit**

```bash
git add -A h3_continuity mcp_adapter docs/MCP.md tests
git commit -m "feat(phase-a): migrate agent_api and mcp_adapter and remove retired storage"
```
