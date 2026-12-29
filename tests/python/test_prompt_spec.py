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

    def test_non_camera_field_camera_leak_detection_exclusions_false_positives_and_js_parity(self):
        # 1. Detect camera leaks across every non-camera field (top-level + per-shot), max 1 per path,
        #    while NOT double-reporting `summary` and NOT flagging `composition`, `camera_chain`, or `dialogue`.
        leaky = prompt_spec.create_empty_prompt_spec(advanced=True)
        leaky["style"] = "Low-angle wide shot cinematography with 35mm lens and heavy bokeh"
        leaky["summary"] = "A low-angle dolly zoom follows <Subject 1>."
        leaky["subject_definitions"] = [
            {
                "target": "<Subject 1>",
                "description": "Nadia framed in a tight close-up with shallow focus",
                "sources": [{"slot": "image1", "role": "appearance"}],
            },
        ]
        leaky["retention_analysis"] = [
            {
                "target": "<Subject 1>",
                "shots": [1],
                "scope": "",
                "relationship": "fully_preserved",
                "detail": "keep her face sharp with rack focus and background blur",
            },
        ]
        leaky["overall_soundscape"] = "Rain hisses as the camera glides past steel walls."
        leaky["non_diegetic_music"] = "Pulse swells on the crash zoom."
        s0 = leaky["shots"][0]
        s0["style"] = "Bird's-eye aesthetic with fisheye distortion"
        s0["composition"] = {
            "framing_id": "size-cu",
            "shot_size": "Close-up",
            "framing": "Low-angle over-the-shoulder close-up with 85mm lens",
        }
        s0["subject_state"] = {
            "summary": "<Subject 1> waits in an over-the-shoulder framing",
            "gaze": "Looks off-screen past the telephoto lens",
            "expression": "Calm despite the handheld camera",
            "breathing": "Steady during the crane up",
            "posture": "Framed in a cowboy shot",
            "hands": "Steady in the extreme close-up",
        }
        s0["action_chain"] = {
            "initial_state": "Begins in a static camera position",
            "trigger": "A whistle triggers a whip-pan across the hall",
            "primary_action": "<Subject 1> dashes forward as the camera dollies in with a 24mm lens",
            "additional_actions": ["She ducks under the boom as a slow tilt down follows"],
            "displacement": "Sprints sideways during side tracking",
            "contact_or_reaction": "Sparks scatter in bullet time",
            "final_state": "Freezes in a dutch angle",
        }
        s0["camera_chain"] = {
            "movement_id": "move-push-pull",
            "movement": "Push In",
            "position": "Eye-level camera vantage",
            "focus": "Rack focus onto her eyes",
            "depth_of_field": "Shallow depth of field with soft bokeh",
        }
        s0["environment_feedback"] = {
            "physical_response": "Mist drifts in the defocused background",
            "effects": [
                {
                    "trigger": "Sparks leap in a worm's-eye angle",
                    "effect": "Glowing embers with foreground blur",
                    "motion": "Swirling in an s-curve glide",
                    "response": "Softened into out-of-focus halos",
                },
            ],
        }
        s0["lighting"] = {
            "lighting": "Soft-focus sodium glow",
            "light_direction": "Overhead top-down view highlights",
            "colour_contrast": "Warm key with deep focus separation",
            "reflections": "Glinting in the macro lens",
            "atmosphere": "Haze builds creamy bokeh",
            "materials": "Velvet caught in sharp foreground focus",
        }
        s0["continuity"] = {
            "continuity": "Preserve exact eye-level framing and 360° orbit rhythm",
            "recovery": "Settles after the barrel roll",
        }
        s0["dialogue"] = [
            {
                "speakers": ["S1"],
                "identity": "<Subject 1>",
                "language": "English",
                "text": "Grab the 85mm lens for a close-up low-angle dolly zoom with bokeh and POV!",
                "delivery": "urgent",
            },
        ]
        s0["scene_sound"] = "Footsteps echo during the aerial flyover."

        warnings = prompt_spec.lint_prompt_spec(leaky)
        leaks = [w for w in warnings if w["code"] == "non_camera_field_camera_leak"]
        summary_leaks = [w for w in warnings if w["code"] == "summary_camera_leak"]
        self.assertEqual(len(summary_leaks), 1)
        leak_paths = [w["path"] for w in leaks]

        expected_paths = [
            "style",
            "subject_definitions[0].description",
            "retention_analysis[0].detail",
            "overall_soundscape",
            "non_diegetic_music",
            "shots[0].style",
            "shots[0].subject_state.summary",
            "shots[0].subject_state.gaze",
            "shots[0].subject_state.expression",
            "shots[0].subject_state.breathing",
            "shots[0].subject_state.posture",
            "shots[0].subject_state.hands",
            "shots[0].action_chain.initial_state",
            "shots[0].action_chain.trigger",
            "shots[0].action_chain.primary_action",
            "shots[0].action_chain.additional_actions[0]",
            "shots[0].action_chain.displacement",
            "shots[0].action_chain.contact_or_reaction",
            "shots[0].action_chain.final_state",
            "shots[0].environment_feedback.physical_response",
            "shots[0].environment_feedback.effects[0].trigger",
            "shots[0].environment_feedback.effects[0].effect",
            "shots[0].environment_feedback.effects[0].motion",
            "shots[0].environment_feedback.effects[0].response",
            "shots[0].lighting.lighting",
            "shots[0].lighting.light_direction",
            "shots[0].lighting.colour_contrast",
            "shots[0].lighting.reflections",
            "shots[0].lighting.atmosphere",
            "shots[0].lighting.materials",
            "shots[0].continuity.continuity",
            "shots[0].continuity.recovery",
            "shots[0].scene_sound",
        ]
        # Exact path coverage + at most 1 leak warning per path (e.g. `style` has 3 triggers -> 1 warning)
        self.assertEqual(leak_paths, expected_paths)
        self.assertNotIn("summary", leak_paths)
        for p in leak_paths:
            self.assertFalse(p.startswith("shots[0].composition"))
            self.assertFalse(p.startswith("shots[0].camera_chain"))
            self.assertFalse(p.startswith("shots[0].dialogue"))
        # Top-level warnings have shot=None, per-shot warnings have shot=1, every warning has match & message
        for w in leaks:
            self.assertEqual(w["severity"], "warning")
            self.assertTrue(w["match"])
            self.assertIn(f"'{w['match']}'", w["message"])
            if w["path"].startswith("shots[0]."):
                self.assertEqual(w["shot"], 1)
            else:
                self.assertIsNone(w["shot"])

        # 2. Zero false positives on normal scene prose
        clean = prompt_spec.create_empty_prompt_spec(advanced=True)
        clean["style"] = "Naturalistic twilight realism with soft warm glow"
        clean["subject_definitions"] = [
            {
                "target": "<Subject 1>",
                "description": "A watchmaker standing below a security camera on the wall",
                "sources": [{"slot": "image1", "role": "appearance"}],
            },
        ]
        clean["retention_analysis"] = [
            {
                "target": "<Subject 1>",
                "shots": [1],
                "scope": "",
                "relationship": "fully_preserved",
                "detail": "brass watch and wool coat remain consistent",
            },
        ]
        clean["overall_soundscape"] = "Low hum of a brass orrery and steady rain."
        clean["non_diegetic_music"] = "Low cello drone building slowly."
        cs = clean["shots"][0]
        cs["style"] = "Crisp evening atmosphere with gentle tungsten warmth"
        cs["subject_state"] = {
            "summary": "<Subject 1> focuses her gaze on the brass mechanism",
            "gaze": "Eyes steady on the ticking escapement",
            "expression": "Jaw set in tense focus",
            "breathing": "Slow measured breaths",
            "posture": "She tilts her head down over the workbench",
            "hands": "Fingers steady beside two shots of espresso",
        }
        cs["action_chain"] = {
            "initial_state": "A miniature planet orbits the brass sun on the orrery",
            "trigger": "The chime strikes midnight",
            "primary_action": "She pulls out a key from her waistcoat pocket",
            "additional_actions": ["She turns the brass lever smoothly"],
            "displacement": "Steps sideways past the oak table",
            "contact_or_reaction": "A security camera on the wall blinks once",
            "final_state": "She rests her hand on the open ledger",
        }
        cs["environment_feedback"] = {
            "physical_response": "Dust motes drift through a soft warm glow",
            "effects": [{"trigger": "Lamp switches on", "effect": "amber light spreads", "motion": "spilling over the desk", "response": "brass edges gleam"}],
        }
        cs["lighting"] = {
            "lighting": "Soft warm glow from a shaded desk lamp",
            "light_direction": "Overhead practical lamp angling down",
            "colour_contrast": "Amber brass against deep slate shadow",
            "reflections": "Warm glints across glass domes",
            "atmosphere": "Still dry air",
            "materials": "Brushed brass, aged oak, wool",
        }
        cs["continuity"] = {"continuity": "Keep ledger open to the same page", "recovery": "Settles calmly"}
        cs["scene_sound"] = "Crisp mechanical clicks and soft footsteps."
        clean_leaks = [w for w in prompt_spec.lint_prompt_spec(clean) if w["code"] == "non_camera_field_camera_leak"]
        self.assertEqual(clean_leaks, [])

        # 3. Cross-runtime Python <-> JS byte-for-byte parity (including apostrophe match "Bird's-eye")
        script = """
import { lintPromptSpec } from './web/h3c_prompt_spec.mjs';
const input = JSON.parse(process.argv[1]);
process.stdout.write(JSON.stringify({
  leaky: lintPromptSpec(input.leaky),
  clean: lintPromptSpec(input.clean),
}));
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script, json.dumps({"leaky": leaky, "clean": clean})],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        js_res = json.loads(proc.stdout)
        self.assertEqual(warnings, js_res["leaky"])
        self.assertEqual(prompt_spec.lint_prompt_spec(clean), js_res["clean"])

    def test_format_prompt_spec_path_python_js_parity(self):
        spec = prompt_spec.create_empty_prompt_spec(advanced=True)
        spec["subject_definitions"] = [
            {"target": "<Subject 1>", "description": "Nadia", "sources": []},
            {"target": "", "description": "Unnamed subject", "sources": []},
        ]
        spec["retention_analysis"] = [
            {"target": "<Subject 1>", "shots": [1], "scope": "", "relationship": "fully_preserved", "detail": "keep coat"},
            {"target": "", "shots": [1], "scope": "", "relationship": "fully_preserved", "detail": "no target"},
        ]

        cases = [
            # Empty / null / non-string fallbacks
            ("", spec, "Prompt"),
            (None, spec, "Prompt"),
            # Top-level labels
            ("style", spec, "Clip style"),
            ("summary", spec, "Summary"),
            ("overall_soundscape", spec, "Soundscape"),
            ("non_diegetic_music", spec, "Background music"),
            # Subject definitions: in-bounds, empty target, out-of-bounds, null spec
            ("subject_definitions[0].description", spec, "Subjects & references · <Subject 1> description"),
            ("subject_definitions[1].description", spec, "Subjects & references · Subject 2 description"),
            ("subject_definitions[5].description", spec, "Subjects & references · Subject 6 description"),
            ("subject_definitions[0].description", None, "Subjects & references · Subject 1 description"),
            # Retention analysis: in-bounds, empty target, out-of-bounds, null spec
            ("retention_analysis[0].detail", spec, "Reference retention · <Subject 1> details"),
            ("retention_analysis[1].detail", spec, "Reference retention · Entry 2 details"),
            ("retention_analysis[4].detail", spec, "Reference retention · Entry 5 details"),
            ("retention_analysis[0].detail", None, "Reference retention · Entry 1 details"),
            # Shot basic & detail fields across categories
            ("shots[0].style", spec, "Shot 1 · Style"),
            ("shots[0].scene_sound", spec, "Shot 1 · Scene sound"),
            ("shots[0].composition.shot_size", spec, "Shot 1 · Shot size"),
            ("shots[0].composition.framing", spec, "Shot 1 · Composition"),
            ("shots[0].camera_chain.position", spec, "Shot 1 · Camera position"),
            ("shots[0].camera_chain.movement", spec, "Shot 1 · Camera movement"),
            ("shots[0].camera_chain.direction", spec, "Shot 1 · Camera direction"),
            ("shots[0].camera_chain.secondary_movement", spec, "Shot 1 · Secondary movement"),
            ("shots[0].camera_chain.secondary_direction", spec, "Shot 1 · Secondary direction"),
            ("shots[0].camera_chain.speed", spec, "Shot 1 · Camera speed"),
            ("shots[0].camera_chain.amplitude", spec, "Shot 1 · Camera amplitude"),
            ("shots[0].camera_chain.subject_followed", spec, "Shot 1 · Camera subject"),
            ("shots[0].camera_chain.focus", spec, "Shot 1 · Focus"),
            ("shots[0].camera_chain.depth_of_field", spec, "Shot 1 · Depth of field"),
            ("shots[0].subject_state.summary", spec, "Shot 1 · Subject / Scene"),
            ("shots[0].subject_state.gaze", spec, "Shot 1 · Gaze"),
            ("shots[0].subject_state.expression", spec, "Shot 1 · Expression"),
            ("shots[0].subject_state.breathing", spec, "Shot 1 · Breathing"),
            ("shots[0].subject_state.posture", spec, "Shot 1 · Posture"),
            ("shots[0].subject_state.hands", spec, "Shot 1 · Hands"),
            ("shots[0].action_chain.initial_state", spec, "Shot 1 · Initial state"),
            ("shots[0].action_chain.trigger", spec, "Shot 1 · Trigger"),
            ("shots[0].action_chain.primary_action", spec, "Shot 1 · Main Action"),
            ("shots[0].action_chain.additional_actions[0]", spec, "Shot 1 · Action 2"),
            ("shots[1].action_chain.additional_actions[2]", spec, "Shot 2 · Action 4"),
            ("shots[0].action_chain.displacement", spec, "Shot 1 · Displacement / momentum"),
            ("shots[0].action_chain.contact_or_reaction", spec, "Shot 1 · Contact or reaction"),
            ("shots[0].action_chain.final_state", spec, "Shot 1 · Final state"),
            ("shots[0].environment_feedback.physical_response", spec, "Shot 1 · Physical response"),
            # Effects: .effect vs trigger / motion / response
            ("shots[0].environment_feedback.effects[0].effect", spec, "Shot 1 · Effect 1"),
            ("shots[0].environment_feedback.effects[0].trigger", spec, "Shot 1 · Effect 1 trigger"),
            ("shots[0].environment_feedback.effects[1].motion", spec, "Shot 1 · Effect 2 motion"),
            ("shots[1].environment_feedback.effects[0].response", spec, "Shot 2 · Effect 1 response"),
            # Lighting & continuity
            ("shots[0].lighting.lighting", spec, "Shot 1 · Lighting"),
            ("shots[0].lighting.light_direction", spec, "Shot 1 · Light direction"),
            ("shots[0].lighting.colour_contrast", spec, "Shot 1 · Colour and contrast"),
            ("shots[0].lighting.reflections", spec, "Shot 1 · Reflections"),
            ("shots[0].lighting.atmosphere", spec, "Shot 1 · Atmosphere"),
            ("shots[0].lighting.materials", spec, "Shot 1 · Materials"),
            ("shots[0].continuity.continuity", spec, "Shot 1 · Continuity"),
            ("shots[0].continuity.recovery", spec, "Shot 1 · Recovery"),
            # Dialogue: identity / delivery / text
            ("shots[0].dialogue[0].identity", spec, "Shot 1 · Dialogue 1 speaker"),
            ("shots[0].dialogue[0].delivery", spec, "Shot 1 · Dialogue 1 delivery"),
            ("shots[1].dialogue[2].text", spec, "Shot 2 · Dialogue 3 words"),
            # Unknown shot subfield & unknown top-level path
            ("shots[2].future_field.nested", spec, "Shot 3"),
            ("unknown_top_level.path", spec, "unknown_top_level.path"),
        ]

        py_results = [prompt_spec.format_prompt_spec_path(p, s) for p, s, _ in cases]
        expected = [exp for _, _, exp in cases]
        self.assertEqual(py_results, expected)

        script = """
import fs from 'node:fs';
import { formatPromptSpecPath } from './web/h3c_prompt_spec.mjs';
const inputs = JSON.parse(fs.readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(inputs.map(([p, s]) => formatPromptSpecPath(p, s))));
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            input=json.dumps([[p, s] for p, s, _ in cases]),
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        js_results = json.loads(proc.stdout)
        self.assertEqual(py_results, js_results)


if __name__ == "__main__":
    unittest.main()
