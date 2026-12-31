import copy
import json
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

for _mod_name in (
    "numpy",
    "torch",
    "torch.nn",
    "torch.nn.functional",
    "PIL",
    "PIL.Image",
    "av",
    "safetensors",
    "safetensors.torch",
    "jsonschema",
    "folder_paths",
    "comfy_extras",
    "comfy_extras.nodes_audio",
    "comfy",
    "comfy.nested_tensor",
    "comfy_execution",
    "comfy_execution.graph_utils",
    "aiohttp",
    "yaml",
):
    if _mod_name not in sys.modules:
        try:
            __import__(_mod_name)
        except ImportError:
            _stub = types.ModuleType(_mod_name)
            sys.modules[_mod_name] = _stub
if "comfy_execution" in sys.modules and "comfy_execution.graph_utils" in sys.modules:
    sys.modules["comfy_execution"].graph_utils = sys.modules["comfy_execution.graph_utils"]
    if not hasattr(sys.modules["comfy_execution.graph_utils"], "ExecutionBlocker"):
        sys.modules["comfy_execution.graph_utils"].ExecutionBlocker = object
    if not hasattr(sys.modules["comfy_execution.graph_utils"], "is_link"):
        def _stub_is_link(value):
            return isinstance(value, (list, tuple)) and len(value) == 2 and isinstance(value[0], (str, int)) and isinstance(value[1], int)
        sys.modules["comfy_execution.graph_utils"].is_link = _stub_is_link
if "comfy" in sys.modules and "comfy.nested_tensor" in sys.modules:
    sys.modules["comfy"].nested_tensor = sys.modules["comfy.nested_tensor"]
if "comfy_extras" in sys.modules and "comfy_extras.nodes_audio" in sys.modules:
    sys.modules["comfy_extras"].nodes_audio = sys.modules["comfy_extras.nodes_audio"]
    if not hasattr(sys.modules["comfy_extras.nodes_audio"], "load"):
        sys.modules["comfy_extras.nodes_audio"].load = None
if "numpy" in sys.modules and not hasattr(sys.modules["numpy"], "array"):
    class _StubNdArray:
        def __sub__(self, other):
            return self
        def __mul__(self, other):
            return self
        def __truediv__(self, other):
            return self
        def __itruediv__(self, other):
            return self
        def __setitem__(self, key, value):
            pass
        def sum(self):
            return 1.0

    sys.modules["numpy"].array = lambda *a, **kw: _StubNdArray()
    sys.modules["numpy"].arange = lambda *a, **kw: _StubNdArray()
    sys.modules["numpy"].zeros = lambda *a, **kw: _StubNdArray()
    sys.modules["numpy"].kaiser = lambda *a, **kw: _StubNdArray()
    sys.modules["numpy"].sinc = lambda *a, **kw: _StubNdArray()
    sys.modules["numpy"].float32 = float
    sys.modules["numpy"].float64 = float
    sys.modules["numpy"].ndarray = _StubNdArray
    sys.modules["numpy"].linalg = types.SimpleNamespace(inv=lambda x: x)
    sys.modules["torch"].nn = sys.modules["torch.nn"]
if "torch" in sys.modules and not hasattr(sys.modules["torch"], "Tensor"):
    sys.modules["torch"].Tensor = object
    sys.modules["torch"].tensor = lambda *a, **kw: None
    sys.modules["torch"].float32 = float
if "torch.nn" in sys.modules and "torch.nn.functional" in sys.modules and not hasattr(sys.modules["torch.nn"], "functional"):
    sys.modules["torch.nn"].functional = sys.modules["torch.nn.functional"]
if "PIL" in sys.modules and "PIL.Image" in sys.modules and not hasattr(sys.modules["PIL"], "Image"):
    sys.modules["PIL"].Image = sys.modules["PIL.Image"]
if "safetensors" in sys.modules and not hasattr(sys.modules["safetensors"], "safe_open"):
    sys.modules["safetensors"].safe_open = None
    sys.modules["safetensors"].SafetensorError = Exception
if "safetensors.torch" in sys.modules and not hasattr(sys.modules["safetensors.torch"], "save_file"):
    sys.modules["safetensors.torch"].save_file = None
    sys.modules["safetensors.torch"].load_file = None
if "jsonschema" in sys.modules and not hasattr(sys.modules["jsonschema"], "Draft202012Validator"):
    class _StubValidator:
        def __init__(self, *args, **kwargs):
            pass
        def iter_errors(self, *args, **kwargs):
            return []
    sys.modules["jsonschema"].Draft202012Validator = _StubValidator
if "aiohttp" in sys.modules and not hasattr(sys.modules["aiohttp"], "ClientError"):
    sys.modules["aiohttp"].ClientError = Exception

if "comfy_api" not in sys.modules:
    class _DummyIO:
        class ComfyNode:
            pass

        class Schema:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        class NodeOutput:
            def __init__(self, *args):
                self.args = args

        class _Slot:
            class Input:
                def __init__(self, *args, **kwargs):
                    pass

            class Output:
                def __init__(self, *args, **kwargs):
                    pass

        Model = _Slot
        Clip = _Slot
        String = _Slot
        Int = _Slot
        Float = _Slot
        Boolean = _Slot
        Image = _Slot
        Audio = _Slot
        Latent = _Slot
        Conditioning = _Slot
        Sigmas = _Slot
        Combo = _Slot

        @staticmethod
        def Custom(name):
            return _DummyIO._Slot

    _fake_comfy_api = types.ModuleType("comfy_api")
    _fake_comfy_latest = types.ModuleType("comfy_api.latest")
    _fake_comfy_latest.__path__ = []
    _fake_comfy_latest.io = _DummyIO
    _fake_comfy_latest.ui = types.SimpleNamespace()
    _fake_input_impl = types.ModuleType("comfy_api.latest._input_impl")
    _fake_input_impl.__path__ = []
    _fake_video_types = types.ModuleType("comfy_api.latest._input_impl.video_types")
    _fake_video_types.set_video_color_properties = None
    _fake_video_types.video_stream_color_space = None
    _fake_input_impl.video_types = _fake_video_types
    _fake_comfy_latest._input_impl = _fake_input_impl
    _fake_comfy_api.latest = _fake_comfy_latest
    sys.modules["comfy_api"] = _fake_comfy_api
    sys.modules["comfy_api.latest"] = _fake_comfy_latest
    sys.modules["comfy_api.latest._input_impl"] = _fake_input_impl
    sys.modules["comfy_api.latest._input_impl.video_types"] = _fake_video_types

from h3_continuity import run_record, timeline, vram_fit
from h3_continuity.timeline_api import profiles


def _make_fake_comfy_modules(lora_files: dict[str, str], *, load_delay: float = 0.0):
    """Build lightweight sys.modules stubs so nodes.py can be tested without torch/ComfyUI."""
    loaded_calls = []
    loaded_sds = []
    disk_loads = []

    class FakeModelPatcher:
        def __init__(self, tag="base", patches=None):
            self.tag = tag
            self.patches = list(patches or [])

        def clone(self):
            return FakeModelPatcher(f"{self.tag}:clone", list(self.patches))

    class FakeClip:
        def __init__(self, tag="clip", patches=None):
            self.tag = tag
            self.patches = list(patches or [])

        def clone(self):
            return FakeClip(f"{self.tag}:clone", list(self.patches))

    folder_paths = types.ModuleType("folder_paths")
    folder_paths.get_filename_list = lambda kind: sorted(lora_files.keys()) if kind == "loras" else []
    folder_paths.get_full_path = lambda kind, name: lora_files.get(name) if kind == "loras" else None
    folder_paths.get_full_path_or_raise = lambda kind, name: lora_files[name]

    comfy_utils = types.ModuleType("comfy.utils")

    def fake_load_torch_file(path, safe_load=True):
        if load_delay > 0.0:
            time.sleep(load_delay)
        disk_loads.append((path, safe_load))
        return {"path": path, "safe_load": safe_load, "load_index": len(disk_loads)}

    comfy_utils.load_torch_file = fake_load_torch_file

    comfy_sd = types.ModuleType("comfy.sd")

    def fake_load_lora_for_models(model, clip, lora, strength_model, strength_clip):
        loaded_calls.append((lora["path"], strength_model, strength_clip))
        loaded_sds.append(lora)
        new_model = model.clone() if hasattr(model, "clone") else model
        if hasattr(new_model, "patches"):
            new_model.patches.append((lora["path"], strength_model, strength_clip))
        new_clip = clip.clone() if (clip is not None and hasattr(clip, "clone")) else clip
        if new_clip is not None and hasattr(new_clip, "patches"):
            new_clip.patches.append((lora["path"], strength_model, strength_clip))
        return new_model, new_clip

    comfy_sd.load_lora_for_models = fake_load_lora_for_models

    comfy = types.ModuleType("comfy")
    comfy.utils = comfy_utils
    comfy.sd = comfy_sd
    comfy_nested = types.ModuleType("comfy.nested_tensor")
    comfy.nested_tensor = comfy_nested

    return {
        "folder_paths": folder_paths,
        "comfy": comfy,
        "comfy.utils": comfy_utils,
        "comfy.sd": comfy_sd,
        "comfy.nested_tensor": comfy_nested,
        "FakeModelPatcher": FakeModelPatcher,
        "FakeClip": FakeClip,
        "loaded_calls": loaded_calls,
        "loaded_sds": loaded_sds,
        "disk_loads": disk_loads,
    }


class TimelineClipLorasTest(unittest.TestCase):
    def test_existing_timeline_without_lora_overrides_is_unchanged(self):
        raw = json.dumps({
            "version": 1,
            "boxes": [{"id": "b1", "frames": 48, "seed": 42, "prompt": "Opening"}],
        })
        parsed = timeline.parse(raw)
        self.assertEqual(parsed.boxes[0].lora_overrides, [])
        key_before = timeline.layout_key(parsed, 0, context=15)
        self.assertEqual(timeline.active_lora_overrides(parsed.boxes[0].lora_overrides), [])
        # Re-parsing produces identical layout key.
        self.assertEqual(timeline.layout_key(timeline.parse(raw), 0, context=15), key_before)

    def test_lora_overrides_requires_clip_loras_1_feature_gate(self):
        raw = json.dumps({
            "version": 1,
            "boxes": [{
                "id": "b1",
                "frames": 48,
                "seed": 42,
                "prompt": "Opening",
                "lora_overrides": [{"name": "style.safetensors", "strength_model": 0.8}],
            }],
        })
        with self.assertRaisesRegex(ValueError, "clip-loras-1"):
            timeline.parse(raw)

    def test_lora_overrides_parse_and_layout_key_invalidation(self):
        base_doc = {
            "version": 1,
            "requires": ["clip-loras-1"],
            "boxes": [{"id": "b1", "frames": 48, "seed": 42, "prompt": "Opening"}],
        }
        base_key = timeline.layout_key(timeline.parse(json.dumps(base_doc)), 0, context=15)

        with_disabled = copy.deepcopy(base_doc)
        with_disabled["boxes"][0]["lora_overrides"] = [
            {"name": "style.safetensors", "strength_model": 0.8, "enabled": False},
        ]
        parsed_disabled = timeline.parse(json.dumps(with_disabled))
        self.assertEqual(len(parsed_disabled.boxes[0].lora_overrides), 1)
        self.assertEqual(timeline.active_lora_overrides(parsed_disabled.boxes[0].lora_overrides), [])
        self.assertEqual(timeline.layout_key(parsed_disabled, 0, context=15), base_key)

        with_active = copy.deepcopy(base_doc)
        with_active["boxes"][0]["lora_overrides"] = [
            {"name": "style.safetensors", "strength_model": 0.8, "strength_clip": 0.5, "enabled": True},
            {"name": "skip.safetensors", "strength_model": 1.0, "enabled": False},
            {"name": "motion.safetensors", "strength_model": 0.6},
        ]
        parsed_active = timeline.parse(json.dumps(with_active))
        active = timeline.active_lora_overrides(parsed_active.boxes[0].lora_overrides)
        self.assertEqual(
            active,
            [
                {"name": "style.safetensors", "strength_model": 0.8, "strength_clip": 0.5, "enabled": True},
                {"name": "motion.safetensors", "strength_model": 0.6, "enabled": True},
            ],
        )
        active_key = timeline.layout_key(parsed_active, 0, context=15)
        self.assertNotEqual(active_key, base_key)

    def test_lora_overrides_validation_rejects_malformed_entries(self):
        bad_cases = [
            "not-a-list",
            [{"name": "", "strength_model": 1.0}],
            [{"name": "a.safetensors", "strength_model": "bad"}],
            [{"name": "a.safetensors", "strength_model": 1.0, "strength_clip": True}],
            [{"name": "a.safetensors", "strength_model": 1.0, "enabled": "yes"}],
        ]
        for bad in bad_cases:
            doc = {
                "version": 1,
                "requires": ["clip-loras-1"],
                "boxes": [{"id": "b1", "frames": 48, "seed": 1, "prompt": "x", "lora_overrides": bad}],
            }
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad!r}"):
                timeline.parse(json.dumps(doc))


class ClipLoraRouterLogicTest(unittest.TestCase):
    def _load_apply_clip_loras(self, env):
        """Import apply_clip_loras with stubbed comfy modules."""
        patch_modules = {
            "folder_paths": env["folder_paths"],
            "comfy": env["comfy"],
            "comfy.utils": env["comfy.utils"],
            "comfy.sd": env["comfy.sd"],
            "comfy.nested_tensor": env["comfy.nested_tensor"],
        }
        h3_pkg = sys.modules.get("h3_continuity")
        saved_nodes = sys.modules.pop("h3_continuity.nodes", None)
        saved_nodes_attr = getattr(h3_pkg, "nodes", None) if h3_pkg is not None else None
        try:
            with mock.patch.dict(sys.modules, patch_modules):
                import h3_continuity.nodes as nodes_mod
                return nodes_mod
        finally:
            if saved_nodes is not None:
                sys.modules["h3_continuity.nodes"] = saved_nodes
            else:
                sys.modules.pop("h3_continuity.nodes", None)
            if h3_pkg is not None:
                if saved_nodes_attr is not None:
                    h3_pkg.nodes = saved_nodes_attr
                elif hasattr(h3_pkg, "nodes"):
                    delattr(h3_pkg, "nodes")

    def test_apply_clip_loras_order_continuation_and_non_mutation(self):
        env = _make_fake_comfy_modules({
            "stack_a.safetensors": "/loras/stack_a.safetensors",
            "clip_b.safetensors": "/loras/clip_b.safetensors",
            "clip_c.safetensors": "/loras/clip_c.safetensors",
        })
        nodes_mod = self._load_apply_clip_loras(env)
        base_model = env["FakeModelPatcher"]("base")
        cont_model = env["FakeModelPatcher"]("cont")
        base_clip = env["FakeClip"]("clip")

        segment = types.SimpleNamespace(
            carried_video=object(),
            lora_overrides=[
                {"name": "clip_b.safetensors", "strength_model": 0.75, "strength_clip": 0.4},
                {"name": "clip_c.safetensors", "strength_model": 0.5},
            ],
        )
        stack = [("stack_a.safetensors", 0.9, 0.2)]

        with mock.patch.dict(sys.modules, {
            "folder_paths": env["folder_paths"],
            "comfy": env["comfy"],
            "comfy.utils": env["comfy.utils"],
            "comfy.sd": env["comfy.sd"],
        }):
            out_model, out_clip = nodes_mod.apply_clip_loras(
                base_model,
                base_clip,
                segment,
                continuation_model=cont_model,
                lora_stack=stack,
            )

        # Continuation model selected, base and continuation models NOT mutated.
        self.assertEqual(base_model.patches, [])
        self.assertEqual(cont_model.patches, [])
        self.assertEqual(base_clip.patches, [])
        self.assertTrue(out_model.tag.startswith("cont:"))
        self.assertEqual(
            env["loaded_calls"],
            [
                ("/loras/stack_a.safetensors", 0.9, 0.2),
                ("/loras/clip_b.safetensors", 0.75, 0.4),
                ("/loras/clip_c.safetensors", 0.5, 0.0),
            ],
        )
        self.assertEqual(len(out_model.patches), 3)
        self.assertEqual(len(out_clip.patches), 3)

    def test_apply_clip_loras_missing_file_raises_value_error(self):
        env = _make_fake_comfy_modules({})
        nodes_mod = self._load_apply_clip_loras(env)
        base_model = env["FakeModelPatcher"]("base")
        segment = types.SimpleNamespace(
            continues=False,
            lora_overrides=[{"name": "missing.safetensors", "strength_model": 1.0}],
        )
        with mock.patch.dict(sys.modules, {
            "folder_paths": env["folder_paths"],
            "comfy": env["comfy"],
            "comfy.utils": env["comfy.utils"],
            "comfy.sd": env["comfy.sd"],
        }):
            with self.assertRaisesRegex(ValueError, "missing.safetensors"):
                nodes_mod.apply_clip_loras(base_model, None, segment)
        self.assertEqual(env["disk_loads"], [])

    def test_apply_clip_loras_cache_reuses_state_dicts_across_clips(self):
        env = _make_fake_comfy_modules({
            "stack_a.safetensors": "/loras/stack_a.safetensors",
            "char_a.safetensors": "/loras/char_a.safetensors",
            "char_b.safetensors": "/loras/char_b.safetensors",
        })
        nodes_mod = self._load_apply_clip_loras(env)
        nodes_mod.clear_clip_lora_cache()
        base_model = env["FakeModelPatcher"]("base")
        cont_model = env["FakeModelPatcher"]("cont")
        base_clip = env["FakeClip"]("clip")
        stack = [("stack_a.safetensors", 0.8, 0.2)]
        segments = [
            types.SimpleNamespace(carried_video=None, lora_overrides=[{"name": "char_a.safetensors", "strength_model": 0.7}]),
            types.SimpleNamespace(carried_video=object(), lora_overrides=[{"name": "char_b.safetensors", "strength_model": 0.6}]),
            types.SimpleNamespace(carried_video=object(), lora_overrides=[{"name": "char_a.safetensors", "strength_model": 0.5}]),
            types.SimpleNamespace(carried_video=object(), lora_overrides=[{"name": "char_b.safetensors", "strength_model": 0.4}]),
        ]
        patch_mods = {
            "folder_paths": env["folder_paths"],
            "comfy": env["comfy"],
            "comfy.utils": env["comfy.utils"],
            "comfy.sd": env["comfy.sd"],
        }
        with mock.patch.dict(sys.modules, patch_mods):
            for seg in segments:
                nodes_mod.apply_clip_loras(
                    base_model, base_clip, seg, continuation_model=cont_model, lora_stack=stack
                )

        # 4 clips x 2 LoRAs = 8 patches, but only 3 unique disk loads.
        self.assertEqual(len(env["loaded_calls"]), 8)
        self.assertEqual(len(env["disk_loads"]), 3)
        self.assertEqual(base_model.patches, [])
        self.assertEqual(cont_model.patches, [])
        self.assertEqual(base_clip.patches, [])
        # Exact same cached dict object reused for stack_a across clips 0 and 2.
        self.assertIs(env["loaded_sds"][0], env["loaded_sds"][4])
        # Exact same cached dict object reused for char_a across clips 0 and 2.
        self.assertIs(env["loaded_sds"][1], env["loaded_sds"][5])

        # Clearing the cache forces fresh disk loads on subsequent clip.
        nodes_mod.clear_clip_lora_cache()
        with mock.patch.dict(sys.modules, patch_mods):
            nodes_mod.apply_clip_loras(
                base_model, base_clip, segments[0], continuation_model=cont_model, lora_stack=stack
            )
        self.assertEqual(len(env["disk_loads"]), 5)
        self.assertIsNot(env["loaded_sds"][0], env["loaded_sds"][8])

    def test_apply_clip_loras_cache_invalidates_on_file_size_and_mtime_change(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lora_file = Path(tmpdir) / "style.safetensors"
            lora_file.write_bytes(b"v1-data")
            env = _make_fake_comfy_modules({"style.safetensors": str(lora_file)})
            nodes_mod = self._load_apply_clip_loras(env)
            nodes_mod.clear_clip_lora_cache()
            base_model = env["FakeModelPatcher"]("base")
            segment = types.SimpleNamespace(
                carried_video=None,
                lora_overrides=[{"name": "style.safetensors", "strength_model": 0.8}],
            )
            patch_mods = {
                "folder_paths": env["folder_paths"],
                "comfy": env["comfy"],
                "comfy.utils": env["comfy.utils"],
                "comfy.sd": env["comfy.sd"],
            }
            with mock.patch.dict(sys.modules, patch_mods):
                # Initial load + cache hit.
                nodes_mod.apply_clip_loras(base_model, None, segment)
                nodes_mod.apply_clip_loras(base_model, None, segment)
                self.assertEqual(len(env["disk_loads"]), 1)
                self.assertIs(env["loaded_sds"][0], env["loaded_sds"][1])

                # Change file size -> must invalidate and reload.
                lora_file.write_bytes(b"v2-longer-data")
                nodes_mod.apply_clip_loras(base_model, None, segment)
                self.assertEqual(len(env["disk_loads"]), 2)
                self.assertIsNot(env["loaded_sds"][1], env["loaded_sds"][2])
                self.assertEqual(len(nodes_mod._CLIP_LORA_CACHE), 1)

                # Keep exact same file size, bump mtime_ns -> must invalidate and reload.
                st_before = os.stat(lora_file)
                lora_file.write_bytes(b"v3-longer-data")
                os.utime(lora_file, ns=(st_before.st_atime_ns, st_before.st_mtime_ns + 5_000_000))
                nodes_mod.apply_clip_loras(base_model, None, segment)
                self.assertEqual(len(env["disk_loads"]), 3)
                self.assertIsNot(env["loaded_sds"][2], env["loaded_sds"][3])
                self.assertEqual(len(nodes_mod._CLIP_LORA_CACHE), 1)

                # Atomic same-size replacement preserving mtime_ns -> st_ino/st_ctime_ns change must evict stale entry.
                st_v3 = os.stat(lora_file)
                tmp_replacement = lora_file.with_suffix(".tmp")
                tmp_replacement.write_bytes(b"v4-longer-data")
                os.utime(tmp_replacement, ns=(st_v3.st_atime_ns, st_v3.st_mtime_ns))
                os.replace(tmp_replacement, lora_file)
                nodes_mod.apply_clip_loras(base_model, None, segment)
                self.assertEqual(len(env["disk_loads"]), 4)
                self.assertIsNot(env["loaded_sds"][3], env["loaded_sds"][4])
                self.assertEqual(len(nodes_mod._CLIP_LORA_CACHE), 1)

                # Key changes when st_ctime_ns or st_ino changes even with identical st_mtime_ns and st_size.
                base_st = types.SimpleNamespace(st_mtime_ns=10, st_ctime_ns=20, st_size=14, st_ino=30)
                ctime_st = types.SimpleNamespace(st_mtime_ns=10, st_ctime_ns=21, st_size=14, st_ino=30)
                ino_st = types.SimpleNamespace(st_mtime_ns=10, st_ctime_ns=20, st_size=14, st_ino=31)
                with mock.patch.object(os, "stat", return_value=base_st):
                    k_base = nodes_mod._clip_lora_cache_key(str(lora_file))
                with mock.patch.object(os, "stat", return_value=ctime_st):
                    k_ctime = nodes_mod._clip_lora_cache_key(str(lora_file))
                with mock.patch.object(os, "stat", return_value=ino_st):
                    k_ino = nodes_mod._clip_lora_cache_key(str(lora_file))
                self.assertEqual(len(k_base), 5)
                self.assertNotEqual(k_base, k_ctime)
                self.assertNotEqual(k_base, k_ino)

    def test_apply_clip_loras_cache_lru_eviction_at_capacity(self):
        env = _make_fake_comfy_modules({
            "a.safetensors": "/loras/a.safetensors",
            "b.safetensors": "/loras/b.safetensors",
            "c.safetensors": "/loras/c.safetensors",
        })
        nodes_mod = self._load_apply_clip_loras(env)
        nodes_mod.clear_clip_lora_cache()
        base_model = env["FakeModelPatcher"]("base")
        patch_mods = {
            "folder_paths": env["folder_paths"],
            "comfy": env["comfy"],
            "comfy.utils": env["comfy.utils"],
            "comfy.sd": env["comfy.sd"],
        }

        def _seg(name):
            return types.SimpleNamespace(
                carried_video=None,
                lora_overrides=[{"name": name, "strength_model": 0.5}],
            )

        with mock.patch.object(nodes_mod, "_CLIP_LORA_CACHE_MAX", 2), mock.patch.dict(sys.modules, patch_mods):
            # Fill cache: [a, b]
            nodes_mod.apply_clip_loras(base_model, None, _seg("a.safetensors"))
            nodes_mod.apply_clip_loras(base_model, None, _seg("b.safetensors"))
            self.assertEqual(len(env["disk_loads"]), 2)
            self.assertEqual(len(nodes_mod._CLIP_LORA_CACHE), 2)

            # Touch 'a' so 'b' becomes least recently used: [b, a]
            nodes_mod.apply_clip_loras(base_model, None, _seg("a.safetensors"))
            self.assertEqual(len(env["disk_loads"]), 2)

            # Insert 'c' -> evicts 'b', leaving [a, c]
            nodes_mod.apply_clip_loras(base_model, None, _seg("c.safetensors"))
            self.assertEqual(len(env["disk_loads"]), 3)
            self.assertEqual(len(nodes_mod._CLIP_LORA_CACHE), 2)

            # 'a' is still cached (hit).
            nodes_mod.apply_clip_loras(base_model, None, _seg("a.safetensors"))
            self.assertEqual(len(env["disk_loads"]), 3)

            # 'b' was evicted (miss -> reload).
            nodes_mod.apply_clip_loras(base_model, None, _seg("b.safetensors"))
            self.assertEqual(len(env["disk_loads"]), 4)
            self.assertEqual(len(nodes_mod._CLIP_LORA_CACHE), 2)

    def test_apply_clip_loras_20_clip_batch_benchmark(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lora_names = [
                "shared_style.safetensors",
                "shared_motion.safetensors",
                "char_hero.safetensors",
                "char_villain.safetensors",
                "env_rain.safetensors",
            ]
            lora_files = {}
            for name in lora_names:
                p = Path(tmpdir) / name
                p.write_bytes(f"weights:{name}".encode("utf-8"))
                lora_files[name] = str(p)

            lora_stack = [
                ("shared_style.safetensors", 0.85, 0.25),
                ("shared_motion.safetensors", 0.65, 0.0),
            ]
            recurring_overrides = [
                "char_hero.safetensors",
                "char_villain.safetensors",
                "env_rain.safetensors",
            ]
            segments = [
                types.SimpleNamespace(
                    carried_video=None if idx == 0 else object(),
                    lora_overrides=[
                        {"name": recurring_overrides[idx % len(recurring_overrides)], "strength_model": 0.7}
                    ],
                )
                for idx in range(20)
            ]

            # Uncached baseline (simulating pre-cache behavior by clearing cache before each clip).
            env_before = _make_fake_comfy_modules(lora_files, load_delay=0.002)
            nodes_mod = self._load_apply_clip_loras(env_before)
            base_model = env_before["FakeModelPatcher"]("base")
            cont_model = env_before["FakeModelPatcher"]("cont")
            base_clip = env_before["FakeClip"]("clip")
            t0 = time.perf_counter()
            with mock.patch.dict(sys.modules, {
                "folder_paths": env_before["folder_paths"],
                "comfy": env_before["comfy"],
                "comfy.utils": env_before["comfy.utils"],
                "comfy.sd": env_before["comfy.sd"],
            }):
                for seg in segments:
                    nodes_mod.clear_clip_lora_cache()
                    nodes_mod.apply_clip_loras(
                        base_model, base_clip, seg, continuation_model=cont_model, lora_stack=lora_stack
                    )
            uncached_elapsed = time.perf_counter() - t0
            uncached_loads = len(env_before["disk_loads"])

            # Cached run using bounded LRU cache across the 20-clip batch.
            env_after = _make_fake_comfy_modules(lora_files, load_delay=0.002)
            nodes_mod = self._load_apply_clip_loras(env_after)
            nodes_mod.clear_clip_lora_cache()
            base_model = env_after["FakeModelPatcher"]("base")
            cont_model = env_after["FakeModelPatcher"]("cont")
            base_clip = env_after["FakeClip"]("clip")
            t1 = time.perf_counter()
            with mock.patch.dict(sys.modules, {
                "folder_paths": env_after["folder_paths"],
                "comfy": env_after["comfy"],
                "comfy.utils": env_after["comfy.utils"],
                "comfy.sd": env_after["comfy.sd"],
            }):
                for seg in segments:
                    nodes_mod.apply_clip_loras(
                        base_model, base_clip, seg, continuation_model=cont_model, lora_stack=lora_stack
                    )
            cached_elapsed = time.perf_counter() - t1
            cached_loads = len(env_after["disk_loads"])

            # 20 clips x 3 LoRAs = 60 loads uncached -> 5 loads cached (1 per unique LoRA file).
            self.assertEqual(uncached_loads, 60)
            self.assertEqual(cached_loads, len(lora_names))
            self.assertEqual(env_before["loaded_calls"], env_after["loaded_calls"])
            self.assertLess(cached_elapsed, uncached_elapsed)

    def test_apply_clip_loras_skips_clip_only_entry_when_clip_is_none(self):
        env = _make_fake_comfy_modules({
            "clip_only.safetensors": "/loras/clip_only.safetensors",
            "model_and_clip.safetensors": "/loras/model_and_clip.safetensors",
        })
        nodes_mod = self._load_apply_clip_loras(env)
        nodes_mod.clear_clip_lora_cache()
        base_model = env["FakeModelPatcher"]("base")
        patch_mods = {
            "folder_paths": env["folder_paths"],
            "comfy": env["comfy"],
            "comfy.utils": env["comfy.utils"],
            "comfy.sd": env["comfy.sd"],
        }
        # CLIP-only override with clip=None must not resolve path, load from disk, or call load_lora_for_models.
        seg_clip_only = types.SimpleNamespace(
            carried_video=None,
            lora_overrides=[
                {"name": "clip_only.safetensors", "strength_model": 0.0, "strength_clip": 0.6},
                {"name": "missing_clip_only.safetensors", "strength_model": 0.0, "strength_clip": 0.5},
            ],
        )
        with mock.patch.dict(sys.modules, patch_mods):
            out_model, out_clip = nodes_mod.apply_clip_loras(base_model, None, seg_clip_only)
        self.assertIs(out_model, base_model)
        self.assertIsNone(out_clip)
        self.assertEqual(env["disk_loads"], [])
        self.assertEqual(env["loaded_calls"], [])

        # Mixed overrides with clip=None only load entries with non-zero strength_model.
        seg_mixed = types.SimpleNamespace(
            carried_video=None,
            lora_overrides=[
                {"name": "clip_only.safetensors", "strength_model": 0.0, "strength_clip": 0.6},
                {"name": "model_and_clip.safetensors", "strength_model": 0.7, "strength_clip": 0.4},
            ],
        )
        with mock.patch.dict(sys.modules, patch_mods):
            out_model, out_clip = nodes_mod.apply_clip_loras(base_model, None, seg_mixed)
        self.assertEqual(env["disk_loads"], [("/loras/model_and_clip.safetensors", True)])
        self.assertEqual(env["loaded_calls"], [("/loras/model_and_clip.safetensors", 0.7, 0.0)])
        self.assertIsNone(out_clip)
        self.assertEqual(base_model.patches, [])

    def test_apply_clip_loras_to_clip_patches_cloned_clip_and_reuses_lru_cache(self):
        env = _make_fake_comfy_modules({
            "char.safetensors": "/loras/char.safetensors",
            "model_only.safetensors": "/loras/model_only.safetensors",
        })
        nodes_mod = self._load_apply_clip_loras(env)
        nodes_mod.clear_clip_lora_cache()
        base_clip = env["FakeClip"]("shared_clip")
        base_model = env["FakeModelPatcher"]("base")
        patch_mods = {
            "folder_paths": env["folder_paths"],
            "comfy": env["comfy"],
            "comfy.utils": env["comfy.utils"],
            "comfy.sd": env["comfy.sd"],
        }

        def _encode_positive(clip_obj, prompt_text):
            return (prompt_text, tuple(clip_obj.patches))

        overrides_zero = [{"name": "char.safetensors", "strength_model": 0.8, "strength_clip": 0.0}]
        overrides_active = [
            {"name": "model_only.safetensors", "strength_model": 0.7},
            {"name": "char.safetensors", "strength_model": 0.8, "strength_clip": 0.45},
        ]
        with mock.patch.dict(sys.modules, patch_mods):
            clip_zero = nodes_mod.apply_clip_loras_to_clip(base_clip, overrides_zero)
            self.assertIs(clip_zero, base_clip)
            self.assertEqual(env["disk_loads"], [])

            clip_patched_1 = nodes_mod.apply_clip_loras_to_clip(base_clip, overrides_active)
            clip_patched_2 = nodes_mod.apply_clip_loras_to_clip(base_clip, overrides_active)
            # Downstream router using the same LoRA reuses the same LRU cache entry (no second disk load).
            seg = types.SimpleNamespace(carried_video=None, lora_overrides=overrides_active)
            nodes_mod.apply_clip_loras(base_model, None, seg)

        # Positive conditioning differs between strength_clip=0.0 and strength_clip=0.45.
        self.assertNotEqual(
            _encode_positive(clip_zero, "A portrait"),
            _encode_positive(clip_patched_1, "A portrait"),
        )
        # Shared upstream clip is never mutated.
        self.assertEqual(base_clip.patches, [])
        self.assertEqual(clip_patched_1.patches, [("/loras/char.safetensors", 0.0, 0.45)])
        self.assertEqual(clip_patched_2.patches, [("/loras/char.safetensors", 0.0, 0.45)])
        # char.safetensors loaded from disk exactly once across both H3C_Timeline calls and H3C_ClipLoraRouter.
        char_loads = [p for p, _ in env["disk_loads"] if p == "/loras/char.safetensors"]
        self.assertEqual(len(char_loads), 1)

    def test_clip_lora_router_execute_applies_seam_lora_only_on_continuing_when_positive(self):
        env = _make_fake_comfy_modules({
            "stack_a.safetensors": "/loras/stack_a.safetensors",
            "clip_b.safetensors": "/loras/clip_b.safetensors",
        })
        nodes_mod = self._load_apply_clip_loras(env)
        nodes_mod.clear_clip_lora_cache()
        base_model = env["FakeModelPatcher"]("base")
        cont_model = env["FakeModelPatcher"]("cont")
        base_clip = env["FakeClip"]("clip")

        seam_calls = []

        def fake_apply_seam(model, *, strength=1.0, seam_scoped=False, **_kw):
            seam_calls.append((model.tag, strength, seam_scoped))
            cloned = model.clone()
            cloned.patches.append(("__seam_lora__", strength, seam_scoped))
            if seam_scoped:
                cloned.wrapper = "h3c_seam_continuity_lora"
            return cloned

        fake_lc = types.ModuleType("h3_continuity.learned_continuity")
        fake_lc.apply_seam_continuity_lora = fake_apply_seam

        patch_mods = {
            "folder_paths": env["folder_paths"],
            "comfy": env["comfy"],
            "comfy.utils": env["comfy.utils"],
            "comfy.sd": env["comfy.sd"],
            "h3_continuity.learned_continuity": fake_lc,
        }

        fresh_seg = types.SimpleNamespace(carried_video=None, lora_overrides=[])
        cont_seg_empty = types.SimpleNamespace(carried_video=object(), lora_overrides=[])
        cont_seg_with_loras = types.SimpleNamespace(
            carried_video=object(),
            lora_overrides=[{"name": "clip_b.safetensors", "strength_model": 0.7, "strength_clip": 0.3}],
        )
        stack = [("stack_a.safetensors", 0.9, 0.2)]

        with mock.patch.dict(sys.modules, patch_mods), \
             mock.patch.object(sys.modules["h3_continuity"], "learned_continuity", fake_lc, create=True):
            # 1. Fresh segment with seam_lora_strength > 0 -> untouched, seam LoRA NOT called.
            out_fresh = nodes_mod.H3C_ClipLoraRouter.execute(
                base_model, fresh_seg, clip=base_clip, continuation_model=cont_model,
                seam_lora_strength=0.6, seam_lora_scoped=True,
            )
            self.assertIs(out_fresh.args[0], base_model)
            self.assertIs(out_fresh.args[1], base_clip)
            self.assertEqual(seam_calls, [])

            # 2. Continuing segment with seam_lora_strength == 0.0 -> untouched, seam LoRA NOT called.
            out_zero = nodes_mod.H3C_ClipLoraRouter.execute(
                base_model, cont_seg_empty, clip=base_clip, continuation_model=cont_model,
                seam_lora_strength=0.0, seam_lora_scoped=True,
            )
            self.assertIs(out_zero.args[0], cont_model)
            self.assertEqual(seam_calls, [])

            # 3. Continuing segment with seam_lora_strength > 0 and NO clip/stack LoRAs -> seam LoRA still applied.
            out_seam_only = nodes_mod.H3C_ClipLoraRouter.execute(
                base_model, cont_seg_empty, clip=base_clip, continuation_model=cont_model,
                seam_lora_strength=0.5, seam_lora_scoped=False,
            )
            self.assertEqual(seam_calls, [("cont", 0.5, False)])
            self.assertEqual(out_seam_only.args[0].patches, [("__seam_lora__", 0.5, False)])
            self.assertEqual(cont_model.patches, [])

            # 4. Continuing segment with seam_lora_scoped=False + lora_stack + lora_overrides -> seam applied FIRST.
            out_global = nodes_mod.H3C_ClipLoraRouter.execute(
                base_model, cont_seg_with_loras, clip=base_clip, continuation_model=cont_model,
                lora_stack=stack, seam_lora_strength=0.6, seam_lora_scoped=False,
            )
            self.assertEqual(
                out_global.args[0].patches,
                [
                    ("__seam_lora__", 0.6, False),
                    ("/loras/stack_a.safetensors", 0.9, 0.2),
                    ("/loras/clip_b.safetensors", 0.7, 0.3),
                ],
            )

            # 5. Continuing segment with seam_lora_scoped=True + lora_stack + lora_overrides -> composes without mutating base/cont.
            out_scoped = nodes_mod.H3C_ClipLoraRouter.execute(
                base_model, cont_seg_with_loras, clip=base_clip, continuation_model=cont_model,
                lora_stack=stack, seam_lora_strength=0.8, seam_lora_scoped=True,
            )
            self.assertEqual(
                out_scoped.args[0].patches,
                [
                    ("__seam_lora__", 0.8, True),
                    ("/loras/stack_a.safetensors", 0.9, 0.2),
                    ("/loras/clip_b.safetensors", 0.7, 0.3),
                ],
            )

        self.assertEqual(base_model.patches, [])
        self.assertEqual(cont_model.patches, [])
        self.assertEqual(base_clip.patches, [])

    def test_clip_lora_router_execute_applies_freenoise_and_stg_in_order(self):
        env = _make_fake_comfy_modules({
            "stack_a.safetensors": "/loras/stack_a.safetensors",
            "clip_b.safetensors": "/loras/clip_b.safetensors",
        })
        nodes_mod = self._load_apply_clip_loras(env)
        nodes_mod.clear_clip_lora_cache()
        base_model = env["FakeModelPatcher"]("base")
        cont_model = env["FakeModelPatcher"]("cont")
        base_clip = env["FakeClip"]("clip")

        freenoise_calls = []
        seam_calls = []
        stg_calls = []

        def fake_patch_freenoise(model, *, window_frames=0, **_kw):
            freenoise_calls.append((model.tag, window_frames))
            cloned = model.clone()
            cloned.patches.append(("__freenoise__", window_frames))
            return cloned

        def fake_apply_seam(model, *, strength=1.0, seam_scoped=False, **_kw):
            seam_calls.append((model.tag, strength, seam_scoped))
            cloned = model.clone()
            cloned.patches.append(("__seam_lora__", strength, seam_scoped))
            return cloned

        def fake_apply_stg(model, segment, *, stg_scale=0.0, stg_mode="context_contrast",
                           stg_blocks="28", stg_start=0.10, stg_end=0.38):
            stg_calls.append((model.tag, stg_scale, stg_mode, stg_blocks, stg_start, stg_end))
            if float(stg_scale or 0.0) <= 0.0:
                return model
            cloned = model.clone()
            cloned.patches.append(("__stg__", stg_scale, stg_mode, stg_blocks, stg_start, stg_end))
            return cloned

        fake_fn = types.ModuleType("h3_continuity.freenoise")
        fake_fn.patch_model_freenoise = fake_patch_freenoise
        fake_lc = types.ModuleType("h3_continuity.learned_continuity")
        fake_lc.apply_seam_continuity_lora = fake_apply_seam
        fake_stg = types.ModuleType("h3_continuity.continuity_stg")
        fake_stg.STG_MODES = ("context_contrast", "temporal_skip", "hybrid")
        fake_stg.apply_continuity_stg = fake_apply_stg

        patch_mods = {
            "folder_paths": env["folder_paths"],
            "comfy": env["comfy"],
            "comfy.utils": env["comfy.utils"],
            "comfy.sd": env["comfy.sd"],
            "h3_continuity.freenoise": fake_fn,
            "h3_continuity.learned_continuity": fake_lc,
            "h3_continuity.continuity_stg": fake_stg,
        }

        cont_seg_loras = types.SimpleNamespace(
            carried_video=object(),
            freenoise_window=39,
            lora_overrides=[{"name": "clip_b.safetensors", "strength_model": 0.7, "strength_clip": 0.3}],
        )
        cont_seg_no_loras = types.SimpleNamespace(
            carried_video=object(),
            freenoise_window=22,
            lora_overrides=[],
        )
        stack = [("stack_a.safetensors", 0.9, 0.2)]

        with mock.patch.dict(sys.modules, patch_mods), \
             mock.patch.object(sys.modules["h3_continuity"], "freenoise", fake_fn, create=True), \
             mock.patch.object(sys.modules["h3_continuity"], "learned_continuity", fake_lc, create=True), \
             mock.patch.object(sys.modules["h3_continuity"], "continuity_stg", fake_stg, create=True):
            # 1. Continuing segment with FreeNoise + seam LoRA + stack + clip LoRA + STG applies in exact order.
            out_full = nodes_mod.H3C_ClipLoraRouter.execute(
                base_model, cont_seg_loras, clip=base_clip, continuation_model=cont_model,
                lora_stack=stack, seam_lora_strength=0.6, seam_lora_scoped=True,
                stg_scale=1.1, stg_mode="hybrid", stg_blocks="24-28", stg_start=0.15, stg_end=0.45,
            )
            self.assertEqual(
                out_full.args[0].patches,
                [
                    ("__freenoise__", 39),
                    ("__seam_lora__", 0.6, True),
                    ("/loras/stack_a.safetensors", 0.9, 0.2),
                    ("/loras/clip_b.safetensors", 0.7, 0.3),
                    ("__stg__", 1.1, "hybrid", "24-28", 0.15, 0.45),
                ],
            )
            # 2. Continuing segment with NO LoRAs still applies FreeNoise and STG.
            out_no_lora = nodes_mod.H3C_ClipLoraRouter.execute(
                base_model, cont_seg_no_loras, clip=base_clip, continuation_model=cont_model,
                stg_scale=0.8, stg_mode="context_contrast", stg_blocks="28", stg_start=0.10, stg_end=0.38,
            )
            self.assertEqual(
                out_no_lora.args[0].patches,
                [
                    ("__freenoise__", 22),
                    ("__stg__", 0.8, "context_contrast", "28", 0.10, 0.38),
                ],
            )
            self.assertIs(out_no_lora.args[1], base_clip)
            # Shared upstream model/clip objects are never mutated.
            self.assertEqual(base_model.patches, [])
            self.assertEqual(cont_model.patches, [])
            self.assertEqual(base_clip.patches, [])

            # 3. validate_inputs mirrors H3C_ContinuationModel rules for stg_*.
            self.assertTrue(nodes_mod.H3C_ClipLoraRouter.validate_inputs(
                seam_lora_strength=0.0, seam_lora_scoped=False,
                stg_scale=1.1, stg_mode="hybrid", stg_start=0.10, stg_end=0.38,
            ))
            self.assertIsInstance(nodes_mod.H3C_ClipLoraRouter.validate_inputs(stg_scale=9.0), str)
            self.assertIsInstance(nodes_mod.H3C_ClipLoraRouter.validate_inputs(stg_mode="invalid_mode"), str)
            self.assertIsInstance(nodes_mod.H3C_ClipLoraRouter.validate_inputs(stg_start=-0.1), str)
            self.assertIsInstance(nodes_mod.H3C_ClipLoraRouter.validate_inputs(stg_end=1.5), str)


class RunRecordClipLorasTest(unittest.TestCase):
    def test_generation_records_router_stack_and_per_clip_overrides(self):
        prompt = {
            "0": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_clip.safetensors"}},
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "ltx_base.safetensors"}},
            "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "ltx_cont.safetensors"}},
            "3": {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {"model": ["1", 0], "lora_name": "base_stack.safetensors", "strength_model": 0.9},
            },
            "4": {
                "class_type": "H3C_ClipLoraRouter",
                "inputs": {
                    "model": ["3", 0],
                    "continuation_model": ["2", 0],
                    "segment": ["5", 0],
                },
            },
            "5": {"class_type": "H3C_Timeline", "inputs": {"clip": ["0", 0]}},
            "6": {"class_type": "H3C_SaveSegment", "inputs": {"model": ["4", 0]}},
        }
        gen_cut = run_record.generation(
            prompt,
            node_id="6",
            continues=False,
            lora_overrides=[
                {"name": "clip_style.safetensors", "strength_model": 0.7, "strength_clip": 0.3},
            ],
        )
        self.assertEqual(gen_cut["models"], ["ltx_base.safetensors"])
        self.assertEqual(
            gen_cut["loras"],
            [
                {"name": "base_stack.safetensors", "strength": 0.9},
                {"name": "clip_style.safetensors", "strength": 0.7, "strength_clip": 0.3},
            ],
        )

        gen_cont = run_record.generation(
            prompt,
            node_id="6",
            continues=True,
            lora_overrides=[{"name": "clip_style.safetensors", "strength_model": 0.7}],
        )
        self.assertEqual(gen_cont["models"], ["ltx_cont.safetensors"])
        self.assertEqual(
            gen_cont["loras"],
            [{"name": "clip_style.safetensors", "strength": 0.7}],
        )

    def test_generation_records_strength_clip_only_when_clip_applied(self):
        # Router without clip input and no H3C_Timeline with clip input -> omit strength_clip and drop clip-only.
        prompt_no_clip = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "ltx_base.safetensors"}},
            "4": {"class_type": "H3C_ClipLoraRouter", "inputs": {"model": ["1", 0], "segment": ["5", 0]}},
            "5": {"class_type": "H3C_Continue", "inputs": {}},
            "6": {"class_type": "H3C_SaveSegment", "inputs": {"model": ["4", 0]}},
        }
        with mock.patch.object(run_record, "_weight_fingerprint", side_effect=lambda name, _f: f"fp:{name}"):
            gen_no_clip = run_record.generation(
                prompt_no_clip,
                node_id="6",
                continues=False,
                lora_overrides=[
                    {"name": "both.safetensors", "strength_model": 0.7, "strength_clip": 0.3},
                    {"name": "clip_only.safetensors", "strength_model": 0.0, "strength_clip": 0.5},
                ],
            )
        self.assertEqual(gen_no_clip["loras"], [{"name": "both.safetensors", "strength": 0.7}])
        self.assertIn("both.safetensors", gen_no_clip["fingerprints"])
        self.assertNotIn("clip_only.safetensors", gen_no_clip["fingerprints"])

        # CLIP-linked H3C_ClipLoraRouter (even without H3C_Timeline) -> records strength_clip.
        prompt_router_clip = {
            "0": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_clip.safetensors"}},
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "ltx_base.safetensors"}},
            "4": {
                "class_type": "H3C_ClipLoraRouter",
                "inputs": {"model": ["1", 0], "clip": ["0", 0], "segment": ["5", 0]},
            },
            "5": {"class_type": "H3C_Continue", "inputs": {}},
            "6": {"class_type": "H3C_SaveSegment", "inputs": {"model": ["4", 0]}},
        }
        gen_router_clip = run_record.generation(
            prompt_router_clip,
            node_id="6",
            continues=False,
            lora_overrides=[
                {"name": "both.safetensors", "strength_model": 0.7, "strength_clip": 0.3},
                {"name": "clip_only.safetensors", "strength_model": 0.0, "strength_clip": 0.5},
            ],
        )
        self.assertEqual(
            gen_router_clip["loras"],
            [
                {"name": "both.safetensors", "strength": 0.7, "strength_clip": 0.3},
                {"name": "clip_only.safetensors", "strength_clip": 0.5},
            ],
        )

        # H3C_Timeline with clip linked but NO H3C_ClipLoraRouter -> records CLIP-only weights without warning
        # when strength_model==0.0, and warns when strength_model!=0.0.
        prompt_tl_only = {
            "0": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_clip.safetensors"}},
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "ltx_base.safetensors"}},
            "5": {"class_type": "H3C_Timeline", "inputs": {"clip": ["0", 0]}},
            "6": {"class_type": "H3C_SaveSegment", "inputs": {"model": ["1", 0], "segment": ["5", 3]}},
        }
        with self.assertNoLogs("h3_continuity.run_record", level="WARNING"):
            gen_tl_clip_only = run_record.generation(
                prompt_tl_only,
                node_id="6",
                continues=False,
                lora_overrides=[{"name": "clip_only.safetensors", "strength_model": 0.0, "strength_clip": 0.5}],
            )
        self.assertEqual(gen_tl_clip_only["loras"], [{"name": "clip_only.safetensors", "strength_clip": 0.5}])

        with self.assertLogs("h3_continuity.run_record", level="WARNING") as logs:
            gen_tl_mixed = run_record.generation(
                prompt_tl_only,
                node_id="6",
                continues=False,
                lora_overrides=[{"name": "both.safetensors", "strength_model": 0.8, "strength_clip": 0.4}],
            )
        self.assertEqual(gen_tl_mixed["loras"], [{"name": "both.safetensors", "strength_clip": 0.4}])
        self.assertTrue(any("H3C_ClipLoraRouter" in msg for msg in logs.output))

    def test_generation_omits_per_clip_overrides_and_warns_when_no_router_upstream(self):
        prompt_no_router = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "ltx_base.safetensors"}},
            "5": {"class_type": "H3C_Timeline", "inputs": {}},
            "6": {"class_type": "H3C_SaveSegment", "inputs": {"model": ["1", 0], "segment": ["5", 3]}},
        }
        with mock.patch.object(run_record, "_weight_fingerprint", side_effect=lambda name, _f: f"fp:{name}"):
            with self.assertLogs("h3_continuity.run_record", level="WARNING") as logs:
                gen = run_record.generation(
                    prompt_no_router,
                    node_id="6",
                    continues=False,
                    lora_overrides=[
                        {"name": "clip_style.safetensors", "strength_model": 0.8, "enabled": True},
                    ],
                )
        self.assertEqual(gen["models"], ["ltx_base.safetensors"])
        self.assertEqual(gen["loras"], [])
        self.assertNotIn("clip_style.safetensors", gen.get("fingerprints", {}))
        self.assertTrue(any("H3C_ClipLoraRouter" in msg for msg in logs.output))

    def test_generation_omits_per_clip_overrides_when_router_is_not_upstream(self):
        prompt_disconnected_router = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "ltx_base.safetensors"}},
            "4": {"class_type": "H3C_ClipLoraRouter", "inputs": {"model": ["1", 0], "segment": ["5", 3]}},
            "5": {"class_type": "H3C_Timeline", "inputs": {}},
            # SaveSegment reads directly from node 1, bypassing node 4.
            "6": {"class_type": "H3C_SaveSegment", "inputs": {"model": ["1", 0], "segment": ["5", 3]}},
        }
        with mock.patch.object(run_record, "_weight_fingerprint", side_effect=lambda name, _f: f"fp:{name}"):
            with self.assertLogs("h3_continuity.run_record", level="WARNING") as logs:
                gen = run_record.generation(
                    prompt_disconnected_router,
                    node_id="6",
                    continues=False,
                    lora_overrides=[
                        {"name": "clip_style.safetensors", "strength_model": 0.8, "enabled": True},
                    ],
                )
        self.assertEqual(gen["loras"], [])
        self.assertNotIn("clip_style.safetensors", gen.get("fingerprints", {}))
        self.assertTrue(any("H3C_ClipLoraRouter" in msg for msg in logs.output))

    def test_generation_does_not_warn_without_router_when_overrides_are_inactive(self):
        prompt_no_router = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "ltx_base.safetensors"}},
            "6": {"class_type": "H3C_SaveSegment", "inputs": {"model": ["1", 0]}},
        }
        with self.assertNoLogs("h3_continuity.run_record", level="WARNING"):
            gen = run_record.generation(
                prompt_no_router,
                node_id="6",
                continues=False,
                lora_overrides=[
                    {"name": "clip_style.safetensors", "strength_model": 0.8, "enabled": False},
                    {"name": "zero.safetensors", "strength_model": 0.0, "enabled": True},
                ],
            )
        self.assertEqual(gen["loras"], [])


class ProfilesClipLorasTest(unittest.TestCase):
    def setUp(self):
        self.workflow_path = (
            Path(__file__).resolve().parents[1]
            / "h3_continuity"
            / "timeline_api"
            / "profiles"
            / "native-turbo4.json"
        )
        self.raw_workflow = json.loads(self.workflow_path.read_text(encoding="utf-8"))

    def test_production_size_allowlists_width_height_and_lora_overrides(self):
        profile = copy.deepcopy(self.raw_workflow)
        profile["immutable_settings"] = True
        # Add a single configuration node driving H3C_Timeline width/height + second pass for immutable size testing.
        api = profile["workflow"]["api"]
        tl_node = api[profile["workflow"]["timeline_node"]]
        api["999"] = {
            "class_type": "H3C_ProductionConfig",
            "inputs": {
                "width": 768,
                "height": 512,
                "second_pass_width": 1536,
                "second_pass_height": 1024,
            },
        }
        tl_node["inputs"]["width"] = ["999", 2]
        tl_node["inputs"]["height"] = ["999", 3]

        with mock.patch.object(profiles, "_installed_loras", return_value=({"style.safetensors"}, None)):
            # Allowed: width + height (distinct within tolerance) + valid lora_overrides
            size = profiles.production_size(
                profile,
                {
                    "width": 704,
                    "height": 544,
                    "lora_overrides": [
                        {"name": "style.safetensors", "strength_model": 0.75, "enabled": True},
                    ],
                },
            )
            self.assertEqual(size["workflow"]["api"]["999"]["inputs"]["width"], 704)
            self.assertEqual(size["workflow"]["api"]["999"]["inputs"]["height"], 544)

            # Allowed: lora_overrides only (without width/height) even on unmodified native-turbo4
            turbo_immutable = copy.deepcopy(self.raw_workflow)
            turbo_immutable["immutable_settings"] = True
            size_only_lora = profiles.production_size(
                turbo_immutable,
                {"lora_overrides": [{"name": "style.safetensors", "strength_model": 0.5}]},
            )
            self.assertIsNone(size_only_lora)

            # Rejected: uninstalled LoRA -> 422 unknown_lora
            with self.assertRaises(profiles.ProductionSizeError) as ctx_422:
                profiles.production_size(
                    profile,
                    {"lora_overrides": [{"name": "missing.safetensors", "strength_model": 0.8}]},
                )
            self.assertEqual(ctx_422.exception.status, 422)
            self.assertEqual(ctx_422.exception.code, "unknown_lora")

            # Rejected: disallowed key -> 409 immutable_profile
            with self.assertRaises(profiles.ProductionSizeError) as ctx_409:
                profiles.production_size(profile, {"steps": 12})
            self.assertEqual(ctx_409.exception.status, 409)
            self.assertEqual(ctx_409.exception.code, "immutable_profile")

            # Rejected: unpaired width -> 409 immutable_profile
            with self.assertRaises(profiles.ProductionSizeError) as ctx_unpaired:
                profiles.production_size(profile, {"width": 768})
            self.assertEqual(ctx_unpaired.exception.status, 409)
            self.assertEqual(ctx_unpaired.exception.code, "immutable_profile")

    def test_inject_lora_overrides_chains_settings_loras_and_clip_router(self):
        workflow = copy.deepcopy(self.raw_workflow["workflow"])
        target = workflow["timeline_node"]
        updated = profiles._inject_lora_overrides(
            workflow,
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.7, "enabled": True}],
            has_box_loras=True,
        )
        api = updated["api"]
        classes = {n["class_type"] for n in api.values() if isinstance(n, dict)}
        self.assertIn("LoraLoaderModelOnly", classes)
        self.assertIn("H3C_ClipLoraRouter", classes)
        router_id = next(nid for nid, n in api.items() if isinstance(n, dict) and n.get("class_type") == "H3C_ClipLoraRouter")
        self.assertEqual(api[router_id]["inputs"]["segment"], [target, 3])
        self.assertNotIn("clip", api[router_id]["inputs"])

    def test_inject_lora_overrides_targets_video_chain_over_still_sampler(self):
        # Multi-pipeline workflow where an unrelated still-image KSampler appears BEFORE the video chain.
        workflow = {
            "timeline_node": "20",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "still_model.safetensors"}},
                "2": {
                    "class_type": "KSampler",
                    "inputs": {
                        "model": ["1", 0],
                        "positive": ["3", 0],
                        "negative": ["4", 0],
                        "latent_image": ["5", 0],
                    },
                },
                "10": {"class_type": "UNETLoader", "inputs": {"unet_name": "video_model.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {"clip": ["9", 0]}},
                "21": {
                    "class_type": "KSampler",
                    "inputs": {
                        "model": ["10", 0],
                        "positive": ["20", 0],
                        "latent_image": ["20", 2],
                    },
                },
            },
        }
        updated = profiles._inject_lora_overrides(
            workflow,
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.7, "enabled": True}],
            has_box_loras=True,
        )
        api = updated["api"]
        # Unrelated still-image KSampler must remain untouched.
        self.assertEqual(api["2"]["inputs"]["model"], ["1", 0])
        # Video KSampler fed by H3C_Timeline must receive the injected H3C_ClipLoraRouter output.
        router_id = next(nid for nid, n in api.items() if isinstance(n, dict) and n.get("class_type") == "H3C_ClipLoraRouter")
        self.assertEqual(api["21"]["inputs"]["model"], [router_id, 0])
        self.assertNotIn("clip", api[router_id]["inputs"])
        lora_id = api[router_id]["inputs"]["model"][0]
        self.assertEqual(api[lora_id]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(api[lora_id]["inputs"]["model"], ["10", 0])

    def test_inject_lora_overrides_uses_lora_loader_for_nonzero_strength_clip_and_keeps_model_only(self):
        workflow = copy.deepcopy(self.raw_workflow["workflow"])
        target = workflow["timeline_node"]
        orig_clip = list(workflow["api"][target]["inputs"]["clip"])

        # Non-zero strength_clip -> injects LoraLoader wired to H3C_Timeline.clip; model-only entry stays LoraLoaderModelOnly.
        updated = profiles._inject_lora_overrides(
            workflow,
            settings_loras=[
                {"name": "style.safetensors", "strength_model": 0.8, "strength_clip": 0.45, "enabled": True},
                {"name": "motion.safetensors", "strength_model": 0.5, "enabled": True},
            ],
            has_box_loras=False,
        )
        api = updated["api"]
        lora_loaders = [
            (nid, n) for nid, n in api.items() if isinstance(n, dict) and n.get("class_type") == "LoraLoader"
        ]
        self.assertEqual(len(lora_loaders), 1)
        loader_id, loader_node = lora_loaders[0]
        self.assertEqual(loader_node["inputs"]["lora_name"], "style.safetensors")
        self.assertEqual(loader_node["inputs"]["strength_model"], 0.8)
        self.assertEqual(loader_node["inputs"]["strength_clip"], 0.45)
        self.assertEqual(loader_node["inputs"]["clip"], orig_clip)
        self.assertEqual(api[target]["inputs"]["clip"], [loader_id, 1])

        # Second override (model-only) still uses LoraLoaderModelOnly chained after LoraLoader.
        model_only_nodes = [
            (nid, n)
            for nid, n in api.items()
            if isinstance(n, dict)
            and n.get("class_type") == "LoraLoaderModelOnly"
            and n["inputs"].get("lora_name") == "motion.safetensors"
        ]
        self.assertEqual(len(model_only_nodes), 1)
        self.assertEqual(model_only_nodes[0][1]["inputs"]["model"], [loader_id, 0])

        # Model-only settings override -> keeps LoraLoaderModelOnly and leaves H3C_Timeline.clip untouched.
        workflow_mo = copy.deepcopy(self.raw_workflow["workflow"])
        updated_mo = profiles._inject_lora_overrides(
            workflow_mo,
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.7, "strength_clip": 0.0, "enabled": True}],
            has_box_loras=False,
        )
        api_mo = updated_mo["api"]
        self.assertFalse(any(isinstance(n, dict) and n.get("class_type") == "LoraLoader" for n in api_mo.values()))
        self.assertEqual(api_mo[target]["inputs"]["clip"], orig_clip)

    def test_inject_lora_overrides_avoids_cycle_when_model_chain_uses_continuation_model(self):
        # H3C_ContinuationModel consumes H3C_Timeline.segment and feeds MiniMaxH3SigmaShift.
        workflow = {
            "timeline_node": "20",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "cont.safetensors"}},
                "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {"clip": ["3", 0]}},
                "21": {
                    "class_type": "H3C_ContinuationModel",
                    "inputs": {"model": ["1", 0], "continuation_model": ["2", 0], "segment": ["20", 3]},
                },
                "22": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["21", 0]}},
            },
        }
        updated = profiles._inject_lora_overrides(
            workflow,
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.7, "strength_clip": 0.4, "enabled": True}],
            has_box_loras=False,
        )
        api = updated["api"]
        # Verify H3C_Timeline.clip was rewired to a LoraLoader and there is NO cycle back to H3C_Timeline.
        tl_clip = api["20"]["inputs"]["clip"]
        self.assertNotEqual(tl_clip, ["3", 0])
        self.assertEqual(api[tl_clip[0]]["class_type"], "LoraLoader")
        self.assertEqual(api[tl_clip[0]]["inputs"]["strength_clip"], 0.4)
        # Walk upstream from H3C_Timeline to confirm no cycle.
        downstream, _ = profiles._timeline_downstream_nodes(api, "20")
        self.assertNotIn("20", downstream)
        self.assertNotIn(tl_clip[0], downstream)

    def test_inject_lora_overrides_supports_all_ten_studio_model_consumers(self):
        for consumer_type in (
            "H3C_ContinuityProtection",
            "DualCFGGuider",
            "SamplerCustom",
            "SamplerCustomAdvanced",
        ):
            with self.subTest(consumer_type=consumer_type):
                workflow = {
                    "timeline_node": "20",
                    "api": {
                        "10": {"class_type": "UNETLoader", "inputs": {"unet_name": "video_model.safetensors"}},
                        "11": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors"}},
                        "20": {"class_type": "H3C_Timeline", "inputs": {"clip": ["11", 0]}},
                        "21": {
                            "class_type": consumer_type,
                            "inputs": {
                                "model": ["10", 0],
                                "positive": ["20", 0],
                            },
                        },
                    },
                }
                updated = profiles._inject_lora_overrides(
                    workflow,
                    settings_loras=[{"name": "style.safetensors", "strength_model": 0.75, "enabled": True}],
                    has_box_loras=True,
                )
                api = updated["api"]
                router_id = next(
                    nid for nid, n in api.items() if isinstance(n, dict) and n.get("class_type") == "H3C_ClipLoraRouter"
                )
                self.assertEqual(api["21"]["inputs"]["model"], [router_id, 0])
                lora_id = api[router_id]["inputs"]["model"][0]
                self.assertEqual(api[lora_id]["class_type"], "LoraLoaderModelOnly")
                self.assertEqual(api[lora_id]["inputs"]["model"], ["10", 0])

    def test_inject_lora_overrides_raises_api_error_when_no_model_consumer_found(self):
        base_workflow = {
            "timeline_node": "20",
            "api": {
                "10": {"class_type": "UNETLoader", "inputs": {"unet_name": "video_model.safetensors"}},
                "11": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {"clip": ["11", 0]}},
                "21": {
                    "class_type": "CustomUnrecognizedSampler",
                    "inputs": {"model": ["10", 0], "positive": ["20", 0]},
                },
            },
        }
        with self.assertRaises(profiles.APIError) as ctx_model:
            profiles._inject_lora_overrides(
                copy.deepcopy(base_workflow),
                settings_loras=[{"name": "style.safetensors", "strength_model": 0.8, "enabled": True}],
                has_box_loras=False,
            )
        self.assertEqual(ctx_model.exception.code, "lora_injection_unsupported")
        self.assertEqual(ctx_model.exception.status, 422)
        self.assertEqual(ctx_model.exception.path, "/settings/lora_overrides")

        with self.assertRaises(profiles.APIError) as ctx_box:
            profiles._inject_lora_overrides(
                copy.deepcopy(base_workflow),
                settings_loras=[],
                has_box_loras=True,
            )
        self.assertEqual(ctx_box.exception.code, "lora_injection_unsupported")
        self.assertEqual(ctx_box.exception.status, 422)
        self.assertEqual(ctx_box.exception.path, "/timeline")

    def test_inject_lora_overrides_clip_only_patches_timeline_clip_or_raises(self):
        workflow = {
            "timeline_node": "20",
            "api": {
                "10": {"class_type": "UNETLoader", "inputs": {"unet_name": "video_model.safetensors"}},
                "11": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {"clip": ["11", 0]}},
                "21": {
                    "class_type": "CustomUnrecognizedSampler",
                    "inputs": {"model": ["10", 0], "positive": ["20", 0]},
                },
            },
        }
        updated = profiles._inject_lora_overrides(
            copy.deepcopy(workflow),
            settings_loras=[{"name": "clip_only.safetensors", "strength_model": 0.0, "strength_clip": 0.5, "enabled": True}],
            has_box_loras=False,
        )
        api = updated["api"]
        tl_clip = api["20"]["inputs"]["clip"]
        self.assertNotEqual(tl_clip, ["11", 0])
        loader = api[tl_clip[0]]
        self.assertEqual(loader["class_type"], "LoraLoader")
        self.assertEqual(loader["inputs"]["model"], ["10", 0])
        self.assertEqual(loader["inputs"]["clip"], ["11", 0])
        self.assertEqual(loader["inputs"]["strength_model"], 0.0)
        self.assertEqual(loader["inputs"]["strength_clip"], 0.5)
        # Unrecognized sampler model link stays untouched.
        self.assertEqual(api["21"]["inputs"]["model"], ["10", 0])

        # Missing H3C_Timeline.clip raises APIError instead of silently dropping.
        no_clip_workflow = copy.deepcopy(workflow)
        del no_clip_workflow["api"]["20"]["inputs"]["clip"]
        with self.assertRaises(profiles.APIError) as ctx_no_clip:
            profiles._inject_lora_overrides(
                no_clip_workflow,
                settings_loras=[{"name": "clip_only.safetensors", "strength_model": 0.0, "strength_clip": 0.5, "enabled": True}],
                has_box_loras=False,
            )
        self.assertEqual(ctx_no_clip.exception.code, "lora_injection_unsupported")
        self.assertEqual(ctx_no_clip.exception.status, 422)

        # No cycle-safe upstream model link raises APIError instead of silently dropping.
        no_model_workflow = {
            "timeline_node": "20",
            "api": {
                "11": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {"clip": ["11", 0]}},
            },
        }
        with self.assertRaises(profiles.APIError) as ctx_no_model:
            profiles._inject_lora_overrides(
                no_model_workflow,
                settings_loras=[{"name": "clip_only.safetensors", "strength_model": 0.0, "strength_clip": 0.5, "enabled": True}],
                has_box_loras=False,
            )
        self.assertEqual(ctx_no_model.exception.code, "lora_injection_unsupported")
        self.assertEqual(ctx_no_model.exception.status, 422)

    def test_find_cycle_safe_model_link_handles_cycles_dangling_ids_and_root_loader_fallback(self):
        # Dangling node IDs and boolean slot indices must never be returned.
        dangling_api = {
            "20": {"class_type": "H3C_Timeline", "inputs": {"clip": ["11", 0]}},
            "21": {"class_type": "CustomConsumer", "inputs": {"model": ["999", 0], "positive": ["20", 0]}},
            "22": {"class_type": "CustomConsumer", "inputs": {"model": ["10", True]}},
            "10": {"class_type": "UNETLoader", "inputs": {"unet_name": "real.safetensors"}},
            # Pass-through orphan listed BEFORE UNETLoader must not shadow root loader.
            "05": {"class_type": "LoraLoader", "inputs": {}},
        }
        downstream, outgoing = profiles._timeline_downstream_nodes(dangling_api, "20")
        forbidden = downstream | {"20"}
        # Direct dangling lookup returns None.
        self.assertIsNone(profiles._find_upstream_model_link(dangling_api, ["999", 0], forbidden))
        self.assertIsNone(profiles._find_upstream_model_link(dangling_api, ["10", True], forbidden))
        # Fallback skips orphan LoraLoader ("05") and picks true root UNETLoader ("10").
        self.assertEqual(
            profiles._find_cycle_safe_model_link(dangling_api, forbidden, downstream, outgoing),
            ["10", 0],
        )

        # Pure cycle inside forbidden downstream nodes terminates cleanly and returns None.
        cyclic_api = {
            "20": {"class_type": "H3C_Timeline", "inputs": {}},
            "21": {"class_type": "H3C_ContinuationModel", "inputs": {"model": ["22", 0], "segment": ["20", 3]}},
            "22": {"class_type": "H3C_ClipLoraRouter", "inputs": {"model": ["21", 0], "segment": ["20", 3]}},
            "23": {"class_type": "LoraLoaderModelOnly", "inputs": {}},
        }
        c_down, c_out = profiles._timeline_downstream_nodes(cyclic_api, "20")
        c_forbidden = c_down | {"20"}
        self.assertIsNone(profiles._find_upstream_model_link(cyclic_api, ["21", 0], c_forbidden))
        self.assertIsNone(profiles._find_cycle_safe_model_link(cyclic_api, c_forbidden, c_down, c_out))

    def test_clip_only_box_loras_succeed_without_model_consumer_and_require_timeline_clip(self):
        fake_fp = types.ModuleType("folder_paths")
        fake_fp.get_filename_list = lambda kind: ["clip_style.safetensors"] if kind == "loras" else []
        fake_fp.get_full_path = lambda kind, name: f"/loras/{name}" if name == "clip_style.safetensors" else None

        timeline_obj = {
            "version": 1,
            "requires": ["clip-loras-1"],
            "boxes": [{
                "id": "b1",
                "frames": 48,
                "seed": 1,
                "prompt": "Opening",
                "lora_overrides": [
                    {"name": "clip_style.safetensors", "strength_model": 0.0, "strength_clip": 0.6, "enabled": True},
                ],
            }],
        }
        with mock.patch.dict(sys.modules, {"folder_paths": fake_fp}):
            has_model, has_clip = profiles._validate_timeline_lora_overrides(timeline_obj)
        self.assertFalse(has_model)
        self.assertTrue(has_clip)

        workflow = {
            "timeline_node": "20",
            "api": {
                "10": {"class_type": "UNETLoader", "inputs": {"unet_name": "video_model.safetensors"}},
                "11": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {"clip": ["11", 0]}},
                "21": {"class_type": "CustomUnrecognizedSampler", "inputs": {"model": ["10", 0], "positive": ["20", 0]}},
            },
        }
        # Succeeds without raising 422 and without injecting a router.
        updated = profiles._inject_lora_overrides(
            copy.deepcopy(workflow),
            settings_loras=[],
            has_box_loras=has_model,
            has_clip_box_loras=has_clip,
        )
        self.assertNotIn("H3C_ClipLoraRouter", {n["class_type"] for n in updated["api"].values()})

        # Missing H3C_Timeline.clip raises 422 on /timeline.
        no_clip_workflow = copy.deepcopy(workflow)
        del no_clip_workflow["api"]["20"]["inputs"]["clip"]
        with self.assertRaises(profiles.APIError) as ctx:
            profiles._inject_lora_overrides(
                no_clip_workflow,
                settings_loras=[],
                has_box_loras=False,
                has_clip_box_loras=True,
            )
        self.assertEqual(ctx.exception.code, "lora_injection_unsupported")
        self.assertEqual(ctx.exception.status, 422)
        self.assertEqual(ctx.exception.path, "/timeline")

    def test_mixed_settings_lora_falls_back_to_cycle_safe_model_link_or_raises(self):
        # Consumer's upstream model chain is downstream of H3C_Timeline with no upstream model link,
        # but a separate root UNETLoader exists -> falls back to _find_cycle_safe_model_link.
        fallback_workflow = {
            "timeline_node": "20",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "root.safetensors"}},
                "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {"clip": ["3", 0]}},
                "21": {"class_type": "CustomDownstreamModelGen", "inputs": {"segment": ["20", 3]}},
                "22": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["21", 0]}},
            },
        }
        updated = profiles._inject_lora_overrides(
            copy.deepcopy(fallback_workflow),
            settings_loras=[{"name": "mixed.safetensors", "strength_model": 0.7, "strength_clip": 0.4, "enabled": True}],
            has_box_loras=False,
        )
        api = updated["api"]
        tl_clip = api["20"]["inputs"]["clip"]
        self.assertEqual(api[tl_clip[0]]["class_type"], "LoraLoader")
        self.assertEqual(api[tl_clip[0]]["inputs"]["model"], ["1", 0])
        self.assertEqual(api[tl_clip[0]]["inputs"]["strength_clip"], 0.4)
        self.assertEqual(api[tl_clip[0]]["inputs"]["strength_model"], 0.0)
        shift_model = api["22"]["inputs"]["model"]
        self.assertEqual(api[shift_model[0]]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(api[shift_model[0]]["inputs"]["strength_model"], 0.7)

        # Mixed settings LoRA with disconnected H3C_Timeline.clip must raise 422 rather than silently dropping strength_clip.
        no_clip_workflow = copy.deepcopy(fallback_workflow)
        del no_clip_workflow["api"]["20"]["inputs"]["clip"]
        with self.assertRaises(profiles.APIError) as ctx_no_clip:
            profiles._inject_lora_overrides(
                no_clip_workflow,
                settings_loras=[{"name": "mixed.safetensors", "strength_model": 0.7, "strength_clip": 0.4, "enabled": True}],
                has_box_loras=False,
            )
        self.assertEqual(ctx_no_clip.exception.code, "lora_injection_unsupported")
        self.assertEqual(ctx_no_clip.exception.status, 422)
        self.assertEqual(ctx_no_clip.exception.path, "/settings/lora_overrides")

        # Mixed settings LoRA with no cycle-safe model link must also raise 422.
        no_root_workflow = copy.deepcopy(fallback_workflow)
        del no_root_workflow["api"]["1"]
        with self.assertRaises(profiles.APIError) as ctx_no_root:
            profiles._inject_lora_overrides(
                no_root_workflow,
                settings_loras=[{"name": "mixed.safetensors", "strength_model": 0.7, "strength_clip": 0.4, "enabled": True}],
                has_box_loras=False,
            )
        self.assertEqual(ctx_no_root.exception.code, "lora_injection_unsupported")
        self.assertEqual(ctx_no_root.exception.status, 422)
        self.assertEqual(ctx_no_root.exception.path, "/settings/lora_overrides")

    def test_inject_lora_overrides_prefers_video_chain_sigma_shift_over_earlier_secondary_branch(self):
        # Modeled on examples/h3c_reference_all_nodes_studio.json with secondary-branch MiniMaxH3SigmaShift #72
        # and disconnected H3C_ClipLoraRouter #73 listed BEFORE video-chain MiniMaxH3SigmaShift #35.
        workflow = {
            "timeline_node": "31",
            "api": {
                "5": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors"}},
                "8": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "31": {"class_type": "H3C_Timeline", "inputs": {"clip": ["5", 0]}},
                # Secondary FaceRefiner branch listed first in api dict order.
                "72": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["8", 0]}},
                "55": {"class_type": "BasicGuider", "inputs": {"model": ["72", 0]}},
                "57": {"class_type": "SamplerCustomAdvanced", "inputs": {"guider": ["55", 0]}},
                "59": {"class_type": "H3FaceAtlasStitch", "inputs": {"images": ["57", 0]}},
                # Disconnected H3C_ClipLoraRouter (no downstream consumer).
                "73": {
                    "class_type": "H3C_ClipLoraRouter",
                    "inputs": {"model": ["8", 0], "segment": ["31", 3], "clip": ["5", 0]},
                },
                # Active video chain downstream of H3C_ContinuationModel #32.
                "32": {
                    "class_type": "H3C_ContinuationModel",
                    "inputs": {"model": ["8", 0], "segment": ["31", 3]},
                },
                "34": {"class_type": "H3C_ContinuityProtection", "inputs": {"model": ["32", 0]}},
                "35": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["34", 0]}},
                "36": {"class_type": "BasicGuider", "inputs": {"model": ["35", 0], "conditioning": ["31", 0]}},
                "37": {"class_type": "BasicScheduler", "inputs": {"model": ["35", 0]}},
                "62": {
                    "class_type": "H3C_SaveSegment",
                    "inputs": {"segment": ["31", 3], "images": ["59", 0], "latent": ["36", 0]},
                },
            },
        }
        updated = profiles._inject_lora_overrides(
            copy.deepcopy(workflow),
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.75, "enabled": True}],
            has_box_loras=True,
        )
        api = updated["api"]
        # Secondary-branch MiniMaxH3SigmaShift #72 must remain untouched.
        self.assertEqual(api["72"]["inputs"]["model"], ["8", 0])
        # Video-chain MiniMaxH3SigmaShift #35 must receive a newly injected connected H3C_ClipLoraRouter.
        new_router_id = api["35"]["inputs"]["model"][0]
        self.assertNotEqual(new_router_id, "73")
        self.assertEqual(api[new_router_id]["class_type"], "H3C_ClipLoraRouter")
        self.assertEqual(api[new_router_id]["inputs"]["segment"], ["31", 3])
        lora_id = api[new_router_id]["inputs"]["model"][0]
        self.assertEqual(api[lora_id]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(api[lora_id]["inputs"]["model"], ["34", 0])

        # Without H3C_ContinuationModel, active save subgraph scoping still excludes an off-save branch listed first.
        save_scoped_workflow = {
            "timeline_node": "20",
            "save_node": "30",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "still.safetensors"}},
                "2": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["1", 0]}},
                "3": {"class_type": "PreviewImage", "inputs": {"images": ["2", 0]}},
                "10": {"class_type": "UNETLoader", "inputs": {"unet_name": "video.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {}},
                "21": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["10", 0]}},
                "22": {"class_type": "BasicGuider", "inputs": {"model": ["21", 0], "conditioning": ["20", 0]}},
                "30": {"class_type": "H3C_SaveSegment", "inputs": {"segment": ["20", 3], "latent": ["22", 0]}},
            },
        }
        updated_save = profiles._inject_lora_overrides(
            copy.deepcopy(save_scoped_workflow),
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.6, "enabled": True}],
            has_box_loras=False,
        )
        self.assertEqual(updated_save["api"]["2"]["inputs"]["model"], ["1", 0])
        injected_lora_id = updated_save["api"]["21"]["inputs"]["model"][0]
        self.assertEqual(updated_save["api"][injected_lora_id]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(updated_save["api"][injected_lora_id]["inputs"]["model"], ["10", 0])

    def test_inject_lora_overrides_prefers_post_continuation_consumer_over_upstream_sigma_shift(self):
        # MiniMaxH3SigmaShift sits upstream of H3C_ContinuationModel on the clip-1 branch only;
        # BasicGuider sits downstream of H3C_ContinuationModel so both clip 1 and clip 2+ receive LoRAs.
        workflow = {
            "timeline_node": "20",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "cont.safetensors"}},
                "10": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["1", 0]}},
                "20": {"class_type": "H3C_Timeline", "inputs": {}},
                "21": {
                    "class_type": "H3C_ContinuationModel",
                    "inputs": {"model": ["10", 0], "continuation_model": ["2", 0], "segment": ["20", 3]},
                },
                "22": {"class_type": "BasicGuider", "inputs": {"model": ["21", 0], "conditioning": ["20", 0]}},
            },
        }
        updated = profiles._inject_lora_overrides(
            copy.deepcopy(workflow),
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.8, "enabled": True}],
            has_box_loras=True,
        )
        api = updated["api"]
        # Upstream MiniMaxH3SigmaShift must remain untouched.
        self.assertEqual(api["10"]["inputs"]["model"], ["1", 0])
        # Downstream BasicGuider must receive router <- LoraLoaderModelOnly <- H3C_ContinuationModel.
        router_id = api["22"]["inputs"]["model"][0]
        self.assertEqual(api[router_id]["class_type"], "H3C_ClipLoraRouter")
        self.assertEqual(api[router_id]["inputs"]["segment"], ["20", 3])
        lora_id = api[router_id]["inputs"]["model"][0]
        self.assertEqual(api[lora_id]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(api[lora_id]["inputs"]["model"], ["21", 0])

    def test_inject_lora_overrides_router_connectivity_and_deduplication(self):
        # 1. Disconnected router does not suppress router injection.
        disconnected_wf = {
            "timeline_node": "20",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "video.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {}},
                "21": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["1", 0]}},
                "22": {"class_type": "BasicGuider", "inputs": {"model": ["21", 0], "conditioning": ["20", 0]}},
                "99": {"class_type": "H3C_ClipLoraRouter", "inputs": {"model": ["1", 0], "segment": ["20", 3]}},
            },
        }
        updated_disc = profiles._inject_lora_overrides(
            copy.deepcopy(disconnected_wf),
            settings_loras=[],
            has_box_loras=True,
        )
        injected_router = updated_disc["api"]["21"]["inputs"]["model"][0]
        self.assertNotEqual(injected_router, "99")
        self.assertEqual(updated_disc["api"][injected_router]["class_type"], "H3C_ClipLoraRouter")
        self.assertEqual(updated_disc["api"][injected_router]["inputs"]["segment"], ["20", 3])

        # 2. Upstream router with wrong segment slot does not suppress router injection.
        wrong_slot_wf = {
            "timeline_node": "20",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "video.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {}},
                "15": {"class_type": "H3C_ClipLoraRouter", "inputs": {"model": ["1", 0], "segment": ["20", 0]}},
                "21": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["15", 0]}},
                "22": {"class_type": "BasicGuider", "inputs": {"model": ["21", 0], "conditioning": ["20", 0]}},
            },
        }
        updated_wrong = profiles._inject_lora_overrides(
            copy.deepcopy(wrong_slot_wf),
            settings_loras=[],
            has_box_loras=True,
        )
        routers_wrong = [
            nid for nid, n in updated_wrong["api"].items() if isinstance(n, dict) and n.get("class_type") == "H3C_ClipLoraRouter"
        ]
        self.assertEqual(len(routers_wrong), 2)
        new_router = updated_wrong["api"]["21"]["inputs"]["model"][0]
        self.assertEqual(updated_wrong["api"][new_router]["inputs"]["segment"], ["20", 3])

        # 3. Side-effect-free router upstream of only one branch of H3C_ContinuationModel is bypassed
        # when injecting a post-continuation router (never stacked 2x), while a single-branch router
        # with active side effects (lora_stack / seam_lora_strength / clip) raises 422.
        one_branch_router_wf = {
            "timeline_node": "20",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "cont.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {}},
                "15": {"class_type": "H3C_ClipLoraRouter", "inputs": {"model": ["1", 0], "segment": ["20", 3]}},
                "21": {
                    "class_type": "H3C_ContinuationModel",
                    "inputs": {"model": ["15", 0], "continuation_model": ["2", 0], "segment": ["20", 3]},
                },
                "22": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["21", 0]}},
            },
        }
        updated_one_branch = profiles._inject_lora_overrides(
            copy.deepcopy(one_branch_router_wf),
            settings_loras=[],
            has_box_loras=True,
        )
        post_router = updated_one_branch["api"]["22"]["inputs"]["model"][0]
        self.assertNotEqual(post_router, "15")
        self.assertEqual(updated_one_branch["api"][post_router]["class_type"], "H3C_ClipLoraRouter")
        self.assertEqual(updated_one_branch["api"][post_router]["inputs"]["model"], ["21", 0])
        # Upstream single-branch router #15 must be bypassed on #21.model so fresh/cut clips do not get 2x LoRAs.
        self.assertEqual(updated_one_branch["api"]["21"]["inputs"]["model"], ["1", 0])
        self.assertNotIn("15", profiles._upstream_model_nodes(updated_one_branch["api"], ["22", 0]))

        # Single-branch router with active side effects cannot be bypassed and must raise 422 instead of stacking 2x.
        for side_effect_name, extra_inputs in (
            ("lora_stack", {"lora_stack": ["99", 0]}),
            ("seam_lora_strength", {"seam_lora_strength": 0.5}),
            ("clip", {"clip": ["98", 0]}),
        ):
            conflict_wf = copy.deepcopy(one_branch_router_wf)
            conflict_wf["api"]["98"] = {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors"}}
            conflict_wf["api"]["99"] = {"class_type": "CR LoRA Stack", "inputs": {}}
            conflict_wf["api"]["15"]["inputs"].update(extra_inputs)
            with self.subTest(side_effect=side_effect_name):
                with self.assertRaises(profiles.APIError) as ctx_conflict:
                    profiles._inject_lora_overrides(
                        conflict_wf,
                        settings_loras=[],
                        has_box_loras=True,
                    )
                self.assertEqual(ctx_conflict.exception.code, "lora_injection_unsupported")
                self.assertEqual(ctx_conflict.exception.status, 422)
                self.assertEqual(ctx_conflict.exception.path, "/timeline")

        # 4. Already connected H3C_ClipLoraRouter upstream of the active consumer does NOT receive a duplicate router.
        connected_wf = {
            "timeline_node": "20",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "cont.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {}},
                "21": {
                    "class_type": "H3C_ContinuationModel",
                    "inputs": {"model": ["1", 0], "continuation_model": ["2", 0], "segment": ["20", 3]},
                },
                "22": {"class_type": "H3C_ClipLoraRouter", "inputs": {"model": ["21", 0], "segment": ["20", 3]}},
                "23": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["22", 0]}},
            },
        }
        updated_conn = profiles._inject_lora_overrides(
            copy.deepcopy(connected_wf),
            settings_loras=[],
            has_box_loras=True,
        )
        routers_conn = [
            nid for nid, n in updated_conn["api"].items() if isinstance(n, dict) and n.get("class_type") == "H3C_ClipLoraRouter"
        ]
        self.assertEqual(routers_conn, ["22"])
        self.assertEqual(updated_conn["api"]["23"]["inputs"]["model"], ["22", 0])

        # Connected router + settings LoRA still injects LoraLoaderModelOnly without duplicating the router.
        updated_conn_settings = profiles._inject_lora_overrides(
            copy.deepcopy(connected_wf),
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.7, "enabled": True}],
            has_box_loras=True,
        )
        routers_conn_settings = [
            nid
            for nid, n in updated_conn_settings["api"].items()
            if isinstance(n, dict) and n.get("class_type") == "H3C_ClipLoraRouter"
        ]
        self.assertEqual(routers_conn_settings, ["22"])
        lora_id = updated_conn_settings["api"]["23"]["inputs"]["model"][0]
        self.assertEqual(updated_conn_settings["api"][lora_id]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(updated_conn_settings["api"][lora_id]["inputs"]["model"], ["22", 0])

    def test_inject_lora_overrides_rejects_when_no_consumer_after_continuation_model(self):
        # Every recognized model consumer sits upstream of H3C_ContinuationModel.
        workflow = {
            "timeline_node": "20",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "cont.safetensors"}},
                "10": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["1", 0]}},
                "20": {"class_type": "H3C_Timeline", "inputs": {}},
                "21": {
                    "class_type": "H3C_ContinuationModel",
                    "inputs": {"model": ["10", 0], "continuation_model": ["2", 0], "segment": ["20", 3]},
                },
                "22": {
                    "class_type": "CustomUnrecognizedSampler",
                    "inputs": {"model": ["21", 0], "positive": ["20", 0]},
                },
            },
        }
        with self.assertRaises(profiles.APIError) as ctx_settings:
            profiles._inject_lora_overrides(
                copy.deepcopy(workflow),
                settings_loras=[{"name": "style.safetensors", "strength_model": 0.7, "enabled": True}],
                has_box_loras=False,
            )
        self.assertEqual(ctx_settings.exception.code, "lora_injection_unsupported")
        self.assertEqual(ctx_settings.exception.status, 422)
        self.assertEqual(ctx_settings.exception.path, "/settings/lora_overrides")

        with self.assertRaises(profiles.APIError) as ctx_box:
            profiles._inject_lora_overrides(
                copy.deepcopy(workflow),
                settings_loras=[],
                has_box_loras=True,
            )
        self.assertEqual(ctx_box.exception.code, "lora_injection_unsupported")
        self.assertEqual(ctx_box.exception.status, 422)
        self.assertEqual(ctx_box.exception.path, "/timeline")

    def test_inject_lora_overrides_breaks_ties_deterministically_independent_of_dict_order(self):
        def make_workflow(order):
            nodes = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "cont.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {}},
                "21": {
                    "class_type": "H3C_ContinuationModel",
                    "inputs": {"model": ["1", 0], "continuation_model": ["2", 0], "segment": ["20", 3]},
                },
                "30": {"class_type": "H3C_ContinuityProtection", "inputs": {"model": ["21", 0]}},
                "31": {"class_type": "H3C_ContinuityProtection", "inputs": {"model": ["21", 0]}},
            }
            branch_nodes = {
                "35": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["30", 0]}},
                "40": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["31", 0]}},
            }
            for key in order:
                nodes[key] = branch_nodes[key]
            return {"timeline_node": "20", "api": nodes}

        res_a = profiles._inject_lora_overrides(
            make_workflow(("35", "40")),
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.7, "enabled": True}],
            has_box_loras=False,
        )
        res_b = profiles._inject_lora_overrides(
            make_workflow(("40", "35")),
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.7, "enabled": True}],
            has_box_loras=False,
        )
        # Both insertion orders deterministically target node "35" and leave "40" untouched.
        self.assertEqual(res_a["api"][res_a["api"]["35"]["inputs"]["model"][0]]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(res_b["api"][res_b["api"]["35"]["inputs"]["model"][0]]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(res_a["api"]["40"]["inputs"]["model"], ["31", 0])
        self.assertEqual(res_b["api"]["40"]["inputs"]["model"], ["31", 0])

        # Non-ASCII Unicode digits (e.g. superscript '²') must not crash _node_id_sort_key.
        self.assertEqual(profiles._node_id_sort_key("²"), (1, 0, "²"))
        self.assertEqual(profiles._node_id_sort_key("42"), (0, 42, "42"))

    def test_inject_lora_overrides_traces_continuity_protection_forwarded_segment(self):
        # All shipped v3.1.0 Studio workflows route H3C_Timeline[3] -> H3C_ContinuityProtection.segment
        # -> H3C_ContinuityProtection[2] -> H3C_SaveSegment.segment (and optionally H3C_ClipLoraRouter.segment).
        workflow = {
            "timeline_node": "24",
            "api": {
                # Off-save branch listed first; must be excluded once _active_save_subgraph traces #33 via #36[2].
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "still.safetensors"}},
                "2": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["1", 0]}},
                "3": {"class_type": "PreviewImage", "inputs": {"images": ["2", 0]}},
                # Active video chain with H3C_ContinuityProtection forwarding segment on slot 2.
                "10": {"class_type": "UNETLoader", "inputs": {"unet_name": "video.safetensors"}},
                "24": {"class_type": "H3C_Timeline", "inputs": {}},
                "36": {
                    "class_type": "H3C_ContinuityProtection",
                    "inputs": {"model": ["10", 0], "segment": ["24", 3]},
                },
                "37": {
                    "class_type": "H3C_ClipLoraRouter",
                    "inputs": {"model": ["36", 0], "segment": ["36", 2]},
                },
                "25": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["37", 0]}},
                "26": {"class_type": "BasicGuider", "inputs": {"model": ["25", 0], "conditioning": ["24", 0]}},
                "33": {
                    "class_type": "H3C_SaveSegment",
                    "inputs": {"segment": ["36", 2], "latent": ["26", 0]},
                },
            },
        }
        active = profiles._active_save_subgraph(workflow, workflow["api"], "24")
        self.assertIsNotNone(active)
        self.assertIn("25", active)
        self.assertNotIn("2", active)

        # Router #37 receiving segment via H3C_ContinuityProtection[2] must be recognized (no duplicate router).
        updated = profiles._inject_lora_overrides(
            copy.deepcopy(workflow),
            settings_loras=[],
            has_box_loras=True,
        )
        routers = [
            nid for nid, n in updated["api"].items() if isinstance(n, dict) and n.get("class_type") == "H3C_ClipLoraRouter"
        ]
        self.assertEqual(routers, ["37"])
        self.assertEqual(updated["api"]["2"]["inputs"]["model"], ["1", 0])

        # Cycle safety: cyclic H3C_ContinuityProtection segment links must terminate cleanly as False.
        cyclic_api = {
            "24": {"class_type": "H3C_Timeline", "inputs": {}},
            "36": {"class_type": "H3C_ContinuityProtection", "inputs": {"segment": ["37", 2]}},
            "37": {"class_type": "H3C_ContinuityProtection", "inputs": {"segment": ["36", 2]}},
        }
        self.assertFalse(profiles._segment_link_reaches_timeline(cyclic_api, ["36", 2], "24"))
        # Slot mismatch on H3C_ClipLoraRouter (slot 1 is CLIP, not MODEL) must not count as a connected model router.
        clip_slot_api = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "video.safetensors"}},
            "24": {"class_type": "H3C_Timeline", "inputs": {}},
            "37": {"class_type": "H3C_ClipLoraRouter", "inputs": {"model": ["1", 0], "segment": ["24", 3]}},
        }
        self.assertFalse(profiles._upstream_has_connected_router(clip_slot_api, ["37", 1], "24"))
        self.assertTrue(profiles._upstream_has_connected_router(clip_slot_api, ["37", 0], "24"))

    def test_router_is_safely_bypassable_rejects_active_or_linked_stg_scale(self):
        base_api = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "video.safetensors"}},
            "2": {"class_type": "PrimitiveFloat", "inputs": {"value": 0.9}},
            "24": {"class_type": "H3C_Timeline", "inputs": {}},
            "37": {
                "class_type": "H3C_ClipLoraRouter",
                "inputs": {"model": ["1", 0], "segment": ["24", 3]},
            },
        }
        self.assertTrue(profiles._router_is_safely_bypassable(base_api, "37"))

        zero_stg = copy.deepcopy(base_api)
        zero_stg["37"]["inputs"]["stg_scale"] = 0.0
        self.assertTrue(profiles._router_is_safely_bypassable(zero_stg, "37"))

        for bad_stg in (0.5, 1.1, ["2", 0], True, "bad", float("nan")):
            active_stg = copy.deepcopy(base_api)
            active_stg["37"]["inputs"]["stg_scale"] = bad_stg
            self.assertFalse(
                profiles._router_is_safely_bypassable(active_stg, "37"),
                f"Expected router with stg_scale={bad_stg!r} not to be bypassable",
            )

    def test_inject_lora_overrides_ignores_disconnected_and_foreign_continuation_models(self):
        # When no H3C_SaveSegment exists (_active_save_subgraph returns None), disconnected or foreign-timeline
        # H3C_ContinuationModel nodes must not trigger false 422 rejections.
        workflow = {
            "timeline_node": "20",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "video.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {}},
                "21": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["1", 0]}},
                "22": {"class_type": "BasicGuider", "inputs": {"model": ["21", 0], "conditioning": ["20", 0]}},
                # Disconnected H3C_ContinuationModel wired to our timeline but with no downstream consumer.
                "80": {
                    "class_type": "H3C_ContinuationModel",
                    "inputs": {"model": ["1", 0], "segment": ["20", 3]},
                },
                # Foreign-timeline H3C_ContinuationModel consumed by a foreign node.
                "90": {"class_type": "H3C_Timeline", "inputs": {}},
                "91": {
                    "class_type": "H3C_ContinuationModel",
                    "inputs": {"model": ["1", 0], "segment": ["90", 3]},
                },
                "92": {"class_type": "BasicGuider", "inputs": {"model": ["91", 0], "conditioning": ["90", 0]}},
            },
        }
        updated = profiles._inject_lora_overrides(
            copy.deepcopy(workflow),
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.7, "enabled": True}],
            has_box_loras=True,
        )
        router_id = updated["api"]["21"]["inputs"]["model"][0]
        self.assertEqual(updated["api"][router_id]["class_type"], "H3C_ClipLoraRouter")
        lora_id = updated["api"][router_id]["inputs"]["model"][0]
        self.assertEqual(updated["api"][lora_id]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(updated["api"][lora_id]["inputs"]["model"], ["1", 0])
        self.assertEqual(updated["api"]["92"]["inputs"]["model"], ["91", 0])

    def test_inject_lora_overrides_enforces_two_branch_clip_lora_router_as_continuation_node(self):
        # 1. With a 2-branch H3C_ClipLoraRouter (model + continuation_model) and a downstream BasicGuider,
        # settings_loras must skip upstream clip-1 MiniMaxH3SigmaShift and inject downstream of the router.
        two_branch_ok_wf = {
            "timeline_node": "20",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "cont.safetensors"}},
                "10": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["1", 0]}},
                "20": {"class_type": "H3C_Timeline", "inputs": {}},
                "21": {
                    "class_type": "H3C_ClipLoraRouter",
                    "inputs": {"model": ["10", 0], "continuation_model": ["2", 0], "segment": ["20", 3]},
                },
                "22": {"class_type": "BasicGuider", "inputs": {"model": ["21", 0], "conditioning": ["20", 0]}},
            },
        }
        updated_ok = profiles._inject_lora_overrides(
            copy.deepcopy(two_branch_ok_wf),
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.75, "enabled": True}],
            has_box_loras=True,
        )
        self.assertEqual(updated_ok["api"]["10"]["inputs"]["model"], ["1", 0])
        lora_id = updated_ok["api"]["22"]["inputs"]["model"][0]
        self.assertEqual(updated_ok["api"][lora_id]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(updated_ok["api"][lora_id]["inputs"]["model"], ["21", 0])

        # 2. When no recognized consumer exists downstream of a 2-branch H3C_ClipLoraRouter,
        # settings_loras must raise 422 instead of silently injecting onto only the clip-1 branch,
        # while box-only LoRAs succeed without mutation because the 2-branch router is already active.
        two_branch_no_consumer_wf = {
            "timeline_node": "20",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "cont.safetensors"}},
                "10": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["1", 0]}},
                "20": {"class_type": "H3C_Timeline", "inputs": {}},
                "21": {
                    "class_type": "H3C_ClipLoraRouter",
                    "inputs": {"model": ["10", 0], "continuation_model": ["2", 0], "segment": ["20", 3]},
                },
                "22": {
                    "class_type": "CustomUnrecognizedSampler",
                    "inputs": {"model": ["21", 0], "positive": ["20", 0]},
                },
            },
        }
        with self.assertRaises(profiles.APIError) as ctx:
            profiles._inject_lora_overrides(
                copy.deepcopy(two_branch_no_consumer_wf),
                settings_loras=[{"name": "style.safetensors", "strength_model": 0.75, "enabled": True}],
                has_box_loras=False,
            )
        self.assertEqual(ctx.exception.code, "lora_injection_unsupported")
        self.assertEqual(ctx.exception.status, 422)
        self.assertEqual(ctx.exception.path, "/settings/lora_overrides")

        updated_box_only = profiles._inject_lora_overrides(
            copy.deepcopy(two_branch_no_consumer_wf),
            settings_loras=[],
            has_box_loras=True,
        )
        self.assertEqual(updated_box_only, two_branch_no_consumer_wf)

    def test_inject_lora_overrides_on_shipped_v310_workflows(self):
        repo_root = Path(__file__).resolve().parents[1]

        def litegraph_to_api(wf_path):
            wf = json.loads(wf_path.read_text(encoding="utf-8"))
            nodes_by_id = {n["id"]: n for n in wf.get("nodes", [])}
            links_by_id = {link[0]: link for link in wf.get("links", []) if isinstance(link, list) and len(link) >= 5}

            def resolve_source(src_id, src_slot):
                cur_id, cur_slot = src_id, src_slot
                seen = set()
                while cur_id not in seen and cur_id in nodes_by_id:
                    seen.add(cur_id)
                    node = nodes_by_id[cur_id]
                    if node.get("mode", 0) != 4:
                        return [str(cur_id), cur_slot]
                    outputs = node.get("outputs") or []
                    if cur_slot >= len(outputs):
                        return None
                    out_type = outputs[cur_slot].get("type")
                    redirected = None
                    for inp in node.get("inputs", []):
                        if inp.get("type") == out_type and inp.get("link") is not None and inp["link"] in links_by_id:
                            link = links_by_id[inp["link"]]
                            redirected = (link[1], link[2])
                            break
                    if redirected is None:
                        return None
                    cur_id, cur_slot = redirected
                return None

            api = {}
            tl_id = None
            for node in wf.get("nodes", []):
                if node.get("mode", 0) in (2, 4):
                    continue
                nid = str(node["id"])
                ctype = node.get("type", "")
                if ctype == "H3C_Timeline":
                    tl_id = nid
                inputs = {}
                for inp in node.get("inputs", []):
                    lid = inp.get("link")
                    if lid is not None and lid in links_by_id:
                        link = links_by_id[lid]
                        resolved = resolve_source(link[1], link[2])
                        if resolved is not None:
                            inputs[inp["name"]] = resolved
                api[nid] = {"class_type": ctype, "inputs": inputs}
            return {"timeline_node": tl_id, "api": api}

        # 1. examples/h3c_reference_all_nodes_studio.json:
        # #76 H3C_ClipLoraRouter feeds #32 H3C_ContinuationModel.model while #74 feeds #32.continuation_model;
        # #62 H3C_SaveSegment consumes segment from #34 H3C_ContinuityProtection[2]; #72 is FaceRefiner SigmaShift.
        ref_wf = litegraph_to_api(repo_root / "examples" / "h3c_reference_all_nodes_studio.json")
        ref_active = profiles._active_save_subgraph(ref_wf, ref_wf["api"], ref_wf["timeline_node"])
        self.assertIsNotNone(ref_active)
        self.assertIn("62", ref_active)
        self.assertIn("35", ref_active)

        ref_updated = profiles._inject_lora_overrides(
            copy.deepcopy(ref_wf),
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.7, "enabled": True}],
            has_box_loras=True,
        )
        ref_api = ref_updated["api"]
        # Secondary FaceRefiner MiniMaxH3SigmaShift #72 must remain untouched.
        self.assertEqual(ref_api["72"]["inputs"]["model"], ref_wf["api"]["72"]["inputs"]["model"])
        # Video-chain MiniMaxH3SigmaShift #35 receives a single post-continuation router + LoraLoaderModelOnly.
        new_router_id = ref_api["35"]["inputs"]["model"][0]
        self.assertNotEqual(new_router_id, "76")
        self.assertEqual(ref_api[new_router_id]["class_type"], "H3C_ClipLoraRouter")
        self.assertEqual(ref_api[new_router_id]["inputs"]["segment"], [ref_wf["timeline_node"], 3])
        lora_id = ref_api[new_router_id]["inputs"]["model"][0]
        self.assertEqual(ref_api[lora_id]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(ref_api[lora_id]["inputs"]["model"], ["34", 0])
        # Single-branch router #76 must be bypassed on #32.model so fresh/cut clips get 1x (not 2x) LoRA strength.
        self.assertEqual(ref_api["32"]["inputs"]["model"], ref_wf["api"]["76"]["inputs"]["model"])
        upstream_routers = [
            nid
            for nid in profiles._upstream_model_nodes(ref_api, ref_api["35"]["inputs"]["model"])
            if ref_api[nid].get("class_type") == "H3C_ClipLoraRouter"
        ]
        self.assertEqual(upstream_routers, [new_router_id])

        # 2. examples/default_workflow_v3.1.0_rc1_continuity.json:
        # #13 H3C_SaveSegment consumes segment from #9858 H3C_ContinuityProtection[2];
        # #6 MiniMaxH3SigmaShift sits downstream of #10302 H3C_ContinuationModel.
        rc1_wf = litegraph_to_api(repo_root / "examples" / "default_workflow_v3.1.0_rc1_continuity.json")
        rc1_active = profiles._active_save_subgraph(rc1_wf, rc1_wf["api"], rc1_wf["timeline_node"])
        self.assertIsNotNone(rc1_active)
        self.assertIn("13", rc1_active)
        self.assertIn("6", rc1_active)

        rc1_updated = profiles._inject_lora_overrides(
            copy.deepcopy(rc1_wf),
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.65, "enabled": True}],
            has_box_loras=True,
        )
        rc1_api = rc1_updated["api"]
        rc1_router_id = rc1_api["6"]["inputs"]["model"][0]
        self.assertEqual(rc1_api[rc1_router_id]["class_type"], "H3C_ClipLoraRouter")
        self.assertEqual(rc1_api[rc1_router_id]["inputs"]["segment"], [rc1_wf["timeline_node"], 3])
        rc1_lora_id = rc1_api[rc1_router_id]["inputs"]["model"][0]
        self.assertEqual(rc1_api[rc1_lora_id]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(rc1_api[rc1_lora_id]["inputs"]["model"], ["9858", 0])

    def test_inject_lora_overrides_multi_continuation_scoping_and_bypass_return_value(self):
        # Valid acyclic workflow with two active H3C_ContinuationModel nodes:
        # CM1 (#21) -> Router25 (#25) -> SigmaShift30 (#30) -> KSampler (#31) -> H3C_SaveSegment (#32)
        # AND Router25 (#25) also feeds a secondary CM2 (#41).model (with CM2 consumed in the active subgraph).
        # Router25 is downstream of CM1 on the chosen chain, so it must be classified as a full router
        # (not a single-branch router) regardless of CM2.
        def build_multi_cm_wf(router_extra_inputs=None):
            router_inputs = {"model": ["21", 0], "segment": ["20", 3]}
            if router_extra_inputs:
                router_inputs.update(router_extra_inputs)
            return {
                "timeline_node": "20",
                "api": {
                    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                    "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "cont.safetensors"}},
                    "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors"}},
                    "9": {"class_type": "LoraStackNode", "inputs": {"lora_name": "stack.safetensors"}},
                    "20": {"class_type": "H3C_Timeline", "inputs": {"clip": ["3", 0]}},
                    "21": {
                        "class_type": "H3C_ContinuationModel",
                        "inputs": {"model": ["1", 0], "continuation_model": ["2", 0], "segment": ["20", 3]},
                    },
                    "25": {"class_type": "H3C_ClipLoraRouter", "inputs": router_inputs},
                    "30": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["25", 0]}},
                    "31": {
                        "class_type": "KSampler",
                        "inputs": {"model": ["30", 0], "positive": ["20", 0], "latent_image": ["20", 2]},
                    },
                    "41": {
                        "class_type": "H3C_ContinuationModel",
                        "inputs": {"model": ["25", 0], "continuation_model": ["2", 0], "segment": ["20", 3]},
                    },
                    "42": {
                        "class_type": "KSampler",
                        "inputs": {"model": ["41", 0], "positive": ["20", 0], "latent_image": ["31", 0]},
                    },
                    "32": {
                        "class_type": "H3C_SaveSegment",
                        "inputs": {"images": ["42", 0], "segment": ["20", 3]},
                    },
                },
            }

        # 1. Router25 with side effects must NOT raise a false 422 and must NOT inject a second router.
        wf_side_effects = build_multi_cm_wf({"seam_lora_strength": 0.4, "lora_stack": ["9", 0]})
        full_r, single_r = profiles._upstream_connected_routers(
            wf_side_effects["api"], ["25", 0], "20", {"21", "41"}
        )
        self.assertEqual(full_r, {"25"})
        self.assertEqual(single_r, set())
        updated_se = profiles._inject_lora_overrides(copy.deepcopy(wf_side_effects), has_box_loras=True)
        routers_se = [
            nid for nid, n in updated_se["api"].items() if isinstance(n, dict) and n.get("class_type") == "H3C_ClipLoraRouter"
        ]
        self.assertEqual(routers_se, ["25"])
        self.assertEqual(updated_se["api"]["30"]["inputs"]["model"], ["25", 0])

        # 2. Side-effect-free Router25 with settings_loras + has_box_loras must NOT stack a 2nd router.
        wf_clean = build_multi_cm_wf()
        updated_clean = profiles._inject_lora_overrides(
            copy.deepcopy(wf_clean),
            settings_loras=[{"name": "style.safetensors", "strength_model": 0.7, "enabled": True}],
            has_box_loras=True,
        )
        routers_clean = [
            nid for nid, n in updated_clean["api"].items() if isinstance(n, dict) and n.get("class_type") == "H3C_ClipLoraRouter"
        ]
        self.assertEqual(routers_clean, ["25"])
        lora_id = updated_clean["api"]["30"]["inputs"]["model"][0]
        self.assertEqual(updated_clean["api"][lora_id]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(updated_clean["api"][lora_id]["inputs"]["model"], ["25", 0])

        # 3. Replacement source_link returned by _bypass_routers_upstream must be used before chaining
        # active_settings and the new router (never stacking onto the bypassed router's output).
        wf_direct_bypass = {
            "timeline_node": "20",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors"}},
                "20": {"class_type": "H3C_Timeline", "inputs": {"clip": ["3", 0]}},
                "25": {"class_type": "H3C_ClipLoraRouter", "inputs": {"model": ["1", 0], "segment": ["20", 3]}},
                "30": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["25", 0]}},
                "31": {
                    "class_type": "KSampler",
                    "inputs": {"model": ["30", 0], "positive": ["20", 0], "latent_image": ["20", 2]},
                },
                "32": {"class_type": "H3C_SaveSegment", "inputs": {"images": ["31", 0], "segment": ["20", 3]}},
            },
        }
        with mock.patch.object(profiles, "_upstream_connected_routers", return_value=(set(), {"25"})):
            updated_bypass = profiles._inject_lora_overrides(
                copy.deepcopy(wf_direct_bypass),
                settings_loras=[{"name": "style.safetensors", "strength_model": 0.7, "enabled": True}],
                has_box_loras=True,
            )
        bypass_api = updated_bypass["api"]
        new_router_id = bypass_api["30"]["inputs"]["model"][0]
        self.assertNotEqual(new_router_id, "25")
        self.assertEqual(bypass_api[new_router_id]["class_type"], "H3C_ClipLoraRouter")
        chained_lora_id = bypass_api[new_router_id]["inputs"]["model"][0]
        self.assertEqual(bypass_api[chained_lora_id]["class_type"], "LoraLoaderModelOnly")
        # Chained onto bypassed ["1", 0], NOT onto ["25", 0].
        self.assertEqual(bypass_api[chained_lora_id]["inputs"]["model"], ["1", 0])
        self.assertNotIn("25", profiles._upstream_model_nodes(bypass_api, bypass_api["30"]["inputs"]["model"]))

        # 4. Failed CLIP LoRA validation must raise 422 before _bypass_routers_upstream mutates the graph.
        wf_clip_err = {
            "timeline_node": "20",
            "api": {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "cont.safetensors"}},
                "15": {"class_type": "H3C_ClipLoraRouter", "inputs": {"model": ["1", 0], "segment": ["20", 3]}},
                "20": {"class_type": "H3C_Timeline", "inputs": {}},  # No clip input
                "21": {
                    "class_type": "H3C_ContinuationModel",
                    "inputs": {"model": ["15", 0], "continuation_model": ["2", 0], "segment": ["20", 3]},
                },
                "30": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["21", 0]}},
            },
        }
        with self.assertRaises(profiles.APIError) as ctx_clip_err:
            profiles._inject_lora_overrides(
                wf_clip_err,
                settings_loras=[{"name": "clip.safetensors", "strength_model": 0.0, "strength_clip": 0.5, "enabled": True}],
                has_box_loras=True,
            )
        self.assertEqual(ctx_clip_err.exception.status, 422)
        self.assertEqual(wf_clip_err["api"]["21"]["inputs"]["model"], ["15", 0])


class VramFitClipLorasTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lora_dir = Path(self.tmp.name)
        self.ckpt_path = self.lora_dir / "model.safetensors"
        self.te_path = self.lora_dir / "te.safetensors"
        self.vae_path = self.lora_dir / "vae.safetensors"
        self.lora_a = self.lora_dir / "stack_a.safetensors"
        self.lora_b = self.lora_dir / "clip_b.safetensors"
        self.ckpt_path.write_bytes(b"\x00" * (2 * 1024 * 1024))
        self.te_path.write_bytes(b"\x00" * (128 * 1024))
        self.vae_path.write_bytes(b"\x00" * (64 * 1024))
        self.lora_a.write_bytes(b"\x00" * (512 * 1024))
        self.lora_b.write_bytes(b"\x00" * (256 * 1024))

        self.fake_fp = types.ModuleType("folder_paths")
        files = {
            ("diffusion_models", "model.safetensors"): str(self.ckpt_path),
            ("text_encoders", "te.safetensors"): str(self.te_path),
            ("vae", "vae.safetensors"): str(self.vae_path),
            ("loras", "stack_a.safetensors"): str(self.lora_a),
            ("loras", "clip_b.safetensors"): str(self.lora_b),
        }
        self.fake_fp.get_full_path = lambda kind, name: files.get((kind, name))

    def test_router_registered_in_known_loaders_and_video_types(self):
        self.assertIn("H3C_ClipLoraRouter", vram_fit._KNOWN_LOADERS)
        self.assertIn("H3C_ClipLoraRouter", vram_fit.VIDEO_CLASS_TYPES)

    def test_estimate_prompt_vram_traces_lora_stack_and_timeline_overrides(self):
        tl_json = json.dumps({
            "version": 1,
            "requires": ["clip-loras-1"],
            "boxes": [{
                "id": "b1",
                "frames": 48,
                "seed": 1,
                "prompt": "Shot",
                "lora_overrides": [{"name": "clip_b.safetensors", "strength_model": 0.8, "enabled": True}],
            }],
        })
        prompt = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "model.safetensors"}},
            "2": {"class_type": "H3C_Timeline", "inputs": {"timeline": tl_json}},
            "3": {
                "class_type": "CR LoRA Stack",
                "inputs": {
                    "switch_1": "On",
                    "lora_name_1": "stack_a.safetensors",
                    "model_weight_1": 0.9,
                },
            },
            "4": {
                "class_type": "H3C_ClipLoraRouter",
                "inputs": {
                    "model": ["1", 0],
                    "segment": ["2", 0],
                    "lora_stack": ["3", 0],
                },
            },
        }
        with mock.patch.dict(sys.modules, {"folder_paths": self.fake_fp}):
            est = vram_fit.estimate_prompt_vram(prompt)

        self.assertFalse(est.unknown)
        self.assertEqual(est.peak_stage_bytes, 2 * 1024 * 1024 + 512 * 1024 + 256 * 1024)
        self.assertTrue(est.is_video)

    def test_estimate_prompt_vram_traces_ph3_still_lora_stack(self):
        prompt = {
            "1": {
                "class_type": "LoraStackNode",
                "inputs": {"lora_name": "stack_a.safetensors", "strength_model": 0.7},
            },
            "2": {
                "class_type": "H3C_PH3ImageStill",
                "inputs": {
                    "diffusion_model": "model.safetensors",
                    "text_encoder": "te.safetensors",
                    "vae": "vae.safetensors",
                    "lora_stack": ["1", 0],
                },
            },
        }
        with mock.patch.dict(sys.modules, {"folder_paths": self.fake_fp}):
            est = vram_fit.estimate_prompt_vram(prompt)
        self.assertFalse(est.unknown)
        self.assertEqual(est.peak_stage_bytes, 2 * 1024 * 1024 + 512 * 1024)
        self.assertFalse(est.is_video)

    def test_estimate_prompt_vram_returns_unknown_for_missing_or_dynamic_lora(self):
        # Missing LoRA file on disk -> unknown=True
        tl_missing = json.dumps({
            "version": 1,
            "requires": ["clip-loras-1"],
            "boxes": [{
                "id": "b1",
                "frames": 48,
                "seed": 1,
                "prompt": "Shot",
                "lora_overrides": [{"name": "not_installed.safetensors", "strength_model": 0.8}],
            }],
        })
        prompt_missing = {
            "1": {"class_type": "H3C_Timeline", "inputs": {"timeline": tl_missing}},
            "2": {"class_type": "H3C_ClipLoraRouter", "inputs": {"segment": ["1", 0]}},
        }
        with mock.patch.dict(sys.modules, {"folder_paths": self.fake_fp}):
            est_missing = vram_fit.estimate_prompt_vram(prompt_missing)
        self.assertTrue(est_missing.unknown)

        # Dynamic linked LoRA name in stack -> unknown=True
        prompt_dynamic = {
            "1": {"class_type": "DynamicStringNode", "inputs": {}},
            "2": {"class_type": "LoraStackNode", "inputs": {"lora_name": ["1", 0]}},
            "3": {"class_type": "H3C_ClipLoraRouter", "inputs": {"lora_stack": ["2", 0]}},
        }
        with mock.patch.dict(sys.modules, {"folder_paths": self.fake_fp}):
            est_dynamic = vram_fit.estimate_prompt_vram(prompt_dynamic)
        self.assertTrue(est_dynamic.unknown)

    def test_should_unload_local_llm_respects_lora_stage(self):
        est = vram_fit.PromptVramEstimate(
            needs_gpu=True,
            is_video=True,
            peak_stage_bytes=4 * vram_fit.GIB,
            unknown=False,
            reason="known video loaders",
        )
        # Required for video = 4 GiB + 2 GiB min_inf + 6 GiB VIDEO_SAFETY_MARGIN_BYTES = 12 GiB
        unload_fit, _ = vram_fit.should_unload_local_llm(
            {},
            estimate=est,
            effective_free=13 * vram_fit.GIB,
            min_inference=2 * vram_fit.GIB,
        )
        unload_tight, _ = vram_fit.should_unload_local_llm(
            {},
            estimate=est,
            effective_free=11 * vram_fit.GIB,
            min_inference=2 * vram_fit.GIB,
        )
        self.assertFalse(unload_fit)
        self.assertTrue(unload_tight)

    def test_resolve_timeline_lora_overrides_respects_node_input_render_box(self):
        # Box 1 uses clip_b (256 KiB); Box 2 uses stack_a (512 KiB).
        tl_json = json.dumps({
            "version": 1,
            "requires": ["clip-loras-1"],
            "boxes": [
                {
                    "id": "b1",
                    "frames": 48,
                    "seed": 1,
                    "prompt": "Shot 1",
                    "lora_overrides": [{"name": "clip_b.safetensors", "strength_model": 0.8, "enabled": True}],
                },
                {
                    "id": "b2",
                    "frames": 48,
                    "seed": 2,
                    "prompt": "Shot 2",
                    "lora_overrides": [{"name": "stack_a.safetensors", "strength_model": 0.9, "enabled": True}],
                },
            ],
        })
        base_prompt = lambda tl_inputs: {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "model.safetensors"}},
            "2": {"class_type": "H3C_Timeline", "inputs": tl_inputs},
            "3": {"class_type": "H3C_ClipLoraRouter", "inputs": {"model": ["1", 0], "segment": ["2", 0]}},
        }
        with mock.patch.dict(sys.modules, {"folder_paths": self.fake_fp}):
            # Node input render_box=1 selects box 1 only (256 KiB, not box 2's 512 KiB).
            est_box1 = vram_fit.estimate_prompt_vram(base_prompt({"timeline": tl_json, "render_box": 1}))
            self.assertFalse(est_box1.unknown)
            self.assertEqual(est_box1.peak_stage_bytes, 2 * 1024 * 1024 + 256 * 1024)

            # Node input render_box=2 selects box 2 (512 KiB).
            est_box2 = vram_fit.estimate_prompt_vram(base_prompt({"timeline": tl_json, "render_box": 2}))
            self.assertFalse(est_box2.unknown)
            self.assertEqual(est_box2.peak_stage_bytes, 2 * 1024 * 1024 + 512 * 1024)

            # Node input render_box=0 (auto) peaks across all boxes (512 KiB).
            est_auto = vram_fit.estimate_prompt_vram(base_prompt({"timeline": tl_json, "render_box": 0}))
            self.assertFalse(est_auto.unknown)
            self.assertEqual(est_auto.peak_stage_bytes, 2 * 1024 * 1024 + 512 * 1024)

            # Node input render_box=0 falls back to timeline JSON render_box if present.
            tl_with_json_rb = json.dumps({**json.loads(tl_json), "render_box": 1})
            est_fallback = vram_fit.estimate_prompt_vram(base_prompt({"timeline": tl_with_json_rb, "render_box": 0}))
            self.assertFalse(est_fallback.unknown)
            self.assertEqual(est_fallback.peak_stage_bytes, 2 * 1024 * 1024 + 256 * 1024)

            # Node input render_box takes precedence over timeline JSON render_box.
            est_override = vram_fit.estimate_prompt_vram(base_prompt({"timeline": tl_with_json_rb, "render_box": 2}))
            self.assertFalse(est_override.unknown)
            self.assertEqual(est_override.peak_stage_bytes, 2 * 1024 * 1024 + 512 * 1024)


if __name__ == "__main__":
    unittest.main()
