"""Tests for persistent scene entity/spatial continuity ledger, pop-in/vanish auditor,
Story Writer continuity contract & same-scene cut memory upgrade, and CFG=1 positive occupancy lock."""

import asyncio
import copy
import json
import tempfile
import unittest
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    box_checks,
    entity_continuity,
    h3_prompt_compile as compiler,
    h3_prompt_ir as prompt_ir,
    prompt_spec,
    story_backend,
    story_writer,
    timeline as rules,
)


def _sample_bible():
    return {
        "entities": [
            {
                "id": "e1",
                "kind": "character",
                "name": "Elena",
                "description": "Woman in a dark wool coat",
                "pictures": ["image17"],
                "looks": [],
            },
            {
                "id": "e2",
                "kind": "character",
                "name": "Marco",
                "description": "Tall man in a grey canvas jacket",
                "pictures": ["image18"],
                "looks": [],
            },
            {
                "id": "e3",
                "kind": "place",
                "name": "Stone Kitchen",
                "description": "Warm stone kitchen with an iron stove and wooden table",
                "pictures": ["image19"],
                "looks": [],
            },
            {
                "id": "e4",
                "kind": "place",
                "name": "Rainy Alley",
                "description": "Narrow cobblestone alley slick with rain",
                "pictures": [],
                "looks": [],
            },
            {
                "id": "e5",
                "kind": "prop",
                "name": "Brass Lantern",
                "description": "Weathered brass oil lantern",
                "pictures": [],
                "looks": [],
            },
        ],
        "next": 6,
    }


def _advanced_spec_clip(
    *,
    subject_label="<Subject 1>",
    subject_desc="Elena, woman in a dark wool coat",
    slot="image17",
    shot_size="Medium shot",
    framing="low-angle three-quarter framing",
    posture="kneeling beside the iron stove",
    hands="resting her right hand on the brass handle",
    primary_action="<Subject 1> sets the kettle on the grate",
    final_state="<Subject 1> settles back on her heels watching the amber embers",
    movement="Pan Right",
    direction="toward the doorway",
    speed="slow",
):
    spec = prompt_spec.normalize_prompt_spec({
        "version": 1,
        "advanced": True,
        "mode": "full_ref",
        "task_types": ["reference generation"],
        "subject_definitions": [
            {
                "target": subject_label,
                "description": subject_desc,
                "sources": [{"slot": slot, "role": "appearance"}] if slot else [],
            }
        ],
        "summary": f"{subject_label} tends the stove.",
        "retention_analysis": [
            {
                "target": subject_label,
                "shots": [1],
                "scope": "",
                "relationship": "fully_preserved",
                "detail": f"Preserves {subject_label}.",
            }
        ],
        "style": "Live-action modern digital cinematography, warm tungsten practical light.",
        "shots": [
            {
                "number": 1,
                "start_ms": 0,
                "transition": "",
                "style": "",
                "composition": {"shot_size": shot_size, "framing": framing},
                "subject_state": {
                    "summary": f"{subject_label} crouched at the hearth",
                    "gaze": "focused on the stove",
                    "expression": "calm determination",
                    "breathing": "",
                    "posture": posture,
                    "hands": hands,
                },
                "action_chain": {
                    "initial_state": f"{subject_label} holds the kettle",
                    "trigger": "coals glow",
                    "primary_action": primary_action,
                    "additional_actions": [],
                    "displacement": "",
                    "contact_or_reaction": "",
                    "final_state": final_state,
                },
                "camera_chain": {
                    "position": "eye-level",
                    "movement": movement,
                    "direction": direction,
                    "secondary_movement": "",
                    "secondary_direction": "",
                    "speed": speed,
                    "amplitude": "small",
                    "subject_followed": subject_label,
                    "focus": f"sharp on {subject_label}",
                    "depth_of_field": "shallow depth of field",
                },
                "lighting": {"lighting": "Warm tungsten practical light"},
                "dialogue": [],
                "scene_sound": "Soft kettle clink.",
            }
        ],
        "overall_soundscape": "Quiet hearth crackle.",
        "non_diegetic_music": "N/A",
    })
    return prompt_spec.validate_prompt_spec(spec)


class EntityContinuityLedgerTest(unittest.TestCase):
    def test_symbolic_scene_ledger_tracks_on_stage_off_stage_place_and_new_scene_reset(self):
        spec1 = _advanced_spec_clip()
        tl = {
            "version": 1,
            "requires": [prompt_spec.FEATURE],
            "prompt": "",
            "pictures": [
                {"slot": "image17", "file": {"filename": "elena.png", "subfolder": "", "type": "input"}},
                {"slot": "image18", "file": {"filename": "marco.png", "subfolder": "", "type": "input"}},
                {"slot": "image19", "file": {"filename": "kitchen.png", "subfolder": "", "type": "input"}},
            ],
            "bible": _sample_bible(),
            "boxes": [
                {
                    "id": "b1",
                    "frames": 107,
                    "seed": 1,
                    "cut": False,
                    "memory": "cast",
                    "prompt_spec": spec1,
                    "prompt": prompt_spec.compile_prompt_spec(spec1),
                    "cast": {"<Subject 1>": "e1"},
                    "schedule": {"entities": ["e1"], "place": "e3"},
                    "ending_summary": "",  # Blank -> synthesized from prompt_spec!
                },
                {
                    "id": "b2",
                    "frames": 102,
                    "seed": 2,
                    "cut": False,
                    "memory": "cast",
                    "prompt": "Elena looks up as the wooden door opens and Marco enters the kitchen.",
                    "schedule": {"entities": ["e1", "e2"], "place": None},
                    "ending_summary": "Marco walks out through the back doorway while Elena remains by the stove.",
                },
                {
                    "id": "b3",
                    "frames": 107,
                    "seed": 3,
                    "cut": True,
                    "new_scene": False,
                    "memory": "cast",
                    "prompt": "Close-up of Elena pouring hot tea at the wooden table, saying <d>[English] Marco left in a hurry.</d>",
                    "schedule": {"entities": ["e1"], "place": None},
                    "ending_summary": "Elena holds the ceramic cup with both hands.",
                },
                {
                    "id": "b4",
                    "frames": 107,
                    "seed": 4,
                    "cut": True,
                    "new_scene": True,
                    "memory": "cast",
                    "prompt": "Marco strides down the rain-slick cobblestones holding the Brass Lantern.",
                    "schedule": {"entities": ["e2", "e5"], "place": "e4"},
                    "ending_summary": "Marco pauses at the alley corner.",
                },
            ],
        }

        ledger = entity_continuity.build_scene_ledger(tl)
        self.assertEqual(len(ledger), 4)

        # Clip 1: synthesized ending_state + outgoing_camera from prompt_spec when ending_summary is blank
        c1 = ledger[0]
        self.assertEqual(c1["scene_id"], 1)
        self.assertEqual(c1["join_kind"], "opening")
        self.assertEqual([e["name"] for e in c1["on_stage_entities"]], ["Elena"])
        self.assertEqual(c1["off_stage_entities"], [])
        self.assertEqual(c1["active_place"]["name"], "Stone Kitchen")
        self.assertEqual(c1["ending_state_source"], "prompt_spec")
        self.assertIn("settles back on her heels", c1["ending_state"])
        self.assertIn("Elena", c1["ending_state"])
        self.assertIn("Pan Right", c1["outgoing_camera"]["summary"])
        self.assertEqual(c1["outgoing_camera"]["shot_size"], "Medium shot")

        # Clip 2: Marco enters cleanly, then exits at end while Elena stays on-stage!
        # Also active_place is inherited from Clip 1 even though schedule.place is None.
        c2 = ledger[1]
        self.assertEqual(c2["scene_id"], 1)
        self.assertEqual(c2["join_kind"], "continue")
        self.assertEqual([e["name"] for e in c2["entered_entities"]], ["Marco"])
        self.assertTrue(c2["entered_entities"][0]["motivated"])
        self.assertEqual([e["name"] for e in c2["exited_entities"]], ["Marco"])
        self.assertEqual([e["name"] for e in c2["on_stage_entities"]], ["Elena"])
        self.assertEqual([e["name"] for e in c2["off_stage_entities"]], ["Marco"])
        self.assertEqual(c2["off_stage_entities"][0]["exited_in_box"], "b2")
        self.assertEqual(c2["active_place"]["name"], "Stone Kitchen")

        # Clip 3: Same-scene cut; Marco mentioned ONLY inside <d>...</d> dialogue does NOT bring him back on stage!
        c3 = ledger[2]
        self.assertEqual(c3["scene_id"], 1)
        self.assertEqual(c3["join_kind"], "cut")
        self.assertEqual([e["name"] for e in c3["incoming_off_stage_entities"]], ["Marco"])
        self.assertEqual([e["name"] for e in c3["on_stage_entities"]], ["Elena"])
        self.assertEqual([e["name"] for e in c3["off_stage_entities"]], ["Marco"])
        self.assertEqual(c3["active_place"]["name"], "Stone Kitchen")

        # Clip 4: new_scene=True resets off_stage_entities and switches scene_id & active_place cleanly
        c4 = ledger[3]
        self.assertEqual(c4["scene_id"], 2)
        self.assertEqual(c4["join_kind"], "new_scene")
        self.assertEqual(c4["incoming_off_stage_entities"], [])
        self.assertEqual(c4["off_stage_entities"], [])
        self.assertEqual({e["name"] for e in c4["on_stage_entities"]}, {"Marco", "Brass Lantern"})
        self.assertEqual(c4["active_place"]["name"], "Rainy Alley")

        # Clean sequence emits ZERO continuity warnings
        self.assertEqual(entity_continuity.audit_timeline_continuity(tl), [])

        # Also works identically when passed a parsed `rules.Timeline` object
        parsed = rules.parse(json.dumps(tl))
        parsed_ledger = entity_continuity.build_scene_ledger(parsed)
        self.assertEqual([item["on_stage_entities"] for item in parsed_ledger], [item["on_stage_entities"] for item in ledger])
        self.assertEqual(entity_continuity.audit_timeline_continuity(parsed), [])

    def test_auditor_detects_pop_in_exited_respawn_vanish_place_jump_and_cut_memory_off(self):
        tl = {
            "version": 1,
            "prompt": "",
            "bible": _sample_bible(),
            "boxes": [
                {
                    "id": "b1",
                    "frames": 107,
                    "seed": 1,
                    "cut": False,
                    "memory": "cast",
                    "prompt": "Wide shot of Elena standing alone at the wooden table in the Stone Kitchen.",
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    # Pop-in #1: Marco appears out of nowhere on a `continue` join with no entrance or reveal!
                    "id": "b2",
                    "frames": 102,
                    "seed": 2,
                    "cut": False,
                    "memory": "cast",
                    "prompt": "Medium shot of Elena and Marco drinking coffee together at the table.",
                    "schedule": {"entities": ["e1", "e2"], "place": "e3"},
                },
                {
                    # Vanish: Marco vanishes on a `continue` join with no exit verb and no pan-away / macro insert!
                    "id": "b3",
                    "frames": 102,
                    "seed": 3,
                    "cut": False,
                    "memory": "cast",
                    "prompt": "Wide shot of Elena standing alone by the stove in the Stone Kitchen.",
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    # Same-scene cut with memory="off" AND place jump (Stone Kitchen -> Rainy Alley) without new_scene!
                    "id": "b4",
                    "frames": 107,
                    "seed": 4,
                    "cut": True,
                    "new_scene": False,
                    "memory": "off",
                    "prompt": "Elena stands in the Rainy Alley looking up at the dark sky.",
                    "schedule": {"entities": ["e1"], "place": "e4"},
                },
            ],
        }

        diags = entity_continuity.audit_timeline_continuity(tl)
        by_box = {(d["box_id"], d["code"]): d for d in diags}

        self.assertIn(("b2", "unannounced_entity_pop_in"), by_box)
        self.assertEqual(by_box[("b2", "unannounced_entity_pop_in")]["entity"], "Marco")
        self.assertFalse(by_box[("b2", "unannounced_entity_pop_in")]["previously_exited"])

        self.assertIn(("b3", "unexplained_entity_vanish"), by_box)
        self.assertEqual(by_box[("b3", "unexplained_entity_vanish")]["entity"], "Marco")

        self.assertIn(("b4", "same_scene_cut_memory_off"), by_box)
        self.assertEqual(by_box[("b4", "same_scene_cut_memory_off")]["suggested_memory"], "cast")

        self.assertIn(("b4", "place_jump_without_new_scene"), by_box)
        self.assertEqual(by_box[("b4", "place_jump_without_new_scene")]["previous_place"], "Stone Kitchen")
        self.assertEqual(by_box[("b4", "place_jump_without_new_scene")]["next_place"], "Rainy Alley")

        # Verify box_checks lightweight hook surfaces diagnostics when include_entity_continuity=True
        # while staying empty by default for legacy status callers.
        parsed = rules.parse(json.dumps(tl))
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(box_checks.seam_warnings(folder, parsed, {}), {})
            hooked = box_checks.seam_warnings(folder, parsed, {}, include_entity_continuity=True)
            self.assertIn(1, hooked)
            self.assertIn(2, hooked)
            self.assertIn(3, hooked)

    def test_exited_entity_cannot_respawn_via_camera_pan_without_entrance_while_shot_reverse_shot_passes(self):
        # Part A: Exited character reappearing on a camera pan (no entrance/return verb) MUST flag pop-in
        tl_exited = {
            "version": 1,
            "prompt": "",
            "bible": _sample_bible(),
            "boxes": [
                {
                    "id": "b1",
                    "frames": 107,
                    "seed": 1,
                    "cut": False,
                    "memory": "cast",
                    "prompt": "Elena and Marco argue; Marco exits the room and closes the door behind him.",
                    "schedule": {"entities": ["e1", "e2"], "place": "e3"},
                },
                {
                    "id": "b2",
                    "frames": 102,
                    "seed": 2,
                    "cut": False,
                    "memory": "cast",
                    "prompt": "The camera pans right to reveal Marco sitting calmly at the kitchen table.",
                    "schedule": {"entities": ["e1", "e2"], "place": "e3"},
                },
            ],
        }
        diags = entity_continuity.audit_timeline_continuity(tl_exited)
        self.assertEqual(len(diags), 1)
        self.assertEqual(diags[0]["code"], "unannounced_entity_pop_in")
        self.assertEqual(diags[0]["entity"], "Marco")
        self.assertTrue(diags[0]["previously_exited"])
        self.assertEqual(diags[0]["exited_in_box"], "b1")

        # When Marco physically walks back in, zero warnings!
        tl_returned = copy.deepcopy(tl_exited)
        tl_returned["boxes"][1]["prompt"] = "The door opens again and Marco walks back into the kitchen."
        self.assertEqual(entity_continuity.audit_timeline_continuity(tl_returned), [])

        # Part B: Shot / reverse-shot across same-scene cuts AND camera pan-away / macro insert on continuations pass cleanly
        tl_srs = {
            "version": 1,
            "prompt": "",
            "bible": _sample_bible(),
            "boxes": [
                {
                    "id": "s1",
                    "frames": 107,
                    "seed": 1,
                    "cut": False,
                    "memory": "cast",
                    "prompt": "Two-shot of Elena and Marco talking across the kitchen table.",
                    "schedule": {"entities": ["e1", "e2"], "place": "e3"},
                },
                {
                    "id": "s2",
                    "frames": 107,
                    "seed": 2,
                    "cut": True,
                    "new_scene": False,
                    "memory": "cast",
                    "prompt": "Close-up on Elena listening intently.",
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "s3",
                    "frames": 107,
                    "seed": 3,
                    "cut": True,
                    "new_scene": False,
                    "memory": "cast",
                    "prompt": "Reverse close-up on Marco answering quietly.",
                    "schedule": {"entities": ["e2"], "place": "e3"},
                },
                {
                    "id": "s4",
                    "frames": 102,
                    "seed": 4,
                    "cut": False,
                    "memory": "cast",
                    "prompt": "Extreme close-up insert of Marco's fingers tapping the wooden table.",
                    "schedule": {"entities": ["e2"], "place": "e3"},
                },
            ],
        }
        self.assertEqual(entity_continuity.audit_timeline_continuity(tl_srs), [])
        srs_ledger = entity_continuity.build_scene_ledger(tl_srs)
        # Both Elena and Marco remain on-stage in the room throughout shot/reverse-shot and macro insert
        self.assertEqual({e["name"] for e in srs_ledger[-1]["on_stage_entities"]}, {"Elena", "Marco"})

    def test_multitrack_isolation_and_bible_free_subject_definitions_auditing(self):
        # Track v2 cutaway must not trigger vanish/pop-in on Track v1's continuous scene
        tl_tracks = {
            "version": 1,
            "requires": ["timeline-tracks-1"],
            "tracks": [
                {"id": "v1", "type": "video", "name": "Video 1"},
                {"id": "v2", "type": "video", "name": "Cutaway V2"},
            ],
            "boxes": [
                {
                    "id": "a1",
                    "track": "v1",
                    "start": 0,
                    "frames": 56,
                    "cut": True,
                    "memory": "scene",
                    "prompt": (
                        "subject_definitions:\n"
                        "<Subject 1> is Nadia, a violinist in an emerald dress; appearance reference: @image1\n\n"
                        "detailed_description:\n[Shot 1] Medium shot of <Subject 1> tuning her violin.\n\n"
                        "overall_soundscape:\nQuiet studio.\n\nnon_diegetic_music:\nN/A"
                    ),
                },
                {
                    "id": "cutaway",
                    "track": "v2",
                    "start": 20,
                    "frames": 22,
                    "cut": True,
                    "memory": "off",
                    "prompt": (
                        "subject_definitions:\n"
                        "<Subject 1> is Victor, an elderly conductor; appearance reference: @image2\n\n"
                        "detailed_description:\n[Shot 1] Close-up of <Subject 1> watching.\n\n"
                        "overall_soundscape:\nN/A\n\nnon_diegetic_music:\nN/A"
                    ),
                },
                {
                    "id": "a2",
                    "track": "v1",
                    "start": 56,
                    "frames": 51,
                    "cut": False,
                    "memory": "scene",
                    "prompt": (
                        "subject_definitions:\n"
                        "<Subject 1> is Nadia, a violinist in an emerald dress; appearance reference: @image1\n"
                        "<Subject 2> is Julian, a cellist in a black vest; appearance reference: @image3\n\n"
                        "detailed_description:\n[Shot 1] Medium shot of <Subject 1> and <Subject 2> playing together.\n\n"
                        "overall_soundscape:\nStrings.\n\nnon_diegetic_music:\nN/A"
                    ),
                },
            ],
        }
        diags = entity_continuity.audit_timeline_continuity(tl_tracks)
        # Victor on v2 does not leak into v1, and Julian's unmotivated pop-in on v1 a2 IS caught without a bible!
        self.assertEqual(len(diags), 1)
        self.assertEqual(diags[0]["box_id"], "a2")
        self.assertEqual(diags[0]["code"], "unannounced_entity_pop_in")
        self.assertEqual(diags[0]["entity"], "Julian")

    def test_same_scene_cut_pop_in_empty_room_pop_in_and_unauthored_stub_seeding(self):
        # 1. Empty authored room in Clip 1 -> unmotivated pop-in on same-scene cut Clip 2 is caught;
        #    camera-reveal cut ("cuts to reveal Elena...") passes cleanly.
        tl_empty_room = {
            "version": 1,
            "prompt": "",
            "bible": _sample_bible(),
            "boxes": [
                {
                    "id": "e_open",
                    "frames": 107,
                    "seed": 1,
                    "cut": False,
                    "memory": "cast",
                    "prompt": "Wide establishing shot of the empty Stone Kitchen at dawn; steam rises from the stove.",
                    "schedule": {"entities": [], "place": "e3"},
                },
                {
                    "id": "e_cut_pop",
                    "frames": 107,
                    "seed": 2,
                    "cut": True,
                    "new_scene": False,
                    "memory": "cast",
                    "prompt": "Medium shot of Elena seated at the kitchen table reading a ledger.",
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
            ],
        }
        diags = entity_continuity.audit_timeline_continuity(tl_empty_room)
        self.assertEqual([d["code"] for d in diags], ["unannounced_entity_pop_in"])
        self.assertEqual(diags[0]["join_kind"], "cut")
        self.assertEqual(diags[0]["entity"], "Elena")

        tl_reveal_cut = copy.deepcopy(tl_empty_room)
        tl_reveal_cut["boxes"][1]["prompt"] = "The camera cuts to reveal Elena stepping into the doorway of the Stone Kitchen."
        self.assertEqual(entity_continuity.audit_timeline_continuity(tl_reveal_cut), [])

        # 2. Completely unauthored blank Clip 1 stub does NOT emit a false pop-in on Clip 2
        tl_stub = {
            "version": 1,
            "prompt": "",
            "bible": _sample_bible(),
            "boxes": [
                {"id": "stub1", "frames": 107, "seed": 1, "cut": False, "memory": "scene", "prompt": ""},
                {
                    "id": "authored2",
                    "frames": 102,
                    "seed": 2,
                    "cut": False,
                    "memory": "cast",
                    "prompt": "Elena stands at the kitchen window.",
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
            ],
        }
        self.assertEqual(entity_continuity.audit_timeline_continuity(tl_stub), [])


class StoryWriterContinuityContractTest(unittest.TestCase):
    def setUp(self):
        story_writer.WRITER_JOBS.jobs.clear()

    def tearDown(self):
        story_writer.WRITER_JOBS.jobs.clear()

    def test_expand_clip_injects_continuity_contract_synthesizes_blank_ending_and_upgrades_cut_memory(self):
        spec1 = _advanced_spec_clip()
        tl = {
            "version": 1,
            "requires": [prompt_spec.FEATURE],
            "prompt": "",
            "pictures": [
                {"slot": "image17", "file": {"filename": "elena.png", "subfolder": "", "type": "input"}},
                {"slot": "image18", "file": {"filename": "marco.png", "subfolder": "", "type": "input"}},
                {"slot": "image19", "file": {"filename": "kitchen.png", "subfolder": "", "type": "input"}},
            ],
            "bible": _sample_bible(),
            "boxes": [
                {
                    "id": "b1",
                    "frames": 107,
                    "seed": 1,
                    "cut": False,
                    "memory": "cast",
                    "prompt_spec": spec1,
                    "prompt": prompt_spec.compile_prompt_spec(spec1),
                    "cast": {"<Subject 1>": "e1"},
                    "schedule": {"entities": ["e1"], "place": "e3"},
                    "ending_summary": "",  # Intentionally blank to test synthesis in expand_clip!
                },
                {
                    "id": "b2",
                    "frames": 102,
                    "seed": 2,
                    "cut": False,
                    "memory": "cast",
                    "prompt": "Marco enters briefly, sets down a parcel, and walks out through the side doorway.",
                    "schedule": {"entities": ["e1", "e2"], "place": "e3"},
                    "ending_summary": "Marco exits through the side doorway while Elena turns toward the parcel.",
                },
                {
                    # Same-scene cut with memory="off" -> must auto-upgrade to "cast"!
                    "id": "b3",
                    "frames": 107,
                    "seed": 3,
                    "cut": True,
                    "new_scene": False,
                    "memory": "off",
                    "beat": "Overhead angle on Elena untying the parcel string at the kitchen table.",
                    "prompt": "",
                },
            ],
        }

        captured_users = []

        async def fake_gen(system, user, images=(), **kwargs):
            captured_users.append(user)
            return json.dumps({
                "prompt": "Overhead close-up of Elena untying the parcel string on the wooden table.",
                "ending_summary": "Elena lifts the lid of the parcel.",
                "cast": ["Elena"],
                "place": "Stone Kitchen",
                "sound_note": "Rustling paper.",
                "cast_updates": {"upsert": [], "remove": [], "style": ""},
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
            res = asyncio.run(story_writer.expand_clip(tl, "b3", backend_ctx={}))

        self.assertEqual(len(captured_users), 1)
        user_prompt = captured_users[0]
        # 1. Synthesized ending from Clip 1 (blank ending_summary) was injected into Live preceding clips!
        self.assertIn("settles back on her heels", user_prompt)
        # 2. Explicit 3-part Continuity Contract was injected into expand_clip!
        self.assertIn("ON-STAGE ROSTER: Elena [e1]", user_prompt)
        self.assertIn("OFF-STAGE / EXITED (DO NOT SPAWN WITHOUT EXPLICIT ENTRANCE ACTION): Marco [e2] (exited in Clip 2)", user_prompt)
        self.assertIn("INCOMING SEAM STATE:", user_prompt)
        self.assertIn("Stone Kitchen [e3]", user_prompt)
        # 3. Same-scene cut memory="off" was auto-upgraded to "cast" because Cast is scheduled!
        self.assertEqual(res["timeline"]["boxes"][2]["memory"], "cast")

        # 4. Without Cast entities, same-scene cut memory="off" auto-upgrades to "scene",
        # while a continuing clip (`cut=False`) with memory="off" keeps memory="off"!
        tl_no_cast = {
            "version": 1,
            "prompt": "",
            "boxes": [
                {"id": "x1", "frames": 107, "seed": 1, "cut": False, "memory": "off", "prompt": "A sunlit kitchen."},
                {"id": "x2", "frames": 107, "seed": 2, "cut": True, "new_scene": False, "memory": "off", "beat": "Reverse angle on stove.", "prompt": ""},
                {"id": "x3", "frames": 102, "seed": 3, "cut": False, "new_scene": False, "memory": "off", "beat": "Kettle steams.", "prompt": ""},
            ],
        }

        async def fake_plain(system, user, images=(), **kwargs):
            return json.dumps({
                "prompt": "Medium shot of the iron stove as steam rises.",
                "ending_summary": "Steam curls toward the window.",
                "cast": [],
                "place": "",
                "sound_note": "",
                "cast_updates": {"upsert": [], "remove": [], "style": ""},
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_plain):
            r_cut = asyncio.run(story_writer.expand_clip(tl_no_cast, "x2", update_cast=False, backend_ctx={}))
            r_cont = asyncio.run(story_writer.expand_clip(r_cut["timeline"], "x3", update_cast=False, backend_ctx={}))

        self.assertEqual(r_cont["timeline"]["boxes"][1]["memory"], "scene")
        self.assertEqual(r_cont["timeline"]["boxes"][2]["memory"], "off")

    def test_outline_injects_continuity_contract_and_upgrades_existing_same_scene_cut_memory(self):
        tl = {
            "version": 1,
            "prompt": "",
            "bible": _sample_bible(),
            "boxes": [
                {
                    "id": "r1",
                    "frames": 107,
                    "seed": 1,
                    "cut": False,
                    "memory": "cast",
                    "prompt": "Elena and Marco talk in the Stone Kitchen; Marco exits through the door.",
                    "schedule": {"entities": ["e1", "e2"], "place": "e3"},
                    "ending_summary": "Marco exits through the door leaving Elena alone at the table.",
                },
                {
                    "id": "u2",
                    "frames": 107,
                    "seed": 2,
                    "cut": True,
                    "new_scene": False,
                    "memory": "off",
                    "prompt": "",
                    "beat": "",
                },
            ],
        }

        captured_outline_users = []

        async def fake_outline(system, user, images=(), **kwargs):
            captured_outline_users.append(user)
            return json.dumps({
                "title": "Kitchen Departure",
                "continuity_notes": "Marco has left.",
                "style": "",
                "cast_updates": {"upsert": [], "remove": [], "style": ""},
                "suggestions": [],
                "beats": [
                    {
                        "beat": "Close-up on Elena reading the letter alone at the table.",
                        "seconds": 4.5,
                        "join": "cut",
                        "cast": ["Elena"],
                        "place": "Stone Kitchen",
                    }
                ],
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_outline):
            outlined = asyncio.run(
                story_writer.outline(
                    tl,
                    replace_existing=False,
                    rendered_ids={"r1"},
                    backend_ctx={},
                )
            )

        self.assertEqual(len(captured_outline_users), 1)
        u_text = captured_outline_users[0]
        self.assertIn("ON-STAGE ROSTER:", u_text)
        self.assertIn("OFF-STAGE / EXITED (DO NOT SPAWN WITHOUT EXPLICIT ENTRANCE ACTION):", u_text)
        self.assertIn("INCOMING SEAM STATE:", u_text)
        # Existing unrendered same-scene cut u2 had memory="off" -> auto-upgraded to "cast"!
        self.assertEqual(outlined["timeline"]["boxes"][1]["memory"], "cast")


class Cfg1PositiveOccupancyLockTest(unittest.TestCase):
    def test_positive_occupancy_clause_and_injection_exclude_places_props_crowds_and_negations(self):
        # 1. Singular & plural positive literal clauses with zero negative bystander nouns
        c1 = entity_continuity.build_positive_occupancy_clause(["<Subject 1>"])
        self.assertEqual(c1, "Only <Subject 1> occupies the scene; background doorways and walkways remain clear.")
        c2 = entity_continuity.build_positive_occupancy_clause(["<Subject 1>", "<Subject 2>"])
        self.assertEqual(
            c2,
            "Only <Subject 1> and <Subject 2> occupy the scene; background doorways and walkways remain clear.",
        )
        c_empty = entity_continuity.build_positive_occupancy_clause([], empty_room=True)
        self.assertIn("unoccupied", c_empty)
        for clause in (c1, c2, c_empty):
            for forbidden in ("no strangers", "no bystanders", "no other people", "nobody else"):
                self.assertNotIn(forbidden, clause.lower())

        # 2. Smart crowd suppression skips bustling/crowd prompts automatically
        crowd_clause = entity_continuity.build_positive_occupancy_clause(
            ["<Subject 1>"],
            prompt_context="[Shot 1] <Subject 1> walks through a bustling market surrounded by shoppers and pedestrians.",
            smart=True,
        )
        self.assertEqual(crowd_clause, "")

        # 3. `inject_positive_occupancy_lock` filters out places & inanimate props, injects inside [Shot 1] before [Shot 2], and is idempotent
        structured_prompt = (
            "subject_definitions:\n"
            "<Subject 1> is Elena, a woman in a dark wool coat; appearance reference: @image17\n"
            "<Subject 2> is the Stone Kitchen, a rustic room; environment reference: @image19\n"
            "<Subject 3> is a weathered brass oil lantern\n\n"
            "summary:\n"
            "[reference generation] <Subject 1> lifts <Subject 3> in <Subject 2>.\n\n"
            "retention_analysis:\n"
            "<Subject 1> (appears in [Shot 1]): fully_preserved - Preserves Elena.\n\n"
            "detailed_description:\n"
            "Clean modern digital cinematography.\n"
            "[Shot 1] Medium shot of <Subject 1> lifting <Subject 3> in <Subject 2>.\n"
            "[Shot 2] At 00:02.000, the camera cuts to a close-up of <Subject 1>'s face.\n\n"
            "overall_soundscape:\n"
            "Quiet room tone.\n\n"
            "non_diegetic_music:\n"
            "N/A"
        )
        locked_once = entity_continuity.inject_positive_occupancy_lock(structured_prompt)
        locked_twice = entity_continuity.inject_positive_occupancy_lock(locked_once)
        self.assertEqual(locked_once, locked_twice, "Injection must be strictly idempotent")
        self.assertIn("Only <Subject 1> occupies the scene; background doorways and walkways remain clear.", locked_once)
        self.assertNotIn("<Subject 2> occupy", locked_once)
        self.assertNotIn("<Subject 3> occupy", locked_once)
        # Clause sits inside [Shot 1], strictly before [Shot 2] and overall_soundscape
        self.assertLess(
            locked_once.index("Only <Subject 1> occupies the scene"),
            locked_once.index("[Shot 2]"),
        )

        # 4. Ledger-backed T2VA injection resolves character names or empty-room lock after exit
        tl_t2va = {
            "version": 1,
            "prompt": "",
            "bible": _sample_bible(),
            "boxes": [
                {
                    "id": "t1",
                    "frames": 107,
                    "seed": 1,
                    "cut": False,
                    "prompt": "Elena sets the mug down and exits the kitchen.",
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "t2",
                    "frames": 102,
                    "seed": 2,
                    "cut": False,
                    "prompt": "The ceramic mug steams quietly on the wooden table.",
                    "schedule": {"entities": [], "place": "e3"},
                },
            ],
        }
        p1_locked = entity_continuity.inject_positive_occupancy_lock(
            tl_t2va["boxes"][0]["prompt"], timeline_dict=tl_t2va, box_index=0
        )
        self.assertIn("Only Elena occupies the scene; background doorways and walkways remain clear.", p1_locked)
        p2_locked = entity_continuity.inject_positive_occupancy_lock(
            tl_t2va["boxes"][1]["prompt"], timeline_dict=tl_t2va, box_index=1
        )
        self.assertIn("The space stands clear and unoccupied; background doorways and walkways remain clear.", p2_locked)

    def test_h3_prompt_compile_opt_in_occupancy_lock_preserves_default_and_excludes_environment_subjects(self):
        slots = rules.Slots(
            "ref2va",
            ["image1", "image2"],
            [],
            "",
            "",
            {"image1": "<Picture 1>", "image2": "<Picture 2>"},
        )
        ctx = prompt_ir.PromptContext("Ref2VA", slots, 107, 0)
        analysis = {
            "subjects": [
                {
                    "id": "subject_1",
                    "definition": "Elena, a young woman in a dark wool coat",
                    "sources": [{"reference": "image1", "role": "appearance"}],
                },
                {
                    "id": "subject_2",
                    "definition": "the kitchen, a small stone kitchen with an iron stove",
                    "sources": [{"reference": "image2", "role": "environment"}],
                },
            ],
            "picture_anchors": [],
            "video_roles": [],
            "audio_roles": [],
        }
        data = {
            "style": "Clean modern digital cinematography, warm tungsten light.",
            "summary": "subject_1 waits quietly in subject_2.",
            "retention": {
                "subject_1": {"relationship": "fully_preserved", "detail": "Consistent coat and face."},
                "subject_2": {"relationship": "fully_preserved", "detail": "Consistent stone kitchen."},
            },
            "speakers": [],
            "shots": [
                {
                    "number": 1,
                    "cut": False,
                    "start_ms": 0,
                    "composition": "Medium shot of subject_1 standing in subject_2.",
                    "actions": ["subject_1 rests her hand on the table."],
                    "references": [
                        {"target": "subject_1", "detail": "standing by the table"},
                        {"target": "subject_2", "detail": "provides the room setting"},
                    ],
                    "camera": {"type": "Static Shot", "amplitude": "normal", "speed": "normal"},
                    "dialogue": [],
                    "diegetic_audio": ["Soft clock ticking."],
                }
            ],
            "soundscape_references": [],
            "music_references": [],
            "overall_soundscape": "Quiet room tone.",
            "non_diegetic_music": "N/A",
        }

        default_out = compiler.compile_prompt(copy.deepcopy(data), ctx, copy.deepcopy(analysis))
        self.assertNotIn("occupies the scene", default_out)

        locked_out = compiler.compile_prompt(
            copy.deepcopy(data),
            ctx,
            copy.deepcopy(analysis),
            occupancy_lock="auto",
        )
        self.assertIn("Only <Subject 1> occupies the scene; background doorways and walkways remain clear.", locked_out)
        self.assertNotIn("<Subject 2> occupy", locked_out)

        # Smart suppression when the shot depicts a crowd
        crowd_data = copy.deepcopy(data)
        crowd_data["shots"][0]["actions"] = ["subject_1 walks past a bustling crowd of commuters."]
        crowd_out = compiler.compile_prompt(
            crowd_data,
            ctx,
            copy.deepcopy(analysis),
            occupancy_lock="auto",
        )
        self.assertNotIn("occupies the scene", crowd_out)


if __name__ == "__main__":
    unittest.main()
