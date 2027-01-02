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
                "stack_node": {"class_type": "LoraStacker", "inputs": {"lora_name_1": stack_tag, "lora_wt_1": 1.0}},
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

        # Passthrough skips node["is_changed"] even when H3C_ContinuityProtection defines fingerprint_inputs (#465).
        class _FingerprintedProtection:
            @classmethod
            def fingerprint_inputs(cls, **kwargs):
                return "seam-fp"

        g_no_ic = graph(enabled=False, seam_adapter_strength=0.0)
        g_nan_ic = graph(enabled=False, seam_adapter_strength=0.5)
        g_nan_ic["prot"]["is_changed"] = float("nan")
        g_v1_ic = graph(enabled=False, seam_adapter_strength=0.0)
        g_v1_ic["prot"]["is_changed"] = "seam-v1"
        g_v2_ic = graph(enabled=False, seam_adapter_strength=0.8)
        g_v2_ic["prot"]["is_changed"] = "seam-v2"
        with mock.patch.object(
            disk_cache,
            "node_class",
            lambda name: _FingerprintedProtection if name == "H3C_ContinuityProtection" else None,
        ):
            h_fp_none = disk_cache.GraphHasher(_MiniPrompt(g_no_ic), set(), lambda _nid: None).node("prot")
            h_fp_nan = disk_cache.GraphHasher(_MiniPrompt(g_nan_ic), set(), lambda _nid: None).node("prot")
            h_fp_v1 = disk_cache.GraphHasher(_MiniPrompt(g_v1_ic), set(), lambda _nid: None).node("prot")
            h_fp_v2 = disk_cache.GraphHasher(_MiniPrompt(g_v2_ic), set(), lambda _nid: None).node("prot")
            self.assertEqual(h_fp_none, h_fp_nan)
            self.assertEqual(h_fp_none, h_fp_v1)
            self.assertEqual(h_fp_v1, h_fp_v2)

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
            # Active protection without cache_descriptor / ready source raises Uncacheable.
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(
                    graph(enabled=True, seam_adapter_strength=0.5), "prot", {"tl": (None, None, None, [cont_seg])}
                )

        # Active protection WITH cache_descriptor hashes deterministic descriptor and invalidates on setting/anchor change.
        ready_prot_mod = types.ModuleType("h3_continuity.protection")
        ready_prot_mod.passthrough_reason = lambda seg: "Fresh clip." if getattr(seg, "carried_video", None) is None else None
        ready_prot_mod.CONTEXT_WINDOWS_POLICIES = ("auto", "error")
        ready_prot_mod.DEFAULT_STRENGTH = 0.70
        ready_prot_mod.LIGHTING_BLOCKS = "31-33, 36-44, 47"
        ready_prot_mod.DEFAULT_FEATURE_GUARD = 0.55
        ready_prot_mod.DEFAULT_TAIL_NOISE_AUG = 0.0
        anchor_stamp = [[100, 200]]

        def _fake_cache_descriptor(segment, **kwargs):
            return {"anchor_stamp": list(anchor_stamp[0]), **kwargs}

        ready_prot_mod.cache_descriptor = _fake_cache_descriptor
        with mock.patch.dict(sys.modules, {"h3_continuity.protection": ready_prot_mod}):
            h_act_a = self._hash_node(
                graph(enabled=True, seam_adapter_strength=0.0), "prot", {"tl": (None, None, None, [cont_seg])}
            )
            h_act_b = self._hash_node(
                graph(enabled=True, seam_adapter_strength=0.5), "prot", {"tl": (None, None, None, [cont_seg])}
            )
            self.assertNotEqual(h_act_a, h_act_b)
            anchor_stamp[0] = [100, 201]
            h_act_anchor = self._hash_node(
                graph(enabled=True, seam_adapter_strength=0.0), "prot", {"tl": (None, None, None, [cont_seg])}
            )
            self.assertNotEqual(h_act_a, h_act_anchor)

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

    def test_clip_lora_router_freenoise_and_stg_resolution_and_hashing(self):
        # 1. resolve_clip_lora_router drops stg_* when stg_scale == 0.0 and retains them when active/linked.
        base_inputs = {
            "model": ["base", 0],
            "segment": ["tl", 3],
            "stg_scale": 0.0,
            "stg_mode": "hybrid",
            "stg_blocks": "24-28",
            "stg_start": 0.15,
            "stg_end": 0.45,
        }
        res_off = continuity_resolution.resolve_clip_lora_router(base_inputs, continues=True)
        self.assertIsNotNone(res_off)
        for key in ("stg_scale", "stg_mode", "stg_blocks", "stg_start", "stg_end"):
            self.assertNotIn(key, res_off.inputs)

        active_inputs = dict(base_inputs, stg_scale=1.1)
        res_on = continuity_resolution.resolve_clip_lora_router(active_inputs, continues=True)
        self.assertIsNotNone(res_on)
        for key in ("stg_scale", "stg_mode", "stg_blocks", "stg_start", "stg_end"):
            self.assertEqual(res_on.inputs[key], active_inputs[key])

        linked_inputs = dict(base_inputs, stg_scale=["stg_src", 0])
        res_link = continuity_resolution.resolve_clip_lora_router(linked_inputs, continues=True)
        self.assertIsNotNone(res_link)
        self.assertEqual(res_link.inputs["stg_scale"], ["stg_src", 0])
        self.assertEqual(res_link.inputs["stg_mode"], "hybrid")

        # 2. GraphHasher invalidates on freenoise_window > 0 and any active stg_* change.
        def graph(**stg_overrides):
            router_inputs = {"model": ["base", 0], "segment": ["tl", 3]}
            router_inputs.update(stg_overrides)
            return {
                "base": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "tl": {"class_type": "H3C_Timeline", "inputs": {}},
                "router": {"class_type": "H3C_ClipLoraRouter", "inputs": router_inputs},
            }

        seg_fn0 = types.SimpleNamespace(carried_video=object(), freenoise_window=0, lora_overrides=[])
        seg_fn22 = types.SimpleNamespace(carried_video=object(), freenoise_window=22, lora_overrides=[])
        seg_fn39 = types.SimpleNamespace(carried_video=object(), freenoise_window=39, lora_overrides=[])

        h_default = self._hash_node(graph(), "router", {"tl": (None, None, None, [seg_fn0])})
        h_stg_zero = self._hash_node(
            graph(stg_scale=0.0, stg_mode="hybrid", stg_blocks="24-28", stg_start=0.2, stg_end=0.5),
            "router",
            {"tl": (None, None, None, [seg_fn0])},
        )
        self.assertEqual(h_default, h_stg_zero)

        # FreeNoise window changes invalidate cache hash.
        h_fn22 = self._hash_node(graph(), "router", {"tl": (None, None, None, [seg_fn22])})
        h_fn39 = self._hash_node(graph(), "router", {"tl": (None, None, None, [seg_fn39])})
        self.assertNotEqual(h_default, h_fn22)
        self.assertNotEqual(h_fn22, h_fn39)

        # Active STG settings invalidate cache hash on every stg_* parameter.
        h_stg_base = self._hash_node(
            graph(stg_scale=0.8, stg_mode="context_contrast", stg_blocks="28", stg_start=0.10, stg_end=0.38),
            "router",
            {"tl": (None, None, None, [seg_fn0])},
        )
        self.assertNotEqual(h_default, h_stg_base)
        self.assertNotEqual(
            h_stg_base,
            self._hash_node(
                graph(stg_scale=1.1, stg_mode="context_contrast", stg_blocks="28", stg_start=0.10, stg_end=0.38),
                "router",
                {"tl": (None, None, None, [seg_fn0])},
            ),
        )
        self.assertNotEqual(
            h_stg_base,
            self._hash_node(
                graph(stg_scale=0.8, stg_mode="hybrid", stg_blocks="28", stg_start=0.10, stg_end=0.38),
                "router",
                {"tl": (None, None, None, [seg_fn0])},
            ),
        )
        self.assertNotEqual(
            h_stg_base,
            self._hash_node(
                graph(stg_scale=0.8, stg_mode="context_contrast", stg_blocks="24-28", stg_start=0.10, stg_end=0.38),
                "router",
                {"tl": (None, None, None, [seg_fn0])},
            ),
        )
        self.assertNotEqual(
            h_stg_base,
            self._hash_node(
                graph(stg_scale=0.8, stg_mode="context_contrast", stg_blocks="28", stg_start=0.15, stg_end=0.38),
                "router",
                {"tl": (None, None, None, [seg_fn0])},
            ),
        )
        self.assertNotEqual(
            h_stg_base,
            self._hash_node(
                graph(stg_scale=0.8, stg_mode="context_contrast", stg_blocks="28", stg_start=0.10, stg_end=0.45),
                "router",
                {"tl": (None, None, None, [seg_fn0])},
            ),
        )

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

    def test_context_windows_segment_hashing_skip_windowed_and_edge_cases(self):
        def graph(
            *,
            model_tag="base-a",
            context_length=124,
            context_overlap=39,
            fuse_method="pyramid",
            freenoise=True,
            split_conds_to_windows=False,
            link_segment=True,
            min_frames=0,
        ):
            win_inputs = {
                "model": ["m", 0],
                "context_length": context_length,
                "context_overlap": context_overlap,
                "fuse_method": fuse_method,
                "freenoise": freenoise,
                "split_conds_to_windows": split_conds_to_windows,
            }
            if link_segment:
                win_inputs["segment"] = ["tl", 3]
            if min_frames is not None:
                win_inputs["min_frames"] = min_frames
            return {
                "m": {"class_type": "UNETLoader", "inputs": {"unet_name": model_tag}},
                "tl": {"class_type": "H3C_Timeline", "inputs": {}},
                "win": {"class_type": "H3C_ContextWindows", "inputs": win_inputs},
            }

        seg_short = types.SimpleNamespace(frames=124)
        seg_long = types.SimpleNamespace(frames=209)

        # Short clip (fits in 1 window): skips windowing and ignores unused window settings.
        h_short = self._hash_node(graph(), "win", {"tl": (None, None, None, [seg_short])})
        h_short_changed = self._hash_node(
            graph(
                context_length=141,
                context_overlap=22,
                fuse_method="flat",
                freenoise=False,
                split_conds_to_windows=True,
                min_frames=200,
            ),
            "win",
            {"tl": (None, None, None, [seg_short])},
        )
        self.assertEqual(h_short, h_short_changed)

        # Changing model invalidates skipped hash.
        h_short_other_model = self._hash_node(
            graph(model_tag="base-b"), "win", {"tl": (None, None, None, [seg_short])}
        )
        self.assertNotEqual(h_short, h_short_other_model)

        # Long clip (needs >1 window): runs windowing, differs from skipped, drops min_frames.
        h_long = self._hash_node(graph(), "win", {"tl": (None, None, None, [seg_long])})
        self.assertNotEqual(h_short, h_long)
        self.assertEqual(
            h_long,
            self._hash_node(graph(min_frames=100), "win", {"tl": (None, None, None, [seg_long])}),
        )
        self.assertEqual(
            h_long,
            self._hash_node(graph(min_frames=None), "win", {"tl": (None, None, None, [seg_long])}),
        )

        # Editing active window settings invalidates windowed clips.
        for kwargs in (
            {"context_length": 141},
            {"context_overlap": 22},
            {"fuse_method": "flat"},
            {"freenoise": False},
            {"split_conds_to_windows": True},
        ):
            self.assertNotEqual(
                h_long,
                self._hash_node(graph(**kwargs), "win", {"tl": (None, None, None, [seg_long])}),
            )

        # min_frames threshold boundary: frames <= min_frames skips, frames > min_frames windows.
        self.assertEqual(
            h_short,
            self._hash_node(graph(min_frames=209), "win", {"tl": (None, None, None, [seg_long])}),
        )
        self.assertEqual(
            h_long,
            self._hash_node(graph(min_frames=208), "win", {"tl": (None, None, None, [seg_long])}),
        )

        # Non-integer, boolean, missing, or non-positive segment.frames behaves as active windowing.
        for bad_seg in (
            None,
            object(),
            types.SimpleNamespace(frames=None),
            types.SimpleNamespace(frames=True),
            types.SimpleNamespace(frames=False),
            types.SimpleNamespace(frames=0),
            types.SimpleNamespace(frames=-17),
            types.SimpleNamespace(frames="124"),
        ):
            self.assertEqual(
                h_long,
                self._hash_node(graph(), "win", {"tl": (None, None, None, [bad_seg])}),
            )

        # Unlinked segment still resolves via resolve_context_windows (drops min_frames and snaps to 17k+5).
        h_unlinked_0 = self._hash_node(graph(link_segment=False, min_frames=0), "win")
        h_unlinked_100 = self._hash_node(graph(link_segment=False, min_frames=100), "win")
        h_unlinked_unsnapped = self._hash_node(
            graph(link_segment=False, context_length=125, context_overlap=40, min_frames=0), "win"
        )
        self.assertEqual(h_unlinked_0, h_long)
        self.assertEqual(h_unlinked_0, h_unlinked_100)
        self.assertEqual(h_unlinked_0, h_unlinked_unsnapped)

        # Unavailable segment output raises Uncacheable.
        with self.assertRaises(disk_cache.Uncacheable):
            self._hash_node(graph(), "win", {})
        with self.assertRaises(disk_cache.Uncacheable):
            self._hash_node(graph(), "win", {"tl": (None, None, None)})

    def test_context_windows_linked_numeric_inputs(self):
        seg_short = types.SimpleNamespace(frames=124)
        seg_long = types.SimpleNamespace(frames=209)

        # Upstream settings node in self.ran (feeds tl): runtime values resolve from self.outputs().
        ran_graph = {
            "cfg": {"class_type": "TestSettings", "inputs": {"v": 1}},
            "m": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
            "tl": {"class_type": "H3C_Timeline", "inputs": {"width": ["cfg", 0]}},
            "win": {
                "class_type": "H3C_ContextWindows",
                "inputs": {
                    "model": ["m", 0],
                    "context_length": ["cfg", 0],
                    "context_overlap": ["cfg", 1],
                    "fuse_method": "pyramid",
                    "freenoise": True,
                    "split_conds_to_windows": False,
                    "segment": ["tl", 3],
                    "min_frames": ["cfg", 2],
                },
            },
        }
        literal_skip_graph = {
            "m": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
            "tl": {"class_type": "H3C_Timeline", "inputs": {}},
            "win": {
                "class_type": "H3C_ContextWindows",
                "inputs": {
                    "model": ["m", 0],
                    "context_length": 124,
                    "context_overlap": 39,
                    "fuse_method": "pyramid",
                    "freenoise": True,
                    "split_conds_to_windows": False,
                    "segment": ["tl", 3],
                    "min_frames": 0,
                },
            },
        }
        h_literal_skip = self._hash_node(literal_skip_graph, "win", {"tl": (None, None, None, [seg_short])})
        h_ran_short_skip = self._hash_node(
            ran_graph, "win", {"cfg": (124, 39, 0), "tl": (None, None, None, [seg_short])}
        )
        h_ran_long_thresh_skip = self._hash_node(
            ran_graph, "win", {"cfg": (124, 39, 250), "tl": (None, None, None, [seg_long])}
        )
        h_ran_long_active = self._hash_node(
            ran_graph, "win", {"cfg": (124, 39, 0), "tl": (None, None, None, [seg_long])}
        )
        self.assertEqual(h_literal_skip, h_ran_short_skip)
        self.assertEqual(h_literal_skip, h_ran_long_thresh_skip)
        self.assertNotEqual(h_literal_skip, h_ran_long_active)

        # Standalone linked numeric node NOT in self.ran: drops segment, keeps remaining inputs + frames.
        def standalone_graph(val=124):
            return {
                "len_node": {"class_type": "IntLiteral", "inputs": {"value": val}},
                "m": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "tl": {"class_type": "H3C_Timeline", "inputs": {}},
                "win": {
                    "class_type": "H3C_ContextWindows",
                    "inputs": {
                        "model": ["m", 0],
                        "context_length": ["len_node", 0],
                        "context_overlap": 39,
                        "fuse_method": "pyramid",
                        "freenoise": True,
                        "split_conds_to_windows": False,
                        "segment": ["tl", 3],
                        "min_frames": 0,
                    },
                },
            }

        h_unran_short = self._hash_node(
            standalone_graph(124), "win", {"tl": (None, None, None, [seg_short])}
        )
        h_unran_long = self._hash_node(
            standalone_graph(124), "win", {"tl": (None, None, None, [seg_long])}
        )
        h_unran_changed_node = self._hash_node(
            standalone_graph(141), "win", {"tl": (None, None, None, [seg_short])}
        )
        # Consistent between check_lazy_status (no len_node output) and execute (len_node output present).
        h_unran_with_late_output = self._hash_node(
            standalone_graph(124), "win", {"tl": (None, None, None, [seg_short]), "len_node": (124,)}
        )
        self.assertNotEqual(h_unran_short, h_unran_long)
        self.assertNotEqual(h_unran_short, h_unran_changed_node)
        self.assertEqual(h_unran_short, h_unran_with_late_output)

    def test_context_windows_active_hashes_snapped_window_settings(self):
        seg_long = types.SimpleNamespace(frames=209)

        def graph(context_length, context_overlap):
            return {
                "m": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "tl": {"class_type": "H3C_Timeline", "inputs": {}},
                "win": {
                    "class_type": "H3C_ContextWindows",
                    "inputs": {
                        "model": ["m", 0],
                        "context_length": context_length,
                        "context_overlap": context_overlap,
                        "fuse_method": "pyramid",
                        "freenoise": True,
                        "split_conds_to_windows": False,
                        "segment": ["tl", 3],
                        "min_frames": 0,
                    },
                },
            }

        # 125 snaps to 124 and 40 snaps to 39 on H3's 17k+5 grid.
        h_grid = self._hash_node(graph(124, 39), "win", {"tl": (None, None, None, [seg_long])})
        h_unsnapped = self._hash_node(graph(125, 40), "win", {"tl": (None, None, None, [seg_long])})
        h_next_grid = self._hash_node(graph(141, 39), "win", {"tl": (None, None, None, [seg_long])})
        self.assertEqual(h_grid, h_unsnapped)
        self.assertNotEqual(h_grid, h_next_grid)

    def test_context_windows_single_window_riflex_resolution_and_hashing(self):
        # riflex_extrapolation is classified under its own role, distinct from window_setting.
        cw_roles = continuity_resolution.CONTINUITY_NODE_INPUTS["H3C_ContextWindows"]
        self.assertNotEqual(cw_roles["riflex_extrapolation"], "window_setting")
        self.assertIn("riflex_extrapolation", continuity_resolution.CONTEXT_WINDOWS_ACTIVE_INPUTS)

        base_inputs = {
            "model": ["m", 0],
            "context_length": 515,
            "context_overlap": 39,
            "fuse_method": "pyramid",
            "freenoise": True,
            "split_conds_to_windows": False,
            "segment": ["tl", 3],
            "min_frames": 0,
        }

        # Direct resolve_context_windows: long skipped single-window clip (498f > 362f)
        res_498_omitted = continuity_resolution.resolve_context_windows(dict(base_inputs), 498)
        res_498_off = continuity_resolution.resolve_context_windows(
            {**base_inputs, "riflex_extrapolation": "off"}, 498
        )
        res_498_false = continuity_resolution.resolve_context_windows(
            {**base_inputs, "riflex_extrapolation": False}, 498
        )
        res_498_auto = continuity_resolution.resolve_context_windows(
            {**base_inputs, "riflex_extrapolation": "auto"}, 498
        )
        res_498_on = continuity_resolution.resolve_context_windows(
            {**base_inputs, "riflex_extrapolation": "on"}, 498
        )
        res_498_true = continuity_resolution.resolve_context_windows(
            {**base_inputs, "riflex_extrapolation": True}, 498
        )
        self.assertEqual(res_498_omitted, {"__context_windows_skipped__": True, "model": ["m", 0]})
        self.assertEqual(res_498_off, res_498_omitted)
        self.assertEqual(res_498_false, res_498_omitted)
        self.assertEqual(
            res_498_auto,
            {"__context_windows_skipped__": True, "model": ["m", 0], "riflex_extrapolation": "auto"},
        )
        self.assertEqual(
            res_498_on,
            {"__context_windows_skipped__": True, "model": ["m", 0], "riflex_extrapolation": "on"},
        )
        self.assertEqual(res_498_true, res_498_on)
        self.assertNotEqual(res_498_off, res_498_auto)
        self.assertNotEqual(res_498_auto, res_498_on)

        # min_frames skip branch on 498f clip also preserves active RIFLEx and __context_windows_skipped__.
        min_inputs = {**base_inputs, "context_length": 124, "min_frames": 600}
        res_min_off = continuity_resolution.resolve_context_windows(
            {**min_inputs, "riflex_extrapolation": "off"}, 498
        )
        res_min_on = continuity_resolution.resolve_context_windows(
            {**min_inputs, "riflex_extrapolation": "on"}, 498
        )
        self.assertEqual(res_min_off, res_498_off)
        self.assertEqual(res_min_on, res_498_on)

        # Short skipped single-window clips (<= 362f): identical canonical dicts for off / auto / on.
        for short_frames in (124, 200, 362):
            r_off = continuity_resolution.resolve_context_windows(
                {**base_inputs, "riflex_extrapolation": "off"}, short_frames
            )
            r_auto = continuity_resolution.resolve_context_windows(
                {**base_inputs, "riflex_extrapolation": "auto"}, short_frames
            )
            r_on = continuity_resolution.resolve_context_windows(
                {**base_inputs, "riflex_extrapolation": "on"}, short_frames
            )
            self.assertEqual(r_off, {"__context_windows_skipped__": True, "model": ["m", 0]})
            self.assertEqual(r_off, r_auto)
            self.assertEqual(r_off, r_on)

        # Unresolved linked riflex_extrapolation is preserved above 362f and ignored at or below 362f.
        linked_inputs = {**base_inputs, "riflex_extrapolation": ["cfg", 0]}
        self.assertEqual(
            continuity_resolution.resolve_context_windows(linked_inputs, 498),
            {"__context_windows_skipped__": True, "model": ["m", 0], "riflex_extrapolation": ["cfg", 0]},
        )
        self.assertEqual(
            continuity_resolution.resolve_context_windows(
                linked_inputs, 498, resolved_values={"riflex_extrapolation": "auto"}
            ),
            res_498_auto,
        )
        self.assertEqual(
            continuity_resolution.resolve_context_windows(linked_inputs, 200),
            {"__context_windows_skipped__": True, "model": ["m", 0]},
        )

        # H3C_DiskCache GraphHasher tests on skipped single-window clips.
        def graph(*, context_length=515, min_frames=0, riflex_val="off", linked_cfg=False):
            win_inputs = {
                "model": ["m", 0],
                "context_length": context_length,
                "context_overlap": 39,
                "fuse_method": "pyramid",
                "freenoise": True,
                "split_conds_to_windows": False,
                "segment": ["tl", 3],
                "min_frames": min_frames,
                "riflex_extrapolation": ["cfg", 0] if linked_cfg else riflex_val,
            }
            nodes = {
                "m": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "tl": {"class_type": "H3C_Timeline", "inputs": {"width": ["cfg", 1]} if linked_cfg else {}},
                "win": {"class_type": "H3C_ContextWindows", "inputs": win_inputs},
            }
            if linked_cfg:
                nodes["cfg"] = {"class_type": "TestSettings", "inputs": {"v": 1}}
            return nodes

        seg_498 = types.SimpleNamespace(frames=498)
        seg_200 = types.SimpleNamespace(frames=200)
        seg_362 = types.SimpleNamespace(frames=362)

        h_498_off = self._hash_node(graph(riflex_val="off"), "win", {"tl": (None, None, None, [seg_498])})
        h_498_auto = self._hash_node(graph(riflex_val="auto"), "win", {"tl": (None, None, None, [seg_498])})
        h_498_on = self._hash_node(graph(riflex_val="on"), "win", {"tl": (None, None, None, [seg_498])})
        self.assertNotEqual(h_498_off, h_498_auto)
        self.assertNotEqual(h_498_auto, h_498_on)

        # min_frames skip on 498f produces the same hashes as 1-window skip.
        h_498_min_on = self._hash_node(
            graph(context_length=124, min_frames=600, riflex_val="on"),
            "win",
            {"tl": (None, None, None, [seg_498])},
        )
        self.assertEqual(h_498_on, h_498_min_on)

        # Linked riflex_extrapolation from a ran upstream node resolves identically to literal.
        h_498_linked_auto = self._hash_node(
            graph(linked_cfg=True),
            "win",
            {"cfg": ("auto", 512), "tl": (None, None, None, [seg_498])},
        )
        self.assertEqual(h_498_auto, h_498_linked_auto)

        # Short clips (200f, 362f) keep identical hashes regardless of riflex_extrapolation.
        for seg_short in (seg_200, seg_362):
            h_s_off = self._hash_node(graph(riflex_val="off"), "win", {"tl": (None, None, None, [seg_short])})
            h_s_auto = self._hash_node(graph(riflex_val="auto"), "win", {"tl": (None, None, None, [seg_short])})
            h_s_on = self._hash_node(graph(riflex_val="on"), "win", {"tl": (None, None, None, [seg_short])})
            self.assertEqual(h_s_off, h_s_auto)
            self.assertEqual(h_s_off, h_s_on)

    def test_context_windows_execute_decouples_riflex_from_window_skip(self):
        from h3_continuity import riflex, windows

        class _FakeModel:
            def __init__(self, opts=None):
                self.model_options = dict(opts or {})

            def clone(self):
                return _FakeModel(self.model_options)

        base_model = _FakeModel()
        patch_calls = []

        def _fake_patch_model(model, mode="auto", **kwargs):
            patch_calls.append(mode)
            cloned = model.clone()
            cloned.model_options["h3c_riflex"] = {"mode": mode}
            return cloned, types.SimpleNamespace(mode=mode)

        with (
            mock.patch.object(windows, "_core", side_effect=AssertionError("_core must not be called on skip")),
            mock.patch.object(riflex, "patch_model", side_effect=_fake_patch_model),
        ):
            # 1. Single-window 498f clip (context_length=515) with auto/on attaches RIFLEx and reports it in info.
            for mode in ("auto", "on"):
                out = windows.H3C_ContextWindows.execute(
                    base_model,
                    515,
                    39,
                    "pyramid",
                    True,
                    False,
                    segment=types.SimpleNamespace(frames=498),
                    min_frames=0,
                    riflex_extrapolation=mode,
                )
                patched_model, info = out.args
                self.assertIsNot(patched_model, base_model)
                self.assertNotIn("h3c_riflex", base_model.model_options)
                self.assertEqual(patched_model.model_options["h3c_riflex"]["mode"], mode)
                self.assertIn("skipped", info)
                self.assertIn(f"RIFLEx={mode}", info)

            # 2. min_frames skip on 498f clip with riflex_extrapolation="on" still attaches RIFLEx.
            out_min = windows.H3C_ContextWindows.execute(
                base_model,
                124,
                39,
                "pyramid",
                True,
                False,
                segment=types.SimpleNamespace(frames=498),
                min_frames=600,
                riflex_extrapolation="on",
            )
            min_model, min_info = out_min.args
            self.assertIsNot(min_model, base_model)
            self.assertEqual(min_model.model_options["h3c_riflex"]["mode"], "on")
            self.assertIn("min_frames 600", min_info)
            self.assertIn("RIFLEx=on", min_info)

            # 3. Short 200f and 362f clips with auto/on skip both windowing and RIFLEx without cloning.
            calls_before_short = len(patch_calls)
            for short_frames in (200, 362):
                out_short = windows.H3C_ContextWindows.execute(
                    base_model,
                    515,
                    39,
                    "pyramid",
                    True,
                    False,
                    segment=types.SimpleNamespace(frames=short_frames),
                    min_frames=0,
                    riflex_extrapolation="auto",
                )
                short_model, short_info = out_short.args
                self.assertIs(short_model, base_model)
                self.assertNotIn("RIFLEx", short_info)
            self.assertEqual(len(patch_calls), calls_before_short)

            # 4. 498f clip with riflex_extrapolation="off" skips both windowing and RIFLEx without cloning.
            out_off = windows.H3C_ContextWindows.execute(
                base_model,
                515,
                39,
                "pyramid",
                True,
                False,
                segment=types.SimpleNamespace(frames=498),
                min_frames=0,
                riflex_extrapolation="off",
            )
            off_model, off_info = out_off.args
            self.assertIs(off_model, base_model)
            self.assertNotIn("RIFLEx", off_info)
            self.assertEqual(len(patch_calls), calls_before_short)

    def test_sigmas_tail_hashing_passthrough_active_and_linked_strength(self):
        fresh = types.SimpleNamespace(carried_video=None)
        continuing = types.SimpleNamespace(carried_video="carried")

        def graph(*, sigmas_tag="sched-a", tail_steps=3, strength=0.5, link_segment=True):
            tail_inputs = {
                "sigmas": ["sched", 0],
                "tail_steps": tail_steps,
                "strength": strength,
            }
            if link_segment:
                tail_inputs["segment"] = ["tl", 3]
            return {
                "sched": {"class_type": "BasicScheduler", "inputs": {"scheduler": sigmas_tag}},
                "tl": {"class_type": "H3C_Timeline", "inputs": {}},
                "tail": {"class_type": "H3C_SigmasTail", "inputs": tail_inputs},
            }

        # Fresh clip passes through regardless of strength or tail_steps.
        h_fresh_a = self._hash_node(graph(tail_steps=3, strength=0.0), "tail", {"tl": (None, None, None, [fresh])})
        h_fresh_b = self._hash_node(graph(tail_steps=9, strength=0.8), "tail", {"tl": (None, None, None, [fresh])})
        h_fresh_neg = self._hash_node(graph(tail_steps=5, strength=-0.5), "tail", {"tl": (None, None, None, [fresh])})
        self.assertEqual(h_fresh_a, h_fresh_b)
        self.assertEqual(h_fresh_a, h_fresh_neg)

        # Continuing clip with strength=0.0 also passes through and ignores tail_steps.
        h_cont_zero_a = self._hash_node(graph(tail_steps=3, strength=0.0), "tail", {"tl": (None, None, None, [continuing])})
        h_cont_zero_b = self._hash_node(graph(tail_steps=12, strength=0), "tail", {"tl": (None, None, None, [continuing])})
        self.assertEqual(h_fresh_a, h_cont_zero_a)
        self.assertEqual(h_cont_zero_a, h_cont_zero_b)

        # Changing upstream sigmas invalidates passthrough hash.
        h_fresh_other_sigmas = self._hash_node(
            graph(sigmas_tag="sched-b", strength=0.0), "tail", {"tl": (None, None, None, [fresh])}
        )
        self.assertNotEqual(h_fresh_a, h_fresh_other_sigmas)

        # Active continuing clip (positive and negative strength) hashes sigmas, tail_steps, and normalized strength.
        h_active_pos = self._hash_node(graph(tail_steps=3, strength=0.5), "tail", {"tl": (None, None, None, [continuing])})
        h_active_neg = self._hash_node(graph(tail_steps=3, strength=-0.5), "tail", {"tl": (None, None, None, [continuing])})
        h_active_steps = self._hash_node(graph(tail_steps=5, strength=0.5), "tail", {"tl": (None, None, None, [continuing])})
        h_active_int1 = self._hash_node(graph(tail_steps=3, strength=1), "tail", {"tl": (None, None, None, [continuing])})
        h_active_flt1 = self._hash_node(graph(tail_steps=3, strength=1.0), "tail", {"tl": (None, None, None, [continuing])})
        self.assertNotEqual(h_cont_zero_a, h_active_pos)
        self.assertNotEqual(h_cont_zero_a, h_active_neg)
        self.assertNotEqual(h_active_pos, h_active_neg)
        self.assertNotEqual(h_active_pos, h_active_steps)
        self.assertEqual(h_active_int1, h_active_flt1)

        # Unlinked segment applies whenever strength != 0, passes through when strength == 0.
        self.assertEqual(h_cont_zero_a, self._hash_node(graph(link_segment=False, strength=0.0), "tail"))
        self.assertEqual(h_active_pos, self._hash_node(graph(link_segment=False, strength=0.5), "tail"))

        # Missing/unavailable segment raises Uncacheable.
        with self.assertRaises(disk_cache.Uncacheable):
            self._hash_node(graph(), "tail", {})
        with self.assertRaises(disk_cache.Uncacheable):
            self._hash_node(graph(), "tail", {"tl": (None, None, None, [object()])})

        # Dynamic linked strength unavailable during lazy status raises Uncacheable on continuing clip,
        # but passes through on fresh clip and resolves when upstream is in self.ran.
        unran_link_graph = {
            "sched": {"class_type": "BasicScheduler", "inputs": {"scheduler": "sched-a"}},
            "dyn": {"class_type": "FloatLiteral", "inputs": {"value": 0.5}},
            "tl": {"class_type": "H3C_Timeline", "inputs": {}},
            "tail": {
                "class_type": "H3C_SigmasTail",
                "inputs": {"sigmas": ["sched", 0], "tail_steps": 3, "strength": ["dyn", 0], "segment": ["tl", 3]},
            },
        }
        self.assertEqual(h_fresh_a, self._hash_node(unran_link_graph, "tail", {"tl": (None, None, None, [fresh])}))
        with self.assertRaises(disk_cache.Uncacheable):
            self._hash_node(unran_link_graph, "tail", {"tl": (None, None, None, [continuing])})

        ran_link_graph = dict(unran_link_graph)
        ran_link_graph["tl"] = {"class_type": "H3C_Timeline", "inputs": {"cfg_in": ["dyn", 0]}}
        h_ran_zero = self._hash_node(ran_link_graph, "tail", {"dyn": (0.0,), "tl": (None, None, None, [continuing])})
        h_ran_active = self._hash_node(ran_link_graph, "tail", {"dyn": (0.5,), "tl": (None, None, None, [continuing])})
        self.assertEqual(h_cont_zero_a, h_ran_zero)
        self.assertEqual(h_active_pos, h_ran_active)

        # tail_steps validation: integral float normalizes to int; bool / non-integral / non-numeric raise Uncacheable.
        self.assertEqual(
            h_active_pos,
            self._hash_node(graph(tail_steps=3.0, strength=0.5), "tail", {"tl": (None, None, None, [continuing])}),
        )
        for bad_tail in (True, False, 3.5, float("nan"), "3", object()):
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(
                    graph(tail_steps=bad_tail, strength=0.5), "tail", {"tl": (None, None, None, [continuing])}
                )

        ran_tail_graph = {
            "sched": {"class_type": "BasicScheduler", "inputs": {"scheduler": "sched-a"}},
            "dyn_steps": {"class_type": "IntLiteral", "inputs": {"value": 3}},
            "tl": {"class_type": "H3C_Timeline", "inputs": {"cfg_in": ["dyn_steps", 0]}},
            "tail": {
                "class_type": "H3C_SigmasTail",
                "inputs": {"sigmas": ["sched", 0], "tail_steps": ["dyn_steps", 0], "strength": 0.5, "segment": ["tl", 3]},
            },
        }
        self.assertEqual(
            h_active_pos,
            self._hash_node(ran_tail_graph, "tail", {"dyn_steps": (3.0,), "tl": (None, None, None, [continuing])}),
        )
        for bad_tail in (True, False, 3.5, "3", object()):
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(
                    ran_tail_graph, "tail", {"dyn_steps": (bad_tail,), "tl": (None, None, None, [continuing])}
                )

    def test_continuity_protection_multi_window_auto_passthrough(self):
        fake_prot_mod = types.ModuleType("h3_continuity.protection")

        def _fake_passthrough_reason(seg):
            info = getattr(seg, "protection_source", None) or {}
            if getattr(seg, "carried_video", False) is None and info.get("mode") != "cut_memory":
                return "Fresh clip."
            return None

        fake_prot_mod.passthrough_reason = _fake_passthrough_reason
        cut_single = types.SimpleNamespace(
            carried_video=None,
            carried_audio=None,
            ending_video=None,
            ending_audio=None,
            protection_source={"mode": "cut_memory"},
            timeline={},
            frames=107,
        )
        cut_multi = types.SimpleNamespace(
            carried_video=None,
            carried_audio=None,
            ending_video=None,
            ending_audio=None,
            protection_source={"mode": "cut_memory"},
            timeline={},
            frames=209,
        )

        def graph(
            *,
            on_context_windows="auto",
            strength=0.7,
            mode="full",
            context_length=124,
            context_overlap=39,
            min_frames=0,
            cw_segment=True,
            include_cw=True,
            indirect_shift=False,
            native_cw_after=False,
        ):
            g = {
                "m": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                "tl": {"class_type": "H3C_Timeline", "inputs": {}},
            }
            model_src = ["m", 0]
            if include_cw:
                cw_inputs = {
                    "model": model_src,
                    "context_length": context_length,
                    "context_overlap": context_overlap,
                    "fuse_method": "pyramid",
                    "freenoise": True,
                    "split_conds_to_windows": False,
                    "min_frames": min_frames,
                }
                if cw_segment:
                    cw_inputs["segment"] = ["tl", 3]
                g["cw"] = {"class_type": "H3C_ContextWindows", "inputs": cw_inputs}
                model_src = ["cw", 0]
            if native_cw_after:
                g["native_cw"] = {
                    "class_type": "MiniMaxH3ContextWindows",
                    "inputs": {"model": model_src, "context_length": 124, "context_overlap": 39},
                }
                model_src = ["native_cw", 0]
            if indirect_shift:
                g["shift"] = {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": model_src, "shift": 7.0}}
                model_src = ["shift", 0]
            g["prot"] = {
                "class_type": "H3C_ContinuityProtection",
                "inputs": {
                    "model": model_src,
                    "latent": ["tl", 1],
                    "segment": ["tl", 3],
                    "enabled": True,
                    "strength": strength,
                    "mode": mode,
                    "on_context_windows": on_context_windows,
                },
            }
            return g

        with mock.patch.dict(sys.modules, {"h3_continuity.protection": fake_prot_mod}):
            # Pure multi-window cut_memory clip with strength=0.0 and on_context_windows='auto' passes through & ignores unused widgets.
            h_multi_a = self._hash_node(graph(strength=0.0, mode="full"), "prot", {"tl": (None, None, None, [cut_multi])})
            h_multi_b = self._hash_node(
                graph(strength=0.0, mode="photometric"), "prot", {"tl": (None, None, None, [cut_multi])}
            )
            self.assertEqual(h_multi_a, h_multi_b)

            # Changing active upstream ContextWindows settings changes the hash.
            h_multi_cw_changed = self._hash_node(
                graph(strength=0.0, context_length=141), "prot", {"tl": (None, None, None, [cut_multi])}
            )
            self.assertNotEqual(h_multi_a, h_multi_cw_changed)

            # Works through intermediate model nodes and when H3C_ContextWindows has no segment linked.
            h_indirect = self._hash_node(
                graph(strength=0.0, indirect_shift=True), "prot", {"tl": (None, None, None, [cut_multi])}
            )
            self.assertIsInstance(h_indirect, str)
            h_unlinked_cw = self._hash_node(
                graph(strength=0.0, cw_segment=False), "prot", {"tl": (None, None, None, [cut_multi])}
            )
            self.assertIsInstance(h_unlinked_cw, str)

            # Multi-window cut_memory clip with strength > 0 requires windowed protection -> Uncacheable without cache_descriptor.
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(graph(strength=0.7, mode="full"), "prot", {"tl": (None, None, None, [cut_multi])})

            # Direct helper checks for segment_has_windowed_protection_work and protection_skips_for_context_windows.
            self.assertTrue(continuity_resolution.segment_has_windowed_protection_work(cut_multi, strength=0.7))
            self.assertFalse(continuity_resolution.segment_has_windowed_protection_work(cut_multi, strength=0.0))
            self.assertFalse(continuity_resolution.segment_has_windowed_protection_work(cut_multi))
            self.assertFalse(
                continuity_resolution.protection_skips_for_context_windows(
                    {"on_context_windows": "auto", "strength": 0.7},
                    209,
                    (124, 39),
                    has_windowed_work=False,
                )
            )
            self.assertFalse(
                continuity_resolution.protection_skips_for_context_windows(
                    {"on_context_windows": "auto", "strength": -0.5},
                    209,
                    (124, 39),
                    has_windowed_work=False,
                )
            )
            self.assertTrue(
                continuity_resolution.protection_skips_for_context_windows(
                    {"on_context_windows": "auto", "strength": 0.0},
                    209,
                    (124, 39),
                    has_windowed_work=False,
                )
            )

            # Multi-window clips WITH carried/ending/spatial-mask work require windowed protection even at strength=0.0.
            for windowed_seg in (
                types.SimpleNamespace(carried_video="v", frames=209),
                types.SimpleNamespace(
                    carried_video=None, carried_audio="a", protection_source={"mode": "cut_memory"}, frames=209
                ),
                types.SimpleNamespace(
                    carried_video=None, ending_video="ev", protection_source={"mode": "cut_memory"}, frames=209
                ),
                types.SimpleNamespace(
                    carried_video=None, ending_audio="ea", protection_source={"mode": "cut_memory"}, frames=209
                ),
                types.SimpleNamespace(
                    carried_video=None,
                    protection_source={"mode": "cut_memory", "has_spatial_mask": True},
                    frames=209,
                ),
                types.SimpleNamespace(
                    carried_video=None,
                    protection_source={"mode": "cut_memory"},
                    timeline={"has_spatial_mask": True},
                    frames=209,
                ),
            ):
                with self.assertRaises(disk_cache.Uncacheable):
                    self._hash_node(graph(strength=0.0), "prot", {"tl": (None, None, None, [windowed_seg])})

            # Native MiniMaxH3ContextWindows stops upstream traversal cleanly -> Uncacheable.
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(graph(strength=0.0, native_cw_after=True), "prot", {"tl": (None, None, None, [cut_multi])})

            # Single-window cut_memory clips remain Uncacheable (both with and without segment on H3C_ContextWindows).
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(graph(strength=0.0, cw_segment=True), "prot", {"tl": (None, None, None, [cut_single])})
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(graph(strength=0.0, cw_segment=False), "prot", {"tl": (None, None, None, [cut_single])})

            # Multi-window clip where H3C_ContextWindows skips via min_frames remains Uncacheable.
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(graph(strength=0.0, min_frames=250), "prot", {"tl": (None, None, None, [cut_multi])})

            # on_context_windows='error' remains Uncacheable even on multi-window clips.
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(graph(strength=0.0, on_context_windows="error"), "prot", {"tl": (None, None, None, [cut_multi])})

            # No upstream H3C_ContextWindows remains Uncacheable.
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(graph(strength=0.0, include_cw=False), "prot", {"tl": (None, None, None, [cut_multi])})

            # Unavailable linked on_context_windows or upstream context_length remains Uncacheable.
            g_dyn_policy = graph(strength=0.0, on_context_windows=["dyn", 0])
            g_dyn_policy["dyn"] = {"class_type": "StringLiteral", "inputs": {"value": "auto"}}
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(g_dyn_policy, "prot", {"tl": (None, None, None, [cut_multi])})

            g_dyn_cw = graph(strength=0.0, context_length=["dyn_len", 0])
            g_dyn_cw["dyn_len"] = {"class_type": "IntLiteral", "inputs": {"value": 124}}
            with self.assertRaises(disk_cache.Uncacheable):
                self._hash_node(g_dyn_cw, "prot", {"tl": (None, None, None, [cut_multi])})

    def test_reference_workflow_unbypassed_context_windows_and_sigmas_tail_disk_cache_keys(self):
        import json

        wf_path = ROOT / "examples" / "h3c_reference_all_nodes_studio.json"
        wf = json.loads(wf_path.read_text(encoding="utf-8"))
        nodes_by_id = {n["id"]: n for n in wf["nodes"]}
        links_by_id = {link[0]: link for link in wf["links"]}

        def build_prompt(*, unbypass_types=("H3C_ContextWindows", "H3C_SigmasTail"), overrides=None):
            overrides = overrides or {}

            def resolve_source(src_id, src_slot):
                cur_id, cur_slot = src_id, src_slot
                seen = set()
                while cur_id not in seen:
                    seen.add(cur_id)
                    node = nodes_by_id[cur_id]
                    if node.get("mode", 0) != 4 or node.get("type") in unbypass_types:
                        return [str(cur_id), cur_slot]
                    out_type = node["outputs"][cur_slot]["type"]
                    redirected = None
                    for inp in node.get("inputs", []):
                        if inp.get("type") == out_type and inp.get("link") is not None:
                            link = links_by_id[inp["link"]]
                            redirected = (link[1], link[2])
                            break
                    if redirected is None:
                        return None
                    cur_id, cur_slot = redirected
                return None

            prompt_dict = {}
            for node in wf["nodes"]:
                nid = str(node["id"])
                ctype = node.get("type", "")
                if node.get("mode", 0) == 4 and ctype not in unbypass_types:
                    continue
                inputs = dict(node.get("widgets_values_named") or {})
                for inp in node.get("inputs", []):
                    lid = inp.get("link")
                    if lid is not None:
                        link = links_by_id[lid]
                        resolved = resolve_source(link[1], link[2])
                        if resolved is not None:
                            inputs[inp["name"]] = resolved
                if ctype in overrides:
                    inputs.update(overrides[ctype])
                prompt_dict[nid] = {"class_type": ctype, "inputs": inputs}
            return prompt_dict

        cache_id = str(next(n["id"] for n in wf["nodes"] if n.get("type") == "H3C_DiskCache"))
        tl_id = str(next(n["id"] for n in wf["nodes"] if n.get("type") == "H3C_Timeline"))

        def describe(prompt_dict, segment):
            outputs_map = {tl_id: ("pos", None, "lat", [segment], 4201)}
            exec_list = types.SimpleNamespace(
                output_cache=types.SimpleNamespace(
                    get_local=lambda nid: types.SimpleNamespace(outputs=outputs_map[str(nid)])
                    if str(nid) in outputs_map
                    else None
                ),
                execution_cache={},
            )
            with mock.patch.object(disk_cache, "node_class", lambda name: None):
                return disk_cache.describe_key(
                    _MiniPrompt(prompt_dict),
                    cache_id,
                    "first_pass",
                    {"key0": "pos", "key1": "lat", "key2": 4201},
                    exec_list,
                )[0]

        fake_prot_mod = types.ModuleType("h3_continuity.protection")

        def _fake_ref_passthrough(seg):
            info = getattr(seg, "protection_source", None) or {}
            if getattr(seg, "carried_video", False) is None and info.get("mode") != "cut_memory":
                return "Fresh clip."
            return None

        fake_prot_mod.passthrough_reason = _fake_ref_passthrough

        fresh_single = types.SimpleNamespace(carried_video=None, frames=107, lora_overrides=[])
        fresh_multi = types.SimpleNamespace(carried_video=None, frames=209, lora_overrides=[])
        cont_single = types.SimpleNamespace(carried_video="carried", frames=107, lora_overrides=[])
        cont_multi = types.SimpleNamespace(carried_video="carried", frames=209, lora_overrides=[])
        cut_multi = types.SimpleNamespace(
            carried_video=None,
            carried_audio=None,
            ending_video=None,
            ending_audio=None,
            protection_source={"mode": "cut_memory"},
            timeline={},
            frames=209,
            lora_overrides=[],
        )

        with mock.patch.dict(sys.modules, {"h3_continuity.protection": fake_prot_mod}):
            base_prompt = build_prompt()

            # 1. Fresh single-window clip: both ContextWindows and SigmasTail pass through.
            k_fresh_single = describe(base_prompt, fresh_single)
            k_fresh_single_unused = describe(
                build_prompt(
                    overrides={
                        "H3C_ContextWindows": {"context_length": 141, "fuse_method": "flat"},
                        "H3C_SigmasTail": {"tail_steps": 8, "strength": 0.9},
                    }
                ),
                fresh_single,
            )
            self.assertEqual(k_fresh_single, k_fresh_single_unused)

            # 2. Fresh multi-window clip: ContextWindows is active, SigmasTail passes through.
            k_fresh_multi = describe(base_prompt, fresh_multi)
            self.assertNotEqual(k_fresh_single, k_fresh_multi)
            k_fresh_multi_cw = describe(
                build_prompt(overrides={"H3C_ContextWindows": {"context_length": 141}}),
                fresh_multi,
            )
            self.assertNotEqual(k_fresh_multi, k_fresh_multi_cw)
            k_fresh_multi_tail_unused = describe(
                build_prompt(overrides={"H3C_SigmasTail": {"tail_steps": 9, "strength": 0.8}}),
                fresh_multi,
            )
            self.assertEqual(k_fresh_multi, k_fresh_multi_tail_unused)

            # 3. Continuing single-window clip: ContinuityProtection is active -> Uncacheable;
            # when disabled, SigmasTail strength/tail_steps affect key.
            with self.assertRaises(disk_cache.Uncacheable):
                describe(base_prompt, cont_single)
            k_cont_single_off = describe(
                build_prompt(overrides={"H3C_ContinuityProtection": {"enabled": False}}),
                cont_single,
            )
            k_cont_single_tail = describe(
                build_prompt(
                    overrides={
                        "H3C_ContinuityProtection": {"enabled": False},
                        "H3C_SigmasTail": {"strength": 0.5, "tail_steps": 4},
                    }
                ),
                cont_single,
            )
            self.assertNotEqual(k_cont_single_off, k_cont_single_tail)

            # 4. Continuing multi-window clip: windowed protection requires live receipt -> Uncacheable;
            # when disabled, ContextWindows and SigmasTail are both active in the key.
            with self.assertRaises(disk_cache.Uncacheable):
                describe(base_prompt, cont_multi)
            k_cont_multi_off = describe(
                build_prompt(overrides={"H3C_ContinuityProtection": {"enabled": False}}),
                cont_multi,
            )
            k_cont_multi_tail_active = describe(
                build_prompt(
                    overrides={
                        "H3C_ContinuityProtection": {"enabled": False},
                        "H3C_SigmasTail": {"strength": 0.5, "tail_steps": 3},
                    }
                ),
                cont_multi,
            )
            self.assertNotEqual(k_cont_multi_off, k_cont_multi_tail_active)

            # 5. Multi-window cut_memory clip: active windowed protection when strength > 0 (-> Uncacheable without
            # cache_descriptor); when strength=0.0, auto-passes through and ignores unused widgets.
            with self.assertRaises(disk_cache.Uncacheable):
                describe(base_prompt, cut_multi)
            k_cut_multi_zero = describe(
                build_prompt(overrides={"H3C_ContinuityProtection": {"strength": 0.0, "mode": "full"}}),
                cut_multi,
            )
            k_cut_multi_zero_unused = describe(
                build_prompt(overrides={"H3C_ContinuityProtection": {"strength": 0.0, "mode": "contrast_only"}}),
                cut_multi,
            )
            self.assertEqual(k_cut_multi_zero, k_cut_multi_zero_unused)

    def test_file_stat_key_includes_ctime_and_ino_and_falls_back_on_oserror(self):
        p = self._write_file("stat_key/lora.safetensors", b"same-size-v1")
        st1 = os.stat(p)
        k1 = continuity_resolution.file_stat_key(p)
        self.assertEqual(
            k1,
            (os.path.realpath(p), st1.st_mtime_ns, st1.st_ctime_ns, st1.st_size, st1.st_ino),
        )

        # Atomic same-size replacement preserving mtime_ns still changes st_ino/st_ctime_ns.
        tmp_new = p.with_suffix(".tmp")
        tmp_new.write_bytes(b"same-size-v2")
        os.utime(tmp_new, ns=(st1.st_atime_ns, st1.st_mtime_ns))
        os.replace(tmp_new, p)
        k2 = continuity_resolution.file_stat_key(p)
        self.assertEqual(k1[0], k2[0])
        self.assertEqual(k1[1], k2[1])  # mtime_ns preserved
        self.assertEqual(k1[3], k2[3])  # size preserved
        self.assertNotEqual(k1, k2)

        # Synthetic stat change on st_ctime_ns or st_ino alone also changes the key.
        base_stat = types.SimpleNamespace(st_mtime_ns=100, st_ctime_ns=200, st_size=64, st_ino=300)
        ctime_stat = types.SimpleNamespace(st_mtime_ns=100, st_ctime_ns=201, st_size=64, st_ino=300)
        ino_stat = types.SimpleNamespace(st_mtime_ns=100, st_ctime_ns=200, st_size=64, st_ino=301)
        with mock.patch.object(os, "stat", return_value=base_stat):
            k_base = continuity_resolution.file_stat_key(p)
        with mock.patch.object(os, "stat", return_value=ctime_stat):
            k_ctime = continuity_resolution.file_stat_key(p)
        with mock.patch.object(os, "stat", return_value=ino_stat):
            k_ino = continuity_resolution.file_stat_key(p)
        self.assertNotEqual(k_base, k_ctime)
        self.assertNotEqual(k_base, k_ino)

        # Missing file falls back to a 5-tuple with None stat fields.
        missing = Path(self.tmpdir) / "stat_key" / "missing.safetensors"
        self.assertEqual(
            continuity_resolution.file_stat_key(missing),
            (str(missing), None, None, None, None),
        )

    def test_timeline_and_decode_graph_hasher_track_vae_calibrator_weight(self):
        import json

        cal_file = self._write_file("weights/h3_vae_roundtrip_calibrator_v1.safetensors", b"cal-v1" * 16)

        def tl_graph(strength):
            tl_doc = {"version": 1, "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}]}
            if strength is not None:
                tl_doc["vae_calibrator_strength"] = strength
            return {
                "tl": {"class_type": "H3C_Timeline", "inputs": {"timeline": json.dumps(tl_doc)}},
            }

        def decode_graph(class_type, strength):
            return {
                "dec": {
                    "class_type": class_type,
                    "inputs": {"vae_calibrator_strength": strength},
                },
            }

        with mock.patch.object(continuity_resolution, "vae_calibrator_path", return_value=cal_file):
            # H3C_Timeline: inactive (omitted or 0.0) stays invariant when calibrator file changes.
            h_tl_omitted_v1 = self._hash_node(tl_graph(None), "tl")
            h_tl_zero_v1 = self._hash_node(tl_graph(0.0), "tl")
            h_tl_active_v1 = self._hash_node(tl_graph(0.5), "tl")
            self.assertNotEqual(h_tl_zero_v1, h_tl_active_v1)

            # H3C_ContextAVDecode & H3C_ExportContinuousLatent: deprecated vae_calibrator_strength is ignored,
            # so hashes stay invariant across strength changes and calibrator file mutations.
            h_ctx_zero_v1 = self._hash_node(decode_graph("H3C_ContextAVDecode", 0.0), "dec")
            h_ctx_active_v1 = self._hash_node(decode_graph("H3C_ContextAVDecode", 0.5), "dec")
            h_exp_zero_v1 = self._hash_node(decode_graph("H3C_ExportContinuousLatent", 0.0), "dec")
            h_exp_active_v1 = self._hash_node(decode_graph("H3C_ExportContinuousLatent", 0.5), "dec")
            self.assertEqual(h_ctx_zero_v1, h_ctx_active_v1)
            self.assertEqual(h_exp_zero_v1, h_exp_active_v1)

            self._write_file(
                "weights/h3_vae_roundtrip_calibrator_v1.safetensors",
                b"cal-v2" * 16,
                bump_ns=2_000_000,
            )

            self.assertEqual(h_tl_omitted_v1, self._hash_node(tl_graph(None), "tl"))
            self.assertEqual(h_tl_zero_v1, self._hash_node(tl_graph(0.0), "tl"))
            self.assertNotEqual(h_tl_active_v1, self._hash_node(tl_graph(0.5), "tl"))

            self.assertEqual(h_ctx_zero_v1, self._hash_node(decode_graph("H3C_ContextAVDecode", 0.0), "dec"))
            self.assertEqual(h_ctx_active_v1, self._hash_node(decode_graph("H3C_ContextAVDecode", 0.5), "dec"))
            self.assertEqual(h_exp_zero_v1, self._hash_node(decode_graph("H3C_ExportContinuousLatent", 0.0), "dec"))
            self.assertEqual(h_exp_active_v1, self._hash_node(decode_graph("H3C_ExportContinuousLatent", 0.5), "dec"))

            # Linked timeline conservatively hashes calibrator file changes while omitting unverified
            # provenance in run_record.generation; linked vae_calibrator_strength on decode/export is ignored.
            linked_tl_prompt = {
                "tl_src": {"class_type": "StringLiteral", "inputs": {"value": "{}"}},
                "tl": {"class_type": "H3C_Timeline", "inputs": {"timeline": ["tl_src", 0]}},
            }
            bw_linked_tl = continuity_resolution.resolve_bundled_weight(
                "vae_calibrator", linked_tl_prompt["tl"]["inputs"], class_type="H3C_Timeline"
            )
            self.assertIsNotNone(bw_linked_tl)
            self.assertTrue(bw_linked_tl.strength_is_link)
            self.assertIsNone(bw_linked_tl.strength)
            self.assertIsNone(bw_linked_tl.run_record_entry())

            linked_ctx_prompt = {
                "str_src": {"class_type": "FloatLiteral", "inputs": {"value": 0.5}},
                "dec": {
                    "class_type": "H3C_ContextAVDecode",
                    "inputs": {"vae_calibrator_strength": ["str_src", 0]},
                },
            }
            linked_exp_prompt = {
                "str_src": {"class_type": "FloatLiteral", "inputs": {"value": 0.5}},
                "dec": {
                    "class_type": "H3C_ExportContinuousLatent",
                    "inputs": {"vae_calibrator_strength": ["str_src", 0]},
                },
            }
            h_linked_tl_v2 = self._hash_node(linked_tl_prompt, "tl")
            h_linked_ctx_v2 = self._hash_node(linked_ctx_prompt, "dec")
            h_linked_exp_v2 = self._hash_node(linked_exp_prompt, "dec")
            self.assertEqual(h_linked_ctx_v2, h_ctx_zero_v1)
            self.assertEqual(h_linked_exp_v2, h_exp_zero_v1)

            self._write_file(
                "weights/h3_vae_roundtrip_calibrator_v1.safetensors",
                b"cal-v3" * 16,
                bump_ns=4_000_000,
            )
            self.assertNotEqual(h_linked_tl_v2, self._hash_node(linked_tl_prompt, "tl"))
            self.assertEqual(h_linked_ctx_v2, self._hash_node(linked_ctx_prompt, "dec"))
            self.assertEqual(h_linked_exp_v2, self._hash_node(linked_exp_prompt, "dec"))

            self.assertNotIn("bundled_weights", run_record.generation(linked_tl_prompt, "tl"))
            self.assertNotIn("bundled_weights", run_record.generation(linked_ctx_prompt, "dec"))
            self.assertNotIn("bundled_weights", run_record.generation(linked_exp_prompt, "dec"))

            # Missing -> present -> missing weight file transitions invalidate active H3C_Timeline hashes only.
            missing_cal = Path(self.tmpdir) / "weights" / "missing_cal.safetensors"
            with mock.patch.object(continuity_resolution, "vae_calibrator_path", return_value=missing_cal):
                h_tl_missing = self._hash_node(tl_graph(0.5), "tl")
                h_tl_zero_missing = self._hash_node(tl_graph(0.0), "tl")
                h_ctx_missing = self._hash_node(decode_graph("H3C_ContextAVDecode", 0.5), "dec")
                h_exp_missing = self._hash_node(decode_graph("H3C_ExportContinuousLatent", 0.5), "dec")

                missing_cal.write_bytes(b"cal-created" * 16)
                self.assertEqual(h_tl_zero_missing, self._hash_node(tl_graph(0.0), "tl"))
                self.assertNotEqual(h_tl_missing, self._hash_node(tl_graph(0.5), "tl"))
                self.assertEqual(h_ctx_missing, self._hash_node(decode_graph("H3C_ContextAVDecode", 0.5), "dec"))
                self.assertEqual(h_exp_missing, self._hash_node(decode_graph("H3C_ExportContinuousLatent", 0.5), "dec"))

                missing_cal.unlink()
                self.assertEqual(h_tl_missing, self._hash_node(tl_graph(0.5), "tl"))

    def test_run_record_and_takes_generation_record_and_omit_seam_adapter_and_vae_calibrator(self):
        import json

        adapter_file = self._write_file("weights/h3_seam_transition_adapter_v1.safetensors", b"adapter-v1" * 16)
        cal_file = self._write_file("weights/h3_vae_roundtrip_calibrator_v1.safetensors", b"cal-prov-v1" * 16)

        def build_prompt(*, prot_enabled=True, adapter_strength=0.0, tl_cal_strength=0.0, ctx_cal_strength=0.0):
            tl_doc = {"version": 1, "boxes": []}
            if tl_cal_strength:
                tl_doc["vae_calibrator_strength"] = tl_cal_strength
            return {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "h3_video.safetensors"}},
                "2": {"class_type": "H3C_Timeline", "inputs": {"timeline": json.dumps(tl_doc)}},
                "3": {
                    "class_type": "H3C_ContinuityProtection",
                    "inputs": {
                        "model": ["1", 0],
                        "latent": ["2", 1],
                        "segment": ["2", 3],
                        "enabled": prot_enabled,
                        "seam_adapter_strength": adapter_strength,
                    },
                },
                "4": {"class_type": "Sampler", "inputs": {"model": ["3", 0], "latent": ["3", 1]}},
                "5": {
                    "class_type": "H3C_ContextAVDecode",
                    "inputs": {"samples": ["4", 0], "vae_calibrator_strength": ctx_cal_strength},
                },
                "6": {
                    "class_type": "H3C_SaveSegment",
                    "inputs": {"segment": ["3", 2], "latent": ["4", 0], "images": ["5", 0]},
                },
            }

        with (
            mock.patch.object(continuity_resolution, "seam_adapter_path", return_value=adapter_file),
            mock.patch.object(continuity_resolution, "vae_calibrator_path", return_value=cal_file),
            mock.patch.object(disk_cache.folder_paths, "get_full_path", return_value=None),
        ):
            # All strengths 0.0 -> bundled_weights and fingerprints omitted.
            gen_off = run_record.generation(build_prompt(), "6", continues=True)
            self.assertNotIn("bundled_weights", gen_off)
            self.assertNotIn("fingerprints", gen_off)

            # Fresh clip with seam_adapter_strength > 0 -> seam_adapter omitted.
            gen_fresh_adapter = run_record.generation(
                build_prompt(prot_enabled=True, adapter_strength=0.6), "6", continues=False
            )
            self.assertNotIn("bundled_weights", gen_fresh_adapter)
            self.assertNotIn("fingerprints", gen_fresh_adapter)

            # Disabled protection on continuing clip -> seam_adapter omitted.
            gen_disabled = run_record.generation(
                build_prompt(prot_enabled=False, adapter_strength=0.6), "6", continues=True
            )
            self.assertNotIn("bundled_weights", gen_disabled)
            self.assertNotIn("fingerprints", gen_disabled)

            # Linked `enabled` on H3C_ContinuityProtection -> ActiveBundledWeight marks enabled_is_link=True
            # for conservative hashing, while run_record omits unverified seam_adapter provenance.
            linked_enabled_prompt = build_prompt(prot_enabled=["bool_src", 0], adapter_strength=0.6)
            linked_enabled_prompt["bool_src"] = {"class_type": "BoolLiteral", "inputs": {"value": False}}
            bw_linked_en = continuity_resolution.resolve_bundled_weight(
                "seam_adapter",
                linked_enabled_prompt["3"]["inputs"],
                class_type="H3C_ContinuityProtection",
                continues=True,
            )
            self.assertIsNotNone(bw_linked_en)
            self.assertTrue(bw_linked_en.enabled_is_link)
            self.assertIsNone(bw_linked_en.run_record_entry())
            gen_linked_en = run_record.generation(linked_enabled_prompt, "6", continues=True)
            self.assertNotIn("bundled_weights", gen_linked_en)
            self.assertNotIn("fingerprints", gen_linked_en)

            # H3C_ContinuityProtection passthrough segments (carried_video present, but no protection_receipt
            # and no timeline["degradation_protection"] dict) must NOT record seam_adapter via run_record.of().
            # Active H3C_Timeline vae_calibrator IS recorded, while deprecated H3C_ContextAVDecode strength is omitted.
            active_prompt = build_prompt(prot_enabled=True, adapter_strength=0.55, tl_cal_strength=0.7, ctx_cal_strength=0.9)
            fake_node = types.SimpleNamespace(
                hidden=types.SimpleNamespace(prompt=active_prompt, unique_id="6", extra_pnginfo=None)
            )
            passthrough_seg = types.SimpleNamespace(
                carried_video="carried",
                lora_overrides=None,
                protection_receipt=None,
                timeline={"protection_source": {"status": "skip"}},
            )
            run_passthrough = run_record.of(fake_node, passthrough_seg)
            self.assertEqual(
                run_passthrough.generation["bundled_weights"],
                [{"kind": "vae_calibrator", "name": continuity_resolution.VAE_CALIBRATOR_FILENAME, "strength": 0.7}],
            )
            self.assertNotIn(continuity_resolution.SEAM_ADAPTER_FILENAME, run_passthrough.generation["fingerprints"])

            # Deprecated H3C_ContextAVDecode vae_calibrator_strength alone emits no bundled_weights or fingerprints.
            gen_ctx_only = run_record.generation(build_prompt(ctx_cal_strength=0.7), "6", continues=True)
            self.assertNotIn("bundled_weights", gen_ctx_only)
            self.assertNotIn("fingerprints", gen_ctx_only)

            # Segments with a live protection_receipt OR degradation_protection timeline dict DO record seam_adapter.
            receipt_seg = types.SimpleNamespace(
                carried_video="carried",
                lora_overrides=None,
                protection_receipt=object(),
                timeline={},
            )
            run_receipt = run_record.of(fake_node, receipt_seg)
            self.assertTrue(
                any(item["kind"] == "seam_adapter" for item in run_receipt.generation["bundled_weights"])
            )
            self.assertIn(continuity_resolution.SEAM_ADAPTER_FILENAME, run_receipt.generation["fingerprints"])

            timeline_prot_seg = types.SimpleNamespace(
                carried_video="carried",
                lora_overrides=None,
                protection_receipt=None,
                timeline={"degradation_protection": {"active": True}},
            )
            run_tl_prot = run_record.of(fake_node, timeline_prot_seg)
            self.assertTrue(
                any(item["kind"] == "seam_adapter" for item in run_tl_prot.generation["bundled_weights"])
            )

            # Active seam_adapter + active vae_calibrator (from H3C_Timeline only; H3C_ContextAVDecode is omitted).
            gen_active = run_record.generation(
                build_prompt(prot_enabled=True, adapter_strength=0.55, tl_cal_strength=0.4, ctx_cal_strength=0.7),
                "6",
                continues=True,
            )
            adapter_name = continuity_resolution.SEAM_ADAPTER_FILENAME
            cal_name = continuity_resolution.VAE_CALIBRATOR_FILENAME
            self.assertEqual(
                gen_active["bundled_weights"],
                [
                    {"kind": "vae_calibrator", "name": cal_name, "strength": 0.4},
                    {"kind": "seam_adapter", "name": adapter_name, "strength": 0.55},
                ],
            )
            self.assertEqual(
                gen_active["fingerprints"].get(adapter_name),
                disk_cache.weight_fingerprint_for_path(adapter_file),
            )
            self.assertEqual(
                gen_active["fingerprints"].get(cal_name),
                disk_cache.weight_fingerprint_for_path(cal_file),
            )

            # H3C_ExportContinuousLatent with node_id=None (whole-prompt scan) omits deprecated vae_calibrator.
            export_prompt = {
                "10": {
                    "class_type": "H3C_ExportContinuousLatent",
                    "inputs": {"name": "seq", "vae_calibrator_strength": 0.8},
                }
            }
            gen_export = run_record.generation(export_prompt, None, continues=False)
            self.assertNotIn("bundled_weights", gen_export)
            self.assertNotIn("fingerprints", gen_export)

        # Verify takes._generation forwards bundled_weights when non-empty and omits when empty/absent.
        takes_src = (ROOT / "h3_continuity" / "takes.py").read_text(encoding="utf-8")
        takes_tree = ast.parse(takes_src, filename="takes.py")
        gen_fn_node = next(
            node for node in takes_tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_generation"
        )
        ns: dict = {}
        exec(compile(ast.Module(body=[gen_fn_node], type_ignores=[]), "takes.py", "exec"), ns)
        takes_generation = ns["_generation"]

        with_bw = takes_generation({"generation": gen_active})
        self.assertEqual(with_bw["generation"]["bundled_weights"], gen_active["bundled_weights"])
        self.assertEqual(with_bw["generation"]["fingerprints"], gen_active["fingerprints"])

        without_bw = takes_generation({"generation": {"models": ["m.safetensors"], "loras": [], "bundled_weights": []}})
        self.assertNotIn("bundled_weights", without_bw["generation"])


class ContinuitySchemaDriftAstTest(unittest.TestCase):
    def test_every_continuity_node_schema_input_is_classified(self):
        targets = {
            "H3C_ContinuationModel": ROOT / "h3_continuity" / "nodes.py",
            "H3C_ClipLoraRouter": ROOT / "h3_continuity" / "nodes.py",
            "H3C_ContinuityProtection": ROOT / "h3_continuity" / "protection.py",
            "H3C_ContextWindows": ROOT / "h3_continuity" / "windows.py",
            "H3C_SigmasTail": ROOT / "h3_continuity" / "nodes.py",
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

    def test_every_bundled_weight_node_is_registered_and_covered(self):
        h3_dir = ROOT / "h3_continuity"
        node_classes: dict[str, tuple[Path, ast.ClassDef]] = {}
        discovered_strength_inputs: list[tuple[str, str]] = []

        for py_path in sorted(h3_dir.glob("*.py")):
            tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
            for stmt in ast.walk(tree):
                if not isinstance(stmt, ast.ClassDef) or not stmt.name.startswith("H3C_"):
                    continue
                node_classes[stmt.name] = (py_path, stmt)
                for item in stmt.body:
                    if isinstance(item, ast.FunctionDef) and item.name == "define_schema":
                        for sub in ast.walk(item):
                            if isinstance(sub, ast.keyword) and sub.arg == "inputs" and isinstance(sub.value, ast.List):
                                for elt in sub.value.elts:
                                    if isinstance(elt, ast.Call) and elt.args and isinstance(elt.args[0], ast.Constant):
                                        inp_name = str(elt.args[0].value)
                                        if inp_name.endswith(("_lora_strength", "_adapter_strength", "_calibrator_strength")):
                                            discovered_strength_inputs.append((stmt.name, inp_name))

        # 1. Every H3C_* node with a live bundled weight *_strength schema input must be registered.
        # Deprecated compatibility-only inputs ignored at runtime must remain deregistered.
        deprecated_ignored_inputs = {
            ("H3C_ContextAVDecode", "vae_calibrator_strength"),
            ("H3C_ExportContinuousLatent", "vae_calibrator_strength"),
        }
        for node_id, _inp_name in sorted(deprecated_ignored_inputs):
            self.assertNotIn(node_id, continuity_resolution.NODE_WEIGHT_SPECS)
            self.assertNotIn(node_id, continuity_resolution.BUNDLED_WEIGHT_NODES)

        live_strength_inputs = [
            pair for pair in discovered_strength_inputs if pair not in deprecated_ignored_inputs
        ]
        self.assertTrue(live_strength_inputs, "Expected at least one bundled weight *_strength input")
        for node_id, inp_name in live_strength_inputs:
            node_specs = continuity_resolution.NODE_WEIGHT_SPECS.get(node_id, ())
            self.assertTrue(
                node_specs,
                f"Node {node_id} declares {inp_name!r} but is missing from continuity_resolution.NODE_WEIGHT_SPECS",
            )
            matching_specs = [s for s in node_specs if s.strength_input == inp_name]
            self.assertEqual(
                len(matching_specs),
                1,
                f"Node {node_id} input {inp_name!r} must map to exactly one NodeWeightSpec, got {matching_specs}",
            )

        # 2. Every registered weight node must define fingerprint_inputs stamping the weight.
        all_registered_nodes = set(continuity_resolution.BUNDLED_WEIGHT_NODES) | set(
            continuity_resolution.NODE_WEIGHT_SPECS
        )
        for node_id in sorted(all_registered_nodes):
            self.assertIn(node_id, node_classes, f"Registered node {node_id} not found in h3_continuity/*.py")
            py_path, cls_node = node_classes[node_id]
            methods = {
                item.name: item
                for item in cls_node.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            self.assertIn(
                "fingerprint_inputs",
                methods,
                f"Bundled-weight node {node_id} ({py_path.name}) must define fingerprint_inputs",
            )
            fp_src = ast.unparse(methods["fingerprint_inputs"])
            self.assertTrue(
                "bundled_weight_fingerprint" in fp_src
                or "_seam_lora_fingerprint" in fp_src
                or "node_weights_fingerprint" in fp_src,
                f"{node_id}.fingerprint_inputs ({py_path.name}) must stamp its weights via "
                "disk_cache.bundled_weight_fingerprint or disk_cache.node_weights_fingerprint",
            )

        # 3. Every BundledWeightSpec filename must match h3_continuity/learned_continuity.py constants.
        wm_tree = ast.parse((h3_dir / "weights_manifest.py").read_text(encoding="utf-8"))
        wm_constants = {}
        for stmt in wm_tree.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                    wm_constants[stmt.targets[0].id] = stmt.value.value
        lc_tree = ast.parse((h3_dir / "learned_continuity.py").read_text(encoding="utf-8"))
        lc_constants = {}
        for stmt in lc_tree.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                    lc_constants[stmt.targets[0].id] = stmt.value.value
                elif (
                    isinstance(stmt.value, ast.Attribute)
                    and isinstance(stmt.value.value, ast.Name)
                    and stmt.value.value.id == "weights_manifest"
                    and stmt.value.attr in wm_constants
                ):
                    lc_constants[stmt.targets[0].id] = wm_constants[stmt.value.attr]
        for kind, spec in continuity_resolution.BUNDLED_WEIGHT_SPECS.items():
            self.assertEqual(
                lc_constants.get(spec.filename_attr),
                spec.default_filename,
                f"BundledWeightSpec {kind!r} filename drift vs learned_continuity.{spec.filename_attr}",
            )

        # 4. continuity_resolution.py must remain free of torch, safetensors, and ComfyUI top-level imports.
        cr_tree = ast.parse((h3_dir / "continuity_resolution.py").read_text(encoding="utf-8"))
        forbidden_prefixes = ("torch", "safetensors", "comfy", "folder_paths")
        for stmt in cr_tree.body:
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    self.assertFalse(
                        alias.name.startswith(forbidden_prefixes),
                        f"Forbidden top-level import {alias.name!r} in continuity_resolution.py",
                    )
            elif isinstance(stmt, ast.ImportFrom) and stmt.module:
                self.assertFalse(
                    stmt.module.startswith(forbidden_prefixes),
                    f"Forbidden top-level import from {stmt.module!r} in continuity_resolution.py",
                )

        # 5. Provenance coverage: every registered bundled-weight node is resolved by run_record.generation.
        for kind, spec in continuity_resolution.BUNDLED_WEIGHT_SPECS.items():
            for node_id in spec.nodes:
                if node_id in spec.timeline_json_nodes:
                    inputs = {"timeline": f'{{"version": 1, "{spec.strength_input}": 0.5}}'}
                else:
                    inputs = {spec.strength_input: 0.5}
                    if spec.enabled_input:
                        inputs[spec.enabled_input] = True
                prompt_dict = {"1": {"class_type": node_id, "inputs": inputs}}
                gen = run_record.generation(prompt_dict, "1", continues=True)
                bucket_items = gen["loras"] if spec.provenance_bucket == "loras" else gen.get("bundled_weights", [])
                self.assertTrue(
                    any(item.get("name") == spec.default_filename for item in bucket_items),
                    f"run_record.generation did not record {kind!r} for registered node {node_id}",
                )

        # 6. Disk cache GraphHasher coverage: every registered bundled-weight node invalidates on weight mutation,
        # and the generic BUNDLED_WEIGHT_NODES fallback resolves `continues` for requires_continues=True specs.
        tmpdir = tempfile.mkdtemp(prefix="h3c-guardrail-gh-")
        self.addCleanup(shutil.rmtree, tmpdir, True)
        cont_seg = types.SimpleNamespace(carried_video="carried", lora_overrides=[])
        fresh_seg = types.SimpleNamespace(carried_video=None, lora_overrides=[])

        def _hash(prompt_dict, target_id, outputs_map):
            hasher = disk_cache.GraphHasher(_MiniPrompt(prompt_dict), set(), lambda nid: outputs_map.get(str(nid)))
            with mock.patch.object(disk_cache, "node_class", lambda name: None):
                return hasher.node(target_id)

        fake_prot_mod = types.ModuleType("h3_continuity.protection")
        fake_prot_mod.passthrough_reason = lambda seg: "Fresh clip." if getattr(seg, "carried_video", None) is None else None
        fake_prot_mod.CONTEXT_WINDOWS_POLICIES = ("auto", "error")
        fake_prot_mod.DEFAULT_STRENGTH = 0.70
        fake_prot_mod.LIGHTING_BLOCKS = "31-33, 36-44, 47"
        fake_prot_mod.DEFAULT_FEATURE_GUARD = 0.55
        fake_prot_mod.DEFAULT_TAIL_NOISE_AUG = 0.0
        fake_prot_mod.cache_descriptor = lambda segment, seam_adapter_strength=0.0, **kw: {
            "seam_fp": disk_cache.bundled_weight_fingerprint(
                "seam_adapter",
                continuity_resolution.seam_adapter_path,
                continuity_resolution.seam_adapter_filename,
                seam_adapter_strength,
            ),
        }

        path_fn_by_kind = {
            "seam_lora": "seam_lora_path",
            "seam_adapter": "seam_adapter_path",
            "vae_calibrator": "vae_calibrator_path",
        }
        for kind, spec in continuity_resolution.BUNDLED_WEIGHT_SPECS.items():
            weight_file = Path(tmpdir) / f"{kind}.safetensors"
            weight_file.write_bytes(f"{kind}-v1".encode() * 16)
            for node_id in spec.nodes:
                if node_id in spec.timeline_json_nodes:
                    inputs = {"timeline": f'{{"version": 1, "{spec.strength_input}": 0.5}}'}
                else:
                    inputs = {spec.strength_input: 0.5}
                    if spec.enabled_input:
                        inputs[spec.enabled_input] = True
                    if spec.requires_continues:
                        inputs["model"] = ["m", 0]
                        inputs["segment"] = ["tl", 3]
                        if node_id == "H3C_ContinuityProtection":
                            inputs["latent"] = ["tl", 1]
                prompt_dict = {
                    "m": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                    "tl": {"class_type": "H3C_Timeline", "inputs": {}},
                    "target": {"class_type": node_id, "inputs": inputs},
                }
                outputs_map = {"tl": (None, None, None, [cont_seg])}
                with (
                    mock.patch.object(continuity_resolution, path_fn_by_kind[kind], return_value=weight_file),
                    mock.patch.dict(sys.modules, {"h3_continuity.protection": fake_prot_mod}),
                    mock.patch.object(sys.modules["h3_continuity"], "protection", fake_prot_mod, create=True),
                ):
                    h1 = _hash(prompt_dict, "target", outputs_map)
                    weight_file.write_bytes(f"{kind}-v2".encode() * 16)
                    st = os.stat(weight_file)
                    os.utime(weight_file, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))
                    h2 = _hash(prompt_dict, "target", outputs_map)
                self.assertNotEqual(
                    h1,
                    h2,
                    f"GraphHasher.node did not invalidate {node_id} when bundled weight {kind!r} changed",
                )

        # Verify generic BUNDLED_WEIGHT_NODES fallback handles a requires_continues=True node properly.
        synth_weight = Path(tmpdir) / "synth_cont.safetensors"
        synth_weight.write_bytes(b"synth-v1" * 16)
        synth_spec = continuity_resolution.BundledWeightSpec(
            kind="synth_cont",
            filename_attr="SYNTH_CONT_FILENAME",
            default_filename="synth_cont.safetensors",
            strength_input="synth_strength",
            nodes=("H3C_SyntheticContWeightNode",),
            requires_continues=True,
        )
        synth_prompt = {
            "tl": {"class_type": "H3C_Timeline", "inputs": {}},
            "synth": {
                "class_type": "H3C_SyntheticContWeightNode",
                "inputs": {"segment": ["tl", 3], "synth_strength": 0.5},
            },
        }
        with (
            mock.patch.dict(continuity_resolution.BUNDLED_WEIGHT_SPECS, {"synth_cont": synth_spec}),
            mock.patch.dict(
                continuity_resolution.BUNDLED_WEIGHT_NODES,
                {"H3C_SyntheticContWeightNode": ("synth_cont",)},
            ),
            mock.patch.object(continuity_resolution, "bundled_weight_path", return_value=synth_weight),
        ):
            h_fresh_1 = _hash(synth_prompt, "synth", {"tl": (None, None, None, [fresh_seg])})
            h_cont_1 = _hash(synth_prompt, "synth", {"tl": (None, None, None, [cont_seg])})
            synth_weight.write_bytes(b"synth-v2" * 16)
            st = os.stat(synth_weight)
            os.utime(synth_weight, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))
            h_fresh_2 = _hash(synth_prompt, "synth", {"tl": (None, None, None, [fresh_seg])})
            h_cont_2 = _hash(synth_prompt, "synth", {"tl": (None, None, None, [cont_seg])})
        self.assertEqual(h_fresh_1, h_fresh_2)
        self.assertNotEqual(h_cont_1, h_cont_2)

    def test_bundled_weight_node_invalid_input_raises_uncacheable_without_reading_file(self):
        import builtins

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wdir = root / "weights"
            outside_dir = root / "outside"
            wdir.mkdir()
            outside_dir.mkdir()
            outside_txt = outside_dir / "secret.txt"
            outside_txt.write_bytes(b"S" * 510)

            synth_node_spec = (
                continuity_resolution.NodeWeightSpec(
                    kind="seam_lora",
                    node_id="H3C_SyntheticSelectableWeightNode",
                    strength_input="seam_lora_strength",
                    default_strength=0.65,
                    filename_input="lora_weights",
                    provenance_bucket="loras",
                    vram_stage="lora",
                ),
            )
            prompt = {
                "target": {
                    "class_type": "H3C_SyntheticSelectableWeightNode",
                    "inputs": {
                        "seam_lora_strength": 0.65,
                        "lora_weights": str(outside_txt),
                    },
                },
            }

            real_open = builtins.open
            real_stat = os.stat

            def _guard(fn, name):
                def _wrapped(path, *args, **kwargs):
                    try:
                        raw = os.fspath(path)
                    except TypeError:
                        return fn(path, *args, **kwargs)
                    if isinstance(raw, str) and "secret.txt" in raw:
                        raise AssertionError(f"Unconfined weight path reached {name}({path!r})")
                    return fn(path, *args, **kwargs)
                return _wrapped

            with (
                mock.patch.object(continuity_resolution, "WEIGHTS_DIR", wdir),
                mock.patch.dict(
                    continuity_resolution.BUNDLED_WEIGHT_NODES,
                    {"H3C_SyntheticSelectableWeightNode": ("seam_lora",)},
                ),
                mock.patch.dict(
                    continuity_resolution.NODE_WEIGHT_SPECS,
                    {"H3C_SyntheticSelectableWeightNode": synth_node_spec},
                ),
                mock.patch.object(disk_cache, "node_class", lambda name: None),
                mock.patch("builtins.open", side_effect=_guard(real_open, "open")),
                mock.patch("os.stat", side_effect=_guard(real_stat, "os.stat")),
            ):
                hasher = disk_cache.GraphHasher(_MiniPrompt(prompt), {}, lambda nid: None)
                with self.assertRaises(disk_cache.Uncacheable):
                    hasher.node("target")

    def test_preflight_active_weight_kinds_matches_node_weight_specs_and_fingerprint(self):
        # H3C_LearnedContinuity: independent calibrator + seam_lora gating
        self.assertEqual(
            continuity_resolution.preflight_active_weight_kinds(
                "H3C_LearnedContinuity",
                {
                    "enable_vae_calibrator": False,
                    "calibrator_blend": 1.0,
                    "enable_seam_lora": False,
                    "seam_lora_strength": 0.65,
                },
            ),
            frozenset(),
        )
        self.assertEqual(
            continuity_resolution.preflight_active_weight_kinds(
                "H3C_LearnedContinuity",
                {
                    "enable_vae_calibrator": True,
                    "calibrator_blend": 0.0,
                    "enable_seam_lora": True,
                    "seam_lora_strength": 0.65,
                },
            ),
            frozenset({"seam_lora"}),
        )
        self.assertEqual(
            continuity_resolution.preflight_active_weight_kinds(
                "H3C_LearnedContinuity",
                {
                    "enable_vae_calibrator": None,
                    "calibrator_blend": None,
                    "enable_seam_lora": None,
                    "seam_lora_strength": None,
                },
            ),
            frozenset({"vae_calibrator", "seam_lora"}),
        )

        # H3C_SeamLatentPolish
        self.assertEqual(
            continuity_resolution.preflight_active_weight_kinds(
                "H3C_SeamLatentPolish",
                {"enable_seam_adapter": False, "seam_adapter_strength": 0.6},
            ),
            frozenset(),
        )
        self.assertEqual(
            continuity_resolution.preflight_active_weight_kinds(
                "H3C_SeamLatentPolish",
                {"enable_seam_adapter": True, "seam_adapter_strength": 0.0},
            ),
            frozenset(),
        )
        self.assertEqual(
            continuity_resolution.preflight_active_weight_kinds(
                "H3C_SeamLatentPolish",
                {"enable_seam_adapter": None, "seam_adapter_strength": None},
            ),
            frozenset({"seam_adapter"}),
        )

        # H3C_SceneMemoryLoRA
        self.assertEqual(
            continuity_resolution.preflight_active_weight_kinds(
                "H3C_SceneMemoryLoRA",
                {"enabled": False, "strength": 0.85},
            ),
            frozenset(),
        )
        self.assertEqual(
            continuity_resolution.preflight_active_weight_kinds(
                "H3C_SceneMemoryLoRA",
                {"enabled": True, "strength": 0.0},
            ),
            frozenset(),
        )
        self.assertEqual(
            continuity_resolution.preflight_active_weight_kinds(
                "H3C_SceneMemoryLoRA",
                {"enabled": None, "strength": None},
            ),
            frozenset({"scene_lora"}),
        )
        # Malformed enable/strength returns inactive so preflight reports the scalar error first.
        self.assertEqual(
            continuity_resolution.preflight_active_weight_kinds(
                "H3C_SceneMemoryLoRA",
                {"enabled": "yes", "strength": 0.85},
            ),
            frozenset(),
        )
        self.assertEqual(
            continuity_resolution.preflight_active_weight_kinds(
                "H3C_UnknownNode",
                {},
            ),
            frozenset(),
        )

        # Agreement with node_weights_fingerprint on disabled/zero-strength branches
        lc_off_inputs = {
            "enable_vae_calibrator": False,
            "calibrator_blend": 1.0,
            "calibrator_weights": "missing.safetensors",
            "enable_seam_lora": True,
            "seam_lora_strength": 0.0,
            "lora_weights": "missing.safetensors",
        }
        self.assertEqual(
            continuity_resolution.preflight_active_weight_kinds("H3C_LearnedContinuity", lc_off_inputs),
            frozenset(),
        )
        self.assertEqual(
            continuity_resolution.node_weights_fingerprint("H3C_LearnedContinuity", lc_off_inputs),
            (("vae_calibrator", "off"), ("seam_lora", "off")),
        )
        self.assertEqual(
            continuity_resolution.node_weights_fingerprint(
                "H3C_SeamLatentPolish",
                {"enable_seam_adapter": False, "seam_adapter_strength": 0.6, "adapter_weights": "missing.safetensors"},
            ),
            ("seam_adapter", "off"),
        )
        self.assertEqual(
            continuity_resolution.node_weights_fingerprint(
                "H3C_SceneMemoryLoRA",
                {"enabled": True, "strength": 0.0, "lora_path": "../../escape.safetensors"},
            ),
            ("scene_lora", "off"),
        )


if __name__ == "__main__":
    unittest.main()
