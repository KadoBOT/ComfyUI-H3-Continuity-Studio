import json
import tempfile
import unittest
from unittest import mock

import torch
from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from comfy.nested_tensor import NestedTensor
from h3_continuity import (  # noqa: E402
    anchor_bank,
    latents,
    nodes,
    protection,
    store,
    timeline,
    timeline_node,  # imported before extension-dependent helpers to keep standalone discovery clean
    timing,
)
from tests.python.test_protection_sampling import patcher, run  # noqa: E402
from tests.python.test_protection_v2 import _latent_from_rgb_map  # noqa: E402

_ = timeline_node


def _parse_timeline(boxes, **extra):
    return timeline.parse(json.dumps({"version": 1, "boxes": boxes, **extra}))


def _seg_entry(index, box_id, *, frames=90, context_frames=0, created=None, extra_timeline=None, **extra):
    tl = {"box": box_id, "layout": f"layout_{box_id}"}
    if extra_timeline:
        tl.update(extra_timeline)
    out = {
        "index": index,
        "stem": f"seg_{index:04d}",
        "created": created or f"2026-12-25T10:00:{index:02d}",
        "frames": frames,
        "context_frames": context_frames,
        "latent_width": 64,
        "latent_height": 64,
        "timeline": tl,
    }
    out.update(extra)
    return out


class MultiSceneAnchorBankTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = self.temp.name
        torch.manual_seed(77)
        self.video_a1 = torch.randn(1, 24, timing.tokens_for_frames(90), 4, 4) * 0.35 + 0.45
        self.video_b1 = torch.randn(1, 24, timing.tokens_for_frames(90), 4, 4) * 0.30 - 0.55
        self.audio_90 = torch.zeros(1, 32, 2, timing.ticks_for_frames(90))

    def _write_entries(self, specs):
        entries = {}
        for idx, (box_id, vid, extra_tl) in enumerate(specs, 1):
            ent = _seg_entry(idx, box_id, extra_timeline=extra_tl)
            store.save_segment(self.folder, ent, vid, self.audio_90, None)
            entries[idx] = ent
        store.write_manifest(self.folder, {"version": 1, "name": "test_seq", "segments": list(entries.values())})
        return entries

    def test_multi_scene_return_via_schedule_place_anchors_establishing_and_continuations_to_canonical_root(self):
        bible = {
            "next": 4,
            "entities": [
                {"id": "e1", "kind": "character", "name": "Alice", "pictures": ["image1"], "description": "Chef", "looks": []},
                {"id": "e2", "kind": "place", "name": "Kitchen", "pictures": [], "description": "Warm home kitchen", "looks": []},
                {"id": "e3", "kind": "place", "name": "Street", "pictures": [], "description": "Rainy city street", "looks": []},
            ],
        }
        boxes = [
            # Scene A (Kitchen): a1 (establishing) -> a2 (cont) -> a3 (same-scene cut)
            {"id": "a1", "frames": 90, "prompt": "Kitchen wide", "seed": 1, "schedule": {"entities": ["e1"], "place": "e2"}},
            {"id": "a2", "frames": 85, "prompt": "Kitchen pan", "seed": 2, "schedule": {"entities": ["e1"], "place": "e2"}},
            {
                "id": "a3",
                "frames": 90,
                "prompt": "Kitchen close-up",
                "seed": 3,
                "cut": True,
                "memory": "scene",
                "schedule": {"entities": ["e1"], "place": "e2"},
            },
            # Scene B (Street, unseen): b1 (establishing) -> b2 (cont)
            {
                "id": "b1",
                "frames": 90,
                "prompt": "Rainy street",
                "seed": 4,
                "cut": True,
                "new_scene": True,
                "memory": "cast",
                "schedule": {"entities": ["e1"], "place": "e3"},
            },
            {"id": "b2", "frames": 85, "prompt": "Street walk", "seed": 5, "schedule": {"entities": ["e1"], "place": "e3"}},
            # Return to Scene A (Kitchen, new_scene=True): a4 (return cut) -> a5 (cont) -> a6 (same-scene cut)
            {
                "id": "a4",
                "frames": 90,
                "prompt": "Back in kitchen",
                "seed": 6,
                "cut": True,
                "new_scene": True,
                "memory": "cast",
                "schedule": {"entities": ["e1"], "place": "e2"},
            },
            {"id": "a5", "frames": 85, "prompt": "Kitchen cont after return", "seed": 7, "schedule": {"entities": ["e1"], "place": "e2"}},
            {
                "id": "a6",
                "frames": 90,
                "prompt": "Kitchen reverse angle",
                "seed": 8,
                "cut": True,
                "memory": "scene",
                "schedule": {"entities": ["e1"], "place": "e2"},
            },
            # Return to Scene B (Street, new_scene=True): b3 -> b4
            {
                "id": "b3",
                "frames": 90,
                "prompt": "Back on street",
                "seed": 9,
                "cut": True,
                "new_scene": True,
                "schedule": {"entities": ["e1"], "place": "e3"},
            },
            {"id": "b4", "frames": 85, "prompt": "Street cont 2", "seed": 10, "schedule": {"entities": ["e1"], "place": "e3"}},
            # Third visit to Scene A (even with memory='off'): must STILL anchor to a1 (index 0), never a4!
            {
                "id": "a7",
                "frames": 90,
                "prompt": "Final kitchen shot",
                "seed": 11,
                "cut": True,
                "new_scene": True,
                "memory": "off",
                "schedule": {"entities": ["e1"], "place": "e2"},
            },
        ]
        doc = _parse_timeline(boxes, bible=bible)
        entries = self._write_entries(
            [(bx["id"], self.video_b1 if bx["id"].startswith("b") else self.video_a1, None) for bx in boxes]
        )

        def info(idx):
            return protection.source_info(doc, idx, entries, lambda i, e: True, (), 0, folder=self.folder)

        # Scene A1
        self.assertEqual(info(0)["status"], "skip")
        self.assertEqual((info(1)["status"], info(1)["mode"], info(1)["same_shot"], info(1)["source"]["timeline"]["box"]),
                         ("ready", "continuation", True, "a1"))
        self.assertEqual((info(2)["status"], info(2)["mode"], info(2)["same_shot"], info(2)["source"]["timeline"]["box"]),
                         ("ready", "cut_memory", False, "a1"))

        # Scene B1 (first time seeing Street -> skip / passthrough, establishes b1)
        self.assertEqual(info(3)["status"], "skip")
        self.assertEqual((info(4)["status"], info(4)["mode"], info(4)["same_shot"], info(4)["source"]["timeline"]["box"]),
                         ("ready", "continuation", True, "b1"))

        # Returned Scene A2: establishing shot a4, continuation a5, and same-scene cut a6 ALL anchor to canonical a1!
        self.assertEqual((info(5)["status"], info(5)["mode"], info(5)["same_shot"], info(5)["source"]["timeline"]["box"]),
                         ("ready", "cut_memory", False, "a1"))
        self.assertEqual((info(6)["status"], info(6)["mode"], info(6)["same_shot"], info(6)["source"]["timeline"]["box"]),
                         ("ready", "continuation", False, "a1"))
        self.assertEqual((info(7)["status"], info(7)["mode"], info(7)["same_shot"], info(7)["source"]["timeline"]["box"]),
                         ("ready", "cut_memory", False, "a1"))

        # Returned Scene B2: b3 and b4 anchor to canonical b1!
        self.assertEqual((info(8)["status"], info(8)["mode"], info(8)["same_shot"], info(8)["source"]["timeline"]["box"]),
                         ("ready", "cut_memory", False, "b1"))
        self.assertEqual((info(9)["status"], info(9)["mode"], info(9)["same_shot"], info(9)["source"]["timeline"]["box"]),
                         ("ready", "continuation", False, "b1"))

        # Third visit to Scene A (memory='off') still anchors to a1!
        self.assertEqual((info(10)["status"], info(10)["mode"], info(10)["same_shot"], info(10)["source"]["timeline"]["box"]),
                         ("ready", "cut_memory", False, "a1"))

        bank = anchor_bank.build_anchor_bank(doc, track_for=10, entries=entries)
        self.assertEqual(bank.match_for(5).match_kind, "place")
        self.assertEqual(bank.match_for(5).root_box_id, "a1")
        self.assertEqual(bank.match_for(10).root_box_id, "a1")

        # Also verify direct Timeline normalized string place names ("Kitchen" vs "  kitchen  ") without bible IDs.
        doc_norm = timeline.Timeline(
            prompt="",
            boxes=[
                timeline.Box("n_a1", 90, "Kitchen", 1, False, "", ""),
                timeline.Box("n_b1", 90, "Street", 2, True, "", "", new_scene=True),
                timeline.Box("n_a2", 90, "Back kitchen", 3, True, "", "", new_scene=True),
            ],
            story=[
                {"schedule": {"entities": [], "place": "Kitchen"}, "source": None, "cast": {}},
                {"schedule": {"entities": [], "place": "Street"}, "source": None, "cast": {}},
                {"schedule": {"entities": [], "place": "  kitchen  "}, "source": None, "cast": {}},
            ],
        )
        self.assertEqual(anchor_bank.resolve_location_root(doc_norm, 2), 0)

    def test_brand_new_unseen_scene_c_and_incompatible_look_changes_pass_through_untouched(self):
        bible = {
            "next": 4,
            "entities": [
                {
                    "id": "e1",
                    "kind": "place",
                    "name": "Kitchen",
                    "pictures": ["image2"],
                    "description": "Sunlit morning kitchen",
                    "looks": [
                        {"from": "a_night", "description": "Dark blackout kitchen at midnight", "pictures": ["image3"]},
                        {"from": "a_day2", "description": "Sunlit morning kitchen", "pictures": ["image2"]},
                    ],
                },
                {"id": "e2", "kind": "place", "name": "Hospital", "pictures": [], "description": "Sterile hospital ward", "looks": []},
            ],
        }
        boxes = [
            {"id": "a_day1", "frames": 90, "prompt": "Morning kitchen @image2", "seed": 1, "schedule": {"entities": [], "place": "e1"}},
            # Brand-new unseen Scene C (Hospital flashback) -> MUST return None / passthrough
            {
                "id": "c_hosp",
                "frames": 90,
                "prompt": "Hospital room flashback",
                "seed": 2,
                "cut": True,
                "new_scene": True,
                "schedule": {"entities": [], "place": "e2"},
            },
            # Same place e1 ("Kitchen"), but NEW look_at (Dark blackout midnight) -> MUST NOT inherit sunlit a_day1!
            {
                "id": "a_night",
                "frames": 90,
                "prompt": "Midnight kitchen @image3",
                "seed": 3,
                "cut": True,
                "new_scene": True,
                "schedule": {"entities": [], "place": "e1"},
            },
            {"id": "a_night_cont", "frames": 85, "prompt": "Continue midnight", "seed": 4, "schedule": {"entities": [], "place": "e1"}},
            # Compatible look revert back to Sunlit morning kitchen -> anchors back to canonical a_day1!
            {
                "id": "a_day2",
                "frames": 90,
                "prompt": "Next morning kitchen @image2",
                "seed": 5,
                "cut": True,
                "new_scene": True,
                "schedule": {"entities": [], "place": "e1"},
            },
        ]
        doc = _parse_timeline(boxes, bible=bible)
        entries = self._write_entries([(bx["id"], self.video_a1, None) for bx in boxes])

        self.assertIsNone(anchor_bank.resolve_location_root(doc, 1, entries=entries))
        inf_hosp = protection.source_info(doc, 1, entries, lambda i, e: True, (), 0, folder=self.folder)
        self.assertEqual(inf_hosp["status"], "skip")

        # Verify H3C_ContinuityProtection.execute passes unseen Scene C straight through with zero disk reads.
        lat_c = {"samples": NestedTensor((self.video_a1.clone(), self.audio_90.clone()))}
        seq_c = nodes.SequenceRef("test_seq", self.folder, 2, None, None, None)
        seg_c = nodes.SegmentPlan(seq_c, 0, 0, 90, (4, 4), None, None, timeline={"box": "c_hosp"}, protection_source=inf_hosp)
        self.assertIsNotNone(protection.passthrough_reason(seg_c))
        sentinel_model = object()
        with mock.patch.object(protection, "load_anchors", side_effect=AssertionError("unexpected anchor read")):
            out_m, out_l, out_s, msg = protection.H3C_ContinuityProtection.execute(sentinel_model, lat_c, seg_c).args
        self.assertIs(out_m, sentinel_model)
        self.assertIs(out_l, lat_c)
        self.assertIs(out_s, seg_c)
        self.assertIn("passed through", msg)

        # Incompatible look_at ('a_night') starts fresh root; its continuation anchors to 'a_night'.
        self.assertIsNone(anchor_bank.resolve_location_root(doc, 2, entries=entries))
        inf_night = protection.source_info(doc, 2, entries, lambda i, e: True, (), 0, folder=self.folder)
        self.assertEqual(inf_night["status"], "skip")
        inf_night_cont = protection.source_info(doc, 3, entries, lambda i, e: True, (), 0, folder=self.folder)
        self.assertEqual((inf_night_cont["status"], inf_night_cont["same_shot"], inf_night_cont["source"]["timeline"]["box"]),
                         ("ready", True, "a_night"))

        # Compatible look revert ('a_day2') anchors back to canonical 'a_day1'.
        inf_day2 = protection.source_info(doc, 4, entries, lambda i, e: True, (), 0, folder=self.folder)
        self.assertEqual((inf_day2["status"], inf_day2["mode"], inf_day2["source"]["timeline"]["box"]),
                         ("ready", "cut_memory", "a_day1"))

    def test_shared_environment_image_plate_matches_while_character_portraits_never_false_match(self):
        # 1. Raw prompt & structured prompt_spec environment @image2 match across Scene A -> Scene B -> Scene A,
        #    while shared character appearance @image1 NEVER falsely links Scene B or Scene C to Scene A!
        boxes = [
            {
                "id": "a1",
                "frames": 90,
                "prompt": (
                    "subject_definitions:\n"
                    "<Subject 1> is the woman in @image1, wearing a red coat.\n"
                    "<Subject 2> is the cozy wooden kitchen environment in @image2.\n\n"
                    "detailed_description:\n<Subject 1> stands in <Subject 2>."
                ),
                "seed": 1,
            },
            {
                "id": "b1",
                "frames": 90,
                "prompt": (
                    "subject_definitions:\n"
                    "<Subject 1> is the woman in @image1, wearing a red coat.\n"
                    "<Subject 2> is the neon subway platform environment in @image3.\n\n"
                    "detailed_description:\n<Subject 1> waits in <Subject 2>."
                ),
                "seed": 2,
                "cut": True,
                "new_scene": True,
            },
            {
                "id": "c1",
                "frames": 90,
                "prompt": (
                    "subject_definitions:\n"
                    "<Subject 1> is the woman in @image1, wearing a red coat.\n\n"
                    "detailed_description:\n<Subject 1> sits inside an unfamiliar sterile office."
                ),
                "seed": 3,
                "cut": True,
                "new_scene": True,
            },
            {
                "id": "a2",
                "frames": 90,
                "prompt": (
                    "subject_definitions:\n"
                    "<Subject 1> is the woman in @image1.\n"
                    "<Subject 2> is the wooden kitchen environment in @image2.\n\n"
                    "detailed_description:\n<Subject 1> returns to <Subject 2>."
                ),
                "seed": 4,
                "cut": True,
                "new_scene": True,
            },
        ]
        doc = _parse_timeline(boxes)
        bank = anchor_bank.build_anchor_bank(doc, track_for=3)
        self.assertIsNone(bank.resolve_root(0))
        self.assertIsNone(bank.resolve_root(1), "Shared character @image1 must NOT match Subway to Kitchen")
        self.assertIsNone(bank.resolve_root(2), "Shared character @image1 must NOT match Office to Kitchen or Subway")
        self.assertEqual(bank.resolve_root(3), 0, "Shared environment plate @image2 must anchor back to a1")
        self.assertEqual(bank.match_for(3).match_kind, "plate")

        # 1b. Structured `prompt_spec` `role="environment"` vs `role="appearance"`
        def _spec_box(bid, env_slot, *, new_scene=False):
            return {
                "id": bid,
                "frames": 90,
                "prompt": "",
                "seed": 1,
                "cut": new_scene,
                "new_scene": new_scene,
                "prompt_spec": {
                    "version": 1,
                    "mode": "auto",
                    "subject_definitions": [
                        {
                            "target": "<Subject 1>",
                            "description": "detective in trenchcoat",
                            "sources": [{"slot": "image1", "role": "appearance"}],
                        },
                        *(
                            [
                                {
                                    "target": "<Subject 2>",
                                    "description": "interior layout",
                                    "sources": [{"slot": env_slot, "role": "environment"}],
                                }
                            ]
                            if env_slot
                            else []
                        ),
                    ],
                    "shots": [
                        {
                            "number": 1,
                            "composition": {
                                "shot_size": "medium shot",
                                "framing": "<Subject 1> in <Subject 2>" if env_slot else "<Subject 1> in a dim hallway",
                            },
                            "action_chain": {
                                "initial_state": "standing",
                                "primary_action": "looks around",
                                "final_state": "alert",
                            },
                            "camera_chain": {"movement": "static"},
                        }
                    ],
                    "retention_analysis": [],
                },
            }

        doc_spec = _parse_timeline(
            [
                _spec_box("sp_a1", "image4", new_scene=False),
                _spec_box("sp_b1", "image5", new_scene=True),
                _spec_box("sp_c1", None, new_scene=True),
                _spec_box("sp_a2", "image4", new_scene=True),
            ],
            requires=["structured-prompts-1"],
        )
        bank_spec = anchor_bank.build_anchor_bank(doc_spec, track_for=3)
        self.assertIsNone(bank_spec.resolve_root(1))
        self.assertIsNone(bank_spec.resolve_root(2))
        self.assertEqual(bank_spec.resolve_root(3), 0)

        # 2. Timeline.plates (`plate_changes` at frame 0 switching image2: rev_kitchen -> rev_street -> rev_kitchen)
        doc_plates = _parse_timeline(
            [
                {
                    "id": "p_a1",
                    "frames": 90,
                    "prompt": "Room @image2",
                    "seed": 1,
                    "plate_changes": [{"frame": 0, "slot": "image2", "revision": "rev_k"}],
                },
                {
                    "id": "p_b1",
                    "frames": 90,
                    "prompt": "Street @image2",
                    "seed": 2,
                    "cut": True,
                    "new_scene": True,
                    "plate_changes": [{"frame": 0, "slot": "image2", "revision": "rev_s"}],
                },
                {
                    "id": "p_a2",
                    "frames": 90,
                    "prompt": "Back in room @image2",
                    "seed": 3,
                    "cut": True,
                    "new_scene": True,
                    "plate_changes": [{"frame": 0, "slot": "image2", "revision": "rev_k"}],
                },
                {"id": "p_a3", "frames": 85, "prompt": "Continue room @image2", "seed": 4},
            ],
            plates=[
                {"id": "rev_k", "slot": "image2", "image": {"filename": "k.png", "subfolder": "h3_previews", "type": "output"}},
                {"id": "rev_s", "slot": "image2", "image": {"filename": "s.png", "subfolder": "h3_previews", "type": "output"}},
            ],
        )
        entries_p = self._write_entries([(bx.id, self.video_a1, None) for bx in doc_plates.boxes])
        self.assertEqual(protection.source_info(doc_plates, 0, entries_p, lambda i, e: True, (), 0)["status"], "skip")
        self.assertEqual(protection.source_info(doc_plates, 1, entries_p, lambda i, e: True, (), 0)["status"], "skip")
        inf_pa2 = protection.source_info(doc_plates, 2, entries_p, lambda i, e: True, (), 0)
        self.assertEqual((inf_pa2["status"], inf_pa2["mode"], inf_pa2["source"]["timeline"]["box"]),
                         ("ready", "cut_memory", "p_a1"))
        inf_pa3 = protection.source_info(doc_plates, 3, entries_p, lambda i, e: True, (), 0)
        self.assertEqual((inf_pa3["status"], inf_pa3["same_shot"], inf_pa3["source"]["timeline"]["box"]),
                         ("ready", False, "p_a1"))

    def test_explicit_cross_scene_memory_pins_bible_and_selected_trace_to_canonical_root(self):
        # (a) Bible place entity `pins` pointing at mid-chain `a2` (even when `a1`/`a2` had no schedule)
        #     traces `a3` back to Scene A's canonical Clip 1 root `a1`!
        bible = {
            "next": 2,
            "entities": [
                {
                    "id": "e1",
                    "kind": "place",
                    "name": "Kitchen",
                    "pictures": [],
                    "description": "Warm kitchen",
                    "looks": [],
                    "pins": [{"box": "a2", "frame": 10}],
                }
            ],
        }
        doc_bible_pin = _parse_timeline(
            [
                {"id": "a1", "frames": 90, "prompt": "Kitchen establish", "seed": 1},
                {"id": "a2", "frames": 85, "prompt": "Kitchen cont", "seed": 2},
                {"id": "b1", "frames": 90, "prompt": "Street", "seed": 3, "cut": True, "new_scene": True},
                {
                    "id": "a3",
                    "frames": 90,
                    "prompt": "Return kitchen",
                    "seed": 4,
                    "cut": True,
                    "new_scene": True,
                    "memory": "cast",
                    "schedule": {"entities": [], "place": "e1"},
                },
            ],
            bible=bible,
        )
        bank_bp = anchor_bank.build_anchor_bank(doc_bible_pin, track_for=3)
        self.assertEqual(bank_bp.resolve_root(3), 0)
        self.assertEqual(bank_bp.match_for(3).match_kind, "pin")

        # (b) `memory='selected'` with explicit scene/location pin label traces `a2` -> `a1`,
        #     while character-only selected pin on a new scene does NOT match.
        doc_sel_pin = _parse_timeline(
            [
                {"id": "a1", "frames": 90, "prompt": "Kitchen establish", "seed": 1},
                {"id": "a2", "frames": 85, "prompt": "Kitchen cont", "seed": 2},
                {"id": "b1", "frames": 90, "prompt": "Street", "seed": 3, "cut": True, "new_scene": True},
                {
                    "id": "c_char_only",
                    "frames": 90,
                    "prompt": "Different room",
                    "seed": 4,
                    "cut": True,
                    "new_scene": True,
                    "memory": "selected",
                    "memories": [{"box": "a2", "frame": 10, "label": "showing character face"}],
                },
                {
                    "id": "a3_loc_pin",
                    "frames": 90,
                    "prompt": "Return kitchen",
                    "seed": 5,
                    "cut": True,
                    "new_scene": True,
                    "memory": "selected",
                    "memories": [{"box": "a2", "frame": 10, "label": "kitchen location environment"}],
                },
            ]
        )
        bank_sp = anchor_bank.build_anchor_bank(doc_sel_pin, track_for=4)
        self.assertIsNone(bank_sp.resolve_root(3))
        self.assertEqual(bank_sp.resolve_root(4), 0)
        self.assertEqual(bank_sp.match_for(4).match_kind, "pin")

    def test_multi_track_and_imported_clip_handling_in_anchor_bank(self):
        # Unordered boxes array on track v1 with cutaway on v2 + imported clip at t=0
        boxes = [
            {
                "id": "a_ret",
                "track": "v1",
                "start": 270,
                "frames": 90,
                "exact": True,
                "prompt": "Return kitchen",
                "cut": True,
                "new_scene": True,
                "schedule": {"entities": [], "place": "e1"},
            },
            {
                "id": "cutaway_v2",
                "track": "v2",
                "start": 45,
                "frames": 90,
                "exact": True,
                "prompt": "Cutaway",
                "cut": True,
                "new_scene": True,
                "schedule": {"entities": [], "place": "e1"},
            },
            {
                "id": "b1",
                "track": "v1",
                "start": 180,
                "frames": 90,
                "exact": True,
                "prompt": "Street",
                "cut": True,
                "new_scene": True,
                "schedule": {"entities": [], "place": "e2"},
            },
            {
                "id": "a_native",
                "track": "v1",
                "start": 90,
                "frames": 90,
                "exact": True,
                "prompt": "Native kitchen",
                "cut": True,
                "new_scene": True,
                "schedule": {"entities": [], "place": "e1"},
            },
            {
                "id": "a_imp",
                "track": "v1",
                "start": 0,
                "frames": 90,
                "exact": True,
                "imported": True,
                "prompt": "Imported archival kitchen",
                "schedule": {"entities": [], "place": "e1"},
            },
        ]
        doc = _parse_timeline(
            boxes,
            requires=["timeline-tracks-1", "imported-videos-1"],
            tracks=[{"id": "v1", "type": "video", "name": "V1"}, {"id": "v2", "type": "video", "name": "V2"}],
        )
        # Imported clip at start=0 has no native latents -> a_native (index 3) skips & becomes canonical root -> a_ret (index 0) anchors to 3!
        self.assertIsNone(anchor_bank.resolve_location_root(doc, 3))
        self.assertEqual(anchor_bank.resolve_location_root(doc, 0), 3)

    def test_end_to_end_returned_scene_sampling_stabilizes_cut_memory_and_post_return_continuation(self):
        doc = _parse_timeline(
            [
                {"id": "a1", "frames": 90, "prompt": "Kitchen", "seed": 1, "schedule": {"entities": [], "place": "e1"}},
                {"id": "b1", "frames": 90, "prompt": "Street", "seed": 2, "cut": True, "new_scene": True, "schedule": {"entities": [], "place": "e2"}},
                {"id": "a2", "frames": 90, "prompt": "Return kitchen", "seed": 3, "cut": True, "new_scene": True, "schedule": {"entities": [], "place": "e1"}},
                {"id": "a3", "frames": 85, "prompt": "Continue return kitchen", "seed": 4, "schedule": {"entities": [], "place": "e1"}},
            ]
        )
        entries = self._write_entries(
            [
                ("a1", self.video_a1, None),
                ("b1", self.video_b1, None),
                ("a2", self.video_a1, None),
            ]
        )

        # 1. Returned Scene A establishing shot `a2` (`cut_memory`, `same_shot=False`) with drifted h3c_memory ref
        info_a2 = protection.source_info(doc, 2, entries, lambda i, e: True, (), 0, folder=self.folder)
        self.assertEqual((info_a2["status"], info_a2["mode"], info_a2["same_shot"], info_a2["source"]["timeline"]["box"]),
                         ("ready", "cut_memory", False, "a1"))
        lat_a2 = {
            "samples": NestedTensor(
                (torch.randn(1, 24, timing.tokens_for_frames(90), 4, 4) * 1.4 - 0.9, self.audio_90.clone())
            )
        }
        seq_a2 = nodes.SequenceRef("test_seq", self.folder, 3, None, None, None)
        seg_a2 = nodes.SegmentPlan(seq_a2, 0, 0, 90, (4, 4), None, None, timeline={"box": "a2"}, protection_source=info_a2)
        self.assertIsNone(protection.passthrough_reason(seg_a2))

        drifted_mem = torch.randn(1, 24, 5, 4, 4) * 1.8 - 1.2
        payload = {
            "keyframes": [],
            "refs": [{"kind": "video", "latent": drifted_mem, "h3c_memory": True}],
            "cond_video_latents": [drifted_mem],
        }
        model_a2, prep_a2, owned_a2, msg_a2 = protection.H3C_ContinuityProtection.execute(patcher(), lat_a2, seg_a2).args
        self.assertIn("cut memory", msg_a2)
        outputs_a2, guider_a2 = run(model_a2, prep_a2, steps=3, payload=payload)
        seen_mem = guider_a2.seen_payloads[0]["cond_video_latents"][0]
        self.assertLess(
            (seen_mem.mean() - self.video_a1.mean()).abs().item(),
            (drifted_mem.mean() - self.video_a1.mean()).abs().item(),
        )
        desc_a2 = protection.validate_save(owned_a2, outputs_a2[0])
        self.assertEqual(desc_a2["source_box"], "a1")
        self.assertEqual(desc_a2["mode"], "cut_memory")

        # 2. Post-return continuation `a3` (`mode='continuation'`, `same_shot=False`, anchored to `a1`!)
        info_a3 = protection.source_info(doc, 3, entries, lambda i, e: True, (), 0, folder=self.folder)
        self.assertEqual((info_a3["status"], info_a3["mode"], info_a3["same_shot"], info_a3["source"]["timeline"]["box"]),
                         ("ready", "continuation", False, "a1"))
        total_f = 39 + 85
        raw_lat_a3 = {
            "samples": NestedTensor(
                (
                    torch.randn(1, 24, timing.tokens_for_frames(total_f), 4, 4) * 1.5,
                    torch.zeros(1, 32, 2, timing.ticks_for_frames(total_f)),
                )
            )
        }
        lat_a3, carried_v, carried_a, ticks = latents.build_continuation(
            raw_lat_a3, outputs_a2[0]["samples"].tensors[0], self.audio_90, 39, True
        )
        seq_a3 = nodes.SequenceRef("test_seq", self.folder, 4, entries[3], carried_v, carried_a)
        seg_a3 = nodes.SegmentPlan(
            seq_a3, 39, ticks, total_f, (4, 4), carried_v, carried_a, timeline={"box": "a3"}, protection_source=info_a3
        )
        model_a3, prep_a3, owned_a3, _ = protection.H3C_ContinuityProtection.execute(patcher(), lat_a3, seg_a3).args
        outputs_a3, _ = run(model_a3, prep_a3, steps=3)
        for out in outputs_a3:
            # Exact carryErr == 0.0 on frozen 12-token prefix
            self.assertTrue(torch.equal(out["samples"].tensors[0][:, :, :12], carried_v))
        desc_a3 = protection.validate_save(owned_a3, outputs_a3[0])
        self.assertEqual(desc_a3["source_box"], "a1")
        self.assertEqual(desc_a3["mode"], "continuation")


class BridgeAndLayerProtectionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = self.temp.name
        torch.manual_seed(91)
        # Bright warm Scene A root vs dark cool Scene B root (large RGB shift > 0.42 for cross-scene auto-gate test)
        rgb_a = torch.zeros(1, 3, timing.tokens_for_frames(90), 4, 4)
        rgb_a[:, :, :, :2, :] = -0.25
        rgb_a[:, :, :, 2:, :] = 0.55
        self.video_a = _latent_from_rgb_map(rgb_a) + torch.randn(1, 24, timing.tokens_for_frames(90), 4, 4) * 0.04

        rgb_b = torch.zeros(1, 3, timing.tokens_for_frames(90), 4, 4)
        rgb_b[:, :, :, :2, :] = -0.80
        rgb_b[:, :, :, 2:, :] = -0.15
        self.video_b = _latent_from_rgb_map(rgb_b) + torch.randn(1, 24, timing.tokens_for_frames(90), 4, 4) * 0.04
        self.audio_90 = torch.zeros(1, 32, 2, timing.ticks_for_frames(90))

    def test_same_scene_bridges_insert_flf2va_and_edit_protect_and_preserve_endpoints(self):
        doc_insert = _parse_timeline(
            [
                {"id": "a1", "frames": 90, "prompt": "Kitchen wide", "seed": 1},
                {"id": "a2", "frames": 85, "prompt": "Kitchen pan", "seed": 2},
                {"id": "a3", "frames": 90, "prompt": "Kitchen cut", "seed": 3, "cut": True, "memory": "scene"},
            ],
            bridges=[{"before": "a3", "mode": "insert", "frames": 12, "seed": 10, "prompt": "Smooth turn"}],
        )
        e1 = _seg_entry(1, "a1")
        e2 = _seg_entry(2, "a2", extra_timeline={"degradation_protection": {"method": protection.METHOD, "source_box": "a1"}})
        e3 = _seg_entry(3, "a3", extra_timeline={"degradation_protection": {"method": protection.METHOD, "source_box": "a1"}})
        for ent, vid in ((e1, self.video_a), (e2, self.video_a + 0.02), (e3, self.video_a - 0.02)):
            store.save_segment(self.folder, ent, vid, self.audio_90, None)
        entries = {1: e1, 2: e2, 3: e3}
        store.write_manifest(self.folder, {"version": 1, "name": "br_seq", "segments": [e1, e2, e3], "bridges": []})

        # 1. `insert` bridge (`a2 -> a3`): anchors to Scene A's canonical root `a1` (not `a2`!), `cross_scene=False`, `mode='full'`.
        b_info = protection.bridge_source_info(doc_insert, doc_insert.bridges[0], entries, folder=self.folder)
        self.assertEqual(b_info["status"], "ready")
        self.assertEqual(b_info["source"]["timeline"]["box"], "a1")
        self.assertFalse(b_info["cross_scene"])
        self.assertEqual(b_info["mode"], "continuation")
        self.assertEqual(b_info["recommended_mode"], "full")

        # Build realistic `insert` bridge latent: 22f carried + 12f new + 22f frozen = 56f (17*3 + 5 -> 17 tokens)
        gen_f = 22 + 12 + 22
        raw_ins = {
            "samples": NestedTensor(
                (
                    torch.randn(1, 24, timing.tokens_for_frames(gen_f), 4, 4),
                    torch.zeros(1, 32, 2, timing.ticks_for_frames(gen_f)),
                )
            )
        }
        lat_ins, c_vid, c_aud, c_ticks = latents.build_continuation(raw_ins, self.video_a, self.audio_90, 22, True)
        lat_ins, e_vid, e_aud = latents.build_ending(lat_ins, self.video_a, self.audio_90, 22, True, start_frames=22)
        seq = nodes.SequenceRef("br_seq", self.folder, 3, e2, c_vid, c_aud)
        seg_ins = nodes.SegmentPlan(
            seq,
            22,
            c_ticks,
            gen_f,
            (4, 4),
            c_vid,
            c_aud,
            ending_video=e_vid,
            ending_audio=e_aud,
            timeline={"bridge": "a3", "mode": "insert", "from": {"box": "a2"}, "to": {"box": "a3"}, "played": 12},
            protection_source=b_info,
        )
        self.assertIsNone(protection.passthrough_reason(seg_ins))
        m_ins, p_ins, o_ins, msg_ins = protection.H3C_ContinuityProtection.execute(patcher(), lat_ins, seg_ins).args
        self.assertIn("bridge, anchor box 1, mode full", msg_ins)
        outs_ins, _ = run(m_ins, p_ins, steps=3)
        c_tok = timing.tokens_for_frames(22)
        for out in outs_ins:
            self.assertTrue(torch.equal(out["samples"].tensors[0][:, :, :c_tok], c_vid))
            self.assertTrue(torch.equal(out["samples"].tensors[0][:, :, -c_tok:], e_vid))
        self.assertEqual(protection.validate_save(o_ins, outs_ins[0])["protection_mode"], "full")

        # 2. `flf2va` bridge (`carried_video=None`, lazy manifest resolution with `protection_source=None`!):
        flf_f = 22
        lat_flf = {
            "samples": NestedTensor(
                (
                    torch.randn(1, 24, timing.tokens_for_frames(flf_f), 4, 4),
                    torch.zeros(1, 32, 2, timing.ticks_for_frames(flf_f)),
                )
            )
        }
        seg_flf = nodes.SegmentPlan(
            nodes.SequenceRef("br_seq", self.folder, 3, e2, None, None),
            0,
            0,
            flf_f,
            (4, 4),
            None,
            None,
            box_order=["a1", "a2", "a3"],
            timeline={
                "bridge": "a3",
                "mode": "flf2va",
                "from": {"box": "a2"},
                "to": {"box": "a3"},
                "played": 20,
                "splice": {"a3": {}},
            },
            protection_source=None,
        )
        self.assertIsNone(protection.passthrough_reason(seg_flf))
        m_flf, p_flf, o_flf, msg_flf = protection.H3C_ContinuityProtection.execute(patcher(), lat_flf, seg_flf).args
        self.assertIn("bridge, anchor box 1, mode full", msg_flf)
        outs_flf, _ = run(m_flf, p_flf, steps=3)
        with mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None):
            nodes.H3C_SaveSegment.execute(o_flf, outs_flf[0], 24.0, False, 16)
        saved_br = store.load_manifest(self.folder)["bridges"][0]
        self.assertEqual(saved_br["timeline"]["degradation_protection"]["source_box"], "a1")
        self.assertEqual(saved_br["timeline"]["degradation_protection"]["protection_mode"], "full")

        # 3. `edit` bridge: BOTH 5f-carry (`5 + 12 + 5 = 22f`) AND off-grid `edit` with pinned audio noise_mask!
        doc_edit = _parse_timeline(
            [
                {"id": "a1", "frames": 90, "prompt": "Kitchen wide", "seed": 1},
                {"id": "a3", "frames": 90, "prompt": "Kitchen cut", "seed": 3, "cut": True, "memory": "scene"},
            ],
            requires=["join-bridges-1"],
            bridges=[{"before": "a3", "mode": "edit", "left": 6, "right": 6, "seed": 11, "prompt": "Whip pan"}],
        )
        e_info = protection.bridge_source_info(doc_edit, doc_edit.bridges[0], {1: e1, 2: e3}, folder=self.folder)
        self.assertEqual((e_info["status"], e_info["mode"], e_info["cross_scene"]), ("ready", "continuation", False))
        raw_ed = {
            "samples": NestedTensor(
                (
                    torch.randn(1, 24, timing.tokens_for_frames(22), 4, 4),
                    torch.zeros(1, 32, 2, timing.ticks_for_frames(22)),
                )
            )
        }
        lat_ed, ed_cv, _, _ = latents.build_continuation(raw_ed, self.video_a[:, :, :2], None, 5, False)
        lat_ed, ed_ev, _ = latents.build_ending(lat_ed, self.video_a[:, :, -2:], None, 5, False, start_frames=5)
        seg_ed = nodes.SegmentPlan(
            nodes.SequenceRef("br_seq", self.folder, 2, e1, None, None),
            5,
            0,
            22,
            (4, 4),
            ed_cv,
            None,
            ending_video=ed_ev,
            timeline={"bridge": "a3", "mode": "edit", "from": {"box": "a1"}, "to": {"box": "a3"}, "played": 12},
            protection_source=e_info,
        )
        m_ed, p_ed, o_ed, _ = protection.H3C_ContinuityProtection.execute(patcher(), lat_ed, seg_ed).args
        outs_ed, _ = run(m_ed, p_ed, steps=3)
        for out in outs_ed:
            self.assertTrue(torch.equal(out["samples"].tensors[0][:, :, :2], ed_cv))
            self.assertTrue(torch.equal(out["samples"].tensors[0][:, :, -2:], ed_ev))
        self.assertTrue(o_ed.protection_receipt.complete)

        # Off-grid `edit` bridge (`carried_video=None`) WITH pinned target audio `noise_mask` (`vm=1, am=0`)
        vm_ones = torch.ones((1, 1, timing.tokens_for_frames(22), 4, 4))
        am_zeros = torch.zeros((1, 1, 2, timing.ticks_for_frames(22)))
        lat_ed_pin = {
            "samples": raw_ed["samples"],
            "noise_mask": NestedTensor((vm_ones, am_zeros)),
        }
        e_info_offgrid = protection.bridge_source_info(
            doc_edit, doc_edit.bridges[0], {1: e1, 2: e3}, folder=self.folder, has_carried_video=False
        )
        seg_ed_off = nodes.SegmentPlan(
            nodes.SequenceRef("br_seq", self.folder, 2, e1, None, None),
            0,
            0,
            22,
            (4, 4),
            None,
            None,
            timeline={"bridge": "a3", "mode": "edit", "from": {"box": "a1"}, "to": {"box": "a3"}, "played": 14},
            protection_source=e_info_offgrid,
        )
        m_off, p_off, o_off, _ = protection.H3C_ContinuityProtection.execute(patcher(), lat_ed_pin, seg_ed_off).args
        outs_off, _ = run(m_off, p_off, steps=2)
        self.assertEqual(protection.validate_save(o_off, outs_off[0])["mode"], "cut_memory")

    def test_cross_scene_bridges_anchor_to_before_root_and_auto_gate_photometric_mode(self):
        doc = _parse_timeline(
            [
                {"id": "a1", "frames": 90, "prompt": "Bright kitchen", "seed": 1, "schedule": {"entities": [], "place": "e1"}},
                {"id": "a2", "frames": 85, "prompt": "Kitchen cont", "seed": 2, "schedule": {"entities": [], "place": "e1"}},
                {
                    "id": "b1",
                    "frames": 90,
                    "prompt": "Dark night street",
                    "seed": 3,
                    "cut": True,
                    "new_scene": True,
                    "schedule": {"entities": [], "place": "e2"},
                },
                {
                    "id": "a3",
                    "frames": 90,
                    "prompt": "Return bright kitchen",
                    "seed": 4,
                    "cut": True,
                    "new_scene": True,
                    "schedule": {"entities": [], "place": "e1"},
                },
            ],
            requires=["join-bridges-1"],
            bridges=[
                {"before": "b1", "mode": "flf2va", "frames": 20, "seed": 21, "prompt": "Whip out window into night"},
                {"before": "a3", "mode": "edit", "left": 6, "right": 6, "seed": 22, "prompt": "Step back inside kitchen"},
            ],
        )
        e1 = _seg_entry(1, "a1")
        e2 = _seg_entry(2, "a2", extra_timeline={"degradation_protection": {"method": protection.METHOD, "source_box": "a1"}})
        e3 = _seg_entry(3, "b1")
        e4 = _seg_entry(4, "a3", extra_timeline={"degradation_protection": {"method": protection.METHOD, "source_box": "a1"}})
        for ent, vid in ((e1, self.video_a), (e2, self.video_a), (e3, self.video_b), (e4, self.video_a)):
            store.save_segment(self.folder, ent, vid, self.audio_90, None)
        entries = {1: e1, 2: e2, 3: e3, 4: e4}
        store.write_manifest(self.folder, {"version": 1, "name": "xbr_seq", "segments": [e1, e2, e3, e4], "bridges": []})

        # Bridge 1 (`a2 -> b1`, Kitchen -> Night Street): anchors to `a1` (`before`'s canonical root!) with `cross_scene=True`!
        info_ab = protection.bridge_source_info(doc, doc.bridges[0], entries, folder=self.folder)
        self.assertEqual(info_ab["status"], "ready")
        self.assertEqual(info_ab["source"]["timeline"]["box"], "a1")
        self.assertTrue(info_ab["cross_scene"])
        self.assertEqual(info_ab["recommended_mode"], "photometric")

        # Bridge 2 (`b1 -> a3`, Night Street -> Returned Kitchen): anchors to `b1` (`before`'s root!) with `cross_scene=True`!
        info_ba = protection.bridge_source_info(doc, doc.bridges[1], entries, folder=self.folder)
        self.assertEqual(info_ba["status"], "ready")
        self.assertEqual(info_ba["source"]["timeline"]["box"], "b1")
        self.assertTrue(info_ba["cross_scene"])
        self.assertEqual(info_ba["recommended_mode"], "photometric")

        # Execute with default `mode='full'` -> automatically switches to `mode='photometric'` so dark Night Street
        # exposure is NEVER pulled back to bright Kitchen (`||d_rgb|| >= 0.42` gates photometric RGB pull to 0)!
        dark_bridge_video = self.video_b[:, :, : timing.tokens_for_frames(22)].clone()
        lat_ab = {
            "samples": NestedTensor((dark_bridge_video.clone(), torch.zeros(1, 32, 2, timing.ticks_for_frames(22))))
        }
        seg_ab = nodes.SegmentPlan(
            nodes.SequenceRef("xbr_seq", self.folder, 3, e2, None, None),
            0,
            0,
            22,
            (4, 4),
            None,
            None,
            timeline={"bridge": "b1", "mode": "flf2va", "from": {"box": "a2"}, "to": {"box": "b1"}, "played": 20},
            protection_source=info_ab,
        )
        m_ab, p_ab, o_ab, msg_ab = protection.H3C_ContinuityProtection.execute(patcher(), lat_ab, seg_ab, mode="full").args
        self.assertIn("cross-scene bridge", msg_ab)
        self.assertIn("mode photometric", msg_ab)
        outs_ab, guider_ab = run(m_ab, p_ab, steps=3)
        desc_ab = protection.validate_save(o_ab, outs_ab[0])
        self.assertEqual(desc_ab["protection_mode"], "photometric")
        self.assertEqual(desc_ab["source_box"], "a1")

        # Verify mathematically that dark transition prediction was NOT pulled bright toward `self.video_a`!
        import comfy.utils
        post_v, _ = comfy.utils.unpack_latents(
            guider_ab.denoised_outputs[-1], guider_ab.model_patcher.model.latent_shapes
        )
        p95_dark, _, _ = protection._compute_rgb_photometric_stats(dark_bridge_video)
        p95_post, _, _ = protection._compute_rgb_photometric_stats(post_v)
        self.assertTrue(torch.allclose(p95_post, p95_dark, atol=1e-3))

        # Explicit `mode='contrast_only'` is respected unchanged even on a cross-scene bridge.
        _, _, _, msg_co = protection.H3C_ContinuityProtection.execute(patcher(), lat_ab, seg_ab, mode="contrast_only").args
        self.assertIn("mode contrast_only", msg_co)

    def test_video_layers_anchor_to_host_canonical_scene_root_explicit_and_lazy(self):
        doc = _parse_timeline(
            [
                {
                    "id": "a1",
                    "frames": 90,
                    "prompt": "Kitchen wide",
                    "seed": 1,
                    "schedule": {"entities": [], "place": "e1"},
                    "layers": [{"id": "l_a1", "prompt": "Kitchen close-up angle", "seed": 101}],
                    "switch": {"cuts": [{"at": 30, "to": "l_a1"}], "fade": 0},
                },
                {
                    "id": "b1",
                    "frames": 90,
                    "prompt": "Street",
                    "seed": 2,
                    "cut": True,
                    "new_scene": True,
                    "schedule": {"entities": [], "place": "e2"},
                },
                {
                    "id": "a2",
                    "frames": 90,
                    "prompt": "Return kitchen",
                    "seed": 3,
                    "cut": True,
                    "new_scene": True,
                    "schedule": {"entities": [], "place": "e1"},
                    "layers": [{"id": "l_a2", "prompt": "Returned kitchen side angle", "seed": 102}],
                    "switch": {"cuts": [{"at": 30, "to": "l_a2"}], "fade": 0},
                },
            ],
            requires=["video-layers-1"],
        )
        e1 = _seg_entry(1, "a1")
        e2 = _seg_entry(2, "b1")
        e3 = _seg_entry(3, "a2", extra_timeline={"degradation_protection": {"method": protection.METHOD, "source_box": "a1"}})
        for ent, vid in ((e1, self.video_a), (e2, self.video_b), (e3, self.video_a)):
            store.save_segment(self.folder, ent, vid, self.audio_90, None)
        entries = {1: e1, 2: e2, 3: e3}
        store.write_manifest(self.folder, {"version": 1, "name": "lay_seq", "segments": [e1, e2, e3], "layers": []})

        # 1. Layer on Clip 1 (`a1`, establishing root) anchors directly to `a1`!
        l_info_0 = protection.layer_source_info(doc, 0, entries, folder=self.folder)
        self.assertEqual((l_info_0["status"], l_info_0["mode"], l_info_0["same_shot"], l_info_0["source"]["timeline"]["box"]),
                         ("ready", "cut_memory", False, "a1"))

        # 2. Layer on Scene B (`b1`) anchors to `b1`!
        l_info_1 = protection.layer_source_info(doc, 1, entries, folder=self.folder)
        self.assertEqual(l_info_1["source"]["timeline"]["box"], "b1")

        # 3. Layer on returned Scene A Clip 3 (`a2`) anchors back to Scene A's canonical root `a1` (both explicitly and lazily)!
        l_info_2 = protection.layer_source_info(doc, 2, entries, folder=self.folder)
        self.assertEqual(l_info_2["source"]["timeline"]["box"], "a1")

        lat_lay = {
            "samples": NestedTensor(
                (torch.randn(1, 24, timing.tokens_for_frames(90), 4, 4) * 1.3, self.audio_90.clone())
            )
        }
        seg_lay_lazy = nodes.SegmentPlan(
            nodes.SequenceRef("lay_seq", self.folder, 3, None, None, None),
            0,
            0,
            90,
            (4, 4),
            None,
            None,
            box_order=["a1", "b1", "a2"],
            timeline={"layer": "l_a2", "box": "a2", "layer_ids": ["l_a1", "l_a2"]},
            protection_source=None,
        )
        self.assertIsNone(protection.passthrough_reason(seg_lay_lazy))
        m_lay, p_lay, o_lay, msg_lay = protection.H3C_ContinuityProtection.execute(patcher(), lat_lay, seg_lay_lazy).args
        self.assertIn("video layer, anchor box 1, mode full", msg_lay)
        outs_lay, _ = run(m_lay, p_lay, steps=3)
        with mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None):
            nodes.H3C_SaveSegment.execute(o_lay, outs_lay[0], 24.0, False, 16)
        saved_layer = store.load_manifest(self.folder)["layers"][0]
        self.assertEqual(saved_layer["timeline"]["degradation_protection"]["source_box"], "a1")

    def test_disabled_clip_is_not_chosen_as_scene_root(self):
        bible = {
            "next": 3,
            "entities": [
                {"id": "e1", "kind": "place", "name": "Studio", "pictures": [], "description": "Studio", "looks": []},
            ],
        }
        doc = _parse_timeline(
            [
                {"id": "d1", "frames": 90, "prompt": "Disabled first", "seed": 1, "disabled": True, "schedule": {"entities": [], "place": "e1"}},
                {"id": "a1", "frames": 90, "prompt": "Active root", "seed": 2, "cut": True, "new_scene": True, "schedule": {"entities": [], "place": "e1"}},
                {"id": "a2", "frames": 90, "prompt": "Active follow-up", "seed": 3, "cut": True, "new_scene": False, "memory": "scene", "schedule": {"entities": [], "place": "e1"}},
            ],
            bible=bible,
        )
        e1 = _seg_entry(1, "d1")
        e2 = _seg_entry(2, "a1")
        for ent, vid in ((e1, self.video_a), (e2, self.video_b)):
            store.save_segment(self.folder, ent, vid, self.audio_90, None)
        entries = {1: e1, 2: e2}
        self.assertEqual(anchor_bank.resolve_box_scene_root(doc, 2, entries=entries), 1)
        info = protection.source_info(doc, 2, entries, lambda *_: True, False, False, folder=self.folder)
        self.assertEqual(info["status"], "ready")
        self.assertEqual(info["source"]["timeline"]["box"], "a1")

    def test_multitrack_cross_track_look_and_pin_isolation_and_out_of_order_return(self):
        tracks = [
            {"id": "v1", "type": "video", "name": "V1"},
            {"id": "v2", "type": "video", "name": "V2"},
        ]
        bible = {
            "next": 3,
            "entities": [
                {
                    "id": "e1",
                    "kind": "place",
                    "name": "Kitchen",
                    "pictures": [],
                    "description": "Warm daytime kitchen",
                    "looks": [
                        {"from": "v2_late", "description": "V2 dark kitchen", "pictures": ["image2"]},
                        {"from": "v1_future_look", "description": "V1 night kitchen", "pictures": []},
                    ],
                    "pins": [{"box": "v2_late", "frame": 10}],
                },
                {
                    "id": "e2",
                    "kind": "place",
                    "name": "Street",
                    "pictures": [],
                    "description": "City street",
                    "looks": [],
                },
            ],
        }
        boxes = [
            # boxes[0] sits on V2 at start=500 with a V2-only look and pin on e1.
            {
                "id": "v2_late",
                "track": "v2",
                "start": 500,
                "frames": 90,
                "exact": True,
                "prompt": "V2 kitchen",
                "seed": 1,
                "cut": True,
                "new_scene": True,
                "schedule": {"entities": [], "place": "e1"},
            },
            # boxes[1] sits on V1 at start=360 (future relative to v1_return) and introduces a V1 look change.
            {
                "id": "v1_future_look",
                "track": "v1",
                "start": 360,
                "frames": 90,
                "exact": True,
                "prompt": "V1 night kitchen",
                "seed": 2,
                "cut": True,
                "new_scene": True,
                "schedule": {"entities": [], "place": "e1"},
            },
            # boxes[2] returns to Kitchen on V1 at start=180 -> must match v1_origin (boxes[4], start=0).
            {
                "id": "v1_return",
                "track": "v1",
                "start": 180,
                "frames": 90,
                "exact": True,
                "prompt": "V1 return kitchen",
                "seed": 3,
                "cut": True,
                "new_scene": True,
                "schedule": {"entities": [], "place": "e1"},
            },
            {
                "id": "v1_street",
                "track": "v1",
                "start": 90,
                "frames": 90,
                "exact": True,
                "prompt": "V1 street",
                "seed": 4,
                "cut": True,
                "new_scene": True,
                "schedule": {"entities": [], "place": "e2"},
            },
            {
                "id": "v1_origin",
                "track": "v1",
                "start": 0,
                "frames": 90,
                "exact": True,
                "prompt": "V1 origin kitchen",
                "seed": 5,
                "cut": True,
                "new_scene": True,
                "schedule": {"entities": [], "place": "e1"},
            },
        ]
        doc = _parse_timeline(
            boxes,
            requires=["timeline-tracks-1"],
            tracks=tracks,
            bible=bible,
        )

        # v1_origin (idx 4, start=0) is canonical root on V1; v2_late at boxes[0] must not affect it.
        self.assertIsNone(anchor_bank.resolve_location_root(doc, 4))
        # v1_return (idx 2, start=180) anchors to v1_origin (idx 4, start=0) despite out-of-order boxes[] and V2/future looks.
        self.assertEqual(anchor_bank.resolve_location_root(doc, 2), 4)
        # v1_future_look (idx 1, start=360) has a new V1 look on e1 so it does not anchor to base-look v1_origin.
        self.assertIsNone(anchor_bank.resolve_location_root(doc, 1))
        # v2_late (idx 0) on V2 never anchors to V1 clips.
        self.assertIsNone(anchor_bank.resolve_location_root(doc, 0))

        # Look compatibility token on V1 is invariant to adding/removing V2 looks.
        bible_no_v2_look = {
            "next": 3,
            "entities": [
                {**bible["entities"][0], "looks": [bible["entities"][0]["looks"][1]]},
                bible["entities"][1],
            ],
        }
        doc_no_v2_look = _parse_timeline(
            boxes,
            requires=["timeline-tracks-1"],
            tracks=tracks,
            bible=bible_no_v2_look,
        )
        ids = [b.id for b in doc.boxes]
        pos = {bid: i for i, bid in enumerate(ids)}
        from h3_continuity import story_bible as sb
        scope_with = sb.track_scope(doc)
        scope_without = sb.track_scope(doc_no_v2_look)
        self.assertEqual(
            anchor_bank._look_compatibility_token(bible["entities"][0], ids, 2, pos, scope=scope_with),
            anchor_bank._look_compatibility_token(bible_no_v2_look["entities"][0], ids, 2, pos, scope=scope_without),
        )


if __name__ == "__main__":
    unittest.main()
