"""Shared regression gate logic for ``train.py``, ``evaluate.py``, and ``package.py``."""

from __future__ import annotations

import math
import numbers
from typing import Any

DIT_LORA_REGRESSION_METRICS: tuple[str, ...] = (
    "val_post_seam_x0_mse",
    "val_cross_seam_velocity_l1",
    "val_rf_velocity_mse",
)


def _is_non_finite_number(value: Any) -> bool:
    """Return True if ``value`` is a real floating-point number that is NaN or Inf."""
    if isinstance(value, (bool, int)):
        return False
    if isinstance(value, numbers.Real):
        return not math.isfinite(float(value))
    return False


def find_non_finite_metrics(metrics: dict[str, Any] | None) -> list[str]:
    """Return sorted metric keys whose raw values are non-finite (``NaN`` or ``Inf``)."""
    if not isinstance(metrics, dict):
        return []
    return sorted(str(key) for key, value in metrics.items() if _is_non_finite_number(value))


def _check_dit_lora_regression(
    before: dict[str, float | None],
    after: dict[str, float | None],
) -> tuple[bool, list[str], float]:
    """Compare DiT LoRA validation metrics against baseline (all lower-is-better).

    Returns ``(passed, reasons, normalized_score)`` where ``passed`` is True iff all
    tracked metrics are finite, none regressed above baseline, and at least one metric
    strictly improved.
    """
    reasons: list[str] = []
    ratios: list[float] = []
    improved_any = False
    compared = 0
    non_finite_seen = False

    for key in DIT_LORA_REGRESSION_METRICS:
        if key not in before or key not in after:
            continue
        b_raw = before[key]
        a_raw = after[key]
        b_val = float("nan") if b_raw is None else float(b_raw)
        a_val = float("nan") if a_raw is None else float(a_raw)
        compared += 1
        if not math.isfinite(b_val) or not math.isfinite(a_val):
            non_finite_seen = True
            reasons.append(f"{key} non-finite: after={a_val}, before={b_val}")
            continue
        if a_val > b_val:
            reasons.append(f"{key} regressed: after={a_val:.5f} > before={b_val:.5f} (delta={a_val - b_val:+.5f})")
        elif a_val < b_val:
            improved_any = True
        denom = abs(b_val)
        ratios.append((a_val / denom) if denom > 1e-8 else a_val)

    if compared > 0 and not reasons and not improved_any:
        reasons.append("no validation metric improved over baseline")

    if non_finite_seen or not ratios:
        score = float("inf")
    else:
        score = float(sum(ratios) / len(ratios))
        if not math.isfinite(score):
            score = float("inf")
    return (len(reasons) == 0), reasons, score


def evaluate_regression_gate(
    metrics: dict[str, Any],
    *,
    allow_regression: bool = False,
    packaging_requested: bool = False,
    used_train_split_fallback: bool = False,
) -> dict[str, Any]:
    """Evaluate pre-packaging regression gate from flat ``*_before``/``*_after`` metrics.

    Fails when:
    - ``val_eval_windows`` is present and ``<= 0``,
    - ``used_train_split_fallback`` is true (no held-out test windows were evaluated),
    - any raw metric value in ``metrics`` is non-finite (``NaN`` or ``Inf``), or
    - any tracked DiT LoRA metric regresses or fails to improve over baseline.
    """
    val_eval_windows = metrics.get("val_eval_windows")
    if val_eval_windows is not None and int(val_eval_windows) <= 0:
        reasons = ["no held-out validation windows available to evaluate"]
        overridden = bool(allow_regression)
        blocked_packaging = bool(packaging_requested and not allow_regression)
        return {
            "checked": True,
            "passed": False,
            "allow_regression": bool(allow_regression),
            "overridden": overridden,
            "blocked_packaging": blocked_packaging,
            "reasons": reasons,
        }

    fallback_used = bool(used_train_split_fallback or metrics.get("used_train_split_fallback") is True)
    reasons: list[str] = []
    checked = False

    if fallback_used:
        checked = True
        reasons.append("evaluation fell back to training split (no held-out test windows available)")

    before: dict[str, float] = {}
    after: dict[str, float] = {}
    tracked_raw_keys: set[str] = set()
    for key in DIT_LORA_REGRESSION_METRICS:
        b_key = f"{key}_before"
        a_key = f"{key}_after"
        if b_key in metrics and a_key in metrics:
            tracked_raw_keys.add(b_key)
            tracked_raw_keys.add(a_key)
            b_raw = metrics[b_key]
            a_raw = metrics[a_key]
            before[key] = float("nan") if b_raw is None else float(b_raw)
            after[key] = float("nan") if a_raw is None else float(a_raw)

    if before:
        checked = True
        _, lora_reasons, _ = _check_dit_lora_regression(before, after)
        reasons.extend(lora_reasons)

    non_finite_keys = [k for k in find_non_finite_metrics(metrics) if k not in tracked_raw_keys]
    if non_finite_keys:
        checked = True
        for key in non_finite_keys:
            reasons.append(f"{key} non-finite: {metrics[key]}")

    if not checked:
        return {
            "checked": False,
            "passed": True,
            "allow_regression": bool(allow_regression),
            "overridden": False,
            "blocked_packaging": False,
            "reasons": [],
        }

    passed = len(reasons) == 0
    overridden = bool(not passed and allow_regression)
    blocked_packaging = bool(packaging_requested and not passed and not allow_regression)
    return {
        "checked": True,
        "passed": bool(passed),
        "allow_regression": bool(allow_regression),
        "overridden": overridden,
        "blocked_packaging": blocked_packaging,
        "reasons": reasons,
    }
