# Prompt Field AI Assist Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a per-field AI Generate/Enhance inline assist bar to every eligible text field in the Clip Prompt Form (Sections tab), backed by `POST /h3c/prompt/field-assist` and both RC text AI backends (ComfyUI wired `Generate Text` node and Studio OpenAI-compatible HTTP API).

**Architecture:** A focused backend module (`h3_continuity/field_assist.py`) holds the 44-field H3 instruction catalog, clip/shot context builder, deterministic output sanitizer, and `FIELD_ASSIST_LOCK`-guarded `story_backend.generate_text` call exposed via `POST /h3c/prompt/field-assist` in `h3_continuity/routes.py`. On the frontend, `web/h3c_icons.mjs`, `web/h3c_story_client.mjs`, `web/h3c_timeline.js`, and `web/h3c_studio.mjs` expose the `wand` icon, `/h3c/prompt/field-assist` client with `AbortSignal`, and live text-AI readiness (`hasTextAi()`), while `web/h3c_field_assist.mjs` drives the single-active inline direction/preview bar integrated into `PromptFormPanel` (`web/h3c_prompt_form.mjs`) and `TimelineEditor.destroy()` (`web/h3c_timeline_editor.mjs`).

**Tech Stack:** Python 3 (`aiohttp`, `asyncio`, `unittest`), Vanilla ES Modules (`node --test`, `tests/web/fake_dom.mjs`, zero third-party browser dependencies), ComfyUI `H3C_Timeline` + `story_backend.py`.

**Spec:** `docs/superpowers/specs/2026-12-03-prompt-field-ai-assist-design.md`

## Global Constraints

- Work strictly inside branch `feat/prompt-field-assist` (branched off `feat/h3-story-rewrite-magnetic-cut`); zero edits to `main` or unrelated panels outside `PromptFormPanel` (Sections tab).
- Zero new Python or JS runtime dependencies; browser modules remain vanilla ES modules with `?v=` cache-busting tags on every local `./h3c_*.mjs` import (kept current via `node tools/module_versions.mjs --write`).
- All 44 canonical `field_key` values from Spec Section 5.1 are eligible; structural selectors, numeric timestamps, checkboxes, speaker/language/role tokens, and `Existing text` / `Frame alignment` fallbacks are strictly excluded.
- AI trigger buttons are hidden whenever `!editor.host?.hasTextAi?.()`, `editor.readOnly?.length > 0`, or (for dialogue fields) `editor.video().dialogue !== 'manual'`.
- Never auto-overwrite a live field on icon click or arrival of an AI reply: users explicitly trigger Generate/Enhance and explicitly Accept or Discard, with atomic `Ctrl+Z` undo (`{structural: true}`) and stale-edit protection.
- Always scrub API keys from error messages via `llm.scrub(...)` and release `FIELD_ASSIST_LOCK` cleanly on completion, error, or `asyncio.CancelledError`.

## Review Focus

1. **`llm.ChatError` subclasses `ValueError` (`h3_continuity/llm.py:26`):** Catching `ValueError` before `llm.ChatError` would misclassify upstream model failures as HTTP `400` and skip key scrubbing. Pinned in Task 1 (`test_route_chat_error_returns_500_scrubbed` vs `test_route_unconfigured_backend_returns_400`).
2. **`StoryClient` default `baseUrl` is `/h3c/story` (`web/h3c_story_client.mjs:5`):** Spreading `this._opts` into `assistPromptField` would POST to `/h3c/story/field-assist` (404) unless the prompt base path (`/h3c/prompt`) is resolved explicitly. Pinned in Task 2 (`story client assistPromptField hits /h3c/prompt/field-assist and forwards AbortSignal`).
3. **Duplicate field labels across multiple `retention_analysis` rows (`web/h3c_prompt_form.mjs:308`):** Every retention row uses label `'Retention details'`; keying active assist sessions only by `${video.id}:${section}:${label}` would collide on re-render and mount the bar under both rows. Pinned in Task 3 (`multiple retention rows keep distinct assist sessions across re-render`).
4. **Abort during `captureSnapshotForStory()` and stale prompt edits during `running`:** Aborting while snapshot capture awaits must stop before `fetch`, and editing `video.prompt` while a request is in flight must disable **Accept** with the stale warning while keeping the proposal `<textarea>` copyable without clobbering edits. Pinned in Task 2 (`timeline host assistPromptField aborts before fetch if signal already aborted`) and Task 3 (`stale prompt edit during running disables Accept and preserves copyable proposal`).
5. **Outer-quote stripping on prose with internal quotes, and validation fallback on incomplete new rows:** `clean_field_output` must preserve `"a" said "b"` while unwrapping `"Warm light"`, and accepting a `dialogue_words` proposal on a new row missing speaker IDs/language must close the bar cleanly while keeping the accepted text in the input and `panel.drafts`. Pinned in Task 1 (`test_clean_field_output_edge_cases`) and Task 3 (`accepting proposal on incomplete dialogue row keeps accepted text in draft fallback`).

---

## File Structure

| Path | Action | Responsibility |
|---|---|---|
| `h3_continuity/field_assist.py` | Create | 44-key `FIELD_INSTRUCTIONS` catalog, context/prompt builders, `clean_field_output`, `FIELD_ASSIST_LOCK`, `FieldAssistBusyError`, `FieldAssistError`, `assist_field(...)`. |
| `h3_continuity/routes.py` | Modify (`:9-50`, `:395-400`, `:745-758`) | Register `FIELD_ASSIST_ROUTE = "/h3c/prompt/field-assist"` (`POST`) and `prompt_field_assist(request)` mapping `200`/`400`/`409`/`500`. |
| `web/h3c_icons.mjs` | Modify (`:30-34`) | Add `wand` 24×24 stroke SVG icon alongside existing `sparkles`. |
| `web/h3c_story_client.mjs` | Modify (`:5-6`, `:82-86`, `:150-156`) | Export `assistPromptField(payload, opts)` and `StoryClient.assistPromptField(payload, opts)` targeting `POST /h3c/prompt/field-assist` with `AbortSignal`. |
| `web/h3c_timeline.js` | Modify (`:255-260`, `:330-345`, `:1320-1325`, `:1534-1542`) | Add `aiHttpReady`, `hasTextAi()`, `setAiHttpReady()`, `refreshTextAiStatus()`, `assistPromptField()` on `TimelineHost` and expose them on the `TimelineEditor` host bridge. |
| `web/h3c_studio.mjs` | Modify (`:2016-2041`, `:2069-2078`) | Sync `host.setAiHttpReady(...)` inside `applyAiResponse` and the `saveAiBtn` fallback branch. |
| `web/h3c_field_assist.mjs` | Create | `FieldAssistController`: inline bar DOM & state machine (`idle`/`compose`/`running`/`preview`/`error`), trigger icon creation + live `wand`/`sparkles` toggling, clip/cast/shot context builder, `AbortController`, stale checks, `blocksLeave()`, `reset()`, `dispose()`. |
| `web/h3c_prompt_form.mjs` | Modify (`:1-140`, `:177-399`) | Wire `FieldAssistController` into `PromptFormPanel`, add `assist` metadata to all 44 eligible fields, support `{structural: true}` in `edit(...)`, integrate `hasDrafts()`/`canLeave()`/`discardDrafts()`/`dispose()`, trigger lazy `refreshTextAiStatus()`. |
| `web/h3c_timeline_editor.mjs` | Modify (`:1199-1207`) | Call `this.promptForm?.dispose?.()` inside `TimelineEditor.destroy()`. |
| `tests/python/test_field_assist.py` | Create | Python unit tests for `field_assist.py` and `POST /h3c/prompt/field-assist`. |
| `tests/js/story_client.test.mjs` | Modify | Unit tests for `assistPromptField` and `StoryClient.assistPromptField`. |
| `tests/js/timeline_story_bridge.test.mjs` | Modify | Unit/source contract tests for `TimelineHost` readiness/assist bridge and `h3c_studio.mjs` sync. |
| `tests/js/field_assist.test.mjs` | Create | JS unit tests for `FieldAssistController`, `PromptFormPanel` integration, undo, stale guards, and leave-guard. |
| `tests/js/module_versions.test.mjs` | Modify (`:16-29`) | Add `'h3c_field_assist.mjs'` to the checked `?v=` import list. |

---

### Task 1 (`FA1`): Backend Field Assist Engine & Route (`field_assist.py` + `routes.py`)

**Files:**
- Create: `h3_continuity/field_assist.py`
- Modify: `h3_continuity/routes.py:9-50`, `h3_continuity/routes.py:395-400`, `h3_continuity/routes.py:745-758`
- Test: `tests/python/test_field_assist.py`

**Interfaces:**
- Consumes:
  - `h3_continuity.prompt_fields.SHOT_FIELDS` (`list[dict]`, 37 keys)
  - `h3_continuity.prompt_guidance.H3_WRITING_RULES` (`str`)
  - `h3_continuity.story_backend`: `load_ai_settings() -> dict`, `resolve_backend(snapshot, timeline_id, settings) -> Literal["comfy_node", "http"]`, `generate_text(system, user, images=(), *, snapshot=None, timeline_id=None, settings=None, comfy=None, job=None, response_format=None, min_max_length=None, seed_offset=0, require_vision=False, chunk_media=None) -> str`
  - `h3_continuity.story_writer`: `WRITER_JOBS.busy() -> dict | None`, `WRITER_JOBS.comfy`, `_resolve_snapshot_from_body(body: dict) -> dict | None`
  - `h3_continuity.story_keys.key_for(base_url: str) -> str`
  - `h3_continuity.llm`: `ChatError`, `scrub(text: str, key: str) -> str`
- Produces:
  - `h3_continuity.field_assist`:
    - `FIELD_INSTRUCTIONS: dict[str, dict]` (exact 44 canonical keys; each entry has `label: str`, `prefix: str | None`, `guidance: str`, optional `suggestions: tuple[str, ...]`)
    - `FIELD_ASSIST_LOCK: asyncio.Lock`
    - `class FieldAssistBusyError(RuntimeError)`
    - `class FieldAssistError(RuntimeError)`
    - `build_prompts(field_key: str, mode: str, *, current_value: str = "", feedback: str = "", shot_number: int | None = None, item_index: int | None = None, item_label: str = "", context: dict | None = None) -> tuple[str, str]`
    - `clean_field_output(raw: str, field_key: str, *, item_index: int | None = None, item_label: str = "") -> str`
    - `async def assist_field(body: dict, *, comfy=None) -> dict` returning `{"ok": True, "text": str, "backend": "comfy_node" | "http"}`
  - `h3_continuity.routes`:
    - `FIELD_ASSIST_ROUTE = "/h3c/prompt/field-assist"`
    - `async def prompt_field_assist(request) -> web.Response` registered via `routes.post(FIELD_ASSIST_ROUTE)(prompt_field_assist)`

- [ ] **Step 1: Write failing tests in `tests/python/test_field_assist.py`**

Create `tests/python/test_field_assist.py` following `tests/python/test_chunk_ai_routes.py` (`unittest.TestCase` + `asyncio.run(...)` + `_FakeRequest` + `unittest.mock.patch`, `enable_comfy_cpu()`). Include these test methods and exact assertions:
- `test_catalog_covers_all_44_canonical_fields`:
  - Assert `len(field_assist.FIELD_INSTRUCTIONS) == 44`.
  - Assert `{f["key"] for f in prompt_fields.SHOT_FIELDS if f["key"] != "dialogue"} | {"dialogue_words", "dialogue_delivery", "shot_description", "subject_description", "summary", "retention_details", "overall_soundscape", "non_diegetic_music"} == set(field_assist.FIELD_INSTRUCTIONS)`.
  - Assert every entry has non-empty `label` and `guidance`, and exactly the 9 suggestion-backed keys (`style`, `composition`, `shot_size`, `camera_movement`, `camera_speed`, `camera_amplitude`, `effect`, `lighting`, `dialogue_delivery`) define non-empty `suggestions` tuples matching `web/h3c_prompt_fields.mjs` + `PromptFormPanel.dialogueRow`.
- `test_build_prompts_generate_enhance_and_context`:
  - Assert `mode="generate"` with `field_key="lighting"`, `shot_number=2`, `feedback="sunset rim"`, `context={"prompt": "[Shot 1] ...\n[Shot 2] ...", "shared_prompt": "35mm drama", "clip_duration": 5.0, "carry_frames": 24, "shot_timing": {"number": 2, "seconds": 2.25, "duration": 2.75, "cut": True}, "cast": [{"label": "<Subject 1>", "name": "Elena", "kind": "character", "description": "Olive jacket", "look": "Rain-soaked"}]}` includes `<<< TARGET: Shot 2 — Lighting >>>`, shared prompt, cast look, timing, suggestions (`Natural daylight`, `Warm tungsten`, ...), feedback, and no `Current Field Value` block.
  - Assert `mode="enhance"` includes `Current Field Value` and enhance task line; `field_key="effect_motion"` with `item_index=2` targets `Effect 2 motion`; `field_key="action"` with `item_index=2` targets `Action 2`; `field_key="dialogue_words"` includes `dialogue_meta` speaker/language context.
- `test_clean_field_output_edge_cases`:
  - Strips `<think>reasoning</think>Warm rim light` -> `"Warm rim light"`, and orphan `reasoning</think>Warm rim light` -> `"Warm rim light"`.
  - Unwraps fenced ```` ```text\nSlow push in\n``` ```` -> `"Slow push in"`.
  - Unwraps matching outer quotes `"Warm rim light"` / `“Warm rim light”` -> `"Warm rim light"`, while preserving internal quotes `'She says "stay here" and turns'` -> `'She says "stay here" and turns'` and `'"Wait," he whispers, "not yet."'` -> `'"Wait," he whispers, "not yet."'`.
  - Strips echoed prefixes case-insensitively: `"Lighting: Warm sun"` -> `"Warm sun"`, `"Effect 2 motion: Drifts upward"` -> `"Drifts upward"`, `"Action 1: Steps back"` -> `"Steps back"`, `"Shot 2 description: She turns"` -> `"She turns"`, `"<Subject 1> is Woman in olive coat"` -> `"Woman in olive coat"`, `"Summary: A quiet pause."` -> `"A quiet pause."`.
  - For `dialogue_words`: strips outer `<d>[English] Hold still.</d>` -> `"Hold still."`, and raises `FieldAssistError` if literal `</d>` remains inside (`"Hold </d> still"`).
  - For suggestion-backed fields (`lighting`, `camera_movement`): collapses internal newlines to a single space.
  - Raises `FieldAssistError("The AI returned an empty suggestion. Try again.")` when cleaned text is empty (e.g., `"<think>only thought</think>"`).
- `test_route_success_comfy_node_and_http`:
  - Mock `story_backend.generate_text` (returning `"<think>x</think>Lighting: Warm golden rim light"`), `story_backend.resolve_backend` (`"comfy_node"` then `"http"`), and `story_backend.load_ai_settings`.
  - POST to `routes.prompt_field_assist(_FakeRequest(payload))` returns status `200`, JSON `{"ok": True, "text": "Warm golden rim light", "backend": "comfy_node"}` (and `"http"`), and asserts `generate_text` kwargs: `images=()`, `response_format=None`, `min_max_length=1024`, `seed_offset=payload["attempt"]`, `require_vision=False`, `chunk_media=None`, `job=None`.
- `test_route_validation_400_and_unconfigured_backend`:
  - Non-JSON body -> `400`; unknown `field_key="foo"` -> `400` (`"Unknown prompt field 'foo'."`); invalid `mode="rewrite"` -> `400`; `mode="enhance"` with `current_value="   "` -> `400`; boolean `attempt=True` or negative `attempt=-1` -> `400`; `context` missing/non-dict -> `400`.
  - `test_route_unconfigured_backend_returns_400`: empty `base_url`/`model` and no `snapshot` -> `400` with `ok: False`.
- `test_route_busy_returns_409`:
  - When `story_writer.WRITER_JOBS.busy()` returns truthy dict -> `409` with `"Another AI prompt request is already running. Wait or cancel it first."`.
  - When `field_assist.FIELD_ASSIST_LOCK` is acquired -> `409` with the same message without queuing.
- `test_route_chat_error_returns_500_scrubbed`:
  - Mock `story_keys.key_for` returning `"sk-secret-123"` and `generate_text` raising `llm.ChatError("Auth failed for sk-secret-123")` -> status `500`, `ok: False`, `"sk-secret-123" not in body["error"]`, `"[key]" in body["error"]`.
  - Empty reply from `generate_text` -> status `500`, `ok: False`.
- `test_cancellation_releases_lock`:
  - Mock `generate_text` raising `asyncio.CancelledError` -> propagates `CancelledError` and `assert not field_assist.FIELD_ASSIST_LOCK.locked()`.

- [ ] **Step 2: Run Python test to verify it fails**

Run: `python -m unittest tests.python.test_field_assist -v` (or `$env:H3_PYTHON` / ComfyUI portable python as in `tests/run.mjs`)
Expected: FAIL with `ImportError: cannot import name 'field_assist' from 'h3_continuity'`

- [ ] **Step 3: Implement `h3_continuity/field_assist.py`**

Implement `h3_continuity/field_assist.py` with:
- `FIELD_ASSIST_LOCK = asyncio.Lock()`, `MAX_FEEDBACK_CHARS = 2000`, `BUSY_MESSAGE = "Another AI prompt request is already running. Wait or cancel it first."`.
- `FieldAssistBusyError(RuntimeError)` and `FieldAssistError(RuntimeError)`.
- `FIELD_INSTRUCTIONS: dict[str, dict]` containing all 44 canonical keys grouped cleanly per Spec Section 5.1–5.2 (`shot_description`, 36 non-dialogue `SHOT_FIELDS` keys, `dialogue_words`, `dialogue_delivery`, `subject_description`, `summary`, `retention_details`, `overall_soundscape`, `non_diegetic_music`) with exact suggestion tuples matching `web/h3c_prompt_fields.mjs` + `PromptFormPanel.dialogueRow`:
  - `style`: `('Live-action', 'Modern digital', '2D animation', '3D CG', 'Claymation', 'Watercolor', 'Vintage film (stylized FX)')`
  - `composition`: `('Wide shot', 'Medium shot', 'Close-up', 'Extreme close-up')`
  - `shot_size`: `('Wide', 'Medium', 'Close-up', 'Extreme close-up')`
  - `camera_movement`: all 26 entries from `web/h3c_prompt_fields.mjs:22`
  - `camera_speed`: `('Slow', 'Normal', 'Fast')`
  - `camera_amplitude`: `('Small', 'Normal', 'Large')`
  - `effect`: `('Sparks', 'Smoke', 'Dust', 'Debris', 'Water', 'Energy', 'Explosion', 'Lightning')`
  - `lighting`: `('Natural daylight', 'Warm tungsten', 'Cool overcast', 'Side light', 'Backlight', 'Soft even key')`
  - `dialogue_delivery`: `('Quietly', 'Whispering', 'Shouting', 'Breathless', 'Measured')`
- `build_prompts(...) -> tuple[str, str]`:
  - System prompt: MiniMax H3 single-field assistant role, condensed self-contained & clean-frame rules derived from `prompt_guidance.H3_WRITING_RULES`, exact `FIELD_INSTRUCTIONS[field_key]` guidance (+ canonical suggestions list when present), and strict plain-text output contract (no markdown, fences, outer quotes, or echoed field prefix).
  - User prompt: omits empty sections; formats Target, Clip & Shot Timing, Shared Prompt, Assigned Cast (`label`/`name`/`kind`/`description`/`look`), Current Clip Prompt with inline target marker (`<<< TARGET: Shot {n} — {label} >>>` inserted at the target `[Shot N]` block when shot-scoped, or appended when clip-level), `dialogue_meta` when relevant, Current Field Value (only in `enhance`), User Steering Feedback (if non-empty), and mode task line.
- `clean_field_output(raw: str, field_key: str, *, item_index: int | None = None, item_label: str = "") -> str`:
  - Steps 1–7 from Spec Section 5.2. For outer-quote stripping, unwrap only when `text[0]` and `text[-1]` form a matching pair (`""`, `''`, `“”`) AND the opening quote character does not close earlier inside the string before the final character (so `'"Wait," he whispers, "not yet."'` stays intact).
- `async def assist_field(body: dict, *, comfy=None) -> dict`:
  - Validates `field_key`, `mode`, `current_value`, `feedback` (trimmed, capped at 2000 chars), `attempt` (non-negative `int`, rejecting `bool`), `shot_number` (`None` or positive `int`, rejecting `bool`), `item_index` (`None` or positive `int`, rejecting `bool`), `item_label`, `context` (`dict` with `prompt: str`).
  - Resolves `snapshot = await asyncio.to_thread(story_writer._resolve_snapshot_from_body, body)`, `effective_settings = await asyncio.to_thread(story_backend.load_ai_settings)`, `backend = story_backend.resolve_backend(snapshot, timeline_id, effective_settings)`.
  - Pre-checks busy guards (`story_writer.WRITER_JOBS.busy()` or `FIELD_ASSIST_LOCK.locked()`) -> raises `FieldAssistBusyError(BUSY_MESSAGE)`.
  - Acquires `async with FIELD_ASSIST_LOCK:` and awaits `story_backend.generate_text(...)` with `images=()`, `job=None`, `response_format=None`, `min_max_length=1024`, `seed_offset=attempt`, `require_vision=False`, `chunk_media=None`.
  - Error handling inside the `generate_text` call: catch `llm.ChatError` **before** `ValueError`, plus `(OSError, RuntimeError)` (and `ValueError` when `backend == "comfy_node"`, since ComfyUI execution failures in `story_inputs.resolve` raise `ValueError`), scrub with `llm.scrub(str(err), key)` where `key` is safely looked up via `story_keys.key_for(base_url)`, and raise `FieldAssistError(f"Could not generate suggestion: {scrubbed}")`. Unconfigured HTTP `ValueError` propagates unchanged (maps to `400`). `asyncio.CancelledError` propagates unchanged.

- [ ] **Step 4: Register `POST /h3c/prompt/field-assist` in `h3_continuity/routes.py`**

Modify `h3_continuity/routes.py`:
- Import `field_assist` in the top-level package import block (`routes.py:9-26`).
- Add `FIELD_ASSIST_ROUTE = "/h3c/prompt/field-assist"` near line 49.
- Add `async def prompt_field_assist(request)` near line 396:
  - Parse JSON via `await _object(request)`; if `None`, return `400` `{"ok": False, "error": "The field assist request is not a JSON object."}`.
  - `await field_assist.assist_field(body, comfy=story_writer.WRITER_JOBS.comfy)` -> `200`.
  - Catch `field_assist.FieldAssistBusyError` -> `409`, `field_assist.FieldAssistError` -> `500`, `(ValueError, TypeError)` -> `400`.
- Register `routes.post(FIELD_ASSIST_ROUTE)(prompt_field_assist)` in `register()` near line 757.

- [ ] **Step 5: Run Python tests to verify Task 1 passes**

Run: `python -m unittest tests.python.test_field_assist -v`
Expected: All tests in `test_field_assist.py` PASS.

- [ ] **Step 6: Commit Task 1**

```bash
git add h3_continuity/field_assist.py h3_continuity/routes.py tests/python/test_field_assist.py
git commit -m "feat(field-assist): add backend catalog, sanitizer, and POST /h3c/prompt/field-assist"
```

---

### Task 2 (`FA2`): Frontend Icon, StoryClient Method, AI Readiness & Host Bridge

**Files:**
- Modify: `web/h3c_icons.mjs:30-34`
- Modify: `web/h3c_story_client.mjs:5-6`, `web/h3c_story_client.mjs:82-86`, `web/h3c_story_client.mjs:150-156`
- Modify: `web/h3c_timeline.js:255-260`, `web/h3c_timeline.js:330-345`, `web/h3c_timeline.js:1320-1325`, `web/h3c_timeline.js:1534-1542`
- Modify: `web/h3c_studio.mjs:2016-2041`, `web/h3c_studio.mjs:2069-2078`
- Test: `tests/js/story_client.test.mjs`, `tests/js/timeline_story_bridge.test.mjs`

**Interfaces:**
- Consumes:
  - Backend `POST /h3c/prompt/field-assist` (from Task 1)
  - Existing `web/h3c_icons.mjs` `paths.sparkles`, `icon(name)`, `decorateIcon(button, name, label)`
  - Existing `TimelineHost.hasTextGenerator()`, `TimelineHost.captureSnapshotForStory()`, `TimelineHost.storyClient.loadSettings(...)`
- Produces:
  - `web/h3c_icons.mjs`: `icon('wand')` (distinct 24×24 stroke SVG path, not fallback `paths.more`)
  - `web/h3c_story_client.mjs`:
    - `export async function assistPromptField(payload = {}, opts = {})` -> `Promise<{ok: true, text: string, backend: string}>`
    - `StoryClient.prototype.assistPromptField(payload, opts = {})` -> calls `POST /h3c/prompt/field-assist` (preserving custom origin prefix if `baseUrl` ends in `/story`) and forwards `opts.signal`
  - `web/h3c_timeline.js` (`TimelineHost` + `editor.host` bridge):
    - `host.aiHttpReady: boolean` (initial `false`)
    - `host.hasTextAi(): boolean` (`Boolean(this.hasTextGenerator() || this.aiHttpReady)`)
    - `host.setAiHttpReady(ready: boolean): void` (sets `_aiSettingsChecked = true`, re-renders `this.editor?.promptForm?.render?.()` ONLY when `aiHttpReady` flips)
    - `host.refreshTextAiStatus(): Promise<boolean>` (deduplicated via `_aiSettingsPromise`, calls `storyClient.loadSettings({project_id, timeline_id})`, updates `setAiHttpReady`, marks `_aiSettingsChecked = true` even on failure)
    - `host.assistPromptField(payload = {}, {signal} = {}): Promise<{ok: true, text: string, backend: string}>` (awaits `captureSnapshotForStory()`, checks `signal?.aborted` before POSTing, sends `{...payload, snapshot, timeline_id: timelineId, ...(this.projectId ? {project_id: this.projectId} : {})}` with `{signal}`)
    - Exposed on `editor.host`: `hasTextAi`, `refreshTextAiStatus`, `aiSettingsChecked`, `assistPromptField`
  - `web/h3c_studio.mjs`: syncs `host.setAiHttpReady(Boolean(s.base_url?.trim() && s.model?.trim()))` inside `applyAiResponse` and in `saveAiBtn` fallback branch.

- [ ] **Step 1: Write failing tests in `tests/js/story_client.test.mjs` and `tests/js/timeline_story_bridge.test.mjs`**

Add to `tests/js/story_client.test.mjs`:
- `test('story client assistPromptField hits /h3c/prompt/field-assist and forwards AbortSignal', async () => ...)`:
  - Assert standalone `assistPromptField({field_key: 'lighting', mode: 'generate'}, {fetchImpl, signal})` POSTs to `/h3c/prompt/field-assist` with `init.signal === signal` and returns `{ok: true, text: 'Warm rim light', backend: 'http'}`.
  - Assert `new StoryClient({fetchImpl}).assistPromptField(payload, {signal})` ALSO hits `/h3c/prompt/field-assist` (NOT `/h3c/story/field-assist`), and `new StoryClient({fetchImpl, baseUrl: 'http://127.0.0.1:8188/h3c/story'}).assistPromptField(payload)` hits `http://127.0.0.1:8188/h3c/prompt/field-assist`.
  - Assert HTTP `409` `{ok: false, error: 'Another AI prompt request is already running.'}` rejects with matching error message.

Add to `tests/js/timeline_story_bridge.test.mjs`:
- `test('wand icon is registered in h3c_icons.mjs', ...)`: assert `wand` key exists in `web/h3c_icons.mjs` alongside `sparkles` and produces a non-fallback SVG path distinct from `more`.
- `test('timeline host exposes text-AI readiness, deduplicated refresh, abort-safe assistPromptField, and studio settings sync', ...)`:
  - Assert `timelineSrc` initializes `this.aiHttpReady = false`, defines `hasTextAi()`, `setAiHttpReady(`, `refreshTextAiStatus()`, `assistPromptField(`, checks `signal?.aborted` after `captureSnapshotForStory()`, and passes `hasTextAi`, `refreshTextAiStatus`, `aiSettingsChecked`, and `assistPromptField` into `new TimelineEditor({...})`.
  - Assert `studioSrc` calls `host.setAiHttpReady?.(` inside `applyAiResponse` and in the `saveAiBtn` fallback branch.

- [ ] **Step 2: Run JS tests to verify they fail**

Run: `node --test tests/js/story_client.test.mjs tests/js/timeline_story_bridge.test.mjs`
Expected: FAIL (missing `assistPromptField` export, missing `wand` icon, missing `TimelineHost` methods).

- [ ] **Step 3: Implement Task 2 changes across `h3c_icons.mjs`, `h3c_story_client.mjs`, `h3c_timeline.js`, and `h3c_studio.mjs`**

- `web/h3c_icons.mjs:30`: add `wand` 24×24 stroke SVG path (diagonal wand shaft + star tip) next to `sparkles`.
- `web/h3c_story_client.mjs`: add `const DEFAULT_PROMPT_BASE = '/h3c/prompt';`, export `assistPromptField(payload = {}, opts = {})` computing `promptBase` cleanly (so `StoryClient`'s default `baseUrl: '/h3c/story'` maps to `'/h3c/prompt'` and custom `http://.../h3c/story` maps to `http://.../h3c/prompt`), and add `StoryClient.prototype.assistPromptField(payload, opts = {})`.
- `web/h3c_timeline.js`:
  - Constructor (`:257`): initialize `this.aiHttpReady = false; this._aiSettingsChecked = false; this._aiSettingsPromise = null;`.
  - `new TimelineEditor({...})` bridge (`:341`): add `hasTextAi`, `refreshTextAiStatus`, `aiSettingsChecked`, `assistPromptField`.
  - Methods near `hasTextGenerator()` (`:1534`) and `chunkEdit()` (`:1323`): implement `hasTextAi()`, `setAiHttpReady(ready)`, `refreshTextAiStatus()` (deduplicated), and `assistPromptField(payload = {}, {signal} = {})` (abort-checked after `captureSnapshotForStory()`).
- `web/h3c_studio.mjs`:
  - Inside `applyAiResponse` (`:2016-2041`): call `host.setAiHttpReady?.(Boolean(s.base_url?.trim() && s.model?.trim()));`.
  - Inside `saveAiBtn` `else` branch (`:2075-2077`): call `host.setAiHttpReady?.(Boolean((saved?.settings?.base_url ?? urlInput.value).trim() && (saved?.settings?.model ?? modelInput.value).trim()));`.

- [ ] **Step 4: Run JS tests to verify Task 2 passes**

Run: `node --test tests/js/story_client.test.mjs tests/js/timeline_story_bridge.test.mjs tests/web/icon_label.test.mjs`
Expected: All tests PASS.

- [ ] **Step 5: Commit Task 2**

```bash
git add web/h3c_icons.mjs web/h3c_story_client.mjs web/h3c_timeline.js web/h3c_studio.mjs tests/js/story_client.test.mjs tests/js/timeline_story_bridge.test.mjs
git commit -m "feat(field-assist): add wand icon, client endpoint, readiness cache, and host bridge"
```

---

### Task 3 (`FA3`): Frontend `FieldAssistController`, `PromptFormPanel` & `TimelineEditor` Integration

**Files:**
- Create: `web/h3c_field_assist.mjs`
- Modify: `web/h3c_prompt_form.mjs:1-140`, `web/h3c_prompt_form.mjs:177-399`
- Modify: `web/h3c_timeline_editor.mjs:1199-1207`
- Test: `tests/js/field_assist.test.mjs`

**Interfaces:**
- Consumes:
  - `web/h3c_icons.mjs`: `decorateIcon(button, name, label)`, `icon(name)` (`wand`, `sparkles`)
  - `web/h3c_prompt_shots.mjs`: `shotTiming(state, index, context, videoId)`
  - `web/h3c_timeline_model.mjs`: `lookAt(entity, boxes, index)`
  - `editor.host`: `hasTextAi()`, `refreshTextAiStatus()`, `aiSettingsChecked()`, `assistPromptField(payload, {signal})`, `context()`, `undoStep()`
  - `editor`: `video()`, `box()`, `state`, `selected`, `readOnly`, `pickedLayer?.()`, `flushTyping?.()`, `applyPrompt(source, next, {structural})`
- Produces:
  - `web/h3c_field_assist.mjs`:
    - `export class FieldAssistController`:
      - `constructor(panel)`
      - `canAssist(): boolean` (`Boolean(this.panel.editor.host?.hasTextAi?.() && !this.panel.editor.readOnly?.length)`)
      - `attach(wrap, labelRow, input, meta): HTMLButtonElement | null` where `meta = { id, fieldKey, label, shotNumber, itemIndex, itemLabel, dialogueMeta, suggestions, onAccept }`
        - Creates trigger button (`.h3ct-button.h3ci-button.h3fa-trigger`, `type="button"`, `aria-expanded`) with `wand` (empty) or `sparkles` (non-empty) and live `input` listener swapping icon & `aria-label` only when empty ↔ non-empty flips.
        - Re-mounts the active inline bar under `wrap` when `this.session?.fieldId === meta.id`.
      - `syncVideo(videoId): void` (resets/aborts if `this.session && this.session.videoId !== videoId`)
      - `blocksLeave(): boolean` (`true` only in `'running'` or `'preview'`; `false` in `'idle'`, `'compose'`, or standalone `'error'`)
      - `closeTransient(): void` (silently closes `'compose'` or standalone `'error'` to `'idle'`)
      - `reset(): void` (aborts in-flight `AbortController`, clears session, removes bar DOM)
      - `dispose(): void` (alias/cleanup on panel unmount calling `this.reset()`)
  - `web/h3c_prompt_form.mjs`:
    - `PromptFormPanel.field(parent, label, value, onChange, {options, multiple, area, suggestions, assist})` renders `<div class="h3pf-field">` with `<div class="h3pf-label-row"><label htmlFor={input.id}>{label}</label>{triggerBtn?}</div>` (avoiding `<button>` inside `<label>`), keeping `aria-label={label}` on `input`.
    - `PromptFormPanel.edit(section, index, key, kind, patch, newShot = null, {structural = false} = {})` passes `{structural: structural || index == null || value === null || removedCue}` to `editor.applyPrompt`.
    - `PromptFormPanel.hasDrafts()` -> `this.drafts.size > 0 || this.assist.blocksLeave()`.
    - `PromptFormPanel.canLeave()` -> calls `this.assist.closeTransient()`; if `this.assist.blocksLeave()`, sets `this.message = 'Accept, discard, or cancel the active AI suggestion before leaving this clip.'`, renders, returns `false`; else existing draft check.
    - `PromptFormPanel.discardDrafts(message = '')` -> calls `this.assist.reset()` before clearing drafts & rendering.
    - `PromptFormPanel.dispose()` -> calls `this.assist.dispose()` and `this.destroy()` (whereas `PromptFormPanel.destroy()` ONLY disposes `MentionLayer` marks so `render()` preserves active sessions for the same `video.id`).
    - All 44 eligible fields pass `assist` metadata (unique `id: `${video.id}:${section}:${rowKey}:${fieldKey}``); excluded controls (and disabled `dialogueRow` when `dialogue !== 'manual'`) pass no `assist`.
  - `web/h3c_timeline_editor.mjs:1200`: calls `this.promptForm?.dispose?.()` inside `TimelineEditor.destroy()`.

- [ ] **Step 1: Write failing tests in `tests/js/field_assist.test.mjs`**

Create `tests/js/field_assist.test.mjs` using `tests/web/fake_dom.mjs` (`installDom`, `findAll`, `buttonNamed`) and a test harness mirroring `tests/web/prompt_form_fixture.mjs` with controllable `host.hasTextAi()`, `host.assistPromptField(payload, {signal})`, `host.refreshTextAiStatus()`, `host.undoStep()`, `editor.flushTyping()`, and `editor.applyPrompt` recording `{structural}`. Include tests and exact assertions for:
1. `AI readiness and eligibility visibility`:
   - Hidden when `hasTextAi()` is false, when `editor.readOnly` is non-empty (`['lock']`), or on dialogue fields when `video().dialogue !== 'manual'`.
   - Visible when `hasTextAi()` is true; excluded controls (`Shot 2 start (seconds)`, `Shot 2 change`, `Shot 1 add detail`, `Definition type`, `Relationship`, `Custom relationship`, `Task types`, `Custom task types`, dialogue `speaker IDs`/`speaker`/`language`, `Existing text`) never get a trigger button.
   - Lazy `refreshTextAiStatus()` fires once on initial render when `!aiSettingsChecked()`, and flipping readiness re-renders buttons.
2. `dynamic wand vs sparkles icon swaps live on input without re-render`:
   - Empty field has `aria-label="Generate Shot 1 Lighting with AI"` and `wand` path; non-empty field has `aria-label="Enhance Shot 1 Lighting with AI"` and `sparkles` path.
   - Typing into empty field updates trigger to `sparkles` and `"Enhance ..."` in place without rebuilding DOM nodes; clearing it swaps back to `wand`.
3. `full inline bar state machine (compose -> running -> preview -> Refine -> Try again -> Accept / Discard / Esc)`:
   - Clicking icon opens `compose` (`role="region"`, `aria-label="AI assist for ..."`); clicking same icon or pressing `Esc` returns to `idle`.
   - Submitting sends `mode: 'generate'` (or `'enhance'`), `attempt: 0`, full `context` (`prompt`, `shared_prompt`, `clip_duration`, `carry_frames`, `shot_timing`, assigned `cast` with effective `look` from `model.lookAt`).
   - Entering `preview` renders editable `<textarea>` (`rows=2` for suggestion-backed field, `rows=4` for narrative/prose), **Accept**, **Refine** (disabled while follow-up input empty), **Try again**, **Discard**.
   - Editing proposal textarea then clicking **Refine** with feedback sends `mode: 'enhance'`, `current_value: <edited proposal>`, `feedback: <follow-up>`, `attempt: 0`.
   - Clicking **Try again** sends `mode: <initialMode>`, `current_value: <originalValue>`, `feedback: <initialFeedback>`, `attempt: 1` (then `2` on second click).
   - Clicking **Cancel** during initial `running` aborts `AbortSignal` and returns to `compose` preserving feedback; clicking **Cancel** during Refine/Try-again `running` aborts `AbortSignal` and returns to `preview` preserving prior `proposal`.
   - Initial-run error enters standalone `error` state (`role="status"`, `.h3pf-error`, **Retry** + **Cancel**; clicking Field B auto-closes standalone `error`); Refine/Try-again error returns to `preview` preserving edited `session.proposal` with inline `.h3pf-error` banner and `blocksLeave() === true`.
4. `single active bar protection`:
   - Clicking Field B while Field A is in `compose` or standalone `error` closes Field A and opens Field B.
   - Clicking Field B while Field A is in `running` or `preview` keeps Field A intact and writes `"Finish, discard, or cancel the active AI suggestion first."` to `panel.note`.
5. `atomic undo, stale prompt edit protection, and clip-switch / dispose abort`:
   - **Accept** calls `editor.flushTyping()`, commits via `applyPrompt(..., {structural: true})`, updates input & swaps icon to `sparkles`, closes bar to `idle`.
   - `stale prompt edit during running disables Accept and preserves copyable proposal`: mutating `editor.video().prompt` while `running` displays `"The clip prompt changed while generating. Copy this text or Discard and run again."`, disables **Accept**, leaves proposal `<textarea>` readable/copyable, and never clobbers the live prompt.
   - `panel.render()` for the same `video.id` keeps an active `running`/`preview` bar mounted (because `destroy()` does NOT abort `assist`); switching to a different `video.id` or calling `editor.destroy()` (`panel.dispose()`) aborts the in-flight `AbortSignal` and resets to `idle`.
6. `leave-guard integration`:
   - `hasDrafts()` / `canLeave()` return `false` / `true` in `compose` and standalone `error` (closing them cleanly on `canLeave()`), and `true` / `false` (with `"Accept, discard, or cancel the active AI suggestion before leaving this clip."`) in `running` and `preview` (including `preview` with an inline Refine/Try-again error banner); `discardDrafts()` aborts and resets to `idle`.
7. `multiple retention rows keep distinct assist sessions across re-render` & `accepting proposal on incomplete dialogue row keeps accepted text in draft fallback`:
   - Two `retention_analysis` rows both labelled `'Retention details'`: opening assist on row 2 mounts bar only under row 2 across `panel.render()` and commits only to row 2.
   - Brand-new `dialogueRow` with blank `speaker IDs` and `language`: accepting generated `dialogue_words` closes bar to `idle`, retains accepted words in the textarea and `panel.drafts`, and shows the `writePromptField` validation message so user can finish speaker/language without losing accepted text.

- [ ] **Step 2: Run JS test to verify it fails**

Run: `node --test tests/js/field_assist.test.mjs`
Expected: FAIL with `ERR_MODULE_NOT_FOUND` for `web/h3c_field_assist.mjs`.

- [ ] **Step 3: Implement `web/h3c_field_assist.mjs`**

- Create `web/h3c_field_assist.mjs` (using `?v=placeholder` on all `./h3c_*.mjs` imports; Task 4 stamps exact hashes) implementing `FieldAssistController` with:
  - Exact state machine (`idle`, `compose`, `running`, `preview`, `error`), `requestSeq` monotonicity (silently dropping superseded/stale-video responses), `AbortController`, and all copy/ARIA attributes specified in Spec Section 5.5 (`role="region"`, `aria-label="AI assist for <label>"`, `role="status"`, `aria-live="polite"`, `aria-expanded`, keyboard `Enter`/`Esc` + focus return).
  - Live `input` listener on eligible fields: swaps trigger `wand` ↔ `sparkles` and `aria-label` in place on empty ↔ non-empty flip, and when `compose` is open for that field also keeps the primary button label (**Generate** ↔ **Enhance**) and steering placeholder synced (snapshotting `originalValue`, `initialMode`, `initialFeedback`, `expectedSource` on submit).
  - Context builder (`buildContext(meta)`) assembling `{ prompt, shared_prompt, clip_duration, carry_frames, shot_timing, cast, dialogue_meta }` using `shotTiming(...)` (computing `shot_timing.duration = shot.seconds == null ? null : Math.max(0, (nextShot?.seconds ?? timing.duration) - shot.seconds)`) and `lookAt(...)` for entities assigned via `box.cast` / `box.schedule` from `state.bible?.entities`.
  - Compact dark-theme `.h3fa-*` CSS injected once (`#h3fa-style`) matching `.h3pf-*` / `.h3ct-*` tokens.
  - Keep `.h3pf-error` rendered ONLY when an error is actually shown (never empty/hidden) so Playwright's strict `.h3pf-error` locator stays clean.

- [ ] **Step 4: Wire `FieldAssistController` into `web/h3c_prompt_form.mjs` and `web/h3c_timeline_editor.mjs`**

Modify `web/h3c_prompt_form.mjs`:
- Import `{FieldAssistController}` from `'./h3c_field_assist.mjs?v=placeholder'`.
- Instantiate `this.assist = new FieldAssistController(this)` in constructor (`:36-41`).
- Update `field(...)` (`:88-106`) to accept `assist = null`, render `<div class="h3pf-field">` + `<div class="h3pf-label-row"><label htmlFor={input.id}>{label}</label></div>`, update `.h3pf-field>span, .h3pf-label-row>label` CSS, and call `this.assist.attach(wrap, labelRow, input, assist)` when `assist` is provided.
- Update `edit(...)` (`:107-133`) to accept `{structural = false} = {}` and pass `{structural: structural || index == null || value === null || removedCue}` to `this.editor.applyPrompt(...)`.
- Pass `assist` metadata on all 44 eligible fields across `shotCards` (`shot_description`), `shotDetails` (7 basic cues), `detailTab` (29 advanced cues including numbered `Effect N`), `dialogueRow` (`dialogue_words`, `dialogue_delivery` ONLY when `dialogue === 'manual'`), and `row` (`subject_description`, `retention_details`, `summary`, `overall_soundscape`, `non_diegetic_music`).
- Integrate `hasDrafts()`, `canLeave()`, `discardDrafts()`, `dispose()` (distinct from `destroy()`), `this.assist.syncVideo(video.id)` in `render()`, and lazy one-shot `refreshTextAiStatus()` in `render()`.

Modify `web/h3c_timeline_editor.mjs:1199-1207`:
- Call `this.promptForm?.dispose?.()` inside `TimelineEditor.destroy()` (keeping `this.promptForm?.destroy()` or letting `dispose()` call `destroy()`).

- [ ] **Step 5: Run JS tests to verify Task 3 passes (and zero regressions in existing `prompt_form.test.mjs`)**

Run: `node --test tests/js/field_assist.test.mjs tests/web/prompt_form.test.mjs`
Expected: All tests in both files PASS.

- [ ] **Step 6: Commit Task 3**

```bash
git add web/h3c_field_assist.mjs web/h3c_prompt_form.mjs web/h3c_timeline_editor.mjs tests/js/field_assist.test.mjs
git commit -m "feat(field-assist): add inline FieldAssistController and wire PromptFormPanel"
```

---

### Task 4 (`FA4`): Module Version Hashes, Full Regression Verification & Hygiene

**Files:**
- Modify: `tests/js/module_versions.test.mjs:16-29`
- Modify: `web/*.js`, `web/*.mjs` (automated `?v=` cache-busting updates by `tools/module_versions.mjs --write`)

**Interfaces:**
- Consumes: All modules created/modified in Tasks 1–3.
- Produces: Zero-drift `?v=` import graph, full green JS + Python regression suite, clean `git diff --check`.

- [ ] **Step 1: Add `'h3c_field_assist.mjs'` to `tests/js/module_versions.test.mjs`**

Add `'h3c_field_assist.mjs'` to the `checked` array at `tests/js/module_versions.test.mjs:16-29`.

- [ ] **Step 2: Stamp content-hash `?v=` tags**

Run: `node tools/module_versions.mjs --write`
Expected: Updates `?v=` query parameters on `web/h3c_field_assist.mjs`, `web/h3c_prompt_form.mjs`, and all upstream importers; subsequent `node --test tests/js/module_versions.test.mjs` reports 0 drift.

- [ ] **Step 3: Run full test suite and diff hygiene check**

Run:
```bash
node tests/run.mjs
git diff --check
```
Expected: All JS (`tests/js/*.test.mjs`, `tests/web/*.test.mjs`) and Python (`tests/**/test_*.py`) tests PASS with exit code 0, and `git diff --check` produces no output.

- [ ] **Step 4: Commit Task 4**

```bash
git add tests/js/module_versions.test.mjs web/
git commit -m "chore(field-assist): update module version hashes and verify full suite"
```
