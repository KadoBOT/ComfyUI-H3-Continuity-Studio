# Phase B: Magnetic Cut Timeline UI & ComboField Presets Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Redesign H3-Timeline Studio into the CapCut-inspired `Magnetic Cut` workspace (collapsed 56px Left Rail, always-visible Stage, flat 4-tab Right Inspector with 2-tier passive disclosure preserving all valid MiniMax-H3 structured cues, and magnetic bottom Timeline with zero-width overlaid Seam pills) and add one reusable `ComboField` preset picker across curated creative fields.

**Architecture:** Built strictly on top of Phase A's unified `h3c_project_store.mjs` (`ProjectStoreClient`) and `h3c_story_client.mjs` plus the living-beats `timeline` schema (`story`, `box.beat`, `box.ending_summary`, `box.story_outdated`, `box.prompt_origin`). Zero framework or bundler: focused vanilla ES modules in `web/` (`h3c_combo_field.mjs`, `h3c_presets.mjs`, `h3c_magnetic_theme.mjs`, `h3c_media_drawer.mjs`, `h3c_story_drawer.mjs`, `h3c_seam_pill.mjs`) replace the DaVinci 3-column shell, 13 nested prompt sub-tabs, `SwitchSection` pill-styled disclosures, permanent Stills strip, and `H3C_Story` DOM borrowing.

**Tech Stack:** Vanilla ES Modules in `web/` (zero bundler, zero npm runtime deps, offline/LAN-safe native fonts), Node `node --test` with `tests/web/fake_dom.mjs`, Playwright headless Chromium smoke (`tests/browser/`), `node tools/module_versions.mjs --write`, MkDocs strict build.

**Spec:** `docs/superpowers/specs/2026-11-29-h3-story-rewrite-and-magnetic-cut-design.md` (Sections 5.6, 6, 7, 8)

## Global Constraints

- **Frontend runtime:** Vanilla ES Modules in `web/` (zero bundler, zero npm runtime deps, zero external CDN requests). Every relative import of a `web/` module carries a `?v=<12-hex>` tag refreshed via `node tools/module_versions.mjs --write` (enforced by `tests/js/module_versions.test.mjs`).
- **H3 domain truth:** Do not alter MiniMax H3's `17k+5`/`17k` frame grid (up to 362f or 991f windowed), join/carry validation (`dropConflict`, `carryConflict`), `@imageN`/`@audioN`/`@videoN`/`@video_audioN` rules, or native `<d>[Lang] ...</d>` syntax.
- **Full MiniMax-H3 structured cue fidelity:** All 37 `SHOT_FIELDS` (`web/h3c_prompt_fields.mjs:16-32`, `h3_continuity/prompt_fields.py:21-34`) plus all structured sections (`subject_definitions`, `summary` + `SUMMARY_TASKS`, `retention_analysis` + `RETENTION_VISUAL`/`RETENTION_AUDIO` + `Retention scope`, `overall_soundscape`, `non_diegetic_music`, `Existing text`) MUST remain editable and lossless on round-trip — including parsing/emitting separate `Shot size:` and `Camera position:` lines for MCP `h3_inspect:prompt_fields`.
- **`Magnetic Cut` visual tokens & craft floor:**
  - Colors: `VideoWell #0E0E10`, `Canvas #151518`, `Surface #1E1E22`, `Elevated #28282E`, `Ink #EAEAEF`, `InkMuted #9595A3`, `InkDim #8C8C9E` (WCAG >= 5.0:1 on Surface and Canvas), `Signal #2AA9A1`, `Done #3B8F6A`, `Warn #D49A3A`, `Error #D95B57`.
  - Typography & icons: `system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif`, `font-variant-numeric: tabular-nums` on timecodes/frames/seeds, scale `0.75rem / 0.8125rem / 0.875rem / 1rem`, sentence case everywhere (zero ALL-CAPS eyebrows, zero middle-dot metadata soup, zero emoji icons — 1.5px stroke inline SVGs only), `prefers-reduced-motion` respected.
  - Density & geometry: 4px grid; 32px desktop controls (44px mobile); 56px Left Rail (collapsed by default; 300px open drawer with expand-to-full toggle); 320px Right Inspector; 160px default Timeline dock.
- **Responsive mobile layout (`PRODUCT.md:26`):** Desktop-first (`>= 900px`), while preserving mobile (`(max-width:600px), (max-width:1100px) and (max-height:500px)`) 44px touch targets and 5-tab bottom nav (`Viewer | Clip | Media | Timeline | More`).
- **Anti-bloat guardrails:** No permanent left sidebar, no Center tabs that hide the Stage, no `SwitchSection` toggle-pill styling on passive `<details>`, no 13 nested prompt sub-tabs, no permanent 74–146px Stills strip above the ruler, no `H3C_Story` DOM borrowing, no embedded mini `<video>` in Visual Memory, and no `ComboField` on free-text narrative fields (`Beat`, `Clip prompt`, `Action`, `Dialogue words`, `Entity description`).
- **Verification commands:** JS unit/DOM tests via `node --test tests/js/*.test.mjs tests/web/*.test.mjs`; combined repo suite via `node tests/run.mjs`; browser smoke via `uv run --with playwright python tests/browser/magnetic_cut_smoke.py`; docs via `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/phase-b-docs`.

## Review Focus

1. **Zero-width Seam pill frame alignment:** Overlaying join/bridge Seam pills on clip boundaries must contribute `0px` horizontal layout width so video clips, ruler ticks, audio waveforms, and Whisper timed-text cues stay frame-exact across `100%`–`1600%` zoom — pinned in Task 3 (`tests/web/magnetic_timeline.test.mjs`: `zero-width seam pills keep clip boundaries aligned with ruler, waveforms and timed text`).
2. **All 37 `SHOT_FIELDS` + structured sections & `Shot size:`/`Camera position:` round-trip:** Replacing the 13 nested sub-tabs with the 2-tier passive disclosure (`▸ Structured cues & dialogue` → `▸ Advanced MiniMax-H3 cues` in 5 collapsible groups) must keep every field editable without inventing text on an empty prompt or corrupting separate `Shot size:`/`Camera position:` lines — pinned in Task 2 (`tests/web/prompt_form.test.mjs`: `all 37 SHOT_FIELDS and structured sections remain editable across the 2-tier disclosure with lossless Shot size and Camera position round-trip`).
3. **`ComboField` custom text freedom, keyboard navigation & shortcut isolation:** Typing non-preset text (including `@image1` or commas) must commit cleanly without snapping back to a preset, `↓`/`↑`/`Enter`/`Esc` must navigate/dismiss without triggering Studio `Space`/`J`/`K`/`L`/`S`/`Delete` shortcuts while focused, multi-pick must append without duplicating existing tokens, and disabled/read-only fields must stay closed — pinned in Task 1 (`tests/web/combo_field.test.mjs`: `ComboField preserves custom text, navigates by keyboard without leaking shortcuts, and handles multi-pick and read-only`).
4. **Mobile `<= 600px` & short-landscape 5-tab usability:** Collapsing the Rail, Stage, Inspector, and Timeline into the 5-tab bar (`Viewer | Clip | Media | Timeline | More`) must keep every button `>= 44px`, zero horizontal overflow (`scrollWidth <= clientWidth`), and full reachability of Story/Cast/Audio/Text/Stills/Settings — pinned in Task 3 (`tests/web/magnetic_mobile.test.mjs`) and Task 4 (`tests/browser/magnetic_cut_smoke.py`).
5. **Stale `?v=` module cache on new/refactored web modules:** Adding `h3c_combo_field.mjs`, `h3c_presets.mjs`, and `Magnetic Cut` modules with unversioned or stale `?v=` imports breaks cached ComfyUI browsers — pinned in Task 4 (`tests/js/module_versions.test.mjs`: `every ?v= tag on an import of a web module is current` + updated unversioned-import guard).

---

## File Structure

### Created
- `web/h3c_combo_field.mjs` — Reusable vanilla-DOM `ComboField` (~90 LOC, zero deps): searchable dark dropdown (plain label + 3–6 word visual explanation), free typing, `↓`/`↑`/`Enter`/`Esc`, optional `multi: true` comma-append, read-only/disabled guard.
- `web/h3c_presets.mjs` — Curated preset catalog covering the 10 non-cineast fields (`CAMERA_FRAMING`, `CAMERA_MOVEMENT`, `LIGHTING_ATMOSPHERE`, `VISUAL_STYLE`, `SOUNDSCAPE`, `BACKGROUND_MUSIC`, `DIALOGUE_DELIVERY`, `JOIN_BRIDGE_CUE`, `CHARACTER_VOICE`, `STORY_FORMATS`, `TIMED_TEXT_LOOKS`), the 4 helpful advanced cue fields (`EFFECT_TYPE`, `CAMERA_SPEED`, `CAMERA_AMPLITUDE`, `RETENTION_SCOPE`), and `FREE_TEXT_ONLY` guard list.
- `web/h3c_magnetic_theme.mjs` — Centralized `Magnetic Cut` CSS custom properties, tonal elevation surfaces, typography/density tokens, `prefers-reduced-motion`, and passive `<details>` chevron rules (replacing DaVinci pill overrides).
- `web/h3c_media_drawer.mjs` — Unified `Media` rail drawer consolidating wired references, Studio Pictures (`@image17+`), RefMods, Reference Preparation sheets, `@audioN`/`@videoN`/`@video_audioN` reference descriptions, and Replace/Restore/Describe modal triggers.
- `web/h3c_story_drawer.mjs` — Studio-native `Story` rail drawer & expandable full-width outline surface (Premise, Rules, Idea images, Story format `ComboField` / Templates, AI source toggle `[ComfyUI node | API endpoint]` with MiniMax H3 50-layer truncated CLIP note, editable/reorderable Outline beats, `Generate outline`, `Update downstream`).
- `web/h3c_seam_pill.mjs` — Zero-width overlaid Seam pill renderer (`position: absolute; width: 0`) on clip boundaries + contextual Join & Bridge inspector (Continue / Cut / New scene / Transition, Join cue `ComboField`, `Play join`, Bridge insert/replace/candidates).
- Tests: `tests/web/combo_field.test.mjs`, `tests/js/presets.test.mjs`, `tests/web/magnetic_shell.test.mjs`, `tests/web/magnetic_timeline.test.mjs`, `tests/web/magnetic_mobile.test.mjs`, `tests/browser/magnetic_cut_smoke.py`.

### Modified
- `web/h3c_prompt_form.mjs` — Replace 13 horizontal sub-tabs + `SwitchSection` Advanced confirm/stash with the 2-tier passive disclosure (`▸ Structured cues & dialogue` → `▸ Advanced MiniMax-H3 cues` in 5 compact collapsible groups preserving all 37 `SHOT_FIELDS` + 5 structured sections + `Existing text`), wiring `ComboField` onto core + 4 advanced fields.
- `web/h3c_switch_section.mjs` — Remove `.h3cx-studio details > summary` toggle-pill hijack CSS (`:13, 28-33`); keep `SwitchSection` strictly for genuine feature toggles styled with `#2AA9A1`.
- `web/h3c_studio.mjs` — Rebuild Studio shell into `Magnetic Cut`: 44px header (`[X]`, `project_name`, `[Saved · Checkpoints ▾]` popover, `[Undo][Redo][Hist]`, single `[Download]`, `[⚙]`), conditional Activity/Read-only strip + non-blocking revision-mismatch banner (`Keep saved draft` vs `Load from workflow`), collapsed 56px Left Rail (`Media | Story | Cast | Audio | Text | Stills`) with 300px collapsible/expandable drawer, always-visible Stage (`Full video | Clip N take | Compare`, `[Pin]`, `[Tab]`, Stage frame-picker for Visual Memory), 320px Right Contextual Inspector, `Project Settings` sheet, CapCut shortcuts, and 5-tab mobile nav.
- `web/h3c_timeline_editor.mjs` — Flat 4-tab Clip Inspector (`Write | Guides | Takes | Continuity`), Beat + `[AI ▾]` (`Expand beat`/`Rewrite clip`/`Update downstream`) + `Story changed` badge + Cast/Place chips, H3 Mode & Validation line (`Runs as ...`, inline `Convert to FLF2VA`, drop/carry/missing-`@ref` errors), primary `Render clip N` (`Ctrl+Click` / `[•••]` for `Rebuild ending`), Stage frame-picker replacing embedded mini `<video>` (`h3ct-moment-player`), delete dead `countInput`/`openSceneMap`/`.h3cs` `playJoinButton` bug, remove permanent Stills strip & duplicate controls.
- `web/h3c_track_editor.mjs` — 160px magnetic Timeline dock (`[+ Clip] [+ Track ▾]`, single Render bar `[Render next] [Render N remaining]`, Zoom `[-] [100%] [+] [Fit]`, trailing `[+ Clip]`), 4px clip-top guide markers, amber `Story changed` clip badge, zero-width Seam pills via `h3c_seam_pill.mjs`, opt-in Audio / Timed Text / Video layer lanes.
- `web/h3c_dialogue.mjs`, `web/h3c_cast.mjs`, `web/h3c_audio_lanes.mjs`, `web/h3c_bridges.mjs`, `web/h3c_takes.mjs`, `web/h3c_icons.mjs`, `web/h3c_timeline.js` — Attach `ComboField` presets, display `protected_by_checkpoints` note in `TakesPanel`, add missing 1.5px stroke SVG icons (`cut`, `seam`, `sparkles`, `pin`, `expand-drawer`, `bookmark`), connect host callbacks to Phase A's `ProjectStoreClient` and `h3c_story_client.mjs`.
- Updated tests & docs: `tests/web/prompt_form.test.mjs`, `tests/web/studio_tabs.test.mjs`, `tests/web/switch_sections.test.mjs`, `tests/js/module_versions.test.mjs`, `tests/browser/studio_ui_audit.py`, `tests/browser/read_only_timeline.py`, `tests/browser/studio_workspace_capture.py`, Studio guide pages in `docs/`.

---

## Tasks

### Task 1 (MU1): Reusable `ComboField` Component & Curated Creative Preset Catalog

**Files:**
- Create: `web/h3c_combo_field.mjs`, `web/h3c_presets.mjs`
- Modify: `web/h3c_dialogue.mjs`, `web/h3c_cast.mjs`, `web/h3c_audio_lanes.mjs`, `web/h3c_bridges.mjs`
- Test: `tests/web/combo_field.test.mjs`, `tests/js/presets.test.mjs`

**Interfaces:**
- Consumes: `web/h3c_dom.mjs` (`setText`), existing `DialoguePanel`, `CastPage`, `AudioLanes`, `BridgePanel` input mounts.
- Produces (`web/h3c_combo_field.mjs`):
  - `export class ComboField`: `new ComboField({ label, value = '', placeholder = '', options = [], multi = false, disabled = false, ariaLabel, onChange })`
    - Properties: `.root` (`div.h3cf`), `.input` (`input[role="combobox"]`), `.list` (`ul[role="listbox"]`)
    - Methods: `setValue(text)`, `setOptions(options)`, `setDisabled(bool)`, `open()`, `close()`, `destroy()`
    - Option shape: `{ label: string, hint: string, value?: string }` (`value` defaults to `label`; filter matches case-insensitive substring in `label`, `hint`, or `value`; `multi: true` appends `, <value>` skipping case-insensitive duplicates).
  - `export function createComboField(opts) -> ComboField`
- Produces (`web/h3c_presets.mjs`):
  - Named preset arrays (`{ label, hint, value }[]`): `CAMERA_FRAMING` (10), `CAMERA_MOVEMENT` (10), `LIGHTING_ATMOSPHERE` (10), `VISUAL_STYLE` (8), `SOUNDSCAPE` (10), `BACKGROUND_MUSIC` (8), `DIALOGUE_DELIVERY` (10), `JOIN_BRIDGE_CUE` (7), `CHARACTER_VOICE` (7), `STORY_FORMATS` (6), `TIMED_TEXT_LOOKS` (4), `EFFECT_TYPE` (8), `CAMERA_SPEED` (3), `CAMERA_AMPLITUDE` (3), `RETENTION_SCOPE` (4).
  - `export const SHOT_FIELD_PRESETS` (map from `SHOT_FIELDS` key -> preset array + `{ multi }`) and `export const FREE_TEXT_ONLY = ['beat', 'prompt', 'action', 'dialogue_words', 'entity_description']`.

- [ ] **Step 1: Write failing unit/DOM tests for `ComboField` and `h3c_presets.mjs`**

In `tests/web/combo_field.test.mjs`:
```js
test('ComboField preserves custom text, navigates by keyboard without leaking shortcuts, and handles multi-pick and read-only', () => {
  // 1. Typing arbitrary custom text ("Handheld @image1, flickering neon") fires onChange with exact string and never snaps back on blur.
  // 2. Typing "sunset" filters options by hint ("Golden hour — warm low sunset light"); ArrowDown + Enter selects "Golden hour"; Escape closes listbox.
  // 3. Keydown for Space / 'j' / 's' while input focused does not propagate as Studio transport shortcut (document listener sees activeElement === input).
  // 4. multi: true appends second pick with ", " and ignores duplicate pick ("Rain on window/street").
  // 5. setDisabled(true) prevents opening listbox and sets input.disabled = true.
});
```

In `tests/js/presets.test.mjs`:
```js
test('curated 10-field catalog and 4 advanced preset sets have plain labels and 3-6 word explanations, excluding free-text fields', () => {
  // Verify all 11 exported core/format preset lists + 4 advanced lists are non-empty, every item has non-empty label & 3-7 word hint,
  // and none of FREE_TEXT_ONLY keys appear in SHOT_FIELD_PRESETS.
});
```

- [ ] **Step 2: Run tests to verify failure**

Run: `node --test tests/web/combo_field.test.mjs tests/js/presets.test.mjs`
Expected: FAIL (`ERR_MODULE_NOT_FOUND` for `h3c_combo_field.mjs` and `h3c_presets.mjs`)

- [ ] **Step 3: Implement `web/h3c_combo_field.mjs`, `web/h3c_presets.mjs`, and wire into Dialogue, Cast, Audio/Text & Bridges**

- Build `ComboField` (~90 LOC, zero deps) using scoped CSS variables (`--h3m-surface`, `--h3m-elevated`, `--h3m-ink`, `--h3m-ink-dim`, `--h3m-signal`) with safe dark defaults (`#1E1E22`/`#28282E`/`#EAEAEF`/`#8C8C9E`/`#2AA9A1`), `aria-expanded`, `aria-controls`, `aria-activedescendant`, and outside-click / `Esc` dismissal.
- Populate `web/h3c_presets.mjs` with the exact Spec Section 6.4 curated options (8–12 approachable options per core field, 6 Story formats, 4 Timed text styles, and 4 advanced cue sets: `Effect`, `Camera speed`, `Camera amplitude`, `Retention scope`).
- Replace blank creative inputs with `ComboField` in:
  - `web/h3c_dialogue.mjs` (`delivery` -> `DIALOGUE_DELIVERY`; keep dialogue words pure free-text)
  - `web/h3c_cast.mjs` (`voice` -> `CHARACTER_VOICE`, `bible.style` -> `VISUAL_STYLE`; keep entity `description` pure free-text)
  - `web/h3c_audio_lanes.mjs` (Audio description -> `SOUNDSCAPE` with `multi: true`; Timed text style -> `TIMED_TEXT_LOOKS`)
  - `web/h3c_bridges.mjs` (`bridge.prompt` -> `JOIN_BRIDGE_CUE`)
- Stamp module versions: `node tools/module_versions.mjs --write`.

- [ ] **Step 4: Run tests to verify pass**

Run: `node --test tests/web/combo_field.test.mjs tests/js/presets.test.mjs tests/web/dialogue.test.mjs tests/web/cast_assignment.test.mjs tests/web/bridges_line.test.mjs tests/web/audio_window_text.test.mjs`
Expected: PASS (0 failures)

- [ ] **Step 5: Commit**

```bash
git add web/h3c_combo_field.mjs web/h3c_presets.mjs web/h3c_dialogue.mjs web/h3c_cast.mjs web/h3c_audio_lanes.mjs web/h3c_bridges.mjs tests/web/combo_field.test.mjs tests/js/presets.test.mjs
git commit -m "feat(phase-b): add reusable ComboField and curated 10-field creative presets"
```

---

### Task 2 (MU2): `Magnetic Cut` Shell, Collapsed 56px Left Rail, Dominant Stage & Flat 4-Tab Right Inspector

**Files:**
- Create: `web/h3c_magnetic_theme.mjs`, `web/h3c_media_drawer.mjs`, `web/h3c_story_drawer.mjs`
- Modify: `web/h3c_switch_section.mjs`, `web/h3c_prompt_form.mjs`, `web/h3c_studio.mjs`, `web/h3c_timeline_editor.mjs`, `web/h3c_takes.mjs`, `web/h3c_icons.mjs`, `web/h3c_timeline.js`
- Test: `tests/web/magnetic_shell.test.mjs`, `tests/web/prompt_form.test.mjs`, `tests/web/studio_tabs.test.mjs`, `tests/web/switch_sections.test.mjs`

**Interfaces:**
- Consumes (from Phase A — zero raw `fetch` bypasses in Studio or StoryDrawer):
  - `web/h3c_project_store.mjs`: `ProjectStoreClient` (`listProjects`, `loadProject`, `bind`, `scheduleSave`, `saveNow`, `saveWorkflowSnapshot`, `checkMismatch`, `saveCheckpoint`, `restoreCheckpoint`, `deleteCheckpoint`, `duplicate`, `exportJson`, `importJson`).
  - `web/h3c_story_client.mjs`: `outline`, `expandClip`, `rippleDownstream`, `pollJob`, `cancel`, `getTemplates`, `loadSettings`, `saveSettings`.
  - `web/h3c_timeline_model.mjs`: top-level `story` (`{title, premise, rules, template, idea_images, continuity_notes}`), `reference_descriptions`, and per-box `beat`, `ending_summary`, `story_outdated`, `prompt_origin`.
  - `POST /h3c/timeline/takes/delete` response field `protected_by_checkpoints`.
- Consumes (from Task 1): `ComboField`, `SHOT_FIELD_PRESETS`, `VISUAL_STYLE`, `SOUNDSCAPE`, `BACKGROUND_MUSIC`, `STORY_FORMATS`, `JOIN_BRIDGE_CUE`.
- Produces:
  - `web/h3c_magnetic_theme.mjs`: `injectMagneticTheme()` (single `#h3m-style` tag with exact tokens `#0E0E10`/`#151518`/`#1E1E22`/`#28282E`/`#EAEAEF`/`#9595A3`/`#8C8C9E`/`#2AA9A1`/`#3B8F6A`/`#D49A3A`/`#D95B57`, 4px grid, passive `<details>` chevron CSS).
  - `web/h3c_media_drawer.mjs`: `export class MediaDrawer` (`mount(parent)`, `render(state, ctx)` — consolidates wired refs, Studio Pictures `@image17+`, RefMods, Reference Preparation sheets, `@audioN`/`@videoN`/`@video_audioN` descriptions, Replace/Restore/Describe).
  - `web/h3c_story_drawer.mjs`: `export class StoryDrawer` (`mount(parent)`, `render(state, ctx)`, `setExpanded(bool)` — Premise, Rules, Idea images, Story format `ComboField` / Templates, AI source `[ComfyUI node | API endpoint]` + MiniMax H3 50-layer truncated CLIP hint, Outline rows with reorder/insert/delete + per-clip `beat` + `Generate outline` + `Update downstream`).
  - `web/h3c_prompt_form.mjs`: `PromptFormPanel` refactored to 2-tier passive `<details>`:
    - Tier 1 (`details.h3pf-structured`, closed by default): `▸ Structured cues & dialogue` — Shots (core fields `style`, `composition`, `camera_movement`, `lighting` via `ComboField`; free-text `action`, `scene_sound`; Dialogue `Cues vs Typed`), `Subjects & references`, `Soundscape` (`ComboField` `multi: true`), `Background music` (`ComboField`), `Effective H3 prompt` preview, `Existing text`.
    - Tier 2 (nested `details.h3pf-advanced`, closed by default): `▸ Advanced MiniMax-H3 cues` — 5 compact collapsible `<details>` groups covering all remaining 30 `SHOT_FIELDS` + `Summary` + `Reference retention`:
      1. `Action & Timing` (`initial_state`, `trigger`, `contact`, `reaction`, `physical_response`)
      2. `Camera Optics` (`shot_size`, `camera_position`, `camera_direction`, `camera_speed` [`ComboField`], `camera_amplitude` [`ComboField`], `camera_subject`, `focus`, `depth_of_field`)
      3. `Effects & Lighting` (`effect_trigger`, `effect` [`ComboField`, repeatable `Effect N`], `effect_motion`, `effect_response`, `light_direction`, `colour_contrast`, `reflections`, `atmosphere`, `materials`)
      4. `Acting & Performance` (`gaze`, `expression`, `breathing`, `posture`, `hands`)
      5. `Continuity & Analysis` (`continuity`, `recovery`, `end_state`, `Summary` + `SUMMARY_TASKS`, `Reference retention` + `RETENTION_VISUAL`/`RETENTION_AUDIO` + `Retention scope` [`ComboField`]).
  - `web/h3c_studio.mjs`: `Studio` methods consumed by Task 3: `openDrawer(railKey | null, { expand = false })`, `setInspectorContext(kind, target)`, `startStageFramePick(onPick)` (for Visual Memory `"Pick frame from Stage"`), `showConflictBanner({ onKeepSaved, onLoadWorkflow })`, `showActivity({ text, onStop })`.
  - `web/h3c_timeline_editor.mjs`: flat 4-tab Clip Inspector (`setTab('write' | 'guides' | 'takes' | 'continuity')`), `inspectClip()`, `inspectJoin(boxIndex)`.

- [ ] **Step 1: Write failing tests for 2-tier PromptForm, Magnetic Cut shell, Rail drawers, flat 4-tab Inspector & passive `<details>`**

In `tests/web/prompt_form.test.mjs` (update/extend):
```js
test('all 37 SHOT_FIELDS and structured sections remain editable across the 2-tier disclosure with lossless Shot size and Camera position round-trip', () => {
  // 1. Default render: both "Structured cues & dialogue" and nested "Advanced MiniMax-H3 cues" <details> are closed; zero horizontal sub-tabs (role="tab") inside PromptFormPanel; empty prompt stays empty.
  // 2. Opening Tier 1 + Tier 2 exposes exactly 5 advanced groups; collecting every Shot 1 field covers all 37 SHOT_FIELDS keys with 0 missing.
  // 3. Setting Shot 1 Shot size="Close-up" and Camera position="Low angle" emits separate "Shot size: Close-up" and "Camera position: Low angle" lines, round-tripping through readPromptFields cleanly.
  // 4. Opening/closing Tier 2 never deletes or prompts to delete existing advanced cues (passive disclosure, not destructive switch).
});
```

In `tests/web/magnetic_shell.test.mjs`:
```js
test('Magnetic Cut shell starts with 56px collapsed rail, always-visible stage, flat 4-tab inspector, and single header Download', () => {
  // Assert Left Rail has 6 icons [Media, Story, Cast, Audio, Text, Stills] and drawer starts collapsed (hidden).
  // Opening Story or Media drawer keeps Stage visible (not hidden/unmounted); clicking same icon collapses back; expand toggle widens drawer.
  // Clip Inspector has exactly 4 tabs: ['Write', 'Guides', 'Takes', 'Continuity']; Write shows Beat + AI menu + Prompt + H3 Mode line + Render clip N.
  // Header shows single Download button, [Saved · Checkpoints] popover trigger, Undo/Redo/Hist, and Project Settings gear (no duplicate Render button, no H3C_Story DOM borrowing).
  // Continuity tab offers "Pick frame from Stage" button and zero <video class="h3ct-moment-player"> elements.
  // Takes tab renders checkpoint-protected count when delete returns protected_by_checkpoints > 0.
  // Conflict banner exposes "Keep saved draft" and "Load from workflow" without disabling inspector inputs.
});
```

In `tests/web/switch_sections.test.mjs`:
```js
test('switch section CSS does not style plain <details> summaries as DaVinci toggle pills', () => {
  // Inspect #h3sw-style textContent: assert it does NOT match /details\s*>\s*summary::before/.
});
```

- [ ] **Step 2: Run tests to verify failure**

Run: `node --test tests/web/magnetic_shell.test.mjs tests/web/prompt_form.test.mjs tests/web/studio_tabs.test.mjs tests/web/switch_sections.test.mjs`
Expected: FAIL (missing `h3c_magnetic_theme.mjs`, old 13-tab `PromptFormPanel`, old pill CSS on `<details>`)

- [ ] **Step 3: Implement `Magnetic Cut` theme, `MediaDrawer`, `StoryDrawer`, 2-tier `PromptFormPanel`, flat 4-tab Inspector & shell**

- Create `web/h3c_magnetic_theme.mjs` with the exact spec color/type/density tokens and passive `<details>` chevron indicator (`▸`/`▾`, `prefers-reduced-motion`).
- Remove `.h3cx-studio details > summary` toggle-pill rules from `web/h3c_switch_section.mjs:13, 28-33`; update `.h3sw-section.on > .h3sw-head .h3sw-track` to `var(--h3m-signal, #2AA9A1)`.
- Refactor `web/h3c_prompt_form.mjs` into the 2-tier passive disclosure (retiring the 13-tab bar and `toggleAdvanced`/`advancedKept` destructive-removal confirmation; keeping `drafts`, `canLeave()`, `MentionLayer`, `readPromptFields`/`writePromptField` round-tripping, and `ComboField` bindings).
- Create `web/h3c_media_drawer.mjs` (unified refs + Studio Pictures `@image17+` + RefMods + Reference Preparation + `@audioN`/`@videoN`/`@video_audioN` descriptions + Replace/Restore/Describe) and `web/h3c_story_drawer.mjs` (Premise, Rules, Idea images, Story format `ComboField` / Templates, AI backend toggle `[ComfyUI node | API endpoint]` + MiniMax H3 50-layer truncated CLIP hint, Outline CRUD, `Update downstream`).
- Refactor `web/h3c_studio.mjs` and `web/h3c_timeline_editor.mjs` into the `Magnetic Cut` layout (44px header, conditional Activity/Read-only strip, non-blocking workflow conflict banner, 56px Rail + 300px drawer, dominant Stage w/ `Full video | Clip N take | Compare`, `[Pin]`, `[Tab]`, Stage frame-picker for Visual Memory, flat 4-tab Right Inspector `Write | Guides | Takes | Continuity`, `Project Settings` sheet w/ Shared prompt + Visual Style `ComboField`, Chain settings, Duplicate, lightweight Export/Import JSON, Still prompt instructions, New project, Back to graph). Delete dead `countInput`, `openSceneMap`, `.h3cs` `playJoinButton` bug, duplicate Render/Download/First-Last walls, and embedded `h3ct-moment-player`.
- Update `web/h3c_takes.mjs` to surface `protected_by_checkpoints` count on prune, add needed 1.5px stroke icons in `web/h3c_icons.mjs`, and connect host callbacks in `web/h3c_timeline.js`.
- Update `tests/web/studio_tabs.test.mjs` and `tests/web/switch_sections.test.mjs` for the new flat 4-tab Inspector & passive disclosure; run `node tools/module_versions.mjs --write`.

- [ ] **Step 4: Run tests to verify pass**

Run: `node --test tests/web/magnetic_shell.test.mjs tests/web/prompt_form.test.mjs tests/web/studio_tabs.test.mjs tests/web/switch_sections.test.mjs tests/web/panels_dom.test.mjs`
Expected: PASS (0 failures)

- [ ] **Step 5: Commit**

```bash
git add web/h3c_magnetic_theme.mjs web/h3c_media_drawer.mjs web/h3c_story_drawer.mjs web/h3c_switch_section.mjs web/h3c_prompt_form.mjs web/h3c_studio.mjs web/h3c_timeline_editor.mjs web/h3c_takes.mjs web/h3c_icons.mjs web/h3c_timeline.js tests/web/magnetic_shell.test.mjs tests/web/prompt_form.test.mjs tests/web/studio_tabs.test.mjs tests/web/switch_sections.test.mjs
git commit -m "feat(phase-b): build Magnetic Cut shell, 56px rail drawers and 4-tab inspector"
```

---

### Task 3 (MU3): Magnetic Bottom Timeline, Zero-Width Seam Pills, Shortcuts & Mobile 5-Tab Preservation

**Files:**
- Create: `web/h3c_seam_pill.mjs`
- Modify: `web/h3c_track_editor.mjs`, `web/h3c_timeline_editor.mjs`, `web/h3c_studio.mjs`
- Test: `tests/web/magnetic_timeline.test.mjs`, `tests/web/magnetic_mobile.test.mjs`

**Interfaces:**
- Consumes: `Studio` (`openDrawer`, `setInspectorContext`, `key`), `TimelineEditor` (`inspectClip`, `inspectJoin`, `state`, `selected`), `ProjectStoreClient.saveWorkflowSnapshot` (on explicit Render), `h3c_story_client` (`expandClip`, `rippleDownstream`, `pollJob`), `ComboField`, `JOIN_BRIDGE_CUE`, `BridgePanel`, `tracks.placements`, `tracks.durationFrames`.
- Produces (`web/h3c_seam_pill.mjs`):
  - `export function renderSeamPills(container, state, { totalFrames, selectedSeamIndex, onSelectSeam }) -> void` — renders zero-width (`position: absolute; width: 0; left: <boundaryPct>%`) overlaid anchors at each clip boundary (`i >= 1`), containing a centered interactive pill button (`aria-label` describing the join kind: `Cut`, `New scene`, `Transition`, `Continue`, or `Bridge` badge) without shifting sibling clip geometry.
  - `export class JoinBridgeInspector` (`render(state, boxIndex, editor)` — Continue / Cut / New scene / Transition selector, Join cue `ComboField` bound to `box.join.note`, `Play join` button using Studio Stage, embedded `BridgePanel` for insert/replace/candidates).
- Produces (Timeline dock & Mobile hooks):
  - 160px default Timeline dock with `[+ Clip] [+ Track ▾]`, single Render bar (`[Render next] [Render N remaining]`), Zoom `[-] [100%] [+] [Fit]`, trailing `[+ Clip]`, 4px clip-top guide markers (replacing permanent 74–146px Stills strip), amber `Story changed` (`#D49A3A`) clip badge.
  - CapCut keyboard handler in `web/h3c_studio.mjs`: `Space` (play/pause), `J/K/L` (shuttle `-1x/0/+1x`), `←/→` (frame step `±1f`), `S` (split at playhead), `Delete` (delete selected clip), `Esc` (dismiss drawer/popover/blur), `Ctrl+Z/Shift+Z` (undo/redo), `Ctrl+Scroll` (zoom), `Shift+Drag` (snap-bypass/slip), `Ctrl+Click` (rebuild ending).
  - Mobile 5-tab bar (`Viewer | Clip | Media | Timeline | More`) at `MOBILE_QUERY = '(max-width:600px), (max-width:1100px) and (max-height:500px)'`.

- [ ] **Step 1: Write failing tests for zero-width Seam pills, incremental Story loop, shortcuts & mobile 5-tab nav**

In `tests/web/magnetic_timeline.test.mjs`:
```js
test('zero-width seam pills keep clip boundaries aligned with ruler, waveforms and timed text', () => {
  // 3 clips [48f, 48f, 48f] (total 144f) + audio window at 48..96 + timed text cue at 48..96.
  // Render TrackEditor + Seam pills at zoom 1x and 4x:
  // Assert clip 2 left === '33.3333%' (or exact 48/144 ratio), seam pill 1 wrapper has style.left matching clip 2 left and width === '0px',
  // audio & timed text elements at frame 48 have the exact same left percentage; permanent .h3ct-stills strip is absent and 4px .h3m-guide-bar marker renders on clips with guides.
});
test('clicking a seam pill or clip Join chip switches inspector to Join & Bridge with ComboField join note', () => {
  // Click seam pill 1 -> inspector context switches to Join & Bridge; editing Join cue updates box.join.note.
});
test('Story changed badge and + Clip incremental loop work directly from Timeline', () => {
  // Clip 2 has story_outdated: true -> renders amber Story changed badge; clicking + Clip appends clip and focuses Beat input in Write tab.
});
test('CapCut shortcuts fire on stage/timeline and stay silent while typing in Beat, Prompt or ComboField', () => {
  // Dispatch Space, J, K, L, ArrowLeft, ArrowRight, S, Delete, Escape on studio root vs focused input/textarea.
});
```

In `tests/web/magnetic_mobile.test.mjs`:
```js
test('mobile 5-tab nav exposes Viewer, Clip, Media, Timeline and More with all Rail drawers reachable', () => {
  // Simulate MOBILE_QUERY match: assert 5 buttons ['Viewer', 'Clip', 'Media', 'Timeline', 'More'] exist,
  // Media opens unified Media drawer, More exposes Story, Cast, Audio, Text, Stills and Project Settings.
});
```

- [ ] **Step 2: Run tests to verify failure**

Run: `node --test tests/web/magnetic_timeline.test.mjs tests/web/magnetic_mobile.test.mjs`
Expected: FAIL (`ERR_MODULE_NOT_FOUND` for `h3c_seam_pill.mjs`)

- [ ] **Step 3: Implement `web/h3c_seam_pill.mjs`, magnetic bottom Timeline, CapCut shortcuts & mobile routing**

- Create `web/h3c_seam_pill.mjs` (`renderSeamPills` with `width: 0` absolute overlay + `JoinBridgeInspector` with `JOIN_BRIDGE_CUE` `ComboField` and working `Play join`).
- Refactor `web/h3c_track_editor.mjs` and `web/h3c_timeline_editor.mjs`:
  - Remove `.h3ct-stills` permanent strip & `Prepare all still prompts` from main timeline bar; render 4px `.h3m-guide-bar` top markers on clips with first/shot/last guides (clicking opens `Guides` tab).
  - Add single compact Timeline toolbar (`[+ Clip] [+ Track ▾]`, `[Render next] [Render N remaining]`, Zoom `[-] [100%] [+] [Fit]`), trailing `[+ Clip]`, amber `Story changed` badge on `box.story_outdated`, and opt-in Audio / Timed Text / Video layer lanes.
  - Wire Seam pill click & Clip header `[← Continue ▾]` click to `JoinBridgeInspector`; Audio/Text/Overlap clicks switch Inspector cleanly.
- Wire CapCut keyboard shortcuts (`Space`, `J/K/L`, `←/→`, `S`, `Delete`, `Esc`, `Ctrl+Z/Shift+Z`, `Ctrl+Scroll`, `Shift+Drag`, `Ctrl+Click`) and mobile 5-tab routing in `web/h3c_studio.mjs`.
- Stamp module versions: `node tools/module_versions.mjs --write`.

- [ ] **Step 4: Run tests to verify pass**

Run: `node --test tests/web/magnetic_timeline.test.mjs tests/web/magnetic_mobile.test.mjs tests/web/track_editor.test.mjs tests/web/track_inspector.test.mjs tests/web/seam_diagnostics_and_tracks.test.mjs tests/web/video_layers_track.test.mjs`
Expected: PASS (0 failures)

- [ ] **Step 5: Commit**

```bash
git add web/h3c_seam_pill.mjs web/h3c_track_editor.mjs web/h3c_timeline_editor.mjs web/h3c_studio.mjs tests/web/magnetic_timeline.test.mjs tests/web/magnetic_mobile.test.mjs
git commit -m "feat(phase-b): add magnetic timeline, zero-width seam pills, shortcuts and mobile nav"
```

---

### Task 4 (MU4): Browser Smoke (Desktop + Mobile), Cache Busting, Docs & Full Regression Gate

**Files:**
- Create: `tests/browser/magnetic_cut_smoke.py`
- Modify: `tests/js/module_versions.test.mjs`, `tests/browser/studio_ui_audit.py`, `tests/browser/read_only_timeline.py`, `tests/browser/studio_workspace_capture.py`, `docs/` (Studio layout, Story drawer, Checkpoints, ComboField preset guidance)

**Interfaces:**
- Consumes: All Phase A & Phase B modules served by `tests/browser/studio_fixture.py` (mocked ComfyUI APIs — zero live services or GPU needed), `tools/module_versions.mjs`, `tests/run.mjs`.
- Produces: Repeatable desktop (`1440×900`, `1280×720`) + mobile (`390×844`, `844×390`) Playwright smoke test, expanded `?v=` cache-bust guard in `tests/js/module_versions.test.mjs`, and strict-checked MkDocs user documentation.

- [ ] **Step 1: Add browser smoke test (`tests/browser/magnetic_cut_smoke.py`) and expand `tests/js/module_versions.test.mjs` guard**

- In `tests/js/module_versions.test.mjs`, expand the unversioned-import check (`:15-21`) to assert zero unversioned `./h3c_*.mjs` imports across `h3c_combo_field.mjs`, `h3c_presets.mjs`, `h3c_magnetic_theme.mjs`, `h3c_media_drawer.mjs`, `h3c_story_drawer.mjs`, `h3c_seam_pill.mjs`, `h3c_studio.mjs`, `h3c_timeline_editor.mjs`, `h3c_track_editor.mjs`, and `h3c_prompt_form.mjs`.
- In `tests/browser/magnetic_cut_smoke.py` (offline Playwright against mocked routes):
  - **Desktop (`1440×900` and `1280×720`):** assert zero `pageerror`/console errors; verify WCAG contrast of `--h3m-ink-dim` (`#8C8C9E`) on `#1E1E22`/`#151518` is `>= 5.0:1`; verify Left Rail width `<= 60px` on load; toggle all 6 Rail drawers while confirming Stage remains visible (`bounding_box().width > 300`); verify flat 4-tab Clip Inspector; expand Tier 1 + Tier 2 disclosure and verify all 5 Advanced MiniMax-H3 groups render; type a custom value and pick a preset in `ComboField`; verify zero-width Seam pill `getBoundingClientRect().width === 0` (wrapper) and exact boundary alignment against clip 2 + audio lane; open `[Saved · Checkpoints ▾]` popover and `Project Settings` sheet.
  - **Mobile (`390×844` portrait and `844×390` short landscape):** assert 5-tab bottom nav (`Viewer | Clip | Media | Timeline | More`) is visible, `document.documentElement.scrollWidth <= window.innerWidth`, and every visible mobile button has height `>= 44px`.

- [ ] **Step 2: Run new checks to catch any remaining cache/layout/doc drift**

Run: `node --test tests/js/module_versions.test.mjs && uv run --with playwright python tests/browser/magnetic_cut_smoke.py`
Expected: Identify any unversioned import or pixel-level desktop/mobile layout issue (or PASS if clean).

- [ ] **Step 3: Update legacy browser scripts (`studio_ui_audit.py`, `read_only_timeline.py`, `studio_workspace_capture.py`) & `docs/`, and stamp module versions**

- Update `tests/browser/studio_ui_audit.py`, `tests/browser/read_only_timeline.py`, and `tests/browser/studio_workspace_capture.py` for the `Magnetic Cut` DOM (native `StoryDrawer`, collapsed 56px Rail, flat 4-tab Inspector, conditional Read-only strip) so every Playwright script passes cleanly without referencing retired Story/DaVinci selectors.
- Update Studio guide pages in `docs/` to document the `Magnetic Cut` workspace, collapsed 56px Rail, Story drawer (`Generate Text` node + API toggle), lightweight Checkpoints, 2-tier MiniMax-H3 structured cues (37 `SHOT_FIELDS` + 5 structured sections), and `ComboField` presets.
- Run `node tools/module_versions.mjs --write` and fix any browser smoke findings.

- [ ] **Step 4: Run full verification gate (JS + Python + MCP + Browser Smoke + Strict Docs + Diff Check)**

Run:
```bash
node tools/module_versions.mjs
node tests/run.mjs
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v
uv run --with playwright python tests/browser/magnetic_cut_smoke.py
uv run --with playwright python tests/browser/prompt_forms.py
uv run --with playwright python tests/browser/read_only_timeline.py
uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/phase-b-docs
git diff --check
```
Expected: `Every ?v= tag is current.`; all JS, Python, MCP, and desktop/mobile Playwright browser smoke tests PASS with 0 failures; `mkdocs build --strict` exits 0; `git diff --check` exits 0.

- [ ] **Step 5: Commit**

```bash
git add web tests/js/module_versions.test.mjs tests/browser/magnetic_cut_smoke.py tests/browser/studio_ui_audit.py tests/browser/read_only_timeline.py tests/browser/studio_workspace_capture.py docs
git commit -m "test(phase-b): verify Magnetic Cut desktop/mobile smoke, cache tags and docs"
```
