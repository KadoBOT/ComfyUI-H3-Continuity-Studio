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
artifacts = None
service = None
replacement_candidates = None
replacement = None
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

    global _SAVED_SYS_MODULES, _SAVED_PKG_ATTRS
    global timeline, layers, bridges, batch_plan, timeline_node, planning, artifacts, service, replacement_candidates, replacement, store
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
    artifacts = importlib.import_module("h3_continuity.timeline_api.artifacts")
    service = importlib.import_module("h3_continuity.timeline_api.service")
    replacement_candidates = importlib.import_module("h3_continuity.replacement_candidates")
    replacement = importlib.import_module("h3_continuity.replacement")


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
        # Real non-adjacent visual memory prerequisite with new_scene=True (cannot pass via replays_previous)
        doc_mem = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1, "disabled": True},
                {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "new_scene": True},
                {
                    "id": "c3", "frames": 39, "prompt": "Shot 3", "seed": 3, "cut": True, "new_scene": True,
                    "memory": "selected", "memories": [{"box": "c1", "frame": 0}],
                },
            ],
        }
        parsed_mem = timeline.parse(json.dumps(doc_mem))
        self.assertEqual(timeline.required_box_indices(parsed_mem), {0, 1, 2})
        self.assertIn("memory", timeline.disabled_prerequisite_reasons(parsed_mem)[0].lower())

        # Enabled-clip layer visual memory referencing a non-adjacent disabled clip
        doc_layer_mem = {
            "version": 1,
            "requires": ["clip-edits-1", "video-layers-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1, "disabled": True},
                {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "new_scene": True},
                {
                    "id": "c3", "frames": 39, "prompt": "Shot 3", "seed": 3, "cut": True, "new_scene": True,
                    "memory": "off",
                    "layers": [
                        {
                            "id": "l3", "prompt": "Alt 3", "seed": 30,
                            "memory": "selected", "memories": [{"box": "c1", "frame": 0}],
                        }
                    ],
                    "switch": {"fade": 0, "cuts": [{"at": 15, "to": "l3"}]},
                },
            ],
        }
        parsed_layer_mem = timeline.parse(json.dumps(doc_layer_mem))
        self.assertEqual(timeline.required_box_indices(parsed_layer_mem), {0, 1, 2})
        self.assertIn("memory", timeline.disabled_prerequisite_reasons(parsed_layer_mem)[0].lower())

        # loop_to_start prerequisite
        doc_loop = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1, "disabled": True},
                {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "new_scene": True, "loop_to_start": True},
            ],
        }
        parsed_loop = timeline.parse(json.dumps(doc_loop))
        self.assertEqual(timeline.required_box_indices(parsed_loop), {0, 1})
        self.assertIn("loop", timeline.disabled_prerequisite_reasons(parsed_loop)[0].lower())

        # source_take, audio_source_take & freeze base resolution via manifest
        doc_take = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1, "disabled": True},
                {"id": "c_audio", "frames": 39, "prompt": "Shot A", "seed": 4, "cut": True, "new_scene": True, "disabled": True},
                {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "new_scene": True,
                 "source_take": "ts-c1", "audio_source_take": "ts-caudio"},
                {"id": "c3", "frames": 24, "prompt": "Hold", "seed": 3, "cut": True, "new_scene": True,
                 "freeze": {"source_take": "ts-c1", "source_frame": 0, "frames": 24}},
            ],
        }
        parsed_take = timeline.parse(json.dumps(doc_take))
        manifest = {
            "segments": [
                {"index": 1, "created": "ts-c1", "timeline": {"box": "c1"}},
                {"index": 2, "created": "ts-caudio", "timeline": {"box": "c_audio"}},
            ]
        }
        self.assertEqual(timeline.required_box_indices(parsed_take, manifest=manifest), {0, 1, 2, 3})
        reasons_take = timeline.disabled_prerequisite_reasons(parsed_take, manifest=manifest)
        self.assertIn(0, reasons_take)
        self.assertIn(1, reasons_take)
        self.assertIn("audio_source_take", reasons_take[1])

    def test_deleted_box_manifest_segment_does_not_fallback_positionally(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c_unrelated_disabled", "frames": 39, "prompt": "Shot 1", "seed": 1, "disabled": True},
                {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "new_scene": True,
                 "source_take": "ts-deleted"},
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        # Manifest segment at index=1 belonged to a deleted box "c_deleted" — must NOT map to index 0!
        manifest = {
            "segments": [
                {"index": 1, "created": "ts-deleted", "timeline": {"box": "c_deleted"}},
            ]
        }
        self.assertEqual(timeline.required_box_indices(parsed, manifest=manifest), {1})
        self.assertEqual(timeline.disabled_prerequisite_reasons(parsed, manifest=manifest), {})

    def test_cycles_self_references_all_disabled_and_layout_key_invariance(self):
        # Self-reference and mutual cycle via source_take must terminate cleanly
        doc_cycle = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "S1", "seed": 1, "disabled": True, "source_take": "c2"},
                {"id": "c2", "frames": 39, "prompt": "S2", "seed": 2, "cut": True, "new_scene": True, "disabled": True, "source_take": "c1"},
                {"id": "c3", "frames": 39, "prompt": "S3", "seed": 3, "cut": True, "new_scene": True, "source_take": "c1", "audio_source_take": "c3"},
            ],
        }
        parsed_cycle = timeline.parse(json.dumps(doc_cycle))
        self.assertEqual(timeline.required_box_indices(parsed_cycle), {0, 1, 2})

        # All-disabled timeline
        doc_all_dis = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "S1", "seed": 1, "disabled": True},
                {"id": "c2", "frames": 39, "prompt": "S2", "seed": 2, "cut": True, "disabled": True},
            ],
        }
        parsed_all_dis = timeline.parse(json.dumps(doc_all_dis))
        self.assertEqual(timeline.required_box_indices(parsed_all_dis), set())
        self.assertEqual(timeline.disabled_prerequisite_reasons(parsed_all_dis), {})

        # layout_key() invariance when toggling disabled
        doc_en = {
            "version": 1,
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "S1", "seed": 1},
                {"id": "c2", "frames": 34, "prompt": "S2", "seed": 2, "cut": False},
            ],
        }
        doc_dis = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "S1", "seed": 1, "disabled": True},
                {"id": "c2", "frames": 34, "prompt": "S2", "seed": 2, "cut": False},
            ],
        }
        p_en = timeline.parse(json.dumps(doc_en))
        p_dis = timeline.parse(json.dumps(doc_dis))
        self.assertEqual(timeline.layout_key(p_en, 0, 39), timeline.layout_key(p_dis, 0, 39))
        self.assertEqual(timeline.layout_key(p_en, 1, 39), timeline.layout_key(p_dis, 1, 39))

    def test_tracks_mode_closure_and_status_payload_rendered_flag(self):
        # Multi-track closure: gap breaks cut:false continuation, abutting preserves it, loop_to_start uses track priority
        doc_tracks = {
            "version": 1,
            "requires": ["clip-edits-1", "timeline-tracks-1"],
            "tracks": [{"id": "v1", "name": "V1", "type": "video"}, {"id": "v2", "name": "V2", "type": "video"}],
            "boxes": [
                {"id": "a1", "track": "v1", "start": 0, "frames": 39, "prompt": "A1", "seed": 1, "disabled": True},
                {"id": "a2", "track": "v1", "start": 39, "frames": 34, "prompt": "A2", "seed": 2, "cut": False},
                # Separated by a gap (start=100 != 73) on v1, so a3 is fresh and does NOT depend on a_gap
                {"id": "a_gap", "track": "v1", "start": 100, "frames": 39, "prompt": "Gap", "seed": 3, "cut": True, "disabled": True},
                {"id": "a3", "track": "v1", "start": 150, "frames": 39, "prompt": "A3", "seed": 4, "cut": True, "new_scene": True, "memory": "off"},
                # Higher-priority track v2 covering frame 0 (disabled) pulled in by loop_to_start on last clip
                {"id": "b1", "track": "v2", "start": 0, "frames": 39, "prompt": "B1", "seed": 5, "disabled": True},
                {"id": "b2", "track": "v2", "start": 150, "frames": 39, "prompt": "B2", "seed": 6, "cut": True, "new_scene": True, "memory": "off", "loop_to_start": True},
            ],
        }
        parsed = timeline.parse(json.dumps(doc_tracks))
        req = timeline.required_box_indices(parsed)
        self.assertIn(0, req)   # a1 required by a2 continuation
        self.assertNotIn(2, req)  # a_gap is standalone disabled
        self.assertIn(4, req)   # b1 required by b2 loop_to_start (higher priority track at frame 0)

        # status_payload emits rendered=True for fresh standalone disabled box, omits it when not done
        payload = timeline.status_payload(
            "seq", parsed, [], next_index=None, thumb=lambda _e: None, full_video=None, movie_seconds=0.0,
            done_indices={0, 1, 2, 3, 4, 5},
        )
        self.assertEqual(payload["boxes"][2]["status"], "disabled")
        self.assertTrue(payload["boxes"][2].get("rendered"))

        payload_unrendered = timeline.status_payload(
            "seq", parsed, [], next_index=None, thumb=lambda _e: None, full_video=None, movie_seconds=0.0,
            done_indices={0, 1, 3, 4, 5},
        )
        self.assertEqual(payload_unrendered["boxes"][2]["status"], "disabled")
        self.assertNotIn("rendered", payload_unrendered["boxes"][2])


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
            self.assertFalse(by_before["c3"].rendered)

    def test_bridges_states_marks_fresh_rendered_disabled_adjacent_bridge(self):
        with tempfile.TemporaryDirectory() as folder:
            doc = {
                "version": 1,
                "requires": ["clip-edits-1"],
                "boxes": [
                    {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1},
                    {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "disabled": True},
                ],
                "bridges": [
                    {"before": "c2", "frames": 29, "seed": 5, "prompt": "Bridge 1-2", "mode": "insert"},
                ],
            }
            parsed = timeline.parse(json.dumps(doc))
            seg1 = _touch_segment(folder, 1, "c1")
            seg2 = _touch_segment(folder, 2, "c2")
            br_stem = "bridge_c2"
            with open(os.path.join(folder, br_stem + ".safetensors"), "wb") as f:
                f.write(b"lat")
            with open(os.path.join(folder, br_stem + ".mp4"), "wb") as f:
                f.write(b"mp4")
            br_key = bridges.key(parsed, parsed.bridges[0], KNOWN, folder=folder, manifest={"segments": [seg1, seg2], "bridges": []})
            br_entry = {
                "box": "c2",
                "stem": br_stem,
                "created": "t-br",
                "video": {"file": br_stem + ".mp4", "frames": 29, "fps": 24},
                "timeline": {
                    "layout": br_key["layout"],
                    "settings": br_key["settings"],
                    "from": bridges.link(folder, seg1),
                    "to": bridges.link(folder, seg2),
                },
            }
            manifest = {"segments": [seg1, seg2], "bridges": [br_entry]}
            found = bridges.states(folder, parsed, manifest, {0, 1}, KNOWN)
            self.assertEqual(found[0].status, "disabled")
            self.assertTrue(found[0].rendered)
            item = timeline_node._bridge_item("seq", found[0], folder=folder)
            self.assertEqual(item["status"], "disabled")
            self.assertTrue(item.get("rendered"))

    def test_replacement_candidates_skips_disabled_and_gates_on_required_boxes(self):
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
                    {"before": "c2", "mode": "replace", "left": 6, "right": 6, "seed": 5, "prompt": "Rep 1-2"},
                    {"before": "c3", "mode": "replace", "left": 6, "right": 6, "seed": 6, "prompt": "Rep 2-3"},
                ],
            }
            parsed = timeline.parse(json.dumps(doc))
            seg1 = _touch_segment(folder, 1, "c1")
            seg2 = _touch_segment(folder, 2, "c2")
            manifest = {"segments": [seg1, seg2], "bridges": []}
            # Compute matching review key for c2 so it reaches "pending" -> promoted to "next"
            reg_c2 = replacement.region_key(
                replacement.static_key(parsed, parsed.replacements[0], 39),
                bridges.link(folder, seg1),
                bridges.link(folder, seg2),
            )
            parsed.replacements[0]["review"] = reg_c2
            with mock.patch.object(replacement, "UNAVAILABLE", ""):
                found = replacement_candidates.states(folder, parsed, manifest, {0, 1}, KNOWN, 39)
            by_before = {s.bridge["before"]: s for s in found}
            self.assertEqual(by_before["c2"].status, "next")
            self.assertEqual(by_before["c3"].status, "disabled")
            self.assertEqual(replacement_candidates.active(found), {})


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

    def test_execute_preserves_explicit_render_layer_and_render_bridge_overrides(self):
        with tempfile.TemporaryDirectory() as folder:
            doc_layer = {
                "version": 1,
                "requires": ["clip-edits-1", "video-layers-1"],
                "render_layer": "l2",
                "boxes": [
                    {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1},
                    {
                        "id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "disabled": True,
                        "layers": [{"id": "l2", "prompt": "Alt 2", "seed": 20}],
                        "switch": {"fade": 0, "cuts": [{"at": 15, "to": "l2"}]},
                    },
                ],
            }
            manifest = {
                "segments": [_touch_segment(folder, 1, "c1"), _touch_segment(folder, 2, "c2")],
                "bridges": [],
                "layers": [],
            }
            layer_calls = []

            def fake_layer(cls_self, chosen, *args, **kwargs):
                layer_calls.append(chosen.layer["id"])
                return ("LAYER", chosen.layer["id"])

            with (
                mock.patch.object(timeline_node.store, "sequence_dir", return_value=folder),
                mock.patch.object(timeline_node, "saved_manifest", return_value=manifest),
                mock.patch.object(timeline_node.H3C_Timeline, "layer", new=classmethod(fake_layer)),
            ):
                res = timeline_node.H3C_Timeline.execute(
                    name="seq", timeline=json.dumps(doc_layer), clip=object(), vae=object(), audio_vae=object(),
                    width=512, height=512, context_frames=39, carry_audio=True, ref_image_size=512,
                )
            self.assertEqual(res, ("LAYER", "l2"))
            self.assertEqual(layer_calls, ["l2"])

            doc_bridge = {
                "version": 1,
                "requires": ["clip-edits-1"],
                "render_bridge": "c2",
                "boxes": [
                    {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1},
                    {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "disabled": True},
                ],
                "bridges": [
                    {"before": "c2", "frames": 29, "seed": 5, "prompt": "Bridge 1-2", "mode": "insert"},
                ],
            }
            bridge_calls = []

            def fake_bridge(cls_self, chosen, *args, **kwargs):
                bridge_calls.append(chosen.bridge["before"])
                return ("BRIDGE", chosen.bridge["before"])

            with (
                mock.patch.object(timeline_node.store, "sequence_dir", return_value=folder),
                mock.patch.object(timeline_node, "saved_manifest", return_value=manifest),
                mock.patch.object(timeline_node.H3C_Timeline, "bridge", new=classmethod(fake_bridge)),
            ):
                res_br = timeline_node.H3C_Timeline.execute(
                    name="seq", timeline=json.dumps(doc_bridge), clip=object(), vae=object(), audio_vae=object(),
                    width=512, height=512, context_frames=39, carry_audio=True, ref_image_size=512,
                )
            self.assertEqual(res_br, ("BRIDGE", "c2"))
            self.assertEqual(bridge_calls, ["c2"])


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
                    {"id": "c_mid", "frames": 39, "prompt": "Shot Mid", "seed": 9, "cut": True, "new_scene": True},
                    {
                        "id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "new_scene": True,
                        "memory": "selected", "memories": [{"box": "c1", "frame": 0}],
                    },
                ],
                "bridges": [
                    {"before": "c_mid", "frames": 29, "seed": 5, "prompt": "Bridge 1-mid", "mode": "insert"},
                ],
            }
            parsed = timeline.parse(json.dumps(doc))
            manifest = {"segments": [], "bridges": [], "layers": []}
            with mock.patch.object(batch_plan.store, "load_manifest", return_value=manifest), \
                 mock.patch.object(batch_plan.store, "align", return_value=False):
                plan = batch_plan.inspect(folder, parsed, KNOWN)
            step_ids = [(s["kind"], s["id"]) for s in plan["steps"]]
            self.assertEqual(step_ids, [("box", "c1"), ("box", "c_mid"), ("box", "c2")])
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
                {"id": "c_mid", "frames": 39, "prompt": "Shot Mid", "seed": 9, "cut": True, "new_scene": True},
                {
                    "id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "new_scene": True,
                    "memory": "selected", "memories": [{"box": "c1", "frame": 0}],
                },
            ],
            "bridges": [
                {"before": "c_mid", "frames": 29, "seed": 5, "prompt": "Bridge 1-mid", "mode": "insert"},
            ],
        }
        project = self._make_project(doc)
        native = {
            "ok": True,
            "boxes": [
                {"id": "c1", "status": "next", "disabled_prerequisite": True},
                {"id": "c_mid", "status": "pending"},
                {"id": "c2", "status": "pending"},
            ],
            "bridges": [],
            "unit_evidence": {},
        }
        planner = self._make_planner(project, native)
        plan = planner.plan(project, {"kind": "all"})
        self.assertEqual([u["id"] for u in plan["units"]], ["box:c1", "box:c_mid", "box:c2"])
        u_c1 = plan["units"][0]
        self.assertTrue(u_c1["prerequisite_only"])
        self.assertIn("memory", u_c1["prerequisite_reason"].lower())
        self.assertEqual([u["id"] for u in planning.media_units(plan["units"])], ["box:c_mid", "box:c2"])
        self.assertEqual(plan["total_frames"], 78)
        self.assertEqual(
            plan["splice_ranges"],
            [{"unit_id": "box:c_mid", "range": [0, 39]}, {"unit_id": "box:c2", "range": [39, 78]}],
        )

    def test_explicit_disabled_box_and_bridge_reuse_verify_unit_and_finalize_output_frames(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1},
                {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "disabled": True},
                {"id": "c3", "frames": 39, "prompt": "Shot 3", "seed": 3, "cut": True, "new_scene": True},
            ],
            "bridges": [
                {"before": "c3", "frames": 29, "seed": 6, "prompt": "Bridge 2-3", "mode": "insert"},
            ],
        }
        project = self._make_project(doc)
        # First compute planned input_sha256 for each unit under explicit bridge selection
        bootstrap_planner = self._make_planner(project, {"ok": True, "boxes": [], "bridges": [], "unit_evidence": {}})
        units_map = {
            u["id"]: u
            for u in bootstrap_planner._units(project, include_bridge_ids=("c3",))
        }
        self.assertTrue(units_map["box:c2"]["disabled"])
        self.assertEqual(units_map["box:c2"]["delta_frames"], 0)
        self.assertTrue(units_map["bridge:c3"]["disabled_endpoint"])
        self.assertEqual(units_map["bridge:c3"]["delta_frames"], 0)

        # Simulate all units freshly rendered (disabled box c2 & disabled-adjacent bridge c3 have rendered=True)
        evidence = {uid: f"ev-{uid}" for uid in units_map}
        blob_records = {
            f"{project['id']}:{uid}": {
                "id": f"{project['id']}:{uid}",
                "verified": True,
                "input_sha256": u["input_sha256"],
                "native_sha256": evidence[uid],
            }
            for uid, u in units_map.items()
        }
        native = {
            "ok": True,
            "boxes": [
                {"id": "c1", "status": "done", "video": {"file": {"filename": "c1.mp4", "type": "output"}, "frames": 39, "fps": 24}},
                {"id": "c2", "status": "disabled", "rendered": True, "video": {"file": {"filename": "c2.mp4", "type": "output"}, "frames": 39, "fps": 24}},
                {"id": "c3", "status": "done", "video": {"file": {"filename": "c3.mp4", "type": "output"}, "frames": 39, "fps": 24}},
            ],
            "bridges": [
                {"box": "c3", "mode": "insert", "status": "disabled", "rendered": True,
                 "video": {"file": {"filename": "br_c3.mp4", "type": "output"}, "frames": 29, "fps": 24}},
            ],
            "unit_evidence": evidence,
        }
        profiles = types.SimpleNamespace(
            get=lambda _p, _s: {"id": "prof"},
            prepare=lambda _prof, _seq, _auth, _res: {"fingerprint": project["prepared"]["fingerprint"]},
        )
        records = types.SimpleNamespace(get_blob_record=lambda _kind, key: blob_records.get(key))
        assets = types.SimpleNamespace(resolve=lambda *_a, **_k: [], records=records)
        planner = planning.Planner(profiles, assets, lambda _body: native)

        # Explicit bridge selection reuses rendered disabled box & disabled-adjacent bridge,
        # and splice_ranges / total_frames only include enabled boxes (c1 + c3 = 78f).
        plan = planner.plan(project, {"kind": "bridges", "ids": ["c3"]})
        by_id = {u["id"]: u for u in plan["units"]}
        self.assertEqual(by_id["box:c2"]["action"], "reuse")
        self.assertEqual(by_id["bridge:c3"]["action"], "reuse")
        self.assertEqual(plan["total_frames"], 78)
        self.assertEqual([r["unit_id"] for r in plan["splice_ranges"]], ["box:c1", "box:c3"])

        # artifacts._unit() succeeds for rendered disabled box & disabled-adjacent bridge
        with tempfile.TemporaryDirectory() as tmp_art:
            records.root = Path(tmp_art)
            art = artifacts.Artifacts(records, tmp_art)
            manifest = {
                "segments": [
                    {"index": 1, "timeline": {"box": "c1"}},
                    {"index": 2, "timeline": {"box": "c2"}},
                    {"index": 3, "timeline": {"box": "c3"}},
                ],
                "bridges": [{"box": "c3"}],
            }
            idx = art._index_metadata(native, manifest)
            desc_box = art._unit(project, by_id["box:c2"], native, idx)
            self.assertEqual(desc_box["unit_id"], "box:c2")
            desc_br = art._unit(project, by_id["bridge:c3"], native, idx)
            self.assertEqual(desc_br["unit_id"], "bridge:c3")

            # Unrendered disabled box/bridge (rendered omitted/False) fails with 409 native_media_stale
            native_stale = json.loads(json.dumps(native))
            native_stale["boxes"][1].pop("rendered")
            idx_stale = art._index_metadata(native_stale, manifest)
            with self.assertRaises(artifacts.APIError) as ctx_err:
                art._unit(project, by_id["box:c2"], native_stale, idx_stale)
            self.assertEqual(ctx_err.exception.code, "native_media_stale")

            # artifacts.finalize() snapshots all media_units and computes output_frames == plan["total_frames"] == 78
            captured_full = {}

            def fake_snapshot(_proj, _job, descriptor, expected_frames, kind):
                if kind == "full_video":
                    captured_full["descriptor"] = descriptor
                    captured_full["expected_frames"] = expected_frames
                return {"id": f"art-{kind}", "audio": None}

            fake_native = types.SimpleNamespace(
                status=lambda *_a, **_k: {"ok": True, "full_video": {"filename": "full.mp4", "type": "output"}}
            )
            job = {"id": "job-1", "revision": 1, "profile_sha256": "p-sha", "owner_token": "tok",
                   "selection": {"kind": "bridges", "ids": ["c3"]}, "plan": plan}
            with (
                mock.patch.object(art, "_sequence_folder", return_value=None),
                mock.patch.object(art, "_stat_fingerprint", return_value=None),
                mock.patch.object(art, "snapshot", side_effect=fake_snapshot),
                mock.patch.object(artifacts, "native_status", return_value=native),
                mock.patch.object(artifacts.store, "load_manifest", return_value=manifest),
                mock.patch.object(artifacts.nodes, "sequence_read_lock", return_value=mock.MagicMock(__enter__=lambda s: None, __exit__=lambda s, *a: None)),
                mock.patch.object(art, "_index_metadata", return_value=idx),
            ):
                art.finalize(project, job, fake_native)
            self.assertEqual(captured_full["descriptor"]["output_frames"], 78)
            self.assertEqual(captured_full["expected_frames"], 78)

    def test_use_take_and_reconcile_take_include_disabled_box_and_bridge(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 1},
                {"id": "c2", "frames": 39, "prompt": "Shot 2", "seed": 2, "cut": True, "disabled": True},
            ],
            "bridges": [
                {"before": "c2", "frames": 29, "seed": 5, "prompt": "Bridge 1-2", "mode": "insert"},
            ],
        }
        project = self._make_project(doc)
        planner = self._make_planner(project, {"ok": True, "boxes": [], "bridges": [], "unit_evidence": {}})
        # Without include_box_ids/include_bridge_ids, neither box:c2 nor bridge:c2 is in _units
        default_ids = {u["id"] for u in planner._units(project)}
        self.assertNotIn("box:c2", default_ids)
        self.assertNotIn("bridge:c2", default_ids)

        # Verify _reconcile_take resolves both box:c2 and bridge:c2 without StopIteration
        for kind, unit_id in (("box", "box:c2"), ("bridge", "bridge:c2")):
            saved_records = []
            records = types.SimpleNamespace(
                get_project=lambda _pid: project,
                put_blob_record=lambda _k, rec: saved_records.append(rec),
                finish_mutation=lambda _op_id, _b, _p: project,
            )
            assets = types.SimpleNamespace(roots={"output": Path("/tmp")}, records=records)
            svc = service.TimelineAPI(records, None, assets, planner=planner)
            chosen = {"id": "take_1", "box_id": "c2", "kind": kind, "folder": "takes/t1", "created": "t1", "proof": {"p": 1}}
            operation = {
                "id": "op_1",
                "project_id": project["id"],
                "state": "pending",
                "intent": {
                    "body": project["authored"],
                    "prepared": project["prepared"],
                    "chosen": chosen,
                    "before": {"manifest_sha256": "m1", "unit_evidence": {unit_id: "ev1"}},
                    "before_body": {},
                    "owner_token": "tok",
                    "unit_id": unit_id,
                },
            }
            fake_seq = types.SimpleNamespace(in_use=lambda _k, _b: {"entry": 1})
            with (
                mock.patch.object(svc, "_project_dto", side_effect=lambda p: p),
                mock.patch("h3_continuity.nodes.sequences_root", return_value="/tmp"),
                mock.patch("h3_continuity.store.sequence_dir", return_value="/tmp/seq"),
                mock.patch("h3_continuity.nodes.sequence_lock", return_value=mock.MagicMock(__enter__=lambda s: None, __exit__=lambda s, *a: None)),
                mock.patch("h3_continuity.takes._Sequence", return_value=fake_seq),
                mock.patch.object(service, "_take_identity", return_value={"p": 1}),
                mock.patch("h3_continuity.timeline_api.planning.native_status", return_value={"manifest_sha256": "m1", "unit_evidence": {unit_id: "ev2"}}),
            ):
                svc._reconcile_take(operation)
            self.assertEqual(len(saved_records), 1)
            self.assertEqual(saved_records[0]["id"], f"{project['id']}:{unit_id}")


if __name__ == "__main__":
    unittest.main()
