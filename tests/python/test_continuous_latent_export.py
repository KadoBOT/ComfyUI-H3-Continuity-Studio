import json
import math
import os
import tempfile
import unittest
from unittest import mock

import av
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()
from h3_continuity import store, timing


class _MockPatcher:
    """Minimal ModelPatcher stub (real ComfyUI ModelPatcher does not define get_free_memory)."""

    pass


class _MockTemporalVideoFSM:
    """Minimal exact replica of MiniMaxH3VideoVAE's temporal decoder math for O(1) streaming parity tests."""

    def __init__(self):
        self.noncausal = False
        self.tokens_chunk_size = 5
        self.token_overlap = 2
        self.token_drop = 0
        self.vae_ratio_t = 4
        self.clip_length = 17
        self.frame_pre_padding = 3
        self.frame_overlap = 5
        self.still_frame = None
        self.latents_mean = torch.linspace(-0.2, 0.2, 24, dtype=torch.float32)
        self.latents_std = torch.linspace(0.8, 1.2, 24, dtype=torch.float32)

    def _decode_temporal_chunks(self, z_len):
        pseudo_total = z_len + self.token_drop
        pad_tokens = (-pseudo_total) % self.tokens_chunk_size
        pseudo_total += pad_tokens
        num_chunks = pseudo_total // self.tokens_chunk_size - int(self.token_drop > 0)
        if num_chunks < 1:
            pad_tokens += self.tokens_chunk_size
            num_chunks += 1
        return pad_tokens, num_chunks

    def decode_output_shape(self, shape):
        b, _, z_len, h, w = shape
        if z_len == 1:
            return (b, 3, 1, h * 16, w * 16)
        return (b, 3, timing.frames_for_tokens(z_len), h * 16, w * 16)

    def _adaptive_decode(self, clip_z, frame_slice=None):
        # Deterministic pixel synthesis [B, 3, T*4, H*16, W*16] in [-1, 1] depending on chunk local positions
        b, _, t, h, w = clip_z.shape
        rgb = clip_z[:, :3].float().tanh()  # [B, 3, t, h, w]
        up_t = rgb.repeat_interleave(self.vae_ratio_t, dim=2)
        ramp = torch.linspace(-0.08, 0.08, t * self.vae_ratio_t, dtype=torch.float32).view(1, 1, -1, 1, 1)
        out = (up_t + ramp).clamp(-1.0, 1.0)
        out = out.repeat_interleave(16, dim=3).repeat_interleave(16, dim=4)
        if frame_slice is not None:
            out = out[:, :, frame_slice]
        return out

    @staticmethod
    def blend(a, b, overlap, dim=-3):
        overlap = min(overlap, a.shape[dim], b.shape[dim])
        if overlap <= 0:
            return b
        w = torch.linspace(0.0, 1.0, overlap, device=b.device, dtype=b.dtype)
        shape = [1] * b.ndim
        shape[dim] = overlap
        w = w.view(*shape)
        blended = a[:, :, -overlap:] * (1.0 - w) + b[:, :, :overlap] * w
        return torch.cat([blended, b[:, :, overlap:]], dim=dim)

    @staticmethod
    def _finalize_pixels(x):
        return ((x.float() + 1.0) * 0.5).clamp(0.0, 1.0)

    def decode_temporal(self, z):
        latents_mean = self.latents_mean.view(1, -1, 1, 1, 1).to(z)
        latents_std = self.latents_std.view(1, -1, 1, 1, 1).to(z)
        z = z * latents_std + latents_mean
        chunk_dec = self.tokens_chunk_size * self.vae_ratio_t
        split_count = int(self.token_drop > 0) + 1
        out = torch.empty(self.decode_output_shape(z.shape), dtype=torch.float32)
        pad_tokens, num_chunks = self._decode_temporal_chunks(z.shape[2])
        if pad_tokens > 0:
            z = torch.cat([z, z[:, :, -1:].repeat(1, 1, pad_tokens, 1, 1)], dim=2)
        dec_overlap = None
        write_pos = 0

        def write_part(part):
            nonlocal write_pos
            if part.shape[2] <= 0:
                return
            part = self._finalize_pixels(part)
            n = min(part.shape[2], max(0, out.shape[2] - write_pos))
            if n > 0:
                out[:, :, write_pos : write_pos + n].copy_(part[:, :, :n])
                write_pos += n

        for i in range(num_chunks):
            t0 = i * self.tokens_chunk_size
            t1 = t0 + self.tokens_chunk_size + self.token_overlap
            clip_dec = self._adaptive_decode(z[:, :, t0:t1])
            for j in range(split_count):
                f0 = j * chunk_dec
                f1 = min(f0 + chunk_dec, clip_dec.shape[2])
                chunk = clip_dec[:, :, f0:f1][:, :, self.frame_pre_padding :]
                if j == 0:
                    if dec_overlap is not None:
                        chunk = self.blend(dec_overlap, chunk, self.frame_overlap, dim=-3)
                        dec_overlap = None
                    write_part(chunk)
                else:
                    dec_overlap = chunk.contiguous()
            if i == num_chunks - 1 and dec_overlap is not None:
                write_part(dec_overlap)
                dec_overlap = None
        return out


class _MockTemporalVAE:
    def __init__(self):
        self.first_stage_model = _MockTemporalVideoFSM()
        self.device = torch.device("cpu")
        self.vae_dtype = torch.float32
        self.patcher = _MockPatcher()
        self.disable_offload = False
        self.prepare_calls = []

    def memory_used_decode(self, shape, dtype):
        return int(shape[2] * 1024 * 1024)

    def prepare_decode(self, shape, memory_required=None):
        self.prepare_calls.append((tuple(shape), memory_required))
        return 1

    def decode(self, z):
        return self.first_stage_model.decode_temporal(z).movedim(1, -1)


class _MockNonCausalDecoder:
    def __init__(self):
        self.block = 5
        self.frames_to_trim = 3
        self.calls = []

    def iter_decode(self, z):
        self.calls.append(int(z.shape[2]))
        b, _, t, h, w = z.shape
        f0 = 0
        for t0 in range(0, t, self.block):
            sub = z[:, :3, t0 : min(t, t0 + self.block)].float().tanh()
            up = sub.repeat_interleave(4, dim=2)[:, :, self.frames_to_trim :]
            up = up.repeat_interleave(16, dim=3).repeat_interleave(16, dim=4)
            yield f0, up
            f0 += up.shape[2]


class _MockNonCausalFSM:
    def __init__(self):
        self.noncausal = True
        self.decoder = _MockNonCausalDecoder()
        self.latents_mean = torch.zeros(24, dtype=torch.float32)
        self.latents_std = torch.ones(24, dtype=torch.float32)

    def post_quant_conv(self, z):
        return z

    @staticmethod
    def _finalize_pixels(x):
        return ((x.float() + 1.0) * 0.5).clamp(0.0, 1.0)

    def decode_output_shape(self, shape):
        b, _, t, h, w = shape
        if t == 1:
            return (b, 3, 1, h * 16, w * 16)
        return (b, 3, timing.frames_for_tokens(t), h * 16, w * 16)


class _MockNonCausalVAE:
    def __init__(self, *, bytes_per_token=10 * 1024**2):
        self.first_stage_model = _MockNonCausalFSM()
        self.device = torch.device("cpu")
        self.vae_dtype = torch.float32
        self.patcher = _MockPatcher()
        self.disable_offload = False
        self.bytes_per_token = bytes_per_token
        self.prepare_calls = []

    def memory_used_decode(self, shape, dtype):
        return int(shape[2] * self.bytes_per_token)

    def prepare_decode(self, shape, memory_required=None):
        self.prepare_calls.append((tuple(shape), memory_required))
        return 1


class _GenericStubVAE:
    """Plain VAE exposing only .decode() -> [B, F, H, W, 3] for Path C fallback."""

    def __init__(self):
        self.calls = []

    def decode(self, z):
        self.calls.append(int(z.shape[2]))
        b, _, t, h, w = z.shape
        frames = timing.frames_for_tokens(t)
        rgb = z[:, :3, 0:1].float().sigmoid().repeat(1, 1, frames, 1, 1)
        rgb = rgb.repeat_interleave(16, dim=3).repeat_interleave(16, dim=4)
        return rgb.movedim(1, -1)


class _StubAudioVAE:
    audio_sample_rate = 32000
    upscale_ratio = 800

    def decode(self, z):
        b, _, s, t = z.shape
        amp = z[:, 0, :2, :].float().clamp(-0.9, 0.9)
        phase = torch.sin(torch.linspace(0.0, 4.0 * math.pi, 800)).view(1, 1, 1, 800)
        wave = (amp.unsqueeze(-1) * phase).reshape(b, 2, t * 800)
        return wave.movedim(1, -1)


class ContinuousLatentExportTest(unittest.TestCase):
    def test_partition_scenes_cuts_lineage_resolution_midchain_and_tail_drop(self):
        from h3_continuity import continuous_decode

        entries = [
            {"index": 1, "stem": "seg_0001", "frames": 73, "context_frames": 0, "latent_width": 64, "latent_height": 48, "created": "2026-12-21T10:00:01"},
            {"index": 2, "stem": "seg_0002", "frames": 73, "context_frames": 22, "latent_width": 64, "latent_height": 48, "carried_from": "2026-12-21T10:00:01", "created": "2026-12-21T10:00:02"},
            # Cut (context_frames=0)
            {"index": 3, "stem": "seg_0003", "frames": 56, "context_frames": 0, "latent_width": 80, "latent_height": 48, "created": "2026-12-21T10:00:03"},
            # Lineage mismatch despite context_frames=22 -> new scene with leading_skip_frames=22
            {"index": 4, "stem": "seg_0004", "frames": 73, "context_frames": 22, "played": 40, "latent_width": 80, "latent_height": 48, "carried_from": "2026-12-21T09:00:00", "created": "2026-12-21T10:00:04"},
        ]
        scenes = continuous_decode.partition_scenes(entries)
        self.assertEqual(len(scenes), 3)
        self.assertEqual([e["index"] for e in scenes[0].entries], [1, 2])
        self.assertEqual(scenes[0].leading_skip_frames, 0)
        self.assertEqual(scenes[0].played_frames, 73 + 51)

        self.assertEqual([e["index"] for e in scenes[1].entries], [3])
        self.assertEqual(scenes[1].leading_skip_frames, 0)
        self.assertEqual(scenes[1].played_frames, 56)

        self.assertEqual([e["index"] for e in scenes[2].entries], [4])
        self.assertEqual(scenes[2].leading_skip_frames, 22)
        self.assertEqual(scenes[2].played_frames, 40)

        # Mid-chain slice starting at index 2 (which carries 22 context frames) -> leading_skip_frames=22
        mid = continuous_decode.partition_scenes(entries[1:2])
        self.assertEqual(len(mid), 1)
        self.assertEqual(mid[0].leading_skip_frames, 22)
        self.assertEqual(mid[0].played_frames, 51)

        # Mid-scene dropped trailing frames before a continuing clip -> starts a new SceneRun with split_reason
        trimmed_drop = [
            {"index": 1, "stem": "seg_0001", "frames": 73, "context_frames": 0, "played": 60, "latent_width": 64, "latent_height": 48},
            {"index": 2, "stem": "seg_0002", "frames": 73, "context_frames": 22, "latent_width": 64, "latent_height": 48},
        ]
        split_scenes = continuous_decode.partition_scenes(trimmed_drop)
        self.assertEqual(len(split_scenes), 2)
        self.assertEqual([e["index"] for e in split_scenes[0].entries], [1])
        self.assertEqual(split_scenes[0].leading_skip_frames, 0)
        self.assertEqual(split_scenes[0].played_frames, 60)
        self.assertIsNone(split_scenes[0].split_reason)
        self.assertEqual([e["index"] for e in split_scenes[1].entries], [2])
        self.assertEqual(split_scenes[1].leading_skip_frames, 22)
        self.assertEqual(split_scenes[1].played_frames, 51)
        self.assertIsNotNone(split_scenes[1].split_reason)
        self.assertIn("60 played of 73 new", split_scenes[1].split_reason)

        # Imported latent-less clip -> ValueError
        bad_imp = [{"index": 1, "stem": "seg_0001", "frames": 73, "context_frames": 0, "has_latents": False}]
        with self.assertRaises(ValueError):
            continuous_decode.partition_scenes(bad_imp)

    def test_iter_video_vae_chunks_path_a_matches_decode_temporal_in_bounded_chunks(self):
        from h3_continuity import continuous_decode

        vae = _MockTemporalVAE()
        gen = torch.Generator().manual_seed(42)
        for tokens in (12, 37, 62):
            z = torch.randn((1, 24, tokens, 3, 4), generator=gen)
            expected = vae.first_stage_model.decode_temporal(z)[0].permute(1, 2, 3, 0)  # [F, H, W, 3]
            mode, gen_chunks = continuous_decode.iter_video_vae_chunks(vae, z)
            self.assertEqual(mode, "temporal_stream")
            chunks = list(gen_chunks)
            self.assertGreaterEqual(len(chunks), 2)
            self.assertLessEqual(max(c.shape[0] for c in chunks), 17)
            actual = torch.cat(chunks, dim=0)
            self.assertEqual(actual.shape, expected.shape)
            self.assertLess(float((actual - expected).abs().max()), 1e-6)

    def test_iter_video_vae_chunks_path_b_noncausal_stream_and_vram_windowed_fallback(self):
        from h3_continuity import continuous_decode

        gen = torch.Generator().manual_seed(55)
        z = torch.randn((1, 24, 52, 3, 4), generator=gen)  # 5*10 + 2 = 52 tokens -> 175 frames

        # Normal VRAM -> direct noncausal_stream
        vae_big = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        with mock.patch.object(
            continuous_decode.comfy.model_management,
            "get_free_memory",
            return_value=16 * 1024**3,
            create=True,
        ) as mock_free:
            mode, chunks_iter = continuous_decode.iter_video_vae_chunks(vae_big, z)
        mock_free.assert_called_once_with(vae_big.device)
        self.assertEqual(mode, "noncausal_stream")
        # Non-mutating before iteration (no 5-token probe)
        self.assertEqual(vae_big.prepare_calls, [])
        chunks = list(chunks_iter)
        self.assertLessEqual(max(c.shape[0] for c in chunks), 17)
        full_out = torch.cat(chunks, dim=0)
        self.assertEqual(full_out.shape[0], timing.frames_for_tokens(52))
        self.assertEqual(len(vae_big.prepare_calls), 1)
        self.assertEqual(vae_big.prepare_calls[0], ((1, 24, 52, 3, 4), 52 * 10 * 1024**2))

        # Tight VRAM (free = 400 MB, 10 MB/token -> 52 tokens = 520 MB > 0.85*400 = 340 MB -> super-window ~25 tokens)
        vae_tight = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        with mock.patch.object(
            continuous_decode.comfy.model_management,
            "get_free_memory",
            return_value=400 * 1024**2,
            create=True,
        ) as mock_free_tight:
            mode_w, chunks_w_iter = continuous_decode.iter_video_vae_chunks(vae_tight, z)
        mock_free_tight.assert_called_once_with(vae_tight.device)
        self.assertEqual(mode_w, "noncausal_windowed")
        self.assertEqual(vae_tight.prepare_calls, [])
        chunks_w = list(chunks_w_iter)
        win_out = torch.cat(chunks_w, dim=0)
        self.assertEqual(win_out.shape[0], timing.frames_for_tokens(52))
        self.assertGreaterEqual(len(vae_tight.prepare_calls), 2)
        self.assertEqual(vae_tight.prepare_calls[0][0][2], 25)
        # Never requested the oversized 52-token full scene in prepare_decode or iter_decode
        self.assertTrue(all(c[0][2] < 52 for c in vae_tight.prepare_calls))
        self.assertTrue(all(t < 52 for t in vae_tight.first_stage_model.decoder.calls))
        # Deterministic identity matches full_out identically in this block-local mock!
        self.assertLess(float((win_out - full_out).abs().max()), 1e-5)

        # Fallback to 16 GiB when comfy.model_management.get_free_memory raises or returns non-positive values
        fallback_bytes = 16 * 1024**3
        with mock.patch.object(
            continuous_decode.comfy.model_management,
            "get_free_memory",
            side_effect=RuntimeError("no cuda device"),
            create=True,
        ):
            self.assertEqual(continuous_decode._get_free_vram_bytes(torch.device("cpu")), fallback_bytes)
            self.assertEqual(continuous_decode._get_free_vram_bytes(None), fallback_bytes)
            vae_err = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
            mode_err, chunks_err_iter = continuous_decode.iter_video_vae_chunks(vae_err, z)
            self.assertEqual(mode_err, "noncausal_stream")
            self.assertEqual(torch.cat(list(chunks_err_iter), dim=0).shape[0], timing.frames_for_tokens(52))
            # Estimate exceeding 0.85 * 16 GiB still triggers windowed mode under fallback
            vae_huge = _MockNonCausalVAE(bytes_per_token=300 * 1024**2)
            mode_huge, _ = continuous_decode.iter_video_vae_chunks(vae_huge, z)
            self.assertEqual(mode_huge, "noncausal_windowed")

        for bad_value in (0, -1, None, True, float("nan"), float("inf")):
            with mock.patch.object(
                continuous_decode.comfy.model_management,
                "get_free_memory",
                return_value=bad_value,
                create=True,
            ):
                self.assertEqual(continuous_decode._get_free_vram_bytes(torch.device("cpu")), fallback_bytes)
        with mock.patch.object(
            continuous_decode.comfy.model_management,
            "get_free_memory",
            return_value=0,
            create=True,
        ):
            vae_zero = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
            mode_zero, _ = continuous_decode.iter_video_vae_chunks(vae_zero, z)
            self.assertEqual(mode_zero, "noncausal_stream")

    def test_reclaimable_vram_budget_selects_noncausal_stream_and_sizes_windowed(self):
        from h3_continuity import continuous_decode, vram_fit

        gen = torch.Generator().manual_seed(61)
        z = torch.randn((1, 24, 52, 3, 4), generator=gen)  # 52 tokens = 520 MiB at 10 MiB/token

        # 1. Low raw free VRAM (200 MiB) but 12 GiB reclaimable via effective_free_vram -> noncausal_stream
        vae_reclaim = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        with (
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "get_free_memory",
                return_value=200 * 1024**2,
                create=True,
            ),
            mock.patch.object(
                vram_fit,
                "effective_free_vram",
                return_value=(12 * 1024**3, 16 * 1024**3),
            ) as mock_eff,
        ):
            mode, chunks_iter = continuous_decode.iter_video_vae_chunks(vae_reclaim, z)
        mock_eff.assert_called_once_with(vae_reclaim.device)
        self.assertEqual(mode, "noncausal_stream")
        self.assertEqual(vae_reclaim.prepare_calls, [])
        out = torch.cat(list(chunks_iter), dim=0)
        self.assertEqual(out.shape[0], timing.frames_for_tokens(52))
        self.assertEqual(vae_reclaim.prepare_calls, [((1, 24, 52, 3, 4), 52 * 10 * 1024**2)])

        # 2. Oversized scene exceeding 85% of effective_free_vram (400 MiB) -> noncausal_windowed sized to 70% (280 MiB -> 25 tokens)
        vae_over = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        with mock.patch.object(
            vram_fit,
            "effective_free_vram",
            return_value=(400 * 1024**2, 16 * 1024**3),
        ):
            mode_w, chunks_w_iter = continuous_decode.iter_video_vae_chunks(vae_over, z)
        self.assertEqual(mode_w, "noncausal_windowed")
        self.assertEqual(vae_over.prepare_calls, [])
        out_w = torch.cat(list(chunks_w_iter), dim=0)
        self.assertEqual(out_w.shape[0], timing.frames_for_tokens(52))
        self.assertEqual(vae_over.prepare_calls[0][0][2], 25)
        self.assertTrue(all(c[0][2] < 52 for c in vae_over.prepare_calls))

        # 3. Non-positive/non-finite/error effective_free_vram falls back to raw get_free_memory then 16 GiB
        for bad_eff in (None, (0, 16 * 1024**3), (-1, 16 * 1024**3), (float("nan"), 16 * 1024**3), (float("inf"), 16 * 1024**3)):
            with (
                mock.patch.object(vram_fit, "effective_free_vram", return_value=bad_eff),
                mock.patch.object(
                    continuous_decode.comfy.model_management,
                    "get_free_memory",
                    return_value=777 * 1024**2,
                    create=True,
                ),
            ):
                self.assertEqual(continuous_decode._get_free_vram_bytes(torch.device("cpu")), 777 * 1024**2)

        with (
            mock.patch.object(vram_fit, "effective_free_vram", side_effect=RuntimeError("telemetry boom")),
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "get_free_memory",
                return_value=888 * 1024**2,
                create=True,
            ),
        ):
            self.assertEqual(continuous_decode._get_free_vram_bytes(torch.device("cpu")), 888 * 1024**2)

    def test_reclaimable_vram_excludes_resident_vae_patcher_memory(self):
        from h3_continuity import continuous_decode, vram_fit

        class _LoadedModelEntry:
            def __init__(self, patcher, loaded_bytes, device):
                self.model = patcher
                self._loaded_bytes = loaded_bytes
                self.device = device

            def model_loaded_memory(self):
                return self._loaded_bytes

        gen = torch.Generator().manual_seed(62)
        z = torch.randn((1, 24, 52, 3, 4), generator=gen)  # 520 MiB at 10 MiB/token
        vae = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        other_patcher = _MockPatcher()
        loaded_models = [
            _LoadedModelEntry(other_patcher, 8 * 1024**3, vae.device),
            _LoadedModelEntry(vae.patcher, 300 * 1024**2, vae.device),
        ]

        # Effective free is 700 MiB (including 300 MiB resident VAE).
        # Without subtraction: 520 MiB < 0.85 * 700 MiB (595 MiB) -> would pick noncausal_stream.
        # With subtraction: 700 - 300 = 400 MiB headroom; 520 MiB >= 0.85 * 400 MiB (340 MiB) -> noncausal_windowed.
        with (
            mock.patch.object(vram_fit, "effective_free_vram", return_value=(700 * 1024**2, 16 * 1024**3)),
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "current_loaded_models",
                loaded_models,
                create=True,
            ),
        ):
            self.assertEqual(continuous_decode._get_free_vram_bytes(vae.device, vae=vae), 400 * 1024**2)
            mode, chunks_iter = continuous_decode.iter_video_vae_chunks(vae, z)
        self.assertEqual(mode, "noncausal_windowed")
        self.assertEqual(vae.prepare_calls, [])
        list(chunks_iter)
        self.assertEqual(vae.prepare_calls[0][0][2], 25)
        self.assertTrue(all(c[0][2] < 52 for c in vae.prepare_calls))

        # 2. Unloaded VAE (offloaded to CPU: model_size > 0, loaded_size == 0) must deduct model_size
        class _SizedPatcher:
            def __init__(self, *, model_bytes, loaded_bytes, load_device, dynamic=False):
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

        vae_unloaded = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        vae_unloaded.patcher = _SizedPatcher(
            model_bytes=300 * 1024**2,
            loaded_bytes=0,
            load_device=vae_unloaded.device,
        )
        with (
            mock.patch.object(vram_fit, "effective_free_vram", return_value=(700 * 1024**2, 16 * 1024**3)),
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "current_loaded_models",
                [],
                create=True,
            ),
        ):
            self.assertEqual(continuous_decode._get_free_vram_bytes(vae_unloaded.device, vae=vae_unloaded), 400 * 1024**2)
            mode_u, _ = continuous_decode.iter_video_vae_chunks(vae_unloaded, z)
        self.assertEqual(mode_u, "noncausal_windowed")

        # 3. Resident non-dynamic VAE with model_size == loaded_size subtracts weights once (not twice),
        #    and partially loaded non-dynamic VAE deducts loaded + (model_size - loaded) == model_size
        vae_partial = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        vae_partial.patcher = _SizedPatcher(
            model_bytes=300 * 1024**2,
            loaded_bytes=100 * 1024**2,
            load_device=vae_partial.device,
            dynamic=False,
        )
        with (
            mock.patch.object(vram_fit, "effective_free_vram", return_value=(700 * 1024**2, 16 * 1024**3)),
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "current_loaded_models",
                [_LoadedModelEntry(vae_partial.patcher, 100 * 1024**2, vae_partial.device)],
                create=True,
            ),
        ):
            self.assertEqual(continuous_decode._get_free_vram_bytes(vae_partial.device, vae=vae_partial), 400 * 1024**2)

        # 4. is_dynamic() == True without Aimdo: _comfy_reclaimable_bytes skips dynamic patchers, so
        #    already-loaded weights must NOT be subtracted a second time; only unloaded tail is deducted.
        vae_dyn_loaded = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        vae_dyn_loaded.patcher = _SizedPatcher(
            model_bytes=300 * 1024**2,
            loaded_bytes=300 * 1024**2,
            load_device=vae_dyn_loaded.device,
            dynamic=True,
        )
        vae_dyn_partial = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        vae_dyn_partial.patcher = _SizedPatcher(
            model_bytes=300 * 1024**2,
            loaded_bytes=200 * 1024**2,
            load_device=vae_dyn_partial.device,
            dynamic=True,
        )
        import comfy.memory_management as memory_management
        with (
            mock.patch.object(memory_management, "aimdo_enabled", False, create=True),
            mock.patch.object(vram_fit, "effective_free_vram", return_value=(700 * 1024**2, 16 * 1024**3)),
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "current_loaded_models",
                [_LoadedModelEntry(vae_dyn_loaded.patcher, 300 * 1024**2, vae_dyn_loaded.device)],
                create=True,
            ),
        ):
            self.assertEqual(continuous_decode._get_free_vram_bytes(vae_dyn_loaded.device, vae=vae_dyn_loaded), 700 * 1024**2)
            self.assertEqual(continuous_decode._get_free_vram_bytes(vae_dyn_partial.device, vae=vae_dyn_partial), 600 * 1024**2)

        # 5. is_dynamic() == True WITH Aimdo: VBAR bytes are included in effective_free_vram, so loaded_size is deducted
        with (
            mock.patch.object(memory_management, "aimdo_enabled", True, create=True),
            mock.patch.object(vram_fit, "effective_free_vram", return_value=(700 * 1024**2, 16 * 1024**3)),
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "current_loaded_models",
                [],
                create=True,
            ),
        ):
            self.assertEqual(continuous_decode._get_free_vram_bytes(vae_dyn_loaded.device, vae=vae_dyn_loaded), 400 * 1024**2)

        # 6. End-to-end device normalization with real vram_fit.effective_free_vram:
        #    unindexed torch.device("cuda") / "cuda" matches cuda:0 (not cuda:1), reverse matches,
        #    --cuda-device 1 (current_device() == 1) matches cuda:1 (not cuda:0), and device=None
        #    resolves to get_torch_device() on multi-GPU instead of matching all GPUs.
        vae_cuda = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        vae_cuda.device = torch.device("cuda")
        vae_cuda.patcher = _SizedPatcher(
            model_bytes=1 * 1024**3,
            loaded_bytes=1 * 1024**3,
            load_device=torch.device("cuda:0"),
            dynamic=False,
        )
        unet_cuda0 = _MockPatcher()
        unet_cuda1 = _MockPatcher()
        multi_gpu_loaded = [
            _LoadedModelEntry(unet_cuda0, 10 * 1024**3, torch.device("cuda:0")),
            _LoadedModelEntry(vae_cuda.patcher, 1 * 1024**3, torch.device("cuda:0")),
            _LoadedModelEntry(unet_cuda1, 4 * 1024**3, torch.device("cuda:1")),
            _LoadedModelEntry(vae_cuda.patcher, 1 * 1024**3, torch.device("cuda:1")),
        ]
        with (
            mock.patch.object(memory_management, "aimdo_enabled", False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "cpu_mode", return_value=False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "mps_mode", return_value=False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "get_torch_device", return_value=torch.device("cuda:0"), create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "get_total_memory", return_value=16 * 1024**3, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "get_free_memory", return_value=1 * 1024**3, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "current_loaded_models", multi_gpu_loaded, create=True),
        ):
            # 1 GiB raw + 10 GiB UNet + 1 GiB resident VAE on cuda:0 - 1 GiB VAE deduction = 11 GiB (not 1 byte!)
            self.assertEqual(continuous_decode._get_free_vram_bytes(torch.device("cuda"), vae=vae_cuda), 11 * 1024**3)
            self.assertEqual(continuous_decode._get_free_vram_bytes("cuda", vae=vae_cuda), 11 * 1024**3)
            # device=None resolves to cuda:0 via get_torch_device() and ignores cuda:1 entries
            self.assertEqual(continuous_decode._get_free_vram_bytes(None, vae=vae_cuda), 11 * 1024**3)

        # Reverse: device=cuda:0 with unindexed torch.device("cuda") entries in current_loaded_models
        with (
            mock.patch.object(memory_management, "aimdo_enabled", False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "cpu_mode", return_value=False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "mps_mode", return_value=False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "get_total_memory", return_value=16 * 1024**3, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "get_free_memory", return_value=1 * 1024**3, create=True),
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "current_loaded_models",
                [
                    _LoadedModelEntry(unet_cuda0, 10 * 1024**3, torch.device("cuda")),
                    _LoadedModelEntry(vae_cuda.patcher, 1 * 1024**3, torch.device("cuda")),
                ],
                create=True,
            ),
        ):
            self.assertEqual(continuous_decode._get_free_vram_bytes(torch.device("cuda:0"), vae=vae_cuda), 11 * 1024**3)

        # --cuda-device 1 (torch.cuda.current_device() == 1): unindexed "cuda" resolves to cuda:1 (not cuda:0)
        vae_cuda1 = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        vae_cuda1.device = torch.device("cuda")
        vae_cuda1.patcher = _SizedPatcher(
            model_bytes=1 * 1024**3,
            loaded_bytes=1 * 1024**3,
            load_device=torch.device("cuda:1"),
            dynamic=False,
        )
        with (
            mock.patch.object(torch.cuda, "is_available", return_value=True),
            mock.patch.object(torch.cuda, "current_device", return_value=1),
            mock.patch.object(memory_management, "aimdo_enabled", False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "cpu_mode", return_value=False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "mps_mode", return_value=False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "get_total_memory", return_value=16 * 1024**3, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "get_free_memory", return_value=1 * 1024**3, create=True),
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "current_loaded_models",
                [
                    _LoadedModelEntry(unet_cuda0, 10 * 1024**3, torch.device("cuda:0")),
                    _LoadedModelEntry(unet_cuda1, 4 * 1024**3, torch.device("cuda:1")),
                    _LoadedModelEntry(vae_cuda1.patcher, 1 * 1024**3, torch.device("cuda:1")),
                ],
                create=True,
            ),
        ):
            # 1 GiB raw + 4 GiB UNet + 1 GiB VAE on cuda:1 - 1 GiB VAE deduction = 5 GiB
            self.assertEqual(continuous_decode._get_free_vram_bytes(torch.device("cuda"), vae=vae_cuda1), 5 * 1024**3)

        # 6b. Untracked resident non-dynamic patcher (not in current_loaded_models): deduction == 0
        vae_untracked = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        vae_untracked.patcher = _SizedPatcher(
            model_bytes=1 * 1024**3,
            loaded_bytes=1 * 1024**3,
            load_device=torch.device("cuda:0"),
            dynamic=False,
        )
        with (
            mock.patch.object(memory_management, "aimdo_enabled", False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "cpu_mode", return_value=False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "mps_mode", return_value=False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "get_total_memory", return_value=16 * 1024**3, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "get_free_memory", return_value=1 * 1024**3, create=True),
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "current_loaded_models",
                [_LoadedModelEntry(unet_cuda0, 10 * 1024**3, torch.device("cuda:0"))],
                create=True,
            ),
        ):
            self.assertEqual(continuous_decode._vae_vram_deduction_bytes(vae_untracked, torch.device("cuda:0")), 0)
            self.assertEqual(continuous_decode._get_free_vram_bytes(torch.device("cuda:0"), vae=vae_untracked), 11 * 1024**3)

        # 7. End-to-end with real vram_fit.effective_free_vram:
        #    raw 1 GiB + UNet 10 GiB + VAE 1 GiB (resident non-dynamic) -> 11 GiB net headroom
        #    raw 1 GiB + UNet 10 GiB + VAE 1 GiB (offloaded to CPU) -> 10 GiB net headroom
        #    raw 1 GiB + UNet 10 GiB + VAE 1 GiB (resident is_dynamic without Aimdo) -> 11 GiB net headroom
        cuda_dev = torch.device("cuda:0")
        e2e_vae_res = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        e2e_vae_res.patcher = _SizedPatcher(
            model_bytes=1 * 1024**3,
            loaded_bytes=1 * 1024**3,
            load_device=cuda_dev,
            dynamic=False,
        )
        e2e_vae_offloaded = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        e2e_vae_offloaded.patcher = _SizedPatcher(
            model_bytes=1 * 1024**3,
            loaded_bytes=0,
            load_device=cuda_dev,
            dynamic=False,
        )
        e2e_vae_dyn = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        e2e_vae_dyn.patcher = _SizedPatcher(
            model_bytes=1 * 1024**3,
            loaded_bytes=1 * 1024**3,
            load_device=cuda_dev,
            dynamic=True,
        )
        e2e_loaded = [
            _LoadedModelEntry(_MockPatcher(), 10 * 1024**3, cuda_dev),
            _LoadedModelEntry(e2e_vae_res.patcher, 1 * 1024**3, cuda_dev),
            _LoadedModelEntry(e2e_vae_dyn.patcher, 1 * 1024**3, cuda_dev),
        ]
        with (
            mock.patch.object(memory_management, "aimdo_enabled", False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "cpu_mode", return_value=False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "mps_mode", return_value=False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "get_total_memory", return_value=16 * 1024**3, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "get_free_memory", return_value=1 * 1024**3, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "current_loaded_models", e2e_loaded, create=True),
        ):
            self.assertEqual(continuous_decode._get_free_vram_bytes(cuda_dev, vae=e2e_vae_res), 11 * 1024**3)
            self.assertEqual(continuous_decode._get_free_vram_bytes(cuda_dev, vae=e2e_vae_offloaded), 11 * 1024**3)
            self.assertEqual(continuous_decode._get_free_vram_bytes(cuda_dev, vae=e2e_vae_dyn), 12 * 1024**3)

        # Also check offloaded VAE when it is NOT in current_loaded_models (only UNet 10 GiB + raw 1 GiB -> 10 GiB net)
        with (
            mock.patch.object(memory_management, "aimdo_enabled", False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "cpu_mode", return_value=False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "mps_mode", return_value=False, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "get_total_memory", return_value=16 * 1024**3, create=True),
            mock.patch.object(continuous_decode.comfy.model_management, "get_free_memory", return_value=1 * 1024**3, create=True),
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "current_loaded_models",
                [_LoadedModelEntry(_MockPatcher(), 10 * 1024**3, cuda_dev)],
                create=True,
            ),
        ):
            self.assertEqual(continuous_decode._get_free_vram_bytes(cuda_dev, vae=e2e_vae_offloaded), 10 * 1024**3)

    def test_noncausal_without_memory_used_decode_handles_clamped_free_vram_without_attribute_error(self):
        from h3_continuity import continuous_decode, vram_fit

        class _NoMemEstNonCausalVAE:
            def __init__(self):
                self.first_stage_model = _MockNonCausalFSM()
                self.device = torch.device("cpu")
                self.vae_dtype = torch.float32
                self.patcher = _MockPatcher()
                self.prepare_calls = []

            def prepare_decode(self, shape, memory_required=None):
                self.prepare_calls.append((tuple(shape), memory_required))

        gen = torch.Generator().manual_seed(64)
        z = torch.randn((1, 24, 52, 3, 4), generator=gen)  # 52 > 4 * 5
        vae = _NoMemEstNonCausalVAE()
        # Simulate clamped free_vram == 1 (int(0.85 * 1) == 0)
        with mock.patch.object(vram_fit, "effective_free_vram", return_value=(1, 16 * 1024**3)):
            mode, chunks_iter = continuous_decode.iter_video_vae_chunks(vae, z)
        self.assertEqual(mode, "noncausal_stream")
        self.assertEqual(vae.prepare_calls, [])
        out = torch.cat(list(chunks_iter), dim=0)
        self.assertEqual(out.shape[0], timing.frames_for_tokens(52))
        self.assertEqual(vae.prepare_calls, [((1, 24, 52, 3, 4), None)])

    def test_streaming_paths_fall_back_to_load_models_gpu_without_prepare_decode(self):
        from h3_continuity import continuous_decode

        class _NoPrepareTemporalVAE:
            def __init__(self):
                self.first_stage_model = _MockTemporalVideoFSM()
                self.device = torch.device("cpu")
                self.vae_dtype = torch.float32
                self.patcher = _MockPatcher()

            def memory_used_decode(self, shape, dtype):
                return int(shape[2] * 1024 * 1024)

        class _NoPrepareNonCausalVAE:
            def __init__(self, *, bytes_per_token=10 * 1024**2):
                self.first_stage_model = _MockNonCausalFSM()
                self.device = torch.device("cpu")
                self.vae_dtype = torch.float32
                self.patcher = _MockPatcher()
                self.bytes_per_token = bytes_per_token

            def memory_used_decode(self, shape, dtype):
                return int(shape[2] * self.bytes_per_token)

        gen = torch.Generator().manual_seed(63)

        # 1. Path A: temporal_stream
        vae_t = _NoPrepareTemporalVAE()
        z_t = torch.randn((1, 24, 12, 3, 4), generator=gen)
        with mock.patch.object(
            continuous_decode.comfy.model_management,
            "load_models_gpu",
            create=True,
        ) as mock_load_t:
            mode_t, iter_t = continuous_decode.iter_video_vae_chunks(vae_t, z_t)
            self.assertEqual(mode_t, "temporal_stream")
            mock_load_t.assert_not_called()
            out_t = torch.cat(list(iter_t), dim=0)
        self.assertEqual(out_t.shape[0], timing.frames_for_tokens(12))
        mock_load_t.assert_called_once_with([vae_t.patcher], memory_required=7 * 1024 * 1024)

        # 2. Path B1: noncausal_stream
        vae_nc = _NoPrepareNonCausalVAE(bytes_per_token=10 * 1024**2)
        z_nc = torch.randn((1, 24, 52, 3, 4), generator=gen)
        with (
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "get_free_memory",
                return_value=16 * 1024**3,
                create=True,
            ),
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "load_models_gpu",
                create=True,
            ) as mock_load_nc,
        ):
            mode_nc, iter_nc = continuous_decode.iter_video_vae_chunks(vae_nc, z_nc)
            self.assertEqual(mode_nc, "noncausal_stream")
            mock_load_nc.assert_not_called()
            out_nc = torch.cat(list(iter_nc), dim=0)
        self.assertEqual(out_nc.shape[0], timing.frames_for_tokens(52))
        mock_load_nc.assert_called_once_with([vae_nc.patcher], memory_required=52 * 10 * 1024**2)

        # 3. Path B2: noncausal_windowed
        vae_w = _NoPrepareNonCausalVAE(bytes_per_token=10 * 1024**2)
        with (
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "get_free_memory",
                return_value=400 * 1024**2,
                create=True,
            ),
            mock.patch.object(
                continuous_decode.comfy.model_management,
                "load_models_gpu",
                create=True,
            ) as mock_load_w,
        ):
            mode_w, iter_w = continuous_decode.iter_video_vae_chunks(vae_w, z_nc)
            self.assertEqual(mode_w, "noncausal_windowed")
            mock_load_w.assert_not_called()
            out_w = torch.cat(list(iter_w), dim=0)
        self.assertEqual(out_w.shape[0], timing.frames_for_tokens(52))
        self.assertGreaterEqual(mock_load_w.call_count, 2)
        for call in mock_load_w.call_args_list:
            self.assertEqual(call.args, ([vae_w.patcher],))
            self.assertLess(call.kwargs["memory_required"], 52 * 10 * 1024**2)
        self.assertEqual(mock_load_w.call_args_list[0].kwargs["memory_required"], 25 * 10 * 1024**2)

    def test_iter_video_vae_chunks_path_c_generic_vae_fallback(self):
        from h3_continuity import continuous_decode

        vae = _GenericStubVAE()
        z = torch.randn((1, 24, 37, 3, 4))  # 124 frames
        mode, chunks_iter = continuous_decode.iter_video_vae_chunks(vae, z)
        self.assertEqual(mode, "vae_chunked")
        out = torch.cat(list(chunks_iter), dim=0)
        self.assertEqual(out.shape[0], 124)
        self.assertGreaterEqual(len(vae.calls), 3)

    def test_export_continuous_latent_multi_scene_mp4_audio_modes_and_invariants(self):
        from h3_continuity import continuous_decode, export_seams

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "demo")
            os.makedirs(folder, exist_ok=True)
            gen = torch.Generator().manual_seed(77)

            # Scene 1: seg 1 (73f, ctx=0, 64x48) + seg 2 (73f, ctx=22, 64x48, diverging audio)
            v1 = torch.randn((1, 24, timing.tokens_for_frames(73), 3, 4), generator=gen)
            a1 = torch.full((1, 32, 2, timing.ticks_for_frames(73)), 0.15)
            v2 = torch.randn((1, 24, timing.tokens_for_frames(73), 3, 4), generator=gen)
            v2[:, :, : timing.tokens_for_frames(22)] = v1[:, :, -timing.tokens_for_frames(22) :]
            a2 = torch.full((1, 32, 2, timing.ticks_for_frames(73)), 0.75)  # diverges -> adaptive 4-tick crossfade!

            # Scene 2: seg 3 (56f, ctx=0, cut, different resolution 80x48)
            v3 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 5), generator=gen)
            a3 = torch.full((1, 32, 2, timing.ticks_for_frames(56)), 0.40)

            w1 = torch.full((2, timing.sample_at_frame(73, 32000)), 0.10)
            w2 = torch.full((2, timing.sample_at_frame(73, 32000)), 0.20)
            w3 = torch.full((2, timing.sample_at_frame(56, 32000)), 0.30)

            entries = [
                {
                    "index": 1, "stem": "seg_0001", "frames": 73, "context_frames": 0,
                    "carried_audio": False, "latent_width": 64, "latent_height": 48,
                    "audio_sample_rate": 32000, "created": "2026-12-21T10:00:01",
                    "video": {"file": "seg_0001.mp4", "fps": 48.0, "width": 64, "height": 48, "frames": 146, "color_space": "sRGB"},
                },
                {
                    "index": 2, "stem": "seg_0002", "frames": 73, "context_frames": 22,
                    "carried_audio": True, "carried_from": "2026-12-21T10:00:01",
                    "latent_width": 64, "latent_height": 48,
                    "audio_sample_rate": 32000, "created": "2026-12-21T10:00:02",
                },
                {
                    "index": 3, "stem": "seg_0003", "frames": 56, "context_frames": 0,
                    "carried_audio": False, "latent_width": 80, "latent_height": 48,
                    "audio_sample_rate": 32000, "created": "2026-12-21T10:00:03",
                },
            ]
            for e, v, a, w in zip(entries, (v1, v2, v3), (a1, a2, a3), (w1, w2, w3)):
                store.save_segment(folder, e, v, a, w)
            manifest = {"segments": entries, "bridges": [{"box": "b2", "stem": "br"}], "reference_audio": {"a": "x"}}
            store.write_manifest(folder, manifest)
            with open(os.path.join(folder, "manifest.json"), "r", encoding="utf-8") as mf:
                manifest_before = mf.read()

            vae = _MockTemporalVAE()
            audio_vae = _StubAudioVAE()

            # 1. Raw export with unsafe output_suffix sanitization
            with mock.patch.object(
                export_seams,
                "verify_and_save",
                wraps=export_seams.verify_and_save,
            ) as verify_spy:
                out_path, info = continuous_decode.export_continuous_latent(
                    folder, "demo", vae, audio_vae=audio_vae, audio_normalize="raw", output_suffix="../_my_cont"
                )
            self.assertTrue(os.path.isfile(out_path))
            self.assertEqual(os.path.dirname(os.path.abspath(out_path)), os.path.abspath(folder))
            self.assertIn("2 scenes", info)
            self.assertIn("crossfaded", info.lower())
            self.assertIn("post-processing", info.lower())
            self.assertIn("bridges", info.lower())
            verify_spy.assert_called_once()
            self.assertEqual(verify_spy.call_args.kwargs.get("export_kind"), "continuous_latent")
            self.assertEqual(verify_spy.call_args.kwargs.get("out_fps"), timing.FPS)
            checks_path = os.path.join(folder, "checks.json")
            self.assertTrue(os.path.isfile(checks_path))
            with open(checks_path, "r", encoding="utf-8") as cf:
                checks_doc = json.load(cf)
            export_meta = (checks_doc.get("exports") or {}).get("continuous_latent") or {}
            self.assertEqual(export_meta.get("export_kind"), "continuous_latent")
            self.assertEqual(export_meta.get("seam_count"), 2)

            with av.open(out_path) as c:
                v_frames = sum(1 for _ in c.decode(video=0))
                self.assertEqual(v_frames, 73 + 51 + 56)
                v_dur = float(c.streams.video[0].duration * c.streams.video[0].time_base)
                a_dur = float(c.streams.audio[0].duration * c.streams.audio[0].time_base)
                self.assertLess(abs(a_dur - v_dur), 0.05)

            # 2. film_std5 + loop_trim=True (drops 1 final frame -> 179)
            out_loop, info_loop = continuous_decode.export_continuous_latent(
                folder, "demo", vae, audio_vae=audio_vae, audio_normalize="film_std5",
                output_suffix="_loop", loop_trim=True,
            )
            with av.open(out_loop) as c:
                self.assertEqual(sum(1 for _ in c.decode(video=0)), 73 + 51 + 56 - 1)
            self.assertIn("film_std5", info_loop)

            # 3. audio_vae=None fallback reuses saved waveforms and skips film_std5 double normalization
            out_fb, info_fb = continuous_decode.export_continuous_latent(
                folder, "demo", vae, audio_vae=None, audio_normalize="film_std5", output_suffix="_fallback"
            )
            self.assertTrue(os.path.isfile(out_fb))
            self.assertIn("double normalization", info_fb.lower())
            with av.open(out_fb) as c:
                self.assertEqual(len(c.streams.audio), 1)

            # 4. manifest.json 100% untouched
            with open(os.path.join(folder, "manifest.json"), "r", encoding="utf-8") as mf:
                manifest_after = mf.read()
            self.assertEqual(manifest_before, manifest_after)

    def test_noncausal_windowed_streams_blocks_incrementally_without_buffering_full_window(self):
        from h3_continuity import continuous_decode

        class _TrackingNonCausalDecoder(_MockNonCausalDecoder):
            def __init__(self):
                super().__init__()
                self.emitted_blocks = 0

            def iter_decode(self, z):
                for f0, part in super().iter_decode(z):
                    self.emitted_blocks += 1
                    yield f0, part

        gen = torch.Generator().manual_seed(88)
        z = torch.randn((1, 24, 52, 3, 4), generator=gen)  # 52 tokens = 10 full blocks + 2 tail tokens
        vae_tight = _MockNonCausalVAE(bytes_per_token=10 * 1024**2)
        tracker = _TrackingNonCausalDecoder()
        vae_tight.first_stage_model.decoder = tracker

        with mock.patch.object(
            continuous_decode.comfy.model_management,
            "get_free_memory",
            return_value=500 * 1024**2,
            create=True,
        ):
            mode, chunks_iter = continuous_decode.iter_video_vae_chunks(vae_tight, z)
        self.assertEqual(mode, "noncausal_windowed")
        first_chunk = next(chunks_iter)
        self.assertEqual(first_chunk.shape[0], 17)
        # Window has 7 blocks (35 tokens); true O(1) 2-block sliding queue yields block 0 on the 3rd decoded block!
        self.assertLessEqual(tracker.emitted_blocks, 3)
        rest = list(chunks_iter)
        all_frames = torch.cat([first_chunk] + rest, dim=0)
        self.assertEqual(all_frames.shape[0], timing.frames_for_tokens(52))

    def test_export_mono_audio_vae_reserved_suffix_and_drifting_loop_trim(self):
        from unittest import mock
        from h3_continuity import continuous_decode, media

        class _MonoAudioVAE:
            audio_sample_rate = 32000
            upscale_ratio = 800

            def decode(self, z):
                b, _, _, t = z.shape
                amp = z[:, 0, :1, :].float().clamp(-0.9, 0.9)
                phase = torch.sin(torch.linspace(0.0, 4.0 * math.pi, 800)).view(1, 1, 1, 800)
                return (amp.unsqueeze(-1) * phase).reshape(b, 1, t * 800).movedim(1, -1)

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "mono_loop")
            os.makedirs(folder, exist_ok=True)
            gen = torch.Generator().manual_seed(91)
            # 4 clips of 90f with ctx=22 -> new=68f per continuation (68 % 3 == 2 -> negative tick drift: raw_wave shorter than want_s!)
            entries = []
            prev_v = None
            prev_created = None
            for idx in range(1, 5):
                ctx = 0 if idx == 1 else 22
                v = torch.randn((1, 24, timing.tokens_for_frames(90), 3, 4), generator=gen)
                if prev_v is not None:
                    v[:, :, : timing.tokens_for_frames(22)] = prev_v[:, :, -timing.tokens_for_frames(22) :]
                a = torch.full((1, 32, 2, timing.ticks_for_frames(90)), 0.25)
                created = f"2026-12-21T10:00:0{idx}"
                entry = {
                    "index": idx, "stem": f"seg_000{idx}", "frames": 90, "context_frames": ctx,
                    "carried_audio": idx > 1, "latent_width": 64, "latent_height": 48,
                    "audio_sample_rate": 32000, "created": created,
                }
                if prev_created is not None:
                    entry["carried_from"] = prev_created
                store.save_segment(folder, entry, v, a, None)
                entries.append(entry)
                prev_v, prev_created = v, created
            store.write_manifest(folder, {"segments": entries})

            vae = _MockTemporalVAE()
            mono_vae = _MonoAudioVAE()

            # 1. Reserved Studio suffixes must be rejected so {name}_full.mp4 is never overwritten
            for bad_suffix in ("_full", "full", "_draft", "_preview", "_partial"):
                with self.assertRaises(ValueError):
                    continuous_decode.export_continuous_latent(
                        folder, "mono_loop", vae, audio_vae=mono_vae, output_suffix=bad_suffix
                    )

            # 2. Mono audio_vae + drifting loop_trim=True must mux cleanly and supply a non-None resampled extra_tail
            captured_tails = []
            orig_loop_xfade = media.apply_loop_audio_crossfade

            def _spy_loop(wave, sr, extra_tail=None, **kw):
                captured_tails.append(extra_tail)
                return orig_loop_xfade(wave, sr, extra_tail=extra_tail, **kw)

            with mock.patch.object(media, "apply_loop_audio_crossfade", side_effect=_spy_loop):
                out_path, _ = continuous_decode.export_continuous_latent(
                    folder, "mono_loop", vae, audio_vae=mono_vae, output_suffix="_mono_loop", loop_trim=True
                )
            self.assertTrue(os.path.isfile(out_path))
            self.assertEqual(len(captured_tails), 1)
            self.assertIsNotNone(captured_tails[0])
            self.assertGreaterEqual(captured_tails[0].shape[1], 1000)
            with av.open(out_path) as c:
                self.assertEqual(sum(1 for _ in c.decode(video=0)), 90 + 3 * 68 - 1)
                self.assertEqual(len(c.streams.audio), 1)
                self.assertEqual(c.streams.audio[0].channels, 1)

    def test_assemble_fallback_audio_enables_40hz_tick_alignment_after_scene_start(self):
        from unittest import mock
        from h3_continuity import continuous_decode, media

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "fallback_align")
            os.makedirs(folder, exist_ok=True)
            sr = 32000
            # Two scenes, each starting with 90f (ctx=0) followed by a 90f continuation (ctx=22).
            # 90 is on the H3 17k+5 grid and (90 - 22) % 3 == 2 != 0, so 40 Hz tick alignment differs from 24 fps.
            entries = [
                {
                    "index": 1, "stem": "seg_0001", "frames": 90, "context_frames": 0,
                    "audio_sample_rate": sr, "created": "2026-12-21T10:00:01",
                },
                {
                    "index": 2, "stem": "seg_0002", "frames": 90, "context_frames": 22,
                    "carried_audio": True, "carried_from": "2026-12-21T10:00:01",
                    "audio_sample_rate": sr, "created": "2026-12-21T10:00:02",
                },
                {
                    "index": 3, "stem": "seg_0003", "frames": 90, "context_frames": 0,
                    "audio_sample_rate": sr, "created": "2026-12-21T10:00:03",
                },
                {
                    "index": 4, "stem": "seg_0004", "frames": 90, "context_frames": 22,
                    "carried_audio": True, "carried_from": "2026-12-21T10:00:03",
                    "audio_sample_rate": sr, "created": "2026-12-21T10:00:04",
                },
            ]
            v_dummy = torch.zeros((1, 24, timing.tokens_for_frames(90), 3, 4), dtype=torch.float32)
            a_dummy = torch.zeros((1, 32, 2, timing.ticks_for_frames(90)), dtype=torch.float32)
            for idx, entry in enumerate(entries):
                wave = torch.full((2, timing.sample_at_frame(90, sr)), 0.1 * (idx + 1), dtype=torch.float32)
                store.save_segment(folder, entry, v_dummy, a_dummy, wave)

            calls = []
            orig_carried = media.carried_local_sample

            def _spy_carried(prev_entry, prev_end_sample, entry, first, sample_rate):
                res = orig_carried(prev_entry, prev_end_sample, entry, first, sample_rate)
                calls.append((entry["index"], res))
                return res

            with mock.patch.object(media, "carried_local_sample", side_effect=_spy_carried):
                assembled = continuous_decode._assemble_fallback_audio(folder, entries, loop_trim=False)

            self.assertIsNotNone(assembled)
            # First continuation of BOTH scene 1 (seg 2) and scene 2 (seg 4) must invoke 40 Hz carried_local_sample
            self.assertEqual([idx for idx, _ in calls], [2, 4])
            self.assertTrue(all(local is not None for _, local in calls))
            fps24_local = timing.sample_at_frame(22, sr)
            self.assertTrue(all(local != fps24_local for _, local in calls))

    def test_export_continuous_latent_opens_aac_with_decoded_wave_sr_and_resamples_later_scenes(self):
        from unittest import mock
        from h3_continuity import audio_halo, continuous_decode, vae_streaming_fusion

        class _NoRateAttrAudioVAE:
            """Audio VAE with no rate attributes so _resolve_sample_rate falls back to 32000 Hz."""

            def decode(self, z):
                raise AssertionError("decode_audio_halo is mocked in this test")

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "nondefault_sr")
            os.makedirs(folder, exist_ok=True)
            gen = torch.Generator().manual_seed(123)

            v1 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            a1 = torch.full((1, 32, 2, timing.ticks_for_frames(56)), 0.25)
            v2 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            a2 = torch.full((1, 32, 2, timing.ticks_for_frames(56)), 0.35)

            entries = [
                {
                    "index": 1, "stem": "seg_0001", "frames": 56, "context_frames": 0,
                    "carried_audio": False, "latent_width": 64, "latent_height": 48,
                    "created": "2026-12-21T10:00:01",
                },
                {
                    "index": 2, "stem": "seg_0002", "frames": 56, "context_frames": 0,
                    "carried_audio": False, "latent_width": 64, "latent_height": 48,
                    "created": "2026-12-21T10:00:02",
                },
            ]
            for e, v, a in zip(entries, (v1, v2), (a1, a2)):
                store.save_segment(folder, e, v, a, None)
            store.write_manifest(folder, {"segments": entries})

            scene_rates = [44100, 48000]
            call_idx = 0

            def _fake_decode_halo(audio_vae, scene_audio, **kwargs):
                nonlocal call_idx
                sr_out = scene_rates[call_idx]
                call_idx += 1
                n_samples = timing.sample_at_frame(56, sr_out)
                t = torch.arange(n_samples, dtype=torch.float32) / sr_out
                wave = torch.stack([0.3 * torch.sin(2.0 * math.pi * 440.0 * t), 0.3 * torch.cos(2.0 * math.pi * 660.0 * t)])
                return wave, sr_out

            vae = _MockTemporalVAE()
            audio_vae = _NoRateAttrAudioVAE()

            with mock.patch.object(audio_halo, "decode_audio_halo", side_effect=_fake_decode_halo), \
                    mock.patch.object(vae_streaming_fusion, "decode_audio_halo_streaming", side_effect=_fake_decode_halo):
                out_path, _ = continuous_decode.export_continuous_latent(
                    folder, "nondefault_sr", vae, audio_vae=audio_vae, output_suffix="_44k", loop_trim=True
                )

            self.assertEqual(call_idx, 2)
            with av.open(out_path) as c:
                self.assertEqual(sum(1 for _ in c.decode(video=0)), 56 + 56 - 1)
                self.assertEqual(len(c.streams.audio), 1)
                self.assertEqual(c.streams.audio[0].rate, 44100)
                self.assertEqual(c.streams.audio[0].channels, 2)
                v_dur = float(c.streams.video[0].duration * c.streams.video[0].time_base)
                a_dur = float(c.streams.audio[0].duration * c.streams.audio[0].time_base)
                self.assertLess(abs(a_dur - v_dur), 0.05)

    def test_export_continuous_latent_trimmed_predecessor_writes_valid_mp4_and_note(self):
        from h3_continuity import continuous_decode

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "trimmed_seq")
            os.makedirs(folder, exist_ok=True)
            gen = torch.Generator().manual_seed(77)
            t1 = timing.tokens_for_frames(73)
            v1 = torch.randn((1, 24, t1, 3, 4), generator=gen)
            a1 = torch.full((1, 32, 2, timing.ticks_for_frames(73)), 0.2)
            v2 = torch.randn((1, 24, t1, 3, 4), generator=gen)
            v2[:, :, : timing.tokens_for_frames(22)] = v1[:, :, -timing.tokens_for_frames(22) :]
            a2 = torch.full((1, 32, 2, timing.ticks_for_frames(73)), 0.2)
            entries = [
                {
                    "index": 1, "stem": "seg_0001", "frames": 73, "context_frames": 0, "played": 60,
                    "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000,
                    "created": "2026-12-21T10:00:01",
                },
                {
                    "index": 2, "stem": "seg_0002", "frames": 73, "context_frames": 22,
                    "carried_from": "2026-12-21T10:00:01", "carried_audio": True,
                    "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000,
                    "created": "2026-12-21T10:00:02",
                },
            ]
            store.save_segment(folder, entries[0], v1, a1, None)
            store.save_segment(folder, entries[1], v2, a2, None)
            store.write_manifest(folder, {"segments": entries})
            with open(os.path.join(folder, "manifest.json"), "r", encoding="utf-8") as f:
                manifest_before = f.read()

            out_path, info = continuous_decode.export_continuous_latent(
                folder, "trimmed_seq", _MockTemporalVAE(), audio_vae=_StubAudioVAE()
            )
            self.assertEqual(os.path.basename(out_path), "trimmed_seq_continuous.mp4")
            self.assertTrue(os.path.isfile(out_path))
            self.assertIn("2 scenes (1, 2)", info)
            self.assertIn("60 played of 73 new", info)
            self.assertIn("zero-latency audio de-click", info)
            with av.open(out_path) as c:
                self.assertEqual(sum(1 for _ in c.decode(video=0)), 60 + 51)
                self.assertEqual(len(c.streams.audio), 1)
            with open(os.path.join(folder, "manifest.json"), "r", encoding="utf-8") as f:
                manifest_after = f.read()
            self.assertEqual(manifest_before, manifest_after)

    def test_preflight_continuous_export_warnings_match_transparency_notes(self):
        from h3_continuity import continuous_decode

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "warn_seq")
            os.makedirs(folder, exist_ok=True)
            t1 = timing.tokens_for_frames(73)
            v1 = torch.randn((1, 24, t1, 3, 4))
            a1 = torch.zeros((1, 32, 2, timing.ticks_for_frames(73)))
            entries = [
                {
                    "index": 1, "stem": "seg_0001", "frames": 73, "context_frames": 0, "played": 60,
                    "latent_width": 64, "latent_height": 48, "created": "2026-12-21T10:00:01",
                },
                {
                    "index": 2, "stem": "seg_0002", "frames": 73, "context_frames": 22,
                    "carried_from": "2026-12-21T10:00:01", "latent_width": 64, "latent_height": 48,
                    "created": "2026-12-21T10:00:02",
                },
            ]
            store.save_segment(folder, entries[0], v1, a1, None)
            store.save_segment(folder, entries[1], v1, a1, None)
            manifest = {
                "segments": entries,
                "bridges": [{"before": "b"}],
                "replacements": {"image1": {"source": "image2"}},
                "layers": {"a": [{"id": "l1"}]},
                "patches": {"a": [{"id": "p1"}]},
                "reference_audio": {"audio1": {"file": "ref.wav"}},
            }
            store.write_manifest(folder, manifest)

            preflight = continuous_decode.preflight_continuous_export(folder, "warn_seq")
            self.assertTrue(preflight["ok"])
            self.assertTrue(preflight["eligible"])
            self.assertTrue(preflight["has_warnings"])
            self.assertEqual(
                preflight["warnings"],
                ["bridges", "replacements", "layers", "patches", "reference_audio"],
            )
            self.assertEqual(len(preflight["scenes"]), 2)
            self.assertEqual(preflight["total_frames"], 60 + 51)
            self.assertIn("split_reason", preflight["scenes"][1])
            expected_notes = continuous_decode._collect_transparency_notes(
                manifest, entries, scenes=continuous_decode.partition_scenes(entries, folder=folder)
            )
            self.assertEqual(preflight["notes"], expected_notes)

            # Empty sequence -> eligible=False
            empty_dir = os.path.join(tmp, "empty_seq")
            os.makedirs(empty_dir, exist_ok=True)
            store.write_manifest(empty_dir, {"segments": []})
            empty_pf = continuous_decode.preflight_continuous_export(empty_dir, "empty_seq")
            self.assertTrue(empty_pf["ok"])
            self.assertFalse(empty_pf["eligible"])

    def test_timeline_render_continuous_export_mode(self):
        from unittest import mock
        import folder_paths
        from comfy_execution.graph_utils import ExecutionBlocker
        from h3_continuity import continuous_decode, nodes, timeline_node

        with tempfile.TemporaryDirectory() as tmp:
            seq_root = os.path.join(tmp, "h3_sequences")
            folder = os.path.join(seq_root, "tl_cont")
            os.makedirs(folder, exist_ok=True)
            t1 = timing.tokens_for_frames(73)
            v1 = torch.randn((1, 24, t1, 3, 4))
            a1 = torch.full((1, 32, 2, timing.ticks_for_frames(73)), 0.2)
            entry = {
                "index": 1, "stem": "seg_0001", "frames": 73, "context_frames": 0,
                "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000,
                "created": "2026-12-21T10:00:01",
            }
            store.save_segment(folder, entry, v1, a1, None)
            store.write_manifest(folder, {"segments": [entry]})
            with open(os.path.join(folder, "manifest.json"), "r", encoding="utf-8") as f:
                manifest_before = f.read()

            tl_json = json.dumps({"version": 1, "boxes": [{"id": "a", "frames": 73, "prompt": "test"}], "render_continuous_export": True})
            self.assertEqual(timeline_node.H3C_Timeline.check_lazy_status(timeline=tl_json), [])
            self.assertTrue(math.isnan(timeline_node.H3C_Timeline.fingerprint_inputs(name="tl_cont", timeline=tl_json)))

            from h3_continuity.interrupt import check_interrupted
            with mock.patch.object(nodes, "sequences_root", return_value=seq_root), \
                 mock.patch.object(folder_paths, "get_output_directory", return_value=tmp), \
                 mock.patch.object(
                     continuous_decode,
                     "export_continuous_latent",
                     wraps=continuous_decode.export_continuous_latent,
                 ) as spy_export:
                out = timeline_node.H3C_Timeline.execute(
                    clip=None,
                    vae=_MockTemporalVAE(),
                    audio_vae=_StubAudioVAE(),
                    name="tl_cont",
                    timeline=tl_json,
                )

            self.assertEqual(spy_export.call_count, 1)
            self.assertIs(spy_export.call_args.kwargs.get("check_cancel"), check_interrupted)

            result = out.result
            for idx in range(6):
                self.assertIsInstance(result[idx], ExecutionBlocker)
            self.assertIn("Continuous latent master:", result[6])
            payload = out.ui["h3c_continuous_export"][0]
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["file"]["filename"], "tl_cont_continuous.mp4")
            self.assertEqual(payload["file"]["type"], "output")
            self.assertTrue(os.path.isfile(payload["video_path"]))
            with open(os.path.join(folder, "manifest.json"), "r", encoding="utf-8") as f:
                manifest_after = f.read()
            self.assertEqual(manifest_before, manifest_after)

    def test_preflight_route_rejects_invalid_segment_types_with_http_400(self):
        import asyncio
        from unittest import mock
        from h3_continuity import nodes, routes

        class _FakeRequest:
            def __init__(self, payload):
                self._payload = payload

            async def json(self):
                return self._payload

        invalid_payloads = [
            {"name": "seq", "first_segment": True},
            {"name": "seq", "first_segment": False},
            {"name": "seq", "last_segment": True},
            {"name": "seq", "last_segment": False},
            {"name": "seq", "first_segment": [1]},
            {"name": "seq", "last_segment": {"a": 1}},
            {"name": "seq", "first_segment": 1.5},
            {"name": "seq", "last_segment": 2.0},
            {"name": "seq", "first_segment": "not-an-int"},
            {"name": "seq", "last_segment": "xyz"},
        ]

        with tempfile.TemporaryDirectory() as tmp:
            seq_root = os.path.join(tmp, "h3_sequences")
            folder = os.path.join(seq_root, "seq")
            os.makedirs(folder, exist_ok=True)
            store.write_manifest(folder, {"segments": []})

            with mock.patch.object(nodes, "sequences_root", return_value=seq_root):
                for payload in invalid_payloads:
                    resp = asyncio.run(routes.timeline_continuous_export_preflight(_FakeRequest(payload)))
                    self.assertEqual(resp.status, 400, f"Expected HTTP 400 for payload {payload!r}, got {resp.status}")
                    body = json.loads(resp.text)
                    self.assertFalse(body["ok"])
                    self.assertIn("must be an integer", body["error"])

                # Valid integer / numeric-string / omitted payloads still return HTTP 200
                for valid_payload in (
                    {"name": "seq"},
                    {"name": "seq", "first_segment": 1, "last_segment": 0},
                    {"name": "seq", "first_segment": "1", "last_segment": "0"},
                ):
                    resp = asyncio.run(routes.timeline_continuous_export_preflight(_FakeRequest(valid_payload)))
                    self.assertEqual(resp.status, 200, f"Expected HTTP 200 for payload {valid_payload!r}")
                    body = json.loads(resp.text)
                    self.assertTrue(body["ok"])

    def test_preflight_continuous_export_timeline_constructs_and_delivery_options(self):
        import asyncio
        from unittest import mock
        from h3_continuity import continuous_decode, delivery, nodes, routes

        class _FakeRequest:
            def __init__(self, payload):
                self._payload = payload

            async def json(self):
                return self._payload

        with tempfile.TemporaryDirectory() as tmp:
            seq_root = os.path.join(tmp, "h3_sequences")
            folder = os.path.join(seq_root, "tl_warn")
            os.makedirs(folder, exist_ok=True)
            t1 = timing.tokens_for_frames(73)
            v1 = torch.randn((1, 24, t1, 3, 4))
            a1 = torch.zeros((1, 32, 2, timing.ticks_for_frames(73)))
            entries = [
                {
                    "index": 1, "stem": "seg_0001", "frames": 73, "context_frames": 0,
                    "latent_width": 64, "latent_height": 48, "created": "2026-12-21T10:00:01",
                    "timeline": {"box": "a"},
                },
                {
                    "index": 2, "stem": "seg_0002", "frames": 73, "context_frames": 0,
                    "latent_width": 64, "latent_height": 48, "created": "2026-12-21T10:00:02",
                    "timeline": {"box": "b"},
                },
            ]
            store.save_segment(folder, entries[0], v1, a1, None)
            store.save_segment(folder, entries[1], v1, a1, None)
            manifest = {"segments": entries, "bridges": [{"before": "b"}]}
            store.write_manifest(folder, manifest)

            # 1. Legacy payload without timeline preserves manifest-only warnings and .mp4 filename
            legacy_pf = continuous_decode.preflight_continuous_export(folder, "tl_warn")
            self.assertTrue(legacy_pf["ok"])
            self.assertTrue(legacy_pf["eligible"])
            self.assertEqual(legacy_pf["output_filename"], "tl_warn_continuous.mp4")
            self.assertEqual(legacy_pf["warnings"], ["bridges"])
            self.assertTrue(legacy_pf["has_warnings"])

            # 2. Timeline with clip edits, cut_transitions, audio_clips, timed_text, imported
            tl_edits = {
                "version": 1,
                "requires": ["cut-transitions-1", "imported-videos-1"],
                "boxes": [
                    {
                        "id": "a", "frames": 73, "prompt": "one",
                        "trim_in": 4, "trim_out": 68,
                        "source_take": "take_a1", "audio_source_take": "take_aud1",
                        "imported": True,
                    },
                    {
                        "id": "b", "frames": 73, "prompt": "two", "cut": True,
                        "freeze": {"source_take": "take_b1", "source_frame": 10, "frames": 24},
                    },
                ],
                "cut_transitions": [
                    {"before": "b", "type": "cross_dissolve", "frames": 12},
                ],
                "audio_clips": [
                    {
                        "slot": "audio4",
                        "file": {"filename": "bgm.wav", "subfolder": "", "type": "input"},
                        "start": 0.0,
                        "source_start": 0.0,
                        "duration": 4.0,
                        "in_full_video": True,
                    },
                    {
                        "slot": "audio5",
                        "file": {"filename": "ref.wav", "subfolder": "", "type": "input"},
                        "start": 0.0,
                        "source_start": 0.0,
                        "duration": 4.0,
                        "in_full_video": False,
                    },
                ],
                "timed_text": {
                    "version": 1,
                    "source_name": "subs.srt",
                    "source_sha256": "a" * 64,
                    "direction": "ltr",
                    "enabled": True,
                    "sync_audio": False,
                    "audio_slot": "audio1",
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 4.0,
                    "cues": [{"id": "c1", "start": 0.0, "end": 1.0, "text": "Hello"}],
                },
            }
            pf_edits = continuous_decode.preflight_continuous_export(
                folder, "tl_warn", timeline=json.dumps(tl_edits)
            )
            self.assertTrue(pf_edits["ok"])
            self.assertTrue(pf_edits["eligible"])
            self.assertTrue(pf_edits["has_warnings"])
            for expected in (
                "bridges", "cut_transitions", "trim_in", "trim_out", "freeze",
                "source_take", "audio_source_take", "audio_clips", "timed_text", "imported",
            ):
                self.assertIn(expected, pf_edits["warnings"])
            # Deduplicated warnings and matching transparency notes
            self.assertEqual(len(pf_edits["warnings"]), len(set(pf_edits["warnings"])))
            self.assertTrue(any("cut_transitions" in n and "trim_in" in n for n in pf_edits["notes"]))

            # 3. Segment range scoping: exporting only segment 1 excludes box 2's cut_transitions and freeze
            pf_seg1 = continuous_decode.preflight_continuous_export(
                folder, "tl_warn", first_segment=1, last_segment=1, timeline=json.dumps(tl_edits)
            )
            self.assertTrue(pf_seg1["eligible"])
            self.assertIn("trim_in", pf_seg1["warnings"])
            self.assertNotIn("cut_transitions", pf_seg1["warnings"])
            self.assertNotIn("freeze", pf_seg1["warnings"])

            # 4. Multi-track timeline with tracks and overlap_switches
            tl_tracks = {
                "version": 1,
                "requires": ["timeline-tracks-1"],
                "tracks": [
                    {"id": "v1", "type": "video", "name": "V1"},
                    {"id": "v2", "type": "video", "name": "V2"},
                ],
                "boxes": [
                    {"id": "a", "frames": 73, "prompt": "one", "track": "v1", "start": 0},
                    {"id": "b", "frames": 73, "prompt": "two", "track": "v2", "start": 20},
                ],
                "overlap_switches": [
                    {"id": "sw1", "from": "a", "to": "b", "at": 40, "fade": 4, "sound": "screen"},
                ],
            }
            pf_tracks = continuous_decode.preflight_continuous_export(
                folder, "tl_warn", timeline=json.dumps(tl_tracks)
            )
            self.assertTrue(pf_tracks["eligible"])
            self.assertTrue(pf_tracks["has_warnings"])
            self.assertIn("tracks", pf_tracks["warnings"])
            self.assertIn("overlap_switches", pf_tracks["warnings"])

            # 5. Delivery options: ProRes 422 -> .mov, container="mkv" -> .mkv, invalid pair -> eligible=False
            all_available = {
                "video_codecs": {k: {"available": True} for k in delivery.VIDEO_CODECS},
                "audio_formats": {k: {"available": True} for k in delivery.AUDIO_FORMATS},
            }
            with mock.patch.object(delivery, "probe_capabilities", return_value=all_available):
                pf_mov = continuous_decode.preflight_continuous_export(
                    folder, "tl_warn", codec="ProRes 422"
                )
                self.assertTrue(pf_mov["eligible"])
                self.assertEqual(pf_mov["output_filename"], "tl_warn_continuous.mov")

                pf_mkv = continuous_decode.preflight_continuous_export(
                    folder, "tl_warn", container="mkv", audio_format="flac"
                )
                self.assertTrue(pf_mkv["eligible"])
                self.assertEqual(pf_mkv["output_filename"], "tl_warn_continuous.mkv")

                pf_invalid = continuous_decode.preflight_continuous_export(
                    folder, "tl_warn", codec="ProRes 422", container="mp4"
                )
                self.assertTrue(pf_invalid["ok"])
                self.assertFalse(pf_invalid["eligible"])
                self.assertIn("not supported", pf_invalid["reason"])

                # Route forwards timeline and delivery options
                with mock.patch.object(nodes, "sequences_root", return_value=seq_root):
                    resp = asyncio.run(
                        routes.timeline_continuous_export_preflight(
                            _FakeRequest({
                                "name": "tl_warn",
                                "timeline": json.dumps(tl_tracks),
                                "container": "mkv",
                                "audio_format": "flac",
                            })
                        )
                    )
                    self.assertEqual(resp.status, 200)
                    body = json.loads(resp.text)
                    self.assertTrue(body["ok"])
                    self.assertTrue(body["eligible"])
                    self.assertEqual(body["output_filename"], "tl_warn_continuous.mkv")
                    self.assertIn("tracks", body["warnings"])
                    self.assertIn("overlap_switches", body["warnings"])

    def test_preflight_and_export_detect_clip_speed_and_reverse_retiming(self):
        from h3_continuity import continuous_decode

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "retime_seq")
            os.makedirs(folder, exist_ok=True)
            t1 = timing.tokens_for_frames(73)
            v1 = torch.randn((1, 24, t1, 3, 4))
            a1 = torch.zeros((1, 32, 2, timing.ticks_for_frames(73)))
            entries = [
                {
                    "index": 1, "stem": "seg_0001", "frames": 73, "context_frames": 0,
                    "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000,
                    "created": "2026-12-21T10:00:01",
                    "timeline": {"box": "a"},
                },
                {
                    "index": 2, "stem": "seg_0002", "frames": 73, "context_frames": 0,
                    "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000,
                    "created": "2026-12-21T10:00:02",
                    "timeline": {"box": "b"},
                },
            ]
            store.save_segment(folder, entries[0], v1, a1, None)
            store.save_segment(folder, entries[1], v1, a1, None)
            store.write_manifest(folder, {"segments": entries})

            # 1. Default speed=1.0 and reverse=False emit no retiming warnings
            tl_default = {
                "version": 1,
                "boxes": [
                    {"id": "a", "frames": 73, "prompt": "one", "speed": 1.0, "reverse": False},
                    {"id": "b", "frames": 73, "prompt": "two", "cut": True, "speed": 1.0},
                ],
            }
            pf_default = continuous_decode.preflight_continuous_export(
                folder, "retime_seq", timeline=json.dumps(tl_default)
            )
            self.assertTrue(pf_default["ok"])
            self.assertTrue(pf_default["eligible"])
            self.assertEqual(pf_default["warnings"], [])
            self.assertFalse(pf_default["has_warnings"])

            # 2. Non-1x speed alone emits "speed" in warnings and transparency notes
            tl_speed = {
                "version": 1,
                "boxes": [
                    {"id": "a", "frames": 73, "prompt": "one", "speed": 2.0},
                    {"id": "b", "frames": 73, "prompt": "two", "cut": True},
                ],
            }
            pf_speed = continuous_decode.preflight_continuous_export(
                folder, "retime_seq", timeline=json.dumps(tl_speed)
            )
            self.assertTrue(pf_speed["eligible"])
            self.assertTrue(pf_speed["has_warnings"])
            self.assertEqual(pf_speed["warnings"], ["speed"])
            self.assertTrue(any("speed" in n for n in pf_speed["notes"]))

            # 3. reverse=True alone emits "reverse" in warnings and transparency notes
            tl_reverse = {
                "version": 1,
                "boxes": [
                    {"id": "a", "frames": 73, "prompt": "one"},
                    {"id": "b", "frames": 73, "prompt": "two", "cut": True, "reverse": True},
                ],
            }
            pf_reverse = continuous_decode.preflight_continuous_export(
                folder, "retime_seq", timeline=json.dumps(tl_reverse)
            )
            self.assertTrue(pf_reverse["eligible"])
            self.assertTrue(pf_reverse["has_warnings"])
            self.assertEqual(pf_reverse["warnings"], ["reverse"])
            self.assertTrue(any("reverse" in n for n in pf_reverse["notes"]))

            # 4. Freeze clip emits only "freeze" (no redundant "speed" or "reverse")
            tl_freeze = {
                "version": 1,
                "boxes": [
                    {"id": "a", "frames": 73, "prompt": "one"},
                    {
                        "id": "b", "frames": 73, "prompt": "two", "cut": True,
                        "freeze": {"source_take": "take_b1", "source_frame": 10, "frames": 24},
                        "speed": 2.0,
                        "reverse": True,
                    },
                ],
            }
            pf_freeze = continuous_decode.preflight_continuous_export(
                folder, "retime_seq", timeline=json.dumps(tl_freeze)
            )
            self.assertTrue(pf_freeze["eligible"])
            self.assertTrue(pf_freeze["has_warnings"])
            self.assertEqual(pf_freeze["warnings"], ["freeze"])
            self.assertNotIn("speed", pf_freeze["warnings"])
            self.assertNotIn("reverse", pf_freeze["warnings"])

            # 5. Segment-range scoping excludes retimed clips outside first_segment..last_segment
            tl_scoped = {
                "version": 1,
                "boxes": [
                    {"id": "a", "frames": 73, "prompt": "one", "speed": 1.0, "reverse": False},
                    {"id": "b", "frames": 73, "prompt": "two", "cut": True, "speed": 0.5, "reverse": True},
                ],
            }
            pf_seg1 = continuous_decode.preflight_continuous_export(
                folder, "retime_seq", first_segment=1, last_segment=1, timeline=json.dumps(tl_scoped)
            )
            self.assertTrue(pf_seg1["eligible"])
            self.assertEqual(pf_seg1["warnings"], [])
            self.assertFalse(pf_seg1["has_warnings"])

            pf_seg2 = continuous_decode.preflight_continuous_export(
                folder, "retime_seq", first_segment=2, last_segment=2, timeline=json.dumps(tl_scoped)
            )
            self.assertTrue(pf_seg2["eligible"])
            self.assertTrue(pf_seg2["has_warnings"])
            self.assertEqual(pf_seg2["warnings"], ["speed", "reverse"])
            self.assertTrue(any("speed" in n and "reverse" in n for n in pf_seg2["notes"]))

            # 6. export_continuous_latent() fails closed by default and emits speed/reverse notes with allow_ignored_edits=True
            with self.assertRaises(ValueError) as ctx:
                continuous_decode.export_continuous_latent(
                    folder,
                    "retime_seq",
                    _MockTemporalVAE(),
                    audio_vae=_StubAudioVAE(),
                    timeline=json.dumps(tl_scoped),
                )
            self.assertIn("speed", str(ctx.exception))
            self.assertIn("reverse", str(ctx.exception))

            out_path, summary = continuous_decode.export_continuous_latent(
                folder,
                "retime_seq",
                _MockTemporalVAE(),
                audio_vae=_StubAudioVAE(),
                timeline=json.dumps(tl_scoped),
                allow_ignored_edits=True,
            )
            self.assertTrue(os.path.isfile(out_path))
            self.assertIn("speed", summary)
            self.assertIn("reverse", summary)

    def test_timeline_render_continuous_export_forwards_delivery_options_and_timeline_notes(self):
        from unittest import mock
        import folder_paths
        from h3_continuity import continuous_decode, nodes, timeline_node

        with tempfile.TemporaryDirectory() as tmp:
            seq_root = os.path.join(tmp, "h3_sequences")
            folder = os.path.join(seq_root, "tl_deliv")
            os.makedirs(folder, exist_ok=True)
            t1 = timing.tokens_for_frames(73)
            v1 = torch.randn((1, 24, t1, 3, 4))
            a1 = torch.full((1, 32, 2, timing.ticks_for_frames(73)), 0.2)
            entry = {
                "index": 1, "stem": "seg_0001", "frames": 73, "context_frames": 0,
                "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000,
                "created": "2026-12-21T10:00:01",
                "timeline": {"box": "a"},
            }
            store.save_segment(folder, entry, v1, a1, None)
            store.write_manifest(folder, {"segments": [entry]})

            tl_json = json.dumps({
                "version": 1,
                "boxes": [{"id": "a", "frames": 73, "prompt": "test", "trim_in": 6}],
                "render_continuous_export": {
                    "container": "mkv",
                    "audio_format": "flac",
                    "video_bitrate": 8000000,
                    "audio_bitrate": 256000,
                },
            })

            with mock.patch.object(nodes, "sequences_root", return_value=seq_root), \
                 mock.patch.object(folder_paths, "get_output_directory", return_value=tmp), \
                 mock.patch.object(
                     continuous_decode,
                     "export_continuous_latent",
                     wraps=continuous_decode.export_continuous_latent,
                 ) as spy_export:
                out = timeline_node.H3C_Timeline.execute(
                    clip=None,
                    vae=_MockTemporalVAE(),
                    audio_vae=_StubAudioVAE(),
                    name="tl_deliv",
                    timeline=tl_json,
                )

            self.assertEqual(spy_export.call_count, 1)
            kw = spy_export.call_args.kwargs
            self.assertEqual(kw.get("container"), "mkv")
            self.assertEqual(kw.get("audio_format"), "flac")
            self.assertEqual(kw.get("video_bitrate"), 8000000)
            self.assertEqual(kw.get("audio_bitrate"), 256000)
            self.assertIsNotNone(kw.get("timeline"))

            info = out.result[6]
            self.assertIn("trim_in", info)
            payload = out.ui["h3c_continuous_export"][0]
            self.assertEqual(payload["file"]["filename"], "tl_deliv_continuous.mkv")
            self.assertTrue(os.path.isfile(payload["video_path"]))

            # "auto" values normalize to None
            tl_auto = json.dumps({
                "version": 1,
                "boxes": [{"id": "a", "frames": 73, "prompt": "test"}],
                "render_continuous_export": {
                    "container": "auto",
                    "audio_format": "auto",
                    "output_suffix": "_auto",
                },
            })
            with mock.patch.object(nodes, "sequences_root", return_value=seq_root), \
                 mock.patch.object(folder_paths, "get_output_directory", return_value=tmp), \
                 mock.patch.object(
                     continuous_decode,
                     "export_continuous_latent",
                     wraps=continuous_decode.export_continuous_latent,
                 ) as spy_auto:
                out_auto = timeline_node.H3C_Timeline.execute(
                    clip=None,
                    vae=_MockTemporalVAE(),
                    audio_vae=_StubAudioVAE(),
                    name="tl_deliv",
                    timeline=tl_auto,
                )
            self.assertIsNone(spy_auto.call_args.kwargs.get("container"))
            self.assertIsNone(spy_auto.call_args.kwargs.get("audio_format"))
            self.assertIsNone(spy_auto.call_args.kwargs.get("profile"))
            self.assertIsNone(spy_auto.call_args.kwargs.get("codec"))
            self.assertEqual(out_auto.ui["h3c_continuous_export"][0]["file"]["filename"], "tl_deliv_auto.mp4")

            # profile forwarding: profile="prores_422_hq_mov" matches preflight .mov instead of falling back to H.264 .mp4
            pf_prores = continuous_decode.preflight_continuous_export(
                folder, "tl_deliv", profile="prores_422_hq_mov", output_suffix="_prores"
            )
            self.assertTrue(pf_prores["eligible"])
            self.assertEqual(pf_prores["output_filename"], "tl_deliv_prores.mov")

            tl_profile = json.dumps({
                "version": 1,
                "boxes": [{"id": "a", "frames": 73, "prompt": "test"}],
                "render_continuous_export": {
                    "profile": "prores_422_hq_mov",
                    "output_suffix": "_prores",
                },
            })
            with mock.patch.object(nodes, "sequences_root", return_value=seq_root), \
                 mock.patch.object(folder_paths, "get_output_directory", return_value=tmp), \
                 mock.patch.object(
                     continuous_decode,
                     "export_continuous_latent",
                     wraps=continuous_decode.export_continuous_latent,
                 ) as spy_profile:
                out_profile = timeline_node.H3C_Timeline.execute(
                    clip=None,
                    vae=_MockTemporalVAE(),
                    audio_vae=_StubAudioVAE(),
                    name="tl_deliv",
                    timeline=tl_profile,
                )
            self.assertEqual(spy_profile.call_args.kwargs.get("profile"), "prores_422_hq_mov")
            self.assertIsNone(spy_profile.call_args.kwargs.get("codec"))
            self.assertEqual(
                out_profile.ui["h3c_continuous_export"][0]["file"]["filename"],
                pf_prores["output_filename"],
            )
            self.assertTrue(os.path.isfile(out_profile.ui["h3c_continuous_export"][0]["video_path"]))

            # video_codec alias forwarding: matches preflight .mov
            tl_vcodec = json.dumps({
                "version": 1,
                "boxes": [{"id": "a", "frames": 73, "prompt": "test"}],
                "render_continuous_export": {
                    "video_codec": "ProRes 422",
                    "output_suffix": "_vcodec",
                },
            })
            with mock.patch.object(nodes, "sequences_root", return_value=seq_root), \
                 mock.patch.object(folder_paths, "get_output_directory", return_value=tmp), \
                 mock.patch.object(
                     continuous_decode,
                     "export_continuous_latent",
                     wraps=continuous_decode.export_continuous_latent,
                 ) as spy_vcodec:
                out_vcodec = timeline_node.H3C_Timeline.execute(
                    clip=None,
                    vae=_MockTemporalVAE(),
                    audio_vae=_StubAudioVAE(),
                    name="tl_deliv",
                    timeline=tl_vcodec,
                )
            self.assertIsNone(spy_vcodec.call_args.kwargs.get("profile"))
            self.assertEqual(spy_vcodec.call_args.kwargs.get("codec"), "ProRes 422")
            self.assertEqual(out_vcodec.ui["h3c_continuous_export"][0]["file"]["filename"], "tl_deliv_vcodec.mov")
            self.assertTrue(os.path.isfile(out_vcodec.ui["h3c_continuous_export"][0]["video_path"]))

            # Bypassed patches do not emit a "patches" warning, while active patches do
            tl_bypassed_patch = json.dumps({
                "version": 1,
                "boxes": [{
                    "id": "a", "frames": 73, "prompt": "test",
                    "patches": [{
                        "id": "p_bypassed",
                        "kind": "audio_patch",
                        "in_frame": 0,
                        "out_frame": 24,
                        "audio_mode": "mute",
                        "bypass": True,
                    }],
                }],
            })
            pf_bypassed = continuous_decode.preflight_continuous_export(
                folder, "tl_deliv", timeline=tl_bypassed_patch
            )
            self.assertTrue(pf_bypassed["eligible"])
            self.assertNotIn("patches", pf_bypassed["warnings"])
            self.assertFalse(pf_bypassed["has_warnings"])

            tl_active_patch = json.dumps({
                "version": 1,
                "boxes": [{
                    "id": "a", "frames": 73, "prompt": "test",
                    "patches": [{
                        "id": "p_active",
                        "kind": "audio_patch",
                        "in_frame": 0,
                        "out_frame": 24,
                        "audio_mode": "mute",
                        "bypass": False,
                    }],
                }],
            })
            pf_active = continuous_decode.preflight_continuous_export(
                folder, "tl_deliv", timeline=tl_active_patch
            )
            self.assertTrue(pf_active["eligible"])
            self.assertIn("patches", pf_active["warnings"])
            self.assertTrue(pf_active["has_warnings"])

    def test_bundled_h3_video_examples_wire_context_av_decode(self):
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        examples_dir = os.path.join(repo_root, "examples")
        discovered = []
        for entry in sorted(os.listdir(examples_dir)):
            if not entry.endswith(".json"):
                continue
            path = os.path.join(examples_dir, entry)
            if not os.path.isfile(path):
                continue
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or not isinstance(data.get("nodes"), list) or not isinstance(data.get("links"), list):
                continue
            node_types = {n.get("type") for n in data["nodes"] if isinstance(n, dict)}
            if "H3C_Timeline" in node_types and "H3C_SaveSegment" in node_types:
                discovered.append((f"examples/{entry}", data))

        discovered_names = [rel for rel, _ in discovered]
        self.assertGreaterEqual(
            len(discovered),
            7,
            f"Expected at least 7 bundled H3 video timeline workflows, found {discovered_names}",
        )
        self.assertIn("examples/h3c_first_sequence_starter.json", discovered_names)
        self.assertNotIn("examples/minimax_h3_image_story_studio.json", discovered_names)
        self.assertNotIn("examples/qwen_story_studio.json", discovered_names)

        for rel, data in discovered:
            nodes_list = data["nodes"]
            nodes_by_id = {n["id"]: n for n in nodes_list}
            links_by_id = {l[0]: l for l in data["links"]}

            active_ctx = [n for n in nodes_list if n.get("type") == "H3C_ContextAVDecode" and n.get("mode", 0) == 0]
            self.assertEqual(len(active_ctx), 1, f"{rel} should have 1 active H3C_ContextAVDecode")
            ctx_node = active_ctx[0]
            inputs_by_name = {i["name"]: i for i in ctx_node["inputs"]}
            for req_in in ("samples", "vae", "audio_vae", "segment"):
                lid = inputs_by_name[req_in].get("link")
                self.assertIsNotNone(lid, f"{rel}: {req_in} must be wired on H3C_ContextAVDecode")
                self.assertIn(lid, links_by_id, f"{rel}: link {lid} missing from links table")
            self.assertEqual(ctx_node["widgets_values_named"]["audio_normalize"], "raw", rel)
            self.assertEqual(ctx_node["widgets_values_named"]["video_output"], "full_clip", rel)

            active_prot = [n for n in nodes_list if n.get("type") == "H3C_ContinuityProtection" and n.get("mode", 0) == 0]
            self.assertEqual(len(active_prot), 1, f"{rel} should have 1 active H3C_ContinuityProtection")
            prot_node = active_prot[0]
            prot_inputs = {i["name"]: i for i in prot_node["inputs"]}
            for req_in in ("model", "latent", "segment"):
                lid = prot_inputs[req_in].get("link")
                self.assertIsNotNone(lid, f"{rel}: {req_in} must be wired on H3C_ContinuityProtection")
                self.assertIn(lid, links_by_id, f"{rel}: link {lid} missing from links table")
            self.assertIs(prot_node["widgets_values_named"].get("enabled"), True, rel)

            out_targets = {}
            out_target_ids = {}
            for slot_idx, out in enumerate(prot_node["outputs"][:3]):
                for lid in out.get("links") or []:
                    self.assertIn(lid, links_by_id, f"{rel}: dangling output link {lid} on H3C_ContinuityProtection")
                    _, src_id, src_slot, dst_id, _, _ = links_by_id[lid]
                    self.assertEqual((src_id, src_slot), (prot_node["id"], slot_idx), rel)
                    out_targets.setdefault(slot_idx, []).append(nodes_by_id[dst_id]["type"])
                    out_target_ids.setdefault(slot_idx, []).append(dst_id)

            # Model output (slot 0) must reach BasicGuider (directly or via downstream MODEL node e.g. MiniMaxH3SigmaShift)
            model_queue = list(out_target_ids.get(0, []))
            model_seen = set(model_queue)
            model_downstream_types = set()
            while model_queue:
                nid = model_queue.pop(0)
                node_obj = nodes_by_id[nid]
                model_downstream_types.add(node_obj.get("type"))
                for o in node_obj.get("outputs") or []:
                    if o.get("type") != "MODEL":
                        continue
                    for lid in o.get("links") or []:
                        if lid in links_by_id:
                            nxt = links_by_id[lid][3]
                            if nxt not in model_seen:
                                model_seen.add(nxt)
                                model_queue.append(nxt)
            self.assertIn("BasicGuider", model_downstream_types, f"{rel}: protection model output must reach BasicGuider")
            self.assertIn("SamplerCustomAdvanced", out_targets.get(1, []), f"{rel}: protection latent output must feed SamplerCustomAdvanced")
            self.assertIn("H3C_SaveSegment", out_targets.get(2, []), f"{rel}: protection segment output must feed H3C_SaveSegment")

            active_stock = [
                n for n in nodes_list
                if n.get("type") in ("SeparateAVLatent", "VAEDecode", "VAEDecodeAudio") and n.get("mode", 0) == 0
            ]
            self.assertEqual(active_stock, [], f"{rel} should have no active stock AV decode nodes")

    def test_export_continuous_latent_silent_first_scene_with_and_without_range(self):
        from h3_continuity import continuous_decode, delivery

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "silent_first")
            os.makedirs(folder, exist_ok=True)
            gen = torch.Generator().manual_seed(401)

            # Scene 0: video-only (56f, no audio latent, no saved waveform)
            v1 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            # Scene 1: audio-bearing (56f, cut)
            v2 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            a2 = torch.full((1, 32, 2, timing.ticks_for_frames(56)), 0.6)

            entries = [
                {
                    "index": 1, "stem": "seg_0001", "frames": 56, "context_frames": 0,
                    "carried_audio": False, "latent_width": 64, "latent_height": 48,
                    "created": "2026-12-21T10:00:01",
                },
                {
                    "index": 2, "stem": "seg_0002", "frames": 56, "context_frames": 0,
                    "carried_audio": False, "latent_width": 64, "latent_height": 48,
                    "audio_sample_rate": 32000, "created": "2026-12-21T10:00:02",
                },
            ]
            store.save_segment(folder, entries[0], v1, None, None)
            store.save_segment(folder, entries[1], v2, a2, None)
            store.write_manifest(folder, {"segments": entries})

            vae = _MockTemporalVAE()
            audio_vae = _StubAudioVAE()
            captured = []
            orig_mix = delivery.mix_audio_buses

            def _spy_mix(gen_audio, *args, **kwargs):
                captured.append((gen_audio[0].clone(), int(gen_audio[1])))
                return orig_mix(gen_audio, *args, **kwargs)

            with mock.patch.object(delivery, "mix_audio_buses", side_effect=_spy_mix):
                out_path, info = continuous_decode.export_continuous_latent(
                    folder, "silent_first", vae, audio_vae=audio_vae, output_suffix="_full_sf"
                )
            self.assertTrue(os.path.isfile(out_path))
            self.assertIn("digital silence", info.lower())
            self.assertEqual(len(captured), 1)
            wave, sr = captured[0]
            self.assertEqual(sr, 32000)
            s_scene0 = timing.sample_at_frame(56, sr)
            s_scene1 = timing.sample_at_frame(56, sr)
            self.assertEqual(int(wave.shape[1]), s_scene0 + s_scene1)
            # Scene 0 is digital silence (leaving a small 3ms declick margin at the cut boundary)
            margin = round(0.004 * sr)
            self.assertEqual(float(wave[:, : s_scene0 - margin].abs().max()), 0.0)
            # Scene 1 carries decoded audio starting at scene 1's first frame
            self.assertGreater(float(wave[:, s_scene0 + margin :].abs().max()), 0.2)
            with av.open(out_path) as c:
                self.assertEqual(sum(1 for _ in c.decode(video=0)), 112)
                self.assertEqual(len(c.streams.audio), 1)

            # With has_range slicing across the silent->audio boundary: [28, 84) -> 28f silence + 28f audio
            captured.clear()
            with mock.patch.object(delivery, "mix_audio_buses", side_effect=_spy_mix):
                out_rng, _ = continuous_decode.export_continuous_latent(
                    folder, "silent_first", vae, audio_vae=audio_vae,
                    output_suffix="_rng_sf", in_frame=28, out_frame=84,
                )
            self.assertTrue(os.path.isfile(out_rng))
            wave_r, sr_r = captured[0]
            s_half = timing.sample_at_frame(28, sr_r)
            self.assertEqual(int(wave_r.shape[1]), s_half + s_half)
            self.assertEqual(float(wave_r[:, : s_half - margin].abs().max()), 0.0)
            self.assertGreater(float(wave_r[:, s_half + margin :].abs().max()), 0.2)

    def test_export_continuous_latent_silent_middle_and_last_scenes_with_and_without_range(self):
        from h3_continuity import continuous_decode, delivery

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "silent_mid_last")
            os.makedirs(folder, exist_ok=True)
            gen = torch.Generator().manual_seed(402)

            # Scene 0 (56f audio), Scene 1 (56f silent), Scene 2 (56f audio), Scene 3 (56f silent)
            v0 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            a0 = torch.full((1, 32, 2, timing.ticks_for_frames(56)), 0.35)
            v1 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            v2 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            a2 = torch.full((1, 32, 2, timing.ticks_for_frames(56)), 0.80)
            v3 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)

            entries = [
                {"index": 1, "stem": "seg_0001", "frames": 56, "context_frames": 0, "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000, "created": "2026-12-21T10:00:01"},
                {"index": 2, "stem": "seg_0002", "frames": 56, "context_frames": 0, "latent_width": 64, "latent_height": 48, "created": "2026-12-21T10:00:02"},
                {"index": 3, "stem": "seg_0003", "frames": 56, "context_frames": 0, "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000, "created": "2026-12-21T10:00:03"},
                {"index": 4, "stem": "seg_0004", "frames": 56, "context_frames": 0, "latent_width": 64, "latent_height": 48, "created": "2026-12-21T10:00:04"},
            ]
            store.save_segment(folder, entries[0], v0, a0, None)
            store.save_segment(folder, entries[1], v1, None, None)
            store.save_segment(folder, entries[2], v2, a2, None)
            store.save_segment(folder, entries[3], v3, None, None)
            store.write_manifest(folder, {"segments": entries})

            vae = _MockTemporalVAE()
            audio_vae = _StubAudioVAE()
            captured = []
            orig_mix = delivery.mix_audio_buses

            def _spy_mix(gen_audio, *args, **kwargs):
                captured.append((gen_audio[0].clone(), int(gen_audio[1])))
                return orig_mix(gen_audio, *args, **kwargs)

            # 3-scene export (0=audio, 1=silent middle, 2=audio)
            with mock.patch.object(delivery, "mix_audio_buses", side_effect=_spy_mix):
                out_mid, info_mid = continuous_decode.export_continuous_latent(
                    folder, "silent_mid_last", vae, audio_vae=audio_vae,
                    first_segment=1, last_segment=3, output_suffix="_mid",
                )
            self.assertTrue(os.path.isfile(out_mid))
            self.assertIn("digital silence", info_mid.lower())
            wave_m, sr = captured[0]
            s_sc = timing.sample_at_frame(56, sr)
            margin = round(0.004 * sr)
            self.assertEqual(int(wave_m.shape[1]), 3 * s_sc)
            # Scene 0 active (~0.35), Scene 1 silent (0.0), Scene 2 active (~0.80) starting at 2*s_sc
            self.assertAlmostEqual(float(wave_m[:, margin : s_sc - margin].abs().max()), 0.35, delta=0.05)
            self.assertEqual(float(wave_m[:, s_sc + margin : 2 * s_sc - margin].abs().max()), 0.0)
            self.assertAlmostEqual(float(wave_m[:, 2 * s_sc + margin : 3 * s_sc - margin].abs().max()), 0.80, delta=0.05)

            # Full 4-scene export including silent last scene
            captured.clear()
            with mock.patch.object(delivery, "mix_audio_buses", side_effect=_spy_mix):
                out_all, _ = continuous_decode.export_continuous_latent(
                    folder, "silent_mid_last", vae, audio_vae=audio_vae, output_suffix="_all4"
                )
            self.assertTrue(os.path.isfile(out_all))
            wave_a, _ = captured[0]
            self.assertEqual(int(wave_a.shape[1]), 4 * s_sc)
            self.assertEqual(float(wave_a[:, 3 * s_sc + margin :].abs().max()), 0.0)

            # Range slice [84, 196): 28f of silent scene 1 + 56f of audio scene 2 + 28f of silent scene 3
            captured.clear()
            with mock.patch.object(delivery, "mix_audio_buses", side_effect=_spy_mix):
                continuous_decode.export_continuous_latent(
                    folder, "silent_mid_last", vae, audio_vae=audio_vae,
                    output_suffix="_rng_mid", in_frame=84, out_frame=196,
                )
            wave_r, _ = captured[0]
            s_half = timing.sample_at_frame(28, sr)
            self.assertEqual(int(wave_r.shape[1]), s_half + s_sc + s_half)
            self.assertEqual(float(wave_r[:, : s_half - margin].abs().max()), 0.0)
            self.assertAlmostEqual(float(wave_r[:, s_half + margin : s_half + s_sc - margin].abs().max()), 0.80, delta=0.05)
            self.assertEqual(float(wave_r[:, s_half + s_sc + margin :].abs().max()), 0.0)

    def test_export_continuous_latent_per_scene_waveform_fallback_and_all_silent_fallback(self):
        from h3_continuity import continuous_decode, delivery

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "fb_mix")
            os.makedirs(folder, exist_ok=True)
            gen = torch.Generator().manual_seed(403)

            # Scene 0: no audio latent, HAS saved waveform (0.25)
            v0 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            w0 = torch.full((2, timing.sample_at_frame(56, 32000)), 0.25)
            # Scene 1: HAS audio latent (0.70)
            v1 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            a1 = torch.full((1, 32, 2, timing.ticks_for_frames(56)), 0.70)
            # Scene 2: no audio latent, HAS saved waveform (0.45)
            v2 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            w2 = torch.full((2, timing.sample_at_frame(56, 32000)), 0.45)

            entries = [
                {"index": 1, "stem": "seg_0001", "frames": 56, "context_frames": 0, "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000, "created": "2026-12-21T10:00:01"},
                {"index": 2, "stem": "seg_0002", "frames": 56, "context_frames": 0, "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000, "created": "2026-12-21T10:00:02"},
                {"index": 3, "stem": "seg_0003", "frames": 56, "context_frames": 0, "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000, "created": "2026-12-21T10:00:03"},
            ]
            store.save_segment(folder, entries[0], v0, None, w0)
            store.save_segment(folder, entries[1], v1, a1, None)
            store.save_segment(folder, entries[2], v2, None, w2)
            store.write_manifest(folder, {"segments": entries})

            vae = _MockTemporalVAE()
            audio_vae = _StubAudioVAE()
            captured = []
            orig_mix = delivery.mix_audio_buses

            def _spy_mix(gen_audio, *args, **kwargs):
                captured.append((gen_audio[0].clone(), int(gen_audio[1])))
                return orig_mix(gen_audio, *args, **kwargs)

            # 1. Mixed: scene 0 & 2 use per-scene saved waveform fallback, scene 1 uses audio_vae
            with mock.patch.object(delivery, "mix_audio_buses", side_effect=_spy_mix):
                out_mix, info_mix = continuous_decode.export_continuous_latent(
                    folder, "fb_mix", vae, audio_vae=audio_vae, output_suffix="_mix_fb"
                )
            self.assertTrue(os.path.isfile(out_mix))
            self.assertIn("saved segment waveforms", info_mix.lower())
            wave, sr = captured[0]
            s_sc = timing.sample_at_frame(56, sr)
            margin = round(0.004 * sr)
            self.assertEqual(int(wave.shape[1]), 3 * s_sc)
            self.assertAlmostEqual(float(wave[:, margin : s_sc - margin].abs().mean()), 0.25, delta=0.02)
            self.assertAlmostEqual(float(wave[:, s_sc + margin : 2 * s_sc - margin].abs().max()), 0.70, delta=0.05)
            self.assertAlmostEqual(float(wave[:, 2 * s_sc + margin : 3 * s_sc - margin].abs().mean()), 0.45, delta=0.02)

            # 2. Zero active scenes with audio latents while audio_vae is connected -> falls back to _assemble_fallback_audio
            captured.clear()
            with mock.patch.object(delivery, "mix_audio_buses", side_effect=_spy_mix):
                out_only_fb, info_only_fb = continuous_decode.export_continuous_latent(
                    folder, "fb_mix", vae, audio_vae=audio_vae,
                    first_segment=1, last_segment=1, output_suffix="_only_fb",
                )
            self.assertTrue(os.path.isfile(out_only_fb))
            self.assertIn("saved segment waveforms", info_only_fb.lower())
            self.assertEqual(len(captured), 1)
            wave_fb, sr_fb = captured[0]
            self.assertEqual(int(wave_fb.shape[1]), timing.sample_at_frame(56, sr_fb))
            self.assertAlmostEqual(float(wave_fb.abs().mean()), 0.25, delta=0.02)

    def test_export_continuous_latent_intra_scene_mixed_audio_masks_vae_bias(self):
        from h3_continuity import continuous_decode, delivery

        class _BiasedAudioVAE(_StubAudioVAE):
            """Simulates a BigVGAN decoder that outputs non-zero DC bias on zero-filled audio latents."""

            def decode(self, z):
                return super().decode(z) + 0.12

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "intra_mix")
            os.makedirs(folder, exist_ok=True)
            gen = torch.Generator().manual_seed(404)

            # Single continuing scene: seg 1 (56f, video-only) -> seg 2 (56f, ctx=22, audio=0.65)
            v1 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            v2 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            v2[:, :, : timing.tokens_for_frames(22)] = v1[:, :, -timing.tokens_for_frames(22) :]
            a2 = torch.full((1, 32, 2, timing.ticks_for_frames(56)), 0.65)

            entries = [
                {
                    "index": 1, "stem": "seg_0001", "frames": 56, "context_frames": 0,
                    "carried_audio": False, "latent_width": 64, "latent_height": 48,
                    "created": "2026-12-21T10:00:01",
                },
                {
                    "index": 2, "stem": "seg_0002", "frames": 56, "context_frames": 22,
                    "carried_audio": False, "carried_from": "2026-12-21T10:00:01",
                    "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000,
                    "created": "2026-12-21T10:00:02",
                },
            ]
            store.save_segment(folder, entries[0], v1, None, None)
            store.save_segment(folder, entries[1], v2, a2, None)
            store.write_manifest(folder, {"segments": entries})

            vae = _MockTemporalVAE()
            audio_vae = _BiasedAudioVAE()
            captured = []
            orig_mix = delivery.mix_audio_buses

            def _spy_mix(gen_audio, *args, **kwargs):
                captured.append((gen_audio[0].clone(), int(gen_audio[1])))
                return orig_mix(gen_audio, *args, **kwargs)

            with mock.patch.object(delivery, "mix_audio_buses", side_effect=_spy_mix):
                out_path, info = continuous_decode.export_continuous_latent(
                    folder, "intra_mix", vae, audio_vae=audio_vae, output_suffix="_intra"
                )
            self.assertTrue(os.path.isfile(out_path))
            self.assertIn("1 scene", info)
            self.assertIn("silent span", info.lower())
            wave, sr = captured[0]
            s_silent = timing.sample_at_frame(56, sr)
            s_total = timing.sample_at_frame(90, sr)
            self.assertEqual(int(wave.shape[1]), s_total)
            # Leading 56 frames are masked to exact 0.0 despite _BiasedAudioVAE's +0.12 floor
            self.assertEqual(float(wave[:, :s_silent].abs().max()), 0.0)
            # Trailing 34 frames contain decoded audio starting at frame 56, tapered smoothly from 0.0
            fade = round(0.003 * sr)
            self.assertLess(float(wave[:, s_silent].abs().max()), 0.05)
            self.assertGreater(float(wave[:, s_silent + fade :].abs().max()), 0.5)

            # With has_range slicing [28, 78): 28f exact silence + 22f decoded audio
            captured.clear()
            with mock.patch.object(delivery, "mix_audio_buses", side_effect=_spy_mix):
                continuous_decode.export_continuous_latent(
                    folder, "intra_mix", vae, audio_vae=audio_vae,
                    output_suffix="_intra_rng", in_frame=28, out_frame=78,
                )
            wave_r, _ = captured[0]
            s_sil_r = timing.sample_at_frame(28, sr)
            self.assertEqual(int(wave_r.shape[1]), timing.sample_at_frame(50, sr))
            self.assertEqual(float(wave_r[:, :s_sil_r].abs().max()), 0.0)
            self.assertLess(float(wave_r[:, s_sil_r].abs().max()), 0.05)
            self.assertGreater(float(wave_r[:, s_sil_r + fade :].abs().max()), 0.5)

    def test_store_audio_latent_shape_and_has_audio_latent_on_video_only_segment(self):
        with tempfile.TemporaryDirectory() as tmp:
            v1 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4))
            a2 = torch.randn((1, 32, 2, timing.ticks_for_frames(56)))
            entry_video_only = {
                "index": 1, "stem": "seg_0001", "frames": 56, "context_frames": 0,
                "latent_width": 64, "latent_height": 48, "created": "2026-12-21T10:00:01",
            }
            entry_av = {
                "index": 2, "stem": "seg_0002", "frames": 56, "context_frames": 0,
                "latent_width": 64, "latent_height": 48, "created": "2026-12-21T10:00:02",
            }
            store.save_segment(tmp, entry_video_only, v1, None, None)
            store.save_segment(tmp, entry_av, v1, a2, None)

            self.assertIsNone(store.audio_latent_shape(tmp, entry_video_only))
            self.assertEqual(store.audio_latent_shape(tmp, entry_av), tuple(a2.shape))
            self.assertFalse(store.has_audio_latent(tmp, entry_video_only))
            self.assertTrue(store.has_audio_latent(tmp, entry_av))

    def test_export_continuous_latent_audio_probe_uses_header_only_check(self):
        from h3_continuity import continuous_decode

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "probe_hdr")
            os.makedirs(folder, exist_ok=True)
            gen = torch.Generator().manual_seed(405)

            v0 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            v1 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            v2 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            a2 = torch.full((1, 32, 2, timing.ticks_for_frames(56)), 0.5)
            entries = [
                {"index": 1, "stem": "seg_0001", "frames": 56, "context_frames": 0, "latent_width": 64, "latent_height": 48, "created": "2026-12-21T10:00:01"},
                {"index": 2, "stem": "seg_0002", "frames": 56, "context_frames": 0, "latent_width": 64, "latent_height": 48, "created": "2026-12-21T10:00:02"},
                {"index": 3, "stem": "seg_0003", "frames": 56, "context_frames": 0, "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000, "created": "2026-12-21T10:00:03"},
            ]
            store.save_segment(folder, entries[0], v0, None, None)
            store.save_segment(folder, entries[1], v1, None, None)
            store.save_segment(folder, entries[2], v2, a2, None)
            store.write_manifest(folder, {"segments": entries})

            probe_stems = []
            loaded_stems = []
            orig_has_audio = store.has_audio_latent
            orig_load_latents = store.load_segment_latents

            def _spy_has_audio(fld, ent):
                probe_stems.append(ent["stem"])
                return orig_has_audio(fld, ent)

            def _spy_load_latents(fld, ent):
                loaded_stems.append(ent["stem"])
                return orig_load_latents(fld, ent)

            with mock.patch.object(store, "has_audio_latent", side_effect=_spy_has_audio), \
                 mock.patch.object(store, "load_segment_latents", side_effect=_spy_load_latents):
                out_path, _ = continuous_decode.export_continuous_latent(
                    folder, "probe_hdr", _MockTemporalVAE(), audio_vae=_StubAudioVAE(), output_suffix="_hdr"
                )
            self.assertTrue(os.path.isfile(out_path))
            # Probe inspected seg_0002 and seg_0003 via header-only helper without loading seg_0002's tensors during probing
            self.assertEqual(probe_stems, ["seg_0002", "seg_0003"])
            # seg_0002 is only loaded once (during scene stitching), never during probing
            self.assertEqual(loaded_stems.count("seg_0002"), 1)

    def test_export_continuous_latent_intra_scene_middle_silent_span_tapers_both_edges(self):
        from h3_continuity import continuous_decode, delivery

        class _BiasedAudioVAE(_StubAudioVAE):
            def decode(self, z):
                return super().decode(z) + 0.12

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "intra_mid_taper")
            os.makedirs(folder, exist_ok=True)
            gen = torch.Generator().manual_seed(406)

            # Single continuing scene: seg 1 (56f, audio=0.65) -> seg 2 (56f, ctx=22, silent) -> seg 3 (56f, ctx=22, audio=0.65)
            v1 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            a1 = torch.full((1, 32, 2, timing.ticks_for_frames(56)), 0.65)
            v2 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            v2[:, :, : timing.tokens_for_frames(22)] = v1[:, :, -timing.tokens_for_frames(22) :]
            v3 = torch.randn((1, 24, timing.tokens_for_frames(56), 3, 4), generator=gen)
            v3[:, :, : timing.tokens_for_frames(22)] = v2[:, :, -timing.tokens_for_frames(22) :]
            a3 = torch.full((1, 32, 2, timing.ticks_for_frames(56)), 0.65)

            entries = [
                {
                    "index": 1, "stem": "seg_0001", "frames": 56, "context_frames": 0,
                    "carried_audio": False, "latent_width": 64, "latent_height": 48,
                    "audio_sample_rate": 32000, "created": "2026-12-21T10:00:01",
                },
                {
                    "index": 2, "stem": "seg_0002", "frames": 56, "context_frames": 22,
                    "carried_audio": False, "carried_from": "2026-12-21T10:00:01",
                    "latent_width": 64, "latent_height": 48, "created": "2026-12-21T10:00:02",
                },
                {
                    "index": 3, "stem": "seg_0003", "frames": 56, "context_frames": 22,
                    "carried_audio": False, "carried_from": "2026-12-21T10:00:02",
                    "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000,
                    "created": "2026-12-21T10:00:03",
                },
            ]
            store.save_segment(folder, entries[0], v1, a1, None)
            store.save_segment(folder, entries[1], v2, None, None)
            store.save_segment(folder, entries[2], v3, a3, None)
            store.write_manifest(folder, {"segments": entries})

            captured = []
            orig_mix = delivery.mix_audio_buses

            def _spy_mix(gen_audio, *args, **kwargs):
                captured.append((gen_audio[0].clone(), int(gen_audio[1])))
                return orig_mix(gen_audio, *args, **kwargs)

            with mock.patch.object(delivery, "mix_audio_buses", side_effect=_spy_mix):
                out_path, _ = continuous_decode.export_continuous_latent(
                    folder, "intra_mid_taper", _MockTemporalVAE(), audio_vae=_BiasedAudioVAE(), output_suffix="_mid_taper"
                )
            self.assertTrue(os.path.isfile(out_path))
            wave, sr = captured[0]
            s0 = timing.sample_at_frame(56, sr)
            s1 = timing.sample_at_frame(90, sr)
            fade = round(0.003 * sr)
            # Silent span [s0, s1) stays exact 0.0
            self.assertEqual(float(wave[:, s0:s1].abs().max()), 0.0)
            # Active audio precedes s0 and fade-out on [s0 - fade : s0] decays smoothly to near-zero right before s0
            self.assertGreater(float(wave[:, : s0 - 400].abs().max()), 0.5)
            self.assertLess(float(wave[:, s0 - 1].abs().max()), 0.005)
            self.assertLess(float(wave[:, s0 - 1].abs().max()), float(wave[:, s0 - fade // 2].abs().max()))
            self.assertLess(float(wave[:, s0 - fade // 2].abs().max()), float(wave[:, s0 - fade - 1].abs().max()))
            # Fade-in on [s1 : s1 + fade] rises smoothly from near-zero right after s1
            self.assertLess(float(wave[:, s1].abs().max()), 0.005)
            self.assertGreater(float(wave[:, s1 + fade // 2].abs().max()), float(wave[:, s1].abs().max()))
            self.assertGreater(float(wave[:, s1 + fade].abs().max()), 0.5)


if __name__ == "__main__":
    unittest.main()
