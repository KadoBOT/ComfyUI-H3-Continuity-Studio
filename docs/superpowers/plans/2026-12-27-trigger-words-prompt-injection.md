# H3 Timeline Trigger Words Prompt Injection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a loader-agnostic optional `trigger_words` (`STRING`, `force_input=True`) input to `H3C_Timeline` that normalizes, deduplicates, and injects LoRA trigger words into compiled H3 prompts before `[Shot 1]` on the style line (or right after `[Shot 1] ` when no separate style line exists), with backwards-compatible staleness tracking across clips, layers, bridges, replacements, and visual chunk patches.

**Architecture:** Implement pure-Python `normalize_trigger_words()` and `inject_trigger_words()` helpers in `h3_continuity/timeline.py` and thread an optional `trigger_words` setting through `timeline.py`, `visual_memory.py`, `bridges.py`, `layers.py`, and `replacement_candidates.py` (injecting prior to visual-memory notes). Wire the new `force_input=True` `trigger_words` input on `H3C_Timeline` in `h3_continuity/timeline_node.py` across regular clips, layers, bridges, replacements, and visual/keyframe chunk patches (skipping audio-only patches and GPU flatten), then sync node docs/catalog and run the full repository verification suite.

**Tech Stack:** Python 3 (stdlib only in `timeline.py`), ComfyUI V3 `comfy_api.latest.io`, `unittest`, Node test runner (`node tests/run.mjs`), MkDocs (`--strict`).

**Spec:** `docs/superpowers/specs/2026-12-27-trigger-words-prompt-injection-design.md`

## Global Constraints

- Pure-Python prompt injection and settings helpers in `h3_continuity/timeline.py` (no `torch` or ComfyUI runtime imports).
- `H3C_Timeline.trigger_words` is `io.String.Input("trigger_words", default="", optional=True, force_input=True, tooltip=...)` appended after `pin_target_audio`, so existing workflows and bundled `examples/*.json` `widgets_values` indices never shift.
- Non-destructive: saved Timeline JSON prompts are never mutated; trigger words are injected only into the compiled prompt passed to H3 conditioning and emitted on `H3C_Timeline`'s `prompt` output.
- Legacy takes saved without `"trigger_words"` in `timeline.settings` must match when `trigger_words` is empty (`""`) or unknown/linked (`None` during status poll), and become stale when `trigger_words` changes to a different non-empty value.
- Skip `audio_patch` (Arm D audio-only) and `flatten` (GPU flatten); inject on regular boxes, layers, bridges (`insert`/`flf2va`/`edit`), replacements, and visual/keyframe chunk patches.
- Zero LoRA loading, `MODEL` passthrough, `LORA_STACK` handling, or LoRA Manager metadata/MP4 changes.
- Preserve all repository guardrails (`test_workflow_schema_guardrail.py`, `test_node_lifecycle_contract.py`, `test_mcp_coverage_guardrail.py`, `test_wizard_catalog.py`, `mcp_adapter/tests`, `mkdocs build --strict`).

## Review Focus

- **Weighted / parenthesized tags and `,,` LoRA Manager group separators:** Input like `"(watercolor_fx:1.20),, ink_outline, , watercolor_fx"` must keep `(watercolor_fx:1.20)` intact (never splitting commas inside parentheses or emitting empty tokens from `,,`), trim whitespace, and deduplicate case-insensitively — pinned in Task 1 (`test_normalize_trigger_words_groups_parens_and_dedup`).
- **False `[Shot 1]` matches inside alignment lines or `<d>...</d>` dialogue:** Prompts starting with `For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.` or containing `[Shot 1]` inside `<d>...</d>` must never treat `(from [Shot 1])` as the shot marker or treat the alignment header as a style line — pinned in Task 1 (`test_inject_ignores_alignment_and_dialogue_shot_mentions`).
- **Visual memory notes before `[Shot 1]` without `subject_definitions:`:** In base mode with `memory="scene"`, trigger words must be injected before `visual_memory.with_note()` inserts `<Video 1> is an earlier moment...`, so memory notes are never mistaken for a style line — pinned in Task 1 (`test_visual_memory_box_prompt_injects_before_memory_note`).
- **Legacy saved takes and linked (`None`) status polls:** Existing takes omitting `"trigger_words"` in `settings` must stay current when `trigger_words=""` or `trigger_words=None`, while switching `""` → `"watercolor_fx"` or `"watercolor_fx"` → `"oil_paint"` invalidates boxes, layers, and `insert`/`flf2va`/`edit` bridges — pinned in Task 1 (`test_settings_match_and_bridge_reason_trigger_words_compat`).
- **Cue-style `[Shot 1]\nStyle: ...` newlines and empty/whitespace/comma-only input:** When `[Shot 1]` is immediately followed by `\n` (no inline text on that line), insert `[Shot 1] t1, t2\n...` with no dangling trailing comma; whitespace/comma-only (`"  , ,, "`) or `None` input must return the original prompt byte-for-byte unchanged — pinned in Task 1 (`test_inject_handles_newline_after_shot_one_and_empty_triggers`).

---

### Task 1: Pure-Python Trigger Word Parsing, Injection & Settings Matching

**Files:**
- Modify: `h3_continuity/timeline.py` (around `join_prompts` `:1880-1895`, `plan_box` `:2165-2250`, `box_settings` `:2455-2485`, `settings_match` `:2485-2505`)
- Modify: `h3_continuity/visual_memory.py` (`box_prompt` `:288-294`)
- Modify: `h3_continuity/bridges.py` (`settings` `:546-552`, `reason` `:920-938`, `plan` `:1082-1132`)
- Modify: `h3_continuity/layers.py` (`plan` `:269-279`, `settings` `:310-316`)
- Modify: `h3_continuity/replacement_candidates.py` (`plan` `:214-221`)
- Test: `tests/test_trigger_words.py`

**Interfaces:**
- Consumes: Existing `timeline.py` prompt/settings pipeline, `visual_memory.with_note`, `bridges.compile_bridge_prompt`.
- Produces:
  - `timeline.normalize_trigger_words(value: str | None) -> str`
  - `timeline.split_trigger_words(value: str | None) -> list[str]`
  - `timeline.inject_trigger_words(prompt: str, trigger_words: str | None) -> str`
  - `timeline.box_settings(..., trigger_words: str | None = "")` (stores `"trigger_words"` key only when normalized string is non-empty; preserves `None` when explicitly passed `None` for unknown status-poll state)
  - `timeline.settings_match(saved, wanted)` comparing normalized `trigger_words` (omitted `saved` treated as `""`; `wanted` `None` skipped)
  - `timeline.plan_box(..., trigger_words: str = "")`
  - `visual_memory.box_prompt(..., trigger_words: str = "")`
  - `bridges.settings(..., trigger_words: str | None = "")`, `bridges.plan(..., trigger_words: str = "")`, `bridges.reason(...)` checking `trigger_words` on `flf2va`/`edit` modes as well as `insert`
  - `layers.plan(..., trigger_words: str = "")`, `layers.settings(...)` passing `known.get("trigger_words")`
  - `replacement_candidates.plan(..., trigger_words: str = "")`

- [ ] **Step 1: Write failing unit tests in `tests/test_trigger_words.py`**

Create `tests/test_trigger_words.py` (pure-stdlib/unittest, runnable with both `python -m unittest` and `node tests/run.mjs`) covering:
1. `test_normalize_trigger_words_groups_parens_and_dedup`:
   - `normalize_trigger_words("(watercolor_fx:1.20),, ink_outline, , (watercolor_fx:1.20), INK_OUTLINE")` == `"(watercolor_fx:1.20), ink_outline"`
   - `normalize_trigger_words("(a, b:1.1), c")` keeps `"(a, b:1.1)"` as one token -> `["(a, b:1.1)", "c"]`
   - `normalize_trigger_words("  , ,, \n ")` == `""`, `normalize_trigger_words(None)` == `""`
2. `test_inject_style_line_before_shot_one`:
   - Full-ref prompt (`subject_definitions: ...\ndetailed_description:\nWarm hand-painted animation.\n[Shot 1] Medium shot.`) + `"watercolor_fx, ink_outline"` -> style line becomes `"watercolor_fx, ink_outline, Warm hand-painted animation."`.
   - Base prompt with shared style line (`integrated_multimodal_description:\nWarm hand-painted animation.\n[Shot 1] Medium shot.`) -> style line becomes `"watercolor_fx, ink_outline, Warm hand-painted animation."`.
   - Deduplication against existing line: if style line is `"watercolor_fx, Warm hand-painted animation."`, injects only `"ink_outline, "` -> `"ink_outline, watercolor_fx, Warm hand-painted animation."`; if all triggers are already present (case-insensitive), returns prompt unchanged.
3. `test_inject_after_shot_one_when_no_separate_style_line`:
   - `integrated_multimodal_description:\n[Shot 1] Medium shot of a lantern.` + `"watercolor_fx, ink_outline"` -> `integrated_multimodal_description:\n[Shot 1] watercolor_fx, ink_outline, Medium shot of a lantern.`
   - Bare `[Shot 1] Medium shot.` (no section header) -> `[Shot 1] watercolor_fx, ink_outline, Medium shot.`
4. `test_inject_ignores_alignment_and_dialogue_shot_mentions`:
   - `For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\nintegrated_multimodal_description:\n[Shot 1] Medium shot.` -> alignment line untouched; `[Shot 1] watercolor_fx, ink_outline, Medium shot.`
   - Same alignment line with a style line before `[Shot 1]` -> injects on the style line, not the alignment line.
   - `<d>[English] Remember [Shot 1] from earlier</d>` inside text never triggers a false shot match.
5. `test_inject_plain_and_bridge_prompts_without_shot_one`:
   - Plain prose `"A lantern sways in the rain."` -> `"watercolor_fx, ink_outline, A lantern sways in the rain."`
   - FLF2VA bridge (`How the reference pictures align with the target video — ...\n\nSlow dolly forward.`) -> alignment paragraph preserved, `"watercolor_fx, ink_outline, Slow dolly forward."`
   - Edit bridge (`subject_definitions:\n<Video 1>...\n<Video 2>...\n\nGenerate one continuous...`) -> `subject_definitions:` block preserved, `"watercolor_fx, ink_outline, Generate one continuous..."`
6. `test_inject_handles_newline_after_shot_one_and_empty_triggers`:
   - `detailed_description:\n[Shot 1]\nStyle: Warm look\nComposition: Wide` + `"watercolor_fx, ink_outline"` -> `detailed_description:\n[Shot 1] watercolor_fx, ink_outline\nStyle: Warm look\nComposition: Wide` (no trailing comma before newline).
   - Empty / whitespace / comma-only / `None` `trigger_words` returns prompt unchanged.
7. `test_visual_memory_box_prompt_injects_before_memory_note`:
   - Base-mode box with no style line before `[Shot 1]` and `memory="scene"` + `trigger_words="watercolor_fx, ink_outline"` produces `[Shot 1] watercolor_fx, ink_outline, ...` with `<Video 1> is an earlier moment...` placed before `[Shot 1]` (not prefixed with triggers).
8. `test_plan_box_layers_bridges_replacements_inject_trigger_words`:
   - `rules.plan_box(..., trigger_words="watercolor_fx")`, `layers.plan(..., trigger_words="watercolor_fx")`, `bridges.plan(..., trigger_words="watercolor_fx")` (insert/flf2va/edit), and `replacement_candidates.plan(..., trigger_words="watercolor_fx")` all inject into `.prompt` and record `"trigger_words": "watercolor_fx"` in `.settings` (and omit `"trigger_words"` when empty).
9. `test_settings_match_and_bridge_reason_trigger_words_compat`:
   - Legacy saved settings (no `"trigger_words"` key) match `trigger_words=""` and `trigger_words=None`, and fail against `trigger_words="watercolor_fx"`.
   - Settings saved with `"trigger_words": "watercolor_fx"` match `"watercolor_fx"` and `None`, and fail against `""` or `"oil_paint"`.
   - `bridges.reason()` detects changed `trigger_words` for `insert`, `flf2va`, and `edit` bridges while keeping legacy saved bridges current when `trigger_words` is `""` or `None`.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest discover -s tests -t . -p test_trigger_words.py -v`
Expected: FAIL (`AttributeError` — `normalize_trigger_words` / `inject_trigger_words` not defined).

- [ ] **Step 3: Implement pure-Python trigger-word helpers and settings threading**

- In `h3_continuity/timeline.py`:
  - Add `split_trigger_words(value: str | None) -> list[str]`: split on top-level commas outside `(...)` (collapsing `,,` naturally), strip whitespace, drop empty items, deduplicate case-insensitively preserving first spelling/order.
  - Add `normalize_trigger_words(value: str | None) -> str`: `", ".join(split_trigger_words(value))`.
  - Add `inject_trigger_words(prompt: str, trigger_words: str | None) -> str`:
    - Return `prompt` unchanged if `not prompt` or `not split_trigger_words(trigger_words)`.
    - Mask `<d>...</d>` spans when locating line-start `[Shot 1]` (`(?m)^[ \t]*(\[Shot 1\])(?=\s|$)`) and section headers (`(?m)^[ \t]*(?:subject_definitions|summary|retention_analysis|detailed_description|integrated_multimodal_description|overall_soundscape|non_diegetic_music):[ \t]*$`).
    - Helper `_missing_triggers(line, triggers)`: keep triggers whose lowercased text is not already present as a standalone/comma-delimited phrase in `line` (using boundary check `(?<!\w)` / `(?!\w)` for alphanumeric edges so e.g. `cat` doesn't falsely match `caterpillar`, and substring match for parenthesized weighted tokens). Return `""` if none missing.
    - **Case A (`[Shot 1]` found):** inspect the slice between the end of the nearest preceding visual section header (`detailed_description:` or `integrated_multimodal_description:`) — or `0` if none precedes `[Shot 1]` — and `shot_one.start()`.
      - Ignore leading alignment paragraphs (`For the target video,` / `How the reference pictures align`) and blank lines inside that slice.
      - If a non-empty style line remains before `[Shot 1]`: find its first non-whitespace character, filter triggers against that line via `_missing_triggers`, and prepend `f"{prefix}, "` at that offset.
      - Otherwise (no separate style line before `[Shot 1]`): find the rest of the `[Shot 1]` line (`shot_one.end()` to next `\n` or EOF). Filter triggers against that line via `_missing_triggers`. If inline text follows `[Shot 1]` on the same line, replace leading spaces with `f" {prefix}, "` before the inline text; if `[Shot 1]` is followed immediately by `\n` or EOF, insert `f" {prefix}"` right at `shot_one.end()`.
    - **Case B (no `[Shot 1]`):** if prompt begins with `subject_definitions:` or an alignment paragraph (`How the reference pictures align` / `For the target video,`), skip past the leading header block(s) separated by `\n\n` to the first body prose line; filter against that line and prepend `f"{prefix}, "`. Otherwise filter against the first line and prepend `f"{prefix}, "` at the first non-whitespace character.
  - Update `box_settings(..., trigger_words="")`: when `trigger_words is None`, store `result["trigger_words"] = None` (unknown/linked during status polls); otherwise normalize via `normalize_trigger_words(trigger_words)` and store `result["trigger_words"] = norm` only when `norm` is non-empty (keeping legacy serialized dicts clean when empty).
  - Update `settings_match(saved, wanted)`: exclude `"trigger_words"` from the generic equality loop. Instead: if `"trigger_words"` is present in `wanted` and `wanted["trigger_words"] is None`, skip comparing it (unknown at status-poll time); otherwise compare `normalize_trigger_words(saved.get("trigger_words")) == normalize_trigger_words(wanted.get("trigger_words"))`. This ensures: (a) legacy takes without `"trigger_words"` match `""` and `None`, (b) takes saved with `"watercolor_fx"` become stale when `trigger_words` is disconnected (`""`) or changed to `"oil_paint"`, and (c) linked status polls (`None`) never falsely mark takes stale.
  - Update `plan_box(..., trigger_words="")`: pass `trigger_words=trigger_words` to `box_settings(...)`, and apply `inject_trigger_words(..., trigger_words)` on the rewritten prose before `timed_prompt(...)` (after `rewrite(text, slots.tags)` so `@imageN` mentions resolve cleanly).
- In `h3_continuity/visual_memory.py`:
  - Update `box_prompt(timeline, index, context, plan, records, *, trigger_words="")`: call `rules.inject_trigger_words(prose, trigger_words)` right after `rules.rewrite(...)` and before `with_note(...)`.
- In `h3_continuity/bridges.py`:
  - Update `settings(..., trigger_words="")`: forward `trigger_words=trigger_words` into `rules.box_settings(...)`.
  - Update `key(...)`: preserve `"trigger_words"` even when `None` (`value is not None or name in ("audio_context_frames", "trigger_words")`) so unknown linked status polls never drop `None` and falsely compare against `""`.
  - Update `reason(...)`: for `flf2va`/`edit` modes, also compare `trigger_words` whenever `wanted["settings"].get("trigger_words", "") is not None` (`rules.normalize_trigger_words(recorded.get("trigger_words")) != rules.normalize_trigger_words(wanted["settings"].get("trigger_words"))` -> return `"the node's trigger words changed"`).
  - Update `plan(..., trigger_words="")`: apply `rules.inject_trigger_words(compiled_prompt, trigger_words)` and pass `trigger_words=trigger_words` into `edit_settings`, `flf_settings`, and `settings(...)`.
- In `h3_continuity/layers.py`:
  - Update `plan(..., trigger_words="")`: forward `trigger_words=trigger_words` into `rules.plan_box(...)`.
  - Update `settings(...)`: forward `trigger_words=known.get("trigger_words")` into `rules.box_settings(...)` (preserves `None` when omitted from status-poll `known`, and compares exact normalized string when present).
- In `h3_continuity/replacement_candidates.py`:
  - Update `plan(..., trigger_words="")`: apply `rules.inject_trigger_words(bridges.prompt(timeline, bridge), trigger_words)` and forward `trigger_words=trigger_words` into `bridges.settings(...)`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m unittest discover -s tests -t . -p test_trigger_words.py -v`
Expected: PASS (all tests in `tests/test_trigger_words.py`).

- [ ] **Step 5: Commit Task 1**

```bash
git add docs/superpowers/specs/2026-12-27-trigger-words-prompt-injection-design.md docs/superpowers/plans/2026-12-27-trigger-words-prompt-injection.md h3_continuity/timeline.py h3_continuity/visual_memory.py h3_continuity/bridges.py h3_continuity/layers.py h3_continuity/replacement_candidates.py tests/test_trigger_words.py
git commit -m "feat(timeline): add pure-Python trigger_words prompt injection and staleness rules"
```

---

### Task 2: `H3C_Timeline` Optional `trigger_words` Input & Render-Path Wiring

**Files:**
- Modify: `h3_continuity/timeline_node.py` (`define_schema` `:2749-2830`, `validate_inputs` `:2875-2920`, `execute` `:2982-3515`, `patch` / `_render_ai_chunk_patch` / `_render_keyframe_chunk_patch` / `_render_audio_patch` `:3515-4228`, `layer` `:4230-4300`, `bridge` `:4302-4377`, `replace` `:4379-4412`, `box_problem` `:950-960`, `_request_status_prepared` `:2500-2510`)
- Modify: `tests/test_node_lifecycle_contract.py` (`test_timeline_and_timeline_image_validate_inputs` `:608-625`)
- Modify: `tests/test_trigger_words.py` (add `H3C_Timeline` schema, validation, execute, visual-patch, audio-patch-skip, bridge, layer, and status-poll tests)

**Interfaces:**
- Consumes: Task 1 helpers (`timeline.normalize_trigger_words`, `timeline.inject_trigger_words`, and `trigger_words=` parameters on `timeline.plan_box`, `timeline.box_settings`, `visual_memory.box_prompt`, `bridges.settings`, `bridges.plan`, `layers.plan`, `replacement_candidates.plan`).
- Produces:
  - `H3C_Timeline` optional input `trigger_words` (`STRING`, `default=""`, `optional=True`, `force_input=True`)
  - `H3C_Timeline.validate_inputs(..., trigger_words=None, **kwargs)` rejecting non-string `trigger_words`
  - `H3C_Timeline.execute(..., trigger_words="")` injecting trigger words across boxes (with/without visual memory), layers, bridges (`insert`/`flf2va`/`edit`), replacements, and visual/keyframe chunk patches while leaving `audio_patch` and `flatten` unchanged

- [ ] **Step 1: Write failing tests for `H3C_Timeline.trigger_words` schema, validation, and render paths**

Add tests to `tests/test_trigger_words.py` and `tests/test_node_lifecycle_contract.py`:
1. `test_h3c_timeline_schema_declares_optional_force_input_trigger_words`: inspects `H3C_Timeline.define_schema().inputs` and verifies `trigger_words` is the final input, type `STRING`, `optional=True`, `force_input=True`, `default=""`.
2. `test_h3c_timeline_validate_inputs_trigger_words` (in `tests/test_node_lifecycle_contract.py`): `trigger_words=""` and `trigger_words="watercolor_fx, ink_outline"` are valid; `trigger_words=123` fails validation with a clear message.
3. `test_h3c_timeline_execute_box_injects_trigger_words_and_records_settings`: mocks `conditioning.encode` / `continuity.prepare_segment` / `store` and runs `H3C_Timeline.execute(..., trigger_words="watercolor_fx, ink_outline")` on a clip with a style line before `[Shot 1]` and on a clip with no style line before `[Shot 1]`, asserting `final_prompt` (output index 5), `segment.description`, the prompt passed to `conditioning.encode`, and `segment.timeline["settings"]["trigger_words"] == "watercolor_fx, ink_outline"`. Also verifies `trigger_words=""` leaves prompt unchanged and omits `"trigger_words"` from `segment.timeline["settings"]`.
4. `test_h3c_timeline_visual_patch_injects_and_audio_patch_skips_trigger_words`: runs `_render_ai_chunk_patch` (and `_render_keyframe_chunk_patch`) with `trigger_words="watercolor_fx"` and asserts `final_prompt` contains `"watercolor_fx, ..."` and `segment.timeline["trigger_words"] == "watercolor_fx"`; runs `_render_audio_patch` with `trigger_words="watercolor_fx"` and asserts `final_prompt` is untouched and `"trigger_words"` is absent.
5. `test_h3c_timeline_layer_bridge_replace_inject_trigger_words`: verifies `H3C_Timeline.layer()`, `H3C_Timeline.bridge()`, and `H3C_Timeline.replace()` inject `trigger_words` into the encoded prompt and output `prompt`.
6. `test_status_poll_with_unknown_trigger_words_keeps_rendered_clips_done`: verifies `box_problem` / `status_test` when `known` has no `"trigger_words"` (status poll from browser when `trigger_words` is a wired `force_input` socket) does NOT falsely mark a clip rendered with `trigger_words="watercolor_fx"` as outdated!
   - **Important design check caught here:** Because `trigger_words` is `force_input=True`, the browser status poll (`web/h3c_timeline.js`) never sends `"trigger_words"` in `body["settings"]`! Therefore in `box_problem` and `_request_status_prepared`, pass `trigger_words=known.get("trigger_words", None)` (i.e. `None` when omitted from `known`, meaning "unknown/linked at status-poll time, do not mark stale"), whereas during `H3C_Timeline.execute(...)`, `trigger_words` IS known (`""` when unconnected, `"watercolor_fx"` when wired), so `is_done` inside `execute()` checks exact equality! Pin BOTH behaviors in this test!

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m unittest discover -s tests -t . -p test_trigger_words.py -v`
Expected: FAIL (`trigger_words` input not present on `H3C_Timeline`).

- [ ] **Step 3: Implement `trigger_words` on `H3C_Timeline` in `h3_continuity/timeline_node.py`**

- Append `io.String.Input("trigger_words", default="", optional=True, force_input=True, tooltip=...)` to `H3C_Timeline.define_schema().inputs`.
- In `H3C_Timeline.validate_inputs(..., trigger_words=None, **kwargs)`: if `trigger_words is not None and not isinstance(trigger_words, str): checks.append("H3 Timeline: trigger_words must be a string.")`.
- In `box_problem` (`:950-955`) and `_request_status_prepared` (`:2505-2508`): pass `trigger_words=known.get("trigger_words")` (which is `None` when omitted from status-poll `known`, preventing false staleness on wired `force_input` sockets).
- In `H3C_Timeline.execute(..., trigger_words="")`:
  - Normalize `norm_triggers = rules.normalize_trigger_words(trigger_words)`.
  - Pass `trigger_words=norm_triggers` into:
    - `plan(index)` (`rules.plan_box(..., trigger_words=norm_triggers)`),
    - `is_done(index, entry)` (`box.settings` already carries `trigger_words` when non-empty; ensure `{**box.settings, "pin_target_audio": pin_target_audio}` keeps `"trigger_words": norm_triggers` explicitly if needed so `settings_match` compares `""` vs saved `"foo"` when disconnected!),
    - `known` (`bridges.settings(..., trigger_words=norm_triggers)`) and `box_known` (for `layers.states`, including `"trigger_words": norm_triggers`),
    - `visual_memory.box_prompt(..., trigger_words=norm_triggers)`,
    - `cls.layer(..., trigger_words=norm_triggers)`,
    - `cls.bridge(..., trigger_words=norm_triggers)`,
    - `cls.replace(..., trigger_words=norm_triggers)`,
    - `cls.patch(..., trigger_words=norm_triggers)` -> forwarded to `_render_ai_chunk_patch` & `_render_keyframe_chunk_patch` (inject into `final_prompt` via `rules.inject_trigger_words(final_prompt, trigger_words)` before `conditioning.encode_chunk`, and set `segment.timeline["trigger_words"] = norm_triggers` when non-empty). `_render_audio_patch` accepts `trigger_words=""` (for uniform `PATCH_HANDLERS` signature) and ignores it. `cls.flatten` does not inject.

- [ ] **Step 4: Run targeted tests to verify they pass**

Run:
- `python -m unittest discover -s tests -t . -p test_trigger_words.py -v`
- `python -m unittest discover -s tests -t . -p test_node_lifecycle_contract.py -v`
- `python -m unittest discover -s tests -t . -p test_workflow_schema_guardrail.py -v`
Expected: ALL PASS.

- [ ] **Step 5: Commit Task 2**

```bash
git add h3_continuity/timeline_node.py h3_continuity/layers.py tests/test_trigger_words.py tests/test_node_lifecycle_contract.py
git commit -m "feat(timeline): wire optional trigger_words input across H3C_Timeline render paths"
```

---

### Task 3: Documentation, Wizard Catalog Sync & Full Verification Gate

**Files:**
- Modify: `guide/reference/nodes.md` (`H3 Timeline` inputs table `:10-30`)
- Modify: `guide/build/prompts.md` (add concise note on wiring `trigger_words` into `H3 Timeline`)
- Modify: `guide/assets/wizard/catalog.json` (add `trigger_words` input entry under `H3C_Timeline.inputs`)
- Modify: `skills/h3-continuity-video/SKILL.md` (mention optional `H3C_Timeline.trigger_words` input if appropriate)

**Interfaces:**
- Consumes: Completed `H3C_Timeline.trigger_words` input from Task 2.
- Produces: Synchronized user guide, Feature Wizard catalog, shipped skill, and clean full verification run.

- [ ] **Step 1: Update `guide/reference/nodes.md`, `guide/build/prompts.md`, `guide/assets/wizard/catalog.json`, and `skills/h3-continuity-video/SKILL.md`**

- Add `trigger_words` (`optional`, `force_input`) row to `H3 Timeline` table in `guide/reference/nodes.md`.
- Add a concise tip in `guide/build/prompts.md` explaining that wiring any `STRING` output (e.g. LoRA Manager's `TriggerWord Toggle` or `Lora Loader` `trigger_words`) into `H3 Timeline.trigger_words` prepends them to the style line before `[Shot 1]` (or after `[Shot 1] ` when no separate style line exists) without modifying saved Timeline JSON.
- Add the matching `trigger_words` input entry to `H3C_Timeline.inputs` in `guide/assets/wizard/catalog.json` (matching the exact schema of `text_generator`).
- Add a one-line mention in `skills/h3-continuity-video/SKILL.md` (keep `skills/` concise and accurate per `AGENTS.md`).

- [ ] **Step 2: Run full repository verification & parity suite**

Run every required verification command from `AGENTS.md`:
1. `python -m unittest discover -s tests -t . -p test_trigger_words.py -v`
2. `python -m unittest discover -s tests -t . -p test_workflow_schema_guardrail.py -v`
3. `python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v`
4. `python -m unittest discover -s tests/python -t . -p test_wizard_catalog.py -v`
5. `node tests/run.mjs`
6. `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`
7. `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site`
8. `git diff --check`

Expected: ALL PASS with zero errors/warnings (note any pre-existing unrelated environment issues only if observed directly).

- [ ] **Step 3: Commit Task 3**

```bash
git add guide/reference/nodes.md guide/build/prompts.md guide/assets/wizard/catalog.json skills/h3-continuity-video/SKILL.md
git commit -m "docs: document H3C_Timeline trigger_words input and sync wizard catalog"
```
