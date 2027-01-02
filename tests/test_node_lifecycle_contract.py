"""25-node ComfyUI V3 lifecycle contract test suite.

Verifies schema discovery resilience (including missing comfy_extras.nodes_minimax_h3),
deprecation metadata, fingerprint exception safety, and preflight validate_inputs behavior
for every node registered in H3ContinuityExtension.get_node_list().

Runs both with a real ComfyUI checkout (via tests/run.mjs) and in standalone Python without
ComfyUI/torch installed by installing lightweight in-memory stubs when external modules are absent.
"""

import asyncio
import inspect
import json
import math
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

_SAVED_MODULES: dict[str, types.ModuleType | None] = {}
_SAVED_H3C: dict[str, types.ModuleType] = {}
_INSTALLED_STUBS: list[str] = []


def setUpModule() -> None:
    _install_comfy_stubs_if_needed()
    try:
        from h3_continuity import timeline_node as _timeline_node
        from h3_continuity.extension import H3ContinuityExtension as _ext
        from h3_continuity import (
            chunk_media_nodes as _chunk_media_nodes,
            continuous_decode as _continuous_decode,
            disk_cache as _disk_cache,
            minimax_image_nodes as _minimax_image_nodes,
            nodes as _core_nodes,
            ph3_image_nodes as _ph3_image_nodes,
            protection as _protection,
            scene_map as _scene_map,
            still_nodes as _still_nodes,
            story_node as _story_node,
            timeline_images as _timeline_images,
            validation as _validation,
            windows as _windows,
        )
    except Exception:
        tearDownModule()
        raise
    globals().update(
        H3ContinuityExtension=_ext,
        chunk_media_nodes=_chunk_media_nodes,
        continuous_decode=_continuous_decode,
        disk_cache=_disk_cache,
        minimax_image_nodes=_minimax_image_nodes,
        core_nodes=_core_nodes,
        ph3_image_nodes=_ph3_image_nodes,
        protection=_protection,
        scene_map=_scene_map,
        still_nodes=_still_nodes,
        story_node=_story_node,
        timeline_images=_timeline_images,
        timeline_node=_timeline_node,
        validation=_validation,
        windows=_windows,
    )


def tearDownModule() -> None:
    if _INSTALLED_STUBS or _SAVED_H3C:
        for name in list(sys.modules):
            if name == "h3_continuity" or name.startswith("h3_continuity."):
                sys.modules.pop(name, None)
        for name in reversed(_INSTALLED_STUBS):
            prev = _SAVED_MODULES.pop(name, None)
            if prev is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = prev
        _INSTALLED_STUBS.clear()
        _SAVED_MODULES.clear()
        sys.modules.update(_SAVED_H3C)
        _SAVED_H3C.clear()


def _is_real_module(name: str) -> bool:
    mod = sys.modules.get(name)
    return mod is not None and getattr(mod, "__file__", None) is not None


def _install_comfy_stubs_if_needed() -> None:
    """Install minimal stubs for ComfyUI/ML runtime dependencies when running in bare Python."""
    try:
        import comfy_api.latest as _cal

        if getattr(_cal, "__file__", None) is not None:
            return
    except ImportError:
        pass

    for name in list(sys.modules):
        if name == "h3_continuity" or name.startswith("h3_continuity."):
            _SAVED_H3C[name] = sys.modules.pop(name)

    def _register(name: str, module: types.ModuleType) -> types.ModuleType:
        if not _is_real_module(name):
            _SAVED_MODULES[name] = sys.modules.get(name)
            sys.modules[name] = module
            _INSTALLED_STUBS.append(name)
        return sys.modules[name]

    # --- torch stub (supports protection.py import-time matrix math) ---
    if not _is_real_module("torch"):
        class _DummyTensor:
            def __init__(self, data=None, dtype=None):
                self.data = data
                self.dtype = dtype
                self.T = self

            def __matmul__(self, other):
                return self

            def __add__(self, other):
                return self

            def __radd__(self, other):
                return self

            def __mul__(self, other):
                return self

            def __rmul__(self, other):
                return self

        torch_mod = types.ModuleType("torch")
        torch_mod.Tensor = _DummyTensor
        torch_mod.float32 = "float32"
        torch_mod.uint8 = "uint8"
        torch_mod.tensor = lambda data, dtype=None, device=None: _DummyTensor(data, dtype)
        torch_mod.eye = lambda n, dtype=None: _DummyTensor(n, dtype)
        torch_mod.zeros = lambda *shape, **kwargs: _DummyTensor(shape)
        torch_mod.linalg = types.SimpleNamespace(solve=lambda a, b: _DummyTensor())
        nn_mod = types.ModuleType("torch.nn")
        fn_mod = types.ModuleType("torch.nn.functional")
        nn_mod.functional = fn_mod
        torch_mod.nn = nn_mod
        _register("torch", torch_mod)
        _register("torch.nn", nn_mod)
        _register("torch.nn.functional", fn_mod)

    # --- numpy, av, safetensors, jsonschema stubs ---
    if not _is_real_module("numpy"):
        np_mod = types.ModuleType("numpy")
        np_mod.float32 = float
        np_mod.ndarray = object
        np_mod.array = lambda data, dtype=None: list(data)
        _register("numpy", np_mod)

    if not _is_real_module("av"):
        av_mod = types.ModuleType("av")
        av_mod.error = types.SimpleNamespace(FFmpegError=RuntimeError)
        _register("av", av_mod)

    if not _is_real_module("safetensors"):
        st_mod = types.ModuleType("safetensors")
        st_mod.safe_open = lambda *a, **kw: None
        st_mod.SafetensorError = type("SafetensorError", (Exception,), {})
        st_torch_mod = types.ModuleType("safetensors.torch")
        st_torch_mod.save_file = lambda *a, **kw: None
        _register("safetensors", st_mod)
        _register("safetensors.torch", st_torch_mod)

    if not _is_real_module("jsonschema"):
        js_mod = types.ModuleType("jsonschema")
        js_mod.validate = lambda *a, **kw: None
        _register("jsonschema", js_mod)

    if not _is_real_module("aiohttp"):
        aio_mod = types.ModuleType("aiohttp")
        aio_mod.ClientError = type("ClientError", (Exception,), {})
        aio_mod.web = types.SimpleNamespace(json_response=lambda *a, **kw: None)
        _register("aiohttp", aio_mod)

    if not _is_real_module("server"):
        srv_mod = types.ModuleType("server")
        srv_mod.PromptServer = types.SimpleNamespace(instance=None)
        _register("server", srv_mod)

    if not _is_real_module("yaml"):
        yaml_mod = types.ModuleType("yaml")
        yaml_mod.safe_load = lambda *a, **kw: {}
        _register("yaml", yaml_mod)

    # --- folder_paths, nodes, comfy, comfy_execution stubs ---
    if not _is_real_module("folder_paths"):
        fp_mod = types.ModuleType("folder_paths")
        fp_mod._output_dir = tempfile.gettempdir()
        fp_mod._input_dir = tempfile.gettempdir()
        fp_mod.get_output_directory = lambda: fp_mod._output_dir
        fp_mod.get_input_directory = lambda: fp_mod._input_dir
        fp_mod.get_temp_directory = lambda: tempfile.gettempdir()
        fp_mod.get_filename_list = lambda folder: []
        fp_mod.get_annotated_filepath = lambda name: os.path.join(fp_mod.get_input_directory(), name)
        fp_mod.is_within_directory = lambda root, path: (
            os.path.commonpath([os.path.realpath(root), os.path.realpath(path)]) == os.path.realpath(root)
        )
        _register("folder_paths", fp_mod)

    if not _is_real_module("nodes"):
        nodes_mod = types.ModuleType("nodes")
        nodes_mod.NODE_CLASS_MAPPINGS = {}
        nodes_mod.LoadImage = types.SimpleNamespace(IS_CHANGED=lambda path: path)
        _register("nodes", nodes_mod)

    if not _is_real_module("comfy"):
        comfy_mod = types.ModuleType("comfy")
        comfy_mod.__path__ = []
        mm_mod = types.ModuleType("comfy.model_management")
        nt_mod = types.ModuleType("comfy.nested_tensor")
        nt_mod.NestedTensor = type("NestedTensor", (), {})
        utils_mod = types.ModuleType("comfy.utils")
        comfy_mod.model_management = mm_mod
        comfy_mod.nested_tensor = nt_mod
        comfy_mod.utils = utils_mod
        _register("comfy", comfy_mod)
        _register("comfy.model_management", mm_mod)
        _register("comfy.nested_tensor", nt_mod)
        _register("comfy.utils", utils_mod)

    if not _is_real_module("comfy_extras"):
        ce_pkg = types.ModuleType("comfy_extras")
        ce_pkg.__path__ = []
        na_mod = types.ModuleType("comfy_extras.nodes_audio")
        na_mod.load = lambda *a, **kw: None
        ce_pkg.nodes_audio = na_mod
        _register("comfy_extras", ce_pkg)
        _register("comfy_extras.nodes_audio", na_mod)

    if not _is_real_module("comfy_execution"):
        ce_mod = types.ModuleType("comfy_execution")
        gu_mod = types.ModuleType("comfy_execution.graph_utils")
        gu_mod.GraphBuilder = type("GraphBuilder", (), {})
        gu_mod.ExecutionBlocker = type("ExecutionBlocker", (), {"__init__": lambda self, v=None: None})
        gu_mod.is_link = lambda v: isinstance(v, list) and len(v) == 2
        ce_mod.graph_utils = gu_mod
        _register("comfy_execution", ce_mod)
        _register("comfy_execution.graph_utils", gu_mod)

    # --- comfy_api.latest stub ---
    class _Port:
        def __init__(self, kind, id=None, **kwargs):
            self.kind = kind
            self.id = id
            for k, v in kwargs.items():
                setattr(self, k, v)

    class _TypeFactory:
        def __init__(self, kind):
            self.kind = kind

        def Input(self, id, **kwargs):
            return _Port(self.kind, id=id, **kwargs)

        def Output(self, id=None, **kwargs):
            return _Port(self.kind, id=id, **kwargs)

    class _Autogrow:
        @staticmethod
        def Input(id, **kwargs):
            return _Port("AUTOGROW", id=id, **kwargs)

        @staticmethod
        def TemplateNames(template, **kwargs):
            return ("TemplateNames", template, kwargs)

        @staticmethod
        def TemplatePrefix(template, **kwargs):
            return ("TemplatePrefix", template, kwargs)

    class _Schema:
        def __init__(
            self,
            node_id,
            display_name="",
            category="",
            description="",
            inputs=None,
            outputs=None,
            hidden=None,
            is_deprecated=False,
            is_output_node=False,
            is_dev_only=False,
            enable_expand=False,
            **kwargs,
        ):
            self.node_id = node_id
            self.display_name = display_name
            self.category = category
            self.description = description
            self.inputs = list(inputs or [])
            self.outputs = list(outputs or [])
            self.hidden = list(hidden or [])
            self.is_deprecated = is_deprecated
            self.is_output_node = is_output_node
            self.is_dev_only = is_dev_only
            self.enable_expand = enable_expand

    class _NodeOutput:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.result = args
            for k, v in kwargs.items():
                setattr(self, k, v)

    class _ComfyNode:
        pass

    class _ComfyExtension:
        pass

    io_ns = types.SimpleNamespace(
        ComfyNode=_ComfyNode,
        Schema=_Schema,
        NodeOutput=_NodeOutput,
        Custom=lambda name: _TypeFactory(name),
        String=_TypeFactory("STRING"),
        Int=_TypeFactory("INT"),
        Float=_TypeFactory("FLOAT"),
        Boolean=_TypeFactory("BOOLEAN"),
        Combo=_TypeFactory("COMBO"),
        Image=_TypeFactory("IMAGE"),
        Audio=_TypeFactory("AUDIO"),
        Latent=_TypeFactory("LATENT"),
        Conditioning=_TypeFactory("CONDITIONING"),
        Model=_TypeFactory("MODEL"),
        Clip=_TypeFactory("CLIP"),
        Vae=_TypeFactory("VAE"),
        Sigmas=_TypeFactory("SIGMAS"),
        AnyType=_TypeFactory("*"),
        Autogrow=_Autogrow,
        Hidden=types.SimpleNamespace(
            extra_pnginfo="extra_pnginfo",
            prompt="prompt",
            unique_id="unique_id",
            dynprompt="dynprompt",
            execution_list="execution_list",
        ),
    )
    ui_ns = types.SimpleNamespace(PreviewText=lambda text: {"text": [text]})

    ca_mod = types.ModuleType("comfy_api")
    ca_latest = types.ModuleType("comfy_api.latest")
    ca_latest.ComfyExtension = _ComfyExtension
    ca_latest.io = io_ns
    ca_latest.ui = ui_ns
    ca_input_impl = types.ModuleType("comfy_api.latest._input_impl")
    ca_video_types = types.ModuleType("comfy_api.latest._input_impl.video_types")
    ca_video_types.set_video_color_properties = lambda *a, **kw: None
    ca_video_types.video_stream_color_space = lambda *a, **kw: None
    ca_mod.latest = ca_latest
    _register("comfy_api", ca_mod)
    _register("comfy_api.latest", ca_latest)
    _register("comfy_api.latest._input_impl", ca_input_impl)
    _register("comfy_api.latest._input_impl.video_types", ca_video_types)


EXPECTED_DEPRECATED = frozenset({"H3C_Sequence", "H3C_Continue", "H3C_Story"})
LINKED_ONLY_OR_SHIM = frozenset({"H3C_Story"})
RUNTIME_ONLY_DEFAULTS = frozenset({"H3C_ChunkMediaSource"})
SCALAR_WIDGET_KINDS = frozenset({"INT", "FLOAT", "COMBO"})


def _schema_defaults(schema) -> dict:
    """Build a kwargs dict of static schema defaults for both _Port stubs and real comfy_api.latest.io inputs."""
    defaults = {}
    for inp in schema.inputs:
        default = getattr(inp, "default", None)
        if default is not None:
            defaults[inp.id] = default
        else:
            options = getattr(inp, "options", None)
            if isinstance(options, (list, tuple)) and options:
                defaults[inp.id] = options[0]
    return defaults


def _schema_input_kind(inp) -> str | None:
    """Return the normalized ComfyUI input type name for both _Port stubs and real comfy_api.latest.io inputs."""
    for attr in ("kind", "io_type"):
        val = getattr(inp, attr, None)
        if isinstance(val, str) and val:
            return val.upper()
        if hasattr(val, "value") and isinstance(val.value, str) and val.value:
            return val.value.upper()
    get_io_type = getattr(inp, "get_io_type", None)
    if callable(get_io_type):
        val = get_io_type()
        if isinstance(val, str) and val:
            return val.upper()
        if hasattr(val, "value") and isinstance(val.value, str) and val.value:
            return val.value.upper()
    return None

MINIMAX_FILES = {
    "diffusion_models": ["minimax_h3_image_pruned_w4a8.safetensors"],
    "text_encoders": ["qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", "qwen3.5_9b_w4a8_gptq.safetensors"],
    "vae": ["minimax_h3_image_vae_fp16.safetensors"],
}
PH3_FILES = {
    "diffusion_models": ["p-h3-image_int8_convrot.safetensors"],
    "text_encoders": ["p-h3-image_text_encoder_bf16.safetensors", "p-h3-image_prompt_upsampler_bf16.safetensors"],
    "vae": ["p-h3-image_vae_int8_convrot.safetensors"],
}


def _registered_nodes():
    return asyncio.run(H3ContinuityExtension().get_node_list())


class SharedValidationHelperTest(unittest.TestCase):
    def test_first_error_and_safe_fingerprint(self):
        self.assertIs(validation.first_error(None, None), True)
        self.assertEqual(validation.first_error(None, "bad input", "later"), "bad input")
        self.assertEqual(validation.safe_fingerprint(lambda x: x + 1, 2), 3)
        for exc in (ValueError("bad"), OSError("missing"), TypeError("wrong")):
            result = validation.safe_fingerprint(mock.Mock(side_effect=exc))
            self.assertTrue(math.isnan(result))

    def test_numeric_and_range_validators(self):
        self.assertIsNone(validation.validate_int_range(None, label="n", min_value=1))
        self.assertIsNotNone(validation.validate_int_range(True, label="n", min_value=0))
        self.assertIsNotNone(validation.validate_float_range(float("nan"), label="x", min_value=0.0))
        self.assertIsNotNone(validation.validate_float_range(float("inf"), label="x", min_value=0.0))
        self.assertIsNotNone(validation.validate_float_range(False, label="x", min_value=0.0))
        self.assertIsNone(validation.validate_dimension(1024, label="width", min_value=256, max_value=8192, multiple=32))
        self.assertIsNotNone(validation.validate_dimension(1000, label="width", min_value=256, max_value=8192, multiple=32))
        self.assertIsNone(validation.validate_frame_range(0, 24))
        self.assertIsNotNone(validation.validate_frame_range(24, 24))
        self.assertIsNone(validation.validate_segment_range(1, 0))
        self.assertIsNone(validation.validate_segment_range(2, 5))
        self.assertIsNotNone(validation.validate_segment_range(5, 2))
        choose_stub = mock.Mock(side_effect=lambda component, name: name if name == "ok.safetensors" else (_ for _ in ()).throw(ValueError("missing")))
        self.assertIsNone(validation.validate_model_file("(none installed)", choose_stub, "vae", allow_placeholders=("(none installed)",)))
        self.assertIsNotNone(validation.validate_model_file("unknown.safetensors", choose_stub, "vae", allow_placeholders=("(none installed)",)))
        self.assertIsNotNone(validation.validate_model_file("   ", choose_stub, "vae", allow_placeholders=("(none installed)",)))


class NodeLifecycleContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node_classes = _registered_nodes()
        cls.by_name = {node_cls.__name__: node_cls for node_cls in cls.node_classes}

    def test_all_29_nodes_are_registered(self):
        self.assertEqual(len(self.node_classes), 29)
        self.assertEqual(len(self.by_name), 29)

    def test_every_node_define_schema_succeeds_without_nodes_minimax_h3(self):
        with mock.patch("h3_continuity.conditioning._core", side_effect=ImportError("no nodes_minimax_h3")):
            for node_cls in self.node_classes:
                with self.subTest(node=node_cls.__name__):
                    schema = node_cls.define_schema()
                    self.assertIsNotNone(schema)
                    self.assertTrue(isinstance(schema.node_id, str) and schema.node_id)

    def test_still_conditioning_schema_fallback_and_native_paths(self):
        with mock.patch("h3_continuity.conditioning._core", side_effect=ImportError("missing")):
            fallback_schema = still_nodes.H3C_StillConditioning.define_schema()
        input_ids = [inp.id for inp in fallback_schema.inputs]
        self.assertEqual(fallback_schema.node_id, "H3C_StillConditioning")
        self.assertIn("source_pin", input_ids)
        for expected in ("clip", "prompt", "width", "height", "length", "ref_image_size", "vae", "audio_vae"):
            self.assertIn(expected, input_ids)

        fake_native_input = mock.Mock(id="native_marker")
        fake_core = mock.Mock()
        fake_core.MiniMaxH3ReferenceToVideo.define_schema.return_value = mock.Mock(inputs=[fake_native_input])
        with mock.patch("h3_continuity.conditioning._core", return_value=fake_core):
            native_schema = still_nodes.H3C_StillConditioning.define_schema()
        self.assertEqual([inp.id for inp in native_schema.inputs], ["native_marker", "source_pin"])

    def test_deprecation_flags_match_contract(self):
        with mock.patch("h3_continuity.conditioning._core", side_effect=ImportError("missing")):
            for node_cls in self.node_classes:
                schema = node_cls.define_schema()
                is_dep = bool(getattr(schema, "is_deprecated", False))
                with self.subTest(node=node_cls.__name__):
                    if node_cls.__name__ in EXPECTED_DEPRECATED:
                        self.assertTrue(is_dep, f"{node_cls.__name__} must set is_deprecated=True")
                    else:
                        self.assertFalse(is_dep, f"{node_cls.__name__} should not be marked deprecated")

        # H3C_Story remains a no-op compatibility shim so saved workflows continue to load.
        out = story_node.H3C_Story.execute(
            idea="", base_url="", model="", pictures=True, scope=story_node.SCOPES[0], state="{}"
        )
        self.assertIsNone(out.args[0])

    def test_fingerprint_inputs_never_raise_on_malformed_or_missing_inputs(self):
        # H3C_Timeline
        for call in (
            dict(name=None, timeline="{"),
            dict(name="../bad", timeline="{}"),
            dict(name="valid_seq", timeline="{not valid json"),
        ):
            res = timeline_node.H3C_Timeline.fingerprint_inputs(**call)
            self.assertTrue(math.isnan(res), f"H3C_Timeline.fingerprint_inputs({call}) should return NaN, got {res!r}")

        with mock.patch("h3_continuity.timeline.is_loop_enabled", return_value=True):
            res = timeline_node.H3C_Timeline.fingerprint_inputs(
                name="valid_seq", timeline='{"version": 1, "boxes": []}', context_frames="bad"
            )
            self.assertTrue(math.isnan(res), f"Expected NaN on bad context_frames, got {res!r}")

        # H3C_TimelineImage
        for call in (
            dict(picture=None, timeline="{}"),
            dict(picture=1, timeline="{not valid json", box=1, frame=0, context_frames="39"),
            dict(picture=1, timeline='{"version": 1, "boxes": [{"id": "b1", "frames": 124, "prompt": "@image1", "seed": 1}]}',
                 box=1, frame=0, context_frames="not_an_int"),
        ):
            res = timeline_images.H3C_TimelineImage.fingerprint_inputs(**call)
            self.assertTrue(math.isnan(res), f"H3C_TimelineImage.fingerprint_inputs({call}) should return NaN, got {res!r}")

        with mock.patch("h3_continuity.timeline_images.source", return_value=("image1", None, {"filename": "missing.png", "type": "input"})), \
             mock.patch("h3_continuity.reference_replacements.file_path", side_effect=ValueError("missing file")):
            res = timeline_images.H3C_TimelineImage.fingerprint_inputs(1, "{}", 1, 0, "39")
            self.assertTrue(math.isnan(res))

        # H3C_ChunkMediaSource
        res = chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs("../bad", "../missing.mp4", 0, 24)
        self.assertTrue(math.isnan(res))

        # H3C_Sequence
        self.assertTrue(math.isnan(core_nodes.H3C_Sequence.fingerprint_inputs(None, -1)))
        self.assertTrue(math.isnan(core_nodes.H3C_Sequence.fingerprint_inputs("../bad", -1)))

        # H3C_SceneMap (returns NaN when image is omitted, deterministic JSON string when image is explicit,
        # or NaN on unserializable input)
        sm_omitted = scene_map.H3C_SceneMap.fingerprint_inputs(layout="{}", megapixels=1.0)
        self.assertTrue(math.isnan(sm_omitted))
        sm_empty = scene_map.H3C_SceneMap.fingerprint_inputs(image="", layout="{}", megapixels=1.0)
        self.assertIsInstance(sm_empty, str)
        self.assertEqual(json.loads(sm_empty), ["", None, "{}", 1.0])
        self.assertEqual(
            sm_empty,
            scene_map.H3C_SceneMap.fingerprint_inputs(image="", layout="{}", megapixels=1.0, _extra_kwarg="x"),
        )
        sm_res = scene_map.H3C_SceneMap.fingerprint_inputs(image="missing.png", layout="{", megapixels=1.0)
        self.assertIsInstance(sm_res, str)
        sm_nan = scene_map.H3C_SceneMap.fingerprint_inputs(image="", layout=object(), megapixels=1.0)
        self.assertTrue(math.isnan(sm_nan))

        # Omitted linked inputs must return NaN across disk-reading nodes
        self.assertTrue(math.isnan(timeline_node.H3C_Timeline.fingerprint_inputs(name="valid_seq")))
        self.assertTrue(math.isnan(timeline_node.H3C_Timeline.fingerprint_inputs(timeline="{}")))
        self.assertTrue(math.isnan(core_nodes.H3C_Sequence.fingerprint_inputs(name="valid_seq")))
        self.assertTrue(math.isnan(core_nodes.H3C_Sequence.fingerprint_inputs(continue_from=-1)))
        self.assertTrue(math.isnan(timeline_images.H3C_TimelineImage.fingerprint_inputs(picture=1)))
        self.assertTrue(math.isnan(timeline_images.H3C_TimelineImage.fingerprint_inputs(timeline="{}")))

        with tempfile.TemporaryDirectory() as tmp:
            seq_dir = os.path.join(tmp, "demo")
            os.makedirs(seq_dir, exist_ok=True)
            with open(os.path.join(seq_dir, "clip.mp4"), "wb") as handle:
                handle.write(b"0")
            with mock.patch("h3_continuity.nodes.sequences_root", return_value=tmp):
                self.assertTrue(math.isnan(
                    chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
                        video_file="clip.mp4", start_frame=0, end_frame=24, audio_file="",
                    )
                ))
                self.assertTrue(math.isnan(
                    chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
                        sequence="demo", start_frame=0, end_frame=24, audio_file="",
                    )
                ))
                self.assertTrue(math.isnan(
                    chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
                        sequence="demo", video_file="clip.mp4", start_frame=0, end_frame=24, audio_file=None,
                    )
                ))
                omitted_audio_fp = chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
                    sequence="demo", video_file="clip.mp4", start_frame=0, end_frame=24,
                )
                literal_fp = chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
                    sequence="demo", video_file="clip.mp4", start_frame=0, end_frame=24, audio_file="",
                )
                self.assertIsInstance(omitted_audio_fp, tuple)
                self.assertEqual(omitted_audio_fp, literal_fp)
                self.assertEqual(
                    literal_fp,
                    chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
                        sequence="demo", video_file="clip.mp4", start_frame=0, end_frame=24, audio_file="",
                        _extra_kwarg="x",
                    ),
                )

    def test_all_lifecycle_hooks_accept_optional_subsets_and_extra_kwargs(self):
        fingerprinted_nodes = []
        lazy_nodes = []
        with mock.patch("h3_continuity.conditioning._core", side_effect=ImportError("missing")):
            for node_cls in self.node_classes:
                name = node_cls.__name__
                schema = node_cls.define_schema()
                schema_input_ids = [inp.id for inp in schema.inputs]

                if "fingerprint_inputs" in node_cls.__dict__:
                    fingerprinted_nodes.append(name)
                    with self.subTest(node=name, hook="fingerprint_inputs"):
                        sig = inspect.signature(node_cls.fingerprint_inputs)
                        has_var_kw = any(
                            p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                        )
                        self.assertTrue(
                            has_var_kw,
                            f"{name}.fingerprint_inputs must accept **kwargs",
                        )
                        required = [
                            p.name
                            for p in sig.parameters.values()
                            if p.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
                            and p.default is inspect.Parameter.empty
                        ]
                        self.assertEqual(
                            required,
                            [],
                            f"{name}.fingerprint_inputs must not have required parameters: {required}",
                        )
                        node_cls.fingerprint_inputs()
                        node_cls.fingerprint_inputs(_extra_kwarg="x")
                        subset_names = {
                            p.name
                            for p in sig.parameters.values()
                            if p.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
                        } | set(schema_input_ids)
                        for param_name in sorted(subset_names):
                            node_cls.fingerprint_inputs(**{param_name: None})

                if "check_lazy_status" in node_cls.__dict__:
                    lazy_nodes.append(name)
                    with self.subTest(node=name, hook="check_lazy_status"):
                        sig = inspect.signature(node_cls.check_lazy_status)
                        has_var_kw = any(
                            p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                        )
                        self.assertTrue(
                            has_var_kw,
                            f"{name}.check_lazy_status must accept **kwargs",
                        )
                        required = [
                            p.name
                            for p in sig.parameters.values()
                            if p.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
                            and p.default is inspect.Parameter.empty
                        ]
                        self.assertEqual(
                            required,
                            [],
                            f"{name}.check_lazy_status must not have required parameters: {required}",
                        )
                        self.assertIsInstance(node_cls.check_lazy_status(), list)
                        self.assertIsInstance(node_cls.check_lazy_status(_extra_kwarg="x"), list)
                        subset_names = {
                            p.name
                            for p in sig.parameters.values()
                            if p.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
                        } | set(schema_input_ids)
                        for param_name in sorted(subset_names):
                            self.assertIsInstance(node_cls.check_lazy_status(**{param_name: None}), list)

        self.assertGreaterEqual(len(fingerprinted_nodes), 12)
        self.assertGreaterEqual(len(lazy_nodes), 5)

    def test_all_input_accepting_nodes_implement_validate_inputs_and_skip_omitted_linked_inputs(self):
        for node_cls in self.node_classes:
            name = node_cls.__name__
            if name in LINKED_ONLY_OR_SHIM:
                continue
            with self.subTest(node=name):
                self.assertIn("validate_inputs", node_cls.__dict__, f"{name} must implement validate_inputs")
                sig = inspect.signature(node_cls.validate_inputs)
                has_var_kw = any(
                    p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                )
                self.assertTrue(
                    has_var_kw,
                    f"{name}.validate_inputs must accept **kwargs",
                )
                self.assertIs(node_cls.validate_inputs(), True, f"{name}.validate_inputs() must accept omitted/linked inputs")
                self.assertIs(
                    node_cls.validate_inputs(_extra_kwarg="x"),
                    True,
                    f"{name}.validate_inputs(_extra_kwarg='x') must accept extra kwargs",
                )
                schema = node_cls.define_schema()
                params = set(sig.parameters)
                missing = [
                    inp.id
                    for inp in schema.inputs
                    if _schema_input_kind(inp) in SCALAR_WIDGET_KINDS and inp.id not in params
                ]
                self.assertEqual(
                    missing,
                    [],
                    f"{name}.validate_inputs is missing INT/FLOAT/COMBO schema parameters: {missing}",
                )

    def test_all_lazy_valid_nodes_pass_validate_inputs_with_schema_defaults(self):
        self.assertTrue(RUNTIME_ONLY_DEFAULTS.issubset(self.by_name))
        with mock.patch("folder_paths.get_filename_list", lambda folder: []):
            for node_cls in self.node_classes:
                name = node_cls.__name__
                if name in LINKED_ONLY_OR_SHIM:
                    continue
                schema = node_cls.define_schema()
                defaults = _schema_defaults(schema)
                with self.subTest(node=name, state="defaults"):
                    if name in RUNTIME_ONLY_DEFAULTS:
                        self._assert_invalid(node_cls, **defaults)
                    else:
                        self._assert_valid(node_cls, **defaults)

        # Explicitly verify both still nodes with MISSING placeholders and with installed models.
        still_cases = (
            (ph3_image_nodes.H3C_PH3ImageStill, ph3_image_nodes.MISSING, PH3_FILES),
            (minimax_image_nodes.H3C_MiniMaxH3ImageStill, minimax_image_nodes.MISSING, MINIMAX_FILES),
        )
        for node_cls, missing_placeholder, installed_files in still_cases:
            with self.subTest(node=node_cls.__name__, state="missing_models"):
                with mock.patch("folder_paths.get_filename_list", lambda folder: []):
                    defaults = _schema_defaults(node_cls.define_schema())
                    self.assertEqual(defaults["prompt"], "")
                    for key in ("diffusion_model", "text_encoder", "vae"):
                        self.assertEqual(defaults[key], missing_placeholder)
                    self._assert_valid(node_cls, **defaults)

            with self.subTest(node=node_cls.__name__, state="installed_models"):
                with mock.patch("folder_paths.get_filename_list", lambda folder, files=installed_files: files.get(folder, [])):
                    defaults = _schema_defaults(node_cls.define_schema())
                    self.assertEqual(defaults["prompt"], "")
                    for key in ("diffusion_model", "text_encoder", "vae"):
                        self.assertNotEqual(defaults[key], missing_placeholder)
                    self._assert_valid(node_cls, **defaults)

    def _assert_valid(self, node_cls, **kwargs):
        result = node_cls.validate_inputs(**kwargs)
        self.assertIs(result, True, f"{node_cls.__name__}.validate_inputs({kwargs}) expected True, got {result!r}")

    def _assert_invalid(self, node_cls, **kwargs):
        result = node_cls.validate_inputs(**kwargs)
        self.assertIsInstance(result, str, f"{node_cls.__name__}.validate_inputs({kwargs}) expected error str, got {result!r}")
        self.assertTrue(result.strip(), f"{node_cls.__name__}.validate_inputs({kwargs}) returned empty error str")

    def test_minimax_image_nodes_validate_inputs(self):
        with mock.patch("folder_paths.get_filename_list", lambda folder: MINIMAX_FILES.get(folder, [])):
            valid = dict(
                diffusion_model=MINIMAX_FILES["diffusion_models"][0],
                text_encoder=MINIMAX_FILES["text_encoders"][0],
                vae=MINIMAX_FILES["vae"][0],
                prompt="A sunlit studio.",
                seed=42,
                width=2048,
                height=2048,
                megapixels=0.0,
                prompt_enhancer="off",
            )
            self._assert_valid(minimax_image_nodes.H3C_MiniMaxH3ImageStill, **valid)
            self._assert_valid(minimax_image_nodes.H3C_MiniMaxH3ImageStill, **{**valid, "prompt": ""})
            self._assert_valid(minimax_image_nodes.H3C_MiniMaxH3ImageStill, **{**valid, "prompt": "   "})
            self._assert_valid(
                minimax_image_nodes.H3C_MiniMaxH3ImageStill,
                **{
                    **valid,
                    "diffusion_model": minimax_image_nodes.MISSING,
                    "text_encoder": minimax_image_nodes.MISSING,
                    "vae": minimax_image_nodes.MISSING,
                    "prompt": "",
                },
            )
            self._assert_valid(minimax_image_nodes.H3C_MiniMaxH3ImageStill, **{**valid, "prompt_enhancer": "auto"})
            self._assert_valid(minimax_image_nodes.H3C_MiniMaxH3ImageStill, **{**valid, "width": 1000, "height": 500, "megapixels": 4.0})
            self._assert_invalid(minimax_image_nodes.H3C_MiniMaxH3ImageStill, **{**valid, "diffusion_model": "missing.safetensors"})
            self._assert_invalid(minimax_image_nodes.H3C_MiniMaxH3ImageStill, **{**valid, "width": 1000})
            self._assert_invalid(minimax_image_nodes.H3C_MiniMaxH3ImageStill, **{**valid, "prompt": 123})
            self._assert_invalid(minimax_image_nodes.H3C_MiniMaxH3ImageStill, **{**valid, "megapixels": -1.0})
            self._assert_invalid(minimax_image_nodes.H3C_MiniMaxH3ImageStill, **{**valid, "prompt_enhancer": "missing_qwen.safetensors"})

            # Direct execute() still rejects empty/whitespace prompts and MISSING models before building a graph.
            with mock.patch("nodes.NODE_CLASS_MAPPINGS", {"MiniMaxH3ImageConditioning": object}), \
                 mock.patch.object(minimax_image_nodes, "GraphBuilder", side_effect=AssertionError("must not build graph")):
                for bad_prompt in ("", "   "):
                    with self.assertRaisesRegex(ValueError, "MiniMax H3 Image needs a prompt"):
                        minimax_image_nodes.H3C_MiniMaxH3ImageStill.execute(
                            diffusion_model=valid["diffusion_model"],
                            text_encoder=valid["text_encoder"],
                            vae=valid["vae"],
                            prompt=bad_prompt,
                            instruction="",
                            seed=42,
                            width=2048,
                            height=2048,
                        )
                with self.assertRaisesRegex(ValueError, "is not installed"):
                    minimax_image_nodes.H3C_MiniMaxH3ImageStill.execute(
                        diffusion_model=minimax_image_nodes.MISSING,
                        text_encoder=valid["text_encoder"],
                        vae=valid["vae"],
                        prompt="A sunlit studio.",
                        instruction="",
                        seed=42,
                        width=2048,
                        height=2048,
                    )

        self._assert_valid(minimax_image_nodes.H3C_MiniMaxPromptCaption, text='{"expanded_caption": "ok"}')
        self._assert_invalid(minimax_image_nodes.H3C_MiniMaxPromptCaption, text="   ")

    def test_ph3_image_nodes_validate_inputs(self):
        with mock.patch("folder_paths.get_filename_list", lambda folder: PH3_FILES.get(folder, [])):
            valid = dict(
                diffusion_model=PH3_FILES["diffusion_models"][0],
                text_encoder=PH3_FILES["text_encoders"][0],
                vae=PH3_FILES["vae"][0],
                prompt="A quiet street.",
                seed=1,
                width=3872,
                height=2176,
                prompt_upsampler="off",
                studio_resolution="8 MP",
            )
            self._assert_valid(ph3_image_nodes.H3C_PH3ImageStill, **valid)
            self._assert_valid(ph3_image_nodes.H3C_PH3ImageStill, **{**valid, "prompt": ""})
            self._assert_valid(ph3_image_nodes.H3C_PH3ImageStill, **{**valid, "prompt": "   "})
            self._assert_valid(
                ph3_image_nodes.H3C_PH3ImageStill,
                **{
                    **valid,
                    "diffusion_model": ph3_image_nodes.MISSING,
                    "text_encoder": ph3_image_nodes.MISSING,
                    "vae": ph3_image_nodes.MISSING,
                    "prompt": "",
                },
            )
            self._assert_invalid(ph3_image_nodes.H3C_PH3ImageStill, **{**valid, "vae": "wrong_vae.safetensors"})
            self._assert_invalid(ph3_image_nodes.H3C_PH3ImageStill, **{**valid, "height": 1000})
            self._assert_invalid(ph3_image_nodes.H3C_PH3ImageStill, **{**valid, "prompt": 123})
            self._assert_invalid(ph3_image_nodes.H3C_PH3ImageStill, **{**valid, "prompt_upsampler": "missing.safetensors"})
            self._assert_invalid(ph3_image_nodes.H3C_PH3ImageStill, **{**valid, "studio_resolution": "99 MP"})
            self._assert_invalid(
                ph3_image_nodes.H3C_PH3ImageStill,
                **{**valid, "prompt_upsampler": PH3_FILES["text_encoders"][1], "images": {"image_1": object()}},
            )

            # Direct execute() still rejects empty/whitespace prompts and MISSING models before building a graph.
            with mock.patch("nodes.NODE_CLASS_MAPPINGS", {"PH3ImageConditioning": object, "MiniMaxH3SigmaShift": object}), \
                 mock.patch.object(ph3_image_nodes, "build", side_effect=AssertionError("must not build graph")):
                for bad_prompt in ("", "   "):
                    with self.assertRaisesRegex(ValueError, "P-H3-Image needs a prompt"):
                        ph3_image_nodes.H3C_PH3ImageStill.execute(
                            diffusion_model=valid["diffusion_model"],
                            text_encoder=valid["text_encoder"],
                            vae=valid["vae"],
                            prompt=bad_prompt,
                            instruction="",
                            seed=1,
                            width=3872,
                            height=2176,
                        )
                with self.assertRaisesRegex(ValueError, "P-H3-Image diffusion model is missing"):
                    ph3_image_nodes.H3C_PH3ImageStill.execute(
                        diffusion_model=ph3_image_nodes.MISSING,
                        text_encoder=valid["text_encoder"],
                        vae=valid["vae"],
                        prompt="A quiet street.",
                        instruction="",
                        seed=1,
                        width=3872,
                        height=2176,
                    )

        self._assert_valid(ph3_image_nodes.H3C_PH3StillSize, width=1024, height=576, resolution="8 MP")
        self._assert_invalid(ph3_image_nodes.H3C_PH3StillSize, width=1000, height=576, resolution="8 MP")
        self._assert_invalid(ph3_image_nodes.H3C_PH3StillSize, width=1024, height=576, resolution="unknown")

    def test_chunk_media_source_validate_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            seq_dir = os.path.join(tmp, "demo")
            os.makedirs(seq_dir, exist_ok=True)
            with open(os.path.join(seq_dir, "clip.mp4"), "wb") as handle:
                handle.write(b"0")
            with mock.patch("h3_continuity.nodes.sequences_root", return_value=tmp):
                self._assert_valid(
                    chunk_media_nodes.H3C_ChunkMediaSource,
                    sequence="demo", video_file="clip.mp4", start_frame=0, end_frame=24, fps=24, max_audio_seconds=0.0,
                )
                self._assert_invalid(
                    chunk_media_nodes.H3C_ChunkMediaSource,
                    sequence="demo", video_file="clip.mp4", start_frame=24, end_frame=24,
                )
                self._assert_invalid(
                    chunk_media_nodes.H3C_ChunkMediaSource,
                    sequence="demo", video_file="missing.mp4", start_frame=0, end_frame=24,
                )
                self._assert_invalid(
                    chunk_media_nodes.H3C_ChunkMediaSource,
                    sequence="demo", video_file="../escape.mp4", start_frame=0, end_frame=24,
                )
                self._assert_invalid(
                    chunk_media_nodes.H3C_ChunkMediaSource,
                    sequence="demo", video_file="clip.mp4", start_frame=0, end_frame=24, fps=0,
                )
                self._assert_invalid(
                    chunk_media_nodes.H3C_ChunkMediaSource,
                    sequence="demo", video_file="clip.mp4", start_frame=0, end_frame=24, max_audio_seconds=-1.0,
                )
                self._assert_valid(
                    chunk_media_nodes.H3C_ChunkMediaSource,
                    sequence="demo", video_file="clip.mp4", start_frame=0, end_frame=24, annotations_json="",
                )
                valid_annotations = json.dumps([
                    {
                        "id": 1,
                        "intent": "change",
                        "note": "remove duplicate",
                        "keyframes": [{"frame": 4, "bbox": [0.1, 0.2, 0.3, 0.4], "visible": True}],
                    }
                ])
                self._assert_valid(
                    chunk_media_nodes.H3C_ChunkMediaSource,
                    sequence="demo", video_file="clip.mp4", start_frame=0, end_frame=24, annotations_json=valid_annotations,
                )
                self._assert_invalid(
                    chunk_media_nodes.H3C_ChunkMediaSource,
                    sequence="demo", video_file="clip.mp4", start_frame=0, end_frame=24, annotations_json="{not valid json",
                )
                self._assert_invalid(
                    chunk_media_nodes.H3C_ChunkMediaSource,
                    sequence="demo", video_file="clip.mp4", start_frame=0, end_frame=24, annotations_json='{"not": "a list"}',
                )
                self._assert_invalid(
                    chunk_media_nodes.H3C_ChunkMediaSource,
                    sequence="demo", video_file="clip.mp4", start_frame=0, end_frame=24, annotations_json=123,
                )
                out_of_range_annotations = json.dumps([
                    {"id": 1, "intent": "change", "keyframes": [{"frame": 30, "bbox": [0.1, 0.2, 0.3, 0.4], "visible": True}]}
                ])
                self._assert_invalid(
                    chunk_media_nodes.H3C_ChunkMediaSource,
                    sequence="demo", video_file="clip.mp4", start_frame=0, end_frame=24, annotations_json=out_of_range_annotations,
                )

    def test_timeline_and_timeline_image_validate_inputs(self):
        valid_tl = json.dumps({"version": 1, "prompt": "", "boxes": [{"id": "b1", "frames": 124, "prompt": "Hi", "seed": 1}]})
        self._assert_valid(
            timeline_node.H3C_Timeline,
            name="demo", width=1344, height=768, context_frames="39", ref_image_size="match",
            timeline=valid_tl, audio_context_frames=0, trigger_words="",
        )
        self._assert_valid(
            timeline_node.H3C_Timeline,
            name="demo", width=1344, height=768, context_frames="39", ref_image_size="match",
            timeline=valid_tl, audio_context_frames=0, trigger_words="watercolor_fx, ink_outline",
        )
        self._assert_invalid(timeline_node.H3C_Timeline, name="../bad")
        self._assert_invalid(timeline_node.H3C_Timeline, width=1000)
        self._assert_invalid(timeline_node.H3C_Timeline, context_frames="999")
        self._assert_invalid(timeline_node.H3C_Timeline, ref_image_size="stretch")
        self._assert_invalid(timeline_node.H3C_Timeline, audio_context_frames=-5)
        self._assert_invalid(timeline_node.H3C_Timeline, trigger_words=123)
        self._assert_invalid(timeline_node.H3C_Timeline, timeline="{broken")
        self._assert_invalid(timeline_node.H3C_Timeline, timeline='{"version": 1, "boxes": [], "unfreeze_ending": true}')

        self._assert_valid(
            timeline_images.H3C_TimelineImage,
            picture=1, timeline=valid_tl, box=1, frame=0, context_frames="39",
        )
        self._assert_invalid(timeline_images.H3C_TimelineImage, picture=0)
        self._assert_invalid(timeline_images.H3C_TimelineImage, box=0)
        self._assert_invalid(timeline_images.H3C_TimelineImage, frame=-1)
        self._assert_invalid(timeline_images.H3C_TimelineImage, context_frames="12")
        self._assert_invalid(timeline_images.H3C_TimelineImage, timeline="{broken")

    def test_remaining_nodes_validate_inputs(self):
        # Still nodes
        self._assert_valid(still_nodes.H3C_StillRecipe, bindings="{}")
        self._assert_invalid(still_nodes.H3C_StillRecipe, bindings="[]")
        self._assert_valid(
            still_nodes.H3C_StillConditioning,
            width=1024, height=576, length=124, ref_image_size="match", source_pin='{"body": {}}',
        )
        self._assert_invalid(still_nodes.H3C_StillConditioning, width=1000)
        self._assert_invalid(still_nodes.H3C_StillConditioning, source_pin="{}")
        self._assert_valid(still_nodes.H3C_StillImageSource, source="{}", width=512, height=512)
        self._assert_invalid(still_nodes.H3C_StillImageSource, source="{bad")
        self._assert_invalid(still_nodes.H3C_StillImageSource, width=0)

        # Core continuity nodes
        self._assert_valid(core_nodes.H3C_Sequence, name="seq_1", continue_from=-1)
        self._assert_invalid(core_nodes.H3C_Sequence, name="..bad")
        self._assert_invalid(core_nodes.H3C_Sequence, continue_from=-2)

        self._assert_valid(core_nodes.H3C_Continue, context_frames="39", audio_context_frames=0, audio_continuation="freeze")
        self._assert_invalid(core_nodes.H3C_Continue, context_frames="7")
        self._assert_invalid(core_nodes.H3C_Continue, audio_continuation="invalid")

        for router_cls, expected_label in (
            (core_nodes.H3C_ContinuationModel, "H3 Continuation Model"),
            (core_nodes.H3C_ClipLoraRouter, "H3 Clip LoRA Router"),
        ):
            self._assert_valid(router_cls)
            self._assert_valid(router_cls, seam_lora_strength=0.0, seam_lora_scoped=False)
            self._assert_valid(router_cls, seam_lora_strength=1.25, seam_lora_scoped=True)
            self._assert_valid(router_cls, seam_lora_strength=2.0, seam_lora_scoped=None)
            self._assert_invalid(router_cls, seam_lora_strength=-0.1)
            self._assert_invalid(router_cls, seam_lora_strength=2.1)
            self._assert_invalid(router_cls, seam_lora_strength=float("nan"))
            self._assert_invalid(router_cls, seam_lora_strength=True)
            self._assert_invalid(router_cls, seam_lora_scoped="yes")
            self._assert_invalid(router_cls, seam_lora_scoped=1)

            # STG preflight: valid configurations and None-safe linked inputs
            self._assert_valid(
                router_cls,
                stg_scale=0.8,
                stg_mode="context_contrast",
                stg_blocks="28",
                stg_start=0.10,
                stg_end=0.38,
            )
            self._assert_valid(
                router_cls,
                stg_scale=1.2,
                stg_mode="hybrid",
                stg_blocks="27-29; 32",
                stg_start=0.25,
                stg_end=0.25,
            )
            self._assert_valid(router_cls, stg_scale=0.0, stg_blocks="")
            self._assert_valid(router_cls, stg_scale=0.0, stg_blocks=" , ; ")
            self._assert_valid(router_cls, stg_scale=None, stg_blocks="")
            self._assert_valid(router_cls, stg_scale=1.0, stg_blocks=None)
            self._assert_valid(router_cls, stg_start=0.8, stg_end=None)
            self._assert_valid(router_cls, stg_start=None, stg_end=0.2)

            # STG preflight: malformed and non-string stg_blocks
            bad_blocks_err = router_cls.validate_inputs(stg_blocks="abc")
            self.assertIsInstance(bad_blocks_err, str)
            self.assertIn(expected_label, bad_blocks_err)
            self._assert_invalid(router_cls, stg_blocks="-1")
            self._assert_invalid(router_cls, stg_blocks="28, bad")
            self._assert_invalid(router_cls, stg_blocks="1-2-3")
            self._assert_invalid(router_cls, stg_scale=0.0, stg_blocks="abc")
            self._assert_invalid(router_cls, stg_blocks=28)
            self._assert_invalid(router_cls, stg_blocks=["28"])
            self._assert_invalid(router_cls, stg_blocks=True)

            # STG preflight: empty stg_blocks with stg_scale > 0
            empty_blocks_err = router_cls.validate_inputs(stg_scale=0.5, stg_blocks="")
            self.assertIsInstance(empty_blocks_err, str)
            self.assertIn(expected_label, empty_blocks_err)
            self._assert_invalid(router_cls, stg_scale=0.5, stg_blocks="   ")
            self._assert_invalid(router_cls, stg_scale=0.5, stg_blocks=", ;")

            # STG preflight: inverted step window (stg_start > stg_end)
            window_err = router_cls.validate_inputs(stg_start=0.6, stg_end=0.4)
            self.assertIsInstance(window_err, str)
            self.assertIn(expected_label, window_err)
            self._assert_invalid(router_cls, stg_scale=0.0, stg_start=0.8, stg_end=0.2)
            self._assert_invalid(router_cls, stg_scale=1.0, stg_start=0.5, stg_end=0.1)

        self._assert_valid(core_nodes.H3C_SigmasTail, tail_steps=3, strength=0.5)
        self._assert_invalid(core_nodes.H3C_SigmasTail, tail_steps=0)
        self._assert_invalid(core_nodes.H3C_SigmasTail, strength=5.0)

        self._assert_valid(core_nodes.H3C_SaveSegment, fps=24.0, crf=16, color_space="sRGB", codec="H.264")
        self._assert_invalid(core_nodes.H3C_SaveSegment, fps=0.0)
        self._assert_invalid(core_nodes.H3C_SaveSegment, crf=99)
        self._assert_invalid(core_nodes.H3C_SaveSegment, color_space="CMYK")
        self._assert_invalid(core_nodes.H3C_SaveSegment, codec="MPEG1")

        # Story dev-only nodes
        self._assert_valid(story_node.H3C_StoryTurn, write="turn-1")
        self._assert_invalid(story_node.H3C_StoryTurn, write="  ")
        self._assert_valid(story_node.H3C_ReleaseLocalAI, release_id="gate-1")
        self._assert_invalid(story_node.H3C_ReleaseLocalAI, release_id="")

        # Windows / JoinChain
        self._assert_valid(windows.H3C_ContextWindows, context_length=124, context_overlap=39, fuse_method="pyramid",
                           min_frames=0)
        self._assert_valid(windows.H3C_ContextWindows, context_length=124, context_overlap=39, fuse_method="pyramid",
                           min_frames=362)
        self._assert_invalid(windows.H3C_ContextWindows, context_length=5)
        self._assert_invalid(windows.H3C_ContextWindows, fuse_method="bad")
        self._assert_invalid(windows.H3C_ContextWindows, min_frames=-1)

        self._assert_valid(windows.H3C_JoinChain, name="timeline", first_segment=1, last_segment=0)
        self._assert_invalid(windows.H3C_JoinChain, name=".bad")
        self._assert_invalid(windows.H3C_JoinChain, first_segment=4, last_segment=2)

        # DiskCache
        self._assert_valid(disk_cache.H3C_DiskCache, mode="use", namespace="first_pass")
        self._assert_invalid(disk_cache.H3C_DiskCache, mode="invalid")
        self._assert_invalid(disk_cache.H3C_DiskCache, namespace="../escape")

        # ContinuityProtection
        self._assert_valid(
            protection.H3C_ContinuityProtection,
            strength=0.7, mode="full", attention_balance=1.0, attention_blocks="31-33, 47",
            feature_guard=0.55, tail_noise_aug=0.0, seam_adapter_strength=0.5, on_context_windows="auto",
        )
        self._assert_valid(protection.H3C_ContinuityProtection, seam_adapter_strength=0.0)
        self._assert_valid(protection.H3C_ContinuityProtection, seam_adapter_strength=1.0)
        self._assert_valid(protection.H3C_ContinuityProtection, on_context_windows="error")
        self._assert_invalid(protection.H3C_ContinuityProtection, strength=2.0)
        self._assert_invalid(protection.H3C_ContinuityProtection, mode="invalid")
        self._assert_invalid(protection.H3C_ContinuityProtection, attention_blocks="not-a-block")
        self._assert_invalid(protection.H3C_ContinuityProtection, tail_noise_aug=0.9)
        self._assert_invalid(protection.H3C_ContinuityProtection, seam_adapter_strength=-0.1)
        self._assert_invalid(protection.H3C_ContinuityProtection, seam_adapter_strength=1.1)
        self._assert_invalid(protection.H3C_ContinuityProtection, seam_adapter_strength=float("nan"))
        self._assert_invalid(protection.H3C_ContinuityProtection, on_context_windows="ignore")

        # SceneMap
        self._assert_valid(scene_map.H3C_SceneMap, image="", layout=scene_map.DEFAULT_LAYOUT, megapixels=1.0)
        self._assert_invalid(scene_map.H3C_SceneMap, layout="{broken")
        self._assert_invalid(scene_map.H3C_SceneMap, megapixels=32.0)
        self._assert_invalid(scene_map.H3C_SceneMap, image="does_not_exist.png")

        # Continuous decode / export
        self._assert_valid(
            continuous_decode.H3C_ExportContinuousLatent,
            name="timeline", crf=16, codec="H.264", audio_normalize="raw",
            first_segment=1, last_segment=0, output_suffix="_continuous",
            audio_core_ticks=256, audio_halo_ticks=40, container="auto", audio_format="auto",
            vae_calibrator_strength=0.5,
        )
        self._assert_valid(continuous_decode.H3C_ExportContinuousLatent, vae_calibrator_strength=0.0)
        self._assert_valid(continuous_decode.H3C_ExportContinuousLatent, vae_calibrator_strength=1.0)
        self._assert_valid(
            continuous_decode.H3C_ExportContinuousLatent,
            codec="ProRes 422", container="mov", audio_format="pcm_s24le",
        )
        self._assert_valid(
            continuous_decode.H3C_ExportContinuousLatent,
            codec="FFV1", container="auto", audio_format="flac",
        )
        # Linked codec (None) must not be falsely matched against default H.264 container rules.
        self._assert_valid(continuous_decode.H3C_ExportContinuousLatent, container="mov")
        self._assert_valid(continuous_decode.H3C_ExportContinuousLatent, container="mkv", audio_format="flac")
        # Linked container (None) must not falsely reject an audio_format valid in another container.
        self._assert_valid(continuous_decode.H3C_ExportContinuousLatent, codec="H.264", audio_format="flac")
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, name="../bad")
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, crf=99)
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, output_suffix="_full")
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, first_segment=3, last_segment=1)
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, container="avi")
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, audio_format="mp3")
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, codec="ProRes 422", container="mp4")
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, codec="H.264", container="mp4", audio_format="flac")
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, codec="H.264", container="auto", audio_format="flac")
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, container="mp4", audio_format="flac")
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, vae_calibrator_strength=-0.05)
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, vae_calibrator_strength=1.2)
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, vae_calibrator_strength=float("inf"))
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, vae_calibrator_strength=float("nan"))
        self._assert_invalid(continuous_decode.H3C_ExportContinuousLatent, vae_calibrator_strength=True)
        with mock.patch("h3_continuity.delivery.probe_capabilities", side_effect=AssertionError("must not probe FFmpeg")):
            self._assert_valid(
                continuous_decode.H3C_ExportContinuousLatent,
                codec="DNxHR", container="mov", audio_format="pcm_s24le",
            )

        self._assert_valid(
            continuous_decode.H3C_ContextAVDecode,
            audio_normalize="raw", halo_ticks=40, core_ticks=256, video_output="full_clip",
            vae_calibrator_strength=0.5,
        )
        self._assert_valid(continuous_decode.H3C_ContextAVDecode, vae_calibrator_strength=0.0)
        self._assert_valid(continuous_decode.H3C_ContextAVDecode, vae_calibrator_strength=1.0)
        self._assert_invalid(continuous_decode.H3C_ContextAVDecode, audio_normalize="loud")
        self._assert_invalid(continuous_decode.H3C_ContextAVDecode, halo_ticks=999)
        self._assert_invalid(continuous_decode.H3C_ContextAVDecode, video_output="half")
        self._assert_invalid(continuous_decode.H3C_ContextAVDecode, vae_calibrator_strength=-0.05)
        self._assert_invalid(continuous_decode.H3C_ContextAVDecode, vae_calibrator_strength=1.2)
        self._assert_invalid(continuous_decode.H3C_ContextAVDecode, vae_calibrator_strength=float("inf"))

    def test_continuity_weight_nodes_validate_inputs_gating(self):
        lc_cls = self.by_name["H3C_LearnedContinuity"]
        sp_cls = self.by_name["H3C_SeamLatentPolish"]
        sl_cls = self.by_name["H3C_SceneMemoryLoRA"]

        from h3_continuity import learned_continuity as lc_mod

        # --- H3C_LearnedContinuity ---
        # Disabled or zero-strength branches skip missing weight file resolution.
        self._assert_valid(
            lc_cls,
            enable_vae_calibrator=False,
            calibrator_weights="missing_calibrator.safetensors",
            calibrator_blend=1.0,
            enable_seam_lora=False,
            lora_weights="missing_lora.safetensors",
            seam_lora_strength=0.65,
        )
        self._assert_valid(
            lc_cls,
            enable_vae_calibrator=True,
            calibrator_weights="missing_calibrator.safetensors",
            calibrator_blend=0.0,
            enable_seam_lora=True,
            lora_weights="missing_lora.safetensors",
            seam_lora_strength=0.0,
        )
        # Disabling one branch still validates the other active branch.
        self._assert_valid(
            lc_cls,
            enable_vae_calibrator=False,
            calibrator_weights="missing_calibrator.safetensors",
            calibrator_blend=1.0,
            enable_seam_lora=True,
            lora_weights=lc_mod.SEAM_LORA_FILENAME,
            seam_lora_strength=0.65,
        )
        self._assert_invalid(
            lc_cls,
            enable_vae_calibrator=False,
            calibrator_weights="missing_calibrator.safetensors",
            calibrator_blend=1.0,
            enable_seam_lora=True,
            lora_weights="missing_lora.safetensors",
            seam_lora_strength=0.65,
        )
        # Active and linked-None branches reject missing, out-of-bounds, and mismatched weights.
        for bad_cal in ("missing_calibrator.safetensors", "../escape.safetensors", lc_mod.SEAM_LORA_FILENAME):
            self._assert_invalid(lc_cls, enable_vae_calibrator=True, calibrator_blend=1.0, calibrator_weights=bad_cal)
            self._assert_invalid(lc_cls, enable_vae_calibrator=None, calibrator_blend=None, calibrator_weights=bad_cal)
            self._assert_invalid(lc_cls, calibrator_weights=bad_cal)
        for bad_lora in ("missing_lora.safetensors", "../escape.safetensors", lc_mod.VAE_CALIBRATOR_FILENAME):
            self._assert_invalid(lc_cls, enable_seam_lora=True, seam_lora_strength=0.65, lora_weights=bad_lora)
            self._assert_invalid(lc_cls, enable_seam_lora=None, seam_lora_strength=None, lora_weights=bad_lora)
            self._assert_invalid(lc_cls, lora_weights=bad_lora)
        # Scalar range, bool, and non-string checks stay active even when disabled.
        self._assert_invalid(lc_cls, enable_vae_calibrator=False, calibrator_blend=-0.1)
        self._assert_invalid(lc_cls, enable_vae_calibrator=False, calibrator_blend=1.5)
        self._assert_invalid(lc_cls, enable_seam_lora=False, seam_lora_strength=-0.1)
        self._assert_invalid(lc_cls, enable_seam_lora=False, seam_lora_strength=2.5)
        self._assert_invalid(lc_cls, enable_vae_calibrator="no")
        self._assert_invalid(lc_cls, enable_seam_lora=0)
        self._assert_invalid(lc_cls, enable_seam_lora=False, seam_scoped="yes")
        self._assert_invalid(lc_cls, enable_vae_calibrator=False, calibrator_weights=123)
        self._assert_invalid(lc_cls, enable_seam_lora=False, lora_weights=123)

        # --- H3C_SeamLatentPolish ---
        self._assert_valid(
            sp_cls,
            enable_seam_adapter=False,
            adapter_weights="missing_adapter.safetensors",
            seam_adapter_strength=0.6,
        )
        self._assert_valid(
            sp_cls,
            enable_seam_adapter=True,
            adapter_weights="missing_adapter.safetensors",
            seam_adapter_strength=0.0,
        )
        for bad_adapter in ("missing_adapter.safetensors", "../escape.safetensors", lc_mod.SEAM_LORA_FILENAME):
            self._assert_invalid(sp_cls, enable_seam_adapter=True, seam_adapter_strength=0.6, adapter_weights=bad_adapter)
            self._assert_invalid(sp_cls, enable_seam_adapter=None, seam_adapter_strength=None, adapter_weights=bad_adapter)
            self._assert_invalid(sp_cls, adapter_weights=bad_adapter)
        self._assert_invalid(sp_cls, enable_seam_adapter=False, seam_adapter_strength=-0.1)
        self._assert_invalid(sp_cls, enable_seam_adapter=False, deflicker_strength=1.5)
        self._assert_invalid(sp_cls, enable_seam_adapter=False, audio_stabilizer_strength=-0.2)
        self._assert_invalid(sp_cls, enable_seam_adapter="no")
        self._assert_invalid(sp_cls, enable_seam_adapter=False, enable_phase_deflicker=1)
        self._assert_invalid(sp_cls, enable_seam_adapter=False, enable_audio_stabilizer="yes")
        self._assert_invalid(sp_cls, enable_seam_adapter=False, adapter_weights=123)

        # --- H3C_SceneMemoryLoRA ---
        self._assert_valid(
            sl_cls,
            enabled=False,
            strength=0.85,
            lora_path="missing_scene.safetensors",
            blocks="not-a-block",
        )
        self._assert_valid(
            sl_cls,
            enabled=True,
            strength=0.0,
            lora_path="../../outside_escape.safetensors",
            blocks="not-a-block",
        )
        for bad_lora_path in ("missing_scene.safetensors", "../../outside_escape.safetensors"):
            self._assert_invalid(sl_cls, enabled=True, strength=0.85, lora_path=bad_lora_path)
            self._assert_invalid(sl_cls, enabled=None, strength=None, lora_path=bad_lora_path)
            self._assert_invalid(sl_cls, lora_path=bad_lora_path)
        self._assert_invalid(sl_cls, enabled=True, strength=0.85, blocks="not-a-block")
        self._assert_invalid(sl_cls, enabled=None, strength=None, blocks="not-a-block")
        self._assert_invalid(sl_cls, blocks="not-a-block")
        # Scalar range, choice, bool, and non-string checks stay active even when disabled.
        self._assert_invalid(sl_cls, enabled=False, strength=-0.1)
        self._assert_invalid(sl_cls, enabled=False, rank=0)
        self._assert_invalid(sl_cls, enabled=False, steps=0)
        self._assert_invalid(sl_cls, enabled=False, lr=0.0)
        self._assert_invalid(sl_cls, enabled=False, targets="invalid_preset")
        self._assert_invalid(sl_cls, enabled=False, spatial_crop=3)
        self._assert_invalid(sl_cls, enabled="no")
        self._assert_invalid(sl_cls, enabled=0)
        self._assert_invalid(sl_cls, enabled=False, lora_path=123)


if __name__ == "__main__":
    unittest.main()
