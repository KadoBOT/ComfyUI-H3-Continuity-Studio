"""RIFLEx training-free temporal RoPE intrinsic-frequency extrapolation for MiniMax H3.

Implements intrinsic-frequency identification and single-frequency depression from:
  Zhao et al., "RIFLEx: A Free Lunch for Length Extrapolation in Video Diffusion Transformers",
  ICML 2025 (arXiv:2502.15894),
adapted to MiniMax H3's 3D (T, H, W) axial RoPE on the shared 40 Hz / (1, 4, 4, 4, 4) timeline.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from typing import Any

import torch

from . import timing
from .vram_guards import pause_malloc_graph

_pause_malloc_graph = pause_malloc_graph

# MiniMax H3 native single-clip training horizon (24 fps, 17k+5 grid -> 107 video tokens).
DEFAULT_TRAIN_FRAMES = 362
DEFAULT_TRAIN_TOKENS = timing.tokens_for_frames(DEFAULT_TRAIN_FRAMES)
# MiniMax H3's shared temporal RoPE axis advances by 5/3 (40 Hz / 24 fps) per pixel frame.
H3_FRAME_RESCALE = timing.AUDIO_TICKS_PER_SECOND / timing.FPS
DEFAULT_TRAIN_ROPE_SPAN = DEFAULT_TRAIN_FRAMES * H3_FRAME_RESCALE
# Safety factor > 1.0 keeps the depressed period strictly larger than L_ext so cos(Delta_t * theta'_k*)
# never wraps back to 2*pi inside [0, L_ext].
DEFAULT_SAFETY_GAMMA = 1.10
RIFLEX_COMBO_OPTIONS = ("off", "auto", "on")


@dataclass
class RiflexReceipt:
    """Runtime telemetry for a RIFLEx-patched ComfyUI ModelPatcher."""

    mode: str
    train_frames: int
    target_frames: int | None
    safety_gamma: float
    calls: int = 0
    active_calls: int = 0
    last_meta: dict[str, Any] | None = None


def normalize_riflex_mode(mode: bool | str | None) -> str:
    """Normalize boolean or string RIFLEx mode (`False`/`True`/`'off'`/`'auto'`/`'on'`) to `'off'|'auto'|'on'`."""
    if mode is None or mode is False:
        return "off"
    if mode is True:
        return "on"
    if isinstance(mode, str):
        cleaned = mode.strip().lower()
        if cleaned in ("off", "false", "0", "none", "no"):
            return "off"
        if cleaned in ("on", "true", "1", "yes"):
            return "on"
        if cleaned == "auto":
            return "auto"
    raise ValueError(
        f"H3 RIFLEx: invalid riflex_extrapolation mode {mode!r}; expected False, True, 'off', 'auto', or 'on'."
    )


def h3_rope_span_for_frames(frames: int | float) -> float:
    """Temporal span on MiniMax H3's 3D RoPE time axis (`position_ids[:, 0]`) for `frames` 24 fps frames."""
    value = float(frames)
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError(f"H3 RIFLEx: frames must be a positive finite number, got {frames!r}.")
    return value * H3_FRAME_RESCALE


def h3_rope_span_for_tokens(tokens: int) -> float:
    """Temporal span on MiniMax H3's 3D RoPE time axis for `tokens` H3 `(1, 4, 4, 4, 4)` video tokens."""
    if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 1:
        raise ValueError(f"H3 RIFLEx: tokens must be a positive integer, got {tokens!r}.")
    return h3_rope_span_for_frames(timing.frames_for_tokens(tokens))


def default_h3_inv_freq(
    dim: int = 16,
    base: float = 10000.0,
    *,
    device: torch.device | str | None = None,
    dtype: torch.dtype = torch.float32,
) -> torch.Tensor:
    """Standard 1D axial RoPE inverse-frequency vector `base ** (-j / dim)` (`dim=16` per axis in MiniMax H3)."""
    if isinstance(dim, bool) or not isinstance(dim, int) or dim < 1:
        raise ValueError(f"H3 RIFLEx: dim must be a positive integer, got {dim!r}.")
    if not math.isfinite(float(base)) or float(base) <= 1.0:
        raise ValueError(f"H3 RIFLEx: base must be > 1.0, got {base!r}.")
    exponents = -torch.arange(dim, dtype=torch.float64, device=device) / float(dim)
    return torch.pow(float(base), exponents).to(dtype=dtype)


def _validate_inv_freq(inv_freq: torch.Tensor) -> torch.Tensor:
    if not torch.is_tensor(inv_freq) or inv_freq.ndim != 1 or inv_freq.numel() < 1:
        raise ValueError("H3 RIFLEx: inv_freq must be a non-empty 1D torch.Tensor.")
    if not inv_freq.is_floating_point():
        raise ValueError(f"H3 RIFLEx: inv_freq must have a floating-point dtype, got {inv_freq.dtype}.")
    inv_f64 = inv_freq.detach().to(torch.float64)
    if not bool(torch.isfinite(inv_f64).all()) or not bool((inv_f64 > 0.0).all()):
        raise ValueError("H3 RIFLEx: inv_freq entries must all be strictly positive and finite.")
    return inv_f64


def identify_intrinsic_frequency(inv_freq: torch.Tensor, train_length: float) -> int:
    """Return `k* = argmin_j |2*pi / theta_j - L_train|` computed in float64 (safe for fp16/bf16 tensors)."""
    inv_f64 = _validate_inv_freq(inv_freq)
    l_train = float(train_length)
    if not math.isfinite(l_train) or l_train <= 0.0:
        raise ValueError(f"H3 RIFLEx: train_length must be positive and finite, got {train_length!r}.")
    periods = (2.0 * math.pi) / inv_f64
    return int(torch.argmin(torch.abs(periods - l_train)).item())


def depress_intrinsic_frequency(
    inv_freq: torch.Tensor,
    train_length: float,
    target_length: float,
    *,
    safety_gamma: float = DEFAULT_SAFETY_GAMMA,
    intrinsic_index: int | None = None,
) -> tuple[torch.Tensor, dict[str, Any]]:
    """Apply RIFLEx single-frequency depression `theta'_{k*} = min(theta_{k*}, 2*pi / (gamma * L_ext))`.

    - Exact identity (`out` bit-equal to `inv_freq`, `applied=False`) whenever `target_length <= train_length`.
    - Preserves all high-frequency local-motion components (`j < k*`) and low-frequency monotonic components
      (`j > k*`) bit-for-bit identically.
    - Guarantees quantized period `2*pi / out[k*] >= gamma * L_ext` even in `fp16` / `bf16`.
    """
    inv_f64 = _validate_inv_freq(inv_freq)
    l_train = float(train_length)
    l_ext = float(target_length)
    gamma = float(safety_gamma)
    if not math.isfinite(l_train) or l_train <= 0.0:
        raise ValueError(f"H3 RIFLEx: train_length must be positive and finite, got {train_length!r}.")
    if not math.isfinite(l_ext) or l_ext <= 0.0:
        raise ValueError(f"H3 RIFLEx: target_length must be positive and finite, got {target_length!r}.")
    if not math.isfinite(gamma) or gamma < 1.0:
        raise ValueError(f"H3 RIFLEx: safety_gamma must be finite and >= 1.0, got {safety_gamma!r}.")

    if intrinsic_index is None:
        k_star = int(torch.argmin(torch.abs((2.0 * math.pi) / inv_f64 - l_train)).item())
    else:
        if isinstance(intrinsic_index, bool) or not isinstance(intrinsic_index, int):
            raise ValueError(f"H3 RIFLEx: intrinsic_index must be an int, got {intrinsic_index!r}.")
        if not 0 <= intrinsic_index < inv_freq.numel():
            raise ValueError(
                f"H3 RIFLEx: intrinsic_index {intrinsic_index} out of bounds for length {inv_freq.numel()}."
            )
        k_star = intrinsic_index

    orig_theta = float(inv_f64[k_star].item())
    orig_period = (2.0 * math.pi) / orig_theta
    out = inv_freq.clone()

    if l_ext <= l_train:
        return out, {
            "applied": False,
            "intrinsic_index": k_star,
            "orig_theta": orig_theta,
            "new_theta": orig_theta,
            "orig_period": orig_period,
            "new_period": orig_period,
            "train_length": l_train,
            "target_length": l_ext,
            "safety_gamma": gamma,
        }

    cand_theta = (2.0 * math.pi) / (gamma * l_ext)
    target_theta = min(orig_theta, cand_theta)
    applied = target_theta < orig_theta
    if applied:
        quantized = torch.tensor(target_theta, dtype=inv_freq.dtype, device=inv_freq.device)
        # In reduced precision (bf16/fp16), step down 1 ULP if round-to-nearest rounded above cand_theta,
        # ensuring the realized period 2*pi / theta'_{k*} strictly satisfies >= gamma * L_ext.
        if float(quantized.to(torch.float64).item()) > cand_theta * (1.0 + 1e-12):
            quantized = torch.nextafter(quantized, torch.zeros((), dtype=inv_freq.dtype, device=inv_freq.device))
        out[k_star] = quantized

    realized_theta = float(out[k_star].detach().to(torch.float64).item())
    realized_period = (2.0 * math.pi) / realized_theta
    return out, {
        "applied": bool(realized_theta < orig_theta),
        "intrinsic_index": k_star,
        "orig_theta": orig_theta,
        "new_theta": realized_theta,
        "orig_period": orig_period,
        "new_period": realized_period,
        "train_length": l_train,
        "target_length": l_ext,
        "safety_gamma": gamma,
    }


def compute_axial_rope_freqs(
    position_ids: torch.Tensor,
    inv_freq_t: torch.Tensor,
    inv_freq_hw: torch.Tensor | None = None,
    *,
    device: torch.device | str | None = None,
) -> torch.Tensor:
    """Compute MiniMax H3 3D `(T, H, W)` split-half RoPE angles `[S, 6*D]` in fp32.

    Applies `inv_freq_t` exclusively to temporal axis 0 (`T`) while preserving `inv_freq_hw`
    untouched on spatial axes 1 (`H`) and 2 (`W`). When `inv_freq_t` equals `inv_freq_hw`,
    output is bit-identical to `MiniMaxH3Model.rope_freqs`.
    """
    if not torch.is_tensor(position_ids) or position_ids.ndim != 2 or position_ids.shape[1] != 3:
        raise ValueError(
            f"H3 RIFLEx: position_ids must have shape [S, 3] for (T, H, W), got {getattr(position_ids, 'shape', None)}."
        )
    _validate_inv_freq(inv_freq_t)
    inv_spatial = inv_freq_t if inv_freq_hw is None else inv_freq_hw
    if inv_spatial is not inv_freq_t:
        _validate_inv_freq(inv_spatial)
        if inv_spatial.numel() != inv_freq_t.numel():
            raise ValueError(
                f"H3 RIFLEx: inv_freq_t ({inv_freq_t.numel()}) and inv_freq_hw ({inv_spatial.numel()}) lengths differ."
            )

    target_device = position_ids.device if device is None else torch.device(device)
    pos = position_ids.to(device=target_device, dtype=torch.float32)
    inv_t = inv_freq_t.to(device=target_device, dtype=torch.float32).view(1, -1)
    inv_s = inv_spatial.to(device=target_device, dtype=torch.float32).view(1, -1)

    t_f = pos[:, 0:1] * inv_t
    h_f = pos[:, 1:2] * inv_s
    w_f = pos[:, 2:3] * inv_s
    half = torch.cat((t_f, h_f, w_f), dim=-1)
    return torch.cat((half, half), dim=-1)


def build_axial_rope_rotation_table(
    position_ids: torch.Tensor,
    inv_freq_t: torch.Tensor,
    inv_freq_hw: torch.Tensor | None = None,
    *,
    dtype: torch.dtype = torch.float32,
    device: torch.device | str | None = None,
) -> torch.Tensor:
    """Build MiniMax H3's `[1, S, 1, 3*D, 2, 2]` split-half RoPE rotation matrix table in `dtype`."""
    angles = compute_axial_rope_freqs(position_ids, inv_freq_t, inv_freq_hw, device=device)
    half = angles.shape[-1] // 2
    ang = angles[:, :half]
    c, s = torch.cos(ang), torch.sin(ang)
    table = torch.stack((c, -s, s, c), dim=-1).reshape(1, angles.shape[0], 1, half, 2, 2)
    return table.to(dtype=dtype)


def patch_model(
    model: Any,
    mode: bool | str = "auto",
    *,
    train_frames: int = DEFAULT_TRAIN_FRAMES,
    target_frames: int | None = None,
    safety_gamma: float = DEFAULT_SAFETY_GAMMA,
) -> tuple[Any, RiflexReceipt]:
    """Return `(cloned_model_patcher, RiflexReceipt)` with a non-mutating temporal RIFLEx RoPE wrapper.

    - Never mutates the input `model` (`ModelPatcher`) or `diffusion_model.rope.inv_freq`.
    - Only depresses temporal axis `T` (`position_ids[:, 0]`), leaving spatial `H` and `W` RoPE untouched.
    - When `eff_target_frames <= train_frames`, delegates directly with exact bit-for-bit identity.
    """
    norm_mode = normalize_riflex_mode(mode)
    if isinstance(train_frames, bool) or not isinstance(train_frames, int) or train_frames < 5:
        raise ValueError(f"H3 RIFLEx: train_frames must be an integer >= 5, got {train_frames!r}.")
    if target_frames is not None:
        if isinstance(target_frames, bool) or not isinstance(target_frames, int) or target_frames < 0:
            raise ValueError(f"H3 RIFLEx: target_frames must be None or a non-negative integer, got {target_frames!r}.")
    gamma = float(safety_gamma)
    if not math.isfinite(gamma) or gamma < 1.0:
        raise ValueError(f"H3 RIFLEx: safety_gamma must be finite and >= 1.0, got {safety_gamma!r}.")

    patched = model.clone()
    eff_hint = int(target_frames) if (target_frames is not None and target_frames > 0) else None
    receipt = RiflexReceipt(
        mode=norm_mode,
        train_frames=train_frames,
        target_frames=eff_hint,
        safety_gamma=gamma,
    )
    patched.model_options["h3c_riflex"] = {
        "mode": norm_mode,
        "train_frames": train_frames,
        "target_frames": eff_hint,
        "safety_gamma": gamma,
        "receipt": receipt,
    }

    # Clear any prior h3c_riflex wrapper inherited from an ancestor clone so re-patching never stacks.
    t_opts = patched.model_options.setdefault("transformer_options", {})
    wrappers = t_opts.setdefault("wrappers", {})
    import comfy.patcher_extension as pe

    dm_wrappers = wrappers.setdefault(pe.WrappersMP.DIFFUSION_MODEL, {})
    dm_wrappers.pop("h3c_riflex", None)

    if norm_mode == "off":
        return patched, receipt

    train_span = h3_rope_span_for_frames(train_frames)

    def _riflex_diffusion_wrapper(executor, x, timestep, context, transformer_options=None, **kwargs):
        dm = getattr(executor, "class_obj", None)
        if dm is None:
            dm = getattr(getattr(patched, "model", None), "diffusion_model", None)

        video_x = x[0] if isinstance(x, (list, tuple)) and len(x) > 0 else x
        actual_tokens = int(video_x.shape[2]) if (torch.is_tensor(video_x) and video_x.ndim == 5) else 0
        actual_frames = timing.frames_for_tokens(actual_tokens) if actual_tokens > 0 else 0

        if norm_mode == "auto":
            eff_frames = actual_frames
        else:
            eff_frames = max(actual_frames, eff_hint or 0)

        receipt.calls += 1
        rope_mod = getattr(dm, "rope", None) if dm is not None else None
        base_inv = getattr(rope_mod, "inv_freq", None) if rope_mod is not None else None

        if (
            dm is None
            or not torch.is_tensor(base_inv)
            or not hasattr(dm, "rope_freqs")
            or eff_frames <= train_frames
        ):
            receipt.last_meta = {
                "applied": False,
                "train_frames": train_frames,
                "target_frames": eff_frames,
                "safety_gamma": gamma,
            }
            return executor(x, timestep, context, transformer_options, **kwargs)

        target_span = h3_rope_span_for_frames(eff_frames)
        with pause_malloc_graph():
            inv_freq_t, meta = depress_intrinsic_frequency(
                base_inv,
                train_span,
                target_span,
                safety_gamma=gamma,
            )
        receipt.last_meta = {
            **meta,
            "train_frames": train_frames,
            "target_frames": eff_frames,
        }
        if not meta["applied"]:
            return executor(x, timestep, context, transformer_options, **kwargs)

        receipt.active_calls += 1
        active_tid = threading.get_ident()
        had_instance_attr = "rope_freqs" in dm.__dict__
        prior_attr = dm.__dict__.get("rope_freqs")
        orig_method = dm.rope_freqs

        def _scoped_rope_freqs(position_ids, device):
            if threading.get_ident() == active_tid:
                return compute_axial_rope_freqs(position_ids, inv_freq_t, base_inv, device=device)
            return orig_method(position_ids, device)

        dm.rope_freqs = _scoped_rope_freqs
        try:
            return executor(x, timestep, context, transformer_options, **kwargs)
        finally:
            if had_instance_attr:
                dm.rope_freqs = prior_attr
            else:
                dm.__dict__.pop("rope_freqs", None)

    pe.add_wrapper_with_key(
        pe.WrappersMP.DIFFUSION_MODEL,
        "h3c_riflex",
        _riflex_diffusion_wrapper,
        patched.model_options,
        is_model_options=True,
    )
    return patched, receipt
