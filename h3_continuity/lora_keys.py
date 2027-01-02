"""Shared LoRA state-dict key normalization, suffix parsing, and submodule resolution helpers.

Used by both ``h3_continuity.learned_continuity`` (seam-scoped sidecar LoRA hooks) and
``h3_continuity.scene_lora`` (online test-time Scene Memory LoRA bank) so ComfyUI-formatted,
PEFT-formatted (``lora_A``/``lora_B``), dot/underscore-variant, and unprefixed LoRA weights
bind identically across attention and MLP submodules.
"""

from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Mapping

import torch
import torch.nn as nn

KNOWN_LORA_PREFIXES: tuple[str, ...] = (
    "diffusion_model.",
    "transformer.",
    "base_model.model.",
    "unet.",
)

LORA_DOWN_SUFFIXES: tuple[str, ...] = (
    ".lora_down.weight",
    ".lora_A.weight",
    ".lora.down.weight",
    "_lora.down.weight",
    ".lora_A",
)

LORA_UP_SUFFIXES: tuple[str, ...] = (
    ".lora_up.weight",
    ".lora_B.weight",
    ".lora.up.weight",
    "_lora.up.weight",
    ".lora_B",
)


def normalize_lora_layer_key(raw_key: str) -> str:
    """Normalize a LoRA layer key by stripping known model prefixes and trailing ``.weight``."""
    key = str(raw_key).strip()
    stripped = True
    while stripped:
        stripped = False
        for prefix in KNOWN_LORA_PREFIXES:
            if key.startswith(prefix):
                key = key[len(prefix) :]
                stripped = True
                break
    if key.endswith(".weight"):
        key = key[: -len(".weight")]
    return key


def get_submodule(root: nn.Module, path: str) -> nn.Module | None:
    """Resolve a dotted submodule path (supporting integer indices) on ``root``."""
    if not path:
        return None
    cur: object = root
    for part in path.split("."):
        if part.isascii() and part.isdigit():
            try:
                cur = cur[int(part)]  # type: ignore[index]
            except (IndexError, KeyError, TypeError):
                return None
        else:
            cur = getattr(cur, part, None)
            if cur is None:
                return None
    return cur if isinstance(cur, nn.Module) else None


def linear_dims(mod: nn.Module) -> tuple[int, int] | None:
    """Return ``(in_features, out_features)`` for standard or quantized (FP8/INT8/GGUF) linear layers."""
    in_f = getattr(mod, "in_features", None)
    out_f = getattr(mod, "out_features", None)
    if (
        isinstance(in_f, int)
        and not isinstance(in_f, bool)
        and isinstance(out_f, int)
        and not isinstance(out_f, bool)
        and in_f > 0
        and out_f > 0
    ):
        return in_f, out_f
    weight = getattr(mod, "weight", None)
    shape = getattr(weight, "shape", None)
    if shape is not None and len(shape) == 2 and int(shape[0]) > 0 and int(shape[1]) > 0:
        return int(shape[1]), int(shape[0])
    return None


@dataclass(frozen=True)
class ParsedLoRALayer:
    """Single parsed LoRA down/up factor pair with its own rank and alpha."""

    key: str
    down: torch.Tensor
    up: torch.Tensor
    rank: int
    alpha: float
    has_explicit_alpha: bool = False

    @property
    def scale(self) -> float:
        return float(self.alpha) / float(max(1, int(self.rank)))


@dataclass(frozen=True)
class ParsedLoRAStateDict:
    """Parsed LoRA layers keyed by normalized submodule path, plus any skipped keys."""

    layers: OrderedDict[str, ParsedLoRALayer]
    skipped_keys: tuple[str, ...] = ()


def parse_lora_state_dict(
    state_dict: Mapping[str, Any],
    *,
    default_alpha: float | None = None,
    to_cpu_fp32: bool = False,
) -> ParsedLoRAStateDict:
    """Parse ComfyUI and PEFT LoRA state-dict entries into per-layer ``ParsedLoRALayer`` records.

    Supports:
    - Model prefixes: ``diffusion_model.``, ``transformer.``, ``base_model.model.``, ``unet.``, or omitted.
    - Down suffixes: ``.lora_down.weight``, ``.lora_A.weight``, ``.lora.down.weight``, ``_lora.down.weight``, ``.lora_A``.
    - Up suffixes: ``.lora_up.weight``, ``.lora_B.weight``, ``.lora.up.weight``, ``_lora.up.weight``, ``.lora_B``.
    - Per-layer ``.alpha`` scalar tensors (defaulting to ``default_alpha`` if provided, else ``float(rank)``).
    - Heterogeneous per-layer ranks (validating ``down.ndim == 2``, ``up.ndim == 2``, ``down.shape[0] >= 1``,
      and ``down.shape[0] == up.shape[1]`` per layer).
    """
    downs: dict[str, torch.Tensor] = {}
    ups: dict[str, torch.Tensor] = {}
    alphas: dict[str, float] = {}
    down_raw_keys: dict[str, str] = {}
    up_raw_keys: dict[str, str] = {}
    alpha_raw_keys: dict[str, str] = {}
    unrecognized_keys: list[str] = []

    for raw_key, tensor in state_dict.items():
        if not torch.is_tensor(tensor):
            continue
        if raw_key.endswith(".alpha"):
            if tensor.numel() == 1:
                base = normalize_lora_layer_key(raw_key[: -len(".alpha")])
                alpha_scalar = float(tensor.detach().float().cpu().item())
                if not math.isfinite(alpha_scalar):
                    raise ValueError(f"Invalid non-finite LoRA alpha for {base!r}: {alpha_scalar!r}.")
                alphas[base] = alpha_scalar
                alpha_raw_keys[base] = raw_key
            else:
                unrecognized_keys.append(raw_key)
            continue

        matched = False
        for sfx in LORA_DOWN_SUFFIXES:
            if raw_key.endswith(sfx):
                base = normalize_lora_layer_key(raw_key[: -len(sfx)])
                downs[base] = tensor
                down_raw_keys[base] = raw_key
                matched = True
                break
        if matched:
            continue

        for sfx in LORA_UP_SUFFIXES:
            if raw_key.endswith(sfx):
                base = normalize_lora_layer_key(raw_key[: -len(sfx)])
                ups[base] = tensor
                up_raw_keys[base] = raw_key
                matched = True
                break
        if not matched:
            unrecognized_keys.append(raw_key)

    shared_keys = sorted(set(downs.keys()) & set(ups.keys()))
    layers: OrderedDict[str, ParsedLoRALayer] = OrderedDict()
    for key in shared_keys:
        d_t = downs[key]
        u_t = ups[key]
        if (
            d_t.ndim != 2
            or u_t.ndim != 2
            or int(d_t.shape[0]) < 1
            or int(d_t.shape[1]) < 1
            or int(u_t.shape[0]) < 1
            or int(d_t.shape[0]) != int(u_t.shape[1])
        ):
            raise ValueError(
                f"Invalid LoRA factor shapes for {key!r}: down={tuple(d_t.shape)}, up={tuple(u_t.shape)}."
            )
        rank = int(d_t.shape[0])
        has_explicit_alpha = key in alphas
        if has_explicit_alpha:
            alpha_val = alphas[key]
        elif default_alpha is not None:
            alpha_val = float(default_alpha)
        else:
            alpha_val = float(rank)
        if not math.isfinite(alpha_val):
            raise ValueError(f"Invalid non-finite LoRA alpha for {key!r}: {alpha_val!r}.")
        if to_cpu_fp32:
            d_t = d_t.detach().to(device="cpu", dtype=torch.float32)
            u_t = u_t.detach().to(device="cpu", dtype=torch.float32)
        layers[key] = ParsedLoRALayer(
            key=key,
            down=d_t,
            up=u_t,
            rank=rank,
            alpha=alpha_val,
            has_explicit_alpha=has_explicit_alpha,
        )

    matched_set = set(layers.keys())
    skipped: list[str] = list(unrecognized_keys)
    for k in sorted(set(downs.keys()) - matched_set):
        skipped.append(down_raw_keys[k])
    for k in sorted(set(ups.keys()) - matched_set):
        skipped.append(up_raw_keys[k])
    for k in sorted(set(alphas.keys()) - matched_set):
        skipped.append(alpha_raw_keys[k])

    return ParsedLoRAStateDict(layers=layers, skipped_keys=tuple(skipped))
