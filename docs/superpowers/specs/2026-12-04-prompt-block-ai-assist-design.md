# Prompt Block AI Assist Design

**Date:** 2026-12-04
**Branch:** `enhance_block_with_ai`
**Status:** Approved

## 1. Intent & Why

In H3 Continuity Studio's Clip Prompt Form (**Sections** tab), users currently have only two extremes of AI assistance:

- **Revise clip with AI** — rewrites the entire clip prompt via Story Writer, risking unintended changes to shots, subjects, or cues the user already likes.
- **Single-field AI Assist** — generates or enhances one input at a time, which is tedious when the user has a single cohesive idea spanning multiple coordinated fields (for example, changing a shot's camera setup across `Camera position`, `Camera movement`, `Camera direction`, `Camera speed`, `Focus`, and `Depth of field` together) and makes it easy for sibling fields to contradict one another.

**Prompt Block AI Assist** adds the middle layer: one-iteration AI generation, enhancement, and refinement for an entire prompt block (such as **Subjects & references**, **Reference retention**, **Shots**, **Action**, **Camera**, **Effects**, **Lighting**, **Acting**, **Continuity**, or **Soundscape**) — available **both per `Shot N` and across the whole shot tab**, using the same familiar inline Compose → Preview → Refine / Try again → Accept / Discard loop and one-step `Ctrl+Z` Undo.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- Works identically across **both** text AI backends via `h3_continuity/story_backend.py`:
  1. ComfyUI wired `Generate Text` node (`H3C_Timeline.text_generator`)
  2. OpenAI-compatible HTTP API configured in Studio AI settings (`base_url` + `model`)
- Covers every multi-field block tab in `PromptFormPanel`:
  - **Clip-wide tabs (tab-level trigger):** `Subjects & references` (`subject_definitions`), `Reference retention` (`retention_analysis`), `Soundscape` (`overall_soundscape` + per-shot `Scene sound`).
  - **Shot-based tabs (both per-`Shot N` trigger and whole-tab trigger):** `Shots` (`integrated_multimodal_description` / `detailed_description`), `Action` (`detail_action`), `Camera` (`detail_camera`), `Effects` (`detail_effects`), `Lighting` (`detail_lighting`), `Acting` (`detail_acting`), `Continuity` (`detail_continuity`).
- Produces **internally consistent multi-field updates in a single LLM call**:
  - On cue blocks, AI can **populate empty fields**, **rewrite filled fields**, and **clear conflicting cues** (leaving unneeded fields blank rather than filling every input indiscriminately).
  - On structured blocks (`Subjects & references`, `Reference retention`, `Shots`), AI rewrites the creative text fields of existing entries while keeping structural bindings intact (Cast links, `@image`/`@video`/`@audio` reference slots, shot start times/cuts, dialogue speaker IDs/language/checkboxes).
- Reuses the existing inline UX pattern from `FieldAssistController`:
  - `wand` icon when all fields in the block are empty; `sparkles` icon when any field is non-empty (swapping live on typing).
  - Inline Compose bar with optional steering direction, `Short` / `Detailed` / `Elaborate` writing-style selector (persisted across both field and block assist in the session), **Generate** / **Enhance**, and **Cancel**.
  - Inline Preview showing editable proposed values (plus clear indicators for added, updated, and cleared fields), follow-up **Refine**, **Try again** (preserving original values + initial direction with incremented `attempt`), **Accept** (atomic single-step `Ctrl+Z` undo), and **Discard**.
- Shares concurrency locking (`FIELD_ASSIST_LOCK` + `WRITER_JOBS.busy()`), `AbortController` cancellation, stale-edit protection, and `hasDrafts()` / `canLeave()` / `discardDrafts()` guards with single-field assist.

### Non-Goals
- Single-text-box tabs (`Summary`, `Background music`) — their single text box already has Field Assist.
- `Existing text` / `Frame alignment` fallback tabs (no stable H3 field schema).
- Automatically creating or deleting Cast links, `@slot` reference attachments, new shots, shot timestamps, or new dialogue rows.
- Running block assist simultaneously alongside single-field assist or another block assist.
- UI outside the Clip Prompt Form Sections tab (Raw clip prompt, Still prompts, Shared prompt, Story Idea/Brief, Cast/Bible, Patch Inspector).

### Anti-Goals
- Silently modifying fields outside the targeted block or outside the targeted shot (when invoked per `Shot N`).
- Clearing required non-clearable fields (`subject_description`, `shot_description`, `dialogue_words`).
- Corrupting H3 prompt syntax, Cast links, `@slot` bindings, `[Shot N]` timestamps, or `<d>[lang]...</d>` dialogue wrappers.
- Showing block AI icons when no text AI backend is configured or when the Timeline is read-only.
- Leaving partial edits behind when an atomic block Accept fails validation or becomes stale.

---

## 3. Approaches Considered

| Approach | Summary | Trade-offs | Verdict |
|---|---|---|---|
| **1. Extend `field_assist` with structured JSON block endpoint (`POST /h3c/prompt/block-assist`) + `FieldAssistController` block mode** | Add `assist_block` to `h3_continuity/field_assist.py`, return JSON keyed by semantic per-field slot IDs (enforced via `response_format` JSON Schema on HTTP, parsed via `h3_prompt_ir.parse_json` on ComfyUI nodes), sanitize every field with `clean_field_output`, preview editable diffs inline, and commit via sequential in-memory `writePromptField` + single `applyPrompt(..., {structural: true})`. | Single LLM call yields true cross-field consistency; full reuse of all 44 field rules, writing styles, lock/cancel/stale guards, and atomic Undo; zero risk to structural bindings or sibling blocks. Small local models can occasionally emit invalid JSON, handled cleanly via inline error + Retry with zero partial mutation. | **Selected** |
| **2. Raw H3 block text rewrite (parse & splice)** | Ask the LLM for raw H3 lines for the block, preview in one plain textarea, parse with `prompt_fields`, and splice back into `video.prompt`. | Avoids JSON schema, but cues for `Action`, `Camera`, `Lighting`, `Acting`, and `Continuity` are interleaved inside `[Shot N]` rather than contiguous ranges, and raw text invites prefix hallucination, sibling cue bleed, and syntax corruption. | Rejected |
| **3. Route through Story Writer (`WRITER_JOBS`) with a block filter** | Reuse `story_writer.py`'s async job queue to rewrite the clip and extract only the target block. | Heavyweight async polling, higher token overhead, poor fit for inline Compose → Preview → Refine/Try-again UX, and weaker guarantee that untouched blocks remain bit-for-bit identical. | Rejected |

---

## 4. User-Decided Requirements vs. Coordinator Calls

### User-Decided Requirements
1. **Block-level AI enhancement/refinement**: users can enhance/refine an entire prompt block (e.g., `Subjects & references`, `Shots`, `Action`, `Camera`, etc.) in a single AI iteration so all fields in that block stay consistent with one cohesive idea.
2. **Familiar inline workflow**: mirrors the existing single-field AI assist flow (direction + style → preview → Refine / Try again / Accept / Discard).
3. **Granularity on shot-based tabs**: **both** per-`Shot N` triggers and whole-tab ("whole shot page") triggers.
4. **Approach**: Approach 1 (extend `field_assist` with `POST /h3c/prompt/block-assist` + extend `FieldAssistController`).

### Coordinator Calls (for User Audit)
1. **1-shot vs multi-shot tab header**: on shot-based tabs (`Shots`, `Action`, `Camera`, `Effects`, `Lighting`, `Acting`, `Continuity`), each `Shot N` header always has a per-shot block trigger; the tab-level **"All shots"** trigger appears at the top of the tab whenever there are **2 or more shots** (for a 1-shot clip, `Shot 1` sits at the top and is already the whole page, avoiding two identical buttons stacked directly on top of each other).
2. **Clearable vs non-clearable fields**:
   - **Clearable (`""` allowed)**: all 36 `SHOT_FIELDS` cues (`style`, `composition`, `action`, camera/effects/lighting/acting/continuity cues, `scene_sound`), `dialogue_delivery`, `retention_details`, and `overall_soundscape`.
   - **Non-clearable (never blanked by AI)**: `subject_description`, `shot_description`, `dialogue_words`. If the model emits `""` for a non-clearable field that already has content, the backend preserves its `current_value`.
3. **Structural preservation & incomplete draft rows**: block assist only targets fields that can be atomically written via `writePromptField` — existing prompt entries, all visible cue slots (including empty cue inputs ready to populate), a virtual clip-wide `overall_soundscape` target on the `Soundscape` tab when `Include in prompt` is enabled, and structurally complete unsaved draft rows (e.g. a freshly added `<Subject N>` row). Structurally incomplete unsaved draft rows (e.g. a new dialogue missing speaker IDs/language, a new retention missing target/relationship, or a new non-subject definition missing target/source slot) are skipped from block targets so Accept is always 100% atomic.
4. **Duplicate cues & non-manual dialogue**: duplicate cues shown as `"written more than once"` hints are automatically excluded (since no field control is attached), and dialogue fields are included in `Shots` block assist only when `editor.video().dialogue === 'manual'`.
5. **Preview display**: Preview renders editable rows for every field in the block that **changed** (added, updated, or cleared — with a badge `New` / `Updated` / `Cleared`, plus a **Keep** button on cleared rows to restore the original value in one click), along with a muted summary count of unchanged filled fields (`N unchanged fields kept`). If the user edits any preview row, the edited values are sent as `current_value` on **Refine** and written on **Accept**.
6. **Semantic JSON slot keys & token budget**: the backend assigns deterministic semantic keys per field for the LLM prompt (e.g. `camera_position`, `action_2`, `effect_1_motion`, or `shot_2_camera_position` for multi-shot blocks; `subject_1`, `retention_1`, `soundscape`), maps them back to the frontend's opaque `id`s, enforces `response_format` JSON Schema on HTTP, parses via `h3_prompt_ir.parse_json` on both backends, and scales `min_max_length = min(4096, max(1536, 1024 + 128 * len(fields)))`.

---

## 5. Exact Architecture & Contracts

### File Map

| Path | Action | Responsibility |
|---|---|---|
| `h3_continuity/field_assist.py` | **Modify** | Add `BLOCK_INSTRUCTIONS` (10 block keys), semantic slot key assignment, `build_block_prompts(...)`, `build_block_response_format(...)`, `clean_block_output(...)`, and `assist_block(body, *, comfy=None)` sharing `FIELD_ASSIST_LOCK`, `FIELD_INSTRUCTIONS`, `STYLE_SCALE_GUIDANCE`, and `clean_field_output`. |
| `h3_continuity/routes.py` | **Modify** | Register `BLOCK_ASSIST_ROUTE = "/h3c/prompt/block-assist"` (`POST`) and `prompt_block_assist(request)` with `200`/`400`/`409`/`500` handling matching `prompt_field_assist`. |
| `web/h3c_story_client.mjs` | **Modify** | Add `assistPromptBlock(payload, opts)` helper & `StoryClient.assistPromptBlock(...)` targeting `POST /h3c/prompt/block-assist` with `AbortSignal`. |
| `web/h3c_timeline.js` | **Modify** | Expose `assistPromptBlock(payload, opts)` on `TimelineHost` and the editor host adapter (mirroring `assistPromptField` with `captureSnapshotForStory()` and abort guards). |
| `web/h3c_field_assist.mjs` | **Modify** | Extend `FieldAssistController` to manage both single-field (`kind: 'field'`) and block (`kind: 'block'`) sessions in its single active `this.session`: `attachBlock(...)`, live block icon sync on member field edits, multi-field Preview UI (editable rows, `New`/`Updated`/`Cleared` badges, `Keep` restore button, unchanged count), block Compose/Running/Preview/Error flows, and atomic block Accept. |
| `web/h3c_prompt_form.mjs` | **Modify** | Wire block triggers into `PromptFormPanel`: `.h3pf-row-head` per-shot headers and `.h3pf-block-head` tab-level headers, collect target field descriptors for each block, and provide atomic multi-field prompt application (`applyBlockFields(...)`) using sequential `readPromptFields` + `writePromptField` + single `editor.applyPrompt(source, next, {structural: true})`. |
| `tests/python/test_field_assist.py` | **Modify** | Add unit tests for `BLOCK_INSTRUCTIONS`, `build_block_prompts`, `clean_block_output` (JSON schema, `<think>`, flat vs wrapped JSON, clearable vs non-clearable guards, sanitizer delegation, empty/invalid errors), `assist_block`, and `POST /h3c/prompt/block-assist` (`200`/`400`/`409`/`500`/cancel). |
| `tests/js/field_assist.test.mjs` | **Modify** | Add unit tests for block triggers (per-shot + whole-tab on ≥2 shots, clip-wide tabs, omission on single-field/empty/read-only tabs), live `wand`/`sparkles` syncing, block Compose → Running → Preview → Refine / Try again / Accept / Discard / Cancel, `Keep` undo-clear, atomic single-step Undo, stale protection, and leave guards. |

---

### 5.1 Block Catalog & Target Field Collection

#### Supported `block_key` Values (10)

| `block_key` | Tab Title | Scope(s) | Included `field_key`s |
|---|---|---|---|
| `subject_definitions` | Subjects & references | Whole tab (when ≥1 eligible definition row) | `subject_description` (`clearable: false`, `item_label: <Subject N>` / `@slot`) |
| `retention_analysis` | Reference retention | Whole tab (when ≥1 eligible retention row) | `retention_details` (`clearable: true`, `item_label: <Subject N>` / `@slot`) |
| `shots` | Shots | Per `Shot N` (for each shot) + Whole tab (when ≥2 shots) | `shot_description` (`clearable: false`), `style` (`clearable: true`), plus manual dialogue rows' `dialogue_words` (`clearable: false`) and `dialogue_delivery` (`clearable: true`) when `video().dialogue === 'manual'` |
| `detail_action` | Action | Per `Shot N` + Whole tab (when ≥2 shots) | `initial_state`, `trigger`, visible `action` slot(s), `contact`, `reaction`, `physical_response` (all `clearable: true`) |
| `detail_camera` | Camera | Per `Shot N` + Whole tab (when ≥2 shots) | `composition`, `shot_size`, `camera_position`, `camera_movement`, `camera_direction`, `camera_speed`, `camera_amplitude`, `camera_subject`, `focus`, `depth_of_field` (all `clearable: true`) |
| `detail_effects` | Effects | Per `Shot N` + Whole tab (when ≥2 shots) | For each visible Effect `1..count`: `effect_trigger`, `effect`, `effect_motion`, `effect_response` (all `clearable: true`) |
| `detail_lighting` | Lighting | Per `Shot N` + Whole tab (when ≥2 shots) | `lighting`, `light_direction`, `colour_contrast`, `reflections`, `atmosphere`, `materials` (all `clearable: true`) |
| `detail_acting` | Acting | Per `Shot N` + Whole tab (when ≥2 shots) | `gaze`, `expression`, `breathing`, `posture`, `hands` (all `clearable: true`) |
| `detail_continuity` | Continuity | Per `Shot N` + Whole tab (when ≥2 shots) | `continuity`, `recovery`, `end_state` (all `clearable: true`) |
| `overall_soundscape` | Soundscape | Whole tab | Clip-wide `overall_soundscape` (when `Include in prompt` is on; virtual empty slot if not yet created in prompt) + each shot's `scene_sound` (all `clearable: true`) |

*Tabs without block triggers:* `summary` (1 text box), `non_diegetic_music` (1 text box), `existing` (unrecognized fallback text).
*Empty structured tabs:* if `subject_definitions`, `retention_analysis`, or `shots` has 0 eligible target fields, no block trigger is rendered.

---

### 5.2 Backend Contract: `POST /h3c/prompt/block-assist`

Registered in `h3_continuity/routes.py` as `BLOCK_ASSIST_ROUTE = "/h3c/prompt/block-assist"`.

#### Request Schema (JSON)
```json
{
  "block_key": "detail_camera",
  "scope": "shot",
  "shot_number": 1,
  "mode": "enhance",
  "style": "short",
  "feedback": "low handheld push-in starting wide and ending tight on her hands, shallow focus",
  "attempt": 0,
  "fields": [
    {
      "id": "b1:detail_camera:shot-1:0:composition",
      "field_key": "composition",
      "label": "Shot 1 Composition",
      "shot_number": 1,
      "item_index": null,
      "item_label": "",
      "current_value": "",
      "clearable": true
    },
    {
      "id": "b1:detail_camera:shot-1:0:camera_movement",
      "field_key": "camera_movement",
      "label": "Shot 1 Camera movement",
      "shot_number": 1,
      "item_index": null,
      "item_label": "",
      "current_value": "Static Shot",
      "clearable": true
    }
  ],
  "context": {
    "prompt": "detailed_description:\n[Shot 1] ...\nCamera movement: Static Shot",
    "shared_prompt": "",
    "clip_duration": 5.0,
    "carry_frames": 0,
    "shot_timing": { "number": 1, "seconds": 0, "duration": 5.0 },
    "shots_timing": [
      { "number": 1, "seconds": 0, "duration": 5.0 }
    ],
    "cast": []
  },
  "snapshot": {},
  "timeline_id": "12",
  "project_id": "optional-project-id"
}
```

#### Validation Rules (`400 Bad Request` on violation)
- `block_key`: required `str`, must be in `BLOCK_INSTRUCTIONS` (10 keys).
- `scope`: required `"shot"` or `"tab"`. If `scope == "shot"`, `shot_number` must be a positive `int`.
- `mode`: required `"generate"` or `"enhance"`. If `mode == "enhance"`, at least one field in `fields` must have non-empty `current_value.strip()`.
- `style`: optional `"short"` | `"detailed"` | `"elaborate"` (default `"short"`).
- `feedback`: optional `str`, trimmed, capped at `MAX_FEEDBACK_CHARS` (2,000).
- `attempt`: optional non-negative `int` (not `bool`, default `0`).
- `fields`: required non-empty `list[dict]` (max 80 entries). Every entry must have:
  - `id`: non-empty `str`, unique across `fields`.
  - `field_key`: `str` in `FIELD_INSTRUCTIONS`.
  - `label`: optional `str` (defaults to `_display_label(field_key, item_index)`).
  - `shot_number`: optional positive `int` or `None`.
  - `item_index`: optional positive `int` or `None`.
  - `item_label`: optional `str` (default `""`).
  - `current_value`: optional `str` (default `""`).
  - `clearable`: optional `bool` (default `True` for clearable field keys, `False` for `subject_description`, `shot_description`, `dialogue_words`; backend enforces `False` for those three regardless of client flag).
  - `dialogue_meta`: optional `dict` (speakers, identity, language, voiceover, singing) for dialogue fields.
- `context`: required `dict` with `prompt: str`; optional `shared_prompt`, `clip_duration`, `carry_frames`, `shot_timing`, `shots_timing`, `cast`.

#### Prompt Assembly, Schema & Output Sanitization
1. **Semantic Slot Keys**: backend assigns a unique, readable JSON property key to each entry in `fields` (e.g., `camera_position`, `action_2`, `effect_1_motion`, or `shot_2_camera_position` when multiple shots are present, or `subject_1` / `retention_1` / `dialogue_1_words` when disambiguating multiple items with the same `field_key`).
2. **System Prompt**:
   - Role: concise MiniMax H3 block prompt assistant rewriting all fields in `<block_label>` into one internally consistent set.
   - Core H3 rules (`COMPACT_H3_RULES` for `short`; `prompt_guidance.H3_WRITING_RULES` for `detailed`/`elaborate`).
   - Block cohesion guidance from `BLOCK_INSTRUCTIONS[block_key]`.
   - Writing style guidance covering the scales (`token` / `cue` / `narrative`) actually present in `fields`, plus the `dialogue_words` playable-duration cap whenever `dialogue_words` is in `fields`.
   - Compact per-field reference list (only for distinct `field_key`s present in `fields`, including canonical suggestions for suggestion-backed keys).
   - Consistency & clearing rules: populate only the fields that serve the direction/scene (do not pad irrelevant cues); set conflicting clearable cues to `""`; never empty non-clearable fields; return ONLY a JSON object with a `"fields"` map whose keys match the exact slot keys listed.
3. **User Prompt**:
   - `## Target Block`: block label, scope (`Shot N` or `All shots` / clip-wide), and a structured list of target slots showing `- <slot_key> (<label>[, required|, optional/clearable][, dialogue metadata]): <current value or (empty)>`.
   - `## Clip & Shot Timing` (including `shots_timing` for multi-shot tab scope, or `shot_timing` for per-shot scope).
   - `## Shared Prompt` (if non-empty).
   - `## Assigned Cast` (if non-empty).
   - `## Current Clip Prompt` with an inline target marker (`<<< TARGET BLOCK: Shot 1 — Camera >>>` or `<<< TARGET BLOCK: Camera (All shots) >>>`).
   - `## User Steering Feedback` (if non-empty).
   - `## Task`: mode + style-aligned directive for generating or enhancing the block coherently.
4. **Structured Output & `generate_text` Call**:
   - `response_format`: strict JSON Schema object `{"type": "object", "properties": {"fields": {"type": "object", "properties": {<slot_key>: {"type": "string"}, ...}, "required": [...], "additionalProperties": false}}, "required": ["fields"], "additionalProperties": false}` (used on HTTP backends; ignored gracefully by ComfyUI `Generate Text` nodes).
   - `min_max_length = min(4096, max(1536, 1024 + 128 * len(fields)))`.
   - `seed_offset = attempt`, `images = ()`, `require_vision = False`, `chunk_media = None`.
   - Guarded by the same `FIELD_ASSIST_LOCK` and `story_writer.WRITER_JOBS.busy()` (`409 Conflict` if busy).
5. **Output Parser & Sanitizer (`clean_block_output`)**:
   - Extracts JSON via `h3_prompt_ir.parse_json(raw)` (strips `<think>` blocks and markdown fences).
   - Accepts `{"fields": {...}}` (preferred) or a flat `{<slot_key>: ...}` dict if a local model omits the `"fields"` wrapper.
   - Raises `FieldAssistError` if not a JSON object or if zero known slot keys are present.
   - For each requested field:
     - If slot key omitted from response → defaults to `current_value` (unchanged).
     - If value is `None` or whitespace-only `""`:
       - If `clearable` → normalized to `""`.
       - If not `clearable` → preserves `current_value` (never clears required fields).
     - Otherwise → converts to string and runs `clean_field_output(value, field_key, item_index=..., item_label=...)` (stripping echoed prefixes, outer quotes, dialogue tags, etc.; single-line normalization for suggestion fields).
   - Rejects with `FieldAssistError("The AI returned no usable changes for this block. Try again.")` if **all** fields remain empty when `mode == "generate"`, or if **every** field is identical to `current_value` when `mode == "enhance"`.

#### Response Schema (JSON)
- **`200 OK`**:
  ```json
  {
    "ok": true,
    "fields": {
      "b1:detail_camera:shot-1:0:composition": "Close-up",
      "b1:detail_camera:shot-1:0:camera_movement": "Static Shot",
      "b1:detail_camera:shot-1:0:camera_direction": ""
    },
    "backend": "http"
  }
  ```
  `fields` maps every requested frontend `id` to its sanitized proposed string (`""` means empty/cleared).
- **`400` / `409` / `500`**: identical `{ "ok": false, "error": "..." }` error contract and key scrubbing as `/h3c/prompt/field-assist`.

---

### 5.3 Frontend Integration (`web/h3c_field_assist.mjs` + `web/h3c_prompt_form.mjs`)

#### Trigger Placement & Icons
- **Shot header row (`.h3pf-row-head`)**: flex row containing `<strong>Shot N</strong>` on the left and the per-shot block trigger button on the right (`.h3fa-trigger`). Used in `shotCards(...)` and `detailTab(...)`.
- **Tab-level block header row (`.h3pf-block-head`)**: compact flex bar at the top of the tab panel with label (`Subjects & references`, `Reference retention`, `Soundscape`, or `All shots — <Tab title>`) and the tab-level trigger button. Shown:
  - Always on `subject_definitions` and `retention_analysis` when ≥1 eligible field exists;
  - Always on `overall_soundscape` (covers clip-wide `Soundscape` + per-shot `Scene sound`);
  - On `shots` and every `DETAIL_TABS` tab whenever **2 or more shots** exist.
- **Dynamic icon**:
  - `wand` when all member fields are empty → `aria-label="Generate <blockLabel> with AI"`.
  - `sparkles` when any member field is non-empty → `aria-label="Enhance <blockLabel> with AI"`.
  - Live-updated whenever any member field fires `input` (no full form re-render).

#### Inline Block Bar UX & State Machine
Reuses `FieldAssistController`'s exact state machine (`idle` → `compose` → `running` → `preview` / `error`) inside the single `this.session` slot (`kind: 'block'`, keyed by `blockId` such as `${videoId}:block:${blockKey}:shot-${shot}` or `${videoId}:block:${blockKey}:tab`):

- **Bar mount position**: inserted immediately after the block's header element (`.h3pf-row-head` for per-shot, `.h3pf-block-head` for whole-tab) so the user sees Compose, Running, and Preview right where they clicked without scrolling.
- **Compose**: identical row to single-field assist — steering `<input>`, `Short`/`Detailed`/`Elaborate` `<select>` (sharing `this.selectedStyle`), **Generate** / **Enhance** primary button, and **Cancel**.
- **Running**: `Generating|Enhancing|Refining <blockLabel>…` + **Cancel** (aborts request, returns to `compose` or prior `preview`).
- **Preview**:
  - Optional stale warning banner (`STALE_WARNING`, disabling **Accept**) and/or inline Refine/Try-again error banner.
  - `.h3fa-block-preview`: scrollable list of proposed field rows for every member field where `proposed !== original` (preserving tab/shot order):
    - Row header: field label (`Shot 1 Camera position`, `<Subject 1> description`, etc.) + status badge (`New`, `Updated`, or `Cleared`), plus a **Keep** button on `Cleared` rows (restores `original` into the proposal and hides the cleared state).
    - Editable control: `<input type="text">` (with datalist suggestions if suggestion-backed) or `<textarea rows="2">` prefilled with the proposed value (hidden/replaced with strikethrough preview of old value when cleared, unless the user clicks **Keep** or edits it). Typing updates `session.proposals[id]` live.
  - Muted count note when unchanged filled fields exist: `N unchanged field(s) kept`.
  - Follow-up row (`[ Optional refinement… ] [ Short ▾ ]`) + action row (`[ Accept ] [ Refine ] [ Try again ] [ Discard ]`).
  - **Refine**: requires non-empty follow-up feedback; sends `mode: 'enhance'` with each member field's `current_value` set to `session.proposals[id]` (carrying user edits from Preview).
  - **Try again**: re-runs from `session.originalValues` with `session.initialMode`, `session.initialFeedback`, and `attempt: ++session.attempt`.
  - **Discard / Esc**: closes bar without modifying the prompt and returns focus to the block trigger button.

#### Atomic Multi-Field Accept (`PromptFormPanel.applyBlockFields`)
When the user clicks **Accept** on a block preview:
1. Verify `video.id === session.videoId && video.prompt === session.expectedSource && !editor.readOnly?.length`. If stale, mark `session.stale = true` and re-mount Preview (keeping proposed values copyable, disabling **Accept**).
2. Compute `next` starting from `source = video.prompt`, iterating over each member field whose proposed value differs from its original value:
   - Re-parse `readPromptFields(next, {tags})` before each write so character offsets stay exact after earlier writes shift the string.
   - Apply the field via `writePromptField(next, ..., {tags})`:
     - **Cue**: locate live cue by `(section, shot, key, index)` (handling repeatable `Action` singleton promotion `null` → `1` if a sibling numbered `Action 2` was written first); write `{key, index, text}` (empty `text` removes the cue line cleanly).
     - **Narrative**: locate live `kind === 'narrative'` for `shot`; write `{text}` (preserves `[Shot N]` and `At mm:ss.mmm,`).
     - **Dialogue**: locate live `kind === 'dialogue'` by ordinal within `shot`; update `{...entry.value, text}` or `{...entry.value, delivery}`.
     - **Definition**: locate live `kind === 'definition'` by target/ordinal in `subject_definitions` (or `entry: null` for a structurally complete `newRow`); write `{...value, description}`.
     - **Retention**: locate live `kind === 'retention'` by ordinal in `retention_analysis`; write `{...value, detail}`.
     - **Overall soundscape**: locate existing `overall_soundscape` entry (or `entry: null` if creating the section from the virtual empty slot); write `{text}`.
   - If any `writePromptField` call throws, abort Accept without touching `video.prompt`, set `session.error = err.message`, and re-mount Preview so the user can fix or discard.
3. If `next === source`: close the session cleanly without pushing an undo step.
4. Otherwise:
   - Call `editor.flushTyping?.()`.
   - If any updated field belongs to an Advanced detail tab (`pinAdvanced`), set `this.advancedPins.set(video.id, true)`.
   - Call `editor.applyPrompt(source, next, {structural: true})` — **one single atomic commit and one-step `Ctrl+Z` Undo**.
   - Clear any committed `newRows` / `drafts` keys that were written into `next`, close the assist session, call `this.render()`, and restore focus to the block trigger button.

---

### 5.4 What's Left to the Builder
- Exact CSS styling and dark-theme tokens for `.h3pf-row-head`, `.h3pf-block-head`, `.h3fa-block-preview`, and status badges (`New` / `Updated` / `Cleared`).
- Exact wording of the 10 `BLOCK_INSTRUCTIONS` cohesion strings within the rules above.
- Internal helper factoring inside `field_assist.py`, `h3c_field_assist.mjs`, and `h3c_prompt_form.mjs`.

---

## 6. Testing & Verification Strategy

### Python Unit Tests (`tests/python/test_field_assist.py`)
1. `BLOCK_INSTRUCTIONS` coverage (all 10 block keys) and semantic slot key uniqueness across single-shot, multi-shot, repeatable `Action`, numbered `Effect N`, dialogue, and multi-subject blocks.
2. `build_block_prompts`: verifies `generate` vs `enhance`, `short`/`detailed`/`elaborate` style rules, `dialogue_words` duration cap, `response_format` JSON schema structure, and `min_max_length` scaling.
3. `clean_block_output`: verifies wrapped `{"fields": {...}}` and flat `{...}` parsing, `<think>` / fenced JSON extraction, per-field sanitization (prefix/quote stripping, single-line tokens), clearable `""` handling, non-clearable protection (never clears existing `subject_description` / `shot_description` / `dialogue_words`), omitted-key preservation, and `FieldAssistError` on invalid JSON / zero known keys / no-op replies.
4. `POST /h3c/prompt/block-assist` route contract: `200` on both `comfy_node` and `http` backends, `400` on validation errors, `409` on busy `FIELD_ASSIST_LOCK` or `WRITER_JOBS.busy()`, `500` on upstream errors with key scrubbing, and lock release on `asyncio.CancelledError`.

### JavaScript Unit Tests (`tests/js/field_assist.test.mjs`)
1. Trigger placement & visibility: per-shot triggers on all shot tabs, tab-level trigger on clip-wide tabs and on shot tabs when ≥2 shots (omitted when 1 shot, omitted on `Summary` / `Background music` / `Existing text` / empty `Subjects & references` / read-only / no AI).
2. Dynamic `wand`/`sparkles` icon toggling on member field edits.
3. Block state machine: Compose → Running → Preview (`New` / `Updated` / `Cleared` badges, editable inputs, `Keep` button on cleared fields, unchanged count) → Refine (sends edited preview values) → Try again (resets to original values with incremented `attempt`) → Discard / Cancel / Esc / Error recovery.
4. Atomic multi-field Accept: updates/adds/clears multiple cues in one `applyPrompt(..., {structural: true})` call (1-step Undo), preserves `[Shot N]` timestamps, Cast links, `@slots`, dialogue speakers/language, handles repeatable `Action` and numbered `Effect N`, pins Advanced when populating an empty detail tab, handles `Soundscape` creating `overall_soundscape:` + updating `Scene sound` together.
5. Stale protection, single-active-session mutual exclusion between field assist and block assist, clip/tab switch cancellation, and `hasDrafts()` / `canLeave()` / `discardDrafts()`.

### Final Verification Commands
```bash
node tools/module_versions.mjs --write
node tools/module_versions.mjs --check
node tests/run.mjs
git diff --check
```
