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


@contextlib.contextmanager
def _timeline_execute_stubs():
    """Scope fallback stubs for comfy_extras.nodes_video and h3_continuity.protection cleanly."""
    with _optional_stubs():
        extra_stubs = {}
        had_prot_attr = hasattr(h3_continuity, "protection")
        try:
            __import__("comfy_extras.nodes_video")
        except Exception:
            nv_stub = types.ModuleType("comfy_extras.nodes_video")
            nv_stub.LoadVideo = object  # type: ignore[attr-defined]
            nv_stub.GetVideoComponents = object  # type: ignore[attr-defined]
            extra_stubs["comfy_extras.nodes_video"] = nv_stub
        try:
            __import__("h3_continuity.protection")
        except Exception:
            prot_stub = types.ModuleType("h3_continuity.protection")
            prot_stub.source_info = lambda *_a, **_kw: None  # type: ignore[attr-defined]
            prot_stub.generative_extend_source_info = lambda *_a, **_kw: None  # type: ignore[attr-defined]
            extra_stubs["h3_continuity.protection"] = prot_stub
        if not extra_stubs:
            yield
            return
        with mock.patch.dict(sys.modules, extra_stubs):
            try:
                yield
            finally:
                if "h3_continuity.protection" in extra_stubs and not had_prot_attr:
                    try:
                        delattr(h3_continuity, "protection")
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


class TailExtendFollowerConsentClosureTest(unittest.TestCase):
    """Verify preflight consent, batch closure, execution guards, and save archival for tail extensions."""

    @staticmethod
    def _fake_handle(video_tokens: int, audio_ticks: int, h_tok: int = 4, w_tok: int = 4):
        class _Slice:
            def __init__(self, shape):
                self._shape = shape

            def get_shape(self):
                return list(self._shape)

        class _Handle:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def get_slice(self, name):
                if name == "video":
                    return _Slice((1, 24, video_tokens, h_tok, w_tok))
                if name == "audio":
                    return _Slice((1, 32, 2, audio_ticks))
                raise KeyError(name)

        return _Handle()

    def _make_sequence(self, tmp: str, boxes: list[dict], *, bridges_list=None, replacements_list=None, done_fp=None):
        seq_dir = os.path.join(tmp, "seq_tail_guard")
        os.makedirs(seq_dir, exist_ok=True)
        segments = []
        for idx, b in enumerate(boxes, 1):
            carried = 0 if (idx == 1 or b.get("cut")) else 39
            base_played = int(b.get("_saved_played", b["frames"]))
            total_frames = base_played + carried
            stem = f"seg_{idx:04d}"
            with open(os.path.join(seq_dir, stem + ".safetensors"), "wb") as fh:
                fh.write(b"fake-safetensors")
            tl_meta = {"box": b["id"]}
            if idx == 1 and done_fp is not None:
                tl_meta["generative_extend_done"] = done_fp
            segments.append({
                "index": idx,
                "stem": stem,
                "frames": total_frames,
                "context_frames": carried,
                "latent_width": 64,
                "latent_height": 64,
                "carried_audio": True,
                "created": f"2026-12-30T10:0{idx}:00",
                "timeline": tl_meta,
            })
        manifest = {
            "version": 1,
            "name": "seq_tail_guard",
            "segments": segments,
            "bridges": list(bridges_list or []),
            "replacements": list(replacements_list or []),
            "takes": [],
        }
        for br in manifest["bridges"]:
            with open(os.path.join(seq_dir, br["stem"] + ".safetensors"), "wb") as fh:
                fh.write(b"fake-bridge")
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh)
        return seq_dir, manifest

    def test_regeneration_inspect_detects_pending_tail_extend_and_transitive_dependents(self):
        with _optional_stubs():
            from h3_continuity import regeneration, store, timeline as rules, timing

            doc = {
                "settings": {"context_frames": 39, "carry_audio": True},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 56, "seed": 1, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 68, "seed": 2, "cut": False, "prompt": "Clip 2"},
                        {"id": "b3", "frames": 68, "seed": 3, "cut": False, "prompt": "Clip 3"},
                        {"id": "b_cut", "frames": 56, "seed": 4, "cut": True, "prompt": "Cut clip"},
                        {
                            "id": "b_mem",
                            "frames": 56,
                            "seed": 5,
                            "cut": True,
                            "memory": "selected",
                            "memories": [{"box": "b1", "frame": 0, "label": "hero"}],
                            "prompt": "Memory clip",
                        },
                    ],
                },
            }
            ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
            known = dict(
                width=64, height=64, context_frames=39, carry_audio=True,
                ref_image_size="match", audio_context_frames=0,
            )
            with tempfile.TemporaryDirectory() as tmp:
                saved_boxes = [dict(b, _saved_played=(56 if b["id"] == "b1" else b["frames"])) for b in doc["timeline"]["boxes"]]
                seq_dir, _ = self._make_sequence(
                    tmp,
                    saved_boxes,
                    bridges_list=[{"box": "b2", "stem": "bridge_0002"}],
                    replacements_list=[{"box": "b3", "stem": "replace_0003"}],
                )
                parsed = rules.parse(json.dumps(doc["timeline"]))
                with mock.patch.object(
                    store,
                    "_open_segment",
                    side_effect=lambda _f, entry: self._fake_handle(
                        timing.tokens_for_frames(entry["frames"]),
                        timing.ticks_for_frames(entry["frames"]),
                    ),
                ):
                    result = regeneration.inspect(seq_dir, parsed, known, "b1")
                    self.assertTrue(result["needs_rebuild"])
                    self.assertTrue(result["reason"])
                    self.assertIn("tail", result["reason"].lower())
                    self.assertIn("Clip 2", result["reason"])
                    self.assertEqual([item["id"] for item in result["affected"]], ["b2", "b3", "b_mem"])
                    self.assertEqual([item["id"] for item in result["bridges"]], ["b2"])
                    self.assertEqual([item["id"] for item in result["replacements"]], ["b3"])
                    self.assertIsInstance(result["receipt"], dict)
                    self.assertEqual(result["receipt"]["box"], "b1")
                    validated = regeneration.validate(seq_dir, parsed, known, "b1", result["receipt"])
                    self.assertEqual(validated, result)

    def test_regeneration_inspect_ignores_completed_tail_extend_and_pending_head_extend(self):
        with _optional_stubs():
            from h3_continuity import regeneration, store, timeline as rules, timing

            known = dict(
                width=64, height=64, context_frames=39, carry_audio=True,
                ref_image_size="match", audio_context_frames=0,
            )

            # (a) Completed tail extension -> needs_rebuild=False
            doc_done = {
                "settings": {"context_frames": 39, "carry_audio": True},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 56, "seed": 1, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 68, "seed": 2, "cut": False, "prompt": "Clip 2"},
                    ],
                },
            }
            ge.apply_extend_clip(doc_done, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
            tail_fp = ge.spec_fingerprint(doc_done["timeline"]["boxes"][0]["generative_extend"])
            with tempfile.TemporaryDirectory() as tmp:
                seq_dir, _ = self._make_sequence(tmp, doc_done["timeline"]["boxes"], done_fp=tail_fp)
                parsed = rules.parse(json.dumps(doc_done["timeline"]))
                with mock.patch.object(
                    store,
                    "_open_segment",
                    side_effect=lambda _f, entry: self._fake_handle(
                        timing.tokens_for_frames(entry["frames"]),
                        timing.ticks_for_frames(entry["frames"]),
                    ),
                ):
                    result = regeneration.inspect(seq_dir, parsed, known, "b1")
                    self.assertFalse(result["needs_rebuild"])
                    self.assertEqual(result["reason"], "")
                    self.assertEqual(result["affected"], [])
                    self.assertIsNone(result["receipt"])

            # (b) Pending head pre-extension -> needs_rebuild=False
            doc_head = {
                "settings": {"context_frames": 39, "carry_audio": True},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 56, "seed": 1, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 68, "seed": 2, "cut": False, "prompt": "Clip 2"},
                    ],
                },
            }
            ge.apply_extend_clip(doc_head, box_id="b1", direction="head", delta_frames=17, snap_mode="grid")
            with tempfile.TemporaryDirectory() as tmp:
                saved_boxes = [dict(b, _saved_played=(56 if b["id"] == "b1" else b["frames"])) for b in doc_head["timeline"]["boxes"]]
                seq_dir, _ = self._make_sequence(tmp, saved_boxes)
                parsed = rules.parse(json.dumps(doc_head["timeline"]))
                with mock.patch.object(
                    store,
                    "_open_segment",
                    side_effect=lambda _f, entry: self._fake_handle(
                        timing.tokens_for_frames(entry["frames"]),
                        timing.ticks_for_frames(entry["frames"]),
                    ),
                ):
                    result = regeneration.inspect(seq_dir, parsed, known, "b1")
                    self.assertFalse(result["needs_rebuild"])
                    self.assertEqual(result["reason"], "")
                    self.assertEqual(result["affected"], [])
                    self.assertIsNone(result["receipt"])

    def test_batch_plan_marks_pending_tail_extend_incompatible_and_locks_follower_with_unfreeze_ending(self):
        with _optional_stubs():
            from h3_continuity import batch_plan, store, timeline as rules, timeline_node, timing

            doc = {
                "settings": {"context_frames": 39, "carry_audio": True},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 56, "seed": 1, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 68, "seed": 2, "cut": False, "prompt": "Clip 2"},
                        {"id": "b3", "frames": 56, "seed": 3, "cut": True, "prompt": "Clip 3"},
                    ],
                },
            }
            ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
            known = dict(
                width=64, height=64, context_frames=39, carry_audio=True,
                ref_image_size="match", audio_context_frames=0,
            )

            with tempfile.TemporaryDirectory() as tmp:
                saved_boxes = [dict(b, _saved_played=(56 if b["id"] == "b1" else b["frames"])) for b in doc["timeline"]["boxes"]]
                seq_dir, _ = self._make_sequence(tmp, saved_boxes)
                parsed = rules.parse(json.dumps(doc["timeline"]))

                def _fake_status_test(*_args, **_kwargs):
                    return (lambda idx, _entry: idx != 0), {0: "Generative tail extend (+17f) is pending."}

                with (
                    mock.patch.object(timeline_node, "status_test", side_effect=_fake_status_test),
                    mock.patch.object(
                        store,
                        "_open_segment",
                        side_effect=lambda _f, entry: self._fake_handle(
                            timing.tokens_for_frames(entry["frames"]),
                            timing.ticks_for_frames(entry["frames"]),
                        ),
                    ),
                ):
                    plan = batch_plan.inspect(seq_dir, parsed, known, selected_outdated=["box:b1"])
                    b1_meta = plan["box_meta"]["b1"]
                    self.assertEqual(b1_meta["status"], "outdated")
                    self.assertTrue(b1_meta["incompatible_rebuild"])
                    self.assertEqual(b1_meta["required_continuations"], ["b2"])
                    self.assertIn("tail", b1_meta["incompatible_reason"].lower())
                    self.assertIn("b2", plan["locked_required"])
                    step_ids = [s["id"] for s in plan["steps"] if s["kind"] == "box"]
                    self.assertEqual(step_ids, ["b1", "b2"])
                    b1_step = next(s for s in plan["steps"] if s["id"] == "b1")
                    self.assertTrue(b1_step["unfreeze_ending"])

                    # Unresolved settings still lock follower for pending tail extend
                    plan_unresolved = batch_plan.inspect(
                        seq_dir, parsed, {**known, "width": None}, selected_outdated=["box:b1"]
                    )
                    self.assertTrue(plan_unresolved["box_meta"]["b1"]["incompatible_rebuild"])
                    self.assertFalse(plan_unresolved["box_meta"]["b1"]["deferred"])
                    self.assertEqual(plan_unresolved["box_meta"]["b1"]["required_continuations"], ["b2"])
                    self.assertEqual([s["id"] for s in plan_unresolved["steps"] if s["kind"] == "box"], ["b1", "b2"])
                    self.assertTrue(plan_unresolved["steps"][0]["unfreeze_ending"])

            # Pending head pre-extension must NOT mark incompatible_rebuild or lock follower
            doc_head = {
                "settings": {"context_frames": 39, "carry_audio": True},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 56, "seed": 1, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 68, "seed": 2, "cut": False, "prompt": "Clip 2"},
                    ],
                },
            }
            ge.apply_extend_clip(doc_head, box_id="b1", direction="head", delta_frames=17, snap_mode="grid")
            with tempfile.TemporaryDirectory() as tmp:
                saved_boxes = [dict(b, _saved_played=(56 if b["id"] == "b1" else b["frames"])) for b in doc_head["timeline"]["boxes"]]
                seq_dir, _ = self._make_sequence(tmp, saved_boxes)
                parsed = rules.parse(json.dumps(doc_head["timeline"]))

                def _fake_status_test_head(*_args, **_kwargs):
                    return (lambda idx, _entry: idx != 0), {0: "Generative head extend (+17f) is pending."}

                with (
                    mock.patch.object(timeline_node, "status_test", side_effect=_fake_status_test_head),
                    mock.patch.object(
                        store,
                        "_open_segment",
                        side_effect=lambda _f, entry: self._fake_handle(
                            timing.tokens_for_frames(entry["frames"]),
                            timing.ticks_for_frames(entry["frames"]),
                        ),
                    ),
                ):
                    plan_head = batch_plan.inspect(seq_dir, parsed, known, selected_outdated=["box:b1"])
                    self.assertFalse(plan_head["box_meta"]["b1"]["incompatible_rebuild"])
                    self.assertEqual(plan_head["box_meta"]["b1"]["required_continuations"], [])
                    self.assertEqual([s["id"] for s in plan_head["steps"] if s["kind"] == "box"], ["b1"])
                    self.assertFalse(plan_head["steps"][0]["unfreeze_ending"])

    def test_timeline_execute_blocks_unconsented_tail_extend_and_allows_scheduled_or_consented(self):
        with _timeline_execute_stubs():
            from h3_continuity import (
                conditioning,
                latents,
                nodes,
                protection,
                reference_replacements,
                regeneration,
                scene_lora,
                store,
                timeline as rules,
                timeline_node,
                timing,
            )

            class _FakeTensor:
                def __init__(self, shape):
                    self.shape = shape

                def __getitem__(self, _item):
                    return self

            doc = {
                "settings": {"context_frames": 39, "carry_audio": True},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 56, "seed": 1, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 68, "seed": 2, "cut": False, "prompt": "Clip 2"},
                    ],
                },
            }
            ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
            known = dict(
                width=64, height=64, context_frames=39, carry_audio=True,
                ref_image_size="match", audio_context_frames=0,
            )

            with tempfile.TemporaryDirectory() as tmp:
                saved_boxes = [dict(b, _saved_played=(56 if b["id"] == "b1" else b["frames"])) for b in doc["timeline"]["boxes"]]
                seq_dir, _ = self._make_sequence(tmp, saved_boxes)
                seq_name = os.path.basename(seq_dir)
                parsed = rules.parse(json.dumps(doc["timeline"]))

                fake_video = _FakeTensor((1, 24, timing.tokens_for_frames(56), 4, 4))
                fake_audio = _FakeTensor((1, 32, 2, timing.ticks_for_frames(56)))

                with (
                    mock.patch.object(nodes, "sequences_root", return_value=tmp),
                    mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None),
                    mock.patch.object(reference_replacements, "media", side_effect=lambda _p, imgs, auds, _l: (imgs, auds)),
                    mock.patch.object(
                        store,
                        "_open_segment",
                        side_effect=lambda _f, entry: self._fake_handle(
                            timing.tokens_for_frames(entry["frames"]),
                            timing.ticks_for_frames(entry["frames"]),
                        ),
                    ),
                    mock.patch.object(conditioning, "encode", return_value=([], {})) as mock_encode,
                    mock.patch.object(latents, "build_ending") as mock_build_ending,
                ):
                    # 1) Explicit render_box=1 without consent or unfreeze_ending -> raises ValueError before rendering
                    with self.assertRaisesRegex(ValueError, "tail.*Clip 2"):
                        timeline_node.H3C_Timeline.execute(
                            clip=object(), vae=object(), name=seq_name, width=64, height=64,
                            timeline=json.dumps({**doc["timeline"], "render_box": 1}),
                        )
                    mock_encode.assert_not_called()

                    # 2) Auto-selected render_box=None without scheduled job -> raises ValueError before rendering
                    with self.assertRaisesRegex(ValueError, "tail.*Clip 2"):
                        timeline_node.H3C_Timeline.execute(
                            clip=object(), vae=object(), name=seq_name, width=64, height=64,
                            timeline=json.dumps(doc["timeline"]),
                        )
                    mock_encode.assert_not_called()

                    # 3) Explicit render_box=1 with unfreeze_ending=True -> allowed for batch rebuild
                    ext_payload = {
                        "samples": fake_video,
                        "noise_mask": fake_video,
                        "anchor_context_frames": 39,
                        "generated_new_frames": 17,
                        "run_total_frames": 56,
                        "carried_video": fake_video,
                        "carried_audio": fake_audio,
                        "carried_ticks": timing.ticks_for_frames(39),
                        "positive": [],
                    }
                    with (
                        mock.patch.object(store, "load_segment_latents", return_value=(fake_video, fake_audio)),
                        mock.patch.object(ge, "build_tail_extension_latent", return_value=ext_payload),
                        mock.patch.object(timeline_node, "_status", return_value={}),
                        mock.patch.object(nodes, "apply_clip_loras_to_clip", side_effect=lambda c, _l: c),
                        mock.patch.object(protection, "source_info", return_value=None),
                        mock.patch.object(protection, "generative_extend_source_info", return_value=None),
                        mock.patch.object(scene_lora, "source_info", return_value=None),
                        mock.patch.object(nodes.io, "NodeOutput", side_effect=lambda *args, **_kw: args),
                        mock.patch.object(nodes.ui, "PreviewText", side_effect=lambda txt: txt, create=True),
                    ):
                        out_batch = timeline_node.H3C_Timeline.execute(
                            clip=object(), vae=object(), name=seq_name, width=64, height=64,
                            timeline=json.dumps({**doc["timeline"], "render_box": 1, "unfreeze_ending": True}),
                        )
                        seg_batch = out_batch[3]
                        self.assertIsNone(seg_batch.regeneration)
                        self.assertIsNone(seg_batch.ending_video)
                        mock_build_ending.assert_not_called()

                        # 4) Explicit render_box=1 with valid consent receipt -> attaches segment.regeneration
                        preflight = regeneration.inspect(seq_dir, parsed, known, "b1")
                        self.assertTrue(preflight["needs_rebuild"])
                        out_consent = timeline_node.H3C_Timeline.execute(
                            clip=object(), vae=object(), name=seq_name, width=64, height=64,
                            timeline=json.dumps({
                                **doc["timeline"],
                                "render_box": 1,
                                "rebuild_continuity": preflight["receipt"],
                            }),
                        )
                        seg_consent = out_consent[3]
                        self.assertIsNotNone(seg_consent.regeneration)
                        self.assertEqual(seg_consent.regeneration["receipt"], preflight["receipt"])

    def test_save_segment_with_tail_extend_consent_archives_follower_and_leaves_no_stale_continuation(self):
        with _optional_stubs():
            from h3_continuity import box_checks, latents, nodes, regeneration, store, timeline as rules, timing

            class _FakeTensor:
                def __init__(self, shape):
                    self.shape = shape

                def __getitem__(self, _item):
                    return self

            doc = {
                "settings": {"context_frames": 39, "carry_audio": True},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 56, "seed": 1, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 68, "seed": 2, "cut": False, "prompt": "Clip 2"},
                        {"id": "b_cut", "frames": 56, "seed": 3, "cut": True, "prompt": "Independent"},
                    ],
                },
            }
            ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
            tail_fp = ge.spec_fingerprint(doc["timeline"]["boxes"][0]["generative_extend"])
            known = dict(
                width=64, height=64, context_frames=39, carry_audio=True,
                ref_image_size="match", audio_context_frames=0,
            )

            with tempfile.TemporaryDirectory() as tmp:
                saved_boxes = [dict(b, _saved_played=(56 if b["id"] == "b1" else b["frames"])) for b in doc["timeline"]["boxes"]]
                seq_dir, _ = self._make_sequence(
                    tmp,
                    saved_boxes,
                    bridges_list=[{"box": "b2", "stem": "bridge_0002"}],
                )
                seq_name = os.path.basename(seq_dir)
                parsed = rules.parse(json.dumps(doc["timeline"]))

                with mock.patch.object(
                    store,
                    "_open_segment",
                    side_effect=lambda _f, entry: self._fake_handle(
                        timing.tokens_for_frames(entry["frames"]),
                        timing.ticks_for_frames(entry["frames"]),
                    ),
                ):
                    preflight = regeneration.inspect(seq_dir, parsed, known, "b1")
                    self.assertTrue(preflight["needs_rebuild"])
                    self.assertEqual([item["id"] for item in preflight["affected"]], ["b2"])
                    self.assertEqual([item["id"] for item in preflight["bridges"]], ["b2"])

                    seq_ref = nodes.SequenceRef(seq_name, seq_dir, 1, None, None, None)
                    seg = nodes.SegmentPlan(
                        sequence=seq_ref,
                        context_frames=39,
                        carried_ticks=0,
                        frames=56,
                        latent_size=(4, 4),
                        carried_video=None,
                        carried_audio=None,
                        preserve_following=True,
                        regeneration={
                            "timeline": copy.deepcopy(doc["timeline"]),
                            "settings": known,
                            "box": "b1",
                            "receipt": preflight["receipt"],
                        },
                        timeline={
                            "box": "b1",
                            "generative_extend_done": tail_fp,
                            "generative_extend_stitch": {
                                "direction": "tail",
                                "anchor_context_frames": 39,
                                "generated_new_frames": 17,
                                "base_stem": "seg_0001",
                                "base_context_frames": 0,
                                "base_frames": 56,
                                "base_played": 56,
                                "base_carried_audio": False,
                                "target_box_frames": 73,
                            },
                        },
                        box_order=["b1", "b2", "b_cut"],
                    )
                    run_video = _FakeTensor((1, 24, timing.tokens_for_frames(56), 4, 4))
                    run_audio = _FakeTensor((1, 32, 2, timing.ticks_for_frames(56)))
                    stitched_video = _FakeTensor((1, 24, timing.tokens_for_frames(73), 4, 4))
                    stitched_audio = _FakeTensor((1, 32, 2, timing.ticks_for_frames(73)))

                    def _fake_save_segment(folder, entry, _v, _a, _w):
                        with open(os.path.join(folder, entry["stem"] + ".safetensors"), "wb") as fh:
                            fh.write(b"stitched-tail")

                    with (
                        mock.patch.object(nodes, "sequences_root", return_value=tmp),
                        mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None),
                        mock.patch.object(latents, "split_h3_latent", return_value=(run_video, run_audio)),
                        mock.patch.object(latents, "carried_difference", return_value=0.0),
                        mock.patch.object(latents, "pixel_size", return_value=(64, 64)),
                        mock.patch.object(store, "load_segment_latents", return_value=(run_video, run_audio)),
                        mock.patch.object(store, "load_waveform", return_value=None),
                        mock.patch.object(store, "save_segment", side_effect=_fake_save_segment),
                        mock.patch.object(
                            ge,
                            "stitch_extended_latents",
                            return_value={
                                "video": stitched_video,
                                "audio": stitched_audio,
                                "stitched_frames": 73,
                                "added_frames": 17,
                                "anchor_max_diff": 0.0,
                            },
                        ),
                        mock.patch.object(nodes, "_notify", return_value=None),
                        mock.patch.object(nodes.io, "NodeOutput", side_effect=lambda *args, **_kw: args),
                        mock.patch.object(nodes.ui, "PreviewText", side_effect=lambda txt: txt, create=True),
                    ):
                        nodes.H3C_SaveSegment.execute(seg, {"samples": run_video}, 24.0, False, 16)

                    saved_manifest = store.load_manifest(seq_dir)
                    # b1 updated, b2 archived to takes/, b_cut preserved, bridge on b2 archived
                    self.assertEqual([store.box_of(e) for e in saved_manifest["segments"]], ["b1", "b_cut"])
                    self.assertEqual(saved_manifest["segments"][0]["timeline"]["generative_extend_done"], tail_fp)
                    self.assertEqual(saved_manifest["bridges"], [])
                    archived_indices = [t["index"] for t in saved_manifest["takes"] if "index" in t]
                    archived_bridges = [t["bridge"] for t in saved_manifest["takes"] if "bridge" in t]
                    self.assertEqual(archived_indices, [1, 2])
                    self.assertEqual(archived_bridges, ["b2"])

                    # Zero stale_continuation warnings on the saved manifest
                    entries_by_index = {e["index"]: e for e in saved_manifest["segments"]}
                    for idx, box in enumerate(parsed.boxes):
                        entry = entries_by_index.get(idx + 1)
                        if entry is None:
                            continue
                        self.assertIsNone(
                            box_checks.stale_continuation_problem(seq_dir, parsed, idx, entry, entries_by_index)
                        )

    def test_disabled_non_required_follower_does_not_deadlock_tail_extend(self):
        with _timeline_execute_stubs():
            from h3_continuity import (
                batch_plan,
                conditioning,
                latents,
                nodes,
                protection,
                reference_replacements,
                regeneration,
                scene_lora,
                store,
                timeline as rules,
                timeline_node,
                timing,
            )

            class _FakeTensor:
                def __init__(self, shape):
                    self.shape = shape

                def __getitem__(self, _item):
                    return self

            doc = {
                "settings": {"context_frames": 39, "carry_audio": True},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 56, "seed": 1, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 68, "seed": 2, "cut": False, "disabled": True, "prompt": "Disabled"},
                    ],
                },
            }
            ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
            known = dict(
                width=64, height=64, context_frames=39, carry_audio=True,
                ref_image_size="match", audio_context_frames=0,
            )
            with tempfile.TemporaryDirectory() as tmp:
                saved_boxes = [dict(b, _saved_played=(56 if b["id"] == "b1" else b["frames"])) for b in doc["timeline"]["boxes"]]
                seq_dir, _ = self._make_sequence(tmp, saved_boxes)
                seq_name = os.path.basename(seq_dir)
                parsed = rules.parse(json.dumps(doc["timeline"]))

                fake_video = _FakeTensor((1, 24, timing.tokens_for_frames(56), 4, 4))
                fake_audio = _FakeTensor((1, 32, 2, timing.ticks_for_frames(56)))
                ext_payload = {
                    "samples": fake_video,
                    "noise_mask": fake_video,
                    "anchor_context_frames": 39,
                    "generated_new_frames": 17,
                    "run_total_frames": 56,
                    "carried_video": fake_video,
                    "carried_audio": fake_audio,
                    "carried_ticks": timing.ticks_for_frames(39),
                    "positive": [],
                }

                def _fake_status_test(*_args, **_kwargs):
                    return (lambda idx, _entry: idx != 0), {0: "Generative tail extend (+17f) is pending."}

                with (
                    mock.patch.object(nodes, "sequences_root", return_value=tmp),
                    mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None),
                    mock.patch.object(reference_replacements, "media", side_effect=lambda _p, imgs, auds, _l: (imgs, auds)),
                    mock.patch.object(
                        store,
                        "_open_segment",
                        side_effect=lambda _f, entry: self._fake_handle(
                            timing.tokens_for_frames(entry["frames"]),
                            timing.ticks_for_frames(entry["frames"]),
                        ),
                    ),
                    mock.patch.object(store, "load_segment_latents", return_value=(fake_video, fake_audio)),
                    mock.patch.object(ge, "build_tail_extension_latent", return_value=ext_payload),
                    mock.patch.object(conditioning, "encode", return_value=([], {})),
                    mock.patch.object(latents, "build_ending") as mock_build_ending,
                    mock.patch.object(timeline_node, "_status", return_value={}),
                    mock.patch.object(nodes, "apply_clip_loras_to_clip", side_effect=lambda c, _l: c),
                    mock.patch.object(protection, "source_info", return_value=None),
                    mock.patch.object(protection, "generative_extend_source_info", return_value=None),
                    mock.patch.object(scene_lora, "source_info", return_value=None),
                    mock.patch.object(nodes.io, "NodeOutput", side_effect=lambda *args, **_kw: args),
                    mock.patch.object(nodes.ui, "PreviewText", side_effect=lambda txt: txt, create=True),
                ):
                    preflight = regeneration.inspect(seq_dir, parsed, known, "b1")
                    self.assertFalse(preflight["needs_rebuild"])
                    self.assertIsNone(preflight["receipt"])

                    with mock.patch.object(timeline_node, "status_test", side_effect=_fake_status_test):
                        plan = batch_plan.inspect(seq_dir, parsed, known, selected_outdated=["box:b1"])
                    self.assertFalse(plan["box_meta"]["b1"]["incompatible_rebuild"])
                    self.assertEqual(plan["box_meta"]["b1"]["required_continuations"], [])
                    self.assertEqual([s["id"] for s in plan["steps"] if s["kind"] == "box"], ["b1"])
                    self.assertFalse(plan["steps"][0]["unfreeze_ending"])

                    # Explicit render_box=1 without consent or unfreeze_ending succeeds
                    out_explicit = timeline_node.H3C_Timeline.execute(
                        clip=object(), vae=object(), name=seq_name, width=64, height=64,
                        timeline=json.dumps({**doc["timeline"], "render_box": 1}),
                    )
                    self.assertIsNone(out_explicit[3].regeneration)

                    # Auto-selected render_box=None without owner_job succeeds
                    out_auto = timeline_node.H3C_Timeline.execute(
                        clip=object(), vae=object(), name=seq_name, width=64, height=64,
                        timeline=json.dumps(doc["timeline"]),
                    )
                    self.assertIsNone(out_auto[3].regeneration)
                    mock_build_ending.assert_not_called()

    def test_disabled_prerequisite_required_follower_still_enforces_tail_extend_guardrails(self):
        with _timeline_execute_stubs():
            from h3_continuity import (
                batch_plan,
                conditioning,
                nodes,
                protection,
                reference_replacements,
                regeneration,
                scene_lora,
                store,
                timeline as rules,
                timeline_node,
                timing,
            )

            class _FakeTensor:
                def __init__(self, shape):
                    self.shape = shape

                def __getitem__(self, _item):
                    return self

            doc = {
                "settings": {"context_frames": 39, "carry_audio": True},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 56, "seed": 1, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 68, "seed": 2, "cut": False, "disabled": True, "prompt": "Disabled Prereq"},
                        {"id": "b3", "frames": 68, "seed": 3, "cut": False, "prompt": "Enabled Follower"},
                    ],
                },
            }
            ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
            known = dict(
                width=64, height=64, context_frames=39, carry_audio=True,
                ref_image_size="match", audio_context_frames=0,
            )
            with tempfile.TemporaryDirectory() as tmp:
                saved_boxes = [dict(b, _saved_played=(56 if b["id"] == "b1" else b["frames"])) for b in doc["timeline"]["boxes"]]
                seq_dir, _ = self._make_sequence(tmp, saved_boxes)
                seq_name = os.path.basename(seq_dir)
                parsed = rules.parse(json.dumps(doc["timeline"]))

                fake_video = _FakeTensor((1, 24, timing.tokens_for_frames(56), 4, 4))
                fake_audio = _FakeTensor((1, 32, 2, timing.ticks_for_frames(56)))
                ext_payload = {
                    "samples": fake_video,
                    "noise_mask": fake_video,
                    "anchor_context_frames": 39,
                    "generated_new_frames": 17,
                    "run_total_frames": 56,
                    "carried_video": fake_video,
                    "carried_audio": fake_audio,
                    "carried_ticks": timing.ticks_for_frames(39),
                    "positive": [],
                }

                def _fake_status_test(*_args, **_kwargs):
                    return (lambda idx, _entry: idx != 0), {0: "Generative tail extend (+17f) is pending."}

                with (
                    mock.patch.object(nodes, "sequences_root", return_value=tmp),
                    mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None),
                    mock.patch.object(reference_replacements, "media", side_effect=lambda _p, imgs, auds, _l: (imgs, auds)),
                    mock.patch.object(
                        store,
                        "_open_segment",
                        side_effect=lambda _f, entry: self._fake_handle(
                            timing.tokens_for_frames(entry["frames"]),
                            timing.ticks_for_frames(entry["frames"]),
                        ),
                    ),
                    mock.patch.object(conditioning, "encode", return_value=([], {})) as mock_encode,
                ):
                    preflight = regeneration.inspect(seq_dir, parsed, known, "b1")
                    self.assertTrue(preflight["needs_rebuild"])
                    self.assertEqual([item["id"] for item in preflight["affected"]], ["b2", "b3"])
                    self.assertIsNotNone(preflight["receipt"])

                    with mock.patch.object(timeline_node, "status_test", side_effect=_fake_status_test):
                        plan = batch_plan.inspect(seq_dir, parsed, known, selected_outdated=["box:b1"])
                    self.assertTrue(plan["box_meta"]["b1"]["incompatible_rebuild"])
                    self.assertEqual(plan["box_meta"]["b1"]["required_continuations"], ["b2"])
                    self.assertEqual([s["id"] for s in plan["steps"] if s["kind"] == "box"], ["b1", "b2"])
                    self.assertTrue(plan["steps"][0]["unfreeze_ending"])

                    with self.assertRaisesRegex(ValueError, "tail.*Clip 2"):
                        timeline_node.H3C_Timeline.execute(
                            clip=object(), vae=object(), name=seq_name, width=64, height=64,
                            timeline=json.dumps({**doc["timeline"], "render_box": 1}),
                        )
                    with self.assertRaisesRegex(ValueError, "tail.*Clip 2"):
                        timeline_node.H3C_Timeline.execute(
                            clip=object(), vae=object(), name=seq_name, width=64, height=64,
                            timeline=json.dumps(doc["timeline"]),
                        )
                    mock_encode.assert_not_called()

                    with (
                        mock.patch.object(store, "load_segment_latents", return_value=(fake_video, fake_audio)),
                        mock.patch.object(ge, "build_tail_extension_latent", return_value=ext_payload),
                        mock.patch.object(timeline_node, "_status", return_value={}),
                        mock.patch.object(nodes, "apply_clip_loras_to_clip", side_effect=lambda c, _l: c),
                        mock.patch.object(protection, "source_info", return_value=None),
                        mock.patch.object(protection, "generative_extend_source_info", return_value=None),
                        mock.patch.object(scene_lora, "source_info", return_value=None),
                        mock.patch.object(nodes.io, "NodeOutput", side_effect=lambda *args, **_kw: args),
                        mock.patch.object(nodes.ui, "PreviewText", side_effect=lambda txt: txt, create=True),
                    ):
                        out_consent = timeline_node.H3C_Timeline.execute(
                            clip=object(), vae=object(), name=seq_name, width=64, height=64,
                            timeline=json.dumps({
                                **doc["timeline"],
                                "render_box": 1,
                                "rebuild_continuity": preflight["receipt"],
                            }),
                        )
                        self.assertEqual(out_consent[3].regeneration["receipt"], preflight["receipt"])

    def test_unresolved_settings_preflight_consent_validates_against_resolved_runtime_settings(self):
        with _timeline_execute_stubs():
            from h3_continuity import (
                conditioning,
                nodes,
                protection,
                reference_replacements,
                regeneration,
                scene_lora,
                store,
                timeline as rules,
                timeline_node,
                timing,
            )

            class _FakeTensor:
                def __init__(self, shape):
                    self.shape = shape

                def __getitem__(self, _item):
                    return self

            doc = {
                "settings": {"context_frames": 39, "carry_audio": True},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 56, "seed": 1, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 68, "seed": 2, "cut": False, "prompt": "Clip 2"},
                    ],
                },
            }
            ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
            unresolved_known = dict(
                width=None, height=None, context_frames=None, carry_audio=None,
                ref_image_size=None, audio_context_frames=0,
            )
            resolved_known = dict(
                width=64, height=64, context_frames=39, carry_audio=True,
                ref_image_size="match", audio_context_frames=0,
            )

            with tempfile.TemporaryDirectory() as tmp:
                saved_boxes = [dict(b, _saved_played=(56 if b["id"] == "b1" else b["frames"])) for b in doc["timeline"]["boxes"]]
                seq_dir, _ = self._make_sequence(tmp, saved_boxes)
                seq_name = os.path.basename(seq_dir)
                parsed = rules.parse(json.dumps(doc["timeline"]))

                preflight = regeneration.inspect(seq_dir, parsed, unresolved_known, "b1")
                self.assertFalse(preflight.get("deferred", False))
                self.assertTrue(preflight["needs_rebuild"])
                self.assertIn("tail", preflight["reason"].lower())
                self.assertEqual([item["id"] for item in preflight["affected"]], ["b2"])
                self.assertIsNotNone(preflight["receipt"])

                # Receipt issued under unresolved settings validates cleanly against resolved runtime settings
                validated = regeneration.validate(seq_dir, parsed, resolved_known, "b1", preflight["receipt"])
                self.assertEqual(validated["receipt"], preflight["receipt"])

                fake_video = _FakeTensor((1, 24, timing.tokens_for_frames(56), 4, 4))
                fake_audio = _FakeTensor((1, 32, 2, timing.ticks_for_frames(56)))
                ext_payload = {
                    "samples": fake_video,
                    "noise_mask": fake_video,
                    "anchor_context_frames": 39,
                    "generated_new_frames": 17,
                    "run_total_frames": 56,
                    "carried_video": fake_video,
                    "carried_audio": fake_audio,
                    "carried_ticks": timing.ticks_for_frames(39),
                    "positive": [],
                }
                with (
                    mock.patch.object(nodes, "sequences_root", return_value=tmp),
                    mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None),
                    mock.patch.object(reference_replacements, "media", side_effect=lambda _p, imgs, auds, _l: (imgs, auds)),
                    mock.patch.object(store, "load_segment_latents", return_value=(fake_video, fake_audio)),
                    mock.patch.object(ge, "build_tail_extension_latent", return_value=ext_payload),
                    mock.patch.object(conditioning, "encode", return_value=([], {})),
                    mock.patch.object(timeline_node, "_status", return_value={}),
                    mock.patch.object(nodes, "apply_clip_loras_to_clip", side_effect=lambda c, _l: c),
                    mock.patch.object(protection, "source_info", return_value=None),
                    mock.patch.object(protection, "generative_extend_source_info", return_value=None),
                    mock.patch.object(scene_lora, "source_info", return_value=None),
                    mock.patch.object(nodes.io, "NodeOutput", side_effect=lambda *args, **_kw: args),
                    mock.patch.object(nodes.ui, "PreviewText", side_effect=lambda txt: txt, create=True),
                ):
                    out = timeline_node.H3C_Timeline.execute(
                        clip=object(), vae=object(), name=seq_name, width=64, height=64,
                        timeline=json.dumps({
                            **doc["timeline"],
                            "render_box": 1,
                            "rebuild_continuity": preflight["receipt"],
                        }),
                    )
                    self.assertEqual(out[3].regeneration["receipt"], preflight["receipt"])

    def test_multitrack_exact_tail_extend_leaves_independent_track_continuations_untouched(self):
        with _optional_stubs():
            from h3_continuity import batch_plan, regeneration, store, timeline as rules, timeline_node, timing

            doc = {
                "settings": {"context_frames": 39, "carry_audio": True},
                "timeline": {
                    "version": 1,
                    "requires": ["timeline-tracks-1", "clip-edits-1"],
                    "tracks": [
                        {"id": "v1", "type": "video", "name": "Video 1"},
                        {"id": "v2", "type": "video", "name": "Video 2"},
                    ],
                    "boxes": [
                        {"id": "v1_1", "track": "v1", "start": 0, "frames": 56, "seed": 1, "cut": True, "prompt": "V1 Clip 1"},
                        {"id": "v1_2", "track": "v1", "start": 56, "frames": 68, "seed": 2, "cut": False, "prompt": "V1 Clip 2"},
                        {"id": "v2_1", "track": "v2", "start": 0, "frames": 56, "seed": 3, "cut": True, "prompt": "V2 Clip 1"},
                        {"id": "v2_2", "track": "v2", "start": 56, "frames": 68, "seed": 4, "cut": False, "prompt": "V2 Clip 2"},
                    ],
                },
            }
            ge.apply_extend_clip(doc, box_id="v1_1", direction="tail", delta_frames=10, snap_mode="exact")
            self.assertGreater(doc["timeline"]["boxes"][0].get("trim_out", 0), 0)
            known = dict(
                width=64, height=64, context_frames=39, carry_audio=True,
                ref_image_size="match", audio_context_frames=0,
            )

            with tempfile.TemporaryDirectory() as tmp:
                saved_boxes = [dict(b, _saved_played=(56 if b["id"] == "v1_1" else b["frames"])) for b in doc["timeline"]["boxes"]]
                seq_dir, _ = self._make_sequence(tmp, saved_boxes)
                parsed = rules.parse(json.dumps(doc["timeline"]))

                def _fake_status_test(*_args, **_kwargs):
                    return (lambda idx, _entry: idx != 0), {0: "Generative tail extend (+17f) is pending."}

                with (
                    mock.patch.object(timeline_node, "status_test", side_effect=_fake_status_test),
                    mock.patch.object(
                        store,
                        "_open_segment",
                        side_effect=lambda _f, entry: self._fake_handle(
                            timing.tokens_for_frames(entry["frames"]),
                            timing.ticks_for_frames(entry["frames"]),
                        ),
                    ),
                ):
                    preflight = regeneration.inspect(seq_dir, parsed, known, "v1_1")
                    self.assertTrue(preflight["needs_rebuild"])
                    self.assertEqual([item["id"] for item in preflight["affected"]], ["v1_2"])

                    plan = batch_plan.inspect(seq_dir, parsed, known, selected_outdated=["box:v1_1"])
                    self.assertTrue(plan["box_meta"]["v1_1"]["incompatible_rebuild"])
                    self.assertEqual(plan["box_meta"]["v1_1"]["required_continuations"], ["v1_2"])
                    self.assertEqual([s["id"] for s in plan["steps"] if s["kind"] == "box"], ["v1_1", "v1_2"])
                    self.assertTrue(plan["steps"][0]["unfreeze_ending"])
                    self.assertFalse(plan["box_meta"]["v2_1"]["incompatible_rebuild"])

    def test_tail_extend_before_cut_follower_and_head_extend_before_continuing_follower_are_allowed(self):
        with _timeline_execute_stubs():
            from h3_continuity import (
                batch_plan,
                conditioning,
                latents,
                nodes,
                protection,
                reference_replacements,
                regeneration,
                scene_lora,
                store,
                timeline as rules,
                timeline_node,
                timing,
            )

            class _FakeTensor:
                def __init__(self, shape):
                    self.shape = shape

                def __getitem__(self, _item):
                    return self

            known = dict(
                width=64, height=64, context_frames=39, carry_audio=True,
                ref_image_size="match", audio_context_frames=0,
            )
            fake_video = _FakeTensor((1, 24, timing.tokens_for_frames(56), 4, 4))
            fake_audio = _FakeTensor((1, 32, 2, timing.ticks_for_frames(56)))
            ext_payload = {
                "samples": fake_video,
                "noise_mask": fake_video,
                "anchor_context_frames": 39,
                "generated_new_frames": 17,
                "run_total_frames": 56,
                "carried_video": fake_video,
                "carried_audio": fake_audio,
                "carried_ticks": timing.ticks_for_frames(39),
                "positive": [],
            }

            # (b) Pending tail extend before a cut=True follower is not blocked
            doc_cut = {
                "settings": {"context_frames": 39, "carry_audio": True},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 56, "seed": 1, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 56, "seed": 2, "cut": True, "prompt": "Cut Follower"},
                    ],
                },
            }
            ge.apply_extend_clip(doc_cut, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
            with tempfile.TemporaryDirectory() as tmp:
                saved_boxes = [dict(b, _saved_played=(56 if b["id"] == "b1" else b["frames"])) for b in doc_cut["timeline"]["boxes"]]
                seq_dir, _ = self._make_sequence(tmp, saved_boxes)
                seq_name = os.path.basename(seq_dir)
                parsed_cut = rules.parse(json.dumps(doc_cut["timeline"]))

                def _fake_status_cut(*_args, **_kwargs):
                    return (lambda idx, _entry: idx != 0), {0: "Generative tail extend (+17f) is pending."}

                with (
                    mock.patch.object(nodes, "sequences_root", return_value=tmp),
                    mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None),
                    mock.patch.object(reference_replacements, "media", side_effect=lambda _p, imgs, auds, _l: (imgs, auds)),
                    mock.patch.object(
                        store,
                        "_open_segment",
                        side_effect=lambda _f, entry: self._fake_handle(
                            timing.tokens_for_frames(entry["frames"]),
                            timing.ticks_for_frames(entry["frames"]),
                        ),
                    ),
                    mock.patch.object(store, "load_segment_latents", return_value=(fake_video, fake_audio)),
                    mock.patch.object(ge, "build_tail_extension_latent", return_value=ext_payload),
                    mock.patch.object(conditioning, "encode", return_value=([], {})),
                    mock.patch.object(latents, "build_ending"),
                    mock.patch.object(timeline_node, "_status", return_value={}),
                    mock.patch.object(nodes, "apply_clip_loras_to_clip", side_effect=lambda c, _l: c),
                    mock.patch.object(protection, "source_info", return_value=None),
                    mock.patch.object(protection, "generative_extend_source_info", return_value=None),
                    mock.patch.object(scene_lora, "source_info", return_value=None),
                    mock.patch.object(nodes.io, "NodeOutput", side_effect=lambda *args, **_kw: args),
                    mock.patch.object(nodes.ui, "PreviewText", side_effect=lambda txt: txt, create=True),
                ):
                    preflight_cut = regeneration.inspect(seq_dir, parsed_cut, known, "b1")
                    self.assertFalse(preflight_cut["needs_rebuild"])
                    self.assertIsNone(preflight_cut["receipt"])
                    with mock.patch.object(timeline_node, "status_test", side_effect=_fake_status_cut):
                        plan_cut = batch_plan.inspect(seq_dir, parsed_cut, known, selected_outdated=["box:b1"])
                    self.assertFalse(plan_cut["box_meta"]["b1"]["incompatible_rebuild"])
                    self.assertEqual([s["id"] for s in plan_cut["steps"] if s["kind"] == "box"], ["b1"])
                    self.assertFalse(plan_cut["steps"][0]["unfreeze_ending"])

                    out_cut_explicit = timeline_node.H3C_Timeline.execute(
                        clip=object(), vae=object(), name=seq_name, width=64, height=64,
                        timeline=json.dumps({**doc_cut["timeline"], "render_box": 1}),
                    )
                    self.assertIsNone(out_cut_explicit[3].regeneration)
                    out_cut_auto = timeline_node.H3C_Timeline.execute(
                        clip=object(), vae=object(), name=seq_name, width=64, height=64,
                        timeline=json.dumps(doc_cut["timeline"]),
                    )
                    self.assertIsNone(out_cut_auto[3].regeneration)

            # (c) Pending direction="head" pre-extend before saved continuing follower is allowed without consent/unfreeze
            doc_head = {
                "settings": {"context_frames": 39, "carry_audio": True},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 56, "seed": 1, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 68, "seed": 2, "cut": False, "prompt": "Continuing Follower"},
                    ],
                },
            }
            ge.apply_extend_clip(doc_head, box_id="b1", direction="head", delta_frames=17, snap_mode="grid")
            with tempfile.TemporaryDirectory() as tmp:
                saved_boxes = [dict(b, _saved_played=(56 if b["id"] == "b1" else b["frames"])) for b in doc_head["timeline"]["boxes"]]
                seq_dir, _ = self._make_sequence(tmp, saved_boxes)
                seq_name = os.path.basename(seq_dir)
                with (
                    mock.patch.object(nodes, "sequences_root", return_value=tmp),
                    mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None),
                    mock.patch.object(reference_replacements, "media", side_effect=lambda _p, imgs, auds, _l: (imgs, auds)),
                    mock.patch.object(
                        store,
                        "_open_segment",
                        side_effect=lambda _f, entry: self._fake_handle(
                            timing.tokens_for_frames(entry["frames"]),
                            timing.ticks_for_frames(entry["frames"]),
                        ),
                    ),
                    mock.patch.object(store, "load_segment_latents", return_value=(fake_video, fake_audio)),
                    mock.patch.object(
                        ge,
                        "build_head_precursor_latent",
                        return_value={**ext_payload, "ending_video": fake_video, "ending_audio": fake_audio},
                    ),
                    mock.patch.object(conditioning, "encode", return_value=([], {})),
                    mock.patch.object(timeline_node, "_status", return_value={}),
                    mock.patch.object(nodes, "apply_clip_loras_to_clip", side_effect=lambda c, _l: c),
                    mock.patch.object(protection, "source_info", return_value=None),
                    mock.patch.object(protection, "generative_extend_source_info", return_value=None),
                    mock.patch.object(scene_lora, "source_info", return_value=None),
                    mock.patch.object(nodes.io, "NodeOutput", side_effect=lambda *args, **_kw: args),
                    mock.patch.object(nodes.ui, "PreviewText", side_effect=lambda txt: txt, create=True),
                ):
                    out_head_explicit = timeline_node.H3C_Timeline.execute(
                        clip=object(), vae=object(), name=seq_name, width=64, height=64,
                        timeline=json.dumps({**doc_head["timeline"], "render_box": 1}),
                    )
                    self.assertIsNone(out_head_explicit[3].regeneration)
                    self.assertTrue(out_head_explicit[3].preserve_following)
                    out_head_auto = timeline_node.H3C_Timeline.execute(
                        clip=object(), vae=object(), name=seq_name, width=64, height=64,
                        timeline=json.dumps(doc_head["timeline"]),
                    )
                    self.assertIsNone(out_head_auto[3].regeneration)
                    self.assertTrue(out_head_auto[3].preserve_following)


if __name__ == "__main__":
    unittest.main()
