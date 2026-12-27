"""Cache-invalidation contract tests for ComfyUI V3 nodes in H3 Continuity Studio.

Verifies:
- All 25 nodes registered in h3_continuity/extension.py satisfy the cache contract
  (every stateful or side-effecting node defines `fingerprint_inputs` or sets `not_idempotent=True`).
- `H3C_JoinChain`, `H3C_ExportContinuousLatent`, `H3C_StillConditioning`, `H3C_StillImageSource`,
  and `H3C_DiskCache` compute deterministic fingerprints that invalidate on disk mutations or
  `mode="refresh"`, remain stable when unchanged (including Run 1 -> Run 2 continuous export),
  and return `float("nan")` on linked, unparseable, or missing inputs.
- `H3C_StoryTurn` and `H3C_ReleaseLocalAI` declare `not_idempotent=True`, while
  `H3C_ContinuityProtection` remains upstream-driven (preserving sampler cache on `enabled=False`,
  passthrough segments, and downstream-only re-runs) and `H3C_DiskCache.check_lazy_status` keeps
  lazy sampler gating intact.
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
}

NOT_IDEMPOTENT_NODES = {
    "H3C_StoryTurn",
    "H3C_ReleaseLocalAI",
}

# Pure/stateless or strictly upstream-linked nodes that do not read mutable disk state by name/path
# or perform independent side effects without upstream invalidation.
# H3C_ContinuityProtection is upstream-driven by H3C_Timeline (which already fingerprints manifest &
# source stamps) and reuses completed ProtectionReceipts across downstream-only re-runs without
# forcing full GPU re-sampling.
PURE_OR_UPSTREAM_DRIVEN_NODES = {
    "H3C_Continue",
    "H3C_ContinuationModel",
    "H3C_ClipLoraRouter",
    "H3C_ContinuityProtection",
    "H3C_SigmasTail",
    "H3C_SaveSegment",
    "H3C_Story",
    "H3C_StillRecipe",
    "H3C_PH3ImageStill",
    "H3C_ContextWindows",
    "H3C_PH3StillSize",
    "H3C_MiniMaxH3ImageStill",
    "H3C_MiniMaxPromptCaption",
    "H3C_ContextAVDecode",
    "H3C_SceneMemoryLoRA",
    "H3C_LearnedContinuity",
    "H3C_SeamLatentPolish",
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

        class _ComfyNode:
            hidden = types.SimpleNamespace(dynprompt=None, unique_id=None, execution_list=None)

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
            Hidden=types.SimpleNamespace(dynprompt="dynprompt", unique_id="unique_id", execution_list="execution_list"),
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
        comfy_api_latest = types.ModuleType("comfy_api.latest")
        comfy_api_latest.ComfyExtension = type("ComfyExtension", (), {})
        comfy_api_latest.io = io_mod
        comfy_api_latest.ui = ui_mod
        comfy_api.latest = comfy_api_latest

        input_impl = types.ModuleType("comfy_api.latest._input_impl")
        video_types = types.ModuleType("comfy_api.latest._input_impl.video_types")
        video_types.set_video_color_properties = lambda *a, **k: None
        video_types.video_stream_color_space = lambda *a, **k: None
        input_impl.video_types = video_types

        comfy_exec = types.ModuleType("comfy_execution")
        comfy_exec_utils = types.ModuleType("comfy_execution.graph_utils")
        comfy_exec_utils.ExecutionBlocker = type("ExecutionBlocker", (), {})
        comfy_exec_utils.is_link = lambda v: isinstance(v, list) and len(v) == 2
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
        torch_nn = types.ModuleType("torch.nn")
        torch_nn_f = types.ModuleType("torch.nn.functional")
        torch_nn.functional = torch_nn_f
        torch_mod.nn = torch_nn

        numpy_mod = types.ModuleType("numpy")
        numpy_mod.array = lambda *a, **k: a[0] if a else None
        numpy_mod.float32 = float
        numpy_mod.uint8 = int
        numpy_mod.ndarray = object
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

        yaml_mod = types.ModuleType("yaml")
        yaml_mod.safe_load = lambda *a, **k: {}
        yaml_mod.YAMLError = type("YAMLError", (Exception,), {})

        for name, mod in (
            ("comfy_api", comfy_api),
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
        importlib.import_module("h3_continuity.timeline_node")
        cls.story_node = importlib.import_module("h3_continuity.story_node")
        cls.windows = importlib.import_module("h3_continuity.windows")
        cls.continuous_decode = importlib.import_module("h3_continuity.continuous_decode")
        cls.still_nodes = importlib.import_module("h3_continuity.still_nodes")
        cls.disk_cache = importlib.import_module("h3_continuity.disk_cache")
        cls.protection = importlib.import_module("h3_continuity.protection")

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

            # Updating a segment latent invalidates fingerprint.
            _touch_with_delta(os.path.join(folder, "seg_0001.safetensors"), b"latent-1-new")
            fp_seg_changed = H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp")
            self.assertNotEqual(fp_seg_changed, fp_run1)

            # Adding a new segment (with last_segment=0) invalidates fingerprint.
            self._make_sequence("seq_exp", 3)
            fp_seg_added = H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp")
            self.assertNotEqual(fp_seg_added, fp_seg_changed)

            # Linked, reserved suffix, or missing sequence/manifest returns NaN.
            self.assertTrue(math.isnan(H3C_ExportContinuousLatent.fingerprint_inputs(None)))
            self.assertTrue(math.isnan(H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", first_segment=None)))
            self.assertTrue(math.isnan(H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", output_suffix=None)))
            self.assertTrue(math.isnan(H3C_ExportContinuousLatent.fingerprint_inputs("seq_exp", output_suffix="_full")))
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


if __name__ == "__main__":
    unittest.main()
