"""Unit tests for `h3_timeline_edit` `op="extend_clip"` (bidirectional Head & Tail Generative Extend)."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from h3c_mcp.tools import StudioTools, Target, TimelineOperation
from h3c_mcp.transport import StudioClient, StudioError
from tests.support import FixtureStudio


class GenerativeExtendMCPTest(unittest.TestCase):
    def setUp(self):
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.client = StudioClient(self.host.url, roots=[Path(self.temp.name)])
        self.addCleanup(self.client.close)
        self.tools = StudioTools(self.client, None, Path(self.temp.name))

        self.native_target = Target(kind="native", project_id="p_ext", timeline_node="2")
        self.native_rev = {"project": 1, "snapshot": 1}
        self.native_doc = {
            "title": "Neon Alley",
            "sequence": "neon_alley",
            "settings": {"width": 1152, "height": 640, "context_frames": 39, "carry_audio": True},
            "timeline": {
                "version": 1,
                "markers": [
                    {"id": "m1", "frame": 15, "label": "Footstep"},
                    {"id": "m2", "frame": 80, "label": "Door"},
                ],
                "boxes": [
                    {
                        "id": "b1",
                        "frames": 73,
                        "seed": 18446744073709551615,
                        "prompt": "Rainy neon alley.",
                        "patches": [
                            {"id": "p1", "kind": "ai_chunk", "in_frame": 17, "out_frame": 39},
                        ],
                    },
                    {
                        "id": "b2",
                        "frames": 68,
                        "seed": 102,
                        "cut": False,
                        "prompt": "Camera tracks forward.",
                    },
                    {
                        "id": "b3",
                        "frames": 73,
                        "seed": 103,
                        "cut": True,
                        "memory": "selected",
                        "memories": [{"box": "b1", "frame": 10, "label": "callback"}],
                        "prompt": "Reverse angle.",
                    },
                ],
            },
            "extra_widgets": {},
        }

        self.host.routes[("POST", "/h3c/agent/projects/read")] = lambda _r: (
            200,
            {
                "target": self.native_target.wire(),
                "revision": copy.deepcopy(self.native_rev),
                "document_json": json.dumps(self.native_doc),
            },
        )

        def save_native(request):
            body = json.loads(request["body"])
            if body["expected_revision"] != self.native_rev:
                return 409, {"error": {"code": "revision_conflict", "message": "Stale revision"}}
            self.native_doc = body["document"]
            self.native_rev["project"] += 1
            return 200, {
                "target": self.native_target.wire(),
                "revision": copy.deepcopy(self.native_rev),
                "document_json": json.dumps(self.native_doc),
            }

        self.host.routes[("POST", "/h3c/agent/projects/save")] = save_native

        # Managed project fixture
        self.managed_target = Target(kind="managed", id="proj_managed_1")
        self.managed_project = {
            "api_version": 1,
            "id": "proj_managed_1",
            "revision": 3,
            "name": "Managed Cut",
            "profile": "h3_default",
            "profile_sha256": "a" * 64,
            "sequence": "api_" + "b" * 32,
            "settings": {"context_frames": 22, "carry_audio": True},
            "assets": [],
            "consumer": {"editor": "nle"},
            "timeline": {
                "version": 1,
                "boxes": [
                    {"id": "m_b1", "frames": 73, "trim_in": 12, "trim_out": 60, "seed": 7, "prompt": "Shot 1"},
                ],
            },
        }
        self.host.routes[("GET", "/h3c/api/v1/projects/proj_managed_1")] = lambda _r: (
            200,
            copy.deepcopy(self.managed_project),
        )

        def save_managed(request):
            body = json.loads(request["body"])
            if body["expected_revision"] != self.managed_project["revision"]:
                return 409, {"error": {"code": "revision_conflict", "message": "Stale managed revision"}}
            self.managed_project["timeline"] = body["timeline"]
            self.managed_project["revision"] += 1
            return 200, copy.deepcopy(self.managed_project)

        self.host.routes[("PUT", "/h3c/api/v1/projects/proj_managed_1")] = save_managed

    def test_non_destructive_trim_handle_reveal_head_and_tail_on_managed_target(self):
        # m_b1 has rendered=73, trim_in=12 (12f head handle), trim_out=60 (13f tail handle)
        ops = [
            TimelineOperation(op="extend_clip", box_id="m_b1", direction="head", delta_frames=8),
            TimelineOperation(op="extend_clip", box_id="m_b1", direction="tail", delta_frames=13),
        ]
        res = self.tools.h3_timeline_edit(self.managed_target, {"project": 3}, ops)
        self.assertEqual(res["revision"], {"project": 4})
        self.assertEqual(res["applied_operations"], ["extend_clip:m_b1:head+8", "extend_clip:m_b1:tail+13"])

        saved = json.loads(res["document_json"])
        box = saved["timeline"]["boxes"][0]
        self.assertEqual(box["frames"], 73)
        self.assertEqual(box["trim_in"], 4)
        self.assertNotIn("trim_out", box)  # 60 + 13 == 73 -> cleared cleanly
        self.assertNotIn("generative_extend", box)  # pure handle reveal requires no GPU synthesis
        self.assertIn("clip-edits-1", saved["timeline"]["requires"])

    def test_generative_head_pre_extend_and_tail_extend_preserve_uint64_and_shift_coords(self):
        ops = [
            # Head pre-extend on b1 by 10f (exact) -> generates 17f precursor, trim_in=7, shifts patches/memories by +17
            TimelineOperation(
                op="extend_clip",
                box_id="b1",
                direction="head",
                delta_frames=10,
                snap_mode="exact",
                audio_continuation="guide",
                halo_ticks=48,
                extend_prompt=" footsteps approaching puddle before entering frame",
                seed="18446744073709551610",
            ),
            # Tail extend on continuing b2 by 20f (grid) -> snaps +34f on 17k grid (68 -> 102)
            TimelineOperation(
                op="extend_clip",
                box_index=1,
                direction="tail",
                delta_frames=20,
                snap_mode="grid",
                audio_feather=6,
            ),
        ]
        res = self.tools.h3_timeline_edit(self.native_target, {"project": 1, "snapshot": 1}, ops)
        self.assertEqual(res["applied_operations"], ["extend_clip:b1:head+10", "extend_clip:b2:tail+34"])

        saved = json.loads(res["document_json"])
        boxes = {b["id"]: b for b in saved["timeline"]["boxes"]}

        b1 = boxes["b1"]
        self.assertEqual(b1["seed"], 18446744073709551615)  # original uint64 seed preserved
        self.assertEqual(b1["frames"], 90)
        self.assertEqual(b1["trim_in"], 7)
        self.assertEqual(b1["patches"][0]["in_frame"], 34)
        self.assertEqual(b1["patches"][0]["out_frame"], 56)
        self.assertEqual(boxes["b3"]["memories"][0]["frame"], 27)

        spec1 = b1["generative_extend"]
        self.assertEqual(spec1["direction"], "head")
        self.assertEqual(spec1["mode"], "head_precursor")
        self.assertEqual(spec1["generated_new_frames"], 17)
        self.assertEqual(spec1["generated_new_tokens"], 5)
        self.assertEqual(spec1["anchor_context_frames"], 39)
        self.assertEqual(spec1["anchor_tokens"], 12)
        self.assertEqual(spec1["run_total_frames"], 56)
        self.assertEqual(spec1["head_frame_shift"], 17)
        self.assertEqual(spec1["audio_continuation"], "guide")
        self.assertEqual(spec1["halo_ticks"], 48)
        self.assertEqual(spec1["seed"], 18446744073709551610)

        b2 = boxes["b2"]
        self.assertEqual(b2["frames"], 102)
        self.assertEqual(b2["generative_extend"]["mode"], "tail_continuation")
        self.assertEqual(b2["generative_extend"]["generated_new_frames"], 34)
        self.assertEqual(b2["generative_extend"]["audio_feather"], 6)

        # Markers: m1 (15) shifted +10 by b1 head extend -> 25 (unaffected by b2 tail extend at end >= 83+68=151);
        # m2 (80) shifted +10 by b1 head extend -> 90 (still < 151, unaffected by b2 tail extend)
        self.assertEqual([m["frame"] for m in saved["timeline"]["markers"]], [25, 90])

    def test_multitrack_ripple_gap_roll_loop_cleanup_and_collision_rejection(self):
        self.native_doc["timeline"] = {
            "version": 1,
            "requires": ["timeline-tracks-1"],
            "tracks": [
                {"id": "v1", "type": "video", "name": "Video 1"},
                {"id": "v2", "type": "video", "name": "Video 2"},
            ],
            "boxes": [
                {"id": "c1", "track": "v1", "start": 0, "frames": 73, "cut": True, "prompt": "C1"},
                {"id": "c2", "track": "v1", "start": 73, "frames": 68, "cut": False, "prompt": "C2"},
                {"id": "c3", "track": "v1", "start": 180, "frames": 73, "cut": True, "loop_to_start": True, "prompt": "C3"},
                {"id": "v2_end", "track": "v2", "start": 180, "frames": 56, "cut": True, "prompt": "V2 shorter"},
            ],
        }

        # 1. Non-ripple tail extend on c1 collides with c2 at frame 73
        with self.assertRaises(StudioError) as err:
            self.tools.h3_timeline_edit(
                self.native_target,
                copy.deepcopy(self.native_rev),
                [TimelineOperation(op="extend_clip", box_id="c1", direction="tail", delta_frames=17, ripple=False)],
            )
        self.assertEqual(err.exception.code, "invalid_arguments")

        # 2. Ripple tail extend on c1 shifts c2 and c3 on v1 while leaving v2_end at 180
        res1 = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="c1", direction="tail", delta_frames=17, ripple=True)],
        )
        tl1 = json.loads(res1["document_json"])["timeline"]
        by_id1 = {b["id"]: b for b in tl1["boxes"]}
        self.assertEqual(by_id1["c2"]["start"], 90)
        self.assertEqual(by_id1["c3"]["start"], 197)
        self.assertEqual(by_id1["v2_end"]["start"], 180)
        self.assertTrue(by_id1["c3"]["loop_to_start"])

        # 3. Non-ripple head pre-extend on c3 rolls start leftward from 197 -> 180 into the [158, 197) gap
        res2 = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="c3", direction="head", delta_frames=17, ripple=False)],
        )
        tl2 = json.loads(res2["document_json"])["timeline"]
        by_id2 = {b["id"]: b for b in tl2["boxes"]}
        self.assertEqual(by_id2["c3"]["start"], 180)
        self.assertEqual(by_id2["c3"]["frames"], 90)  # end remains 270

        # 4. Extending v2_end past 270 makes v2_end the unique max_end clip -> strips loop_to_start from c3
        res3 = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="v2_end", direction="tail", delta_frames=51)],
        )
        tl3 = json.loads(res3["document_json"])["timeline"]
        by_id3 = {b["id"]: b for b in tl3["boxes"]}
        self.assertNotIn("loop_to_start", by_id3["c3"])

    def test_extend_clip_validation_errors(self):
        with self.assertRaises(ValidationError):
            TimelineOperation(op="extend_clip", box_id="b1", direction="sideways", delta_frames=17)

        bad_ops = [
            TimelineOperation(op="extend_clip", direction="tail", delta_frames=17),  # missing box_id/box_index
            TimelineOperation(op="extend_clip", box_id="b1", delta_frames=17),  # missing direction
            TimelineOperation(op="extend_clip", box_id="b1", direction="tail", delta_frames=0),  # non-positive delta
            TimelineOperation(op="extend_clip", box_id="b1", direction="tail", delta_frames=17, context_frames=25),  # off 17k+5
            TimelineOperation(op="extend_clip", box_id="b1", direction="tail", delta_frames=17, audio_feather=20),
            TimelineOperation(op="extend_clip", box_id="b1", direction="tail", delta_frames=17, halo_ticks=200),
            TimelineOperation(op="extend_clip", box_id="b2", direction="head", delta_frames=17),  # continuing clip head < 0
            TimelineOperation(op="extend_clip", box_id="b1", direction="tail", delta_frames=400),  # exceeds 362 max_frames
        ]
        for bad in bad_ops:
            with self.subTest(op=bad):
                with self.assertRaises(StudioError) as err:
                    self.tools.h3_timeline_edit(self.native_target, copy.deepcopy(self.native_rev), [bad])
                self.assertEqual(err.exception.code, "invalid_arguments")

    def test_chained_same_direction_tail_and_head_coalesce_cleanly(self):
        # Set b1 to 39f fresh clip with patch [10, 27] and memory frame 8
        self.native_doc["timeline"]["boxes"][0]["frames"] = 39
        self.native_doc["timeline"]["boxes"][0]["patches"] = [
            {"id": "p1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 27}
        ]
        self.native_doc["timeline"]["boxes"][2]["memories"] = [{"box": "b1", "frame": 8, "label": "callback"}]

        # Two chained tail +17f extends across sequential unrendered calls coalesce to 73f anchored at 39f
        self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="b1", direction="tail", delta_frames=17)],
        )
        res_tail = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="b1", direction="tail", delta_frames=17)],
        )
        saved_tail = json.loads(res_tail["document_json"])
        b1_tail = saved_tail["timeline"]["boxes"][0]
        self.assertEqual(b1_tail["frames"], 73)
        self.assertEqual(b1_tail["generative_extend"]["previous_rendered_frames"], 39)
        self.assertEqual(b1_tail["generative_extend"]["generated_new_frames"], 34)
        self.assertEqual(b1_tail["generative_extend"]["generated_new_tokens"], 10)
        self.assertEqual(b1_tail["generative_extend"]["run_total_frames"], 73)

        # Reset b1 and chain two head +17f extends in one batch -> coalesces to 73f with +34 total coord shift (not +51)
        self.native_doc["timeline"]["boxes"][0] = {
            "id": "b1",
            "frames": 39,
            "seed": 18446744073709551615,
            "prompt": "Rainy neon alley.",
            "patches": [{"id": "p1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 27}],
        }
        self.native_doc["timeline"]["boxes"][2]["memories"] = [{"box": "b1", "frame": 8, "label": "callback"}]
        res_head = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [
                TimelineOperation(op="extend_clip", box_id="b1", direction="head", delta_frames=17),
                TimelineOperation(op="extend_clip", box_id="b1", direction="head", delta_frames=17),
            ],
        )
        saved_head = json.loads(res_head["document_json"])
        b1_head = saved_head["timeline"]["boxes"][0]
        self.assertEqual(b1_head["frames"], 73)
        self.assertEqual(b1_head["generative_extend"]["previous_rendered_frames"], 39)
        self.assertEqual(b1_head["generative_extend"]["generated_new_frames"], 34)
        self.assertEqual(b1_head["generative_extend"]["head_frame_shift"], 34)
        self.assertEqual(b1_head["patches"][0]["in_frame"], 44)
        self.assertEqual(b1_head["patches"][0]["out_frame"], 61)
        self.assertEqual(saved_head["timeline"]["boxes"][2]["memories"][0]["frame"], 42)

    def test_opposite_direction_and_conflicts_rejected_leaving_doc_unchanged(self):
        self.native_doc["timeline"]["boxes"][0]["frames"] = 39
        self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [
                TimelineOperation(
                    op="extend_clip",
                    box_id="b1",
                    direction="head",
                    delta_frames=17,
                    extend_prompt="lead-in",
                    seed="12345",
                )
            ],
        )
        snapshot_before = copy.deepcopy(self.native_doc)
        rev_before = copy.deepcopy(self.native_rev)

        # Opposite direction (tail after pending head) rejected
        with self.assertRaises(StudioError) as err:
            self.tools.h3_timeline_edit(
                self.native_target,
                copy.deepcopy(self.native_rev),
                [TimelineOperation(op="extend_clip", box_id="b1", direction="tail", delta_frames=17)],
            )
        self.assertEqual(err.exception.code, "invalid_arguments")
        self.assertIn("pending 'head'", str(err.exception))
        self.assertEqual(self.native_doc, snapshot_before)
        self.assertEqual(self.native_rev, rev_before)

        # Conflicting prompt rejected
        with self.assertRaises(StudioError) as err_p:
            self.tools.h3_timeline_edit(
                self.native_target,
                copy.deepcopy(self.native_rev),
                [TimelineOperation(op="extend_clip", box_id="b1", direction="head", delta_frames=17, extend_prompt="other")],
            )
        self.assertEqual(err_p.exception.code, "invalid_arguments")
        self.assertIn("Conflicting extend_prompt", str(err_p.exception))
        self.assertEqual(self.native_doc, snapshot_before)

        # Conflicting seed rejected
        with self.assertRaises(StudioError) as err_s:
            self.tools.h3_timeline_edit(
                self.native_target,
                copy.deepcopy(self.native_rev),
                [TimelineOperation(op="extend_clip", box_id="b1", direction="head", delta_frames=17, seed="99999")],
            )
        self.assertEqual(err_s.exception.code, "invalid_arguments")
        self.assertIn("Conflicting seed", str(err_s.exception))
        self.assertEqual(self.native_doc, snapshot_before)

    def test_rendered_status_unblocks_opposite_direction_on_managed_target(self):
        from h3c_mcp.tools.timeline import _extend_spec_fingerprint

        self.managed_project["timeline"]["boxes"] = [
            {"id": "m_b1", "frames": 39, "seed": 7, "prompt": "Shot 1"}
        ]
        # 1. Head extend +17f -> pending
        res1 = self.tools.h3_timeline_edit(
            self.managed_target,
            {"project": self.managed_project["revision"]},
            [TimelineOperation(op="extend_clip", box_id="m_b1", direction="head", delta_frames=17)],
        )
        head_spec = json.loads(res1["document_json"])["timeline"]["boxes"][0]["generative_extend"]
        head_fp = _extend_spec_fingerprint(head_spec)
        self.assertIsNotNone(head_fp)

        # 2. Simulate completed render in managed project status
        self.managed_project["status"] = {
            "ok": True,
            "boxes": [{"id": "m_b1", "status": "done", "generative_extend_done": head_fp}],
        }
        res2 = self.tools.h3_timeline_edit(
            self.managed_target,
            {"project": self.managed_project["revision"]},
            [TimelineOperation(op="extend_clip", box_id="m_b1", direction="tail", delta_frames=17)],
        )
        b1 = json.loads(res2["document_json"])["timeline"]["boxes"][0]
        self.assertEqual(b1["frames"], 73)
        self.assertEqual(b1["generative_extend"]["direction"], "tail")
        self.assertEqual(b1["generative_extend"]["previous_rendered_frames"], 56)
        self.assertEqual(b1["generative_extend"]["generated_new_frames"], 17)

    def test_head_extend_shifts_nested_patch_keyframes_and_switch_cuts(self):
        self.native_doc["settings"]["context_frames"] = 22
        self.native_doc["timeline"] = {
            "version": 1,
            "requires": ["clip-edits-1", "video-layers-1"],
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "seed": 42,
                    "cut": True,
                    "prompt": "Hero stands on rooftop",
                    "layers": [{"id": "b1_alt", "prompt": "Close-up rooftop"}],
                    "switch": {
                        "fade": 0,
                        "sound": "screen",
                        "cuts": [
                            {"at": 20, "to": "b1_alt"},
                            {"at": 40, "to": "b1"},
                        ],
                    },
                    "patches": [
                        {
                            "id": "p_kf",
                            "kind": "keyframe_chunk",
                            "in_frame": 10,
                            "out_frame": 35,
                            "snapped_start": 10,
                            "snapped_end": 35,
                            "guide_frame": 12,
                            "keyframe_guides": [
                                {"frame": 12, "image": {"type": "output", "subfolder": "h3_previews", "filename": "kf1.png"}},
                                {"frame": 24, "image": {"type": "output", "subfolder": "h3_previews", "filename": "kf2.png"}},
                            ],
                            "spatial_mask": {
                                "file": {"type": "output", "subfolder": "h3_masks", "filename": "mask.png"},
                                "feather": 8,
                                "keyframes": [
                                    {"frame": 10, "tx": 0.0, "ty": 0.0, "sx": 1.0, "sy": 1.0, "rot_deg": 0.0},
                                    {"frame": 30, "tx": 0.1, "ty": -0.05, "sx": 1.1, "sy": 1.1, "rot_deg": 5.0},
                                ],
                            },
                            "visual_boxes": [
                                {
                                    "id": 1,
                                    "intent": "change",
                                    "note": "Jacket collar",
                                    "keyframes": [
                                        {"frame": 12, "bbox": [0.2, 0.2, 0.3, 0.3], "visible": True},
                                        {"frame": 28, "bbox": [0.25, 0.2, 0.3, 0.3], "visible": True},
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="b1", direction="head", delta_frames=17, snap_mode="grid")],
        )
        saved = json.loads(res["document_json"])
        b1 = saved["timeline"]["boxes"][0]
        self.assertEqual(b1["frames"], 73)
        self.assertEqual(b1["generative_extend"]["head_frame_shift"], 17)
        p = b1["patches"][0]
        self.assertEqual((p["in_frame"], p["out_frame"], p["guide_frame"]), (27, 52, 29))
        self.assertEqual([g["frame"] for g in p["keyframe_guides"]], [29, 41])
        self.assertEqual([k["frame"] for k in p["spatial_mask"]["keyframes"]], [27, 47])
        self.assertEqual([k["frame"] for k in p["visual_boxes"][0]["keyframes"]], [29, 45])
        self.assertEqual(b1["switch"]["cuts"], [{"at": 37, "to": "b1_alt"}, {"at": 57, "to": "b1"}])

    def test_retimed_speed_and_reverse_ripple_and_overlap_checks(self):
        self.native_doc["settings"]["context_frames"] = 22
        # 56f at speed=2.0 -> 28 visible frames; +17 raw frames -> 73f -> 37 visible frames (delta = +9)
        self.native_doc["timeline"] = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "markers": [
                {"id": "m_inside", "frame": 10, "label": "Inside b1"},
                {"id": "m_cut", "frame": 28, "label": "Cut to b2"},
            ],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 56, "speed": 2.0, "cut": True, "prompt": "Fast"},
                {"id": "b2", "track": "v1", "start": 28, "frames": 56, "cut": True, "prompt": "Next"},
            ],
        }
        # ripple=False rejects overlap with adjacent b2 at frame 28
        with self.assertRaises(StudioError) as err:
            self.tools.h3_timeline_edit(
                self.native_target,
                copy.deepcopy(self.native_rev),
                [TimelineOperation(op="extend_clip", box_id="b1", direction="tail", delta_frames=17, ripple=False)],
            )
        self.assertEqual(err.exception.code, "invalid_arguments")

        # ripple=True shifts b2 and m_cut from 28 -> 37 (+9 retimed visible delta)
        res_fast = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="b1", direction="tail", delta_frames=17, ripple=True)],
        )
        self.assertEqual(res_fast["applied_operations"], ["extend_clip:b1:tail+9"])
        tl_fast = json.loads(res_fast["document_json"])["timeline"]
        by_id = {b["id"]: b for b in tl_fast["boxes"]}
        self.assertEqual(by_id["b1"]["frames"], 73)
        self.assertEqual(by_id["b1"]["generative_extend"]["generated_new_frames"], 17)
        self.assertEqual(by_id["b1"]["generative_extend"]["effective_added_frames"], 17)
        self.assertEqual(by_id["b1"]["generative_extend"]["previous_rendered_frames"], 56)
        self.assertEqual(by_id["b2"]["start"], 37)
        self.assertEqual([m["frame"] for m in tl_fast["markers"]], [10, 37])

        # speed=0.5: 56f -> 112 visible frames; +17 raw frames -> 73f -> 146 visible frames (delta = +34)
        self.native_doc["timeline"] = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "markers": [{"id": "m_end", "frame": 112, "label": "End"}],
            "boxes": [
                {"id": "s1", "track": "v1", "start": 0, "frames": 56, "speed": 0.5, "cut": True, "prompt": "Slow"},
                {"id": "s2", "track": "v1", "start": 112, "frames": 56, "cut": True, "prompt": "After slow"},
            ],
        }
        res_slow = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="s1", direction="tail", delta_frames=17, ripple=True)],
        )
        self.assertEqual(res_slow["applied_operations"], ["extend_clip:s1:tail+34"])
        tl_slow = json.loads(res_slow["document_json"])["timeline"]
        by_id_slow = {b["id"]: b for b in tl_slow["boxes"]}
        self.assertEqual(by_id_slow["s2"]["start"], 146)
        self.assertEqual(tl_slow["markers"][0]["frame"], 146)

        # reverse=True + speed=2.0: head extend with ripple=False rolls start leftward by 9 into [28, 37) gap
        self.native_doc["timeline"] = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "boxes": [
                {"id": "r0", "track": "v1", "start": 0, "frames": 56, "speed": 2.0, "cut": True, "prompt": "Lead"},
                {"id": "r1", "track": "v1", "start": 37, "frames": 56, "speed": 2.0, "reverse": True, "cut": True, "prompt": "Rev"},
            ],
        }
        res_rev = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="r1", direction="head", delta_frames=17, ripple=False)],
        )
        self.assertEqual(res_rev["applied_operations"], ["extend_clip:r1:head+9"])
        tl_rev = json.loads(res_rev["document_json"])["timeline"]
        by_id_rev = {b["id"]: b for b in tl_rev["boxes"]}
        self.assertEqual(by_id_rev["r1"]["start"], 28)
        self.assertEqual(by_id_rev["r1"]["frames"], 73)
        self.assertEqual(by_id_rev["r1"]["generative_extend"]["head_frame_shift"], 17)

        # Further head extend with ripple=False overlaps r0 ending at 28
        with self.assertRaises(StudioError) as rev_err:
            self.tools.h3_timeline_edit(
                self.native_target,
                copy.deepcopy(self.native_rev),
                [TimelineOperation(op="extend_clip", box_id="r1", direction="head", delta_frames=17, ripple=False)],
            )
        self.assertEqual(rev_err.exception.code, "invalid_arguments")

    def test_backend_and_mcp_produce_identical_mutated_documents(self):
        import sys

        repo_root = str(Path(__file__).resolve().parents[2])
        added_path = repo_root not in sys.path
        if added_path:
            sys.path.insert(0, repo_root)
        try:
            from h3_continuity import generative_extend as backend_ge
        finally:
            if added_path and repo_root in sys.path:
                sys.path.remove(repo_root)

        base_doc = {
            "settings": {"context_frames": 22, "carry_audio": True},
            "timeline": {
                "version": 1,
                "requires": ["timeline-tracks-1", "clip-edits-1", "video-layers-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                "bible": {
                    "entities": [
                        {
                            "id": "e1",
                            "name": "Hero",
                            "kind": "character",
                            "description": "Protagonist",
                            "pictures": [],
                            "looks": [],
                            "pins": [
                                {"box": "b1", "frame": 15},
                                {"box": "b2", "frame": 8},
                            ],
                        }
                    ]
                },
                "markers": [
                    {"id": "m1", "frame": 10, "label": "Start"},
                    {"id": "m2", "frame": 28, "label": "Boundary"},
                ],
                "boxes": [
                    {
                        "id": "b1",
                        "track": "v1",
                        "start": 0,
                        "frames": 56,
                        "speed": 2.0,
                        "reverse": True,
                        "seed": 42,
                        "cut": True,
                        "prompt": "Retimed patched clip",
                        "layers": [
                            {
                                "id": "b1_alt",
                                "prompt": "Alt",
                                "previews": [
                                    {"frame": 0, "target": {"kind": "first"}},
                                    {"frame": 22, "target": {"kind": "shot", "shot": 2}},
                                ],
                            }
                        ],
                        "switch": {"fade": 0, "sound": "screen", "cuts": [{"at": 20, "to": "b1_alt"}]},
                        "patches": [
                            {
                                "id": "p1",
                                "kind": "keyframe_chunk",
                                "in_frame": 10,
                                "out_frame": 35,
                                "guide_frame": 12,
                                "keyframe_guides": [{"frame": 12, "image": None}, {"frame": 24, "image": None}],
                                "spatial_mask": {
                                    "file": {"type": "output", "subfolder": "h3_masks", "filename": "m.png"},
                                    "keyframes": [{"frame": 10, "tx": 0.0}, {"frame": 30, "tx": 0.2}],
                                },
                                "visual_boxes": [
                                    {
                                        "id": 1,
                                        "intent": "change",
                                        "note": "Box",
                                        "keyframes": [{"frame": 12, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}],
                                    }
                                ],
                            }
                        ],
                    },
                    {
                        "id": "b2",
                        "track": "v1",
                        "start": 28,
                        "frames": 56,
                        "cut": True,
                        "prompt": "Adjacent clip",
                        "layers": [
                            {
                                "id": "b2_alt",
                                "prompt": "Wide",
                                "memory": "selected",
                                "memories": [
                                    {"box": "b1", "frame": 18},
                                ],
                            }
                        ],
                        "switch": {"fade": 0, "sound": "screen", "cuts": [{"at": 20, "to": "b2_alt"}]},
                    },
                ],
            },
        }

        backend_doc = copy.deepcopy(base_doc)
        backend_plan = backend_ge.apply_extend_clip(
            backend_doc, box_id="b1", direction="head", delta_frames=17, snap_mode="grid", ripple=True
        )
        self.assertEqual(backend_plan.visible_frames_before, 28)
        self.assertEqual(backend_plan.visible_frames_after, 37)

        self.native_doc = copy.deepcopy(base_doc)
        res = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="b1", direction="head", delta_frames=17, snap_mode="grid", ripple=True)],
        )
        mcp_doc = json.loads(res["document_json"])

        self.assertEqual(mcp_doc["timeline"]["boxes"], backend_doc["timeline"]["boxes"])
        self.assertEqual(mcp_doc["timeline"]["markers"], backend_doc["timeline"]["markers"])
        self.assertEqual(mcp_doc["timeline"]["bible"], backend_doc["timeline"]["bible"])
        self.assertEqual([pr["frame"] for pr in mcp_doc["timeline"]["boxes"][0]["layers"][0]["previews"]], [0, 39])
        self.assertEqual(
            mcp_doc["timeline"]["boxes"][1]["layers"][0]["memories"],
            [{"box": "b1", "frame": 35}],
        )
        self.assertEqual(
            mcp_doc["timeline"]["bible"]["entities"][0]["pins"],
            [{"box": "b1", "frame": 32}, {"box": "b2", "frame": 8}],
        )

    def test_retimed_edge_cases_handle_reveal_exact_snap_freeze_and_gap_overlap(self):
        self.native_doc["settings"]["context_frames"] = 22
        # (a) Retimed handle_reveal including fractional rounding (delta_frames=1 at speed=4.0 -> 0 visible delta)
        self.native_doc["timeline"] = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "markers": [{"id": "m_cut", "frame": 10, "label": "Cut"}],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 56, "trim_out": 40, "speed": 4.0, "cut": True, "prompt": "Fast"},
                {"id": "b2", "track": "v1", "start": 10, "frames": 56, "cut": True, "prompt": "Next"},
            ],
        }
        res_r1 = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="b1", direction="tail", delta_frames=1, ripple=True)],
        )
        self.assertEqual(res_r1["applied_operations"], ["extend_clip:b1:tail+0"])
        tl_r1 = json.loads(res_r1["document_json"])["timeline"]
        self.assertEqual(tl_r1["boxes"][0]["trim_out"], 41)
        self.assertEqual(tl_r1["boxes"][1]["start"], 10)
        self.assertEqual(tl_r1["markers"][0]["frame"], 10)

        # Next +1 frame (41 -> 42 at speed=4.0) crosses half-up threshold -> +1 visible frame
        res_r2 = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="b1", direction="tail", delta_frames=1, ripple=True)],
        )
        self.assertEqual(res_r2["applied_operations"], ["extend_clip:b1:tail+1"])
        tl_r2 = json.loads(res_r2["document_json"])["timeline"]
        self.assertEqual(tl_r2["boxes"][0]["trim_out"], 42)
        self.assertEqual(tl_r2["boxes"][1]["start"], 11)
        self.assertEqual(tl_r2["markers"][0]["frame"], 11)

        # (b) Retimed snap_mode="exact" on trimmed clip (tail and head)
        self.native_doc["timeline"] = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "boxes": [
                {"id": "e1", "track": "v1", "start": 0, "frames": 56, "trim_in": 4, "trim_out": 48, "speed": 2.0, "cut": True, "prompt": "Trimmed"},
                {"id": "e2", "track": "v1", "start": 22, "frames": 56, "cut": True, "prompt": "After"},
            ],
        }
        res_et = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="e1", direction="tail", delta_frames=12, snap_mode="exact", ripple=True)],
        )
        self.assertEqual(res_et["applied_operations"], ["extend_clip:e1:tail+6"])
        tl_et = json.loads(res_et["document_json"])["timeline"]
        self.assertEqual(tl_et["boxes"][0]["frames"], 73)
        self.assertEqual(tl_et["boxes"][0]["trim_out"], 60)
        self.assertEqual(tl_et["boxes"][0]["generative_extend"]["effective_added_frames"], 12)
        self.assertEqual(tl_et["boxes"][1]["start"], 28)

        self.native_doc["timeline"] = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "boxes": [
                {"id": "eh1", "track": "v1", "start": 0, "frames": 56, "trim_in": 4, "trim_out": 50, "speed": 2.0, "cut": True, "prompt": "Trimmed head"},
                {"id": "eh2", "track": "v1", "start": 23, "frames": 56, "cut": True, "prompt": "After"},
            ],
        }
        res_eh = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="eh1", direction="head", delta_frames=10, snap_mode="exact", ripple=True)],
        )
        self.assertEqual(res_eh["applied_operations"], ["extend_clip:eh1:head+5"])
        tl_eh = json.loads(res_eh["document_json"])["timeline"]
        self.assertEqual(tl_eh["boxes"][0]["trim_in"], 11)
        self.assertEqual(tl_eh["boxes"][0]["trim_out"], 67)
        self.assertEqual(tl_eh["boxes"][1]["start"], 28)

        # (c) Freeze clip with stale speed during handle_reveal ignores speed
        self.native_doc["timeline"] = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "boxes": [
                {"id": "fz1", "track": "v1", "start": 0, "frames": 48, "freeze": {"frames": 48}, "trim_out": 30, "speed": 2.0, "cut": True, "prompt": "Frozen"},
                {"id": "fz2", "track": "v1", "start": 30, "frames": 56, "cut": True, "prompt": "After freeze"},
            ],
        }
        res_fz = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="fz1", direction="tail", delta_frames=10, ripple=True)],
        )
        self.assertEqual(res_fz["applied_operations"], ["extend_clip:fz1:tail+10"])
        tl_fz = json.loads(res_fz["document_json"])["timeline"]
        self.assertEqual(tl_fz["boxes"][0]["trim_out"], 40)
        self.assertEqual(tl_fz["boxes"][1]["start"], 40)

        # (d) speed=0.5 with ripple=False against a 20f gap (>17 raw delta_frames, <34 retimed added)
        self.native_doc["timeline"] = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "boxes": [
                {"id": "g1", "track": "v1", "start": 0, "frames": 56, "speed": 0.5, "cut": True, "prompt": "Slow"},
                {"id": "g2", "track": "v1", "start": 132, "frames": 56, "cut": True, "prompt": "Gap 20f"},
            ],
        }
        with self.assertRaises(StudioError) as gap_err:
            self.tools.h3_timeline_edit(
                self.native_target,
                copy.deepcopy(self.native_rev),
                [TimelineOperation(op="extend_clip", box_id="g1", direction="tail", delta_frames=17, ripple=False)],
            )
        self.assertEqual(gap_err.exception.code, "invalid_arguments")

        # Exact 34f gap (start=146) succeeds with ripple=False
        self.native_doc["timeline"]["boxes"][1]["start"] = 146
        res_gap_ok = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="g1", direction="tail", delta_frames=17, ripple=False)],
        )
        self.assertEqual(res_gap_ok["applied_operations"], ["extend_clip:g1:tail+34"])
        tl_gap_ok = json.loads(res_gap_ok["document_json"])["timeline"]
        self.assertEqual(tl_gap_ok["boxes"][1]["start"], 146)

    def test_shift_head_extend_coords_and_retimed_visible_boundary_inputs(self):
        from h3c_mcp.tools.timeline import _retimed_visible_frames, _shift_head_extend_coords

        self.assertEqual(_retimed_visible_frames(0, {"speed": 2.0}), 0)
        self.assertEqual(_retimed_visible_frames(-3, {"speed": 0.5}), 0)
        self.assertEqual(_retimed_visible_frames(20, {"speed": 2.0, "freeze": {"frames": 20}}), 20)
        self.assertEqual(_retimed_visible_frames(1, {"speed": 4.0}), 1)
        self.assertEqual(_retimed_visible_frames(3, {"speed": 2.0}), 2)
        for bad in (None, True, False, "2.0", float("nan"), float("inf"), 0.0, 0.24, 4.01):
            self.assertEqual(_retimed_visible_frames(20, {"speed": bad}), 20)

        box = {
            "id": "b1",
            "patches": [None, {"in_frame": 5, "out_frame": True, "keyframe_guides": [None, {"frame": 6}, {"frame": 6.5}]}],
            "switch": {"cuts": [None, {"at": 10}, {"at": False}]},
            "previews": [{"frame": 0, "shot": 1}, {"frame": 12, "shot": 2}],
            "layers": [None, {"id": "l1", "previews": [{"frame": 0, "target": {"kind": "first"}}, {"frame": 8}]}],
        }
        snap = copy.deepcopy(box)
        for bad_shift in (0, -17, True, 17.0, None):
            _shift_head_extend_coords({}, box, bad_shift)
        self.assertEqual(box, snap)
        _shift_head_extend_coords(None, None, 17)
        _shift_head_extend_coords(None, box, 17)
        self.assertEqual(box["patches"][1]["in_frame"], 22)
        self.assertIs(box["patches"][1]["out_frame"], True)
        self.assertEqual(box["patches"][1]["keyframe_guides"][1]["frame"], 23)
        self.assertEqual(box["patches"][1]["keyframe_guides"][2]["frame"], 6.5)
        self.assertEqual(box["switch"]["cuts"][1]["at"], 27)
        self.assertIs(box["switch"]["cuts"][2]["at"], False)
        self.assertEqual([p["frame"] for p in box["previews"]], [0, 29])
        self.assertEqual([p["frame"] for p in box["layers"][1]["previews"]], [0, 25])

    def test_coalescing_preserves_retimed_ripple_and_nested_head_shifts(self):
        self.native_doc["settings"]["context_frames"] = 22
        self.native_doc["timeline"] = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "markers": [{"id": "m_cut", "frame": 28, "label": "Cut"}],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 56, "speed": 2.0, "cut": True, "prompt": "Fast"},
                {"id": "b2", "track": "v1", "start": 28, "frames": 56, "cut": True, "prompt": "Next"},
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [
                TimelineOperation(op="extend_clip", box_id="b1", direction="tail", delta_frames=17, ripple=True),
                TimelineOperation(op="extend_clip", box_id="b1", direction="tail", delta_frames=17, ripple=True),
            ],
        )
        self.assertEqual(res["applied_operations"], ["extend_clip:b1:tail+9", "extend_clip:b1:tail+8"])
        tl = json.loads(res["document_json"])["timeline"]
        self.assertEqual(tl["boxes"][0]["frames"], 90)
        self.assertEqual(tl["boxes"][0]["generative_extend"]["previous_rendered_frames"], 56)
        self.assertEqual(tl["boxes"][0]["generative_extend"]["generated_new_frames"], 34)
        self.assertEqual(tl["boxes"][0]["generative_extend"]["effective_added_frames"], 34)
        self.assertEqual(tl["boxes"][1]["start"], 45)
        self.assertEqual(tl["markers"][0]["frame"], 45)

    def test_native_rendered_extend_done_unblocks_opposite_and_fresh_same_direction_extends(self):
        from h3c_mcp.tools.timeline import _extend_spec_fingerprint

        rendered_done: dict[str, str] = {}
        self.host.routes[("POST", "/h3c/agent/projects/read")] = lambda _r: (
            200,
            {
                "target": self.native_target.wire(),
                "revision": copy.deepcopy(self.native_rev),
                "document_json": json.dumps(self.native_doc),
                "rendered_extend_done": copy.deepcopy(rendered_done),
            },
        )

        # 1. First tail extend on b1 (73f -> 90f) with prompt & seed
        res1 = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [
                TimelineOperation(
                    op="extend_clip",
                    box_id="b1",
                    direction="tail",
                    delta_frames=17,
                    extend_prompt="first tail beat",
                    seed="1001",
                )
            ],
        )
        tl1 = json.loads(res1["document_json"])["timeline"]
        spec1 = tl1["boxes"][0]["generative_extend"]
        self.assertEqual(tl1["boxes"][0]["frames"], 90)
        self.assertEqual(spec1["previous_rendered_frames"], 73)
        self.assertEqual(spec1["generated_new_frames"], 17)

        # 2. While unrendered (rendered_extend_done={}), opposite-direction & conflicting same-direction fail
        with self.assertRaises(StudioError) as opp_err:
            self.tools.h3_timeline_edit(
                self.native_target,
                copy.deepcopy(self.native_rev),
                [TimelineOperation(op="extend_clip", box_id="b1", direction="head", delta_frames=17)],
            )
        self.assertEqual(opp_err.exception.code, "invalid_arguments")

        with self.assertRaises(StudioError) as prompt_err:
            self.tools.h3_timeline_edit(
                self.native_target,
                copy.deepcopy(self.native_rev),
                [
                    TimelineOperation(
                        op="extend_clip",
                        box_id="b1",
                        direction="tail",
                        delta_frames=17,
                        extend_prompt="second tail beat",
                        seed="2002",
                    )
                ],
            )
        self.assertEqual(prompt_err.exception.code, "invalid_arguments")

        # 3. After render stamps generative_extend_done in manifest -> native read returns rendered_extend_done
        rendered_done["b1"] = _extend_spec_fingerprint(spec1)

        # Fresh same-direction tail extend with new prompt & seed succeeds and anchors to 90f (NOT 73f!)
        res2 = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [
                TimelineOperation(
                    op="extend_clip",
                    box_id="b1",
                    direction="tail",
                    delta_frames=17,
                    extend_prompt="second tail beat",
                    seed="2002",
                )
            ],
        )
        tl2 = json.loads(res2["document_json"])["timeline"]
        spec2 = tl2["boxes"][0]["generative_extend"]
        self.assertEqual(tl2["boxes"][0]["frames"], 107)
        self.assertEqual(spec2["previous_rendered_frames"], 90)
        self.assertEqual(spec2["generated_new_frames"], 17)
        self.assertEqual(spec2["prompt"], "second tail beat")
        self.assertEqual(spec2["seed"], 2002)

        # 4. After second render completes, opposite-direction (head) extend is also unblocked!
        rendered_done["b1"] = _extend_spec_fingerprint(spec2)
        res3 = self.tools.h3_timeline_edit(
            self.native_target,
            copy.deepcopy(self.native_rev),
            [TimelineOperation(op="extend_clip", box_id="b1", direction="head", delta_frames=17)],
        )
        tl3 = json.loads(res3["document_json"])["timeline"]
        spec3 = tl3["boxes"][0]["generative_extend"]
        self.assertEqual(tl3["boxes"][0]["frames"], 124)
        self.assertEqual(spec3["direction"], "head")
        self.assertEqual(spec3["previous_rendered_frames"], 107)
        self.assertEqual(spec3["generated_new_frames"], 17)


if __name__ == "__main__":
    unittest.main()
