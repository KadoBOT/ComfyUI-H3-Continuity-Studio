"""Mathematical and integration tests for H3 phase-aware optical-flow / velocity handover
and variance-preserving FreeInit 3D low-pass spectral seam prior (`h3_continuity.trajectory_carry`)."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

import torch

from h3_continuity import conditioning, latents, store, timeline as rules, timeline_node, timing, trajectory_carry


def _rgb_to_h3_latent_24ch(
    rgb: torch.Tensor,
    *,
    is_phase0: bool = False,
) -> torch.Tensor:
    """Lift `[B, 3, H, W]` linear RGB into a 24-ch H3 latent `[B, 24, H, W]` such that
    `project_latent_to_rgb(z) == rgb`, adding realistic Phase-0 vs Phase-1..4 orthogonal channel offsets."""
    factors = trajectory_carry._H3_LATENT_RGB_FACTORS.to(device=rgb.device, dtype=torch.float32)  # [24, 3]
    bias = trajectory_carry._H3_LATENT_RGB_BIAS.to(device=rgb.device, dtype=torch.float32).view(1, 3, 1, 1)
    pinv = torch.linalg.pinv(factors)  # [3, 24]
    centered = rgb.float() - bias
    z = torch.einsum("bdhw,dc->bchw", centered, pinv)

    # Build a vector strictly in ker(factors^T) so Phase-0 vs Phase-1..4 has realistic non-RGB channel baseline shift
    raw_orth = torch.linspace(-0.4, 0.4, 24, device=rgb.device, dtype=torch.float32).view(24, 1)
    proj = factors @ (pinv @ raw_orth)
    orth_vec = (raw_orth - proj).view(1, 24, 1, 1)
    phase_offset = (0.35 if is_phase0 else -0.10) * orth_vec
    return z + phase_offset


def _render_panning_rgb_at_frame(
    frame_t: float,
    height: int,
    width: int,
    *,
    vx: float,
    vy: float,
    device: torch.device | str = "cpu",
) -> torch.Tensor:
    """Analytic sub-pixel smooth room background + localized Gaussian subject moving by `(vx, vy)` cells/frame."""
    ys = torch.arange(height, device=device, dtype=torch.float32)
    xs = torch.arange(width, device=device, dtype=torch.float32)
    yy, xx = torch.meshgrid(ys, xs, indexing="ij")

    # Center landmark trajectory around frame 32 so trailing tokens (23.5..38) and seam (39..43) stay well inside canvas
    dt = float(frame_t) - 32.0
    sx = xx - float(vx) * dt
    sy = yy - float(vy) * dt

    # Multi-scale smooth room structure + bright Gaussian landmark
    cx = 0.48 * float(width - 1)
    cy = 0.50 * float(height - 1)
    r2 = ((sx - cx) ** 2 + (sy - cy) ** 2) / max(4.0, 0.03 * float(height * width))
    blob = torch.exp(-r2)

    room_r = 0.35 * torch.sin(2.0 * 3.14159265 * sx / float(width)) + 0.25 * torch.cos(2.0 * 3.14159265 * sy / float(height))
    room_g = 0.30 * torch.cos(2.0 * 3.14159265 * (sx + 0.5 * sy) / float(width))
    room_b = -0.25 * torch.sin(2.0 * 3.14159265 * sy / float(height))

    r = room_r + 0.85 * blob
    g = room_g + 0.55 * blob
    b = room_b - 0.35 * blob
    return torch.stack((r, g, b), dim=0).unsqueeze(0)  # [1, 3, H, W]


def _build_h3_panning_latents(
    num_tokens: int,
    height: int,
    width: int,
    *,
    vx: float,
    vy: float,
    start_phase: int = 0,
) -> tuple[torch.Tensor, list[float]]:
    """Synthesize `[1, 24, num_tokens, H, W]` H3 latents sampled on exact `(1, 4, 4, 4, 4)` centroids."""
    durations = trajectory_carry.token_frame_durations(num_tokens, start_phase=start_phase)
    centers = trajectory_carry.token_center_frames(num_tokens, start_phase=start_phase)
    frames = []
    for f_center, dur in zip(centers, durations):
        rgb = _render_panning_rgb_at_frame(f_center, height, width, vx=vx, vy=vy)
        z_t = _rgb_to_h3_latent_24ch(rgb, is_phase0=(dur == 1))
        frames.append(z_t)
    return torch.stack(frames, dim=2), centers


def _blob_centroid_xy(z_token: torch.Tensor) -> tuple[float, float]:
    """Landmark peak centroid `(x, y)` using a fixed constant threshold so bilinear interpolation never shifts cutoff."""
    z4 = z_token[:, :, 0] if z_token.ndim == 5 else z_token
    rgb = trajectory_carry.project_latent_to_rgb(z4)
    signal = rgb[0, 0] + rgb[0, 1] - rgb[0, 2]  # blob is +1.75 here while room background stays bounded
    heat = (signal - 0.85).clamp_min(0.0).pow(2)
    total = float(heat.sum().item())
    h, w = heat.shape
    ys = torch.arange(h, dtype=torch.float32)
    xs = torch.arange(w, dtype=torch.float32)
    yy, xx = torch.meshgrid(ys, xs, indexing="ij")
    cx = float((heat * xx).sum().item()) / max(total, 1e-8)
    cy = float((heat * yy).sum().item()) / max(total, 1e-8)
    return cx, cy


class TestH3PhaseGridArithmetic(unittest.TestCase):
    def test_12_token_39f_and_5_token_seam_offsets_respect_1_4_4_4_4_grid(self):
        durations = trajectory_carry.token_frame_durations(12, start_phase=0)
        self.assertEqual(durations, [1, 4, 4, 4, 4, 1, 4, 4, 4, 4, 1, 4])
        self.assertEqual(sum(durations), 39)

        centers = trajectory_carry.token_center_frames(12, start_phase=0)
        self.assertAlmostEqual(centers[0], 0.0)
        self.assertAlmostEqual(centers[5], 17.0)
        self.assertAlmostEqual(centers[10], 34.0)  # Phase-0 (frame 34)
        self.assertAlmostEqual(centers[11], 36.5)  # Phase-1 (frames 35..38)

        # Generated tokens 12..16 have phases (2, 3, 4, 0, 1) -> durations (4, 4, 4, 1, 4) = 17f
        offsets = trajectory_carry.generated_token_frame_offsets(5, ctx_tok=12, start_phase=0)
        self.assertEqual(offsets, [4.0, 8.0, 12.0, 14.5, 17.0])
        # Token 15 (m=3, Phase-0) sits at 36.5 + 14.5 = 51.0 -> exact 17.0 frames after Phase-0 token 10 (34.0)
        self.assertAlmostEqual(centers[11] + offsets[3] - centers[10], 17.0)
        # Token 16 (m=4, Phase-1) sits at 36.5 + 17.0 = 53.5 -> exact 17.0 frames after Phase-1 token 11 (36.5)
        self.assertAlmostEqual(offsets[4], 17.0)

    def test_damped_step_gain_preserves_unit_seam_step_and_geometric_decay(self):
        gamma = 0.65
        self.assertAlmostEqual(trajectory_carry.damped_step_gain(0.0, gamma), 0.0)
        self.assertAlmostEqual(trajectory_carry.damped_step_gain(1.0, gamma), 1.0, places=6)
        for tau in range(1, 6):
            inc = trajectory_carry.damped_step_gain(tau + 1, gamma) - trajectory_carry.damped_step_gain(tau, gamma)
            self.assertAlmostEqual(inc, gamma**tau, places=5)
        self.assertLess(trajectory_carry.damped_step_gain(100.0, gamma), 1.0 / (1.0 - gamma) + 1e-5)


class TestPhaseAwareFlowAndVelocity(unittest.TestCase):
    def test_subpixel_and_fast_pan_flow_normalized_per_frame_across_uneven_h3_phases(self):
        # Sub-pixel pan (+0.32, -0.18) cells/frame across 12 tokens (39f) with Phase-0 non-RGB baseline shifts
        z_sub, _ = _build_h3_panning_latents(12, 24, 32, vx=0.32, vy=-0.18)
        est_sub = trajectory_carry.estimate_trailing_trajectory(z_sub)
        self.assertTrue(est_sub.is_moving)
        # Interior flow mean should closely match (+0.32, -0.18) cells/frame
        mean_ux = float(est_sub.flow[0, 0, 4:-4, 4:-4].mean().item())
        mean_uy = float(est_sub.flow[0, 1, 4:-4, 4:-4].mean().item())
        self.assertAlmostEqual(mean_ux, 0.32, delta=0.07)
        self.assertAlmostEqual(mean_uy, -0.18, delta=0.07)

        # Newly-entering left border on rightward motion (`vx = +0.75`) is gated down by `compute_occlusion_gate`,
        # while coherent interior stays high (`> 0.85`)
        occ_fast = trajectory_carry.compute_occlusion_gate(
            torch.tensor([[[[0.75]]]], dtype=torch.float32).expand(1, 1, 24, 36).repeat(1, 2, 1, 1)
            * torch.tensor([1.0, 0.0]).view(1, 2, 1, 1),
            lead_frames=2.5,
        )
        self.assertLess(float(occ_fast[0, 0, 12, 0].item()), 0.30)
        self.assertGreater(float(occ_fast[0, 0, 12, 18].item()), 0.95)

        # Fast multi-cell pan (+0.75, 0.0) cells/frame = +3.0 cells per 4-frame token (tests FFT phase-corr prior)
        z_fast, _ = _build_h3_panning_latents(12, 24, 36, vx=0.75, vy=0.0)
        est_fast = trajectory_carry.estimate_trailing_trajectory(z_fast)
        self.assertTrue(est_fast.is_moving)
        self.assertAlmostEqual(est_fast.global_translation[0], 0.75, delta=0.10)
        fast_ux = float(est_fast.flow[0, 0, 4:-4, 6:-6].mean().item())
        self.assertAlmostEqual(fast_ux, 0.75, delta=0.12)

    def test_stationary_sequence_ignores_phase0_orthogonal_offset_and_stays_below_threshold(self):
        z_stat, _ = _build_h3_panning_latents(12, 20, 28, vx=0.0, vy=0.0)
        est_stat = trajectory_carry.estimate_trailing_trajectory(z_stat)
        self.assertFalse(est_stat.is_moving)
        self.assertLess(est_stat.flow_speed, 1e-4)
        self.assertLess(est_stat.velocity_ratio, 1e-4)

    def test_huber_clamp_bounds_single_frame_flicker_spike(self):
        z_clean, _ = _build_h3_panning_latents(12, 16, 20, vx=0.20, vy=0.0)
        z_flicker = z_clean.clone()
        # Inject an extreme localized flicker spike on the closing token
        z_flicker[:, :, -1, 6:10, 8:12] += 50.0
        est = trajectory_carry.estimate_trailing_trajectory(z_flicker, huber_scale=0.35)
        ch_std = z_flicker[:, :, -1].std(dim=(-2, -1), keepdim=True, unbiased=False).clamp_min(1e-3)
        bound = float((ch_std * 0.35).max().item()) + 1e-4
        self.assertLessEqual(float(est.phase_velocity.abs().max().item()), bound)

    def test_localized_moving_subject_advances_on_static_background(self):
        # Static background + small Gaussian subject moving right at +0.45 cells/frame
        h, w = 24, 32
        ys = torch.arange(h, dtype=torch.float32)
        xs = torch.arange(w, dtype=torch.float32)
        yy, xx = torch.meshgrid(ys, xs, indexing="ij")
        static_bg = 0.25 * torch.sin(2.0 * 3.14159265 * xx / w) + 0.20 * torch.cos(2.0 * 3.14159265 * yy / h)

        durations = trajectory_carry.token_frame_durations(12)
        centers = trajectory_carry.token_center_frames(12)
        toks = []
        for fc, dur in zip(centers, durations):
            bx = 7.0 + 0.45 * fc
            by = 12.0
            blob = 1.4 * torch.exp(-((xx - bx) ** 2 + (yy - by) ** 2) / 5.5)
            rgb = torch.stack((static_bg + blob, static_bg * 0.5 + 0.6 * blob, -0.3 * static_bg), dim=0).unsqueeze(0)
            toks.append(_rgb_to_h3_latent_24ch(rgb, is_phase0=(dur == 1)))
        z_seq = torch.stack(toks, dim=2)

        # Prev[-1] is frame 38 (bx = 7 + 0.45*38 = 24.1); frame 39 has bx = 24.55; +3 frames has bx = 25.45
        rgb_38 = torch.stack(
            (
                static_bg + 1.4 * torch.exp(-((xx - (7.0 + 0.45 * 38.0)) ** 2 + (yy - 12.0) ** 2) / 5.5),
                static_bg * 0.5 + 0.84 * torch.exp(-((xx - (7.0 + 0.45 * 38.0)) ** 2 + (yy - 12.0) ** 2) / 5.5),
                -0.3 * static_bg,
            ),
            dim=0,
        ).unsqueeze(0)
        base_38 = _rgb_to_h3_latent_24ch(rgb_38, is_phase0=True).unsqueeze(2)

        est = trajectory_carry.estimate_trailing_trajectory(z_seq)
        self.assertTrue(est.is_moving)
        warped, _ = trajectory_carry.extrapolate_kinematic_guide_latent(base_38, z_seq, estimate=est, lead_frames=2.0)

        # Measure peak x position of the bright subject before vs after forward kinematic warp
        rgb_before = trajectory_carry.project_latent_to_rgb(base_38[:, :, 0])[0, 0] - static_bg
        rgb_after = trajectory_carry.project_latent_to_rgb(warped[:, :, 0])[0, 0] - static_bg
        w_before = rgb_before.clamp_min(0.0).pow(2)
        w_after = rgb_after.clamp_min(0.0).pow(2)
        x_before = float((w_before * xx).sum() / w_before.sum())
        x_after = float((w_after * xx).sum() / w_after.sum())
        self.assertGreater(x_after - x_before, 0.30)


class TestKinematicContinuationGuide(unittest.TestCase):
    def test_panning_sequence_advances_across_ctx_tok_instead_of_1_frame_seam_freeze(self):
        # 12 carried tokens (frames 0..38); frame 38 is prev[-1], frame 39 is `carried` (first generated frame)
        vx, vy = 0.45, -0.25
        h, w = 24, 32
        z_carried, _ = _build_h3_panning_latents(12, h, w, vx=vx, vy=vy)

        z_prev_last = _rgb_to_h3_latent_24ch(
            _render_panning_rgb_at_frame(38.0, h, w, vx=vx, vy=vy), is_phase0=True
        ).unsqueeze(2)
        z_true_39 = _rgb_to_h3_latent_24ch(
            _render_panning_rgb_at_frame(39.0, h, w, vx=vx, vy=vy), is_phase0=True
        ).unsqueeze(2)
        z_frame_37 = _rgb_to_h3_latent_24ch(
            _render_panning_rgb_at_frame(37.0, h, w, vx=vx, vy=vy), is_phase0=True
        ).unsqueeze(2)

        # Static duplicate guide pins z_prev_last onto frame 39 -> seam velocity == 0.0!
        c37_x, c37_y = _blob_centroid_xy(z_frame_37)
        c38_x, c38_y = _blob_centroid_xy(z_prev_last)
        c_static_x, c_static_y = _blob_centroid_xy(z_prev_last)
        v_static = ((c_static_x - c38_x) ** 2 + (c_static_y - c38_y) ** 2) ** 0.5
        self.assertAlmostEqual(v_static, 0.0, places=6)

        # Kinematic continuation guide extrapolates smoothly across frame 38 -> 39 (`v > 0`)
        z_kinematic, est = trajectory_carry.extrapolate_kinematic_guide_latent(
            z_prev_last, z_carried, lead_frames=1.0
        )
        self.assertTrue(est.is_moving)
        c39_x, c39_y = _blob_centroid_xy(z_kinematic)
        c_true_x, c_true_y = _blob_centroid_xy(z_true_39)

        incoming_dx = c38_x - c37_x
        incoming_dy = c38_y - c37_y
        seam_dx = c39_x - c38_x
        seam_dy = c39_y - c38_y
        v_seam = (seam_dx**2 + seam_dy**2) ** 0.5

        self.assertGreater(v_seam, 0.35)
        self.assertAlmostEqual(seam_dx, incoming_dx, delta=0.12)
        self.assertAlmostEqual(seam_dy, incoming_dy, delta=0.12)
        self.assertAlmostEqual(c39_x, c_true_x, delta=0.12)
        self.assertAlmostEqual(c39_y, c_true_y, delta=0.12)

        # Interior RGB reconstruction error vs true frame 39 drops sharply compared to static prev[-1]
        rgb_static = trajectory_carry.project_latent_to_rgb(z_prev_last[:, :, 0])[:, :, 2:-2, 2:-2]
        rgb_kin = trajectory_carry.project_latent_to_rgb(z_kinematic[:, :, 0])[:, :, 2:-2, 2:-2]
        rgb_true = trajectory_carry.project_latent_to_rgb(z_true_39[:, :, 0])[:, :, 2:-2, 2:-2]
        err_static = float((rgb_static - rgb_true).abs().mean().item())
        err_kin = float((rgb_kin - rgb_true).abs().mean().item())
        self.assertLess(err_kin, 0.40 * err_static)

    def test_conditioning_continuation_guide_preserves_static_hold_and_warps_moving_shot(self):
        h, w = 20, 28
        z_static, _ = _build_h3_panning_latents(12, h, w, vx=0.0, vy=0.0)
        z_moving, _ = _build_h3_panning_latents(12, h, w, vx=0.40, vy=0.0)

        prev_last_lat = _rgb_to_h3_latent_24ch(
            _render_panning_rgb_at_frame(38.0, h, w, vx=0.40, vy=0.0), is_phase0=True
        ).unsqueeze(2)
        guide_img = torch.ones((1, h * 16, w * 16, 3), dtype=torch.float32) * 0.5
        dummy_latent = {"samples": object()}

        class _FakeCoreWithLatent:
            def __init__(self):
                self.calls = 0

            class MiniMaxH3AddGuide:
                pass

            def make(self):
                outer = self

                class _AddGuide:
                    @staticmethod
                    def execute(positive, latent, frame_idx, vae=None, image=None):
                        outer.calls += 1
                        kfs = list(positive[0][1].get("minimax_keyframes", []))
                        kfs.append({"resolved_frame_index": frame_idx, "latent": prev_last_lat.clone()})
                        return types.SimpleNamespace(args=([[positive[0][0], {**positive[0][1], "minimax_keyframes": kfs}]],))

                self.MiniMaxH3AddGuide = _AddGuide
                return self

        fake_core = _FakeCoreWithLatent().make()
        base_pos = [[torch.zeros(1, 4), {}]]

        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            # 1. Stationary clip -> exact bit-identical static prev[-1] latent
            pos_static = conditioning.continuation_guide(
                base_pos, dummy_latent, object(), 39, guide_img, carried_video=z_static
            )
            kf_static = pos_static[0][1]["minimax_keyframes"][0]
            self.assertEqual(kf_static["resolved_frame_index"], 39)
            self.assertNotIn("h3c_kinematic_guide", kf_static)
            self.assertTrue(torch.equal(kf_static["latent"], prev_last_lat))

            # 2. Moving clip -> kinematically forward-warped latent (`v > 0` across seam)
            pos_moving = conditioning.continuation_guide(
                base_pos, dummy_latent, object(), 39, guide_img, carried_video=z_moving
            )
            kf_moving = pos_moving[0][1]["minimax_keyframes"][0]
            self.assertEqual(kf_moving["resolved_frame_index"], 39)
            self.assertTrue(kf_moving.get("h3c_kinematic_guide"))
            self.assertFalse(torch.equal(kf_moving["latent"], prev_last_lat))
            x_static, _ = _blob_centroid_xy(kf_static["latent"])
            x_moving, _ = _blob_centroid_xy(kf_moving["latent"])
            self.assertGreater(x_moving - x_static, 0.30)

            # 3. Moving clip with image=None (e.g. `auto` mode on moving ref2va) -> zero-VAE pure-latent kinematic guide
            calls_before = fake_core.calls
            pos_pure = conditioning.continuation_guide(
                base_pos, dummy_latent, None, 39, None, carried_video=z_moving, exit_motion=4.8
            )
            self.assertEqual(fake_core.calls, calls_before)  # Zero AddGuide / VAE encode calls!
            kf_pure = pos_pure[0][1]["minimax_keyframes"][0]
            self.assertEqual(kf_pure["resolved_frame_index"], 39)
            self.assertTrue(kf_pure.get("h3c_kinematic_guide"))
            self.assertEqual(tuple(kf_pure["latent"].shape), (1, 24, 1, h, w))

    def test_timeline_node_resolve_continuation_guide_backward_compat_and_carried_video(self):
        tmp = tempfile.mkdtemp(prefix="h3c-traj-guide-")
        try:
            z_moving, _ = _build_h3_panning_latents(12, 16, 24, vx=0.40, vy=0.0)
            z_static, _ = _build_h3_panning_latents(12, 16, 24, vx=0.0, vy=0.0)
            mv_entry = {"stem": "seg_0001", "exit_motion": 4.5}
            st_entry = {"stem": "seg_0002", "exit_motion": 0.2}

            # Legacy callers without carried_video remain 100% unchanged
            self.assertEqual(timeline_node.resolve_continuation_guide(False, tmp, st_entry), (False, None))
            self.assertEqual(timeline_node.resolve_continuation_guide(True, tmp, mv_entry), (True, None))
            use_auto_mv, note_auto_mv = timeline_node.resolve_continuation_guide("auto", tmp, mv_entry, box_mode="ref2va")
            self.assertFalse(use_auto_mv)
            self.assertIn("auto-disabled", note_auto_mv)

            # With carried_video: stationary clip keeps clean static guide; moving clip reports kinematic handover
            self.assertEqual(
                timeline_node.resolve_continuation_guide(True, tmp, st_entry, carried_video=z_static),
                (True, None),
            )
            use_kin, note_kin = timeline_node.resolve_continuation_guide(True, tmp, mv_entry, carried_video=z_moving)
            self.assertTrue(use_kin)
            self.assertIn("kinematic velocity handover", note_kin)

            use_ref_kin, note_ref_kin = timeline_node.resolve_continuation_guide(
                "auto", tmp, mv_entry, box_mode="ref2va", carried_video=z_moving
            )
            self.assertFalse(use_ref_kin)
            self.assertIn("auto-disabled", note_ref_kin)
            self.assertIn("kinematic latent handover", note_ref_kin)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestFreeInitSpectralSeamPrior(unittest.TestCase):
    def test_spherical_freeinit_preserves_exact_n01_norms_and_zero_carry_err(self):
        gen = torch.Generator().manual_seed(20261225)
        ctx_tok = 12
        total_tok = 22
        seam_tok = 5
        h, w = 24, 32

        z_carried, _ = _build_h3_panning_latents(ctx_tok, h, w, vx=0.35, vy=-0.15)
        eps = torch.randn((1, 24, total_tok, h, w), generator=gen, dtype=torch.float32)

        seeded = trajectory_carry.build_freeinit_seam_noise(
            eps,
            z_carried,
            seam_tokens=seam_tok,
            strength=0.45,
            damping=0.65,
        )
        self.assertEqual(tuple(seeded.shape), tuple(eps.shape))

        # 1. Exact `carryErr == 0.0` on `:ctx_tok` AND untouched body tokens `ctx_tok + seam_tok:`
        carry_err = float((seeded[:, :, :ctx_tok] - eps[:, :, :ctx_tok]).abs().max().item())
        tail_err = float((seeded[:, :, ctx_tok + seam_tok :] - eps[:, :, ctx_tok + seam_tok :]).abs().max().item())
        self.assertEqual(carry_err, 0.0)
        self.assertEqual(tail_err, 0.0)

        # 2. Exact per-token N(0, 1) sample mean, std, and L2 norm preservation across all 5 seam tokens (17f)
        for t_idx in range(ctx_tok, ctx_tok + seam_tok):
            tok_src = eps[:, :, t_idx]
            tok_out = seeded[:, :, t_idx]
            self.assertAlmostEqual(float(tok_out.mean().item()), float(tok_src.mean().item()), places=5)
            self.assertAlmostEqual(float(tok_out.std(unbiased=False).item()), float(tok_src.std(unbiased=False).item()), places=5)
            self.assertAlmostEqual(
                float(torch.linalg.vector_norm(tok_out).item()),
                float(torch.linalg.vector_norm(tok_src).item()),
                delta=1e-3,
            )
            # And confirm actual Gaussian N(0, 1) distribution statistics (~0 mean, ~1 variance)
            self.assertAlmostEqual(float(tok_out.mean().item()), 0.0, delta=0.03)
            self.assertAlmostEqual(float(tok_out.var(unbiased=False).item()), 1.0, delta=0.04)

        # 3. Low-frequency spectral correlation with extrapolated trajectory is strongly positive vs ~0 for raw white noise
        extrap_seam, _ = trajectory_carry.extrapolate_seam_trajectory(z_carried, seam_tokens=seam_tok)
        p_mean = extrap_seam.mean(dim=(1, 3, 4), keepdim=True)
        p_std = extrap_seam.std(dim=(1, 3, 4), keepdim=True, unbiased=False).clamp_min(1e-6)
        p_norm = (extrap_seam - p_mean) / p_std

        lp_mask = trajectory_carry._butterworth_3d_lowpass_mask(seam_tok, h, w, device=eps.device)
        target_lp = torch.fft.irfftn(torch.fft.rfftn(p_norm, dim=(-3, -2, -1)) * lp_mask, s=(seam_tok, h, w), dim=(-3, -2, -1))
        seeded_lp = torch.fft.irfftn(
            torch.fft.rfftn(seeded[:, :, ctx_tok : ctx_tok + seam_tok], dim=(-3, -2, -1)) * lp_mask,
            s=(seam_tok, h, w),
            dim=(-3, -2, -1),
        )
        raw_lp = torch.fft.irfftn(
            torch.fft.rfftn(eps[:, :, ctx_tok : ctx_tok + seam_tok], dim=(-3, -2, -1)) * lp_mask,
            s=(seam_tok, h, w),
            dim=(-3, -2, -1),
        )

        cos_seeded = float(torch.nn.functional.cosine_similarity(seeded_lp.reshape(1, -1), target_lp.reshape(1, -1)).item())
        cos_raw = float(torch.nn.functional.cosine_similarity(raw_lp.reshape(1, -1), target_lp.reshape(1, -1)).item())
        self.assertGreater(cos_seeded, 0.35)
        self.assertGreater(cos_seeded - cos_raw, 0.30)

    def test_zero_strength_identity_and_bf16_fp16_tiny_tensor_safety(self):
        gen = torch.Generator().manual_seed(99)
        z_carried, _ = _build_h3_panning_latents(7, 16, 20, vx=0.25, vy=0.10)
        eps = torch.randn((1, 24, 12, 16, 20), generator=gen)

        ident = trajectory_carry.build_freeinit_seam_noise(eps, z_carried, strength=0.0)
        self.assertTrue(torch.equal(ident, eps))

        for dt in (torch.float16, torch.bfloat16):
            z_dt = z_carried.to(dtype=dt)
            eps_dt = eps.to(dtype=dt)
            out_dt = trajectory_carry.build_freeinit_seam_noise(eps_dt, z_dt, strength=0.35)
            self.assertEqual(out_dt.dtype, dt)
            self.assertTrue(bool(torch.isfinite(out_dt).all()))
            self.assertTrue(torch.equal(out_dt[:, :, :7], eps_dt[:, :, :7]))

            base_kf = z_dt[:, :, -1:]
            warped_dt, _ = trajectory_carry.extrapolate_kinematic_guide_latent(base_kf, z_dt, lead_frames=1.0)
            self.assertEqual(warped_dt.dtype, dt)
            self.assertTrue(bool(torch.isfinite(warped_dt).all()))

        # Tiny 2x2 latent safety (used by several mock Timeline tests)
        tiny_carry = torch.zeros((1, 24, 2, 2, 2), dtype=torch.float32)
        tiny_est = trajectory_carry.estimate_trailing_trajectory(tiny_carry)
        self.assertFalse(tiny_est.is_moving)
        tiny_eps = torch.randn((1, 24, 7, 2, 2), generator=gen)
        tiny_out = trajectory_carry.build_freeinit_seam_noise(tiny_eps, tiny_carry, strength=0.35)
        self.assertTrue(torch.equal(tiny_out[:, :, :2], tiny_eps[:, :, :2]))


class TestEndToEndTimelineExecuteKinematicHandover(unittest.TestCase):
    def test_timeline_execute_applies_kinematic_guide_on_moving_continuation_and_keeps_carry_exact(self):
        import comfy.nested_tensor

        tmp = tempfile.mkdtemp(prefix="h3c-tl-kinematic-")
        seq_root = os.path.join(tmp, "sequences")
        folder = os.path.join(seq_root, "seq_kin")
        os.makedirs(folder, exist_ok=True)
        try:
            h_lat, w_lat = 16, 24
            width, height = w_lat * 16, h_lat * 16
            # Box 1 rendered: 39f (12 tokens) moving pan
            v_prev, _ = _build_h3_panning_latents(12, h_lat, w_lat, vx=0.40, vy=0.0)
            a_prev = torch.zeros((1, 32, 2, timing.ticks_for_frames(39)), dtype=torch.float32)

            doc = {
                "version": 1,
                "boxes": [
                    {"id": "a", "frames": 39, "prompt": "Camera pans right across studio.", "seed": 1, "cut": True},
                    {"id": "b", "frames": 34, "prompt": "Continue camera pan right.", "seed": 2, "cut": False},
                ],
            }
            parsed = rules.parse(json.dumps(doc))
            plan0 = rules.plan_box(parsed, 0, 22, False, width, height, "match", {}, {})
            mh = timeline_node.MediaHashes({}, {})
            guide_png = torch.full((1, height, width, 3), 0.4, dtype=torch.float32)

            entry_a = {
                "index": 1,
                "stem": "seg_0001",
                "created": "2026-12-25T12:00:00",
                "frames": 39,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": width,
                "latent_height": height,
                "exit_motion": 5.2,
                "video": {"file": "seg_0001.mp4", "frames": 39, "fps": 24.0, "width": width, "height": height},
                "timeline": {
                    "box": "a",
                    "layout": plan0.layout,
                    "mode": plan0.slots.mode,
                    "settings": plan0.settings,
                    "media": mh.of(plan0.slots),
                    "references": mh.of(plan0.slots, keyframes=False),
                    "guide_chain": rules.guide_chain(parsed, 0, 22),
                    "seed": 1,
                },
            }
            store.save_segment(folder, entry_a, v_prev, a_prev, None)
            store.save_last_frame(folder, entry_a, guide_png)
            with open(os.path.join(folder, "seg_0001.mp4"), "wb") as fh:
                fh.write(b"stub")
            store.write_manifest(folder, {"version": 1, "name": "seq_kin", "segments": [entry_a], "takes": []})

            prev_last_lat = _rgb_to_h3_latent_24ch(
                _render_panning_rgb_at_frame(38.0, h_lat, w_lat, vx=0.40, vy=0.0), is_phase0=True
            ).unsqueeze(2)

            class _FakeClip:
                def tokenize(self, prompt, **kwargs):
                    return prompt

                def encode_from_tokens_scheduled(self, tokens):
                    return [[torch.zeros((1, 4, 8)), {}]]

            class _FakeCore:
                class MiniMaxH3ImageToVideo:
                    @staticmethod
                    def execute(clip, vae, prompt, w_px, h_px, length, first_frame=None, last_frame=None):
                        cond = clip.encode_from_tokens_scheduled(clip.tokenize(prompt))
                        t_tok = timing.tokens_for_frames(length)
                        t_aud = timing.ticks_for_frames(length)
                        lat = {
                            "samples": comfy.nested_tensor.NestedTensor(
                                (
                                    torch.zeros((1, 24, t_tok, h_px // 16, w_px // 16)),
                                    torch.zeros((1, 32, 2, t_aud)),
                                )
                            )
                        }
                        return types.SimpleNamespace(args=(cond, lat))

                class MiniMaxH3AddGuide:
                    @staticmethod
                    def execute(positive, latent, frame_idx, vae=None, image=None):
                        kfs = list(positive[0][1].get("minimax_keyframes", []))
                        kfs.append({"resolved_frame_index": frame_idx, "latent": prev_last_lat.clone()})
                        return types.SimpleNamespace(
                            args=([[positive[0][0], {**positive[0][1], "minimax_keyframes": kfs}]],)
                        )

            with mock.patch.object(conditioning, "_core", return_value=_FakeCore), \
                    mock.patch("h3_continuity.nodes.sequences_root", return_value=seq_root), \
                    mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None), \
                    mock.patch.object(timeline_node, "_status", return_value={"boxes": [{}, {}]}):
                out = timeline_node.H3C_Timeline.execute(
                    clip=_FakeClip(),
                    vae=object(),
                    name="seq_kin",
                    width=width,
                    height=height,
                    context_frames=22,
                    carry_audio=False,
                    ref_image_size="match",
                    timeline=json.dumps(doc),
                )

            positive, _, latent_out, segment, _, _, info = out.args
            kfs = positive[0][1].get("minimax_keyframes", [])
            self.assertEqual(len(kfs), 1)
            self.assertEqual(kfs[0]["resolved_frame_index"], 22)
            self.assertTrue(kfs[0].get("h3c_kinematic_guide"))
            self.assertIn("kinematic velocity handover", info)

            # Carried prefix tokens (:7 for 22f) remain 100% bit-exact (`carryErr == 0.0`)
            out_video, out_audio = latents.split_h3_latent(latent_out, "test")
            carry_diff = latents.carried_difference(out_video, out_audio, segment.carried_video, None)
            self.assertEqual(carry_diff, 0.0)
            self.assertTrue(torch.equal(out_video[:, :, :7], v_prev[:, :, -7:]))

            # And guide centroid at frame 22 advanced forward relative to static prev_last_lat
            x_before, _ = _blob_centroid_xy(prev_last_lat)
            x_after, _ = _blob_centroid_xy(kfs[0]["latent"])
            self.assertGreater(x_after - x_before, 0.25)

            # Explicit `continuation_guide: False` injects zero guide keyframes even on moving continuations
            doc_off = {**doc, "continuation_guide": False}
            with mock.patch.object(conditioning, "_core", return_value=_FakeCore), \
                    mock.patch("h3_continuity.nodes.sequences_root", return_value=seq_root), \
                    mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None), \
                    mock.patch.object(timeline_node, "_status", return_value={"boxes": [{}, {}]}):
                out_off = timeline_node.H3C_Timeline.execute(
                    clip=_FakeClip(),
                    vae=object(),
                    name="seq_kin",
                    width=width,
                    height=height,
                    context_frames=22,
                    carry_audio=False,
                    ref_image_size="match",
                    timeline=json.dumps(doc_off),
                )
            self.assertEqual(out_off.args[0][0][1].get("minimax_keyframes", []), [])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
