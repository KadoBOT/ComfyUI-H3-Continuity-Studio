"""Tests for h3_continuity.cutaway_broll: context analysis, ranked recipes, continuity-safe windows, and rules.parse."""

import copy
import json
import re
import unittest

from h3_continuity import cutaway_broll as cb, layers, timeline as rules
from h3_continuity.timeline_api import contracts


def diner_timeline(*, downstream_cut: bool = False) -> dict:
    wav = {"type": "input", "filename": "diner_line.wav", "subfolder": ""}
    return {
        "version": 1,
        "prompt": "Cinematic harbor noir.",
        "requires": ["dialogue-cues-1"],
        "bible": {
            "next": 5,
            "style": {"look": "warm amber tungsten booth light and cool rain reflections"},
            "entities": [
                {
                    "id": "e1",
                    "kind": "character",
                    "name": "Mara",
                    "description": "young courier in a dark olive rain trench coat",
                    "pictures": ["image1"],
                    "looks": [],
                    "pins": [{"box": "b1", "frame": 12}],
                },
                {
                    "id": "e2",
                    "kind": "character",
                    "name": "Cole",
                    "description": "weathered detective in a charcoal wool coat",
                    "pictures": ["image2"],
                    "looks": [],
                    "pins": [{"box": "b1", "frame": 40}],
                },
                {
                    "id": "e3",
                    "kind": "place",
                    "name": "Harbor Diner",
                    "description": "rain-streaked harbor diner booth with fogged glass",
                    "pictures": ["image3"],
                    "looks": [],
                    "pins": [],
                },
                {
                    "id": "e4",
                    "kind": "prop",
                    "name": "Brass Compass",
                    "description": "tarnished brass pocket compass on the tabletop",
                    "pictures": ["image4"],
                    "looks": [],
                    "pins": [],
                },
            ],
        },
        "audio_clips": [
            {
                "slot": "audio1",
                "file": wav,
                "start": 0.0,
                "source_start": 0.0,
                "duration": 12.0,
                "source_duration": 12.0,
            }
        ],
        "dialogue": {
            "version": 1,
            "cues": [
                {
                    "id": "cue1",
                    "recording": {"slot": "audio1", "file": wav},
                    "start": 2.6,
                    "end": 5.2,
                    "speaker": "Mara",
                    "text": "The beacon turned north before midnight.",
                    "portrayal": "on_screen",
                }
            ],
            "observed": [],
        },
        "boxes": [
            {
                "id": "b1",
                "frames": 56,
                "exact": True,
                "cut": True,
                "new_scene": True,
                "seed": 101,
                "prompt": "Two-shot inside Harbor Diner (@image3) as Mara (@image1) and Cole (@image2) sit across the booth.",
                "first": "",
                "last": "",
                "schedule": {"entities": ["e1", "e2"], "place": "e3"},
                "cast": {"Mara": "e1", "Cole": "e2"},
            },
            {
                "id": "b2",
                "frames": 107,
                "exact": True,
                "cut": True,
                "seed": 202,
                "prompt": "Medium shot of Mara (@image1) speaking beside the Brass Compass (@image4) in warm amber lamp light.",
                "first": "",
                "last": "",
                "schedule": {"entities": ["e1", "e4"], "place": "e3"},
                "cast": {"Mara": "e1", "Brass Compass": "e4"},
            },
            {
                "id": "b3",
                "frames": 68,
                "exact": True,
                "cut": downstream_cut,
                "seed": 303,
                "prompt": "Mara leans back against the vinyl booth seat.",
                "first": "",
                "last": "",
                "schedule": {"entities": ["e1", "e2"], "place": "e3"},
            },
        ],
    }


class CutawayPlannerTests(unittest.TestCase):
    def test_listener_reaction_ranked_first_for_two_character_dialogue(self):
        doc = diner_timeline(downstream_cut=False)
        rec = cb.recommend_cutaways(doc, 1)
        self.assertTrue(rec["ok"])
        self.assertTrue(rec["context"]["downstream_continues"])
        self.assertEqual(rec["context"]["allowed_placements"], ["mid_clip_insert", "head_seam_cover"])
        self.assertIn("tail_bridge_lead", rec["context"]["placement_notes"])

        kinds = [r["kind"] for r in rec["recipes"]]
        self.assertEqual(kinds[0], "listener_reaction")
        self.assertEqual(set(kinds), set(cb.RECIPE_KINDS))

        top = rec["recipes"][0]
        self.assertTrue(top["recommended"])
        self.assertEqual(top["target_name"], "Cole")
        self.assertIn("@image2", top["prompt"])
        self.assertIn("lips gently closed", top["prompt"])
        for r in rec["recipes"]:
            self.assertNotIn("<d>", r["prompt"].lower())
            self.assertIsNone(
                re.search(r"\b(?:no|not|never|without|avoid|don't|do not)\b", r["prompt"], re.IGNORECASE),
                msg=f"Found negation in CFG=1 prompt: {r['prompt']}",
            )

    def test_apply_preserves_downstream_continue_and_passes_parse_and_schema(self):
        doc = diner_timeline(downstream_cut=False)
        applied = cb.apply_cutaway_recipe(doc, 1, recipe_kind="listener_reaction", placement="mid_clip_insert", fade=6)
        patched = applied["timeline"]

        self.assertIn("video-layers-1", patched["requires"])
        box2 = patched["boxes"][1]
        self.assertEqual(len(box2["layers"]), 1)
        layer = box2["layers"][0]
        self.assertEqual(layer["id"], applied["layer_id"])
        self.assertEqual(layer["dialogue"], "cues")
        self.assertNotIn("<d>", layer["prompt"].lower())
        self.assertEqual(box2["switch"]["sound"], "b2")
        self.assertEqual(len(box2["switch"]["cuts"]), 2)
        self.assertEqual(box2["switch"]["cuts"][0]["to"], layer["id"])
        self.assertEqual(box2["switch"]["cuts"][1]["to"], "b2")
        self.assertGreaterEqual(107 - box2["switch"]["cuts"][1]["at"], 17)

        # Clip 3 still continues seamlessly (cut == False) and passes both rules.parse and contracts.validate!
        self.assertFalse(patched["boxes"][2]["cut"])
        parsed = rules.parse(json.dumps(patched))
        self.assertEqual(layers.closing(parsed, 1), "b2")
        contracts.validate("timeline", patched)

    def test_unbracketed_stack_still_refuses_downstream_continue(self):
        doc = diner_timeline(downstream_cut=False)
        applied = cb.apply_cutaway_recipe(doc, 1)
        broken = copy.deepcopy(applied["timeline"])
        # Remove the return swap so the layer remains on screen at the tail.
        broken["boxes"][1]["switch"]["cuts"] = [broken["boxes"][1]["switch"]["cuts"][0]]
        with self.assertRaises(ValueError) as caught:
            rules.parse(json.dumps(broken))
        self.assertIn("Clip 3 continues from clip 2", str(caught.exception))

    def test_tail_bridge_lead_blocked_when_continuing_and_allowed_before_cut(self):
        doc_cont = diner_timeline(downstream_cut=False)
        win_blocked = cb.plan_cutaway_window(doc_cont, 1, placement="tail_bridge_lead")
        self.assertFalse(win_blocked["ok"])
        self.assertIn("Outgoing Cut Lead is disabled", win_blocked["blocked_reason"])
        with self.assertRaises(ValueError):
            cb.apply_cutaway_recipe(doc_cont, 1, placement="tail_bridge_lead")

        doc_cut = diner_timeline(downstream_cut=True)
        applied = cb.apply_cutaway_recipe(doc_cut, 1, recipe_kind="prop_or_hands_insert", placement="tail_bridge_lead", fade=4)
        patched = applied["timeline"]
        self.assertEqual(len(patched["boxes"][1]["switch"]["cuts"]), 1)
        self.assertFalse(applied["returns_to_main"])
        parsed = rules.parse(json.dumps(patched))
        self.assertEqual(layers.closing(parsed, 1), applied["layer_id"])
        contracts.validate("timeline", patched)

    def test_head_seam_cover_enters_near_start_and_returns_to_main(self):
        doc = diner_timeline(downstream_cut=False)
        applied = cb.apply_cutaway_recipe(doc, 1, recipe_kind="environment_cutaway", placement="head_seam_cover", fade=4)
        patched = applied["timeline"]
        cuts = patched["boxes"][1]["switch"]["cuts"]
        self.assertEqual(len(cuts), 2)
        self.assertLessEqual(cuts[0]["at"], 6)
        self.assertEqual(cuts[1]["to"], "b2")
        self.assertGreaterEqual(107 - cuts[1]["at"], 17)
        parsed = rules.parse(json.dumps(patched))
        self.assertEqual(layers.closing(parsed, 1), "b2")

    def test_memory_autowiring_first_clip_vs_later_clips_and_new_scene_isolation(self):
        doc = diner_timeline(downstream_cut=True)
        # Clip 0 has no earlier clips -> falls back cleanly to 'scene' with empty memories.
        app0 = cb.apply_cutaway_recipe(doc, 0, recipe_kind="listener_reaction")
        layer0 = app0["timeline"]["boxes"][0]["layers"][0]
        self.assertEqual(layer0["memory"], "scene")
        self.assertEqual(layer0["memories"], [])
        rules.parse(json.dumps(app0["timeline"]))

        # Clip 1 pins Cole's pinned moment on b1 + Harbor Diner / scene root via 'selected'.
        app1 = cb.apply_cutaway_recipe(doc, 1, recipe_kind="listener_reaction")
        layer1 = app1["timeline"]["boxes"][1]["layers"][0]
        self.assertEqual(layer1["memory"], "selected")
        self.assertGreaterEqual(len(layer1["memories"]), 1)
        self.assertLessEqual(len(layer1["memories"]), 3)
        self.assertEqual(layer1["memories"][0], {"box": "b1", "frame": 40, "label": "showing Cole"})
        rules.parse(json.dumps(app1["timeline"]))

        # Brand-new scene clip without recurring cast does not pin Scene A's room.
        doc_new = copy.deepcopy(doc)
        doc_new["boxes"].append({
            "id": "b4",
            "frames": 90,
            "exact": True,
            "cut": True,
            "new_scene": True,
            "seed": 404,
            "prompt": "Empty mountain forest clearing in soft morning daylight.",
            "first": "",
            "last": "",
        })
        app_new = cb.apply_cutaway_recipe(doc_new, 3, recipe_kind="environment_cutaway")
        layer_new = app_new["timeline"]["boxes"][3]["layers"][0]
        self.assertEqual(layer_new["memory"], "scene")
        self.assertEqual(layer_new["memories"], [])
        rules.parse(json.dumps(app_new["timeline"]))

    def test_custom_prompt_strips_dialogue_tags_and_locks_sound(self):
        doc = diner_timeline(downstream_cut=True)
        app = cb.apply_cutaway_recipe(
            doc,
            1,
            prompt="Close reaction of Cole <d>Wait for me!</d> nodding quietly.",
        )
        layer = app["timeline"]["boxes"][1]["layers"][0]
        self.assertNotIn("<d>", layer["prompt"].lower())
        self.assertNotIn("</d>", layer["prompt"].lower())
        self.assertEqual(layer["dialogue"], "cues")
        self.assertEqual(app["timeline"]["boxes"][1]["switch"]["sound"], "b2")

    def test_multi_layer_coexistence_up_to_max_videos_and_short_clip_blocking(self):
        doc = {
            "version": 1,
            "prompt": "",
            "boxes": [
                {
                    "id": "m1",
                    "frames": 158,
                    "exact": True,
                    "cut": True,
                    "seed": 11,
                    "prompt": "@elena talks with @victor holding a handwritten letter in a sunlit kitchen.",
                    "first": "",
                    "last": "",
                },
                {
                    "id": "m2",
                    "frames": 68,
                    "exact": True,
                    "cut": False,
                    "seed": 22,
                    "prompt": "@elena turns toward the window.",
                    "first": "",
                    "last": "",
                },
            ],
        }
        cur = doc
        for kind in ("listener_reaction", "prop_or_hands_insert", "environment_cutaway"):
            res = cb.apply_cutaway_recipe(cur, 0, recipe_kind=kind, fade=4)
            cur = res["timeline"]
            parsed = rules.parse(json.dumps(cur))
            self.assertEqual(layers.closing(parsed, 0), "m1")
            contracts.validate("timeline", cur)

        self.assertEqual(len(cur["boxes"][0]["layers"]), 3)
        self.assertEqual(cb.cutaway_blocked_reason(cur, 0), "A clip holds at most 4 videos.")
        with self.assertRaises(ValueError):
            cb.apply_cutaway_recipe(cur, 0)

        # Ultra-short clip (15 frames) cannot fit a cutaway + 17f main tail bracket when continuing.
        short_doc = {
            "version": 1,
            "prompt": "",
            "boxes": [
                {"id": "s1", "frames": 15, "exact": True, "cut": True, "seed": 1, "prompt": "Quick flash.", "first": "", "last": ""},
                {"id": "s2", "frames": 51, "exact": True, "cut": False, "seed": 2, "prompt": "Continues.", "first": "", "last": ""},
            ],
        }
        self.assertIn("too short", cb.cutaway_blocked_reason(short_doc, 0))
        with self.assertRaises(ValueError):
            cb.apply_cutaway_recipe(short_doc, 0)


if __name__ == "__main__":
    unittest.main()
