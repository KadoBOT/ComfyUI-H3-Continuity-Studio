"""Unit tests for warm-halo off-grid latent slicing, paired VAE round-trip bias cancellation,
and 17f zero-VAE carry window snapping (`h3_continuity.latent_handover` & `h3_continuity.latents`)."""

from __future__ import annotations

import unittest

import torch
import torch.nn.functional as F

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import latent_handover, latents, timing  # noqa: E402


class BiasedCausalMockVAE:
    """Deterministic mock H3 Video VAE modeling both causal ViT3DDecoder frame-0 cold-start transients
    and systematic round-trip channel luma/phase drift + 3D spatial contrast attenuation.

    Ground-truth latent `[1, 24, T_tok, H, W]` maps linearly to `[F, H*16, W*16, 3]` RGB frames via 3 orthogonal
    channel groups (0..7 -> R, 8..15 -> G, 16..23 -> B) so round-trip fidelity can be measured directly in
    24-channel H3 latent space.
    """

    def __init__(
        self,
        *,
        cold_start_dip: float = -0.14,
        channel_bias: float = -0.18,
        phase0_bias: float = 0.09,
        other_phase_bias: float = -0.02,
        radial_bias_strength: float = -0.06,
        ac_attenuation: float = 0.84,
    ):
        self.first_stage_model = object()  # Marks this as a real video VAE for `latents.window`
        self.cold_start_dip = float(cold_start_dip)
        self.channel_bias = float(channel_bias)
        self.phase0_bias = float(phase0_bias)
        self.other_phase_bias = float(other_phase_bias)
        self.radial_bias_strength = float(radial_bias_strength)
        self.ac_attenuation = float(ac_attenuation)
        self.decode_calls: list[int] = []
        self.encode_calls: list[int] = []

    def decode(self, z: torch.Tensor) -> torch.Tensor:
        z = z[:1].float()
        _, _, t_tok, h_lat, w_lat = z.shape
        self.decode_calls.append(int(t_tok))

        # Project 3 groups of 8 latent channels to RGB `[T_tok, H_lat, W_lat, 3]`
        r = z[0, 0:8].mean(dim=0)
        g = z[0, 8:16].mean(dim=0)
        b = z[0, 16:24].mean(dim=0)
        rgb_tok = torch.stack([r, g, b], dim=-1)  # [T_tok, H_lat, W_lat, 3]

        frames = []
        for tok in range(t_tok):
            span = timing.FRAME_PER_TOKEN[tok % 5]
            next_rgb = rgb_tok[min(tok + 1, t_tok - 1)]
            for step in range(span):
                alpha = step / float(max(span, 1))
                frame_lat = (1.0 - alpha) * rgb_tok[tok] + alpha * next_rgb
                frames.append(frame_lat)
        vid_low = torch.stack(frames, dim=0)  # [F, H_lat, W_lat, 3]

        # Causal decoder frame-0 cold-start transient across the first chunk (frames 0..16):
        # Warmed frames (f >= 17) have settled attention state and zero cold-start transient.
        f_total = vid_low.shape[0]
        f_idx = torch.arange(f_total, dtype=torch.float32)
        cold_env = torch.where(f_idx < 17, torch.exp(-f_idx / 5.0), torch.zeros_like(f_idx))
        vid_low = vid_low + (self.cold_start_dip * cold_env).view(-1, 1, 1, 1)

        # Mild spatial blur in pixel decode (attenuates high-frequency AC contrast)
        vid_chw = vid_low.permute(0, 3, 1, 2)
        blurred = F.avg_pool2d(F.pad(vid_chw, (1, 1, 1, 1), mode="reflect"), kernel_size=3, stride=1)
        vid_low = torch.lerp(blurred, vid_chw, self.ac_attenuation).permute(0, 2, 3, 1)

        # Upsample 16x to pixel dimensions `[1, F, H*16, W*16, 3]`
        px = vid_low.repeat_interleave(16, dim=1).repeat_interleave(16, dim=2)
        return px.unsqueeze(0)

    def encode(self, pixels: torch.Tensor) -> torch.Tensor:
        if pixels.ndim == 5:
            pixels = pixels[0]
        pixels = pixels[..., :3].float()
        f_total, h_px, w_px, _ = pixels.shape
        self.encode_calls.append(int(f_total))
        h_lat, w_lat = h_px // 16, w_px // 16
        low = pixels.reshape(f_total, h_lat, 16, w_lat, 16, 3).mean(dim=(2, 4))  # [F, H_lat, W_lat, 3]

        tok_count = timing.tokens_for_frames(f_total)
        out = torch.zeros((1, 24, tok_count, h_lat, w_lat), dtype=torch.float32)

        # Subtle radial corner darkening bias introduced by encoder normalization
        yy, xx = torch.meshgrid(
            torch.linspace(-1.0, 1.0, h_lat),
            torch.linspace(-1.0, 1.0, w_lat),
            indexing="ij",
        )
        radial_bias = self.radial_bias_strength * (xx.square() + yy.square())

        cursor = 0
        for tok in range(tok_count):
            span = timing.FRAME_PER_TOKEN[tok % 5]
            chunk_rgb = low[cursor : cursor + span].mean(dim=0)  # [H_lat, W_lat, 3]
            cursor += span

            # Systematic contrast compression + channel bias + H3 phase-0 offset
            mean_rgb = chunk_rgb.mean(dim=(0, 1), keepdim=True)
            compressed = mean_rgb + self.ac_attenuation * (chunk_rgb - mean_rgb)
            p_bias = self.phase0_bias if (tok % 5 == 0) else self.other_phase_bias

            out[0, 0:8, tok] = (compressed[..., 0] + self.channel_bias + p_bias + radial_bias).unsqueeze(0).expand(8, -1, -1)
            out[0, 8:16, tok] = (compressed[..., 1] - 0.5 * self.channel_bias + p_bias + radial_bias).unsqueeze(0).expand(8, -1, -1)
            out[0, 16:24, tok] = (compressed[..., 2] + 0.7 * self.channel_bias + p_bias + radial_bias).unsqueeze(0).expand(8, -1, -1)
        return out


class LosslessMockVAE(BiasedCausalMockVAE):
    def __init__(self):
        super().__init__(
            cold_start_dip=0.0,
            channel_bias=0.0,
            phase0_bias=0.0,
            other_phase_bias=0.0,
            radial_bias_strength=0.0,
            ac_attenuation=1.0,
        )

    def decode(self, z: torch.Tensor) -> torch.Tensor:
        z = z[:1].float()
        _, _, t_tok, _, _ = z.shape
        self.decode_calls.append(int(t_tok))
        r = z[0, 0:8].mean(dim=0)
        g = z[0, 8:16].mean(dim=0)
        b = z[0, 16:24].mean(dim=0)
        rgb_tok = torch.stack([r, g, b], dim=-1)
        frames = []
        for tok in range(t_tok):
            span = timing.FRAME_PER_TOKEN[tok % 5]
            for _ in range(span):
                frames.append(rgb_tok[tok])
        vid_low = torch.stack(frames, dim=0)
        return vid_low.repeat_interleave(16, dim=1).repeat_interleave(16, dim=2).unsqueeze(0)


def _synthetic_scene_frames(total_frames: int, h_lat: int = 8, w_lat: int = 12) -> torch.Tensor:
    """Smoothly evolving spatial+temporal RGB field `[F, H_px, W_px, 3]` with rich high-frequency detail."""
    yy, xx = torch.meshgrid(
        torch.linspace(0.0, 1.0, h_lat),
        torch.linspace(0.0, 1.0, w_lat),
        indexing="ij",
    )
    checker = ((torch.arange(h_lat)[:, None] + torch.arange(w_lat)[None, :]) % 2).float() * 0.24 - 0.12
    frames = []
    for f in range(total_frames):
        t = f / float(max(total_frames - 1, 1))
        r = 0.55 + 0.25 * xx + 0.12 * torch.sin(torch.tensor(2.5 * t)) + checker
        g = 0.48 + 0.22 * yy - 0.08 * t - 0.7 * checker
        b = 0.42 + 0.18 * (1.0 - xx) + 0.10 * t + 0.5 * checker
        low = torch.stack([r, g, b], dim=-1)
        px = low.repeat_interleave(16, dim=0).repeat_interleave(16, dim=1)
        frames.append(px)
    return torch.stack(frames, dim=0)


def _oracle_latent_from_frames(frames_fhwc: torch.Tensor) -> torch.Tensor:
    """Ideal zero-bias latent encoding of `frames_fhwc` on H3's `(1, 4, 4, 4, 4)` grid."""
    oracle_vae = LosslessMockVAE()
    return oracle_vae.encode(frames_fhwc)


class ZeroVaeCarrySnapTest(unittest.TestCase):
    def test_snap_zero_vae_carry_window_exact_and_offgrid_modes(self):
        # 1. Already on-grid end_frame (90 = 5*17 + 5) -> exact zero-VAE slice at start_frame=51
        exact = latents.snap_zero_vae_carry_window(124, 39, end_frame=90)
        self.assertTrue(exact.is_exact)
        self.assertEqual(exact.start_frame, 51)
        self.assertEqual(exact.end_frame, 90)
        self.assertEqual(exact.context_frames, 39)
        self.assertEqual(exact.start_token, 15)
        self.assertEqual(exact.tokens, 12)
        self.assertEqual(exact.end_delta_frames, 0)

        # Verify latents.window executes with vae=None on every snapped result
        video = torch.randn(1, 24, timing.tokens_for_frames(124), 4, 4)
        audio = torch.randn(1, 32, 2, timing.ticks_for_frames(124))
        sliced_v, _ = latents.window(video, audio, exact.start_frame, exact.context_frames, vae=None)
        self.assertEqual(sliced_v.shape[2], 12)

        # 2. Off-grid trim_out=80 -> nearest 17M+5 is 73 (-7f), at_or_after is 90 (+10f)
        near = latent_handover.snap_zero_vae_carry_window(124, 39, end_frame=80, prefer="nearest")
        self.assertFalse(near.is_exact)
        self.assertEqual((near.start_frame, near.end_frame, near.end_delta_frames), (34, 73, -7))
        self.assertEqual(near.start_frame % 17, 0)
        sliced_near, _ = latents.window(video, audio, near.start_frame, near.context_frames, vae=None)
        self.assertTrue(torch.equal(sliced_near, video[:, :, 10:22]))

        after = latent_handover.snap_zero_vae_carry_window(124, 39, end_frame=80, prefer="at_or_after")
        self.assertEqual((after.start_frame, after.end_frame, after.end_delta_frames), (51, 90, 10))

        before = latent_handover.snap_zero_vae_carry_window(124, 39, end_frame=88, prefer="at_or_before")
        self.assertEqual((before.start_frame, before.end_frame, before.end_delta_frames), (34, 73, -15))

    def test_snap_zero_vae_carry_window_respects_max_frames_budget(self):
        # 335 new frames inside a 362-frame MAX_FRAMES ceiling leaves 27f -> snaps 39f carry down to 22f
        win = latent_handover.snap_zero_vae_carry_window(
            124,
            39,
            end_frame=124,
            new_frames=335,
            max_total_frames=362,
        )
        self.assertEqual(win.context_frames, 22)
        self.assertEqual(win.tokens, 7)
        self.assertEqual(win.start_frame, 102)
        self.assertEqual(win.start_frame % 17, 0)
        self.assertLessEqual(win.context_frames + 335, 362)

        with self.assertRaises(ValueError):
            latent_handover.snap_zero_vae_carry_window(124, 39, new_frames=360, max_total_frames=362)
        with self.assertRaises(ValueError):
            latent_handover.snap_zero_vae_carry_window(124, 39, prefer="invalid")


class WarmHaloAndBiasCancellationTest(unittest.TestCase):
    def test_warm_halo_and_paired_bias_cancellation_eliminate_luma_phase_and_contrast_drift(self):
        full_px = _synthetic_scene_frames(107, h_lat=8, w_lat=12)
        source_video = _oracle_latent_from_frames(full_px)
        source_audio = torch.zeros(1, 32, 2, timing.ticks_for_frames(107))

        # Off-grid continuation window: start=21 (chunk=1, offset=4), frames=39 -> oracle ground truth
        start, length = 21, 39
        oracle_win = _oracle_latent_from_frames(full_px[start : start + length])

        # Baseline A: cold decode, no bias cancellation (legacy behavior)
        vae_cold = BiasedCausalMockVAE()
        cold_win, _ = latents.window(
            source_video, source_audio, start, length, vae_cold, warm_halo=False, bias_cancel=False
        )
        self.assertEqual(len(vae_cold.decode_calls), 1)
        self.assertEqual(len(vae_cold.encode_calls), 1)

        # Arm B: 1-chunk (5-token) causal warm halo only
        vae_warm = BiasedCausalMockVAE()
        warm_only_win, _ = latents.window(
            source_video, source_audio, start, length, vae_warm, warm_halo=True, bias_cancel=False
        )
        # Warm halo prepends chunk 0 (5 extra tokens) to covering decode
        self.assertEqual(vae_warm.decode_calls[0], vae_cold.decode_calls[0] + 5)

        # Arm C: default `latents.window` on a real video VAE -> warm halo + paired round-trip bias cancellation
        vae_full = BiasedCausalMockVAE()
        corrected_win, _ = latents.window(source_video, source_audio, start, length, vae_full)
        self.assertEqual(vae_full.decode_calls[0], vae_cold.decode_calls[0] + 5)
        self.assertEqual(len(vae_full.encode_calls), 2)

        cold_mae = float((cold_win - oracle_win).abs().mean())
        warm_mae = float((warm_only_win - oracle_win).abs().mean())
        full_mae = float((corrected_win - oracle_win).abs().mean())

        self.assertLess(warm_mae, cold_mae, "1-chunk causal warm-up halo must reduce cold-start frame-0 error")
        self.assertLess(full_mae, cold_mae * 0.25, f"expected >=4x MAE reduction, got {full_mae:.4f} vs {cold_mae:.4f}")

        # Verify systematic channel mean shift is cancelled by >8x
        cold_mean_err = float((cold_win.mean(dim=(2, 3, 4)) - oracle_win.mean(dim=(2, 3, 4))).abs().mean())
        full_mean_err = float((corrected_win.mean(dim=(2, 3, 4)) - oracle_win.mean(dim=(2, 3, 4))).abs().mean())
        self.assertLess(full_mean_err, cold_mean_err * 0.12)

        # Verify per-channel AC spatial/temporal contrast (std across T, H, W) loss is restored
        oracle_std = float(oracle_win.std(dim=(2, 3, 4)).mean())
        cold_std_err = abs(float(cold_win.std(dim=(2, 3, 4)).mean()) - oracle_std)
        full_std_err = abs(float(corrected_win.std(dim=(2, 3, 4)).mean()) - oracle_std)
        self.assertLess(full_std_err, cold_std_err * 0.35)

    def test_prepend_video_warms_chunk_zero_offgrid_window(self):
        prev_px = _synthetic_scene_frames(56, h_lat=6, w_lat=8)
        curr_px = _synthetic_scene_frames(73, h_lat=6, w_lat=8)
        prev_video = _oracle_latent_from_frames(prev_px)
        curr_video = _oracle_latent_from_frames(curr_px)
        curr_audio = torch.zeros(1, 32, 2, timing.ticks_for_frames(73))

        # start=5 lies in chunk 0 (5 // 17 == 0), so internal preceding chunk is unavailable unless prepend_video is given
        vae = BiasedCausalMockVAE()
        out_v, _ = latents.window(curr_video, curr_audio, 5, 39, vae, prepend_video=prev_video)
        # Covering chunk 0..2 for [5, 44) is 17 tokens (56f); prepending prev_video[-7:-2] adds 5 warm tokens -> 22 tokens
        self.assertEqual(vae.decode_calls, [22])
        self.assertEqual(out_v.shape, (1, 24, timing.tokens_for_frames(39), 6, 8))

    def test_multi_hop_offgrid_chain_halts_cumulative_degradation(self):
        # Simulate 4 successive off-grid trim/carry hops (124 -> 107 -> 90 -> 73 -> 56, each starting at off-grid start=6,
        # so the final 56-frame window corresponds to ground-truth frames [24 : 24 + 56] of `px`).
        px = _synthetic_scene_frames(124, h_lat=8, w_lat=8)
        z_cold = _oracle_latent_from_frames(px)
        z_handover = z_cold.clone()
        oracle_final = _oracle_latent_from_frames(px[24 : 24 + 56])
        a_dummy = torch.zeros(1, 32, 2, timing.ticks_for_frames(124))

        def hf_detail(z_t: torch.Tensor) -> float:
            return float((z_t[:, :, :, :, :-1] - z_t[:, :, :, :, 1:]).abs().mean())

        oracle_hf = hf_detail(oracle_final)
        vae = BiasedCausalMockVAE(cold_start_dip=-0.08, channel_bias=-0.15, ac_attenuation=0.85)

        hop_lengths = [107, 90, 73, 56]
        for target_frames in hop_lengths:
            z_cold, _ = latents.window(
                z_cold, a_dummy, 6, target_frames, vae, warm_halo=False, bias_cancel=False
            )
            z_handover, _ = latents.window(
                z_handover, a_dummy, 6, target_frames, vae, warm_halo=True, bias_cancel=True
            )

        cold_mae = float((z_cold - oracle_final).abs().mean())
        handover_mae = float((z_handover - oracle_final).abs().mean())
        self.assertGreater(cold_mae, 0.35, "cold 4-hop chain should exhibit strong cumulative error")
        self.assertLess(handover_mae, cold_mae * 0.25, f"expected >=4x 4-hop MAE reduction, got {handover_mae:.4f} vs {cold_mae:.4f}")

        cold_hf_ratio = hf_detail(z_cold) / oracle_hf
        handover_hf_ratio = hf_detail(z_handover) / oracle_hf
        self.assertLess(cold_hf_ratio, 0.45)
        self.assertGreater(handover_hf_ratio, 0.70)
        self.assertGreater(handover_hf_ratio, cold_hf_ratio * 1.8)

        # Verify H3 5-token phase-0 vs phase-1..4 sawtooth ripple does not accumulate across 4 hops
        cold_phase_gap = abs(z_cold[:, :, ::5].mean().item() - z_cold[:, :, 1::5].mean().item())
        handover_phase_gap = abs(z_handover[:, :, ::5].mean().item() - z_handover[:, :, 1::5].mean().item())
        self.assertLess(handover_phase_gap, cold_phase_gap * 0.25)

    def test_lossless_vae_is_exact_identity_under_bias_cancellation(self):
        px = _synthetic_scene_frames(73, h_lat=4, w_lat=4)
        vae = LosslessMockVAE()
        z = vae.encode(px)
        a = torch.zeros(1, 32, 2, timing.ticks_for_frames(73))

        raw_win, _ = latents.window(z, a, 20, 22, vae, warm_halo=True, bias_cancel=False)
        bc_win, _ = latents.window(z, a, 20, 22, vae, warm_halo=True, bias_cancel=True)
        self.assertLess(float((bc_win - raw_win).abs().max()), 1e-5)


if __name__ == "__main__":
    unittest.main()
