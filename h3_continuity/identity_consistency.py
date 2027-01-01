"""Multi-scene cast & location perceptual consistency matrix, CUSUM drift-onset detector,
and Pareto-optimal `selected` visual memory anchor recommender.

Pure CPU Python / NumPy / PyTorch / PIL — zero GPU or ComfyUI runtime server dependencies.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
import json
import math
import os
import re
from typing import Any, Mapping, Sequence

import numpy as np
from PIL import Image
import torch

from . import timeline as rules
from . import visual_memory

__all__ = [
    "MAX_WINDOWS",
    "GRID_STEP",
    "DRIFT_GRADUAL",
    "DRIFT_ABRUPT_SEAM",
    "DRIFT_FOREGROUND_POP_IN",
    "DRIFT_SCENE_RETURN",
    "DRIFT_KINDS",
    "ClipSignature",
    "ClusterConsistency",
    "ConsistencyAlert",
    "ClipConsistencyStatus",
    "SequenceConsistencyReport",
    "AnchorMoment",
    "ClipAnchorRecommendation",
    "extract_clip_signature",
    "foreground_similarity",
    "background_similarity",
    "clip_similarity",
    "analyze_sequence_consistency",
    "phase_aligned_moments",
    "recommend_memory_anchors",
    "apply_recommended_anchors",
    "analyze_sequence_folder",
]

MAX_WINDOWS = 3
GRID_STEP = 17

DRIFT_GRADUAL = "gradual_generational_drift"
DRIFT_ABRUPT_SEAM = "abrupt_seam_disconnection"
DRIFT_FOREGROUND_POP_IN = "foreground_pop_in"
DRIFT_SCENE_RETURN = "scene_return_mismatch"
DRIFT_KINDS = (
    DRIFT_GRADUAL,
    DRIFT_ABRUPT_SEAM,
    DRIFT_FOREGROUND_POP_IN,
    DRIFT_SCENE_RETURN,
)
DEFAULT_CUSUM_ALLOWANCE = 0.075
DEFAULT_CUSUM_THRESHOLD = 0.18

# Precomputed 16385-entry sRGB -> linear float32 LUT (L1-cache resident, < 1.5e-5 max error)
_LUT_STEPS = 16384
_LUT_GRID = np.linspace(0.0, 1.0, _LUT_STEPS + 1, dtype=np.float64)
_SRGB_TO_LINEAR_LUT = np.where(
    _LUT_GRID <= 0.04045,
    _LUT_GRID / 12.92,
    ((_LUT_GRID + 0.055) / 1.055) ** 2.4,
).astype(np.float32)

# Fused sRGB linear -> D65-normalized CIE XYZ matrix (transpose for right-multiplication)
_SRGB_TO_XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ],
    dtype=np.float64,
)
_D65_WHITE = np.array([0.95047, 1.00000, 1.08883], dtype=np.float64)
_LINEAR_TO_D65_XYZ_T = (_SRGB_TO_XYZ / _D65_WHITE[:, None]).T.astype(np.float32)

_LAB_EPS = np.float64((6.0 / 29.0) ** 3)
_LAB_KAPPA_SLOPE = np.float64(1.0 / (3.0 * (6.0 / 29.0) ** 2))
_LAB_OFFSET = np.float64(4.0 / 29.0)
_F_LUT_STEPS = 32768
_F_LUT_GRID = np.linspace(0.0, 1.02, _F_LUT_STEPS + 1, dtype=np.float64)
_XYZ_TO_F_LUT = np.where(
    _F_LUT_GRID > _LAB_EPS,
    np.cbrt(_F_LUT_GRID),
    _F_LUT_GRID * _LAB_KAPPA_SLOPE + _LAB_OFFSET,
).astype(np.float32)
_F_LUT_SCALE = np.float32(_F_LUT_STEPS / 1.02)

# Pre-allocated CPU torch LUTs & projection matrix for multi-threaded ATen batch extraction
_SRGB_TO_LINEAR_LUT_T = torch.from_numpy(_SRGB_TO_LINEAR_LUT)
_XYZ_TO_F_LUT_T = torch.from_numpy(_XYZ_TO_F_LUT)
_LINEAR_TO_D65_XYZ_T_TORCH = torch.from_numpy(np.ascontiguousarray(_LINEAR_TO_D65_XYZ_T))

# Chrominance soft-histogram grid over a*, b* in [-70, +70] (8x8 = 64 bins)
_HIST_BINS = 8
_HIST_MIN = np.float32(-70.0)
_HIST_SCALE = np.float32((_HIST_BINS - 1) / 140.0)

# Cast @mention extraction (excludes H3 media slot mentions @imageN, @videoN, @video_audioN, @audioN, @chunk)
_CAST_MENTION_RE = re.compile(r"(?<![\w@])@([A-Za-z_][A-Za-z0-9_-]*)(?!\w)")
_RESERVED_MEDIA_MENTION_RE = re.compile(r"^(?:image\d+|video\d+|video_audio\d+|audio\d+|chunk)$", re.IGNORECASE)

# Cached spatial masks & orthonormal 1D DCT-II basis matrices by frame dimensions
_DCT_CACHE: dict[int, np.ndarray] = {}
_GEOM_CACHE: dict[tuple[int, int], dict[str, Any]] = {}


class _NormalizedKeyDict(dict):
    """Dictionary supporting exact keys plus case-insensitive and `@`-stripped alias lookup."""

    def __init__(self, *args, **kwargs):
        super().__init__()
        self._aliases: dict[str, str] = {}
        if args or kwargs:
            self.update(*args, **kwargs)

    @staticmethod
    def _norm(key: Any) -> str:
        if not isinstance(key, str):
            return ""
        cleaned = key.strip().lower()
        if cleaned.startswith("@"):
            cleaned = cleaned[1:]
        return re.sub(r"\s+", " ", cleaned)

    def register_alias(self, alias: str, target_key: str) -> None:
        if target_key in self and isinstance(alias, str) and alias.strip():
            self._aliases[self._norm(alias)] = target_key

    def _resolve(self, key: Any) -> Any:
        if super().__contains__(key):
            return key
        norm = self._norm(key)
        if norm and norm in self._aliases:
            return self._aliases[norm]
        return key

    def __setitem__(self, key: Any, value: Any) -> None:
        super().__setitem__(key, value)
        norm = self._norm(key)
        if norm:
            self._aliases[norm] = key

    def __getitem__(self, key: Any) -> Any:
        return super().__getitem__(self._resolve(key))

    def __contains__(self, key: Any) -> bool:
        return super().__contains__(self._resolve(key))

    def get(self, key: Any, default: Any = None) -> Any:
        resolved = self._resolve(key)
        return super().get(resolved, default)


@dataclass
class ClipSignature:
    """Invariant multi-zone perceptual and structural descriptor for a single clip."""

    sampled_indices: tuple[int, int, int]
    frame_count: int
    grid_lab_mean: np.ndarray          # (3, 3, 3) float32 [p10..p90] trimmed Lab mean
    grid_lab_std: np.ndarray           # (3, 3, 3) float32 [p10..p90] trimmed Lab std
    vignette_ratio: float              # corner_L / max(center_L, 5.0)
    symmetric_vignette: float          # 4-corner symmetric radial darkening in [0, 1]
    dct_ac: np.ndarray                 # (63,) float32 L2-normalized 8x8 orthonormal DCT AC vector
    dct_ac_energy: float               # resolution-normalized AC RMS energy in L* units
    laplacian_var: float               # native-pixel 2D discrete Laplacian variance
    gradient_coherence: float          # Sobel local structure-tensor coherence in [0, 1]
    coherent_sharpness: float          # coherence-weighted edge sharpness
    nyquist_energy: float              # native-pixel (-1)^(x+y) checkerboard Nyquist RMS energy
    sharpness_to_crackle_ratio: float  # coherent_sharpness / (nyquist_energy + eps)
    center_chroma_hist: np.ndarray     # (64,) float32 L1-normalized inner-ellipse (a*, b*) histogram
    periphery_chroma_hist: np.ndarray  # (64,) float32 L1-normalized outer-ring (a*, b*) histogram
    center_lab_mean: np.ndarray        # (3,) float32 inner-ellipse trimmed Lab mean
    periphery_lab_mean: np.ndarray     # (3,) float32 outer-ring trimmed Lab mean
    opening_grid_lab: np.ndarray       # (3, 3, 3) float32 opening-frame 3x3 Lab mean
    closing_grid_lab: np.ndarray       # (3, 3, 3) float32 closing-frame 3x3 Lab mean
    opening_center_hist: np.ndarray    # (64,) float32 opening-frame inner-ellipse histogram
    closing_center_hist: np.ndarray    # (64,) float32 closing-frame inner-ellipse histogram
    opening_periphery_hist: np.ndarray # (64,) float32 opening-frame outer-ring histogram
    closing_periphery_hist: np.ndarray # (64,) float32 closing-frame outer-ring histogram
    opening_center_lab: np.ndarray     # (3,) float32 opening-frame inner-ellipse Lab mean
    closing_center_lab: np.ndarray     # (3,) float32 closing-frame inner-ellipse Lab mean
    opening_periphery_lab: np.ndarray  # (3,) float32 opening-frame outer-ring Lab mean
    closing_periphery_lab: np.ndarray  # (3,) float32 closing-frame outer-ring Lab mean


@dataclass
class ClusterConsistency:
    """Pairwise consistency matrix, fidelity/health curves, and CUSUM drift result for a clip cluster."""

    cluster_kind: str                  # "scene_run" | "location" | "cast"
    cluster_id: str
    clip_indices: list[int]
    box_ids: list[str]
    similarity_matrix: np.ndarray      # (K, K) float64 symmetric in [0, 1]
    root_fidelity: list[float]         # S_root(k) in [0, 1]
    adjacent_fidelity: list[float]     # S_adj(k) in [0, 1]
    quality_health: list[float]        # Q_qual(k) in (0, 1]
    cusum_curve: list[float]           # One-sided Page-Hinkley / CUSUM statistic C_k >= 0
    drifted: bool = False
    drift_onset_index: int | None = None
    cusum_alarm_index: int | None = None
    drift_kind: str | None = None
    flagged_clip_indices: list[int] = field(default_factory=list)


@dataclass
class ConsistencyAlert:
    """Diagnostic alert emitted when a cluster exhibits sustained drift or an illegal discontinuity."""

    cluster_kind: str
    cluster_id: str
    drift_kind: str
    drift_onset_index: int
    alarm_index: int
    affected_indices: list[int]
    message: str


@dataclass
class ClipConsistencyStatus:
    """Aggregated multi-cluster consistency and degradation metrics for one timeline clip."""

    index: int
    box_id: str
    location: str | None
    cast: tuple[str, ...]
    is_cut: bool
    is_new_scene: bool
    root_fidelity: float
    location_root_fidelity: float
    adjacent_fidelity: float
    quality_health: float
    foreground_seam_similarity: float
    background_seam_similarity: float
    drifted: bool = False
    drift_kind: str | None = None
    drift_kinds: tuple[str, ...] = ()


@dataclass
class SequenceConsistencyReport:
    """Full multi-scene sequence consistency analysis across scene runs, locations, and cast entities."""

    signatures: list[ClipSignature]
    scene_runs: list[ClusterConsistency]
    location_clusters: dict[str, ClusterConsistency]
    cast_clusters: dict[str, ClusterConsistency]
    clips: list[ClipConsistencyStatus]
    alerts: list[ConsistencyAlert]
    drifted: bool
    drift_onset_index: int | None
    flagged_indices: list[int]
    _scene_matrix: np.ndarray | None = field(default=None, repr=False)


@dataclass
class AnchorMoment:
    """One phase-aligned 5-frame visual memory anchor recommendation."""

    box_id: str
    box_index: int
    frame: int
    generated_frame: int
    score: float
    root_fidelity: float
    quality_health: float
    cast_overlap: float
    diversity: float
    label: str = "visual continuity"

    def to_memory_dict(self) -> dict[str, int | str]:
        return {
            "box": str(self.box_id),
            "frame": int(self.frame),
            "label": str(self.label),
        }


@dataclass
class ClipAnchorRecommendation:
    """Recommended `selected` memory anchors for a target timeline clip respecting `MAX_WINDOWS=3`."""

    box_id: str
    box_index: int
    drifted: bool
    drift_kinds: tuple[str, ...]
    replays_previous: bool
    reserved_replay_slots: int
    explicit_slot_budget: int
    anchors: list[AnchorMoment]

    @property
    def memories(self) -> list[dict[str, int | str]]:
        return [anchor.to_memory_dict() for anchor in self.anchors]


def _dct_basis_8(size: int) -> np.ndarray:
    """Cached orthonormal 1D DCT-II basis matrix of shape `(8, size)` in float32."""
    cached = _DCT_CACHE.get(size)
    if cached is not None:
        return cached
    k = min(8, size)
    n = np.arange(size, dtype=np.float64)[None, :]
    freq = np.arange(k, dtype=np.float64)[:, None]
    mat = np.cos(np.pi * (2.0 * n + 1.0) * freq / (2.0 * size))
    mat[0, :] *= math.sqrt(1.0 / size)
    if k > 1:
        mat[1:, :] *= math.sqrt(2.0 / size)
    if k < 8:
        padded = np.zeros((8, size), dtype=np.float64)
        padded[:k, :] = mat
        mat = padded
    out = mat.astype(np.float32)
    _DCT_CACHE[size] = out
    return out


def _spatial_geometry(h: int, w: int) -> dict[str, Any]:
    """Cached 3x3 cell flat indices, radial vignette masks, and subject/periphery masks for `(h, w)`."""
    cached = _GEOM_CACHE.get((h, w))
    if cached is not None:
        return cached

    row_edges = np.linspace(0, h, 4, dtype=int)
    col_edges = np.linspace(0, w, 4, dtype=int)
    grid_indices = []
    for r in range(3):
        r0, r1 = int(row_edges[r]), max(int(row_edges[r]) + 1, int(row_edges[r + 1]))
        r1 = min(h, r1)
        r0 = min(r0, r1 - 1)
        for c in range(3):
            c0, c1 = int(col_edges[c]), max(int(col_edges[c]) + 1, int(col_edges[c + 1]))
            c1 = min(w, c1)
            c0 = min(c0, c1 - 1)
            rr = np.arange(r0, r1, dtype=np.int32)[:, None]
            cc = np.arange(c0, c1, dtype=np.int32)[None, :]
            grid_indices.append((rr * w + cc).ravel())

    max_cell = max(len(idx) for idx in grid_indices)
    uniform_cells = [
        idx if len(idx) == max_cell else idx[np.linspace(0, len(idx) - 1, max_cell, dtype=np.int32)]
        for idx in grid_indices
    ]
    cell_matrix = np.stack(uniform_cells, axis=0)

    v = ((np.arange(h, dtype=np.float32) + 0.5) / float(h) * 2.0 - 1.0)[:, None]
    u = ((np.arange(w, dtype=np.float32) + 0.5) / float(w) * 2.0 - 1.0)[None, :]
    r_dist = np.sqrt(u * u + v * v)

    vig_center_idx = np.flatnonzero((r_dist <= 0.58).ravel())
    vig_corner_idx = np.flatnonzero((r_dist >= 1.04).ravel())
    if vig_center_idx.size == 0:
        vig_center_idx = np.array([(h // 2) * w + (w // 2)], dtype=np.int64)
    if vig_corner_idx.size == 0:
        vig_corner_idx = np.array([0, w - 1, (h - 1) * w, h * w - 1], dtype=np.int64)

    # Tight inner central ellipse (actor / foreground wardrobe proxy) vs disjoint outer border ring (room proxy)
    inner_mask = ((u / 0.28) ** 2 + (v / 0.36) ** 2) <= 1.0
    inner_idx = np.flatnonzero(inner_mask.ravel())
    if inner_idx.size < 4:
        cy0, cy1 = max(0, h // 2 - 1), min(h, h // 2 + 2)
        cx0, cx1 = max(0, w // 2 - 1), min(w, w // 2 + 2)
        rr = np.arange(cy0, cy1)[:, None]
        cc = np.arange(cx0, cx1)[None, :]
        inner_idx = (rr * w + cc).ravel()

    outer_mask = (np.maximum(np.abs(u), np.abs(v)) >= 0.66) & (~inner_mask)
    outer_idx = np.flatnonzero(outer_mask.ravel())
    if outer_idx.size < 4:
        border = np.zeros((h, w), dtype=bool)
        border[0, :] = border[-1, :] = border[:, 0] = border[:, -1] = True
        outer_idx = np.flatnonzero(border.ravel())

    # Precompute uniform 60-sample gather slices for inner/outer histograms and vignette/region L*
    q_vig = 60
    q_reg = 64
    vc_sub = vig_center_idx[np.linspace(0, vig_center_idx.size - 1, min(q_vig, vig_center_idx.size), dtype=np.int32)]
    vk_sub = vig_corner_idx[np.linspace(0, vig_corner_idx.size - 1, min(q_vig, vig_corner_idx.size), dtype=np.int32)]
    if vc_sub.size < q_vig:
        vc_sub = np.resize(vc_sub, (q_vig,))
    if vk_sub.size < q_vig:
        vk_sub = np.resize(vk_sub, (q_vig,))

    in_sub = inner_idx[np.linspace(0, inner_idx.size - 1, min(q_reg, inner_idx.size), dtype=np.int32)]
    out_sub = outer_idx[np.linspace(0, outer_idx.size - 1, min(q_reg, outer_idx.size), dtype=np.int32)]
    if in_sub.size < q_reg:
        in_sub = np.resize(in_sub, (q_reg,))
    if out_sub.size < q_reg:
        out_sub = np.resize(out_sub, (q_reg,))

    m_cell = int(cell_matrix.shape[1])
    cell_q_idx = np.linspace(0, 3 * m_cell - 1, q_vig, dtype=np.int32)
    cell_flat = cell_matrix.reshape(-1).astype(np.int64)
    c1 = cell_flat.size
    c2 = c1 + q_vig
    c3 = c2 + q_vig
    c4 = c3 + q_reg
    c5 = c4 + q_reg
    all_gather = np.concatenate([cell_flat, vc_sub.astype(np.int64), vk_sub.astype(np.int64), in_sub.astype(np.int64), out_sub.astype(np.int64)])

    geom = {
        "grid_indices": grid_indices,
        "cell_matrix": cell_matrix,
        "all_gather_t": torch.from_numpy(all_gather),
        "gather_cuts": (c1, c2, c3, c4, c5),
        "cell_q_idx_t": torch.from_numpy(cell_q_idx.astype(np.int64)),
        "q_vig": q_vig,
        "q_reg": q_reg,
        "m_cell": m_cell,
        "dct_h_t": torch.from_numpy(_dct_basis_8(h)),
        "dct_w_t_T": torch.from_numpy(np.ascontiguousarray(_dct_basis_8(w).T)),
    }
    _GEOM_CACHE[(h, w)] = geom
    return geom


def _sample_three_frames_tensor(
    frames: Any,
    *,
    context_frames: int = 0,
    trim_in: int = 0,
    trim_out: int | None = None,
    validate_finite: bool = True,
) -> tuple[torch.Tensor, tuple[int, int, int], int]:
    """Extract only `(opening, midpoint, closing)` RGB frames as a CPU `torch.Tensor` `(3, H, W, 3)` float32."""
    if isinstance(frames, torch.Tensor):
        t = frames.detach()
        if t.ndim == 3:
            t = t.unsqueeze(0)
        if t.ndim != 4:
            raise ValueError(f"Expected 4D [F, H, W, C] frame tensor, got shape {tuple(t.shape)}")
        channel_first = t.shape[-1] not in (3, 4) and t.shape[1] in (3, 4)
        total = int(t.shape[0])
        if total <= 0:
            raise ValueError("Clip frames tensor is empty.")
        indices = _resolve_sample_indices(total, context_frames=context_frames, trim_in=trim_in, trim_out=trim_out)
        i0, i1, i2 = indices
        if i0 == i1 == i2:
            sub = t[i0 : i0 + 1].expand(3, *t.shape[1:])
        else:
            sub = torch.stack((t[i0], t[i1], t[i2]), dim=0)
        if sub.device.type != "cpu":
            sub = sub.cpu()
        if channel_first:
            sub = sub.permute(0, 2, 3, 1)
        if sub.shape[-1] != 3:
            sub = sub[..., :3]
        if sub.shape[1] < 4 or sub.shape[2] < 4 or sub.shape[3] < 3:
            raise ValueError(f"Clip frames must have shape [F, H>=4, W>=4, C>=3]; got {tuple(sub.shape)}")
        if not sub.is_floating_point():
            rgb_t = sub.to(torch.float32) * (1.0 / 255.0)
            return torch.clamp(rgb_t, 0.0, 1.0) if validate_finite else rgb_t, indices, total
        rgb_t = sub.to(torch.float32) if sub.dtype != torch.float32 else sub
        if validate_finite:
            mn_t, mx_t = torch.aminmax(rgb_t)
            mn_v, mx_v = float(mn_t.item()), float(mx_t.item())
            if not (math.isfinite(mn_v) and math.isfinite(mx_v)):
                raise ValueError("Clip frames contain non-finite NaN or Inf values.")
            if mx_v > 1.001:
                rgb_t = rgb_t * (1.0 / 255.0)
                rgb_t = torch.clamp(rgb_t, 0.0, 1.0)
            elif mn_v < 0.0 or mx_v > 1.0:
                rgb_t = torch.clamp(rgb_t, 0.0, 1.0)
        return rgb_t, indices, total

    if isinstance(frames, np.ndarray):
        arr_in = frames[None, ...] if frames.ndim == 3 else frames
        if arr_in.ndim != 4:
            raise ValueError(f"Expected 4D [F, H, W, C] ndarray, got shape {arr_in.shape}")
        channel_first = arr_in.shape[-1] not in (3, 4) and arr_in.shape[1] in (3, 4)
        total = int(arr_in.shape[0])
        if total <= 0:
            raise ValueError("Clip frames array is empty.")
        indices = _resolve_sample_indices(total, context_frames=context_frames, trim_in=trim_in, trim_out=trim_out)
        arr = arr_in[list(indices)]
        if channel_first:
            arr = np.transpose(arr, (0, 2, 3, 1))
        arr = arr[..., :3]
    elif isinstance(frames, Sequence):
        total = len(frames)
        if total <= 0:
            raise ValueError("Clip frames sequence is empty.")
        indices = _resolve_sample_indices(total, context_frames=context_frames, trim_in=trim_in, trim_out=trim_out)
        picked = []
        for idx in indices:
            item = frames[idx]
            if isinstance(item, Image.Image):
                rgb_img = item.convert("RGB") if item.mode != "RGB" else item
                picked.append(np.asarray(rgb_img))
            elif isinstance(item, torch.Tensor):
                it = item.detach().cpu()
                if it.ndim == 3 and it.shape[-1] not in (3, 4) and it.shape[0] in (3, 4):
                    it = it.permute(1, 2, 0)
                picked.append(it[..., :3].numpy())
            else:
                ia = np.asarray(item)
                if ia.ndim == 3 and ia.shape[-1] not in (3, 4) and ia.shape[0] in (3, 4):
                    ia = np.transpose(ia, (1, 2, 0))
                picked.append(ia[..., :3])
        if len({p.shape[:2] for p in picked}) != 1:
            raise ValueError("Sampled frames in clip do not share common (H, W) dimensions.")
        arr = np.stack(picked, axis=0)
    else:
        raise TypeError(f"Unsupported clip frames type: {type(frames)!r}")

    if arr.ndim != 4 or arr.shape[1] < 4 or arr.shape[2] < 4 or arr.shape[3] < 3:
        raise ValueError(f"Clip frames must have shape [F, H>=4, W>=4, C>=3]; got {arr.shape}")

    if np.issubdtype(arr.dtype, np.integer):
        rgb_t = torch.from_numpy(np.ascontiguousarray(arr)).to(torch.float32) * (1.0 / 255.0)
    else:
        rgb_t = torch.from_numpy(np.ascontiguousarray(arr, dtype=np.float32))
        if not bool(torch.isfinite(rgb_t).all()):
            raise ValueError("Clip frames contain non-finite NaN or Inf values.")
        if float(rgb_t.max()) > 1.001:
            rgb_t = rgb_t * (1.0 / 255.0)
    return torch.clamp(rgb_t, 0.0, 1.0), indices, total


def _resolve_sample_indices(
    total: int,
    *,
    context_frames: int = 0,
    trim_in: int = 0,
    trim_out: int | None = None,
) -> tuple[int, int, int]:
    ctx = max(0, int(context_frames or 0))
    t_in = max(0, int(trim_in or 0))
    base = ctx if (ctx > 0 and total > ctx) else 0
    start = min(total - 1, base + t_in)
    if trim_out is not None:
        raw_end = base + max(t_in + 1, int(trim_out))
        stop = max(start + 1, min(total, raw_end))
    else:
        stop = total
    open_idx = int(start)
    close_idx = int(max(start, stop - 1))
    mid_idx = int((open_idx + close_idx) // 2)
    return (open_idx, mid_idx, close_idx)


def _srgb_to_lab_torch(rgb_t: torch.Tensor) -> torch.Tensor:
    """Fast multi-threaded ATen LUT sRGB `[..., 3]` in `[0, 1]` -> CIELAB `(L*, a*, b*)` float32."""
    orig_shape = rgb_t.shape
    lut_idx = (rgb_t.reshape(-1) * float(_LUT_STEPS) + 0.5).to(torch.int64)
    linear = _SRGB_TO_LINEAR_LUT_T.index_select(0, lut_idx).reshape(orig_shape)
    xyz = torch.clamp(linear @ _LINEAR_TO_D65_XYZ_T_TORCH, 0.0, 1.02)
    f_idx = (xyz.reshape(-1) * float(_F_LUT_SCALE) + 0.5).to(torch.int64)
    f = _XYZ_TO_F_LUT_T.index_select(0, f_idx).reshape(orig_shape)
    fy = f[..., 1]
    L = 116.0 * fy - 16.0
    a = 500.0 * (f[..., 0] - fy)
    b = 200.0 * (fy - f[..., 2])
    return torch.stack((L, a, b), dim=-1)


def _trimmed_moments_last_axis_np(rows_2d: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Contiguous L1-cache `axis=-1` `np.partition` `[p10..p90]` trimmed mean & std for `(R, N)` float32."""
    n = int(rows_2d.shape[1])
    lo = int(0.10 * n)
    hi = max(lo + 1, int(math.ceil(0.90 * n)))
    if lo == 0 and hi >= n:
        mean = rows_2d.mean(axis=1, dtype=np.float32)
        diff = rows_2d - mean[:, None]
        return mean, np.sqrt((diff * diff).mean(axis=1, dtype=np.float32))
    pivots = (lo, hi - 1) if lo < hi - 1 else (lo,)
    trimmed = np.partition(rows_2d, pivots, axis=-1)[:, lo:hi]
    mean = trimmed.mean(axis=1, dtype=np.float32)
    diff = trimmed - mean[:, None]
    std = np.sqrt((diff * diff).mean(axis=1, dtype=np.float32))
    return mean, std


def _soft_ab_histogram_torch(ab_t: torch.Tensor) -> torch.Tensor:
    """Fast ATen `scatter_add_` 8x8 `(a*, b*)` L1-normalized soft histograms for `(B, M, 2)` float32."""
    bsz, m_pts, _ = ab_t.shape
    size = _HIST_BINS * _HIST_BINS
    if bsz == 0:
        return torch.zeros((0, size), dtype=torch.float32)
    if m_pts == 0:
        return torch.full((bsz, size), 1.0 / size, dtype=torch.float32)

    fa = torch.clamp((ab_t[..., 0] - float(_HIST_MIN)) * float(_HIST_SCALE), 0.0, float(_HIST_BINS - 1.0001))
    fb = torch.clamp((ab_t[..., 1] - float(_HIST_MIN)) * float(_HIST_SCALE), 0.0, float(_HIST_BINS - 1.0001))
    ia = fa.to(torch.int64)
    ib = fb.to(torch.int64)
    wa = fa - ia.to(torch.float32)
    wb = fb - ib.to(torch.float32)
    ia1 = torch.clamp(ia + 1, max=_HIST_BINS - 1)
    ib1 = torch.clamp(ib + 1, max=_HIST_BINS - 1)

    hist_t = torch.zeros((bsz, size), dtype=torch.float32)
    hist_t.scatter_add_(1, ia * _HIST_BINS + ib, (1.0 - wa) * (1.0 - wb))
    hist_t.scatter_add_(1, ia * _HIST_BINS + ib1, (1.0 - wa) * wb)
    hist_t.scatter_add_(1, ia1 * _HIST_BINS + ib, wa * (1.0 - wb))
    hist_t.scatter_add_(1, ia1 * _HIST_BINS + ib1, wa * wb)

    sums = hist_t.sum(dim=1, keepdim=True)
    return torch.where(sums > 1e-9, hist_t / torch.clamp(sums, min=1e-9), torch.full_like(hist_t, 1.0 / size))


def _symmetric_vignette_luma_torch(L_t: torch.Tensor) -> torch.Tensor:
    """Vectorized 4-corner symmetric radial darkening score in `[0, 1]` on `(B, 3, H, W)` `L*`."""
    y = L_t.mean(dim=1)  # (B, H, W)
    bsz, h, w = y.shape
    if h < 8 or w < 8:
        return torch.zeros((bsz,), dtype=torch.float32)
    ph, pw = max(2, h // 8), max(2, w // 8)
    tl = y[:, :ph, :pw].mean(dim=(1, 2))
    tr = y[:, :ph, -pw:].mean(dim=(1, 2))
    bl = y[:, -ph:, :pw].mean(dim=(1, 2))
    br = y[:, -ph:, -pw:].mean(dim=(1, 2))
    top_mid = y[:, :ph, w // 4 : w - w // 4].mean(dim=(1, 2))
    bot_mid = y[:, -ph:, w // 4 : w - w // 4].mean(dim=(1, 2))
    left_mid = y[:, h // 4 : h - h // 4, :pw].mean(dim=(1, 2))
    right_mid = y[:, h // 4 : h - h // 4, -pw:].mean(dim=(1, 2))

    def pair_drop(
        mid: torch.Tensor, c1: torch.Tensor, adj1: torch.Tensor, c2: torch.Tensor, adj2: torch.Tensor
    ) -> torch.Tensor:
        has_falloff = torch.maximum(adj1 - c1, adj2 - c2) > 0.0
        drop = torch.minimum(mid - c1, mid - c2)
        score = torch.clamp(drop, min=0.0) / torch.clamp(mid, min=12.0)
        return torch.where(has_falloff, score, torch.zeros_like(score))

    top_s = pair_drop(top_mid, tl, y[:, :ph, pw : 2 * pw].mean(dim=(1, 2)), tr, y[:, :ph, -2 * pw : -pw].mean(dim=(1, 2)))
    bot_s = pair_drop(bot_mid, bl, y[:, -ph:, pw : 2 * pw].mean(dim=(1, 2)), br, y[:, -ph:, -2 * pw : -pw].mean(dim=(1, 2)))
    left_s = pair_drop(left_mid, tl, y[:, ph : 2 * ph, :pw].mean(dim=(1, 2)), bl, y[:, -2 * ph : -ph, :pw].mean(dim=(1, 2)))
    right_s = pair_drop(right_mid, tr, y[:, ph : 2 * ph, -pw:].mean(dim=(1, 2)), br, y[:, -2 * ph : -ph, -pw:].mean(dim=(1, 2)))
    return torch.minimum(torch.maximum(top_s, bot_s), torch.maximum(left_s, right_s))


def _native_sharpness_and_crackle_torch(
    rgb_t: torch.Tensor,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Multi-threaded ATen CPU Laplacian variance, Sobel coherence, coherent sharpness, and Nyquist crackle."""
    bsz, _, h, w, _ = rgb_t.shape
    # Sample representative midpoint frame (index 1) at native 1-pixel adjacency within central <=40x56 patch
    if h > 40 or w > 56:
        ph, pw = min(h, 40), min(w, 56)
        y0 = (h - ph) // 2
        x0 = (w - pw) // 2
        pt = rgb_t[:, 1, y0 : y0 + ph, x0 : x0 + pw, :]
    else:
        pt = rgb_t[:, 1]

    y = pt[..., 0] * 0.2126 + pt[..., 1] * 0.7152 + pt[..., 2] * 0.0722  # (B, H_p, W_p)

    lap = (
        4.0 * y[:, 1:-1, 1:-1]
        - y[:, :-2, 1:-1]
        - y[:, 2:, 1:-1]
        - y[:, 1:-1, :-2]
        - y[:, 1:-1, 2:]
    ).reshape(bsz, -1)
    lap_var_t = lap.var(dim=1, correction=0)

    sy = y[:, :-2, :] + 2.0 * y[:, 1:-1, :] + y[:, 2:, :]
    gx = (sy[:, :, 2:] - sy[:, :, :-2]) * 0.125
    sx = y[:, :, :-2] + 2.0 * y[:, :, 1:-1] + y[:, :, 2:]
    gy = (sx[:, 2:, :] - sx[:, :-2, :]) * 0.125

    gx2 = gx * gx
    gy2 = gy * gy
    j_diff = gx2 - gy2
    j_cross = 2.0 * gx * gy
    j_energy = gx2 + gy2

    if j_energy.shape[1] >= 3 and j_energy.shape[2] >= 3:
        stacked_j = torch.stack((j_diff, j_cross, j_energy), dim=1)  # (B, 3, Gh, Gw)
        boxed = torch.nn.functional.avg_pool2d(stacked_j, kernel_size=3, stride=1)
        bd, bc, be = boxed[:, 0], boxed[:, 1], boxed[:, 2]
        coh_map = torch.clamp(torch.sqrt(bd * bd + bc * bc) / (be + 1e-7), 0.0, 1.0)
        weighted = (coh_map * be).reshape(bsz, -1)
        total_e = be.reshape(bsz, -1).sum(dim=1)
        grad_coh_t = torch.where(
            total_e > 1e-9, weighted.sum(dim=1) / torch.clamp(total_e, min=1e-9), torch.zeros_like(total_e)
        )
        sobel_coh_rms_t = torch.sqrt(weighted.mean(dim=1))
    else:
        flat_e = j_energy.reshape(bsz, -1)
        total_e = flat_e.sum(dim=1)
        grad_coh_t = torch.where(total_e > 1e-9, torch.ones_like(total_e), torch.zeros_like(total_e))
        sobel_coh_rms_t = torch.sqrt(flat_e.mean(dim=1))

    hp_x = 2.0 * y[:, :, 1:-1] - y[:, :, :-2] - y[:, :, 2:]
    nyq = (2.0 * hp_x[:, 1:-1, :] - hp_x[:, :-2, :] - hp_x[:, 2:, :]) * (1.0 / 16.0)
    nyq_e_t = torch.sqrt((nyq * nyq).reshape(bsz, -1).mean(dim=1))

    # Subtract exact Nyquist checkerboard variance (64 * E_nyq^2) so grain/crackle never masquerades as true sharpness
    clean_lap_var_t = torch.clamp(lap_var_t - 64.0 * nyq_e_t * nyq_e_t, min=0.0)
    coh_sharp_t = sobel_coh_rms_t + 0.35 * torch.sqrt(clean_lap_var_t * torch.clamp(grad_coh_t, min=0.0))
    s2c_t = coh_sharp_t / (nyq_e_t + 0.004)

    return (
        lap_var_t.numpy(),
        grad_coh_t.numpy(),
        coh_sharp_t.numpy(),
        nyq_e_t.numpy(),
        s2c_t.numpy(),
    )


def _extract_signatures_batch(
    rgb_t: torch.Tensor,
    sampled_indices_list: list[tuple[int, int, int]],
    frame_counts: list[int],
) -> list[ClipSignature]:
    """Pure ATen CPU batch extraction of `ClipSignature` across `B` clips of shape `(B, 3, H, W, 3)`."""
    with torch.no_grad():
        bsz, _, h, w, _ = rgb_t.shape
        lap_v, grad_c, coh_s, nyq_e, s2c = _native_sharpness_and_crackle_torch(rgb_t)

        if h > 22 or w > 30:
            sh = (h + 21) // 22
            sw = (w + 29) // 30
            oh = min(h - 1, sh // 2)
            ow = min(w - 1, sw // 2)
            rgb_s = rgb_t[:, :, oh::sh, ow::sw, :]
        else:
            rgb_s = rgb_t

        _, _, hs, ws, _ = rgb_s.shape
        geom = _spatial_geometry(hs, ws)
        lab_t = _srgb_to_lab_torch(rgb_s)            # (B, 3, hs, ws, 3)
        lab_flat = lab_t.reshape(bsz, 3, hs * ws, 3)

        # Single fused gather across cells, radial vignette masks, and inner/outer regions!
        c1, c2, c3, c4, c5 = geom["gather_cuts"]
        m_cell = geom["m_cell"]
        q_vig = geom["q_vig"]
        gathered = lab_flat.index_select(2, geom["all_gather_t"])
        cells = gathered[:, :, :c1, :].reshape(bsz, 3, 9, m_cell, 3)
        vig_c_t = gathered[:, :, c1:c2, 0]           # (B, 3, q_vig)
        vig_k_t = gathered[:, :, c2:c3, 0]           # (B, 3, q_vig)
        inner_3f = gathered[:, :, c3:c4, :]          # (B, 3, q_reg, 3)
        outer_3f = gathered[:, :, c4:c5, :]          # (B, 3, q_reg, 3)

        # 1. Single fused contiguous axis=-1 np.partition across ALL 27 grid channels + 8 regional channels (35 * B rows)!
        # cells_27: (B, 9, 3, 3*m_cell) -> subsample to q_vig along last axis
        cells_27 = cells.permute(0, 2, 4, 1, 3).reshape(bsz, 27, 3 * m_cell).index_select(2, geom["cell_q_idx_t"])
        reg_8 = torch.cat(
            (
                vig_c_t[:, :, :q_vig].reshape(bsz, 1, 3 * q_vig)[:, :, ::3],
                vig_k_t[:, :, :q_vig].reshape(bsz, 1, 3 * q_vig)[:, :, ::3],
                inner_3f[:, :, :q_vig, :].permute(0, 3, 1, 2).reshape(bsz, 3, 3 * q_vig)[:, :, ::3],
                outer_3f[:, :, :q_vig, :].permute(0, 3, 1, 2).reshape(bsz, 3, 3 * q_vig)[:, :, ::3],
            ),
            dim=1,
        )  # (B, 8, q_vig)
        all_35_np = torch.cat((cells_27, reg_8), dim=1).reshape(bsz * 35, q_vig).contiguous().numpy()
        mean_35, std_35 = _trimmed_moments_last_axis_np(all_35_np)
        mean_35 = mean_35.reshape(bsz, 35)
        std_35 = std_35.reshape(bsz, 35)

        grid_lab_means = mean_35[:, :27].reshape(bsz, 3, 3, 3)
        grid_lab_stds = std_35[:, :27].reshape(bsz, 3, 3, 3)
        vig_ratios = mean_35[:, 28] / np.maximum(mean_35[:, 27], np.float32(5.0))
        center_lab_means = mean_35[:, 29:32]
        periphery_lab_means = mean_35[:, 32:35]

        opening_grids = cells[:, 0].mean(dim=2).reshape(bsz, 3, 3, 3).numpy()
        closing_grids = cells[:, 2].mean(dim=2).reshape(bsz, 3, 3, 3).numpy()
        sym_vigs = _symmetric_vignette_luma_torch(lab_t[..., 0]).numpy()

        # 2. Batched 2D 8x8 Orthonormal DCT Structural Layout Fingerprint
        L_mean_frames = lab_t[..., 0].mean(dim=1)    # (B, hs, ws)
        dct_8x8 = torch.matmul(torch.matmul(geom["dct_h_t"], L_mean_frames), geom["dct_w_t_T"])
        ac_raw = dct_8x8.reshape(bsz, 64)[:, 1:]
        ac_norms = torch.linalg.vector_norm(ac_raw, dim=1)
        dct_energies = (ac_norms * (1.0 / math.sqrt(float(hs * ws)))).numpy()
        safe_norms = torch.where(ac_norms > 1e-6, ac_norms, torch.ones_like(ac_norms)).unsqueeze(1)
        dct_acs = torch.where((ac_norms > 1e-6).unsqueeze(1), ac_raw / safe_norms, torch.zeros_like(ac_raw)).numpy()

        # 3. Single fused ATen scatter_add_ pass for all inner & outer histograms across (open, mid, close)!
        open_center_labs = inner_3f[:, 0].mean(dim=1).numpy()
        close_center_labs = inner_3f[:, 2].mean(dim=1).numpy()
        open_periph_labs = outer_3f[:, 0].mean(dim=1).numpy()
        close_periph_labs = outer_3f[:, 2].mean(dim=1).numpy()

        q_reg = geom["q_reg"]
        both_ab = torch.cat((inner_3f[..., 1:3], outer_3f[..., 1:3]), dim=0).reshape(2 * bsz * 3, q_reg, 2)
        both_hists = _soft_ab_histogram_torch(both_ab).reshape(2, bsz, 3, 64)
        in_h3 = both_hists[0]
        out_h3 = both_hists[1]
        center_hists = in_h3.mean(dim=1).numpy()
        periph_hists = out_h3.mean(dim=1).numpy()
        open_center_hists = in_h3[:, 0].numpy()
        close_center_hists = in_h3[:, 2].numpy()
        open_periph_hists = out_h3[:, 0].numpy()
        close_periph_hists = out_h3[:, 2].numpy()

    out: list[ClipSignature] = []
    for i in range(bsz):
        out.append(ClipSignature(
            sampled_indices=sampled_indices_list[i],
            frame_count=frame_counts[i],
            grid_lab_mean=grid_lab_means[i],
            grid_lab_std=grid_lab_stds[i],
            vignette_ratio=float(vig_ratios[i]),
            symmetric_vignette=float(sym_vigs[i]),
            dct_ac=dct_acs[i],
            dct_ac_energy=float(dct_energies[i]),
            laplacian_var=float(lap_v[i]),
            gradient_coherence=float(grad_c[i]),
            coherent_sharpness=float(coh_s[i]),
            nyquist_energy=float(nyq_e[i]),
            sharpness_to_crackle_ratio=float(s2c[i]),
            center_chroma_hist=center_hists[i],
            periphery_chroma_hist=periph_hists[i],
            center_lab_mean=center_lab_means[i],
            periphery_lab_mean=periphery_lab_means[i],
            opening_grid_lab=opening_grids[i],
            closing_grid_lab=closing_grids[i],
            opening_center_hist=open_center_hists[i],
            closing_center_hist=close_center_hists[i],
            opening_periphery_hist=open_periph_hists[i],
            closing_periphery_hist=close_periph_hists[i],
            opening_center_lab=open_center_labs[i],
            closing_center_lab=close_center_labs[i],
            opening_periphery_lab=open_periph_labs[i],
            closing_periphery_lab=close_periph_labs[i],
        ))
    return out


def extract_clip_signature(
    frames: Any,
    *,
    context_frames: int = 0,
    trim_in: int = 0,
    trim_out: int | None = None,
) -> ClipSignature:
    """Extract the multi-zone perceptual and structural descriptor of a clip from its opening, midpoint,
    and closing post-context frames.
    """
    rgb_t, sampled_indices, total_frames = _sample_three_frames_tensor(
        frames,
        context_frames=context_frames,
        trim_in=trim_in,
        trim_out=trim_out,
    )
    return _extract_signatures_batch(rgb_t.unsqueeze(0), [sampled_indices], [total_frames])[0]


def _hist_similarity(h_a: np.ndarray, h_b: np.ndarray) -> float:
    """Blend of Bhattacharyya coefficient and L2 cosine similarity on L1-normalized histograms."""
    bc = float(np.sqrt(np.maximum(h_a * h_b, 0.0)).sum())
    denom = float(np.linalg.norm(h_a) * np.linalg.norm(h_b))
    cos = float(np.dot(h_a, h_b) / denom) if denom > 1e-12 else 1.0
    return float(np.clip(0.65 * bc + 0.35 * cos, 0.0, 1.0))


def foreground_similarity(sig_a: ClipSignature, sig_b: ClipSignature, *, seam: bool = False) -> float:
    """Perceptual similarity in `[0, 1]` between inner central subject ellipses (actor/wardrobe proxy)."""
    if seam:
        hist_sim = _hist_similarity(sig_a.closing_center_hist, sig_b.opening_center_hist)
        d_lab = float(np.linalg.norm(sig_a.closing_center_lab - sig_b.opening_center_lab))
    else:
        hist_sim = _hist_similarity(sig_a.center_chroma_hist, sig_b.center_chroma_hist)
        d_lab = float(np.linalg.norm(sig_a.center_lab_mean - sig_b.center_lab_mean))
    lab_sim = math.exp(-d_lab / 24.0)
    return float(np.clip(0.62 * hist_sim + 0.38 * lab_sim, 0.0, 1.0))


def background_similarity(sig_a: ClipSignature, sig_b: ClipSignature, *, seam: bool = False) -> float:
    """Perceptual similarity in `[0, 1]` between outer peripheral border rings (set/room proxy)."""
    if seam:
        hist_sim = _hist_similarity(sig_a.closing_periphery_hist, sig_b.opening_periphery_hist)
        d_lab = float(np.linalg.norm(sig_a.closing_periphery_lab - sig_b.opening_periphery_lab))
    else:
        hist_sim = _hist_similarity(sig_a.periphery_chroma_hist, sig_b.periphery_chroma_hist)
        d_lab = float(np.linalg.norm(sig_a.periphery_lab_mean - sig_b.periphery_lab_mean))
    lab_sim = math.exp(-d_lab / 24.0)
    return float(np.clip(0.62 * hist_sim + 0.38 * lab_sim, 0.0, 1.0))


def _dct_similarity(sig_a: ClipSignature, sig_b: ClipSignature) -> float:
    alpha = min(1.0, min(sig_a.dct_ac_energy, sig_b.dct_ac_energy) / 1.5)
    cos_mapped = 0.5 * (1.0 + float(np.clip(np.dot(sig_a.dct_ac, sig_b.dct_ac), -1.0, 1.0)))
    flat_sim = math.exp(-abs(sig_a.dct_ac_energy - sig_b.dct_ac_energy) / 5.0)
    return float(np.clip(alpha * cos_mapped + (1.0 - alpha) * flat_sim, 0.0, 1.0))


def _texture_similarity(sig_a: ClipSignature, sig_b: ClipSignature) -> float:
    d_sharp = abs(math.log((sig_a.coherent_sharpness + 1e-4) / (sig_b.coherent_sharpness + 1e-4)))
    d_nyq = (
        abs(sig_a.nyquist_energy - sig_b.nyquist_energy) / 0.018
        + 0.30 * abs(math.log((sig_a.nyquist_energy + 0.0025) / (sig_b.nyquist_energy + 0.0025)))
    )
    return float(math.exp(-0.42 * d_sharp - 0.42 * d_nyq))


def _grid_lab_similarity(sig_a: ClipSignature, sig_b: ClipSignature, *, seam: bool = False) -> float:
    if seam:
        diff = sig_a.closing_grid_lab - sig_b.opening_grid_lab
    else:
        diff = sig_a.grid_lab_mean - sig_b.grid_lab_mean
    de_grid = float(np.linalg.norm(diff, axis=-1).mean())
    ds_grid = float(np.linalg.norm(sig_a.grid_lab_std - sig_b.grid_lab_std, axis=-1).mean())
    dvig = abs(sig_a.vignette_ratio - sig_b.vignette_ratio) + abs(sig_a.symmetric_vignette - sig_b.symmetric_vignette)
    return float(math.exp(-de_grid / 22.0 - ds_grid / 18.0 - 1.35 * dvig))


def clip_similarity(sig_a: ClipSignature, sig_b: ClipSignature, *, mode: str = "scene") -> float:
    """Symmetric perceptual similarity $M_{ij} \\in [0, 1]$ between two `ClipSignature` instances."""
    if sig_a is sig_b:
        return 1.0
    s_tex = _texture_similarity(sig_a, sig_b)
    if mode == "cast":
        # Cast trajectory invariance across legitimate location changes: weight inner subject chrominance
        # and sharpness/crackle texture, decoupling ambient cross-scene room periphery shifts.
        hist_sim = _hist_similarity(sig_a.center_chroma_hist, sig_b.center_chroma_hist)
        da = float(sig_a.center_lab_mean[1] - sig_b.center_lab_mean[1])
        db = float(sig_a.center_lab_mean[2] - sig_b.center_lab_mean[2])
        dL = float(sig_a.center_lab_mean[0] - sig_b.center_lab_mean[0])
        chroma_dist = math.sqrt(da * da + db * db + 0.20 * dL * dL)
        fg_cast = 0.65 * hist_sim + 0.35 * math.exp(-chroma_dist / 22.0)
        return float(np.clip(0.82 * fg_cast + 0.18 * s_tex, 0.0, 1.0))

    s_lab = _grid_lab_similarity(sig_a, sig_b)
    s_dct = _dct_similarity(sig_a, sig_b)
    s_bg = background_similarity(sig_a, sig_b)
    s_fg = foreground_similarity(sig_a, sig_b)
    score = 0.30 * s_lab + 0.20 * s_dct + 0.20 * s_bg + 0.15 * s_fg + 0.15 * s_tex
    return float(np.clip(score, 0.0, 1.0))


def _precompute_adjacent_seams(signatures: list[ClipSignature]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized `(fg_seam, bg_seam, adj_seam)` arrays of length `max(0, N - 1)` across adjacent clip boundaries."""
    n = len(signatures)
    if n <= 1:
        empty = np.ones((0,), dtype=np.float64)
        return empty, empty, empty

    prev_s = signatures[:-1]
    curr_s = signatures[1:]

    c_fg_h = np.stack([s.closing_center_hist for s in prev_s], axis=0).astype(np.float64)
    o_fg_h = np.stack([s.opening_center_hist for s in curr_s], axis=0).astype(np.float64)
    bc_fg = np.clip((np.sqrt(np.maximum(c_fg_h * o_fg_h, 0.0))).sum(axis=1), 0.0, 1.0)
    den_fg = np.maximum(np.linalg.norm(c_fg_h, axis=1) * np.linalg.norm(o_fg_h, axis=1), 1e-12)
    cos_fg = np.clip((c_fg_h * o_fg_h).sum(axis=1) / den_fg, 0.0, 1.0)
    c_fg_l = np.stack([s.closing_center_lab for s in prev_s], axis=0).astype(np.float64)
    o_fg_l = np.stack([s.opening_center_lab for s in curr_s], axis=0).astype(np.float64)
    fg_seam = np.clip(0.62 * (0.65 * bc_fg + 0.35 * cos_fg) + 0.38 * np.exp(-np.linalg.norm(c_fg_l - o_fg_l, axis=1) / 24.0), 0.0, 1.0)

    c_bg_h = np.stack([s.closing_periphery_hist for s in prev_s], axis=0).astype(np.float64)
    o_bg_h = np.stack([s.opening_periphery_hist for s in curr_s], axis=0).astype(np.float64)
    bc_bg = np.clip((np.sqrt(np.maximum(c_bg_h * o_bg_h, 0.0))).sum(axis=1), 0.0, 1.0)
    den_bg = np.maximum(np.linalg.norm(c_bg_h, axis=1) * np.linalg.norm(o_bg_h, axis=1), 1e-12)
    cos_bg = np.clip((c_bg_h * o_bg_h).sum(axis=1) / den_bg, 0.0, 1.0)
    c_bg_l = np.stack([s.closing_periphery_lab for s in prev_s], axis=0).astype(np.float64)
    o_bg_l = np.stack([s.opening_periphery_lab for s in curr_s], axis=0).astype(np.float64)
    bg_seam = np.clip(0.62 * (0.65 * bc_bg + 0.35 * cos_bg) + 0.38 * np.exp(-np.linalg.norm(c_bg_l - o_bg_l, axis=1) / 24.0), 0.0, 1.0)

    c_g = np.stack([s.closing_grid_lab for s in prev_s], axis=0).astype(np.float64)
    o_g = np.stack([s.opening_grid_lab for s in curr_s], axis=0).astype(np.float64)
    p_std = np.stack([s.grid_lab_std for s in prev_s], axis=0).astype(np.float64)
    n_std = np.stack([s.grid_lab_std for s in curr_s], axis=0).astype(np.float64)
    de_g = np.linalg.norm(c_g - o_g, axis=-1).mean(axis=(1, 2))
    ds_g = np.linalg.norm(p_std - n_std, axis=-1).mean(axis=(1, 2))
    dvig = np.array([
        abs(a.vignette_ratio - b.vignette_ratio) + abs(a.symmetric_vignette - b.symmetric_vignette)
        for a, b in zip(prev_s, curr_s)
    ], dtype=np.float64)
    s_lab = np.exp(-de_g / 22.0 - ds_g / 18.0 - 1.35 * dvig)

    p_dct = np.stack([s.dct_ac for s in prev_s], axis=0).astype(np.float64)
    n_dct = np.stack([s.dct_ac for s in curr_s], axis=0).astype(np.float64)
    p_de = np.array([s.dct_ac_energy for s in prev_s], dtype=np.float64)
    n_de = np.array([s.dct_ac_energy for s in curr_s], dtype=np.float64)
    alpha = np.minimum(1.0, np.minimum(p_de, n_de) / 1.5)
    cos_dct = 0.5 * (1.0 + np.clip((p_dct * n_dct).sum(axis=1), -1.0, 1.0))
    s_dct = alpha * cos_dct + (1.0 - alpha) * np.exp(-np.abs(p_de - n_de) / 5.0)

    p_sh = np.array([s.coherent_sharpness for s in prev_s], dtype=np.float64)
    n_sh = np.array([s.coherent_sharpness for s in curr_s], dtype=np.float64)
    p_nq = np.array([s.nyquist_energy for s in prev_s], dtype=np.float64)
    n_nq = np.array([s.nyquist_energy for s in curr_s], dtype=np.float64)
    d_sh = np.abs(np.log((p_sh + 1e-4) / (n_sh + 1e-4)))
    d_nq = np.abs(p_nq - n_nq) / 0.018 + 0.30 * np.abs(np.log((p_nq + 0.0025) / (n_nq + 0.0025)))
    s_tex = np.exp(-0.42 * d_sh - 0.42 * d_nq)

    adj_seam = np.clip(0.30 * s_lab + 0.20 * s_dct + 0.20 * bg_seam + 0.15 * fg_seam + 0.15 * s_tex, 0.0, 1.0)
    return fg_seam, bg_seam, adj_seam


def _quality_health(sig: ClipSignature, root: ClipSignature) -> float:
    """Degradation health score $Q_{\\text{qual}} \\in (0, 1]$ penalizing blur collapse, contrast washout,
    Nyquist crackle inflation, and radial corner vignette growth relative to `root`.
    """
    if sig is root:
        return 1.0

    # 1. Blur / sharpness collapse penalty
    p_blur = 0.0
    if root.coherent_sharpness > 1e-4:
        ratio_sharp = (sig.coherent_sharpness + 1e-4) / (root.coherent_sharpness + 1e-4)
        if ratio_sharp < 1.0:
            p_blur = math.log(1.0 / max(ratio_sharp, 1e-3))

    # 2. Midtone contrast washout penalty
    p_wash = 0.0
    root_std_L = float(root.grid_lab_std[..., 0].mean())
    sig_std_L = float(sig.grid_lab_std[..., 0].mean())
    if root_std_L > 1.0:
        ratio_std = (sig_std_L + 0.5) / (root_std_L + 0.5)
        if ratio_std < 1.0:
            p_wash = 0.55 * math.log(1.0 / max(ratio_std, 1e-3))

    # 3. High-frequency Nyquist crackle / grain inflation penalty
    excess_nyq = max(0.0, sig.nyquist_energy - root.nyquist_energy)
    ratio_nyq = (sig.nyquist_energy + 0.0025) / (root.nyquist_energy + 0.0025)
    p_crackle = (excess_nyq / 0.015) + 0.40 * max(0.0, math.log(max(1.0, ratio_nyq / 1.18)))

    # 4. Radial corner vignette growth penalty
    rel_vig_drop = max(0.0, 1.0 - (sig.vignette_ratio + 0.05) / (root.vignette_ratio + 0.05))
    sym_vig_gain = max(0.0, sig.symmetric_vignette - root.symmetric_vignette)
    p_vig = 2.0 * rel_vig_drop + 2.4 * sym_vig_gain

    penalty = 0.85 * p_blur + p_wash + 0.90 * p_crackle + p_vig
    return float(np.clip(math.exp(-penalty), 1e-4, 1.0))


def _pairwise_matrix_vectorized(sigs: list[ClipSignature], *, mode: str = "scene") -> np.ndarray:
    """Fast vectorized $K \\times K$ symmetric similarity matrix $M_{ij} \\in [0, 1]$."""
    k = len(sigs)
    if k == 0:
        return np.zeros((0, 0), dtype=np.float64)
    if k == 1:
        return np.ones((1, 1), dtype=np.float64)

    sharp = np.array([s.coherent_sharpness for s in sigs], dtype=np.float64)
    nyq = np.array([s.nyquist_energy for s in sigs], dtype=np.float64)
    log_sharp = np.log(sharp + 1e-4)
    log_nyq = np.log(nyq + 0.0025)
    d_sharp = np.abs(log_sharp[:, None] - log_sharp[None, :])
    d_nyq = np.abs(nyq[:, None] - nyq[None, :]) / 0.018 + 0.30 * np.abs(log_nyq[:, None] - log_nyq[None, :])
    s_tex = np.exp(-0.42 * d_sharp - 0.42 * d_nyq)

    fg_hists = np.stack([s.center_chroma_hist for s in sigs], axis=0).astype(np.float64)
    sqrt_fg = np.sqrt(np.maximum(fg_hists, 0.0))
    bc_fg = np.clip(sqrt_fg @ sqrt_fg.T, 0.0, 1.0)
    fg_norms = np.maximum(np.linalg.norm(fg_hists, axis=1, keepdims=True), 1e-12)
    fg_unit = fg_hists / fg_norms
    cos_fg = np.clip(fg_unit @ fg_unit.T, 0.0, 1.0)
    hist_fg = 0.65 * bc_fg + 0.35 * cos_fg

    fg_lab = np.stack([s.center_lab_mean for s in sigs], axis=0).astype(np.float64)
    fg_diff = fg_lab[:, None, :] - fg_lab[None, :, :]

    if mode == "cast":
        chroma_dist = np.sqrt(fg_diff[..., 1] ** 2 + fg_diff[..., 2] ** 2 + 0.20 * fg_diff[..., 0] ** 2)
        fg_cast = 0.65 * hist_fg + 0.35 * np.exp(-chroma_dist / 22.0)
        mat = np.clip(0.82 * fg_cast + 0.18 * s_tex, 0.0, 1.0)
        np.fill_diagonal(mat, 1.0)
        return 0.5 * (mat + mat.T)

    fg_dist = np.linalg.norm(fg_diff, axis=-1)
    s_fg = 0.62 * hist_fg + 0.38 * np.exp(-fg_dist / 24.0)

    bg_hists = np.stack([s.periphery_chroma_hist for s in sigs], axis=0).astype(np.float64)
    sqrt_bg = np.sqrt(np.maximum(bg_hists, 0.0))
    bc_bg = np.clip(sqrt_bg @ sqrt_bg.T, 0.0, 1.0)
    bg_norms = np.maximum(np.linalg.norm(bg_hists, axis=1, keepdims=True), 1e-12)
    bg_unit = bg_hists / bg_norms
    cos_bg = np.clip(bg_unit @ bg_unit.T, 0.0, 1.0)
    hist_bg = 0.65 * bc_bg + 0.35 * cos_bg
    bg_lab = np.stack([s.periphery_lab_mean for s in sigs], axis=0).astype(np.float64)
    bg_dist = np.linalg.norm(bg_lab[:, None, :] - bg_lab[None, :, :], axis=-1)
    s_bg = 0.62 * hist_bg + 0.38 * np.exp(-bg_dist / 24.0)

    g_mean = np.stack([s.grid_lab_mean for s in sigs], axis=0).astype(np.float64)  # (K, 3, 3, 3)
    g_std = np.stack([s.grid_lab_std for s in sigs], axis=0).astype(np.float64)
    de_grid = np.linalg.norm(g_mean[:, None] - g_mean[None, :], axis=-1).mean(axis=(-2, -1))
    ds_grid = np.linalg.norm(g_std[:, None] - g_std[None, :], axis=-1).mean(axis=(-2, -1))
    vig_r = np.array([s.vignette_ratio for s in sigs], dtype=np.float64)
    vig_s = np.array([s.symmetric_vignette for s in sigs], dtype=np.float64)
    dvig = np.abs(vig_r[:, None] - vig_r[None, :]) + np.abs(vig_s[:, None] - vig_s[None, :])
    s_lab = np.exp(-de_grid / 22.0 - ds_grid / 18.0 - 1.35 * dvig)

    dct_vecs = np.stack([s.dct_ac for s in sigs], axis=0).astype(np.float64)
    dct_e = np.array([s.dct_ac_energy for s in sigs], dtype=np.float64)
    cos_dct = 0.5 * (1.0 + np.clip(dct_vecs @ dct_vecs.T, -1.0, 1.0))
    alpha = np.minimum(1.0, np.minimum(dct_e[:, None], dct_e[None, :]) / 1.5)
    flat_sim = np.exp(-np.abs(dct_e[:, None] - dct_e[None, :]) / 5.0)
    s_dct = alpha * cos_dct + (1.0 - alpha) * flat_sim

    mat = np.clip(0.30 * s_lab + 0.20 * s_dct + 0.20 * s_bg + 0.15 * s_fg + 0.15 * s_tex, 0.0, 1.0)
    np.fill_diagonal(mat, 1.0)
    return 0.5 * (mat + mat.T)


def _coerce_timeline(timeline: Any) -> tuple[rules.Timeline, list[dict[str, Any]]]:
    """Parse `timeline` (a `rules.Timeline`, JSON `dict`, or JSON `str`) and retain raw box metadata dicts."""
    if isinstance(timeline, rules.Timeline):
        raw_boxes = []
        for idx, box in enumerate(timeline.boxes):
            story_slot = timeline.story[idx] if idx < len(timeline.story) else {}
            raw_boxes.append({
                "id": box.id,
                "prompt": box.prompt,
                "prompt_spec": box.prompt_spec,
                "cut": box.cut,
                "new_scene": box.new_scene,
                "schedule": story_slot.get("schedule"),
                "cast": story_slot.get("cast"),
            })
        return timeline, raw_boxes
    if isinstance(timeline, str):
        data = json.loads(timeline)
        if not isinstance(data, dict):
            raise ValueError("Timeline JSON must decode to an object.")
        return rules.parse(timeline), list(data.get("boxes") or [])
    if isinstance(timeline, Mapping):
        data = dict(timeline)
        return rules.parse(json.dumps(data)), [dict(b) if isinstance(b, Mapping) else {} for b in (data.get("boxes") or [])]
    raise TypeError(f"Unsupported timeline type: {type(timeline)!r}")


def _extract_mentions_from_prompt_spec(spec: Any, out: list[str]) -> None:
    if isinstance(spec, str):
        for match in _CAST_MENTION_RE.finditer(spec):
            token = match.group(1)
            if not _RESERVED_MEDIA_MENTION_RE.fullmatch(token):
                out.append(f"@{token.lower()}")
    elif isinstance(spec, Mapping):
        for val in spec.values():
            _extract_mentions_from_prompt_spec(val, out)
    elif isinstance(spec, Sequence) and not isinstance(spec, (bytes, bytearray)):
        for item in spec:
            _extract_mentions_from_prompt_spec(item, out)


def _chronological_order(parsed: rules.Timeline) -> tuple[list[int], list[int]]:
    """Return `(chrono_order, chrono_pos)` ordering box indices chronologically by `(start_frame, track_rank, box_index)`."""
    n = len(parsed.boxes)
    if parsed.tracks is None or n <= 1:
        ident = list(range(n))
        return ident, list(ident)
    track_rank = {
        str(t["id"]): rank
        for rank, t in enumerate(parsed.tracks)
        if isinstance(t, Mapping) and isinstance(t.get("id"), str)
    }
    placements = parsed.placements or {}

    def _sort_key(idx: int) -> tuple[int, int, int]:
        box_id = parsed.boxes[idx].id
        pl = placements.get(box_id)
        if isinstance(pl, Mapping) and isinstance(pl.get("start"), int):
            start_f = int(pl["start"])
            t_rank = track_rank.get(str(pl.get("track", "")), 0)
        else:
            start_f = round(rules.box_start(parsed, idx) * rules.FPS)
            t_rank = 0
        return (start_f, t_rank, idx)

    chrono_order = sorted(range(n), key=_sort_key)
    chrono_pos = [0] * n
    for pos_c, idx in enumerate(chrono_order):
        chrono_pos[idx] = pos_c
    return chrono_order, chrono_pos


def _parse_timeline_metadata(
    parsed: rules.Timeline,
    raw_boxes: list[dict[str, Any]],
    chrono_order: Sequence[int] | None = None,
) -> tuple[list[bool], list[str | None], dict[str, list[str]], list[tuple[str, ...]], dict[str, list[str]]]:
    """Extract `(is_new_scene, locations, location_aliases, cast_per_clip, cast_aliases)` across all clips."""
    bible_entities = {}
    if isinstance(parsed.bible, Mapping) and isinstance(parsed.bible.get("entities"), list):
        for ent in parsed.bible["entities"]:
            if isinstance(ent, Mapping) and isinstance(ent.get("id"), str):
                bible_entities[ent["id"]] = ent

    n = len(parsed.boxes)
    order = list(chrono_order) if chrono_order is not None else list(range(n))
    is_new_scene: list[bool] = [False] * n
    locations: list[str | None] = [None] * n
    location_aliases: dict[str, list[str]] = {}
    cast_per_clip: list[tuple[str, ...]] = [()] * n
    cast_aliases: dict[str, list[str]] = {}

    active_location: str | None = None

    for pos_c, idx in enumerate(order):
        box = parsed.boxes[idx]
        raw = raw_boxes[idx] if idx < len(raw_boxes) else {}
        story_entry = parsed.story[idx] if idx < len(parsed.story) else {}
        raw_join = raw.get("join")
        join_is_new_scene = (
            raw_join == "new_scene"
            or (isinstance(raw_join, Mapping) and raw_join.get("kind") == "new_scene")
        )
        new_sc = bool(pos_c == 0 or box.new_scene or join_is_new_scene)
        is_new_scene[idx] = new_sc

        # Resolve location / place cluster
        explicit_loc: str | None = None
        for key in ("location", "scene", "place"):
            val = raw.get(key)
            if isinstance(val, str) and val.strip():
                explicit_loc = val.strip()
                break

        schedule = raw.get("schedule") if isinstance(raw.get("schedule"), Mapping) else story_entry.get("schedule")
        if explicit_loc is None and isinstance(schedule, Mapping):
            place_id = schedule.get("place")
            if isinstance(place_id, str) and place_id.strip():
                ent = bible_entities.get(place_id)
                if ent is not None and isinstance(ent.get("name"), str) and ent["name"].strip():
                    explicit_loc = ent["name"].strip()
                    location_aliases.setdefault(explicit_loc, []).append(place_id)
                else:
                    explicit_loc = place_id.strip()

        if explicit_loc is not None:
            loc = explicit_loc
            active_location = explicit_loc
        elif not new_sc and active_location is not None:
            loc = active_location
        else:
            loc = None
            if new_sc:
                active_location = None
        locations[idx] = loc

        # Resolve @cast mentions + bible character/prop entities
        found_cast: list[str] = []
        for text_src in (raw.get("prompt"), box.prompt, parsed.prompt):
            if isinstance(text_src, str) and text_src:
                for match in _CAST_MENTION_RE.finditer(text_src):
                    token = match.group(1)
                    if not _RESERVED_MEDIA_MENTION_RE.fullmatch(token):
                        found_cast.append(f"@{token.lower()}")
        if box.prompt_spec is not None:
            _extract_mentions_from_prompt_spec(box.prompt_spec, found_cast)
        elif raw.get("prompt_spec") is not None:
            _extract_mentions_from_prompt_spec(raw.get("prompt_spec"), found_cast)

        entity_ids: list[str] = []
        if isinstance(schedule, Mapping) and isinstance(schedule.get("entities"), list):
            for eid in schedule["entities"]:
                if isinstance(eid, str) and eid.strip():
                    entity_ids.append(eid.strip())
        box_cast_map = raw.get("cast") if isinstance(raw.get("cast"), Mapping) else story_entry.get("cast")
        if isinstance(box_cast_map, Mapping):
            for target_eid in box_cast_map.values():
                if isinstance(target_eid, str) and target_eid.strip():
                    entity_ids.append(target_eid.strip())

        for eid in entity_ids:
            ent = bible_entities.get(eid)
            if ent is not None:
                if ent.get("kind") == "place":
                    continue
                ename = str(ent.get("name") or "").strip()
                slug = f"@{re.sub(r'[^a-z0-9_-]+', '_', ename.lower()).strip('_')}" if ename else ""
                if slug and slug in found_cast:
                    cast_aliases.setdefault(slug, []).extend([eid, ename])
                    continue
                canon = f"@{ename.lower()}" if ename and " " not in ename else eid
                found_cast.append(canon)
                if ename:
                    cast_aliases.setdefault(canon, []).extend([eid, ename])
            else:
                handle = eid if eid.startswith("@") else f"@{eid.lower()}"
                found_cast.append(handle)
                cast_aliases.setdefault(handle, []).append(eid)

        dedup_cast = tuple(dict.fromkeys(found_cast))
        cast_per_clip[idx] = dedup_cast

    return is_new_scene, locations, location_aliases, cast_per_clip, cast_aliases


def _evaluate_cluster(
    cluster_kind: str,
    cluster_id: str,
    clip_indices: list[int],
    parsed: rules.Timeline,
    signatures: list[ClipSignature],
    is_new_scene: list[bool],
    chrono_pos: Sequence[int],
    fg_seams: np.ndarray,
    bg_seams: np.ndarray,
    adj_seams: np.ndarray,
    precomputed_full_mat: np.ndarray,
    *,
    cusum_allowance: float,
    cusum_threshold: float,
) -> tuple[ClusterConsistency, list[ConsistencyAlert]]:
    """Compute pairwise matrix $M_{ij}$, root/adjacent/health curves, and Page-Hinkley / CUSUM changepoints."""
    box_ids = [parsed.boxes[i].id for i in clip_indices]
    cluster_sigs = [signatures[i] for i in clip_indices]
    mode = "cast" if cluster_kind == "cast" else "scene"
    k_len = len(clip_indices)
    if k_len == 0:
        empty = ClusterConsistency(
            cluster_kind=cluster_kind,
            cluster_id=cluster_id,
            clip_indices=[],
            box_ids=[],
            similarity_matrix=np.zeros((0, 0), dtype=np.float64),
            root_fidelity=[],
            adjacent_fidelity=[],
            quality_health=[],
            cusum_curve=[],
        )
        return empty, []
    idx_arr = np.asarray(clip_indices, dtype=np.intp)
    mat = precomputed_full_mat[np.ix_(idx_arr, idx_arr)]

    root_sig = cluster_sigs[0]
    root_fidelity = [float(mat[0, pos]) for pos in range(k_len)]
    quality_health = [_quality_health(sig, root_sig) for sig in cluster_sigs]

    adjacent_fidelity = [1.0]
    for pos in range(1, k_len):
        prev_clip = clip_indices[pos - 1]
        curr_clip = clip_indices[pos]
        prev_c = chrono_pos[prev_clip]
        curr_c = chrono_pos[curr_clip]
        if mode != "cast" and curr_c == prev_c + 1 and not is_new_scene[curr_clip]:
            adjacent_fidelity.append(float(adj_seams[prev_c]))
        else:
            adjacent_fidelity.append(float(mat[pos - 1, pos]))

    # One-sided Upper Tabular CUSUM / Page-Hinkley sequential drift detector
    cusum_curve = [0.0] * k_len
    cusum_val = 0.0
    last_zero_pos = 0
    cusum_onset_pos: int | None = None
    cusum_alarm_pos: int | None = None

    residuals = [0.0] * k_len
    for pos in range(1, k_len):
        if mode == "cast":
            d_pos = 1.0 - root_fidelity[pos]
        else:
            d_pos = max(1.0 - root_fidelity[pos], 0.85 * (1.0 - quality_health[pos]))
        residuals[pos] = d_pos
        cusum_val = cusum_val + (d_pos - cusum_allowance)
        if cusum_val <= 0.0:
            cusum_val = 0.0
            last_zero_pos = pos
        cusum_curve[pos] = float(cusum_val)
        if cusum_alarm_pos is None and cusum_val >= cusum_threshold:
            cusum_alarm_pos = pos
            cusum_onset_pos = last_zero_pos + 1

    alerts: list[ConsistencyAlert] = []
    flagged_set: set[int] = set()
    primary_kind: str | None = None
    primary_onset: int | None = None
    primary_alarm: int | None = None

    # 1. Check same-scene abrupt foreground pop-ins and non-new_scene seam disconnections
    if cluster_kind == "scene_run":
        for pos in range(1, k_len):
            prev_i = clip_indices[pos - 1]
            curr_i = clip_indices[pos]
            if is_new_scene[curr_i]:
                continue
            prev_c = chrono_pos[prev_i]
            curr_c = chrono_pos[curr_i]
            fg_seam = (
                float(fg_seams[prev_c])
                if curr_c == prev_c + 1
                else foreground_similarity(signatures[prev_i], signatures[curr_i], seam=True)
            )
            bg_seam = (
                float(bg_seams[prev_c])
                if curr_c == prev_c + 1
                else background_similarity(signatures[prev_i], signatures[curr_i], seam=True)
            )
            adj_sim = adjacent_fidelity[pos]

            if bg_seam >= 0.78 and fg_seam < 0.68 and (bg_seam - fg_seam) >= 0.18:
                affected = [
                    clip_indices[m]
                    for m in range(pos, k_len)
                    if m == pos or foreground_similarity(root_sig, cluster_sigs[m]) < 0.75
                ]
                flagged_set.update(affected)
                alerts.append(ConsistencyAlert(
                    cluster_kind=cluster_kind,
                    cluster_id=cluster_id,
                    drift_kind=DRIFT_FOREGROUND_POP_IN,
                    drift_onset_index=curr_i,
                    alarm_index=curr_i,
                    affected_indices=affected,
                    message=(
                        f"Clip {curr_i + 1} ({parsed.boxes[curr_i].id}) exhibits unannounced foreground pop-in "
                        f"(foreground={fg_seam:.2f}, background={bg_seam:.2f}) without new_scene."
                    ),
                ))
                if primary_onset is None or chrono_pos[curr_i] < chrono_pos[primary_onset]:
                    primary_onset = curr_i
                    primary_alarm = curr_i
                    primary_kind = DRIFT_FOREGROUND_POP_IN
                break

            if adj_sim < 0.74 or bg_seam < 0.70 or (residuals[pos] - residuals[pos - 1]) >= 0.24:
                affected = [
                    clip_indices[m]
                    for m in range(pos, k_len)
                    if m == pos or residuals[m] > cusum_allowance
                ]
                flagged_set.update(affected)
                alerts.append(ConsistencyAlert(
                    cluster_kind=cluster_kind,
                    cluster_id=cluster_id,
                    drift_kind=DRIFT_ABRUPT_SEAM,
                    drift_onset_index=curr_i,
                    alarm_index=curr_i,
                    affected_indices=affected,
                    message=(
                        f"Clip {curr_i + 1} ({parsed.boxes[curr_i].id}) breaks same-scene seam continuity "
                        f"(adjacent={adj_sim:.2f}, background={bg_seam:.2f}) without new_scene."
                    ),
                ))
                if primary_onset is None or chrono_pos[curr_i] < chrono_pos[primary_onset]:
                    primary_onset = curr_i
                    primary_alarm = curr_i
                    primary_kind = DRIFT_ABRUPT_SEAM
                break

    # 2. Check recurring location return mismatch across scene boundaries
    if cluster_kind == "location":
        for pos in range(1, k_len):
            prev_i = clip_indices[pos - 1]
            curr_i = clip_indices[pos]
            is_return_boundary = (chrono_pos[curr_i] > chrono_pos[prev_i] + 1) or is_new_scene[curr_i]
            if not is_return_boundary:
                continue
            bg_to_root = background_similarity(root_sig, cluster_sigs[pos])
            if root_fidelity[pos] < 0.80 or bg_to_root < 0.75:
                # Flag contiguous mismatched return span
                end_pos = pos + 1
                while end_pos < k_len and (
                    chrono_pos[clip_indices[end_pos]] == chrono_pos[clip_indices[end_pos - 1]] + 1
                    and not is_new_scene[clip_indices[end_pos]]
                ):
                    end_pos += 1
                affected = [
                    clip_indices[m]
                    for m in range(pos, end_pos)
                    if root_fidelity[m] < 0.85 or quality_health[m] < 0.82
                ] or [curr_i]
                flagged_set.update(affected)
                alerts.append(ConsistencyAlert(
                    cluster_kind=cluster_kind,
                    cluster_id=cluster_id,
                    drift_kind=DRIFT_SCENE_RETURN,
                    drift_onset_index=curr_i,
                    alarm_index=curr_i,
                    affected_indices=affected,
                    message=(
                        f"Return to location '{cluster_id}' at clip {curr_i + 1} ({parsed.boxes[curr_i].id}) "
                        f"mismatches canonical root {parsed.boxes[clip_indices[0]].id} "
                        f"(root_fidelity={root_fidelity[pos]:.2f})."
                    ),
                ))
                if primary_onset is None or chrono_pos[curr_i] < chrono_pos[primary_onset]:
                    primary_onset = curr_i
                    primary_alarm = curr_i
                    primary_kind = DRIFT_SCENE_RETURN

    # 3. Check gradual cumulative generational drift via CUSUM when not solely explained by an earlier abrupt cut/return
    if cusum_alarm_pos is not None and cusum_onset_pos is not None:
        onset_clip = clip_indices[cusum_onset_pos]
        alarm_clip = clip_indices[cusum_alarm_pos]
        already_abrupt_at_onset = any(
            chrono_pos[a.drift_onset_index] <= chrono_pos[onset_clip] for a in alerts
        )
        if not already_abrupt_at_onset:
            affected = [
                clip_indices[m]
                for m in range(cusum_onset_pos, k_len)
                if residuals[m] > cusum_allowance * 0.90
            ]
            if not affected:
                affected = [alarm_clip]
            flagged_set.update(affected)
            alerts.append(ConsistencyAlert(
                cluster_kind=cluster_kind,
                cluster_id=cluster_id,
                drift_kind=DRIFT_GRADUAL,
                drift_onset_index=onset_clip,
                alarm_index=alarm_clip,
                affected_indices=affected,
                message=(
                    f"Cluster '{cluster_id}' exhibits gradual generational drift starting at clip "
                    f"{onset_clip + 1} ({parsed.boxes[onset_clip].id}), crossing CUSUM threshold at clip "
                    f"{alarm_clip + 1} (CUSUM={cusum_curve[cusum_alarm_pos]:.2f})."
                ),
            ))
            if primary_onset is None or chrono_pos[onset_clip] < chrono_pos[primary_onset]:
                primary_onset = onset_clip
                primary_alarm = alarm_clip
                primary_kind = DRIFT_GRADUAL

    drifted = bool(alerts)
    cluster = ClusterConsistency(
        cluster_kind=cluster_kind,
        cluster_id=cluster_id,
        clip_indices=list(clip_indices),
        box_ids=box_ids,
        similarity_matrix=mat,
        root_fidelity=root_fidelity,
        adjacent_fidelity=adjacent_fidelity,
        quality_health=quality_health,
        cusum_curve=cusum_curve,
        drifted=drifted,
        drift_onset_index=primary_onset,
        cusum_alarm_index=primary_alarm,
        drift_kind=primary_kind,
        flagged_clip_indices=sorted(flagged_set, key=lambda i: chrono_pos[i]),
    )
    return cluster, alerts


def _resolve_signatures(
    parsed: rules.Timeline,
    clip_frames: Any,
    *,
    context_frames: int = 0,
) -> list[ClipSignature]:
    n = len(parsed.boxes)
    if n == 0:
        return []

    if isinstance(clip_frames, Mapping):
        raw_items = []
        for idx, box in enumerate(parsed.boxes):
            if idx in clip_frames:
                raw_items.append(clip_frames[idx])
            elif box.id in clip_frames:
                raw_items.append(clip_frames[box.id])
            elif (idx + 1) in clip_frames:
                raw_items.append(clip_frames[idx + 1])
            else:
                raise ValueError(f"Missing frames or signature for clip {idx + 1} ({box.id!r}).")
    elif isinstance(clip_frames, Sequence):
        if len(clip_frames) != n:
            raise ValueError(f"Timeline has {n} clips, but clip_frames provided {len(clip_frames)} items.")
        raw_items = list(clip_frames)
    else:
        raise TypeError(f"clip_frames must be a sequence or mapping; got {type(clip_frames)!r}")

    signatures: list[ClipSignature | None] = [None] * n
    ctx_base = max(0, int(context_frames or 0))
    pending_by_shape: dict[tuple[int, int], list[tuple[int, torch.Tensor, tuple[int, int, int], int]]] = {}

    for idx, item in enumerate(raw_items):
        if isinstance(item, ClipSignature):
            signatures[idx] = item
            continue
        fresh = rules.is_fresh(parsed, idx)
        played = rules.played_frames(parsed, idx)
        t_in = parsed.trim_in[idx] if idx < len(parsed.trim_in) else 0
        t_out = parsed.trim_out[idx] if idx < len(parsed.trim_out) else None
        eff_ctx = 0 if fresh else ctx_base

        frame_len = int(item.shape[0]) if isinstance(item, (torch.Tensor, np.ndarray)) and item.ndim == 4 else (
            len(item) if isinstance(item, Sequence) else 1
        )
        if eff_ctx > 0 and frame_len >= eff_ctx + played:
            use_ctx = eff_ctx
            use_tin = t_in
            use_tout = t_out
        elif frame_len == played:
            use_ctx = 0
            use_tin = t_in
            use_tout = t_out
        else:
            use_ctx = 0
            if played > 0 and (t_in > 0 or (t_out is not None and t_out < played)) and frame_len >= 4:
                use_tin = min(frame_len - 1, int(round(t_in * frame_len / played)))
                end_p = played if t_out is None else min(played, t_out)
                use_tout = max(use_tin + 1, int(round(end_p * frame_len / played)))
            else:
                use_tin = 0
                use_tout = None

        rgb_t, sampled_indices, total_f = _sample_three_frames_tensor(
            item,
            context_frames=use_ctx,
            trim_in=use_tin,
            trim_out=use_tout,
            validate_finite=False,
        )
        shape_key = (int(rgb_t.shape[1]), int(rgb_t.shape[2]))
        pending_by_shape.setdefault(shape_key, []).append((idx, rgb_t, sampled_indices, total_f))

    for group in pending_by_shape.values():
        batch_rgb_t = torch.stack([g[1] for g in group], dim=0)
        mn_t, mx_t = torch.aminmax(batch_rgb_t)
        mn_v, mx_v = float(mn_t.item()), float(mx_t.item())
        if not (math.isfinite(mn_v) and math.isfinite(mx_v)):
            raise ValueError("Clip frames contain non-finite NaN or Inf values.")
        if mx_v > 1.001:
            batch_rgb_t = torch.clamp(batch_rgb_t * (1.0 / 255.0), 0.0, 1.0)
        elif mn_v < 0.0 or mx_v > 1.0:
            batch_rgb_t = torch.clamp(batch_rgb_t, 0.0, 1.0)
        batch_indices = [g[2] for g in group]
        batch_totals = [g[3] for g in group]
        extracted = _extract_signatures_batch(batch_rgb_t, batch_indices, batch_totals)
        for (orig_idx, _, _, _), sig in zip(group, extracted):
            signatures[orig_idx] = sig

    return [s for s in signatures if s is not None]


def analyze_sequence_consistency(
    timeline: Any,
    clip_frames: Any,
    *,
    context_frames: int = 0,
    cusum_allowance: float = 0.075,
    cusum_threshold: float = 0.18,
) -> SequenceConsistencyReport:
    """Build multi-scene pairwise consistency matrices and detect cumulative generational drift,
    abrupt non-`new_scene` disconnections, foreground pop-ins, and recurring location return mismatches.
    """
    parsed, raw_boxes = _coerce_timeline(timeline)
    n = len(parsed.boxes)
    chrono_order, chrono_pos = _chronological_order(parsed)
    disabled_flags = [
        bool(rules.clip_disabled(parsed, i) or (i < len(raw_boxes) and raw_boxes[i].get("disabled") is True))
        for i in range(n)
    ]
    active_chrono = [idx for idx in chrono_order if not disabled_flags[idx]]
    signatures = _resolve_signatures(parsed, clip_frames, context_frames=context_frames)
    is_new_scene, locations, loc_aliases, cast_per_clip, cast_aliases = _parse_timeline_metadata(
        parsed, raw_boxes, active_chrono
    )
    active_pos = {idx: pos for pos, idx in enumerate(active_chrono)}
    ordered_sigs = [signatures[i] for i in active_chrono]
    fg_seams, bg_seams, adj_seams = _precompute_adjacent_seams(ordered_sigs)
    full_scene_mat = _pairwise_matrix_vectorized(signatures, mode="scene")
    has_any_cast = any(bool(cast_per_clip[i]) for i in active_chrono)
    full_cast_mat = _pairwise_matrix_vectorized(signatures, mode="cast") if has_any_cast else full_scene_mat

    # 1. Scene Continuity Runs (contiguous non-new_scene runs in chronological playback order, skipping disabled clips)
    run_groups: list[list[int]] = []
    for pos_c, idx in enumerate(active_chrono):
        if pos_c == 0 or is_new_scene[idx] or not run_groups:
            run_groups.append([idx])
        else:
            run_groups[-1].append(idx)

    scene_runs: list[ClusterConsistency] = []
    all_alerts: list[ConsistencyAlert] = []
    run_lookup: dict[int, tuple[ClusterConsistency, int]] = {}

    for run_num, indices in enumerate(run_groups, 1):
        loc_label = locations[indices[0]]
        run_id = f"run_{run_num}:{loc_label}" if loc_label else f"run_{run_num}"
        cluster, alerts = _evaluate_cluster(
            "scene_run",
            run_id,
            indices,
            parsed,
            signatures,
            is_new_scene,
            active_pos,
            fg_seams,
            bg_seams,
            adj_seams,
            full_scene_mat,
            cusum_allowance=cusum_allowance,
            cusum_threshold=cusum_threshold,
        )
        scene_runs.append(cluster)
        all_alerts.extend(alerts)
        for pos, clip_i in enumerate(indices):
            run_lookup[clip_i] = (cluster, pos)

    # 2. Recurring Location Clusters
    loc_index_map: dict[str, list[int]] = {}
    for idx in active_chrono:
        loc = locations[idx]
        if loc:
            loc_index_map.setdefault(loc, []).append(idx)

    location_clusters = _NormalizedKeyDict()
    loc_lookup: dict[int, tuple[ClusterConsistency, int]] = {}
    for loc_name, indices in loc_index_map.items():
        cluster, alerts = _evaluate_cluster(
            "location",
            loc_name,
            indices,
            parsed,
            signatures,
            is_new_scene,
            active_pos,
            fg_seams,
            bg_seams,
            adj_seams,
            full_scene_mat,
            cusum_allowance=cusum_allowance,
            cusum_threshold=cusum_threshold,
        )
        location_clusters[loc_name] = cluster
        for alias in loc_aliases.get(loc_name, ()):
            location_clusters.register_alias(alias, loc_name)
        all_alerts.extend(alerts)
        for pos, clip_i in enumerate(indices):
            loc_lookup[clip_i] = (cluster, pos)

    # 3. Cast Appearance Trajectories (@char across all active clips mentioning that entity)
    cast_index_map: dict[str, list[int]] = {}
    for idx in active_chrono:
        for handle in cast_per_clip[idx]:
            cast_index_map.setdefault(handle, []).append(idx)

    cast_clusters = _NormalizedKeyDict()
    for handle, indices in cast_index_map.items():
        cluster, alerts = _evaluate_cluster(
            "cast",
            handle,
            indices,
            parsed,
            signatures,
            is_new_scene,
            active_pos,
            fg_seams,
            bg_seams,
            adj_seams,
            full_cast_mat,
            cusum_allowance=max(cusum_allowance, 0.095),
            cusum_threshold=max(cusum_threshold, 0.22),
        )
        cast_clusters[handle] = cluster
        for alias in cast_aliases.get(handle, ()):
            cast_clusters.register_alias(alias, handle)
        all_alerts.extend(alerts)

    # Aggregate per-clip status
    clip_drift_kinds: list[list[str]] = [[] for _ in range(n)]
    for alert in all_alerts:
        for affected_idx in alert.affected_indices:
            if alert.drift_kind not in clip_drift_kinds[affected_idx]:
                clip_drift_kinds[affected_idx].append(alert.drift_kind)

    clips: list[ClipConsistencyStatus] = []
    for idx in range(n):
        if disabled_flags[idx] or idx not in run_lookup:
            clips.append(ClipConsistencyStatus(
                index=idx,
                box_id=parsed.boxes[idx].id,
                location=locations[idx],
                cast=(),
                is_cut=bool(parsed.boxes[idx].cut),
                is_new_scene=is_new_scene[idx],
                root_fidelity=1.0,
                location_root_fidelity=1.0,
                adjacent_fidelity=1.0,
                quality_health=1.0,
                foreground_seam_similarity=1.0,
                background_seam_similarity=1.0,
                drifted=False,
                drift_kind=None,
                drift_kinds=(),
            ))
            continue
        run_cluster, run_pos = run_lookup[idx]
        loc_pair = loc_lookup.get(idx)
        loc_root_fid = (
            loc_pair[0].root_fidelity[loc_pair[1]]
            if loc_pair is not None
            else run_cluster.root_fidelity[run_pos]
        )
        loc_qual = (
            min(run_cluster.quality_health[run_pos], loc_pair[0].quality_health[loc_pair[1]])
            if loc_pair is not None
            else run_cluster.quality_health[run_pos]
        )
        p_c = active_pos[idx]
        if p_c > 0 and not is_new_scene[idx]:
            fg_seam = float(fg_seams[p_c - 1])
            bg_seam = float(bg_seams[p_c - 1])
        else:
            fg_seam = 1.0
            bg_seam = 1.0

        kinds = tuple(clip_drift_kinds[idx])
        clips.append(ClipConsistencyStatus(
            index=idx,
            box_id=parsed.boxes[idx].id,
            location=locations[idx],
            cast=cast_per_clip[idx],
            is_cut=bool(parsed.boxes[idx].cut),
            is_new_scene=is_new_scene[idx],
            root_fidelity=run_cluster.root_fidelity[run_pos],
            location_root_fidelity=loc_root_fid,
            adjacent_fidelity=run_cluster.adjacent_fidelity[run_pos],
            quality_health=loc_qual,
            foreground_seam_similarity=fg_seam,
            background_seam_similarity=bg_seam,
            drifted=bool(kinds),
            drift_kind=kinds[0] if kinds else None,
            drift_kinds=kinds,
        ))

    all_alerts.sort(key=lambda a: (chrono_pos[a.drift_onset_index], chrono_pos[a.alarm_index]))
    flagged_indices = [idx for idx in chrono_order if clips[idx].drifted]
    earliest_onset = min(
        (a.drift_onset_index for a in all_alerts),
        key=lambda i: chrono_pos[i],
        default=None,
    )

    return SequenceConsistencyReport(
        signatures=signatures,
        scene_runs=scene_runs,
        location_clusters=location_clusters,
        cast_clusters=cast_clusters,
        clips=clips,
        alerts=all_alerts,
        drifted=bool(all_alerts),
        drift_onset_index=earliest_onset,
        flagged_indices=flagged_indices,
        _scene_matrix=full_scene_mat,
    )


def _lookup_entry(
    entries: Mapping[int | str, Mapping[str, Any]] | None,
    parsed: rules.Timeline,
    source_index: int,
    *,
    context_frames: int = 0,
) -> dict[str, Any]:
    """Build or resolve a segment manifest entry dict for `visual_memory.window_frame` phase alignment."""
    box = parsed.boxes[source_index]
    if isinstance(entries, Mapping):
        found = entries.get(source_index + 1)
        if found is None:
            found = entries.get(box.id)
        if isinstance(found, Mapping) and "frames" in found:
            return {
                "frames": int(found["frames"]),
                "context_frames": int(found.get("context_frames", 0) or 0),
            }
    eff_ctx = 0 if rules.is_fresh(parsed, source_index) else max(0, int(context_frames or 0))
    played = rules.played_frames(parsed, source_index)
    dropped = rules.dropped_frames(parsed, source_index)
    return {
        "frames": int(eff_ctx + played + dropped),
        "context_frames": int(eff_ctx),
    }


def phase_aligned_moments(
    timeline: rules.Timeline,
    source_index: int,
    *,
    context_frames: int = 0,
    entries: Mapping[int | str, Mapping[str, Any]] | None = None,
) -> list[tuple[int, int]]:
    """Return all valid `(clip_local_frame, generated_window_frame)` pairs on `source_index` that:
    1. Align exactly to H3's 17-frame `visual_memory.window_frame(entry, moment)` phase grid,
    2. Start strictly on/after `context_frames` (`generated_frame >= ceil(context_frames / 17) * 17`),
    3. Lie strictly within `[trim_in, trim_out - 5]` and `[0, played_frames - 1]`.
    """
    if rules.is_freeze(timeline, source_index) or rules.clip_disabled(timeline, source_index):
        return []
    entry = _lookup_entry(entries, timeline, source_index, context_frames=context_frames)
    ctx = int(entry.get("context_frames", 0) or 0)
    played = rules.played_frames(timeline, source_index)
    freeze = timeline.freeze[source_index] if source_index < len(timeline.freeze) else None
    base_frames = freeze["frames"] if isinstance(freeze, Mapping) and isinstance(freeze.get("frames"), int) else played

    trim_in = int(timeline.trim_in[source_index] or 0) if source_index < len(timeline.trim_in) else 0
    raw_trim_out = timeline.trim_out[source_index] if source_index < len(timeline.trim_out) else None
    trim_end = base_frames if raw_trim_out is None else min(base_frames, int(raw_trim_out))
    effective_end = min(played, trim_end)

    lo_local = max(0, trim_in)
    hi_local = effective_end - 5
    if hi_local < lo_local or played <= 0:
        return []

    first_gen = max(-(-ctx // GRID_STEP) * GRID_STEP, -(-(ctx + lo_local) // GRID_STEP) * GRID_STEP)
    upper_gen = min(
        max(0, (int(entry["frames"]) - 5) // GRID_STEP * GRID_STEP),
        ((ctx + hi_local) // GRID_STEP) * GRID_STEP,
    )
    if upper_gen < first_gen:
        return []

    valid: list[tuple[int, int]] = []
    for gen_frame in range(first_gen, upper_gen + 1, GRID_STEP):
        local_frame = int(gen_frame - ctx)
        if not (lo_local <= local_frame <= hi_local and 0 <= local_frame < played):
            continue
        if visual_memory.window_frame(entry, local_frame) == gen_frame:
            valid.append((local_frame, int(gen_frame)))
    return valid


def _precompute_selected_replays(timeline: rules.Timeline) -> list[bool]:
    """Evaluate `rules.replays_previous` for every box if upgraded to `memory='selected'`,
    without mutating `Box` instances or invalidating `timeline._cache`.
    """
    n = len(timeline.boxes)
    has_dialogue_cues = bool(timeline.dialogue and timeline.dialogue.get("cues"))
    shared_has_d = "<d>" in (timeline.prompt or "").lower()
    if not has_dialogue_cues and not shared_has_d and not any(
        "<d>" in (box.prompt or "").lower() for box in timeline.boxes
    ):
        speaks = [False] * n
    else:
        from . import dialogue

        speaks = [bool(dialogue.speaks(timeline, i)) for i in range(n)]
    replays: list[bool] = []
    for idx, box in enumerate(timeline.boxes):
        prev = rules.previous_index(timeline, idx, False)
        replays.append(bool(
            prev is not None
            and box.cut
            and not box.new_scene
            and not (speaks[idx] or speaks[prev])
        ))
    return replays


def recommend_memory_anchors(
    timeline: Any,
    consistency: SequenceConsistencyReport | Any,
    *,
    context_frames: int = 0,
    entries: Mapping[int | str, Mapping[str, Any]] | None = None,
) -> list[ClipAnchorRecommendation]:
    """Recommend Pareto-optimal `selected` visual memory anchors for each clip in `timeline`.

    Respects `MAX_WINDOWS = 3`, reserves 1 slot automatically when `rules.replays_previous` holds on
    the upgraded clip, deducts active video RefMod slots, and snaps every recommended `frame` strictly
    onto H3's 17-frame `visual_memory.window_frame(entry, moment)` phase grid inside `[trim_in, trim_out - 5]`.
    """
    parsed, raw_boxes = _coerce_timeline(timeline)
    if isinstance(consistency, SequenceConsistencyReport):
        report = consistency
    else:
        report = analyze_sequence_consistency(timeline, consistency, context_frames=context_frames)

    n = len(parsed.boxes)
    if n == 0:
        return []

    disabled_flags = [
        bool(rules.clip_disabled(parsed, i) or (i < len(raw_boxes) and raw_boxes[i].get("disabled") is True))
        for i in range(n)
    ]
    valid_grid_by_clip = [
        [] if disabled_flags[idx] else phase_aligned_moments(parsed, idx, context_frames=context_frames, entries=entries)
        for idx in range(n)
    ]
    has_valid_grid = np.array([bool(g) for g in valid_grid_by_clip], dtype=bool)
    replays_by_clip = _precompute_selected_replays(parsed)
    has_any_video_refmods = any(ref.get("kind") == "video" for ref in parsed.refmods)
    full_sim_matrix = (
        report._scene_matrix
        if report._scene_matrix is not None
        else _pairwise_matrix_vectorized(report.signatures, mode="scene")
    )

    # Identify canonical root index for each clip's location / scene run
    canonical_roots: set[int] = {run.clip_indices[0] for run in report.scene_runs if run.clip_indices}
    for loc_cluster in report.location_clusters.values():
        if loc_cluster.clip_indices:
            canonical_roots.add(loc_cluster.clip_indices[0])
    is_root_arr = np.array([i in canonical_roots for i in range(n)], dtype=bool)

    # Preferred default moment index & frame per candidate clip when visited for the first time
    pref_local_f = np.zeros((n,), dtype=np.int64)
    pref_gen_f = np.zeros((n,), dtype=np.int64)
    for i, g in enumerate(valid_grid_by_clip):
        if g:
            p_idx = 0 if is_root_arr[i] else (len(g) // 2)
            pref_local_f[i], pref_gen_f[i] = g[p_idx]

    # Vectorize invariant candidate quality & cast membership matrices
    cand_base_quality = np.array(
        [
            (0.08 if st.drifted else 1.0)
            * (float(st.location_root_fidelity) ** 2.0)
            * (float(st.quality_health) ** 2.0)
            * (0.92 + 0.08 * math.tanh(sig.sharpness_to_crackle_ratio / 8.0))
            for st, sig in zip(report.clips, report.signatures)
        ],
        dtype=np.float64,
    )

    all_handles = list(report.cast_clusters.keys())
    h_count = len(all_handles)
    handle_to_col = {h: col for col, h in enumerate(all_handles)}
    cast_bin = np.zeros((n, h_count), dtype=np.float64)
    cast_fid = np.zeros((n, h_count), dtype=np.float64)
    for col, handle in enumerate(all_handles):
        c_cl = report.cast_clusters[handle]
        for pos, clip_i in enumerate(c_cl.clip_indices):
            cast_bin[clip_i, col] = 1.0
            cast_fid[clip_i, col] = float(c_cl.root_fidelity[pos])

    is_tracks = parsed.tracks is not None
    placements = parsed.placements or {}
    box_starts_f = (
        np.array(
            [
                int(placements[parsed.boxes[i].id]["start"])
                if (
                    parsed.boxes[i].id in placements
                    and isinstance(placements[parsed.boxes[i].id].get("start"), int)
                )
                else round(rules.box_start(parsed, i) * rules.FPS)
                for i in range(n)
            ],
            dtype=np.int64,
        )
        if is_tracks else None
    )
    min_valid_abs_f = (
        np.array(
            [
                int(box_starts_f[i]) + int(valid_grid_by_clip[i][0][0])
                if valid_grid_by_clip[i]
                else np.iinfo(np.int64).max
                for i in range(n)
            ],
            dtype=np.int64,
        )
        if is_tracks and box_starts_f is not None else None
    )

    first_clean_loc_cast: dict[tuple[str, int], int] = {}
    for c_idx, st in enumerate(report.clips):
        if st.location is not None and not st.drifted and bool(has_valid_grid[c_idx]):
            c_cutoff = int(min_valid_abs_f[c_idx]) if (is_tracks and min_valid_abs_f is not None) else c_idx
            for handle in st.cast:
                col = handle_to_col.get(handle)
                if col is not None:
                    key = (st.location, col)
                    prev_cut = first_clean_loc_cast.get(key)
                    if prev_cut is None or c_cutoff < prev_cut:
                        first_clean_loc_cast[key] = c_cutoff

    run_id_arr = np.zeros((n,), dtype=np.int32)
    for r_idx, run in enumerate(report.scene_runs):
        for c_idx in run.clip_indices:
            run_id_arr[c_idx] = r_idx

    loc_names = [st.location for st in report.clips]
    loc_vocab: dict[str, int] = {}
    loc_id_arr = np.full((n,), -1, dtype=np.int32)
    for i, lname in enumerate(loc_names):
        if lname is not None:
            loc_id_arr[i] = loc_vocab.setdefault(lname, len(loc_vocab))
    cand_cast_sets = [set(st.cast) for st in report.clips]
    inf_cutoff = int(np.iinfo(np.int64).max) if is_tracks else n

    recommendations: list[ClipAnchorRecommendation] = []

    for idx in range(n):
        status = report.clips[idx]
        if disabled_flags[idx]:
            recommendations.append(ClipAnchorRecommendation(
                box_id=parsed.boxes[idx].id,
                box_index=idx,
                drifted=False,
                drift_kinds=(),
                replays_previous=False,
                reserved_replay_slots=0,
                explicit_slot_budget=0,
                anchors=[],
            ))
            continue
        replays = replays_by_clip[idx]
        prev_for_cut = rules.previous_index(parsed, idx, False)
        box_obj = parsed.boxes[idx]
        # Both silent same-scene cuts (`replays_previous == True`, whole-tail replay) and speaking
        # same-scene cuts (`timeline.memory_sources` auto-appends `the moment before this cut`)
        # occupy 1 of H3's MAX_WINDOWS=3 memory slots automatically.
        reserved = 1 if (replays or (prev_for_cut is not None and box_obj.cut and not box_obj.new_scene)) else 0
        video_refmods = (
            sum(1 for ref in rules.box_slots(parsed, idx).refmods if ref.get("kind") == "video")
            if has_any_video_refmods else 0
        )
        budget = max(0, MAX_WINDOWS - video_refmods - reserved)

        if not is_tracks:
            cand_mask = has_valid_grid[:idx].copy()
            cand_len = idx
        else:
            assert box_starts_f is not None and min_valid_abs_f is not None
            cand_mask = has_valid_grid & (min_valid_abs_f < box_starts_f[idx])
            cand_mask[idx] = False
            cand_len = n

        if budget == 0 or not bool(cand_mask.any()):
            recommendations.append(ClipAnchorRecommendation(
                box_id=parsed.boxes[idx].id,
                box_index=idx,
                drifted=status.drifted,
                drift_kinds=status.drift_kinds,
                replays_previous=replays,
                reserved_replay_slots=reserved,
                explicit_slot_budget=budget,
                anchors=[],
            ))
            continue

        target_loc = loc_names[idx]
        target_cast_vec = cast_bin[idx] if h_count else None
        target_cast_count = float(target_cast_vec.sum()) if h_count else 0.0
        prev_idx = rules.previous_index(parsed, idx, False)

        # Static base weight vector over candidate slice [0..cand_len)
        base_vec = np.where(cand_mask, cand_base_quality[:cand_len], 0.0)
        if replays and prev_idx is not None and prev_idx < cand_len and int(cand_mask.sum()) > 1:
            base_vec[prev_idx] *= 0.30

        if target_loc is None:
            loc_base = np.where(run_id_arr[:cand_len] == run_id_arr[idx], 1.0, 0.25)
            same_loc_mask = None
        else:
            same_loc_mask = loc_id_arr[:cand_len] == loc_id_arr[idx]
            loc_base = np.where(same_loc_mask, 1.0, 0.015)

        if target_cast_count > 0.0:
            c_bin_slice = cast_bin[:cand_len]
            c_fid_slice = cast_fid[:cand_len]
            shared_cnt = c_bin_slice @ target_cast_vec
            shared_fid_sum = c_fid_slice @ target_cast_vec
            mean_cast_fid = np.where(shared_cnt > 0.0, shared_fid_sum / np.maximum(shared_cnt, 1.0), 0.85)
            overlap_term = 0.35 + 0.45 * (shared_cnt / target_cast_count)

        chosen: list[AnchorMoment] = []
        uncovered_vec = target_cast_vec.copy() if h_count else None
        used_pairs: set[tuple[int, int]] = set()
        used_boxes: set[int] = set()
        min_p_div_vec = np.ones((cand_len,), dtype=np.float64)

        for _slot in range(budget):
            if target_loc is not None and same_loc_mask is not None and target_cast_count > 0.0 and uncovered_vec is not None:
                # Check if any uncovered handle never appeared cleanly in target_loc before idx
                target_cutoff = int(box_starts_f[idx]) if (is_tracks and box_starts_f is not None) else idx
                rare_uncovered = np.array(
                    [
                        uncovered_vec[col] > 0.0 and first_clean_loc_cast.get((target_loc, col), inf_cutoff) >= target_cutoff
                        for col in range(h_count)
                    ],
                    dtype=np.float64,
                )
                if float(rare_uncovered.sum()) > 0.0:
                    has_rare = (c_bin_slice @ rare_uncovered) > 0.0
                    loc_vec = np.where(same_loc_mask, 1.0, np.where(has_rare, 0.40, 0.015))
                else:
                    loc_vec = loc_base
            else:
                loc_vec = loc_base

            if target_cast_count > 0.0 and uncovered_vec is not None:
                new_cnt = c_bin_slice @ uncovered_vec
                cast_vec = mean_cast_fid * (overlap_term + 0.55 * (new_cnt / target_cast_count))
            else:
                cast_vec = 1.0

            root_bonus_vec = np.where(is_root_arr[:cand_len], 1.12, 1.0) if not used_boxes else 1.0
            prefix_vec = base_vec * loc_vec * root_bonus_vec * cast_vec
            div_factor = np.maximum(0.35, min_p_div_vec) if chosen else 1.0

            # Fast O(1) argmax across all unvisited candidate clips
            unvisited_scores = prefix_vec * div_factor * 1.02
            for ub in used_boxes:
                if ub < cand_len:
                    unvisited_scores[ub] = -1.0

            best_anchor: AnchorMoment | None = None
            if not is_tracks:
                best_c = int(np.argmax(unvisited_scores))
                best_u_score = float(unvisited_scores[best_c])
                if best_u_score > 0.0:
                    c_st = report.clips[best_c]
                    c_cast = cand_cast_sets[best_c]
                    t_cast = cand_cast_sets[idx]
                    if best_c in canonical_roots and c_st.location:
                        lbl = f"canonical {c_st.location} establishing anchor"
                    elif t_cast and (c_cast & t_cast):
                        lbl = "showing " + ", ".join(sorted(c_cast & t_cast))
                    else:
                        lbl = "visual continuity"
                    c_div = float(div_factor[best_c]) if isinstance(div_factor, np.ndarray) else 1.0
                    c_cscore = float(cast_vec[best_c]) if isinstance(cast_vec, np.ndarray) else 1.0
                    best_anchor = AnchorMoment(
                        box_id=parsed.boxes[best_c].id,
                        box_index=best_c,
                        frame=int(pref_local_f[best_c]),
                        generated_frame=int(pref_gen_f[best_c]),
                        score=best_u_score,
                        root_fidelity=float(c_st.location_root_fidelity),
                        quality_health=float(c_st.quality_health),
                        cast_overlap=c_cscore,
                        diversity=c_div,
                        label=lbl,
                    )

            # Check already-visited boxes (at most 2) or tracks-mode frame constraints
            inspect_boxes = list(range(cand_len)) if is_tracks else [ub for ub in used_boxes if ub < cand_len]
            target_start_f = int(box_starts_f[idx]) if is_tracks else None
            for c in inspect_boxes:
                if not cand_mask[c]:
                    continue
                c_pref = float(prefix_vec[c])
                if best_anchor is not None and c_pref * 1.03 <= best_anchor.score:
                    continue
                moments = valid_grid_by_clip[c]
                c_src_start_f = int(box_starts_f[c]) if is_tracks else 0
                c_p_div = float(min_p_div_vec[c]) if chosen else 1.0
                for pos_m, (local_f, gen_f) in enumerate(moments):
                    if (c, local_f) in used_pairs:
                        continue
                    if target_start_f is not None and (c_src_start_f + local_f) >= target_start_f:
                        continue
                    if not chosen:
                        div_val = 1.0
                    elif c not in used_boxes:
                        div_val = max(0.35, c_p_div)
                    else:
                        min_gap = min(abs(local_f - prev_a.frame) for prev_a in chosen if prev_a.box_index == c)
                        div_val = 0.42 * (1.0 - math.exp(-min_gap / 34.0)) * max(0.35, c_p_div)
                    if c in canonical_roots and c not in used_boxes:
                        m_pref = 1.02 if pos_m == 0 else 1.0
                    else:
                        m_pref = 1.02 if pos_m == (len(moments) // 2) else 1.0
                    tot_s = c_pref * div_val * m_pref
                    if best_anchor is None or tot_s > best_anchor.score:
                        c_st = report.clips[c]
                        c_cast = cand_cast_sets[c]
                        t_cast = cand_cast_sets[idx]
                        if c in canonical_roots and c_st.location:
                            lbl = f"canonical {c_st.location} establishing anchor"
                        elif t_cast and (c_cast & t_cast):
                            lbl = "showing " + ", ".join(sorted(c_cast & t_cast))
                        else:
                            lbl = "visual continuity"
                        c_cscore = float(cast_vec[c]) if isinstance(cast_vec, np.ndarray) else 1.0
                        best_anchor = AnchorMoment(
                            box_id=parsed.boxes[c].id,
                            box_index=c,
                            frame=int(local_f),
                            generated_frame=int(gen_f),
                            score=float(tot_s),
                            root_fidelity=float(c_st.location_root_fidelity),
                            quality_health=float(c_st.quality_health),
                            cast_overlap=c_cscore,
                            diversity=float(div_val),
                            label=lbl,
                        )

            if best_anchor is None:
                break
            if chosen and best_anchor.score < 0.04:
                break

            chosen.append(best_anchor)
            used_pairs.add((best_anchor.box_index, best_anchor.frame))
            used_boxes.add(best_anchor.box_index)
            min_p_div_vec = np.minimum(
                min_p_div_vec,
                1.0 - 0.35 * full_sim_matrix[:cand_len, best_anchor.box_index],
            )
            if uncovered_vec is not None and h_count:
                uncovered_vec = np.where(cast_bin[best_anchor.box_index] > 0.0, 0.0, uncovered_vec)

        recommendations.append(ClipAnchorRecommendation(
            box_id=parsed.boxes[idx].id,
            box_index=idx,
            drifted=status.drifted,
            drift_kinds=status.drift_kinds,
            replays_previous=replays,
            reserved_replay_slots=reserved,
            explicit_slot_budget=budget,
            anchors=chosen,
        ))

    return recommendations


def apply_recommended_anchors(
    timeline_dict: Mapping[str, Any],
    recommendations: Sequence[ClipAnchorRecommendation] | Mapping[int | str, Any],
    *,
    only_drifted: bool = True,
) -> dict[str, Any]:
    """Return a deep-copied, `rules.parse`-validated timeline JSON dict upgrading target clips to
    `memory="selected"` with phase-aligned `memories: [{"box": id, "frame": phase_frame, ...}]`.
    """
    if not isinstance(timeline_dict, Mapping) or not isinstance(timeline_dict.get("boxes"), list):
        raise ValueError("timeline_dict must be a timeline JSON dict containing a 'boxes' list.")

    patched: dict[str, Any] = copy.deepcopy(dict(timeline_dict))
    by_index: dict[int, Any] = {}
    by_id: dict[str, Any] = {}

    if isinstance(recommendations, Mapping):
        for key, val in recommendations.items():
            if isinstance(key, int) and not isinstance(key, bool):
                by_index[key] = val
            elif isinstance(key, str):
                by_id[key] = val
    elif isinstance(recommendations, Sequence):
        for item in recommendations:
            if isinstance(item, ClipAnchorRecommendation):
                by_index[item.box_index] = item
                by_id[item.box_id] = item
            elif isinstance(item, Mapping) and "box_index" in item:
                by_index[int(item["box_index"])] = item
    else:
        raise TypeError(f"Unsupported recommendations type: {type(recommendations)!r}")

    upgraded_indices: list[int] = []
    for idx, raw_box in enumerate(patched["boxes"]):
        if not isinstance(raw_box, dict):
            continue
        box_id = str(raw_box.get("id") or f"box{idx + 1}")
        rec = by_index.get(idx, by_id.get(box_id))
        if rec is None:
            continue

        if isinstance(rec, ClipAnchorRecommendation):
            if only_drifted and not rec.drifted:
                continue
            mem_list = rec.memories[: rec.explicit_slot_budget]
        elif isinstance(rec, Mapping):
            if only_drifted and not bool(rec.get("drifted", True)):
                continue
            raw_mems = rec.get("memories") or rec.get("anchors") or []
            mem_list = [
                m.to_memory_dict() if isinstance(m, AnchorMoment)
                else {"box": str(m["box"]), "frame": int(m["frame"]), **(
                    {"label": str(m["label"])} if isinstance(m.get("label"), str) else {}
                )}
                for m in raw_mems
            ]
        elif isinstance(rec, Sequence):
            mem_list = [
                m.to_memory_dict() if isinstance(m, AnchorMoment)
                else {"box": str(m["box"]), "frame": int(m["frame"]), **(
                    {"label": str(m["label"])} if isinstance(m.get("label"), str) else {}
                )}
                for m in rec
            ]
        else:
            continue

        if not mem_list:
            continue

        raw_box["memory"] = "selected"
        raw_box["memories"] = mem_list
        upgraded_indices.append(idx)

    # Validate full timeline JSON against H3 timeline.parse invariants & MAX_WINDOWS cap
    validated = rules.parse(json.dumps(patched))
    for idx in upgraded_indices:
        active_sources = rules.memory_sources(validated, idx)
        if len(active_sources) > MAX_WINDOWS:
            raise ValueError(
                f"Clip {idx + 1} ({validated.boxes[idx].id}) resolved {len(active_sources)} memory windows "
                f"(exceeds MAX_WINDOWS={MAX_WINDOWS})."
            )
    return patched


def _round_matrix(mat: np.ndarray | None) -> list[list[float]]:
    if mat is None or mat.size == 0:
        return []
    return [[round(float(val), 4) for val in row] for row in mat.tolist()]


def _serialize_cluster(cluster: ClusterConsistency, *, idx_map: Sequence[int] | None = None) -> dict[str, Any]:
    def _map(i: int | None) -> int | None:
        if i is None:
            return None
        return int(idx_map[i]) if idx_map is not None else int(i)

    return {
        "cluster_kind": cluster.cluster_kind,
        "cluster_id": cluster.cluster_id,
        "clip_indices": [_map(i) for i in cluster.clip_indices],
        "box_ids": list(cluster.box_ids),
        "similarity_matrix": _round_matrix(cluster.similarity_matrix),
        "root_fidelity": [round(float(x), 4) for x in cluster.root_fidelity],
        "adjacent_fidelity": [round(float(x), 4) for x in cluster.adjacent_fidelity],
        "quality_health": [round(float(x), 4) for x in cluster.quality_health],
        "cusum_curve": [round(float(x), 4) for x in cluster.cusum_curve],
        "drifted": bool(cluster.drifted),
        "drift_onset_index": _map(cluster.drift_onset_index),
        "cusum_alarm_index": _map(cluster.cusum_alarm_index),
        "drift_kind": cluster.drift_kind,
        "flagged_clip_indices": [_map(i) for i in cluster.flagged_clip_indices],
    }


def _resize_frame_rgb(arr: np.ndarray, max_side: int = 256) -> np.ndarray:
    h, w = int(arr.shape[0]), int(arr.shape[1])
    if max(h, w) <= max_side:
        return arr
    scale = float(max_side) / float(max(h, w))
    nh = max(8, int(round(h * scale)))
    nw = max(8, int(round(w * scale)))
    return np.asarray(Image.fromarray(arr).resize((nw, nh), Image.BILINEAR))


def _load_clip_sample_from_disk(
    folder: str,
    entry: Mapping[str, Any] | None,
    *,
    max_side: int = 256,
) -> tuple[np.ndarray | None, str]:
    """Load `(3, H, W, 3)` uint8 RGB frames from a manifest segment's MP4 or `_last.png` thumbnail."""
    if not isinstance(entry, Mapping) or not folder:
        return None, "missing"
    base = os.path.realpath(folder)

    def _safe_path(rel_name: Any) -> str | None:
        if not isinstance(rel_name, str) or not rel_name.strip():
            return None
        cand = os.path.realpath(os.path.join(base, rel_name.strip()))
        try:
            if os.path.commonpath([base, cand]) != base:
                return None
        except ValueError:
            return None
        return cand if os.path.isfile(cand) else None

    video_info = entry.get("video")
    video_path = _safe_path(video_info.get("file") if isinstance(video_info, Mapping) else None)
    if video_path:
        try:
            import av  # type: ignore[import-not-found]
            first_rgb: np.ndarray | None = None
            mid_rgb: np.ndarray | None = None
            last_rgb: np.ndarray | None = None
            captured_mid_idx: int | None = None
            actual_n = 0

            with av.open(video_path) as container:
                stream = next((s for s in container.streams if s.type == "video"), None)
                if stream is not None:
                    hint_n = int(getattr(stream, "frames", 0) or 0)
                    hint_mid = (hint_n // 2) if hint_n > 2 else None
                    last_frame = None
                    for idx, frame in enumerate(container.decode(stream)):
                        actual_n = idx + 1
                        last_frame = frame
                        if idx == 0:
                            first_rgb = _resize_frame_rgb(
                                frame.to_ndarray(format="rgb24"),
                                max_side=max_side,
                            )
                        elif hint_mid is not None and idx == hint_mid:
                            mid_rgb = _resize_frame_rgb(
                                frame.to_ndarray(format="rgb24"),
                                max_side=max_side,
                            )
                            captured_mid_idx = idx
                    if actual_n > 0 and last_frame is not None:
                        last_idx = actual_n - 1
                        if last_idx == 0:
                            last_rgb = first_rgb
                        elif last_idx == captured_mid_idx:
                            last_rgb = mid_rgb
                        else:
                            last_rgb = _resize_frame_rgb(
                                last_frame.to_ndarray(format="rgb24"),
                                max_side=max_side,
                            )
                    last_frame = None

            if actual_n > 0 and first_rgb is not None and last_rgb is not None:
                actual_mid = actual_n // 2
                if actual_mid == 0:
                    mid_rgb = first_rgb
                elif actual_mid == actual_n - 1:
                    mid_rgb = last_rgb
                elif captured_mid_idx != actual_mid:
                    mid_rgb = None
                    with av.open(video_path) as container2:
                        stream2 = next((s for s in container2.streams if s.type == "video"), None)
                        if stream2 is not None:
                            for idx, frame in enumerate(container2.decode(stream2)):
                                if idx == actual_mid:
                                    mid_rgb = _resize_frame_rgb(
                                        frame.to_ndarray(format="rgb24"),
                                        max_side=max_side,
                                    )
                                    break
                    if mid_rgb is None:
                        mid_rgb = last_rgb
                return np.stack([first_rgb, mid_rgb, last_rgb], axis=0), "video"
        except Exception:
            pass

    stem = entry.get("stem")
    thumb_candidates = []
    if isinstance(entry.get("thumbnail"), str):
        thumb_candidates.append(entry["thumbnail"])
    if isinstance(stem, str) and stem:
        thumb_candidates.append(f"{stem}_last.png")
    for rel in thumb_candidates:
        tpath = _safe_path(rel)
        if tpath:
            try:
                with Image.open(tpath) as im:
                    rgb = _resize_frame_rgb(np.asarray(im.convert("RGB")), max_side=max_side)
                return np.stack([rgb, rgb, rgb], axis=0), "thumbnail"
            except Exception:
                continue
    return None, "missing"


def analyze_sequence_folder(
    timeline: Any,
    *,
    folder: str | None = None,
    manifest: Mapping[str, Any] | None = None,
    context_frames: int = 39,
    cusum_allowance: float = DEFAULT_CUSUM_ALLOWANCE,
    cusum_threshold: float = DEFAULT_CUSUM_THRESHOLD,
    include_recommendations: bool = True,
    apply_anchors: bool = False,
    only_drifted: bool = True,
    max_side: int = 256,
) -> dict[str, Any]:
    """Run identity consistency analysis and memory-anchor recommendations against rendered clips in `folder`."""
    parsed, raw_boxes = _coerce_timeline(timeline)
    raw_tl_dict: dict[str, Any] | None = None
    if isinstance(timeline, Mapping):
        raw_tl_dict = copy.deepcopy(dict(timeline))
    elif isinstance(timeline, str):
        loaded_tl = json.loads(timeline)
        if isinstance(loaded_tl, dict):
            raw_tl_dict = loaded_tl

    total_clips = len(parsed.boxes)
    box_ids = [b.id for b in parsed.boxes]

    man: Mapping[str, Any] = manifest if isinstance(manifest, Mapping) else {}
    if not man and folder and os.path.isdir(folder):
        from . import store
        man = store.load_manifest(folder)

    seg_by_box: dict[str, Mapping[str, Any]] = {}
    seg_by_idx: dict[int, Mapping[str, Any]] = {}
    for seg in (man.get("segments") or ()):
        if not isinstance(seg, Mapping):
            continue
        bid = (seg.get("timeline") or {}).get("box") if isinstance(seg.get("timeline"), Mapping) else None
        if isinstance(bid, str) and bid:
            seg_by_box[bid] = seg
        if isinstance(seg.get("index"), int):
            seg_by_idx[int(seg["index"])] = seg

    loaded_samples: dict[int, np.ndarray] = {}
    sources: list[str] = ["missing"] * total_clips
    entries_by_idx: dict[int, Mapping[str, Any]] = {}
    missing_box_ids: list[str] = []

    for idx, box in enumerate(parsed.boxes):
        entry = seg_by_box.get(box.id) or seg_by_idx.get(idx + 1)
        if entry is not None:
            entries_by_idx[idx + 1] = entry
        if rules.clip_disabled(parsed, idx):
            sources[idx] = "disabled"
            continue
        arr, src_kind = _load_clip_sample_from_disk(folder or "", entry, max_side=max_side)
        sources[idx] = src_kind
        if arr is not None:
            loaded_samples[idx] = arr
        else:
            missing_box_ids.append(box.id)

    rendered_indices = sorted(loaded_samples.keys())
    if not rendered_indices:
        return {
            "ok": True,
            "total_clips": total_clips,
            "rendered_clips": 0,
            "missing_box_ids": missing_box_ids,
            "drifted": False,
            "drift_onset_index": None,
            "drift_onset_box_id": None,
            "flagged_indices": [],
            "flagged_box_ids": [],
            "box_ids": box_ids,
            "scene_matrix": [],
            "clips": [
                {
                    "index": idx,
                    "box_id": box.id,
                    "rendered": False,
                    "source": sources[idx],
                    "location": None,
                    "cast": [],
                    "is_cut": bool(box.cut),
                    "is_new_scene": bool(box.new_scene),
                    "root_fidelity": 1.0,
                    "location_root_fidelity": 1.0,
                    "adjacent_fidelity": 1.0,
                    "quality_health": 1.0,
                    "foreground_seam_similarity": 1.0,
                    "background_seam_similarity": 1.0,
                    "drifted": False,
                    "drift_kind": None,
                    "drift_kinds": [],
                }
                for idx, box in enumerate(parsed.boxes)
            ],
            "scene_runs": [],
            "location_clusters": {},
            "cast_clusters": {},
            "alerts": [],
            "recommendations": [],
        }

    # Analyze either the full timeline (when all non-disabled clips are rendered) or the rendered subset
    all_active_rendered = all(
        (idx in loaded_samples or rules.clip_disabled(parsed, idx))
        for idx in range(total_clips)
    )
    if all_active_rendered:
        # Provide a lightweight placeholder strictly for disabled indices (which analyze_sequence_consistency skips)
        first_sample = loaded_samples[rendered_indices[0]]
        clip_list = [loaded_samples.get(i, first_sample) for i in range(total_clips)]
        idx_map: list[int] | None = None
        eval_tl: Any = raw_tl_dict if raw_tl_dict is not None else parsed
        eval_entries: Mapping[int | str, Mapping[str, Any]] | None = entries_by_idx or None
    else:
        sub_boxes = []
        for orig_i in rendered_indices:
            if orig_i < len(raw_boxes) and isinstance(raw_boxes[orig_i], dict):
                sub_b = copy.deepcopy(raw_boxes[orig_i])
            else:
                b = parsed.boxes[orig_i]
                sub_b = {"id": b.id, "frames": b.frames, "prompt": b.prompt, "seed": b.seed, "cut": b.cut, "new_scene": b.new_scene}
            if not sub_boxes:
                sub_b["cut"] = True
            sub_boxes.append(sub_b)
        sub_doc: dict[str, Any] = {
            "version": 1,
            "prompt": parsed.prompt,
            "boxes": sub_boxes,
        }
        if isinstance(raw_tl_dict, dict):
            for k in ("bible", "refmods", "requires", "story"):
                if k in raw_tl_dict:
                    sub_doc[k] = copy.deepcopy(raw_tl_dict[k])
        if sub_doc.get("requires"):
            sub_doc["requires"] = [r for r in sub_doc["requires"] if r != "timeline-tracks-1"]
        for sb in sub_boxes:
            sb.pop("track", None)
            sb.pop("start", None)
        eval_tl = sub_doc
        clip_list = [loaded_samples[orig_i] for orig_i in rendered_indices]
        idx_map = rendered_indices
        eval_entries = {
            sub_i + 1: entries_by_idx[orig_i + 1]
            for sub_i, orig_i in enumerate(rendered_indices)
            if (orig_i + 1) in entries_by_idx
        } or None

    report = analyze_sequence_consistency(
        eval_tl,
        clip_list,
        context_frames=context_frames,
        cusum_allowance=cusum_allowance,
        cusum_threshold=cusum_threshold,
    )
    recs: list[ClipAnchorRecommendation] = []
    if include_recommendations:
        recs = recommend_memory_anchors(
            eval_tl,
            report,
            context_frames=context_frames,
            entries=eval_entries,
        )

    def _map_idx(i: int | None) -> int | None:
        if i is None:
            return None
        return int(idx_map[i]) if idx_map is not None else int(i)

    # Assemble full-timeline clip status list
    status_by_orig: dict[int, ClipConsistencyStatus] = {}
    for st in report.clips:
        orig_i = _map_idx(st.index)
        if orig_i is not None:
            status_by_orig[orig_i] = st

    clips_out: list[dict[str, Any]] = []
    for idx, box in enumerate(parsed.boxes):
        st = status_by_orig.get(idx)
        if st is not None and idx in loaded_samples:
            clips_out.append({
                "index": idx,
                "box_id": box.id,
                "rendered": True,
                "source": sources[idx],
                "location": st.location,
                "cast": list(st.cast),
                "is_cut": bool(st.is_cut),
                "is_new_scene": bool(st.is_new_scene),
                "root_fidelity": round(float(st.root_fidelity), 4),
                "location_root_fidelity": round(float(st.location_root_fidelity), 4),
                "adjacent_fidelity": round(float(st.adjacent_fidelity), 4),
                "quality_health": round(float(st.quality_health), 4),
                "foreground_seam_similarity": round(float(st.foreground_seam_similarity), 4),
                "background_seam_similarity": round(float(st.background_seam_similarity), 4),
                "drifted": bool(st.drifted),
                "drift_kind": st.drift_kind,
                "drift_kinds": list(st.drift_kinds),
            })
        else:
            clips_out.append({
                "index": idx,
                "box_id": box.id,
                "rendered": False,
                "source": sources[idx],
                "location": None,
                "cast": [],
                "is_cut": bool(box.cut),
                "is_new_scene": bool(box.new_scene),
                "root_fidelity": 1.0,
                "location_root_fidelity": 1.0,
                "adjacent_fidelity": 1.0,
                "quality_health": 1.0,
                "foreground_seam_similarity": 1.0,
                "background_seam_similarity": 1.0,
                "drifted": False,
                "drift_kind": None,
                "drift_kinds": [],
            })

    alerts_out = []
    for al in report.alerts:
        onset_orig = _map_idx(al.drift_onset_index)
        alarm_orig = _map_idx(al.alarm_index)
        aff_orig = [m for m in (_map_idx(i) for i in al.affected_indices) if m is not None]
        alerts_out.append({
            "cluster_kind": al.cluster_kind,
            "cluster_id": al.cluster_id,
            "drift_kind": al.drift_kind,
            "drift_onset_index": onset_orig,
            "drift_onset_box_id": box_ids[onset_orig] if onset_orig is not None else None,
            "alarm_index": alarm_orig,
            "affected_indices": aff_orig,
            "affected_box_ids": [box_ids[i] for i in aff_orig],
            "message": al.message,
        })

    recs_out = []
    mapped_recs_by_id: dict[str, ClipAnchorRecommendation] = {}
    for rec in recs:
        orig_i = _map_idx(rec.box_index)
        if orig_i is None:
            continue
        framepack_eligible = bool(rec.drifted and orig_i >= 3 and not parsed.boxes[orig_i].new_scene)
        rec_memory = (
            "selected"
            if rec.anchors
            else ("framepack" if framepack_eligible else "off")
        )
        mapped_anchors = []
        for anc in rec.anchors:
            anc_orig = _map_idx(anc.box_index)
            mapped_anchors.append({
                "box": anc.box_id,
                "box_index": anc_orig if anc_orig is not None else anc.box_index,
                "frame": int(anc.frame),
                "generated_frame": int(anc.generated_frame),
                "score": round(float(anc.score), 4),
                "root_fidelity": round(float(anc.root_fidelity), 4),
                "quality_health": round(float(anc.quality_health), 4),
                "cast_overlap": round(float(anc.cast_overlap), 4),
                "diversity": round(float(anc.diversity), 4),
                "label": anc.label,
            })
        recs_out.append({
            "box_id": rec.box_id,
            "box_index": orig_i,
            "drifted": bool(rec.drifted),
            "drift_kinds": list(rec.drift_kinds),
            "recommended_memory": rec_memory,
            "framepack_eligible": framepack_eligible,
            "replays_previous": bool(rec.replays_previous),
            "reserved_replay_slots": int(rec.reserved_replay_slots),
            "explicit_slot_budget": int(rec.explicit_slot_budget),
            "anchors": mapped_anchors,
            "memories": list(rec.memories),
        })
        mapped_recs_by_id[rec.box_id] = ClipAnchorRecommendation(
            box_id=rec.box_id,
            box_index=orig_i,
            drifted=rec.drifted,
            drift_kinds=rec.drift_kinds,
            replays_previous=rec.replays_previous,
            reserved_replay_slots=rec.reserved_replay_slots,
            explicit_slot_budget=rec.explicit_slot_budget,
            anchors=rec.anchors,
        )

    flagged_orig = [m for m in (_map_idx(i) for i in report.flagged_indices) if m is not None]
    onset_orig = _map_idx(report.drift_onset_index)

    out: dict[str, Any] = {
        "ok": True,
        "total_clips": total_clips,
        "rendered_clips": len(rendered_indices),
        "missing_box_ids": missing_box_ids,
        "drifted": bool(report.drifted),
        "drift_onset_index": onset_orig,
        "drift_onset_box_id": box_ids[onset_orig] if onset_orig is not None else None,
        "flagged_indices": flagged_orig,
        "flagged_box_ids": [box_ids[i] for i in flagged_orig],
        "box_ids": [box_ids[i] for i in (idx_map if idx_map is not None else range(total_clips))],
        "scene_matrix": _round_matrix(report._scene_matrix),
        "clips": clips_out,
        "scene_runs": [_serialize_cluster(c, idx_map=idx_map) for c in report.scene_runs],
        "location_clusters": {
            k: _serialize_cluster(v, idx_map=idx_map) for k, v in report.location_clusters.items()
        },
        "cast_clusters": {
            k: _serialize_cluster(v, idx_map=idx_map) for k, v in report.cast_clusters.items()
        },
        "alerts": alerts_out,
        "recommendations": recs_out,
    }
    if apply_anchors and raw_tl_dict is not None and mapped_recs_by_id:
        out["patched_timeline"] = apply_recommended_anchors(
            raw_tl_dict,
            mapped_recs_by_id,
            only_drifted=only_drifted,
        )
    return out
