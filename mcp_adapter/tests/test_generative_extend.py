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


if __name__ == "__main__":
    unittest.main()
