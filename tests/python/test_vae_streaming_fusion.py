import math
import os
import tempfile
import unittest

import av
import torch
import torch.nn.functional as F

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()
import comfy.nested_tensor
from h3_continuity import audio_halo, continuous_decode, latents, nodes, store, timing, vae_streaming_fusion
from tests.python.test_audio_halo_decode import _FiniteRFConvAudioVAE


class _LinearCausalFIR3DVAE:
    """Causal 3D-VAE mock applying a 17-frame (5-token) linear causal FIR filter starting from cold zero state.

    Every `.decode(z_win)` call starts with zero temporal history prior to `z_win`, accurately modeling causal
    3D-VAE cold-start transients when a continuous latent is split into chunks.
    """

    def __init__(self, *, spatial_scale: int = 16, tap_count: int = 16):
        self.spatial_scale = spatial_scale
        self.tap_count = tap_count
        self.calls: list[int] = []
        self.max_input_tokens = 0
        self.max_output_frames = 0
        # Non-trivial causal kernel across `tap_count` frames (<= 17f warm-up halo), normalized to unit DC gain.
        lags = torch.arange(tap_count, dtype=torch.float32)
        weights = torch.exp(-0.14 * lags) * (0.75 + 0.25 * torch.cos(0.4 * lags))
        self.weights = (weights / weights.sum()).flip(0).view(1, 1, tap_count)  # [1, 1, K] for causal conv1d

    def _expand_tokens_to_raw_frames(self, z: torch.Tensor) -> torch.Tensor:
        # Project 24-ch H3 tokens [1, 24, T, H, W] -> [F, H, W, 3] strictly respecting H3's (1, 4, 4, 4, 4) phase weights.
        z0 = z[:1].float()
        t_tok = int(z0.shape[2])
        factors = vae_streaming_fusion._H3_LATENT_RGB_FACTORS.to(z0.device)
        bias = vae_streaming_fusion._H3_LATENT_RGB_BIAS.to(z0.device)
        tok_rgb = torch.einsum("bcthw,cd->thwd", z0, factors) + bias.view(1, 1, 1, 3)  # [T, H, W, 3]
        if t_tok == 1:
            return ((tok_rgb * 0.5) + 0.5).clamp(0.05, 0.95)
        parts = []
        for idx in range(t_tok):
            reps = timing.FRAME_PER_TOKEN[idx % 5]
            parts.append(tok_rgb[idx : idx + 1].expand(reps, -1, -1, -1))
        raw = torch.cat(parts, dim=0)  # [F, H, W, 3]
        return (torch.sigmoid(raw * 1.4) * 0.8 + 0.1)

    def decode(self, z: torch.Tensor) -> torch.Tensor:
        t_tok = int(z.shape[2])
        self.calls.append(t_tok)
        self.max_input_tokens = max(self.max_input_tokens, t_tok)

        raw = self._expand_tokens_to_raw_frames(z)  # [F, H, W, 3]
        f_len, h, w, c = raw.shape
        # Causal temporal FIR filtering with cold zero state (left zero-padding = tap_count - 1).
        seq = raw.permute(1, 2, 3, 0).reshape(h * w * c, 1, f_len)
        padded = F.pad(seq, (self.tap_count - 1, 0), mode="constant", value=0.0)
        filt = F.conv1d(padded, self.weights.to(seq.device))  # [H*W*3, 1, F]
        out = filt.reshape(h, w, c, f_len).permute(3, 0, 1, 2)  # [F, H, W, 3]
        if self.spatial_scale > 1:
            out = out.repeat_interleave(self.spatial_scale, dim=1).repeat_interleave(self.spatial_scale, dim=2)
        self.max_output_frames = max(self.max_output_frames, int(out.shape[0]))
        return out.unsqueeze(0).contiguous()  # [1, F, H_px, W_px, 3]


class _StatefulMemBlockIIR3DVAE(_LinearCausalFIR3DVAE):
    """Infinite-horizon cascaded leaky IIR causal 3D-VAE mock (modeling TAEHV MemBlock state decay)."""

    def __init__(self, *, pole: float = 0.52, stages: int = 3, spatial_scale: int = 16):
        super().__init__(spatial_scale=spatial_scale, tap_count=2)
        self.pole = float(pole)
        self.stages = int(stages)

    def decode(self, z: torch.Tensor) -> torch.Tensor:
        t_tok = int(z.shape[2])
        self.calls.append(t_tok)
        self.max_input_tokens = max(self.max_input_tokens, t_tok)

        x = self._expand_tokens_to_raw_frames(z)  # [F, H, W, 3]
        alpha = 1.0 - self.pole
        cur = x
        for _ in range(self.stages):
            state = torch.zeros_like(cur[0])  # Cold zero state on every decode() call
            outs = []
            for f_idx in range(int(cur.shape[0])):
                state = self.pole * state + alpha * cur[f_idx]
                outs.append(state)
            cur = torch.stack(outs, dim=0)
        if self.spatial_scale > 1:
            cur = cur.repeat_interleave(self.spatial_scale, dim=1).repeat_interleave(self.spatial_scale, dim=2)
        self.max_output_frames = max(self.max_output_frames, int(cur.shape[0]))
        return cur.unsqueeze(0).contiguous()


class _LongRFAudioVAE(_FiniteRFConvAudioVAE):
    """Synthetic Audio VAE with half_rf=48 (> default 40-tick halo) to exercise interior Hann seam smoothing."""

    def __init__(self):
        super().__init__(channels_last=True, stereo=True, sample_rate=32000, hop=800, half_rf=48)


class VAEStreamingFusionTest(unittest.TestCase):
    def test_1_chunk_3_chunk_and_10_chunk_1700_plus_frames_and_audio_alignment(self):
        gen = torch.Generator().manual_seed(20261225)
        sr = 32000

        cases = [
            # (label, total_frames, chunk_frames, audio_core_ticks, expected_video_calls)
            ("1_chunk_single_pass", 73, 73, 256, 1),          # 17*4 + 5 = 73f (22 tokens) -> single pass
            ("3_chunk_medium", 124, 73, 96, 3),               # 17*7 + 5 = 124f (37 tokens) -> exact 3 chunks
            ("10_chunk_ultra_long", 1739, 209, 288, 10),      # 17*102 + 5 = 1,739f (512 tokens) -> exact 10 chunks
            ("default_73f_on_1705f", 1705, 73, 256, 49),      # 17*100 + 5 = 1,705f (502 tokens) -> 49 chunks
        ]

        for label, target_frames, chunk_frames, audio_core, expected_calls in cases:
            with self.subTest(case=label, target_frames=target_frames):
                self.assertEqual((target_frames - 5) % 17, 0)
                tok_len = timing.tokens_for_frames(target_frames)
                tick_len = timing.ticks_for_frames(target_frames)
                z_v = torch.randn((1, 24, tok_len, 2, 2), generator=gen)
                z_a = torch.randn((1, 32, 2, tick_len), generator=gen) * 0.5

                v_vae = _LinearCausalFIR3DVAE(spatial_scale=4, tap_count=12)
                a_vae = _FiniteRFConvAudioVAE(channels_last=True, half_rf=31)

                # Decode video via iter_video_vae_chunks (routes to vae_streaming_fusion)
                mode, v_iter = continuous_decode.iter_video_vae_chunks(
                    v_vae,
                    z_v,
                    vae_streaming="auto",
                    chunk_frames=chunk_frames,
                    halo_frames=17,
                    overlap_frames=17,
                )
                self.assertEqual(mode, "vae_chunked")
                frames_out = torch.cat(list(v_iter), dim=0)
                self.assertEqual(int(frames_out.shape[0]), target_frames)
                self.assertEqual(len(v_vae.calls), expected_calls)
                # Every sub-window call must lie strictly on H3's Phase-0 `5m + 2` token grid!
                for call_tok in v_vae.calls:
                    self.assertEqual((call_tok - 2) % 5, 0, f"Window token count {call_tok} is not 5m + 2")

                # When sequence fits inside chunk_frames (1-chunk case), output must be bit-identical to vae.decode!
                if expected_calls == 1:
                    direct_vae = _LinearCausalFIR3DVAE(spatial_scale=4, tap_count=12)
                    direct_out = direct_vae.decode(z_v)[0]
                    self.assertTrue(torch.equal(frames_out, direct_out))

                # Decode & fit audio samples to exact video frame clock
                raw_wave, out_sr = vae_streaming_fusion.decode_audio_halo_streaming(
                    a_vae, z_a, core_ticks=audio_core, halo_ticks=40, normalize="raw"
                )
                self.assertEqual(out_sr, sr)
                self.assertEqual(int(raw_wave.shape[-1]), tick_len * 800)
                want_samples = timing.sample_at_frame(target_frames, sr)
                fitted_wave = audio_halo.fit_audio_samples(raw_wave, want_samples, sr, tolerance_samples=800)
                self.assertEqual(tuple(fitted_wave.shape), (2, want_samples))

    def test_causal_stateful_3d_vae_warm_halo_hann_reduces_boundary_error_over_95_pct_below_1e_4(self):
        gen = torch.Generator().manual_seed(314159)
        total_frames = 362  # 17 * 21 + 5 -> 107 tokens
        tok_len = timing.tokens_for_frames(total_frames)
        # Smoothly varying + structured latent sequence with non-zero energy so cold-start jumps are pronounced
        t_axis = torch.linspace(0.0, 6.0 * math.pi, tok_len).view(1, 1, tok_len, 1, 1)
        z = 0.8 * torch.sin(t_axis) + 0.35 * torch.randn((1, 24, tok_len, 2, 3), generator=gen)

        # 1. Linear causal FIR 3D-VAE mock (16-frame memory <= 17f warm-up halo)
        ref_fir = _LinearCausalFIR3DVAE(spatial_scale=4, tap_count=16).decode(z)[0]

        disjoint_vae = _LinearCausalFIR3DVAE(spatial_scale=4, tap_count=16)
        disjoint_out = torch.cat(
            list(
                vae_streaming_fusion.iter_causal_vae_overlap_add(
                    disjoint_vae, z, chunk_frames=73, halo_frames=0, overlap_frames=0, streaming_mode="overlap_add"
                )
            ),
            dim=0,
        )

        fused_vae = _LinearCausalFIR3DVAE(spatial_scale=4, tap_count=16)
        fused_out = torch.cat(
            list(
                vae_streaming_fusion.iter_causal_vae_overlap_add(
                    fused_vae, z, chunk_frames=73, halo_frames=17, overlap_frames=17, streaming_mode="overlap_add"
                )
            ),
            dim=0,
        )

        self.assertEqual(disjoint_out.shape, ref_fir.shape)
        self.assertEqual(fused_out.shape, ref_fir.shape)
        self.assertGreaterEqual(len(fused_vae.calls), 8)

        # Measure max frame error and chunk-boundary step jump error (|d(out) - d(ref)| across consecutive frames)
        disjoint_max_err = float((disjoint_out - ref_fir).abs().max())
        fused_max_err = float((fused_out - ref_fir).abs().max())
        disjoint_step_err = float(((disjoint_out[1:] - disjoint_out[:-1]) - (ref_fir[1:] - ref_fir[:-1])).abs().max())
        fused_step_err = float(((fused_out[1:] - fused_out[:-1]) - (ref_fir[1:] - ref_fir[:-1])).abs().max())

        self.assertGreater(disjoint_max_err, 0.15)
        self.assertGreater(disjoint_step_err, 0.05)
        self.assertLess(fused_max_err, 1e-4)
        self.assertLess(fused_step_err, 1e-4)
        self.assertLess(fused_step_err / disjoint_step_err, 0.01)  # > 99% reduction (>> 95%)

        # 2. Infinite-horizon cascaded leaky IIR (MemBlock-style) causal 3D-VAE mock
        ref_iir = _StatefulMemBlockIIR3DVAE(pole=0.45, stages=2, spatial_scale=4).decode(z)[0]
        disjoint_iir = torch.cat(
            list(
                vae_streaming_fusion.iter_causal_vae_overlap_add(
                    _StatefulMemBlockIIR3DVAE(pole=0.45, stages=2, spatial_scale=4),
                    z,
                    chunk_frames=73,
                    halo_frames=0,
                    overlap_frames=0,
                    streaming_mode="overlap_add",
                )
            ),
            dim=0,
        )
        fused_iir = torch.cat(
            list(
                vae_streaming_fusion.iter_causal_vae_overlap_add(
                    _StatefulMemBlockIIR3DVAE(pole=0.45, stages=2, spatial_scale=4),
                    z,
                    chunk_frames=73,
                    halo_frames=17,
                    overlap_frames=17,
                    streaming_mode="overlap_add",
                )
            ),
            dim=0,
        )
        iir_disjoint_step = float(((disjoint_iir[1:] - disjoint_iir[:-1]) - (ref_iir[1:] - ref_iir[:-1])).abs().max())
        iir_fused_step = float(((fused_iir[1:] - fused_iir[:-1]) - (ref_iir[1:] - ref_iir[:-1])).abs().max())
        self.assertGreater(iir_disjoint_step, 0.05)
        self.assertLess(iir_fused_step, 1e-4)
        self.assertLess(iir_fused_step / iir_disjoint_step, 0.01)  # > 99% reduction

    def test_o1_bounded_peak_chunk_tensor_size_independent_of_total_film_length(self):
        gen = torch.Generator().manual_seed(271828)
        peak_v_tokens = []
        peak_v_frames = []
        peak_a_ticks = []

        for total_frames in (158, 515, 2045):  # up to 2,045 frames (602 tokens, 85.2 s)
            v_tok = timing.tokens_for_frames(total_frames)
            a_ticks = timing.ticks_for_frames(total_frames)
            z_v = torch.randn((1, 24, v_tok, 2, 2), generator=gen)
            z_a = torch.randn((1, 32, 2, a_ticks), generator=gen) * 0.4

            v_vae = _LinearCausalFIR3DVAE(spatial_scale=2, tap_count=8)
            a_vae = _FiniteRFConvAudioVAE(channels_last=True, half_rf=31)

            count_f = 0
            for chunk in vae_streaming_fusion.iter_causal_vae_overlap_add(
                v_vae, z_v, chunk_frames=73, halo_frames=17, overlap_frames=17, streaming_mode="auto"
            ):
                self.assertLessEqual(int(chunk.shape[0]), 73)
                count_f += int(chunk.shape[0])
            self.assertEqual(count_f, total_frames)

            _, a_iter = vae_streaming_fusion.iter_audio_halo_chunks(
                a_vae, z_a, core_ticks=256, halo_ticks=40
            )
            count_s = sum(int(c.shape[-1]) for c in a_iter)
            self.assertEqual(count_s, a_ticks * 800)

            peak_v_tokens.append(v_vae.max_input_tokens)
            peak_v_frames.append(v_vae.max_output_frames)
            peak_a_ticks.append(max(a_vae.calls))

        # Peak decoded window is strictly O(W_chunk): 22 tokens (73 frames) and <= 336 audio ticks for all T!
        self.assertEqual(peak_v_tokens, [22, 22, 22])
        self.assertEqual(peak_v_frames, [73, 73, 73])
        self.assertTrue(all(t <= 256 + 2 * 40 for t in peak_a_ticks))
        self.assertEqual(peak_a_ticks[1], peak_a_ticks[2])

    def test_seam_phase_matched_chromatic_dc_equalizer_preserves_detail_fades_and_strobes(self):
        gen = torch.Generator().manual_seed(404)
        h, w = 4, 6
        t_clip = timing.tokens_for_frames(73)  # 22 tokens
        ctx_frames = 22
        ctx_tok = timing.tokens_for_frames(ctx_frames)  # 7 tokens

        # Build high-frequency spatial texture + random orthogonal 24-ch detail
        yy = torch.arange(h, dtype=torch.float32).view(1, 1, 1, h, 1)
        xx = torch.arange(w, dtype=torch.float32).view(1, 1, 1, 1, w)
        checker = (((yy + xx) % 2) * 2.0 - 1.0) * 0.65
        base = torch.randn((1, 24, 1, h, w), generator=gen) * 0.25 + checker

        v1 = base.repeat(1, 1, t_clip, 1, 1)
        # Give Phase-0 tokens (`t % 5 == 0`) a distinct baseline offset from Phase-1..4 tokens (`t % 5 != 0`)
        p0_shift = vae_streaming_fusion._rgb_delta_to_latent_offset(
            torch.tensor([0.14, -0.09, 0.11]), device=v1.device, dtype=v1.dtype
        )
        for t in range(t_clip):
            if t % 5 == 0:
                v1[:, :, t : t + 1] = v1[:, :, t : t + 1] + p0_shift

        # Clip 2 carries v1's last 7 tokens, then suffers an artificial sub-1-luma/chroma DC step on generated tokens!
        v2 = base.repeat(1, 1, t_clip, 1, 1)
        for t in range(t_clip):
            # Note: in stitched coordinates, v2[:, :, ctx_tok + u] lands at global token 22 + u,
            # which has the EXACT SAME modulo-5 phase as local token ctx_tok + u (since 22 % 5 == 7 % 5 == 2)!
            if t % 5 == 0:
                v2[:, :, t : t + 1] = v2[:, :, t : t + 1] + p0_shift
        v2[:, :, :ctx_tok] = v1[:, :, -ctx_tok:]

        step_np0 = torch.tensor([0.045, 0.032, -0.028])  # ~2% RGB luma/chroma flash
        step_p0 = torch.tensor([-0.038, 0.025, 0.040])   # distinct Phase-0 step
        dz_np0 = vae_streaming_fusion._rgb_delta_to_latent_offset(step_np0, device=v2.device, dtype=v2.dtype)
        dz_p0 = vae_streaming_fusion._rgb_delta_to_latent_offset(step_p0, device=v2.device, dtype=v2.dtype)
        for t in range(ctx_tok, t_clip):
            v2[:, :, t : t + 1] = v2[:, :, t : t + 1] + (dz_p0 if (t % 5 == 0) else dz_np0)

        parts = [(v1, None, 0), (v2, None, ctx_frames)]

        # 1. Default seam_continuity=0.0 is 100% bit-identical to raw latents.stitch_scene_latents
        raw_stitched, _, _ = latents.stitch_scene_latents(parts)
        off_stitched, _, off_stats = vae_streaming_fusion.stitch_and_equalize_scene_latents(parts, seam_continuity=0.0)
        self.assertEqual(off_stats["equalized_seams"], 0)
        self.assertTrue(torch.equal(raw_stitched, off_stitched))

        # 2. seam_continuity=1.0 eliminates the cross-seam DC step on BOTH phase classes while keeping sharp detail
        eq_stitched, _, eq_stats = vae_streaming_fusion.stitch_and_equalize_scene_latents(
            parts, seam_continuity=1.0, feather_tokens=4
        )
        self.assertEqual(eq_stats["equalized_seams"], 1)

        raw_dc = vae_streaming_fusion._project_token_dc_rgb(raw_stitched)
        eq_dc = vae_streaming_fusion._project_token_dc_rgb(eq_stitched)

        # Seam token S_1 = 22: non-Phase-0 pair is (21 -> 22); Phase-0 pair is (20 -> 25)
        raw_jump_np0 = float((raw_dc[22] - raw_dc[21]).norm())
        eq_jump_np0 = float((eq_dc[22] - eq_dc[21]).norm())
        raw_jump_p0 = float((raw_dc[25] - raw_dc[20]).norm())
        eq_jump_p0 = float((eq_dc[25] - eq_dc[20]).norm())

        self.assertGreater(raw_jump_np0, 0.05)
        self.assertLess(eq_jump_np0, 1e-5)
        self.assertGreater(raw_jump_p0, 0.05)
        self.assertLess(eq_jump_p0, 1e-5)

        # Spatial gradients (all sharp edges/textures) must be preserved to floating-point precision (< 1e-6)!
        gx_raw = raw_stitched[..., :, 1:] - raw_stitched[..., :, :-1]
        gx_eq = eq_stitched[..., :, 1:] - eq_stitched[..., :, :-1]
        gy_raw = raw_stitched[..., 1:, :] - raw_stitched[..., :-1, :]
        gy_eq = eq_stitched[..., 1:, :] - eq_stitched[..., :-1, :]
        self.assertLess(float((gx_eq - gx_raw).abs().max()), 1e-6)
        self.assertLess(float((gy_eq - gy_raw).abs().max()), 1e-6)

        # Orthogonal 21-dimensional subspace ker(A^T) must be 100% invariant (< 1e-6)!
        a_mat = vae_streaming_fusion._H3_LATENT_RGB_FACTORS
        p_mat = vae_streaming_fusion._H3_RGB_EXACT_PINV
        proj_orth = torch.eye(24) - (a_mat @ p_mat)  # Projects onto ker(A^T)
        diff_lat = (eq_stitched - raw_stitched)[0].reshape(24, -1)
        self.assertLess(float((proj_orth @ diff_lat).abs().max()), 1e-6)

        # 3. Genuine smooth linear fade-in across the seam must NOT be flattened (minmod slope preservation)
        fade_total = t_clip + (t_clip - ctx_tok)  # 37 tokens
        fade_full = base.repeat(1, 1, fade_total, 1, 1)
        for t in range(fade_total):
            ramp_rgb = torch.tensor([0.008 * t, 0.006 * t, 0.004 * t])
            fade_full[:, :, t : t + 1] = fade_full[:, :, t : t + 1] + vae_streaming_fusion._rgb_delta_to_latent_offset(
                ramp_rgb, device=fade_full.device, dtype=fade_full.dtype
            )
        f1 = fade_full[:, :, :t_clip].clone()
        f2 = fade_full[:, :, t_clip - ctx_tok :].clone()
        fade_eq, _, fade_stats = vae_streaming_fusion.stitch_and_equalize_scene_latents(
            [(f1, None, 0), (f2, None, ctx_frames)], seam_continuity=1.0
        )
        self.assertEqual(fade_stats["equalized_seams"], 0)
        self.assertLess(float((fade_eq - fade_full).abs().max()), 1e-6)

        # 4. Large intentional strobe/flash exceeding safety gate (>= 0.30) is left untouched
        v2_strobe = v1.clone()
        big_flash = vae_streaming_fusion._rgb_delta_to_latent_offset(
            torch.tensor([0.35, 0.35, 0.35]), device=v1.device, dtype=v1.dtype
        )
        v2_strobe[:, :, ctx_tok:] = v2_strobe[:, :, ctx_tok:] + big_flash
        strobe_raw, _, _ = latents.stitch_scene_latents([(v1, None, 0), (v2_strobe, None, ctx_frames)])
        strobe_eq, _, strobe_stats = vae_streaming_fusion.stitch_and_equalize_scene_latents(
            [(v1, None, 0), (v2_strobe, None, ctx_frames)], seam_continuity=1.0
        )
        self.assertEqual(strobe_stats["equalized_seams"], 0)
        self.assertTrue(torch.equal(strobe_raw, strobe_eq))

    def test_streaming_audio_halo_interior_hann_guard_eliminates_long_rf_boundary_click(self):
        gen = torch.Generator().manual_seed(808)
        # 600 ticks = 15.0 s (> 2 chunks at core_ticks=256)
        z_a = torch.randn((1, 32, 2, 600), generator=gen) * 0.65

        # 1. Standard 31-tick half-RF matches unchunked reference < 1e-5
        std_vae = _FiniteRFConvAudioVAE(channels_last=True, half_rf=31)
        ref_std = std_vae.decode(z_a).movedim(-1, 1)[0, :2]
        std_vae.calls.clear()
        stream_std, sr = vae_streaming_fusion.decode_audio_halo_streaming(
            std_vae, z_a, core_ticks=128, halo_ticks=40, normalize="raw"
        )
        self.assertEqual(sr, 32000)
        self.assertEqual(len(std_vae.calls), 5)
        self.assertLessEqual(max(std_vae.calls), 128 + 80)
        self.assertLess(float((stream_std - ref_std).abs().max()), 1e-5)

        # 2. Deeper 48-tick half-RF (> 40-tick halo): hard overlap-discard has a 1-sample step click at chunk borders,
        # whereas decode_audio_halo_streaming's interior Hann guard spreads any outer-RF mismatch smoothly over 1,600 samples!
        long_vae = _LongRFAudioVAE()
        # Smooth interior [85:171] with outer-RF context past +/-40 ticks so chunk 0 (s1=168) & chunk 1 (s0=88) see opposite tails
        z_step = torch.zeros((1, 32, 2, 600), dtype=torch.float32)
        z_step[..., :85] = -0.9
        z_step[..., 171:] = 0.9
        ref_long = long_vae.decode(z_step).movedim(-1, 1)[0, :2]
        hard_out, _ = audio_halo.decode_audio_halo(long_vae, z_step, core_ticks=128, halo_ticks=40, normalize="raw")
        hann_out, _ = vae_streaming_fusion.decode_audio_halo_streaming(
            long_vae, z_step, core_ticks=128, halo_ticks=40, normalize="raw"
        )
        b_sample = 128 * 800
        hard_click = float(((hard_out[:, b_sample] - hard_out[:, b_sample - 1]) - (ref_long[:, b_sample] - ref_long[:, b_sample - 1])).abs().max())
        hann_click = float(((hann_out[:, b_sample] - hann_out[:, b_sample - 1]) - (ref_long[:, b_sample] - ref_long[:, b_sample - 1])).abs().max())
        self.assertGreater(hard_click, 1e-2)
        self.assertLess(hann_click, hard_click * 0.05)

    def test_context_av_decode_and_export_continuous_latent_causal_vae_and_schemas(self):
        # 1. Verify backward-compatible node schemas preserve all original input orderings & defaults
        exp_inputs = [inp.id for inp in continuous_decode.H3C_ExportContinuousLatent.define_schema().inputs]
        self.assertEqual(
            exp_inputs[:12],
            [
                "name", "vae", "audio_vae", "crf", "codec", "audio_normalize",
                "first_segment", "last_segment", "output_suffix",
                "audio_core_ticks", "audio_halo_ticks", "loop_trim",
            ],
        )
        self.assertEqual(
            exp_inputs[12:20],
            [
                "container", "audio_format", "vae_calibrator_strength",
                "vae_streaming", "vae_chunk_frames", "vae_halo_frames", "vae_overlap_frames",
                "seam_continuity",
            ],
        )
        self.assertEqual(
            exp_inputs[20:],
            [
                "profile", "video_bitrate", "audio_bitrate",
                "loudness_preset", "loudness_target_lufs",
                "audio_routing", "generated_gain_db", "soundtrack_gain_db", "audio_clip_protection",
                "export_stems", "stem_format",
                "export_subtitles", "subtitle_format", "subtitle_source",
                "subtitle_include_speakers", "burn_in_captions",
                "in_frame", "out_frame",
            ],
        )

        ctx_inputs = [inp.id for inp in continuous_decode.H3C_ContextAVDecode.define_schema().inputs]
        self.assertEqual(
            ctx_inputs[:8],
            ["samples", "vae", "audio_vae", "segment", "audio_normalize", "halo_ticks", "core_ticks", "video_output"],
        )
        self.assertEqual(
            ctx_inputs[8:],
            ["vae_calibrator_strength", "vae_streaming", "vae_chunk_frames", "vae_halo_frames", "vae_overlap_frames"],
        )

        # 2. Verify H3C_ContextAVDecode warms causal stateful 3D-VAE from prev_video in both full_clip & new_frames_only
        gen = torch.Generator().manual_seed(909)
        prev_v = torch.randn((1, 24, timing.tokens_for_frames(90), 2, 2), generator=gen)
        prev_a = torch.randn((1, 32, 2, timing.ticks_for_frames(90)), generator=gen) * 0.4
        cur_v = torch.randn((1, 24, timing.tokens_for_frames(124), 2, 2), generator=gen)
        cur_a = torch.randn((1, 32, 2, timing.ticks_for_frames(124)), generator=gen) * 0.4
        ctx_tok = timing.tokens_for_frames(39)
        ctx_ticks = timing.ticks_for_frames(39)
        cur_v[:, :, :ctx_tok] = prev_v[:, :, -ctx_tok:]
        cur_a[..., :ctx_ticks] = prev_a[..., -ctx_ticks:]

        stitched_v = torch.cat([prev_v, cur_v[:, :, ctx_tok:]], dim=2)
        ref_stitched = _LinearCausalFIR3DVAE(spatial_scale=4, tap_count=16).decode(stitched_v)[0]
        # Clip 2 occupies frames [90 - 39 : 90 - 39 + 124) = [51 : 175), new frames = [90 : 175)
        ref_full_clip2 = ref_stitched[51:175]
        ref_new_clip2 = ref_stitched[90:175]

        seq = nodes.SequenceRef("seq", "/tmp/seq", 2, {"index": 1, "frames": 90}, prev_v, prev_a)
        seg = nodes.SegmentPlan(seq, 39, ctx_ticks, 124, (2, 2), cur_v[:, :, :ctx_tok], cur_a[..., :ctx_ticks])
        samples = {"samples": comfy.nested_tensor.NestedTensor((cur_v, cur_a))}

        imgs_full, _, info_full = continuous_decode.decode_context_av(
            samples,
            _LinearCausalFIR3DVAE(spatial_scale=4, tap_count=16),
            segment=seg,
            video_output="full_clip",
            vae_streaming="auto",
            vae_chunk_frames=73,
            vae_halo_frames=17,
            vae_overlap_frames=17,
        )
        self.assertEqual(int(imgs_full.shape[0]), 124)
        self.assertIn("prev warm-up", info_full)
        self.assertLess(float((imgs_full - ref_full_clip2).abs().max()), 1e-5)

        imgs_new, _, info_new = continuous_decode.decode_context_av(
            samples,
            _LinearCausalFIR3DVAE(spatial_scale=4, tap_count=16),
            segment=seg,
            video_output="new_frames_only",
            vae_streaming="auto",
            vae_chunk_frames=73,
            vae_halo_frames=17,
            vae_overlap_frames=17,
        )
        self.assertEqual(int(imgs_new.shape[0]), 124 - 39)
        self.assertIn("skipped 1 carried chunk", info_new)
        self.assertLess(float((imgs_new - ref_new_clip2).abs().max()), 1e-5)

        # 3. End-to-end export_continuous_latent with seam_continuity + 2x spatial upscaling causal VAE
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "fused_seq")
            os.makedirs(folder, exist_ok=True)
            e1 = {
                "index": 1, "stem": "seg_0001", "frames": 90, "context_frames": 0, "carried_audio": False,
                "latent_width": 32, "latent_height": 32, "audio_sample_rate": 32000, "created": "2026-12-25T10:00:01",
            }
            e2 = {
                "index": 2, "stem": "seg_0002", "frames": 124, "context_frames": 39, "carried_audio": True,
                "carried_from": "2026-12-25T10:00:01", "latent_width": 32, "latent_height": 32,
                "audio_sample_rate": 32000, "created": "2026-12-25T10:00:02",
            }
            # Build a continuous Clip 2 body continuing smoothly from prev_v's tail + a sub-1-luma/chroma DC step
            cur_v_shifted = torch.zeros_like(cur_v)
            cur_v_shifted[:, :, :ctx_tok] = prev_v[:, :, -ctx_tok:]
            tail_anchor = prev_v[:, :, -1:]
            # Preserve Phase-0 vs Phase-1..4 baseline while adding realistic local detail + seam DC step
            for u in range(ctx_tok, int(cur_v.shape[2])):
                global_t = int(prev_v.shape[2]) + (u - ctx_tok)
                src_ref = prev_v[:, :, -2:-1] if (global_t % 5 == 0) else tail_anchor
                detail_zero_dc = (cur_v[:, :, u : u + 1] - cur_v[:, :, u : u + 1].mean(dim=(-2, -1), keepdim=True)) * 0.15
                cur_v_shifted[:, :, u : u + 1] = src_ref + detail_zero_dc
            cur_v_shifted[:, :, ctx_tok:] += vae_streaming_fusion._rgb_delta_to_latent_offset(
                torch.tensor([0.04, 0.03, -0.02]), device=cur_v.device, dtype=cur_v.dtype
            )
            store.save_segment(folder, e1, prev_v, prev_a, None)
            store.save_segment(folder, e2, cur_v_shifted, cur_a, None)
            store.write_manifest(folder, {"segments": [e1, e2]})

            # 32x spatial scale (2x detail upscaling VAE on 2x2 latent -> 64x64 MP4!)
            x2_vae = _LinearCausalFIR3DVAE(spatial_scale=32, tap_count=16)
            aud_vae = _FiniteRFConvAudioVAE(channels_last=True, half_rf=31)
            out_mp4, export_info = continuous_decode.export_continuous_latent(
                folder,
                "fused_seq",
                x2_vae,
                audio_vae=aud_vae,
                vae_streaming="overlap_add",
                vae_chunk_frames=73,
                vae_halo_frames=17,
                vae_overlap_frames=17,
                seam_continuity=0.85,
            )
            self.assertTrue(os.path.isfile(out_mp4))
            self.assertIn("vae_overlap_add", export_info)
            self.assertIn("1 chroma-equalized", export_info)
            with av.open(out_mp4) as container:
                vs = container.streams.video[0]
                self.assertEqual((vs.width, vs.height), (64, 64))
                decoded_count = sum(1 for _ in container.decode(video=0))
                self.assertEqual(decoded_count, 90 + (124 - 39))

    def test_real_comfy_taehv_h3_memblock_streaming_and_awkward_tail_edges(self):
        from comfy.taesd.taehv import TAEHV

        gen = torch.Generator().manual_seed(161803)
        taehv = TAEHV(latent_channels=24)
        for p in taehv.parameters():
            if p.ndim >= 2:
                torch.nn.init.normal_(p, mean=0.0, std=0.06, generator=gen)
            else:
                torch.nn.init.constant_(p, 0.01)
        taehv.eval()

        # TAEHV.decode returns [B, 3, F, H*16, W*16]; test at tiny 1x1 latent (16x16 px) across 158f (47 tokens)
        z = torch.randn((1, 24, timing.tokens_for_frames(158), 1, 1), generator=gen)
        with torch.no_grad():
            ref_tae = taehv.decode(z).detach()[0, :3].permute(1, 2, 3, 0).float().cpu()  # [158, 16, 16, 3]

        disjoint_tae = torch.cat(
            list(
                vae_streaming_fusion.iter_causal_vae_overlap_add(
                    taehv, z, chunk_frames=73, halo_frames=0, overlap_frames=0, streaming_mode="overlap_add"
                )
            ),
            dim=0,
        )
        fused_tae = torch.cat(
            list(
                vae_streaming_fusion.iter_causal_vae_overlap_add(
                    taehv, z, chunk_frames=73, halo_frames=17, overlap_frames=17, streaming_mode="auto"
                )
            ),
            dim=0,
        )
        self.assertEqual(tuple(ref_tae.shape), (158, 16, 16, 3))
        self.assertEqual(disjoint_tae.shape, ref_tae.shape)
        self.assertEqual(fused_tae.shape, ref_tae.shape)

        disjoint_err = float((disjoint_tae - ref_tae).abs().max())
        fused_err = float((fused_tae - ref_tae).abs().max())
        self.assertGreater(disjoint_err, 0.5)
        self.assertLess(fused_err, 1e-6)  # Exact convergence of TAEHV's 5.25-token 9-MemBlock causal RF!

        # Also verify fp16 and bf16 dtype preservation in stitch_and_equalize_scene_latents
        for half_dt in (torch.float16, torch.bfloat16):
            p1 = torch.zeros((1, 24, 22, 2, 2), dtype=half_dt)
            p2 = vae_streaming_fusion._rgb_delta_to_latent_offset(
                torch.tensor([0.05, -0.03, 0.02]), device=p1.device, dtype=half_dt
            ).expand(1, 24, 22, 2, 2).clone()
            p2[:, :, :7] = 0.0
            eq_half, _, eq_half_stats = vae_streaming_fusion.stitch_and_equalize_scene_latents(
                [(p1, None, 0), (p2, None, 22)], seam_continuity=0.8
            )
            self.assertEqual(eq_half.dtype, half_dt)
            self.assertEqual(eq_half_stats["equalized_seams"], 1)

        # Also test [B, C, F, 4, 4] tiny spatial shape disambiguation (where W == 4)
        raw_bcfhw = torch.ones((1, 3, 22, 4, 4), dtype=torch.float32)
        norm_px = vae_streaming_fusion._normalize_decoded_video_chunk(raw_bcfhw, expected_frames=22)
        self.assertEqual(tuple(norm_px.shape), (22, 4, 4, 3))

        # Test awkward 1-tick final tail chunk (257 ticks = 256 + 1) in decode_audio_halo_streaming
        a_vae = _FiniteRFConvAudioVAE(channels_last=True, half_rf=31)
        z_a257 = torch.randn((1, 32, 2, 257), generator=gen) * 0.5
        ref_a257 = a_vae.decode(z_a257).movedim(-1, 1)[0, :2]
        stream_a257, sr257 = vae_streaming_fusion.decode_audio_halo_streaming(
            a_vae, z_a257, core_ticks=256, halo_ticks=40, normalize="raw"
        )
        self.assertEqual(sr257, 32000)
        self.assertEqual(tuple(stream_a257.shape), (2, 257 * 800))
        self.assertLess(float((stream_a257 - ref_a257).abs().max()), 1e-5)

        # Test diverged carried-overlap micro-feather in stitch_and_equalize_scene_latents
        v_base1 = torch.zeros((1, 24, 22, 2, 2), dtype=torch.float32)
        v_base2 = torch.zeros((1, 24, 22, 2, 2), dtype=torch.float32)
        v_base2[:, :, :7] = 0.08  # Slight context-noise divergence on carried prefix, zero DC step after
        v_base2[:, :, 7:] = 0.08
        st_feathered, _, st_stats = vae_streaming_fusion.stitch_and_equalize_scene_latents(
            [(v_base1, None, 0), (v_base2, None, 22)], seam_continuity=1.0, feather_tokens=4
        )
        self.assertEqual(st_stats["equalized_seams"], 1)
        self.assertEqual(int(st_feathered.shape[2]), 22 + 15)


if __name__ == "__main__":
    unittest.main()
