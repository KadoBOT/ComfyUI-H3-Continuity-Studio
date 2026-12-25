# Physical Axis Camera Categorization & 2-Axis Combiner Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reorganize the Visual Camera Picker around 10 physical camera axes with 30 movement archetypes (24 existing + 6 pre-audited Google Flow GIFs), 3 free directional variants (`53` unique `camera_movement` strings), 12 classic/weird combo recipes, and a backward-compatible hard 2-axis camera movement combiner across Python, JS, Studio UI (Clip Shots & Join Bridges), Story Writer, Field Assist, MCP, docs, and shipped skills.

**Architecture:** `web/h3c_camera_catalog.mjs` remains the single source of truth for the 55 framings, 30 movements (`axes[]`), 5 axis-oriented `movementTabs`, and 12 `comboRecipes[]`, read in Python by `h3_continuity/camera_catalog.py`. To preserve zero-dependency isolation (`prompt_spec.py` AST-checked stdlib-only `{"copy", "re"}`, `mcp_adapter/` free of `h3_continuity`/ComfyUI imports), the compact 30-entry `MOVEMENT_AXES` table and pure `can_combine_movements` / `canCombineMovements` rules are mirrored in `h3_continuity/prompt_spec.py`, `web/h3c_prompt_spec.mjs`, and `mcp_adapter/src/h3c_mcp/tools/timeline.py`, with unit tests enforcing exact 1-to-1 parity against `web/h3c_camera_catalog.mjs`. Four optional `secondary_*` fields extend `shots[].camera_chain` and `timeline.bridges[].camera` without bumping `prompt_spec.version` or adding `requires` tokens.

**Tech Stack:** Python 3.12 (ComfyUI portable stdlib + `unittest`), Vanilla ES Modules (`web/*.mjs`, Node `--test`), FastMCP + Pydantic v2 (`mcp_adapter/`), MkDocs (`--strict`), Roadmap Discipline CLI (`roadmap.mjs`).

**Spec:** `docs/superpowers/specs/2026-12-22-camera-axis-combos-design.md`

## Global Constraints

- **Worktree / Branch:** Execute exclusively inside `d:\development\rambrogi\work\ComfyUI-H3-Continuity-Studio\.worktrees\feat-camera-axis-combos` on branch `feat/camera-axis-combos` (base `d421de8`); keep `main` and all earlier worktrees untouched.
- **Exact Catalog Counts:** `55` framing presets (unchanged), `30` movement archetypes (`24` existing IDs preserved verbatim + `6` new Google Flow cards), `5` axis-oriented `movementTabs`, `3` free variants (`snap-zoom`, `reverse-orbit`, `selfie-05x`), `53` unique `camera_movement` suggestions (`1` static + `52` motion), `54`-key `CAMERA_VERB_MAP` and `54`-key `CAMERA_PARTICIPLE_MAP`, and `12` verified compatible `comboRecipes[]`.
- **Hard 2-Axis Cap:** Exactly `0`, `1`, or `2` movements (`movement_*` + optional `secondary_movement_*`). No 3rd movement slot anywhere.
- **Stdlib-Only & Adapter Isolation:** `h3_continuity/prompt_spec.py` MUST import only `{"copy", "re"}` (AST-tested); `mcp_adapter/` MUST NOT import `h3_continuity`, ComfyUI, `torch`, `folder_paths`, or `av`.
- **100% Single-Move Byte Parity:** Existing `_CLAUSE_STARTERS` / `clause_lower()` stay frozen for single moves (use `_compound_clause_lower` for compound clauses only); `bridges._camera_clause` reuses `primary_phrase` verbatim so existing single-move timelines (Dioramas 3–5) and `bridges.layout()` digests stay byte-identical.
- **Zero New Routes / Nodes / Version Bumps:** Zero new HTTP routes in `h3_continuity/`, zero new ComfyUI nodes in `h3_continuity/extension.py`, `prompt_spec.version` stays `1`, and no new `requires` token.
- **Asset & Copy Hygiene:** Source all 6 new `.gif`s strictly from `C:\Users\ricar\.gemini\antigravity\brain\1cd945ff-b6f1-43c1-bd9e-dfbcae4f8555\scratch\camera-moves-v2-audit\gifs\`; zero Google Flow prompt docs or `.mp4` files inside the repository; zero CFG=1 screen-FX triggers (`lint_screen_fx == []`) or banned vague phrases (`dynamic camera`, `cinematic camera`).
- **Skill Pack & Module Stamps:** Every `skills/h3-continuity-*/SKILL.md` MUST stay `<= 12,500` bytes; run `node tools/module_versions.mjs --write` and verify `node tools/module_versions.mjs --check` plus LF-only / `git diff --check d421de8..HEAD`.

## Review Focus

1. **Single-move byte-for-byte freeze:** Existing single-move `prompt_spec` timelines (Dioramas 3–5, all 41 original catalog movements) and single-move `bridges.layout()` digests MUST remain 100% byte-identical (`_CLAUSE_STARTERS` frozen; `_compound_clause_lower` used on compound clauses only) — pinned by Task 1 `test_single_move_clause_lower_frozen_and_compound_lower_isolated` & Task 2 `test_single_move_bridge_prompt_and_layout_digest_unchanged`.
2. **Asymmetric & degenerate compound camera inputs:** Feel-as-Primary + Spatial-as-Secondary auto-canonicalizes cleanly in BOTH `prompt_spec` and `bridges` (same prose regardless of slot order), Moving + Static suppresses `"while adding static shot"` while emitting both `camera_axis_clash` and `static_camera_motion_clash`, and orphan `secondary_direction` is rejected on bridges (host + MCP) and ignored in `prompt_spec` — pinned by Task 1 `test_compound_asymmetric_and_degenerate_cases`, Task 2 `test_bridge_compound_feel_canonicalization_and_orphan_secondary_rejected`, and Task 4 `test_upsert_bridge_rejects_orphan_secondary_direction_and_axis_clash`.
3. **Framing-only dirty tracking in `CameraPickerModal`:** Opening `CameraPickerModal` on a shot with hand-typed custom `secondary_movement` or a hand-edited incompatible Move 2 and changing ONLY Framing MUST preserve untouched movement/secondary fields (`_movementTouched === false`), whereas touching any movement control cleanly replaces or clears (`""`) stale/conflicting Move 2 on Apply — pinned by Task 3 `test('framing-only edit preserves custom and conflicting secondary moves while movement edit clears them')`.
4. **Cross-runtime `canCombineMovements` 1-to-1 parity:** `MOVEMENT_AXES` (30 entries) and `canCombineMovements` / `can_combine_movements` MUST match identically across `web/h3c_camera_catalog.mjs`, `h3_continuity/camera_catalog.py`, `h3_continuity/prompt_spec.py`, `web/h3c_prompt_spec.mjs`, and `mcp_adapter/src/h3c_mcp/tools/timeline.py` — including all 12 `comboRecipes[]` verified compatible and `lock` / `rig_attached` / shared-axis rejection reasons verified — pinned by Task 1 `test_movement_axes_and_recipes_parity_across_catalog_python_and_js` and Task 4 `test_mcp_movement_axes_matches_camera_catalog_and_rejects_clashes`.
5. **Asset integrity, skill pack ceiling, and Join Bridge 2-axis parity:** All 30 `.gif` files exist on disk with zero Flow prompt docs/MP4s in repo, every `SKILL.md <= 12,500` B, and Join Bridges (`modes: ['movement']`) supports full 2-axis combining + combo recipes + lossless reopen recall + `AI Draft Bridge` forwarding — pinned by Task 1 `test_camera_catalog_30_moves_assets_and_zero_flow_artifacts`, Task 3 `test('BridgePanel 2-axis combiner stages recipes, recalls both moves, and forwards to AI Draft')`, and Task 4 `test_skill_pack.py`.

## Swarm Ownership Map (Zero File Overlap Across Parallel Tasks 2, 3, 4)

- **Task 1 (Foundation — runs first):** `web/assets/camera-moves/move-{ground-skim,push-past,lateral-reveal,s-curve,bullet-time,counter-motion}.gif`, `web/h3c_camera_catalog.mjs`, `h3_continuity/camera_catalog.py`, `h3_continuity/prompt_spec.py`, `web/h3c_prompt_spec.mjs`, `tests/fixtures/prompt_spec_golden.json`, `tests/js/camera_catalog.test.mjs`, `tests/python/test_camera_catalog.py`, `tests/python/test_prompt_spec.py`, `tests/js/prompt_spec.test.mjs`.
- **Task 2 (Backend — parallel after Task 1):** `h3_continuity/timeline.py`, `h3_continuity/bridges.py`, `h3_continuity/timeline_api/contracts.py`, `h3_continuity/story_writer.py`, `h3_continuity/field_assist.py`, `tests/python/test_join_bridges_schema.py`, `tests/python/test_prompt_spec_ai.py`.
- **Task 3 (Studio Frontend — parallel after Task 1):** `web/h3c_camera_picker.mjs`, `web/h3c_prompt_form.mjs`, `web/h3c_bridges.mjs`, `web/h3c_timeline_model.mjs`, `web/h3c_prompt_fields.mjs`, `web/*.{mjs,js}` `?v=` stamps via `node tools/module_versions.mjs --write`, `tests/web/camera_picker.test.mjs`, `tests/web/prompt_spec_ui.test.mjs`, `tests/web/join_bridges.test.mjs`.
- **Task 4 (MCP Parity, Docs & Skills — parallel after Task 1):** `mcp_adapter/src/h3c_mcp/tools/timeline.py`, `mcp_adapter/tests/test_timeline_edit.py`, `docs/MCP.md`, `guide/build/prompts.md`, `guide/continuity/joins-and-bridges.md`, `skills/h3-continuity-{joins,story,editing}/SKILL.md`.
- **Task 5 (Final Verification & Phase 31 Ledger — runs after Tasks 2, 3, 4):** Independent whole-branch review (`spec-reviewer`), full verification gates, `docs/roadmap-discipline/phases/2026-12-22-camera-axis-combos.md`, `docs/roadmap-discipline/features.md`.

---

### Task 1: 6 GIF Assets, 30-Move Axis Catalog, Compatibility Rules & Compound Prompt Compiler (Python + JS)

**Files:**
- Create: `web/assets/camera-moves/move-ground-skim.gif`, `move-push-past.gif`, `move-lateral-reveal.gif`, `move-s-curve.gif`, `move-bullet-time.gif`, `move-counter-motion.gif` (copied verbatim from `C:\Users\ricar\.gemini\antigravity\brain\1cd945ff-b6f1-43c1-bd9e-dfbcae4f8555\scratch\camera-moves-v2-audit\gifs\`)
- Modify: `web/h3c_camera_catalog.mjs:859-1582`
- Modify: `h3_continuity/camera_catalog.py:1-50`
- Modify: `h3_continuity/prompt_spec.py:18-132,333-460,591-766,1046-1155,1633-1855`
- Modify: `web/h3c_prompt_spec.mjs:11-125,282-405,515-675,933-1040`
- Modify: `tests/fixtures/prompt_spec_golden.json:1-887`
- Test: `tests/js/camera_catalog.test.mjs`, `tests/python/test_camera_catalog.py`, `tests/python/test_prompt_spec.py`, `tests/js/prompt_spec.test.mjs`

**Interfaces:**
- Consumes: Pre-audited 6 `.gif` files in `C:\Users\ricar\.gemini\antigravity\brain\1cd945ff-b6f1-43c1-bd9e-dfbcae4f8555\scratch\camera-moves-v2-audit\gifs\`.
- Produces:
  - `web/h3c_camera_catalog.mjs`: `movementTabs` (5 axis tabs: `linear`, `vertical-aerial`, `arcs-paths`, `head-rotation`, `optical-rigs`), `movements` (30 items each with `axes: string[]`, 3 new variants `snap-zoom` / `reverse-orbit` / `selfie-05x`, 6 new cards), `comboRecipes` (12 items `{id, label, group, says, primary: {movementId, variantId}, secondary: {movementId, variantId}, speed, amplitude}`).
  - `h3_continuity/camera_catalog.py`: `combo_recipes() -> tuple[dict, ...]`, `movement_axes_map() -> dict[str, tuple[str, ...]]`, `can_combine_movements(move_a: str | dict, move_b: str | dict) -> tuple[bool, str]`.
  - `h3_continuity/prompt_spec.py` (imports strictly `{"copy", "re"}`): `FEEL_MOVEMENTS`, `MOVEMENT_AXES` (30), `MOVEMENT_NAME_TO_ID`, `CAMERA_VERB_MAP` (54), `CAMERA_PARTICIPLE_MAP` (54), `_COMPOUND_LOWER_STARTERS`, `can_combine_movements(move_a: str, move_b: str) -> tuple[bool, str]`, 4 optional `camera_chain` keys (`secondary_movement_id`, `secondary_variant_id`, `secondary_movement`, `secondary_direction`), compound `_compile_camera_movement()`, `camera_axis_clash` + extended `static_camera_motion_clash` in `lint_prompt_spec()`.
  - `web/h3c_prompt_spec.mjs`: Exact JS mirrors `FEEL_MOVEMENTS`, `MOVEMENT_AXES`, `MOVEMENT_NAME_TO_ID`, `CAMERA_VERB_MAP`, `CAMERA_PARTICIPLE_MAP`, `canCombineMovements(moveA, moveB) -> {ok, reason, axis}`, compound `compilePromptSpec()`, and `lintPromptSpec()`.

- [ ] **Step 1: Copy the 6 pre-audited Google Flow GIFs into `web/assets/camera-moves/`**

Copy `move-ground-skim.gif`, `move-push-past.gif`, `move-lateral-reveal.gif`, `move-s-curve.gif`, `move-bullet-time.gif`, and `move-counter-motion.gif` from `C:\Users\ricar\.gemini\antigravity\brain\1cd945ff-b6f1-43c1-bd9e-dfbcae4f8555\scratch\camera-moves-v2-audit\gifs\` into `web/assets/camera-moves/` (`30` `.gif` files total; verify zero `.mp4` files or Flow prompt docs exist in the worktree).

- [ ] **Step 2: Write failing catalog & compatibility tests (`tests/js/camera_catalog.test.mjs`, `tests/python/test_camera_catalog.py`)**

Update assertions from `24` → `30` movements and add:
- `test_camera_catalog_30_moves_assets_and_zero_flow_artifacts` (asserts 30 unique movement IDs, 5 axis `movementTabs`, non-empty valid `axes[]` from the 10 canonical tokens on all 30 movements, `53` unique `camera_movement` suggestions including `Snap Zoom`, `Reverse Orbit`, `Wide Selfie Handheld`, all 30 `.gif` files on disk, zero `.mp4` or Flow prompt docs in repo, `lint_screen_fx == []`).
- `test_all_12_combo_recipes_valid_and_compatible` (asserts `comboRecipes` length `12`, every `primary`/`secondary` `movementId`+`variantId` exists in catalog, and `can_combine_movements` returns `(True, "")` for all 12).
- `test_can_combine_movements_rules_and_reasons` (tests `lock` clash, `rig_attached` vs `rig_attached`, `rig_attached` vs translation `z_depth`/`x_lateral`/`y_vertical`, `rig_attached` + `roll`/`zoom`/`feel` allowed except `move-selfie` + `move-handheld` `feel` clash, and every shared-axis 4–6 word tooltip from Spec §5.5).

- [ ] **Step 3: Write failing compiler, linter & parity tests (`tests/python/test_prompt_spec.py`, `tests/js/prompt_spec.test.mjs`, `tests/fixtures/prompt_spec_golden.json`)**

Add golden compile/lint fixtures in `tests/fixtures/prompt_spec_golden.json` and tests in both runtimes:
- Update catalog movement coverage test (`41` → `53` unique catalog movements, `54` keys in both `CAMERA_VERB_MAP` and `CAMERA_PARTICIPLE_MAP`).
- `test_movement_axes_and_recipes_parity_across_catalog_python_and_js` (asserts `prompt_spec.MOVEMENT_AXES` equals `web/h3c_camera_catalog.mjs` `movements[].axes` 1-to-1 and `test_no_camera_catalog_import_in_prompt_spec_module` still asserts `imported == {"copy", "re"}`).
- `test_single_move_clause_lower_frozen_and_compound_lower_isolated` (asserts existing single-move fixtures and a single-move shot with Title-Case catalog direction `"Fast banking agile flight..."` keep exact existing capitalization while compound `Acrobatic FPV` and `Gritty Chase` match Spec §7.2 examples byte-for-byte).
- `test_compound_asymmetric_and_degenerate_cases` (asserts: (a) `Pull-Pan Reveal`, `Rising Spiral`, `Acrobatic FPV`, `Gritty Chase` compile byte-for-byte in Python & JS; (b) Feel-as-Primary `Shake Slightly` + `Low-Angle Chase` produces the exact same prose as `Low-Angle Chase` + `Shake Slightly`; (c) Moving Primary + `Static Shot` secondary omits `"while adding static shot"` and emits both `camera_axis_clash` and `static_camera_motion_clash`; (d) orphan `secondary_direction` with empty `secondary_movement` is ignored cleanly; (e) `Orbit` + `Side Tracking` emits `camera_axis_clash` at `shots[0].camera_chain.secondary_movement` with `"Both moves slide or orbit laterally"`).

- [ ] **Step 4: Run targeted tests to verify RED**

Run:
`node --test tests/js/camera_catalog.test.mjs tests/js/prompt_spec.test.mjs`
`COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p "test_camera_catalog.py" -v`
`COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p "test_prompt_spec.py" -v`
Expected: FAIL on count `24 != 30`, missing `axes` / `comboRecipes`, missing `can_combine_movements` / `CAMERA_PARTICIPLE_MAP` / `secondary_*` fields.

- [ ] **Step 5: Implement catalog & compatibility core (`web/h3c_camera_catalog.mjs`, `h3_continuity/camera_catalog.py`)**

- In `web/h3c_camera_catalog.mjs`: replace `movementTabs` with the 5 axis tabs (Spec §5.2), add `axes` to all 24 existing movements, add the 3 free variants (`snap-zoom`, `reverse-orbit`, `selfie-05x`), append the 6 new movements (`move-ground-skim`, `move-push-past`, `move-lateral-reveal`, `move-s-curve`, `move-bullet-time`, `move-counter-motion`) with exact cues/copy from Spec §5.3–5.4, and add `comboRecipes` (12 entries from Spec §5.6).
- In `h3_continuity/camera_catalog.py`: add `combo_recipes()`, `movement_axes_map()`, and `can_combine_movements(move_a, move_b)` implementing Spec §5.5's exact rule order and tooltips.

- [ ] **Step 6: Implement mirrored schema, compound compiler & linter (`h3_continuity/prompt_spec.py`, `web/h3c_prompt_spec.mjs`)**

- Keep `h3_continuity/prompt_spec.py` stdlib-only (`import copy`, `import re`).
- Add `secondary_movement_id`, `secondary_variant_id`, `secondary_movement`, `secondary_direction` (default `""`) to `_CAMERA_KEYS` / `CAMERA_KEYS`, `_empty_shot` / `emptyShot`, `_normalize_shot` / `normalizeShot`, `validate_prompt_spec` / `validatePromptSpec`, `prompt_spec_json_schema`, `patch_prompt_spec`, `from_story_reply`, and `_iter_leaf_strings`.
- Add `FEEL_MOVEMENTS`, `MOVEMENT_AXES` (30), `MOVEMENT_NAME_TO_ID`, 12 new `CAMERA_VERB_MAP` entries (`54` total), `CAMERA_PARTICIPLE_MAP` (`54` total), `_COMPOUND_LOWER_STARTERS`, `_compound_clause_lower()` / `compoundClauseLower()`, `can_combine_movements()` / `canCombineMovements()`.
- Update `_compile_camera_movement()` / `compileCameraMovement()` per Spec §7.2 Rules 1–6 (single-move fast path frozen; Feel-as-Primary canonicalized; static secondary suppressed; orphan `secondary_direction` ignored).
- Update `lint_prompt_spec()` / `lintPromptSpec()` per Spec §7.4 (`camera_axis_clash` + extended `static_camera_motion_clash`).

- [ ] **Step 7: Run Task 1 tests to verify GREEN & Commit**

Run:
`node --test tests/js/camera_catalog.test.mjs tests/js/prompt_spec.test.mjs`
`COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p "test_camera_catalog.py" -v`
`COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p "test_prompt_spec.py" -v`
Expected: ALL PASS (including live Python↔Node cross-runtime comparison & AST stdlib-only guard).

Commit:
```bash
git add web/assets/camera-moves/move-{ground-skim,push-past,lateral-reveal,s-curve,bullet-time,counter-motion}.gif \
  web/h3c_camera_catalog.mjs h3_continuity/camera_catalog.py h3_continuity/prompt_spec.py \
  web/h3c_prompt_spec.mjs tests/fixtures/prompt_spec_golden.json \
  tests/js/camera_catalog.test.mjs tests/python/test_camera_catalog.py \
  tests/python/test_prompt_spec.py tests/js/prompt_spec.test.mjs
git commit -m "feat(camera): add 30-move physical axis catalog, 6 Flow GIFs, and 2-axis prompt_spec compiler"
```

---

### Task 2: Backend Bridges, Contracts, Story Writer & Field Assist (Parallel after Task 1)

**Files:**
- Modify: `h3_continuity/timeline.py:45-55,797-848`
- Modify: `h3_continuity/bridges.py:107-135`
- Modify: `h3_continuity/timeline_api/contracts.py:164-170`
- Modify: `h3_continuity/story_writer.py:375-390,501-515,5830-5842`
- Modify: `h3_continuity/field_assist.py:485-502,540-552,664-682`
- Test: `tests/python/test_join_bridges_schema.py`, `tests/python/test_prompt_spec_ai.py`

**Interfaces:**
- Consumes: `camera_catalog.load_camera_catalog()`, `camera_catalog.can_combine_movements()`, `prompt_spec.CAMERA_PARTICIPLE_MAP`, `prompt_spec.FEEL_MOVEMENTS`, `prompt_spec.STATIC_MOVEMENTS` (from Task 1).
- Produces:
  - `h3_continuity/timeline.py`: `BRIDGE_CAMERA_KEYS` (10 keys) and `_bridge_camera(raw, index)` validating secondary catalog lookup/backfill, rejecting orphan `secondary_direction` / `secondary_variant_id` without `secondary_movement_id` / incompatible axis pairs via `BridgeError`.
  - `h3_continuity/bridges.py`: `_camera_clause(camera)` supporting compound standard/roll and feel moves (with Feel-as-Primary canonicalization and verbatim single-move `primary_phrase` preservation).
  - `h3_continuity/timeline_api/contracts.py`: `bridge_camera` schema accepting the 4 optional secondary string fields.
  - `h3_continuity/story_writer.py`: `camera_chain` strict LLM schema & `ADVANCED_PROMPT_INSTRUCTIONS` updated for 30 moves + optional `secondary_movement`/`secondary_direction`; `draft_bridge_prompt()` forwarding secondary camera fields in `cam_bits`.
  - `h3_continuity/field_assist.py`: `camera_secondary_movement` / `camera_secondary_direction` aliases mapped to `camera_chain.secondary_movement` / `camera_chain.secondary_direction` and included in `detail_camera` block context.

- [ ] **Step 1: Write failing backend bridge & AI tests (`tests/python/test_join_bridges_schema.py`, `tests/python/test_prompt_spec_ai.py`)**

Add tests:
- `test_single_move_bridge_prompt_and_layout_digest_unchanged` (pins exact existing single-move `_camera_clause` output and `bridges.layout()` digest before vs after).
- `test_bridge_compound_camera_validation_backfill_and_prompt_clause` (tests `Rising Spiral` `move-orbit-360`/`orbit-cw` + `move-crane`/`crane-up` backfill, exact Spec §7.3 prose without stray comma before `"across the transition"`, `bridges.layout()` digest changes when secondary changes, and `timeline_api.contracts` validation).
- `test_bridge_compound_feel_canonicalization_and_orphan_secondary_rejected` (asserts Feel-as-Primary `Shake Slightly` + `Low-Angle Chase` emits the exact same bridge clause as `Low-Angle Chase` + `Shake Slightly`; asserts `BridgeError` on orphan `secondary_direction`, `secondary_variant_id` without `secondary_movement_id`, `secondary_*` without primary, and incompatible axis pair `move-orbit-360` + `move-side-track`).
- `test_story_writer_and_field_assist_support_secondary_camera_fields` (asserts `story_writer` strict schema contains `secondary_movement`/`secondary_direction`, `ADVANCED_PROMPT_INSTRUCTIONS` includes new catalog terms like `Bullet Time` and `S-Curve Glide`, `draft_bridge_prompt` forwards secondary camera fields in prompt context, and `field_assist` resolves `camera_secondary_movement` / `camera_secondary_direction`).

- [ ] **Step 2: Run targeted tests to verify RED**

Run:
`COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p "test_join_bridges_schema.py" -v`
`COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p "test_prompt_spec_ai.py" -v`
Expected: FAIL on unknown bridge camera keys / missing secondary clause / missing schema keys.

- [ ] **Step 3: Implement backend bridge validation, contracts & compound `_camera_clause`**

- `h3_continuity/timeline.py`: expand `BRIDGE_CAMERA_KEYS` to 10 keys; update `_bridge_camera()` per Spec §6.2 Rules 1–6 (reject orphan `secondary_direction`, backfill secondary cues from `camera_catalog`, enforce `camera_catalog.can_combine_movements(primary, secondary)`).
- `h3_continuity/bridges.py`: update `_camera_clause(camera)` per Spec §7.3 (single-move path untouched; Feel-as-Primary auto-canonicalization; `primary_phrase` reused verbatim; no stray comma before `"across the transition"`).
- `h3_continuity/timeline_api/contracts.py`: add `secondary_movement_id`, `secondary_variant_id`, `secondary_movement`, `secondary_direction` (`TEXT`) to `bridge_camera`.

- [ ] **Step 4: Implement Story Writer & Field Assist secondary camera alignment**

- `h3_continuity/story_writer.py`: add `secondary_movement` & `secondary_direction` to `_strict_obj` `camera_chain`, add concise 2-axis orthogonal rule to `ADVANCED_PROMPT_INSTRUCTIONS`, and include `secondary_movement`, `secondary_direction`, `secondary_movement_id`, `secondary_variant_id` in `draft_bridge_prompt()`'s `cam_bits`.
- `h3_continuity/field_assist.py`: map `camera_secondary_movement`/`secondary_movement` and `camera_secondary_direction`/`secondary_direction` to `camera_chain.secondary_*` and include them in the `detail_camera` block context.

- [ ] **Step 5: Run Task 2 tests & regression suites to verify GREEN, then Commit**

Run:
`COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p "test_join_bridges_schema.py" -v`
`COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p "test_prompt_spec_ai.py" -v`
`COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p "test_story_writer.py" -v`
Expected: ALL PASS.

Commit:
```bash
git add h3_continuity/timeline.py h3_continuity/bridges.py h3_continuity/timeline_api/contracts.py \
  h3_continuity/story_writer.py h3_continuity/field_assist.py \
  tests/python/test_join_bridges_schema.py tests/python/test_prompt_spec_ai.py
git commit -m "feat(bridges,ai): support 2-axis compound camera moves in bridges, contracts, Story Writer, and Field Assist"
```

---

### Task 3: Studio Frontend — 2-Axis `CameraPickerModal`, `PromptFormPanel`, `BridgePanel` & Module Stamps (Parallel after Task 1)

**Files:**
- Modify: `web/h3c_camera_picker.mjs:1-1136`
- Modify: `web/h3c_prompt_form.mjs:556-695,1490-1550`
- Modify: `web/h3c_bridges.mjs:41-55,110-120,573-636`
- Modify: `web/h3c_timeline_model.mjs:1342-1452`
- Modify: `web/h3c_prompt_fields.mjs:1-15` (and `?v=` stamps across affected `web/*.{mjs,js}` via `node tools/module_versions.mjs --write`)
- Test: `tests/web/camera_picker.test.mjs`, `tests/web/prompt_spec_ui.test.mjs`, `tests/web/join_bridges.test.mjs`

**Interfaces:**
- Consumes: `CAMERA_CATALOG` (`movementTabs`, `movements[].axes`, `comboRecipes`) from `web/h3c_camera_catalog.mjs` and `canCombineMovements()` from `web/h3c_prompt_spec.mjs` (from Task 1).
- Produces:
  - `web/h3c_camera_picker.mjs`: `CAMERA_CUE_KEYS` extended with `camera_secondary_movement`, `camera_secondary_direction`; `computeCameraCuePatch({..., secondaryMovementId, secondaryVariantId})`; `matchCameraSelection(cues)` returning `secondaryMovementId`/`secondaryVariantId`; `summarizeShotCamera(cues)` formatting `"Primary + Secondary"`; `CameraPickerModal({..., allowCombine = true})` with 2-slot combiner (`activeMoveSlot: 1 | 2`), live `.h3cam-card-disabled` / `aria-disabled="true"` dimming + 4–6 word tooltips, Combos & Weird Recipes strip, independent Move 1 / Move 2 variant rows, `_movementTouched` dirty tracking, Move-2 promotion on Move-1 unstage, and `(patch, selection)` including `secondaryMovementId`, `secondaryVariantId`, `secondaryMovement`, `secondaryVariant`, `movementTouched`.
  - `web/h3c_prompt_form.mjs`: Structured `detail_camera` tab fields for `Secondary movement` / `Secondary direction`, compound camera summary bar, `_movementTouched`-aware `_applyStructuredCameraPatch`, `allowCombine: this._usesSpecMode(video)`.
  - `web/h3c_bridges.mjs`: `formatBridgeCamera()` showing `"Primary + Secondary · Speed · Amplitude"`, updated `BRIDGE_QUICK_MOVEMENT_IDS` (using `move-push-past` & `move-lateral-reveal`), lossless 2-axis persist & recall on `BridgePanel.openCameraPicker()`.
  - `web/h3c_timeline_model.mjs`: `bridgeProblem()` checks `canCombineMovements` when a bridge camera has incompatible primary + secondary moves.

- [ ] **Step 1: Write failing UI & model tests (`tests/web/camera_picker.test.mjs`, `tests/web/prompt_spec_ui.test.mjs`, `tests/web/join_bridges.test.mjs`)**

Update movement card count (`8 + 24` → `8 + 30`) and add tests:
- `test('CameraPickerModal 2-axis combiner dims incompatible cards with tooltips, stages recipes, and promotes Move 2 on Move 1 unstage')` (stages `move-orbit-360`, clicks `+ Combine 2nd move`, asserts `move-side-track` & `move-static` have `aria-disabled="true"` with exact 4–6 word reasons and ignore clicks, stages `move-crane`/`crane-up`, verifies independent Move 1 & Move 2 variant chips, clicks `combo-psychedelic-vertigo` recipe pill and verifies Move 1 + Move 2 + default tuning, unstages Move 1 and verifies Move 2 promotes to Slot 1).
- `test('framing-only edit preserves custom and conflicting secondary moves while movement edit clears them')` (opens modal on a shot with (a) custom non-catalog `camera_secondary_movement` and (b) hand-edited conflicting `Orbit` + `Side Tracking`; changes ONLY Framing and clicks Apply → verifies `selection.movementTouched === false` and movement/secondary keys are omitted from `patch`; reopens, clicks a movement card and clicks Apply → verifies `selection.movementTouched === true` and `camera_secondary_movement: ''`, `camera_secondary_direction: ''` clear stale secondary cues).
- `test('PromptFormPanel renders secondary camera fields, compound summary bar, and routes camera_axis_clash lint pill')` (verifies `PromptFormPanel` writes & recalls both moves in `prompt_spec`, preserves untouched custom secondary on framing-only apply, passes `allowCombine: false` on raw-only clip, and routes `camera_axis_clash` to `detail_camera`).
- `test('BridgePanel 2-axis combiner stages recipes, recalls both moves, and forwards to AI Draft')` (verifies `formatBridgeCamera`, `modes: ['movement']` recipe + 2-axis apply, lossless reopen recall of both moves, `bridgeProblem()` catching hand-edited incompatible bridge camera, and `draftWithAI()` forwarding `secondary_*` fields).

- [ ] **Step 2: Run targeted JS/Web tests to verify RED**

Run: `node --test tests/web/camera_picker.test.mjs tests/web/prompt_spec_ui.test.mjs tests/web/join_bridges.test.mjs`
Expected: FAIL on card count `32 != 38`, missing combiner slot bar / recipes / `_movementTouched` / secondary fields.

- [ ] **Step 3: Implement 2-axis `CameraPickerModal` (`web/h3c_camera_picker.mjs`)**

Implement Spec §8.1 cleanly:
- Import `canCombineMovements` from `./h3c_prompt_spec.mjs`.
- Extend `CAMERA_CUE_KEYS`, `CUE_LABELS`, `computeCameraCuePatch`, `summarizeShotCamera`, and `matchCameraSelection`.
- Implement `activeMoveSlot: 1 | 2`, `stagedSecondaryMovementId`, `stagedSecondaryVariantId`, `_movementTouched`, `_hasUnmatchedSecondary`, `_hadConflictingSecondary`, active move slot bar (`+ Combine 2nd move`), `Combos & Weird Recipes` strip (searchable too), live `.h3cam-card-disabled` / `aria-disabled="true"` dimming with 4–6 word reasons, independent Move 1 & Move 2 variant rows, Move-2 promotion when Move 1 is unstaged, and `allowCombine` option.

- [ ] **Step 4: Wire `PromptFormPanel`, `BridgePanel`, `h3c_timeline_model.mjs` & stamp `?v=` module versions**

- `web/h3c_prompt_form.mjs`: wire secondary camera fields in `detail_camera`, compound summary bar, `_movementTouched`-aware `_applyStructuredCameraPatch`, and `allowCombine: this._usesSpecMode(video)`.
- `web/h3c_bridges.mjs`: update `BRIDGE_QUICK_MOVEMENT_IDS`, `formatBridgeCamera()`, and `openCameraPicker()` apply/reopen paths for all 4 `secondary_*` fields.
- `web/h3c_timeline_model.mjs`: add `canCombineMovements` compatibility check on `existing.camera` inside `bridgeProblem()`.
- Run `node tools/module_versions.mjs --write` so every `?v=` import stamp across `web/` (including `web/h3c_prompt_fields.mjs`) is current.

- [ ] **Step 5: Run full JS/Web suite & `module_versions --check` to verify GREEN, then Commit**

Run:
`node tools/module_versions.mjs --check`
`node --test tests/js/*.test.mjs tests/web/*.test.mjs`
Expected: `Every ?v= tag is current.` and ALL JS/Web tests PASS (0 fail).

Commit:
```bash
git add web/ tests/web/camera_picker.test.mjs tests/web/prompt_spec_ui.test.mjs tests/web/join_bridges.test.mjs
git commit -m "feat(web): add 2-axis camera combiner, recipes strip, and dimming UX to CameraPicker, PromptForm, and Bridges"
```

---

### Task 4: MCP Adapter Parity, Docs & Shipped Skill Pack (Parallel after Task 1)

**Files:**
- Modify: `mcp_adapter/src/h3c_mcp/tools/timeline.py:165-180,392-417,1309-1317,1461-1510`
- Test: `mcp_adapter/tests/test_timeline_edit.py`
- Modify: `docs/MCP.md:220-340`
- Modify: `guide/build/prompts.md:1-75`
- Modify: `guide/continuity/joins-and-bridges.md:1-146`
- Modify: `skills/h3-continuity-joins/SKILL.md:1-70`
- Modify: `skills/h3-continuity-story/SKILL.md:1-49`
- Modify: `skills/h3-continuity-editing/SKILL.md:1-54`

**Interfaces:**
- Consumes: Exact 30-entry `MOVEMENT_AXES` map and `canCombineMovements` rules from Spec §5.3 & §5.5 (mirrored without importing `h3_continuity`!).
- Produces:
  - `mcp_adapter/src/h3c_mcp/tools/timeline.py`: 10-key `_BRIDGE_CAMERA_FIELDS`, isolated `_MOVEMENT_AXES` (30) + `_can_combine_movements()`, updated `_validate_bridge_camera()`, and updated `h3_timeline_edit` docstring documenting 2-axis bridge and `prompt_spec` secondary camera fields.
  - Updated `docs/MCP.md`, `guide/build/prompts.md`, `guide/continuity/joins-and-bridges.md`, and `skills/h3-continuity-{joins,story,editing}/SKILL.md` (all `<= 12,500` B).

- [ ] **Step 1: Write failing MCP tests (`mcp_adapter/tests/test_timeline_edit.py`)**

Add tests:
- `test_upsert_bridge_accepts_compatible_two_axis_camera_and_preserves_fields` (upserts `Rising Spiral` `move-orbit-360`/`orbit-cw` + `move-crane`/`crane-up`, verifies all 10 fields stored cleanly and `"join-bridges-1"` synced).
- `test_upsert_bridge_rejects_orphan_secondary_direction_and_axis_clash` (rejects `secondary_direction` without `secondary_movement`/`secondary_movement_id`, `secondary_variant_id` without `secondary_movement_id`, `secondary_*` without primary, `move-static` + `move-pan`, `move-orbit-360` + `move-side-track` with `"Both moves slide or orbit laterally"`, `move-mount-rig` + `move-drone` with `"Attached rig cannot fly independently"`).
- `test_patch_and_set_prompt_spec_secondary_camera_roundtrip` (patches `shots[0].camera_chain.secondary_movement*` and clears them back to `""` cleanly).
- `test_mcp_movement_axes_matches_camera_catalog_and_rejects_clashes` (reads `../../web/h3c_camera_catalog.mjs` in test and asserts exact 1-to-1 equality with `timeline._MOVEMENT_AXES` across all 30 movements and zero forbidden imports in `mcp_adapter/src/`).

- [ ] **Step 2: Run targeted MCP tests to verify RED**

Run: `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -p test_timeline_edit.py -v`
Expected: FAIL on unknown bridge camera fields / missing `_MOVEMENT_AXES`.

- [ ] **Step 3: Implement isolated 2-axis validation in `mcp_adapter/src/h3c_mcp/tools/timeline.py`**

- Expand `_BRIDGE_CAMERA_FIELDS` to include `'secondary_movement_id'`, `'secondary_variant_id'`, `'secondary_movement'`, `'secondary_direction'`.
- Add pure-Python `_MOVEMENT_AXES` (30 entries), `_MOVEMENT_NAME_TO_ID`, and `_can_combine_movements()` (zero ComfyUI/`h3_continuity` imports).
- Update `_validate_bridge_camera()` per Spec §6.2 Rules 1–6 and update `h3_timeline_edit` docstring.

- [ ] **Step 4: Sync `docs/MCP.md`, user guides, and end-user skills**

- `docs/MCP.md`: Document optional `secondary_movement_id`, `secondary_variant_id`, `secondary_movement`, `secondary_direction` on `h3_timeline_edit` (`upsert_bridge` and `patch_prompt_spec` / `set_prompt_spec`) and note 2-axis physical compatibility.
- `guide/build/prompts.md`: Document the 5 physical-axis movement tabs, 30 archetypes, `+ Combine 2nd move`, 12 Combos & Weird Recipes, compound prose compilation, and `camera_axis_clash`.
- `guide/continuity/joins-and-bridges.md`: Document 2-axis bridge moves (e.g., `Rising Spiral`, `Pull-Pan Reveal`) and `AI Draft Bridge` forwarding.
- `skills/h3-continuity-{joins,story,editing}/SKILL.md`: Add crisp 2-axis combiner & recipe notes keeping every file strictly `<= 12,500` B (target `< 11,800` B).

- [ ] **Step 5: Run MCP, guardrail, skill-pack & strict MkDocs gates to verify GREEN, then Commit**

Run:
`uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`
`COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v`
`COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests -t . -p test_skill_pack.py -v`
`uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site`
Expected: ALL PASS (0 warnings, every `SKILL.md <= 12,500` B).

Commit:
```bash
git add mcp_adapter/src/h3c_mcp/tools/timeline.py mcp_adapter/tests/test_timeline_edit.py \
  docs/MCP.md guide/build/prompts.md guide/continuity/joins-and-bridges.md \
  skills/h3-continuity-joins/SKILL.md skills/h3-continuity-story/SKILL.md skills/h3-continuity-editing/SKILL.md
git commit -m "feat(mcp,docs): add 2-axis camera validation, docs, and skill pack parity"
```

---

### Task 5: Independent Whole-Branch Review, Full Verification & Phase 31 Roadmap Ledger

**Files:**
- Create: `docs/roadmap-discipline/phases/2026-12-22-camera-axis-combos.md` (Phase 31, IDs `CA1`–`CA5`)
- Modify: `docs/roadmap-discipline/features.md` (`revision: 284`)

**Interfaces:**
- Consumes: Final integrated commits from Tasks 1–4 on `feat/camera-axis-combos`.
- Produces: Clean whole-branch review sign-off, fresh verification evidence across all suites, and strict-passing Phase 31 roadmap ledger.

- [ ] **Step 1: Run independent whole-branch cold review (`spec-reviewer`)**

Inspect `git diff d421de8..HEAD` against every constraint in `## Global Constraints` and `## Review Focus` #1–#5. Resolve any findings via TDD commits and re-verify before proceeding.

- [ ] **Step 2: Run all required fresh verification suites**

Run inside `.worktrees/feat-camera-axis-combos`:
- `node tools/module_versions.mjs --check`
- `node tests/run.mjs` (verify 0 JS/Web failures; Host Python 0 failures and only the 16 known pre-existing upstream ComfyUI `PromptExecutor.success` baseline errors)
- `COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v`
- `COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI" "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests -t . -p test_skill_pack.py -v`
- `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`
- `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site`
- `git diff --check d421de8..HEAD`

Expected: ALL PASS with zero regressions.

- [ ] **Step 3: Write Phase 31 roadmap ledger & verify `roadmap.mjs check --strict`**

- Create `docs/roadmap-discipline/phases/2026-12-22-camera-axis-combos.md` (`### Phase 31: Physical Axis Camera Categorization & 2-Axis Combiner`, feature IDs `CA1`–`CA5` all `passing`, recording commits and exact fresh verification counts).
- Update `docs/roadmap-discipline/features.md` (`revision: 284`, add Phase 31 to `## Phase Ledgers`, update `## Recovery State` with exact HEAD SHA and verification counts).
- Run `node C:\Users\ricar\.agents\skills\roadmap-discipline\scripts\roadmap.mjs check --root . --strict` → Expected: `Roadmap check: 0 error(s), 0 warning(s).`

- [ ] **Step 4: Commit Phase 31 roadmap ledger & confirm clean working tree**

```bash
git add -- docs/roadmap-discipline/phases/2026-12-22-camera-axis-combos.md docs/roadmap-discipline/features.md
git commit -m "docs(roadmap): record Phase 31 Camera Axis Combos (CA1-CA5) passing"
git status -sb
git diff --check d421de8..HEAD
```
Expected: clean `## feat/camera-axis-combos`, `git diff --check` exit 0, `roadmap.mjs check --strict` exit 0.

---

## Plan Self-Review

1. **Spec coverage:** Every section of `2026-12-22-camera-axis-combos-design.md` (§1–§10) maps directly to Tasks 1–5: 6 pre-audited GIFs + 5 axis `movementTabs` + 30 movements + 3 free variants + 12 `comboRecipes[]` + `canCombineMovements` + stdlib-only `prompt_spec.py` + `h3c_prompt_spec.mjs` + `_compound_clause_lower` + `camera_axis_clash` (Task 1); `timeline.py` `_bridge_camera` + `bridges.py` `_camera_clause` + `contracts.py` + `story_writer.py` + `field_assist.py` (Task 2); `CameraPickerModal` 2-slot combiner + dimming + recipes + `_movementTouched` + `PromptFormPanel` + `BridgePanel` + `h3c_timeline_model.mjs` + `module_versions.mjs --write` (Task 3); isolated `mcp_adapter` validation + `docs/MCP.md` + guides + `skills/` `<= 12,500` B (Task 4); independent whole-branch review + full verification + Phase 31 `CA1`–`CA5` ledger (Task 5). Zero gaps.
2. **Step scan:** Every step names exact files, verified line ranges, signatures, concrete spec values, named tests, and exact verification commands. Zero vague placeholders or "TBD" lines; zero transcripted implementation bodies.
3. **Type consistency:** Every cross-task interface matches verbatim: `secondary_movement_id`, `secondary_variant_id`, `secondary_movement`, `secondary_direction` on `camera_chain` & `bridges[].camera`; `camera_secondary_movement`, `camera_secondary_direction` in `CameraPickerModal` patches; `secondaryMovementId`, `secondaryVariantId`, `secondaryMovement`, `secondaryVariant`, `movementTouched` in `selection`; `canCombineMovements` / `can_combine_movements`; `MOVEMENT_AXES` (30) and `CAMERA_VERB_MAP` / `CAMERA_PARTICIPLE_MAP` (54).
4. **Review Focus:** All 5 high-risk failure modes in `## Review Focus` are pinned to explicit named tests inside their owning tasks (Task 1: #1, #2, #4, #5; Task 2: #1, #2; Task 3: #3, #5; Task 4: #2, #4, #5).
5. **Proportion:** Plan is 358 lines vs the 574-line spec (~0.62x ratio) — compact, unambiguous, and Swarm-ready with zero file overlap across parallel Tasks 2–4.
