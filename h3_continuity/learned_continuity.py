"""Colab-trained MiniMax H3 24-channel latent calibrators and seam-continuity adapters.

Provides four compact, zero-conflict learned components trained on real MiniMax H3 Video VAE
(EncoderFCN3D + 36-layer ViT3DDecoder) multi-hop rollouts and 50-block MiniMaxH3Model DiT
continuation windows:

1. ``PhasePhotometricProjector`` — Per-phase (``t % 5 in {0..4}``) 24-ch -> linear RGB & CIELAB
   projector with exact 21-D geometry/motion nullspace-preserving Tikhonov pseudoinverses and a
   gated nonlinear preview residual head.
2. ``H3LatentRoundtripCalibrator`` (+ ``CalibratedVAEWrapper``) — Phase-conditioned 3D residual
   spectral & channel-affine inverse corrector suppressing cumulative 5/10/20-hop Video VAE
   encode-decode blur, contrast loss, and CIELAB drift while preserving frozen carried prefixes.
3. ``H3SeamContinuityLoRA`` — Standard ComfyUI ``.safetensors`` Rank-4 H3 DiT continuation LoRA
   loader and ``ModelPatcher`` applier (both native weight-patch mode for ``H3C_ContinuationModel``
   and quantized-safe seam-window-scoped FP32 sidecar hook mode).
4. ``H3SeamTransitionAdapter`` — Low-rank phase-aware latent kinematic & appearance transition
   smoother across post-guide ``[ctx_tok : ctx_tok + 6]`` tokens with strict ``carryErr == 0.0``.
"""

from __future__ import annotations

from collections import OrderedDict
from contextlib import nullcontext
import copy
import functools
import logging
import math
import os
import sys
import tempfile
import threading
import weakref
from pathlib import Path
from typing import Any, Mapping, Sequence

import torch
import torch.nn as nn
import torch.nn.functional as F
from safetensors.torch import load_file, save_file

from . import continuity_resolution, lora_keys, weights_manifest

_LOGGER = logging.getLogger(__name__)

WEIGHTS_DIR = weights_manifest.DEFAULT_WEIGHTS_DIR
MANIFEST_FILENAME = weights_manifest.MANIFEST_FILENAME
VAE_CALIBRATOR_FILENAME = weights_manifest.VAE_CALIBRATOR_FILENAME
SEAM_LORA_FILENAME = weights_manifest.SEAM_LORA_FILENAME
SEAM_ADAPTER_FILENAME = weights_manifest.SEAM_ADAPTER_FILENAME
PRE_AUG_DENOISE_MASK_KEY = "h3c_pre_aug_denoise_mask"


def load_weights_manifest(path: str | Path | None = None) -> dict[str, Any]:
    """Load the versioned weight manifest from ``h3_continuity/weights/manifest.json``."""
    target = Path(path) if path is not None else Path(WEIGHTS_DIR) / MANIFEST_FILENAME
    return weights_manifest.load_weights_manifest(path=target)


def _sha256_file(path: Path) -> str:
    return weights_manifest.file_sha256(path)


def _resolve_manifest_weight_entry(
    kind: str,
    fallback_filename: str,
) -> tuple[Path, dict[str, Any] | None]:
    """Resolve the default bundled weight file path and manifest entry for ``kind``."""
    try:
        manifest = load_weights_manifest()
    except FileNotFoundError:
        manifest = None
    _, resolved_path, entry = weights_manifest.resolve_bundled_weight(
        kind,
        weights_dir=WEIGHTS_DIR,
        fallback_filename=fallback_filename,
        manifest=manifest,
    )
    return resolved_path, entry


def _is_bundled_weight_path(src: Path) -> bool:
    try:
        return src.resolve().parent == WEIGHTS_DIR.resolve()
    except OSError:
        return False


def _find_manifest_artifact(manifest: dict[str, Any] | None, filename: str) -> dict[str, Any] | None:
    artifacts = manifest.get("artifacts") if isinstance(manifest, dict) else None
    if not isinstance(artifacts, dict):
        return None
    candidate = artifacts.get(filename)
    if isinstance(candidate, dict):
        return candidate
    for item in artifacts.values():
        if isinstance(item, dict) and item.get("filename") == filename:
            return item
    return None


def _should_verify_weight_hash(
    src: Path,
    path_arg: str | Path | None,
    verify_hash: bool | None,
    entry: dict[str, Any] | None = None,
) -> bool:
    if verify_hash is not None:
        return bool(verify_hash)
    if entry is not None:
        sha = entry.get("sha256")
        if not (isinstance(sha, str) and bool(sha.strip())):
            return False
        storage = str(entry.get("storage") or "bundled")
        if storage == "external":
            return True
        return _is_bundled_weight_path(src)
    manifest_path = Path(WEIGHTS_DIR) / MANIFEST_FILENAME
    if not manifest_path.is_file():
        return False
    try:
        manifest = load_weights_manifest(manifest_path)
        candidate = _find_manifest_artifact(manifest, src.name)
        if not isinstance(candidate, dict):
            return False
        sha = candidate.get("sha256")
        if not (isinstance(sha, str) and bool(sha.strip())):
            return False
        storage = str(candidate.get("storage") or "bundled")
        if storage == "external":
            return True
        return _is_bundled_weight_path(src)
    except (OSError, ValueError, TypeError):
        return False


def _verify_weight_sha256(src: Path, entry: dict[str, Any] | None = None) -> None:
    """Verify ``src`` matches the SHA-256 digest recorded in ``manifest.json`` (stat-cached)."""
    meta = entry
    if meta is None:
        manifest = load_weights_manifest()
        meta = _find_manifest_artifact(manifest, src.name)
    expected_sha = meta.get("sha256") if isinstance(meta, dict) else None
    weights_manifest.verify_file_sha256(src, expected_sha or "")

NUM_PHASES = 5
LATENT_CHANNELS = 24
PHOTO_RIDGE_LAMBDA = 0.015
SEAM_WINDOW_TOKENS = 6
SEAM_LORA_BLOCKS = (20, 24, 28, 32, 36, 40, 44, 47)
SEAM_LORA_RANK = 4

# H3 temporal token frame spans: Phase 0 encodes 1 frame; Phases 1..4 encode 4 frames each (17f / 5 tokens).
FRAME_PER_TOKEN = (1.0, 4.0, 4.0, 4.0, 4.0)

# Static phase-agnostic ComfyUI MiniMaxH3Video baseline factors ([-1, +1] linear RGB).
STATIC_H3_RGB_FACTORS = torch.tensor(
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
STATIC_H3_RGB_BIAS = torch.tensor([0.057426, -0.022078, -0.071449], dtype=torch.float32)  # [3]


def compute_ridge_pinv(factors: torch.Tensor, ridge_lambda: float = PHOTO_RIDGE_LAMBDA) -> torch.Tensor:
    """Compute Tikhonov ridge pseudoinverse ``(W^T W + lambda I_3)^{-1} W^T`` for ``[24, 3]`` or ``[P, 24, 3]``."""
    w = factors.float()
    eye = torch.eye(w.shape[-1], device=w.device, dtype=torch.float32)
    if w.ndim == 2:
        gram = w.T @ w + float(ridge_lambda) * eye
        return torch.linalg.solve(gram, w.T)
    if w.ndim == 3:
        wt = w.transpose(-1, -2)  # [P, 3, 24]
        gram = wt @ w + float(ridge_lambda) * eye.unsqueeze(0)  # [P, 3, 3]
        return torch.linalg.solve(gram, wt)
    raise ValueError(f"Expected 2D or 3D factor tensor, got shape {tuple(factors.shape)}")


def token_phases(t_len: int, abs_offset: int = 0, *, device: torch.device | str = "cpu") -> torch.Tensor:
    """Return ``[T]`` long tensor of H3 5-token cycle phases ``(abs_offset + k) % 5``."""
    return (torch.arange(int(t_len), device=device, dtype=torch.long) + int(abs_offset)) % NUM_PHASES


def phase_onehot_5d(
    batch: int,
    t_len: int,
    height: int,
    width: int,
    abs_offset: int = 0,
    *,
    device: torch.device | str = "cpu",
    dtype: torch.dtype = torch.float32,
) -> torch.Tensor:
    """Build ``[B, 5, T, H, W]`` one-hot H3 phase conditioning map."""
    ph = token_phases(t_len, abs_offset, device=device)
    oh = F.one_hot(ph, num_classes=NUM_PHASES).to(dtype=dtype)  # [T, 5]
    return oh.T.view(1, NUM_PHASES, t_len, 1, 1).expand(batch, NUM_PHASES, t_len, height, width)


def srgb01_to_cielab(rgb01: torch.Tensor) -> torch.Tensor:
    """Differentiable D65 sRGB ``[0, 1]`` (``[..., 3, *, *]`` on channel dim 1) -> CIELAB ``(L*, a*, b*)``."""
    x = rgb01.float().clamp(0.0, 1.0)
    lin = torch.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055).clamp_min(1e-8).pow(2.4))
    r, g, b = lin[:, 0:1], lin[:, 1:2], lin[:, 2:3]
    # sRGB -> XYZ (D65) normalized by D65 white point (0.95047, 1.00000, 1.08883)
    xn = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    yn = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    zn = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    delta = 6.0 / 29.0
    d3 = delta**3
    inv_3d2 = 1.0 / (3.0 * delta * delta)

    def _f(u: torch.Tensor) -> torch.Tensor:
        return torch.where(u > d3, u.clamp_min(d3).pow(1.0 / 3.0), u * inv_3d2 + 4.0 / 29.0)

    fx, fy, fz = _f(xn), _f(yn), _f(zn)
    l_star = 116.0 * fy - 16.0
    a_star = 500.0 * (fx - fy)
    b_star = 200.0 * (fy - fz)
    return torch.cat([l_star, a_star, b_star], dim=1)


def _split_hf_3x3(z: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    """Replicate-padded 3x3 spatial low/high decomposition on ``[B, C, T, H, W]`` float32 tensors."""
    b, c, t, h, w = z.shape
    if h < 2 or w < 2:
        return z, torch.zeros_like(z)
    flat = z.permute(0, 2, 1, 3, 4).reshape(b * t, c, h, w)
    low = F.avg_pool2d(F.pad(flat, (1, 1, 1, 1), mode="replicate"), kernel_size=3, stride=1)
    low = low.reshape(b, t, c, h, w).permute(0, 2, 1, 3, 4)
    return low, z - low


def _frame_center_time(token_idx: int) -> float:
    """Frame-time centroid of H3 token ``token_idx`` on the ``(1, 4, 4, 4, 4)`` 17-frame / 5-token grid."""
    q, r = divmod(int(token_idx), 5)
    base = 17.0 * q
    if r == 0:
        return base + 0.5
    return base + 1.0 + 4.0 * (r - 1) + 2.0


_REPLICA_LOCK = threading.Lock()
_DEVICE_REPLICAS: weakref.WeakKeyDictionary[nn.Module, dict[str, nn.Module]] = weakref.WeakKeyDictionary()
_SIDECAR_RUNNERS_LOCK = threading.Lock()
_SIDECAR_RUNNERS: weakref.WeakSet[Any] = weakref.WeakSet()
_UNLOAD_HOOK_LOCK = threading.Lock()
_UNLOAD_HOOK_MARKER = "_h3c_learned_continuity_unload_hook"


def clear_device_caches() -> None:
    """Clear all GPU/device replicas and live sidecar LoRA device caches while keeping CPU singletons intact."""
    with _REPLICA_LOCK:
        _DEVICE_REPLICAS.clear()
    with _SIDECAR_RUNNERS_LOCK:
        runners = list(_SIDECAR_RUNNERS)
    for runner in runners:
        runner.clear_device_cache()


def install_comfy_unload_hook(model_management_mod: Any | None = None) -> bool:
    """Idempotently wrap ``comfy.model_management.unload_all_models`` (and ``free_memory`` when present)
    to flush learned-continuity device caches.

    Returns ``True`` when the unload hook is installed (or already installed), ``False`` if
    ``comfy.model_management.unload_all_models`` is unavailable.
    """
    mm = model_management_mod
    if mm is None:
        try:
            import comfy.model_management as mm  # type: ignore[import-not-found]
        except Exception:
            return False

    with _UNLOAD_HOOK_LOCK:
        orig = getattr(mm, "unload_all_models", None)
        if not callable(orig):
            return False

        if not getattr(orig, _UNLOAD_HOOK_MARKER, False):
            @functools.wraps(orig)
            def _h3c_unload_all_models(*args: Any, **kwargs: Any) -> Any:
                try:
                    return orig(*args, **kwargs)
                finally:
                    clear_device_caches()

            setattr(_h3c_unload_all_models, _UNLOAD_HOOK_MARKER, True)
            setattr(_h3c_unload_all_models, "_h3c_wrapped_unload_all_models", orig)
            mm.unload_all_models = _h3c_unload_all_models

        orig_free = getattr(mm, "free_memory", None)
        if callable(orig_free) and not getattr(orig_free, _UNLOAD_HOOK_MARKER, False):
            @functools.wraps(orig_free)
            def _h3c_free_memory(*args: Any, **kwargs: Any) -> Any:
                try:
                    return orig_free(*args, **kwargs)
                finally:
                    clear_device_caches()

            setattr(_h3c_free_memory, _UNLOAD_HOOK_MARKER, True)
            setattr(_h3c_free_memory, "_h3c_wrapped_free_memory", orig_free)
            mm.free_memory = _h3c_free_memory

        return True


def _pause_malloc_graph():
    """Pause ComfyUI's aimdo allocation graph when caching persistent device tensors inside forward hooks."""
    try:
        import comfy.model_prefetch as cmp  # type: ignore[import-not-found]
        pause_fn = getattr(cmp, "pause_malloc_graph", None)
        if callable(pause_fn):
            return pause_fn()
    except Exception:
        pass
    return nullcontext()


def _module_device(mod: nn.Module) -> torch.device:
    for p in mod.parameters():
        return p.device
    for b in mod.buffers():
        return b.device
    return torch.device("cpu")


def _module_for_device(mod: nn.Module, target_device: torch.device) -> Any:
    """Return ``mod`` if already on ``target_device``, else a thread-safe ``deepcopy`` replica on ``target_device``.

    Never mutates ``mod`` in-place, keeping cached CPU singletons strictly on CPU across mixed-device callers.
    """
    if _module_device(mod) == target_device:
        return mod
    dev_key = str(target_device)
    created = False
    with _REPLICA_LOCK:
        per_dev = _DEVICE_REPLICAS.get(mod)
        if per_dev is None:
            per_dev = {}
            _DEVICE_REPLICAS[mod] = per_dev
        replica = per_dev.get(dev_key)
        if replica is None:
            with _pause_malloc_graph():
                replica = copy.deepcopy(mod).to(target_device)
                replica.eval()
            per_dev[dev_key] = replica
            created = True
    if created and "comfy.model_management" in sys.modules:
        install_comfy_unload_hook()
    return replica


def _extract_leading_frozen_tokens(denoise_mask: torch.Tensor | None, t_tok: int) -> int:
    """Return contiguous leading frozen token count ``c_tok`` (``0`` if unmasked or all-frozen) for 3D/4D/5D masks."""
    if denoise_mask is None or not torch.is_tensor(denoise_mask) or t_tok <= 0:
        return 0
    if denoise_mask.ndim == 5:
        mask3d = denoise_mask[0, 0]
    elif denoise_mask.ndim == 4:
        mask3d = denoise_mask[0]
    elif denoise_mask.ndim == 3:
        mask3d = denoise_mask
    else:
        return 0
    if int(mask3d.shape[0]) != int(t_tok):
        return 0
    per_tok_active = mask3d.float().amax(dim=(-2, -1)) >= 0.5
    first_active = per_tok_active.to(torch.int64).argmax()
    c_tok_tensor = torch.where(per_tok_active.any(), first_active, first_active.new_zeros(()))
    return int(c_tok_tensor.item())


def _build_seam_weights(
    seq_len: int,
    va: int,
    vb: int,
    t_tok: int,
    frame_rows: int,
    c_tok: int,
    seam_window_tokens: int,
    *,
    device: torch.device,
) -> torch.Tensor:
    """Build vectorized FP32 temporal seam weights ``[seq_len, 1]`` with linear ramp and cosine decay."""
    weights = torch.zeros(seq_len, 1, device=device, dtype=torch.float32)
    t_weights = torch.zeros(t_tok, device=device, dtype=torch.float32)
    win = max(1, int(seam_window_tokens))
    lo = max(0, c_tok - 2)
    hi = min(t_tok, c_tok + int(seam_window_tokens))
    if lo < hi:
        ramp_hi = min(c_tok, hi)
        if lo < ramp_hi:
            denom = float(max(1, c_tok - lo))
            ti_ramp = torch.arange(lo, ramp_hi, device=device, dtype=torch.float32)
            t_weights[lo:ramp_hi] = 0.5 * (ti_ramp - float(lo) + 1.0) / denom
        decay_lo = max(lo, c_tok)
        if decay_lo < hi:
            ti_decay = torch.arange(decay_lo, hi, device=device, dtype=torch.float32)
            u = ((ti_decay - float(c_tok)) / float(win)).clamp(max=1.0)
            t_weights[decay_lo:hi] = 0.5 * (1.0 + torch.cos(math.pi * u))
    weights[va:vb, 0] = t_weights.repeat_interleave(frame_rows)
    return weights


class _SidecarLoRARunner:
    """Wrapper-scoped sidecar LoRA hook runner with thread-safe device cache and hoisted seam mask."""

    def __init__(
        self,
        dm: nn.Module,
        parsed_pairs: Mapping[str, tuple[torch.Tensor, torch.Tensor, float]],
        *,
        seam_scoped: bool,
        seam_window_tokens: int,
        extra_skipped: Sequence[str] = (),
        lora_label: str = "",
    ) -> None:
        self._seam_scoped = bool(seam_scoped)
        self._seam_window_tokens = int(seam_window_tokens)
        self._lock = threading.Lock()
        self._dev_cache: dict[str, dict[str, tuple[torch.Tensor, torch.Tensor]]] = {}
        self._active_calls = 0

        targets: list[tuple[nn.Module, str, torch.Tensor, torch.Tensor, float]] = []
        matched_keys: list[str] = []
        unmatched_keys: list[str] = list(extra_skipped)
        label_prefix = f"LoRA '{lora_label}': " if lora_label else ""
        for layer_key, (d_w, u_w, sc) in parsed_pairs.items():
            sub_mod = lora_keys.get_submodule(dm, layer_key)
            if sub_mod is None:
                unmatched_keys.append(layer_key)
                continue
            dims = lora_keys.linear_dims(sub_mod)
            if dims is None:
                unmatched_keys.append(layer_key)
                continue
            expected_dims = (int(d_w.shape[1]), int(u_w.shape[0]))
            if dims != expected_dims:
                raise ValueError(
                    f"{LEARNED_CONTINUITY_WHO}: {label_prefix}incompatible LoRA dimensions for {layer_key!r}: "
                    f"down={tuple(d_w.shape)}, up={tuple(u_w.shape)} (expected in/out={expected_dims}), "
                    f"target dims={dims}."
                )
            targets.append((sub_mod, layer_key, d_w, u_w, sc))
            matched_keys.append(layer_key)
        self._targets: tuple[tuple[nn.Module, str, torch.Tensor, torch.Tensor, float], ...] = tuple(targets)
        self.matched_keys: tuple[str, ...] = tuple(matched_keys)
        self.skipped_keys: tuple[str, ...] = tuple(unmatched_keys)
        with _SIDECAR_RUNNERS_LOCK:
            _SIDECAR_RUNNERS.add(self)

    @property
    def matched_count(self) -> int:
        return len(self._targets)

    @property
    def skipped_count(self) -> int:
        return len(self.skipped_keys)

    def clear_device_cache(self) -> None:
        """Release all cached device-resident LoRA weight tensors while keeping CPU source weights intact."""
        with self._lock:
            self._dev_cache.clear()

    def _get_device_weights(
        self,
        layer_key: str,
        down_cpu: torch.Tensor,
        up_cpu: torch.Tensor,
        device: torch.device,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        dev_key = str(device)
        created = False
        with self._lock:
            per_dev = self._dev_cache.get(dev_key)
            if per_dev is None:
                per_dev = {}
                self._dev_cache[dev_key] = per_dev
            pair = per_dev.get(layer_key)
            if pair is None:
                with _pause_malloc_graph():
                    pair = (down_cpu.to(device=device), up_cpu.to(device=device))
                per_dev[layer_key] = pair
                created = True
        if created and "comfy.model_management" in sys.modules:
            install_comfy_unload_hook()
        return pair

    def run(
        self,
        run_fn: Any,
        denoise_mask: torch.Tensor | None,
        transformer_options: dict[str, Any] | None,
    ) -> Any:
        if not self._targets:
            return run_fn()

        c_tok = 0
        mask_t = 0
        if self._seam_scoped:
            if self._seam_window_tokens <= 0 or transformer_options is None:
                return run_fn()
            boundary_mask = (
                transformer_options.get(PRE_AUG_DENOISE_MASK_KEY)
                if isinstance(transformer_options, dict)
                else None
            )
            if (
                not torch.is_tensor(boundary_mask)
                or boundary_mask.ndim not in (3, 4, 5)
                or int(boundary_mask.shape[-3]) <= 0
            ):
                boundary_mask = denoise_mask
            if boundary_mask is None or not torch.is_tensor(boundary_mask) or boundary_mask.ndim not in (3, 4, 5):
                return run_fn()
            mask_t = int(boundary_mask.shape[-3])
            if mask_t <= 0:
                return run_fn()
            with _pause_malloc_graph():
                c_tok = _extract_leading_frozen_tokens(boundary_mask, mask_t)
            # Clip 1 (unmasked t2va / all-1s -> c_tok == 0) or fully frozen clips have no continuation seam:
            # seam_scoped=True must be a strict no-op (0.0 weight) rather than applying full LoRA globally.
            if c_tok <= 0:
                return run_fn()

        step_weights: dict[str, tuple[torch.Tensor | None, int]] = {}
        row_cursors: dict[str, int] = {}
        step_devices: set[str] = set()
        owner_tid = threading.get_ident()

        def _resolve_step_weights(device: torch.device) -> tuple[torch.Tensor | None, int]:
            wk = str(device)
            if wk in step_weights:
                return step_weights[wk]
            layout = transformer_options.get("minimax_h3_layout") if transformer_options is not None else None
            v_span = next(((a, z) for a, z, kind in getattr(layout, "segments", ()) if kind == "video"), None)
            sig = getattr(layout, "signature", None)
            seq_len = int(getattr(layout, "seq_len", -1) or -1)
            if v_span is None or not sig or len(sig) < 4 or seq_len <= 0:
                step_weights[wk] = (None, 0)
                return None, 0
            va, vb = int(v_span[0]), int(v_span[1])
            t_tok = int(sig[1])
            if t_tok != mask_t:
                step_weights[wk] = (None, 0)
                return None, 0
            frame_rows = (vb - va) // max(1, t_tok)
            if frame_rows <= 0 or va + t_tok * frame_rows != vb or vb > seq_len:
                step_weights[wk] = (None, 0)
                return None, 0
            with _pause_malloc_graph():
                w = _build_seam_weights(
                    seq_len,
                    va,
                    vb,
                    t_tok,
                    frame_rows,
                    c_tok,
                    self._seam_window_tokens,
                    device=device,
                )
            step_weights[wk] = (w, seq_len)
            return w, seq_len

        def _make_hook(layer_key: str, down_cpu: torch.Tensor, up_cpu: torch.Tensor, sc: float):
            def _hook(_mod: nn.Module, inputs: tuple[torch.Tensor, ...], output: torch.Tensor) -> torch.Tensor:
                if (
                    threading.get_ident() != owner_tid
                    or not inputs
                    or not torch.is_tensor(inputs[0])
                    or not torch.is_tensor(output)
                ):
                    return output
                x_in = inputs[0]
                if x_in.ndim < 2:
                    return output

                weights: torch.Tensor | None = None
                if self._seam_scoped:
                    full_w, seq_len = _resolve_step_weights(x_in.device)
                    if full_w is None or seq_len <= 0:
                        return output
                    rows_n = int(x_in.shape[0])
                    if rows_n == seq_len:
                        weights = full_w
                        row_cursors[layer_key] = 0
                    elif 0 < rows_n < seq_len:
                        # BlockSparseAttention projects qkv_proj in PRODUCER_CHUNK (4096-row) slices whose target-video
                        # rows [va:vb] preserve exact global row indices across both unpermuted and sink_plan orderings.
                        cur = row_cursors.get(layer_key, 0)
                        if cur >= seq_len:
                            cur = 0
                        if cur + rows_n > seq_len:
                            row_cursors[layer_key] = 0
                            return output
                        weights = full_w[cur : cur + rows_n]
                        next_cur = cur + rows_n
                        row_cursors[layer_key] = 0 if next_cur >= seq_len else next_cur
                    else:
                        return output

                step_devices.add(str(x_in.device))
                d_w, u_w = self._get_device_weights(layer_key, down_cpu, up_cpu, x_in.device)
                delta = ((x_in.float() @ d_w.T) @ u_w.T) * sc
                if weights is not None:
                    delta = delta * weights
                return output + delta.to(dtype=output.dtype)

            return _hook

        handles = []
        with self._lock:
            self._active_calls += 1
        try:
            for sub_mod, layer_key, d_w, u_w, sc in self._targets:
                handles.append(sub_mod.register_forward_hook(_make_hook(layer_key, d_w, u_w, sc)))
            return run_fn()
        finally:
            for h in handles:
                h.remove()
            with self._lock:
                self._active_calls -= 1
                if self._active_calls == 0 and step_devices:
                    stale = [k for k in self._dev_cache if k not in step_devices]
                    for k in stale:
                        del self._dev_cache[k]


def _validate_ridge_lambda(value: Any) -> float:
    try:
        lam = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"ridge_lambda must be a finite non-negative float, got {value!r}") from exc
    if not math.isfinite(lam) or lam < 0.0:
        raise ValueError(f"ridge_lambda must be finite and >= 0.0, got {value!r}")
    return 0.0 if lam == 0.0 else lam


class PhasePhotometricProjector(nn.Module):
    """Learned per-phase 24-ch H3 latent -> RGB/CIELAB projector with 21-D nullspace-safe inverse."""

    def __init__(self, hidden_dim: int = 48, ridge_lambda: float = PHOTO_RIDGE_LAMBDA):
        super().__init__()
        validated_lambda = _validate_ridge_lambda(ridge_lambda)
        init_w = STATIC_H3_RGB_FACTORS.unsqueeze(0).repeat(NUM_PHASES, 1, 1)
        init_b = STATIC_H3_RGB_BIAS.unsqueeze(0).repeat(NUM_PHASES, 1)
        self.rgb_factors = nn.Parameter(init_w.clone())  # [5, 24, 3]
        self.rgb_bias = nn.Parameter(init_b.clone())  # [5, 3]
        self.register_buffer("rgb_pinv", compute_ridge_pinv(init_w, ridge_lambda=validated_lambda))  # [5, 3, 24]
        self.ridge_lambda = validated_lambda

        self.mlp_in = nn.Linear(LATENT_CHANNELS + NUM_PHASES, hidden_dim)
        self.mlp_out = nn.Linear(hidden_dim, 3)
        # Non-zero initial gate with zero-initialized mlp_out preserves exact linear identity at step 0
        # while ensuring non-zero gradient flow into mlp_out from the first optimization step.
        self.mlp_gate = nn.Parameter(torch.full((NUM_PHASES, 1), 0.35, dtype=torch.float32))
        nn.init.zeros_(self.mlp_out.weight)
        nn.init.zeros_(self.mlp_out.bias)

    def refresh_pinv(self, ridge_lambda: float | None = None) -> None:
        target_lambda = self.ridge_lambda if ridge_lambda is None else _validate_ridge_lambda(ridge_lambda)
        with torch.no_grad():
            pinv = compute_ridge_pinv(self.rgb_factors.detach(), ridge_lambda=target_lambda)
            self.rgb_pinv.copy_(pinv)
        self.ridge_lambda = target_lambda

    def project_rgb(
        self,
        z: torch.Tensor,
        *,
        abs_offset: int = 0,
        linear_only: bool = False,
    ) -> torch.Tensor:
        """Project ``[B, 24, T, H, W]`` H3 video latent into ``[-1, +1]`` RGB ``[B, 3, T, H, W]``."""
        if z.ndim != 5 or int(z.shape[1]) != LATENT_CHANNELS:
            raise ValueError(f"Expected [B, 24, T, H, W] H3 video latent, got {tuple(z.shape)}")
        impl = _module_for_device(self, z.device)
        if impl is not self:
            return impl.project_rgb(z, abs_offset=abs_offset, linear_only=linear_only)
        b, _, t, h, w = z.shape
        zf = z.float()
        ph = token_phases(t, abs_offset, device=zf.device)
        w_t = self.rgb_factors[ph]  # [T, 24, 3]
        b_t = self.rgb_bias[ph]  # [T, 3]
        rgb = torch.einsum("bcthw,tcd->bdthw", zf, w_t) + b_t.T.view(1, 3, t, 1, 1)
        if not linear_only:
            oh = F.one_hot(ph, num_classes=NUM_PHASES).to(dtype=torch.float32)  # [T, 5]
            oh_map = oh.view(1, t, 1, 1, NUM_PHASES).expand(b, t, h, w, NUM_PHASES)
            feat = torch.cat([zf.permute(0, 2, 3, 4, 1), oh_map], dim=-1)  # [B, T, H, W, 29]
            res = self.mlp_out(F.silu(self.mlp_in(feat)))  # [B, T, H, W, 3]
            gate = torch.tanh(self.mlp_gate[ph]).view(1, t, 1, 1, 1)
            rgb = rgb + (res * gate).permute(0, 4, 1, 2, 3)
        return rgb.clamp(-1.0, 1.0)

    def project_srgb01(
        self,
        z: torch.Tensor,
        *,
        abs_offset: int = 0,
        linear_only: bool = False,
    ) -> torch.Tensor:
        """Project ``[B, 24, T, H, W]`` H3 video latent to ``[0, 1]`` sRGB ``[B, 3, T, H, W]``."""
        return (self.project_rgb(z, abs_offset=abs_offset, linear_only=linear_only) * 0.5 + 0.5).clamp(0.0, 1.0)

    def project_cielab(self, z: torch.Tensor, *, abs_offset: int = 0) -> torch.Tensor:
        """Project ``[B, 24, T, H, W]`` H3 video latent to CIELAB ``[B, 3, T, H, W]``."""
        b, _, t, h, w = z.shape
        srgb = self.project_srgb01(z, abs_offset=abs_offset, linear_only=False)
        flat = srgb.permute(0, 2, 1, 3, 4).reshape(b * t, 3, h, w)
        lab = srgb01_to_cielab(flat)
        return lab.reshape(b, t, 3, h, w).permute(0, 2, 1, 3, 4)

    def apply_photometric_anchor(
        self,
        z: torch.Tensor,
        anchor_z: torch.Tensor,
        *,
        abs_offset: int = 0,
        anchor_offset: int = 0,
        strength: float = 0.70,
        preserve_prefix_tokens: int = 0,
        preserve_suffix_tokens: int = 0,
        max_rgb_step: float = 0.14,
        gate_full: float = 0.24,
        gate_zero: float = 0.46,
    ) -> torch.Tensor:
        """Phase-aware 3D RGB highlight/midtone/shadow anchor preserving the 21-D orthogonal nullspace."""
        alpha = float(strength)
        if alpha <= 1e-5 or z.ndim != 5 or int(z.shape[1]) != LATENT_CHANNELS:
            return z
        t_total = int(z.shape[2])
        start = max(0, int(preserve_prefix_tokens))
        end = t_total - max(0, int(preserve_suffix_tokens))
        if start >= end:
            return z

        impl = _module_for_device(self, z.device)
        if impl is not self:
            return impl.apply_photometric_anchor(
                z,
                anchor_z,
                abs_offset=abs_offset,
                anchor_offset=anchor_offset,
                strength=strength,
                preserve_prefix_tokens=preserve_prefix_tokens,
                preserve_suffix_tokens=preserve_suffix_tokens,
                max_rgb_step=max_rgb_step,
                gate_full=gate_full,
                gate_zero=gate_zero,
            )

        orig_dtype = z.dtype
        out = z.float().clone()
        sub = out[:, :, start:end]
        sub_t = int(sub.shape[2])
        anchor_dev = anchor_z.to(device=z.device, dtype=torch.float32)
        anc_t = int(anchor_dev.shape[2])

        anc_rgb = self.project_rgb(anchor_dev, abs_offset=anchor_offset, linear_only=True)
        cur_rgb = self.project_rgb(sub, abs_offset=abs_offset + start, linear_only=True)

        # Group Phase 0 (still 1f) separately from Phases 1..4 (motion 4f) when computing target quantiles,
        # then map back through each token's exact phase pseudoinverse self.rgb_pinv[p].
        for is_p0 in (True, False):
            idx_list = [i for i in range(sub_t) if (((int(abs_offset) + start + i) % NUM_PHASES == 0) == is_p0)]
            if not idx_list:
                continue
            anc_idx_list = [i for i in range(anc_t) if (((int(anchor_offset) + i) % NUM_PHASES == 0) == is_p0)]
            idx = torch.tensor(idx_list, device=z.device, dtype=torch.long)
            if anc_idx_list:
                anc_idx = torch.tensor(anc_idx_list, device=z.device, dtype=torch.long)
                anc_sel = anc_rgb[:, :, anc_idx]
            else:
                anc_sel = anc_rgb
            cur_sel = cur_rgb[:, :, idx]

            anc_flat = anc_sel.permute(0, 2, 3, 4, 1).reshape(-1, 3)
            cur_flat = cur_sel.permute(0, 2, 3, 4, 1).reshape(-1, 3)
            cur_std = cur_flat.std(dim=0, unbiased=False).mean()
            valid_contrast = (cur_std >= 0.05).to(dtype=torch.float32)

            # Blend p50 midtone + p95 highlight so wall midtones never dim when highlights stay pinned.
            anc_p50 = torch.quantile(anc_flat, 0.50, dim=0)
            cur_p50 = torch.quantile(cur_flat, 0.50, dim=0)
            anc_p95 = torch.quantile(anc_flat, 0.95, dim=0)
            cur_p95 = torch.quantile(cur_flat, 0.95, dim=0)
            d_rgb = 0.65 * (anc_p50 - cur_p50) + 0.35 * (anc_p95 - cur_p95)
            norm_d = d_rgb.norm()
            ramp = ((gate_zero - norm_d) / max(1e-5, gate_zero - gate_full)).clamp(0.0, 1.0)
            gate = torch.where(norm_d <= gate_full, torch.ones_like(norm_d), ramp)
            gate = gate * valid_contrast * ((norm_d >= 1e-5) & (norm_d < gate_zero)).to(dtype=torch.float32)
            d_step = d_rgb.clamp(-max_rgb_step, max_rgb_step) * (alpha * gate)

            # Map 3D RGB delta back via exact per-token phase ridge pseudoinverse [K, 3, 24].
            sub_phases = torch.tensor(
                [(int(abs_offset) + start + i) % NUM_PHASES for i in idx_list],
                device=z.device,
                dtype=torch.long,
            )
            pinvs = self.rgb_pinv[sub_phases]  # [K, 3, 24]
            dz = torch.einsum("d,kdc->kc", d_step, pinvs).T.view(1, LATENT_CHANNELS, len(idx_list), 1, 1)
            sub[:, :, idx] = sub[:, :, idx] + dz

        out[:, :, start:end] = sub
        return out.to(dtype=orig_dtype)


class H3LatentRoundtripCalibrator(nn.Module):
    """Phase-conditioned 3D residual spectral & channel-affine Video VAE round-trip inverse corrector."""

    def __init__(self, hidden_channels: int = 64):
        super().__init__()
        self.hidden_channels = int(hidden_channels)
        self.phase_channel_delta = nn.Parameter(torch.zeros(NUM_PHASES, LATENT_CHANNELS, LATENT_CHANNELS))
        self.phase_bias = nn.Parameter(torch.zeros(NUM_PHASES, LATENT_CHANNELS))
        self.hf3_gain = nn.Parameter(torch.zeros(NUM_PHASES, LATENT_CHANNELS))

        self.in_proj = nn.Conv3d(LATENT_CHANNELS + NUM_PHASES, hidden_channels, kernel_size=1)
        self.spatial_dw = nn.Conv3d(
            hidden_channels,
            hidden_channels,
            kernel_size=(1, 3, 3),
            padding=0,
            groups=hidden_channels,
        )
        self.temporal_dw = nn.Conv3d(
            hidden_channels,
            hidden_channels,
            kernel_size=(3, 1, 1),
            padding=0,
            groups=hidden_channels,
        )
        self.pw_mix = nn.Conv3d(hidden_channels, hidden_channels, kernel_size=1)
        self.se_fc1 = nn.Linear(hidden_channels, hidden_channels // 2)
        self.se_fc2 = nn.Linear(hidden_channels // 2, hidden_channels)
        self.out_proj = nn.Conv3d(hidden_channels, LATENT_CHANNELS, kernel_size=1)
        self.step_cap = nn.Parameter(torch.full((LATENT_CHANNELS,), 0.12, dtype=torch.float32))
        self.register_buffer("calibrated_strength", torch.tensor(1.0, dtype=torch.float32))

        # Zero-init residual output at start of training so untrained identity is exact.
        nn.init.zeros_(self.out_proj.weight)
        nn.init.zeros_(self.out_proj.bias)

    def predict_residual(self, z: torch.Tensor, *, abs_offset: int = 0) -> torch.Tensor:
        """Predict bounded 24-ch inverse round-trip residual ``Delta_z`` for ``[B, 24, T, H, W]``."""
        impl = _module_for_device(self, z.device)
        if impl is not self:
            return impl.predict_residual(z, abs_offset=abs_offset)
        b, c, t, h, w = z.shape
        zf = z.float()
        ph = token_phases(t, abs_offset, device=zf.device)

        # 1. Per-phase channel cross-talk & bias inverse
        m_t = self.phase_channel_delta[ph]  # [T, 24, 24]
        b_t = self.phase_bias[ph].T.view(1, c, t, 1, 1)  # [1, 24, T, 1, 1]
        affine_res = torch.einsum("bcthw,tdc->bdthw", zf, m_t) + b_t

        # 2. Per-phase 3x3 spatial high-frequency restoration
        _, high3 = _split_hf_3x3(zf)
        hf_scale = 0.50 * torch.tanh(self.hf3_gain[ph]).T.view(1, c, t, 1, 1)
        hf_res = high3 * hf_scale

        # 3. 3D phase-conditioned depthwise-separable spatiotemporal conv residual
        oh = phase_onehot_5d(b, t, h, w, abs_offset=abs_offset, device=zf.device, dtype=torch.float32)
        feat = F.silu(self.in_proj(torch.cat([zf, oh], dim=1)))
        feat_sp = self.spatial_dw(F.pad(feat, (1, 1, 1, 1, 0, 0), mode="replicate"))
        feat_tm = self.temporal_dw(F.pad(feat_sp, (0, 0, 0, 0, 1, 1), mode="replicate"))
        feat_mix = F.silu(self.pw_mix(feat + feat_tm))
        se = torch.sigmoid(self.se_fc2(F.silu(self.se_fc1(feat_mix.mean(dim=(2, 3, 4)))))).view(b, -1, 1, 1, 1)
        conv_res = self.out_proj(feat_mix * se)

        raw_delta = affine_res + hf_res + conv_res
        cap = self.step_cap.abs().clamp(0.015, 0.25).view(1, c, 1, 1, 1)
        return (cap * torch.tanh(raw_delta / cap)) * self.calibrated_strength.float()

    def forward(
        self,
        z: torch.Tensor,
        *,
        abs_offset: int = 0,
        strength: float = 1.0,
        preserve_prefix_tokens: int = 0,
        preserve_suffix_tokens: int = 0,
    ) -> torch.Tensor:
        """Apply learned inverse round-trip calibration while keeping frozen prefix/suffix bit-identical."""
        alpha = float(strength)
        if alpha == 0.0:
            return z
        squeeze_4d = z.ndim == 4
        z5 = z.unsqueeze(0) if squeeze_4d else z
        if z5.ndim != 5 or int(z5.shape[1]) != LATENT_CHANNELS:
            raise ValueError(f"Expected [B, 24, T, H, W] H3 video latent, got {tuple(z.shape)}")
        t_total = int(z5.shape[2])
        start = max(0, int(preserve_prefix_tokens))
        end = t_total - max(0, int(preserve_suffix_tokens))
        if start >= end:
            return z

        orig_dtype = z.dtype
        delta = self.predict_residual(z5.float(), abs_offset=abs_offset)
        if start == 0 and end == t_total:
            out = (z5.float() + alpha * delta).to(dtype=orig_dtype)
        else:
            out = z5.clone()
            corrected = (z5[:, :, start:end].float() + alpha * delta[:, :, start:end]).to(dtype=orig_dtype)
            out[:, :, start:end] = corrected
        return out.squeeze(0) if squeeze_4d else out


class CalibratedVAEWrapper:
    """Drop-in proxy wrapping a ComfyUI Video VAE so ``encode()`` applies ``H3LatentRoundtripCalibrator``."""

    def __init__(
        self,
        vae: Any,
        calibrator: H3LatentRoundtripCalibrator | None = None,
        *,
        strength: float = 1.0,
        abs_offset: int = 0,
        weight_path: str | Path | None = None,
        weight_name: str | None = None,
        weight_stat_key: tuple[str, int | None, int | None, int | None, int | None] | None = None,
        weight_cache_epoch: int | None = None,
    ):
        self._vae = vae
        loaded_epoch: int | None = None
        if calibrator is not None:
            self._calibrator = calibrator
        else:
            with _CACHE_LOCK:
                loaded_epoch = _CALIBRATOR_CACHE_EPOCH
            self._calibrator = load_vae_roundtrip_calibrator()[1]
        self.strength = float(strength)
        self.abs_offset = int(abs_offset)
        resolved_path = Path(weight_path) if weight_path is not None else None
        if resolved_path is None and calibrator is None:
            resolved_path, _ = _resolve_manifest_weight_entry("vae_calibrator", VAE_CALIBRATOR_FILENAME)
        self.weight_path: Path | None = resolved_path
        if weight_stat_key is not None:
            self.weight_stat_key: tuple[str, int | None, int | None, int | None, int | None] | None = weight_stat_key
        elif resolved_path is not None and calibrator is None:
            self.weight_stat_key = _weight_cache_key(resolved_path)
        else:
            self.weight_stat_key = None
        if weight_cache_epoch is not None:
            self.weight_cache_epoch: int | None = int(weight_cache_epoch)
        elif resolved_path is not None and calibrator is None:
            self.weight_cache_epoch = loaded_epoch
        else:
            self.weight_cache_epoch = None
        if weight_name is not None:
            self.weight_name: str | None = str(weight_name)
        elif resolved_path is not None:
            self.weight_name = resolved_path.name
        else:
            self.weight_name = None

    def calibrate(
        self,
        latent: Any,
        *,
        abs_offset: int | None = None,
        preserve_prefix_tokens: int = 0,
        preserve_suffix_tokens: int = 0,
    ) -> Any:
        """Apply ``H3LatentRoundtripCalibrator`` once to an already-encoded video latent."""
        if self.strength == 0.0 or not torch.is_tensor(latent):
            return latent
        squeeze_4d = latent.ndim == 4
        z5 = latent.unsqueeze(0) if squeeze_4d else latent
        # Skip single-frame encodes (T < 2): continuation guide keyframes (MiniMaxH3AddGuide),
        # first/last stills, @image references, and face crops are not multi-hop video rollouts and
        # must stay matched to the host VAE's native single-frame latent manifold.
        if z5.ndim != 5 or int(z5.shape[1]) != LATENT_CHANNELS or int(z5.shape[2]) < 2:
            return latent
        off = self.abs_offset if abs_offset is None else int(abs_offset)
        with _pause_malloc_graph():
            cal = _module_for_device(self._calibrator, z5.device)
            with torch.no_grad():
                corrected = cal(
                    z5,
                    abs_offset=off,
                    strength=self.strength,
                    preserve_prefix_tokens=preserve_prefix_tokens,
                    preserve_suffix_tokens=preserve_suffix_tokens,
                )
        return corrected.squeeze(0) if squeeze_4d else corrected

    def _calibrate_encoded(self, encoded: Any) -> Any:
        return self.calibrate(encoded)

    def encode(self, pixels: torch.Tensor, *args: Any, **kwargs: Any) -> torch.Tensor:
        encoded = self._vae.encode(pixels, *args, **kwargs)
        return self._calibrate_encoded(encoded)

    def encode_tiled(self, pixels: torch.Tensor, *args: Any, **kwargs: Any) -> Any:
        encode_tiled_fn = getattr(self._vae, "encode_tiled", None)
        if not callable(encode_tiled_fn):
            return self.encode(pixels)
        encoded = encode_tiled_fn(pixels, *args, **kwargs)
        return self._calibrate_encoded(encoded)

    def decode(self, *args: Any, **kwargs: Any) -> Any:
        return self._vae.decode(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._vae, name)


class H3SeamTransitionAdapter(nn.Module):
    """Low-rank phase-aware latent kinematic & appearance transition adapter across ``[ctx_tok : ctx_tok + W]``."""

    def __init__(self, window_tokens: int = SEAM_WINDOW_TOKENS, rank_channels: int = 32):
        super().__init__()
        self.window_tokens = int(window_tokens)
        self.rank_channels = int(rank_channels)

        self.phase_mean_gain = nn.Parameter(torch.zeros(NUM_PHASES, LATENT_CHANNELS))
        self.phase_std_gain = nn.Parameter(torch.zeros(NUM_PHASES, LATENT_CHANNELS))
        self.vel_blend = nn.Parameter(torch.zeros(self.window_tokens, LATENT_CHANNELS))

        in_ch = LATENT_CHANNELS * 3 + NUM_PHASES  # [z - z_phase_ref, v_pre_extrap, z - z_seam_prev, phase_oh]
        self.in_proj = nn.Conv3d(in_ch, rank_channels, kernel_size=1)
        self.st_dw = nn.Conv3d(
            rank_channels,
            rank_channels,
            kernel_size=(3, 3, 3),
            padding=0,
            groups=rank_channels,
        )
        self.pw_mix = nn.Conv3d(rank_channels, rank_channels, kernel_size=1)
        self.out_proj = nn.Conv3d(rank_channels, LATENT_CHANNELS, kernel_size=1)
        self.step_cap = nn.Parameter(torch.full((LATENT_CHANNELS,), 0.30, dtype=torch.float32))

        nn.init.zeros_(self.out_proj.weight)
        nn.init.zeros_(self.out_proj.bias)

    def forward(
        self,
        video_latent: torch.Tensor,
        ctx_tok: int,
        *,
        ending_tokens: int = 0,
        strength: float = 1.0,
        abs_offset: int = 0,
    ) -> torch.Tensor:
        """Smooth post-seam transition tokens ``[ctx_tok : min(gen_end, ctx_tok + W)]`` with ``carryErr == 0.0``."""
        alpha = float(strength)
        c_tok = int(ctx_tok)
        end_tok = max(0, int(ending_tokens))
        if alpha <= 0.0 or video_latent.ndim != 5 or int(video_latent.shape[1]) != LATENT_CHANNELS:
            return video_latent
        b, c, t_total, h, w = video_latent.shape
        gen_end = t_total - end_tok
        win = min(self.window_tokens, gen_end - c_tok)
        if c_tok < 2 or win <= 0:
            return video_latent

        impl = _module_for_device(self, video_latent.device)
        if impl is not self:
            return impl(
                video_latent,
                c_tok,
                ending_tokens=end_tok,
                strength=alpha,
                abs_offset=abs_offset,
            )

        orig_dtype = video_latent.dtype
        zf = video_latent.float()
        prefix = zf[:, :, :c_tok]
        post = zf[:, :, c_tok : c_tok + win]  # [B, 24, win, H, W]

        # 1. Seam-adjacent phase-category reference token from the carried prefix for each post-seam token k in 0..win-1.
        # Match Phase-0 (1f) to the nearest Phase-0 prefix token, and Phase-1..4 (4f) to the nearest Phase-1..4 exit token
        # (never pulling post[0] back toward a stale 17-frame-older prefix token).
        post_phases = token_phases(win, abs_offset + c_tok, device=zf.device)
        last_p0_idx = next((i for i in range(c_tok - 1, -1, -1) if (int(abs_offset) + i) % NUM_PHASES == 0), c_tok - 1)
        last_p14_idx = next((i for i in range(c_tok - 1, -1, -1) if (int(abs_offset) + i) % NUM_PHASES != 0), c_tok - 1)
        ref_indices = [
            last_p0_idx if ((int(abs_offset) + c_tok + k) % NUM_PHASES == 0) else last_p14_idx
            for k in range(win)
        ]
        ref_idx_t = torch.tensor(ref_indices, device=zf.device, dtype=torch.long)
        z_phase_ref = prefix[:, :, ref_idx_t]  # [B, 24, win, H, W]

        # 2. Same-category kinematic velocity across the end of the carried prefix (normalized per frame).
        # Never subtract a 1-frame Phase-0 token from a 4-frame Phase-1 token (happens on every 5k+2 H3 context length!).
        last_is_p0 = ((int(abs_offset) + c_tok - 1) % NUM_PHASES == 0)
        prev_vel_idx = next(
            (i for i in range(c_tok - 2, -1, -1) if (((int(abs_offset) + i) % NUM_PHASES == 0) == last_is_p0)),
            None,
        )
        if prev_vel_idx is not None:
            dt_pre = max(1.0, _frame_center_time(abs_offset + c_tok - 1) - _frame_center_time(abs_offset + prev_vel_idx))
            v_per_frame = (prefix[:, :, -1] - prefix[:, :, prev_vel_idx]) / dt_pre  # [B, 24, H, W]
        else:
            v_per_frame = torch.zeros_like(prefix[:, :, -1])
        t_anchor = _frame_center_time(abs_offset + c_tok - 1)
        dts = torch.tensor(
            [max(0.5, _frame_center_time(abs_offset + c_tok + k) - t_anchor) for k in range(win)],
            device=zf.device,
            dtype=torch.float32,
        ).view(1, 1, win, 1, 1)
        # Damped kinematic extrapolation so motion handoff decays smoothly across the window
        kin_decay = torch.exp(-0.35 * torch.arange(win, device=zf.device, dtype=torch.float32)).view(1, 1, win, 1, 1)
        v_extrap = v_per_frame.unsqueeze(2) * dts * kin_decay
        z_kin_target = prefix[:, :, -1:].expand_as(post) + v_extrap

        # 3. Raised-cosine seam envelope w(k) in (0, 1], tapering smoothly to 0 at k = win
        k_idx = torch.arange(win, device=zf.device, dtype=torch.float32)
        envelope = 0.5 * (1.0 + torch.cos(math.pi * (k_idx + 0.5) / float(self.window_tokens + 0.5)))
        env5 = envelope.view(1, 1, win, 1, 1)

        # Branch A: Per-phase mean/std alignment toward seam-adjacent matching-category prefix reference
        p_mean_w = torch.sigmoid(self.phase_mean_gain[post_phases]).T.view(1, c, win, 1, 1) * 0.5
        p_std_w = torch.sigmoid(self.phase_std_gain[post_phases]).T.view(1, c, win, 1, 1) * 0.5
        cur_m = post.mean(dim=(3, 4), keepdim=True)
        ref_m = z_phase_ref.mean(dim=(3, 4), keepdim=True)
        cur_s = (post - cur_m).std(dim=(3, 4), unbiased=False, keepdim=True).clamp_min(1e-5)
        ref_s = (z_phase_ref - ref_m).std(dim=(3, 4), unbiased=False, keepdim=True).clamp_min(1e-5)
        stat_aligned = (post - cur_m) * (1.0 + p_std_w * (ref_s / cur_s - 1.0)) + (cur_m + p_mean_w * (ref_m - cur_m))
        stat_res = stat_aligned - post

        # Spatial composition-continuity gate in [0, 1] for pixel-wise kinematic/conv branches (B & C).
        # Prevents double-exposure ghosting when camera motion or framing transitions across the seam,
        # while keeping pure channel-statistics alignment (Branch A) active.
        p_ref0 = z_phase_ref[:, :, 0]
        p_post0 = post[:, :, 0]
        ref_c = (p_ref0 - p_ref0.mean(dim=(-2, -1), keepdim=True)).reshape(b, -1)
        post_c = (p_post0 - p_post0.mean(dim=(-2, -1), keepdim=True)).reshape(b, -1)
        cos_seam = (ref_c * post_c).sum(dim=-1) / (ref_c.norm(dim=-1) * post_c.norm(dim=-1)).clamp_min(1e-6)
        spatial_gate = ((cos_seam - 0.72) / 0.16).clamp(0.0, 1.0).view(b, 1, 1, 1, 1)

        # Branch B: Kinematic trajectory velocity blend on low-frequency component
        low_post, _ = _split_hf_3x3(post)
        low_kin, _ = _split_hf_3x3(z_kin_target)
        vel_w = 0.40 * torch.tanh(self.vel_blend[:win]).T.view(1, c, win, 1, 1)
        kin_res = vel_w * (low_kin - low_post)

        # Branch C: Low-rank 3D spatiotemporal residual network
        oh = phase_onehot_5d(b, win, h, w, abs_offset=abs_offset + c_tok, device=zf.device, dtype=torch.float32)
        seam_diff = post - z_phase_ref
        feat_in = torch.cat([post - z_phase_ref, low_kin - low_post, seam_diff, oh], dim=1)
        feat = F.silu(self.in_proj(feat_in))
        feat = self.st_dw(F.pad(feat, (1, 1, 1, 1, 1, 1), mode="replicate"))
        feat = F.silu(self.pw_mix(feat))
        net_res = self.out_proj(feat)

        cap = self.step_cap.abs().clamp(0.05, 0.80).view(1, c, 1, 1, 1)
        total_delta = env5 * cap * torch.tanh((stat_res + spatial_gate * (kin_res + net_res)) / cap)

        # Strictly touch ONLY [c_tok : c_tok + win]; [:c_tok] and [gen_end:] stay bit-identical!
        out = video_latent.clone()
        out[:, :, c_tok : c_tok + win] = (post + alpha * total_delta).to(dtype=orig_dtype)
        return out


_WeightCacheKey = tuple[str, int | None, int | None, int | None, int | None]
_CACHE_LOCK = threading.Lock()
_WEIGHT_CACHE_MAX = 8
_CALIBRATOR_CACHE_EPOCH = 0
_CALIBRATOR_CACHE: OrderedDict[_WeightCacheKey, tuple[PhasePhotometricProjector, H3LatentRoundtripCalibrator]] = OrderedDict()
_SEAM_ADAPTER_CACHE: OrderedDict[_WeightCacheKey, H3SeamTransitionAdapter] = OrderedDict()
_SEAM_LORA_CACHE: OrderedDict[_WeightCacheKey, dict[str, torch.Tensor]] = OrderedDict()

# Default-path compatibility slots kept in sync with the bounded LRU caches above.
_CACHED_CALIBRATOR_PAIR: tuple[PhasePhotometricProjector, H3LatentRoundtripCalibrator] | None = None
_CACHED_CALIBRATOR_KEY: _WeightCacheKey | None = None
_CACHED_SEAM_ADAPTER: H3SeamTransitionAdapter | None = None
_CACHED_SEAM_ADAPTER_KEY: _WeightCacheKey | None = None
_CACHED_SEAM_LORA: dict[str, torch.Tensor] | None = None
_CACHED_SEAM_LORA_KEY: _WeightCacheKey | None = None


def _weight_cache_key(path: Path) -> _WeightCacheKey:
    """Build a cache key from resolved path and stat metadata, falling back for virtual/mocked paths."""
    return continuity_resolution.file_stat_key(path)


def _lru_cache_get(cache: OrderedDict[_WeightCacheKey, Any], key: _WeightCacheKey) -> Any | None:
    """Lookup ``key`` inside ``cache`` (caller must hold ``_CACHE_LOCK``), promoting on hit."""
    cached = cache.get(key)
    if cached is not None:
        cache.move_to_end(key)
    return cached


def _lru_evict_realpath(cache: OrderedDict[_WeightCacheKey, Any], real_path: str, *, keep_key: _WeightCacheKey | None = None) -> None:
    """Evict all entries in ``cache`` matching ``real_path`` except ``keep_key`` (caller must hold ``_CACHE_LOCK``)."""
    norm_target = os.path.normcase(real_path)
    stale_keys = [k for k in cache if os.path.normcase(k[0]) == norm_target and k != keep_key]
    for stale in stale_keys:
        cache.pop(stale, None)


def _lru_cache_put(cache: OrderedDict[_WeightCacheKey, Any], key: _WeightCacheKey, value: Any) -> Any:
    """Insert ``(key, value)`` into bounded ``cache`` (caller must hold ``_CACHE_LOCK``).

    Returns an already-present value for ``key`` if another thread inserted it concurrently;
    otherwise evicts stale entries sharing ``key[0]`` and enforces ``_WEIGHT_CACHE_MAX``.
    """
    existing = cache.get(key)
    if existing is not None:
        cache.move_to_end(key)
        return existing
    _lru_evict_realpath(cache, key[0], keep_key=key)
    cache[key] = value
    cache.move_to_end(key)
    limit = max(0, int(_WEIGHT_CACHE_MAX))
    while len(cache) > limit:
        cache.popitem(last=False)
    return value


def clear_weight_caches() -> None:
    """Clear all in-memory weight LRU caches, default compatibility slots, and device replicas in a thread-safe manner."""
    global _CALIBRATOR_CACHE_EPOCH
    global _CACHED_CALIBRATOR_PAIR, _CACHED_CALIBRATOR_KEY
    global _CACHED_SEAM_ADAPTER, _CACHED_SEAM_ADAPTER_KEY
    global _CACHED_SEAM_LORA, _CACHED_SEAM_LORA_KEY
    with _CACHE_LOCK:
        _CALIBRATOR_CACHE_EPOCH += 1
        _CALIBRATOR_CACHE.clear()
        _SEAM_ADAPTER_CACHE.clear()
        _SEAM_LORA_CACHE.clear()
        _CACHED_CALIBRATOR_PAIR = None
        _CACHED_CALIBRATOR_KEY = None
        _CACHED_SEAM_ADAPTER = None
        _CACHED_SEAM_ADAPTER_KEY = None
        _CACHED_SEAM_LORA = None
        _CACHED_SEAM_LORA_KEY = None
    clear_device_caches()


def _save_safetensors_atomic(tensors: dict[str, torch.Tensor], dst: Path, *, metadata: dict[str, str]) -> None:
    """Write ``tensors`` via a sibling temp file and ``os.replace`` so overwrites are atomic and change ``st_ino``."""
    fd, tmp_name = tempfile.mkstemp(dir=str(dst.parent), prefix=f".{dst.name}.", suffix=".tmp")
    os.close(fd)
    try:
        save_file(tensors, tmp_name, metadata=metadata)
        os.replace(tmp_name, str(dst))
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _strip_prefix(sd: dict[str, torch.Tensor], prefix: str) -> dict[str, torch.Tensor]:
    plen = len(prefix)
    return {k[plen:]: v for k, v in sd.items() if k.startswith(prefix)}


def _read_safetensors_metadata(path: Path) -> dict[str, str]:
    try:
        from safetensors import safe_open

        with safe_open(str(path), framework="pt", device="cpu") as fh:
            meta = fh.metadata()
            return dict(meta) if isinstance(meta, dict) else {}
    except Exception:
        return {}


def save_vae_calibrator_bundle(
    projector: PhasePhotometricProjector,
    calibrator: H3LatentRoundtripCalibrator,
    path: str | Path | None = None,
    *,
    metadata: dict[str, str] | None = None,
) -> Path:
    """Save ``PhasePhotometricProjector`` + ``H3LatentRoundtripCalibrator`` to a single compact ``.safetensors``."""
    dst = Path(path) if path is not None else (WEIGHTS_DIR / VAE_CALIBRATOR_FILENAME)
    dst.parent.mkdir(parents=True, exist_ok=True)
    projector.refresh_pinv()
    tensors: dict[str, torch.Tensor] = {}
    for k, v in projector.state_dict().items():
        tensors[f"photometric.{k}"] = v.detach().float().cpu().contiguous()
    for k, v in calibrator.state_dict().items():
        tensors[f"calibrator.{k}"] = v.detach().float().cpu().contiguous()
    save_meta = dict(metadata) if metadata else {}
    save_meta["ridge_lambda"] = str(_validate_ridge_lambda(getattr(projector, "ridge_lambda", PHOTO_RIDGE_LAMBDA)))
    _save_safetensors_atomic(tensors, dst, metadata=save_meta)
    global _CALIBRATOR_CACHE_EPOCH, _CACHED_CALIBRATOR_PAIR, _CACHED_CALIBRATOR_KEY
    dst_real = os.path.normcase(os.path.realpath(dst))
    with _CACHE_LOCK:
        _CALIBRATOR_CACHE_EPOCH += 1
        _lru_evict_realpath(_CALIBRATOR_CACHE, dst_real)
        if path is None or (_CACHED_CALIBRATOR_KEY is not None and os.path.normcase(_CACHED_CALIBRATOR_KEY[0]) == dst_real):
            _CACHED_CALIBRATOR_PAIR = None
            _CACHED_CALIBRATOR_KEY = None
    return dst


def load_vae_roundtrip_calibrator(
    path: str | Path | None = None,
    *,
    use_cache: bool = True,
    verify_hash: bool | None = None,
) -> tuple[PhasePhotometricProjector, H3LatentRoundtripCalibrator]:
    """Load bundled or custom ``(PhasePhotometricProjector, H3LatentRoundtripCalibrator)`` on CPU in eval mode."""
    global _CACHED_CALIBRATOR_PAIR, _CACHED_CALIBRATOR_KEY
    entry: dict[str, Any] | None = None
    if path is None:
        src, entry = _resolve_manifest_weight_entry("vae_calibrator", VAE_CALIBRATOR_FILENAME)
    else:
        src = Path(path)

    if not src.is_file():
        raise FileNotFoundError(f"Trained H3 VAE calibrator weights not found at {src}")
    if _should_verify_weight_hash(src, path, verify_hash, entry):
        _verify_weight_sha256(src, entry)

    cache_key: _WeightCacheKey | None = None
    if use_cache:
        cache_key = _weight_cache_key(src)
        with _CACHE_LOCK:
            cached = _lru_cache_get(_CALIBRATOR_CACHE, cache_key)
            if cached is not None:
                if path is None:
                    _CACHED_CALIBRATOR_PAIR = cached
                    _CACHED_CALIBRATOR_KEY = cache_key
                return cached

    sd = load_file(str(src), device="cpu")
    meta = _read_safetensors_metadata(src)
    proj_sd = _strip_prefix(sd, "photometric.")
    cal_sd = _strip_prefix(sd, "calibrator.")

    hidden_mlp = int(proj_sd["mlp_in.weight"].shape[0]) if "mlp_in.weight" in proj_sd else 48
    hidden_cal = int(cal_sd["in_proj.weight"].shape[0]) if "in_proj.weight" in cal_sd else 64

    projector = PhasePhotometricProjector(hidden_dim=hidden_mlp)
    if "ridge_lambda" in meta:
        try:
            projector.ridge_lambda = _validate_ridge_lambda(meta["ridge_lambda"])
        except ValueError:
            pass
    missing_rgb_pinv = "rgb_pinv" not in proj_sd
    load_proj_sd = proj_sd
    if missing_rgb_pinv and hasattr(projector, "rgb_pinv"):
        load_proj_sd = dict(proj_sd)
        load_proj_sd["rgb_pinv"] = projector.rgb_pinv
    projector.load_state_dict(load_proj_sd, strict=True)
    if missing_rgb_pinv:
        projector.refresh_pinv()
    projector.eval()

    calibrator = H3LatentRoundtripCalibrator(hidden_channels=hidden_cal)
    calibrator.load_state_dict(cal_sd, strict=True)
    calibrator.eval()

    pair = (projector, calibrator)
    if use_cache and cache_key is not None:
        with _CACHE_LOCK:
            pair = _lru_cache_put(_CALIBRATOR_CACHE, cache_key, pair)
            if path is None and cache_key in _CALIBRATOR_CACHE:
                _CACHED_CALIBRATOR_PAIR = pair
                _CACHED_CALIBRATOR_KEY = cache_key
            elif _CACHED_CALIBRATOR_KEY is not None and _CACHED_CALIBRATOR_KEY not in _CALIBRATOR_CACHE:
                _CACHED_CALIBRATOR_PAIR = None
                _CACHED_CALIBRATOR_KEY = None
    return pair


def unwrap_calibrated_vae(vae: Any) -> Any:
    """Return the underlying raw Video VAE if ``vae`` is a ``CalibratedVAEWrapper``."""
    while isinstance(vae, CalibratedVAEWrapper):
        vae = vae._vae
    return vae


def wrap_vae_with_calibrator(
    vae: Any,
    *,
    strength: float = 1.0,
    abs_offset: int = 0,
    path: str | Path | None = None,
) -> CalibratedVAEWrapper:
    """Wrap any ComfyUI Video VAE with the Colab-trained round-trip inverse calibrator."""
    req_strength = float(strength)
    req_offset = int(abs_offset)
    if path is None:
        resolved_path, _ = _resolve_manifest_weight_entry("vae_calibrator", VAE_CALIBRATOR_FILENAME)
    else:
        resolved_path = Path(path)
    target_stat_key = _weight_cache_key(resolved_path)
    with _CACHE_LOCK:
        current_epoch = _CALIBRATOR_CACHE_EPOCH
    if isinstance(vae, CalibratedVAEWrapper):
        if (
            target_stat_key[1] is not None
            and vae.strength == req_strength
            and vae.abs_offset == req_offset
            and getattr(vae, "weight_stat_key", None) == target_stat_key
            and getattr(vae, "weight_cache_epoch", None) == current_epoch
        ):
            return vae
        base_vae = unwrap_calibrated_vae(vae)
    else:
        base_vae = vae
    _, calibrator = load_vae_roundtrip_calibrator(path=path)
    return CalibratedVAEWrapper(
        base_vae,
        calibrator,
        strength=req_strength,
        abs_offset=req_offset,
        weight_path=resolved_path,
        weight_name=resolved_path.name,
        weight_stat_key=target_stat_key,
        weight_cache_epoch=current_epoch,
    )


def save_seam_transition_adapter(
    adapter: H3SeamTransitionAdapter,
    path: str | Path | None = None,
    *,
    metadata: dict[str, str] | None = None,
) -> Path:
    dst = Path(path) if path is not None else (WEIGHTS_DIR / SEAM_ADAPTER_FILENAME)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tensors = {
        f"seam_adapter.{k}": v.detach().float().cpu().contiguous()
        for k, v in adapter.state_dict().items()
    }
    _save_safetensors_atomic(tensors, dst, metadata=metadata or {})
    global _CACHED_SEAM_ADAPTER, _CACHED_SEAM_ADAPTER_KEY
    dst_real = os.path.normcase(os.path.realpath(dst))
    with _CACHE_LOCK:
        _lru_evict_realpath(_SEAM_ADAPTER_CACHE, dst_real)
        if path is None or (_CACHED_SEAM_ADAPTER_KEY is not None and os.path.normcase(_CACHED_SEAM_ADAPTER_KEY[0]) == dst_real):
            _CACHED_SEAM_ADAPTER = None
            _CACHED_SEAM_ADAPTER_KEY = None
    return dst


def load_seam_transition_adapter(
    path: str | Path | None = None,
    *,
    use_cache: bool = True,
    verify_hash: bool | None = None,
) -> H3SeamTransitionAdapter:
    """Load bundled or custom ``H3SeamTransitionAdapter`` on CPU in eval mode."""
    global _CACHED_SEAM_ADAPTER, _CACHED_SEAM_ADAPTER_KEY
    entry: dict[str, Any] | None = None
    if path is None:
        src, entry = _resolve_manifest_weight_entry("seam_adapter", SEAM_ADAPTER_FILENAME)
    else:
        src = Path(path)

    if not src.is_file():
        raise FileNotFoundError(f"Trained H3 seam transition adapter weights not found at {src}")
    if _should_verify_weight_hash(src, path, verify_hash, entry):
        _verify_weight_sha256(src, entry)

    cache_key: _WeightCacheKey | None = None
    if use_cache:
        cache_key = _weight_cache_key(src)
        with _CACHE_LOCK:
            cached = _lru_cache_get(_SEAM_ADAPTER_CACHE, cache_key)
            if cached is not None:
                if path is None:
                    _CACHED_SEAM_ADAPTER = cached
                    _CACHED_SEAM_ADAPTER_KEY = cache_key
                return cached

    sd = _strip_prefix(load_file(str(src), device="cpu"), "seam_adapter.")
    win = int(sd["vel_blend"].shape[0]) if "vel_blend" in sd else SEAM_WINDOW_TOKENS
    rank_ch = int(sd["in_proj.weight"].shape[0]) if "in_proj.weight" in sd else 32
    adapter = H3SeamTransitionAdapter(window_tokens=win, rank_channels=rank_ch)
    adapter.load_state_dict(sd, strict=True)
    adapter.eval()

    if use_cache and cache_key is not None:
        with _CACHE_LOCK:
            adapter = _lru_cache_put(_SEAM_ADAPTER_CACHE, cache_key, adapter)
            if path is None and cache_key in _SEAM_ADAPTER_CACHE:
                _CACHED_SEAM_ADAPTER = adapter
                _CACHED_SEAM_ADAPTER_KEY = cache_key
            elif _CACHED_SEAM_ADAPTER_KEY is not None and _CACHED_SEAM_ADAPTER_KEY not in _SEAM_ADAPTER_CACHE:
                _CACHED_SEAM_ADAPTER = None
                _CACHED_SEAM_ADAPTER_KEY = None
    return adapter


def smooth_continuation_seam(
    video_latent: torch.Tensor,
    ctx_tok: int,
    *,
    ending_tokens: int = 0,
    strength: float = 1.0,
    abs_offset: int = 0,
    path: str | Path | None = None,
) -> torch.Tensor:
    """Apply the trained ``H3SeamTransitionAdapter`` to smooth ``ctx_tok -> ctx_tok + 6`` while keeping ``:ctx_tok`` exact."""
    if float(strength) <= 0.0 or int(ctx_tok) < 2:
        return video_latent
    base_adapter = load_seam_transition_adapter(path=path)
    adapter = _module_for_device(base_adapter, video_latent.device)
    with torch.no_grad():
        return adapter(
            video_latent,
            int(ctx_tok),
            ending_tokens=int(ending_tokens),
            strength=float(strength),
            abs_offset=int(abs_offset),
        )


def load_seam_continuity_lora_tensors(
    path: str | Path | None = None,
    *,
    use_cache: bool = True,
    verify_hash: bool | None = None,
) -> dict[str, torch.Tensor]:
    """Load ComfyUI-format Rank-4 MiniMax H3 DiT seam-continuity LoRA state dict."""
    global _CACHED_SEAM_LORA, _CACHED_SEAM_LORA_KEY
    entry: dict[str, Any] | None = None
    if path is None:
        src, entry = _resolve_manifest_weight_entry("dit_lora", SEAM_LORA_FILENAME)
    else:
        src = Path(path)

    if not src.is_file():
        raise FileNotFoundError(f"Trained H3 seam continuity LoRA not found at {src}")
    if _should_verify_weight_hash(src, path, verify_hash, entry):
        _verify_weight_sha256(src, entry)

    cache_key: _WeightCacheKey | None = None
    if use_cache:
        cache_key = _weight_cache_key(src)
        with _CACHE_LOCK:
            cached = _lru_cache_get(_SEAM_LORA_CACHE, cache_key)
            if cached is not None:
                if path is None:
                    _CACHED_SEAM_LORA = cached
                    _CACHED_SEAM_LORA_KEY = cache_key
                return cached

    sd = load_file(str(src), device="cpu")
    if use_cache and cache_key is not None:
        with _CACHE_LOCK:
            sd = _lru_cache_put(_SEAM_LORA_CACHE, cache_key, sd)
            if path is None and cache_key in _SEAM_LORA_CACHE:
                _CACHED_SEAM_LORA = sd
                _CACHED_SEAM_LORA_KEY = cache_key
            elif _CACHED_SEAM_LORA_KEY is not None and _CACHED_SEAM_LORA_KEY not in _SEAM_LORA_CACHE:
                _CACHED_SEAM_LORA = None
                _CACHED_SEAM_LORA_KEY = None
    return sd


def _get_seam_lora_stats(patched_model: Any) -> dict[str, int] | None:
    """Return ``{"matched": int, "skipped": int}`` recorded by sidecar ``apply_seam_continuity_lora``, if any."""
    sidecar = getattr(patched_model, "_sidecar", None)
    if sidecar is not None and hasattr(sidecar, "matched_count") and hasattr(sidecar, "skipped_count"):
        return {"matched": int(sidecar.matched_count), "skipped": int(sidecar.skipped_count)}
    model_options = getattr(patched_model, "model_options", None)
    if isinstance(model_options, dict):
        stats = model_options.get("h3c_seam_lora_stats")
        if isinstance(stats, dict) and "matched" in stats and "skipped" in stats:
            return {"matched": int(stats["matched"]), "skipped": int(stats["skipped"])}
    return None


def _validate_and_log_sidecar_binding(runner: _SidecarLoRARunner, lora_label: str, parsed_count: int) -> None:
    if runner.matched_count == 0:
        raise ValueError(
            f"{LEARNED_CONTINUITY_WHO}: LoRA '{lora_label}' matched zero target layers on diffusion_model "
            f"(parsed {parsed_count} LoRA pairs, 0 bound)."
        )
    if runner.skipped_count > 0:
        preview = ", ".join(runner.skipped_keys[:5])
        suffix = "..." if runner.skipped_count > 5 else ""
        _LOGGER.warning(
            "%s: LoRA '%s' bound %d target layer(s) and skipped %d unmatched key(s) (%s%s).",
            LEARNED_CONTINUITY_WHO,
            lora_label,
            runner.matched_count,
            runner.skipped_count,
            preview,
            suffix,
        )


_SEAM_LORA_WRAPPER_KEY = "h3c_seam_continuity_lora_v1"


def _clear_seam_lora_wrappers(model_options: Any) -> None:
    """Remove any existing seam-continuity LoRA wrappers from ``model_options``."""
    if not isinstance(model_options, dict):
        return
    t_opts = model_options.get("transformer_options")
    if not isinstance(t_opts, dict):
        return
    wrappers_map = t_opts.get("wrappers")
    if not isinstance(wrappers_map, dict):
        return
    try:
        import comfy.patcher_extension as pe  # type: ignore[import-not-found]
        wrapper_types: tuple[Any, ...] = (pe.WrappersMP.DIFFUSION_MODEL, pe.WrappersMP.OUTER_SAMPLE)
    except Exception:
        wrapper_types = ("diffusion_model", "outer_sample")
    for w_type in wrapper_types:
        bucket = wrappers_map.get(w_type)
        if isinstance(bucket, dict):
            bucket.pop(_SEAM_LORA_WRAPPER_KEY, None)


class _HookedDiffusionModule(nn.Module):
    def __init__(self, inner: nn.Module, sidecar: _SidecarLoRARunner):
        super().__init__()
        self.inner = inner
        self._sidecar = sidecar

    def forward(self, x: Any, timestep: Any, context: Any, transformer_options: dict[str, Any] | None = None, **kwargs: Any) -> Any:
        t_opts = transformer_options if transformer_options is not None else {}
        dmask = kwargs.get("denoise_mask")
        return self._sidecar.run(
            lambda: self.inner(x, timestep, context, transformer_options=t_opts, **kwargs),
            dmask,
            t_opts,
        )


def apply_seam_continuity_lora(
    model: Any,
    *,
    strength: float = 1.0,
    path: str | Path | None = None,
    seam_scoped: bool = False,
    seam_window_tokens: int = 8,
) -> Any:
    """Apply the Colab-trained H3 DiT seam-continuity LoRA to a ComfyUI ``ModelPatcher`` (or raw ``MiniMaxH3Model``).

    - When ``seam_scoped=False`` (default) and ``model`` is a ComfyUI ``ModelPatcher``, uses native
      ``comfy.sd.load_lora_for_models`` so the resulting model plugs straight into ``H3C_ContinuationModel``.
    - When ``seam_scoped=True`` (or on raw ``nn.Module`` instances / quantized sidecar execution), attaches
      scoped non-mutating FP32 sidecar forward hooks concentrated across the post-carry seam transition window.
    """
    eff_strength = float(strength)
    if abs(eff_strength) <= 1e-8:
        if hasattr(model, "clone"):
            cloned = model.clone()
            if isinstance(getattr(cloned, "model_options", None), dict):
                cloned.model_options.pop("h3c_seam_lora_stats", None)
                _clear_seam_lora_wrappers(cloned.model_options)
            return cloned
        if isinstance(model, _HookedDiffusionModule):
            base = model.inner
            while isinstance(base, _HookedDiffusionModule):
                base = base.inner
            return base
        return model

    lora_label = Path(path).name if path is not None else SEAM_LORA_FILENAME
    lora_sd = load_seam_continuity_lora_tensors(path=path)

    if not seam_scoped and hasattr(model, "clone") and hasattr(model, "add_patches"):
        import comfy.sd

        patched, _ = comfy.sd.load_lora_for_models(model, None, lora_sd, eff_strength, 0.0)
        if isinstance(getattr(patched, "model_options", None), dict):
            patched.model_options.pop("h3c_seam_lora_stats", None)
            _clear_seam_lora_wrappers(patched.model_options)
        return patched

    # Sidecar hook mode: works on ModelPatcher.clone() (via WrappersMP.DIFFUSION_MODEL) or direct MiniMaxH3Model
    try:
        parsed = lora_keys.parse_lora_state_dict(lora_sd, to_cpu_fp32=True)
    except ValueError as exc:
        raise ValueError(f"{LEARNED_CONTINUITY_WHO}: LoRA '{lora_label}': {exc}") from exc

    if not parsed.layers:
        raise ValueError(
            f"{LEARNED_CONTINUITY_WHO}: LoRA '{lora_label}' contains zero valid LoRA down/up weight pairs "
            f"(0 target layers matched the model)."
        )

    parsed_pairs: dict[str, tuple[torch.Tensor, torch.Tensor, float]] = {
        layer_key: (layer.down, layer.up, eff_strength * layer.scale)
        for layer_key, layer in parsed.layers.items()
    }

    if hasattr(model, "clone") and hasattr(model, "model_options"):
        import comfy.patcher_extension as pe

        cloned = model.clone()
        dm = cloned.model.diffusion_model
        runner = _SidecarLoRARunner(
            dm,
            parsed_pairs,
            seam_scoped=seam_scoped,
            seam_window_tokens=seam_window_tokens,
            extra_skipped=parsed.skipped_keys,
            lora_label=lora_label,
        )
        _validate_and_log_sidecar_binding(runner, lora_label, len(parsed_pairs))

        tls = threading.local()

        def _wrapper(
            executor: Any,
            x: Any,
            timestep: Any,
            context: Any,
            transformer_options: dict[str, Any] = {},
            minimax_payload: Any = None,
            denoise_mask: Any = None,
            audio_denoise_mask: Any = None,
            **kwargs: Any,
        ) -> Any:
            in_sample = getattr(tls, "sample_depth", 0) > 0
            try:
                return runner.run(
                    lambda: executor(
                        x,
                        timestep,
                        context,
                        transformer_options,
                        minimax_payload=minimax_payload,
                        denoise_mask=denoise_mask,
                        audio_denoise_mask=audio_denoise_mask,
                        **kwargs,
                    ),
                    denoise_mask,
                    transformer_options,
                )
            finally:
                if not in_sample:
                    runner.clear_device_cache()

        def _outer_sample_wrapper(executor: Any, *args: Any, **kwargs: Any) -> Any:
            prev_depth = getattr(tls, "sample_depth", 0)
            tls.sample_depth = prev_depth + 1
            try:
                return executor(*args, **kwargs)
            finally:
                tls.sample_depth = prev_depth
                if prev_depth == 0:
                    runner.clear_device_cache()

        _clear_seam_lora_wrappers(cloned.model_options)
        pe.add_wrapper_with_key(
            pe.WrappersMP.DIFFUSION_MODEL,
            _SEAM_LORA_WRAPPER_KEY,
            _wrapper,
            cloned.model_options,
            is_model_options=True,
        )
        cloned.model_options["h3c_seam_lora_stats"] = {
            "matched": runner.matched_count,
            "skipped": runner.skipped_count,
        }
        pe.add_wrapper_with_key(
            pe.WrappersMP.OUTER_SAMPLE,
            _SEAM_LORA_WRAPPER_KEY,
            _outer_sample_wrapper,
            cloned.model_options,
            is_model_options=True,
        )
        return cloned

    if isinstance(model, nn.Module):
        base_model = model
        while isinstance(base_model, _HookedDiffusionModule):
            base_model = base_model.inner
        runner = _SidecarLoRARunner(
            base_model,
            parsed_pairs,
            seam_scoped=seam_scoped,
            seam_window_tokens=seam_window_tokens,
            extra_skipped=parsed.skipped_keys,
            lora_label=lora_label,
        )
        _validate_and_log_sidecar_binding(runner, lora_label, len(parsed_pairs))
        return _HookedDiffusionModule(base_model, runner)

    raise TypeError(f"Unsupported model type for apply_seam_continuity_lora: {type(model)!r}")


# ---------------------------------------------------------------------------
# ComfyUI V3 Nodes: H3C_LearnedContinuity & H3C_SeamLatentPolish
# ---------------------------------------------------------------------------

CATEGORY = "H3 Continuity"
LEARNED_CONTINUITY_WHO = "H3 Learned Continuity (Colab Weights)"
SEAM_POLISH_WHO = "H3 Seam Latent Polish"


_BUILTIN_KINDS_BY_FILENAME = continuity_resolution._BUILTIN_KINDS_BY_FILENAME
_COMFY_WEIGHT_FOLDER_NAMES = continuity_resolution._COMFY_WEIGHT_FOLDER_NAMES


def _normalize_weight_kind(kind: str | None) -> str | None:
    return continuity_resolution._normalize_weight_kind(kind)


def _manifest_artifact_kinds() -> dict[str, str]:
    """Return ``{filename: normalized_kind}`` from ``manifest.json``, falling back to built-in defaults."""
    return continuity_resolution._manifest_artifact_kinds(weights_dir=Path(WEIGHTS_DIR))


def _allowed_weight_roots() -> list[Path]:
    """Return allowed canonical root directories for node-selected continuity weights."""
    return continuity_resolution._allowed_weight_roots(weights_dir=Path(WEIGHTS_DIR))


def list_bundled_safetensors(
    preferred_first: str | None = VAE_CALIBRATOR_FILENAME,
    kind: str | None = None,
) -> list[str]:
    """List bundled `.safetensors` filenames in `h3_continuity/weights/`, optionally filtered by manifest `kind`."""
    expected_kind = _normalize_weight_kind(kind)
    artifact_kinds = _manifest_artifact_kinds() if expected_kind is not None else {}

    def _matches_kind(filename: str) -> bool:
        if expected_kind is None:
            return True
        declared = artifact_kinds.get(filename)
        # Allow custom unmanifested .safetensors files in WEIGHTS_DIR alongside matching manifested weights.
        return declared is None or declared == expected_kind

    found = sorted(
        p.name
        for p in WEIGHTS_DIR.glob("*.safetensors")
        if p.is_file() and not weights_manifest._is_link_or_junction(p) and _matches_kind(p.name)
    )
    if expected_kind is not None:
        default_for_kind = weights_manifest.DEFAULT_FILENAMES_BY_KIND.get(expected_kind)
        builtins: tuple[str, ...] = (default_for_kind,) if default_for_kind else ()
    else:
        builtins = (VAE_CALIBRATOR_FILENAME, SEAM_LORA_FILENAME, SEAM_ADAPTER_FILENAME)

    for builtin in builtins:
        builtin_path = WEIGHTS_DIR / builtin
        if (
            builtin_path.is_file()
            and not weights_manifest._is_link_or_junction(builtin_path)
            and _matches_kind(builtin)
            and builtin not in found
        ):
            found.append(builtin)

    if not found:
        if builtins:
            found = list(builtins)
        elif preferred_first:
            found = [preferred_first]
        else:
            found = [VAE_CALIBRATOR_FILENAME, SEAM_LORA_FILENAME, SEAM_ADAPTER_FILENAME]

    if preferred_first and _matches_kind(preferred_first):
        if preferred_first in found:
            found = [preferred_first] + [name for name in found if name != preferred_first]
        else:
            found = [preferred_first] + found
    return found


def _resolve_weight_file(
    selected: str | Path | None,
    default_filename: str,
    *,
    expected_kind: str | None = None,
) -> tuple[Path | None, str]:
    """Resolve a combo/path weight selection to `(optional_custom_path_or_None_for_default_cache, display_name)`."""
    default_path = Path(os.path.realpath(WEIGHTS_DIR / default_filename))
    if selected is None or (isinstance(selected, str) and "\x00" not in selected and selected.strip() == ""):
        continuity_resolution.confine_selectable_weight_path(
            default_filename,
            expected_kind=expected_kind,
            require_exists=False,
            weights_dir=Path(WEIGHTS_DIR),
        )
        return None, default_filename
    resolved = continuity_resolution.confine_selectable_weight_path(
        selected,
        expected_kind=expected_kind,
        require_exists=True,
        weights_dir=Path(WEIGHTS_DIR),
    )
    if os.path.normcase(str(resolved)) == os.path.normcase(str(default_path)):
        return None, resolved.name
    return resolved, resolved.name


def _weight_stamp(
    selected: str | Path | None,
    default_filename: str,
    *,
    expected_kind: str | None = None,
) -> tuple[str, int | None, int | None, int | None, int | None]:
    custom_path, _name = _resolve_weight_file(selected, default_filename, expected_kind=expected_kind)
    target = custom_path if custom_path is not None else (WEIGHTS_DIR / default_filename)
    return weights_manifest.file_stat_key(target)


def _extract_trailing_frozen_tokens(denoise_mask: torch.Tensor | None, t_tok: int) -> int:
    """Return contiguous trailing frozen token count `end_tok` (`0` if unmasked or all-frozen) for 3D/4D/5D masks."""
    if denoise_mask is None or not torch.is_tensor(denoise_mask) or t_tok <= 0:
        return 0
    if denoise_mask.ndim == 5:
        mask3d = denoise_mask[0, 0]
    elif denoise_mask.ndim == 4:
        mask3d = denoise_mask[0]
    elif denoise_mask.ndim == 3:
        mask3d = denoise_mask
    else:
        return 0
    if int(mask3d.shape[0]) != int(t_tok):
        return 0
    per_tok_active = mask3d.float().amax(dim=(-2, -1)) >= 0.5
    if not bool(per_tok_active.any()):
        return 0
    flipped = torch.flip(per_tok_active.to(torch.int64), dims=(0,))
    return int(flipped.argmax().item())


def _extract_audio_frozen_edges(audio_mask: torch.Tensor | None, total_ticks: int) -> tuple[int, int]:
    """Return `(leading_frozen_ticks, trailing_frozen_ticks)` from an H3 3D/4D audio `noise_mask`."""
    if audio_mask is None or not torch.is_tensor(audio_mask) or total_ticks <= 0:
        return 0, 0
    if int(audio_mask.shape[-1]) != int(total_ticks):
        return 0, 0
    reduce_dims = tuple(range(audio_mask.ndim - 1))
    per_tick_active = (audio_mask.float().amax(dim=reduce_dims) if reduce_dims else audio_mask.float()) >= 0.5
    if not bool(per_tick_active.any()):
        return 0, 0
    lead = int(per_tick_active.to(torch.int64).argmax().item())
    trail = int(torch.flip(per_tick_active.to(torch.int64), dims=(0,)).argmax().item())
    return lead, trail


def _resolve_root_audio_for_polish(
    segment: Any,
    audio_latent: torch.Tensor,
    ctx_ticks: int,
) -> tuple[torch.Tensor | None, str]:
    """Locate the cleanest available scene-root 40 Hz audio latent anchor for `H3C_SeamLatentPolish`."""
    if segment is not None:
        # 1. Try canonical scene/location root segment on disk (supports Scene A -> Scene B -> Scene A)
        try:
            from . import protection, store

            info = protection.effective_protection_source(segment) or {}
            source_entry = info.get("source") if info.get("status") == "ready" else None
            seq = getattr(segment, "sequence", None)
            folder = info.get("source_dir") or getattr(seq, "folder", None)
            if isinstance(source_entry, dict) and folder and store.has_segment_latents(folder, source_entry):
                _, root_audio = store.load_segment_latents(folder, source_entry)
                if torch.is_tensor(root_audio) and root_audio.shape[-1] >= 4:
                    label = f"root_box_{source_entry.get('index', 'anchor')}"
                    return root_audio, label
        except Exception:
            pass

        # 2. Preceding full segment audio on `segment.sequence.audio`
        seq = getattr(segment, "sequence", None)
        seq_audio = getattr(seq, "audio", None) if seq is not None else None
        if torch.is_tensor(seq_audio) and int(seq_audio.shape[-1]) >= 4:
            return seq_audio, "prev_segment"

        # 3. Carried prefix audio on `segment.carried_audio`
        carried_audio = getattr(segment, "carried_audio", None)
        if torch.is_tensor(carried_audio) and int(carried_audio.shape[-1]) >= 4:
            return carried_audio, "carried_prefix"

    # 4. Frozen carried ticks inside the current audio latent itself
    if ctx_ticks >= 4 and int(audio_latent.shape[-1]) > ctx_ticks:
        return audio_latent[..., :ctx_ticks], "prefix_ticks"

    return None, "none"


def learned_continuity_cache_descriptor(
    *,
    enable_vae_calibrator: bool = True,
    calibrator_weights: str = VAE_CALIBRATOR_FILENAME,
    calibrator_blend: float = 1.0,
    enable_seam_lora: bool = True,
    lora_weights: str = SEAM_LORA_FILENAME,
    seam_lora_strength: float = 0.65,
    seam_scoped: bool = True,
    continues: bool | None = None,
) -> dict[str, Any]:
    """Deterministic descriptor for `H3C_DiskCache` graph hashing."""
    cal_on = bool(enable_vae_calibrator) and float(calibrator_blend) > 0.0
    lora_on = bool(enable_seam_lora) and float(seam_lora_strength) > 0.0
    desc: dict[str, Any] = {
        "cal_on": cal_on,
        "cal_blend": round(float(calibrator_blend), 6) if cal_on else 0.0,
        "cal_stamp": (
            _weight_stamp(calibrator_weights, VAE_CALIBRATOR_FILENAME, expected_kind="vae_calibrator")
            if cal_on
            else None
        ),
        "lora_on": lora_on,
        "lora_strength": round(float(seam_lora_strength), 6) if lora_on else 0.0,
        "lora_scoped": bool(seam_scoped) if lora_on else False,
        "lora_stamp": (
            _weight_stamp(lora_weights, SEAM_LORA_FILENAME, expected_kind="dit_lora")
            if lora_on
            else None
        ),
    }
    if continues is not None:
        desc["continues"] = bool(continues)
    return desc


def seam_polish_cache_descriptor(
    segment: Any,
    *,
    enable_seam_adapter: bool = True,
    adapter_weights: str = SEAM_ADAPTER_FILENAME,
    seam_adapter_strength: float = 0.60,
    enable_phase_deflicker: bool = True,
    deflicker_strength: float = 0.35,
    enable_audio_stabilizer: bool = True,
    audio_stabilizer_strength: float = 0.50,
) -> dict[str, Any]:
    """Deterministic descriptor for `H3C_DiskCache` graph hashing when `H3C_SeamLatentPolish` sits before DiskCache."""
    tl_rec = (getattr(segment, "timeline", None) or {}) if segment is not None else {}
    ctx_frames = int(getattr(segment, "context_frames", 0) or 0) if segment is not None else 0
    has_carry = bool(getattr(segment, "carried_video", None) is not None) if segment is not None else False
    end_vid = getattr(segment, "ending_video", None) if segment is not None else None
    end_tok = int(end_vid.shape[2]) if torch.is_tensor(end_vid) and end_vid.ndim == 5 else 0
    c_ticks = int(getattr(segment, "carried_ticks", 0) or 0) if segment is not None else 0
    c_start = int(getattr(segment, "carried_audio_start", 0) or 0) if segment is not None else 0
    ad_on = bool(enable_seam_adapter) and float(seam_adapter_strength) > 0.0
    df_on = bool(enable_phase_deflicker) and float(deflicker_strength) > 0.0
    au_on = bool(enable_audio_stabilizer) and float(audio_stabilizer_strength) > 0.0

    root_stamp = None
    if au_on and segment is not None:
        try:
            from . import protection, store

            info = protection.effective_protection_source(segment) or {}
            source_entry = info.get("source") if info.get("status") == "ready" else None
            seq = getattr(segment, "sequence", None)
            folder = info.get("source_dir") or getattr(seq, "folder", None)
            if isinstance(source_entry, dict) and folder and store.has_segment_latents(folder, source_entry):
                root_stamp = store.latent_stamp(folder, source_entry)
        except Exception:
            root_stamp = None

    return {
        "flatten": "flatten" in tl_rec,
        "audio_only": bool(tl_rec.get("audio_only") or tl_rec.get("patch_kind") == "audio_patch"),
        "patch": "patch" in tl_rec,
        "ctx_frames": ctx_frames,
        "has_carry": has_carry,
        "end_tok": end_tok,
        "c_ticks": c_ticks,
        "c_start": c_start,
        "ad_on": ad_on,
        "ad_strength": round(float(seam_adapter_strength), 6) if ad_on else 0.0,
        "ad_stamp": (
            _weight_stamp(adapter_weights, SEAM_ADAPTER_FILENAME, expected_kind="seam_adapter")
            if ad_on
            else None
        ),
        "df_on": df_on,
        "df_strength": round(float(deflicker_strength), 6) if df_on else 0.0,
        "au_on": au_on,
        "au_strength": round(float(audio_stabilizer_strength), 6) if au_on else 0.0,
        "root_stamp": root_stamp,
    }


try:
    from comfy_api.latest import io as _comfy_io
except ImportError:  # pragma: no cover - standalone Colab training environments without comfy-api
    _comfy_io = None  # type: ignore[assignment]

if _comfy_io is not None:
    _SegmentType = _comfy_io.Custom("H3C_SEGMENT")

    class H3C_LearnedContinuity(_comfy_io.ComfyNode):
        """ComfyUI V3 node exposing Colab-trained Video VAE round-trip calibration & H3 DiT seam-continuity LoRA."""

        @classmethod
        def define_schema(cls):
            cal_opts = list_bundled_safetensors(VAE_CALIBRATOR_FILENAME, kind="vae_calibrator")
            lora_opts = list_bundled_safetensors(SEAM_LORA_FILENAME, kind="dit_lora")
            return _comfy_io.Schema(
                node_id="H3C_LearnedContinuity",
                display_name=LEARNED_CONTINUITY_WHO,
                category=CATEGORY,
                description=(
                    "Applies Colab-trained MiniMax H3 continuity weights: wraps the Video VAE in "
                    "CalibratedVAEWrapper (suppressing multi-hop 24-ch round-trip blur, contrast loss, "
                    "and CIELAB drift on encode) and patches the H3 DiT model with the Rank-4 seam-continuity "
                    "LoRA (optionally scoped strictly to continuing clips' post-carry seam window)."
                ),
                inputs=[
                    _comfy_io.Model.Input(
                        "model",
                        tooltip="MiniMax H3 diffusion model (ModelPatcher) to patch with the Colab-trained seam-continuity LoRA.",
                    ),
                    _comfy_io.Vae.Input(
                        "vae",
                        optional=True,
                        tooltip="Optional MiniMax H3 Video VAE to wrap in CalibratedVAEWrapper for multi-hop encode round-trip calibration.",
                    ),
                    _SegmentType.Input(
                        "segment",
                        optional=True,
                        tooltip="Optional H3 Timeline or H3 Continue segment for run context reporting and disk-cache coordination.",
                    ),
                    _comfy_io.Boolean.Input(
                        "enable_vae_calibrator",
                        default=True,
                        tooltip="Wrap connected Video VAE in CalibratedVAEWrapper using the selected calibrator .safetensors.",
                    ),
                    _comfy_io.Combo.Input(
                        "calibrator_weights",
                        options=cal_opts,
                        default=VAE_CALIBRATOR_FILENAME,
                        tooltip="Bundled Colab-trained Video VAE round-trip calibrator .safetensors in h3_continuity/weights/.",
                    ),
                    _comfy_io.Float.Input(
                        "calibrator_blend",
                        default=1.0,
                        min=0.0,
                        max=1.0,
                        step=0.05,
                        tooltip="Learned Video VAE round-trip calibration blend on encode() (1.0 = full inverse correction; 0.0 = raw VAE).",
                    ),
                    _comfy_io.Boolean.Input(
                        "enable_seam_lora",
                        default=True,
                        tooltip="Patch model with the Colab-trained Rank-4 H3 DiT seam-continuity LoRA.",
                    ),
                    _comfy_io.Combo.Input(
                        "lora_weights",
                        options=lora_opts,
                        default=SEAM_LORA_FILENAME,
                        tooltip="Bundled Colab-trained H3 DiT seam-continuity LoRA .safetensors in h3_continuity/weights/.",
                    ),
                    _comfy_io.Float.Input(
                        "seam_lora_strength",
                        default=0.65,
                        min=0.0,
                        max=2.0,
                        step=0.05,
                        tooltip="Seam-continuity LoRA multiplier (default 0.65; 0.0 = unpatched model clone).",
                    ),
                    _comfy_io.Boolean.Input(
                        "seam_scoped",
                        default=True,
                        tooltip="When True, scopes FP32 LoRA sidecar hooks strictly to continuing clips' post-carry seam tokens (Clip 1 stays bit-identical). When False, applies full-clip LoRA weight patches.",
                    ),
                ],
                outputs=[
                    _comfy_io.Model.Output(display_name="model"),
                    _comfy_io.Vae.Output(display_name="vae"),
                    _comfy_io.String.Output(display_name="info"),
                ],
            )

        @classmethod
        def validate_inputs(
            cls,
            enable_vae_calibrator=None,
            calibrator_weights=None,
            calibrator_blend=None,
            enable_seam_lora=None,
            lora_weights=None,
            seam_lora_strength=None,
            seam_scoped=None,
            **kwargs,
        ):
            from . import continuity_resolution, validation
            checks = [
                validation.validate_bool(
                    enable_vae_calibrator, label="enable_vae_calibrator",
                    node=LEARNED_CONTINUITY_WHO,
                ),
                validation.validate_bool(
                    enable_seam_lora, label="enable_seam_lora",
                    node=LEARNED_CONTINUITY_WHO,
                ),
                validation.validate_bool(
                    seam_scoped, label="seam_scoped",
                    node=LEARNED_CONTINUITY_WHO,
                ),
                validation.validate_float_range(
                    calibrator_blend, label="calibrator_blend", min_value=0.0, max_value=1.0,
                    node=LEARNED_CONTINUITY_WHO,
                ),
                validation.validate_float_range(
                    seam_lora_strength, label="seam_lora_strength", min_value=0.0, max_value=2.0,
                    node=LEARNED_CONTINUITY_WHO,
                ),
            ]
            active_kinds = continuity_resolution.preflight_active_weight_kinds(
                "H3C_LearnedContinuity",
                {
                    "enable_vae_calibrator": enable_vae_calibrator,
                    "calibrator_blend": calibrator_blend,
                    "enable_seam_lora": enable_seam_lora,
                    "seam_lora_strength": seam_lora_strength,
                    "seam_scoped": seam_scoped,
                },
            )
            if calibrator_weights is not None:
                if not isinstance(calibrator_weights, str):
                    checks.append(f"{LEARNED_CONTINUITY_WHO}: calibrator_weights must be a string.")
                elif "vae_calibrator" in active_kinds and calibrator_weights.strip():
                    checks.append(
                        validation.validate_callable(
                            _resolve_weight_file,
                            calibrator_weights,
                            VAE_CALIBRATOR_FILENAME,
                            expected_kind="vae_calibrator",
                        )
                    )
            if lora_weights is not None:
                if not isinstance(lora_weights, str):
                    checks.append(f"{LEARNED_CONTINUITY_WHO}: lora_weights must be a string.")
                elif "seam_lora" in active_kinds and lora_weights.strip():
                    checks.append(
                        validation.validate_callable(
                            _resolve_weight_file,
                            lora_weights,
                            SEAM_LORA_FILENAME,
                            expected_kind="dit_lora",
                        )
                    )
            return validation.first_error(*checks)

        @classmethod
        def fingerprint_inputs(
            cls,
            enable_vae_calibrator=True,
            calibrator_weights=VAE_CALIBRATOR_FILENAME,
            calibrator_blend=1.0,
            enable_seam_lora=True,
            lora_weights=SEAM_LORA_FILENAME,
            seam_lora_strength=0.65,
            seam_scoped=True,
            **kwargs,
        ):
            from . import continuity_resolution
            return continuity_resolution.node_weights_fingerprint(
                "H3C_LearnedContinuity",
                {
                    "enable_vae_calibrator": enable_vae_calibrator,
                    "calibrator_weights": calibrator_weights,
                    "calibrator_blend": calibrator_blend,
                    "enable_seam_lora": enable_seam_lora,
                    "lora_weights": lora_weights,
                    "seam_lora_strength": seam_lora_strength,
                    "seam_scoped": seam_scoped,
                },
            )

        @classmethod
        def execute(
            cls,
            model: Any,
            vae: Any = None,
            segment: Any = None,
            enable_vae_calibrator: bool = True,
            calibrator_weights: str = VAE_CALIBRATOR_FILENAME,
            calibrator_blend: float = 1.0,
            enable_seam_lora: bool = True,
            lora_weights: str = SEAM_LORA_FILENAME,
            seam_lora_strength: float = 0.65,
            seam_scoped: bool = True,
        ):
            cal_blend = float(calibrator_blend)
            if not math.isfinite(cal_blend) or not (0.0 <= cal_blend <= 1.0):
                raise ValueError(f"{LEARNED_CONTINUITY_WHO}: calibrator_blend must be in [0.0, 1.0], got {calibrator_blend!r}.")
            lora_str = float(seam_lora_strength)
            if not math.isfinite(lora_str) or not (0.0 <= lora_str <= 2.0):
                raise ValueError(f"{LEARNED_CONTINUITY_WHO}: seam_lora_strength must be in [0.0, 2.0], got {seam_lora_strength!r}.")

            if vae is None:
                out_vae = None
                vae_msg = "vae=unconnected"
            elif enable_vae_calibrator and cal_blend > 0.0:
                cal_path, cal_name = _resolve_weight_file(
                    calibrator_weights, VAE_CALIBRATOR_FILENAME, expected_kind="vae_calibrator"
                )
                out_vae = wrap_vae_with_calibrator(vae, strength=cal_blend, path=cal_path)
                vae_msg = f"vae=CalibratedVAEWrapper({cal_name}, blend={cal_blend:.2f})"
            else:
                out_vae = vae
                vae_msg = "vae=passthrough"

            if enable_seam_lora and lora_str > 0.0:
                lora_path, lora_name = _resolve_weight_file(
                    lora_weights, SEAM_LORA_FILENAME, expected_kind="dit_lora"
                )
                out_model = apply_seam_continuity_lora(
                    model,
                    strength=lora_str,
                    path=lora_path,
                    seam_scoped=bool(seam_scoped),
                )
                scope_str = "seam_scoped" if seam_scoped else "global_lora"
                stats = _get_seam_lora_stats(out_model)
                if stats is not None:
                    model_msg = (
                        f"model=patched({lora_name}, strength={lora_str:.2f}, mode={scope_str}, "
                        f"matched={stats['matched']}, skipped={stats['skipped']})"
                    )
                else:
                    model_msg = f"model=patched({lora_name}, strength={lora_str:.2f}, mode={scope_str})"
            else:
                out_model = model.clone() if hasattr(model, "clone") else model
                model_msg = "model=passthrough"

            seg_msg = ""
            if segment is not None:
                ctx_f = int(getattr(segment, "context_frames", 0) or 0)
                continues = getattr(segment, "carried_video", None) is not None
                seg_msg = f" [segment={'continuation' if continues else 'fresh'}, context_frames={ctx_f}]"

            info = f"{LEARNED_CONTINUITY_WHO}: {vae_msg}; {model_msg}.{seg_msg}"
            return _comfy_io.NodeOutput(out_model, out_vae, info)

    class H3C_SeamLatentPolish(_comfy_io.ComfyNode):
        """Post-sampler latent continuity polisher combining Colab seam transition adapter, phase/RTS deflicker, and 40 Hz audio stabilizer."""

        @classmethod
        def define_schema(cls):
            adapter_opts = list_bundled_safetensors(SEAM_ADAPTER_FILENAME, kind="seam_adapter")
            return _comfy_io.Schema(
                node_id="H3C_SeamLatentPolish",
                display_name=SEAM_POLISH_WHO,
                category=CATEGORY,
                description=(
                    "Post-sampler H3 nested (video, audio) latent polisher. Smooths post-guide continuation "
                    "seams via the Colab-trained H3SeamTransitionAdapter, removes 5-token Phase-0 breathing "
                    "and exposure drift via zero-phase RTS photometric deflickering, and stabilizes 40 Hz "
                    "BigVGAN audio latent background/HF drift while keeping all frozen carried tokens and "
                    "audio ticks bit-exact (carryErr == 0.0)."
                ),
                inputs=[
                    _comfy_io.Latent.Input(
                        "latent",
                        tooltip="Sampler output H3 nested (video, audio) latent. Non-nested latents pass through untouched.",
                    ),
                    _SegmentType.Input(
                        "segment",
                        optional=True,
                        tooltip="Optional H3 Timeline / Continue / Continuity Protection segment supplying context_frames, ending pins, and scene-root audio.",
                    ),
                    _comfy_io.Boolean.Input(
                        "enable_seam_adapter",
                        default=True,
                        tooltip="Smooth post-carry transition tokens [ctx_tok : ctx_tok + 6] via H3SeamTransitionAdapter with carryErr == 0.0.",
                    ),
                    _comfy_io.Combo.Input(
                        "adapter_weights",
                        options=adapter_opts,
                        default=SEAM_ADAPTER_FILENAME,
                        tooltip="Bundled Colab-trained seam transition adapter .safetensors in h3_continuity/weights/.",
                    ),
                    _comfy_io.Float.Input(
                        "seam_adapter_strength",
                        default=0.60,
                        min=0.0,
                        max=1.0,
                        step=0.05,
                        tooltip="Strength of learned post-seam transition smoothing (default 0.60).",
                    ),
                    _comfy_io.Boolean.Input(
                        "enable_phase_deflicker",
                        default=True,
                        tooltip="Apply 5-token Phase-0 notch & zero-phase RTS photometric deflicker preserving frozen :ctx_tok bit-exactly.",
                    ),
                    _comfy_io.Float.Input(
                        "deflicker_strength",
                        default=0.35,
                        min=0.0,
                        max=1.0,
                        step=0.05,
                        tooltip="Strength of 3D linear-RGB subspace phase/RTS deflickering (default 0.35).",
                    ),
                    _comfy_io.Boolean.Input(
                        "enable_audio_stabilizer",
                        default=True,
                        tooltip="Apply 40 Hz BigVGAN audio latent drift & HF hiss stabilizer preserving carried audio ticks bit-exactly.",
                    ),
                    _comfy_io.Float.Input(
                        "audio_stabilizer_strength",
                        default=0.50,
                        min=0.0,
                        max=1.0,
                        step=0.05,
                        tooltip="Strength of 40 Hz BigVGAN audio latent drift stabilization (default 0.50).",
                    ),
                ],
                outputs=[
                    _comfy_io.Latent.Output(display_name="latent"),
                    _comfy_io.String.Output(display_name="info"),
                ],
            )

        @classmethod
        def validate_inputs(
            cls,
            enable_seam_adapter=None,
            adapter_weights=None,
            seam_adapter_strength=None,
            enable_phase_deflicker=None,
            deflicker_strength=None,
            enable_audio_stabilizer=None,
            audio_stabilizer_strength=None,
            **kwargs,
        ):
            from . import continuity_resolution, validation
            checks = [
                validation.validate_bool(
                    enable_seam_adapter, label="enable_seam_adapter",
                    node=SEAM_POLISH_WHO,
                ),
                validation.validate_bool(
                    enable_phase_deflicker, label="enable_phase_deflicker",
                    node=SEAM_POLISH_WHO,
                ),
                validation.validate_bool(
                    enable_audio_stabilizer, label="enable_audio_stabilizer",
                    node=SEAM_POLISH_WHO,
                ),
                validation.validate_float_range(
                    seam_adapter_strength, label="seam_adapter_strength", min_value=0.0, max_value=1.0,
                    node=SEAM_POLISH_WHO,
                ),
                validation.validate_float_range(
                    deflicker_strength, label="deflicker_strength", min_value=0.0, max_value=1.0,
                    node=SEAM_POLISH_WHO,
                ),
                validation.validate_float_range(
                    audio_stabilizer_strength, label="audio_stabilizer_strength", min_value=0.0, max_value=1.0,
                    node=SEAM_POLISH_WHO,
                ),
            ]
            active_kinds = continuity_resolution.preflight_active_weight_kinds(
                "H3C_SeamLatentPolish",
                {
                    "enable_seam_adapter": enable_seam_adapter,
                    "seam_adapter_strength": seam_adapter_strength,
                },
            )
            if adapter_weights is not None:
                if not isinstance(adapter_weights, str):
                    checks.append(f"{SEAM_POLISH_WHO}: adapter_weights must be a string.")
                elif "seam_adapter" in active_kinds and adapter_weights.strip():
                    checks.append(
                        validation.validate_callable(
                            _resolve_weight_file,
                            adapter_weights,
                            SEAM_ADAPTER_FILENAME,
                            expected_kind="seam_adapter",
                        )
                    )
            return validation.first_error(*checks)

        @classmethod
        def fingerprint_inputs(
            cls,
            enable_seam_adapter=True,
            adapter_weights=SEAM_ADAPTER_FILENAME,
            seam_adapter_strength=0.60,
            **kwargs,
        ):
            from . import continuity_resolution
            return continuity_resolution.node_weights_fingerprint(
                "H3C_SeamLatentPolish",
                {
                    "enable_seam_adapter": enable_seam_adapter,
                    "adapter_weights": adapter_weights,
                    "seam_adapter_strength": seam_adapter_strength,
                },
            )

        @classmethod
        def execute(
            cls,
            latent: Any,
            segment: Any = None,
            enable_seam_adapter: bool = True,
            adapter_weights: str = SEAM_ADAPTER_FILENAME,
            seam_adapter_strength: float = 0.60,
            enable_phase_deflicker: bool = True,
            deflicker_strength: float = 0.35,
            enable_audio_stabilizer: bool = True,
            audio_stabilizer_strength: float = 0.50,
        ):
            sa_str = float(seam_adapter_strength)
            df_str = float(deflicker_strength)
            au_str = float(audio_stabilizer_strength)
            for label, val in (
                ("seam_adapter_strength", sa_str),
                ("deflicker_strength", df_str),
                ("audio_stabilizer_strength", au_str),
            ):
                if not math.isfinite(val) or not (0.0 <= val <= 1.0):
                    raise ValueError(f"{SEAM_POLISH_WHO}: {label} must be in [0.0, 1.0], got {val!r}.")

            if not isinstance(latent, dict) or "samples" not in latent:
                return _comfy_io.NodeOutput(
                    latent,
                    f"{SEAM_POLISH_WHO}: passed non-nested latent through untouched (missing samples dict).",
                )
            samples = latent["samples"]
            tensors = getattr(samples, "tensors", None)
            if not getattr(samples, "is_nested", False) or not isinstance(tensors, (list, tuple)) or len(tensors) != 2:
                return _comfy_io.NodeOutput(
                    latent,
                    f"{SEAM_POLISH_WHO}: passed non-nested latent through untouched.",
                )
            video, audio = tensors[0], tensors[1]
            if (
                not torch.is_tensor(video)
                or not torch.is_tensor(audio)
                or not video.is_floating_point()
                or not audio.is_floating_point()
                or video.ndim != 5
                or int(video.shape[1]) != LATENT_CHANNELS
                or audio.ndim not in (3, 4)
            ):
                return _comfy_io.NodeOutput(
                    latent,
                    f"{SEAM_POLISH_WHO}: passed incompatible latent geometry through untouched.",
                )

            tl_rec = (getattr(segment, "timeline", None) or {}) if segment is not None else {}
            if "flatten" in tl_rec:
                return _comfy_io.NodeOutput(
                    latent,
                    f"{SEAM_POLISH_WHO}: passed through untouched (GPU flatten).",
                )
            is_audio_only = bool(tl_rec.get("audio_only") or tl_rec.get("patch_kind") == "audio_patch")

            from . import timing

            t_tok = int(video.shape[2])
            total_ticks = int(audio.shape[-1])
            masks = latent.get("noise_mask")
            vm = None
            am = None
            if getattr(masks, "is_nested", False) and isinstance(getattr(masks, "tensors", None), (list, tuple)):
                if len(masks.tensors) >= 1 and torch.is_tensor(masks.tensors[0]):
                    vm = masks.tensors[0]
                if len(masks.tensors) >= 2 and torch.is_tensor(masks.tensors[1]):
                    am = masks.tensors[1]
            elif torch.is_tensor(masks):
                vm = masks

            # 1. Resolve frozen video prefix (ctx_tok) & suffix (end_tok)
            ctx_tok = 0
            if segment is not None:
                carried_vid = getattr(segment, "carried_video", None)
                seg_ctx_frames = int(getattr(segment, "context_frames", 0) or 0)
                if torch.is_tensor(carried_vid) and carried_vid.ndim == 5:
                    if "patch" in tl_rec:
                        ctx_tok = int(carried_vid.shape[2])
                    else:
                        ctx_tok = timing.tokens_for_frames(seg_ctx_frames) if seg_ctx_frames > 0 else int(carried_vid.shape[2])
                elif seg_ctx_frames > 0:
                    ctx_tok = timing.tokens_for_frames(seg_ctx_frames)
            if ctx_tok <= 0 and vm is not None:
                ctx_tok = _extract_leading_frozen_tokens(vm, t_tok)
            ctx_tok = max(0, min(t_tok, int(ctx_tok)))

            end_tok = 0
            if segment is not None and torch.is_tensor(getattr(segment, "ending_video", None)):
                end_tok = int(segment.ending_video.shape[2])
            elif vm is not None:
                end_tok = _extract_trailing_frozen_tokens(vm, t_tok)
            end_tok = max(0, min(t_tok - ctx_tok, int(end_tok)))

            # 2. Resolve frozen audio prefix (audio_pin_start, audio_pin_ticks -> ctx_ticks) & suffix (end_ticks)
            audio_pin_start = 0
            audio_pin_ticks = 0
            am_lead, am_trail = _extract_audio_frozen_edges(am, total_ticks)
            if segment is not None:
                c_aud = getattr(segment, "carried_audio", None)
                c_ticks = int(getattr(segment, "carried_ticks", 0) or (c_aud.shape[-1] if torch.is_tensor(c_aud) else 0))
                c_start = int(getattr(segment, "carried_audio_start", 0) or 0)
                if c_ticks > 0:
                    audio_pin_start = max(0, min(total_ticks, c_start))
                    audio_pin_ticks = max(0, min(total_ticks - audio_pin_start, c_ticks))
                elif am_lead > 0:
                    audio_pin_ticks = am_lead
            elif am_lead > 0:
                audio_pin_ticks = am_lead
            elif ctx_tok > 0:
                audio_pin_ticks = min(total_ticks, timing.ticks_for_frames(timing.frames_for_tokens(ctx_tok)))
            ctx_ticks = max(0, min(total_ticks, audio_pin_start + audio_pin_ticks))

            end_ticks = 0
            if (
                segment is not None
                and torch.is_tensor(getattr(segment, "ending_audio", None))
                and torch.is_tensor(getattr(segment, "ending_video", None))
            ):
                seg_frames = int(getattr(segment, "frames", 0) or timing.frames_for_tokens(t_tok))
                tail_start = timing.audio_tail_start(
                    seg_frames,
                    total_ticks,
                    timing.frames_for_tokens(int(segment.ending_video.shape[2])),
                )
                end_ticks = max(0, total_ticks - tail_start)
            elif am_trail > 0:
                end_ticks = am_trail
            elif end_tok > 0:
                end_ticks = min(
                    max(0, total_ticks - ctx_ticks),
                    timing.ticks_for_frames(timing.frames_for_tokens(end_tok)),
                )
            end_ticks = max(0, min(total_ticks - ctx_ticks, int(end_ticks)))

            from . import latents, soft_prefix_subspace

            def _measure_carry_err(vid_t: torch.Tensor, aud_t: torch.Tensor, ref_vid: torch.Tensor, ref_aud: torch.Tensor) -> float:
                if segment is not None:
                    c_vid = getattr(segment, "carried_video", None)
                    c_aud = getattr(segment, "carried_audio", None)
                    c_a_start = int(getattr(segment, "carried_audio_start", 0) or 0)
                    e_vid = getattr(segment, "ending_video", None)
                    e_aud = getattr(segment, "ending_audio", None)
                    err = 0.0
                    if (
                        torch.is_tensor(c_vid)
                        and c_vid.ndim == 5
                        and int(c_vid.shape[2]) <= int(vid_t.shape[2])
                        and tuple(c_vid.shape[3:]) == tuple(vid_t.shape[3:])
                    ):
                        aud_for_diff = (
                            c_aud
                            if (
                                torch.is_tensor(c_aud)
                                and c_a_start >= 0
                                and c_a_start + int(c_aud.shape[-1]) <= int(aud_t.shape[-1])
                            )
                            else None
                        )
                        err = max(
                            err,
                            float(latents.carried_difference(vid_t, aud_t, c_vid, aud_for_diff, audio_start=c_a_start)),
                        )
                    if (
                        torch.is_tensor(e_vid)
                        and e_vid.ndim == 5
                        and int(e_vid.shape[2]) <= int(vid_t.shape[2])
                        and tuple(e_vid.shape[3:]) == tuple(vid_t.shape[3:])
                    ):
                        err = max(
                            err,
                            float(latents.carried_difference(vid_t, aud_t, e_vid, e_aud, at_end=True)),
                        )
                    return err

                carried_ref = latent.get(soft_prefix_subspace.SOFT_PREFIX_CARRIED_KEY)
                if (
                    torch.is_tensor(carried_ref)
                    and carried_ref.ndim == 5
                    and int(carried_ref.shape[2]) <= int(vid_t.shape[2])
                    and tuple(carried_ref.shape[3:]) == tuple(vid_t.shape[3:])
                ):
                    return float(latents.carried_difference(vid_t, aud_t, carried_ref, None))

                err = 0.0
                if ctx_tok > 0:
                    err = max(err, float((vid_t[:, :, :ctx_tok] - ref_vid[:, :, :ctx_tok]).abs().max().item()))
                if end_tok > 0:
                    err = max(err, float((vid_t[:, :, t_tok - end_tok :] - ref_vid[:, :, t_tok - end_tok :]).abs().max().item()))
                if audio_pin_ticks > 0:
                    err = max(
                        err,
                        float(
                            (
                                aud_t[..., audio_pin_start : audio_pin_start + audio_pin_ticks]
                                - ref_aud[..., audio_pin_start : audio_pin_start + audio_pin_ticks]
                            )
                            .abs()
                            .max()
                            .item()
                        ),
                    )
                elif ctx_ticks > 0:
                    err = max(err, float((aud_t[..., :ctx_ticks] - ref_aud[..., :ctx_ticks]).abs().max().item()))
                if end_ticks > 0:
                    err = max(
                        err,
                        float((aud_t[..., total_ticks - end_ticks :] - ref_aud[..., total_ticks - end_ticks :]).abs().max().item()),
                    )
                return err

            pre_restore_drift = _measure_carry_err(video, audio, video, audio)
            restored_prefix = False
            if segment is not None and getattr(segment, "soft_prefix", None) is not None:
                restored_samples = soft_prefix_subspace.restore_exact_carried_prefix(
                    samples,
                    getattr(segment, "carried_video", None),
                    getattr(segment, "carried_audio", None),
                    audio_start=int(getattr(segment, "carried_audio_start", 0) or 0),
                    ending_video=getattr(segment, "ending_video", None),
                    ending_audio=getattr(segment, "ending_audio", None),
                )
                video, audio = restored_samples.tensors[0], restored_samples.tensors[1]
                restored_prefix = True

            video_out = video.clone()
            audio_out = audio.clone()
            notes: list[str] = []

            # Prepare spatial pixel-lock mask (e.g. visual_boxes lock_to_boxes=True where vm == 0 marks frozen pixels)
            vm_lock = None
            if (
                torch.is_tensor(vm)
                and vm.ndim == 5
                and tuple(vm.shape[2:]) == tuple(video.shape[2:])
                and vm.shape[0] in (1, video.shape[0])
                and vm.shape[1] in (1, video.shape[1])
            ):
                vm_dev = vm.to(device=video.device)
                if vm_dev.shape != video.shape:
                    vm_dev = vm_dev.expand_as(video)
                vm_lock = vm_dev == 0

            # Stage A: Colab-trained H3SeamTransitionAdapter on [ctx_tok : ctx_tok + 6]
            free_video_tokens = t_tok - ctx_tok - end_tok
            if not is_audio_only and enable_seam_adapter and sa_str > 0.0:
                if ctx_tok >= 2 and free_video_tokens > 0:
                    ad_path, ad_name = _resolve_weight_file(
                        adapter_weights, SEAM_ADAPTER_FILENAME, expected_kind="seam_adapter"
                    )
                    video_out = smooth_continuation_seam(
                        video_out,
                        ctx_tok,
                        ending_tokens=end_tok,
                        strength=sa_str,
                        path=ad_path,
                    )
                    video_out[:, :, :ctx_tok] = video[:, :, :ctx_tok]
                    if end_tok > 0:
                        video_out[:, :, t_tok - end_tok :] = video[:, :, t_tok - end_tok :]
                    if vm_lock is not None:
                        video_out = torch.where(vm_lock, video, video_out)
                    notes.append(f"seam_adapter({ad_name}, strength={sa_str:.2f}, ctx_tok={ctx_tok})")
                else:
                    notes.append(f"seam_adapter(skipped: ctx_tok={ctx_tok})")

            # Stage B: 5-token Phase-0 pulse notch & zero-phase RTS photometric deflicker (#224)
            if not is_audio_only and enable_phase_deflicker and df_str > 0.0 and free_video_tokens > 0:
                from . import latent_deflicker

                video_out = latent_deflicker.deflicker_h3_latent(
                    video_out,
                    strength=df_str,
                    freeze_start=ctx_tok,
                    freeze_end=end_tok,
                    phase0_baseline="auto",
                )
                if ctx_tok > 0:
                    video_out[:, :, :ctx_tok] = video[:, :, :ctx_tok]
                if end_tok > 0:
                    video_out[:, :, t_tok - end_tok :] = video[:, :, t_tok - end_tok :]
                if vm_lock is not None:
                    video_out = torch.where(vm_lock, video, video_out)
                notes.append(f"phase_deflicker(strength={df_str:.2f}, frozen_prefix={ctx_tok})")

            # Final spatial lock restoration guard (strict max_abs_diff == 0.0 on all vm == 0 pixels before receipt update)
            if vm_lock is not None:
                video_out = torch.where(vm_lock, video, video_out)

            # Stage C: 40 Hz BigVGAN audio latent multi-hop drift & HF hiss stabilizer (#227)
            free_audio_ticks = total_ticks - ctx_ticks - end_ticks
            if enable_audio_stabilizer and au_str > 0.0 and free_audio_ticks > 0:
                from . import audio_continuity

                root_audio, root_label = _resolve_root_audio_for_polish(segment, audio, ctx_ticks)
                if root_audio is not None:
                    audio_out = audio_continuity.stabilize_audio_latent_continuity(
                        audio_out,
                        root_audio,
                        ctx_ticks=ctx_ticks,
                        end_ticks=end_ticks,
                        strength=au_str,
                    )
                    if audio_pin_ticks > 0:
                        audio_out[..., audio_pin_start : audio_pin_start + audio_pin_ticks] = audio[
                            ..., audio_pin_start : audio_pin_start + audio_pin_ticks
                        ]
                    elif ctx_ticks > 0:
                        audio_out[..., :ctx_ticks] = audio[..., :ctx_ticks]
                    if end_ticks > 0:
                        audio_out[..., total_ticks - end_ticks :] = audio[..., total_ticks - end_ticks :]
                    notes.append(f"audio_stabilizer(strength={au_str:.2f}, anchor={root_label}, ctx_ticks={ctx_ticks})")
                else:
                    notes.append("audio_stabilizer(clean_root_passthrough)")

            out_samples = type(samples)((video_out, audio_out))
            out_latent = dict(latent, samples=out_samples)

            # Maintain H3C_ContinuityProtection receipt chain when polishing a verified protected sampler output
            receipt = latent.get("_h3c_protection_receipt")
            if receipt is not None and getattr(receipt, "complete", False) and hasattr(receipt, "accepted"):
                try:
                    from .disk_cache import content_digest

                    if content_digest(samples) in receipt.accepted:
                        receipt.accepted.add(content_digest(out_samples))
                except Exception:
                    pass

            carry_err = _measure_carry_err(video_out, audio_out, video, audio)
            carry_err_str = "0.0" if carry_err == 0.0 else f"{carry_err:.3g}"
            drift_detail = (
                f"carryErr={carry_err_str}, preRestoreDrift={pre_restore_drift:.3g}"
                if (restored_prefix and pre_restore_drift > 0.0)
                else f"carryErr={carry_err_str}"
            )
            summary = "; ".join(notes) if notes else "no active polish stages"
            info = f"{SEAM_POLISH_WHO}: {summary} ({drift_detail})."
            return _comfy_io.NodeOutput(out_latent, info)


install_comfy_unload_hook()
