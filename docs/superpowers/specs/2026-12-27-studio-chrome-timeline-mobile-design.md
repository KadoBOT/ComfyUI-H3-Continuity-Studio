# Studio Top-Chrome Consolidation, Sidebar & Timeline Controls, and Timeline Mobile/Text-Lane Fixes

**Date:** 2026-12-27
**Branch:** `fix_timeline_overlap_mobile`
**Selected Approach:** Option A — Consolidate workspace tabs into top bar + floating toasts + single-row mobile timeline strips + structural fixes for Expanded text lanes, Inspector toggle/close, Timeline minimize, and Mobile retracted-timeline sticky gutters.

---

## 1. Intent & Why

H3 Continuity Studio is an Operate-mode video authoring surface inside ComfyUI. As features accumulated (multi-lane text, transport editing, external sync notices, activity bars, expanded timeline), five concrete friction points emerged—especially noticeable on smaller screens, tablets, and mobile:

1. **Unreadable overlapping subtitles in Expanded Timeline:** Projects with two or more text lanes (e.g., bilingual EN + PT captions) render every cue in one single 36 px row, painting lines directly on top of each other.
2. **Broken horizontal scrolling in Mobile Retracted Timeline:** When scrolling horizontally on mobile/narrow screens, the shots/stills strip (`+` / `→` tiles), ruler ticks, and red playhead line bleed across and underneath the sticky left lane header column (`🎵 1 | 🗑`), and mobile `min-width` math misaligns clips against stills/ruler.
3. **Unclosable Inspector sidebar on tablet / desktop:** The right-hand Inspector sidebar cannot be hidden above `899px`, has no `✕` close button inside the panel at `600–899px` (where it overlays `346px` over the Viewer), and reuses the `settings` sliders icon in the top bar.
4. **No way to hide the retracted timeline:** Users can expand the timeline to full-screen or leave it docked (`250px–70vh`), but cannot minimize/hide the retracted timeline completely when they want full vertical space for Viewer, Cast, Story, or References.
5. **Vertical chrome bloat at the top of Studio:** Desktop stacks 3+ persistent bars before the video stage (`header.h3cx-bar` → `nav.h3cx-library-nav` → `.h3cx-switch`), plus inline banners (`syncNotice`, `activity`, `sizeMatch`, `exportStatus`) that push the workspace down. Mobile Timeline stacks up to 5 wrapped toolbar/transport rows, leaving barely 1–2 lanes visible.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- Separate every text lane into its own stacked sub-lane in Expanded Timeline with clear lane labels and zero overlap during render or zoom.
- Make the retracted timeline's sticky left header column solidly mask clips, shots/stills, ruler ticks, and the playhead during horizontal scrolling on desktop and mobile, with exact horizontal scale alignment across all lanes.
- Add a **Minimize (hide)** control on the **retracted** timeline toolbar only (never shown in Expanded mode) that hides the timeline dock and splitter completely (`0px` bottom chrome), plus a top-bar **Timeline** toggle to restore it.
- Make the **Inspector** sidebar toggleable at all desktop/tablet widths (just like References) with a distinct `panelRight` icon, **and** add an explicit `✕` close button inside both the Inspector and References sidebar headers.
- Reclaim vertical space via Option A: move `Viewer | Story | Cast | References` into `header.h3cx-bar`, convert transient notices/activity/size-match/export status into floating non-blocking toasts, eliminate the duplicate `.h3cx-expanded-nav` bar, and keep mobile timeline toolbar + transport bar as compact single-row horizontally scrollable strips.

### Non-Goals
- No changes to the render engine, Timeline JSON schema, ComfyUI nodes, or backend HTTP routes.
- No redesign of Studio's dark color palette, typography, or core NLE mental model (refinement within existing identity).
- No changes to MCP tools (pure frontend layout/chrome UX; `h3_continuity/agent_api/coverage.json` requires no new routes/nodes, verified by guardrail tests).
- No collapsing of `Full video | Clip take` into the video stage overlay or hiding mobile range-edit actions behind extra drawers (that was Option B).

### Anti-Goals (Failure Conditions)
- **Never hide hard blocking errors in auto-dismissing toasts:** Draft conflicts (`.h3cx-conflict-banner`), read-only locks, and actionable seam errors (`.h3cx-notice`) remain inline and impossible to miss.
- **Never show the "Minimize/Hide timeline" button in Expanded mode:** Expanded mode keeps only its existing Minimize-to-compact (`minimize` icon) button.
- **Never break existing NLE shortcuts, mobile clip-tap staying on Timeline, or drag/scrub pointer math.**
- **Never let toasts block clicks on core controls or collide with the floating Live PiP window.**

---

## 3. Constraints

- **Browser & ComfyUI isolation:** Plain ES modules under `web/`, zero build step, zero external CSS/JS libraries; update module version query strings via `node tools/module_versions.mjs` if imports/files change.
- **Responsive breakpoints:** Must hold cleanly across desktop (`1440×900`, `1280×800`), narrow desktop (`1024×768`), tablet drawer (`768×1024`, `820×1180`), mobile portrait (`390×844`, `360×780`), and mobile landscape (`844×390`, `<=1100px × <=500px`).
- **Accessibility:** Keyboard focus order matches visual order; all icon-only controls keep `.h3ci-sr` / `aria-label` / `title` / `aria-expanded` or `aria-pressed`; touch targets remain usable on coarse pointers; respect `prefers-reduced-motion`.
- **DOM & test invariants:** Keep `.h3cx-track > .h3ct-lane > .h3ct-stills { order: 5; }`, keep `.h3cet-text-cue` elements descendants of `et.textTrack`, keep `.h3cx-sync-notice` class & `showSyncNotice()`/`hideSyncNotice()` API, and keep `.h3cx-project-actions` round-tripping cleanly to `.h3cx-mobile-more` on mobile.

---

## 4. Approaches Considered

| Approach | Summary | Trade-offs | Outcome |
| --- | --- | --- | --- |
| **Option A (Selected)** | Merge `Viewer \| Story \| Cast \| References` tabs into `header.h3cx-bar`; convert transient notices (`syncNotice`, `sizeMatch`, non-blocking `activity`, `exportStatus`) to floating toasts; make mobile timeline toolbar & transport single-row horizontal strips; remove duplicate `.h3cx-expanded-nav`. | Reclaims ~45–110 px on desktop and ~150+ px on mobile timeline while keeping `Full video \| Clip take` and all editing actions one click/tap away. | **Selected by user** |
| **Option B** | Everything in A, plus fold `Full video \| Clip take` into the stage overlay and tuck secondary mobile transport actions behind a drawer toggle. | Slightly more vertical space on tiny phones, but adds an extra tap to reach range-editing tools on mobile. | Rejected |
| **Option C** | Keep desktop's separate workspace tab row; only toastify notifications and fix mobile toolbar wrapping. | Minimal desktop diff, but leaves desktop with the extra 41 px top chrome row. | Rejected |

---

## 5. Detailed Design

### 5.1 Bug Fix — Multi-Text-Lane Stacking in Expanded Timeline (`web/h3c_expanded_timeline.mjs`)

**Root cause:** `collectTextCues(state)` merges all `state.text_lanes` and legacy `state.timed_text` into one flat list, and `_renderTextLane()` renders every cue inside one `36px`-tall `this.textTrack` at `top: 5px; bottom: 5px`.

**Solution:**
1. Export pure helper `collectTextLanes(state)` returning ordered lane objects:
   `[{ key, trackId, name, cues: [{ start, end, text, trackName, track }] }, ...]`
   - In Track Mode (`state.tracks` has `type === 'text'` entries), preserve the `state.tracks` order for non-empty text lanes (matching `state.text_lanes` entries by `track` id, falling back to any extra `state.text_lanes` entries not listed in `state.tracks`).
   - Include legacy `state.timed_text` as its own lane (`key: 'legacy:timed_text'`, `name: 'Text'`) only when it has cues and isn't superseded by `state.text_lanes`.
   - Keep `collectTextCues(state)` returning `collectTextLanes(state).flatMap((lane) => lane.cues)` for backward compatibility.
2. Render stacked sub-lanes inside `this.textRow`:
   - `this.textTrack` becomes a flex-column container (`display: flex; flex-direction: column; gap: 4px; padding: 4px 10px; height: auto; min-width: 0;`).
   - Each lane renders a `.h3cet-text-lane` (`position: relative; height: 30px; width: 100%; border-radius: 4px; background: rgba(255,255,255,0.015);`, with `data-text-lane-key` and `data-text-track`) containing its `.h3cet-text-cue` pills (`top: 2px; bottom: 2px;`).
   - The left rail (`this.textRail`) renders:
     - Single lane: `Text` (or lane name if custom) + subtle cue count, centered vertically.
     - Multiple lanes (2+): vertically aligned `.h3cet-text-rail-item` labels (each `height: 30px`, matching the `4px` gap and `4px` vertical padding of `this.textTrack`) displaying each lane's concise name (e.g., `Text 1`, `Text 2`, or custom track name, truncated with `title`). Clicking a rail item or any cue in that lane selects `audioLanes.selectedTextTrack = lane.trackId`, calls `editor.inspect({ kind: 'text', track: lane.trackId })`, and minimizes to the Text inspector.
   - Store structured `this._textLaneRecords = [{ lane, laneEl, cueEntries: [{ pill, cue }] }]` so `_repositionAudioAndText()` repositions every cue across every lane on zoom/resize without rebuilding DOM.
   - When `lanes.length === 0`, keep `this.textRow.hidden = true` (`0px`, preserving opt-in silence).

```text
Expanded Timeline (2 text lanes):
┌────────┬───────────────────────────────────────────────────────────────┐
│ Text 1 │ [It was almost eleven at night...]   [The street was empty...]│
├────────┼───────────────────────────────────────────────────────────────┤
│ Text 2 │ [Eram quase onze da noite...]        [A rua estava deserta...]│
└────────┴───────────────────────────────────────────────────────────────┘
```

---

### 5.2 Bug Fix — Mobile & Desktop Retracted Timeline Sticky Gutter (`web/h3c_timeline_editor.mjs`, `web/h3c_track_editor.mjs`, `web/h3c_studio.mjs`)

**Root cause:**
1. `.h3ct-stills` and `.h3ct-ruler` offset via `margin-left: var(--h3ct-track-head)` with no sticky left gutter block, so scrolling right moves shot tiles (`+`/`→`) and ruler ticks directly underneath the sticky `.h3ct-track-head` column.
2. `.h3ct-playhead-overlay` (`z-index: 5`) paints above `.h3ct-track-head` / `.h3ct-lane-header` (`z-index: 3`), so the red playhead slices right across `🎵 1 | 🗑` when scrolled past `0s`.
3. On mobile (`@media MOBILE_QUERY`), `min-width: var(--h3cx-track-width)` applies equally to `.h3ct-track-editor` (includes header width inside) and `.h3ct-stills`/`.h3ct-ruler`/`.h3ct-audio` (add header width outside as `margin-left`), desynchronizing clip vs. shot horizontal positions.
4. Coarse-pointer button sizing (`44px`) inside `.h3ct-track-head` (`68px`/`96px`) can push delete icons past the gutter edge.

**Solution:**
1. **Sticky left gutter cells on `.h3ct-ruler` and `.h3ct-stills` (in Track Mode `.h3ct-independent`):**
   - Keep `.h3ct-ruler` (`order: 1`) and `.h3ct-stills` (`order: 5`) as direct children of `.h3ct-lane`.
   - Structure `.h3ct-ruler` with two children:
     - `this.rulerHead` (`.h3ct-ruler-head`, `hidden` when not `.h3ct-independent`): sticky left cell (`position: sticky; left: 0; z-index: 7; width: var(--h3ct-track-head); flex: 0 0 var(--h3ct-track-head); background: #1c2029; border-right: 1px solid #2c313c;`) displaying `24 fps`.
     - `this.rulerBody` (`.h3ct-ruler-body`, `flex: 1 1 auto; position: relative; min-width: 0; height: 100%; overflow: hidden;`): holds ticks, range highlight, and markers. `scrubStart()` measures against `this.rulerBody` (and ignores pointerdown on `this.rulerHead`).
   - Structure `.h3ct-stills` with two children:
     - `this.stillsHead` (`.h3ct-stills-head`, `hidden` when not `.h3ct-independent`): sticky left cell (`position: sticky; left: 0; z-index: 7; width: var(--h3ct-track-head); flex: 0 0 var(--h3ct-track-head); background: #1e222b; border-right: 1px solid #2c313c;`) displaying a subtle `stills` icon + sr-only `"Stills"` label.
     - `this.stillsBody` (`.h3ct-stills-body`, `flex: 1 1 auto; position: relative; min-width: 0; height: 100%; overflow: hidden;`): holds all `.h3ct-still` marks at `0%..100%`. `stillsWidth()` reads `this.stillsBody.clientWidth`.
   - Remove `margin-left: var(--h3ct-track-head)` from `.h3ct-lane.h3ct-independent > .h3ct-stills` and `> .h3ct-ruler`; both now use `display: flex; width: calc(100% * var(--h3ct-zoom, 1));` — matching `.h3ct-track-editor` identically at every zoom and at mobile `min-width: var(--h3cx-track-width, 480px)`!
2. **Audio lane alignment in `.h3ct-independent`:**
   - Ensure `.h3ct-independent > .h3ct-audio .h3ct-audio-lanes > .h3ct-audio-lane` uses `width: calc(100% - var(--h3ct-track-head, 68px))` alongside `margin-left: var(--h3ct-track-head, 68px)` (so total width matches `.h3ct-track-editor` and `.h3ct-stills` cleanly, never overhanging by `96px` on mobile!).
3. **Z-index layering & solid gutter border:**
   - Elevate all sticky left gutter cells (`.h3ct-track-head`, `.h3ct-lane-header`, `.h3ct-ruler-head`, `.h3ct-stills-head`) to `z-index: 7` (above `.h3ct-playhead-overlay` at `z-index: 5`) with opaque backgrounds and a consistent `border-right: 1px solid #2c313c` + `overflow: hidden`.
   - When scrolled right (`scrollLeft > 0`), clips, shot tiles, ruler ticks, AND the playhead slide cleanly *behind* the frozen left column instead of bleeding across it.
4. **Compact coarse-pointer lane-head actions:**
   - On `@media (pointer: coarse)` and `MOBILE_QUERY`, set `--h3ct-track-head: 88px` (or `96px`) and cap `.h3ct-lane .h3ci-button.h3ct-lane-action` to `min-width: 32px; min-height: 32px; padding: 4px !important;` inside the `48–56px` row so the icon + track number + delete button fit cleanly inside `--h3ct-track-head` with zero overflow.

```text
Mobile Retracted Timeline (scrolled horizontally):
┌─────────┬───────────────────────────────────────────────┐
│ 24 fps  │  4s            6s            8s               │  <-- ticks mask behind 24 fps
├─────────┼───────────────────────────────────────────────┤
│ 🎞  ▾   │ ████ Clip 1 ████│████ Clip 2 ████             │  <-- clips & playhead mask behind 🎞 ▾
├─────────┼───────────────────────────────────────────────┤
│ 🎵 1 🗑 │                  [audio / empty]              │  <-- 🗑 fits inside 88px gutter
├─────────┼───────────────────────────────────────────────┤
│ 🖼      │ [+][+][+][→][+][+][+][+]                      │  <-- shots mask behind 🖼 gutter!
└─────────┴───────────────────────────────────────────────┘
```

---

### 5.3 New Feature — Close & Toggleable Inspector Sidebar (`web/h3c_studio.mjs`, `web/h3c_icons.mjs`)

1. **Distinct sidebar toggle icons (`web/h3c_icons.mjs`):**
   - Add `panelLeft` (sidebar left), `panelRight` (sidebar right), and `panelBottom` (bottom dock/timeline) stroke icons matching the 24-unit `1.6` stroke style.
   - Use `panelLeft` (or keep `refs` icon—builder's call; `panelLeft` / `panelBottom` / `panelRight` forms a crisp, unmistakable 3-icon pane-layout cluster in the top-right of the Studio bar!).
   - Assign `panelRight` to `this.inspectorToggle` (replacing the ambiguous `settings` sliders icon that duplicated Project Settings).
2. **Toggleable at all desktop & tablet widths:**
   - Remove the desktop `display: none` rule on `.h3cx-inspector-toggle`; show it at all non-mobile widths (`> 600px`, hidden in `MOBILE_QUERY` where bottom nav owns switching and hidden in `.h3cx-timeline-expanded`).
   - Add `.h3cx-inspector-hidden` state class on `.h3cx-studio`:
     - Both visible: `grid-template-columns: var(--h3cx-lib) minmax(0, 1fr) var(--h3cx-insp);`
     - Only References hidden: `grid-template-columns: minmax(0, 1fr) var(--h3cx-insp);`
     - Only Inspector hidden: `grid-template-columns: var(--h3cx-lib) minmax(0, 1fr);` (`.h3cx-split-insp` hidden)
     - Both hidden: `grid-template-columns: minmax(0, 1fr);` (both vertical splitters hidden; center gets 100% width!)
   - Default `inspectorVisible`: `true` when `innerWidth >= 900`, `false` when `innerWidth < 900` (matching `referencesVisible`), so tablet/narrow viewports don't open with a 346 px drawer blocking the Viewer.
   - Smart `inspect()` behavior:
     - On mobile Timeline tab (`mobilePage === 'timeline'`), tapping a clip continues to select without switching tabs (existing behavior preserved).
     - When the user has explicitly closed the Inspector (`!this.inspectorVisible`), passive clip selection (`kind === 'clip'` without explicit `reveal: true`) updates the inspector target in the background without popping the closed drawer back over the Viewer; explicit edit actions (`Edit clip`, clicking a still target, `patch`, `audio`, `text`, `overlap`, or clicking the Inspector toggle) open it.
3. **Explicit Close (`✕`) button inside both Sidebars:**
   - **Inspector header (`.h3cx-inspector-head`):** Flex header row containing `this.inspectorTitle` + `this.inspectorCloseBtn` (ghost `close` icon button, `aria-label="Close inspector"`, `title="Hide inspector"`). Always visible at the top of `this.inspector` (even when `target === 'patch'`, where the title displays the patch heading or `"Clip edit"`). Clicking calls `this.setInspectorVisible(false)` — hiding the desktop pane (`>= 900px`), closing the `346px` drawer (`601–899px`), or returning mobile (`<= 600px`) to `'viewer'`.
   - **References header (`.h3cx-library-head`):** Matching flex header row containing `"References"` title + `this.libraryCloseBtn` (ghost `close` icon button, `aria-label="Close references"`, `title="Hide references"`), calling `this.setReferencesVisible(false)`.

---

### 5.4 New Feature — Minimize Retracted Timeline (`web/h3c_studio.mjs`, `web/h3c_icons.mjs`)

1. **Retracted-only Minimize button:**
   - Add `this.minimizeTrackBtn` (`className: 'h3cx-minimize-track'`, icon `collapse` or `chevron` pointing down, `aria-label="Minimize timeline"`, `title="Hide timeline"`) right beside `this.expandTrackBtn` in `.h3cx-track-toolbar`.
   - Hide `this.minimizeTrackBtn` in:
     - Expanded mode (`.h3cx-studio.h3cx-timeline-expanded .h3cx-minimize-track { display: none !important; }`) — strictly honoring *"add a minimize option to the retracted timeline (not the expanded)"*.
     - Mobile mode (`@media MOBILE_QUERY`, where Timeline is already a dedicated bottom-nav page).
2. **Minimized state (`.h3cx-timeline-hidden`):**
   - Stored in `this.layout.minimized` (boolean, default `false`, persisted in `LAYOUT_KEY` alongside `expanded`).
   - Mutually exclusive with `expanded`:
     - Clicking `minimizeTrackBtn` calls `this.setTimelineMinimized(true)` → hides `this.track` and `this.splitTrack` completely (`display: none`), expanding `.h3cx-main` to fill 100% of vertical space (`0px` bottom chrome!).
     - Expanding (`setTimelineExpanded(true)`) automatically clears `minimized = false`.
3. **Restoring the timeline:**
   - Add `this.timelineToggle` (icon `panelBottom`, `aria-label="Show or hide timeline"`, `aria-controls="h3cx-track"`, `aria-pressed` / `aria-expanded` reflecting `!minimized`) in the top Studio header bar right between `this.libraryToggle` and `this.inspectorToggle`!
   - Clicking `this.timelineToggle`:
     - If timeline is minimized → restores retracted timeline (`setTimelineMinimized(false)`).
     - If timeline is retracted → minimizes it (`setTimelineMinimized(true)`).
     - If timeline is expanded → exits expanded or stays hidden in expanded mode (hidden in `.h3cx-timeline-expanded` alongside `libraryToggle`/`inspectorToggle`, since Expanded mode already has its own Minimize-to-compact button!).

---

### 5.5 UX Improvement (Option A) — Top-Row Consolidation, Floating Toasts & Compact Mobile Timeline Bars

#### A. Unified Single-Row Top Header (`header.h3cx-bar`)
Move `nav.h3cx-library-nav` (`Viewer | Story | Cast | References`) from `.h3cx-center` directly into `header.h3cx-bar`:

```text
Desktop (>= 900px):
┌───────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ [✕] [Project ▾]  [ Viewer | Story | Cast | References ]  10 clips · 80s   [↶][↷][🕒][+][⚙][⬇] │ [◧][⬓][◨] │
├───────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ [Full video | Clip take] [Bridge] [Export]                                                    [↗][⬇][★]   │
│                                                                                                           │
│                                      VIDEO STAGE / FOCUS WORKSPACE                                        │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

- **Eliminates a full ~41 px dedicated row** inside `.h3cx-center` on every desktop/tablet view!
- **Eliminates the duplicate `.h3cx-expanded-nav` strip** in Expanded Timeline — because `nav.h3cx-library-nav` now lives in `header.h3cx-bar`, it stays visible and clickable in BOTH normal and expanded modes!
- Style `nav.h3cx-library-nav` inside `.h3cx-bar` as a sleek inline segmented tab track (`background: #12151c; border: 1px solid #2c313c; border-radius: 6px; padding: 2px; gap: 2px; min-height: 30px;`) with compact `26px`-tall tabs (`role="tab"`, preserving arrow-key navigation & `aria-selected`).
- Keep `header.h3cx-bar` crisp (`min-height: 44px; padding: 4px 10px; gap: 6px;`) and prevent awkward wrapping:
  - Group `[References] [Timeline] [Inspector]` pane toggles inside `.h3cx-pane-toggles` on the far right (separated by a subtle `1px` vertical divider from project actions).
  - Hide non-essential `summarySlot` / `savedSlot` below `1240px` (`display: none` below `1240px`, keeping the title, workspace tabs, project actions, and pane toggles on ONE clean row down to `900px`!).
  - At `601–899px` (tablet), allow clean single-row horizontal scroll or compact icon-only workspace tabs / compact project actions without blowing up into 3 stacked rows; keep pane toggles always visible and one tap away.
  - On `MOBILE_QUERY` (`<= 600px`), `nav.h3cx-library-nav` stays hidden (just as today, since `.h3cx-mobile-nav` + `More` handle mobile navigation) and `header.h3cx-bar` stays one slim `48px` row (`[✕] [Project ▾]`).

#### B. Floating Toast Stack (`.h3cx-toasts`) for Transient Notifications & Non-Blocking Status
Replace layout-shifting notification rows with an overlay toast container (`.h3cx-toasts`) positioned inside `.h3cx-studio` in a **non-occluding bottom region** (never top-right, so it never covers `.h3cx-inspector-head` `✕`, `.h3cx-links`, `.h3cx-stage-pip`, or Expanded Timeline's zoom/minimize buttons):

- **Positioning (our call — refined after layout geometry check):**
  - **Desktop (normal & retracted timeline):** `position: absolute; bottom: 14px; left: 50%; transform: translateX(-50%); z-index: 46; display: flex; flex-direction: column-reverse; align-items: center; gap: 6px; max-width: min(520px, calc(100vw - 400px)); pointer-events: none;` — horizontally centered, completely clear of the top bar, right-side Inspector, left-side References, bottom-left `Add lane` footer, and bottom-right `.h3cx-live-pip` (`width: 360px`).
  - **Desktop (Expanded Timeline):** `bottom: 42px;` (sits cleanly above the `34px` `.h3cet-footer` bar and never touches top toolbars or PiP).
  - **Mobile portrait (`<= 600px`):** `bottom: 64px; left: 8px; right: 8px; transform: none; max-width: none; align-items: stretch;` (sits cleanly above `.h3cx-mobile-nav`, completely clear of the top bar, viewer switch, inspector header, and timeline toolbar/transport).
  - **Mobile landscape (`max-width: 1100px` and `max-height: 500px`):** `bottom: 54px; left: 8px; right: auto; transform: none; max-width: min(380px, calc(100vw - 368px)); align-items: flex-start;` (anchored bottom-left above mobile nav, clear of bottom-right `.h3cx-live-pip`).
  - Individual visible toasts get `pointer-events: auto; border-radius: 8px; box-shadow: 0 10px 28px rgba(0,0,0,0.48);`.

- **Routing, Error States & Dismissal (our call — keeps blocking errors unmistakable and prevents stale stuck toasts):**
  1. **`.h3cx-sync-notice`** (`showSyncNotice` / `hideSyncNotice`): dismissible floating status toast with `×` button and calm `6s` auto-dismiss (paused on hover/focus; preserves `onDismiss` callback contract).
  2. **`.h3cx-size-match-banner`**: sticky actionable toast (`Match size` + `Dismiss`), never auto-dismissed.
  3. **`.h3cx-export-status`**: floating progress toast while assembling video; when an export error occurs (`exportError`), renders with high-contrast error styling, stays **sticky (no auto-dismiss)**, and includes a `×` dismiss button (calling a clean dismiss handler that clears the displayed export error toast).
  4. **`.h3cx-activity`**: floating status pill/toast for live render / still batch / server batch / AI story progress and one-shot AI feedback:
     - **Active jobs** (rendering, still batch, running server batch, AI story running): stays visible with progress + scoped controls (`Stop`, `Pause`, `Pin PiP`, `Cancel`) while active; no `×` button needed while actively running.
     - **Paused / Paused-on-error server batches (`batchPaused` / `batchPausedError`)**: stays **sticky (never auto-dismissed)** with high-contrast warning/error styling and `Retry` / `Resume` / `Skip step` / `Cancel` operator controls.
     - **One-shot `showActivity()` completions & errors**: add a `×` dismiss button (`this.activityDismissBtn`, calls `hideActivity()`) whenever `showActivity()` shows a finished/error message (i.e. `onStop` is null):
       - Plain informational completions (e.g. `"Clip N updated."`, `"Cast synchronized."`, no `onAction`, not error): **auto-dismiss after 5s** (paused on hover/focus) AND manually dismissible via `×`.
       - Actionable notices (e.g. `"Include protected"` with `onAction`) and caught AI errors (passed with `{ error: true }` or detected from failure): stay **sticky (no auto-dismiss)** with `×` dismiss button until the user acts or dismisses.
- **What stays inline (0 px when hidden, high visibility when triggered):**
  - `.h3cx-conflict-banner` (`role="alert"` — unsaved draft vs. workflow conflict requiring user choice).
  - `.h3cx-notice` (read-only lock note and `.h3ct-seam-banner` actionable seam diagnostics).

#### C. Single-Row Mobile Retracted Timeline Bars (`web/h3c_studio.mjs`, `web/h3c_transport.mjs`)
Look at Screenshot 4: on mobile portrait, `.h3cx-track-toolbar` wrapped into 2 rows and `.h3c-transport` wrapped into 3 rows (5 stacked rows above the tracks).
- Under `MOBILE_QUERY` (both portrait `<= 600px` and landscape):
  - **`.h3cx-track-toolbar`**: `flex-wrap: nowrap; overflow-x: auto; overscroll-behavior-x: contain; gap: 4px; padding-bottom: 2px; scrollbar-width: none;` with direct children `flex-shrink: 0;` — always **1 compact row (~38 px)**!
  - **`.h3c-transport`**: `flex-wrap: nowrap; overflow-x: auto; overscroll-behavior-x: contain; gap: 4px; padding: 3px 6px; scrollbar-width: none;` with `.h3c-tr-group` and `.h3c-tr-extra` `flex-wrap: nowrap; flex: 0 0 auto;` — always **1 compact row (~38 px)**!
  - Hide `.h3cx-track > .h3ct-hint` (mouse drag instructions) on `MOBILE_QUERY` (when not `.problem`) to save another ~22 px.
- **Total vertical reclaim on mobile Timeline:** ~150+ px (from ~225 px of stacked toolbars down to ~80 px), more than doubling visible timeline lanes!

#### D. Tighter Expanded Timeline Top Chrome (`web/h3c_expanded_timeline.mjs`, `web/h3c_studio.mjs`)
- Remove `.h3cx-expanded-nav` from `.h3cx-track-toolbar` (replaced by the unified `nav.h3cx-library-nav` in `header.h3cx-bar`).
- Keep `.h3cet-legend` ultra-compact (`min-height: 22px; padding: 2px 10px;`) and auto-hide `.h3cet-legend` ONLY if we keep it visible when `connMode !== 'off'`? Wait: keeping `.h3cet-legend` visible (with compact `22px` height and `flex-wrap: wrap` with no `overflow: hidden`) preserves full compatibility with Phase 35's plain-language legend contract while still saving ~45–80 px from the unified header + floating toasts!

---

## 6. Left to the Builder

- Exact SVG path geometry for `panelLeft`, `panelRight`, and `panelBottom` in `web/h3c_icons.mjs`.
- Smooth CSS transitions (`150–200ms` ease-out, respecting `prefers-reduced-motion`) for toast entrance and pane toggles.
- Updating existing unit/UI/Playwright assertions that explicitly asserted the old desktop-hidden `.h3cx-inspector-toggle` or removed `.h3cx-expanded-nav`, and adding fresh regression tests covering all 5 deliverables.
- Running `node tools/module_versions.mjs --update` (if needed) and verifying `node tests/run.mjs`, MCP guardrail tests, `mcp_adapter` tests, and live headless Playwright visual verification at desktop (`1440×900`), tablet (`768×1024`), and mobile (`390×844`).
