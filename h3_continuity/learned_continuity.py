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

import copy
import hashlib
import json
import math
import os
import threading
import weakref
from pathlib import Path
from typing import Any

import torch
import torch.nn as nn
import torch.nn.functional as F
from safetensors.torch import load_file, save_file

from . import continuity_resolution

WEIGHTS_DIR = Path(__file__).resolve().parent / "weights"
MANIFEST_FILENAME = "manifest.json"
VAE_CALIBRATOR_FILENAME = "h3_vae_roundtrip_calibrator_v1.safetensors"
SEAM_LORA_FILENAME = "h3_seam_continuity_lora_v1.safetensors"
SEAM_ADAPTER_FILENAME = "h3_seam_transition_adapter_v1.safetensors"


def load_weights_manifest(path: str | Path | None = None) -> dict[str, Any]:
    """Load the versioned weight manifest from ``h3_continuity/weights/manifest.json``."""
    src = Path(path) if path is not None else (WEIGHTS_DIR / MANIFEST_FILENAME)
    if not src.is_file():
        raise FileNotFoundError(f"H3 weights manifest not found at {src}")
    return json.loads(src.read_text(encoding="utf-8"))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_manifest_weight_entry(
    kind: str,
    fallback_filename: str,
) -> tuple[Path, dict[str, Any] | None]:
    """Resolve the default bundled weight file path and manifest entry for ``kind``."""
    manifest = load_weights_manifest()
    artifacts = manifest.get("artifacts") if isinstance(manifest, dict) else None
    if isinstance(artifacts, dict):
        matches = [
            (fname, entry)
            for fname, entry in artifacts.items()
            if isinstance(entry, dict) and entry.get("kind") == kind and entry.get("storage") == "bundled"
        ]
        if matches:
            for fname, entry in matches:
                if fname == fallback_filename:
                    return WEIGHTS_DIR / str(entry.get("filename") or fname), entry
            fname, entry = matches[0]
            return WEIGHTS_DIR / str(entry.get("filename") or fname), entry
    return WEIGHTS_DIR / fallback_filename, None


def _verify_weight_sha256(src: Path, entry: dict[str, Any] | None = None) -> None:
    """Verify ``src`` matches the SHA-256 digest recorded in ``manifest.json``."""
    meta = entry
    if meta is None:
        manifest = load_weights_manifest()
        artifacts = manifest.get("artifacts") if isinstance(manifest, dict) else None
        if isinstance(artifacts, dict):
            candidate = artifacts.get(src.name)
            if isinstance(candidate, dict):
                meta = candidate
    expected_sha = meta.get("sha256") if isinstance(meta, dict) else None
    if not isinstance(expected_sha, str) or not expected_sha.strip():
        raise ValueError(f"No SHA-256 digest recorded in weights manifest for {src.name!r}")
    actual_sha = _sha256_file(src)
    if actual_sha.lower() != expected_sha.strip().lower():
        raise ValueError(
            f"SHA-256 mismatch for {src.name!r}: expected {expected_sha}, got {actual_sha}"
        )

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
    with _REPLICA_LOCK:
        per_dev = _DEVICE_REPLICAS.get(mod)
        if per_dev is None:
            per_dev = {}
            _DEVICE_REPLICAS[mod] = per_dev
        replica = per_dev.get(dev_key)
        if replica is None:
            replica = copy.deepcopy(mod).to(target_device)
            replica.eval()
            per_dev[dev_key] = replica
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
        parsed_pairs: dict[tuple[int, str], tuple[torch.Tensor, torch.Tensor, float]],
        *,
        seam_scoped: bool,
        seam_window_tokens: int,
    ) -> None:
        self._seam_scoped = bool(seam_scoped)
        self._seam_window_tokens = int(seam_window_tokens)
        self._lock = threading.Lock()
        self._dev_cache: dict[str, dict[tuple[int, str], tuple[torch.Tensor, torch.Tensor]]] = {}
        self._active_calls = 0

        blocks = getattr(dm, "blocks", None)
        targets: list[tuple[nn.Module, int, str, torch.Tensor, torch.Tensor, float]] = []
        if blocks is not None:
            num_blocks = len(blocks)
            for (b_idx, proj_name), (d_w, u_w, sc) in parsed_pairs.items():
                if 0 <= b_idx < num_blocks:
                    attn = getattr(blocks[b_idx], "attn", None)
                    proj_mod = getattr(attn, proj_name, None) if attn is not None else None
                    if proj_mod is not None:
                        targets.append((proj_mod, b_idx, proj_name, d_w, u_w, sc))
        self._targets: tuple[tuple[nn.Module, int, str, torch.Tensor, torch.Tensor, float], ...] = tuple(targets)

    def _get_device_weights(
        self,
        b_idx: int,
        proj_name: str,
        down_cpu: torch.Tensor,
        up_cpu: torch.Tensor,
        device: torch.device,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        dev_key = str(device)
        key = (b_idx, proj_name)
        with self._lock:
            per_dev = self._dev_cache.get(dev_key)
            if per_dev is None:
                per_dev = {}
                self._dev_cache[dev_key] = per_dev
            pair = per_dev.get(key)
            if pair is None:
                pair = (down_cpu.to(device=device), up_cpu.to(device=device))
                per_dev[key] = pair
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
            if denoise_mask is None or not torch.is_tensor(denoise_mask) or denoise_mask.ndim not in (3, 4, 5):
                return run_fn()
            mask_t = int(denoise_mask.shape[-3])
            if mask_t <= 0:
                return run_fn()
            c_tok = _extract_leading_frozen_tokens(denoise_mask, mask_t)
            # Clip 1 (unmasked t2va / all-1s -> c_tok == 0) or fully frozen clips have no continuation seam:
            # seam_scoped=True must be a strict no-op (0.0 weight) rather than applying full LoRA globally.
            if c_tok <= 0:
                return run_fn()

        step_weights: dict[tuple[int, str], torch.Tensor | None] = {}
        step_devices: set[str] = set()
        owner_tid = threading.get_ident()

        def _resolve_step_weights(seq_len: int, device: torch.device) -> torch.Tensor | None:
            wk = (seq_len, str(device))
            if wk in step_weights:
                return step_weights[wk]
            layout = transformer_options.get("minimax_h3_layout") if transformer_options is not None else None
            v_span = next(((a, z) for a, z, kind in getattr(layout, "segments", ()) if kind == "video"), None)
            sig = getattr(layout, "signature", None)
            if v_span is None or not sig or len(sig) < 4 or seq_len != getattr(layout, "seq_len", -1):
                step_weights[wk] = None
                return None
            va, vb = v_span
            t_tok = int(sig[1])
            if t_tok != mask_t:
                step_weights[wk] = None
                return None
            frame_rows = (vb - va) // max(1, t_tok)
            if frame_rows <= 0 or va + t_tok * frame_rows != vb:
                step_weights[wk] = None
                return None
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
            step_weights[wk] = w
            return w

        def _make_hook(b_idx: int, proj_name: str, down_cpu: torch.Tensor, up_cpu: torch.Tensor, sc: float):
            def _hook(_mod: nn.Module, inputs: tuple[torch.Tensor, ...], output: torch.Tensor) -> torch.Tensor:
                if (
                    threading.get_ident() != owner_tid
                    or not inputs
                    or not torch.is_tensor(inputs[0])
                    or not torch.is_tensor(output)
                ):
                    return output
                x_in = inputs[0]

                weights: torch.Tensor | None = None
                if self._seam_scoped:
                    weights = _resolve_step_weights(int(x_in.shape[0]), x_in.device)
                    if weights is None:
                        return output

                step_devices.add(str(x_in.device))
                d_w, u_w = self._get_device_weights(b_idx, proj_name, down_cpu, up_cpu, x_in.device)
                delta = ((x_in.float() @ d_w.T) @ u_w.T) * sc
                if weights is not None:
                    delta = delta * weights
                return output + delta.to(dtype=output.dtype)

            return _hook

        handles = []
        with self._lock:
            self._active_calls += 1
        try:
            for proj_mod, b_idx, proj_name, d_w, u_w, sc in self._targets:
                handles.append(proj_mod.register_forward_hook(_make_hook(b_idx, proj_name, d_w, u_w, sc)))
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
    ):
        self._vae = vae
        self._calibrator = calibrator if calibrator is not None else load_vae_roundtrip_calibrator()[1]
        self.strength = float(strength)
        self.abs_offset = int(abs_offset)

    def calibrate(
        self,
        latent: torch.Tensor,
        *,
        abs_offset: int | None = None,
        preserve_prefix_tokens: int = 0,
        preserve_suffix_tokens: int = 0,
    ) -> torch.Tensor:
        """Apply ``H3LatentRoundtripCalibrator`` once to an already-encoded latent."""
        if self.strength == 0.0:
            return latent
        squeeze_4d = latent.ndim == 4
        z5 = latent.unsqueeze(0) if squeeze_4d else latent
        cal = _module_for_device(self._calibrator, z5.device)
        off = self.abs_offset if abs_offset is None else int(abs_offset)
        with torch.no_grad():
            corrected = cal(
                z5,
                abs_offset=off,
                strength=self.strength,
                preserve_prefix_tokens=preserve_prefix_tokens,
                preserve_suffix_tokens=preserve_suffix_tokens,
            )
        return corrected.squeeze(0) if squeeze_4d else corrected

    def encode(self, pixels: torch.Tensor, *args: Any, **kwargs: Any) -> torch.Tensor:
        encoded = self._vae.encode(pixels, *args, **kwargs)
        return self.calibrate(encoded)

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

        # 1. Phase-matched reference token from the carried prefix for each post-seam token k in 0..win-1
        # Pure integer phase math avoids any per-token GPU->CPU .item() / torch.nonzero stream syncs.
        post_phases = token_phases(win, abs_offset + c_tok, device=zf.device)
        last_prefix_phase = (int(abs_offset) + c_tok - 1) % NUM_PHASES
        ref_indices = []
        for k in range(win):
            p_k = (int(abs_offset) + c_tok + k) % NUM_PHASES
            back = (last_prefix_phase - p_k) % NUM_PHASES
            cand_idx = c_tok - 1 - back
            ref_indices.append(cand_idx if cand_idx >= 0 else (c_tok - 1))
        ref_idx_t = torch.tensor(ref_indices, device=zf.device, dtype=torch.long)
        z_phase_ref = prefix[:, :, ref_idx_t]  # [B, 24, win, H, W]

        # 2. Phase-grid kinematic velocity across the end of the carried prefix (normalized per frame)
        dt_pre = max(1.0, _frame_center_time(abs_offset + c_tok - 1) - _frame_center_time(abs_offset + c_tok - 2))
        v_per_frame = (prefix[:, :, -1] - prefix[:, :, -2]) / dt_pre  # [B, 24, H, W]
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

        # Branch A: Per-phase mean/std alignment toward matching-phase prefix reference
        p_mean_w = torch.sigmoid(self.phase_mean_gain[post_phases]).T.view(1, c, win, 1, 1) * 0.5
        p_std_w = torch.sigmoid(self.phase_std_gain[post_phases]).T.view(1, c, win, 1, 1) * 0.5
        cur_m = post.mean(dim=(3, 4), keepdim=True)
        ref_m = z_phase_ref.mean(dim=(3, 4), keepdim=True)
        cur_s = (post - cur_m).std(dim=(3, 4), unbiased=False, keepdim=True).clamp_min(1e-5)
        ref_s = (z_phase_ref - ref_m).std(dim=(3, 4), unbiased=False, keepdim=True).clamp_min(1e-5)
        stat_aligned = (post - cur_m) * (1.0 + p_std_w * (ref_s / cur_s - 1.0)) + (cur_m + p_mean_w * (ref_m - cur_m))
        stat_res = stat_aligned - post

        # Branch B: Kinematic trajectory velocity blend on low-frequency component
        low_post, _ = _split_hf_3x3(post)
        low_kin, _ = _split_hf_3x3(z_kin_target)
        vel_w = 0.40 * torch.tanh(self.vel_blend[:win]).T.view(1, c, win, 1, 1)
        kin_res = vel_w * (low_kin - low_post)

        # Branch C: Low-rank 3D spatiotemporal residual network
        oh = phase_onehot_5d(b, win, h, w, abs_offset=abs_offset + c_tok, device=zf.device, dtype=torch.float32)
        seam_diff = post - prefix[:, :, -1:].expand_as(post)
        feat_in = torch.cat([post - z_phase_ref, low_kin - low_post, seam_diff, oh], dim=1)
        feat = F.silu(self.in_proj(feat_in))
        feat = self.st_dw(F.pad(feat, (1, 1, 1, 1, 1, 1), mode="replicate"))
        feat = F.silu(self.pw_mix(feat))
        net_res = self.out_proj(feat)

        cap = self.step_cap.abs().clamp(0.05, 0.80).view(1, c, 1, 1, 1)
        total_delta = env5 * cap * torch.tanh((stat_res + kin_res + net_res) / cap)

        # Strictly touch ONLY [c_tok : c_tok + win]; [:c_tok] and [gen_end:] stay bit-identical!
        out = video_latent.clone()
        out[:, :, c_tok : c_tok + win] = (post + alpha * total_delta).to(dtype=orig_dtype)
        return out


_CACHE_LOCK = threading.Lock()
_CACHED_CALIBRATOR_PAIR: tuple[PhasePhotometricProjector, H3LatentRoundtripCalibrator] | None = None
_CACHED_CALIBRATOR_KEY: tuple[str, int | None, int | None, int | None, int | None] | None = None
_CACHED_SEAM_ADAPTER: H3SeamTransitionAdapter | None = None
_CACHED_SEAM_ADAPTER_KEY: tuple[str, int | None, int | None, int | None, int | None] | None = None
_CACHED_SEAM_LORA: dict[str, torch.Tensor] | None = None
_CACHED_SEAM_LORA_KEY: tuple[str, int | None, int | None, int | None, int | None] | None = None


def _weight_cache_key(path: Path) -> tuple[str, int | None, int | None, int | None, int | None]:
    """Build a cache key from resolved path and stat metadata, falling back for virtual/mocked paths."""
    return continuity_resolution.file_stat_key(path)


def clear_weight_caches() -> None:
    """Clear all in-memory bundled weight caches in a thread-safe manner."""
    global _CACHED_CALIBRATOR_PAIR, _CACHED_CALIBRATOR_KEY
    global _CACHED_SEAM_ADAPTER, _CACHED_SEAM_ADAPTER_KEY
    global _CACHED_SEAM_LORA, _CACHED_SEAM_LORA_KEY
    with _CACHE_LOCK:
        _CACHED_CALIBRATOR_PAIR = None
        _CACHED_CALIBRATOR_KEY = None
        _CACHED_SEAM_ADAPTER = None
        _CACHED_SEAM_ADAPTER_KEY = None
        _CACHED_SEAM_LORA = None
        _CACHED_SEAM_LORA_KEY = None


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
    save_file(tensors, str(dst), metadata=save_meta)
    global _CACHED_CALIBRATOR_PAIR, _CACHED_CALIBRATOR_KEY
    dst_real = os.path.realpath(dst)
    with _CACHE_LOCK:
        if path is None or (_CACHED_CALIBRATOR_KEY is not None and _CACHED_CALIBRATOR_KEY[0] == dst_real):
            _CACHED_CALIBRATOR_PAIR = None
            _CACHED_CALIBRATOR_KEY = None
    return dst


def load_vae_roundtrip_calibrator(
    path: str | Path | None = None,
    *,
    use_cache: bool = True,
    verify_hash: bool = False,
) -> tuple[PhasePhotometricProjector, H3LatentRoundtripCalibrator]:
    """Load bundled ``(PhasePhotometricProjector, H3LatentRoundtripCalibrator)`` on CPU in eval mode."""
    global _CACHED_CALIBRATOR_PAIR, _CACHED_CALIBRATOR_KEY
    entry: dict[str, Any] | None = None
    if path is None:
        src, entry = _resolve_manifest_weight_entry("vae_calibrator", VAE_CALIBRATOR_FILENAME)
    else:
        src = Path(path)

    if not src.is_file():
        raise FileNotFoundError(f"Trained H3 VAE calibrator weights not found at {src}")
    if verify_hash:
        _verify_weight_sha256(src, entry)

    cache_key: tuple[str, int | None, int | None, int | None, int | None] | None = None
    if path is None and use_cache:
        cache_key = _weight_cache_key(src)
        with _CACHE_LOCK:
            if _CACHED_CALIBRATOR_PAIR is not None and _CACHED_CALIBRATOR_KEY == cache_key:
                return _CACHED_CALIBRATOR_PAIR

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

    if path is None and use_cache:
        with _CACHE_LOCK:
            _CACHED_CALIBRATOR_PAIR = (projector, calibrator)
            _CACHED_CALIBRATOR_KEY = cache_key
    return projector, calibrator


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
    if isinstance(vae, CalibratedVAEWrapper):
        if (
            path is None
            and vae.strength == req_strength
            and vae.abs_offset == req_offset
        ):
            return vae
        base_vae = unwrap_calibrated_vae(vae)
    else:
        base_vae = vae
    _, calibrator = load_vae_roundtrip_calibrator(path=path)
    return CalibratedVAEWrapper(base_vae, calibrator, strength=req_strength, abs_offset=req_offset)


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
    save_file(tensors, str(dst), metadata=metadata or {})
    global _CACHED_SEAM_ADAPTER, _CACHED_SEAM_ADAPTER_KEY
    dst_real = os.path.realpath(dst)
    with _CACHE_LOCK:
        if path is None or (_CACHED_SEAM_ADAPTER_KEY is not None and _CACHED_SEAM_ADAPTER_KEY[0] == dst_real):
            _CACHED_SEAM_ADAPTER = None
            _CACHED_SEAM_ADAPTER_KEY = None
    return dst


def load_seam_transition_adapter(
    path: str | Path | None = None,
    *,
    use_cache: bool = True,
    verify_hash: bool = False,
) -> H3SeamTransitionAdapter:
    """Load bundled ``H3SeamTransitionAdapter`` on CPU in eval mode."""
    global _CACHED_SEAM_ADAPTER, _CACHED_SEAM_ADAPTER_KEY
    entry: dict[str, Any] | None = None
    if path is None:
        src, entry = _resolve_manifest_weight_entry("seam_adapter", SEAM_ADAPTER_FILENAME)
    else:
        src = Path(path)

    if not src.is_file():
        raise FileNotFoundError(f"Trained H3 seam transition adapter weights not found at {src}")
    if verify_hash:
        _verify_weight_sha256(src, entry)

    cache_key: tuple[str, int | None, int | None, int | None, int | None] | None = None
    if path is None and use_cache:
        cache_key = _weight_cache_key(src)
        with _CACHE_LOCK:
            if _CACHED_SEAM_ADAPTER is not None and _CACHED_SEAM_ADAPTER_KEY == cache_key:
                return _CACHED_SEAM_ADAPTER

    sd = _strip_prefix(load_file(str(src), device="cpu"), "seam_adapter.")
    win = int(sd["vel_blend"].shape[0]) if "vel_blend" in sd else SEAM_WINDOW_TOKENS
    rank_ch = int(sd["in_proj.weight"].shape[0]) if "in_proj.weight" in sd else 32
    adapter = H3SeamTransitionAdapter(window_tokens=win, rank_channels=rank_ch)
    adapter.load_state_dict(sd, strict=True)
    adapter.eval()

    if path is None and use_cache:
        with _CACHE_LOCK:
            _CACHED_SEAM_ADAPTER = adapter
            _CACHED_SEAM_ADAPTER_KEY = cache_key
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
    verify_hash: bool = False,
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
    if verify_hash:
        _verify_weight_sha256(src, entry)

    cache_key: tuple[str, int | None, int | None, int | None, int | None] | None = None
    if path is None and use_cache:
        cache_key = _weight_cache_key(src)
        with _CACHE_LOCK:
            if _CACHED_SEAM_LORA is not None and _CACHED_SEAM_LORA_KEY == cache_key:
                return _CACHED_SEAM_LORA

    sd = load_file(str(src), device="cpu")
    if path is None and use_cache:
        with _CACHE_LOCK:
            _CACHED_SEAM_LORA = sd
            _CACHED_SEAM_LORA_KEY = cache_key
    return sd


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
        return model.clone() if hasattr(model, "clone") else model

    lora_sd = load_seam_continuity_lora_tensors(path=path)

    if not seam_scoped and hasattr(model, "clone") and hasattr(model, "add_patches"):
        import comfy.sd

        patched, _ = comfy.sd.load_lora_for_models(model, None, lora_sd, eff_strength, 0.0)
        return patched

    # Sidecar hook mode: works on ModelPatcher.clone() (via WrappersMP.DIFFUSION_MODEL) or direct MiniMaxH3Model
    parsed_pairs: dict[tuple[int, str], tuple[torch.Tensor, torch.Tensor, float]] = {}
    for key, tensor in lora_sd.items():
        if not key.endswith(".lora_down.weight"):
            continue
        base = key[: -len(".lora_down.weight")]
        up_key = f"{base}.lora_up.weight"
        alpha_key = f"{base}.alpha"
        if up_key not in lora_sd:
            continue
        parts = base.split(".")
        # diffusion_model.blocks.<idx>.attn.<proj>
        if len(parts) == 5 and parts[0] == "diffusion_model" and parts[1] == "blocks" and parts[3] == "attn":
            b_idx = int(parts[2])
            proj_name = parts[4]
            down_w = tensor.detach().to(device="cpu", dtype=torch.float32)
            up_w = lora_sd[up_key].detach().to(device="cpu", dtype=torch.float32)
            rank = int(down_w.shape[0])
            alpha_val = float(lora_sd[alpha_key].item()) if alpha_key in lora_sd else float(rank)
            scale = eff_strength * (alpha_val / max(1, rank))
            parsed_pairs[(b_idx, proj_name)] = (down_w, up_w, scale)

    if hasattr(model, "clone") and hasattr(model, "model_options"):
        import comfy.patcher_extension as pe

        cloned = model.clone()
        dm = cloned.model.diffusion_model
        runner = _SidecarLoRARunner(
            dm,
            parsed_pairs,
            seam_scoped=seam_scoped,
            seam_window_tokens=seam_window_tokens,
        )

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

        pe.add_wrapper_with_key(
            pe.WrappersMP.DIFFUSION_MODEL,
            "h3c_seam_continuity_lora_v1",
            _wrapper,
            cloned.model_options,
            is_model_options=True,
        )
        return cloned

    if isinstance(model, nn.Module):

        class _HookedDiffusionModule(nn.Module):
            def __init__(self, inner: nn.Module):
                super().__init__()
                self.inner = inner
                self._sidecar = _SidecarLoRARunner(
                    inner,
                    parsed_pairs,
                    seam_scoped=seam_scoped,
                    seam_window_tokens=seam_window_tokens,
                )

            def forward(self, x: Any, timestep: Any, context: Any, transformer_options: dict[str, Any] | None = None, **kwargs: Any) -> Any:
                t_opts = transformer_options if transformer_options is not None else {}
                dmask = kwargs.get("denoise_mask")
                return self._sidecar.run(
                    lambda: self.inner(x, timestep, context, transformer_options=t_opts, **kwargs),
                    dmask,
                    t_opts,
                )

        return _HookedDiffusionModule(model)

    raise TypeError(f"Unsupported model type for apply_seam_continuity_lora: {type(model)!r}")
