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
