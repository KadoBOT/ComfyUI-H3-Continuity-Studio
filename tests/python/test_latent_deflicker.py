"""Rigorous mathematical and tensor unit tests for H3 3D linear-RGB latent deflickering."""

from __future__ import annotations

import json
import unittest

import torch

from h3_continuity import latent_deflicker, latents, long_merge, timeline


def _zero_mean_rgb_texture(
    bsz: int,
    num_tokens: int,
    height: int,
    width: int,
    *,
    seed: int = 123,
) -> torch.Tensor:
    """Construct `[B, 24, T, H, W]` rich spatial texture whose initial per-frame 3D RGB mean is identically 0."""
    gen = torch.Generator().manual_seed(seed)
    z = torch.randn((bsz, 24, num_tokens, height, width), generator=gen, dtype=torch.float32) * 0.45
    rgb_mu = latent_deflicker.project_latent_to_rgb(z).mean(dim=(-2, -1))  # [B, T, 3]
    z = z - latent_deflicker.lift_rgb_delta_to_latent(rgb_mu)
    return z


def _causal_ema_rgb(rgb_series: torch.Tensor, alpha: float) -> torch.Tensor:
    """Standard one-way causal exponential moving average over `[T, 3]` RGB trajectory."""
    out = torch.zeros_like(rgb_series)
    out[0] = rgb_series[0]
    for k in range(1, int(rgb_series.shape[0])):
        out[k] = float(alpha) * rgb_series[k] + (1.0 - float(alpha)) * out[k - 1]
    return out


def _crossing_centroid(series_1d: torch.Tensor, centroids: torch.Tensor, level: float = 0.0) -> float:
    """Interpolate physical frame centroid where `series_1d` crosses `level`."""
    for k in range(int(series_1d.shape[0]) - 1):
        y0 = float(series_1d[k].item()) - level
        y1 = float(series_1d[k + 1].item()) - level
        if y0 == 0.0:
            return float(centroids[k].item())
        if (y0 < 0.0 <= y1) or (y0 > 0.0 >= y1):
            frac = abs(y0) / max(1e-8, abs(y1 - y0))
            c0 = float(centroids[k].item())
            c1 = float(centroids[k + 1].item())
            return c0 + frac * (c1 - c0)
    raise AssertionError("Trajectory never crossed target midpoint level")


class LatentDeflickerMathTests(unittest.TestCase):
    def test_exact_h3_physical_token_centroids_and_offset(self):
        c = latent_deflicker.h3_token_frame_centroids(11)
        expected = [0.0, 2.5, 6.5, 10.5, 14.5, 17.0, 19.5, 23.5, 27.5, 31.5, 34.0]
        self.assertEqual(c.tolist(), expected)

        # Slice starting at abs_offset=3 must match full centroids[3:9]
        c_sub = latent_deflicker.h3_token_frame_centroids(6, abs_offset=3)
        self.assertTrue(torch.equal(c_sub, c[3:9]))

    def test_phase_pulse_reduces_periodic_breathing_over_92pct_and_preserves_linear_fades(self):
        num_tokens = 26  # 6 Phase-0 tokens at 0, 5, 10, 15, 20, 25 (includes leading & trailing Phase-0!)
        centroids = latent_deflicker.h3_token_frame_centroids(num_tokens)
        z_clean = _zero_mean_rgb_texture(1, num_tokens, 12, 12, seed=7)

        # Superimposed linear camera exposure & white-balance fade (slope != 0 on every channel!)
        slopes = torch.tensor([0.0065, 0.0040, -0.0030], dtype=torch.float32)  # [3] per physical frame
        intercept = torch.tensor([-0.30, -0.18, 0.15], dtype=torch.float32)
        fade_rgb = intercept.unsqueeze(0) + centroids.unsqueeze(-1) * slopes.unsqueeze(0)  # [T, 3]
        z_faded = z_clean + latent_deflicker.lift_rgb_delta_to_latent(fade_rgb.unsqueeze(0))

        # Inject systematic 5-token (t % 5 == 0) periodic RGB breathing wave
        pulse_vec = torch.tensor([0.11, -0.07, 0.09], dtype=torch.float32)
        pulse_series = torch.zeros((1, num_tokens, 3), dtype=torch.float32)
        pulse_series[:, ::5, :] = pulse_vec
        z_pulsed = z_faded + latent_deflicker.lift_rgb_delta_to_latent(pulse_series)

        before_rgb = latent_deflicker.project_latent_to_rgb(z_pulsed).mean(dim=(-2, -1))[0]
        before_err = (before_rgb - fade_rgb).norm(dim=-1)
        before_pulse_rms = float(before_err[::5].pow(2).mean().sqrt().item())
        self.assertGreater(before_pulse_rms, 0.10)

        z_fixed = latent_deflicker.equalize_h3_phase_pulse(z_pulsed, phase0_baseline="none")
        after_rgb = latent_deflicker.project_latent_to_rgb(z_fixed).mean(dim=(-2, -1))[0]
        after_err = (after_rgb - fade_rgb).norm(dim=-1)
        after_pulse_rms = float(after_err[::5].pow(2).mean().sqrt().item())

        reduction = 1.0 - (after_pulse_rms / before_pulse_rms)
        self.assertGreater(reduction, 0.92, f"Expected >92% periodic pulse reduction, got {reduction:.4f}")
        self.assertGreater(reduction, 0.99)
        # Linear exposure fade must remain distortion-free across ALL tokens (including t=0 and t=25)
        self.assertLess(float((after_rgb - fade_rgb).abs().max().item()), 1e-5)

    def test_phase_pulse_preserves_step_cuts_across_all_phase_alignments_and_1frame_flashes(self):
        num_tokens = 30
        z_base = _zero_mean_rgb_texture(1, num_tokens, 8, 8, seed=19)

        # 1. Verify sudden large step cuts (`new_scene`) at every phase alignment t_cut % 5 in {0, 1, 2, 3, 4}
        for cut_idx in (10, 11, 12, 13, 14):
            step_rgb = torch.zeros((1, num_tokens, 3), dtype=torch.float32)
            step_rgb[:, :cut_idx, :] = torch.tensor([-0.32, -0.25, -0.18])
            step_rgb[:, cut_idx:, :] = torch.tensor([0.34, 0.28, 0.22])
            # Also superimpose a periodic Phase-0 breathing wave on top of the 2-scene video!
            pulse_rgb = torch.zeros_like(step_rgb)
            pulse_rgb[:, ::5, :] = torch.tensor([0.07, 0.05, -0.04])

            z_in = z_base + latent_deflicker.lift_rgb_delta_to_latent(step_rgb + pulse_rgb)
            z_out = latent_deflicker.equalize_h3_phase_pulse(z_in, phase0_baseline="none")
            out_mu = latent_deflicker.project_latent_to_rgb(z_out).mean(dim=(-2, -1))
            max_scene_err = float((out_mu - step_rgb).abs().max().item())
            self.assertLess(
                max_scene_err,
                1e-4,
                f"Step cut at token {cut_idx} (phase {cut_idx % 5}) bled across boundary: err={max_scene_err}",
            )

        # 2. Verify genuine 1-frame camera flash / lightning strike at a Phase-0 token is preserved by Huber gating
        flash_rgb = torch.zeros((1, num_tokens, 3), dtype=torch.float32)
        # Periodic subtle breathing on all cycles, plus a +0.62 lightning flash at cycle q=3 (token 15)
        flash_rgb[:, ::5, :] = torch.tensor([0.08, 0.08, 0.08])
        flash_rgb[:, 15, :] = torch.tensor([0.62, 0.60, 0.68])
        z_flash_in = z_base + latent_deflicker.lift_rgb_delta_to_latent(flash_rgb)
        z_flash_out = latent_deflicker.equalize_h3_phase_pulse(z_flash_in, phase0_baseline="none")
        mu_flash_out = latent_deflicker.project_latent_to_rgb(z_flash_out).mean(dim=(-2, -1))[0]

        # Lightning strike at t=15 preserved intact, while periodic breathing on other Phase-0 tokens removed
        self.assertLess(
            float((mu_flash_out[15] - torch.tensor([0.62, 0.60, 0.68])).abs().max().item()),
            1e-5,
        )
        other_p0 = [0, 5, 10, 20, 25]
        self.assertLess(float(mu_flash_out[other_p0].abs().max().item()), 1e-5)

    def test_phase_pulse_opt_in_contrast_equalizes_rms_breathing_in_rgb_subspace(self):
        num_tokens = 22
        # Build smooth spatial base (constant clean RMS across frames) + periodic 25% Phase-0 RGB contrast pulse
        base_frame = _zero_mean_rgb_texture(1, 1, 16, 16, seed=99)
        z_clean = base_frame.repeat(1, 1, num_tokens, 1, 1)
        rgb_clean = latent_deflicker.project_latent_to_rgb(z_clean)
        pulse_delta = torch.zeros_like(rgb_clean)
        pulse_delta[:, ::5] = 0.25 * rgb_clean[:, ::5]
        z_pulsed = z_clean + latent_deflicker.lift_rgb_delta_to_latent(pulse_delta)

        rms_before = latent_deflicker.project_latent_to_rgb(z_pulsed).std(dim=(-2, -1), unbiased=False)[0]
        target_rms = latent_deflicker.project_latent_to_rgb(z_clean).std(dim=(-2, -1), unbiased=False)[0]
        err_before = float((rms_before[::5] - target_rms[::5]).norm().item())

        z_fixed = latent_deflicker.equalize_h3_phase_pulse(z_pulsed, contrast_strength=1.0)
        rms_after = latent_deflicker.project_latent_to_rgb(z_fixed).std(dim=(-2, -1), unbiased=False)[0]
        err_after = float((rms_after[::5] - target_rms[::5]).norm().item())
        self.assertGreater(1.0 - err_after / err_before, 0.95)

        q_null = latent_deflicker.h3_orthogonal_nullspace_basis()
        null_diff = torch.einsum("cn,bcthw->bnthw", q_null, z_fixed - z_pulsed)
        self.assertLess(float(null_diff.abs().max().item()), 1e-6)

    def test_zero_spatial_gradient_blur_and_21d_nullspace_invariance_across_fp16_bf16_fp32(self):
        q_null = latent_deflicker.h3_orthogonal_nullspace_basis()
        self.assertEqual(tuple(q_null.shape), (24, 21))
        # Verify Q_null is strictly orthogonal to H3_LATENT_RGB_FACTORS
        self.assertLess(float((q_null.T @ latent_deflicker.H3_LATENT_RGB_FACTORS).abs().max().item()), 1e-6)

        z_fp32 = _zero_mean_rgb_texture(1, 22, 10, 12, seed=31)
        jitter = torch.zeros((1, 22, 3), dtype=torch.float32)
        jitter[:, ::5, :] = torch.tensor([0.10, -0.06, 0.08])
        jitter += 0.04 * torch.sin(torch.arange(22, dtype=torch.float32).view(1, 22, 1) * 1.7)
        z_fp32 = z_fp32 + latent_deflicker.lift_rgb_delta_to_latent(jitter)

        for dtype in (torch.float32, torch.float16, torch.bfloat16):
            with self.subTest(dtype=dtype):
                z_in = z_fp32.to(dtype=dtype)

                # 1. Default output preserves caller's exact dtype
                out_native = latent_deflicker.deflicker_h3_latent(z_in)
                self.assertEqual(out_native.dtype, dtype)

                # 2. Verify exact fp32 lifted delta computed from fp16/bf16/fp32 inputs has:
                #    - zero spatial gradient blur (grad_x, grad_y invariant < 1e-6)
                #    - < 1e-6 (< 1e-5 req) perturbation in all 21 orthogonal geometry/motion channels
                for fn in (
                    latent_deflicker.equalize_h3_phase_pulse,
                    latent_deflicker.rts_smooth_latent_photometry,
                    latent_deflicker.deflicker_h3_latent,
                ):
                    out_f32 = fn(z_in, out_dtype=torch.float32)
                    base_f32 = z_in.float()
                    dz = out_f32 - base_f32

                    gx_in = base_f32[..., :, 1:] - base_f32[..., :, :-1]
                    gx_out = out_f32[..., :, 1:] - out_f32[..., :, :-1]
                    gy_in = base_f32[..., 1:, :] - base_f32[..., :-1, :]
                    gy_out = out_f32[..., 1:, :] - out_f32[..., :-1, :]
                    self.assertLess(float((gx_out - gx_in).abs().max().item()), 1e-6)
                    self.assertLess(float((gy_out - gy_in).abs().max().item()), 1e-6)

                    null_pert = torch.einsum("cn,bcthw->bnthw", q_null, dz)
                    self.assertLess(float(null_pert.abs().max().item()), 1e-6)

                # 3. Phase-1..4 tokens in equalize_h3_phase_pulse remain 100% bit-exact even in fp16/bf16
                out_p_native = latent_deflicker.equalize_h3_phase_pulse(z_in)
                p14_idx = [k for k in range(22) if k % 5 != 0]
                self.assertTrue(torch.equal(out_p_native[:, :, p14_idx], z_in[:, :, p14_idx]))

    def test_rts_zero_phase_outperforms_causal_ema_without_shifting_ramp_midpoint(self):
        num_tokens = 60  # 5 stitched 12-token clips (~204 physical frames)
        centroids = latent_deflicker.h3_token_frame_centroids(num_tokens)
        mid_frame = 0.5 * float(centroids[-1].item())

        # Smooth monotone S-curve camera exposure ramp crossing 0.0 at exact physical midpoint `mid_frame`
        clean_rgb = torch.zeros((num_tokens, 3), dtype=torch.float32)
        clean_rgb[:, 0] = -0.36 + 0.72 / (1.0 + torch.exp(-(centroids - mid_frame) / 20.0))
        clean_rgb[:, 1] = -0.32 + 0.64 / (1.0 + torch.exp(-(centroids - mid_frame) / 20.0))
        clean_rgb[:, 2] = -0.28 + 0.56 / (1.0 + torch.exp(-(centroids - mid_frame) / 20.0))

        gen = torch.Generator().manual_seed(2026)
        jitter = 0.028 * torch.randn((num_tokens, 3), generator=gen, dtype=torch.float32)
        # Alternating per-clip exposure & white-balance seam offsets across 5 merged 12-token clips
        clip_offsets = [
            torch.tensor([0.055, 0.025, -0.030]),
            torch.tensor([-0.050, -0.035, 0.025]),
            torch.tensor([0.045, 0.030, -0.020]),
            torch.tensor([-0.055, -0.020, 0.035]),
            torch.tensor([0.040, 0.025, -0.025]),
        ]
        for idx, offset in enumerate(clip_offsets):
            jitter[idx * 12 : (idx + 1) * 12] += offset

        noisy_rgb = clean_rgb + jitter
        z_base = _zero_mean_rgb_texture(1, num_tokens, 12, 12, seed=55)
        z_noisy = z_base + latent_deflicker.lift_rgb_delta_to_latent(noisy_rgb.unsqueeze(0))

        # Smooth with zero-phase RTS smoother (stat="mean" matches clean_rgb construction; default also tested below)
        z_rts = latent_deflicker.rts_smooth_latent_photometry(z_noisy)
        rts_rgb = latent_deflicker.project_latent_to_rgb(z_rts).mean(dim=(-2, -1))[0]

        noisy_rmse = float((noisy_rgb - clean_rgb).pow(2).mean().sqrt().item())
        rts_rmse = float((rts_rgb - clean_rgb).pow(2).mean().sqrt().item())
        self.assertLess(rts_rmse, 0.60 * noisy_rmse)

        # Compare against one-way causal EMA across standard smoothing bandwidths
        true_mid = _crossing_centroid(clean_rgb[:, 0], centroids, level=0.0)
        rts_mid = _crossing_centroid(rts_rgb[:, 0], centroids, level=0.0)
        rts_lag = abs(rts_mid - true_mid)

        for alpha in (0.15, 0.25, 0.35):
            ema_rgb = _causal_ema_rgb(noisy_rgb, alpha=alpha)
            ema_rmse = float((ema_rgb - clean_rgb).pow(2).mean().sqrt().item())
            ema_mid = _crossing_centroid(ema_rgb[:, 0], centroids, level=0.0)
            ema_lag = abs(ema_mid - true_mid)
            self.assertLess(
                rts_rmse,
                ema_rmse,
                f"RTS RMSE ({rts_rmse:.4f}) must beat causal EMA(alpha={alpha}) RMSE ({ema_rmse:.4f})",
            )
            self.assertLess(
                rts_lag,
                ema_lag,
                f"RTS midpoint shift ({rts_lag:.2f}f) must beat causal EMA(alpha={alpha}) lag ({ema_lag:.2f}f)",
            )

        # Zero-phase RTS keeps ramp midpoint within ~1.5 physical frames (out of 204 frames), vs >6f causal EMA lag
        self.assertLess(rts_lag, 2.0)

    def test_rts_preserves_monotone_linear_ramps_cuts_strobes_and_frozen_endpoints(self):
        num_tokens = 36
        centroids = latent_deflicker.h3_token_frame_centroids(num_tokens)
        z_base = _zero_mean_rgb_texture(1, num_tokens, 10, 10, seed=77)

        # 1. Exact monotone linear ramp (`slope != 0`) across non-uniform `(1, 4, 4, 4, 4)` centroids
        linear_rgb = torch.stack(
            [-0.35 + 0.005 * centroids, 0.20 - 0.003 * centroids, -0.10 + 0.002 * centroids],
            dim=-1,
        )
        z_lin = z_base + latent_deflicker.lift_rgb_delta_to_latent(linear_rgb.unsqueeze(0))
        z_lin_out = latent_deflicker.rts_smooth_latent_photometry(z_lin, stat="mean")
        lin_mu = latent_deflicker.project_latent_to_rgb(z_lin_out).mean(dim=(-2, -1))[0]
        self.assertLess(float((lin_mu - linear_rgb).abs().max().item()), 1e-5)

        # 2. Persistent intentional lighting cut (`new_scene`) + 1-frame strobe flash
        scene_rgb = torch.zeros((num_tokens, 3), dtype=torch.float32)
        scene_rgb[:18] = torch.tensor([-0.30, -0.28, -0.25])
        scene_rgb[18:] = torch.tensor([0.35, 0.32, 0.28])
        scene_rgb[8] = torch.tensor([0.55, 0.55, 0.60])  # 1-frame intentional strobe in Scene 1
        z_scene = z_base + latent_deflicker.lift_rgb_delta_to_latent(scene_rgb.unsqueeze(0))
        z_scene_out = latent_deflicker.rts_smooth_latent_photometry(z_scene, stat="mean")
        sc_mu = latent_deflicker.project_latent_to_rgb(z_scene_out).mean(dim=(-2, -1))[0]

        # Strobe at t=8 kept sharp without haloing t=7 or t=9
        self.assertLess(float((sc_mu[8] - scene_rgb[8]).abs().max().item()), 1e-5)
        self.assertLess(float((sc_mu[7] - scene_rgb[7]).abs().max().item()), 1e-5)
        self.assertLess(float((sc_mu[9] - scene_rgb[9]).abs().max().item()), 1e-5)
        # Step cut between t=17 and t=18 preserved sharp with zero backward pre-echo
        self.assertLess(float((sc_mu[17] - scene_rgb[17]).abs().max().item()), 1e-5)
        self.assertLess(float((sc_mu[18] - scene_rgb[18]).abs().max().item()), 1e-5)

        # 3. Optional frozen endpoint anchors stay 100% bit-exact (even in bfloat16!)
        gen = torch.Generator().manual_seed(88)
        noisy = 0.05 * torch.randn((1, num_tokens, 3), generator=gen)
        z_bf16 = (z_base + latent_deflicker.lift_rgb_delta_to_latent(noisy)).to(torch.bfloat16)
        z_pinned = latent_deflicker.deflicker_h3_latent(z_bf16, freeze_start=2, freeze_end=3)
        self.assertTrue(torch.equal(z_pinned[:, :, :2], z_bf16[:, :, :2]))
        self.assertTrue(torch.equal(z_pinned[:, :, -3:], z_bf16[:, :, -3:]))

    def test_long_merge_default_passthrough_parity_and_opt_in_chain_deflicker(self):
        # 1. JSON merge_continuing default pass-through parity + opt-in metadata validation
        doc = {
            "version": 1,
            "prompt": "shared world",
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "shot one", "cut": True, "seed": 11},
                {"id": "b2", "frames": 51, "prompt": "shot two", "cut": False, "seed": 22},
            ],
        }
        raw_text = json.dumps(doc)
        merged_default = long_merge.merge_continuing(raw_text, "b1", "b2")
        merged_false = long_merge.merge_continuing(raw_text, "b1", "b2", deflicker=False)
        self.assertEqual(merged_default, merged_false)
        self.assertNotIn("latent_deflicker", json.loads(merged_default)["boxes"][0])

        merged_opt = long_merge.merge_continuing(raw_text, "b1", "b2", deflicker=True)
        parsed_opt = timeline.parse(merged_opt)
        self.assertEqual(len(parsed_opt.boxes), 1)
        self.assertEqual(parsed_opt.boxes[0].frames, 107)
        self.assertEqual(
            json.loads(merged_opt)["boxes"][0]["latent_deflicker"],
            {"mode": "all", "phase_pulse": True, "rts_photometry": True, "strength": 1.0},
        )

        # 2. Latent chain merge_chain_latents default bit-exact parity vs opt-in deflicker
        # Segment 1: 56 frames (17 tokens), context 0
        # Segment 2: 73 frames (22 tokens), context 22 frames (7 tokens) -> 15 new tokens -> total 32 tokens
        z_clean = _zero_mean_rgb_texture(1, 32, 8, 8, seed=303)
        pulse = torch.zeros((1, 32, 3), dtype=torch.float32)
        pulse[:, ::5, :] = torch.tensor([0.09, -0.05, 0.06])
        seam_jitter = torch.zeros((1, 32, 3), dtype=torch.float32)
        seam_jitter[:, 17:, :] = torch.tensor([0.06, 0.03, -0.04])  # Clip-2 exposure/WB jump at seam
        z_corrupted = z_clean + latent_deflicker.lift_rgb_delta_to_latent(pulse + seam_jitter)

        v1 = z_corrupted[:, :, :17].clone()
        v2 = z_corrupted[:, :, 10:32].clone()  # 7-token (22f) carried prefix [10:17] + 15 new tokens [17:32]
        a1 = torch.ones((1, 32, 2, 93), dtype=torch.float32) * 0.25
        a2 = torch.ones((1, 32, 2, 122), dtype=torch.float32) * 0.25
        parts = [(v1, a1, 0), (v2, a2, 22)]

        ref_v, ref_a, ref_stats = latents.stitch_scene_latents(parts)
        def_v, def_a, def_stats = long_merge.merge_chain_latents(parts)
        self.assertTrue(torch.equal(def_v, ref_v))
        self.assertTrue(torch.equal(def_a, ref_a))
        self.assertEqual(def_stats, ref_stats)

        clean_v, clean_a, clean_stats = long_merge.merge_chain_latents(parts, deflicker=True)
        self.assertTrue(clean_stats.get("deflickered"))
        self.assertTrue(torch.equal(clean_a, ref_a))

        # Verify both periodic 5-token pulse AND seam jump are reduced substantially
        mu_before = latent_deflicker.project_latent_to_rgb(ref_v).mean(dim=(-2, -1))[0]
        mu_after = latent_deflicker.project_latent_to_rgb(clean_v).mean(dim=(-2, -1))[0]
        seam_jump_before = float((mu_before[17] - mu_before[16]).norm().item())
        seam_jump_after = float((mu_after[17] - mu_after[16]).norm().item())
        self.assertLess(seam_jump_after, 0.35 * seam_jump_before)

    def test_batched_independence_ridge_pseudoinverse_and_nested_latent_containers(self):
        import comfy.nested_tensor

        num_tokens = 20
        centroids = latent_deflicker.h3_token_frame_centroids(num_tokens)
        z_base = _zero_mean_rgb_texture(2, num_tokens, 8, 8, seed=404)

        # Batch 0: pure linear ramp + periodic Phase-0 pulse
        ramp0 = torch.stack([0.004 * centroids - 0.2, -0.002 * centroids + 0.1, 0.003 * centroids], dim=-1)
        pulse0 = torch.zeros_like(ramp0)
        pulse0[::5] = torch.tensor([0.09, -0.06, 0.07])

        # Batch 1: sharp scene cut at t=10 (no pulse)
        cut1 = torch.zeros_like(ramp0)
        cut1[:10] = torch.tensor([-0.30, -0.20, -0.10])
        cut1[10:] = torch.tensor([0.35, 0.25, 0.20])

        both_rgb = torch.stack([ramp0 + pulse0, cut1], dim=0)  # [2, T, 3]
        z_in = z_base + latent_deflicker.lift_rgb_delta_to_latent(both_rgb)
        audio = torch.randn((2, 32, 2, 114), generator=torch.Generator().manual_seed(9), dtype=torch.float32)
        container = {"samples": comfy.nested_tensor.NestedTensor((z_in, audio)), "tag": "keep-me"}

        out_dict = latent_deflicker.deflicker_h3_latent(
            container, ridge_lambda=1e-5, stat="mean", phase0_baseline="none"
        )
        self.assertEqual(out_dict["tag"], "keep-me")
        out_v, out_a = out_dict["samples"].tensors
        self.assertTrue(torch.equal(out_a, audio))

        out_mu = latent_deflicker.project_latent_to_rgb(out_v).mean(dim=(-2, -1))
        # Batch 0 linear ramp recovered without pulse or cut contamination from Batch 1
        self.assertLess(float((out_mu[0] - ramp0).abs().max().item()), 1e-3)
        # Batch 1 sharp scene cut preserved without smoothing bleed from Batch 0
        self.assertLess(float((out_mu[1] - cut1).abs().max().item()), 1e-4)

        q_null = latent_deflicker.h3_orthogonal_nullspace_basis()
        null_pert = torch.einsum("cn,bcthw->bnthw", q_null, out_v - z_in)
        self.assertLess(float(null_pert.abs().max().item()), 1e-6)

    def test_phase0_baseline_auto_preserves_native_h3_phase0_offset_and_catches_excess(self):
        # Real H3 Video VAE encodes Phase-0 tokens at a consistent ~-0.048 static linear-RGB offset.
        num_tokens = 22
        z_base = _zero_mean_rgb_texture(1, num_tokens, 8, 8, seed=612)
        native_p0 = torch.tensor([-0.048, -0.052, -0.050], dtype=torch.float32)
        rgb_series = torch.full((1, num_tokens, 3), -0.68, dtype=torch.float32)
        rgb_series[:, ::5, :] += native_p0
        z_native = z_base + latent_deflicker.lift_rgb_delta_to_latent(rgb_series)

        # Continuing clip (freeze_start=12) and fresh clip (freeze_start=0) both preserve native Phase-0 intact!
        for f_start in (12, 0):
            out = latent_deflicker.deflicker_h3_latent(
                z_native, strength=0.35, stat="mean", freeze_start=f_start, phase0_baseline="auto"
            )
            out_mu = latent_deflicker.project_latent_to_rgb(out).mean(dim=(-2, -1))[0]
            self.assertLess(float((out_mu - rgb_series[0]).abs().max().item()), 1e-4)

        # Excess multi-hop Phase-0 breathing beyond native carried-prefix offset IS cleanly damped!
        rgb_excess = rgb_series.clone()
        rgb_excess[:, 15, :] += torch.tensor([-0.08, -0.08, -0.08])
        rgb_excess[:, 20, :] += torch.tensor([-0.08, -0.08, -0.08])
        z_excess = z_base + latent_deflicker.lift_rgb_delta_to_latent(rgb_excess)
        out_ex = latent_deflicker.equalize_h3_phase_pulse(
            z_excess, strength=1.0, freeze_start=12, phase0_baseline="auto"
        )
        ex_mu = latent_deflicker.project_latent_to_rgb(out_ex).mean(dim=(-2, -1))[0]
        # Free Phase-0 tokens (15, 20) return strictly to native Phase-0 offset (-0.68 + native_p0), NOT -0.68!
        self.assertLess(float((ex_mu[15] - rgb_series[0, 15]).abs().max().item()), 1e-4)
        self.assertLess(float((ex_mu[20] - rgb_series[0, 20]).abs().max().item()), 1e-4)

    def test_default_phase0_baseline_auto_across_all_public_entry_points(self):
        # Flat-brightness real H3 latent with native -0.050 static linear-RGB Phase-0 offset.
        num_tokens = 22
        base_frame = _zero_mean_rgb_texture(1, 1, 8, 8, seed=701)
        z_base = base_frame.repeat(1, 1, num_tokens, 1, 1)
        native_p0 = torch.tensor([-0.050, -0.050, -0.050], dtype=torch.float32)
        rgb_series = torch.full((1, num_tokens, 3), -0.40, dtype=torch.float32)
        rgb_series[:, ::5, :] += native_p0
        z_native = z_base + latent_deflicker.lift_rgb_delta_to_latent(rgb_series)

        # All three public entry points default to phase0_baseline="auto" and introduce < 1e-4 Phase-0 drift.
        for name, fn in (
            ("equalize_h3_phase_pulse", latent_deflicker.equalize_h3_phase_pulse),
            ("rts_smooth_latent_photometry", latent_deflicker.rts_smooth_latent_photometry),
            ("deflicker_h3_latent", latent_deflicker.deflicker_h3_latent),
        ):
            with self.subTest(entry_point=name):
                out = fn(z_native)
                out_mu = latent_deflicker.project_latent_to_rgb(out).mean(dim=(-2, -1))[0]
                p0_diff = float((out_mu[::5] - rgb_series[0, ::5]).abs().max().item())
                self.assertLess(p0_diff, 1e-4, f"{name} introduced Phase-0 drift {p0_diff:.6f}")

        # Explicit opt-outs (phase0_baseline=None and phase0_baseline="none") still remove uniform Phase-0 offsets.
        for opt_out in (None, "none"):
            with self.subTest(opt_out=opt_out):
                out_eq = latent_deflicker.equalize_h3_phase_pulse(z_native, phase0_baseline=opt_out)
                eq_mu = latent_deflicker.project_latent_to_rgb(out_eq).mean(dim=(-2, -1))[0]
                self.assertLess(float((eq_mu[::5] - torch.full((5, 3), -0.40)).abs().max().item()), 1e-5)

                out_df = latent_deflicker.deflicker_h3_latent(z_native, stat="mean", phase0_baseline=opt_out)
                df_mu = latent_deflicker.project_latent_to_rgb(out_df).mean(dim=(-2, -1))[0]
                self.assertLess(float((df_mu[::5] - torch.full((5, 3), -0.40)).abs().max().item()), 1e-4)

    def test_normalize_deflicker_config_phase0_baseline_validation_and_json_safety(self):
        # Default True/string modes omit explicit phase0_baseline so deflicker_h3_latent's 'auto' default applies.
        cfg_true = latent_deflicker.normalize_deflicker_config(True)
        self.assertNotIn("phase0_baseline", cfg_true)

        # Valid string and None values
        self.assertEqual(
            latent_deflicker.normalize_deflicker_config({"mode": "all", "phase0_baseline": "AUTO"})["phase0_baseline"],
            "auto",
        )
        for raw_none in ("none", "NONE", "off", " OFF ", "", "   ", None):
            with self.subTest(raw_none=raw_none):
                cfg = latent_deflicker.normalize_deflicker_config({"mode": "all", "phase0_baseline": raw_none})
                self.assertEqual(cfg["phase0_baseline"], "none")
                self.assertEqual(json.loads(json.dumps(cfg))["phase0_baseline"], "none")

        # Valid 3-element numeric sequences and 1D tensor -> JSON-safe 3-float list
        for raw_rgb in ([-0.05, -0.048, -0.052], (0, -0.05, 1), torch.tensor([-0.05, -0.05, -0.05])):
            with self.subTest(raw_rgb=raw_rgb):
                cfg = latent_deflicker.normalize_deflicker_config({"mode": "all", "phase0_baseline": raw_rgb})
                val = cfg["phase0_baseline"]
                self.assertIsInstance(val, list)
                self.assertEqual(len(val), 3)
                self.assertTrue(all(type(x) is float for x in val))
                # Strictly JSON-serializable round-trip
                self.assertEqual(json.loads(json.dumps(cfg))["phase0_baseline"], val)

        # Invalid values raise ValueError
        invalid_values = [
            "manual",
            "median",
            True,
            False,
            -0.05,
            [0.0, 0.0],
            [0.0, 0.0, 0.0, 0.0],
            ["0.0", "0.0", "0.0"],
            [True, False, True],
            [float("nan"), 0.0, 0.0],
            [float("inf"), 0.0, 0.0],
            [float("-inf"), 0.0, 0.0],
            torch.zeros((2, 3)),
            torch.tensor([True, False, True]),
            torch.tensor([float("nan"), 0.0, 0.0]),
            {"r": -0.05, "g": -0.05, "b": -0.05},
            b"abc",
        ]
        for bad in invalid_values:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    latent_deflicker.normalize_deflicker_config({"mode": "all", "phase0_baseline": bad})

    def test_merge_chain_latents_and_merge_continuing_preserve_and_forward_phase0_baseline(self):
        # 1. merge_continuing with explicit phase0_baseline produces valid Timeline JSON passing timeline.parse
        doc = {
            "version": 1,
            "prompt": "shared world",
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "shot one", "cut": True, "seed": 11},
                {"id": "b2", "frames": 51, "prompt": "shot two", "cut": False, "seed": 22},
            ],
        }
        raw_text = json.dumps(doc)
        for spec_val, expected_val in (
            ("auto", "auto"),
            ("none", "none"),
            ("off", "none"),
            ("", "none"),
            ([-0.048, -0.052, -0.050], [-0.048, -0.052, -0.050]),
        ):
            with self.subTest(merge_continuing_phase0=spec_val):
                merged = long_merge.merge_continuing(
                    raw_text, "b1", "b2", deflicker={"mode": "all", "phase0_baseline": spec_val}
                )
                parsed = timeline.parse(merged)
                self.assertEqual(len(parsed.boxes), 1)
                self.assertEqual(
                    json.loads(merged)["boxes"][0]["latent_deflicker"]["phase0_baseline"],
                    expected_val,
                )

        # 2. merge_chain_latents(deflicker=True) on real-H3 latent preserves native -0.050 Phase-0 offset
        #    while still reducing multi-clip seam jump and excess Phase-0 breathing.
        z_clean = _zero_mean_rgb_texture(1, 32, 8, 8, seed=808)
        native_p0 = torch.tensor([-0.050, -0.050, -0.050], dtype=torch.float32)
        base_rgb = torch.full((1, 32, 3), -0.35, dtype=torch.float32)
        base_rgb[:, ::5, :] += native_p0

        # Add seam jump on clip 2 (tokens 17..31) plus excess Phase-0 breathing at token 25
        corrupted_rgb = base_rgb.clone()
        corrupted_rgb[:, 17:, :] += torch.tensor([0.07, 0.04, -0.04])
        corrupted_rgb[:, 25, :] += torch.tensor([-0.09, -0.09, -0.09])
        z_corrupted = z_clean + latent_deflicker.lift_rgb_delta_to_latent(corrupted_rgb)

        v1 = z_corrupted[:, :, :17].clone()
        v2 = z_corrupted[:, :, 10:32].clone()
        a1 = torch.ones((1, 32, 2, 93), dtype=torch.float32) * 0.25
        a2 = torch.ones((1, 32, 2, 122), dtype=torch.float32) * 0.25
        parts = [(v1, a1, 0), (v2, a2, 22)]

        ref_v, _, _ = latents.stitch_scene_latents(parts)
        auto_v, _, auto_stats = long_merge.merge_chain_latents(parts, deflicker=True)
        self.assertTrue(auto_stats.get("deflickered"))

        mu_before = latent_deflicker.project_latent_to_rgb(ref_v).mean(dim=(-2, -1))[0]
        mu_auto = latent_deflicker.project_latent_to_rgb(auto_v).mean(dim=(-2, -1))[0]

        # Seam jump between t=16 and t=17 reduced substantially
        seam_before = float((mu_before[17] - mu_before[16]).norm().item())
        seam_after = float((mu_auto[17] - mu_auto[16]).norm().item())
        self.assertLess(seam_after, 0.35 * seam_before)

        # Clean Phase-0 tokens in clip 1 (t=5, 10) retain their native ~-0.050 offset relative to neighbors
        for p0_k in (5, 10):
            neighbor_avg = 0.5 * (mu_auto[p0_k - 1] + mu_auto[p0_k + 1])
            p0_offset = mu_auto[p0_k] - neighbor_avg
            self.assertLess(float((p0_offset - native_p0).abs().max().item()), 0.01)

        # Excess Phase-0 breathing at t=25 is damped back toward the native -0.050 offset (not -0.140)
        excess_before = float(((mu_before[25] - 0.5 * (mu_before[24] + mu_before[26])) - native_p0).norm().item())
        excess_after = float(((mu_auto[25] - 0.5 * (mu_auto[24] + mu_auto[26])) - native_p0).norm().item())
        self.assertLess(excess_after, 0.20 * excess_before)

        # 3. merge_chain_latents forwards explicit phase0_baseline="none" and explicit [r, g, b] list
        z_flat_native = z_clean + latent_deflicker.lift_rgb_delta_to_latent(base_rgb)
        flat_parts = [(z_flat_native[:, :, :17].clone(), a1, 0), (z_flat_native[:, :, 10:32].clone(), a2, 22)]

        none_v, _, _ = long_merge.merge_chain_latents(
            flat_parts, deflicker={"mode": "all", "stat": "mean", "phase0_baseline": "none"}
        )
        mu_none = latent_deflicker.project_latent_to_rgb(none_v).mean(dim=(-2, -1))[0]
        # With phase0_baseline="none", the -0.050 Phase-0 offset is removed toward -0.35
        self.assertLess(float((mu_none[::5] - torch.full((7, 3), -0.35)).abs().max().item()), 1e-3)

        explicit_rgb = [-0.050, -0.050, -0.050]
        rgb_v, _, _ = long_merge.merge_chain_latents(
            flat_parts, deflicker={"mode": "all", "stat": "mean", "phase0_baseline": explicit_rgb}
        )
        mu_rgb = latent_deflicker.project_latent_to_rgb(rgb_v).mean(dim=(-2, -1))[0]
        # With explicit [-0.050, -0.050, -0.050], native Phase-0 offset is preserved intact (< 1e-4)
        self.assertLess(float((mu_rgb[::5] - base_rgb[0, ::5]).abs().max().item()), 1e-4)


if __name__ == "__main__":
    unittest.main()
