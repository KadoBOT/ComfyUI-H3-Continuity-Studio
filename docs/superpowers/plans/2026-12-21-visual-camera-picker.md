# Visual Camera Framing & Movement Picker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a zero-dependency visual Camera Framing (55 static `.webp` presets from `shows`) and Camera Movement & Shot-Rig (24 animated `.gif` archetypes with direction chips) picker to H3 Continuity Studio's clip prompt editor, backed by one shared JS/Python catalog synced to AI Field Assist, Story Writer, and continuation linting.

**Architecture:** One strict-JSON ES module (`web/h3c_camera_catalog.mjs`) acts as the single source of truth—imported synchronously by browser modules with `tools/module_versions.mjs` cache-busting and parsed via stdlib `json.loads` in Python (`h3_continuity/camera_catalog.py`). A vanilla-DOM modal (`web/h3c_camera_picker.mjs`) integrates into `web/h3c_prompt_form.mjs` (on both `Shot N` cards and `Advanced → Camera`) and commits multi-cue patches atomically through `PromptFormPanel.applyBlockFields(..., { pinAdvanced: true })`.

**Tech Stack:** Vanilla ES modules (`web/*.mjs`), Python 3 stdlib (`h3_continuity/*.py`), Node `node:test` + `tests/web/fake_dom.mjs`, Python `unittest`, MkDocs strict build, `tools/module_versions.mjs`.

**Spec:** `docs/superpowers/specs/2026-12-21-visual-camera-picker-design.md`

---

## Global Constraints

- **No Google Flow prompt docs or generation scripts in the repo:** Only the final 24 `.gif` files belong in `web/assets/camera-moves/`.
- **Zero `SCREEN_FX_PATTERNS` triggers:** Every emitted cue, `compositionSuggestions` entry, and preset label MUST produce 0 warnings from `h3_continuity.h3_prompt_validate.lint_screen_fx` (never emit bare `16mm`, `35mm`, `vignette`, `grain`, `anamorphic`, `vintage`, `analog`, `letterbox`, `VHS`, `CRT`, `flicker`, `overlay`, `lens flare`, `scratches`, `light leak`, or `crackle`).
- **No vague H3 camera wording:** Never emit `"dynamic camera"` or `"cinematic camera"` in any preset cue.
- **No new HTTP routes, ComfyUI nodes, or timeline persistence fields:** Assets load via ComfyUI's `WEB_DIRECTORY = "./web"` and `new URL('./assets/...', import.meta.url).href`; prompts stay pure H3 cue lines.
- **Strict JSON Story enum untouched:** Do not modify `h3_continuity/h3_prompt_schema.py` (`CAMERAS`) or `h3_continuity/h3_prompt_compile.py` (`CAMERA_ACTIONS`).
- **Field Assist invariants preserved:** `len(field_assist.FIELD_INSTRUCTIONS) == 48`; `composition`, `shot_size`, and `camera_movement` remain at `scale="token"`; all 26 legacy `camera_movement` strings and all 4 legacy `composition` strings remain present.
- **Existing PromptForm DOM contracts preserved:** Keep all existing `aria-label` names (`Shot N Composition`, `Shot N Shot size`, `Shot N Camera movement`, etc.), `Advanced` switch toggle/confirm behavior, draft guards, and read-only enforcement.
- **Module versioning & MCP/docs parity:** Every `.mjs` import uses `?v=<hash>` stamped via `node tools/module_versions.mjs --write`, and `test_mcp_coverage_guardrail.py`, `mcp_adapter` tests, `node tests/run.mjs`, and `mkdocs build --strict` all pass.

## Review Focus

1. **Rig-movement `Camera position` overlap with framing:** Staging a rig movement (e.g. `Selfie Handheld`, `FPV Flythrough`, `Mount Rig`, `Drone Aerial`, `POV`) when `Camera position` is already filled or a Framing preset is also staged must default `Also update Camera position for rig` to unchecked and preserve the framing position unless explicitly opted in; when `Camera position` is empty and no Framing preset is staged, it auto-fills the rig position. *(Pinned in Task 3)*
2. **Stale `Camera direction` cleared on `Static Shot`:** Applying `Static Shot` to a shot that currently has `Camera direction: Sweeping left` must remove/clear `Camera direction:` cleanly so the prompt never holds contradictory static + direction cues. *(Pinned in Task 3 & Task 4)*
3. **Read-only, unsaved-draft, and stale-source guards:** Read-only clips disable/block picker triggers; an unsaved invalid shot draft blocks opening the picker via `canLeave()`; mutating `editor.video().prompt` while the modal is open fails cleanly on Apply via `applyBlockFields` with an inline modal error and zero prompt corruption. *(Pinned in Task 4)*
4. **Missing or broken `.gif` runtime resilience:** Firing `error` on a movement `<img>` replaces it cleanly with the built-in fallback tile (`GIF pending`) with zero uncaught errors and preserves card click selection. *(Pinned in Task 3)*
5. **Cross-language catalog hygiene (`lint_screen_fx` + `FRAMING_OPEN_TIERS`):** Every framing preset (`55`), every movement variant (`24` archetypes), every `compositionSuggestions` token, and every UI label yields 0 `lint_screen_fx` warnings, and all 10 canonical `shot_size` strings classify cleanly in both Python `_framing_tier` and JS `framingTier`. *(Pinned in Task 1 & Task 2)*

---

## File Structure Map

| File | Action | Responsibility |
| --- | --- | --- |
| `web/assets/camera-framing/*.webp` | Create (55 files) | Static B&W framing thumbnails copied verbatim from `shows/wizard/public/assets/camera-examples/` |
| `web/assets/camera-moves/*.gif` | Create (24 files) | Audited, optimized `320×214 @ 10fps` looping B&W movement GIFs from Google Flow |
| `web/h3c_camera_catalog.mjs` | Create | Single-source strict-JSON ES module holding 55 framing presets, 24 movement archetypes + variants, tabs, quick picks, and `compositionSuggestions` |
| `h3_continuity/camera_catalog.py` | Create | Stdlib Python loader parsing `web/h3c_camera_catalog.mjs` and exposing canonical suggestion tuples |
| `web/h3c_prompt_fields.mjs` | Modify | Derive `composition`, `shot_size`, and `camera_movement` `suggestions` from `web/h3c_camera_catalog.mjs` |
| `h3_continuity/field_assist.py` | Modify | Wire `FIELD_INSTRUCTIONS` (`composition`, `shot_size`, `camera_movement`) to `h3_continuity/camera_catalog.py` |
| `h3_continuity/story_writer.py` | Modify | Surface expanded framing/movement vocabulary in `ADVANCED_PROMPT_INSTRUCTIONS` item 5 and update example `"Medium"` → `"Medium shot"` |
| `h3_continuity/h3_prompt_validate.py` | Modify | Extend `_FRAMING_OPEN_TIERS` for `wide environment plate` (Tier 0) and `full shot` (Tier 1) |
| `web/h3c_timeline_model.mjs` | Modify | Mirror `FRAMING_OPEN_TIERS` update for `wide environment plate` (Tier 0) and `full shot` (Tier 1) |
| `web/h3c_camera_picker.mjs` | Create | Vanilla-DOM visual camera picker modal (`CameraPickerModal`) + pure cue-patch builder (`computeCameraCuePatch`) |
| `web/h3c_prompt_form.mjs` | Modify | Add compact Shot-card Camera bar + `Advanced → Camera` picker triggers, committing atomically via `applyBlockFields` |
| `guide/build/prompts.md` | Modify | Document Visual Camera Picker (55 framing + 24 movement/shot rigs, multi-cue fill, rig overlap) |
| `skills/h3-continuity-story/SKILL.md` / `skills/h3-continuity-editing/SKILL.md` | Check / Modify | Sync camera framing/movement terminology if referenced |
| `tests/js/camera_catalog.test.mjs` | Create | Catalog integrity, asset existence, 26-legacy-move superset, JS suggestion derivation |
| `tests/python/test_camera_catalog.py` | Create | Python catalog loader, 0 `lint_screen_fx` across every preset/variant/label, JS↔Python exact parity |
| `tests/python/test_field_assist.py` | Modify | Assert `FIELD_INSTRUCTIONS` camera suggestions match `camera_catalog.py` |
| `tests/python/test_prompt_fx_continuity.py` & `tests/js/` | Modify | Pin all 10 canonical `shot_size` strings in `_framing_tier` / `framingTier` |
| `tests/web/camera_picker.test.mjs` | Create | Modal DOM tests: search, tabs, angle cross-list, variants, rig overlap, Static clear, GIF `onerror` fallback, keyboard |
| `tests/web/prompt_form.test.mjs` | Modify | PromptForm integration: Shot-card & Camera-tab triggers, single-undo atomic commit, `pinAdvanced`, read-only/draft/stale-source guards |

---

### Task 1: Media Assets & Shared Camera Catalog

**Files:**
- Create: `web/assets/camera-framing/<id>.webp` (55 files copied from `d:\development\rambrogi\work\shows\wizard\public\assets\camera-examples\`)
- Create: `web/assets/camera-moves/<id>.gif` (24 files copied from `C:\Users\ricar\.gemini\antigravity\brain\1cd945ff-b6f1-43c1-bd9e-dfbcae4f8555\scratch\camera-moves-gif\`)
- Create: `web/h3c_camera_catalog.mjs`
- Create: `h3_continuity/camera_catalog.py`
- Modify: `web/h3c_prompt_fields.mjs:1-32`
- Test: `tests/js/camera_catalog.test.mjs`, `tests/python/test_camera_catalog.py`

**Interfaces:**
- Consumes: `shows/wizard/src/data/mangaCameraPresets.json` (source data for the 55 framing presets, offline authoring input only — zero runtime dependency on `shows`).
- Produces:
  - `web/h3c_camera_catalog.mjs`: default export object `{ version: 1, framingTabs, quickFramingIds, angleCrossListIds, compositionSuggestions, framing, movementTabs, quickMovementIds, movements }` written as strict JSON after `export default ` and ending with `;\n`.
  - Named suggestion helpers in `web/h3c_prompt_fields.mjs` (or exported from a tiny helper if preferred; keep `SHOT_FIELDS` populated synchronously with `composition`, `shot_size`, and `camera_movement` `suggestions`).
  - `h3_continuity/camera_catalog.py`:
    - `load_camera_catalog() -> dict`
    - `framing_shot_size_suggestions() -> tuple[str, ...]` (10 unique `cues.shot_size` values in catalog order)
    - `framing_composition_suggestions() -> tuple[str, ...]` (the curated `compositionSuggestions` tuple, strict superset of `("Wide shot", "Medium shot", "Close-up", "Extreme close-up")`)
    - `camera_movement_suggestions() -> tuple[str, ...]` (unique normalized `variant["cues"]["camera_movement"]` values in catalog order, strict superset of all 26 legacy H3 movements)

- [ ] **Step 1: Write the failing JS and Python catalog tests**

Create `tests/js/camera_catalog.test.mjs`:
```js
import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import CATALOG from '../../web/h3c_camera_catalog.mjs';
import {SHOT_FIELDS} from '../../web/h3c_prompt_fields.mjs';

const WEB = fileURLToPath(new URL('../../web', import.meta.url));
const LEGACY_MOVEMENTS = [
  'Zoom In','Zoom Out','Push In','Pull Out','Pan Left','Pan Right','Truck Left','Truck Right',
  'Tilt Up','Tilt Down','Pedestal Up','Pedestal Down','Arc Shot','Tracking Shot','Static Shot',
  'Shake Slightly','Shake Strongly','POV','Roll Clockwise','Roll Counterclockwise',
  'Orbit','Swoop','Whip-pan','Dive','Barrel roll','Handheld',
];

test('camera catalog has 55 valid framing presets and 24 movement archetypes with assets on disk', () => {
  assert.equal(CATALOG.version, 1);
  assert.equal(CATALOG.framing.length, 55);
  assert.equal(CATALOG.movements.length, 24);
  const framingIds = new Set(CATALOG.framing.map(p => p.id));
  assert.equal(framingIds.size, 55);
  const framingTabIds = new Set(CATALOG.framingTabs.map(t => t.id));
  for (const p of CATALOG.framing) {
    assert.ok(framingTabIds.has(p.tab), p.id);
    assert.ok(p.cues.shot_size && p.cues.composition && p.cues.camera_position, p.id);
    assert.ok(fs.existsSync(path.join(WEB, 'assets', 'camera-framing', p.asset)), `Missing ${p.asset}`);
  }
  const moveIds = new Set(CATALOG.movements.map(m => m.id));
  assert.equal(moveIds.size, 24);
  const moveTabIds = new Set(CATALOG.movementTabs.map(t => t.id));
  for (const m of CATALOG.movements) {
    assert.ok(moveTabIds.has(m.tab), m.id);
    assert.ok(m.variants.length >= 1, m.id);
    assert.ok(m.variants.some(v => v.id === m.defaultVariant), `${m.id} defaultVariant`);
    assert.ok(fs.existsSync(path.join(WEB, 'assets', 'camera-moves', m.asset)), `Missing ${m.asset}`);
    for (const v of m.variants) {
      assert.ok(v.cues.camera_movement, `${m.id}:${v.id}`);
      assert.equal(typeof v.cues.camera_direction, 'string', `${m.id}:${v.id}`);
    }
  }
});

test('SHOT_FIELDS camera suggestions match catalog and preserve all legacy movements & compositions', () => {
  const byKey = new Map(SHOT_FIELDS.map(f => [f.key, f.suggestions]));
  assert.deepEqual(byKey.get('composition'), CATALOG.compositionSuggestions);
  for (const legacy of ['Wide shot', 'Medium shot', 'Close-up', 'Extreme close-up']) {
    assert.ok(byKey.get('composition').includes(legacy), legacy);
  }
  assert.equal(byKey.get('shot_size').length, 10);
  for (const legacy of LEGACY_MOVEMENTS) {
    assert.ok(byKey.get('camera_movement').includes(legacy), `Missing legacy movement: ${legacy}`);
  }
});
```

Create `tests/python/test_camera_catalog.py`:
```python
import json
import subprocess
import unittest
from pathlib import Path

from h3_continuity import camera_catalog, h3_prompt_validate

ROOT = Path(__file__).resolve().parents[2]
LEGACY_MOVEMENTS = (
    "Zoom In", "Zoom Out", "Push In", "Pull Out", "Pan Left", "Pan Right",
    "Truck Left", "Truck Right", "Tilt Up", "Tilt Down", "Pedestal Up",
    "Pedestal Down", "Arc Shot", "Tracking Shot", "Static Shot",
    "Shake Slightly", "Shake Strongly", "POV", "Roll Clockwise",
    "Roll Counterclockwise", "Orbit", "Swoop", "Whip-pan", "Dive",
    "Barrel roll", "Handheld",
)


class CameraCatalogTest(unittest.TestCase):
    def test_counts_and_legacy_superset(self):
        cat = camera_catalog.load_camera_catalog()
        self.assertEqual(len(cat["framing"]), 55)
        self.assertEqual(len(cat["movements"]), 24)
        self.assertEqual(len(camera_catalog.framing_shot_size_suggestions()), 10)
        comps = camera_catalog.framing_composition_suggestions()
        for legacy in ("Wide shot", "Medium shot", "Close-up", "Extreme close-up"):
            self.assertIn(legacy, comps)
        moves = camera_catalog.camera_movement_suggestions()
        for legacy in LEGACY_MOVEMENTS:
            self.assertIn(legacy, moves)

    def test_zero_screen_fx_warnings_and_no_vague_camera_terms(self):
        cat = camera_catalog.load_camera_catalog()
        texts = list(cat["compositionSuggestions"])
        for p in cat["framing"]:
            texts.append(p["label"])
            texts.extend(p["cues"].values())
        for m in cat["movements"]:
            texts.append(m["label"])
            for v in m["variants"]:
                texts.append(v["label"])
                texts.extend(v["cues"].values())
                if v.get("rigPosition"):
                    texts.append(v["rigPosition"])
        warnings = h3_prompt_validate.lint_screen_fx(texts)
        self.assertEqual(warnings, [])
        joined = "\n".join(texts).lower()
        self.assertNotIn("dynamic camera", joined)
        self.assertNotIn("cinematic camera", joined)

    def test_js_and_python_suggestions_match_exactly(self):
        script = (
            "import {SHOT_FIELDS} from './web/h3c_prompt_fields.mjs';"
            "const m = Object.fromEntries(SHOT_FIELDS.filter(f => ['composition','shot_size','camera_movement'].includes(f.key)).map(f => [f.key, f.suggestions]));"
            "console.log(JSON.stringify(m));"
        )
        out = subprocess.check_output(["node", "--input-type=module", "-e", script], cwd=ROOT, text=True)
        js_map = json.loads(out)
        self.assertEqual(tuple(js_map["composition"]), camera_catalog.framing_composition_suggestions())
        self.assertEqual(tuple(js_map["shot_size"]), camera_catalog.framing_shot_size_suggestions())
        self.assertEqual(tuple(js_map["camera_movement"]), camera_catalog.camera_movement_suggestions())
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `node --test tests/js/camera_catalog.test.mjs` and `python -m unittest tests/python/test_camera_catalog.py -v`  
Expected: FAIL (`Cannot find module '.../web/h3c_camera_catalog.mjs'` and `ImportError: cannot import name 'camera_catalog'`).

- [ ] **Step 3: Copy the 55 framing `.webp` assets and 24 optimized movement `.gif` assets**

Copy `d:\development\rambrogi\work\shows\wizard\public\assets\camera-examples\*.webp` → `web/assets/camera-framing/` (55 files) and `C:\Users\ricar\.gemini\antigravity\brain\1cd945ff-b6f1-43c1-bd9e-dfbcae4f8555\scratch\camera-moves-gif\move-*.gif` → `web/assets/camera-moves/` (24 files). Verify zero non-asset docs or scripts are copied.

- [ ] **Step 4: Create `web/h3c_camera_catalog.mjs`, `h3_continuity/camera_catalog.py`, and wire `web/h3c_prompt_fields.mjs`**

1. Write `web/h3c_camera_catalog.mjs` as `export default <strict-JSON>;\n` with:
   - All 55 framing presets across the 5 tabs (`shot-size`, `angle-roll`, `lens-perspective`, `camera-height`, `composition`), `quickFramingIds` (9), `angleCrossListIds` (6), `lens-foreshortened-strike` labeled `"Foreshortened Strike Wide"` (no `"16mm"`), and clean H3 `cues` (`shot_size` from the 10 canonical scales, `composition`, `camera_position`, optional `depth_of_field`).
   - `compositionSuggestions` (~23 concise short tokens, strict superset of the 4 legacy composition suggestions, zero `SCREEN_FX_PATTERNS` hits).
   - All 24 movement archetypes across the 4 tabs (`core`, `tracking-aerial`, `arcs-kinetic`, `rigs-optical`), `quickMovementIds` (8), exact `variants` with `cues: { camera_movement, camera_direction }` and optional `rigPosition` per Section 5.3 of the spec.
2. Create `h3_continuity/camera_catalog.py` using `functools.lru_cache(maxsize=1)` and `json.loads` on `web/h3c_camera_catalog.mjs` (stripping `export default ` and trailing `;`), implementing `load_camera_catalog()`, `framing_shot_size_suggestions()`, `framing_composition_suggestions()`, and `camera_movement_suggestions()`.
3. Update `web/h3c_prompt_fields.mjs` to import `CAMERA_CATALOG` from `./h3c_camera_catalog.mjs?v=000000000000` (stamped via `node tools/module_versions.mjs --write`) and derive `SHOT_FIELDS` suggestions for `composition`, `shot_size`, and `camera_movement` identically to Python.

- [ ] **Step 5: Stamp module versions and run tests to verify PASS**

Run:
```sh
node tools/module_versions.mjs --write
node --test tests/js/camera_catalog.test.mjs tests/js/prompt_fields.test.mjs
python -m unittest tests/python/test_camera_catalog.py -v
```
Expected: All assertions PASS, 0 `lint_screen_fx` warnings, exact JS↔Python suggestion parity.

- [ ] **Step 6: Commit**

```bash
git add web/assets/camera-framing web/assets/camera-moves web/h3c_camera_catalog.mjs h3_continuity/camera_catalog.py web/h3c_prompt_fields.mjs tests/js/camera_catalog.test.mjs tests/python/test_camera_catalog.py
git commit -m "feat(camera): add shared framing/movement catalog and visual assets"
```

---

### Task 2: Backend AI Assist, Story Writer & Continuation Validator Lockstep

**Files:**
- Modify: `h3_continuity/field_assist.py:127-230`
- Modify: `h3_continuity/story_writer.py:485-493,3245-3252`
- Modify: `h3_continuity/h3_prompt_validate.py:724-730`
- Modify: `web/h3c_timeline_model.mjs:2114-2118`
- Test: `tests/python/test_field_assist.py`, `tests/python/test_prompt_fx_continuity.py`, `tests/js/prompt_fx_continuity.test.mjs` (or existing JS continuity test)

**Interfaces:**
- Consumes: `h3_continuity.camera_catalog.{framing_shot_size_suggestions, framing_composition_suggestions, camera_movement_suggestions}`.
- Produces:
  - `field_assist.FIELD_INSTRUCTIONS["composition"|"shot_size"|"camera_movement"]["suggestions"]` synced to `camera_catalog.py` at `scale="token"`.
  - `story_writer.ADVANCED_PROMPT_INSTRUCTIONS` item 5 reflecting the expanded canonical `composition`, `shot_size`, and `camera_movement` terms from `camera_catalog.py`.
  - Lockstep `_FRAMING_OPEN_TIERS` (Python) and `FRAMING_OPEN_TIERS` (JS) classifying all 10 canonical `shot_size` strings (`wide environment plate` → Tier 0, `full shot` → Tier 1).

- [ ] **Step 1: Write failing tests for Field Assist parity and 10-scale framing-tier classification**

1. Update `tests/python/test_field_assist.py` (`test_catalog_covers_all_48_canonical_fields`) to assert `composition`, `shot_size`, and `camera_movement` suggestions equal `camera_catalog.framing_composition_suggestions()`, `framing_shot_size_suggestions()`, and `camera_movement_suggestions()`, and assert `entry["scale"] == "token"` for all three.
2. Add a test in `tests/python/test_prompt_fx_continuity.py` asserting all 10 canonical `shot_size` strings resolve to their expected tier (`0`: `Extreme wide shot`, `Wide shot`, `Wide environment plate`; `1`: `Full shot`, `Medium wide shot`, `Medium shot`, `Medium close-up`; `2`: `Close-up`, `Extreme close-up`, `Macro shot (detail insert)`), and add the matching JS assertion in the JS continuity test file.
3. Add a test in `tests/python/test_camera_catalog.py` asserting `story_writer.ADVANCED_PROMPT_INSTRUCTIONS` includes key new creative movements (`Vertical Arc`, `Pendulum Swing`, `FPV Flythrough`, `Dolly Zoom`, `Mount Rig`, `Selfie Handheld`) and does not regress the forbidden-word rule.

- [ ] **Step 2: Run tests to verify they fail**

Run:
```sh
python -m unittest tests/python/test_field_assist.py tests/python/test_prompt_fx_continuity.py tests/python/test_camera_catalog.py -v
```
Expected: FAIL on old 4-item/26-item `FIELD_INSTRUCTIONS` tuples, missing `Wide environment plate`/`Full shot` tiers, and unupdated `ADVANCED_PROMPT_INSTRUCTIONS`.

- [ ] **Step 3: Implement Python & JS lockstep updates**

1. In `h3_continuity/field_assist.py`: import `camera_catalog` and pass `camera_catalog.framing_composition_suggestions()`, `camera_catalog.framing_shot_size_suggestions()`, and `camera_catalog.camera_movement_suggestions()` into `_spec(...)` for `"composition"`, `"shot_size"`, and `"camera_movement"`.
2. In `h3_continuity/story_writer.py`: build item 5 of `ADVANCED_PROMPT_INSTRUCTIONS` using `camera_catalog` tuples (keeping exact concrete-mechanics guidance and `"Never write vague 'dynamic camera' or 'cinematic camera'"`), and update the example JSON at line 3247 from `"Medium"` to `"Medium shot"`.
3. In `h3_continuity/h3_prompt_validate.py` (`_FRAMING_OPEN_TIERS`) and `web/h3c_timeline_model.mjs` (`FRAMING_OPEN_TIERS`): add `wide\s+environment\s+plate` to Tier 0 and `full\s+shot` to Tier 1 in both regexes.
4. Run `node tools/module_versions.mjs --write` since `web/h3c_timeline_model.mjs` changed.

- [ ] **Step 4: Run tests to verify PASS**

Run:
```sh
node tools/module_versions.mjs --check
node --test tests/js/*.test.mjs
python -m unittest tests/python/test_field_assist.py tests/python/test_prompt_fx_continuity.py tests/python/test_camera_catalog.py tests/python/test_story_writer.py -v
```
Expected: All PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/field_assist.py h3_continuity/story_writer.py h3_continuity/h3_prompt_validate.py web/h3c_timeline_model.mjs web/ tests/
git commit -m "feat(camera): sync AI field assist, story writer, and framing tiers with catalog"
```

---

### Task 3: Vanilla-DOM Visual Camera Picker Modal (`web/h3c_camera_picker.mjs`)

**Files:**
- Create: `web/h3c_camera_picker.mjs`
- Test: `tests/web/camera_picker.test.mjs`

**Interfaces:**
- Consumes: `web/h3c_camera_catalog.mjs` (`CAMERA_CATALOG`).
- Produces (`web/h3c_camera_picker.mjs`):
  - `export function computeCameraCuePatch({ framingId, movementId, variantId, includeRigPosition, existingCameraPosition }) -> Record<string, string>` — pure function computing the exact H3 cue delta map (`shot_size`, `composition`, `camera_position`, optional `depth_of_field`, `camera_movement`, `camera_direction`), applying the rig-position overlap rule and clearing `camera_direction: ''` on `Static Shot`.
  - `export function summarizeShotCamera(cues) -> { framing: string, movement: string, count: number }` — compact summary for the Shot card camera bar.
  - `export class CameraPickerModal`:
    - `constructor({ onApply, onClear, onClose })`
    - `open({ shotNumber, initialMode = 'framing', currentCues = {}, readOnly = false }) -> void`
    - `close() -> void`
    - `showError(message) -> void` (displays inline apply/conflict error without closing)
    - `destroy() -> void`
    - `root` (overlay DOM element appended to `document.body` while open, removed on close/destroy)

- [ ] **Step 1: Write failing unit tests in `tests/web/camera_picker.test.mjs`**

Test cases (all running under `node --test` + `tests/web/fake_dom.mjs`):
1. `computeCameraCuePatch` pure tests:
   - Framing only (`comp-ots-low`): writes `shot_size`, `composition`, `camera_position`, `depth_of_field`; leaves movement keys absent.
   - Movement + variant (`move-arc-180` + `arc-left`): writes `camera_movement: 'Arc Shot'`, `camera_direction: 'Curved arc circling left around the subject'`; leaves framing keys absent.
   - `move-static` clears `camera_direction: ''` without touching framing keys.
   - **Review Focus #1 (Rig overlap):** `move-selfie` with empty `existingCameraPosition` and no `framingId` auto-includes `camera_position`; with non-empty `existingCameraPosition` or paired `framingId` and `includeRigPosition: false`, preserves framing `camera_position`; with `includeRigPosition: true`, writes the rig `camera_position`.
2. `CameraPickerModal` DOM tests:
   - Opens to `Framing (55)` or `Movement & Shots (24)`, renders 55 framing cards / 24 movement cards, supports search filtering (`ots`, `pendulum`, `snorricam`) and category pills (including the 6 cross-listed angle presets in `Angle & Roll`).
   - Switching tabs preserves staged Framing + Movement selections; clicking a Direction/Variant chip updates the collapsible `Inspect cues` preview; clicking `Apply` calls `onApply(patch)` with the combined multi-cue patch and closes when `onApply` returns `{ ok: true }`, or stays open showing inline error when `onApply` returns `{ ok: false, error }`.
   - Double-clicking a card stages and applies immediately; pressing `Escape` closes without calling `onApply`.
   - **Review Focus #4 (Missing GIF fallback):** Firing `error` on a movement card's `<img>` replaces it with a `.h3cp-fallback` placeholder (`GIF pending`) without throwing and keeps card selection clickable.
   - Read-only mode disables `Apply` and `Clear camera`.

- [ ] **Step 2: Run test to verify it fails**

Run: `node --test tests/web/camera_picker.test.mjs`  
Expected: FAIL (`Cannot find module '../../web/h3c_camera_picker.mjs'`).

- [ ] **Step 3: Implement `web/h3c_camera_picker.mjs`**

Implement `computeCameraCuePatch`, `summarizeShotCamera`, and `CameraPickerModal` matching Studio's dark Operate palette (`#161920` / `#293545` / `#5b8fe8`, injected `<style id="h3cp-style">` with `.h3cp [hidden]{display:none!important}`), resolving `.webp` and `.gif` URLs via `new URL('./assets/...', import.meta.url).href`, graceful `onerror` fallback tile, collapsible `<details>` cue preview (`Writes N H3 cues: …` / `Inspect cues`), and full keyboard `Escape` / `Enter` support.

- [ ] **Step 4: Stamp module versions and run tests to verify PASS**

Run:
```sh
node tools/module_versions.mjs --write
node --test tests/web/camera_picker.test.mjs
```
Expected: All PASS.

- [ ] **Step 5: Commit**

```bash
git add web/h3c_camera_picker.mjs tests/web/camera_picker.test.mjs
git commit -m "feat(ui): add visual CameraPickerModal for framing and movement presets"
```

---

### Task 4: `PromptFormPanel` Integration (`web/h3c_prompt_form.mjs`)

**Files:**
- Modify: `web/h3c_prompt_form.mjs:1-56,108-131,390-481`
- Test: `tests/web/prompt_form.test.mjs`

**Interfaces:**
- Consumes: `CameraPickerModal`, `summarizeShotCamera` from `./h3c_camera_picker.mjs`.
- Produces:
  - Shot-card compact camera summary bar in `PromptFormPanel.shotDetails()` with `Pick camera` button (`aria-label="Pick camera for Shot N"`).
  - `Visual picker` button on `Advanced → Camera` shot header + inline `Browse framing` (`aria-label="Browse framing for Shot N"`) and `Browse moves` (`aria-label="Browse camera movement for Shot N"`) buttons in the label rows of `Composition` and `Camera movement`.
  - Atomic single-undo commit via `PromptFormPanel.applyCameraPatch(section, shot, patch)` delegating to `PromptFormPanel.applyBlockFields(..., { pinAdvanced: true })`.

- [ ] **Step 1: Write failing integration tests in `tests/web/prompt_form.test.mjs`**

Add tests pinning:
1. Shot card renders compact camera summary bar + `Pick camera for Shot 1` button; picking a Framing + Movement preset applies all cues atomically in **one** undo history step (`history.entries.length` increments by 1), auto-pins `Advanced` ON, updates the Shot card summary pills, and preserves all existing `aria-label` assertions in `prompt_form.test.mjs`.
2. `Advanced → Camera` exposes `Browse framing for Shot 1` (opens modal on Framing tab) and `Browse camera movement for Shot 1` (opens modal on Movement tab), and clearing camera cues via modal clears only camera cues cleanly.
3. **Review Focus #2 (Static Shot clears stale direction):** Starting with `Camera movement: Pan Left` + `Camera direction: Horizontal pivot left`, applying `Static Shot` removes `Camera direction:` from the prompt.
4. **Review Focus #3 (Guards):**
   - Read-only clip (`editor.readOnly = ['locked']`) disables picker buttons and prevents prompt mutation.
   - Unsaved invalid shot start draft blocks opening the picker and displays the existing draft message.
   - Mutating `editor.video().prompt` while the modal is open causes Apply to return `{ ok: false, error }` rendered inline in the modal without corrupting the prompt.
5. `PromptFormPanel.dispose()` / `destroy()` closes any open camera picker modal cleanly.

- [ ] **Step 2: Run test to verify it fails**

Run: `node --test tests/web/prompt_form.test.mjs`  
Expected: FAIL (`Pick camera for Shot 1` button not found).

- [ ] **Step 3: Integrate `CameraPickerModal` into `web/h3c_prompt_form.mjs`**

1. Import `{CameraPickerModal, summarizeShotCamera}` from `./h3c_camera_picker.mjs?v=000000000000`.
2. Add `openCameraPicker(section, shot, initialMode)` checking `this.editor.readOnly?.length` and `this.canLeave()`, reading the shot's current camera cues from `readPromptFields`, and opening a lazily-instantiated `CameraPickerModal` whose `onApply` calls `this.applyCameraPatch(section, shot, patch)`.
3. Implement `applyCameraPatch(section, shot, patch)`: builds minimal cue descriptors for the keys in `patch` (reading current values from `readPromptFields`) and delegates to `this.applyBlockFields(descriptors, proposalsMap, { pinAdvanced: true })`.
4. Render the compact `.h3pf-cam-bar` inside `shotDetails()` (preserving all existing controls/labels) and pass inline `actions` buttons (`Browse framing` / `Browse moves`) on `composition` and `camera_movement` in `cueField()` + `Visual picker` in `detailTab()` when `tab.key === 'detail_camera'`.
5. Close/destroy the modal in `dispose()` / `discardDrafts()`.

- [ ] **Step 4: Stamp module versions and run web + JS test suites**

Run:
```sh
node tools/module_versions.mjs --write
node tools/module_versions.mjs --check
node --test tests/web/camera_picker.test.mjs tests/web/prompt_form.test.mjs
```
Expected: All PASS, 0 stale `?v=` tags.

- [ ] **Step 5: Commit**

```bash
git add web/h3c_prompt_form.mjs web/ tests/web/prompt_form.test.mjs
git commit -m "feat(ui): wire visual camera picker into PromptFormPanel"
```

---

### Task 5: Docs, Skills Parity & Full Verification Gate

**Files:**
- Modify: `guide/build/prompts.md`
- Check / Modify (if camera vocabulary is enumerated): `skills/h3-continuity-editing/SKILL.md`, `skills/h3-continuity-story/SKILL.md`
- Create / Update: `docs/roadmap-discipline/phases/2026-12-21-visual-camera-picker.md`, `docs/roadmap-discipline/features.md`

**Interfaces:**
- Consumes: Final implemented catalog, UI triggers, and test suites from Tasks 1–4.
- Produces: Updated user guide + verified full test, guardrail, MCP adapter, module-version, and strict MkDocs build evidence.

- [ ] **Step 1: Update `guide/build/prompts.md` and check end-user skills**

1. Add a concise **Visual camera picker** subsection to `guide/build/prompts.md` explaining the 55 framing thumbnails (5 categories), 24 animated movement & creative-shot archetypes with direction chips, how picking fills multiple editable H3 cues (`Shot size`, `Composition`, `Camera position`, `Camera movement`, `Camera direction`, optional `Depth of field`) in one undo step, and how the rig-position overlap checkbox protects existing framing.
2. Inspect `skills/h3-continuity-editing/SKILL.md` and `skills/h3-continuity-story/SKILL.md`; update only if they enumerate outdated camera movement/shot-size lists.

- [ ] **Step 2: Run every required verification gate from `AGENTS.md`**

Run:
```sh
node tools/module_versions.mjs --check
node tests/run.mjs
python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v
uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site
git diff --check
```
Expected: Every command exits 0 with 0 failures, 0 warnings, and 0 stale module tags.

- [ ] **Step 3: Verify repo cleanliness (no Flow prompt docs or temp scripts tracked)**

Run: `git status -sb`  
Confirm zero Google Flow prompt markdown docs, zero MP4 files, and zero conversion scripts exist inside the repository.

- [ ] **Step 4: Commit docs & roadmap checkpoint**

```bash
git add guide/build/prompts.md skills/ docs/roadmap-discipline/
git commit -m "docs(prompts): document visual camera framing and movement picker"
```
