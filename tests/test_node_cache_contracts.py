"""Cache-invalidation contract tests for ComfyUI V3 nodes in H3 Continuity Studio.

Verifies:
- All 25 nodes registered in h3_continuity/extension.py satisfy the cache contract
  (every stateful or side-effecting node defines `fingerprint_inputs` or sets `not_idempotent=True`).
- `H3C_JoinChain`, `H3C_ExportContinuousLatent`, `H3C_StillConditioning`, `H3C_StillImageSource`,
  and `H3C_DiskCache` compute deterministic fingerprints that invalidate on disk mutations or
  `mode="refresh"`, remain stable when unchanged (including Run 1 -> Run 2 continuous export),
  and return `float("nan")` on linked, unparseable, or missing inputs.
- `H3C_StoryTurn` and `H3C_ReleaseLocalAI` declare `not_idempotent=True`,
  `H3C_ContinuityProtection` and `H3C_ContextAVDecode` fingerprint their bundled weights while
  `GraphHasher` preserves passthrough sampling cache hits on `H3C_ContinuityProtection`
  (`enabled=False`, fresh, bridge, replacement, or layer segments), and
  `H3C_DiskCache.check_lazy_status` keeps lazy sampler gating intact.
- Non-NaN fingerprints are compatible with `GraphHasher` (`disk_cache._is_nan` and `disk_cache._literal`).
"""

from __future__ import annotations

import ast
import importlib
import json
import math
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
H3_DIR = ROOT / "h3_continuity"
EXTENSION_PATH = H3_DIR / "extension.py"

FINGERPRINTED_NODES = {
    # Existing 5 disk-reading nodes
    "H3C_Sequence",
    "H3C_Timeline",
    "H3C_TimelineImage",
    "H3C_SceneMap",
    "H3C_ChunkMediaSource",
    # Newly fingerprinted 5 nodes (4 disk-reading + mode-gated disk cache)
    "H3C_JoinChain",
    "H3C_ExportContinuousLatent",
    "H3C_StillConditioning",
    "H3C_StillImageSource",
    "H3C_DiskCache",
    # LoRA / bundled-weight disk-reading nodes
    "H3C_ContinuationModel",
    "H3C_ClipLoraRouter",
    "H3C_ContinuityProtection",
    "H3C_ContextAVDecode",
    "H3C_LearnedContinuity",
    "H3C_SeamLatentPolish",
    "H3C_SceneMemoryLoRA",
    "H3C_MiniMaxH3ImageStill",
}

NOT_IDEMPOTENT_NODES = {
    "H3C_StoryTurn",
    "H3C_ReleaseLocalAI",
}

# Pure/stateless or strictly upstream-linked nodes that do not read mutable disk state by name/path
# or perform independent side effects without upstream invalidation.
PURE_OR_UPSTREAM_DRIVEN_NODES = {
    "H3C_Continue",
    "H3C_SigmasTail",
    "H3C_SaveSegment",
    "H3C_Story",
    "H3C_StillRecipe",
    "H3C_PH3ImageStill",
    "H3C_ContextWindows",
    "H3C_PH3StillSize",
    "H3C_MiniMaxPromptCaption",
}


def _discover_registered_nodes() -> list[str]:
    tree = ast.parse(EXTENSION_PATH.read_text(encoding="utf-8"), filename=str(EXTENSION_PATH))
    for stmt in tree.body:
        if isinstance(stmt, ast.ClassDef) and stmt.name == "H3ContinuityExtension":
            for item in stmt.body:
                if isinstance(item, ast.AsyncFunctionDef) and item.name == "get_node_list":
                    for body_stmt in item.body:
                        if isinstance(body_stmt, ast.Return) and isinstance(body_stmt.value, (ast.List, ast.Tuple)):
                            return [elt.id for elt in body_stmt.value.elts if isinstance(elt, ast.Name)]
    raise AssertionError("Could not extract node list from H3ContinuityExtension.get_node_list")


def _inspect_node_classes() -> dict[str, dict[str, object]]:
    info: dict[str, dict[str, object]] = {}
    for py_path in sorted(H3_DIR.glob("*.py")):
        source = py_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_path))
        for stmt in ast.walk(tree):
            if not isinstance(stmt, ast.ClassDef) or not stmt.name.startswith("H3C_"):
                continue
            methods = {
                item.name: item
                for item in stmt.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            not_idempotent = False
            define_schema = methods.get("define_schema")
            if define_schema is not None:
                for sub in ast.walk(define_schema):
                    if isinstance(sub, ast.Call):
                        for kw in sub.keywords:
                            if (
                                kw.arg == "not_idempotent"
                                and isinstance(kw.value, ast.Constant)
                                and kw.value.value is True
                            ):
                                not_idempotent = True
            info[stmt.name] = {
                "file": py_path.name,
                "has_fingerprint_inputs": "fingerprint_inputs" in methods,
                "not_idempotent": not_idempotent,
            }
    return info


class _ComfyStubContext:
    """Install minimal ComfyUI/torch stubs only when running outside ComfyUI's Python."""

    def __init__(self):
        self._added: list[str] = []
        self._saved: dict[str, object] = {}

    def _put(self, name: str, module: types.ModuleType) -> None:
        if name in sys.modules:
            return
        self._added.append(name)
        sys.modules[name] = module

    def __enter__(self):
        try:
            import comfy_api.latest  # noqa: F401
            import torch  # noqa: F401
            return self
        except ImportError:
            pass

        class _Schema:
            def __init__(self, **kwargs):
                self.__dict__.update(kwargs)
                self.not_idempotent = kwargs.get("not_idempotent", False)

        class _ComfyNodeInternal:
            pass

        class _ComfyNode(_ComfyNodeInternal):
            hidden = types.SimpleNamespace(dynprompt=None, unique_id=None, execution_list=None)

        def _first_real_override(cls, method_name):
            for base in cls.__mro__:
                if base in (_ComfyNode, _ComfyNodeInternal, object):
                    break
                if method_name in base.__dict__:
                    return base.__dict__[method_name]
            return None

        class _NodeOutput:
            def __init__(self, *args, **kwargs):
                self.args = args
                self.kwargs = kwargs

        class _SlotType:
            def __init__(self, kind="ANY"):
                self.kind = kind

            def Input(self, *args, **kwargs):
                return ("input", self.kind, args, kwargs)

            def Output(self, *args, **kwargs):
                return ("output", self.kind, args, kwargs)

        class _Autogrow:
            @staticmethod
            def Input(*args, **kwargs):
                return ("autogrow", args, kwargs)

            @staticmethod
            def TemplatePrefix(*args, **kwargs):
                return ("template_prefix", args, kwargs)

            @staticmethod
            def TemplateNames(*args, **kwargs):
                return ("template_names", args, kwargs)

        io_mod = types.SimpleNamespace(
            ComfyNode=_ComfyNode,
            Schema=_Schema,
            NodeOutput=_NodeOutput,
            Autogrow=_Autogrow,
            Hidden=types.SimpleNamespace(
                dynprompt="dynprompt",
                unique_id="unique_id",
                execution_list="execution_list",
                extra_pnginfo="extra_pnginfo",
            ),
            Custom=lambda kind: _SlotType(kind),
            String=_SlotType("STRING"),
            Int=_SlotType("INT"),
            Float=_SlotType("FLOAT"),
            Boolean=_SlotType("BOOLEAN"),
            Combo=_SlotType("COMBO"),
            Image=_SlotType("IMAGE"),
            Latent=_SlotType("LATENT"),
            Model=_SlotType("MODEL"),
            Vae=_SlotType("VAE"),
            Conditioning=_SlotType("CONDITIONING"),
            Audio=_SlotType("AUDIO"),
            Video=_SlotType("VIDEO"),
            AnyType=_SlotType("*"),
            Clip=_SlotType("CLIP"),
            Sigmas=_SlotType("SIGMAS"),
        )
        ui_mod = types.SimpleNamespace(PreviewText=lambda text: {"text": text})

        comfy_api = types.ModuleType("comfy_api")
        comfy_api_internal = types.ModuleType("comfy_api.internal")
        comfy_api_internal._ComfyNodeInternal = _ComfyNodeInternal
        comfy_api_internal.first_real_override = _first_real_override
        comfy_api_latest = types.ModuleType("comfy_api.latest")
        comfy_api_latest.ComfyExtension = type("ComfyExtension", (), {})
        comfy_api_latest.io = io_mod
        comfy_api_latest.ui = ui_mod
        comfy_api.internal = comfy_api_internal
        comfy_api.latest = comfy_api_latest

        input_impl = types.ModuleType("comfy_api.latest._input_impl")
        video_types = types.ModuleType("comfy_api.latest._input_impl.video_types")
        video_types.set_video_color_properties = lambda *a, **k: None
        video_types.video_stream_color_space = lambda *a, **k: None
        input_impl.video_types = video_types

        comfy_exec = types.ModuleType("comfy_execution")
        comfy_exec_utils = types.ModuleType("comfy_execution.graph_utils")
        comfy_exec_utils.GraphBuilder = type("GraphBuilder", (), {})
        comfy_exec_utils.ExecutionBlocker = type("ExecutionBlocker", (), {})
        comfy_exec_utils.is_link = (
            lambda v: isinstance(v, list)
            and len(v) == 2
            and isinstance(v[0], (str, int))
            and not isinstance(v[0], bool)
            and isinstance(v[1], int)
            and not isinstance(v[1], bool)
        )
        comfy_exec.graph_utils = comfy_exec_utils

        comfy_pkg = types.ModuleType("comfy")
        comfy_mm = types.ModuleType("comfy.model_management")
        comfy_nested = types.ModuleType("comfy.nested_tensor")
        comfy_nested.NestedTensor = type("NestedTensor", (), {})
        comfy_patcher = types.ModuleType("comfy.patcher_extension")
        comfy_pkg.model_management = comfy_mm
        comfy_pkg.nested_tensor = comfy_nested
        comfy_pkg.patcher_extension = comfy_patcher

        comfy_extras = types.ModuleType("comfy_extras")
        comfy_extras_audio = types.ModuleType("comfy_extras.nodes_audio")
        comfy_extras_audio.load = lambda *a, **k: None
        comfy_extras.nodes_audio = comfy_extras_audio

        class _DummyTensor:
            @property
            def T(self):
                return self

            def __matmul__(self, other):
                return self

            def __add__(self, other):
                return self

            def __mul__(self, other):
                return self

            def __rmul__(self, other):
                return self

        torch_mod = types.ModuleType("torch")
        torch_mod.Tensor = _DummyTensor
        torch_mod.tensor = lambda *a, **k: _DummyTensor()
        torch_mod.eye = lambda *a, **k: _DummyTensor()
        torch_mod.linalg = types.SimpleNamespace(solve=lambda *a, **k: _DummyTensor())
        torch_mod.float32 = float
        torch_mod.float16 = float
        torch_mod.bfloat16 = float
        torch_mod.dtype = object
        class _StubModule:
            def __init__(self):
                object.__setattr__(self, "_modules", {})

            def __setattr__(self, name, value):
                if isinstance(value, _StubModule):
                    modules = self.__dict__.get("_modules")
                    if modules is None:
                        raise AttributeError("cannot assign module before Module.__init__() call")
                    modules[name] = value
                object.__setattr__(self, name, value)

        torch_nn = types.ModuleType("torch.nn")
        torch_nn.Module = _StubModule
        torch_nn_f = types.ModuleType("torch.nn.functional")
        torch_nn.functional = torch_nn_f
        torch_mod.nn = torch_nn

        class _DummyArray:
            def __sub__(self, other):
                return self

            def __mul__(self, other):
                return self

            def __truediv__(self, other):
                return self

            def __itruediv__(self, other):
                return self

            def __setitem__(self, key, val):
                pass

            def sum(self):
                return 1.0

        numpy_mod = types.ModuleType("numpy")
        numpy_mod.array = lambda *a, **k: _DummyArray()
        numpy_mod.arange = lambda *a, **k: _DummyArray()
        numpy_mod.zeros = lambda *a, **k: _DummyArray()
        numpy_mod.kaiser = lambda *a, **k: _DummyArray()
        numpy_mod.sinc = lambda *a, **k: _DummyArray()
        numpy_mod.float32 = float
        numpy_mod.float64 = float
        numpy_mod.uint8 = int
        numpy_mod.ndarray = object
        numpy_mod.linalg = types.SimpleNamespace(inv=lambda x: x)
        safetensors_mod = types.ModuleType("safetensors")
        safetensors_mod.safe_open = lambda *a, **k: None
        safetensors_mod.SafetensorError = type("SafetensorError", (Exception,), {})
        safetensors_torch = types.ModuleType("safetensors.torch")
        safetensors_torch.save_file = lambda *a, **k: None
        safetensors_torch.load_file = lambda *a, **k: {}
        safetensors_mod.torch = safetensors_torch

        folder_paths_mod = types.ModuleType("folder_paths")
        folder_paths_mod.get_output_directory = lambda: tempfile.gettempdir()
        folder_paths_mod.get_input_directory = lambda: tempfile.gettempdir()
        folder_paths_mod.get_temp_directory = lambda: tempfile.gettempdir()
        folder_paths_mod.get_filename_list = lambda folder: []
        folder_paths_mod.is_within_directory = lambda root, path: os.path.commonpath(
            [os.path.realpath(root), os.path.realpath(path)]
        ) == os.path.realpath(root)

        nodes_mod = types.ModuleType("nodes")
        nodes_mod.NODE_CLASS_MAPPINGS = {}

        server_mod = types.ModuleType("server")
        server_mod.PromptServer = types.SimpleNamespace(instance=None)

        aiohttp_mod = types.ModuleType("aiohttp")
        aiohttp_web = types.ModuleType("aiohttp.web")
        aiohttp_mod.web = aiohttp_web
        aiohttp_mod.ClientError = type("ClientError", (Exception,), {})

        yaml_mod = types.ModuleType("yaml")
        yaml_mod.safe_load = lambda *a, **k: {}
        yaml_mod.YAMLError = type("YAMLError", (Exception,), {})

        for name, mod in (
            ("comfy_api", comfy_api),
            ("comfy_api.internal", comfy_api_internal),
            ("comfy_api.latest", comfy_api_latest),
            ("comfy_api.latest._input_impl", input_impl),
            ("comfy_api.latest._input_impl.video_types", video_types),
            ("comfy_execution", comfy_exec),
            ("comfy_execution.graph_utils", comfy_exec_utils),
            ("comfy", comfy_pkg),
            ("comfy.model_management", comfy_mm),
            ("comfy.nested_tensor", comfy_nested),
            ("comfy.patcher_extension", comfy_patcher),
            ("comfy_extras", comfy_extras),
            ("comfy_extras.nodes_audio", comfy_extras_audio),
            ("torch", torch_mod),
            ("torch.nn", torch_nn),
            ("torch.nn.functional", torch_nn_f),
            ("numpy", numpy_mod),
            ("safetensors", safetensors_mod),
            ("safetensors.torch", safetensors_torch),
            ("folder_paths", folder_paths_mod),
            ("nodes", nodes_mod),
            ("server", server_mod),
            ("aiohttp", aiohttp_mod),
            ("aiohttp.web", aiohttp_web),
            ("yaml", yaml_mod),
        ):
            self._put(name, mod)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._added:
            for key in list(sys.modules):
                if key == "h3_continuity" or key.startswith("h3_continuity."):
                    sys.modules.pop(key, None)
            for name in self._added:
                sys.modules.pop(name, None)


def _touch_with_delta(path: str, data: bytes) -> None:
    st_before = os.stat(path) if os.path.exists(path) else None
    with open(path, "wb") as f:
        f.write(data)
    if st_before is not None:
        new_ns = st_before.st_mtime_ns + 1_000_000_000
        os.utime(path, ns=(new_ns, new_ns))


class SchemaContractAuditTest(unittest.TestCase):
    """Audit all 29 registered ComfyUI nodes in h3_continuity/extension.py."""

    def test_all_registered_nodes_have_explicit_cache_contract(self):
        registered = _discover_registered_nodes()
        self.assertEqual(len(registered), 29, f"Expected 29 registered nodes, found {len(registered)}")
        inspected = _inspect_node_classes()

        all_classified = FINGERPRINTED_NODES | NOT_IDEMPOTENT_NODES | PURE_OR_UPSTREAM_DRIVEN_NODES
        self.assertEqual(
            set(registered),
            all_classified,
            "Every node in H3ContinuityExtension.get_node_list() must be classified as fingerprinted, "
            "not_idempotent, or pure/upstream-driven",
        )
        # Disjointness check
        self.assertFalse(FINGERPRINTED_NODES & NOT_IDEMPOTENT_NODES)
        self.assertFalse(FINGERPRINTED_NODES & PURE_OR_UPSTREAM_DRIVEN_NODES)
        self.assertFalse(NOT_IDEMPOTENT_NODES & PURE_OR_UPSTREAM_DRIVEN_NODES)

        for node_name in registered:
            with self.subTest(node=node_name):
                self.assertIn(node_name, inspected, f"Class {node_name} not found in h3_continuity/*.py")
                meta = inspected[node_name]
                if node_name in FINGERPRINTED_NODES:
                    self.assertTrue(
                        meta["has_fingerprint_inputs"],
                        f"Stateful disk-reading node {node_name} ({meta['file']}) must define fingerprint_inputs",
                    )
                elif node_name in NOT_IDEMPOTENT_NODES:
                    self.assertTrue(
                        meta["not_idempotent"],
                        f"Side-effecting node {node_name} ({meta['file']}) must set not_idempotent=True in define_schema",
                    )
                else:
                    # Pure/upstream-driven nodes are allowed to omit both.
                    self.assertIn(node_name, PURE_OR_UPSTREAM_DRIVEN_NODES)


class NodeFingerprintAndNotIdempotentBehaviorTest(unittest.TestCase):
    """Behavioral tests for fingerprint_inputs, not_idempotent=True, and GraphHasher compatibility."""

    @classmethod
    def setUpClass(cls):
        cls._stub = _ComfyStubContext()
        cls._stub.__enter__()
        cls.nodes_mod = importlib.import_module("h3_continuity.nodes")
        cls.store = importlib.import_module("h3_continuity.store")
        cls.timeline_node = importlib.import_module("h3_continuity.timeline_node")
        cls.continuity_resolution = importlib.import_module("h3_continuity.continuity_resolution")
        cls.story_node = importlib.import_module("h3_continuity.story_node")
        cls.windows = importlib.import_module("h3_continuity.windows")
        cls.continuous_decode = importlib.import_module("h3_continuity.continuous_decode")
        cls.still_nodes = importlib.import_module("h3_continuity.still_nodes")
        cls.minimax_image_nodes = importlib.import_module("h3_continuity.minimax_image_nodes")
        cls.disk_cache = importlib.import_module("h3_continuity.disk_cache")
        cls.protection = importlib.import_module("h3_continuity.protection")
        cls.learned_continuity = importlib.import_module("h3_continuity.learned_continuity")

    @classmethod
    def tearDownClass(cls):
        cls._stub.__exit__(None, None, None)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="h3c-cache-contract-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _make_sequence(self, name: str, count: int) -> str:
        folder = os.path.join(self.tmp, name)
        os.makedirs(folder, exist_ok=True)
        segments = []
        for idx in range(1, count + 1):
            stem = f"seg_{idx:04d}"
            latent_path = os.path.join(folder, f"{stem}.safetensors")
            with open(latent_path, "wb") as f:
                f.write(f"latent-{idx}".encode())
            segments.append({"index": idx, "stem": stem, "frames": 39, "context_frames": 0})
        manifest = {"version": 1, "name": name, "segments": segments, "takes": []}
        with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f)
        return folder

    def test_join_chain_fingerprint_detects_disk_mutations_and_falls_back_to_nan(self):
        H3C_JoinChain = self.windows.H3C_JoinChain
        folder = self._make_sequence("seq_a", 2)

        with mock.patch.object(self.nodes_mod, "sequences_root", return_value=self.tmp):
            fp1 = H3C_JoinChain.fingerprint_inputs("seq_a", 1, 0)
            fp2 = H3C_JoinChain.fingerprint_inputs("seq_a", 1, 0)
            self.assertFalse(self.disk_cache._is_nan(fp1))
            self.assertEqual(fp1, fp2)
            # GraphHasher compatibility
            self.assertIsInstance(self.disk_cache._literal(fp1), str)

            # Replacing an existing segment latent on disk invalidates fingerprint
            _touch_with_delta(os.path.join(folder, "seg_0002.safetensors"), b"latent-2-updated")
            fp_replaced = H3C_JoinChain.fingerprint_inputs("seq_a", 1, 0)
            self.assertNotEqual(fp_replaced, fp1)

            # Adding a new segment (with last_segment=0) invalidates fingerprint
            self._make_sequence("seq_a", 3)
            fp_added = H3C_JoinChain.fingerprint_inputs("seq_a", 1, 0)
            self.assertNotEqual(fp_added, fp_replaced)

            # Missing latent file returns NaN
            os.remove(os.path.join(folder, "seg_0003.safetensors"))
            self.assertTrue(math.isnan(H3C_JoinChain.fingerprint_inputs("seq_a", 1, 0)))

            # Linked (None), bool, or missing sequence returns NaN
            self.assertTrue(math.isnan(H3C_JoinChain.fingerprint_inputs(None, 1, 0)))
            self.assertTrue(math.isnan(H3C_JoinChain.fingerprint_inputs("seq_a", None, 0)))
            self.assertTrue(math.isnan(H3C_JoinChain.fingerprint_inputs("seq_a", 1, None)))
            self.assertTrue(math.isnan(H3C_JoinChain.fingerprint_inputs("seq_a", True, 0)))
            self.assertTrue(math.isnan(H3C_JoinChain.fingerprint_inputs("missing_seq", 1, 0)))

    def test_export_continuous_latent_fingerprint_avoids_run2_double_export_and_detects_segment_changes(self):
        H3C_ExportContinuousLatent = self.continuous_decode.H3C_ExportContinuousLatent
        folder = self._make_sequence("seq_exp", 2)
        out_mp4 = os.path.join(folder, "seq_exp_continuous.mp4")

        with mock.patch.object(self.continuous_decode, "sequences_root", return_value=self.tmp):
            # Regression test for clean two-run lifecycle:
            # Run 1: fingerprint_inputs runs BEFORE execute() while target MP4 does not exist yet.
            self.assertFalse(os.path.exists(out_mp4))
            fp_run1 = H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp")
            self.assertFalse(self.disk_cache._is_nan(fp_run1))
            self.assertIsInstance(self.disk_cache._literal(fp_run1), str)

            # Simulate Run 1 execute() creating the output MP4 on disk.
            with open(out_mp4, "wb") as f:
                f.write(b"fake-mp4")

            # Run 2: with unchanged segments, fingerprint MUST match Run 1 (cache hit, no double-export).
            fp_run2 = H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp")
            self.assertEqual(fp_run2, fp_run1)

            # Changing output_suffix changes the fingerprint.
            fp_other_suffix = H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", output_suffix="_master")
            self.assertNotEqual(fp_other_suffix, fp_run1)

            # Changing vae_calibrator_strength changes the fingerprint, and mutating the calibrator
            # weight file invalidates only when strength > 0.0.
            cal_file = os.path.join(self.tmp, "h3_vae_roundtrip_calibrator_v1.safetensors")
            with open(cal_file, "wb") as f:
                f.write(b"cal-export-v1" * 16)
            with mock.patch.object(self.continuity_resolution, "vae_calibrator_path", return_value=Path(cal_file)):
                fp_cal_off_v1 = H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", vae_calibrator_strength=0.0)
                fp_cal_on_v1 = H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", vae_calibrator_strength=0.5)
                self.assertEqual(fp_cal_off_v1, fp_run1)
                self.assertNotEqual(fp_cal_on_v1, fp_run1)

                _touch_with_delta(cal_file, b"cal-export-v2" * 16)
                fp_cal_off_v2 = H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", vae_calibrator_strength=0.0)
                fp_cal_on_v2 = H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", vae_calibrator_strength=0.5)
                self.assertEqual(fp_cal_off_v2, fp_cal_off_v1)
                self.assertNotEqual(fp_cal_on_v2, fp_cal_on_v1)

            # Missing -> present calibrator file transition invalidates active fingerprint only.
            missing_cal = os.path.join(self.tmp, "missing_export_cal.safetensors")
            with mock.patch.object(self.continuity_resolution, "vae_calibrator_path", return_value=Path(missing_cal)):
                fp_cal_missing = H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", vae_calibrator_strength=0.5)
                with open(missing_cal, "wb") as f:
                    f.write(b"cal-export-created" * 16)
                fp_cal_created = H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", vae_calibrator_strength=0.5)
                self.assertNotEqual(fp_cal_missing, fp_cal_created)

            # Updating a segment latent invalidates fingerprint.
            _touch_with_delta(os.path.join(folder, "seg_0001.safetensors"), b"latent-1-new")
            fp_seg_changed = H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp")
            self.assertNotEqual(fp_seg_changed, fp_run1)

            # Adding a new segment (with last_segment=0) invalidates fingerprint.
            self._make_sequence("seq_exp", 3)
            fp_seg_added = H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp")
            self.assertNotEqual(fp_seg_added, fp_seg_changed)

            # Linked, reserved suffix, non-finite/bool strength, or missing sequence/manifest returns NaN.
            self.assertTrue(math.isnan(H3C_ExportContinuousLatent.fingerprint_inputs(None)))
            self.assertTrue(math.isnan(H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", first_segment=None)))
            self.assertTrue(math.isnan(H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", output_suffix=None)))
            self.assertTrue(math.isnan(H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", output_suffix="_full")))
            self.assertTrue(math.isnan(H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", vae_calibrator_strength=None)))
            self.assertTrue(math.isnan(H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", vae_calibrator_strength=True)))
            self.assertTrue(math.isnan(H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", vae_calibrator_strength=float("nan"))))
            self.assertTrue(math.isnan(H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", vae_calibrator_strength=float("inf"))))
            self.assertTrue(math.isnan(H3C_ExportContinuousLatent.fingerprint_inputs("no_such_seq")))

    def test_still_conditioning_fingerprint_tracks_refmods_replacements_guides_and_pins(self):
        H3C_StillConditioning = self.still_nodes.H3C_StillConditioning
        rep_file = os.path.join(self.tmp, "rep.png")
        guide_file = os.path.join(self.tmp, "guide.png")
        pin_file = os.path.join(self.tmp, "seg_0001.mp4")
        for path, content in ((rep_file, b"rep-1"), (guide_file, b"guide-1"), (pin_file, b"vid-1")):
            with open(path, "wb") as f:
                f.write(content)

        ref_stamp = ["v1"]
        timeline_json = json.dumps({
            "version": 1,
            "boxes": [{"id": "b1", "frames": 39, "prompt": "test", "seed": 1}],
            "refmods": [{"slot": "image1", "name": "hero", "kind": "image", "strength": 1.0}],
            "reference_replacements": {
                "image2": {"file": {"type": "input", "subfolder": "", "filename": "rep.png"}},
            },
        })
        base_envelope = {
            "body": {
                "name": "seq_still",
                "timeline": timeline_json,
                "box": "b1",
                "target": {"kind": "first"},
                "settings": {"context_frames": 39},
            },
            "references": [
                {"slot": "image1", "kind": "image", "port": "ref_images.ref_image_0", "refmod": {"slot": "image1"}},
                {
                    "slot": "image2",
                    "kind": "image",
                    "port": "ref_images.ref_image_1",
                    "file": {"type": "input", "subfolder": "", "filename": "rep.png"},
                },
            ],
            "guide_source": {
                "box": "b1",
                "file": {"type": "output", "subfolder": "h3_previews", "filename": "guide.png"},
            },
        }

        def fake_resolve(parsed):
            for ref in parsed.refmods:
                ref["stamp"] = ref_stamp[0]

        with (
            mock.patch.object(self.still_nodes.refmods, "resolve", side_effect=fake_resolve),
            mock.patch.object(self.still_nodes.reference_replacements, "file_path", return_value=rep_file),
            mock.patch.object(self.still_nodes.stills, "file_path", return_value=guide_file),
            mock.patch.object(self.still_nodes.stills, "_target_frame", return_value=0),
        ):
            payload = json.dumps(base_envelope)
            fp1 = H3C_StillConditioning.fingerprint_inputs(source_pin=payload)
            fp2 = H3C_StillConditioning.fingerprint_inputs(source_pin=payload)
            self.assertFalse(self.disk_cache._is_nan(fp1))
            self.assertEqual(fp1, fp2)
            self.assertIsInstance(self.disk_cache._literal(fp1), str)

            # RefMod file stamp changes
            ref_stamp[0] = "v2"
            fp_refmod = H3C_StillConditioning.fingerprint_inputs(source_pin=payload)
            self.assertNotEqual(fp_refmod, fp1)

            # Replacement media file changes
            _touch_with_delta(rep_file, b"rep-2-modified")
            fp_rep = H3C_StillConditioning.fingerprint_inputs(source_pin=payload)
            self.assertNotEqual(fp_rep, fp_refmod)

            # Guide image file changes
            _touch_with_delta(guide_file, b"guide-2-modified")
            fp_guide = H3C_StillConditioning.fingerprint_inputs(source_pin=payload)
            self.assertNotEqual(fp_guide, fp_rep)

            # Pinned pixel source changes
            pin_envelope = dict(base_envelope)
            pin_envelope.pop("guide_source")
            pin_envelope["pin"] = {"box": "b1", "moment": 0}
            pin_payload = json.dumps(pin_envelope)
            fake_resolved = {"folder": self.tmp, "entry": {"stem": "seg_0001"}, "conditioning": "pixels"}
            with (
                mock.patch.object(self.still_nodes.stills, "resolve_pin", return_value=fake_resolved),
                mock.patch.object(self.still_nodes.stills, "_pixel_source_path", return_value=(pin_file, False)),
            ):
                fp_pin1 = H3C_StillConditioning.fingerprint_inputs(source_pin=pin_payload)
                _touch_with_delta(pin_file, b"vid-2-modified")
                fp_pin2 = H3C_StillConditioning.fingerprint_inputs(source_pin=pin_payload)
                self.assertNotEqual(fp_pin1, fp_pin2)

            # Missing guide file -> NaN
            os.remove(guide_file)
            self.assertTrue(math.isnan(H3C_StillConditioning.fingerprint_inputs(source_pin=payload)))

            # Linked (None) or unparseable source_pin -> NaN
            self.assertTrue(math.isnan(H3C_StillConditioning.fingerprint_inputs(source_pin=None)))
            self.assertTrue(math.isnan(H3C_StillConditioning.fingerprint_inputs(source_pin="{bad json")))

    def test_still_image_source_fingerprint_tracks_file_and_pin_sources(self):
        H3C_StillImageSource = self.still_nodes.H3C_StillImageSource
        img_file = os.path.join(self.tmp, "plate.png")
        with open(img_file, "wb") as f:
            f.write(b"png-v1")

        file_source = json.dumps({"file": {"type": "input", "subfolder": "", "filename": "plate.png"}})
        with mock.patch.object(self.still_nodes.reference_replacements, "file_path", return_value=img_file):
            fp1 = H3C_StillImageSource.fingerprint_inputs(source=file_source)
            fp2 = H3C_StillImageSource.fingerprint_inputs(source=file_source)
            self.assertFalse(self.disk_cache._is_nan(fp1))
            self.assertEqual(fp1, fp2)
            self.assertIsInstance(self.disk_cache._literal(fp1), str)

            _touch_with_delta(img_file, b"png-v2-modified")
            fp3 = H3C_StillImageSource.fingerprint_inputs(source=file_source)
            self.assertNotEqual(fp3, fp1)

            # Missing file -> NaN
            os.remove(img_file)
            self.assertTrue(math.isnan(H3C_StillImageSource.fingerprint_inputs(source=file_source)))

        # Pin-based pixel source
        pin_file = os.path.join(self.tmp, "seg_0001_last.png")
        with open(pin_file, "wb") as f:
            f.write(b"last-v1")
        pin_source = json.dumps({"body": {"name": "s"}, "pin": {"box": "b1", "closing": True}})
        with (
            mock.patch.object(
                self.still_nodes.stills,
                "resolve_pin",
                return_value={"folder": self.tmp, "entry": {"stem": "seg_0001"}},
            ),
            mock.patch.object(self.still_nodes.stills, "_pixel_source_path", return_value=(pin_file, True)),
        ):
            fp_p1 = H3C_StillImageSource.fingerprint_inputs(source=pin_source)
            _touch_with_delta(pin_file, b"last-v2-modified")
            fp_p2 = H3C_StillImageSource.fingerprint_inputs(source=pin_source)
            self.assertNotEqual(fp_p1, fp_p2)

        # Linked (None), empty default '{}', or invalid JSON -> NaN
        self.assertTrue(math.isnan(H3C_StillImageSource.fingerprint_inputs(source=None)))
        self.assertTrue(math.isnan(H3C_StillImageSource.fingerprint_inputs(source="{}")))
        self.assertTrue(math.isnan(H3C_StillImageSource.fingerprint_inputs(source="not-json")))

    def test_barrier_nodes_disk_cache_fingerprinting_and_protection_cache_preservation(self):
        # Pure barrier nodes must declare not_idempotent=True.
        for cls in (
            self.story_node.H3C_StoryTurn,
            self.story_node.H3C_ReleaseLocalAI,
        ):
            with self.subTest(node=cls.__name__):
                schema = cls.define_schema()
                self.assertTrue(
                    getattr(schema, "not_idempotent", False),
                    f"{cls.__name__}.define_schema() must set not_idempotent=True",
                )

        # H3C_DiskCache must NOT set not_idempotent=True (would invalidate downstream RAM cache on every run);
        # instead fingerprint_inputs returns NaN only for mode="refresh" (or linked None) and a stable sentinel
        # for mode="use" / mode="off".
        H3C_DiskCache = self.disk_cache.H3C_DiskCache
        self.assertFalse(getattr(H3C_DiskCache.define_schema(), "not_idempotent", False))
        fp_use_1 = H3C_DiskCache.fingerprint_inputs(mode="use")
        fp_use_2 = H3C_DiskCache.fingerprint_inputs(mode="use")
        fp_off = H3C_DiskCache.fingerprint_inputs(mode="off")
        self.assertFalse(self.disk_cache._is_nan(fp_use_1))
        self.assertEqual(fp_use_1, fp_use_2)
        self.assertFalse(self.disk_cache._is_nan(fp_off))
        self.assertNotEqual(fp_use_1, fp_off)
        self.assertIsInstance(self.disk_cache._literal(fp_use_1), str)
        self.assertTrue(math.isnan(H3C_DiskCache.fingerprint_inputs(mode="refresh")))
        self.assertTrue(math.isnan(H3C_DiskCache.fingerprint_inputs(mode=None)))

        # H3C_DiskCache.check_lazy_status must still skip upstream sampling on a hit in mode="use",
        # and request "result" in mode="refresh" or on a cache miss.
        with (
            mock.patch.object(H3C_DiskCache, "_key", return_value=("abc123", {})),
            mock.patch.object(self.disk_cache, "has", return_value=True),
        ):
            self.assertEqual(H3C_DiskCache.check_lazy_status(result=None, keys={}, mode="use"), [])
            self.assertEqual(H3C_DiskCache.check_lazy_status(result=None, keys={}, mode="refresh"), ["result"])

        with (
            mock.patch.object(H3C_DiskCache, "_key", return_value=("abc123", {})),
            mock.patch.object(self.disk_cache, "has", return_value=False),
        ):
            self.assertEqual(H3C_DiskCache.check_lazy_status(result=None, keys={}, mode="use"), ["result"])

        # H3C_ContinuityProtection must NOT set not_idempotent=True (upstream H3C_Timeline already invalidates
        # on manifest/segment changes; unconditional invalidation would force full GPU re-sampling when
        # enabled=False or when only downstream decode/save settings change).
        H3C_ContinuityProtection = self.protection.H3C_ContinuityProtection
        self.assertFalse(getattr(H3C_ContinuityProtection.define_schema(), "not_idempotent", False))

        # Active ProtectionReceipt reuse: validate_save succeeds repeatedly across downstream-only re-runs
        # reusing the same cached owned segment and sampled latent without re-executing protection or sampler.
        receipt = self.protection.ProtectionReceipt()
        samples = {"data": [1, 2, 3]}
        receipt.accepted = {self.disk_cache.content_digest(samples)}
        receipt.descriptor = {"method": self.protection.METHOD, "strength": 0.7}
        receipt.complete = True
        owned = types.SimpleNamespace(protection_receipt=receipt)
        sampled_latent = {"samples": samples, self.protection.RECEIPT_KEY: receipt}
        desc_run1 = self.protection.validate_save(owned, sampled_latent)
        desc_run2 = self.protection.validate_save(owned, sampled_latent)
        self.assertEqual(desc_run1, receipt.descriptor)
        self.assertEqual(desc_run2, receipt.descriptor)

    def test_timeline_fingerprint_tracks_vae_calibrator_and_stays_stable_when_off(self):
        H3C_Timeline = self.timeline_node.H3C_Timeline
        seqs_dir = os.path.join(self.tmp, "sequences_cal")
        os.makedirs(seqs_dir, exist_ok=True)
        cal_file = os.path.join(self.tmp, "h3_vae_roundtrip_calibrator_v1.safetensors")
        with open(cal_file, "wb") as fh:
            fh.write(b"tl-cal-v1" * 16)

        tl_off = json.dumps({
            "version": 1,
            "vae_calibrator_strength": 0.0,
            "boxes": [{"id": "b1", "frames": 39, "prompt": "a cat", "seed": 1}],
        })
        tl_on = json.dumps({
            "version": 1,
            "vae_calibrator_strength": 0.5,
            "boxes": [{"id": "b1", "frames": 39, "prompt": "a cat", "seed": 1}],
        })

        with (
            mock.patch.object(self.timeline_node.continuity, "sequences_root", return_value=seqs_dir),
            mock.patch.object(self.continuity_resolution, "vae_calibrator_path", return_value=Path(cal_file)),
        ):
            fp_off_v1 = H3C_Timeline.fingerprint_inputs("seq_cal", timeline=tl_off)
            fp_on_v1 = H3C_Timeline.fingerprint_inputs("seq_cal", timeline=tl_on)
            self.assertFalse(self.disk_cache._is_nan(fp_off_v1))
            self.assertFalse(self.disk_cache._is_nan(fp_on_v1))
            self.assertNotEqual(fp_off_v1, fp_on_v1)

            _touch_with_delta(cal_file, b"tl-cal-v2" * 16)
            fp_off_v2 = H3C_Timeline.fingerprint_inputs("seq_cal", timeline=tl_off)
            fp_on_v2 = H3C_Timeline.fingerprint_inputs("seq_cal", timeline=tl_on)
            self.assertEqual(fp_off_v2, fp_off_v1)
            self.assertNotEqual(fp_on_v2, fp_on_v1)

            # When bundled_weight_fingerprint returns NaN, H3C_Timeline.fingerprint_inputs must
            # propagate bare top-level float("nan") rather than a tuple containing NaN.
            with mock.patch.object(self.disk_cache, "bundled_weight_fingerprint", return_value=float("nan")):
                fp_nan = H3C_Timeline.fingerprint_inputs("seq_cal", timeline=tl_on)
                self.assertIsInstance(fp_nan, float)
                self.assertTrue(math.isnan(fp_nan))

        # Missing -> present calibrator file transition invalidates active H3C_Timeline fingerprint only.
        missing_cal = os.path.join(self.tmp, "missing_tl_cal.safetensors")
        with (
            mock.patch.object(self.timeline_node.continuity, "sequences_root", return_value=seqs_dir),
            mock.patch.object(self.continuity_resolution, "vae_calibrator_path", return_value=Path(missing_cal)),
        ):
            fp_off_missing = H3C_Timeline.fingerprint_inputs("seq_cal", timeline=tl_off)
            fp_on_missing = H3C_Timeline.fingerprint_inputs("seq_cal", timeline=tl_on)
            with open(missing_cal, "wb") as fh:
                fh.write(b"tl-cal-created" * 16)
            self.assertEqual(H3C_Timeline.fingerprint_inputs("seq_cal", timeline=tl_off), fp_off_missing)
            self.assertNotEqual(H3C_Timeline.fingerprint_inputs("seq_cal", timeline=tl_on), fp_on_missing)

    def test_timeline_fingerprint_tracks_patch_masks_guides_loop_guide_and_clip_loras(self):
        H3C_Timeline = self.timeline_node.H3C_Timeline
        self.assertFalse(getattr(H3C_Timeline.define_schema(), "not_idempotent", False))

        out_dir = os.path.join(self.tmp, "output")
        previews_dir = os.path.join(out_dir, "h3_previews")
        in_dir = os.path.join(self.tmp, "input")
        loras_dir = os.path.join(self.tmp, "loras")
        seqs_dir = os.path.join(self.tmp, "sequences")
        for d in (previews_dir, in_dir, loras_dir, seqs_dir):
            os.makedirs(d, exist_ok=True)

        mask_file = os.path.join(previews_dir, "mask_main.png")
        mask_kf_file = os.path.join(previews_dir, "mask_kf.png")
        patch_guide_file = os.path.join(previews_dir, "patch_guide.png")
        legacy_guide_file = os.path.join(in_dir, "legacy_guide.png")
        frame_guide_file = os.path.join(previews_dir, "frame_guide.png")
        lora_file = os.path.join(loras_dir, "clip_style.safetensors")

        for path, payload in (
            (mask_file, b"mask-v1"),
            (mask_kf_file, b"mask-kf-v1"),
            (patch_guide_file, b"patch-guide-v1"),
            (legacy_guide_file, b"legacy-guide-v1"),
            (frame_guide_file, b"frame-guide-v1"),
            (lora_file, b"clip-lora-v1" * 16),
        ):
            with open(path, "wb") as fh:
                fh.write(payload)

        timeline_payload = {
            "version": 1,
            "requires": ["clip-edits-1", "clip-loras-1"],
            "boxes": [
                {
                    "id": "b1",
                    "frames": 39,
                    "prompt": "a cat walking",
                    "seed": 11,
                    "previews": [
                        {
                            "shot": 1,
                            "frame": 0,
                            "guide": {"filename": "frame_guide.png", "subfolder": "h3_previews", "type": "output"},
                        }
                    ],
                    "lora_overrides": [
                        {
                            "name": "clip_style.safetensors",
                            "strength_model": 0.7,
                            "strength_clip": 0.4,
                            "enabled": True,
                        }
                    ],
                    "patches": [
                        {
                            "id": "patch_mask",
                            "kind": "ai_chunk",
                            "in_frame": 0,
                            "out_frame": 16,
                            "spatial_mask": {
                                "file": {"filename": "mask_main.png", "subfolder": "h3_previews", "type": "output"},
                                "keyframes": [
                                    {
                                        "frame": 8,
                                        "file": {"filename": "mask_kf.png", "subfolder": "h3_previews", "type": "output"},
                                    }
                                ],
                            },
                        },
                        {
                            "id": "patch_kf",
                            "kind": "keyframe_chunk",
                            "in_frame": 16,
                            "out_frame": 32,
                            "keyframe_guides": [
                                {
                                    "frame": 20,
                                    "image": {"filename": "patch_guide.png", "subfolder": "h3_previews", "type": "output"},
                                }
                            ],
                        },
                    ],
                },
                {
                    "id": "b2",
                    "frames": 39,
                    "prompt": "closing loop",
                    "seed": 12,
                    "loop_to_start": True,
                    "patches": [
                        {
                            "id": "patch_legacy",
                            "kind": "keyframe_chunk",
                            "in_frame": 0,
                            "out_frame": 16,
                            "guide_frame": 4,
                            "keyframe_image": {"filename": "legacy_guide.png", "subfolder": "", "type": "input"},
                        }
                    ],
                },
            ],
        }
        tl_json = json.dumps(timeline_payload)

        def _get_dir_by_type(folder_type):
            return {"output": out_dir, "input": in_dir, "temp": out_dir}.get(folder_type)

        def _get_full_path(folder, filename):
            if folder == "loras":
                cand = os.path.join(loras_dir, filename)
                return cand if os.path.isfile(cand) else None
            return None

        import folder_paths as fp_mod

        with (
            mock.patch.object(self.nodes_mod, "sequences_root", return_value=seqs_dir),
            mock.patch.object(fp_mod, "get_output_directory", return_value=out_dir),
            mock.patch.object(fp_mod, "get_input_directory", return_value=in_dir),
            mock.patch.object(fp_mod, "get_directory_by_type", side_effect=_get_dir_by_type, create=True),
            mock.patch.object(fp_mod, "get_full_path", side_effect=_get_full_path, create=True),
        ):
            fp1 = H3C_Timeline.fingerprint_inputs("seq_tl", timeline=tl_json, context_frames=39)
            fp2 = H3C_Timeline.fingerprint_inputs("seq_tl", timeline=tl_json, context_frames=39)
            self.assertFalse(self.disk_cache._is_nan(fp1))
            self.assertEqual(fp1, fp2)
            self.assertIsInstance(self.disk_cache._literal(fp1), str)

            # 1. Overwriting spatial_mask PNG changes fingerprint
            _touch_with_delta(mask_file, b"mask-v2-updated")
            fp_mask = H3C_Timeline.fingerprint_inputs("seq_tl", timeline=tl_json, context_frames=39)
            self.assertNotEqual(fp_mask, fp1)

            # 2. Overwriting spatial_mask keyframe PNG changes fingerprint
            _touch_with_delta(mask_kf_file, b"mask-kf-v2-updated")
            fp_mask_kf = H3C_Timeline.fingerprint_inputs("seq_tl", timeline=tl_json, context_frames=39)
            self.assertNotEqual(fp_mask_kf, fp_mask)

            # 3. Overwriting keyframe_guides[*].image PNG changes fingerprint
            _touch_with_delta(patch_guide_file, b"patch-guide-v2-updated")
            fp_pg = H3C_Timeline.fingerprint_inputs("seq_tl", timeline=tl_json, context_frames=39)
            self.assertNotEqual(fp_pg, fp_mask_kf)

            # 4. Overwriting legacy keyframe_image PNG changes fingerprint
            _touch_with_delta(legacy_guide_file, b"legacy-guide-v2-updated")
            fp_legacy = H3C_Timeline.fingerprint_inputs("seq_tl", timeline=tl_json, context_frames=39)
            self.assertNotEqual(fp_legacy, fp_pg)

            # 5. Overwriting frame guide & loop guide PNG changes fingerprint
            _touch_with_delta(frame_guide_file, b"frame-guide-v2-updated")
            fp_fg = H3C_Timeline.fingerprint_inputs("seq_tl", timeline=tl_json, context_frames=39)
            self.assertNotEqual(fp_fg, fp_legacy)

            # 6. Overwriting per-clip LoRA safetensors changes fingerprint
            _touch_with_delta(lora_file, b"clip-lora-v2-updated" * 16)
            fp_lora = H3C_Timeline.fingerprint_inputs("seq_tl", timeline=tl_json, context_frames=39)
            self.assertNotEqual(fp_lora, fp_fg)

            # Verify loop guide_file stamp specifically even when frame_guides is mocked empty
            with mock.patch.object(self.timeline_node.rules, "frame_guides", return_value=[]):
                fp_loop_1 = H3C_Timeline.fingerprint_inputs("seq_tl", timeline=tl_json, context_frames=39)
                _touch_with_delta(frame_guide_file, b"frame-guide-v3-loop-only")
                fp_loop_2 = H3C_Timeline.fingerprint_inputs("seq_tl", timeline=tl_json, context_frames=39)
                self.assertNotEqual(fp_loop_1, fp_loop_2)

    def test_continuation_model_fingerprint_tracks_bundled_seam_lora_and_stays_stable_when_off(self):
        H3C_ContinuationModel = self.nodes_mod.H3C_ContinuationModel
        self.assertFalse(getattr(H3C_ContinuationModel.define_schema(), "not_idempotent", False))

        seam_file = Path(self.tmp) / "h3_seam_continuity_lora_v1.safetensors"
        seam_file.write_bytes(b"seam-v1" * 16)

        with mock.patch.object(self.continuity_resolution, "seam_lora_path", return_value=seam_file):
            # Off (default or 0.0): deterministic off-sentinel, invariant to seam file edits
            fp_off_default = H3C_ContinuationModel.fingerprint_inputs()
            fp_off_zero = H3C_ContinuationModel.fingerprint_inputs(seam_lora_strength=0.0)
            self.assertFalse(self.disk_cache._is_nan(fp_off_default))
            self.assertEqual(fp_off_default, fp_off_zero)
            self.assertIsInstance(self.disk_cache._literal(fp_off_default), str)

            # Positive strength: deterministic and invalidates when seam LoRA file is overwritten
            fp_on_1 = H3C_ContinuationModel.fingerprint_inputs(seam_lora_strength=0.6)
            fp_on_2 = H3C_ContinuationModel.fingerprint_inputs(seam_lora_strength=0.6)
            self.assertFalse(self.disk_cache._is_nan(fp_on_1))
            self.assertEqual(fp_on_1, fp_on_2)
            self.assertNotEqual(fp_on_1, fp_off_zero)
            self.assertIsInstance(self.disk_cache._literal(fp_on_1), str)

            # Linked strength (None): stamps seam LoRA file cleanly
            fp_linked_1 = H3C_ContinuationModel.fingerprint_inputs(seam_lora_strength=None)
            self.assertFalse(self.disk_cache._is_nan(fp_linked_1))
            self.assertEqual(fp_linked_1, fp_on_1)

            _touch_with_delta(str(seam_file), b"seam-v2-retrained" * 16)
            self.assertEqual(H3C_ContinuationModel.fingerprint_inputs(seam_lora_strength=0.0), fp_off_zero)
            fp_on_v2 = H3C_ContinuationModel.fingerprint_inputs(seam_lora_strength=0.6)
            fp_linked_v2 = H3C_ContinuationModel.fingerprint_inputs(seam_lora_strength=None)
            self.assertNotEqual(fp_on_v2, fp_on_1)
            self.assertNotEqual(fp_linked_v2, fp_linked_1)

            # Recoverable bad input falls back to NaN
            self.assertTrue(math.isnan(H3C_ContinuationModel.fingerprint_inputs(seam_lora_strength=True)))
            self.assertTrue(math.isnan(H3C_ContinuationModel.fingerprint_inputs(seam_lora_strength=float("nan"))))

    def test_clip_lora_router_fingerprint_tracks_seam_lora_and_static_or_opaque_lora_stack(self):
        H3C_ClipLoraRouter = self.nodes_mod.H3C_ClipLoraRouter
        self.assertFalse(getattr(H3C_ClipLoraRouter.define_schema(), "not_idempotent", False))

        seam_file = Path(self.tmp) / "h3_seam_continuity_lora_v1.safetensors"
        seam_file.write_bytes(b"seam-router-v1" * 16)
        loras_dir = os.path.join(self.tmp, "loras")
        os.makedirs(loras_dir, exist_ok=True)
        lora_a = os.path.join(loras_dir, "style_a.safetensors")
        lora_b = os.path.join(loras_dir, "style_b.safetensors")
        with open(lora_a, "wb") as fh:
            fh.write(b"lora-a-v1" * 16)
        with open(lora_b, "wb") as fh:
            fh.write(b"lora-b-v1" * 16)

        class _FakeDynPrompt:
            def __init__(self, graph):
                self._graph = graph

            def has_node(self, node_id):
                return node_id in self._graph

            def get_node(self, node_id):
                return self._graph[node_id]

        def _get_full_path(folder, filename):
            if folder == "loras":
                cand = os.path.join(loras_dir, filename)
                return cand if os.path.isfile(cand) else None
            return None

        import folder_paths as fp_mod

        with (
            mock.patch.object(self.continuity_resolution, "seam_lora_path", return_value=seam_file),
            mock.patch.object(fp_mod, "get_full_path", side_effect=_get_full_path, create=True),
        ):
            # 1. Unconnected lora_stack (no dynprompt or dynprompt without lora_stack input) -> stable non-NaN
            fp_unconn_1 = H3C_ClipLoraRouter.fingerprint_inputs(seam_lora_strength=0.0)
            fp_unconn_2 = H3C_ClipLoraRouter.fingerprint_inputs(seam_lora_strength=0.0)
            self.assertFalse(self.disk_cache._is_nan(fp_unconn_1))
            self.assertEqual(fp_unconn_1, fp_unconn_2)
            self.assertIsInstance(self.disk_cache._literal(fp_unconn_1), str)

            # 2. Chained statically resolvable lora_stack via hidden dynprompt + unique_id
            static_graph = {
                "1": {
                    "class_type": "CR LoRA Stack",
                    "inputs": {
                        "switch_1": "On",
                        "lora_name_1": "style_a.safetensors",
                        "model_weight_1": 0.8,
                        "clip_weight_1": 0.5,
                    },
                },
                "2": {
                    "class_type": "Lora Stacker (LoraManager)",
                    "inputs": {
                        "lora_stack": ["1", 0],
                        "loras": {
                            "__value__": [
                                {"name": "style_b.safetensors", "active": True, "strength": 0.0, "strength_clip": 0.6}
                            ]
                        },
                    },
                },
                "3": {
                    "class_type": "H3C_ClipLoraRouter",
                    "inputs": {
                        "model": ["m", 0],
                        "segment": ["tl", 3],
                        "lora_stack": ["2", 0],
                        "seam_lora_strength": 0.5,
                    },
                },
            }
            dyn = _FakeDynPrompt(static_graph)
            old_hidden = H3C_ClipLoraRouter.hidden
            try:
                H3C_ClipLoraRouter.hidden = types.SimpleNamespace(dynprompt=dyn, unique_id="3")
                fp_static_1 = H3C_ClipLoraRouter.fingerprint_inputs(lora_stack=None, seam_lora_strength=0.5)
                fp_static_2 = H3C_ClipLoraRouter.fingerprint_inputs(lora_stack=None, seam_lora_strength=0.5)
                self.assertFalse(self.disk_cache._is_nan(fp_static_1))
                self.assertEqual(fp_static_1, fp_static_2)
                self.assertIsInstance(self.disk_cache._literal(fp_static_1), str)

                # Overwriting a LoRA in the chained stack invalidates the fingerprint
                _touch_with_delta(lora_a, b"lora-a-v2-retrained" * 16)
                fp_lora_a_v2 = H3C_ClipLoraRouter.fingerprint_inputs(lora_stack=None, seam_lora_strength=0.5)
                self.assertNotEqual(fp_lora_a_v2, fp_static_1)

                # Overwriting a CLIP-only LoRA in the stack also invalidates the fingerprint
                _touch_with_delta(lora_b, b"lora-b-v2-retrained" * 16)
                fp_lora_b_v2 = H3C_ClipLoraRouter.fingerprint_inputs(lora_stack=None, seam_lora_strength=0.5)
                self.assertNotEqual(fp_lora_b_v2, fp_lora_a_v2)

                # Overwriting the bundled seam LoRA invalidates the fingerprint when active
                _touch_with_delta(str(seam_file), b"seam-router-v2-retrained" * 16)
                fp_seam_v2 = H3C_ClipLoraRouter.fingerprint_inputs(lora_stack=None, seam_lora_strength=0.5)
                self.assertNotEqual(fp_seam_v2, fp_lora_b_v2)

                # 3. Opaque / unresolvable linked lora_stack -> NaN
                opaque_graph = {
                    "10": {"class_type": "DynamicScriptStackNode", "inputs": {"expr": "compute()"}},
                    "11": {
                        "class_type": "H3C_ClipLoraRouter",
                        "inputs": {"model": ["m", 0], "segment": ["tl", 3], "lora_stack": ["10", 0]},
                    },
                }
                H3C_ClipLoraRouter.hidden = types.SimpleNamespace(dynprompt=_FakeDynPrompt(opaque_graph), unique_id="11")
                self.assertTrue(math.isnan(H3C_ClipLoraRouter.fingerprint_inputs(lora_stack=None, seam_lora_strength=0.0)))

                # 4. Linked lora_name inside stacker -> cannot resolve statically -> NaN
                linked_name_graph = {
                    "20": {"class_type": "StringLiteral", "inputs": {"text": "style_a.safetensors"}},
                    "21": {
                        "class_type": "CR LoRA Stack",
                        "inputs": {"lora_name_1": ["20", 0], "model_weight_1": 1.0},
                    },
                    "22": {
                        "class_type": "H3C_ClipLoraRouter",
                        "inputs": {"model": ["m", 0], "segment": ["tl", 3], "lora_stack": ["21", 0]},
                    },
                }
                H3C_ClipLoraRouter.hidden = types.SimpleNamespace(
                    dynprompt=_FakeDynPrompt(linked_name_graph), unique_id="22"
                )
                self.assertTrue(math.isnan(H3C_ClipLoraRouter.fingerprint_inputs(lora_stack=None, seam_lora_strength=0.0)))

                # 5. Linked lora_stack=None without dynprompt -> NaN
                H3C_ClipLoraRouter.hidden = types.SimpleNamespace(dynprompt=None, unique_id=None)
                self.assertTrue(math.isnan(H3C_ClipLoraRouter.fingerprint_inputs(lora_stack=None, seam_lora_strength=0.0)))
            finally:
                H3C_ClipLoraRouter.hidden = old_hidden

    def test_continuity_protection_fingerprint_tracks_seam_adapter_and_stays_stable_when_off(self):
        H3C_ContinuityProtection = self.protection.H3C_ContinuityProtection
        self.assertFalse(getattr(H3C_ContinuityProtection.define_schema(), "not_idempotent", False))

        adapter_file = Path(self.tmp) / "h3_seam_transition_adapter_v1.safetensors"
        adapter_file.write_bytes(b"seam-adapter-v1" * 16)

        with mock.patch.object(self.continuity_resolution, "seam_adapter_path", return_value=adapter_file):
            # Off (default, seam_adapter_strength=0.0, or enabled=False): deterministic off-sentinel
            fp_default = H3C_ContinuityProtection.fingerprint_inputs()
            fp_zero = H3C_ContinuityProtection.fingerprint_inputs(enabled=True, seam_adapter_strength=0.0)
            fp_disabled = H3C_ContinuityProtection.fingerprint_inputs(enabled=False, seam_adapter_strength=0.8)
            fp_linked_disabled = H3C_ContinuityProtection.fingerprint_inputs(enabled=False, seam_adapter_strength=None)
            fp_enabled_linked_zero = H3C_ContinuityProtection.fingerprint_inputs(enabled=None, seam_adapter_strength=0.0)
            self.assertFalse(self.disk_cache._is_nan(fp_default))
            self.assertEqual(fp_default, fp_zero)
            self.assertEqual(fp_default, fp_disabled)
            self.assertEqual(fp_default, fp_linked_disabled)
            self.assertEqual(fp_default, fp_enabled_linked_zero)
            self.assertIsInstance(self.disk_cache._literal(fp_default), str)

            # Active positive strength or linked strength/enabled: stamps adapter file
            fp_on_1 = H3C_ContinuityProtection.fingerprint_inputs(enabled=True, seam_adapter_strength=0.6)
            fp_on_2 = H3C_ContinuityProtection.fingerprint_inputs(enabled=True, seam_adapter_strength=0.6)
            fp_linked_str = H3C_ContinuityProtection.fingerprint_inputs(enabled=True, seam_adapter_strength=None)
            fp_linked_en = H3C_ContinuityProtection.fingerprint_inputs(enabled=None, seam_adapter_strength=0.6)
            fp_linked_both = H3C_ContinuityProtection.fingerprint_inputs(enabled=None, seam_adapter_strength=None)
            self.assertFalse(self.disk_cache._is_nan(fp_on_1))
            self.assertEqual(fp_on_1, fp_on_2)
            self.assertEqual(fp_on_1, fp_linked_str)
            self.assertEqual(fp_on_1, fp_linked_en)
            self.assertEqual(fp_on_1, fp_linked_both)
            self.assertNotEqual(fp_on_1, fp_default)
            self.assertIsInstance(self.disk_cache._literal(fp_on_1), str)

            # Overwriting adapter file leaves off-sentinels unchanged and invalidates active/linked stamps
            _touch_with_delta(str(adapter_file), b"seam-adapter-v2-retrained" * 16)
            self.assertEqual(
                H3C_ContinuityProtection.fingerprint_inputs(enabled=False, seam_adapter_strength=0.8),
                fp_disabled,
            )
            self.assertEqual(
                H3C_ContinuityProtection.fingerprint_inputs(enabled=True, seam_adapter_strength=0.0),
                fp_zero,
            )
            fp_on_v2 = H3C_ContinuityProtection.fingerprint_inputs(enabled=True, seam_adapter_strength=0.6)
            fp_linked_v2 = H3C_ContinuityProtection.fingerprint_inputs(enabled=None, seam_adapter_strength=None)
            self.assertNotEqual(fp_on_v2, fp_on_1)
            self.assertEqual(fp_linked_v2, fp_on_v2)

            # Invalid / boolean / non-finite inputs fall back to NaN
            self.assertTrue(math.isnan(H3C_ContinuityProtection.fingerprint_inputs(enabled=True, seam_adapter_strength=True)))
            self.assertTrue(math.isnan(H3C_ContinuityProtection.fingerprint_inputs(enabled=True, seam_adapter_strength=float("nan"))))
            self.assertTrue(math.isnan(H3C_ContinuityProtection.fingerprint_inputs(enabled=True, seam_adapter_strength=float("inf"))))
            self.assertTrue(math.isnan(H3C_ContinuityProtection.fingerprint_inputs(enabled=True, seam_adapter_strength="bad")))
            self.assertTrue(math.isnan(H3C_ContinuityProtection.fingerprint_inputs(enabled="bad", seam_adapter_strength=0.5)))

    def test_graph_hasher_ignores_is_changed_on_passthrough_continuity_protection(self):
        H3C_ContinuityProtection = self.protection.H3C_ContinuityProtection
        H3C_ContinuationModel = self.nodes_mod.H3C_ContinuationModel
        H3C_ClipLoraRouter = self.nodes_mod.H3C_ClipLoraRouter
        H3C_SigmasTail = self.nodes_mod.H3C_SigmasTail

        # Verify _ComfyStubContext exposes _ComfyNodeInternal + first_real_override so _has_fingerprint is active.
        self.assertTrue(self.disk_cache._has_fingerprint(H3C_ContinuityProtection))
        self.assertTrue(self.disk_cache._has_fingerprint(H3C_ContinuationModel))
        self.assertTrue(self.disk_cache._has_fingerprint(H3C_ClipLoraRouter))
        self.assertFalse(self.disk_cache._has_fingerprint(H3C_SigmasTail))

        # Sanity-check: a fingerprinted io.ComfyNode without skip_is_changed still raises Uncacheable on missing/NaN is_changed.
        class _GenericFingerprinted(self.disk_cache.io.ComfyNode):
            @classmethod
            def fingerprint_inputs(cls, **kwargs):
                return "fp"

        self.assertTrue(self.disk_cache._has_fingerprint(_GenericFingerprinted))

        class _DynPrompt:
            def __init__(self, nodes_map):
                self._nodes = nodes_map

            def has_node(self, node_id):
                return node_id in self._nodes

            def get_node(self, node_id):
                return self._nodes[node_id]

        with mock.patch.object(
            self.disk_cache,
            "node_class",
            side_effect=lambda name: _GenericFingerprinted if name == "GenericFingerprinted" else None,
        ):
            for bad_node in (
                {"class_type": "GenericFingerprinted", "inputs": {}},
                {"class_type": "GenericFingerprinted", "inputs": {}, "is_changed": float("nan")},
            ):
                with self.assertRaises(self.disk_cache.Uncacheable):
                    self.disk_cache.GraphHasher(_DynPrompt({"g": bad_node}), {}, lambda _nid: None).node("g")

        def _make_graph(*, enabled=True, seam_adapter_strength=0.0, is_changed="OMIT"):
            protect_node = {
                "class_type": "H3C_ContinuityProtection",
                "inputs": {
                    "model": ["model", 0],
                    "latent": ["tl", 1],
                    "segment": ["tl", 3],
                    "enabled": enabled,
                    "strength": 0.70,
                    "mode": "full",
                    "feature_guard": 0.0,
                    "tail_noise_aug": 0.0,
                    "seam_adapter_strength": seam_adapter_strength,
                },
            }
            if is_changed != "OMIT":
                protect_node["is_changed"] = is_changed
            return _DynPrompt({
                "model": {"class_type": "TestModel", "inputs": {}},
                "tl": {"class_type": "TestTimeline", "inputs": {}},
                "protect": protect_node,
            })

        fresh_segment = types.SimpleNamespace(carried_video=None, context_frames=0, timeline={}, protection_source=None)
        bridge_segment = types.SimpleNamespace(carried_video="carried", context_frames=4, timeline={"bridge": "b"}, protection_source=None)

        def _hash_protect(dynprompt, segment):
            def _outputs(nid):
                if nid == "tl":
                    return (None, None, None, [segment])
                return None

            hasher = self.disk_cache.GraphHasher(dynprompt, {("tl", 1): "key0"}, _outputs)
            return hasher.node("protect")

        with mock.patch.object(
            self.disk_cache,
            "node_class",
            side_effect=lambda name: H3C_ContinuityProtection if name == "H3C_ContinuityProtection" else None,
        ):
            # 1. Fresh passthrough: varying seam_adapter_strength and is_changed (or omitting is_changed) hashes identically.
            h_fresh_off = _hash_protect(_make_graph(enabled=True, seam_adapter_strength=0.0, is_changed=("seam_adapter", "off")), fresh_segment)
            h_fresh_on = _hash_protect(_make_graph(enabled=True, seam_adapter_strength=0.5, is_changed=("seam_adapter", "f.safetensors", "abc123")), fresh_segment)
            h_fresh_missing = _hash_protect(_make_graph(enabled=True, seam_adapter_strength=0.5, is_changed="OMIT"), fresh_segment)
            self.assertEqual(h_fresh_off, h_fresh_on)
            self.assertEqual(h_fresh_off, h_fresh_missing)

            # 2. Disabled passthrough: ignores is_changed (even if missing or NaN).
            h_disabled_off = _hash_protect(_make_graph(enabled=False, seam_adapter_strength=0.0, is_changed=("seam_adapter", "off")), bridge_segment)
            h_disabled_nan = _hash_protect(_make_graph(enabled=False, seam_adapter_strength=0.8, is_changed=float("nan")), bridge_segment)
            h_disabled_missing = _hash_protect(_make_graph(enabled=False, seam_adapter_strength=0.8, is_changed="OMIT"), bridge_segment)
            self.assertEqual(h_disabled_off, h_disabled_nan)
            self.assertEqual(h_disabled_off, h_disabled_missing)

            # 3. Bridge passthrough: ignores is_changed.
            h_bridge_a = _hash_protect(_make_graph(enabled=True, seam_adapter_strength=0.0, is_changed=("seam_adapter", "off")), bridge_segment)
            h_bridge_b = _hash_protect(_make_graph(enabled=True, seam_adapter_strength=0.7, is_changed=("seam_adapter", "f.safetensors", "def456")), bridge_segment)
            self.assertEqual(h_bridge_a, h_bridge_b)

    def test_graph_hasher_skips_raw_is_changed_on_continuation_model(self):
        H3C_ContinuationModel = self.nodes_mod.H3C_ContinuationModel
        self.assertTrue(self.disk_cache._has_fingerprint(H3C_ContinuationModel))

        lora_file = Path(self.tmp) / "h3_seam_continuity_lora_v1.safetensors"
        lora_file.write_bytes(b"seam-lora-v1" * 16)

        class _DynPrompt:
            def __init__(self, nodes_map):
                self._nodes = nodes_map

            def has_node(self, node_id):
                return node_id in self._nodes

            def get_node(self, node_id):
                return self._nodes[node_id]

        def _make_graph(*, seam_lora_strength=0.0, is_changed="OMIT"):
            cont_node = {
                "class_type": "H3C_ContinuationModel",
                "inputs": {
                    "model": ["base", 0],
                    "continuation_model": ["cont", 0],
                    "segment": ["tl", 3],
                    "seam_lora_strength": seam_lora_strength,
                    "seam_lora_scoped": False,
                },
            }
            if is_changed != "OMIT":
                cont_node["is_changed"] = is_changed
            return _DynPrompt({
                "base": {"class_type": "TestModel", "inputs": {"tag": "base"}},
                "cont": {"class_type": "TestModel", "inputs": {"tag": "cont"}},
                "tl": {"class_type": "TestTimeline", "inputs": {}},
                "cm": cont_node,
            })

        fresh_segment = types.SimpleNamespace(carried_video=None)
        cont_segment = types.SimpleNamespace(carried_video="carried")

        def _hash_cm(dynprompt, segment):
            def _outputs(nid):
                if nid == "tl":
                    return (None, None, None, [segment])
                return None

            hasher = self.disk_cache.GraphHasher(dynprompt, {("tl", 1): "key0"}, _outputs)
            return hasher.node("cm")

        with (
            mock.patch.object(
                self.disk_cache,
                "node_class",
                side_effect=lambda name: H3C_ContinuationModel if name == "H3C_ContinuationModel" else None,
            ),
            mock.patch.object(self.continuity_resolution, "seam_lora_path", return_value=lora_file),
        ):
            # Fresh clips: identical hash across seam_lora_strength, different is_changed, missing is_changed, and NaN.
            h_fresh_off = _hash_cm(_make_graph(seam_lora_strength=0.0, is_changed=("seam_lora", "off")), fresh_segment)
            h_fresh_on = _hash_cm(_make_graph(seam_lora_strength=0.75, is_changed=("seam_lora", "f.safetensors", "abc")), fresh_segment)
            h_fresh_missing = _hash_cm(_make_graph(seam_lora_strength=0.75, is_changed="OMIT"), fresh_segment)
            h_fresh_nan = _hash_cm(_make_graph(seam_lora_strength=0.75, is_changed=float("nan")), fresh_segment)
            self.assertEqual(h_fresh_off, h_fresh_on)
            self.assertEqual(h_fresh_off, h_fresh_missing)
            self.assertEqual(h_fresh_off, h_fresh_nan)

            # Continuing clips: distinct hashes when seam_lora_strength > 0 changes or bundled seam LoRA bytes change.
            h_cont_off = _hash_cm(_make_graph(seam_lora_strength=0.0, is_changed=float("nan")), cont_segment)
            h_cont_a = _hash_cm(_make_graph(seam_lora_strength=0.5, is_changed="OMIT"), cont_segment)
            h_cont_b = _hash_cm(_make_graph(seam_lora_strength=0.9, is_changed="OMIT"), cont_segment)
            self.assertNotEqual(h_cont_off, h_cont_a)
            self.assertNotEqual(h_cont_a, h_cont_b)

            _touch_with_delta(str(lora_file), b"seam-lora-v2-retrained" * 16)
            h_cont_a_v2 = _hash_cm(_make_graph(seam_lora_strength=0.5, is_changed="OMIT"), cont_segment)
            self.assertNotEqual(h_cont_a, h_cont_a_v2)

            # Fresh clip hash remains invariant even after the unused bundled seam LoRA file changes on disk.
            h_fresh_after_edit = _hash_cm(_make_graph(seam_lora_strength=0.75, is_changed=float("nan")), fresh_segment)
            self.assertEqual(h_fresh_off, h_fresh_after_edit)

            # Invalid literal seam_lora_strength on continuing clips raises Uncacheable (matches resolve_sigmas_tail).
            for bad_strength in (True, False, float("nan"), float("inf"), "bad"):
                with self.assertRaises(self.disk_cache.Uncacheable):
                    _hash_cm(_make_graph(seam_lora_strength=bad_strength, is_changed="OMIT"), cont_segment)
                # Fresh clips ignore seam_lora_strength and remain invariant.
                self.assertEqual(
                    h_fresh_off,
                    _hash_cm(_make_graph(seam_lora_strength=bad_strength, is_changed="OMIT"), fresh_segment),
                )

    def test_graph_hasher_skips_raw_is_changed_on_clip_lora_router_and_hashes_lora_stacks(self):
        H3C_ClipLoraRouter = self.nodes_mod.H3C_ClipLoraRouter
        self.assertTrue(self.disk_cache._has_fingerprint(H3C_ClipLoraRouter))

        seam_file = Path(self.tmp) / "h3_seam_continuity_lora_v1.safetensors"
        seam_file.write_bytes(b"seam-lora-v1" * 16)
        loras_dir = Path(self.tmp) / "loras"
        loras_dir.mkdir(parents=True, exist_ok=True)
        custom_lora = loras_dir / "custom_style.safetensors"
        custom_lora.write_bytes(b"custom-lora-v1" * 16)
        clip_only_lora = loras_dir / "clip_only.safetensors"
        clip_only_lora.write_bytes(b"clip-only-v1" * 16)

        def _fake_get_full_path(folder, filename):
            if folder == "loras":
                candidate = loras_dir / filename
                if candidate.is_file():
                    return str(candidate)
            return None

        class _DynPrompt:
            def __init__(self, nodes_map):
                self._nodes = nodes_map

            def has_node(self, node_id):
                return node_id in self._nodes

            def get_node(self, node_id):
                return self._nodes[node_id]

        def _make_graph(
            *,
            seam_lora_strength=0.0,
            is_changed="OMIT",
            lora_stack=None,
            stack_node_tag="stack-a",
            stack_is_key_ancestor=False,
            clip_linked=True,
        ):
            router_inputs = {
                "model": ["base", 0],
                "continuation_model": ["cont", 0],
                "segment": ["tl", 3],
                "seam_lora_strength": seam_lora_strength,
                "seam_lora_scoped": False,
            }
            if clip_linked:
                router_inputs["clip"] = ["clip_node", 0]
            if lora_stack is not None:
                router_inputs["lora_stack"] = lora_stack
            router_node = {
                "class_type": "H3C_ClipLoraRouter",
                "inputs": router_inputs,
            }
            if is_changed != "OMIT":
                router_node["is_changed"] = is_changed

            tl_inputs = {}
            if stack_is_key_ancestor:
                tl_inputs["aux_stack"] = ["custom_stack", 0]

            return _DynPrompt({
                "base": {"class_type": "TestModel", "inputs": {"tag": "base"}},
                "cont": {"class_type": "TestModel", "inputs": {"tag": "cont"}},
                "clip_node": {"class_type": "TestClip", "inputs": {"tag": "clip"}},
                "custom_stack": {"class_type": "CustomDynamicLoraStack", "inputs": {"tag": stack_node_tag}},
                "tl": {"class_type": "TestTimeline", "inputs": tl_inputs},
                "router": router_node,
            })

        fresh_segment = types.SimpleNamespace(carried_video=None, lora_overrides=[])
        cont_segment = types.SimpleNamespace(carried_video="carried", lora_overrides=[])

        def _hash_router(dynprompt, segment, *, stack_output=None):
            def _outputs(nid):
                if nid == "tl":
                    return (None, None, None, [segment])
                if nid == "custom_stack" and stack_output is not None:
                    return (stack_output,)
                return None

            hasher = self.disk_cache.GraphHasher(dynprompt, {("tl", 1): "key0"}, _outputs)
            return hasher.node("router")

        with (
            mock.patch.object(
                self.disk_cache,
                "node_class",
                side_effect=lambda name: H3C_ClipLoraRouter if name == "H3C_ClipLoraRouter" else None,
            ),
            mock.patch.object(self.continuity_resolution, "seam_lora_path", return_value=seam_file),
            mock.patch.object(self.disk_cache.folder_paths, "get_full_path", side_effect=_fake_get_full_path, create=True),
        ):
            # 1. Fresh clips: identical hash across seam_lora_strength, different is_changed, missing is_changed, and NaN.
            h_fresh_off = _hash_router(_make_graph(seam_lora_strength=0.0, is_changed=(("seam_lora", "off"), ())), fresh_segment)
            h_fresh_on = _hash_router(_make_graph(seam_lora_strength=0.8, is_changed=(("seam_lora", "f", "123"), ())), fresh_segment)
            h_fresh_missing = _hash_router(_make_graph(seam_lora_strength=0.8, is_changed="OMIT"), fresh_segment)
            h_fresh_nan = _hash_router(_make_graph(seam_lora_strength=0.8, is_changed=float("nan")), fresh_segment)
            self.assertEqual(h_fresh_off, h_fresh_on)
            self.assertEqual(h_fresh_off, h_fresh_missing)
            self.assertEqual(h_fresh_off, h_fresh_nan)

            # 2. Continuing clips: distinct hashes when seam_lora_strength > 0 changes or bundled seam LoRA file changes.
            h_cont_off = _hash_router(_make_graph(seam_lora_strength=0.0, is_changed=float("nan")), cont_segment)
            h_cont_a = _hash_router(_make_graph(seam_lora_strength=0.4, is_changed="OMIT"), cont_segment)
            h_cont_b = _hash_router(_make_graph(seam_lora_strength=0.9, is_changed="OMIT"), cont_segment)
            self.assertNotEqual(h_cont_off, h_cont_a)
            self.assertNotEqual(h_cont_a, h_cont_b)

            _touch_with_delta(str(seam_file), b"seam-lora-v2-retrained" * 16)
            h_cont_a_v2 = _hash_router(_make_graph(seam_lora_strength=0.4, is_changed="OMIT"), cont_segment)
            self.assertNotEqual(h_cont_a, h_cont_a_v2)
            self.assertEqual(
                h_fresh_off,
                _hash_router(_make_graph(seam_lora_strength=0.8, is_changed=float("nan")), fresh_segment),
            )

            # 3. Unevaluated opaque/dynamic lora_stack node (not in self.ran) fails closed with Uncacheable
            #    so users must connect dynamic stacks as a cache key instead of risking silent stale hits.
            with self.assertRaises(self.disk_cache.Uncacheable):
                _hash_router(
                    _make_graph(lora_stack=["custom_stack", 0], stack_node_tag="stack-a", is_changed=float("nan")),
                    fresh_segment,
                )

            # 4. Already-evaluated lora_stack link in self.ran (with NaN router is_changed) hashes cleanly and
            #    invalidates when the referenced LoRA .safetensors file is modified in-place on disk.
            evaluated_stack = [[("custom_style.safetensors", 0.75, 0.25)]]
            h_ran_v1 = _hash_router(
                _make_graph(
                    lora_stack=["custom_stack", 0],
                    stack_is_key_ancestor=True,
                    is_changed=float("nan"),
                ),
                fresh_segment,
                stack_output=evaluated_stack,
            )
            _touch_with_delta(str(custom_lora), b"custom-lora-v2-retrained" * 16)
            h_ran_v2 = _hash_router(
                _make_graph(
                    lora_stack=["custom_stack", 0],
                    stack_is_key_ancestor=True,
                    is_changed=float("nan"),
                ),
                fresh_segment,
                stack_output=evaluated_stack,
            )
            self.assertNotEqual(h_ran_v1, h_ran_v2)

            # 5. Literal lora_stack (including clip-only strength when clip is linked) invalidates on file edit.
            literal_stack = [("clip_only.safetensors", 0.0, 0.6)]
            h_lit_v1 = _hash_router(
                _make_graph(lora_stack=literal_stack, clip_linked=True, is_changed=float("nan")),
                fresh_segment,
            )
            _touch_with_delta(str(clip_only_lora), b"clip-only-v2-retrained" * 16)
            h_lit_v2 = _hash_router(
                _make_graph(lora_stack=literal_stack, clip_linked=True, is_changed=float("nan")),
                fresh_segment,
            )
            self.assertNotEqual(h_lit_v1, h_lit_v2)

            # 6. Unevaluated CLIP-only list/dict stacker (not in self.ran, clip linked) statically resolves
            #    clip-only LoRAs and invalidates when the .safetensors file changes in-place on disk.
            clip_only_stack_graph = _DynPrompt({
                "base": {"class_type": "TestModel", "inputs": {"tag": "base"}},
                "cont": {"class_type": "TestModel", "inputs": {"tag": "cont"}},
                "clip_node": {"class_type": "TestClip", "inputs": {"tag": "clip"}},
                "dict_stack": {
                    "class_type": "PowerLoraLoader",
                    "inputs": {
                        "lora_1": {
                            "name": "clip_only.safetensors",
                            "active": True,
                            "strength": 0.0,
                            "strength_clip": 0.6,
                        }
                    },
                },
                "tl": {"class_type": "TestTimeline", "inputs": {}},
                "router": {
                    "class_type": "H3C_ClipLoraRouter",
                    "inputs": {
                        "model": ["base", 0],
                        "continuation_model": ["cont", 0],
                        "clip": ["clip_node", 0],
                        "segment": ["tl", 3],
                        "lora_stack": ["dict_stack", 0],
                        "seam_lora_strength": 0.0,
                        "seam_lora_scoped": False,
                    },
                    "is_changed": float("nan"),
                },
            })
            h_clip_stack_v1 = _hash_router(clip_only_stack_graph, fresh_segment)
            _touch_with_delta(str(clip_only_lora), b"clip-only-v3-retrained" * 16)
            h_clip_stack_v2 = _hash_router(clip_only_stack_graph, fresh_segment)
            self.assertNotEqual(h_clip_stack_v1, h_clip_stack_v2)

            # 7. Unevaluated stacker with a linked LoRA filename (StringLiteral -> CR LoRA Stack.lora_name_1)
            #    cannot be statically fingerprinted and fails closed with Uncacheable.
            linked_name_stack_graph = _DynPrompt({
                "base": {"class_type": "TestModel", "inputs": {"tag": "base"}},
                "clip_node": {"class_type": "TestClip", "inputs": {"tag": "clip"}},
                "str_lit": {"class_type": "StringLiteral", "inputs": {"text": "custom_style.safetensors"}},
                "cr_stack": {
                    "class_type": "CR LoRA Stack",
                    "inputs": {
                        "switch_1": "On",
                        "lora_name_1": ["str_lit", 0],
                        "model_weight_1": 0.8,
                        "clip_weight_1": 0.5,
                    },
                },
                "tl": {"class_type": "TestTimeline", "inputs": {}},
                "router": {
                    "class_type": "H3C_ClipLoraRouter",
                    "inputs": {
                        "model": ["base", 0],
                        "clip": ["clip_node", 0],
                        "segment": ["tl", 3],
                        "lora_stack": ["cr_stack", 0],
                    },
                    "is_changed": float("nan"),
                },
            })
            with self.assertRaises(self.disk_cache.Uncacheable):
                _hash_router(linked_name_stack_graph, fresh_segment)

            # 8. When lora_stack is connected as a cache key (src_id in self.ran) but self.outputs(src_id) is None
            #    (e.g. execution_list=None or evicted from output_cache), describe_key / GraphHasher inspects
            #    key_values so in-place .safetensors edits still invalidate the disk cache.
            key_stack_graph = _DynPrompt({
                "base": {"class_type": "TestModel", "inputs": {"tag": "base"}},
                "clip_node": {"class_type": "TestClip", "inputs": {"tag": "clip"}},
                "custom_stack": {"class_type": "CustomDynamicLoraStack", "inputs": {"tag": "dyn"}},
                "tl": {"class_type": "TestTimeline", "inputs": {}},
                "router": {
                    "class_type": "H3C_ClipLoraRouter",
                    "inputs": {
                        "model": ["base", 0],
                        "clip": ["clip_node", 0],
                        "segment": ["tl", 3],
                        "lora_stack": ["custom_stack", 0],
                    },
                    "is_changed": float("nan"),
                },
                "cache": {
                    "class_type": "H3C_DiskCache",
                    "inputs": {
                        "result": ["router", 0],
                        "keys.key0": ["tl", 3],
                        "keys.key1": ["custom_stack", 0],
                    },
                },
            })
            # GraphHasher with outputs(custom_stack) == None, reading stack from key_values:
            key_stack_val = [("custom_style.safetensors", 0.75, 0.25)]
            h_key_v1 = self.disk_cache.GraphHasher(
                key_stack_graph,
                {("tl", 3): "key0", ("custom_stack", 0): "key1"},
                lambda nid: (None, None, None, [fresh_segment]) if nid == "tl" else None,
                key_values={"key0": fresh_segment, "key1": key_stack_val},
            ).node("router")
            _touch_with_delta(str(custom_lora), b"custom-lora-v3-retrained" * 16)
            h_key_v2 = self.disk_cache.GraphHasher(
                key_stack_graph,
                {("tl", 3): "key0", ("custom_stack", 0): "key1"},
                lambda nid: (None, None, None, [fresh_segment]) if nid == "tl" else None,
                key_values={"key0": fresh_segment, "key1": key_stack_val},
            ).node("router")
            self.assertNotEqual(h_key_v1, h_key_v2)

            # Full describe_key end-to-end with execution_list=None (where _run_outputs returns None for custom_stack
            # while tl segment is supplied via execution_list or output_cache):
            class _FakeOutputCache:
                def get_local(self, nid):
                    if nid == "tl":
                        return types.SimpleNamespace(outputs=(None, None, None, [fresh_segment]))
                    return None

            fake_exec_list = types.SimpleNamespace(output_cache=_FakeOutputCache(), execution_cache={})
            dk_v1, _ = self.disk_cache.describe_key(
                key_stack_graph,
                "cache",
                "first_pass",
                {"key0": "seg-token", "key1": key_stack_val},
                execution_list=fake_exec_list,
            )
            _touch_with_delta(str(custom_lora), b"custom-lora-v4-retrained" * 16)
            dk_v2, _ = self.disk_cache.describe_key(
                key_stack_graph,
                "cache",
                "first_pass",
                {"key0": "seg-token", "key1": key_stack_val},
                execution_list=fake_exec_list,
            )
            self.assertNotEqual(dk_v1, dk_v2)

            # If src_id in self.ran, outputs(src_id) is None, and key_values lacks it:
            # opaque stacker fails closed with Uncacheable.
            with self.assertRaises(self.disk_cache.Uncacheable):
                self.disk_cache.GraphHasher(
                    key_stack_graph,
                    {("tl", 3): "key0", ("custom_stack", 0): "key1"},
                    lambda nid: (None, None, None, [fresh_segment]) if nid == "tl" else None,
                    key_values={},
                ).node("router")

            # 9. Invalid literal seam_lora_strength on continuing clips raises Uncacheable (fresh clips ignore it).
            for bad_strength in (True, False, float("nan"), float("inf"), "bad"):
                with self.assertRaises(self.disk_cache.Uncacheable):
                    _hash_router(_make_graph(seam_lora_strength=bad_strength, is_changed="OMIT"), cont_segment)
                self.assertEqual(
                    h_fresh_off,
                    _hash_router(_make_graph(seam_lora_strength=bad_strength, is_changed="OMIT"), fresh_segment),
                )

    def test_context_av_decode_fingerprint_tracks_vae_calibrator_and_stays_stable_when_off(self):
        H3C_ContextAVDecode = self.continuous_decode.H3C_ContextAVDecode
        self.assertFalse(getattr(H3C_ContextAVDecode.define_schema(), "not_idempotent", False))

        cal_file = Path(self.tmp) / "h3_vae_roundtrip_calibrator_v1.safetensors"
        cal_file.write_bytes(b"vae-calibrator-v1" * 16)

        with mock.patch.object(self.continuity_resolution, "vae_calibrator_path", return_value=cal_file):
            # Off (default or 0.0): deterministic off-sentinel, invariant to calibrator file edits
            fp_default = H3C_ContextAVDecode.fingerprint_inputs()
            fp_zero = H3C_ContextAVDecode.fingerprint_inputs(vae_calibrator_strength=0.0)
            self.assertFalse(self.disk_cache._is_nan(fp_default))
            self.assertEqual(fp_default, fp_zero)
            self.assertIsInstance(self.disk_cache._literal(fp_default), str)

            # Positive or linked strength: deterministic and invalidates when calibrator file changes
            fp_on_1 = H3C_ContextAVDecode.fingerprint_inputs(vae_calibrator_strength=0.5)
            fp_on_2 = H3C_ContextAVDecode.fingerprint_inputs(vae_calibrator_strength=0.5)
            fp_linked_1 = H3C_ContextAVDecode.fingerprint_inputs(vae_calibrator_strength=None)
            self.assertFalse(self.disk_cache._is_nan(fp_on_1))
            self.assertEqual(fp_on_1, fp_on_2)
            self.assertEqual(fp_on_1, fp_linked_1)
            self.assertNotEqual(fp_on_1, fp_zero)
            self.assertIsInstance(self.disk_cache._literal(fp_on_1), str)

            _touch_with_delta(str(cal_file), b"vae-calibrator-v2-retrained" * 16)
            self.assertEqual(H3C_ContextAVDecode.fingerprint_inputs(vae_calibrator_strength=0.0), fp_zero)
            fp_on_v2 = H3C_ContextAVDecode.fingerprint_inputs(vae_calibrator_strength=0.5)
            fp_linked_v2 = H3C_ContextAVDecode.fingerprint_inputs(vae_calibrator_strength=None)
            self.assertNotEqual(fp_on_v2, fp_on_1)
            self.assertEqual(fp_linked_v2, fp_on_v2)

            # Invalid / boolean / non-finite inputs fall back to NaN
            self.assertTrue(math.isnan(H3C_ContextAVDecode.fingerprint_inputs(vae_calibrator_strength=True)))
            self.assertTrue(math.isnan(H3C_ContextAVDecode.fingerprint_inputs(vae_calibrator_strength=float("nan"))))
            self.assertTrue(math.isnan(H3C_ContextAVDecode.fingerprint_inputs(vae_calibrator_strength=float("inf"))))
            self.assertTrue(math.isnan(H3C_ContextAVDecode.fingerprint_inputs(vae_calibrator_strength="bad")))

    def test_learned_continuity_weight_loaders_stat_keyed_cache_and_invalidation(self):
        lc = self.learned_continuity
        lc.clear_weight_caches()
        self.addCleanup(lc.clear_weight_caches)

        weights_dir = Path(self.tmp) / "weights"
        weights_dir.mkdir(parents=True, exist_ok=True)
        cal_file = weights_dir / lc.VAE_CALIBRATOR_FILENAME
        adapter_file = weights_dir / lc.SEAM_ADAPTER_FILENAME
        lora_file = weights_dir / lc.SEAM_LORA_FILENAME
        cal_file.write_bytes(b"cal-v1")
        adapter_file.write_bytes(b"adapter-v1")
        lora_file.write_bytes(b"lora-v1")

        class _FakeTensor:
            def __init__(self, payload: bytes):
                self.payload = payload
                self.shape = (4,)

            def detach(self):
                return self

            def float(self):
                return self

            def cpu(self):
                return self

            def contiguous(self):
                return self

        class _FakeProjector:
            def __init__(self, hidden_dim=48):
                self.hidden_dim = hidden_dim
                self.sd = None

            def load_state_dict(self, sd, strict=True):
                self.sd = sd

            def state_dict(self):
                return {"w": _FakeTensor(b"saved-proj")}

            def refresh_pinv(self):
                pass

            def eval(self):
                return self

        class _FakeCalibrator:
            def __init__(self, hidden_channels=64):
                self.hidden_channels = hidden_channels
                self.sd = None

            def load_state_dict(self, sd, strict=True):
                self.sd = sd

            def state_dict(self):
                return {"w": _FakeTensor(b"saved-cal")}

            def eval(self):
                return self

        class _FakeAdapter:
            def __init__(self, window_tokens=6, rank_channels=32):
                self.window_tokens = window_tokens
                self.rank_channels = rank_channels
                self.sd = None

            def load_state_dict(self, sd, strict=True):
                self.sd = sd

            def state_dict(self):
                return {"w": _FakeTensor(b"saved-adapter")}

            def eval(self):
                return self

        load_calls: list[str] = []

        def _fake_load_file(path_str: str, device="cpu"):
            load_calls.append(path_str)
            raw = Path(path_str).read_bytes()
            if path_str.endswith(lc.VAE_CALIBRATOR_FILENAME):
                return {"photometric.w": _FakeTensor(raw), "calibrator.w": _FakeTensor(raw)}
            if path_str.endswith(lc.SEAM_ADAPTER_FILENAME):
                return {"seam_adapter.w": _FakeTensor(raw)}
            return {"lora.w": _FakeTensor(raw)}

        def _fake_save_file(tensors, path_str: str, metadata=None):
            _touch_with_delta(path_str, b"saved-payload-" + str(len(tensors)).encode())

        def _resolve(kind: str, fallback: str):
            return weights_dir / fallback, None

        with (
            mock.patch.object(lc, "WEIGHTS_DIR", weights_dir),
            mock.patch.object(lc, "_resolve_manifest_weight_entry", side_effect=_resolve),
            mock.patch.object(lc, "load_file", side_effect=_fake_load_file),
            mock.patch.object(lc, "save_file", side_effect=_fake_save_file),
            mock.patch.object(lc, "PhasePhotometricProjector", _FakeProjector),
            mock.patch.object(lc, "H3LatentRoundtripCalibrator", _FakeCalibrator),
            mock.patch.object(lc, "H3SeamTransitionAdapter", _FakeAdapter),
        ):
            # 1. VAE calibrator: cache hit when unchanged, reload on in-place overwrite, uncached for explicit path
            pair_1 = lc.load_vae_roundtrip_calibrator()
            pair_1_cached = lc.load_vae_roundtrip_calibrator()
            self.assertIs(pair_1[0], pair_1_cached[0])
            self.assertIs(pair_1[1], pair_1_cached[1])
            self.assertEqual(pair_1[1].sd["w"].payload, b"cal-v1")
            self.assertEqual(len(load_calls), 1)

            _touch_with_delta(str(cal_file), b"cal-v2-retrained")
            pair_2 = lc.load_vae_roundtrip_calibrator()
            self.assertIsNot(pair_2[0], pair_1[0])
            self.assertIsNot(pair_2[1], pair_1[1])
            self.assertEqual(pair_2[1].sd["w"].payload, b"cal-v2-retrained")
            self.assertEqual(len(load_calls), 2)

            # Explicit path matching default file hits the stat-keyed cache
            pair_explicit = lc.load_vae_roundtrip_calibrator(path=cal_file)
            self.assertIs(pair_explicit[0], pair_2[0])
            self.assertIs(pair_explicit[1], pair_2[1])
            self.assertEqual(len(load_calls), 2)

            # use_cache=False bypasses cache reads and writes without replacing the cached entry
            pair_uncached = lc.load_vae_roundtrip_calibrator(path=cal_file, use_cache=False)
            self.assertIsNot(pair_uncached[1], pair_2[1])
            self.assertEqual(len(load_calls), 3)
            self.assertIs(lc.load_vae_roundtrip_calibrator(path=cal_file)[1], pair_2[1])
            self.assertEqual(len(load_calls), 3)

            # save_vae_calibrator_bundle invalidates cached calibrator slot
            lc.save_vae_calibrator_bundle(_FakeProjector(), _FakeCalibrator())
            self.assertIsNone(lc._CACHED_CALIBRATOR_PAIR)
            self.assertEqual(len(lc._CALIBRATOR_CACHE), 0)
            pair_3 = lc.load_vae_roundtrip_calibrator()
            self.assertIsNot(pair_3[1], pair_2[1])
            self.assertEqual(len(load_calls), 4)

            # 2. Seam transition adapter: cache hit, reload on overwrite, save invalidation
            adapter_1 = lc.load_seam_transition_adapter()
            self.assertIs(adapter_1, lc.load_seam_transition_adapter())
            self.assertEqual(adapter_1.sd["w"].payload, b"adapter-v1")
            self.assertEqual(len(load_calls), 5)

            _touch_with_delta(str(adapter_file), b"adapter-v2-retrained")
            adapter_2 = lc.load_seam_transition_adapter()
            self.assertIsNot(adapter_2, adapter_1)
            self.assertEqual(adapter_2.sd["w"].payload, b"adapter-v2-retrained")
            self.assertEqual(len(load_calls), 6)

            lc.save_seam_transition_adapter(_FakeAdapter())
            self.assertIsNone(lc._CACHED_SEAM_ADAPTER)
            self.assertEqual(len(lc._SEAM_ADAPTER_CACHE), 0)
            adapter_3 = lc.load_seam_transition_adapter()
            self.assertIsNot(adapter_3, adapter_2)
            self.assertEqual(len(load_calls), 7)

            # 3. Seam continuity LoRA tensors: cache hit, reload on overwrite, clear_weight_caches()
            lora_1 = lc.load_seam_continuity_lora_tensors()
            self.assertIs(lora_1, lc.load_seam_continuity_lora_tensors())
            self.assertEqual(lora_1["lora.w"].payload, b"lora-v1")
            self.assertEqual(len(load_calls), 8)

            _touch_with_delta(str(lora_file), b"lora-v2-retrained")
            lora_2 = lc.load_seam_continuity_lora_tensors()
            self.assertIsNot(lora_2, lora_1)
            self.assertEqual(lora_2["lora.w"].payload, b"lora-v2-retrained")
            self.assertEqual(len(load_calls), 9)

            # Same-size atomic os.replace preserving st_mtime_ns still invalidates via st_ino / st_ctime_ns
            orig_st = os.stat(lora_file)
            replacement_tmp = weights_dir / "lora_replacement.tmp"
            replacement_tmp.write_bytes(b"lora-v3-samesize!")
            self.assertEqual(os.path.getsize(replacement_tmp), orig_st.st_size)
            os.utime(replacement_tmp, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
            os.replace(replacement_tmp, lora_file)
            lora_2b = lc.load_seam_continuity_lora_tensors()
            self.assertIsNot(lora_2b, lora_2)
            self.assertEqual(lora_2b["lora.w"].payload, b"lora-v3-samesize!")
            self.assertEqual(len(load_calls), 10)

            lc.clear_weight_caches()
            lora_3 = lc.load_seam_continuity_lora_tensors()
            self.assertIsNot(lora_3, lora_2b)
            self.assertEqual(len(load_calls), 11)

    def test_learned_continuity_custom_path_lru_cache_replicas_and_wrapper_reuse(self):
        lc = self.learned_continuity
        lc.clear_weight_caches()
        self.addCleanup(lc.clear_weight_caches)

        weights_dir = Path(self.tmp) / "custom_weights"
        weights_dir.mkdir(parents=True, exist_ok=True)
        cal_a = weights_dir / "custom_cal_a.safetensors"
        cal_b = weights_dir / "custom_cal_b.safetensors"
        adapter_a = weights_dir / "custom_adapter_a.safetensors"
        lora_a = weights_dir / "custom_lora_a.safetensors"
        cal_a.write_bytes(b"cal-a-v1")
        cal_b.write_bytes(b"cal-b-v1")
        adapter_a.write_bytes(b"adapter-a-v1")
        lora_a.write_bytes(b"lora-a-v1")

        class _FakeParam:
            def __init__(self, device):
                self.device = device

        class _FakeTensor:
            def __init__(self, payload: bytes):
                self.payload = payload
                self.shape = (4,)

            def detach(self):
                return self

            def float(self):
                return self

            def cpu(self):
                return self

            def contiguous(self):
                return self

        class _FakeModule:
            def __init__(self):
                self.sd = None
                self._device = "cpu"

            def load_state_dict(self, sd, strict=True):
                self.sd = sd

            def state_dict(self):
                return {"w": _FakeTensor(b"saved")}

            def parameters(self):
                return [_FakeParam(self._device)]

            def buffers(self):
                return []

            def to(self, device):
                self._device = device
                return self

            def eval(self):
                return self

        class _FakeProjector(_FakeModule):
            def __init__(self, hidden_dim=48):
                super().__init__()
                self.hidden_dim = hidden_dim

            def refresh_pinv(self):
                pass

        class _FakeCalibrator(_FakeModule):
            def __init__(self, hidden_channels=64):
                super().__init__()
                self.hidden_channels = hidden_channels

        class _FakeAdapter(_FakeModule):
            def __init__(self, window_tokens=6, rank_channels=32):
                super().__init__()
                self.window_tokens = window_tokens
                self.rank_channels = rank_channels

        load_calls: list[str] = []

        def _fake_load_file(path_str: str, device="cpu"):
            load_calls.append(path_str)
            raw = Path(path_str).read_bytes()
            name = Path(path_str).name
            if "cal" in name:
                return {"photometric.w": _FakeTensor(raw), "calibrator.w": _FakeTensor(raw)}
            if "adapter" in name:
                return {"seam_adapter.w": _FakeTensor(raw)}
            return {"lora.w": _FakeTensor(raw)}

        def _fake_save_file(tensors, path_str: str, metadata=None):
            _touch_with_delta(path_str, b"saved-custom-" + str(len(tensors)).encode())

        def _resolve(kind: str, fallback: str):
            return weights_dir / fallback, None

        with (
            mock.patch.object(lc, "WEIGHTS_DIR", weights_dir),
            mock.patch.object(lc, "_resolve_manifest_weight_entry", side_effect=_resolve),
            mock.patch.object(lc, "load_file", side_effect=_fake_load_file),
            mock.patch.object(lc, "save_file", side_effect=_fake_save_file),
            mock.patch.object(lc, "PhasePhotometricProjector", _FakeProjector),
            mock.patch.object(lc, "H3LatentRoundtripCalibrator", _FakeCalibrator),
            mock.patch.object(lc, "H3SeamTransitionAdapter", _FakeAdapter),
        ):
            # 1. Repeated custom-path calls hit LRU cache with 1 disk read each
            p1, c1 = lc.load_vae_roundtrip_calibrator(path=cal_a)
            p1_again, c1_again = lc.load_vae_roundtrip_calibrator(path=cal_a)
            self.assertIs(p1, p1_again)
            self.assertIs(c1, c1_again)
            self.assertEqual(len(load_calls), 1)

            a1 = lc.load_seam_transition_adapter(path=adapter_a)
            self.assertIs(a1, lc.load_seam_transition_adapter(path=adapter_a))
            self.assertEqual(len(load_calls), 2)

            l1 = lc.load_seam_continuity_lora_tensors(path=lora_a)
            self.assertIs(l1, lc.load_seam_continuity_lora_tensors(path=lora_a))
            self.assertEqual(len(load_calls), 3)

            # 2. use_cache=False always reloads and never overwrites cached entries
            _, c1_uncached = lc.load_vae_roundtrip_calibrator(path=cal_a, use_cache=False)
            self.assertIsNot(c1_uncached, c1)
            self.assertIs(lc.load_vae_roundtrip_calibrator(path=cal_a)[1], c1)

            a1_uncached = lc.load_seam_transition_adapter(path=adapter_a, use_cache=False)
            self.assertIsNot(a1_uncached, a1)
            self.assertIs(lc.load_seam_transition_adapter(path=adapter_a), a1)

            l1_uncached = lc.load_seam_continuity_lora_tensors(path=lora_a, use_cache=False)
            self.assertIsNot(l1_uncached, l1)
            self.assertIs(lc.load_seam_continuity_lora_tensors(path=lora_a), l1)
            self.assertEqual(len(load_calls), 6)

            # 3. _module_for_device reuses _DEVICE_REPLICAS without repeated copy.deepcopy
            deepcopy_count = 0
            orig_deepcopy = lc.copy.deepcopy

            def _counting_deepcopy(obj, *args, **kwargs):
                nonlocal deepcopy_count
                deepcopy_count += 1
                return orig_deepcopy(obj, *args, **kwargs)

            with mock.patch.object(lc.copy, "deepcopy", side_effect=_counting_deepcopy):
                cal_rep_1 = lc._module_for_device(c1, "cuda:0")
                cal_rep_2 = lc._module_for_device(lc.load_vae_roundtrip_calibrator(path=cal_a)[1], "cuda:0")
                self.assertIs(cal_rep_1, cal_rep_2)
                self.assertEqual(deepcopy_count, 1)

                adp_rep_1 = lc._module_for_device(a1, "cuda:0")
                adp_rep_2 = lc._module_for_device(lc.load_seam_transition_adapter(path=adapter_a), "cuda:0")
                self.assertIs(adp_rep_1, adp_rep_2)
                self.assertEqual(deepcopy_count, 2)

            # clear_device_caches() flushes GPU replicas but preserves cached custom CPU entries
            lc.clear_device_caches()
            self.assertEqual(len(lc._DEVICE_REPLICAS), 0)
            self.assertIs(lc.load_vae_roundtrip_calibrator(path=cal_a)[1], c1)
            self.assertIs(lc.load_seam_transition_adapter(path=adapter_a), a1)
            self.assertIs(lc.load_seam_continuity_lora_tensors(path=lora_a), l1)
            self.assertEqual(len(load_calls), 6)

            # 4. Atomic same-size mtime-preserving replacement drops stale custom entry and reloads
            orig_st = os.stat(cal_a)
            tmp_replace = weights_dir / "cal_a_replace.tmp"
            tmp_replace.write_bytes(b"cal-a-v2")
            self.assertEqual(os.path.getsize(tmp_replace), orig_st.st_size)
            os.utime(tmp_replace, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
            os.replace(tmp_replace, cal_a)

            _, c1_v2 = lc.load_vae_roundtrip_calibrator(path=cal_a)
            self.assertIsNot(c1_v2, c1)
            self.assertEqual(c1_v2.sd["w"].payload, b"cal-a-v2")
            self.assertEqual(len(lc._CALIBRATOR_CACHE), 1)
            self.assertEqual(len(load_calls), 7)

            # 5. save_vae_calibrator_bundle and save_seam_transition_adapter evict custom paths
            lc.save_vae_calibrator_bundle(_FakeProjector(), _FakeCalibrator(), path=cal_a)
            self.assertEqual(len(lc._CALIBRATOR_CACHE), 0)
            lc.save_seam_transition_adapter(_FakeAdapter(), path=adapter_a)
            self.assertEqual(len(lc._SEAM_ADAPTER_CACHE), 0)

            # 6. wrap_vae_with_calibrator reuses existing wrapper for matching custom path, strength, offset
            raw_vae = object()
            w1 = lc.wrap_vae_with_calibrator(raw_vae, strength=0.75, abs_offset=0, path=cal_a)
            loads_after_w1 = len(load_calls)
            w1_reused = lc.wrap_vae_with_calibrator(w1, strength=0.75, abs_offset=0, path=cal_a)
            self.assertIs(w1_reused, w1)
            self.assertEqual(len(load_calls), loads_after_w1)

            # Different strength or offset unwraps and re-wraps without double-wrapping
            w1_diff_s = lc.wrap_vae_with_calibrator(w1, strength=0.5, abs_offset=0, path=cal_a)
            self.assertIsNot(w1_diff_s, w1)
            self.assertIs(w1_diff_s._vae, raw_vae)
            self.assertEqual(len(load_calls), loads_after_w1)  # calibrator itself is still cached!

            # Different path unwraps and loads cal_b
            w_b = lc.wrap_vae_with_calibrator(w1, strength=0.75, abs_offset=0, path=cal_b)
            self.assertIsNot(w_b, w1)
            self.assertIs(w_b._vae, raw_vae)
            self.assertEqual(w_b.weight_path, cal_b)
            self.assertEqual(len(load_calls), loads_after_w1 + 1)

            # Overwriting cal_b on disk invalidates wrapper reuse and reloads cal_b
            _touch_with_delta(str(cal_b), b"cal-b-v2-updated")
            w_b_v2 = lc.wrap_vae_with_calibrator(w_b, strength=0.75, abs_offset=0, path=cal_b)
            self.assertIsNot(w_b_v2, w_b)
            self.assertIs(w_b_v2._vae, raw_vae)
            self.assertIsNot(w_b_v2._calibrator, w_b._calibrator)
            self.assertEqual(len(load_calls), loads_after_w1 + 2)

            # 6b. Epoch-based invalidation: save_vae_calibrator_bundle and clear_weight_caches()
            # invalidate wrap_vae_with_calibrator even when file_stat_key stays unchanged
            frozen_key = lc._weight_cache_key(cal_a)
            with mock.patch.object(lc.continuity_resolution, "file_stat_key", return_value=frozen_key):
                w_frozen = lc.wrap_vae_with_calibrator(raw_vae, strength=0.75, abs_offset=0, path=cal_a)
                self.assertIs(
                    lc.wrap_vae_with_calibrator(w_frozen, strength=0.75, abs_offset=0, path=cal_a),
                    w_frozen,
                )
                lc.save_vae_calibrator_bundle(_FakeProjector(), _FakeCalibrator(), path=cal_a)
                w_after_save = lc.wrap_vae_with_calibrator(w_frozen, strength=0.75, abs_offset=0, path=cal_a)
                self.assertIsNot(w_after_save, w_frozen)
                self.assertIs(w_after_save._vae, raw_vae)
                self.assertIsNot(w_after_save._calibrator, w_frozen._calibrator)

                lc.clear_weight_caches()
                w_after_clear = lc.wrap_vae_with_calibrator(w_after_save, strength=0.75, abs_offset=0, path=cal_a)
                self.assertIsNot(w_after_clear, w_after_save)
                self.assertIs(w_after_clear._vae, raw_vae)
                self.assertIsNot(w_after_clear._calibrator, w_after_save._calibrator)

            # 6c. Caller-supplied calibrator with weight_path is NOT stamped with on-disk stat key
            # and is NOT falsely reused by wrap_vae_with_calibrator
            custom_cal = _FakeCalibrator()
            w_custom = lc.CalibratedVAEWrapper(raw_vae, custom_cal, strength=0.75, abs_offset=0, weight_path=cal_a)
            self.assertIsNone(w_custom.weight_stat_key)
            self.assertIsNone(w_custom.weight_cache_epoch)
            w_from_disk = lc.wrap_vae_with_calibrator(w_custom, strength=0.75, abs_offset=0, path=cal_a)
            self.assertIsNot(w_from_disk, w_custom)
            self.assertIs(w_from_disk._vae, raw_vae)
            self.assertIsNot(w_from_disk._calibrator, custom_cal)

            # 6d. Deleting weight file causes wrap_vae_with_calibrator to raise FileNotFoundError
            # (including when wrapper holds the missing-file fallback stat tuple)
            cal_del = weights_dir / "custom_cal_del.safetensors"
            cal_del.write_bytes(b"cal-del-v1")
            w_del = lc.wrap_vae_with_calibrator(raw_vae, strength=0.75, abs_offset=0, path=cal_del)
            cal_del.unlink()
            with self.assertRaises(FileNotFoundError):
                lc.wrap_vae_with_calibrator(w_del, strength=0.75, abs_offset=0, path=cal_del)
            w_del.weight_stat_key = lc._weight_cache_key(cal_del)
            self.assertIsNone(w_del.weight_stat_key[1])
            with self.assertRaises(FileNotFoundError):
                lc.wrap_vae_with_calibrator(w_del, strength=0.75, abs_offset=0, path=cal_del)

            # 6e. _lru_evict_realpath normalizes path case via os.path.normcase (Windows NTFS)
            with mock.patch.object(lc.os.path, "normcase", side_effect=str.lower):
                case_cache = lc.OrderedDict()
                case_key = ("C:\\Weights\\Custom_Cal.safetensors", 1, 1, 10, 100)
                case_cache[case_key] = object()
                lc._lru_evict_realpath(case_cache, "c:\\weights\\custom_cal.safetensors")
                self.assertEqual(len(case_cache), 0)

            # 7. H3C_LearnedContinuity.execute passes vae directly and reuses matching CalibratedVAEWrapper
            # Re-wrap cal_b after clear_weight_caches() above so w_b_fresh matches the current cache epoch
            w_b_fresh = lc.wrap_vae_with_calibrator(raw_vae, strength=0.75, abs_offset=0, path=cal_b)
            class _DummyModel:
                def clone(self):
                    return self

            with mock.patch.object(lc, "_resolve_weight_file", return_value=(cal_b, cal_b.name)):
                out_exec_1 = lc.H3C_LearnedContinuity.execute(
                    _DummyModel(),
                    vae=w_b_fresh,
                    enable_vae_calibrator=True,
                    calibrator_weights=cal_b.name,
                    calibrator_blend=0.75,
                    enable_seam_lora=False,
                )
                out_exec_vae = (getattr(out_exec_1, "result", None) or out_exec_1.args)[1]
                self.assertIs(out_exec_vae, w_b_fresh)

            # 8. Bounded LRU eviction caps cache at _WEIGHT_CACHE_MAX and preserves MRU entry
            lc.clear_weight_caches()
            with mock.patch.object(lc, "_WEIGHT_CACHE_MAX", 2):
                f1 = weights_dir / "lora_lru_1.safetensors"
                f2 = weights_dir / "lora_lru_2.safetensors"
                f3 = weights_dir / "lora_lru_3.safetensors"
                f1.write_bytes(b"lru-1")
                f2.write_bytes(b"lru-2")
                f3.write_bytes(b"lru-3")

                s1 = lc.load_seam_continuity_lora_tensors(path=f1)
                s2 = lc.load_seam_continuity_lora_tensors(path=f2)
                # Touch f1 so f2 becomes LRU
                self.assertIs(lc.load_seam_continuity_lora_tensors(path=f1), s1)
                # Loading f3 evicts f2, keeps f1 and f3
                s3 = lc.load_seam_continuity_lora_tensors(path=f3)
                self.assertEqual(len(lc._SEAM_LORA_CACHE), 2)
                self.assertIs(lc.load_seam_continuity_lora_tensors(path=f1), s1)
                self.assertIs(lc.load_seam_continuity_lora_tensors(path=f3), s3)
                self.assertIsNot(lc.load_seam_continuity_lora_tensors(path=f2), s2)

            # 9. SHA-256 verification still runs before cache reads when _should_verify_weight_hash returns True
            verify_calls: list[Path] = []
            with (
                mock.patch.object(lc, "_should_verify_weight_hash", return_value=True),
                mock.patch.object(lc, "_verify_weight_sha256", side_effect=lambda src, entry=None: verify_calls.append(src)),
            ):
                lc.load_seam_continuity_lora_tensors(path=f1)
                lc.load_seam_continuity_lora_tensors(path=f1)
            self.assertEqual(len(verify_calls), 2)

            # 10. clear_weight_caches() clears all LRU caches, default slots, and _DEVICE_REPLICAS
            lc._module_for_device(w_b_v2._calibrator, "cuda:0")
            self.assertGreater(len(lc._DEVICE_REPLICAS), 0)
            lc.clear_weight_caches()
            self.assertEqual(len(lc._CALIBRATOR_CACHE), 0)
            self.assertEqual(len(lc._SEAM_ADAPTER_CACHE), 0)
            self.assertEqual(len(lc._SEAM_LORA_CACHE), 0)
            self.assertIsNone(lc._CACHED_CALIBRATOR_PAIR)
            self.assertIsNone(lc._CACHED_SEAM_ADAPTER)
            self.assertIsNone(lc._CACHED_SEAM_LORA)
            self.assertEqual(len(lc._DEVICE_REPLICAS), 0)

    def test_disk_cache_learned_continuity_vae_and_segment_and_scene_lora_guards(self):
        """Regression tests for H3C_LearnedContinuity VAE/segment hashing and H3C_SceneMemoryLoRA cache guards."""
        dc = self.disk_cache
        scene_lora = importlib.import_module("h3_continuity.scene_lora")

        # 1. H3C_LearnedContinuity must retain 'vae' in hashed inputs and include 'continues' when
        #    segment is linked + enable_seam_lora=True.
        class _DynPrompt:
            def __init__(self, graph: dict):
                self._g = graph

            def has_node(self, nid):
                return str(nid) in self._g

            def get_node(self, nid):
                return self._g[str(nid)]

        class _OutCache:
            def __init__(self, vals: dict):
                self._v = vals

            def get_local(self, nid):
                v = self._v.get(str(nid))
                return types.SimpleNamespace(outputs=v) if v is not None else None

        def _hash_lc(vae_name: str, *, carried: bool):
            graph = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "h3.safetensors"}},
                "2": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
                "3": {"class_type": "H3C_Timeline", "inputs": {"name": "seq_lc"}},
                "4": {
                    "class_type": "H3C_LearnedContinuity",
                    "inputs": {
                        "model": ["1", 0],
                        "vae": ["2", 0],
                        "segment": ["3", 3],
                        "enable_vae_calibrator": True,
                        "calibrator_weights": self.learned_continuity.VAE_CALIBRATOR_FILENAME,
                        "calibrator_blend": 1.0,
                        "enable_seam_lora": True,
                        "lora_weights": self.learned_continuity.SEAM_LORA_FILENAME,
                        "seam_lora_strength": 0.65,
                        "seam_scoped": True,
                    },
                },
            }
            seg = types.SimpleNamespace(carried_video=object() if carried else None)
            outputs_map = {"3": (None, None, None, seg)}
            h = dc.GraphHasher(_DynPrompt(graph), keys={("3", 0): "key0"}, outputs=lambda nid: outputs_map.get(str(nid)))
            return h.node("4")

        h_vae_a_fresh = _hash_lc("vae_a.safetensors", carried=False)
        h_vae_b_fresh = _hash_lc("vae_b.safetensors", carried=False)
        h_vae_a_cont = _hash_lc("vae_a.safetensors", carried=True)
        self.assertNotEqual(h_vae_a_fresh, h_vae_b_fresh, "Switching upstream VAELoader must invalidate H3C_LearnedContinuity")
        self.assertNotEqual(h_vae_a_fresh, h_vae_a_cont, "Fresh vs continuing segment must invalidate H3C_LearnedContinuity")

        # 2. H3C_SceneMemoryLoRA: relative lora_path resolves via folder_paths.get_full_path('loras', ...)
        #    and invalidates when overwritten on disk.
        loras_dir = Path(self.tmp) / "loras"
        loras_dir.mkdir(parents=True, exist_ok=True)
        rel_name = "my_scene_anchor.safetensors"
        lora_file = loras_dir / rel_name
        lora_file.write_bytes(b"lora-bytes-v1")

        fake_fp = types.SimpleNamespace(
            get_full_path=lambda cat, name: str(loras_dir / name) if cat == "loras" else None
        )
        with mock.patch.dict(sys.modules, {"folder_paths": fake_fp}):
            d1 = scene_lora.cache_descriptor(None, strength=0.8, lora_path=rel_name)
            self.assertIsNotNone(d1)
            self.assertIsNotNone(d1["file_stamp"], "Relative lora_path must resolve file_stamp via folder_paths")
            _touch_with_delta(str(lora_file), b"lora-bytes-v2-updated")
            d2 = scene_lora.cache_descriptor(None, strength=0.8, lora_path=rel_name)
            self.assertNotEqual(d1["file_stamp"], d2["file_stamp"])

        # 3. H3C_SceneMemoryLoRA: linked scalar inputs (rank, steps, lr, blocks, targets, spatial_crop) raise Uncacheable.
        for scalar_key in ("rank", "steps", "lr", "blocks", "targets", "spatial_crop"):
            with self.subTest(linked_input=scalar_key):
                graph = {
                    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "h3.safetensors"}},
                    "9": {"class_type": "PrimitiveNode", "inputs": {"value": 4}},
                    "5": {
                        "class_type": "H3C_SceneMemoryLoRA",
                        "inputs": {
                            "model": ["1", 0],
                            "enabled": True,
                            "strength": 0.85,
                            scalar_key: ["9", 0],
                        },
                    },
                }
                h = dc.GraphHasher(_DynPrompt(graph), keys={}, outputs=lambda nid: None)
                with self.assertRaises(dc.Uncacheable):
                    h.node("5")

    def test_scene_lora_model_fingerprinting_validation_and_unified_cache_contracts(self):
        """Verify model-fingerprinted anchor keys, adapter validation, same-size mtime-preserving invalidation, and GraphHasher guards."""
        from collections import OrderedDict

        dc = self.disk_cache
        scene_lora = importlib.import_module("h3_continuity.scene_lora")
        nn_module_base = sys.modules["torch.nn"].Module

        class _FakeTensor:
            def __init__(
                self,
                shape: tuple[int, ...],
                vals: list[float],
                dtype: str = "torch.float32",
                *,
                is_meta: bool = False,
                unreadable: bool = False,
            ):
                self.shape = shape
                self._vals = list(vals)
                self.dtype = dtype
                self.ndim = len(shape)
                self.is_meta = is_meta
                self._unreadable = unreadable

            def numel(self):
                n = 1
                for d in self.shape:
                    n *= d
                return n

            def detach(self):
                return self

            def reshape(self, *args):
                return self

            def __getitem__(self, slc):
                return _FakeTensor(
                    (len(self._vals[slc]),),
                    self._vals[slc],
                    dtype=self.dtype,
                    is_meta=self.is_meta,
                    unreadable=self._unreadable,
                )

            def to(self, device=None, dtype=None):
                if self._unreadable:
                    raise RuntimeError("offloaded weight tensor cannot be read")
                return self

            def contiguous(self):
                return self

            def tolist(self):
                if self._unreadable:
                    raise RuntimeError("offloaded weight tensor cannot be read")
                return list(self._vals)

        class _FakeLinear(nn_module_base):
            def __init__(
                self,
                in_features: int,
                out_features: int,
                seed_val: float,
                dtype: str = "torch.float32",
                *,
                is_meta: bool = False,
                unreadable_weight: bool = False,
            ):
                super().__init__()
                self.in_features = in_features
                self.out_features = out_features
                self.weight = _FakeTensor(
                    (out_features, in_features),
                    [seed_val + i * 0.01 for i in range(16)],
                    dtype=dtype,
                    is_meta=is_meta,
                    unreadable=unreadable_weight,
                )

        class _FakeAttn(nn_module_base):
            def __init__(
                self,
                hidden: int,
                seed_val: float,
                dtype: str = "torch.float32",
                *,
                is_meta: bool = False,
                unreadable_weight: bool = False,
            ):
                super().__init__()
                self.qkv_proj = _FakeLinear(
                    hidden, hidden * 3, seed_val, dtype=dtype, is_meta=is_meta, unreadable_weight=unreadable_weight
                )
                self.out_proj = _FakeLinear(
                    hidden, hidden, seed_val + 1.0, dtype=dtype, is_meta=is_meta, unreadable_weight=unreadable_weight
                )

        class _FakeBlock(nn_module_base):
            def __init__(
                self,
                hidden: int,
                seed_val: float,
                dtype: str = "torch.float32",
                *,
                is_meta: bool = False,
                unreadable_weight: bool = False,
            ):
                super().__init__()
                self.attn = _FakeAttn(
                    hidden, seed_val, dtype=dtype, is_meta=is_meta, unreadable_weight=unreadable_weight
                )

        class _FakeDiT(nn_module_base):
            def __init__(
                self,
                hidden: int = 32,
                num_layers: int = 4,
                seed_val: float = 1.0,
                dtype: str = "torch.float32",
                *,
                is_meta: bool = False,
                unreadable_weight: bool = False,
            ):
                super().__init__()
                self.hidden_size = hidden
                self.latents_dim = 24
                self.audio_latents_dim = 32
                self.patch_size = (1, 2, 2)
                self.dtype = dtype
                self.blocks = [
                    _FakeBlock(
                        hidden, seed_val + i, dtype=dtype, is_meta=is_meta, unreadable_weight=unreadable_weight
                    )
                    for i in range(num_layers)
                ]

        def _make_model(
            *,
            hidden: int = 32,
            num_layers: int = 4,
            seed_val: float = 1.0,
            dtype: str = "torch.float32",
            ckpt_name: str | None = None,
            is_meta: bool = False,
            unreadable_weight: bool = False,
        ):
            dm = _FakeDiT(
                hidden=hidden,
                num_layers=num_layers,
                seed_val=seed_val,
                dtype=dtype,
                is_meta=is_meta,
                unreadable_weight=unreadable_weight,
            )
            core = types.SimpleNamespace(
                diffusion_model=dm,
                model_config=types.SimpleNamespace(unet_config={"hidden": hidden}),
                latent_format=None,
            )
            opts = {"ckpt_name": ckpt_name} if ckpt_name else {}
            return types.SimpleNamespace(model=core, model_options=opts, load_device=None)

        # 1. Deterministic base_model_identity_key across architecture, checkpoint metadata, and weights.
        model_a1 = _make_model(hidden=32, seed_val=1.0, ckpt_name="h3_v1.safetensors")
        model_a2 = _make_model(hidden=32, seed_val=1.0, ckpt_name="h3_v1.safetensors")
        model_b_ckpt = _make_model(hidden=32, seed_val=1.0, ckpt_name="h3_v2.safetensors")
        model_c_weights = _make_model(hidden=32, seed_val=9.0, ckpt_name="h3_v1.safetensors")
        model_d_arch = _make_model(hidden=64, seed_val=1.0, ckpt_name="h3_v1.safetensors")

        key_a1 = scene_lora.base_model_identity_key(model_a1, blocks="0-3", targets="attn")
        key_a2 = scene_lora.base_model_identity_key(model_a2, blocks="0-3", targets="attn")
        key_b = scene_lora.base_model_identity_key(model_b_ckpt, blocks="0-3", targets="attn")
        key_c = scene_lora.base_model_identity_key(model_c_weights, blocks="0-3", targets="attn")
        key_d = scene_lora.base_model_identity_key(model_d_arch, blocks="0-3", targets="attn")

        self.assertEqual(key_a1, key_a2)
        self.assertEqual(len({key_a1, key_b, key_c, key_d}), 4)

        # 2. scene_anchor_path produces distinct, filesystem-safe paths per model_key.
        seq_folder = self._make_sequence("seq_model_fp", 2)
        path_a, tag_a = scene_lora.scene_anchor_path(seq_folder, "b1", [100, 200], rank=4, blocks="0-3", model_key=key_a1)
        path_b, tag_b = scene_lora.scene_anchor_path(seq_folder, "b1", [100, 200], rank=4, blocks="0-3", model_key=key_b)
        self.assertNotEqual(path_a, path_b)
        self.assertNotEqual(tag_a, tag_b)
        self.assertTrue(os.path.basename(path_a).startswith("scene_b1_"))
        self.assertTrue(os.path.basename(path_a).endswith("_r4.safetensors"))

        # 3. validate_adapter_for_model rejects wrong model_identity, legacy missing metadata, and wrong layer shapes.
        good_adapter = scene_lora.SceneLoRAAdapter(
            layers=OrderedDict([
                ("blocks.0.attn.qkv_proj", (_FakeTensor((4, 32), [0.1] * 16), _FakeTensor((96, 4), [0.2] * 16))),
                ("blocks.0.attn.out_proj", (_FakeTensor((4, 32), [0.1] * 16), _FakeTensor((32, 4), [0.2] * 16))),
            ]),
            rank=4,
            alpha=4.0,
            metadata={"model_identity": key_a1},
        )
        ok, err = scene_lora.validate_adapter_for_model(
            good_adapter, model_a1.model.diffusion_model, expected_model_key=key_a1, require_model_key=True
        )
        self.assertTrue(ok, err)

        ok_wrong_key, _ = scene_lora.validate_adapter_for_model(
            good_adapter, model_b_ckpt.model.diffusion_model, expected_model_key=key_b, require_model_key=True
        )
        self.assertFalse(ok_wrong_key)

        ok_wrong_shape, _ = scene_lora.validate_adapter_for_model(
            good_adapter, model_d_arch.model.diffusion_model, expected_model_key=key_a1, require_model_key=True
        )
        self.assertFalse(ok_wrong_shape)

        legacy_adapter = scene_lora.SceneLoRAAdapter(
            layers=OrderedDict([
                ("blocks.0.attn.qkv_proj", (_FakeTensor((4, 32), [0.1] * 16), _FakeTensor((96, 4), [0.2] * 16))),
            ]),
            rank=4,
            alpha=4.0,
            metadata={},
        )
        ok_legacy, _ = scene_lora.validate_adapter_for_model(
            legacy_adapter, model_a1.model.diffusion_model, expected_model_key=key_a1, require_model_key=True
        )
        self.assertFalse(ok_legacy)

        # 4. get_or_adapt_scene_lora validates cached anchors before returning and retrains on legacy/mismatched cache.
        seg = types.SimpleNamespace(
            sequence=types.SimpleNamespace(folder=seq_folder, index=2),
            timeline={},
            latent_size=None,
            scene_lora_source=None,
        )
        os.makedirs(os.path.dirname(path_a), exist_ok=True)
        # Seed a legacy anchor file at Model A's exact computed anchor path.
        _, stamp, _, root_id = scene_lora._resolve_root_entry(seg)
        exact_path_a, _ = scene_lora.scene_anchor_path(
            seq_folder, root_id, stamp, rank=4, steps=6, lr=scene_lora.DEFAULT_LR, blocks="0-3", model_key=key_a1
        )
        Path(exact_path_a).write_bytes(b"legacy-anchor-bytes")

        retrained_calls = []

        def _fake_adapt(dm, x_root, **kw):
            retrained_calls.append(kw.get("metadata", {}).get("model_identity"))
            return scene_lora.SceneLoRAAdapter(
                layers=OrderedDict([
                    ("blocks.0.attn.qkv_proj", (_FakeTensor((4, 32), [0.1] * 16), _FakeTensor((96, 4), [0.2] * 16))),
                ]),
                rank=4,
                alpha=4.0,
                metadata=dict(kw.get("metadata") or {}),
            )

        stored_adapters: dict[str, object] = {exact_path_a: legacy_adapter}

        def _fake_save(adapter, dst):
            Path(dst).parent.mkdir(parents=True, exist_ok=True)
            Path(dst).write_bytes(b"trained-anchor-bytes")
            stored_adapters[dst] = adapter
            return dst

        def _fake_load(src):
            return stored_adapters[src]

        with (
            mock.patch.object(scene_lora, "_load_clean_root_video", return_value=_FakeTensor((1, 24, 5, 4, 4), [0.0] * 16)),
            mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=_fake_adapt),
            mock.patch.object(scene_lora, "save_scene_lora", side_effect=_fake_save),
            mock.patch.object(scene_lora, "load_scene_lora", side_effect=_fake_load),
        ):
            # Legacy anchor missing model_identity triggers safe retraining and stores model_identity.
            ad_a, saved_a, was_cached_a = scene_lora.get_or_adapt_scene_lora(model_a1, seg, rank=4, blocks="0-3")
            self.assertFalse(was_cached_a)
            self.assertEqual(saved_a, exact_path_a)
            self.assertEqual(ad_a.metadata.get("model_identity"), key_a1)
            self.assertEqual(retrained_calls, [key_a1])

            # Subsequent call with Model A hits cache without retraining.
            ad_a2, saved_a2, was_cached_a2 = scene_lora.get_or_adapt_scene_lora(model_a2, seg, rank=4, blocks="0-3")
            self.assertTrue(was_cached_a2)
            self.assertEqual(saved_a2, exact_path_a)
            self.assertIs(ad_a2, ad_a)

            # Switching to Model B produces a distinct path and trains a separate adapter without clobbering Model A.
            ad_b, saved_b, was_cached_b = scene_lora.get_or_adapt_scene_lora(model_b_ckpt, seg, rank=4, blocks="0-3")
            self.assertFalse(was_cached_b)
            self.assertNotEqual(saved_b, saved_a)
            self.assertEqual(ad_b.metadata.get("model_identity"), key_b)
            self.assertTrue(os.path.isfile(saved_a))
            self.assertTrue(os.path.isfile(saved_b))

            # 4b. Metadata-free models with meta or unreadable/offloaded target weights have no reliable identity:
            # base_model_identity_key returns None, validate_adapter_for_model(require_model_key=True) rejects,
            # fingerprint_inputs returns NaN, and get_or_adapt_scene_lora avoids persistent cross-model cache reuse.
            meta_model_1 = _make_model(hidden=32, seed_val=1.0, ckpt_name=None, is_meta=True)
            meta_model_2 = _make_model(hidden=32, seed_val=9.0, ckpt_name=None, is_meta=True)
            offloaded_model = _make_model(hidden=32, seed_val=5.0, ckpt_name=None, unreadable_weight=True)
            meta_with_ckpt = _make_model(hidden=32, seed_val=1.0, ckpt_name="h3_meta_named.safetensors", is_meta=True)

            self.assertIsNone(scene_lora.base_model_identity_key(meta_model_1, blocks="0-3", targets="attn"))
            self.assertIsNone(scene_lora.base_model_identity_key(meta_model_2, blocks="0-3", targets="attn"))
            self.assertIsNone(scene_lora.base_model_identity_key(offloaded_model, blocks="0-3", targets="attn"))
            self.assertIsNotNone(scene_lora.base_model_identity_key(meta_with_ckpt, blocks="0-3", targets="attn"))

            # 4c. Hosted ComfyUI loaders put the source path in ModelPatcher.cached_patcher_init (comfy/sd.py),
            # which must be checked before falling back to unknown-model mode (even with meta/unreadable weights).
            ckpt_a = Path(self.tmp) / "hosted_h3_a.safetensors"
            ckpt_b = Path(self.tmp) / "hosted_h3_b.safetensors"
            ckpt_a.write_bytes(b"CKPT-A-PAYLOAD-0001!")
            ckpt_b.write_bytes(b"CKPT-B-PAYLOAD-0002!")

            meta_init_a = _make_model(hidden=32, seed_val=1.0, ckpt_name=None, is_meta=True)
            meta_init_a.cached_patcher_init = (lambda *a: None, (str(ckpt_a), {}))
            meta_init_b = _make_model(hidden=32, seed_val=1.0, ckpt_name=None, is_meta=True)
            meta_init_b.cached_patcher_init = (lambda *a: None, (str(ckpt_b), {}))
            meta_init_empty = _make_model(hidden=32, seed_val=1.0, ckpt_name=None, is_meta=True)
            meta_init_empty.cached_patcher_init = (lambda *a: None, (None, {}))

            key_init_a1 = scene_lora.base_model_identity_key(meta_init_a, blocks="0-3", targets="attn")
            key_init_b = scene_lora.base_model_identity_key(meta_init_b, blocks="0-3", targets="attn")
            self.assertIsNotNone(key_init_a1)
            self.assertIsNotNone(key_init_b)
            self.assertNotEqual(key_init_a1, key_init_b)
            self.assertIsNone(scene_lora.base_model_identity_key(meta_init_empty, blocks="0-3", targets="attn"))

            # Same-size, mtime-preserving overwrite of the on-disk checkpoint referenced by cached_patcher_init
            # changes base_model_identity_key via weight_fingerprint_for_path.
            ckpt_st = os.stat(ckpt_a)
            tmp_ckpt = Path(self.tmp) / "hosted_h3_a.tmp"
            tmp_ckpt.write_bytes(b"CKPT-A-REPLACED-999!")
            self.assertEqual(os.path.getsize(tmp_ckpt), ckpt_st.st_size)
            os.utime(tmp_ckpt, ns=(ckpt_st.st_atime_ns, ckpt_st.st_mtime_ns))
            os.replace(tmp_ckpt, ckpt_a)
            key_init_a2 = scene_lora.base_model_identity_key(meta_init_a, blocks="0-3", targets="attn")
            self.assertIsNotNone(key_init_a2)
            self.assertNotEqual(key_init_a1, key_init_a2)

            # With cached_patcher_init provenance, get_or_adapt_scene_lora persists & reuses a cached anchor.
            ad_init_1, saved_init_1, cached_init_1 = scene_lora.get_or_adapt_scene_lora(
                meta_init_a, seg, rank=4, blocks="0-3"
            )
            ad_init_2, saved_init_2, cached_init_2 = scene_lora.get_or_adapt_scene_lora(
                meta_init_a, seg, rank=4, blocks="0-3"
            )
            self.assertFalse(cached_init_1)
            self.assertTrue(cached_init_2)
            self.assertTrue(bool(saved_init_1))
            self.assertEqual(saved_init_1, saved_init_2)
            self.assertIs(ad_init_1, ad_init_2)
            self.assertEqual(ad_init_1.metadata.get("model_identity"), key_init_a2)

            ok_unreliable, _ = scene_lora.validate_adapter_for_model(
                good_adapter, meta_model_1.model.diffusion_model, expected_model_key=None, require_model_key=True
            )
            self.assertFalse(ok_unreliable)

            fp_meta = scene_lora.H3C_SceneMemoryLoRA.fingerprint_inputs(
                enabled=True, strength=0.85, lora_path="", segment=seg, model=meta_model_1, rank=4, blocks="0-3"
            )
            self.assertTrue(math.isnan(fp_meta))

            anchors_dir = os.path.dirname(saved_a)
            files_before_meta = sorted(os.listdir(anchors_dir))
            retrained_before_meta = len(retrained_calls)

            ad_meta_1, saved_meta_1, cached_meta_1 = scene_lora.get_or_adapt_scene_lora(
                meta_model_1, seg, rank=4, blocks="0-3"
            )
            ad_meta_2, saved_meta_2, cached_meta_2 = scene_lora.get_or_adapt_scene_lora(
                meta_model_2, seg, rank=4, blocks="0-3"
            )
            ad_offload, saved_offload, cached_offload = scene_lora.get_or_adapt_scene_lora(
                offloaded_model, seg, rank=4, blocks="0-3"
            )
            self.assertFalse(cached_meta_1)
            self.assertFalse(cached_meta_2)
            self.assertFalse(cached_offload)
            self.assertEqual(saved_meta_1, "")
            self.assertEqual(saved_meta_2, "")
            self.assertEqual(saved_offload, "")
            self.assertIsNot(ad_meta_1, ad_meta_2)
            self.assertIsNot(ad_meta_1, ad_offload)
            self.assertEqual(len(retrained_calls) - retrained_before_meta, 3)
            self.assertEqual(sorted(os.listdir(anchors_dir)), files_before_meta)

        # 5. Same-size, mtime-preserving overwrite invalidates both fingerprint_inputs and cache_descriptor via weight_fingerprint_for_path.
        H3C_SceneMemoryLoRA = scene_lora.H3C_SceneMemoryLoRA
        loras_dir = Path(self.tmp) / "loras"
        loras_dir.mkdir(parents=True, exist_ok=True)
        ext_lora = loras_dir / "ext_scene.safetensors"
        ext_lora.write_bytes(b"AAAA-scene-lora-v1!!")
        orig_st = os.stat(ext_lora)

        import folder_paths as fp_mod

        def _get_lora_folder_paths(cat):
            return [str(loras_dir)] if cat == "loras" else []

        def _get_lora_full_path(cat, name):
            if cat == "loras":
                cand = os.path.join(str(loras_dir), name)
                return cand if os.path.isfile(cand) else None
            return None

        with (
            mock.patch.object(fp_mod, "get_folder_paths", side_effect=_get_lora_folder_paths, create=True),
            mock.patch.object(fp_mod, "get_full_path", side_effect=_get_lora_full_path, create=True),
        ):
            fp_ext_1 = H3C_SceneMemoryLoRA.fingerprint_inputs(enabled=True, strength=0.85, lora_path=str(ext_lora))
            desc_ext_1 = scene_lora.cache_descriptor(None, strength=0.85, lora_path=str(ext_lora))
            self.assertIsNotNone(desc_ext_1)
            self.assertIsInstance(desc_ext_1["file_stamp"], str)

            # Overwrite with identical byte length and preserved st_mtime_ns (atomic replace).
            tmp_ext = loras_dir / "ext_scene.tmp"
            tmp_ext.write_bytes(b"BBBB-scene-lora-v2!!")
            self.assertEqual(os.path.getsize(tmp_ext), orig_st.st_size)
            os.utime(tmp_ext, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
            os.replace(tmp_ext, ext_lora)

            fp_ext_2 = H3C_SceneMemoryLoRA.fingerprint_inputs(enabled=True, strength=0.85, lora_path=str(ext_lora))
            desc_ext_2 = scene_lora.cache_descriptor(None, strength=0.85, lora_path=str(ext_lora))
            self.assertNotEqual(fp_ext_1, fp_ext_2)
            self.assertNotEqual(desc_ext_1["file_stamp"], desc_ext_2["file_stamp"])

            # Same-size, mtime-preserving overwrite of a scene_anchors/ file invalidates fingerprint_inputs and cache_descriptor.
            anchor_file = Path(exact_path_a)
            anchor_file.write_bytes(b"1111-anchor-data-v1!")
            anc_st = os.stat(anchor_file)
            fp_anc_1 = H3C_SceneMemoryLoRA.fingerprint_inputs(
                enabled=True, strength=0.85, lora_path="", segment=seg, model=model_a1, rank=4, blocks="0-3"
            )
            desc_anc_1 = scene_lora.cache_descriptor(seg, strength=0.85, rank=4, blocks="0-3", model_key=key_a1)
            tmp_anc = Path(self.tmp) / "anc_replace.tmp"
            tmp_anc.write_bytes(b"2222-anchor-data-v2!")
            self.assertEqual(os.path.getsize(tmp_anc), anc_st.st_size)
            os.utime(tmp_anc, ns=(anc_st.st_atime_ns, anc_st.st_mtime_ns))
            os.replace(tmp_anc, anchor_file)
            fp_anc_2 = H3C_SceneMemoryLoRA.fingerprint_inputs(
                enabled=True, strength=0.85, lora_path="", segment=seg, model=model_a1, rank=4, blocks="0-3"
            )
            desc_anc_2 = scene_lora.cache_descriptor(seg, strength=0.85, rank=4, blocks="0-3", model_key=key_a1)
            self.assertNotEqual(fp_anc_1, fp_anc_2)
            self.assertNotEqual(desc_anc_1, desc_anc_2)

            # 6. GraphHasher: invalid strength -> Uncacheable; explicit lora_path skips segment resolution & succeeds without is_changed.
            class _DynPrompt:
                def __init__(self, graph: dict):
                    self._g = graph

                def has_node(self, nid):
                    return str(nid) in self._g

                def get_node(self, nid):
                    return self._g[str(nid)]

            comfy_nodes = sys.modules.get("nodes") or importlib.import_module("nodes")
            with mock.patch.dict(comfy_nodes.NODE_CLASS_MAPPINGS, {"H3C_SceneMemoryLoRA": H3C_SceneMemoryLoRA}):
                for bad_strength in ("not-a-number", None, {}, True, False, float("nan"), float("inf")):
                    with self.subTest(bad_strength=bad_strength):
                        bad_graph = {
                            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "h3.safetensors"}},
                            "5": {
                                "class_type": "H3C_SceneMemoryLoRA",
                                "inputs": {
                                    "model": ["1", 0],
                                    "enabled": True,
                                    "strength": bad_strength,
                                    "lora_path": str(ext_lora),
                                },
                            },
                        }
                        h_bad = dc.GraphHasher(_DynPrompt(bad_graph), keys={}, outputs=lambda nid: None)
                        with self.assertRaises(dc.Uncacheable):
                            h_bad.node("5")

                # Explicit lora_path with unconnected segment AND without is_changed hashes cleanly (skip_is_changed=True).
                ext_graph_unconnected = {
                    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "h3.safetensors"}},
                    "5": {
                        "class_type": "H3C_SceneMemoryLoRA",
                        "inputs": {
                            "model": ["1", 0],
                            "enabled": True,
                            "strength": 0.85,
                            "lora_path": str(ext_lora),
                        },
                    },
                }
                h_ext_1 = dc.GraphHasher(_DynPrompt(ext_graph_unconnected), keys={}, outputs=lambda nid: None).node("5")

                # Explicit lora_path with an unevaluated linked segment STILL skips segment resolution and matches!
                ext_graph_uneval_seg = {
                    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "h3.safetensors"}},
                    "3": {"class_type": "H3C_Timeline", "inputs": {"name": "seq_unused"}},
                    "5": {
                        "class_type": "H3C_SceneMemoryLoRA",
                        "inputs": {
                            "model": ["1", 0],
                            "segment": ["3", 3],
                            "enabled": True,
                            "strength": 0.85,
                            "lora_path": str(ext_lora),
                        },
                    },
                }
                h_ext_2 = dc.GraphHasher(_DynPrompt(ext_graph_uneval_seg), keys={}, outputs=lambda nid: None).node("5")
                self.assertEqual(h_ext_1, h_ext_2)

                # Overwriting the explicit lora_path file with identical size & mtime invalidates GraphHasher!
                orig_st2 = os.stat(ext_lora)
                tmp_ext2 = loras_dir / "ext_scene2.tmp"
                tmp_ext2.write_bytes(b"CCCC-scene-lora-v3!!")
                self.assertEqual(os.path.getsize(tmp_ext2), orig_st2.st_size)
                os.utime(tmp_ext2, ns=(orig_st2.st_atime_ns, orig_st2.st_mtime_ns))
                os.replace(tmp_ext2, ext_lora)
                h_ext_3 = dc.GraphHasher(_DynPrompt(ext_graph_unconnected), keys={}, outputs=lambda nid: None).node("5")
                self.assertNotEqual(h_ext_1, h_ext_3)

    def test_minimax_image_still_fingerprint_tracks_prompt_enhancers_and_falls_back_to_nan(self):
        H3C_MiniMaxH3ImageStill = self.minimax_image_nodes.H3C_MiniMaxH3ImageStill
        official = self.minimax_image_nodes.OFFICIAL_ENHANCER
        alt = "qwen3.5_9b_int8_convrot.safetensors"
        renamed = "qwen3.5_9b_custom.safetensors"
        base_encoder = "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"

        # 'off' (and omitted default) is stable and does not scan disk.
        with mock.patch("folder_paths.get_filename_list", side_effect=OSError("disk unavailable")):
            fp_default = H3C_MiniMaxH3ImageStill.fingerprint_inputs()
            fp_off = H3C_MiniMaxH3ImageStill.fingerprint_inputs(prompt_enhancer="off", _extra_kwarg="x")
            self.assertEqual(fp_default, "off")
            self.assertEqual(fp_off, "off")
            self.assertFalse(self.disk_cache._is_nan(fp_off))
            self.assertIsInstance(self.disk_cache._literal(fp_off), str)

        # 'auto' tracks enhancer install, official preference change, rename, and removal.
        encoders = [base_encoder]
        with mock.patch("folder_paths.get_filename_list", side_effect=lambda folder: list(encoders) if folder == "text_encoders" else []):
            fp_auto_none_1 = H3C_MiniMaxH3ImageStill.fingerprint_inputs(prompt_enhancer="auto")
            fp_auto_none_2 = H3C_MiniMaxH3ImageStill.fingerprint_inputs(prompt_enhancer="auto")
            self.assertEqual(fp_auto_none_1, ("auto", None))
            self.assertEqual(fp_auto_none_1, fp_auto_none_2)
            self.assertFalse(self.disk_cache._is_nan(fp_auto_none_1))
            self.assertIsInstance(self.disk_cache._literal(fp_auto_none_1), str)

            # Installing a non-official Qwen3.5 enhancer invalidates 'auto'.
            encoders.append(alt)
            fp_auto_alt = H3C_MiniMaxH3ImageStill.fingerprint_inputs(prompt_enhancer="auto")
            self.assertEqual(fp_auto_alt, ("auto", alt))
            self.assertNotEqual(fp_auto_alt, fp_auto_none_1)
            self.assertIsInstance(self.disk_cache._literal(fp_auto_alt), str)

            # Installing the official enhancer shifts preference and invalidates 'auto'.
            encoders.append(official)
            fp_auto_official = H3C_MiniMaxH3ImageStill.fingerprint_inputs(prompt_enhancer="auto")
            self.assertEqual(fp_auto_official, ("auto", official))
            self.assertNotEqual(fp_auto_official, fp_auto_alt)
            self.assertIsInstance(self.disk_cache._literal(fp_auto_official), str)

            # Renaming the active enhancer invalidates 'auto'.
            encoders[:] = [base_encoder, renamed]
            fp_auto_renamed = H3C_MiniMaxH3ImageStill.fingerprint_inputs(prompt_enhancer="auto")
            self.assertEqual(fp_auto_renamed, ("auto", renamed))
            self.assertNotEqual(fp_auto_renamed, fp_auto_official)
            self.assertNotEqual(fp_auto_renamed, fp_auto_alt)

            # Removing all enhancers invalidates 'auto' back to ('auto', None).
            encoders[:] = [base_encoder]
            fp_auto_removed = H3C_MiniMaxH3ImageStill.fingerprint_inputs(prompt_enhancer="auto")
            self.assertEqual(fp_auto_removed, ("auto", None))
            self.assertNotEqual(fp_auto_removed, fp_auto_renamed)

            # Explicit enhancer returns ('explicit', name) while installed, and NaN once removed.
            encoders[:] = [base_encoder, alt]
            fp_exp_1 = H3C_MiniMaxH3ImageStill.fingerprint_inputs(prompt_enhancer=alt)
            self.assertEqual(fp_exp_1, ("explicit", alt))
            self.assertFalse(self.disk_cache._is_nan(fp_exp_1))
            self.assertIsInstance(self.disk_cache._literal(fp_exp_1), str)

            # Adding another enhancer does not invalidate an explicit selection.
            encoders.append(official)
            fp_exp_2 = H3C_MiniMaxH3ImageStill.fingerprint_inputs(prompt_enhancer=alt)
            self.assertEqual(fp_exp_2, fp_exp_1)

            # Removing the explicit enhancer invalidates via NaN.
            encoders.remove(alt)
            fp_exp_missing = H3C_MiniMaxH3ImageStill.fingerprint_inputs(prompt_enhancer=alt)
            self.assertTrue(math.isnan(fp_exp_missing))

        # Linked (None), non-string inputs, and OSError during lookup fall back to NaN.
        for bad_value in (None, 123, True, ["auto"], {"enhancer": alt}):
            with self.subTest(prompt_enhancer=bad_value):
                self.assertTrue(math.isnan(H3C_MiniMaxH3ImageStill.fingerprint_inputs(prompt_enhancer=bad_value)))

        with mock.patch("folder_paths.get_filename_list", side_effect=OSError("permission denied")):
            self.assertTrue(math.isnan(H3C_MiniMaxH3ImageStill.fingerprint_inputs(prompt_enhancer="auto")))
            self.assertTrue(math.isnan(H3C_MiniMaxH3ImageStill.fingerprint_inputs(prompt_enhancer=alt)))


if __name__ == "__main__":
    unittest.main()
