"""Pure-Python regression tests for pending generative_extend guardrails and length verification."""

from __future__ import annotations

import contextlib
import copy
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import h3_continuity
from h3_continuity import generative_extend as ge


@contextlib.contextmanager
def _optional_stubs():
    """Use real ComfyUI CPU when COMFY_ROOT is set; otherwise scope minimal stubs cleanly."""
    if os.environ.get("COMFY_ROOT"):
        from tests.continuity_support import enable_comfy_cpu

        enable_comfy_cpu()
        yield
        return

    needed = (
        "numpy",
        "torch",
        "torch.nn",
        "torch.nn.functional",
        "PIL",
        "PIL.Image",
        "safetensors",
        "safetensors.torch",
        "jsonschema",
        "av",
        "folder_paths",
        "comfy_api",
        "comfy_api.latest",
        "comfy_api.latest._input_impl",
        "comfy_api.latest._input_impl.video_types",
        "comfy",
        "comfy.model_management",
        "comfy.nested_tensor",
        "comfy.utils",
        "comfy_extras",
        "comfy_extras.nodes_audio",
        "comfy_execution",
        "comfy_execution.graph_utils",
        "server",
        "aiohttp",
        "yaml",
    )
    before_modules = set(sys.modules)
    before_h3_attrs = set(vars(h3_continuity))
    installed_stubs = []
    try:
        for name in needed:
            if name in sys.modules:
                continue
            try:
                __import__(name)
                continue
            except ImportError:
                pass
            mod = types.ModuleType(name)
            mod.__path__ = []  # type: ignore[attr-defined]
            if name == "numpy":
                mod.array = lambda *_a, **_kw: None  # type: ignore[attr-defined]
                mod.ndarray = object  # type: ignore[attr-defined]
                mod.float32 = float  # type: ignore[attr-defined]
                mod.float64 = float  # type: ignore[attr-defined]
                mod.linalg = types.SimpleNamespace(inv=lambda *_a, **_kw: None)  # type: ignore[attr-defined]
            elif name == "torch":
                mod.Tensor = object  # type: ignore[attr-defined]
                mod.float32 = float  # type: ignore[attr-defined]
                mod.tensor = lambda *_a, **_kw: None  # type: ignore[attr-defined]
                mod.no_grad = lambda: (lambda fn: fn)  # type: ignore[attr-defined]
            elif name == "comfy_extras.nodes_audio":
                mod.load = None  # type: ignore[attr-defined]
            elif name == "comfy_execution.graph_utils":
                mod.ExecutionBlocker = object  # type: ignore[attr-defined]
                mod.is_link = lambda *_a, **_kw: False  # type: ignore[attr-defined]
            elif name == "jsonschema":
                mod.Draft202012Validator = lambda *_a, **_kw: None  # type: ignore[attr-defined]
            elif name == "PIL":
                mod.Image = types.ModuleType("PIL.Image")  # type: ignore[attr-defined]
            elif name == "safetensors":
                mod.torch = types.ModuleType("safetensors.torch")  # type: ignore[attr-defined]
                mod.SafetensorError = type("SafetensorError", (Exception,), {})  # type: ignore[attr-defined]
                mod.safe_open = None  # type: ignore[attr-defined]
            elif name == "safetensors.torch":
                mod.load_file = None  # type: ignore[attr-defined]
                mod.save_file = None  # type: ignore[attr-defined]
            elif name == "comfy_api.latest._input_impl.video_types":
                mod.set_video_color_properties = lambda *_a, **_kw: None  # type: ignore[attr-defined]
                mod.video_stream_color_space = lambda *_a, **_kw: None  # type: ignore[attr-defined]
            elif name == "comfy_api.latest":
                mod.io = types.SimpleNamespace(
                    ComfyNode=object,
                    NodeOutput=object,
                    Custom=lambda *_a, **_kw: object,
                )  # type: ignore[attr-defined]
                mod.ui = types.SimpleNamespace()  # type: ignore[attr-defined]
                mod.ComfyExtension = object  # type: ignore[attr-defined]
            elif name == "aiohttp":
                mod.web = types.SimpleNamespace(RouteTableDef=object)  # type: ignore[attr-defined]
                mod.ClientError = Exception  # type: ignore[attr-defined]
            sys.modules[name] = mod
            installed_stubs.append(name)
        if "h3_continuity.sequence_mastering" not in sys.modules and getattr(sys.modules.get("numpy"), "arange", None) is None:
            sm = types.ModuleType("h3_continuity.sequence_mastering")
            sm.DEFAULTS = {}  # type: ignore[attr-defined]
            sys.modules["h3_continuity.sequence_mastering"] = sm
            installed_stubs.append("h3_continuity.sequence_mastering")
        yield
    finally:
        if installed_stubs:
            for name in list(sys.modules):
                if name not in before_modules:
                    sys.modules.pop(name, None)
            for attr in list(vars(h3_continuity)):
                if attr not in before_h3_attrs:
                    try:
                        delattr(h3_continuity, attr)
                    except AttributeError:
                        pass


def _base_doc(frames: int = 39, *, cut: bool = True, trim_in: int = 0, trim_out: int | None = None) -> dict:
    b1: dict = {
        "id": "b1",
        "frames": frames,
        "seed": 42,
        "cut": cut,
        "prompt": "Rainy neon alley.",
        "patches": [{"id": "p1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 27}],
        "plate_changes": [{"slot": "image1", "frame": 12, "revision": "r1"}],
        "previews": [
            {"frame": 0, "target": {"kind": "first"}},
            {"frame": 20, "target": {"kind": "shot", "shot": 2}},
        ],
    }
    if trim_in:
        b1["trim_in"] = trim_in
    if trim_out is not None:
        b1["trim_out"] = trim_out
    return {
        "name": "test_seq",
        "settings": {"context_frames": 39, "carry_audio": True},
        "timeline": {
            "version": 1,
            "markers": [{"id": "m1", "frame": 15, "label": "Beat"}, {"id": "m2", "frame": 50, "label": "Cue"}],
            "boxes": [
                b1,
                {"id": "b2", "frames": 68, "seed": 43, "cut": False, "prompt": "Continuation."},
                {
                    "id": "b3",
                    "frames": 39,
                    "seed": 44,
                    "cut": True,
                    "memory": "selected",
                    "memories": [{"box": "b1", "frame": 8, "label": "anchor"}],
                    "prompt": "Callback.",
                },
            ],
        },
    }


class PendingExtendGuardrailsTest(unittest.TestCase):
    def test_tail_plus_tail_coalesces_to_single_pass_anchored_to_original(self):
        doc = _base_doc(39)
        p1 = ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
        self.assertEqual(doc["timeline"]["boxes"][0]["frames"], 56)
        self.assertEqual(p1.previous_rendered_frames, 39)
        self.assertEqual(p1.generated_new_frames, 17)

        p2 = ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
        b1 = doc["timeline"]["boxes"][0]
        spec = b1["generative_extend"]
        self.assertEqual(b1["frames"], 73)
        self.assertEqual(p2.effective_added_frames, 17)
        self.assertEqual(p2.previous_rendered_frames, 39)
        self.assertEqual(p2.generated_new_frames, 34)
        self.assertEqual(spec["previous_rendered_frames"], 39)
        self.assertEqual(spec["generated_new_frames"], 34)
        self.assertEqual(spec["generated_new_tokens"], 10)
        self.assertEqual(spec["anchor_context_frames"], 39)
        self.assertEqual(spec["run_total_frames"], 73)
        self.assertEqual(spec["head_frame_shift"], 0)
        self.assertEqual(spec["requested_delta_frames"], 34)
        self.assertEqual(spec["effective_added_frames"], 34)
        # m1 at 15 (<39) untouched; m2 at 50 shifted +17 then +17 = 84
        self.assertEqual([m["frame"] for m in doc["timeline"]["markers"]], [15, 84])

    def test_head_plus_head_coalesces_and_shifts_coords_only_by_net_delta(self):
        doc = _base_doc(39)
        ge.apply_extend_clip(doc, box_id="b1", direction="head", delta_frames=17, snap_mode="grid")
        b1 = doc["timeline"]["boxes"][0]
        self.assertEqual(b1["frames"], 56)
        self.assertEqual(b1["patches"][0]["in_frame"], 27)
        self.assertEqual(b1["patches"][0]["out_frame"], 44)
        self.assertEqual(b1["plate_changes"][0]["frame"], 29)
        self.assertEqual(b1["previews"][0]["frame"], 0)  # first-frame preview stays at 0
        self.assertEqual(b1["previews"][1]["frame"], 37)
        self.assertEqual(doc["timeline"]["boxes"][2]["memories"][0]["frame"], 25)

        p2 = ge.apply_extend_clip(doc, box_id="b1", direction="head", delta_frames=17, snap_mode="grid")
        spec = b1["generative_extend"]
        self.assertEqual(b1["frames"], 73)
        self.assertEqual(p2.effective_added_frames, 17)
        self.assertEqual(spec["previous_rendered_frames"], 39)
        self.assertEqual(spec["generated_new_frames"], 34)
        self.assertEqual(spec["head_frame_shift"], 34)
        # Coordinates shifted by +17 then +17 = +34 total (not +51)
        self.assertEqual(b1["patches"][0]["in_frame"], 44)
        self.assertEqual(b1["patches"][0]["out_frame"], 61)
        self.assertEqual(b1["plate_changes"][0]["frame"], 46)
        self.assertEqual(b1["previews"][0]["frame"], 0)
        self.assertEqual(b1["previews"][1]["frame"], 54)
        self.assertEqual(doc["timeline"]["boxes"][2]["memories"][0]["frame"], 42)
        # Markers at 15 and 50 shifted +17 then +17 = 49, 84
        self.assertEqual([m["frame"] for m in doc["timeline"]["markers"]], [49, 84])

    def test_exact_snap_mode_coalescing_head_and_tail(self):
        # Tail exact: 39 + 10 + 10 -> frames=73, trim_out=59, generated_new_frames=34
        doc_t = _base_doc(39)
        ge.apply_extend_clip(doc_t, box_id="b1", direction="tail", delta_frames=10, snap_mode="exact")
        self.assertEqual(doc_t["timeline"]["boxes"][0]["frames"], 56)
        self.assertEqual(doc_t["timeline"]["boxes"][0]["trim_out"], 49)

        p2_t = ge.apply_extend_clip(doc_t, box_id="b1", direction="tail", delta_frames=10, snap_mode="exact")
        b1_t = doc_t["timeline"]["boxes"][0]
        self.assertEqual(b1_t["frames"], 73)
        self.assertEqual(b1_t["trim_out"], 59)
        self.assertEqual(p2_t.effective_added_frames, 10)
        self.assertEqual(b1_t["generative_extend"]["previous_rendered_frames"], 39)
        self.assertEqual(b1_t["generative_extend"]["generated_new_frames"], 34)

        # Head exact: 39 + 10 + 10 -> frames=73, trim_in=14, visible=59, generated_new_frames=34
        doc_h = _base_doc(39)
        ge.apply_extend_clip(doc_h, box_id="b1", direction="head", delta_frames=10, snap_mode="exact")
        self.assertEqual(doc_h["timeline"]["boxes"][0]["frames"], 56)
        self.assertEqual(doc_h["timeline"]["boxes"][0]["trim_in"], 7)

        p2_h = ge.apply_extend_clip(doc_h, box_id="b1", direction="head", delta_frames=10, snap_mode="exact")
        b1_h = doc_h["timeline"]["boxes"][0]
        self.assertEqual(b1_h["frames"], 73)
        self.assertEqual(b1_h["trim_in"], 14)
        self.assertNotIn("trim_out", b1_h)
        self.assertEqual(p2_h.effective_added_frames, 10)
        self.assertEqual(b1_h["generative_extend"]["previous_rendered_frames"], 39)
        self.assertEqual(b1_h["generative_extend"]["generated_new_frames"], 34)
        self.assertEqual(b1_h["generative_extend"]["head_frame_shift"], 34)
        self.assertEqual(b1_h["patches"][0]["in_frame"], 44)

    def test_continuing_clip_tail_coalescing(self):
        doc = _base_doc(39)
        ge.apply_extend_clip(doc, box_id="b2", direction="tail", delta_frames=17, snap_mode="grid")
        ge.apply_extend_clip(doc, box_id="b2", direction="tail", delta_frames=17, snap_mode="grid")
        b2 = doc["timeline"]["boxes"][1]
        self.assertEqual(b2["frames"], 102)
        self.assertEqual(b2["generative_extend"]["previous_rendered_frames"], 68)
        self.assertEqual(b2["generative_extend"]["generated_new_frames"], 34)

    def test_opposite_direction_rejected_and_document_unchanged(self):
        # head then tail
        doc_ht = _base_doc(39)
        ge.apply_extend_clip(doc_ht, box_id="b1", direction="head", delta_frames=17, snap_mode="grid")
        before_ht = copy.deepcopy(doc_ht)
        with self.assertRaisesRegex(ValueError, "pending 'head' generative_extend is unrendered"):
            ge.apply_extend_clip(doc_ht, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
        self.assertEqual(doc_ht, before_ht)

        # tail then head
        doc_th = _base_doc(39)
        ge.apply_extend_clip(doc_th, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
        before_th = copy.deepcopy(doc_th)
        with self.assertRaisesRegex(ValueError, "pending 'tail' generative_extend is unrendered"):
            ge.apply_extend_clip(doc_th, box_id="b1", direction="head", delta_frames=17, snap_mode="grid")
        self.assertEqual(doc_th, before_th)

    def test_conflicting_prompt_seed_and_max_frames_rejected(self):
        doc = _base_doc(39)
        ge.apply_extend_clip(
            doc,
            box_id="b1",
            direction="tail",
            delta_frames=17,
            extend_prompt="camera slowly pans right",
            seed=111,
        )
        before = copy.deepcopy(doc)

        with self.assertRaisesRegex(ValueError, "Conflicting extend_prompt"):
            ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=17, extend_prompt="different prompt")
        self.assertEqual(doc, before)

        with self.assertRaisesRegex(ValueError, "Conflicting seed"):
            ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=17, seed=222)
        self.assertEqual(doc, before)

        with self.assertRaisesRegex(ValueError, "exceeds H3 box limit"):
            ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=340)
        self.assertEqual(doc, before)

        # Omitting prompt & seed preserves existing prompt & seed cleanly
        ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=17)
        spec = doc["timeline"]["boxes"][0]["generative_extend"]
        self.assertEqual(spec["prompt"], "camera slowly pans right")
        self.assertEqual(spec["seed"], 111)
        self.assertEqual(spec["generated_new_frames"], 34)

    def test_pure_handle_reveal_preserves_pending_spec(self):
        doc = _base_doc(39)
        ge.apply_extend_clip(doc, box_id="b1", direction="head", delta_frames=10, snap_mode="exact")
        b1 = doc["timeline"]["boxes"][0]
        self.assertEqual(b1["trim_in"], 7)
        spec_before = copy.deepcopy(b1["generative_extend"])

        # Reveal 5f within trim_in=7 -> needs_generation=False, spec untouched
        p_rev = ge.apply_extend_clip(doc, box_id="b1", direction="head", delta_frames=5, snap_mode="grid")
        self.assertFalse(p_rev.needs_generation)
        self.assertEqual(b1["trim_in"], 2)
        self.assertEqual(b1["generative_extend"], spec_before)

    def test_rendered_extend_done_unblocks_opposite_direction(self):
        doc = _base_doc(39)
        ge.apply_extend_clip(doc, box_id="b1", direction="head", delta_frames=17, snap_mode="grid")
        done_fp = ge.spec_fingerprint(doc["timeline"]["boxes"][0]["generative_extend"])
        self.assertIsNotNone(done_fp)

        # Passing matching rendered_extend_done marks head extend rendered -> tail extend starts fresh from 56f
        p_tail = ge.apply_extend_clip(
            doc,
            box_id="b1",
            direction="tail",
            delta_frames=17,
            snap_mode="grid",
            rendered_extend_done=done_fp,
        )
        b1 = doc["timeline"]["boxes"][0]
        self.assertEqual(b1["frames"], 73)
        self.assertEqual(p_tail.previous_rendered_frames, 56)
        self.assertEqual(p_tail.generated_new_frames, 17)
        self.assertEqual(b1["generative_extend"]["direction"], "tail")
        self.assertEqual(b1["generative_extend"]["previous_rendered_frames"], 56)
        self.assertEqual(b1["generative_extend"]["generated_new_frames"], 17)

    def test_status_payload_includes_generative_extend_done(self):
        with _optional_stubs():
            from h3_continuity import timeline as rules

            tl = rules.parse(json.dumps({"version": 1, "boxes": [{"id": "b1", "frames": 56, "prompt": "Test"}]}))
            segments = [{"index": 1, "stem": "seg_001", "frames": 56, "context_frames": 0, "timeline": {"box": "b1", "generative_extend_done": "abcdef0123456789"}}]
            payload = rules.status_payload("seq1", tl, segments, None, lambda _e: None, None, 2.33, done_indices={0})
            self.assertEqual(payload["boxes"][0]["generative_extend_done"], "abcdef0123456789")

            # Unaligned replaces=True entry belonging to a different box must NOT leak its stamp onto b1.
            foreign_segments = [{"index": 1, "stem": "seg_001", "frames": 56, "context_frames": 0, "timeline": {"box": "other_box", "generative_extend_done": "9999999999999999"}}]
            foreign_payload = rules.status_payload("seq1", tl, foreign_segments, 0, lambda _e: None, None, 0.0, done_indices=set())
            self.assertTrue(foreign_payload["boxes"][0]["replaces"])
            self.assertNotIn("generative_extend_done", foreign_payload["boxes"][0])

    def test_timeline_service_passes_rendered_extend_done(self):
        with _optional_stubs():
            from h3_continuity import nodes
            from h3_continuity.timeline_api.contracts import APIError
            from h3_continuity.timeline_api.service import TimelineAPI

            doc = _base_doc(39)
            ge.apply_extend_clip(doc, box_id="b1", direction="head", delta_frames=17, snap_mode="grid")
            head_fp = ge.spec_fingerprint(doc["timeline"]["boxes"][0]["generative_extend"])
            project = {
                "id": "p1",
                "revision": 2,
                "name": "Proj",
                "sequence": "api_test_seq",
                "timeline": doc["timeline"],
                "settings": doc["settings"],
                "assets": [],
                "consumer": {},
                "semantic_boxes": {},
                "profile": "h3",
                "profile_sha256": "0" * 64,
                "prepared": {"timeline": {}, "settings": {}, "boxes": [], "fingerprint": "f"},
            }

            class FakeRecords:
                def get_project(self, _pid):
                    return copy.deepcopy(project)

                def _check_edit(self, _cur, _rev):
                    pass

            class FakePlanner:
                def __init__(self, ge_done):
                    self.ge_done = ge_done

                def native_status(self, _body):
                    box_entry = {"id": "b1", "status": "done"}
                    if self.ge_done:
                        box_entry["generative_extend_done"] = self.ge_done
                    return {"ok": True, "boxes": [box_entry]}

            # 1. Without matching generative_extend_done -> opposite direction rejected with APIError(400)
            svc_pending = TimelineAPI(FakeRecords(), None, None, planner=FakePlanner(None))
            with self.assertRaises(APIError) as err:
                svc_pending.extend_clip("p1", {"expected_revision": 2, "box_id": "b1", "direction": "tail", "delta_frames": 17})
            self.assertEqual(err.exception.status, 400)
            self.assertIn("pending 'head'", str(err.exception))

            # 2. With matching generative_extend_done -> opposite direction succeeds!
            svc_done = TimelineAPI(FakeRecords(), None, None, planner=FakePlanner(head_fp))
            captured = {}

            def fake_update(_pid, payload):
                captured["payload"] = payload
                return {"id": "p1", "revision": 3, "timeline": payload["timeline"]}

            with mock.patch.object(svc_done, "update_project", side_effect=fake_update):
                res = svc_done.extend_clip("p1", {"expected_revision": 2, "box_id": "b1", "direction": "tail", "delta_frames": 17})
            self.assertEqual(res["extend_plan"]["direction"], "tail")
            self.assertEqual(res["extend_plan"]["previous_rendered_frames"], 56)
            self.assertEqual(captured["payload"]["timeline"]["boxes"][0]["frames"], 73)

            # 3. When planner.native_status succeeds without generative_extend_done, must NOT fall through
            # to a stale manifest entry on disk.
            with tempfile.TemporaryDirectory() as tmp:
                seq_dir = os.path.join(tmp, "api_test_seq")
                os.makedirs(seq_dir, exist_ok=True)
                manifest = {
                    "version": 1,
                    "segments": [
                        {"index": 1, "stem": "seg_001", "created": "2027-01-01T00:00:00Z", "timeline": {"box": "b1", "generative_extend_done": head_fp}},
                    ],
                }
                with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as fh:
                    json.dump(manifest, fh)
                with mock.patch.object(nodes, "sequences_root", return_value=tmp):
                    self.assertIsNone(svc_pending._rendered_extend_done(project, "b1"))

                    # 4. When planner is None, fallback selects newest take by created recency (matching store.align).
                    svc_no_planner = TimelineAPI(FakeRecords(), None, None, planner=None)
                    self.assertEqual(svc_no_planner._rendered_extend_done(project, "b1"), head_fp)

                    # Newer take without generative_extend_done supersedes older take that had it.
                    manifest["segments"].append(
                        {"index": 2, "stem": "seg_002", "created": "2027-01-02T00:00:00Z", "timeline": {"box": "b1"}}
                    )
                    with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as fh:
                        json.dump(manifest, fh)
                    self.assertIsNone(svc_no_planner._rendered_extend_done(project, "b1"))

                    # Even newer take with a fresh fingerprint wins over both older takes.
                    manifest["segments"].append(
                        {"index": 3, "stem": "seg_003", "created": "2027-01-03T00:00:00Z", "timeline": {"box": "b1", "generative_extend_done": "fedcba9876543210"}}
                    )
                    with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as fh:
                        json.dump(manifest, fh)
                    self.assertEqual(svc_no_planner._rendered_extend_done(project, "b1"), "fedcba9876543210")

    def test_agent_projects_read_returns_active_rendered_extend_done(self):
        with _optional_stubs():
            from h3_continuity import nodes
            from h3_continuity.agent_api import projects

            with tempfile.TemporaryDirectory() as tmp:
                seq_dir = os.path.join(tmp, "native_seq")
                os.makedirs(seq_dir, exist_ok=True)
                manifest = {
                    "version": 1,
                    "segments": [
                        {"index": 1, "stem": "seg_001", "created": "2027-01-01T00:00:00Z", "timeline": {"box": "b1", "generative_extend_done": "1111111111111111"}},
                        {"index": 2, "stem": "seg_002", "created": "2027-01-02T00:00:00Z", "timeline": {"box": "b1", "generative_extend_done": "2222222222222222"}},
                        {"index": 3, "stem": "seg_003", "created": "2027-01-01T00:00:00Z", "timeline": {"box": "b2", "generative_extend_done": "3333333333333333"}},
                        {"index": 4, "stem": "seg_004", "created": "2027-01-02T00:00:00Z", "timeline": {"box": "b2"}},
                        {"index": 5, "stem": "seg_005", "created": "2027-01-02T00:00:00Z", "timeline": {"box": "orphan", "generative_extend_done": "4444444444444444"}},
                    ],
                }
                with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as fh:
                    json.dump(manifest, fh)
                line = {"version": 1, "boxes": [{"id": "b1", "frames": 56}, {"id": "b2", "frames": 39}]}
                with mock.patch.object(nodes, "sequences_root", return_value=tmp):
                    done_map = projects._rendered_extend_done_for_sequence("native_seq", line)
                self.assertEqual(done_map, {"b1": "2222222222222222"})

    def test_verify_stitched_extend_length(self):
        # Exact match passes for fresh (ctx=0) and continuing (ctx=39)
        ge.verify_stitched_extend_length(73, 0, 73, direction="tail")
        ge.verify_stitched_extend_length(124, 39, 85, direction="tail")
        ge.verify_stitched_extend_length(73, 0, 73, direction="head")

        # Truncated stitch (56 played instead of 73) raises ValueError
        with self.assertRaisesRegex(ValueError, "produced 56 played frames.*expected target_box_frames=73"):
            ge.verify_stitched_extend_length(56, 0, 73, direction="tail")

        # Continuing clip truncated stitch raises ValueError
        with self.assertRaisesRegex(ValueError, "produced 68 played frames.*expected target_box_frames=85"):
            ge.verify_stitched_extend_length(107, 39, 85, direction="tail")

        # Missing target_box_frames raises ValueError
        with self.assertRaisesRegex(ValueError, "missing valid target_box_frames"):
            ge.verify_stitched_extend_length(56, 0, None, direction="tail")

    def test_batch_plan_falls_back_on_mismatched_prior_length(self):
        with _optional_stubs():
            from h3_continuity import batch_plan, timeline as rules

            # Corrupted spec: box.frames=73, previous_rendered_frames=56, generated_new_frames=17,
            # while prior latent on disk only has 39 played frames!
            tl_bad = {
                "version": 1,
                "boxes": [
                    {
                        "id": "b1",
                        "frames": 73,
                        "seed": 42,
                        "prompt": "Shot 1",
                        "generative_extend": {
                            "direction": "tail",
                            "mode": "tail_continuation",
                            "generated_new_frames": 17,
                            "anchor_context_frames": 39,
                            "run_total_frames": 56,
                            "previous_rendered_frames": 56,
                            "head_frame_shift": 0,
                        },
                    }
                ],
            }
            # Matching spec: box.frames=73, previous_rendered_frames=39, generated_new_frames=34
            tl_ok = copy.deepcopy(tl_bad)
            tl_ok["boxes"][0]["generative_extend"]["previous_rendered_frames"] = 39
            tl_ok["boxes"][0]["generative_extend"]["generated_new_frames"] = 34
            tl_ok["boxes"][0]["generative_extend"]["run_total_frames"] = 73

            with tempfile.TemporaryDirectory() as tmp:
                # Create a dummy latent file so store.has_segment_latents returns True
                with open(os.path.join(tmp, "seg_001.safetensors"), "wb") as fh:
                    fh.write(b"fake")
                manifest = {
                    "version": 1,
                    "segments": [
                        {
                            "index": 1,
                            "stem": "seg_001",
                            "frames": 39,
                            "context_frames": 0,
                            "latent_width": 640,
                            "latent_height": 384,
                            "timeline": {"box": "b1"},
                        }
                    ],
                }
                with open(os.path.join(tmp, "manifest.json"), "w", encoding="utf-8") as fh:
                    json.dump(manifest, fh)

                settings = {"width": 640, "height": 384, "context_frames": 39, "carry_audio": True}

                parsed_bad = rules.parse(json.dumps(tl_bad))
                bp_bad = batch_plan.inspect(tmp, parsed_bad, settings)
                self.assertFalse(bp_bad["box_meta"]["b1"]["generative_extend"]["has_prior_latent"])
                self.assertTrue(bp_bad["box_meta"]["b1"]["generative_extend"]["fallback_full_render"])

                parsed_ok = rules.parse(json.dumps(tl_ok))
                bp_ok = batch_plan.inspect(tmp, parsed_ok, settings)
                self.assertTrue(bp_ok["box_meta"]["b1"]["generative_extend"]["has_prior_latent"])
                self.assertFalse(bp_ok["box_meta"]["b1"]["generative_extend"]["fallback_full_render"])

    def test_batch_plan_accepts_snapped_cut_continuing_head_extend(self):
        with _optional_stubs():
            from h3_continuity import batch_plan, timeline as rules

            # Continuing 17k clip (prior_played=68, context_frames=39, frames=107) flipped to cut=True
            # and head-extended by +17f: apply_extend_clip snaps previous_rendered_frames to
            # expected_base_frames=73 and sets box.frames=90.
            tl = {
                "version": 1,
                "boxes": [
                    {"id": "b1", "frames": 56, "seed": 1, "prompt": "Shot 1"},
                    {
                        "id": "b2",
                        "frames": 90,
                        "cut": True,
                        "trim_out": 85,
                        "seed": 2,
                        "prompt": "Shot 2",
                        "generative_extend": {
                            "direction": "head",
                            "mode": "head_precursor",
                            "generated_new_frames": 17,
                            "anchor_context_frames": 39,
                            "run_total_frames": 56,
                            "previous_rendered_frames": 73,
                            "head_frame_shift": 17,
                        },
                    },
                ],
            }

            with tempfile.TemporaryDirectory() as tmp:
                for stem in ("seg_001", "seg_002"):
                    with open(os.path.join(tmp, f"{stem}.safetensors"), "wb") as fh:
                        fh.write(b"fake")
                manifest = {
                    "version": 1,
                    "segments": [
                        {
                            "index": 1,
                            "stem": "seg_001",
                            "frames": 56,
                            "context_frames": 0,
                            "latent_width": 640,
                            "latent_height": 384,
                            "timeline": {"box": "b1"},
                        },
                        {
                            "index": 2,
                            "stem": "seg_002",
                            "frames": 107,
                            "context_frames": 39,
                            "latent_width": 640,
                            "latent_height": 384,
                            "timeline": {"box": "b2"},
                        },
                    ],
                }
                with open(os.path.join(tmp, "manifest.json"), "w", encoding="utf-8") as fh:
                    json.dump(manifest, fh)

                settings = {"width": 640, "height": 384, "context_frames": 39, "carry_audio": True}
                parsed = rules.parse(json.dumps(tl))
                bp = batch_plan.inspect(tmp, parsed, settings)
                self.assertTrue(bp["box_meta"]["b2"]["generative_extend"]["has_prior_latent"])
                self.assertFalse(bp["box_meta"]["b2"]["generative_extend"]["fallback_full_render"])

    def test_save_segment_refuses_truncated_stitch_and_never_stamps_done(self):
        with _optional_stubs():
            from h3_continuity import latents, nodes, store

            with tempfile.TemporaryDirectory() as tmp:
                seq_dir = os.path.join(tmp, "seq_trunc")
                os.makedirs(seq_dir, exist_ok=True)
                manifest_path = os.path.join(seq_dir, "manifest.json")
                orig_manifest = {
                    "version": 1,
                    "segments": [
                        {
                            "index": 1,
                            "stem": "seg_001",
                            "frames": 39,
                            "context_frames": 0,
                            "timeline": {"box": "b1"},
                        }
                    ],
                }
                with open(manifest_path, "w", encoding="utf-8") as fh:
                    json.dump(orig_manifest, fh)

                seg = nodes.SegmentPlan(
                    sequence=nodes.SequenceRef(name="seq_trunc", folder=seq_dir, index=1, video=None, audio=None, base=None),
                    context_frames=39,
                    carried_ticks=65,
                    frames=56,
                    latent_size=(12, 20),
                    carried_video=None,
                    carried_audio=None,
                )
                seg.timeline = {
                    "box": "b1",
                    "generative_extend_done": "deadbeef12345678",
                    "generative_extend_stitch": {
                        "direction": "tail",
                        "anchor_context_frames": 39,
                        "generated_new_frames": 17,
                        "base_stem": "seg_001",
                        "base_context_frames": 0,
                        "base_frames": 39,
                        "base_played": 39,
                        "base_carried_audio": False,
                        "target_box_frames": 73,
                    },
                }

                class _FakeTensor:
                    def __init__(self, shape):
                        self.shape = shape

                    def __getitem__(self, _item):
                        return self

                fake_video = _FakeTensor((1, 24, 17, 12, 20))
                fake_audio = _FakeTensor((1, 16, 1, 93))

                with (
                    mock.patch.object(nodes, "sequences_root", return_value=tmp),
                    mock.patch.object(latents, "split_h3_latent", return_value=(fake_video, fake_audio)),
                    mock.patch.object(store, "load_segment_latents", return_value=(fake_video, fake_audio)),
                    mock.patch.object(
                        ge,
                        "stitch_extended_latents",
                        return_value={
                            "video": fake_video,
                            "audio": fake_audio,
                            "stitched_frames": 56,
                            "added_frames": 17,
                            "anchor_max_diff": 0.0,
                        },
                    ),
                ):
                    with self.assertRaisesRegex(ValueError, "produced 56 played frames.*expected target_box_frames=73"):
                        nodes.H3C_SaveSegment.execute(seg, {"samples": fake_video}, 24.0, False, 16)

                # Manifest on disk must remain untouched with no generative_extend_done stamped!
                with open(manifest_path, "r", encoding="utf-8") as fh:
                    after_manifest = json.load(fh)
                self.assertEqual(after_manifest, orig_manifest)
                self.assertNotIn("generative_extend_done", after_manifest["segments"][0]["timeline"])

    def test_coalescing_preserves_retimed_ripple_and_nested_head_shifts(self):
        # (a) Retimed tail+tail coalescing (speed=2.0):
        # 56f -> 28 visible; +17f -> 73f (37 visible, +9); +17f -> 90f (45 visible, +8)
        doc_tail = {
            "settings": {"context_frames": 22},
            "timeline": {
                "version": 1,
                "requires": ["timeline-tracks-1", "clip-edits-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                "markers": [{"id": "m_cut", "frame": 28, "label": "Cut"}],
                "boxes": [
                    {"id": "b1", "track": "v1", "start": 0, "frames": 56, "speed": 2.0, "cut": True, "prompt": "Fast"},
                    {"id": "b2", "track": "v1", "start": 28, "frames": 56, "cut": True, "prompt": "Next"},
                ],
            },
        }
        p1 = ge.apply_extend_clip(doc_tail, box_id="b1", direction="tail", delta_frames=17, ripple=True)
        self.assertEqual((p1.visible_frames_before, p1.visible_frames_after), (28, 37))
        self.assertEqual(doc_tail["timeline"]["boxes"][1]["start"], 37)
        self.assertEqual(doc_tail["timeline"]["markers"][0]["frame"], 37)

        p2 = ge.apply_extend_clip(doc_tail, box_id="b1", direction="tail", delta_frames=17, ripple=True)
        self.assertEqual((p2.visible_frames_before, p2.visible_frames_after), (37, 45))
        b1_t = doc_tail["timeline"]["boxes"][0]
        self.assertEqual(b1_t["frames"], 90)
        self.assertEqual(b1_t["generative_extend"]["previous_rendered_frames"], 56)
        self.assertEqual(b1_t["generative_extend"]["generated_new_frames"], 34)
        self.assertEqual(b1_t["generative_extend"]["effective_added_frames"], 34)
        self.assertEqual(doc_tail["timeline"]["boxes"][1]["start"], 45)
        self.assertEqual(doc_tail["timeline"]["markers"][0]["frame"], 45)

        # (b) Head+head coalescing shifts nested coords only by net +17 on each call (+34 total)
        doc_head = {
            "settings": {"context_frames": 22},
            "timeline": {
                "version": 1,
                "requires": ["clip-edits-1", "video-layers-1"],
                "bible": {"entities": [{"id": "hero", "pins": [{"box": "b1", "frame": 6}]}]},
                "boxes": [
                    {
                        "id": "b1",
                        "frames": 39,
                        "cut": True,
                        "prompt": "Hero",
                        "layers": [{"id": "l1", "previews": [{"frame": 0, "target": {"kind": "first"}}, {"frame": 9}]}],
                        "switch": {"cuts": [{"at": 15, "to": "l1"}]},
                        "patches": [
                            {
                                "id": "p1",
                                "in_frame": 5,
                                "out_frame": 25,
                                "keyframe_guides": [{"frame": 10}],
                                "spatial_mask": {"keyframes": [{"frame": 12}]},
                                "visual_boxes": [{"id": 1, "keyframes": [{"frame": 14}]}],
                            }
                        ],
                    }
                ],
            },
        }
        ge.apply_extend_clip(doc_head, box_id="b1", direction="head", delta_frames=17)
        ge.apply_extend_clip(doc_head, box_id="b1", direction="head", delta_frames=17)
        b1_h = doc_head["timeline"]["boxes"][0]
        self.assertEqual(b1_h["frames"], 73)
        self.assertEqual(b1_h["generative_extend"]["head_frame_shift"], 34)
        patch = b1_h["patches"][0]
        self.assertEqual((patch["in_frame"], patch["out_frame"]), (39, 59))
        self.assertEqual(patch["keyframe_guides"][0]["frame"], 44)
        self.assertEqual(patch["spatial_mask"]["keyframes"][0]["frame"], 46)
        self.assertEqual(patch["visual_boxes"][0]["keyframes"][0]["frame"], 48)
        self.assertEqual(b1_h["switch"]["cuts"][0]["at"], 49)
        self.assertEqual([p["frame"] for p in b1_h["layers"][0]["previews"]], [0, 43])
        self.assertEqual(doc_head["timeline"]["bible"]["entities"][0]["pins"][0]["frame"], 40)


if __name__ == "__main__":
    unittest.main()
