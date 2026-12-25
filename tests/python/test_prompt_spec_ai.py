"""Task 3 TDD tests: Story Writer prompt_spec v1 migration, Field Assist structured context & paths,
and stateless POST /h3c/prompts/convert route (deterministic + AI modes)."""

import asyncio
import json
import unittest
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    field_assist,
    prompt_spec,
    routes,
    story_backend,
    story_writer,
)


class _FakeRequest:
    def __init__(self, payload=None, query=None):
        self._payload = payload
        self.query = query or {}

    async def json(self):
        return self._payload

    async def text(self):
        return json.dumps(self._payload) if self._payload is not None else ""


def _sample_v1_spec(*, advanced=True):
    return {
        "version": 1,
        "advanced": advanced,
        "mode": "auto",
        "task_types": ["reference generation"],
        "subject_definitions": [
            {
                "target": "<Subject 1>",
                "description": "Nadia, a young woman in a weathered navy bomber jacket",
                "sources": [{"slot": "image1", "role": "appearance"}],
            }
        ],
        "summary": "<Subject 1> bolts down a rain-slicked alley as twin surveillance drones sweep overhead.",
        "retention_analysis": [
            {
                "target": "<Subject 1>",
                "shots": [1],
                "scope": "",
                "relationship": "fully_preserved",
                "detail": "face and weathered navy bomber jacket stay consistent",
            }
        ],
        "alignment": [],
        "style": "Live-action night cinematography with practical alley lighting.",
        "shots": [
            {
                "number": 1,
                "start_ms": 0,
                "transition": "",
                "style": "",
                "composition": {
                    "framing_id": "comp-low-3-4",
                    "shot_size": "Medium wide shot",
                    "framing": "Low three-quarter framing placing <Subject 1> off-center left",
                },
                "subject_state": {
                    "summary": "<Subject 1> crouched behind a damp steel dumpster",
                    "gaze": "Her eyes stay locked upward on the crimson beams",
                    "expression": "Her jaw is clenched",
                    "breathing": "Short visible breaths mist in the cold air",
                    "posture": "Weight low on the balls of her feet",
                    "hands": "Right hand grips the wet brick corner",
                },
                "action_chain": {
                    "initial_state": "<Subject 1> holds motionless in shadow behind the dumpster",
                    "trigger": "A crimson scanning beam clips the steel rim above her shoulder",
                    "primary_action": "<Subject 1> lunges forward across the rain-slicked asphalt into a sprint",
                    "additional_actions": ["She ducks beneath a low rusted conduit pipe"],
                    "displacement": "She drives three rapid paces down-alley with forward torso lean",
                    "contact_or_reaction": "Her boots slap through a puddle, throwing spray sideways",
                    "final_state": "<Subject 1> skids behind a corrugated archway further down the alley",
                },
                "camera_chain": {
                    "movement_id": "move-side-track",
                    "variant_id": "side-track",
                    "position": "Camera positioned low near the wet asphalt beside <Subject 1>",
                    "movement": "Side tracking",
                    "direction": "right-to-left alongside her sprint",
                    "speed": "fast",
                    "amplitude": "large",
                    "subject_followed": "<Subject 1>",
                    "focus": "Focus holds crisply on <Subject 1>",
                    "depth_of_field": "Moderate shallow depth of field",
                },
                "environment_feedback": {
                    "physical_response": "Splashed puddle water arcs across the alley floor",
                    "effects": [
                        {
                            "trigger": "The red scanner beam crosses fine rain",
                            "effect": "a sharp crimson light shaft cuts through the mist",
                            "motion": "sweeping downward across the brick wall",
                            "response": "glinting off wet puddles",
                        }
                    ],
                },
                "lighting": {
                    "lighting": "Dim sodium alley spill undercut by crimson drone searchlights",
                    "light_direction": "Overhead back-left searchlight beams rake downward",
                    "colour_contrast": "Cold steel-blue shadows contrast against crimson highlights",
                    "reflections": "Broken crimson streaks shimmer on wet asphalt",
                    "atmosphere": "Fine cold drizzle glows inside the beams",
                    "materials": "Damp matte concrete, slicked steel, dark nylon",
                },
                "continuity": {
                    "continuity": "Matches soaked jacket shoulders and wet alley floor",
                    "recovery": "Motion settles fluidly into her crouch behind the archway",
                },
                "dialogue": [
                    {
                        "speakers": ["S1"],
                        "identity": "<Subject 1>",
                        "language": "English",
                        "text": "Move—now!",
                        "delivery": "urgent whispered",
                        "voiceover": False,
                        "singing": False,
                        "from_previous": False,
                        "to_next": False,
                        "cutoff": False,
                    }
                ],
                "scene_sound": "Sharp boot splashes in puddles and twin electric rotor hum overhead",
            }
        ],
        "overall_soundscape": "Steady night rain over concrete walls and accelerating drone rotors.",
        "non_diegetic_music": "N/A",
    }


def _story_v1_reply(*, advanced=True, include_subjects=True, inject_bad_slot=False):
    spec = _sample_v1_spec(advanced=advanced)
    payload = {
        "subject_definitions": spec["subject_definitions"] if include_subjects else [],
        "task_types": spec["task_types"] if include_subjects else [],
        "summary": spec["summary"] if include_subjects else "",
        "retention_analysis": spec["retention_analysis"] if include_subjects else [],
        "style": spec["style"],
        "shots": spec["shots"],
        "overall_soundscape": spec["overall_soundscape"],
        "non_diegetic_music": spec["non_diegetic_music"],
        "ending_summary": "Nadia crouches behind the corrugated archway looking back down the alley.",
        "cast": ["Nadia"],
        "place": "Rainy Alley",
        "sound_note": "Night rain and drone rotors.",
        "cast_updates": {"upsert": [], "remove": [], "style": ""},
    }
    if inject_bad_slot:
        payload["shots"][0]["lighting"]["reflections"] = "Crimson streaks on @image9 wet asphalt"
        if payload["subject_definitions"]:
            payload["subject_definitions"][0]["sources"].append({"slot": "image9", "role": "style"})
    return payload


class PromptSpecStoryWriterTest(unittest.TestCase):
    def tearDown(self):
        story_writer.WRITER_JOBS.jobs.clear()

    def test_clip_structured_format_uses_prompt_spec_v1_without_shot_description(self):
        std_schema = story_writer._build_clip_structured_format("test_std", advanced=False)["json_schema"]["schema"]
        adv_schema = story_writer._build_clip_structured_format("test_adv", advanced=True)["json_schema"]["schema"]

        for name, schema in (("standard", std_schema), ("advanced", adv_schema)):
            props = schema["properties"]
            self.assertIn("task_types", props, name)
            self.assertEqual(props["summary"]["type"], "string", name)
            sub_item = props["subject_definitions"]["items"]["properties"]
            self.assertIn("target", sub_item, name)
            self.assertIn("sources", sub_item, name)

            shot_props = props["shots"]["items"]["properties"]
            self.assertNotIn("description", shot_props, f"{name} schema must not include redundant shot.description")
            self.assertNotIn("narrative", shot_props, f"{name} schema must not include redundant shot.narrative")
            for required_group in ("composition", "subject_state", "action_chain", "camera_chain", "lighting", "dialogue", "scene_sound"):
                self.assertIn(required_group, shot_props, f"{name} missing {required_group}")
            cam_props = shot_props["camera_chain"]["properties"]
            self.assertEqual(cam_props["speed"]["enum"], list(prompt_spec.SPEED_ENUM), name)
            self.assertEqual(cam_props["amplitude"]["enum"], list(prompt_spec.AMPLITUDE_ENUM), name)

        adv_shot_props = adv_schema["properties"]["shots"]["items"]["properties"]
        self.assertIn("environment_feedback", adv_shot_props)
        self.assertIn("continuity", adv_shot_props)
        self.assertIn("displacement", adv_shot_props["action_chain"]["properties"])
        self.assertIn("contact_or_reaction", adv_shot_props["action_chain"]["properties"])
        self.assertIn("final_state", adv_shot_props["action_chain"]["properties"])

    def test_expand_clip_persists_prompt_spec_and_compiles_label_free_prose_with_cast_bindings(self):
        tl = {
            "version": 1,
            "prompt": "",
            "pictures": [{"slot": "image1", "enabled": True, "label": "Nadia"}],
            "bible": {
                "entities": [
                    {
                        "id": "e1",
                        "kind": "character",
                        "name": "Nadia",
                        "description": "young woman in weathered navy bomber jacket",
                        "pictures": ["image1"],
                        "looks": [],
                    },
                    {
                        "id": "e2",
                        "kind": "place",
                        "name": "Rainy Alley",
                        "description": "narrow wet brick alley",
                        "pictures": [],
                        "looks": [],
                    },
                ],
                "next": 3,
            },
            "story": {"premise": "Nadia evades surveillance drones.", "prompt_detail": "advanced"},
            "boxes": [
                {
                    "id": "b1",
                    "frames": 100,
                    "exact": True,
                    "seed": 7,
                    "beat": "Nadia bolts from behind a dumpster as drones sweep past.",
                    "prompt": "",
                }
            ],
        }

        reply = _story_v1_reply(advanced=True, include_subjects=False, inject_bad_slot=True)

        async def fake_gen(system, user, images, **kwargs):
            self.assertEqual(kwargs.get("response_format"), story_writer.CLIP_ADVANCED_RESPONSE_FORMAT)
            return json.dumps(reply)

        res = asyncio.run(
            story_writer.expand_clip(
                tl,
                "b1",
                advanced=True,
                backend_ctx={"generate_text": fake_gen, "references": ["image1"]},
            )
        )
        out_tl = res["timeline"]
        box = out_tl["boxes"][0]

        self.assertIn(prompt_spec.FEATURE, out_tl.get("requires", []))
        self.assertIsInstance(box.get("prompt_spec"), dict)
        validated = prompt_spec.validate_prompt_spec(box["prompt_spec"])
        self.assertTrue(validated["advanced"])
        self.assertEqual(box["prompt"], prompt_spec.compile_prompt_spec(validated))

        # Cast <Subject 1> was injected onto prompt_spec BEFORE compiling, and hallucinated @image9 was stripped
        self.assertTrue(validated["subject_definitions"])
        self.assertEqual(validated["subject_definitions"][0]["target"], "<Subject 1>")
        self.assertEqual(validated["subject_definitions"][0]["sources"], [{"slot": "image1", "role": "appearance"}])
        self.assertIn("; appearance reference: @image1", box["prompt"])
        self.assertNotIn("@image9", box["prompt"])
        self.assertNotIn("@image9", json.dumps(validated))
        self.assertEqual(box.get("cast", {}).get("<Subject 1>"), "e1")
        self.assertEqual((box.get("schedule") or {}).get("place"), "e2")

        # Zero Key: Value cue label leakage inside [Shot 1]
        shot_body = box["prompt"].split("[Shot 1]", 1)[1]
        for forbidden in ("Composition:", "Camera movement:", "Initial state:", "Action:", "End state:", "Lighting:", "Scene sound:", "Dialogue:"):
            self.assertNotIn(forbidden, shot_body)
        # No camera leak warning on summary
        self.assertFalse(any(w["code"] == "summary_camera_leak" for w in prompt_spec.lint_prompt_spec(validated)))

    def test_expand_clip_prose_fallback_leaves_prompt_spec_absent(self):
        tl = {
            "version": 1,
            "prompt": "",
            "story": {"premise": "A quiet harbor at dawn."},
            "boxes": [
                {"id": "b1", "frames": 80, "exact": True, "seed": 3, "beat": "Boats rock in mist.", "prompt": ""}
            ],
        }

        async def plain_prose(system, user, images, **kwargs):
            return "Wooden fishing boats rock gently in quiet harbor mist as pale morning light breaks."

        res = asyncio.run(
            story_writer.expand_clip(tl, "b1", advanced=False, backend_ctx={"generate_text": plain_prose})
        )
        self.assertTrue(res["used_prose_fallback"])
        box = res["timeline"]["boxes"][0]
        self.assertNotIn("prompt_spec", box)
        self.assertNotIn(prompt_spec.FEATURE, res["timeline"].get("requires") or [])
        self.assertIn("Wooden fishing boats", box["prompt"])

    def test_advanced_retry_counts_prompt_spec_fields_and_write_story_ripple_persist_spec(self):
        tl = {
            "version": 1,
            "prompt": "",
            "story": {"premise": "Two beats in an alley.", "prompt_detail": "advanced"},
            "boxes": [
                {"id": "b1", "frames": 80, "exact": True, "seed": 1, "beat": "Beat 1", "prompt": ""},
                {"id": "b2", "frames": 80, "exact": True, "seed": 2, "beat": "Beat 2", "prompt": "", "story_outdated": True},
            ],
        }
        empty_adv_reply = {
            "subject_definitions": [],
            "task_types": [],
            "summary": "",
            "retention_analysis": [],
            "style": "",
            "shots": [
                {
                    "number": 1,
                    "start_ms": 0,
                    "transition": "",
                    "style": "",
                    "composition": {"shot_size": "", "framing": ""},
                    "subject_state": {"summary": "", "gaze": "", "expression": "", "breathing": "", "posture": "", "hands": ""},
                    "action_chain": {
                        "initial_state": "",
                        "trigger": "",
                        "primary_action": "A person walks past.",
                        "additional_actions": [],
                        "displacement": "",
                        "contact_or_reaction": "",
                        "final_state": "",
                    },
                    "camera_chain": {
                        "position": "",
                        "movement": "",
                        "direction": "",
                        "speed": "",
                        "amplitude": "",
                        "subject_followed": "",
                        "focus": "",
                        "depth_of_field": "",
                    },
                    "environment_feedback": {"physical_response": "", "effects": []},
                    "lighting": {
                        "lighting": "",
                        "light_direction": "",
                        "colour_contrast": "",
                        "reflections": "",
                        "atmosphere": "",
                        "materials": "",
                    },
                    "continuity": {"continuity": "", "recovery": ""},
                    "dialogue": [],
                    "scene_sound": "",
                }
            ],
            "overall_soundscape": "Rain.",
            "non_diegetic_music": "N/A",
            "ending_summary": "Alley empty.",
            "cast": [],
            "place": "",
            "sound_note": "Rain.",
            "cast_updates": {"upsert": [], "remove": [], "style": ""},
        }
        calls = []

        async def retry_then_full(system, user, images, **kwargs):
            calls.append(kwargs.get("seed_offset"))
            if len(calls) == 1:
                return json.dumps(empty_adv_reply)
            return json.dumps(_story_v1_reply(advanced=True, include_subjects=False))

        res = asyncio.run(
            story_writer.expand_clip(tl, "b1", advanced=True, backend_ctx={"generate_text": retry_then_full})
        )
        self.assertEqual(len(calls), 2, "Advanced mode must retry when prompt_spec has fewer than 3 populated advanced fields")
        self.assertIn("prompt_spec", res["timeline"]["boxes"][0])

        # Ripple downstream updates b2 with prompt_spec too
        rip = asyncio.run(
            story_writer.ripple_downstream(
                res["timeline"],
                "b1",
                advanced=False,
                backend_ctx={"generate_text": retry_then_full},
            )
        )
        self.assertEqual(rip["updated"], ["b2"])
        self.assertIn("prompt_spec", rip["timeline"]["boxes"][1])
        self.assertFalse(rip["timeline"]["boxes"][1]["prompt_spec"]["advanced"])
        self.assertIn(prompt_spec.FEATURE, rip["timeline"].get("requires", []))

    def test_generate_cast_updates_existing_prompt_spec_without_regex_corruption(self):
        spec = _sample_v1_spec(advanced=True)
        # Start with no subject_definitions and a hallucinated @image99 mention in reflections
        spec["subject_definitions"] = []
        spec["retention_analysis"] = []
        spec["shots"][0]["lighting"]["reflections"] = "Glow from @image99 on wet asphalt"
        compiled = prompt_spec.compile_prompt_spec(spec)
        tl = {
            "version": 1,
            "requires": [prompt_spec.FEATURE],
            "prompt": "",
            "pictures": [{"slot": "image1", "enabled": True, "label": "Nadia"}],
            "bible": None,
            "story": {"premise": "Nadia runs down an alley."},
            "boxes": [
                {
                    "id": "c1",
                    "frames": 100,
                    "exact": True,
                    "seed": 1,
                    "beat": "Nadia bolts down the alley.",
                    "prompt_spec": spec,
                    "prompt": compiled,
                }
            ],
        }

        async def fake_cast_llm(system, user, images, **kwargs):
            return json.dumps({
                "cast_updates": {
                    "upsert": [
                        {
                            "id": "",
                            "name": "Nadia",
                            "kind": "character",
                            "description": "young woman in weathered navy bomber jacket",
                            "voice": "low urgent alto",
                            "pictures": ["image1"],
                            "looks": [],
                        }
                    ],
                    "remove": [],
                    "style": "Gritty wet night realism",
                },
                "clip_bindings": [
                    {"box_id": "c1", "cast": ["Nadia"], "place": "", "subject_links": []}
                ],
                "notes": ["Synced Nadia."],
            })

        res = asyncio.run(
            story_writer.generate_cast(tl, mode="sync", bind_clips=True, backend_ctx={"generate_text": fake_cast_llm})
        )
        out_box = res["timeline"]["boxes"][0]
        self.assertIn("c1", res["bound_box_ids"])
        self.assertIsInstance(out_box.get("prompt_spec"), dict)
        updated_spec = prompt_spec.validate_prompt_spec(out_box["prompt_spec"])
        # Hallucinated @image99 stripped cleanly from prompt_spec AND Cast <Subject 1> added onto prompt_spec
        self.assertNotIn("@image99", json.dumps(updated_spec))
        self.assertEqual(updated_spec["subject_definitions"][0]["target"], "<Subject 1>")
        self.assertEqual(updated_spec["subject_definitions"][0]["sources"], [{"slot": "image1", "role": "appearance"}])
        self.assertEqual(out_box["prompt"], prompt_spec.compile_prompt_spec(updated_spec))
        self.assertIn("<Subject 1>", out_box.get("cast", {}))
        self.assertNotIn("Camera movement:", out_box["prompt"])

    def test_apply_cast_bindings_to_spec_flips_explicit_base_mode_to_auto(self):
        """Fix #10b: injecting subject_definitions into a mode='base' prompt_spec switches mode to 'auto'."""
        spec = _sample_v1_spec(advanced=False)
        spec["mode"] = "base"
        spec["subject_definitions"] = []
        spec["retention_analysis"] = []
        spec["task_types"] = []
        spec["summary"] = ""
        tl = {
            "version": 1,
            "requires": [prompt_spec.FEATURE],
            "prompt": "",
            "pictures": [{"slot": "image1", "enabled": True, "label": "Nadia"}],
            "bible": {
                "entities": [
                    {
                        "id": "e1",
                        "kind": "character",
                        "name": "Nadia",
                        "description": "young woman in weathered navy bomber jacket",
                        "pictures": ["image1"],
                        "looks": [],
                    }
                ],
                "next": 2,
            },
            "boxes": [
                {
                    "id": "c1",
                    "frames": 100,
                    "exact": True,
                    "seed": 1,
                    "beat": "Nadia bolts down the alley.",
                    "prompt_spec": spec,
                    "prompt": prompt_spec.compile_prompt_spec(spec),
                }
            ],
        }
        updated_spec, compiled, cast_map, _ = story_writer._apply_cast_bindings_to_spec(
            tl,
            tl["boxes"][0],
            0,
            spec,
            ["Nadia"],
            "",
            {"image": {"image1"}, "audio": set(), "video": set(), "video_audio": set()},
            {"image": set(), "audio": set(), "video": set()},
            beat="Nadia bolts down the alley.",
        )
        self.assertEqual(updated_spec["mode"], "auto")
        self.assertEqual(cast_map, {"<Subject 1>": "e1"})
        self.assertIn("subject_definitions:", compiled)
        self.assertIn("summary:", compiled)
        self.assertIn("detailed_description:", compiled)
        self.assertNotIn("integrated_multimodal_description:", compiled)

    def test_story_writer_secondary_camera_schema_instructions_and_bridge_draft(self):
        for adv in (False, True):
            schema = story_writer._build_clip_structured_format("test_sec", advanced=adv)["json_schema"]["schema"]
            cam_schema = schema["properties"]["shots"]["items"]["properties"]["camera_chain"]
            self.assertIn("secondary_movement", cam_schema["properties"])
            self.assertIn("secondary_direction", cam_schema["properties"])
            self.assertIn("secondary_movement", cam_schema["required"])
            self.assertIn("secondary_direction", cam_schema["required"])
            example = json.loads(
                story_writer._clip_json_example(advanced=adv, revision=False, update_premise=False, update_cast=False)
            )
            self.assertIn("secondary_movement", example["shots"][0]["camera_chain"])
            self.assertIn("secondary_direction", example["shots"][0]["camera_chain"])

        self.assertIn("Bullet Time", story_writer.ADVANCED_PROMPT_INSTRUCTIONS)
        self.assertIn("S-Curve Glide", story_writer.ADVANCED_PROMPT_INSTRUCTIONS)
        self.assertIn("secondary_movement", story_writer.ADVANCED_PROMPT_INSTRUCTIONS)
        self.assertIn("secondary_direction", story_writer.ADVANCED_PROMPT_INSTRUCTIONS)
        self.assertIn("orthogonal", story_writer.ADVANCED_PROMPT_INSTRUCTIONS.lower())

        # draft_bridge_prompt forwards compound bridge camera fields in LLM context
        tl = {
            "version": 1,
            "requires": ["join-bridges-1"],
            "prompt": "Moody dusk street.",
            "boxes": [
                {"id": "a", "frames": 90, "exact": True, "seed": 1, "beat": "Hero enters.", "prompt": "Hero steps out."},
                {"id": "b", "frames": 90, "exact": True, "seed": 2, "cut": True, "beat": "Rooftop reveal.", "prompt": "Wide rooftop."},
            ],
            "bridges": [{
                "before": "b",
                "mode": "flf2va",
                "frames": 37,
                "seed": 5,
                "prompt": "",
                "camera": {
                    "movement_id": "move-orbit-360",
                    "variant_id": "orbit-cw",
                    "movement": "Orbit",
                    "direction": "Full 360-degree clockwise rotation circling the subject",
                    "secondary_movement_id": "move-crane",
                    "secondary_variant_id": "crane-up",
                    "secondary_movement": "Crane Up",
                    "secondary_direction": "Sweeping ascent lifting away from subject to reveal scale",
                    "speed": "slow",
                    "amplitude": "large",
                },
                "seam_mode": "auto",
            }],
        }
        seen_users = []

        async def fake_bridge_llm(system, user, images, **kwargs):
            seen_users.append(user)
            return json.dumps({"prompt": "Slow rising spiral sweep around the hero.", "note": "Spiral ascent."})

        res = asyncio.run(
            story_writer.draft_bridge_prompt(
                tl,
                "a",
                "b",
                bridge_mode="flf2va",
                backend_ctx={"generate_text": fake_bridge_llm},
            )
        )
        self.assertTrue(res["prompt"])
        self.assertEqual(len(seen_users), 1)
        user_msg = seen_users[0]
        self.assertIn("secondary_movement=Crane Up", user_msg)
        self.assertIn("secondary_direction=Sweeping ascent lifting away from subject to reveal scale", user_msg)
        self.assertIn("secondary_movement_id=move-crane", user_msg)
        self.assertIn("secondary_variant_id=crane-up", user_msg)


class PromptSpecFieldAssistTest(unittest.TestCase):
    def test_field_assist_accepts_prompt_spec_and_field_path_for_displacement_and_legacy_aliases(self):
        spec = _sample_v1_spec(advanced=True)
        captured = []

        async def fake_generate(system, user, images=(), **kwargs):
            captured.append({"system": system, "user": user, "kwargs": kwargs})
            if kwargs.get("response_format"):
                return json.dumps({
                    "fields": {
                        "displacement": "Displacement: She surges three strides forward along the slick brick wall.",
                        "final_state": "Final state: <Subject 1> drops into a tight crouch behind the archway.",
                    }
                })
            return "Displacement: She drives three rapid paces down-alley leaning into the turn."

        with mock.patch.object(story_backend, "load_ai_settings", return_value={"backend": "openai_compatible"}), \
             mock.patch.object(story_backend, "resolve_backend", return_value="openai_compatible"), \
             mock.patch.object(story_backend, "generate_text", side_effect=fake_generate):
            # 1. New structured field `displacement` + `prompt_spec` + `field_path`
            res = asyncio.run(
                field_assist.assist_field({
                    "field_key": "displacement",
                    "field_path": "shots[0].action_chain.displacement",
                    "prompt_spec": spec,
                    "mode": "generate",
                    "style": "short",
                    "shot_number": 1,
                    "context": {},
                })
            )
            self.assertTrue(res["ok"])
            self.assertFalse(res["text"].startswith("Displacement:"))
            self.assertIn("drives three rapid paces", res["text"])
            self.assertIn("Structured Action Chain", captured[0]["user"])
            self.assertIn("<<< TARGET >>>", captured[0]["user"])
            self.assertIn("Initial state", captured[0]["user"])
            self.assertIn("Final state", captured[0]["user"])

            # 1b. Path-only call (no field_key, no context — mirrors MCP h3_prompt_assist)
            res_path_only = asyncio.run(
                field_assist.assist_field({
                    "field_path": "shots[0].action_chain.displacement",
                    "prompt_spec": spec,
                    "mode": "generate",
                    "style": "short",
                })
            )
            self.assertTrue(res_path_only["ok"])
            self.assertEqual(res_path_only.get("field_path"), "shots[0].action_chain.displacement")

            # 2. All 4 new structured field keys resolve cleanly + legacy alias works + summary forbids camera words
            for fk, fp in (
                ("subject_state_summary", "shots[0].subject_state.summary"),
                ("contact_or_reaction", "shots[0].action_chain.contact_or_reaction"),
                ("final_state", "shots[0].action_chain.final_state"),
                ("action", "shots[0].action_chain.primary_action"),
                ("end_state", "shots[0].action_chain.final_state"),
                ("camera_movement", "shots[0].camera_chain.movement"),
                ("summary", "summary"),
            ):
                sys_p, usr_p = field_assist.build_prompts(
                    fk,
                    "generate",
                    shot_number=None if fk == "summary" else 1,
                    context={"prompt": ""},
                    prompt_spec=spec,
                    field_path=fp,
                )
                self.assertTrue(sys_p and usr_p, fk)
                if fk == "summary":
                    self.assertIn("camera-free", sys_p.lower())
                if fk == "camera_movement":
                    self.assertIn("Structured Camera Chain", usr_p)

            # 3. Route POST /h3c/prompt/field-assist & block-assist forward prompt_spec + field_path cleanly
            captured.clear()
            fa_resp = asyncio.run(
                routes.prompt_field_assist(_FakeRequest({
                    "field_key": "displacement",
                    "field_path": "shots[0].action_chain.displacement",
                    "prompt_spec": spec,
                    "mode": "generate",
                    "style": "short",
                    "shot_number": 1,
                    "context": {},
                }))
            )
            self.assertEqual(fa_resp.status, 200)
            fa_body = json.loads(fa_resp.text)
            self.assertTrue(fa_body["ok"])
            self.assertEqual(fa_body.get("field_path"), "shots[0].action_chain.displacement")

            ba_resp = asyncio.run(
                routes.prompt_block_assist(_FakeRequest({
                    "block_key": "detail_action",
                    "scope": "shot",
                    "shot_number": 1,
                    "mode": "generate",
                    "style": "short",
                    "prompt_spec": spec,
                    "fields": [
                        {"id": "f_disp", "field_key": "displacement", "field_path": "shots[0].action_chain.displacement", "shot_number": 1, "current_value": ""},
                        {"id": "f_end", "field_key": "final_state", "field_path": "shots[0].action_chain.final_state", "shot_number": 1, "current_value": ""},
                    ],
                    "context": {},
                }))
            )
            self.assertEqual(ba_resp.status, 200)
            ba_body = json.loads(ba_resp.text)
            self.assertTrue(ba_body["ok"])
            self.assertFalse(ba_body["fields"]["f_disp"].startswith("Displacement:"))
            self.assertFalse(ba_body["fields"]["f_end"].startswith("Final state:"))

    def test_assist_block_structured_lowercases_speed_amplitude_and_instructs_label_free_prose(self):
        """Fix #8: structured assist_block uses lowercase speed/amplitude options, label-free prose rules, and lowercases output."""
        spec = _sample_v1_spec(advanced=True)
        captured = []

        async def fake_block_gen(system, user, images=(), **kwargs):
            captured.append({"system": system, "user": user})
            return json.dumps({
                "fields": {
                    "camera_movement": "Side tracking",
                    "camera_speed": "Fast",
                    "camera_amplitude": "Large",
                }
            })

        with mock.patch.object(story_backend, "load_ai_settings", return_value={"backend": "openai_compatible"}), \
             mock.patch.object(story_backend, "resolve_backend", return_value="openai_compatible"), \
             mock.patch.object(story_backend, "generate_text", side_effect=fake_block_gen):
            res = asyncio.run(
                field_assist.assist_block({
                    "block_key": "detail_camera",
                    "scope": "shot",
                    "shot_number": 1,
                    "mode": "generate",
                    "style": "short",
                    "prompt_spec": spec,
                    "fields": [
                        {"id": "f_move", "field_key": "camera_movement", "field_path": "shots[0].camera_chain.movement", "shot_number": 1, "current_value": ""},
                        {"id": "f_spd", "field_key": "camera_speed", "field_path": "shots[0].camera_chain.speed", "shot_number": 1, "current_value": ""},
                        {"id": "f_amp", "field_key": "camera_amplitude", "field_path": "shots[0].camera_chain.amplitude", "shot_number": 1, "current_value": ""},
                    ],
                })
            )
        self.assertTrue(res["ok"])
        self.assertEqual(res["fields"]["f_spd"], "fast")
        self.assertEqual(res["fields"]["f_amp"], "large")
        sys_prompt = captured[0]["system"]
        self.assertIn("slow, normal, fast", sys_prompt)
        self.assertIn("small, normal, large", sys_prompt)
        self.assertIn("prompt_spec", sys_prompt)
        self.assertIn("ZERO 'Key: Value' cue prefixes", sys_prompt)

    def test_field_assist_secondary_camera_fields_paths_context_and_prefix_cleanup(self):
        # Preserve legacy 48-key FIELD_INSTRUCTIONS freeze
        self.assertEqual(len(field_assist.FIELD_INSTRUCTIONS), 48)
        self.assertNotIn("camera_secondary_movement", field_assist.FIELD_INSTRUCTIONS)
        self.assertNotIn("camera_secondary_direction", field_assist.FIELD_INSTRUCTIONS)

        # Aliases and dotted prompt_spec paths resolve cleanly
        self.assertEqual(field_assist._resolve_field_key("camera_secondary_movement"), "camera_secondary_movement")
        self.assertEqual(field_assist._resolve_field_key("secondary_movement"), "camera_secondary_movement")
        self.assertEqual(field_assist._resolve_field_key("camera_secondary_direction"), "camera_secondary_direction")
        self.assertEqual(field_assist._resolve_field_key("secondary_direction"), "camera_secondary_direction")
        self.assertEqual(
            field_assist._infer_from_field_path("shots[0].camera_chain.secondary_movement"),
            ("camera_secondary_movement", 1, None),
        )
        self.assertEqual(
            field_assist._infer_from_field_path("shots[0].camera_chain.secondary_direction"),
            ("camera_secondary_direction", 1, None),
        )

        # Prefix cleanup strips echoed secondary labels
        self.assertEqual(
            field_assist.clean_field_output("Secondary movement: Crane Up", "camera_secondary_movement"),
            "Crane Up",
        )
        self.assertEqual(
            field_assist.clean_field_output("Secondary direction: Sweeping ascent", "camera_secondary_direction"),
            "Sweeping ascent",
        )

        # build_prompts includes clash-prevention guidance and camera_chain secondary rows
        spec = _sample_v1_spec(advanced=True)
        spec["shots"][0]["camera_chain"]["secondary_movement"] = "Crane Up"
        spec["shots"][0]["camera_chain"]["secondary_direction"] = "Sweeping ascent lifting away from subject"

        sys_m, usr_m = field_assist.build_prompts(
            "camera_secondary_movement",
            "generate",
            shot_number=1,
            context={"prompt": ""},
            prompt_spec=spec,
            field_path="shots[0].camera_chain.secondary_movement",
        )
        self.assertIn("orthogonal", sys_m.lower())
        self.assertIn("Static Shot", sys_m)
        self.assertIn("Structured Camera Chain Context (Shot 1)", usr_m)
        self.assertIn("Secondary movement: Crane Up <<< TARGET >>>", usr_m)
        self.assertIn("Secondary direction: Sweeping ascent lifting away from subject", usr_m)

        sys_d, usr_d = field_assist.build_prompts(
            "camera_secondary_direction",
            "enhance",
            current_value="Sweeping ascent",
            shot_number=1,
            context={"prompt": ""},
            prompt_spec=spec,
            field_path="shots[0].camera_chain.secondary_direction",
        )
        self.assertIn("Secondary direction", sys_d)
        self.assertIn("Secondary direction: Sweeping ascent lifting away from subject <<< TARGET >>>", usr_d)

        # Path-only assist_field & detail_camera block assist work end-to-end
        async def fake_gen(system, user, images=(), **kwargs):
            if kwargs.get("response_format"):
                return json.dumps({
                    "fields": {
                        "camera_movement": "Orbit",
                        "camera_secondary_movement": "Secondary movement: Crane Up",
                        "camera_secondary_direction": "Secondary direction: Sweeping ascent lifting away",
                    }
                })
            return "Secondary movement: Crane Up"

        with mock.patch.object(story_backend, "load_ai_settings", return_value={"backend": "openai_compatible"}), \
             mock.patch.object(story_backend, "resolve_backend", return_value="openai_compatible"), \
             mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
            res_field = asyncio.run(
                field_assist.assist_field({
                    "field_path": "shots[0].camera_chain.secondary_movement",
                    "prompt_spec": spec,
                    "mode": "generate",
                    "style": "short",
                })
            )
            self.assertTrue(res_field["ok"])
            self.assertEqual(res_field["text"], "Crane Up")

            res_block = asyncio.run(
                field_assist.assist_block({
                    "block_key": "detail_camera",
                    "scope": "shot",
                    "shot_number": 1,
                    "mode": "generate",
                    "style": "short",
                    "prompt_spec": spec,
                    "fields": [
                        {"id": "f_m1", "field_path": "shots[0].camera_chain.movement", "current_value": ""},
                        {"id": "f_m2", "field_path": "shots[0].camera_chain.secondary_movement", "current_value": ""},
                        {"id": "f_d2", "field_path": "shots[0].camera_chain.secondary_direction", "current_value": ""},
                    ],
                })
            )
            self.assertTrue(res_block["ok"])
            self.assertEqual(res_block["fields"]["f_m2"], "Crane Up")
            self.assertEqual(res_block["fields"]["f_d2"], "Sweeping ascent lifting away")


class PromptConvertRouteTest(unittest.TestCase):
    def test_convert_route_deterministic_mode_converts_legacy_cues_and_reports_dropped_narratives(self):
        self.assertEqual(routes.CONVERT_PROMPT_ROUTE, "/h3c/prompts/convert")

        legacy_hybrid = (
            "subject_definitions:\n"
            "<Subject 1> is Nadia, young woman in a navy bomber jacket; appearance reference: @image1\n\n"
            "summary:\n"
            "[reference generation] <Subject 1> sprints through an alley.\n\n"
            "detailed_description:\n"
            "[Shot 1] Overlapping legacy prose describing high aerial shot of <Subject 1>.\n"
            "Composition: Low three-quarter framing\n"
            "Shot size: Medium wide shot\n"
            "Action: <Subject 1> lunges forward across wet asphalt\n"
            "Camera movement: Side tracking\n"
            "Camera speed: Fast\n"
            "End state: <Subject 1> skids behind an archway\n"
            "Lighting: Dim sodium spill\n"
            "Scene sound: Wet boot splashes\n"
            "[Shot 2] At 00:03.000, the camera cuts to a new shot.\n"
            "Action: <Subject 1> peeks around the archway\n\n"
            "overall_soundscape:\n"
            "Night rain.\n\n"
            "non_diegetic_music:\n"
            "N/A"
        )

        # Direct prompt conversion with carry_ms=500
        resp = asyncio.run(
            routes.prompt_convert(_FakeRequest({
                "mode": "deterministic",
                "prompt": legacy_hybrid,
                "carry_ms": 500,
            }))
        )
        self.assertEqual(resp.status, 200)
        body = json.loads(resp.text)
        self.assertTrue(body["ok"])
        self.assertEqual(body["mode"], "deterministic")
        self.assertEqual(body["prompt_spec"]["version"], 1)
        self.assertTrue(body["prompt_spec"]["advanced"])
        self.assertEqual(body["prompt_spec"]["shots"][1]["start_ms"], 2500)
        self.assertEqual(len(body["dropped_narratives"]), 1)
        self.assertEqual(body["dropped_narratives"][0]["shot"], 1)
        self.assertIn("Overlapping legacy prose", body["dropped_narratives"][0]["text"])
        self.assertNotIn("Composition:", body["compiled_prompt"])
        self.assertNotIn("Camera movement:", body["compiled_prompt"])
        self.assertNotIn("End state:", body["compiled_prompt"])
        self.assertIsInstance(body["warnings"], list)

        # Timeline + box_id lookup
        tl_json = json.dumps({"version": 1, "prompt": "", "boxes": [{"id": "b1", "prompt": legacy_hybrid}]})
        resp_box = asyncio.run(
            routes.prompt_convert(_FakeRequest({
                "mode": "deterministic",
                "timeline": tl_json,
                "box_id": "b1",
            }))
        )
        self.assertEqual(resp_box.status, 200)
        self.assertEqual(json.loads(resp_box.text)["prompt_spec"]["shots"][0]["camera_chain"]["speed"], "fast")

        # Invalid mode returns 400
        bad = asyncio.run(routes.prompt_convert(_FakeRequest({"mode": "magic", "prompt": "hi"})))
        self.assertEqual(bad.status, 400)

    def test_convert_route_ai_mode_decomposes_pure_prose_preserving_reference_and_dialogue_tokens(self):
        pure_prose = (
            "subject_definitions:\n"
            "<Subject 1> is Nadia, young woman in a navy bomber jacket; appearance reference: @image1\n\n"
            "detailed_description:\n"
            "[Shot 1] In a low three-quarter medium wide shot, <Subject 1> lunges forward across wet asphalt "
            "as the camera tracks sideways fast beside her. <Subject 1> (S1), urgent whispered, says: "
            "<d>[English] Move—now!</d> Wet boots splash through puddles.\n\n"
            "overall_soundscape:\n"
            "Night rain and drone rotors.\n\n"
            "non_diegetic_music:\n"
            "N/A"
        )

        seen_kwargs = []

        async def fake_ai_convert(system, user, images=(), **kwargs):
            seen_kwargs.append({"system": system, "user": user, "kwargs": kwargs})
            return json.dumps(_sample_v1_spec(advanced=True))

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_ai_convert):
            resp = asyncio.run(
                routes.prompt_convert(_FakeRequest({
                    "mode": "ai",
                    "prompt": pure_prose,
                    "advanced": True,
                }))
            )
        self.assertEqual(resp.status, 200)
        body = json.loads(resp.text)
        self.assertTrue(body["ok"])
        self.assertEqual(body["mode"], "ai")
        self.assertEqual(len(seen_kwargs), 1)
        expected_schema = prompt_spec.prompt_spec_json_schema(advanced=True, strict_llm=True)
        self.assertEqual(seen_kwargs[0]["kwargs"]["response_format"]["json_schema"]["schema"], expected_schema)

        compiled = body["compiled_prompt"]
        self.assertIn("@image1", compiled)
        self.assertIn("<Subject 1>", compiled)
        self.assertIn("<d>[English] Move—now!</d>", compiled)
        self.assertNotIn("Camera movement:", compiled)
        self.assertNotIn("Dialogue:", compiled)
        self.assertEqual(body["unparsed_prose_shots"], [])

    def test_convert_prompt_with_ai_preserves_exact_slot_names_without_double_prefix_and_warns_when_omitted(self):
        """Fix #1: rules.mentions() slots already include kind prefix; never emit @imageimage1/@audioaudio1."""
        src = (
            "subject_definitions:\n"
            "<Subject 1> is Nadia in a navy jacket; appearance reference: @image1; voice reference: @audio1\n\n"
            "detailed_description:\n"
            "[Shot 1] <Subject 1> sprints through the rainy alley.\n\n"
            "overall_soundscape:\n"
            "Rain.\n\n"
            "non_diegetic_music:\n"
            "N/A"
        )
        prompts_seen = []

        # Case A: LLM preserves BOTH @image1 and @audio1 -> zero omission notes, zero double-prefix in prompt
        spec_both = _sample_v1_spec(advanced=True)
        spec_both["subject_definitions"][0]["sources"] = [
            {"slot": "image1", "role": "appearance"},
            {"slot": "audio1", "role": "voice"},
        ]

        async def fake_both(system, user, images=(), **kwargs):
            prompts_seen.append(user)
            return json.dumps(spec_both)

        res_both = asyncio.run(
            story_writer.convert_prompt_with_ai(src, advanced=True, backend_ctx={"generate_text": fake_both})
        )
        self.assertIn("@image1", prompts_seen[0])
        self.assertIn("@audio1", prompts_seen[0])
        self.assertNotIn("@imageimage1", prompts_seen[0])
        self.assertNotIn("@audioaudio1", prompts_seen[0])
        self.assertEqual(res_both["notes"], [])

        # Case B: LLM drops @audio1 -> notes must flag omitted @audio1 (not @audioaudio1)
        spec_missing_audio = _sample_v1_spec(advanced=True)
        spec_missing_audio["subject_definitions"][0]["sources"] = [
            {"slot": "image1", "role": "appearance"},
        ]

        async def fake_missing_audio(system, user, images=(), **kwargs):
            return json.dumps(spec_missing_audio)

        res_miss = asyncio.run(
            story_writer.convert_prompt_with_ai(src, advanced=True, backend_ctx={"generate_text": fake_missing_audio})
        )
        self.assertEqual(len(res_miss["notes"]), 1)
        self.assertIn("@audio1", res_miss["notes"][0])
        self.assertNotIn("@audioaudio1", res_miss["notes"][0])


if __name__ == "__main__":
    unittest.main()
