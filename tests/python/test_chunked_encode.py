"""Unit tests for the shared streaming chunked Video + Audio VAE encoder and GPU Flatten safety cap."""

from __future__ import annotations

import atexit
import contextlib
import copy
import json
import math
import os
import shutil
import sys
import tempfile
import types
import unittest
from types import SimpleNamespace
from unittest import mock

import av
import numpy as np
import torch
import torch.nn.functional as F


def _bootstrap_comfy_or_stubs():
    """Use real ComfyUI CPU when COMFY_ROOT is configured; otherwise install minimal stubs."""
    if os.environ.get("COMFY_ROOT"):
        from tests.continuity_support import enable_comfy_cpu

        enable_comfy_cpu()
        import comfy.model_management as mm

        return mm

    if "comfy.model_management" in sys.modules:
        return sys.modules["comfy.model_management"]

    class InterruptProcessingException(Exception):
        pass

    comfy_pkg = types.ModuleType("comfy")
    comfy_pkg.__path__ = []
    mm = types.ModuleType("comfy.model_management")
    mm.InterruptProcessingException = InterruptProcessingException
    mm._interrupted = False
    mm._free_memory = 16 * 1024**3

    def _throw_if_interrupted():
        if mm._interrupted:
            raise InterruptProcessingException("Processing interrupted")

    @contextlib.contextmanager
    def _cuda_device_context(_device):
        yield

    mm.throw_exception_if_processing_interrupted = _throw_if_interrupted
    mm.cuda_device_context = _cuda_device_context
    mm.get_free_memory = lambda _device=None: mm._free_memory

    nt = types.ModuleType("comfy.nested_tensor")

    class _NestedTensor:
        is_nested = True

        def __init__(self, tensors):
            self.tensors = list(tensors)

    nt.NestedTensor = _NestedTensor
    comfy_pkg.model_management = mm
    comfy_pkg.nested_tensor = nt
    sys.modules["comfy"] = comfy_pkg
    sys.modules["comfy.model_management"] = mm
    sys.modules["comfy.nested_tensor"] = nt

    if "folder_paths" not in sys.modules:
        fp = types.ModuleType("folder_paths")
        fp._output_dir = tempfile.mkdtemp(prefix="h3c-chunked-encode-stub-")
        atexit.register(shutil.rmtree, fp._output_dir, True)
        fp.get_output_directory = lambda: fp._output_dir
        fp.get_input_directory = lambda: fp._output_dir
        fp.get_temp_directory = lambda: fp._output_dir
        fp.get_system_user_directory = lambda *_a: fp._output_dir
        sys.modules["folder_paths"] = fp

    if "comfy_api.latest" not in sys.modules:
        comfy_api = types.ModuleType("comfy_api")
        latest = types.ModuleType("comfy_api.latest")
        io_mod = types.ModuleType("comfy_api.latest.io")
        ui_mod = types.ModuleType("comfy_api.latest.ui")
        input_impl = types.ModuleType("comfy_api.latest._input_impl")
        video_types = types.ModuleType("comfy_api.latest._input_impl.video_types")

        class _NodeOutput(tuple):
            def __new__(cls, *args, ui=None):
                obj = super().__new__(cls, args)
                obj.ui = ui
                return obj

        class _ComfyNode:
            hidden = None

        class _TypeFactory:
            def __init__(self, name="ANY"):
                self.name = name

            def Input(self, *args, **kwargs):
                return (self.name, args, kwargs)

            def Output(self, *args, **kwargs):
                return (self.name, args, kwargs)

        io_mod.ComfyNode = _ComfyNode
        io_mod.NodeOutput = _NodeOutput
        io_mod.Schema = lambda **kwargs: kwargs
        io_mod.Custom = lambda name: _TypeFactory(name)
        for type_name in ("String", "Int", "Float", "Boolean", "Combo", "Vae", "Latent", "Image", "Audio", "Model"):
            setattr(io_mod, type_name, _TypeFactory(type_name))
        io_mod.Hidden = SimpleNamespace(extra_pnginfo="extra_pnginfo", prompt="prompt", unique_id="unique_id")
        ui_mod.PreviewText = lambda text: {"text": text}
        video_types.set_video_color_properties = lambda *_args, **_kwargs: None
        video_types.video_stream_color_space = lambda *_args, **_kwargs: "sRGB"

        latest.io = io_mod
        latest.ui = ui_mod
        latest._input_impl = input_impl
        input_impl.video_types = video_types
        comfy_api.latest = latest
        sys.modules["comfy_api"] = comfy_api
        sys.modules["comfy_api.latest"] = latest
        sys.modules["comfy_api.latest.io"] = io_mod
        sys.modules["comfy_api.latest.ui"] = ui_mod
        sys.modules["comfy_api.latest._input_impl"] = input_impl
        sys.modules["comfy_api.latest._input_impl.video_types"] = video_types

    if "comfy_extras.nodes_minimax_h3" not in sys.modules:
        ce = types.ModuleType("comfy_extras")
        ce.__path__ = []
        h3_mod = types.ModuleType("comfy_extras.nodes_minimax_h3")
        audio_mod = types.ModuleType("comfy_extras.nodes_audio")
        audio_mod.load = lambda *_a, **_kw: (torch.zeros((1, 2, 1)), 32000)
        video_mod = types.ModuleType("comfy_extras.nodes_video")
        sys.modules["comfy_extras"] = ce
        sys.modules["comfy_extras.nodes_minimax_h3"] = h3_mod
        sys.modules["comfy_extras.nodes_audio"] = audio_mod
        sys.modules["comfy_extras.nodes_video"] = video_mod

    if "comfy_execution.graph_utils" not in sys.modules:
        exec_pkg = types.ModuleType("comfy_execution")
        exec_pkg.__path__ = []
        gu = types.ModuleType("comfy_execution.graph_utils")
        gu.ExecutionBlocker = type("ExecutionBlocker", (), {"__init__": lambda self, *_a, **_kw: None})
        gu.is_link = lambda _v: False
        sys.modules["comfy_execution"] = exec_pkg
        sys.modules["comfy_execution.graph_utils"] = gu

    if "server" not in sys.modules:
        srv = types.ModuleType("server")
        srv.PromptServer = SimpleNamespace(instance=None)
        sys.modules["server"] = srv

    return mm


_MM = _bootstrap_comfy_or_stubs()

from h3_continuity import chunked_encode, flatten, imported_videos, media, store, timeline as rules, timing  # noqa: E402
from h3_continuity.interrupt import check_interrupted  # noqa: E402


def _write_test_mp4(path: str, width: int, height: int, frames: int, fps: int = 24) -> None:
    """Write a deterministic H.264 MP4 where every frame has a distinct RGB signature."""
    with av.open(path, mode="w") as container:
        vstream = media._add_video_stream(container, fps, width, height, crf=12, codec="H.264", preset="veryfast")
        for idx in range(frames):
            arr = np.zeros((height, width, 3), dtype=np.uint8)
            arr[:, :, 0] = (idx * 7 + 13) % 256
            arr[:, :, 1] = (idx * 3 + 50) % 256
            arr[:, :, 2] = (255 - (idx * 5) % 256)
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            frame = frame.reformat(
                width=width,
                height=height,
                format=vstream.pix_fmt,
                dst_colorspace=vstream.codec_context.colorspace,
            )
            container.mux(vstream.encode(frame))
        container.mux(vstream.encode(None))


def _frames_to_token_features(frames: torch.Tensor) -> torch.Tensor:
    """Aggregate [T, H, W, 3] on the H3 17k+5 grid into per-token features [1, 24, Toks, H/16, W/16]."""
    t, h, w, _ = frames.shape
    toks = timing.tokens_for_frames(t)
    lh, lw = h // 16, w // 16
    # Spatial downsample to [T, 3, lh, lw]
    x = frames.permute(0, 3, 1, 2).float()
    x = F.avg_pool2d(x, kernel_size=16, stride=16)  # [T, 3, lh, lw]
    # Group frames into exact H3 FRAME_PER_TOKEN = (1, 4, 4, 4, 4) spans
    spans = []
    cursor = 0
    for k in range(toks):
        n = timing.FRAME_PER_TOKEN[k % 5]
        spans.append(x[cursor : cursor + n].mean(dim=0))
        cursor += n
    tok_rgb = torch.stack(spans, dim=1).unsqueeze(0)  # [1, 3, toks, lh, lw]
    # Expand 3 channels to 24 deterministic channels
    return tok_rgb.repeat(1, 8, 1, 1, 1)


class _FiniteRFCausalVideoVAE:
    """Synthetic causal Video VAE whose token t depends on tokens [t - rf .. t] (rf <= 5 tokens = 17 frames)."""

    def __init__(self, *, rf_tokens: int = 4, memory_per_frame: int | None = None):
        self.first_stage_model = SimpleNamespace(noncausal=False, tokens_chunk_size=16)
        self.device = torch.device("cpu")
        self.vae_dtype = torch.float32
        self.rf_tokens = rf_tokens
        self.memory_per_frame = memory_per_frame
        self.encode_calls: list[tuple[int, int, int]] = []
        weights = torch.linspace(0.2, 1.0, rf_tokens + 1, dtype=torch.float32)
        self.kernel = (weights / weights.sum()).view(1, 1, rf_tokens + 1)

    def memory_used_encode(self, shape, _dtype):
        if self.memory_per_frame is None:
            return 0
        return int(shape[2]) * self.memory_per_frame

    def encode(self, frames: torch.Tensor) -> torch.Tensor:
        self.encode_calls.append((int(frames.shape[0]), int(frames.shape[1]), int(frames.shape[2])))
        base = _frames_to_token_features(frames)  # [1, 24, Toks, lh, lw]
        b, c, toks, lh, lw = base.shape
        flat = base.permute(0, 1, 3, 4, 2).reshape(b * c * lh * lw, 1, toks)
        padded = F.pad(flat, (self.rf_tokens, 0), mode="replicate")
        out = F.conv1d(padded, self.kernel)
        return out.reshape(b, c, lh, lw, toks).permute(0, 1, 4, 2, 3).contiguous()


class _FiniteRFNonCausalVideoVAE:
    """Synthetic non-causal ViT3D Video VAE whose token t depends on [t - half_rf .. t + half_rf] (half_rf <= 5)."""

    def __init__(self, *, half_rf: int = 4, memory_per_frame: int | None = None):
        self.first_stage_model = SimpleNamespace(noncausal=True, decoder=SimpleNamespace(block=5))
        self.device = torch.device("cpu")
        self.vae_dtype = torch.float32
        self.half_rf = half_rf
        self.memory_per_frame = memory_per_frame
        self.encode_calls: list[tuple[int, int, int]] = []
        pos = torch.linspace(-1.0, 1.0, 2 * half_rf + 1, dtype=torch.float32)
        weights = 0.25 + 0.75 * torch.cos(0.5 * math.pi * pos).pow(2)
        self.kernel = (weights / weights.sum()).view(1, 1, 2 * half_rf + 1)

    def memory_used_encode(self, shape, _dtype):
        if self.memory_per_frame is None:
            return 0
        return int(shape[2]) * self.memory_per_frame

    def encode(self, frames: torch.Tensor) -> torch.Tensor:
        self.encode_calls.append((int(frames.shape[0]), int(frames.shape[1]), int(frames.shape[2])))
        base = _frames_to_token_features(frames)
        b, c, toks, lh, lw = base.shape
        flat = base.permute(0, 1, 3, 4, 2).reshape(b * c * lh * lw, 1, toks)
        padded = F.pad(flat, (self.half_rf, self.half_rf), mode="replicate")
        out = F.conv1d(padded, self.kernel)
        return out.reshape(b, c, lh, lw, toks).permute(0, 1, 4, 2, 3).contiguous()


class _GenericVideoVAE:
    """Generic/wrapped Video VAE exposing only .encode() with no first_stage_model."""

    def __init__(self):
        self.encode_calls: list[tuple[int, int, int]] = []

    def encode(self, frames: torch.Tensor) -> torch.Tensor:
        self.encode_calls.append((int(frames.shape[0]), int(frames.shape[1]), int(frames.shape[2])))
        return _frames_to_token_features(frames)


class _CalibratedProxyVAE:
    """Proxy mirroring CalibratedVAEWrapper: delegates attributes and transforms .encode() output."""

    def __init__(self, inner):
        self._vae = inner
        self.proxy_calls = 0

    def encode(self, frames: torch.Tensor) -> torch.Tensor:
        self.proxy_calls += 1
        return self._vae.encode(frames) * 1.1

    def __getattr__(self, name: str):
        return getattr(self._vae, name)


class _FiniteRFAudioVAE:
    """Deterministic stereo Audio VAE encoder (32 kHz <-> 40 Hz, hop=800) with finite tick receptive field."""

    audio_sample_rate = 32000
    upscale_ratio = 800

    def __init__(self, *, half_rf: int = 31):
        self.half_rf = half_rf
        self.encode_calls: list[tuple[int, int, int]] = []
        gen = torch.Generator().manual_seed(20261228)
        k = torch.randn((32, 1, 2 * half_rf + 1), generator=gen, dtype=torch.float32)
        pos = torch.linspace(-1.0, 1.0, 2 * half_rf + 1)
        env = 0.25 + 0.75 * torch.cos(0.5 * math.pi * pos).pow(2)
        self.kernel = k * env.view(1, 1, -1) / math.sqrt(float(2 * half_rf + 1))

    def encode(self, wave_blc: torch.Tensor) -> torch.Tensor:
        # wave_blc: [B, L, 2] -> [B, 32, 2, T]
        self.encode_calls.append(tuple(int(x) for x in wave_blc.shape))
        b, samples, ch = wave_blc.shape
        ticks = max(1, round(samples / self.upscale_ratio))
        need = ticks * self.upscale_ratio
        x = wave_blc.float().movedim(-1, 1)  # [B, C, L]
        if x.shape[-1] < need:
            x = F.pad(x, (0, need - x.shape[-1]))
        else:
            x = x[..., :need]
        # Downsample strictly within each 800-sample tick, then apply finite-RF conv over tick axis.
        per_tick = x.reshape(b * ch, 1, ticks, self.upscale_ratio).mean(dim=-1)  # [B*C, 1, T]
        y = F.conv1d(per_tick, self.kernel, padding=self.half_rf)  # [B*C, 32, T]
        return y.reshape(b, ch, 32, ticks).permute(0, 2, 1, 3).contiguous()


class ChunkedEncodeTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-chunked-encode-")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_variant_detection_and_chunk_plan_token_invariants(self):
        causal = _FiniteRFCausalVideoVAE()
        noncausal = _FiniteRFNonCausalVideoVAE()
        generic = _GenericVideoVAE()
        proxy = _CalibratedProxyVAE(noncausal)

        self.assertEqual(chunked_encode.detect_video_vae_variant(causal), "causal")
        self.assertEqual(chunked_encode.detect_video_vae_variant(noncausal), "noncausal")
        self.assertEqual(chunked_encode.detect_video_vae_variant(generic), "generic")
        self.assertEqual(chunked_encode.detect_video_vae_variant(proxy), "noncausal")

        for grid_frames in (5, 22, 39, 56, 73, 90, 107, 124, 141, 209, 362, 991):
            expected_tokens = timing.tokens_for_frames(grid_frames)
            for vae in (causal, noncausal, generic):
                variant = chunked_encode.detect_video_vae_variant(vae)
                max_cf = 73 if variant == "noncausal" else 56
                _, chunks = chunked_encode.plan_video_encode_chunks(
                    vae, grid_frames, 64, 64, max_chunk_frames=max_cf
                )
                self.assertGreaterEqual(len(chunks), 1)
                self.assertEqual(chunks[0].start_frame, 0)
                self.assertEqual(chunks[-1].end_frame, grid_frames)
                self.assertEqual(sum(c.kept_tokens for c in chunks), expected_tokens)
                for idx, ch in enumerate(chunks):
                    self.assertEqual((ch.frame_count - 5) % 17, 0)
                    if idx > 0:
                        self.assertGreaterEqual(ch.start_frame, chunks[idx - 1].start_frame)
                        self.assertGreater(ch.end_frame, chunks[idx - 1].end_frame)
                        # Leading 17-frame (5-token) outer discard halo on all chunks after the first.
                        self.assertEqual(ch.keep_token_start, 5)
                        if variant == "noncausal":
                            self.assertEqual(ch.blend_in_tokens, 5)
                    else:
                        self.assertEqual(ch.blend_in_tokens, 0)
                    if idx < len(chunks) - 1 and variant == "noncausal":
                        # Trailing 2-block overlap: 5 blend_out tokens + 5 outer discard + 2 tail tokens = 12.
                        chunk_toks = timing.tokens_for_frames(ch.frame_count)
                        self.assertEqual(ch.blend_out_tokens, 5)
                        self.assertEqual(chunk_toks - (ch.keep_token_end + ch.blend_out_tokens), 7)
                    else:
                        self.assertEqual(ch.blend_out_tokens, 0)

    def test_vram_bounded_chunk_selection_respects_free_vram_and_single_pass_fast_path(self):
        # Single-pass fast path when full clip fits in VRAM budget
        vae_ok = _FiniteRFCausalVideoVAE(memory_per_frame=10_000_000)  # 10 MB/frame -> 107f = 1.07 GB < 0.85 * 16 GB
        _, single_chunks = chunked_encode.plan_video_encode_chunks(
            vae_ok, 107, 320, 192, free_vram_bytes=16 * 1024**3
        )
        self.assertEqual(len(single_chunks), 1)
        self.assertEqual(single_chunks[0].frame_count, 107)

        # Multi-chunk when VRAM budget is tight (100 MB/frame, 10 GB free -> 7 GB budget -> ~69f -> 56f chunk)
        vae_tight = _FiniteRFNonCausalVideoVAE(memory_per_frame=100_000_000)
        _, multi_chunks = chunked_encode.plan_video_encode_chunks(
            vae_tight, 141, 320, 192, free_vram_bytes=10 * 1024**3
        )
        self.assertGreater(len(multi_chunks), 1)
        for ch in multi_chunks:
            self.assertLessEqual(ch.frame_count, 73)
        self.assertEqual(sum(c.kept_tokens for c in multi_chunks), timing.tokens_for_frames(141))

    def test_reclaimable_vram_budget_avoids_four_block_collapse_and_deducts_vae_weights(self):
        from h3_continuity import vram_fit

        gib = 1024**3
        mib = 1024**2

        class _LoadedModelEntry:
            def __init__(self, patcher, loaded_bytes, device):
                self.model = patcher
                self._loaded_bytes = loaded_bytes
                self.device = device

            def model_loaded_memory(self):
                return self._loaded_bytes

        class _SizedPatcher:
            def __init__(self, *, model_bytes=0, loaded_bytes=0, load_device=None, dynamic=False):
                self._model_bytes = model_bytes
                self._loaded_bytes = loaded_bytes
                self.load_device = load_device
                self._dynamic = dynamic

            def model_size(self):
                return self._model_bytes

            def loaded_size(self):
                return self._loaded_bytes

            def is_dynamic(self):
                return self._dynamic

        cuda_dev = torch.device("cuda:0")

        # 1. Reclaimable DiT/CLIP memory: raw free is 512 MiB, but 12 GiB is reclaimable.
        #    141f noncausal clip at 50 MiB/frame (~7.05 GiB) fits in single-pass (< 0.85 * 12 GiB)
        #    instead of collapsing to 4-block (73f) windows.
        vae_reclaim = _FiniteRFNonCausalVideoVAE(memory_per_frame=50 * mib)
        vae_reclaim.device = cuda_dev
        with (
            mock.patch.object(_MM, "get_free_memory", return_value=512 * mib, create=True),
            mock.patch.object(vram_fit, "effective_free_vram", return_value=(12 * gib, 16 * gib)) as mock_eff,
        ):
            _, chunks = chunked_encode.plan_video_encode_chunks(vae_reclaim, 141, 320, 192)
        mock_eff.assert_called_once_with(cuda_dev)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].frame_count, 141)

        # 2. Unloaded Video VAE weight deduction: effective_free = 10 GiB, unloaded VAE = 2 GiB -> 8 GiB net.
        #    141f clip at 50 MiB/frame = 7050 MiB (~6.88 GiB):
        #    - Without deduction: 7050 MiB < 0.85 * 10 GiB (8704 MiB) -> would wrongly pick single-pass.
        #    - With deduction: 7050 MiB >= 0.85 * 8 GiB (6963 MiB) -> switches to multi-chunk safely.
        vae_unloaded = _FiniteRFNonCausalVideoVAE(memory_per_frame=50 * mib)
        vae_unloaded.device = cuda_dev
        vae_unloaded.patcher = _SizedPatcher(model_bytes=2 * gib, loaded_bytes=0, load_device=cuda_dev, dynamic=False)
        with (
            mock.patch.object(vram_fit, "effective_free_vram", return_value=(10 * gib, 16 * gib)),
            mock.patch.object(_MM, "current_loaded_models", [], create=True),
        ):
            self.assertEqual(chunked_encode._get_free_vram_bytes(cuda_dev, vae=vae_unloaded), 8 * gib)
            _, unloaded_chunks = chunked_encode.plan_video_encode_chunks(vae_unloaded, 141, 320, 192)
        self.assertGreater(len(unloaded_chunks), 1)
        self.assertEqual(sum(c.kept_tokens for c in unloaded_chunks), timing.tokens_for_frames(141))

        # 3. Loaded static VAE (full & partial) subtracts weights once, never twice.
        vae_static = _FiniteRFNonCausalVideoVAE(memory_per_frame=50 * mib)
        vae_static.device = cuda_dev
        vae_static.patcher = _SizedPatcher(model_bytes=2 * gib, loaded_bytes=2 * gib, load_device=cuda_dev, dynamic=False)
        vae_partial = _FiniteRFNonCausalVideoVAE(memory_per_frame=50 * mib)
        vae_partial.device = cuda_dev
        vae_partial.patcher = _SizedPatcher(model_bytes=2 * gib, loaded_bytes=512 * mib, load_device=cuda_dev, dynamic=False)
        with (
            mock.patch.object(vram_fit, "effective_free_vram", return_value=(10 * gib, 16 * gib)),
            mock.patch.object(
                _MM,
                "current_loaded_models",
                [
                    _LoadedModelEntry(vae_static.patcher, 2 * gib, cuda_dev),
                    _LoadedModelEntry(vae_partial.patcher, 512 * mib, cuda_dev),
                ],
                create=True,
            ),
        ):
            self.assertEqual(chunked_encode._get_free_vram_bytes(cuda_dev, vae=vae_static), 8 * gib)
            self.assertEqual(chunked_encode._get_free_vram_bytes(cuda_dev, vae=vae_partial), 8 * gib)

        # 4. Dynamic VAEs: non-Aimdo excludes already-loaded weights (only deducts unloaded tail),
        #    while Aimdo-enabled deducts loaded VBAR bytes too.
        vae_dyn_loaded = _FiniteRFNonCausalVideoVAE(memory_per_frame=50 * mib)
        vae_dyn_loaded.device = cuda_dev
        vae_dyn_loaded.patcher = _SizedPatcher(model_bytes=2 * gib, loaded_bytes=2 * gib, load_device=cuda_dev, dynamic=True)
        vae_dyn_partial = _FiniteRFNonCausalVideoVAE(memory_per_frame=50 * mib)
        vae_dyn_partial.device = cuda_dev
        vae_dyn_partial.patcher = _SizedPatcher(model_bytes=2 * gib, loaded_bytes=512 * mib, load_device=cuda_dev, dynamic=True)

        @contextlib.contextmanager
        def _patch_comfy_memory_management(fake_mem):
            with contextlib.ExitStack() as stack:
                stack.enter_context(mock.patch.dict(sys.modules, {"comfy.memory_management": fake_mem}))
                comfy_pkg = sys.modules.get("comfy")
                if comfy_pkg is not None:
                    stack.enter_context(mock.patch.object(comfy_pkg, "memory_management", fake_mem, create=True))
                yield

        fake_mem_off = types.ModuleType("comfy.memory_management")
        fake_mem_off.aimdo_enabled = False
        with (
            _patch_comfy_memory_management(fake_mem_off),
            mock.patch.object(vram_fit, "effective_free_vram", return_value=(10 * gib, 16 * gib)),
            mock.patch.object(
                _MM,
                "current_loaded_models",
                [_LoadedModelEntry(vae_dyn_loaded.patcher, 2 * gib, cuda_dev)],
                create=True,
            ),
        ):
            self.assertEqual(chunked_encode._get_free_vram_bytes(cuda_dev, vae=vae_dyn_loaded), 10 * gib)
            self.assertEqual(chunked_encode._get_free_vram_bytes(cuda_dev, vae=vae_dyn_partial), 10 * gib - 1536 * mib)

        fake_mem_on = types.ModuleType("comfy.memory_management")
        fake_mem_on.aimdo_enabled = True
        with (
            _patch_comfy_memory_management(fake_mem_on),
            mock.patch.object(vram_fit, "effective_free_vram", return_value=(10 * gib, 16 * gib)),
            mock.patch.object(_MM, "current_loaded_models", [], create=True),
        ):
            self.assertEqual(chunked_encode._get_free_vram_bytes(cuda_dev, vae=vae_dyn_loaded), 8 * gib)
            self.assertEqual(chunked_encode._get_free_vram_bytes(cuda_dev, vae=vae_dyn_partial), 8 * gib)

        # 5. Untracked patcher, missing patcher (CalibratedProxy / Generic VAE), and clamping to >= 1 byte.
        proxy_no_patcher = _CalibratedProxyVAE(_GenericVideoVAE())
        vae_untracked = _FiniteRFNonCausalVideoVAE(memory_per_frame=50 * mib)
        vae_untracked.patcher = _SizedPatcher(model_bytes=2 * gib, loaded_bytes=2 * gib, load_device=cuda_dev, dynamic=False)
        with (
            mock.patch.object(vram_fit, "effective_free_vram", return_value=(10 * gib, 16 * gib)),
            mock.patch.object(_MM, "current_loaded_models", [], create=True),
        ):
            self.assertEqual(vram_fit.vae_vram_deduction_bytes(proxy_no_patcher, cuda_dev), 0)
            self.assertEqual(chunked_encode._get_free_vram_bytes(cuda_dev, vae=proxy_no_patcher), 10 * gib)
            self.assertEqual(vram_fit.vae_vram_deduction_bytes(vae_untracked, cuda_dev), 0)
            self.assertEqual(chunked_encode._get_free_vram_bytes(cuda_dev, vae=vae_untracked), 10 * gib)

        with (
            mock.patch.object(vram_fit, "effective_free_vram", return_value=(1 * gib, 16 * gib)),
            mock.patch.object(_MM, "current_loaded_models", [], create=True),
        ):
            # 1 GiB effective - 2 GiB unloaded VAE clamps to 1 byte (never <= 0).
            self.assertEqual(chunked_encode._get_free_vram_bytes(cuda_dev, vae=vae_unloaded), 1)

        # 6. End-to-end with real vram_fit.effective_free_vram: DiT (10 GiB) + raw (1 GiB) on cuda:0.
        dit_patcher = _SizedPatcher(model_bytes=10 * gib, loaded_bytes=10 * gib, load_device=cuda_dev, dynamic=False)
        with (
            _patch_comfy_memory_management(fake_mem_off),
            mock.patch.object(torch.cuda, "current_device", return_value=0),
            mock.patch.object(_MM, "cpu_mode", return_value=False, create=True),
            mock.patch.object(_MM, "mps_mode", return_value=False, create=True),
            mock.patch.object(_MM, "get_torch_device", return_value=cuda_dev, create=True),
            mock.patch.object(_MM, "get_total_memory", return_value=16 * gib, create=True),
            mock.patch.object(_MM, "get_free_memory", return_value=1 * gib, create=True),
            mock.patch.object(
                _MM,
                "current_loaded_models",
                [
                    _LoadedModelEntry(dit_patcher, 10 * gib, cuda_dev),
                    _LoadedModelEntry(vae_static.patcher, 2 * gib, cuda_dev),
                ],
                create=True,
            ),
        ):
            # 1 GiB raw + 10 GiB DiT + 2 GiB resident VAE - 2 GiB VAE deduction = 11 GiB net
            self.assertEqual(chunked_encode._get_free_vram_bytes(torch.device("cuda"), vae=vae_static), 11 * gib)
            # Unloaded VAE (not in current_loaded_models): 13 GiB effective_free - 2 GiB unloaded VAE = 11 GiB net
            self.assertEqual(chunked_encode._get_free_vram_bytes(cuda_dev, vae=vae_unloaded), 11 * gib)

    def test_vram_budget_explicit_override_and_cpu_or_error_fallbacks(self):
        from h3_continuity import vram_fit

        gib = 1024**3
        mib = 1024**2
        fallback_bytes = chunked_encode._DEFAULT_FREE_VRAM_BYTES

        # 1. Explicit free_vram_bytes override bypasses _get_free_vram_bytes completely.
        vae = _FiniteRFNonCausalVideoVAE(memory_per_frame=100 * mib)
        with mock.patch.object(chunked_encode, "_get_free_vram_bytes", side_effect=AssertionError("should not be called")):
            _, chunks = chunked_encode.plan_video_encode_chunks(vae, 141, 320, 192, free_vram_bytes=20 * gib)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].frame_count, 141)

        # 2. CPU / None / non-positive / non-finite / error effective_free_vram falls back to get_free_memory.
        for bad_eff in (None, (0, 16 * gib), (-1, 16 * gib), (float("nan"), 16 * gib), (float("inf"), 16 * gib)):
            with (
                mock.patch.object(vram_fit, "effective_free_vram", return_value=bad_eff),
                mock.patch.object(_MM, "get_free_memory", return_value=777 * mib, create=True),
            ):
                self.assertEqual(chunked_encode._get_free_vram_bytes(torch.device("cpu"), vae=vae), 777 * mib)

        with (
            mock.patch.object(vram_fit, "effective_free_vram", side_effect=RuntimeError("telemetry boom")),
            mock.patch.object(_MM, "get_free_memory", return_value=888 * mib, create=True),
        ):
            self.assertEqual(chunked_encode._get_free_vram_bytes(torch.device("cpu"), vae=vae), 888 * mib)

        # 3. When both effective_free_vram and get_free_memory fail or return invalid values -> _DEFAULT_FREE_VRAM_BYTES.
        with (
            mock.patch.object(vram_fit, "effective_free_vram", return_value=None),
            mock.patch.object(_MM, "get_free_memory", side_effect=RuntimeError("no cuda device"), create=True),
        ):
            self.assertEqual(chunked_encode._get_free_vram_bytes(torch.device("cpu"), vae=vae), fallback_bytes)
            self.assertEqual(chunked_encode._get_free_vram_bytes(None, vae=vae), fallback_bytes)

        for bad_free in (0, -1, None, True, float("nan"), float("inf")):
            with (
                mock.patch.object(vram_fit, "effective_free_vram", return_value=None),
                mock.patch.object(_MM, "get_free_memory", return_value=bad_free, create=True),
            ):
                self.assertEqual(chunked_encode._get_free_vram_bytes(torch.device("cpu"), vae=vae), fallback_bytes)

    def test_video_encode_single_and_multi_chunk_exact_shapes_and_accuracy(self):
        mp4 = os.path.join(self.root, "clip_120f.mp4")
        _write_test_mp4(mp4, 64, 48, frames=120, fps=24)
        grid_frames = 124  # 17*7 + 5 -> 37 tokens
        expected_shape = (1, 24, timing.tokens_for_frames(grid_frames), 3, 4)

        # 1. Causal VAE: single-pass vs multi-chunk overlap-discard
        causal_ref = _FiniteRFCausalVideoVAE(rf_tokens=4)
        z_ref, frames_ref = chunked_encode.encode_video_file(
            mp4,
            start_frame=0,
            frame_count=120,
            grid_frames=grid_frames,
            width=64,
            height=48,
            vae=causal_ref,
            return_frames=True,
            max_chunk_frames=200,
        )
        self.assertEqual(len(causal_ref.encode_calls), 1)
        self.assertEqual(tuple(z_ref.shape), expected_shape)
        self.assertEqual(tuple(frames_ref.shape), (120, 48, 64, 3))

        causal_chunked = _FiniteRFCausalVideoVAE(rf_tokens=4)
        z_chunked, frames_none = chunked_encode.encode_video_file(
            mp4,
            start_frame=0,
            frame_count=120,
            grid_frames=grid_frames,
            width=64,
            height=48,
            vae=causal_chunked,
            return_frames=False,
            max_chunk_frames=56,
        )
        self.assertIsNone(frames_none)
        self.assertGreater(len(causal_chunked.encode_calls), 1)
        self.assertEqual(tuple(z_chunked.shape), expected_shape)
        self.assertLess(float((z_chunked - z_ref).abs().max()), 1e-5)

        # 2. Non-causal ViT3D VAE: single-pass vs multi-chunk symmetric overlap-discard
        nc_ref = _FiniteRFNonCausalVideoVAE(half_rf=4)
        z_nc_ref, _ = chunked_encode.encode_video_file(
            mp4,
            start_frame=0,
            frame_count=120,
            grid_frames=grid_frames,
            width=64,
            height=48,
            vae=nc_ref,
            max_chunk_frames=200,
        )
        self.assertEqual(len(nc_ref.encode_calls), 1)
        self.assertEqual(tuple(z_nc_ref.shape), expected_shape)

        nc_chunked = _FiniteRFNonCausalVideoVAE(half_rf=4)
        z_nc_chunked, frames_nc = chunked_encode.encode_video_file(
            mp4,
            start_frame=0,
            frame_count=120,
            grid_frames=grid_frames,
            width=64,
            height=48,
            vae=nc_chunked,
            return_frames=True,
            max_chunk_frames=73,
        )
        self.assertGreater(len(nc_chunked.encode_calls), 1)
        self.assertEqual(tuple(z_nc_chunked.shape), expected_shape)
        self.assertEqual(tuple(frames_nc.shape), (120, 48, 64, 3))
        self.assertTrue(torch.equal(frames_nc, frames_ref))
        self.assertLess(float((z_nc_chunked - z_nc_ref).abs().max()), 1e-5)

        # 3. Generic & CalibratedProxy VAEs use public vae.encode() interface cleanly
        gen_vae = _GenericVideoVAE()
        proxy_vae = _CalibratedProxyVAE(gen_vae)
        z_proxy, _ = chunked_encode.encode_video_file(
            mp4,
            start_frame=0,
            frame_count=120,
            grid_frames=grid_frames,
            width=64,
            height=48,
            vae=proxy_vae,
            max_chunk_frames=56,
        )
        self.assertGreater(proxy_vae.proxy_calls, 1)
        self.assertEqual(tuple(z_proxy.shape), expected_shape)

        # 4. CalibratedVAEWrapper encodes chunks with raw VAE and calibrates assembled latent ONCE
        from h3_continuity import learned_continuity

        cal_model = learned_continuity.H3LatentRoundtripCalibrator(hidden_channels=16)
        with torch.no_grad():
            cal_model.phase_bias.fill_(0.05)
        raw_for_cal = _FiniteRFCausalVideoVAE(rf_tokens=4)
        cal_wrapper = learned_continuity.CalibratedVAEWrapper(raw_for_cal, cal_model, strength=0.8, abs_offset=0)
        cal_calls = []
        orig_calibrate = cal_wrapper.calibrate

        def spy_calibrate(z, **kw):
            cal_calls.append(tuple(z.shape))
            return orig_calibrate(z, **kw)

        cal_wrapper.calibrate = spy_calibrate
        z_cal, _ = chunked_encode.encode_video_file(
            mp4,
            start_frame=0,
            frame_count=120,
            grid_frames=grid_frames,
            width=64,
            height=48,
            vae=cal_wrapper,
            max_chunk_frames=56,
        )
        self.assertGreater(len(raw_for_cal.encode_calls), 1)
        self.assertEqual(cal_calls, [expected_shape])
        with torch.no_grad():
            expected_cal = cal_model(z_chunked, abs_offset=0, strength=0.8)
        self.assertLess(float((z_cal - expected_cal).abs().max()), 1e-5)

    def test_audio_chunked_encode_single_and_multi_chunk_exact_shape_and_accuracy(self):
        # 209 frames -> ticks_for_frames(209) = round(209 * 40 / 24) = 348 ticks (> 256 DEFAULT_CORE_TICKS)
        grid_frames = 209
        expected_ticks = timing.ticks_for_frames(grid_frames)
        samples = timing.sample_at_frame(grid_frames, 32000)
        t = torch.arange(samples, dtype=torch.float32) / 32000.0
        wave = torch.stack([0.4 * torch.sin(2.0 * math.pi * 220.0 * t), 0.3 * torch.cos(2.0 * math.pi * 330.0 * t)], dim=0)

        audio_vae_ref = _FiniteRFAudioVAE(half_rf=31)
        z_ref = chunked_encode.encode_audio_chunked(
            audio_vae_ref, wave, 32000, grid_frames, core_ticks=512, halo_ticks=40
        )
        self.assertEqual(len(audio_vae_ref.encode_calls), 1)
        self.assertEqual(tuple(z_ref.shape), (1, 32, 2, expected_ticks))

        audio_vae_chunked = _FiniteRFAudioVAE(half_rf=31)
        z_chunked = chunked_encode.encode_audio_chunked(
            audio_vae_chunked, wave, 32000, grid_frames, core_ticks=128, halo_ticks=40
        )
        self.assertGreaterEqual(len(audio_vae_chunked.encode_calls), 3)
        self.assertEqual(tuple(z_chunked.shape), (1, 32, 2, expected_ticks))
        # Compare ALL ticks including the final tick (want_samples = expected_ticks * hop ensures exact parity).
        self.assertLess(float((z_chunked - z_ref).abs().max()), 1e-5)

        # Guard w.shape[0] == 0 (0-channel empty waveform produces valid stereo silence latent).
        z_empty_ch = chunked_encode.encode_audio_chunked(
            audio_vae_ref, torch.zeros((0, 1000), dtype=torch.float32), 32000, 39
        )
        self.assertEqual(tuple(z_empty_ch.shape), (1, 32, 2, timing.ticks_for_frames(39)))

    def test_audio_chunked_encode_multi_chunk_align_end_and_grid_frames_validation(self):
        # Reject bool and grid_frames yielding expected_ticks < 1 (avoids Python -0: slice bugs under align="end").
        audio_vae = _FiniteRFAudioVAE(half_rf=7)
        dummy_wave = torch.ones((2, 1600), dtype=torch.float32)
        for bad_frames in (False, True, 0, -5):
            for align in ("start", "end"):
                with self.assertRaises(ValueError):
                    chunked_encode.encode_audio_chunked(
                        audio_vae, dummy_wave, 32000, bad_frames, align=align
                    )

        # Multi-chunk align="end" with exact-hop VAE: matches single-chunk reference on trailing ticks.
        grid_frames = 209
        expected_ticks = timing.ticks_for_frames(grid_frames)  # 348 ticks
        hop = 800
        # Build waveform longer than expected_ticks * hop with distinct prefix vs tail so tail-slice is verified.
        extra_ticks = 30
        t = torch.arange((expected_ticks + extra_ticks) * hop, dtype=torch.float32) / 32000.0
        wave_long = torch.stack(
            [0.4 * torch.sin(2.0 * math.pi * 220.0 * t), 0.3 * torch.cos(2.0 * math.pi * 330.0 * t)],
            dim=0,
        )
        wave_long[:, : extra_ticks * hop] = -9.0  # poison leading region that align="end" must discard

        vae_ref = _FiniteRFAudioVAE(half_rf=31)
        z_ref_end = chunked_encode.encode_audio_chunked(
            vae_ref, wave_long, 32000, grid_frames, core_ticks=512, halo_ticks=40, align="end"
        )
        self.assertEqual(len(vae_ref.encode_calls), 1)
        self.assertEqual(tuple(z_ref_end.shape), (1, 32, 2, expected_ticks))

        vae_multi = _FiniteRFAudioVAE(half_rf=31)
        z_multi_end = chunked_encode.encode_audio_chunked(
            vae_multi, wave_long, 32000, grid_frames, core_ticks=128, halo_ticks=40, align="end"
        )
        self.assertGreaterEqual(len(vae_multi.encode_calls), 3)
        self.assertEqual(tuple(z_multi_end.shape), (1, 32, 2, expected_ticks))
        self.assertLess(float((z_multi_end - z_ref_end).abs().max()), 1e-5)

        # Multi-chunk align="end" with a 1-tick-short final-chunk VAE (e.g. border-truncating strided convs):
        # final chunk must NOT be right-padded with zeros at audio_latent[..., -1]; instead the assembled
        # latent is left-padded by 1 tick so real audio stays flush at the right seam.
        class _ShortBorderAudioVAE:
            audio_sample_rate = 32000
            upscale_ratio = 800

            def __init__(self):
                self.encode_calls: list[tuple[int, int, int]] = []

            def encode(self, wave_blc: torch.Tensor) -> torch.Tensor:
                self.encode_calls.append(tuple(int(x) for x in wave_blc.shape))
                b, samples, ch = wave_blc.shape
                ticks = max(1, samples // self.upscale_ratio)
                # Drop 1 tick at the right border (simulates border-truncating strided convs).
                out_ticks = max(1, ticks - 1)
                trimmed = wave_blc[:, : out_ticks * self.upscale_ratio, :].reshape(
                    b, out_ticks, self.upscale_ratio, ch
                )
                per_tick = trimmed.mean(dim=2).permute(0, 2, 1)  # [B, C, out_ticks]
                return per_tick.unsqueeze(1).expand(b, 32, ch, out_ticks).contiguous()

        wave_const = torch.stack([
            torch.full((expected_ticks * hop,), 0.75, dtype=torch.float32),
            torch.full((expected_ticks * hop,), -0.50, dtype=torch.float32),
        ], dim=0)
        short_vae_end = _ShortBorderAudioVAE()
        z_short_end = chunked_encode.encode_audio_chunked(
            short_vae_end, wave_const, 32000, grid_frames, core_ticks=128, halo_ticks=40, align="end"
        )
        self.assertGreaterEqual(len(short_vae_end.encode_calls), 3)
        self.assertEqual(tuple(z_short_end.shape), (1, 32, 2, expected_ticks))
        # Leftmost tick receives the 1-tick left-pad; rightmost tick at the seam carries real audio (no zero drop).
        self.assertTrue(torch.allclose(z_short_end[..., 0], torch.zeros((1, 32, 2)), atol=1e-5))
        self.assertTrue(torch.allclose(z_short_end[:, :, 0, 1:], torch.full((1, 32, expected_ticks - 1), 0.75), atol=1e-5))
        self.assertTrue(torch.allclose(z_short_end[:, :, 1, 1:], torch.full((1, 32, expected_ticks - 1), -0.50), atol=1e-5))

        # Contrast with align="start": final tick is right-padded with zeros while tick 0 stays real audio.
        short_vae_start = _ShortBorderAudioVAE()
        z_short_start = chunked_encode.encode_audio_chunked(
            short_vae_start, wave_const, 32000, grid_frames, core_ticks=128, halo_ticks=40, align="start"
        )
        self.assertEqual(tuple(z_short_start.shape), (1, 32, 2, expected_ticks))
        self.assertTrue(torch.allclose(z_short_start[:, :, 0, :-1], torch.full((1, 32, expected_ticks - 1), 0.75), atol=1e-5))
        self.assertTrue(torch.allclose(z_short_start[:, :, 1, :-1], torch.full((1, 32, expected_ticks - 1), -0.50), atol=1e-5))
        self.assertTrue(torch.allclose(z_short_start[..., -1], torch.zeros((1, 32, 2)), atol=1e-5))

    def test_cancellation_aborts_pyav_decode_and_between_video_and_audio_chunks(self):
        mp4 = os.path.join(self.root, "cancel_90f.mp4")
        _write_test_mp4(mp4, 64, 48, frames=90, fps=24)

        interrupted = [False]

        def _fake_throw_if_interrupted():
            if interrupted[0]:
                raise _MM.InterruptProcessingException("Processing interrupted")

        with mock.patch.object(
            _MM,
            "throw_exception_if_processing_interrupted",
            side_effect=_fake_throw_if_interrupted,
        ):
            # 1. Cancel during PyAV frame decoding (triggers at 16-frame interval)
            decode_checks = {"n": 0}

            def _cancel_during_decode():
                decode_checks["n"] += 1
                if decode_checks["n"] >= 3:
                    interrupted[0] = True
                check_interrupted()

            vae = _GenericVideoVAE()
            with self.assertRaises(_MM.InterruptProcessingException):
                chunked_encode.encode_video_file(
                    mp4,
                    start_frame=0,
                    frame_count=90,
                    grid_frames=90,
                    width=64,
                    height=48,
                    vae=vae,
                    max_chunk_frames=90,
                    check_cancel=_cancel_during_decode,
                )
            self.assertEqual(len(vae.encode_calls), 0)
            interrupted[0] = False

            # 2. Cancel between video VAE chunks
            class _CancelAfterFirstChunkVAE(_GenericVideoVAE):
                def encode(self, frames: torch.Tensor) -> torch.Tensor:
                    out = super().encode(frames)
                    interrupted[0] = True
                    return out

            vae_cancel = _CancelAfterFirstChunkVAE()
            with self.assertRaises(_MM.InterruptProcessingException):
                chunked_encode.encode_video_file(
                    mp4,
                    start_frame=0,
                    frame_count=90,
                    grid_frames=90,
                    width=64,
                    height=48,
                    vae=vae_cancel,
                    max_chunk_frames=39,
                    check_cancel=check_interrupted,
                )
            self.assertEqual(len(vae_cancel.encode_calls), 1)
            interrupted[0] = False

            # 3. Cancel between audio VAE chunks
            class _CancelAfterFirstAudioChunkVAE(_FiniteRFAudioVAE):
                def encode(self, wave_blc: torch.Tensor) -> torch.Tensor:
                    out = super().encode(wave_blc)
                    interrupted[0] = True
                    return out

            audio_cancel = _CancelAfterFirstAudioChunkVAE()
            wave = torch.zeros((2, timing.sample_at_frame(209, 32000)), dtype=torch.float32)
            with self.assertRaises(_MM.InterruptProcessingException):
                chunked_encode.encode_audio_chunked(
                    audio_cancel,
                    wave,
                    32000,
                    209,
                    core_ticks=128,
                    halo_ticks=40,
                    check_cancel=check_interrupted,
                )
            self.assertEqual(len(audio_cancel.encode_calls), 1)
            interrupted[0] = False

    def test_build_gpu_flatten_plan_enforces_991_frame_cap(self):
        self.assertEqual(flatten.MAX_GPU_FLATTEN_FRAMES, rules.LONG_MAX_FRAMES)
        self.assertEqual(flatten.MAX_GPU_FLATTEN_FRAMES, 991)

        def _make_tl(clip_id: str, frames: int):
            return SimpleNamespace(
                boxes=[SimpleNamespace(id=clip_id, frames=frames)],
                exact=[True],
                imported=[False],
                freeze=[None],
                trim_in=[0],
                trim_out=[None],
                source_take=[None],
                audio_source_take=[None],
                patches=[[]],
                switches={},
                cuts=[True],
            )

        tl_ok = _make_tl("clip_ok", 991)
        tl_over = _make_tl("clip_over", 992)
        elig = SimpleNamespace(blocked=False, mode="gpu", reason="fade present", needs_audio_vae=True)

        with mock.patch.object(flatten.patches, "check_flatten_eligibility", return_value=elig):
            with mock.patch.object(flatten.rules, "visible_frames", return_value=991):
                plan = flatten.build_gpu_flatten_plan(self.root, tl_ok, {}, 0)
                self.assertEqual(plan["grid_frames"], 991)
                self.assertEqual(plan["visible_frames"], 991)

            with mock.patch.object(flatten.rules, "visible_frames", return_value=992):
                with self.assertRaises(ValueError) as ctx:
                    flatten.build_gpu_flatten_plan(self.root, tl_over, {}, 0)
                self.assertIn("991", str(ctx.exception))

            # out_ctx + visible exceeding 991 grid frames must also be rejected.
            with mock.patch.object(flatten.rules, "visible_frames", return_value=960):
                with self.assertRaises(ValueError) as ctx:
                    flatten.build_gpu_flatten_plan(self.root, tl_over, {}, 0, out_ctx=39)
                self.assertIn("991", str(ctx.exception))
                self.assertIn("context", str(ctx.exception))

    def test_imported_videos_encode_clip_window_delegates_to_chunked_encoder(self):
        mp4 = os.path.join(self.root, "imp_60f.mp4")
        _write_test_mp4(mp4, 64, 48, frames=60, fps=24)
        wave = torch.full((2, timing.sample_at_frame(60, 32000)), 0.2, dtype=torch.float32)
        entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 60,
            "played": 60,
            "context_frames": 0,
            "audio_sample_rate": 32000,
            "video": {"file": "imp_60f.mp4", "frames": 60, "fps": 24, "width": 64, "height": 48},
        }
        vae = _FiniteRFCausalVideoVAE()
        audio_vae = _FiniteRFAudioVAE()

        with mock.patch.object(store, "load_waveform", return_value=wave), \
             mock.patch.object(chunked_encode, "encode_video_file", wraps=chunked_encode.encode_video_file) as spy_v, \
             mock.patch.object(chunked_encode, "encode_audio_chunked", wraps=chunked_encode.encode_audio_chunked) as spy_a:
            v_lat, a_lat, grid_f, frames_t = imported_videos.encode_clip_window(
                self.root, entry, 0, 60, 64, 48, vae, audio_vae, carry_audio=True, return_frames=True
            )
            self.assertEqual(spy_v.call_count, 1)
            self.assertEqual(spy_a.call_count, 1)
            self.assertEqual(grid_f, 73)
            self.assertEqual(tuple(v_lat.shape), (1, 24, timing.tokens_for_frames(73), 3, 4))
            self.assertEqual(tuple(a_lat.shape), (1, 32, 2, timing.ticks_for_frames(73)))
            self.assertEqual(tuple(frames_t.shape), (60, 48, 64, 3))

            # return_frames=False returns 3-tuple and passes return_frames=False to streaming encoder
            v_lat2, a_lat2, grid_f2 = imported_videos.encode_clip_window(
                self.root, entry, 0, 60, 64, 48, vae, audio_vae, carry_audio=True, return_frames=False
            )
            self.assertEqual(spy_v.call_count, 2)
            self.assertIs(spy_v.call_args.kwargs["return_frames"], False)
            self.assertEqual(grid_f2, 73)
            self.assertEqual(tuple(v_lat2.shape), tuple(v_lat.shape))
            self.assertEqual(tuple(a_lat2.shape), tuple(a_lat.shape))

    def test_timeline_node_flatten_delegates_to_chunked_encoder(self):
        from h3_continuity import stacks, timeline_node

        mp4 = os.path.join(self.root, "stack@clip1.mp4")
        _write_test_mp4(mp4, 64, 48, frames=60, fps=24)
        wave = torch.full((2, timing.sample_at_frame(60, 32000)), 0.15, dtype=torch.float32)

        tl_doc = {
            "version": 1,
            "boxes": [{"id": "clip1", "frames": 60, "prompt": "Test flatten", "cut": True, "exact": True, "seed": 42}],
        }
        parsed = rules.parse(json.dumps(tl_doc))
        manifest = {"version": 1, "name": "seq_flat", "segments": [], "patches": [], "takes": []}
        stack_entry = {
            "index": 1,
            "stem": "stack@clip1",
            "frames": 60,
            "played": 60,
            "context_frames": 0,
            "audio_sample_rate": 32000,
            "video": {"file": "stack@clip1.mp4", "frames": 60, "fps": 24, "width": 64, "height": 48},
        }
        plan = {
            "box": "clip1",
            "index": 1,
            "mode": "gpu",
            "reason": "fade present",
            "needs_audio_vae": True,
            "visible_frames": 60,
            "grid_frames": 73,
            "render_flatten": "clip1",
            "stack_stem": "stack@clip1",
        }
        vae = _FiniteRFNonCausalVideoVAE()
        audio_vae = _FiniteRFAudioVAE()

        with mock.patch.object(flatten, "build_gpu_flatten_plan", return_value=plan), \
             mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry), \
             mock.patch.object(store, "load_waveform", return_value=wave), \
             mock.patch.object(chunked_encode, "encode_video_file", wraps=chunked_encode.encode_video_file) as spy_v, \
             mock.patch.object(chunked_encode, "encode_audio_chunked", wraps=chunked_encode.encode_audio_chunked) as spy_a:
            out = timeline_node.H3C_Timeline.flatten(
                0,
                parsed,
                "seq_flat",
                self.root,
                manifest,
                64,
                48,
                39,
                True,
                768,
                0,
                None,
                vae,
                audio_vae,
                None,
            )
            self.assertEqual(spy_v.call_count, 1)
            self.assertEqual(spy_a.call_count, 1)
            self.assertIs(spy_v.call_args.kwargs["return_frames"], False)
            self.assertIs(spy_v.call_args.kwargs["check_cancel"], check_interrupted)
            self.assertIs(spy_a.call_args.kwargs["check_cancel"], check_interrupted)
            latent_dict = out[2]
            v_lat, a_lat = latent_dict["samples"].tensors
            self.assertEqual(tuple(v_lat.shape), (1, 24, timing.tokens_for_frames(73), 3, 4))
            self.assertEqual(tuple(a_lat.shape), (1, 32, 2, timing.ticks_for_frames(73)))

    def test_timeline_flatten_encodes_600f_imported_clip_on_standard_timeline(self):
        from h3_continuity import stacks, timeline_node

        mp4 = os.path.join(self.root, "stack@imp600.mp4")
        _write_test_mp4(mp4, 64, 48, frames=600, fps=24)
        wave = torch.full((2, timing.sample_at_frame(600, 32000)), 0.15, dtype=torch.float32)

        tl_doc = {
            "version": 1,
            "requires": ["imported-videos-1"],
            "audio_clips": [{"slot": "audio1", "start": 0, "source_start": 0, "duration": 120, "layer": "music"}],
            "boxes": [
                {
                    "id": "lead",
                    "frames": 56,
                    "prompt": "Lead clip",
                    "cut": True,
                    "seed": 11,
                },
                {
                    "id": "imp600",
                    "frames": 600,
                    "prompt": "",
                    "cut": False,
                    "exact": True,
                    "imported": True,
                    "import_name": "long_600f.mp4",
                    "seed": 42,
                },
            ],
        }
        parsed = rules.parse(json.dumps(tl_doc))
        self.assertEqual(parsed.max_frames, 362)
        base_entry = {
            "index": 2,
            "stem": "seg_0002",
            "created": "2026-12-01T00:00:00",
            "frames": 600,
            "played": 600,
            "context_frames": 0,
            "imported": True,
            "audio_sample_rate": 32000,
            "video": {"file": "stack@imp600.mp4", "frames": 600, "fps": 24, "width": 64, "height": 48},
        }
        manifest = {"version": 1, "name": "seq_imp_600", "segments": [base_entry], "patches": [], "takes": []}
        stack_entry = {
            "index": 2,
            "stem": "stack@imp600",
            "frames": 600,
            "played": 600,
            "context_frames": 0,
            "audio_sample_rate": 32000,
            "video": {"file": "stack@imp600.mp4", "frames": 600, "fps": 24, "width": 64, "height": 48},
        }
        vae = _FiniteRFNonCausalVideoVAE()
        audio_vae = _FiniteRFAudioVAE()

        with mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry), \
             mock.patch.object(store, "load_waveform", return_value=wave), \
             mock.patch.object(chunked_encode, "encode_video_file", wraps=chunked_encode.encode_video_file) as spy_v, \
             mock.patch.object(chunked_encode, "encode_audio_chunked", wraps=chunked_encode.encode_audio_chunked) as spy_a:
            out = timeline_node.H3C_Timeline.flatten(
                1,
                parsed,
                "seq_imp_600",
                self.root,
                manifest,
                64,
                48,
                39,
                True,
                768,
                0,
                None,
                vae,
                audio_vae,
                None,
            )
            self.assertEqual(spy_v.call_count, 1)
            self.assertEqual(spy_a.call_count, 1)
            self.assertEqual(spy_v.call_args.kwargs["frame_count"], 600)
            self.assertEqual(spy_v.call_args.kwargs["grid_frames"], 600)
            latent_dict = out[2]
            segment = out[3]
            v_lat, a_lat = latent_dict["samples"].tensors
            self.assertEqual(tuple(v_lat.shape), (1, 24, timing.tokens_for_frames(600), 3, 4))
            self.assertEqual(tuple(a_lat.shape), (1, 32, 2, timing.ticks_for_frames(600)))

            # Verify post-flatten state promotes max_frames, marks cut=True, and passes box_problem cleanly.
            parsed_after = copy.deepcopy(parsed)
            flatten._apply_flattened_box_state(parsed_after, 1, 600, out_ctx=segment.context_frames)
            self.assertEqual(parsed_after.max_frames, 600)
            self.assertFalse(rules.is_imported(parsed_after, 1))
            self.assertTrue(parsed_after.boxes[1].cut)
            self.assertTrue(rules.is_fresh(parsed_after, 1))

            flat_entry = {
                "index": 2,
                "stem": "seg_0002_flat",
                "created": "2026-12-01T00:01:00",
                "frames": segment.frames,
                "played": 600,
                "context_frames": segment.context_frames,
                "carried_audio": False,
                "latent_width": 64,
                "latent_height": 48,
                "audio_sample_rate": 32000,
                "video": {"file": "stack@imp600.mp4", "frames": 600, "fps": 24, "width": 64, "height": 48},
                "timeline": segment.timeline,
            }
            store.save_segment(self.root, flat_entry, v_lat, a_lat, wave)
            known = {
                "width": 64,
                "height": 48,
                "context_frames": 39,
                "carry_audio": True,
                "ref_image_size": 768,
                "audio_context_frames": 0,
                "trigger_words": "",
            }
            problem = timeline_node.box_problem(
                parsed_after,
                1,
                flat_entry,
                self.root,
                {2: flat_entry},
                known,
                39,
                set(),
                manifest={"version": 1, "name": "seq_imp_600", "segments": [flat_entry], "patches": [], "takes": []},
            )
            self.assertIsNone(problem)

    def test_nonzero_start_frame_streaming_matches_single_pass_without_fit_frame_count(self):
        mp4 = os.path.join(self.root, "window_130f.mp4")
        _write_test_mp4(mp4, 64, 48, frames=130, fps=24)

        vae_ref = _FiniteRFNonCausalVideoVAE(half_rf=4)
        z_ref, frames_ref = chunked_encode.encode_video_file(
            mp4,
            start_frame=25,
            frame_count=80,
            grid_frames=90,
            width=64,
            height=48,
            vae=vae_ref,
            return_frames=True,
            max_chunk_frames=200,
        )

        vae_stream = _FiniteRFNonCausalVideoVAE(half_rf=4)
        with mock.patch.object(media, "fit_frame_count", side_effect=AssertionError("must not call fit_frame_count")):
            z_stream, frames_none = chunked_encode.encode_video_file(
                mp4,
                start_frame=25,
                frame_count=80,
                grid_frames=90,
                width=64,
                height=48,
                vae=vae_stream,
                return_frames=False,
                max_chunk_frames=73,
            )
        self.assertIsNone(frames_none)
        self.assertGreater(len(vae_stream.encode_calls), 1)
        self.assertTrue(all(call[0] <= 73 for call in vae_stream.encode_calls))
        self.assertEqual(tuple(z_stream.shape), tuple(z_ref.shape))
        self.assertEqual(tuple(frames_ref.shape), (80, 48, 64, 3))
        self.assertLess(float((z_stream - z_ref).abs().max()), 1e-5)

    def test_asymmetric_audio_vae_encode_hop_and_alignment(self):
        class _AsymmetricAudioVAE(_FiniteRFAudioVAE):
            # 32 kHz encoder input (hop 800 at 40 Hz), 44.1 kHz decoder output (upscale_ratio 1102).
            audio_sample_rate = 32000
            audio_sample_rate_output = 44100
            upscale_ratio = 1102

            def encode(self, wave_blc: torch.Tensor) -> torch.Tensor:
                self.encode_calls.append(tuple(int(x) for x in wave_blc.shape))
                b, samples, ch = wave_blc.shape
                enc_hop = 800
                ticks = max(1, round(samples / enc_hop))
                need = ticks * enc_hop
                x = wave_blc.float().movedim(-1, 1)
                if x.shape[-1] < need:
                    x = F.pad(x, (0, need - x.shape[-1]))
                else:
                    x = x[..., :need]
                per_tick = x.reshape(b * ch, 1, ticks, enc_hop).mean(dim=-1)
                y = F.conv1d(per_tick, self.kernel, padding=self.half_rf)
                return y.reshape(b, ch, 32, ticks).permute(0, 2, 1, 3).contiguous()

        asym = _AsymmetricAudioVAE(half_rf=31)
        self.assertEqual(chunked_encode._resolve_encode_sample_rate(asym), 32000)
        self.assertEqual(chunked_encode._resolve_encode_hop(asym, 32000), 800)

        # Explicit downscale_ratio / downsample_ratio / encode_hop_length takes priority over everything else.
        explicit_dsc = SimpleNamespace(audio_sample_rate=32000, audio_sample_rate_output=44100, upscale_ratio=1102, downscale_ratio=800)
        self.assertEqual(chunked_encode._resolve_encode_hop(explicit_dsc, 32000), 800)
        explicit_dsc_fsm = SimpleNamespace(
            audio_sample_rate=32000,
            audio_sample_rate_output=44100,
            upscale_ratio=1102,
            downscale_ratio=True,
            first_stage_model=SimpleNamespace(downscale_ratio=720),
        )
        self.assertEqual(chunked_encode._resolve_encode_hop(explicit_dsc_fsm, 32000), 720)
        explicit_ds = SimpleNamespace(audio_sample_rate=32000, audio_sample_rate_output=44100, upscale_ratio=1102, downsample_ratio=640)
        self.assertEqual(chunked_encode._resolve_encode_hop(explicit_ds, 32000), 640)
        explicit_eh = SimpleNamespace(audio_sample_rate=32000, audio_sample_rate_output=44100, upscale_ratio=1102, encode_hop_length=960)
        self.assertEqual(chunked_encode._resolve_encode_hop(explicit_eh, 32000), 960)

        # Fallback _resample_audio must not divide by zero when wave.shape[1] <= 1 or n_out <= 1.
        with mock.patch.dict(sys.modules, {"comfy.audio": None}):
            w_single = torch.tensor([[0.25], [-0.5]], dtype=torch.float32)
            out_up = chunked_encode._resample_audio(w_single, 16000, 48000)
            self.assertEqual(tuple(out_up.shape), (2, 3))
            self.assertTrue(torch.allclose(out_up, w_single.repeat(1, 3)))

            w_short = torch.tensor([[0.4, 0.8], [-0.2, -0.6]], dtype=torch.float32)
            out_down = chunked_encode._resample_audio(w_short, 48000, 16000)
            self.assertEqual(tuple(out_down.shape), (2, 1))
            self.assertTrue(torch.allclose(out_down, w_short[:, :1]))

        # Multi-chunk vs single-chunk on asymmetric 32k/44.1k Audio VAE must agree across all ticks.
        grid_frames = 209
        expected_ticks = timing.ticks_for_frames(grid_frames)
        samples = expected_ticks * 800
        t = torch.arange(samples, dtype=torch.float32) / 32000.0
        wave = torch.stack([0.5 * torch.sin(2.0 * math.pi * 180.0 * t), 0.3 * torch.cos(2.0 * math.pi * 270.0 * t)], dim=0)

        z_ref = chunked_encode.encode_audio_chunked(asym, wave, 32000, grid_frames, core_ticks=512, halo_ticks=40)
        asym_chunked = _AsymmetricAudioVAE(half_rf=31)
        z_chunked = chunked_encode.encode_audio_chunked(asym_chunked, wave, 32000, grid_frames, core_ticks=128, halo_ticks=40)
        self.assertGreaterEqual(len(asym_chunked.encode_calls), 3)
        self.assertEqual(tuple(z_chunked.shape), (1, 32, 2, expected_ticks))
        self.assertLess(float((z_chunked - z_ref).abs().max()), 1e-5)

    def test_noncausal_smooth_linear_blending_reduces_seam_discontinuity(self):
        mp4 = os.path.join(self.root, "blend_107f.mp4")
        _write_test_mp4(mp4, 64, 48, frames=107, fps=24)

        class _BiasedNonCausalVAE(_FiniteRFNonCausalVideoVAE):
            """Non-causal VAE adding a per-chunk DC offset to simulate >1-block global attention drift."""

            def __init__(self):
                super().__init__(half_rf=2)
                self.chunk_idx = 0

            def encode(self, frames: torch.Tensor) -> torch.Tensor:
                # Return constant latent per chunk equal to chunk_idx (0.0, 1.0, 2.0...) so blend ramp is exact.
                self.encode_calls.append((int(frames.shape[0]), int(frames.shape[1]), int(frames.shape[2])))
                toks = timing.tokens_for_frames(int(frames.shape[0]))
                val = float(self.chunk_idx)
                self.chunk_idx += 1
                return torch.full((1, 24, toks, int(frames.shape[1]) // 16, int(frames.shape[2]) // 16), val)

        vae = _BiasedNonCausalVAE()
        z, _ = chunked_encode.encode_video_file(
            mp4,
            start_frame=0,
            frame_count=107,
            grid_frames=107,
            width=64,
            height=48,
            vae=vae,
            max_chunk_frames=73,
        )
        # 107f = 6 blocks with max_blocks=4 -> 3 chunks:
        # Chunk 0 [0, 4): keeps [0:10] (val 0.0), blend_out [10:15] (val 0.0)
        # Chunk 1 [1, 5): blend_in [5:10] -> tokens [10:15] linearly ramp 0.0 -> 1.0; blend_out [10:15] (val 1.0)
        # Chunk 2 [2, 6): blend_in [5:10] -> tokens [15:20] linearly ramp 1.0 -> 2.0; keeps [20:32] (val 2.0)
        self.assertEqual(len(vae.encode_calls), 3)
        profile = z[0, 0, :, 0, 0]
        expected_ramp_01 = torch.linspace(0.0, 1.0, 5)
        expected_ramp_12 = torch.linspace(1.0, 2.0, 5)
        self.assertTrue(torch.allclose(profile[:10], torch.zeros(10), atol=1e-6))
        self.assertTrue(torch.allclose(profile[10:15], expected_ramp_01, atol=1e-6))
        self.assertTrue(torch.allclose(profile[15:20], expected_ramp_12, atol=1e-6))
        self.assertTrue(torch.allclose(profile[20:], torch.full((12,), 2.0), atol=1e-6))
        # Max adjacent token jump is 0.25 (4x smoother than a 1.0 hard-cut seam).
        max_jump = float((profile[1:] - profile[:-1]).abs().max())
        self.assertAlmostEqual(max_jump, 0.25, places=5)

    def test_buffer_pruned_before_vae_encode_and_cpu_budget_accounts_for_copy(self):
        import gc
        import weakref

        mp4 = os.path.join(self.root, "prune_90f.mp4")
        _write_test_mp4(mp4, 64, 48, frames=90, fps=24)

        # Track yielded frame objects with weakrefs so we can verify buf is pruned BEFORE vae.encode() runs.
        class _TrackedArray(np.ndarray):
            pass

        orig_iter = chunked_encode._iter_picked_rgb_frames
        refs: list[weakref.ref] = []

        def _tracked_iter(*args, **kwargs):
            for arr in orig_iter(*args, **kwargs):
                t_arr = arr.view(_TrackedArray)
                refs.append(weakref.ref(t_arr))
                yield t_arr

        live_during_encode: list[int] = []

        class _InspectingCausalVAE(_FiniteRFCausalVideoVAE):
            def encode(self, frames: torch.Tensor) -> torch.Tensor:
                gc.collect()
                live_during_encode.append(sum(1 for r in refs if r() is not None))
                return super().encode(frames)

        vae = _InspectingCausalVAE()
        with mock.patch.object(chunked_encode, "_iter_picked_rgb_frames", side_effect=_tracked_iter):
            chunked_encode.encode_video_file(
                mp4,
                start_frame=0,
                frame_count=90,
                grid_frames=90,
                width=64,
                height=48,
                vae=vae,
                return_frames=False,
                max_chunk_frames=56,
            )

        # 90f = 5 blocks, max_blocks=3 (56f):
        # Chunk 0 [0, 56): next chunk starts at 34 -> only 22 overlap frames remain in buf during encode (not 56!).
        # Chunk 1 [34, 90): final chunk -> buf.clear() runs before encode -> at most 1 frame held by suspended generator.
        self.assertEqual(len(live_during_encode), 2)
        self.assertLessEqual(live_during_encode[0], 22)
        self.assertLessEqual(live_during_encode[1], 1)

        # Verify _select_max_chunk_blocks accounts for 2x copy + buf CPU budget.
        # 107 frames at 64x48 float32 RGB = 107 * 64 * 48 * 3 * 4 = 3,944,448 bytes.
        # Setting max_chunk_cpu_bytes = 5,000,000 fits 1x (3.94 MB) but NOT 2x (7.89 MB), so it must multi-chunk.
        vae_cpu = _FiniteRFCausalVideoVAE(memory_per_frame=1000)
        _, cpu_chunks = chunked_encode.plan_video_encode_chunks(
            vae_cpu, 107, 64, 48, free_vram_bytes=16 * 1024**3, max_chunk_cpu_bytes=5_000_000
        )
        self.assertGreater(len(cpu_chunks), 1)

    def test_encode_video_file_with_prefix_frames_single_and_multi_chunk(self):
        mp4 = os.path.join(self.root, "prefix_60f.mp4")
        _write_test_mp4(mp4, 64, 48, frames=60, fps=24)

        gen = torch.Generator().manual_seed(12345)
        prefix = torch.rand((39, 48, 64, 3), generator=gen, dtype=torch.float32)
        grid_frames = 107  # 39 prefix + 60 video = 99 -> padded to 107

        # Single-chunk reference with prefix_frames
        vae_ref = _FiniteRFCausalVideoVAE(rf_tokens=4)
        z_ref, frames_ref = chunked_encode.encode_video_file(
            mp4,
            start_frame=0,
            frame_count=60,
            grid_frames=grid_frames,
            width=64,
            height=48,
            vae=vae_ref,
            prefix_frames=prefix,
            return_frames=True,
            max_chunk_frames=200,
        )
        self.assertEqual(len(vae_ref.encode_calls), 1)
        self.assertEqual(tuple(z_ref.shape), (1, 24, timing.tokens_for_frames(grid_frames), 3, 4))
        self.assertEqual(tuple(frames_ref.shape), (99, 48, 64, 3))
        self.assertTrue(torch.allclose(frames_ref[:39], prefix, atol=1e-6))

        # Verify direct manual encode matches prefix_frames streaming encode
        padded_manual = torch.cat([frames_ref, frames_ref[-1:].repeat(grid_frames - 99, 1, 1, 1)], dim=0)
        z_manual = _FiniteRFCausalVideoVAE(rf_tokens=4).encode(padded_manual)
        self.assertLess(float((z_ref - z_manual).abs().max()), 1e-5)

        # Multi-chunk causal with prefix_frames and return_frames=False
        vae_multi = _FiniteRFCausalVideoVAE(rf_tokens=4)
        z_multi, frames_none = chunked_encode.encode_video_file(
            mp4,
            start_frame=0,
            frame_count=60,
            grid_frames=grid_frames,
            width=64,
            height=48,
            vae=vae_multi,
            prefix_frames=prefix,
            return_frames=False,
            max_chunk_frames=56,
        )
        self.assertIsNone(frames_none)
        self.assertGreater(len(vae_multi.encode_calls), 1)
        self.assertLess(float((z_multi - z_ref).abs().max()), 1e-5)

    def test_estimate_encode_vram_floors_2d_memory_used_encode(self):
        class _TwoDMemoryVAE:
            """Simulates ComfyUI's default 2D VAE.memory_used_encode multiplying shape[2] * shape[3] (drops width)."""

            vae_dtype = torch.float16

            def __init__(self, *, noncausal=False, generic=False):
                if not generic:
                    self.first_stage_model = SimpleNamespace(noncausal=noncausal, tokens_chunk_size=16)

            def memory_used_encode(self, shape, dtype):
                dtype_size = dtype.itemsize if isinstance(dtype, torch.dtype) else 2
                # 2D formula: 1767 * shape[2] * shape[3] * dtype_size (ignores shape[4]=width!)
                return 1767 * int(shape[2]) * int(shape[3]) * dtype_size

            def encode(self, frames):
                return _frames_to_token_features(frames)

        frames, width, height = 107, 1920, 1080
        raw_2d = 1767 * frames * height * 2  # ~408 MB (severely underestimates 1080p!)
        input_bytes = frames * height * width * 3 * 4  # ~2.66 GB

        causal_2d = _TwoDMemoryVAE(noncausal=False, generic=False)
        est_causal = chunked_encode._estimate_encode_vram_bytes(causal_2d, "causal", frames, width, height)
        self.assertGreater(est_causal, raw_2d)
        self.assertGreaterEqual(est_causal, input_bytes)

        generic_2d = _TwoDMemoryVAE(generic=True)
        est_generic = chunked_encode._estimate_encode_vram_bytes(generic_2d, "generic", frames, width, height)
        fallback_generic = frames * width * height * chunked_encode._FALLBACK_GPU_BYTES_PER_PX_FRAME_CAUSAL
        self.assertGreaterEqual(est_generic, fallback_generic)

    def test_flatten_eligibility_and_dry_run_block_above_991_frames(self):
        from h3_continuity import patches, timeline_node

        # Build a timeline with a freeze hold (> 991 frames -> GPU flatten eligible, must be blocked).
        tl_over = rules.parse(
            json.dumps(
                {
                    "version": 1,
                    "boxes": [{"id": "clip1", "frames": 992, "prompt": "Long clip", "cut": True, "exact": True}],
                }
            )
        )
        tl_over.freeze = [{"frame": 10, "hold": 20}]
        manifest = {"version": 1, "name": "seq_over", "segments": [], "patches": [], "takes": []}
        elig = patches.check_flatten_eligibility(tl_over, 0, "", manifest)
        self.assertEqual(elig.mode, "gpu")
        self.assertTrue(elig.blocked)
        self.assertIn("991", elig.reason)

        # Continuing clip where visible <= 991 (960) but out_ctx (39) + visible (960) = 999 > 991 must also block.
        # Use a legacy layer (which preserves incoming context) to route to GPU flatten.
        tl_ctx_over = rules.parse(
            json.dumps(
                {
                    "version": 1,
                    "boxes": [{"id": "clip1", "frames": 960, "prompt": "Long continuing", "cut": False, "exact": True}],
                }
            )
        )
        tl_ctx_over.layers = {"clip1": [{"id": "layer1"}]}
        manifest_ctx = {
            "version": 1,
            "name": "seq_ctx_over",
            "segments": [{"index": 1, "stem": "seg_0001", "frames": 999, "context_frames": 39, "timeline": {"box": "clip1"}}],
            "patches": [],
            "takes": [],
        }
        elig_ctx = patches.check_flatten_eligibility(tl_ctx_over, 0, "", manifest_ctx)
        self.assertEqual(elig_ctx.mode, "gpu")
        self.assertTrue(elig_ctx.blocked)
        self.assertIn("991", elig_ctx.reason)
        self.assertIn("context", elig_ctx.reason)

        # flatten.request(..., dry_run=True) must return ok=True, blocked=True (HTTP 200), not an HTTP 400 error.
        from h3_continuity.timeline_api import service as timeline_api_service

        with mock.patch.object(timeline_api_service, "authorize_sequence"), \
             mock.patch.object(timeline_node, "read_request", return_value=(tl_over, self.root, {}, 39)), \
             mock.patch.object(timeline_node, "saved_manifest", return_value=manifest):
            dry_resp = flatten.request({"name": "seq_over", "box": "clip1", "dry_run": True})
        self.assertTrue(dry_resp["ok"])
        self.assertTrue(dry_resp["blocked"])
        self.assertEqual(dry_resp["mode"], "gpu")
        self.assertIn("991", dry_resp["reason"])

    def test_flatten_eligibility_does_not_falsely_block_frame0_replaced_960f_clip(self):
        from h3_continuity import patches

        # 960f clip with base_ctx=39 (999 -> 1008 grid frames > 991) whose frame 0 is replaced by an active
        # visual patch (with fade_out so it routes to GPU flatten) has out_ctx == 0 -> 960 -> 974 <= 991,
        # so it must NOT be falsely blocked.
        tl_f0 = rules.parse(
            json.dumps(
                {
                    "version": 1,
                    "boxes": [
                        {
                            "id": "clip1",
                            "frames": 960,
                            "prompt": "Long continuing",
                            "cut": False,
                            "exact": True,
                            "patches": [
                                {
                                    "id": "p_f0",
                                    "kind": "ai_chunk",
                                    "in_frame": 0,
                                    "out_frame": 50,
                                    "fade_out": 5,
                                    "audio_mode": "keep_original",
                                }
                            ],
                        }
                    ],
                }
            )
        )
        base_entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 1008,
            "played": 960,
            "context_frames": 39,
            "created": "2026-01-01T00:00:00",
            "video": {"file": "seg_0001.mp4", "frames": 960, "fps": 24, "width": 64, "height": 48},
            "timeline": {"box": "clip1"},
        }
        patch_entry = {
            "patch": "p_f0",
            "stem": "patch_p_f0",
            "frames": 56,
            "context_frames": 0,
            "base_take": "2026-01-01T00:00:00",
            "video": {"file": "patch_p_f0.mp4", "frames": 50, "fps": 24, "width": 64, "height": 48},
        }
        manifest = {
            "version": 1,
            "name": "seq_f0_960",
            "segments": [base_entry],
            "patches": [patch_entry],
            "takes": [],
        }

        # 1) Folder-less eligibility check: frame 0 replaced -> out_ctx == 0 -> NOT blocked.
        elig_mem = patches.check_flatten_eligibility(tl_f0, 0, "", manifest)
        self.assertEqual(elig_mem.mode, "gpu")
        self.assertFalse(elig_mem.blocked)

        # 2) Real-folder eligibility + build_gpu_flatten_plan with base latents, overlap video, and patch video on disk.
        base_v = torch.zeros((1, 24, timing.tokens_for_frames(39), 3, 4), dtype=torch.float32)
        base_a = torch.zeros((1, 32, 2, timing.ticks_for_frames(39)), dtype=torch.float32)
        store.save_segment(self.root, base_entry, base_v, base_a, None)
        _write_test_mp4(os.path.join(self.root, "seg_0001_overlap.mp4"), 64, 48, frames=5, fps=24)
        base_entry["video"]["overlap"] = {"file": "seg_0001_overlap.mp4", "fps": 24}
        _write_test_mp4(os.path.join(self.root, "patch_p_f0.mp4"), 64, 48, frames=5, fps=24)
        store.save_segment(self.root, patch_entry, base_v, base_a, None)

        elig_disk = patches.check_flatten_eligibility(tl_f0, 0, self.root, manifest)
        self.assertEqual(elig_disk.mode, "gpu")
        self.assertFalse(elig_disk.blocked)

        plan = flatten.build_gpu_flatten_plan(self.root, tl_f0, manifest, 0)
        self.assertEqual(plan["context_frames"], 0)
        self.assertEqual(plan["visible_frames"], 960)
        self.assertEqual(plan["grid_frames"], 974)

        # 3) Switch cutting away at frame 0 also breaks incoming video (out_ctx == 0 -> NOT blocked).
        tl_sw = rules.parse(
            json.dumps(
                {
                    "version": 1,
                    "boxes": [{"id": "clip1", "frames": 960, "prompt": "Switch cut", "cut": False, "exact": True}],
                }
            )
        )
        tl_sw.layers = {"clip1": [{"id": "layer1"}]}
        tl_sw.switches = {"clip1": {"sound": "screen", "fade": 0, "cuts": [{"at": 0, "to": "layer1"}]}}
        elig_sw = patches.check_flatten_eligibility(tl_sw, 0, self.root, manifest)
        self.assertEqual(elig_sw.mode, "gpu")
        self.assertFalse(elig_sw.blocked)

        # 4) Contrast: mid-clip fade patch [200, 250) leaves frame 0 intact -> out_ctx == 39 -> 999 (1008 grid) -> BLOCKED.
        tl_mid = rules.parse(
            json.dumps(
                {
                    "version": 1,
                    "boxes": [
                        {
                            "id": "clip1",
                            "frames": 960,
                            "prompt": "Mid patch",
                            "cut": False,
                            "exact": True,
                            "patches": [
                                {
                                    "id": "p_mid",
                                    "kind": "ai_chunk",
                                    "in_frame": 200,
                                    "out_frame": 250,
                                    "fade_out": 5,
                                    "audio_mode": "keep_original",
                                }
                            ],
                        }
                    ],
                }
            )
        )
        mid_entry = {**patch_entry, "patch": "p_mid"}
        manifest_mid = {**manifest, "patches": [mid_entry]}
        elig_mid = patches.check_flatten_eligibility(tl_mid, 0, self.root, manifest_mid)
        self.assertEqual(elig_mid.mode, "gpu")
        self.assertTrue(elig_mid.blocked)
        self.assertIn("991", elig_mid.reason)

    def test_timeline_node_flatten_with_out_ctx_passes_prefix_frames_and_restores_context_latents(self):
        from h3_continuity import stacks, timeline_node

        out_ctx = 39
        visible = 60
        grid_frames = flatten._grid_frames_for(out_ctx + visible)  # 99 -> 107
        ctx_tokens = timing.tokens_for_frames(out_ctx)
        ctx_ticks = timing.ticks_for_frames(out_ctx)

        # Predecessor clip video so _load_gpu_flatten_context_frames loads 39 tail frames.
        pred_mp4 = os.path.join(self.root, "seg_0001.mp4")
        _write_test_mp4(pred_mp4, 64, 48, frames=45, fps=24)
        pred_entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 45,
            "played": 45,
            "context_frames": 0,
            "created": "2026-01-01T00:00:00",
            "video": {"file": "seg_0001.mp4", "frames": 45, "fps": 24, "width": 64, "height": 48},
            "timeline": {"box": "clip1"},
        }

        # Continuing clip2 base entry with intact context_frames=39, overlap video, latents, and waveform.
        base_entry = {
            "index": 2,
            "stem": "seg_0002",
            "frames": grid_frames,
            "played": visible,
            "context_frames": out_ctx,
            "carried_audio": True,
            "carried_from": "2026-01-01T00:00:00",
            "audio_sample_rate": 32000,
            "created": "2026-01-01T00:01:00",
            "video": {
                "file": "seg_0002.mp4",
                "frames": visible,
                "fps": 24,
                "width": 64,
                "height": 48,
                "overlap": {"file": "seg_0002_overlap.mp4", "fps": 24},
            },
            "timeline": {"box": "clip2"},
        }
        _write_test_mp4(os.path.join(self.root, "seg_0002.mp4"), 64, 48, frames=visible, fps=24)
        _write_test_mp4(os.path.join(self.root, "seg_0002_overlap.mp4"), 64, 48, frames=out_ctx, fps=24)
        base_video_sentinel = torch.full((1, 24, timing.tokens_for_frames(grid_frames), 3, 4), 3.25, dtype=torch.float32)
        base_audio_sentinel = torch.full((1, 32, 2, timing.ticks_for_frames(grid_frames)), -2.5, dtype=torch.float32)
        base_wave = torch.full((2, timing.sample_at_frame(out_ctx + visible, 32000)), 0.4, dtype=torch.float32)
        store.save_segment(self.root, base_entry, base_video_sentinel, base_audio_sentinel, base_wave)

        # Composited stack video + waveform for clip2.
        stack_mp4 = os.path.join(self.root, "stack@clip2.mp4")
        _write_test_mp4(stack_mp4, 64, 48, frames=visible, fps=24)
        stack_entry = {
            "index": 2,
            "stem": "stack@clip2",
            "frames": visible,
            "played": visible,
            "context_frames": 0,
            "audio_sample_rate": 32000,
            "video": {"file": "stack@clip2.mp4", "frames": visible, "fps": 24, "width": 64, "height": 48},
        }
        from safetensors.torch import save_file as st_save_file

        stack_wave = torch.full((2, timing.sample_at_frame(visible, 32000)), 0.15, dtype=torch.float32)
        st_save_file({"waveform": stack_wave}, os.path.join(self.root, f"{stack_entry['stem']}.safetensors"))

        tl_doc = {
            "version": 1,
            "boxes": [
                {"id": "clip1", "frames": 45, "prompt": "Pred", "cut": True, "exact": True, "seed": 1},
                {"id": "clip2", "frames": visible, "prompt": "Cont", "cut": False, "exact": True, "seed": 2},
            ],
        }
        parsed = rules.parse(json.dumps(tl_doc))
        parsed.layers = {"clip2": [{"id": "layer1"}]}
        manifest = {"version": 1, "name": "seq_ctx_flat", "segments": [pred_entry, base_entry], "patches": [], "takes": []}

        vae = _FiniteRFCausalVideoVAE()
        audio_vae = _FiniteRFAudioVAE()

        with mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry), \
             mock.patch.object(chunked_encode, "encode_video_file", wraps=chunked_encode.encode_video_file) as spy_v, \
             mock.patch.object(chunked_encode, "encode_audio_chunked", wraps=chunked_encode.encode_audio_chunked) as spy_a, \
             mock.patch.object(flatten, "_build_flattened_waveform", wraps=flatten._build_flattened_waveform) as spy_w:
            out = timeline_node.H3C_Timeline.flatten(
                1,
                parsed,
                "seq_ctx_flat",
                self.root,
                manifest,
                64,
                48,
                39,
                True,
                768,
                0,
                None,
                vae,
                audio_vae,
                None,
            )

            self.assertEqual(spy_v.call_count, 1)
            prefix_arg = spy_v.call_args.kwargs["prefix_frames"]
            self.assertIsNotNone(prefix_arg)
            self.assertEqual(tuple(prefix_arg.shape), (out_ctx, 48, 64, 3))
            self.assertEqual(spy_v.call_args.kwargs["grid_frames"], grid_frames)
            self.assertEqual(spy_v.call_args.kwargs["frame_count"], visible)

            self.assertEqual(spy_w.call_count, 1)
            self.assertEqual(spy_a.call_count, 1)
            passed_wave = spy_a.call_args.args[1]
            self.assertEqual(int(passed_wave.shape[1]), timing.sample_at_frame(out_ctx + visible, 32000))
            self.assertEqual(spy_a.call_args.args[3], grid_frames)

            latent_dict = out[2]
            segment = out[3]
            v_lat, a_lat = latent_dict["samples"].tensors
            self.assertEqual(tuple(v_lat.shape), (1, 24, timing.tokens_for_frames(grid_frames), 3, 4))
            self.assertEqual(tuple(a_lat.shape), (1, 32, 2, timing.ticks_for_frames(grid_frames)))
            # Context prefix latents must be restored verbatim from base_entry.
            self.assertTrue(torch.allclose(v_lat[:, :, :ctx_tokens], base_video_sentinel[:, :, :ctx_tokens], atol=1e-6))
            self.assertFalse(torch.allclose(v_lat[:, :, ctx_tokens:], base_video_sentinel[:, :, ctx_tokens:], atol=1e-3))
            self.assertTrue(torch.allclose(a_lat[..., :ctx_ticks], base_audio_sentinel[..., :ctx_ticks], atol=1e-6))
            self.assertEqual(segment.context_frames, out_ctx)
            self.assertEqual(segment.timeline["flatten_meta"]["context_frames"], out_ctx)
            self.assertTrue(segment.timeline["flatten_meta"]["carried_audio"])

    def test_timeline_node_flatten_decodes_base_video_prefix_first_without_reading_pred_mp4(self):
        from h3_continuity import stacks, timeline_node

        class _DecodableCausalVideoVAE(_FiniteRFCausalVideoVAE):
            def __init__(self, decode_fill: float = 0.37):
                super().__init__()
                self.decode_fill = decode_fill
                self.decode_calls: list[tuple[int, ...]] = []

            def decode(self, latents: torch.Tensor) -> torch.Tensor:
                self.decode_calls.append(tuple(int(x) for x in latents.shape))
                toks = int(latents.shape[2])
                frames = 1 if toks <= 1 else (toks - 1) * 4 + 1
                h = int(latents.shape[3]) * 16
                w = int(latents.shape[4]) * 16
                return torch.full((1, frames, h, w, 3), self.decode_fill, dtype=torch.float32)

        out_ctx = 39
        visible = 60
        grid_frames = flatten._grid_frames_for(out_ctx + visible)  # 99 -> 107
        ctx_tokens = timing.tokens_for_frames(out_ctx)

        pred_mp4 = os.path.join(self.root, "seg_0001_post.mp4")
        _write_test_mp4(pred_mp4, 64, 48, frames=45, fps=24)
        pred_entry = {
            "index": 1,
            "stem": "seg_0001_post",
            "frames": 45,
            "played": 45,
            "context_frames": 0,
            "created": "2026-01-01T00:00:00",
            "video": {"file": "seg_0001_post.mp4", "frames": 90, "fps": 48, "width": 64, "height": 48},
            "timeline": {"box": "clip1"},
        }
        base_entry = {
            "index": 2,
            "stem": "seg_0002_dec",
            "frames": grid_frames,
            "played": visible,
            "context_frames": out_ctx,
            "carried_audio": True,
            "carried_from": "2026-01-01T00:00:00",
            "audio_sample_rate": 32000,
            "created": "2026-01-01T00:01:00",
            "video": {
                "file": "seg_0002_dec.mp4",
                "frames": visible,
                "fps": 24,
                "width": 64,
                "height": 48,
                "overlap": {"file": "seg_0002_dec_overlap.mp4", "fps": 24},
            },
            "timeline": {"box": "clip2"},
        }
        _write_test_mp4(os.path.join(self.root, "seg_0002_dec.mp4"), 64, 48, frames=visible, fps=24)
        _write_test_mp4(os.path.join(self.root, "seg_0002_dec_overlap.mp4"), 64, 48, frames=out_ctx, fps=24)
        base_video_sentinel = torch.full((1, 24, timing.tokens_for_frames(grid_frames), 3, 4), 2.5, dtype=torch.float32)
        base_audio_sentinel = torch.full((1, 32, 2, timing.ticks_for_frames(grid_frames)), -1.5, dtype=torch.float32)
        base_wave = torch.full((2, timing.sample_at_frame(out_ctx + visible, 32000)), 0.4, dtype=torch.float32)
        store.save_segment(self.root, base_entry, base_video_sentinel, base_audio_sentinel, base_wave)

        stack_mp4 = os.path.join(self.root, "stack@clip2_dec.mp4")
        _write_test_mp4(stack_mp4, 64, 48, frames=visible, fps=24)
        stack_entry = {
            "index": 2,
            "stem": "stack@clip2_dec",
            "frames": visible,
            "played": visible,
            "context_frames": 0,
            "audio_sample_rate": 32000,
            "video": {"file": "stack@clip2_dec.mp4", "frames": visible, "fps": 24, "width": 64, "height": 48},
        }
        from safetensors.torch import save_file as st_save_file

        stack_wave = torch.full((2, timing.sample_at_frame(visible, 32000)), 0.15, dtype=torch.float32)
        st_save_file({"waveform": stack_wave}, os.path.join(self.root, f"{stack_entry['stem']}.safetensors"))

        parsed = rules.parse(json.dumps({
            "version": 1,
            "boxes": [
                {"id": "clip1", "frames": 45, "prompt": "Pred", "cut": True, "exact": True, "seed": 1},
                {"id": "clip2", "frames": visible, "prompt": "Cont", "cut": False, "exact": True, "seed": 2},
            ],
        }))
        parsed.layers = {"clip2": [{"id": "layer1"}]}
        manifest = {"version": 1, "name": "seq_ctx_dec", "segments": [pred_entry, base_entry], "patches": [], "takes": []}

        vae = _DecodableCausalVideoVAE(decode_fill=0.37)
        audio_vae = _FiniteRFAudioVAE()

        real_av_open = av.open
        opened_paths: list[str] = []

        def _tracking_av_open(path, *args, **kwargs):
            opened_paths.append(os.path.abspath(str(path)))
            return real_av_open(path, *args, **kwargs)

        with mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry), \
             mock.patch.object(av, "open", side_effect=_tracking_av_open), \
             mock.patch.object(chunked_encode, "encode_video_file", wraps=chunked_encode.encode_video_file) as spy_v:
            out = timeline_node.H3C_Timeline.flatten(
                1, parsed, "seq_ctx_dec", self.root, manifest,
                64, 48, out_ctx, True, 768, 0, None, vae, audio_vae, None,
            )

        self.assertEqual(vae.decode_calls, [(1, 24, ctx_tokens, 3, 4)])
        self.assertNotIn(os.path.abspath(pred_mp4), opened_paths)
        prefix_arg = spy_v.call_args.kwargs["prefix_frames"]
        self.assertIsNotNone(prefix_arg)
        self.assertEqual(tuple(prefix_arg.shape), (out_ctx, 48, 64, 3))
        self.assertTrue(torch.allclose(prefix_arg, torch.full_like(prefix_arg, 0.37)))
        v_lat, _ = out[2]["samples"].tensors
        self.assertTrue(torch.allclose(v_lat[:, :, :ctx_tokens], base_video_sentinel[:, :, :ctx_tokens], atol=1e-6))
        self.assertEqual(out[3].context_frames, out_ctx)

    def test_timeline_node_flatten_post_processed_pred_without_vae_decode_resets_out_ctx_to_zero(self):
        from h3_continuity import stacks, timeline_node

        out_ctx = 39
        visible = 60
        grid_frames_orig = flatten._grid_frames_for(out_ctx + visible)

        pred_mp4 = os.path.join(self.root, "seg_0001_pp.mp4")
        _write_test_mp4(pred_mp4, 64, 48, frames=45, fps=24)

        base_entry = {
            "index": 2,
            "stem": "seg_0002_pp",
            "frames": grid_frames_orig,
            "played": visible,
            "context_frames": out_ctx,
            "carried_audio": True,
            "carried_from": "2026-01-01T00:00:00",
            "audio_sample_rate": 32000,
            "created": "2026-01-01T00:01:00",
            "video": {
                "file": "seg_0002_pp.mp4",
                "frames": visible,
                "fps": 24,
                "width": 64,
                "height": 48,
                "overlap": {"file": "seg_0002_pp_overlap.mp4", "fps": 24},
            },
            "timeline": {"box": "clip2"},
        }
        _write_test_mp4(os.path.join(self.root, "seg_0002_pp.mp4"), 64, 48, frames=visible, fps=24)
        _write_test_mp4(os.path.join(self.root, "seg_0002_pp_overlap.mp4"), 64, 48, frames=out_ctx, fps=24)
        base_video_sentinel = torch.full((1, 24, timing.tokens_for_frames(grid_frames_orig), 3, 4), 2.5, dtype=torch.float32)
        base_audio_sentinel = torch.full((1, 32, 2, timing.ticks_for_frames(grid_frames_orig)), -1.5, dtype=torch.float32)
        base_wave = torch.full((2, timing.sample_at_frame(out_ctx + visible, 32000)), 0.4, dtype=torch.float32)
        store.save_segment(self.root, base_entry, base_video_sentinel, base_audio_sentinel, base_wave)

        stack_mp4 = os.path.join(self.root, "stack@clip2_pp.mp4")
        _write_test_mp4(stack_mp4, 64, 48, frames=visible, fps=24)
        stack_entry = {
            "index": 2,
            "stem": "stack@clip2_pp",
            "frames": visible,
            "played": visible,
            "context_frames": 0,
            "audio_sample_rate": 32000,
            "video": {"file": "stack@clip2_pp.mp4", "frames": visible, "fps": 24, "width": 64, "height": 48},
        }
        from safetensors.torch import save_file as st_save_file

        stack_wave = torch.full((2, timing.sample_at_frame(visible, 32000)), 0.15, dtype=torch.float32)
        st_save_file({"waveform": stack_wave}, os.path.join(self.root, f"{stack_entry['stem']}.safetensors"))

        parsed = rules.parse(json.dumps({
            "version": 1,
            "boxes": [
                {"id": "clip1", "frames": 45, "prompt": "Pred", "cut": True, "exact": True, "seed": 1},
                {"id": "clip2", "frames": visible, "prompt": "Cont", "cut": False, "exact": True, "seed": 2},
            ],
        }))
        parsed.layers = {"clip2": [{"id": "layer1"}]}

        post_processed_preds = [
            {
                "index": 1,
                "stem": "seg_0001_pp",
                "frames": 45,
                "played": 45,
                "context_frames": 0,
                "created": "2026-01-01T00:00:00",
                "video": {"file": "seg_0001_pp.mp4", "frames": 90, "fps": 48, "width": 64, "height": 48},
                "timeline": {"box": "clip1"},
            },
            {
                "index": 1,
                "stem": "seg_0001_pp",
                "frames": 45,
                "played": 45,
                "context_frames": 0,
                "latent_width": 64,
                "latent_height": 48,
                "created": "2026-01-01T00:00:00",
                "video": {"file": "seg_0001_pp.mp4", "frames": 45, "fps": 24, "width": 128, "height": 96},
                "timeline": {"box": "clip1"},
            },
        ]

        for pred_entry in post_processed_preds:
            manifest = {"version": 1, "name": "seq_ctx_pp", "segments": [pred_entry, base_entry], "patches": [], "takes": []}
            # _FiniteRFCausalVideoVAE has no .decode() -> must fall back to pred MP4, reject it, and reset out_ctx to 0.
            vae = _FiniteRFCausalVideoVAE()
            audio_vae = _FiniteRFAudioVAE()

            with mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry), \
                 mock.patch.object(chunked_encode, "encode_video_file", wraps=chunked_encode.encode_video_file) as spy_v:
                out = timeline_node.H3C_Timeline.flatten(
                    1, parsed, "seq_ctx_pp", self.root, manifest,
                    64, 48, out_ctx, True, 768, 0, None, vae, audio_vae, None,
                )

            self.assertIsNone(spy_v.call_args.kwargs["prefix_frames"])
            self.assertEqual(spy_v.call_args.kwargs["grid_frames"], flatten._grid_frames_for(visible))
            segment = out[3]
            self.assertEqual(segment.context_frames, 0)
            self.assertEqual(segment.timeline["flatten_meta"]["context_frames"], 0)
            self.assertFalse(segment.timeline["flatten_meta"]["carried_audio"])

    def test_timeline_node_flatten_failing_vae_decode_falls_back_to_clean_pred_and_resets_post_processed(self):
        from h3_continuity import stacks, timeline_node

        class _FailingDecodeCausalVideoVAE(_FiniteRFCausalVideoVAE):
            def __init__(self, mode: str = "oom"):
                super().__init__()
                self.mode = mode
                self.decode_calls = 0

            def decode(self, latents: torch.Tensor):
                self.decode_calls += 1
                if self.mode == "oom":
                    raise RuntimeError("CUDA out of memory")
                return None

        out_ctx = 39
        visible = 60
        grid_frames_orig = flatten._grid_frames_for(out_ctx + visible)
        ctx_tokens = timing.tokens_for_frames(out_ctx)

        pred_mp4 = os.path.join(self.root, "seg_0001_fb.mp4")
        _write_test_mp4(pred_mp4, 64, 48, frames=45, fps=24)

        base_entry = {
            "index": 2,
            "stem": "seg_0002_fb",
            "frames": grid_frames_orig,
            "played": visible,
            "context_frames": out_ctx,
            "carried_audio": True,
            "carried_from": "2026-01-01T00:00:00",
            "audio_sample_rate": 32000,
            "created": "2026-01-01T00:01:00",
            "video": {
                "file": "seg_0002_fb.mp4",
                "frames": visible,
                "fps": 24,
                "width": 64,
                "height": 48,
                "overlap": {"file": "seg_0002_fb_overlap.mp4", "fps": 24},
            },
            "timeline": {"box": "clip2"},
        }
        _write_test_mp4(os.path.join(self.root, "seg_0002_fb.mp4"), 64, 48, frames=visible, fps=24)
        _write_test_mp4(os.path.join(self.root, "seg_0002_fb_overlap.mp4"), 64, 48, frames=out_ctx, fps=24)
        base_video_sentinel = torch.full((1, 24, timing.tokens_for_frames(grid_frames_orig), 3, 4), 2.5, dtype=torch.float32)
        base_audio_sentinel = torch.full((1, 32, 2, timing.ticks_for_frames(grid_frames_orig)), -1.5, dtype=torch.float32)
        base_wave = torch.full((2, timing.sample_at_frame(out_ctx + visible, 32000)), 0.4, dtype=torch.float32)
        store.save_segment(self.root, base_entry, base_video_sentinel, base_audio_sentinel, base_wave)

        stack_mp4 = os.path.join(self.root, "stack@clip2_fb.mp4")
        _write_test_mp4(stack_mp4, 64, 48, frames=visible, fps=24)
        stack_entry = {
            "index": 2,
            "stem": "stack@clip2_fb",
            "frames": visible,
            "played": visible,
            "context_frames": 0,
            "audio_sample_rate": 32000,
            "video": {"file": "stack@clip2_fb.mp4", "frames": visible, "fps": 24, "width": 64, "height": 48},
        }
        from safetensors.torch import save_file as st_save_file

        stack_wave = torch.full((2, timing.sample_at_frame(visible, 32000)), 0.15, dtype=torch.float32)
        st_save_file({"waveform": stack_wave}, os.path.join(self.root, f"{stack_entry['stem']}.safetensors"))

        parsed = rules.parse(json.dumps({
            "version": 1,
            "boxes": [
                {"id": "clip1", "frames": 45, "prompt": "Pred", "cut": True, "exact": True, "seed": 1},
                {"id": "clip2", "frames": visible, "prompt": "Cont", "cut": False, "exact": True, "seed": 2},
            ],
        }))
        parsed.layers = {"clip2": [{"id": "layer1"}]}

        clean_pred = {
            "index": 1,
            "stem": "seg_0001_fb",
            "frames": 45,
            "played": 45,
            "context_frames": 0,
            "created": "2026-01-01T00:00:00",
            "video": {"file": "seg_0001_fb.mp4", "frames": 45, "fps": 24, "width": 64, "height": 48},
            "timeline": {"box": "clip1"},
        }
        for mode in ("oom", "none"):
            manifest_clean = {
                "version": 1,
                "name": "seq_ctx_fb_clean",
                "segments": [clean_pred, base_entry],
                "patches": [],
                "takes": [],
            }
            vae = _FailingDecodeCausalVideoVAE(mode=mode)
            audio_vae = _FiniteRFAudioVAE()
            with mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry), \
                 mock.patch.object(chunked_encode, "encode_video_file", wraps=chunked_encode.encode_video_file) as spy_v:
                out = timeline_node.H3C_Timeline.flatten(
                    1, parsed, "seq_ctx_fb_clean", self.root, manifest_clean,
                    64, 48, out_ctx, True, 768, 0, None, vae, audio_vae, None,
                )
            self.assertEqual(vae.decode_calls, 1)
            prefix_arg = spy_v.call_args.kwargs["prefix_frames"]
            self.assertIsNotNone(prefix_arg)
            self.assertEqual(tuple(prefix_arg.shape), (out_ctx, 48, 64, 3))
            v_lat, _ = out[2]["samples"].tensors
            self.assertTrue(torch.allclose(v_lat[:, :, :ctx_tokens], base_video_sentinel[:, :, :ctx_tokens], atol=1e-6))
            self.assertEqual(out[3].context_frames, out_ctx)
            self.assertEqual(out[3].timeline["flatten_meta"]["context_frames"], out_ctx)

        post_processed_pred = {
            "index": 1,
            "stem": "seg_0001_fb",
            "frames": 45,
            "played": 45,
            "context_frames": 0,
            "created": "2026-01-01T00:00:00",
            "video": {"file": "seg_0001_fb.mp4", "frames": 90, "fps": 48, "width": 64, "height": 48},
            "timeline": {"box": "clip1"},
        }
        manifest_pp = {
            "version": 1,
            "name": "seq_ctx_fb_pp",
            "segments": [post_processed_pred, base_entry],
            "patches": [],
            "takes": [],
        }
        vae_pp = _FailingDecodeCausalVideoVAE(mode="oom")
        audio_vae_pp = _FiniteRFAudioVAE()
        with mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry), \
             mock.patch.object(chunked_encode, "encode_video_file", wraps=chunked_encode.encode_video_file) as spy_v:
            out_pp = timeline_node.H3C_Timeline.flatten(
                1, parsed, "seq_ctx_fb_pp", self.root, manifest_pp,
                64, 48, out_ctx, True, 768, 0, None, vae_pp, audio_vae_pp, None,
            )
        self.assertEqual(vae_pp.decode_calls, 1)
        self.assertIsNone(spy_v.call_args.kwargs["prefix_frames"])
        self.assertEqual(spy_v.call_args.kwargs["grid_frames"], flatten._grid_frames_for(visible))
        self.assertEqual(out_pp[3].context_frames, 0)
        self.assertEqual(out_pp[3].timeline["flatten_meta"]["context_frames"], 0)
        self.assertFalse(out_pp[3].timeline["flatten_meta"]["carried_audio"])


if __name__ == "__main__":
    unittest.main()
