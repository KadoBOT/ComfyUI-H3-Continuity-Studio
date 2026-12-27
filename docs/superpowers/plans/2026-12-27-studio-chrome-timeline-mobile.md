# Studio Top-Chrome Consolidation, Sidebar & Timeline Controls, and Timeline Mobile/Text-Lane Fixes — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix overlapping text lanes in Expanded Timeline and horizontal scroll bleed under the left lane header on Mobile Retracted Timeline; add a retracted-only Minimize Timeline control and toggleable/closable Inspector & References sidebars; and reclaim vertical space via Option A (workspace tabs merged into `header.h3cx-bar`, bottom non-occluding floating toasts, and single-row scrollable mobile timeline bars).

**Architecture:** All changes are pure frontend ES modules under `web/` with zero backend, node, or Timeline JSON schema changes. Each feature follows existing DOM-pooling, CSS custom-property, and accessible ARIA patterns (`role="tab"`, `aria-expanded`, `aria-pressed`, `.h3ci-sr`), backed by Node unit/DOM tests (`tests/web/`, `tests/js/`), Playwright browser assertions (`tests/browser/`), and cache-busting import hashes (`tools/module_versions.mjs`).

**Tech Stack:** Vanilla ES modules (`web/*.mjs`), injected module `<style>` blocks, Node built-in test runner (`node --test` / `node tests/run.mjs`), Python unittest + Playwright browser E2E (`tests/browser/`).

**Spec:** `docs/superpowers/specs/2026-12-27-studio-chrome-timeline-mobile-design.md`

## Global Constraints

- Zero changes to backend HTTP routes, ComfyUI nodes, Timeline JSON schema, render engine output, or `mcp_adapter/` (verified by `test_mcp_coverage_guardrail.py`).
- Zero external libraries or build step; plain ES modules in `web/`; update `?v=` hashes via `node tools/module_versions.mjs --update` and verify with `--check`.
- Breakpoints must hold cleanly at desktop (`1440×900`, `1280×800`), narrow desktop (`1024×768`), tablet drawer (`768×1024`, `820×1180`), mobile portrait (`390×844`), and mobile landscape (`844×390`, `<=1100px × <=500px`).
- Hard blocking alerts (`.h3cx-conflict-banner`, `.h3cx-notice` read-only lock and seam diagnostics) MUST remain inline and never auto-dismiss.
- The "Minimize/Hide timeline" button (`.h3cx-minimize-track`) MUST appear only on the retracted timeline toolbar—never in Expanded mode and never on `MOBILE_QUERY`.
- Preserve existing DOM & API contracts: `.h3cx-track > .h3ct-lane > .h3ct-stills { order: 5; }`, `.h3cet-text-cue` descendants inside `et.textTrack`, `.h3cx-sync-notice` class & `showSyncNotice()`/`hideSyncNotice()` API, `.h3cx-project-actions` round-tripping to `.h3cx-mobile-more`, and `.h3cet-legend` wrapping without `overflow: hidden`.
- Respect `prefers-reduced-motion`, keyboard focus order, and `.h3ci-sr` / `aria-label` / `title` accessibility on all icon-only controls.

## Review Focus

1. **Dual `state.timed_text` + `state.text_lanes` presence:** If a Track Mode project still carries legacy `timed_text` alongside `text_lanes`, `collectTextLanes()` must not duplicate cues when `text_lanes` owns them, while still surfacing legacy-only `timed_text` projects. *(Pinned in Task 1)*
2. **Zoom repositioning & track selection across multiple text lanes:** Zooming (`setZoom` / `_repositionAudioAndText`) must reposition cues in *every* stacked `.h3cet-text-lane` (not only lane 0), and clicking a lane-2 cue or rail label must bind `audioLanes.selectedTextTrack` to that exact track id. *(Pinned in Task 1)*
3. **Scrubbing on sticky `24 fps` ruler gutter vs. ruler body:** Pointerdown on `.h3ct-ruler-head` must not seek the playhead, and scrubbing/dragging markers on `.h3ct-ruler-body` must measure coordinates against `rulerBody` rather than `rulerEl`. *(Pinned in Task 2)*
4. **Mutual exclusion & persistence across `minimized`, `expanded`, and `focusPage`:** Toggling minimize, expand, focus pages, and reloading `localStorage` (`LAYOUT_KEY`) must keep `minimized` and `expanded` mutually exclusive, hide `.h3cx-minimize-track` in expanded mode, and keep all 4 sidebar visibility combinations (`referencesVisible × inspectorVisible`) aligned in CSS Grid. *(Pinned in Task 3)*
5. **Toast timer cleanup, error stickiness & re-triggering:** Rapid successive `showSyncNotice()` or `showActivity()` calls must cancel superseded auto-dismiss timers; errors (`error: true`, `batchPausedError`, `exportError`) and actionable toasts (`onAction`) must never auto-dismiss, must expose a working `×` dismiss button, and dismissing an `exportError` must reset cleanly when a new export or different error arrives. *(Pinned in Task 4)*

---

### Task 1: Expanded Timeline Multi-Text-Lane Stacking

**Files:**
- Modify: `web/h3c_expanded_timeline.mjs:1018-1056,1326-1330,1928-1935,5230-5286`
- Test: `tests/web/expanded_timeline_ui.test.mjs`

**Interfaces:**
- Consumes: `state.tracks` (`{id, type: 'text', name}`), `state.text_lanes` (`{track, name?, attachment?, cues?}`), `state.timed_text`, `ExpandedTimeline._secToTrackX(sec, opts)`.
- Produces:
  - Exported pure helper `collectTextLanes(state)` returning `Array<{ key: string, trackId: string|null, name: string, cues: Array<{ start: number, end: number, text: string, trackName: string, track: string|null }> }>`.
  - Backward-compatible `collectTextCues(state)` delegating to `collectTextLanes(state).flatMap((l) => l.cues)`.
  - Stacked `.h3cet-text-lane` rows inside `this.textTrack` with aligned `.h3cet-text-rail-item` entries in `this.textRail` and cached `this._textLaneRecords` used by `_repositionAudioAndText()`.

- [ ] **Step 1: Write failing tests in `tests/web/expanded_timeline_ui.test.mjs`**

Add tests covering:
- `collectTextLanes(state)` splits 2 `text_lanes` (matching `state.tracks` order) into 2 separate lane objects with their own cues and track names, and ignores legacy `timed_text` when `text_lanes` has populated lanes (while preserving legacy-only `timed_text` as a single `'Text'` lane).
- Rendering an ExpandedTimeline with 2 overlapping-timestamp text lanes (`en` and `pt`) produces 2 `.h3cet-text-lane` containers inside `et.textTrack` (each holding only its own `.h3cet-text-cue` pills), 2 `.h3cet-text-rail-item` labels in `et.textRail`, and keeps `findAll(et.textTrack, '.h3cet-text-cue')` finding all cues.
- Clicking a cue or rail label in text lane 2 sets `editor.audioLanes.selectedTextTrack` to lane 2's track id and emits `h3c-minimize-expanded` with `{ page: 'text' }`.
- Zooming updates `style.left` / `style.width` on cues in *both* lane 1 and lane 2 via `_repositionAudioAndText()`.

- [ ] **Step 2: Run the targeted test to verify it fails**

Run: `node --test tests/web/expanded_timeline_ui.test.mjs`
Expected: FAIL (`collectTextLanes` is not exported / single flat `textTrack` without `.h3cet-text-lane` rows).

- [ ] **Step 3: Implement `collectTextLanes`, stacked `.h3cet-text-lane` rendering, rail alignment, and zoom repositioning in `web/h3c_expanded_timeline.mjs`**

- Export `collectTextLanes(state)`:
  - Collect non-empty lanes from `state.text_lanes`, ordered by `state.tracks` (where `t.type === 'text'`), resolving lane name from `track.name || lane.name || 'Text N'`, then appending any unreferenced `state.text_lanes` entries.
  - Only include legacy `state.timed_text` when no `text_lanes` cues were collected.
  - Update `collectTextCues(state)` to return `collectTextLanes(state).flatMap((l) => l.cues)`.
- Update CSS around `.h3cet-text-row` / `.h3cet-text-track`:
  - `.h3cet-text-track`: `flex: 1; display: flex; flex-direction: column; gap: 4px; padding: 4px 10px; min-width: 0; position: relative;` (remove fixed `height: 36px` and horizontal `margin: 0 10px`).
  - `.h3cet-text-lane`: `position: relative; height: 30px; width: 100%; border-radius: 4px; background: rgba(255,255,255,0.015);`.
  - `.h3cet-text-cue`: `top: 2px; bottom: 2px;` (retaining existing pill styling).
  - `.h3cet-text-rail`: `justify-content: flex-start; padding: 4px 5px; gap: 4px;` when multi-lane; `.h3cet-text-rail-item`: `display: flex; align-items: center; width: 100%; height: 30px; font-size: 10px; font-weight: 600; color: #c7b6dc; background: transparent; border: 0; padding: 0 2px; text-align: left; cursor: pointer; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;`.
- Save `this.textRail` reference in constructor.
- Update `_renderTextLane(state, spans, layout)` to render stacked `.h3cet-text-lane` rows into `this.textTrack`, aligned rail labels into `this.textRail`, and populate `this._textLaneRecords = [{ lane, laneEl, cueEntries }]`.
- Update `_repositionAudioAndText()` to iterate `this._textLaneRecords` and reposition every `pill` across all lanes.

- [ ] **Step 4: Run tests to verify they pass**

Run: `node --test tests/web/expanded_timeline_ui.test.mjs tests/js/expanded_timeline.test.mjs`
Expected: PASS (all existing + new multi-text-lane tests green).

- [ ] **Step 5: Commit**

```bash
git add web/h3c_expanded_timeline.mjs tests/web/expanded_timeline_ui.test.mjs
git commit -m "fix(expanded-timeline): stack multiple text lanes without overlapping cues"
```

---

### Task 2: Mobile & Desktop Retracted Timeline Sticky Gutter & Scale Alignment

**Files:**
- Modify: `web/h3c_timeline_editor.mjs:215-315,919-975,4120-4235,5710-5785,6555-6650`
- Modify: `web/h3c_track_editor.mjs:91-146`
- Modify: `web/h3c_studio.mjs:496-525`
- Test: `tests/web/track_editor.test.mjs`, `tests/web/perf_algo.test.mjs`

**Interfaces:**
- Consumes: `tracks.enabled(state)`, CSS variable `--h3ct-track-head` (`68px` desktop, `88px` coarse/mobile), `--h3cx-track-width`.
- Produces:
  - `editor.rulerHead` (`.h3ct-ruler-head`, sticky `z-index: 7`, hidden when `!tracks.enabled(state)`) and `editor.rulerBody` (`.h3ct-ruler-body`) inside `editor.rulerEl`.
  - `editor.stillsHead` (`.h3ct-stills-head`, sticky `z-index: 7`, hidden when `!tracks.enabled(state)`) and `editor.stillsBody` (`.h3ct-stills-body`) inside `editor.stillsEl`.
  - Unified `z-index: 7` on all sticky left gutter cells (`.h3ct-track-head`, `.h3ct-lane-header`, `.h3ct-ruler-head`, `.h3ct-stills-head`) above `.h3ct-playhead-overlay` (`z-index: 5`).
  - Matching mobile `min-width: var(--h3cx-track-width, 480px)` with zero external `margin-left` overhang across `.h3ct-ruler`, `.h3ct-track-editor`, `.h3ct-stills`, and `.h3ct-audio`.

- [ ] **Step 1: Write failing tests in `tests/web/track_editor.test.mjs` and update `tests/web/perf_algo.test.mjs`**

Add tests in `tests/web/track_editor.test.mjs` verifying:
- In Track Mode (`tracks.enabled(state)`), `editor.rulerHead` and `editor.stillsHead` are unhidden inside `editor.rulerEl` and `editor.stillsEl`, while ticks/markers render inside `editor.rulerBody` and `.h3ct-still` buttons render inside `editor.stillsBody`.
- In single-track mode (`!tracks.enabled(state)`), `editor.rulerHead.hidden === true` and `editor.stillsHead.hidden === true`.
- `scrubStart()` ignores pointerdown originating from `editor.rulerHead` and computes frame coordinates from `editor.rulerBody.getBoundingClientRect()` (distinct from `editor.rulerEl`).
- Injected CSS for `h3ct-style` and `h3ct-track-editor-style` sets sticky `position: sticky; left: 0; z-index: 7` on `.h3ct-track-head`, `.h3ct-lane-header`, `.h3ct-ruler-head`, and `.h3ct-stills-head` (strictly above `.h3ct-playhead-overlay` `z-index: 5`), removes `margin-left` from `.h3ct-lane.h3ct-independent > .h3ct-stills` and `> .h3ct-ruler`, constrains `.h3ct-audio-lane` width cleanly inside `.h3ct-audio`, and caps coarse-pointer `.h3ct-lane-action` so delete icons fit inside `--h3ct-track-head`.
- Update `tests/web/perf_algo.test.mjs:385` to query `.h3ct-still` via `editor.stillsBody.children` (or `findAll(editor.stillsEl, ...)`).

- [ ] **Step 2: Run targeted tests to verify new assertions fail**

Run: `node --test tests/web/track_editor.test.mjs tests/web/perf_algo.test.mjs`
Expected: FAIL (`rulerHead` / `stillsHead` undefined, CSS sticky z-index mismatch).

- [ ] **Step 3: Implement sticky gutter cells, pointer math, z-index hierarchy, and mobile width alignment**

- `web/h3c_timeline_editor.mjs`:
  - Build `this.rulerHead` (`.h3ct-ruler-head`, text `'24 fps'`, `hidden = true`) + `this.rulerBody` (`.h3ct-ruler-body`) inside `this.rulerEl`.
  - Build `this.stillsHead` (`.h3ct-stills-head`, `icon('stills')` + `.h3ci-sr` `'Stills'`, `hidden = true`) + `this.stillsBody` (`.h3ct-stills-body`) inside `this.stillsEl`.
  - Update CSS: `.h3ct-ruler` and `.h3ct-stills` use `display: flex; overflow: visible;` (with `overflow: hidden` on `.h3ct-ruler-body` / `.h3ct-stills-body`); `.h3ct-ruler-head` and `.h3ct-stills-head` use `position: sticky; left: 0; z-index: 7; flex: 0 0 var(--h3ct-track-head, 68px); width: var(--h3ct-track-head, 68px); display: flex; align-items: center; padding: 0 6px; background: #20242d; border-right: 1px solid #2c313c; overflow: hidden;` (and `[hidden] { display: none !important; }`).
  - Update `renderRuler(span)`: toggle `this.rulerHead.hidden = !tracks.enabled(this.state)` and call `replaceChanged(this.rulerBody, items, ...)`.
  - Update `scrubStart(event)` and `markerDragStart(event, markerEl)`: ignore clicks on `.h3ct-ruler-head`; measure rect from `this.rulerBody` (falling back to `this.rulerEl` if `rect.width <= 0`).
  - Update `stillsWidth()` and `renderStills(...)`: toggle `this.stillsHead.hidden = !tracks.enabled(this.state)`, read `this.stillsBody.clientWidth`, and call `replaceChanged(this.stillsBody, marks, ...)`.
- `web/h3c_track_editor.mjs`:
  - Elevate `.h3ct-track-head` and `.h3ct-independent .h3ct-lane-header` to `z-index: 7; border-right: 1px solid #2c313c; overflow: hidden;`.
  - Remove `.h3ct-stills` and `.h3ct-ruler` from the `margin-left: var(--h3ct-track-head)` rule (keep only `.h3ct-stack:not(.h3ct-stack-tray)` if needed, and keep `.h3ct-lane.h3ct-independent > .h3ct-stills, > .h3ct-ruler` at `margin-left: 0; width: calc(100% * var(--h3ct-zoom, 1));`).
  - Update `.h3ct-independent > .h3ct-audio .h3ct-audio-lanes > .h3ct-audio-lane` to `margin-left: var(--h3ct-track-head, 68px); width: calc(100% - var(--h3ct-track-head, 68px)); overflow: visible;`.
  - In `@media (pointer: coarse)`, set `--h3ct-track-head: 88px` and `.h3ct-lane .h3ci-button.h3ct-lane-action { min-height: 32px; min-width: 32px; padding: 4px !important; }` so icon + number + delete button never overflow the gutter.
- `web/h3c_studio.mjs`:
  - In `@media ${MOBILE_QUERY}`, ensure `.h3cx-studio .h3ct-lane .h3ct-track-head .h3ci-button.h3ct-lane-action` and `.h3ct-lane-header .h3ci-button.h3ct-lane-action` keep `min-height: 32px; min-width: 32px; padding: 4px !important;` so the blanket mobile `44px` button rule never blows out the gutter header.

- [ ] **Step 4: Run tests to verify they pass**

Run: `node --test tests/web/track_editor.test.mjs tests/web/perf_algo.test.mjs tests/web/join_bridges.test.mjs tests/web/video_layers_track.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/h3c_timeline_editor.mjs web/h3c_track_editor.mjs web/h3c_studio.mjs tests/web/track_editor.test.mjs tests/web/perf_algo.test.mjs
git commit -m "fix(timeline): add sticky left gutters to ruler/stills and align mobile track widths"
```

---

### Task 3: Close & Toggleable Inspector/References Sidebars + Minimize Retracted Timeline

**Files:**
- Modify: `web/h3c_icons.mjs:1-51`
- Modify: `web/h3c_studio.mjs` (CSS grid/responsive rules, `build()`, `loadLayout()`, `applyLayout()`, `setTimelineExpanded()`, new `setTimelineMinimized()`, `applyTimelineMinimized()`, `setInspectorVisible()`, `setReferencesVisible()`, `inspect()`, `renderNavigation()`)
- Test: `tests/web/studio_navigation.test.mjs`, `tests/web/join_bridges.test.mjs`

**Interfaces:**
- Consumes: `icon()` / `decorateIcon()` from `web/h3c_icons.mjs`, `Studio.layout` persisted in `localStorage` under `LAYOUT_KEY`.
- Produces:
  - Icons `'panelLeft'`, `'panelRight'`, `'panelBottom'` in `web/h3c_icons.mjs`.
  - Studio controls: `this.inspectorCloseBtn` (inside `.h3cx-inspector-head`), `this.libraryCloseBtn` (inside `.h3cx-library-head`), `this.minimizeTrackBtn` (`.h3cx-minimize-track` in `.h3cx-track-toolbar`), `this.timelineToggle` (`.h3cx-timeline-toggle` in `.h3cx-pane-toggles`), plus updated `this.inspectorToggle` using `panelRight` icon and visible at desktop & tablet widths (`> 600px`, hidden in Expanded mode & mobile).
  - Studio methods & state: `layout.minimized` (boolean, default `false`), `isTimelineMinimized()`, `setTimelineMinimized(on)`, `.h3cx-timeline-hidden` & `.h3cx-inspector-hidden` root classes.

- [ ] **Step 1: Write failing tests in `tests/web/studio_navigation.test.mjs` and update `tests/web/join_bridges.test.mjs`**

Add tests in `tests/web/studio_navigation.test.mjs` asserting:
- `icon('panelLeft')`, `icon('panelRight')`, and `icon('panelBottom')` return distinct SVG paths (not fallback `more` icon).
- Desktop `studio.inspectorToggle` is NOT hidden by `.h3cx-studio .h3cx-bar .h3cx-inspector-toggle { display: none }`, uses `panelRight` icon, and toggling `setInspectorVisible(false)` / `true` toggles `.h3cx-inspector-hidden`, `studio.inspector.hidden`, and `aria-expanded` across all 4 grid combinations (`referencesVisible × inspectorVisible`).
- `studio.inspectorCloseBtn` lives in `.h3cx-inspector-head` and closes the inspector on desktop (`inspectorVisible === false`), tablet (`601–899px`), and mobile (`mobilePage` returns from `'clip'` to `'viewer'`). Same for `studio.libraryCloseBtn` inside `.h3cx-library-head`.
- Passive `studio.inspect({ kind: 'clip', box: 'b1' })` when `inspectorVisible === false` does NOT re-open the closed inspector; explicit `inspect({ kind: 'clip', box: 'b1', reveal: true })` or `inspect({ kind: 'patch', ... })` or `inspect({ kind: 'audio' })` DOES open it.
- `studio.minimizeTrackBtn` (`.h3cx-minimize-track`) hides `studio.track` and `studio.splitTrack` via `.h3cx-timeline-hidden`, persists `layout.minimized = true` in `localStorage`, restores via `studio.timelineToggle`, is mutually exclusive with `expanded` (`setTimelineExpanded(true)` clears `minimized`, `setTimelineMinimized(true)` clears `expanded`), and CSS hides `.h3cx-minimize-track` inside `.h3cx-timeline-expanded` and `MOBILE_QUERY`.
- Update `tests/web/join_bridges.test.mjs:895` to assert `.h3cx-inspector-hidden .h3cx-main` and `.h3cx-timeline-hidden` rules instead of the obsolete desktop `display:none` on `.h3cx-inspector-toggle`.

- [ ] **Step 2: Run targeted tests to verify they fail**

Run: `node --test tests/web/studio_navigation.test.mjs tests/web/join_bridges.test.mjs`
Expected: FAIL.

- [ ] **Step 3: Implement icons, sidebar toggle/close headers, and retracted timeline minimize in `web/h3c_icons.mjs` and `web/h3c_studio.mjs`**

- `web/h3c_icons.mjs`: Add `panelLeft`, `panelRight`, `panelBottom` crisp 24-unit stroke paths.
- `web/h3c_studio.mjs`:
  - Decorate `this.libraryToggle` with `panelLeft` (label `'References'`), `this.timelineToggle` with `panelBottom` (label `'Timeline'`), `this.inspectorToggle` with `panelRight` (label `'Inspector'`), grouped in `.h3cx-pane-toggles`.
  - Add `.h3cx-inspector-head` (`this.inspectorTitle` + `this.inspectorCloseBtn` calling `this.setInspectorVisible(false)`) and `.h3cx-library-head` (heading `'References'` + `this.libraryCloseBtn` calling `this.setReferencesVisible(false)`).
  - Add CSS Grid rules for all 4 combinations:
    - default: `var(--h3cx-lib) minmax(0,1fr) var(--h3cx-insp)`
    - `.h3cx-references-hidden`: `minmax(0,1fr) var(--h3cx-insp)`
    - `.h3cx-inspector-hidden`: `var(--h3cx-lib) minmax(0,1fr)` (and `.h3cx-split-insp { display: none }`)
    - `.h3cx-references-hidden.h3cx-inspector-hidden`: `minmax(0,1fr)`
  - Update `setInspectorVisible(visible)`: toggle `.h3cx-inspector-hidden` (`!visible`), `.h3cx-inspector-open` (`visible`), `this.inspector.hidden = !visible && !this.mobileMedia.matches`, `this.inspectorToggle.setAttribute('aria-expanded', String(visible))`, `aria-pressed`, mutual exclusion with References below `900px`, and mobile page sync (`'clip'` ↔ `'viewer'`).
  - Update `inspect(target)`: when `!this.inspectorVisible && target.kind === 'clip' && target.reveal !== true`, update `inspectorTarget` and refresh without reopening the closed sidebar; open it for explicit `reveal: true` or non-clip targets (`patch`, `audio`, `text`, `overlap`). Ensure explicit `"Edit clip"` and still-tile clicks (`setPage('box')` / still click) pass or trigger open cleanly.
  - Add `layout.minimized` in `loadLayout()`, `isTimelineMinimized()`, `setTimelineMinimized(on)`, `applyTimelineMinimized()` (toggling `.h3cx-timeline-hidden`, hiding `this.track` and `this.splitTrack` when `!mobile && minimized && !expanded`, updating `this.timelineToggle` `aria-expanded`/`aria-pressed`), and `this.minimizeTrackBtn` (`.h3cx-minimize-track`, icon `collapse`, hidden in `.h3cx-timeline-expanded` and `MOBILE_QUERY`).
  - Ensure `setTimelineExpanded(true)` clears `this.layout.minimized = false` and `setTimelineMinimized(true)` clears `this.layout.expanded = false`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `node --test tests/web/studio_navigation.test.mjs tests/web/join_bridges.test.mjs tests/web/studio_tabs.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/h3c_icons.mjs web/h3c_studio.mjs tests/web/studio_navigation.test.mjs tests/web/join_bridges.test.mjs
git commit -m "feat(studio): make inspector closable/toggleable and add retracted timeline minimize"
```

---

### Task 4: Option A Top-Chrome Consolidation, Floating Toast Stack & Single-Row Mobile Timeline Bars

**Files:**
- Modify: `web/h3c_studio.mjs` (move `nav.h3cx-library-nav` into `header.h3cx-bar`, remove `.h3cx-expanded-nav`, build `.h3cx-toasts` container + toast CSS + dismiss/auto-dismiss logic for `syncNoticeBanner`, `sizeMatchBanner`, `activity`, `exportStatus`, and single-row mobile `.h3cx-track-toolbar` CSS)
- Modify: `web/h3c_transport.mjs:44-76` (single-row horizontally scrollable `.h3c-transport` on all `MOBILE_QUERY` viewports, not only landscape)
- Test: `tests/web/studio_navigation.test.mjs`, `tests/web/studio_tabs.test.mjs`, `tests/js/regression_sync.test.mjs`

**Interfaces:**
- Consumes: Task 3's `.h3cx-pane-toggles` (`libraryToggle`, `timelineToggle`, `inspectorToggle`) in `header.h3cx-bar`.
- Produces:
  - `nav.h3cx-library-nav` mounted directly inside `header.h3cx-bar` (visible in both normal and Expanded Timeline modes; `.h3cx-expanded-nav` removed).
  - `studio.toasts` (`.h3cx-toasts`) overlay container holding `this.syncNoticeBanner`, `this.sizeMatchBanner`, `this.activity`, and `this.exportStatus`, anchored bottom-center on desktop (`bottom: 14px`, `bottom: 42px` in expanded mode), above `.h3cx-mobile-nav` on mobile portrait (`bottom: 64px`), and bottom-left on mobile landscape (`bottom: 54px; left: 8px`) clear of `.h3cx-live-pip`.
  - Updated `showActivity({ text, onStop, actionLabel, onAction, error })` with `this.activityDismissBtn`, auto-dismiss (`5000ms`) for plain non-actionable non-error completions, sticky + `×` dismiss for actionable (`onAction`) and error (`error: true`) notices, and sticky warning/error rendering for `batchPausedError`.
  - `this.exportDismissBtn` on `this.exportStatus` to dismiss sticky `exportError` toasts (reset automatically when a new export starts or a new error string arrives).
  - `6000ms` auto-dismiss timer on `showSyncNotice()` (cancelled on hover/focus, manual dismiss, or new `showSyncNotice()` call).

- [ ] **Step 1: Write failing tests in `tests/web/studio_navigation.test.mjs` and `tests/web/studio_tabs.test.mjs`**

Add tests verifying:
- `nav.h3cx-library-nav` is a direct child of `studio.bar` (not `studio.center`), stays visible when `.h3cx-timeline-expanded` is active, and `.h3cx-expanded-nav` is no longer created.
- `studio.toasts` (`.h3cx-toasts`) contains `studio.syncNoticeBanner`, `studio.sizeMatchBanner`, `studio.activity`, and `studio.exportStatus`, while `studio.conflictBanner` and `studio.notice` remain direct children of `studio.root` (inline).
- CSS positions `.h3cx-toasts` at bottom-center on desktop (`bottom: 14px; left: 50%`), `bottom: 42px` in `.h3cx-timeline-expanded`, `bottom: 64px` on `MOBILE_QUERY`, and bottom-left clear of `.h3cx-live-pip` on mobile landscape.
- `showSyncNotice()` auto-dismisses after `6000ms`, cancels old timers when called twice, and pauses/clears cleanly on `hideSyncNotice()` or `giveBack()`.
- `showActivity({ text: 'Clip 1 updated.' })` shows `activityDismissBtn` and auto-dismisses after `5000ms`; `showActivity({ text: 'Clip 1 failed', error: true })` and `showActivity({ text: 'Skipped 1', actionLabel: 'Include protected', onAction: fn })` do NOT auto-dismiss and dismiss cleanly on `activityDismissBtn.click()`; active jobs (`onStop` present) hide `activityDismissBtn`.
- `exportStatus` error state shows `exportDismissBtn` (`is-error` class), hides when dismissed, and reappears if a different error or new build starts.
- Injected CSS for both `h3cx-style` and `h3c-transport-style` applies `flex-wrap: nowrap; overflow-x: auto` to `.h3cx-track-toolbar` and `.h3c-transport` under `MOBILE_QUERY` (portrait + landscape) and hides non-problem `.h3cx-track > .h3ct-hint` on `MOBILE_QUERY`.

- [ ] **Step 2: Run targeted tests to verify they fail**

Run: `node --test tests/web/studio_navigation.test.mjs tests/web/studio_tabs.test.mjs tests/js/regression_sync.test.mjs`
Expected: FAIL.

- [ ] **Step 3: Implement unified top bar, floating toast stack, timer/error dismissal, and single-row mobile timeline bars**

- `web/h3c_studio.mjs`:
  - Move `nav` (`.h3cx-library-nav`) into `bar` (`header.h3cx-bar`) right after `this.nameEl`, styled as a compact inline segmented pill bar (`min-height: 30px`, `26px` tabs); hide `summarySlot`/`savedSlot` below `1240px` so `header.h3cx-bar` stays single-row on laptops/desktops; hide `nav.h3cx-library-nav` on `MOBILE_QUERY` (preserving `.h3cx-mobile-nav`).
  - Remove `this.expandedNav` from `.h3cx-track-toolbar`; keep `nav.h3cx-library-nav` visible and interactive in `.h3cx-timeline-expanded`.
  - Create `this.toasts = el('div', 'h3cx-toasts')`, mount `this.syncNoticeBanner`, `this.sizeMatchBanner`, `this.activity`, and `this.exportStatus` inside `this.toasts`, and append `this.toasts` to `this.root` (keeping `this.conflictBanner` and `this.notice` inline in `this.root`).
  - Add `this.activityDismissBtn` inside `this.activity` (visible when `this._activityOverride` has no `onStop` and no active render/batch is running); add `{ error = false }` option to `showActivity()` and pass `error: true` in `_handleClipStoryAction` `catch (err)`.
  - Add auto-dismiss timers (`_syncNoticeTimer` = 6000ms, `_activityAutoTimer` = 5000ms) paused on `pointerenter`/`focusin`, resumed on `pointerleave`/`focusout`, and cleared in `hideSyncNotice()`, `hideActivity()`, and `giveBack()` (with `.unref?.()` for Node test safety!).
  - Add `this.exportDismissBtn` inside `this.exportStatus`, track `this._dismissedExportError`, clear it when `building === true` or `exportError` changes, and apply `.is-error` class when showing an export error.
  - Add `MOBILE_QUERY` CSS making `.h3cx-track-toolbar` `flex-wrap: nowrap; overflow-x: auto; overscroll-behavior-x: contain; scrollbar-width: none;` with direct children `flex-shrink: 0` and hiding `.h3cx-track > .h3ct-hint:not(.problem)`.
- `web/h3c_transport.mjs`:
  - Move the `flex-wrap: nowrap; overflow-x: auto; overscroll-behavior-x: contain; scrollbar-width: none;` + `.h3c-tr-group, .h3c-tr-extra { flex-wrap: nowrap; flex: 0 0 auto; }` rule from landscape-only into the full `MOBILE_QUERY` media query (`(max-width: 600px), (max-width: 1100px) and (max-height: 500px)`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `node --test tests/web/studio_navigation.test.mjs tests/web/studio_tabs.test.mjs tests/js/regression_sync.test.mjs tests/web/live_pip.test.mjs tests/web/on_demand_video_ui.test.mjs tests/js/playhead_and_shortcuts.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/h3c_studio.mjs web/h3c_transport.mjs tests/web/studio_navigation.test.mjs tests/web/studio_tabs.test.mjs
git commit -m "feat(studio): consolidate top header, add bottom floating toasts, and make mobile timeline bars single-row"
```

---

### Task 5: Browser E2E Updates, Module Versions, Parity Guardrails & Live Visual Verification

**Files:**
- Modify: `tests/browser/expanded_timeline.py` (update removed `.h3cx-expanded-nav` assertions to verify `.h3cx-bar .h3cx-library-nav` in expanded mode, update desktop `.h3cx-inspector-toggle` assertion, and add E2E assertions for multi-text-lane non-overlap, retracted timeline minimize, inspector close, and mobile sticky gutter alignment)
- Modify: `web/*.mjs` `?v=` hashes via `node tools/module_versions.mjs --update`
- Modify: `docs/roadmap-discipline/features.md` and new phase ledger `docs/roadmap-discipline/phases/2026-12-27-studio-chrome-timeline-mobile.md` (write-through recovery checkpoint)

**Interfaces:**
- Consumes: All changes from Tasks 1–4.
- Produces: Verified passing full JS/Python/MCP/Playwright suites + clean visual confirmation across desktop, tablet, and mobile viewports.

- [ ] **Step 1: Update `tests/browser/expanded_timeline.py` for the new header & toggle contracts and add visual/geometry E2E checks**

- Replace `.h3cx-expanded-nav` checks with `.h3cx-bar .h3cx-library-nav` visibility & navigation checks in expanded mode.
- Update `.h3cx-inspector-toggle` check to assert visible on desktop and hidden in expanded mode.
- Add assertions checking:
  - 2 text lanes in Expanded Timeline have distinct non-overlapping bounding boxes (`y1_bottom <= y2_top`).
  - Retracted `.h3cx-minimize-track` hides `.h3cx-track` and `.h3cx-split-h`, is hidden in Expanded mode, and `.h3cx-timeline-toggle` restores it.
  - Inspector `✕` close button hides `.h3cx-inspector` at `1440×900` and `768×1024`.
  - At mobile (`390×844`) retracted timeline with horizontal scroll (`scrollLeft > 0`), `.h3ct-stills-head` stays pinned at `left ≈ laneLeft`, `.h3ct-still` tiles do not paint over the left gutter, `.h3cx-track-toolbar` and `.h3c-transport` each stay 1 row tall (`<= 48px`), and `.h3cx-toasts` never overlaps `.h3cx-inspector-head` or `.h3cx-live-pip`.

- [ ] **Step 2: Update module version hashes**

Run: `node tools/module_versions.mjs --update && node tools/module_versions.mjs --check`
Expected: PASS (`module_versions --check` exits 0).

- [ ] **Step 3: Run all required verification suites**

Run:
1. `node tests/run.mjs`
2. `python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v`
3. `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`
4. Run Playwright browser tests (`tests/browser/expanded_timeline.py`, `tests/browser/studio_tracks.py`, `tests/browser/studio_ui_audit.py`) and inspect screenshots at `1440×900`, `768×1024`, and `390×844` to visually verify zero overlap, crisp spacing, contrast, and alignment.

Expected: All suites PASS with zero regressions.

- [ ] **Step 4: Update roadmap-discipline recovery checkpoint and commit**

Update `docs/roadmap-discipline/features.md` + create phase ledger `docs/roadmap-discipline/phases/2026-12-27-studio-chrome-timeline-mobile.md`, commit final verification updates.

```bash
git add web/ tests/ docs/roadmap-discipline/ docs/superpowers/
git commit -m "test(studio): verify multi-text lanes, sticky mobile gutter, sidebar/timeline toggles, and compact chrome"
```
