"""Zero-dependency gate definitions and CLI/limit parsing helpers for H3 continuity benchmarks.

Kept strictly pure-stdlib so isolated training environments (e.g. Colab without PyAV/numpy)
can build CLI parsers and validate gate arguments without importing `h3_continuity.benchmark`.
"""

from __future__ import annotations

import math
from typing import Any


def _finite_float(value: Any) -> float | None:
    """Convert `value` to a finite float, returning `None` for None, bool, non-numeric, or non-finite values."""
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def sanitize_gate_limits(mapping: dict[str, Any]) -> dict[str, float | str]:
    """Convert a mapping of gate limits into strictly JSON-safe finite floats or string fallbacks."""
    safe: dict[str, float | str] = {}
    for k, v in mapping.items():
        fval = _finite_float(v)
        safe[str(k)] = fval if fval is not None else str(v)
    return safe


def _parse_kv_gates(items: list[str] | None) -> dict[str, float]:
    parsed: dict[str, float] = {}
    for raw in items or []:
        text = str(raw).strip()
        if "=" not in text:
            raise ValueError(f"Expected KEY=VALUE for gate specification, got {raw!r}.")
        k, v = text.split("=", 1)
        k = k.strip()
        if not k:
            raise ValueError(f"Gate key must be non-empty in {raw!r}.")
        try:
            val = float(v.strip())
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Gate value for {k!r} must be numeric, got {v!r}.") from exc
        except OverflowError as exc:
            raise ValueError(f"Gate value for {k!r} must be finite, got {v!r}.") from exc
        if not math.isfinite(val):
            raise ValueError(f"Gate value for {k!r} must be finite, got {v!r}.")
        parsed[k] = val
    return parsed


_CLI_GATE_FLAGS: tuple[tuple[str, str, str], ...] = (
    ("--max-delta-e", "max_delta_e", "threshold gate: max ΔE76"),
    ("--max-mean-delta-e", "max_mean_delta_e", "threshold gate: mean ΔE76"),
    ("--max-crackle", "max_crackle", "threshold gate: mean crackle"),
    ("--max-crush16", "max_crush16", "threshold gate: mean crush16 fraction (0..1)"),
    ("--max-seam-luma-step", "max_seam_luma_step", "threshold gate: max |seam L* step|"),
    ("--max-overlap-mad", "max_overlap_mad", "threshold gate: max latent overlap MAD"),
    ("--max-boundary-frame-mae", "max_boundary_frame_mae", "threshold gate: max boundary frame MAE"),
    ("--max-chroma-step", "max_chroma_step", "threshold gate: max chroma step Δa*b*"),
    ("--max-wb-shift", "max_wb_shift", "threshold gate: max white-balance shift"),
    ("--max-audio-rms-step-db", "max_audio_rms_step_db", "threshold gate: max audio |RMS step| (dB)"),
    ("--max-audio-sample-jump", "max_audio_sample_jump", "threshold gate: max audio sample jump"),
    ("--max-audio-overlap-lag-ms", "max_audio_overlap_lag_ms", "threshold gate: max audio |overlap lag| (ms)"),
    ("--min-audio-overlap-correlation", "min_audio_overlap_correlation", "threshold gate: min audio overlap correlation"),
    ("--max-phase-mean-delta", "max_phase_mean_delta", "threshold gate: max latent phase mean delta"),
    ("--max-phase-spread-delta", "max_phase_spread_delta", "threshold gate: max latent phase spread delta"),
    ("--max-motion-speed-ratio", "max_motion_speed_ratio", "threshold gate: max motion speed ratio"),
    ("--min-motion-speed-ratio", "min_motion_speed_ratio", "threshold gate: min motion speed ratio"),
    ("--max-post-guide-resets", "max_post_guide_resets", "threshold gate: max post-guide camera resets"),
    ("--max-post-seam-jump-ratio", "max_post_seam_jump_ratio", "threshold gate: max post-seam jump ratio"),
    ("--max-localized-pops", "max_localized_pops", "threshold gate: max localized object pop-ins"),
    ("--max-localized-pop-ratio", "max_localized_pop_ratio", "threshold gate: max localized pop ratio"),
    ("--min-ssim", "min_ssim", "threshold gate: min SSIM plugin mean score"),
    ("--max-lpips", "max_lpips", "threshold gate: max LPIPS plugin mean score"),
    ("--min-face-similarity", "min_face_similarity", "threshold gate: min face_similarity plugin mean score"),
    ("--max-delta-e-slope", "max_delta_e_slope", "threshold gate: max ΔE76 drift slope / segment"),
    ("--max-crackle-slope", "max_crackle_slope", "threshold gate: max crackle drift slope / segment"),
    ("--max-crush16-slope", "max_crush16_slope", "threshold gate: max crush16 drift slope / segment"),
    ("--min-lightness-slope", "min_lightness_slope", "threshold gate: min lightness (L*) drift slope / segment"),
    ("--min-saturation-slope", "min_saturation_slope", "threshold gate: min saturation drift slope / segment"),
    ("--min-texture-slope", "min_texture_slope", "threshold gate: min texture drift slope / segment"),
)


def add_gate_arguments(parser: Any) -> None:
    """Register shared threshold, plugin, and regression gate CLI flags on an ArgumentParser."""
    for flag, dest, help_text in _CLI_GATE_FLAGS:
        parser.add_argument(flag, dest=dest, type=float, default=None, help=help_text)
    parser.add_argument(
        "--gate",
        action="append",
        dest="extra_gates",
        metavar="KEY=VALUE",
        help="Additional gate threshold (e.g. min_plugin:custom=0.8, max_delta:mean_delta_e76=1.0)",
    )
    parser.add_argument(
        "--regression-gate",
        action="append",
        dest="regression_gates",
        metavar="KEY=VALUE",
        help="Baseline-relative max allowed regression (e.g. max_delta_e=1.0, plugin:ssim=0.05)",
    )
    parser.add_argument(
        "--allow-missing-metrics",
        action="store_true",
        help="Opt in to skip missing optional metrics instead of failing closed",
    )


def parse_gate_arguments(args: Any) -> tuple[dict[str, float], dict[str, float], bool]:
    """Extract `(thresholds, regression_thresholds, allow_missing)` from parsed CLI args."""
    thresholds: dict[str, float] = {}
    for flag, dest, _help in _CLI_GATE_FLAGS:
        val = getattr(args, dest, None)
        if val is not None:
            if isinstance(val, bool):
                raise ValueError(f"Gate value for {flag!r} must be numeric, got {val!r}.")
            try:
                fval = float(val)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Gate value for {flag!r} must be numeric, got {val!r}.") from exc
            except OverflowError as exc:
                raise ValueError(f"Gate value for {flag!r} must be finite, got {val!r}.") from exc
            if not math.isfinite(fval):
                raise ValueError(f"Gate value for {flag!r} must be finite, got {val!r}.")
            thresholds[dest] = fval
    thresholds.update(_parse_kv_gates(getattr(args, "extra_gates", None)))
    regression_thresholds = _parse_kv_gates(getattr(args, "regression_gates", None))
    allow_missing = bool(getattr(args, "allow_missing_metrics", False))
    return thresholds, regression_thresholds, allow_missing
