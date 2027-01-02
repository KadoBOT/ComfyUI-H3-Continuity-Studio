"""Unit tests for spatial-mask-aware H3C_ContinuityProtection on chunk patches."""

from __future__ import annotations

import unittest
from unittest import mock

import torch
from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()
from comfy.nested_tensor import NestedTensor
from h3_continuity import latents, nodes, protection, timing
from tests.python.test_protection_latent import carried
from tests.python.test_protection_sampling import patcher, run


def make_spatial_patch(
    *,
    ending: bool = True,
    patch_kind: str = "ai_chunk",
    has_spatial_mask: bool = True,
    mask_pattern: str = "half",
    dtype: torch.dtype = torch.float32,
):
    """Build a native mid-clip or suffix chunk patch latent + SegmentPlan with a binary 5D spatial mask."""
    torch.manual_seed(42)
    latent, plan, front = carried(context=39, ending=ending, dtype=dtype)
    video, audio = latent["samples"].tensors
    ctx_tok = plan.carried_video.shape[2]
    end_tok = plan.ending_video.shape[2] if plan.ending_video is not None else 0
    total_tok = video.shape[2]
    gen_end = total_tok - end_tok
    h_lat, w_lat = video.shape[3], video.shape[4]

    base_video = torch.randn_like(video) * 0.5 + 0.1
    base_video[:, :, :ctx_tok] = plan.carried_video
    if end_tok > 0:
        base_video[:, :, gen_end:] = plan.ending_video

    spatial_grid = torch.zeros((1, 1, total_tok, h_lat, w_lat), dtype=torch.float32)
    if mask_pattern == "half":
        spatial_grid[:, :, ctx_tok:gen_end, :, w_lat // 2 :] = 1.0
    elif mask_pattern == "empty":
        pass
    elif mask_pattern == "partial_empty_tokens":
        # Leave the first two edit tokens (covering phase-1 and phase-0) completely empty.
        spatial_grid[:, :, ctx_tok + 2 : gen_end, :, w_lat // 2 :] = 1.0
    elif mask_pattern == "phase0_empty":
        for tok in range(ctx_tok, gen_end):
            if tok % 5 != 0:
                spatial_grid[:, :, tok, :, w_lat // 2 :] = 1.0
    elif mask_pattern == "single_pixel":
        spatial_grid[:, :, ctx_tok:gen_end, 0, 0] = 1.0
    elif mask_pattern == "all_ones":
        spatial_grid[:, :, ctx_tok:gen_end] = 1.0
    else:
        raise ValueError(f"Unknown mask_pattern: {mask_pattern}")

    latent = latents.apply_spatial_mask(
        latent,
        base_video,
        spatial_grid,
        edit_start_token=ctx_tok,
        edit_end_token=gen_end,
        node="H3 Timeline",
    )

    plan.timeline = {
        "patch": "patch_spatial_1",
        "box": "box_1",
        "patch_kind": patch_kind,
    }
    if has_spatial_mask:
        plan.timeline["has_spatial_mask"] = True
        plan.protection_source["has_spatial_mask"] = True
    return latent, plan, front, base_video, ctx_tok, gen_end


class ProtectionSpatialMaskTest(unittest.TestCase):
    def test_patch_source_info_propagates_has_spatial_mask(self):
        base_entry = {
            "index": 1,
            "stem": "seg_0001",
            "created": "take1",
            "frames": 90,
            "context_frames": 0,
            "latent_width": 64,
            "latent_height": 64,
            "timeline": {"box": "a", "layout": "l1"},
        }
        masked = protection.patch_source_info(
            None, 0, base_entry, has_prefix_pin=True, has_suffix_pin=True, has_spatial_mask=True
        )
        self.assertEqual(masked["status"], "ready")
        self.assertIs(masked["has_spatial_mask"], True)

        unmasked = protection.patch_source_info(
            None, 0, base_entry, has_prefix_pin=True, has_suffix_pin=False, has_spatial_mask=False
        )
        self.assertEqual(unmasked["status"], "ready")
        self.assertNotIn("has_spatial_mask", unmasked)

    def test_prepare_latent_accepts_binary_spatial_masks_on_midclip_and_suffix_patches(self):
        for ending in (True, False):
            for patch_kind in ("ai_chunk", "keyframe_chunk"):
                with self.subTest(ending=ending, patch_kind=patch_kind):
                    latent, plan, front, _, ctx_tok, gen_end = make_spatial_patch(
                        ending=ending, patch_kind=patch_kind, has_spatial_mask=True
                    )
                    prepared, originals = protection.prepare_latent(latent, plan, front)
                    self.assertTrue(torch.equal(originals, latent["samples"].tensors[0][:, :, :ctx_tok]))
                    vm = prepared["noise_mask"].tensors[0]
                    self.assertTrue(bool((vm[:, :, :ctx_tok] == 0).all()))
                    if gen_end < vm.shape[2]:
                        self.assertTrue(bool((vm[:, :, gen_end:] == 0).all()))
                    edit_vm = vm[:, :, ctx_tok:gen_end]
                    self.assertTrue(bool(((edit_vm == 0) | (edit_vm == 1)).all()))
                    self.assertTrue(bool((edit_vm == 0).any()))
                    self.assertTrue(bool((edit_vm == 1).any()))

    def test_prepare_latent_accepts_spatial_mask_declared_only_on_timeline(self):
        latent, plan, front, _, _, _ = make_spatial_patch(ending=True, has_spatial_mask=True)
        plan.protection_source.pop("has_spatial_mask", None)
        prepared, originals = protection.prepare_latent(latent, plan, front)
        self.assertIsNotNone(originals)
        self.assertIn("noise_mask", prepared)

    def test_prepare_latent_rejects_fractional_invalid_and_unmasked_edit_zeros(self):
        # 1. Unmasked segment with 0.0 inside edit span must still fail fast.
        latent, plan, front, _, ctx_tok, gen_end = make_spatial_patch(ending=True, has_spatial_mask=False)
        with self.assertRaisesRegex(ValueError, "video noise mask"):
            protection.prepare_latent(latent, plan, front)

        # 2. Fractional mask value inside edit span must fail even when has_spatial_mask=True.
        latent, plan, front, _, ctx_tok, gen_end = make_spatial_patch(ending=True, has_spatial_mask=True)
        vm, am = latent["noise_mask"].tensors
        vm[:, :, ctx_tok, 0, 0] = 0.5
        with self.assertRaisesRegex(ValueError, "video noise mask"):
            protection.prepare_latent(latent, plan, front)

        # 3. NaN or out-of-range values inside edit span must fail.
        for bad_val in (float("nan"), -1.0, 2.0):
            latent_b, plan_b, front_b, _, ctx_b, _ = make_spatial_patch(ending=True, has_spatial_mask=True)
            latent_b["noise_mask"].tensors[0][:, :, ctx_b, 0, 0] = bad_val
            with self.assertRaisesRegex(ValueError, "video noise mask"):
                protection.prepare_latent(latent_b, plan_b, front_b)

        # 4. Non-zero value in prefix or suffix pin must still fail even with has_spatial_mask=True.
        latent_p, plan_p, front_p, _, ctx_p, gen_end_p = make_spatial_patch(ending=True, has_spatial_mask=True)
        latent_p["noise_mask"].tensors[0][:, :, 0, 0, 0] = 1.0
        with self.assertRaisesRegex(ValueError, "video noise mask"):
            protection.prepare_latent(latent_p, plan_p, front_p)

        latent_s, plan_s, front_s, _, _, gen_end_s = make_spatial_patch(ending=True, has_spatial_mask=True)
        latent_s["noise_mask"].tensors[0][:, :, gen_end_s, 0, 0] = 1.0
        with self.assertRaisesRegex(ValueError, "video noise mask"):
            protection.prepare_latent(latent_s, plan_s, front_s)

    def test_stabilize_video_preserves_frozen_pixels_and_stabilizes_active_pixels_all_modes(self):
        torch.manual_seed(101)
        anchor = torch.randn(1, 24, 15, 6, 6) * 0.4 + 0.3
        carried_tail = torch.randn(1, 24, 12, 6, 6) * 0.4 + 0.25
        ending_head = torch.randn(1, 24, 7, 6, 6) * 0.4 + 0.25
        stats = protection.compute_phase_stats(anchor, abs_offset=0)
        tail_stats = protection.compute_carried_tail_stats(carried_tail)
        end_stats = protection.compute_ending_head_stats(ending_head, abs_offset=22)

        for dtype in (torch.float32, torch.bfloat16):
            for mode in protection.MODES:
                with self.subTest(mode=mode, dtype=dtype):
                    torch.manual_seed(202)
                    gen = (torch.randn(1, 24, 10, 6, 6) * 1.5 - 0.6).to(dtype)
                    gen[:, :12, :, ::2, ::2] += 1.2
                    mask = torch.zeros((1, 1, 10, 6, 6), dtype=torch.float32)
                    mask[:, :, :, :, 3:] = 1.0
                    frozen = mask < 0.5
                    active = mask > 0.5

                    out = protection._stabilize_video(
                        gen,
                        stats,
                        abs_offset=12,
                        strength=0.85,
                        mean_strength=0.85,
                        match_mean=(mode == "full"),
                        photometric=(mode == "photometric"),
                        tail_stats=tail_stats,
                        end_stats=end_stats,
                        same_shot=True,
                        seam_feather=protection.SEAM_FEATHER_TOKENS,
                        end_feather=protection.SEAM_FEATHER_TOKENS,
                        seam_ramp=protection.SEAM_RAMP_TOKENS,
                        end_ramp=protection.SEAM_RAMP_TOKENS,
                        local_mean=True,
                        phase1_std_headroom=protection.PHASE1_STD_HEADROOM,
                        spatial_mask=mask,
                    )
                    self.assertEqual(out.dtype, dtype)
                    self.assertTrue(bool(torch.isfinite(out).all()))
                    # Frozen 0.0 pixels are bit-exact.
                    self.assertTrue(torch.equal(out.masked_select(frozen.expand_as(out)), gen.masked_select(frozen.expand_as(gen))))
                    # Active 1.0 pixels are stabilized (changed and variance damped).
                    active_in = gen.float().masked_select(active.expand_as(gen))
                    active_out = out.float().masked_select(active.expand_as(out))
                    self.assertFalse(torch.equal(active_out, active_in))
                    self.assertLess(active_out.std().item(), active_in.std().item())

    def test_stabilize_video_empty_tokens_empty_phase_single_pixel_and_all_empty_masks(self):
        torch.manual_seed(303)
        anchor = torch.randn(1, 24, 15, 6, 6) * 0.4 + 0.2
        tail = torch.randn(1, 24, 12, 6, 6) * 0.4 + 0.2
        stats = protection.compute_phase_stats(anchor, abs_offset=0)
        tail_stats = protection.compute_carried_tail_stats(tail)
        gen = torch.randn(1, 24, 10, 6, 6) * 1.4 - 0.5

        masks = {
            "all_empty": torch.zeros((1, 1, 10, 6, 6)),
            "one_empty_token": torch.ones((1, 1, 10, 6, 6)),
            "phase0_empty": torch.zeros((1, 1, 10, 6, 6)),
            "single_pixel": torch.zeros((1, 1, 10, 6, 6)),
        }
        masks["one_empty_token"][:, :, 0] = 0.0
        masks["one_empty_token"][:, :, 3] = 0.0
        for k in range(10):
            if (12 + k) % 5 != 0:
                masks["phase0_empty"][:, :, k, :, 3:] = 1.0
        masks["single_pixel"][:, :, 1, 0, 0] = 1.0

        for name, mask in masks.items():
            for mode in protection.MODES:
                with self.subTest(mask=name, mode=mode):
                    out = protection._stabilize_video(
                        gen,
                        stats,
                        abs_offset=12,
                        strength=0.80,
                        mean_strength=0.80,
                        match_mean=(mode == "full"),
                        photometric=(mode == "photometric"),
                        tail_stats=tail_stats,
                        same_shot=True,
                        seam_feather=protection.SEAM_FEATHER_TOKENS,
                        seam_ramp=protection.SEAM_RAMP_TOKENS,
                        local_mean=True,
                        phase1_std_headroom=protection.PHASE1_STD_HEADROOM,
                        spatial_mask=mask,
                    )
                    self.assertTrue(bool(torch.isfinite(out).all()))
                    frozen = (mask < 0.5).expand_as(out)
                    if bool(frozen.any()):
                        self.assertTrue(torch.equal(out.masked_select(frozen), gen.masked_select(frozen)))
                    if name == "all_empty":
                        self.assertTrue(torch.equal(out, gen))

    def test_execute_sampling_restoration_seam_adapter_and_descriptor_preserve_frozen_pixels(self):
        for ending in (True, False):
            for mode in protection.MODES:
                with self.subTest(ending=ending, mode=mode):
                    latent, plan, front, base_video, ctx_tok, gen_end = make_spatial_patch(
                        ending=ending, has_spatial_mask=True, mask_pattern="partial_empty_tokens"
                    )
                    base = patcher()
                    descriptor = dict(
                        method=protection.METHOD,
                        source_box="box_1",
                        source_index=1,
                        source_stamp=[1, 2],
                    )
                    anchor_clip = torch.randn(1, 24, 12, 4, 4) * 0.35 + 0.2
                    with (
                        mock.patch.object(protection, "load_anchors", return_value=(front, None, descriptor)),
                        mock.patch.object(protection, "load_anchor_clip", return_value=(anchor_clip, 0)),
                        mock.patch.object(protection, "_current_source"),
                    ):
                        model, prepared, owned, info = protection.H3C_ContinuityProtection.execute(
                            base,
                            latent,
                            plan,
                            enabled=True,
                            strength=0.70,
                            mode=mode,
                            seam_adapter_strength=0.5,
                        ).args
                        self.assertIn("Spatial mask active", info)

                        # Mock seam adapter to deliberately perturb every edit pixel so we verify frozen restoration.
                        def fake_smooth(vid_s, prefix_tokens, ending_tokens=0, strength=0.0):
                            perturbed = vid_s.clone()
                            end_idx = perturbed.shape[2] - ending_tokens
                            perturbed[:, :, prefix_tokens:end_idx] = perturbed[:, :, prefix_tokens:end_idx] + 3.0
                            return perturbed

                        with mock.patch("h3_continuity.learned_continuity.smooth_continuation_seam", side_effect=fake_smooth):
                            (normal, denoised), guider = run(model, prepared, steps=3)

                    receipt = owned.protection_receipt
                    self.assertTrue(receipt.complete)
                    self.assertIs(receipt.descriptor.get("spatial_mask"), True)
                    self.assertEqual(receipt.descriptor.get("spatial_mask_reference"), "host_base")
                    self.assertNotIn("spatial_mask_empty", receipt.descriptor)

                    vm = prepared["noise_mask"].tensors[0]
                    frozen_edit = (vm[:, :, ctx_tok:gen_end] < 0.5).expand_as(base_video[:, :, ctx_tok:gen_end])
                    expected_frozen = base_video[:, :, ctx_tok:gen_end].masked_select(frozen_edit)

                    for output in (normal, denoised):
                        out_v = output["samples"].tensors[0]
                        self.assertTrue(bool(torch.isfinite(out_v).all()))
                        # Prefix and suffix pins remain bit-exact.
                        self.assertTrue(torch.equal(out_v[:, :, :ctx_tok], base_video[:, :, :ctx_tok]))
                        if ending:
                            self.assertTrue(torch.equal(out_v[:, :, gen_end:], base_video[:, :, gen_end:]))
                        # Frozen 0.0 pixels in edit span remain bit-exact to base_video.
                        actual_frozen = out_v[:, :, ctx_tok:gen_end].masked_select(frozen_edit)
                        self.assertTrue(torch.equal(actual_frozen, expected_frozen))

    def test_empty_spatial_mask_bypasses_stabilization_and_preserves_entire_edit_span(self):
        latent, plan, front, base_video, ctx_tok, gen_end = make_spatial_patch(
            ending=True, has_spatial_mask=True, mask_pattern="empty"
        )
        base = patcher()
        descriptor = dict(method=protection.METHOD, source_box="box_1", source_index=1, source_stamp=[1, 2])
        anchor_clip = torch.randn(1, 24, 12, 4, 4) * 0.35 + 0.2
        with (
            mock.patch.object(protection, "load_anchors", return_value=(front, None, descriptor)),
            mock.patch.object(protection, "load_anchor_clip", return_value=(anchor_clip, 0)),
            mock.patch.object(protection, "_current_source"),
            mock.patch.object(protection, "_stabilize_video", wraps=protection._stabilize_video) as spy_stab,
        ):
            model, prepared, owned, info = protection.H3C_ContinuityProtection.execute(
                base, latent, plan, enabled=True, strength=0.70, mode="full"
            ).args
            self.assertIn("Spatial mask empty", info)
            (normal, denoised), _ = run(model, prepared, steps=3)
            self.assertEqual(spy_stab.call_count, 0)

        receipt = owned.protection_receipt
        self.assertTrue(receipt.complete)
        self.assertIs(receipt.descriptor.get("spatial_mask"), True)
        self.assertIs(receipt.descriptor.get("spatial_mask_empty"), True)
        self.assertNotIn("spatial_mask_reference", receipt.descriptor)
        for output in (normal, denoised):
            out_v = output["samples"].tensors[0]
            self.assertTrue(torch.equal(out_v, base_video))

    def test_bimodal_zero_drift_identity_and_photometric_gating_all_modes_and_dtypes(self):
        """Dark foreground mask (16% area) over bright background produces zero drift at identity."""
        torch.manual_seed(707)
        t_len, h_lat, w_lat = 10, 10, 10
        # Bright background (+1.8) with rich texture, dark foreground (-1.4) covering 4x4 = 16% of frame.
        base_f32 = torch.randn(1, 24, t_len, h_lat, w_lat) * 0.35 + 1.8
        mask = torch.zeros((1, 1, t_len, h_lat, w_lat), dtype=torch.float32)
        mask[:, :, :, 3:7, 3:7] = 1.0
        fg = torch.randn(1, 24, t_len, 4, 4) * 0.45 - 1.4
        base_f32[:, :, :, 3:7, 3:7] = fg

        masked_stats = protection.compute_phase_stats(base_f32, abs_offset=12, spatial_mask=mask)
        active = (mask > 0.5).expand_as(base_f32)
        frozen = ~active

        for dtype in (torch.float32, torch.bfloat16):
            atol = 1e-5 if dtype == torch.float32 else 2e-2
            base = base_f32.to(dtype)
            for mode in protection.MODES:
                for pass_base in (True, False):
                    with self.subTest(dtype=dtype, mode=mode, pass_base=pass_base):
                        out = protection._stabilize_video(
                            base,
                            masked_stats,
                            abs_offset=12,
                            strength=0.85,
                            mean_strength=0.85,
                            match_mean=(mode == "full"),
                            photometric=(mode == "photometric"),
                            seam_ramp=protection.SEAM_RAMP_TOKENS,
                            end_ramp=protection.SEAM_RAMP_TOKENS,
                            local_mean=pass_base,
                            phase1_std_headroom=protection.PHASE1_STD_HEADROOM,
                            spatial_mask=mask,
                            spatial_base=base if pass_base else None,
                        )
                        self.assertEqual(out.dtype, dtype)
                        self.assertTrue(bool(torch.isfinite(out).all()))
                        self.assertTrue(torch.equal(out.masked_select(frozen), base.masked_select(frozen)))
                        diff = (out.float() - base.float()).abs().max().item()
                        self.assertLessEqual(diff, atol)

        # Photometric soft gating: large intentional appearance shift (>= PHOTO_GATE_ZERO) passes through.
        pinv = protection._H3_RGB_RIDGE_PINV
        big_rgb_shift = (torch.tensor([0.75, -0.55, 0.60]) @ pinv).view(1, 24, 1, 1, 1)
        small_rgb_shift = (torch.tensor([0.10, 0.10, 0.10]) @ pinv).view(1, 24, 1, 1, 1)
        big_shifted = base_f32 + big_rgb_shift * mask
        small_shifted = base_f32 + small_rgb_shift * mask

        out_big = protection._stabilize_video(
            big_shifted, masked_stats, abs_offset=12, strength=0.85, mean_strength=0.85,
            match_mean=False, photometric=True, local_mean=True,
            phase1_std_headroom=protection.PHASE1_STD_HEADROOM,
            spatial_mask=mask, spatial_base=base_f32,
        )
        out_small = protection._stabilize_video(
            small_shifted, masked_stats, abs_offset=12, strength=0.85, mean_strength=0.85,
            match_mean=False, photometric=True, local_mean=True,
            phase1_std_headroom=protection.PHASE1_STD_HEADROOM,
            spatial_mask=mask, spatial_base=base_f32,
        )
        # Intentional large shift is preserved (gate -> 0); small drift is pulled back toward host-base.
        self.assertLess((out_big - big_shifted).abs().max().item(), 1e-4)
        err_before = (small_shifted.masked_select(active) - base_f32.masked_select(active)).abs().mean().item()
        err_after = (out_small.masked_select(active) - base_f32.masked_select(active)).abs().mean().item()
        self.assertLess(err_after, err_before)

    def test_small_mask_flat_mask_preserves_edge_vs_flat_separation(self):
        """A <50% spatial mask must compute g_med from active pixels only without collapsing to 0.25."""
        t_len, h_lat, w_lat = 4, 12, 12
        # Active 6x6 mask = 25% of frame. Top 4 rows are gentle flat ramp; row 4->5 has a sharp step edge.
        smooth = torch.zeros((1, 24, t_len, h_lat, w_lat), dtype=torch.float32)
        mask = torch.zeros((1, 1, t_len, h_lat, w_lat), dtype=torch.float32)
        mask[:, :, :, 2:8, 2:8] = 1.0
        for r in range(2, 6):
            smooth[:, :, :, r, 2:8] = 0.05 * (r - 2)
        smooth[:, :, :, 6:8, 2:8] = 3.0

        flat_masked = protection._flat_mask_from_smooth(smooth, spatial_mask=mask)
        # Flat interior rows (r=2,3,4, c=3..6) should remain near 1.0, not pinned to 0.25.
        flat_interior = flat_masked[:, :, :, 2:5, 3:7].mean().item()
        # Sharp edge row (r=5, where gy jumps from 0.15 to 3.0) should drop strongly toward 0.25.
        edge_row = flat_masked[:, :, :, 5, 3:7].mean().item()
        self.assertGreater(flat_interior, 0.90)
        self.assertLess(edge_row, 0.40)
        self.assertGreater(flat_interior - edge_row, 0.50)

        # Contrast with unmasked call on zero-filled exterior: median collapses to 1e-4 floor and pins flats to 0.25.
        flat_unmasked = protection._flat_mask_from_smooth(smooth * mask)
        self.assertLess(flat_unmasked[:, :, :, 2:5, 3:7].mean().item(), 0.30)

    def test_mask_perimeter_hf_continuity_has_no_artificial_step_spike(self):
        """Active pixels matching adjacent frozen host pixels produce no boundary HF spike."""
        t_len, h_lat, w_lat = 6, 10, 10
        # Smooth linear spatial ramp across the entire frame with large non-zero DC offset (+2.5).
        yy = torch.linspace(0.0, 1.0, h_lat).view(1, 1, 1, h_lat, 1)
        xx = torch.linspace(0.0, 1.0, w_lat).view(1, 1, 1, 1, w_lat)
        base = (2.5 + 0.4 * yy + 0.3 * xx).expand(1, 24, t_len, h_lat, w_lat).clone()
        mask = torch.zeros((1, 1, t_len, h_lat, w_lat), dtype=torch.float32)
        mask[:, :, :, 3:7, 3:7] = 1.0

        stats = protection.compute_phase_stats(base, abs_offset=5, spatial_mask=mask)
        out = protection._stabilize_video(
            base, stats, abs_offset=5, strength=0.90, mean_strength=0.90,
            match_mean=True, local_mean=True,
            phase1_std_headroom=protection.PHASE1_STD_HEADROOM,
            spatial_mask=mask, spatial_base=base,
        )
        # Zero artificial perimeter spike: output matches smooth host ramp across perimeter and interior.
        self.assertLess((out - base).abs().max().item(), 1e-5)

        # Even with mild interior HF noise, perimeter HF energy does not exceed interior due to zero bleed.
        torch.manual_seed(909)
        noisy = base.clone()
        noisy[:, :, :, 3:7, 3:7] += torch.randn(1, 24, t_len, 4, 4) * 0.25
        out_noisy = protection._stabilize_video(
            noisy, stats, abs_offset=5, strength=0.90, mean_strength=0.90,
            match_mean=True, local_mean=True,
            phase1_std_headroom=protection.PHASE1_STD_HEADROOM,
            spatial_mask=mask, spatial_base=base,
        )
        _, high_out = protection._split_hf(out_noisy, kernel_size=3)
        perim_mask = torch.zeros((h_lat, w_lat), dtype=torch.bool)
        perim_mask[3:7, 3:7] = True
        perim_mask[4:6, 4:6] = False
        interior_mask = torch.zeros((h_lat, w_lat), dtype=torch.bool)
        interior_mask[4:6, 4:6] = True
        perim_hf = high_out[:, :, :, perim_mask].abs().mean().item()
        interior_hf = high_out[:, :, :, interior_mask].abs().mean().item()
        self.assertLess(perim_hf, interior_hf + 0.10)

    def test_keyframed_moving_spatial_mask_tracks_per_token_footprint(self):
        """Keyframed moving mask aligns per-token stats to each token's active footprint without halos."""
        torch.manual_seed(808)
        t_len, h_lat, w_lat = 10, 10, 10
        # Spatially varying host clip: left half dark (-1.5), right half bright (+1.5), with rich local variance.
        base_f32 = torch.randn(1, 24, t_len, h_lat, w_lat) * 0.40
        base_f32[:, :, :, :, : w_lat // 2] -= 1.5
        base_f32[:, :, :, :, w_lat // 2 :] += 1.5

        # Moving 3x3 mask shifting across the frame per token, plus one empty token (k=4).
        mask = torch.zeros((1, 1, t_len, h_lat, w_lat), dtype=torch.float32)
        for k in range(t_len):
            if k == 4:
                continue
            r0 = (k * 2) % (h_lat - 3)
            c0 = min(w_lat - 3, k)
            mask[:, :, k, r0 : r0 + 3, c0 : c0 + 3] = 1.0

        stats = protection.compute_phase_stats(base_f32, abs_offset=10, spatial_mask=mask)
        active = (mask > 0.5).expand_as(base_f32)
        frozen = ~active

        for dtype in (torch.float32, torch.bfloat16):
            atol = 1e-5 if dtype == torch.float32 else 2e-2
            base = base_f32.to(dtype)
            for mode in protection.MODES:
                with self.subTest(dtype=dtype, mode=mode):
                    out = protection._stabilize_video(
                        base, stats, abs_offset=10, strength=0.85, mean_strength=0.85,
                        match_mean=(mode == "full"), photometric=(mode == "photometric"),
                        local_mean=True, phase1_std_headroom=protection.PHASE1_STD_HEADROOM,
                        spatial_mask=mask, spatial_base=base,
                    )
                    self.assertEqual(out.dtype, dtype)
                    self.assertTrue(bool(torch.isfinite(out).all()))
                    self.assertTrue(torch.equal(out.masked_select(frozen), base.masked_select(frozen)))
                    self.assertLessEqual((out.float() - base.float()).abs().max().item(), atol)

        # Injected per-token drift in full mode is pulled back toward each token's own footprint mean.
        drifted = base_f32 + 0.8 * mask
        out_drifted = protection._stabilize_video(
            drifted, stats, abs_offset=10, strength=0.85, mean_strength=0.85,
            match_mean=True, photometric=False, local_mean=True,
            phase1_std_headroom=protection.PHASE1_STD_HEADROOM,
            spatial_mask=mask, spatial_base=base_f32,
        )
        self.assertTrue(bool(torch.isfinite(out_drifted).all()))
        self.assertTrue(torch.equal(out_drifted.masked_select(frozen), base_f32.masked_select(frozen)))
        for k in range(t_len):
            if k == 4:
                continue
            mk = (mask[:, :, k] > 0.5).expand_as(base_f32[:, :, k])
            err_in = (drifted[:, :, k].masked_select(mk).mean() - base_f32[:, :, k].masked_select(mk).mean()).abs().item()
            err_out = (out_drifted[:, :, k].masked_select(mk).mean() - base_f32[:, :, k].masked_select(mk).mean()).abs().item()
            self.assertLess(err_out, err_in * 0.35)

    def test_patch_model_uses_host_base_for_spatial_mask_and_unmasked_anchor_for_visual_memory(self):
        """End-to-end patch_model keeps bimodal zero-drift halo-free while visual-memory refs use unmasked anc_stats."""
        import comfy.utils

        torch.manual_seed(606)
        latent, plan, front, _, ctx_tok, gen_end = make_spatial_patch(
            ending=True, has_spatial_mask=True, mask_pattern="half"
        )
        video, audio = latent["samples"].tensors
        total_tok, h_lat, w_lat = video.shape[2], video.shape[3], video.shape[4]

        # Construct bimodal host base_video: bright background (+2.0), dark 2x2 foreground (-1.5) = 25% of 4x4 grid.
        bimodal_base = torch.randn_like(video) * 0.25 + 2.0
        bimodal_base[:, :, :ctx_tok] = plan.carried_video
        bimodal_base[:, :, gen_end:] = plan.ending_video
        bimodal_mask = torch.zeros((1, 1, total_tok, h_lat, w_lat), dtype=torch.float32)
        bimodal_mask[:, :, ctx_tok:gen_end, 1:3, 1:3] = 1.0
        bimodal_base[:, :, ctx_tok:gen_end, 1:3, 1:3] = (
            torch.randn(1, 24, gen_end - ctx_tok, 2, 2) * 0.30 - 1.5
        )
        latent = latents.apply_spatial_mask(
            latent, bimodal_base, bimodal_mask, edit_start_token=ctx_tok, edit_end_token=gen_end, node="H3 Timeline"
        )

        # Contrasting unmasked anchor_clip (+3.0 everywhere) to prove spatial edit uses host-base while memory ref uses anc_stats.
        anchor_clip = torch.randn(1, 24, 12, h_lat, w_lat) * 0.20 + 3.0
        mem_ref = torch.randn(1, 24, 4, h_lat, w_lat) * 0.20 - 2.0
        descriptor = dict(method=protection.METHOD, source_box="box_1", source_index=1, source_stamp=[1, 2])

        for mode in protection.MODES:
            with self.subTest(mode=mode):
                base = patcher()
                payload = {
                    "refs": [{"latent": mem_ref.clone(), "h3c_memory": True, "kind": "video"}],
                    "keyframes": [],
                    "cond_video_latents": [mem_ref.clone()],
                }
                with (
                    mock.patch.object(protection, "load_anchors", return_value=(front, None, descriptor)),
                    mock.patch.object(protection, "load_anchor_clip", return_value=(anchor_clip, 0)),
                    mock.patch.object(protection, "_current_source"),
                ):
                    model, prepared, owned, _ = protection.H3C_ContinuityProtection.execute(
                        base, latent, plan, enabled=True, strength=0.80, mode=mode
                    ).args
                    # Zero-drift model prediction: returns x (= process_in(bimodal_base)) unchanged.
                    (_, _), guider = run(model, prepared, steps=3, payload=payload)

                self.assertEqual(owned.protection_receipt.descriptor.get("spatial_mask_reference"), "host_base")
                # Check post-CFG stabilized denoised x0 has zero drift relative to process_in(bimodal_base).
                expected_in = model.model.latent_format.process_in(bimodal_base.float())
                shapes = [tuple(t.shape) for t in prepared["samples"].tensors]
                for denoised_packed in guider.denoised_outputs:
                    vid_d, _ = comfy.utils.unpack_latents(denoised_packed, shapes)
                    self.assertLess((vid_d[:, :, ctx_tok:gen_end] - expected_in[:, :, ctx_tok:gen_end]).abs().max().item(), 1e-4)

                # Verify carried visual-memory ref in evaluate was stabilized using full-frame unmasked anc_stats (+3.0).
                self.assertTrue(guider.seen_payloads)
                stab_ref = guider.seen_payloads[0]["cond_video_latents"][0]
                if mode == "full":
                    # Mean pulled strongly upward toward +3.0 unmasked anchor (not -1.5 masked host-base).
                    self.assertGreater(stab_ref.mean().item(), mem_ref.mean().item() + 1.0)
                else:
                    self.assertTrue(bool(torch.isfinite(stab_ref).all()))

    def test_timeline_ai_and_keyframe_chunk_patches_with_spatial_mask_pass_prepare_latent(self):
        import io
        import json
        import tempfile
        from PIL import Image
        from h3_continuity import stills, timeline as rules, timeline_node

        w, h = 64, 64
        mask_img = Image.new("L", (w, h), 0)
        for y in range(16, 48):
            for x in range(16, 48):
                mask_img.putpixel((x, y), 255)
        buf = io.BytesIO()
        mask_img.save(buf, format="PNG")
        mask_desc = stills.import_mask(buf.getvalue())

        total_frames = 56
        tokens = timing.tokens_for_frames(total_frames)
        ticks = timing.ticks_for_frames(total_frames)
        base_video = torch.randn((1, 24, tokens, h // 16, w // 16), dtype=torch.float32) * 0.5
        base_audio = torch.randn((1, 32, 2, ticks), dtype=torch.float32) * 0.25

        def _fake_encode_chunk(_prompt, run_frames, *_a, **_kw):
            t = timing.tokens_for_frames(run_frames)
            tk = timing.ticks_for_frames(run_frames)
            v = torch.zeros((1, 24, t, h // 16, w // 16), dtype=torch.float32)
            a = torch.zeros((1, 32, 2, tk), dtype=torch.float32)
            return [[torch.zeros((1, 1)), {}]], {"samples": NestedTensor((v, a))}

        base_entry = {
            "stem": "seg_0001",
            "index": 1,
            "created": "2026-12-01T00:00:00",
            "frames": total_frames,
            "played": total_frames,
            "context_frames": 0,
            "latent_width": w,
            "latent_height": h,
            "video": {"file": "seg_0001.mp4", "fps": 24},
        }
        manifest = {"segments": [base_entry], "patches": []}
        known = {"width": w, "height": h, "context_frames": 17, "carry_audio": True}

        with tempfile.TemporaryDirectory() as tmpdir:
            for patch_kind, exit_mode in (
                ("ai_chunk", "keep_ending"),
                ("ai_chunk", "continue_to_end"),
                ("keyframe_chunk", "keep_ending"),
            ):
                with self.subTest(patch_kind=patch_kind, exit_mode=exit_mode):
                    patch_def = {
                        "id": "p_mask",
                        "kind": patch_kind,
                        "in_frame": 17,
                        "out_frame": 34,
                        "prompt": "edit masked area",
                        "exit_mode": exit_mode,
                        "ref_mode": "no_video_ref",
                        "spatial_mask": {
                            "file": mask_desc,
                            "feather_px": 10,
                            "invert": False,
                        },
                    }
                    if patch_kind == "keyframe_chunk":
                        patch_def["guide_frame"] = 20
                        patch_def["keyframe_image"] = mask_desc
                        patch_def["keyframe_guides"] = [{"frame": 20, "image": mask_desc}]
                    parsed = rules.parse(json.dumps({
                        "version": 1,
                        "prompt": "base clip",
                        "boxes": [{
                            "id": "b1",
                            "frames": total_frames,
                            "patches": [patch_def],
                        }],
                    }))
                    patch = parsed.patches[0][0]
                    common_kw = dict(
                        name="seq",
                        folder=tmpdir,
                        manifest=manifest,
                        by_index={0: base_entry},
                        is_done=set(),
                        known=known,
                        ref_image_size=768,
                        complete=False,
                        media=lambda _p, _i: ({}, {}),
                        clip=None,
                        vae=None,
                        audio_vae=None,
                        negative=[[torch.zeros((1, 1)), {}]],
                    )
                    fake_core = mock.MagicMock()
                    fake_core.MiniMaxH3AddGuide.execute.side_effect = (
                        lambda pos, *_a, **_kw: mock.MagicMock(args=(pos,))
                    )
                    with (
                        mock.patch.object(timeline_node.stacks, "_resolve_base_entry", return_value=(tmpdir, base_entry)),
                        mock.patch.object(timeline_node.store, "has_segment_latents", return_value=True),
                        mock.patch.object(timeline_node.store, "load_segment_latents", return_value=(base_video, base_audio)),
                        mock.patch.object(timeline_node.conditioning, "encode_chunk", side_effect=_fake_encode_chunk),
                        mock.patch.object(timeline_node, "_status", return_value={}),
                        mock.patch.object(timeline_node.shot_preview, "load_patch_guide_image", return_value=torch.zeros((1, h, w, 3))),
                        mock.patch.object(timeline_node.conditioning, "_core", return_value=fake_core),
                    ):
                        if patch_kind == "keyframe_chunk":
                            out = timeline_node.H3C_Timeline._render_keyframe_chunk_patch(0, patch, parsed, **common_kw)
                        else:
                            out = timeline_node.H3C_Timeline._render_ai_chunk_patch(0, patch, parsed, **common_kw)

                    latent_out, segment_out = out.args[2], out.args[3]
                    self.assertIs(segment_out.timeline.get("has_spatial_mask"), True)
                    self.assertIs(segment_out.protection_source.get("has_spatial_mask"), True)
                    prepared, originals = protection.prepare_latent(latent_out, segment_out, base_video[:, :, :1])
                    self.assertIsNotNone(originals)
                    self.assertIn("noise_mask", prepared)

    def test_static_t1_spatial_mask_broadcasts_across_tokens(self):
        """A static [1, 1, 1, H, W] mask broadcasts cleanly across T in _spatial_bool_mask, compute_phase_stats, and _stabilize_video."""
        torch.manual_seed(1101)
        t_len, h_lat, w_lat = 10, 8, 8
        base = torch.randn(1, 24, t_len, h_lat, w_lat) * 0.4 + 0.5
        base[:, :, :, 2:6, 2:6] = torch.randn(1, 24, t_len, 4, 4) * 0.35 - 1.1
        mask_t1 = torch.zeros((1, 1, 1, h_lat, w_lat), dtype=torch.float32)
        mask_t1[:, :, :, 2:6, 2:6] = 1.0
        mask_full = mask_t1.expand(-1, -1, t_len, -1, -1).clone()

        self.assertEqual(tuple(protection._spatial_bool_mask(mask_t1, base).shape), (1, 1, t_len, h_lat, w_lat))
        self.assertTrue(torch.equal(protection._spatial_bool_mask(mask_t1, base), protection._spatial_bool_mask(mask_full, base)))

        flat_t1 = protection._flat_mask_from_smooth(base, spatial_mask=mask_t1)
        flat_full = protection._flat_mask_from_smooth(base, spatial_mask=mask_full)
        self.assertTrue(torch.equal(flat_t1, flat_full))

        stats_t1 = protection.compute_phase_stats(base, abs_offset=10, spatial_mask=mask_t1)
        stats_full = protection.compute_phase_stats(base, abs_offset=10, spatial_mask=mask_full)
        for key in (0, 1, "all"):
            for a, b in zip(stats_t1[key], stats_full[key]):
                if a is None or b is None:
                    self.assertIs(a, b)
                else:
                    self.assertTrue(torch.equal(a, b))

        drifted = base + 0.5 * mask_full
        for mode in protection.MODES:
            with self.subTest(mode=mode):
                out_t1 = protection._stabilize_video(
                    drifted, stats_t1, abs_offset=10, strength=0.80, mean_strength=0.80,
                    match_mean=(mode == "full"), photometric=(mode == "photometric"),
                    local_mean=True, phase1_std_headroom=protection.PHASE1_STD_HEADROOM,
                    spatial_mask=mask_t1, spatial_base=base,
                )
                out_full = protection._stabilize_video(
                    drifted, stats_full, abs_offset=10, strength=0.80, mean_strength=0.80,
                    match_mean=(mode == "full"), photometric=(mode == "photometric"),
                    local_mean=True, phase1_std_headroom=protection.PHASE1_STD_HEADROOM,
                    spatial_mask=mask_full, spatial_base=base,
                )
                self.assertTrue(torch.equal(out_t1, out_full))

    def test_flat_mask_from_smooth_vectorized_nanmedian_matches_reference(self):
        """Vectorized nanmedian in _flat_mask_from_smooth matches active-only per-(b, t) median including empty & single-pixel tokens."""
        torch.manual_seed(1202)
        smooth = torch.randn(2, 24, 4, 8, 8)
        mask = torch.zeros((2, 1, 4, 8, 8), dtype=torch.float32)
        # t=0: empty; t=1: single pixel; t=2: <50% box; t=3: full frame
        mask[:, :, 1, 3, 4] = 1.0
        mask[:, :, 2, 1:4, 2:5] = 1.0
        mask[:, :, 3, :, :] = 1.0

        actual = protection._flat_mask_from_smooth(smooth, spatial_mask=mask)
        self.assertTrue(bool(torch.isfinite(actual).all()))

        gx = torch.nn.functional.pad(smooth[:, :, :, :, 1:] - smooth[:, :, :, :, :-1], (0, 1))
        gy = torch.nn.functional.pad(smooth[:, :, :, 1:, :] - smooth[:, :, :, :-1, :], (0, 0, 0, 1))
        grad = torch.sqrt((gx * gx + gy * gy).mean(dim=1, keepdim=True) + 1e-8)
        ref_med = torch.full((2, 1, 4, 1, 1), 1e-4, dtype=smooth.dtype)
        m_bool = mask > 0.5
        for bi in range(2):
            for ti in range(4):
                vals = grad[bi, 0, ti][m_bool[bi, 0, ti]]
                if vals.numel() > 0:
                    ref_med[bi, 0, ti, 0, 0] = vals.median().clamp_min(1e-4)
        expected = 0.25 + 0.75 * torch.exp(-1.0 * (grad / ref_med - 1.25).clamp_min(0.0))
        self.assertLess((actual - expected).abs().max().item(), 1e-6)

    def test_photometric_mode_caches_per_token_targets_across_sampling_steps(self):
        """In photometric mode, per-token host-base photometric targets are precomputed once and reused across all steps."""
        latent, plan, front, base_video, ctx_tok, gen_end = make_spatial_patch(
            ending=True, has_spatial_mask=True, mask_pattern="half"
        )
        base = patcher()
        descriptor = dict(method=protection.METHOD, source_box="box_1", source_index=1, source_stamp=[1, 2])
        anchor_clip = torch.randn(1, 24, 12, 4, 4) * 0.35 + 0.2
        with (
            mock.patch.object(protection, "load_anchors", return_value=(front, None, descriptor)),
            mock.patch.object(protection, "load_anchor_clip", return_value=(anchor_clip, 0)),
            mock.patch.object(protection, "_current_source"),
            mock.patch.object(
                protection,
                "_compute_per_token_rgb_photometric_targets",
                wraps=protection._compute_per_token_rgb_photometric_targets,
            ) as spy_photo,
        ):
            model, prepared, owned, _ = protection.H3C_ContinuityProtection.execute(
                base, latent, plan, enabled=True, strength=0.75, mode="photometric"
            ).args
            # Precomputed once per active phase during execute() (<= 2 calls).
            self.assertGreater(spy_photo.call_count, 0)
            self.assertLessEqual(spy_photo.call_count, 2)
            spy_photo.reset_mock()

            (normal, denoised), _ = run(model, prepared, steps=4)
            # Zero recomputations across all sampling steps.
            self.assertEqual(spy_photo.call_count, 0)
            self.assertTrue(owned.protection_receipt.complete)
            self.assertGreaterEqual(owned.protection_receipt.post_cfg_calls, 4)
            for output in (normal, denoised):
                self.assertTrue(bool(torch.isfinite(output["samples"].tensors[0]).all()))


def make_prefixless_patch(
    *,
    ending: bool = True,
    has_spatial_mask: bool = True,
    mask_pattern: str = "half",
    patch_kind: str = "ai_chunk",
    dtype: torch.dtype = torch.float32,
):
    """Build a near-start prefixless chunk patch (`carried_video=None`, `count=0`) with suffix pin and/or spatial mask."""
    torch.manual_seed(77)
    latent, plan, front = carried(context=39, ending=ending, dtype=dtype)
    video, audio = latent["samples"].tensors
    total_tok = video.shape[2]
    end_tok = plan.ending_video.shape[2] if plan.ending_video is not None else 0
    gen_end = total_tok - end_tok
    h_lat, w_lat = video.shape[3], video.shape[4]

    base_video = torch.randn_like(video) * 0.5 + 0.1
    if end_tok > 0:
        base_video[:, :, gen_end:] = plan.ending_video

    vm = torch.ones((1, 1, total_tok, h_lat, w_lat), dtype=torch.float32)
    am = torch.ones((1, 1, 2, audio.shape[-1]), dtype=torch.float32)
    if end_tok > 0:
        vm[:, :, gen_end:] = 0.0
    if plan.ending_audio is not None:
        end_a_start = timing.audio_tail_start(
            plan.frames, audio.shape[-1], timing.frames_for_tokens(plan.ending_video.shape[2])
        )
        am[..., end_a_start : end_a_start + plan.ending_audio.shape[-1]] = 0.0

    # Reset video/audio to uncarried opening + preserved ending
    video_new = torch.zeros_like(video)
    if end_tok > 0:
        video_new[:, :, gen_end:] = plan.ending_video
    audio_new = torch.zeros_like(audio)
    if plan.ending_audio is not None:
        end_a_start = timing.audio_tail_start(
            plan.frames, audio.shape[-1], timing.frames_for_tokens(plan.ending_video.shape[2])
        )
        audio_new[..., end_a_start : end_a_start + plan.ending_audio.shape[-1]] = plan.ending_audio

    latent = {
        "samples": NestedTensor((video_new, audio_new)),
        "noise_mask": NestedTensor((vm, am)),
    }

    if has_spatial_mask:
        spatial_grid = torch.zeros((1, 1, total_tok, h_lat, w_lat), dtype=torch.float32)
        if mask_pattern == "half":
            spatial_grid[:, :, :gen_end, :, w_lat // 2 :] = 1.0
        elif mask_pattern == "empty":
            pass
        else:
            raise ValueError(f"Unknown mask_pattern: {mask_pattern}")
        latent = latents.apply_spatial_mask(
            latent,
            base_video,
            spatial_grid,
            edit_start_token=0,
            edit_end_token=gen_end,
            node="H3 Timeline",
        )

    plan.context_frames = 0
    plan.carried_video = None
    plan.carried_audio = None
    plan.carried_ticks = 0
    plan.timeline = {
        "patch": "patch_prefixless_1",
        "box": "box_1",
        "patch_kind": patch_kind,
    }
    if has_spatial_mask:
        plan.timeline["has_spatial_mask"] = True
    plan.protection_source = {
        "status": "ready",
        "mode": "patch_prefixless",
        "has_prefix_pin": False,
        "same_shot": True,
        "context_noise": False,
        "capstone_suppressed": (
            "Chunk patch holds the ending." if ending else "Spatial-mask chunk patch owns the layout."
        ),
    }
    if has_spatial_mask:
        plan.protection_source["has_spatial_mask"] = True
    return latent, plan, front, base_video, gen_end


class PrefixlessPatchProtectionTest(unittest.TestCase):
    def test_patch_source_info_prefixless_flag_matrix(self):
        base_entry = {
            "index": 1,
            "stem": "seg_0001",
            "created": "take1",
            "frames": 90,
            "context_frames": 0,
            "latent_width": 64,
            "latent_height": 64,
            "timeline": {"box": "a", "layout": "l1"},
        }
        # All three False -> skip
        unpinned = protection.patch_source_info(
            None, 0, base_entry, has_prefix_pin=False, has_suffix_pin=False, has_spatial_mask=False
        )
        self.assertEqual(unpinned["status"], "skip")

        # Prefixless + suffix pin -> ready
        suffix_only = protection.patch_source_info(
            None, 0, base_entry, has_prefix_pin=False, has_suffix_pin=True, has_spatial_mask=False
        )
        self.assertEqual(suffix_only["status"], "ready")
        self.assertEqual(suffix_only["mode"], "patch_prefixless")
        self.assertIs(suffix_only["has_prefix_pin"], False)
        self.assertTrue(suffix_only["capstone_suppressed"])
        self.assertNotIn("has_spatial_mask", suffix_only)

        # Prefixless + spatial mask -> ready
        mask_only = protection.patch_source_info(
            None, 0, base_entry, has_prefix_pin=False, has_suffix_pin=False, has_spatial_mask=True
        )
        self.assertEqual(mask_only["status"], "ready")
        self.assertEqual(mask_only["mode"], "patch_prefixless")
        self.assertIs(mask_only["has_prefix_pin"], False)
        self.assertIs(mask_only["has_spatial_mask"], True)
        self.assertTrue(mask_only["capstone_suppressed"])

        # Prefixless + both suffix pin and spatial mask -> ready
        both = protection.patch_source_info(
            None, 0, base_entry, has_prefix_pin=False, has_suffix_pin=True, has_spatial_mask=True
        )
        self.assertEqual(both["status"], "ready")
        self.assertEqual(both["mode"], "patch_prefixless")
        self.assertIs(both["has_prefix_pin"], False)
        self.assertIs(both["has_spatial_mask"], True)
        self.assertEqual(both["capstone_suppressed"], "Chunk patch holds the ending.")

    def test_passthrough_reason_prefixless_active_vs_unpinned_skip(self):
        _, plan_mask, _, _, _ = make_prefixless_patch(ending=False, has_spatial_mask=True)
        self.assertIsNone(protection.passthrough_reason(plan_mask))

        _, plan_suffix, _, _, _ = make_prefixless_patch(ending=True, has_spatial_mask=False)
        self.assertIsNone(protection.passthrough_reason(plan_suffix))

        plan_skip = plan_suffix
        plan_skip.protection_source = {
            "status": "skip",
            "reason": "Near-start chunk patch has no frozen prefix, suffix, or spatial mask.",
        }
        reason = protection.passthrough_reason(plan_skip)
        self.assertIsNotNone(reason)
        self.assertIn("no frozen prefix", reason)

    def test_prepare_latent_prefixless_valid_and_invalid_masks(self):
        # Valid prefixless spatial-mask (no ending) and suffix-pinned (no spatial mask)
        for ending, has_mask in ((False, True), (True, False), (True, True)):
            with self.subTest(ending=ending, has_mask=has_mask):
                latent, plan, front, _, gen_end = make_prefixless_patch(
                    ending=ending, has_spatial_mask=has_mask
                )
                prepared, originals = protection.prepare_latent(latent, plan, front)
                self.assertIsNone(originals)
                self.assertIn("noise_mask", prepared)
                vm = prepared["noise_mask"].tensors[0]
                if gen_end < vm.shape[2]:
                    self.assertTrue(bool((vm[:, :, gen_end:] == 0).all()))

        # Unmasked suffix-pinned prefixless patch with zero in edit span -> ValueError
        latent, plan, front, _, _ = make_prefixless_patch(ending=True, has_spatial_mask=False)
        latent["noise_mask"].tensors[0][:, :, 0, 0, 0] = 0.0
        with self.assertRaisesRegex(ValueError, "video noise mask"):
            protection.prepare_latent(latent, plan, front)

        # Fractional, NaN, out-of-range values in spatial-mask edit span -> ValueError
        for bad_val in (0.5, float("nan"), -1.0, 2.0):
            latent_b, plan_b, front_b, _, _ = make_prefixless_patch(ending=False, has_spatial_mask=True)
            latent_b["noise_mask"].tensors[0][:, :, 0, 0, 0] = bad_val
            with self.assertRaisesRegex(ValueError, "video noise mask"):
                protection.prepare_latent(latent_b, plan_b, front_b)

        # Non-zero value in suffix pin -> ValueError
        latent_s, plan_s, front_s, _, gen_end_s = make_prefixless_patch(ending=True, has_spatial_mask=True)
        latent_s["noise_mask"].tensors[0][:, :, gen_end_s, 0, 0] = 1.0
        with self.assertRaisesRegex(ValueError, "video noise mask"):
            protection.prepare_latent(latent_s, plan_s, front_s)

        # ending_audio without ending_video -> ValueError (not AttributeError)
        latent_ea, plan_ea, front_ea, _, _ = make_prefixless_patch(ending=False, has_spatial_mask=True)
        plan_ea.ending_audio = torch.zeros((1, 32, 2, 10), dtype=torch.float32)
        with self.assertRaisesRegex(ValueError, "ending audio requires ending video"):
            protection.prepare_latent(latent_ea, plan_ea, front_ea)

        # Degenerate all-frozen or zero-length ending_video -> ValueError
        latent_all, plan_all, front_all, _, _ = make_prefixless_patch(ending=True, has_spatial_mask=False)
        vid_all = latent_all["samples"].tensors[0]
        plan_all.ending_video = vid_all.clone()
        with self.assertRaisesRegex(ValueError, "ending length"):
            protection.prepare_latent(latent_all, plan_all, front_all)
        plan_all.ending_video = vid_all[:, :, :0].clone()
        with self.assertRaisesRegex(ValueError, "ending length"):
            protection.prepare_latent(latent_all, plan_all, front_all)

    def test_load_anchor_clip_prefixless_matches_ending_or_opening_not_tail(self):
        torch.manual_seed(91)
        total_tok = 30
        h_lat, w_lat = 4, 4
        # Build distinct spatial patterns for opening (0..11), middle (12..19), and tail (20..29)
        full_anc = torch.zeros((1, 24, total_tok, h_lat, w_lat), dtype=torch.float32)
        grid_x = torch.linspace(-1.0, 1.0, w_lat).view(1, 1, 1, 1, w_lat)
        grid_y = torch.linspace(-1.0, 1.0, h_lat).view(1, 1, 1, h_lat, 1)
        full_anc[:, 9, :12] = grid_x * 2.0
        full_anc[:, 9, 12:20] = grid_y * 2.0
        full_anc[:, 9, 20:] = -grid_x * 2.0

        source = {
            "index": 1,
            "stem": "seg_0001",
            "frames": timing.frames_for_tokens(total_tok),
            "context_frames": 0,
            "played": timing.frames_for_tokens(total_tok),
        }

        def fake_load_window(_folder, _src, start, length):
            return full_anc[:, :, start : start + length].clone()

        # 1. No ending_video (spatial-mask continue_to_end): picks opening span [0:TAIL_ANCHOR_TOKENS], not tail
        _, plan_open, _, _, _ = make_prefixless_patch(ending=False, has_spatial_mask=True)
        plan_open.latent_size = (h_lat, w_lat)
        with (
            mock.patch.object(protection, "_current_source", return_value=(source, [1, 2], "/tmp")),
            mock.patch.object(protection.store, "video_tokens", return_value=total_tok),
            mock.patch.object(protection.store, "load_video_window", side_effect=fake_load_window),
        ):
            anc_open, off_open = protection.load_anchor_clip(plan_open)
            self.assertEqual(off_open, 0)
            self.assertEqual(anc_open.shape[2], protection.TAIL_ANCHOR_TOKENS)
            self.assertTrue(torch.equal(anc_open, full_anc[:, :, : protection.TAIL_ANCHOR_TOKENS]))

        # 2. Spatially flat ending_video: falls back to opening span [0:TAIL_ANCHOR_TOKENS], not tail
        _, plan_flat, _, _, _ = make_prefixless_patch(ending=True, has_spatial_mask=False)
        plan_flat.latent_size = (h_lat, w_lat)
        plan_flat.ending_video = torch.full((1, 24, 5, h_lat, w_lat), 0.25, dtype=torch.float32)
        with (
            mock.patch.object(protection, "_current_source", return_value=(source, [1, 2], "/tmp")),
            mock.patch.object(protection.store, "video_tokens", return_value=total_tok),
            mock.patch.object(protection.store, "load_video_window", side_effect=fake_load_window),
        ):
            anc_flat, off_flat = protection.load_anchor_clip(plan_flat)
            self.assertEqual(off_flat, 0)
            self.assertEqual(anc_flat.shape[2], protection.TAIL_ANCHOR_TOKENS)
            self.assertTrue(torch.equal(anc_flat, full_anc[:, :, : protection.TAIL_ANCHOR_TOKENS]))

        # 3. With ending_video whose head matches middle pattern (tokens 12..19): selects window covering middle
        _, plan_end, _, _, _ = make_prefixless_patch(ending=True, has_spatial_mask=False)
        plan_end.latent_size = (h_lat, w_lat)
        plan_end.ending_video = full_anc[:, :, 15:20].clone()
        with (
            mock.patch.object(protection, "_current_source", return_value=(source, [1, 2], "/tmp")),
            mock.patch.object(protection.store, "video_tokens", return_value=total_tok),
            mock.patch.object(protection.store, "load_video_window", side_effect=fake_load_window),
        ):
            anc_end, off_end = protection.load_anchor_clip(plan_end)
            self.assertEqual(anc_end.shape[2], protection.TAIL_ANCHOR_TOKENS)
            self.assertLessEqual(off_end, 15)
            self.assertGreater(off_end + protection.TAIL_ANCHOR_TOKENS, 15)

    def test_prefixless_sampling_stabilizes_and_restores_without_prefix_hooks(self):
        for ending, has_mask, mode in (
            (False, True, "photometric"),
            (False, True, "full"),
            (True, False, "full"),
            (True, True, "full"),
        ):
            with self.subTest(ending=ending, has_mask=has_mask, mode=mode):
                latent, plan, front, base_video, gen_end = make_prefixless_patch(
                    ending=ending, has_spatial_mask=has_mask
                )
                base = patcher()
                descriptor = dict(
                    method=protection.METHOD,
                    mode="patch_prefixless",
                    has_prefix_pin=False,
                    source_box="box_1",
                    source_index=1,
                    source_stamp=[1, 2],
                    capstone_suppressed=plan.protection_source["capstone_suppressed"],
                )
                if has_mask:
                    descriptor["spatial_mask"] = True
                anchor_clip = torch.randn(1, 24, 12, 4, 4) * 0.35 + 0.2
                with (
                    mock.patch.object(protection, "load_anchors", return_value=(front, None, descriptor)),
                    mock.patch.object(protection, "load_anchor_clip", return_value=(anchor_clip, 0)),
                    mock.patch.object(protection, "_current_source"),
                ):
                    model, prepared, owned, info_msg = protection.H3C_ContinuityProtection.execute(
                        base,
                        latent,
                        plan,
                        enabled=True,
                        strength=0.75,
                        mode=mode,
                        attention_balance=1.5,
                        feature_guard=0.55,
                        tail_noise_aug=0.05,
                        seam_adapter_strength=0.4,
                    ).args
                    self.assertIn("prefixless patch", info_msg)
                    # Prefix-only hooks stay disabled when originals is None
                    t_opts = model.model_options.get("transformer_options", {})
                    self.assertFalse(hasattr(t_opts.get("optimized_attention_override"), "h3c_balance"))
                    dit_patches = (t_opts.get("patches_replace") or {}).get("dit") or {}
                    self.assertEqual(
                        sum(1 for p in dit_patches.values() if getattr(p, "_h3c_feature_guard", False)),
                        0,
                    )
                    self.assertIsNone((t_opts.get("wrappers") or {}).get("diffusion_model", {}).get(protection.METHOD))

                    (normal, denoised), _ = run(model, prepared, steps=3)
                    self.assertTrue(owned.protection_receipt.complete)
                    self.assertEqual(owned.protection_receipt.feature_guard_calls, 0)
                    self.assertEqual(owned.protection_receipt.tail_noise_calls, 0)
                    self.assertEqual(owned.protection_receipt.descriptor["mode"], "patch_prefixless")
                    self.assertIs(owned.protection_receipt.descriptor["has_prefix_pin"], False)
                    self.assertEqual(owned.protection_receipt.descriptor["seam_adapter_strength"], 0.0)

                    # Receipt & cache_descriptor round-trip
                    cache_desc = protection.cache_descriptor(
                        owned,
                        strength=0.75,
                        mode=mode,
                        attention_balance=1.5,
                        feature_guard=0.55,
                        tail_noise_aug=0.05,
                        seam_adapter_strength=0.4,
                    )
                    self.assertEqual(cache_desc["anchor"]["mode"], "patch_prefixless")
                    self.assertIs(cache_desc["has_prefix_pin"], False)
                    self.assertIs(cache_desc["anchor"]["has_prefix_pin"], False)
                    raw_receipt = protection.serialize_receipt(owned.protection_receipt, normal["samples"])
                    restored_receipt = protection.deserialize_receipt(raw_receipt)
                    self.assertIsNotNone(restored_receipt)
                    self.assertEqual(restored_receipt.descriptor["mode"], "patch_prefixless")
                    self.assertIs(restored_receipt.descriptor["has_prefix_pin"], False)
                    owned.protection_receipt = restored_receipt
                    cached_latent = dict(normal, **{protection.RECEIPT_KEY: restored_receipt})
                    validated = protection.validate_save(owned, cached_latent)
                    self.assertEqual(validated["mode"], "patch_prefixless")
                    self.assertIs(validated["has_prefix_pin"], False)

                    vm = prepared["noise_mask"].tensors[0]
                    for output in (normal, denoised):
                        vid_out, aud_out = output["samples"].tensors
                        self.assertTrue(bool(torch.isfinite(vid_out).all()))
                        if ending:
                            self.assertTrue(
                                torch.equal(vid_out[:, :, gen_end:], plan.ending_video.to(vid_out))
                            )
                            if plan.ending_audio is not None:
                                end_a_start = timing.audio_tail_start(
                                    plan.frames,
                                    aud_out.shape[-1],
                                    timing.frames_for_tokens(plan.ending_video.shape[2]),
                                )
                                self.assertTrue(
                                    torch.equal(
                                        aud_out[..., end_a_start : end_a_start + plan.ending_audio.shape[-1]],
                                        plan.ending_audio.to(aud_out),
                                    )
                                )
                        if has_mask:
                            frozen = (vm[:, :, :gen_end] < 0.5).expand_as(vid_out[:, :, :gen_end])
                            self.assertTrue(
                                torch.equal(
                                    vid_out[:, :, :gen_end].masked_select(frozen),
                                    base_video[:, :, :gen_end].to(vid_out).masked_select(frozen),
                                )
                            )

    def test_restored_guards_ending_audio_without_ending_video(self):
        latent, plan, _, _, _ = make_prefixless_patch(ending=False, has_spatial_mask=True)
        plan.ending_audio = torch.ones((1, 32, 2, 10), dtype=torch.float32)
        shapes = [t.shape for t in latent["samples"].tensors]
        restored = protection._restored(latent["samples"], shapes, plan, None, core=None)
        self.assertTrue(torch.equal(restored.tensors[1], latent["samples"].tensors[1]))


class WaveletOTSpatialMaskFallbackTest(unittest.TestCase):
    def test_wavelet_ot_spatial_mask_reduces_rgb_drift_caches_targets_preserves_nullspace_and_records_diagnostics(self):
        """Spatially masked wavelet_ot patches route to host-base photometric anchoring, cache targets, preserve 21D nullspace, and record fallback diagnostics."""
        import comfy.utils
        from h3_continuity import wavelet_ot

        pinv = protection._H3_RGB_RIDGE_PINV
        u_perp = wavelet_ot.H3_ORTHO_NULLSPACE_BASIS
        small_rgb_drift = (torch.tensor([0.12, -0.09, 0.10]) @ pinv).view(1, 24, 1, 1, 1)

        for patch_kind in ("ai_chunk", "keyframe_chunk"):
            for dtype in (torch.float32, torch.bfloat16):
                with self.subTest(patch_kind=patch_kind, dtype=dtype):
                    latent, plan, front, base_video, ctx_tok, gen_end = make_spatial_patch(
                        ending=True, patch_kind=patch_kind, has_spatial_mask=True, mask_pattern="half", dtype=dtype
                    )
                    base = patcher()
                    descriptor = dict(
                        method=protection.METHOD, source_box="box_1", source_index=1, source_stamp=[1, 2]
                    )
                    anchor_clip = torch.randn(1, 24, 12, 4, 4) * 0.35 + 0.2
                    vm = latent["noise_mask"].tensors[0]
                    edit_mask = vm[:, :, ctx_tok:gen_end]
                    active_bool = (edit_mask > 0.5).expand_as(base_video[:, :, ctx_tok:gen_end])
                    frozen_bool = ~active_bool

                    def drift_predict(xx, _tt, **c):
                        vid, aud = comfy.utils.unpack_latents(xx, c["latent_shapes"])
                        drifted = vid.clone()
                        drift = small_rgb_drift.to(device=vid.device, dtype=vid.dtype)
                        m = edit_mask.to(device=vid.device, dtype=vid.dtype)
                        drifted[:, :, ctx_tok:gen_end] = drifted[:, :, ctx_tok:gen_end] + drift * m
                        return comfy.utils.pack_latents((drifted, aud))[0]

                    with (
                        mock.patch.object(protection, "load_anchors", return_value=(front, None, descriptor)),
                        mock.patch.object(protection, "load_anchor_clip", return_value=(anchor_clip, 0)),
                        mock.patch.object(protection, "_current_source"),
                        mock.patch.object(
                            protection,
                            "_compute_per_token_rgb_photometric_targets",
                            wraps=protection._compute_per_token_rgb_photometric_targets,
                        ) as spy_photo,
                        mock.patch.object(
                            protection,
                            "_stabilize_video",
                            wraps=protection._stabilize_video,
                        ) as spy_stab,
                    ):
                        model, prepared, owned, info = protection.H3C_ContinuityProtection.execute(
                            base, latent, plan, enabled=True, strength=0.80, mode="wavelet_ot"
                        ).args
                        self.assertIn("Spatial mask active", info)
                        self.assertIn("wavelet_ot", info)
                        self.assertIn("photometric", info)
                        # Precomputed once per active phase during execute() (<= 2 calls).
                        self.assertGreater(spy_photo.call_count, 0)
                        self.assertLessEqual(spy_photo.call_count, 2)
                        spy_photo.reset_mock()

                        (normal, denoised), guider = run(
                            model, prepared, steps=3, custom_predict=drift_predict
                        )
                        # Zero recomputations across all sampling steps.
                        self.assertEqual(spy_photo.call_count, 0)
                        self.assertGreater(spy_stab.call_count, 0)
                        for call in spy_stab.call_args_list:
                            self.assertIs(call.kwargs.get("photometric"), True)
                            self.assertIs(call.kwargs.get("match_mean"), False)
                            self.assertIsNotNone(call.kwargs.get("spatial_photo_targets"))

                        receipt = owned.protection_receipt
                        self.assertTrue(receipt.complete)
                        self.assertEqual(receipt.descriptor.get("protection_mode"), "wavelet_ot")
                        self.assertIs(receipt.descriptor.get("spatial_mask"), True)
                        self.assertEqual(receipt.descriptor.get("spatial_mask_reference"), "host_base")
                        self.assertEqual(receipt.descriptor.get("spatial_mask_fallback"), "photometric")
                        self.assertNotIn("spatial_mask_empty", receipt.descriptor)

                        # cache_descriptor, receipt serialization, and validate_save round-trip preserve spatial_mask_fallback.
                        cache_desc = protection.cache_descriptor(owned, strength=0.80, mode="wavelet_ot")
                        self.assertIs(cache_desc.get("has_spatial_mask"), True)
                        self.assertEqual(cache_desc.get("spatial_mask_fallback"), "photometric")
                        raw_receipt = protection.serialize_receipt(receipt, normal["samples"])
                        restored_receipt = protection.deserialize_receipt(raw_receipt)
                        self.assertIsNotNone(restored_receipt)
                        self.assertEqual(restored_receipt.descriptor.get("spatial_mask_fallback"), "photometric")
                        cached_latent = dict(normal, **{protection.RECEIPT_KEY: restored_receipt})
                        validated = protection.validate_save(owned, cached_latent)
                        self.assertEqual(validated.get("spatial_mask_fallback"), "photometric")

                    # Measurable RGB exposure error reduction on active pixels after _stabilize_packed.
                    expected_in = model.model.latent_format.process_in(base_video.float())
                    shapes = [tuple(t.shape) for t in prepared["samples"].tensors]
                    self.assertTrue(guider.denoised_outputs)
                    raw_vid, _ = comfy.utils.unpack_latents(guider.raw_predictions[0], shapes)
                    stab_vid, _ = comfy.utils.unpack_latents(guider.denoised_outputs[0], shapes)

                    raw_edit = raw_vid[:, :, ctx_tok:gen_end].float()
                    stab_edit = stab_vid[:, :, ctx_tok:gen_end].float()
                    base_edit = expected_in[:, :, ctx_tok:gen_end].float()
                    err_before = (raw_edit.masked_select(active_bool) - base_edit.masked_select(active_bool)).abs().mean().item()
                    err_after = (stab_edit.masked_select(active_bool) - base_edit.masked_select(active_bool)).abs().mean().item()
                    self.assertLess(err_after, err_before * 0.75)

                    # 21D orthogonal nullspace ker(A^T) receives zero photometric perturbation in float32.
                    if dtype == torch.float32:
                        delta_edit = stab_edit - raw_edit
                        ortho_delta = torch.einsum("bcthw,ck->bkthw", delta_edit, u_perp)
                        self.assertLess(float(ortho_delta.abs().max().item()), 1e-5)

                    # Frozen 0.0 mask pixels, prefix, and suffix remain bit-exact across outputs.
                    expected_frozen = base_video[:, :, ctx_tok:gen_end].masked_select(frozen_bool)
                    for output in (normal, denoised):
                        out_v = output["samples"].tensors[0]
                        self.assertEqual(out_v.dtype, dtype)
                        self.assertTrue(bool(torch.isfinite(out_v).all()))
                        self.assertTrue(torch.equal(out_v[:, :, :ctx_tok], base_video[:, :, :ctx_tok]))
                        self.assertTrue(torch.equal(out_v[:, :, gen_end:], base_video[:, :, gen_end:]))
                        self.assertTrue(
                            torch.equal(out_v[:, :, ctx_tok:gen_end].masked_select(frozen_bool), expected_frozen)
                        )

        # Non-wavelet_ot modes do not set spatial_mask_fallback in receipt.descriptor.
        for other_mode in ("full", "photometric", "contrast_only"):
            with self.subTest(other_mode=other_mode):
                latent, plan, front, _, _, _ = make_spatial_patch(ending=True, has_spatial_mask=True)
                descriptor = dict(method=protection.METHOD, source_box="box_1", source_index=1, source_stamp=[1, 2])
                anchor_clip = torch.randn(1, 24, 12, 4, 4) * 0.35 + 0.2
                with (
                    mock.patch.object(protection, "load_anchors", return_value=(front, None, descriptor)),
                    mock.patch.object(protection, "load_anchor_clip", return_value=(anchor_clip, 0)),
                    mock.patch.object(protection, "_current_source"),
                ):
                    model, prepared, owned, info = protection.H3C_ContinuityProtection.execute(
                        patcher(), latent, plan, enabled=True, strength=0.70, mode=other_mode
                    ).args
                    run(model, prepared, steps=2)
                    cache_desc = protection.cache_descriptor(owned, strength=0.70, mode=other_mode)
                self.assertNotIn("spatial_mask_fallback", cache_desc)
                self.assertNotIn("spatial_mask_fallback", owned.protection_receipt.descriptor)
                self.assertNotIn("wavelet_ot spatial fallback", info)

    def test_wavelet_ot_spatial_mask_bimodal_zero_drift_identity_and_intentional_edit_soft_gating(self):
        """In wavelet_ot mode, bimodal zero-drift stays within dtype tolerance and large intentional RGB edits pass through soft gating."""
        import comfy.utils

        pinv = protection._H3_RGB_RIDGE_PINV
        big_rgb_shift = (torch.tensor([0.75, -0.55, 0.60]) @ pinv).view(1, 24, 1, 1, 1)
        small_rgb_shift = (torch.tensor([0.10, 0.10, 0.10]) @ pinv).view(1, 24, 1, 1, 1)

        for dtype in (torch.float32, torch.bfloat16):
            atol = 1e-5 if dtype == torch.float32 else 2e-2
            with self.subTest(dtype=dtype):
                torch.manual_seed(707)
                latent, plan, front, _, ctx_tok, gen_end = make_spatial_patch(
                    ending=True, has_spatial_mask=True, mask_pattern="half", dtype=dtype
                )
                video, _ = latent["samples"].tensors
                total_tok, h_lat, w_lat = video.shape[2], video.shape[3], video.shape[4]

                # Bimodal host clip: bright background (+1.8), dark 2x2 foreground (-1.4) = 25% of frame.
                bimodal_base = (torch.randn(1, 24, total_tok, h_lat, w_lat) * 0.35 + 1.8).to(dtype)
                bimodal_base[:, :, :ctx_tok] = plan.carried_video
                bimodal_base[:, :, gen_end:] = plan.ending_video
                bimodal_mask = torch.zeros((1, 1, total_tok, h_lat, w_lat), dtype=torch.float32)
                bimodal_mask[:, :, ctx_tok:gen_end, 1:3, 1:3] = 1.0
                bimodal_base[:, :, ctx_tok:gen_end, 1:3, 1:3] = (
                    torch.randn(1, 24, gen_end - ctx_tok, 2, 2) * 0.45 - 1.4
                ).to(dtype)
                latent = latents.apply_spatial_mask(
                    latent, bimodal_base, bimodal_mask, edit_start_token=ctx_tok, edit_end_token=gen_end, node="H3 Timeline"
                )
                descriptor = dict(method=protection.METHOD, source_box="box_1", source_index=1, source_stamp=[1, 2])
                anchor_clip = torch.randn(1, 24, 12, h_lat, w_lat) * 0.25 + 2.5

                with (
                    mock.patch.object(protection, "load_anchors", return_value=(front, None, descriptor)),
                    mock.patch.object(protection, "load_anchor_clip", return_value=(anchor_clip, 0)),
                    mock.patch.object(protection, "_current_source"),
                ):
                    model, prepared, owned, _ = protection.H3C_ContinuityProtection.execute(
                        patcher(), latent, plan, enabled=True, strength=0.85, mode="wavelet_ot"
                    ).args
                    (normal, denoised), guider = run(model, prepared, steps=3)

                expected_in = model.model.latent_format.process_in(bimodal_base.float())
                shapes = [tuple(t.shape) for t in prepared["samples"].tensors]
                edit_mask = bimodal_mask[:, :, ctx_tok:gen_end]
                frozen_edit = (edit_mask < 0.5).expand_as(bimodal_base[:, :, ctx_tok:gen_end])
                for denoised_packed in guider.denoised_outputs:
                    vid_d, _ = comfy.utils.unpack_latents(denoised_packed, shapes)
                    self.assertEqual(vid_d.dtype, dtype)
                    diff = (vid_d[:, :, ctx_tok:gen_end].float() - expected_in[:, :, ctx_tok:gen_end]).abs().max().item()
                    self.assertLessEqual(diff, atol)
                for output in (normal, denoised):
                    out_v = output["samples"].tensors[0]
                    self.assertTrue(
                        torch.equal(
                            out_v[:, :, ctx_tok:gen_end].masked_select(frozen_edit),
                            bimodal_base[:, :, ctx_tok:gen_end].masked_select(frozen_edit),
                        )
                    )

        # Intentional large RGB shift (>= PHOTO_GATE_ZERO) passes through photometric soft gating; small drift is pulled back.
        torch.manual_seed(708)
        latent, plan, front, _, ctx_tok, gen_end = make_spatial_patch(
            ending=True, has_spatial_mask=True, mask_pattern="half", dtype=torch.float32
        )
        video, _ = latent["samples"].tensors
        total_tok, h_lat, w_lat = video.shape[2], video.shape[3], video.shape[4]
        bimodal_base = torch.randn(1, 24, total_tok, h_lat, w_lat) * 0.35 + 1.8
        bimodal_base[:, :, :ctx_tok] = plan.carried_video
        bimodal_base[:, :, gen_end:] = plan.ending_video
        bimodal_mask = torch.zeros((1, 1, total_tok, h_lat, w_lat), dtype=torch.float32)
        bimodal_mask[:, :, ctx_tok:gen_end, 1:3, 1:3] = 1.0
        bimodal_base[:, :, ctx_tok:gen_end, 1:3, 1:3] = torch.randn(1, 24, gen_end - ctx_tok, 2, 2) * 0.45 - 1.4
        latent = latents.apply_spatial_mask(
            latent, bimodal_base, bimodal_mask, edit_start_token=ctx_tok, edit_end_token=gen_end, node="H3 Timeline"
        )
        edit_mask = bimodal_mask[:, :, ctx_tok:gen_end]
        active_bool = (edit_mask > 0.5).expand_as(bimodal_base[:, :, ctx_tok:gen_end])
        descriptor = dict(method=protection.METHOD, source_box="box_1", source_index=1, source_stamp=[1, 2])
        anchor_clip = torch.randn(1, 24, 12, h_lat, w_lat) * 0.25 + 2.5

        def make_shift_predict(shift_vec):
            def _predict(xx, _tt, **c):
                vid, aud = comfy.utils.unpack_latents(xx, c["latent_shapes"])
                shifted = vid.clone()
                shifted[:, :, ctx_tok:gen_end] = shifted[:, :, ctx_tok:gen_end] + shift_vec * edit_mask
                return comfy.utils.pack_latents((shifted, aud))[0]
            return _predict

        with (
            mock.patch.object(protection, "load_anchors", return_value=(front, None, descriptor)),
            mock.patch.object(protection, "load_anchor_clip", return_value=(anchor_clip, 0)),
            mock.patch.object(protection, "_current_source"),
        ):
            model_big, prep_big, _, _ = protection.H3C_ContinuityProtection.execute(
                patcher(), latent, plan, enabled=True, strength=0.85, mode="wavelet_ot"
            ).args
            _, guider_big = run(model_big, prep_big, steps=2, custom_predict=make_shift_predict(big_rgb_shift))

            model_small, prep_small, _, _ = protection.H3C_ContinuityProtection.execute(
                patcher(), latent, plan, enabled=True, strength=0.85, mode="wavelet_ot"
            ).args
            _, guider_small = run(model_small, prep_small, steps=2, custom_predict=make_shift_predict(small_rgb_shift))

        shapes = [tuple(t.shape) for t in prep_big["samples"].tensors]
        expected_in = model_big.model.latent_format.process_in(bimodal_base.float())[:, :, ctx_tok:gen_end]
        raw_big, _ = comfy.utils.unpack_latents(guider_big.raw_predictions[0], shapes)
        out_big, _ = comfy.utils.unpack_latents(guider_big.denoised_outputs[0], shapes)
        self.assertLess((out_big[:, :, ctx_tok:gen_end] - raw_big[:, :, ctx_tok:gen_end]).abs().max().item(), 1e-4)

        raw_small, _ = comfy.utils.unpack_latents(guider_small.raw_predictions[0], shapes)
        out_small, _ = comfy.utils.unpack_latents(guider_small.denoised_outputs[0], shapes)
        err_before = (raw_small[:, :, ctx_tok:gen_end].masked_select(active_bool) - expected_in.masked_select(active_bool)).abs().mean().item()
        err_after = (out_small[:, :, ctx_tok:gen_end].masked_select(active_bool) - expected_in.masked_select(active_bool)).abs().mean().item()
        self.assertLess(err_after, err_before)

    def test_wavelet_ot_spatial_mask_keeps_visual_memory_refs_on_full_frame_wavelet_ot(self):
        """Carried visual-memory refs in evaluate still run full-frame wavelet_ot.stabilize_wavelet_ot against unmasked wavelet_anc_stats."""
        from h3_continuity import wavelet_ot

        torch.manual_seed(612)
        latent, plan, front, base_video, ctx_tok, gen_end = make_spatial_patch(
            ending=True, has_spatial_mask=True, mask_pattern="half"
        )
        video, _ = latent["samples"].tensors
        h_lat, w_lat = video.shape[3], video.shape[4]
        anchor_clip = torch.randn(1, 24, 12, h_lat, w_lat) * 0.25 + 1.5
        mem_ref = torch.randn(1, 24, 5, h_lat, w_lat) * 0.25 - 1.0
        payload = {
            "refs": [{"latent": mem_ref.clone(), "h3c_memory": True, "kind": "video"}],
            "keyframes": [],
            "cond_video_latents": [mem_ref.clone()],
        }
        descriptor = dict(method=protection.METHOD, source_box="box_1", source_index=1, source_stamp=[1, 2])

        with (
            mock.patch.object(protection, "load_anchors", return_value=(front, None, descriptor)),
            mock.patch.object(protection, "load_anchor_clip", return_value=(anchor_clip, 0)),
            mock.patch.object(protection, "_current_source"),
            mock.patch.object(wavelet_ot, "stabilize_wavelet_ot", wraps=wavelet_ot.stabilize_wavelet_ot) as spy_wav,
            mock.patch.object(protection, "_stabilize_video", wraps=protection._stabilize_video) as spy_stab,
        ):
            model, prepared, owned, _ = protection.H3C_ContinuityProtection.execute(
                patcher(), latent, plan, enabled=True, strength=0.80, mode="wavelet_ot"
            ).args
            _, guider = run(model, prepared, steps=2, payload=payload)

        # Visual-memory ref was stabilized once (and cached) via full-frame wavelet_ot.
        self.assertEqual(spy_wav.call_count, 1)
        self.assertTrue(guider.seen_payloads)
        stab_ref = guider.seen_payloads[0]["cond_video_latents"][0]
        self.assertFalse(torch.equal(stab_ref, mem_ref))
        self.assertTrue(bool(torch.isfinite(stab_ref).all()))
        # Spatially masked edit span used host-base photometric fallback.
        self.assertGreater(spy_stab.call_count, 0)
        for call in spy_stab.call_args_list:
            self.assertIs(call.kwargs.get("photometric"), True)
            self.assertIs(call.kwargs.get("match_mean"), False)
        self.assertEqual(owned.protection_receipt.descriptor.get("spatial_mask_fallback"), "photometric")

    def test_wavelet_ot_spatial_mask_edge_patterns_moving_partial_phase0_single_pixel_and_empty(self):
        """Moving, partial-empty, phase0-empty, single-pixel, all-ones, and all-empty masks run cleanly in wavelet_ot mode with bit-exact frozen pixels."""
        for pattern in ("partial_empty_tokens", "phase0_empty", "single_pixel", "all_ones", "empty", "moving"):
            with self.subTest(pattern=pattern):
                if pattern == "moving":
                    latent, plan, front, base_video, ctx_tok, gen_end = make_spatial_patch(
                        ending=True, has_spatial_mask=True, mask_pattern="half"
                    )
                    video, _ = latent["samples"].tensors
                    total_tok, h_lat, w_lat = video.shape[2], video.shape[3], video.shape[4]
                    moving_grid = torch.zeros((1, 1, total_tok, h_lat, w_lat), dtype=torch.float32)
                    for idx_k, tok in enumerate(range(ctx_tok, gen_end)):
                        if idx_k == 2:
                            continue  # leave one empty token inside the moving mask
                        r0 = idx_k % (h_lat - 1)
                        c0 = (idx_k + 1) % (w_lat - 1)
                        moving_grid[:, :, tok, r0 : r0 + 2, c0 : c0 + 2] = 1.0
                    latent = latents.apply_spatial_mask(
                        latent, base_video, moving_grid,
                        edit_start_token=ctx_tok, edit_end_token=gen_end, node="H3 Timeline",
                    )
                else:
                    latent, plan, front, base_video, ctx_tok, gen_end = make_spatial_patch(
                        ending=True, has_spatial_mask=True, mask_pattern=pattern
                    )

                descriptor = dict(method=protection.METHOD, source_box="box_1", source_index=1, source_stamp=[1, 2])
                anchor_clip = torch.randn(1, 24, 12, 4, 4) * 0.35 + 0.2
                with (
                    mock.patch.object(protection, "load_anchors", return_value=(front, None, descriptor)),
                    mock.patch.object(protection, "load_anchor_clip", return_value=(anchor_clip, 0)),
                    mock.patch.object(protection, "_current_source"),
                    mock.patch.object(protection, "_stabilize_video", wraps=protection._stabilize_video) as spy_stab,
                ):
                    model, prepared, owned, info = protection.H3C_ContinuityProtection.execute(
                        patcher(), latent, plan, enabled=True, strength=0.80, mode="wavelet_ot"
                    ).args
                    (normal, denoised), _ = run(model, prepared, steps=2)

                receipt = owned.protection_receipt
                self.assertTrue(receipt.complete)
                self.assertIs(receipt.descriptor.get("spatial_mask"), True)
                if pattern == "empty":
                    self.assertIn("Spatial mask empty", info)
                    self.assertEqual(spy_stab.call_count, 0)
                    self.assertIs(receipt.descriptor.get("spatial_mask_empty"), True)
                    self.assertNotIn("spatial_mask_reference", receipt.descriptor)
                    self.assertNotIn("spatial_mask_fallback", receipt.descriptor)
                    for output in (normal, denoised):
                        self.assertTrue(torch.equal(output["samples"].tensors[0], base_video))
                else:
                    self.assertIn("wavelet_ot", info)
                    self.assertGreater(spy_stab.call_count, 0)
                    self.assertEqual(receipt.descriptor.get("spatial_mask_reference"), "host_base")
                    self.assertEqual(receipt.descriptor.get("spatial_mask_fallback"), "photometric")
                    vm = prepared["noise_mask"].tensors[0]
                    frozen_edit = (vm[:, :, ctx_tok:gen_end] < 0.5).expand_as(base_video[:, :, ctx_tok:gen_end])
                    expected_frozen = base_video[:, :, ctx_tok:gen_end].masked_select(frozen_edit)
                    for output in (normal, denoised):
                        out_v = output["samples"].tensors[0]
                        self.assertTrue(bool(torch.isfinite(out_v).all()))
                        self.assertTrue(torch.equal(out_v[:, :, :ctx_tok], base_video[:, :, :ctx_tok]))
                        self.assertTrue(torch.equal(out_v[:, :, gen_end:], base_video[:, :, gen_end:]))
                        self.assertTrue(
                            torch.equal(out_v[:, :, ctx_tok:gen_end].masked_select(frozen_edit), expected_frozen)
                        )

    def test_wavelet_ot_spatial_mask_cache_descriptor_and_stale_cached_receipt_rejection(self):
        """cache_descriptor records spatial_mask_fallback for spatially masked wavelet_ot and _validate_cached_receipt rejects stale pre-fallback receipts."""
        import copy

        latent, plan, front, _, _, _ = make_spatial_patch(ending=True, has_spatial_mask=True, mask_pattern="half")
        descriptor = dict(method=protection.METHOD, source_box="box_1", source_index=1, source_stamp=[1, 2])
        anchor_clip = torch.randn(1, 24, 12, 4, 4) * 0.35 + 0.2

        # Unmasked wavelet_ot segment must NOT set spatial_mask_fallback in cache_descriptor.
        unmasked_latent, unmasked_plan, unmasked_front = carried(context=39, ending=True)
        unmasked_plan.timeline = {"patch": "patch_unmasked_1", "box": "box_1", "patch_kind": "ai_chunk"}

        with (
            mock.patch.object(protection, "load_anchors", return_value=(front, None, descriptor)),
            mock.patch.object(protection, "load_anchor_clip", return_value=(anchor_clip, 0)),
            mock.patch.object(protection, "_current_source"),
        ):
            # 1. cache_descriptor differentiates spatially masked wavelet_ot from unmasked and non-wavelet modes.
            masked_wav_desc = protection.cache_descriptor(plan, strength=0.80, mode="wavelet_ot")
            self.assertIs(masked_wav_desc.get("has_spatial_mask"), True)
            self.assertEqual(masked_wav_desc.get("spatial_mask_fallback"), "photometric")

            unmasked_wav_desc = protection.cache_descriptor(unmasked_plan, strength=0.80, mode="wavelet_ot")
            self.assertIs(unmasked_wav_desc.get("has_spatial_mask"), False)
            self.assertNotIn("spatial_mask_fallback", unmasked_wav_desc)

            for other_mode in ("full", "photometric", "contrast_only"):
                other_desc = protection.cache_descriptor(plan, strength=0.80, mode=other_mode)
                self.assertIs(other_desc.get("has_spatial_mask"), True)
                self.assertNotIn("spatial_mask_fallback", other_desc)

            # 2. Live run + cached receipt round-trip through validate_save -> _validate_cached_receipt.
            model, prepared, owned, _ = protection.H3C_ContinuityProtection.execute(
                patcher(), latent, plan, enabled=True, strength=0.80, mode="wavelet_ot"
            ).args
            (normal, _), _ = run(model, prepared, steps=2)
            raw_receipt = protection.serialize_receipt(owned.protection_receipt, normal["samples"])

            # Valid cached receipt passes validate_save via _validate_cached_receipt.
            valid_cached = protection.deserialize_receipt(copy.deepcopy(raw_receipt))
            self.assertIs(valid_cached.from_cache, True)
            validated = protection.validate_save(owned, dict(normal, **{protection.RECEIPT_KEY: valid_cached}))
            self.assertEqual(validated.get("spatial_mask_fallback"), "photometric")

            # Stale pre-PR-#785 cached receipt (missing spatial_mask_fallback) must be rejected.
            stale_raw = copy.deepcopy(raw_receipt)
            stale_raw["descriptor"].pop("spatial_mask_fallback", None)
            stale_cached = protection.deserialize_receipt(stale_raw)
            with self.assertRaisesRegex(ValueError, "spatial mask fallback"):
                protection.validate_save(owned, dict(normal, **{protection.RECEIPT_KEY: stale_cached}))

            # Mismatched fallback value must also be rejected.
            wrong_raw = copy.deepcopy(raw_receipt)
            wrong_raw["descriptor"]["spatial_mask_fallback"] = "contrast_only"
            wrong_cached = protection.deserialize_receipt(wrong_raw)
            with self.assertRaisesRegex(ValueError, "spatial mask fallback"):
                protection.validate_save(owned, dict(normal, **{protection.RECEIPT_KEY: wrong_cached}))

            # 3. Empty spatial mask in wavelet_ot omits spatial_mask_fallback and passes validate_save;
            #    injecting spatial_mask_fallback='photometric' on an empty mask must be rejected.
            empty_latent, empty_plan, empty_front, _, _, _ = make_spatial_patch(
                ending=True, has_spatial_mask=True, mask_pattern="empty"
            )
            e_model, e_prepared, e_owned, _ = protection.H3C_ContinuityProtection.execute(
                patcher(), empty_latent, empty_plan, enabled=True, strength=0.80, mode="wavelet_ot"
            ).args
            (e_normal, _), _ = run(e_model, e_prepared, steps=2)
            e_raw = protection.serialize_receipt(e_owned.protection_receipt, e_normal["samples"])
            self.assertNotIn("spatial_mask_fallback", e_raw["descriptor"])
            e_valid = protection.deserialize_receipt(copy.deepcopy(e_raw))
            e_validated = protection.validate_save(e_owned, dict(e_normal, **{protection.RECEIPT_KEY: e_valid}))
            self.assertNotIn("spatial_mask_fallback", e_validated)

            e_bad_raw = copy.deepcopy(e_raw)
            e_bad_raw["descriptor"]["spatial_mask_fallback"] = "photometric"
            e_bad = protection.deserialize_receipt(e_bad_raw)
            with self.assertRaisesRegex(ValueError, "spatial mask fallback"):
                protection.validate_save(e_owned, dict(e_normal, **{protection.RECEIPT_KEY: e_bad}))


if __name__ == "__main__":
    unittest.main()
