"""H3 Phase-Stratified FreeNoise Rescheduler for tuning-free long-video diffusion.

Adapts FreeNoise (Qiu et al., ICLR 2024 — *Tuning-Free Longer Video Diffusion via Noise
Rescheduling*) to MiniMax H3's joint 24 fps ``(1, 4, 4, 4, 4)`` video latent + 40 Hz audio
latent architecture:

- **Phase-stratified 5-token (`17f`) cycle bank**: H3 video tokens alternate between Phase-0
  (`1f` still-keyframe slot, ``t % 5 == 0``) and Phases 1..4 (`4f` motion slots,
  ``t % 5 != 0``). Rather than shuffling arbitrary token indices (which mixes keyframe and
  motion phase distributions), we draw a canonical bank of ``M`` 5-token cycles
  (``W_tok = 5 * M``) and permute *whole cycles* so ``(t + phase_offset) % 5`` is strictly
  preserved at every position.
- **Anti-stutter local-cycle permutations**: Consecutive overlapping windows select
  deterministic seeded cycle permutations that derange overlap positions and avoid
  adjacent-cycle self-repeats so motion never loops or stutters.
- **Correlation-corrected unit-variance spherical blend**: Overlapping window transitions
  accumulate per-cycle weights ``alpha_c(t)`` and normalize by ``sqrt(sum_c alpha_c(t)^2)``
  (equivalent to ``(w_a * eps_a + w_b * eps_b) / sqrt(w_a^2 + w_b^2 + 2 * rho * w_a * w_b)``
  with ``rho = 1`` when cycle indices collide), guaranteeing exact marginal ``N(0, 1)``
  at every token even under forced index collisions.
- **40 Hz audio synchronization & frozen-context safety**: Defaults to independent seeded
  audio noise (``reschedule_audio=False``) so speech/music transients never echo, with
  optional 1:1 cycle-synchronized 40 Hz rescheduling (``reschedule_audio=True``), while
  strictly zeroing frozen ``:ctx_tok`` / ``noise_mask == 0`` prefix and ending regions
  (``carryErr == 0.0``) with zero global PyTorch RNG side-effects.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import NamedTuple, Sequence

import torch
import torch.nn.functional as F

from . import timing

TOKENS_PER_CYCLE = 5
FRAMES_PER_CYCLE = timing.GRID_STEP  # 17 frames = 1 + 4 + 4 + 4 + 4
AUDIO_TICKS_PER_CYCLE_MAX = 29       # ceil(17 * 40 / 24) = 29 local 40 Hz tick slots per 17f cycle
MIN_WINDOW_CYCLES = 3                # 15 tokens (51f) minimum for non-repeating overlapping permutations
DEFAULT_WINDOW_CYCLES = 6            # 30 tokens (102f) canonical base window
DEFAULT_WINDOW_TOKENS = DEFAULT_WINDOW_CYCLES * TOKENS_PER_CYCLE
WRAPPER_KEY = "h3c-freenoise-v1"

_MASK64 = 0xFFFFFFFFFFFFFFFF
_MASK63 = 0x7FFFFFFFFFFFFFFF
_STREAM_VIDEO_BANK = 0x1A2B3C4D5E6F7081
_STREAM_CYCLE_PERM = 0x2B3C4D5E6F708192
_STREAM_AUDIO_SYNC = 0x3C4D5E6F708192A3
_STREAM_AUDIO_IID = 0x4D5E6F708192A3B4
_STREAM_VIDEO_IID = 0x5E6F708192A3B4C5


class FreeNoiseSchedule(NamedTuple):
    """Precomputed per-token cycle blend weights and phase assignments."""

    weights: torch.Tensor                  # [T, M] float32, unit L2 norm per row
    phases: torch.Tensor                   # [T] int64 in 0..4
    cycles: torch.Tensor                   # [T] int64 global 5-token cycle index
    permutations: tuple[tuple[int, ...], ...]
    window_cycles: int
    overlap_cycles: int


def _check_int(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"H3 FreeNoise: {name} must be an integer, got {value!r}")
    return int(value)


def _splitmix64_seed(seed: int, stream: int) -> int:
    """Fold any Python int `seed` and `stream` tag into a 63-bit positive CPU Generator seed."""
    s = _check_int(seed, "seed") & _MASK64
    z = (s + (int(stream) & _MASK64) + 0x9E3779B97F4A7C15) & _MASK64
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
    return (z ^ (z >> 31)) & _MASK63


def _derive_generator(seed: int, stream: int) -> torch.Generator:
    """Create an isolated deterministic CPU `torch.Generator` without touching global RNG."""
    gen = torch.Generator(device="cpu")
    gen.manual_seed(_splitmix64_seed(seed, stream))
    return gen


def window_tokens_for_frames(window_frames: int) -> int:
    """Snap a 24 fps frame window to H3 5-token (`17f`) cycles; ``<= 0`` returns ``0`` (disabled)."""
    frames = _check_int(window_frames, "window_frames")
    if frames <= 0:
        return 0
    cycles = max(MIN_WINDOW_CYCLES, round(frames / FRAMES_PER_CYCLE))
    return int(cycles) * TOKENS_PER_CYCLE


def snap_window_tokens(window_tokens: int) -> int:
    """Snap a token window length to ``5 * M`` H3 cycles (``M >= 2``); ``<= 0`` returns ``0``."""
    tokens = _check_int(window_tokens, "window_tokens")
    if tokens <= 0:
        return 0
    cycles = max(MIN_WINDOW_CYCLES, round(tokens / TOKENS_PER_CYCLE))
    return int(cycles) * TOKENS_PER_CYCLE


def resolve_window_and_overlap(
    *,
    window_tokens: int | None = None,
    window_frames: int | None = None,
    overlap_tokens: int | None = None,
    overlap_frames: int | None = None,
) -> tuple[int, int]:
    """Resolve ``(window_tokens, overlap_tokens)`` on H3's 5-token cycle grid (``(0, 0)`` if disabled)."""
    if window_frames is not None:
        eff_win = window_tokens_for_frames(window_frames)
    elif window_tokens is not None:
        eff_win = snap_window_tokens(window_tokens)
    else:
        eff_win = DEFAULT_WINDOW_TOKENS

    if eff_win <= 0:
        return 0, 0

    m_cycles = eff_win // TOKENS_PER_CYCLE
    if overlap_frames is not None:
        ov_frames = _check_int(overlap_frames, "overlap_frames")
        ov_cycles = 0 if ov_frames <= 0 else round(ov_frames / FRAMES_PER_CYCLE)
    elif overlap_tokens is not None:
        ov_tok = _check_int(overlap_tokens, "overlap_tokens")
        ov_cycles = 0 if ov_tok <= 0 else round(ov_tok / TOKENS_PER_CYCLE)
    else:
        ov_cycles = max(1, m_cycles // 3)

    ov_cycles = min(m_cycles - 1, max(0, int(ov_cycles)))
    return eff_win, ov_cycles * TOKENS_PER_CYCLE


def spherical_blend(
    eps_a: torch.Tensor,
    eps_b: torch.Tensor,
    w_a: float | torch.Tensor,
    w_b: float | torch.Tensor,
    *,
    idx_a: int | torch.Tensor | None = None,
    idx_b: int | torch.Tensor | None = None,
    same_index: bool | torch.Tensor | None = None,
) -> torch.Tensor:
    """Exact unit-variance spherical blend of two zero-mean unit-variance noise tensors.

    Computes ``(w_a * eps_a + w_b * eps_b) / sqrt(w_a^2 + w_b^2 + 2 * rho * w_a * w_b)`` where
    ``rho = 1`` wherever ``eps_a`` and ``eps_b`` reference the same canonical base token
    (detected via ``same_index``, ``idx_a == idx_b``, or shared tensor storage) and ``rho = 0``
    otherwise, preserving ``E[out] = 0`` and ``Var(out) = 1.0`` even under index collisions.
    """
    if eps_a.shape != eps_b.shape:
        raise ValueError(f"H3 FreeNoise: spherical_blend shape mismatch {tuple(eps_a.shape)} vs {tuple(eps_b.shape)}")
    work_dtype = torch.float64 if eps_a.dtype == torch.float64 else torch.float32
    a = eps_a.to(dtype=work_dtype)
    b = eps_b.to(dtype=work_dtype, device=a.device)
    wa = torch.as_tensor(w_a, dtype=work_dtype, device=a.device)
    wb = torch.as_tensor(w_b, dtype=work_dtype, device=a.device)

    if same_index is not None:
        collided = torch.as_tensor(same_index, dtype=torch.bool, device=a.device)
    elif idx_a is not None and idx_b is not None:
        ia = torch.as_tensor(idx_a, device=a.device)
        ib = torch.as_tensor(idx_b, device=a.device)
        collided = ia == ib
    else:
        same_storage = (
            eps_a is eps_b
            or (
                eps_a.device == eps_b.device
                and eps_a.data_ptr() == eps_b.data_ptr()
                and eps_a.stride() == eps_b.stride()
            )
        )
        collided = torch.tensor(bool(same_storage), dtype=torch.bool, device=a.device)

    rho = collided.to(dtype=work_dtype)
    var = wa * wa + wb * wb + 2.0 * rho * wa * wb
    denom = torch.sqrt(var.clamp_min(1e-12))
    blended = (wa * a + wb * b) / denom
    return blended.to(dtype=eps_a.dtype)


def _valid_next_permutation(
    prev: tuple[int, ...],
    cand: tuple[int, ...],
    m_cycles: int,
    ov_cycles: int,
    strict_neighbors: bool,
) -> bool:
    if ov_cycles == 0:
        if cand[0] == prev[-1]:
            return False
        return m_cycles < 3 or cand != prev

    # Derange all overlapping cycle positions so blended windows combine distinct base cycles.
    for j in range(ov_cycles):
        if cand[j] == prev[m_cycles - ov_cycles + j]:
            return False
    # Prevent multi-cycle overlap cross-swaps (e.g. (A, B) vs (B, A) where midpoint-symmetric
    # cos/sin weights at u and 1-u would otherwise reproduce identical cycle combinations 5 tokens apart).
    if m_cycles >= 2 * ov_cycles:
        prev_tail = set(prev[m_cycles - ov_cycles :])
        if any(cand[j] in prev_tail for j in range(ov_cycles)):
            return False
    else:
        for j in range(ov_cycles - 1):
            if cand[j] == prev[m_cycles - ov_cycles + j + 1] and cand[j + 1] == prev[m_cycles - ov_cycles + j]:
                return False
    if m_cycles >= 3 and cand == prev:
        return False
    if strict_neighbors:
        # Keep the last non-overlap cycle of `prev` distinct from `cand[0]` and the first
        # post-overlap cycle of `cand` distinct from `prev[-1]`.
        if cand[0] == prev[m_cycles - ov_cycles - 1]:
            return False
        if cand[ov_cycles] == prev[-1]:
            return False
    return True


def _fallback_next_permutation(
    prev: tuple[int, ...],
    m_cycles: int,
    ov_cycles: int,
    offset_hint: int,
) -> tuple[int, ...]:
    """Constructive O(M) cyclic-shift fallback guaranteed to satisfy anti-stutter constraints."""
    if ov_cycles > 0 and m_cycles >= 2 * ov_cycles:
        # `prev[:ov_cycles]` is strictly disjoint from `prev[m_cycles - ov_cycles:]` when M >= 2*O,
        # and rotating `rest = prev[ov_cycles:]` by `1 <= rot <= len(rest) - 2` (or `1` when len == 2)
        # guarantees `cand != prev` and `cand[ov_cycles] != prev[-1]` whenever M >= O + 3.
        head = list(prev[:ov_cycles])
        rest = list(prev[ov_cycles:])
        if len(rest) >= 3:
            rot = 1 + (int(offset_hint) % (len(rest) - 2))
        else:
            rot = 1
        rest_rot = rest[rot:] + rest[:rot]
        return tuple(head + rest_rot)

    strict = m_cycles >= ov_cycles + 3 and ov_cycles >= 1
    bad_shifts = set()
    if ov_cycles == 0:
        bad_shifts.add(m_cycles - 1)
    else:
        bad_shifts.add(m_cycles - ov_cycles)
        if strict:
            bad_shifts.add(m_cycles - ov_cycles - 1)

    valid_shifts = [d for d in range(1, m_cycles) if d not in bad_shifts]
    if not valid_shifts:
        valid_shifts = [1]
    d = valid_shifts[int(offset_hint) % len(valid_shifts)]
    return tuple(prev[(i + d) % m_cycles] for i in range(m_cycles))


def generate_cycle_permutations(
    num_windows: int,
    window_cycles: int,
    overlap_cycles: int,
    seed: int,
) -> tuple[tuple[int, ...], ...]:
    """Generate deterministic local-cycle permutations avoiding adjacent-cycle self-repeats."""
    n_win = _check_int(num_windows, "num_windows")
    m_cycles = _check_int(window_cycles, "window_cycles")
    ov_cycles = _check_int(overlap_cycles, "overlap_cycles")
    if n_win <= 0:
        return ()
    if m_cycles < MIN_WINDOW_CYCLES:
        raise ValueError(f"H3 FreeNoise: window_cycles must be >= {MIN_WINDOW_CYCLES}, got {m_cycles}")
    if not 0 <= ov_cycles < m_cycles:
        raise ValueError(f"H3 FreeNoise: overlap_cycles ({ov_cycles}) must be in [0, {m_cycles - 1}]")

    gen = _derive_generator(seed, _STREAM_CYCLE_PERM)
    perms: list[tuple[int, ...]] = [tuple(range(m_cycles))]
    strict = m_cycles >= ov_cycles + 3 and ov_cycles >= 1

    for _ in range(1, n_win):
        prev = perms[-1]
        chosen: tuple[int, ...] | None = None
        for _attempt in range(64):
            cand = tuple(int(x) for x in torch.randperm(m_cycles, generator=gen).tolist())
            if _valid_next_permutation(prev, cand, m_cycles, ov_cycles, strict):
                chosen = cand
                break
        if chosen is None:
            hint = int(torch.randint(0, m_cycles, (1,), generator=gen).item())
            chosen = _fallback_next_permutation(prev, m_cycles, ov_cycles, hint)
        perms.append(chosen)
    return tuple(perms)


def _normalize_permutations(
    cycle_permutations: Sequence[Sequence[int]] | torch.Tensor,
    needed_windows: int,
    m_cycles: int,
) -> tuple[tuple[int, ...], ...]:
    if torch.is_tensor(cycle_permutations):
        raw_list = cycle_permutations.detach().cpu().tolist()
    else:
        raw_list = [list(p) for p in cycle_permutations]
    if not raw_list:
        raise ValueError("H3 FreeNoise: cycle_permutations cannot be empty when provided")
    validated: list[tuple[int, ...]] = []
    for idx, perm in enumerate(raw_list):
        if len(perm) != m_cycles:
            raise ValueError(
                f"H3 FreeNoise: cycle_permutations[{idx}] has length {len(perm)}, expected {m_cycles}"
            )
        tup = tuple(_check_int(v, f"cycle_permutations[{idx}]") for v in perm)
        if any(v < 0 or v >= m_cycles for v in tup):
            raise ValueError(
                f"H3 FreeNoise: cycle_permutations[{idx}] entries must be in [0, {m_cycles - 1}], got {tup}"
            )
        validated.append(tup)
    if len(validated) >= needed_windows:
        return tuple(validated[:needed_windows])
    return tuple(validated[i % len(validated)] for i in range(needed_windows))


def build_freenoise_schedule(
    total_tokens: int,
    seed: int,
    *,
    window_tokens: int = DEFAULT_WINDOW_TOKENS,
    overlap_tokens: int | None = None,
    phase_offset: int = 0,
    cycle_permutations: Sequence[Sequence[int]] | torch.Tensor | None = None,
) -> FreeNoiseSchedule:
    """Build exact unit-variance per-token cycle weights ``[T, M]`` and H3 phase indices ``[T]``."""
    t_count = _check_int(total_tokens, "total_tokens")
    if t_count < 0:
        raise ValueError(f"H3 FreeNoise: total_tokens must be >= 0, got {t_count}")
    p_off = _check_int(phase_offset, "phase_offset") % TOKENS_PER_CYCLE

    eff_win, eff_ov = resolve_window_and_overlap(
        window_tokens=window_tokens,
        overlap_tokens=overlap_tokens,
    )
    if eff_win <= 0:
        raise ValueError("H3 FreeNoise: build_freenoise_schedule requires window_tokens > 0")

    m_cycles = eff_win // TOKENS_PER_CYCLE
    ov_cycles = eff_ov // TOKENS_PER_CYCLE
    stride_cycles = m_cycles - ov_cycles

    if t_count == 0:
        return FreeNoiseSchedule(
            weights=torch.zeros((0, m_cycles), dtype=torch.float32),
            phases=torch.zeros((0,), dtype=torch.long),
            cycles=torch.zeros((0,), dtype=torch.long),
            permutations=(),
            window_cycles=m_cycles,
            overlap_cycles=ov_cycles,
        )

    g_tok = torch.arange(t_count, dtype=torch.long) + p_off
    phases = g_tok % TOKENS_PER_CYCLE
    cycles = g_tok // TOKENS_PER_CYCLE

    max_cycle = int(cycles[-1].item())
    if max_cycle < m_cycles:
        num_windows = 1
    else:
        num_windows = 1 + ((max_cycle - m_cycles + 1) + stride_cycles - 1) // stride_cycles

    if cycle_permutations is not None:
        perms = _normalize_permutations(cycle_permutations, num_windows, m_cycles)
    else:
        perms = generate_cycle_permutations(num_windows, m_cycles, ov_cycles, seed)

    alpha = torch.zeros((t_count, m_cycles), dtype=torch.float32)
    win_tok = m_cycles * TOKENS_PER_CYCLE
    ov_tok = ov_cycles * TOKENS_PER_CYCLE
    stride_tok = stride_cycles * TOKENS_PER_CYCLE

    for k, perm in enumerate(perms):
        win_start = k * stride_tok
        win_end = win_start + win_tok
        mask = (g_tok >= win_start) & (g_tok < win_end)
        if not bool(mask.any()):
            continue
        t_idx = mask.nonzero(as_tuple=False).flatten()
        u = (g_tok[t_idx] - win_start).to(dtype=torch.float32)

        w = torch.ones_like(u)
        if ov_tok > 0 and num_windows > 1:
            if k > 0:
                in_mask = u < ov_tok
                if bool(in_mask.any()):
                    theta_in = (0.5 * math.pi) * ((u[in_mask] + 0.5) / float(ov_tok))
                    w[in_mask] = w[in_mask] * torch.sin(theta_in)
            if k < num_windows - 1:
                tail_start = float(win_tok - ov_tok)
                out_mask = u >= tail_start
                if bool(out_mask.any()):
                    theta_out = (0.5 * math.pi) * ((u[out_mask] - tail_start + 0.5) / float(ov_tok))
                    w[out_mask] = w[out_mask] * torch.cos(theta_out)

        local_cycle = ((g_tok[t_idx] - win_start) // TOKENS_PER_CYCLE).tolist()
        perm_tensor = torch.tensor([perm[lc] for lc in local_cycle], dtype=torch.long)
        alpha.index_put_((t_idx, perm_tensor), w, accumulate=True)

    # Correlation-corrected normalization: grouping identical base cycles into `alpha[:, c]`
    # before L2 normalization accounts for rho=1 self-correlation automatically.
    norms = torch.linalg.vector_norm(alpha, ord=2, dim=1, keepdim=True).clamp_min(1e-12)
    weights = alpha / norms
    return FreeNoiseSchedule(
        weights=weights,
        phases=phases,
        cycles=cycles,
        permutations=perms,
        window_cycles=m_cycles,
        overlap_cycles=ov_cycles,
    )


def _reshape_mask_fallback(input_mask: torch.Tensor, target_shape: tuple[int, ...]) -> torch.Tensor:
    """Reshape/interpolate a ComfyUI ``SetLatentNoiseMask`` spatial/spatiotemporal mask to ``target_shape``."""
    try:
        import comfy.utils
        return comfy.utils.reshape_mask(input_mask.float(), target_shape)
    except ImportError:
        pass

    dims = len(target_shape) - 2
    m = input_mask.float()
    if dims == 1:
        if m.ndim == 1:
            m = m.view(1, 1, -1)
        elif m.ndim == 2:
            m = m.unsqueeze(1)
        scale_mode = "linear"
    elif dims == 2:
        m = m.reshape((-1, 1, m.shape[-2], m.shape[-1]))
        scale_mode = "bilinear"
    elif dims == 3:
        if m.ndim < 5:
            m = m.reshape((1, 1, -1, m.shape[-2], m.shape[-1]))
        scale_mode = "trilinear"
    else:
        raise ValueError(
            f"H3 FreeNoise: noise_mask shape {tuple(input_mask.shape)} is incompatible with target {target_shape}"
        )

    out = F.interpolate(m, size=target_shape[2:], mode=scale_mode)
    if out.shape[1] < target_shape[1]:
        out = out.repeat((1, target_shape[1]) + (1,) * dims)[:, : target_shape[1]]
    if out.shape[0] < target_shape[0]:
        reps = (target_shape[0] + out.shape[0] - 1) // out.shape[0]
        out = out.repeat((reps,) + (1,) * (out.ndim - 1))[: target_shape[0]]
    elif out.shape[0] > target_shape[0]:
        out = out[: target_shape[0]]
    return out


def _broadcast_mask(mask: torch.Tensor, target_shape: tuple[int, ...], temporal_dim: int) -> torch.Tensor:
    """Broadcast or interpolate a temporal, spatial, or full ComfyUI noise mask onto ``target_shape``."""
    ndim = len(target_shape)
    t_len = target_shape[temporal_dim]
    m = mask
    if m.ndim == 0 or m.ndim > ndim or (m.ndim == 1 and m.shape[0] != t_len):
        raise ValueError(
            f"H3 FreeNoise: noise_mask shape {tuple(mask.shape)} is incompatible with target {target_shape}"
        )
    if m.ndim == 1 and m.shape[0] == t_len:
        shape = [1] * ndim
        shape[temporal_dim] = t_len
        return torch.broadcast_to(m.view(*shape), target_shape)
    if (
        m.ndim == 2
        and m.shape[0] in (1, target_shape[0])
        and m.shape[1] == t_len
        and (ndim < 4 or tuple(m.shape) != tuple(target_shape[-2:]))
    ):
        shape = [1] * ndim
        shape[0] = m.shape[0]
        shape[temporal_dim] = t_len
        return torch.broadcast_to(m.view(*shape), target_shape)
    if m.ndim == 3 and temporal_dim == 2:
        # Exact latent-grid `[T, H, W]` or `[1, H, W]` mask
        if m.shape[0] in (1, t_len) and tuple(m.shape[1:]) == tuple(target_shape[3:]):
            return torch.broadcast_to(m.view(1, 1, m.shape[0], m.shape[1], m.shape[2]), target_shape)
        # Pure temporal `[B, 1, T]` or `[1, C, T]` mask
        if m.shape[0] in (1, target_shape[0]) and m.shape[1] in (1, target_shape[1]) and m.shape[2] == t_len:
            return torch.broadcast_to(m.view(m.shape[0], m.shape[1], t_len, 1, 1), target_shape)
    if m.ndim == ndim:
        try:
            return torch.broadcast_to(m, target_shape)
        except RuntimeError:
            pass
    if ndim in (4, 5) and m.ndim >= 2:
        return _reshape_mask_fallback(m, target_shape)
    raise ValueError(
        f"H3 FreeNoise: noise_mask shape {tuple(mask.shape)} is incompatible with target {target_shape}"
    )


def _apply_frozen_video_regions(
    noise: torch.Tensor,
    *,
    context_tokens: int = 0,
    ending_tokens: int = 0,
    noise_mask: torch.Tensor | None = None,
) -> torch.Tensor:
    ctx = _check_int(context_tokens, "context_tokens")
    end = _check_int(ending_tokens, "ending_tokens")
    if ctx < 0 or end < 0:
        raise ValueError("H3 FreeNoise: context_tokens and ending_tokens must be >= 0")
    if ctx == 0 and end == 0 and noise_mask is None:
        return noise

    out = noise.clone()
    t_len = out.shape[2]
    if ctx > 0:
        out[:, :, : min(ctx, t_len)] = 0
    if end > 0:
        out[:, :, max(0, t_len - end) :] = 0
    if noise_mask is not None:
        m = _broadcast_mask(noise_mask.to(device=out.device), tuple(out.shape), temporal_dim=2)
        out = torch.where(m <= 0, torch.zeros_like(out), out)
    return out


def _apply_frozen_audio_regions(
    noise: torch.Tensor,
    *,
    carried_ticks: int = 0,
    carried_start_tick: int = 0,
    ending_ticks: int = 0,
    ending_start_tick: int | None = None,
    noise_mask: torch.Tensor | None = None,
) -> torch.Tensor:
    c_ticks = _check_int(carried_ticks, "carried_ticks")
    c_start = _check_int(carried_start_tick, "carried_start_tick")
    e_ticks = _check_int(ending_ticks, "ending_ticks")
    if c_ticks < 0 or c_start < 0 or e_ticks < 0:
        raise ValueError("H3 FreeNoise: audio tick counts must be >= 0")
    if c_ticks == 0 and e_ticks == 0 and noise_mask is None:
        return noise

    out = noise.clone()
    total_ticks = out.shape[-1]
    if c_ticks > 0 and c_start < total_ticks:
        out[..., c_start : min(total_ticks, c_start + c_ticks)] = 0
    if e_ticks > 0:
        start = max(0, total_ticks - e_ticks) if ending_start_tick is None else max(0, int(ending_start_tick))
        if start < total_ticks:
            out[..., start : min(total_ticks, start + e_ticks)] = 0
    if noise_mask is not None:
        m = _broadcast_mask(noise_mask.to(device=out.device), tuple(out.shape), temporal_dim=out.ndim - 1)
        out = torch.where(m <= 0, torch.zeros_like(out), out)
    return out


def build_freenoise_video_latent(
    video_or_shape: torch.Tensor | Sequence[int],
    seed: int = 0,
    *,
    window_tokens: int | None = None,
    window_frames: int | None = None,
    overlap_tokens: int | None = None,
    overlap_frames: int | None = None,
    context_tokens: int = 0,
    ending_tokens: int = 0,
    noise_mask: torch.Tensor | None = None,
    phase_offset: int = 0,
    cycle_permutations: Sequence[Sequence[int]] | torch.Tensor | None = None,
    base_bank: torch.Tensor | None = None,
    base_noise: torch.Tensor | None = None,
    dtype: torch.dtype | None = None,
    device: torch.device | str | None = None,
) -> torch.Tensor:
    """Build an H3 phase-preserving FreeNoise video noise tensor ``[B, C, T, H, W]``.

    When ``window_tokens == 0`` or ``window_frames == 0``:
    - If ``base_noise`` is supplied (and no explicit mask/context zeroing is requested), returns
      ``base_noise`` unchanged (exact pass-through).
    - Otherwise draws deterministic i.i.d. ``N(0, 1)`` noise from an isolated local
      ``torch.Generator`` with zero global RNG side-effects.
    """
    if torch.is_tensor(video_or_shape):
        shape = tuple(int(d) for d in video_or_shape.shape)
        target_dtype = video_or_shape.dtype if dtype is None else dtype
        target_device = video_or_shape.device if device is None else torch.device(device)
    else:
        shape = tuple(_check_int(int(d), "shape_dim") for d in video_or_shape)
        target_dtype = torch.float32 if dtype is None else dtype
        target_device = torch.device("cpu") if device is None else torch.device(device)

    if len(shape) != 5:
        raise ValueError(f"H3 FreeNoise: expected 5D video shape (B, C, T, H, W), got {shape}")
    b_sz, c_sz, t_sz, h_sz, w_sz = shape
    if b_sz < 1 or c_sz < 1 or t_sz < 0 or h_sz < 1 or w_sz < 1:
        raise ValueError(f"H3 FreeNoise: invalid 5D video dimensions {shape}")

    eff_win, eff_ov = resolve_window_and_overlap(
        window_tokens=window_tokens,
        window_frames=window_frames,
        overlap_tokens=overlap_tokens,
        overlap_frames=overlap_frames,
    )

    if eff_win == 0:
        if base_noise is not None:
            if tuple(base_noise.shape) != shape:
                raise ValueError(
                    f"H3 FreeNoise: base_noise shape {tuple(base_noise.shape)} does not match {shape}"
                )
            out = base_noise.to(device=target_device, dtype=target_dtype)
            return _apply_frozen_video_regions(
                out, context_tokens=context_tokens, ending_tokens=ending_tokens, noise_mask=noise_mask
            )
        gen_iid = _derive_generator(seed, _STREAM_VIDEO_IID)
        raw = torch.randn(shape, dtype=torch.float32, device="cpu", generator=gen_iid)
        out = raw.to(device=target_device, dtype=target_dtype)
        return _apply_frozen_video_regions(
            out, context_tokens=context_tokens, ending_tokens=ending_tokens, noise_mask=noise_mask
        )

    if t_sz == 0:
        return torch.empty(shape, dtype=target_dtype, device=target_device)

    schedule = build_freenoise_schedule(
        t_sz,
        seed,
        window_tokens=eff_win,
        overlap_tokens=eff_ov,
        phase_offset=phase_offset,
        cycle_permutations=cycle_permutations,
    )
    m_cycles = schedule.window_cycles

    if base_bank is not None:
        expected_bank = (b_sz, c_sz, m_cycles * TOKENS_PER_CYCLE, h_sz, w_sz)
        if tuple(base_bank.shape) != expected_bank:
            raise ValueError(
                f"H3 FreeNoise: base_bank shape {tuple(base_bank.shape)} != expected {expected_bank}"
            )
        bank = base_bank.to(device=target_device, dtype=torch.float32).reshape(
            b_sz, c_sz, m_cycles, TOKENS_PER_CYCLE, h_sz, w_sz
        )
    else:
        gen_bank = _derive_generator(seed, _STREAM_VIDEO_BANK)
        bank_cpu = torch.randn(
            (b_sz, c_sz, m_cycles, TOKENS_PER_CYCLE, h_sz, w_sz),
            dtype=torch.float32,
            device="cpu",
            generator=gen_bank,
        )
        bank = bank_cpu.to(device=target_device)

    weights_dev = schedule.weights.to(device=target_device, dtype=torch.float32)
    phases_cpu = schedule.phases
    out_fp32 = torch.empty(shape, dtype=torch.float32, device=target_device)

    # Synthesize each H3 temporal phase class (0..4) separately via BLAS GEMM so Phase-0
    # still-keyframe tokens and Phases 1..4 motion tokens never mix by construction.
    for phase in range(TOKENS_PER_CYCLE):
        t_idx_cpu = (phases_cpu == phase).nonzero(as_tuple=False).flatten()
        if t_idx_cpu.numel() == 0:
            continue
        t_idx = t_idx_cpu.to(device=target_device)
        w_phase = weights_dev.index_select(0, t_idx)  # [T_p, M]
        bank_phase = bank[:, :, :, phase, :, :]       # [B, C, M, H, W]
        synthesized = torch.einsum("tm,bcmhw->bcthw", w_phase, bank_phase)
        out_fp32.index_copy_(2, t_idx, synthesized)

    out = out_fp32.to(dtype=target_dtype)
    return _apply_frozen_video_regions(
        out, context_tokens=context_tokens, ending_tokens=ending_tokens, noise_mask=noise_mask
    )


def _build_synced_audio_noise(
    audio_shape: tuple[int, int, int, int],
    seed: int,
    *,
    video_tokens: int,
    window_tokens: int,
    overlap_tokens: int,
    phase_offset: int = 0,
    cycle_permutations: Sequence[Sequence[int]] | torch.Tensor | None = None,
    target_dtype: torch.dtype,
    target_device: torch.device,
) -> torch.Tensor:
    """Reschedule 40 Hz audio tick noise synchronized 1:1 with H3 video 17f cycles."""
    b_sz, c_a, s_a, total_ticks = audio_shape
    if total_ticks == 0:
        return torch.empty(audio_shape, dtype=target_dtype, device=target_device)

    p_off = _check_int(phase_offset, "phase_offset") % TOKENS_PER_CYCLE
    frame_off_10 = sum(timing.FRAME_PER_TOKEN[:p_off]) * 10
    ticks_idx = torch.arange(total_ticks, dtype=torch.long)
    # Exact rational 24fps-to-40Hz midpoint mapping shifted by `phase_offset`'s intra-cycle frame start:
    # f_global(a) = sum(FRAME_PER_TOKEN[:p_off]) + (a + 0.5) * 24 / 40 = (frame_off_10 + 6a + 3) / 10.
    scaled = 6 * ticks_idx + 3 + frame_off_10
    q_audio = scaled // (FRAMES_PER_CYCLE * 10)   # // 170
    r10 = scaled % (FRAMES_PER_CYCLE * 10)        # in [0, 170)
    tau = r10 // 6                                # local tick slot in [0, 28], strictly +1 per tick
    phase_audio = torch.where(
        r10 < 10,
        torch.zeros_like(r10),
        1 + (r10 - 10) // 40,
    )
    g_sync = q_audio * TOKENS_PER_CYCLE + phase_audio
    t_sync = (g_sync - p_off).clamp_min(0)
    needed_tokens = max(int(video_tokens), int(t_sync.max().item()) + 1)

    schedule = build_freenoise_schedule(
        needed_tokens,
        seed,
        window_tokens=window_tokens,
        overlap_tokens=overlap_tokens,
        phase_offset=p_off,
        cycle_permutations=cycle_permutations,
    )
    m_cycles = schedule.window_cycles

    gen_audio = _derive_generator(seed, _STREAM_AUDIO_SYNC)
    audio_bank = torch.randn(
        (b_sz, c_a, s_a, m_cycles, AUDIO_TICKS_PER_CYCLE_MAX),
        dtype=torch.float32,
        device="cpu",
        generator=gen_audio,
    ).to(device=target_device)

    tau_dev = tau.to(device=target_device)
    t_sync_dev = t_sync.to(device=target_device)
    w_ticks = schedule.weights.to(device=target_device, dtype=torch.float32).index_select(0, t_sync_dev)  # [T_a, M]
    gathered = audio_bank.index_select(-1, tau_dev)  # [B, C_a, S_a, M, T_a]
    blended = (gathered * w_ticks.transpose(0, 1).view(1, 1, 1, m_cycles, total_ticks)).sum(dim=3)
    return blended.to(dtype=target_dtype)


def _wrap_av_pair(video_noise: torch.Tensor, audio_noise: torch.Tensor, prefer_nested: bool):
    if prefer_nested:
        try:
            import comfy.nested_tensor
            return comfy.nested_tensor.NestedTensor((video_noise, audio_noise))
        except ImportError:
            pass
    return (video_noise, audio_noise)


def _extract_av_streams(latent, noise_mask=None):
    """Extract ``(video, audio, v_mask, a_mask, prefer_nested)`` from dict, NestedTensor, or 2-tuple."""
    effective_mask = noise_mask
    if isinstance(latent, dict):
        if "samples" not in latent:
            raise ValueError("H3 FreeNoise: latent dict must contain 'samples'")
        samples = latent["samples"]
        if effective_mask is None:
            effective_mask = latent.get("noise_mask")
    else:
        samples = latent

    is_nested = bool(getattr(samples, "is_nested", False))
    if is_nested:
        tensors = tuple(samples.unbind() if hasattr(samples, "unbind") else samples.tensors)
    elif isinstance(samples, (tuple, list)):
        tensors = tuple(samples)
    else:
        raise ValueError("H3 FreeNoise: build_freenoise_av_noise expects an H3 nested (video, audio) latent")

    if len(tensors) != 2 or tensors[0].ndim != 5 or tensors[1].ndim != 4:
        raise ValueError(
            "H3 FreeNoise: expected (5D video [B, C, T, H, W], 4D audio [B, C_a, 2, T_a]) streams"
        )
    video, audio = tensors[0], tensors[1]

    v_mask = a_mask = None
    if effective_mask is not None:
        if getattr(effective_mask, "is_nested", False):
            m_parts = tuple(
                effective_mask.unbind() if hasattr(effective_mask, "unbind") else effective_mask.tensors
            )
            v_mask = m_parts[0] if len(m_parts) >= 1 else None
            a_mask = m_parts[1] if len(m_parts) >= 2 else None
        elif isinstance(effective_mask, (tuple, list)) and len(effective_mask) == 2:
            v_mask, a_mask = effective_mask[0], effective_mask[1]
        elif torch.is_tensor(effective_mask) and effective_mask.ndim >= 1:
            v_mask = effective_mask

    return video, audio, v_mask, a_mask, (is_nested or isinstance(latent, dict))


def build_freenoise_av_noise(
    latent,
    seed: int = 0,
    *,
    window_tokens: int | None = None,
    window_frames: int | None = None,
    overlap_tokens: int | None = None,
    overlap_frames: int | None = None,
    reschedule_audio: bool = False,
    context_frames: int = 0,
    ending_frames: int = 0,
    context_tokens: int = 0,
    ending_tokens: int = 0,
    noise_mask=None,
    phase_offset: int = 0,
    cycle_permutations: Sequence[Sequence[int]] | torch.Tensor | None = None,
    base_noise=None,
):
    """Build joint MiniMax H3 ``(video_noise, audio_noise)`` (as ``NestedTensor`` when available).

    - ``reschedule_audio=False`` (default): video uses H3 phase-stratified FreeNoise while audio
      draws independent i.i.d. ``N(0, 1)`` noise (or preserves incoming ``base_noise`` audio when
      provided) so speech and musical transients never echo across windows.
    - ``reschedule_audio=True``: synchronizes 40 Hz audio tick noise with the exact video cycle
      permutations and overlap weights via rational ``24 fps <-> 40 Hz`` tick mapping.
    - Strictly zeros ``:ctx_tok`` / ``noise_mask == 0`` frozen prefix and ending regions.
    """
    video, audio, v_mask, a_mask, prefer_nested = _extract_av_streams(latent, noise_mask=noise_mask)

    ctx_f = _check_int(context_frames, "context_frames")
    end_f = _check_int(ending_frames, "ending_frames")
    ctx_tok = _check_int(context_tokens, "context_tokens")
    end_tok = _check_int(ending_tokens, "ending_tokens")
    carried_ticks = 0
    ending_ticks = 0
    ending_audio_start = None

    if ctx_f > 0:
        ctx_tok = max(ctx_tok, timing.tokens_for_frames(ctx_f))
        carried_ticks = timing.ticks_for_frames(ctx_f)
    if end_f > 0:
        end_tok = max(end_tok, timing.tokens_for_frames(end_f))
        ending_ticks = timing.ticks_for_frames(end_f)
        ending_audio_start = timing.audio_tail_start(
            timing.frames_for_tokens(video.shape[2]), int(audio.shape[-1]), end_f
        )

    eff_win, eff_ov = resolve_window_and_overlap(
        window_tokens=window_tokens,
        window_frames=window_frames,
        overlap_tokens=overlap_tokens,
        overlap_frames=overlap_frames,
    )

    base_v = base_a = None
    if base_noise is not None:
        if getattr(base_noise, "is_nested", False):
            b_parts = tuple(base_noise.unbind() if hasattr(base_noise, "unbind") else base_noise.tensors)
            base_v, base_a = b_parts[0], b_parts[1]
        elif isinstance(base_noise, (tuple, list)) and len(base_noise) == 2:
            base_v, base_a = base_noise[0], base_noise[1]
        else:
            raise ValueError("H3 FreeNoise: base_noise for AV must be a NestedTensor or (video, audio) pair")

    if eff_win == 0 and base_noise is not None and ctx_tok == 0 and end_tok == 0 and v_mask is None and a_mask is None:
        return base_noise

    v_noise = build_freenoise_video_latent(
        video,
        seed,
        window_tokens=eff_win,
        overlap_tokens=eff_ov,
        context_tokens=ctx_tok,
        ending_tokens=end_tok,
        noise_mask=v_mask,
        phase_offset=phase_offset,
        cycle_permutations=cycle_permutations,
        base_noise=base_v,
    )

    audio_shape = tuple(int(d) for d in audio.shape)
    if eff_win == 0 or not reschedule_audio:
        if base_a is not None:
            a_raw = base_a.to(device=audio.device, dtype=audio.dtype)
        else:
            gen_a = _derive_generator(seed, _STREAM_AUDIO_IID)
            a_raw = torch.randn(
                audio_shape, dtype=torch.float32, device="cpu", generator=gen_a
            ).to(device=audio.device, dtype=audio.dtype)
    else:
        a_raw = _build_synced_audio_noise(
            audio_shape,
            seed,
            video_tokens=int(video.shape[2]),
            window_tokens=eff_win,
            overlap_tokens=eff_ov,
            phase_offset=phase_offset,
            cycle_permutations=cycle_permutations,
            target_dtype=audio.dtype,
            target_device=audio.device,
        )

    a_noise = _apply_frozen_audio_regions(
        a_raw,
        carried_ticks=carried_ticks,
        ending_ticks=ending_ticks,
        ending_start_tick=ending_audio_start,
        noise_mask=a_mask,
    )
    return _wrap_av_pair(v_noise, a_noise, prefer_nested=prefer_nested)


@dataclass(frozen=True)
class H3FreeNoise:
    """ComfyUI ``CustomNoise`` object compatible with ``SamplerCustomAdvanced`` and ``H3C_DiskCache``."""

    seed: int
    window_tokens: int | None = DEFAULT_WINDOW_TOKENS
    overlap_tokens: int | None = None
    reschedule_audio: bool = False
    window_frames: int | None = None
    overlap_frames: int | None = None
    phase_offset: int = 0

    def generate_noise(self, input_latent: dict):
        if not isinstance(input_latent, dict) or "samples" not in input_latent:
            raise ValueError("H3FreeNoise.generate_noise expects a ComfyUI latent dict with 'samples'")
        samples = input_latent["samples"]
        mask = input_latent.get("noise_mask")
        if getattr(samples, "is_nested", False) or isinstance(samples, (tuple, list)):
            return build_freenoise_av_noise(
                input_latent,
                self.seed,
                window_tokens=self.window_tokens,
                window_frames=self.window_frames,
                overlap_tokens=self.overlap_tokens,
                overlap_frames=self.overlap_frames,
                reschedule_audio=self.reschedule_audio,
                noise_mask=mask,
                phase_offset=self.phase_offset,
            )
        if torch.is_tensor(samples) and samples.ndim == 5:
            return build_freenoise_video_latent(
                samples,
                self.seed,
                window_tokens=self.window_tokens,
                window_frames=self.window_frames,
                overlap_tokens=self.overlap_tokens,
                overlap_frames=self.overlap_frames,
                noise_mask=mask,
                phase_offset=self.phase_offset,
            )
        raise ValueError(
            "H3FreeNoise.generate_noise expects an H3 nested AV latent or a 5D video latent"
        )


def make_custom_noise(
    seed: int,
    *,
    window_tokens: int | None = None,
    window_frames: int | None = None,
    overlap_tokens: int | None = None,
    overlap_frames: int | None = None,
    reschedule_audio: bool = False,
    phase_offset: int = 0,
) -> H3FreeNoise:
    """Create a ``CustomNoise`` instance for ComfyUI ``SamplerCustomAdvanced``."""
    return H3FreeNoise(
        seed=_check_int(seed, "seed"),
        window_tokens=DEFAULT_WINDOW_TOKENS if (window_tokens is None and window_frames is None) else window_tokens,
        overlap_tokens=overlap_tokens,
        reschedule_audio=bool(reschedule_audio),
        window_frames=window_frames,
        overlap_frames=overlap_frames,
        phase_offset=_check_int(phase_offset, "phase_offset"),
    )


def patch_model_freenoise(
    model,
    *,
    window_tokens: int | None = None,
    window_frames: int | None = None,
    overlap_tokens: int | None = None,
    overlap_frames: int | None = None,
    reschedule_audio: bool = False,
    seed_offset: int = 0,
    phase_offset: int = 0,
):
    """Attach an ``OUTER_SAMPLE`` FreeNoise wrapper to a ComfyUI ``ModelPatcher``.

    Compatible with ``SamplerCustomAdvanced`` (``RandomNoise`` or ``H3FreeNoise``) and both packed
    and nested H3 AV latents. When ``window_frames == 0`` or ``window_tokens == 0``, returns
    ``model`` unchanged (exact pass-through).
    """
    eff_win, eff_ov = resolve_window_and_overlap(
        window_tokens=window_tokens,
        window_frames=window_frames,
        overlap_tokens=overlap_tokens,
        overlap_frames=overlap_frames,
    )
    if eff_win == 0:
        return model

    import comfy.patcher_extension as pe
    import comfy.utils
    from comfy.nested_tensor import NestedTensor

    s_off = _check_int(seed_offset, "seed_offset")
    p_off = _check_int(phase_offset, "phase_offset")
    sync_audio = bool(reschedule_audio)

    m = model.clone()
    # Replace any existing FreeNoise wrapper cleanly so re-patching never stacks duplicates.
    t_opts = m.model_options.setdefault("transformer_options", {})
    wrappers_map = t_opts.setdefault("wrappers", {}).setdefault(pe.WrappersMP.OUTER_SAMPLE, {})
    wrappers_map.pop(WRAPPER_KEY, None)
    m.model_options["h3c_freenoise"] = {
        "window_tokens": eff_win,
        "overlap_tokens": eff_ov,
        "reschedule_audio": sync_audio,
        "seed_offset": s_off,
        "phase_offset": p_off,
    }

    def outer_sample_wrapper(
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
        eff_seed = (0 if seed is None else int(seed)) + s_off
        preserve_audio = (seed is None) and (not sync_audio)

        # Preserve DisableNoise (Noise_EmptyNoise) / SamplerCustom(add_noise=False) all-zero noise tensors
        # unchanged so multi-stage split-sigma passes never get corrupted with fresh unit-variance noise.
        is_empty_noise = (
            all(int(torch.count_nonzero(t).item()) == 0 for t in noise.unbind())
            if getattr(noise, "is_nested", False)
            else (torch.is_tensor(noise) and int(torch.count_nonzero(noise).item()) == 0)
        )
        if is_empty_noise:
            noise_out = noise
        elif getattr(noise, "is_nested", False):
            v_in, a_in = noise.unbind()
            v_mask = a_mask = None
            if denoise_mask is not None and getattr(denoise_mask, "is_nested", False):
                m_parts = denoise_mask.unbind()
                v_mask = m_parts[0] if len(m_parts) >= 1 else None
                a_mask = m_parts[1] if len(m_parts) >= 2 else None
            noise_out = build_freenoise_av_noise(
                noise,
                eff_seed,
                window_tokens=eff_win,
                overlap_tokens=eff_ov,
                reschedule_audio=sync_audio,
                noise_mask=(v_mask, a_mask) if (v_mask is not None or a_mask is not None) else None,
                phase_offset=p_off,
                base_noise=(v_in, a_in) if preserve_audio else None,
            )
        elif latent_shapes is not None and len(latent_shapes) >= 2 and len(latent_shapes[0]) == 5:
            streams = list(comfy.utils.unpack_latents(noise, latent_shapes))
            mask_streams = (
                list(comfy.utils.unpack_latents(denoise_mask, latent_shapes))
                if denoise_mask is not None
                else [None] * len(streams)
            )
            v_fn, a_fn = build_freenoise_av_noise(
                (streams[0], streams[1]),
                eff_seed,
                window_tokens=eff_win,
                overlap_tokens=eff_ov,
                reschedule_audio=sync_audio,
                noise_mask=(mask_streams[0], mask_streams[1]),
                phase_offset=p_off,
                base_noise=(streams[0], streams[1]) if preserve_audio else None,
            )
            if not isinstance(v_fn, torch.Tensor):
                v_fn, a_fn = v_fn.unbind()
            streams[0] = v_fn.to(device=noise.device, dtype=noise.dtype)
            streams[1] = a_fn.to(device=noise.device, dtype=noise.dtype)
            noise_out, _ = comfy.utils.pack_latents(streams)
        else:
            if latent_shapes is not None and len(latent_shapes) == 1 and len(latent_shapes[0]) == 5 and noise.ndim != 5:
                v_in = comfy.utils.unpack_latents(noise, latent_shapes)[0]
                m_in = comfy.utils.unpack_latents(denoise_mask, latent_shapes)[0] if denoise_mask is not None else None
                v_fn = build_freenoise_video_latent(
                    v_in,
                    eff_seed,
                    window_tokens=eff_win,
                    overlap_tokens=eff_ov,
                    noise_mask=m_in,
                    phase_offset=p_off,
                )
                noise_out, _ = comfy.utils.pack_latents([v_fn.to(device=noise.device, dtype=noise.dtype)])
            elif torch.is_tensor(noise) and noise.ndim == 5:
                noise_out = build_freenoise_video_latent(
                    noise,
                    eff_seed,
                    window_tokens=eff_win,
                    overlap_tokens=eff_ov,
                    noise_mask=denoise_mask,
                    phase_offset=p_off,
                )
            else:
                noise_out = noise

        result = executor(
            noise_out,
            latent_image,
            sampler,
            sigmas,
            denoise_mask,
            callback,
            disable_pbar,
            seed,
            latent_shapes=latent_shapes,
        )

        # Preserve exact carryErr == 0.0 on unprotected samplers (when H3C_ContinuityProtection is
        # active, its own OUTER_SAMPLE wrapper restores originals and records its receipt digest).
        guider_opts = getattr(getattr(executor, "class_obj", None), "model_options", None) or {}
        is_protected = bool(m.model_options.get("h3c_protection") or guider_opts.get("h3c_protection"))
        if not is_protected and denoise_mask is not None and latent_image is not None:
            if (
                getattr(result, "is_nested", False)
                and getattr(latent_image, "is_nested", False)
                and getattr(denoise_mask, "is_nested", False)
            ):
                restored = []
                for out_s, clean_s, mask_s in zip(result.unbind(), latent_image.unbind(), denoise_mask.unbind()):
                    mk = _broadcast_mask(mask_s.to(device=out_s.device), tuple(out_s.shape), out_s.ndim - 1 if out_s.ndim == 4 else 2)
                    restored.append(torch.where(mk <= 0, clean_s.to(device=out_s.device, dtype=out_s.dtype), out_s))
                result = NestedTensor(tuple(restored))
            elif (
                torch.is_tensor(result)
                and torch.is_tensor(latent_image)
                and torch.is_tensor(denoise_mask)
                and result.shape == latent_image.shape
            ):
                mk = (
                    denoise_mask.to(device=result.device)
                    if denoise_mask.shape == result.shape
                    else _broadcast_mask(denoise_mask.to(device=result.device), tuple(result.shape), temporal_dim=2)
                )
                result = torch.where(mk <= 0, latent_image.to(device=result.device, dtype=result.dtype), result)
        return result

    pe.add_wrapper_with_key(
        pe.WrappersMP.OUTER_SAMPLE,
        WRAPPER_KEY,
        outer_sample_wrapper,
        m.model_options,
        is_model_options=True,
    )
    return m
