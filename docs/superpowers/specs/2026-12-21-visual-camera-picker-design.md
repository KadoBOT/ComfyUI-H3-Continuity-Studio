# Visual Camera Framing & Movement Picker — Design Spec

**Date:** 2026-12-21  
**Status:** Approved (mockup reviewed, 24 Flow GIFs audited & verified)  
**Scope:** Rich visual camera framing (55 static presets reused from sibling `shows`) and creative camera movement / shot-rig (24 animated GIF archetypes with direction chips) picker inside H3 Continuity Studio's clip prompt editor (`web/`), backed by a single shared catalog synced to Python AI assist and Story Writer (`h3_continuity/`).

---

## 1. Intent & Why

Today H3 Continuity Studio's structured prompt form hides camera choices behind **Advanced → Camera** using plain HTML `<datalist>` inputs with shallow options: only 4 framing strings (`Wide`, `Medium`, `Close-up`, `Extreme close-up`), zero suggestions for `Camera position`, and a flat 26-item text list for `Camera movement` (`web/h3c_prompt_fields.mjs`, mirrored in `h3_continuity/field_assist.py` and `h3_continuity/story_writer.py`). Users cannot browse camera framing visually or easily discover expressive camera moves and shot rigs (such as Vertical Arc, 180°/360° Arc, Pendulum Swing, FPV Flythrough, Backward/Side Tracking, Crane, Drone Aerial, Selfie Handheld, Rider/Action POV, Mount/SnorriCam, Low-Angle Chase, or Dolly Zoom).

Sibling repo `shows` already contains 55 cohesive B&W manga-ink `.webp` framing thumbnails (`480×320`) across 5 framing categories. Reusing those 55 framing thumbnails alongside 24 custom animated movement/shot-rig GIFs in a unified visual picker turns camera direction into a fast, visual 1-to-2-click workflow while writing clean, editable MiniMax-H3 prompt cues and keeping AI Field Assist and Story Writer speaking the same vocabulary.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
1. **Reuse 55 framing presets & `.webp` thumbnails from `shows`:** Copy the 55 B&W manga-ink `.webp` assets (`shows/wizard/public/assets/camera-examples/*.webp`) into `web/assets/camera-framing/` and map each preset across 5 framing tabs (`Shot Size`, `Angle & Roll`, `Lens / Perspective`, `Camera Height`, `Composition`) to concrete H3 multi-cue writes.
2. **Add 24 creative camera movement & shot-rig archetypes with direction/variant chips:** Organize all existing 26 H3 `camera_movement` values plus creative kinetic/rig shots into 24 archetypes across 4 tabs (`Core`, `Tracking & Aerial`, `Arcs & Kinetic`, `Rigs, Handheld & Optical`), displayed with animated looping `.gif` previews from `web/assets/camera-moves/<id>.gif` and graceful vector/caption placeholder tiles whenever a `.gif` file is not yet present on disk.
3. **Multi-cue H3 prompt population:** Picking a framing preset populates `Shot size`, `Composition`, and `Camera position` (plus `Depth of field` when lens-defining). Picking a movement/rig preset populates `Camera movement` and `Camera direction` (clearing `Camera direction` on `Static Shot`), and optionally populates `Camera position` when the rig implies a camera placement (with non-destructive overlap handling when `Camera position` is already filled). All fields remain plain editable H3 prompt text.
4. **Accessible entry points:** Surface a compact **Camera** visual-picker trigger on every `Shot N` card on the main `Shots` tab (auto-pinning `Advanced` when a preset is applied) as well as dedicated Framing/Movement picker triggers inside **Advanced → Camera**.
5. **Single shared catalog synced with Python AI:** Store the complete 55-framing + 24-movement catalog in one file (`web/h3c_camera_catalog.mjs`) read synchronously by browser ES modules and parsed via stdlib `json` in Python (`h3_continuity/camera_catalog.py`), keeping `web/h3c_prompt_fields.mjs`, `h3_continuity/field_assist.py`, and `h3_continuity/story_writer.py` (`ADVANCED_PROMPT_INSTRUCTIONS`) in lockstep.

### Non-Goals
- **No Google Flow prompt docs or video-generation scripts in the repository:** Only the final `.gif` files in `web/assets/camera-moves/` belong in the repo.
- **No new persistence schema or `cameraPresetId` field in timeline JSON:** H3 prompts remain pure text (`Composition:`, `Shot size:`, `Camera position:`, `Camera movement:`, `Camera direction:`, `Depth of field:`).
- **No per-preset character-target sub-forms in v1** (such as `shows`'s OTS foreground/focus cast chips): H3 already exposes `Camera subject` and `Focus` fields right beside the picker.
- **No changes to Stills, Scene Map, or untracked Canvas surfaces:** Scoped to `PromptFormPanel` on `main`.
- **No changes to `h3_continuity/h3_prompt_schema.py` (`CAMERAS` strict JSON enum) or `h3_continuity/h3_prompt_compile.py` (`CAMERA_ACTIONS`):** Strict-schema Story snapshots keep their exact 20-value enum untouched.
- **No new HTTP routes or ComfyUI nodes:** Static assets are served natively by ComfyUI's `WEB_DIRECTORY = "./web"`.

### Anti-Goals
- **Never emit `SCREEN_FX_PATTERNS` triggers into H3 prompt cues:** `h3_continuity/h3_prompt_validate.py` (`lint_screen_fx`) flags `35mm`, `16mm`, `vignette`, `grain`, `anamorphic`, `vintage`, `analog`, `letterbox`, `VHS`, `CRT`, `flicker`, `overlay`, `lens flare`, `scratches`, `light leak`, and `crackle`. Every emitted framing and movement cue MUST pass `lint_screen_fx` with zero warnings (e.g., use `"wide-angle"`, `"ultra-wide"`, `"telephoto"`, `"fisheye"` optical phrasing instead of bare `"16mm"` or `"35mm"`).
- **Never emit vague camera words forbidden by H3 Singularity §9:** Never write `"dynamic camera"` or `"cinematic camera"` in any preset cue (e.g., Reel 2's `/Dynamic` becomes concrete `"Low-Angle Chase"` / `"low-angle lateral chase sweeping tightly past the moving subject"`).
- **Never silently overwrite a user's existing `Camera position` framing when picking a rig-based movement** without explicit opt-in in the modal preview bar.
- **Never break existing `PromptFormPanel` DOM contracts:** Keep all existing `aria-label` names (`Shot N Composition`, `Shot N Shot size`, `Shot N Camera movement`, etc.), `Advanced` switch toggle/confirmation behavior, draft-conflict protection, and read-only enforcement intact.

---

## 3. Constraints

- **ComfyUI static serving & cache-busting:** `__init__.py` sets `WEB_DIRECTORY = "./web"`. `tools/module_versions.mjs` content-hashes and stamps `?v=<hash>` onto `.mjs`/`.js` imports only (not `.json`), and browser/Node tests import `.mjs` modules synchronously without an HTTP server.
- **Zero-dependency vanilla DOM:** All Studio UI under `web/` is plain ES modules + injected `<style>` tags with zero framework or bundler dependencies, tested headlessly under `node --test` via `tests/web/fake_dom.mjs`.
- **Continuity framing-tier validation:** `h3_continuity/h3_prompt_validate.py` (`_FRAMING_OPEN_TIERS`) and `web/h3c_timeline_model.mjs` (`FRAMING_OPEN_TIERS`) inspect `Shot size:` and `Composition:` lines to detect wide↔close-up continuation jumps. Emitted `Shot size:` strings must align cleanly with those tiers.
- **MCP & Docs Parity (`AGENTS.md` / `.agents/skills/h3-mcp-parity/SKILL.md`):** No new HTTP routes or ComfyUI nodes are introduced, so `coverage.json` routes/nodes stay intact; user guide (`guide/`) and affected end-user skills (`skills/h3-continuity-*/SKILL.md`) must stay aligned and pass `test_mcp_coverage_guardrail.py`, `node tests/run.mjs`, `mcp_adapter` tests, `tools/module_versions.mjs --check`, and `mkdocs build --strict`.

---

## 4. Approaches Considered

| Approach | Summary | Trade-offs | Decision |
| --- | --- | --- | --- |
| **A. Shared catalog + unified vanilla-DOM modal + Python AI sync** | Single strict-JSON ES module (`web/h3c_camera_catalog.mjs`) read by JS UI and Python (`camera_catalog.py` → `field_assist.py`, `story_writer.py`), one modal (`web/h3c_camera_picker.mjs`) with Framing (55 `.webp`) + Movement (24 `.gif` + direction chips) tabs, hooked into Shot cards and Advanced → Camera. | Slightly more wiring than JS-only because Python parses the shared catalog and tests verify cross-language parity, but manual picking and AI suggestions speak one exact vocabulary with zero duplication and zero new HTTP routes. | **Selected** |
| **B. JS-only modal picker** | Hardcode the 55 framing + 24 movement presets in `web/` only; leave `field_assist.py` and `story_writer.py` unchanged. | Smallest diff, zero Python changes, but AI Suggest and Story Writer stay stuck on the 4 shallow shot sizes and old 26 movements, creating drift between manual picks and AI output. | Rejected |
| **C. Inline thumbnail drawers in the right inspector** | Render framing/movement thumbnail grids inline inside the prompt inspector pane instead of a modal dialog. | Avoids an overlay, but Studio's right inspector (~350px wide) cannot comfortably display 55 framing thumbs + 24 animated GIFs without cramped micro-thumbnails and excessive vertical scrolling. | Rejected |

---

## 5. Architecture & Data Contract

### 5.1 Single Source of Truth (`web/h3c_camera_catalog.mjs` + `h3_continuity/camera_catalog.py`)

Store the entire catalog in **`web/h3c_camera_catalog.mjs`** using a strict-JSON ES module wrapper:

```js
export default {
  "version": 1,
  "framingTabs": [...],
  "quickFramingIds": [...],
  "angleCrossListIds": [...],
  "compositionSuggestions": [...],
  "framing": [...],
  "movementTabs": [...],
  "quickMovementIds": [...],
  "movements": [...]
};
```

- **Why this format (my call):** It is simultaneously (1) a zero-dependency synchronous ES module compatible with every browser and `node --test`, (2) automatically content-hashed and cache-busted by `tools/module_versions.mjs`, and (3) directly readable in Python with stdlib `json.loads` after stripping the `export default ` prefix and trailing `;`. No build step, no `fetch()`, no import-attribute browser-version edge cases, and zero catalog duplication.
- **Asset URL resolution in JS:** Resolve thumbnails relative to the catalog/picker module via `new URL('./assets/camera-framing/' + preset.asset, import.meta.url).href` and `new URL('./assets/camera-moves/' + move.asset, import.meta.url).href` so assets load identically whether ComfyUI mounts the extension under `/extensions/ComfyUI-H3-Continuity-Studio/...` or any custom folder name.
- **Python loader (`h3_continuity/camera_catalog.py`):** Loads `Path(__file__).resolve().parent.parent / "web" / "h3c_camera_catalog.mjs"` once (cached with `@functools.lru_cache(maxsize=1)`), parses the JSON payload, and exposes three canonical token-scale suggestion tuples (mirrored identically by `web/h3c_prompt_fields.mjs`):
  - `load_camera_catalog() -> dict`
  - `framing_shot_size_suggestions() -> tuple[str, ...]`: the 10 unique canonical `cues.shot_size` strings derived in catalog order (`Extreme wide shot`, `Wide shot`, `Wide environment plate`, `Full shot`, `Medium wide shot`, `Medium shot`, `Medium close-up`, `Close-up`, `Extreme close-up`, `Macro shot (detail insert)`). *(My call: replaces legacy bare `'Wide'`/`'Medium'` rather than keeping near-duplicate aliases alongside `'Wide shot'`/`'Medium shot'`, and aligns with `FRAMING_OPEN_TIERS`.)*
  - `framing_composition_suggestions() -> tuple[str, ...]`: returns the curated `compositionSuggestions` short-token list from the catalog—a strict superset of the 4 legacy terms (`Wide shot`, `Medium shot`, `Close-up`, `Extreme close-up`) plus ~18 concise, screen-FX-safe framing tokens (`Over-the-shoulder (OTS)`, `First-person POV`, `Two-shot`, `Profile face-off`, `Symmetrical center`, `Frame within a frame`, `Leading lines`, `Foreground peek`, `Split depth`, `Reflection surface`, `Backlit silhouette`, `Half-face close-up`, `Eyes-only strip`, `Low three-quarter`, `High three-quarter`, `Dutch tilt`, `Bird's-eye top-down`, `Worm's-eye low`, `Macro detail insert`). *(My call: keeps `field_assist.py`'s `composition` field at `scale="token"` and prevents ~800 words of full descriptive `cues.composition` clauses from bloating `<datalist>` and Story Writer prompts.)*
  - `camera_movement_suggestions() -> tuple[str, ...]`: deduplicated list of normalized `variant.cues.camera_movement` values across all 24 archetypes (~41 canonical terms—a strict superset of all 26 original H3 movements plus the 15 new normalized movements, excluding UI-only direction chip labels like `Orbit Clockwise` or `Mount Rig (SnorriCam)` so `<datalist>`, AI Assist, and Story Writer always emit the exact normalized `Camera movement:` vocabulary the picker writes, leaving direction to `Camera direction:`). *(My call.)*

### 5.2 Framing Catalog (55 Presets — Reused from `shows`)

All 55 `.webp` files are copied verbatim from `d:\development\rambrogi\work\shows\wizard\public\assets\camera-examples\` into `web/assets/camera-framing/<id>.webp` (~2.0 MB total).

**Tabs (5):**
1. `shot-size` — **Shot Size (12):** `size-ews`, `size-ws`, `size-fs`, `size-mws`, `size-ms`, `size-mcu`, `size-cu`, `size-ecu`, `size-eyes-strip`, `size-insert`, `size-ground-insert`, `size-env-only`
2. `angle-roll` — **Angle & Roll (11 + 6 cross-listed from Composition):** `ang-eye`, `ang-birds-eye`, `ang-worms-eye`, `ang-straight-up`, `ang-profile`, `ang-three-quarter`, `ang-behind`, `ang-dutch-low`, `ang-dutch-high`, `ang-upside-down`, `ang-high-2-3` *(cross-listed: `comp-ots`, `comp-ots-low`, `comp-ots-high`, `comp-pov`, `comp-low-3-4`, `comp-high-3-4`)*
3. `lens-perspective` — **Lens / Perspective (9):** `lens-super-wide-14`, `lens-ultra-wide-cu-10`, `lens-fisheye-8`, `lens-fisheye-low-8`, `lens-peephole-5`, `lens-security-12`, `lens-foreshortened-strike`, `lens-long-135`, `lens-tele-cu-200`
4. `camera-height` — **Camera Height (5):** `height-ground`, `height-knee`, `height-hip`, `height-shoulder`, `height-over-head`
5. `composition` — **Composition (18):** `comp-high-3-4`, `comp-low-3-4`, `comp-symmetrical`, `comp-frame-in-frame`, `comp-foreground-peek`, `comp-leading-lines`, `comp-slight-low-cu`, `comp-half-face`, `comp-ots`, `comp-ots-low`, `comp-ots-high`, `comp-pov`, `comp-two-shot`, `comp-faceoff`, `comp-split-depth`, `comp-reflection`, `comp-silhouette`, `comp-enclosure`

**Quick Picks (9, shown at top of `All` when search is empty):** `size-ws`, `size-ms`, `size-mcu`, `size-cu`, `size-insert`, `comp-ots`, `comp-pov`, `ang-worms-eye`, `ang-dutch-low`.

**Framing preset entry schema:**
```json
{
  "id": "comp-ots-low",
  "tab": "composition",
  "label": "Low Over-the-Shoulder",
  "shortCode": "OTS-L",
  "asset": "comp-ots-low.webp",
  "says": "Subordinate look past a looming shoulder onto a dominant figure.",
  "use": "Power-imbalanced dialogue, intimidation beats, and high-stakes confrontations.",
  "cues": {
    "shot_size": "Medium close-up",
    "composition": "Low over-the-shoulder framing with soft foreground shoulder occupying the near frame edge",
    "camera_position": "Low angle looking slightly upward past the foreground shoulder, wide-normal perspective",
    "depth_of_field": "Shallow focus keeping the distant subject crisp while the foreground shoulder falls soft"
  }
}
```

**Framing H3 cue rules:**
- `shot_size` uses the 10 canonical H3 scale terms derived from `framing[*].cues.shot_size`:
  - Tier 0 (wide): `Extreme wide shot`, `Wide shot`, `Wide environment plate`
  - Tier 1 (medium): `Full shot`, `Medium wide shot`, `Medium shot`, `Medium close-up`
  - Tier 2 (tight): `Close-up`, `Extreme close-up`, `Macro shot (detail insert)`
  - *(Validator update: extend `_FRAMING_OPEN_TIERS` in `h3_continuity/h3_prompt_validate.py` and `FRAMING_OPEN_TIERS` in `web/h3c_timeline_model.mjs` in lockstep to recognize `wide environment plate` as Tier 0 and `full shot` as Tier 1 so all 10 canonical shot sizes classify deterministically in continuation checks.)*
- `composition` states the visual framing/arrangement concretely (never empty).
- `camera_position` states concrete height, vertical angle, subject axis, roll (when non-zero), and optical perspective feel (`ultra-wide`, `fisheye`, `wide-angle`, `standard`, `telephoto`) — **never bare `"16mm"` or `"35mm"`** (and name `lens-foreshortened-strike`'s UI label `"Foreshortened Strike Wide"` rather than `"16mm"` so neither UI labels nor emitted cues contain any `SCREEN_FX_PATTERNS` trigger).
- `depth_of_field` is included only on presets where optical depth is defining (macro inserts, tight telephoto close-ups, OTS foreground separation, split-depth, wide deep-focus plates) and omitted (`undefined`) otherwise so neutral presets don't overwrite user DoF choices.
- Applying a Framing preset writes **only** its declared `cues` (`shot_size`, `composition`, `camera_position`, and `depth_of_field` if present). It never modifies `camera_movement`, `camera_direction`, `camera_speed`, `camera_amplitude`, `camera_subject`, or `focus`.

### 5.3 Movement & Creative-Shot Catalog (24 Archetypes + Direction/Variant Chips)

Assets live at `web/assets/camera-moves/<id>.gif` (looping GIFs supplied by the user; UI renders a clean fallback card when a file is missing or fails to load).

**Tabs (4):**
1. `core` — **Core (6)**
2. `tracking-aerial` — **Tracking & Aerial (6)**
3. `arcs-kinetic` — **Arcs & Kinetic (6)**
4. `rigs-optical` — **Rigs, Handheld & Optical (6)**

**Quick Picks (8):** `move-static`, `move-push-pull`, `move-side-track`, `move-arc-180`, `move-vertical-arc`, `move-crane`, `move-fpv`, `move-handheld`.

**Complete 24-Archetype Table:**

| # | `id` (`<id>.gif`) | Tab | Card Label | Direction / Variant Chips (`default` marked `*`) | Written `Camera movement` / `Camera direction` | Optional Rig `Camera position` (overlap-aware) |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `move-static` | Core | Static / Locked-Off | `Static Shot`* | `Static Shot` / *(clears direction)* | — |
| 2 | `move-push-pull` | Core | Push / Pull (Dolly) | `Push In`*, `Pull Out` | `Push In` / `Forward toward subject` · `Pull Out` / `Backward away from subject` | — |
| 3 | `move-zoom` | Core | Zoom / Crash Zoom | `Zoom In`*, `Zoom Out`, `Crash Zoom` | `Zoom In` / `Optically tighter onto subject` · `Zoom Out` / `Optically wider to reveal space` · `Crash Zoom` / `Rapid snap zoom onto focal point` | — |
| 4 | `move-pan` | Core | Pan | `Pan Left`*, `Pan Right` | `Pan Left` / `Horizontal pivot left` · `Pan Right` / `Horizontal pivot right` | — |
| 5 | `move-tilt` | Core | Tilt | `Tilt Up`*, `Tilt Down` | `Tilt Up` / `Vertical pivot upward` · `Tilt Down` / `Vertical pivot downward` | — |
| 6 | `move-pedestal` | Core | Pedestal | `Pedestal Up`*, `Pedestal Down` | `Pedestal Up` / `Straight vertical rise` · `Pedestal Down` / `Straight vertical drop` | — |
| 7 | `move-side-track` | Tracking & Aerial | Side Tracking / Truck | `Side Tracking`*, `Truck Left`, `Truck Right`, `Tracking Shot` | `Side Tracking` / `Lateral parallel tracking alongside moving subject` · `Truck Left` / `Lateral slide left` · `Truck Right` / `Lateral slide right` · `Tracking Shot` / `Matched-speed travel following subject` | — |
| 8 | `move-backward-track` | Tracking & Aerial | Backward Tracking | `Backward Tracking`*, `Follow Tracking` | `Backward Tracking` / `Pulling backward ahead of advancing subject` · `Follow Tracking` / `Gliding forward behind moving subject` | — |
| 9 | `move-crane` | Tracking & Aerial | Crane | `Crane Down`*, `Crane Up` | `Crane Down` / `Sweeping descent from high vantage down toward subject` · `Crane Up` / `Sweeping ascent lifting away from subject to reveal scale` | `Elevated high jib vantage` (on Crane Down) |
| 10 | `move-drone` | Tracking & Aerial | Drone Aerial | `Drone Pull-Up`*, `Drone Flyover`, `Drone Top-Down` | `Drone Aerial` / `High aerial pull-up expanding across the landscape` · `Drone Aerial` / `High forward flyover sweeping across the environment` · `Drone Aerial` / `High top-down aerial glide directly overhead` | `High aerial overhead vantage far above the scene` |
| 11 | `move-fpv` | Tracking & Aerial | FPV Flythrough | `FPV Flythrough`* | `FPV Flythrough` / `Fast banking agile flight weaving through obstacles toward the subject` | `Low agile flying vantage weaving through architectural space` |
| 12 | `move-low-chase` | Tracking & Aerial | Low-Angle Chase | `Low-Angle Chase`* | `Low-Angle Chase` / `Low aggressive chase sweeping tightly past and around the moving subject` | `Low road-skimming vantage angled upward alongside subject` |
| 13 | `move-arc-180` | Arcs & Kinetic | 180° Arc Shot | `180° Arc`*, `Arc Left`, `Arc Right` | `180° Arc` / `Semicircular 180-degree sweep curving around the subject` · `Arc Shot` / `Curved arc circling left around the subject` · `Arc Shot` / `Curved arc circling right around the subject` | — |
| 14 | `move-orbit-360` | Arcs & Kinetic | 360° Orbit | `Orbit Clockwise`*, `Orbit Counterclockwise` | `Orbit` / `Full 360-degree clockwise rotation circling the subject` · `Orbit` / `Full 360-degree counterclockwise rotation circling the subject` | — |
| 15 | `move-vertical-arc` | Arcs & Kinetic | Vertical Arc | `Vertical Arc Down`*, `Vertical Arc Up` | `Vertical Arc` / `Vertical overhead arc curving from top-down down to eye-level in front of subject` · `Vertical Arc` / `Vertical arc rising from eye-level up to top-down overhead` | `Starting straight overhead before arcing to eye level` *(for Down)* |
| 16 | `move-pendulum` | Arcs & Kinetic | Pendulum Swing | `Pendulum Swing`* | `Pendulum Swing` / `Sweeping pendulum arc swinging down and across in front of the subject` | — |
| 17 | `move-dive-swoop` | Arcs & Kinetic | Dive / Swoop | `Swoop`*, `Dive` | `Swoop` / `Curving aerial swoop descending past and sweeping upward` · `Dive` / `Steep downward plunge toward the subject below` | `High elevated vantage plunging downward` |
| 18 | `move-whip-pan` | Arcs & Kinetic | Whip-Pan | `Whip-pan Left`*, `Whip-pan Right` | `Whip-pan` / `Rapid blurred horizontal whip-pan left` · `Whip-pan` / `Rapid blurred horizontal whip-pan right` | — |
| 19 | `move-handheld` | Rigs, Handheld & Optical | Handheld / Shake | `Handheld`*, `Shake Slightly`, `Shake Strongly` | `Handheld` / `Organic shoulder-mounted handheld drift` · `Shake Slightly` / `Subtle handheld micro-tremor` · `Shake Strongly` / `Intense impact camera jolt and vibration` | — |
| 20 | `move-roll` | Rigs, Handheld & Optical | Dutch / Barrel Roll | `Roll Clockwise`*, `Roll Counterclockwise`, `Barrel roll` | `Roll Clockwise` / `Tilting Dutch roll rotating clockwise around the lens axis` · `Roll Counterclockwise` / `Tilting Dutch roll rotating counterclockwise around the lens axis` · `Barrel roll` / `Continuous 360-degree barrel roll along the lens axis` | — |
| 21 | `move-pov` | Rigs, Handheld & Optical | First-Person / Rider POV | `POV`*, `Rider / Action POV` | `POV` / `First-person subjective movement matching the viewer's head and stride` · `POV` / `Forward-driving first-person action POV looking past hands or controls` | `First-person eye-level subjective vantage` |
| 22 | `move-selfie` | Rigs, Handheld & Optical | Selfie Handheld | `Selfie Handheld`* | `Selfie Handheld` / `Arm's-length reverse-angle handheld tracking with the moving subject` | `Arm's-length front-facing handheld vantage held by the subject` |
| 23 | `move-mount-rig` | Rigs, Handheld & Optical | Mount Rig / SnorriCam | `Mount Rig (SnorriCam)`* | `Mount Rig` / `Locked-off rig fixed to the subject or vehicle while the background rushes past` | `Camera mounted directly onto the subject or vehicle rig, locked relative to the subject` |
| 24 | `move-dolly-zoom` | Rigs, Handheld & Optical | Dolly Zoom (Vertigo) | `Dolly Zoom In`*, `Dolly Zoom Out` | `Dolly Zoom` / `Physical pull-back while optically zooming in, warping background depth as subject holds scale` · `Dolly Zoom` / `Physical push-in while optically zooming out, expanding background perspective` | — |

*Verification note:* Every one of the original 26 H3 `camera_movement` strings (`Zoom In`, `Zoom Out`, `Push In`, `Pull Out`, `Pan Left`, `Pan Right`, `Truck Left`, `Truck Right`, `Tilt Up`, `Tilt Down`, `Pedestal Up`, `Pedestal Down`, `Arc Shot`, `Tracking Shot`, `Static Shot`, `Shake Slightly`, `Shake Strongly`, `POV`, `Roll Clockwise`, `Roll Counterclockwise`, `Orbit`, `Swoop`, `Whip-pan`, `Dive`, `Barrel roll`, `Handheld`) is directly represented in the variants above and preserved in `camera_movement_suggestions()`.

---

## 6. UI & Interaction Flow

### 6.1 Entry Points in `web/h3c_prompt_form.mjs`
1. **Main `Shots` tab (each `Shot N` card):** Add a compact **Camera** bar inside `shotDetails()` (above `Dialogue` / below `Style`) showing:
   - Current shot framing + movement summary badges (derived from existing `Shot size` / `Composition` and `Camera movement` cues on that shot, or muted `"No camera cues"` when empty).
   - A compact **`Pick camera`** button (aria-label: `Pick camera for Shot N`). Applying from here sets `pinAdvanced: true` so the clip stays in Advanced mode and the written cues are immediately visible under `Advanced → Camera`.
2. **`Advanced → Camera` tab (each `Shot N` section):**
   - Add a compact **`Visual picker`** button in the `Shot N` camera header row, plus lightweight inline **`Browse framing`** / **`Browse moves`** action buttons in the label rows of `Composition` (opens modal on **Framing** tab) and `Camera movement` (opens modal on **Movement & Shots** tab).
   - Existing text inputs, `<datalist>` suggestions, AI Field Assist buttons, and every existing `aria-label` (`Shot N Composition`, `Shot N Shot size`, `Shot N Camera movement`, etc.) remain unchanged.
3. **Read-only mode:** When `editor.readOnly?.length` is truthy, picker triggers are disabled/hidden and the modal cannot mutate the prompt.

### 6.2 Unified Modal (`web/h3c_camera_picker.mjs`)
- **Structure:** Centered overlay dialog (`role="dialog"`, `aria-modal="true"`, `aria-label="Camera picker — Shot N"`) styled to match Studio's dark palette (`#161920` surface, `#293545` active accent, `#809fcc` / `#5b8fe8` focus/selection borders).
- **Top bar:**
  - Two primary mode tabs: **`Framing (55)`** and **`Movement & Shots (24)`** — switching tabs preserves any pending selection on the other tab so a user can pick both Framing AND Movement in one visit.
  - Search input (`Search framing or moves…`), filtering across `label`, `shortCode`, `id`, variant labels, `says`, and `use` within the active mode.
  - Close button (`×`) and `Escape` key handler.
- **Category pills + Quick Picks:**
  - Horizontal pill bar (`All` + mode's tabs).
  - When on `All` with an empty search query, display a compact **Quick Picks** strip above the full grid.
- **Card grid:**
  - 3–4 columns responsive grid, `aspect-ratio: 3 / 2` media box (`object-fit: cover`, `loading="lazy"`).
  - Framing cards show `<img src="...camera-framing/<id>.webp">` + short code badge + label.
  - Movement cards show `<img src="...camera-moves/<id>.gif">` + short code / variant count badge + label. If the `.gif` fails to load (`onerror`), replace the image smoothly with a clean built-in fallback card (subtle dark slate frame with an SVG camera-motion glyph + archetype label + `"GIF pending"` badge) so zero broken-image icons ever appear.
  - Clicking a card selects it (updating the variant chips and live cue preview footer); **double-clicking** a card selects and immediately applies + closes.
- **Bottom Preview & Apply Bar:**
  - Shows selected Framing and/or Movement summary pills (with individual clear `×` on each pending selection), plus **Direction / Variant chips** when the selected movement has >1 variant.
  - **Overlap checkbox** (shown only when the selected movement defines a rig `camera_position` AND the shot already has a non-empty `Camera position` or a Framing preset is also selected in the same modal visit): `"Also update Camera position for rig"` — **checked by default** when `Camera position` is currently empty and no Framing preset is being applied simultaneously; **unchecked by default** when a Framing preset or existing `Camera position` is already present.
  - **Live cue preview:** Compact collapsible `<details>` summary line (`Writes N H3 cues: Shot size · Composition · …` with `Inspect cues` toggle) expanding to show the exact H3 cue lines that will be written—keeping maximum vertical room for the visual thumbnail grid while allowing full inspection before applying.
  - **`Apply`** primary button (also triggered by `Enter` when not focused in a button) commits all pending cues in **one atomic `applyBlockFields` call** (single undo step, honors draft/conflict guards, pins Advanced), then closes the modal.

### 6.3 Prompt Write Mechanics (Atomic Undo & Conflict Safety)
- Reuse `PromptFormPanel.applyBlockFields(descriptors, proposalsMap, { pinAdvanced: true })` (`web/h3c_prompt_form.mjs`).
- Build cue descriptors only for the keys actually being written (never wiping sibling fields that were not part of the selected preset, except clearing `camera_direction` when explicitly switching to `Static Shot`).
- If `editor.video().prompt` changed since the modal opened, `applyBlockFields` returns `{ ok: false, error }` which renders inline in the modal footer without corrupting prompt state.
- If the clip has unsaved drafts (`!this.canLeave()`), surface the existing draft warning rather than opening the picker over conflicting edits.

---

## 7. Backend, AI Assist, Validator & Docs Parity

1. **`web/h3c_prompt_fields.mjs`:** Import `CAMERA_CATALOG` from `./h3c_camera_catalog.mjs` and derive the `suggestions` arrays for `composition` (from `compositionSuggestions`), `shot_size` (the 10 unique `cues.shot_size` values), and `camera_movement` (the ~41 unique normalized `variant.cues.camera_movement` values), matching `h3_continuity/camera_catalog.py` verbatim.
2. **`h3_continuity/camera_catalog.py`:** Stdlib parser loading `web/h3c_camera_catalog.mjs` and exporting the three canonical suggestion tuples.
3. **`h3_continuity/field_assist.py`:** Replace hardcoded `composition`, `shot_size`, and `camera_movement` suggestion tuples in `FIELD_INSTRUCTIONS` with tuples from `camera_catalog.py`. Keep `FIELD_INSTRUCTIONS` count at 48, keep `composition`/`shot_size`/`camera_movement` at `scale="token"`, and keep all field keys/labels unchanged.
4. **`h3_continuity/story_writer.py`:** Update `ADVANCED_PROMPT_INSTRUCTIONS` item 5 (`Camera chain`) to surface the expanded canonical `shot_size`, `composition`, and `camera_movement` vocabularies from `camera_catalog.py` (and update the inline example at line 3247 from `"Medium"` to `"Medium shot"`), while keeping the concrete-mechanics rule (`Never write vague "dynamic camera" or "cinematic camera"`).
5. **Continuation validator parity (`h3_continuity/h3_prompt_validate.py` + `web/h3c_timeline_model.mjs`):** Extend `_FRAMING_OPEN_TIERS` / `FRAMING_OPEN_TIERS` in both Python and JS in lockstep to classify `wide environment plate` (Tier 0) and `full shot` (Tier 1) so all 10 canonical `shot_size` values resolve deterministically.
6. **Docs & Skills (`AGENTS.md` / `h3-mcp-parity`):**
   - No new HTTP routes or ComfyUI nodes → `h3_continuity/agent_api/coverage.json` route/node parity stays green.
   - Update `guide/` (clip prompt editing documentation) to document the visual Framing & Movement camera picker.
   - Check `skills/h3-continuity-editing/SKILL.md` and `skills/h3-continuity-story/SKILL.md`; update if they list camera framing/movement terms.
   - Run `node tools/module_versions.mjs --write` and verify `--check` reports 0 stale tags.

---

## 8. Verification Plan

1. **Catalog integrity & cross-language parity tests (JS + Python):**
   - Every framing preset (`55`) has unique `id`, valid `tab`, non-empty `shot_size` / `composition` / `camera_position`, and existing `.webp` file on disk in `web/assets/camera-framing/`.
   - Every movement archetype (`24`) has unique `id`, valid `tab`, >=1 variant, valid `defaultVariant`, and valid `cues`.
   - Every one of the original 26 H3 `camera_movement` strings is preserved in `camera_movement_suggestions()`.
   - Zero `lint_screen_fx` warnings across all 55 framing presets and all 24 movement archetypes × every variant!
   - Exact equality between JS (`web/h3c_prompt_fields.mjs`) and Python (`h3_continuity/field_assist.py`) suggestion lists for `composition`, `shot_size`, and `camera_movement`.
2. **Modal & PromptForm DOM unit tests (`tests/web/camera_picker.test.mjs`, `tests/web/prompt_form.test.mjs`):**
   - Opening from Shot card and from `Advanced → Camera`; searching; tab switching; picking Framing only, Movement + direction chip only, and both together in one modal session.
   - Atomic single-undo commit via `applyBlockFields`, auto-pinning `Advanced`.
   - Rig `Camera position` overlap rule (auto-fills when empty; unchecked/preserved when existing framing is present unless toggled on).
   - Switching to `Static Shot` clears stale `Camera direction`.
   - Missing `.gif` triggers fallback tile cleanly with no thrown errors; read-only mode blocks writes.
3. **Full repository gates:**
   - `node tools/module_versions.mjs --check`
   - `node tests/run.mjs`
   - `python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v`
   - `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`
   - `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site`

---

## 9. Decisions Made vs. Left to Builder

**Decided:**
- Approach A (shared catalog + unified modal + Python AI sync).
- 55 static `.webp` framing presets copied from `shows` + 24 movement/creative-shot archetypes with direction/variant chips and `.gif` previews.
- Multi-cue H3 prompt population with non-destructive rig-position overlap toggle.
- No Google Flow prompt docs or generation scripts committed in the repository.
- Entry points on both `Shot N` card and `Advanced → Camera`.
- Single strict-JSON ES module (`web/h3c_camera_catalog.mjs`) read by both JS and Python (my call — keeps `module_versions.mjs` hashing and sync Node/browser imports intact).
- Curated short-token `compositionSuggestions` (~22 tokens, strict superset of the 4 legacy terms) instead of dumping 55 long `cues.composition` clauses into `<datalist>`/AI prompts (my call — preserves `field_assist.py`'s `scale="token"` contract and compact prompt budgets).
- Normalized-only `camera_movement_suggestions()` (~41 unique `variant.cues.camera_movement` values, excluding UI direction-chip display labels) so AI Assist and Story Writer stay aligned with the picker's `Camera movement` vs `Camera direction` split (my call).
- Canonical 10-term `framing_shot_size_suggestions()` replacing bare `'Wide'`/`'Medium'` with `'Wide shot'`/`'Medium shot'` + lockstep `FRAMING_OPEN_TIERS` coverage for `wide environment plate` (Tier 0) and `full shot` (Tier 1) (my call — removes near-duplicate aliases and matches the continuation validator).
- Skip per-preset character-target sub-forms in v1 (my call — H3 already has `Camera subject` and `Focus`).
- Keep `h3_prompt_schema.py` / `h3_prompt_compile.py` 20-value strict JSON enum unchanged (my call — preserves saved Story snapshot compatibility).

**Left to the Builder:**
- Exact CSS layout rules, spacing, responsive grid breakpoints, and fallback SVG icon markup inside `web/h3c_camera_picker.mjs`.
- Exact modal focus-restoration and arrow-key navigation details inside `web/h3c_camera_picker.mjs`.
- Exact prose wording of the 55 framing `cues` entries (subject to the mandatory `lint_screen_fx` 0-warning and `FRAMING_OPEN_TIERS` test gates).
- Exact placement of the `guide/` user-guide paragraph documenting the visual picker.
