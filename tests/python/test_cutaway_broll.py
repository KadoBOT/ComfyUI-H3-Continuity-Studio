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

    def test_centered_fade_and_context_frames_tail_guard_plus_zero_vae_tail_carry(self):
        import math
        import os
        import tempfile
        import torch
        from tests.continuity_support import enable_comfy_cpu

        enable_comfy_cpu()
        from h3_continuity import bridges, media, store, timeline_node, timing

        doc = diner_timeline(downstream_cut=False)
        # Clip 2 (index 1) has 107 frames and Clip 3 (index 2) continues from it (context_frames=39).
        applied = cb.apply_cutaway_recipe(
            doc, 1, recipe_kind="listener_reaction", placement="mid_clip_insert", fade=6, context_frames=39
        )
        patched = applied["timeline"]
        cuts = patched["boxes"][1]["switch"]["cuts"]
        after = math.ceil(6 / 2)
        tail_start_clip = 107 - 39  # frame 68
        # Centered fade finishes at out_frame + 3 <= 68, keeping all 39 carried tail frames 100% pure on b2!
        self.assertLessEqual(cuts[-1]["at"] + after, tail_start_clip)

        win = cb.plan_cutaway_window(doc, 1, placement="mid_clip_insert", fade=6, context_frames=39)
        self.assertTrue(win["tail_carry_zero_vae"])
        self.assertGreaterEqual(win["pure_tail_main_frames"], 39)

        # Short continuing clip (51f, context_frames=39, fade=5 -> after=3) cannot fit 39+3=42 tail frames,
        # so it gracefully falls back to min_pure_tail = 17 + 3 = 20 pure frames after out_frame.
        short_cont = {
            "version": 1,
            "prompt": "",
            "boxes": [
                {"id": "sc1", "frames": 51, "exact": True, "cut": True, "seed": 1, "prompt": "@mara speaks to @cole.", "first": "", "last": ""},
                {"id": "sc2", "frames": 51, "exact": True, "cut": False, "seed": 2, "prompt": "@mara nods.", "first": "", "last": ""},
            ],
        }
        win_short = cb.plan_cutaway_window(short_cont, 0, placement="mid_clip_insert", fade=5, context_frames=39)
        self.assertTrue(win_short["ok"])
        self.assertGreaterEqual(win_short["pure_tail_main_frames"], 17)
        self.assertLessEqual(win_short["out_frame"] + math.ceil(5 / 2), 51 - 17)

        # Real disk segment + manifest verification: _resolve_tail_carry(..., vae=None) succeeds with zero VAE
        # even BEFORE cutaway layer 2b is rendered, and _status emits zero false tail_changed warnings!
        parsed = rules.parse(json.dumps(patched))
        with tempfile.TemporaryDirectory() as folder:
            size = 64
            rate = 8000

            def write_seg(stem, frames_count, ctx_f, idx, bid, created, extra=None):
                total_f = ctx_f + frames_count
                grid_f = 5 + 17 * max(0, (total_f - 5 + 16) // 17) if (total_f < 5 or (total_f - 5) % 17 != 0) else total_f
                tok = timing.tokens_for_frames(grid_f)
                tck = timing.ticks_for_frames(grid_f)
                v_lat = torch.full((1, 24, tok, 4, 4), 0.5, dtype=torch.float32)
                a_lat = torch.full((1, 32, 2, tck), 0.1, dtype=torch.float32)
                imgs = torch.full((frames_count, size, size, 3), 0.5, dtype=torch.float32)
                wav = torch.zeros((2, timing.sample_at_frame(grid_f, rate)), dtype=torch.float32)
                entry = {
                    "stem": stem,
                    "index": idx,
                    "frames": grid_f,
                    "played": frames_count,
                    "context_frames": ctx_f,
                    "latent_width": size,
                    "latent_height": size,
                    "audio_sample_rate": rate,
                    "created": created,
                    "video": {
                        "file": stem + ".mp4",
                        "frames": frames_count,
                        "fps": 24,
                        "width": size,
                        "height": size,
                        "color_space": "sRGB",
                        "codec": "H.264",
                    },
                    "timeline": {"box": bid},
                }
                if extra:
                    entry.update(extra)
                media.write_segment_video(os.path.join(folder, stem + ".mp4"), imgs, 24, 16)
                store.save_last_frame(folder, entry, imgs[-1])
                store.save_segment(folder, entry, v_lat, a_lat, wav)
                return entry, v_lat, a_lat

            seg1, _, _ = write_seg("seg_0001", 56, 0, 1, "b1", "2026-12-26T01:00:00")
            seg2, v2, a2 = write_seg("seg_0002", 107, 0, 2, "b2", "2026-12-26T01:01:00")
            seg3, _, _ = write_seg(
                "seg_0003", 68, 39, 3, "b3", "2026-12-26T01:02:00",
                extra={"carried_from": "2026-12-26T01:01:00"},
            )
            manifest = {"version": 1, "name": "cutaway_carry", "segments": [seg1, seg2, seg3]}
            store.write_manifest(folder, manifest)

            # 1. Zero-VAE carry succeeds with vae=None and no rendered layer take!
            tv, ta, guide = timeline_node._resolve_tail_carry(
                folder, parsed, 1, seg2, 39, True, None, None
            )
            self.assertTrue(torch.equal(tv, v2))
            self.assertTrue(torch.equal(ta, a2))
            self.assertIsNotNone(guide)

            # 2. _status emits zero false tail_changed seam_warnings on continuing Clip 3!
            known = bridges.settings(size, size, 39, True)
            st = timeline_node._status("cutaway_carry", folder, parsed, manifest, lambda i, e: True, known=known)
            self.assertNotIn("seam_warnings", st["boxes"][2])

            # 3. If a manual swap's outgoing fade bleeds into [68, 107) (e.g. out_frame=67, fade=6 -> 67+3=70 > 68),
            # _layers_affect_tail is True, vae=None refuses without composited VAE, and _status flags tail_changed!
            bleed_doc = copy.deepcopy(patched)
            bleed_doc["boxes"][1]["switch"]["cuts"][-1]["at"] = 67
            parsed_bleed = rules.parse(json.dumps(bleed_doc))
            self.assertTrue(timeline_node._layers_affect_tail(parsed_bleed, 1, 68, 107, carry_audio=True))
            with self.assertRaises(ValueError) as err:
                timeline_node._resolve_tail_carry(folder, parsed_bleed, 1, seg2, 39, True, None, None)
            self.assertIn("connect vae to continue from composited clip", str(err.exception))

            # Record unlayered baseline carried_tail on seg3, then check bleed triggers tail_changed.
            seg3["timeline"]["carried_tail"] = timeline_node._tail_carry_digest(
                folder, parsed, 1, seg2, manifest, 39, carried_audio=True
            )
            st_bleed = timeline_node._status("cutaway_carry", folder, parsed_bleed, manifest, lambda i, e: True, known=known)
            self.assertTrue(any(w.get("kind") == "tail_changed" for w in st_bleed["boxes"][2].get("seam_warnings", [])))

    def test_multitrack_memory_pin_frame_validation_disabled_refs_and_interleaved_continuation(self):
        # Track V2 has a clip at start=50 with a Cole pin at frame=40 (50 + 40 = 90 >= 60!),
        # while target Clip (index 2 on V1) starts at frame 60, and V1 Clip (index 4) at start=167 continues from index 2
        # across an interleaved V2 clip at index 3! Also image2 is disabled in disabled_refs.
        mt_doc = {
            "version": 1,
            "prompt": "",
            "requires": ["timeline-tracks-1"],
            "disabled_refs": ["image2"],
            "tracks": [
                {"id": "v1", "type": "video", "name": "Video 1"},
                {"id": "v2", "type": "video", "name": "Video 2"},
            ],
            "bible": {
                "next": 4,
                "entities": [
                    {
                        "id": "e1",
                        "kind": "character",
                        "name": "Mara",
                        "description": "courier in olive trench coat",
                        "pictures": ["image1"],
                        "looks": [],
                        "pins": [{"box": "v1_a", "frame": 10}],
                    },
                    {
                        "id": "e2",
                        "kind": "character",
                        "name": "Cole",
                        "description": "detective in wool coat",
                        "pictures": ["image2"],
                        "looks": [],
                        "pins": [{"box": "v2_cut", "frame": 40}],
                    },
                    {
                        "id": "e3",
                        "kind": "place",
                        "name": "Harbor Diner",
                        "description": "rainy diner booth",
                        "pictures": ["image3"],
                        "looks": [],
                        "pins": [],
                    },
                ],
            },
            "boxes": [
                {
                    "id": "v1_a",
                    "track": "v1",
                    "start": 0,
                    "frames": 60,
                    "exact": True,
                    "cut": True,
                    "new_scene": True,
                    "seed": 11,
                    "prompt": "Mara (@image1) and Cole sit in Harbor Diner (@image3).",
                    "first": "",
                    "last": "",
                    "schedule": {"entities": ["e1", "e2"], "place": "e3"},
                },
                {
                    "id": "v2_cut",
                    "track": "v2",
                    "start": 50,
                    "frames": 56,
                    "exact": True,
                    "cut": True,
                    "seed": 12,
                    "prompt": "Overlay cutaway of Cole.",
                    "first": "",
                    "last": "",
                    "schedule": {"entities": ["e2"], "place": "e3"},
                },
                {
                    "id": "v1_b",
                    "track": "v1",
                    "start": 60,
                    "frames": 107,
                    "exact": True,
                    "cut": True,
                    "seed": 13,
                    "prompt": "Mara (@image1) speaks across the booth.",
                    "first": "",
                    "last": "",
                    "schedule": {"entities": ["e1", "e2"], "place": "e3"},
                },
                {
                    "id": "v2_after",
                    "track": "v2",
                    "start": 106,
                    "frames": 39,
                    "exact": True,
                    "cut": True,
                    "seed": 14,
                    "prompt": "Rain on neon window.",
                    "first": "",
                    "last": "",
                },
                {
                    "id": "v1_c",
                    "track": "v1",
                    "start": 167,
                    "frames": 68,
                    "exact": True,
                    "cut": False,
                    "seed": 15,
                    "prompt": "Mara leans forward.",
                    "first": "",
                    "last": "",
                    "schedule": {"entities": ["e1", "e2"], "place": "e3"},
                },
            ],
        }

        rec = cb.recommend_cutaways(mt_doc, 2)
        self.assertTrue(rec["ok"])
        self.assertTrue(rec["context"]["downstream_continues"])
        self.assertEqual(rec["context"]["following_index"], 4)
        top = rec["recipes"][0]
        self.assertEqual(top["kind"], "listener_reaction")
        # Disabled @image2 must NOT be emitted in reference_slots or prompt!
        self.assertEqual(top["reference_slots"], [])
        self.assertNotIn("@image2", top["prompt"].lower())
        # Pin at v2_cut frame 40 (50 + 40 = 90 >= 60) must NOT be chosen; earlier valid v1_a anchor is chosen instead!
        for mem in top["memories"]:
            self.assertNotEqual((mem["box"], mem["frame"]), ("v2_cut", 40))

        applied = cb.apply_cutaway_recipe(mt_doc, 2, recipe_kind="listener_reaction")
        patched = applied["timeline"]
        parsed = rules.parse(json.dumps(patched))
        self.assertEqual(layers.closing(parsed, 2), "v1_b")

        # Removing the return swap on v1_b (index 2) must name interleaved follower Clip 5 (index 4), not Clip 4!
        unbracketed = copy.deepcopy(patched)
        unbracketed["boxes"][2]["switch"]["cuts"] = [unbracketed["boxes"][2]["switch"]["cuts"][0]]
        with self.assertRaises(ValueError) as err:
            rules.parse(json.dumps(unbracketed))
        self.assertIn("Clip 5 continues from clip 3", str(err.exception))


if __name__ == "__main__":
    unittest.main()
