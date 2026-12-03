# Prompt Field AI Assist Design

**Date:** 2026-12-03
**Branch:** `feat/prompt-field-assist` (branched off `feat/h3-story-rewrite-magnetic-cut`)
**Status:** Design specification (pre-implementation)

## 1. Intent & Why

In H3 Continuity Studio's Clip Prompt Form (**Sections** tab), users author structured MiniMax H3 clip prompts across shot narratives, up to 36 per-shot cinematic/technical cues, structured dialogue lines, subject definitions, summaries, retention details, soundscape, and music. Writing or tightening individual fields by hand while staying faithful to H3 syntax and the surrounding shot is tedious, while regenerating the whole clip via Story Writer risks rewriting fields the user already likes.

**Prompt Field AI Assist** adds a lightweight, per-field AI trigger button next to every eligible text field in the Clip Prompt Form:

- **Empty field → Magic wand icon (`wand`)**: generates a context-aware value for that field from the rest of the clip and shot.
- **Non-empty field → Sparkle icon (`sparkles`)**: enhances/rewrites the field's existing value while respecting the rest of the clip and shot.
- **Inline direction & review**: clicking the icon opens a compact inline bar directly beneath that field so the user can optionally add steering feedback before calling the model, review and edit the proposed text, iteratively refine it before applying, and explicitly **Accept** (with one-step `Ctrl+Z` undo) or **Discard** without overwriting the live field prematurely.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- Works seamlessly with **both** RC text backends via `h3_continuity/story_backend.py`:
  1. ComfyUI wired `Generate Text` node (`H3C_Timeline.text_generator`, e.g. `TextGenerateV2` / `TextGenerate` / cloud text nodes)
  2. OpenAI-compatible HTTP API configured in Studio AI settings (`base_url` + `model`)
- Covers every eligible text box in `PromptFormPanel` (Sections tab), with **field-specific H3 instructions** for all 44 eligible fields (including all 37 `SHOT_FIELDS` cues).
- Supplies **full current clip + shot context** (target shot & field marked, clip/shot timing, Shared prompt, and Cast descriptions for entities assigned to this clip).
- Uses an **inline direction bar** (Option A) directly under the active field rather than a modal dialog.
- Supports a **refine-before-apply loop**: users can edit the proposal directly, click **Refine** with follow-up feedback to iterate on the current proposal, or click **Try again** to regenerate fresh from the original field value (preserving their initial steering direction).
- Explicit **Accept** / **Discard**, atomic `Ctrl+Z` undo via `TimelineEditor.applyPrompt(..., {structural: true})`, clean `AbortController` cancellation, and stale-edit / clip-switch protection.

### Non-Goals
- Text boxes outside the Clip Prompt Form Sections tab: Raw clip prompt (`TimelineEditor.promptEl`), Still/Frame image prompts, Shared prompt, Cast/Bible descriptions, Story Idea/Brief, Bridge prompts, Reference descriptions, Audio/Dialogue panels.
- User-editable field instruction templates or a prompt-template management UI.
- Simultaneous AI editing of multiple fields at once.
- Backporting to `main` (`v1.7.3`), which lacks `H3C_Timeline.text_generator` and `story_backend.py`.

### Anti-Goals
- Silently modifying sibling fields or rewriting other shots.
- Showing AI icons when no text AI backend is configured (or when the Timeline is read-only).
- Overwriting unsaved user edits or applying stale AI responses after the prompt changes or the user switches clips.
- Firing an LLM call on icon click before the user has a chance to type steering feedback they already have in mind.

---

## 3. Approaches Considered

| Approach | Summary | Tradeoffs | Verdict |
|---|---|---|---|
| **1. Direct single-shot route** (`POST /h3c/prompt/field-assist` + `h3_continuity/field_assist.py` + `web/h3c_field_assist.mjs`) | Single synchronous `await story_backend.generate_text(...)` POST (matching `/h3c/story/chunk-edit` and `/h3c/story/bridge-draft`), guarded by an `asyncio.Lock` and `WRITER_JOBS.busy()`, cancelled via `AbortController` disconnect. | Smallest surface area; zero polling overhead; native HTTP abort propagates `asyncio.CancelledError` straight to `story_inputs.resolve` (`comfy.cancel`) and `story_vram` cleanup; clean separation of prompt logic from `story_writer.py`. | **Selected** |
| **2. `WRITER_JOBS` async polling** (`POST` → poll `GET /h3c/story/job` → `POST /h3c/story/cancel`) | Register field assist as a background job in `story_writer.WRITER_JOBS`. | Designed for multi-step, multi-minute Story runs; adds polling latency, WS event noise, job-GC state, and couples tiny single-field edits into 2,800-line `story_writer.py`. | Rejected |
| **3. User-editable instruction template registry** | Persist per-field prompt templates on disk with CRUD routes and a settings editor UI. | High UX and maintenance bloat for a v1 feature; breaks Ponytail discipline; H3 field semantics are tightly coupled to `prompt_fields.py`. | Rejected |

---

## 4. User-Decided Requirements vs. Coordinator Calls

### User-Decided Requirements
1. **Per-field Generate & Enhance**: empty fields show a magic wand icon; non-empty fields show a sparkle icon.
2. **Backend parity**: works with both ComfyUI's wired `Generate Text` node and the Studio's OpenAI-compatible HTTP API; icons appear only when a text AI backend is configured.
3. **Scope**: Clip Prompt Form (**Sections** tab) text boxes only.
4. **Full-shot awareness**: proposals account for the whole shot/clip context and follow field-specific H3 guidance.
5. **Inline direction bar (Option A)**: clicking the icon opens an inline bar under the field with optional steering feedback, explicit **Generate**/**Enhance** trigger, proposal preview, **Refine** before applying, and explicit **Accept** / **Discard** (never auto-overwriting the field).

### Coordinator Calls (for User Audit)
1. **Branch isolation**: built on new branch `feat/prompt-field-assist` off `feat/h3-story-rewrite-magnetic-cut` (never touching `main` or the active RC worktree).
2. **Eligible control boundary**: includes all creative prose and suggestion-backed cue controls in `PromptFormPanel` (44 canonical keys); excludes structural selectors, numeric timestamps, checkboxes, speaker/language/role tokens, and unrecognized `Existing text` / `Frame alignment` fallback areas (full matrix in Section 5.1).
3. **Context payload scope**: sends the full current clip prompt (with target shot & field annotated), clip/shot timing, Shared prompt (`state.prompt`), and Cast entity descriptions for entities assigned to this clip (`box.cast` / `box.schedule`). Deliberately omits adjacent clips to keep token budgets tight and respect H3's self-contained clip rule.
4. **Editable proposal `<textarea>`**: the preview bar renders the proposal in an editable `<textarea>` so users can fix minor phrasing directly before clicking **Accept** or **Refine**.
5. **`Refine` vs `Try again` semantics**: **Refine** (requires non-empty follow-up feedback) enhances the *current proposal text* in the preview textarea; **Try again** re-runs from the *original untouched field value* using the `initialMode` and `initialFeedback` snapshotted on initial submit (`""` if left blank) with an incremented `attempt` counter (passed as `seed_offset` so local ComfyUI nodes generate a fresh variation).
6. **Single active assist bar, error preservation & leave guard**: only one assist bar can be open at a time in `PromptFormPanel`, integrated with `hasDrafts()`, `canLeave()`, and `discardDrafts()`. Standalone `error` state is entered only when an initial run fails (auto-closes on Field B click or clip/tab switch); if **Refine** or **Try again** fails after a proposal already exists, the bar returns to `preview` with an inline error banner so the user never loses their proposal.
7. **Concurrency, cancellation & cleanup**: backend serializes requests with a module-level `asyncio.Lock` + `WRITER_JOBS.busy()` guard (returning HTTP `409`), cancels via browser `AbortController`, and strips `<think>` blocks, markdown fences, outer quotes, and accidental cue prefixes.

---

## 5. Exact Architecture & Contracts

### File Map

| Path | Action | Responsibility |
|---|---|---|
| `h3_continuity/field_assist.py` | **Create** | 44-key `FIELD_INSTRUCTIONS` catalog, context builder, prompt assembly (`generate`/`enhance`), output sanitizer, `FIELD_ASSIST_LOCK`, `assist_field(...)` entry point calling `story_backend.generate_text`. |
| `h3_continuity/routes.py` | **Modify** | Register `FIELD_ASSIST_ROUTE = "/h3c/prompt/field-assist"` (`POST`), request/error handling (`400`/`409`/`500`), snapshot/timeline resolution. |
| `web/h3c_icons.mjs` | **Modify** | Add `wand` 24×24 stroke SVG icon (reuse existing `sparkles` icon for Enhance; `effects` stays on the Effects tab). |
| `web/h3c_story_client.mjs` | **Modify** | Add `assistPromptField(payload, opts)` helper & `StoryClient.assistPromptField(...)` targeting `POST /h3c/prompt/field-assist` with `AbortSignal`. |
| `web/h3c_timeline.js` | **Modify** | Add `aiHttpReady` cache + `refreshTextAiStatus()` / `setAiHttpReady()` / `hasTextAi()` + `assistPromptField(payload, {signal})` on `TimelineHost` (capturing `snapshot` + `timelineId` via `captureSnapshotForStory()`). |
| `web/h3c_studio.mjs` | **Modify** | Sync `host.setAiHttpReady(...)` inside `applyAiResponse` and after `saveAiBtn` saves AI settings so prompt form icons refresh immediately. |
| `web/h3c_field_assist.mjs` | **Create** | `FieldAssistController`: inline bar DOM & state machine (`idle`/`compose`/`running`/`preview`/`error`), icon button creation & live `wand`/`sparkles` toggling, context assembly, `AbortController` lifecycle, stale-edit checks, `blocksLeave()`/`reset()`. |
| `web/h3c_prompt_form.mjs` | **Modify** | Wire `FieldAssistController` into `PromptFormPanel`: pass `assist` metadata to eligible `this.field(...)` calls, support `{structural: true}` in `this.edit(...)` for atomic undo on Accept, integrate `hasDrafts()`/`canLeave()`/`discardDrafts()`/`dispose()`, trigger lazy `refreshTextAiStatus()`. |
| `web/h3c_timeline_editor.mjs` | **Modify** | Call `this.promptForm?.dispose?.()` inside `TimelineEditor.destroy()` so unmount aborts any in-flight field-assist request (distinct from `PromptFormPanel.destroy()`, which runs on every `render()`). |
| `tests/python/test_field_assist.py` | **Create** | Unit tests for `field_assist.py` catalog, prompts, sanitizer, and `/h3c/prompt/field-assist` route (200/400/409/500/cancel). |
| `tests/js/field_assist.test.mjs` | **Create** | Unit tests for `FieldAssistController`, `PromptFormPanel` integration, undo, stale guards, and readiness refresh. |

---

### 5.1 Eligible vs. Excluded Controls in `PromptFormPanel`

Every `this.field(...)` call in `web/h3c_prompt_form.mjs` falls into one of two explicit sets:

#### Included (44 canonical `field_key` values)

| Group | `field_key` values | Count | Control type in `PromptFormPanel` |
|---|---|---|---|
| **Shot narrative** | `shot_description` | 1 | `<textarea>` (`kind: 'narrative'`) |
| **Basic shot cues** (`SHOT_FIELDS`, non-advanced) | `style`\*, `composition`\*, `action` (repeatable), `camera_movement`\*, `camera_speed`\*, `camera_amplitude`\*, `scene_sound` | 7 | `<input list>` (\*) or `<textarea>` |
| **Advanced — Action** | `initial_state`, `trigger`, `contact`, `reaction`, `physical_response` | 5 | `<textarea>` |
| **Advanced — Camera** | `shot_size`\*, `camera_position`, `camera_direction`, `camera_subject`, `focus`, `depth_of_field` | 6 | `<input list>` (\*) or `<textarea>` |
| **Advanced — Effects** (numbered `Effect N`) | `effect_trigger`, `effect`\*, `effect_motion`, `effect_response` | 4 | `<input list>` (\*) or `<textarea>` |
| **Advanced — Lighting** | `lighting`\*, `light_direction`, `colour_contrast`, `reflections`, `atmosphere`, `materials` | 6 | `<input list>` (\*) or `<textarea>` |
| **Advanced — Acting** | `gaze`, `expression`, `breathing`, `posture`, `hands` | 5 | `<textarea>` |
| **Advanced — Continuity** | `continuity`, `recovery`, `end_state` | 3 | `<textarea>` |
| **Manual Dialogue** (replaces raw `dialogue` cue; only when `video().dialogue === 'manual'`) | `dialogue_words`, `dialogue_delivery`\* | 2 | `<textarea>` (`words`), `<input list>` (`delivery`) |
| **Clip-level sections** | `subject_description`, `summary`, `retention_details`, `overall_soundscape`, `non_diegetic_music` | 5 | `<textarea>` |

*\*Suggestion-backed datalist fields (9 total).*
*All 37 keys in `h3_continuity/prompt_fields.py:SHOT_FIELDS` are covered: 36 directly by key, and `dialogue` via `dialogue_words` + `dialogue_delivery` (because speaker IDs, language, and `<d>[lang] ...</d>` framing are owned structurally by `writePromptField`).*

#### Excluded Controls in `PromptFormPanel`

| Control | Reason Excluded |
|---|---|
| `Shot N start (seconds)`, `New shot start (seconds)` | Numeric `<input type="number">` timestamps |
| `Shot N change`, `Shot N add detail`, `Definition type`, `Definition target`, `<target> source N`, `Reference`, `Appears in shots`, `Relationship`, `Task types` | `<select>` dropdowns / multi-selects |
| Dialogue checkboxes (`voiceover`, `singing`, `fromPrevious`, `toNext`, `cutoff`) | Boolean checkboxes |
| Dialogue `speaker IDs`, `speaker`, `language` | Structural ID / target / language tokens |
| `<target> source N role`, `Reference role or scope`, `Custom relationship`, `Custom task types` | Short structural binding / enum tokens |
| `Shot N Existing text`, `Existing text`, `Frame alignment` | Unrecognized or duplicate raw fallback text with no stable H3 field contract |

---

### 5.2 Backend Module: `h3_continuity/field_assist.py`

#### Field Instruction Catalog (`FIELD_INSTRUCTIONS`)
`FIELD_INSTRUCTIONS: dict[str, dict]` defines an entry for each of the **44 canonical `field_key`s**:
- `label`: human-readable name (e.g. `"Lighting"`, `"Shot description"`, `"Effect motion"`, `"Dialogue words"`).
- `prefix`: exact H3 cue prefix if applicable (e.g. `"Lighting"`, `"Effect N motion"`, `"Action"`, `None` for non-cue fields) — used by the output sanitizer to strip accidental echoed prefixes.
- `guidance`: concise, field-specific H3 authoring instruction aligned with `prompt_guidance.H3_WRITING_RULES` (what belongs in this exact field, length/granularity, and what NOT to bleed in from sibling fields).
- `suggestions`: optional tuple of canonical vocabulary hints matching `web/h3c_prompt_fields.mjs` for the 9 suggestion-backed fields (`style`, `composition`, `shot_size`, `camera_movement`, `camera_speed`, `camera_amplitude`, `effect`, `lighting`, `dialogue_delivery`).

Key per-group instruction contracts:
- **`shot_description`**: concise self-contained narrative of the shot (who acts, on what, where, visible mechanics, timing within the shot); do not repeat explicit cue prefixes (`Lighting:`, `Camera movement:`, etc.) or invent dialogue tags unless already relevant to action; preserve `<Subject N>` / `@slot` references used in the clip.
- **Basic & Advanced `SHOT_FIELDS` cues (36 keys)**: describe *only* that cue's specific dimension for the target shot (e.g. `initial_state` = exact starting pose/placement before the beat; `trigger` = immediate visible cause; `contact` = point/force of physical contact; `reaction` = immediate character/object response; `physical_response` = secondary cloth/hair/dust/recoil physics; `camera_position`/`camera_direction`/`camera_subject`/`focus`/`depth_of_field` = concrete lens/framing mechanics; `lighting`/`light_direction`/`colour_contrast`/`reflections`/`atmosphere`/`materials` = physical light & surface behavior without unsolicited vignette/grain/flares; `gaze`/`expression`/`breathing`/`posture`/`hands` = observable acting cues; `continuity`/`recovery`/`end_state` = settled ending state & preserved physical continuity; `scene_sound` = diegetic on-screen/ambient foley excluding music and spoken lines).
- **Repeatable / numbered cues**:
  - `action` with `item_index` (e.g. `Action 2`): focus on this specific sequential/parallel action beat without duplicating sibling `Action` lines already in the shot.
  - `effect_trigger`, `effect`, `effect_motion`, `effect_response` with `item_index` (e.g. `Effect 2`): coordinate tightly with the other `Effect N` fields of the same index `N` in the shot.
- **Suggestion-backed fields (9 keys)**: instruct the model to prefer one of the listed canonical H3 options (or a tight, concise phrase in the same vocabulary when none fits verbatim), e.g., `"Slow"` or `"Push In"` rather than a full paragraph.
- **`dialogue_words`**: return **only** the spoken/sung words themselves (no speaker label, no `<d>`/`</d>` tags, no `[English]` tag, no outer quotation marks), matching the shot's speaker, language, duration, and tone.
- **`dialogue_delivery`**: return a short vocal delivery phrase (1–4 words, e.g. `Quietly`, `Whispering`, `Tight-lipped, urgent`) that fits `(<speakers>), <delivery>, says:`.
- **`subject_description`**: concise visible traits of `item_label` (e.g. `<Subject 1>`) consistent with Cast info and the clip's shots, without repeating `<Subject N> is ` or `; reference: @...` clauses.
- **`summary`**: 1–2 concise sentences summarizing the clip's overall event and visual arc without `[task + type]` bracket prefixes.
- **`retention_details`**: concise note explaining what visual/audio traits of `item_label` are retained or adapted across the referenced shots, without repeating the `<Subject N> (...): relationship - ` prefix.
- **`overall_soundscape`**: clip-wide diegetic acoustic environment (room tone, weather, distant ambience), distinct from non-diegetic music.
- **`non_diegetic_music`**: clip-wide background score (instrumentation, tempo, dynamics, mood) with no diegetic sound effects.

#### Context Assembly Format
The user message passes structured, bounded context sections (omitting empty sections):
1. **Target**: `field_key`, `field_label`, `shot_number` (if shot-scoped), `item_index` (for repeatable `Action N` / `Effect N`), `item_label` (e.g. `<Subject 1>` for `subject_description` / `retention_details`, or speaker/language metadata for dialogue).
2. **Clip & Shot Timing**: clip duration in seconds, replay carry frames if non-zero, and the target shot's number, start time, cut/continue transition, and estimated duration (computed on the frontend from `shotTiming(...)`).
3. **Shared Prompt** (`context.shared_prompt`, if non-empty): project-level shared preamble.
4. **Assigned Cast** (`context.cast`, if non-empty): list of `{label, name, kind, description, look}` for entities assigned to this clip via `box.cast` and `box.schedule` (effective look at this clip if present, otherwise base entity `description`).
5. **Current Clip Prompt**: the full current `video.prompt` text, with a clear inline marker line pointing to the target shot/field (e.g. `<<< TARGET: Shot 2 — Lighting >>>`), so the model sees all sibling sections, subjects, shots, and cues verbatim.
6. **Current Field Value** (in `enhance` mode only): the exact text to enhance (which is the field's live value on first Enhance, or the current proposal textarea text on **Refine**).
7. **User Steering Feedback** (if non-empty): explicit user instruction to prioritize for this field.

#### System & User Prompt Structure (`generate` vs `enhance`)
- **System prompt**:
  - Role: concise MiniMax H3 single-field prompt assistant.
  - Core H3 rules (condensed self-contained & clean-frame rules derived from `prompt_guidance.H3_WRITING_RULES`: describe visible mechanics, stay self-contained within this clip, no cross-clip references like "as before"/"continues from previous box", no unsolicited vignette/film grain/lens flare/borders, preserve existing `<Subject N>` and `@slot` tokens when referencing subjects).
  - Exact field instruction from `FIELD_INSTRUCTIONS[field_key]` + canonical suggestions list (if any).
  - Strict output contract: return **only** the plain text value for this single field — no markdown, no code fences, no explanation, no surrounding quotes, no field prefix (`Lighting:`, `Shot 1:`, etc.).
- **User prompt**:
  - Assembled context blocks above, followed by the mode task line:
    - `mode == "generate"`: *"Write a value for `<field_label>` that fits this shot and clip."* (+ *"Incorporate the user feedback."* if `feedback` is non-empty).
    - `mode == "enhance"`: *"Enhance and tighten the current value of `<field_label>` while preserving its core intent and fitting this shot and clip."* (+ *"Apply the user feedback."* if `feedback` is non-empty).

#### Plain-Text Output Sanitizer (`clean_field_output`)
Applied deterministically to the raw model string before returning:
1. Strip `<think>...</think>` blocks (case-insensitive, `DOTALL`) and any leading text up to an orphan `</think>`.
2. Strip surrounding whitespace; if the entire result is a single markdown fenced code block (```` ```...``` ````), unwrap its inner body.
3. Strip matching outer double/single quotes (`"..."`, `'...'`, `“...”`) if they wrap the entire response (except when quotes are internal).
4. Strip an accidental echoed label/cue prefix at the start (e.g., `Lighting:`, `Effect 2 motion:`, `Action 1:`, `Shot 2 description:`, `<Subject 1> is `, `Summary:`), case-insensitive.
5. For `dialogue_words`: strip accidental `<d>`, `</d>`, or leading `[Language]` wrapper if emitted; reject if literal `</d>` still remains after cleanup.
6. Normalize line endings (`\r\n` → `\n`) and trim. For single-line suggestion fields (`suggestions` non-empty), collapse internal newlines to a single space.
7. If the cleaned text is empty, raise `FieldAssistError("The AI returned an empty suggestion. Try again.")` (HTTP `500`).

#### Backend Call Options (`story_backend.generate_text`)
```python
effective_settings = story_backend.load_ai_settings()
backend = story_backend.resolve_backend(snapshot, timeline_id, effective_settings)
raw = await story_backend.generate_text(
    system_prompt,
    user_prompt,
    images=(),
    snapshot=snapshot,
    timeline_id=timeline_id,
    settings=effective_settings,
    comfy=comfy,
    job=None,
    response_format=None,
    min_max_length=1024,
    seed_offset=attempt,
    require_vision=False,
    chunk_media=None,
)
```
- `images=()`, `require_vision=False`, `chunk_media=None`: text-only, works on every text LLM and every wired `Generate Text` node.
- `response_format=None`: plain text avoids JSON-schema refusal retries on local models.
- `min_max_length=1024`: raises ComfyUI's default `max_length=512` to 1024 so local thinking models (Qwen3.5/Qwen3/etc.) do not truncate mid-`<think>` block; never shrinks larger user-configured values.
- `seed_offset=attempt`: bumps seed on ComfyUI `Generate Text` nodes so **Try again** produces a fresh variation.

---

### 5.3 HTTP Route Contract: `POST /h3c/prompt/field-assist`

Registered in `h3_continuity/routes.py` as `FIELD_ASSIST_ROUTE = "/h3c/prompt/field-assist"`.

#### Request Schema (JSON)
```json
{
  "field_key": "lighting",
  "mode": "generate",
  "current_value": "",
  "feedback": "warmer sunset rim light through the window",
  "attempt": 0,
  "shot_number": 2,
  "item_index": null,
  "item_label": "",
  "context": {
    "prompt": "subject_definitions:\n...\nintegrated_multimodal_description:\n[Shot 1] ...\n[Shot 2] ...",
    "shared_prompt": "",
    "clip_duration": 5.0,
    "carry_frames": 0,
    "shot_timing": {
      "number": 2,
      "seconds": 2.25,
      "duration": 2.75,
      "cut": true
    },
    "cast": [
      {
        "label": "<Subject 1>",
        "name": "Elena",
        "kind": "character",
        "description": "Woman in her 30s with dark curly hair and worn olive jacket.",
        "look": "Jacket rain-soaked, hair plastered to cheeks."
      }
    ],
    "dialogue_meta": {
      "speakers": ["S1"],
      "identity": "<Subject 1>",
      "language": "English",
      "voiceover": false,
      "singing": false
    }
  },
  "snapshot": { "...": "optional compiled ComfyUI API prompt dict" },
  "timeline_id": "12",
  "project_id": "optional-project-id"
}
```
Validation rules:
- `field_key`: required `str`, must be in `FIELD_INSTRUCTIONS` (44 keys); else `400`.
- `mode`: required `"generate"` or `"enhance"`; else `400`. If `mode == "enhance"` and `not str(current_value or "").strip()` → `400`.
- `current_value`: optional `str` (default `""`).
- `feedback`: optional `str` (default `""`, trimmed, capped at reasonable length e.g. 2,000 chars).
- `attempt`: optional non-negative `int` (not `bool`, default `0`).
- `shot_number`: optional positive `int` or `None`.
- `item_index`: optional positive `int` or `None`.
- `item_label`: optional `str` (default `""`).
- `context`: required `dict` with `prompt: str` (may be empty for a brand-new clip); optional `shared_prompt`, `clip_duration`, `carry_frames`, `shot_timing`, `cast`, `dialogue_meta`.
- `snapshot` / `timeline_id` / `project_id`: resolved via `story_writer._resolve_snapshot_from_body(body)` (identical to `chunk-edit` and `bridge-draft`).

#### Response Schema (JSON)
- **Success (`200 OK`)**:
  ```json
  {
    "ok": true,
    "text": "Warm golden-hour rim light slicing diagonally through the dusty window, catching stray dust motes.",
    "backend": "comfy_node"
  }
  ```
- **Client / Validation / Configuration Error (`400 Bad Request`)**:
  ```json
  { "ok": false, "error": "Unknown prompt field 'foo'." }
  ```
  Also returned when neither a wired `text_generator` node nor HTTP `base_url` + `model` is configured (`ValueError` from `_generate_via_http`).
- **Busy / Concurrency Conflict (`409 Conflict`)**:
  ```json
  { "ok": false, "error": "Another AI prompt request is already running. Wait or cancel it first." }
  ```
  Returned immediately (without queuing) if:
  1. `story_writer.WRITER_JOBS.busy()` is truthy (a Story Writer / Check / Still-Prompt job is active), **or**
  2. `field_assist.FIELD_ASSIST_LOCK.locked()` is true (another field-assist call is already in flight).
- **Upstream Model / Runtime Error (`500 Internal Server Error`)**:
  ```json
  { "ok": false, "error": "Could not generate suggestion: <scrubbed error message>" }
  ```
  Returned on `llm.ChatError`, ComfyUI execution error, network `OSError`, or empty cleaned output. API keys are always scrubbed via `llm.scrub(...)`.

#### Cancellation & Lock Semantics
- `FIELD_ASSIST_LOCK = asyncio.Lock()` is checked non-blockingly (`if FIELD_ASSIST_LOCK.locked(): raise BusyError(...)`) before `async with FIELD_ASSIST_LOCK:`.
- When the browser aborts `fetch` via `AbortController.abort()`, aiohttp raises `asyncio.CancelledError` inside the handler:
  - On `comfy_node`: `story_inputs.resolve()` catches `CancelledError` and calls `comfy.cancel(prompt_id)`, removing/interrupting the ComfyUI job.
  - On `http`: `_generate_via_http()` unwinds its `finally:` block, unloading the local LLM (if reached) and calling `story_vram.end_turn(...)`.
  - `async with FIELD_ASSIST_LOCK:` always releases the lock cleanly on exit or cancellation.

---

### 5.4 Frontend AI Readiness Detection & Refresh

No new backend endpoint is needed. Readiness combines the two existing RC signals:

```js
hasTextAi() {
  return Boolean(this.hasTextGenerator() || this.aiHttpReady);
}
```

1. **ComfyUI node signal (`host.hasTextGenerator()`)**: synchronous graph inspection of `H3C_Timeline.text_generator` (`web/h3c_timeline.js:1534-1539`). Automatically refreshed whenever graph wiring changes because `onConnectionsChange` (`web/h3c_timeline.js:403-411`) already triggers `editor.render()`.
2. **HTTP API signal (`host.aiHttpReady`)**:
   - Cached boolean on `TimelineHost`, initialized to `false`.
   - `host.setAiHttpReady(ready)`: updates `this.aiHttpReady = Boolean(ready)` and calls `this.editor?.promptForm?.render?.()` only when the value actually flips (preventing redundant re-renders).
   - `host.refreshTextAiStatus()`: deduplicated async call to `this.storyClient.loadSettings({ project_id, timeline_id })` that sets `aiHttpReady = Boolean(res?.settings?.base_url?.trim() && res?.settings?.model?.trim())` and sets `this._aiSettingsChecked = true`.
   - Triggered lazily once on first `PromptFormPanel.render()` if `!this._aiSettingsChecked` (non-blocking; icons appear as soon as the lightweight GET resolves if HTTP AI is configured).
   - Also synced immediately inside `web/h3c_studio.mjs` (`applyAiResponse(res)` and after `saveAiBtn` saves settings) so saving or clearing API URL/model in Story → Brief updates Clip Prompt Form icons immediately.
3. **Additional visibility guards**: AI trigger buttons are **not rendered** when:
   - `!editor.host.hasTextAi?.()`
   - `editor.readOnly?.length > 0`
   - A `dialogueRow` fieldset is disabled (`editor.video().dialogue !== 'manual'`)

---

### 5.5 Frontend UX, State Machine & Integration (`web/h3c_field_assist.mjs` + `web/h3c_prompt_form.mjs`)

#### Trigger Button & Live Icon Rules
- Each eligible `PromptFormPanel.field(...)` renders a label header row: `<div class="h3pf-label-row"><span>Label</span><button class="h3ct-button h3ci-button h3fa-trigger">...</button></div>` (keeping `<label>` / `htmlFor` or wrapping semantics accessible without clicking the button accidentally focusing the input).
- **Icon choice**:
  - `input.value.trim() === ''` → `wand` icon, `aria-label="Generate <label> with AI"`, tooltip `"Generate <label> with AI"`.
  - `input.value.trim() !== ''` → `sparkles` icon (existing RC icon in `web/h3c_icons.mjs`), `aria-label="Enhance <label> with AI"`, tooltip `"Enhance <label> with AI"`.
- **Live swap on typing**: on every `input` event of an eligible field, update the trigger button's icon & `aria-label` in place only when empty ↔ non-empty flips (no full form re-render, zero focus loss).

#### Inline Assist Bar State Machine

```mermaid
stateDiagram-v2
    [*] --> idle
    idle --> compose : Click field wand/sparkles icon
    compose --> idle : Cancel / Esc / Click same icon
    compose --> running : Click Generate or Enhance (or Enter)
    running --> preview : HTTP 200 ok
    running --> preview : HTTP 4xx/5xx during Refine/Try again (keeps prior proposal + inline error)
    running --> error : HTTP 4xx/5xx on initial run
    running --> compose : Cancel / Esc (initial run)
    running --> preview : Cancel / Esc (during Refine/Try again, restores prior proposal)
    preview --> running : Refine (feedback non-empty) or Try again (from original + initialFeedback)
    preview --> idle : Accept (applies + atomic undo) or Discard / Esc
    error --> running : Retry (initial request)
    error --> idle : Cancel / Esc
```

#### Exact State & Action Behaviors
Controller state (`this.session`) lives on `FieldAssistController` (owned by `PromptFormPanel`), so `PromptFormPanel.render()` re-mounts the active inline bar cleanly whenever the DOM rebuilds for the same clip/video:

- **Single active bar rule**:
  - Opening assist on Field B while Field A is in `compose` or standalone `error` closes Field A cleanly and opens Field B in `compose`.
  - Clicking Field B's icon while Field A is in `running` or `preview` (including `preview` showing an inline Refine/Try-again error banner) does **not** discard Field A; it surfaces a brief status message in `PromptFormPanel.note` (`"Finish, discard, or cancel the active AI suggestion first."`) and keeps Field A intact.
- **`compose` state**:
  - Renders directly beneath the field: optional single-line steering feedback `<input type="text">` (`placeholder`: `"Optional direction (e.g. tense mood, handheld push-in)…"` for Generate, `"Optional direction (e.g. make tighter, more concrete)…"` for Enhance), primary action button (**Generate** or **Enhance**, `.h3ct-primary`), and **Cancel**.
  - If the user types in the underlying field while `compose` is open, the button label and placeholder stay synced with live empty vs non-empty state; `originalValue`, `initialMode`, `initialFeedback`, and `expectedSource` are snapshotted when the user submits (`compose` → `running`).
  - Pressing `Enter` in feedback submits; `Esc` closes to `idle` and returns focus to the field control.
- **`running` state**:
  - Trigger button and submit button disabled; `role="status"` live message (`Generating <label>…` / `Enhancing <label>…` / `Refining <label>…`); **Cancel** button calls `session.controller.abort()`.
  - Aborting an initial run returns to `compose` (preserving typed feedback). Aborting a **Refine** / **Try again** run returns to `preview` (preserving the prior `proposal` text).
  - On HTTP 4xx/5xx or network error: if a prior `session.proposal` already exists (failed **Refine** or **Try again**), returns to **`preview`** (preserving `session.proposal` and any manual edits) with `session.error` shown as an inline error banner inside the preview bar (`blocksLeave()` remains `true`). If no prior `proposal` exists (failed initial run), enters standalone **`error`** state.
- **`preview` state**:
  - Editable proposal `<textarea>` (`rows=2` for suggestion-backed fields, `rows=4` for narrative/prose fields) initialized with `session.proposal`. User edits update `session.proposal` live.
  - Optional inline error banner (`role="status"`, `.h3pf-error`) displayed when `session.error` is non-empty (e.g. after a failed **Refine** or **Try again**), cleared on the next submit.
  - Follow-up feedback `<input type="text">` (`placeholder="Optional refinement (e.g. shorter, emphasize rain)…"`).
  - Action buttons:
    - **Accept** (`.h3ct-primary`): commits `session.proposal` to the field (see Undo & Stale Guard below), closes bar to `idle`, restores focus to the field.
    - **Refine** (enabled when follow-up feedback `.trim() !== ''`; `Enter` in follow-up feedback triggers Refine): calls backend with `mode: "enhance"`, `current_value: session.proposal`, `feedback: followUpFeedback`, `attempt: 0`. Keeps `session.originalValue`, `session.initialMode`, and `session.initialFeedback` untouched.
    - **Try again**: re-runs from `session.originalValue` with `mode: session.initialMode`, `feedback: session.initialFeedback`, and `attempt: ++session.attempt` (preserving the user's original steering direction—or `""` if left blank—while bumping seed on local ComfyUI nodes).
    - **Discard** (`Esc`): closes bar to `idle` without modifying the field, restores focus to the field.
- **`error` state** *(standalone; entered ONLY when an initial run fails and no prior `proposal` exists)*:
  - Shows scrubbed error message in `role="status"` (`.h3pf-error`), with **Retry** (re-runs the initial request with `originalValue`, `initialMode`, and `initialFeedback`) and **Cancel** (`Esc`), which closes the bar to `idle` and returns focus to the field.
  - Clicking another field's icon auto-closes standalone `error`, and `blocksLeave()` is `false`.

#### Accept, Atomic Undo & Stale-Edit Protection
- On initial submit (`compose` → `running`), the controller snapshots `boxId = editor.box().id`, `videoId = editor.video().id`, `expectedSource = editor.video().prompt`, `originalValue = input.value`, `initialMode = originalValue.trim() ? "enhance" : "generate"`, and `initialFeedback = feedbackInput.value.trim()`. Every request (`compose` → `running`, `preview` → `running`, or `error` → `running`) increments a monotonic `requestSeq`.
- **Late response guard**:
  - If `requestSeq` is superseded or `editor.video()?.id !== videoId`, the response is silently dropped.
  - If `editor.video()?.prompt !== expectedSource` when a response arrives (the user edited the prompt while waiting), transition to `preview` with a visible stale warning (`"The clip prompt changed while generating. Copy this text or Discard and run again."`) and disable **Accept** so stale text can never overwrite newer edits while keeping the generated text copyable.
- **Accept behavior**:
  - Verify `editor.video()?.id === videoId && editor.video()?.prompt === expectedSource && !editor.readOnly?.length`. If stale, show the stale warning above and keep the proposal textarea copyable.
  - Otherwise:
    1. Call `editor.flushTyping?.()` so any prior debounced typing becomes its own undo step.
    2. Invoke the field's commit callback with `{structural: true}` so `PromptFormPanel.edit(...)` calls `editor.applyPrompt(source, next, {structural: true})`, wrapping `commit()` with `host.undoStep?.()` for clean one-step `Ctrl+Z` undo.
    3. Update the field input's value, swap the icon to `sparkles`, close the bar to `idle`, and focus the field.
    4. If `writePromptField` throws a validation error (e.g. a brand-new `definition` row missing a reference source slot, or a brand-new `dialogue` row missing speaker IDs/language), `PromptFormPanel.edit` retains its existing `this.drafts` + `draftMessage` fallback and updates the input value so the user can complete the sibling field without losing the accepted text.
- **Clip/layer switch, re-render & `hasDrafts()` / `canLeave()` integration**:
  - `PromptFormPanel.render()` calls `this.destroy()` at the top of every render to dispose `MentionLayer` marks. Therefore `PromptFormPanel.destroy()` MUST NOT abort `this.assist`. Instead:
    - `PromptFormPanel.render()` checks `session.videoId`: if `video.id !== session.videoId`, it calls `this.assist.reset()` (aborting any in-flight request); if `video.id === session.videoId`, `this.assist` re-mounts its inline bar beneath the matching field (`fieldId = ${video.id}:${section}:${label}`).
    - `PromptFormPanel.dispose()` aborts any in-flight request and clears `this.assist`; `TimelineEditor.destroy()` calls `this.promptForm?.dispose?.()`.
  - `FieldAssistController.blocksLeave()` returns `true` only in `running` and `preview` states (`compose` and `error` auto-close cleanly on tab/clip switch).
  - `PromptFormPanel.hasDrafts()` returns `this.drafts.size > 0 || this.assist.blocksLeave()`.
  - `PromptFormPanel.canLeave()` closes `compose`/`error` silently, and blocks leaving with `"Accept, discard, or cancel the active AI suggestion before leaving this clip."` when `this.assist.blocksLeave()` is true.
  - `PromptFormPanel.discardDrafts(message)` aborts any in-flight assist request and resets `this.assist` to `idle`.

#### Accessibility
- Trigger button: `type="button"`, `aria-label` (`Generate <label> with AI` / `Enhance <label> with AI`), `aria-expanded="true|false"`.
- Inline bar: `role="region"`, `aria-label="AI assist for <label>"`.
- Status & error lines: `role="status"`, `aria-live="polite"`.
- Keyboard flow: opening `compose` focuses the steering input; entering `preview` focuses the proposal `<textarea>`; **Accept** / **Discard** / **Cancel** / `Esc` returns focus to the underlying field control.

---

### 5.6 What's Left to the Builder
- Exact CSS layout polish, spacing, and visual styling of `.h3fa-*` classes (matching `.h3pf-*` and `.h3ct-*` dark theme tokens).
- Fine-tuning exact English prose of the 44 field-guidance strings in `FIELD_INSTRUCTIONS` within the per-group contracts in Section 5.2.
- Internal helper decomposition inside `field_assist.py` and `h3c_field_assist.mjs`, and test helper structure.

---

## 6. Testing & Verification Strategy

### Python Unit Tests (`tests/python/test_field_assist.py`)
1. **Catalog completeness**: verify `FIELD_INSTRUCTIONS` contains all 44 expected keys (all 36 non-dialogue `SHOT_FIELDS` keys + `dialogue_words` + `dialogue_delivery` + `shot_description` + `subject_description` + `summary` + `retention_details` + `overall_soundscape` + `non_diegetic_music`), each with non-empty `label` and `guidance`.
2. **Prompt assembly**: verify `generate` vs `enhance`, with and without user `feedback`, suggestion-backed field vocabulary injection, numbered `Action N` / `Effect N` targeting, and context formatting (marked target shot/field, timing, shared prompt, clip Cast entries).
3. **Output sanitizer**: verify stripping of `<think>...</think>`, orphan `</think>`, fenced code blocks, outer quotes, echoed cue prefixes (`Lighting:`, `Effect 2 motion:`, `Shot 1 description:`), `</d>` handling on `dialogue_words`, single-line normalization for suggestion fields, and empty-output rejection.
4. **Route contract (`POST /h3c/prompt/field-assist`)**:
   - `200` with mocked `story_backend.generate_text` for both `comfy_node` and `http` backends (confirming `images=()`, `response_format=None`, `min_max_length=1024`, `seed_offset=attempt`).
   - `400` on non-JSON body, unknown `field_key`, invalid `mode`, `enhance` with blank `current_value`, and unconfigured backend (`ValueError`).
   - `409` when `FIELD_ASSIST_LOCK` is held or when `story_writer.WRITER_JOBS.busy()` is truthy.
   - `500` on `llm.ChatError` or empty model reply (verifying secret scrubbing).
   - Cancellation: raising `asyncio.CancelledError` inside `generate_text` releases `FIELD_ASSIST_LOCK`.

### JavaScript Unit Tests (`tests/js/field_assist.test.mjs`)
1. **AI readiness & icon visibility**: icons hidden when `hasTextAi()` is false, when `editor.readOnly` is non-empty, or when dialogue is not `manual`; visible when either `hasTextGenerator()` or `aiHttpReady` is true; live refresh on `setAiHttpReady()` and `onConnectionsChange`.
2. **Dynamic icon state**: `wand` when field empty, `sparkles` when non-empty; swaps live on `input` without full re-render.
3. **Inline bar state machine**: `idle` → `compose` → `running` → `preview` → `Refine` (enhances current proposal, preserves `originalValue`/`initialMode`/`initialFeedback`) → `Try again` (re-runs from `originalValue` with `initialMode`, `initialFeedback`, and incremented `attempt`) → `Accept` / `Discard` / `Cancel` / `Esc`; initial-run failure enters standalone `error` (`Retry` / `Cancel`→`idle` / auto-closes on Field B), while `Refine`/`Try again` failure returns to `preview` preserving edited `session.proposal` with an inline error banner.
4. **Atomic undo & stale protection**: **Accept** flushes typing and calls `applyPrompt(..., {structural: true})`; edits made during `running` disable Accept without clobbering user input; clip/layer switch aborts in-flight requests and resets state.
5. **Leave-guard integration**: `hasDrafts()` / `canLeave()` / `discardDrafts()` allow leaving during `compose` and standalone `error`, and protect during `running` and `preview` (including `preview` displaying an inline Refine/Try-again error banner).

### Final Verification Commands
1. Update JS import cache-busting hashes:
   ```bash
   node tools/module_versions.mjs --write
   ```
2. Run the full JS + Python test suite:
   ```bash
   node tests/run.mjs
   ```
