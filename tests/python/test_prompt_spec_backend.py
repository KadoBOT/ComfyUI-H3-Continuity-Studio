"""Backend integration tests for prompt_spec v1 (Task 2):
timeline, layers, project_store, agent_api/projects, Managed API contracts & conflict guard,
timeline_prepare semantic_boxes mutual exclusion, story_bible, still_continuity, and prompt_fields.
"""

import copy
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    h3_prompt_ir,
    layers,
    long_merge,
    project_store,
    prompt_fields,
    prompt_spec,
    still_continuity,
    still_prompt_preparation,
    stills,
    story_bible,
    timeline as rules,
    timeline_node,
    timeline_prepare,
)
from h3_continuity.agent_api import projects as agent_projects  # noqa: E402
from h3_continuity.timeline_api import contracts, service  # noqa: E402


def _make_nadia_spec(*, advanced=True):
    return {
        "version": 1,
        "advanced": advanced,
        "mode": "auto",
        "task_types": ["reference generation"],
        "subject_definitions": [
            {
                "target": "<Subject 1>",
                "description": "Nadia in a navy jacket",
                "sources": [{"slot": "image1", "role": "appearance"}],
            }
        ],
        "summary": "<Subject 1> bolts down a rain-slicked alley.",
        "retention_analysis": [
            {
                "target": "<Subject 1>",
                "shots": [1],
                "scope": "",
                "relationship": "fully_preserved",
                "detail": "face and jacket consistent",
            }
        ],
        "alignment": [],
        "style": "Live-action night cinematography",
        "shots": [
            {
                "number": 1,
                "start_ms": 0,
                "transition": "",
                "style": "",
                "composition": {
                    "framing_id": "comp-low-3-4",
                    "shot_size": "Medium wide shot",
                    "framing": "Low three-quarter framing",
                },
                "subject_state": {
                    "summary": "<Subject 1> crouched behind a dumpster",
                    "gaze": "",
                    "expression": "",
                    "breathing": "",
                    "posture": "",
                    "hands": "",
                },
                "action_chain": {
                    "initial_state": "<Subject 1> holds motionless behind the steel dumpster",
                    "trigger": "A red beam clips the dumpster rim",
                    "primary_action": "<Subject 1> lunges forward into a sprint",
                    "additional_actions": [],
                    "displacement": "She drives three paces down the wet alley",
                    "contact_or_reaction": "Boots splash through a puddle",
                    "final_state": "<Subject 1> crouches behind a corrugated archway looking back",
                },
                "camera_chain": {
                    "movement_id": "move-side-track",
                    "variant_id": "side-track",
                    "position": "Low near the wet asphalt",
                    "movement": "Side Tracking",
                    "direction": "right-to-left alongside her sprint",
                    "speed": "fast",
                    "amplitude": "large",
                    "subject_followed": "<Subject 1>",
                    "focus": "Crisp on <Subject 1>",
                    "depth_of_field": "Moderate shallow depth of field",
                },
                "environment_feedback": {"physical_response": "Puddle spray arcs sideways", "effects": []},
                "lighting": {
                    "lighting": "Dim sodium spill and crimson drone beams",
                    "light_direction": "",
                    "colour_contrast": "",
                    "reflections": "",
                    "atmosphere": "",
                    "materials": "",
                },
                "continuity": {"continuity": "Matches wet alley floor", "recovery": "Fluid stop behind archway"},
                "dialogue": [],
                "scene_sound": "Boot splashes and twin rotor hum",
            }
        ],
        "overall_soundscape": "Night rain and drone rotors.",
        "non_diegetic_music": "",
    }


def _make_two_shot_spec():
    spec = prompt_spec.create_empty_prompt_spec(advanced=False)
    spec["shots"] = [
        {
            **spec["shots"][0],
            "number": 1,
            "start_ms": 0,
            "action_chain": {**spec["shots"][0]["action_chain"], "primary_action": "A barista pours espresso"},
        },
        {
            **spec["shots"][0],
            "number": 2,
            "start_ms": 2500,
            "transition": "cut",
            "action_chain": {**spec["shots"][0]["action_chain"], "primary_action": "The barista lifts the cup"},
        },
    ]
    return spec


class PromptSpecBackendTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        root = Path(self.tmpdir.name)
        self.addCleanup(mock.patch.stopall)
        mock.patch("folder_paths.get_system_user_directory", side_effect=lambda name: str(root / name)).start()
        mock.patch("folder_paths.get_user_directory", return_value=str(root / "user")).start()
        mock.patch("folder_paths.get_output_directory", return_value=str(root / "output")).start()
        mock.patch("h3_continuity.nodes.sequences_root", return_value=str(root / "output" / "h3_sequences")).start()

    def test_parse_requires_feature_flag_and_authoritatively_recompiles_stale_prompt(self):
        spec = _make_nadia_spec()
        missing_flag = {
            "version": 1,
            "prompt": "",
            "boxes": [{"id": "b1", "frames": 48, "prompt": "STALE HAND EDITED TEXT", "prompt_spec": spec}],
        }
        with self.assertRaisesRegex(ValueError, "structured-prompts-1"):
            rules.parse(json.dumps(missing_flag))

        valid_doc = {**missing_flag, "requires": [prompt_spec.FEATURE]}
        parsed = rules.parse(json.dumps(valid_doc))
        expected = prompt_spec.compile_prompt_spec(spec)
        self.assertEqual(parsed.boxes[0].prompt, expected)
        self.assertIsNotNone(parsed.boxes[0].prompt_spec)
        self.assertNotIn("STALE HAND EDITED TEXT", parsed.boxes[0].prompt)

    def test_layer_prompt_spec_validates_and_recompiles_in_view(self):
        spec_main = _make_two_shot_spec()
        spec_layer = _make_nadia_spec(advanced=False)
        doc = {
            "version": 1,
            "prompt": "",
            "requires": [layers.FEATURE, prompt_spec.FEATURE],
            "boxes": [{
                "id": "b1",
                "frames": 48,
                "prompt": "STALE MAIN",
                "prompt_spec": spec_main,
                "layers": [{
                    "id": "b1b",
                    "prompt": "STALE LAYER",
                    "prompt_spec": spec_layer,
                }],
                "switch": {"cuts": [{"at": 24, "to": "b1b"}], "fade": 4, "sound": "screen"},
            }],
        }
        parsed = rules.parse(json.dumps(doc))
        layer = parsed.layers["b1"][0]
        self.assertEqual(layer["prompt"], prompt_spec.compile_prompt_spec(spec_layer))
        self.assertIsNotNone(layer["prompt_spec"])
        layer_view = layers.view(parsed, 0, layer)
        self.assertEqual(layer_view.boxes[0].prompt, prompt_spec.compile_prompt_spec(spec_layer))
        self.assertEqual(layer_view.boxes[0].prompt_spec, layer["prompt_spec"])

        # Without structured-prompts-1, layer prompt_spec is rejected
        bad_doc = copy.deepcopy(doc)
        bad_doc["requires"] = [layers.FEATURE]
        del bad_doc["boxes"][0]["prompt_spec"]
        with self.assertRaisesRegex(ValueError, "structured-prompts-1"):
            rules.parse(json.dumps(bad_doc))

    def test_assemble_prompt_applies_live_carry_ms_for_continuing_clip(self):
        spec = _make_two_shot_spec()
        doc = {
            "version": 1,
            "prompt": "",
            "requires": [prompt_spec.FEATURE],
            "boxes": [
                {"id": "b1", "frames": 48, "prompt": "Opening scene.", "cut": True},
                {"id": "b2", "frames": 72, "prompt": "", "prompt_spec": spec, "cut": False},
            ],
        }
        parsed = rules.parse(json.dumps(doc))
        # context=12 frames at 24 fps -> carry_ms=500 -> Shot 2 shifts 00:02.500 -> 00:03.000
        assembled = rules.assemble_prompt(parsed, 1, context=12)
        self.assertIn("[Shot 2] At 00:03.000,", assembled)
        self.assertEqual(parsed.boxes[1].prompt_spec["shots"][1]["start_ms"], 2500)

        plan = rules.plan_box(parsed, 1, 12, True, 768, 448, "match", {}, {})
        self.assertIn("[Shot 2] At 00:03.000,", plan.prompt)

    def test_join_prompts_handles_alignment_and_summary_without_subject_definitions(self):
        # 1. Alignment preamble in Base mode
        align_spec = prompt_spec.create_empty_prompt_spec()
        align_spec["alignment"] = ["How the reference pictures align with the target video — @image1 aligns with 0.00s."]
        align_spec["shots"][0]["action_chain"]["primary_action"] = "A skiff drifts across the harbor"
        compiled_align = prompt_spec.compile_prompt_spec(align_spec)
        joined_align = rules.join_prompts("Crisp coastal light.", compiled_align)
        self.assertIn("Crisp coastal light.\n[Shot 1]", joined_align)

        # 2. Summary-only Ref2VA prompt (no subject_definitions:)
        summary_spec = prompt_spec.create_empty_prompt_spec()
        summary_spec["summary"] = "Rain sweeps over the quiet courtyard."
        summary_spec["shots"][0]["action_chain"]["primary_action"] = "Raindrops dimple the stone basin"
        compiled_sum = prompt_spec.compile_prompt_spec(summary_spec)
        self.assertTrue(compiled_sum.startswith("summary:\n"))
        joined_sum = rules.join_prompts("Soft natural twilight.", compiled_sum)
        self.assertIn("Soft natural twilight.\n[Shot 1]", joined_sum)

    def test_semantic_boxes_mutually_exclusive_with_box_prompt_spec(self):
        spec = _make_two_shot_spec()
        line = {
            "version": 1,
            "prompt": "",
            "requires": [prompt_spec.FEATURE],
            "boxes": [{"id": "b1", "frames": 48, "prompt": "", "prompt_spec": spec}],
        }
        parsed = rules.parse(json.dumps(line))
        entries = {"b1": {"version": 1, "prompt": {"style": "clean", "speakers": [], "shots": [], "overall_soundscape": "N/A", "non_diegetic_music": "N/A"}}}
        with self.assertRaisesRegex(ValueError, "mutually exclusive|prompt_spec"):
            timeline_prepare.semantic_for(entries, line, parsed, {"context_frames": 12}, set(), set())

    def test_project_store_and_agent_save_sync_prompts_and_requires(self):
        spec = _make_two_shot_spec()
        expected = prompt_spec.compile_prompt_spec(spec)
        # 1. project_store.save_current (backing POST /h3c/projects/{id}/save)
        tl = {
            "version": 1,
            "prompt": "",
            "boxes": [{"id": "b1", "frames": 48, "prompt": "STALE", "prompt_spec": spec}],
        }
        project_store.save_current("proj-ps", title="Test", sequence="seq-ps", timeline=tl)
        loaded = project_store.load_current("proj-ps")
        self.assertIn(prompt_spec.FEATURE, loaded["timeline"]["requires"])
        self.assertEqual(loaded["timeline"]["boxes"][0]["prompt"], expected)

        # 2. agent_api/projects.save (backing POST /h3c/agent/projects/save)
        target = {"kind": "native", "project_id": "proj-ps", "timeline_node": "2"}
        before = agent_projects.read(target)
        doc = json.loads(before["document_json"])
        doc["timeline"]["boxes"][0]["prompt_spec"]["shots"][0]["action_chain"]["primary_action"] = "The barista steams milk"
        doc["timeline"]["boxes"][0]["prompt"] = "OUTDATED"
        doc["timeline"].pop("requires", None)
        after = agent_projects.save(target, before["revision"], doc)
        saved_tl = json.loads(after["document_json"])["timeline"]
        self.assertIn(prompt_spec.FEATURE, saved_tl["requires"])
        self.assertIn("The barista steams milk.", saved_tl["boxes"][0]["prompt"])
        self.assertNotIn("OUTDATED", saved_tl["boxes"][0]["prompt"])

    def test_managed_api_put_rejects_conflicting_raw_prompt_on_structured_box_and_allows_idempotent_match(self):
        spec = _make_two_shot_spec()
        compiled = prompt_spec.compile_prompt_spec(spec)
        current_tl = {
            "version": 1,
            "prompt": "",
            "requires": [prompt_spec.FEATURE],
            "boxes": [{"id": "b1", "frames": 48, "prompt": compiled, "prompt_spec": spec}],
        }
        current_project = {
            "api_version": 1, "id": "proj_1", "revision": 1, "name": "Test", "sequence": "api_seq_1",
            "profile": "native-turbo4", "profile_sha256": "abc", "created": "2026-12-21T00:00:00",
            "active_job": None, "timeline": current_tl, "settings": {}, "assets": [],
            "prepared": {"timeline": current_tl, "settings": {}, "boxes": [], "fingerprint": "fp"},
        }
        fake_records = mock.MagicMock()
        fake_records.get_project.return_value = current_project
        fake_records.update_project.side_effect = lambda pid, body, prepared, rev: {
            **current_project, "revision": rev + 1, "timeline": body["timeline"],
        }
        fake_profiles = mock.MagicMock()
        fake_profiles.get.return_value = {"id": "native-turbo4"}
        fake_profiles.prepare.return_value = current_project["prepared"]
        fake_assets = mock.MagicMock()
        fake_assets.resolve.return_value = []
        svc = service.TimelineAPI(fake_records, fake_profiles, fake_assets)

        # Contract schema accepts prompt_spec on box & layer
        contracts.validate("project_update", {"expected_revision": 1, "timeline": current_tl})

        # Conflicting raw prompt write without updating prompt_spec -> 400 invalid_arguments
        conflict_tl = copy.deepcopy(current_tl)
        conflict_tl["boxes"][0]["prompt"] = "Hand-written conflicting prompt"
        with self.assertRaises(contracts.APIError) as ctx:
            svc.update_project("proj_1", {"expected_revision": 1, "timeline": conflict_tl})
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(ctx.exception.code, "invalid_arguments")

        # Idempotent exact-match compiled prompt passes cleanly
        ok_tl = copy.deepcopy(current_tl)
        ok_tl.pop("requires", None)  # verify save sync restores requires
        updated = svc.update_project("proj_1", {"expected_revision": 1, "timeline": ok_tl})
        self.assertIn(prompt_spec.FEATURE, updated["timeline"]["requires"])
        self.assertEqual(updated["timeline"]["boxes"][0]["prompt"], compiled)

    def test_story_bible_assign_updates_prompt_spec_and_survives_save(self):
        spec = _make_two_shot_spec()
        tl = {
            "version": 1,
            "prompt": "",
            "requires": [prompt_spec.FEATURE],
            "bible": {
                "entities": [
                    {"id": "e1", "name": "Nadia", "kind": "character", "description": "young woman in navy jacket", "pictures": ["image1"], "looks": []},
                ],
                "next": 2,
            },
            "boxes": [
                {"id": "b1", "frames": 48, "prompt": prompt_spec.compile_prompt_spec(spec), "prompt_spec": spec},
            ],
        }
        res = story_bible.assign(tl, "b1", "e1")
        self.assertTrue(res["changed"])
        self.assertIn("b1", res["prompt_specs"])
        updated_spec = res["prompt_specs"]["b1"]
        self.assertEqual(updated_spec["subject_definitions"][0]["target"], "<Subject 1>")
        self.assertEqual(updated_spec["subject_definitions"][0]["sources"], [{"slot": "image1", "role": "appearance"}])
        self.assertEqual(res["prompts"]["b1"], prompt_spec.compile_prompt_spec(updated_spec))

        # Apply delta & verify it survives project_store save_current + timeline.parse without wipe
        tl["boxes"][0]["prompt_spec"] = updated_spec
        tl["boxes"][0]["prompt"] = res["prompts"]["b1"]
        tl["boxes"][0]["cast"] = res["casts"]["b1"]
        tl["boxes"][0]["schedule"] = res["schedules"]["b1"]
        project_store.save_current("proj-bible", title="Bible", sequence="seq-bible", timeline=tl)
        loaded = project_store.load_current("proj-bible")["timeline"]
        self.assertIn("<Subject 1> is young woman in navy jacket; appearance reference: @image1", loaded["boxes"][0]["prompt"])
        parsed = rules.parse(json.dumps(loaded))
        self.assertIn("@image1", parsed.boxes[0].prompt)

    def test_still_continuity_reads_final_state_from_prompt_spec(self):
        spec = _make_nadia_spec(advanced=True)
        compiled = prompt_spec.compile_prompt_spec(spec)
        # Compiled prose has NO "End state:" cue label, yet extract_closing_end_state reads prompt_spec directly
        self.assertNotIn("End state:", compiled)
        end_state = still_continuity.extract_closing_end_state(compiled, prompt_spec=spec)
        self.assertEqual(end_state, "<Subject 1> crouches behind a corrugated archway looking back")

        projected = still_continuity.project_last_frame_prompt(compiled, duration_s=2.0, prompt_spec=spec)
        self.assertIn("<Subject 1> crouches behind a corrugated archway looking back", projected)
        self.assertNotIn("holds motionless behind the steel dumpster", projected)
        self.assertNotIn("A red beam clips the dumpster rim", projected)
        self.assertIn("<Subject 1> is Nadia in a navy jacket; appearance reference: @image1", projected)

        # still_prompt_preparation._context forwards box.get("prompt_spec") into extract_closing_end_state
        doc = {
            "version": 1,
            "prompt": "",
            "requires": [prompt_spec.FEATURE],
            "boxes": [{"id": "b1", "frames": 48, "prompt": compiled, "prompt_spec": spec}],
        }
        planned = still_prompt_preparation.plan(doc, context=12)
        last_rec = next(rec for rec in planned["prompts"] if rec["id"] == "b1:last")
        self.assertEqual(last_rec["contexts"][0]["end_state"], "<Subject 1> crouches behind a corrugated archway looking back")

    def test_prompt_fields_request_returns_structured_mode_compiled_prompt_and_linter_warnings(self):
        spec = _make_nadia_spec(advanced=True)
        spec["summary"] = "High aerial dolly shot watching <Subject 1> run."
        spec["shots"][0]["camera_chain"]["position"] = "High aerial crane rig straight overhead"
        doc = {
            "version": 1,
            "prompt": "",
            "requires": [prompt_spec.FEATURE],
            "boxes": [{"id": "b1", "frames": 48, "prompt": prompt_spec.compile_prompt_spec(spec), "prompt_spec": spec}],
        }
        res = prompt_fields.request({"timeline": json.dumps(doc), "box": "b1"})
        self.assertEqual(res["mode"], "structured")
        self.assertTrue(res["structured"])
        self.assertEqual(res["prompt_spec"]["version"], 1)
        self.assertEqual(res["compiled_prompt"], prompt_spec.compile_prompt_spec(spec))
        codes = {w["code"] for w in res["warnings"]}
        self.assertIn("summary_camera_leak", codes)
        self.assertIn("camera_height_clash", codes)
        self.assertGreaterEqual(res["summary"]["shots"], 1)
        self.assertTrue(res["summary"]["advanced"])

        # Direct {prompt_spec} input also works without timeline
        direct = prompt_fields.request({"prompt_spec": spec})
        self.assertEqual(direct["mode"], "structured")
        self.assertEqual(direct["compiled_prompt"], prompt_spec.compile_prompt_spec(spec))

        # Legacy raw clip keeps mode="raw"
        raw_res = prompt_fields.request({"prompt": "A lantern sways above the dock."})
        self.assertEqual(raw_res["mode"], "raw")
        self.assertIsNone(raw_res["prompt_spec"])
        self.assertEqual(raw_res["compiled_prompt"], "A lantern sways above the dock.")

    def test_stills_last_frame_projection_and_reference_scope_use_prompt_spec_and_carry(self):
        # Review #3: resolve_continuity_context + _frame_reference_scope must pass prompt_spec & apply carry_ms
        spec = _make_nadia_spec(advanced=False)
        compiled = prompt_spec.compile_prompt_spec(spec)
        # With advanced=False, final_state is hidden from compiled prose, so only prompt_spec can provide it!
        self.assertNotIn("corrugated archway", compiled)
        doc = {
            "version": 1,
            "prompt": "",
            "requires": [prompt_spec.FEATURE],
            "boxes": [{"id": "b1", "frames": 48, "prompt": compiled, "prompt_spec": spec}],
        }
        body = {
            "name": "seq-stills-ps",
            "timeline": json.dumps(doc),
            "box": "b1",
            "target": {"kind": "last"},
            "settings": {"context_frames": 12},
        }
        _, _, _, target_prompt = stills.resolve_continuity_context(body)
        self.assertIn("corrugated archway", target_prompt)
        self.assertNotIn("holds motionless behind the steel dumpster", target_prompt)

        # Continuing multi-shot clip: Shot 2 starts at 2500ms (frame 60 local); with context=24 (carry_ms=1000),
        # _frame_reference_scope at frame 70 must select Shot 2 (frame 60 <= 70), NOT mis-shift Shot 2 to frame 37!
        spec2 = prompt_spec.create_empty_prompt_spec(advanced=False)
        spec2["shots"] = [
            {
                **spec2["shots"][0],
                "number": 1,
                "start_ms": 0,
                "action_chain": {**spec2["shots"][0]["action_chain"], "primary_action": "Opening shot with @image1"},
            },
            {
                **spec2["shots"][0],
                "number": 2,
                "start_ms": 2500,
                "transition": "cut",
                "action_chain": {**spec2["shots"][0]["action_chain"], "primary_action": "Second shot with @image2"},
            },
        ]
        doc2 = {
            "version": 1,
            "prompt": "",
            "requires": [prompt_spec.FEATURE],
            "boxes": [
                {"id": "b1", "frames": 48, "prompt": "Prev clip.", "cut": True},
                {"id": "b2", "frames": 90, "prompt": prompt_spec.compile_prompt_spec(spec2), "prompt_spec": spec2, "cut": False},
            ],
        }
        parsed2 = rules.parse(json.dumps(doc2))
        scope_body = {"timeline": json.dumps(doc2), "prompt": parsed2.boxes[1].prompt, "target": {"kind": "patch_frame"}}
        # Frame 50 is BEFORE Shot 2 (local frame 60) -> must scope to Shot 1 (@image1), NOT Shot 2 (@image2)!
        text_at_50, _ = stills._frame_reference_scope(scope_body, parsed2, 1, 50, context=24)
        self.assertIn("@image1", text_at_50)
        self.assertNotIn("@image2", text_at_50)

    def test_long_merge_strips_prompt_spec_and_preserves_all_merged_prompts(self):
        # Review #5: merge_continuing must not keep box 1's prompt_spec (which would wipe box 2 on parse!)
        spec1 = _make_two_shot_spec()
        spec2 = prompt_spec.create_empty_prompt_spec(advanced=False)
        spec2["shots"][0]["action_chain"]["primary_action"] = "Second box action survives merge"
        doc = {
            "version": 1,
            "prompt": "",
            "requires": [prompt_spec.FEATURE],
            "boxes": [
                {"id": "b1", "frames": 39, "prompt": prompt_spec.compile_prompt_spec(spec1), "prompt_spec": spec1, "cut": True},
                {"id": "b2", "frames": 34, "prompt": prompt_spec.compile_prompt_spec(spec2), "prompt_spec": spec2, "cut": False},
            ],
        }
        merged_json = long_merge.merge_continuing(json.dumps(doc), "b1", "b2")
        merged_doc = json.loads(merged_json)
        self.assertNotIn("prompt_spec", merged_doc["boxes"][0])
        self.assertNotIn(prompt_spec.FEATURE, merged_doc.get("requires", []))
        parsed = rules.parse(merged_json)
        self.assertIn("A barista pours espresso", parsed.boxes[0].prompt)
        self.assertIn("Second box action survives merge", parsed.boxes[0].prompt)

    def test_timeline_node_status_timed_text_applies_live_carry_ms(self):
        # Review #6: _finish_status_timed_text must pass context to assemble_prompt so Shot 2+ shifts by carry_ms
        spec = _make_two_shot_spec()
        doc = {
            "version": 1,
            "prompt": "",
            "requires": [prompt_spec.FEATURE],
            "timed_text": {
                "version": 1,
                "source_name": "lyrics.srt",
                "direction": "",
                "source_sha256": "a" * 64,
                "enabled": True,
                "sync_audio": False,
                "audio_slot": "audio1",
                "start": 0.0,
                "source_start": 0.0,
                "duration": 5.0,
                "cues": [],
            },
            "boxes": [
                {"id": "b1", "frames": 48, "prompt": "Opening.", "cut": True},
                {"id": "b2", "frames": 72, "prompt": "", "prompt_spec": spec, "cut": False},
            ],
        }
        parsed = rules.parse(json.dumps(doc))
        status = {"boxes": [{"box": "b1"}, {"box": "b2"}]}
        out = timeline_node._finish_status_timed_text(status, parsed, context=12)
        self.assertIn("[Shot 2] At 00:03.000,", out["boxes"][1]["effective_prompt"])

    def test_h3_prompt_ir_resolve_clears_prompt_spec_on_synthetic_slot_box(self):
        # Review #7: h3_prompt_ir.resolve replaces box.prompt with synthetic @slot mentions -> must clear prompt_spec
        spec = _make_nadia_spec(advanced=False)  # references @image1
        doc = {
            "version": 1,
            "prompt": "",
            "requires": [prompt_spec.FEATURE],
            "boxes": [{"id": "b1", "frames": 48, "prompt": "", "prompt_spec": spec}],
        }
        parsed = rules.parse(json.dumps(doc))
        fake_ref = types.SimpleNamespace(name="image2")
        ctx = types.SimpleNamespace(
            references=[fake_ref],
            timeline=parsed,
            boxes=[types.SimpleNamespace(frames=48, carried=0)],
            idea_references={},
        )
        # Selected only image2 (image1 is NOT connected); without prompt_spec=None, box_slots would still see @image1!
        resolved = h3_prompt_ir.resolve(ctx, 0, ["image2"])
        self.assertEqual(resolved.slots.image_inputs, ["image2"])

    def test_story_bible_assign_upgrades_base_mode_and_uses_environment_role_for_place(self):
        # Review #10a: mode='base' -> 'auto' on subject assignment; place entity uses role='environment'
        spec = prompt_spec.create_empty_prompt_spec(advanced=False)
        spec["mode"] = "base"
        spec["summary"] = "Storm clouds gather over the lighthouse."
        spec["shots"][0]["action_chain"]["primary_action"] = "Waves crash against the stone pier"
        tl = {
            "version": 1,
            "prompt": "",
            "requires": [prompt_spec.FEATURE],
            "bible": {
                "entities": [
                    {"id": "e1", "name": "Harbor Pier", "kind": "place", "description": "weathered granite pier", "pictures": ["image1"], "looks": []},
                ],
                "next": 2,
            },
            "boxes": [
                {"id": "b1", "frames": 48, "prompt": prompt_spec.compile_prompt_spec(spec), "prompt_spec": spec},
            ],
        }
        res = story_bible.assign(tl, "b1", "e1")
        updated = res["prompt_specs"]["b1"]
        self.assertEqual(updated["mode"], "auto")
        self.assertEqual(updated["subject_definitions"][0]["sources"], [{"slot": "image1", "role": "environment"}])
        self.assertIn("; environment reference: @image1", res["prompts"]["b1"])
        self.assertIn("detailed_description:\n", res["prompts"]["b1"])
        self.assertIn("summary:\nStorm clouds gather", res["prompts"]["b1"])


if __name__ == "__main__":
    unittest.main()
