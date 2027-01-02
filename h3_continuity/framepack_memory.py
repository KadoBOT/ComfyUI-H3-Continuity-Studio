"""FramePack multi-scale hierarchical visual memory pyramid and inverted milestone planner.

Adapts *FramePack: Frame Context Packing and Drift Prevention in Next-Frame-Prediction Video
Diffusion Models* (Zhang & Agrawala, NeurIPS 2025, arXiv:2504.12626) and *StreamingT2V* dual
CAM/APM memory (CVPR 2025) to MiniMax H3's packed-sequence DiT (`PackedLayout`, `patch_size=(1, 2, 2)`):

- **Tier 0 (Immutable APM Scene/Location Root)**: Clean scene-root establishment Phase-0
  (`t % 5 == 0`, 1-frame still-phase) latent token at `1x` (`H x W`, stepping down to `H/2 x W/2`
  only when a tight token budget requires), locking baseline lighting, color palette, and room
  geometry so exposure/color drift never compounds across 10-50+ clip scenes.
- **Tier 1 (Episodic Multi-Angle Mid-History Landmarks)**: Selects top-K diverse historical clips
  via greedy submodular **Novelty + Entity Coverage + Exponential Recency** scoring (zero-VAE 8x8
  linear-RGB cosine novelty `1 - cos(g_i, g_selected)`, scheduled Cast/entity coverage gain, and
  recency decay), extracts clean Phase-0 (`t % 5 == 0`) 1-frame latent tokens, phase-stabilizes
  their per-channel mean/std to Tier 0 so mid-chain drift is stripped out, and spatially area-pools
  them to **`H/2 x W/2`** (snapped to even multiples of 2 for `patch_size=(1, 2, 2)` -> 4x fewer
  spatial DiT tokens per frame, 8x fewer than a 2-token 5f slice).
- **Tier 2 (CAM Working Horizon)**: Immediate preceding cut tail window (`2` tokens = `5f`) or
  pre-carry horizon window at full `1x` (`H x W`) spatial resolution for local detail continuity.
- **Inverted Anti-Drift Milestone Keyframe Planner (`plan_inverted_milestones`)**: Pure planner
  identifying periodic milestone anchor boxes (`1, 1+K, 1+2K...`) across continuous/same-scene
  spans and emitting exact bidirectional `last_frame` endpoint guide specifications.
"""

from __future__ import annotations

from collections import OrderedDict
import json
import math
import os
import threading
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

import torch
import torch.nn.functional as F

from . import layers, story_bible, store, timeline as rules, timing

PATCH_SIZE: tuple[int, int, int] = (1, 2, 2)
DEFAULT_MAX_FULL_FRAME_TOKENS: float = 6.0
DEFAULT_MAX_TIER1_LANDMARKS: int = 6
TIER1_SPATIAL_SCALE: int = 2
TIER1_DISTANT_SCALE: int = 4
DEFAULT_RECENCY_HALF_LIFE: float = 12.0
DEFAULT_RECENCY_FLOOR: float = 0.25
DEFAULT_STABILIZE_STRENGTH: float = 1.0

# Greedy submodular Tier-1 scoring weights
NOVELTY_WEIGHT: float = 0.55
ENTITY_WEIGHT: float = 0.65
RECENCY_WEIGHT: float = 0.25
PIN_BONUS: float = 1.00
DUPLICATE_NOVELTY_THRESHOLD: float = 0.03
DUPLICATE_PENALTY: float = 0.35

# Exact 24-ch H3 video latent -> 3D linear RGB projection matching comfy/latent_formats.py MiniMaxH3Video.
_H3_LATENT_RGB_FACTORS = torch.tensor([
    [-0.018555,  0.024344, -0.017536],
    [ 0.150164,  0.137244,  0.129221],
    [ 0.027367, -0.050369, -0.208606],
    [-0.000793, -0.164622, -0.323161],
    [-0.048556,  0.013970, -0.074286],
    [ 0.011740,  0.014172, -0.006906],
    [ 0.061517,  0.061212,  0.110025],
    [ 0.035321,  0.086879,  0.110059],
    [-0.017426,  0.002997,  0.035356],
    [ 0.531539,  0.548819,  0.624404],
    [-0.024968, -0.040234, -0.034302],
    [-0.032549, -0.029096, -0.017221],
    [ 0.022609,  0.020286,  0.050661],
    [-0.084001, -0.038131, -0.020805],
    [-0.018830,  0.010412,  0.061120],
    [ 0.020777,  0.011196, -0.030994],
    [-0.008390, -0.012201, -0.025687],
    [-0.013281, -0.002924,  0.006331],
    [ 0.000260,  0.001833, -0.011038],
    [ 0.105471,  0.100482,  0.132106],
    [ 0.016529,  0.015213,  0.009999],
    [-0.014015, -0.017438, -0.019134],
    [-0.033787, -0.009984, -0.019725],
    [ 0.004224,  0.017284,  0.027196],
], dtype=torch.float32)  # [24, 3]
_H3_LATENT_RGB_BIAS = torch.tensor([0.057426, -0.022078, -0.071449], dtype=torch.float32)  # [3]


# ---------------------------------------------------------------------------
# Spatial Geometry & Patch-Token Math (`patch_size = (1, 2, 2)`)
# ---------------------------------------------------------------------------


def even_spatial_dims(
    latent_h: int,
    latent_w: int,
    scale: int = 1,
    patch_size: tuple[int, int, int] = PATCH_SIZE,
) -> tuple[int, int]:
    """Return `(h_even, w_even)` divisible by `(ph, pw)` (`(2, 2)`) at spatial reduction `1 / scale`.

    - `scale == 1`: rounds odd dimensions up to the next multiple of `ph`/`pw` (matching ComfyUI's
      `pad_to_patch_size(video_x, (1, 2, 2))` on target video latents, e.g. `45x80 -> 46x80`).
    - `scale >= 2`: snaps `(latent_h // scale, latent_w // scale)` down to multiples of `ph`/`pw`
      with floor `ph`/`pw` (e.g. `80x144 -> 40x72`, `45x80 -> 22x40`, `34x60 -> 16x30`), ensuring
      every pooled block is strictly patchify-safe and never exceeds `1 / scale^2` full-frame tokens.
    """
    if scale < 1:
        raise ValueError(f"FramePack spatial scale must be >= 1; got {scale}")
    _, ph, pw = patch_size
    h = max(1, int(latent_h))
    w = max(1, int(latent_w))
    if scale == 1:
        th = max(ph, ((h + ph - 1) // ph) * ph)
        tw = max(pw, ((w + pw - 1) // pw) * pw)
        return th, tw
    th = max(ph, ((h // scale) // ph) * ph)
    tw = max(pw, ((w // scale) // pw) * pw)
    return th, tw


def dit_patch_tokens(
    latent_t: int,
    latent_h: int,
    latent_w: int,
    patch_size: tuple[int, int, int] = PATCH_SIZE,
) -> int:
    """Exact number of packed DiT `ref_img` rows produced by `patchify_video` for `(T, H, W)`."""
    pt, ph, pw = patch_size
    t, h, w = int(latent_t), int(latent_h), int(latent_w)
    if t <= 0 or h <= 0 or w <= 0:
        raise ValueError(f"Invalid latent dimensions ({t}, {h}, {w})")
    if t % pt != 0 or h % ph != 0 or w % pw != 0:
        raise ValueError(
            f"Latent dimensions ({t}, {h}, {w}) must be divisible by patch_size {patch_size}"
        )
    return (t // pt) * (h // ph) * (w // pw)


def full_frame_patch_tokens(
    latent_h: int,
    latent_w: int,
    patch_size: tuple[int, int, int] = PATCH_SIZE,
) -> int:
    """DiT patch tokens of one full-resolution (`1x`) H3 video latent frame."""
    eh, ew = even_spatial_dims(latent_h, latent_w, scale=1, patch_size=patch_size)
    return dit_patch_tokens(patch_size[0], eh, ew, patch_size=patch_size)


def pool_latent_spatial(
    video: torch.Tensor,
    scale: int = 1,
    patch_size: tuple[int, int, int] = PATCH_SIZE,
) -> torch.Tensor:
    """Area-pool or patch-pad `[B, 24, T, H, W]` video latent to even `(th, tw)` for `patch_size`."""
    if not isinstance(video, torch.Tensor) or video.ndim != 5:
        raise ValueError(f"Expected 5D [B, C, T, H, W] video latent, got {getattr(video, 'shape', None)}")
    b, c, t, h, w = video.shape
    th, tw = even_spatial_dims(h, w, scale=scale, patch_size=patch_size)
    if scale == 1:
        if h == th and w == tw:
            return video
        orig_dtype = video.dtype
        padded = F.pad(video.float().reshape(b * t, c, h, w), (0, tw - w, 0, th - h), mode="replicate")
        return padded.reshape(b, c, t, th, tw).to(dtype=orig_dtype)
    orig_dtype = video.dtype
    pooled = F.adaptive_avg_pool2d(video.float().reshape(b * t, c, h, w), (th, tw))
    return pooled.reshape(b, c, t, th, tw).to(dtype=orig_dtype)


# ---------------------------------------------------------------------------
# Phase-0 Extraction, Root Statistical Stabilization & 8x8 RGB Novelty
# ---------------------------------------------------------------------------


def extract_phase0_token(video: torch.Tensor, token_offset: int = 0) -> torch.Tensor:
    """Extract a clean 1-frame Phase-0 (`t % 5 == 0`) `[1, 24, 1, H, W]` slice from `video`.

    Snaps `token_offset` up to the first Phase-0 boundary at or after `token_offset` (matching
    `visual_memory.window_frame`) so carried prior-shot context (e.g. `token_offset=12` after 39f
    carry) is never sampled unless the clip ends before the next Phase-0 cycle.
    """
    if not isinstance(video, torch.Tensor) or video.ndim != 5 or video.shape[2] < 1:
        raise ValueError(f"Expected non-empty 5D video latent, got {getattr(video, 'shape', None)}")
    total_t = int(video.shape[2])
    snapped = ((max(0, int(token_offset)) + 4) // 5) * 5
    if snapped >= total_t:
        snapped = ((total_t - 1) // 5) * 5
    return video[:1, :, snapped : snapped + 1].clone()


def stabilize_phase0_to_root(
    landmark: torch.Tensor,
    root: torch.Tensor,
    *,
    strength: float = DEFAULT_STABILIZE_STRENGTH,
    clamp_std_only: bool = False,
) -> torch.Tensor:
    """Phase-aware per-channel mean/std alignment of `landmark` to clean Tier-0 `root`.

    Separates H3's `t % 5 == 0` (1-frame still phase) from `t % 5 != 0` (4-frame motion phase)
    so still-phase and motion-phase channel distributions are never cross-contaminated. Strips
    progressive exposure darkening, color tint burn, and contrast inflation from mid-chain shots
    while preserving 100% normalized spatial structure (`cos == 1.0`).
    """
    alpha = float(max(0.0, min(1.0, strength)))
    if alpha <= 0.0:
        return landmark
    if landmark.ndim != 5 or root.ndim != 5 or landmark.shape[1] != root.shape[1]:
        raise ValueError("landmark and root must be 5D [B, C, T, H, W] latents with matching channels")

    orig_dtype = landmark.dtype
    z = landmark.float()
    r = root.float().to(device=z.device)

    r_t = int(r.shape[2])
    r_p0 = [k for k in range(r_t) if k % 5 == 0] or [0]
    r_p1 = [k for k in range(r_t) if k % 5 != 0]

    r0 = r[:, :, r_p0]
    r0_mean = r0.mean(dim=(2, 3, 4), keepdim=True)
    r0_std = (r0 - r0_mean).std(dim=(2, 3, 4), unbiased=False, keepdim=True).clamp_min(1e-5)

    if r_p1:
        r1 = r[:, :, r_p1]
        r1_mean = r1.mean(dim=(2, 3, 4), keepdim=True)
        r1_std = (r1 - r1_mean).std(dim=(2, 3, 4), unbiased=False, keepdim=True).clamp_min(1e-5)
    else:
        r1_mean, r1_std = r0_mean, r0_std

    z_t = int(z.shape[2])
    p0 = [k for k in range(z_t) if k % 5 == 0]
    p1 = [k for k in range(z_t) if k % 5 != 0]
    out = z.clone()

    for idx, anc_mean, anc_std in ((p0, r0_mean, r0_std), (p1, r1_mean, r1_std)):
        if not idx:
            continue
        cur = z[:, :, idx]
        cur_mean = cur.mean(dim=(2, 3, 4), keepdim=True)
        centered = cur - cur_mean
        cur_std = centered.std(dim=(2, 3, 4), unbiased=False, keepdim=True).clamp_min(1e-5)
        goal_std = torch.minimum(cur_std, anc_std) if clamp_std_only else anc_std
        blended_std = cur_std + alpha * (goal_std - cur_std)
        blended_mean = cur_mean + alpha * (anc_mean - cur_mean)
        out[:, :, idx] = centered * (blended_std / cur_std) + blended_mean

    return out.to(dtype=orig_dtype)


def rgb8_signature(
    video: torch.Tensor,
    *,
    root: torch.Tensor | None = None,
    center_luma: bool = True,
) -> torch.Tensor:
    """Zero-VAE 8x8 linear-RGB framing & chromatic signature `g in R^192` on CPU.

    When `root` is supplied, phase-stabilizes `video` to `root` first so cumulative exposure/tint
    drift never masquerades as camera-angle novelty. Subtracting the scalar global mean brightness
    (`center_luma=True`) keeps both 2D spatial composition and RGB chromatic contrasts while being
    invariant to uniform brightness shifts.
    """
    src = extract_phase0_token(video, 0)
    if root is not None:
        src = stabilize_phase0_to_root(src, root, strength=1.0)
    z = src[:1].detach().float().cpu()  # [1, 24, 1, H, W]
    _, c, t, h, w = z.shape
    if c != 24:
        pooled = F.adaptive_avg_pool2d(z.reshape(t, c, h, w), (8, 8)).mean(dim=0)
        vec = (pooled - pooled.mean()) if center_luma else pooled
        return vec.reshape(-1)
    rgb = torch.einsum("bcthw,cd->btdhw", z, _H3_LATENT_RGB_FACTORS) + _H3_LATENT_RGB_BIAS.view(1, 1, 3, 1, 1)
    grid = F.adaptive_avg_pool2d(rgb.reshape(t, 3, h, w), (8, 8)).mean(dim=0)  # [3, 8, 8]
    if center_luma:
        grid = grid - grid.mean()
    return grid.reshape(-1)


def cosine_novelty(sig: torch.Tensor, selected_sigs: Sequence[torch.Tensor]) -> float:
    """Minimum `1 - cos(sig, s)` in `[0.0, 2.0]` against all already-selected signatures."""
    if not selected_sigs:
        return 1.0
    g = sig.detach().float().reshape(-1)
    g_norm = float(g.norm().item())
    min_nov = 2.0
    for other in selected_sigs:
        s = other.detach().float().reshape(-1)
        if s.shape != g.shape:
            continue
        s_norm = float(s.norm().item())
        if g_norm < 1e-5 and s_norm < 1e-5:
            nov = 0.0
        elif g_norm < 1e-5 or s_norm < 1e-5:
            nov = 1.0
        else:
            cos_val = float(torch.dot(g, s).item()) / (g_norm * s_norm)
            cos_val = max(-1.0, min(1.0, cos_val))
            nov = 1.0 - cos_val
        if nov < min_nov:
            min_nov = nov
    return 1.0 if min_nov > 1.9999 and not selected_sigs else float(min_nov)


def recency_weight(
    distance_clips: int,
    *,
    half_life: float = DEFAULT_RECENCY_HALF_LIFE,
    floor: float = DEFAULT_RECENCY_FLOOR,
) -> float:
    """Exponential recency score in `[floor, 1.0]` for a clip `distance_clips >= 1` steps back."""
    d = max(1, int(distance_clips))
    hl = max(1e-3, float(half_life))
    r_min = max(0.0, min(1.0, float(floor)))
    return float(r_min + (1.0 - r_min) * (2.0 ** (-(d - 1.0) / hl)))


# ---------------------------------------------------------------------------
# 3-Tier O(1) FramePack Pyramid Data Structures & Greedy Submodular Selector
# ---------------------------------------------------------------------------


@dataclass
class FramePackCandidate:
    """One historical shot candidate eligible for Tier-1 episodic landmark selection."""

    clip_index: int
    latent: torch.Tensor | None = None
    frame: int = 0
    token_offset: int = 0
    entities: frozenset[str] = field(default_factory=frozenset)
    pinned: bool = False
    label: str = ""
    signature: torch.Tensor | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class FramePackPyramid:
    """Packed 3-tier O(1) visual-memory pyramid ready for `minimax_refs` / `PackedLayout`."""

    blocks: list[dict[str, Any]]
    latents: list[torch.Tensor]
    total_dit_tokens: int
    budget_dit_tokens: int
    full_frame_tokens: int
    tier_counts: dict[int, int]
    selected_indices: list[int]


def select_tier1_landmarks(
    candidates: Sequence[FramePackCandidate],
    *,
    target_index: int,
    max_landmarks: int = DEFAULT_MAX_TIER1_LANDMARKS,
    max_dit_tokens: int | None = None,
    per_landmark_dit_tokens: int = 1,
    root_latent: torch.Tensor | None = None,
    seed_signatures: Sequence[torch.Tensor] = (),
    covered_entities: Iterable[str] = (),
    target_entities: Iterable[str] = (),
    recency_half_life: float = DEFAULT_RECENCY_HALF_LIFE,
    recency_floor: float = DEFAULT_RECENCY_FLOOR,
    scope: dict[str, Any] | None = None,
) -> list[FramePackCandidate]:
    """Greedy submodular Tier-1 selector combining 8x8 RGB cosine novelty, entity coverage & recency.

    Returns selected candidates sorted in chronological order (`story_bible.order_key` when `scope` is set,
    else `clip_index`).
    """
    if max_landmarks <= 0 or not candidates:
        return []
    token_cap = None if max_dit_tokens is None else max(0, int(max_dit_tokens))
    step_cost = max(1, int(per_landmark_dit_tokens))
    if token_cap is not None and token_cap < step_cost:
        return []

    target_ent = frozenset(str(e) for e in target_entities if e)
    covered = set(str(e) for e in covered_entities if e)
    all_scene_ent = set(covered) | set(target_ent)
    for cand in candidates:
        all_scene_ent.update(cand.entities)
    secondary_pool = all_scene_ent - target_ent
    ent_denom = max(1.0, float(len(target_ent)) + 0.35 * float(len(secondary_pool)))

    # Precompute 8x8 linear-RGB signatures once per candidate.
    sigs: list[torch.Tensor | None] = []
    for cand in candidates:
        if cand.signature is not None:
            sigs.append(cand.signature.detach().float().reshape(-1))
        elif cand.latent is not None:
            p0 = extract_phase0_token(cand.latent, cand.token_offset)
            sigs.append(rgb8_signature(p0, root=root_latent))
        else:
            sigs.append(None)

    active_sigs: list[torch.Tensor] = [s.detach().float().reshape(-1) for s in seed_signatures if s is not None]
    selected_positions: list[int] = []
    remaining = set(range(len(candidates)))
    used_tokens = 0

    limit = min(int(max_landmarks), len(candidates))
    for _ in range(limit):
        if token_cap is not None and used_tokens + step_cost > token_cap:
            break
        best_pos: int | None = None
        best_key: tuple[float, int] = (-1e18, -1)

        for pos in remaining:
            cand = candidates[pos]
            sig = sigs[pos]
            if sig is not None and active_sigs:
                nov = cosine_novelty(sig, active_sigs)
            elif sig is not None:
                nov = 1.0
            else:
                # Metadata fallback when disk latents are unavailable: spread selections evenly in time.
                chosen_indices = [candidates[p].clip_index for p in selected_positions]
                if not chosen_indices:
                    nov = 0.5
                else:
                    min_gap = min(abs(cand.clip_index - ci) for ci in chosen_indices)
                    nov = min(1.0, float(min_gap) / 4.0)

            new_target = len((cand.entities & target_ent) - covered)
            new_secondary = len((cand.entities - target_ent) - covered)
            ent_gain = (float(new_target) + 0.35 * float(new_secondary)) / ent_denom

            dist = max(1, int(target_index) - int(cand.clip_index))
            rec = recency_weight(dist, half_life=recency_half_life, floor=recency_floor)
            pin = PIN_BONUS if cand.pinned else 0.0

            dup_pen = (
                DUPLICATE_PENALTY
                if (sig is not None and active_sigs and nov < DUPLICATE_NOVELTY_THRESHOLD and ent_gain <= 0.0 and not cand.pinned)
                else 0.0
            )
            score = NOVELTY_WEIGHT * nov + ENTITY_WEIGHT * ent_gain + RECENCY_WEIGHT * rec + pin - dup_pen
            key = (score, int(cand.clip_index))
            if key > best_key:
                best_key = key
                best_pos = pos

        if best_pos is None:
            break
        remaining.remove(best_pos)
        selected_positions.append(best_pos)
        used_tokens += step_cost
        covered.update(candidates[best_pos].entities)
        if sigs[best_pos] is not None:
            active_sigs.append(sigs[best_pos])  # type: ignore[arg-type]

    chosen = [candidates[p] for p in selected_positions]
    chosen.sort(key=lambda item: (*story_bible.order_key(item.clip_index, scope), item.frame))
    return chosen


def build_framepack_pyramid(
    history: Sequence[torch.Tensor | FramePackCandidate],
    *,
    is_cut: bool = True,
    target_entities: Iterable[str] = (),
    max_full_frame_tokens: float = DEFAULT_MAX_FULL_FRAME_TOKENS,
    max_tier1_landmarks: int = DEFAULT_MAX_TIER1_LANDMARKS,
    tier1_scale: int = TIER1_SPATIAL_SCALE,
    tier2_tokens: int = 2,
    stabilize_strength: float = DEFAULT_STABILIZE_STRENGTH,
    patch_size: tuple[int, int, int] = PATCH_SIZE,
) -> FramePackPyramid:
    """Pack an arbitrary-length clip history into a 3-tier O(1) `minimax_refs` latent pyramid.

    Accepts a sequence of `[1, 24, T_i, H, W]` video latents or `FramePackCandidate` items ordered
    from earliest clip to immediate predecessor (`history[-1]`). Guarantees:
    1. `total_dit_tokens <= budget_dit_tokens` across arbitrary history lengths (5, 15, 40, 100+ clips).
    2. Every returned block's `(latent_t, latent_h, latent_w)` is strictly divisible by `patch_size`
       `(1, 2, 2)` and matches `block["latent"].shape[2:]`.
    3. Tier-1 historical landmarks are extracted at clean Phase-0 (`t % 5 == 0`), phase-stabilized
       in per-channel mean/std to Tier-0's unpooled root, and area-pooled to `H/2 x W/2`.
    """
    items: list[FramePackCandidate] = []
    for idx, entry in enumerate(history):
        if isinstance(entry, FramePackCandidate):
            if entry.latent is None:
                raise ValueError(f"FramePackCandidate at position {idx} has no latent tensor")
            items.append(entry)
        elif isinstance(entry, torch.Tensor):
            items.append(FramePackCandidate(clip_index=idx, latent=entry))
        else:
            raise TypeError(f"Unsupported history item type: {type(entry)!r}")

    if not items:
        return FramePackPyramid(
            blocks=[],
            latents=[],
            total_dit_tokens=0,
            budget_dit_tokens=0,
            full_frame_tokens=0,
            tier_counts={0: 0, 1: 0, 2: 0},
            selected_indices=[],
        )

    sample_lat = items[0].latent
    assert sample_lat is not None
    raw_h, raw_w = int(sample_lat.shape[3]), int(sample_lat.shape[4])
    ff_tokens = full_frame_patch_tokens(raw_h, raw_w, patch_size=patch_size)
    budget_tokens = max(ff_tokens, int(math.floor(float(max_full_frame_tokens) * ff_tokens + 1e-6)))

    h1x, w1x = even_spatial_dims(raw_h, raw_w, scale=1, patch_size=patch_size)
    h2x, w2x = even_spatial_dims(raw_h, raw_w, scale=tier1_scale, patch_size=patch_size)
    tok_1x = dit_patch_tokens(1, h1x, w1x, patch_size=patch_size)
    tok_2x = dit_patch_tokens(1, h2x, w2x, patch_size=patch_size)

    # --- Tier 0: Immutable APM Scene Root (clean unpooled Phase-0 stats, 1x or adaptive 1/2x) ---
    root_cand = items[0]
    assert root_cand.latent is not None
    root_phase0_raw = extract_phase0_token(root_cand.latent, root_cand.token_offset)
    root_sig = rgb8_signature(root_phase0_raw)

    has_distinct_pred = len(items) >= 2
    want_tier2_t = max(1, min(int(tier2_tokens), int(items[-1].latent.shape[2]))) if has_distinct_pred else 0
    if not is_cut and has_distinct_pred and int(items[-1].latent.shape[2]) <= 2:
        # On short continuations whose entire predecessor already sits in carried_video,
        # keep a 1-token pre-seam anchor if budget allows.
        want_tier2_t = 1

    # Adapt Tier-0 / Tier-2 scales when a tight token budget is requested so total <= budget_tokens
    # AND room remains for Tier-1 landmarks on multi-clip histories.
    tier0_scale = 1
    tier2_scale = 1
    min_tier1_reserve = tok_2x if len(items) >= 3 and max_tier1_landmarks > 0 else 0

    if has_distinct_pred:
        if tok_1x + want_tier2_t * tok_1x + min_tier1_reserve > budget_tokens:
            # Step Tier 0 down to H/2 x W/2 as specified when token budget requires.
            tier0_scale = tier1_scale
        t0_cost = tok_1x if tier0_scale == 1 else tok_2x
        if t0_cost + want_tier2_t * tok_1x + min_tier1_reserve > budget_tokens and want_tier2_t > 1:
            want_tier2_t = 1
        if t0_cost + want_tier2_t * tok_1x > budget_tokens:
            tier2_scale = tier1_scale
    else:
        if tok_1x > budget_tokens:
            tier0_scale = tier1_scale

    tier0_lat = pool_latent_spatial(root_phase0_raw, scale=tier0_scale, patch_size=patch_size)
    tier0_cost = dit_patch_tokens(tier0_lat.shape[2], tier0_lat.shape[3], tier0_lat.shape[4], patch_size=patch_size)

    # --- Tier 2: CAM Working Horizon (immediate predecessor tail) ---
    tier2_lat: torch.Tensor | None = None
    tier2_cand: FramePackCandidate | None = None
    tier2_cost = 0
    seed_sigs = [root_sig]
    covered_ent = set(root_cand.entities)

    if has_distinct_pred and want_tier2_t > 0:
        pred = items[-1]
        assert pred.latent is not None
        pred_total = int(pred.latent.shape[2])
        if want_tier2_t == 1:
            tail_phase0_idx = ((pred_total - 1) // 5) * 5
            raw_t2 = pred.latent[:1, :, tail_phase0_idx : tail_phase0_idx + 1].clone()
        else:
            # Start on a 5-token (17f) Phase-0 cycle boundary near the tail.
            max_phase0_start = max(0, ((pred_total - want_tier2_t) // 5) * 5)
            raw_t2 = pred.latent[:1, :, max_phase0_start : max_phase0_start + want_tier2_t].clone()
        cand_t2 = pool_latent_spatial(raw_t2, scale=tier2_scale, patch_size=patch_size)
        c_cost = dit_patch_tokens(cand_t2.shape[2], cand_t2.shape[3], cand_t2.shape[4], patch_size=patch_size)
        if tier0_cost + c_cost <= budget_tokens:
            tier2_lat = cand_t2
            tier2_cand = pred
            tier2_cost = c_cost
            seed_sigs.append(rgb8_signature(raw_t2, root=root_phase0_raw))
            covered_ent.update(pred.entities)

    # --- Tier 1: Episodic Multi-Angle Mid-History Landmarks (`H/2 x W/2`, Phase-0 stabilized) ---
    mid_pool = items[1:-1] if tier2_cand is not None else items[1:]
    remaining_budget = max(0, budget_tokens - tier0_cost - tier2_cost)
    target_idx = int(items[-1].clip_index) + 1

    chosen_mid = select_tier1_landmarks(
        mid_pool,
        target_index=target_idx,
        max_landmarks=max_tier1_landmarks,
        max_dit_tokens=remaining_budget,
        per_landmark_dit_tokens=tok_2x,
        root_latent=root_phase0_raw,
        seed_signatures=seed_sigs,
        covered_entities=covered_ent,
        target_entities=target_entities,
    )

    blocks: list[dict[str, Any]] = []
    out_latents: list[torch.Tensor] = []
    tier_counts = {0: 0, 1: 0, 2: 0}
    selected_indices: list[int] = []

    def _append_block(lat: torch.Tensor, cand: FramePackCandidate, tier: int, default_label: str) -> None:
        blocks.append({
            "kind": "video",
            "latent_t": int(lat.shape[2]),
            "latent_h": int(lat.shape[3]),
            "latent_w": int(lat.shape[4]),
            "ref_audio_t": 0,
            "latent": lat,
            "audio_latent": None,
            "h3c_memory": True,
            "framepack_tier": tier,
            "clip_index": int(cand.clip_index),
            "label": cand.label or default_label,
        })
        out_latents.append(lat)
        tier_counts[tier] += 1
        selected_indices.append(int(cand.clip_index))

    _append_block(
        tier0_lat,
        root_cand,
        0,
        "scene establishing environment and lighting anchor" if is_cut else "scene environment and lighting anchor",
    )

    for cand in chosen_mid:
        assert cand.latent is not None
        p0 = extract_phase0_token(cand.latent, cand.token_offset)
        p0_stab = stabilize_phase0_to_root(p0, root_phase0_raw, strength=stabilize_strength)
        p0_pooled = pool_latent_spatial(p0_stab, scale=tier1_scale, patch_size=patch_size)
        _append_block(p0_pooled, cand, 1, "earlier scene landmark view")

    if tier2_lat is not None and tier2_cand is not None:
        _append_block(
            tier2_lat,
            tier2_cand,
            2,
            "the moment before this cut" if is_cut else "recent pre-seam scene state",
        )

    total_tokens = sum(
        dit_patch_tokens(blk["latent_t"], blk["latent_h"], blk["latent_w"], patch_size=patch_size)
        for blk in blocks
    )
    return FramePackPyramid(
        blocks=blocks,
        latents=out_latents,
        total_dit_tokens=total_tokens,
        budget_dit_tokens=budget_tokens,
        full_frame_tokens=ff_tokens,
        tier_counts=tier_counts,
        selected_indices=selected_indices,
    )


# ---------------------------------------------------------------------------
# Timeline & `visual_memory` Integration (`memory="framepack"`)
# ---------------------------------------------------------------------------


def _saved_story(timeline, index: int) -> dict[str, Any]:
    if hasattr(timeline, "story") and index < len(timeline.story) and isinstance(timeline.story[index], dict):
        return timeline.story[index]
    return {"schedule": None, "source": None, "cast": {}}


def _bible_entities_by_id(timeline) -> dict[str, dict[str, Any]]:
    bible = getattr(timeline, "bible", None)
    if not isinstance(bible, dict):
        return {}
    raw = bible.get("entities")
    if not isinstance(raw, list):
        return {}
    return {
        item["id"]: item
        for item in raw
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
    }


_UNSET = object()


def _active_look_start(
    entity: dict[str, Any],
    box_ids: list[str],
    index: int,
    pos_by_id: dict[str, int],
    scope: dict[str, Any] | None = None,
) -> int | None:
    return story_bible.active_look_start(entity, box_ids, index, position=pos_by_id, scope=scope)


def _box_entities(timeline, index: int, by_id: dict[str, dict[str, Any]]) -> frozenset[str]:
    saved = _saved_story(timeline, index)
    found: set[str] = set()
    sched = saved.get("schedule")
    if isinstance(sched, dict):
        for eid in sched.get("entities") or ():
            if isinstance(eid, str) and eid:
                found.add(eid)
    cast_map = saved.get("cast")
    if isinstance(cast_map, dict):
        for eid in cast_map.values():
            if isinstance(eid, str) and eid:
                found.add(eid)
    if by_id:
        found = {eid for eid in found if eid in by_id and by_id[eid].get("kind", "character") == "character"}
    return frozenset(found)


def _shown_by_picture(
    timeline,
    index: int,
    entity: dict[str, Any],
    box_ids: list[str],
    *,
    pos_by_id: dict[str, int] | None = None,
    scope: Any = _UNSET,
) -> bool:
    active_scope = story_bible.track_scope(timeline) if scope is _UNSET else scope
    _, _, chosen_look = story_bible.active_look_info(
        entity, box_ids, index, position=pos_by_id, scope=active_scope
    )
    raw_own = chosen_look.get("pictures") if chosen_look is not None else entity.get("pictures")
    own = raw_own if isinstance(raw_own, (list, tuple)) else ()
    if not own:
        return False
    mentioned = {slot for kind, slot in rules.mentions(rules.assemble_prompt(timeline, index)) if kind == "image"}
    return bool(mentioned & set(own))


def _entity_label(timeline, index: int, entity_id: str, by_id: dict[str, dict[str, Any]]) -> str:
    cast_map = _saved_story(timeline, index).get("cast")
    if isinstance(cast_map, dict):
        for name, eid in cast_map.items():
            if eid == entity_id and isinstance(name, str) and name.strip():
                return name.strip()
    ent = by_id.get(entity_id)
    if ent and isinstance(ent.get("name"), str) and ent["name"].strip():
        return ent["name"].strip()
    return entity_id


def _scene_span_before(timeline, index: int) -> tuple[int, list[int]]:
    """Return `(scene_start_index, earlier_active_scene_indices)` on `index`'s track."""
    return rules.active_scene_span(timeline, index)


def _returned_place_indices(
    timeline,
    index: int,
    by_id: dict[str, dict[str, Any]],
    *,
    box_ids: list[str] | None = None,
    pos_by_id: dict[str, int] | None = None,
    scope: Any = _UNSET,
) -> tuple[int | None, list[int]]:
    """When `box.cut and box.new_scene` returns to an earlier `schedule.place` in its active look,
    return `(canonical_root_index, all_earlier_indices_at_that_place)`."""
    sched = _saved_story(timeline, index).get("schedule")
    place_id = sched.get("place") if isinstance(sched, dict) else None
    if not isinstance(place_id, str) or not place_id:
        return None, []
    if box_ids is None:
        box_ids = [b.id for b in timeline.boxes]
    if pos_by_id is None:
        pos_by_id = {bid: i for i, bid in enumerate(box_ids)}
    active_scope = story_bible.track_scope(timeline) if scope is _UNSET else scope
    place_ent = by_id.get(place_id)
    look_start = _active_look_start(place_ent, box_ids, index, pos_by_id, scope=active_scope) if place_ent else None

    matches: list[int] = []
    for src in rules.active_track_indices(timeline, index):
        if not story_bible.in_look_window(src, index, look_start, scope=active_scope):
            continue
        src_sched = _saved_story(timeline, src).get("schedule")
        if isinstance(src_sched, dict) and src_sched.get("place") == place_id:
            matches.append(src)
    if not matches:
        return None, []
    return matches[0], matches


def _effective_source_frames(timeline, source: int) -> int:
    """Effective clip span for FramePack pin bounds and landmark offsets.

    Matches `timeline.memory_sources` (`selected` mode): returns `visible_frames` when the
    source clip is retimed (`speed != 1.0` or `reverse`), and `played_frames` otherwise.
    """
    source_retimed = (
        rules.clip_speed(timeline, source) != rules.DEFAULT_CLIP_SPEED
        or rules.clip_reverse(timeline, source)
    )
    return int(rules.visible_frames(timeline, source) if source_retimed else rules.played_frames(timeline, source))


def _validate_explicit_pins(timeline, index: int) -> list[tuple[int, int, str]]:
    """Validate explicit `box.memories` pins on box `index` with `timeline.memory_sources` semantics."""
    box = timeline.boxes[index]
    pins: list[tuple[int, int, str]] = []
    for item in box.memories:
        candidates = [i for i, source in enumerate(timeline.boxes) if source.id == item.get("box")]
        invalid_order = (
            len(candidates) != 1
            or (
                candidates[0] >= index
                if timeline.tracks is None
                else rules.box_start(timeline, candidates[0]) * timing.FPS + item["frame"]
                >= rules.box_start(timeline, index) * timing.FPS
            )
        )
        if invalid_order:
            raise rules._error(f"box {index + 1} memory must refer to a unique earlier box; choose its source again")
        source = candidates[0]
        played = _effective_source_frames(timeline, source)
        if item["frame"] >= played:
            raise rules._error(
                f"box {index + 1} remembers frame {item['frame']} of box {source + 1}, which plays "
                f"{played} frames: choose a moment before frame {played}"
            )
        if rules.clip_disabled(timeline, source):
            continue
        pins.append((source, int(item["frame"]), item.get("label") or "pinned landmark view"))
    return pins


def _collect_plan_candidates(timeline, index: int) -> dict[str, Any]:
    """Resolve Tier-0 root, Tier-1 candidate pool, and Tier-2 horizon from Timeline metadata alone."""
    box = timeline.boxes[index]
    pins = _validate_explicit_pins(timeline, index)
    by_id = _bible_entities_by_id(timeline)
    box_ids = [b.id for b in timeline.boxes]
    pos_by_id = {bid: i for i, bid in enumerate(box_ids)}
    scope = story_bible.track_scope(timeline)

    target_entities_all = _box_entities(timeline, index, by_id)
    unshown_target_entities = frozenset(
        eid
        for eid in target_entities_all
        if eid not in by_id or not _shown_by_picture(timeline, index, by_id[eid], box_ids, pos_by_id=pos_by_id, scope=scope)
    )

    is_new_scene_cut = bool(box.cut and box.new_scene)
    tier0: tuple[int, int, str] | None = None
    tier2: tuple[int, int, str] | None = None
    tier2_is_tail = False
    pool_map: dict[tuple[int, int], dict[str, Any]] = {}

    if not is_new_scene_cut:
        start, earlier = _scene_span_before(timeline, index)
        if earlier:
            root_label = (
                "scene establishing environment and lighting anchor"
                if box.cut
                else "scene environment and lighting anchor"
            )
            tier0 = (start, 0, root_label)
            prev = earlier[-1]
            prev_played = _effective_source_frames(timeline, prev)
            if box.cut:
                t2_frame = max(0, prev_played - 5)
                tier2 = (prev, t2_frame, "the moment before this cut")
                tier2_is_tail = True
            else:
                # On continuations, carried_video already holds the trailing ~39f seam; place Tier 2
                # on the pre-carry horizon when the predecessor is long enough to have frames ahead of it.
                pre_carry_end = prev_played - 39
                if pre_carry_end >= 17:
                    t2_frame = max(0, pre_carry_end - 5)
                    tier2 = (prev, t2_frame, "recent pre-seam scene state")

            for src in earlier:
                src_played = _effective_source_frames(timeline, src)
                mid_frame = max(0, min(max(0, src_played - 5), src_played // 2))
                ent_set = _box_entities(timeline, src, by_id)
                matched_target = sorted(unshown_target_entities & ent_set)
                if matched_target:
                    names = ", ".join(_entity_label(timeline, index, eid, by_id) for eid in matched_target[:2])
                    lbl = f"earlier scene landmark showing {names}"
                else:
                    lbl = "earlier scene landmark view"
                pool_map[(src, mid_frame)] = {
                    "source": src,
                    "frame": mid_frame,
                    "label": lbl,
                    "entities": ent_set,
                    "pinned": False,
                    "is_pin": False,
                    "is_tail": False,
                }
    else:
        root_place_idx, place_matches = _returned_place_indices(
            timeline, index, by_id, box_ids=box_ids, pos_by_id=pos_by_id, scope=scope
        )
        if root_place_idx is not None:
            tier0 = (root_place_idx, 0, "returned location environment and lighting anchor")
            for src in place_matches[1:]:
                src_played = _effective_source_frames(timeline, src)
                mid_frame = max(0, min(max(0, src_played - 5), src_played // 2))
                pool_map[(src, mid_frame)] = {
                    "source": src,
                    "frame": mid_frame,
                    "label": "earlier view at this location",
                    "entities": _box_entities(timeline, src, by_id),
                    "pinned": False,
                    "is_pin": False,
                    "is_tail": False,
                }

    # Add active-look recurring Cast appearances across earlier scenes when not already covered by @image*
    # or already present in the current scene / returned location pool (avoiding foreign-location bleed).
    entities_in_active_place: set[str] = set()
    if tier0 is not None:
        entities_in_active_place.update(_box_entities(timeline, tier0[0], by_id))
    for existing_item in pool_map.values():
        entities_in_active_place.update(existing_item["entities"])

    if unshown_target_entities and by_id:
        track_before = [
            src
            for src in rules.active_track_indices(timeline, index)
            if src != index
            and (
                src < index
                if timeline.tracks is None
                else rules.box_start(timeline, src) < rules.box_start(timeline, index)
            )
        ]
        for eid in sorted(unshown_target_entities):
            ent = by_id.get(eid)
            if not ent:
                continue
            look_start = _active_look_start(ent, box_ids, index, pos_by_id, scope=scope)
            # Check explicit entity pins in the bible first, else most recent scheduled appearance in look.
            valid_pins = [
                pin
                for pin in story_bible.valid_entity_pins(
                    ent,
                    box_ids,
                    index,
                    position=pos_by_id,
                    scope=scope,
                    look_start=look_start,
                    played_frames_fn=lambda src: _effective_source_frames(timeline, src),
                )
                if not rules.clip_disabled(timeline, pin[1])
            ]
            chosen_src_frame: tuple[int, int] | None = None
            chosen_is_pin = False
            chosen_is_tail = False
            if valid_pins:
                best_pin = max(valid_pins)
                chosen_src_frame = (best_pin[1], best_pin[3])
                chosen_is_pin = True
            elif eid not in entities_in_active_place:
                for src in reversed(track_before):
                    if not story_bible.in_look_window(src, index, look_start, scope=scope):
                        continue
                    if eid in _box_entities(timeline, src, by_id):
                        src_played = _effective_source_frames(timeline, src)
                        chosen_src_frame = (src, max(0, src_played - 5))
                        chosen_is_tail = True
                        break
            if chosen_src_frame is not None:
                c_src, c_frame = chosen_src_frame
                if not any(existing_src == c_src for (existing_src, _) in pool_map):
                    name = _entity_label(timeline, index, eid, by_id)
                    pool_map[(c_src, c_frame)] = {
                        "source": c_src,
                        "frame": c_frame,
                        "label": f"earlier landmark showing {name}",
                        "entities": _box_entities(timeline, c_src, by_id) | frozenset({eid}),
                        "pinned": False,
                        "is_pin": chosen_is_pin,
                        "is_tail": chosen_is_tail,
                    }

    # Explicit user `box.memories` pins always enter the candidate pool with pin priority.
    for p_src, p_frame, p_label in pins:
        pool_map[(p_src, p_frame)] = {
            "source": p_src,
            "frame": p_frame,
            "label": p_label,
            "entities": _box_entities(timeline, p_src, by_id),
            "pinned": True,
            "is_pin": True,
            "is_tail": False,
        }

    return {
        "tier0": tier0,
        "tier2": tier2,
        "tier2_is_tail": tier2_is_tail,
        "pool": sorted(pool_map.values(), key=lambda d: (*story_bible.order_key(d["source"], scope), d["frame"])),
        "target_entities": unshown_target_entities,
        "is_new_scene_cut": is_new_scene_cut,
        "scope": scope,
    }


def plan_sources(
    timeline,
    index: int,
    *,
    max_tier1_landmarks: int = DEFAULT_MAX_TIER1_LANDMARKS,
) -> list[tuple[int, int, str]]:
    """Disk-free deterministic `(source_index, frame, label)` dependency plan for `timeline.memory_sources`."""
    spec = _collect_plan_candidates(timeline, index)
    tier0 = spec["tier0"]
    tier2 = spec["tier2"]
    pool = spec["pool"]
    target_entities = spec["target_entities"]

    covered_boxes: set[int] = set()
    covered_ent: set[str] = set()
    by_id = _bible_entities_by_id(timeline)

    if tier0 is not None:
        covered_boxes.add(tier0[0])
        covered_ent.update(_box_entities(timeline, tier0[0], by_id))
    if tier2 is not None:
        if tier0 is not None and tier2[0] == tier0[0] and abs(tier2[1] - tier0[1]) < timing.GRID_STEP:
            # Tiny 1-cycle root clip where Tier 0 and Tier 2 land on the same 17f window.
            tier2 = None
        else:
            covered_boxes.add(tier2[0])
            covered_ent.update(_box_entities(timeline, tier2[0], by_id))

    mid_candidates: list[FramePackCandidate] = []
    for item in pool:
        src = item["source"]
        if not item["pinned"] and src in covered_boxes:
            continue
        if tier0 is not None and src == tier0[0] and abs(item["frame"] - tier0[1]) < timing.GRID_STEP:
            continue
        if tier2 is not None and src == tier2[0] and abs(item["frame"] - tier2[1]) < timing.GRID_STEP:
            continue
        mid_candidates.append(
            FramePackCandidate(
                clip_index=src,
                frame=item["frame"],
                entities=item["entities"],
                pinned=item["pinned"],
                label=item["label"],
            )
        )

    chosen_mid = select_tier1_landmarks(
        mid_candidates,
        target_index=index,
        max_landmarks=max_tier1_landmarks,
        covered_entities=covered_ent,
        target_entities=target_entities,
        scope=spec["scope"],
    )

    out: list[tuple[int, int, str]] = []
    seen_xy: set[tuple[int, int]] = set()
    if tier0 is not None:
        out.append(tier0)
        seen_xy.add((tier0[0], tier0[1]))
    for cand in chosen_mid:
        xy = (cand.clip_index, cand.frame)
        if xy not in seen_xy:
            out.append((cand.clip_index, cand.frame, cand.label))
            seen_xy.add(xy)
    if tier2 is not None and (tier2[0], tier2[1]) not in seen_xy:
        out.append(tier2)
    return out


def potential_sources(timeline, index: int) -> list[int]:
    """All 0-based candidate source box indices `build_records` may inspect for box `index`.

    Used by `H3C_Timeline.fingerprint_inputs` so ComfyUI's execution cache invalidates whenever any
    eligible historical shot in the scene/location pool is rendered or re-rendered.
    """
    spec = _collect_plan_candidates(timeline, index)
    found: set[int] = set()
    if spec["tier0"] is not None:
        found.add(int(spec["tier0"][0]))
    if spec["tier2"] is not None:
        found.add(int(spec["tier2"][0]))
    for item in spec["pool"]:
        found.add(int(item["source"]))
    return sorted(found)


@dataclass(frozen=True)
class _ResolvedSource:
    source: int
    entry_dir: str
    entry: dict[str, Any]
    pinned_source: str | None
    layer_id: str | None
    raw_frame: int
    is_imported: bool
    speed: float
    reverse: bool
    trim_in: int
    trim_end: int
    is_retimed: bool


def _resolve_source_entry(
    timeline,
    index: int,
    source: int,
    frame: int,
    label: str,
    folder: str,
    entries: dict[int, dict[str, Any]],
    is_done,
    width: int | None,
    height: int | None,
    layer_entries: dict[str, dict[str, Any]] | None,
    manifest_box: list[dict[str, Any] | None],
    take_index_box: list[Any],
    *,
    is_selected: bool = False,
    is_tail: bool | None = None,
) -> _ResolvedSource:
    """Validate and resolve a memory source box/layer/pinned-take exactly as `visual_memory.records` does."""
    from . import stacks, visual_memory

    trim_in, trim_end, _base_frames, speed, reverse, is_retimed, clamped_frame = (
        visual_memory._resolve_source_edit_frame(
            timeline, source, frame, label, is_selected=is_selected, is_tail=is_tail
        )
    )
    video = layers.on_screen(timeline, source, clamped_frame)
    entry_dir = folder
    pinned_source: str | None = None
    layer_id: str | None = None

    if video != timeline.boxes[source].id:
        layer_id = video
        entry = (layer_entries or {}).get(video)
        if (
            entry is None
            or (entry.get("timeline") or {}).get("layer") != video
            or not store.has_segment_latents(folder, entry)
        ):
            raise ValueError(
                f"H3 Timeline: memory source box {source + 1}'s video "
                f"{layers.label(timeline, source, video)} needs rendering first, "
                f"or set box {index + 1}'s Visual memory to Off"
            )
    else:
        pinned_source = stacks._box_source_take(timeline, source)
        if pinned_source is not None:
            if manifest_box[0] is None:
                manifest_box[0] = store.load_manifest(folder)
            if take_index_box[0] is None and folder:
                take_index_box[0] = stacks.TakeIndex(folder)
            resolved = stacks._find_take_by_created(
                folder, manifest_box[0], pinned_source, take_index=take_index_box[0]
            )
            if resolved is None or not (
                store.has_segment_latents(resolved[0], resolved[1])
                or store.has_segment_media(resolved[0], resolved[1])
            ):
                raise ValueError(
                    f"H3 Timeline: memory source box {source + 1} needs rendering first, "
                    f"or set box {index + 1}'s Visual memory to Off"
                )
            entry_dir, entry = resolved
        else:
            entry = entries.get(source + 1)
            if (
                entry is None
                or (entry.get("timeline") or {}).get("box") != timeline.boxes[source].id
                or not (store.has_segment_latents(folder, entry) or store.has_segment_media(folder, entry))
            ):
                raise ValueError(
                    f"H3 Timeline: memory source box {source + 1} needs rendering first, "
                    f"or set box {index + 1}'s Visual memory to Off"
                )
            if not rules.is_fresh(timeline, index) and not is_done(source, entry):
                raise ValueError(
                    f"H3 Timeline: memory source box {source + 1} is outdated and needs re-rendering first, "
                    f"or set box {index + 1}'s Visual memory to Off"
                )

    is_imported = bool(entry.get("imported") or (entry.get("timeline") or {}).get("imported"))
    if (
        not is_imported
        and store.has_segment_latents(entry_dir, entry)
        and (
            (width is not None and entry.get("latent_width") != width)
            or (height is not None and entry.get("latent_height") != height)
        )
    ):
        raise ValueError(f"H3 Timeline: memory source box {source + 1} has a different resolution; render it again")

    raw_frame = visual_memory._raw_frame_for_source(entry_dir, entry, clamped_frame, trim_in, is_imported, is_retimed)
    return _ResolvedSource(
        source=source,
        entry_dir=entry_dir,
        entry=entry,
        pinned_source=pinned_source,
        layer_id=layer_id,
        raw_frame=int(raw_frame),
        is_imported=is_imported,
        speed=speed,
        reverse=reverse,
        trim_in=trim_in,
        trim_end=trim_end,
        is_retimed=is_retimed,
    )


_PHASE0_TOKEN_CACHE: OrderedDict[tuple[str, int, int, int], torch.Tensor] = OrderedDict()
_PHASE0_CACHE_LOCK = threading.Lock()
_PHASE0_CACHE_MAX = 512


def _try_load_phase0_disk_token(
    folder: str,
    timeline,
    resolved: _ResolvedSource,
    *,
    width: int | None = None,
    height: int | None = None,
    manifest_box: list[dict[str, Any] | None],
    take_index_box: list[Any],
) -> torch.Tensor | None:
    if resolved.is_imported or resolved.is_retimed or not resolved.entry_dir:
        return None
    from . import visual_memory

    try:
        target_dir = resolved.entry_dir
        target_entry = resolved.entry
        start_tok = (int(resolved.raw_frame) // timing.GRID_STEP) * 5

        if resolved.layer_id is None:
            probe_record = {"frame": int(resolved.raw_frame), "tokens": 1}
            overlapping = visual_memory._overlapping_visual_patches(
                folder,
                timeline,
                resolved.source,
                resolved.entry_dir,
                resolved.entry,
                probe_record,
                manifest_box,
                take_index_box,
            )
            if overlapping:
                if len(overlapping) != 1:
                    return None
                win_start_clip, win_end_clip, _, _ = visual_memory._record_clip_window(
                    resolved.entry_dir, resolved.entry, probe_record
                )
                patch_slice = visual_memory._resolve_single_patch_latent_slice(
                    folder,
                    resolved.entry_dir,
                    resolved.entry,
                    resolved.raw_frame,
                    win_start_clip,
                    win_end_clip,
                    1,
                    overlapping[0],
                    is_imported=resolved.is_imported,
                    width=width,
                    height=height,
                    manifest_box=manifest_box,
                    take_index_box=take_index_box,
                )
                if patch_slice is None:
                    return None
                target_dir, target_entry, start_tok = patch_slice

        if not store.has_segment_latents(target_dir, target_entry):
            return None
        stem = target_entry.get("stem")
        cache_key: tuple[str, int, int, int] | None = None
        if isinstance(stem, str) and stem:
            lat_path = os.path.normcase(os.path.abspath(os.path.join(target_dir, stem + ".safetensors")))
            if os.path.isfile(lat_path):
                mtime_ns, size = store.latent_stamp(target_dir, target_entry)
                cache_key = (lat_path, int(mtime_ns), int(size), int(start_tok))
                with _PHASE0_CACHE_LOCK:
                    cached = _PHASE0_TOKEN_CACHE.get(cache_key)
                    if cached is not None:
                        _PHASE0_TOKEN_CACHE.move_to_end(cache_key)
                        return cached
        tok = store.load_video_window(target_dir, target_entry, start_tok, 1)
        if isinstance(tok, torch.Tensor) and tok.ndim == 5 and tok.shape[1] == 24 and tok.shape[2] == 1:
            cpu_tok = tok.detach().cpu()
            if cache_key is not None:
                with _PHASE0_CACHE_LOCK:
                    _PHASE0_TOKEN_CACHE[cache_key] = cpu_tok
                    _PHASE0_TOKEN_CACHE.move_to_end(cache_key)
                    while len(_PHASE0_TOKEN_CACHE) > _PHASE0_CACHE_MAX:
                        _PHASE0_TOKEN_CACHE.popitem(last=False)
            return cpu_tok
    except Exception:
        return None
    return None


def build_records(
    timeline,
    index: int,
    folder: str,
    entries: dict[int, dict[str, Any]],
    is_done,
    width: int | None = None,
    height: int | None = None,
    layer_entries: dict[str, dict[str, Any]] | None = None,
    *,
    max_full_frame_tokens: float = DEFAULT_MAX_FULL_FRAME_TOKENS,
    max_tier1_landmarks: int = DEFAULT_MAX_TIER1_LANDMARKS,
    tier1_scale: int = TIER1_SPATIAL_SCALE,
    manifest: dict[str, Any] | None = None,
    take_index=None,
) -> list[dict[str, Any]]:
    """Build 3-tier O(1) FramePack visual-memory records for `timeline.boxes[index]`."""
    from . import visual_memory

    spec = _collect_plan_candidates(timeline, index)
    tier0_spec = spec["tier0"]
    tier2_spec = spec["tier2"]
    pool_specs = spec["pool"]
    target_entities = spec["target_entities"]
    if tier0_spec is None and tier2_spec is None and not pool_specs:
        return []

    manifest_box: list[dict[str, Any] | None] = [manifest]
    take_index_box: list[Any] = [take_index]
    by_id = _bible_entities_by_id(timeline)

    def _make_record(
        resolved: _ResolvedSource,
        label: str,
        *,
        tier: int,
        tokens: int,
        scale: int,
        stabilize_to_root: bool,
    ) -> dict[str, Any]:
        rec: dict[str, Any] = {
            "box": timeline.boxes[resolved.source].id,
            "index": resolved.source + 1,
            "frame": int(resolved.raw_frame),
            "tokens": int(tokens),
            "label": label,
            "created": resolved.entry.get("created"),
            "layout": (resolved.entry.get("timeline") or {}).get("layout"),
            "file_stamp": store.latent_stamp(resolved.entry_dir, resolved.entry),
            "framepack_tier": int(tier),
            "spatial_scale": int(scale),
            "stabilize_to_root": bool(stabilize_to_root),
        }
        if int(tokens) > 2:
            rec["frames"] = timing.frames_for_tokens(int(tokens))
        if resolved.is_retimed:
            rec["speed"] = resolved.speed
            rec["reverse"] = resolved.reverse
            rec["trim_in"] = resolved.trim_in
            rec["trim_end"] = resolved.trim_end
        if resolved.pinned_source is not None:
            rec["source_take"] = resolved.pinned_source
        if resolved.layer_id is not None:
            rec["layer"] = resolved.layer_id
        else:
            overlapping = visual_memory._overlapping_visual_patches(
                folder,
                timeline,
                resolved.source,
                resolved.entry_dir,
                resolved.entry,
                rec,
                manifest_box,
                take_index_box,
            )
            if overlapping:
                rec["patches"] = overlapping
        return rec

    # Resolve latent grid dimensions `(lat_h, lat_w)` for exact O(1) DiT patch-token budgeting.
    lat_h = (int(height) // 16) if height else None
    lat_w = (int(width) // 16) if width else None

    tier0_resolved: tuple[_ResolvedSource, str] | None = None
    root_disk_tok: torch.Tensor | None = None
    if tier0_spec is not None:
        s0, f0, l0 = tier0_spec
        res0 = _resolve_source_entry(
            timeline, index, s0, f0, l0, folder, entries, is_done, width, height, layer_entries,
            manifest_box, take_index_box,
            is_tail=False,
        )
        root_disk_tok = _try_load_phase0_disk_token(
            folder, timeline, res0, width=width, height=height,
            manifest_box=manifest_box, take_index_box=take_index_box,
        )
        if root_disk_tok is not None:
            lat_h, lat_w = int(root_disk_tok.shape[3]), int(root_disk_tok.shape[4])
        elif lat_h is None or lat_w is None:
            if res0.entry.get("latent_height") and res0.entry.get("latent_width"):
                lat_h = max(2, int(res0.entry["latent_height"]) // 16)
                lat_w = max(2, int(res0.entry["latent_width"]) // 16)
        tier0_resolved = (res0, l0)

    tier2_resolved: tuple[_ResolvedSource, str] | None = None
    tier2_disk_tok: torch.Tensor | None = None
    if tier2_spec is not None:
        s2, f2, l2 = tier2_spec
        res2 = _resolve_source_entry(
            timeline, index, s2, f2, l2, folder, entries, is_done, width, height, layer_entries,
            manifest_box, take_index_box,
            is_tail=bool(spec.get("tier2_is_tail", False)),
        )
        if (
            tier0_resolved is not None
            and res2.source == tier0_resolved[0].source
            and res2.layer_id == tier0_resolved[0].layer_id
            and res2.raw_frame == tier0_resolved[0].raw_frame
        ):
            # Same exact 17-frame window on a very short single-cycle root clip: collapse cleanly.
            tier2_resolved = None
        else:
            tier2_disk_tok = _try_load_phase0_disk_token(
                folder, timeline, res2, width=width, height=height,
                manifest_box=manifest_box, take_index_box=take_index_box,
            )
            if tier2_disk_tok is not None and root_disk_tok is None:
                lat_h, lat_w = int(tier2_disk_tok.shape[3]), int(tier2_disk_tok.shape[4])
            tier2_resolved = (res2, l2)

    eff_h = lat_h if lat_h is not None else 48
    eff_w = lat_w if lat_w is not None else 84
    ff_tokens = full_frame_patch_tokens(eff_h, eff_w)
    budget_tokens = max(ff_tokens, int(math.floor(float(max_full_frame_tokens) * ff_tokens + 1e-6)))
    h1x, w1x = even_spatial_dims(eff_h, eff_w, scale=1)
    h2x, w2x = even_spatial_dims(eff_h, eff_w, scale=tier1_scale)
    tok_1x = dit_patch_tokens(1, h1x, w1x)
    tok_2x = dit_patch_tokens(1, h2x, w2x)

    # Resolve Tier-1 candidates and read lightweight 1-token Phase-0 slices for 8x8 RGB novelty.
    occupied_keys: set[tuple[int, int, str | None]] = set()
    occupied_boxes: set[int] = set()
    covered_ent: set[str] = set()
    seed_sigs: list[torch.Tensor] = []

    if tier0_resolved is not None:
        r0 = tier0_resolved[0]
        occupied_keys.add((r0.source, r0.raw_frame, r0.layer_id))
        occupied_boxes.add(r0.source)
        covered_ent.update(_box_entities(timeline, r0.source, by_id))
        if root_disk_tok is not None:
            seed_sigs.append(rgb8_signature(root_disk_tok))

    if tier2_resolved is not None:
        r2 = tier2_resolved[0]
        occupied_keys.add((r2.source, r2.raw_frame, r2.layer_id))
        occupied_boxes.add(r2.source)
        covered_ent.update(_box_entities(timeline, r2.source, by_id))
        if tier2_disk_tok is not None:
            seed_sigs.append(rgb8_signature(tier2_disk_tok, root=root_disk_tok))

    required_sources = {
        src for src, _, _ in plan_sources(timeline, index, max_tier1_landmarks=max_tier1_landmarks)
    }
    mid_candidates: list[FramePackCandidate] = []
    mid_meta_by_key: dict[tuple[int, int], tuple[_ResolvedSource, str]] = {}

    for item in pool_specs:
        src = item["source"]
        if not item["pinned"] and src in occupied_boxes:
            continue
        is_required = bool(item["pinned"] or src in required_sources)
        item_is_pin = bool(item.get("is_pin", item["pinned"]))
        item_is_tail = bool(item.get("is_tail", False))
        if is_required:
            res = _resolve_source_entry(
                timeline, index, src, item["frame"], item["label"], folder, entries, is_done,
                width, height, layer_entries, manifest_box, take_index_box,
                is_selected=item_is_pin,
                is_tail=item_is_tail,
            )
        else:
            try:
                res = _resolve_source_entry(
                    timeline, index, src, item["frame"], item["label"], folder, entries, is_done,
                    width, height, layer_entries, manifest_box, take_index_box,
                    is_selected=item_is_pin,
                    is_tail=item_is_tail,
                )
            except ValueError:
                continue
        if (src, res.raw_frame, res.layer_id) in occupied_keys:
            continue
        if (src, res.raw_frame) in mid_meta_by_key and not item["pinned"]:
            continue
        disk_tok = _try_load_phase0_disk_token(
            folder, timeline, res, width=width, height=height,
            manifest_box=manifest_box, take_index_box=take_index_box,
        )
        sig = rgb8_signature(disk_tok, root=root_disk_tok) if disk_tok is not None else None
        mid_candidates.append(
            FramePackCandidate(
                clip_index=src,
                frame=res.raw_frame,
                entities=item["entities"],
                pinned=item["pinned"],
                label=item["label"],
                signature=sig,
            )
        )
        mid_meta_by_key[(src, res.raw_frame)] = (res, item["label"])

    # Compute Tier-0 / Tier-2 token allocation with adaptive H/2 x W/2 fallback under tight budgets.
    tier0_scale = 1
    tier2_tokens = 2 if tier2_resolved is not None else 0
    tier2_scale = 1
    min_t1_reserve = tok_2x if (mid_candidates and max_tier1_landmarks > 0) else 0

    if tier0_resolved is not None and tier2_resolved is not None:
        if tok_1x + tier2_tokens * tok_1x + min_t1_reserve > budget_tokens:
            tier0_scale = tier1_scale
        t0_cost = tok_1x if tier0_scale == 1 else tok_2x
        if t0_cost + tier2_tokens * tok_1x + min_t1_reserve > budget_tokens and tier2_tokens > 1:
            tier2_tokens = 1
        if t0_cost + tier2_tokens * tok_1x > budget_tokens:
            tier2_scale = tier1_scale
    elif tier0_resolved is not None and tok_1x > budget_tokens:
        tier0_scale = tier1_scale

    t0_used = (tok_1x if tier0_scale == 1 else tok_2x) if tier0_resolved is not None else 0
    t2_used = (tier2_tokens * (tok_1x if tier2_scale == 1 else tok_2x)) if tier2_resolved is not None else 0
    t1_budget = max(0, budget_tokens - t0_used - t2_used)

    chosen_mid = select_tier1_landmarks(
        mid_candidates,
        target_index=index,
        max_landmarks=max_tier1_landmarks,
        max_dit_tokens=t1_budget,
        per_landmark_dit_tokens=tok_2x,
        root_latent=root_disk_tok,
        seed_signatures=seed_sigs,
        covered_entities=covered_ent,
        target_entities=target_entities,
        scope=spec["scope"],
    )

    records: list[dict[str, Any]] = []
    has_tier0 = tier0_resolved is not None

    if tier0_resolved is not None:
        res0, l0 = tier0_resolved
        # If there is no separate Tier-2 clip on a cut to a single-cycle root clip, give Tier 0 2 tokens (5f) when budget permits.
        t0_toks = 2 if (tier2_resolved is None and tier2_spec is not None and 2 * tok_1x <= budget_tokens) else 1
        records.append(
            _make_record(
                res0, l0,
                tier=0, tokens=t0_toks, scale=tier0_scale, stabilize_to_root=False,
            )
        )

    for cand in chosen_mid:
        res, lbl = mid_meta_by_key[(cand.clip_index, cand.frame)]
        records.append(
            _make_record(
                res, lbl,
                tier=1, tokens=1, scale=tier1_scale, stabilize_to_root=has_tier0,
            )
        )

    if tier2_resolved is not None:
        res2, l2 = tier2_resolved
        records.append(
            _make_record(
                res2, l2,
                tier=2, tokens=tier2_tokens, scale=tier2_scale, stabilize_to_root=False,
            )
        )

    return records


def load_packed_latents(
    folder: str,
    entries: dict[int, dict[str, Any]],
    records: Sequence[dict[str, Any]],
    layer_entries: dict[str, dict[str, Any]] | None = None,
    *,
    vae=None,
    width: int | None = None,
    height: int | None = None,
    stabilize_strength: float = DEFAULT_STABILIZE_STRENGTH,
    manifest: dict[str, Any] | None = None,
    take_index=None,
    timeline=None,
) -> list[torch.Tensor]:
    """Load, Phase-0-stabilize (Tier 1 -> Tier 0), and spatially area-pool FramePack memory windows."""
    from . import visual_memory

    raw_windows: list[torch.Tensor] = []
    manifest_box: list[dict[str, Any] | None] = [manifest]
    take_index_box: list[Any] = [take_index]

    for record in records:
        video = visual_memory.load_record_latent(
            folder,
            entries,
            record,
            layer_entries=layer_entries,
            vae=vae,
            width=width,
            height=height,
            manifest_box=manifest_box,
            take_index_box=take_index_box,
            timeline=timeline,
            default_tokens=1,
        )
        raw_windows.append(video)

    root_raw: torch.Tensor | None = None
    for record, win in zip(records, raw_windows):
        if record.get("framepack_tier") == 0:
            root_raw = win
            break

    packed: list[torch.Tensor] = []
    for record, win in zip(records, raw_windows):
        cur = win
        if record.get("stabilize_to_root") and root_raw is not None:
            cur = stabilize_phase0_to_root(cur, root_raw, strength=stabilize_strength)
        scale = max(1, int(record.get("spatial_scale", 1)))
        cur = pool_latent_spatial(cur, scale=scale, patch_size=PATCH_SIZE)
        packed.append(cur)
    return packed


def downsample_pixels_for_record(
    record: dict[str, Any],
    cached_pixels: tuple[torch.Tensor, list[float]] | None,
) -> tuple[torch.Tensor, list[float]] | None:
    """Area-downsample Qwen3-VL presentation keyframes by `1 / spatial_scale` on Tier-1 landmarks.

    Matches the `H/2 x W/2` DiT spatial reduction so Qwen3-VL's expanded vision token count (`text_len`
    in `PackedLayout.seq_len`) also drops by 4x on mid-history landmarks.
    """
    if cached_pixels is None:
        return None
    scale = int(record.get("spatial_scale", 1))
    if scale <= 1:
        return cached_pixels
    frames, timestamps = cached_pixels
    if not isinstance(frames, torch.Tensor) or frames.ndim != 4 or frames.shape[0] < 1:
        return cached_pixels
    h, w = int(frames.shape[1]), int(frames.shape[2])
    th = max(32, (h // scale) // 2 * 2) if h >= 64 else max(2, h // scale)
    tw = max(32, (w // scale) // 2 * 2) if w >= 64 else max(2, w // scale)
    if th >= h and tw >= w:
        return cached_pixels
    orig_dtype = frames.dtype
    nchw = frames[..., :3].float().permute(0, 3, 1, 2)
    pooled = F.adaptive_avg_pool2d(nchw, (th, tw)).permute(0, 2, 3, 1).contiguous().to(dtype=orig_dtype)
    return pooled, list(timestamps)


def format_prompt_note(
    prompt: str,
    records: Sequence[dict[str, Any]],
    first_video: int,
    *,
    continuing: bool = False,
    new_scene: bool = False,
) -> str:
    """Inject CFG=1-safe FramePack pyramid reference role definitions into `prompt`."""
    from . import visual_memory

    if not records:
        return prompt
    lines = [
        f"<Video {first_video + i}> is an earlier moment of this film ({item['label']})."
        for i, item in enumerate(records)
    ]
    if continuing:
        lines.append(
            "Continue seamlessly from the outgoing state: preserve the environment, room geometry, lighting "
            "and color palette from the scene anchor and active subjects' appearance from earlier landmarks "
            "without re-introducing exited people or resetting the outgoing camera framing; camera movement, "
            "composition and action follow this description."
        )
    elif new_scene:
        has_loc_root = any(item.get("framepack_tier") == 0 for item in records)
        if has_loc_root:
            lines.append(
                "Preserve the returned location's room architecture, lighting palette and recurring subjects' "
                "appearance shown in these references while beginning immediately at this new scene's requested "
                "camera framing, composition and action."
            )
        else:
            lines.append(
                "Keep recurring subjects' facial identity and wardrobe shown in these references; this description "
                "defines the new setting, lighting, camera framing and action."
            )
    else:
        lines.append(
            "Keep the scene's active people, clothing, object appearance, room layout, spatial relationships and "
            "lighting palette shown across these references without introducing unscheduled people; begin the new "
            "shot immediately at the requested camera position and framing without replaying or blending from the "
            "preceding shot."
        )
    note = "\n".join(lines)

    definitions = visual_memory.DEFINITIONS.search(prompt)
    if definitions:
        end = visual_memory.SECTION_BREAK.search(prompt, definitions.end())
        at = end.start() if end else len(prompt)
        return prompt[:at] + "\n" + note + prompt[at:]
    shot = visual_memory.FIRST_SHOT.search(prompt)
    if shot:
        return prompt[: shot.start(1)] + note + "\n" + prompt[shot.start(1) :]
    return prompt + "\n" + note


# ---------------------------------------------------------------------------
# Inverted Anti-Drift Milestone Keyframe Planner (`plan_inverted_milestones`)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MilestoneSpec:
    """Periodic anti-drift milestone anchor & bidirectional `last_frame` endpoint guide config."""

    milestone_box_index: int
    milestone_box_number: int
    milestone_box_id: str
    scene_root_index: int
    scene_root_box_id: str
    role: str  # "scene_root" | "inverted_milestone" | "span_end"
    still_target: dict[str, Any]
    last_frame_guide: dict[str, Any] | None
    already_guided: bool
    span_box_indices: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "milestone_box_index": self.milestone_box_index,
            "milestone_box_number": self.milestone_box_number,
            "milestone_box_id": self.milestone_box_id,
            "scene_root_index": self.scene_root_index,
            "scene_root_box_id": self.scene_root_box_id,
            "role": self.role,
            "still_target": dict(self.still_target),
            "last_frame_guide": dict(self.last_frame_guide) if self.last_frame_guide is not None else None,
            "already_guided": self.already_guided,
            "span_box_indices": list(self.span_box_indices),
        }


def _snap_17k5(frames: int) -> int:
    n = max(5, int(frames))
    return 5 if n <= 5 else timing.GRID_STEP * -(-(n - 5) // timing.GRID_STEP) + 5


def _coerce_timeline(timeline_or_doc) -> rules.Timeline:
    if isinstance(timeline_or_doc, rules.Timeline):
        return timeline_or_doc
    if isinstance(timeline_or_doc, str):
        return rules.parse(timeline_or_doc)
    if isinstance(timeline_or_doc, dict):
        return rules.parse(json.dumps(timeline_or_doc))
    raise TypeError(f"Expected Timeline, dict, or JSON str; got {type(timeline_or_doc)!r}")


def _box_has_first_guide(timeline: rules.Timeline, index: int, context: int) -> bool:
    box = timeline.boxes[index]
    if rules.is_fresh(timeline, index) and box.first and box.first not in timeline.disabled_refs:
        return True
    return any(
        item.get("frame") == 0 and bool(item.get("guide"))
        for item in rules.resolved_previews(timeline, index, context)
    )


def _box_has_last_guide(timeline: rules.Timeline, index: int, context: int) -> bool:
    box = timeline.boxes[index]
    if rules.is_loop_closing(timeline, index):
        return True
    after = rules.continuing_follower(timeline, index)
    if after is not None:
        return _box_has_first_guide(timeline, after, context)
    if box.last and box.last not in timeline.disabled_refs:
        return True
    frames, carried = rules.box_length(timeline, index, context)
    last_local = frames - (0 if carried else 1)
    return any(
        item.get("frame") == last_local and bool(item.get("guide"))
        for item in rules.resolved_previews(timeline, index, context)
    )


def plan_inverted_milestones(
    timeline_or_doc,
    *,
    stride: int = 4,
    context: int = 39,
    min_span_boxes: int = 3,
    include_scene_root: bool = True,
    include_span_end: bool = True,
    continuous_only: bool = False,
) -> list[MilestoneSpec]:
    """Identify periodic milestone anchor boxes (`1, 1+K, 1+2K...`) across long spans and prepare
    bidirectional `last_frame` endpoint guide specifications.

    Adapts FramePack's **Inverted Anti-Drift Sampling**: establishing clean keyframe anchors every
    `K = stride` boxes and pinning them as `last_frame` (`resolved_frame_index = carried + frames - 1`)
    on the preceding segment turns open-ended forward chains into drift-bounded bidirectional spans:
    - When milestone box `m` continues directly from box `m - 1` (`not box[m].cut`), H3 Timeline's
      `frame_guides` automatically maps `box[m]`'s `first` still (`frame=0`) onto `box[m - 1]`'s
      `last_frame` (`resolved_frame_index = carried_{m-1} + frames_{m-1} - 1`), so `box[m - 1]`
      samples *into* `box[m]`'s drift-free milestone keyframe.
    - When a milestone sits on a box `g` whose end is not continued (`after is None`, e.g. before a
      same-scene cut or at span end), `box[g]`'s own `last` still (`target={"kind": "last"}`) pins
      `box[g]`'s `last_frame` (`resolved_frame_index = carried_g + frames_g - 1`).
    """
    if stride < 1:
        raise ValueError(f"Milestone stride K must be >= 1; got {stride}")
    if min_span_boxes < 2:
        raise ValueError(f"min_span_boxes must be >= 2; got {min_span_boxes}")

    parsed = _coerce_timeline(timeline_or_doc)
    if not parsed.boxes:
        return []

    # Partition boxes by track in playback order, then split into clean spans.
    seen_tracks: list[list[int]] = []
    visited: set[int] = set()
    for idx in range(len(parsed.boxes)):
        if idx in visited:
            continue
        t_indices = list(rules.track_indices(parsed, idx))
        visited.update(t_indices)
        seen_tracks.append(t_indices)

    specs: list[MilestoneSpec] = []

    for t_indices in seen_tracks:
        spans: list[list[int]] = []
        current_span: list[int] = []

        for pos, idx in enumerate(t_indices):
            box = parsed.boxes[idx]
            if rules.clip_disabled(parsed, idx):
                if ((box.cut and box.new_scene) or bool(box.plate_changes)) and current_span:
                    spans.append(current_span)
                    current_span = []
                continue
            is_non_generative = rules.is_imported(parsed, idx) or (
                idx < len(parsed.freeze) and parsed.freeze[idx] is not None
            )
            if is_non_generative:
                if current_span:
                    spans.append(current_span)
                    current_span = []
                continue

            starts_new_span = (
                pos == 0
                or not current_span
                or (box.cut and box.new_scene)
                or bool(box.plate_changes)
                or (continuous_only and box.cut)
                or (not box.cut and rules.previous_index(parsed, idx, True) != current_span[-1])
            )
            if starts_new_span:
                if current_span:
                    spans.append(current_span)
                current_span = [idx]
            else:
                current_span.append(idx)

        if current_span:
            spans.append(current_span)

        for span in spans:
            if len(span) < min_span_boxes:
                continue
            root_idx = span[0]
            root_box = parsed.boxes[root_idx]
            span_tuple = tuple(span)

            if include_scene_root:
                specs.append(
                    MilestoneSpec(
                        milestone_box_index=root_idx,
                        milestone_box_number=root_idx + 1,
                        milestone_box_id=root_box.id,
                        scene_root_index=root_idx,
                        scene_root_box_id=root_box.id,
                        role="scene_root",
                        still_target={
                            "box": root_box.id,
                            "target": {"kind": "first"},
                            "frame": 0,
                        },
                        last_frame_guide=None,
                        already_guided=_box_has_first_guide(parsed, root_idx, context),
                        span_box_indices=span_tuple,
                    )
                )

            # Periodic interior milestones at `0 + K, 0 + 2K, ...` -> 1-based `1 + K, 1 + 2K, ...`
            milestone_offsets = list(range(stride, len(span), stride))
            guided_end_boxes: set[int] = set()

            for offset in milestone_offsets:
                m_idx = span[offset]
                prev_idx = span[offset - 1]
                m_box = parsed.boxes[m_idx]
                prev_box = parsed.boxes[prev_idx]
                continues_from_prev = rules.continuing_follower(parsed, prev_idx) == m_idx

                if continues_from_prev:
                    p_frames, p_carried = rules.box_length(parsed, prev_idx, context)
                    p_generated = _snap_17k5(p_frames + p_carried)
                    end_resolved = p_carried + p_frames - 1
                    already = _box_has_first_guide(parsed, m_idx, context)
                    guided_end_boxes.add(prev_idx)
                    specs.append(
                        MilestoneSpec(
                            milestone_box_index=m_idx,
                            milestone_box_number=m_idx + 1,
                            milestone_box_id=m_box.id,
                            scene_root_index=root_idx,
                            scene_root_box_id=root_box.id,
                            role="inverted_milestone",
                            still_target={
                                "box": m_box.id,
                                "target": {"kind": "first"},
                                "frame": 0,
                            },
                            last_frame_guide={
                                "guided_box_index": prev_idx,
                                "guided_box_number": prev_idx + 1,
                                "guided_box_id": prev_box.id,
                                "endpoint": "last_frame",
                                "resolved_frame_index": end_resolved,
                                "carried_frames": p_carried,
                                "played_frames": p_frames,
                                "generated_frames": p_generated,
                            },
                            already_guided=already,
                            span_box_indices=span_tuple,
                        )
                    )
                else:
                    # `m_idx` follows a same-scene cut: pin `prev_idx`'s own `last` target so the
                    # preceding sub-chain samples toward a clean pre-cut milestone endpoint, and
                    # establish `m_idx`'s `first` still when unguided.
                    if not rules.is_loop_closing(parsed, prev_idx) and prev_idx not in guided_end_boxes:
                        p_frames, p_carried = rules.box_length(parsed, prev_idx, context)
                        p_generated = _snap_17k5(p_frames + p_carried)
                        last_local = p_frames - (0 if p_carried else 1)
                        end_resolved = p_carried + p_frames - 1
                        already = _box_has_last_guide(parsed, prev_idx, context)
                        guided_end_boxes.add(prev_idx)
                        specs.append(
                            MilestoneSpec(
                                milestone_box_index=m_idx,
                                milestone_box_number=m_idx + 1,
                                milestone_box_id=m_box.id,
                                scene_root_index=root_idx,
                                scene_root_box_id=root_box.id,
                                role="inverted_milestone",
                                still_target={
                                    "box": prev_box.id,
                                    "target": {"kind": "last"},
                                    "frame": last_local,
                                },
                                last_frame_guide={
                                    "guided_box_index": prev_idx,
                                    "guided_box_number": prev_idx + 1,
                                    "guided_box_id": prev_box.id,
                                    "endpoint": "last_frame",
                                    "resolved_frame_index": end_resolved,
                                    "carried_frames": p_carried,
                                    "played_frames": p_frames,
                                    "generated_frames": p_generated,
                                },
                                already_guided=already,
                                span_box_indices=span_tuple,
                            )
                        )

            # Optional span-closing capstone when the trailing unanchored tail has >= 2 boxes.
            last_idx = span[-1]
            last_milestone_offset = milestone_offsets[-1] if milestone_offsets else 0
            tail_remaining = (len(span) - 1) - last_milestone_offset
            if (
                include_span_end
                and tail_remaining >= 1
                and last_idx not in guided_end_boxes
                and rules.continuing_follower(parsed, last_idx) is None
                and not rules.is_loop_closing(parsed, last_idx)
            ):
                l_box = parsed.boxes[last_idx]
                l_frames, l_carried = rules.box_length(parsed, last_idx, context)
                l_generated = _snap_17k5(l_frames + l_carried)
                last_local = l_frames - (0 if l_carried else 1)
                end_resolved = l_carried + l_frames - 1
                specs.append(
                    MilestoneSpec(
                        milestone_box_index=last_idx,
                        milestone_box_number=last_idx + 1,
                        milestone_box_id=l_box.id,
                        scene_root_index=root_idx,
                        scene_root_box_id=root_box.id,
                        role="span_end",
                        still_target={
                            "box": l_box.id,
                            "target": {"kind": "last"},
                            "frame": last_local,
                        },
                        last_frame_guide={
                            "guided_box_index": last_idx,
                            "guided_box_number": last_idx + 1,
                            "guided_box_id": l_box.id,
                            "endpoint": "last_frame",
                            "resolved_frame_index": end_resolved,
                            "carried_frames": l_carried,
                            "played_frames": l_frames,
                            "generated_frames": l_generated,
                        },
                        already_guided=_box_has_last_guide(parsed, last_idx, context),
                        span_box_indices=span_tuple,
                    )
                )

    return specs
