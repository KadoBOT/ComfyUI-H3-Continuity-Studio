"""Mathematical and integration unit tests for 2-level Haar Wavelet Sliced-Wasserstein OT (`mode="wavelet_ot"`)."""

from __future__ import annotations

import json
import math
import tempfile
import unittest
from unittest import mock

import torch
from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()
from h3_continuity import nodes, protection, store, wavelet_ot
from tests.python.test_protection_latent import carried
from tests.python.test_protection_sampling import patcher, run


def _latent_from_rgb_map(rgb_map: torch.Tensor) -> torch.Tensor:
    """Construct a 24-ch H3 latent `[B, 24, T, H, W]` whose exact linear RGB projection equals `rgb_map` `[B, 3, T, H, W]`."""
    a = wavelet_ot.H3_LATENT_RGB_FACTORS  # [24, 3]
    bias = wavelet_ot.H3_LATENT_RGB_BIAS.view(1, 3, 1, 1, 1)
    pinv_exact = torch.linalg.pinv(a)  # [3, 24], satisfies pinv_exact @ a == I_3
    return torch.einsum('bdthw,dc->bcthw', rgb_map.float() - bias, pinv_exact)


def _latent_to_rgb_map(z: torch.Tensor) -> torch.Tensor:
    """Project `[B, 24, T, H, W]` latent into `[-1, +1]` linear RGB `[B, 3, T, H, W]`."""
    a = wavelet_ot.H3_LATENT_RGB_FACTORS.to(device=z.device, dtype=torch.float32)
    bias = wavelet_ot.H3_LATENT_RGB_BIAS.to(device=z.device, dtype=torch.float32).view(1, 3, 1, 1, 1)
    return torch.einsum('bcthw,cd->bdthw', z.float(), a) + bias


def _rgb_map_luma(rgb_map: torch.Tensor) -> torch.Tensor:
    return 0.299 * rgb_map[:, 0] + 0.587 * rgb_map[:, 1] + 0.114 * rgb_map[:, 2]


class Haar2LevelWaveletTest(unittest.TestCase):
    def test_exact_2level_reconstruction_across_even_odd_sizes_and_dtypes(self):
        torch.manual_seed(2026)
        sizes = [
            (80, 144),  # divisible by 4 (standard 1280x2304 / 1152x640-class grid)
            (45, 80),   # odd H (H % 4 == 1)
            (34, 60),   # H % 2 == 0, H % 4 == 2 (odd at level 2)
            (35, 61),   # both H and W odd (H % 4 == 3, W % 4 == 1)
            (3, 5),     # tiny odd
            (2, 2),     # tiny < 4 requiring level-2 single-element padding
            (1, 1),     # degenerate 1x1
        ]
        dtype_tols = [
            (torch.float32, 1e-6),
            (torch.float64, 1e-13),
            (torch.float16, 1e-3),
            (torch.bfloat16, 1e-2),
        ]
        for h, w in sizes:
            base = torch.randn(1, 24, 3, h, w, dtype=torch.float64)
            for dtype, tol in dtype_tols:
                with self.subTest(size=(h, w), dtype=str(dtype)):
                    z = base.to(dtype=dtype)
                    decomp = wavelet_ot.dwt2_haar_2level(z)
                    rec = wavelet_ot.idwt2_haar_2level(decomp)
                    self.assertEqual(rec.dtype, dtype)
                    self.assertEqual(tuple(rec.shape), tuple(z.shape))
                    max_err = float((rec.float() - z.float()).abs().max().item())
                    self.assertLessEqual(max_err, tol)

        # 4D [B, C, H, W] input also round-trips identically.
        z4 = torch.randn(2, 24, 35, 61, dtype=torch.float32)
        rec4 = wavelet_ot.idwt2_haar_2level(wavelet_ot.dwt2_haar_2level(z4))
        self.assertEqual(tuple(rec4.shape), tuple(z4.shape))
        self.assertLess(float((rec4 - z4).abs().max().item()), 1e-6)

    def test_parseval_energy_preservation_and_directional_subband_orthogonality(self):
        torch.manual_seed(77)
        for h, w in ((80, 144), (16, 24)):
            z = torch.randn(1, 24, 5, h, w, dtype=torch.float64)
            d = wavelet_ot.dwt2_haar_2level(z)
            total_e = float((z * z).sum().item())
            sub_e = sum(
                float((b * b).sum().item())
                for b in (d.ll2, d.lh2, d.hl2, d.hh2, d.lh1, d.hl1, d.hh1)
            )
            self.assertAlmostEqual(sub_e / total_e, 1.0, places=12)

        # Pure 2x2 patterns isolate cleanly into LL2, LH1, HL1, and HH1.
        dc = torch.full((1, 4, 2, 16, 16), 1.25, dtype=torch.float32)
        d_dc = wavelet_ot.dwt2_haar_2level(dc)
        self.assertTrue(torch.allclose(d_dc.ll2, torch.full_like(d_dc.ll2, 5.0), atol=1e-6))
        for band in (d_dc.lh2, d_dc.hl2, d_dc.hh2, d_dc.lh1, d_dc.hl1, d_dc.hh1):
            self.assertLess(float(band.abs().max().item()), 1e-6)

        # Alternating vertical columns [+1, -1] -> strictly LH1.
        v_stripes = torch.ones(1, 2, 1, 16, 16, dtype=torch.float32)
        v_stripes[..., 1::2] = -1.0
        d_v = wavelet_ot.dwt2_haar_2level(v_stripes)
        self.assertGreater(float(d_v.lh1.abs().mean().item()), 0.99)
        self.assertLess(float(d_v.hl1.abs().max().item()), 1e-6)
        self.assertLess(float(d_v.hh1.abs().max().item()), 1e-6)
        self.assertLess(float(d_v.ll2.abs().max().item()), 1e-6)

        # Alternating horizontal rows [+1; -1] -> strictly HL1.
        h_stripes = torch.ones(1, 2, 1, 16, 16, dtype=torch.float32)
        h_stripes[..., 1::2, :] = -1.0
        d_h = wavelet_ot.dwt2_haar_2level(h_stripes)
        self.assertGreater(float(d_h.hl1.abs().mean().item()), 0.99)
        self.assertLess(float(d_h.lh1.abs().max().item()), 1e-6)
        self.assertLess(float(d_h.hh1.abs().max().item()), 1e-6)

        # 2x2 diagonal checkerboard [+1, -1; -1, +1] -> strictly HH1.
        checker = v_stripes * h_stripes
        d_c = wavelet_ot.dwt2_haar_2level(checker)
        self.assertGreater(float(d_c.hh1.abs().mean().item()), 0.99)
        self.assertLess(float(d_c.lh1.abs().max().item()), 1e-6)
        self.assertLess(float(d_c.hl1.abs().max().item()), 1e-6)
        self.assertLess(float(d_c.ll2.abs().max().item()), 1e-6)


class SubspaceOrthogonalityTest(unittest.TestCase):
    def test_rgb_subspace_constants_and_fibonacci_whitening_identities(self):
        self.assertTrue(torch.equal(wavelet_ot.H3_LATENT_RGB_FACTORS, protection._H3_LATENT_RGB_FACTORS))
        self.assertTrue(torch.equal(wavelet_ot.H3_LATENT_RGB_BIAS, protection._H3_LATENT_RGB_BIAS))
        self.assertTrue(torch.allclose(wavelet_ot.H3_RGB_RIDGE_PINV, protection._H3_RGB_RIDGE_PINV, atol=1e-7))

        theta = wavelet_ot.FIBONACCI_SPHERE_16
        self.assertEqual(tuple(theta.shape), (16, 3))
        self.assertTrue(torch.allclose(theta.norm(dim=-1), torch.ones(16), atol=1e-6))
        # Opponent Y component is non-negative across all 16 directions, and Opponent transform is exact-invertible.
        self.assertTrue(bool((theta[:, 0] >= -1e-7).all()))
        self.assertTrue(torch.allclose(wavelet_ot.H3_RGB_TO_OPPONENT @ wavelet_ot.H3_OPPONENT_TO_RGB, torch.eye(3), atol=1e-6))

        # All 16 directions represent distinct non-collinear 1D projection axes.
        gram = (theta @ theta.T).abs()
        off_diag = gram - torch.diag(torch.diag(gram))
        self.assertLess(float(off_diag.max().item()), 0.99)

        cov = (theta.T @ theta) / 16.0
        ident = cov @ wavelet_ot.FIBONACCI_WHITEN_INV_16
        self.assertTrue(torch.allclose(ident, torch.eye(3), atol=1e-5))

    def test_21d_geometry_nullspace_has_zero_perturbation_across_odd_grids_and_dtypes(self):
        torch.manual_seed(404)
        u_full, _, _ = torch.linalg.svd(wavelet_ot.H3_LATENT_RGB_FACTORS, full_matrices=True)
        u_perp = u_full[:, 3:]  # [24, 21] orthonormal basis for ker(A^T)

        for h, w in ((45, 80), (35, 61)):
            with self.subTest(size=(h, w)):
                y_grid = torch.linspace(-1.0, 1.0, h).view(1, 1, 1, h, 1)
                x_grid = torch.linspace(-1.0, 1.0, w).view(1, 1, 1, 1, w)
                r2 = 0.5 * (x_grid * x_grid + y_grid * y_grid)

                # Clean anchor RGB + rich 21D orthogonal geometry/motion texture across all scales.
                anc_rgb = (0.25 * torch.sin(3.0 * x_grid) + 0.15 * torch.cos(2.0 * y_grid)).expand(1, 3, 6, h, w).clone()
                anc_rgb[:, 0] += 0.05
                anc_rgb[:, 2] -= 0.04
                ortho_content = torch.einsum('bthwk,ck->bcthw', torch.randn(1, 6, h, w, 21) * 0.65, u_perp)
                anc_lat = _latent_from_rgb_map(anc_rgb) + ortho_content

                # Drifted clip: same 21D geometry content, but severe midtone dimming (-0.18), smooth 128-256px warm blotch, and corner vignette.
                blotch = torch.exp(-((x_grid + 0.35).pow(2) + (y_grid + 0.30).pow(2)) / 0.16)
                cur_rgb = anc_rgb.clone() - 0.18
                cur_rgb[:, 0] += 0.16 * blotch.squeeze(1)
                cur_rgb[:, 2] -= 0.14 * blotch.squeeze(1)
                cur_rgb = cur_rgb - 0.25 * r2  # radial corner vignette darkening
                cur_lat = _latent_from_rgb_map(cur_rgb) + ortho_content

                # Direct LL2 SWD OT + radial vignette equalizer strictly span colspace(A) (< 1e-6 in ker(A^T)).
                d_anc = wavelet_ot.dwt2_haar_2level(anc_lat)
                d_cur = wavelet_ot.dwt2_haar_2level(cur_lat)
                swd_t = wavelet_ot.compute_trimmed_swd_target(d_anc.ll2)
                vig_t = wavelet_ot.compute_vignette_stats_ll2(d_anc.ll2)
                ll2_fixed = wavelet_ot.apply_trimmed_swd_ot_ll2(d_cur.ll2, swd_t, alpha=0.90)
                ll2_fixed = wavelet_ot.apply_radial_vignette_equalizer_ll2(ll2_fixed, vig_t, alpha=0.90)
                ll2_ortho = torch.einsum('bcthw,ck->bthwk', ll2_fixed - d_cur.ll2, u_perp)
                self.assertLess(float(ll2_ortho.abs().max().item()), 1e-5)

                # Full end-to-end 2-level Haar + SWD OT + vignette + IDWT reconstruction preserves 21D nullspace (< 1e-5).
                stats = wavelet_ot.compute_wavelet_phase_stats(anc_lat, abs_offset=0)
                out_lat = wavelet_ot.stabilize_wavelet_ot(cur_lat, stats, abs_offset=0, strength=0.85)

                delta = out_lat - cur_lat
                self.assertGreater(float(delta.abs().max().item()), 0.08)
                ortho_delta = torch.einsum('bcthw,ck->bthwk', delta, u_perp)
                self.assertLess(float(ortho_delta.abs().max().item()), 1e-5)

                # Half / bfloat16 dtypes preserve output dtype cleanly.
                for half_dt in (torch.float16, torch.bfloat16):
                    out_half = wavelet_ot.stabilize_wavelet_ot(cur_lat.to(half_dt), stats, abs_offset=0, strength=0.70)
                    self.assertEqual(out_half.dtype, half_dt)


class TrimmedMidtoneSlicedWassersteinTest(unittest.TestCase):
    def test_midtone_p50_sag_and_warm_blotch_corrected_where_p95_y15_stay_pinned(self):
        torch.manual_seed(505)
        h, w = 48, 80
        # Build room with pinned dark shadows (-0.65, 16%), pinned bright trim (+0.50, 10%), and indoor midtones (74% around 0.00).
        anc_rgb = torch.zeros(1, 3, 5, h, w)
        anc_rgb[:, :, :, :8, :] = -0.65    # 16.7% dark shadow band -> pins y_p15
        anc_rgb[:, :, :, -5:, :] = 0.50    # 10.4% highlight band -> pins p95
        mid_y = torch.linspace(-0.20, 0.20, h - 13).view(1, 1, 1, h - 13, 1)
        anc_rgb[:, :, :, 8:-5, :] = mid_y.expand(1, 3, 5, h - 13, w)
        anc_lat = _latent_from_rgb_map(anc_rgb)

        # Nonlinear midtone sag (-0.18 on midtones) + 128-256px warm orange blotch on left wall; shadows & highlights untouched!
        drifted_rgb = anc_rgb.clone()
        drifted_rgb[:, :, :, 8:-5, :] -= 0.18
        drifted_rgb[:, 0, :, 12:28, 10:34] += 0.16   # 16x24 latent = 256x384px warm blotch
        drifted_rgb[:, 2, :, 12:28, 10:34] -= 0.16
        drifted_lat = _latent_from_rgb_map(drifted_rgb)

        wav_stats = wavelet_ot.compute_wavelet_phase_stats(anc_lat, abs_offset=0)
        out_wav = wavelet_ot.stabilize_wavelet_ot(drifted_lat, wav_stats, abs_offset=0, strength=1.0)

        anc_luma = _rgb_map_luma(_latent_to_rgb_map(anc_lat))
        before_luma = _rgb_map_luma(_latent_to_rgb_map(drifted_lat))
        after_luma = _rgb_map_luma(_latent_to_rgb_map(out_wav))

        p50_anc = float(torch.quantile(anc_luma.flatten(), 0.50).item())
        p50_before = float(torch.quantile(before_luma.flatten(), 0.50).item())
        p50_after = float(torch.quantile(after_luma.flatten(), 0.50).item())

        self.assertLess(p50_before, p50_anc - 0.14)
        self.assertLess(abs(p50_after - p50_anc), 0.025)

        # 128-256px warm blotch R-B excess is strongly suppressed.
        out_rgb = _latent_to_rgb_map(out_wav)
        anc_rb = float((anc_rgb[:, 0, :, 12:28, 10:34] - anc_rgb[:, 2, :, 12:28, 10:34]).mean().item())
        before_rb = float((drifted_rgb[:, 0, :, 12:28, 10:34] - drifted_rgb[:, 2, :, 12:28, 10:34]).mean().item())
        after_rb = float((out_rgb[:, 0, :, 12:28, 10:34] - out_rgb[:, 2, :, 12:28, 10:34]).mean().item())
        self.assertLess(abs(after_rb - anc_rb), 0.38 * abs(before_rb - anc_rb))

    def test_entering_bright_p90_window_never_darkens_walls_while_still_rescuing_dimmed_walls(self):
        h, w = 40, 80
        # Clean anchor: 100% indoor plaster wall spanning [-0.35, +0.15] (median = -0.10, no bright window yet).
        wall_profile = torch.linspace(-0.35, 0.15, h).view(1, 1, 1, h, 1).expand(1, 3, 5, h, w).clone()
        anc_lat = _latent_from_rgb_map(wall_profile)
        wav_stats = wavelet_ot.compute_wavelet_phase_stats(anc_lat, abs_offset=0)

        # Case A: Camera pans so rightmost 10% (8 cols, > p90) is a bright sunlit window (+0.85), wall (90%) unchanged!
        pan_rgb = wall_profile.clone()
        pan_rgb[:, :, :, :, -8:] = 0.85  # 10% bright window (> p90)
        pan_lat = _latent_from_rgb_map(pan_rgb)

        out_pan = wavelet_ot.stabilize_wavelet_ot(pan_lat, wav_stats, abs_offset=0, strength=1.0)
        pan_out_rgb = _latent_to_rgb_map(out_pan)
        wall_luma_before = float(_rgb_map_luma(pan_rgb[:, :, :, :, :-8]).mean().item())
        wall_luma_after = float(_rgb_map_luma(pan_out_rgb[:, :, :, :, :-8]).mean().item())
        win_luma_before = float(_rgb_map_luma(pan_rgb[:, :, :, :, -8:]).mean().item())
        win_luma_after = float(_rgb_map_luma(pan_out_rgb[:, :, :, :, -8:]).mean().item())

        # Zero wall darkening AND bright window highlight stays untouched!
        self.assertLess(abs(wall_luma_after - wall_luma_before), 0.005)
        self.assertLess(abs(win_luma_after - win_luma_before), 0.005)

        # Case B: Wall simultaneously dimmed by -0.12 AND 10% bright window (+0.85) entered frame!
        dim_pan_rgb = wall_profile.clone() - 0.12
        dim_pan_rgb[:, :, :, :, -8:] = 0.85
        dim_pan_lat = _latent_from_rgb_map(dim_pan_rgb)

        out_dim_pan = wavelet_ot.stabilize_wavelet_ot(dim_pan_lat, wav_stats, abs_offset=0, strength=1.0)
        dim_out_rgb = _latent_to_rgb_map(out_dim_pan)
        dim_wall_before = float(torch.quantile(_rgb_map_luma(dim_pan_rgb[:, :, :, :, :-8]).flatten(), 0.50).item())
        dim_wall_after = float(torch.quantile(_rgb_map_luma(dim_out_rgb[:, :, :, :, :-8]).flatten(), 0.50).item())
        anc_wall_p50 = float(torch.quantile(_rgb_map_luma(wall_profile[:, :, :, :, :-8]).flatten(), 0.50).item())
        dim_win_after = float(_rgb_map_luma(dim_out_rgb[:, :, :, :, -8:]).mean().item())

        # Dimmed wall midtones lift cleanly back to anchor while bright window stays uncrushed at +0.85!
        self.assertGreater(dim_wall_after, dim_wall_before + 0.09)
        self.assertLess(abs(dim_wall_after - anc_wall_p50), 0.025)
        self.assertGreater(dim_win_after, 0.83)

    def test_20_hop_chain_halts_cumulative_midtone_dimming_and_vignette_creep(self):
        torch.manual_seed(20)
        h, w = 32, 48
        yg = torch.linspace(-1.0, 1.0, h).view(1, 1, 1, h, 1)
        xg = torch.linspace(-1.0, 1.0, w).view(1, 1, 1, 1, w)
        r2 = 0.5 * (xg * xg + yg * yg)
        anc_rgb = (0.18 * torch.sin(2.5 * xg) + 0.12 * torch.cos(2.0 * yg)).expand(1, 3, 5, h, w).clone()
        anc_lat = _latent_from_rgb_map(anc_rgb)
        stats = wavelet_ot.compute_wavelet_phase_stats(anc_lat, abs_offset=0)

        unprot = anc_lat.clone()
        prot = anc_lat.clone()
        per_hop_drift_rgb = torch.zeros_like(anc_rgb)
        per_hop_drift_rgb[:, 0] = -0.020
        per_hop_drift_rgb[:, 1] = -0.030
        per_hop_drift_rgb[:, 2] = -0.042
        per_hop_vig_rgb = -0.035 * r2.expand_as(anc_rgb)
        hop_delta = _latent_from_rgb_map(anc_rgb + per_hop_drift_rgb + per_hop_vig_rgb) - anc_lat

        for _ in range(20):
            unprot = unprot + hop_delta
            prot = wavelet_ot.stabilize_wavelet_ot(prot + hop_delta, stats, abs_offset=0, strength=0.75)

        anc_p50 = float(torch.quantile(_rgb_map_luma(_latent_to_rgb_map(anc_lat)).flatten(), 0.50).item())
        unprot_p50 = float(torch.quantile(_rgb_map_luma(_latent_to_rgb_map(unprot)).flatten(), 0.50).item())
        prot_p50 = float(torch.quantile(_rgb_map_luma(_latent_to_rgb_map(prot)).flatten(), 0.50).item())
        self.assertGreater(abs(unprot_p50 - anc_p50), 0.40)
        self.assertLess(abs(prot_p50 - anc_p50), 0.05)


class RadialCornerVignetteEqualizerTest(unittest.TestCase):
    def test_radial_vignette_suppressed_without_flattening_intentional_gradients_or_single_corner_objects(self):
        h, w = 45, 80
        yg = torch.linspace(-1.0, 1.0, h).view(1, 1, 1, h, 1)
        xg = torch.linspace(-1.0, 1.0, w).view(1, 1, 1, 1, w)
        r = torch.sqrt(0.5 * (xg * xg + yg * yg))

        anc_rgb = torch.full((1, 3, 4, h, w), 0.15)
        anc_lat = _latent_from_rgb_map(anc_rgb)
        anc_ll2 = wavelet_ot.dwt2_haar_2level(anc_lat).ll2
        anc_vig = wavelet_ot.compute_vignette_stats_ll2(anc_ll2)
        self.assertIsNotNone(anc_vig)
        self.assertAlmostEqual(float(anc_vig.outer_inner_ratio.item()), 1.0, places=4)

        # 1. Symmetric radial corner darkening (r > 0.45 darkened smoothly up to -0.35 in corners).
        falloff = ((r - 0.35) / 0.65).clamp(0.0, 1.0).pow(2)
        vig_rgb = anc_rgb - 0.35 * falloff
        vig_lat = _latent_from_rgb_map(vig_rgb)
        vig_decomp = wavelet_ot.dwt2_haar_2level(vig_lat)
        before_stats = wavelet_ot.compute_vignette_stats_ll2(vig_decomp.ll2)
        eq_ll2 = wavelet_ot.apply_radial_vignette_equalizer_ll2(vig_decomp.ll2, anc_vig, alpha=1.0)
        after_stats = wavelet_ot.compute_vignette_stats_ll2(eq_ll2)

        before_deficit = 1.0 - float(before_stats.outer_inner_ratio.item())
        after_deficit = abs(1.0 - float(after_stats.outer_inner_ratio.item()))
        self.assertGreater(before_deficit, 0.14)
        self.assertLess(after_deficit, 0.025)

        # Inner disk (r < 0.45) center exposure remains strictly untouched.
        eq_lat = wavelet_ot.idwt2_haar_2level(vig_decomp._replace(ll2=eq_ll2))
        inner_mask = (r.squeeze() < 0.35)
        center_before = _rgb_map_luma(_latent_to_rgb_map(vig_lat))[:, :, inner_mask]
        center_after = _rgb_map_luma(_latent_to_rgb_map(eq_lat))[:, :, inner_mask]
        self.assertLess(float((center_after - center_before).abs().max().item()), 1e-4)

        # 2. Intentional linear lighting gradient (bright window on right, shadow on left) -> exact no-op.
        grad_rgb = (0.10 + 0.30 * xg + 0.15 * yg).expand(1, 3, 4, h, w)
        grad_ll2 = wavelet_ot.dwt2_haar_2level(_latent_from_rgb_map(grad_rgb)).ll2
        grad_out = wavelet_ot.apply_radial_vignette_equalizer_ll2(grad_ll2, anc_vig, alpha=1.0)
        self.assertTrue(torch.equal(grad_out, grad_ll2))

        # 3. Single-corner dark foreground object (top-left dark coat) -> exact no-op.
        corner_obj_rgb = anc_rgb.clone()
        corner_obj_rgb[:, :, :, :h // 3, :w // 3] = -0.55
        corner_ll2 = wavelet_ot.dwt2_haar_2level(_latent_from_rgb_map(corner_obj_rgb)).ll2
        corner_out = wavelet_ot.apply_radial_vignette_equalizer_ll2(corner_ll2, anc_vig, alpha=1.0)
        self.assertTrue(torch.equal(corner_out, corner_ll2))


class AnisotropicWaveletDetailDampingTest(unittest.TestCase):
    def test_diagonal_hh1_crackle_suppressed_while_vertical_and_horizontal_edges_preserved(self):
        h, w = 48, 64
        # Clean anchor with crisp vertical door-frame edge (x = 33, straddling 2x2 Haar cell 16)
        # and horizontal shelf edge (y = 25, straddling 2x2 Haar cell 12) so LH1 and HL1 carry true structural edges.
        vx = w // 2 + 1
        hy = h // 2 + 1
        anc = torch.zeros(1, 24, 5, h, w, dtype=torch.float32)
        anc[:, :, :, :, vx:] += 0.80   # sharp vertical step edge -> LH1
        anc[:, :, :, hy:, :] -= 0.50   # sharp horizontal step edge -> HL1
        torch.manual_seed(99)
        anc = anc + torch.randn_like(anc) * 0.01  # tiny baseline sensor floor
        stats = wavelet_ot.compute_wavelet_phase_stats(anc, abs_offset=0)
        d_anc = wavelet_ot.dwt2_haar_2level(anc)

        # Inject heavy 2x2 diagonal checkerboard crackle (+0.35 * [+1, -1; -1, +1]) + 8% crisp edge contrast boost.
        v_alt = torch.ones(1, 1, 1, h, w)
        v_alt[..., 1::2] = -1.0
        h_alt = torch.ones(1, 1, 1, h, w)
        h_alt[..., 1::2, :] = -1.0
        checker = 0.35 * (v_alt * h_alt)

        clean_structural = anc * 1.08
        noisy = clean_structural + checker
        d_noisy = wavelet_ot.dwt2_haar_2level(noisy)
        d_damped = wavelet_ot.damp_anisotropic_wavelet_details(d_noisy, stats[0], strength=1.0)
        out = wavelet_ot.idwt2_haar_2level(d_damped)

        # Diagonal HH1 crackle excess energy is suppressed by > 85%!
        anc_hh1_rms = float(d_anc.hh1.pow(2).mean().sqrt().item())
        noisy_hh1_rms = float(d_noisy.hh1.pow(2).mean().sqrt().item())
        damped_hh1_rms = float(d_damped.hh1.pow(2).mean().sqrt().item())
        hh1_excess_before = noisy_hh1_rms - anc_hh1_rms
        hh1_excess_after = max(0.0, damped_hh1_rms - anc_hh1_rms)
        self.assertGreater(hh1_excess_before, 0.30)
        self.assertLess(hh1_excess_after / hh1_excess_before, 0.15)

        # Vertical (LH1) and horizontal (HL1) structural edges retain > 95% of their true clean step height!
        v_step_clean = float((clean_structural[:, :, :, 10, vx] - clean_structural[:, :, :, 10, vx - 1]).abs().mean().item())
        v_step_out = float((out[:, :, :, 10, vx] - out[:, :, :, 10, vx - 1]).abs().mean().item())
        h_step_clean = float((clean_structural[:, :, :, hy, 10] - clean_structural[:, :, :, hy - 1, 10]).abs().mean().item())
        h_step_out = float((out[:, :, :, hy, 10] - out[:, :, :, hy - 1, 10]).abs().mean().item())
        self.assertGreater(v_step_out / v_step_clean, 0.95)
        self.assertGreater(h_step_out / h_step_clean, 0.95)


    def test_batch_independence_and_intra_clip_seam_feather_preservation(self):
        # Batch B=2 items with completely different exposures must produce identical results to B=1 individual calls.
        anc_lat = _latent_from_rgb_map(torch.full((1, 3, 5, 24, 32), 0.05))
        stats = wavelet_ot.compute_wavelet_phase_stats(anc_lat, abs_offset=0)
        b0 = _latent_from_rgb_map(torch.full((1, 3, 5, 24, 32), -0.25))
        b1 = _latent_from_rgb_map(torch.full((1, 3, 5, 24, 32), 0.30))
        batched = wavelet_ot.stabilize_wavelet_ot(torch.cat([b0, b1], dim=0), stats, abs_offset=0, strength=0.80)
        solo0 = wavelet_ot.stabilize_wavelet_ot(b0, stats, abs_offset=0, strength=0.80)
        solo1 = wavelet_ot.stabilize_wavelet_ot(b1, stats, abs_offset=0, strength=0.80)
        self.assertTrue(torch.allclose(batched[0:1], solo0, atol=1e-5))
        self.assertTrue(torch.allclose(batched[1:2], solo1, atol=1e-5))

        # Same-shot continuation seam feather: opening token 0 stays close to carried tail while outgoing tail locks to root.
        root_lat = _latent_from_rgb_map(torch.full((1, 3, 5, 24, 32), 0.10))
        tail_lat = _latent_from_rgb_map(torch.full((1, 3, 5, 24, 32), -0.10))
        gen_ramp = torch.linspace(-0.10, -0.22, 6).view(1, 1, 6, 1, 1).expand(1, 3, 6, 24, 32)
        gen_lat = _latent_from_rgb_map(gen_ramp)
        r_st = wavelet_ot.compute_wavelet_phase_stats(root_lat, abs_offset=0)
        t_st = wavelet_ot.compute_carried_tail_wavelet_stats(tail_lat)
        feathered = wavelet_ot.stabilize_wavelet_ot(
            gen_lat, r_st, abs_offset=12, strength=1.0, tail_stats=t_st, same_shot=True, seam_feather=8, seam_ramp=2,
        )
        f_luma = _rgb_map_luma(_latent_to_rgb_map(feathered))  # [1, 6, 24, 32]
        tok0_luma = float(f_luma[:, 0].mean().item())
        tok5_luma = float(f_luma[:, 5].mean().item())
        self.assertLess(abs(tok0_luma - (-0.10)), 0.04)  # smooth seam entry near carried tail (-0.10)
        self.assertLess(abs(tok5_luma - 0.10), 0.03)     # outgoing tail fully anchored to clean root (+0.10)


class ContinuityProtectionWaveletOTIntegrationTest(unittest.TestCase):
    def test_phase_0_vs_phase_1_temporal_isolation(self):
        # Give Phase-0 (t % 5 == 0, 1-frame) RGB = -0.25 and Phase-1 (t % 5 != 0, 4-frame) RGB = +0.20.
        anc_rgb = torch.full((1, 3, 10, 16, 16), 0.20)
        anc_rgb[:, :, 0::5] = -0.25
        anc_lat = _latent_from_rgb_map(anc_rgb)
        stats = wavelet_ot.compute_wavelet_phase_stats(anc_lat, abs_offset=0)

        # Input starting at abs_offset=12 (so k=3 -> abs 15 is phase-0; k=0,1,2,4 are phase-1), initialized at 0.0.
        cur_lat = _latent_from_rgb_map(torch.zeros(1, 3, 5, 16, 16))
        out_lat = wavelet_ot.stabilize_wavelet_ot(cur_lat, stats, abs_offset=12, strength=1.0)
        out_luma = _rgb_map_luma(_latent_to_rgb_map(out_lat))  # [1, 5, 16, 16]

        p0_luma = float(out_luma[:, 3].mean().item())
        p1_luma = float(out_luma[:, [0, 1, 2, 4]].mean().item())
        self.assertLess(abs(p0_luma - (-0.25)), 0.02)
        self.assertLess(abs(p1_luma - 0.20), 0.02)

    def test_end_to_end_protection_node_wavelet_ot_carry_zero_memory_refs_cut_memory_and_save(self):
        torch.manual_seed(606)
        latent, segment, front = carried(ending=True)
        anc_rgb = torch.zeros(1, 3, 12, 4, 4)
        anc_rgb[:, :, :, :2, :] = -0.45
        anc_rgb[:, :, :, 2:, :] = 0.35
        anchor = _latent_from_rgb_map(anc_rgb)

        # Attach keyframe + user @video ref + H3C visual-memory ref to verify selective memory-ref stabilization.
        kf_t = torch.randn(1, 24, 1, 4, 4)
        user_t = torch.randn(1, 24, 5, 4, 4)
        mem_t = _latent_from_rgb_map(anc_rgb[:, :, :5] - 0.22)
        payload = {
            'keyframes': [{'latent': kf_t}],
            'refs': [
                {'kind': 'video', 'latent': user_t},
                {'kind': 'video', 'latent': mem_t, 'h3c_memory': True},
            ],
            'cond_video_latents': [kf_t, user_t, mem_t],
        }
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        segment.sequence = nodes.SequenceRef('test', temp.name, 1, None, None, None)
        segment.timeline = {'box': 'b'}
        descriptor = dict(method=protection.METHOD, mode='continuation', source_box='a',
                          source_index=1, source_stem='seg_0001', source_stamp=[1, 2],
                          context_frames=segment.context_frames, capstone_suppressed='ending')

        with mock.patch.object(protection, 'load_anchors', return_value=(front, None, descriptor)), \
                mock.patch.object(protection, 'load_anchor_clip', return_value=(anchor, 0)), \
                mock.patch.object(protection, '_current_source'):
            model, prepared, owned, info = protection.H3C_ContinuityProtection.execute(
                patcher(), latent, segment,
                enabled=True, strength=0.70, mode='wavelet_ot',
            ).args
            outputs, guider = run(model, prepared, steps=3, payload=payload)

        self.assertIn('mode wavelet_ot', info)
        receipt = owned.protection_receipt
        self.assertTrue(receipt.complete)
        self.assertEqual(receipt.descriptor['protection_mode'], 'wavelet_ot')
        self.assertGreater(receipt.post_cfg_calls, 0)

        # User @video ref and keyframe stayed bit-identical; H3C visual-memory ref was stabilized.
        self.assertTrue(guider.seen_payloads)
        seen_cond = guider.seen_payloads[0]['cond_video_latents']
        self.assertTrue(torch.equal(seen_cond[0], kf_t))
        self.assertTrue(torch.equal(seen_cond[1], user_t))
        self.assertFalse(torch.equal(seen_cond[2], mem_t))

        # Exact carryErr == 0.0 on frozen carried prefix (:ctx_tok) AND frozen ending (-end_tok:) + audio!
        ctx_tok = segment.carried_video.shape[2]
        end_tok = segment.ending_video.shape[2]
        for out_idx, out_lat in enumerate(outputs):
            v_out, a_out = out_lat['samples'].tensors
            carry_err = float((v_out[:, :, :ctx_tok] - segment.carried_video.expand_as(v_out[:, :, :ctx_tok])).abs().max().item())
            end_err = float((v_out[:, :, -end_tok:] - segment.ending_video.expand_as(v_out[:, :, -end_tok:])).abs().max().item())
            self.assertEqual(carry_err, 0.0)
            self.assertEqual(end_err, 0.0)
            a_start = segment.carried_audio_start
            a_span = segment.carried_audio.shape[-1]
            expected_audio = segment.carried_audio.to(a_out).expand_as(a_out[..., a_start:a_start + a_span])
            if out_idx == 0:
                self.assertTrue(torch.equal(a_out[..., a_start:a_start + a_span], expected_audio))
            else:
                self.assertTrue(torch.allclose(a_out[..., a_start:a_start + a_span], expected_audio, atol=1e-6))

        # SaveSegment validates receipt and persists `protection_mode == "wavelet_ot"` cleanly.
        with mock.patch('h3_continuity.timeline_api.service.authorize_sequence', return_value=None):
            nodes.H3C_SaveSegment.execute(owned, outputs[1], 24, False, 16)
        saved_rec = store.load_manifest(temp.name)['segments'][0]
        self.assertEqual(saved_rec['timeline']['degradation_protection']['protection_mode'], 'wavelet_ot')
        self.assertNotIn('receipt', json.dumps(saved_rec))

        # Post-cut continuation (`same_shot=False`) anchors color to carried tail while keeping carryErr == 0.0.
        tail_lat = _latent_from_rgb_map(torch.full((1, 3, 5, 16, 16), -0.30))
        root_lat = _latent_from_rgb_map(torch.full((1, 3, 5, 16, 16), 0.25))
        gen_lat = _latent_from_rgb_map(torch.full((1, 3, 5, 16, 16), -0.05))
        r_st = wavelet_ot.compute_wavelet_phase_stats(root_lat, abs_offset=0)
        t_st = wavelet_ot.compute_carried_tail_wavelet_stats(tail_lat)
        post_cut_out = wavelet_ot.stabilize_wavelet_ot(
            gen_lat, r_st, abs_offset=12, strength=1.0, tail_stats=t_st, same_shot=False,
        )
        post_cut_luma = float(_rgb_map_luma(_latent_to_rgb_map(post_cut_out)).mean().item())
        self.assertLess(abs(post_cut_luma - (-0.30)), 0.03)

        # `cut_memory` (`originals is None`, `ctx = 0`) clip completes cleanly in `mode="wavelet_ot"`.
        cm_video = torch.full((2, 24, 7, 4, 4), 0.2)
        cm_audio = torch.full((2, 32, 2, 37), 0.1)
        from comfy.nested_tensor import NestedTensor
        cm_latent = {'samples': NestedTensor((cm_video, cm_audio))}
        cm_seg = mock.MagicMock()
        cm_seg.frames = 22
        cm_seg.context_frames = 0
        cm_seg.latent_size = (4, 4)
        cm_seg.carried_video = None
        cm_seg.carried_audio = None
        cm_seg.ending_video = None
        cm_seg.ending_audio = None
        cm_seg.timeline = {}
        cm_seg.protection_source = {'status': 'ready', 'mode': 'cut_memory', 'same_shot': False,
                                    'context_noise': False, 'capstone_suppressed': ''}
        cm_prep, cm_orig = protection.prepare_latent(cm_latent, cm_seg, front)
        self.assertIsNone(cm_orig)
        with mock.patch.object(protection, '_current_source'):
            cm_model, cm_receipt = protection.patch_model(
                patcher(), cm_prep, cm_seg, cm_orig, front,
                dict(method=protection.METHOD, mode='cut_memory', source_stamp=[1, 2]),
                anchor_video=anchor, anchor_offset=0, strength=0.70, mode='wavelet_ot',
            )
            run(cm_model, cm_prep)
        self.assertTrue(cm_receipt.complete)
        self.assertEqual(cm_receipt.descriptor['protection_mode'], 'wavelet_ot')

    def test_same_shot_false_cut_skips_radial_vignette_and_guards_21d_drift(self):
        # 1. Close-up cut (`same_shot=False`) with bright centered face and dark corners must NOT trigger vignette brightening.
        h, w = 48, 80
        yg = torch.linspace(-1.0, 1.0, h).view(1, 1, 1, h, 1)
        xg = torch.linspace(-1.0, 1.0, w).view(1, 1, 1, 1, w)
        r = torch.sqrt(0.5 * (xg * xg + yg * yg))
        anc_rgb = torch.full((1, 3, 5, h, w), -0.40)
        anc_lat = _latent_from_rgb_map(anc_rgb)
        stats = wavelet_ot.compute_wavelet_phase_stats(anc_lat, abs_offset=0)

        closeup_rgb = torch.where(r < 0.45, torch.full_like(anc_rgb, -0.10), torch.full_like(anc_rgb, -0.55))
        closeup_lat = _latent_from_rgb_map(closeup_rgb)
        out_cut = wavelet_ot.stabilize_wavelet_ot(closeup_lat, stats, abs_offset=0, strength=0.70, same_shot=False)
        out_same = wavelet_ot.stabilize_wavelet_ot(closeup_lat, stats, abs_offset=0, strength=0.70, same_shot=True)
        # Same-shot radial vignette lifts corners aggressively; cut mode skips vignette equalizer completely.
        outer_mask = (r.squeeze() > 0.75)
        cut_outer_y = float(_rgb_map_luma(_latent_to_rgb_map(out_cut))[:, :, outer_mask].mean().item())
        same_outer_y = float(_rgb_map_luma(_latent_to_rgb_map(out_same))[:, :, outer_mask].mean().item())
        self.assertLess(cut_outer_y, same_outer_y - 0.05)

        # 2. Genuine 21D orthogonal variance explosion & mean drift on real ViT3D VAE latents are actively bounded.
        torch.manual_seed(707)
        u_perp = wavelet_ot.H3_ORTHO_NULLSPACE_BASIS
        base_ortho = torch.randn(1, 5, 16, 16, 21) * 0.50
        anc_z = _latent_from_rgb_map(torch.zeros(1, 3, 5, 16, 16)) + torch.einsum('bthwk,ck->bcthw', base_ortho, u_perp)
        drifted_ortho = base_ortho * 1.65 + 0.40
        drifted_z = _latent_from_rgb_map(torch.zeros(1, 3, 5, 16, 16)) + torch.einsum('bthwk,ck->bcthw', drifted_ortho, u_perp)
        st = wavelet_ot.compute_wavelet_phase_stats(anc_z, abs_offset=0)
        fixed_z = wavelet_ot.stabilize_wavelet_ot(drifted_z, st, abs_offset=0, strength=0.80, same_shot=False)
        fixed_proj = torch.einsum('bcthw,ck->bkthw', fixed_z.float(), u_perp)
        drift_before = float((torch.einsum('bcthw,ck->bkthw', drifted_z.float(), u_perp).mean((2, 3, 4)) - st[1].ortho_mean.squeeze()).abs().mean().item())
        drift_after = float((fixed_proj.mean((2, 3, 4)) - st[1].ortho_mean.squeeze()).abs().mean().item())
        std_before = float(torch.einsum('bcthw,ck->bkthw', drifted_z.float(), u_perp).std((2, 3, 4), unbiased=False).mean().item())
        std_after = float(fixed_proj.std((2, 3, 4), unbiased=False).mean().item())
        self.assertLess(drift_after, 0.35 * drift_before)
        self.assertLess(std_after, 0.85 * std_before)


class WaveletOTEndingAnchorTest(unittest.TestCase):
    def test_compute_ending_head_wavelet_stats_aligns_phases_across_nonzero_offsets(self):
        # Give each token k in [0..6] a distinct RGB luma so phase-0 and phase-1 selection is unambiguous.
        tok_lumas = [-0.40, -0.25, -0.10, 0.05, 0.20, 0.35, 0.50]
        rgb = torch.zeros(1, 3, len(tok_lumas), 16, 16)
        for k, val in enumerate(tok_lumas):
            rgb[:, :, k] = val
        ending = _latent_from_rgb_map(rgb)

        for abs_offset in (0, 1, 2, 3, 4, 12, 17):
            with self.subTest(abs_offset=abs_offset):
                st = wavelet_ot.compute_ending_head_wavelet_stats(ending, abs_offset=abs_offset)
                p0_idx = next(k for k in range(wavelet_ot.CARRIED_TAIL_TOKENS) if (abs_offset + k) % 5 == 0)
                p1_idx = next(k for k in range(wavelet_ot.CARRIED_TAIL_TOKENS) if (abs_offset + k) % 5 != 0)
                self.assertAlmostEqual(float(st[0].swd.luma_p50.item()), tok_lumas[p0_idx], places=3)
                self.assertAlmostEqual(float(st[1].swd.luma_p50.item()), tok_lumas[p1_idx], places=3)

        # Short 1-token ending falls back cleanly to token 0 for both phases.
        short_st = wavelet_ot.compute_ending_head_wavelet_stats(ending[:, :, :1], abs_offset=12)
        self.assertAlmostEqual(float(short_st[0].swd.luma_p50.item()), tok_lumas[0], places=3)
        self.assertAlmostEqual(float(short_st[1].swd.luma_p50.item()), tok_lumas[0], places=3)

    def test_bridge_interpolates_ll2_rgb_and_ortho_mean_in_single_ot_pass_per_phase(self):
        h, w = 24, 32
        u_perp = wavelet_ot.H3_ORTHO_NULLSPACE_BASIS

        # Warm/dark before clip tail vs cool/bright after clip ending, with distinct 21D ortho means.
        tail_rgb = torch.zeros(1, 3, 5, h, w)
        tail_rgb[:, 0] = -0.15
        tail_rgb[:, 1] = -0.25
        tail_rgb[:, 2] = -0.35
        tail_ortho = torch.einsum('bthwk,ck->bcthw', torch.full((1, 5, h, w, 21), -0.35), u_perp)
        tail_lat = _latent_from_rgb_map(tail_rgb) + tail_ortho

        end_rgb = torch.zeros(1, 3, 5, h, w)
        end_rgb[:, 0] = 0.10
        end_rgb[:, 1] = 0.22
        end_rgb[:, 2] = 0.34
        end_ortho = torch.einsum('bthwk,ck->bcthw', torch.full((1, 5, h, w, 21), 0.35), u_perp)
        end_lat = _latent_from_rgb_map(end_rgb) + end_ortho

        root_lat = _latent_from_rgb_map(torch.full((1, 3, 5, h, w), -0.45))

        # Generated bridge (t=10) starts uniformly neutral at 0.0 in RGB and 0.0 in 21D ortho space.
        t_gen = 10
        gen_lat = _latent_from_rgb_map(torch.zeros(1, 3, t_gen, h, w))

        r_st = wavelet_ot.compute_wavelet_phase_stats(root_lat, abs_offset=0)
        t_st = wavelet_ot.compute_carried_tail_wavelet_stats(tail_lat)
        e_st = wavelet_ot.compute_ending_head_wavelet_stats(end_lat, abs_offset=12 + t_gen)

        with mock.patch.object(
            wavelet_ot, 'apply_trimmed_swd_ot_ll2', wraps=wavelet_ot.apply_trimmed_swd_ot_ll2,
        ) as swd_spy:
            out_lat = wavelet_ot.stabilize_wavelet_ot(
                gen_lat, r_st, abs_offset=12, strength=1.0,
                tail_stats=t_st, end_stats=e_st, same_shot=False,
                seam_feather=8, end_feather=8, seam_ramp=2, end_ramp=2,
            )
            # Single OT pass per active phase (phase-0 and phase-1 -> exactly 2 calls total).
            self.assertEqual(swd_spy.call_count, 2)

        out_rgb = _latent_to_rgb_map(out_lat)  # [1, 3, T, H, W]
        out_luma = _rgb_map_luma(out_rgb)      # [1, T, H, W]
        tail_luma = float(_rgb_map_luma(tail_rgb).mean().item())
        end_luma = float(_rgb_map_luma(end_rgb).mean().item())

        # Opening token tracks carried tail; final token converges to ending head (luma & R-B chroma).
        tok0_luma = float(out_luma[:, 0].mean().item())
        tok_last_luma = float(out_luma[:, -1].mean().item())
        self.assertLess(abs(tok0_luma - tail_luma), 0.03)
        self.assertLess(abs(tok_last_luma - end_luma), 0.03)

        tok0_rb = float((out_rgb[:, 0, 0] - out_rgb[:, 2, 0]).mean().item())
        tok_last_rb = float((out_rgb[:, 0, -1] - out_rgb[:, 2, -1]).mean().item())
        tail_rb = float((tail_rgb[:, 0] - tail_rgb[:, 2]).mean().item())
        end_rb = float((end_rgb[:, 0] - end_rgb[:, 2]).mean().item())
        self.assertLess(abs(tok0_rb - tail_rb), 0.04)
        self.assertLess(abs(tok_last_rb - end_rb), 0.04)

        # 21D orthogonal mean tracks tail_ortho (-0.35) at token 0 and end_ortho (+0.35) at final token.
        out_ortho = torch.einsum('bcthw,ck->bkthw', out_lat.float(), u_perp)
        tok0_ortho = float(out_ortho[:, :, 0].mean().item())
        tok_last_ortho = float(out_ortho[:, :, -1].mean().item())
        self.assertLess(abs(tok0_ortho - (-0.35)), 0.03)
        self.assertLess(abs(tok_last_ortho - 0.35), 0.03)

        # Direct per-token SWD target on LL2 preserves exact 0.0 orthogonal nullspace perturbation.
        d_gen = wavelet_ot.dwt2_haar_2level(gen_lat)
        w_tok = torch.linspace(0.0, 1.0, t_gen)
        interp_swd = wavelet_ot._interpolate_swd_targets(t_st[1].swd, e_st[1].swd, w_tok)
        ll2_out = wavelet_ot.apply_trimmed_swd_ot_ll2(d_gen.ll2, interp_swd, alpha=1.0)
        ll2_ortho_err = torch.einsum('bcthw,ck->bthwk', ll2_out - d_gen.ll2, u_perp).abs().max().item()
        self.assertLess(float(ll2_ortho_err), 1e-5)

    def test_already_aligned_bridge_preserves_spatial_ortho_std_and_per_token_means(self):
        torch.manual_seed(4242)
        h, w = 24, 32
        t_gen = 10
        u_perp = wavelet_ot.H3_ORTHO_NULLSPACE_BASIS

        # Root anchor has spatial ortho std = 0.30; bridge has realistic texture with spatial_std = 0.20 < anc_s.
        def _zero_mean_texture(t_len: int, target_std: float) -> torch.Tensor:
            raw = torch.randn(1, t_len, h, w, 21)
            raw = raw - raw.mean(dim=(2, 3), keepdim=True)
            std = raw.std(dim=(2, 3), unbiased=False, keepdim=True).clamp_min(1e-5)
            return raw * (target_std / std)

        root_ortho = _zero_mean_texture(5, 0.30)
        root_lat = _latent_from_rgb_map(torch.zeros(1, 3, 5, h, w)) + torch.einsum('bthwk,ck->bcthw', root_ortho, u_perp)

        tail_mean_val = -0.60
        end_mean_val = 0.60
        tail_ortho = _zero_mean_texture(5, 0.20) + tail_mean_val
        end_ortho = _zero_mean_texture(5, 0.20) + end_mean_val
        tail_lat = _latent_from_rgb_map(torch.full((1, 3, 5, h, w), -0.15)) + torch.einsum('bthwk,ck->bcthw', tail_ortho, u_perp)
        end_lat = _latent_from_rgb_map(torch.full((1, 3, 5, h, w), 0.15)) + torch.einsum('bthwk,ck->bcthw', end_ortho, u_perp)

        r_st = wavelet_ot.compute_wavelet_phase_stats(root_lat, abs_offset=0)
        t_st = wavelet_ot.compute_carried_tail_wavelet_stats(tail_lat)
        e_st = wavelet_ot.compute_ending_head_wavelet_stats(end_lat, abs_offset=12 + t_gen)

        # Build an already-aligned bridge along the exact cosine schedule with spatial_std = 0.20 < anc_s (0.30).
        idx = torch.arange(t_gen, dtype=torch.float32)
        alpha_bridge = 0.5 * (1.0 - torch.cos(math.pi * idx / float(t_gen - 1)))  # [T]
        bridge_rgb = (-0.15 + alpha_bridge.view(1, 1, t_gen, 1, 1) * 0.30).expand(1, 3, t_gen, h, w).clone()
        bridge_ortho_means = (tail_mean_val + alpha_bridge * (end_mean_val - tail_mean_val)).view(1, t_gen, 1, 1, 1)
        bridge_ortho = _zero_mean_texture(t_gen, 0.20) + bridge_ortho_means
        gen_lat = _latent_from_rgb_map(bridge_rgb) + torch.einsum('bthwk,ck->bcthw', bridge_ortho, u_perp)

        out_lat = wavelet_ot.stabilize_wavelet_ot(
            gen_lat, r_st, abs_offset=12, strength=1.0,
            tail_stats=t_st, end_stats=e_st, same_shot=False,
            seam_feather=8, end_feather=8, seam_ramp=2, end_ramp=2,
        )

        in_proj = torch.einsum('bcthw,ck->bkthw', gen_lat.float(), u_perp)
        out_proj = torch.einsum('bcthw,ck->bkthw', out_lat.float(), u_perp)
        in_tok_mean = in_proj.mean(dim=(3, 4))
        out_tok_mean = out_proj.mean(dim=(3, 4))
        in_tok_std = in_proj.std(dim=(3, 4), unbiased=False)
        out_tok_std = out_proj.std(dim=(3, 4), unbiased=False)

        # No 21D contrast collapse and no per-token ortho mean distortion / phase flicker.
        self.assertLess(float((out_tok_mean - in_tok_mean).abs().max().item()), 1e-4)
        self.assertLess(float((out_tok_std - in_tok_std).abs().max().item()), 1e-4)

        # Even when spatial_std exceeds anc_s (variance clamp active), per-token ortho means remain undistorted.
        over_ortho = _zero_mean_texture(t_gen, 0.55) + bridge_ortho_means
        over_lat = _latent_from_rgb_map(bridge_rgb) + torch.einsum('bthwk,ck->bcthw', over_ortho, u_perp)
        over_out = wavelet_ot.stabilize_wavelet_ot(
            over_lat, r_st, abs_offset=12, strength=1.0,
            tail_stats=t_st, end_stats=e_st, same_shot=False,
            seam_feather=8, end_feather=8, seam_ramp=2, end_ramp=2,
        )
        over_in_proj = torch.einsum('bcthw,ck->bkthw', over_lat.float(), u_perp)
        over_out_proj = torch.einsum('bcthw,ck->bkthw', over_out.float(), u_perp)
        self.assertLess(float((over_out_proj.mean(dim=(3, 4)) - over_in_proj.mean(dim=(3, 4))).abs().max().item()), 1e-4)
        self.assertLess(
            float(over_out_proj.std(dim=(3, 4), unbiased=False).mean().item()),
            float(over_in_proj.std(dim=(3, 4), unbiased=False).mean().item()),
        )

    def test_same_shot_double_pinned_long_and_short_feather_smoothly_without_step_jumps(self):
        h, w = 24, 32
        root_lat = _latent_from_rgb_map(torch.full((1, 3, 5, h, w), 0.00))
        tail_lat = _latent_from_rgb_map(torch.full((1, 3, 5, h, w), -0.20))
        end_lat = _latent_from_rgb_map(torch.full((1, 3, 5, h, w), 0.25))
        r_st = wavelet_ot.compute_wavelet_phase_stats(root_lat, abs_offset=0)
        t_st = wavelet_ot.compute_carried_tail_wavelet_stats(tail_lat)

        # 1. Long same-shot double-pinned segment (t=20 >= seam_feather(8) + end_feather(8)).
        t_long = 20
        e_st_long = wavelet_ot.compute_ending_head_wavelet_stats(end_lat, abs_offset=12 + t_long)
        gen_long = _latent_from_rgb_map(torch.full((1, 3, t_long, h, w), -0.05))
        out_long = wavelet_ot.stabilize_wavelet_ot(
            gen_long, r_st, abs_offset=12, strength=1.0,
            tail_stats=t_st, end_stats=e_st_long, same_shot=True,
            seam_feather=8, end_feather=8, seam_ramp=2, end_ramp=2,
        )
        luma_long = _rgb_map_luma(_latent_to_rgb_map(out_long)).mean(dim=(0, 2, 3))  # [20]
        self.assertLess(abs(float(luma_long[0].item()) - (-0.20)), 0.03)
        self.assertLess(abs(float(luma_long[10].item()) - 0.00), 0.03)
        self.assertLess(abs(float(luma_long[-1].item()) - 0.25), 0.03)
        max_step_long = float((luma_long[1:] - luma_long[:-1]).abs().max().item())
        self.assertLess(max_step_long, 0.12)

        # 2. Short same-shot double-pinned segment (t=10 < seam_feather(8) + end_feather(8)).
        t_short = 10
        e_st_short = wavelet_ot.compute_ending_head_wavelet_stats(end_lat, abs_offset=12 + t_short)
        gen_short = _latent_from_rgb_map(torch.full((1, 3, t_short, h, w), -0.05))
        out_short = wavelet_ot.stabilize_wavelet_ot(
            gen_short, r_st, abs_offset=12, strength=1.0,
            tail_stats=t_st, end_stats=e_st_short, same_shot=True,
            seam_feather=8, end_feather=8, seam_ramp=2, end_ramp=2,
        )
        luma_short = _rgb_map_luma(_latent_to_rgb_map(out_short)).mean(dim=(0, 2, 3))  # [10]
        self.assertLess(abs(float(luma_short[0].item()) - (-0.20)), 0.03)
        self.assertLess(abs(float(luma_short[-1].item()) - 0.25), 0.03)
        # Monotonic smooth ramp from tail (-0.20) to ending (+0.25) with no step jumps.
        diffs_short = luma_short[1:] - luma_short[:-1]
        self.assertTrue(bool((diffs_short >= -0.02).all()))
        self.assertLess(float(diffs_short.abs().max().item()), 0.12)

    def test_prefixless_ending_pinned_feathers_into_end_stats_and_preserves_single_anchor_invariance(self):
        h, w = 24, 32
        u_perp = wavelet_ot.H3_ORTHO_NULLSPACE_BASIS
        root_ortho = torch.einsum('bthwk,ck->bcthw', torch.full((1, 5, h, w, 21), -0.20), u_perp)
        end_ortho = torch.einsum('bthwk,ck->bcthw', torch.full((1, 5, h, w, 21), 0.30), u_perp)
        root_lat = _latent_from_rgb_map(torch.full((1, 3, 5, h, w), -0.15)) + root_ortho
        end_lat = _latent_from_rgb_map(torch.full((1, 3, 5, h, w), 0.25)) + end_ortho
        r_st = wavelet_ot.compute_wavelet_phase_stats(root_lat, abs_offset=0)
        t_gen = 12
        e_st = wavelet_ot.compute_ending_head_wavelet_stats(end_lat, abs_offset=t_gen)
        gen_lat = _latent_from_rgb_map(torch.zeros(1, 3, t_gen, h, w))

        out = wavelet_ot.stabilize_wavelet_ot(
            gen_lat, r_st, abs_offset=0, strength=1.0,
            tail_stats=None, end_stats=e_st, same_shot=True,
            seam_feather=0, end_feather=6, seam_ramp=0, end_ramp=2,
        )
        luma = _rgb_map_luma(_latent_to_rgb_map(out)).mean(dim=(0, 2, 3))  # [12]
        self.assertLess(abs(float(luma[0].item()) - (-0.15)), 0.03)
        self.assertLess(abs(float(luma[4].item()) - (-0.15)), 0.03)
        self.assertLess(abs(float(luma[-1].item()) - 0.25), 0.03)
        self.assertLess(float((luma[1:] - luma[:-1]).abs().max().item()), 0.14)

        out_ortho = torch.einsum('bcthw,ck->bkthw', out.float(), u_perp)
        self.assertLess(abs(float(out_ortho[:, :, 0].mean().item()) - (-0.20)), 0.03)
        self.assertLess(abs(float(out_ortho[:, :, -1].mean().item()) - 0.30), 0.03)

        # Single-anchor invariance: end_feather=0 on a non-bridge segment is bit-for-bit identical to end_stats=None.
        t_st = wavelet_ot.compute_carried_tail_wavelet_stats(root_lat)
        no_end = wavelet_ot.stabilize_wavelet_ot(
            gen_lat, r_st, abs_offset=12, strength=0.85,
            tail_stats=t_st, end_stats=None, same_shot=True,
            seam_feather=8, end_feather=0, seam_ramp=2, end_ramp=2,
        )
        zero_feather = wavelet_ot.stabilize_wavelet_ot(
            gen_lat, r_st, abs_offset=12, strength=0.85,
            tail_stats=t_st, end_stats=e_st, same_shot=True,
            seam_feather=8, end_feather=0, seam_ramp=2, end_ramp=2,
        )
        self.assertTrue(torch.equal(no_end, zero_feather))

    def test_post_cut_suffix_pinned_anchors_swd_and_ortho_to_end_stats_across_full_span(self):
        h, w = 24, 32
        u_perp = wavelet_ot.H3_ORTHO_NULLSPACE_BASIS
        root_ortho = torch.einsum('bthwk,ck->bcthw', torch.full((1, 5, h, w, 21), -0.30), u_perp)
        end_ortho = torch.einsum('bthwk,ck->bcthw', torch.full((1, 5, h, w, 21), 0.30), u_perp)
        root_lat = _latent_from_rgb_map(torch.full((1, 3, 5, h, w), -0.25)) + root_ortho
        end_lat = _latent_from_rgb_map(torch.full((1, 3, 5, h, w), 0.25)) + end_ortho
        r_st = wavelet_ot.compute_wavelet_phase_stats(root_lat, abs_offset=0)

        t_gen = 16
        e_st = wavelet_ot.compute_ending_head_wavelet_stats(end_lat, abs_offset=t_gen)
        gen_lat = _latent_from_rgb_map(torch.zeros(1, 3, t_gen, h, w))

        # Post-cut head extend (same_shot=False, tail_stats=None, end_feather=8):
        # all tokens — including early lead-in tokens at distance > 8 from suffix pin — anchor strictly to end_*.
        out_cut = wavelet_ot.stabilize_wavelet_ot(
            gen_lat, r_st, abs_offset=0, strength=1.0,
            tail_stats=None, end_stats=e_st, same_shot=False,
            seam_feather=0, end_feather=protection.SEAM_FEATHER_TOKENS, seam_ramp=0, end_ramp=2,
        )
        luma_cut = _rgb_map_luma(_latent_to_rgb_map(out_cut)).mean(dim=(0, 2, 3))  # [16]
        ortho_cut = torch.einsum('bcthw,ck->bkthw', out_cut.float(), u_perp).mean(dim=(0, 1, 3, 4))  # [16]
        for k in (0, 1, 4, 7, 11, 15):
            self.assertLess(abs(float(luma_cut[k].item()) - 0.25), 0.03)
            self.assertLess(abs(float(ortho_cut[k].item()) - 0.30), 0.03)

        # Single-token span (t_gen=1) also anchors strictly to end_* when same_shot=False.
        e_st_1 = wavelet_ot.compute_ending_head_wavelet_stats(end_lat, abs_offset=1)
        out_1 = wavelet_ot.stabilize_wavelet_ot(
            _latent_from_rgb_map(torch.zeros(1, 3, 1, h, w)), r_st, abs_offset=0, strength=1.0,
            tail_stats=None, end_stats=e_st_1, same_shot=False,
            seam_feather=0, end_feather=protection.SEAM_FEATHER_TOKENS, seam_ramp=0, end_ramp=2,
        )
        luma_1 = float(_rgb_map_luma(_latent_to_rgb_map(out_1)).mean().item())
        ortho_1 = float(torch.einsum('bcthw,ck->bkthw', out_1.float(), u_perp).mean().item())
        self.assertLess(abs(luma_1 - 0.25), 0.03)
        self.assertLess(abs(ortho_1 - 0.30), 0.03)

        # open_ramp weighting is preserved when seam_ramp > 0 (token 0 ramps in smoothly toward end_*, never root).
        out_ramp = wavelet_ot.stabilize_wavelet_ot(
            gen_lat, r_st, abs_offset=0, strength=1.0,
            tail_stats=None, end_stats=e_st, same_shot=False,
            seam_feather=0, end_feather=protection.SEAM_FEATHER_TOKENS, seam_ramp=2, end_ramp=2,
        )
        luma_ramp = _rgb_map_luma(_latent_to_rgb_map(out_ramp)).mean(dim=(0, 2, 3))
        ortho_ramp = torch.einsum('bcthw,ck->bkthw', out_ramp.float(), u_perp).mean(dim=(0, 1, 3, 4))
        self.assertGreater(float(luma_ramp[0].item()), 0.05)
        self.assertLess(float(luma_ramp[0].item()), float(luma_ramp[2].item()) - 0.05)
        self.assertGreater(float(ortho_ramp[0].item()), 0.05)
        self.assertLess(float(ortho_ramp[0].item()), float(ortho_ramp[2].item()) - 0.05)

        # Contrast with same_shot=True: early lead-in tokens outside end_feather still pull toward root.
        out_same = wavelet_ot.stabilize_wavelet_ot(
            gen_lat, r_st, abs_offset=0, strength=1.0,
            tail_stats=None, end_stats=e_st, same_shot=True,
            seam_feather=0, end_feather=protection.SEAM_FEATHER_TOKENS, seam_ramp=0, end_ramp=2,
        )
        luma_same = _rgb_map_luma(_latent_to_rgb_map(out_same)).mean(dim=(0, 2, 3))
        ortho_same = torch.einsum('bcthw,ck->bkthw', out_same.float(), u_perp).mean(dim=(0, 1, 3, 4))
        self.assertLess(abs(float(luma_same[0].item()) - (-0.25)), 0.03)
        self.assertLess(abs(float(ortho_same[0].item()) - (-0.30)), 0.03)
        self.assertLess(abs(float(luma_same[-1].item()) - 0.25), 0.03)
        self.assertLess(abs(float(ortho_same[-1].item()) - 0.30), 0.03)

    def test_patch_model_wavelet_mode_wires_end_stats_and_end_feather_only_when_ending_present(self):
        torch.manual_seed(909)
        anchor = _latent_from_rgb_map(torch.full((1, 3, 12, 4, 4), -0.10))

        # Case 1: Bridge with ending_video present -> wavelet_end_stats and end_feather are wired.
        latent_end, seg_end, front_end = carried(ending=True)
        seg_end.protection_source = {'status': 'ready', 'mode': 'continuation', 'same_shot': False,
                                     'context_noise': False, 'capstone_suppressed': 'ending'}
        prep_end, orig_end = protection.prepare_latent(latent_end, seg_end, front_end)
        seen_calls_end = []
        orig_stab = wavelet_ot.stabilize_wavelet_ot

        def _spy_end(*args, **kwargs):
            seen_calls_end.append(kwargs)
            return orig_stab(*args, **kwargs)

        with mock.patch.object(protection, '_current_source'), \
                mock.patch.object(wavelet_ot, 'stabilize_wavelet_ot', side_effect=_spy_end):
            model_end, receipt_end = protection.patch_model(
                patcher(), prep_end, seg_end, orig_end, front_end,
                dict(method=protection.METHOD, mode='continuation', source_stamp=[1, 2]),
                anchor_video=anchor, anchor_offset=0, strength=0.75, mode='wavelet_ot',
            )
            outputs_end, _ = run(model_end, prep_end, steps=3)

        self.assertTrue(receipt_end.complete)
        self.assertTrue(seen_calls_end)
        for kw in seen_calls_end:
            self.assertIsNotNone(kw['end_stats'])
            self.assertEqual(kw['end_feather'], protection.SEAM_FEATHER_TOKENS)
            self.assertFalse(kw['same_shot'])
        # Frozen prefix and ending tokens keep exact 0.0 error.
        ctx_tok = seg_end.carried_video.shape[2]
        end_tok = seg_end.ending_video.shape[2]
        v_out = outputs_end[-1]['samples'].tensors[0]
        self.assertEqual(float((v_out[:, :, :ctx_tok] - seg_end.carried_video).abs().max().item()), 0.0)
        self.assertEqual(float((v_out[:, :, -end_tok:] - seg_end.ending_video).abs().max().item()), 0.0)

        # Case 2: No ending_video -> end_stats is None and end_feather is 0.
        latent_no, seg_no, front_no = carried(ending=False)
        prep_no, orig_no = protection.prepare_latent(latent_no, seg_no, front_no)
        seen_calls_no = []

        def _spy_no(*args, **kwargs):
            seen_calls_no.append(kwargs)
            return orig_stab(*args, **kwargs)

        with mock.patch.object(protection, '_current_source'), \
                mock.patch.object(wavelet_ot, 'stabilize_wavelet_ot', side_effect=_spy_no):
            model_no, receipt_no = protection.patch_model(
                patcher(), prep_no, seg_no, orig_no, front_no,
                dict(method=protection.METHOD, mode='continuation', source_stamp=[1, 2]),
                anchor_video=anchor, anchor_offset=0, strength=0.75, mode='wavelet_ot',
            )
            run(model_no, prep_no, steps=3)

        self.assertTrue(receipt_no.complete)
        self.assertTrue(seen_calls_no)
        for kw in seen_calls_no:
            self.assertIsNone(kw['end_stats'])
            self.assertEqual(kw['end_feather'], 0)


class BatchedRankQuantileOTTest(unittest.TestCase):
    def test_same_shot_seam_feather_invokes_swd_ot_once_per_active_phase(self):
        h, w = 24, 32
        u_perp = wavelet_ot.H3_ORTHO_NULLSPACE_BASIS
        root_lat = _latent_from_rgb_map(torch.full((1, 3, 5, h, w), 0.12))
        tail_lat = _latent_from_rgb_map(torch.full((1, 3, 5, h, w), -0.14))
        gen_lat = _latent_from_rgb_map(torch.full((1, 3, 10, h, w), -0.05))
        r_st = wavelet_ot.compute_wavelet_phase_stats(root_lat, abs_offset=0)
        t_st = wavelet_ot.compute_carried_tail_wavelet_stats(tail_lat)

        with mock.patch.object(
            wavelet_ot, 'apply_trimmed_swd_ot_ll2', wraps=wavelet_ot.apply_trimmed_swd_ot_ll2,
        ) as swd_spy:
            out_lat = wavelet_ot.stabilize_wavelet_ot(
                gen_lat, r_st, abs_offset=12, strength=1.0,
                tail_stats=t_st, end_stats=None, same_shot=True,
                seam_feather=8, end_feather=0, seam_ramp=2, end_ramp=0,
            )
            self.assertEqual(swd_spy.call_count, 2)

        out_luma = _rgb_map_luma(_latent_to_rgb_map(out_lat)).mean(dim=(0, 2, 3))
        self.assertLess(abs(float(out_luma[0].item()) - (-0.14)), 0.04)
        self.assertLess(abs(float(out_luma[-1].item()) - 0.12), 0.03)
        ortho_err = torch.einsum('bcthw,ck->bthwk', out_lat - gen_lat, u_perp).abs().max().item()
        self.assertLess(float(ortho_err), 1e-5)

    def test_batched_masked_rank_quantiles_match_reference_torch_quantile_across_edge_cases(self):
        torch.manual_seed(202612)
        g_count, n_pts, s_dim = 5, 36, wavelet_ot.SWD_NUM_DIRECTIONS
        vals_2d = torch.randn(g_count, n_pts, dtype=torch.float32) * 0.25
        vals_3d = torch.randn(g_count, s_dim, n_pts, dtype=torch.float32) * 0.25
        vals_2d[2].fill_(0.125)
        vals_3d[2].fill_(-0.075)

        mask = torch.ones(g_count, n_pts, dtype=torch.bool)
        mask[1, :8] = False     # high-outlier group (28/36 inliers)
        mask[3, 3:] = False     # < 4 inliers (3/36 valid)
        mask[4, 1:] = False     # single valid element (1/36 valid)

        q_bounds = torch.tensor([wavelet_ot.SWD_QUANTILE_LOW, wavelet_ot.SWD_QUANTILE_HIGH], dtype=torch.float32)
        q_grid = wavelet_ot.SWD_QUANTILE_GRID

        got_2d = wavelet_ot._batched_masked_quantiles(vals_2d, mask, q_bounds)
        got_3d = wavelet_ot._batched_masked_quantiles(vals_3d, mask, q_grid)
        for gi in range(g_count):
            ref_2d = torch.quantile(vals_2d[gi, mask[gi]], q_bounds)
            ref_3d = torch.quantile(vals_3d[gi, :, mask[gi]], q_grid, dim=-1).T
            self.assertLess(float((got_2d[gi] - ref_2d).abs().max().item()), 1e-5)
            self.assertLess(float((got_3d[gi] - ref_3d).abs().max().item()), 1e-5)

        # End-to-end parity of apply_trimmed_swd_ot_ll2 against the reference scalar per-group quantile loop.
        def _reference_apply_swd_ot(ll2, target, *, alpha=1.0, temporal_smooth=False, pool_tokens=False):
            b, _, t, h2, w2 = ll2.shape
            hw2 = h2 * w2
            rgb_map = wavelet_ot.ll2_to_rgb(ll2)
            luma_map = wavelet_ot._rgb_luma(rgb_map)
            anc_p50 = target.luma_p50.to(device=ll2.device, dtype=torch.float32)
            anc_p85 = target.luma_p85.to(device=ll2.device, dtype=torch.float32)
            anc_cut = target.outlier_cut.to(device=ll2.device, dtype=torch.float32)
            s_hi = (1.25 * (anc_p85 - anc_p50)).clamp_min(0.06)
            rgb2opp = wavelet_ot.H3_RGB_TO_OPPONENT.to(device=ll2.device, dtype=torch.float32)
            opp2rgb = wavelet_ot.H3_OPPONENT_TO_RGB.to(device=ll2.device, dtype=torch.float32)
            theta = wavelet_ot.FIBONACCI_SPHERE_16.to(device=ll2.device, dtype=torch.float32)
            whiten_inv = wavelet_ot.FIBONACCI_WHITEN_INV_16.to(device=ll2.device, dtype=torch.float32)
            qg = wavelet_ot.SWD_QUANTILE_GRID.to(device=ll2.device, dtype=torch.float32)
            knots_y = target.knots_y.to(device=ll2.device, dtype=torch.float32)
            per_token_target = knots_y.ndim == 3
            per_token = (not pool_tokens) and (hw2 >= 16)
            x_groups = rgb_map.reshape(b * t, hw2, 3) if per_token else rgb_map.reshape(b, t * hw2, 3)
            luma_groups = luma_map.reshape(b * t, hw2) if per_token else luma_map.reshape(b, t * hw2)
            g_n = int(x_groups.shape[0])
            anc_cut_pooled = anc_cut.mean() if anc_cut.ndim > 0 else anc_cut
            s_hi_pooled = s_hi.mean() if s_hi.ndim > 0 else s_hi
            knots_list, lp10_list, lp85_list, cut_list = [], [], [], []
            for gi in range(g_n):
                xg, lg = x_groups[gi], luma_groups[gi]
                cur_p50 = torch.quantile(lg, 0.50)
                if (per_token and anc_cut.ndim > 0 and int(anc_cut.shape[0]) == t
                        and s_hi.ndim > 0 and int(s_hi.shape[0]) == t):
                    anc_cut_g, s_hi_g = anc_cut[gi % t], s_hi[gi % t]
                else:
                    anc_cut_g, s_hi_g = anc_cut_pooled, s_hi_pooled
                dyn_cut = torch.maximum(anc_cut_g, cur_p50 + 1.25 * s_hi_g)
                inlier = lg <= dyn_cut
                has_in = int(inlier.sum().item()) >= 4
                x_in = xg[inlier] if has_in else xg
                l_in = lg[inlier] if has_in else lg
                x_mid, lp10, lp85 = wavelet_ot._extract_trimmed_midtone_pool(x_in, l_in)
                proj_mid = (x_mid @ rgb2opp) @ theta.T
                knots_list.append(torch.quantile(proj_mid, qg, dim=0))
                lp10_list.append(lp10)
                lp85_list.append(lp85)
                cut_list.append(dyn_cut)
            knots_x = torch.stack(knots_list, dim=0)
            l_p10_all = torch.stack(lp10_list, dim=0)
            l_p85_all = torch.stack(lp85_list, dim=0)
            cut_all = torch.stack(cut_list, dim=0)
            if per_token and temporal_smooth and t >= 2:
                k_c = int(knots_x.shape[1])
                knots_x = wavelet_ot._smooth_temporal_series(
                    knots_x.reshape(b, t, k_c, wavelet_ot.SWD_NUM_DIRECTIONS)
                ).reshape(g_n, k_c, wavelet_ot.SWD_NUM_DIRECTIONS)
            if per_token_target:
                k_c = int(knots_x.shape[1])
                knots_y_eval = knots_y.unsqueeze(0).expand(b, t, k_c, wavelet_ot.SWD_NUM_DIRECTIONS).reshape(
                    b * t, k_c, wavelet_ot.SWD_NUM_DIRECTIONS)
                if not per_token:
                    x_groups = rgb_map.reshape(b * t, hw2, 3)
                    luma_groups = luma_map.reshape(b * t, hw2)
                    knots_x = knots_x.unsqueeze(1).expand(b, t, k_c, wavelet_ot.SWD_NUM_DIRECTIONS).reshape(
                        b * t, k_c, wavelet_ot.SWD_NUM_DIRECTIONS)
                    l_p10_all = l_p10_all.unsqueeze(1).expand(b, t).reshape(b * t)
                    l_p85_all = l_p85_all.unsqueeze(1).expand(b, t).reshape(b * t)
                    cut_all = cut_all.unsqueeze(1).expand(b, t).reshape(b * t)
            else:
                knots_y_eval = knots_y
            delta_g = wavelet_ot._eval_swd_rgb_delta(
                x_groups, luma_groups, knots_x, knots_y_eval, l_p10_all, l_p85_all, cut_all,
                rgb2opp=rgb2opp, opp2rgb=opp2rgb, theta=theta, whiten_inv=whiten_inv,
                alpha=alpha, max_rgb_step=wavelet_ot.SWD_MAX_RGB_STEP,
            )
            return ll2 + wavelet_ot.rgb_delta_to_ll2(delta_g.reshape(b, t, h2, w2, 3)).to(dtype=ll2.dtype)

        anc_rgb = torch.randn(1, 3, 4, 6, 6) * 0.20 + 0.05
        anc_ll2 = _latent_from_rgb_map(anc_rgb) * wavelet_ot.HAAR_2LEVEL_DC_GAIN
        swd_a = wavelet_ot.compute_trimmed_swd_target(anc_ll2)
        swd_b = wavelet_ot.compute_trimmed_swd_target(_latent_from_rgb_map(anc_rgb + 0.12) * wavelet_ot.HAAR_2LEVEL_DC_GAIN)
        swd_per_tok = wavelet_ot._interpolate_swd_targets(swd_a, swd_b, torch.linspace(0.0, 1.0, 4))

        # Mix normal, high-outlier, flat-luma, and bright-shifted tokens across B=2.
        cur_rgb = torch.randn(2, 3, 4, 6, 6) * 0.22 - 0.10
        cur_rgb[:, :, 1, :2, :4] = 1.60   # high-outlier highlights (> dyn_cut)
        cur_rgb[:, :, 2, :, :] = 0.05     # flat-luma token (l_hi - l_lo < 1e-5)
        cur_ll2 = _latent_from_rgb_map(cur_rgb) * wavelet_ot.HAAR_2LEVEL_DC_GAIN

        for tgt, smooth, pool in (
            (swd_a, False, False),
            (swd_a, True, False),
            (swd_per_tok, True, False),
            (swd_per_tok, False, True),
        ):
            with self.subTest(per_token_target=(tgt.knots_y.ndim == 3), smooth=smooth, pool=pool):
                got = wavelet_ot.apply_trimmed_swd_ot_ll2(
                    cur_ll2, tgt, alpha=0.85, temporal_smooth=smooth, pool_tokens=pool)
                ref = _reference_apply_swd_ot(
                    cur_ll2, tgt, alpha=0.85, temporal_smooth=smooth, pool_tokens=pool)
                self.assertLess(float((got - ref).abs().max().item()), 1e-5)

        # Tiny grid (< 4 inliers: N=3) and small midtone pool (mid_mask.sum() < 4: 2 of 5 points in [p10, p85]).
        tiny_ll2 = _latent_from_rgb_map(torch.randn(1, 3, 1, 1, 3) * 0.2) * wavelet_ot.HAAR_2LEVEL_DC_GAIN
        got_tiny = wavelet_ot.apply_trimmed_swd_ot_ll2(tiny_ll2, swd_a, alpha=0.90)
        ref_tiny = _reference_apply_swd_ot(tiny_ll2, swd_a, alpha=0.90)
        self.assertLess(float((got_tiny - ref_tiny).abs().max().item()), 1e-5)

        small_mid_rgb = torch.tensor([-2.0, 0.0, 0.0, 2.0, 2.0]).view(1, 1, 1, 1, 5).expand(1, 3, 1, 1, 5).clone()
        small_mid_ll2 = _latent_from_rgb_map(small_mid_rgb) * wavelet_ot.HAAR_2LEVEL_DC_GAIN
        got_sm = wavelet_ot.apply_trimmed_swd_ot_ll2(small_mid_ll2, swd_a, alpha=0.90, pool_tokens=True)
        ref_sm = _reference_apply_swd_ot(small_mid_ll2, swd_a, alpha=0.90, pool_tokens=True)
        self.assertLess(float((got_sm - ref_sm).abs().max().item()), 1e-5)

    def test_apply_trimmed_swd_ot_ll2_has_zero_tensor_item_syncs(self):
        torch.manual_seed(303)
        anc_ll2 = _latent_from_rgb_map(torch.randn(1, 3, 4, 6, 6) * 0.2) * wavelet_ot.HAAR_2LEVEL_DC_GAIN
        swd_a = wavelet_ot.compute_trimmed_swd_target(anc_ll2)
        swd_b = wavelet_ot.compute_trimmed_swd_target(anc_ll2 + 0.1)
        swd_per_tok = wavelet_ot._interpolate_swd_targets(swd_a, swd_b, torch.linspace(0.0, 1.0, 4))

        cur_rgb = torch.randn(2, 3, 4, 6, 6) * 0.25 - 0.08
        cur_rgb[:, :, 1, :2, :4] = 1.50
        cur_rgb[:, :, 2, :, :] = 0.05
        cur_ll2 = _latent_from_rgb_map(cur_rgb) * wavelet_ot.HAAR_2LEVEL_DC_GAIN
        tiny_ll2 = _latent_from_rgb_map(torch.randn(1, 3, 1, 1, 3) * 0.2) * wavelet_ot.HAAR_2LEVEL_DC_GAIN

        def _forbid_item(self_tensor):
            raise AssertionError('Unexpected Tensor.item() host sync inside apply_trimmed_swd_ot_ll2')

        with mock.patch.object(torch.Tensor, 'item', _forbid_item):
            wavelet_ot.apply_trimmed_swd_ot_ll2(cur_ll2, swd_a, alpha=0.85, temporal_smooth=False)
            wavelet_ot.apply_trimmed_swd_ot_ll2(cur_ll2, swd_a, alpha=0.85, temporal_smooth=True)
            wavelet_ot.apply_trimmed_swd_ot_ll2(cur_ll2, swd_per_tok, alpha=0.85, temporal_smooth=True)
            wavelet_ot.apply_trimmed_swd_ot_ll2(cur_ll2, swd_per_tok, alpha=0.85, pool_tokens=True)
            wavelet_ot.apply_trimmed_swd_ot_ll2(tiny_ll2, swd_a, alpha=0.85)


if __name__ == '__main__':
    unittest.main()
