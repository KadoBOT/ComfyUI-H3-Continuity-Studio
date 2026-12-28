"""Pure-Python unit & schema-drift tests for shared continuity resolution, disk cache hashing, and run provenance.

Runs without ComfyUI or PyTorch installed by installing lightweight module stubs (mirroring
``tests/test_clip_lora_overrides.py``) and verifying ``define_schema`` inputs via AST extraction.
"""

from __future__ import annotations

import ast
import os
import shutil
import sys
import tempfile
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
            sys.modules[_mod_name] = types.ModuleType(_mod_name)

if "comfy_execution" in sys.modules and "comfy_execution.graph_utils" in sys.modules:
    sys.modules["comfy_execution"].graph_utils = sys.modules["comfy_execution.graph_utils"]
    if not hasattr(sys.modules["comfy_execution.graph_utils"], "ExecutionBlocker"):
        sys.modules["comfy_execution.graph_utils"].ExecutionBlocker = object
    if not hasattr(sys.modules["comfy_execution.graph_utils"], "is_link"):
        def _stub_is_link(value):
            return isinstance(value, (list, tuple)) and len(value) == 2 and isinstance(value[0], (str, int)) and isinstance(value[1], int)
        sys.modules["comfy_execution.graph_utils"].is_link = _stub_is_link

if "comfy_extras" in sys.modules and "comfy_extras.nodes_audio" in sys.modules:
    sys.modules["comfy_extras"].nodes_audio = sys.modules["comfy_extras.nodes_audio"]
    if not hasattr(sys.modules["comfy_extras.nodes_audio"], "load"):
        sys.modules["comfy_extras.nodes_audio"].load = None
if "numpy" in sys.modules and not hasattr(sys.modules["numpy"], "array"):
    sys.modules["numpy"].array = lambda *a, **kw: None
    sys.modules["numpy"].float32 = float
    sys.modules["numpy"].ndarray = object
if "comfy" in sys.modules and "comfy.nested_tensor" in sys.modules:
    sys.modules["comfy"].nested_tensor = sys.modules["comfy.nested_tensor"]
if "torch" in sys.modules and not hasattr(sys.modules["torch"], "Tensor"):
    class _StubTensor:
        pass
    sys.modules["torch"].Tensor = _StubTensor
    sys.modules["torch"].tensor = lambda *a, **kw: None
    sys.modules["torch"].float32 = float
    sys.modules["torch"].nn = sys.modules["torch.nn"]
if "torch.nn" in sys.modules and "torch.nn.functional" in sys.modules and not hasattr(sys.modules["torch.nn"], "functional"):
    sys.modules["torch.nn"].functional = sys.modules["torch.nn.functional"]
if "PIL" in sys.modules and "PIL.Image" in sys.modules and not hasattr(sys.modules["PIL"], "Image"):
    sys.modules["PIL"].Image = sys.modules["PIL.Image"]
if "jsonschema" in sys.modules and not hasattr(sys.modules["jsonschema"], "Draft202012Validator"):
    class _StubValidator:
        def __init__(self, *args, **kwargs):
            pass

        def iter_errors(self, *args, **kwargs):
            return []

    sys.modules["jsonschema"].Draft202012Validator = _StubValidator
if "aiohttp" in sys.modules and not hasattr(sys.modules["aiohttp"], "ClientError"):
    sys.modules["aiohttp"].ClientError = Exception
if "safetensors" in sys.modules and not hasattr(sys.modules["safetensors"], "safe_open"):
    sys.modules["safetensors"].safe_open = None
    sys.modules["safetensors"].SafetensorError = Exception
if "safetensors.torch" in sys.modules and not hasattr(sys.modules["safetensors.torch"], "save_file"):
    sys.modules["safetensors.torch"].save_file = None
    sys.modules["safetensors.torch"].load_file = None
if "folder_paths" in sys.modules and not hasattr(sys.modules["folder_paths"], "get_full_path"):
    sys.modules["folder_paths"].get_full_path = lambda folder, name: None
    sys.modules["folder_paths"].get_output_directory = lambda: tempfile.gettempdir()

if "comfy_api" not in sys.modules:
    try:
        __import__("comfy_api.latest")
    except ImportError:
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
            AnyType = _Slot

            class Autogrow:
                class TemplatePrefix:
                    def __init__(self, *args, **kwargs):
                        pass

                class Input:
                    def __init__(self, *args, **kwargs):
                        pass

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

from h3_continuity import continuity_resolution, disk_cache, run_record  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class _MiniPrompt:
    def __init__(self, nodes_map):
        self._nodes = nodes_map

    def has_node(self, node_id):
        return str(node_id) in self._nodes

    def get_node(self, node_id):
        return self._nodes[str(node_id)]


def _extract_define_schema_inputs(file_path: Path, class_name: str) -> list[str]:
    """Parse `class_name.define_schema` inputs=[...] input names from source AST."""
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "define_schema":
                    for stmt in ast.walk(item):
                        if isinstance(stmt, ast.keyword) and stmt.arg == "inputs" and isinstance(stmt.value, ast.List):
                            names = []
                            for elt in stmt.value.elts:
                                if isinstance(elt, ast.Call) and elt.args and isinstance(elt.args[0], ast.Constant):
                                    names.append(str(elt.args[0].value))
                            return names
    raise AssertionError(f"Could not extract define_schema inputs for {class_name} from {file_path}")


class ContinuityResolutionGraphHasherTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="h3c-cont-res-")
        self.addCleanup(shutil.rmtree, self.tmpdir, True)

    def _write_file(self, rel_path: str, payload: bytes, bump_ns: int = 0) -> Path:
        path = Path(self.tmpdir) / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        if bump_ns:
            st = os.stat(path)
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + bump_ns))
        return path

    def _resolve_folder(self, folder: str, filename: str):
        path = Path(self.tmpdir) / folder / filename
        return str(path) if path.is_file() else None

    def _hash_node(self, prompt_dict, target_id, outputs_map=None, keys=None):
        outputs_map = outputs_map or {}
        keys = keys or {("tl", 1): "key0"}
        hasher = disk_cache.GraphHasher(_MiniPrompt(prompt_dict), keys, lambda nid: outputs_map.get(str(nid)))
        with mock.patch.object(disk_cache, "node_class", lambda name: None):
            return hasher.node(target_id)

    def test_weight_fingerprint_for_path_caches_and_invalidates_on_change(self):
        p = self._write_file("bundled/seam.safetensors", b"seam-v1" * 16)
        fp1 = disk_cache.weight_fingerprint_for_path(p)
        self.assertIsNotNone(fp1)
        self.assertEqual(len(fp1), 16)
        self.assertEqual(fp1, disk_cache.weight_fingerprint_for_path(str(p)))

        self._write_file("bundled/seam.safetensors", b"seam-v2" * 16, bump_ns=2_000_000)
        fp2 = disk_cache.weight_fingerprint_for_path(p)
        self.assertNotEqual(fp1, fp2)
        self.assertIsNone(disk_cache.weight_fingerprint_for_path(Path(self.tmpdir) / "missing.safetensors"))

    def test_continuation_model_seam_lora_hashing_and_invariance(self):
        seam_file = self._write_file("weights/h3_seam_continuity_lora_v1.safetensors", b"lora-bytes-v1" * 16)
        fresh = types.SimpleNamespace(carried_video=None)
        continuing = types.SimpleNamespace(carried_video="carried")

        def graph(*, strength=None, scoped=None, link_cont=True):
            sw_inputs = {"model": ["base", 0], "segment": ["tl", 3]}
            if link_cont:
                sw_inputs["continuation_model"] = ["cont", 0]
            if strength is not None:
                sw_inputs["seam_lora_strength"] = strength
            if scoped is not None:
                sw_inputs["seam_lora_scoped"] = scoped
            return {
                "base": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "cont": {"class_type": "UNETLoader", "inputs": {"unet_name": "cont.safetensors"}},
                "tl": {"class_type": "H3C_Timeline", "inputs": {}},
                "switch": {"class_type": "H3C_ContinuationModel", "inputs": sw_inputs},
            }

        with mock.patch.object(continuity_resolution, "seam_lora_path", return_value=seam_file):
            # Inactive states (fresh or strength=0.0): identical hash regardless of seam_lora_scoped.
            h_fresh_default = self._hash_node(graph(), "switch", {"tl": (None, None, None, [fresh])})
            h_fresh_scoped = self._hash_node(
                graph(strength=0.8, scoped=True), "switch", {"tl": (None, None, None, [fresh])}
            )
            self.assertEqual(h_fresh_default, h_fresh_scoped)

            h_cont_zero_off = self._hash_node(
                graph(strength=0.0, scoped=False), "switch", {"tl": (None, None, None, [continuing])}
            )
            h_cont_zero_on = self._hash_node(
                graph(strength=0.0, scoped=True), "switch", {"tl": (None, None, None, [continuing])}
            )
            h_cont_omitted = self._hash_node(graph(), "switch", {"tl": (None, None, None, [continuing])})
            self.assertEqual(h_cont_omitted, h_cont_zero_off)
            self.assertEqual(h_cont_zero_off, h_cont_zero_on)

            # Active seam LoRA on continuing clip: strength, scoped, and file bytes all affect hash.
            h_cont_active_global = self._hash_node(
                graph(strength=0.8, scoped=False), "switch", {"tl": (None, None, None, [continuing])}
            )
            h_cont_active_scoped = self._hash_node(
                graph(strength=0.8, scoped=True), "switch", {"tl": (None, None, None, [continuing])}
            )
            self.assertNotEqual(h_cont_zero_off, h_cont_active_global)
            self.assertNotEqual(h_cont_active_global, h_cont_active_scoped)

            # Normalized float equivalence: 1 vs 1.0 produces the same hash.
            h_int = self._hash_node(graph(strength=1, scoped=False), "switch", {"tl": (None, None, None, [continuing])})
            h_flt = self._hash_node(graph(strength=1.0, scoped=False), "switch", {"tl": (None, None, None, [continuing])})
            self.assertEqual(h_int, h_flt)

            # Overwriting bundled seam LoRA bytes busts the active hash.
            self._write_file("weights/h3_seam_continuity_lora_v1.safetensors", b"lora-bytes-v2" * 16, bump_ns=2_000_000)
            h_cont_active_v2 = self._hash_node(
                graph(strength=0.8, scoped=False), "switch", {"tl": (None, None, None, [continuing])}
            )
            self.assertNotEqual(h_cont_active_global, h_cont_active_v2)

    def test_clip_lora_router_hashes_active_branch_links_overrides_and_weights(self):
        self._write_file("loras/style.safetensors", b"style-v1" * 16)
        self._write_file("loras/disabled.safetensors", b"off-v1" * 16)

        def graph(*, clip_tag="clip-a", stack_tag="stack-a", base_tag="base-a", cont_tag="cont-a", link_cont=True):
            router_inputs = {
                "model": ["base", 0],
                "segment": ["tl", 3],
                "clip": ["clip_node", 0],
                "lora_stack": ["stack_node", 0],
            }
            if link_cont:
                router_inputs["continuation_model"] = ["cont", 0]
            return {
                "base": {"class_type": "UNETLoader", "inputs": {"unet_name": base_tag}},
                "cont": {"class_type": "UNETLoader", "inputs": {"unet_name": cont_tag}},
                "clip_node": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_tag}},
                "stack_node": {"class_type": "LoraStacker", "inputs": {"tag": stack_tag}},
                "tl": {"class_type": "H3C_Timeline", "inputs": {}},
                "router": {"class_type": "H3C_ClipLoraRouter", "inputs": router_inputs},
            }

        with mock.patch.object(disk_cache.folder_paths, "get_full_path", side_effect=self._resolve_folder):
            fresh_none = types.SimpleNamespace(carried_video=None, lora_overrides=[])
            fresh_ignored = types.SimpleNamespace(
                carried_video=None,
                lora_overrides=[
                    {"name": "disabled.safetensors", "enabled": False, "strength_model": 1.0},
                    {"name": "style.safetensors", "enabled": True, "strength_model": 0.0, "strength_clip": 0.0},
                    {"name": "None", "enabled": True, "strength_model": 0.5},
                ],
            )
            fresh_active = types.SimpleNamespace(
                carried_video=None,
                lora_overrides=[{"name": "style.safetensors", "enabled": True, "strength_model": 0.7, "strength_clip": 0.2}],
            )
            cont_active = types.SimpleNamespace(
                carried_video="carried",
                lora_overrides=[{"name": "style.safetensors", "enabled": True, "strength_model": 0.7, "strength_clip": 0.2}],
            )

            h_none = self._hash_node(graph(), "router", {"tl": (None, None, None, [fresh_none])})
            h_ignored = self._hash_node(graph(), "router", {"tl": (None, None, None, [fresh_ignored])})
            self.assertEqual(h_none, h_ignored)

            # Inactive continuation_model edit ignored on fresh clip; clip & lora_stack preserved.
            self.assertEqual(
                h_none,
                self._hash_node(graph(cont_tag="cont-b"), "router", {"tl": (None, None, None, [fresh_none])}),
            )
            self.assertNotEqual(
                h_none,
                self._hash_node(graph(clip_tag="clip-b"), "router", {"tl": (None, None, None, [fresh_none])}),
            )
            self.assertNotEqual(
                h_none,
                self._hash_node(graph(stack_tag="stack-b"), "router", {"tl": (None, None, None, [fresh_none])}),
            )

            # Active override changes hash; continuing branch switches to continuation_model.
            h_active = self._hash_node(graph(), "router", {"tl": (None, None, None, [fresh_active])})
            self.assertNotEqual(h_none, h_active)
            h_cont = self._hash_node(graph(), "router", {"tl": (None, None, None, [cont_active])})
            self.assertNotEqual(h_active, h_cont)

            # Overwriting the referenced LoRA file changes the hash.
            self._write_file("loras/style.safetensors", b"style-v2" * 16, bump_ns=2_000_000)
            h_active_v2 = self._hash_node(graph(), "router", {"tl": (None, None, None, [fresh_active])})
            self.assertNotEqual(h_active, h_active_v2)

            # Missing or invalid segment raises Uncacheable.
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(graph(), "router", {})
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(graph(), "router", {"tl": (None, None, None, [object()])})

    def test_timeline_and_unlinked_router_strength_clip_cache_hashing(self):
        self._write_file("loras/style.safetensors", b"style-v1" * 16)
        self._write_file("loras/clip_only.safetensors", b"clip-only-v1" * 16)

        def make_graph(*, router_clip=False, tl_json=None):
            router_inputs = {
                "model": ["base", 0],
                "segment": ["tl", 3],
            }
            if router_clip:
                router_inputs["clip"] = ["clip_node", 0]
            tl_inputs = {"clip": ["clip_node", 0]}
            if tl_json is not None:
                tl_inputs["timeline"] = tl_json
            return {
                "base": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "clip_node": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors"}},
                "tl": {"class_type": "H3C_Timeline", "inputs": tl_inputs},
                "router": {"class_type": "H3C_ClipLoraRouter", "inputs": router_inputs},
            }

        with mock.patch.object(disk_cache.folder_paths, "get_full_path", side_effect=self._resolve_folder):
            seg_none = types.SimpleNamespace(carried_video=None, lora_overrides=[])
            seg_model_only = types.SimpleNamespace(
                carried_video=None,
                lora_overrides=[{"name": "style.safetensors", "enabled": True, "strength_model": 0.7, "strength_clip": 0.0}],
            )
            seg_model_and_clip = types.SimpleNamespace(
                carried_video=None,
                lora_overrides=[{"name": "style.safetensors", "enabled": True, "strength_model": 0.7, "strength_clip": 0.4}],
            )
            seg_model_and_clip_2 = types.SimpleNamespace(
                carried_video=None,
                lora_overrides=[{"name": "style.safetensors", "enabled": True, "strength_model": 0.7, "strength_clip": 0.8}],
            )
            seg_clip_only = types.SimpleNamespace(
                carried_video=None,
                lora_overrides=[{"name": "clip_only.safetensors", "enabled": True, "strength_model": 0.0, "strength_clip": 0.5}],
            )

            # Unlinked router: editing strength_clip or adding clip-only overrides does NOT invalidate router cache.
            h_router_mo = self._hash_node(make_graph(router_clip=False), "router", {"tl": (None, None, None, [seg_model_only])})
            h_router_mc = self._hash_node(make_graph(router_clip=False), "router", {"tl": (None, None, None, [seg_model_and_clip])})
            h_router_mc2 = self._hash_node(make_graph(router_clip=False), "router", {"tl": (None, None, None, [seg_model_and_clip_2])})
            self.assertEqual(h_router_mo, h_router_mc)
            self.assertEqual(h_router_mc, h_router_mc2)

            h_router_none = self._hash_node(make_graph(router_clip=False), "router", {"tl": (None, None, None, [seg_none])})
            h_router_clip_only = self._hash_node(make_graph(router_clip=False), "router", {"tl": (None, None, None, [seg_clip_only])})
            self.assertEqual(h_router_none, h_router_clip_only)

            # Linked router: editing strength_clip DOES invalidate router cache.
            h_linked_mo = self._hash_node(make_graph(router_clip=True), "router", {"tl": (None, None, None, [seg_model_only])})
            h_linked_mc = self._hash_node(make_graph(router_clip=True), "router", {"tl": (None, None, None, [seg_model_and_clip])})
            self.assertNotEqual(h_linked_mo, h_linked_mc)

            # H3C_Timeline: editing strength_clip invalidates H3C_Timeline cache; strength_clip=0.0 matches no overrides.
            h_tl_none = self._hash_node(make_graph(), "tl", {"tl": (None, None, None, [seg_none])})
            h_tl_mo = self._hash_node(make_graph(), "tl", {"tl": (None, None, None, [seg_model_only])})
            h_tl_mc = self._hash_node(make_graph(), "tl", {"tl": (None, None, None, [seg_model_and_clip])})
            h_tl_mc2 = self._hash_node(make_graph(), "tl", {"tl": (None, None, None, [seg_model_and_clip_2])})
            self.assertEqual(h_tl_none, h_tl_mo)
            self.assertNotEqual(h_tl_mo, h_tl_mc)
            self.assertNotEqual(h_tl_mc, h_tl_mc2)

            # Overwriting the LoRA file on disk invalidates H3C_Timeline cache when strength_clip != 0.0.
            self._write_file("loras/style.safetensors", b"style-v2" * 16, bump_ns=2_000_000)
            h_tl_mc_v2 = self._hash_node(make_graph(), "tl", {"tl": (None, None, None, [seg_model_and_clip])})
            self.assertNotEqual(h_tl_mc, h_tl_mc_v2)

    def test_continuity_protection_passthrough_ignores_seam_adapter_strength_and_future_widgets(self):
        def graph(*, enabled=False, seam_adapter_strength=None, future_widget=None):
            prot_inputs = {
                "model": ["m", 0],
                "latent": ["tl", 1],
                "segment": ["tl", 3],
                "enabled": enabled,
                "strength": 0.7,
                "mode": "full",
                "attention_balance": 1.0,
                "attention_blocks": "20-40",
                "feature_guard": 0.55,
                "tail_noise_aug": 0.0,
            }
            if seam_adapter_strength is not None:
                prot_inputs["seam_adapter_strength"] = seam_adapter_strength
            if future_widget is not None:
                prot_inputs["future_protection_widget"] = future_widget
            return {
                "m": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "tl": {"class_type": "H3C_Timeline", "inputs": {}},
                "prot": {"class_type": "H3C_ContinuityProtection", "inputs": prot_inputs},
            }

        # Disabled passthrough: absent, 0.0, 0.5, and unknown future protection widgets all hash identically.
        h_absent = self._hash_node(graph(enabled=False), "prot")
        h_zero = self._hash_node(graph(enabled=False, seam_adapter_strength=0.0), "prot")
        h_half = self._hash_node(graph(enabled=False, seam_adapter_strength=0.5, future_widget=42), "prot")
        self.assertEqual(h_absent, h_zero)
        self.assertEqual(h_zero, h_half)

        # Fresh passthrough (enabled=True, passthrough_reason truthy): also ignores seam_adapter_strength.
        fake_prot_mod = types.ModuleType("h3_continuity.protection")
        fake_prot_mod.passthrough_reason = lambda seg: "Fresh clip." if getattr(seg, "carried_video", None) is None else None
        fresh_seg = types.SimpleNamespace(carried_video=None)
        cont_seg = types.SimpleNamespace(carried_video="carried")
        with mock.patch.dict(sys.modules, {"h3_continuity.protection": fake_prot_mod}):
            h_fresh_0 = self._hash_node(
                graph(enabled=True, seam_adapter_strength=0.0), "prot", {"tl": (None, None, None, [fresh_seg])}
            )
            h_fresh_5 = self._hash_node(
                graph(enabled=True, seam_adapter_strength=0.5), "prot", {"tl": (None, None, None, [fresh_seg])}
            )
            self.assertEqual(h_fresh_0, h_fresh_5)
            # Active protection remains uncacheable.
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(
                    graph(enabled=True, seam_adapter_strength=0.5), "prot", {"tl": (None, None, None, [cont_seg])}
                )

    def test_run_record_generation_records_and_omits_bundled_seam_lora(self):
        seam_file = self._write_file("weights/h3_seam_continuity_lora_v1.safetensors", b"seam-prov-v1" * 16)

        def prompt(*, strength=0.0, scoped=False):
            return {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "h3_video.safetensors"}},
                "2": {
                    "class_type": "H3C_ContinuationModel",
                    "inputs": {
                        "model": ["1", 0],
                        "segment": ["3", 3],
                        "seam_lora_strength": strength,
                        "seam_lora_scoped": scoped,
                    },
                },
                "3": {"class_type": "H3C_Timeline", "inputs": {}},
                "4": {"class_type": "Sampler", "inputs": {"model": ["2", 0], "latent": ["3", 1]}},
                "5": {"class_type": "H3C_SaveSegment", "inputs": {"segment": ["3", 3], "latent": ["4", 0]}},
            }

        with mock.patch.object(continuity_resolution, "seam_lora_path", return_value=seam_file), \
                mock.patch.object(disk_cache.folder_paths, "get_full_path", return_value=None):
            # Fresh clip: omitted even when strength > 0.
            gen_fresh = run_record.generation(prompt(strength=0.8, scoped=True), "5", continues=False)
            self.assertEqual(gen_fresh["loras"], [])
            self.assertNotIn("fingerprints", gen_fresh)

            # Continuing clip with strength == 0.0: omitted.
            gen_zero = run_record.generation(prompt(strength=0.0, scoped=True), "5", continues=True)
            self.assertEqual(gen_zero["loras"], [])
            self.assertNotIn("fingerprints", gen_zero)

            # Continuing clip with strength > 0: recorded with name, strength, scoped, and fingerprint.
            gen_active = run_record.generation(prompt(strength=0.75, scoped=True), "5", continues=True)
            expected_name = continuity_resolution.SEAM_LORA_FILENAME
            self.assertEqual(
                gen_active["loras"],
                [{"name": expected_name, "strength": 0.75, "scoped": True}],
            )
            self.assertEqual(
                gen_active["fingerprints"].get(expected_name),
                disk_cache.weight_fingerprint_for_path(seam_file),
            )

    def test_clip_lora_router_seam_lora_hashing_and_invariance(self):
        seam_file = self._write_file("weights/h3_seam_continuity_lora_v1.safetensors", b"router-seam-v1" * 16)
        fresh = types.SimpleNamespace(carried_video=None, lora_overrides=[])
        continuing = types.SimpleNamespace(carried_video="carried", lora_overrides=[])

        def graph(*, strength=None, scoped=None, link_cont=True):
            router_inputs = {"model": ["base", 0], "segment": ["tl", 3]}
            if link_cont:
                router_inputs["continuation_model"] = ["cont", 0]
            if strength is not None:
                router_inputs["seam_lora_strength"] = strength
            if scoped is not None:
                router_inputs["seam_lora_scoped"] = scoped
            return {
                "base": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "cont": {"class_type": "UNETLoader", "inputs": {"unet_name": "cont.safetensors"}},
                "tl": {"class_type": "H3C_Timeline", "inputs": {}},
                "router": {"class_type": "H3C_ClipLoraRouter", "inputs": router_inputs},
            }

        with mock.patch.object(continuity_resolution, "seam_lora_path", return_value=seam_file):
            # Fresh clip ignores seam_lora_strength and seam_lora_scoped.
            h_fresh_default = self._hash_node(graph(), "router", {"tl": (None, None, None, [fresh])})
            h_fresh_active = self._hash_node(
                graph(strength=0.8, scoped=True), "router", {"tl": (None, None, None, [fresh])}
            )
            self.assertEqual(h_fresh_default, h_fresh_active)

            # Continuing clip with strength == 0.0 matches omitted default regardless of scoped.
            h_cont_omitted = self._hash_node(graph(), "router", {"tl": (None, None, None, [continuing])})
            h_cont_zero_off = self._hash_node(
                graph(strength=0.0, scoped=False), "router", {"tl": (None, None, None, [continuing])}
            )
            h_cont_zero_on = self._hash_node(
                graph(strength=0.0, scoped=True), "router", {"tl": (None, None, None, [continuing])}
            )
            self.assertEqual(h_cont_omitted, h_cont_zero_off)
            self.assertEqual(h_cont_zero_off, h_cont_zero_on)

            # Active seam LoRA on continuing clip invalidates on strength, scoped toggle, and file bytes.
            h_cont_global = self._hash_node(
                graph(strength=0.6, scoped=False), "router", {"tl": (None, None, None, [continuing])}
            )
            h_cont_scoped = self._hash_node(
                graph(strength=0.6, scoped=True), "router", {"tl": (None, None, None, [continuing])}
            )
            h_cont_stronger = self._hash_node(
                graph(strength=0.9, scoped=False), "router", {"tl": (None, None, None, [continuing])}
            )
            self.assertNotEqual(h_cont_zero_off, h_cont_global)
            self.assertNotEqual(h_cont_global, h_cont_scoped)
            self.assertNotEqual(h_cont_global, h_cont_stronger)

            # Normalized float equivalence: 1 vs 1.0 hashes identically.
            h_int = self._hash_node(graph(strength=1, scoped=False), "router", {"tl": (None, None, None, [continuing])})
            h_flt = self._hash_node(graph(strength=1.0, scoped=False), "router", {"tl": (None, None, None, [continuing])})
            self.assertEqual(h_int, h_flt)

            # Overwriting bundled seam LoRA bytes busts the active hash.
            self._write_file("weights/h3_seam_continuity_lora_v1.safetensors", b"router-seam-v2" * 16, bump_ns=2_000_000)
            h_cont_v2 = self._hash_node(
                graph(strength=0.6, scoped=False), "router", {"tl": (None, None, None, [continuing])}
            )
            self.assertNotEqual(h_cont_global, h_cont_v2)

    def test_run_record_generation_records_and_omits_bundled_seam_lora_on_clip_lora_router(self):
        seam_file = self._write_file("weights/h3_seam_continuity_lora_v1.safetensors", b"router-prov-v1" * 16)
        style_file = self._write_file("loras/style.safetensors", b"style-prov-v1" * 16)

        def prompt(*, strength=0.0, scoped=False):
            return {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "h3_video.safetensors"}},
                "2": {
                    "class_type": "H3C_ClipLoraRouter",
                    "inputs": {
                        "model": ["1", 0],
                        "segment": ["3", 3],
                        "seam_lora_strength": strength,
                        "seam_lora_scoped": scoped,
                    },
                },
                "3": {"class_type": "H3C_Timeline", "inputs": {}},
                "4": {"class_type": "Sampler", "inputs": {"model": ["2", 0], "latent": ["3", 1]}},
                "5": {"class_type": "H3C_SaveSegment", "inputs": {"segment": ["3", 3], "latent": ["4", 0]}},
            }

        with mock.patch.object(continuity_resolution, "seam_lora_path", return_value=seam_file), \
                mock.patch.object(disk_cache.folder_paths, "get_full_path", side_effect=self._resolve_folder):
            # Fresh clip: seam LoRA omitted even when strength > 0.
            gen_fresh = run_record.generation(prompt(strength=0.6, scoped=True), "5", continues=False)
            self.assertEqual(gen_fresh["loras"], [])
            self.assertNotIn("fingerprints", gen_fresh)

            # Continuing clip with strength == 0.0: seam LoRA omitted.
            gen_zero = run_record.generation(prompt(strength=0.0, scoped=True), "5", continues=True)
            self.assertEqual(gen_zero["loras"], [])
            self.assertNotIn("fingerprints", gen_zero)

            # Continuing clip with strength > 0 + per-clip override: both recorded with fingerprints.
            gen_active = run_record.generation(
                prompt(strength=0.6, scoped=True),
                "5",
                continues=True,
                lora_overrides=[{"name": "style.safetensors", "strength_model": 0.8, "enabled": True}],
            )
            expected_name = continuity_resolution.SEAM_LORA_FILENAME
            self.assertEqual(
                gen_active["loras"],
                [
                    {"name": expected_name, "strength": 0.6, "scoped": True},
                    {"name": "style.safetensors", "strength": 0.8},
                ],
            )
            self.assertEqual(
                gen_active["fingerprints"].get(expected_name),
                disk_cache.weight_fingerprint_for_path(seam_file),
            )
            self.assertEqual(
                gen_active["fingerprints"].get("style.safetensors"),
                disk_cache.weight_fingerprint_for_path(style_file),
            )


class ContinuitySchemaDriftAstTest(unittest.TestCase):
    def test_every_continuity_node_schema_input_is_classified(self):
        targets = {
            "H3C_ContinuationModel": ROOT / "h3_continuity" / "nodes.py",
            "H3C_ClipLoraRouter": ROOT / "h3_continuity" / "nodes.py",
            "H3C_ContinuityProtection": ROOT / "h3_continuity" / "protection.py",
        }
        for node_id, source_file in targets.items():
            schema_inputs = set(_extract_define_schema_inputs(source_file, node_id))
            classified_inputs = set(continuity_resolution.CONTINUITY_NODE_INPUTS[node_id].keys())
            self.assertEqual(
                schema_inputs,
                classified_inputs,
                f"Schema drift on {node_id}: unclassified={sorted(schema_inputs - classified_inputs)}, "
                f"stale={sorted(classified_inputs - schema_inputs)}",
            )


if __name__ == "__main__":
    unittest.main()
