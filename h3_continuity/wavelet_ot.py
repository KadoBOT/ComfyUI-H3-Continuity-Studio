"""2-Level 2D Orthonormal Haar Wavelet Sub-Band Sliced-Wasserstein OT & Vignette Stabilizer.

Eliminates 20-50+ clip midtone dimming, 128-256px warm blotch drift, diagonal checkerboard crackle,
and radial corner vignetting in `H3C_ContinuityProtection(mode="wavelet_ot")` while strictly leaving
the 21-dimensional orthogonal geometry/motion nullspace (`ker(A^T)`) untouched on coarse color/vignette
transport and preserving frozen carried prefix tokens (`carryErr == 0.0`).
"""

from __future__ import annotations

import math
from typing import NamedTuple

import torch
import torch.nn.functional as F

PHOTO_RIDGE_LAMBDA = 0.015
CARRIED_TAIL_TOKENS = 5

# Exact 24ch -> 3D linear RGB projection matching comfy/latent_formats.py MiniMaxH3Video ([-1, +1] range).
H3_LATENT_RGB_FACTORS = torch.tensor([
    [-0.018555,  0.024344, -0.017536],
    [ 0.150164,  0.137244,  0.129221],
    [ 0.027367, -0.050369, -0.208606],
    [-0.000793, -0.164622, -0.323161],
    [-0.048556,  0.013970, -0.074286],
    [ 0.011740,  0.014172, -0.006906],
    [ 0.061517,  0.061212,  0.110025],
    [ 0.035321,  0.086879,  0.110059],
    [-0.017426,  0.002997,  0.035356],
    [ 0.531539,  0.548819,  0.624404],
    [-0.024968, -0.040234, -0.034302],
    [-0.032549, -0.029096, -0.017221],
    [ 0.022609,  0.020286,  0.050661],
    [-0.084001, -0.038131, -0.020805],
    [-0.018830,  0.010412,  0.061120],
    [ 0.020777,  0.011196, -0.030994],
    [-0.008390, -0.012201, -0.025687],
    [-0.013281, -0.002924,  0.006331],
    [ 0.000260,  0.001833, -0.011038],
    [ 0.105471,  0.100482,  0.132106],
    [ 0.016529,  0.015213,  0.009999],
    [-0.014015, -0.017438, -0.019134],
    [-0.033787, -0.009984, -0.019725],
    [ 0.004224,  0.017284,  0.027196],
], dtype=torch.float32)  # [24, 3]
H3_LATENT_RGB_BIAS = torch.tensor([0.057426, -0.022078, -0.071449], dtype=torch.float32)  # [3]
H3_RGB_RIDGE_PINV = torch.linalg.solve(
    H3_LATENT_RGB_FACTORS.T @ H3_LATENT_RGB_FACTORS + PHOTO_RIDGE_LAMBDA * torch.eye(3, dtype=torch.float32),
    H3_LATENT_RGB_FACTORS.T,
)  # [3, 24]
H3_RGB_LUMA_WEIGHTS = torch.tensor([0.299, 0.587, 0.114], dtype=torch.float32)
_U_RGB_FULL, _, _ = torch.linalg.svd(H3_LATENT_RGB_FACTORS, full_matrices=True)
H3_ORTHO_NULLSPACE_BASIS = _U_RGB_FULL[:, 3:].contiguous()  # [24, 21] orthonormal basis for ker(A^T)
ORTHO_ROOT_PULL_MAX_STD = 0.25
ORTHO_PHASE1_STD_HEADROOM = 1.15

# Exact invertible linear Opponent color basis [R, G, B] -> [Y, C1=(R-B)/2, C2=(2G-R-B)/4] (det == 0.25).
# Decouples exposure/shading gradients (Y) from chrominance (C1, C2) so localized 128-256px warm/green
# blotches on shaded walls are never masked by room luminance ramps during 1D Sliced-Wasserstein projections.
_OPP_FWD_F64 = torch.tensor([
    [0.299,  0.500, -0.250],
    [0.587,  0.000,  0.500],
    [0.114, -0.500, -0.250],
], dtype=torch.float64)  # x_opp = x_rgb @ H3_RGB_TO_OPPONENT
_OPP_INV_F64 = torch.linalg.inv(_OPP_FWD_F64)
H3_RGB_TO_OPPONENT = _OPP_FWD_F64.to(dtype=torch.float32)
H3_OPPONENT_TO_RGB = _OPP_INV_F64.to(dtype=torch.float32)

# Orthonormal 2-level 2D Haar DC gain: (1/2 + 1/2 + 1/2 + 1/2)^2 = 4.0.
HAAR_2LEVEL_DC_GAIN = 4.0

# Trimmed-midtone 1D Sliced-Wasserstein Optimal Transport constants.
SWD_NUM_DIRECTIONS = 16
SWD_QUANTILE_LOW = 0.10
SWD_QUANTILE_HIGH = 0.85
SWD_POOL_GRID_KNOTS = 49
SWD_LINEAR_KNEE = 0.28
SWD_MAX_RGB_STEP = 0.42
SWD_QUANTILE_GRID = torch.linspace(0.01, 0.99, SWD_POOL_GRID_KNOTS, dtype=torch.float32)

# Radial corner vignette equalizer constants on LL2.
VIGNETTE_INNER_RADIUS = 0.45
VIGNETTE_OUTER_RADIUS = 0.75
VIGNETTE_DEADBAND = 0.005
VIGNETTE_MAX_DY = 0.30

# Anisotropic wavelet detail soft-knee overshoot damping constants.
HH1_OVERSHOOT_RATIO = 1.03
HH1_KNEE_HEADROOM = 0.03
LH1_HL1_OVERSHOOT_RATIO = 1.12
LH1_HL1_KNEE_HEADROOM = 0.12
HH2_OVERSHOOT_RATIO = 1.05
HH2_KNEE_HEADROOM = 0.05
LH2_HL2_OVERSHOOT_RATIO = 1.10
LH2_HL2_KNEE_HEADROOM = 0.10
WAVELET_SEAM_FEATHER_MAX = 5


def _build_fibonacci_sphere(n: int = SWD_NUM_DIRECTIONS) -> tuple[torch.Tensor, torch.Tensor]:
    """Deterministic S=16 unit directions in Opponent `[Y, C1, C2]` space + exact 3x3 whitening inverse.

    Combines 1 pure luminance axis `[1, 0, 0]`, 8 exposure-invariant chrominance axes `[0, cos, sin]`,
    and 7 3D Fibonacci-sphere oblique axes (`theta_Y >= 0`) so midtone `p50` exposure, shading-independent
    `128-256px` chroma blotches, and joint luma-chroma split-toning all align in one vectorized pass.
    """
    if n != 16:
        golden_angle = math.pi * (3.0 - math.sqrt(5.0))
        dirs = []
        for s in range(n):
            y_c = 1.0 - (2.0 * s + 1.0) / float(n)
            r = math.sqrt(max(0.0, 1.0 - y_c * y_c))
            phi = s * golden_angle
            vec = torch.tensor([abs(y_c), r * math.cos(phi), r * math.sin(phi)], dtype=torch.float64)
            dirs.append(vec / vec.norm().clamp_min(1e-12))
        theta = torch.stack(dirs, dim=0)
    else:
        dirs = [torch.tensor([1.0, 0.0, 0.0], dtype=torch.float64)]
        for j in range(8):
            psi = (math.pi * j) / 8.0
            dirs.append(torch.tensor([0.0, math.cos(psi), math.sin(psi)], dtype=torch.float64))
        golden_angle = math.pi * (3.0 - math.sqrt(5.0))
        for k in range(7):
            # Sample upper positive-Y hemisphere (theta_Y in (0.20, 0.92)) via Fibonacci spiral.
            y_c = 0.22 + 0.70 * ((k + 0.5) / 7.0)
            r = math.sqrt(max(0.0, 1.0 - y_c * y_c))
            phi = (k + 1) * golden_angle
            vec = torch.tensor([y_c, r * math.cos(phi), r * math.sin(phi)], dtype=torch.float64)
            dirs.append(vec / vec.norm().clamp_min(1e-12))
        theta = torch.stack(dirs, dim=0)  # [16, 3]
    cov = (theta.T @ theta) / float(n)
    whiten_inv = torch.linalg.inv(cov)
    return theta.to(dtype=torch.float32), whiten_inv.to(dtype=torch.float32)


FIBONACCI_SPHERE_16, FIBONACCI_WHITEN_INV_16 = _build_fibonacci_sphere(SWD_NUM_DIRECTIONS)


class Haar2LevelDecomposition(NamedTuple):
    ll2: torch.Tensor
    lh2: torch.Tensor
    hl2: torch.Tensor
    hh2: torch.Tensor
    lh1: torch.Tensor
    hl1: torch.Tensor
    hh1: torch.Tensor
    shape_l0: tuple[int, int]
    shape_l1: tuple[int, int]
    orig_dtype: torch.dtype


class TrimmedSWDTarget(NamedTuple):
    knots_y: torch.Tensor
    luma_p10: torch.Tensor
    luma_p50: torch.Tensor
    luma_p85: torch.Tensor
    luma_p88: torch.Tensor
    luma_p95: torch.Tensor
    outlier_cut: torch.Tensor


class VignetteAnchorStats(NamedTuple):
    outer_inner_ratio: torch.Tensor
    quad_ratios: torch.Tensor


class WaveletPhaseStats(NamedTuple):
    swd: TrimmedSWDTarget | None
    vignette: VignetteAnchorStats | None
    hh1_rms: torch.Tensor
    lh1_rms: torch.Tensor
    hl1_rms: torch.Tensor
    hh2_rms: torch.Tensor
    lh2_rms: torch.Tensor
    hl2_rms: torch.Tensor
    ortho_mean: torch.Tensor | None = None
    ortho_std: torch.Tensor | None = None


def _pad2d_even_reflect(x: torch.Tensor) -> tuple[torch.Tensor, tuple[int, int]]:
    """Reflect-pad trailing (H, W) by at most 1 pixel to make both dimensions even (`replicate` only if dim==1)."""
    h, w = int(x.shape[-2]), int(x.shape[-1])
    if h <= 0 or w <= 0:
        raise ValueError(f'Haar DWT requires positive spatial dimensions, got {(h, w)}.')
    pad_h = h & 1
    pad_w = w & 1
    if pad_h == 0 and pad_w == 0:
        return x, (h, w)
    lead = x.shape[:-2]
    if x.numel() == 0:
        return x.new_zeros(*lead, h + pad_h, w + pad_w), (h, w)
    flat = x.reshape(-1, 1, h, w)
    if pad_h:
        flat = F.pad(flat, (0, 0, 0, 1), mode='reflect' if h > 1 else 'replicate')
    if pad_w:
        flat = F.pad(flat, (0, 1, 0, 0), mode='reflect' if w > 1 else 'replicate')
    return flat.reshape(*lead, h + pad_h, w + pad_w), (h, w)


def dwt2_haar_1level(z: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, tuple[int, int]]:
    """1-level 2D orthonormal Haar DWT on trailing (H, W) dimensions with reflect padding for odd sizes."""
    padded, orig_hw = _pad2d_even_reflect(z)
    a = padded[..., 0::2, 0::2]
    b = padded[..., 0::2, 1::2]
    c = padded[..., 1::2, 0::2]
    d = padded[..., 1::2, 1::2]
    ab_sum = a + b
    cd_sum = c + d
    ab_dif = a - b
    cd_dif = c - d
    ll = 0.5 * (ab_sum + cd_sum)
    lh = 0.5 * (ab_dif + cd_dif)
    hl = 0.5 * (ab_sum - cd_sum)
    hh = 0.5 * (ab_dif - cd_dif)
    return ll, lh, hl, hh, orig_hw


def idwt2_haar_1level(
    ll: torch.Tensor,
    lh: torch.Tensor,
    hl: torch.Tensor,
    hh: torch.Tensor,
    target_hw: tuple[int, int],
) -> torch.Tensor:
    """Exact inverse of `dwt2_haar_1level` with exact crop to `target_hw`."""
    target_h, target_w = int(target_hw[0]), int(target_hw[1])
    h_sub, w_sub = int(ll.shape[-2]), int(ll.shape[-1])
    lead = ll.shape[:-2]
    s_even = ll + hl
    s_odd = ll - hl
    d_even = lh + hh
    d_odd = lh - hh
    out = ll.new_empty(*lead, h_sub * 2, w_sub * 2)
    out[..., 0::2, 0::2] = 0.5 * (s_even + d_even)
    out[..., 0::2, 1::2] = 0.5 * (s_even - d_even)
    out[..., 1::2, 0::2] = 0.5 * (s_odd + d_odd)
    out[..., 1::2, 1::2] = 0.5 * (s_odd - d_odd)
    return out[..., :target_h, :target_w]


def dwt2_haar_2level(z: torch.Tensor) -> Haar2LevelDecomposition:
    """2-level 2D orthonormal Haar wavelet decomposition supporting arbitrary even/odd spatial dimensions."""
    if not torch.is_tensor(z) or z.ndim < 3 or not z.is_floating_point():
        raise ValueError('dwt2_haar_2level expects a floating-point tensor with ndim >= 3.')
    orig_dtype = z.dtype
    work_dtype = torch.float64 if orig_dtype == torch.float64 else torch.float32
    work = z.to(dtype=work_dtype)
    ll1, lh1, hl1, hh1, shape_l0 = dwt2_haar_1level(work)
    ll2, lh2, hl2, hh2, shape_l1 = dwt2_haar_1level(ll1)
    return Haar2LevelDecomposition(
        ll2=ll2, lh2=lh2, hl2=hl2, hh2=hh2,
        lh1=lh1, hl1=hl1, hh1=hh1,
        shape_l0=shape_l0, shape_l1=shape_l1, orig_dtype=orig_dtype,
    )


def idwt2_haar_2level(decomp: Haar2LevelDecomposition, *, out_dtype: torch.dtype | None = None) -> torch.Tensor:
    """Exact 2-level 2D orthonormal Haar inverse reconstruction (`IDWT(DWT(Z)) == Z` to machine precision)."""
    if not isinstance(decomp, Haar2LevelDecomposition):
        decomp = Haar2LevelDecomposition(*decomp)
    ll1 = idwt2_haar_1level(decomp.ll2, decomp.lh2, decomp.hl2, decomp.hh2, decomp.shape_l1)
    rec = idwt2_haar_1level(ll1, decomp.lh1, decomp.hl1, decomp.hh1, decomp.shape_l0)
    final_dtype = decomp.orig_dtype if out_dtype is None else out_dtype
    return rec.to(dtype=final_dtype)


def ll2_to_rgb(ll2: torch.Tensor) -> torch.Tensor:
    """Project 24-ch orthonormal `LL2` `[B, 24, T, H2, W2]` into physical `[-1, +1]` 3D linear RGB `[B, T, H2, W2, 3]`."""
    a = H3_LATENT_RGB_FACTORS.to(device=ll2.device, dtype=torch.float32)
    bias = H3_LATENT_RGB_BIAS.to(device=ll2.device, dtype=torch.float32)
    mean_patch = ll2.float() * (1.0 / HAAR_2LEVEL_DC_GAIN)
    return torch.einsum('bcthw,cd->bthwd', mean_patch, a) + bias.view(1, 1, 1, 1, 3)


def rgb_delta_to_ll2(delta_rgb: torch.Tensor) -> torch.Tensor:
    """Lift physical 3D linear RGB delta `[B, T, H2, W2, 3]` back to 24-ch `LL2` strictly via `H3_RGB_RIDGE_PINV`.

    Because `H3_RGB_RIDGE_PINV` spans `rowspace(A^T) = colspace(A)`, the 21-dimensional orthogonal
    geometry/motion nullspace `ker(A^T)` receives identically zero perturbation.
    """
    pinv = H3_RGB_RIDGE_PINV.to(device=delta_rgb.device, dtype=torch.float32)
    return HAAR_2LEVEL_DC_GAIN * torch.einsum('bthwd,dc->bcthw', delta_rgb.float(), pinv)


def _soft_clamp_delta(delta: torch.Tensor, cap: float = SWD_MAX_RGB_STEP, *, knee: float = SWD_LINEAR_KNEE) -> torch.Tensor:
    """C1 soft-knee bound: exact linear identity inside `|delta| <= knee`, smooth `tanh` asymptote to `cap`."""
    c = max(1e-5, float(cap))
    k = min(max(0.0, float(knee)), c * 0.90)
    head = max(1e-5, c - k)
    mag = delta.abs()
    excess = (mag - k).clamp_min(0.0)
    bounded = torch.minimum(mag, torch.full_like(mag, k)) + head * torch.tanh(excess / head)
    return torch.sign(delta) * bounded


def _rgb_luma(rgb: torch.Tensor) -> torch.Tensor:
    w = H3_RGB_LUMA_WEIGHTS.to(device=rgb.device, dtype=rgb.dtype)
    return (rgb * w).sum(dim=-1)


def _compute_highlight_outlier_cut(luma_p50: torch.Tensor, luma_p85: torch.Tensor, luma_p88: torch.Tensor) -> torch.Tensor:
    s_hi = (1.25 * (luma_p85 - luma_p50)).clamp_min(0.06)
    return torch.maximum(luma_p88 + 0.35 * s_hi, luma_p50 + 1.25 * s_hi)


def _extract_trimmed_midtone_pool(rgb: torch.Tensor, luma: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    """Select the `[p10..p85]` luminance-trimmed midtone interior pool (falling back to all `rgb` on flat frames)."""
    q_bounds = torch.tensor([SWD_QUANTILE_LOW, SWD_QUANTILE_HIGH], device=rgb.device, dtype=torch.float32)
    l_lo, l_hi = torch.quantile(luma, q_bounds).unbind(0)
    if float((l_hi - l_lo).item()) < 1e-5:
        return rgb, l_lo, l_hi
    mid_mask = (luma >= l_lo) & (luma <= l_hi)
    if int(mid_mask.sum().item()) < 4:
        return rgb, l_lo, l_hi
    return rgb[mid_mask], l_lo, l_hi


def compute_trimmed_swd_target(ll2: torch.Tensor) -> TrimmedSWDTarget | None:
    """Precompute trimmed `[p10..p85]` midtone 1D Sliced-Wasserstein quantile knots across S=16 Fibonacci directions."""
    if ll2 is None or ll2.ndim != 5 or int(ll2.shape[1]) != 24 or ll2.numel() == 0:
        return None
    rgb = ll2_to_rgb(ll2).reshape(-1, 3)  # [M, 3]
    luma = _rgb_luma(rgb)
    q_luma = torch.tensor([0.10, 0.50, 0.85, 0.88, 0.95], device=ll2.device, dtype=torch.float32)
    lp10, lp50, lp85, lp88, lp95 = torch.quantile(luma, q_luma).unbind(0)
    outlier_cut = _compute_highlight_outlier_cut(lp50, lp85, lp88)

    inlier = luma <= outlier_cut
    has_inliers = int(inlier.sum().item()) >= 4
    rgb_in = rgb[inlier] if has_inliers else rgb
    luma_in = luma[inlier] if has_inliers else luma
    rgb_mid, _, _ = _extract_trimmed_midtone_pool(rgb_in, luma_in)

    rgb2opp = H3_RGB_TO_OPPONENT.to(device=ll2.device, dtype=torch.float32)
    theta = FIBONACCI_SPHERE_16.to(device=ll2.device, dtype=torch.float32)
    q_grid = SWD_QUANTILE_GRID.to(device=ll2.device, dtype=torch.float32)
    proj_y = (rgb_mid @ rgb2opp) @ theta.T  # [M_mid, 16]
    knots_y = torch.quantile(proj_y, q_grid, dim=0)  # [K, 16]
    return TrimmedSWDTarget(
        knots_y=knots_y,
        luma_p10=lp10,
        luma_p50=lp50,
        luma_p85=lp85,
        luma_p88=lp88,
        luma_p95=lp95,
        outlier_cut=outlier_cut,
    )


def _smooth_temporal_series(series: torch.Tensor) -> torch.Tensor:
    """3-tap `[0.25, 0.50, 0.25]` replicate-padded temporal smoothing along `dim=1` (`[B, T, ...]`)."""
    t = int(series.shape[1])
    if t <= 1:
        return series
    b = int(series.shape[0])
    rest = series.shape[2:]
    flat = series.reshape(b, t, -1).permute(0, 2, 1)  # [B, D, T]
    padded = F.pad(flat, (1, 1), mode='replicate')
    smoothed = 0.25 * padded[:, :, :-2] + 0.50 * padded[:, :, 1:-1] + 0.25 * padded[:, :, 2:]
    return smoothed.permute(0, 2, 1).reshape(b, t, *rest)


def _interpolate_swd_targets(
    swd_a: TrimmedSWDTarget,
    swd_b: TrimmedSWDTarget,
    weight: torch.Tensor,
) -> TrimmedSWDTarget:
    """Per-token 1D Wasserstein barycenter `(1 - w) * swd_a + w * swd_b` for `weight` `[T_sub]` in `[0, 1]`."""
    w = weight.to(device=swd_a.knots_y.device, dtype=torch.float32).reshape(-1)
    w3 = w.view(-1, 1, 1)
    ka = swd_a.knots_y.to(device=w.device, dtype=torch.float32)
    ka = ka.unsqueeze(0) if ka.ndim == 2 else ka
    kb = swd_b.knots_y.to(device=w.device, dtype=torch.float32)
    kb = kb.unsqueeze(0) if kb.ndim == 2 else kb
    knots_y = ka + w3 * (kb - ka)

    def _lerp_bound(a: torch.Tensor, b: torch.Tensor) -> torch.Tensor:
        av = a.to(device=w.device, dtype=torch.float32)
        av = av.reshape(-1) if av.ndim > 0 else av.view(1)
        bv = b.to(device=w.device, dtype=torch.float32)
        bv = bv.reshape(-1) if bv.ndim > 0 else bv.view(1)
        return av + w * (bv - av)

    lp10 = _lerp_bound(swd_a.luma_p10, swd_b.luma_p10)
    lp50 = _lerp_bound(swd_a.luma_p50, swd_b.luma_p50)
    lp85 = _lerp_bound(swd_a.luma_p85, swd_b.luma_p85)
    lp88 = _lerp_bound(swd_a.luma_p88, swd_b.luma_p88)
    lp95 = _lerp_bound(swd_a.luma_p95, swd_b.luma_p95)
    outlier_cut = _compute_highlight_outlier_cut(lp50, lp85, lp88)
    return TrimmedSWDTarget(
        knots_y=knots_y,
        luma_p10=lp10,
        luma_p50=lp50,
        luma_p85=lp85,
        luma_p88=lp88,
        luma_p95=lp95,
        outlier_cut=outlier_cut,
    )


def _batched_masked_quantiles(values: torch.Tensor, mask: torch.Tensor, q: torch.Tensor) -> torch.Tensor:
    """Exact linear-interpolated masked quantiles across `G` groups without host syncs.

    Supports 2D `values` `[G, N]` -> `[G, Q]` and 3D `values` `[G, S, N]` -> `[G, S, Q]` with boolean `mask` `[G, N]`
    (every group must contain at least one valid entry).
    """
    q_f = q.to(device=values.device, dtype=torch.float32).reshape(-1)
    count = mask.sum(dim=1).clamp_min(1)  # [G]
    max_int = (count - 1).unsqueeze(1)  # [G, 1]
    pos = max_int.to(dtype=torch.float32) * q_f.unsqueeze(0)  # [G, Q]
    lo = torch.minimum(pos.floor().long(), max_int)
    hi = torch.minimum(pos.ceil().long(), max_int)
    frac = pos - lo.to(dtype=pos.dtype)

    if values.ndim == 2:
        sorted_vals = torch.sort(values.masked_fill(~mask, float('inf')), dim=-1).values
        v_lo = sorted_vals.gather(1, lo)
        v_hi = sorted_vals.gather(1, hi)
        return v_lo + frac * (v_hi - v_lo)

    s_dim = int(values.shape[1])
    sorted_vals = torch.sort(values.masked_fill(~mask.unsqueeze(1), float('inf')), dim=-1).values
    lo_3 = lo.unsqueeze(1).expand(-1, s_dim, -1)
    hi_3 = hi.unsqueeze(1).expand(-1, s_dim, -1)
    v_lo = sorted_vals.gather(2, lo_3)
    v_hi = sorted_vals.gather(2, hi_3)
    return v_lo + frac.unsqueeze(1) * (v_hi - v_lo)


def _eval_swd_rgb_delta(
    x_pts: torch.Tensor,
    luma_pts: torch.Tensor,
    knots_x: torch.Tensor,
    knots_y: torch.Tensor,
    l_p10: torch.Tensor,
    l_p85: torch.Tensor,
    dyn_cut: torch.Tensor,
    *,
    rgb2opp: torch.Tensor,
    opp2rgb: torch.Tensor,
    theta: torch.Tensor,
    whiten_inv: torch.Tensor,
    alpha: float,
    max_rgb_step: float,
    proj_all: torch.Tensor | None = None,
) -> torch.Tensor:
    """Vectorized 16-slice Opponent quantile interpolation for `G` groups (`x_pts` `[G, N, 3]`)."""
    g, n_pts, _ = x_pts.shape
    k_count = int(knots_x.shape[1])
    knots_y_g = knots_y.unsqueeze(0) if knots_y.ndim == 2 else knots_y
    d_knots = knots_y_g - knots_x  # [G, K, 16]

    if proj_all is None:
        proj_all = torch.matmul(torch.matmul(x_pts, rgb2opp), theta.T)  # [G, N, 16]
    xk = knots_x.permute(0, 2, 1).reshape(g * SWD_NUM_DIRECTIONS, k_count).contiguous()
    dk = d_knots.permute(0, 2, 1).reshape(g * SWD_NUM_DIRECTIONS, k_count).contiguous()
    u = proj_all.permute(0, 2, 1).reshape(g * SWD_NUM_DIRECTIONS, n_pts).contiguous()

    seg_idx = torch.searchsorted(xk, u).clamp(1, k_count - 1)
    x0 = xk.gather(1, seg_idx - 1)
    x1 = xk.gather(1, seg_idx)
    d0 = dk.gather(1, seg_idx - 1)
    d1 = dk.gather(1, seg_idx)
    t_seg = ((u - x0) / (x1 - x0).clamp_min(1e-6)).clamp(0.0, 1.0)
    d_1d = (d0 + t_seg * (d1 - d0)).reshape(g, SWD_NUM_DIRECTIONS, n_pts).permute(0, 2, 1)  # [G, N, 16]

    delta_opp = torch.matmul(torch.matmul(d_1d, theta) / float(SWD_NUM_DIRECTIONS), whiten_inv)
    delta_raw = torch.matmul(delta_opp, opp2rgb)  # [G, N, 3]

    l_p10_g = l_p10.view(g, 1)
    l_p85_g = l_p85.view(g, 1)
    cut_g = dyn_cut.view(g, 1)
    l_span = (l_p85_g - l_p10_g).clamp_min(0.08)
    hi_end = torch.minimum(cut_g, l_p85_g + 0.35 * l_span)
    hi_width = (hi_end - l_p85_g).clamp_min(1e-4)
    over_l = ((luma_pts - l_p85_g) / hi_width).clamp(0.0, 1.0)
    w_luma_hi = 0.5 * (1.0 + torch.cos(math.pi * over_l))
    under_l = ((l_p10_g - luma_pts) / (0.45 * l_span)).clamp(0.0, 1.0)
    w_luma_lo = 0.20 + 0.80 * (0.5 * (1.0 + torch.cos(math.pi * under_l)))
    w_luma = (w_luma_hi * w_luma_lo).unsqueeze(-1)  # [G, N, 1]
    return _soft_clamp_delta(delta_raw, max_rgb_step) * (w_luma * float(alpha))


def apply_trimmed_swd_ot_ll2(
    ll2: torch.Tensor,
    target: TrimmedSWDTarget | None,
    *,
    alpha: float = 1.0,
    token_ramp: torch.Tensor | None = None,
    max_rgb_step: float = SWD_MAX_RGB_STEP,
    temporal_smooth: bool = False,
    pool_tokens: bool = False,
) -> torch.Tensor:
    """Align `LL2` 3D linear RGB distribution via 16-direction Trimmed-Midtone `[p10..p85]` Sliced-Wasserstein OT.

    Evaluates empirical quantiles independently per `(batch, token)` whenever `H2 * W2 >= 16` and `not pool_tokens`
    (with optional 3-tap temporal smoothing across Phase-1 tokens so intra-clip camera pans preserve opening seam
    continuity without cross-batch or cross-time contamination), falling back to per-batch pooling on cuts
    (`pool_tokens=True`) or tiny `< 4x4` `LL2` test grids.
    """
    if (target is None or alpha <= 1e-6 or ll2.ndim != 5
            or int(ll2.shape[1]) != 24 or ll2.numel() == 0):
        return ll2
    b, _, t, h2, w2 = ll2.shape
    hw2 = h2 * w2
    rgb_map = ll2_to_rgb(ll2)  # [B, T, H2, W2, 3]
    luma_map = _rgb_luma(rgb_map)  # [B, T, H2, W2]

    anc_p50 = target.luma_p50.to(device=ll2.device, dtype=torch.float32)
    anc_p85 = target.luma_p85.to(device=ll2.device, dtype=torch.float32)
    anc_cut = target.outlier_cut.to(device=ll2.device, dtype=torch.float32)
    s_hi = (1.25 * (anc_p85 - anc_p50)).clamp_min(0.06)

    rgb2opp = H3_RGB_TO_OPPONENT.to(device=ll2.device, dtype=torch.float32)
    opp2rgb = H3_OPPONENT_TO_RGB.to(device=ll2.device, dtype=torch.float32)
    theta = FIBONACCI_SPHERE_16.to(device=ll2.device, dtype=torch.float32)
    whiten_inv = FIBONACCI_WHITEN_INV_16.to(device=ll2.device, dtype=torch.float32)
    q_grid = SWD_QUANTILE_GRID.to(device=ll2.device, dtype=torch.float32)
    knots_y = target.knots_y.to(device=ll2.device, dtype=torch.float32)

    per_token_target = knots_y.ndim == 3
    per_token = (not pool_tokens) and (hw2 >= 16)
    if per_token:
        x_groups = rgb_map.reshape(b * t, hw2, 3)
        luma_groups = luma_map.reshape(b * t, hw2)
    else:
        x_groups = rgb_map.reshape(b, t * hw2, 3)
        luma_groups = luma_map.reshape(b, t * hw2)

    g_count = int(x_groups.shape[0])
    cur_p50 = torch.quantile(luma_groups, 0.50, dim=1)  # [G]
    if (per_token and anc_cut.ndim > 0 and int(anc_cut.shape[0]) == t
            and s_hi.ndim > 0 and int(s_hi.shape[0]) == t):
        anc_cut_g = anc_cut.unsqueeze(0).expand(b, t).reshape(g_count)
        s_hi_g = s_hi.unsqueeze(0).expand(b, t).reshape(g_count)
    else:
        anc_cut_pooled = anc_cut.mean() if anc_cut.ndim > 0 else anc_cut
        s_hi_pooled = s_hi.mean() if s_hi.ndim > 0 else s_hi
        anc_cut_g = anc_cut_pooled.expand(g_count)
        s_hi_g = s_hi_pooled.expand(g_count)
    cut_all = torch.maximum(anc_cut_g, cur_p50 + 1.25 * s_hi_g)  # [G]

    inlier = luma_groups <= cut_all.unsqueeze(1)  # [G, N]
    eff_inlier = torch.where(inlier.sum(dim=1, keepdim=True) >= 4, inlier, True)  # [G, N]

    q_bounds = torch.tensor([SWD_QUANTILE_LOW, SWD_QUANTILE_HIGH], device=ll2.device, dtype=torch.float32)
    l_bounds = _batched_masked_quantiles(luma_groups, eff_inlier, q_bounds)  # [G, 2]
    l_p10_all, l_p85_all = l_bounds[:, 0], l_bounds[:, 1]  # [G], [G]

    mid_mask = eff_inlier & (luma_groups >= l_p10_all.unsqueeze(1)) & (luma_groups <= l_p85_all.unsqueeze(1))
    use_mid = ((l_p85_all - l_p10_all) >= 1e-5) & (mid_mask.sum(dim=1) >= 4)
    eff_mid = torch.where(use_mid.unsqueeze(1), mid_mask, eff_inlier)  # [G, N]

    proj_all = torch.matmul(torch.matmul(x_groups, rgb2opp), theta.T)  # [G, N, 16]
    knots_x = _batched_masked_quantiles(proj_all.permute(0, 2, 1), eff_mid, q_grid).permute(0, 2, 1)  # [G, K, 16]

    if per_token and temporal_smooth and t >= 2:
        k_count = int(knots_x.shape[1])
        knots_x = _smooth_temporal_series(knots_x.reshape(b, t, k_count, SWD_NUM_DIRECTIONS)).reshape(
            g_count, k_count, SWD_NUM_DIRECTIONS)

    if per_token_target:
        k_count = int(knots_x.shape[1])
        knots_y_eval = knots_y.unsqueeze(0).expand(b, t, k_count, SWD_NUM_DIRECTIONS).reshape(
            b * t, k_count, SWD_NUM_DIRECTIONS)
        if not per_token:
            x_groups = rgb_map.reshape(b * t, hw2, 3)
            luma_groups = luma_map.reshape(b * t, hw2)
            proj_all = proj_all.reshape(b * t, hw2, SWD_NUM_DIRECTIONS)
            knots_x = knots_x.unsqueeze(1).expand(b, t, k_count, SWD_NUM_DIRECTIONS).reshape(
                b * t, k_count, SWD_NUM_DIRECTIONS)
            l_p10_all = l_p10_all.unsqueeze(1).expand(b, t).reshape(b * t)
            l_p85_all = l_p85_all.unsqueeze(1).expand(b, t).reshape(b * t)
            cut_all = cut_all.unsqueeze(1).expand(b, t).reshape(b * t)
    else:
        knots_y_eval = knots_y

    delta_groups = _eval_swd_rgb_delta(
        x_groups, luma_groups, knots_x, knots_y_eval, l_p10_all, l_p85_all, cut_all,
        rgb2opp=rgb2opp, opp2rgb=opp2rgb, theta=theta, whiten_inv=whiten_inv,
        alpha=alpha, max_rgb_step=max_rgb_step, proj_all=proj_all,
    )
    delta_rgb_map = delta_groups.reshape(b, t, h2, w2, 3)
    if token_ramp is not None:
        delta_rgb_map = delta_rgb_map * token_ramp.view(1, -1, 1, 1, 1)
    return ll2 + rgb_delta_to_ll2(delta_rgb_map).to(dtype=ll2.dtype)


def _radial_geometry_ll2(
    h2: int,
    w2: int,
    device: torch.device,
) -> tuple[torch.Tensor, torch.Tensor, list[torch.Tensor], torch.Tensor] | None:
    """Return `(inner_mask, outer_mask, quad_outer_masks[4], normalized_gain_profile)` on `(H2, W2)`."""
    if h2 < 3 or w2 < 3:
        return None
    ny = torch.linspace(-1.0, 1.0, steps=h2, device=device, dtype=torch.float32).view(h2, 1)
    nx = torch.linspace(-1.0, 1.0, steps=w2, device=device, dtype=torch.float32).view(1, w2)
    r = torch.sqrt(0.5 * (nx * nx + ny * ny))  # [H2, W2] in [0, 1]
    inner = r < VIGNETTE_INNER_RADIUS
    outer = r > VIGNETTE_OUTER_RADIUS
    if not bool(inner.any()) or not bool(outer.any()):
        return None
    quads = [
        outer & (ny <= 0.0) & (nx <= 0.0),
        outer & (ny <= 0.0) & (nx >= 0.0),
        outer & (ny >= 0.0) & (nx <= 0.0),
        outer & (ny >= 0.0) & (nx >= 0.0),
    ]
    if any(not bool(qm.any()) for qm in quads):
        return None
    ramp = ((r - VIGNETTE_INNER_RADIUS) / max(1e-5, 1.0 - VIGNETTE_INNER_RADIUS)).clamp(0.0, 1.0)
    profile = ramp * ramp
    outer_mean_p = profile[outer].mean().clamp_min(1e-5)
    norm_profile = profile / outer_mean_p
    return inner, outer, quads, norm_profile


def _positive_luma_map_ll2(ll2: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    """Return `(y_lin [B, T, H2, W2] in [-1, 1], l_pos [B, T, H2, W2] in [0.05, 1.0])`."""
    rgb = ll2_to_rgb(ll2)  # [B, T, H2, W2, 3]
    y_lin = _rgb_luma(rgb)
    l_pos = (0.5 * (y_lin + 1.0)).clamp(min=0.05)
    return y_lin, l_pos


def compute_vignette_stats_ll2(ll2: torch.Tensor) -> VignetteAnchorStats | None:
    """Measure outer-annulus (`r > 0.75`) vs inner-disk (`r < 0.45`) luma ratio on clean anchor `LL2`."""
    if ll2 is None or ll2.ndim != 5 or int(ll2.shape[1]) != 24 or ll2.numel() == 0:
        return None
    h2, w2 = int(ll2.shape[3]), int(ll2.shape[4])
    geom = _radial_geometry_ll2(h2, w2, ll2.device)
    if geom is None:
        return None
    inner, outer, quads, _ = geom
    _, l_pos = _positive_luma_map_ll2(ll2)
    inner_mean = l_pos[:, :, inner].mean().clamp_min(0.05)
    outer_mean = l_pos[:, :, outer].mean()
    ratio = (outer_mean / inner_mean).view(1)
    q_ratios = torch.stack([l_pos[:, :, qm].mean() / inner_mean for qm in quads], dim=0)  # [4]
    return VignetteAnchorStats(outer_inner_ratio=ratio, quad_ratios=q_ratios)


def apply_radial_vignette_equalizer_ll2(
    ll2: torch.Tensor,
    anc_vig: VignetteAnchorStats | None,
    *,
    alpha: float = 1.0,
    token_ramp: torch.Tensor | None = None,
    max_dy: float = VIGNETTE_MAX_DY,
) -> torch.Tensor:
    """Damp cumulative radial corner darkening creep (`r > 0.75` vs `r < 0.45`) against clean anchor `LL2`.

    Requires symmetric multi-corner darkening (at least 3 of 4 outer-annulus quadrants darker than expected)
    so intentional 1D/diagonal lighting gradients and single-corner foreground objects are left untouched,
    and lifts strictly via `H3_RGB_RIDGE_PINV` (`0.0` perturbation in the 21D geometry nullspace).
    """
    if (anc_vig is None or alpha <= 1e-6 or ll2.ndim != 5
            or int(ll2.shape[1]) != 24 or ll2.numel() == 0):
        return ll2
    h2, w2 = int(ll2.shape[3]), int(ll2.shape[4])
    geom = _radial_geometry_ll2(h2, w2, ll2.device)
    if geom is None:
        return ll2
    inner, outer, quads, norm_profile = geom
    y_lin, l_pos = _positive_luma_map_ll2(ll2)  # [B, T, H2, W2]

    inner_mean = l_pos[:, :, inner].mean(dim=-1)  # [B, T]
    outer_mean = l_pos[:, :, outer].mean(dim=-1)  # [B, T]
    cur_ratio = outer_mean / inner_mean.clamp_min(0.05)  # [B, T]
    anc_ratio = anc_vig.outer_inner_ratio.to(device=ll2.device, dtype=torch.float32).view(1, 1)
    anc_q = anc_vig.quad_ratios.to(device=ll2.device, dtype=torch.float32).view(1, 1, 4)

    cur_q = torch.stack([l_pos[:, :, qm].mean(dim=-1) / inner_mean.clamp_min(0.05) for qm in quads], dim=-1)  # [B, T, 4]
    q_deficits = anc_q - cur_q  # [B, T, 4]
    # 2nd-smallest deficit across the 4 quadrants (>0 iff at least 3 of 4 corners darkened).
    second_min_q = torch.sort(q_deficits, dim=-1).values[..., 1]  # [B, T]
    global_deficit = anc_ratio - cur_ratio  # [B, T]
    sym_deficit = (torch.minimum(global_deficit, second_min_q) - VIGNETTE_DEADBAND).clamp_min(0.0)
    if float(sym_deficit.max().item()) <= 1e-6:
        return ll2

    dy_outer = 2.0 * sym_deficit * inner_mean  # [B, T] in [-1, 1] linear RGB units
    headroom = ((0.95 - y_lin) / 0.25).clamp(0.0, 1.0)
    dy_map = _soft_clamp_delta(dy_outer.unsqueeze(-1).unsqueeze(-1) * norm_profile.view(1, 1, h2, w2), max_dy)
    dy_map = dy_map * headroom * float(alpha)
    if token_ramp is not None:
        dy_map = dy_map * token_ramp.view(1, -1, 1, 1)
    delta_rgb = dy_map.unsqueeze(-1).expand(-1, -1, -1, -1, 3)
    return ll2 + rgb_delta_to_ll2(delta_rgb).to(dtype=ll2.dtype)


def _wavelet_anisotropic_masks(
    lh: torch.Tensor,
    hl: torch.Tensor,
    *,
    edge_floor: float = 0.15,
    diag_floor: float = 0.45,
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    """Return `(lh_flat_mask, hl_flat_mask, hh_flat_mask)` `[B, 1, T, H_s, W_s]` from structural `(LH, HL)`.

    - `LH` (vertical edges) and `HL` (horizontal edges) drop toward `edge_floor` on structural edges.
    - `HH` (diagonal 2x2 checkerboard band) stays at `1.0` across smooth areas AND pure vertical/horizontal
      edges (eliminating sawtooth crackle along straight edges!), relaxing toward `diag_floor` ONLY at true
      2D diagonal corners where BOTH `|LH|` and `|HL|` are simultaneously strong.
    """
    b, _, t, _, _ = lh.shape
    lh_mag = torch.sqrt((lh * lh).mean(dim=1, keepdim=True) + 1e-10)
    hl_mag = torch.sqrt((hl * hl).mean(dim=1, keepdim=True) + 1e-10)
    str_mod = torch.sqrt(lh_mag * lh_mag + hl_mag * hl_mag + 1e-10)
    med = str_mod.flatten(3).median(dim=-1).values.view(b, 1, t, 1, 1).clamp_min(1e-4)

    ef = float(edge_floor)
    lh_mask = ef + (1.0 - ef) * torch.exp(-1.1 * (lh_mag / med - 1.25).clamp_min(0.0))
    hl_mask = ef + (1.0 - ef) * torch.exp(-1.1 * (hl_mag / med - 1.25).clamp_min(0.0))

    diag_joint = torch.minimum(lh_mag, hl_mag)
    df = float(diag_floor)
    hh_mask = df + (1.0 - df) * torch.exp(-1.1 * (diag_joint / med - 1.25).clamp_min(0.0))
    return lh_mask, hl_mask, hh_mask


def _weighted_band_rms(band: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
    w_den = mask.sum(dim=(2, 3, 4), keepdim=True).clamp_min(1e-6)
    return torch.sqrt(((band * band) * mask).sum(dim=(2, 3, 4), keepdim=True) / w_den).clamp_min(1e-6)


def _soft_knee_band_damp(
    band: torch.Tensor,
    anc_rms: torch.Tensor,
    mask: torch.Tensor,
    *,
    overshoot_ratio: float,
    knee_headroom: float,
    strength_ramp: torch.Tensor | float = 1.0,
) -> torch.Tensor:
    """One-sided C1 `tanh` soft-knee wavelet sub-band overshoot damper (exact 0 delta when `cur_rms <= cap`)."""
    cur_rms = _weighted_band_rms(band, mask)
    cap = anc_rms * float(overshoot_ratio)
    excess = (cur_rms - cap).clamp_min(0.0)
    if float(excess.max().item()) <= 0.0:
        return band
    hcap = (cap * float(knee_headroom)).clamp_min(1e-6)
    target_rms = cap + hcap * torch.tanh(excess / hcap)
    raw_scale = (target_rms / cur_rms).clamp(0.0, 1.0)
    spatial_scale = 1.0 - (1.0 - raw_scale) * mask * strength_ramp
    return band * spatial_scale


def damp_anisotropic_wavelet_details(
    decomp: Haar2LevelDecomposition,
    ph_stats: WaveletPhaseStats,
    *,
    strength: float = 1.0,
    token_ramp: torch.Tensor | None = None,
    structural_headroom: float = 1.0,
) -> Haar2LevelDecomposition:
    """Anisotropic wavelet detail damping: tight soft-knee cap on `HH_1` crackle, edge-protected `LH_1`/`HL_1`."""
    if strength <= 1e-6:
        return decomp
    eff_ramp: torch.Tensor | float = (
        float(strength) * token_ramp.view(1, 1, -1, 1, 1) if token_ramp is not None else float(strength)
    )
    lh1_mask, hl1_mask, hh1_mask = _wavelet_anisotropic_masks(decomp.lh1, decomp.hl1, edge_floor=0.15, diag_floor=0.45)
    hh1_out = _soft_knee_band_damp(
        decomp.hh1, ph_stats.hh1_rms, hh1_mask,
        overshoot_ratio=HH1_OVERSHOOT_RATIO, knee_headroom=HH1_KNEE_HEADROOM, strength_ramp=eff_ramp,
    )
    str_ratio1 = LH1_HL1_OVERSHOOT_RATIO * float(structural_headroom)
    lh1_out = _soft_knee_band_damp(
        decomp.lh1, ph_stats.lh1_rms, lh1_mask,
        overshoot_ratio=str_ratio1, knee_headroom=LH1_HL1_KNEE_HEADROOM, strength_ramp=eff_ramp,
    )
    hl1_out = _soft_knee_band_damp(
        decomp.hl1, ph_stats.hl1_rms, hl1_mask,
        overshoot_ratio=str_ratio1, knee_headroom=LH1_HL1_KNEE_HEADROOM, strength_ramp=eff_ramp,
    )

    lh2_mask, hl2_mask, hh2_mask = _wavelet_anisotropic_masks(decomp.lh2, decomp.hl2, edge_floor=0.20, diag_floor=0.45)
    hh2_out = _soft_knee_band_damp(
        decomp.hh2, ph_stats.hh2_rms, hh2_mask,
        overshoot_ratio=HH2_OVERSHOOT_RATIO, knee_headroom=HH2_KNEE_HEADROOM, strength_ramp=eff_ramp,
    )
    str_ratio2 = LH2_HL2_OVERSHOOT_RATIO * float(structural_headroom)
    lh2_out = _soft_knee_band_damp(
        decomp.lh2, ph_stats.lh2_rms, lh2_mask,
        overshoot_ratio=str_ratio2, knee_headroom=LH2_HL2_KNEE_HEADROOM, strength_ramp=eff_ramp,
    )
    hl2_out = _soft_knee_band_damp(
        decomp.hl2, ph_stats.hl2_rms, hl2_mask,
        overshoot_ratio=str_ratio2, knee_headroom=LH2_HL2_KNEE_HEADROOM, strength_ramp=eff_ramp,
    )
    return decomp._replace(
        lh2=lh2_out, hl2=hl2_out, hh2=hh2_out,
        lh1=lh1_out, hl1=hl1_out, hh1=hh1_out,
    )


def _compute_ortho_stats(z: torch.Tensor) -> tuple[torch.Tensor | None, torch.Tensor | None]:
    """Compute per-axis mean & std in the 21D orthogonal subspace `ker(A^T)` (`[1, 21, 1, 1, 1]`)."""
    if z is None or z.ndim != 5 or int(z.shape[1]) != 24 or z.numel() == 0:
        return None, None
    u_perp = H3_ORTHO_NULLSPACE_BASIS.to(device=z.device, dtype=torch.float32)  # [24, 21]
    proj = torch.einsum("bcthw,ck->bkthw", z.float(), u_perp)  # [B, 21, T, H, W]
    mean = proj.mean(dim=(2, 3, 4), keepdim=True)
    std = (proj - mean).std(dim=(2, 3, 4), unbiased=False, keepdim=True).clamp_min(1e-5)
    return mean, std


def _guard_ortho_subspace(
    cur: torch.Tensor,
    ph_stats: WaveletPhaseStats,
    *,
    tail_ph: WaveletPhaseStats | None,
    end_ph: WaveletPhaseStats | None = None,
    same_shot: bool,
    seam_feather: int,
    end_feather: int = 0,
    t_total: int | None = None,
    idx_t: torch.Tensor,
    detail_w: float,
    color_w: float,
    open_ramp: torch.Tensor | None = None,
    detail_ramp: torch.Tensor,
    end_fade: torch.Tensor,
    std_headroom: float = 1.0,
) -> torch.Tensor:
    """Guard real ViT3D VAE 21D-subspace contrast explosion and mean drift with exact 0.0 delta when undrifted.

    Because the projection onto `ker(A^T)` is strictly orthogonal to `col(A)`, when `cur` has matching 21D
    geometry/motion statistics (`cur_ortho_mean == anc_ortho_mean` and `cur_ortho_std <= anc_ortho_std`),
    both the one-sided variance clamp and the mean-drift correction evaluate to identically `0.0`.
    """
    if (int(cur.shape[1]) != 24 or ph_stats.ortho_mean is None or ph_stats.ortho_std is None
            or (detail_w <= 1e-6 and color_w <= 1e-6)):
        return cur
    u_perp = H3_ORTHO_NULLSPACE_BASIS.to(device=cur.device, dtype=torch.float32)  # [24, 21]
    proj = torch.einsum("bcthw,ck->bkthw", cur.float(), u_perp)  # [B, 21, T, H, W]
    anc_m = ph_stats.ortho_mean.to(device=cur.device, dtype=torch.float32)
    anc_s = ph_stats.ortho_std.to(device=cur.device, dtype=torch.float32)

    t_span = int(t_total) if t_total is not None else int(idx_t.max().item()) + 1
    tail_m = tail_ph.ortho_mean.to(device=cur.device, dtype=torch.float32) if (
        tail_ph is not None and tail_ph.ortho_mean is not None
    ) else None
    end_m = end_ph.ortho_mean.to(device=cur.device, dtype=torch.float32) if (
        end_ph is not None and end_ph.ortho_mean is not None
    ) else None
    has_end_blend = end_m is not None and (
        (tail_m is not None and not same_shot) or end_feather > 0
    )

    cur_m = proj.mean(dim=(2, 3, 4), keepdim=True)
    cur_m_ref = proj.mean(dim=(3, 4), keepdim=True) if has_end_blend else cur_m
    centered = proj - cur_m_ref
    cur_s = centered.std(dim=(2, 3, 4), unbiased=False, keepdim=True).clamp_min(1e-5)

    # 1. One-sided variance upper-clamp (exact 0.0 when cur_s <= anc_s * std_headroom)
    std_cap = anc_s * float(std_headroom)
    target_s = torch.minimum(cur_s, std_cap)
    scale_s = target_s / cur_s
    d_ramp5 = detail_ramp.view(1, 1, -1, 1, 1)
    e_fade5 = end_fade.view(1, 1, -1, 1, 1)
    delta_var = centered * (scale_s - 1.0) * (float(detail_w) * d_ramp5)

    # 2. Seam-feathered mean anchor (exact 0.0 when cur_m_ref == target_m)
    if color_w > 1e-6:
        dist_end = float(t_span - 1) - idx_t
        o_ramp5 = (open_ramp if open_ramp is not None else detail_ramp).view(1, 1, -1, 1, 1)
        if tail_m is not None:
            if end_m is not None and (not same_shot or (end_feather > 0 and t_span < seam_feather + end_feather)):
                if t_span <= 1:
                    alpha_bridge = torch.full_like(idx_t, 0.5)
                else:
                    frac_bridge = (idx_t / float(t_span - 1)).clamp(0.0, 1.0)
                    alpha_bridge = 0.5 * (1.0 - torch.cos(math.pi * frac_bridge))
                target_m = tail_m + alpha_bridge.view(1, 1, -1, 1, 1) * (end_m - tail_m)
                m_ramp5 = torch.ones_like(d_ramp5)
            else:
                if same_shot:
                    cap = (anc_s * ORTHO_ROOT_PULL_MAX_STD).clamp_min(1e-5)
                    far_m = tail_m + cap * torch.tanh((anc_m - tail_m) / cap)
                    if seam_feather > 0:
                        frac = (idx_t / float(seam_feather)).clamp(0.0, 1.0)
                        w_r = (0.5 * (1.0 - torch.cos(math.pi * frac))).view(1, 1, -1, 1, 1)
                        target_m = tail_m + w_r * (far_m - tail_m)
                    else:
                        target_m = far_m
                else:
                    target_m = tail_m
                if end_m is not None and end_feather > 0:
                    frac_end = (dist_end / float(end_feather)).clamp(0.0, 1.0)
                    alpha_end = (0.5 * (1.0 - torch.cos(math.pi * frac_end))).view(1, 1, -1, 1, 1)
                    target_m = end_m + alpha_end * (target_m - end_m)
                    m_ramp5 = torch.ones_like(d_ramp5)
                else:
                    m_ramp5 = e_fade5
        elif end_m is not None and end_feather > 0:
            if same_shot:
                eff_end_feather = min(int(end_feather), max(1, t_span - 1))
                if t_span <= 1:
                    alpha_end = torch.full_like(idx_t, 0.5)
                else:
                    frac_end = (dist_end / float(eff_end_feather)).clamp(0.0, 1.0)
                    alpha_end = 0.5 * (1.0 - torch.cos(math.pi * frac_end))
                target_m = end_m + alpha_end.view(1, 1, -1, 1, 1) * (anc_m - end_m)
            else:
                # Post-cut suffix-pinned run: anchor 21D orthogonal mean strictly to pinned ending.
                target_m = end_m
            m_ramp5 = o_ramp5
        else:
            target_m = anc_m
            m_ramp5 = d_ramp5
        delta_mean = (target_m - cur_m_ref) * (float(color_w) * m_ramp5)
    else:
        delta_mean = torch.zeros_like(cur_m)

    delta_proj = delta_var + delta_mean
    if float(delta_proj.abs().max().item()) <= 1e-7:
        return cur
    delta_z = torch.einsum("bkthw,ck->bcthw", delta_proj, u_perp)
    return cur + delta_z


def _tensor_wavelet_stats(z: torch.Tensor) -> WaveletPhaseStats:
    decomp = dwt2_haar_2level(z.float())
    has_rgb = int(z.shape[1]) == 24
    swd = compute_trimmed_swd_target(decomp.ll2) if has_rgb else None
    vig = compute_vignette_stats_ll2(decomp.ll2) if has_rgb else None
    ortho_mean, ortho_std = _compute_ortho_stats(z) if has_rgb else (None, None)
    lh1_mask, hl1_mask, hh1_mask = _wavelet_anisotropic_masks(decomp.lh1, decomp.hl1, edge_floor=0.15, diag_floor=0.45)
    lh2_mask, hl2_mask, hh2_mask = _wavelet_anisotropic_masks(decomp.lh2, decomp.hl2, edge_floor=0.20, diag_floor=0.45)
    return WaveletPhaseStats(
        swd=swd,
        vignette=vig,
        hh1_rms=_weighted_band_rms(decomp.hh1, hh1_mask),
        lh1_rms=_weighted_band_rms(decomp.lh1, lh1_mask),
        hl1_rms=_weighted_band_rms(decomp.hl1, hl1_mask),
        hh2_rms=_weighted_band_rms(decomp.hh2, hh2_mask),
        lh2_rms=_weighted_band_rms(decomp.lh2, lh2_mask),
        hl2_rms=_weighted_band_rms(decomp.hl2, hl2_mask),
        ortho_mean=ortho_mean,
        ortho_std=ortho_std,
    )


def compute_wavelet_phase_stats(video: torch.Tensor, abs_offset: int = 0) -> dict[int | str, WaveletPhaseStats]:
    """Compute separate H3 phase-0 (`t % 5 == 0`, 1-frame) and phase-1 (`t % 5 != 0`, 4-frame) wavelet OT stats."""
    z = video.float()
    t = int(z.shape[2])
    p0 = [k for k in range(t) if (abs_offset + k) % 5 == 0]
    p1 = [k for k in range(t) if (abs_offset + k) % 5 != 0]
    all_stats = _tensor_wavelet_stats(z)
    return {
        0: _tensor_wavelet_stats(z[:, :, p0]) if p0 else all_stats,
        1: _tensor_wavelet_stats(z[:, :, p1]) if p1 else all_stats,
        'all': all_stats,
    }


def compute_carried_tail_wavelet_stats(
    carried_video: torch.Tensor,
    *,
    tail_tokens: int = CARRIED_TAIL_TOKENS,
) -> dict[int | str, WaveletPhaseStats]:
    """Phase-0 / phase-1 wavelet OT stats at the immediate exit of `carried_video` (`[B, 24, T_ctx, H, W]`)."""
    z = carried_video[:1].float()
    t = int(z.shape[2])
    start = max(0, t - int(tail_tokens))
    tail = z[:, :, start:]
    t_tail = int(tail.shape[2])
    p0 = [k for k in range(t_tail) if (start + k) % 5 == 0]
    p1 = [k for k in range(t_tail) if (start + k) % 5 != 0]
    last_stats = _tensor_wavelet_stats(tail[:, :, -1:])
    return {
        0: _tensor_wavelet_stats(tail[:, :, p0[-1:]]) if p0 else last_stats,
        1: _tensor_wavelet_stats(tail[:, :, p1[-1:]]) if p1 else last_stats,
        'all': _tensor_wavelet_stats(tail),
    }


def compute_ending_head_wavelet_stats(
    ending_video: torch.Tensor,
    abs_offset: int = 0,
    *,
    head_tokens: int = CARRIED_TAIL_TOKENS,
) -> dict[int | str, WaveletPhaseStats]:
    """Phase-0 / phase-1 wavelet OT stats at the immediate entry of `ending_video` (`[B, 24, T_end, H, W]`).

    Uses the first token of each phase within the leading 5-token cycle (`CARRIED_TAIL_TOKENS`)
    aligned to absolute offset `abs_offset` (`gen_end`) so closing generated tokens meet the exact
    entry color/exposure distribution of the frozen ending.
    """
    z = ending_video[:1].float()
    head = z[:, :, :int(head_tokens)]
    t_head = int(head.shape[2])
    p0 = [k for k in range(t_head) if (abs_offset + k) % 5 == 0]
    p1 = [k for k in range(t_head) if (abs_offset + k) % 5 != 0]
    first_stats = _tensor_wavelet_stats(head[:, :, :1])
    return {
        0: _tensor_wavelet_stats(head[:, :, p0[:1]]) if p0 else first_stats,
        1: _tensor_wavelet_stats(head[:, :, p1[:1]]) if p1 else first_stats,
        'all': _tensor_wavelet_stats(head),
    }


def _move_phase_stats(st: WaveletPhaseStats, device: torch.device) -> WaveletPhaseStats:
    swd = (
        TrimmedSWDTarget(*(t.to(device=device, dtype=torch.float32) for t in st.swd))
        if st.swd is not None else None
    )
    vig = (
        VignetteAnchorStats(*(t.to(device=device, dtype=torch.float32) for t in st.vignette))
        if st.vignette is not None else None
    )
    return WaveletPhaseStats(
        swd=swd,
        vignette=vig,
        hh1_rms=st.hh1_rms.to(device=device, dtype=torch.float32),
        lh1_rms=st.lh1_rms.to(device=device, dtype=torch.float32),
        hl1_rms=st.hl1_rms.to(device=device, dtype=torch.float32),
        hh2_rms=st.hh2_rms.to(device=device, dtype=torch.float32),
        lh2_rms=st.lh2_rms.to(device=device, dtype=torch.float32),
        hl2_rms=st.hl2_rms.to(device=device, dtype=torch.float32),
        ortho_mean=st.ortho_mean.to(device=device, dtype=torch.float32) if st.ortho_mean is not None else None,
        ortho_std=st.ortho_std.to(device=device, dtype=torch.float32) if st.ortho_std is not None else None,
    )


def stats_on_device(
    stats: dict[int | str, WaveletPhaseStats],
    device: torch.device,
    cache: dict[str, dict[int | str, WaveletPhaseStats]],
) -> dict[int | str, WaveletPhaseStats]:
    key = str(device)
    if key not in cache:
        cache[key] = {p: _move_phase_stats(vals, device) for p, vals in stats.items()}
    return cache[key]


def stabilize_wavelet_ot(
    video: torch.Tensor,
    stats: dict[int | str, WaveletPhaseStats],
    *,
    abs_offset: int = 0,
    strength: float = 1.0,
    color_strength: float | None = None,
    tail_stats: dict[int | str, WaveletPhaseStats] | None = None,
    end_stats: dict[int | str, WaveletPhaseStats] | None = None,
    same_shot: bool = True,
    seam_feather: int = 0,
    end_feather: int = 0,
    seam_ramp: int = 0,
    end_ramp: int = 0,
    phase1_structural_headroom: float = 1.05,
) -> torch.Tensor:
    """Phase-aware 2-level Haar wavelet Sliced-Wasserstein OT, radial vignette & anisotropic detail stabilizer."""
    orig_dtype = video.dtype
    detail_w = float(strength)
    color_w = detail_w if color_strength is None else float(color_strength)
    if detail_w <= 0.0 and color_w <= 0.0:
        return video
    t = int(video.shape[2])
    if t <= 0:
        return video

    z = video.float()
    p0 = [k for k in range(t) if (abs_offset + k) % 5 == 0]
    p1 = [k for k in range(t) if (abs_offset + k) % 5 != 0]
    out = z.clone()

    for phase, idx in ((0, p0), (1, p1)):
        if not idx:
            continue
        ph_stats = stats[phase]
        tail_ph = tail_stats[phase] if tail_stats is not None else None
        end_ph = end_stats[phase] if end_stats is not None else None
        cur = z[:, :, idx]

        idx_t = torch.tensor(idx, device=z.device, dtype=torch.float32)  # [T_sub]
        open_ramp = torch.ones_like(idx_t)
        if seam_ramp > 0:
            open_ramp = torch.minimum(open_ramp, ((idx_t + 1.0) / float(seam_ramp + 1)).clamp(0.0, 1.0))
        dist_end = float(t - 1) - idx_t
        end_fade = torch.ones_like(idx_t)
        if end_ramp > 0:
            end_fade = ((dist_end + 1.0) / float(end_ramp + 1)).clamp(0.0, 1.0)
        detail_ramp = torch.minimum(open_ramp, end_fade)

        # 0. 21D orthogonal subspace excess variance & seam-feathered mean drift guard (0.0 when undrifted).
        ortho_headroom = ORTHO_PHASE1_STD_HEADROOM if phase == 1 else 1.0
        cur = _guard_ortho_subspace(
            cur, ph_stats,
            tail_ph=tail_ph, end_ph=end_ph, same_shot=same_shot,
            seam_feather=seam_feather, end_feather=end_feather, t_total=t,
            idx_t=idx_t, detail_w=detail_w, color_w=color_w,
            open_ramp=open_ramp, detail_ramp=detail_ramp, end_fade=end_fade, std_headroom=ortho_headroom,
        )

        decomp = dwt2_haar_2level(cur)

        # 1. Anisotropic wavelet detail overshoot damping (`HH_1` crackle vs `LH_1`/`HL_1` structural edges).
        str_headroom = float(phase1_structural_headroom) if phase == 1 else 1.0
        decomp = damp_anisotropic_wavelet_details(
            decomp, ph_stats, strength=detail_w, token_ramp=detail_ramp, structural_headroom=str_headroom,
        )

        # 2. Trimmed-midtone [p10..p85] 1D Sliced-Wasserstein OT + same-shot radial corner vignette equalizer on LL2.
        ll2 = decomp.ll2
        if color_w > 1e-6 and int(z.shape[1]) == 24:
            smooth_t = (phase == 1 and len(idx) >= 2)
            end_swd = end_ph.swd if end_ph is not None else None
            if tail_ph is not None and tail_ph.swd is not None:
                if end_swd is not None and (not same_shot or (end_feather > 0 and t < seam_feather + end_feather)):
                    if t <= 1:
                        alpha_bridge = torch.full_like(idx_t, 0.5)
                    else:
                        frac_bridge = (idx_t / float(t - 1)).clamp(0.0, 1.0)
                        alpha_bridge = 0.5 * (1.0 - torch.cos(math.pi * frac_bridge))
                    swd_target = _interpolate_swd_targets(tail_ph.swd, end_swd, alpha_bridge)
                    ll2 = apply_trimmed_swd_ot_ll2(
                        ll2, swd_target, alpha=color_w, token_ramp=torch.ones_like(idx_t),
                        temporal_smooth=smooth_t)
                elif end_swd is not None and end_feather > 0:
                    if same_shot and ph_stats.swd is not None:
                        if seam_feather > 0:
                            eff_feather = min(int(seam_feather), WAVELET_SEAM_FEATHER_MAX)
                            frac = (idx_t / float(eff_feather)).clamp(0.0, 1.0)
                            w_root = 0.5 * (1.0 - torch.cos(math.pi * frac))
                            base_swd = _interpolate_swd_targets(tail_ph.swd, ph_stats.swd, w_root)
                        else:
                            base_swd = ph_stats.swd
                    else:
                        base_swd = tail_ph.swd
                    frac_end = (dist_end / float(end_feather)).clamp(0.0, 1.0)
                    alpha_end = 0.5 * (1.0 - torch.cos(math.pi * frac_end))
                    swd_target = _interpolate_swd_targets(end_swd, base_swd, alpha_end)
                    ll2 = apply_trimmed_swd_ot_ll2(
                        ll2, swd_target, alpha=color_w, token_ramp=torch.ones_like(idx_t),
                        temporal_smooth=smooth_t)
                elif not same_shot:
                    ll2 = apply_trimmed_swd_ot_ll2(
                        ll2, tail_ph.swd, alpha=color_w, token_ramp=end_fade,
                        temporal_smooth=smooth_t)
                elif seam_feather > 0 and ph_stats.swd is not None:
                    eff_feather = min(int(seam_feather), WAVELET_SEAM_FEATHER_MAX)
                    frac = (idx_t / float(eff_feather)).clamp(0.0, 1.0)
                    w_root = 0.5 * (1.0 - torch.cos(math.pi * frac))
                    swd_target = _interpolate_swd_targets(tail_ph.swd, ph_stats.swd, w_root)
                    ll2 = apply_trimmed_swd_ot_ll2(
                        ll2, swd_target, alpha=color_w, token_ramp=end_fade, temporal_smooth=smooth_t)
                else:
                    ll2 = apply_trimmed_swd_ot_ll2(
                        ll2, ph_stats.swd, alpha=color_w, token_ramp=end_fade, temporal_smooth=smooth_t)
            elif end_swd is not None and end_feather > 0:
                if same_shot and ph_stats.swd is not None:
                    eff_end_feather = min(int(end_feather), max(1, t - 1))
                    if t <= 1:
                        alpha_end = torch.full_like(idx_t, 0.5)
                    else:
                        frac_end = (dist_end / float(eff_end_feather)).clamp(0.0, 1.0)
                        alpha_end = 0.5 * (1.0 - torch.cos(math.pi * frac_end))
                    swd_target = _interpolate_swd_targets(end_swd, ph_stats.swd, alpha_end)
                else:
                    swd_target = end_swd
                ll2 = apply_trimmed_swd_ot_ll2(
                    ll2, swd_target, alpha=color_w, token_ramp=open_ramp,
                    temporal_smooth=smooth_t)
            elif ph_stats.swd is not None:
                # Fresh cut_memory clip (`same_shot=False`, no carried tail): pool across tokens with softer alpha
                # so reverse close-ups do not overfit 63-pixel single-frame histograms onto a wide establishing shot.
                is_cut_mem = not same_shot
                eff_swd_alpha = (0.55 * color_w) if is_cut_mem else color_w
                ll2 = apply_trimmed_swd_ot_ll2(
                    ll2, ph_stats.swd, alpha=eff_swd_alpha, token_ramp=detail_ramp,
                    temporal_smooth=smooth_t, pool_tokens=is_cut_mem)

            # Only equalize radial corner vignetting within the same shot; cuts/close-ups intentionally change
            # inner-vs-outer composition (e.g. bright centered face vs dark background/jacket corners).
            if same_shot and ph_stats.vignette is not None:
                ll2 = apply_radial_vignette_equalizer_ll2(
                    ll2, ph_stats.vignette, alpha=color_w, token_ramp=detail_ramp,
                )

        decomp = decomp._replace(ll2=ll2)
        out[:, :, idx] = idwt2_haar_2level(decomp, out_dtype=torch.float32)

    return out.to(dtype=orig_dtype)
