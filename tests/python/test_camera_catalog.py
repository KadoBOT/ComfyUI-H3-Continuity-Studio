"""Unit tests for shared camera catalog and JS/Python parity."""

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


VALID_AXES = frozenset({
    "lock", "z_depth", "x_lateral", "y_vertical",
    "yaw", "pitch", "roll", "zoom", "feel", "rig_attached",
})


class CameraCatalogTest(unittest.TestCase):
    def test_camera_catalog_30_moves_assets_and_zero_flow_artifacts(self):
        cat = camera_catalog.load_camera_catalog()
        self.assertEqual(len(cat["framing"]), 55)
        self.assertEqual(len(cat["movements"]), 30)
        self.assertEqual(
            [t["id"] for t in cat["movementTabs"]],
            ["linear", "vertical-aerial", "arcs-paths", "head-rotation", "optical-rigs"],
        )
        self.assertEqual(len(camera_catalog.framing_shot_size_suggestions()), 10)
        comps = camera_catalog.framing_composition_suggestions()
        for legacy in ("Wide shot", "Medium shot", "Close-up", "Extreme close-up"):
            self.assertIn(legacy, comps)
        moves = camera_catalog.camera_movement_suggestions()
        self.assertEqual(len(moves), 53)
        for legacy in LEGACY_MOVEMENTS:
            self.assertIn(legacy, moves)
        for added in (
            "Snap Zoom", "Reverse Orbit", "Wide Selfie Handheld",
            "Ground Skim Forward", "Ground Skim Backward",
            "Push Past", "Push Through",
            "Lateral Reveal Left", "Lateral Reveal Right",
            "S-Curve Glide", "Bullet Time", "Counter-Motion",
        ):
            self.assertIn(added, moves)

        moves_dir = ROOT / "web" / "assets" / "camera-moves"
        disk_files = list(moves_dir.iterdir())
        self.assertEqual(len([p for p in disk_files if p.suffix == ".gif"]), 30)
        self.assertEqual([p for p in disk_files if p.suffix != ".gif"], [])
        for m in cat["movements"]:
            axes = m.get("axes")
            self.assertTrue(isinstance(axes, list) and len(axes) >= 1, m["id"])
            for ax in axes:
                self.assertIn(ax, VALID_AXES, m["id"])
            self.assertTrue((moves_dir / m["asset"]).is_file(), f"Missing {m['asset']}")

    def test_all_12_combo_recipes_valid_and_compatible(self):
        recipes = camera_catalog.combo_recipes()
        self.assertEqual(len(recipes), 12)
        cat = camera_catalog.load_camera_catalog()
        by_id = {m["id"]: m for m in cat["movements"]}
        for r in recipes:
            with self.subTest(recipe=r["id"]):
                m1 = by_id[r["primary"]["movementId"]]
                m2 = by_id[r["secondary"]["movementId"]]
                self.assertTrue(any(v["id"] == r["primary"]["variantId"] for v in m1["variants"]))
                self.assertTrue(any(v["id"] == r["secondary"]["variantId"] for v in m2["variants"]))
                ok, reason = camera_catalog.can_combine_movements(m1["id"], m2["id"])
                self.assertTrue(ok, f"{r['id']} failed compatibility: {reason}")
                self.assertEqual(reason, "")

    def test_can_combine_movements_rules_and_reasons(self):
        self.assertEqual(camera_catalog.can_combine_movements("move-orbit-360", "move-orbit-360"), (False, "Already selected as primary move"))
        self.assertEqual(camera_catalog.can_combine_movements("move-static", "move-pan"), (False, "Static lock cannot combine with motion"))
        self.assertEqual(camera_catalog.can_combine_movements("move-pan", "move-static"), (False, "Static lock cannot combine with motion"))
        self.assertEqual(camera_catalog.can_combine_movements("move-pov", "move-mount-rig"), (False, "Only one body-mounted rig allowed"))
        self.assertEqual(camera_catalog.can_combine_movements("move-mount-rig", "move-drone"), (False, "Attached rig cannot fly independently"))
        self.assertEqual(camera_catalog.can_combine_movements("move-crane", "move-pov"), (False, "Attached rig cannot fly independently"))
        self.assertEqual(camera_catalog.can_combine_movements("move-pov", "move-handheld"), (True, ""))
        self.assertEqual(camera_catalog.can_combine_movements("move-selfie", "move-handheld"), (False, "Already has handheld camera feel"))
        self.assertEqual(camera_catalog.can_combine_movements("move-selfie", "move-roll"), (True, ""))
        self.assertEqual(camera_catalog.can_combine_movements("move-push-pull", "move-ground-skim"), (False, "Both moves travel forward/back"))
        self.assertEqual(camera_catalog.can_combine_movements("move-orbit-360", "move-side-track"), (False, "Both moves slide or orbit laterally"))
        self.assertEqual(camera_catalog.can_combine_movements("move-crane", "move-pedestal"), (False, "Both moves change camera height"))
        self.assertEqual(camera_catalog.can_combine_movements("move-pan", "move-whip-pan"), (False, "Both moves rotate horizontally"))
        self.assertEqual(camera_catalog.can_combine_movements("move-tilt", "move-vertical-arc"), (False, "Both moves tilt up/down"))
        self.assertEqual(camera_catalog.can_combine_movements("move-dolly-zoom", "move-zoom"), (False, "Both moves change optical zoom"))
        self.assertEqual(camera_catalog.can_combine_movements("move-dolly-zoom", "move-roll"), (True, ""))
        self.assertEqual(camera_catalog.can_combine_movements("move-fpv", "move-roll"), (True, ""))
        self.assertEqual(camera_catalog.can_combine_movements("move-orbit-360", "move-crane"), (True, ""))

    def test_zero_screen_fx_warnings_and_no_vague_camera_terms(self):
        cat = camera_catalog.load_camera_catalog()
        texts = list(cat["compositionSuggestions"])
        for p in cat["framing"]:
            texts.append(p["label"])
            texts.extend(p["cues"].values())
        for m in cat["movements"]:
            texts.append(m["label"])
            texts.append(m["says"])
            texts.append(m["use"])
            for v in m["variants"]:
                texts.append(v["label"])
                texts.extend(v["cues"].values())
                if v.get("rigPosition"):
                    texts.append(v["rigPosition"])
        for r in cat.get("comboRecipes", []):
            texts.append(r["label"])
            texts.append(r["says"])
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

    def test_story_writer_advanced_instructions_surface_expanded_camera_vocabulary(self):
        from tests.continuity_support import enable_comfy_cpu
        enable_comfy_cpu()
        from h3_continuity import story_writer
        text = story_writer.ADVANCED_PROMPT_INSTRUCTIONS
        for term in ("Vertical Arc", "Pendulum Swing", "FPV Flythrough", "Dolly Zoom", "Mount Rig", "Selfie Handheld", "Medium close-up"):
            self.assertIn(term, text, f"Missing {term!r} in ADVANCED_PROMPT_INSTRUCTIONS")
        self.assertIn('Never write vague "dynamic camera" or "cinematic camera"', text)


if __name__ == "__main__":
    unittest.main()
