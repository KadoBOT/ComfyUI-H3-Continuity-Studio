import ast
import copy
import json
import pathlib
import subprocess
import unittest

from h3_continuity import camera_catalog, prompt_spec


ROOT = pathlib.Path(__file__).resolve().parents[2]
GOLDEN = json.loads((ROOT / "tests" / "fixtures" / "prompt_spec_golden.json").read_text(encoding="utf-8"))
COMPILE_BY_ID = {case["id"]: case for case in GOLDEN["compile_cases"]}


class PromptSpecGoldenTests(unittest.TestCase):
    def test_golden_compile_parity(self):
        for case in GOLDEN["compile_cases"]:
            with self.subTest(case=case["id"]):
                spec = copy.deepcopy(COMPILE_BY_ID[case["spec_ref"]]["spec"] if "spec_ref" in case else case["spec"])
                compiled = prompt_spec.compile_prompt_spec(spec, carry_ms=case.get("carry_ms", 0))
                self.assertEqual(compiled, case["expected"])
                # Zero Key: Value cue leakage inside [Shot N]
                for line in compiled.splitlines():
                    if line.startswith("[Shot "):
                        for forbidden in ("Composition:", "Initial state:", "Camera movement:", "Lighting:", "End state:", "Dialogue:", "Scene sound:"):
                            self.assertNotIn(forbidden, line)

    def test_golden_raw_convert_parity(self):
        for case in GOLDEN["raw_convert_cases"]:
            with self.subTest(case=case["id"]):
                result = prompt_spec.raw_to_prompt_spec(case["raw_text"], carry_ms=case.get("carry_ms", 0))
                spec = result["prompt_spec"]
                checks = case["expected_checks"]
                self.assertEqual(spec["version"], 1)
                if "advanced" in checks:
                    self.assertEqual(spec["advanced"], checks["advanced"])
                if "mode" in checks:
                    self.assertEqual(spec["mode"], checks["mode"])
                if "alignment_len" in checks:
                    self.assertEqual(len(spec["alignment"]), checks["alignment_len"])
                if "sources" in checks:
                    self.assertEqual(spec["subject_definitions"][0]["sources"], checks["sources"])
                if "shot_count" in checks:
                    self.assertEqual(len(spec["shots"]), checks["shot_count"])
                if "shot1_action" in checks:
                    for key, expected in checks["shot1_action"].items():
                        self.assertEqual(spec["shots"][0]["action_chain"][key], expected)
                if "shot1_camera" in checks:
                    for key, expected in checks["shot1_camera"].items():
                        self.assertEqual(spec["shots"][0]["camera_chain"][key], expected)
                if "shot1_effect_count" in checks:
                    self.assertEqual(len(spec["shots"][0]["environment_feedback"]["effects"]), checks["shot1_effect_count"])
                if "shot1_dialogue_text" in checks:
                    self.assertEqual(spec["shots"][0]["dialogue"][0]["text"], checks["shot1_dialogue_text"])
                if "shot1_primary_action" in checks:
                    self.assertEqual(spec["shots"][0]["action_chain"]["primary_action"], checks["shot1_primary_action"])
                if "shot2_start_ms" in checks:
                    self.assertEqual(spec["shots"][1]["start_ms"], checks["shot2_start_ms"])
                if "shot2_transition" in checks:
                    self.assertEqual(spec["shots"][1]["transition"], checks["shot2_transition"])
                if "dropped_narratives" in checks:
                    self.assertEqual(result["dropped_narratives"], checks["dropped_narratives"])
                if "unparsed_prose_shots" in checks:
                    self.assertEqual(result["unparsed_prose_shots"], checks["unparsed_prose_shots"])
                self.assertEqual(result["compiled_prompt"], prompt_spec.compile_prompt_spec(spec))

    def test_golden_lint_parity(self):
        for case in GOLDEN["lint_cases"]:
            with self.subTest(case=case["id"]):
                warnings = prompt_spec.lint_prompt_spec(case["spec"])
                codes = [w["code"] for w in warnings]
                paths = [w["path"] for w in warnings]
                for code in case["expected_codes"]:
                    self.assertIn(code, codes)
                for path in case["expected_paths"]:
                    self.assertIn(path, paths)

    def test_continuing_clip_carry_ms_shifts_shot_clock_without_mutating_spec(self):
        spec = copy.deepcopy(COMPILE_BY_ID["base_two_shot_carry_0"]["spec"])
        out = prompt_spec.compile_prompt_spec(spec, carry_ms=500)
        self.assertIn("[Shot 2] At 00:03.000,", out)
        self.assertIn("[Shot 3] At 00:04.700,", out)
        self.assertEqual(spec["shots"][1]["start_ms"], 2500)
        self.assertEqual(spec["shots"][2]["start_ms"], 4200)

    def test_alignment_preamble_unheadered_and_preserves_base_mode(self):
        spec = copy.deepcopy(COMPILE_BY_ID["base_flf2va_alignment"]["spec"])
        out = prompt_spec.compile_prompt_spec(spec)
        self.assertTrue(out.startswith("How the reference pictures align"))
        self.assertNotIn("alignment:", out)
        self.assertIn("\n\nintegrated_multimodal_description:\n", out)
        self.assertNotIn("detailed_description:", out)

    def test_advanced_toggle_off_compiles_concise_without_mutating_stored_fields(self):
        spec = copy.deepcopy(COMPILE_BY_ID["nadia_ref2va_advanced"]["spec"])
        original_trigger = spec["shots"][0]["action_chain"]["trigger"]
        spec["advanced"] = False
        out = prompt_spec.compile_prompt_spec(spec)
        self.assertNotIn(original_trigger, out)
        self.assertEqual(spec["shots"][0]["action_chain"]["trigger"], original_trigger)
        spec["advanced"] = True
        self.assertEqual(prompt_spec.compile_prompt_spec(spec), COMPILE_BY_ID["nadia_ref2va_advanced"]["expected"])

    def test_all_53_catalog_movements_covered_in_camera_verb_and_participle_maps(self):
        catalog_moves = list(camera_catalog.camera_movement_suggestions())
        self.assertEqual(len(catalog_moves), 53)
        self.assertEqual(len(prompt_spec.CAMERA_VERB_MAP), 54)
        self.assertEqual(len(prompt_spec.CAMERA_PARTICIPLE_MAP), 54)
        self.assertEqual(set(prompt_spec.CAMERA_VERB_MAP), set(prompt_spec.CAMERA_PARTICIPLE_MAP))
        for move in catalog_moves:
            with self.subTest(move=move):
                self.assertIn(move, GOLDEN["catalog_movement_cases"])
                spec = prompt_spec.create_empty_prompt_spec()
                spec["shots"][0]["camera_chain"]["movement"] = move
                compiled = prompt_spec.compile_prompt_spec(spec)
                self.assertIn(GOLDEN["catalog_movement_cases"][move], compiled)

    def test_movement_axes_and_recipes_parity_across_catalog_python_and_js(self):
        cat = camera_catalog.load_camera_catalog()
        expected = {m["id"]: tuple(m["axes"]) for m in cat["movements"]}
        self.assertEqual(len(expected), 30)
        self.assertEqual(prompt_spec.MOVEMENT_AXES, expected)
        self.assertEqual(camera_catalog.movement_axes_map(), expected)
        for r in cat["comboRecipes"]:
            ok, reason = prompt_spec.can_combine_movements(r["primary"]["movementId"], r["secondary"]["movementId"])
            self.assertTrue(ok, f"{r['id']} rejected by prompt_spec: {reason}")
        # Verify ALL 900 pairwise can_combine_movements decisions match JS byte-for-byte
        script = """
import CAMERA_CATALOG from './web/h3c_camera_catalog.mjs';
import { MOVEMENT_AXES, canCombineMovements } from './web/h3c_prompt_spec.mjs';
const ids = CAMERA_CATALOG.movements.map((m) => m.id);
const pairs = {};
for (const a of ids) {
  for (const b of ids) {
    const res = canCombineMovements(a, b);
    pairs[`${a}::${b}`] = [res.ok, res.reason];
  }
}
process.stdout.write(JSON.stringify({ axes: MOVEMENT_AXES, pairs }));
"""
        proc = subprocess.run(["node", "--input-type=module", "-e", script], cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", check=True)
        js_data = json.loads(proc.stdout)
        self.assertEqual({k: tuple(v) for k, v in js_data["axes"].items()}, expected)
        for a in expected:
            for b in expected:
                py_res = list(prompt_spec.can_combine_movements(a, b))
                cat_res = list(camera_catalog.can_combine_movements(a, b))
                self.assertEqual(py_res, js_data["pairs"][f"{a}::{b}"], f"Py vs JS mismatch on {a} + {b}")
                self.assertEqual(py_res, cat_res, f"prompt_spec vs camera_catalog mismatch on {a} + {b}")

    def test_single_move_clause_lower_frozen_and_compound_lower_isolated(self):
        # Single-move shot with Title-Case catalog direction NOT in frozen _CLAUSE_STARTERS stays Title-Case
        single = prompt_spec.create_empty_prompt_spec()
        single["shots"][0]["camera_chain"].update({
            "movement_id": "move-fpv",
            "movement": "FPV Flythrough",
            "direction": "Fast banking agile flight weaving through obstacles toward the subject",
        })
        compiled_single = prompt_spec.compile_prompt_spec(single)
        self.assertIn(
            "The camera weaves in an FPV flythrough, Fast banking agile flight weaving through obstacles toward the subject.",
            compiled_single,
        )
        # Compound shot uses _compound_clause_lower so catalog directions lowercase smoothly
        self.assertIn(
            "The camera weaves in an FPV flythrough, fast banking agile flight weaving through obstacles toward the subject, while executing a continuous barrel roll, continuous 360-degree barrel roll along the lens axis, at fast speed with large amplitude.",
            prompt_spec.compile_prompt_spec(copy.deepcopy(COMPILE_BY_ID["compound_acrobatic_fpv"]["spec"])),
        )

    def test_compound_asymmetric_and_degenerate_cases(self):
        # 1. Feel-as-Primary auto-canonicalizes identically to Feel-as-Secondary
        feel_sec = prompt_spec.compile_prompt_spec(copy.deepcopy(COMPILE_BY_ID["compound_gritty_chase_feel"]["spec"]))
        feel_pri = prompt_spec.compile_prompt_spec(copy.deepcopy(COMPILE_BY_ID["compound_gritty_chase_feel_primary"]["spec"]))
        self.assertEqual(feel_pri, feel_sec)

        # 2. Moving Primary + Static Secondary suppresses "while adding static shot" and emits both lint codes
        spec_static_sec = prompt_spec.create_empty_prompt_spec()
        spec_static_sec["shots"][0]["camera_chain"].update({
            "movement_id": "move-push-pull",
            "movement": "Push In",
            "secondary_movement_id": "move-static",
            "secondary_movement": "Static Shot",
        })
        compiled_static_sec = prompt_spec.compile_prompt_spec(spec_static_sec)
        self.assertIn("The camera pushes in.", compiled_static_sec)
        self.assertNotIn("static shot", compiled_static_sec.lower())
        lint_codes = {w["code"] for w in prompt_spec.lint_prompt_spec(spec_static_sec)}
        self.assertTrue({"camera_axis_clash", "static_camera_motion_clash"}.issubset(lint_codes))

        # 3. Orphan secondary_direction with empty secondary_movement is ignored cleanly
        spec_orphan = prompt_spec.create_empty_prompt_spec()
        spec_orphan["shots"][0]["camera_chain"].update({
            "movement_id": "move-push-pull",
            "movement": "Push In",
            "secondary_direction": "Leftward drift",
        })
        compiled_orphan = prompt_spec.compile_prompt_spec(spec_orphan)
        self.assertIn("The camera pushes in.", compiled_orphan)
        self.assertNotIn("while adding", compiled_orphan)

        # 4. Incompatible catalog pair emits camera_axis_clash with exact tooltip reason
        spec_clash = prompt_spec.create_empty_prompt_spec()
        spec_clash["shots"][0]["camera_chain"].update({
            "movement_id": "move-orbit-360",
            "movement": "Orbit",
            "secondary_movement_id": "move-side-track",
            "secondary_movement": "Side Tracking",
        })
        warns = prompt_spec.lint_prompt_spec(spec_clash)
        clash = next((w for w in warns if w["code"] == "camera_axis_clash"), None)
        self.assertIsNotNone(clash)
        self.assertEqual(clash["path"], "shots[0].camera_chain.secondary_movement")
        self.assertIn("Both moves slide or orbit laterally", clash["message"])

    def test_validate_patch_sync_schema_and_story_reply(self):
        # Strict validation rejects bad version / speed / unknown keys / non-increasing start_ms
        with self.assertRaises(ValueError):
            prompt_spec.validate_prompt_spec({"version": 2, "shots": [{"number": 1}]})
        with self.assertRaises(ValueError):
            prompt_spec.validate_prompt_spec({"version": 1, "shots": []})
        with self.assertRaises(ValueError):
            prompt_spec.validate_prompt_spec({
                "version": 1,
                "shots": [{"number": 1, "camera_chain": {"speed": "hyper"}}],
            })
        with self.assertRaises(ValueError):
            prompt_spec.validate_prompt_spec({"version": 1, "bogus": True, "shots": [{"number": 1}]})
        # Permissive catalog IDs + case-insensitive speed/amplitude normalization
        valid = prompt_spec.validate_prompt_spec({
            "version": 1,
            "shots": [{
                "number": 1,
                "composition": {"framing_id": "future-custom-framing"},
                "camera_chain": {"movement_id": "future-rig", "variant_id": "v2", "speed": "Fast", "amplitude": "Large"},
            }],
        })
        self.assertEqual(valid["shots"][0]["camera_chain"]["speed"], "fast")
        self.assertEqual(valid["shots"][0]["camera_chain"]["amplitude"], "large")
        self.assertEqual(valid["shots"][0]["composition"]["framing_id"], "future-custom-framing")

        # patch_prompt_spec deep-merges without clobbering sibling fields
        base = copy.deepcopy(COMPILE_BY_ID["nadia_ref2va_advanced"]["spec"])
        patched = prompt_spec.patch_prompt_spec(base, {
            "shots": [{"number": 1, "camera_chain": {"speed": "Slow", "movement": "Crane Up"}}],
        })
        self.assertEqual(patched["shots"][0]["camera_chain"]["speed"], "slow")
        self.assertEqual(patched["shots"][0]["camera_chain"]["movement"], "Crane Up")
        self.assertEqual(patched["shots"][0]["camera_chain"]["subject_followed"], "<Subject 1>")

        # sync_timeline_prompts recompiles stale box & layer prompts and maintains requires
        tl = {
            "version": 1,
            "prompt": "",
            "requires": ["video-layers-1"],
            "boxes": [{
                "id": "b1",
                "frames": 48,
                "prompt": "STALE RAW TEXT",
                "prompt_spec": copy.deepcopy(COMPILE_BY_ID["base_flf2va_alignment"]["spec"]),
                "layers": [{
                    "id": "b1b",
                    "prompt": "STALE LAYER TEXT",
                    "prompt_spec": copy.deepcopy(COMPILE_BY_ID["static_camera_suppression"]["spec"]),
                }],
            }],
        }
        prompt_spec.sync_timeline_prompts(tl)
        self.assertIn(prompt_spec.FEATURE, tl["requires"])
        self.assertEqual(tl["boxes"][0]["prompt"], COMPILE_BY_ID["base_flf2va_alignment"]["expected"])
        self.assertEqual(tl["boxes"][0]["layers"][0]["prompt"], COMPILE_BY_ID["static_camera_suppression"]["expected"])

        # Removing prompt_spec prunes structured-prompts-1 from requires
        del tl["boxes"][0]["prompt_spec"]
        del tl["boxes"][0]["layers"][0]["prompt_spec"]
        prompt_spec.sync_timeline_prompts(tl)
        self.assertNotIn(prompt_spec.FEATURE, tl.get("requires", []))

        # Schema & from_story_reply helpers
        schema = prompt_spec.prompt_spec_json_schema(advanced=True, strict_llm=True)
        self.assertEqual(schema["type"], "object")
        self.assertFalse(schema["additionalProperties"])
        replied = prompt_spec.from_story_reply({
            "subject_definitions": [{"target": "<Subject 1>", "description": "Nadia", "sources": [{"slot": "image1", "role": "appearance"}]}],
            "summary": {"task_types": ["reference generation"], "text": "<Subject 1> walks across the plaza."},
            "shots": [
                {"number": 1, "start_seconds": 0, "action_chain": {"primary_action": "<Subject 1> crosses the plaza"}},
                {"number": 2, "start_seconds": 99, "transition": "cut", "action_chain": {"primary_action": "<Subject 1> pauses by the fountain"}},
            ],
            "overall_soundscape": "Soft footsteps.",
            "non_diegetic_music": "N/A",
        }, advanced=False, duration_s=4.0)
        self.assertEqual(replied["version"], 1)
        self.assertEqual(replied["shots"][1]["start_ms"], 3900)
        self.assertEqual(replied["non_diegetic_music"], "")

    def test_no_camera_catalog_import_in_prompt_spec_module(self):
        tree = ast.parse((ROOT / "h3_continuity" / "prompt_spec.py").read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported.add(node.module)
                imported.update(alias.name for alias in node.names)
        self.assertEqual(imported, {"copy", "re"})

    def test_cross_runtime_python_and_js_produce_identical_outputs(self):
        script = """
import fs from 'node:fs';
import { compilePromptSpec, rawToPromptSpec, lintPromptSpec } from './web/h3c_prompt_spec.mjs';
const g = JSON.parse(fs.readFileSync('./tests/fixtures/prompt_spec_golden.json', 'utf8'));
const byId = Object.fromEntries(g.compile_cases.map((c) => [c.id, c]));
const out = {
  compile: Object.fromEntries(g.compile_cases.map((c) => {
    const spec = structuredClone(c.spec_ref ? byId[c.spec_ref].spec : c.spec);
    return [c.id, compilePromptSpec(spec, { carryMs: c.carry_ms ?? 0 })];
  })),
  raw: Object.fromEntries(g.raw_convert_cases.map((c) => [c.id, rawToPromptSpec(c.raw_text, { carryMs: c.carry_ms ?? 0 })])),
  lint: Object.fromEntries(g.lint_cases.map((c) => [c.id, lintPromptSpec(c.spec)])),
};
process.stdout.write(JSON.stringify(out));
"""
        proc = subprocess.run(["node", "--input-type=module", "-e", script], cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", check=True)
        js_out = json.loads(proc.stdout)
        py_out = {
            "compile": {
                c["id"]: prompt_spec.compile_prompt_spec(
                    copy.deepcopy(COMPILE_BY_ID[c["spec_ref"]]["spec"] if "spec_ref" in c else c["spec"]),
                    carry_ms=c.get("carry_ms", 0),
                )
                for c in GOLDEN["compile_cases"]
            },
            "raw": {
                c["id"]: prompt_spec.raw_to_prompt_spec(c["raw_text"], carry_ms=c.get("carry_ms", 0))
                for c in GOLDEN["raw_convert_cases"]
            },
            "lint": {
                c["id"]: prompt_spec.lint_prompt_spec(c["spec"])
                for c in GOLDEN["lint_cases"]
            },
        }
        self.assertEqual(py_out["compile"], js_out["compile"])
        self.assertEqual(py_out["raw"], js_out["raw"])
        self.assertEqual(py_out["lint"], js_out["lint"])


if __name__ == "__main__":
    unittest.main()
