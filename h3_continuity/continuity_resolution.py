"""Shared continuity node resolution for disk-cache hashing and run provenance.

Centralizes active model-branch selection, passthrough input filtering, bundled seam LoRA
resolution, and per-clip ``lora_overrides`` normalization so ``disk_cache.GraphHasher`` and
``run_record.generation`` stay in sync and future continuity widget additions cannot silently
drift across caching and provenance.

This module intentionally avoids top-level imports of ``torch``, ``safetensors``, or ComfyUI
packages so it can be imported in lightweight / host-only environments.
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

WEIGHTS_DIR = Path(__file__).resolve().parent / "weights"
SEAM_LORA_FILENAME = "h3_seam_continuity_lora_v1.safetensors"

# Explicit per-node input classification for schema-drift guardrails.
# Every input declared in `define_schema` for these three continuity nodes MUST be listed here.
CONTINUITY_NODE_INPUTS: dict[str, dict[str, str]] = {
    "H3C_ContinuationModel": {
        "model": "model_branch",
        "continuation_model": "model_branch",
        "segment": "segment_selector",
        "seam_lora_strength": "seam_lora",
        "seam_lora_scoped": "seam_lora",
    },
    "H3C_ClipLoraRouter": {
        "model": "model_branch",
        "continuation_model": "model_branch",
        "segment": "segment_selector",
        "clip": "preserved_input",
        "lora_stack": "preserved_input",
        "seam_lora_strength": "seam_lora",
        "seam_lora_scoped": "seam_lora",
    },
    "H3C_ContinuityProtection": {
        "model": "passthrough_active",
        "latent": "passthrough_active",
        "enabled": "passthrough_active",
        "segment": "segment_selector",
        "strength": "protection_only",
        "mode": "protection_only",
        "attention_balance": "protection_only",
        "attention_blocks": "protection_only",
        "feature_guard": "protection_only",
        "tail_noise_aug": "protection_only",
        "seam_adapter_strength": "protection_only",
        "on_context_windows": "protection_only",
    },
}

PROTECTION_PASSTHROUGH_ALLOWLIST: frozenset[str] = frozenset(
    name for name, role in CONTINUITY_NODE_INPUTS["H3C_ContinuityProtection"].items()
    if role == "passthrough_active"
)
ROUTER_PRESERVED_INPUTS: frozenset[str] = frozenset(
    name for name, role in CONTINUITY_NODE_INPUTS["H3C_ClipLoraRouter"].items()
    if role == "preserved_input"
)
MODEL_BRANCH_NODES: frozenset[str] = frozenset({"H3C_ContinuationModel", "H3C_ClipLoraRouter"})


@dataclass(frozen=True)
class ActiveSeamLora:
    """Resolved bundled seam continuity LoRA configuration on an active continuing clip."""

    name: str
    path: Path
    strength: float | None  # None when strength is a linked node output rather than a literal
    scoped: bool | None  # None when scoped is a linked node output rather than a literal
    strength_is_link: bool = False
    scoped_is_link: bool = False

    def run_record_entry(self) -> dict[str, Any] | None:
        if self.strength_is_link or self.strength is None or self.strength <= 0.0:
            return None
        return {
            "name": self.name,
            "strength": self.strength,
            "scoped": bool(self.scoped),
        }


@dataclass(frozen=True)
class NormalizedLoraOverride:
    """Normalized active per-clip LoRA override entry."""

    name: str
    strength_model: float | None
    strength_clip: float

    def hash_tuple(self) -> tuple[str, float | None, float]:
        return (self.name, self.strength_model, self.strength_clip)

    def run_record_entry(self) -> dict[str, Any]:
        entry: dict[str, Any] = {"name": self.name}
        if self.strength_model is not None:
            entry["strength"] = self.strength_model
        if self.strength_clip != 0.0:
            entry["strength_clip"] = self.strength_clip
        return entry


@dataclass(frozen=True)
class ResolvedContinuityNode:
    """Normalized node inputs and sidecar LoRA/weight metadata for hashing."""

    inputs: dict[str, Any]
    active_model_input: str | None = None
    seam_lora: ActiveSeamLora | None = None
    lora_overrides: tuple[NormalizedLoraOverride, ...] = ()


def is_link(value: Any) -> bool:
    """Return True if `value` is a ComfyUI prompt link `[node_id, slot]`."""
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and isinstance(value[0], (str, int))
        and not isinstance(value[0], bool)
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    )


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        fval = float(value)
        return fval if math.isfinite(fval) else None
    if isinstance(value, str):
        try:
            fval = float(value.strip())
        except ValueError:
            return None
        return fval if math.isfinite(fval) else None
    return None


def seam_lora_filename() -> str:
    lc = sys.modules.get("h3_continuity.learned_continuity")
    if lc is not None and hasattr(lc, "SEAM_LORA_FILENAME"):
        return str(lc.SEAM_LORA_FILENAME)
    return SEAM_LORA_FILENAME


def seam_lora_path() -> Path:
    lc = sys.modules.get("h3_continuity.learned_continuity")
    if lc is not None and hasattr(lc, "WEIGHTS_DIR") and hasattr(lc, "SEAM_LORA_FILENAME"):
        return Path(lc.WEIGHTS_DIR) / str(lc.SEAM_LORA_FILENAME)
    return WEIGHTS_DIR / SEAM_LORA_FILENAME


def active_model_input(inputs: dict[str, Any], continues: bool) -> str:
    """Select the active model input name for H3C_ContinuationModel / H3C_ClipLoraRouter."""
    if continues and is_link(inputs.get("continuation_model")):
        return "continuation_model"
    return "model"


def inactive_model_input(class_type: str | None, inputs: dict[str, Any], continues: bool) -> str | None:
    """Return the unused model input name to prune when traversing upstream links, or None."""
    if class_type not in MODEL_BRANCH_NODES:
        return None
    return "model" if active_model_input(inputs, continues) == "continuation_model" else "continuation_model"


def resolve_seam_lora(inputs: dict[str, Any], continues: bool) -> ActiveSeamLora | None:
    """Resolve active bundled seam LoRA settings on H3C_ContinuationModel / H3C_ClipLoraRouter.

    Returns None whenever `continues` is False or `seam_lora_strength` is absent / <= 0.
    """
    if not continues:
        return None
    raw_strength = inputs.get("seam_lora_strength")
    raw_scoped = inputs.get("seam_lora_scoped", False)
    if is_link(raw_strength):
        return ActiveSeamLora(
            name=seam_lora_filename(),
            path=seam_lora_path(),
            strength=None,
            scoped=None if is_link(raw_scoped) else bool(raw_scoped),
            strength_is_link=True,
            scoped_is_link=is_link(raw_scoped),
        )
    strength = _finite_float(raw_strength)
    if strength is None or strength <= 0.0:
        return None
    return ActiveSeamLora(
        name=seam_lora_filename(),
        path=seam_lora_path(),
        strength=strength,
        scoped=None if is_link(raw_scoped) else bool(raw_scoped),
        strength_is_link=False,
        scoped_is_link=is_link(raw_scoped),
    )


def normalize_lora_overrides(lora_overrides: Any) -> tuple[NormalizedLoraOverride, ...]:
    """Normalize per-clip `segment.lora_overrides`, dropping disabled, unnamed, or zero-strength entries."""
    result: list[NormalizedLoraOverride] = []
    for override in lora_overrides or ():
        if not isinstance(override, dict) or not override.get("enabled", True):
            continue
        raw_name = override.get("name")
        if not isinstance(raw_name, str):
            continue
        name = raw_name.strip()
        if not name or name == "None":
            continue
        sm_raw = override.get("strength_model", 1.0)
        sc_raw = override.get("strength_clip")
        sm = _finite_float(sm_raw)
        sc = 0.0 if sc_raw is None else _finite_float(sc_raw)
        sc_val = 0.0 if sc is None else sc
        sm_zero = sm is not None and sm == 0.0
        sc_zero = sc_val == 0.0
        if sm_zero and sc_zero:
            continue
        result.append(NormalizedLoraOverride(name=name, strength_model=sm, strength_clip=sc_val))
    return tuple(result)


def resolve_continuation_model(inputs: dict[str, Any], continues: bool) -> ResolvedContinuityNode:
    """Resolve active inputs and optional bundled seam LoRA for H3C_ContinuationModel."""
    active = active_model_input(inputs, continues)
    filtered = {key: value for key, value in inputs.items() if key == active}
    seam_lora = resolve_seam_lora(inputs, continues)
    if seam_lora is not None:
        filtered["seam_lora_strength"] = (
            inputs["seam_lora_strength"] if seam_lora.strength_is_link else seam_lora.strength
        )
        filtered["seam_lora_scoped"] = (
            inputs["seam_lora_scoped"] if seam_lora.scoped_is_link else bool(seam_lora.scoped)
        )
    return ResolvedContinuityNode(
        inputs=filtered,
        active_model_input=active,
        seam_lora=seam_lora,
    )


def resolve_clip_lora_router(
    inputs: dict[str, Any],
    continues: bool,
    lora_overrides: Any = None,
) -> ResolvedContinuityNode:
    """Resolve active model branch, preserved links, optional bundled seam LoRA, and normalized per-clip LoRAs for H3C_ClipLoraRouter."""
    active = active_model_input(inputs, continues)
    keep = ROUTER_PRESERVED_INPUTS | {active}
    filtered = {key: value for key, value in inputs.items() if key in keep}
    seam_lora = resolve_seam_lora(inputs, continues)
    if seam_lora is not None:
        filtered["seam_lora_strength"] = (
            inputs["seam_lora_strength"] if seam_lora.strength_is_link else seam_lora.strength
        )
        filtered["seam_lora_scoped"] = (
            inputs["seam_lora_scoped"] if seam_lora.scoped_is_link else bool(seam_lora.scoped)
        )
    normalized = normalize_lora_overrides(lora_overrides)
    return ResolvedContinuityNode(
        inputs=filtered,
        active_model_input=active,
        seam_lora=seam_lora,
        lora_overrides=normalized,
    )


def filter_protection_passthrough_inputs(inputs: dict[str, Any]) -> dict[str, Any]:
    """Keep only allowlisted active passthrough inputs on H3C_ContinuityProtection."""
    return {key: value for key, value in inputs.items() if key in PROTECTION_PASSTHROUGH_ALLOWLIST}
