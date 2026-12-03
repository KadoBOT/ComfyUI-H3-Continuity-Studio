# Shot Detail Tab Deduplication Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Eliminate overlapping options in `Shot -> add detail` by moving Camera, Action, and Scene sound cues into their existing tabs, placing Style directly on each shot card, and removing the `add detail` dropdown.

**Architecture:** Reclassify `composition`, `action`, `camera_movement`, `camera_speed`, and `camera_amplitude` as `advanced: true` in both the browser and Python `SHOT_FIELDS` tables while keeping `style`, `dialogue`, and `scene_sound` basic (`advanced: false`). Update `PromptFormPanel` so **Camera** and **Action** tabs own all their cues (including repeatable `Action` slots), **Soundscape** owns both clip-level `overall_soundscape` and per-shot `Scene sound`, and **Shots** renders `Style` directly without `add detail` or `newDetails`.

**Tech Stack:** Vanilla ES modules (`web/*.mjs`), Python 3 (`h3_continuity/*.py`), Node `node:test`, Python `unittest`, Playwright browser tests, MkDocs guide.

**Spec:** `docs/superpowers/specs/2026-12-03-shot-detail-tab-dedup-design.md`

## Global Constraints

- `web/h3c_prompt_fields.mjs` and `h3_continuity/prompt_fields.py` must keep identical `SHOT_FIELDS` (`key`, `prefix`, `advanced`, `repeatable`) and match `tests/fixtures/prompt_field_cases.json`.
- Prompt text syntax, cue prefixes, and canonical rank ordering remain 100% unchanged; empty fields emit no text.
- Clips containing any populated `advanced: true` cue auto-enable **Advanced** so existing Camera/Action cues are never silently hidden.
- Read-only timelines must still allow browsing tabs and toggling **Advanced** visibility without mutating prompt text.
- After modifying any file under `web/`, run `node tools/module_versions.mjs --write` so `?v=` import stamps match.

## Review Focus

1. **Existing prompts with `Camera movement:`, `Composition:`, or `Action:`:** opening the form must auto-enable **Advanced** and display their values in the **Camera** / **Action** tabs without mutating prompt text.
2. **Repeatable `Action` transitions (`Action:` → `Action 1:` + `Action 2:` and sparse `Action 2:` after clearing `Action 1:`):** clicking `Add Shot N action` and editing/clearing individual slots must renumber cleanly via `writePromptField` without duplicates or lost edits.
3. **Soundscape `Include in prompt` toggle with per-shot `Scene sound`:** turning `Include in prompt` off clears/stashes only `overall_soundscape:` while per-shot `Scene sound:` remains editable and keeps the **Soundscape** tab marked non-empty.
4. **Duplicate cues parsed as Existing text (`Style:`, `Scene sound:`, `Action:`/`Action 1:`):** the owning tab must display the non-destructive Existing text hint instead of overwriting or duplicating the cue.
5. **Read-only Timeline with basic + advanced cues:** `Style` (Shots) and `Scene sound` (Soundscape) stay visible and disabled when **Advanced** is off; toggling **Advanced** off hides `Camera movement` and reports it in `N hidden` without changing stored prompt text.

---

### Task 1: Sync `SHOT_FIELDS` `advanced` flags in JS, Python, and parity fixtures

**Files:**
- Modify: `web/h3c_prompt_fields.mjs:16-32`
- Modify: `h3_continuity/prompt_fields.py:21-35`
- Modify: `tests/fixtures/prompt_field_cases.json`
- Test: `tests/js/prompt_field_cases.test.mjs`
- Test: `tests/test_prompt_fields.py:52-59`

**Interfaces:**
- Consumes: `SHOT_FIELDS` descriptor format `{key, prefix, rank, advanced, repeatable, suggestions}` in `web/h3c_prompt_fields.mjs` and `{key, prefix, advanced, repeatable}` in `h3_continuity/prompt_fields.py`.
- Produces: Updated `SHOT_FIELDS` where `composition`, `action`, `camera_movement`, `camera_speed`, and `camera_amplitude` have `advanced: true`, while only `style`, `dialogue`, and `scene_sound` have `advanced: false`; matching `tests/fixtures/prompt_field_cases.json`.

- [ ] **Step 1: Update `tests/test_prompt_fields.py` to expect the new `advanced_cues` count**

In `tests/test_prompt_fields.py:57`, update `advanced_cues` in `test_summary_counts_text_the_form_cannot_read_as_fields` from `2` to `5` (`Composition`, `Lighting`, `Effect 2 trigger`, `Action 1`, `Action 2` are advanced; `Style` stays basic):

```python
self.assertEqual(summary, {'shots': 3, 'cues': 6, 'advanced_cues': 5, 'dialogue': 3, 'unstructured_text': 5})
```

- [ ] **Step 2: Run Python prompt-fields test to verify it fails**

Run: `python -m unittest discover -s tests -t . -p test_prompt_fields.py -v`
Expected: FAIL on `test_summary_counts_text_the_form_cannot_read_as_fields` (`advanced_cues`: 2 != 5).

- [ ] **Step 3: Update `advanced` flags in `web/h3c_prompt_fields.mjs` and `h3_continuity/prompt_fields.py`**

Set `advanced: true` on `composition`, `action`, `camera_movement`, `camera_speed`, and `camera_amplitude` in both:
- `web/h3c_prompt_fields.mjs:16-32` (preserving ranks, suggestions, and `repeatable: true` on `action`)
- `h3_continuity/prompt_fields.py:21-34` (preserving prefixes and `repeatable=True` on `action`)

Keep `style`, `dialogue`, and `scene_sound` at `advanced: false` in both files.

- [ ] **Step 4: Regenerate `tests/fixtures/prompt_field_cases.json` from the browser parser**

Run: `H3_WRITE_PROMPT_CASES=1 node --test tests/js/prompt_field_cases.test.mjs` (in PowerShell: `$env:H3_WRITE_PROMPT_CASES='1'; node --test tests/js/prompt_field_cases.test.mjs; Remove-Item Env:H3_WRITE_PROMPT_CASES`)
Expected: PASS, updating `fields` in `tests/fixtures/prompt_field_cases.json`.

- [ ] **Step 5: Run JS and Python parity tests**

Run: `node --test tests/js/prompt_fields.test.mjs tests/js/prompt_field_cases.test.mjs` and `python -m unittest discover -s tests -t . -p test_prompt_fields.py -v`
Expected: PASS (0 failures).

- [ ] **Step 6: Commit**

```bash
git add web/h3c_prompt_fields.mjs h3_continuity/prompt_fields.py tests/fixtures/prompt_field_cases.json tests/test_prompt_fields.py
git commit -m "refactor(prompts): mark camera and action cues advanced for tab deduplication"
```

---

### Task 2: Move overlapping fields to Camera, Action, and Soundscape tabs and remove `Shot -> add detail`

**Files:**
- Modify: `web/h3c_prompt_form.mjs:11-247,319-399`
- Test: `tests/web/prompt_form.test.mjs`

**Interfaces:**
- Consumes: `SHOT_FIELDS` (with updated `advanced` flags from Task 1), `readPromptFields`, `writePromptField` from `web/h3c_prompt_fields.mjs`.
- Produces: `PromptFormPanel` with:
  - `DETAIL_TABS`:
    - `detail_action.fields`: `['initial_state', 'trigger', 'action', 'contact', 'reaction', 'physical_response']`
    - `detail_camera.fields`: `['composition', 'shot_size', 'camera_position', 'camera_movement', 'camera_direction', 'camera_speed', 'camera_amplitude', 'camera_subject', 'focus', 'depth_of_field']`
  - **Shots** tab: direct optional `Shot N Style` input per shot (no `Shot N add detail` select, no `newDetails` map).
  - **Action** tab: repeatable `Shot N Action` / `Shot N Action 1`, `Shot N Action 2` inputs with `Add Shot N action` button.
  - **Soundscape** tab: clip-level `overall_soundscape` inside `Include in prompt`, plus per-shot `Shot N Scene sound` inputs below it (independent of `Include in prompt`), with tab `.empty` reflecting both.

- [ ] **Step 1: Update existing assertions and write failing tests in `tests/web/prompt_form.test.mjs`**

Update the 4 existing tests in `tests/web/prompt_form.test.mjs` that reference `Shot 1 add detail` or expect `Composition` / `Camera movement` on the **Shots** tab:
1. `'Advanced adds a tab per detail category...'` (lines 66–90): use `Style: Live-action` as the basic cue on Shot 1 (so Basic mode starts with `Advanced` OFF), verify **Camera** tab contains all 10 fields (`Composition`, `Shot size`, `Camera position`, `Camera movement`, `Camera direction`, `Camera speed`, `Camera amplitude`, `Camera subject`, `Focus`, `Depth of field`), verify **Shots** has `Shot 1 Style` and no `Shot 1 add detail` select.
2. `'Advanced is on while the clip has advanced details...'` (lines 101–125): keep `Style: Live-action` basic while `Lighting` and `Gaze` are advanced; assert `Shot 1 add detail` is `undefined` and `Shot 1 Style` survives toggling Advanced off.
3. `'Advanced brings removed details back...'` (lines 126–142): edit `Shot 1 Style` (basic) while Advanced is off, then toggle Advanced back on and verify `Lighting` returns.
4. `'an optional camera field chosen from the form writes to its own shot'` (lines 196–200): enable Advanced, open **Camera** tab, fill `Shot 1 Camera movement` with `'A slow orbit'`, and assert the prompt matches `/\[Shot 1\] She waits\.\nCamera movement: A slow orbit/`.

Add 5 new tests pinning every Review Focus condition:
1. `'existing prompts with Camera movement, Composition, or Action auto-enable Advanced and populate their tabs'`: open a prompt containing `Composition: Wide shot`, `Camera movement: Push In`, and `Action: She steps forward`; assert `Advanced` is `true`, prompt is unchanged, `Camera` tab shows `Composition` and `Camera movement`, and `Action` tab shows `Action`.
2. `'Action tab supports adding repeatable actions and survives clearing Action 1 while Action 2 remains'`: fill `Shot 1 Action`, click `Add Shot 1 action`, fill `Shot 1 Action 2`, assert prompt has `Action 1:` and `Action 2:`; clear `Shot 1 Action 1`, assert `Action 2:` remains editable on **Action** tab without duplicates.
3. `'Soundscape tab edits per-shot Scene sound independently of Include in prompt and updates empty state'`: on a clip with `[Shot 1] A room.` and `overall_soundscape: Rain.`, open **Soundscape**, fill `Shot 1 Scene sound` with `'Footsteps on gravel'`, assert `[Shot 1] A room.\nScene sound: Footsteps on gravel`; toggle `Include in prompt` off, assert `overall_soundscape` body empties while `Scene sound: Footsteps on gravel` stays intact and the **Soundscape** tab is NOT marked `.empty`.
4. `'duplicate Style, Scene sound, and Action cues show the Existing text hint on their owning tabs'`: parse prompts with duplicate `Style:`, duplicate `Scene sound:`, and duplicate `Action:` lines; verify **Shots**, **Soundscape**, and **Action** tabs show the Existing text hint instead of rendering a competing input.
5. `'on a read-only Timeline Style and Scene sound stay visible with Advanced off while Camera movement is hidden and counted'`: open a read-only prompt containing `Style: Live-action`, `Camera movement: Pan Left`, and `Scene sound: Distant traffic`; toggle `Advanced` off; assert `1 hidden`, `Shot 1 Style` visible & disabled on **Shots**, `Shot 1 Scene sound` visible & disabled on **Soundscape**, `Camera` tab hidden, and stored prompt unchanged.

- [ ] **Step 2: Run `tests/web/prompt_form.test.mjs` to verify failures**

Run: `node --test tests/web/prompt_form.test.mjs`
Expected: FAIL on updated and newly added tests.

- [ ] **Step 3: Implement tab deduplication in `web/h3c_prompt_form.mjs`**

Make the following targeted changes in `web/h3c_prompt_form.mjs`:
1. Update `DETAIL_TABS`:
   - `detail_action.fields`: `['initial_state', 'trigger', 'action', 'contact', 'reaction', 'physical_response']`
   - `detail_camera.fields`: `['composition', 'shot_size', 'camera_position', 'camera_movement', 'camera_direction', 'camera_speed', 'camera_amplitude', 'camera_subject', 'focus', 'depth_of_field']`
2. Replace `this.newDetails` with nothing (remove `this.newDetails` from constructor, `toggleAdvanced`, `edit`, and `shotDetails`) and add `this.actionSlots = new Map()` (or generalize `this.repeatSlots = new Map()` for both effects and repeatable actions).
3. Extract a small helper `cueField(parent, section, shot, field, cues, texts, entries, {index = null, pinAdvanced = false} = {})` to avoid duplicating cue lookup, duplicate-line hint rendering, and `edit()` wiring across **Shots** (`Style`), **Soundscape** (`Scene sound`), and `detailTab()`.
4. In `shotDetails(parent, shot, entries)`:
   - Render `style` directly via `cueField()` (no `Shot N add detail` select).
   - Keep `existing` rows, `dialogue` rows, and `Add dialogue` button.
5. In `detailTab(parent, tab, section, entries)`:
   - For repeatable fields without `' N'` in `prefix` (specifically `action`): render existing `action` entries (or a single empty `Shot N Action` slot if none exist), plus any extra empty slot requested via `Add Shot N action` (computing the next index cleanly for singleton `Action` → `Action 2` or max numbered index + 1), and guard against duplicate `Action` lines in `texts`.
   - Keep existing `Effect N` repeatable group logic intact.
6. In `render()`:
   - Update the **Soundscape** tab's `.empty` check so it is non-empty when either `overall_soundscape` has content OR `shotEntries` has a non-empty `scene_sound` cue.
   - When `this.section === 'overall_soundscape'`, after rendering the `Include in prompt` `SwitchSection` and its clip-level rows, render a per-shot `Scene sound` subsection on the tab's outer panel (outside `block.body`) showing `Shot N Scene sound` via `cueField()` for each shot in `shotTiming(...)` (or a subtle hint if there are no shots yet).

- [ ] **Step 4: Run `tests/web/prompt_form.test.mjs` and JS test suite**

Run: `node --test tests/web/prompt_form.test.mjs` and `node --test tests/js/*.test.mjs tests/web/*.test.mjs`
Expected: PASS (0 failures).

- [ ] **Step 5: Commit**

```bash
git add web/h3c_prompt_form.mjs tests/web/prompt_form.test.mjs
git commit -m "feat(ui): deduplicate shot details into Camera, Action, and Soundscape tabs"
```

---

### Task 3: Stamp web module versions, update browser tests & docs, and run full verification

**Files:**
- Modify: `web/*.mjs`, `web/*.js` (auto-updated `?v=` tags via `tools/module_versions.mjs --write`)
- Modify: `tests/browser/prompt_forms.py:143-170`
- Modify: `guide/build/prompts.md:11`

**Interfaces:**
- Consumes: Updated `PromptFormPanel` UI labels (`Shot N Style`, `Shot N Scene sound`, `Camera` tab with `Shot N Camera movement`, `Action` tab with `Shot N Action` and `Add Shot N action`).
- Produces: Fresh module version stamps, passing browser/unit/Python/docs verification.

- [ ] **Step 1: Update `tests/browser/prompt_forms.py`**

Update lines 143–170 of `tests/browser/prompt_forms.py` so the end-to-end Playwright flow:
- Verifies `Shot 2 Style` directly on **Shots** (and confirms no `Shot 2 add detail` control exists).
- Opens **Soundscape**, fills `Shot 2 Scene sound`, and verifies it writes to Shot 2.
- Enables **Advanced**, opens **Camera**, fills `Shot 2 Camera movement` (`'A slow spiral around her left shoulder'`), verifies `Shot 1 Shot size` and `Shot 2 Depth of field` are visible.
- Opens **Lighting**, fills `Shot 2 Lighting` (`'Warm side light'`), tests toggling **Advanced** OFF (confirming both `Camera movement` and `Lighting` are removed while `Style` and `Scene sound` stay) and back ON (confirming both return).

- [ ] **Step 2: Update `guide/build/prompts.md`**

Update line 11 of `guide/build/prompts.md` to accurately describe the new layout:
- **Shots** has **Style** directly as an optional field (no `add detail` menu).
- **Soundscape** holds clip-wide soundscape plus per-shot **Scene sound**.
- Turning on **Advanced** adds **Action**, **Camera**, **Effects**, **Lighting**, **Acting**, and **Continuity** tabs (with **Camera** including composition, shot size, position, movement, direction, speed, amplitude, subject, focus, and depth of field; and **Action** including initial state, trigger, repeatable actions, contact, reaction, and physical response).

- [ ] **Step 3: Refresh web module version stamps**

Run: `node tools/module_versions.mjs --write`
Verify: `node tools/module_versions.mjs` exits 0 with no stale tags.

- [ ] **Step 4: Run full verification suite**

Run:
1. `node tests/run.mjs` (all JS + Python tests)
2. `uv run --with playwright python tests/browser/prompt_forms.py`
3. `uv run --with playwright python tests/browser/read_only_timeline.py`
4. `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/shot-detail-dedup-docs`
5. `git diff --check`

Expected: Every command exits 0 with zero failures or warnings.

- [ ] **Step 5: Commit**

```bash
git add web/ tests/browser/prompt_forms.py guide/build/prompts.md
git commit -m "docs(prompts): update browser test, guide, and module stamps for deduplicated shot tabs"
```
