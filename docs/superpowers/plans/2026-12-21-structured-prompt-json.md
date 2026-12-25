# Structured Prompt JSON Schema (prompt_spec v1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace raw `Key: Value` cue-line prompt patching with a persisted, typed JSON schema (`box.prompt_spec` & `layer.prompt_spec`, v1) compiled deterministically in both Python and JavaScript into clean, natural MiniMax-H3 shot prose with zero cue-label leakage, live contradiction linting, read-only compiled `Raw text` preview, Detach/Convert flows, Story Writer & AI Assist alignment, and full MCP/docs/skills parity.

**Architecture:** A mirrored zero-dependency compiler/converter/linter pair (`h3_continuity/prompt_spec.py` ↔ `web/h3c_prompt_spec.mjs`) locked byte-for-byte by `tests/fixtures/prompt_spec_golden.json` compiles `prompt_spec` v1 (`requires: ["structured-prompts-1"]`) into canonical MiniMax-H3 sections with label-free natural shot prose. Backend parse, assembly (`carry_ms` clock shift), and all three save endpoints compile authoritatively from `prompt_spec` so MiniMax-H3 never renders stale text and `mcp_adapter/` stays 100% isolated from `h3_continuity`. Non-form mutators (`story_bible`, `h3c_shot_split`, `applyImageDescription`, `still_continuity`) read/update `prompt_spec` directly while `PromptFormPanel` binds straight to JSON with persisted `advanced: bool` and Model 1 read-only `Raw text` preview.

**Tech Stack:** Python 3.10+ stdlib (`re`, `json`, `copy`, `unittest`, ComfyUI portable Python), vanilla ES modules (`.mjs`, Node `node --test` with `tests/web/fake_dom.mjs`), FastMCP + Pydantic v2 (`mcp_adapter/` via `uv`), MkDocs (`--strict`).

**Spec:** `docs/superpowers/specs/2026-12-21-structured-prompt-json-design.md`

## Global Constraints

- **Zero third-party dependencies in core compiler:** `h3_continuity/prompt_spec.py` uses Python stdlib only (`copy`, `json`, `re`) with zero import of `camera_catalog.py`; `web/h3c_prompt_spec.mjs` is a zero-dep vanilla ES module stamped via `node tools/module_versions.mjs --write`.
- **Byte-identical Python ↔ JS parity:** `compile_prompt_spec`/`compilePromptSpec`, `raw_to_prompt_spec`/`rawToPromptSpec`, and `lint_prompt_spec`/`lintPromptSpec` MUST match byte-for-byte on every fixture in `tests/fixtures/prompt_spec_golden.json` (≥ 12 fixtures).
- **Zero `Key: Value` cue labels inside compiled `[Shot N]` blocks** and **zero redundant `shot.description` / `shot.narrative` field** on `prompt_spec` v1.
- **Exact canonical formatting:** Unheadered leading `alignment` preamble (`alignment` alone never triggers `full_ref` in `mode: "auto"`), `subject_definitions[].sources` stored as bare `{slot: "image1", role: "appearance"}` serialized as `; {role} reference: @{slot}` (or `; reference: @{slot}` when empty), dialogue formatted verbatim via `story_writer.py:2755-2790`, clip-local `shot.start_ms` shifted by `carry_ms = round(carried * 1000 / FPS)` on continuing clips (`cut: false`), permissive string catalog IDs (`framing_id`/`movement_id`/`variant_id`), and canonical lowercase enums for `speed` (`""|"slow"|"normal"|"fast"`) and `amplitude` (`""|"small"|"normal"|"large"`).
- **Feature token & compatibility:** Feature flag `"structured-prompts-1"` in `timeline.requires`; zero new ComfyUI nodes (`coverage.json["nodes"]` unchanged); Managed API `semantic_boxes` (`h3_prompt_ir`/`schema`/`compile`) untouched and mutually exclusive with `box.prompt_spec`; legacy raw-text clips stay untouched until explicit Convert or Story Writer expansion.
- **MCP isolation & skill budget:** Zero imports of `h3_continuity`, ComfyUI, `torch`, `folder_paths`, or `av` inside `mcp_adapter/`; every `skills/h3-continuity-*/SKILL.md` MUST remain `<= 12,500` bytes (verified by `test_skill_pack.py`).
- **Windows ComfyUI Python test invocation:** `COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest ...` (and `node tests/run.mjs` for full JS + host Python).

## Review Focus

1. **Non-form mutators silently wiped by authoritative recompile:** Cast assignment (`story_bible.assign`, `story_writer.generate_cast`, `h3c_cast.mjs`), shot splitting (`h3c_shot_split.splitBox`), image description sync (`applyImageDescription`), patch promotion (`promotePatchToClip`), and last-frame still projection (`still_continuity.extract_closing_end_state` / `project_last_frame_prompt`) must update/read/detach `prompt_spec` cleanly so parse/save never overwrites Cast/split edits or drops `final_state`. Pinned in **Task 2** (`test_story_bible_assign_updates_prompt_spec_and_survives_save`, `test_still_continuity_reads_final_state_from_prompt_spec`) and **Task 4** (`test_shot_split_natively_splits_prompt_spec_and_shifts_start_ms`, `test_apply_image_description_updates_prompt_spec_subject_definitions`, `test_promote_patch_detaches_prompt_spec`, `test_cast_apply_updates_prompt_specs_atomically`).
2. **Continuing-clip (`cut: false`) `start_ms` drift across `cut` or `context_frames` changes:** `shot.start_ms` must stay clip-local on disk while `compile_prompt_spec(..., carry_ms)` shifts `At MM:SS.mmm,` by `round(carried * 1000 / FPS)` at render/preview time without mutating stored `prompt_spec`. Pinned in **Task 1** (`test_continuing_clip_carry_ms_shifts_shot_clock_without_mutating_spec`), **Task 2** (`test_assemble_prompt_applies_live_carry_ms_for_continuing_clip`), and **Task 4** (`test_raw_preview_displays_carry_shifted_clock_while_persisting_local_start_ms`).
3. **Unheadered `alignment` preamble breaking Base mode or shared `join_prompts`/`assemblePrompt`:** Leading alignment lines must stay unheadered before `integrated_multimodal_description:` (never forcing `detailed_description:`), and `join_prompts`/`assemblePrompt` must insert shared `timeline.prompt` cleanly before `[Shot 1]` even when `subject_definitions:` is absent. Pinned in **Task 1** (`test_alignment_preamble_unheadered_and_preserves_base_mode`), **Task 2** (`test_join_prompts_handles_alignment_and_summary_without_subject_definitions`), and **Task 4** (`test_assemble_prompt_handles_alignment_and_summary_only_structured_prompt`).
4. **Silent data loss when external MCP / Managed API callers write raw `prompt` onto a `prompt_spec`-backed clip:** Sending a differing raw `prompt` via `upsert_box`/`upsert_layer` or Managed API `PUT` without updating/detaching `prompt_spec` must fail loudly with `400 / invalid_arguments`, while resending the exact compiled `prompt` passes idempotently. Pinned in **Task 2** (`test_managed_api_put_rejects_conflicting_raw_prompt_on_structured_box_and_allows_idempotent_match`) and **Task 5** (`test_upsert_box_and_layer_reject_conflicting_raw_prompt_on_prompt_spec`).
5. **`Advanced: OFF` reload persistence + blank-clip lazy initialization:** Toggling `Advanced: OFF` must hide all 6 detail tabs, render the compact 3-field Shot card (`Subject / Scene`, `Main Action`, `Camera bar + Picker`), compile concise prose, and keep every advanced subfield intact across reload; brand-new blank clips (`prompt === ""`) must auto-initialize `prompt_spec` on first `Sections` edit / Camera Picker apply while remaining lightweight raw when typing directly into `Raw text`. Pinned in **Task 1** (`test_advanced_toggle_off_compiles_concise_without_mutating_stored_fields`) and **Task 4** (`test_advanced_off_renders_3_field_card_hides_detail_tabs_and_preserves_fields_across_reload`, `test_blank_clip_auto_initializes_on_sections_edit_and_stays_raw_on_raw_typing`).

---

## File Ownership Map (Swarm-Safe, Zero Overlap)

| Task | Parallelism | Owned Files (Exclusive) |
| --- | --- | --- |
| **Task 1** | Sequential foundation | `h3_continuity/prompt_spec.py` (new), `web/h3c_prompt_spec.mjs` (new), `tests/fixtures/prompt_spec_golden.json` (new), `tests/python/test_prompt_spec.py` (new), `tests/js/prompt_spec.test.mjs` (new) |
| **Task 2** | Parallel after Task 1 | `h3_continuity/timeline.py`, `h3_continuity/layers.py`, `h3_continuity/project_store.py`, `h3_continuity/agent_api/projects.py`, `h3_continuity/timeline_api/contracts.py`, `h3_continuity/timeline_api/service.py`, `h3_continuity/timeline_prepare.py`, `h3_continuity/story_bible.py`, `h3_continuity/still_continuity.py`, `h3_continuity/still_prompt_preparation.py`, `h3_continuity/prompt_fields.py`, `tests/python/test_prompt_spec_backend.py` (new) |
| **Task 3** | Parallel after Task 1 | `h3_continuity/story_writer.py`, `h3_continuity/field_assist.py`, `h3_continuity/routes.py`, `tests/python/test_prompt_spec_ai.py` (new) |
| **Task 4** | Parallel after Task 1 | `web/h3c_timeline_model.mjs`, `web/h3c_layers.mjs`, `web/h3c_prompt_form.mjs`, `web/h3c_camera_picker.mjs`, `web/h3c_field_assist.mjs`, `web/h3c_cast.mjs`, `web/h3c_shot_split.mjs`, `web/h3c_prompt_shots.mjs`, `web/h3c_timeline_editor.mjs`, `web/h3c_timeline.js`, `tests/web/prompt_spec_ui.test.mjs` (new), `tests/web/camera_picker.test.mjs`, `tests/js/prompt_spec_model.test.mjs` (new) |
| **Task 5** | Parallel after Task 1 | `mcp_adapter/src/h3c_mcp/tools/timeline.py`, `mcp_adapter/src/h3c_mcp/tools/story.py`, `mcp_adapter/tests/test_timeline_edit.py`, `mcp_adapter/tests/test_domain_tools.py`, `mcp_adapter/tests/test_documentation.py`, `h3_continuity/agent_api/coverage.json`, `docs/MCP.md`, `guide/automation/mcp.md`, `guide/build/prompts.md`, `guide/story/writer.md`, `skills/h3-continuity-api/SKILL.md`, `skills/h3-continuity-story/SKILL.md`, `skills/h3-continuity-editing/SKILL.md`, `skills/h3-continuity-video/SKILL.md` |
| **Task 6** | Final integration gate | `docs/roadmap-discipline/phases/2026-12-21-structured-prompt-json.md` (new), `docs/roadmap-discipline/features.md` |

---

### Task 1: Core `prompt_spec` v1 Compiler, Converter, Linter & Shared Golden Fixtures (Python + JS)

**Files:**
- Create: `h3_continuity/prompt_spec.py`
- Create: `web/h3c_prompt_spec.mjs`
- Create: `tests/fixtures/prompt_spec_golden.json`
- Create: `tests/python/test_prompt_spec.py`
- Create: `tests/js/prompt_spec.test.mjs`

**Interfaces:**
- Consumes: `h3_continuity/h3_prompt_validate.py:lint_screen_fx` (lazy import inside `lint_prompt_spec` for CFG=1 tokens; mirrored regex table in `web/h3c_prompt_spec.mjs`); `web/h3c_camera_catalog.mjs` ONLY inside tests (never imported by `prompt_spec.py` or `h3c_prompt_spec.mjs`).
- Produces (Python `h3_continuity/prompt_spec.py`):
  - `FEATURE: str = "structured-prompts-1"`
  - `CAMERA_VERB_MAP: dict[str, str]` (all 40 non-static `web/h3c_camera_catalog.mjs` movements + `"dolly in"`/`"dolly out"`)
  - `STATIC_MOVEMENTS: frozenset[str]` (`{"static", "static shot", "fixed", "locked-off", "locked off"}`)
  - `LOW_FRAMING_IDS: frozenset[str]`, `HIGH_FRAMING_IDS: frozenset[str]` (exact verified sets from spec §8)
  - `SPEED_ENUM = ("", "slow", "normal", "fast")`, `AMPLITUDE_ENUM = ("", "small", "normal", "large")`
  - `create_empty_prompt_spec(*, advanced: bool = False) -> dict`
  - `normalize_prompt_spec(spec: dict) -> dict` (fills defaults, strips accidental `@` on `sources[].slot` & trailing `" reference"` on `sources[].role`, lowercases `speed`/`amplitude`, preserves `@imageN`/`<Subject N>`/`<d>` tokens)
  - `validate_prompt_spec(spec: dict, *, strict_keys: bool = True) -> dict` (raises `ValueError` on `version != 1`, empty `shots`, non-increasing `start_ms`, invalid `speed`/`amplitude`/`mode`/`transition`, unknown keys when `strict_keys=True`, or non-string catalog IDs > 64 chars; returns normalized copy)
  - `compile_prompt_spec(spec: dict, *, carry_ms: int = 0) -> str`
  - `raw_to_prompt_spec(raw_text: str, *, advanced: bool | None = None, tags: list[dict] = (), carry_ms: int = 0) -> dict` returning `{"prompt_spec": dict, "compiled_prompt": str, "warnings": list[dict], "notes": list[str], "dropped_narratives": list[dict], "unparsed_prose_shots": list[int]}`
  - `lint_prompt_spec(spec: dict, *, allowed_context: str = "", shared_prompt: str = "") -> list[dict]` (each warning `{code, severity, shot, path, message}`)
  - `sync_timeline_prompts(timeline_dict: dict) -> dict` (validates every `box.prompt_spec` & `layer.prompt_spec`, recompiles `box["prompt"]`/`layer["prompt"]` with `carry_ms=0`, adds/prunes `"structured-prompts-1"` in `timeline_dict["requires"]`)
  - `patch_prompt_spec(spec: dict, patch: dict) -> dict` (deep-merges top-level keys + per-shot `shots[]` keyed by `number` and returns validated spec)
  - `prompt_spec_json_schema(*, advanced: bool = True, strict_llm: bool = False) -> dict` (shared by `timeline_api/contracts.py`, `story_writer.py`, and `POST /h3c/prompts/convert`)
  - `from_story_reply(data: dict, *, advanced: bool = False, duration_s: float | None = None) -> dict` (normalizes LLM clip reply into validated `prompt_spec` v1, clamping shot timestamps within `duration_s`)
- Produces (JS `web/h3c_prompt_spec.mjs` — exact camelCase mirrors):
  - `FEATURE = 'structured-prompts-1'`, `CAMERA_VERB_MAP`, `STATIC_MOVEMENTS`, `LOW_FRAMING_IDS`, `HIGH_FRAMING_IDS`, `SPEED_ENUM`, `AMPLITUDE_ENUM`
  - `createEmptyPromptSpec({ advanced = false } = {})`
  - `normalizePromptSpec(spec)`, `validatePromptSpec(spec, { strictKeys = true } = {})`
  - `compilePromptSpec(spec, { carryMs = 0 } = {})`
  - `rawToPromptSpec(rawText, { advanced = null, tags = [], carryMs = 0 } = {})`
  - `lintPromptSpec(spec, { allowedContext = '', sharedPrompt = '' } = {})`
  - `patchPromptSpec(spec, patch)`

- [ ] **Step 1: Author shared golden fixtures in `tests/fixtures/prompt_spec_golden.json`**

Include all 12 fixtures specified in spec §6.6:
1. `nadia_ref2va_advanced`: Full Ref2VA Example 1 (`sources: [{slot: "image1", role: "appearance"}]`, `framing_id: "comp-low-3-4"`, `movement_id: "move-side-track"`, `variant_id: "side-track"`, `speed: "fast"`, `amplitude: "large"`, verbatim dialogue `<Subject 1> (S1), urgent whispered, says: <d>[English] Move—now!</d>`) asserting exact `compiled_prompt` with zero `Key: Value` labels.
2. `nadia_ref2va_concise`: Same spec with `advanced: false` verifying concise output while advanced fields stay untouched.
3. `base_two_shot_carry`: Base 2-shot clip (`cut` + `continue`, `start_ms: 2500`) with expected output at BOTH `carry_ms=0` (`At 00:02.500,`) and `carry_ms=500` (`At 00:03.000,`).
4. `base_flf2va_alignment`: Base-mode clip with unheadered `alignment` preamble (`mode: "auto"` stays `integrated_multimodal_description:`), round-tripping through `raw_to_prompt_spec`.
5. `static_camera_suppression`: `movement: "Static Shot"` with populated `speed`/`direction` emits `"The camera remains static, framing <Subject 1>."` and triggers `static_camera_motion_clash`.
6. `multi_action_effects_dialogue`: `additional_actions[]`, 2 `effects[]`, voiceover + singing + cutoff dialogue lines.
7. `empty_role_and_custom_move`: `{slot: "image1", role: ""}` → `; reference: @image1`, custom movement `"gliding sideways on rails"`, preserved `@image1`/`@video1`/`@audio1` tokens.
8. `raw_legacy_37_cues`: Legacy `Key: Value` prompt exercising all 37 `SHOT_FIELDS` cues + `carry_ms=500` timestamp subtraction.
9. `raw_hybrid_dropped_narrative`: Legacy prompt with both `[Shot 1]` prose AND `Composition:`/`Action:`/`Camera movement:` cues → `dropped_narratives` has Shot 1 prose, compiled output has zero contradiction.
10. `raw_pure_prose`: Unlabelled prose clip → `action_chain.primary_action` populated + `unparsed_prose_shots: [1]`.
11. `contradiction_linter_matrix`: Cases triggering each of the 6 warning codes (`camera_height_clash` with `lens-fisheye-low-8` & `height-over-head`, `dof_focus_clash`, `summary_camera_leak`, `static_camera_motion_clash`, `unsolicited_screen_fx`, `unbound_subject_ref`) with exact `{code, shot, path}`.
12. `all_41_catalog_movements`: Expected compiled camera clause for every one of the 41 `camera_movement` strings in `web/h3c_camera_catalog.mjs`.

- [ ] **Step 2: Write failing Python & JS test suites (`tests/python/test_prompt_spec.py` & `tests/js/prompt_spec.test.mjs`)**

Include golden-fixture assertions plus the pinned Review Focus tests in both languages:
```python
def test_golden_compile_raw_and_lint_parity(self): ...
def test_continuing_clip_carry_ms_shifts_shot_clock_without_mutating_spec(self):
    spec = copy.deepcopy(BASE_TWO_SHOT_SPEC)
    out = compile_prompt_spec(spec, carry_ms=500)
    self.assertIn("[Shot 2] At 00:03.000,", out)
    self.assertEqual(spec["shots"][1]["start_ms"], 2500)
def test_alignment_preamble_unheadered_and_preserves_base_mode(self):
    out = compile_prompt_spec(FLF2VA_ALIGNMENT_SPEC)
    self.assertTrue(out.startswith("How the reference pictures align"))
    self.assertNotIn("alignment:", out)
    self.assertIn("\n\nintegrated_multimodal_description:\n", out)
def test_advanced_toggle_off_compiles_concise_without_mutating_stored_fields(self):
    spec = copy.deepcopy(NADIA_SPEC)
    spec["advanced"] = False
    out = compile_prompt_spec(spec)
    self.assertNotIn("crimson scanning beam clips", out)
    self.assertEqual(spec["shots"][0]["action_chain"]["trigger"], NADIA_SPEC["shots"][0]["action_chain"]["trigger"])
def test_all_41_catalog_movements_covered_in_camera_verb_map(self): ...
def test_sync_timeline_prompts_maintains_requires_and_recompiles_boxes_and_layers(self): ...
```
Mirror the exact same test names and assertions in `tests/js/prompt_spec.test.mjs`.

- [ ] **Step 3: Run both test suites to verify they fail**

Run:
```sh
node --test tests/js/prompt_spec.test.mjs
COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p test_prompt_spec.py -v
```
Expected: FAIL (`ModuleNotFoundError` / `ERR_MODULE_NOT_FOUND`).

- [ ] **Step 4: Implement `h3_continuity/prompt_spec.py` (pure Python stdlib)**

Implement all exported symbols in `Interfaces` following spec §§5–8 verbatim:
- Normalization (`clean_line`, `sentence`, `strip_end_punct`, `clause_lower` with exact closed starter word set from spec §6.1).
- Unheadered `alignment` preamble, `; {role} reference: @{slot}` / `; reference: @{slot}`, verbatim dialogue line grammar matching `story_writer.py:2755-2790`.
- Complete 40-entry `CAMERA_VERB_MAP` + `STATIC_MOVEMENTS` + fallback rule from spec §6.4.
- `raw_to_prompt_spec` covering all 37 `SHOT_FIELDS`, hybrid `dropped_narratives`, pure-prose `unparsed_prose_shots`, and `carry_ms` clock subtraction.
- `lint_prompt_spec` with all 6 warning codes (`LOW_FRAMING_IDS`/`HIGH_FRAMING_IDS`, DoF/focus, summary camera leak, static motion clash, `lint_screen_fx` with field `path`, unbound `<Subject N>`).
- `sync_timeline_prompts`, `patch_prompt_spec`, `prompt_spec_json_schema`, and `from_story_reply`.

- [ ] **Step 5: Implement `web/h3c_prompt_spec.mjs` (zero-dep vanilla ES mirror)**

Mirror `h3_continuity/prompt_spec.py` 1-to-1 with identical `CLAUSE_STARTERS`, `CAMERA_VERB_MAP`, `STATIC_MOVEMENTS`, `LOW_FRAMING_IDS`, `HIGH_FRAMING_IDS`, CFG=1 `SCREEN_FX` regex list, `compilePromptSpec`, `rawToPromptSpec`, `lintPromptSpec`, `normalizePromptSpec`, `validatePromptSpec`, `patchPromptSpec`, and `createEmptyPromptSpec`.

- [ ] **Step 6: Run Python & JS test suites to verify byte-identical parity**

Run:
```sh
node --test tests/js/prompt_spec.test.mjs
COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p test_prompt_spec.py -v
```
Expected: 100% PASS in both runtimes with zero diffs against `tests/fixtures/prompt_spec_golden.json`.

- [ ] **Step 7: Commit Task 1**

```bash
git add h3_continuity/prompt_spec.py web/h3c_prompt_spec.mjs tests/fixtures/prompt_spec_golden.json tests/python/test_prompt_spec.py tests/js/prompt_spec.test.mjs
git commit -m "feat(prompt-spec): add shared Python/JS v1 schema, prose compiler, converter, and linter"
```

---

### Task 2: Backend Timeline, Layers, Save Sync, Managed API, Cast/Bible, Still Continuity & `prompt_fields`

**Files:**
- Modify: `h3_continuity/timeline.py:55-86,745-780,1723-1748,2016-2106`
- Modify: `h3_continuity/layers.py:12-20,75-115,222-235`
- Modify: `h3_continuity/project_store.py:601-645`
- Modify: `h3_continuity/agent_api/projects.py:396-445`
- Modify: `h3_continuity/timeline_api/contracts.py:147-162`
- Modify: `h3_continuity/timeline_api/service.py:155-194`
- Modify: `h3_continuity/timeline_prepare.py:518-542`
- Modify: `h3_continuity/story_bible.py:318-378`
- Modify: `h3_continuity/still_continuity.py:858-965`
- Modify: `h3_continuity/still_prompt_preparation.py:595-610`
- Modify: `h3_continuity/prompt_fields.py:358-391`
- Create: `tests/python/test_prompt_spec_backend.py`

**Interfaces:**
- Consumes (from Task 1 `h3_continuity/prompt_spec.py`): `FEATURE`, `validate_prompt_spec`, `compile_prompt_spec`, `lint_prompt_spec`, `sync_timeline_prompts`, `prompt_spec_json_schema`.
- Produces:
  - `timeline.Box.prompt_spec: dict | None = None`, `timeline.STRUCTURED_PROMPTS_FEATURE = prompt_spec.FEATURE` in `timeline.REQUIRES`
  - `timeline.assemble_prompt(timeline, index, context=0) -> str` (passes live `carry_ms = 0 if is_fresh(timeline, index) else round(context * 1000 / FPS)` when `box.prompt_spec` is set; `plan_box` passes `context`)
  - `layers.FIELDS` includes `"prompt_spec"`; `layers._layer` validates/recompiles; `layers.view` forwards `prompt_spec`
  - `project_store.save_current`, `agent_api/projects.save`, `timeline_api/service.{create_project,update_project}` all call `prompt_spec.sync_timeline_prompts(timeline_dict)` before persistence; `service.update_project` raises `APIError("invalid_arguments", ..., status=400)` on raw `prompt` write-conflict against unchanged `prompt_spec`
  - `story_bible.assign(timeline, box_id, entity_id) -> dict` returns `prompt_specs: {box_id: spec}` (or `{}` when unchanged/raw) alongside `prompts: {box_id: compiled}` (`story_bible.apply()` continues never mutating clip prompts)
  - `still_continuity.extract_closing_end_state(prompt, *, shot_number=None, prompt_spec=None) -> str` & `project_last_frame_prompt(prompt, ..., prompt_spec=None) -> str`
  - `prompt_fields.request(body) -> dict` accepts `{prompt_spec}` or resolves `clip.get("prompt_spec")` and returns `{mode: "structured"|"raw", prompt_spec, compiled_prompt, structured, sections, summary, warnings}`

- [ ] **Step 1: Write failing backend integration tests in `tests/python/test_prompt_spec_backend.py`**

Pin all backend Review Focus requirements + contracts:
```python
def test_parse_requires_feature_flag_and_authoritatively_recompiles_stale_prompt(self): ...
def test_layer_prompt_spec_validates_and_recompiles_in_view(self): ...
def test_assemble_prompt_applies_live_carry_ms_for_continuing_clip(self):
    # cut=False, context=12 -> carry_ms=500 -> Shot 2 shifts 00:02.500 -> 00:03.000; box.prompt_spec stays 2500
def test_join_prompts_handles_alignment_and_summary_without_subject_definitions(self): ...
def test_semantic_boxes_mutually_exclusive_with_box_prompt_spec(self): ...
def test_project_store_and_agent_save_sync_prompts_and_requires(self): ...
def test_managed_api_put_rejects_conflicting_raw_prompt_on_structured_box_and_allows_idempotent_match(self): ...
def test_story_bible_assign_updates_prompt_spec_and_survives_save(self): ...
def test_still_continuity_reads_final_state_from_prompt_spec(self): ...
def test_prompt_fields_request_returns_structured_mode_compiled_prompt_and_linter_warnings(self): ...
```

- [ ] **Step 2: Run backend tests to verify they fail**

Run: `COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p test_prompt_spec_backend.py -v`
Expected: FAIL.

- [ ] **Step 3: Wire `timeline.py` and `layers.py`**

- Add `STRUCTURED_PROMPTS_FEATURE = prompt_spec.FEATURE` to `REQUIRES` (`timeline.py:58-59`), add `prompt_spec: dict | None = None` to `Box` (`:65-85`), validate & authoritatively recompile in `_box(raw, n, requires)` (`:745-779`), pass `context` from `plan_box` (`:2016`) into `assemble_prompt(timeline, index, context=0)` (`:1723-1736`) computing `carry_ms`, and add `"summary:"`, `"retention_analysis:"`, `"detailed_description:"` to `join_prompts` (`:1741`).
- Add `"prompt_spec"` to `layers.FIELDS` (`layers.py:16`), validate/recompile in `_layer()` (`:75-112`, checking `prompt_spec.FEATURE in requires`), and pass `prompt_spec` in `layers.view()` (`:222-227`).

- [ ] **Step 4: Wire save sync, Managed API contract/conflict guard & `semantic_boxes` mutual exclusion**

- Call `prompt_spec.sync_timeline_prompts` in `project_store.save_current` (`:616`, serving `POST /h3c/projects/{id}/save`), `agent_api/projects.save` (`:408`, before `timeline.parse`), and `timeline_api/service.py` (`create_project` `:160`, `update_project` `:185`).
- In `timeline_api/service.py:update_project`, add the write-conflict check before `sync_timeline_prompts`: if an existing box/layer has `prompt_spec`, the incoming box/layer has identical `prompt_spec`, and incoming `prompt` differs from the compiled prompt of that `prompt_spec`, raise `APIError("invalid_arguments", ..., status=400)`.
- In `timeline_api/contracts.py:148-160`, add `"prompt_spec": prompt_spec.prompt_spec_json_schema(advanced=True)` onto `layer` and `box` schemas.
- In `timeline_prepare.py:518-539` (`semantic_for`), reject `semantic_boxes[box_id]` if `box.get("prompt_spec")` is present.

- [ ] **Step 5: Wire `story_bible.py`, `still_continuity.py`, `still_prompt_preparation.py` & `prompt_fields.py`**

- In `story_bible.assign()` (`:318-376`), when `box.get("prompt_spec")` is present, append the new `{target, description, sources}` entry to `spec["subject_definitions"]` (and sync `retention_analysis`), recompile `text = prompt_spec.compile_prompt_spec(spec)`, update `trial["boxes"][index]` with both `prompt_spec` & `prompt` + `requires`, and return `prompt_specs: {box_id: spec}` alongside `prompts: {box_id: text}`.
- In `still_continuity.py:858-963`, extend `extract_closing_end_state` and `project_last_frame_prompt` with `prompt_spec=None` so structured boxes read `shots[-1].action_chain.final_state` directly and project closing state without `initial_state`/`trigger`; pass `box.get("prompt_spec")` at `still_prompt_preparation.py:605`.
- In `prompt_fields.py:358-391`, accept `{prompt_spec}` or `clip.get("prompt_spec")`, returning `mode: "structured" | "raw"`, `prompt_spec`, `compiled_prompt`, backward-compatible `sections` synthesized from `prompt_spec`, enriched `summary`, and combined `lint_prompt_spec` + `lint_continuation_pair` warnings.

- [ ] **Step 6: Run Task 2 tests & related backend regression suites**

Run:
```sh
COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p test_prompt_spec_backend.py -v
COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest tests/test_prompt_fields.py tests/python/test_cast_assignment.py tests/python/test_still_continuity.py tests/python/test_layers.py tests/python/test_project_store.py -v
```
Expected: 100% PASS.

- [ ] **Step 7: Commit Task 2**

```bash
git add h3_continuity/timeline.py h3_continuity/layers.py h3_continuity/project_store.py h3_continuity/agent_api/projects.py h3_continuity/timeline_api/contracts.py h3_continuity/timeline_api/service.py h3_continuity/timeline_prepare.py h3_continuity/story_bible.py h3_continuity/still_continuity.py h3_continuity/still_prompt_preparation.py h3_continuity/prompt_fields.py tests/python/test_prompt_spec_backend.py
git commit -m "feat(backend): persist box/layer prompt_spec with authoritative compile, save sync, bible, and still projection"
```

---

### Task 3: Backend Story Writer, Field Assist & `POST /h3c/prompts/convert` Route

**Files:**
- Modify: `h3_continuity/story_writer.py:310-575,2793-3028,3181-3235,3301-3325,3665-3722,4155-4227`
- Modify: `h3_continuity/field_assist.py:86-456,820-900,1130-1490`
- Modify: `h3_continuity/routes.py:168-178,1540-1565`
- Create: `tests/python/test_prompt_spec_ai.py`

**Interfaces:**
- Consumes (from Task 1 `h3_continuity/prompt_spec.py`): `FEATURE`, `compile_prompt_spec`, `raw_to_prompt_spec`, `lint_prompt_spec`, `validate_prompt_spec`, `from_story_reply`, `prompt_spec_json_schema`.
- Produces:
  - `story_writer.expand_clip` / `write_story` / `ripple_downstream`: persist `box["prompt_spec"]` + compiled `box["prompt"]` + `"structured-prompts-1"` in `working["requires"]` (with Cast `<Subject N>` injected onto `prompt_spec` pre-compile; plain-prose fallback still writes raw `box["prompt"]` only); `story_writer.generate_cast` updates `box["prompt_spec"]` directly on structured clips so cast binding survives save.
  - `story_writer.convert_prompt_with_ai(raw_text, *, advanced=None, tags=(), carry_ms=0, backend_ctx=None) -> dict` returning `{ok: True, mode: "ai", prompt_spec, compiled_prompt, warnings, notes, dropped_narratives, unparsed_prose_shots}`.
  - `field_assist.assist_field(body, *, comfy=None)` & `assist_block(body, *, comfy=None)`: accept optional `prompt_spec: dict` and `field_path: str`, add specs for `subject_state_summary`, `displacement`, `contact_or_reaction`, `final_state`, keep all 44 legacy `field_key` aliases working, and strip any accidental `Key:` prefix / camera-summary leakage.
  - `POST /h3c/prompts/convert` (`routes.CONVERT_PROMPT_ROUTE`): request `{mode?: "deterministic"|"ai", prompt?, timeline?, box?, layer?, advanced?, tags?, carry_ms?}` → response `{ok: true, mode, prompt_spec, compiled_prompt, warnings, notes, dropped_narratives, unparsed_prose_shots}` (400 on invalid input).

- [ ] **Step 1: Write failing AI/route tests in `tests/python/test_prompt_spec_ai.py`**

```python
def test_expand_clip_persists_prompt_spec_and_compiles_label_free_prose_with_cast_bindings(self): ...
def test_expand_clip_prose_fallback_leaves_prompt_spec_absent(self): ...
def test_generate_cast_updates_existing_prompt_spec_without_regex_corruption(self): ...
def test_field_assist_accepts_prompt_spec_and_field_path_for_displacement_and_legacy_aliases(self): ...
def test_convert_route_deterministic_mode_converts_legacy_cues_and_reports_dropped_narratives(self): ...
def test_convert_route_ai_mode_decomposes_pure_prose_preserving_reference_and_dialogue_tokens(self): ...
```

- [ ] **Step 2: Run AI/route tests to verify they fail**

Run: `COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p test_prompt_spec_ai.py -v`
Expected: FAIL.

- [ ] **Step 3: Migrate `story_writer.py` to `prompt_spec` v1**

- Update `_build_clip_structured_format` (`:310-435`) to emit `prompt_spec` v1 shot objects (`composition`, `subject_state`, `action_chain` with `primary_action`/`displacement`/`contact_or_reaction`/`final_state`, `camera_chain`, `environment_feedback`, `lighting`, `continuity`, `dialogue`, `scene_sound` — NO `shot.description`!).
- Update `STRUCTURED_PROMPT_INSTRUCTIONS` (`:469-481`) & `ADVANCED_PROMPT_INSTRUCTIONS` (`:483-575`) to require camera-free `summary` and natural label-free clauses for Action & Camera chains.
- Update `_parse_clip_reply` (`:3181-3217`) to call `prompt_spec.from_story_reply(data, advanced=advanced, duration_s=dur_s)` and return `"prompt_spec": spec` + `"prompt": prompt_spec.compile_prompt_spec(spec)`. Update `_needs_clip_retry` (`:3307-3323`) to count populated advanced fields on `parsed_clip["prompt_spec"]`.
- Update `_apply_cast_bindings` & `expand_clip` (`:3665-3722`) and `generate_cast` (`:4155-4227`) to mutate `spec["subject_definitions"]`/`retention_analysis` before recompiling, persist `box["prompt_spec"]` + `box["prompt"]`, and ensure `"structured-prompts-1"` in `working["requires"]`.
- Add `async def convert_prompt_with_ai(...)` using `prompt_spec.prompt_spec_json_schema(advanced=..., strict_llm=True)`.

- [ ] **Step 4: Update `field_assist.py` and register `POST /h3c/prompts/convert` in `routes.py`**

- In `field_assist.py`, add specs for `subject_state_summary`, `displacement`, `contact_or_reaction`, `final_state`; map legacy aliases (`action` → `primary_action`, `end_state` → `final_state`, `composition` → `composition.framing`, `contact`/`reaction` → `contact_or_reaction`); accept optional `prompt_spec` & `field_path` in `assist_field` and `assist_block` to provide neighboring Action/Camera chain context and forbid cue labels or camera words in `summary`.
- In `routes.py`, register `CONVERT_PROMPT_ROUTE = "/h3c/prompts/convert"` (`POST`) dispatching `mode == "deterministic"` to `prompt_spec.raw_to_prompt_spec` on `_FAST_EXECUTOR` and `mode == "ai"` to `story_writer.convert_prompt_with_ai`.

- [ ] **Step 5: Run Task 3 tests & Story/Field Assist regressions**

Run:
```sh
COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p test_prompt_spec_ai.py -v
COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest tests/python/test_story_writer.py tests/python/test_story_cast_and_write.py tests/python/test_field_assist.py -v
```
Expected: 100% PASS.

- [ ] **Step 6: Commit Task 3**

```bash
git add h3_continuity/story_writer.py h3_continuity/field_assist.py h3_continuity/routes.py tests/python/test_prompt_spec_ai.py
git commit -m "feat(ai): migrate Story Writer and Field Assist to prompt_spec v1 and add /h3c/prompts/convert"
```

---

### Task 4: Studio Frontend — `PromptFormPanel`, `CameraPickerModal`, `FieldAssist`, `Cast`, `ShotSplit` & `TimelineModel`

**Files:**
- Modify: `web/h3c_timeline_model.mjs:880-1025,2029-2055,2141-2172,3500-3555`
- Modify: `web/h3c_layers.mjs:8-10,78-100`
- Modify: `web/h3c_camera_picker.mjs:426-458`
- Modify: `web/h3c_prompt_shots.mjs:29-125`
- Modify: `web/h3c_shot_split.mjs:129-165`
- Modify: `web/h3c_cast.mjs:1055-1095`
- Modify: `web/h3c_field_assist.mjs:330-355,735-765,1185-1230`
- Modify: `web/h3c_prompt_form.mjs:14-135,417-485,650-735,880-1065`
- Modify: `web/h3c_timeline_editor.mjs:873-895,1696-1705,5585-5615`
- Modify: `web/h3c_timeline.js:85-95` (wire `convertPrompt` host callback to `POST /h3c/prompts/convert`)
- Run: `node tools/module_versions.mjs --write`
- Create: `tests/js/prompt_spec_model.test.mjs`
- Create: `tests/web/prompt_spec_ui.test.mjs`
- Modify: `tests/web/camera_picker.test.mjs`

**Interfaces:**
- Consumes (from Task 1 `web/h3c_prompt_spec.mjs`): `FEATURE`, `createEmptyPromptSpec`, `normalizePromptSpec`, `validatePromptSpec`, `compilePromptSpec`, `rawToPromptSpec`, `lintPromptSpec`, `patchPromptSpec`.
- Consumes (from Tasks 2–3 HTTP): `POST /h3c/prompts/convert`, `POST /h3c/timeline/bible` (`prompt_specs`), `POST /h3c/prompt/field-assist` & `block-assist` (`prompt_spec`, `field_path`).
- Produces:
  - `h3c_timeline_model.mjs`: `STRUCTURED_PROMPTS_FEATURE = 'structured-prompts-1'` in `OWN_FEATURES` & `requiredFeatures(state)`; `parseState`/`serialize` persist `box.prompt_spec` & authoritatively compile `box.prompt`; `assemblePrompt(state, index, renderIndex = null, precomputedActive = null, context = 0)` passes live `carryMs` when `prompt_spec` exists and extends line `:2038` regex with `summary:|retention_analysis:|detailed_description:`; `applyImageDescription` updates `box.prompt_spec.subject_definitions`; `promotePatchToClip` detaches `prompt_spec`.
  - `h3c_layers.mjs`: `'prompt_spec'` in `LAYER_FIELDS`; `addVideo` clones `prompt_spec`; `layerView` forwards it.
  - `h3c_camera_picker.mjs`: `CameraPickerModal.open({ initialSelection: { framingId, movementId, variantId, cameraSpeed, cameraAmplitude } })` honors `initialSelection.framingId` directly before cue fallback.
  - `h3c_shot_split.mjs`: `splitBox()` natively splits `prompt_spec` (shots partition, right-half `start_ms` shift, subject/retention/speaker renumbering, endpoint alignment, recompile).
  - `h3c_timeline_editor.mjs`: `applyPromptSpec(nextSpec, { structural })`, `detachPromptSpec()`, `convertPromptToStructured({ useAi })`, read-only compiled `Raw text` preview banner (`Copy`, `Edit in Sections`, `Detach to raw text`), blank-clip lazy init (`2.1`).
  - `h3c_prompt_form.mjs`: `Advanced: OFF` compact 3-field Shot card (`1.A`) with detail tabs hidden & no `Include in prompt` switches; `Advanced: ON` 6 causal detail tabs (`Action`, `Camera`, `Effects`, `Lighting`, `Acting`, `Continuity`) + live clickable contradiction warning bar.

- [ ] **Step 1: Write failing model & headless DOM tests (`tests/js/prompt_spec_model.test.mjs`, `tests/web/prompt_spec_ui.test.mjs`, `tests/web/camera_picker.test.mjs`)**

Pin all frontend Review Focus behaviors:
```js
// tests/js/prompt_spec_model.test.mjs
test('parseState and serialize round-trip box and layer prompt_spec and manage structured-prompts-1');
test('assemblePrompt handles alignment and summary-only structured prompt'); // test_assemble_prompt_handles_alignment_and_summary_only_structured_prompt
test('splitBox natively splits prompt_spec and shifts right-half start_ms'); // test_shot_split_natively_splits_prompt_spec_and_shifts_start_ms
test('applyImageDescription updates prompt_spec subject_definitions and recompiles'); // test_apply_image_description_updates_prompt_spec_subject_definitions
test('promotePatchToClip detaches prompt_spec and prunes requires when unused'); // test_promote_patch_detaches_prompt_spec

// tests/web/prompt_spec_ui.test.mjs
test('Advanced OFF renders 3-field Shot card, hides detail tabs, removes Include in prompt switches, and preserves stored advanced fields across reload'); // test_advanced_off_renders_3_field_card_hides_detail_tabs_and_preserves_fields_across_reload
test('Blank new clip auto-initializes prompt_spec on Sections edit or Camera Picker apply and stays raw on Raw text typing'); // test_blank_clip_auto_initializes_on_sections_edit_and_stays_raw_on_raw_typing
test('Raw text preview displays live carry-shifted clock while keeping clip-local start_ms on disk, and Detach unlocks raw editing'); // test_raw_preview_displays_carry_shifted_clock_while_persisting_local_start_ms
test('Camera Picker apply updates composition + camera_chain with zero contradicting prose and triggers height/DoF warning pills');
test('Cast apply updates prompt_specs atomically without stale wipe'); // test_cast_apply_updates_prompt_specs_atomically

// tests/web/camera_picker.test.mjs
test('CameraPickerModal.open recalls initialSelection.framingId directly');
```

- [ ] **Step 2: Run new JS/Web tests to verify they fail**

Run: `node --test tests/js/prompt_spec_model.test.mjs tests/web/prompt_spec_ui.test.mjs tests/web/camera_picker.test.mjs`
Expected: FAIL.

- [ ] **Step 3: Implement model, layers, shot split, prompt shots, cast & camera picker updates**

- Update `web/h3c_timeline_model.mjs`, `web/h3c_layers.mjs`, `web/h3c_shot_split.mjs`, `web/h3c_prompt_shots.mjs`, `web/h3c_cast.mjs` (applying `answer.prompt_specs` atomically alongside `answer.prompts` at `:1070-1082`), and `web/h3c_camera_picker.mjs:435` (`initialSelection.framingId` recall).

- [ ] **Step 4: Implement `PromptFormPanel`, `FieldAssistController`, `TimelineEditor` & `h3c_timeline.js` UX**

- Update `web/h3c_timeline_editor.mjs` with `applyPromptSpec`, `detachPromptSpec`, `convertPromptToStructured`, read-only compiled `Raw text` preview banner (`Copy` / `Edit in Sections` / `Detach to raw text`), non-empty legacy `Convert to Structured JSON` bar, blank-clip lazy init (`2.1`), live `carryMs` preview, and `isPromptAdvanced` reading `box.prompt_spec.advanced`.
- Update `web/h3c_prompt_form.mjs` for `Advanced: OFF` (`1.A` compact 3-field Shot card, 6 detail tabs hidden, no `Include in prompt` switches) and `Advanced: ON` (6 causal detail tabs, ordered 6-step Action chain & Camera chain, clickable amber contradiction warning bar, direct `CameraPickerModal` binding writing `framing_id`/`movement_id`/`variant_id`/lowercase `speed`/`amplitude`).
- Update `web/h3c_field_assist.mjs` to forward `prompt_spec` + `field_path`, check JSON staleness, and apply via `applyPromptSpec`; wire `/h3c/prompts/convert` in `web/h3c_timeline.js`.
- Run `node tools/module_versions.mjs --write` so all `?v=<hash>` query strings (including new `h3c_prompt_spec.mjs`) are stamped cleanly.

- [ ] **Step 5: Run full JS/Web test suite & module version check**

Run:
```sh
node tools/module_versions.mjs --check
node --test tests/js/*.test.mjs tests/web/*.test.mjs
```
Expected: 100% PASS (zero regressions in existing `prompt_form.test.mjs`, `camera_picker.test.mjs`, `cast_assignment.test.mjs`, `undo_and_history.test.mjs`, etc.).

- [ ] **Step 6: Commit Task 4**

```bash
git add web/ tests/js/prompt_spec_model.test.mjs tests/web/prompt_spec_ui.test.mjs tests/web/camera_picker.test.mjs
git commit -m "feat(ui): bind PromptFormPanel, CameraPicker, Cast, and ShotSplit to prompt_spec v1 with compiled Raw preview"
```

---

### Task 5: MCP Adapter Parity, `coverage.json`, Docs & Shipped End-User Skills

**Files:**
- Modify: `mcp_adapter/src/h3c_mcp/tools/timeline.py:30-115,503-545,695-720`
- Modify: `mcp_adapter/src/h3c_mcp/tools/story.py:354-450`
- Modify: `mcp_adapter/tests/test_timeline_edit.py`
- Modify: `mcp_adapter/tests/test_domain_tools.py`
- Modify: `mcp_adapter/tests/test_documentation.py`
- Modify: `h3_continuity/agent_api/coverage.json`
- Modify: `docs/MCP.md`
- Modify: `guide/automation/mcp.md`
- Modify: `guide/build/prompts.md`
- Modify: `guide/story/writer.md`
- Modify: `skills/h3-continuity-api/SKILL.md`
- Modify: `skills/h3-continuity-story/SKILL.md`
- Modify: `skills/h3-continuity-editing/SKILL.md`
- Modify: `skills/h3-continuity-video/SKILL.md`

**Interfaces:**
- Consumes (via HTTP only — ZERO `h3_continuity` imports): `POST /h3c/prompts/convert`, `POST /h3c/prompts/fields`, `POST /h3c/prompt/field-assist`, `POST /h3c/prompt/block-assist`, `POST /h3c/agent/projects/save`, `PUT /h3c/api/v1/projects/{project_id}`.
- Produces:
  - `h3_timeline_edit` new ops: `set_prompt_spec` (`box_id`, `layer_id?`, `prompt_spec`), `patch_prompt_spec` (`box_id`, `layer_id?`, `prompt_spec_patch`), `detach_prompt_spec` (`box_id`, `layer_id?`) + `upsert_box`/`upsert_layer` write-conflict `StudioError(..., code='invalid_arguments', status=400)` when raw `prompt` differs on a `prompt_spec`-governed box/layer (exact-match compiled `prompt` passes idempotently).
  - New `@studio_tool('h3_prompt_convert', read_only=True, destructive=False, idempotent=True, open_world=True, routes=('POST /h3c/prompts/convert',))` with typed `mode: Literal['deterministic', 'ai'] = 'deterministic'`, `prompt?`, `target?`, `box_id?`, `layer_id?`, `advanced?`, `tags?`.
  - Updated `h3_prompt_fields` (optional `prompt_spec: dict[str, Any] | None = None`) & `h3_prompt_assist` (optional `field_path: str | None = None`, `prompt_spec: dict[str, Any] | None = None`).
  - `coverage.json`: `"POST /h3c/prompts/convert": {"status": "mcp_covered", "tools": ["h3_prompt_convert"]}` + updated `features.clips_prompts_joins_memory_pins`.

- [ ] **Step 1: Write failing MCP adapter tests (`test_timeline_edit.py`, `test_domain_tools.py`, `test_documentation.py`)**

```python
# mcp_adapter/tests/test_timeline_edit.py
def test_set_patch_and_detach_prompt_spec_manage_requires_flag(self): ...
def test_upsert_box_and_layer_reject_conflicting_raw_prompt_on_prompt_spec(self):
    # Differing raw prompt without prompt_spec update raises StudioError(code="invalid_arguments", status=400);
    # exact-match compiled prompt passes idempotently.
def test_patch_prompt_spec_deep_merges_shot_camera_chain_and_rejects_raw_only_box(self): ...

# mcp_adapter/tests/test_domain_tools.py
def test_h3_prompt_convert_posts_to_convert_route_for_deterministic_and_ai_modes(self): ...
def test_h3_prompt_fields_and_assist_forward_prompt_spec_and_field_path(self): ...
def test_h3_story_bible_update_preserves_prompt_specs_delta(self): ...
```

- [ ] **Step 2: Run MCP adapter tests to verify they fail**

Run: `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`
Expected: FAIL on new tests.

- [ ] **Step 3: Implement MCP tool updates & `coverage.json`**

- Add `set_prompt_spec`, `patch_prompt_spec`, `detach_prompt_spec` + write-conflict guard on `upsert_box`/`upsert_layer` in `mcp_adapter/src/h3c_mcp/tools/timeline.py` (with pure-Python stdlib helper maintaining `"structured-prompts-1"` in `requires` — zero `h3_continuity` imports).
- Add `h3_prompt_convert` and extend `h3_prompt_fields` / `h3_prompt_assist` in `mcp_adapter/src/h3c_mcp/tools/story.py`.
- Classify `"POST /h3c/prompts/convert"` and update `features` in `h3_continuity/agent_api/coverage.json`.

- [ ] **Step 4: Sync `docs/MCP.md`, `guide/`, and shipped `skills/h3-continuity-*/SKILL.md`**

- Document `h3_prompt_convert`, `set_prompt_spec`/`patch_prompt_spec`/`detach_prompt_spec`, write-conflict rule, and `prompt_spec` fields in `docs/MCP.md` and `guide/automation/mcp.md`.
- Document `prompt_spec` v1 Shot/Action/Camera chains, compiled read-only `Raw text` preview, Detach/Convert, persisted `Advanced` toggle, and Story Writer output in `guide/build/prompts.md` and `guide/story/writer.md`.
- Update `skills/h3-continuity-{api,story,editing,video}/SKILL.md` concisely (replacing legacy `Key: Value` cue-line advice in `skills/h3-continuity-video/SKILL.md:31`), keeping EVERY `SKILL.md` comfortably `<= 12,500` bytes.

- [ ] **Step 5: Run MCP, skill-pack, strict MkDocs & guardrail checks**

Run standalone in Task 5 (safe even while Task 3 runs in parallel):
```sh
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v
COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests -t . -p test_skill_pack.py -v
uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site
```
Once Task 3 (`POST /h3c/prompts/convert` in `h3_continuity/routes.py`) is merged (or in Task 6 integration), also run:
```sh
COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v
```
Expected: 100% PASS (including every `SKILL.md` <= 12,500 bytes and zero MkDocs warnings).

- [ ] **Step 6: Commit Task 5**

```bash
git add mcp_adapter/ h3_continuity/agent_api/coverage.json docs/MCP.md guide/ skills/
git commit -m "feat(mcp,docs): add h3_prompt_convert, prompt_spec timeline ops, coverage, guide, and skill parity"
```

---

### Task 6: Whole-Branch Independent Review, Full Verification Suite & Phase 30 Roadmap Ledger

**Files:**
- Create: `docs/roadmap-discipline/phases/2026-12-21-structured-prompt-json.md`
- Modify: `docs/roadmap-discipline/features.md`

**Interfaces:**
- Consumes: All deliverables from Tasks 1–5 merged cleanly on `feat/structured-prompt-json`.
- Produces: Verified passing branch + Phase 30 roadmap ledger (`SP1`–`SP5`) validated by `roadmap.mjs check --strict`.

- [ ] **Step 1: Run complete verification matrix fresh across the integrated branch**

Run:
```sh
node tools/module_versions.mjs --check
node tests/run.mjs
COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v
COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests -t . -p test_skill_pack.py -v
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v
uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site
git diff --check c3b48e8..HEAD
```
Expected: Every gate PASS (confirming all 5 Review Focus tests pass, zero `SKILL.md > 12,500` B, zero whitespace/CRLF issues).

- [ ] **Step 2: Complete independent whole-branch review and resolve any findings via TDD**

Dispatch a fresh reviewer over `git diff c3b48e8..HEAD` checking spec adherence, cross-language golden parity, all 5 Review Focus items, and MCP/UI regressions. Fix any real findings via TDD and re-run Step 1 fresh.

- [ ] **Step 3: Record Phase 30 (`SP1`–`SP5`) in roadmap ledger & validate strictly**

Create `docs/roadmap-discipline/phases/2026-12-21-structured-prompt-json.md` and link it in `docs/roadmap-discipline/features.md` with exact passing verification commands and fresh evidence.

Run: `node "C:\Users\ricar\.agents\skills\roadmap-discipline\scripts\roadmap.mjs" check --strict`
Expected: PASS (`0` errors).

- [ ] **Step 4: Commit Task 6**

```bash
git add docs/roadmap-discipline/phases/2026-12-21-structured-prompt-json.md docs/roadmap-discipline/features.md
git commit -m "docs(roadmap): record Phase 30 Structured Prompt JSON (SP1-SP5) passing"
```
