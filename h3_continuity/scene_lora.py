"""Test-time low-rank scene memory LoRA bank (TTT2Reel / TTT-Video adapted to MiniMax H3 Rectified Flow).

Compresses each scene's canonical visual identity (actors, wardrobe micro-textures, set geometry, and
lighting palette) from its clean rendered scene-root latent `x_root` into a tiny rank-r zero-initialized
LoRA sidecar `phi = {(A_l, B_l)}` (`B_l^(0) = 0`) on mid-deep H3 DiT blocks (`blocks[24..44]`).

Key properties:
- **Fast Online Rectified-Flow Test-Time Adaptation**: Runs `K = 4..8` AdamW steps with `torch.enable_grad()`
  strictly on FP32 sidecar `(A, B)` parameters while all base DiT weights keep `requires_grad_(False)` and
  remain bit-identical (compatible with frozen FP8, INT8, GGUF, BF16, FP16, and PDD-distilled base weights).
- **Multi-Scene Automatic Bank Switching (`Scene A -> Scene B -> Scene A`)**: Resolves the active scene root
  across continuations, same-scene cuts, and returns to earlier `schedule.place` / `selected`-memory locations
  across `new_scene=True` cuts, caching adapters as standard ComfyUI `.safetensors` LoRA files under
  `<seq_folder>/scene_anchors/scene_<root_id>_<stamp>_r<rank>.safetensors`.
- **O(1) VRAM & 0% Context-Token Growth**: Injects zero extra reference tokens into Qwen3-VL or DiT attention
  and scopes linear forward hooks strictly to the cloned `ModelPatcher`.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import math
import os
import re
import struct
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Sequence

import torch
import torch.nn as nn
import torch.nn.functional as F
from safetensors import SafetensorError, safe_open
from safetensors.torch import save_file

from . import story_bible, store, timeline, timing, weights_manifest

WHO = "H3 Scene Memory LoRA"
METHOD = "h3c-scene-memory-lora-v1"
ANCHORS_DIR = "scene_anchors"
DEFAULT_BLOCKS = "24-44"
DEFAULT_RANK = 4
MIN_RANK = 2
MAX_RANK = 16
DEFAULT_ALPHA = 4.0
DEFAULT_STRENGTH = 0.85
MAX_STRENGTH = 2.0
DEFAULT_STEPS = 6
MIN_STEPS = 1
MAX_STEPS = 16
DEFAULT_LR = 2e-3
DEFAULT_WEIGHT_DECAY = 1e-3
DEFAULT_SIGMA_MIN = 0.25
DEFAULT_SIGMA_MAX = 0.75
DEFAULT_NUM_STRATA = 2
DEFAULT_MAX_TOKENS = 5
DEFAULT_SPATIAL_CROP = 24
DEFAULT_TTT_MLP_CHUNK_TOKENS = 4096
MAX_ANCHOR_FILES_PER_ROOT = 4

TARGET_PRESETS: dict[str, tuple[str, ...]] = {
    "attn": ("attn.qkv_proj", "attn.out_proj"),
    "attn_mlp": ("attn.qkv_proj", "attn.out_proj", "mlp.fc1", "mlp.fc2"),
    "qkv_only": ("attn.qkv_proj",),
}

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")
_ANCHOR_FILENAME_RE = re.compile(
    r"^scene_(?P<root_id>[A-Za-z0-9_-]+)_(?P<stamp>[0-9a-f]{12})_r(?P<rank>\d+)\.safetensors$"
)
_MEM_CACHE: OrderedDict[tuple[str, int | None, int | None, int | None, int | None], "SceneLoRAAdapter"] = OrderedDict()
_MEM_CACHE_LOCK = threading.Lock()
_MEM_CACHE_MAX = 8
_TTT_AUTOGRAV_LOCK = threading.RLock()


class _RefCountedLock:
    """Reference-counted lock entry for automatic per-anchor lock cleanup."""

    __slots__ = ("lock", "refs")

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.refs = 0


_ANCHOR_LOCKS: dict[str, _RefCountedLock] = {}
_ANCHOR_LOCKS_GUARD = threading.Lock()
_ANCHOR_ROOT_LOCKS: dict[tuple[str, str], _RefCountedLock] = {}
_ANCHOR_ROOT_LOCKS_GUARD = threading.Lock()


def _normalize_anchor_lock_key(cache_path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(cache_path)))


def _normalize_anchor_root_lock_key(anchors_dir: str | os.PathLike, safe_id: str) -> tuple[str, str]:
    return (os.path.normcase(os.path.abspath(os.fspath(anchors_dir))), str(safe_id))


@contextlib.contextmanager
def _ref_counted_lock(registry: dict, guard: threading.Lock, key):
    with guard:
        entry = registry.get(key)
        if entry is None:
            entry = _RefCountedLock()
            registry[key] = entry
        entry.refs += 1
    try:
        with entry.lock:
            yield
    finally:
        with guard:
            entry.refs -= 1
            if entry.refs <= 0 and registry.get(key) is entry:
                registry.pop(key, None)


@contextlib.contextmanager
def _anchor_lock(cache_path: str | os.PathLike):
    """Acquire an exclusive per-anchor lock keyed by normalized `cache_path`, cleaning up when unreferenced."""
    with _ref_counted_lock(_ANCHOR_LOCKS, _ANCHOR_LOCKS_GUARD, _normalize_anchor_lock_key(cache_path)):
        yield


@contextlib.contextmanager
def _anchor_root_lock(anchors_dir: str | os.PathLike, safe_id: str):
    """Acquire a brief per-root cache I/O lock coordinating reads, saves, and pruning without serializing training."""
    key = _normalize_anchor_root_lock_key(anchors_dir, safe_id)
    with _ref_counted_lock(_ANCHOR_ROOT_LOCKS, _ANCHOR_ROOT_LOCKS_GUARD, key):
        yield


def parse_blocks(text: str | Sequence[int]) -> tuple[int, ...]:
    """Parse block numbers and inclusive ranges (e.g. `'24-44'` or `'24-30, 36-44'`) into a sorted tuple."""
    if isinstance(text, (list, tuple, set, frozenset)) and not isinstance(text, (str, bytes)):
        out = sorted({int(b) for b in text})
        if any(b < 0 for b in out):
            raise ValueError(f"{WHO}: block indices must be non-negative.")
        if not out:
            raise ValueError(f"{WHO}: specify at least one DiT block index.")
        return tuple(out)
    blocks: set[int] = set()
    for part in str(text or "").replace(";", ",").split(","):
        ends = [end.strip() for end in part.split("-")]
        if ends == [""]:
            continue
        if len(ends) > 2 or not all(end.isdigit() for end in ends):
            raise ValueError(
                f"{WHO}: cannot read DiT blocks '{part.strip()}'; "
                f"use numbers and ranges such as {DEFAULT_BLOCKS}."
            )
        lo, hi = min(map(int, ends)), max(map(int, ends))
        blocks.update(range(lo, hi + 1))
    if not blocks:
        raise ValueError(f"{WHO}: specify at least one DiT block index (for example '{DEFAULT_BLOCKS}').")
    return tuple(sorted(blocks))


def normalize_targets(targets: str | Sequence[str] = "attn") -> tuple[str, ...]:
    """Resolve a target preset name (`'attn'`, `'attn_mlp'`, `'qkv_only'`) or explicit module suffix sequence."""
    if isinstance(targets, str):
        key = targets.strip()
        if key in TARGET_PRESETS:
            return TARGET_PRESETS[key]
        parts = tuple(p.strip() for p in key.split(",") if p.strip())
        if not parts:
            raise ValueError(f"{WHO}: unsupported targets {targets!r}; expected one of {tuple(TARGET_PRESETS)}.")
        return parts
    parts = tuple(str(p).strip() for p in targets if str(p).strip())
    if not parts:
        raise ValueError(f"{WHO}: targets sequence must not be empty.")
    return parts


def _get_submodule(root: nn.Module, path: str) -> nn.Module | None:
    cur: object = root
    for part in path.split("."):
        if part.isdigit():
            try:
                cur = cur[int(part)]  # type: ignore[index]
            except (IndexError, KeyError, TypeError):
                return None
        else:
            cur = getattr(cur, part, None)
            if cur is None:
                return None
    return cur if isinstance(cur, nn.Module) else None


def _linear_dims(mod: nn.Module) -> tuple[int, int] | None:
    """Return `(in_features, out_features)` for standard or quantized (FP8/INT8/GGUF) linear layers."""
    in_f = getattr(mod, "in_features", None)
    out_f = getattr(mod, "out_features", None)
    if isinstance(in_f, int) and isinstance(out_f, int) and in_f > 0 and out_f > 0:
        return in_f, out_f
    weight = getattr(mod, "weight", None)
    shape = getattr(weight, "shape", None)
    if shape is not None and len(shape) == 2 and int(shape[0]) > 0 and int(shape[1]) > 0:
        return int(shape[1]), int(shape[0])
    return None


def resolve_target_modules(
    diffusion_model: nn.Module,
    blocks: str | Sequence[int] = DEFAULT_BLOCKS,
    targets: str | Sequence[str] = "attn",
) -> OrderedDict[str, tuple[nn.Module, int, int]]:
    """Locate target linear projections inside `diffusion_model.blocks` -> `{layer_key: (module, in_dim, out_dim)}`."""
    block_indices = parse_blocks(blocks)
    suffixes = normalize_targets(targets)
    dm_blocks = getattr(diffusion_model, "blocks", None)
    if dm_blocks is None or not hasattr(dm_blocks, "__len__"):
        raise ValueError(f"{WHO}: diffusion_model has no indexable 'blocks' module list.")
    num_layers = len(dm_blocks)
    valid_blocks = [b for b in block_indices if 0 <= b < num_layers]
    if not valid_blocks:
        raise ValueError(
            f"{WHO}: none of requested DiT blocks {list(block_indices)} exist in diffusion_model "
            f"(num_layers={num_layers})."
        )
    resolved: OrderedDict[str, tuple[nn.Module, int, int]] = OrderedDict()
    for b_idx in valid_blocks:
        blk = dm_blocks[b_idx]
        for suffix in suffixes:
            sub = _get_submodule(blk, suffix)
            if sub is None:
                continue
            dims = _linear_dims(sub)
            if dims is None:
                continue
            layer_key = f"blocks.{b_idx}.{suffix}"
            resolved[layer_key] = (sub, dims[0], dims[1])
    if not resolved:
        raise ValueError(
            f"{WHO}: no compatible linear layers matching {suffixes} found in blocks {valid_blocks}."
        )
    return resolved


@dataclass
class SceneLoRAAdapter:
    """In-memory low-rank scene adapter `{(A_l, B_l)}` exportable as a standard ComfyUI `.safetensors` LoRA."""

    layers: OrderedDict[str, tuple[torch.Tensor, torch.Tensor]]
    rank: int
    alpha: float = DEFAULT_ALPHA
    metadata: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.rank = int(self.rank)
        self.alpha = float(self.alpha)
        clean: OrderedDict[str, tuple[torch.Tensor, torch.Tensor]] = OrderedDict()
        for key, (a_mat, b_mat) in self.layers.items():
            norm_key = _normalize_layer_key(key)
            a_cpu = a_mat.detach().to(device="cpu", dtype=torch.float32).contiguous()
            b_cpu = b_mat.detach().to(device="cpu", dtype=torch.float32).contiguous()
            if a_cpu.ndim != 2 or b_cpu.ndim != 2 or a_cpu.shape[0] != self.rank or b_cpu.shape[1] != self.rank:
                raise ValueError(
                    f"{WHO}: invalid LoRA factor shapes for {norm_key}: "
                    f"down={tuple(a_cpu.shape)}, up={tuple(b_cpu.shape)}, expected rank={self.rank}."
                )
            clean[norm_key] = (a_cpu, b_cpu)
        self.layers = clean

    @property
    def scale(self) -> float:
        return self.alpha / max(1, self.rank)

    @property
    def num_parameters(self) -> int:
        return sum(int(a.numel() + b.numel()) for a, b in self.layers.values())

    def to_comfy_state_dict(self, *, prefix: str = "diffusion_model.") -> dict[str, torch.Tensor]:
        """Export standard ComfyUI LoRA state dict (`diffusion_model.blocks.<idx>.*.lora_{down,up}.weight` + `alpha`)."""
        sd: dict[str, torch.Tensor] = {}
        alpha_t = torch.tensor(float(self.alpha), dtype=torch.float32)
        for layer_key, (a_cpu, b_cpu) in self.layers.items():
            full_prefix = f"{prefix}{layer_key}" if prefix and not layer_key.startswith(prefix) else layer_key
            sd[f"{full_prefix}.lora_down.weight"] = a_cpu.clone()
            sd[f"{full_prefix}.lora_up.weight"] = b_cpu.clone()
            sd[f"{full_prefix}.alpha"] = alpha_t.clone()
        return sd

    @classmethod
    def from_comfy_state_dict(
        cls,
        state_dict: Mapping[str, torch.Tensor],
        *,
        metadata: dict | None = None,
        default_alpha: float | None = None,
    ) -> "SceneLoRAAdapter":
        """Parse a ComfyUI-compatible LoRA state dict (`lora_down`/`lora_up` or `lora_A`/`lora_B`) into an adapter."""
        downs: dict[str, torch.Tensor] = {}
        ups: dict[str, torch.Tensor] = {}
        alphas: dict[str, float] = {}
        down_suffixes = (".lora_down.weight", ".lora_A.weight", ".lora.down.weight", "_lora.down.weight", ".lora_A")
        up_suffixes = (".lora_up.weight", ".lora_B.weight", ".lora.up.weight", "_lora.up.weight", ".lora_B")

        for raw_key, tensor in state_dict.items():
            if not torch.is_tensor(tensor):
                continue
            if raw_key.endswith(".alpha"):
                base = _normalize_layer_key(raw_key[: -len(".alpha")])
                alphas[base] = float(tensor.detach().float().cpu().item())
                continue
            matched = False
            for sfx in down_suffixes:
                if raw_key.endswith(sfx):
                    downs[_normalize_layer_key(raw_key[: -len(sfx)])] = tensor
                    matched = True
                    break
            if matched:
                continue
            for sfx in up_suffixes:
                if raw_key.endswith(sfx):
                    ups[_normalize_layer_key(raw_key[: -len(sfx)])] = tensor
                    break

        shared_keys = sorted(set(downs.keys()) & set(ups.keys()))
        if not shared_keys:
            raise ValueError(f"{WHO}: state_dict contains no matching LoRA down/up weight pairs.")

        first_down = downs[shared_keys[0]]
        if first_down.ndim != 2 or first_down.shape[0] < 1:
            raise ValueError(f"{WHO}: invalid LoRA down tensor shape {tuple(first_down.shape)}.")
        rank = int(first_down.shape[0])
        meta = copy.deepcopy(metadata) if isinstance(metadata, dict) else {}
        if "alpha" in meta and meta["alpha"] is not None:
            alpha = float(meta["alpha"])
        elif alphas:
            alpha = float(next(iter(alphas.values())))
        elif default_alpha is not None:
            alpha = float(default_alpha)
        else:
            alpha = float(rank)

        layers: OrderedDict[str, tuple[torch.Tensor, torch.Tensor]] = OrderedDict()
        for key in shared_keys:
            d_t, u_t = downs[key], ups[key]
            if d_t.ndim != 2 or u_t.ndim != 2 or int(d_t.shape[0]) != rank or int(u_t.shape[1]) != rank:
                raise ValueError(
                    f"{WHO}: inconsistent rank in LoRA key {key!r}: down={tuple(d_t.shape)}, up={tuple(u_t.shape)}."
                )
            layers[key] = (d_t, u_t)
        return cls(layers=layers, rank=rank, alpha=alpha, metadata=meta)

    def save_safetensors(self, path: str | os.PathLike) -> str:
        """Atomically persist the adapter as a ComfyUI-compatible `.safetensors` file."""
        return save_scene_lora(self, path)

    @classmethod
    def load_safetensors(cls, path: str | os.PathLike) -> "SceneLoRAAdapter":
        """Load a saved `.safetensors` Scene LoRA from disk."""
        return load_scene_lora(path)


def _normalize_layer_key(raw_key: str) -> str:
    key = str(raw_key).strip()
    for prefix in ("diffusion_model.", "transformer.", "base_model.model.", "unet."):
        if key.startswith(prefix):
            key = key[len(prefix) :]
            break
    if key.endswith(".weight"):
        key = key[: -len(".weight")]
    return key


def _replace_with_retry(src: str, dst: str, retries: int = 6) -> None:
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == retries - 1:
                raise
            time.sleep(0.015 * (attempt + 1))


def save_scene_lora(adapter: SceneLoRAAdapter, path: str | os.PathLike) -> str:
    """Atomically save `adapter` as a standard ComfyUI-compatible `.safetensors` LoRA file."""
    dst = os.fspath(path)
    parent = os.path.dirname(os.path.abspath(dst))
    os.makedirs(parent, exist_ok=True)
    tensors = adapter.to_comfy_state_dict()
    meta_payload = {
        **adapter.metadata,
        "method": METHOD,
        "rank": int(adapter.rank),
        "alpha": float(adapter.alpha),
    }
    fd, tmp_path = tempfile.mkstemp(dir=parent, prefix=".scene_lora_", suffix=".tmp")
    os.close(fd)
    try:
        save_file(tensors, tmp_path, metadata={"h3c_scene_lora": json.dumps(meta_payload, sort_keys=True)})
        _replace_with_retry(tmp_path, dst)
        tmp_path = ""
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return dst


def load_scene_lora(path: str | os.PathLike) -> SceneLoRAAdapter:
    """Load a standard ComfyUI `.safetensors` LoRA file into a `SceneLoRAAdapter` (cloning tensors off mmap)."""
    src = os.fspath(path)
    if not os.path.isfile(src):
        raise FileNotFoundError(f"{WHO}: LoRA file not found: {src}")
    cache_key = weights_manifest.file_stat_key(src)
    with _MEM_CACHE_LOCK:
        cached = _MEM_CACHE.get(cache_key)
        if cached is not None:
            _MEM_CACHE.move_to_end(cache_key)
            return cached

    tensors: dict[str, torch.Tensor] = {}
    meta: dict = {}
    with safe_open(src, framework="pt", device="cpu") as reader:
        raw_meta = reader.metadata() or {}
        if "h3c_scene_lora" in raw_meta:
            try:
                parsed = json.loads(raw_meta["h3c_scene_lora"])
                if isinstance(parsed, dict):
                    meta = parsed
            except json.JSONDecodeError:
                meta = {}
        for k in reader.keys():
            tensors[k] = reader.get_tensor(k).clone()

    adapter = SceneLoRAAdapter.from_comfy_state_dict(tensors, metadata=meta)
    with _MEM_CACHE_LOCK:
        _MEM_CACHE[cache_key] = adapter
        _MEM_CACHE.move_to_end(cache_key)
        while len(_MEM_CACHE) > _MEM_CACHE_MAX:
            _MEM_CACHE.popitem(last=False)
    return adapter


def _pause_malloc_graph():
    """Pause ComfyUI's aimdo allocation graph when caching persistent sidecar tensors on CUDA."""
    try:
        import comfy.model_prefetch as cmp  # type: ignore[import-not-found]
        pause_fn = getattr(cmp, "pause_malloc_graph", None)
        if callable(pause_fn):
            return pause_fn()
    except Exception:
        pass
    return contextlib.nullcontext()


@contextlib.contextmanager
def attach_lora_hooks(
    diffusion_model: nn.Module,
    layers: Mapping[str, tuple[torch.Tensor, torch.Tensor]],
    *,
    alpha: float = DEFAULT_ALPHA,
    rank: int = DEFAULT_RANK,
    strength: float = 1.0,
    device_cache: dict[tuple[str, str], tuple[torch.Tensor, torch.Tensor]] | None = None,
):
    """Temporarily attach additive FP32 `(A, B)` sidecar forward hooks to `diffusion_model` without mutating base weights."""
    eff_strength = float(strength)
    if eff_strength == 0.0 or not layers:
        yield 0
        return

    eff_scale = eff_strength * (float(alpha) / float(max(1, int(rank))))
    handles: list[torch.utils.hooks.RemovableHandle] = []
    try:
        for layer_key, (a_mat, b_mat) in layers.items():
            sub = _get_submodule(diffusion_model, layer_key)
            if sub is None:
                continue

            def _hook(_mod, inputs, output, _k=layer_key, _a=a_mat, _b=b_mat):
                if not inputs or not torch.is_tensor(inputs[0]) or not torch.is_tensor(output):
                    return output
                x = inputs[0]
                x_f32 = x.float()
                if _a.requires_grad or _b.requires_grad or (_a.device == x.device and _a.dtype == torch.float32):
                    a_dev, b_dev = _a, _b
                else:
                    dev_key = (_k, str(x.device))
                    pair = device_cache.get(dev_key) if device_cache is not None else None
                    if pair is None:
                        with _pause_malloc_graph():
                            pair = (
                                _a.to(device=x.device, dtype=torch.float32),
                                _b.to(device=x.device, dtype=torch.float32),
                            )
                        if device_cache is not None:
                            device_cache[dev_key] = pair
                    a_dev, b_dev = pair
                delta = F.linear(F.linear(x_f32, a_dev), b_dev) * eff_scale
                return output + delta.to(dtype=output.dtype)

            handles.append(sub.register_forward_hook(_hook))
        yield len(handles)
    finally:
        for handle in handles:
            handle.remove()


@contextlib.contextmanager
def _ttt_autograd_context():
    """Enable out-of-place differentiable ops inside ComfyUI MiniMax H3 during the `K` online adaptation steps."""
    with _TTT_AUTOGRAV_LOCK:
        mm_mod = None
        erope = None
        cmm = None
        cqo = None
        cmp = None
        saved: dict[str, object] = {}
        try:
            import comfy.model_prefetch as cmp  # type: ignore[import-not-found]
        except ImportError:
            cmp = None
        try:
            import comfy.ldm.minimax.model as mm_mod  # type: ignore[import-not-found]
            import comfy.model_management as cmm  # type: ignore[import-not-found]
            import comfy.quant_ops as cqo  # type: ignore[import-not-found]
            import comfy_kitchen.backends.eager.rope as erope  # type: ignore[import-not-found]
        except ImportError:
            mm_mod = None

        if cmp is not None:
            # Never record or replay aimdo malloc_graph during autograd forward+backward:
            # MiniMaxH3Model.forward would copy graph_out into a leaf buffer and pop/free saved activations before .backward()!
            if callable(getattr(cmp, "malloc_graph_recording", None)) and cmp.malloc_graph_recording():
                cleanup_fn = getattr(cmp, "cleanup_malloc_graph", None)
                if callable(cleanup_fn):
                    cleanup_fn()
            if hasattr(cmp, "malloc_graph_enabled"):
                saved["malloc_graph_enabled"] = cmp.malloc_graph_enabled
                cmp.malloc_graph_enabled = lambda *_a, **_kw: False

        if mm_mod is not None:
            orig_ss = mm_mod._mod_scale_shift
            orig_mg = mm_mod._mod_gate
            saved["ss"] = orig_ss
            saved["mg"] = orig_mg

            def _safe_mod_scale_shift(h, shift, scale, segments):
                if not (h.requires_grad or shift.requires_grad or scale.requires_grad):
                    return orig_ss(h, shift, scale, segments)
                parts, cur = [], 0
                for a, b, row in segments:
                    if a > cur:
                        parts.append(h[cur:a])
                    parts.append(
                        h[a:b] * (1.0 + mm_mod._mod_row(scale, row, h.dtype))
                        + mm_mod._mod_row(shift, row, h.dtype)
                    )
                    cur = b
                if cur < h.shape[0]:
                    parts.append(h[cur:])
                return torch.cat(parts, dim=0)

            def _safe_mod_gate(x, gate, other, segments):
                if not (x.requires_grad or other.requires_grad or gate.requires_grad):
                    return orig_mg(x, gate, other, segments)
                parts, cur = [], 0
                for a, b, row in segments:
                    if a > cur:
                        parts.append(x[cur:a])
                    parts.append(x[a:b] + other[a:b] * mm_mod._mod_row(gate, row, x.dtype))
                    cur = b
                if cur < x.shape[0]:
                    parts.append(x[cur:])
                return torch.cat(parts, dim=0)

            mm_mod._mod_scale_shift = _safe_mod_scale_shift
            mm_mod._mod_gate = _safe_mod_gate

            mlp_cls = getattr(mm_mod, "MLP", None)
            orig_mlp_forward = getattr(mlp_cls, "forward", None) if mlp_cls is not None else None
            if callable(orig_mlp_forward):
                saved["mlp_forward"] = orig_mlp_forward
                raw_chunk = getattr(mm_mod, "MLP_CHUNK_TOKENS", DEFAULT_TTT_MLP_CHUNK_TOKENS)
                try:
                    chunk_limit = max(1, min(int(raw_chunk), DEFAULT_TTT_MLP_CHUNK_TOKENS))
                except (TypeError, ValueError):
                    chunk_limit = DEFAULT_TTT_MLP_CHUNK_TOKENS

                def _safe_mlp_forward(mlp_self, x):
                    if not torch.is_tensor(x) or x.ndim < 2 or x.shape[0] <= chunk_limit:
                        return orig_mlp_forward(mlp_self, x)
                    return torch.cat(
                        [orig_mlp_forward(mlp_self, chunk) for chunk in x.split(chunk_limit, dim=0)],
                        dim=0,
                    )

                mlp_cls.forward = _safe_mlp_forward

        if cmm is not None:
            saved["in_training"] = getattr(cmm, "in_training", False)
            cmm.in_training = True

        if cqo is not None and erope is not None and hasattr(cqo, "ck") and hasattr(cqo.ck, "rms_rope_split_half"):
            saved["rope"] = cqo.ck.rms_rope_split_half
            cqo.ck.rms_rope_split_half = erope.rms_rope_split_half

        try:
            yield
        finally:
            if cmp is not None and "malloc_graph_enabled" in saved:
                cmp.malloc_graph_enabled = saved["malloc_graph_enabled"]
            if mm_mod is not None and "ss" in saved:
                mm_mod._mod_scale_shift = saved["ss"]
                mm_mod._mod_gate = saved["mg"]
            if mm_mod is not None and "mlp_forward" in saved:
                mm_mod.MLP.forward = saved["mlp_forward"]
            if cmm is not None and "in_training" in saved:
                cmm.in_training = saved["in_training"]
            if cqo is not None and "rope" in saved:
                cqo.ck.rms_rope_split_half = saved["rope"]


@contextlib.contextmanager
def _disable_malloc_graph_context():
    """Disable aimdo malloc_graph recording during cropped TTT passes and clean up any VBAR prefetch queues on exit."""
    with _TTT_AUTOGRAV_LOCK:
        cmp = None
        saved_enabled = None
        try:
            import comfy.model_prefetch as cmp  # type: ignore[import-not-found]
        except ImportError:
            cmp = None
        if cmp is not None:
            if callable(getattr(cmp, "malloc_graph_recording", None)) and cmp.malloc_graph_recording():
                cleanup_fn = getattr(cmp, "cleanup_malloc_graph", None)
                if callable(cleanup_fn):
                    cleanup_fn()
            if hasattr(cmp, "malloc_graph_enabled"):
                saved_enabled = cmp.malloc_graph_enabled
                cmp.malloc_graph_enabled = lambda *_a, **_kw: False
        try:
            yield
        finally:
            if cmp is not None:
                if saved_enabled is not None:
                    cmp.malloc_graph_enabled = saved_enabled
                cleanup_q = getattr(cmp, "cleanup_prefetch_queues", None)
                if callable(cleanup_q):
                    try:
                        cleanup_q()
                    except Exception:
                        pass


def _infer_model_device_and_dtype(
    diffusion_model: nn.Module,
    fallback_tensor: torch.Tensor,
    compute_device: torch.device | str | None = None,
) -> tuple[torch.device, torch.dtype]:
    device = torch.device(compute_device) if compute_device is not None else fallback_tensor.device
    raw_dtype = getattr(diffusion_model, "dtype", None)
    for t in (*diffusion_model.parameters(), *diffusion_model.buffers()):
        if compute_device is None:
            device = t.device
        if raw_dtype is None and t.is_floating_point():
            raw_dtype = t.dtype
        break
    if raw_dtype in (torch.float16, torch.bfloat16, torch.float32):
        act_dtype = raw_dtype
    else:
        act_dtype = torch.bfloat16 if device.type == "cuda" else torch.float32
    if device.type == "cpu" and act_dtype == torch.float16:
        act_dtype = torch.float32
    return device, act_dtype


def _build_default_context(diffusion_model: nn.Module, device: torch.device, dtype: torch.dtype) -> torch.Tensor:
    hidden = int(getattr(diffusion_model, "hidden_size", 0) or getattr(diffusion_model, "text_dim", 0) or 64)
    return torch.zeros((1, 1, hidden), device=device, dtype=dtype)


def _build_ttt_transformer_options(
    diffusion_model: nn.Module,
    device: torch.device,
    *,
    prefetch_dynamic_vbars: bool = False,
) -> dict:
    """Build clean `transformer_options` for online TTT (supports PDD head banks and DynamicVRAM VBAR streaming)."""
    opts: dict = {}
    if prefetch_dynamic_vbars:
        opts["prefetch_dynamic_vbars"] = True
    final_layer = getattr(diffusion_model, "final_layer", None)
    pdd_steps = int(getattr(final_layer, "pdd_steps", 1) or 1)
    if pdd_steps > 1:
        pdd_sigmas = getattr(diffusion_model, "pdd_sigmas", None)
        if pdd_sigmas is not None:
            grid = [float(s) for s in pdd_sigmas]
        else:
            shift_v = float(getattr(diffusion_model, "sigma_shift_video", 12.0))
            grid = []
            for k in range(pdd_steps, -1, -1):
                b = k / pdd_steps
                grid.append(shift_v * b / (1.0 + (shift_v - 1.0) * b))
        opts["sample_sigmas"] = torch.tensor(grid, dtype=torch.float32, device=device)
    return opts


def predict_video_velocity(
    diffusion_model: nn.Module,
    video_xt: torch.Tensor,
    sigma: float,
    *,
    context: torch.Tensor | None = None,
    transformer_options: dict | None = None,
) -> torch.Tensor:
    """Evaluate `v_{theta_0, phi}(x_t, sigma)` on either dual-stream AV MiniMax H3 or single-stream video DiT."""
    device = video_xt.device
    _, act_dtype = _infer_model_device_and_dtype(diffusion_model, video_xt)
    vid_in = video_xt.to(device=device, dtype=act_dtype)
    ctx = (
        context.to(device=device, dtype=act_dtype)
        if context is not None
        else _build_default_context(diffusion_model, device, act_dtype)
    )
    ts = torch.tensor([float(sigma) * 1000.0], device=device, dtype=torch.float32)
    topts = dict(transformer_options) if transformer_options is not None else _build_ttt_transformer_options(diffusion_model, device)

    audio_dim = getattr(diffusion_model, "audio_latents_dim", None)
    if audio_dim is not None and int(audio_dim) > 0:
        frames = timing.frames_for_tokens(int(vid_in.shape[2]))
        audio_ticks = max(1, timing.ticks_for_frames(frames))
        audio_zeros = torch.zeros((int(vid_in.shape[0]), int(audio_dim), 2, audio_ticks), device=device, dtype=act_dtype)
        out = diffusion_model([vid_in, audio_zeros], ts, ctx, transformer_options=topts)
    else:
        out = diffusion_model(vid_in, ts, ctx, transformer_options=topts)

    if isinstance(out, (list, tuple)):
        return out[0]
    return out


def _build_stratified_probes(
    x_root: torch.Tensor,
    *,
    patch_size: tuple[int, int, int],
    sigma_range: tuple[float, float],
    num_strata: int,
    max_tokens: int,
    spatial_crop: int,
    seed: int,
    device: torch.device,
) -> list[tuple[float, torch.Tensor, torch.Tensor]]:
    """Create `M` deterministic stratified `(sigma_m, x_{t,m}, target_v_m)` probes over `sigma in [sigma_min, sigma_max]`."""
    s_lo, s_hi = float(sigma_range[0]), float(sigma_range[1])
    if not (0.0 < s_lo < s_hi < 1.0):
        raise ValueError(f"{WHO}: sigma_range must satisfy 0 < sigma_min < sigma_max < 1, got {sigma_range}.")
    m_count = max(1, int(num_strata))
    _, _, t_total, h_total, w_total = x_root.shape
    _, ph, pw = (int(patch_size[0]), max(1, int(patch_size[1])), max(1, int(patch_size[2])))

    win_t = min(t_total, int(max_tokens)) if int(max_tokens) > 0 else t_total
    win_t = max(1, win_t)
    if int(spatial_crop) > 0:
        crop_cells_h = max(ph, (int(spatial_crop) // ph) * ph)
        crop_cells_w = max(pw, (int(spatial_crop) // pw) * pw)
        win_h = min(h_total, crop_cells_h)
        win_w = min(w_total, crop_cells_w)
    else:
        win_h, win_w = h_total, w_total

    t_candidates = list(range(0, max(1, t_total - win_t + 1), 5)) or [0]

    max_h0 = max(0, ((h_total - win_h) // ph) * ph)
    max_w0 = max(0, ((w_total - win_w) // pw) * pw)
    h_candidates = list(range(0, max_h0 + 1, max(ph, win_h // 2))) or [0]
    w_candidates = list(range(0, max_w0 + 1, max(pw, win_w // 2))) or [0]
    spatial_grid = [(h0, w0) for h0 in h_candidates for w0 in w_candidates]

    root_bytes = x_root[:, :, :1].detach().float().cpu().contiguous()
    digest_seed = int.from_bytes(hashlib.sha256(root_bytes.numpy().tobytes()).digest()[:4], "little")
    gen = torch.Generator("cpu").manual_seed((int(seed) * 1000003 + digest_seed + 0x5CEE) & 0x7FFFFFFF)

    probes: list[tuple[float, torch.Tensor, torch.Tensor]] = []
    x_root_f32 = x_root.detach().to(device="cpu", dtype=torch.float32)
    for m in range(m_count):
        sigma_m = s_lo + ((m + 0.5) / m_count) * (s_hi - s_lo)
        t0 = t_candidates[m % len(t_candidates)]
        h0, w0 = spatial_grid[m % len(spatial_grid)]
        x_crop = x_root_f32[:, :, t0 : t0 + win_t, h0 : h0 + win_h, w0 : w0 + win_w].to(device=device)
        eps = torch.randn(x_crop.shape, generator=gen, dtype=torch.float32).to(device=device)
        x_t = (1.0 - sigma_m) * x_crop + sigma_m * eps
        target_v = eps - x_crop
        probes.append((sigma_m, x_t, target_v))
    return probes


def _model_has_inference_tensors(module: nn.Module) -> bool:
    """Return True if any parameter or buffer in `module` was allocated inside `torch.inference_mode()`."""
    for t in (*module.parameters(), *module.buffers()):
        if torch.is_tensor(t) and t.is_inference():
            return True
    return False


def _adapt_scene_lora_feature_ttt(
    diffusion_model: nn.Module,
    resolved: OrderedDict[str, tuple[nn.Module, int, int]],
    probes: list[tuple[float, torch.Tensor, torch.Tensor]],
    *,
    rank: int,
    eff_alpha: float,
    steps: int,
    lr: float,
    weight_decay: float,
    seed: int,
    device: torch.device,
    ctx_tensor: torch.Tensor,
    ttt_topts: dict,
    max_capture_rows: int = 192,
) -> tuple[OrderedDict[str, tuple[torch.Tensor, torch.Tensor]], float, list[float]]:
    """InferenceMode- & quantized-safe online Rectified-Flow feature-consistency TTT.

    Captures clean vs noisy mid-deep DiT projections under native `torch.no_grad()` (preserving
    `comfy_aimdo` DynamicVRAM VBAR streaming, INT8/FP8/NVFP4 `comfy_kitchen` CUDA kernels, and
    `InferenceTensor` weights without cloning base weights), then optimizes FP32 `(A_l, B_l)`
    sidecars via exact autograd (`torch.inference_mode(False)` + `torch.enable_grad()`) in O(1) VRAM.
    """
    eff_scale = eff_alpha / float(rank)
    active_pass_store: dict[str, tuple[torch.Tensor, torch.Tensor]] | None = None
    capture_handles = []
    try:
        for layer_key, (sub, in_dim, out_dim) in resolved.items():
            def _cap_hook(_mod, inputs, output, _k=layer_key, _in_d=in_dim, _out_d=out_dim):
                if active_pass_store is None or _k in active_pass_store:
                    return
                if not inputs or not torch.is_tensor(inputs[0]) or not torch.is_tensor(output):
                    return
                with _pause_malloc_graph():
                    x_flat = inputs[0].detach().reshape(-1, _in_d)
                    y_flat = output.detach().reshape(-1, _out_d)
                    n_rows = min(int(x_flat.shape[0]), int(y_flat.shape[0]))
                    if n_rows <= 0:
                        return
                    stride = max(1, n_rows // max_capture_rows)
                    x_sub = x_flat[:n_rows:stride][:max_capture_rows].to(device="cpu", dtype=torch.float32)
                    y_sub = y_flat[:n_rows:stride][:max_capture_rows].to(device="cpu", dtype=torch.float32)
                    active_pass_store[_k] = (x_sub, y_sub)

            capture_handles.append(sub.register_forward_hook(_cap_hook))

        # Capture clean-anchor vs noisy Rectified-Flow probe activations in pure no_grad/inference mode
        # under _disable_malloc_graph_context() so aimdo never records a cropped-shape MallocGraph while keeping native CUDA kernels!
        layer_targets_cpu: dict[str, list[tuple[torch.Tensor, torch.Tensor]]] = {k: [] for k in resolved}
        with _disable_malloc_graph_context(), torch.no_grad():
            for sigma_m, x_t_m, target_v_m in probes:
                with _pause_malloc_graph():
                    x_crop_m = x_t_m - float(sigma_m) * target_v_m
                    eps_m = x_crop_m + target_v_m
                    sigma_clean = min(0.05, 0.25 * float(sigma_m))
                    x_clean_m = (1.0 - sigma_clean) * x_crop_m + sigma_clean * eps_m

                clean_store: dict[str, tuple[torch.Tensor, torch.Tensor]] = {}
                active_pass_store = clean_store
                _ = predict_video_velocity(
                    diffusion_model, x_clean_m, sigma_clean, context=ctx_tensor, transformer_options=dict(ttt_topts)
                )

                noisy_store: dict[str, tuple[torch.Tensor, torch.Tensor]] = {}
                active_pass_store = noisy_store
                _ = predict_video_velocity(
                    diffusion_model, x_t_m, sigma_m, context=ctx_tensor, transformer_options=dict(ttt_topts)
                )
                active_pass_store = None

                pull = 0.15 * (1.0 - float(sigma_m))
                for layer_key in resolved:
                    if layer_key not in clean_store or layer_key not in noisy_store:
                        continue
                    _, y_clean = clean_store[layer_key]
                    h_noisy, y_noisy = noisy_store[layer_key]
                    n_common = min(int(y_clean.shape[0]), int(y_noisy.shape[0]), int(h_noisy.shape[0]))
                    if n_common <= 0:
                        continue
                    delta_star = (y_clean[:n_common] - y_noisy[:n_common]) * pull
                    layer_targets_cpu[layer_key].append((h_noisy[:n_common], delta_star))
    finally:
        active_pass_store = None
        for h in capture_handles:
            h.remove()

    # Exit InferenceMode and train FP32 (A, B) sidecars via exact AdamW + autograd in O(1) (<10 MB) VRAM
    with torch.inference_mode(False):
        gen = torch.Generator("cpu").manual_seed((int(seed) * 2654435761 + rank * 97 + 17) & 0x7FFFFFFF)
        trainable_layers: OrderedDict[str, tuple[torch.Tensor, torch.Tensor]] = OrderedDict()
        init_a: dict[str, torch.Tensor] = {}
        params: list[torch.Tensor] = []
        normal_targets: dict[str, list[tuple[torch.Tensor, torch.Tensor]]] = {}

        with _pause_malloc_graph():
            for layer_key, (_mod, in_dim, out_dim) in resolved.items():
                a_init = (torch.randn((rank, in_dim), generator=gen, dtype=torch.float32) / math.sqrt(in_dim)).to(device=device)
                a_param = a_init.clone().detach().requires_grad_(True)
                b_param = torch.zeros((out_dim, rank), dtype=torch.float32, device=device, requires_grad=True)
                trainable_layers[layer_key] = (a_param, b_param)
                init_a[layer_key] = a_init
                params.extend((a_param, b_param))
                # Clone CPU tensors outside InferenceMode so PyTorch clears any InferenceTensor bit
                normal_targets[layer_key] = [
                    (h_cpu.clone(), dt_cpu.clone()) for h_cpu, dt_cpu in layer_targets_cpu.get(layer_key, ())
                ]

        total_param_elems = max(1, sum(int(p.numel()) for p in params))
        pair_count = max(1, sum(len(v) for v in normal_targets.values()))

        def _reg_penalty() -> torch.Tensor:
            if weight_decay <= 0.0:
                return torch.zeros((), device=device, dtype=torch.float32)
            acc = torch.zeros((), device=device, dtype=torch.float32)
            for key, (a_p, b_p) in trainable_layers.items():
                da = a_p - init_a[key]
                acc = acc + (da * da).sum() + (b_p * b_p).sum()
            return weight_decay * (acc / float(total_param_elems))

        def _eval_loss_no_grad() -> float:
            with torch.no_grad(), _pause_malloc_graph():
                rf_sum = 0.0
                for key, (a_p, b_p) in trainable_layers.items():
                    for h_cpu, dt_cpu in normal_targets.get(key, ()):
                        h_dev = h_cpu.to(device=device)
                        dt_dev = dt_cpu.to(device=device)
                        pred = F.linear(F.linear(h_dev, a_p), b_p) * eff_scale
                        rf_sum += float(F.mse_loss(pred, dt_dev).item())
                return (rf_sum / float(pair_count)) + float(_reg_penalty().item())

        optimizer = torch.optim.AdamW(params, lr=lr, weight_decay=0.0)
        step_losses: list[float] = []
        initial_loss = 0.0

        for step_idx in range(steps):
            with _pause_malloc_graph():
                prev_snapshot = [p.detach().clone() for p in params]
            with torch.enable_grad(), _pause_malloc_graph():
                optimizer.zero_grad(set_to_none=True)
                rf_val = 0.0
                for key, (a_p, b_p) in trainable_layers.items():
                    for h_cpu, dt_cpu in normal_targets.get(key, ()):
                        h_dev = h_cpu.to(device=device)
                        dt_dev = dt_cpu.to(device=device)
                        pred = F.linear(F.linear(h_dev, a_p), b_p) * eff_scale
                        loss_item = F.mse_loss(pred, dt_dev) / float(pair_count)
                        rf_val += float(loss_item.detach().item())
                        loss_item.backward()
                reg_t = _reg_penalty()
                reg_val = float(reg_t.detach().item())
                if weight_decay > 0.0:
                    reg_t.backward()
                pre_step_loss = rf_val + reg_val
                if step_idx == 0:
                    initial_loss = pre_step_loss
                torch.nn.utils.clip_grad_norm_(params, max_norm=1.0)
                optimizer.step()

            prev_ref = initial_loss if step_idx == 0 else step_losses[-1]
            post_loss = _eval_loss_no_grad()
            backtrack_tries = 0
            while post_loss >= prev_ref and prev_ref > 0.0 and backtrack_tries < 6:
                backtrack_tries += 1
                with torch.no_grad(), _pause_malloc_graph():
                    for p, p_old in zip(params, prev_snapshot):
                        p.copy_(0.5 * (p + p_old))
                for group in optimizer.param_groups:
                    group["lr"] *= 0.5
                post_loss = _eval_loss_no_grad()
            step_losses.append(post_loss)

        return trainable_layers, initial_loss, step_losses


def adapt_scene_lora(
    diffusion_model: nn.Module,
    x_root: torch.Tensor,
    *,
    rank: int = DEFAULT_RANK,
    alpha: float | None = None,
    steps: int = DEFAULT_STEPS,
    lr: float = DEFAULT_LR,
    weight_decay: float = DEFAULT_WEIGHT_DECAY,
    blocks: str | Sequence[int] = DEFAULT_BLOCKS,
    targets: str | Sequence[str] = "attn",
    sigma_range: tuple[float, float] = (DEFAULT_SIGMA_MIN, DEFAULT_SIGMA_MAX),
    num_strata: int = DEFAULT_NUM_STRATA,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    spatial_crop: int = DEFAULT_SPATIAL_CROP,
    seed: int = 0,
    context: torch.Tensor | None = None,
    latent_format: object | None = None,
    prefetch_dynamic_vbars: bool = False,
    compute_device: torch.device | str | None = None,
    metadata: dict | None = None,
) -> SceneLoRAAdapter:
    """Run `K` fast online Rectified-Flow AdamW steps on `x_root` updating strictly FP32 `(A, B)` sidecars."""
    rank = int(rank)
    if not (MIN_RANK <= rank <= MAX_RANK):
        raise ValueError(f"{WHO}: rank must be in [{MIN_RANK}..{MAX_RANK}], got {rank}.")
    steps = int(steps)
    if not (MIN_STEPS <= steps <= MAX_STEPS):
        raise ValueError(f"{WHO}: steps must be in [{MIN_STEPS}..{MAX_STEPS}], got {steps}.")
    lr = float(lr)
    if not math.isfinite(lr) or lr <= 0.0:
        raise ValueError(f"{WHO}: lr must be positive and finite, got {lr}.")
    weight_decay = float(weight_decay)
    if not math.isfinite(weight_decay) or weight_decay < 0.0:
        raise ValueError(f"{WHO}: weight_decay must be non-negative and finite, got {weight_decay}.")
    eff_alpha = float(rank if alpha is None else alpha)

    if not torch.is_tensor(x_root) or x_root.ndim != 5 or not x_root.is_floating_point():
        raise ValueError(f"{WHO}: x_root must be a floating-point 5D video latent [1, C, T, H, W].")
    expected_c = int(getattr(diffusion_model, "latents_dim", 24))
    if int(x_root.shape[0]) != 1 or int(x_root.shape[1]) != expected_c or int(x_root.shape[2]) < 1:
        raise ValueError(
            f"{WHO}: incompatible x_root shape {tuple(x_root.shape)}, expected (1, {expected_c}, T>=1, H, W)."
        )

    x_clean = x_root.detach().float()
    if latent_format is not None and hasattr(latent_format, "process_in"):
        x_clean = latent_format.process_in(x_clean)

    resolved = resolve_target_modules(diffusion_model, blocks, targets)
    device, act_dtype = _infer_model_device_and_dtype(diffusion_model, x_clean, compute_device=compute_device)
    patch_size = tuple(getattr(diffusion_model, "patch_size", (1, 2, 2)))

    probes = _build_stratified_probes(
        x_clean,
        patch_size=patch_size,  # type: ignore[arg-type]
        sigma_range=sigma_range,
        num_strata=num_strata,
        max_tokens=max_tokens,
        spatial_crop=spatial_crop,
        seed=seed,
        device=device,
    )

    ctx_tensor = (
        context.detach().to(device=device, dtype=act_dtype)
        if context is not None
        else _build_default_context(diffusion_model, device, act_dtype)
    )
    ttt_topts = _build_ttt_transformer_options(
        diffusion_model,
        device,
        prefetch_dynamic_vbars=bool(prefetch_dynamic_vbars),
    )

    if _model_has_inference_tensors(diffusion_model):
        trainable_layers, initial_loss, step_losses = _adapt_scene_lora_feature_ttt(
            diffusion_model,
            resolved,
            probes,
            rank=rank,
            eff_alpha=eff_alpha,
            steps=steps,
            lr=lr,
            weight_decay=weight_decay,
            seed=seed,
            device=device,
            ctx_tensor=ctx_tensor,
            ttt_topts=ttt_topts,
        )
    else:
        with torch.inference_mode(False):
            probes = [(s_m, xt_m.detach().clone(), tv_m.detach().clone()) for s_m, xt_m, tv_m in probes]
            ctx_tensor = ctx_tensor.detach().clone()
            ttt_topts = {
                k: (v.detach().clone() if torch.is_tensor(v) else v)
                for k, v in ttt_topts.items()
            }
            gen = torch.Generator("cpu").manual_seed((int(seed) * 2654435761 + rank * 97 + 17) & 0x7FFFFFFF)
            trainable_layers = OrderedDict()
            init_a = {}
            params = []
            for layer_key, (_mod, in_dim, out_dim) in resolved.items():
                a_init = (torch.randn((rank, in_dim), generator=gen, dtype=torch.float32) / math.sqrt(in_dim)).to(device=device)
                a_param = a_init.clone().detach().requires_grad_(True)
                b_param = torch.zeros((out_dim, rank), dtype=torch.float32, device=device, requires_grad=True)
                trainable_layers[layer_key] = (a_param, b_param)
                init_a[layer_key] = a_init
                params.extend((a_param, b_param))

            total_param_elems = max(1, sum(int(p.numel()) for p in params))
            toggled_params = [p for p in diffusion_model.parameters() if p.requires_grad]
            for p in toggled_params:
                p.requires_grad_(False)

            def _reg_penalty() -> torch.Tensor:
                if weight_decay <= 0.0:
                    return torch.zeros((), device=device, dtype=torch.float32)
                acc = torch.zeros((), device=device, dtype=torch.float32)
                for key, (a_p, b_p) in trainable_layers.items():
                    da = a_p - init_a[key]
                    acc = acc + (da * da).sum() + (b_p * b_p).sum()
                return weight_decay * (acc / float(total_param_elems))

            def _eval_loss_no_grad() -> float:
                with torch.no_grad():
                    rf_sum = 0.0
                    for sigma_m, x_t_m, target_v_m in probes:
                        v_pred = predict_video_velocity(
                            diffusion_model, x_t_m, sigma_m, context=ctx_tensor, transformer_options=dict(ttt_topts)
                        )
                        rf_sum += float(F.mse_loss(v_pred.float(), target_v_m).item())
                    rf_mean = rf_sum / len(probes)
                    reg_val = float(_reg_penalty().item())
                    return rf_mean + reg_val

            step_losses = []
            initial_loss = 0.0
            fallback_to_feature_ttt = False
            try:
                with _ttt_autograd_context(), attach_lora_hooks(
                    diffusion_model, trainable_layers, alpha=eff_alpha, rank=rank, strength=1.0
                ):
                    optimizer = torch.optim.AdamW(params, lr=lr, weight_decay=0.0)
                    m_count = float(len(probes))

                    for step_idx in range(steps):
                        prev_snapshot = [p.detach().clone() for p in params]
                        with torch.enable_grad():
                            optimizer.zero_grad(set_to_none=True)
                            rf_val = 0.0
                            for sigma_m, x_t_m, target_v_m in probes:
                                v_pred = predict_video_velocity(
                                    diffusion_model, x_t_m, sigma_m, context=ctx_tensor, transformer_options=dict(ttt_topts)
                                )
                                stratum_loss = F.mse_loss(v_pred.float(), target_v_m) / m_count
                                if not stratum_loss.requires_grad:
                                    fallback_to_feature_ttt = True
                                    break
                                rf_val += float(stratum_loss.detach().item())
                                stratum_loss.backward()
                            if fallback_to_feature_ttt:
                                break
                            reg_t = _reg_penalty()
                            reg_val = float(reg_t.detach().item())
                            if weight_decay > 0.0:
                                reg_t.backward()
                            pre_step_loss = rf_val + reg_val
                            if step_idx == 0:
                                initial_loss = pre_step_loss
                            torch.nn.utils.clip_grad_norm_(params, max_norm=1.0)
                            optimizer.step()

                        prev_ref = initial_loss if step_idx == 0 else step_losses[-1]
                        post_loss = _eval_loss_no_grad()
                        backtrack_tries = 0
                        while post_loss >= prev_ref and backtrack_tries < 6:
                            backtrack_tries += 1
                            with torch.no_grad():
                                for p, p_old in zip(params, prev_snapshot):
                                    p.copy_(0.5 * (p + p_old))
                            for group in optimizer.param_groups:
                                group["lr"] *= 0.5
                            post_loss = _eval_loss_no_grad()
                        step_losses.append(post_loss)
            except RuntimeError as exc:
                msg_l = str(exc).lower()
                if "inference tensors" in msg_l or "does not require grad" in msg_l or "not implemented" in msg_l:
                    fallback_to_feature_ttt = True
                else:
                    raise
            finally:
                for p in toggled_params:
                    p.requires_grad_(True)

        if fallback_to_feature_ttt:
            trainable_layers, initial_loss, step_losses = _adapt_scene_lora_feature_ttt(
                diffusion_model,
                resolved,
                probes,
                rank=rank,
                eff_alpha=eff_alpha,
                steps=steps,
                lr=lr,
                weight_decay=weight_decay,
                seed=seed,
                device=device,
                ctx_tensor=ctx_tensor,
                ttt_topts=ttt_topts,
            )

    final_loss = step_losses[-1] if step_losses else initial_loss
    meta_out = {
        **(copy.deepcopy(metadata) if isinstance(metadata, dict) else {}),
        "method": METHOD,
        "rank": rank,
        "alpha": eff_alpha,
        "steps": steps,
        "lr": lr,
        "weight_decay": weight_decay,
        "blocks": [int(k.split(".")[1]) for k in OrderedDict.fromkeys(k.rsplit(".", 2)[0] + "." + k.split(".")[1] for k in trainable_layers)],
        "layer_keys": list(trainable_layers.keys()),
        "targets": list(normalize_targets(targets)),
        "sigma_range": [float(sigma_range[0]), float(sigma_range[1])],
        "max_tokens": int(max_tokens),
        "spatial_crop": int(spatial_crop),
        "initial_loss": round(float(initial_loss), 8),
        "final_loss": round(float(final_loss), 8),
        "step_losses": [round(float(v), 8) for v in step_losses],
    }
    meta_out["blocks"] = sorted({int(k.split(".")[1]) for k in trainable_layers})
    frozen_layers: OrderedDict[str, tuple[torch.Tensor, torch.Tensor]] = OrderedDict(
        (k, (a_p.detach().cpu(), b_p.detach().cpu())) for k, (a_p, b_p) in trainable_layers.items()
    )
    return SceneLoRAAdapter(layers=frozen_layers, rank=rank, alpha=eff_alpha, metadata=meta_out)


def patch_model_with_scene_lora(
    model,
    adapter: SceneLoRAAdapter | None,
    *,
    strength: float = DEFAULT_STRENGTH,
):
    """Return an isolated `model.clone()` with `adapter` attached via scoped FP32 forward hooks (exact identity at `strength=0`)."""
    strength = float(strength)
    if not math.isfinite(strength) or not (0.0 <= strength <= MAX_STRENGTH):
        raise ValueError(f"{WHO}: strength must be between 0.0 and {MAX_STRENGTH:g}, got {strength}.")

    cloned = model.clone()
    if adapter is None or strength == 0.0 or not adapter.layers:
        return cloned

    core = getattr(cloned, "model", None)
    diffusion_model = getattr(core, "diffusion_model", None)
    if diffusion_model is None:
        raise ValueError(f"{WHO}: model has no diffusion_model to attach Scene LoRA hooks.")

    device_cache: dict[tuple[str, str], tuple[torch.Tensor, torch.Tensor]] = {}
    tls = threading.local()

    def _enter_hooks():
        return attach_lora_hooks(
            diffusion_model,
            adapter.layers,
            alpha=adapter.alpha,
            rank=adapter.rank,
            strength=strength,
            device_cache=device_cache,
        )

    try:
        import comfy.patcher_extension as pe  # type: ignore[import-not-found]
        t_opts = cloned.model_options.get("transformer_options")
        if isinstance(t_opts, dict):
            wrappers_map = t_opts.get("wrappers")
            if isinstance(wrappers_map, dict):
                for w_type in (pe.WrappersMP.DIFFUSION_MODEL, pe.WrappersMP.OUTER_SAMPLE):
                    bucket = wrappers_map.get(w_type)
                    if isinstance(bucket, dict):
                        bucket.pop(METHOD, None)

        def _outer_sample_wrapper(executor, *args, **kwargs):
            prev_depth = getattr(tls, "sample_depth", 0)
            tls.sample_depth = prev_depth + 1
            try:
                return executor(*args, **kwargs)
            finally:
                tls.sample_depth = prev_depth
                if prev_depth == 0:
                    device_cache.clear()

        def _diffusion_wrapper(executor, *args, **kwargs):
            if getattr(tls, "active", False):
                return executor(*args, **kwargs)
            in_sample = getattr(tls, "sample_depth", 0) > 0
            tls.active = True
            try:
                with _enter_hooks():
                    return executor(*args, **kwargs)
            finally:
                tls.active = False
                if not in_sample:
                    device_cache.clear()

        pe.add_wrapper_with_key(
            pe.WrappersMP.OUTER_SAMPLE,
            METHOD,
            _outer_sample_wrapper,
            cloned.model_options,
            is_model_options=True,
        )
        pe.add_wrapper_with_key(
            pe.WrappersMP.DIFFUSION_MODEL,
            METHOD,
            _diffusion_wrapper,
            cloned.model_options,
            is_model_options=True,
        )
    except ImportError:
        pass

    prev_unet_wrapper = cloned.model_options.get("model_function_wrapper")
    while getattr(prev_unet_wrapper, "_h3c_scene_lora", False):
        prev_unet_wrapper = getattr(prev_unet_wrapper, "_previous", None)

    def _unet_wrapper(apply_model, args):
        if getattr(tls, "active", False):
            if prev_unet_wrapper is not None:
                return prev_unet_wrapper(apply_model, args)
            return apply_model(args["input"], args["timestep"], **args["c"])
        in_sample = getattr(tls, "sample_depth", 0) > 0
        tls.active = True
        try:
            with _enter_hooks():
                if prev_unet_wrapper is not None:
                    return prev_unet_wrapper(apply_model, args)
                return apply_model(args["input"], args["timestep"], **args["c"])
        finally:
            tls.active = False
            if not in_sample:
                device_cache.clear()

    _unet_wrapper._h3c_scene_lora = True  # type: ignore[attr-defined]
    _unet_wrapper._previous = prev_unet_wrapper  # type: ignore[attr-defined]
    if hasattr(cloned, "set_model_unet_function_wrapper"):
        cloned.set_model_unet_function_wrapper(_unet_wrapper)
    else:
        cloned.model_options["model_function_wrapper"] = _unet_wrapper

    cloned.model_options["h3c_scene_lora"] = {
        "method": METHOD,
        "root_id": adapter.metadata.get("root_id"),
        "root_index": adapter.metadata.get("root_index"),
        "rank": adapter.rank,
        "alpha": adapter.alpha,
        "strength": strength,
        "layers": len(adapter.layers),
        "source_stamp": adapter.metadata.get("source_stamp"),
    }
    return cloned


def _is_appearance_reset(box) -> bool:
    return bool(box.plate_changes or (box.new_scene and not box.cut))


def _saved_schedule(parsed, index: int) -> dict | None:
    if index < len(getattr(parsed, "story", ())):
        item = parsed.story[index]
        if isinstance(item, dict) and isinstance(item.get("schedule"), dict):
            return item["schedule"]
    return None


def _place_look_start(parsed, place_id: str, index: int) -> int:
    bible = getattr(parsed, "bible", None)
    if not isinstance(bible, dict) or not isinstance(bible.get("entities"), list):
        return 0
    entity = next((e for e in bible["entities"] if isinstance(e, dict) and e.get("id") == place_id), None)
    if entity is None or not entity.get("looks"):
        return 0
    ids = [b.id for b in parsed.boxes]
    pos = {bid: idx for idx, bid in enumerate(ids)}
    try:
        look = story_bible.look_at(entity, ids, index)
    except Exception:
        return 0
    if not look:
        return 0
    from_id = entity["looks"][look - 1].get("from")
    return pos.get(from_id, 0)


def _before_look_start(parsed, cand: int, look_start: int) -> bool:
    if look_start <= 0:
        return False
    if parsed.tracks is None:
        return cand < look_start
    return timeline.box_start(parsed, cand) < timeline.box_start(parsed, look_start)


def resolve_scene_root(parsed, index: int, seen: set[int] | None = None) -> int | None:
    """Resolve the canonical scene-root box index `< index` owning box `index`, or `None` when `index` establishes a scene.

    Resolution order:
    1. Explicit appearance resets (`plate_changes`, `new_scene` without `cut`, or the starting box of a Story Bible
       place `looks` transition) return `None` so subsequent clips anchor to the new appearance.
    2. Local same-scene structure first: continuing chains (`cut=False`) and same-scene cuts (`cut=True, new_scene=False`)
       respect in-chain `_is_appearance_reset` and `look_start` boundaries, then delegate recursively from the local
       scene/chain start so mid-chain `schedule.place` tags never override an earlier canonical root or skip `plate_changes`.
    3. Cross-scene returns (`cut=True, new_scene=True`): match Story Bible `schedule.place` (within active `look_at`)
       or explicit `memory == 'selected'` callbacks across earlier scenes, following `resolve_scene_root` to the
       matched scene's canonical Phase-0 root.
    """
    seen_set = set() if seen is None else set(seen)
    if index in seen_set or not (0 <= index < len(parsed.boxes)):
        return None
    seen_set.add(index)
    box = parsed.boxes[index]
    if _is_appearance_reset(box):
        return None

    sched = _saved_schedule(parsed, index)
    place_id = sched.get("place") if isinstance(sched, dict) else None
    has_place = isinstance(place_id, str) and bool(place_id)
    look_start = _place_look_start(parsed, place_id, index) if has_place else 0
    if has_place and look_start == index:
        return None

    # 1. Local same-scene continuation chain (`cut=False`)
    chain = timeline.continuation_chain(parsed, index)
    if len(chain) >= 2:
        valid_chain = [i for i in chain if not _before_look_start(parsed, i, look_start)]
        if not valid_chain or valid_chain[0] == index:
            return None
        resets = [
            i for i in valid_chain
            if _is_appearance_reset(parsed.boxes[i]) or (has_place and look_start > 0 and i == look_start)
        ]
        if resets:
            latest = resets[-1]
            return None if latest == index else latest
        chain_head = valid_chain[0]
        root = resolve_scene_root(parsed, chain_head, seen_set)
        return chain_head if root is None else root

    # 2. Local same-scene cut (`cut=True, new_scene=False`) on the active track
    if box.cut and not box.new_scene:
        indices = timeline.track_indices(parsed, index)
        if index not in indices:
            return None
        pos = indices.index(index)
        start_pos = max(
            p
            for p, i in enumerate(indices[: pos + 1])
            if p == 0
            or (parsed.boxes[i].cut and parsed.boxes[i].new_scene)
            or _is_appearance_reset(parsed.boxes[i])
            or (has_place and look_start > 0 and i == look_start)
        )
        start = indices[start_pos]
        if start == index or _before_look_start(parsed, start, look_start):
            return None
        if _is_appearance_reset(parsed.boxes[start]) or (has_place and look_start > 0 and start == look_start):
            return start
        root = resolve_scene_root(parsed, start, seen_set)
        return start if root is None else root

    # 3. Cross-scene return across `cut=True, new_scene=True` via Story Bible `schedule.place`
    if box.cut and box.new_scene and has_place:
        cur_start = timeline.box_start(parsed, index)
        earlier_at_place: list[int] = []
        for cand in range(len(parsed.boxes)):
            if cand == index:
                continue
            cand_start = timeline.box_start(parsed, cand)
            if cand_start >= cur_start or _before_look_start(parsed, cand, look_start):
                continue
            cand_sched = _saved_schedule(parsed, cand)
            if isinstance(cand_sched, dict) and cand_sched.get("place") == place_id:
                earlier_at_place.append(cand)
        if not earlier_at_place:
            return None
        earlier_at_place.sort(key=lambda i: (timeline.box_start(parsed, i), i))
        # Include any in-chain appearance reset (`plate_changes`) continuing directly from an `earlier_at_place` box
        place_set = set(earlier_at_place)
        chain_resets: list[int] = []
        for cand in range(len(parsed.boxes)):
            if cand == index:
                continue
            cand_start = timeline.box_start(parsed, cand)
            if cand_start >= cur_start or _before_look_start(parsed, cand, look_start):
                continue
            if not _is_appearance_reset(parsed.boxes[cand]):
                continue
            c_chain = timeline.continuation_chain(parsed, cand)
            if any(m in place_set for m in c_chain):
                chain_resets.append(cand)
        if chain_resets:
            chain_resets.sort(key=lambda i: (timeline.box_start(parsed, i), i))
            chosen = chain_resets[-1]
        else:
            chosen = earlier_at_place[0]
        nested = resolve_scene_root(parsed, chosen, seen_set)
        return chosen if nested is None else nested

    # 4. Explicit `selected` visual memory callback across `cut=True, new_scene=True`
    if box.cut and box.new_scene and box.memory == "selected" and box.memories:
        pos_by_id = {b.id: i for i, b in enumerate(parsed.boxes)}
        cur_start = timeline.box_start(parsed, index)
        for mem in box.memories:
            src_idx = pos_by_id.get(mem.get("box")) if isinstance(mem, dict) else None
            if src_idx is not None and timeline.box_start(parsed, src_idx) < cur_start:
                nested = resolve_scene_root(parsed, src_idx, seen_set)
                return src_idx if nested is None else nested

    return None


def source_info(parsed, index: int, entries: Mapping[int, dict], is_done=None, *, folder: str | None = None) -> dict:
    """Build `scene_lora_source` metadata for Timeline box `index`."""
    if _is_appearance_reset(parsed.boxes[index]):
        return {"status": "skip", "reason": "Appearance change: establishes a new scene root."}
    root = resolve_scene_root(parsed, index)
    if root is None:
        return {"status": "skip", "reason": f"Establishing new scene root (box {index + 1})."}
    source = entries.get(root + 1)
    is_imported = bool(
        source
        and (
            source.get("imported")
            or (source.get("timeline") or {}).get("imported")
            or source.get("has_latents") is False
        )
    )
    chain = timeline.continuation_chain(parsed, index)
    is_cut = len(chain) < 2
    if (
        not source
        or store.box_of(source) != parsed.boxes[root].id
        or (not is_cut and is_done is not None and not is_done(root, source))
        or (is_cut and not is_imported and folder is not None and not store.has_segment_latents(folder, source))
    ):
        return {"status": "skip", "reason": f"Scene root box {root + 1} is not rendered yet."}
    if is_imported or (folder is not None and not store.has_segment_latents(folder, source)):
        return {"status": "skip", "reason": "Imported scene root has no native H3 latents."}
    sched = _saved_schedule(parsed, index)
    place_id = sched.get("place") if isinstance(sched, dict) else None
    mode = "scene_return" if (parsed.boxes[index].cut and parsed.boxes[index].new_scene) else ("cut" if is_cut else "continuation")
    return {
        "status": "ready",
        "mode": mode,
        "root_index": root,
        "root_box": parsed.boxes[root].id,
        "place": place_id,
        "source": copy.deepcopy(source),
    }


def layer_source_info(
    parsed,
    index: int,
    entries: Mapping[int, dict],
    is_done=None,
    *,
    folder: str | None = None,
    manifest: dict | None = None,
) -> dict:
    """Build `scene_lora_source` for a Video Layer on host clip `index` (matching `anchor_bank.layer_source_info`).

    Unlike `source_info`, a layer on box 0 (or any scene-root box) anchors directly to its host clip's
    own rendered base take rather than skipping as `"Establishing new scene root"`.
    """
    if not getattr(parsed, "boxes", None) or not (0 <= index < len(parsed.boxes)):
        return {"status": "skip", "reason": "Host clip out of range."}
    root = resolve_scene_root(parsed, index)
    if root is None:
        root = index
    source = entries.get(root + 1)
    src_dir = folder
    if source is None and folder is not None:
        from . import stacks

        pinned = stacks._box_source_take(parsed, root)
        if pinned is not None:
            man = manifest if manifest is not None else store.load_manifest(folder)
            resolved = stacks._find_take_by_created(folder, man, pinned)
            if resolved is not None:
                src_dir, source = resolved
    is_imported = bool(
        timeline.is_imported(parsed, root)
        or (
            source
            and (
                source.get("imported")
                or (source.get("timeline") or {}).get("imported")
                or source.get("has_latents") is False
            )
        )
    )
    if is_imported:
        return {"status": "skip", "reason": "Imported scene root has no native H3 latents."}
    if not source or store.box_of(source) != parsed.boxes[root].id:
        return {"status": "skip", "reason": f"Scene root box {root + 1} is not rendered yet."}
    check_dir = src_dir if src_dir is not None else folder
    if check_dir is not None and not store.has_segment_latents(check_dir, source):
        return {"status": "skip", "reason": f"Scene root box {root + 1} has no native H3 latents yet."}
    sched = _saved_schedule(parsed, index)
    place_id = sched.get("place") if isinstance(sched, dict) else None
    info: dict = {
        "status": "ready",
        "mode": "layer",
        "root_index": root,
        "root_box": parsed.boxes[root].id,
        "place": place_id,
        "source": copy.deepcopy(source),
    }
    if (
        src_dir is not None
        and folder is not None
        and os.path.normcase(os.path.abspath(src_dir)) != os.path.normcase(os.path.abspath(folder))
    ):
        info["source_dir"] = src_dir
    return info


def patch_source_info(
    parsed,
    index: int,
    entries: Mapping[int, dict],
    base_entry: dict | None,
    *,
    base_dir: str | None = None,
    folder: str | None = None,
) -> dict:
    """Build `scene_lora_source` for a visual chunk patch (`ai_chunk` / `keyframe_chunk`)."""
    root = resolve_scene_root(parsed, index)
    if root is not None:
        info = source_info(parsed, index, entries, folder=folder)
        if info.get("status") == "ready":
            return info
    if not isinstance(base_entry, dict):
        return {"status": "skip", "reason": "Base clip needs rendering first."}
    check_dir = base_dir if base_dir is not None else folder
    if (
        base_entry.get("imported")
        or (base_entry.get("timeline") or {}).get("imported")
        or base_entry.get("has_latents") is False
        or (check_dir is not None and not store.has_segment_latents(check_dir, base_entry))
    ):
        return {"status": "skip", "reason": "Imported clip has no native H3 latents."}
    info = {
        "status": "ready",
        "mode": "patch_self_root",
        "root_index": index,
        "root_box": parsed.boxes[index].id,
        "source": copy.deepcopy(base_entry),
    }
    if base_dir is not None and (
        folder is None or os.path.normcase(os.path.abspath(base_dir)) != os.path.normcase(os.path.abspath(folder))
    ):
        info["source_dir"] = base_dir
    return info


def passthrough_reason(segment) -> str | None:
    """Return a human-readable skip reason when `segment` should pass through unpatched, or `None` when active."""
    if segment is None:
        return "No Timeline segment connected."
    record = getattr(segment, "timeline", None) or {}
    if "flatten" in record:
        return "GPU flatten: latents already encoded."
    if record.get("audio_only") or record.get("patch_kind") == "audio_patch":
        return "Audio-only patch: video tokens are frozen."
    if any(kind in record for kind in ("bridge", "replacement")):
        return "Bridge or replacement: uses endpoint latents directly."
    info = getattr(segment, "scene_lora_source", None)
    if isinstance(info, dict):
        if info.get("status") != "ready":
            return info.get("reason") or "Establishing new scene root."
        return None
    # Fallback for legacy H3C_Continue / standalone SegmentPlan without scene_lora_source:
    seq = getattr(segment, "sequence", None)
    if seq is None or getattr(seq, "index", 1) <= 1 or not getattr(seq, "folder", ""):
        return "First segment: establishing new scene root."
    folder = seq.folder
    manifest = store.load_manifest(folder)
    first_entry = next((e for e in manifest.get("segments", []) if e.get("index") == 1), None)
    if first_entry is None or not store.has_segment_latents(folder, first_entry):
        return "Sequence root has no saved H3 latents."
    return None


def _resolve_root_entry(segment) -> tuple[dict, list[int], str, str]:
    """Return `(root_entry, latent_stamp, src_dir, root_id)` for an active `segment`."""
    seq = getattr(segment, "sequence", None)
    folder = getattr(seq, "folder", None)
    if not folder:
        raise ValueError(f"{WHO}: segment has no sequence folder.")
    info = getattr(segment, "scene_lora_source", None)
    manifest = store.load_manifest(folder)
    if isinstance(info, dict) and info.get("status") == "ready":
        expected = info["source"]
        src_dir = info.get("source_dir") or folder
        expected_box = store.box_of(expected)
        current = next(
            (e for e in manifest.get("segments", []) if expected_box and store.box_of(e) == expected_box),
            None,
        )
        if current is None and expected.get("created"):
            from . import stacks
            found = stacks._find_take_by_created(folder, manifest, expected.get("created"))
            if found is not None:
                src_dir, current = found
        if current is None:
            current = expected
        root_id = str(info.get("root_box") or expected_box or f"seg{current.get('index', 1)}")
    else:
        current = next((e for e in manifest.get("segments", []) if e.get("index") == 1), None)
        if current is None:
            raise ValueError(f"{WHO}: sequence root segment 1 is unavailable.")
        src_dir = folder
        root_id = str(store.box_of(current) or f"seg{current.get('index', 1)}")

    seg_size = getattr(segment, "latent_size", None)
    if (
        seg_size is not None
        and current.get("latent_height")
        and current.get("latent_width")
        and (int(current["latent_height"]), int(current["latent_width"])) != (int(seg_size[0]) * 16, int(seg_size[1]) * 16)
    ):
        raise ValueError(f"{WHO}: scene root resolution differs from current segment; render at matching resolution.")

    stamp = store.latent_stamp(src_dir, current)
    return current, stamp, src_dir, root_id


def _load_clean_root_video(src_dir: str, root_entry: dict) -> torch.Tensor:
    """Load the scene root's own played video latent tokens `[1, 24, T_played, H, W]` aligned to H3 Phase 0 (`t % 5 == 0`)."""
    src_ctx = int(root_entry.get("context_frames") or 0)
    anc_start = timing.tokens_for_frames(src_ctx) if src_ctx > 0 else 0
    delivered = src_ctx + store.played_frames(root_entry)
    total_tok = store.video_tokens(src_dir, root_entry)
    delivered_tok = next(
        (t for t in range(1, total_tok + 1) if timing.frames_for_tokens(t) >= delivered),
        total_tok,
    )
    end_tok = max(anc_start + 1, min(total_tok, delivered_tok))
    if anc_start % 5 != 0:
        phase0_start = ((anc_start + 4) // 5) * 5
        if phase0_start < end_tok:
            anc_start = phase0_start
    return store.load_video_window(src_dir, root_entry, anc_start, end_tok - anc_start)


def _sanitize_root_id(root_id: str) -> str:
    cleaned = _SAFE_ID_RE.sub("_", str(root_id).strip()).strip("_")
    return (cleaned or "root")[:32]


_MODEL_IDENTITY_KEYS: tuple[str, ...] = (
    "checkpoint_path",
    "model_path",
    "unet_name",
    "ckpt_name",
    "model_name",
    "checkpoint_name",
    "source_path",
    "file_path",
    "filename",
    "model_id",
    "checkpoint_id",
)

_CACHED_INIT_KWARG_KEYS: tuple[str, ...] = _MODEL_IDENTITY_KEYS + (
    "ckpt_path",
    "unet_path",
    "path",
    "config_path",
)

_MODEL_FILE_EXTS: frozenset[str] = frozenset({
    ".safetensors",
    ".sft",
    ".ckpt",
    ".pt",
    ".pth",
    ".bin",
    ".gguf",
    ".yaml",
    ".yml",
    ".json",
})


def _extract_diffusion_model(model_or_dm) -> tuple[object | None, object | None, nn.Module | None]:
    """Return `(model_patcher_or_none, core_or_none, diffusion_model_or_none)`."""
    if model_or_dm is None:
        return None, None, None
    core = getattr(model_or_dm, "model", None)
    dm = getattr(core, "diffusion_model", None)
    if dm is not None:
        return model_or_dm, core, dm
    dm = getattr(model_or_dm, "diffusion_model", None)
    if dm is not None:
        return None, model_or_dm, dm
    return None, None, model_or_dm


def _json_safe_config(value, *, depth: int = 0):
    if depth > 4:
        return None
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return round(value, 8) if math.isfinite(value) else str(value)
    if isinstance(value, (list, tuple)):
        return [_json_safe_config(item, depth=depth + 1) for item in value[:64]]
    if isinstance(value, Mapping):
        out = {}
        for k in sorted(value.keys(), key=lambda item: str(item))[:64]:
            safe_v = _json_safe_config(value[k], depth=depth + 1)
            if safe_v is not None or value[k] is None:
                out[str(k)] = safe_v
        return out
    return None


def _append_identity_path(
    entries: list[list[object]],
    src_label: str,
    key: str,
    val: object,
    *,
    continuity_resolution,
) -> None:
    if isinstance(val, os.PathLike):
        val = os.fspath(val)
    if not isinstance(val, str):
        return
    cleaned = val.strip()
    if not cleaned:
        return
    if os.path.isfile(cleaned):
        norm_path = os.path.normcase(os.path.abspath(cleaned))
        fp = continuity_resolution.weight_fingerprint_for_path(cleaned)
        entries.append([src_label, key, norm_path, fp])
    else:
        entries.append([src_label, key, cleaned, None])


def _cached_patcher_init_entries(
    src_label: str,
    obj: object,
    *,
    continuity_resolution,
) -> list[list[object]]:
    """Extract concrete checkpoint/diffusion source paths from ComfyUI's ModelPatcher.cached_patcher_init."""
    init = getattr(obj, "cached_patcher_init", None)
    if not isinstance(init, (tuple, list)) or len(init) < 2:
        return []

    entries: list[list[object]] = []
    args = init[1]
    if isinstance(args, (str, os.PathLike)):
        _append_identity_path(
            entries,
            src_label,
            "cached_patcher_init.args[0]",
            args,
            continuity_resolution=continuity_resolution,
        )
    elif isinstance(args, (tuple, list)):
        for idx, arg in enumerate(args[:8]):
            if isinstance(arg, (str, os.PathLike)):
                raw = os.fspath(arg) if isinstance(arg, os.PathLike) else arg
                cleaned = raw.strip() if isinstance(raw, str) else ""
                if not cleaned:
                    continue
                if (
                    idx == 0
                    or os.path.isfile(cleaned)
                    or "/" in cleaned
                    or "\\" in cleaned
                    or os.path.splitext(cleaned)[1].lower() in _MODEL_FILE_EXTS
                ):
                    _append_identity_path(
                        entries,
                        src_label,
                        f"cached_patcher_init.args[{idx}]",
                        cleaned,
                        continuity_resolution=continuity_resolution,
                    )
            elif isinstance(arg, Mapping):
                for key in _MODEL_IDENTITY_KEYS:
                    if key in arg:
                        _append_identity_path(
                            entries,
                            src_label,
                            f"cached_patcher_init.args[{idx}].{key}",
                            arg.get(key),
                            continuity_resolution=continuity_resolution,
                        )

    if len(init) >= 3 and isinstance(init[2], Mapping):
        kwargs = init[2]
        for key in _CACHED_INIT_KWARG_KEYS:
            if key in kwargs:
                _append_identity_path(
                    entries,
                    src_label,
                    f"cached_patcher_init.kwargs.{key}",
                    kwargs.get(key),
                    continuity_resolution=continuity_resolution,
                )

    return entries


def _checkpoint_identity_entries(model_obj, core, diffusion_model) -> list[list[object]]:
    """Collect lightweight checkpoint identifiers and O(1) file fingerprints when paths exist."""
    from . import continuity_resolution

    entries: list[list[object]] = []
    if model_obj is not None:
        entries.extend(
            _cached_patcher_init_entries("model", model_obj, continuity_resolution=continuity_resolution)
        )
    current_patcher = getattr(core, "current_patcher", None) if core is not None else None
    if current_patcher is not None and current_patcher is not model_obj:
        entries.extend(
            _cached_patcher_init_entries(
                "current_patcher", current_patcher, continuity_resolution=continuity_resolution
            )
        )

    sources: list[tuple[str, object]] = [
        ("model", model_obj),
        ("model_options", getattr(model_obj, "model_options", None) if model_obj is not None else None),
        ("core", core),
        ("model_config", getattr(core, "model_config", None) if core is not None else None),
        ("diffusion_model", diffusion_model),
    ]
    for src_label, obj in sources:
        if obj is None:
            continue
        is_map = isinstance(obj, Mapping)
        for key in _MODEL_IDENTITY_KEYS:
            val = obj.get(key) if is_map else getattr(obj, key, None)
            _append_identity_path(entries, src_label, key, val, continuity_resolution=continuity_resolution)
    return entries


def _lightweight_weight_probe(resolved_targets: Mapping[str, tuple[nn.Module, int, int]]) -> list[list[object]]:
    """Sample <=16 scalar elements from at most 2 target linear layers (first & last) in O(1) time."""
    if not resolved_targets:
        return []
    items = list(resolved_targets.items())
    sample_items = [items[0]] if len(items) == 1 else [items[0], items[-1]]
    probes: list[list[object]] = []
    for layer_key, (mod, _in_dim, _out_dim) in sample_items:
        w = getattr(mod, "weight", None)
        if w is None or getattr(w, "is_meta", False) or getattr(getattr(w, "device", None), "type", None) == "meta":
            continue
        if not (hasattr(w, "detach") and hasattr(w, "reshape") and hasattr(w, "numel")):
            continue
        try:
            numel = int(w.numel())
            if numel <= 0:
                continue
            take = min(16, numel)
            flat = w.detach().reshape(-1)[:take]
            vals = flat.to(device="cpu", dtype=torch.float32).tolist()
            if isinstance(vals, (int, float)):
                vals = [vals]
            if isinstance(vals, list) and vals:
                packed = struct.pack(f"<{len(vals)}f", *(float(v) for v in vals)).hex()
                probes.append([layer_key, numel, packed])
        except Exception:
            continue
    return probes


def base_model_identity_key(
    model_or_dm,
    *,
    blocks: str | Sequence[int] = DEFAULT_BLOCKS,
    targets: str | Sequence[str] = "attn",
) -> str | None:
    """Compute a deterministic 16-hex-char identity key for a base diffusion model without hashing full weights.

    Returns ``None`` when neither checkpoint metadata nor readable target weights are available
    (for example, metadata-free models with ``meta`` or unreadable offloaded weights), signaling
    callers to avoid persistent cross-model cache reuse.
    """
    model_obj, core, diffusion_model = _extract_diffusion_model(model_or_dm)
    if diffusion_model is None:
        raise ValueError(f"{WHO}: model has no diffusion_model.")

    dm_blocks = getattr(diffusion_model, "blocks", None)
    num_layers = len(dm_blocks) if dm_blocks is not None and hasattr(dm_blocks, "__len__") else None
    patch_size = getattr(diffusion_model, "patch_size", None)
    if isinstance(patch_size, (list, tuple)):
        patch_size_norm: list[int] | None = [int(v) for v in patch_size if isinstance(v, int)]
    else:
        patch_size_norm = None

    final_layer = getattr(diffusion_model, "final_layer", None)
    pdd_steps_raw = getattr(final_layer, "pdd_steps", None) if final_layer is not None else None
    pdd_steps = int(pdd_steps_raw) if isinstance(pdd_steps_raw, int) and not isinstance(pdd_steps_raw, bool) else None

    unet_config_raw = getattr(getattr(core, "model_config", None), "unet_config", None) if core is not None else None
    unet_config = _json_safe_config(unet_config_raw) if isinstance(unet_config_raw, Mapping) else None

    def _opt_int(obj, attr: str) -> int | None:
        v = getattr(obj, attr, None)
        return int(v) if isinstance(v, int) and not isinstance(v, bool) else None

    arch = {
        "dm_class": f"{type(diffusion_model).__module__}.{type(diffusion_model).__qualname__}",
        "core_class": f"{type(core).__module__}.{type(core).__qualname__}" if core is not None else None,
        "num_layers": num_layers,
        "hidden_size": _opt_int(diffusion_model, "hidden_size"),
        "latents_dim": _opt_int(diffusion_model, "latents_dim"),
        "audio_latents_dim": _opt_int(diffusion_model, "audio_latents_dim"),
        "text_dim": _opt_int(diffusion_model, "text_dim"),
        "patch_size": patch_size_norm,
        "dtype": str(getattr(diffusion_model, "dtype", "")) or None,
        "pdd_steps": pdd_steps,
        "unet_config": unet_config,
    }

    target_sig: list[list[object]] = []
    weight_probes: list[list[object]] = []
    try:
        resolved = resolve_target_modules(diffusion_model, blocks, targets)
        for layer_key, (mod, in_dim, out_dim) in resolved.items():
            w = getattr(mod, "weight", None)
            w_dtype = str(getattr(w, "dtype", "")) if w is not None else ""
            target_sig.append([layer_key, int(in_dim), int(out_dim), w_dtype, type(mod).__qualname__])
        weight_probes = _lightweight_weight_probe(resolved)
    except ValueError:
        pass

    checkpoint_entries = _checkpoint_identity_entries(model_obj, core, diffusion_model)
    if not checkpoint_entries and not weight_probes:
        return None

    payload = {
        "v": 1,
        "arch": arch,
        "targets": target_sig,
        "checkpoint": checkpoint_entries,
        "probe": weight_probes,
    }
    material = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(material).hexdigest()[:16]


def validate_adapter_for_model(
    adapter: SceneLoRAAdapter,
    diffusion_model: nn.Module,
    *,
    expected_model_key: str | None = None,
    require_model_key: bool = False,
) -> tuple[bool, str | None]:
    """Validate that `adapter`'s model identity metadata and target layer shapes match `diffusion_model`."""
    if require_model_key and not expected_model_key:
        return False, "reliable model identity is unavailable for cached anchor validation"
    if expected_model_key:
        meta = adapter.metadata if isinstance(adapter.metadata, Mapping) else {}
        saved_key = meta.get("model_identity") or meta.get("model_key")
        if saved_key:
            if str(saved_key) != str(expected_model_key):
                return (
                    False,
                    f"model identity mismatch (adapter={saved_key!r}, model={expected_model_key!r})",
                )
        elif require_model_key:
            return False, "cached adapter is missing model_identity metadata"

    if not adapter.layers:
        return False, "adapter has no layers"

    for layer_key, (a_mat, b_mat) in adapter.layers.items():
        sub = _get_submodule(diffusion_model, layer_key)
        if sub is None:
            return False, f"target module {layer_key!r} not found in diffusion_model"
        dims = _linear_dims(sub)
        if dims is None:
            return False, f"target module {layer_key!r} is not a compatible linear layer"
        in_dim, out_dim = dims
        a_shape = getattr(a_mat, "shape", None)
        b_shape = getattr(b_mat, "shape", None)
        if (
            a_shape is None
            or b_shape is None
            or len(a_shape) != 2
            or len(b_shape) != 2
            or int(a_shape[1]) != in_dim
            or int(b_shape[0]) != out_dim
        ):
            return (
                False,
                f"layer shape mismatch for {layer_key!r}: adapter down={a_shape}, up={b_shape}, "
                f"model=({in_dim}, {out_dim})",
            )

    return True, None


def _config_spec(
    *,
    rank: int,
    alpha: float,
    steps: int,
    lr: float,
    weight_decay: float,
    blocks: str | Sequence[int],
    targets: str | Sequence[str],
    spatial_crop: int,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    sigma_range: tuple[float, float] = (DEFAULT_SIGMA_MIN, DEFAULT_SIGMA_MAX),
) -> dict:
    return {
        "method": METHOD,
        "rank": int(rank),
        "alpha": round(float(alpha), 6),
        "steps": int(steps),
        "lr": round(float(lr), 8),
        "weight_decay": round(float(weight_decay), 8),
        "blocks": list(parse_blocks(blocks)),
        "targets": list(normalize_targets(targets)),
        "spatial_crop": int(spatial_crop),
        "max_tokens": int(max_tokens),
        "sigma_range": [round(float(sigma_range[0]), 4), round(float(sigma_range[1]), 4)],
    }


def scene_anchor_path(
    seq_folder: str | os.PathLike,
    root_id: str,
    source_stamp: Sequence[int],
    *,
    rank: int = DEFAULT_RANK,
    alpha: float | None = None,
    steps: int = DEFAULT_STEPS,
    lr: float = DEFAULT_LR,
    weight_decay: float = DEFAULT_WEIGHT_DECAY,
    blocks: str | Sequence[int] = DEFAULT_BLOCKS,
    targets: str | Sequence[str] = "attn",
    spatial_crop: int = DEFAULT_SPATIAL_CROP,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    model_key: str | None = None,
) -> tuple[str, str]:
    """Return `(safetensors_path, stamp_tag)` under `<seq_folder>/scene_anchors/scene_<root_id>_<stamp>_r<rank>.safetensors`."""
    eff_alpha = float(rank if alpha is None else alpha)
    cfg = _config_spec(
        rank=rank,
        alpha=eff_alpha,
        steps=steps,
        lr=lr,
        weight_decay=weight_decay,
        blocks=blocks,
        targets=targets,
        spatial_crop=spatial_crop,
        max_tokens=max_tokens,
    )
    payload: dict[str, object] = {"stamp": list(source_stamp), "config": cfg}
    if model_key:
        payload["model_identity"] = str(model_key)
    material = json.dumps(payload, sort_keys=True).encode("utf-8")
    stamp_tag = hashlib.sha256(material).hexdigest()[:12]
    safe_id = _sanitize_root_id(root_id)
    filename = f"scene_{safe_id}_{stamp_tag}_r{int(rank)}.safetensors"
    return os.path.join(os.fspath(seq_folder), ANCHORS_DIR, filename), stamp_tag


def _parse_anchor_filename(filename: str) -> tuple[str, str, int] | None:
    """Parse `scene_<safe_id>_<12-hex-stamp>_r<rank>.safetensors` into `(safe_id, stamp_tag, rank)`."""
    match = _ANCHOR_FILENAME_RE.match(filename)
    if match is None:
        return None
    return match.group("root_id"), match.group("stamp"), int(match.group("rank"))


def _prune_old_anchors(anchors_dir: str, safe_id: str, keep_path: str) -> None:
    try:
        entries = [
            os.path.join(anchors_dir, name)
            for name in os.listdir(anchors_dir)
            if (parsed := _parse_anchor_filename(name)) is not None and parsed[0] == safe_id
        ]
    except OSError:
        return
    if len(entries) <= MAX_ANCHOR_FILES_PER_ROOT:
        return
    keep_norm = os.path.normcase(os.path.abspath(keep_path))
    others: list[tuple[float, str]] = []
    for p in entries:
        if os.path.normcase(os.path.abspath(p)) == keep_norm:
            continue
        try:
            others.append((os.path.getmtime(p), p))
        except OSError:
            continue
    if len(others) <= MAX_ANCHOR_FILES_PER_ROOT - 1:
        return
    others.sort(key=lambda item: item[0], reverse=True)
    for _, stale in others[MAX_ANCHOR_FILES_PER_ROOT - 1 :]:
        try:
            os.remove(stale)
        except OSError:
            pass


def _resolve_explicit_lora_path(raw_path: str) -> str:
    """Resolve and confine an explicit ``lora_path`` to a canonical ``.safetensors`` file inside allowed ComfyUI dirs."""
    from . import continuity_resolution

    return continuity_resolution.confine_explicit_lora_path(
        raw_path,
        who=WHO,
        anchors_dir=ANCHORS_DIR,
    )


def _fingerprint_scene_anchors(
    seq_folder: str | os.PathLike,
    root_id: str,
    *,
    rank: int,
    exact_path: str | None = None,
) -> list[list[str]]:
    """Return sorted `[filename, weight_fingerprint]` entries for existing scene anchor files on disk."""
    from . import disk_cache

    if exact_path:
        fp = disk_cache.weight_fingerprint_for_path(exact_path)
        return [[os.path.basename(exact_path), fp]] if fp is not None else []

    anchors_dir = os.path.join(os.fspath(seq_folder), ANCHORS_DIR)
    if not os.path.isdir(anchors_dir):
        return []
    safe_id = _sanitize_root_id(root_id)
    prefix = f"scene_{safe_id}_"
    suffix = f"_r{int(rank)}.safetensors"
    try:
        names = sorted(
            name
            for name in os.listdir(anchors_dir)
            if name.startswith(prefix) and name.endswith(suffix)
        )
    except OSError:
        return []
    out: list[list[str]] = []
    for name in names:
        fp = disk_cache.weight_fingerprint_for_path(os.path.join(anchors_dir, name))
        if fp is not None:
            out.append([name, fp])
    return out


def cache_descriptor(
    segment,
    *,
    strength: float = DEFAULT_STRENGTH,
    rank: int = DEFAULT_RANK,
    steps: int = DEFAULT_STEPS,
    lr: float = DEFAULT_LR,
    blocks: str = DEFAULT_BLOCKS,
    targets: str = "attn",
    spatial_crop: int = DEFAULT_SPATIAL_CROP,
    lora_path: str = "",
    model_key: str | None = None,
) -> dict | None:
    """Return a deterministic JSON-serializable descriptor for `H3C_DiskCache`, or `None` on passthrough."""
    if float(strength) == 0.0:
        return None
    if lora_path is not None and not isinstance(lora_path, str):
        raise ValueError(f"{WHO}: lora_path must be a string.")
    if isinstance(lora_path, str) and ("\x00" in lora_path or lora_path.strip()):
        from . import disk_cache

        clean_override = _resolve_explicit_lora_path(lora_path)
        fp = disk_cache.weight_fingerprint_for_path(clean_override)
        return {
            "method": METHOD,
            "lora_path": os.path.normcase(os.path.abspath(clean_override)),
            "file_stamp": fp,
            "strength": round(float(strength), 6),
        }
    if passthrough_reason(segment) is not None:
        return None
    _, stamp, _, root_id = _resolve_root_entry(segment)
    anchor_path, stamp_tag = scene_anchor_path(
        segment.sequence.folder,
        root_id,
        stamp,
        rank=rank,
        steps=steps,
        lr=lr,
        blocks=blocks,
        targets=targets,
        spatial_crop=spatial_crop,
        model_key=model_key,
    )
    anchor_files = _fingerprint_scene_anchors(
        segment.sequence.folder,
        root_id,
        rank=int(rank),
        exact_path=anchor_path if model_key else None,
    )
    desc: dict[str, object] = {
        "method": METHOD,
        "root_id": root_id,
        "stamp_tag": stamp_tag,
        "rank": int(rank),
        "strength": round(float(strength), 6),
    }
    if model_key:
        desc["model_identity"] = str(model_key)
    if anchor_files:
        desc["anchor_files"] = anchor_files
    return desc


def _try_load_valid_cached_anchor(
    cache_path: str,
    diffusion_model: nn.Module,
    model_key: str | None,
) -> SceneLoRAAdapter | None:
    """Load `cache_path` only if it exists, parses cleanly, and matches `diffusion_model` + `model_key`."""
    if not model_key or not os.path.isfile(cache_path):
        return None
    try:
        adapter = load_scene_lora(cache_path)
    except (OSError, ValueError, SafetensorError):
        return None
    ok, _reason = validate_adapter_for_model(
        adapter,
        diffusion_model,
        expected_model_key=model_key,
        require_model_key=True,
    )
    return adapter if ok else None


def _estimate_ttt_memory_required(
    diffusion_model: nn.Module,
    *,
    blocks: str | Sequence[int] = DEFAULT_BLOCKS,
    targets: str | Sequence[str] = "attn",
    rank: int = DEFAULT_RANK,
    spatial_crop: int = DEFAULT_SPATIAL_CROP,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> int:
    """Conservatively estimate GPU bytes needed for online TTT activations, LoRA weights, and AdamW states."""
    patch_size = getattr(diffusion_model, "patch_size", (1, 2, 2))
    try:
        pt, ph, pw = max(1, int(patch_size[0])), max(1, int(patch_size[1])), max(1, int(patch_size[2]))
    except (TypeError, ValueError, IndexError):
        pt, ph, pw = 1, 2, 2

    t_tokens = max(1, int(max_tokens)) if int(max_tokens) > 0 else 15
    if int(spatial_crop) > 0:
        crop_h = max(ph, (int(spatial_crop) // ph) * ph)
        crop_w = max(pw, (int(spatial_crop) // pw) * pw)
    else:
        crop_h, crop_w = max(ph, 48), max(pw, 80)
    n_tokens = max(1, t_tokens // pt) * max(1, crop_h // ph) * max(1, crop_w // pw)

    hidden = int(getattr(diffusion_model, "hidden_size", 0) or 3072)
    dm_blocks = getattr(diffusion_model, "blocks", None)
    total_blocks = len(dm_blocks) if (dm_blocks is not None and hasattr(dm_blocks, "__len__")) else 50

    adapted_blocks = 0
    min_block = total_blocks
    lora_elems = 0
    eff_rank = max(1, int(rank))
    try:
        resolved = resolve_target_modules(diffusion_model, blocks, targets)
        block_ids = {int(k.split(".")[1]) for k in resolved}
        adapted_blocks = len(block_ids)
        if block_ids:
            min_block = min(block_ids)
        lora_elems = sum(eff_rank * (in_d + out_d) for _mod, in_d, out_d in resolved.values())
    except Exception:
        try:
            block_ids = [b for b in parse_blocks(blocks) if 0 <= b < total_blocks]
        except Exception:
            block_ids = []
        adapted_blocks = max(1, len(block_ids))
        min_block = min(block_ids) if block_ids else max(0, total_blocks - adapted_blocks)
        n_targets = len(normalize_targets(targets)) if targets else 2
        lora_elems = adapted_blocks * n_targets * eff_rank * (4 * hidden)

    adapted_blocks = max(1, adapted_blocks)
    grad_blocks = max(adapted_blocks, total_blocks - min_block) if total_blocks > min_block else adapted_blocks
    act_bytes = n_tokens * hidden * (grad_blocks * 40 + adapted_blocks * 8)
    lora_bytes = lora_elems * 24
    workspace_bytes = min(256 * 1024 * 1024, max(4 * 1024 * 1024, hidden * 65536))
    return int(act_bytes + lora_bytes + workspace_bytes)


def get_or_adapt_scene_lora(
    model,
    segment,
    *,
    rank: int = DEFAULT_RANK,
    alpha: float | None = None,
    steps: int = DEFAULT_STEPS,
    lr: float = DEFAULT_LR,
    weight_decay: float = DEFAULT_WEIGHT_DECAY,
    blocks: str | Sequence[int] = DEFAULT_BLOCKS,
    targets: str | Sequence[str] = "attn",
    spatial_crop: int = DEFAULT_SPATIAL_CROP,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    seed: int = 0,
) -> tuple[SceneLoRAAdapter, str, bool]:
    """Load cached `.safetensors` Scene LoRA for `segment`'s active scene root, or train & persist it in `K` steps.

    Returns `(adapter, safetensors_path, was_cached)`.
    """
    from .nodes import sequence_read_lock

    core = getattr(model, "model", None)
    diffusion_model = getattr(core, "diffusion_model", None)
    if diffusion_model is None:
        raise ValueError(f"{WHO}: model has no diffusion_model.")

    seq_folder = getattr(getattr(segment, "sequence", None), "folder", None)
    eff_alpha = float(rank if alpha is None else alpha)
    model_key = base_model_identity_key(model, blocks=blocks, targets=targets)

    def _run_adaptation(x_root: torch.Tensor, root_entry: dict, root_meta: dict) -> SceneLoRAAdapter:
        cmm = None
        load_dev = getattr(model, "load_device", None)
        root_seed = int((root_entry.get("timeline") or {}).get("seed") or seed or 0)
        try:
            if load_dev is not None and getattr(load_dev, "type", "cpu") != "cpu":
                try:
                    import comfy.model_management as cmm  # type: ignore[import-not-found]
                    ttt_mem_required = _estimate_ttt_memory_required(
                        diffusion_model,
                        blocks=blocks,
                        targets=targets,
                        rank=rank,
                        spatial_crop=spatial_crop,
                        max_tokens=max_tokens,
                    )
                    cmm.load_models_gpu([model], memory_required=ttt_mem_required)
                except Exception:
                    cmm = None

            is_dynamic = bool(
                (callable(getattr(model, "is_dynamic", None)) and model.is_dynamic())
                or (
                    getattr(core, "current_patcher", None) is not None
                    and callable(getattr(core.current_patcher, "is_dynamic", None))
                    and core.current_patcher.is_dynamic()
                )
            )

            return adapt_scene_lora(
                diffusion_model,
                x_root,
                rank=rank,
                alpha=eff_alpha,
                steps=steps,
                lr=lr,
                weight_decay=weight_decay,
                blocks=blocks,
                targets=targets,
                spatial_crop=spatial_crop,
                max_tokens=max_tokens,
                seed=root_seed,
                latent_format=getattr(core, "latent_format", None),
                prefetch_dynamic_vbars=is_dynamic,
                compute_device=load_dev,
                metadata=root_meta,
            )
        finally:
            del x_root
            if cmm is not None and callable(getattr(cmm, "soft_empty_cache", None)):
                try:
                    cmm.soft_empty_cache()
                except Exception:
                    pass

    if model_key is None:
        # Reliable base-model identity is unavailable (metadata-free model with unreadable/meta weights).
        # Avoid persistent cross-model cache lookup or write; train an ephemeral in-memory adapter.
        with sequence_read_lock(seq_folder):
            root_entry, stamp, src_dir, root_id = _resolve_root_entry(segment)
            x_root = _load_clean_root_video(src_dir, root_entry)
        root_meta = {
            "root_id": root_id,
            "root_index": int(root_entry.get("index") or 1),
            "root_stem": root_entry.get("stem"),
            "root_created": root_entry.get("created"),
            "source_stamp": list(stamp),
        }
        adapter = _run_adaptation(x_root, root_entry, root_meta)
        return adapter, "", False

    def _compute_cache_key(folder: str, r_id: str, src_stamp: Sequence[int]) -> tuple[str, str]:
        return scene_anchor_path(
            folder,
            r_id,
            src_stamp,
            rank=rank,
            alpha=eff_alpha,
            steps=steps,
            lr=lr,
            weight_decay=weight_decay,
            blocks=blocks,
            targets=targets,
            spatial_crop=spatial_crop,
            max_tokens=max_tokens,
            model_key=model_key,
        )

    def _try_load_cached(path: str, r_id: str) -> SceneLoRAAdapter | None:
        with _anchor_root_lock(os.path.dirname(path), _sanitize_root_id(r_id)):
            return _try_load_valid_cached_anchor(path, diffusion_model, model_key)

    with sequence_read_lock(seq_folder):
        root_entry, stamp, src_dir, root_id = _resolve_root_entry(segment)
        seq_folder = segment.sequence.folder
    cache_path, stamp_tag = _compute_cache_key(seq_folder, root_id, stamp)

    while True:
        cached = _try_load_cached(cache_path, root_id)
        if cached is not None:
            return cached, cache_path, True

        with _anchor_lock(cache_path):
            cached = _try_load_cached(cache_path, root_id)
            if cached is not None:
                return cached, cache_path, True

            with sequence_read_lock(seq_folder):
                cur_entry, cur_stamp, cur_src_dir, cur_root_id = _resolve_root_entry(segment)
                cur_seq_folder = segment.sequence.folder
                cur_cache_path, cur_stamp_tag = _compute_cache_key(cur_seq_folder, cur_root_id, cur_stamp)
                if (
                    cur_stamp != stamp
                    or cur_root_id != root_id
                    or _normalize_anchor_lock_key(cur_cache_path) != _normalize_anchor_lock_key(cache_path)
                ):
                    root_entry, stamp, src_dir, root_id = cur_entry, cur_stamp, cur_src_dir, cur_root_id
                    seq_folder = cur_seq_folder
                    cache_path, stamp_tag = cur_cache_path, cur_stamp_tag
                    continue
                root_entry, stamp, src_dir, root_id = cur_entry, cur_stamp, cur_src_dir, cur_root_id
                stamp_tag = cur_stamp_tag
                x_root = _load_clean_root_video(src_dir, root_entry)

            root_meta = {
                "root_id": root_id,
                "root_index": int(root_entry.get("index") or 1),
                "root_stem": root_entry.get("stem"),
                "root_created": root_entry.get("created"),
                "source_stamp": list(stamp),
                "stamp_tag": stamp_tag,
                "model_identity": model_key,
            }
            adapter = _run_adaptation(x_root, root_entry, root_meta)
            anchors_dir = os.path.dirname(cache_path)
            safe_id = _sanitize_root_id(root_id)
            with _anchor_root_lock(anchors_dir, safe_id):
                save_scene_lora(adapter, cache_path)
                _prune_old_anchors(anchors_dir, safe_id, cache_path)
                # Warm in-memory cache with the freshly saved file stamp and return the CPU-backed adapter
                cached_adapter = load_scene_lora(cache_path)
            return cached_adapter, cache_path, False


from comfy_api.latest import io  # noqa: E402
from .nodes import CATEGORY, SegmentType  # noqa: E402


class H3C_SceneMemoryLoRA(io.ComfyNode):
    """ComfyUI node for fast test-time low-rank scene memory adaptation and multi-scene LoRA bank switching."""

    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_SceneMemoryLoRA",
            display_name=WHO,
            category=CATEGORY,
            description=(
                "Test-time low-rank scene memory adapter (TTT2Reel / Rectified-Flow LoRA bank). "
                "Compresses each scene root's clean rendered H3 latent into a tiny rank-r LoRA on mid-deep "
                "DiT blocks in 4-8 fast online AdamW steps, caches it under scene_anchors/ as a standard "
                "ComfyUI .safetensors LoRA, and automatically switches adapters across multi-scene timelines "
                "(Scene A -> Scene B -> Scene A) with zero extra context tokens and O(1) memory."
            ),
            inputs=[
                io.Model.Input("model"),
                SegmentType.Input(
                    "segment",
                    optional=True,
                    tooltip="From H3 Timeline or H3 Continue. Drives automatic multi-scene root resolution and LoRA bank switching.",
                ),
                io.Boolean.Input("enabled", default=True),
                io.Float.Input(
                    "strength",
                    default=DEFAULT_STRENGTH,
                    min=0.0,
                    max=MAX_STRENGTH,
                    step=0.05,
                    optional=True,
                    tooltip="Scene LoRA inference multiplier (default 0.85; 0.0 returns an unpatched clone with exact identity).",
                ),
                io.Int.Input(
                    "rank",
                    default=DEFAULT_RANK,
                    min=MIN_RANK,
                    max=MAX_RANK,
                    step=1,
                    optional=True,
                    tooltip="Low-rank adapter dimension r in [2..16] (default 4).",
                ),
                io.Int.Input(
                    "steps",
                    default=DEFAULT_STEPS,
                    min=MIN_STEPS,
                    max=MAX_STEPS,
                    step=1,
                    optional=True,
                    tooltip="Online Rectified-Flow AdamW adaptation steps K on a newly rendered scene root (default 6).",
                ),
                io.Float.Input(
                    "lr",
                    default=DEFAULT_LR,
                    min=1e-5,
                    max=0.1,
                    step=0.0005,
                    optional=True,
                    tooltip="Online AdamW learning rate for test-time scene adaptation (default 0.002).",
                ),
                io.String.Input(
                    "blocks",
                    default=DEFAULT_BLOCKS,
                    optional=True,
                    tooltip="Mid-deep H3 DiT transformer block numbers/ranges to adapt (default '24-44').",
                ),
                io.Combo.Input(
                    "targets",
                    options=list(TARGET_PRESETS.keys()),
                    default="attn",
                    optional=True,
                    tooltip="DiT linear projections to adapt: 'attn' (qkv_proj + out_proj), 'attn_mlp' (+ mlp.fc1/fc2), or 'qkv_only'.",
                ),
                io.Int.Input(
                    "spatial_crop",
                    default=DEFAULT_SPATIAL_CROP,
                    min=0,
                    max=256,
                    step=2,
                    optional=True,
                    tooltip="Latent spatial crop size (in latent cells, multiple of 2) during online TTT for fast O(1)-VRAM adaptation (default 24; 0 = full frame).",
                ),
                io.String.Input(
                    "lora_path",
                    default="",
                    optional=True,
                    tooltip="Optional path to load a pre-trained ComfyUI .safetensors Scene LoRA directly (leave blank for automatic Timeline scene-bank switching).",
                ),
            ],
            outputs=[
                io.Model.Output(display_name="model"),
                io.String.Output(display_name="lora_file"),
                io.String.Output(display_name="info"),
            ],
        )

    @classmethod
    def validate_inputs(
        cls,
        enabled=None,
        strength=None,
        rank=None,
        steps=None,
        lr=None,
        blocks=None,
        targets=None,
        spatial_crop=None,
        lora_path=None,
        **kwargs,
    ):
        from . import validation
        checks = [
            validation.validate_float_range(strength, label="strength", min_value=0.0, max_value=MAX_STRENGTH, node=WHO),
            validation.validate_int_range(rank, label="rank", min_value=MIN_RANK, max_value=MAX_RANK, node=WHO),
            validation.validate_int_range(steps, label="steps", min_value=MIN_STEPS, max_value=MAX_STEPS, node=WHO),
            validation.validate_float_range(lr, label="lr", min_value=1e-5, max_value=0.1, node=WHO),
            validation.validate_choice(targets, tuple(TARGET_PRESETS.keys()), label="targets", node=WHO),
            validation.validate_int_range(spatial_crop, label="spatial_crop", min_value=0, max_value=256, node=WHO),
        ]
        if blocks is not None:
            checks.append(validation.validate_callable(parse_blocks, blocks))
        if spatial_crop is not None and not isinstance(spatial_crop, bool) and isinstance(spatial_crop, int) and spatial_crop > 0 and spatial_crop % 2 != 0:
            checks.append(f"{WHO}: spatial_crop must be 0 or an even integer, got {spatial_crop}.")
        if lora_path is not None:
            if not isinstance(lora_path, str):
                checks.append(f"{WHO}: lora_path must be a string.")
            elif "\x00" in lora_path or lora_path.strip():
                checks.append(validation.validate_callable(_resolve_explicit_lora_path, lora_path))
        return validation.first_error(*checks)

    @classmethod
    def fingerprint_inputs(
        cls,
        enabled=True,
        strength=DEFAULT_STRENGTH,
        lora_path="",
        segment=None,
        model=None,
        rank=DEFAULT_RANK,
        steps=DEFAULT_STEPS,
        lr=DEFAULT_LR,
        blocks=DEFAULT_BLOCKS,
        targets="attn",
        spatial_crop=DEFAULT_SPATIAL_CROP,
        **kwargs,
    ):
        from . import continuity_resolution, disk_cache, validation

        base_fp = continuity_resolution.node_weights_fingerprint(
            "H3C_SceneMemoryLoRA",
            {
                "enabled": enabled,
                "strength": strength,
                "lora_path": lora_path,
            },
        )
        if base_fp != ("scene_lora", "online"):
            return base_fp

        def _compute_anchor_fp():
            if segment is None or passthrough_reason(segment) is not None:
                return base_fp
            _, stamp, _, root_id = _resolve_root_entry(segment)
            seq_folder = getattr(getattr(segment, "sequence", None), "folder", None)
            if not seq_folder:
                return base_fp
            eff_rank = int(rank) if rank is not None else DEFAULT_RANK
            eff_steps = int(steps) if steps is not None else DEFAULT_STEPS
            eff_lr = float(lr) if lr is not None else DEFAULT_LR
            eff_blocks = DEFAULT_BLOCKS if blocks is None else blocks
            eff_targets = "attn" if targets is None else targets
            eff_crop = int(spatial_crop) if spatial_crop is not None else DEFAULT_SPATIAL_CROP
            model_key: str | None = None
            if model is not None:
                model_key = base_model_identity_key(model, blocks=eff_blocks, targets=eff_targets)
                if model_key is None:
                    return float("nan")
            anchor_path, stamp_tag = scene_anchor_path(
                seq_folder,
                root_id,
                stamp,
                rank=eff_rank,
                steps=eff_steps,
                lr=eff_lr,
                blocks=eff_blocks,
                targets=eff_targets,
                spatial_crop=eff_crop,
                model_key=model_key,
            )
            if model_key is not None:
                fp = disk_cache.weight_fingerprint_for_path(anchor_path)
                return ("scene_lora", "online", root_id, model_key, stamp_tag, fp)
            anchor_fps = tuple(
                (name, fp)
                for name, fp in _fingerprint_scene_anchors(seq_folder, root_id, rank=eff_rank)
            )
            return ("scene_lora", "online", root_id, stamp_tag, anchor_fps)

        return validation.safe_fingerprint(_compute_anchor_fp)

    @classmethod
    def execute(
        cls,
        model,
        segment=None,
        enabled: bool = True,
        strength: float = DEFAULT_STRENGTH,
        rank: int = DEFAULT_RANK,
        steps: int = DEFAULT_STEPS,
        lr: float = DEFAULT_LR,
        blocks: str = DEFAULT_BLOCKS,
        targets: str = "attn",
        spatial_crop: int = DEFAULT_SPATIAL_CROP,
        lora_path: str = "",
    ):
        if not enabled:
            return io.NodeOutput(model.clone(), "", f"{WHO}: passed through. Disabled.")
        strength = float(strength)
        if not math.isfinite(strength) or not (0.0 <= strength <= MAX_STRENGTH):
            raise ValueError(f"{WHO}: strength must be between 0.0 and {MAX_STRENGTH:g}.")
        if strength == 0.0:
            return io.NodeOutput(model.clone(), "", f"{WHO}: passed through. Strength is 0.0 (exact identity).")

        if lora_path is not None and not isinstance(lora_path, str):
            raise ValueError(f"{WHO}: lora_path must be a string.")
        if isinstance(lora_path, str) and ("\x00" in lora_path or lora_path.strip()):
            resolved_path = _resolve_explicit_lora_path(lora_path)
            adapter = load_scene_lora(resolved_path)
            patched = patch_model_with_scene_lora(model, adapter, strength=strength)
            msg = (
                f"{WHO}: loaded external LoRA '{os.path.basename(resolved_path)}' "
                f"(rank {adapter.rank}, {len(adapter.layers)} layers, strength {strength:.2f})."
            )
            return io.NodeOutput(patched, os.path.abspath(resolved_path), msg)

        reason = passthrough_reason(segment)
        if reason is not None:
            return io.NodeOutput(model.clone(), "", f"{WHO}: passed through. {reason}")

        adapter, saved_path, was_cached = get_or_adapt_scene_lora(
            model,
            segment,
            rank=rank,
            steps=steps,
            lr=lr,
            blocks=blocks,
            targets=targets,
            spatial_crop=spatial_crop,
        )
        patched = patch_model_with_scene_lora(model, adapter, strength=strength)
        root_label = adapter.metadata.get("root_id") or adapter.metadata.get("root_index") or "root"
        n_blocks = len(adapter.metadata.get("blocks") or ())
        if was_cached:
            msg = (
                f"{WHO}: loaded cached scene_{_sanitize_root_id(str(root_label))} "
                f"(root {root_label}, rank {adapter.rank}, {n_blocks} blocks, strength {strength:.2f})."
            )
        else:
            init_l = adapter.metadata.get("initial_loss", 0.0)
            fin_l = adapter.metadata.get("final_loss", 0.0)
            msg = (
                f"{WHO}: adapted scene_{_sanitize_root_id(str(root_label))} in {int(steps)} steps "
                f"(loss {init_l:.4f} -> {fin_l:.4f}, rank {adapter.rank}, {n_blocks} blocks, strength {strength:.2f})."
            )
        return io.NodeOutput(patched, os.path.abspath(saved_path) if saved_path else "", msg)
