"""Shared regression gate logic for ``train.py``, ``evaluate.py``, and ``package.py``."""

from __future__ import annotations

from decimal import Decimal
import math
import numbers
from typing import Any

DIT_LORA_REGRESSION_METRICS: tuple[str, ...] = (
    "val_post_seam_x0_mse",
    "val_cross_seam_velocity_l1",
    "val_rf_velocity_mse",
)


def _is_non_finite_number(value: Any) -> bool:
    """Return True if ``value`` is a non-finite number (``NaN`` or ``Inf``)."""
    if isinstance(value, (bool, int)):
        return False
    if isinstance(value, Decimal):
        return not value.is_finite()
    if isinstance(value, complex):
        return not (math.isfinite(value.real) and math.isfinite(value.imag))
    if isinstance(value, numbers.Real):
        try:
            return not math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return True
    if isinstance(value, numbers.Complex):
        try:
            return not (math.isfinite(float(value.real)) and math.isfinite(float(value.imag)))
        except (TypeError, ValueError, OverflowError):
            return True
    return False


def _parse_finite_real(value: Any) -> tuple[float, bool]:
    """Convert a real numeric value (excluding ``bool``) to a finite ``float``."""
    if value is None or isinstance(value, bool):
        return float("nan"), False
    if isinstance(value, Decimal):
        if not value.is_finite():
            return float("nan"), False
        try:
            val = float(value)
        except (TypeError, ValueError, OverflowError):
            return float("nan"), False
        return (val, True) if math.isfinite(val) else (float("nan"), False)
    if isinstance(value, numbers.Real):
        try:
            val = float(value)
        except (TypeError, ValueError, OverflowError):
            return float("nan"), False
        return (val, True) if math.isfinite(val) else (float("nan"), False)
    return float("nan"), False


def _collect_non_finite_items(obj: Any, prefix: str = "") -> list[tuple[str, Any]]:
    items: list[tuple[str, Any]] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            key_str = str(key)
            path = f"{prefix}.{key_str}" if prefix else key_str
            if _is_non_finite_number(value):
                items.append((path, value))
            elif isinstance(value, (dict, list, tuple)):
                items.extend(_collect_non_finite_items(value, path))
    elif isinstance(obj, (list, tuple)):
        for idx, value in enumerate(obj):
            path = f"{prefix}[{idx}]"
            if _is_non_finite_number(value):
                items.append((path, value))
            elif isinstance(value, (dict, list, tuple)):
                items.extend(_collect_non_finite_items(value, path))
    elif _is_non_finite_number(obj):
        items.append((prefix or "<root>", obj))
    return items


def find_non_finite_metric_items(metrics: Any) -> list[tuple[str, Any]]:
    """Return sorted ``(path, value)`` pairs for non-finite numbers anywhere in ``metrics``."""
    if not isinstance(metrics, (dict, list, tuple)):
        return []
    return sorted(_collect_non_finite_items(metrics), key=lambda item: item[0])


def find_non_finite_metrics(metrics: Any) -> list[str]:
    """Return sorted dotted/indexed paths whose raw values are non-finite (``NaN`` or ``Inf``)."""
    return [path for path, _ in find_non_finite_metric_items(metrics)]


def sanitize_json_value(obj: Any) -> Any:
    """Convert non-finite numbers recursively to ``None`` for strict RFC 8259 JSON."""
    if isinstance(obj, (bool, int)):
        return obj
    if isinstance(obj, Decimal):
        if obj.is_finite():
            val = float(obj)
            return val if math.isfinite(val) else None
        return None
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, numbers.Real):
        try:
            val = float(obj)
        except (TypeError, ValueError, OverflowError):
            return None
        return val if math.isfinite(val) else None
    if isinstance(obj, dict):
        return {k: sanitize_json_value(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_json_value(v) for v in obj]
    return obj


def _check_dit_lora_regression(
    before: dict[str, Any],
    after: dict[str, Any],
) -> tuple[bool, list[str], float]:
    """Compare DiT LoRA validation metrics against baseline (all lower-is-better).

    Returns ``(passed, reasons, normalized_score)`` where ``passed`` is True iff all
    tracked metrics are finite real numbers (excluding ``bool``), none regressed above
    baseline, and at least one metric strictly improved.
    """
    reasons: list[str] = []
    ratios: list[float] = []
    improved_any = False
    compared = 0
    non_finite_seen = False

    for key in DIT_LORA_REGRESSION_METRICS:
        has_b = key in before
        has_a = key in after
        if not has_b and not has_a:
            continue
        if not has_b or not has_a:
            compared += 1
            non_finite_seen = True
            reasons.append(f"{key} incomplete pair: after={after.get(key)!r}, before={before.get(key)!r}")
            continue
        b_raw = before[key]
        a_raw = after[key]
        b_val, b_ok = _parse_finite_real(b_raw)
        a_val, a_ok = _parse_finite_real(a_raw)
        compared += 1
        if not b_ok or not a_ok:
            non_finite_seen = True
            reasons.append(f"{key} non-finite: after={a_raw!r}, before={b_raw!r}")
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
    - ``val_eval_windows`` is present and ``<= 0`` (or invalid/non-finite),
    - ``used_train_split_fallback`` is true (no held-out test windows were evaluated),
    - any raw metric value in ``metrics`` (including nested structures) is non-finite (``NaN`` or ``Inf``),
    - any tracked DiT LoRA metric pair is incomplete, non-numeric, or non-finite, or
    - any tracked DiT LoRA metric regresses or fails to improve over baseline.

    Non-finite / invalid numeric metrics cannot be overridden via ``allow_regression``.
    """
    if not isinstance(metrics, dict):
        metrics = {}

    reasons: list[str] = []
    checked = False
    has_non_finite = False
    no_val_windows = False

    val_eval_windows = metrics.get("val_eval_windows")
    if val_eval_windows is not None:
        if isinstance(val_eval_windows, bool):
            checked = True
            has_non_finite = True
            reasons.append(f"val_eval_windows invalid: {val_eval_windows!r}")
        elif isinstance(val_eval_windows, int):
            if val_eval_windows <= 0:
                checked = True
                no_val_windows = True
                reasons.append("no held-out validation windows available to evaluate")
        elif _is_non_finite_number(val_eval_windows):
            checked = True
            has_non_finite = True
            reasons.append(f"val_eval_windows non-finite: {val_eval_windows!r}")
        elif isinstance(val_eval_windows, (numbers.Real, Decimal)):
            val_f, ok = _parse_finite_real(val_eval_windows)
            if not ok:
                checked = True
                has_non_finite = True
                reasons.append(f"val_eval_windows non-finite: {val_eval_windows!r}")
            elif not val_f.is_integer():
                checked = True
                has_non_finite = True
                reasons.append(f"val_eval_windows invalid: {val_eval_windows!r}")
            elif int(val_f) <= 0:
                checked = True
                no_val_windows = True
                reasons.append("no held-out validation windows available to evaluate")
        else:
            checked = True
            has_non_finite = True
            reasons.append(f"val_eval_windows invalid: {val_eval_windows!r}")

    fallback_used = bool(used_train_split_fallback or metrics.get("used_train_split_fallback") is True)
    if fallback_used:
        checked = True
        reasons.append("evaluation fell back to training split (no held-out test windows available)")

    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    tracked_raw_keys: set[str] = set()
    for key in DIT_LORA_REGRESSION_METRICS:
        b_key = f"{key}_before"
        a_key = f"{key}_after"
        has_b = b_key in metrics
        has_a = a_key in metrics
        if has_b and has_a:
            tracked_raw_keys.add(b_key)
            tracked_raw_keys.add(a_key)
            before[key] = metrics[b_key]
            after[key] = metrics[a_key]
        elif has_b or has_a:
            checked = True
            present_key = b_key if has_b else a_key
            missing_key = a_key if has_b else b_key
            present_val = metrics[present_key]
            tracked_raw_keys.add(present_key)
            reasons.append(
                f"{key} incomplete pair: missing {missing_key} (found {present_key}={present_val!r})"
            )
            _, present_ok = _parse_finite_real(present_val)
            if not present_ok and not (no_val_windows and present_val is None):
                has_non_finite = True

    if before:
        all_none_empty_val = no_val_windows and all(
            before[k] is None and after[k] is None for k in before
        )
        if not all_none_empty_val:
            checked = True
            _, lora_reasons, _ = _check_dit_lora_regression(before, after)
            reasons.extend(lora_reasons)
            for k in before:
                b_raw = before[k]
                a_raw = after[k]
                _, b_ok = _parse_finite_real(b_raw)
                _, a_ok = _parse_finite_real(a_raw)
                if not b_ok or not a_ok:
                    if not (no_val_windows and b_raw is None and a_raw is None):
                        has_non_finite = True

    for path, val in find_non_finite_metric_items(metrics):
        has_non_finite = True
        if path not in tracked_raw_keys and path != "val_eval_windows":
            checked = True
            reasons.append(f"{path} non-finite: {val}")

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
    overridden = bool(not passed and allow_regression and not has_non_finite)
    blocked_packaging = bool(packaging_requested and not passed and not overridden)
    return {
        "checked": True,
        "passed": bool(passed),
        "allow_regression": bool(allow_regression),
        "overridden": overridden,
        "blocked_packaging": blocked_packaging,
        "reasons": reasons,
    }
