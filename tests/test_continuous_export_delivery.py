"""Offline PyAV end-to-end and unit tests for continuous export delivery parity and retiming preflight.

Runs standalone without a ComfyUI checkout (stubs ComfyUI's `folder_paths`, `comfy`, and `comfy_api`
modules when absent) while exercising real PyTorch, NumPy, PyAV, Pillow, and safetensors code paths.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import math
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _deps_available() -> bool:
    for mod in ("av", "numpy", "torch", "PIL", "safetensors"):
        try:
            __import__(mod)
        except Exception:
            return False
    return True


_SAVED_MODULES: dict[str, types.ModuleType | None] = {}
_SAVED_H3C: dict[str, types.ModuleType] = {}
_INSTALLED_STUBS: list[str] = []
_STUB_TMPDIR: tempfile.TemporaryDirectory | None = None


def _is_real_module(name: str) -> bool:
    mod = sys.modules.get(name)
    return mod is not None and getattr(mod, "__file__", None) is not None


def _install_comfy_stubs_if_needed() -> None:
    """Install minimal ComfyUI module stubs if running outside a full ComfyUI checkout."""
    global _STUB_TMPDIR
    try:
        import comfy_api.latest as _cal

        if getattr(_cal, "__file__", None) is not None:
            return
    except ImportError:
        pass

    for name in list(sys.modules):
        if name == "h3_continuity" or name.startswith("h3_continuity."):
            _SAVED_H3C[name] = sys.modules.pop(name)

    def _register(mod_name: str, mod: types.ModuleType) -> None:
        if not _is_real_module(mod_name):
            _SAVED_MODULES[mod_name] = sys.modules.get(mod_name)
            sys.modules[mod_name] = mod
            _INSTALLED_STUBS.append(mod_name)

    if not _is_real_module("folder_paths"):
        fp = types.ModuleType("folder_paths")
        _STUB_TMPDIR = tempfile.TemporaryDirectory(prefix="h3c_test_out_")
        _out = _STUB_TMPDIR.name
        fp.get_output_directory = lambda: _out
        fp.get_input_directory = lambda: _out
        fp.get_temp_directory = lambda: _out
        fp.get_folder_paths = lambda name: [_out]
        _register("folder_paths", fp)

    if not _is_real_module("comfy"):
        comfy = types.ModuleType("comfy")
        comfy.__path__ = []
        mm = types.ModuleType("comfy.model_management")
        mm.get_torch_device = lambda: "cpu"
        mm.soft_empty_cache = lambda: None
        mm.throw_exception_if_processing_interrupted = lambda: None
        mm.processing_interrupted = lambda: False
        comfy.model_management = mm
        utils = types.ModuleType("comfy.utils")
        utils.ProgressBar = lambda total: types.SimpleNamespace(update=lambda n=1: None)
        comfy.utils = utils
        nt = types.ModuleType("comfy.nested_tensor")

        class _NestedTensor:
            def __init__(self, tensors):
                self.tensors = list(tensors)

            def unbind(self):
                return list(self.tensors)

        nt.NestedTensor = _NestedTensor
        comfy.nested_tensor = nt
        _register("comfy", comfy)
        _register("comfy.model_management", mm)
        _register("comfy.utils", utils)
        _register("comfy.nested_tensor", nt)

    if not _is_real_module("server"):
        srv = types.ModuleType("server")
        srv.PromptServer = types.SimpleNamespace(instance=None)
        _register("server", srv)

    if not _is_real_module("comfy_extras"):
        ce_ext = types.ModuleType("comfy_extras")
        ce_ext.__path__ = []
        na = types.ModuleType("comfy_extras.nodes_audio")
        na.load = lambda path: (None, 32000)
        ce_ext.nodes_audio = na
        _register("comfy_extras", ce_ext)
        _register("comfy_extras.nodes_audio", na)

    if not _is_real_module("comfy_api"):
        comfy_api = types.ModuleType("comfy_api")
        latest = types.ModuleType("comfy_api.latest")
        io_mod = types.ModuleType("comfy_api.latest.io")
        ui_mod = types.ModuleType("comfy_api.latest.ui")

        class _Input:
            def __init__(self, id, **kwargs):
                self.id = id
                for k, v in kwargs.items():
                    setattr(self, k, v)

        class _InputFactory:
            def __init__(self, kind):
                self.kind = kind

            def Input(self, id, **kwargs):
                return _Input(id, kind=self.kind, **kwargs)

            def Output(self, **kwargs):
                return types.SimpleNamespace(kind=self.kind, **kwargs)

        class _Schema:
            def __init__(self, **kwargs):
                for k, v in kwargs.items():
                    setattr(self, k, v)

        class _ComfyNode:
            pass

        class _NodeOutput:
            def __init__(self, *args, ui=None):
                self.result = args
                self.ui = ui

        for name in ("String", "Int", "Float", "Boolean", "Combo", "Vae", "Image", "Audio", "Latent", "Clip", "Conditioning"):
            setattr(io_mod, name, _InputFactory(name))
        io_mod.Custom = lambda name: _InputFactory(name)
        io_mod.Schema = _Schema
        io_mod.ComfyNode = _ComfyNode
        io_mod.NodeOutput = _NodeOutput
        ui_mod.PreviewText = lambda text: {"text": [text]}

        vtypes = types.ModuleType("comfy_api.latest._input_impl.video_types")
        vtypes.set_video_color_properties = lambda frame, space: None
        vtypes.video_stream_color_space = lambda stream: "sRGB"
        input_impl = types.ModuleType("comfy_api.latest._input_impl")
        input_impl.video_types = vtypes

        latest.io = io_mod
        latest.ui = ui_mod
        latest._input_impl = input_impl
        comfy_api.latest = latest
        _register("comfy_api", comfy_api)
        _register("comfy_api.latest", latest)
        _register("comfy_api.latest.io", io_mod)
        _register("comfy_api.latest.ui", ui_mod)
        _register("comfy_api.latest._input_impl", input_impl)
        _register("comfy_api.latest._input_impl.video_types", vtypes)

    if not _is_real_module("comfy_execution"):
        ce = types.ModuleType("comfy_execution")
        gu = types.ModuleType("comfy_execution.graph_utils")

        class _ExecutionBlocker:
            def __init__(self, value):
                self.value = value

        gu.ExecutionBlocker = _ExecutionBlocker
        gu.is_link = lambda v: isinstance(v, list) and len(v) == 2
        ce.graph_utils = gu
        _register("comfy_execution", ce)
        _register("comfy_execution.graph_utils", gu)


def _restore_comfy_stubs() -> None:
    global _STUB_TMPDIR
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
    if _STUB_TMPDIR is not None:
        _STUB_TMPDIR.cleanup()
        _STUB_TMPDIR = None


def tearDownModule() -> None:
    _restore_comfy_stubs()


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


@unittest.skipUnless(_deps_available(), "av, numpy, torch, PIL, and safetensors required")
class ContinuousExportDeliveryAndRetimingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _install_comfy_stubs_if_needed()
        try:
            cls.av = importlib.import_module("av")
            cls.np = importlib.import_module("numpy")
            cls.torch = importlib.import_module("torch")
            cls.continuous_decode = importlib.import_module("h3_continuity.continuous_decode")
            cls.delivery = importlib.import_module("h3_continuity.delivery")
            cls.nodes = importlib.import_module("h3_continuity.nodes")
            cls.routes = importlib.import_module("h3_continuity.routes")
            cls.store = importlib.import_module("h3_continuity.store")
            cls.subtitles = importlib.import_module("h3_continuity.subtitles")
            cls.timing = importlib.import_module("h3_continuity.timing")
        except Exception:
            _restore_comfy_stubs()
            raise

    @classmethod
    def tearDownClass(cls):
        _restore_comfy_stubs()

    def _make_mock_video_vae(self, width: int = 128, height: int = 64):
        torch = self.torch
        timing = self.timing

        class _SimpleVideoVAE:
            def decode(self, z):
                n_frames = timing.frames_for_tokens(int(z.shape[2]))
                # Dark slate background [0.12, 0.14, 0.18] so white burned-in captions are unmistakably bright
                base = torch.tensor([0.12, 0.14, 0.18], dtype=torch.float32).view(1, 1, 1, 3)
                frames = base.expand(n_frames, height, width, 3).clone()
                return frames

        return _SimpleVideoVAE()

    def _make_mock_audio_vae(self, sample_rate: int = 32000, amplitude: float = 0.08):
        torch = self.torch
        hop = sample_rate // 40  # 800 samples per 40 Hz tick

        class _SineAudioVAE:
            def __init__(self):
                self.sample_rate = sample_rate
                self.hop_length = hop

            def decode(self, z):
                n_ticks = int(z.shape[-1])
                n_samples = n_ticks * hop
                t = torch.arange(n_samples, dtype=torch.float32) / float(sample_rate)
                left = amplitude * torch.sin(2.0 * math.pi * 440.0 * t)
                right = amplitude * torch.sin(2.0 * math.pi * 554.37 * t)
                return torch.stack([left, right], dim=0).unsqueeze(0)

        return _SineAudioVAE()

    def _create_two_scene_sequence(self, folder: str, *, width: int = 128, height: int = 64):
        """Create a 2-scene sequence (seg 1: 39 frames, seg 2: 39 frames cut -> 78 total frames)."""
        torch = self.torch
        timing = self.timing
        store = self.store
        os.makedirs(folder, exist_ok=True)
        entries = []
        for idx, box_id in ((1, "box_1"), (2, "box_2")):
            n_frames = 39  # 17*2 + 5
            t_tokens = timing.tokens_for_frames(n_frames)
            t_ticks = timing.ticks_for_frames(n_frames)
            v_lat = torch.zeros((1, 24, t_tokens, height // 16, width // 16), dtype=torch.float32)
            a_lat = torch.zeros((1, 32, 2, t_ticks), dtype=torch.float32)
            entry = {
                "index": idx,
                "stem": f"seg_{idx:04d}",
                "frames": n_frames,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": width,
                "latent_height": height,
                "audio_sample_rate": 32000,
                "created": f"2026-12-29T10:00:0{idx}",
                "timeline": {"box": box_id},
            }
            store.save_segment(folder, entry, v_lat, a_lat, None)
            entries.append(entry)
        store.write_manifest(folder, {"segments": entries})
        return entries

    # ------------------------------------------------------------------
    # Requirement 1 & 2: Retiming preflight warnings & fail-closed export
    # ------------------------------------------------------------------

    def test_preflight_and_export_retiming_speed_and_reverse_guards(self):
        cd = self.continuous_decode
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "retime_seq")
            self._create_two_scene_sequence(folder)
            vae = self._make_mock_video_vae()
            audio_vae = self._make_mock_audio_vae()

            # 1. Baseline 1.0x forward timeline -> zero warnings
            tl_normal = {
                "version": 1,
                "boxes": [
                    {"id": "box_1", "frames": 39, "prompt": "scene one"},
                    {"id": "box_2", "frames": 39, "prompt": "scene two", "cut": True},
                ],
            }
            pf_normal = cd.preflight_continuous_export(folder, "retime_seq", timeline=tl_normal)
            self.assertTrue(pf_normal["eligible"])
            self.assertFalse(pf_normal["has_warnings"])
            self.assertEqual(pf_normal["warnings"], [])

            # 2. Timeline with speed != 1.0 on box_1
            tl_speed = {
                "version": 1,
                "boxes": [
                    {"id": "box_1", "frames": 39, "prompt": "scene one", "speed": 0.5},
                    {"id": "box_2", "frames": 39, "prompt": "scene two", "cut": True},
                ],
            }
            pf_speed = cd.preflight_continuous_export(folder, "retime_seq", timeline=tl_speed)
            self.assertTrue(pf_speed["eligible"])
            self.assertTrue(pf_speed["has_warnings"])
            self.assertIn("speed", pf_speed["warnings"])
            self.assertNotIn("reverse", pf_speed["warnings"])
            self.assertTrue(any("speed" in n and "1.0x" in n for n in pf_speed["notes"]))

            # Segment range excluding box_1 (only seg 2) has no speed warning
            pf_seg2_only = cd.preflight_continuous_export(
                folder, "retime_seq", first_segment=2, last_segment=2, timeline=tl_speed
            )
            self.assertFalse(pf_seg2_only["has_warnings"])
            self.assertNotIn("speed", pf_seg2_only["warnings"])

            # 3. Timeline with reverse == True on box_2
            tl_rev = {
                "version": 1,
                "boxes": [
                    {"id": "box_1", "frames": 39, "prompt": "scene one"},
                    {"id": "box_2", "frames": 39, "prompt": "scene two", "cut": True, "reverse": True},
                ],
            }
            pf_rev = cd.preflight_continuous_export(folder, "retime_seq", timeline=tl_rev)
            self.assertTrue(pf_rev["eligible"])
            self.assertTrue(pf_rev["has_warnings"])
            self.assertIn("reverse", pf_rev["warnings"])
            self.assertTrue(any("reverse" in n for n in pf_rev["notes"]))

            # 4. export_continuous_latent fails closed on retimed timeline when allow_ignored_edits=False
            with self.assertRaisesRegex(ValueError, "retiming edits.*speed"):
                cd.export_continuous_latent(
                    folder, "retime_seq", vae, audio_vae=audio_vae, timeline=tl_speed
                )
            with self.assertRaisesRegex(ValueError, "retiming edits.*reverse"):
                cd.export_continuous_latent(
                    folder, "retime_seq", vae, audio_vae=audio_vae, timeline=tl_rev, allow_ignored_edits=False
                )

            # 5. Explicitly passing allow_ignored_edits=True succeeds and records transparency note
            out_path, info = cd.export_continuous_latent(
                folder,
                "retime_seq",
                vae,
                audio_vae=audio_vae,
                timeline=tl_speed,
                allow_ignored_edits=True,
                output_suffix="_confirmed",
            )
            self.assertTrue(os.path.isfile(out_path))
            self.assertIn("speed", info)

    # ------------------------------------------------------------------
    # Requirement 3 & 4: Node schema, validate_inputs, fingerprint_inputs
    # ------------------------------------------------------------------

    def test_node_schema_validation_and_fingerprint_include_all_delivery_fields(self):
        H3C_ExportContinuousLatent = self.continuous_decode.H3C_ExportContinuousLatent
        schema = H3C_ExportContinuousLatent.define_schema()
        input_ids = [inp.id for inp in schema.inputs]
        required_delivery_inputs = (
            "profile",
            "video_bitrate",
            "audio_bitrate",
            "loudness_preset",
            "loudness_target_lufs",
            "audio_routing",
            "generated_gain_db",
            "soundtrack_gain_db",
            "audio_clip_protection",
            "export_stems",
            "stem_format",
            "export_subtitles",
            "subtitle_format",
            "subtitle_source",
            "subtitle_include_speakers",
            "burn_in_captions",
            "in_frame",
            "out_frame",
            "timeline",
        )
        for field in required_delivery_inputs:
            self.assertIn(field, input_ids, f"Missing schema input {field!r}")
        self.assertEqual(input_ids[-1], "timeline")

        valid_tl_json = json.dumps({
            "version": 1,
            "boxes": [{"id": "box_1", "frames": 39, "prompt": "harbor dusk"}],
        })
        edited_tl_json = json.dumps({
            "version": 1,
            "boxes": [{"id": "box_1", "frames": 39, "prompt": "harbor dawn"}],
        })

        # Valid combinations pass validate_inputs (including linked timeline=None)
        self.assertIs(
            H3C_ExportContinuousLatent.validate_inputs(
                name="demo",
                crf=16,
                codec="auto",
                audio_normalize="raw",
                profile="prores_422_hq_mov",
                loudness_preset="streaming_14",
                export_stems=True,
                stem_format="wav",
                export_subtitles=True,
                subtitle_format="both",
                subtitle_source="both",
                burn_in_captions=True,
                in_frame=0,
                out_frame=48,
            ),
            True,
        )
        self.assertIs(
            H3C_ExportContinuousLatent.validate_inputs(
                name="demo",
                export_subtitles=True,
                burn_in_captions=True,
                timeline=valid_tl_json,
            ),
            True,
        )
        self.assertIs(
            H3C_ExportContinuousLatent.validate_inputs(
                name="demo",
                export_subtitles=False,
                burn_in_captions=False,
                timeline="",
            ),
            True,
        )

        # Explicitly empty / whitespace unlinked timeline rejected when subtitles or captions are enabled
        err_empty_sub = H3C_ExportContinuousLatent.validate_inputs(
            name="demo", export_subtitles=True, timeline=""
        )
        self.assertIsInstance(err_empty_sub, str)
        self.assertIn("timeline", err_empty_sub)

        err_ws_burn = H3C_ExportContinuousLatent.validate_inputs(
            name="demo", burn_in_captions=True, timeline="   \n\t "
        )
        self.assertIsInstance(err_ws_burn, str)
        self.assertIn("timeline", err_ws_burn)

        # Invalid timeline JSON or non-string timeline is rejected
        err_bad_tl = H3C_ExportContinuousLatent.validate_inputs(
            name="demo", timeline="{not valid json"
        )
        self.assertIsInstance(err_bad_tl, str)

        err_non_str_tl = H3C_ExportContinuousLatent.validate_inputs(
            name="demo", timeline=123
        )
        self.assertIsInstance(err_non_str_tl, str)
        self.assertIn("timeline", err_non_str_tl)

        # Invalid combinations are rejected via delivery.resolve_delivery_spec
        err_container = H3C_ExportContinuousLatent.validate_inputs(
            name="demo", codec="ProRes 422 HQ", container="mp4"
        )
        self.assertIsInstance(err_container, str)
        self.assertIn("not supported", err_container)

        err_custom_lufs = H3C_ExportContinuousLatent.validate_inputs(
            name="demo", loudness_preset="custom", loudness_target_lufs=0.0
        )
        self.assertIsInstance(err_custom_lufs, str)
        self.assertIn("loudness_target_lufs", err_custom_lufs)

        err_range_order = H3C_ExportContinuousLatent.validate_inputs(
            name="demo", in_frame=30, out_frame=10
        )
        self.assertIsInstance(err_range_order, str)
        self.assertIn("out_frame", err_range_order)

        err_single_bound = H3C_ExportContinuousLatent.validate_inputs(
            name="demo", in_frame=10, out_frame=-1
        )
        self.assertIsInstance(err_single_bound, str)
        self.assertIn("together", err_single_bound)

        # Linked (None) inputs must not trigger false cross-field rejections, while explicit "auto" still validates
        self.assertIs(H3C_ExportContinuousLatent.validate_inputs(codec="H.264", audio_format="flac"), True)
        self.assertIs(H3C_ExportContinuousLatent.validate_inputs(loudness_preset="custom"), True)
        self.assertIs(H3C_ExportContinuousLatent.validate_inputs(in_frame=10), True)
        self.assertIs(
            H3C_ExportContinuousLatent.validate_inputs(export_subtitles=True, burn_in_captions=True, timeline=None),
            True,
        )
        err_auto_flac = H3C_ExportContinuousLatent.validate_inputs(
            codec="H.264", container="auto", audio_format="flac"
        )
        self.assertIsInstance(err_auto_flac, str)

        # fingerprint_inputs includes resolved delivery key (including non-default CRF) and timeline hash
        with tempfile.TemporaryDirectory() as tmp:
            seq_root = os.path.join(tmp, "h3_sequences")
            folder = os.path.join(seq_root, "fp_seq")
            self._create_two_scene_sequence(folder)
            with mock.patch.object(self.continuous_decode, "sequences_root", return_value=seq_root):
                fp_default_1 = H3C_ExportContinuousLatent.fingerprint_inputs("fp_seq")
                fp_default_2 = H3C_ExportContinuousLatent.fingerprint_inputs("fp_seq")
                self.assertEqual(fp_default_1, fp_default_2)

                fp_crf24 = H3C_ExportContinuousLatent.fingerprint_inputs("fp_seq", crf=24)
                self.assertNotEqual(fp_default_1, fp_crf24)

                fp_loud = H3C_ExportContinuousLatent.fingerprint_inputs("fp_seq", loudness_preset="streaming_14")
                self.assertNotEqual(fp_default_1, fp_loud)

                fp_range = H3C_ExportContinuousLatent.fingerprint_inputs("fp_seq", in_frame=10, out_frame=40)
                self.assertNotEqual(fp_default_1, fp_range)
                self.assertNotEqual(fp_loud, fp_range)

                fp_tl_1 = H3C_ExportContinuousLatent.fingerprint_inputs("fp_seq", timeline=valid_tl_json)
                fp_tl_1_padded = H3C_ExportContinuousLatent.fingerprint_inputs("fp_seq", timeline=f"  {valid_tl_json}\n")
                fp_tl_2 = H3C_ExportContinuousLatent.fingerprint_inputs("fp_seq", timeline=edited_tl_json)
                self.assertNotEqual(fp_default_1, fp_tl_1)
                self.assertEqual(fp_tl_1, fp_tl_1_padded)
                self.assertNotEqual(fp_tl_1, fp_tl_2)

                fp_tl_linked = H3C_ExportContinuousLatent.fingerprint_inputs("fp_seq", timeline=None)
                self.assertTrue(math.isnan(fp_tl_linked))

                fp_tl_surrogate = H3C_ExportContinuousLatent.fingerprint_inputs("fp_seq", timeline="\ud800")
                self.assertTrue(math.isnan(fp_tl_surrogate))

                fp_bad = H3C_ExportContinuousLatent.fingerprint_inputs("fp_seq", in_frame=40, out_frame=10)
                self.assertTrue(math.isnan(fp_bad))

            # execute forwards timeline to export_continuous_latent
            with (
                mock.patch.object(self.continuous_decode, "sequences_root", return_value=seq_root),
                mock.patch.object(
                    self.continuous_decode,
                    "export_continuous_latent",
                    return_value=("/tmp/out.mp4", "ok"),
                ) as mock_export,
            ):
                H3C_ExportContinuousLatent.execute(
                    name="fp_seq",
                    vae=object(),
                    crf=16,
                    codec="auto",
                    audio_normalize="raw",
                    export_subtitles=True,
                    burn_in_captions=True,
                    timeline=valid_tl_json,
                )
                mock_export.assert_called_once()
                self.assertEqual(mock_export.call_args.kwargs["timeline"], valid_tl_json)

    # ------------------------------------------------------------------
    # Requirement 3: routes._continuous_export_preflight_sync forwarding
    # ------------------------------------------------------------------

    def test_routes_preflight_forwards_full_delivery_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            seq_root = os.path.join(tmp, "h3_sequences")
            folder = os.path.join(seq_root, "rt_seq")
            self._create_two_scene_sequence(folder)
            with mock.patch.object(self.nodes, "sequences_root", return_value=seq_root):
                res = self.routes._continuous_export_preflight_sync({
                    "name": "rt_seq",
                    "profile": "h264_mp4",
                    "loudness_preset": "streaming_14",
                    "export_stems": True,
                    "stem_format": "wav",
                    "export_subtitles": True,
                    "subtitle_format": "srt",
                    "burn_in_captions": True,
                    "in_frame": 10,
                    "out_frame": 50,
                })
                self.assertTrue(res["ok"])
                self.assertTrue(res["eligible"])
                self.assertEqual(res["total_frames"], 40)
                self.assertEqual(res["in_frame"], 10)
                self.assertEqual(res["out_frame"], 50)
                self.assertEqual(res["delivery"]["loudness_preset"], "streaming_14")
                self.assertTrue(res["delivery"]["export_stems"])
                self.assertTrue(res["delivery"]["burn_in_captions"])

                # Out-of-bounds in_frame returns eligible=False
                res_oob = self.routes._continuous_export_preflight_sync({
                    "name": "rt_seq",
                    "in_frame": 200,
                    "out_frame": 220,
                })
                self.assertTrue(res_oob["ok"])
                self.assertFalse(res_oob["eligible"])
                self.assertIn("beyond sequence length", res_oob["reason"])

    # ------------------------------------------------------------------
    # Requirement 5, 6, 7: End-to-end multi-scene PyAV mastered export
    # ------------------------------------------------------------------

    def test_end_to_end_multi_scene_mastered_continuous_export(self):
        """Full offline PyAV test: loudness_preset='streaming_14', export_stems=True,
        export_subtitles=True, burn_in_captions=True, and [in_frame, out_frame) slice."""
        av = self.av
        np = self.np
        cd = self.continuous_decode
        delivery = self.delivery
        timing = self.timing

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "master_seq")
            self._create_two_scene_sequence(folder, width=160, height=96)

            # Create a dummy {name}_full.mp4 and hash all saved files to prove zero mutation
            full_mp4 = os.path.join(folder, "master_seq_full.mp4")
            with open(full_mp4, "wb") as f:
                f.write(b"sentinel-full-video-bytes")
            manifest_path = os.path.join(folder, "manifest.json")
            safetensors_files = sorted(
                os.path.join(folder, fn)
                for fn in os.listdir(folder)
                if fn.endswith(".safetensors")
            )
            self.assertGreaterEqual(len(safetensors_files), 2)
            before_hashes = {
                p: _file_sha256(p) for p in [full_mp4, manifest_path, *safetensors_files]
            }

            # Timeline spans 2 scenes = 78 frames (0..39 = scene 1, 39..78 = scene 2).
            # Export slice [12, 60) -> 48 frames (2.0 s), crossing scene boundary at frame 39!
            # Timed text caption active during [1.0s, 2.0s) in original timeline ->
            # in output [12, 60) (starting at 0.5s), caption is active during [0.5s, 1.5s) (output frames 12..36),
            # and INACTIVE at frame 0 (0.0s) and frame 45 (1.875s)!
            tl = {
                "version": 1,
                "boxes": [
                    {"id": "box_1", "frames": 39, "prompt": "harbor dusk"},
                    {"id": "box_2", "frames": 39, "prompt": "lighthouse beam", "cut": True},
                ],
                "timed_text": {
                    "version": 1,
                    "source_name": "master.srt",
                    "source_sha256": "0" * 64,
                    "direction": "ltr",
                    "enabled": True,
                    "sync_audio": False,
                    "audio_slot": "audio1",
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 3.25,
                    "cues": [
                        {
                            "id": "cue_1",
                            "start": 1.0,
                            "end": 2.0,
                            "text": "HELLO CONTINUOUS MASTER",
                        }
                    ],
                },
            }

            vae = self._make_mock_video_vae(width=160, height=96)
            audio_vae = self._make_mock_audio_vae(sample_rate=32000, amplitude=0.06)
            artifacts = {}

            out_path, info = cd.export_continuous_latent(
                folder,
                "master_seq",
                vae,
                audio_vae=audio_vae,
                profile="h264_mp4",
                loudness_preset="streaming_14",
                export_stems=True,
                stem_format="wav",
                export_subtitles=True,
                subtitle_format="srt",
                subtitle_source="both",
                burn_in_captions=True,
                in_frame=12,
                out_frame=60,
                timeline=tl,
                output_suffix="_mastered",
                artifacts=artifacts,
            )

            # 1. Output video exists and has exact frame count (60 - 12 = 48 frames)
            self.assertTrue(os.path.isfile(out_path))
            decoded_frames = []
            audio_chunks = []
            audio_sr = None
            with av.open(out_path) as container:
                vstream = container.streams.video[0]
                astream = container.streams.audio[0]
                audio_sr = astream.rate
                for frame in container.decode(video=0):
                    decoded_frames.append(frame.to_ndarray(format="rgb24"))
            with av.open(out_path) as container:
                for aframe in container.decode(audio=0):
                    arr = aframe.to_ndarray()
                    if arr.ndim == 1:
                        arr = arr[np.newaxis, :]
                    if arr.shape[0] != aframe.layout.nb_channels and arr.shape[1] == aframe.layout.nb_channels:
                        arr = arr.T
                    audio_chunks.append(arr.astype(np.float32))

            self.assertEqual(len(decoded_frames), 48)
            self.assertEqual(artifacts["output_frames"], 48)
            self.assertEqual(artifacts["in_frame"], 12)
            self.assertEqual(artifacts["out_frame"], 60)

            # 2. A/V duration alignment within 1 video frame (1/24 s = 41.7 ms)
            video_dur = len(decoded_frames) / float(timing.FPS)
            full_audio = np.concatenate(audio_chunks, axis=1)
            audio_dur = full_audio.shape[1] / float(audio_sr)
            self.assertLessEqual(
                abs(audio_dur - video_dur),
                1.0 / float(timing.FPS) + 0.02,
                f"A/V drift too large: video={video_dur:.4f}s, audio={audio_dur:.4f}s",
            )

            # 2b. Tail-sliced Scene 2 audio must be truncated, NOT time-compressed / pitch-shifted.
            # Scene 1 occupies output [0, 1.125s) (27 frames); Scene 2 occupies [1.125s, 2.0s) (21 of 39 frames).
            # Left channel is a pure 440 Hz sine wave; time-compressing 39->21 frames would shift it to ~817 Hz.
            sc2_start = int(1.25 * audio_sr)
            sc2_end = min(full_audio.shape[1], int(1.90 * audio_sr))
            sc2_left = full_audio[0, sc2_start:sc2_end]
            self.assertGreater(sc2_left.size, 4096)
            window = np.hanning(sc2_left.size)
            spectrum = np.abs(np.fft.rfft(sc2_left * window))
            freqs = np.fft.rfftfreq(sc2_left.size, d=1.0 / float(audio_sr))
            peak_hz = float(freqs[int(np.argmax(spectrum))])
            self.assertAlmostEqual(
                peak_hz,
                440.0,
                delta=15.0,
                msg=f"Tail-sliced Scene 2 audio pitch-shifted: peak={peak_hz:.1f} Hz (expected ~440 Hz)",
            )

            # 3. Loudness compliance: streaming_14 target is -14.0 LUFS
            self.assertIsNotNone(artifacts["loudness"])
            self.assertTrue(artifacts["loudness"]["applied"])
            self.assertAlmostEqual(artifacts["loudness"]["output_lufs"], -14.0, delta=0.6)
            measured_lufs = delivery.measure_integrated_lufs(full_audio, audio_sr)
            self.assertIsNotNone(measured_lufs)
            self.assertAlmostEqual(measured_lufs, -14.0, delta=1.0)

            # 4. Caption burn-in: frame 24 (t=1.0s, active) has bright caption pixels,
            #    while frame 0 (t=0.0s, inactive) and frame 45 (t=1.875s, inactive) stay dark
            self.assertLess(float(decoded_frames[0].max()), 80.0)
            self.assertGreater(float(decoded_frames[24].max()), 180.0)
            self.assertLess(float(decoded_frames[45].max()), 80.0)

            # 5. Generated sidecar files: stems (.wav) and subtitles (.srt)
            self.assertGreaterEqual(len(artifacts["stems"]), 2)
            stem_roles = {s["role"] for s in artifacts["stems"]}
            self.assertIn("generated", stem_roles)
            self.assertIn("mix", stem_roles)
            for s in artifacts["stems"]:
                self.assertTrue(os.path.isfile(s["path"]), f"Missing stem file {s['path']}")
                self.assertEqual(s["format"], "wav")

            self.assertEqual(len(artifacts["subtitles"]), 1)
            sub = artifacts["subtitles"][0]
            self.assertTrue(os.path.isfile(sub["path"]))
            srt_text = Path(sub["path"]).read_text(encoding="utf-8")
            self.assertIn("HELLO CONTINUOUS MASTER", srt_text)
            # Shifted to 00:00:00,500 --> 00:00:01,500
            self.assertIn("00:00:00,500 --> 00:00:01,500", srt_text)

            # 6. Info string summarizes delivery artifacts
            self.assertIn("range=[12, 60)", info)
            self.assertIn("LUFS", info)
            self.assertIn("captions=burned-in", info)
            self.assertIn("stems=", info)
            self.assertIn("subtitles=", info)

            # 7. Zero mutation of saved segment latents, manifest.json, or {name}_full.mp4
            for path, old_hash in before_hashes.items():
                self.assertEqual(_file_sha256(path), old_hash, f"Unexpected mutation of {path}")

    def test_node_execute_defaults_and_timeline_render_continuous_export_payload(self):
        """H3C_ExportContinuousLatent.execute preserves defaults and H3C_Timeline
        render_continuous_export forwards delivery options and populates UI artifacts."""
        cd = self.continuous_decode
        from h3_continuity import timeline_node

        with tempfile.TemporaryDirectory() as tmp:
            seq_root = os.path.join(tmp, "h3_sequences")
            folder = os.path.join(seq_root, "ui_seq")
            self._create_two_scene_sequence(folder, width=128, height=64)
            vae = self._make_mock_video_vae(width=128, height=64)
            audio_vae = self._make_mock_audio_vae(sample_rate=32000, amplitude=0.06)

            with (
                mock.patch.object(timeline_node.continuity, "sequences_root", return_value=seq_root),
                mock.patch("folder_paths.get_output_directory", return_value=tmp),
            ):
                # 1. Node execute with all defaults / sentinel values
                res = cd.H3C_ExportContinuousLatent.execute(
                    name="ui_seq",
                    vae=vae,
                    crf=16,
                    codec="H.264",
                    audio_normalize="raw",
                    audio_vae=audio_vae,
                )
                video_path, info = res.result
                self.assertTrue(os.path.isfile(video_path))
                self.assertIn("78 frames", info)

                # 2. H3C_Timeline render_continuous_export forwards delivery params and populates stems/subtitles/loudness
                tl_json = json.dumps({
                    "version": 1,
                    "boxes": [
                        {"id": "box_1", "frames": 39, "prompt": "harbor"},
                        {"id": "box_2", "frames": 39, "prompt": "lighthouse", "cut": True},
                    ],
                    "timed_text": {
                        "version": 1,
                        "source_name": "ui.vtt",
                        "source_sha256": "1" * 64,
                        "direction": "ltr",
                        "enabled": True,
                        "sync_audio": False,
                        "audio_slot": "audio1",
                        "start": 0.0,
                        "source_start": 0.0,
                        "duration": 3.25,
                        "cues": [
                            {"id": "u1", "start": 0.25, "end": 1.25, "text": "Timeline UI Subtitle"}
                        ],
                    },
                    "render_continuous_export": {
                        "profile": "h264_mp4",
                        "loudness_preset": "streaming_14",
                        "export_stems": True,
                        "stem_format": "wav",
                        "export_subtitles": True,
                        "subtitle_format": "vtt",
                        "subtitle_source": "timed_text",
                        "in_frame": 0,
                        "out_frame": 48,
                        "output_suffix": "_tl_master",
                    },
                })
                out = timeline_node.H3C_Timeline.execute(
                    name="ui_seq",
                    timeline=tl_json,
                    vae=vae,
                    audio_vae=audio_vae,
                )
                ui_payload = out.ui["h3c_continuous_export"][0]
                self.assertTrue(ui_payload["ok"])
                self.assertIn("stems", ui_payload)
                self.assertGreaterEqual(len(ui_payload["stems"]), 2)
                self.assertIn("subtitles", ui_payload)
                self.assertEqual(len(ui_payload["subtitles"]), 1)
                self.assertEqual(ui_payload["subtitles"][0]["format"], "vtt")
                self.assertIn("loudness", ui_payload)
                self.assertTrue(ui_payload["loudness"]["applied"])

    def _decode_video_frames(self, video_path: str):
        frames = []
        with self.av.open(video_path) as container:
            for frame in container.decode(video=0):
                frames.append(frame.to_ndarray(format="rgb24"))
        return frames

    def test_partial_segment_subsets_align_burned_captions_and_sidecars(self):
        """Exporting first_segment=2,last_segment=2 or first_segment=1,last_segment=1 aligns
        burned-in captions and SRT/VTT sidecars to the 0-based subset clock with zero cross-scene leakage."""
        cd = self.continuous_decode
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "subset_seq")
            self._create_two_scene_sequence(folder, width=160, height=96)

            # Scene 1: 39 frames [0.0s, 1.625s); Scene 2: 39 frames [1.625s, 3.25s)
            tl = {
                "version": 1,
                "boxes": [
                    {"id": "box_1", "frames": 39, "prompt": "harbor dusk"},
                    {"id": "box_2", "frames": 39, "prompt": "lighthouse beam", "cut": True},
                ],
                "timed_text": {
                    "version": 1,
                    "source_name": "two_scenes.srt",
                    "source_sha256": "2" * 64,
                    "direction": "ltr",
                    "enabled": True,
                    "sync_audio": False,
                    "audio_slot": "audio1",
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 3.25,
                    "cues": [
                        {"id": "c1", "start": 0.25, "end": 1.0, "text": "SCENE ONE CAPTION"},
                        {"id": "c2", "start": 2.0, "end": 2.75, "text": "SCENE TWO CAPTION"},
                    ],
                },
            }

            vae = self._make_mock_video_vae(width=160, height=96)
            audio_vae = self._make_mock_audio_vae(sample_rate=32000, amplitude=0.06)

            # 1. Preflight on unedited subset first_segment=2..2 emits no raw-clock timing edit note
            pf = cd.preflight_continuous_export(
                folder,
                "subset_seq",
                first_segment=2,
                last_segment=2,
                timeline=tl,
                export_subtitles=True,
                burn_in_captions=True,
            )
            self.assertTrue(pf["eligible"])
            self.assertFalse(any("subtitle/caption timing" in n for n in pf["notes"]))

            # 2. Export Scene 2 only (first_segment=2, last_segment=2)
            #    Scene 2 cue [2.0s, 2.75s) shifts by -1.625s -> [0.375s, 1.125s) (frames 9..27)
            art_s2 = {}
            out_s2, info_s2 = cd.export_continuous_latent(
                folder,
                "subset_seq",
                vae,
                audio_vae=audio_vae,
                first_segment=2,
                last_segment=2,
                export_subtitles=True,
                subtitle_format="both",
                subtitle_source="both",
                burn_in_captions=True,
                timeline=tl,
                output_suffix="_scene2",
                artifacts=art_s2,
            )
            frames_s2 = self._decode_video_frames(out_s2)
            self.assertEqual(len(frames_s2), 39)
            # Frame 0 (0.0s) and Frame 6 (0.25s, where Scene 1 cue would have been!) stay dark
            self.assertLess(float(frames_s2[0].max()), 80.0)
            self.assertLess(float(frames_s2[6].max()), 80.0)
            # Frame 18 (0.75s, inside [0.375s, 1.125s)) has burned-in Scene 2 caption
            self.assertGreater(float(frames_s2[18].max()), 180.0)
            # Frame 35 (1.458s) stays dark
            self.assertLess(float(frames_s2[35].max()), 80.0)

            # Both SRT and VTT sidecars contain ONLY Scene 2 cue at 0-based timestamps
            self.assertEqual(len(art_s2["subtitles"]), 2)
            for sub_item in art_s2["subtitles"]:
                self.assertIsNone(sub_item["in_frame"])
                self.assertIsNone(sub_item["out_frame"])
            by_fmt = {s["format"]: Path(s["path"]).read_text(encoding="utf-8") for s in art_s2["subtitles"]}
            self.assertIn("SCENE TWO CAPTION", by_fmt["srt"])
            self.assertNotIn("SCENE ONE CAPTION", by_fmt["srt"])
            self.assertIn("00:00:00,375 --> 00:00:01,125", by_fmt["srt"])
            self.assertIn("SCENE TWO CAPTION", by_fmt["vtt"])
            self.assertNotIn("SCENE ONE CAPTION", by_fmt["vtt"])
            self.assertIn("00:00:00.375 --> 00:00:01.125", by_fmt["vtt"])
            # Obsolete full-timeline warning is removed and no timing-edit note appears on unedited timeline
            self.assertNotIn("aligned to the full timeline", info_s2)
            self.assertNotIn("subtitle/caption timing", info_s2)

            # 3. Export Scene 1 only (first_segment=1, last_segment=1) -> zero Scene 2 cues in SRT/VTT
            art_s1 = {}
            out_s1, _ = cd.export_continuous_latent(
                folder,
                "subset_seq",
                vae,
                audio_vae=audio_vae,
                first_segment=1,
                last_segment=1,
                export_subtitles=True,
                subtitle_format="both",
                subtitle_source="both",
                timeline=tl,
                output_suffix="_scene1",
                artifacts=art_s1,
            )
            self.assertTrue(os.path.isfile(out_s1))
            self.assertEqual(len(art_s1["subtitles"]), 2)
            s1_by_fmt = {s["format"]: Path(s["path"]).read_text(encoding="utf-8") for s in art_s1["subtitles"]}
            self.assertIn("SCENE ONE CAPTION", s1_by_fmt["srt"])
            self.assertNotIn("SCENE TWO CAPTION", s1_by_fmt["srt"])
            self.assertIn("00:00:00,250 --> 00:00:01,000", s1_by_fmt["srt"])
            self.assertIn("SCENE ONE CAPTION", s1_by_fmt["vtt"])
            self.assertNotIn("SCENE TWO CAPTION", s1_by_fmt["vtt"])

    def test_partial_segment_subset_combined_with_in_out_range(self):
        """Combining first_segment=2 with [in_frame, out_frame) aligns video, audio, burned captions, and SRT."""
        av = self.av
        np = self.np
        cd = self.continuous_decode
        timing = self.timing
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "subset_range_seq")
            self._create_two_scene_sequence(folder, width=160, height=96)

            tl = {
                "version": 1,
                "boxes": [
                    {"id": "box_1", "frames": 39, "prompt": "harbor dusk"},
                    {"id": "box_2", "frames": 39, "prompt": "lighthouse beam", "cut": True},
                ],
                "timed_text": {
                    "version": 1,
                    "source_name": "subset_range.srt",
                    "source_sha256": "3" * 64,
                    "direction": "ltr",
                    "enabled": True,
                    "sync_audio": False,
                    "audio_slot": "audio1",
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 3.25,
                    "cues": [
                        {"id": "c1", "start": 0.25, "end": 1.0, "text": "SCENE ONE ONLY"},
                        {"id": "c2", "start": 2.0, "end": 2.75, "text": "SCENE TWO RANGED"},
                    ],
                },
            }

            vae = self._make_mock_video_vae(width=160, height=96)
            audio_vae = self._make_mock_audio_vae(sample_rate=32000, amplitude=0.06)
            artifacts = {}

            # Subset Scene 2 starts at 1.625s. Range [6, 30) = subset [0.25s, 1.25s) -> 24 frames (1.0s).
            # Scene 2 cue [2.0s, 2.75s) -> subset [0.375s, 1.125s) -> ranged [0.125s, 0.875s) (frames 3..21).
            out_path, _info = cd.export_continuous_latent(
                folder,
                "subset_range_seq",
                vae,
                audio_vae=audio_vae,
                first_segment=2,
                last_segment=2,
                in_frame=6,
                out_frame=30,
                export_subtitles=True,
                subtitle_format="srt",
                burn_in_captions=True,
                timeline=tl,
                output_suffix="_s2_range",
                artifacts=artifacts,
            )

            frames = self._decode_video_frames(out_path)
            self.assertEqual(len(frames), 24)
            self.assertEqual(artifacts["output_frames"], 24)
            self.assertEqual(artifacts["in_frame"], 6)
            self.assertEqual(artifacts["out_frame"], 30)

            audio_chunks = []
            with av.open(out_path) as container:
                audio_sr = container.streams.audio[0].rate
                for aframe in container.decode(audio=0):
                    arr = aframe.to_ndarray()
                    if arr.ndim == 1:
                        arr = arr[np.newaxis, :]
                    if arr.shape[0] != aframe.layout.nb_channels and arr.shape[1] == aframe.layout.nb_channels:
                        arr = arr.T
                    audio_chunks.append(arr.astype(np.float32))
            audio_dur = np.concatenate(audio_chunks, axis=1).shape[1] / float(audio_sr)
            video_dur = len(frames) / float(timing.FPS)
            self.assertLessEqual(abs(audio_dur - video_dur), 1.0 / float(timing.FPS) + 0.02)

            # Frame 0 (0.0s) dark, Frame 12 (0.5s) bright, Frame 23 (0.958s) dark
            self.assertLess(float(frames[0].max()), 80.0)
            self.assertGreater(float(frames[12].max()), 180.0)
            self.assertLess(float(frames[23].max()), 80.0)

            srt_text = Path(artifacts["subtitles"][0]["path"]).read_text(encoding="utf-8")
            self.assertIn("SCENE TWO RANGED", srt_text)
            self.assertNotIn("SCENE ONE ONLY", srt_text)
            self.assertIn("00:00:00,125 --> 00:00:00,875", srt_text)

    def test_ignored_edits_align_subtitles_to_raw_decoded_frames_and_record_note(self):
        """Timelines with trim_in, disabled, or allow_ignored_edits=True + speed keep box-anchored
        and global cues synced to raw decoded frames and record a transparency note."""
        cd = self.continuous_decode
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "edited_seq")
            self._create_two_scene_sequence(folder, width=160, height=96)
            vae = self._make_mock_video_vae(width=160, height=96)
            audio_vae = self._make_mock_audio_vae(sample_rate=32000, amplitude=0.06)

            audio_file = {"type": "input", "subfolder": "", "filename": "dialogue.wav"}
            base_audio_clips = [
                {
                    "slot": "audio1",
                    "file": audio_file,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 3.25,
                    "box_windows": {
                        "version": 1,
                        "source": {"file": audio_file},
                        "placement": {"start": 0.0, "source_start": 0.0, "duration": 3.25},
                        "by_box": {
                            "box_1": {"offset": 0.0, "source_start": 0.0, "duration": 1.625},
                            "box_2": {"offset": 0.0, "source_start": 1.625, "duration": 1.625},
                        },
                    },
                }
            ]
            base_dialogue = {
                "version": 1,
                "cues": [
                    {
                        "id": "d1",
                        "recording": {"slot": "audio1", "file": audio_file},
                        "start": 0.25,
                        "end": 1.0,
                        "text": "RAW BOX ONE LINE",
                        "speaker": "A",
                        "portrayal": "on_screen",
                    },
                    {
                        "id": "d2",
                        "recording": {"slot": "audio1", "file": audio_file},
                        "start": 2.0,
                        "end": 2.75,
                        "text": "RAW BOX TWO LINE",
                        "speaker": "B",
                        "portrayal": "on_screen",
                    },
                ],
                "observed": [],
            }

            # Case A: trim_in + disabled on box_1
            tl_trim_disabled = {
                "version": 1,
                "requires": ["box-audio-windows-1"],
                "boxes": [
                    {"id": "box_1", "frames": 39, "prompt": "harbor", "trim_in": 12, "disabled": True},
                    {"id": "box_2", "frames": 39, "prompt": "lighthouse", "cut": True},
                ],
                "audio_clips": base_audio_clips,
                "dialogue": base_dialogue,
            }
            pf_td = cd.preflight_continuous_export(
                folder,
                "edited_seq",
                timeline=tl_trim_disabled,
                export_subtitles=True,
                burn_in_captions=True,
            )
            self.assertTrue(pf_td["eligible"])
            self.assertTrue(
                any("subtitle/caption timing" in n and "trim_in" in n and "disabled" in n for n in pf_td["notes"]),
                f"Expected raw-clock subtitle note in preflight notes: {pf_td['notes']}",
            )

            art_td = {}
            out_td, info_td = cd.export_continuous_latent(
                folder,
                "edited_seq",
                vae,
                audio_vae=audio_vae,
                export_subtitles=True,
                subtitle_format="srt",
                subtitle_source="dialogue",
                burn_in_captions=True,
                timeline=tl_trim_disabled,
                output_suffix="_trim_disabled",
                artifacts=art_td,
            )
            frames_td = self._decode_video_frames(out_td)
            self.assertEqual(len(frames_td), 78)
            # Box 1 cue [0.25s, 1.0s) is burned at frame 12 (0.5s) even though box_1 is disabled & trimmed
            self.assertGreater(float(frames_td[12].max()), 180.0)
            # Box 2 cue [2.0s, 2.75s) is burned at frame 54 (2.25s) on raw clock (not shifted earlier by trim_in/disabled)
            self.assertGreater(float(frames_td[54].max()), 180.0)
            srt_td = Path(art_td["subtitles"][0]["path"]).read_text(encoding="utf-8")
            self.assertIn("RAW BOX ONE LINE", srt_td)
            self.assertIn("00:00:00,250 --> 00:00:01,000", srt_td)
            self.assertIn("RAW BOX TWO LINE", srt_td)
            self.assertIn("00:00:02,000 --> 00:00:02,750", srt_td)
            self.assertIn("subtitle/caption timing projected onto raw decoded segment frames", info_td)

            # Case B: allow_ignored_edits=True with speed=2.0 on box_1
            tl_speed = {
                "version": 1,
                "requires": ["box-audio-windows-1"],
                "boxes": [
                    {"id": "box_1", "frames": 39, "prompt": "harbor", "speed": 2.0},
                    {"id": "box_2", "frames": 39, "prompt": "lighthouse", "cut": True},
                ],
                "audio_clips": base_audio_clips,
                "dialogue": base_dialogue,
            }
            pf_spd = cd.preflight_continuous_export(
                folder,
                "edited_seq",
                timeline=tl_speed,
                export_subtitles=True,
            )
            self.assertTrue(
                any("subtitle/caption timing" in n and "speed" in n for n in pf_spd["notes"]),
                f"Expected raw-clock subtitle note for speed in preflight notes: {pf_spd['notes']}",
            )

            art_spd = {}
            out_spd, info_spd = cd.export_continuous_latent(
                folder,
                "edited_seq",
                vae,
                audio_vae=audio_vae,
                allow_ignored_edits=True,
                export_subtitles=True,
                subtitle_format="srt",
                subtitle_source="dialogue",
                burn_in_captions=True,
                timeline=tl_speed,
                output_suffix="_speed_raw",
                artifacts=art_spd,
            )
            frames_spd = self._decode_video_frames(out_spd)
            self.assertEqual(len(frames_spd), 78)
            self.assertGreater(float(frames_spd[12].max()), 180.0)
            self.assertGreater(float(frames_spd[54].max()), 180.0)
            srt_spd = Path(art_spd["subtitles"][0]["path"]).read_text(encoding="utf-8")
            self.assertIn("00:00:00,250 --> 00:00:01,000", srt_spd)
            self.assertIn("00:00:02,000 --> 00:00:02,750", srt_spd)
            self.assertIn("subtitle/caption timing projected onto raw decoded segment frames", info_spd)
            self.assertIn("speed", info_spd)

    def test_sparse_manifest_unrendered_preceding_segment_shifts_global_cues_and_notes(self):
        """Exporting segment 2 from a sparse manifest where segment 1 is unrendered uses
        rules.played_frames(parsed_timeline, 0) for the preceding offset and detects preceding timing edits."""
        torch = self.torch
        timing = self.timing
        store = self.store
        cd = self.continuous_decode
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "sparse_seq")
            os.makedirs(folder, exist_ok=True)
            width, height = 160, 96
            n_frames = 39
            v_lat = torch.zeros((1, 24, timing.tokens_for_frames(n_frames), height // 16, width // 16), dtype=torch.float32)
            a_lat = torch.zeros((1, 32, 2, timing.ticks_for_frames(n_frames)), dtype=torch.float32)
            entry_2 = {
                "index": 2,
                "stem": "seg_0002",
                "frames": n_frames,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": width,
                "latent_height": height,
                "audio_sample_rate": 32000,
                "created": "2026-12-29T10:00:02",
                "timeline": {"box": "box_2"},
            }
            store.save_segment(folder, entry_2, v_lat, a_lat, None)
            store.write_manifest(folder, {"segments": [entry_2]})

            audio_file = {"type": "input", "subfolder": "", "filename": "unanchored.wav"}
            # Unrendered box_1 has 39 frames (1.625s) and trim_in=12; rendered box_2 has 39 frames (cut=True).
            tl = {
                "version": 1,
                "boxes": [
                    {"id": "box_1", "frames": 39, "prompt": "harbor dusk", "trim_in": 12},
                    {"id": "box_2", "frames": 39, "prompt": "lighthouse beam", "cut": True},
                ],
                "audio_clips": [
                    {
                        "slot": "audio1",
                        "file": audio_file,
                        "start": 0.0,
                        "source_start": 0.0,
                        "duration": 3.25,
                    }
                ],
                "dialogue": {
                    "version": 1,
                    "cues": [
                        {
                            "id": "d1",
                            "recording": {"slot": "audio1", "file": audio_file},
                            "start": 0.25,
                            "end": 1.0,
                            "text": "UNRENDERED BOX ONE DLG",
                            "speaker": "",
                            "portrayal": "voiceover",
                        },
                        {
                            "id": "d2",
                            "recording": {"slot": "audio1", "file": audio_file},
                            "start": 2.0,
                            "end": 2.75,
                            "text": "SPARSE BOX TWO DLG",
                            "speaker": "",
                            "portrayal": "voiceover",
                        },
                    ],
                    "observed": [],
                },
                "timed_text": {
                    "version": 1,
                    "source_name": "sparse.srt",
                    "source_sha256": "4" * 64,
                    "direction": "ltr",
                    "enabled": True,
                    "sync_audio": False,
                    "audio_slot": "audio1",
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 3.25,
                    "cues": [
                        {"id": "c1", "start": 0.25, "end": 1.0, "text": "UNRENDERED BOX ONE TT"},
                        {"id": "c2", "start": 2.0, "end": 2.75, "text": "SPARSE BOX TWO TT"},
                    ],
                },
            }

            pf = cd.preflight_continuous_export(
                folder,
                "sparse_seq",
                first_segment=2,
                last_segment=2,
                timeline=tl,
                export_subtitles=True,
                burn_in_captions=True,
            )
            self.assertTrue(pf["eligible"])
            self.assertTrue(
                any("subtitle/caption timing" in n and "trim_in" in n for n in pf["notes"]),
                f"Expected raw-clock note for unrendered box_1 trim_in: {pf['notes']}",
            )

            vae = self._make_mock_video_vae(width=width, height=height)
            audio_vae = self._make_mock_audio_vae(sample_rate=32000, amplitude=0.06)
            artifacts = {}
            out_path, info = cd.export_continuous_latent(
                folder,
                "sparse_seq",
                vae,
                audio_vae=audio_vae,
                first_segment=2,
                last_segment=2,
                export_subtitles=True,
                subtitle_format="srt",
                subtitle_source="both",
                burn_in_captions=True,
                timeline=tl,
                output_suffix="_sparse_s2",
                artifacts=artifacts,
            )
            frames = self._decode_video_frames(out_path)
            self.assertEqual(len(frames), 39)
            self.assertLess(float(frames[6].max()), 80.0)
            self.assertGreater(float(frames[18].max()), 180.0)
            self.assertIn("subtitle/caption timing projected onto raw decoded segment frames", info)
            self.assertIn("trim_in", info)

            self.assertEqual(len(artifacts["subtitles"]), 1)
            self.assertIsNone(artifacts["subtitles"][0]["in_frame"])
            self.assertIsNone(artifacts["subtitles"][0]["out_frame"])
            srt_text = Path(artifacts["subtitles"][0]["path"]).read_text(encoding="utf-8")
            self.assertIn("SPARSE BOX TWO TT", srt_text)
            self.assertIn("SPARSE BOX TWO DLG", srt_text)
            self.assertNotIn("UNRENDERED BOX ONE TT", srt_text)
            self.assertNotIn("UNRENDERED BOX ONE DLG", srt_text)
            self.assertIn("00:00:00,375 --> 00:00:01,125", srt_text)

    def test_loop_trim_clips_subtitles_at_trimmed_final_frame(self):
        """loop_trim=True trims the final frame (78 -> 77 frames = 3.208s) and clips subtitle cues cleanly."""
        cd = self.continuous_decode
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "loop_trim_seq")
            self._create_two_scene_sequence(folder, width=160, height=96)

            tl = {
                "version": 1,
                "boxes": [
                    {"id": "box_1", "frames": 39, "prompt": "harbor dusk"},
                    {"id": "box_2", "frames": 39, "prompt": "lighthouse beam", "cut": True},
                ],
                "timed_text": {
                    "version": 1,
                    "source_name": "loop_trim.srt",
                    "source_sha256": "5" * 64,
                    "direction": "ltr",
                    "enabled": True,
                    "sync_audio": False,
                    "audio_slot": "audio1",
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 3.5,
                    "cues": [
                        {"id": "c_tail", "start": 2.5, "end": 3.25, "text": "CLIPPED AT LOOP TRIM"},
                        {"id": "c_after", "start": 3.21, "end": 3.4, "text": "DROPPED AFTER TRIM"},
                    ],
                },
            }

            vae = self._make_mock_video_vae(width=160, height=96)
            audio_vae = self._make_mock_audio_vae(sample_rate=32000, amplitude=0.06)
            artifacts = {}
            out_path, _info = cd.export_continuous_latent(
                folder,
                "loop_trim_seq",
                vae,
                audio_vae=audio_vae,
                loop_trim=True,
                export_subtitles=True,
                subtitle_format="srt",
                subtitle_source="timed_text",
                timeline=tl,
                output_suffix="_loop_trim",
                artifacts=artifacts,
            )
            frames = self._decode_video_frames(out_path)
            self.assertEqual(len(frames), 77)
            self.assertEqual(artifacts["output_frames"], 77)
            self.assertEqual(len(artifacts["subtitles"]), 1)
            self.assertIsNone(artifacts["subtitles"][0]["in_frame"])
            self.assertIsNone(artifacts["subtitles"][0]["out_frame"])
            srt_text = Path(artifacts["subtitles"][0]["path"]).read_text(encoding="utf-8")
            self.assertIn("CLIPPED AT LOOP TRIM", srt_text)
            self.assertNotIn("DROPPED AFTER TRIM", srt_text)
            # 77 / 24 = 3.208333...s -> 3208ms
            self.assertIn("00:00:02,500 --> 00:00:03,208", srt_text)


if __name__ == "__main__":
    unittest.main()
