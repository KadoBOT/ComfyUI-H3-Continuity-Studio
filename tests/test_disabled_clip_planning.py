"""Unit tests for disabled clip filtering with prerequisite preservation across:
- h3_continuity/timeline.py (required_box_indices, disabled_prerequisite_reasons, status_payload, layout_key)
- h3_continuity/layers.py (layers.states)
- h3_continuity/bridges.py (bridges.states)
- h3_continuity/timeline_node.py (request_status / _status, layers_taken, H3C_Timeline.execute)
- h3_continuity/batch_plan.py (inspect)
- h3_continuity/timeline_api/planning.py (media_units, splice_ranges, Planner._units, Planner.plan)
"""

import importlib
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_SAVED_SYS_MODULES: dict[str, object] | None = None
_SAVED_PKG_ATTRS: dict[str, object] | None = None

timeline = None
layers = None
bridges = None
batch_plan = None
timeline_node = None
planning = None
store = None


def _ensure_real_or_stub_deps():
    # Ensure minimal ComfyUI / optional runtime stubs so backend modules import cleanly offline.
    for mod_name in (
        "folder_paths",
        "server",
        "nodes",
        "node_helpers",
        "latent_preview",
        "comfy",
        "comfy.cli_args",
        "comfy.model_management",
        "comfy.memory_management",
        "comfy.nested_tensor",
        "comfy.utils",
        "comfy.sampler_helpers",
        "comfy.samplers",
        "comfy.ops",
        "comfy.model_base",
        "comfy.patcher_extension",
        "comfy.latent_formats",
        "comfy.ldm",
        "comfy_api",
        "comfy_api.latest",
        "comfy_api.latest._input_impl",
        "comfy_api.latest._input_impl.video_types",
        "comfy_extras",
        "comfy_extras.nodes_audio",
        "comfy_extras.nodes_video",
        "comfy_extras.nodes_minimax_h3",
        "comfy_execution",
        "comfy_execution.graph_utils",
        "torch",
        "torch.nn",
        "torch.nn.functional",
        "torch.linalg",
    ):
        if mod_name in sys.modules:
            continue
        mod = types.ModuleType(mod_name)
        if mod_name == "folder_paths":
            mod.get_output_directory = lambda: tempfile.gettempdir()
            mod.get_input_directory = lambda: tempfile.gettempdir()
            mod.get_temp_directory = lambda: tempfile.gettempdir()
            mod.get_user_directory = lambda: tempfile.gettempdir()
            mod.get_directory_by_type = lambda *_a, **_k: tempfile.gettempdir()
            mod.get_folder_paths = lambda *_a, **_k: []
            mod.get_filename_list = lambda *_a, **_k: []
            mod.is_within_directory = lambda base, target: os.path.abspath(target).startswith(os.path.abspath(base))
        elif mod_name == "server":
            mod.PromptServer = types.SimpleNamespace(instance=None)
        elif mod_name == "nodes":
            mod.NODE_CLASS_MAPPINGS = {}
            mod.SaveImage = object
            mod.LoadImage = object
        elif mod_name == "node_helpers":
            mod.conditioning_set_values = lambda c, v: c
        elif mod_name == "comfy.nested_tensor":
            class _NestedTensor:
                is_nested = True
            mod.NestedTensor = _NestedTensor
        elif mod_name == "comfy.model_management":
            mod.processing_interrupted = lambda: False
            mod.throw_exception_if_processing_interrupted = lambda: None
            mod.get_torch_device = lambda: "cpu"
        elif mod_name == "comfy_api":
            mod.__path__ = []
        elif mod_name == "comfy_api.latest":
            mod.__path__ = []
            class _SlotType:
                def __init__(self, *_a, **_k):
                    pass
                Input = staticmethod(lambda *a, **kw: None)
                Output = staticmethod(lambda *a, **kw: None)
            class _IO:
                ComfyNode = object
                Schema = staticmethod(lambda **kw: kw)
                NodeOutput = staticmethod(lambda *a, **kw: a)
                Hidden = types.SimpleNamespace(prompt="prompt", unique_id="unique_id", extra_pnginfo="extra_pnginfo")
                Autogrow = types.SimpleNamespace(
                    TemplatePrefix=staticmethod(lambda *a, **kw: None),
                    TemplateNames=staticmethod(lambda *a, **kw: None),
                    Input=staticmethod(lambda *a, **kw: None),
                )
                def __getattr__(self, _name):
                    return _SlotType
            mod.io = _IO()
            mod.ui = types.SimpleNamespace(SavedResult=lambda *a, **kw: None)
            mod.ComfyExtension = object
        elif mod_name == "comfy_api.latest._input_impl.video_types":
            mod.set_video_color_properties = lambda *a, **kw: None
            mod.video_stream_color_space = lambda *a, **kw: None
        elif mod_name == "comfy_execution.graph_utils":
            class _ExecutionBlocker:
                def __init__(self, msg=None):
                    self.message = msg
            mod.ExecutionBlocker = _ExecutionBlocker
            mod.is_link = lambda v: isinstance(v, list) and len(v) == 2
            mod.GraphBuilder = object
        elif mod_name == "comfy_extras.nodes_audio":
            mod.load = lambda *a, **kw: None
        elif mod_name == "comfy_extras.nodes_video":
            mod.LoadVideo = object
            mod.GetVideoComponents = object
        elif mod_name == "torch":
            mod.__path__ = []
            mod.Tensor = object
            mod.dtype = object
            mod.device = object
            for dtype_name in (
                "float64", "float32", "float16", "bfloat16",
                "int64", "int32", "int16", "int8", "uint8", "bool",
                "complex64", "complex128",
            ):
                setattr(mod, dtype_name, dtype_name)
            mod.eye = lambda *a, **kw: None
            mod.zeros = lambda *a, **kw: None
            mod.ones = lambda *a, **kw: None
            mod.tensor = lambda x, **kw: x
            mod.no_grad = lambda: (lambda fn: fn)
        elif mod_name == "torch.nn":
            mod.Module = object
        elif mod_name == "torch.nn.functional":
            mod.interpolate = lambda *a, **kw: None
        elif mod_name == "torch.linalg":
            mod.solve = lambda a, b: b
            mod.inv = lambda a: a
        sys.modules[mod_name] = mod

    if "torch" in sys.modules:
        sys.modules["torch"].nn = sys.modules["torch.nn"]
        sys.modules["torch.nn"].functional = sys.modules["torch.nn.functional"]
        sys.modules["torch"].linalg = sys.modules["torch.linalg"]
    if "comfy" in sys.modules:
        for sub in (
            "cli_args", "model_management", "memory_management", "nested_tensor",
            "utils", "sampler_helpers", "samplers", "ops", "model_base",
            "patcher_extension", "latent_formats", "ldm",
        ):
            setattr(sys.modules["comfy"], sub, sys.modules[f"comfy.{sub}"])
    if "comfy_api" in sys.modules:
        sys.modules["comfy_api"].latest = sys.modules["comfy_api.latest"]
    if "comfy_execution" in sys.modules:
        sys.modules["comfy_execution"].graph_utils = sys.modules["comfy_execution.graph_utils"]
    if "comfy_extras" in sys.modules:
        sys.modules["comfy_extras"].nodes_audio = sys.modules["comfy_extras.nodes_audio"]
        sys.modules["comfy_extras"].nodes_video = sys.modules["comfy_extras.nodes_video"]
        sys.modules["comfy_extras"].nodes_minimax_h3 = sys.modules["comfy_extras.nodes_minimax_h3"]


def setUpModule():
    global timeline, layers, bridges, batch_plan, timeline_node, planning, store
    global _SAVED_SYS_MODULES, _SAVED_PKG_ATTRS

    _SAVED_SYS_MODULES = dict(sys.modules)
    existing_pkg = sys.modules.get("h3_continuity")
    _SAVED_PKG_ATTRS = dict(existing_pkg.__dict__) if existing_pkg is not None else None

    # Import real numpy/safetensors/jsonschema/yaml/aiohttp/PIL/av if installed before stubs.
    for real_mod in ("numpy", "PIL", "PIL.Image", "PIL.ImageDraw", "safetensors", "jsonschema", "yaml", "aiohttp", "av"):
        try:
            importlib.import_module(real_mod)
        except Exception:
            pass

    _ensure_real_or_stub_deps()

    timeline = importlib.import_module("h3_continuity.timeline")
    layers = importlib.import_module("h3_continuity.layers")
    bridges = importlib.import_module("h3_continuity.bridges")
    store = importlib.import_module("h3_continuity.store")
    batch_plan = importlib.import_module("h3_continuity.batch_plan")
    timeline_node = importlib.import_module("h3_continuity.timeline_node")
    planning = importlib.import_module("h3_continuity.timeline_api.planning")


def tearDownModule():
    if _SAVED_SYS_MODULES is None:
        return
    for key in list(sys.modules.keys()):
        if key not in _SAVED_SYS_MODULES:
            sys.modules.pop(key, None)
    for key, val in _SAVED_SYS_MODULES.items():
        sys.modules[key] = val
    if _SAVED_PKG_ATTRS is not None and "h3_continuity" in sys.modules:
        pkg = sys.modules["h3_continuity"]
        for attr in list(pkg.__dict__.keys()):
            if attr not in _SAVED_PKG_ATTRS:
                delattr(pkg, attr)
        for attr, val in _SAVED_PKG_ATTRS.items():
            setattr(pkg, attr, val)


def _touch_segment(folder: str, index: int, box_id: str, frames: int = 39, *, created: str = ""):
    stem = f"seg_{index:04d}"
    lat_path = os.path.join(folder, stem + ".safetensors")
    vid_file = stem + ".mp4"
    with open(lat_path, "wb") as f:
        f.write(b"latent")
    with open(os.path.join(folder, vid_file), "wb") as f:
        f.write(b"mp4")
    return {
        "index": index,
        "stem": stem,
        "frames": frames,
        "context_frames": 0,
        "created": created or f"2026-11-01T00:0{index}:00Z",
        "video": {"file": vid_file, "frames": frames, "fps": 24},
        "timeline": {"box": box_id},
    }


KNOWN = {
    "width": 512,
    "height": 512,
    "context_frames": 39,
    "carry_audio": True,
    "ref_image_size": 512,
}


class TimelineRequiredBoxesTests(unittest.TestCase):
    def test_standalone_disabled_excluded_and_status_payload_marks_disabled(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1},
                {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "disabled": True},
                {"id": "c3", "frames": 39, "prompt": "Shot 3", "seed": 3, "cut": True},
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        self.assertEqual(timeline.required_box_indices(parsed), {0, 2})
        self.assertEqual(timeline.disabled_prerequisite_reasons(parsed), {})

        payload = timeline.status_payload(
            "seq", parsed, [{"index": 1, "stem": "seg_0001"}, {"index": 3, "stem": "seg_0003"}],
            next_index=None, thumb=lambda _e: None, full_video=None, movie_seconds=3.25,
            done_indices={0, 2},
        )
        self.assertIsNone(payload["next"])
        self.assertEqual([b["status"] for b in payload["boxes"]], ["done", "disabled", "done"])
        self.assertNotIn("disabled_prerequisite", payload["boxes"][1])

    def test_cut_false_and_transitive_chain_prerequisites(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1, "disabled": True},
                {"id": "c2", "frames": 34, "prompt": "Shot 2", "seed": 2, "cut": False, "disabled": True},
                {"id": "c3", "frames": 34, "prompt": "Shot 3", "seed": 3, "cut": False},
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        self.assertEqual(timeline.required_box_indices(parsed), {0, 1, 2})
        reasons = timeline.disabled_prerequisite_reasons(parsed)
        self.assertIn(0, reasons)
        self.assertIn(1, reasons)
        self.assertIn("continuation", reasons[1].lower())
        self.assertIn("continuation", reasons[0].lower())

        payload = timeline.status_payload(
            "seq", parsed, [], next_index=0, thumb=lambda _e: None, full_video=None, movie_seconds=0.0,
            done_indices=set(), prerequisite_reasons=reasons,
        )
        self.assertEqual(payload["next"], 1)
        self.assertEqual(payload["boxes"][0]["status"], "next")
        self.assertTrue(payload["boxes"][0]["disabled_prerequisite"])
        self.assertEqual(payload["boxes"][0]["prerequisite_reason"], reasons[0])

    def test_visual_memory_loop_and_source_take_freeze_prerequisites(self):
        # Visual memory prerequisite
        doc_mem = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1, "disabled": True},
                {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "memory": "selected", "memory_clips": ["c1"]},
            ],
        }
        parsed_mem = timeline.parse(json.dumps(doc_mem))
        self.assertEqual(timeline.required_box_indices(parsed_mem), {0, 1})
        self.assertIn("memory", timeline.disabled_prerequisite_reasons(parsed_mem)[0].lower())

        # loop_to_start prerequisite
        doc_loop = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1, "disabled": True},
                {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "loop_to_start": True},
            ],
        }
        parsed_loop = timeline.parse(json.dumps(doc_loop))
        self.assertEqual(timeline.required_box_indices(parsed_loop), {0, 1})
        self.assertIn("loop", timeline.disabled_prerequisite_reasons(parsed_loop)[0].lower())

        # source_take & freeze base resolution via manifest
        doc_take = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1, "disabled": True},
                {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "source_take": "ts-c1"},
                {"id": "c3", "frames": 24, "prompt": "Hold", "seed": 3, "cut": True,
                 "freeze": {"source_take": "ts-c1", "source_frame": 0, "frames": 24}},
            ],
        }
        parsed_take = timeline.parse(json.dumps(doc_take))
        manifest = {"segments": [{"index": 1, "created": "ts-c1", "timeline": {"box": "c1"}}]}
        self.assertEqual(timeline.required_box_indices(parsed_take, manifest=manifest), {0, 1, 2})
        reasons_take = timeline.disabled_prerequisite_reasons(parsed_take, manifest=manifest)
        self.assertIn(0, reasons_take)


class LayersAndBridgesStatesTests(unittest.TestCase):
    def test_layers_states_excludes_disabled_clip_layers_from_next(self):
        with tempfile.TemporaryDirectory() as folder:
            doc = {
                "version": 1,
                "requires": ["clip-edits-1", "video-layers-1"],
                "boxes": [
                    {
                        "id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1, "disabled": True,
                        "layers": [{"id": "l1", "prompt": "Alt 1", "seed": 10}],
                        "switch": {"fade": 0, "cuts": [{"at": 15, "to": "l1"}]},
                    },
                    {
                        "id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True,
                        "layers": [{"id": "l2", "prompt": "Alt 2", "seed": 20}],
                        "switch": {"fade": 0, "cuts": [{"at": 15, "to": "l2"}]},
                    },
                ],
            }
            parsed = timeline.parse(json.dumps(doc))
            manifest = {"segments": [_touch_segment(folder, 1, "c1"), _touch_segment(folder, 2, "c2")], "layers": []}
            found = layers.states(folder, parsed, manifest, {0, 1}, KNOWN, 39, upto=None)
            by_id = {s.layer["id"]: s for s in found}
            self.assertEqual(by_id["l1"].status, "disabled")
            self.assertEqual(by_id["l2"].status, "next")

    def test_bridges_states_skips_disabled_adjacent_and_gates_on_required_boxes(self):
        with tempfile.TemporaryDirectory() as folder:
            doc = {
                "version": 1,
                "requires": ["clip-edits-1"],
                "boxes": [
                    {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1},
                    {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True},
                    {"id": "c3", "frames": 39, "prompt": "Shot 3", "seed": 3, "cut": True, "disabled": True},
                ],
                "bridges": [
                    {"before": "c2", "frames": 29, "seed": 5, "prompt": "Bridge 1-2", "mode": "insert"},
                    {"before": "c3", "frames": 29, "seed": 6, "prompt": "Bridge 2-3", "mode": "insert"},
                ],
            }
            parsed = timeline.parse(json.dumps(doc))
            # Only c1 and c2 have takes; c3 is unrendered standalone disabled.
            manifest = {"segments": [_touch_segment(folder, 1, "c1"), _touch_segment(folder, 2, "c2")], "bridges": []}
            found = bridges.states(folder, parsed, manifest, {0, 1}, KNOWN)
            by_before = {s.bridge["before"]: s for s in found}
            self.assertEqual(by_before["c2"].status, "next")
            self.assertEqual(by_before["c3"].status, "disabled")


class TimelineNodeStatusAndExecuteTests(unittest.TestCase):
    def test_request_status_complete_and_next_for_standalone_disabled_clip(self):
        with tempfile.TemporaryDirectory() as folder:
            doc = {
                "version": 1,
                "requires": ["clip-edits-1", "video-layers-1"],
                "boxes": [
                    {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1},
                    {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True},
                    {
                        "id": "c3", "frames": 39, "prompt": "Shot 3", "seed": 3, "cut": True, "disabled": True,
                        "layers": [{"id": "l3", "prompt": "Disabled layer", "seed": 30}],
                        "switch": {"fade": 0, "cuts": [{"at": 15, "to": "l3"}]},
                    },
                ],
                "bridges": [
                    {"before": "c2", "frames": 29, "seed": 5, "prompt": "Bridge 1-2", "mode": "insert"},
                    {"before": "c3", "frames": 29, "seed": 6, "prompt": "Bridge 2-3", "mode": "insert"},
                ],
            }
            parsed = timeline.parse(json.dumps(doc))
            manifest = {"segments": [_touch_segment(folder, 1, "c1"), _touch_segment(folder, 2, "c2")], "bridges": [], "layers": []}
            status = timeline_node._status(
                "seq", folder, parsed, manifest, lambda _i, _e: True,
                known=KNOWN, materialize=False, include_cached_videos=False,
            )
            self.assertTrue(status["complete"])
            self.assertIsNone(status["next"])
            self.assertEqual([b["status"] for b in status["boxes"]], ["done", "done", "disabled"])
            self.assertEqual(status["layers_remaining"], 0)
            self.assertEqual(status["boxes"][2]["videos"][0]["status"], "disabled")
            bridge_by_box = {b["box"]: b for b in status["bridges"]}
            self.assertEqual(bridge_by_box["c2"]["status"], "next")
            self.assertEqual(bridge_by_box["c3"]["status"], "disabled")

    def test_request_status_schedules_required_disabled_prerequisite(self):
        with tempfile.TemporaryDirectory() as folder:
            doc = {
                "version": 1,
                "requires": ["clip-edits-1"],
                "boxes": [
                    {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1, "disabled": True},
                    {"id": "c2", "frames": 34, "prompt": "Shot 2", "seed": 2, "cut": False},
                ],
            }
            parsed = timeline.parse(json.dumps(doc))
            manifest = {"segments": [], "bridges": [], "layers": []}
            status = timeline_node._status(
                "seq", folder, parsed, manifest, lambda _i, _e: True,
                known=KNOWN, materialize=False, include_cached_videos=False,
            )
            self.assertFalse(status["complete"])
            self.assertEqual(status["next"], 1)
            self.assertEqual(status["boxes"][0]["status"], "next")
            self.assertTrue(status["boxes"][0]["disabled_prerequisite"])
            self.assertIn("continuation", status["boxes"][0]["prerequisite_reason"].lower())

    def test_execute_skips_standalone_disabled_and_triggers_automatic_bridge_or_finish(self):
        with tempfile.TemporaryDirectory() as folder:
            doc = {
                "version": 1,
                "requires": ["clip-edits-1"],
                "boxes": [
                    {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1},
                    {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True},
                    {"id": "c3", "frames": 39, "prompt": "Shot 3", "seed": 3, "cut": True, "disabled": True},
                ],
                "bridges": [
                    {"before": "c2", "frames": 29, "seed": 5, "prompt": "Bridge 1-2", "mode": "insert"},
                    {"before": "c3", "frames": 29, "seed": 6, "prompt": "Bridge 2-3", "mode": "insert"},
                ],
            }
            manifest = {"segments": [_touch_segment(folder, 1, "c1"), _touch_segment(folder, 2, "c2")], "bridges": [], "layers": []}
            bridge_calls = []

            def fake_bridge(cls_self, chosen, *args, **kwargs):
                bridge_calls.append(chosen.bridge["before"])
                return ("BRIDGE", chosen.bridge["before"])

            with (
                mock.patch.object(timeline_node.store, "sequence_dir", return_value=folder),
                mock.patch.object(timeline_node, "saved_manifest", return_value=manifest),
                mock.patch.object(timeline_node.H3C_Timeline, "bridge", new=classmethod(fake_bridge)),
            ):
                res = timeline_node.H3C_Timeline.execute(
                    name="seq",
                    timeline=json.dumps(doc),
                    clip=object(),
                    vae=object(),
                    audio_vae=object(),
                    width=512,
                    height=512,
                    context_frames=39,
                    carry_audio=True,
                    ref_image_size=512,
                )
            self.assertEqual(res, ("BRIDGE", "c2"))
            self.assertEqual(bridge_calls, ["c2"])

    def test_execute_preserves_explicit_render_box_on_disabled_clip(self):
        with tempfile.TemporaryDirectory() as folder:
            doc = {
                "version": 1,
                "requires": ["clip-edits-1"],
                "render_box": 2,
                "boxes": [
                    {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1},
                    {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "disabled": True},
                ],
            }
            manifest = {"segments": [_touch_segment(folder, 1, "c1")], "bridges": [], "layers": []}
            planned_indices = []
            orig_plan_box = timeline.plan_box

            def spy_plan_box(tl, index, *args, **kwargs):
                planned_indices.append(index)
                raise RuntimeError(f"STOP_AT_BOX_{index}")

            with (
                mock.patch.object(timeline_node.store, "sequence_dir", return_value=folder),
                mock.patch.object(timeline_node, "saved_manifest", return_value=manifest),
                mock.patch.object(timeline, "plan_box", side_effect=spy_plan_box),
            ):
                with self.assertRaisesRegex(RuntimeError, "STOP_AT_BOX_1"):
                    timeline_node.H3C_Timeline.execute(
                        name="seq",
                        timeline=json.dumps(doc),
                        clip=object(),
                        vae=object(),
                        audio_vae=object(),
                        width=512,
                        height=512,
                        context_frames=39,
                        carry_audio=True,
                        ref_image_size=512,
                    )
            self.assertEqual(planned_indices, [1])
            self.assertIsNotNone(orig_plan_box)


class BatchPlanDisabledTests(unittest.TestCase):
    def test_inspect_zero_steps_for_standalone_disabled_clip_layers_and_adjacent_bridges(self):
        with tempfile.TemporaryDirectory() as folder:
            doc = {
                "version": 1,
                "requires": ["clip-edits-1", "video-layers-1"],
                "boxes": [
                    {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1},
                    {
                        "id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "disabled": True,
                        "layers": [{"id": "l2", "prompt": "Alt 2", "seed": 20}],
                        "switch": {"fade": 0, "cuts": [{"at": 15, "to": "l2"}]},
                    },
                ],
                "bridges": [
                    {"before": "c2", "frames": 29, "seed": 5, "prompt": "Bridge 1-2", "mode": "insert"},
                ],
            }
            parsed = timeline.parse(json.dumps(doc))
            seg1 = _touch_segment(folder, 1, "c1")
            seg1["timeline"]["layout"] = timeline.layout_key(parsed, 0, 39)
            seg1["timeline"]["settings"] = timeline.box_settings(True, "t2va", 512, 512, 0, True, 512)
            manifest = {"segments": [seg1], "bridges": [], "layers": []}
            with mock.patch.object(batch_plan.store, "load_manifest", return_value=manifest), \
                 mock.patch.object(batch_plan.store, "align", return_value=False):
                plan = batch_plan.inspect(folder, parsed, KNOWN)
            self.assertEqual(plan["steps"], [])
            self.assertEqual(plan["order"], ["c1"])
            self.assertNotIn("c2", plan["box_meta"])
            self.assertEqual(plan["layers_meta"], [])
            self.assertEqual(plan["bridges_meta"], [])

    def test_inspect_schedules_disabled_prerequisite_and_skips_its_layers_and_bridges(self):
        with tempfile.TemporaryDirectory() as folder:
            doc = {
                "version": 1,
                "requires": ["clip-edits-1", "video-layers-1"],
                "boxes": [
                    {
                        "id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1, "disabled": True,
                        "layers": [{"id": "l1", "prompt": "Alt 1", "seed": 10}],
                        "switch": {"fade": 0, "cuts": [{"at": 15, "to": "l1"}]},
                    },
                    {
                        "id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True,
                        "memory": "selected", "memory_clips": ["c1"],
                    },
                ],
                "bridges": [
                    {"before": "c2", "frames": 29, "seed": 5, "prompt": "Bridge 1-2", "mode": "insert"},
                ],
            }
            parsed = timeline.parse(json.dumps(doc))
            manifest = {"segments": [], "bridges": [], "layers": []}
            with mock.patch.object(batch_plan.store, "load_manifest", return_value=manifest), \
                 mock.patch.object(batch_plan.store, "align", return_value=False):
                plan = batch_plan.inspect(folder, parsed, KNOWN)
            step_ids = [(s["kind"], s["id"]) for s in plan["steps"]]
            self.assertEqual(step_ids, [("box", "c1"), ("box", "c2")])
            self.assertTrue(plan["box_meta"]["c1"]["disabled_prerequisite"])
            self.assertIn("memory", plan["box_meta"]["c1"]["prerequisite_reason"].lower())
            self.assertEqual(plan["layers_meta"], [])
            self.assertEqual(plan["bridges_meta"], [])


class TimelineApiPlanningDisabledTests(unittest.TestCase):
    def _make_project(self, doc):
        boxes_prep = []
        for i, b in enumerate(doc["boxes"]):
            f = b["frames"]
            boxes_prep.append({
                "id": b["id"], "index": i + 1, "frames": f, "generated": f, "carried": 0,
                "delivered_range": [0, f], "generated_range": [0, f],
            })
        prepared = {
            "timeline": doc,
            "settings": {"width": 512, "height": 512, "context_frames": 39, "carry_audio": True, "ref_image_size": 512},
            "assets": [],
            "boxes": boxes_prep,
            "fingerprint": "fp-1",
        }
        return {
            "id": "proj-1",
            "revision": 1,
            "sequence": "seq",
            "profile": "prof",
            "profile_sha256": "p-sha",
            "authored": {"timeline": doc},
            "assets": [],
            "prepared": prepared,
        }

    def _make_planner(self, project, native_status_payload):
        profiles = types.SimpleNamespace(
            get=lambda _p, _s: {"id": "prof"},
            prepare=lambda _prof, _seq, _auth, _res: {"fingerprint": project["prepared"]["fingerprint"]},
        )
        records = types.SimpleNamespace(get_blob_record=lambda *_a, **_k: None)
        assets = types.SimpleNamespace(resolve=lambda *_a, **_k: [], records=records)
        return planning.Planner(profiles, assets, lambda _body: native_status_payload)

    def test_plan_excludes_standalone_disabled_and_adjacent_bridges(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1},
                {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "disabled": True},
                {"id": "c3", "frames": 39, "prompt": "Shot 3", "seed": 3, "cut": True},
            ],
            "bridges": [
                {"before": "c2", "frames": 29, "seed": 5, "prompt": "Bridge 1-2", "mode": "insert"},
                {"before": "c3", "frames": 29, "seed": 6, "prompt": "Bridge 2-3", "mode": "insert"},
            ],
        }
        project = self._make_project(doc)
        native = {
            "ok": True,
            "boxes": [
                {"id": "c1", "status": "pending"},
                {"id": "c2", "status": "disabled"},
                {"id": "c3", "status": "pending"},
            ],
            "bridges": [],
            "unit_evidence": {},
        }
        planner = self._make_planner(project, native)
        plan = planner.plan(project, {"kind": "all"})
        self.assertEqual([u["id"] for u in plan["units"]], ["box:c1", "box:c3"])
        self.assertEqual(plan["total_frames"], 78)
        self.assertEqual([r["unit_id"] for r in plan["splice_ranges"]], ["box:c1", "box:c3"])

        # Explicit selection.kind == "boxes" on disabled clip still works, while splice_ranges omits disabled frames.
        explicit_plan = planner.plan(project, {"kind": "boxes", "ids": ["c2"]})
        self.assertIn("box:c2", [u["id"] for u in explicit_plan["units"]])
        self.assertEqual(explicit_plan["total_frames"], 78)
        self.assertEqual([r["unit_id"] for r in explicit_plan["splice_ranges"]], ["box:c1", "box:c3"])

    def test_plan_marks_disabled_prerequisite_and_omits_from_media_units_and_splice_ranges(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1, "disabled": True},
                {
                    "id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True,
                    "memory": "selected", "memory_clips": ["c1"],
                },
            ],
            "bridges": [
                {"before": "c2", "frames": 29, "seed": 5, "prompt": "Bridge 1-2", "mode": "insert"},
            ],
        }
        project = self._make_project(doc)
        native = {
            "ok": True,
            "boxes": [
                {"id": "c1", "status": "next", "disabled_prerequisite": True},
                {"id": "c2", "status": "pending"},
            ],
            "bridges": [],
            "unit_evidence": {},
        }
        planner = self._make_planner(project, native)
        plan = planner.plan(project, {"kind": "all"})
        self.assertEqual([u["id"] for u in plan["units"]], ["box:c1", "box:c2"])
        u_c1 = plan["units"][0]
        self.assertTrue(u_c1["prerequisite_only"])
        self.assertIn("memory", u_c1["prerequisite_reason"].lower())
        self.assertEqual([u["id"] for u in planning.media_units(plan["units"])], ["box:c2"])
        self.assertEqual(plan["total_frames"], 39)
        self.assertEqual(plan["splice_ranges"], [{"unit_id": "box:c2", "range": [0, 39]}])


if __name__ == "__main__":
    unittest.main()
