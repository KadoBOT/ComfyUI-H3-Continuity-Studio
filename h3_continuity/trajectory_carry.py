"""Phase-aware H3 latent optical-flow / velocity estimator, kinematic continuation guide,
and variance-preserving FreeInit 3D low-pass spectral seam prior.

MiniMax H3 encodes video tokens on a 5-token / 17-frame repeating temporal phase cycle
(`timing.FRAME_PER_TOKEN = (1, 4, 4, 4, 4)`): Phase-0 (`k % 5 == 0`) spans 1 pixel frame
while Phases 1..4 (`k % 5 != 0`) span 4 pixel frames each. Naively pinning a static
`prev[-1]` frame onto `resolved_frame_index = carried` forces a 1-frame `seam_freeze`
(`v = 0` duplicate frame) on moving shots while providing zero forward momentum prior.

This module provides pure-PyTorch (zero OpenCV / extra pip dependencies), device- and
dtype-safe trajectory handover primitives:
1. H3 phase-aware multi-scale 2D optical flow (Hann-windowed 2D FFT phase-correlation
   translation prior + coarse-to-fine symmetric warped Lucas-Kanade refinement) on the
   3D linear RGB projection of trailing `carried_video` tokens, normalized per pixel
   frame across `(1, 4, 4, 4, 4)`.
2. Phase-matched (`z_t - z_{t-5}` / 17f + 4f-to-4f tail pairs) and co-moving Lagrangian
   residual 24-ch latent velocity, smoothly Huber-clamped per channel against flicker.
3. Motion-adaptive kinematic continuation guide extrapolation (`F.grid_sample(...,
   padding_mode="border")` with forward displacement advection, divergence/border
   occlusion gating, and geometric velocity damping `gamma^tau`), falling back to exact
   static `prev[-1]` guide behavior when trailing motion is below threshold.
4. Variance-preserving FreeInit 3D low-pass spectral seam prior (`build_freeinit_seam_noise`)
   seeding unit-variance spherical-blended low-frequency trajectory and room geometry
   across the first 5 generated tokens (`17f`) while keeping `:ctx_tok` 100% untouched.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import torch
import torch.nn.functional as F

from . import timing

# Exact 24-ch -> 3D linear RGB projection matching comfy/latent_formats.py MiniMaxH3Video ([-1, +1] range).
_H3_LATENT_RGB_FACTORS = torch.tensor(
    [
        [-0.018555, 0.024344, -0.017536],
        [0.150164, 0.137244, 0.129221],
        [0.027367, -0.050369, -0.208606],
        [-0.000793, -0.164622, -0.323161],
        [-0.048556, 0.013970, -0.074286],
        [0.011740, 0.014172, -0.006906],
        [0.061517, 0.061212, 0.110025],
        [0.035321, 0.086879, 0.110059],
        [-0.017426, 0.002997, 0.035356],
        [0.531539, 0.548819, 0.624404],
        [-0.024968, -0.040234, -0.034302],
        [-0.032549, -0.029096, -0.017221],
        [0.022609, 0.020286, 0.050661],
        [-0.084001, -0.038131, -0.020805],
        [-0.018830, 0.010412, 0.061120],
        [0.020777, 0.011196, -0.030994],
        [-0.008390, -0.012201, -0.025687],
        [-0.013281, -0.002924, 0.006331],
        [0.000260, 0.001833, -0.011038],
        [0.105471, 0.100482, 0.132106],
        [0.016529, 0.015213, 0.009999],
        [-0.014015, -0.017438, -0.019134],
        [-0.033787, -0.009984, -0.019725],
        [0.004224, 0.017284, 0.027196],
    ],
    dtype=torch.float32,
)
_H3_LATENT_RGB_BIAS = torch.tensor([0.057426, -0.022078, -0.071449], dtype=torch.float32)

FLOW_MOTION_THRESHOLD = 0.075       # latent cells / pixel frame (~1.2 px/frame at 16x spatial compression)
PHASE_VELOCITY_THRESHOLD = 0.035    # per-frame phase-matched dZ RMS / spatial std
EXIT_MOTION_THRESHOLD = 3.5         # pixel-space 0..255 block-luma tail motion threshold
DEFAULT_VELOCITY_DAMPING = 0.65     # geometric per-frame velocity decay gamma
DEFAULT_HUBER_SCALE = 0.35          # per-channel pseudo-Huber clamp relative to channel spatial std
DEFAULT_RESIDUAL_HUBER_SCALE = 0.22
DEFAULT_SEAM_TOKENS = 5             # 5 H3 tokens = 17 frames (one full 1,4,4,4,4 cycle)
DEFAULT_FREEINIT_STRENGTH = 0.35
TRAILING_FLOW_TOKENS = 5


@dataclass(frozen=True)
class TrajectoryEstimate:
    """Estimated outgoing kinematic flow and phase-matched latent velocity at the exit of `carried_video`."""

    flow: torch.Tensor                        # [B, 2, H, W] float32, (u_x, u_y) in latent cells / pixel frame
    phase_velocity: torch.Tensor              # [B, C, H, W] float32, Huber-clamped phase-matched dZ / pixel frame
    residual_velocity: torch.Tensor           # [B, C, H, W] float32, Huber-clamped co-moving Lagrangian dZ / frame
    occlusion_gate: torch.Tensor              # [B, 1, H, W] float32 in (0, 1], divergence & border gate
    flow_speed: float                         # robust p90 flow speed in latent cells / pixel frame
    global_translation: tuple[float, float]   # (dx, dy) global translation in latent cells / pixel frame
    velocity_ratio: float                     # per-frame phase velocity RMS / (latent spatial std + eps)
    exit_motion: float | None                 # optional pixel-space tail exit_motion score
    is_moving: bool                           # True when outgoing motion exceeds stationary hold threshold
    start_phase: int                          # H3 phase (0..4) of carried_video[:, :, 0]
    ctx_tokens: int                           # token length of carried_video


def token_frame_durations(num_tokens: int, *, start_phase: int = 0) -> list[int]:
    """Pixel-frame durations (`1` on Phase-0, `4` on Phases 1..4) for `num_tokens` consecutive H3 tokens."""
    p0 = int(start_phase) % 5
    return [int(timing.FRAME_PER_TOKEN[(p0 + k) % 5]) for k in range(max(0, int(num_tokens)))]


def token_center_frames(num_tokens: int, *, start_phase: int = 0) -> list[float]:
    """Temporal centroid pixel-frame offsets `f_start(k) + 0.5 * (w(k) - 1)` for `num_tokens` H3 tokens."""
    durations = token_frame_durations(num_tokens, start_phase=start_phase)
    centers: list[float] = []
    cursor = 0.0
    for w in durations:
        centers.append(cursor + 0.5 * (w - 1))
        cursor += float(w)
    return centers


def generated_token_frame_offsets(num_gen_tokens: int, *, ctx_tok: int, start_phase: int = 0) -> list[float]:
    """Exact centroid pixel-frame offsets from `carried_video[:, :, -1]` (`ctx_tok - 1`) to generated tokens `0..M-1`.

    Accounts for both the half-width exit of `ctx_tok - 1` and the exact `FRAME_PER_TOKEN[(start_phase + ctx_tok + m) % 5]`
    (`1f` vs `4f`) spans of generated tokens across the seam.
    """
    m_count = max(0, int(num_gen_tokens))
    if m_count == 0:
        return []
    last_phase = (int(start_phase) + max(0, int(ctx_tok) - 1)) % 5
    w_prev = float(timing.FRAME_PER_TOKEN[last_phase])
    gen_durations = token_frame_durations(m_count, start_phase=int(start_phase) + int(ctx_tok))
    offsets: list[float] = []
    acc = 0.5 * w_prev
    for w in gen_durations:
        offsets.append(acc + 0.5 * float(w))
        acc += float(w)
    return offsets


def damped_step_gain(lead_frames: float, damping: float = DEFAULT_VELOCITY_DAMPING) -> float:
    """Cumulative geometric velocity displacement factor `sum_{k=0}^{tau-1} gamma^k = (1 - gamma^tau) / (1 - gamma)`.

    Equals `1.0` at `lead_frames == 1.0` (preserving exact outgoing velocity across the 1-frame seam step
    `carried - 1 -> carried`), while damping incremental velocity as `gamma^k` over multi-frame horizons.
    """
    tau = max(0.0, float(lead_frames))
    if tau <= 0.0:
        return 0.0
    gamma = float(max(0.0, min(1.0, damping)))
    if gamma >= 1.0 - 1e-6:
        return tau
    if gamma <= 1e-6:
        return min(1.0, tau)
    return float((1.0 - math.pow(gamma, tau)) / (1.0 - gamma))


def huber_clamp(delta: torch.Tensor, scale: torch.Tensor | float, *, eps: float = 1e-6) -> torch.Tensor:
    """Smooth C-infinity pseudo-Huber saturating clamp `delta * s / sqrt(delta^2 + s^2 + eps^2)`."""
    x = delta.float()
    if isinstance(scale, torch.Tensor):
        s = scale.float().clamp_min(eps)
    else:
        s = max(float(scale), eps)
    denom = torch.sqrt(x * x + s * s + eps * eps)
    return (x * (s / denom)).to(dtype=delta.dtype)


def project_latent_to_rgb(z: torch.Tensor) -> torch.Tensor:
    """Project 24-ch H3 video latents `[B, C, ..., H, W]` into 3D linear RGB `[B, 3, ..., H, W]` (float32)."""
    if z.ndim == 4:
        # [B, C, H, W]
        zf = z.float()
        c = int(zf.shape[1])
        if c == 24:
            factors = _H3_LATENT_RGB_FACTORS.to(device=zf.device)
            bias = _H3_LATENT_RGB_BIAS.to(device=zf.device).view(1, 3, 1, 1)
            return torch.einsum("bchw,cd->bdhw", zf, factors) + bias
        if c >= 3:
            return zf[:, :3]
        return zf[:, :1].expand(-1, 3, -1, -1)
    if z.ndim == 5:
        # [B, C, T, H, W]
        zf = z.float()
        c = int(zf.shape[1])
        if c == 24:
            factors = _H3_LATENT_RGB_FACTORS.to(device=zf.device)
            bias = _H3_LATENT_RGB_BIAS.to(device=zf.device).view(1, 3, 1, 1, 1)
            return torch.einsum("bcthw,cd->bdthw", zf, factors) + bias
        if c >= 3:
            return zf[:, :3]
        return zf[:, :1].expand(-1, 3, -1, -1, -1)
    raise ValueError(f"Expected 4D [B,C,H,W] or 5D [B,C,T,H,W] latent tensor, got shape {tuple(z.shape)}")


def _normalize_5d(z: torch.Tensor) -> tuple[torch.Tensor, bool]:
    if z.ndim == 4:
        return z.unsqueeze(0), True
    if z.ndim == 5:
        return z, False
    raise ValueError(f"Expected 4D or 5D video latent tensor, got shape {tuple(z.shape)}")


def _base_pixel_grid(batch: int, height: int, width: int, device: torch.device) -> torch.Tensor:
    """Pixel-coordinate grid `[B, H, W, 2]` with `(x, y)` in `[0..W-1] x [0..H-1]`."""
    ys = torch.arange(height, device=device, dtype=torch.float32)
    xs = torch.arange(width, device=device, dtype=torch.float32)
    yy, xx = torch.meshgrid(ys, xs, indexing="ij")
    grid = torch.stack((xx, yy), dim=-1).unsqueeze(0)
    return grid.expand(batch, -1, -1, -1)


def _pixels_to_norm_grid(pixel_xy: torch.Tensor, height: int, width: int) -> torch.Tensor:
    """Convert `[B, H, W, 2]` pixel `(x, y)` coordinates to `align_corners=True` normalized `[-1, +1]` coordinates."""
    px = pixel_xy[..., 0]
    py = pixel_xy[..., 1]
    nx = (2.0 * px / float(width - 1) - 1.0) if width > 1 else torch.zeros_like(px)
    ny = (2.0 * py / float(height - 1) - 1.0) if height > 1 else torch.zeros_like(py)
    return torch.stack((nx, ny), dim=-1)


def _sample_at_offset(image: torch.Tensor, offset_xy: torch.Tensor) -> torch.Tensor:
    """Sample `image` (`[B, C, H, W]`) at `x + offset_x, y + offset_y` using border padding."""
    b, _, h, w = image.shape
    base = _base_pixel_grid(b, h, w, image.device)
    off = offset_xy.permute(0, 2, 3, 1)  # [B, H, W, 2]
    norm_grid = _pixels_to_norm_grid(base + off, h, w)
    return F.grid_sample(image, norm_grid, mode="bilinear", padding_mode="border", align_corners=True)


def _separable_blur(x: torch.Tensor, weights_1d: tuple[float, ...]) -> torch.Tensor:
    """Replicate-padded depthwise separable 2D blur safe for arbitrary `(H, W)` sizes."""
    b, c, h, w = x.shape
    r = len(weights_1d) // 2
    if r <= 0 or (h < 2 and w < 2):
        return x
    k = torch.tensor(weights_1d, device=x.device, dtype=torch.float32)
    k = k / k.sum()
    out = x
    if w >= 2:
        out = F.pad(out, (r, r, 0, 0), mode="replicate")
        kw = k.view(1, 1, 1, -1).expand(c, 1, 1, -1)
        out = F.conv2d(out, kw, groups=c)
    if h >= 2:
        out = F.pad(out, (0, 0, r, r), mode="replicate")
        kh = k.view(1, 1, -1, 1).expand(c, 1, -1, 1)
        out = F.conv2d(out, kh, groups=c)
    return out


def _spatial_gradients(x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    """Central spatial derivatives `(dx, dy)` in pixel units on `[B, C, H, W]` with replicate borders."""
    _, _, h, w = x.shape
    if w >= 3:
        xp = F.pad(x, (1, 1, 0, 0), mode="replicate")
        gx = 0.5 * (xp[:, :, :, 2:] - xp[:, :, :, :-2])
        # Single-sided derivative at replicate boundary keeps edge sensitivity accurate
        gx[:, :, :, 0] = x[:, :, :, 1] - x[:, :, :, 0]
        gx[:, :, :, -1] = x[:, :, :, -1] - x[:, :, :, -2]
    elif w == 2:
        diff = x[:, :, :, 1:2] - x[:, :, :, 0:1]
        gx = diff.expand_as(x)
    else:
        gx = torch.zeros_like(x)

    if h >= 3:
        yp = F.pad(x, (0, 0, 1, 1), mode="replicate")
        gy = 0.5 * (yp[:, :, 2:, :] - yp[:, :, :-2, :])
        gy[:, :, 0, :] = x[:, :, 1, :] - x[:, :, 0, :]
        gy[:, :, -1, :] = x[:, :, -1, :] - x[:, :, -2, :]
    elif h == 2:
        diff = x[:, :, 1:2, :] - x[:, :, 0:1, :]
        gy = diff.expand_as(x)
    else:
        gy = torch.zeros_like(x)
    return gx, gy


def _standardize_spatial_rgb(rgb: torch.Tensor) -> torch.Tensor:
    """Standardize `[B, C, H, W]` per channel across `(H, W)` to neutralize Phase-0 vs Phase-1..4 global offsets."""
    mean = rgb.mean(dim=(-2, -1), keepdim=True)
    std = rgb.std(dim=(-2, -1), keepdim=True, unbiased=False)
    # Keep flat frames at zero rather than amplifying numerical noise
    scale = torch.where(std > 1e-4, std, torch.ones_like(std))
    return torch.where(std > 1e-4, (rgb - mean) / scale, torch.zeros_like(rgb))


def _phase_correlation_shift_2d(img_a: torch.Tensor, img_b: torch.Tensor) -> torch.Tensor:
    """Estimate global 2D sub-pixel translation `[B, 2]` `(dx, dy)` from `img_a` to `img_b` via Hann-windowed FFT.

    Verifies that shifting `img_b` by `(dx, dy)` reduces spatial alignment error vs `(0, 0)` so localized small
    subjects moving over a static background leave the global camera prior at `(0, 0)`.
    """
    b, _, h, w = img_a.shape
    if h < 4 or w < 4:
        return torch.zeros((b, 2), device=img_a.device, dtype=torch.float32)

    wy = torch.hann_window(h, periodic=False, device=img_a.device, dtype=torch.float32)
    wx = torch.hann_window(w, periodic=False, device=img_a.device, dtype=torch.float32)
    # Floor at 0.08 so near-border features remain faintly visible when interior is flat
    win = (wy[:, None] * wx[None, :]).clamp_min(0.08).view(1, 1, h, w)

    gax, gay = _spatial_gradients(img_a)
    gbx, gby = _spatial_gradients(img_b)
    feat_a = torch.cat((img_a - img_a.mean(dim=(-2, -1), keepdim=True), gax, gay), dim=1)
    feat_b = torch.cat((img_b - img_b.mean(dim=(-2, -1), keepdim=True), gbx, gby), dim=1)

    a_win = feat_a * win
    b_win = feat_b * win

    fa = torch.fft.rfft2(a_win, s=(h, w))
    fb = torch.fft.rfft2(b_win, s=(h, w))
    cross = (fb * torch.conj(fa)).sum(dim=1)  # [B, H, W_rfft]
    mag = cross.abs()
    max_mag = float(mag.max().item())
    if max_mag < 1e-8:
        return torch.zeros((b, 2), device=img_a.device, dtype=torch.float32)
    noise_floor = 0.04 * mag.amax(dim=(-2, -1), keepdim=True).clamp_min(1e-8)
    cps = cross / (mag + noise_floor)
    corr = torch.fft.irfft2(cps, s=(h, w))  # [B, H, W]

    max_dy = max(1, h // 3)
    max_dx = max(1, w // 3)
    iy_coords = torch.arange(h, device=img_a.device)
    ix_coords = torch.arange(w, device=img_a.device)
    dy_wrapped = torch.where(iy_coords <= h // 2, iy_coords, iy_coords - h)
    dx_wrapped = torch.where(ix_coords <= w // 2, ix_coords, ix_coords - w)
    valid = (dy_wrapped.abs()[:, None] <= max_dy) & (dx_wrapped.abs()[None, :] <= max_dx)
    masked_corr = torch.where(valid.unsqueeze(0), corr, torch.full_like(corr, -1e9))

    flat_idx = masked_corr.reshape(b, -1).argmax(dim=-1)
    shifts = torch.zeros((b, 2), device=img_a.device, dtype=torch.float32)

    for bi in range(b):
        idx = int(flat_idx[bi].item())
        iy0 = idx // w
        ix0 = idx % w
        c0 = float(corr[bi, iy0, ix0].item())
        if c0 <= 0.02:
            continue

        # Parabolic sub-pixel peak refinement along x and y
        xm = float(corr[bi, iy0, (ix0 - 1) % w].item())
        xp = float(corr[bi, iy0, (ix0 + 1) % w].item())
        denom_x = xm - 2.0 * c0 + xp
        sub_x = 0.5 * (xm - xp) / denom_x if (denom_x < -1e-6 and c0 >= max(xm, xp)) else 0.0
        sub_x = max(-0.5, min(0.5, sub_x))

        ym = float(corr[bi, (iy0 - 1) % h, ix0].item())
        yp = float(corr[bi, (iy0 + 1) % h, ix0].item())
        denom_y = ym - 2.0 * c0 + yp
        sub_y = 0.5 * (ym - yp) / denom_y if (denom_y < -1e-6 and c0 >= max(ym, yp)) else 0.0
        sub_y = max(-0.5, min(0.5, sub_y))

        dx_val = float(dx_wrapped[ix0].item()) + sub_x
        dy_val = float(dy_wrapped[iy0].item()) + sub_y
        shifts[bi, 0] = dx_val
        shifts[bi, 1] = dy_val

    # Verify global translation improves alignment over zero shift (prevents global drift on small local motion)
    zero_err = (img_a - img_b).abs().mean(dim=(1, 2, 3))
    cand_field = shifts.view(b, 2, 1, 1).expand(b, 2, h, w)
    warped_b = _sample_at_offset(img_b, cand_field)
    # Compare interior crop where border padding cannot artificially favor huge shifts
    my = min(max(1, int(math.ceil(float(shifts[:, 1].abs().max().item())))), max(0, h // 4))
    mx = min(max(1, int(math.ceil(float(shifts[:, 0].abs().max().item())))), max(0, w // 4))
    sy = slice(my, h - my) if h - 2 * my >= 2 else slice(0, h)
    sx = slice(mx, w - mx) if w - 2 * mx >= 2 else slice(0, w)
    zero_crop_err = (img_a[:, :, sy, sx] - img_b[:, :, sy, sx]).abs().mean(dim=(1, 2, 3))
    cand_crop_err = (img_a[:, :, sy, sx] - warped_b[:, :, sy, sx]).abs().mean(dim=(1, 2, 3))
    keep = (cand_crop_err < zero_crop_err * 0.96) & (zero_err > 1e-4)
    return torch.where(keep.unsqueeze(-1), shifts, torch.zeros_like(shifts))


def _estimate_pair_flow_2d(
    rgb_a: torch.Tensor,
    rgb_b: torch.Tensor,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Multi-scale 2D optical flow `[B, 2, H, W]` (`(dx, dy)` in latent cells) from `rgb_a` to `rgb_b`."""
    b, _, h, w = rgb_a.shape
    if h < 2 or w < 2:
        zeros = torch.zeros((b, 2, h, w), device=rgb_a.device, dtype=torch.float32)
        return zeros, torch.zeros((b, 2), device=rgb_a.device, dtype=torch.float32)

    norm_a = _standardize_spatial_rgb(rgb_a)
    norm_b = _standardize_spatial_rgb(rgb_b)
    if float((norm_a - norm_b).abs().max().item()) < 1e-5:
        zeros = torch.zeros((b, 2, h, w), device=rgb_a.device, dtype=torch.float32)
        return zeros, torch.zeros((b, 2), device=rgb_a.device, dtype=torch.float32)

    global_shift = _phase_correlation_shift_2d(norm_a, norm_b)  # [B, 2]

    scales = [s for s in (0.25, 0.5) if min(int(round(h * s)), int(round(w * s))) >= 6]
    scales.append(1.0)

    flow: torch.Tensor | None = None
    prev_h, prev_w = h, w
    for s in scales:
        hs = h if s == 1.0 else max(2, int(round(h * s)))
        ws = w if s == 1.0 else max(2, int(round(w * s)))
        a_s = norm_a if (hs == h and ws == w) else F.interpolate(norm_a, size=(hs, ws), mode="bilinear", align_corners=True)
        b_s = norm_b if (hs == h and ws == w) else F.interpolate(norm_b, size=(hs, ws), mode="bilinear", align_corners=True)

        if flow is None:
            sx_ratio = float(ws) / float(w)
            sy_ratio = float(hs) / float(h)
            init_x = global_shift[:, 0:1].view(b, 1, 1, 1).expand(b, 1, hs, ws) * sx_ratio
            init_y = global_shift[:, 1:2].view(b, 1, 1, 1).expand(b, 1, hs, ws) * sy_ratio
            flow = torch.cat((init_x, init_y), dim=1)
        elif hs != prev_h or ws != prev_w:
            up = F.interpolate(flow, size=(hs, ws), mode="bilinear", align_corners=True)
            up_x = up[:, 0:1] * (float(ws) / float(prev_w))
            up_y = up[:, 1:2] * (float(hs) / float(prev_h))
            flow = torch.cat((up_x, up_y), dim=1)

        prev_h, prev_w = hs, ws
        gax, gay = _spatial_gradients(a_s)

        for _ in range(3):
            b_warp = _sample_at_offset(b_s, flow)
            gbx, gby = _spatial_gradients(b_warp)
            gx = 0.5 * (gax + gbx)
            gy = 0.5 * (gay + gby)
            res = a_s - b_warp

            s_xx = _separable_blur((gx * gx).sum(dim=1, keepdim=True), (1.0, 4.0, 6.0, 4.0, 1.0))
            s_yy = _separable_blur((gy * gy).sum(dim=1, keepdim=True), (1.0, 4.0, 6.0, 4.0, 1.0))
            s_xy = _separable_blur((gx * gy).sum(dim=1, keepdim=True), (1.0, 4.0, 6.0, 4.0, 1.0))
            b_x = _separable_blur((gx * res).sum(dim=1, keepdim=True), (1.0, 4.0, 6.0, 4.0, 1.0))
            b_y = _separable_blur((gy * res).sum(dim=1, keepdim=True), (1.0, 4.0, 6.0, 4.0, 1.0))

            trace_mean = (s_xx + s_yy).mean(dim=(-2, -1), keepdim=True)
            reg = 1e-3 + 0.025 * trace_mean
            a11 = s_xx + reg
            a22 = s_yy + reg
            det = (a11 * a22 - s_xy * s_xy).clamp_min(1e-8)

            du_x = ((a22 * b_x - s_xy * b_y) / det).clamp(-1.5, 1.5)
            du_y = ((a11 * b_y - s_xy * b_x) / det).clamp(-1.5, 1.5)
            flow = flow + torch.cat((du_x, du_y), dim=1)
            flow = _separable_blur(flow, (1.0, 2.0, 1.0))

    assert flow is not None
    return flow, global_shift


def _advect_displacement_to_target(displacement: torch.Tensor) -> torch.Tensor:
    """Forward-splat source displacement `[B, 2, H, W]` onto destination coordinates `x + disp(x)`.

    Ensures both full-frame camera pans AND localized moving foreground subjects over static
    backgrounds land cleanly at `x_src + disp(x_src)` when backward-sampled with `grid_sample`.
    """
    b, _, h, w = displacement.shape
    max_disp = float(displacement.abs().max().item())
    if max_disp < 1e-4 or (h < 2 and w < 2):
        return displacement

    base = _base_pixel_grid(b, h, w, displacement.device)  # [B, H, W, 2]
    disp_hw = displacement.permute(0, 2, 3, 1)              # [B, H, W, 2]
    dest = base + disp_hw
    dest_x = dest[..., 0].clamp(0.0, float(max(0, w - 1)))
    dest_y = dest[..., 1].clamp(0.0, float(max(0, h - 1)))

    x0 = torch.floor(dest_x).long()
    y0 = torch.floor(dest_y).long()
    x1 = (x0 + 1).clamp(max=max(0, w - 1))
    y1 = (y0 + 1).clamp(max=max(0, h - 1))

    fx = dest_x - x0.float()
    fy = dest_y - y0.float()

    # Foreground priority weight: moving pixels override stationary background at overlap collisions
    speed = torch.linalg.vector_norm(disp_hw, dim=-1)
    fg_prio = torch.exp((2.0 * speed).clamp(max=8.0))

    w00 = ((1.0 - fx) * (1.0 - fy) * fg_prio).reshape(b, -1)
    w01 = (fx * (1.0 - fy) * fg_prio).reshape(b, -1)
    w10 = ((1.0 - fx) * fy * fg_prio).reshape(b, -1)
    w11 = (fx * fy * fg_prio).reshape(b, -1)

    idx00 = (y0 * w + x0).reshape(b, -1)
    idx01 = (y0 * w + x1).reshape(b, -1)
    idx10 = (y1 * w + x0).reshape(b, -1)
    idx11 = (y1 * w + x1).reshape(b, -1)

    n = h * w
    disp_flat = displacement.reshape(b, 2, n)
    acc_num = torch.zeros((b, 2, n), device=displacement.device, dtype=torch.float32)
    acc_den = torch.zeros((b, 1, n), device=displacement.device, dtype=torch.float32)

    for idx_k, wk in ((idx00, w00), (idx01, w01), (idx10, w10), (idx11, w11)):
        wk_1 = wk.unsqueeze(1)
        acc_num.scatter_add_(2, idx_k.unsqueeze(1).expand(b, 2, n), disp_flat * wk_1)
        acc_den.scatter_add_(2, idx_k.unsqueeze(1), wk_1)

    splatted = acc_num / acc_den.clamp_min(1e-6)
    # Full coverage (`acc_den >= 0.5`) keeps 100% unattenuated displacement; only genuinely vacated
    # disoccluded holes (`acc_den < 0.5`) fall back to local minimum-speed background displacement.
    cov = (acc_den / 0.5).clamp(0.0, 1.0).reshape(b, 1, h, w)
    # Local min-speed background estimate via negated max-pool on speed
    neg_speed = -torch.linalg.vector_norm(displacement, dim=1, keepdim=True)
    if h >= 3 and w >= 3:
        min_speed = -F.max_pool2d(F.pad(neg_speed, (1, 1, 1, 1), mode="replicate"), kernel_size=3, stride=1)
    else:
        min_speed = -neg_speed
    cur_speed = (-neg_speed).clamp_min(1e-6)
    bg_disp = _separable_blur(displacement * (min_speed / cur_speed).clamp(0.0, 1.0), (1.0, 2.0, 1.0))
    advected = cov * splatted.reshape(b, 2, h, w) + (1.0 - cov) * bg_disp
    return advected


def compute_occlusion_gate(
    flow: torch.Tensor,
    *,
    lead_frames: float = 1.0,
    div_gain: float = 1.35,
) -> torch.Tensor:
    """Compute `[B, 1, H, W]` occlusion & newly-revealed border confidence gate in `(0, 1]`."""
    b, _, h, w = flow.shape
    if h < 2 or w < 2 or lead_frames <= 0.0:
        return torch.ones((b, 1, h, w), device=flow.device, dtype=torch.float32)

    disp = flow.float() * float(lead_frames)
    ux_x, ux_y = _spatial_gradients(disp[:, 0:1])
    uy_x, uy_y = _spatial_gradients(disp[:, 1:2])
    div = (ux_x + uy_y).abs()
    jac_fro = torch.sqrt(ux_x * ux_x + ux_y * ux_y + uy_x * uy_x + uy_y * uy_y + 1e-8)
    interior_gate = torch.exp(-float(div_gain) * (div + 0.30 * jac_fro))

    # Newly entering off-screen pan borders where `x - disp_x` or `y - disp_y` exits `[0, W-1] x [0, H-1]`
    adv = _advect_displacement_to_target(disp)
    base = _base_pixel_grid(b, h, w, flow.device)
    src_x = base[..., 0] - adv[:, 0]
    src_y = base[..., 1] - adv[:, 1]
    oob_x = F.relu(-src_x) + F.relu(src_x - float(max(0, w - 1)))
    oob_y = F.relu(-src_y) + F.relu(src_y - float(max(0, h - 1)))
    border_gate = torch.exp(-1.25 * (oob_x + oob_y)).unsqueeze(1)

    return (interior_gate * border_gate).clamp(0.02, 1.0)


def warp_latent_forward(
    z_source: torch.Tensor,
    displacement: torch.Tensor,
    *,
    occlusion_gate: torch.Tensor | None = None,
    residual_delta: torch.Tensor | None = None,
) -> torch.Tensor:
    """Forward-warp `z_source` (`[B, C, H, W]` or `[B, C, 1, H, W]`) by `displacement` (`[B, 2, H, W]` cells)."""
    has_time_dim = z_source.ndim == 5
    if has_time_dim:
        if int(z_source.shape[2]) != 1:
            raise ValueError(f"warp_latent_forward expects T=1 when 5D, got shape {tuple(z_source.shape)}")
        z4 = z_source[:, :, 0]
    elif z_source.ndim == 4:
        z4 = z_source
    else:
        raise ValueError(f"Expected 4D or 5D T=1 latent, got shape {tuple(z_source.shape)}")

    orig_dtype = z_source.dtype
    zf = z4.float()
    disp = displacement.to(device=zf.device, dtype=torch.float32)

    b, _, h, w = zf.shape
    if float(disp.abs().max().item()) < 1e-6 or (h < 2 and w < 2):
        warped = zf.clone()
    else:
        adv_disp = _advect_displacement_to_target(disp)
        base = _base_pixel_grid(b, h, w, zf.device)
        sample_xy = base - adv_disp.permute(0, 2, 3, 1)
        norm_grid = _pixels_to_norm_grid(sample_xy, h, w)
        warped = F.grid_sample(zf, norm_grid, mode="bilinear", padding_mode="border", align_corners=True)

    if residual_delta is not None:
        res = residual_delta.to(device=zf.device, dtype=torch.float32)
        if occlusion_gate is not None:
            gate = occlusion_gate.to(device=zf.device, dtype=torch.float32)
            res = res * gate
        warped = warped + res

    out = warped.to(dtype=orig_dtype)
    return out.unsqueeze(2) if has_time_dim else out


def estimate_trailing_trajectory(
    carried_video: torch.Tensor,
    *,
    start_phase: int = 0,
    exit_motion: float | None = None,
    flow_threshold: float = FLOW_MOTION_THRESHOLD,
    velocity_threshold: float = PHASE_VELOCITY_THRESHOLD,
    huber_scale: float = DEFAULT_HUBER_SCALE,
) -> TrajectoryEstimate:
    """Estimate H3 phase-aware 2D optical flow and Huber-clamped 24-ch latent velocity on `carried_video`."""
    z5, _ = _normalize_5d(carried_video)
    zf = z5.float()
    b, c, t_ctx, h, w = zf.shape
    p0 = int(start_phase) % 5

    if t_ctx < 2 or (h < 2 and w < 2):
        return TrajectoryEstimate(
            flow=torch.zeros((b, 2, h, w), device=zf.device, dtype=torch.float32),
            phase_velocity=torch.zeros((b, c, h, w), device=zf.device, dtype=torch.float32),
            residual_velocity=torch.zeros((b, c, h, w), device=zf.device, dtype=torch.float32),
            occlusion_gate=torch.ones((b, 1, h, w), device=zf.device, dtype=torch.float32),
            flow_speed=0.0,
            global_translation=(0.0, 0.0),
            velocity_ratio=0.0,
            exit_motion=float(exit_motion) if exit_motion is not None else None,
            is_moving=False,
            start_phase=p0,
            ctx_tokens=t_ctx,
        )

    # 1. Trailing window (`originals[:, :, -5:]`, up to 17 frames) for 2D spatial flow estimation
    w_flow = min(TRAILING_FLOW_TOKENS, t_ctx)
    tail_start = t_ctx - w_flow
    tail_phase = (p0 + tail_start) % 5
    tail_z = zf[:, :, tail_start:]
    tail_rgb = project_latent_to_rgb(tail_z)  # [B, 3, w_flow, H, W]
    tail_durations = token_frame_durations(w_flow, start_phase=tail_phase)
    tail_centers = token_center_frames(w_flow, start_phase=tail_phase)

    flow_pairs: list[tuple[int, int, float, float]] = []
    for k in range(1, w_flow):
        df = max(1.0, tail_centers[k] - tail_centers[k - 1])
        # Give higher weight to most recent pairs and clean 4f->4f homogeneous pairs
        same_dur_bonus = 1.25 if (tail_durations[k - 1] == 4 and tail_durations[k] == 4) else 0.75
        recency = math.pow(1.35, k - (w_flow - 1))
        flow_pairs.append((k - 1, k, df, recency * same_dur_bonus))

    # Add phase-homogeneous 4f->4f straddling pair `(k - 1 -> k + 1)` (`df == 5.0` invariant!) across any Phase-0 token
    for k in range(1, w_flow - 1):
        if tail_durations[k] == 1 and tail_durations[k - 1] == 4 and tail_durations[k + 1] == 4:
            df = max(1.0, tail_centers[k + 1] - tail_centers[k - 1])  # exact 5.0 frames
            recency = math.pow(1.35, (k + 1) - (w_flow - 1))
            flow_pairs.append((k - 1, k + 1, df, 1.50 * recency))

    acc_flow = torch.zeros((b, 2, h, w), device=zf.device, dtype=torch.float32)
    acc_global = torch.zeros((b, 2), device=zf.device, dtype=torch.float32)
    weight_sum = 0.0
    for idx_a, idx_b, df, weight in flow_pairs:
        pair_disp, pair_glob = _estimate_pair_flow_2d(tail_rgb[:, :, idx_a], tail_rgb[:, :, idx_b])
        acc_flow = acc_flow + (pair_disp / df) * weight
        acc_global = acc_global + (pair_glob / df) * weight
        weight_sum += weight

    flow = acc_flow / max(weight_sum, 1e-6)
    gx = float(flow[:, 0].median().item())
    gy = float(flow[:, 1].median().item())

    # 2. Phase-matched 24-ch latent velocity & co-moving Lagrangian residual velocity (Huber-clamped per channel)
    all_durations = token_frame_durations(t_ctx, start_phase=p0)
    all_centers = token_center_frames(t_ctx, start_phase=p0)
    vel_pairs: list[tuple[int, int, float, float]] = []

    if t_ctx >= 6:
        # Exact 5-token cycle same-phase pairs (`p(t) == p(t - 5)`, `df == 17.0` frames)
        cycle_start = max(5, t_ctx - 5)
        for t_idx in range(cycle_start, t_ctx):
            recency = math.pow(1.25, t_idx - (t_ctx - 1))
            vel_pairs.append((t_idx - 5, t_idx, 17.0, 1.0 * recency))

    # Same-class 4f->4f short-horizon pairs near the exit capture recent acceleration without Phase-0 baseline shift
    four_indices = [k for k in range(max(0, t_ctx - 5), t_ctx) if all_durations[k] == 4]
    for p_i in range(1, len(four_indices)):
        ia, ib = four_indices[p_i - 1], four_indices[p_i]
        df = max(1.0, all_centers[ib] - all_centers[ia])
        recency = math.pow(1.35, ib - (t_ctx - 1))
        vel_pairs.append((ia, ib, df, 1.35 * recency))

    if not vel_pairs:
        # 2-token (`5f`) fallback: demean spatial baseline difference before computing step velocity
        df = max(1.0, all_centers[-1] - all_centers[-2])
        za = zf[:, :, -2]
        zb = zf[:, :, -1]
        mean_shift = (zb.mean(dim=(-2, -1), keepdim=True) - za.mean(dim=(-2, -1), keepdim=True))
        raw_vel = ((zb - za) - mean_shift) / df
        warped_za = warp_latent_forward(za, flow * df)
        res_vel = ((zb - warped_za) - mean_shift) / df
    else:
        acc_vel = torch.zeros((b, c, h, w), device=zf.device, dtype=torch.float32)
        acc_res = torch.zeros((b, c, h, w), device=zf.device, dtype=torch.float32)
        v_wsum = 0.0
        exit_center = all_centers[-1] + 0.5 * float(max(0, all_durations[-1] - 1))
        for ia, ib, df, vw in vel_pairs:
            za = zf[:, :, ia]
            zb = zf[:, :, ib]
            acc_vel = acc_vel + ((zb - za) / df) * vw
            warped_za = warp_latent_forward(za, flow * df)
            pair_res = (zb - warped_za) / df
            # Advect co-moving residual from token `ib` centroid forward to the exit frame
            to_exit = max(0.0, exit_center - all_centers[ib])
            if to_exit > 1e-3:
                pair_res = warp_latent_forward(pair_res, flow * to_exit)
            acc_res = acc_res + pair_res * vw
            v_wsum += vw
        raw_vel = acc_vel / max(v_wsum, 1e-6)
        res_vel = acc_res / max(v_wsum, 1e-6)

    tail_last = zf[:, :, -1]
    ch_std = tail_last.std(dim=(-2, -1), keepdim=True, unbiased=False).clamp_min(1e-3)
    phase_velocity = huber_clamp(raw_vel, ch_std * float(huber_scale))
    residual_velocity = huber_clamp(res_vel, ch_std * float(DEFAULT_RESIDUAL_HUBER_SCALE))

    occlusion_gate = compute_occlusion_gate(flow, lead_frames=1.0)

    speed_map = torch.linalg.vector_norm(flow, dim=1)  # [B, H, W]
    flat_speeds = speed_map.reshape(-1)
    flow_speed = float(torch.quantile(flat_speeds, 0.90).item()) if flat_speeds.numel() > 1 else float(flat_speeds.mean().item())

    vel_rms = float(torch.sqrt((phase_velocity * phase_velocity).mean()).item())
    lat_std = float(tail_last.std(unbiased=False).item())
    velocity_ratio = vel_rms / max(lat_std, 1e-3) if lat_std > 1e-5 else 0.0

    exit_val = float(exit_motion) if exit_motion is not None else None
    has_latent_signal = (flow_speed >= 0.25 * float(flow_threshold)) or (velocity_ratio >= 0.25 * float(velocity_threshold))
    is_moving = bool(
        flow_speed >= float(flow_threshold)
        or velocity_ratio >= float(velocity_threshold)
        or (exit_val is not None and exit_val >= EXIT_MOTION_THRESHOLD and has_latent_signal)
    )

    return TrajectoryEstimate(
        flow=flow,
        phase_velocity=phase_velocity,
        residual_velocity=residual_velocity,
        occlusion_gate=occlusion_gate,
        flow_speed=flow_speed,
        global_translation=(gx, gy),
        velocity_ratio=velocity_ratio,
        exit_motion=exit_val,
        is_moving=is_moving,
        start_phase=p0,
        ctx_tokens=t_ctx,
    )


def _match_channel_phase_distribution(source_token: torch.Tensor, reference_phase_token: torch.Tensor) -> torch.Tensor:
    """Align `[B, C, H, W]` `source_token`'s per-channel `(mean, std)` to `reference_phase_token`."""
    src_mean = source_token.mean(dim=(-2, -1), keepdim=True)
    src_std = source_token.std(dim=(-2, -1), keepdim=True, unbiased=False)
    ref_mean = reference_phase_token.mean(dim=(-2, -1), keepdim=True)
    ref_std = reference_phase_token.std(dim=(-2, -1), keepdim=True, unbiased=False)
    ratio = torch.where(src_std > 1e-5, (ref_std / src_std.clamp_min(1e-5)).clamp(0.5, 2.0), torch.ones_like(src_std))
    return (source_token - src_mean) * ratio + ref_mean


def _synthesize_phase0_exit_base(carried_video: torch.Tensor, *, start_phase: int = 0) -> torch.Tensor:
    """Build a `[B, C, 1, H, W]` Phase-0 (`1f` keyframe distribution) exit latent from `carried_video` without VAE."""
    z5, _ = _normalize_5d(carried_video)
    zf = z5.float()
    t_ctx = int(zf.shape[2])
    p0 = int(start_phase) % 5
    durations = token_frame_durations(t_ctx, start_phase=p0)
    last_tok = zf[:, :, -1]
    if durations[-1] == 1:
        return last_tok.unsqueeze(2).to(dtype=carried_video.dtype)
    phase0_indices = [k for k, d in enumerate(durations) if d == 1]
    if not phase0_indices:
        return last_tok.unsqueeze(2).to(dtype=carried_video.dtype)
    ref_p0 = zf[:, :, phase0_indices[-1]]
    matched = _match_channel_phase_distribution(last_tok, ref_p0)
    return matched.unsqueeze(2).to(dtype=carried_video.dtype)


def extrapolate_kinematic_guide_latent(
    base_guide_latent: torch.Tensor | None,
    carried_video: torch.Tensor,
    *,
    estimate: TrajectoryEstimate | None = None,
    lead_frames: float = 1.0,
    damping: float = DEFAULT_VELOCITY_DAMPING,
    start_phase: int = 0,
    exit_motion: float | None = None,
) -> tuple[torch.Tensor, TrajectoryEstimate]:
    """Synthesize a motion-extrapolated `[B, C, 1, H, W]` continuation guide latent at `+lead_frames`.

    When trailing motion is stationary (`not estimate.is_moving`) and `base_guide_latent` is provided,
    returns `base_guide_latent.clone()` (100% static `prev[-1]` parity). When outgoing motion is active,
    forward-warps by `damped_step_gain(lead_frames, damping) * estimate.flow` with border padding,
    divergence/border occlusion gating, and damped co-moving residual velocity.
    """
    est = estimate or estimate_trailing_trajectory(
        carried_video, start_phase=start_phase, exit_motion=exit_motion
    )
    if base_guide_latent is None:
        base = _synthesize_phase0_exit_base(carried_video, start_phase=est.start_phase)
        # `carried_video[:, :, -1]` centroid sits `0.5 * (w_last - 1)` frames before `prev[-1]`
        last_w = timing.FRAME_PER_TOKEN[(est.start_phase + max(0, est.ctx_tokens - 1)) % 5]
        effective_lead = float(lead_frames) + 0.5 * float(last_w - 1)
    else:
        base = base_guide_latent.unsqueeze(2) if base_guide_latent.ndim == 4 else base_guide_latent
        effective_lead = float(lead_frames)

    if not est.is_moving or effective_lead <= 0.0:
        return base.clone(), est

    # Resize flow/velocity fields if keyframe latent spatial dimensions differ from carried_video
    _, _, _, bh, bw = base.shape
    flow = est.flow
    res_vel = est.residual_velocity
    _, _, fh, fw = flow.shape
    if (bh, bw) != (fh, fw):
        flow_up = F.interpolate(flow, size=(bh, bw), mode="bilinear", align_corners=True)
        flow = torch.cat(
            (
                flow_up[:, 0:1] * (float(bw) / float(max(1, fw))),
                flow_up[:, 1:2] * (float(bh) / float(max(1, fh))),
            ),
            dim=1,
        )
        res_vel = F.interpolate(res_vel, size=(bh, bw), mode="bilinear", align_corners=True)

    gain = damped_step_gain(effective_lead, damping=damping)
    disp = flow * gain
    occ = compute_occlusion_gate(flow, lead_frames=gain)
    # Residual velocity damps one order faster (`gamma * gain`) so appearance never drifts on long horizons
    res_gain = damped_step_gain(effective_lead, damping=damping * 0.85)
    warped = warp_latent_forward(base, disp, occlusion_gate=occ, residual_delta=res_vel * res_gain)
    return warped, est


def apply_kinematic_guide_to_conditioning(
    positive,
    carried: int,
    carried_video: torch.Tensor,
    *,
    estimate: TrajectoryEstimate | None = None,
    lead_frames: float = 1.0,
    damping: float = DEFAULT_VELOCITY_DAMPING,
):
    """Replace the static `resolved_frame_index == carried` keyframe latent on `positive` with a kinematic guide."""
    est = estimate or estimate_trailing_trajectory(carried_video)
    if not est.is_moving or not positive:
        return positive
    updated = []
    for embedding, meta in positive:
        keyframes = meta.get("minimax_keyframes")
        if not keyframes:
            updated.append([embedding, meta])
            continue
        new_kfs = []
        changed = False
        for kf in keyframes:
            kf_lat = kf.get("latent")
            if kf.get("resolved_frame_index") == carried and isinstance(kf_lat, torch.Tensor):
                warped, _ = extrapolate_kinematic_guide_latent(
                    kf_lat,
                    carried_video,
                    estimate=est,
                    lead_frames=lead_frames,
                    damping=damping,
                )
                new_kfs.append({**kf, "latent": warped, "h3c_kinematic_guide": True})
                changed = True
            else:
                new_kfs.append(kf)
        if changed:
            updated.append([embedding, {**meta, "minimax_keyframes": new_kfs}])
        else:
            updated.append([embedding, meta])
    return updated


def inject_latent_guide_keyframe(positive, resolved_frame_index: int, guide_latent: torch.Tensor):
    """Inject a pre-encoded `[1, 24, 1, H, W]` latent keyframe into `positive` without calling `vae.encode`."""
    if not positive:
        return positive
    lat5 = guide_latent.unsqueeze(2) if guide_latent.ndim == 4 else guide_latent
    kf_entry = {
        "resolved_frame_index": int(resolved_frame_index),
        "latent": lat5,
        "h3c_kinematic_guide": True,
    }
    out = []
    for embedding, meta in positive:
        kfs = [
            kf for kf in meta.get("minimax_keyframes", [])
            if kf.get("resolved_frame_index") != int(resolved_frame_index)
        ]
        kfs.append(kf_entry)
        out.append([embedding, {**meta, "minimax_keyframes": kfs}])
    return out


def extrapolate_seam_trajectory(
    carried_video: torch.Tensor,
    *,
    seam_tokens: int = DEFAULT_SEAM_TOKENS,
    estimate: TrajectoryEstimate | None = None,
    damping: float = DEFAULT_VELOCITY_DAMPING,
    start_phase: int = 0,
    exit_motion: float | None = None,
) -> tuple[torch.Tensor, TrajectoryEstimate]:
    """Extrapolate `seam_tokens` (`17f` = 5 tokens) across `ctx_tok .. ctx_tok + M - 1` on H3's `(1,4,4,4,4)` grid."""
    z5, squeezed = _normalize_5d(carried_video)
    orig_dtype = carried_video.dtype
    zf = z5.float()
    b, c, t_ctx, h, w = zf.shape
    m_count = max(1, int(seam_tokens))

    est = estimate or estimate_trailing_trajectory(
        z5, start_phase=start_phase, exit_motion=exit_motion
    )
    durations = token_frame_durations(t_ctx, start_phase=est.start_phase)
    phase0_indices = [k for k, d in enumerate(durations) if d == 1]
    phase4_indices = [k for k, d in enumerate(durations) if d == 4]

    last_tok = zf[:, :, -1]
    ref_p0 = zf[:, :, phase0_indices[-1]] if phase0_indices else last_tok
    ref_p4 = zf[:, :, phase4_indices[-1]] if phase4_indices else last_tok
    base_p0 = last_tok if durations[-1] == 1 else _match_channel_phase_distribution(last_tok, ref_p0)
    base_p4 = last_tok if durations[-1] == 4 else _match_channel_phase_distribution(last_tok, ref_p4)

    offsets = generated_token_frame_offsets(m_count, ctx_tok=t_ctx, start_phase=est.start_phase)
    gen_durations = token_frame_durations(m_count, start_phase=est.start_phase + t_ctx)

    tokens_out: list[torch.Tensor] = []
    for m_idx, (df, gen_w) in enumerate(zip(offsets, gen_durations)):
        base_m = base_p0 if gen_w == 1 else base_p4
        if not est.is_moving:
            tokens_out.append(base_m)
            continue
        gain = damped_step_gain(df, damping=damping)
        disp = est.flow * gain
        occ = compute_occlusion_gate(est.flow, lead_frames=gain)
        res_gain = damped_step_gain(df, damping=damping * 0.80)
        warped_m = warp_latent_forward(
            base_m, disp, occlusion_gate=occ, residual_delta=est.residual_velocity * res_gain
        )
        tokens_out.append(warped_m)

    stacked = torch.stack(tokens_out, dim=2).to(dtype=orig_dtype)
    return (stacked[0] if squeezed else stacked), est


def _butterworth_3d_lowpass_mask(
    t_len: int,
    height: int,
    width: int,
    *,
    cutoff_t: float = 0.35,
    cutoff_hw: float = 0.25,
    order: int = 2,
    device: torch.device,
) -> torch.Tensor:
    """Build 3D Butterworth low-pass frequency transfer function `[1, 1, T, H, W_rfft]` in `[0, 1]`."""
    ft = torch.fft.fftfreq(t_len, d=1.0, device=device, dtype=torch.float32) / 0.5 if t_len > 1 else torch.zeros(1, device=device)
    fh = torch.fft.fftfreq(height, d=1.0, device=device, dtype=torch.float32) / 0.5 if height > 1 else torch.zeros(1, device=device)
    fw = torch.fft.rfftfreq(width, d=1.0, device=device, dtype=torch.float32) / 0.5 if width > 1 else torch.zeros(1, device=device)

    ct = max(float(cutoff_t), 1e-3)
    chw = max(float(cutoff_hw), 1e-3)
    rt2 = (ft / ct).pow(2).view(1, 1, t_len, 1, 1)
    rh2 = (fh / chw).pow(2).view(1, 1, 1, height, 1)
    rw2 = (fw / chw).pow(2).view(1, 1, 1, 1, fw.numel())

    r2 = rt2 + rh2 + rw2
    n_ord = max(1, int(order))
    mask = 1.0 / torch.sqrt(1.0 + r2.pow(n_ord))
    return mask


def build_freeinit_seam_noise(
    noise: torch.Tensor,
    carried_video: torch.Tensor,
    *,
    seam_tokens: int = DEFAULT_SEAM_TOKENS,
    strength: float = DEFAULT_FREEINIT_STRENGTH,
    damping: float = DEFAULT_VELOCITY_DAMPING,
    token_decay: float = 0.78,
    cutoff_t: float = 0.35,
    cutoff_hw: float = 0.25,
    butterworth_order: int = 2,
    start_phase: int = 0,
    estimate: TrajectoryEstimate | None = None,
) -> torch.Tensor:
    """Construct a variance-preserving FreeInit 3D low-pass spectral seam noise tensor.

    Blends the 3D low-frequency trajectory & room structure of `carried_video` spherically into
    `noise[:, :, ctx_tok : ctx_tok + seam_tokens]` (`5` tokens = `17f` by default) gated by the
    divergence/border occlusion mask `W_occ`, while:
    1. Leaving `noise[:, :, :ctx_tok]` (and `noise[:, :, ctx_tok + seam_tokens:]`) 100% untouched (`carryErr == 0.0`).
    2. Preserving exact per-token mean and L2/variance norms of the incoming Gaussian noise `N(0, 1)`.
    """
    noise5, squeezed = _normalize_5d(noise)
    carry5, _ = _normalize_5d(carried_video)
    out = noise5.clone()

    alpha0 = float(max(0.0, min(1.0, strength)))
    ctx_tok = int(carry5.shape[2])
    total_tok = int(noise5.shape[2])
    m_count = min(max(0, int(seam_tokens)), max(0, total_tok - ctx_tok))
    if alpha0 <= 0.0 or m_count <= 0 or ctx_tok <= 0:
        return out[0] if squeezed else out

    orig_dtype = noise.dtype
    eps_seam = noise5[:, :, ctx_tok : ctx_tok + m_count].float()  # [B, C, M, H, W]
    b, c, _, h, w = eps_seam.shape
    if int(carry5.shape[3]) != h or int(carry5.shape[4]) != w or int(carry5.shape[1]) != c:
        raise ValueError(
            f"FreeInit seam noise spatial/channel mismatch: noise is {tuple(noise5.shape)}, "
            f"carried_video is {tuple(carry5.shape)}"
        )

    prior_seam, est = extrapolate_seam_trajectory(
        carry5.to(device=eps_seam.device),
        seam_tokens=m_count,
        estimate=estimate,
        damping=damping,
        start_phase=start_phase,
    )
    prior_f = prior_seam.float()

    # Standardize each extrapolated token to zero-mean unit-variance before 3D low-pass filtering
    p_mean = prior_f.mean(dim=(1, 3, 4), keepdim=True)
    p_std = prior_f.std(dim=(1, 3, 4), keepdim=True, unbiased=False)
    if float(p_std.max().item()) < 1e-6:
        return out[0] if squeezed else out
    prior_norm = torch.where(p_std > 1e-6, (prior_f - p_mean) / p_std.clamp_min(1e-6), torch.zeros_like(prior_f))

    lp_mask = _butterworth_3d_lowpass_mask(
        m_count,
        h,
        w,
        cutoff_t=cutoff_t,
        cutoff_hw=cutoff_hw,
        order=butterworth_order,
        device=eps_seam.device,
    )

    prior_fft = torch.fft.rfftn(prior_norm, dim=(-3, -2, -1))
    eps_fft = torch.fft.rfftn(eps_seam, dim=(-3, -2, -1))

    prior_lp = torch.fft.irfftn(prior_fft * lp_mask, s=(m_count, h, w), dim=(-3, -2, -1))
    eps_lp = torch.fft.irfftn(eps_fft * lp_mask, s=(m_count, h, w), dim=(-3, -2, -1))
    eps_hp = eps_seam - eps_lp

    # Match prior_lp per-token energy to eps_lp so low-pass band variance matches Gaussian white noise
    prior_lp_centered = prior_lp - prior_lp.mean(dim=(1, 3, 4), keepdim=True)
    eps_lp_centered = eps_lp - eps_lp.mean(dim=(1, 3, 4), keepdim=True)
    prior_lp_rms = torch.sqrt((prior_lp_centered * prior_lp_centered).mean(dim=(1, 3, 4), keepdim=True)).clamp_min(1e-6)
    eps_lp_rms = torch.sqrt((eps_lp_centered * eps_lp_centered).mean(dim=(1, 3, 4), keepdim=True))
    prior_lp_matched = prior_lp_centered * (eps_lp_rms / prior_lp_rms)

    # Per-token decaying strength * spatial occlusion mask W_occ(m)
    offsets = generated_token_frame_offsets(m_count, ctx_tok=ctx_tok, start_phase=est.start_phase)
    blended_tokens: list[torch.Tensor] = []
    for m_idx in range(m_count):
        alpha_m = alpha0 * math.pow(float(max(0.0, min(1.0, token_decay))), m_idx)
        gain_m = damped_step_gain(offsets[m_idx], damping=damping) if est.is_moving else 0.0
        w_occ_m = compute_occlusion_gate(est.flow.to(eps_seam.device), lead_frames=gain_m) if est.is_moving else torch.ones(
            (b, 1, h, w), device=eps_seam.device, dtype=torch.float32
        )
        beta_m = (alpha_m * w_occ_m).clamp(0.0, 1.0)  # [B, 1, H, W]

        lp_blend = torch.sqrt(beta_m) * prior_lp_matched[:, :, m_idx] + torch.sqrt(1.0 - beta_m) * eps_lp[:, :, m_idx]
        raw_tok = lp_blend + eps_hp[:, :, m_idx]

        # Exact spherical projection onto the incoming Gaussian token's mean & L2 radius (`N(0, 1)` moment lock)
        src_tok = eps_seam[:, :, m_idx]
        src_mu = src_tok.mean(dim=(1, 2, 3), keepdim=True)
        raw_mu = raw_tok.mean(dim=(1, 2, 3), keepdim=True)
        src_centered = src_tok - src_mu
        raw_centered = raw_tok - raw_mu
        src_norm = torch.linalg.vector_norm(src_centered.reshape(b, -1), dim=1).view(b, 1, 1, 1)
        raw_norm = torch.linalg.vector_norm(raw_centered.reshape(b, -1), dim=1).view(b, 1, 1, 1).clamp_min(1e-8)
        exact_tok = src_mu + raw_centered * (src_norm / raw_norm)
        blended_tokens.append(exact_tok)

    seam_out = torch.stack(blended_tokens, dim=2).to(dtype=orig_dtype)
    out[:, :, ctx_tok : ctx_tok + m_count] = seam_out
    return out[0] if squeezed else out
