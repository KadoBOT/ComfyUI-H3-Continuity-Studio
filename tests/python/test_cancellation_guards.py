"""Unit tests for injectable cancellation guards across decode and export pipelines."""

from __future__ import annotations

import contextlib
import json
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

    def _throw_if_interrupted():
        if mm._interrupted:
            raise InterruptProcessingException("Processing interrupted")

    @contextlib.contextmanager
    def _cuda_device_context(_device):
        yield

    mm.throw_exception_if_processing_interrupted = _throw_if_interrupted
    mm.cuda_device_context = _cuda_device_context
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
        fp._output_dir = tempfile.mkdtemp(prefix="h3c-stub-output-")
        fp.get_output_directory = lambda: fp._output_dir
        fp.get_input_directory = lambda: fp._output_dir
        fp.get_temp_directory = lambda: fp._output_dir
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

    if "comfy_extras.nodes_audio" not in sys.modules:
        comfy_extras = types.ModuleType("comfy_extras")
        comfy_extras.__path__ = []
        nodes_audio = types.ModuleType("comfy_extras.nodes_audio")
        nodes_audio.load = lambda *_args, **_kwargs: (torch.zeros((1, 1)), 32000)
        comfy_extras.nodes_audio = nodes_audio
        sys.modules["comfy_extras"] = comfy_extras
        sys.modules["comfy_extras.nodes_audio"] = nodes_audio

    return mm


_MM = _bootstrap_comfy_or_stubs()
InterruptProcessingException = _MM.InterruptProcessingException

from h3_continuity import audio_halo, continuous_decode, interrupt, media, nodes, store, timing


class _CountingTemporalFSM:
    def __init__(self):
        self.noncausal = False
        self.tokens_chunk_size = 5
        self.token_overlap = 2
        self.token_drop = 0
        self.vae_ratio_t = 4
        self.frame_pre_padding = 3
        self.frame_overlap = 5
        self.still_frame = None
        self.latents_mean = torch.zeros(24, dtype=torch.float32)
        self.latents_std = torch.ones(24, dtype=torch.float32)
        self.decode_calls = 0

    def _decode_temporal_chunks(self, z_len):
        pad = (-z_len) % self.tokens_chunk_size
        num = (z_len + pad) // self.tokens_chunk_size
        return pad, max(1, num)

    def decode_output_shape(self, shape):
        b, _, z_len, h, w = shape
        return (b, 3, timing.frames_for_tokens(z_len), h * 16, w * 16)

    def _adaptive_decode(self, clip_z, frame_slice=None):
        self.decode_calls += 1
        b, _, t, h, w = clip_z.shape
        out = torch.zeros((b, 3, t * self.vae_ratio_t, h * 16, w * 16), dtype=torch.float32)
        if frame_slice is not None:
            out = out[:, :, frame_slice]
        return out

    @staticmethod
    def blend(a, b, overlap, dim=-3):
        return b

    @staticmethod
    def _finalize_pixels(x):
        return x.clamp(0.0, 1.0)


class _CountingNonCausalDecoder:
    def __init__(self, block=5):
        self.block = block
        self.blocks_decoded = 0
        self.closed_count = 0

    def iter_decode(self, z):
        b, _, t, h, w = z.shape

        def _gen():
            try:
                for t0 in range(0, t, self.block):
                    self.blocks_decoded += 1
                    frames = min(self.block, t - t0) * 4
                    yield t0, torch.zeros((b, 3, frames, h * 16, w * 16), dtype=torch.float32)
            finally:
                self.closed_count += 1

        return _gen()


class _CountingNonCausalFSM:
    def __init__(self, block=5):
        self.noncausal = True
        self.decoder = _CountingNonCausalDecoder(block=block)
        self.latents_mean = torch.zeros(24, dtype=torch.float32)
        self.latents_std = torch.ones(24, dtype=torch.float32)

    @staticmethod
    def post_quant_conv(z):
        return z

    @staticmethod
    def _finalize_pixels(x):
        return x.clamp(0.0, 1.0)


class _CountingGenericVAE:
    def __init__(self):
        self.decode_calls = 0

    def decode(self, z):
        self.decode_calls += 1
        b, _, t, h, w = z.shape
        return torch.zeros((b, t * 4, h * 16, w * 16, 3), dtype=torch.float32)


class _CountingAudioVAE:
    def __init__(self, hop=800, sample_rate=32000):
        self.audio_sample_rate = sample_rate
        self.upscale_ratio = hop
        self.decode_calls = 0

    def decode(self, z):
        self.decode_calls += 1
        b, _, _, t = z.shape
        return torch.zeros((b, t * self.upscale_ratio, 2), dtype=torch.float32)


class InterruptHelperTest(unittest.TestCase):
    def test_check_interrupted_calls_comfy_and_propagates_exception(self):
        with mock.patch.object(
            _MM,
            "throw_exception_if_processing_interrupted",
            side_effect=InterruptProcessingException("cancelled"),
        ) as mocked:
            with self.assertRaises(InterruptProcessingException):
                interrupt.check_interrupted()
            mocked.assert_called_once()

    def test_check_interrupted_noops_when_comfy_missing(self):
        orig_import = __import__

        def _blocked_import(name, *args, **kwargs):
            if name == "comfy" or name.startswith("comfy."):
                raise ImportError("no comfy")
            return orig_import(name, *args, **kwargs)

        with mock.patch("builtins.__import__", side_effect=_blocked_import):
            interrupt.check_interrupted()


class VideoVAEChunkCancellationTest(unittest.TestCase):
    def test_iter_temporal_stream_cancels_before_next_chunk_and_closes(self):
        fsm = _CountingTemporalFSM()
        vae = SimpleNamespace(first_stage_model=fsm, device=torch.device("cpu"), vae_dtype=torch.float32)
        z = torch.zeros((1, 24, 15, 2, 2), dtype=torch.float32)  # 3 chunks of 5 tokens

        cancelled = False

        def check_cancel():
            if cancelled:
                raise InterruptProcessingException("cancel temporal")

        mode, gen = continuous_decode.iter_video_vae_chunks(vae, z, check_cancel=check_cancel)
        self.assertEqual(mode, "temporal_stream")
        first_chunk = next(gen)
        self.assertEqual(fsm.decode_calls, 1)
        self.assertGreater(first_chunk.shape[0], 0)

        cancelled = True
        with self.assertRaises(InterruptProcessingException):
            next(gen)
        self.assertEqual(fsm.decode_calls, 1)
        # Generator is closed cleanly after raising
        self.assertIsNone(gen.gi_frame)

    def test_iter_noncausal_stream_cancels_and_closes_inner_decoder(self):
        fsm = _CountingNonCausalFSM(block=5)
        vae = SimpleNamespace(
            first_stage_model=fsm,
            device=torch.device("cpu"),
            vae_dtype=torch.float32,
            patcher=SimpleNamespace(),
            memory_used_decode=lambda *_a: 1024,
        )
        z = torch.zeros((1, 24, 15, 2, 2), dtype=torch.float32)  # 3 blocks

        cancelled = False

        def check_cancel():
            if cancelled:
                raise InterruptProcessingException("cancel noncausal stream")

        with (
            mock.patch.object(_MM, "get_free_memory", return_value=16 * 1024**3, create=True) as mock_free,
            mock.patch.object(_MM, "load_models_gpu", create=True),
        ):
            mode, gen = continuous_decode.iter_video_vae_chunks(vae, z, check_cancel=check_cancel)
            mock_free.assert_called_once_with(vae.device)
            self.assertEqual(mode, "noncausal_stream")
            _ = next(gen)
            self.assertEqual(fsm.decoder.blocks_decoded, 1)

            cancelled = True
            with self.assertRaises(InterruptProcessingException):
                next(gen)
            self.assertEqual(fsm.decoder.closed_count, 1)
            self.assertIsNone(gen.gi_frame)

    def test_iter_noncausal_windowed_cancels_and_closes_inner_decoder(self):
        fsm = _CountingNonCausalFSM(block=5)
        # Force windowed mode: z_len > 4*block and memory_used_decode > 0.85 * free_vram
        vae = SimpleNamespace(
            first_stage_model=fsm,
            device=torch.device("cpu"),
            vae_dtype=torch.float32,
            patcher=SimpleNamespace(),
            memory_used_decode=lambda shape, _dt: int(shape[2]) * 100,
        )
        z = torch.zeros((1, 24, 30, 2, 2), dtype=torch.float32)

        cancelled = False

        def check_cancel():
            if cancelled:
                raise InterruptProcessingException("cancel noncausal windowed")

        with (
            mock.patch.object(_MM, "get_free_memory", return_value=1000, create=True) as mock_free,
            mock.patch.object(_MM, "load_models_gpu", create=True),
        ):
            mode, gen = continuous_decode.iter_video_vae_chunks(vae, z, check_cancel=check_cancel)
            mock_free.assert_called_once_with(vae.device)
            self.assertEqual(mode, "noncausal_windowed")
            _ = next(gen)
            calls_before = fsm.decoder.blocks_decoded
            self.assertGreaterEqual(calls_before, 1)

            cancelled = True
            with self.assertRaises(InterruptProcessingException):
                next(gen)
            self.assertGreaterEqual(fsm.decoder.closed_count, 1)
            self.assertIsNone(gen.gi_frame)

    def test_iter_generic_vae_chunked_cancels_before_next_window(self):
        vae = _CountingGenericVAE()
        z = torch.zeros((1, 24, 25, 2, 2), dtype=torch.float32)  # > 12-token window -> 3 windows

        cancelled = False

        def check_cancel():
            if cancelled:
                raise InterruptProcessingException("cancel generic")

        mode, gen = continuous_decode.iter_video_vae_chunks(vae, z, check_cancel=check_cancel)
        self.assertEqual(mode, "vae_chunked")
        _ = next(gen)
        self.assertEqual(vae.decode_calls, 1)

        cancelled = True
        with self.assertRaises(InterruptProcessingException):
            next(gen)
        self.assertEqual(vae.decode_calls, 1)
        self.assertIsNone(gen.gi_frame)


class AudioHaloCancellationTest(unittest.TestCase):
    def test_decode_audio_halo_stops_before_next_bigvgan_chunk(self):
        audio_vae = _CountingAudioVAE(hop=800, sample_rate=32000)
        z = torch.zeros((1, 32, 2, 160), dtype=torch.float32)  # 4 chunks at core_ticks=40

        def check_cancel():
            if audio_vae.decode_calls >= 1:
                raise InterruptProcessingException("cancel bigvgan")

        with self.assertRaises(InterruptProcessingException):
            audio_halo.decode_audio_halo(audio_vae, z, core_ticks=40, halo_ticks=8, check_cancel=check_cancel)
        self.assertEqual(audio_vae.decode_calls, 1)

    def test_fit_audio_samples_stops_before_next_sinc_block(self):
        # > 2 * _SINC_BLOCK_SAMPLES target within _MAX_DEFICIT_STRETCH so sinc loop runs multiple blocks
        n_in = 158000
        n_out = 160000
        wave = torch.zeros((2, n_in), dtype=torch.float32)

        calls = 0

        def check_cancel():
            nonlocal calls
            calls += 1
            if calls >= 3:  # 1 at entry, 1 on block 0, raise on block 1
                raise InterruptProcessingException("cancel sinc")

        with self.assertRaises(InterruptProcessingException):
            audio_halo.fit_audio_samples(wave, n_out, 32000, tolerance_samples=800, check_cancel=check_cancel)
        self.assertEqual(calls, 3)


class ContextAVDecodeCancellationTest(unittest.TestCase):
    def test_context_av_decode_node_propagates_interrupt_and_closes_generator(self):
        fsm = _CountingTemporalFSM()
        vae = SimpleNamespace(first_stage_model=fsm, device=torch.device("cpu"), vae_dtype=torch.float32)
        import comfy.nested_tensor

        samples = {
            "samples": comfy.nested_tensor.NestedTensor(
                [
                    torch.zeros((1, 24, 15, 2, 2), dtype=torch.float32),
                    torch.zeros((1, 32, 2, 40), dtype=torch.float32),
                ]
            )
        }

        def throw_after_first_chunk():
            if fsm.decode_calls >= 1:
                raise InterruptProcessingException("cancel context av")

        with mock.patch.object(
            _MM, "throw_exception_if_processing_interrupted", side_effect=throw_after_first_chunk
        ):
            with self.assertRaises(InterruptProcessingException):
                continuous_decode.H3C_ContextAVDecode.execute(samples, vae)
        self.assertEqual(fsm.decode_calls, 1)

    def test_context_av_decode_cancels_during_audio_halo_decode(self):
        fsm = _CountingTemporalFSM()
        vae = SimpleNamespace(first_stage_model=fsm, device=torch.device("cpu"), vae_dtype=torch.float32)
        audio_vae = _CountingAudioVAE(hop=800, sample_rate=32000)
        import comfy.nested_tensor

        samples = {
            "samples": comfy.nested_tensor.NestedTensor(
                [
                    torch.zeros((1, 24, 5, 2, 2), dtype=torch.float32),
                    torch.zeros((1, 32, 2, 160), dtype=torch.float32),
                ]
            )
        }

        def cancel_after_first_audio_chunk():
            if audio_vae.decode_calls >= 1:
                raise InterruptProcessingException("cancel context av audio")

        with self.assertRaises(InterruptProcessingException):
            continuous_decode.decode_context_av(
                samples,
                vae,
                audio_vae=audio_vae,
                core_ticks=40,
                halo_ticks=8,
                check_cancel=cancel_after_first_audio_chunk,
            )
        self.assertEqual(audio_vae.decode_calls, 1)

    def test_mux_audio_chunked_cancels_before_next_second(self):
        wave = torch.zeros((2, 32000 * 4), dtype=torch.float32)  # 4 seconds
        encoded_chunks = 0

        class _FakeStream:
            def encode(self, frame):
                nonlocal encoded_chunks
                if frame is not None:
                    encoded_chunks += 1
                return []

        class _FakeContainer:
            def mux(self, _packets):
                pass

        def cancel_after_one_second():
            if encoded_chunks >= 1:
                raise InterruptProcessingException("cancel audio mux")

        with self.assertRaises(InterruptProcessingException):
            continuous_decode._mux_audio_chunked(
                _FakeContainer(), _FakeStream(), wave, 32000, check_cancel=cancel_after_one_second
            )
        self.assertEqual(encoded_chunks, 1)


class MediaAndSaveCancellationTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="h3c-cancel-test-")
        self.addCleanup(lambda: shutil.rmtree(self.folder, ignore_errors=True))

    def test_write_segment_video_cleans_up_partial_mp4_on_cancel(self):
        dst = os.path.join(self.folder, "seg_0001.mp4")
        frames = torch.zeros((40, 32, 32, 3), dtype=torch.float32)

        calls = 0

        def cancel_midway():
            nonlocal calls
            calls += 1
            if calls >= 3:  # entry + frame 0 + frame 16 -> cancel at frame 16
                raise InterruptProcessingException("cancel write_segment_video")

        with self.assertRaises(InterruptProcessingException):
            media.write_segment_video(dst, frames, 24, 16, check_cancel=cancel_midway)
        self.assertFalse(os.path.exists(dst), "partial segment MP4 must be deleted on cancel")

    def test_build_full_video_cleans_up_temp_on_cancel_copy_and_reencode(self):
        seg1 = os.path.join(self.folder, "seg1.mp4")
        seg2 = os.path.join(self.folder, "seg2.mp4")
        media.write_segment_video(seg1, torch.zeros((24, 32, 32, 3), dtype=torch.float32), 24, 16)
        media.write_segment_video(seg2, torch.zeros((24, 32, 32, 3), dtype=torch.float32), 24, 16)

        # 1. Packet-copy path
        out_copy = os.path.join(self.folder, "full_copy.mp4")
        tmp_copy = os.path.join(self.folder, "full_copy.tmp.mp4")
        calls = 0

        def cancel_copy():
            nonlocal calls
            calls += 1
            if calls >= 4:
                raise InterruptProcessingException("cancel packet copy")

        with self.assertRaises(InterruptProcessingException):
            media.build_full_video(out_copy, [seg1, seg2], None, 16, temporary=tmp_copy, check_cancel=cancel_copy)
        self.assertFalse(os.path.exists(tmp_copy))
        self.assertFalse(os.path.exists(out_copy))

        # 2. Re-encode path (force resize so copy=False)
        out_reenc = os.path.join(self.folder, "full_reenc.mp4")
        tmp_reenc = os.path.join(self.folder, "full_reenc.tmp.mp4")
        calls2 = 0

        def cancel_reenc():
            nonlocal calls2
            calls2 += 1
            if calls2 >= 4:
                raise InterruptProcessingException("cancel reencode")

        with self.assertRaises(InterruptProcessingException):
            media.build_full_video(
                out_reenc, [seg1, seg2], None, 16, size=(48, 48), temporary=tmp_reenc, check_cancel=cancel_reenc
            )
        self.assertFalse(os.path.exists(tmp_reenc))
        self.assertFalse(os.path.exists(out_reenc))

    def test_write_video_cleans_up_temp_and_segment_on_cancel(self):
        entry = {"index": 2, "stem": "seg_0002", "frames": 37, "context_frames": 5}
        images = torch.zeros((37, 32, 32, 3), dtype=torch.float32)
        notes = []

        # Cancel mid main video write
        calls = 0

        def cancel_main():
            nonlocal calls
            calls += 1
            if calls >= 3:
                raise InterruptProcessingException("cancel main video")

        with self.assertRaises(InterruptProcessingException):
            nodes._write_video(self.folder, entry, images, 24.0, 16, None, None, notes, check_cancel=cancel_main)
        self.assertEqual(os.listdir(self.folder), [])

        # Cancel during overlap sidecar write -> must remove both overlap_tmp and main segment .mp4
        seen_writes = 0
        orig_write = media.write_segment_video

        def spy_write(path, *args, **kwargs):
            nonlocal seen_writes
            seen_writes += 1
            if seen_writes == 2:
                raise InterruptProcessingException("cancel overlap")
            return orig_write(path, *args, **kwargs)

        with mock.patch.object(media, "write_segment_video", side_effect=spy_write):
            with self.assertRaises(InterruptProcessingException):
                nodes._write_video(
                    self.folder, entry, images, 24.0, 16, None, None, notes, check_cancel=lambda: None
                )
        self.assertEqual(os.listdir(self.folder), [])

    def test_export_continuous_latent_cancels_and_removes_tmp_mp4(self):
        seq_folder = os.path.join(self.folder, "seq_cont")
        os.makedirs(seq_folder, exist_ok=True)

        # Create 2 saved segments with latents
        manifest = {"version": 1, "segments": []}
        for idx in (1, 2):
            stem = f"segment_{idx:04d}"
            v_lat = torch.zeros((1, 24, 15, 2, 2), dtype=torch.float32)
            a_lat = torch.zeros((1, 32, 2, 40), dtype=torch.float32)
            entry = {
                "index": idx,
                "stem": stem,
                "frames": timing.frames_for_tokens(15),
                "context_frames": 0,
                "latent_width": 32,
                "latent_height": 32,
                "has_latents": True,
                "created": f"2026-12-26T00:00:0{idx}",
            }
            store.save_segment(seq_folder, entry, v_lat, a_lat, None)
            manifest["segments"].append(entry)
        store.write_manifest(seq_folder, manifest)

        fsm = _CountingTemporalFSM()
        vae = SimpleNamespace(first_stage_model=fsm, device=torch.device("cpu"), vae_dtype=torch.float32)

        def cancel_after_first_chunk():
            if fsm.decode_calls >= 1:
                raise InterruptProcessingException("cancel continuous export")

        with mock.patch.object(
            _MM, "throw_exception_if_processing_interrupted", side_effect=cancel_after_first_chunk
        ), mock.patch.object(continuous_decode, "sequences_root", return_value=self.folder):
            with self.assertRaises(InterruptProcessingException):
                continuous_decode.H3C_ExportContinuousLatent.execute(
                    "seq_cont", vae, 16, "H.264", "raw"
                )

        self.assertEqual(fsm.decode_calls, 1)
        leftover_mp4s = [f for f in os.listdir(seq_folder) if f.endswith(".mp4")]
        self.assertEqual(leftover_mp4s, [], f"unexpected leftover mp4 files: {leftover_mp4s}")

    def test_export_continuous_latent_cancels_in_frame_loop_and_closes_chunk_iter(self):
        seq_folder = os.path.join(self.folder, "seq_frame_cancel")
        os.makedirs(seq_folder, exist_ok=True)
        v_lat = torch.zeros((1, 24, 15, 2, 2), dtype=torch.float32)
        a_lat = torch.zeros((1, 32, 2, 40), dtype=torch.float32)
        entry = {
            "index": 1,
            "stem": "segment_0001",
            "frames": timing.frames_for_tokens(15),
            "context_frames": 0,
            "latent_width": 32,
            "latent_height": 32,
            "has_latents": True,
            "created": "2026-12-26T00:00:01",
        }
        store.save_segment(seq_folder, entry, v_lat, a_lat, None)
        store.write_manifest(seq_folder, {"version": 1, "segments": [entry]})

        closed = False

        def _fake_chunk_gen():
            nonlocal closed
            try:
                yield torch.zeros((40, 32, 32, 3), dtype=torch.float32)
                yield torch.zeros((40, 32, 32, 3), dtype=torch.float32)
            finally:
                closed = True

        calls = 0

        def cancel_in_frame_loop():
            nonlocal calls
            calls += 1
            if calls >= 6:  # entry + scene + entry_load + chunk + img_idx 0 + img_idx 16
                raise InterruptProcessingException("cancel frame loop")

        vae = SimpleNamespace()
        with mock.patch.object(
            continuous_decode,
            "iter_video_vae_chunks",
            return_value=("temporal_stream", _fake_chunk_gen()),
        ):
            with self.assertRaises(InterruptProcessingException):
                continuous_decode.export_continuous_latent(
                    seq_folder, "seq_frame_cancel", vae, check_cancel=cancel_in_frame_loop
                )

        self.assertTrue(closed, "chunk_iter must be closed when frame loop is cancelled")
        leftover_mp4s = [f for f in os.listdir(seq_folder) if f.endswith(".mp4")]
        self.assertEqual(leftover_mp4s, [], f"unexpected leftover mp4 files: {leftover_mp4s}")

    def test_foreground_save_segment_cancels_and_background_rebuild_is_isolated(self):
        seq_folder = os.path.join(self.folder, "seq_bg")
        os.makedirs(seq_folder, exist_ok=True)
        seg1 = os.path.join(seq_folder, "segment_0001.mp4")
        media.write_segment_video(seg1, torch.zeros((22, 32, 32, 3), dtype=torch.float32), 24, 16)
        manifest = {
            "version": 1,
            "segments": [
                {
                    "index": 1,
                    "stem": "segment_0001",
                    "frames": 22,
                    "context_frames": 0,
                    "latent_width": 32,
                    "latent_height": 32,
                    "video": {
                        "file": "segment_0001.mp4",
                        "fps": 24.0,
                        "width": 32,
                        "height": 32,
                        "frames": 22,
                        "color_space": "sRGB",
                        "codec": "H.264",
                    },
                    "audio_sample_rate": None,
                    "created": "2026-12-26T00:00:01",
                }
            ],
        }
        store.write_manifest(seq_folder, manifest)

        # 1. Background rebuild_full_video completes normally even when ComfyUI's global interrupt is active
        with mock.patch.object(
            _MM,
            "throw_exception_if_processing_interrupted",
            side_effect=InterruptProcessingException("global prompt cancelled"),
        ):
            note = nodes.rebuild_full_video(seq_folder, "seq_bg", manifest, 16, background=True)
            self.assertEqual(note, nodes.BUILDING)
            nodes.wait_full_video(seq_folder, timeout=30)

        state = nodes.full_video_state(seq_folder)
        self.assertFalse(state["building"])
        self.assertIsNone(state["error"], f"background build failed under global interrupt: {state}")
        saved = store.load_manifest(seq_folder)
        self.assertIn("full_video", saved)
        self.assertTrue(os.path.isfile(os.path.join(seq_folder, saved["full_video"]["file"])))

        # 2. Foreground rebuild_full_video with check_interrupted raises InterruptProcessingException
        with mock.patch.object(
            _MM,
            "throw_exception_if_processing_interrupted",
            side_effect=InterruptProcessingException("foreground cancelled"),
        ):
            with self.assertRaises(InterruptProcessingException):
                nodes.rebuild_full_video(
                    seq_folder, "seq_bg", manifest, 16, background=False, check_cancel=interrupt.check_interrupted
                )

        # 3. Foreground H3C_SaveSegment.execute propagates InterruptProcessingException and leaves no partial MP4
        fg_folder = os.path.join(self.folder, "seq_fg")
        os.makedirs(fg_folder, exist_ok=True)
        seq = SimpleNamespace(name="seq_fg", folder=fg_folder, index=1, base=None)
        seg = SimpleNamespace(
            sequence=seq,
            frames=22,
            latent_size=(2, 2),
            protection_receipt=None,
            carried_video=None,
            carried_audio=None,
            ending_video=None,
            ending_audio=None,
            context_frames=0,
            carried_ticks=0,
            carried_audio_start=0,
            description="",
            timeline=None,
            timeline_complete=False,
            box_order=None,
            regeneration=None,
            restack=None,
            preserve_following=False,
        )
        import comfy.nested_tensor

        v_lat = torch.zeros((1, 24, 7, 2, 2), dtype=torch.float32)
        a_lat = torch.zeros((1, 32, 2, 37), dtype=torch.float32)
        latent = {"samples": comfy.nested_tensor.NestedTensor([v_lat, a_lat])}
        imgs = torch.zeros((22, 32, 32, 3), dtype=torch.float32)

        with mock.patch.object(
            _MM,
            "throw_exception_if_processing_interrupted",
            side_effect=InterruptProcessingException("save segment cancelled"),
        ):
            with self.assertRaises(InterruptProcessingException):
                nodes.H3C_SaveSegment.execute(seg, latent, 24.0, True, 16, images=imgs)

        leftover = [f for f in os.listdir(fg_folder) if f.endswith(".mp4")]
        self.assertEqual(leftover, [], f"unexpected partial mp4 after cancelled save: {leftover}")


if __name__ == "__main__":
    unittest.main()
