"""Shared regression gate logic for ``train.py``, ``evaluate.py``, and ``package.py``."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import math
import numbers
import re
from typing import Any

DIT_LORA_REGRESSION_METRICS: tuple[str, ...] = (
    "val_post_seam_x0_mse",
    "val_cross_seam_velocity_l1",
    "val_rf_velocity_mse",
)

DIT_LORA_EULER_METRIC_KEYS: tuple[str, ...] = (
    "val_euler_x0_mse",
    "val_euler_cross_seam_velocity_l1",
    "val_euler_hf_grad_ratio",
)

SEAM_ADAPTER_REGRESSION_METRICS: tuple[str, ...] = (
    "perturbed_seam_psnr_db",
    "real_pairs_seam_pop_ratio",
    "real_pairs_luma_step_u8",
)

VAE_CALIBRATOR_HOP_METRIC_DIRECTIONS: dict[str, str] = {
    "psnr_db": "higher",
    "ssim": "higher",
    "delta_e76": "lower",
    "latent_mse": "lower",
}

_VAE_HOP_PAIR_RE = re.compile(
    r"^(stage_a2_hop\d+_(psnr_db|ssim|delta_e76|latent_mse))_(before|after)$"
)


@dataclass(frozen=True)
class PairMetricRule:
    """Directional comparison rule for a ``<key>_before`` / ``<key>_after`` metric pair."""

    key: str
    direction: str  # "lower" | "higher" | "bounded_ratio"
    target: float | None = None
    low: float | None = None
    high: float | None = None
    allow_both_none: bool = False


@dataclass(frozen=True)
class InvariantRule:
    """Upper-bound / equality invariant rule for a single scalar metric."""

    key: str
    max_value: float = 0.0
    min_value: float = 0.0
    non_overridable: bool = True


@dataclass(frozen=True)
class GateProfile:
    """Built-in regression gate profile for a trainable artifact kind."""

    kind: str
    pair_rules: tuple[PairMetricRule, ...] = ()
    invariant_rules: tuple[InvariantRule, ...] = ()


GATE_PROFILES: dict[str, GateProfile] = {
    "dit_lora": GateProfile(
        kind="dit_lora",
        pair_rules=(
            PairMetricRule("val_post_seam_x0_mse", direction="lower"),
            PairMetricRule("val_cross_seam_velocity_l1", direction="lower"),
            PairMetricRule("val_rf_velocity_mse", direction="lower"),
            PairMetricRule("val_euler_x0_mse", direction="lower"),
            PairMetricRule("val_euler_cross_seam_velocity_l1", direction="lower"),
            PairMetricRule(
                "val_euler_hf_grad_ratio",
                direction="bounded_ratio",
                target=1.0,
                low=0.85,
                high=1.15,
            ),
        ),
    ),
    "seam_adapter": GateProfile(
        kind="seam_adapter",
        pair_rules=(
            PairMetricRule("perturbed_seam_psnr_db", direction="higher", allow_both_none=True),
            PairMetricRule("real_pairs_seam_pop_ratio", direction="lower", allow_both_none=True),
            PairMetricRule("real_pairs_luma_step_u8", direction="lower", allow_both_none=True),
        ),
        invariant_rules=(
            InvariantRule("max_carry_err", min_value=0.0, max_value=0.0, non_overridable=True),
        ),
    ),
    "vae_calibrator": GateProfile(
        kind="vae_calibrator",
    ),
}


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
    """Compare DiT LoRA validation metrics against baseline using ``GATE_PROFILES['dit_lora']``.

    Returns ``(passed, reasons, normalized_score)`` where ``passed`` is True iff all
    present tracked metrics are finite real numbers (excluding ``bool``), none regressed
    under their profile rules (including Euler rollout rules when present), and at least
    one metric strictly improved.
    """
    reasons: list[str] = []
    ratios: list[float] = []
    improved_any = False
    compared = 0
    non_finite_seen = False

    for rule in GATE_PROFILES["dit_lora"].pair_rules:
        key = rule.key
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
        reg_reason, improved = _evaluate_pair_rule(rule, b_val, a_val)
        if reg_reason is not None:
            reasons.append(reg_reason)
        if improved:
            improved_any = True
        if rule.direction == "lower":
            denom = abs(b_val)
            ratios.append((a_val / denom) if denom > 1e-8 else a_val)
        elif rule.direction == "bounded_ratio":
            target = 1.0 if rule.target is None else float(rule.target)
            ratios.append(1.0 + abs(a_val - target))
        elif rule.direction == "higher":
            denom = abs(a_val)
            ratios.append((b_val / denom) if denom > 1e-8 else -a_val)

    if compared > 0 and not reasons and not improved_any:
        reasons.append("no validation metric improved over baseline")

    if non_finite_seen or not ratios:
        score = float("inf")
    else:
        score = float(sum(ratios) / len(ratios))
        if not math.isfinite(score):
            score = float("inf")
    return (len(reasons) == 0), reasons, score


def _infer_gate_kinds(metrics: dict[str, Any]) -> list[str]:
    """Infer matching built-in gate profile kind(s) from metric key prefixes/patterns."""
    matched: list[str] = []
    keys = [str(k) for k in metrics.keys()]
    if any(
        k.startswith(("val_post_seam_", "val_cross_seam_", "val_rf_", "val_euler_"))
        for k in keys
    ):
        matched.append("dit_lora")
    if any(
        k == "max_carry_err" or k.startswith(("perturbed_seam_", "real_pairs_"))
        for k in keys
    ):
        matched.append("seam_adapter")
    if any(_VAE_HOP_PAIR_RE.match(k) for k in keys):
        matched.append("vae_calibrator")
    return matched


def _resolve_profile_rules(
    metrics: dict[str, Any],
    kind: str | None,
) -> tuple[list[PairMetricRule], list[InvariantRule]]:
    """Return pair and invariant rules for ``kind`` (or inferred profile(s) when ``kind`` is omitted)."""
    if kind is not None:
        norm_kind = str(kind).strip()
        active_kinds = [norm_kind] if norm_kind in GATE_PROFILES else []
    else:
        active_kinds = _infer_gate_kinds(metrics)

    pair_rules: list[PairMetricRule] = []
    invariant_rules: list[InvariantRule] = []
    seen_pair_keys: set[str] = set()
    seen_inv_keys: set[str] = set()

    for active_kind in active_kinds:
        profile = GATE_PROFILES[active_kind]
        for rule in profile.pair_rules:
            if rule.key not in seen_pair_keys:
                seen_pair_keys.add(rule.key)
                pair_rules.append(rule)
        for inv_rule in profile.invariant_rules:
            if inv_rule.key not in seen_inv_keys:
                seen_inv_keys.add(inv_rule.key)
                invariant_rules.append(inv_rule)
        if active_kind == "vae_calibrator":
            for raw_key in sorted(str(k) for k in metrics.keys()):
                match = _VAE_HOP_PAIR_RE.match(raw_key)
                if match:
                    base_key = match.group(1)
                    metric_name = match.group(2)
                    if base_key not in seen_pair_keys:
                        seen_pair_keys.add(base_key)
                        pair_rules.append(
                            PairMetricRule(
                                base_key,
                                direction=VAE_CALIBRATOR_HOP_METRIC_DIRECTIONS[metric_name],
                            )
                        )

    return pair_rules, invariant_rules


def _evaluate_pair_rule(
    rule: PairMetricRule,
    b_val: float,
    a_val: float,
) -> tuple[str | None, bool]:
    """Compare finite ``(b_val, a_val)`` under ``rule`` and return ``(regression_reason, improved)``."""
    if rule.direction == "lower":
        if a_val > b_val:
            return (
                f"{rule.key} regressed: after={a_val:.5f} > before={b_val:.5f} (delta={a_val - b_val:+.5f})",
                False,
            )
        return None, (a_val < b_val)

    if rule.direction == "higher":
        if a_val < b_val:
            return (
                f"{rule.key} regressed: after={a_val:.5f} < before={b_val:.5f} (delta={a_val - b_val:+.5f})",
                False,
            )
        return None, (a_val > b_val)

    if rule.direction == "bounded_ratio":
        target = 1.0 if rule.target is None else float(rule.target)
        low = 0.85 if rule.low is None else float(rule.low)
        high = 1.15 if rule.high is None else float(rule.high)
        dist_b = abs(b_val - target)
        dist_a = abs(a_val - target)
        if (a_val < low or a_val > high) and dist_a > dist_b:
            return (
                f"{rule.key} regressed: after={a_val:.5f} outside [{low:.2f}, {high:.2f}] "
                f"(before={b_val:.5f}, target={target:.2f})",
                False,
            )
        return None, (dist_a < dist_b)

    raise ValueError(f"Unsupported PairMetricRule direction: {rule.direction!r}")


def evaluate_regression_gate(
    metrics: dict[str, Any],
    *,
    kind: str | None = None,
    allow_regression: bool = False,
    packaging_requested: bool = False,
    used_train_split_fallback: bool = False,
    allow_after_only_pairs: bool = False,
) -> dict[str, Any]:
    """Evaluate pre-packaging regression gate from flat ``*_before``/``*_after`` metrics and invariants.

    Fails when:
    - ``val_eval_windows`` is present and ``<= 0`` (or invalid/non-finite),
    - ``used_train_split_fallback`` is true (no held-out test windows were evaluated),
    - any raw metric value in ``metrics`` (including nested structures) is non-finite (``NaN`` or ``Inf``),
    - any tracked hard invariant (e.g. ``max_carry_err == 0.0``) is violated,
    - any tracked metric pair for ``kind`` (or inferred profile) is incomplete, non-numeric, or non-finite
      (unless ``allow_after_only_pairs=True`` and the payload contains only finite ``*_after`` values with
      no ``*_before`` baseline keys), or
    - any tracked metric regresses or fails to improve over baseline.

    Non-finite / invalid numeric metrics and hard invariant failures (e.g. ``max_carry_err > 0.0``)
    cannot be overridden via ``allow_regression``.
    """
    if not isinstance(metrics, dict):
        metrics = {}

    reasons: list[str] = []
    checked = False
    has_non_overridable = False
    no_val_windows = False

    val_eval_windows = metrics.get("val_eval_windows")
    if val_eval_windows is not None:
        if isinstance(val_eval_windows, bool):
            checked = True
            has_non_overridable = True
            reasons.append(f"val_eval_windows invalid: {val_eval_windows!r}")
        elif isinstance(val_eval_windows, int):
            if val_eval_windows <= 0:
                checked = True
                no_val_windows = True
                reasons.append("no held-out validation windows available to evaluate")
        elif _is_non_finite_number(val_eval_windows):
            checked = True
            has_non_overridable = True
            reasons.append(f"val_eval_windows non-finite: {val_eval_windows!r}")
        elif isinstance(val_eval_windows, (numbers.Real, Decimal)):
            val_f, ok = _parse_finite_real(val_eval_windows)
            if not ok:
                checked = True
                has_non_overridable = True
                reasons.append(f"val_eval_windows non-finite: {val_eval_windows!r}")
            elif not val_f.is_integer():
                checked = True
                has_non_overridable = True
                reasons.append(f"val_eval_windows invalid: {val_eval_windows!r}")
            elif int(val_f) <= 0:
                checked = True
                no_val_windows = True
                reasons.append("no held-out validation windows available to evaluate")
        else:
            checked = True
            has_non_overridable = True
            reasons.append(f"val_eval_windows invalid: {val_eval_windows!r}")

    fallback_used = bool(used_train_split_fallback or metrics.get("used_train_split_fallback") is True)
    if fallback_used:
        checked = True
        reasons.append("evaluation fell back to training split (no held-out test windows available)")

    pair_rules, invariant_rules = _resolve_profile_rules(metrics, kind)
    tracked_raw_keys: set[str] = set()

    for inv_rule in invariant_rules:
        if inv_rule.key not in metrics:
            continue
        checked = True
        tracked_raw_keys.add(inv_rule.key)
        raw_val = metrics[inv_rule.key]
        val, ok = _parse_finite_real(raw_val)
        if not ok:
            has_non_overridable = True
            reasons.append(f"{inv_rule.key} non-finite: {raw_val!r}")
        elif val < inv_rule.min_value or val > inv_rule.max_value:
            if inv_rule.non_overridable:
                has_non_overridable = True
            if inv_rule.min_value == inv_rule.max_value:
                reasons.append(
                    f"{inv_rule.key} invariant violated: {val:.6g} != {inv_rule.max_value:.6g}"
                )
            else:
                reasons.append(
                    f"{inv_rule.key} invariant violated: {val:.6g} outside "
                    f"[{inv_rule.min_value:.6g}, {inv_rule.max_value:.6g}]"
                )

    has_any_before = any(f"{rule.key}_before" in metrics for rule in pair_rules)
    present_pairs: list[tuple[PairMetricRule, Any, Any]] = []
    skipped_both_none_pairs = 0
    for rule in pair_rules:
        b_key = f"{rule.key}_before"
        a_key = f"{rule.key}_after"
        has_b = b_key in metrics
        has_a = a_key in metrics
        if has_b and has_a:
            tracked_raw_keys.add(b_key)
            tracked_raw_keys.add(a_key)
            b_raw = metrics[b_key]
            a_raw = metrics[a_key]
            if rule.allow_both_none and b_raw is None and a_raw is None:
                skipped_both_none_pairs += 1
                continue
            present_pairs.append((rule, b_raw, a_raw))
        elif has_b or has_a:
            if allow_after_only_pairs and not has_any_before and has_a and not has_b:
                present_val = metrics[a_key]
                tracked_raw_keys.add(a_key)
                _, present_ok = _parse_finite_real(present_val)
                if not present_ok and not (no_val_windows and present_val is None):
                    checked = True
                    has_non_overridable = True
                    if _is_non_finite_number(present_val):
                        reasons.append(f"{a_key} non-finite: {present_val}")
                    else:
                        reasons.append(f"{a_key} invalid: {present_val!r}")
                continue
            checked = True
            present_key = b_key if has_b else a_key
            missing_key = a_key if has_b else b_key
            present_val = metrics[present_key]
            tracked_raw_keys.add(present_key)
            reasons.append(
                f"{rule.key} incomplete pair: missing {missing_key} (found {present_key}={present_val!r})"
            )
            _, present_ok = _parse_finite_real(present_val)
            if not present_ok and not (no_val_windows and present_val is None):
                has_non_overridable = True
                if _is_non_finite_number(present_val):
                    reasons.append(f"{present_key} non-finite: {present_val}")

    if present_pairs:
        all_none_empty_val = no_val_windows and all(
            b_raw is None and a_raw is None for _, b_raw, a_raw in present_pairs
        )
        if not all_none_empty_val:
            checked = True
            pair_reasons: list[str] = []
            improved_any = False
            for rule, b_raw, a_raw in present_pairs:
                b_val, b_ok = _parse_finite_real(b_raw)
                a_val, a_ok = _parse_finite_real(a_raw)
                if not b_ok or not a_ok:
                    pair_reasons.append(f"{rule.key} non-finite: after={a_raw!r}, before={b_raw!r}")
                    if not (no_val_windows and b_raw is None and a_raw is None):
                        has_non_overridable = True
                    continue
                reg_reason, improved = _evaluate_pair_rule(rule, b_val, a_val)
                if reg_reason is not None:
                    pair_reasons.append(reg_reason)
                if improved:
                    improved_any = True
            if not pair_reasons and not improved_any:
                pair_reasons.append("no validation metric improved over baseline")
            reasons.extend(pair_reasons)
    elif skipped_both_none_pairs > 0:
        checked = True
        reasons.append("no measurable validation metric pairs available to evaluate")

    for path, val in find_non_finite_metric_items(metrics):
        has_non_overridable = True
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
    overridden = bool(not passed and allow_regression and not has_non_overridable)
    blocked_packaging = bool(packaging_requested and not passed and not overridden)
    return {
        "checked": True,
        "passed": bool(passed),
        "allow_regression": bool(allow_regression),
        "overridden": overridden,
        "blocked_packaging": blocked_packaging,
        "reasons": reasons,
    }
