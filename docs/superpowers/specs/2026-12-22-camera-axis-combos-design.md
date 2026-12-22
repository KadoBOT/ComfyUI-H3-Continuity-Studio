# Physical Axis Camera Categorization & 2-Axis Camera Movement Combiner — Design Spec

- **Date:** 2026-12-22
- **Branch / Worktree:** `feat/camera-axis-combos` (`.worktrees/feat-camera-axis-combos`, stacked on `feat/structured-prompt-json` @ `d421de8`)
- **Stack:** `main` ← PR #157 (`feat/visual-camera-picker`) ← PR #160 (`feat/join-bridges`) ← PR #161 (`feat/structured-prompt-json`) ← **`feat/camera-axis-combos`**
- **Selected Approach:** Approach 1 — Physical Axis Categorization + 2-Axis Camera Movement Combiner + 6 New Google Flow Movement Cards (30 total) + 3 Free Variants + 12 Named Classic & Weird Combo Recipes (enabled in both Clip Shots and Join Bridges)
- **Status:** Design spec ready for review (no product code or commits yet)

---

## 1. Intent & Why

H3 Continuity Studio's Visual Camera Picker (`web/h3c_camera_picker.mjs`) currently exposes 24 single camera movement cards split across four informal tabs (`Core`, `Tracking & Aerial`, `Arcs & Kinetic`, `Rigs & Optical`) and lets the user stage **at most one** movement per shot or Join Bridge.

Real cinematography—and MiniMax-H3's strongest camera control—frequently combines **two orthogonal physical camera axes** in a single shot or cut transition:
- Orbiting while craning upward (**Rising Spiral**)
- Pulling back while panning left (**Pull-Pan Reveal**)
- Pushing in while tilting up (**Hero Push-Tilt**)
- Flying an FPV weave with a continuous barrel roll (**Acrobatic FPV**)
- Running a low-angle chase with subtle handheld tremor (**Gritty Chase**)
- Executing a Dolly Zoom while slowly rolling the horizon (**Psychedelic Vertigo**)

Today, authors must either drop out of the Visual Camera Picker and hand-author compound phrases in raw fields (breaking `movement_id`/`variant_id` recall and bridge validation) or settle for single-axis moves. Meanwhile, six high-value cinematic movement archetypes (**Low Ground Skim**, **Push Past / Through**, **Lateral Wipe Reveal**, **S-Curve Glide**, **Bullet Time Arc**, **Counter-Motion Pass**) and three zero-asset directional variants (**Snap Zoom**, **Reverse Orbit**, **0.5x Wide Selfie**) are missing from the catalog.

By reorganizing movements around **physical camera axes**, enforcing a clean **hard 2-axis combiner** with live incompatibility dimming and plain-English reasons, and compiling compound moves deterministically across Python, JS, Join Bridges, Story Writer, Field Assist, and MCP, authors get expressive multi-axis camera choreography without ever producing physically contradictory prompts.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
1. **Physical Axis Model (`10` tokens):** Tag every movement archetype in `web/h3c_camera_catalog.mjs` with its exact physical degrees of freedom (`lock`, `z_depth`, `x_lateral`, `y_vertical`, `yaw`, `pitch`, `roll`, `zoom`, `feel`, `rig_attached`) and reorganize `movementTabs` into 5 axis-oriented tabs.
2. **30-Move Catalog + 3 Free Variants:** Preserve all 24 existing movement IDs verbatim, add 6 new Google Flow movement cards (`move-ground-skim`, `move-push-past`, `move-lateral-reveal`, `move-s-curve`, `move-bullet-time`, `move-counter-motion`), and add 3 free variants (`snap-zoom`, `reverse-orbit`, `selfie-05x`) on existing cards (`53` unique `camera_movement` strings total, up from `41`).
3. **Pure 2-Axis Combiner & 12 Recipes:** Define a pure, deterministic `canCombineMovements(moveA, moveB)` rule set with 4–6 word plain-English rejection reasons, plus `12` curated classic & weird 2-axis `comboRecipes[]`.
4. **Backward-Compatible Schema:** Add 4 optional secondary camera fields (`secondary_movement_id`, `secondary_variant_id`, `secondary_movement`, `secondary_direction`) to `prompt_spec` v1 `shots[].camera_chain` and `timeline.bridges[].camera` with zero breaking changes to existing timelines, Dioramas 3–5, or MCP callers.
5. **Deterministic Cross-Runtime Compound Compiler & Linter:** Mirror compound prose compilation (`CAMERA_VERB_MAP` + `CAMERA_PARTICIPLE_MAP`, `54` keys each) and non-blocking `camera_axis_clash` linting byte-for-byte between `h3_continuity/prompt_spec.py` and `web/h3c_prompt_spec.mjs`, plus compound bridge clauses in `h3_continuity/bridges.py`.
6. **Unified Picker UX for Both Clip Shots & Join Bridges:** Deliver a crisp 2-slot movement combiner + recipes strip + live incompatible-card dimming + independent variant chips + lossless reopen recall in `CameraPickerModal`, wired into both `PromptFormPanel` and `BridgePanel`.
7. **Full MCP, Docs & Skill Pack Parity:** Update `mcp_adapter/src/h3c_mcp/tools/timeline.py`, `h3_continuity/timeline_api/contracts.py`, `docs/MCP.md`, `guide/build/prompts.md`, `guide/continuity/joins-and-bridges.md`, and `skills/h3-continuity-{joins,story,editing}/SKILL.md`.

### Non-Goals
- **No 3+ axis combining.** Strictly capped at **2 movements** (Primary + optional Secondary). Three-axis combinations degrade MiniMax-H3 adherence and clutter the picker UI.
- **No new HTTP routes or ComfyUI nodes.** All persistence flows through existing project/timeline save and `POST /h3c/prompts/convert` routes; `coverage.json` routes and nodes remain unchanged.
- **No `prompt_spec.version` bump and no new `requires` token.** Existing `"structured-prompts-1"` and `"join-bridges-1"` cover all new optional fields cleanly.
- **No separate speed/amplitude sliders per axis.** Both moves share the shot/bridge's `speed` and `amplitude` controls to keep MiniMax-H3 cadence unified and the UI compact.
- **No legacy raw-prompt secondary cue prefix.** Raw-only (unconverted) clips keep single-move `Camera movement:` behavior; 2-axis combining is available on all `prompt_spec` v1 clips and all Join Bridges.

### Anti-Goals
- Never allow `h3_continuity/prompt_spec.py` to import `camera_catalog` or any third-party package (the AST test asserts `imported == {"copy", "re"}`).
- Never import `h3_continuity`, ComfyUI, `torch`, `folder_paths`, or `av` inside `mcp_adapter/`.
- Never emit CFG=1 screen-FX trigger words (`vignette`, `grain`, `crackle`, `35mm`, `16mm`, `anamorphic`, `vintage`, `analog`, `scratches`, `light leak`, `lens flare`, `letterbox`, `VHS`, `CRT`, `flicker`, `overlay`) or vague phrases (`dynamic camera`, `cinematic camera`) anywhere in catalog labels, descriptions, cues, or recipes.
- Never commit Google Flow prompt sheets, prompt engineering docs, or placeholder synthetic GIFs into the repository—all 6 new GIFs must come strictly from the user's Google Flow project.
- Never allow any `skills/h3-continuity-*/SKILL.md` to exceed `12,500` bytes.

---

## 3. Approaches Considered

| Approach | Summary | Pros | Cons / Why Rejected or Chosen |
|---|---|---|---|
| **Approach 1 (Chosen):** Physical Axis Categorization + 2-Axis Combiner + 6 New Cards (30) + 3 Free Variants + 12 Recipes | Organize 30 movements by physical axes (`10` axis tokens), add explicit `secondary_*` fields to `camera_chain` & `bridges[].camera`, live incompatibility dimming in picker, deterministic compound compiler + `camera_axis_clash` lint + 12 one-click recipes in both Shots & Bridges. | Clean physical mental model; lossless reopen recall of both moves; zero ambiguity in Python/JS/MCP; works identically for Shots and Bridges; 100% backward compatible with all 24 existing IDs. | Moderate cross-layer touchpoints (catalog, compiler, picker, form, bridges, MCP, docs), all cleanly bounded and testable. |
| **Approach 2:** Flat Multi-Select Array (`movements: [...]`) with Free-Form Stacking | Replace singular `movement` with an unbounded `movements[]` array on shots and bridges. | Theoretically supports N moves with per-move speed/amplitude. | Breaking schema change for `prompt_spec` v1, `bridges[].camera`, and MCP callers; unbounded N-axis stacks confuse MiniMax-H3 and bloat the picker footer. Rejected. |
| **Approach 3:** Bake Every Combo as Standalone Static Catalog Cards (`60+` GIFs) | Keep single-move picker and add pre-baked cards (`Rising Spiral`, `Pull-Pan`, etc.) without a combiner engine. | Zero schema changes. | Combinatorial explosion of GIF assets; still cannot pair arbitrary valid axes (e.g. `Lateral Reveal + Tilt Up` or `Ground Skim + Handheld`); bloats grid navigation. Rejected. |

---

## 4. Hard Constraints & Invariants

1. **Hard 2-axis cap:** Exactly `0`, `1`, or `2` movements (`movement_*` + optional `secondary_movement_*`). No 3rd slot anywhere in schema, UI, or MCP.
2. **AST stdlib-only guard (`h3_continuity/prompt_spec.py`):** Must continue importing **only** `copy` and `re`. Embed the compact `MOVEMENT_AXES` (30 entries) and `MOVEMENT_NAME_TO_ID` lookup tables directly as pure literals in both `h3_continuity/prompt_spec.py` and `web/h3c_prompt_spec.mjs`, and assert exact equality against `web/h3c_camera_catalog.mjs` in both `tests/python/test_prompt_spec.py` and `tests/js/prompt_spec.test.mjs`.
3. **100% backward compatibility:**
   - Every one of the existing 24 `movement_id` values (`move-static` .. `move-dolly-zoom`), every existing `variant_id`, and every one of the 26 `LEGACY_MOVEMENTS` strings stays intact.
   - All existing `prompt_spec` v1 JSONs (including Dioramas 3–5) and all existing single-move golden fixtures compile **byte-for-byte identically**.
   - Single-move `bridges[].camera` objects produce identical `bridges.compile_bridge_prompt()` text and identical `bridges.layout()` cache digests.
4. **Zero new HTTP routes / zero new ComfyUI nodes:** `h3_continuity/agent_api/coverage.json` routes and nodes remain untouched (only optional `features` description refresh if appropriate).
5. **MCP adapter isolation:** `mcp_adapter/` must not import `h3_continuity`. Embed the compact `MOVEMENT_AXES` + `can_combine_movements` check directly inside `mcp_adapter/src/h3c_mcp/tools/timeline.py` (parity-tested against `web/h3c_camera_catalog.mjs`).
6. **Google Flow GIF assets only:** The 6 new GIFs (`web/assets/camera-moves/move-{ground-skim,push-past,lateral-reveal,s-curve,bullet-time,counter-motion}.gif`) come strictly from the user's Google Flow project; zero Flow prompt docs live in the repo.
7. **Shipped skill pack byte cap:** Every `skills/h3-continuity-*/SKILL.md` stays `<= 12,500` bytes (verified by `tests/test_skill_pack.py`). Current sizes give `> 1,300` bytes headroom on `joins` (`11,092` B), `editing` (`11,129` B), and `story` (`11,154` B).

---

## 5. Physical Axis Model & 30-Move Catalog

### 5.1 Exact 10 Axis Tokens

Every movement archetype in `web/h3c_camera_catalog.mjs` carries an explicit non-empty `axes: string[]` array drawn strictly from these 10 canonical tokens:

| Token | Category | Physical Meaning |
|---|---|---|
| `lock` | Lock | Stationary locked-off camera; mutually exclusive with every other movement. |
| `z_depth` | Translation (Z) | Physical forward / backward travel along the sightline (radial distance to subject). |
| `x_lateral` | Translation (X) | Physical sideways slide, lateral tracking, or horizontal tangential travel around a subject. |
| `y_vertical` | Translation (Y) | Physical elevation change (rise / drop / vertical jib / aerial height). |
| `yaw` | Rotation (Yaw) | Horizontal swivel left / right on the camera head (including orbit/arc azimuth aim). |
| `pitch` | Rotation (Pitch) | Vertical tilt up / down on the camera head. |
| `roll` | Rotation (Roll) | Rotation around the optical lens axis (Dutch tilt / barrel roll). |
| `zoom` | Optical | Focal-length change (optical zoom / crash / snap / dolly-zoom compensation). |
| `feel` | Feel / Texture | Unstabilized handheld micro-drift or impact shake; stacks cleanly over moving rigs without claiming a spatial axis. |
| `rig_attached` | Body / Vehicle Rig | Camera physically held by or bolted to the subject/vehicle (POV, Selfie, SnorriCam); blocks independent spatial flight (`z_depth`, `x_lateral`, `y_vertical`) and a second attached rig, while permitting head rotation (`yaw`, `pitch`, `roll`), `zoom`, and (unless already `feel`) `feel`. |

### 5.2 Axis-Oriented `movementTabs` (5 Tabs)

Reorganize `movementTabs` from 4 informal buckets into **5 physical-axis tabs** (matching the 5 `framingTabs` pills so the toolbar stays compact and balanced):

```json
"movementTabs": [
  { "id": "linear",          "label": "Push & Track" },
  { "id": "vertical-aerial", "label": "Rise & Aerial" },
  { "id": "arcs-paths",      "label": "Arcs & Paths" },
  { "id": "head-rotation",   "label": "Pan, Tilt & Roll" },
  { "id": "optical-rigs",    "label": "Optical, Feel & Rigs" }
]
```

> Verified via repo grep: zero existing code or tests hardcode the old tab IDs (`core`, `tracking-aerial`, `arcs-kinetic`, `rigs-optical`); `h3c_camera_picker.mjs` and `camera_catalog.test.mjs` read `CAMERA_CATALOG.movementTabs` dynamically.

### 5.3 Complete 30-Movement Catalog & Axis Assignments

All 24 original IDs stay verbatim; the 6 new Google Flow cards are marked **[NEW]** and the 3 free new variants on existing cards are marked **[NEW VARIANT]**.

| # | Movement ID | Tab | Code | Label | Asset | `axes` | Variants (`id`: `camera_movement`) |
|---|---|---|---|---|---|---|---|
| 1 | `move-static` | `linear` | `LOCK` | Static / Locked-Off | `move-static.gif` | `["lock"]` | `static`: `Static Shot` |
| 2 | `move-push-pull` | `linear` | `DOLLY` | Push / Pull (Dolly) | `move-push-pull.gif` | `["z_depth"]` | `push-in`: `Push In`, `pull-out`: `Pull Out` |
| 3 | `move-backward-track` | `linear` | `LEAD` | Backward Tracking | `move-backward-track.gif` | `["z_depth"]` | `back-track`: `Backward Tracking`, `follow-track`: `Follow Tracking` |
| 4 | `move-ground-skim` **[NEW]** | `linear` | `SKIM` | Low Ground Skim | `move-ground-skim.gif` | `["z_depth"]` | `skim-forward`: `Ground Skim Forward`, `skim-back`: `Ground Skim Backward` |
| 5 | `move-push-past` **[NEW]** | `linear` | `PAST` | Push Past / Through | `move-push-past.gif` | `["z_depth"]` | `push-past`: `Push Past`, `push-through`: `Push Through` |
| 6 | `move-side-track` | `linear` | `SIDE` | Side Tracking / Truck | `move-side-track.gif` | `["x_lateral"]` | `side-track`: `Side Tracking`, `truck-left`: `Truck Left`, `truck-right`: `Truck Right`, `tracking`: `Tracking Shot` |
| 7 | `move-lateral-reveal` **[NEW]** | `linear` | `REVEAL` | Lateral Wipe Reveal | `move-lateral-reveal.gif` | `["x_lateral"]` | `reveal-left`: `Lateral Reveal Left`, `reveal-right`: `Lateral Reveal Right` |
| 8 | `move-counter-motion` **[NEW]** | `linear` | `CNTR` | Counter-Motion Pass | `move-counter-motion.gif` | `["x_lateral", "z_depth"]` | `counter-pass`: `Counter-Motion`, `counter-retreat`: `Counter-Motion` |
| 9 | `move-pedestal` | `vertical-aerial` | `PED` | Pedestal | `move-pedestal.gif` | `["y_vertical"]` | `ped-up`: `Pedestal Up`, `ped-down`: `Pedestal Down` |
| 10 | `move-crane` | `vertical-aerial` | `CRANE` | Crane | `move-crane.gif` | `["y_vertical"]` | `crane-down`: `Crane Down`, `crane-up`: `Crane Up` |
| 11 | `move-vertical-arc` | `vertical-aerial` | `V-ARC` | Vertical Arc | `move-vertical-arc.gif` | `["y_vertical", "pitch"]` | `varc-down`: `Vertical Arc`, `varc-up`: `Vertical Arc` |
| 12 | `move-dive-swoop` | `vertical-aerial` | `SWOOP` | Dive / Swoop | `move-dive-swoop.gif` | `["y_vertical", "z_depth"]` | `swoop`: `Swoop`, `dive`: `Dive` |
| 13 | `move-drone` | `vertical-aerial` | `DRONE` | Drone Aerial | `move-drone.gif` | `["x_lateral", "y_vertical", "z_depth"]` | `drone-pull`: `Drone Aerial`, `drone-fly`: `Drone Aerial`, `drone-top`: `Drone Aerial` |
| 14 | `move-fpv` | `vertical-aerial` | `FPV` | FPV Flythrough | `move-fpv.gif` | `["x_lateral", "y_vertical", "z_depth"]` | `fpv`: `FPV Flythrough` |
| 15 | `move-arc-180` | `arcs-paths` | `180°` | 180° Arc Shot | `move-arc-180.gif` | `["x_lateral", "yaw"]` | `arc-180`: `180° Arc`, `arc-left`: `Arc Shot`, `arc-right`: `Arc Shot` |
| 16 | `move-orbit-360` | `arcs-paths` | `360°` | 360° Orbit | `move-orbit-360.gif` | `["x_lateral", "yaw"]` | `orbit-cw`: `Orbit`, `orbit-ccw`: `Orbit`, `reverse-orbit` **[NEW VARIANT]**: `Reverse Orbit` |
| 17 | `move-bullet-time` **[NEW]** | `arcs-paths` | `BULLET` | Bullet Time Arc | `move-bullet-time.gif` | `["x_lateral", "yaw"]` | `bullet-left`: `Bullet Time`, `bullet-right`: `Bullet Time` |
| 18 | `move-s-curve` **[NEW]** | `arcs-paths` | `SCURV` | S-Curve Glide | `move-s-curve.gif` | `["x_lateral", "z_depth"]` | `s-curve-in`: `S-Curve Glide`, `s-curve-out`: `S-Curve Glide` |
| 19 | `move-pendulum` | `arcs-paths` | `SWING` | Pendulum Swing | `move-pendulum.gif` | `["x_lateral", "y_vertical"]` | `pendulum`: `Pendulum Swing` |
| 20 | `move-low-chase` | `arcs-paths` | `CHASE` | Low-Angle Chase | `move-low-chase.gif` | `["x_lateral", "z_depth"]` | `low-chase`: `Low-Angle Chase` |
| 21 | `move-pan` | `head-rotation` | `PAN` | Pan | `move-pan.gif` | `["yaw"]` | `pan-left`: `Pan Left`, `pan-right`: `Pan Right` |
| 22 | `move-whip-pan` | `head-rotation` | `WHIP` | Whip-Pan | `move-whip-pan.gif` | `["yaw"]` | `whip-left`: `Whip-pan`, `whip-right`: `Whip-pan` |
| 23 | `move-tilt` | `head-rotation` | `TILT` | Tilt | `move-tilt.gif` | `["pitch"]` | `tilt-up`: `Tilt Up`, `tilt-down`: `Tilt Down` |
| 24 | `move-roll` | `head-rotation` | `ROLL` | Dutch / Barrel Roll | `move-roll.gif` | `["roll"]` | `roll-cw`: `Roll Clockwise`, `roll-ccw`: `Roll Counterclockwise`, `barrel`: `Barrel roll` |
| 25 | `move-zoom` | `optical-rigs` | `ZOOM` | Zoom / Crash Zoom | `move-zoom.gif` | `["zoom"]` | `zoom-in`: `Zoom In`, `zoom-out`: `Zoom Out`, `crash-zoom`: `Crash Zoom`, `snap-zoom` **[NEW VARIANT]**: `Snap Zoom` |
| 26 | `move-dolly-zoom` | `optical-rigs` | `Z-VERT` | Dolly Zoom (Vertigo) | `move-dolly-zoom.gif` | `["z_depth", "zoom"]` | `dz-in`: `Dolly Zoom`, `dz-out`: `Dolly Zoom` |
| 27 | `move-handheld` | `optical-rigs` | `HAND` | Handheld / Shake | `move-handheld.gif` | `["feel"]` | `handheld`: `Handheld`, `shake-slight`: `Shake Slightly`, `shake-strong`: `Shake Strongly` |
| 28 | `move-pov` | `optical-rigs` | `POV` | First-Person / Rider POV | `move-pov.gif` | `["rig_attached"]` | `pov`: `POV`, `rider-pov`: `POV` |
| 29 | `move-selfie` | `optical-rigs` | `SELF` | Selfie Handheld | `move-selfie.gif` | `["rig_attached", "feel"]` | `selfie`: `Selfie Handheld`, `selfie-05x` **[NEW VARIANT]**: `Wide Selfie Handheld` |
| 30 | `move-mount-rig` | `optical-rigs` | `RIG` | Mount Rig / SnorriCam | `move-mount-rig.gif` | `["rig_attached"]` | `mount`: `Mount Rig` |

**Exact Catalog Counts:**
- Framing presets: `55` (unchanged)
- Movement archetypes: `30` (`24` existing + `6` new)
- Unique `camera_movement` suggestions: **`53`** (`41` existing + `3` free variants + `9` new card strings; `1` static `"Static Shot"` + `52` motion strings)
- `CAMERA_VERB_MAP` & `CAMERA_PARTICIPLE_MAP`: **`54` keys each** (`52` catalog motion strings + `2` legacy aliases `"dolly in"`, `"dolly out"`)

### 5.4 Exact Copy & Cues for the 3 Free Variants and 6 New Cards

All strings below are audited for **0 CFG=1 screen-FX triggers** and **0 banned vague terms**:

**3 Free Variants (added to existing cards, 0 new GIFs):**
1. **`move-zoom` → `snap-zoom`** (`label: "Snap Zoom"`):
   - `camera_movement`: `"Snap Zoom"`
   - `camera_direction`: `"Instantaneous whip-tight focal snap punching onto the subject's expression or detail"`
2. **`move-orbit-360` → `reverse-orbit`** (`label: "Reverse Orbit"`):
   - `camera_movement`: `"Reverse Orbit"`
   - `camera_direction`: `"360-degree counter-rotation orbiting opposite the subject's turn"`
3. **`move-selfie` → `selfie-05x`** (`label: "0.5x Wide Selfie"`):
   - `camera_movement`: `"Wide Selfie Handheld"`
   - `camera_direction`: `"Ultra-wide 0.5x arm's-length handheld selfie exaggerating foreground face and sweeping surroundings"`
   - `rigPosition`: `"Arm's-length ultra-wide 0.5x front-facing handheld vantage held by the subject"`

**6 New Google Flow Movement Cards:**
1. **`move-ground-skim`** (`defaultVariant: "skim-forward"`):
   - `says`: `"Floor-hugging forward or backward glide skimming inches above pavement, water, or terrain."`
   - `use`: `"High-speed momentum, ominous approaches, and dramatic foreground surface parallax."`
   - Variants:
     - `skim-forward` (`"Ground Skim Forward"`): `camera_movement: "Ground Skim Forward"`, `camera_direction: "Low floor-skimming glide pushing forward inches above the ground"`, `rigPosition: "Low ground-level vantage skimming inches above the surface"`
     - `skim-back` (`"Ground Skim Back"`): `camera_movement: "Ground Skim Backward"`, `camera_direction: "Low floor-skimming glide pulling backward inches above the ground"`, `rigPosition: "Low ground-level vantage skimming inches above the surface"`
2. **`move-push-past`** (`defaultVariant: "push-past"`):
   - `says`: `"Forward glide grazing closely past a foreground pillar, doorway, or object into the scene."`
   - `use`: `"Threshold entrances, spatial reveals, and motivated cutless transitions."`
   - Variants:
     - `push-past` (`"Push Past"`): `camera_movement: "Push Past"`, `camera_direction: "Forward glide grazing closely past a foreground edge into the open space beyond"`
     - `push-through` (`"Push Through"`): `camera_movement: "Push Through"`, `camera_direction: "Forward pass threading cleanly through a doorway, window, or narrow gap"`
3. **`move-lateral-reveal`** (`defaultVariant: "reveal-left"`):
   - `says`: `"Sideways truck sliding out from behind a foreground wall or pillar to unveil the subject."`
   - `use`: `"Dramatic subject entrances, eavesdropping reveals, and wipe-motivated bridge joins."`
   - Variants:
     - `reveal-left` (`"Lateral Reveal Left"`): `camera_movement: "Lateral Reveal Left"`, `camera_direction: "Sideways slide left emerging from behind a foreground obstacle to reveal the subject"`
     - `reveal-right` (`"Lateral Reveal Right"`): `camera_movement: "Lateral Reveal Right"`, `camera_direction: "Sideways slide right emerging from behind a foreground obstacle to reveal the subject"`
4. **`move-s-curve`** (`defaultVariant: "s-curve-in"`):
   - `says`: `"Sinuous S-shaped gliding path weaving smoothly around foreground and midground staging."`
   - `use`: `"Fluid choreography, ensemble staging, and dreamlike continuous single-take sweeps."`
   - Variants:
     - `s-curve-in` (`"S-Curve Forward"`): `camera_movement: "S-Curve Glide"`, `camera_direction: "Sinuous S-shaped forward glide weaving smoothly past staging points"`
     - `s-curve-out` (`"S-Curve Pull-Back"`): `camera_movement: "S-Curve Glide"`, `camera_direction: "Sinuous S-shaped backward glide winding smoothly away from the subject"`
5. **`move-bullet-time`** (`defaultVariant: "bullet-left"`):
   - `says`: `"Crisp orbital sweep curving around a frozen or ultra-slow-motion subject mid-action."`
   - `use`: `"Peak impact freezes, suspended leaps, shattering debris, and heightened crisis beats."`
   - Variants:
     - `bullet-left` (`"Bullet Time Left"`): `camera_movement: "Bullet Time"`, `camera_direction: "Sweeping orbital arc circling left around the suspended ultra-slow-motion subject"`
     - `bullet-right` (`"Bullet Time Right"`): `camera_movement: "Bullet Time"`, `camera_direction: "Sweeping orbital arc circling right around the suspended ultra-slow-motion subject"`
6. **`move-counter-motion`** (`defaultVariant: "counter-pass"`):
   - `says`: `"Camera glides opposite the subject's travel path, amplifying speed and opposing parallax."`
   - `use`: `"Cross-path encounters, passing vehicles, emotional departures, and kinetic tension."`
   - Variants:
     - `counter-pass` (`"Counter-Motion Pass"`): `camera_movement: "Counter-Motion"`, `camera_direction: "Gliding smoothly opposite the subject's motion to create strong opposing parallax"`
     - `counter-retreat` (`"Counter-Motion Retreat"`): `camera_movement: "Counter-Motion"`, `camera_direction: "Drifting backward as the subject moves away, widening the distance across the frame"`

### 5.5 Pure `canCombineMovements(moveA, moveB)` Rules & Plain-English Tooltips

Implemented identically in:
- `web/h3c_prompt_spec.mjs` (`canCombineMovements(idOrMoveA, idOrMoveB)` returning `{ok: boolean, reason: string, axis: string}`)
- `h3_continuity/prompt_spec.py` (`can_combine_movements(id_or_move_a, id_or_move_b) -> tuple[bool, str]`)
- `h3_continuity/camera_catalog.py` (`can_combine_movements(move_a, move_b) -> tuple[bool, str]`, backed by `load_camera_catalog()`)
- `mcp_adapter/src/h3c_mcp/tools/timeline.py` (isolated mirror for immediate MCP validation)

**Exact Evaluation Order (deterministic, symmetric):**
1. **Identity check:** If `idA && idB && idA === idB` → `{ok: false, reason: "Already selected as primary move", axis: "same"}`.
2. **Resolve axes:** Look up `axesA` and `axesB` (by `movement_id`, or fallback `MOVEMENT_NAME_TO_ID[movement.lower()]`). If either move is a custom free-text movement not in the catalog, return `{ok: true, reason: "", axis: ""}` (permissive for custom strings).
3. **Lock rule:** If `"lock"` in `axesA` OR `"lock"` in `axesB` → `{ok: false, reason: "Static lock cannot combine with motion", axis: "lock"}`.
4. **Attached-rig exclusivity:**
   - If `"rig_attached"` in `axesA` AND `"rig_attached"` in `axesB` → `{ok: false, reason: "Only one body-mounted rig allowed", axis: "rig_attached"}`.
   - If `"rig_attached"` in `axesA` AND `axesB` intersects `{"z_depth", "x_lateral", "y_vertical"}` (or vice versa) → `{ok: false, reason: "Attached rig cannot fly independently", axis: "rig_attached"}`.
5. **Shared axis overlap** checked in fixed priority order (returns first match so tooltips are 100% deterministic):

| Priority | Overlapping Axis | Exact Plain-English Tooltip (4–6 words) |
|---|---|---|
| 1 | `z_depth` | `"Both moves travel forward/back"` |
| 2 | `x_lateral` | `"Both moves slide or orbit laterally"` |
| 3 | `y_vertical` | `"Both moves change camera height"` |
| 4 | `yaw` | `"Both moves rotate horizontally"` |
| 5 | `pitch` | `"Both moves tilt up/down"` |
| 6 | `roll` | `"Both moves roll the horizon"` |
| 7 | `zoom` | `"Both moves change optical zoom"` |
| 8 | `feel` | `"Already has handheld camera feel"` |

6. Otherwise → `{ok: true, reason: "", axis: ""}`.

> Note on polar/cylindrical coordinates: `move-orbit-360`, `move-arc-180`, and `move-bullet-time` claim `["x_lateral", "yaw"]` (tangential motion around the subject) and deliberately do **not** claim `z_depth` or `y_vertical`. That allows helical spirals (`Orbit + Pull Out`, `Orbit + Push In`, `Orbit + Crane Up`, `Bullet Time + Crane Up`) while still blocking conflicting lateral trucks (`Orbit + Side Track`) and conflicting pans (`Orbit + Pan Left`). Similarly, `move-fpv` and `move-drone` claim `["x_lateral", "y_vertical", "z_depth"]` without `roll`, permitting `Acrobatic FPV` (`FPV + Barrel roll`) and `Overhead Spin` (`Drone Top-Down + Roll Clockwise`).

### 5.6 12 Named Classic & Weird 2-Axis `comboRecipes[]`

Stored directly in `web/h3c_camera_catalog.mjs` under top-level `"comboRecipes": [...]` (and unit-tested so every recipe's primary + secondary IDs/variants exist and pass `canCombineMovements === ok: true`):

| # | Recipe ID | Label | Group | Primary (`move` / `variant`) | Secondary (`move` / `variant`) | Default Tuning | Craft Hint (`says`) |
|---|---|---|---|---|---|---|---|
| 1 | `combo-rising-spiral` | Rising Spiral | `classic` | `move-orbit-360` / `orbit-cw` | `move-crane` / `crane-up` | `slow` / `large` | `"Circling hero ascent unveiling the surrounding scale."` |
| 2 | `combo-backward-orbit` | Backward Orbit | `classic` | `move-orbit-360` / `orbit-cw` | `move-push-pull` / `pull-out` | `slow` / `normal` | `"Helical outward spiral widening isolation around the subject."` |
| 3 | `combo-inward-spiral` | Inward Spiral | `classic` | `move-orbit-360` / `orbit-ccw` | `move-push-pull` / `push-in` | `normal` / `normal` | `"Tightening helical coil closing in on a peak confrontation."` |
| 4 | `combo-overhead-spin` | Overhead Spin | `classic` | `move-drone` / `drone-top` | `move-roll` / `roll-cw` | `slow` / `normal` | `"Top-down aerial vantage rotating smoothly around the vertical axis."` |
| 5 | `combo-pull-pan-reveal` | Pull-Pan Reveal | `classic` | `move-push-pull` / `pull-out` | `move-pan` / `pan-left` | `slow` / `normal` | `"Retreating dolly sweeping sideways to uncover an off-screen reveal."` |
| 6 | `combo-hero-push-tilt` | Hero Push-Tilt | `classic` | `move-push-pull` / `push-in` | `move-tilt` / `tilt-up` | `slow` / `normal` | `"Approaching dolly tilting upward into monumental stature."` |
| 7 | `combo-parallax-tower` | Parallax Tower | `classic` | `move-side-track` / `truck-right` | `move-pedestal` / `ped-up` | `slow` / `normal` | `"Diagonal sideways-and-upward climb maximizing architectural parallax."` |
| 8 | `combo-zero-g-drift` | Zero-G Drift | `weird` | `move-push-pull` / `pull-out` | `move-roll` / `roll-cw` | `slow` / `small` | `"Weightless floating drift slowly banking the horizon."` |
| 9 | `combo-acrobatic-fpv` | Acrobatic FPV | `weird` | `move-fpv` / `fpv` | `move-roll` / `barrel` | `fast` / `large` | `"High-speed FPV weave twisting through a full barrel roll."` |
| 10 | `combo-psychedelic-vertigo` | Psychedelic Vertigo | `weird` | `move-dolly-zoom` / `dz-in` | `move-roll` / `roll-cw` | `slow` / `normal` | `"Warping Vertigo perspective tilt-rolling into psychological dread."` |
| 11 | `combo-gritty-chase` | Gritty Chase | `weird` | `move-low-chase` / `low-chase` | `move-handheld` / `shake-slight` | `fast` / `large` | `"Road-skimming pursuit energized with raw handheld tremor."` |
| 12 | `combo-bullet-time-rise` | Bullet-Time Rise | `weird` | `move-bullet-time` / `bullet-left` | `move-crane` / `crane-up` | `normal` / `large` | `"Frozen-time orbital arc lifting dramatically upward on a crane."` |

---

## 6. Backward-Compatible Schema Updates

### 6.1 `prompt_spec` v1 (`shots[].camera_chain`)

In both `h3_continuity/prompt_spec.py` (`_CAMERA_KEYS`, `_empty_shot`, `_normalize_shot`, `validate_prompt_spec`, `prompt_spec_json_schema`, `patch_prompt_spec`, `from_story_reply`) and `web/h3c_prompt_spec.mjs`:

```json
"camera_chain": {
  "movement_id": "",
  "variant_id": "",
  "position": "",
  "movement": "",
  "direction": "",
  "speed": "",
  "amplitude": "",
  "subject_followed": "",
  "secondary_movement_id": "",
  "secondary_variant_id": "",
  "secondary_movement": "",
  "secondary_direction": "",
  "focus": "",
  "depth_of_field": ""
}
```

- All 4 new fields are strings defaulting to `""` during normalization (so existing v1 `prompt_spec` objects without those keys remain 100% valid and auto-normalize).
- `secondary_movement_id` and `secondary_variant_id` remain permissive `<= 64`-char catalog ID strings in `validate_prompt_spec` (matching `movement_id`/`variant_id` forward compatibility).
- `version` stays `1`; `FEATURE` stays `"structured-prompts-1"`.

### 6.2 `timeline.bridges[].camera` & Managed API Contracts

In `h3_continuity/timeline.py` (`BRIDGE_CAMERA_KEYS`, `_bridge_camera`), `h3_continuity/timeline_api/contracts.py` (`bridge_camera`), and `mcp_adapter/src/h3c_mcp/tools/timeline.py` (`_BRIDGE_CAMERA_FIELDS`, `_validate_bridge_camera`):

- Expand allowed keys from 6 to **10**:
  - Primary: `movement_id`, `variant_id`, `movement`, `direction`, `speed`, `amplitude`
  - Optional Secondary: `secondary_movement_id`, `secondary_variant_id`, `secondary_movement`, `secondary_direction`
- Validation rules in `timeline.py` (`_bridge_camera`) and `mcp_adapter`:
  1. All fields must be strings (trimmed; empty secondary keys omitted when saving from UI/MCP).
  2. `secondary_variant_id` requires `secondary_movement_id`.
  3. `secondary_direction` requires a non-empty `secondary_movement` or `secondary_movement_id` (orphan `secondary_direction` is rejected with `BridgeError` / `ValueError` on host and `StudioError(..., code="invalid_arguments")` in MCP).
  4. Any `secondary_*` field requires a non-empty primary `movement` or `movement_id`.
  5. When `secondary_movement_id` is set, host `timeline.py` verifies it exists in `camera_catalog.load_camera_catalog()["movements"]`, verifies `secondary_variant_id` belongs to it, and backfills `secondary_movement` / `secondary_direction` from catalog cues if omitted (matching primary backfill behavior).
  6. When both primary and secondary resolve to known catalog movements, `can_combine_movements(primary, secondary)` MUST return `(True, "")`; otherwise raise `BridgeError` (host) / `StudioError(..., code="invalid_arguments")` (MCP) containing the exact plain-English reason (e.g. `"bridge 2 camera secondary movement conflicts with primary: Both moves slide or orbit laterally"`).
- `bridges.layout()` (`h3_continuity/bridges.py:450`) already hashes the full `camera` dict into the bridge cache digest, so adding/changing/clearing secondary bridge camera moves automatically invalidates stale bridge renders with zero cache-key drift.

---

## 7. Deterministic Compound Prose Compiler & Linter

### 7.1 `CAMERA_VERB_MAP` & `CAMERA_PARTICIPLE_MAP` (`54` Keys Each)

Both `h3_continuity/prompt_spec.py` and `web/h3c_prompt_spec.mjs` define:
- `FEEL_MOVEMENTS = frozenset({"handheld", "shake slightly", "shake strongly"})`
- `CAMERA_VERB_MAP` (**54** entries): all existing 42 entries preserved verbatim + 12 new entries:

| Lowercased `camera_movement` | `CAMERA_VERB_MAP` (Primary) | `CAMERA_PARTICIPLE_MAP` (Secondary) |
|---|---|---|
| `"snap zoom"` | `"snaps tightly with a rapid focal zoom"` | `"while snapping tightly with a rapid focal zoom"` |
| `"reverse orbit"` | `"counter-orbits in reverse"` | `"while counter-orbiting in reverse"` |
| `"wide selfie handheld"` | `"tracks in an ultra-wide 0.5x arm's-length selfie handheld"` | `"while tracking in an ultra-wide 0.5x arm's-length selfie handheld"` |
| `"ground skim forward"` | `"skims forward inches above the ground"` | `"while skimming forward inches above the ground"` |
| `"ground skim backward"` | `"skims backward inches above the ground"` | `"while skimming backward inches above the ground"` |
| `"push past"` | `"pushes closely past the foreground"` | `"while pushing closely past the foreground"` |
| `"push through"` | `"pushes cleanly through the opening"` | `"while pushing cleanly through the opening"` |
| `"lateral reveal left"` | `"slides left in a lateral reveal"` | `"while sliding left in a lateral reveal"` |
| `"lateral reveal right"` | `"slides right in a lateral reveal"` | `"while sliding right in a lateral reveal"` |
| `"s-curve glide"` | `"glides along a sinuous S-curve"` | `"while gliding along a sinuous S-curve"` |
| `"bullet time"` | `"sweeps in a bullet-time orbital arc"` | `"while sweeping in a bullet-time orbital arc"` |
| `"counter-motion"` | `"glides in opposing counter-motion"` | `"while gliding in opposing counter-motion"` |

And for the 3 `FEEL_MOVEMENTS` in `CAMERA_PARTICIPLE_MAP`:
- `"handheld"` → `"with organic handheld drift"`
- `"shake slightly"` → `"with subtle handheld shake"`
- `"shake strongly"` → `"with strong handheld impact shake"`

And all 39 other existing `CAMERA_VERB_MAP` entries get their matching `"while <gerund>"` participle (e.g., `"pull out": "while pulling out"`, `"pan left": "while panning left"`, `"crane up": "while craning up"`, `"roll clockwise": "while rolling clockwise"`, `"barrel roll": "while executing a continuous barrel roll"`, `"dolly zoom": "while performing a dolly zoom"`, etc.).

### 7.2 Exact Deterministic Compound Sentence Assembly (`_compile_camera_movement`)

**Compound Lowercasing Helper (Preserves 100% Single-Move Byte Parity):**
- Existing `_CLAUSE_STARTERS` and `clause_lower()` stay **completely frozen** so single-move `prompt_spec` v1 timelines (including Dioramas 3–5 and all existing golden fixtures) compile byte-for-byte identically.
- Add a dedicated `_compound_clause_lower(value)` (JS: `compoundClauseLower(value)`) used **only** when compiling a compound movement sentence (both primary and secondary clauses): it checks the first word against `_COMPOUND_LOWER_STARTERS = _CLAUSE_STARTERS | frozenset({"arm's-length", "backward", "continuous", "curved", "curving", "fast", "first-person", "forward", "gliding", "horizontal", "instantaneous", "intense", "lateral", "locked-off", "matched-speed", "optically", "organic", "physical", "pulling", "rapid", "semicircular", "sideways", "sinuous", "steep", "straight", "subtle", "ultra-wide", "vertical"})` (covering all 53 catalog `camera_direction` openings while keeping tags like `<Subject 1>`, acronyms like `FPV`/`POV`/`S-curve`, and proper names capitalized).

Given `cam = shot["camera_chain"]`:
1. **Single-move fast path & orphan `secondary_direction` safety (100% unchanged):** When `secondary_movement` is `""`, ignore any orphan `secondary_direction` cleanly (never emitting `"while adding , ..."`) and execute the exact existing single-move code path with frozen `clause_lower()`—guaranteeing **byte-for-byte parity** with every existing golden fixture and saved timeline.
2. **Orphan secondary movement safety:** If `movement` is `""` and `secondary_movement` is non-empty, compile `secondary_movement` / `secondary_direction` using the primary single-move path so user intent is never silently dropped.
3. **Static primary or static secondary:**
   - If `movement.lower() in STATIC_MOVEMENTS`, emit `"The camera remains static..."` (ignoring contradictory secondary motion while `lint_prompt_spec` flags `static_camera_motion_clash`).
   - If `secondary_movement.lower() in STATIC_MOVEMENTS` (moving primary + static secondary), suppress the static secondary cleanly and compile the primary single-move path (never emitting `"while adding static shot"`), while `lint_prompt_spec` flags both `camera_axis_clash` and `static_camera_motion_clash`.
4. **Feel-as-Primary + Spatial/Optical-as-Secondary auto-canonicalization:**
   - If `movement.lower() in FEEL_MOVEMENTS` and `secondary_movement.lower() not in FEEL_MOVEMENTS` (and not static), swap `(primary_move, primary_dir)` with `(sec_move, sec_dir)` for compilation **only** (never mutating stored JSON), then proceed to Rule 6 so the spatial/optical move is always the main verb and Feel is always the trailing `"with ..."` texture modifier (order-independent cinematic prose!).
5. **Standard Primary + Standard/Roll Secondary** (`sec_lc not in FEEL_MOVEMENTS`):
   - Primary lead: `The camera {verb}` (+ `, {_compound_clause_lower(direction)}` if `direction`)
   - Secondary phrase: `sec_phrase = CAMERA_PARTICIPLE_MAP.get(sec_lc) or f"while adding {_compound_clause_lower(strip_end_punct(sec_move))}"`
   - Join secondary:
     - If `direction` was emitted, precede with `", "` (`f", {sec_phrase}"`); otherwise precede with `" "` (`f" {sec_phrase}"`) so `"The camera pulls out while panning left..."` reads cleanly without spurious commas.
     - If `sec_direction` is non-empty, append `f", {_compound_clause_lower(strip_end_punct(sec_direction))}"`
   - Modifiers (`speed`, `amplitude`): append `" at {speed} speed with {amplitude} amplitude"` (preceded by `", "` if `sec_direction` was emitted, else `" "`)
   - Subject: if `subject` and not already in `direction.lower()` or `sec_direction.lower()`, append `f", following {strip_end_punct(subject)}"`
   - Terminate with `"."`.
6. **Standard Primary + Feel Secondary** (`sec_lc in FEEL_MOVEMENTS`, including canonicalized Rule 4 pairs):
   - Build primary + primary direction (via `_compound_clause_lower`) + speed/amplitude FIRST, then attach the feel clause BEFORE `, following <Subject>` (or at the end if no subject) so we never produce `"with subtle handheld shake with large amplitude"`:
     - If `sec_direction` is non-empty: `feel_phrase = f", with {_compound_clause_lower(strip_end_punct(sec_direction))}"`
     - Else: `feel_phrase = f", {CAMERA_PARTICIPLE_MAP[sec_lc]}"`
   - Example outputs (exact byte-for-byte in Python & JS):
     - *Pull-Pan Reveal (concise):* `"The camera pulls out while panning left at slow speed with small amplitude."`
     - *Rising Spiral (catalog directions + subject):* `"The camera orbits, full 360-degree clockwise rotation circling the subject, while craning up, sweeping ascent lifting away from subject to reveal scale, at slow speed with large amplitude, following <Subject 1>."`
     - *Acrobatic FPV (catalog directions):* `"The camera weaves in an FPV flythrough, fast banking agile flight weaving through obstacles toward the subject, while executing a continuous barrel roll, continuous 360-degree barrel roll along the lens axis, at fast speed with large amplitude."`
     - *Gritty Chase (feel + catalog direction + subject — identical whether Shake Slightly is in Slot 1 or Slot 2):* `"The camera sweeps in a low-angle chase, low aggressive chase sweeping tightly past and around the moving subject, at fast speed with large amplitude, with subtle handheld micro-tremor, following <Subject 1>."`
     - *Gritty Chase (feel, empty secondary_direction):* `"The camera sweeps in a low-angle chase at fast speed with large amplitude, with subtle handheld shake."`

### 7.3 Compound Join Bridge Prompt Clause (`h3_continuity/bridges.py`)

Extend `_camera_clause(camera)` (`h3_continuity/bridges.py:107-131`):
- **Single move (`not camera.get("secondary_movement")` or `sec_lc in STATIC_MOVEMENTS`):** Exact existing output unchanged (`"Execute a fast whip-pan moving rapid blurred horizontal whip-pan left across the transition."`), preserving single-move `bridges.layout()` cache digests byte-for-byte.
- **Feel-as-Primary + Spatial/Optical-as-Secondary auto-canonicalization:** If `movement.lower() in FEEL_MOVEMENTS` and `sec_lc` is non-empty and not in `FEEL_MOVEMENTS` or `STATIC_MOVEMENTS`, swap `(primary_move, primary_dir)` ↔ `(sec_move, sec_dir)` for clause formatting so `bridges._camera_clause` matches `prompt_spec`'s order-independent feel rule.
- **Compound move:** Reuse existing `primary_phrase` construction verbatim (`{prefix} {move_desc}`, preserving `"orbit moving ..."` etc.) and `prompt_spec.CAMERA_PARTICIPLE_MAP` / `prompt_spec.FEEL_MOVEMENTS`:
  - Standard/Roll secondary (no trailing comma before `"across the transition"`):
    `f"Execute {article} {primary_phrase} {sec_participle}{f', {sec_dir_low}' if sec_dir_low else ''} across the transition."`
  - Feel secondary (strip leading `"with "` from `CAMERA_PARTICIPLE_MAP[sec_lc]` when `sec_dir_low` is empty):
    `f"Execute {article} {primary_phrase} across the transition, with {sec_dir_low or feel_body}."`
- Exact examples:
  - *Rising Spiral bridge:* `"Execute a slow, large-amplitude orbit moving full 360-degree clockwise rotation circling the subject while craning up, sweeping ascent lifting away from subject to reveal scale across the transition."`
  - *Gritty Chase bridge (same whether Shake Slightly is primary or secondary):* `"Execute a fast, large-amplitude low-angle chase moving low aggressive chase sweeping tightly past and around the moving subject across the transition, with subtle handheld micro-tremor."`

### 7.4 New Non-Blocking Linter Rules (`lint_prompt_spec` / `lintPromptSpec`)

1. **`static_camera_motion_clash` (extended):** Trigger if primary `movement.lower() in STATIC_MOVEMENTS` AND any of `direction`, `speed`, `amplitude`, `secondary_movement`, `secondary_movement_id`, or `secondary_direction` is non-empty; **or** if `secondary_movement.lower() in STATIC_MOVEMENTS` while primary `movement` is non-empty and non-static.
2. **`camera_axis_clash` (new, non-blocking warning):**
   - Path: `shots[i].camera_chain.secondary_movement`
   - When both primary (`movement_id` or `movement`) and secondary (`secondary_movement_id` or `secondary_movement`) are non-empty (and primary is not already flagged as static), run `can_combine_movements(primary, secondary)`.
   - If not compatible (`ok == False`), emit:
     ```json
     {
       "code": "camera_axis_clash",
       "severity": "warning",
       "shot": 1,
       "path": "shots[0].camera_chain.secondary_movement",
       "message": "Shot 1 secondary camera movement ('Side Tracking') conflicts with primary movement ('Orbit'): Both moves slide or orbit laterally."
     }
     ```
   - Note: when primary is moving and secondary is static (`"Static Shot"`), both `camera_axis_clash` (`"Static lock cannot combine with motion"`) and `static_camera_motion_clash` fire, and the compiler suppresses the static secondary cleanly (§7.2 Rule 3).

### 7.5 Story Writer & Field Assist Alignment

- **`h3_continuity/camera_catalog.py`:** Update docstring (`30` movements), add `combo_recipes() -> tuple[dict, ...]`, `movement_axes_map() -> dict[str, tuple[str, ...]]`, and `can_combine_movements(move_a, move_b) -> tuple[bool, str]`.
- **`h3_continuity/story_writer.py`:**
  - Add `secondary_movement` and `secondary_direction` (optional `""`) to `_strict_obj` `camera_chain` schema (lines 377–386) and update `ADVANCED_PROMPT_INSTRUCTIONS` (line 507) so the Story Writer knows about the expanded 30-move vocabulary and may optionally combine 2 orthogonal physical axes (never conflicting axes, never static + motion).
  - In `draft_bridge_prompt()` (`story_writer.py:5832-5839`), include `secondary_movement`, `secondary_direction`, `secondary_movement_id`, `secondary_variant_id` in `cam_bits` so `AI Draft Bridge` honors compound bridge moves.
- **`h3_continuity/field_assist.py`:**
  - Map `camera_secondary_movement` / `secondary_movement` → `camera_chain.secondary_movement` and `camera_secondary_direction` / `secondary_direction` → `camera_chain.secondary_direction` in field-path lookup tables and `detail_camera` block context so Field Assist can rewrite/refine secondary camera fields cleanly.

---

## 8. Studio UI Design

### 8.1 `CameraPickerModal` (`web/h3c_camera_picker.mjs`)

Enabled automatically whenever `modes` includes `'movement'` and `allowCombine !== false` (default `true` for both `PromptFormPanel` in Structured JSON mode and `BridgePanel` in `modes: ['movement']` mode; `allowCombine: false` only for legacy unconverted raw-text clips).

#### Movement Tab Layout & Combiner UX (ASCII Sketch)

```text
+---------------------------------------------------------------------------------+
| Camera Picker · Shot 1                                   [Clear camera]     [x] |
| Pair framing and up to 2 orthogonal camera moves; all H3 fields stay editable.  |
+---------------------------------------------------------------------------------+
| [ Framing (55) ]  [ Movement & Shots (30) * ]        [ Search moves, axes... ]  |
| (All 30) (Push & Track 8) (Rise & Aerial 6) (Arcs 6) (Pan/Tilt/Roll 4) (Opt 6)  |
+---------------------------------------------------------------------------------+
| Active Move Slots:                                                              |
|  [ 1: 360° Orbit · Orbit CW (x) ]  +  [ + Combine 2nd move ]   (max 2 axes)     |
|                                       ^ clicking enters Slot 2 picking mode     |
|                                         (dims conflicting cards live!)          |
+---------------------------------------------------------------------------------+
| Combos & Weird Recipes (12):                                                    |
|  Classic: [Rising Spiral] [Backward Orbit] [Inward Spiral] [Overhead Spin] ...  |
|  Weird:   [Zero-G Drift] [Acrobatic FPV] [Psychedelic Vertigo] [Gritty Chase]   |
+---------------------------------------------------------------------------------+
| Quick Picks / All Movements (30):                                               |
|  +---------------+  +---------------+  +---------------+  +---------------+     |
|  | [CRANE] 2 dirs|  | [SIDE] 4 dirs |  | [ROLL] 3 dirs |  | [LOCK]        |     |
|  |   (active!)   |  |  DIMMED 40%   |  |   (active!)   |  |  DIMMED 40%   |     |
|  | Crane         |  | Both moves    |  | Dutch/Barrel  |  | Static lock   |     |
|  | Up · Down     |  | slide/orbit.. |  | CW · CCW ·360 |  | cannot comb.. |     |
|  +---------------+  +---------------+  +---------------+  +---------------+     |
+---------------------------------------------------------------------------------+
| Craft Note: Rising Spiral — Circling hero ascend unveiling surrounding scale.   |
+---------------------------------------------------------------------------------+
| Move 1 variant: (Orbit CW*) (Orbit CCW) (Reverse Orbit)                         |
| Move 2 variant: (Crane Down) (Crane Up*)                                        |
| Speed: (Slow*) (Normal) (Fast)     Amplitude: (Small) (Normal) (Large*)         |
| [v] Writes 6 H3 cues: Movement · Direction · 2nd Movement · 2nd Dir · Spd · Amp |
| Staged: [Framing: Low 3/4 x] [1: Orbit CW x] [2: Crane Up x]  [Cancel] [Apply]  |
+---------------------------------------------------------------------------------+
```

#### Exact Interaction Rules
1. **Two-slot state machine (`activeMoveSlot: 1 | 2`):**
   - Initially `activeMoveSlot = 1`. Clicking a movement card sets Move 1 (or toggles it off if clicked again).
   - Once Move 1 is non-static (`stagedMovementId && stagedMovementId !== 'move-static'`), the slot bar displays **`+ Combine 2nd move`** (when `stagedSecondaryMovementId == null`) or **`2: <Move 2 label> ×`** (when staged).
   - Clicking **`+ Combine 2nd move`** (or clicking the Slot 2 pill) switches `activeMoveSlot = 2`. Clicking the Slot 1 pill switches back to `activeMoveSlot = 1`.
   - Clicking a compatible movement card while `activeMoveSlot === 2` stages it as Move 2 (`stagedSecondaryMovementId`, `stagedSecondaryVariantId = item.defaultVariant`), and keeps `activeMoveSlot = 2` so the user can swap Move 2 freely or click Slot 1 to swap Move 1.
   - If the user switches back to `activeMoveSlot = 1` and picks a new Move 1 that conflicts with the currently staged Move 2 (or picks `move-static`), automatically clear Move 2 and show a subtle craft-strip note (`"Cleared 2nd move (Both moves travel forward/back)"`).
   - Clicking `×` on Move 1 while Move 2 is staged **promotes Move 2 into Move 1** (`stagedMovementId = stagedSecondaryMovementId`, `stagedVariantId = stagedSecondaryVariantId`, clear Move 2, `activeMoveSlot = 1`) so an orphan Move 2 can never exist.
   - Double-clicking a card: when `activeMoveSlot === 1` stages Move 1 and commits; when `activeMoveSlot === 2` stages Move 2 (if compatible) and commits; double-clicking a dimmed incompatible card is a no-op.
2. **Live incompatibility dimming (`aria-disabled="true"`):**
   - Whenever `activeMoveSlot === 2` and Move 1 is staged, evaluate `canCombineMovements(move1, cardItem)` for every movement card:
     - Compatible cards stay full-contrast and clickable (Move 1 itself shows a subtle `"Primary"` badge so the user knows which card is locked in Slot 1).
     - Incompatible cards get class `.h3cam-card-disabled`, `aria-disabled="true"`, `title={reason}`, and display the 4–6 word plain-English reason right on the card's hint line (`.h3cam-hint-reason`) and in the craft note on hover. Clicking a dimmed card does nothing (never clears Move 1).
3. **Combos & Weird Recipes Strip:**
   - Visible on the Movement tab whenever `!query && movementCat === 'all'` (and searchable: typing `"spiral"`, `"vertigo"`, `"weird"`, or `"bullet"` matches recipes too!).
   - Clicking any recipe pill immediately stages **both** `primary` (Move 1 + variant) and `secondary` (Move 2 + variant), sets the recipe's default `speed` and `amplitude` (which remain freely adjustable via the footer chips afterward), sets `activeMoveSlot = 2`, and highlights the active recipe pill (`aria-pressed="true"`).
4. **Independent Variant Chips in Footer:**
   - Move 1 variant row (`Move 1:` or `Direction / variant:` when single-move) renders Move 1's variants (`aria-pressed`).
   - When Move 2 is staged and has `> 1` variants, a second row (`Move 2:`) renders Move 2's variants independently (`aria-pressed`).
   - Shared `Speed` (`Slow` / `Normal` / `Fast`) and `Amplitude` (`Small` / `Normal` / `Large`) chips remain single shared rows.
5. **Dirty Tracking (`_movementTouched`), Reopen Recall & Clearing Semantics (`computeCameraCuePatch`, `onApply(patch, selection)`, `matchCameraSelection`):**
   - `open()` initializes `this._movementTouched = false` and records whether the opened shot already had a custom non-catalog `camera_secondary_movement` (`_hasUnmatchedSecondary`) or a hand-edited incompatible catalog Move 2 (`_hadConflictingSecondary`, in which case `stagedSecondaryMovementId` starts `null` and a non-destructive craft-strip note informs the user if they switch to Movement: `"Existing 2nd move conflicts with primary; pick a replacement or clear"`).
   - Any interaction with Movement cards, Slot 1/2 pills, `+ Combine 2nd move`, Combos & Weird Recipes, Variant chips, Speed/Amplitude chips, or `Also update Camera position for rig` sets `this._movementTouched = true`.
   - **Framing-only edits preserve untouched movement/secondary fields:** When `!this._movementTouched` and `this.modes.includes('framing')` (e.g. user opened a Clip Shot and only picked or changed **Framing** before clicking Apply), `_currentPatch()` omits ALL movement and secondary movement keys (`camera_movement`, `camera_direction`, `camera_speed`, `camera_amplitude`, `camera_secondary_movement`, `camera_secondary_direction`) and passes `selection.movementTouched = false` so custom free-text or hand-edited secondary fields are never silently overwritten. (In `modes: ['movement']` Join Bridge mode, there is no Framing tab, so staged movement cues remain visible in the cue preview on reopen.)
   - **Once Movement is touched (`_movementTouched === true`):** `_currentPatch()` emits the full staged Move 1 + Move 2 cues, explicitly emitting `camera_secondary_movement: ''` and `camera_secondary_direction: ''` whenever a previously-set, unmatched, or conflicting secondary move is no longer staged—cleanly clearing stale or incompatible secondary fields on Apply.
   - `computeCameraCuePatch` accepts optional `secondaryMovementId`, `secondaryVariantId`, emitting `camera_secondary_movement` and `camera_secondary_direction` when set.
   - `selection` passed to `onApply(patch, selection)` adds: `secondaryMovementId`, `secondaryVariantId`, `secondaryMovement`, `secondaryVariant`, and `movementTouched: boolean`.
   - `matchCameraSelection` also resolves `secondaryMovementId` and `secondaryVariantId` from `camera_secondary_movement` / `camera_secondary_direction` so opening the picker on any valid saved Shot or Join Bridge **losslessly recalls both Move 1 and Move 2 + both variants**.
   - `rigPosition` overlap checkbox checks `primaryVariant?.rigPosition || secondaryVariant?.rigPosition`.

### 8.2 `PromptFormPanel` (`web/h3c_prompt_form.mjs`)

- **Summary Bar (`summarizeShotCamera`):** When `secondary_movement` is present, display `"Orbit + Crane Up"` (primary + secondary separated by ` + `) in the Shot card camera summary bar in both Basic and Advanced modes.
- **`_shotCameraCues` & `openCameraPicker`:** Forward `secondaryMovementId`, `secondaryVariantId`, `camera_secondary_movement`, `camera_secondary_direction` on open. In `_applyStructuredCameraPatch`: only touch `camera_chain.movement*`, `speed`, `amplitude`, and `secondary_*` when `clear === true` or `selection?.movementTouched !== false`; when `clear === true` or `selection?.movementId === 'move-static'`, clear all 4 secondary fields cleanly. Pass `allowCombine: this._usesSpecMode(video)` so raw-only clips stay single-move with a subtle hint to convert to Structured JSON.
- **Camera Tab (`detail_camera`):** Right below `Shot N Camera direction`, render two optional fields:
  - `Shot N Secondary movement` (`fieldPath: shots[si].camera_chain.secondary_movement`, suggestions from `camera_movement` catalog, picker icon opening Movement tab directly on Slot 2, clears `secondary_movement_id`/`secondary_variant_id` on manual typing)
  - `Shot N Secondary direction` (`fieldPath: shots[si].camera_chain.secondary_direction`)
- **Lint Pill:** Existing lint pill routing (`w.path?.includes('.camera_chain.')`) automatically routes `camera_axis_clash` warnings straight to the `detail_camera` tab!

### 8.3 `BridgePanel` (`web/h3c_bridges.mjs`) & `h3c_timeline_model.mjs`

- **`formatBridgeCamera(camera)`:** When `camera.secondary_movement` is present, format concisely as `"Orbit + Crane Up · Slow · Large"`.
- **`BridgePanel.openCameraPicker()`:**
  - Keeps `modes: ['movement']`, `showRigPosition: false`, and enables `allowCombine: true` (default).
  - Updates `BRIDGE_QUICK_MOVEMENT_IDS` to include strong transition moves (`move-whip-pan`, `move-push-pull`, `move-push-past`, `move-lateral-reveal`, `move-side-track`, `move-orbit-360`, `move-crane`, `move-handheld`).
  - `onApply(patch, selection)` persists `secondary_movement_id`, `secondary_variant_id`, `secondary_movement`, `secondary_direction` onto `live.camera` when staged (omitting them cleanly when single-move).
  - `initialSelection` / `currentCues` pass all 4 secondary fields back on reopen for lossless recall.
  - `draftWithAI()` already deep-clones `bridge.camera` (`structuredClone(bridge.camera)` at `h3c_bridges.mjs:750,761`), so compound bridge cameras forward automatically to `POST /h3c/story/bridge-draft`!
- **`web/h3c_timeline_model.mjs`:** Mirror bridge camera compatibility check in `bridgeProblem()` (flagging incompatible primary+secondary bridge camera pairs in the UI before render if hand-edited).

---

## 9. MCP, `coverage.json`, Docs & Shipped Skills Parity

1. **`mcp_adapter/src/h3c_mcp/tools/timeline.py`:**
   - Extend `_BRIDGE_CAMERA_FIELDS` to include `'secondary_movement_id'`, `'secondary_variant_id'`, `'secondary_movement'`, `'secondary_direction'`.
   - Extend `_validate_bridge_camera()` to validate string types, `secondary_variant_id` requires `secondary_movement_id`, any secondary field requires primary `movement`/`movement_id`, and run the isolated `MOVEMENT_AXES` + `can_combine_movements` check (rejecting incompatible axis pairs with the exact plain-English reason).
   - `set_prompt_spec` and `patch_prompt_spec` already deep-merge nested `shots[].camera_chain` dicts via `_merge_prompt_spec_patch`; verify tests cover patching/setting `secondary_movement*` and clearing them back to `""`.
   - Update `h3_timeline_edit` tool docstring to document the 4 optional secondary camera fields on both `upsert_bridge` (`bridge_camera`) and `patch_prompt_spec` / `set_prompt_spec` (`shots[].camera_chain`).
   - Preserve strict adapter isolation: zero ComfyUI / `h3_continuity` / `torch` / `folder_paths` / `av` imports.
2. **`h3_continuity/agent_api/coverage.json`:**
   - Zero routes added or removed; zero ComfyUI nodes added or removed. Confirm `test_mcp_coverage_guardrail.py` passes 5/5.
3. **Documentation (`docs/MCP.md`, `guide/build/prompts.md`, `guide/continuity/joins-and-bridges.md`, `guide/automation/mcp.md`):**
   - `docs/MCP.md`: Document the 4 optional `secondary_*` camera fields under `h3_timeline_edit` (`upsert_bridge` and `patch_prompt_spec`/`set_prompt_spec`) and note the 2-axis physical compatibility rule.
   - `guide/build/prompts.md`: Document the 5 physical-axis movement tabs, 30 movement archetypes, 2-axis combiner (`+ Combine 2nd move`), 12 Combos & Weird Recipes, compound prose compilation, and `camera_axis_clash` warning.
   - `guide/continuity/joins-and-bridges.md`: Document combining 2 camera axes on Join Bridges (with examples like `Rising Spiral` and `Pull-Pan Reveal`) and `AI Draft Bridge` forwarding.
4. **Shipped End-User Skills (`skills/h3-continuity-{joins,story,editing}/SKILL.md`):**
   - Add concise 2-axis movement combiner & recipe guidance (staying strictly `<= 12,500` B per file; target `< 11,800` B each).
   - Keep `skills/` strictly end-user; zero contributor docs or Google Flow prompt notes.

---

## 10. Milestones & Verification Plan

### Pre-Staged Google Flow GIF Assets (Ready for M1)
All 6 Google Flow videos from the user's Flow project (`cfe32602-aacb-4a66-99b2-6fe3624dc43f`) have already been visually audited (`6/6 PASS`) and converted to matching `320×214 @ 10 fps`, 24-color grayscale `.gif` thumbnails staged in `C:\Users\ricar\.gemini\antigravity\brain\1cd945ff-b6f1-43c1-bd9e-dfbcae4f8555\scratch\camera-moves-v2-audit\gifs\`:
- `move-ground-skim.gif` (`730.8` KB) → `web/assets/camera-moves/move-ground-skim.gif`
- `move-push-past.gif` (`662.8` KB) → `web/assets/camera-moves/move-push-past.gif`
- `move-lateral-reveal.gif` (`641.8` KB) → `web/assets/camera-moves/move-lateral-reveal.gif`
- `move-s-curve.gif` (`684.1` KB) → `web/assets/camera-moves/move-s-curve.gif`
- `move-bullet-time.gif` (`679.8` KB) → `web/assets/camera-moves/move-bullet-time.gif`
- `move-counter-motion.gif` (`678.4` KB) → `web/assets/camera-moves/move-counter-motion.gif`

Because all 6 GIFs are ready up front, the implementation runs as **one single clean 30-move / 54-verb / 12-recipe rollout** with zero interim staging workarounds.

### Ordered Milestones
1. **M1 — 6 GIF Asset Copy, 30-Move Axis Catalog & Compatibility Core:**
   - Copy all 6 pre-audited Google Flow GIFs into `web/assets/camera-moves/` (`30` `.gif` files total).
   - Update `web/h3c_camera_catalog.mjs` (`5` axis `movementTabs`, `axes[]` on all 30 moves, `3` free variants, `6` new Google Flow cards, `12` `comboRecipes[]`) and `h3_continuity/camera_catalog.py`.
   - Update `tests/js/camera_catalog.test.mjs` and `tests/python/test_camera_catalog.py` (30 movements, 53 unique suggestions, 12 valid compatible recipes, 0 CFG=1 screen-FX triggers, 100% JS↔Python parity).
2. **M2 — Shared Python/JS Compound Compiler, Linter & Golden Fixtures:**
   - Update `h3_continuity/prompt_spec.py` (stdlib-only `{"copy", "re"}`) and `web/h3c_prompt_spec.mjs` with the 4 optional `secondary_*` fields, `MOVEMENT_AXES` (30), `CAMERA_VERB_MAP` (54), `CAMERA_PARTICIPLE_MAP` (54), `FEEL_MOVEMENTS`, `can_combine_movements` / `canCombineMovements`, compound `_compile_camera_movement`, and `camera_axis_clash` + updated `static_camera_motion_clash`.
   - Extend `tests/fixtures/prompt_spec_golden.json` (all 53 catalog movements + compound compile cases covering standard+standard, standard+roll, standard+feel, concise vs full direction, static+secondary clash, and `camera_axis_clash` lint cases) and verify cross-runtime byte-for-byte parity in `tests/python/test_prompt_spec.py` and `tests/js/prompt_spec.test.mjs`.
3. **M3 — Backend Bridges, Timeline Validation, Contracts, Story Writer & Field Assist:**
   - Update `h3_continuity/timeline.py` (`_bridge_camera`), `h3_continuity/timeline_api/contracts.py`, `h3_continuity/bridges.py` (`_camera_clause`), `h3_continuity/story_writer.py`, and `h3_continuity/field_assist.py`.
   - Add unit tests in `tests/python/test_join_bridges_schema.py`, `tests/python/test_prompt_spec_backend.py`, and `tests/python/test_prompt_spec_ai.py`.
4. **M4 — Studio UI (`CameraPickerModal`, `PromptFormPanel`, `BridgePanel`, `h3c_timeline_model.mjs`):**
   - Implement the 2-slot combiner, live dimming with plain-English tooltips, Combos & Weird Recipes strip, independent Move 1 / Move 2 variant chips, lossless reopen recall, compound summaries, and `detail_camera` secondary fields.
   - Run `node tools/module_versions.mjs --write` and expand `tests/web/camera_picker.test.mjs`, `tests/web/prompt_spec_ui.test.mjs`, and `tests/web/join_bridges.test.mjs`.
5. **M5 — MCP Adapter, Docs & Skill Pack Parity:**
   - Update `mcp_adapter/src/h3c_mcp/tools/timeline.py` + `mcp_adapter/tests/test_timeline_edit.py` (compound bridge validation, clash rejection, `prompt_spec` secondary patching, catalog parity).
   - Update `docs/MCP.md`, `guide/build/prompts.md`, `guide/continuity/joins-and-bridges.md`, `skills/h3-continuity-{joins,story,editing}/SKILL.md`.
6. **M6 — Whole-Branch Review, Fresh Verification & Roadmap Ledger:**
   - Run every required gate cleanly before completion:
     - `node tools/module_versions.mjs --check`
     - `node tests/run.mjs` (0 JS/Web failures, 0 Host Python regressions)
     - `python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v`
     - `python -m unittest discover -s tests -t . -p test_skill_pack.py -v`
     - `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`
     - `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site`
     - `git diff --check d421de8..HEAD`
     - Phase 31 roadmap ledger verified by `roadmap.mjs check --strict`.
