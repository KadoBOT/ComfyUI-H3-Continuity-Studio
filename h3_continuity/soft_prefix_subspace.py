"""CausVid / Self-Forcing / Diffusion-Forcing Asymmetric Soft-Prefix Uncertainty Conditioning
and Veda-Safe `double_block` Rank-r SVD Anchor Subspace Orthogonal Drift Damper for MiniMax H3.

Addresses exponential 15-50+ clip autoregressive error accumulation from two complementary angles:
1. **Asymmetric Soft-Prefix Uncertainty Conditioning** (`soft_prefix_schedule`,
   `build_soft_prefix_latent`, `restore_exact_carried_prefix`):
   Replaces uniform hard-frozen `denoise_mask = 0.0` across all carried prefix tokens with an
   opt-in monotone tail-ramped micro-uncertainty schedule (`0.0` on leading clean anchor tokens,
   ramping smoothly via raised cosine up to `soft_prefix_sigma <= 0.08` across the final `1..3`
   seam-adjacent prefix tokens, plus optional variance-preserving conditioning micro-regularization),
   while restoring bit-exact carried prefix tokens (`carryErr == 0.0`) after sampling.
2. **Veda-Safe `double_block` Rank-r SVD Anchor Subspace Orthogonal Drift Damper**
   (`SubspaceDriftDamper`, `apply_subspace_drift_damper`):
   Hooks selected mid-deep H3 DiT blocks (`patches_replace["dit"][("double_block", b)]`, 100%
   compatible with `VedaSparseAttention`), safely snapshots pre-block slices before `DiTBlock`'s
   in-place `_mod_gate` (`addcmul_`) mutation, captures a thin rank-r (`r = 16`, FP32) orthonormal
   anchor feature subspace `U_r` + channel mean/std envelope over clean anchor / `ref_img` / `cond`
   / unperturbed prefix hidden tokens, and softly damps high-frequency out-of-subspace residual
   spikes (`P_{U_r^perp} Delta h`) on generated video tokens while leaving in-subspace updates at
   100% full rank and preserving `:ctx_tok` bit-identically.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import torch
import torch.nn.functional as F

from .vram_guards import pause_malloc_graph as _pause_malloc_graph

WHO = "H3 Soft-Prefix & Subspace Damper"
METHOD = "h3c_soft_prefix_subspace"
SOFT_PREFIX_META_KEY = "_h3c_soft_prefix"
SOFT_PREFIX_CARRIED_KEY = "_h3c_soft_prefix_carried_video"

DEFAULT_SOFT_PREFIX_SIGMA = 0.0
MAX_SOFT_PREFIX_SIGMA = 0.08
DEFAULT_SOFT_PREFIX_TAIL_TOKENS = 3
MAX_SOFT_PREFIX_TAIL_TOKENS = 16

DEFAULT_SUBSPACE_RANK = 16
DEFAULT_SUBSPACE_DAMPING = 0.45
DEFAULT_SUBSPACE_LF_RATIO = 0.50
DEFAULT_SUBSPACE_ENVELOPE_SIGMA = 2.5
DEFAULT_SUBSPACE_BLOCKS = (24, 30, 36, 42, 47)
MAX_SUBSPACE_SAMPLE_TOKENS = 512


@dataclass(frozen=True)
class SoftPrefixConfig:
    """Immutable receipt describing an active monotone tail-ramped soft-prefix schedule."""

    sigma: float
    tail_tokens: int
    effective_tail_tokens: int
    prefix_tokens: int
    clean_anchor_tokens: int
    schedule: tuple[float, ...]
    tail_values: tuple[float, ...]
    micro_reg_noise: float = 0.0
    seed: int = 0


@dataclass(frozen=True)
class AnchorSubspace:
    """FP32 rank-r orthonormal feature subspace and per-channel envelope of clean anchor tokens."""

    basis: torch.Tensor          # [D, r_eff], float32, U_r^T U_r == I_{r_eff}
    mean: torch.Tensor           # [1, D], float32
    std: torch.Tensor            # [1, D], float32
    singular_values: torch.Tensor  # [r_eff], float32
    anchor_count: int

    @property
    def rank(self) -> int:
        return int(self.basis.shape[1])

    @property
    def dim(self) -> int:
        return int(self.basis.shape[0])


@dataclass
class SubspaceDamperReceipt:
    """Runtime telemetry for `SubspaceDriftDamper` and `apply_subspace_drift_damper`."""

    block_calls: int = 0
    subspace_builds: int = 0
    restored_samples: int = 0
    damped_blocks: set[int] = field(default_factory=set)
    captured_ranks: dict[int, int] = field(default_factory=dict)
    last_in_subspace_error: float = 0.0
    last_perp_ratio: float = 1.0

    def reset_run(self) -> None:
        self.block_calls = 0
        self.damped_blocks.clear()


@dataclass
class _ForwardMaskState:
    """Transient per-forward mask state captured by the `DIFFUSION_MODEL` wrapper."""

    active: bool = False
    sigma: float | None = None
    ctx_tok: int | None = None
    clean_ctx_tok: int | None = None
    end_tok: int = 0
    total_tokens: int | None = None
    run_epoch: int = 0


def validate_soft_prefix_params(
    soft_prefix_sigma: float = DEFAULT_SOFT_PREFIX_SIGMA,
    tail_tokens: int = DEFAULT_SOFT_PREFIX_TAIL_TOKENS,
    *,
    micro_reg_noise: float = 0.0,
    node: str = WHO,
) -> tuple[float, int, float]:
    """Validate and normalize `(soft_prefix_sigma, tail_tokens, micro_reg_noise)`."""
    if isinstance(soft_prefix_sigma, bool) or not isinstance(soft_prefix_sigma, (int, float)):
        raise ValueError(f"{node}: soft_prefix_sigma must be a float in [0.0, {MAX_SOFT_PREFIX_SIGMA:g}].")
    sigma = float(soft_prefix_sigma)
    if not math.isfinite(sigma) or not (0.0 <= sigma <= MAX_SOFT_PREFIX_SIGMA + 1e-9):
        raise ValueError(
            f"{node}: soft_prefix_sigma must be between 0.0 and {MAX_SOFT_PREFIX_SIGMA:g}, got {soft_prefix_sigma!r}."
        )
    sigma = min(MAX_SOFT_PREFIX_SIGMA, max(0.0, sigma))

    if isinstance(tail_tokens, bool) or not isinstance(tail_tokens, int):
        raise ValueError(f"{node}: soft_prefix_tail_tokens must be an integer >= 1, got {tail_tokens!r}.")
    if tail_tokens < 1 or tail_tokens > MAX_SOFT_PREFIX_TAIL_TOKENS:
        raise ValueError(
            f"{node}: soft_prefix_tail_tokens must be between 1 and {MAX_SOFT_PREFIX_TAIL_TOKENS}, got {tail_tokens}."
        )

    if isinstance(micro_reg_noise, bool) or not isinstance(micro_reg_noise, (int, float)):
        raise ValueError(f"{node}: micro_reg_noise must be a float in [0.0, {MAX_SOFT_PREFIX_SIGMA:g}].")
    reg = float(micro_reg_noise)
    if not math.isfinite(reg) or not (0.0 <= reg <= MAX_SOFT_PREFIX_SIGMA + 1e-9):
        raise ValueError(
            f"{node}: micro_reg_noise must be between 0.0 and {MAX_SOFT_PREFIX_SIGMA:g}, got {micro_reg_noise!r}."
        )
    reg = min(MAX_SOFT_PREFIX_SIGMA, max(0.0, reg))
    return sigma, int(tail_tokens), reg


def soft_prefix_schedule(
    prefix_tokens: int,
    soft_prefix_sigma: float = DEFAULT_SOFT_PREFIX_SIGMA,
    tail_tokens: int = DEFAULT_SOFT_PREFIX_TAIL_TOKENS,
    *,
    device: torch.device | str | None = None,
    dtype: torch.dtype = torch.float32,
    node: str = WHO,
) -> torch.Tensor:
    """Build a monotone tail-ramped uncertainty mask across `prefix_tokens` carried slots.

    Leading anchor slots remain strictly `0.0` (100% clean anchor tokens when `prefix_tokens > 1`),
    while the final `eff_tail = min(tail_tokens, prefix_tokens - 1)` boundary tokens ramp smoothly
    via raised cosine `0.5 * (1 - cos(pi * k / eff_tail)) * soft_prefix_sigma` (`k = 1..eff_tail`),
    reaching exact `soft_prefix_sigma` on the seam-adjacent token `prefix_tokens - 1`.
    """
    if isinstance(prefix_tokens, bool) or not isinstance(prefix_tokens, int) or prefix_tokens < 0:
        raise ValueError(f"{node}: prefix_tokens must be a non-negative integer, got {prefix_tokens!r}.")
    sigma, tail, _ = validate_soft_prefix_params(soft_prefix_sigma, tail_tokens, node=node)
    if prefix_tokens == 0:
        return torch.zeros((0,), device=device, dtype=dtype)
    sched = torch.zeros((prefix_tokens,), device=device, dtype=torch.float32)
    if sigma == 0.0:
        return sched.to(dtype=dtype)

    eff_tail = 1 if prefix_tokens == 1 else min(tail, prefix_tokens - 1)
    steps = torch.arange(1, eff_tail + 1, device=device, dtype=torch.float32) / float(eff_tail)
    ramp = 0.5 * (1.0 - torch.cos(math.pi * steps)) * sigma
    sched[prefix_tokens - eff_tail :] = ramp
    return sched.to(dtype=dtype)


def _apply_variance_preserving_micro_reg(
    clean_prefix: torch.Tensor,
    alpha_per_token: torch.Tensor,
    *,
    seed: int = 0,
) -> torch.Tensor:
    """Inject seeded variance-preserving micro-regularization noise on tail prefix slots (`alpha > 0`).

    For each channel `c` and token `t` with `alpha_t in (0, 0.08]`:
        z_tilde = mu + sqrt(1 - alpha_t^2) * (z - mu) + alpha_t * std * eps
    preserving exact per-(channel, token) spatial mean and second moment when spatial variance > 0.
    Tokens with `alpha_t == 0` remain bit-identical to `clean_prefix`.
    """
    ctx_tok = int(clean_prefix.shape[2])
    alpha = alpha_per_token.to(device=clean_prefix.device, dtype=torch.float32).reshape(ctx_tok)
    if not bool((alpha > 0.0).any()):
        return clean_prefix.clone()

    z_f = clean_prefix.to(torch.float32)
    mu = z_f.mean(dim=(-2, -1), keepdim=True)
    centered = z_f - mu
    std = centered.std(dim=(-2, -1), unbiased=False, keepdim=True)

    gen = torch.Generator("cpu").manual_seed((int(seed) * 1000003 + 0x5F3759DF) & 0x7FFFFFFF)
    eps = torch.randn(z_f.shape, generator=gen, dtype=torch.float32).to(z_f.device)
    # Center zero-mean and project orthogonally to `centered` over (H, W) so finite-sample
    # spatial mean AND spatial variance are preserved to FP32 machine precision (< 1e-6).
    eps = eps - eps.mean(dim=(-2, -1), keepdim=True)
    denom = centered.pow(2).sum(dim=(-2, -1), keepdim=True)
    proj = (eps * centered).sum(dim=(-2, -1), keepdim=True) / denom.clamp(min=1e-12)
    eps = torch.where(denom > 1e-10, eps - proj * centered, eps)
    eps = eps - eps.mean(dim=(-2, -1), keepdim=True)
    eps_std = eps.std(dim=(-2, -1), unbiased=False, keepdim=True).clamp(min=1e-6)
    eps = eps / eps_std

    eff_std = std.clamp(min=1e-4)
    a_view = alpha.view(1, 1, ctx_tok, 1, 1)
    keep = torch.sqrt((1.0 - a_view * a_view).clamp(min=0.0))
    perturbed = mu + keep * centered + (a_view * eff_std) * eps

    active = (alpha > 0.0).view(1, 1, ctx_tok, 1, 1).expand_as(z_f)
    out = torch.where(active, perturbed, z_f).to(dtype=clean_prefix.dtype)
    # Ensure leading alpha == 0 tokens stay strictly bit-identical in original dtype.
    zero_mask = (alpha == 0.0).nonzero(as_tuple=False).flatten().tolist()
    for idx in zero_mask:
        out[:, :, idx] = clean_prefix[:, :, idx]
    return out


def build_soft_prefix_latent(
    latent: dict,
    carried_video: torch.Tensor | None = None,
    *,
    prefix_tokens: int | None = None,
    soft_prefix_sigma: float = DEFAULT_SOFT_PREFIX_SIGMA,
    tail_tokens: int = DEFAULT_SOFT_PREFIX_TAIL_TOKENS,
    micro_reg_noise: float = 0.0,
    seed: int = 0,
    node: str = WHO,
) -> tuple[dict, SoftPrefixConfig | None]:
    """Apply CausVid / Diffusion-Forcing monotone tail-ramped soft-prefix conditioning to an H3 AV latent.

    When `soft_prefix_sigma == 0.0` and `micro_reg_noise == 0.0` (or when no prefix tokens are carried),
    returns `(latent, None)` as an exact zero-overhead pass-through without mutating caller state.
    """
    import comfy.nested_tensor
    from . import latents

    sigma, tail, reg = validate_soft_prefix_params(
        soft_prefix_sigma, tail_tokens, micro_reg_noise=micro_reg_noise, node=node
    )
    if sigma == 0.0 and reg == 0.0:
        return latent, None

    if carried_video is not None:
        if not torch.is_tensor(carried_video) or carried_video.ndim != 5 or carried_video.shape[1] != 24:
            raise ValueError(f"{node}: carried_video must be a 5D H3 video latent [B, 24, T, H, W].")
        ctx_tok = int(carried_video.shape[2])
    elif prefix_tokens is not None:
        if isinstance(prefix_tokens, bool) or not isinstance(prefix_tokens, int) or prefix_tokens < 0:
            raise ValueError(f"{node}: prefix_tokens must be a non-negative integer, got {prefix_tokens!r}.")
        ctx_tok = int(prefix_tokens)
    else:
        return latent, None

    if ctx_tok == 0:
        return latent, None

    video, audio = latents.split_h3_latent(latent, node)
    total_tok = int(video.shape[2])
    if ctx_tok >= total_tok:
        raise ValueError(
            f"{node}: carried prefix ({ctx_tok} tokens) must be shorter than total video ({total_tok} tokens)."
        )

    masks = latent.get("noise_mask")
    if masks is not None and getattr(masks, "is_nested", False) and len(masks.tensors) == 2:
        video_mask = masks.tensors[0].clone()
        audio_mask = masks.tensors[1].clone()
    else:
        video_mask = torch.ones((1, 1) + tuple(video.shape[2:]), device=video.device, dtype=torch.float32)
        video_mask[:, :, :ctx_tok] = 0.0
        audio_mask = torch.ones((1, 1) + tuple(audio.shape[2:]), device=audio.device, dtype=torch.float32)

    eff_sigma = sigma if sigma > 0.0 else reg
    sched = soft_prefix_schedule(
        ctx_tok, eff_sigma, tail, device=video.device, dtype=torch.float32, node=node
    )

    video_out = video.clone()
    if carried_video is not None:
        base_prefix = carried_video[:1].to(device=video.device, dtype=video.dtype)
    else:
        base_prefix = video_out[:1, :, :ctx_tok]

    if sigma > 0.0:
        mask_sched = soft_prefix_schedule(
            ctx_tok, sigma, tail, device=video_mask.device, dtype=video_mask.dtype, node=node
        )
        video_mask[:, :, :ctx_tok] = mask_sched.view(1, 1, ctx_tok, 1, 1).expand_as(video_mask[:, :, :ctx_tok])
    else:
        mask_sched = torch.zeros((ctx_tok,), device=video_mask.device, dtype=torch.float32)

    if reg > 0.0:
        reg_sched = soft_prefix_schedule(
            ctx_tok, reg, tail, device=video.device, dtype=torch.float32, node=node
        )
        video_out[:, :, :ctx_tok] = _apply_variance_preserving_micro_reg(base_prefix, reg_sched, seed=seed)
    elif carried_video is not None:
        video_out[:, :, :ctx_tok] = base_prefix

    eff_tail = 1 if ctx_tok == 1 else min(tail, ctx_tok - 1)
    clean_anchor_tok = ctx_tok - eff_tail
    sched_list = tuple(float(v) for v in (mask_sched if sigma > 0.0 else sched).detach().cpu().tolist())
    cfg = SoftPrefixConfig(
        sigma=sigma,
        tail_tokens=tail,
        effective_tail_tokens=eff_tail,
        prefix_tokens=ctx_tok,
        clean_anchor_tokens=clean_anchor_tok,
        schedule=sched_list,
        tail_values=sched_list[ctx_tok - eff_tail :],
        micro_reg_noise=reg,
        seed=int(seed),
    )

    out = dict(latent)
    out["samples"] = comfy.nested_tensor.NestedTensor((video_out, audio.clone()))
    out["noise_mask"] = comfy.nested_tensor.NestedTensor((video_mask, audio_mask))
    out[SOFT_PREFIX_META_KEY] = cfg
    out[SOFT_PREFIX_CARRIED_KEY] = base_prefix.detach().cpu().clone()
    return out, cfg


def restore_exact_carried_prefix(
    latent_or_samples,
    carried_video: torch.Tensor | None,
    carried_audio: torch.Tensor | None = None,
    *,
    audio_start: int = 0,
    ending_video: torch.Tensor | None = None,
    ending_audio: torch.Tensor | None = None,
    latent_shapes: Sequence[Sequence[int]] | None = None,
    core=None,
    internal: bool = False,
):
    """Restore bit-exact carried prefix (and optional audio / ending) slots after sampling (`carryErr == 0.0`).

    Accepts a ComfyUI latent `dict`, a `NestedTensor((video, audio))`, or a packed 2-stream sampler tensor
    (when `latent_shapes` is supplied). Never mutates caller tensors in place.
    """
    import comfy.nested_tensor
    from . import timing

    if (
        carried_video is None
        and carried_audio is None
        and ending_video is None
        and ending_audio is None
    ):
        return latent_or_samples

    is_dict = isinstance(latent_or_samples, dict)
    raw = latent_or_samples["samples"] if is_dict else latent_or_samples
    is_nested = bool(getattr(raw, "is_nested", False))

    if is_nested:
        parts = list(raw.tensors)
    else:
        if latent_shapes is None or len(latent_shapes) < 2:
            raise ValueError(f"{WHO}: packed sampler tensor requires latent_shapes to unpack AV streams.")
        import comfy.utils
        parts = list(comfy.utils.unpack_latents(raw, latent_shapes))

    if len(parts) < 2:
        raise ValueError(f"{WHO}: expected a 2-stream MiniMax H3 audio+video latent.")

    video = parts[0].clone()
    audio = parts[1].clone()

    def _convert(src: torch.Tensor, target: torch.Tensor, *, is_audio: bool = False) -> torch.Tensor:
        t = src
        if internal and core is not None:
            t = core.latent_format.process_in(t)
            if is_audio and hasattr(core, "audio_scale"):
                t = t * core.audio_scale()
        return t.to(device=target.device, dtype=target.dtype)

    if carried_video is not None:
        c_tok = int(carried_video.shape[2])
        if c_tok > video.shape[2] or tuple(carried_video.shape[3:]) != tuple(video.shape[3:]):
            raise ValueError(
                f"{WHO}: carried_video shape {tuple(carried_video.shape)} incompatible with output {tuple(video.shape)}."
            )
        src_v = _convert(carried_video[:1], video)
        video[:, :, :c_tok] = src_v.expand(video.shape[0], -1, -1, -1, -1)

    if ending_video is not None:
        e_tok = int(ending_video.shape[2])
        if e_tok > video.shape[2] or tuple(ending_video.shape[3:]) != tuple(video.shape[3:]):
            raise ValueError(
                f"{WHO}: ending_video shape {tuple(ending_video.shape)} incompatible with output {tuple(video.shape)}."
            )
        src_ev = _convert(ending_video[:1], video)
        video[:, :, -e_tok:] = src_ev.expand(video.shape[0], -1, -1, -1, -1)

    if carried_audio is not None:
        ticks = int(carried_audio.shape[-1])
        a0 = max(0, int(audio_start))
        if a0 + ticks > audio.shape[-1]:
            raise ValueError(
                f"{WHO}: carried_audio span [{a0}:{a0 + ticks}] exceeds output audio ticks ({audio.shape[-1]})."
            )
        src_a = _convert(carried_audio[:1], audio, is_audio=True)
        audio[..., a0 : a0 + ticks] = src_a.expand(audio.shape[0], -1, -1, -1)

    if ending_audio is not None and ending_video is not None:
        e_ticks = int(ending_audio.shape[-1])
        total_frames = timing.frames_for_tokens(int(video.shape[2]))
        end_frames = timing.frames_for_tokens(int(ending_video.shape[2]))
        ea0 = timing.audio_tail_start(total_frames, int(audio.shape[-1]), end_frames)
        if ea0 + e_ticks <= audio.shape[-1]:
            src_ea = _convert(ending_audio[:1], audio, is_audio=True)
            audio[..., ea0 : ea0 + e_ticks] = src_ea.expand(audio.shape[0], -1, -1, -1)

    nested_out = comfy.nested_tensor.NestedTensor((video, audio, *parts[2:]))
    if is_dict:
        out_dict = dict(latent_or_samples)
        out_dict["samples"] = nested_out
        return out_dict
    if is_nested:
        return nested_out
    import comfy.utils
    return comfy.utils.pack_latents(nested_out.tensors)[0]


def parse_subspace_blocks(blocks: str | Iterable[int] | None, *, max_blocks: int | None = None) -> tuple[int, ...]:
    """Parse a comma/semicolon/range block spec or integer iterable into sorted block indices."""
    if blocks is None:
        if max_blocks is not None and 0 < max_blocks < 48:
            start = max(0, max_blocks // 2)
            return tuple(range(start, max_blocks))
        raw_indices = list(DEFAULT_SUBSPACE_BLOCKS)
    elif isinstance(blocks, str):
        text = blocks.strip()
        if not text:
            return ()
        raw_indices = []
        for token in text.replace(";", ",").split(","):
            part = token.strip()
            if not part:
                continue
            if "-" in part:
                pieces = [p.strip() for p in part.split("-")]
                if len(pieces) != 2 or not pieces[0].isdigit() or not pieces[1].isdigit():
                    raise ValueError(f"{WHO}: invalid subspace block range {part!r}.")
                lo, hi = int(pieces[0]), int(pieces[1])
                if lo > hi:
                    lo, hi = hi, lo
                raw_indices.extend(range(lo, hi + 1))
            else:
                if not part.isdigit():
                    raise ValueError(f"{WHO}: invalid subspace block index {part!r}.")
                raw_indices.append(int(part))
    else:
        raw_indices = []
        for item in blocks:
            if isinstance(item, bool) or not isinstance(item, int) or item < 0:
                raise ValueError(f"{WHO}: subspace block indices must be non-negative integers, got {item!r}.")
            raw_indices.append(int(item))

    unique = sorted(set(raw_indices))
    if max_blocks is not None:
        unique = [b for b in unique if 0 <= b < max_blocks]
    return tuple(unique)


def _deterministic_subsample_rows(tokens_2d: torch.Tensor, max_rows: int) -> torch.Tensor:
    """Deterministically subsample `[N, D]` anchor tokens uniformly when `N > max_rows`."""
    n = int(tokens_2d.shape[0])
    if max_rows <= 0 or n <= max_rows:
        return tokens_2d
    idx = torch.linspace(0, n - 1, steps=max_rows, device=tokens_2d.device, dtype=torch.float64).round().long()
    return tokens_2d.index_select(0, idx)


def compute_anchor_subspace(
    anchor_tokens: torch.Tensor,
    rank: int = DEFAULT_SUBSPACE_RANK,
    *,
    max_sample_tokens: int = MAX_SUBSPACE_SAMPLE_TOKENS,
    eps: float = 1e-6,
) -> AnchorSubspace | None:
    """Compute an FP32 thin rank-r orthonormal feature subspace `U_r` + channel mean/std envelope.

    Uses exact `torch.linalg.svd` on small token sets (`min(N_s, D) <= 128`) and deterministic
    2-step subspace power iteration + QR + thin SVD when both `N_s` and `D` are large (e.g. 5376-dim H3),
    always concluding with reduced QR re-orthonormalization so `||U_r^T U_r - I||_max < 1e-5`.
    """
    if anchor_tokens is None or not torch.is_tensor(anchor_tokens) or anchor_tokens.numel() == 0:
        return None
    if isinstance(rank, bool) or not isinstance(rank, int) or rank < 1:
        raise ValueError(f"{WHO}: rank must be a positive integer, got {rank!r}.")

    x = anchor_tokens.detach().reshape(-1, int(anchor_tokens.shape[-1])).to(torch.float32)
    n_total, d_dim = int(x.shape[0]), int(x.shape[1])
    if n_total < 1 or d_dim < 1:
        return None
    if not bool(torch.isfinite(x).all()):
        return None

    mean = x.mean(dim=0, keepdim=True)
    x_sub = _deterministic_subsample_rows(x, int(max_sample_tokens))
    xc = x_sub - mean
    if int(x_sub.shape[0]) > 1:
        std = xc.std(dim=0, unbiased=True, keepdim=True).clamp(min=eps)
    else:
        std = x_sub.abs().clamp(min=1e-3)

    # Augment centered variations with normalized mean direction so DC anchor alignment is inside span(U_r)
    # and single-token anchors (N == 1, xc == 0) still yield a well-defined rank-1 unit basis.
    mean_norm = float(mean.norm().item())
    if mean_norm > eps:
        mean_row = mean * (math.sqrt(max(1.0, float(xc.shape[0]))) / max(mean_norm, eps))
        work = torch.cat([xc, mean_row], dim=0) if float(xc.norm().item()) > eps else mean_row
    else:
        if float(xc.norm().item()) <= eps:
            return None
        work = xc

    n_work = int(work.shape[0])
    target_r = min(int(rank), n_work, d_dim)
    if target_r < 1:
        return None

    if min(n_work, d_dim) <= 128 or target_r >= min(n_work, d_dim) - 4:
        _, s_vals, vh = torch.linalg.svd(work, full_matrices=False)
        s_top = float(s_vals[0].item()) if s_vals.numel() > 0 else 0.0
        if s_top <= eps:
            return None
        keep_mask = s_vals[:target_r] > (s_top * 1e-6)
        r_eff = max(1, int(keep_mask.sum().item()))
        u_raw = vh[:r_eff].transpose(0, 1).contiguous()  # [D, r_eff]
        sing = s_vals[:r_eff].contiguous()
    else:
        # Deterministic trigonometric sketch + 2 power-iteration steps + QR + exact small SVD
        q_dim = min(target_r + 8, n_work, d_dim)
        # Build deterministic orthogonal-like sketch Omega in R^{D x q_dim} without touching global RNG
        d_idx = torch.arange(d_dim, device=work.device, dtype=torch.float32).unsqueeze(1)
        k_idx = torch.arange(1, q_dim + 1, device=work.device, dtype=torch.float32).unsqueeze(0)
        omega = torch.cos((d_idx + 0.5) * (k_idx * (math.pi / float(max(d_dim, q_dim + 1)))))
        y = work.transpose(0, 1) @ (work @ omega)  # [D, q_dim]
        q_mat, _ = torch.linalg.qr(y, mode="reduced")
        # One extra power step for tight spectral separation
        y2 = work.transpose(0, 1) @ (work @ q_mat)
        q_mat, _ = torch.linalg.qr(y2, mode="reduced")
        b_small = work @ q_mat  # [N_work, q_dim]
        _, s_vals, vh_small = torch.linalg.svd(b_small, full_matrices=False)
        s_top = float(s_vals[0].item()) if s_vals.numel() > 0 else 0.0
        if s_top <= eps:
            return None
        r_cap = min(target_r, int(s_vals.numel()))
        keep_mask = s_vals[:r_cap] > (s_top * 1e-6)
        r_eff = max(1, int(keep_mask.sum().item()))
        u_raw = q_mat @ vh_small[:r_eff].transpose(0, 1)  # [D, r_eff]
        sing = s_vals[:r_eff].contiguous()

    # Final FP32 reduced QR guarantees machine-precision column orthonormality U_r^T U_r == I_{r_eff}
    u_ortho, _ = torch.linalg.qr(u_raw, mode="reduced")
    return AnchorSubspace(
        basis=u_ortho.contiguous(),
        mean=mean.contiguous(),
        std=std.contiguous(),
        singular_values=sing,
        anchor_count=n_total,
    )


def project_subspace_residual(
    delta_h: torch.Tensor,
    subspace: AnchorSubspace,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Decompose `delta_h` `[..., D]` into `(delta_parallel, delta_perp)` in FP32.

    Guarantees `delta_h.float() == delta_parallel + delta_perp` and `U_r^T @ delta_perp.T == 0`.
    """
    orig_shape = delta_h.shape
    d_dim = int(orig_shape[-1])
    if d_dim != subspace.dim:
        raise ValueError(f"{WHO}: residual dim {d_dim} != subspace dim {subspace.dim}.")
    flat = delta_h.to(torch.float32).reshape(-1, d_dim)
    u_r = subspace.basis.to(device=flat.device, dtype=torch.float32)  # [D, r]
    coords = flat @ u_r          # [M, r]
    parallel = coords @ u_r.T    # [M, D]
    perp = flat - parallel       # [M, D]
    return parallel.reshape(orig_shape), perp.reshape(orig_shape)


def _damp_orthogonal_residual_with_parts(
    delta_h: torch.Tensor,
    subspace: AnchorSubspace,
    *,
    damping: float = DEFAULT_SUBSPACE_DAMPING,
    hp: int | None = None,
    wp: int | None = None,
    lf_ratio: float = DEFAULT_SUBSPACE_LF_RATIO,
    envelope_sigma: float = DEFAULT_SUBSPACE_ENVELOPE_SIGMA,
    h_in_gen: torch.Tensor | None = None,
) -> tuple[torch.Tensor, torch.Tensor | None, torch.Tensor | None]:
    """Internal helper returning `(delta_damped, perp, damped_perp)` in FP32."""
    damp = float(damping)
    if not math.isfinite(damp) or not (0.0 <= damp <= 1.0):
        raise ValueError(f"{WHO}: damping must be between 0.0 and 1.0, got {damping!r}.")
    if damp == 0.0:
        return delta_h.to(torch.float32), None, None

    lf_r = max(0.0, min(1.0, float(lf_ratio)))
    env_k = max(0.5, float(envelope_sigma))

    orig_shape = delta_h.shape
    d_dim = int(orig_shape[-1])
    flat = delta_h.to(torch.float32).reshape(-1, d_dim)
    m_tokens = int(flat.shape[0])
    if m_tokens == 0:
        return flat.reshape(orig_shape), None, None

    parallel, perp = project_subspace_residual(flat, subspace)

    # Compute per-token standardized out-of-subspace spike gate against anchor mean/std envelope.
    anc_mean = subspace.mean.to(device=flat.device, dtype=torch.float32)
    anc_std = subspace.std.to(device=flat.device, dtype=torch.float32).clamp(min=1e-5)
    u_r = subspace.basis.to(device=flat.device, dtype=torch.float32)

    if h_in_gen is not None and h_in_gen.numel() == flat.numel():
        cand = h_in_gen.to(torch.float32).reshape(m_tokens, d_dim) + flat - anc_mean
        cand_perp = cand - (cand @ u_r) @ u_r.T
        z_rms = (cand_perp / anc_std).pow(2).mean(dim=-1, keepdim=True).sqrt()
    else:
        z_rms = (perp / anc_std).pow(2).mean(dim=-1, keepdim=True).sqrt()

    # Smooth soft-knee spike boost in [0, 1] when standardized orthogonal energy exceeds envelope_sigma.
    excess = (z_rms - env_k).clamp(min=0.0)
    spike_boost = excess / (excess + env_k)  # [M, 1] in [0, 1)

    hf_alpha = (damp + (min(0.95, max(damp, 1.35 * damp)) - damp) * spike_boost).clamp(0.0, 0.98)
    lf_base = damp * lf_r
    lf_alpha = (lf_base + (damp - lf_base) * spike_boost).clamp(0.0, 0.98)

    frame_tokens = (int(hp) * int(wp)) if (hp is not None and wp is not None) else 0
    if hp is not None and wp is not None and hp >= 2 and wp >= 2 and frame_tokens > 0 and m_tokens % frame_tokens == 0:
        t_gen = m_tokens // frame_tokens
        grid_perp = perp.reshape(t_gen, int(hp), int(wp), d_dim).permute(0, 3, 1, 2).contiguous()
        smooth = F.avg_pool2d(F.pad(grid_perp, (1, 1, 1, 1), mode="replicate"), kernel_size=3, stride=1)
        perp_lf = smooth.permute(0, 2, 3, 1).reshape(m_tokens, d_dim)
        perp_hf = perp - perp_lf
        damped_perp = (1.0 - lf_alpha) * perp_lf + (1.0 - hf_alpha) * perp_hf
    else:
        damped_perp = (1.0 - hf_alpha) * perp

    return (parallel + damped_perp).reshape(orig_shape), perp, damped_perp


def damp_orthogonal_residual(
    delta_h: torch.Tensor,
    subspace: AnchorSubspace,
    *,
    damping: float = DEFAULT_SUBSPACE_DAMPING,
    hp: int | None = None,
    wp: int | None = None,
    lf_ratio: float = DEFAULT_SUBSPACE_LF_RATIO,
    envelope_sigma: float = DEFAULT_SUBSPACE_ENVELOPE_SIGMA,
    h_in_gen: torch.Tensor | None = None,
) -> torch.Tensor:
    """Softly damp out-of-subspace residual spikes `P_{U_r^perp} delta_h` in FP32.

    - Leaves `P_{U_r} delta_h` at 100% full rank (`(delta_damped - delta_h) @ U_r == 0` to machine precision).
    - When spatial grid `(hp, wp)` (`hp >= 2, wp >= 2`) divides `M`, separates `delta_perp` into
      3x3 spatial low-frequency (`LF`) and high-frequency (`HF`) bands. Because the 3x3 spatial average
      uses channel-uniform scalar weights across `(h, w)`, both `LF` and `HF` remain strictly inside
      `U_r^perp` (`LF @ U_r == 0` and `HF @ U_r == 0`)!
    - Boosts per-token scalar damping toward `min(0.95, 1.35 * damping)` on tokens whose standardized
      out-of-subspace deviation exceeds `envelope_sigma * subspace.std` (keeping a per-token scalar
      multiplier so orthogonality to `U_r` stays exact).
    """
    delta_damped, _, _ = _damp_orthogonal_residual_with_parts(
        delta_h,
        subspace,
        damping=damping,
        hp=hp,
        wp=wp,
        lf_ratio=lf_ratio,
        envelope_sigma=envelope_sigma,
        h_in_gen=h_in_gen,
    )
    return delta_damped


def _infer_video_spans_from_mod_segments(
    mod_segments,
    va: int,
    vb: int,
    latent_t: int,
    frame_tokens: int,
) -> tuple[int, int, int]:
    """Infer `(ctx_tok, clean_ctx_tok, end_tok)` from `MiniMaxH3Model` `mod_segments` when available."""
    if not mod_segments or frame_tokens <= 0 or latent_t <= 0:
        return 0, 0, 0
    video_mod = next((seg for seg in mod_segments if seg[0] == va and seg[1] == vb), None)
    if video_mod is None:
        return 0, 0, 0
    row_spec = video_mod[2]
    if not torch.is_tensor(row_spec) or row_spec.numel() != latent_t * frame_tokens:
        return 0, 0, 0

    rows = row_spec.detach().reshape(latent_t, frame_tokens)
    min_row = int(rows.min().item())
    max_row = int(rows.max().item())
    if min_row == max_row:
        return 0, 0, 0

    # Generated tokens (m == 1.0) have minimum t = 1 - sigma_v -> minimum mod_row index.
    is_held_frame = (rows > min_row).all(dim=1).tolist()
    is_clean_frame = (rows == max_row).all(dim=1).tolist()

    ctx_tok = 0
    while ctx_tok < latent_t and is_held_frame[ctx_tok]:
        ctx_tok += 1

    clean_ctx_tok = 0
    while clean_ctx_tok < ctx_tok and is_clean_frame[clean_ctx_tok]:
        clean_ctx_tok += 1

    end_tok = 0
    idx = latent_t - 1
    while idx >= ctx_tok and is_held_frame[idx]:
        end_tok += 1
        idx -= 1

    return ctx_tok, clean_ctx_tok, end_tok


def _anchor_probe(tokens_2d: torch.Tensor) -> tuple[int, int, float, float, float]:
    """Fast O(1) probe fingerprint detecting whether anchor inputs changed across standalone forward calls."""
    n, d = int(tokens_2d.shape[0]), int(tokens_2d.shape[1])
    probe = torch.stack(
        (tokens_2d[0, 0], tokens_2d[n // 2, d // 2], tokens_2d[-1, -1])
    ).detach().float().cpu().tolist()
    return (n, d, round(float(probe[0]), 5), round(float(probe[1]), 5), round(float(probe[2]), 5))


def _validate_context_window_indices(context_window, window_t: int) -> list[int] | None:
    """Return validated global frame indices `[gp_0, ...]`, or `None` if `context_window` is invalid."""
    if getattr(context_window, "causal_anchor_index", None) is not None:
        return None
    idx_list = getattr(context_window, "index_list", None)
    if not isinstance(idx_list, (list, tuple)) or len(idx_list) != int(window_t):
        return None
    indices: list[int] = []
    for global_idx in idx_list:
        if not isinstance(global_idx, int) or isinstance(global_idx, bool) or global_idx < 0:
            return None
        indices.append(global_idx)
    return indices


def _frames_to_token_ranges(frame_indices: Sequence[int], va: int, frame_tokens: int) -> list[tuple[int, int]]:
    """Coalesce sorted local frame indices into contiguous token row ranges `(start, end)`."""
    if not frame_indices:
        return []
    ranges: list[tuple[int, int]] = []
    run_start = int(frame_indices[0])
    run_prev = run_start
    for lp_raw in frame_indices[1:]:
        lp = int(lp_raw)
        if lp == run_prev + 1:
            run_prev = lp
        else:
            ranges.append((va + run_start * frame_tokens, va + (run_prev + 1) * frame_tokens))
            run_start = lp
            run_prev = lp
    ranges.append((va + run_start * frame_tokens, va + (run_prev + 1) * frame_tokens))
    return ranges


class SubspaceDriftDamper:
    """Veda-safe `patches_replace["dit"][("double_block", b)]` rank-r SVD orthogonal drift damper.

    CRITICAL IN-PLACE SAFETY (`#82`):
    Real `MiniMaxH3Model` `DiTBlock.forward` (`_mod_gate`) mutates `args["img"]` in place via
    `x[a:b].addcmul_(...)`. This hook ALWAYS clones pre-block generated slices BEFORE
    invoking `previous` / `original_block`, so `delta_gen = gen_out - gen_in` is exact
    and non-zero, and held prefix / ending / `ref_img` / `cond` / `audio` / `text` remain bit-identical.
    """

    _h3c_subspace_damper = True

    def __init__(
        self,
        block_index: int,
        *,
        rank: int = DEFAULT_SUBSPACE_RANK,
        damping: float = DEFAULT_SUBSPACE_DAMPING,
        prefix_tokens: int | None = None,
        clean_prefix_tokens: int | None = None,
        ending_tokens: int = 0,
        total_tokens: int | None = None,
        lf_ratio: float = DEFAULT_SUBSPACE_LF_RATIO,
        envelope_sigma: float = DEFAULT_SUBSPACE_ENVELOPE_SIGMA,
        cache_across_steps: bool = True,
        collect_diagnostics: bool = False,
        receipt: SubspaceDamperReceipt | None = None,
        previous=None,
        _mask_state: _ForwardMaskState | None = None,
    ):
        if isinstance(rank, bool) or not isinstance(rank, int) or rank < 1:
            raise ValueError(f"{WHO}: rank must be a positive integer, got {rank!r}.")
        damp = float(damping)
        if not math.isfinite(damp) or not (0.0 <= damp <= 1.0):
            raise ValueError(f"{WHO}: damping must be between 0.0 and 1.0, got {damping!r}.")
        if total_tokens is not None and (isinstance(total_tokens, bool) or not isinstance(total_tokens, int) or total_tokens < 1):
            raise ValueError(f"{WHO}: total_tokens must be a positive integer, got {total_tokens!r}.")
        self.block_index = int(block_index)
        self.rank = int(rank)
        self.damping = damp
        self.prefix_tokens = None if prefix_tokens is None else int(prefix_tokens)
        self.clean_prefix_tokens = None if clean_prefix_tokens is None else int(clean_prefix_tokens)
        self.ending_tokens = max(0, int(ending_tokens))
        self.total_tokens = None if total_tokens is None else int(total_tokens)
        self.lf_ratio = float(lf_ratio)
        self.envelope_sigma = float(envelope_sigma)
        self.cache_across_steps = bool(cache_across_steps)
        self.collect_diagnostics = bool(collect_diagnostics)
        self.receipt = receipt if receipt is not None else SubspaceDamperReceipt()
        self.previous = previous
        self._mask_state = _mask_state
        self._cached_subspace: AnchorSubspace | None = None
        self._cached_key: tuple | None = None
        self._cached_epoch: int | None = None
        self._cached_pinned: bool = False
        self._last_sigma: float | None = None

    def clear_cache(self) -> None:
        self._cached_subspace = None
        self._cached_key = None
        self._cached_epoch = None
        self._cached_pinned = False
        self._last_sigma = None

    def _call_inner(self, args: dict, extra_args: dict) -> dict:
        if self.previous is not None:
            return self.previous(args, extra_args)
        return extra_args["original_block"](args)

    def _resolve_spans(self, layout, mod_segments, seq_len: int, *, context_window=None):
        sig = getattr(layout, "signature", None)
        segs = getattr(layout, "segments", None)
        if not sig or len(sig) < 4 or not segs:
            return None
        latent_t, lat_h, lat_w = int(sig[1]), int(sig[2]), int(sig[3])
        hp, wp = lat_h // 2, lat_w // 2
        frame_tokens = hp * wp
        if latent_t <= 0 or frame_tokens <= 0:
            return None
        video_seg = next((s for s in segs if s[2] == "video"), None)
        if video_seg is None:
            return None
        va, vb, _ = int(video_seg[0]), int(video_seg[1]), video_seg[2]
        if vb - va != latent_t * frame_tokens or va < 0 or vb > seq_len:
            return None

        non_video_anchors: list[tuple[int, int]] = []
        for sa, sb, kind in segs:
            if kind in ("cond", "ref_img") and 0 <= int(sa) < int(sb) <= seq_len:
                non_video_anchors.append((int(sa), int(sb)))

        if context_window is not None:
            index_list = _validate_context_window_indices(context_window, latent_t)
            if index_list is None:
                return None

            eff_total_tokens = self.total_tokens
            if eff_total_tokens is None and self._mask_state is not None:
                eff_total_tokens = self._mask_state.total_tokens
            if eff_total_tokens is not None and (
                eff_total_tokens <= 0 or any(gp >= eff_total_tokens for gp in index_list)
            ):
                return None

            clean_anchor_frames: list[int] = []
            gen_frames: list[int] = []
            has_clean_video_prefix = False

            if self.prefix_tokens is not None:
                ctx_tok = max(0, self.prefix_tokens)
                clean_ctx_tok = (
                    min(max(0, self.clean_prefix_tokens), ctx_tok)
                    if self.clean_prefix_tokens is not None
                    else ctx_tok
                )
                end_tok = self.ending_tokens
                if end_tok > 0 and eff_total_tokens is None:
                    return None
                if eff_total_tokens is not None:
                    ctx_tok = min(ctx_tok, eff_total_tokens)
                    clean_ctx_tok = min(clean_ctx_tok, ctx_tok)
                    end_tok = min(end_tok, max(0, eff_total_tokens - ctx_tok))
                eff_clean_ctx = clean_ctx_tok if clean_ctx_tok > 0 else ctx_tok
                end_start = (
                    max(ctx_tok, eff_total_tokens - end_tok)
                    if (end_tok > 0 and eff_total_tokens is not None)
                    else None
                )
                for lp, gp in enumerate(index_list):
                    if 0 <= gp < eff_clean_ctx:
                        clean_anchor_frames.append(lp)
                        has_clean_video_prefix = True
                    elif end_start is not None and gp >= end_start:
                        clean_anchor_frames.append(lp)
                    elif eff_clean_ctx <= gp < ctx_tok:
                        pass  # Held non-clean prefix frame: neither anchor nor generated.
                    else:
                        gen_frames.append(lp)
            else:
                if any(index_list[i] != index_list[0] + i for i in range(1, len(index_list))):
                    return None
                if self._mask_state is not None and self._mask_state.active and self._mask_state.ctx_tok is not None:
                    ctx_tok = min(max(0, int(self._mask_state.ctx_tok)), latent_t)
                    clean_raw = self._mask_state.clean_ctx_tok
                    clean_ctx_tok = min(max(0, int(clean_raw if clean_raw is not None else ctx_tok)), ctx_tok)
                    end_tok = min(max(0, int(self._mask_state.end_tok)), max(0, latent_t - ctx_tok))
                else:
                    ctx_tok, clean_ctx_tok, end_tok = _infer_video_spans_from_mod_segments(
                        mod_segments, va, vb, latent_t, frame_tokens
                    )
                end_start_local = latent_t - end_tok
                for lp in range(latent_t):
                    if lp < clean_ctx_tok:
                        clean_anchor_frames.append(lp)
                        has_clean_video_prefix = True
                    elif lp < ctx_tok:
                        pass  # Held non-clean prefix frame.
                    elif end_tok > 0 and lp >= end_start_local:
                        clean_anchor_frames.append(lp)
                    else:
                        gen_frames.append(lp)

            if not gen_frames:
                return None

            gen_ranges = _frames_to_token_ranges(gen_frames, va, frame_tokens)
            anchor_ranges = list(non_video_anchors)
            anchor_ranges.extend(_frames_to_token_ranges(clean_anchor_frames, va, frame_tokens))
            return (sig, hp, wp, frame_tokens, va, vb, gen_ranges, anchor_ranges, has_clean_video_prefix)

        # Non-windowed single-clip path (bit-identical to legacy behavior).
        if self.prefix_tokens is not None:
            ctx_tok = min(max(0, self.prefix_tokens), latent_t)
            clean_ctx_tok = (
                min(max(0, self.clean_prefix_tokens), ctx_tok)
                if self.clean_prefix_tokens is not None
                else ctx_tok
            )
            end_tok = min(self.ending_tokens, max(0, latent_t - ctx_tok))
        elif self._mask_state is not None and self._mask_state.active and self._mask_state.ctx_tok is not None:
            ctx_tok = min(max(0, int(self._mask_state.ctx_tok)), latent_t)
            clean_raw = self._mask_state.clean_ctx_tok
            clean_ctx_tok = min(max(0, int(clean_raw if clean_raw is not None else ctx_tok)), ctx_tok)
            end_tok = min(max(0, int(self._mask_state.end_tok)), max(0, latent_t - ctx_tok))
        else:
            ctx_tok, clean_ctx_tok, end_tok = _infer_video_spans_from_mod_segments(
                mod_segments, va, vb, latent_t, frame_tokens
            )

        s_gen0 = va + ctx_tok * frame_tokens
        s_gen1 = vb - end_tok * frame_tokens
        if s_gen0 >= s_gen1:
            return None

        # Collect clean anchor row ranges: cond, ref_img, clean prefix (:clean_ctx_tok, fallback :ctx_tok), ending.
        anchor_ranges = list(non_video_anchors)
        eff_clean_ctx = clean_ctx_tok if clean_ctx_tok > 0 else ctx_tok
        if eff_clean_ctx > 0:
            anchor_ranges.append((va, va + eff_clean_ctx * frame_tokens))
        if end_tok > 0:
            anchor_ranges.append((s_gen1, vb))
        if not anchor_ranges:
            return None

        return (sig, hp, wp, frame_tokens, va, vb, [(s_gen0, s_gen1)], anchor_ranges, eff_clean_ctx > 0)

    def __call__(self, args: dict, extra_args: dict) -> dict:
        if self.damping <= 0.0:
            return self._call_inner(args, extra_args)

        h_in = args.get("img")
        layout = args.get("layout")
        if layout is None or not torch.is_tensor(h_in) or h_in.ndim not in (2, 3):
            return self._call_inner(args, extra_args)

        is_3d = h_in.ndim == 3
        if is_3d and int(h_in.shape[0]) != 1:
            return self._call_inner(args, extra_args)
        seq_len = int(h_in.shape[1] if is_3d else h_in.shape[0])

        topts = args.get("transformer_options")
        context_window = topts.get("context_window") if isinstance(topts, dict) else None

        spans = self._resolve_spans(layout, args.get("mod_segments"), seq_len, context_window=context_window)
        if spans is None:
            return self._call_inner(args, extra_args)

        sig, hp, wp, _ft, _va, _vb, gen_ranges, anchor_ranges, has_clean_video_prefix = spans

        cur_sigma = self._mask_state.sigma if (self._mask_state is not None and self._mask_state.active) else None
        cur_epoch = self._mask_state.run_epoch if self._mask_state is not None else 0
        sigma_reset = (
            cur_sigma is not None
            and self._last_sigma is not None
            and cur_sigma > self._last_sigma + 1e-7
        )

        # In windowed mode, if this window has no anchors and there is no valid cached basis for this run,
        # skip damping cleanly without snapshotting or building from generated tokens.
        if context_window is not None and not anchor_ranges:
            if self._cached_subspace is None or self._cached_epoch != cur_epoch or sigma_reset:
                if sigma_reset:
                    self.clear_cache()
                if cur_sigma is not None:
                    self._last_sigma = cur_sigma
                return self._call_inner(args, extra_args)

        # CRITICAL (#82): `DiTBlock.forward` (`_mod_gate`) mutates `args["img"]` IN PLACE via `addcmul_`.
        # Snapshot pre-block `gen_in` (and `anc_in` probe when needed) BEFORE calling `_call_inner`!
        cache_prefix = (cur_epoch, tuple(sig), tuple(anchor_ranges))
        if context_window is not None:
            window_needs_probe = (
                cur_sigma is None
                and bool(anchor_ranges)
                and (
                    self._cached_subspace is None
                    or self._cached_epoch != cur_epoch
                    or sigma_reset
                    or (not self._cached_pinned and has_clean_video_prefix)
                    or (not self.cache_across_steps and (has_clean_video_prefix or not self._cached_pinned))
                )
            )
            skip_probe = not window_needs_probe
        else:
            skip_probe = (
                self.cache_across_steps
                and self._cached_subspace is not None
                and cur_sigma is not None
                and self._last_sigma is not None
                and cur_sigma < self._last_sigma - 1e-7
                and self._cached_key is not None
                and self._cached_key[:3] == cache_prefix
            )

        h_view_in = h_in[0] if is_3d else h_in
        with _pause_malloc_graph():
            if len(gen_ranges) == 1:
                g0, g1 = gen_ranges[0]
                gen_in = h_view_in[g0:g1].detach().clone()
            else:
                gen_in = torch.cat([h_view_in[a:b].detach().clone() for a, b in gen_ranges], dim=0)
            if skip_probe or not anchor_ranges:
                pre_probe = None
            else:
                first_anc_a, first_anc_b = anchor_ranges[0]
                pre_probe = _anchor_probe(h_view_in[first_anc_a:first_anc_b])

        res = self._call_inner(args, extra_args)
        h_out = res.get("img")
        if not torch.is_tensor(h_out) or h_out.shape != h_in.shape:
            return res

        with torch.no_grad():
            h_view_out = h_out[0] if is_3d else h_out

            if context_window is not None:
                # Windowed caching: pin clean-prefix basis per run_epoch; upgrade fallback when clean prefix runs.
                if self._cached_epoch != cur_epoch or sigma_reset:
                    self._cached_subspace = None
                    self._cached_key = None
                    self._cached_epoch = None
                    self._cached_pinned = False

                need_rebuild = False
                if anchor_ranges:
                    if self._cached_subspace is None:
                        need_rebuild = True
                    elif not self._cached_pinned and has_clean_video_prefix:
                        need_rebuild = True
                    elif not self.cache_across_steps:
                        if has_clean_video_prefix or not self._cached_pinned:
                            need_rebuild = True

                if need_rebuild:
                    with _pause_malloc_graph():
                        anc_chunks = [h_view_out[a:b].detach() for a, b in anchor_ranges]
                        anc_tokens = anc_chunks[0] if len(anc_chunks) == 1 else torch.cat(anc_chunks, dim=0)
                        subspace = compute_anchor_subspace(anc_tokens, rank=self.rank)
                    if subspace is not None:
                        self._cached_subspace = subspace
                        self._cached_key = (*cache_prefix, pre_probe)
                        self._cached_epoch = cur_epoch
                        self._cached_pinned = bool(has_clean_video_prefix)
                        self.receipt.subspace_builds += 1
                        self.receipt.captured_ranks[self.block_index] = subspace.rank
            else:
                # Non-windowed single-clip caching: refresh on Step 0, new epoch, non-decreasing sigma, or changed anchors.
                if skip_probe:
                    need_rebuild = False
                else:
                    need_rebuild = (not self.cache_across_steps) or (self._cached_subspace is None)
                    if not need_rebuild:
                        if cur_sigma is not None and self._last_sigma is not None and cur_sigma >= self._last_sigma - 1e-7:
                            # Same or higher sigma -> new step-0 run (unless part of identical multi-branch eval with same probe)
                            if self._cached_key != (*cache_prefix, pre_probe):
                                need_rebuild = True
                        elif cur_sigma is None:
                            # Direct diffusion_model.forward without active sigma schedule: key by exact pre-block probe
                            if self._cached_key != (*cache_prefix, pre_probe):
                                need_rebuild = True
                        elif self._cached_key is None or self._cached_key[:3] != cache_prefix:
                            need_rebuild = True

                if need_rebuild:
                    with _pause_malloc_graph():
                        anc_chunks = [h_view_out[a:b].detach() for a, b in anchor_ranges]
                        anc_tokens = anc_chunks[0] if len(anc_chunks) == 1 else torch.cat(anc_chunks, dim=0)
                        subspace = compute_anchor_subspace(anc_tokens, rank=self.rank)
                    self._cached_subspace = subspace
                    self._cached_key = (*cache_prefix, pre_probe)
                    self._cached_epoch = cur_epoch
                    self._cached_pinned = bool(subspace is not None and has_clean_video_prefix)
                    if subspace is not None:
                        self.receipt.subspace_builds += 1
                        self.receipt.captured_ranks[self.block_index] = subspace.rank

            if cur_sigma is not None:
                self._last_sigma = cur_sigma

            subspace = self._cached_subspace
            if subspace is None:
                return res
            if subspace.basis.device != h_view_out.device:
                with _pause_malloc_graph():
                    subspace = AnchorSubspace(
                        basis=subspace.basis.to(device=h_view_out.device),
                        mean=subspace.mean.to(device=h_view_out.device),
                        std=subspace.std.to(device=h_view_out.device),
                        singular_values=subspace.singular_values.to(device=h_view_out.device),
                        anchor_count=subspace.anchor_count,
                    )
                self._cached_subspace = subspace
            if subspace.dim != int(h_view_out.shape[1]):
                return res

            with _pause_malloc_graph():
                if len(gen_ranges) == 1:
                    g0, g1 = gen_ranges[0]
                    gen_out_f = h_view_out[g0:g1].to(torch.float32)
                else:
                    gen_out_f = torch.cat([h_view_out[a:b].to(torch.float32) for a, b in gen_ranges], dim=0)
                gen_in_f = gen_in.to(torch.float32)
                delta_gen = gen_out_f - gen_in_f

                if self.collect_diagnostics:
                    delta_damped, perp_before, perp_after = _damp_orthogonal_residual_with_parts(
                        delta_gen,
                        subspace,
                        damping=self.damping,
                        hp=hp,
                        wp=wp,
                        lf_ratio=self.lf_ratio,
                        envelope_sigma=self.envelope_sigma,
                        h_in_gen=gen_in_f,
                    )
                    # Opt-in telemetry: reuse `perp` & `damped_perp` intermediates without re-projecting.
                    u_r = subspace.basis
                    in_err = float(((delta_damped - delta_gen) @ u_r).abs().max().item())
                    if perp_before is not None and perp_after is not None:
                        norm_before = float(perp_before.norm().item())
                        norm_after = float(perp_after.norm().item())
                        perp_ratio = (norm_after / norm_before) if norm_before > 1e-8 else 1.0
                    else:
                        perp_ratio = 1.0
                    self.receipt.last_in_subspace_error = in_err
                    self.receipt.last_perp_ratio = perp_ratio
                else:
                    delta_damped = damp_orthogonal_residual(
                        delta_gen,
                        subspace,
                        damping=self.damping,
                        hp=hp,
                        wp=wp,
                        lf_ratio=self.lf_ratio,
                        envelope_sigma=self.envelope_sigma,
                        h_in_gen=gen_in_f,
                    )

                self.receipt.block_calls += 1
                self.receipt.damped_blocks.add(self.block_index)

                updated_gen = (gen_in_f + delta_damped).to(dtype=h_out.dtype)
                if h_out.requires_grad:
                    out_copy = h_out.clone()
                    out_view = out_copy[0] if is_3d else out_copy
                    if len(gen_ranges) == 1:
                        g0, g1 = gen_ranges[0]
                        out_view[g0:g1] = updated_gen
                    else:
                        offset = 0
                        for a, b in gen_ranges:
                            n = b - a
                            out_view[a:b] = updated_gen[offset : offset + n]
                            offset += n
                    return dict(res, img=out_copy)

                # Modify ONLY generated rows in `gen_ranges`; held prefix, ending, ref_img, cond, audio, and text
                # remain 100% bit-identical to `original_block`!
                if len(gen_ranges) == 1:
                    g0, g1 = gen_ranges[0]
                    h_view_out[g0:g1].copy_(updated_gen)
                else:
                    offset = 0
                    for a, b in gen_ranges:
                        n = b - a
                        h_view_out[a:b].copy_(updated_gen[offset : offset + n])
                        offset += n
            return res


def _extract_mask_spans(denoise_mask: torch.Tensor | None) -> tuple[int, int, int]:
    """Extract `(ctx_tok, clean_ctx_tok, end_tok)` from a 5D `[B, 1, T, H, W]` video `denoise_mask`."""
    if denoise_mask is None or not torch.is_tensor(denoise_mask) or denoise_mask.ndim < 3:
        return 0, 0, 0
    if denoise_mask.ndim == 5:
        per_t = denoise_mask[0, 0].detach().float().amax(dim=(-2, -1))
    elif denoise_mask.ndim == 3:
        per_t = denoise_mask.detach().float().amax(dim=(-2, -1))
    else:
        return 0, 0, 0

    t_len = int(per_t.numel())
    vals = per_t.tolist()

    ctx_tok = 0
    while ctx_tok < t_len and vals[ctx_tok] < 0.5:
        ctx_tok += 1

    clean_ctx_tok = 0
    while clean_ctx_tok < ctx_tok and vals[clean_ctx_tok] <= 1e-4:
        clean_ctx_tok += 1

    end_tok = 0
    idx = t_len - 1
    while idx >= ctx_tok and vals[idx] < 0.5:
        end_tok += 1
        idx -= 1

    return ctx_tok, clean_ctx_tok, end_tok


def apply_subspace_drift_damper(
    model,
    *,
    rank: int = DEFAULT_SUBSPACE_RANK,
    damping: float = DEFAULT_SUBSPACE_DAMPING,
    blocks: str | Iterable[int] | None = DEFAULT_SUBSPACE_BLOCKS,
    prefix_tokens: int | None = None,
    clean_prefix_tokens: int | None = None,
    ending_tokens: int = 0,
    total_tokens: int | None = None,
    lf_ratio: float = DEFAULT_SUBSPACE_LF_RATIO,
    envelope_sigma: float = DEFAULT_SUBSPACE_ENVELOPE_SIGMA,
    cache_across_steps: bool = True,
    collect_diagnostics: bool = False,
    carried_video: torch.Tensor | None = None,
    carried_audio: torch.Tensor | None = None,
    audio_start: int = 0,
    ending_video: torch.Tensor | None = None,
    ending_audio: torch.Tensor | None = None,
) -> tuple[object, SubspaceDamperReceipt]:
    """Attach `SubspaceDriftDamper` (and optional post-sample exact prefix restoration) to a cloned `ModelPatcher`.

    - Never mutates the input `model` (`model.clone()` isolation).
    - Uses `patches_replace["dit"][("double_block", b)]` exclusively — 100% compatible with `VedaSparseAttention`.
    - Idempotent on re-application: unwraps any prior `_h3c_subspace_damper` block hooks and replaces prior
      `METHOD` wrappers on the cloned patcher while preserving third-party / `_h3c_feature_guard` patches.
    """
    import comfy.patcher_extension as pe

    if isinstance(rank, bool) or not isinstance(rank, int) or rank < 1:
        raise ValueError(f"{WHO}: rank must be a positive integer, got {rank!r}.")
    damp = float(damping)
    if not math.isfinite(damp) or not (0.0 <= damp <= 1.0):
        raise ValueError(f"{WHO}: damping must be between 0.0 and 1.0, got {damping!r}.")
    if total_tokens is not None and (isinstance(total_tokens, bool) or not isinstance(total_tokens, int) or total_tokens < 1):
        raise ValueError(f"{WHO}: total_tokens must be a positive integer, got {total_tokens!r}.")

    core = getattr(model, "model", None)
    dm = getattr(core, "diffusion_model", None)
    dm_blocks = getattr(dm, "blocks", None)
    block_count = len(dm_blocks) if hasattr(dm_blocks, "__len__") else None
    active_blocks = parse_subspace_blocks(blocks, max_blocks=block_count)

    if prefix_tokens is None and carried_video is not None:
        prefix_tokens = int(carried_video.shape[2])
    if ending_tokens == 0 and ending_video is not None:
        ending_tokens = int(ending_video.shape[2])

    m = model.clone()
    receipt = SubspaceDamperReceipt()
    mask_state = _ForwardMaskState()

    # Clean any inherited wrappers under our key on the cloned patcher so re-application never stacks duplicates.
    t_opts = m.model_options.get("transformer_options")
    if isinstance(t_opts, dict) and isinstance(t_opts.get("wrappers"), dict):
        for w_type in (pe.WrappersMP.DIFFUSION_MODEL, pe.WrappersMP.OUTER_SAMPLE):
            bucket = t_opts["wrappers"].get(w_type)
            if isinstance(bucket, dict):
                bucket.pop(METHOD, None)

    # Also unwrap any inherited `_h3c_subspace_damper` block patches on the cloned patcher.
    dit_existing = dict(((m.model_options.get("transformer_options") or {}).get("patches_replace") or {}).get("dit") or {})
    for key, patch_obj in list(dit_existing.items()):
        if isinstance(key, tuple) and len(key) == 2 and key[0] == "double_block" and getattr(patch_obj, "_h3c_subspace_damper", False):
            cur = patch_obj
            while cur is not None and getattr(cur, "_h3c_subspace_damper", False):
                cur = getattr(cur, "previous", None)
            if cur is None:
                m.model_options["transformer_options"]["patches_replace"]["dit"].pop(key, None)
            else:
                m.set_model_patch_replace(cur, "dit", "double_block", key[1])

    installed_patches: list[SubspaceDriftDamper] = []
    if damp > 0.0 and active_blocks:
        dit_now = ((m.model_options.get("transformer_options") or {}).get("patches_replace") or {}).get("dit") or {}
        for b_idx in active_blocks:
            prev = dit_now.get(("double_block", b_idx))
            while prev is not None and getattr(prev, "_h3c_subspace_damper", False):
                prev = getattr(prev, "previous", None)
            patch = SubspaceDriftDamper(
                b_idx,
                rank=rank,
                damping=damp,
                prefix_tokens=prefix_tokens,
                clean_prefix_tokens=clean_prefix_tokens,
                ending_tokens=ending_tokens,
                total_tokens=total_tokens,
                lf_ratio=lf_ratio,
                envelope_sigma=envelope_sigma,
                cache_across_steps=cache_across_steps,
                collect_diagnostics=collect_diagnostics,
                receipt=receipt,
                previous=prev,
                _mask_state=mask_state,
            )
            m.set_model_patch_replace(patch, "dit", "double_block", b_idx)
            installed_patches.append(patch)

        def _diffusion_wrapper(
            executor,
            x,
            timestep,
            context,
            transformer_options={},
            minimax_payload=None,
            denoise_mask=None,
            audio_denoise_mask=None,
            **kwargs,
        ):
            with _pause_malloc_graph():
                sigma_v = float(timestep.detach().float().flatten()[0].item()) / 1000.0 if torch.is_tensor(timestep) else None
                c_tok, clean_tok, e_tok = _extract_mask_spans(denoise_mask)
            prev_active = mask_state.active
            prev_sigma = mask_state.sigma
            prev_ctx = mask_state.ctx_tok
            prev_clean = mask_state.clean_ctx_tok
            prev_end = mask_state.end_tok
            mask_state.active = True
            mask_state.sigma = sigma_v
            mask_state.ctx_tok = c_tok
            mask_state.clean_ctx_tok = clean_tok
            mask_state.end_tok = e_tok
            try:
                return executor(
                    x,
                    timestep,
                    context,
                    transformer_options,
                    minimax_payload=minimax_payload,
                    denoise_mask=denoise_mask,
                    audio_denoise_mask=audio_denoise_mask,
                    **kwargs,
                )
            finally:
                mask_state.active = prev_active
                mask_state.sigma = prev_sigma
                mask_state.ctx_tok = prev_ctx
                mask_state.clean_ctx_tok = prev_clean
                mask_state.end_tok = prev_end

        pe.add_wrapper_with_key(
            pe.WrappersMP.DIFFUSION_MODEL, METHOD, _diffusion_wrapper, m.model_options, is_model_options=True
        )

    needs_restore = any(t is not None for t in (carried_video, carried_audio, ending_video, ending_audio))
    if needs_restore or installed_patches:
        c_vid = carried_video.detach().cpu().clone() if carried_video is not None else None
        c_aud = carried_audio.detach().cpu().clone() if carried_audio is not None else None
        e_vid = ending_video.detach().cpu().clone() if ending_video is not None else None
        e_aud = ending_audio.detach().cpu().clone() if ending_audio is not None else None
        a_start = int(audio_start)

        def _outer_sample_wrapper(
            executor,
            noise,
            latent_image,
            sampler,
            sigmas,
            denoise_mask=None,
            callback=None,
            disable_pbar=False,
            seed=None,
            latent_shapes=None,
        ):
            mask_state.run_epoch += 1
            for patch in installed_patches:
                patch.clear_cache()

            outer_total_tokens = None
            if latent_shapes and len(latent_shapes) > 0 and len(latent_shapes[0]) >= 3:
                outer_total_tokens = int(latent_shapes[0][2])
            elif getattr(latent_image, "is_nested", False) and getattr(latent_image, "tensors", None):
                v_t = latent_image.tensors[0]
                if torch.is_tensor(v_t) and v_t.ndim >= 3:
                    outer_total_tokens = int(v_t.shape[2])
            elif torch.is_tensor(latent_image) and latent_image.ndim == 5:
                outer_total_tokens = int(latent_image.shape[2])

            wrapped_cb = callback
            if needs_restore and callback is not None:
                def _restored_cb(step, x0, x, total):
                    restored_x0 = restore_exact_carried_prefix(
                        x0,
                        c_vid,
                        c_aud,
                        audio_start=a_start,
                        ending_video=e_vid,
                        ending_audio=e_aud,
                        latent_shapes=latent_shapes,
                        core=core,
                        internal=True,
                    )
                    callback(step, restored_x0, x, total)
                wrapped_cb = _restored_cb

            prev_total_tokens = mask_state.total_tokens
            if outer_total_tokens is not None:
                mask_state.total_tokens = outer_total_tokens
            try:
                result = executor(
                    noise,
                    latent_image,
                    sampler,
                    sigmas,
                    denoise_mask,
                    wrapped_cb,
                    disable_pbar,
                    seed,
                    latent_shapes=latent_shapes,
                )
                if needs_restore:
                    result = restore_exact_carried_prefix(
                        result,
                        c_vid,
                        c_aud,
                        audio_start=a_start,
                        ending_video=e_vid,
                        ending_audio=e_aud,
                        latent_shapes=latent_shapes,
                        core=core,
                        internal=False,
                    )
                    receipt.restored_samples += 1
                return result
            finally:
                mask_state.total_tokens = prev_total_tokens
                for patch in installed_patches:
                    patch.clear_cache()

        pe.add_wrapper_with_key(
            pe.WrappersMP.OUTER_SAMPLE, METHOD, _outer_sample_wrapper, m.model_options, is_model_options=True
        )

    return m, receipt


def attach_soft_prefix_restorer(
    model,
    *,
    carried_video: torch.Tensor | None = None,
    carried_audio: torch.Tensor | None = None,
    audio_start: int = 0,
    ending_video: torch.Tensor | None = None,
    ending_audio: torch.Tensor | None = None,
) -> tuple[object, SubspaceDamperReceipt]:
    """Attach only the lightweight `OUTER_SAMPLE` exact carried-prefix restoration wrapper to a cloned model.

    Installs zero `double_block` patches and zero `DIFFUSION_MODEL` wrappers, so it adds no per-step
    overhead while guaranteeing `carryErr == 0.0` immediately after sampling and before `VAEDecode`.
    Uses the same `METHOD` wrapper key as `apply_subspace_drift_damper`, so downstream
    `H3C_ContinuityProtection` cleanly replaces it without stacking duplicate wrappers.
    """
    return apply_subspace_drift_damper(
        model,
        damping=0.0,
        blocks=(),
        carried_video=carried_video,
        carried_audio=carried_audio,
        audio_start=audio_start,
        ending_video=ending_video,
        ending_audio=ending_audio,
    )
