"""Post-render sequence continuity color matching and ITU-R BS.1770-4 / EBU R128 loudness mastering.

Pure Python / NumPy / PyTorch / PyAV implementation with zero extra third-party dependencies:
1. Scene-aware CIELAB (`L*`, `a*`, `b*`) monotone PCHIP quantile + Reinhard exposure/chroma matching
   with temporal-ramp boundary grading (`color_match`: `"off"` | `"scene_lock"` | `"seam_grade"`).
   Respects `new_scene=True` (and `plate_changes`) scene boundaries so intentional scene palette cuts
   (e.g. day -> night) are never flattened.
2. ITU-R BS.1770-4 / EBU R128 K-weighted gated integrated loudness measurement (`400 ms` blocks,
   `75%` overlap, `-70 LKFS` absolute gate, `-10 LU` relative gate), 4x polyphase FIR true-peak
   detection, soft-knee lookahead `-1.0 dBTP` true-peak ceiling limiting, optional per-clip loudness
   leveling (`balance_clips`), and `2-5 ms` raised-cosine boundary micro-declick + DC-offset removal
   across raw unbridged cuts (`declick_seams`).
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any

import av
import numpy as np
import torch

from .timing import sample_at_frame

COLOR_MATCH_MODES: tuple[str, ...] = ("off", "scene_lock", "seam_grade")
LOUDNESS_PRESETS: dict[str, float | None] = {
    "off": None,
    "streaming_-14lufs": -14.0,
    "broadcast_-23lufs": -23.0,
    "cinema_-27lufs": -27.0,
}
DEFAULT_OPTIONS: dict[str, Any] = {
    "color_match": "off",
    "loudness_preset": "off",
    "declick_seams": False,
    "balance_clips": False,
}

# Exact IEC 61966-2-1 sRGB <-> CIE 1931 XYZ (D65) matrices matching h3_continuity/check_frames.py.
_SRGB_TO_XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ],
    dtype=np.float64,
)
_XYZ_TO_SRGB = np.linalg.inv(_SRGB_TO_XYZ)
_D65_WHITE = np.array([0.95047, 1.0, 1.08883], dtype=np.float64)
_LAB_DELTA = 6.0 / 29.0
_LAB_DELTA2 = _LAB_DELTA * _LAB_DELTA
_LAB_DELTA3 = _LAB_DELTA2 * _LAB_DELTA
_LUMA_BT709 = np.array([0.2126729, 0.7151522, 0.0721750], dtype=np.float32)

_LUT_SIZE = 1024
_QUANTILES = np.array([0.02, 0.10, 0.25, 0.50, 0.75, 0.90, 0.98], dtype=np.float64)

# ITU-R BS.1770-4 Stage 2 48 kHz denominator scale factor (absorbs Table 1 passband normalization across sample rates).
_RLB_F0 = 38.13547087602444
_RLB_Q = 0.5003270373238773
_RLB_K_48K = math.tan(math.pi * _RLB_F0 / 48000.0)
_RLB_A0_48K = 1.0 + _RLB_K_48K / _RLB_Q + _RLB_K_48K * _RLB_K_48K

_BIQUAD_BLOCK = 2048
_BIQUAD_CACHE: dict[tuple[float, float], tuple[np.ndarray, np.ndarray, np.ndarray]] = {}


# ---------------------------------------------------------------------------
# Options validation & cache fingerprinting
# ---------------------------------------------------------------------------

def normalize_options(
    options: dict[str, Any] | None = None,
    *,
    color_match: str | None = None,
    loudness_preset: str | None = None,
    declick_seams: bool | None = None,
    balance_clips: bool | None = None,
) -> dict[str, Any]:
    """Validate and canonicalize mastering options."""
    raw = options if isinstance(options, dict) else {}
    cm = raw.get("color_match", "off") if color_match is None else color_match
    lp = raw.get("loudness_preset", "off") if loudness_preset is None else loudness_preset
    ds = raw.get("declick_seams", False) if declick_seams is None else declick_seams
    bc = raw.get("balance_clips", False) if balance_clips is None else balance_clips

    if cm is None:
        cm = "off"
    if lp is None:
        lp = "off"
    if ds is None:
        ds = False
    if bc is None:
        bc = False

    if not isinstance(cm, str) or cm not in COLOR_MATCH_MODES:
        raise ValueError(
            f"H3 Timeline: color_match must be one of {', '.join(repr(m) for m in COLOR_MATCH_MODES)}"
        )
    if isinstance(lp, str):
        lp_norm = lp.strip().lower()
        if lp_norm in (
            "streaming_14", "podcast_16", "broadcast_24", "custom",
            "none", "disabled", "-14", "-14_lufs", "youtube", "streaming",
            "-16", "-16_lufs", "podcast", "mobile", "-24", "-24_lufs",
            "broadcast", "ebu_r128", "r128",
        ):
            # Handled by delivery.py loudness normalization to avoid double normalization.
            lp = "off"
    if not isinstance(lp, str) or lp not in LOUDNESS_PRESETS:
        raise ValueError(
            f"H3 Timeline: loudness_preset must be one of {', '.join(repr(p) for p in LOUDNESS_PRESETS)}"
        )
    if not isinstance(ds, bool):
        raise ValueError("H3 Timeline: declick_seams must be a boolean")
    if not isinstance(bc, bool):
        raise ValueError("H3 Timeline: balance_clips must be a boolean")

    return {
        "color_match": cm,
        "loudness_preset": lp,
        "declick_seams": bool(ds),
        "balance_clips": bool(bc),
    }


def has_explicit_options(payload: dict[str, Any] | None) -> bool:
    """Return True when `payload` explicitly includes any sequence-mastering field."""
    if not isinstance(payload, dict):
        return False
    return any(k in payload for k in ("color_match", "loudness_preset", "declick_seams", "balance_clips"))


def is_video_active(options: dict[str, Any] | None) -> bool:
    opts = normalize_options(options)
    return opts["color_match"] != "off"


def is_audio_active(options: dict[str, Any] | None) -> bool:
    opts = normalize_options(options)
    return bool(opts["loudness_preset"] != "off" or opts["declick_seams"] or opts["balance_clips"])


def is_active(options: dict[str, Any] | None) -> bool:
    opts = normalize_options(options)
    return opts != DEFAULT_OPTIONS


def options_match(recorded: dict[str, Any] | None, requested: dict[str, Any] | None) -> bool:
    """When `requested is None` (read-only status poll), any saved record matches; otherwise options must match."""
    if requested is None:
        return True
    return normalize_options(recorded) == normalize_options(requested)


def grade_fingerprint(
    timeline: Any = None,
    *,
    window_grades: list[dict[str, Any] | None] | None = None,
    look_lut: dict[str, Any] | str | None = None,
    lut_dir: Any = None,
) -> str | None:
    """Return a deterministic SHA-1 digest of active primary color grades and referenced `.cube` LUT hashes, or None."""
    from . import clip_edits, lut as lut_mod

    active_grades: list[tuple[str, dict[str, Any]]] = []
    lut_names: set[str] = set()

    if timeline is not None:
        boxes = getattr(timeline, "boxes", None) or []
        grades = getattr(timeline, "color_grade", None) or []
        for idx, box in enumerate(boxes):
            g = grades[idx] if idx < len(grades) else None
            if clip_edits.is_color_grade_active(g):
                active_grades.append((str(getattr(box, "id", idx)), g))
                if isinstance(g.get("lut_name"), str) and g["lut_name"]:
                    lut_names.add(g["lut_name"])
        if look_lut is None:
            look_lut = getattr(timeline, "look_lut", None)
    elif window_grades is not None:
        for idx, g in enumerate(window_grades):
            if clip_edits.is_color_grade_active(g):
                active_grades.append((str(idx), g))
                if isinstance(g.get("lut_name"), str) and g["lut_name"]:
                    lut_names.add(g["lut_name"])

    norm_look = clip_edits.normalize_look_lut(look_lut) if look_lut is not None else None
    has_look = clip_edits.is_look_lut_active(norm_look)
    if has_look and norm_look is not None:
        lut_names.add(norm_look["lut_name"])

    if not active_grades and not has_look:
        return None

    lut_hashes: dict[str, str] = {}
    resolved_dir = lut_mod.resolve_lut_directory(lut_dir)
    for name in sorted(lut_names):
        try:
            loaded = lut_mod.load_lut_from_dir(resolved_dir, name)
            lut_hashes[name] = loaded.sha256
        except (FileNotFoundError, ValueError, OSError):
            lut_hashes[name] = "missing"

    payload = {
        "grades": active_grades,
        "look_lut": norm_look if has_look else None,
        "lut_hashes": lut_hashes,
    }
    return hashlib.sha1(json.dumps(["color-grade-1", payload], sort_keys=True).encode("utf-8")).hexdigest()


def cache_tag(
    base_sources: str,
    options: dict[str, Any] | None = None,
    *,
    timeline: Any = None,
    color_grade_hash: str | None = None,
    lut_dir: Any = None,
) -> str:
    """Return `base_sources` when mastering and grading are off, else a deterministic SHA-1 combining sources, mastering, and active grades/LUTs."""
    opts = normalize_options(options)
    g_hash = color_grade_hash
    if g_hash is None and isinstance(options, dict) and isinstance(options.get("color_grade_hash"), str):
        g_hash = options["color_grade_hash"] or None
    if g_hash is None and timeline is not None:
        g_hash = grade_fingerprint(timeline, lut_dir=lut_dir)
    if opts == DEFAULT_OPTIONS and not g_hash:
        return base_sources
    if g_hash:
        return hashlib.sha1(
            json.dumps(["sequence-mastering-2", base_sources, opts, g_hash], sort_keys=True).encode("utf-8")
        ).hexdigest()
    return hashlib.sha1(
        json.dumps(["sequence-mastering-1", base_sources, opts], sort_keys=True).encode("utf-8")
    ).hexdigest()


# ---------------------------------------------------------------------------
# D65 CIELAB color science & monotone PCHIP quantile / Reinhard grading
# ---------------------------------------------------------------------------

def _srgb_to_linear_np(rgb: np.ndarray) -> np.ndarray:
    v = np.clip(np.asarray(rgb, dtype=np.float32), 0.0, 1.0)
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** np.float32(2.4))


def _linear_to_srgb_np(linear: np.ndarray) -> np.ndarray:
    v = np.clip(linear, 0.0, 1.0)
    out = np.where(v <= 0.0031308, v * 12.92, 1.055 * (np.maximum(v, 0.0) ** np.float32(1.0 / 2.4)) - 0.055)
    return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)


def _soft_gamut_compress_linear(linear: np.ndarray) -> np.ndarray:
    """Constant-luminance soft-shoulder chroma compression into `[0, 1]^3`.

    Leaves in-gamut pixels (`[0.0, 0.985]^3`) exact while preventing single-channel hard-clipping hue twists
    when a large exposure/white-balance correction pushes saturated colors near the sRGB gamut boundary.
    """
    y = np.clip(
        linear[..., 0] * _LUMA_BT709[0] + linear[..., 1] * _LUMA_BT709[1] + linear[..., 2] * _LUMA_BT709[2],
        0.0,
        1.0,
    )[..., None]
    d = linear - y
    eps = np.float32(1e-7)

    # Maximum ray factor alpha_max >= 0 such that y + alpha * d stays inside [0, 1]^3.
    alpha_low = np.where(d < -eps, -y / np.minimum(d, -eps), np.float32(1e6))
    alpha_high = np.where(d > eps, (1.0 - y) / np.maximum(d, eps), np.float32(1e6))
    alpha_max = np.minimum(alpha_low, alpha_high).min(axis=-1, keepdims=True)
    alpha_max = np.maximum(alpha_max, np.float32(0.0))

    # For rays needing compression (1.0 > 0.96 * alpha_max), apply a C1 soft-knee shoulder capped at alpha_max.
    knee = np.float32(0.96) * alpha_max
    need = (alpha_max < np.float32(1.0416667)) & (np.abs(d).max(axis=-1, keepdims=True) > eps)
    headroom = np.maximum(alpha_max - knee, eps)
    excess = np.maximum(np.float32(1.0) - knee, np.float32(0.0))
    compressed = knee + headroom * (np.float32(1.0) - np.exp(-excess / headroom))
    alpha = np.where(need & (np.float32(1.0) > knee), np.minimum(compressed, alpha_max), np.float32(1.0))
    return np.clip(y + alpha * d, 0.0, 1.0)


def srgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """Convert float `[..., 3]` sRGB (`[0, 1]`) or uint8 (`[0, 255]`) to D65 CIELAB (`L* in [0, 100]`, `a*`, `b*`)."""
    arr = np.asarray(rgb)
    if arr.dtype == np.uint8:
        arr_f = arr.astype(np.float32) / np.float32(255.0)
    else:
        arr_f = arr.astype(np.float32, copy=False)
    linear = _srgb_to_linear_np(arr_f)
    m = (_SRGB_TO_XYZ / _D65_WHITE[:, None]).T.astype(np.float32)
    xyz = linear @ m
    f = np.where(
        xyz > np.float32(_LAB_DELTA3),
        np.cbrt(np.maximum(xyz, np.float32(0.0))),
        xyz * np.float32(1.0 / (3.0 * _LAB_DELTA2)) + np.float32(4.0 / 29.0),
    )
    l_star = np.float32(116.0) * f[..., 1] - np.float32(16.0)
    a_star = np.float32(500.0) * (f[..., 0] - f[..., 1])
    b_star = np.float32(200.0) * (f[..., 1] - f[..., 2])
    return np.stack((l_star, a_star, b_star), axis=-1)


def lab_to_srgb(lab: np.ndarray, *, soft_gamut: bool = True) -> np.ndarray:
    """Convert D65 CIELAB `[..., 3]` back to float32 sRGB in `[0, 1]`."""
    arr = np.asarray(lab, dtype=np.float32)
    l_star = np.clip(arr[..., 0], np.float32(0.0), np.float32(100.0))
    a_star = arr[..., 1]
    b_star = arr[..., 2]

    fy = (l_star + np.float32(16.0)) * np.float32(1.0 / 116.0)
    fx = fy + a_star * np.float32(1.0 / 500.0)
    fz = fy - b_star * np.float32(1.0 / 200.0)
    f = np.stack((fx, fy, fz), axis=-1)
    xyz_n = np.where(
        f > np.float32(_LAB_DELTA),
        f * f * f,
        np.float32(3.0 * _LAB_DELTA2) * (f - np.float32(4.0 / 29.0)),
    )
    xyz = np.maximum(xyz_n, np.float32(0.0)) * _D65_WHITE.astype(np.float32)
    linear = xyz @ _XYZ_TO_SRGB.T.astype(np.float32)
    if soft_gamut:
        linear = _soft_gamut_compress_linear(linear)
    else:
        linear = np.clip(linear, np.float32(0.0), np.float32(1.0))
    return _linear_to_srgb_np(linear)


def delta_e_cie76(lab_a: np.ndarray, lab_b: np.ndarray) -> float:
    """Euclidean CIE76 color difference `Delta E*_ab` between two CIELAB vectors or arrays."""
    diff = np.asarray(lab_a, dtype=np.float64) - np.asarray(lab_b, dtype=np.float64)
    return float(np.linalg.norm(diff, axis=-1).mean())


def _pchip_evaluate(xk: np.ndarray, yk: np.ndarray, x_eval: np.ndarray) -> np.ndarray:
    """Fritsch-Carlson monotone piecewise cubic Hermite interpolation (PCHIP) on strictly increasing `xk`."""
    n = len(xk)
    if n < 2:
        return np.full_like(x_eval, float(yk[0]) if n == 1 else 0.0, dtype=np.float64)
    h = np.diff(xk)
    delta = np.diff(yk) / h
    if n == 2:
        return yk[0] + delta[0] * (x_eval - xk[0])

    d = np.zeros(n, dtype=np.float64)
    for i in range(1, n - 1):
        if delta[i - 1] > 0.0 and delta[i] > 0.0:
            w1 = 2.0 * h[i] + h[i - 1]
            w2 = h[i] + 2.0 * h[i - 1]
            d[i] = (w1 + w2) / (w1 / delta[i - 1] + w2 / delta[i])
        else:
            d[i] = 0.0

    # Non-centered shape-preserving three-point endpoint derivatives.
    d0 = ((2.0 * h[0] + h[1]) * delta[0] - h[0] * delta[1]) / (h[0] + h[1])
    if d0 * delta[0] <= 0.0:
        d0 = 0.0
    elif delta[0] * delta[1] < 0.0 and abs(d0) > abs(3.0 * delta[0]):
        d0 = 3.0 * delta[0]
    d[0] = d0

    dn = ((2.0 * h[-1] + h[-2]) * delta[-1] - h[-1] * delta[-2]) / (h[-1] + h[-2])
    if dn * delta[-1] <= 0.0:
        dn = 0.0
    elif delta[-1] * delta[-2] < 0.0 and abs(dn) > abs(3.0 * delta[-1]):
        dn = 3.0 * delta[-1]
    d[-1] = dn

    idx = np.clip(np.searchsorted(xk, x_eval, side="right") - 1, 0, n - 2)
    t = (x_eval - xk[idx]) / h[idx]
    t2 = t * t
    t3 = t2 * t
    h00 = 2.0 * t3 - 3.0 * t2 + 1.0
    h10 = t3 - 2.0 * t2 + t
    h01 = -2.0 * t3 + 3.0 * t2
    h11 = t3 - t2
    return h00 * yk[idx] + h10 * h[idx] * d[idx] + h01 * yk[idx + 1] + h11 * h[idx] * d[idx + 1]


def fit_monotone_pchip_lut(
    src_l: np.ndarray,
    ref_l: np.ndarray,
    *,
    lut_size: int = _LUT_SIZE,
    min_slope: float = 0.35,
    max_slope: float = 2.60,
) -> np.ndarray:
    """Fit a C1-smooth, strictly monotone float32 LUT over `L* in [0, 100]` matching black floor, midtones, and white."""
    grid = np.linspace(0.0, 100.0, lut_size, dtype=np.float64)
    s = np.asarray(src_l, dtype=np.float64).ravel()
    r = np.asarray(ref_l, dtype=np.float64).ravel()
    if s.size == 0 or r.size == 0:
        return grid.astype(np.float32)

    mu_s, std_s = float(s.mean()), float(s.std())
    mu_r, std_r = float(r.mean()), float(r.std())

    # Reinhard moment curve serves as smooth fallback / regularizer for low-contrast or flat shots.
    var_weight = (std_s * std_s) / (std_s * std_s + 9.0)
    raw_gain = std_r / max(std_s, 1.5)
    gain = 1.0 + var_weight * (float(np.clip(raw_gain, 0.55, 1.85)) - 1.0)
    reinhard_curve = mu_r + gain * (grid - mu_s)
    # Softly roll off Reinhard curve into [0, 100] so extreme shifts never hard-clip or flatten midtones.
    reinhard_curve = _soft_clamp_l_curve(reinhard_curve)

    xq = np.quantile(s, _QUANTILES)
    yq = np.quantile(r, _QUANTILES)
    spread = float(xq[-1] - xq[0])
    if spread < 4.0:
        return reinhard_curve.astype(np.float32)

    # Deduplicate / enforce minimum knot spacing on source L* quantiles while keeping target L* non-decreasing.
    # Preserve low-key shadow knots (e.g. q=0.25 at L*~2-4) instead of discarding them when q=0.02 sits near 0.
    min_dx = 0.75
    knots_x: list[float] = []
    knots_y: list[float] = []
    for idx_q, (xv, yv) in enumerate(zip(xq, yq)):
        xf = float(np.clip(xv, 0.25, 99.5))
        yf = float(np.clip(yv, 0.0, 100.0))
        if knots_x and xf - knots_x[-1] < min_dx:
            # Prefer interior quantiles (q=0.10..0.90) over a clipped extreme black/white endpoint.
            if idx_q < len(xq) - 1 and len(knots_x) == 1 and knots_x[0] <= 0.5:
                knots_x[0] = xf
                knots_y[0] = yf
            continue
        if knots_y:
            dx = xf - knots_x[-1]
            yf = float(np.clip(yf, knots_y[-1] + min_slope * dx, knots_y[-1] + max_slope * dx))
        knots_x.append(xf)
        knots_y.append(yf)

    if len(knots_x) < 2:
        return reinhard_curve.astype(np.float32)

    # Adaptive black-floor & highlight endpoints allowing lifted/crushed black floors without steep edge kinks.
    y_zero = float(np.clip(knots_y[0] - 1.20 * knots_x[0], 0.0, 22.0))
    y_zero = min(y_zero, max(0.0, knots_y[0] - min_slope * knots_x[0]))
    rem_x = 100.0 - knots_x[-1]
    y_hundred = float(np.clip(knots_y[-1] + 1.20 * rem_x, 78.0, 100.0))
    y_hundred = max(y_hundred, min(100.0, knots_y[-1] + min_slope * rem_x))

    xk = np.array([0.0, *knots_x, 100.0], dtype=np.float64)
    yk = np.array([y_zero, *knots_y, y_hundred], dtype=np.float64)

    # Enforce strict monotonicity across full knot vector.
    for i in range(1, len(yk)):
        dx = max(1e-3, xk[i] - xk[i - 1])
        yk[i] = max(yk[i], yk[i - 1] + 0.15 * dx)
    if yk[-1] > 100.0:
        # Compress smoothly into <= 100 while maintaining strict positive differences.
        span = yk[-1] - yk[0]
        if span > 1e-6:
            yk = yk[0] + (yk - yk[0]) * (min(100.0, y_hundred) - yk[0]) / span

    pchip_curve = _pchip_evaluate(xk, yk, grid)
    # Blend PCHIP quantile curve with Reinhard curve proportionally to quantile spread so medium-variance clips stay silky.
    q_weight = float(np.clip((spread - 4.0) / 14.0, 0.0, 1.0)) * 0.88
    blended = q_weight * pchip_curve + (1.0 - q_weight) * reinhard_curve
    blended = np.clip(blended, 0.0, 100.0)
    # Guarantee strict monotone non-decreasing LUT entries.
    blended = np.maximum.accumulate(blended)
    return blended.astype(np.float32)


def _soft_clamp_l_curve(curve: np.ndarray, knee: float = 6.0) -> np.ndarray:
    """Smoothly roll off an unbounded `L*` curve into `[0, 100]` while preserving monotonicity."""
    out = np.asarray(curve, dtype=np.float64).copy()
    low_mask = out < knee
    if np.any(low_mask):
        out[low_mask] = knee * np.exp((out[low_mask] - knee) / knee)
    high_thresh = 100.0 - knee
    high_mask = out > high_thresh
    if np.any(high_mask):
        out[high_mask] = 100.0 - knee * np.exp(-(out[high_mask] - high_thresh) / knee)
    return np.maximum.accumulate(np.clip(out, 0.0, 100.0))


def _eval_l_lut(l_plane: np.ndarray, lut: np.ndarray) -> np.ndarray:
    """Evaluate 1D float32 `lut` on `l_plane` (`[0, 100]`) via exact float32 linear interpolation (zero banding)."""
    n_minus_1 = np.float32(len(lut) - 1)
    pos = np.clip(l_plane, np.float32(0.0), np.float32(100.0)) * (n_minus_1 * np.float32(0.01))
    idx0 = np.minimum(pos.astype(np.int32), len(lut) - 2)
    frac = pos - idx0.astype(np.float32)
    return lut[idx0] + frac * (lut[idx0 + 1] - lut[idx0])


def _chroma_stats(lab_pixels: np.ndarray) -> tuple[float, float, float, float]:
    """Robust midtone-weighted `(mu_a, std_a, mu_b, std_b)` avoiding pure black/white clipping bias."""
    flat = np.asarray(lab_pixels, dtype=np.float64).reshape(-1, 3)
    if flat.shape[0] == 0:
        return 0.0, 1.0, 0.0, 1.0
    mid = (flat[:, 0] >= 3.0) & (flat[:, 0] <= 97.0)
    use = flat[mid] if int(mid.sum()) >= max(32, flat.shape[0] // 20) else flat
    a_vals = use[:, 1]
    b_vals = use[:, 2]
    return float(a_vals.mean()), float(a_vals.std()), float(b_vals.mean()), float(b_vals.std())


@dataclass
class ClipColorGrader:
    """Per-clip CIELAB monotone luminance + Reinhard chrominance + temporal boundary ramp grader."""

    is_identity: bool = True
    l_lut: np.ndarray | None = None
    src_mu_a: float = 0.0
    src_mu_b: float = 0.0
    ref_mu_a: float = 0.0
    ref_mu_b: float = 0.0
    scale_a: float = 1.0
    scale_b: float = 1.0
    # Optional temporal blend envelope (for seam_grade: blends graded -> identity across clip)
    temporal_decay_floor: float = 1.0
    # Optional incoming boundary residual delta (dL, da, db) ramped out over `boundary_ramp_frames`
    boundary_delta_lab: tuple[float, float, float] = (0.0, 0.0, 0.0)
    boundary_ramp_frames: int = 0
    # Optional user primary color grade and `.cube` LUTs (evaluated after automatic color_match)
    primary_grade: dict[str, Any] | None = None
    clip_lut: Any = None
    look_lut: Any = None
    look_lut_intensity: float = 1.0
    lut_interpolation: str = "trilinear"

    @property
    def has_user_grade(self) -> bool:
        return self.primary_grade is not None or self.clip_lut is not None or self.look_lut is not None

    @property
    def has_any_grade(self) -> bool:
        return not self.is_identity or self.boundary_ramp_frames > 0 or self.has_user_grade

    @classmethod
    def identity(cls) -> "ClipColorGrader":
        return cls(is_identity=True)

    @classmethod
    def fit(
        cls,
        src_lab: np.ndarray,
        ref_lab: np.ndarray,
        *,
        temporal_decay_floor: float = 1.0,
    ) -> "ClipColorGrader":
        s = np.asarray(src_lab, dtype=np.float32).reshape(-1, 3)
        r = np.asarray(ref_lab, dtype=np.float32).reshape(-1, 3)
        if s.shape[0] == 0 or r.shape[0] == 0:
            return cls.identity()
        lut = fit_monotone_pchip_lut(s[:, 0], r[:, 0])
        s_ma, s_sa, s_mb, s_sb = _chroma_stats(s)
        r_ma, r_sa, r_mb, r_sb = _chroma_stats(r)

        wa = (s_sa * s_sa) / (s_sa * s_sa + 4.0)
        wb = (s_sb * s_sb) / (s_sb * s_sb + 4.0)
        scale_a = 1.0 + wa * (float(np.clip(r_sa / max(s_sa, 1.25), 0.60, 1.50)) - 1.0)
        scale_b = 1.0 + wb * (float(np.clip(r_sb / max(s_sb, 1.25), 0.60, 1.50)) - 1.0)

        id_grid = np.linspace(0.0, 100.0, len(lut), dtype=np.float32)
        if (
            float(np.max(np.abs(lut - id_grid))) < 0.15
            and abs(r_ma - s_ma) < 0.15
            and abs(r_mb - s_mb) < 0.15
            and abs(scale_a - 1.0) < 0.02
            and abs(scale_b - 1.0) < 0.02
        ):
            return cls.identity()

        return cls(
            is_identity=False,
            l_lut=lut,
            src_mu_a=s_ma,
            src_mu_b=s_mb,
            ref_mu_a=r_ma,
            ref_mu_b=r_mb,
            scale_a=scale_a,
            scale_b=scale_b,
            temporal_decay_floor=float(np.clip(temporal_decay_floor, 0.0, 1.0)),
        )

    def grade_lab(self, lab: np.ndarray, frame_idx: int = 0, total_frames: int = 1) -> np.ndarray:
        has_ramp = (
            self.boundary_ramp_frames > 0
            and frame_idx < self.boundary_ramp_frames
            and any(abs(v) > 1e-4 for v in self.boundary_delta_lab)
        )
        if self.is_identity and not has_ramp:
            return lab

        arr = np.asarray(lab, dtype=np.float32)
        l_in = arr[..., 0]
        a_in = arr[..., 1]
        b_in = arr[..., 2]

        if not self.is_identity and self.l_lut is not None:
            l_graded = _eval_l_lut(l_in, self.l_lut)
            # Smooth neutral shadow/highlight protection so deep blacks (L*<2) and specular whites (L*>98) stay untinted.
            protect = np.minimum(np.clip(l_graded * np.float32(1.0 / 3.0), 0.0, 1.0),
                                 np.clip((np.float32(100.0) - l_graded) * np.float32(1.0 / 3.0), 0.0, 1.0))
            a_target = np.float32(self.ref_mu_a) + np.float32(self.scale_a) * (a_in - np.float32(self.src_mu_a))
            b_target = np.float32(self.ref_mu_b) + np.float32(self.scale_b) * (b_in - np.float32(self.src_mu_b))
            a_graded = a_in + protect * (a_target - a_in)
            b_graded = b_in + protect * (b_target - b_in)

            if self.temporal_decay_floor < 1.0 - 1e-5 and total_frames > 1:
                prog = min(1.0, max(0.0, float(frame_idx) / float(max(1, total_frames - 1))))
                ease = 0.5 * (1.0 + math.cos(math.pi * prog))
                w = np.float32(self.temporal_decay_floor + (1.0 - self.temporal_decay_floor) * ease)
                l_out = l_in + w * (l_graded - l_in)
                a_out = a_in + w * (a_graded - a_in)
                b_out = b_in + w * (b_graded - b_in)
            else:
                l_out, a_out, b_out = l_graded, a_graded, b_graded
        else:
            l_out, a_out, b_out = l_in.copy(), a_in.copy(), b_in.copy()

        if has_ramp:
            ramp_w = np.float32(
                0.5 * (1.0 + math.cos(math.pi * (frame_idx + 0.5) / float(self.boundary_ramp_frames + 0.5)))
            )
            dl, da, db = self.boundary_delta_lab
            if abs(dl) > 1e-4:
                # Taper luminance residual near 0 and 100 so blacks/whites never clip.
                headroom_w = np.minimum(np.clip(l_out * np.float32(0.1), 0.0, 1.0),
                                        np.clip((np.float32(100.0) - l_out) * np.float32(0.1), 0.0, 1.0))
                l_out = np.clip(l_out + ramp_w * np.float32(dl) * headroom_w, np.float32(0.0), np.float32(100.0))
            protect_r = np.minimum(np.clip(l_out * np.float32(1.0 / 3.0), 0.0, 1.0),
                                   np.clip((np.float32(100.0) - l_out) * np.float32(1.0 / 3.0), 0.0, 1.0))
            if abs(da) > 1e-4:
                a_out = a_out + ramp_w * np.float32(da) * protect_r
            if abs(db) > 1e-4:
                b_out = b_out + ramp_w * np.float32(db) * protect_r

        return np.stack((l_out, a_out, b_out), axis=-1)

    def grade_srgb(self, rgb: np.ndarray, frame_idx: int = 0, total_frames: int = 1) -> np.ndarray:
        """Grade float32 `[H, W, 3]` sRGB (`[0, 1]`) at clip-local frame `frame_idx`.

        Pipeline order:
        1. Automatic continuity `color_match` (`scene_lock` / `seam_grade`) in CIELAB.
        2. Per-clip user primary color grade (exposure, WB, lift/gamma/gain, contrast, saturation).
        3. Per-clip `.cube` 1D/3D LUT with intensity blend and soft gamut clamping.
        4. Sequence-level `look_lut` with intensity blend and soft gamut clamping.
        """
        has_ramp = (
            self.boundary_ramp_frames > 0
            and frame_idx < self.boundary_ramp_frames
            and any(abs(v) > 1e-4 for v in self.boundary_delta_lab)
        )
        has_match = (not self.is_identity) or has_ramp
        if not has_match and not self.has_user_grade:
            return np.asarray(rgb, dtype=np.float32)
        out = np.asarray(rgb, dtype=np.float32)
        if has_match:
            lab = srgb_to_lab(out)
            graded_lab = self.grade_lab(lab, frame_idx=frame_idx, total_frames=total_frames)
            out = lab_to_srgb(graded_lab, soft_gamut=True)
        if self.has_user_grade:
            from . import lut as lut_mod

            out = lut_mod.apply_color_grade_srgb(
                out,
                self.primary_grade,
                clip_lut=self.clip_lut,
                look_lut=self.look_lut,
                look_lut_intensity=self.look_lut_intensity,
                interpolation=self.lut_interpolation,
            )
        return out

    def grade_in_space(
        self,
        rgb: np.ndarray,
        space: str,
        color_mod: Any,
        frame_idx: int = 0,
        total_frames: int = 1,
    ) -> np.ndarray:
        """Grade `[H, W, 3]` float32 signal in `space` (`'sRGB'`, `'HDR'`, or `'HDR PQ'`)."""
        has_ramp = (
            self.boundary_ramp_frames > 0
            and frame_idx < self.boundary_ramp_frames
            and any(abs(v) > 1e-4 for v in self.boundary_delta_lab)
        )
        if self.is_identity and not has_ramp and not self.has_user_grade:
            return np.asarray(rgb, dtype=np.float32)
        if space not in getattr(color_mod, "HDR_SPACES", ("HDR", "HDR PQ")):
            return self.grade_srgb(rgb, frame_idx=frame_idx, total_frames=total_frames)
        # For HDR (BT.2020 HLG/PQ), grade the tonemapped perceptual sRGB projection and transfer per-channel
        # delta back to the HDR signal so specular highlights > 203 nits survive intact without hard clipping.
        t_in = torch.from_numpy(np.ascontiguousarray(rgb, dtype=np.float32))
        sdr_before = color_mod.convert(t_in, space, "sRGB").clamp(0.0, 1.0).numpy()
        sdr_after = self.grade_srgb(sdr_before, frame_idx=frame_idx, total_frames=total_frames)
        hdr_delta = (
            color_mod.convert(torch.from_numpy(sdr_after), "sRGB", space).numpy()
            - color_mod.convert(torch.from_numpy(sdr_before), "sRGB", space).numpy()
        )
        return np.clip(np.asarray(rgb, dtype=np.float32) + hdr_delta, 0.0, 1.0)


def _downsample_rgb(rgb: np.ndarray, max_side: int = 128) -> np.ndarray:
    arr = np.asarray(rgb, dtype=np.float32)[..., :3]
    h, w = arr.shape[0], arr.shape[1]
    step_h = max(1, h // max_side)
    step_w = max(1, w // max_side)
    return arr[::step_h, ::step_w, :]


def fit_sequence_graders_from_samples(
    clip_samples: list[dict[str, Any]],
    *,
    color_match: str = "scene_lock",
) -> list[ClipColorGrader]:
    """Build per-clip `ClipColorGrader`s from pre-extracted sample dicts.

    Each item in `clip_samples` has:
      - `scene_id`: `int | None` (`None` = ungraded pass-through such as cross-scene bridge or source gap)
      - `is_anchor_candidate`: `bool` (default `True`)
      - `continues_prev`: `bool` (default `False`)
      - `frames`: `int` (total frames in clip window)
      - `body_lab`: `np.ndarray` (`[N_body, H_s, W_s, 3]` CIELAB)
      - `head_lab`: `np.ndarray` (`[N_head, H_s, W_s, 3]` CIELAB)
      - `tail_lab`: `np.ndarray` (`[N_tail, H_s, W_s, 3]` CIELAB)
    """
    if color_match == "off" or not clip_samples:
        return [ClipColorGrader.identity() for _ in clip_samples]
    if color_match not in COLOR_MATCH_MODES:
        raise ValueError(f"Unknown color_match mode {color_match!r}")

    graders = [ClipColorGrader.identity() for _ in clip_samples]

    if color_match == "scene_lock":
        # Anchor each scene_id to its first clean establishment clip (first anchor candidate, or first clip in scene).
        anchors: dict[int, int] = {}
        for idx, item in enumerate(clip_samples):
            sid = item.get("scene_id")
            if sid is None or item.get("body_lab") is None:
                continue
            if sid not in anchors and item.get("is_anchor_candidate", True):
                anchors[sid] = idx
        for idx, item in enumerate(clip_samples):
            sid = item.get("scene_id")
            if sid is not None and sid not in anchors and item.get("body_lab") is not None:
                anchors[sid] = idx

        for idx, item in enumerate(clip_samples):
            sid = item.get("scene_id")
            if sid is None or item.get("body_lab") is None:
                continue
            anc_idx = anchors.get(sid)
            if anc_idx is None or anc_idx == idx:
                graders[idx] = ClipColorGrader.identity()
                continue
            ref_lab = clip_samples[anc_idx]["body_lab"]
            graders[idx] = ClipColorGrader.fit(item["body_lab"], ref_lab, temporal_decay_floor=1.0)

        # Apply smooth bounded temporal boundary residual polish across adjacent same-scene clips.
        for idx in range(1, len(clip_samples)):
            prev_item, curr_item = clip_samples[idx - 1], clip_samples[idx]
            sid = curr_item.get("scene_id")
            if sid is None or sid != prev_item.get("scene_id"):
                continue
            if prev_item.get("tail_lab") is None or curr_item.get("head_lab") is None:
                continue
            prev_frames = max(1, int(prev_item.get("frames") or 1))
            curr_frames = max(1, int(curr_item.get("frames") or 1))
            prev_tail_graded = graders[idx - 1].grade_lab(
                prev_item["tail_lab"], frame_idx=prev_frames - 1, total_frames=prev_frames
            )
            curr_head_graded = graders[idx].grade_lab(
                curr_item["head_lab"], frame_idx=0, total_frames=curr_frames
            )
            diff = prev_tail_graded.reshape(-1, 3).mean(axis=0) - curr_head_graded.reshape(-1, 3).mean(axis=0)
            continues = bool(curr_item.get("continues_prev", False))
            weight = 0.85 if continues else 0.30
            cap_l, cap_c = (10.0, 8.0) if continues else (3.5, 3.0)
            dl = float(np.clip(diff[0] * weight, -cap_l, cap_l))
            da = float(np.clip(diff[1] * weight, -cap_c, cap_c))
            db = float(np.clip(diff[2] * weight, -cap_c, cap_c))
            if math.hypot(dl, math.hypot(da, db)) >= 0.25 and curr_frames >= 3:
                ramp_len = min(16 if continues else 10, max(2, curr_frames // 2))
                graders[idx].boundary_delta_lab = (dl, da, db)
                graders[idx].boundary_ramp_frames = ramp_len
        return graders

    # color_match == "seam_grade": match incoming clip head to preceding same-scene graded tail with smooth temporal ease.
    for idx in range(1, len(clip_samples)):
        prev_item, curr_item = clip_samples[idx - 1], clip_samples[idx]
        sid = curr_item.get("scene_id")
        if sid is None or sid != prev_item.get("scene_id"):
            continue
        if prev_item.get("tail_lab") is None or curr_item.get("head_lab") is None:
            continue
        prev_frames = max(1, int(prev_item.get("frames") or 1))
        prev_tail_graded = graders[idx - 1].grade_lab(
            prev_item["tail_lab"], frame_idx=prev_frames - 1, total_frames=prev_frames
        )
        graders[idx] = ClipColorGrader.fit(
            curr_item["head_lab"],
            prev_tail_graded,
            temporal_decay_floor=0.40,
        )
    return graders


def grade_clip_sequence(
    clips: list[np.ndarray | torch.Tensor],
    *,
    color_match: str = "scene_lock",
    new_scene_flags: list[bool] | None = None,
    continues_flags: list[bool] | None = None,
) -> list[np.ndarray | torch.Tensor]:
    """In-memory batch color matcher over a sequence of `[F, H, W, 3]` clips (`float [0, 1]` or `uint8 [0, 255]`).

    Returns a new list preserving each clip's exact container type (`torch.Tensor` vs `np.ndarray`), dtype, and shape.
    When `color_match == 'off'`, returns unmodified clones/copies (100% pass-through).
    """
    if color_match not in COLOR_MATCH_MODES:
        raise ValueError(f"Unknown color_match mode {color_match!r}")
    if color_match == "off" or not clips:
        return [c.clone() if isinstance(c, torch.Tensor) else np.array(c, copy=True) for c in clips]

    n = len(clips)
    ns_flags = [bool(new_scene_flags[i]) if (new_scene_flags and i < len(new_scene_flags)) else False for i in range(n)]
    cont_flags = [bool(continues_flags[i]) if (continues_flags and i < len(continues_flags)) else False for i in range(n)]

    scene_id = 0
    samples: list[dict[str, Any]] = []
    float_clips: list[tuple[np.ndarray, bool, Any, Any]] = []
    for i, clip in enumerate(clips):
        if i > 0 and ns_flags[i]:
            scene_id += 1
        is_tensor = isinstance(clip, torch.Tensor)
        device = clip.device if is_tensor else None
        orig_dtype = clip.dtype
        arr = clip.detach().cpu().numpy() if is_tensor else np.asarray(clip)
        is_u8 = arr.dtype == np.uint8
        f_arr = (arr.astype(np.float32) / np.float32(255.0)) if is_u8 else np.clip(arr.astype(np.float32), 0.0, 1.0)
        float_clips.append((f_arr, is_tensor, orig_dtype, device))

        f_count = int(f_arr.shape[0])
        if f_count == 0:
            samples.append({"scene_id": scene_id, "frames": 0, "body_lab": None, "head_lab": None, "tail_lab": None})
            continue
        body_idx = np.unique(np.linspace(0, f_count - 1, min(8, f_count)).round().astype(int))
        edge_n = min(4, f_count)
        body_lab = np.stack([srgb_to_lab(_downsample_rgb(f_arr[k])) for k in body_idx], axis=0)
        head_lab = np.stack([srgb_to_lab(_downsample_rgb(f_arr[k])) for k in range(edge_n)], axis=0)
        tail_lab = np.stack([srgb_to_lab(_downsample_rgb(f_arr[f_count - edge_n + k])) for k in range(edge_n)], axis=0)
        samples.append(
            {
                "scene_id": scene_id,
                "is_anchor_candidate": True,
                "continues_prev": cont_flags[i] and not ns_flags[i],
                "frames": f_count,
                "body_lab": body_lab,
                "head_lab": head_lab,
                "tail_lab": tail_lab,
            }
        )

    graders = fit_sequence_graders_from_samples(samples, color_match=color_match)
    outputs: list[np.ndarray | torch.Tensor] = []
    for (f_arr, is_tensor, orig_dtype, device), grader in zip(float_clips, graders):
        f_count = int(f_arr.shape[0])
        if f_count == 0 or (grader.is_identity and grader.boundary_ramp_frames <= 0):
            graded = f_arr.copy()
        else:
            graded = np.stack(
                [grader.grade_srgb(f_arr[t], frame_idx=t, total_frames=f_count) for t in range(f_count)],
                axis=0,
            )
        if orig_dtype in (np.uint8, torch.uint8):
            u8 = np.clip(np.rint(graded * 255.0), 0, 255).astype(np.uint8)
            outputs.append(torch.from_numpy(u8).to(device=device) if is_tensor else u8)
        else:
            if is_tensor:
                outputs.append(torch.from_numpy(graded).to(device=device, dtype=orig_dtype))
            else:
                outputs.append(graded.astype(orig_dtype, copy=False))
    return outputs


# ---------------------------------------------------------------------------
# Timeline scene grouping & PyAV window grader preparation
# ---------------------------------------------------------------------------

def _box_starts_new_scene(box: Any) -> bool:
    return bool(getattr(box, "new_scene", False) or getattr(box, "plate_changes", None))


def assign_box_scenes(timeline: Any) -> dict[str, int]:
    """Assign each box ID in `timeline` to a zero-based `scene_id` honoring `new_scene` and `plate_changes`."""
    boxes = getattr(timeline, "boxes", None) or []
    if not boxes:
        return {}
    tracks_list = getattr(timeline, "tracks", None)
    placements = getattr(timeline, "placements", None) or {}
    if not tracks_list or not placements:
        scene_id = 0
        mapping: dict[str, int] = {}
        for idx, box in enumerate(boxes):
            if idx > 0 and _box_starts_new_scene(box):
                scene_id += 1
            mapping[box.id] = scene_id
        return mapping

    # Multi-track NLE mode: primary track defines timeline scene intervals; cutaways with new_scene=False inherit
    # the active scene at their start frame, while any clip with new_scene=True mints its own isolated scene palette.
    priority = {t["id"]: i for i, t in enumerate(tracks_list) if isinstance(t, dict) and "id" in t}
    ordered_boxes = sorted(
        enumerate(boxes),
        key=lambda pair: (
            int((placements.get(pair[1].id) or {}).get("start", pair[0])),
            priority.get((placements.get(pair[1].id) or {}).get("track"), 0),
            pair[0],
        ),
    )
    primary_track = min(
        (priority.get((placements.get(b.id) or {}).get("track"), 0) for b in boxes if b.id in placements),
        default=0,
    )
    next_scene = 0
    intervals: list[tuple[int, int]] = []
    mapping = {}
    for _, box in ordered_boxes:
        pl = placements.get(box.id) or {}
        tr_prio = priority.get(pl.get("track"), 0)
        start_f = int(pl.get("start", 0))
        if tr_prio == primary_track:
            if not intervals or _box_starts_new_scene(box):
                sid = next_scene
                next_scene += 1
                intervals.append((start_f, sid))
            else:
                sid = intervals[-1][1]
            mapping[box.id] = sid
        else:
            if _box_starts_new_scene(box) or not intervals:
                sid = next_scene
                next_scene += 1
            else:
                sid = intervals[0][1]
                for iv_start, iv_sid in intervals:
                    if iv_start <= start_f:
                        sid = iv_sid
                    else:
                        break
            mapping[box.id] = sid
    return mapping


def window_scenes_for_ordered_parts(ordered: list[tuple], timeline: Any = None) -> list[dict[str, Any]]:
    """Map `nodes.ordered_parts` entries `(entry, first, count, inserted)` to scene metadata for `build_full_video`."""
    if not ordered:
        return []
    box_scenes = assign_box_scenes(timeline) if timeline is not None else {}
    boxes = getattr(timeline, "boxes", None) or []
    box_index_by_id = {b.id: i for i, b in enumerate(boxes)}
    box_by_id = {b.id: b for b in boxes}
    from . import timeline as rules
    out: list[dict[str, Any]] = []
    prev_scene: int | None = None

    # First pass: resolve primary box scene for each non-bridge segment.
    part_box_ids: list[str | None] = []
    part_is_bridge: list[bool] = []
    for entry, first, count, inserted in ordered:
        rec = (entry or {}).get("timeline") or {}
        is_edit = (rec.get("mode") == "edit" or bool((entry or {}).get("candidate"))) and "left" in rec and "right" in rec
        is_bridge = bool(inserted or is_edit or "box" in (entry or {}))
        box_id = (entry or {}).get("box") if is_bridge else rec.get("box")
        part_box_ids.append(box_id)
        part_is_bridge.append(is_bridge)

    for idx, (entry, first, count, inserted) in enumerate(ordered):
        box_id = part_box_ids[idx]
        is_bridge = part_is_bridge[idx]
        if not is_bridge:
            b_idx = box_index_by_id.get(box_id)
            if b_idx is not None and timeline is not None and rules.clip_disabled(timeline, b_idx):
                out.append({
                    "scene_id": None,
                    "is_anchor_candidate": False,
                    "continues_prev": False,
                    "box_id": box_id,
                    "disabled": True,
                })
                prev_scene = None
                continue
            sid = box_scenes.get(box_id, 0) if box_scenes else 0
            box_obj = box_by_id.get(box_id)
            rev = bool(rules.clip_reverse(timeline, b_idx)) if (b_idx is not None and timeline is not None) else False
            spd = float(rules.clip_speed(timeline, b_idx)) if (b_idx is not None and timeline is not None) else 1.0
            if box_obj is not None:
                continues = (
                    prev_scene == sid
                    and not bool(getattr(box_obj, "cut", True))
                    and int(first) == 0
                    and not rev
                )
            else:
                continues = (
                    prev_scene == sid
                    and int((entry or {}).get("context_frames") or 0) > 0
                    and int(first) == 0
                    and not rev
                )
            grade = rules.clip_color_grade(timeline, b_idx) if (b_idx is not None and timeline is not None) else None
            out.append({
                "scene_id": sid,
                "is_anchor_candidate": True,
                "continues_prev": continues,
                "box_id": box_id,
                "speed": spd,
                "reverse": rev,
                "color_grade": grade,
            })
            prev_scene = sid
        else:
            after_sid = box_scenes.get(box_id, prev_scene if prev_scene is not None else 0) if box_scenes else 0
            before_sid = prev_scene if prev_scene is not None else after_sid
            if before_sid == after_sid:
                out.append(
                    {"scene_id": after_sid, "is_anchor_candidate": False, "continues_prev": True, "box_id": box_id}
                )
            else:
                # Cross-scene bridge transitions between two distinct scene palettes: never flatten to one scene.
                out.append(
                    {"scene_id": None, "is_anchor_candidate": False, "continues_prev": False, "box_id": box_id}
                )
    return out


def window_scenes_for_partial(
    found: list[tuple],
    window_part_indices: list[int],
    timeline: Any = None,
) -> list[dict[str, Any]]:
    """Map `partial_video` windows to scene descriptors (unrendered source placeholder windows stay pass-through)."""
    box_scenes = assign_box_scenes(timeline) if timeline is not None else {}
    boxes = getattr(timeline, "boxes", None) or []
    from . import timeline as rules
    out: list[dict[str, Any]] = []
    prev_scene: int | None = None
    for part_idx in window_part_indices:
        entry, first, _ = found[part_idx]
        if entry is None or (timeline is not None and part_idx < len(boxes) and rules.clip_disabled(timeline, part_idx)):
            out.append({
                "scene_id": None,
                "is_anchor_candidate": False,
                "continues_prev": False,
                "box_id": None,
                "disabled": bool(timeline is not None and part_idx < len(boxes) and rules.clip_disabled(timeline, part_idx)),
            })
            prev_scene = None
            continue
        box_obj = boxes[part_idx] if part_idx < len(boxes) else None
        box_id = box_obj.id if box_obj is not None else ((entry.get("timeline") or {}).get("box"))
        sid = box_scenes.get(box_id, 0) if box_scenes else 0
        rev = bool(rules.clip_reverse(timeline, part_idx)) if (timeline is not None and part_idx < len(boxes)) else False
        spd = float(rules.clip_speed(timeline, part_idx)) if (timeline is not None and part_idx < len(boxes)) else 1.0
        continues = (
            prev_scene == sid
            and int(first) == 0
            and not rev
            and (not bool(getattr(box_obj, "cut", True)) if box_obj is not None else int(entry.get("context_frames") or 0) > 0)
        )
        grade = rules.clip_color_grade(timeline, part_idx) if (timeline is not None and part_idx < len(boxes)) else None
        out.append({
            "scene_id": sid,
            "is_anchor_candidate": True,
            "continues_prev": continues,
            "box_id": box_id,
            "speed": spd,
            "reverse": rev,
            "color_grade": grade,
        })
        prev_scene = sid
    return out


def _sample_window_lab(
    video_path: str,
    start: int,
    frames: int | None,
    source_space: str,
    width: int,
    height: int,
    color_mod: Any,
    *,
    speed: float = 1.0,
    reverse: bool = False,
) -> tuple[int, np.ndarray | None, np.ndarray | None, np.ndarray | None]:
    """Decode stratified body + boundary head/tail frames of `(video_path, start, frames)` into downsampled CIELAB.

    Respects non-destructive `speed` and `reverse` retiming so `head_lab` always reflects the
    playback-order opening frames and `tail_lab` always reflects the playback-order closing frames.
    """
    from . import media

    total = media._source_frames(video_path, start, frames)
    if total <= 0:
        return 0, None, None, None
    eff_speed = float(speed) if (isinstance(speed, (int, float)) and not isinstance(speed, bool) and speed > 0) else 1.0
    sample_w = min(width, 128)
    sample_h = min(height, 128)
    body_rel = np.unique(np.linspace(0, total - 1, min(8, total)).round().astype(int))
    edge_span = min(total, max(1, int(round(4.0 * eff_speed))))
    edge_n = min(4, edge_span)
    if edge_span <= edge_n:
        raw_head_rel = np.arange(0, edge_span, dtype=int)
        raw_tail_rel = np.arange(total - edge_span, total, dtype=int)
    else:
        raw_head_rel = np.linspace(0, edge_span - 1, edge_n).round().astype(int)
        raw_tail_rel = np.linspace(total - edge_span, total - 1, edge_n).round().astype(int)
    if reverse:
        # In reversed playback, the opening frames come from the source tail (played backwards)
        # and the closing frames come from the source head (played backwards).
        head_rel = raw_tail_rel[::-1].copy()
        tail_rel = raw_head_rel[::-1].copy()
    else:
        head_rel = raw_head_rel
        tail_rel = raw_tail_rel
    wanted_abs = sorted({int(start + r) for r in np.concatenate((body_rel, head_rel, tail_rel))})
    max_abs = wanted_abs[-1]
    wanted_set = set(wanted_abs)

    decoded_lab: dict[int, np.ndarray] = {}
    last_lab: np.ndarray | None = None
    with av.open(video_path) as container:
        stream = container.streams.video[0]
        for number, frame in enumerate(container.decode(stream)):
            if number in wanted_set:
                rgb_srgb = media._frame_to_rgb(frame, source_space, "sRGB", sample_w, sample_h, color_mod)
                last_lab = srgb_to_lab(rgb_srgb)
                decoded_lab[number] = last_lab
            if number >= max_abs:
                break
            if number >= start and last_lab is None:
                rgb_srgb = media._frame_to_rgb(frame, source_space, "sRGB", sample_w, sample_h, color_mod)
                last_lab = srgb_to_lab(rgb_srgb)

    if not decoded_lab and last_lab is None:
        return 0, None, None, None
    fallback = last_lab if last_lab is not None else next(iter(decoded_lab.values()))
    body_lab = np.stack([decoded_lab.get(int(start + r), fallback) for r in body_rel], axis=0)
    head_lab = np.stack([decoded_lab.get(int(start + r), fallback) for r in head_rel], axis=0)
    tail_lab = np.stack([decoded_lab.get(int(start + r), fallback) for r in tail_rel], axis=0)
    eff_out_frames = max(1, int(round(total / eff_speed)))
    return int(eff_out_frames), body_lab, head_lab, tail_lab


def _attach_user_grades(
    graders: list[ClipColorGrader],
    per_item_grades: list[dict[str, Any] | None],
    *,
    look_lut: dict[str, Any] | str | None = None,
    lut_dir: Any = None,
    lut_interpolation: str = "trilinear",
) -> list[ClipColorGrader]:
    """Attach per-clip primary grades, per-clip `.cube` LUTs, and sequence `look_lut` onto `ClipColorGrader`s."""
    from . import clip_edits, lut as lut_mod

    norm_look = clip_edits.normalize_look_lut(look_lut) if look_lut is not None else None
    loaded_look = None
    look_intensity = 1.0
    resolved_dir = lut_mod.resolve_lut_directory(lut_dir)
    if clip_edits.is_look_lut_active(norm_look) and norm_look is not None:
        loaded_look = lut_mod.load_lut_from_dir(resolved_dir, norm_look["lut_name"])
        look_intensity = float(norm_look.get("lut_intensity", 1.0))

    lut_cache: dict[str, Any] = {}
    for grader, raw_grade in zip(graders, per_item_grades):
        if raw_grade is not None:
            grade = clip_edits.normalize_color_grade(raw_grade)
            if clip_edits.is_color_grade_active(grade) and grade is not None:
                if clip_edits.has_primary_grade_adjustments(grade):
                    grader.primary_grade = grade
                else:
                    # Keep grade dict when clip LUT is active so lut_intensity/enabled are available
                    grader.primary_grade = grade
                lut_name = grade.get("lut_name")
                if isinstance(lut_name, str) and lut_name and float(grade.get("lut_intensity", 1.0)) > 1e-6:
                    if lut_name not in lut_cache:
                        lut_cache[lut_name] = lut_mod.load_lut_from_dir(resolved_dir, lut_name)
                    grader.clip_lut = lut_cache[lut_name]
        if loaded_look is not None:
            grader.look_lut = loaded_look
            grader.look_lut_intensity = look_intensity
        grader.lut_interpolation = lut_interpolation
    return graders


def prepare_window_graders(
    windows: list[tuple[str, int, int | None]],
    signatures: list[tuple],
    width: int,
    height: int,
    color_mod: Any,
    *,
    color_match: str = "off",
    window_scenes: list[dict[str, Any]] | None = None,
    window_grades: list[dict[str, Any] | None] | None = None,
    look_lut: dict[str, Any] | str | None = None,
    lut_dir: Any = None,
    lut_interpolation: str = "trilinear",
) -> list[ClipColorGrader]:
    """Pre-analyze video windows and build per-window `ClipColorGrader`s for `media.build_full_video`."""
    per_window_grades: list[dict[str, Any] | None] = []
    for idx in range(len(windows)):
        g = None
        if window_grades is not None and idx < len(window_grades):
            g = window_grades[idx]
        elif window_scenes is not None and idx < len(window_scenes) and isinstance(window_scenes[idx], dict):
            g = window_scenes[idx].get("color_grade")
        per_window_grades.append(g)

    if color_match == "off" or len(windows) <= 1:
        graders = [ClipColorGrader.identity() for _ in windows]
    else:
        samples: list[dict[str, Any]] = []
        for idx, ((video_path, start, frames), sig) in enumerate(zip(windows, signatures)):
            meta = (
                window_scenes[idx]
                if (window_scenes is not None and idx < len(window_scenes) and isinstance(window_scenes[idx], dict))
                else {"scene_id": 0, "is_anchor_candidate": True, "continues_prev": False}
            )
            sid = meta.get("scene_id")
            if sid is None or bool(meta.get("disabled")):
                samples.append({"scene_id": None, "frames": 0, "body_lab": None, "head_lab": None, "tail_lab": None})
                continue
            count, body_lab, head_lab, tail_lab = _sample_window_lab(
                video_path,
                int(start or 0),
                frames,
                sig[5],
                width,
                height,
                color_mod,
                speed=float(meta.get("speed", 1.0) or 1.0),
                reverse=bool(meta.get("reverse", False)),
            )
            samples.append(
                {
                    "scene_id": sid,
                    "is_anchor_candidate": bool(meta.get("is_anchor_candidate", True)),
                    "continues_prev": bool(meta.get("continues_prev", False)),
                    "frames": count,
                    "body_lab": body_lab,
                    "head_lab": head_lab,
                    "tail_lab": tail_lab,
                }
            )
        graders = fit_sequence_graders_from_samples(samples, color_match=color_match)

    return _attach_user_grades(
        graders,
        per_window_grades,
        look_lut=look_lut,
        lut_dir=lut_dir,
        lut_interpolation=lut_interpolation,
    )


def prepare_track_source_graders(
    parsed: Any,
    *,
    lut_dir: Any = None,
    lut_interpolation: str = "trilinear",
) -> dict[str, ClipColorGrader]:
    """Build per-box `ClipColorGrader`s (primary grade + clip LUT only, without sequence `look_lut`)
    for grading individual sources prior to multi-source dissolve blending in `track_output.build`."""
    from . import clip_edits, lut as lut_mod, timeline as rules

    if parsed is None:
        return {}
    boxes = getattr(parsed, "boxes", None) or []
    resolved_dir = lut_mod.resolve_lut_directory(lut_dir)
    lut_cache: dict[str, Any] = {}
    out: dict[str, ClipColorGrader] = {}
    for idx, box in enumerate(boxes):
        if rules.clip_disabled(parsed, idx):
            continue
        grade = rules.clip_color_grade(parsed, idx)
        if not clip_edits.is_color_grade_active(grade):
            continue
        clip_lut = None
        lut_name = grade.get("lut_name")
        if isinstance(lut_name, str) and lut_name:
            if lut_name not in lut_cache:
                try:
                    lut_cache[lut_name] = lut_mod.load_lut_from_dir(resolved_dir, lut_name)
                except (FileNotFoundError, ValueError, OSError):
                    lut_cache[lut_name] = None
            clip_lut = lut_cache[lut_name]
        out[box.id] = ClipColorGrader(
            primary_grade=grade,
            clip_lut=clip_lut,
            lut_interpolation=lut_interpolation,
        )
    return out


def prepare_track_row_graders(
    folder: str,
    rows: list[dict[str, Any]],
    entries: dict[str, dict[str, Any]],
    sig_by_id: dict[str, tuple],
    width: int,
    height: int,
    color_mod: Any,
    *,
    parsed: Any,
    color_match: str = "off",
    lut_dir: Any = None,
    lut_interpolation: str = "trilinear",
) -> list[ClipColorGrader]:
    """Build per-row `ClipColorGrader`s for multi-track `track_output.build`."""
    import os
    from . import media, timeline as rules

    boxes = getattr(parsed, "boxes", None) or []
    box_index_by_id = {b.id: i for i, b in enumerate(boxes)}
    row_grades: list[dict[str, Any] | None] = []
    for row in rows:
        sources = row.get("sources") or []
        if row.get("missing") or len(sources) != 1 or sources[0].get("weight", 1) != 1:
            row_grades.append(None)
            continue
        src_id = sources[0]["id"]
        if src_id == "source" or src_id.startswith("bridge:"):
            row_grades.append(None)
            continue
        b_idx = box_index_by_id.get(src_id)
        if b_idx is not None and parsed is not None and not rules.clip_disabled(parsed, b_idx):
            row_grades.append(rules.clip_color_grade(parsed, b_idx))
        else:
            row_grades.append(None)

    look_lut = rules.timeline_look_lut(parsed) if parsed is not None else None

    if color_match == "off" or len(rows) <= 1:
        graders = [ClipColorGrader.identity() for _ in rows]
        return _attach_user_grades(
            graders,
            row_grades,
            look_lut=look_lut,
            lut_dir=lut_dir,
            lut_interpolation=lut_interpolation,
        )

    box_scenes = assign_box_scenes(parsed)
    box_by_id = {b.id: b for b in boxes}
    samples: list[dict[str, Any]] = []
    prev_scene: int | None = None
    prev_box_id: str | None = None

    for row in rows:
        sources = row.get("sources") or []
        out_frames = int(row["outputEnd"] - row["outputStart"])
        if row.get("missing") or len(sources) != 1 or sources[0].get("weight", 1) != 1:
            # Dissolves / missing slates stay ungraded pass-through.
            samples.append({"scene_id": None, "frames": out_frames, "body_lab": None, "head_lab": None, "tail_lab": None})
            prev_scene = None
            prev_box_id = None
            continue
        src_id = sources[0]["id"]
        first = int(sources[0].get("first", 0))
        if src_id == "source":
            samples.append({"scene_id": None, "frames": out_frames, "body_lab": None, "head_lab": None, "tail_lab": None})
            prev_scene = None
            prev_box_id = None
            continue
        entry = entries.get(src_id)
        if not entry or not entry.get("video"):
            samples.append({"scene_id": None, "frames": out_frames, "body_lab": None, "head_lab": None, "tail_lab": None})
            continue
        is_bridge = src_id.startswith("bridge:")
        target_box_id = src_id.split("bridge:", 1)[1] if is_bridge else src_id
        b_idx = None if is_bridge else box_index_by_id.get(target_box_id)
        if b_idx is not None and parsed is not None and rules.clip_disabled(parsed, b_idx):
            samples.append({"scene_id": None, "frames": out_frames, "body_lab": None, "head_lab": None, "tail_lab": None})
            prev_scene = None
            prev_box_id = None
            continue
        rev = bool(sources[0].get("reverse")) if "reverse" in sources[0] else (
            bool(rules.clip_reverse(parsed, b_idx)) if (b_idx is not None and parsed is not None) else False
        )
        spd = float(sources[0].get("speed") or 1.0) if "speed" in sources[0] else (
            float(rules.clip_speed(parsed, b_idx)) if (b_idx is not None and parsed is not None) else 1.0
        )
        after_sid = box_scenes.get(target_box_id, 0)
        if is_bridge:
            sid = after_sid if (prev_scene is None or prev_scene == after_sid) else None
            is_anchor = False
            continues = sid is not None
        else:
            sid = after_sid
            is_anchor = True
            box_obj = box_by_id.get(target_box_id)
            continues = (
                prev_scene == sid
                and first == 0
                and not rev
                and prev_box_id is not None
                and not bool(getattr(box_obj, "cut", True))
            )
        if sid is None:
            samples.append({"scene_id": None, "frames": out_frames, "body_lab": None, "head_lab": None, "tail_lab": None})
            continue
        vpath = os.path.join(folder, entry["video"]["file"])
        src_span = int(sources[0].get("source_count") or max(1, round(out_frames * spd)))
        vstart, vcount = media.window_at_fps(first, src_span, entry["video"].get("fps"))
        space = sig_by_id[src_id][5]
        count, body_lab, head_lab, tail_lab = _sample_window_lab(
            vpath, vstart, vcount, space, width, height, color_mod, speed=spd, reverse=rev
        )
        samples.append(
            {
                "scene_id": sid,
                "is_anchor_candidate": is_anchor,
                "continues_prev": continues,
                "frames": out_frames,
                "body_lab": body_lab,
                "head_lab": head_lab,
                "tail_lab": tail_lab,
            }
        )
        prev_scene = sid
        prev_box_id = None if is_bridge else target_box_id

    graders = fit_sequence_graders_from_samples(samples, color_match=color_match)
    return _attach_user_grades(
        graders,
        row_grades,
        look_lut=look_lut,
        lut_dir=lut_dir,
        lut_interpolation=lut_interpolation,
    )


# ---------------------------------------------------------------------------
# ITU-R BS.1770-4 / EBU R128 K-weighted loudness, 4x true-peak limiter & declick
# ---------------------------------------------------------------------------

def _as_2d_float64(waveform: np.ndarray | torch.Tensor) -> tuple[np.ndarray, dict[str, Any]]:
    is_tensor = isinstance(waveform, torch.Tensor)
    meta = {
        "is_tensor": is_tensor,
        "dtype": waveform.dtype,
        "device": waveform.device if is_tensor else None,
        "ndim": waveform.ndim,
        "batch": waveform.shape[0] if waveform.ndim == 3 else None,
    }
    arr = waveform.detach().cpu().numpy() if is_tensor else np.asarray(waveform)
    arr64 = np.asarray(arr, dtype=np.float64)
    if arr64.ndim == 1:
        arr64 = arr64[None, :]
    elif arr64.ndim == 3:
        arr64 = arr64[0]
    elif arr64.ndim != 2:
        raise ValueError(f"Expected 1D, 2D, or 3D audio waveform, got shape {arr64.shape}")
    return np.ascontiguousarray(arr64), meta


def _restore_waveform(arr64: np.ndarray, meta: dict[str, Any]) -> np.ndarray | torch.Tensor:
    out = arr64
    if meta["ndim"] == 1:
        out = out[0]
    elif meta["ndim"] == 3:
        out = out[None, ...]
    if meta["is_tensor"]:
        target_dtype = meta["dtype"] if meta["dtype"] in (torch.float16, torch.bfloat16, torch.float32, torch.float64) else torch.float32
        return torch.from_numpy(np.ascontiguousarray(out)).to(device=meta["device"], dtype=target_dtype)
    target_np_dtype = meta["dtype"] if np.issubdtype(meta["dtype"], np.floating) else np.float32
    return np.asarray(out, dtype=target_np_dtype)


def k_weighting_coefficients(sample_rate: int) -> tuple[tuple[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]:
    """Exact ITU-R BS.1770-4 Stage 1 (pre-filter high-shelf) + Stage 2 (RLB high-pass) biquad coefficients."""
    fs = float(sample_rate)
    if fs <= 0.0:
        raise ValueError(f"sample_rate must be positive, got {sample_rate!r}")

    # Stage 1: Acoustic head-modeling high-shelf filter.
    db = 3.999843853973347
    f0_1 = min(1681.974450955533, 0.45 * fs)
    q_1 = 0.7071752369554196
    k1 = math.tan(math.pi * f0_1 / fs)
    vh = 10.0 ** (db / 20.0)
    vb = vh ** 0.4996667741545416
    a0_1 = 1.0 + k1 / q_1 + k1 * k1
    b1 = np.array(
        [
            (vh + vb * k1 / q_1 + k1 * k1) / a0_1,
            2.0 * (k1 * k1 - vh) / a0_1,
            (vh - vb * k1 / q_1 + k1 * k1) / a0_1,
        ],
        dtype=np.float64,
    )
    a1 = np.array(
        [
            1.0,
            2.0 * (k1 * k1 - 1.0) / a0_1,
            (1.0 - k1 / q_1 + k1 * k1) / a0_1,
        ],
        dtype=np.float64,
    )

    # Stage 2: Revised low-frequency B-curve (RLB) high-pass filter.
    # Matches ITU-R BS.1770-4 Table 1 [1, -2, 1] identically at 48 kHz while preserving exact passband gain at any fs.
    f0_2 = min(_RLB_F0, 0.45 * fs)
    k2 = math.tan(math.pi * f0_2 / fs)
    a0_2 = 1.0 + k2 / _RLB_Q + k2 * k2
    gain_norm = _RLB_A0_48K / a0_2
    b2 = np.array([1.0 * gain_norm, -2.0 * gain_norm, 1.0 * gain_norm], dtype=np.float64)
    a2 = np.array(
        [
            1.0,
            2.0 * (k2 * k2 - 1.0) / a0_2,
            (1.0 - k2 / _RLB_Q + k2 * k2) / a0_2,
        ],
        dtype=np.float64,
    )
    return (b1, a1), (b2, a2)


def _biquad_kernel(a1: float, a2: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    key = (round(a1, 15), round(a2, 15))
    cached = _BIQUAD_CACHE.get(key)
    if cached is not None:
        return cached
    h = np.zeros(_BIQUAD_BLOCK, dtype=np.float64)
    h[0] = 1.0
    if _BIQUAD_BLOCK > 1:
        h[1] = -a1
    for m in range(2, _BIQUAD_BLOCK):
        h[m] = -a1 * h[m - 1] - a2 * h[m - 2]
    h_fft = np.fft.rfft(h, n=2 * _BIQUAD_BLOCK)
    c1 = -a1 * h - a2 * np.concatenate(([0.0], h[:-1]))
    c2 = -a2 * h
    if len(_BIQUAD_CACHE) >= 32:
        _BIQUAD_CACHE.clear()
    _BIQUAD_CACHE[key] = (h_fft, c1, c2)
    return h_fft, c1, c2


def biquad_filter(signal: np.ndarray, b: np.ndarray, a: np.ndarray) -> np.ndarray:
    """Exact float64 2nd-order IIR biquad filter (`a[0] == 1`) using block state-space FFT propagation."""
    x = np.asarray(signal, dtype=np.float64)
    squeeze = x.ndim == 1
    if squeeze:
        x = x[None, :]
    channels, samples = x.shape
    if samples == 0:
        return x[0].copy() if squeeze else x.copy()

    b0, b1, b2 = float(b[0]) / float(a[0]), float(b[1]) / float(a[0]), float(b[2]) / float(a[0])
    a1, a2 = float(a[1]) / float(a[0]), float(a[2]) / float(a[0])

    u = b0 * x
    if samples > 1:
        u = u.copy()
        u[:, 1:] += b1 * x[:, :-1]
    if samples > 2:
        if u is x:
            u = u.copy()
        u[:, 2:] += b2 * x[:, :-2]

    h_fft, c1, c2 = _biquad_kernel(a1, a2)
    n_blocks = (samples + _BIQUAD_BLOCK - 1) // _BIQUAD_BLOCK
    pad = n_blocks * _BIQUAD_BLOCK - samples
    u_blocks = (np.pad(u, ((0, 0), (0, pad))) if pad > 0 else u).reshape(channels, n_blocks, _BIQUAD_BLOCK)
    fft_len = 2 * _BIQUAD_BLOCK
    z_blocks = np.fft.irfft(np.fft.rfft(u_blocks, n=fft_len) * h_fft, n=fft_len)[:, :, :_BIQUAD_BLOCK]

    y_blocks = np.empty_like(z_blocks)
    yp1 = np.zeros(channels, dtype=np.float64)
    yp2 = np.zeros(channels, dtype=np.float64)
    for k in range(n_blocks):
        yk = z_blocks[:, k, :] + yp1[:, None] * c1 + yp2[:, None] * c2
        y_blocks[:, k, :] = yk
        yp1 = yk[:, -1]
        yp2 = yk[:, -2]

    y = y_blocks.reshape(channels, n_blocks * _BIQUAD_BLOCK)[:, :samples]
    return y[0] if squeeze else y


def apply_k_weighting(waveform: np.ndarray | torch.Tensor, sample_rate: int) -> np.ndarray:
    """Apply ITU-R BS.1770-4 Stage 1 + Stage 2 K-weighting filter to `waveform`, returning float64 `[C, S]`."""
    arr, _ = _as_2d_float64(waveform)
    (b1, a1), (b2, a2) = k_weighting_coefficients(sample_rate)
    stage1 = biquad_filter(arr, b1, a1)
    return biquad_filter(stage1, b2, a2)


def _channel_weights(channels: int) -> np.ndarray:
    if channels <= 1:
        return np.array([1.0], dtype=np.float64)
    if channels == 2:
        return np.array([1.0, 1.0], dtype=np.float64)
    if channels == 5:
        return np.array([1.0, 1.0, 1.0, 1.41, 1.41], dtype=np.float64)
    if channels == 6:
        return np.array([1.0, 1.0, 1.0, 0.0, 1.41, 1.41], dtype=np.float64)
    return np.ones(channels, dtype=np.float64)


def measure_integrated_lufs(waveform: np.ndarray | torch.Tensor, sample_rate: int) -> float:
    """Measure ITU-R BS.1770-4 / EBU R128 gated integrated loudness in LUFS (`LKFS`).

    Uses `400 ms` gating blocks with `75%` overlap (`100 ms` hop), `-70.0 LKFS` absolute threshold,
    and `-10.0 LU` relative threshold (`L_abs - 10`). Returns `-inf` on silence below `-70 LKFS`.
    """
    y = apply_k_weighting(waveform, sample_rate)
    channels, total = y.shape
    if total == 0 or channels == 0:
        return float("-inf")

    weights = _channel_weights(channels)
    sq = y * y
    block_len = max(1, round(0.400 * float(sample_rate)))
    hop_len = max(1, round(0.100 * float(sample_rate)))

    if total < block_len:
        mean_sq = sq.mean(axis=1)
        energy = float(np.dot(weights, mean_sq))
        if energy <= 0.0:
            return float("-inf")
        lufs = -0.691 + 10.0 * math.log10(energy)
        return lufs if lufs > -70.0 else float("-inf")

    # Exact O(S) cumulative-sum block energies over all 400 ms windows stepped by 100 ms.
    csum = np.zeros((channels, total + 1), dtype=np.float64)
    np.cumsum(sq, axis=1, out=csum[:, 1:])
    starts = np.arange(0, total - block_len + 1, hop_len, dtype=np.int64)
    ends = starts + block_len
    block_mean_sq = (csum[:, ends] - csum[:, starts]) / float(block_len)
    block_energy = weights @ block_mean_sq

    pos_mask = block_energy > 1e-16
    if not np.any(pos_mask):
        return float("-inf")
    block_lufs = np.full(block_energy.shape, -200.0, dtype=np.float64)
    block_lufs[pos_mask] = -0.691 + 10.0 * np.log10(block_energy[pos_mask])

    # Absolute gate at -70.0 LKFS.
    abs_mask = block_lufs > -70.0
    if not np.any(abs_mask):
        return float("-inf")
    l_abs = -0.691 + 10.0 * math.log10(float(block_energy[abs_mask].mean()))

    # Relative gate at L_abs - 10.0 LU.
    rel_gate = l_abs - 10.0
    rel_mask = abs_mask & (block_lufs > rel_gate)
    if not np.any(rel_mask):
        return float("-inf")
    return float(-0.691 + 10.0 * math.log10(float(block_energy[rel_mask].mean())))


def _build_4x_true_peak_phases() -> np.ndarray:
    """Build 4-phase x 12-tap Kaiser-windowed sinc fractional-delay kernels for 4x true-peak interpolation."""
    taps = 12
    center = taps // 2 - 1  # index 5 -> causal-centered fractional delay in [5, 6]
    n = np.arange(taps, dtype=np.float64)
    phases = np.zeros((4, taps), dtype=np.float64)
    phases[0, center] = 1.0
    kaiser = np.kaiser(taps, beta=7.0)
    for p in (1, 2, 3):
        frac = p * 0.25
        tau = n - (center + frac)
        h = np.sinc(tau) * kaiser
        h /= h.sum()
        phases[p] = h
    return phases


_TRUE_PEAK_PHASES = _build_4x_true_peak_phases()


def _true_peak_envelope(arr64: np.ndarray) -> np.ndarray:
    """Per-sample 4x oversampled intersample true-peak envelope `[S]` across all channels."""
    channels, total = arr64.shape
    if total == 0:
        return np.zeros(0, dtype=np.float64)
    env = np.max(np.abs(arr64), axis=0)
    if total < 4:
        return env
    taps = _TRUE_PEAK_PHASES.shape[1]
    pad_left = taps // 2 - 1
    pad_right = taps - 1 - pad_left
    padded = np.pad(arr64, ((0, 0), (pad_left, pad_right)), mode="edge")
    # Vectorized 12-tap FIR evaluation across phases 1, 2, 3.
    for p in (1, 2, 3):
        kernel = _TRUE_PEAK_PHASES[p]
        acc = np.zeros((channels, total), dtype=np.float64)
        for k, coeff in enumerate(kernel):
            acc += coeff * padded[:, k:k + total]
        np.maximum(env, np.max(np.abs(acc), axis=0), out=env)
    return env


def measure_true_peak_dbtp(waveform: np.ndarray | torch.Tensor, sample_rate: int = 48000) -> float:
    """Measure 4x polyphase FIR intersample true-peak level in `dBTP` (ITU-R BS.1770-4 Annex 2)."""
    del sample_rate  # 4x polyphase normalized frequency interpolation applies identically across sample rates
    arr, _ = _as_2d_float64(waveform)
    if arr.shape[1] == 0:
        return float("-inf")
    peak = float(_true_peak_envelope(arr).max())
    if peak <= 1e-12:
        return float("-inf")
    return float(20.0 * math.log10(peak))


def _sliding_min_forward(x: np.ndarray, window: int) -> np.ndarray:
    """Exact O(S) van Herk / Gil-Werman sliding minimum `out[n] = min(x[n : min(S, n + window)])`."""
    n = len(x)
    w = max(1, int(window))
    if w <= 1 or n <= 1:
        return x.copy()
    if w >= n:
        return np.minimum.accumulate(x[::-1])[::-1]

    n_blocks = (n + w - 1) // w
    pad = n_blocks * w - n
    xp = np.pad(x, (0, pad), constant_values=np.inf) if pad > 0 else x
    blocks = xp.reshape(n_blocks, w)
    prefix = np.minimum.accumulate(blocks, axis=1)
    suffix = np.minimum.accumulate(blocks[:, ::-1], axis=1)[:, ::-1]

    idx = np.arange(n, dtype=np.int64)
    end = idx + w - 1
    b_start = idx // w
    b_end = end // w
    r_start = idx - b_start * w
    r_end = end - b_end * w

    same = b_start == b_end
    # Note: because end - idx == w - 1, b_end is either b_start (when r_start == 0) or b_start + 1.
    s_val = suffix[b_start, r_start]
    p_val = prefix[np.minimum(b_end, n_blocks - 1), r_end]
    return np.where(same, s_val, np.minimum(s_val, p_val))


def limit_true_peak(
    waveform: np.ndarray | torch.Tensor,
    sample_rate: int,
    *,
    ceiling_dbtp: float = -1.0,
    lookahead_ms: float = 5.0,
    release_ms: float = 80.0,
    knee_db: float = 1.5,
) -> np.ndarray | torch.Tensor:
    """Soft-knee lookahead true-peak ceiling limiter (`<= ceiling_dbtp`, default `-1.0 dBTP`)."""
    arr, meta = _as_2d_float64(waveform)
    _, total = arr.shape
    if total == 0 or sample_rate <= 0:
        return _restore_waveform(arr, meta)

    env = _true_peak_envelope(arr)
    max_tp = float(env.max())
    ceiling_lin = 10.0 ** (float(ceiling_dbtp) / 20.0)
    work_db = float(ceiling_dbtp) - 0.03
    knee = max(0.0, float(knee_db))
    knee_start_lin = 10.0 ** ((work_db - knee) / 20.0)
    if max_tp <= knee_start_lin:
        return _restore_waveform(arr, meta)

    # C1 soft-knee instantaneous gain curve asymptotically bounded at work_db.
    env_db = 20.0 * np.log10(np.maximum(env, 1e-12))
    if knee > 1e-6:
        t0 = work_db - knee
        over = env_db > t0
        out_db = env_db.copy()
        out_db[over] = t0 + knee * (1.0 - np.exp(-(env_db[over] - t0) / knee))
        gain_db = np.minimum(0.0, out_db - env_db)
    else:
        gain_db = np.minimum(0.0, work_db - env_db)
    g_inst = 10.0 ** (gain_db / 20.0)

    # Minkowski erosion over 2*L followed by causal length-(2*L+1) Hann smoothing guarantees
    # C1-smooth lookahead attack with g_smooth[n] <= g_inst[n] at every peak sample n.
    half_l = max(1, round(float(lookahead_ms) * 1e-3 * float(sample_rate)))
    eroded = _sliding_min_forward(g_inst, 2 * half_l + 1)

    # Apply smooth exponential release on 1 ms control frames before Hann attack smoothing so bass waves never pump.
    hop = max(1, round(0.001 * float(sample_rate)))
    if release_ms > 0.0 and total > hop * 2:
        n_hops = (total + hop - 1) // hop
        pad_h = n_hops * hop - total
        er_pad = np.pad(eroded, (0, pad_h), mode="edge") if pad_h > 0 else eroded
        frame_min = er_pad.reshape(n_hops, hop).min(axis=1)
        rel_coeff = math.exp(-float(hop) / max(1.0, float(release_ms) * 1e-3 * float(sample_rate)))
        for k in range(1, n_hops):
            released = 1.0 - (1.0 - frame_min[k - 1]) * rel_coeff
            if released < frame_min[k]:
                frame_min[k] = released
        # Upsample release floor cleanly and take minimum with eroded so peak protection stays exact.
        centers = np.minimum(total - 1, np.arange(n_hops, dtype=np.float64) * hop + 0.5 * hop)
        rel_curve = np.interp(np.arange(total, dtype=np.float64), centers, frame_min)
        eroded = np.minimum(eroded, rel_curve)

    win_len = 2 * half_l + 1
    hann = 0.5 * (1.0 - np.cos(2.0 * np.pi * (np.arange(win_len, dtype=np.float64) + 0.5) / float(win_len + 1)))
    hann /= hann.sum()
    er_padded = np.pad(eroded, (win_len - 1, 0), mode="edge")
    fft_n = 1 << (len(er_padded) + win_len - 1).bit_length()
    g_smooth = np.fft.irfft(np.fft.rfft(er_padded, n=fft_n) * np.fft.rfft(hann, n=fft_n), n=fft_n)[
        win_len - 1:win_len - 1 + total
    ]
    g_smooth = np.clip(np.minimum(g_smooth, g_inst), 0.0, 1.0)

    limited = arr * g_smooth[None, :]
    # Exact 4x intersample verification pass: arrest any sub-0.02 dB FIR modulation overshoot cleanly.
    post_tp = float(_true_peak_envelope(limited).max())
    if post_tp > ceiling_lin:
        limited *= (ceiling_lin * 0.9995) / post_tp
    return _restore_waveform(limited, meta)


def declick_audio_seams(
    waveform: np.ndarray | torch.Tensor,
    sample_rate: int,
    seam_samples: list[int] | tuple[int, ...] = (),
    *,
    window_ms: float = 4.0,
    remove_dc: bool = True,
) -> np.ndarray | torch.Tensor:
    """Remove per-clip DC offset and repair raw cut step discontinuities with a `2-5 ms` raised-cosine micro-crossfade."""
    arr, meta = _as_2d_float64(waveform)
    _, total = arr.shape
    if total < 4 or sample_rate <= 0:
        return _restore_waveform(arr, meta)

    out = arr.copy()
    cuts = sorted({int(s) for s in (seam_samples or ()) if 0 < int(s) < total})

    if remove_dc:
        min_dc_span = max(8, round(0.020 * float(sample_rate)))
        boundaries = [0, *cuts, total]
        for s0, s1 in zip(boundaries[:-1], boundaries[1:]):
            if s1 - s0 >= min_dc_span:
                seg = out[:, s0:s1]
                # Leave already-silent spans untouched.
                if float(np.max(np.abs(seg))) > 1e-6:
                    dc = seg.mean(axis=1, keepdims=True)
                    if float(np.max(np.abs(dc))) > 1e-5:
                        out[:, s0:s1] = seg - dc

    clamped_ms = max(2.0, min(5.0, float(window_ms)))
    half_target = max(2, round(0.5 * clamped_ms * 1e-3 * float(sample_rate)))

    prev_cut = 0
    for idx, cut in enumerate(cuts):
        next_cut = cuts[idx + 1] if idx + 1 < len(cuts) else total
        half = min(half_target, cut - prev_cut, next_cut - cut)
        prev_cut = cut
        if half < 2:
            continue
        jump = out[:, cut:cut + 1] - out[:, cut - 1:cut]
        if float(np.max(np.abs(jump))) <= 1e-5:
            continue
        # Symmetric raised-cosine micro-crossfade / C1 step elimination across [cut - half : cut + half].
        t = (np.arange(half, dtype=np.float64) + 0.5) / float(half)
        left_curve = 0.5 * (0.5 - 0.5 * np.cos(np.pi * t))
        right_curve = -0.5 * (0.5 + 0.5 * np.cos(np.pi * t))
        out[:, cut - half:cut] += jump * left_curve[None, :]
        out[:, cut:cut + half] += jump * right_curve[None, :]

    return _restore_waveform(out, meta)


def balance_clip_loudness(
    waveform: np.ndarray | torch.Tensor,
    sample_rate: int,
    clip_spans: list[tuple[int, int]] | tuple[tuple[int, int], ...] = (),
    *,
    target_lufs: float | None = None,
    max_boost_db: float = 9.0,
    max_cut_db: float = 12.0,
    gate_lufs: float = -55.0,
    ramp_ms: float = 25.0,
) -> np.ndarray | torch.Tensor:
    """Smoothly level active dialogue/scene clip spans toward a shared LUFS anchor without boosting room-tone silence."""
    arr, meta = _as_2d_float64(waveform)
    _, total = arr.shape
    spans = [(max(0, int(s0)), min(total, int(s1))) for s0, s1 in (clip_spans or ()) if int(s1) > int(s0)]
    if total == 0 or sample_rate <= 0 or len(spans) < 2:
        return _restore_waveform(arr, meta)

    min_len = max(1, round(0.120 * float(sample_rate)))
    measured: list[float | None] = []
    active_vals: list[float] = []
    for s0, s1 in spans:
        if s1 - s0 < min_len:
            measured.append(None)
            continue
        lk = measure_integrated_lufs(arr[:, s0:s1], sample_rate)
        if not math.isfinite(lk) or lk < float(gate_lufs):
            measured.append(None)
        else:
            measured.append(lk)
            active_vals.append(lk)

    if len(active_vals) < 2 and target_lufs is None:
        return _restore_waveform(arr, meta)
    anchor = float(target_lufs) if target_lufs is not None else float(np.median(active_vals))

    gain_env = np.ones(total, dtype=np.float64)
    for (s0, s1), lk in zip(spans, measured):
        if lk is None:
            continue
        delta_db = float(np.clip(anchor - lk, -abs(float(max_cut_db)), abs(float(max_boost_db))))
        gain_env[s0:s1] = 10.0 ** (delta_db / 20.0)

    # Smooth gain transitions across clip boundaries with a raised-cosine kernel so changes never step-click.
    ramp_len = max(2, round(float(ramp_ms) * 1e-3 * float(sample_rate)))
    if total > 2 * ramp_len:
        win = 0.5 * (1.0 - np.cos(2.0 * np.pi * (np.arange(ramp_len, dtype=np.float64) + 0.5) / float(ramp_len + 1)))
        win /= win.sum()
        pad_l = ramp_len // 2
        pad_r = ramp_len - 1 - pad_l
        gp = np.pad(gain_env, (pad_l, pad_r), mode="edge")
        fft_n = 1 << (len(gp) + ramp_len - 1).bit_length()
        gain_env = np.fft.irfft(np.fft.rfft(gp, n=fft_n) * np.fft.rfft(win, n=fft_n), n=fft_n)[
            ramp_len - 1:ramp_len - 1 + total
        ]

    return _restore_waveform(arr * gain_env[None, :], meta)


def master_audio(
    audio: tuple[torch.Tensor | np.ndarray, int] | None,
    *,
    loudness_preset: str = "off",
    declick_seams: bool = False,
    balance_clips: bool = False,
    seam_samples: list[int] | tuple[int, ...] = (),
    clip_spans: list[tuple[int, int]] | tuple[tuple[int, int], ...] = (),
    ceiling_dbtp: float = -1.0,
) -> tuple[tuple[torch.Tensor | np.ndarray, int] | None, dict[str, Any]]:
    """Run optional boundary micro-declick, per-clip leveling, ITU-R BS.1770-4 LUFS normalization, and -1.0 dBTP limiting."""
    opts = normalize_options(
        loudness_preset=loudness_preset,
        declick_seams=declick_seams,
        balance_clips=balance_clips,
    )
    if audio is None or audio[0] is None or not audio[1]:
        return audio, {"applied": False}
    if not is_audio_active(opts):
        return audio, {"applied": False}

    waveform, sample_rate = audio
    sr = int(sample_rate)
    work = waveform
    report: dict[str, Any] = {
        "applied": True,
        "loudness_preset": opts["loudness_preset"],
        "declick_seams": opts["declick_seams"],
        "balance_clips": opts["balance_clips"],
    }

    if opts["declick_seams"]:
        work = declick_audio_seams(work, sr, seam_samples=seam_samples, window_ms=4.0, remove_dc=True)

    target_lufs = LOUDNESS_PRESETS[opts["loudness_preset"]]
    if opts["balance_clips"] and len(clip_spans) >= 2:
        work = balance_clip_loudness(work, sr, clip_spans=clip_spans, target_lufs=target_lufs)

    if target_lufs is not None:
        input_lufs = measure_integrated_lufs(work, sr)
        report["input_lufs"] = input_lufs
        if math.isfinite(input_lufs):
            gain_db = float(np.clip(target_lufs - input_lufs, -36.0, 36.0))
            arr, meta = _as_2d_float64(work)
            scaled = arr * (10.0 ** (gain_db / 20.0))
            limited = limit_true_peak(scaled, sr, ceiling_dbtp=ceiling_dbtp)
            # If transient peak limiting attenuated integrated loudness slightly while average headroom remains,
            # perform one bounded post-limiter makeup trim followed by true-peak ceiling enforcement.
            mid_lufs = measure_integrated_lufs(limited, sr)
            if math.isfinite(mid_lufs) and (target_lufs - mid_lufs) > 0.08:
                makeup_db = min(3.0, target_lufs - mid_lufs)
                lim_arr, _ = _as_2d_float64(limited)
                limited = limit_true_peak(lim_arr * (10.0 ** (makeup_db / 20.0)), sr, ceiling_dbtp=ceiling_dbtp)
            work = _restore_waveform(limited, meta)
            report["output_lufs"] = measure_integrated_lufs(work, sr)
            report["true_peak_dbtp"] = measure_true_peak_dbtp(work, sr)

    return (work, sr), report


# ---------------------------------------------------------------------------
# Audio seam & clip-span layout helpers for full_video, partial_video & tracks
# ---------------------------------------------------------------------------

def audio_layout_for_ordered_parts(
    ordered: list[tuple],
    sample_rate: int,
    *,
    timeline: Any = None,
    has_soundtrack: bool = False,
) -> tuple[list[int], list[tuple[int, int]]]:
    """Compute `(raw_cut_seam_samples, clip_sample_spans)` for `nodes.ordered_parts`."""
    if not ordered or sample_rate <= 0:
        return [], []
    box_by_id = {b.id: b for b in (getattr(timeline, "boxes", None) or [])}
    seam_samples: list[int] = []
    clip_spans: list[tuple[int, int]] = []
    cursor_frames = 0
    for idx, part in enumerate(ordered):
        entry, first, count = part[:3]
        inserted = bool(part[3]) if len(part) > 3 else False
        s0 = sample_at_frame(cursor_frames, sample_rate)
        cursor_frames += int(count)
        s1 = sample_at_frame(cursor_frames, sample_rate)
        clip_spans.append((s0, s1))
        if idx == 0 or has_soundtrack:
            continue
        rec = (entry or {}).get("timeline") or {}
        is_edit = (rec.get("mode") == "edit" or bool((entry or {}).get("candidate"))) and "left" in rec and "right" in rec
        box_obj = box_by_id.get(rec.get("box")) if not (inserted or is_edit) else None
        has_carried_crossfade = (
            not inserted
            and not is_edit
            and int(first) == 0
            and int((entry or {}).get("context_frames") or 0) > 0
            and (box_obj is None or not bool(getattr(box_obj, "cut", False)))
        )
        if not has_carried_crossfade:
            seam_samples.append(s0)
    return seam_samples, ([] if has_soundtrack else clip_spans)


def audio_layout_for_partial(
    found: list[tuple],
    sample_rate: int,
    *,
    timeline: Any = None,
    has_soundtrack: bool = False,
) -> tuple[list[int], list[tuple[int, int]]]:
    """Compute `(raw_cut_seam_samples, clip_sample_spans)` for `partial_video` `found` parts."""
    if not found or sample_rate <= 0 or has_soundtrack:
        return [], []
    boxes = getattr(timeline, "boxes", None) or []
    seam_samples: list[int] = []
    clip_spans: list[tuple[int, int]] = []
    cursor_frames = 0
    idx = 0
    part_num = 0
    while idx < len(found):
        entry, first, count = found[idx]
        if entry is not None:
            s0 = sample_at_frame(cursor_frames, sample_rate)
            cursor_frames += int(count)
            s1 = sample_at_frame(cursor_frames, sample_rate)
            clip_spans.append((s0, s1))
            box_obj = boxes[idx] if idx < len(boxes) else None
            prev_is_rendered = idx > 0 and found[idx - 1][0] is not None
            has_carried_crossfade = (
                part_num > 0
                and prev_is_rendered
                and int(first) == 0
                and int(entry.get("context_frames") or 0) > 0
                and (box_obj is None or not bool(getattr(box_obj, "cut", False)))
            )
            if part_num > 0 and not has_carried_crossfade:
                seam_samples.append(s0)
            idx += 1
            part_num += 1
            continue
        run_start, run_count = first, count
        idx += 1
        while idx < len(found) and found[idx][0] is None and found[idx][1] == run_start + run_count:
            run_count += found[idx][2]
            idx += 1
        s0 = sample_at_frame(cursor_frames, sample_rate)
        cursor_frames += int(run_count)
        s1 = sample_at_frame(cursor_frames, sample_rate)
        clip_spans.append((s0, s1))
        if part_num > 0:
            seam_samples.append(s0)
        part_num += 1
    return seam_samples, clip_spans


def audio_layout_for_track_rows(
    rows: list[dict[str, Any]],
    entries: dict[str, dict[str, Any]],
    sample_rate: int,
    *,
    parsed: Any = None,
    has_soundtrack: bool = False,
) -> tuple[list[int], list[tuple[int, int]]]:
    """Compute `(raw_cut_seam_samples, clip_sample_spans)` for `track_output` rows."""
    from . import timeline as rules

    if not rows or sample_rate <= 0 or has_soundtrack:
        return [], []
    box_index = {b.id: idx for idx, b in enumerate(getattr(parsed, "boxes", None) or [])}
    seam_samples: list[int] = []
    clip_spans: list[tuple[int, int]] = []
    cursor_frames = 0
    prev_sound_id: str | None = None
    for idx, row in enumerate(rows):
        count = int(row["outputEnd"] - row["outputStart"])
        s0 = sample_at_frame(cursor_frames, sample_rate)
        cursor_frames += count
        s1 = sample_at_frame(cursor_frames, sample_rate)
        clip_spans.append((s0, s1))
        sound_id = row.get("sound")
        entry = entries.get(sound_id)
        is_bridge = bool(sound_id and str(sound_id).startswith("bridge:"))
        is_source = sound_id == "source"
        break_seam = bool(is_bridge or is_source or entry is None)
        continues_prev = (
            idx > 0
            and not break_seam
            and prev_sound_id in box_index
            and sound_id in box_index
            and not parsed.boxes[box_index[sound_id]].cut
            and rules.previous_index(parsed, box_index[sound_id]) == box_index[prev_sound_id]
            and int((entry or {}).get("context_frames") or 0) > 0
        )
        if idx > 0 and not continues_prev:
            seam_samples.append(s0)
        prev_sound_id = None if break_seam else sound_id
    return seam_samples, clip_spans
