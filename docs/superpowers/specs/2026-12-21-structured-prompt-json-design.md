# Structured Prompt JSON Schema (`prompt_spec` v1) & Deterministic MiniMax-H3 Prose Compiler — Design Spec

**Date:** 2026-12-21
**Status:** Ready for sign-off (Approach A + Model 1 + UX choices `1.A`/`2.1` + all 7 cold builder-check resolutions incorporated)
**Branch / Worktree:** `feat/structured-prompt-json` (branched from `feat/join-bridges` @ `c3b48e8`)
**Scope:** Replace raw `Key: Value` cue-line string patching with a persisted, typed JSON schema (`box.prompt_spec` & `layer.prompt_spec`, version 1) as the authoritative source of truth, compiled deterministically in both Python (`h3_continuity/prompt_spec.py`) and JavaScript (`web/h3c_prompt_spec.mjs`) into clean, natural MiniMax-H3 shot prose with zero `Key: Value` cue leakage, live contradiction linting, read-only compiled `Raw text` preview, explicit `Detach to raw text` / 1-click `Convert to Structured JSON`, Story Writer & AI Assist alignment, and full MCP/docs/skills parity.

---

## 1. Intent & Why

Today, Advanced clip prompts in H3 Continuity Studio suffer from three coupled architectural defects verified in both frontend (`web/`) and backend (`h3_continuity/`):

1. **Contradictory prose left behind on single-field edits:**
   - `h3_continuity/story_writer.py:310-435` (`_build_clip_structured_format`) already asks the LLM for a rich 6-group JSON object (`action`, `camera`, `effects`, `lighting`, `acting`, `continuity`), **and** a freeform `shot.description` plus `summary.text`.
   - `compile_structured_clip_prompt()` (`story_writer.py:2793-3028`) immediately flattens that JSON into a raw string containing **both** `[Shot N] <description>` prose **and** appended `Key: Value` cue lines (`Composition:`, `Camera movement:`, `Initial state:`, etc.), writes only `box["prompt"]` (`story_writer.py:3690`), and **discards the JSON**.
   - Later, when a user opens `CameraPickerModal` (`web/h3c_prompt_form.mjs:430-474`) or edits any Advanced field, `applyBlockFields` / `writePromptField` (`web/h3c_prompt_fields.mjs:207-239`) only patches `Key: Value` lines *below* the shot's leading `narrative` range (`h3c_prompt_fields.mjs:99-102`) and never touches `summary:`. The original prose camera/lighting/action phrasing stays directly above the updated cues, creating silent contradictions (e.g., `summary:` saying *"low-angle tracking shot"*, `[Shot 1]` prose saying *"high aerial overview"*, and appended cues saying `Composition: Fisheye low` + `Camera position: High aerial` + `Depth of field: Deep focus` + `Focus: Rack focus`).
2. **Raw `Key: Value` cue lines leak verbatim into Qwen3-VL / MiniMax-H3:**
   - The render path `box.prompt` → `assemble_prompt()` (`timeline.py:1723-1736`) → `plan_box()` (`timeline.py:2103`, where `rewrite()` only substitutes `@imageN`/`@videoN`/`@audioN` tags) → `timeline_node.py:3856-3862` → `conditioning.encode()` (`conditioning.py:63-129`) passes `plan.prompt` **verbatim** to `MiniMaxH3ImageToVideo.execute` (`conditioning.py:96`) and `MiniMaxH3ReferenceToVideo.execute` (`conditioning.py:114`).
   - Nothing compiles or strips `Initial state:`, `Camera movement:`, `Camera amplitude:`, `Lighting:`, or `End state:` labels before conditioning. Meanwhile, the codebase's existing clean prose compiler (`h3_prompt_compile.py:215-424`) is only used by Managed API `semantic_boxes` (`timeline_prepare.py:518-539`), has a coarse schema lacking causal Action/Camera/Lighting/Acting fields, and is completely bypassed by native Studio boxes.
3. **Fragile UI state & non-persistent `Advanced` mode:**
   - `web/h3c_prompt_form.mjs:78,84-121,893-894` derives `Advanced` dynamically from regex presence of `Key: Value` lines plus in-memory `advancedPins` / `advancedKept`. Toggling `Advanced` OFF confirms and **deletes** cue lines from `box.prompt` (stashing them only in ephemeral JS memory, lost on reload), duplicate `Key:` lines lock out editing (`h3c_prompt_form.mjs:440-449,596`), and pure prose appears completely blank across all detail tabs.

**Core Design Thesis:** Treat each clip's prompt as a **typed JSON schema (`prompt_spec` v1)** structured directly around the MiniMax-H3 shot composition formulas:

```text
Shot         ≈ current composition + subject state + action chain + camera chain
               + environmental/physical feedback + lighting change + sound/dialogue

Action chain ≈ initial state → trigger → primary action → displacement/momentum
               → contact or reaction → final state

Camera chain ≈ camera position → movement & direction → speed → amplitude
               → subject followed → focus / depth-of-field result
```

Because `prompt_spec` has **no redundant `shot.description` prose** and keeps `summary` camera-free, changing any single field deterministically recompiles the entire shot into natural, label-free MiniMax-H3 prose with zero contradicting leftovers.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
1. **Authoritative persisted `prompt_spec` v1 on boxes & layers:** Store structured prompt JSON directly on `box.prompt_spec` and `layer.prompt_spec` gated by `"structured-prompts-1"` in `timeline.requires`.
2. **Single deterministic prose compiler shared across Python & JS:** Implement `h3_continuity/prompt_spec.py` and `web/h3c_prompt_spec.mjs` with zero third-party dependencies and **byte-identical output** enforced by shared JSON golden fixtures (`tests/fixtures/prompt_spec_golden.json`).
3. **Clean MiniMax-H3 prose — zero `Key: Value` cue leakage:** Compile `prompt_spec` into canonical MiniMax-H3 sections (`subject_definitions:`, `summary:`, `retention_analysis:`, `detailed_description:` / `integrated_multimodal_description:`, `overall_soundscape:`, `non_diegetic_music:`) with pure natural-language shot prose inside `[Shot N]`.
4. **Model 1 (`JSON authoritative`) editing UX:**
   - Brand-new empty clips (`prompt === ""`, no `prompt_spec`) stay lightweight raw until first edit in `Sections`, Visual Camera Picker apply, or Story Writer run (which auto-initializes `prompt_spec` v1), while typing directly into `Raw text` on a blank clip keeps it raw without needing `Detach`.
   - `Sections` edits `prompt_spec` fields directly and recompiles `box.prompt` atomically on every edit (single undo step).
   - `Raw text` displays the live **read-only compiled MiniMax-H3 prompt** (exact text H3 receives, including live continuation `carry_ms`) with **Copy**, **Edit in Sections**, and explicit **Detach to raw text**.
   - Non-empty legacy raw-text clips remain 100% readable/editable and offer 1-click **Convert to Structured JSON** (deterministic) plus optional **Decompose with AI** for pure-prose clips.
5. **Non-destructive persisted `Advanced` toggle:** Persist `prompt_spec.advanced: bool` on disk. Toggling `Advanced` OFF hides all 6 detail tabs, shows a compact 3-field Shot card (`Subject / Scene`, `Main Action`, `Camera summary bar + Picker`, plus Dialogue & Scene sound), and compiles concise prose without deleting stored advanced fields; toggling back ON restores full compiled detail with zero data loss across reloads.
6. **Live contradiction & CFG=1 linting:** Warn (non-blocking) on framing-height vs camera-position clashes, deep-focus vs rack/shallow-focus clashes, camera phrasing leaking into `summary`, static-camera motion clashes, unbound `<Subject N>`, and `lint_screen_fx` CFG=1 triggers.
7. **End-to-end alignment:** Update `timeline.py` / `layers.py` (authoritative backend recompile), all 3 project save routes, `story_writer.py`, `story_bible.py`, `still_continuity.py`, `still_prompt_preparation.py`, `field_assist.py`, `prompt_fields.py`, `CameraPickerModal` (`framingId` recall + direct binding), `h3c_cast.mjs`, `h3c_shot_split.mjs`, `timeline_api/contracts.py`, MCP tools, `coverage.json`, `docs/MCP.md`, `guide/`, and `skills/h3-continuity-*/SKILL.md`.

### Non-Goals
- **No changes to Managed API `semantic_boxes` (`h3_prompt_ir.py`, `h3_prompt_schema.py`, `h3_prompt_compile.py`):** Existing external Managed API callers using top-level `semantic_boxes` continue working identically (with an explicit mutual-exclusion error if combined with `box.prompt_spec` on the same box).
- **No new ComfyUI nodes:** `H3ContinuityExtension.get_node_list()` (`h3_continuity/extension.py`) and `coverage.json["nodes"]` remain unchanged.
- **No silent bulk auto-migration of saved timelines on load:** Existing raw-text timelines open untouched in raw-text mode until the user clicks **Convert to Structured JSON** or generates/expands clips with Story Writer.
- **No changes to Join Bridges (`bridges[].prompt`) or Stills (`still_prompt`) schemas in v1:** Scoped to `box.prompt_spec` and `layer.prompt_spec`.

### Anti-Goals
- **Never emit `Key: Value` cue lines inside compiled `[Shot N]` blocks** (no `Composition:`, `Initial state:`, `Camera movement:`, `Lighting:`, `End state:`, `Scene sound:`, or `Dialogue:` prefixes in compiled MiniMax-H3 prose).
- **Never keep a redundant freeform `shot.description` / `shot.narrative` field inside `prompt_spec` v1:** Duplicating narrative beside structured fields is the exact root cause of prose-vs-cue contradictions.
- **Never allow stale `box.prompt` text to reach MiniMax-H3 when `box.prompt_spec` is present:** Backend `timeline.parse()` / `assemble_prompt()` and host save endpoints always recompile authoritatively from `prompt_spec`.
- **Never silently overwrite or delete user raw prose without visibility:** Legacy raw prompts keep full read/write support until explicitly converted; hybrid conversion surfaces any dropped overlapping legacy narrative with instant undo.
- **Never import ComfyUI, `torch`, `folder_paths`, `av`, or `h3_continuity` inside `mcp_adapter/`:** Preserve strict adapter isolation and offline resilience.

---

## 3. Constraints

1. **Zero-dependency pure Python & vanilla ES modules:**
   - `h3_continuity/prompt_spec.py` uses Python stdlib only (`copy`, `json`, `re`, `functools`).
   - `web/h3c_prompt_spec.mjs` uses zero external packages, runs in both browsers and `node --test` (`tests/web/fake_dom.mjs`), and is cache-busted by `tools/module_versions.mjs` (`?v=<hash>`).
2. **Byte-for-byte cross-language parity:**
   - Both compilers (`compile_prompt_spec` / `compilePromptSpec`), deterministic converters (`raw_to_prompt_spec` / `rawToPromptSpec`), and contradiction linters (`lint_prompt_spec` / `lintPromptSpec`) MUST pass a single shared fixture suite (`tests/fixtures/prompt_spec_golden.json`) executed by both `python -m unittest` and `node --test`.
3. **Downstream MiniMax-H3 pipeline compatibility:**
   - Compiled prose MUST preserve exact `@imageN` / `@videoN` / `@audioN` / `<Subject N>` / `<d>[Language] ...</d>` tokens and canonical H3 section headers so `timeline.py:join_prompts` (`:1739-1747`), `rewrite` (`:1883-1902`), `timed_text.insert` (`:2113`), `dialogue.insert` (`:2114`), `scene_maps.insert` (`:1734`), `visual_memory.box_prompt` (`timeline_node.py:3856`), `h3_prompt_validate.lint_continuation_pair` (`:904-920`), and `conditioning.encode` (`conditioning.py:63-129`) require zero special-casing.
4. **MCP, `coverage.json`, docs & shipped-skill parity (`AGENTS.md` / `.agents/skills/h3-mcp-parity/SKILL.md`):**
   - Every new or changed HTTP route MUST be classified in `h3_continuity/agent_api/coverage.json` and wired to a typed `@studio_tool` with declared `routes`.
   - Every shipped `skills/h3-continuity-*/SKILL.md` MUST stay comfortably under `12,500` bytes (`skills/h3-continuity-api`: 10,623 B; `story`: 11,038 B; `editing`: 10,677 B; `video`: 9,896 B today).
   - Verification requires `node tests/run.mjs`, `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`, `node tools/module_versions.mjs --check`, and `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site`.

---

## 4. Approaches Considered

| Approach | Summary | Trade-offs | Decision |
| --- | --- | --- | --- |
| **A. Persisted `prompt_spec` v1 JSON + Shared Deterministic Python/JS Compiler (Model 1: JSON authoritative)** | Persist `box.prompt_spec` / `layer.prompt_spec` (`requires: ["structured-prompts-1"]`); compile deterministically in both Python and JS to clean natural MiniMax-H3 prose stored in `box.prompt`; `Raw text` tab shows read-only compiled preview + explicit `Detach to raw text`; legacy raw clips offer 1-click `Convert to Structured JSON` (+ optional AI decompose). | Adds one mirrored compiler module (~350–450 LOC each in Python & JS) locked by shared golden fixtures, but guarantees instant 0ms UI feedback, zero contradictions by construction, zero `Key: Value` leakage to H3, full offline determinism, and clean undo/redo. | **Selected** (User choice: Approach A + Model 1) |
| **B. Server-only compiler (Python compiles on HTTP round-trip)** | Store `prompt_spec` on `Box`, but compile prose only on backend via HTTP calls from the browser. | Eliminates JS mirror, but breaks offline/headless `web/` unit tests, introduces network latency and race conditions on every keystroke in `PromptFormPanel`, and breaks `web/h3c_timeline_model.mjs` synchronous `serialize()`. | Rejected |
| **C. Rewrite & expand Managed-API `semantic_boxes` (`h3_prompt_schema.py` / `h3_prompt_compile.py`) for everything** | Expand the strict Managed-API `semantic_boxes` schema (currently locked to a 20-value `CAMERAS` enum and `h3_prompt_validate.py`'s 977-line contract) to carry all 6 Advanced groups and replace Studio's prompt system directly. | Unifies Managed API and Studio into one schema, but carries a much higher blast radius and risks breaking existing Managed API v1 contracts/tests/strict enums (`semantic_for()` forbids `box.prompt` alongside `semantic_boxes`). | Rejected |

**Why Model 1 (`JSON authoritative` + Compiled Preview + Detach/Convert) was chosen over bidirectional raw-text round-tripping:**
Natural compiled prose intentionally omits `Key: Value` delimiters, so arbitrary freehand edits inside compiled prose cannot be losslessly parsed back into 30+ causal subfields without fragile heuristics or an LLM. Keeping `Raw text` as a transparent read-only compiled preview — with one-click **Detach to raw text** when a user explicitly wants freehand control and one-click **Convert to Structured JSON** for legacy clips — gives total clarity on what MiniMax-H3 actually receives while guaranteeing structured edits never drift.

---

## 5. `prompt_spec` v1 JSON Schema

### 5.1 Persistence & Feature Gating

- **Timeline feature token:** `"structured-prompts-1"` (`STRUCTURED_PROMPTS_FEATURE`).
  - Registered in `h3_continuity/timeline.py:REQUIRES` (`:58-59`) and `web/h3c_timeline_model.mjs:OWN_FEATURES` (`:997`).
  - Automatically added to `timeline.requires` iff at least one box OR layer carries a non-null `prompt_spec`; automatically pruned when none do.
- **Attachment points:**
  - `timeline.boxes[i].prompt_spec`: `PromptSpecV1 | omitted` (never `null` when serialized; omitted on legacy/detached clips).
  - `timeline.boxes[i].layers[j].prompt_spec`: `PromptSpecV1 | omitted` (layers support the exact same schema via `h3_continuity/layers.py:FIELDS` and `web/h3c_layers.mjs:LAYER_FIELDS`).
  - `box.prompt` / `layer.prompt` ALWAYS remains populated with the compiled MiniMax-H3 prose string so all downstream readers (`takes`, `timeline_node`, preview cards, exports, diff views, search) immediately see the compiled prompt without needing to run the compiler.

### 5.2 Top-Level Object (`PromptSpecV1`)

| Field | Type | Default | Semantics & Constraints |
| --- | --- | --- | --- |
| `version` | `int` (const `1`) | `1` | Required schema version discriminator. |
| `advanced` | `bool` | `false` | Persisted Advanced mode toggle. Controls whether full causal/detail subfields are rendered in UI and included in compiled prose; **toggling `false` never deletes stored subfields**. |
| `mode` | `"auto" \| "base" \| "full_ref"` | `"auto"` | Controls section wrapper. `"auto"` selects `full_ref` (`detailed_description:`) iff any of `subject_definitions`, `summary` / `task_types`, or `retention_analysis` is non-empty; otherwise `base` (`integrated_multimodal_description:`). **`alignment` alone NEVER triggers `full_ref`** (base-mode FLF2VA clips carry leading `alignment` lines with `integrated_multimodal_description:`). |
| `task_types` | `list[str]` | `[]` | Canonical H3 summary task tags (e.g. `["reference generation"]`, `["keyframe completion", "reference generation"]`, `["audio reference"]`). Emitted as `[a + b] ` prefix on `summary:`. |
| `subject_definitions` | `list[SubjectDef]` | `[]` | Each `{ target: "<Subject N>" \| "<Picture N>" \| "<Video N>" \| "<Audio N>", description: str, sources: list[{slot: str, role: str}] }`. Aligns with existing codebase convention (`prompt_fields.py:44,264`, `h3c_prompt_form.mjs:824-825`, `story_writer.py:1453`): bare `slot` without `@` (e.g. `"image1"`) and bare `role` without `"reference"` suffix (e.g. `"appearance"`, `"environment"`, `"clothing"`, `"voice"`, or `""`). `normalize_prompt_spec` strips any accidental leading `@` on `slot` or trailing `" reference"` on `role`. |
| `summary` | `str` | `""` | **Camera-free** 1–2 sentence clip intent summary using `<Subject N>` labels. Linted against camera-framing/motion leakage (`summary_camera_leak`). |
| `retention_analysis` | `list[RetentionEntry]` | `[]` | Each `{ target: str, shots: list[int], scope: str, relationship: str, detail: str }`. |
| `alignment` | `list[str]` | `[]` | Optional verbatim unheadered leading alignment preamble lines (e.g. `"How the reference pictures align with the target video — ..."` / `"For the target video, ..."`), emitted **before** the first section header to match `h3_prompt_compile.py:354-358`, `h3c_prompt_sections.mjs:34-45`, and `prompt_fields.py:98-106`. |
| `style` | `str` | `""` | Clip-level visual style sentence (live-action look, lighting register, texture — clean full-frame, CFG=1 safe). |
| `shots` | `list[ShotSpec]` | `[defaultShot(1)]` | Required non-empty ordered list (`minItems: 1`). Shot `number` is `1..N`. |
| `overall_soundscape` | `str` | `""` | Clip-wide ambient & physical sound summary (compiles to `"N/A"` when empty). |
| `non_diegetic_music` | `str` | `""` | Audience-only score description (compiles to `"N/A"` when empty). |

### 5.3 Per-Shot Object (`ShotSpec`) — Zero Redundant `description`

Every `ShotSpec` omits any freeform `description` / `narrative` field and organizes all visual/audio direction directly into the user's Shot, Action chain, and Camera chain formulas:

```json
{
  "number": 1,
  "start_ms": 0,
  "transition": "",
  "style": "",
  "composition": {
    "framing_id": "",
    "shot_size": "",
    "framing": ""
  },
  "subject_state": {
    "summary": "",
    "gaze": "",
    "expression": "",
    "breathing": "",
    "posture": "",
    "hands": ""
  },
  "action_chain": {
    "initial_state": "",
    "trigger": "",
    "primary_action": "",
    "additional_actions": [],
    "displacement": "",
    "contact_or_reaction": "",
    "final_state": ""
  },
  "camera_chain": {
    "movement_id": "",
    "variant_id": "",
    "position": "",
    "movement": "",
    "direction": "",
    "speed": "",
    "amplitude": "",
    "subject_followed": "",
    "focus": "",
    "depth_of_field": ""
  },
  "environment_feedback": {
    "physical_response": "",
    "effects": [
      { "trigger": "", "effect": "", "motion": "", "response": "" }
    ]
  },
  "lighting": {
    "lighting": "",
    "light_direction": "",
    "colour_contrast": "",
    "reflections": "",
    "atmosphere": "",
    "materials": ""
  },
  "continuity": {
    "continuity": "",
    "recovery": ""
  },
  "dialogue": [
    {
      "speakers": ["S1"],
      "identity": "<Subject 1>",
      "language": "English",
      "text": "",
      "delivery": "",
      "voiceover": false,
      "singing": false,
      "from_previous": false,
      "to_next": false,
      "cutoff": false
    }
  ],
  "scene_sound": ""
}
```

#### Key Schema Design Calls
1. **Single canonical `final_state` (`action_chain.final_state`):** Eliminates the legacy overlap between Action's ending and `Continuity → End state`. `continuity` owns strictly cross-shot/cross-clip carryover (`continuity`) and motion settling (`recovery`), while `Continuity` tab displays a synced/linked view of `action_chain.final_state`. Legacy `End state:` converts into `action_chain.final_state`. *(design call)*
2. **`depth_of_field` placed inside `camera_chain` alongside `focus`:** Matches the exact Camera chain formula (`... → subject followed → focus / depth-of-field result`) and eliminates any split between `composition` and `camera_chain`. When `CameraPickerModal` applies a framing preset that specifies `cues.depth_of_field` or `cues.camera_position`, those write directly into `camera_chain.depth_of_field` / `camera_chain.position`. *(design call)*
3. **`additional_actions: list[str]` beside `primary_action: str`:** Preserves the clean 6-step Action chain for the 95% single-primary-action case while losslessly preserving multi-action legacy clips (`Action 1:`, `Action 2:`, `Action 3:`). *(design call)*
4. **Catalog IDs (`framing_id`, `movement_id`, `variant_id`) stored as permissive strings & lowercase `speed`/`amplitude` enums:**
   - `framing_id`, `movement_id`, `variant_id` are validated as **permissive strings** (`str`, max 64 chars, `""` when custom) rather than rejected against `h3c_camera_catalog.mjs` — keeping `h3_continuity/prompt_spec.py` free of circular catalog dependencies and forward-compatible with future catalog additions. `CameraPickerModal.open()` (`web/h3c_camera_picker.mjs:435`) will be updated to read `initialSelection.framingId` directly (matching existing `movementId` handling at `:436-445`) before falling back to cue matching.
   - `camera_chain.speed` is normalized case-insensitively to canonical lowercase enum `"" | "slow" | "normal" | "fast"`, and `camera_chain.amplitude` to `"" | "small" | "normal" | "large"` (accepting `"Slow"`/`"Large"` on input and normalizing to lowercase, matching `timeline.py:_bridge_camera:796-799`; rejecting non-enum values in `validate_prompt_spec`). *(design call)*
5. **`start_ms` as clip-local nonnegative integer milliseconds (`0` for Shot 1):**
   - Stores **clip-local milliseconds** (invariant across `cut` toggles and `context_frames` changes; Shot `number >= 2` requires strictly increasing `start_ms > 0`; `transition` is `"" | "cut" | "continue"`).
   - On continuing clips (`cut: false`), the compiler adds the live continuation offset `carry_ms = round(carried * 1000 / FPS)` when formatting `At MM:SS.mmm,` (matching `web/h3c_prompt_shots.mjs:31-34,55` and `timeline.py:1275`), avoiding stale timestamps whenever `cut` or `context_frames` changes. *(design call)*
6. **Token preservation:** Every string field preserves `@imageN`, `@videoN`, `@audioN`, `<Subject N>`, and dialogue `<d>[Language] ...</d>` tokens verbatim; validation rejects unknown top-level/shot keys only in strict mode (`validate_prompt_spec`) while `normalize_prompt_spec` fills missing optional keys with typed empty defaults for forward compatibility.

---

## 6. Shared Deterministic Prose Compiler (`prompt_spec.py` ↔ `h3c_prompt_spec.mjs`)

Both `h3_continuity/prompt_spec.py:compile_prompt_spec(spec, *, carry_ms=0)` and `web/h3c_prompt_spec.mjs:compilePromptSpec(spec, { carryMs = 0 } = {})` implement the exact algorithm below. (`carry_ms` defaults to `0` for fresh clips, standalone snapshots, and saved `box.prompt`; continuing clips with `cut: false` pass live `carry_ms = round(carried * 1000 / FPS)` during `assemble_prompt` / `plan_box` and Studio `Raw text` preview.)

### 6.1 Text Normalization & Punctuation Primitives

- **`clean_line(s)`**: Coerce non-string to `""`, normalize `\r\n`/`\r`/`\n` and consecutive whitespace (`/[ \t\r\n]+/g`) to a single ASCII space `" "`, strip leading/trailing whitespace.
- **`sentence(s)`**: `t = clean_line(s)`. If empty, return `""`. If `t` already ends with `.`, `!`, `?`, or `</d>`, return `t`; otherwise return `t + "."`.
- **`strip_end_punct(s)`**: `clean_line(s)` with trailing `[.!?]+$` removed (used when assembling clauses inside a single compound sentence).
- **`clause_lower(s)`**: Deterministic safe lowercasing for joining a non-initial clause after a comma: lowercase `s[0]` **only if** `s` matches `/^[A-Z][a-z]/` AND does **not** start with `<Subject`, `<Picture`, `<Video`, `<Audio`, `@`, or `"I "`, AND its first word (case-insensitive) is in a small fixed closed set of leading framing/clause starters: `{"a", "an", "the", "low", "high", "wide", "tight", "close", "medium", "full", "extreme", "macro", "centered", "symmetrical", "over", "from", "framed", "looking", "angled", "positioned", "moving", "tracking", "pushing", "pulling", "sweeping", "gliding", "orbiting", "tilting", "panning", "drifting", "rising", "descending", "following", "keeping", "holding", "focusing", "racking", "shallow", "deep", "soft", "crisp", "sharp", "natural", "dim", "bright", "warm", "cold", "cool"}`. Otherwise preserve casing verbatim (protects proper names like `"Nadia"`). *(design call)*

### 6.2 Top-Level Section Assembly

1. Determine `is_full_ref`:
   - `mode == "full_ref"` → `True`
   - `mode == "base"` → `False`
   - `mode == "auto"` → `True` iff any of `subject_definitions` (with non-empty description), `summary` / `task_types`, or `retention_analysis` (with non-empty target & relationship) is present. **`alignment` does NOT trigger `full_ref`.**
2. Emit sections in exact canonical order, joined by `"\n\n"`:
   - **Unheadered `alignment` preamble** (if `alignment` is non-empty): emitted FIRST with **no section header** (verbatim cleaned lines joined by `"\n"`), matching `h3_prompt_compile.py:354-358`, `web/h3c_prompt_sections.mjs:34-45`, `prompt_fields.py:98-106`, `timeline.py:1252-1256,1741-1742`, and `web/h3c_shot_split.mjs:110-113`.
   - **`subject_definitions:`** (if non-empty): for each item with non-empty `description`:
     - `desc = re.sub(r"^is\s+", "", clean_line(item.description), flags=I)`
     - For each `src` in `item.sources` with non-empty `slot` (bare slot ID `image1`/`video1`/`audio1`, stripping any accidental `@`):
       - non-empty `role` → `f"; {clean_line(src.role)} reference: @{slot}"` (e.g. `"; appearance reference: @image1"`)
       - empty `role` → `f"; reference: @{slot}"` (matches `prompt_fields.py:44,264` `SOURCE` regex & `h3c_prompt_fields.mjs:132,159`!)
     - Line: `f"{clean_line(item.target)} is {desc}{sources_suffix}"`.
   - **`summary:`** (if `is_full_ref` and (`summary` or `task_types`)):
     - `tasks = [clean_line(t) for t in task_types if clean_line(t)]`
     - `prefix = f"[{' + '.join(tasks)}] "` if `tasks` else `""`
     - Line: `f"{prefix}{clean_line(summary)}".strip()`.
   - **`retention_analysis:`** (if non-empty): for each item with non-empty `target` and `relationship`:
     - `shots_str = ", ".join(f"[Shot {n}]" for n in sorted(set(valid_positive_ints)))`
     - `where = f"{'appears in ' if target.startswith('<Subject ') else ''}{shots_str}{' ' + scope if scope else ''}".strip()` if `shots_str` else `scope`
     - Line: `f"{target}{f' ({where})' if where else ''}: {relationship}{f' - {detail}' if detail else ''}"`.
   - **`detailed_description:`** (if `is_full_ref`) OR **`integrated_multimodal_description:`** (if base):
     - If `is_full_ref` and `clean_line(spec.style)`: emit `sentence(spec.style)` as first line before `[Shot 1]`.
     - Emit each compiled `[Shot N]` block joined by `"\n"`.
   - **`overall_soundscape:`**: `clean_line(spec.overall_soundscape) or "N/A"`.
   - **`non_diegetic_music:`**: `clean_line(spec.non_diegetic_music) or "N/A"`.
   - *(Note on shared-prompt header insertion: harden `timeline.py:join_prompts` (`:1741`) and `web/h3c_timeline_model.mjs:assemblePrompt` to also recognize `"summary:"`, `"retention_analysis:"`, and `"detailed_description:"` starts so shared `timeline.prompt` always inserts cleanly before `[Shot 1]` even when `subject_definitions` is empty.)*

### 6.3 Per-Shot Natural Prose Compilation (`advanced: true` vs `advanced: false`)

Each shot compiles to a single clean paragraph line starting with its `[Shot N]` header, with sentences separated by single spaces (matching `h3_prompt_compile.py:349-351` so `promptSections()` and `lint_continuation_pair()` slice every shot cleanly). *(design call)*

Exact assembly order inside `[Shot N]`:

| # | Formula Component | Included when `advanced: false` | Included when `advanced: true` | Deterministic Compilation Rule |
| --- | --- | --- | --- | --- |
| 0 | **Header** | Always | Always | Shot 1: `[Shot 1]`. Shot `N ≥ 2`: `[Shot N] At {format_clock_ms(shot.start_ms + carry_ms)},` + (`the camera cuts to a new shot.` if `transition=="cut"`, `the view continues without a cut.` if `transition=="continue"`). |
| 1 | **Shot Style** | `shot.style` (or `spec.style` on Shot 1 in base mode) | Same | `sentence(style)` |
| 2 | **Composition** | `shot_size`, `framing` | Same | If both: if `framing` starts with `shot_size` (case-insensitive) → `sentence(framing)`; else `f"{strip_end_punct(shot_size)}, {clause_lower(strip_end_punct(framing))}."`. If only one → `sentence(val)`. |
| 3 | **Subject State** | `subject_state.summary` | `summary`, `posture`, `gaze`, `expression`, `hands`, `breathing` | Each non-empty field emitted in order via `sentence(...)`. |
| 4 | **Action Chain** | `primary_action`, `additional_actions[]` | `initial_state`, `trigger`, `primary_action`, `additional_actions[]`, `displacement`, `contact_or_reaction`, `final_state` | Strict causal sequence; each non-empty step emitted via `sentence(...)`. |
| 5 | **Camera Chain** | `position`, `movement`, `direction`, `speed`, `amplitude`, `subject_followed`, `focus`, `depth_of_field` | Same (full camera chain always compiles so Camera Picker works identically with Advanced ON or OFF!) | (a) `position` → `sentence(position)`. (b) Movement clause (§6.4 below). (c) `focus` → `sentence(focus)`. (d) `depth_of_field` → `sentence(depth_of_field)`. |
| 6 | **Environment & Physical Feedback** | *(omitted; preserved in JSON)* | `physical_response`, `effects[]` | `sentence(physical_response)`. Each non-empty effect joins non-empty `[trigger, effect, motion, response]` cleanly: first part preserved, subsequent parts `clause_lower(strip_end_punct(part))`, joined by `", "` + `"."`. |
| 7 | **Lighting** | `lighting.lighting` | `lighting`, `light_direction`, `colour_contrast`, `reflections`, `atmosphere`, `materials` | Each non-empty field emitted in order via `sentence(...)`. |
| 8 | **Continuity** | *(omitted; preserved in JSON)* | `continuity`, `recovery` | Each non-empty field emitted in order via `sentence(...)`. |
| 9 | **Dialogue** | `dialogue[]` | Same | Formatted **verbatim** via `story_writer.py:2755-2790` (`_format_dialogue_line`) without a `Dialogue:` prefix: `{identity} ({speakers}), {delivery}, {action}: <d>[{language}] {words}</d>` (guaranteed parseable by `prompt_fields.py:47`). |
| 10 | **Diegetic Sound** | `scene_sound` | Same | `sentence(scene_sound)` (no `Scene sound:` prefix). |

### 6.4 Deterministic Camera Movement Sentence Grammar

Both Python and JS share one identical static lookup map `CAMERA_VERB_MAP` verified against **all 41 actual `camera_movement` strings** in `web/h3c_camera_catalog.mjs` (plus legacy aliases `"dolly in"` / `"dolly out"`):

- **Static movements** (`"static"`, `"static shot"`, `"fixed"`, `"locked-off"`, `"locked off"`):
  - Emit `"The camera remains static"` + (if `subject_followed`: `f", framing {strip_end_punct(subject_followed)}"`) + `"."` (direction/speed/amplitude omitted).
- **Dynamic movements** (all 40 non-static catalog values matched case-insensitively, plus legacy dolly aliases):
  - `"push in"` → `"pushes in"`, `"pull out"` → `"pulls out"`, `"dolly in"` → `"dollies in"`, `"dolly out"` → `"dollies out"`
  - `"zoom in"` → `"zooms in"`, `"zoom out"` → `"zooms out"`, `"crash zoom"` → `"snaps in with a crash zoom"`
  - `"pan left"` → `"pans left"`, `"pan right"` → `"pans right"`, `"tilt up"` → `"tilts up"`, `"tilt down"` → `"tilts down"`
  - `"pedestal up"` → `"pedestals up"`, `"pedestal down"` → `"pedestals down"`
  - `"side tracking"` → `"tracks sideways"`, `"truck left"` → `"trucks left"`, `"truck right"` → `"trucks right"`, `"tracking shot"` → `"tracks smoothly"`
  - `"backward tracking"` → `"tracks backward"`, `"follow tracking"` → `"tracks forward behind the subject"`
  - `"crane down"` → `"cranes down"`, `"crane up"` → `"cranes up"`
  - `"drone aerial"` → `"glides in a drone aerial sweep"`, `"fpv flythrough"` → `"weaves in an FPV flythrough"`, `"low-angle chase"` → `"sweeps in a low-angle chase"`
  - `"180° arc"` → `"sweeps in a 180-degree arc"`, `"arc shot"` → `"arcs around"`, `"orbit"` → `"orbits"`, `"vertical arc"` → `"arcs vertically"`, `"pendulum swing"` → `"swings in a pendulum arc"`
  - `"swoop"` → `"swoops in a curving aerial arc"`, `"dive"` → `"dives steeply downward"`, `"whip-pan"` → `"whip-pans"`
  - `"handheld"` → `"moves handheld"`, `"shake slightly"` → `"trembles with subtle handheld shake"`, `"shake strongly"` → `"jolts with strong handheld shake"`
  - `"roll clockwise"` → `"rolls clockwise"`, `"roll counterclockwise"` → `"rolls counterclockwise"`, `"barrel roll"` → `"executes a continuous barrel roll"`
  - `"pov"` → `"moves in first-person POV"`, `"selfie handheld"` → `"tracks in arm's-length selfie handheld"`, `"mount rig"` → `"holds a locked body-mounted rig perspective"`, `"dolly zoom"` → `"performs a dolly zoom"`
  - Fallback for any custom movement string `m`: if `m` starts with `"The camera "` or `"Camera "` (case-insensitive) use `strip_end_punct(m)` verbatim; else `f"moves with {clause_lower(strip_end_punct(m))}"`.
  - Append optional clauses in strict Camera-chain order:
    1. `direction`: if non-empty, `f", {clause_lower(strip_end_punct(direction))}"`.
    2. `speed` + `amplitude`:
       - both non-empty → `f" at {speed.lower()} speed with {amplitude.lower()} amplitude"`
       - only `speed` → `f" at {speed.lower()} speed"`
       - only `amplitude` → `f" with {amplitude.lower()} amplitude"`
    3. `subject_followed`: if non-empty AND `subject_followed.lower()` is not already a substring of `direction.lower()`, append `f", following {strip_end_punct(subject_followed)}"`.
  - Terminate with `"."`.
  - If `movement` is empty but `direction` or `subject_followed` is set: lead with `"The camera moves"` + direction/speed/amplitude/subject clauses + `"."`.

### 6.5 Concrete Before / After Compilation Examples

#### Example 1 — Ref2VA Rain-Alley Action Shot (Nadia & Surveillance Drones)

**BEFORE (Legacy raw `box.prompt` sent verbatim to MiniMax-H3 — contradictory & leaking cue labels):**
```text
subject_definitions:
<Subject 1> is Nadia, young woman in a weathered navy bomber jacket; appearance reference: @image1

summary:
[reference generation] High aerial drone overview watching <Subject 1> run from surveillance drones down a rain-slicked alley.

retention_analysis:
<Subject 1> (appears in [Shot 1]): fully_preserved - face and navy bomber jacket

detailed_description:
[Shot 1] High aerial view looking down as <Subject 1> sprints between wet brick walls while two drones swoop overhead.
Composition: Fisheye low-angle close framing
Shot size: Medium wide shot
Camera position: High aerial rig looking straight down
Camera movement: Side tracking
Camera direction: tracking right-to-left alongside her sprint
Camera speed: Fast
Camera amplitude: Large
Depth of field: Deep focus keeping foreground and background crisp
Focus: Rack focus to soft bokeh background
Initial state: <Subject 1> crouches behind a steel dumpster
End state: <Subject 1> skids behind an archway
Lighting: Dim sodium spill and crimson drone beams
Scene sound: Wet boot splashes and twin rotor hum

overall_soundscape:
Night rain over concrete walls and drone rotors.

non_diegetic_music:
N/A
```
*Problems:* (1) `summary:` hardcodes *"High aerial drone overview"*; (2) `[Shot 1]` prose says *"High aerial view"* directly above `Composition: Fisheye low-angle` and `Camera position: High aerial rig`; (3) `Depth of field: Deep focus` directly clashes with `Focus: Rack focus to soft bokeh`; (4) all 12 `Key: Value` labels are forwarded verbatim to Qwen3-VL.

**AFTER (`box.prompt_spec` v1 JSON — authoritative source of truth):**
```json
{
  "version": 1,
  "advanced": true,
  "mode": "auto",
  "task_types": ["reference generation"],
  "subject_definitions": [
    {
      "target": "<Subject 1>",
      "description": "Nadia, a young woman in a weathered navy bomber jacket",
      "sources": [{"slot": "image1", "role": "appearance"}]
    }
  ],
  "summary": "<Subject 1> bolts down a rain-slicked alley as twin surveillance drones sweep overhead.",
  "retention_analysis": [
    {
      "target": "<Subject 1>",
      "shots": [1],
      "scope": "",
      "relationship": "fully_preserved",
      "detail": "facial identity and weathered navy bomber jacket remain consistent"
    }
  ],
  "alignment": [],
  "style": "Live-action night cinematography with practical alley lighting and wet concrete texture",
  "shots": [
    {
      "number": 1,
      "start_ms": 0,
      "transition": "",
      "style": "",
      "composition": {
        "framing_id": "comp-low-3-4",
        "shot_size": "Medium wide shot",
        "framing": "Low three-quarter framing placing <Subject 1> off-center left against narrow wet brick walls"
      },
      "subject_state": {
        "summary": "<Subject 1> crouched behind a damp steel dumpster, shoulders coiled",
        "gaze": "Her eyes stay locked upward on the sweeping crimson beams",
        "expression": "Her jaw is clenched in tense focus",
        "breathing": "Short visible breaths mist in the cold air",
        "posture": "Her weight rests low on the balls of her feet",
        "hands": "Her right hand grips the wet brick corner for leverage"
      },
      "action_chain": {
        "initial_state": "<Subject 1> holds motionless in the narrow shadow behind the dumpster as two drones sweep overhead",
        "trigger": "A crimson scanning beam clips the steel rim inches above her shoulder",
        "primary_action": "<Subject 1> lunges forward across the rain-slicked asphalt into a low sprint",
        "additional_actions": [],
        "displacement": "She drives three rapid paces down-alley with forward torso lean and splash momentum",
        "contact_or_reaction": "Her boots slap through a puddle, throwing a sharp fan of spray sideways as both drones bank sharply to track her",
        "final_state": "<Subject 1> skids behind a corrugated archway further down the alley, turning her head back toward the sweeping beams"
      },
      "camera_chain": {
        "movement_id": "move-side-track",
        "variant_id": "side-track",
        "position": "Camera positioned low near the wet asphalt beside <Subject 1>",
        "movement": "Side tracking",
        "direction": "right-to-left alongside her sprint",
        "speed": "fast",
        "amplitude": "large",
        "subject_followed": "<Subject 1>",
        "focus": "Focus holds crisply on <Subject 1>'s face and upper torso while wet foreground pipes blur past",
        "depth_of_field": "Moderate shallow depth of field keeping <Subject 1> sharp against softened alley lights"
      },
      "environment_feedback": {
        "physical_response": "Splashed puddle water arcs across the alley floor and rain-darkened fabric clings to her moving shoulders",
        "effects": [
          {
            "trigger": "The red scanner beam crosses fine rain",
            "effect": "a sharp crimson light shaft cuts through the mist",
            "motion": "sweeping downward across the brick wall",
            "response": "glinting off wet puddles and the metal dumpster edge"
          }
        ]
      },
      "lighting": {
        "lighting": "Dim sodium alley spill undercut by pulsing crimson drone searchlights",
        "light_direction": "Overhead back-left searchlight beams rake downward through the rain",
        "colour_contrast": "Cold steel-blue night shadows contrast against sharp crimson highlights",
        "reflections": "Broken crimson streaks shimmer across the wet asphalt",
        "atmosphere": "Fine cold drizzle and drifting mist glow inside the beams",
        "materials": "Damp matte concrete, slicked steel, and dark rain-darkened nylon"
      },
      "continuity": {
        "continuity": "Matches the preceding clip's wet alley floor, soaked jacket shoulders, and crimson beam colour",
        "recovery": "Motion carries fluidly into her crouch behind the archway without freezing"
      },
      "dialogue": [
        {
          "speakers": ["S1"],
          "identity": "<Subject 1>",
          "language": "English",
          "text": "Move—now!",
          "delivery": "urgent whispered",
          "voiceover": false,
          "singing": false,
          "from_previous": false,
          "to_next": false,
          "cutoff": false
        }
      ],
      "scene_sound": "Sharp boot splashes in puddles, accelerating twin electric rotor hum overhead, and steady rain pattering on steel"
    }
  ],
  "overall_soundscape": "Steady night rain over narrow concrete walls, distant city hum, accelerating electric drone rotors, and sharp wet footsteps.",
  "non_diegetic_music": "N/A"
}
```

**COMPILED OUTPUT (`compile_prompt_spec` / `compilePromptSpec` — exact clean prose sent to MiniMax-H3):**
```text
subject_definitions:
<Subject 1> is Nadia, a young woman in a weathered navy bomber jacket; appearance reference: @image1

summary:
[reference generation] <Subject 1> bolts down a rain-slicked alley as twin surveillance drones sweep overhead.

retention_analysis:
<Subject 1> (appears in [Shot 1]): fully_preserved - facial identity and weathered navy bomber jacket remain consistent

detailed_description:
Live-action night cinematography with practical alley lighting and wet concrete texture.
[Shot 1] Medium wide shot, low three-quarter framing placing <Subject 1> off-center left against narrow wet brick walls. <Subject 1> crouched behind a damp steel dumpster, shoulders coiled. Her weight rests low on the balls of her feet. Her eyes stay locked upward on the sweeping crimson beams. Her jaw is clenched in tense focus. Her right hand grips the wet brick corner for leverage. Short visible breaths mist in the cold air. <Subject 1> holds motionless in the narrow shadow behind the dumpster as two drones sweep overhead. A crimson scanning beam clips the steel rim inches above her shoulder. <Subject 1> lunges forward across the rain-slicked asphalt into a low sprint. She drives three rapid paces down-alley with forward torso lean and splash momentum. Her boots slap through a puddle, throwing a sharp fan of spray sideways as both drones bank sharply to track her. <Subject 1> skids behind a corrugated archway further down the alley, turning her head back toward the sweeping beams. Camera positioned low near the wet asphalt beside <Subject 1>. The camera tracks sideways, right-to-left alongside her sprint at fast speed with large amplitude, following <Subject 1>. Focus holds crisply on <Subject 1>'s face and upper torso while wet foreground pipes blur past. Moderate shallow depth of field keeping <Subject 1> sharp against softened alley lights. Splashed puddle water arcs across the alley floor and rain-darkened fabric clings to her moving shoulders. The red scanner beam crosses fine rain, a sharp crimson light shaft cuts through the mist, sweeping downward across the brick wall, glinting off wet puddles and the metal dumpster edge. Dim sodium alley spill undercut by pulsing crimson drone searchlights. Overhead back-left searchlight beams rake downward through the rain. Cold steel-blue night shadows contrast against sharp crimson highlights. Broken crimson streaks shimmer across the wet asphalt. Fine cold drizzle and drifting mist glow inside the beams. Damp matte concrete, slicked steel, and dark rain-darkened nylon. Matches the preceding clip's wet alley floor, soaked jacket shoulders, and crimson beam colour. Motion carries fluidly into her crouch behind the archway without freezing. <Subject 1> (S1), urgent whispered, says: <d>[English] Move—now!</d> Sharp boot splashes in puddles, accelerating twin electric rotor hum overhead, and steady rain pattering on steel.

overall_soundscape:
Steady night rain over narrow concrete walls, distant city hum, accelerating electric drone rotors, and sharp wet footsteps.

non_diegetic_music:
N/A
```
*Single-field edit test:* If the user opens Camera Picker and switches framing to `High Three-Quarter` + movement to `Crane Up (Slow, Small)`, ONLY `composition` and `camera_chain` update, and the compiled prose immediately updates to *"High three-quarter shot, ... The camera cranes up at slow speed with small amplitude, following `<Subject 1>`."* — zero trace of the old low-angle side-tracking prose anywhere in `summary:` or `[Shot 1]`.

#### Example 2 — Base Mode Multi-Shot Clip (`advanced: true` vs `advanced: false` Non-Destructive Toggle)

Given a base-mode 2-shot `prompt_spec` (no `subject_definitions`, `Shot 1` at `0ms` pouring espresso, `Shot 2` at `2500ms` `transition: "cut"` lifting the ceramic cup, with full `action_chain` + `lighting` + `environment_feedback` populated):

- **When `advanced: true`:** compiles `integrated_multimodal_description:` with `[Shot 1]` (style + composition + subject state + full 6-step action chain + camera chain + steam feedback + full lighting + scene sound) and `[Shot 2] At 00:02.500, the camera cuts to a new shot.` + full Shot 2 causal chain.
- **When user toggles `advanced: false`:** ALL advanced subfields remain intact inside `box.prompt_spec` on disk; compiled prose shrinks deterministically to:
```text
integrated_multimodal_description:
[Shot 1] Clean warm morning live-action cinematography. Close-up, centered framing on a stainless espresso portafilter above a white ceramic demitasse. A barista's steady hand rests beside the warm machine. Dark crema-rich espresso pours in a glossy double stream into the cup. The camera dollies in, pushing smoothly toward the cup rim at slow speed with small amplitude, following the rising crema. Warm morning window light illuminates the counter. Steady hiss of espresso extraction and quiet ceramic resonance.
[Shot 2] At 00:02.500, the camera cuts to a new shot. Medium close-up, soft three-quarter framing across the wooden cafe bar. The barista lifts the steaming ceramic cup cleanly off the drip tray. The camera remains static, framing the ceramic cup. Warm morning window light illuminates the counter. Soft porcelain clink against the saucer.

overall_soundscape:
Quiet morning cafe hum, gentle espresso hiss, and crisp porcelain contact.

non_diegetic_music:
N/A
```

### 6.6 Shared Golden Fixture Parity Strategy

Create **`tests/fixtures/prompt_spec_golden.json`** containing ≥ 12 representative fixtures:
1. Full Ref2VA Nadia/drones advanced shot (Example 1, verifying `; appearance reference: @image1` & verbatim `story_writer.py:2755-2790` dialogue)
2. Same spec with `advanced: false` (non-destructive concise compilation)
3. Base-mode 2-shot clip (`cut` + `continue` transitions, clip-local `start_ms` compiled with `carry_ms=0` AND continuing-clip `carry_ms=500`)
4. Base-mode FLF2VA clip with unheadered leading `alignment` preamble (verifying `mode: "auto"` stays `integrated_multimodal_description:` and round-trips through `raw_to_prompt_spec`)
5. Static camera (`move-static`) suppressing speed/amplitude/direction
6. Multi-action (`additional_actions[]`) + multi-effect (`effects[]`) + multi-speaker dialogue (`voiceover`, `singing`, `cutoff`)
7. Empty-role source `{slot: "image1", role: ""}` → `; reference: @image1` round-trip + custom non-catalog camera movement fallback + `@image1`/`@video1`/`@audio1` token preservation
8. Deterministic `raw_to_prompt_spec` from pure legacy `Key: Value` prompt (all 37 cues round-tripped, with `carry_ms` subtraction on continuing clips)
9. Deterministic `raw_to_prompt_spec` from hybrid legacy prompt (overlapping `[Shot 1]` prose + `Key: Value` cues → clean `dropped_narratives` report)
10. Deterministic `raw_to_prompt_spec` from pure-prose unlabelled clip → `action_chain.primary_action` + `unparsed_prose_shots: [1]`
11. Contradiction linter suite (`camera_height_clash` using real catalog IDs like `lens-fisheye-low-8`/`height-ground`/`height-over-head`, `dof_focus_clash`, `summary_camera_leak`, `static_camera_motion_clash`, `unsolicited_screen_fx`, `unbound_subject_ref`)
12. All 41 `web/h3c_camera_catalog.mjs` `camera_movement` values compiled through `CAMERA_VERB_MAP` with zero unmapped catalog hits.

Both **`tests/test_prompt_spec.py`** (Python `unittest`) and **`tests/web/test_prompt_spec.mjs`** (`node --test`) load `tests/fixtures/prompt_spec_golden.json` and assert **exact string equality** on `compiled_prompt`, **deep JSON equality** on `raw_to_prompt_spec`, and **exact warning code/path sets** on `lint_prompt_spec`.

---

## 7. Deterministic + Optional AI Conversion & Detach

### 7.1 Deterministic `raw_to_prompt_spec(raw_text, {advanced=None, tags=[], carry_ms=0})`

Implemented identically in `h3_continuity/prompt_spec.py` and `web/h3c_prompt_spec.mjs`:

1. Parse any unheadered leading `alignment` lines (`"How the reference pictures align..."` / `"For the target video, ..."`) into `spec.alignment[]`, and parse top-level sections (`subject_definitions` with bare `{slot, role}` extraction via `prompt_fields.py:44` `SOURCE` grammar, `summary`, `retention_analysis`, `detailed_description` / `integrated_multimodal_description`, `overall_soundscape`, `non_diegetic_music`).
2. Extract `[Shot N]` markers, `At MM:SS.mmm` timestamps (converting to clip-local `start_ms = max(0, parsed_ms - carry_ms)` for Shots `N >= 2`), and `cut`/`continue` transition lead-ins.
3. Map all **37 legacy `SHOT_FIELDS` cue prefixes** deterministically:
   - `Style` → `shot.style`; `Composition` → `composition.framing`; `Shot size` → `composition.shot_size`
   - `Initial state` → `action_chain.initial_state`; `Trigger` → `action_chain.trigger`; `Action` / `Action 1` → `action_chain.primary_action`; `Action 2+` → `action_chain.additional_actions[]`; `Contact` & `Reaction` → `action_chain.contact_or_reaction` (joined with `. ` if both set); `End state` → `action_chain.final_state`
   - `Camera position` → `camera_chain.position`; `Camera movement` → `camera_chain.movement`; `Camera direction` → `camera_chain.direction`; `Camera speed` → `camera_chain.speed`; `Camera amplitude` → `camera_chain.amplitude`; `Camera subject` → `camera_chain.subject_followed`; `Focus` → `camera_chain.focus`; `Depth of field` → `camera_chain.depth_of_field`
   - Reverse-lookup `framing_id` and `movement_id`/`variant_id` from `h3c_camera_catalog` when cues uniquely match a catalog entry (best-effort; `""` if custom).
   - `Physical response` → `environment_feedback.physical_response`; `Effect N [trigger|""|motion|response]` → `environment_feedback.effects[N-1]`
   - `Lighting`, `Light direction`, `Colour and contrast`, `Reflections`, `Atmosphere`, `Materials` → `lighting.*`
   - `Gaze`, `Expression`, `Breathing`, `Posture`, `Hands` → `subject_state.*`
   - `Continuity`, `Recovery` → `continuity.*`
   - `Dialogue [N]` & inline `<Subject N> (S1) says: <d>...</d>` → `dialogue[]`; `Scene sound` → `scene_sound`
4. **Legacy `[Shot N]` `narrative` handling (lossless & contradiction-free):**
   - If the shot has **no** populated structured action/camera/subject cues (pure-prose clip): map `narrative` → `shot.action_chain.primary_action` and record `shot.number` in `meta.unparsed_prose_shots`.
   - If the shot **already has** structured cues (hybrid legacy Story Writer output): drop the overlapping `narrative` from `prompt_spec` (preventing contradictions), unless both `action_chain.primary_action` and `subject_state.summary` are empty (in which case preserve it in `action_chain.primary_action`). Always return `meta.dropped_narratives: [{shot, text}]` so UI/MCP callers see exactly what overlapping prose was cleaned up.
5. Determine `spec.advanced`: use explicit `advanced` parameter if provided; else `True` iff any advanced-only subfield (`initial_state`, `trigger`, `displacement`, `contact_or_reaction`, `final_state`, `environment_feedback`, `lighting.{light_direction..materials}`, `subject_state.{gaze..hands}`, `continuity.*`) is populated.
6. Return `{ prompt_spec, compiled_prompt, warnings, notes, dropped_narratives, unparsed_prose_shots }`.

### 7.2 Optional AI-Assisted Conversion (`POST /h3c/prompts/convert`) *(design call)*

- **Why a dedicated synchronous route instead of overloading `POST /h3c/story/expand`:** `expand` is an async timeline-mutating Story job tied to Cast/bible/premise and `prompt_origin: "ai"`. Converting a single box, layer, or arbitrary pasted prose snippet into `prompt_spec` v1 is a fast, stateless, read-only transform (just like `/h3c/prompt/block-assist` and `/h3c/prompts/fields`) that returns a candidate `prompt_spec` for preview/accept without mutating disk state.
- **Route contract (`POST /h3c/prompts/convert`):**
  - Request body: `{ mode?: "deterministic" | "ai", prompt?: str, timeline?: str, box?: str, layer?: str, advanced?: bool, tags?: list[dict] }` (defaults to `mode: "deterministic"`).
  - `"deterministic"`: zero-LLM instant execution of `raw_to_prompt_spec` + `compile_prompt_spec` + `lint_prompt_spec`.
  - `"ai"`: calls the configured text AI backend with strict `PROMPT_SPEC_RESPONSE_FORMAT` JSON schema to decompose pure-prose `[Shot N]` paragraphs into full structured `composition`, `subject_state`, `action_chain`, `camera_chain`, `environment_feedback`, `lighting`, `continuity`, `dialogue`, and `scene_sound` — with a camera-free `summary` and strict preservation of all `@imageN` / `@videoN` / `@audioN` / `<Subject N>` / `<d>` tokens. Validates the LLM reply with `validate_prompt_spec` before returning.
  - Response: `{ ok: true, mode, prompt_spec, compiled_prompt, warnings, notes, dropped_narratives, unparsed_prose_shots }`.
- **MCP parity:** Covered directly by typed read-only tool `h3_prompt_convert` in `mcp_adapter/src/h3c_mcp/tools/story.py` and classified `"status": "mcp_covered", "tools": ["h3_prompt_convert"]` in `coverage.json`.

### 7.3 Explicit `Detach to raw text`

- Action available in `Raw text` preview banner (and via MCP `h3_timeline_edit` op `detach_prompt_spec`).
- Compiles the latest `prompt_spec` into `video.prompt` (so the user starts editing from the exact clean compiled prose), deletes `video.prompt_spec`, removes `"structured-prompts-1"` from `timeline.requires` iff no remaining box or layer has `prompt_spec`, and records a single atomic undo step (`host.undoStep()`).
- User can always click **Convert to Structured JSON** (or **Decompose with AI**) later to re-enter structured mode.

---

## 8. Contradiction & Hygiene Linter (`lint_prompt_spec`)

Implemented identically in `h3_continuity/prompt_spec.py` and `web/h3c_prompt_spec.mjs`. Every warning is **non-blocking** and shaped as:

```json
{
  "code": "camera_height_clash",
  "severity": "warning",
  "shot": 1,
  "path": "shots[0].camera_chain.position",
  "message": "Shot 1 framing implies a low angle ('Fisheye low'), but Camera position specifies an elevated/aerial placement ('High aerial rig')."
}
```

| Code | Trigger Condition | Scope |
| --- | --- | --- |
| `camera_height_clash` | Low framing (`framing_id` in verified catalog low set `{"ang-worms-eye", "ang-straight-up", "ang-dutch-low", "lens-super-wide-14", "lens-fisheye-low-8", "lens-foreshortened-strike", "height-ground", "height-knee", "comp-low-3-4", "comp-leading-lines", "comp-ots-low", "comp-enclosure"}` or `composition.framing` matching low-angle / worm's-eye / fisheye low / ground-level / knee-level) clashes with elevated `camera_chain.position` (high aerial / bird's-eye / overhead / top-down / crane high / drone high), OR high framing (`framing_id` in verified catalog high set `{"ang-birds-eye", "ang-dutch-high", "ang-high-2-3", "lens-security-12", "height-over-head", "comp-high-3-4", "comp-ots-high", "comp-reflection"}` or matching high/overhead framing text) clashes with low/ground-level `camera_chain.position`. | Per shot |
| `dof_focus_clash` | `camera_chain.depth_of_field` asserts deep/pan-focus (`deep focus`, `everything sharp`, `front-to-back sharp`, `infinite depth`) while `camera_chain.focus` asserts shallow/selective/bokeh/rack focus (`rack focus`, `shallow`, `bokeh`, `blurred background`, `soft background`, `pull focus`), or vice versa. | Per shot |
| `summary_camera_leak` | `summary` contains camera-framing or camera-motion terms (`dolly`, `pan`, `tilt`, `orbit`, `tracking shot`, `crane`, `drone`, `aerial`, `handheld`, `zoom`, `fisheye`, `wide shot`, `close-up`, `low angle`, `high angle`, `bird's-eye`, `worm's-eye`, `over-the-shoulder`, `POV`, `rack focus`, `depth of field`, `bokeh`). | Clip `summary` |
| `static_camera_motion_clash` | `camera_chain.movement` is static (`static`, `static shot`, `fixed`, `locked-off`) while `camera_chain.direction`, `speed`, or `amplitude` is non-empty. | Per shot |
| `unsolicited_screen_fx` | Any leaf string in `prompt_spec` (or compiled prompt) triggers `h3_prompt_validate.lint_screen_fx` CFG=1 tokens (`35mm`, `16mm`, `vignette`, `grain`, `anamorphic`, `vintage`, `letterbox`, `VHS`, `CRT`, `lens flare`, `overlay`, `crackle`, etc.) not explicitly allowed in `allowed_context`. Reports exact `path`. | All leaf strings |
| `unbound_subject_ref` | Any `<Subject N>` token inside `summary` or `shots[]` has no matching entry in `subject_definitions` (and is not defined in shared `timeline.prompt`). | Clip-wide |

Cross-box continuity checks (`continuation_framing_jump`, `continuation_speed_flip`, `lighting_drift`) continue running via `h3_prompt_validate.lint_continuation_pair` (`:904-960`) on compiled prompts of adjacent boxes.

---

## 9. Backend Integration (`h3_continuity/`)

### 9.1 `h3_continuity/prompt_spec.py` (New Pure-Stdlib Core Module)
- Exports:
  - `FEATURE = "structured-prompts-1"`
  - `CAMERA_VERB_MAP`, `validate_prompt_spec(spec)`, `normalize_prompt_spec(spec)`, `compile_prompt_spec(spec, *, carry_ms=0)`
  - `raw_to_prompt_spec(raw_text, *, advanced=None, tags=(), carry_ms=0)`
  - `lint_prompt_spec(spec, *, allowed_context="", shared_prompt="")`
  - `sync_timeline_prompts(timeline_dict)` — walks every box and layer: validates `prompt_spec`, authoritatively recompiles `box["prompt"]` / `layer["prompt"]` (at clip-local `carry_ms=0`), and maintains `"structured-prompts-1"` in `timeline_dict["requires"]`.
  - `prompt_spec_json_schema(*, advanced=True)` — builds strict OpenAI/Anthropic-compatible `json_schema` object reused by `story_writer.py` and `POST /h3c/prompts/convert` (`mode="ai"`).
  - Zero import of `h3_continuity/camera_catalog.py` inside `prompt_spec.py` (`framing_id`/`movement_id`/`variant_id` validated as permissive strings; `speed`/`amplitude` normalized case-insensitively to canonical lowercase enums).

### 9.2 `h3_continuity/timeline.py` & `h3_continuity/layers.py`
- **`timeline.py:58-59` (`REQUIRES`)**: Add `prompt_spec.FEATURE` (`"structured-prompts-1"`).
- **`timeline.py:65-85` (`Box`)**: Add `prompt_spec: dict | None = None`.
- **`timeline.py:745-779` (`_box(raw, n, requires)`)**:
  - When `raw.get("prompt_spec") is not None`:
    - Require `prompt_spec.FEATURE in requires` (raising `_error("structured prompts require structured-prompts-1")`, matching `video-layers-1` / `audio-windows-1` / `scene-maps-1`).
    - Validate via `prompt_spec.validate_prompt_spec(raw["prompt_spec"])`.
    - **Authoritative recompile:** Set `Box.prompt = prompt_spec.compile_prompt_spec(validated_spec)` regardless of whatever stale string might sit in `raw["prompt"]`.
- **`timeline.py:1723-1747` (`assemble_prompt(timeline, index, context=0)` & `join_prompts`)**:
  - Add optional `context=0` parameter to `assemble_prompt()` (passed live `context` by `plan_box()` `:2016`, `resolved_previews()`, and `timeline_node.py`).
  - When `box.prompt_spec is not None`: compute `carry_ms = 0 if is_fresh(timeline, index) else round(context * 1000 / FPS)` and compile `box_prompt = prompt_spec.compile_prompt_spec(box.prompt_spec, carry_ms=carry_ms)` before `join_prompts` / `without_disabled_refs` / `reference_assets.native_prompt` / `scene_maps.insert`. Guarantees **MiniMax-H3 (`conditioning.py:96,114`) NEVER receives stale text, wrong continuation shot timestamps, or raw `Key: Value` cues**.
  - Harden `join_prompts()` (`:1741`) to also recognize `"summary:"`, `"retention_analysis:"`, and `"detailed_description:"` starts when `subject_definitions:` is absent.
- **`layers.py:16,75-112,222-227`**:
  - Add `"prompt_spec"` to `FIELDS` (`:16`).
  - In `_layer()`: validate `item.get("prompt_spec")` (requiring `prompt_spec.FEATURE in requires`), store normalized `prompt_spec`, and set `layer["prompt"] = prompt_spec.compile_prompt_spec(...)`.
  - In `view()` (`:222-227`): forward `prompt_spec=layer.get("prompt_spec")` onto the stand-in `Box`.

### 9.3 `h3_continuity/timeline_prepare.py`, `timeline_api/contracts.py`, `timeline_api/service.py`, `agent_api/projects.py` & `routes.py`
- **`timeline_prepare.py:518-539` (`semantic_for`)**: Reject any `semantic_boxes[box_id]` targeting a box that also carries `box.get("prompt_spec")` (clear 400 error; zero silent conflict with legacy Managed API `semantic_boxes`).
- **`timeline_api/contracts.py:148-160`**: Add optional `"prompt_spec": prompt_spec_contract_schema` on `layer` and `box` schemas so Managed API v1 validates and accepts `prompt_spec` natively (permissive catalog ID strings, canonical lowercase `speed`/`amplitude` enums).
- **Consistent `sync_timeline_prompts()` across ALL 3 host save routes** *(design call)*:
  1. `POST /h3c/projects/{id}/save` (`routes.py:1550` / `project_store.py`)
  2. `POST /h3c/agent/projects/save` (`agent_api/projects.py:408`)
  3. Managed API `create_project` & `update_project` (`timeline_api/service.py:155,183`)
  Each save route validates `prompt_spec`, deterministically recompiles `box["prompt"]`/`layer["prompt"]`, and auto-maintains `"structured-prompts-1"` in `timeline["requires"]` before persistence — while direct `timeline.parse()` continues strictly enforcing `"structured-prompts-1" in requires`.
- **Write-conflict guard on Managed API PUT (`timeline_api/service.py:183`)** *(design call)*:
  - When updating a managed project whose existing box/layer already carries `prompt_spec`: if the incoming box/layer keeps the same `prompt_spec` (unchanged) while sending a **different** raw `prompt` (not equal to the compiled prompt of that `prompt_spec`), **reject with `400 / invalid_arguments`** instructing the caller to update `prompt_spec` or detach it (sending the exact matching compiled `prompt` is allowed as an idempotent no-op). Mirrors the exact same guard in MCP `h3_timeline_edit` (`§11.2`).

### 9.4 `h3_continuity/story_writer.py`
- **`_build_clip_structured_format()` (`:310-435`)**:
  - Migrate the clip LLM response schema directly onto `prompt_spec` v1 shot structure:
    - Remove freeform `shot.description` (`:334`).
    - Populate `composition` (`shot_size`, `framing`), `subject_state` (`summary`, plus `gaze`/`expression`/`breathing`/`posture`/`hands` when `advanced=True`), `action_chain` (`primary_action`, `additional_actions`, plus `initial_state`/`trigger`/`displacement`/`contact_or_reaction`/`final_state` when `advanced=True`), `camera_chain` (`position`, `movement`, `direction`, `speed`, `amplitude`, `subject_followed`, `focus`, `depth_of_field`), `environment_feedback` (`physical_response`, `effects[]` when `advanced=True`), `lighting` (`lighting`, plus 5 detail subfields when `advanced=True`), `continuity` (`continuity`, `recovery` when `advanced=True`), `dialogue[]`, `scene_sound`.
  - Update `STRUCTURED_PROMPT_INSTRUCTIONS` (`:469-481`) & `ADVANCED_PROMPT_INSTRUCTIONS` (`:483-575`):
    - Explicitly mandate **camera-free `summary`** (story/subject intent only).
    - Explicitly teach the 6-step **Action chain** (`initial_state → trigger → primary_action → displacement → contact_or_reaction → final_state`) and **Camera chain** (`position → movement + direction → speed → amplitude → subject_followed → focus/depth_of_field`) as clean natural sentences without cue labels.
- **`_parse_clip_reply()` (`:3181-3217`) & `expand_clip()` (`:3670-3706`)**:
  - Preserve the structured JSON object as `parsed_clip["prompt_spec"]` (normalized via `prompt_spec.from_story_reply(data, advanced=advanced, duration_s=dur_s)`).
  - Update `_apply_cast_bindings()` (`:3670`) to inject/sync Cast `<Subject N>` definitions and retention entries directly inside `spec["subject_definitions"]` & `spec["retention_analysis"]` **before** calling `prompt_spec.compile_prompt_spec(spec)` (never regex-mutating compiled prose afterwards!).
  - Persist BOTH `box["prompt_spec"] = spec` AND `box["prompt"] = compiled_prompt`, and ensure `"structured-prompts-1"` is added to `working["requires"]`.
  - Update `_needs_clip_retry()` (`:3307-3323`) to count populated advanced fields directly on `parsed_clip["prompt_spec"]` instead of regex-counting `Key: Value` lines.
  - Keep plain-prose fallback (`used_prose_fallback: True` `:3644-3656`) writing raw `box["prompt"]` without `prompt_spec` for weak local models.

### 9.5 `h3_continuity/field_assist.py` & `h3_continuity/prompt_fields.py`
- **`field_assist.py` (`:86-1453+`)**:
  - Accept optional `prompt_spec` and `field_path` (e.g., `"shots[0].action_chain.displacement"`) on `POST /h3c/prompt/field-assist` and `POST /h3c/prompt/block-assist`.
  - Add specs for new structured fields (`subject_state_summary`, `displacement`, `contact_or_reaction`, `final_state`) and map legacy `field_key` aliases (`action` → `primary_action`, `end_state` → `final_state`, `composition` → `composition.framing`, `contact`/`reaction` → `contact_or_reaction`) seamlessly so existing MCP/UI callers keep working.
  - When assisting any field inside `action_chain` or `camera_chain`, pass the neighboring chain steps as explicit context and instruct the model to write a crisp natural sentence/phrase **with zero `Key: Value` prefix** and without duplicating adjacent steps; when assisting `summary`, forbid camera-framing/motion wording.
- **`prompt_fields.py` (`POST /h3c/prompts/fields`, `:358-391`)**:
  - Accept `{ prompt_spec }` directly OR resolve `clip.get("prompt_spec")` from `{ timeline, box, layer? }`.
  - Return:
    - `mode: "structured" | "raw"`
    - `prompt_spec: dict | None`
    - `compiled_prompt: str`
    - `structured: bool` (preserved for backward compatibility)
    - `sections`: synthesized section view from `prompt_spec` when structured (or existing regex parse when raw)
    - `summary`: `{ shots, advanced, populated_fields, cues, advanced_cues, dialogue, unstructured_text, warning_count }`
    - `warnings`: combined `lint_prompt_spec(...)` + `lint_continuation_pair(...)` (using compiled prompts of previous & current box).
- **`routes.py`**: Register `CONVERT_PROMPT_ROUTE = "/h3c/prompts/convert"` (`POST`) dispatching to `prompt_spec` deterministic converter or async-wrapped text-AI converter.

### 9.6 Non-Form `box.prompt` Mutators & Cue-Dependent Readers *(design call)*

Because `box.prompt_spec` is authoritative, every non-form code path that mutates `box.prompt` or reads legacy cue labels MUST operate on `prompt_spec` directly so parse/save recompilation never wipes edits or degrades downstream still projection:

1. **Cast / Story Bible (`h3_continuity/story_bible.py:318-376`, `h3_continuity/story_writer.py:4169,4218`, `web/h3c_cast.mjs:1070-1082`):**
   - When a target box has `prompt_spec`, `story_bible.assign()` and `story_writer.generate_cast()` mutate `box["prompt_spec"]` directly (`subject_definitions`, `retention_analysis`, and any shot `<Subject N>` bindings) and recompile `prompt = prompt_spec.compile_prompt_spec(spec)`.
   - `POST /h3c/timeline/bible` (`assign` and `apply`) returns `prompt_specs: {box_id: spec}` alongside `prompts: {box_id: compiled}` (omitting raw-only boxes from `prompt_specs` for backward compatibility). `web/h3c_cast.mjs` applies both `prompt_specs[box_id]` and `prompts[box_id]` atomically (and updates `requires`).
2. **Shot Splitting (`web/h3c_shot_split.mjs:129-154`):**
   - When `original.prompt_spec` is present, `splitBox()` natively splits `prompt_spec` into `left.prompt_spec` and `right.prompt_spec`: partitions `shots[]` at `timing.at`, renumbers shots `1..k`, shifts right-half `start_ms` by `-split_local_ms` (Shot 1 of right half gets `start_ms: 0, transition: ""`), prunes unused `subject_definitions` and `retention_analysis`, renumbers surviving `<Subject N>` and `(SN)` speaker IDs across all leaf strings, updates `alignment` for left/right frame endpoints, and recompiles both halves via `compilePromptSpec()`.
3. **Image Description Sync (`web/h3c_timeline_model.mjs:2162` `applyImageDescription()`):**
   - When `box.prompt_spec` is present, updates the matching `subject_definitions` entry for that slot on `box.prompt_spec` and recompiles `box.prompt` (falling back to legacy raw-text replacement only when `box.prompt_spec` is absent).
4. **Patch Promotion (`web/h3c_timeline_model.mjs:3527` `promotePatchToClip()`):**
   - Explicitly detaches `prompt_spec` (`delete box.prompt_spec`) because `patch.prompt` is raw chunk-edit prose; `serialize()` automatically prunes `"structured-prompts-1"` if no other box/layer uses `prompt_spec`.
5. **Last-Frame Still Projection (`h3_continuity/still_continuity.py:858-963`, `h3_continuity/still_prompt_preparation.py:605`):**
   - `extract_closing_end_state(prompt, *, shot_number=None, prompt_spec=None)`: when `prompt_spec` is provided, reads `shot.action_chain.final_state` directly from the requested shot (or `shots[-1]`) before falling back to legacy `End state:` regex parsing.
   - `project_last_frame_prompt(prompt, ..., prompt_spec=None)`: when `prompt_spec` is provided, builds the closing-frame still prompt directly from `prompt_spec` (keeping `subject_definitions`, `style`, chosen shot's `composition`, `lighting`, `environment_feedback`, and `camera_chain.depth_of_field`, foregrounding `action_chain.final_state`, and excluding opening-only `initial_state`/`trigger`, earlier shots, and audio sections). `still_prompt_preparation.py:605` forwards `box.get("prompt_spec")` into both helpers.

---

## 10. Frontend UI (`web/`)

### 10.1 Module & State Wiring
- **New `web/h3c_prompt_spec.mjs`** (stamped by `tools/module_versions.mjs`): mirrors `h3_continuity/prompt_spec.py` (`FEATURE`, `createEmptyPromptSpec`, `normalizePromptSpec`, `validatePromptSpec`, `compilePromptSpec`, `rawToPromptSpec`, `lintPromptSpec`).
- **`web/h3c_timeline_model.mjs` (`:883-998,1011,2162,3527`)**:
  - `parseState()`: parses & normalizes `box.prompt_spec` (recompiling `box.prompt` authoritatively if present).
  - `serialize()`: emits `box.prompt_spec` (when present) + compiled `box.prompt`, adds `"structured-prompts-1"` to `requires` via `requiredFeatures(state)`.
  - Hardens `assemblePrompt()` to recognize `summary:`, `retention_analysis:`, and `detailed_description:` headers (matching `timeline.py:join_prompts`), updates `applyImageDescription()` for `prompt_spec`, and detaches `prompt_spec` in `promotePatchToClip()`.
- **`web/h3c_layers.mjs` (`:9,79-95`)**: Add `'prompt_spec'` to `LAYER_FIELDS`; `addVideo()` clones `box.prompt_spec` if present; `layerView()` forwards `layer.prompt_spec`.
- **`web/h3c_camera_picker.mjs` (`:435`)**: Update `CameraPickerModal.open()` to honor `initialSelection.framingId` directly when valid in `FRAMING_BY_ID` (before falling back to cue matching), mirroring existing `initialSelection.movementId` recall (`:436-445`).
- **`web/h3c_prompt_shots.mjs` (`:29-85`)**: On structured clips, `shotTiming()` reads clip-local `shot.start_ms` directly (adding `carry` only for display/compiled preview), and `editPromptShot()` mutates `prompt_spec.shots[]` (`start_ms`, `transition`, append/remove) and recompiles atomically instead of regex-patching raw prompt ranges.
- **`web/h3c_timeline_editor.mjs` (`:873-895,1696-1703,5587-5612`)**:
  - **Brand-new blank clip default (User choice `2.1`):** Blank clips (`prompt === ""`, no `prompt_spec`) stay lightweight raw (no `"structured-prompts-1"` in `requires`; `Raw text` is immediately editable without `Detach`). The first edit in `Sections`, first Visual Camera Picker apply, or Story Writer run auto-initializes `prompt_spec` v1 atomically; typing directly into `Raw text` on a blank clip keeps it a raw-text clip.
  - `applyPromptSpec(nextSpec, {structural = false})`: deep-clones/normalizes `nextSpec`, assigns `video.prompt_spec = nextSpec`, compiles `video.prompt = compilePromptSpec(nextSpec)` (and renders `Raw text` preview with live `carryMs` when `cut: false`), and commits atomically (`host.undoStep()` around `commit()` on structural edits, debounced `typed()` on keystrokes).
  - `detachPromptSpec()`: confirms briefly, locks final compiled `video.prompt`, deletes `video.prompt_spec`, commits with `structural: true`.
  - `convertPromptToStructured({useAi = false})`: runs instant `rawToPromptSpec(video.prompt, { carryMs })` (or `POST /h3c/prompts/convert` `{mode: "ai"}`), commits atomically with `structural: true`, and displays a dismissible status note if `dropped_narratives` or `unparsed_prose_shots` exist.
  - `isPromptAdvanced(box)`: returns `Boolean(box.prompt_spec.advanced)` when `box.prompt_spec` exists; falls back to legacy `hasAdvancedCues` only on raw clips.

### 10.2 `PromptFormPanel` & `Raw text` Preview UX (`web/h3c_prompt_form.mjs`)

- **`Advanced: OFF` layout (User choice `1.A`):**
  - Hides all 6 detail tabs (`Action`, `Camera`, `Effects`, `Lighting`, `Acting`, `Continuity`), leaving top-level tabs `Subjects`, `Summary`, `Retention`, `Shots`, `Sound`, `Music`.
  - Inside each Shot card on `Shots`, displays **3 compact structured fields** plus audio:
    1. **Subject / Scene** (`subject_state.summary`)
    2. **Main Action** (`action_chain.primary_action`, plus any existing `additional_actions`)
    3. **Camera summary bar + Visual Camera Picker icon** (editing `composition` + `camera_chain` via `CameraPickerModal`)
    4. Existing **Dialogue** (`dialogue[]`) & **Scene sound** (`scene_sound`) controls
  - Removes the legacy `Include in prompt` switches (`h3c_prompt_form.mjs:994-1010`) on structured clips, because `prompt_spec` omits empty optional sections cleanly on compile with zero boilerplate. *(design call)*
- **`Advanced: ON` layout:**
  - Reveals the 6 detail tabs (`Action`, `Camera`, `Effects`, `Lighting`, `Acting`, `Continuity`):
    - `Action`: 6-step causal chain (`1. Initial state → 2. Trigger → 3. Primary action (+ extra) → 4. Displacement / momentum → 5. Contact or reaction → 6. Final state`)
    - `Camera`: **Visual Camera Picker** button + `Composition` (`Shot size`, `Framing`) + 6-step Camera chain (`1. Camera position → 2. Movement & Direction → 3. Speed & Amplitude → 4. Subject followed` with `recommendCameraSubjects()` → `5. Focus → 6. Depth of field`)
    - `Effects`: `Physical response` + `Effects[]` (`Trigger → Effect → Motion → Response`)
    - `Lighting`: `Lighting`, `Light direction`, `Colour & contrast`, `Reflections`, `Atmosphere`, `Materials`
    - `Acting`: `Subject state summary`, `Gaze`, `Expression`, `Breathing`, `Posture`, `Hands`
    - `Continuity`: `Continuity anchors`, `Motion recovery`, plus synced read/jump link to `Action → Final state`

```text
┌─ Clip prompt  [ Sections* ]  [ Raw text ]  (Advanced: OFF — User choice 1.A) ─┐
│  [○ Advanced]   (persisted in prompt_spec.advanced — never deletes data)      │
│  [Subjects] [Summary] [Retention] [Shots*] [Sound] [Music]                    │
│                                                                               │
│  ── Shot 1 ─────────────────────────────────────────────────────────────────  │
│  Camera: [Medium wide shot] [Side Tracking · fast · large]   [🎥 Pick Camera] │
│  Subject / Scene  [ <Subject 1> crouched behind damp dumpster, coiled...   ]  │
│  Main Action      [ <Subject 1> lunges forward across wet asphalt...       ]  │
│  Dialogue         [ <Subject 1> (S1), urgent whispered: "Move—now!"        ]  │
│  Scene sound      [ Sharp boot splashes, twin rotor hum overhead, rain...  ]  │
└───────────────────────────────────────────────────────────────────────────────┘

┌─ Clip prompt  [ Sections* ]  [ Raw text ]  (Advanced: ON — Action Chain tab) ─┐
│  [● Advanced]   (persisted in prompt_spec.advanced — never deletes data)      │
│  [Subjects][Summary][Retention][Shots][Action*][Camera][Effects][Light][Act]  │
│                                                                               │
│  ⚠ 1 warning: [Shot 1 · Camera height clash: Low framing vs High aerial]      │
│                                                                               │
│  ── Shot 1 · Action Chain (causal sequence) ────────────────────────────────  │
│  1. Initial state       [ <Subject 1> holds motionless behind dumpster     ]  │
│     ↓                                                                         │
│  2. Trigger             [ A crimson scanning beam clips the steel rim      ]  │
│     ↓                                                                         │
│  3. Primary action      [ <Subject 1> lunges forward across wet asphalt... ]  │
│     ↓                     [+ Add action step]                                 │
│  4. Displacement / mom. [ Drives three rapid paces down-alley...           ]  │
│     ↓                                                                         │
│  5. Contact / reaction  [ Boots slap through puddle; drones bank...        ]  │
│     ↓                                                                         │
│  6. Final state         [ Skids behind corrugated archway, looking back... ]  │
└───────────────────────────────────────────────────────────────────────────────┘

┌─ Clip prompt  [ Sections ]  [ Raw text* ] ────────────────────────────────────┐
│  ℹ Compiled MiniMax-H3 Prompt (Read-Only · Generated from JSON)               │
│    [ Copy ]  [ Edit in Sections ]  [ Detach to raw text ]                     │
│  ┌─────────────────────────────────────────────────────────────────────────┐  │
│  │ subject_definitions:                                                    │  │
│  │ <Subject 1> is Nadia, a young woman in a weathered navy bomber...       │  │
│  │                                                                         │  │
│  │ detailed_description:                                                   │  │
│  │ [Shot 1] Medium wide shot, low three-quarter framing placing...         │  │
│  │ (pure compiled natural prose — zero Key: Value cue lines)               │  │
│  └─────────────────────────────────────────────────────────────────────────┘  │
└───────────────────────────────────────────────────────────────────────────────┘
```

- **Camera Picker integration (`openCameraPicker` / `applyCameraPatch`):**
  - `openCameraPicker()` passes `initialSelection: { framingId: shot.composition.framing_id, movementId: shot.camera_chain.movement_id, variantId: shot.camera_chain.variant_id, cameraSpeed: shot.camera_chain.speed, cameraAmplitude: shot.camera_chain.amplitude }` (auto-initializing `prompt_spec` if opened on a blank clip!).
  - `onApply(patch, selection)` writes `shot.composition` and `shot.camera_chain` (normalizing `speed`/`amplitude` to lowercase) directly in one `applyPromptSpec(..., {structural: true})` call — no duplicate-cue lockouts, no forced `pinAdvanced`, instant clean prose recompilation.
- **Live Contradiction Warnings:** Rendered as compact clickable amber pills above the active tab body (`lintPromptSpec(spec)`), jumping straight to the offending tab/field on click.
- **Non-Empty Legacy Raw-Text Clips (vs Blank Clips):**
  - Blank clips (`prompt === ""`, no `prompt_spec`) show normal empty `Sections` fields (first edit auto-initializes `prompt_spec` v1) and unlocked `Raw text` (no legacy banner).
  - Non-empty raw-text clips without `prompt_spec` show a top banner in `Sections` (`Legacy raw text prompt` + **`Convert to Structured JSON`** + optional **`Decompose with AI`**) with legacy `readPromptFields` editing still functional underneath, and keep `Raw text` unlocked (`readOnly = false`) with a compact **`Convert to Structured JSON`** button.
- **`FieldAssistController` (`web/h3c_field_assist.mjs`):**
  - Sends `prompt_spec` + `field_path` on structured clips (supporting both `Shots` compact fields in `advanced: false` and `detail_*` tabs in `advanced: true`), guards staleness via canonical `JSON.stringify(video.prompt_spec)` comparison, and commits accepted field/block suggestions via `editor.applyPromptSpec()`.

---

## 11. MCP Parity, `coverage.json`, Docs & Shipped Skills

### 11.1 `h3_continuity/agent_api/coverage.json`
- Add route entry:
  ```json
  "POST /h3c/prompts/convert": {
    "status": "mcp_covered",
    "tools": ["h3_prompt_convert"]
  }
  ```
- Keep `coverage.json["nodes"]` unchanged (zero new ComfyUI nodes).
- Update `coverage.json["features"]["clips_prompts_joins_memory_pins"]` to include `"h3_prompt_convert"` and structured `prompt_spec` operations.

### 11.2 MCP Tools (`mcp_adapter/src/h3c_mcp/tools/`)
- **Adapter isolation preserved:** `mcp_adapter/` imports ZERO modules from `h3_continuity/`. Authoritative compilation happens inside the host save routes (`POST /h3c/agent/projects/save` and `PUT /h3c/api/v1/projects/{project_id}`) and host inspection/conversion routes (`POST /h3c/prompts/fields`, `POST /h3c/prompts/convert`).
- **`h3_timeline_edit` (`mcp_adapter/src/h3c_mcp/tools/timeline.py:30-110,503-542,704`):** Add 3 typed operations to `TimelineOperation.op` plus a write-conflict guard on `upsert_box` / `upsert_layer`:
  1. `set_prompt_spec`: params `box_id: str`, `layer_id: str | None = None`, `prompt_spec: dict[str, Any]`. Validates `prompt_spec.get("version") == 1`, assigns `target_video["prompt_spec"]`, ensures `"structured-prompts-1"` in `tl["requires"]`. Host save validates full schema and recompiles `prompt`.
  2. `patch_prompt_spec`: params `box_id: str`, `layer_id: str | None = None`, `prompt_spec_patch: dict[str, Any]`. Supports partial updates to top-level keys (`advanced`, `mode`, `summary`, `style`, `task_types`, `subject_definitions`, `retention_analysis`, `overall_soundscape`, `non_diegetic_music`) and per-shot updates keyed by `shots: [{number, composition?, subject_state?, action_chain?, camera_chain?, environment_feedback?, lighting?, continuity?, dialogue?, scene_sound?, style?, start_ms?, transition?}]` (deep-merging nested objects without clobbering untouched sibling fields). Requires existing `prompt_spec` on target box/layer (raises clear `invalid_arguments` error if raw-only, guiding agent to `h3_prompt_convert` + `set_prompt_spec`).
  3. `detach_prompt_spec`: params `box_id: str`, `layer_id: str | None = None`. Deletes `prompt_spec` while preserving compiled `prompt`, pruning `"structured-prompts-1"` from `tl["requires"]` when unused.
  4. **Write-conflict guard on `upsert_box` / `upsert_layer`** *(design call)*: If the existing box/layer carries `prompt_spec` and `payload` includes a `prompt` string differing from the existing compiled `prompt` WITHOUT updating or removing `prompt_spec`, raise `StudioError(..., code='invalid_arguments', status=400)` telling the caller to use `set_prompt_spec`, `patch_prompt_spec`, or `detach_prompt_spec` (exact-match compiled `prompt` passes as an idempotent no-op).
- **`h3_story_bible_update` (`story.py`):** Returns `prompt_specs: {box_id: spec}` alongside `prompts: {box_id: compiled}` when assigning/applying Cast updates onto structured clips.
- **`h3_prompt_convert` (`mcp_adapter/src/h3c_mcp/tools/story.py`, new `@studio_tool`):**
  - `read_only=True`, `destructive=False`, `idempotent=True`, `open_world=True` (because optional `mode="ai"` may call external LLM; deterministic mode makes no external calls), `routes=("POST /h3c/prompts/convert",)`.
  - Typed params: `mode: Literal["deterministic", "ai"] = "deterministic"`, `prompt: str | None = None`, `target: Target | None = None`, `box_id: str | None = None`, `layer_id: str | None = None`, `advanced: bool | None = None`, `tags: list[dict[str, str]] | None = None`.
  - Returns `{ok, mode, prompt_spec, compiled_prompt, warnings, notes, dropped_narratives, unparsed_prose_shots}`.
- **`h3_prompt_fields` (`story.py:354-390`):** Add optional `prompt_spec: dict[str, Any] | None = None`; returns `{mode, prompt_spec, compiled_prompt, warnings, sections, summary}`.
- **`h3_prompt_assist` (`story.py:392-450`):** Add optional `field_path: str | None = None` and `prompt_spec: dict[str, Any] | None = None` (auto-hydrated from target box/layer when omitted).

### 11.3 Docs & Shipped End-User Skills (Budget Checked)
- **`docs/MCP.md`**: Document `h3_prompt_convert`, the 3 new `h3_timeline_edit` ops (`set_prompt_spec`, `patch_prompt_spec`, `detach_prompt_spec`), and `h3_prompt_fields`/`h3_prompt_assist` structured-prompt support.
- **`guide/automation/mcp.md`** & prompt-editing guide page(s) in `guide/`: Document `prompt_spec` v1 JSON authoring, Shot/Action/Camera chains, read-only compiled `Raw text` preview, Detach/Convert, and `h3_prompt_convert`.
- **Shipped skills (all MUST stay `< 12,500` bytes):**
  - `skills/h3-continuity-api/SKILL.md` (10,623 B → keep `< 11,800` B): add `h3_prompt_convert`, `set_prompt_spec`/`patch_prompt_spec`/`detach_prompt_spec`, `"structured-prompts-1"` flag.
  - `skills/h3-continuity-story/SKILL.md` (11,038 B → keep `< 12,000` B): note `prompt_spec` v1 output from `expand`/`write`/`ripple` and contradiction linting.
  - `skills/h3-continuity-video/SKILL.md` (9,896 B → keep `< 11,500` B): replace legacy `Key: Value` cue-line advice (`L31`) with `prompt_spec` v1 JSON + clean compiled natural prose guidance.
  - `skills/h3-continuity-editing/SKILL.md` (10,677 B → keep `< 11,500` B): add concise note on compiled read-only `Raw text` preview and Detach/Convert.

---

## 12. What's Left to the Builder (Milestone Sequence)

| Milestone | Scope | Key Deliverables |
| --- | --- | --- |
| **SP1 — Core Schema, Shared Compiler, Converter & Linter** | `h3_continuity/prompt_spec.py`, `web/h3c_prompt_spec.mjs`, `tests/fixtures/prompt_spec_golden.json`, `tests/test_prompt_spec.py`, `tests/web/test_prompt_spec.mjs` | Byte-identical Python & JS `compile_prompt_spec(..., carry_ms)`, `raw_to_prompt_spec(..., carry_ms)`, `lint_prompt_spec`, `validate_prompt_spec`, `sync_timeline_prompts`, full 41-entry `CAMERA_VERB_MAP`, unheadered `alignment` preamble, `; {role} reference: @{slot}` & verbatim `story_writer.py:2755-2790` dialogue, passing all ≥ 12 shared golden fixtures. |
| **SP2 — Backend Timeline, Layers, Contracts, Save Sync & Non-Form Readers/Mutators** | `h3_continuity/timeline.py`, `layers.py`, `timeline_prepare.py`, `timeline_api/contracts.py`, `timeline_api/service.py`, `agent_api/projects.py`, `project_store.py`, `routes.py`, `prompt_fields.py`, `story_bible.py`, `still_continuity.py`, `still_prompt_preparation.py` | `"structured-prompts-1"` in `REQUIRES`, `Box.prompt_spec` / `layer.prompt_spec` authoritative recompile + live `carry_ms` in `assemble_prompt`, `join_prompts` header hardening, `sync_timeline_prompts()` across all 3 save routes, Managed API PUT write-conflict 400 guard, `semantic_boxes` mutual exclusion, `POST /h3c/prompts/convert` + upgraded `POST /h3c/prompts/fields`, `story_bible` `prompt_specs` mutations, `still_continuity` `final_state` & last-frame projection from `prompt_spec`. |
| **SP3 — Story Writer & AI Field/Block Assist Migration** | `h3_continuity/story_writer.py`, `h3_continuity/field_assist.py` | `expand`/`write`/`ripple`/`generate_cast` emit & persist `box.prompt_spec` + compiled `box.prompt` (camera-free `summary`, no `shot.description`, Cast binding on `prompt_spec` pre-compile); `field_assist` supports `prompt_spec` + `field_path` + label-free outputs; `POST /h3c/prompts/convert` `mode="ai"`. |
| **SP4 — Studio Frontend UI & Model Mutators (`web/`)** | `web/h3c_timeline_model.mjs`, `h3c_layers.mjs`, `h3c_timeline_editor.mjs`, `h3c_prompt_form.mjs`, `h3c_field_assist.mjs`, `h3c_camera_picker.mjs`, `h3c_prompt_shots.mjs`, `h3c_cast.mjs`, `h3c_shot_split.mjs`, `tools/module_versions.mjs` | Structured `PromptFormPanel` (`Advanced: OFF` compact 3-field Shot card + `Advanced: ON` 6 detail tabs, live contradiction warnings, persisted `Advanced` toggle, no `Include in prompt` switches on structured clips), blank new-clip lazy initialization (`2.1`), `CameraPickerModal` `initialSelection.framingId` recall + direct `prompt_spec` binding, native `splitBox` / `applyImageDescription` / `h3c_cast` `prompt_spec` handling, `promotePatchToClip` detach, live `carryMs` preview, read-only compiled `Raw text` preview + `Detach to raw text` + 1-click `Convert to Structured JSON` (+ AI decompose), headless DOM tests + module version stamping. |
| **SP5 — MCP Parity, `coverage.json`, Docs & Shipped Skills** | `h3_continuity/agent_api/coverage.json`, `mcp_adapter/src/h3c_mcp/tools/{timeline,story}.py`, `mcp_adapter/tests/`, `docs/MCP.md`, `guide/`, `skills/h3-continuity-*/SKILL.md` | `h3_prompt_convert`, `h3_timeline_edit` (`set_prompt_spec`, `patch_prompt_spec`, `detach_prompt_spec` + `upsert_box`/`upsert_layer` write-conflict 400 guard), updated `h3_prompt_fields`, `h3_prompt_assist`, and `h3_story_bible_update`, docs/skills synced (< 12,500 B each), full parity & MkDocs strict build green. |

---

## 13. Verification Plan

Before marking implementation complete, run every check fresh in `.worktrees/feat-structured-prompt-json`:

```sh
# 1. Shared golden-fixture parity (Python + Node) & full JS/Python host suite
node tests/run.mjs

# 2. Fast MCP route/node/web coverage guardrail
python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v

# 3. Standalone MCP adapter tests + bidirectional tool/coverage/docs parity
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v

# 4. ES module cache-bust version check
node tools/module_versions.mjs --check

# 5. Strict MkDocs documentation build
uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site

# 6. Shipped skill size budget check (every SKILL.md < 12,500 bytes) & diff hygiene
git diff --check
```

Additionally, verify manually in a live ComfyUI Studio browser session:
1. Expand a clip with Story Writer (`Advanced` ON) → confirm `box.prompt_spec` is persisted, `Raw text` shows read-only clean natural prose with **zero `Key: Value` lines**, and `Sections` shows populated Action/Camera/Lighting/Acting/Continuity tabs.
2. Open `CameraPickerModal` on Shot 1, switch framing + movement → confirm compiled prose updates cleanly with zero leftover phrasing from the previous framing/movement.
3. Toggle `Advanced` OFF → confirm compiled prose shortens without confirmation prompt; reload page; toggle `Advanced` ON → confirm all advanced fields and compiled detail reappear intact.
4. Intentionally introduce a low-framing vs high-aerial clash or `Deep focus` vs `Rack focus` clash → confirm non-blocking amber warning appears and jumps to the field on click.
5. Click `Detach to raw text` → confirm `Raw text` unlocks with compiled prose and `prompt_spec` is removed; click `Convert to Structured JSON` on a legacy clip → confirm clean round-trip and instant Undo (`Ctrl+Z`).
