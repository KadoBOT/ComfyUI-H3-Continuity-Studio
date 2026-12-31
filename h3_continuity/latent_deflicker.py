"""Zero-blur 3D linear-RGB subspace latent deflickering for MiniMax H3 video chains.

Provides two pure-PyTorch, zero-VAE signal-processing stages operating strictly inside
H3's 3D linear-RGB latent subspace (leaving all 21 orthogonal geometry/texture/motion
dimensions untouched and introducing zero spatial gradient blur):

1. ``equalize_h3_phase_pulse`` — 5-token ``(1, 4, 4, 4, 4)`` phase-boundary harmonic
   notch deflicker using H3's exact physical frame centroids ``(0, 2.5, 6.5, 10.5, 14.5, 17.0...)``,
   slope-consistent cut protection, and redescending Huber outlier gating so genuine
   1-frame camera flashes / lightning strikes and sudden scene cuts are preserved.
2. ``rts_smooth_latent_photometry`` — Zero-phase bidirectional 2D ``[level, slope]``
   Forward-Kalman + Backward Rauch-Tung-Striebel (RTS) photometric trajectory smoother
   over non-uniform H3 token centroids in ``(L, C1, C2)`` luminance-chrominance space
   with 3D Huber innovation gating at intentional lighting cuts/strobes and optional
   bit-exact frozen endpoint anchors.
"""

from __future__ import annotations

from collections.abc import Sequence
import copy
import math
from typing import Any

import torch

from . import timing

WHO = "H3 Latent Deflicker"

DEFLICKER_MODES = ("all", "phase", "rts")
PHOTOMETRY_STATS = ("mean_quantile", "trimean", "mean", "median")

# Exact 24ch -> 3D linear RGB projection matching comfy/latent_formats.py MiniMaxH3Video ([-1, +1] range).
H3_LATENT_RGB_FACTORS = torch.tensor(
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
)  # [24, 3]

H3_LATENT_RGB_BIAS = torch.tensor([0.057426, -0.022078, -0.071449], dtype=torch.float32)  # [3]

# Invertible perceptual luminance + opponent white-balance transform (R, G, B) -> (L, C1, C2).
# Neutral gray (v, v, v) maps to (v, 0, 0); det == 0.25.
LCC_FROM_RGB = torch.tensor(
    [
        [0.299, 0.587, 0.114],
        [0.500, 0.000, -0.500],
        [-0.250, 0.500, -0.250],
    ],
    dtype=torch.float32,
)  # [3, 3], row-major: rgb @ LCC_FROM_RGB.T -> lcc
RGB_FROM_LCC = torch.linalg.inv(LCC_FROM_RGB)

_MP_PINV_CPU = torch.linalg.solve(
    H3_LATENT_RGB_FACTORS.T @ H3_LATENT_RGB_FACTORS,
    H3_LATENT_RGB_FACTORS.T,
)  # [3, 24]
_U_FULL, _, _ = torch.linalg.svd(H3_LATENT_RGB_FACTORS, full_matrices=True)
_NULLSPACE_BASIS_CPU = _U_FULL[:, 3:].contiguous()  # [24, 21]


def _normalize_phase0_baseline_config(val: Any) -> str | list[float]:
    """Validate and normalize a `phase0_baseline` config value into a JSON-safe string or 3-float list."""
    if val is None:
        return "none"
    if isinstance(val, str):
        key = val.strip().lower()
        if key == "auto":
            return "auto"
        if key in ("", "none", "off"):
            return "none"
        raise ValueError(
            f"{WHO}: invalid phase0_baseline {val!r}; expected 'auto', 'none', or a 3-element numeric [r, g, b] sequence"
        )
    if isinstance(val, torch.Tensor):
        if val.dtype == torch.bool or val.is_complex() or val.ndim != 1 or int(val.shape[0]) != 3:
            raise ValueError(
                f"{WHO}: invalid phase0_baseline {val!r}; expected 'auto', 'none', or a 3-element numeric [r, g, b] sequence"
            )
        rgb = [float(x) for x in val.detach().cpu().tolist()]
        if not all(math.isfinite(x) for x in rgb):
            raise ValueError(f"{WHO}: phase0_baseline values must be finite numbers, got {val!r}")
        return rgb
    if isinstance(val, Sequence) and not isinstance(val, (bytes, bytearray)):
        if len(val) != 3 or any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in val):
            raise ValueError(
                f"{WHO}: invalid phase0_baseline {val!r}; expected 'auto', 'none', or a 3-element numeric [r, g, b] sequence"
            )
        rgb = [float(x) for x in val]
        if not all(math.isfinite(x) for x in rgb):
            raise ValueError(f"{WHO}: phase0_baseline values must be finite numbers, got {val!r}")
        return rgb
    raise ValueError(
        f"{WHO}: invalid phase0_baseline {val!r}; expected 'auto', 'none', or a 3-element numeric [r, g, b] sequence"
    )


def normalize_deflicker_config(spec: Any) -> dict[str, Any] | None:
    """Validate and normalize an opt-in deflicker specification into a canonical dict (or None when disabled)."""
    if spec is None or spec is False:
        return None
    if spec is True:
        return {"mode": "all", "phase_pulse": True, "rts_photometry": True, "strength": 1.0}
    if isinstance(spec, str):
        key = spec.strip().lower()
        if key in ("", "off", "none", "false"):
            return None
        if key not in DEFLICKER_MODES:
            raise ValueError(f"{WHO}: unknown deflicker mode {spec!r}; expected one of {DEFLICKER_MODES}")
        return {
            "mode": key,
            "phase_pulse": key in ("all", "phase"),
            "rts_photometry": key in ("all", "rts"),
            "strength": 1.0,
        }
    if isinstance(spec, dict):
        if spec.get("enabled") is False:
            return None
        mode = str(spec.get("mode", "all")).strip().lower()
        if mode in ("off", "none", "false"):
            return None
        if mode not in DEFLICKER_MODES:
            raise ValueError(f"{WHO}: unknown deflicker mode {mode!r}; expected one of {DEFLICKER_MODES}")
        phase_pulse = bool(spec.get("phase_pulse", mode in ("all", "phase")))
        rts_photometry = bool(spec.get("rts_photometry", mode in ("all", "rts")))
        if not phase_pulse and not rts_photometry:
            return None
        strength = float(spec.get("strength", 1.0))
        if not 0.0 <= strength <= 1.0:
            raise ValueError(f"{WHO}: strength must be in [0.0, 1.0], got {strength!r}")
        if strength == 0.0:
            return None
        out: dict[str, Any] = {
            "mode": mode,
            "phase_pulse": phase_pulse,
            "rts_photometry": rts_photometry,
            "strength": strength,
        }
        for opt_key in ("contrast_strength", "huber_delta", "cut_threshold", "ridge_lambda", "obs_noise", "accel_noise"):
            if opt_key in spec and spec[opt_key] is not None:
                out[opt_key] = float(spec[opt_key])
        for bool_or_int in ("freeze_start", "freeze_end"):
            if bool_or_int in spec and spec[bool_or_int] is not None:
                val = spec[bool_or_int]
                if not isinstance(val, (bool, int)) or (not isinstance(val, bool) and val < 0):
                    raise ValueError(f"{WHO}: {bool_or_int} must be a bool or nonnegative int, got {val!r}")
                out[bool_or_int] = val
        if "stat" in spec and spec["stat"] is not None:
            stat = str(spec["stat"]).strip().lower()
            if stat not in PHOTOMETRY_STATS:
                raise ValueError(f"{WHO}: stat must be one of {PHOTOMETRY_STATS}, got {stat!r}")
            out["stat"] = stat
        if "phase0_baseline" in spec:
            out["phase0_baseline"] = _normalize_phase0_baseline_config(spec["phase0_baseline"])
        return out
    raise ValueError(f"{WHO}: invalid deflicker specification {spec!r}")


def h3_token_frame_centroids(
    num_tokens: int,
    *,
    abs_offset: int = 0,
    device: torch.device | str | None = None,
    dtype: torch.dtype = torch.float32,
) -> torch.Tensor:
    """Return physical 24 fps frame-index centroids for `num_tokens` H3 video latent tokens.

    On H3's ``(1, 4, 4, 4, 4)`` temporal token grid (17 frames per 5-token cycle):
      - Phase-0 (``m % 5 == 0``) covers single frame ``17 * q`` -> centroid ``17 * q + 0.0``
      - Phase-r (``r in 1..4``) covers 4 frames ``17 * q + 4*r - 3 .. 17 * q + 4*r`` -> centroid ``17 * q + 4*r - 1.5``
    giving exact physical centroids ``0.0, 2.5, 6.5, 10.5, 14.5, 17.0, 19.5, ...``.
    """
    n = int(num_tokens)
    if n < 0:
        raise ValueError(f"{WHO}: num_tokens must be nonnegative, got {num_tokens!r}")
    if int(abs_offset) < 0:
        raise ValueError(f"{WHO}: abs_offset must be nonnegative, got {abs_offset!r}")
    if n == 0:
        return torch.empty(0, device=device, dtype=dtype)
    # Derive directly from timing.FRAME_PER_TOKEN = (1, 4, 4, 4, 4) so any grid constant stays canonical.
    cycle_spans = timing.FRAME_PER_TOKEN
    cycle_len = len(cycle_spans)
    cycle_frames = sum(cycle_spans)
    rel_centroids: list[float] = []
    cursor = 0
    for span in cycle_spans:
        rel_centroids.append(float(cursor) + 0.5 * float(span - 1))
        cursor += int(span)

    m = torch.arange(int(abs_offset), int(abs_offset) + n, device=device, dtype=torch.long)
    q = torch.div(m, cycle_len, rounding_mode="floor")
    r = m % cycle_len
    rel_table = torch.tensor(rel_centroids, device=device, dtype=torch.float32)
    centroids = q.to(torch.float32) * float(cycle_frames) + rel_table[r]
    return centroids.to(dtype=dtype)


def h3_rgb_pseudoinverse(
    ridge_lambda: float = 0.0,
    *,
    device: torch.device | str | None = None,
    dtype: torch.dtype = torch.float32,
) -> torch.Tensor:
    """Return `[3, 24]` Moore-Penrose (`ridge_lambda=0`) or Tikhonov ridge pseudoinverse `(A^T A + lambda I)^-1 A^T`.

    Every row lies strictly inside ``col(A)^T``, guaranteeing identically zero projection onto the
    21D orthogonal geometry/texture/motion nullspace ``null(A^T)`` for all ``ridge_lambda >= 0``.
    """
    lam = float(ridge_lambda)
    if lam < 0.0:
        raise ValueError(f"{WHO}: ridge_lambda must be >= 0.0, got {ridge_lambda!r}")
    if lam == 0.0:
        pinv = _MP_PINV_CPU
    else:
        a = H3_LATENT_RGB_FACTORS
        gram = a.T @ a + lam * torch.eye(3, dtype=torch.float32)
        pinv = torch.linalg.solve(gram, a.T)
    return pinv.to(device=device, dtype=dtype)


def h3_orthogonal_nullspace_basis(
    *,
    device: torch.device | str | None = None,
    dtype: torch.dtype = torch.float32,
) -> torch.Tensor:
    """Return orthonormal `[24, 21]` basis for the 21D geometry/motion nullspace orthogonal to H3 linear RGB."""
    return _NULLSPACE_BASIS_CPU.to(device=device, dtype=dtype)


def project_latent_to_rgb(video: torch.Tensor) -> torch.Tensor:
    """Project `[B, 24, T, H, W]` H3 video latent to float32 `[B, T, 3, H, W]` linear RGB (`[-1, +1]` scale)."""
    _validate_video_latent(video)
    a = H3_LATENT_RGB_FACTORS.to(device=video.device, dtype=torch.float32)
    bias = H3_LATENT_RGB_BIAS.to(device=video.device, dtype=torch.float32).view(1, 1, 3, 1, 1)
    return torch.einsum("bcthw,cd->btdhw", video.float(), a) + bias


def lift_rgb_delta_to_latent(
    delta_rgb: torch.Tensor,
    *,
    ridge_lambda: float = 0.0,
) -> torch.Tensor:
    """Lift frame-level `[B, T, 3]` or pixel-level `[B, T, 3, H, W]` float32 RGB delta to `[B, 24, T, ...]`."""
    pinv = h3_rgb_pseudoinverse(ridge_lambda, device=delta_rgb.device, dtype=torch.float32)
    if delta_rgb.ndim == 3:
        return torch.einsum("btd,dc->bct", delta_rgb.float(), pinv).unsqueeze(-1).unsqueeze(-1)
    if delta_rgb.ndim == 5:
        return torch.einsum("btdhw,dc->bcthw", delta_rgb.float(), pinv)
    raise ValueError(f"{WHO}: delta_rgb must have shape [B, T, 3] or [B, T, 3, H, W], got {tuple(delta_rgb.shape)}")


def _validate_video_latent(video: torch.Tensor) -> None:
    if not isinstance(video, torch.Tensor) or not video.is_floating_point():
        raise ValueError(f"{WHO}: expected a floating-point 5D H3 video latent tensor [B, 24, T, H, W]")
    if video.ndim != 5 or int(video.shape[1]) != 24:
        raise ValueError(
            f"{WHO}: expected video latent shape [B, 24, T, H, W], got {tuple(video.shape)}"
        )


def _resolve_frozen_mask(
    num_tokens: int,
    *,
    freeze_start: bool | int = False,
    freeze_end: bool | int = False,
    frozen_mask: torch.Tensor | None = None,
) -> torch.Tensor:
    """Build CPU boolean `[T]` mask of pinned tokens that must remain bit-exact."""
    mask = torch.zeros(num_tokens, dtype=torch.bool)
    if num_tokens == 0:
        return mask
    if frozen_mask is not None:
        fm = torch.as_tensor(frozen_mask, dtype=torch.bool).detach().cpu().flatten()
        if fm.numel() != num_tokens:
            raise ValueError(
                f"{WHO}: frozen_mask length ({fm.numel()}) must match video token count ({num_tokens})"
            )
        mask |= fm
    n_start = 1 if freeze_start is True else (0 if freeze_start is False else int(freeze_start))
    n_end = 1 if freeze_end is True else (0 if freeze_end is False else int(freeze_end))
    if n_start < 0 or n_end < 0:
        raise ValueError(f"{WHO}: freeze_start and freeze_end must be nonnegative")
    if n_start > 0:
        mask[: min(num_tokens, n_start)] = True
    if n_end > 0:
        mask[max(0, num_tokens - n_end) :] = True
    return mask


def _rms3(vec: torch.Tensor) -> float:
    """Per-channel RMS norm `||v||_2 / sqrt(3)` so neutral grayscale step `(A, A, A)` measures `|A|`."""
    return float(torch.sqrt((vec * vec).mean() + 1e-16).item())


def _redescending_huber_weight(norm_val: float, delta: float, cutoff: float | None = None) -> float:
    """C1 Huber-Tukey redescending outlier weight: 1.0 inside `delta`, decaying smoothly to 0.0 at `cutoff`."""
    d = max(1e-6, float(delta))
    hi = max(d + 1e-6, float(2.0 * d if cutoff is None else cutoff))
    if norm_val <= d:
        return 1.0
    if norm_val >= hi:
        return 0.0
    u = (norm_val - d) / (hi - d)
    biweight = (1.0 - u * u) ** 2
    return (d / norm_val) * biweight


def _predict_phase14_baseline_1d(
    y: torch.Tensor,
    centroids: torch.Tensor,
    k: int,
    is_p14: list[bool],
    cut_threshold: float,
) -> torch.Tensor | None:
    """Slope-consistent edge-aware Phase-1..4 baseline prediction at Phase-0 token `k` (`y`: `[T, 3]` CPU).

    Uses exact physical frame centroids `(0, 2.5, 6.5, 10.5, 14.5, 17.0...)`:
      - Linear fades `y(f) = a + b * f` give identical left and right extrapolations `y_L == y_R == a + b * c_k`
        (`||y_R - y_L|| == 0`), including at leading (`k=0`) and trailing (`k=T-1`) Phase-0 boundaries!
      - At a sudden scene cut (`||y_R - y_L|| >= cut_threshold`), bilateral gating snaps cleanly to whichever
        side (`y_L` or `y_R`) token `k` belongs to so step cuts never bleed across Phase-0 boundaries.
    """
    total = int(y.shape[0])
    ck = float(centroids[k].item())
    cut_lo = max(1e-5, 0.75 * float(cut_threshold))
    cut_hi = max(cut_lo + 1e-5, 1.25 * float(cut_threshold))

    has_left = k - 1 >= 0 and is_p14[k - 1]
    has_right = k + 1 < total and is_p14[k + 1]

    y_left: torch.Tensor | None = None
    if has_left:
        l1 = k - 1
        y_l1 = y[l1]
        c_l1 = float(centroids[l1].item())
        if k - 2 >= 0 and is_p14[k - 2]:
            l2 = k - 2
            c_l2 = float(centroids[l2].item())
            step_l = y_l1 - y[l2]
            g_l = _redescending_huber_weight(_rms3(step_l), cut_threshold, 1.8 * cut_threshold)
            slope_l = step_l / max(1e-5, c_l1 - c_l2)
            y_left = y_l1 + g_l * (ck - c_l1) * slope_l
        else:
            y_left = y_l1

    y_right: torch.Tensor | None = None
    if has_right:
        r1 = k + 1
        y_r1 = y[r1]
        c_r1 = float(centroids[r1].item())
        if k + 2 < total and is_p14[k + 2]:
            r2 = k + 2
            c_r2 = float(centroids[r2].item())
            step_r = y[r2] - y_r1
            g_r = _redescending_huber_weight(_rms3(step_r), cut_threshold, 1.8 * cut_threshold)
            slope_r = step_r / max(1e-5, c_r2 - c_r1)
            y_right = y_r1 - g_r * (c_r1 - ck) * slope_r
        else:
            y_right = y_r1

    if y_left is not None and y_right is not None:
        c_l1 = float(centroids[k - 1].item())
        c_r1 = float(centroids[k + 1].item())
        span = max(1e-5, c_r1 - c_l1)
        w_l_geom = (c_r1 - ck) / span
        w_r_geom = (ck - c_l1) / span
        y_interp = w_l_geom * y[k - 1] + w_r_geom * y[k + 1]

        lr_gap = _rms3(y_right - y_left)
        if lr_gap <= cut_lo:
            return y_interp
        d_left = _rms3(y[k] - y_left)
        d_right = _rms3(y[k] - y_right)
        y_closer = y_left if d_left <= d_right else y_right
        if lr_gap >= cut_hi:
            return y_closer
        alpha = (lr_gap - cut_lo) / (cut_hi - cut_lo)
        smooth_a = alpha * alpha * (3.0 - 2.0 * alpha)
        return (1.0 - smooth_a) * y_interp + smooth_a * y_closer

    if y_left is not None:
        return y_left
    if y_right is not None:
        return y_right
    return None


def _cycle_huber_gates(discrepancies: torch.Tensor, huber_delta: float) -> torch.Tensor:
    """Compute `[Q]` outlier weights in `[0, 1]` for per-cycle discrepancies `[Q, 3]` on CPU.

    Combines:
      1. Absolute redescending Huber gate (`1.0` inside `huber_delta`, `0.0` at `2.0 * huber_delta`)
      2. 3-cycle local median spike gate (when `Q >= 3`) so isolated 1-frame camera flashes / lightning
         strikes are recognized as non-periodic single-cycle outliers and preserved intact while
         systematic multi-cycle breathing offsets pass at weight `1.0`.
    """
    num_cycles = int(discrepancies.shape[0])
    weights = torch.ones(num_cycles, dtype=torch.float32)
    spike_delta = 0.75 * float(huber_delta)
    for q in range(num_cycles):
        r_abs = _rms3(discrepancies[q])
        w_abs = _redescending_huber_weight(r_abs, huber_delta, 2.0 * huber_delta)
        w_spike = 1.0
        if num_cycles >= 3:
            lo = 0 if q == 0 else (num_cycles - 3 if q == num_cycles - 1 else q - 1)
            window = discrepancies[lo : lo + 3]  # [3, 3]
            med = window.median(dim=0).values
            r_anom = _rms3(discrepancies[q] - med)
            w_spike = _redescending_huber_weight(r_anom, spike_delta, 2.0 * spike_delta)
        elif num_cycles == 2:
            other = discrepancies[1 - q]
            if _rms3(other) < 0.5 * spike_delta:
                r_anom = _rms3(discrepancies[q] - other)
                w_spike = _redescending_huber_weight(r_anom, spike_delta, 2.0 * spike_delta)
        weights[q] = w_abs * w_spike
    return weights


def _estimate_phase0_rgb_baseline(
    mu_cpu: torch.Tensor,
    centroids_cpu: torch.Tensor,
    p0_indices: list[int],
    is_p14: list[bool],
    frozen: torch.Tensor,
    cut_threshold: float,
) -> torch.Tensor:
    """Estimate native H3 VAE Phase-0 vs Phase-1..4 linear-RGB offset `[B, 3]` on CPU.

    Real MiniMax H3 Video VAEs encode 1-frame Phase-0 tokens at a consistent ~-0.045..-0.055 static-RGB
    offset relative to 4-frame Phase-1..4 tokens even when decoded pixel brightness is completely flat.
    Prefer frozen carried-prefix Phase-0 tokens when present (continuing clips); otherwise use the
    clip-wide median Phase-0 offset so native VAE encoding is preserved while excess breathing is caught.
    Note: on a fresh clip with no frozen prefix, a perfectly constant uniform Phase-0 offset across every
    cycle is treated as the native baseline rather than flicker; pass `phase0_baseline="none"` or `None`
    for synthetic zero-baseline latents where uniform Phase-0 offsets should be removed.
    """
    bsz = int(mu_cpu.shape[0])
    out = torch.zeros((bsz, 3), dtype=torch.float32)
    for b in range(bsz):
        frozen_discs: list[torch.Tensor] = []
        all_discs: list[torch.Tensor] = []
        for k in p0_indices:
            ref = _predict_phase14_baseline_1d(mu_cpu[b], centroids_cpu, k, is_p14, cut_threshold)
            if ref is not None:
                d = mu_cpu[b, k] - ref
                all_discs.append(d)
                if bool(frozen[k].item()):
                    frozen_discs.append(d)
        src = frozen_discs if frozen_discs else all_discs
        if src:
            out[b] = torch.stack(src, dim=0).median(dim=0).values
    return out


def _resolve_phase0_baseline(
    phase0_baseline: Sequence[float] | torch.Tensor | str | None,
    mu_cpu: torch.Tensor,
    centroids_cpu: torch.Tensor,
    p0_indices: list[int],
    is_p14: list[bool],
    frozen: torch.Tensor,
    cut_threshold: float,
) -> torch.Tensor | None:
    if phase0_baseline is None:
        return None
    if isinstance(phase0_baseline, str):
        key = phase0_baseline.strip().lower()
        if key in ("", "none", "off"):
            return None
        if key == "auto":
            return _estimate_phase0_rgb_baseline(mu_cpu, centroids_cpu, p0_indices, is_p14, frozen, cut_threshold)
        raise ValueError(f"{WHO}: unknown phase0_baseline {phase0_baseline!r}; expected None, 'auto', or [B, 3] tensor")
    t = torch.as_tensor(phase0_baseline, dtype=torch.float32).detach().cpu()
    if t.ndim == 1 and int(t.shape[0]) == 3:
        return t.unsqueeze(0).expand(int(mu_cpu.shape[0]), 3).clone()
    if t.ndim == 2 and tuple(t.shape) == (int(mu_cpu.shape[0]), 3):
        return t.clone()
    raise ValueError(f"{WHO}: phase0_baseline tensor must have shape [3] or [B, 3], got {tuple(t.shape)}")


def equalize_h3_phase_pulse(
    video: torch.Tensor,
    *,
    abs_offset: int = 0,
    strength: float = 1.0,
    contrast_strength: float = 0.0,
    huber_delta: float = 0.22,
    cut_threshold: float = 0.24,
    ridge_lambda: float = 0.0,
    freeze_start: bool | int = False,
    freeze_end: bool | int = False,
    frozen_mask: torch.Tensor | None = None,
    phase0_baseline: Sequence[float] | torch.Tensor | str | None = "auto",
    out_dtype: torch.dtype | None = None,
) -> torch.Tensor:
    """Notch-equalize H3's periodic 5-token `(1, 4, 4, 4, 4)` Phase-0 vs Phase-1..4 breathing pulse.

    Estimates cycle-by-cycle Phase-0 (`(abs_offset + t) % 5 == 0`) vs centroid-interpolated neighboring
    Phase-1..4 3D linear-RGB mean (and optional spatial RMS when `contrast_strength > 0`) discrepancy at
    exact physical frame centroids `(0, 2.5, 6.5, 10.5, 14.5, 17.0...)`, gates outliers via redescending
    Huber gating so genuine 1-frame camera flashes / lightning strikes and step cuts are preserved, and
    lifts strictly through H3's `(24, 3)` linear-RGB pseudoinverse (`0.0` spatial gradient blur and
    `< 1e-6` perturbation in the 21D orthogonal geometry/motion nullspace).

    Defaults to `phase0_baseline="auto"` to preserve real MiniMax H3 Video VAE native Phase-0 offsets.
    On a fresh clip with no frozen prefix, pure `"auto"` median estimation treats a perfectly constant
    uniform Phase-0 offset across every cycle as the native baseline rather than flicker; pass
    `phase0_baseline="none"` or `None` to disable baseline estimation on synthetic zero-baseline latents.
    """
    _validate_video_latent(video)
    target_dtype = video.dtype if out_dtype is None else out_dtype
    bsz, _, num_tokens, height, width = video.shape
    eff_strength = float(strength)
    eff_contrast = float(contrast_strength)
    if num_tokens <= 1 or (eff_strength <= 0.0 and eff_contrast <= 0.0) or video.numel() == 0:
        return video.clone() if target_dtype == video.dtype else video.to(dtype=target_dtype)

    is_p0 = [((int(abs_offset) + k) % 5 == 0) for k in range(num_tokens)]
    is_p14 = [not flag for flag in is_p0]
    p0_indices = [k for k, flag in enumerate(is_p0) if flag]
    if not p0_indices or not any(is_p14):
        return video.clone() if target_dtype == video.dtype else video.to(dtype=target_dtype)

    frozen = _resolve_frozen_mask(
        num_tokens, freeze_start=freeze_start, freeze_end=freeze_end, frozen_mask=frozen_mask
    )
    centroids_cpu = h3_token_frame_centroids(num_tokens, abs_offset=abs_offset, device="cpu", dtype=torch.float32)

    rgb = project_latent_to_rgb(video)  # [B, T, 3, H, W] float32 on video.device
    mu = rgb.mean(dim=(-2, -1))  # [B, T, 3]
    mu_cpu = mu.detach().cpu()

    need_contrast = eff_contrast > 0.0 and (height * width) > 1
    if need_contrast:
        centered_rgb = rgb - mu.unsqueeze(-1).unsqueeze(-1)
        rms = torch.sqrt((centered_rgb * centered_rgb).mean(dim=(-2, -1)) + 1e-10)
        log_rms_cpu = torch.log(rms.clamp_min(1e-4)).detach().cpu()
    else:
        centered_rgb = None
        log_rms_cpu = None

    num_cycles = len(p0_indices)
    delta_mu_cpu = torch.zeros((bsz, num_tokens, 3), dtype=torch.float32)
    scale_cpu = torch.ones((bsz, num_tokens, 3), dtype=torch.float32)
    modified_mask = torch.zeros((bsz, num_tokens), dtype=torch.bool)

    baseline_b0 = _resolve_phase0_baseline(
        phase0_baseline, mu_cpu, centroids_cpu, p0_indices, is_p14, frozen, cut_threshold
    )

    for b in range(bsz):
        raw_disc = torch.zeros((num_cycles, 3), dtype=torch.float32)
        valid_cycle = [False] * num_cycles
        for q, k in enumerate(p0_indices):
            ref = _predict_phase14_baseline_1d(mu_cpu[b], centroids_cpu, k, is_p14, cut_threshold)
            if ref is not None:
                disc = mu_cpu[b, k] - ref
                if baseline_b0 is not None:
                    disc = disc - baseline_b0[b]
                raw_disc[q] = disc
                valid_cycle[q] = True

        gates = _cycle_huber_gates(raw_disc, huber_delta) if eff_strength > 0.0 else torch.zeros(num_cycles)

        if need_contrast and log_rms_cpu is not None:
            raw_rms_disc = torch.zeros((num_cycles, 3), dtype=torch.float32)
            for q, k in enumerate(p0_indices):
                ref_rms = _predict_phase14_baseline_1d(
                    log_rms_cpu[b], centroids_cpu, k, is_p14, max(0.25, 1.25 * float(cut_threshold))
                )
                if ref_rms is not None:
                    raw_rms_disc[q] = log_rms_cpu[b, k] - ref_rms
            rms_gates = _cycle_huber_gates(raw_rms_disc, max(0.20, 1.25 * float(huber_delta)))
        else:
            raw_rms_disc = None
            rms_gates = None

        for q, k in enumerate(p0_indices):
            if frozen[k] or not valid_cycle[q]:
                continue
            did_change = False
            if eff_strength > 0.0 and float(gates[q].item()) > 0.0:
                d_mu = -eff_strength * float(gates[q].item()) * raw_disc[q]
                if float(d_mu.abs().max().item()) > 0.0:
                    delta_mu_cpu[b, k] = d_mu
                    did_change = True
            if need_contrast and raw_rms_disc is not None and rms_gates is not None and float(rms_gates[q].item()) > 0.0:
                d_log = -eff_contrast * float(rms_gates[q].item()) * raw_rms_disc[q]
                sc = torch.exp(d_log).clamp(0.5, 2.0)
                if float((sc - 1.0).abs().max().item()) > 1e-7:
                    scale_cpu[b, k] = sc
                    did_change = True
            modified_mask[b, k] = did_change

    if not bool(modified_mask.any().item()):
        return video.clone() if target_dtype == video.dtype else video.to(dtype=target_dtype)

    delta_mu = delta_mu_cpu.to(device=video.device, dtype=torch.float32)
    if need_contrast and centered_rgb is not None and bool((scale_cpu != 1.0).any().item()):
        scale = scale_cpu.to(device=video.device, dtype=torch.float32).unsqueeze(-1).unsqueeze(-1)
        delta_rgb_full = delta_mu.unsqueeze(-1).unsqueeze(-1) + (scale - 1.0) * centered_rgb
        dz = lift_rgb_delta_to_latent(delta_rgb_full, ridge_lambda=ridge_lambda)
    else:
        dz = lift_rgb_delta_to_latent(delta_mu, ridge_lambda=ridge_lambda)

    # Preserve untouched tokens (all Phase-1..4 tokens, gated flashes, and frozen pins) bit-exact.
    out = video.clone() if target_dtype == video.dtype else video.to(dtype=target_dtype)
    for b in range(bsz):
        mod_idx = torch.nonzero(modified_mask[b], as_tuple=False).flatten()
        if mod_idx.numel() > 0:
            mod_dev = mod_idx.to(device=video.device)
            updated = (video[b, :, mod_dev].float() + dz[b, :, mod_dev]).to(dtype=target_dtype)
            out[b, :, mod_dev] = updated
    return out


def _compute_frame_lcc_observations(
    video: torch.Tensor,
    *,
    stat: str = "mean_quantile",
    quantile_low: float = 0.15,
    quantile_high: float = 0.85,
) -> torch.Tensor:
    """Compute float32 `[B, T, 3]` frame-level `(L, C1, C2)` photometric observations on `video.device`.

    Every supported estimator satisfies shift-equivariance `T(X + c) == T(X) + c`, so adding a uniform
    frame-level shift `delta` hits the smoothed target trajectory in a single pass with zero bias.
    """
    key = str(stat).strip().lower()
    if key not in PHOTOMETRY_STATS:
        raise ValueError(f"{WHO}: stat must be one of {PHOTOMETRY_STATS}, got {stat!r}")
    q_lo = float(quantile_low)
    q_hi = float(quantile_high)
    if not (0.0 <= q_lo < q_hi <= 1.0):
        raise ValueError(f"{WHO}: quantile bounds must satisfy 0 <= low < high <= 1, got ({q_lo}, {q_hi})")

    rgb = project_latent_to_rgb(video)  # [B, T, 3, H, W]
    m_lcc = LCC_FROM_RGB.to(device=video.device, dtype=torch.float32)
    lcc = torch.einsum("btdhw,cd->btchw", rgb, m_lcc)  # [B, T, 3, H, W]
    flat = lcc.flatten(start_dim=3)  # [B, T, 3, H*W]
    n_pix = int(flat.shape[-1])

    mean_val = flat.mean(dim=-1)
    if key == "mean" or n_pix <= 1:
        return mean_val
    if key == "median":
        return flat.median(dim=-1).values
    if key == "trimean":
        qs = torch.tensor([0.25, 0.50, 0.75], device=video.device, dtype=torch.float32)
        q_vals = torch.quantile(flat, qs, dim=-1)  # [3, B, T, 3]
        return 0.25 * q_vals[0] + 0.50 * q_vals[1] + 0.25 * q_vals[2]
    # "mean_quantile": 50% mean + 25% shadow quantile (p15) + 25% highlight quantile (p85)
    qs = torch.tensor([q_lo, q_hi], device=video.device, dtype=torch.float32)
    q_vals = torch.quantile(flat, qs, dim=-1)  # [2, B, T, 3]
    return 0.50 * mean_val + 0.25 * q_vals[0] + 0.25 * q_vals[1]


def _estimate_segment_initial_slope(
    y: torch.Tensor,
    centroids: torch.Tensor,
    start_k: int,
    huber_delta: float,
) -> torch.Tensor:
    """Estimate robust initial local slope `dy/dc` (`[3]`) at `start_k` without crossing cuts or strobes."""
    total = int(y.shape[0])
    if start_k + 1 >= total:
        return torch.zeros(3, dtype=torch.float32)
    c0 = float(centroids[start_k].item())
    y0 = y[start_k]
    max_look = min(total - 1, start_k + 3)
    slopes: list[torch.Tensor] = []
    weights: list[float] = []
    for m in range(start_k + 1, max_look + 1):
        dy = y[m] - y0
        dc = max(1e-3, float(centroids[m].item()) - c0)
        # Gate out cuts or strobes inside the short lookahead window
        step_prev = float((y[m] - y[m - 1]).norm().item())
        if step_prev > float(huber_delta):
            break
        slopes.append(dy / dc)
        weights.append(dc)
    if not slopes:
        return torch.zeros(3, dtype=torch.float32)
    w_t = torch.tensor(weights, dtype=torch.float32).view(-1, 1)
    s_t = torch.stack(slopes, dim=0)
    v_est = (w_t * s_t).sum(dim=0) / w_t.sum().clamp_min(1e-6)
    max_slope = float(huber_delta) / 2.5
    return v_est.clamp(-max_slope, max_slope)


def _rts_smooth_lcc_trajectory_1b(
    y: torch.Tensor,
    centroids: torch.Tensor,
    frozen: torch.Tensor,
    *,
    obs_noise: float,
    accel_noise: float,
    level_noise: float,
    chroma_smooth_boost: float,
    huber_delta: float,
    cut_threshold: float,
) -> torch.Tensor:
    """Zero-phase 2D `[level, slope]` Forward-Kalman + Backward-RTS smoother on `[T, 3]` `(L, C1, C2)` CPU series."""
    total = int(y.shape[0])
    if total <= 1:
        return y.clone()

    eye2 = torch.eye(2, dtype=torch.float32)
    h_mat = torch.tensor([[1.0, 0.0]], dtype=torch.float32)
    r_base = torch.tensor(
        [
            max(1e-7, float(obs_noise)),
            max(1e-7, float(obs_noise) * max(0.25, float(chroma_smooth_boost))),
            max(1e-7, float(obs_noise) * max(0.25, float(chroma_smooth_boost))),
        ],
        dtype=torch.float32,
    )  # [3]
    r_pin = 1e-8
    q_acc = max(0.0, float(accel_noise))
    q_pos = max(0.0, float(level_noise))
    delta_h = max(1e-5, float(huber_delta))
    cut_hi = max(delta_h + 1e-4, float(cut_threshold))

    x_pred = torch.zeros((total, 3, 2), dtype=torch.float32)
    x_filt = torch.zeros((total, 3, 2), dtype=torch.float32)
    p_pred = torch.zeros((total, 3, 2, 2), dtype=torch.float32)
    p_filt = torch.zeros((total, 3, 2, 2), dtype=torch.float32)
    f_mats = torch.zeros((total, 2, 2), dtype=torch.float32)
    cut_mask = torch.zeros(total, dtype=torch.bool)
    strobe_keep = torch.zeros(total, dtype=torch.float32)

    def _kalman_update(
        xp: torch.Tensor,
        pp: torch.Tensor,
        obs: torch.Tensor,
        r_vec: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        xf = torch.empty_like(xp)
        pf = torch.empty_like(pp)
        for ch in range(3):
            s_val = float(pp[ch, 0, 0].item()) + float(r_vec[ch].item())
            k_gain = pp[ch, :, 0:1] / max(1e-12, s_val)  # [2, 1]
            innov_ch = float(obs[ch].item() - xp[ch, 0].item())
            xf[ch] = xp[ch] + innov_ch * k_gain.squeeze(-1)
            ikh = eye2 - k_gain @ h_mat
            pf[ch] = ikh @ pp[ch] @ ikh.T + float(r_vec[ch].item()) * (k_gain @ k_gain.T)
        return xf, pf

    def _reset_segment(k_idx: int) -> None:
        v_init = _estimate_segment_initial_slope(y, centroids, k_idx, delta_h)
        xp0 = torch.stack([y[k_idx], v_init], dim=-1)  # [3, 2]
        pp0 = torch.tensor([[1.0, 0.0], [0.0, 1e-2]], dtype=torch.float32).unsqueeze(0).repeat(3, 1, 1)
        r_vec = torch.full((3,), r_pin, dtype=torch.float32) if bool(frozen[k_idx].item()) else r_base
        xf0, pf0 = _kalman_update(xp0, pp0, y[k_idx], r_vec)
        x_pred[k_idx], p_pred[k_idx] = xp0, pp0
        x_filt[k_idx], p_filt[k_idx] = xf0, pf0

    _reset_segment(0)

    for k in range(1, total):
        dt = max(1e-3, float((centroids[k] - centroids[k - 1]).item()))
        fk = torch.tensor([[1.0, dt], [0.0, 1.0]], dtype=torch.float32)
        f_mats[k] = fk
        qk_base = q_acc * torch.tensor(
            [[(dt**3) / 3.0, (dt**2) / 2.0], [(dt**2) / 2.0, dt]], dtype=torch.float32
        ) + q_pos * torch.tensor([[dt, 0.0], [0.0, 0.0]], dtype=torch.float32)

        xp = x_filt[k - 1] @ fk.T  # [3, 2]
        pp = torch.matmul(torch.matmul(fk.unsqueeze(0), p_filt[k - 1]), fk.T.unsqueeze(0)) + qk_base.unsqueeze(0)

        nu = y[k] - xp[:, 0]
        rk = float(nu.norm().item())
        is_pinned = bool(frozen[k].item())
        r_vec = torch.full((3,), r_pin, dtype=torch.float32) if is_pinned else r_base.clone()

        if rk > delta_h and not is_pinned:
            u = min(1.0, max(0.0, (rk - delta_h) / (cut_hi - delta_h)))
            is_strobe = False
            if k + 1 < total:
                dt_next = max(1e-3, float((centroids[k + 1] - centroids[k]).item()))
                p_next_pred = xp[:, 0] + dt_next * xp[:, 1]
                d_revert = float((y[k + 1] - p_next_pred).norm().item())
                d_persist = float((y[k + 1] - y[k]).norm().item())
                if d_revert < d_persist and d_revert <= 1.25 * delta_h:
                    is_strobe = True
            if is_strobe:
                # Transient intentional strobe/flash: gate measurement noise -> inf so background
                # trajectory does not halo neighbors, while preserving token k's flash amplitude.
                w_meas = (delta_h / rk) * ((1.0 - u) ** 2)
                r_vec = r_base / max(1e-6, w_meas)
                strobe_keep[k] = u * u * (3.0 - 2.0 * u)
            elif u >= 0.999:
                # Hard persistent scene/lighting cut: Q_k -> inf decouples forward & backward RTS passes.
                cut_mask[k] = True
                _reset_segment(k)
                continue
            else:
                q_scale = 1.0 / max(1e-4, (1.0 - u) ** 2)
                pp = (
                    torch.matmul(torch.matmul(fk.unsqueeze(0), p_filt[k - 1]), fk.T.unsqueeze(0))
                    + (qk_base * q_scale).unsqueeze(0)
                )

        x_pred[k], p_pred[k] = xp, pp
        x_filt[k], p_filt[k] = _kalman_update(xp, pp, y[k], r_vec)

    # Backward Rauch-Tung-Striebel (RTS) zero-phase smoothing pass
    x_smooth = x_filt.clone()
    reg_eye = 1e-10 * eye2
    for k in range(total - 2, -1, -1):
        if bool(cut_mask[k + 1].item()):
            continue
        fk_next = f_mats[k + 1]
        for ch in range(3):
            # G_k = P_{k|k} F_{k+1}^T P_{k+1|k}^{-1}  =>  G_k^T = P_{k+1|k}^{-1} (F_{k+1} P_{k|k})
            g_t = torch.linalg.solve(p_pred[k + 1, ch] + reg_eye, fk_next @ p_filt[k, ch])
            g_k = g_t.T  # [2, 2]
            x_smooth[k, ch] = x_filt[k, ch] + g_k @ (x_smooth[k + 1, ch] - x_pred[k + 1, ch])

    p_out = x_smooth[:, :, 0]  # [T, 3]
    sw = strobe_keep.unsqueeze(-1)
    blended = (1.0 - sw) * p_out + sw * y
    if bool(frozen.any().item()):
        blended[frozen] = y[frozen]
    return blended


def rts_smooth_latent_photometry(
    video: torch.Tensor,
    *,
    abs_offset: int = 0,
    strength: float = 1.0,
    stat: str = "mean_quantile",
    quantile_low: float = 0.15,
    quantile_high: float = 0.85,
    obs_noise: float = 0.008,
    accel_noise: float = 1.5e-7,
    level_noise: float = 5.0e-6,
    chroma_smooth_boost: float = 1.5,
    huber_delta: float = 0.20,
    cut_threshold: float = 0.32,
    ridge_lambda: float = 0.0,
    freeze_start: bool | int = False,
    freeze_end: bool | int = False,
    frozen_mask: torch.Tensor | None = None,
    phase0_baseline: Sequence[float] | torch.Tensor | str | None = "auto",
    out_dtype: torch.dtype | None = None,
) -> torch.Tensor:
    """Zero-phase bidirectional Rauch-Tung-Striebel (RTS) / Robust Kalman photometric trajectory smoother.

    Runs a 2D ``[level, slope]`` continuous-time local-linear-trend Forward Kalman filter + Backward RTS
    smoother over H3's exact non-uniform ``(1, 4, 4, 4, 4)`` token frame centroids on frame-level
    ``(L, C1, C2)`` linear-RGB quantiles/means:
      - Eliminates multi-clip exposure and white-balance jitter across stitched seams with **zero temporal
        phase lag** and **zero ramp-midpoint shift** on monotone camera fades/pans (`slope != 0`).
      - Uses 3D Huber innovation gating to distinguish persistent intentional lighting cuts (`new_scene`,
        decoupling forward/backward smoothing with `G_{k-1} = 0`) from transient 1-frame strobes.
      - Enforces exact Bayesian boundary conditions + bit-exact preservation on frozen endpoint anchors.
      - Lifts spatially uniform `[B, 24, T, 1, 1]` corrections strictly through H3's `(24, 3)` linear-RGB
        pseudoinverse (`0.0` spatial gradient blur and `< 1e-6` 21D geometry/motion nullspace perturbation).
      - Defaults to `phase0_baseline="auto"` to preserve native H3 VAE Phase-0 offsets (note: on a fresh
        clip with no frozen prefix, a perfectly constant uniform Phase-0 offset across all cycles is
        treated as native baseline; pass `phase0_baseline="none"` or `None` to opt out).
    """
    _validate_video_latent(video)
    target_dtype = video.dtype if out_dtype is None else out_dtype
    bsz, _, num_tokens, _, _ = video.shape
    eff_strength = float(strength)
    if num_tokens <= 1 or eff_strength <= 0.0 or video.numel() == 0:
        return video.clone() if target_dtype == video.dtype else video.to(dtype=target_dtype)

    frozen = _resolve_frozen_mask(
        num_tokens, freeze_start=freeze_start, freeze_end=freeze_end, frozen_mask=frozen_mask
    )
    if bool(frozen.all().item()):
        return video.clone() if target_dtype == video.dtype else video.to(dtype=target_dtype)

    obs_lcc = _compute_frame_lcc_observations(
        video, stat=stat, quantile_low=quantile_low, quantile_high=quantile_high
    )  # [B, T, 3] float32
    obs_cpu = obs_lcc.detach().cpu()
    centroids_cpu = h3_token_frame_centroids(num_tokens, abs_offset=abs_offset, device="cpu", dtype=torch.float32)

    obs_for_rts = obs_cpu
    if phase0_baseline is not None:
        is_p0 = [((int(abs_offset) + k) % 5 == 0) for k in range(num_tokens)]
        is_p14 = [not flag for flag in is_p0]
        p0_indices = [k for k, flag in enumerate(is_p0) if flag]
        if p0_indices and any(is_p14):
            if isinstance(phase0_baseline, str) and phase0_baseline.strip().lower() == "auto":
                # Measure Phase-0 offset directly in the same LCC observation space so RTS sees a continuous curve.
                b0_lcc = _estimate_phase0_rgb_baseline(obs_cpu, centroids_cpu, p0_indices, is_p14, frozen, cut_threshold)
            else:
                b0_rgb = _resolve_phase0_baseline(
                    phase0_baseline,
                    torch.einsum("btc,dc->btd", obs_cpu, RGB_FROM_LCC),
                    centroids_cpu,
                    p0_indices,
                    is_p14,
                    frozen,
                    cut_threshold,
                )
                b0_lcc = torch.einsum("bd,cd->bc", b0_rgb, LCC_FROM_RGB) if b0_rgb is not None else None
            if b0_lcc is not None:
                obs_for_rts = obs_cpu.clone()
                p0_t = torch.tensor(p0_indices, dtype=torch.long)
                obs_for_rts[:, p0_t, :] = obs_for_rts[:, p0_t, :] - b0_lcc.unsqueeze(1)

    delta_lcc_cpu = torch.zeros_like(obs_cpu)
    for b in range(bsz):
        smoothed_b = _rts_smooth_lcc_trajectory_1b(
            obs_for_rts[b],
            centroids_cpu,
            frozen,
            obs_noise=obs_noise,
            accel_noise=accel_noise,
            level_noise=level_noise,
            chroma_smooth_boost=chroma_smooth_boost,
            huber_delta=huber_delta,
            cut_threshold=cut_threshold,
        )
        delta_lcc_cpu[b] = eff_strength * (smoothed_b - obs_for_rts[b])
        if bool(frozen.any().item()):
            delta_lcc_cpu[b, frozen] = 0.0

    active_tokens = ~frozen
    if not bool((delta_lcc_cpu[:, active_tokens].abs() > 0.0).any().item()):
        return video.clone() if target_dtype == video.dtype else video.to(dtype=target_dtype)

    delta_rgb_cpu = torch.einsum("btc,dc->btd", delta_lcc_cpu, RGB_FROM_LCC)  # [B, T, 3]
    delta_rgb = delta_rgb_cpu.to(device=video.device, dtype=torch.float32)
    dz = lift_rgb_delta_to_latent(delta_rgb, ridge_lambda=ridge_lambda)  # [B, 24, T, 1, 1]

    if not bool(frozen.any().item()):
        return (video.float() + dz).to(dtype=target_dtype)

    # Keep frozen anchor tokens 100% bit-exact even under low-precision bf16/fp16 output dtypes.
    out = video.clone() if target_dtype == video.dtype else video.to(dtype=target_dtype)
    free_idx = torch.nonzero(active_tokens, as_tuple=False).flatten().to(device=video.device)
    if free_idx.numel() > 0:
        out[:, :, free_idx] = (video[:, :, free_idx].float() + dz[:, :, free_idx]).to(dtype=target_dtype)
    return out


def deflicker_h3_latent(
    latent_or_video: Any,
    *,
    phase_pulse: bool = True,
    rts_photometry: bool = True,
    abs_offset: int = 0,
    strength: float = 1.0,
    contrast_strength: float = 0.0,
    stat: str = "mean_quantile",
    huber_delta: float | None = None,
    cut_threshold: float | None = None,
    ridge_lambda: float = 0.0,
    obs_noise: float = 0.008,
    accel_noise: float = 1.5e-7,
    freeze_start: bool | int = False,
    freeze_end: bool | int = False,
    frozen_mask: torch.Tensor | None = None,
    phase0_baseline: Sequence[float] | torch.Tensor | str | None = "auto",
    out_dtype: torch.dtype | None = None,
) -> Any:
    """Apply 5-token phase-pulse notch equalization followed by zero-phase RTS photometric smoothing.

    Accepts a 5D video tensor `[B, 24, T, H, W]`, a ComfyUI `NestedTensor((video, audio))`, or a latent
    dict `{"samples": NestedTensor((video, audio)), ...}` (leaving audio latents and metadata untouched).
    Defaults to `phase0_baseline="auto"` so native MiniMax H3 VAE Phase-0 offsets are preserved (on a
    fresh clip with no frozen prefix, a perfectly constant uniform Phase-0 offset across every cycle is
    treated as native baseline rather than flicker; pass `phase0_baseline="none"` or `None` to opt out).
    """
    if isinstance(latent_or_video, torch.Tensor):
        z = latent_or_video
        orig_dtype = z.dtype if out_dtype is None else out_dtype
        if not phase_pulse and not rts_photometry:
            return z.clone() if orig_dtype == z.dtype else z.to(dtype=orig_dtype)
        # Keep intermediate stage in float32 when chaining both filters so bf16/fp16 only rounds once!
        work_dtype = torch.float32 if (phase_pulse and rts_photometry) else orig_dtype
        cur = z
        if phase_pulse:
            p_kwargs: dict[str, Any] = dict(
                abs_offset=abs_offset,
                strength=strength,
                contrast_strength=contrast_strength,
                ridge_lambda=ridge_lambda,
                freeze_start=freeze_start,
                freeze_end=freeze_end,
                frozen_mask=frozen_mask,
                phase0_baseline=phase0_baseline,
                out_dtype=work_dtype,
            )
            if huber_delta is not None:
                p_kwargs["huber_delta"] = huber_delta
            if cut_threshold is not None:
                p_kwargs["cut_threshold"] = cut_threshold
            cur = equalize_h3_phase_pulse(cur, **p_kwargs)
        if rts_photometry:
            r_kwargs: dict[str, Any] = dict(
                abs_offset=abs_offset,
                strength=strength,
                stat=stat,
                obs_noise=obs_noise,
                accel_noise=accel_noise,
                ridge_lambda=ridge_lambda,
                freeze_start=freeze_start,
                freeze_end=freeze_end,
                frozen_mask=frozen_mask,
                phase0_baseline=phase0_baseline,
                out_dtype=orig_dtype,
            )
            if huber_delta is not None:
                r_kwargs["huber_delta"] = huber_delta
            if cut_threshold is not None:
                r_kwargs["cut_threshold"] = cut_threshold
            # Keep untouched frozen tokens bit-exact relative to original input z (not intermediate fp32 cast)
            cur_rts = rts_smooth_latent_photometry(cur, **r_kwargs)
            frozen = _resolve_frozen_mask(
                int(z.shape[2]), freeze_start=freeze_start, freeze_end=freeze_end, frozen_mask=frozen_mask
            )
            if bool(frozen.any().item()) and orig_dtype == z.dtype:
                pin_idx = torch.nonzero(frozen, as_tuple=False).flatten().to(device=z.device)
                cur_rts[:, :, pin_idx] = z[:, :, pin_idx]
            cur = cur_rts
        return cur

    if getattr(latent_or_video, "is_nested", False) and len(latent_or_video.tensors) == 2:
        import comfy.nested_tensor

        video, audio = latent_or_video.tensors
        new_video = deflicker_h3_latent(
            video,
            phase_pulse=phase_pulse,
            rts_photometry=rts_photometry,
            abs_offset=abs_offset,
            strength=strength,
            contrast_strength=contrast_strength,
            stat=stat,
            huber_delta=huber_delta,
            cut_threshold=cut_threshold,
            ridge_lambda=ridge_lambda,
            obs_noise=obs_noise,
            accel_noise=accel_noise,
            freeze_start=freeze_start,
            freeze_end=freeze_end,
            frozen_mask=frozen_mask,
            phase0_baseline=phase0_baseline,
            out_dtype=out_dtype,
        )
        return comfy.nested_tensor.NestedTensor((new_video, audio.clone()))

    if isinstance(latent_or_video, dict) and "samples" in latent_or_video:
        out_dict = copy.copy(latent_or_video)
        out_dict["samples"] = deflicker_h3_latent(
            latent_or_video["samples"],
            phase_pulse=phase_pulse,
            rts_photometry=rts_photometry,
            abs_offset=abs_offset,
            strength=strength,
            contrast_strength=contrast_strength,
            stat=stat,
            huber_delta=huber_delta,
            cut_threshold=cut_threshold,
            ridge_lambda=ridge_lambda,
            obs_noise=obs_noise,
            accel_noise=accel_noise,
            freeze_start=freeze_start,
            freeze_end=freeze_end,
            frozen_mask=frozen_mask,
            phase0_baseline=phase0_baseline,
            out_dtype=out_dtype,
        )
        return out_dict

    raise ValueError(
        f"{WHO}: expected a 5D video tensor [B, 24, T, H, W], an H3 NestedTensor, or a latent dict with 'samples'"
    )
