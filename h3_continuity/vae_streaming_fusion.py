"""VRAM-bounded temporal overlap-add 3D-VAE streaming fusion, seam chromatic continuity, and Halo audio streaming.

Provides three signal-processing building blocks for ultra-long (1,000–3,000+ frame) continuous MiniMax H3 timelines:
1. Phase-0-aligned (`5m + 2` token = `17m + 5` frame) causal 3D-VAE streaming decoder with configurable discarded
   causal warm-up halo (`>= 5` tokens / `17f`), trailing `5f` right-edge guard, and $C^1$ Raised-Cosine (Hann)
   pixel overlap cross-fade (`17f`), preserving bit-identical single-pass behavior when clips fit inside `chunk_frames`.
2. Phase-matched seam latent micro-feather & low-frequency 3D linear RGB (luma/chroma) DC step equalizer across
   stitched continuing clip boundaries, separating Phase-0 (`t % 5 == 0`) from Phase-1..4 (`t % 5 != 0`) tokens and
   preserving 100% of spatial gradients and the 21 orthogonal structure/texture/motion latent channels.
3. Bounded-memory streaming BigVGAN Halo overlap-discard audio decoder with interior Hann micro-crossfade seam guard.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Iterator

import torch

from . import audio_halo, latents, timing

VAE_STREAMING_MODES = ("auto", "overlap_add", "off")
DEFAULT_VAE_CHUNK_FRAMES = 73     # 22 tokens (4 blocks + 2 tail tokens): single-pass <= 73f, O(1) bounded above
DEFAULT_VAE_HALO_FRAMES = 17      # 5 tokens (1 H3 block) discarded causal warm-up before overlap zone
DEFAULT_VAE_OVERLAP_FRAMES = 17   # 5 tokens (1 H3 block) C^1 Raised-Cosine / Hann pixel cross-fade
DEFAULT_SEAM_CONTINUITY = 0.0     # 0.0 = off (bit-identical legacy stitch); (0, 1] = phase-matched DC step equalizer
DEFAULT_SEAM_FEATHER_TOKENS = 4   # Tokens per side for seam chromatic DC ramp and diverged-overlap micro-feather

# Seam photometric safety gates in [-1, +1] linear RGB space:
# sub-1-luma to moderate exposure flashes (<= 0.12) get full requested strength; large strobes (>= 0.30) taper to 0.
_SEAM_RGB_GATE_FULL = 0.12
_SEAM_RGB_GATE_ZERO = 0.30
_SEAM_RGB_MAX_CHANNEL_STEP = 0.12
_SEAM_OVERLAP_MAX_DIFF = 0.75

# Exact 24-ch -> 3D linear RGB projection matching ComfyUI's MiniMaxH3Video latent format ([-1, +1] range).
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
# Exact Moore-Penrose pseudoinverse P = (A^T A)^{-1} A^T [3, 24]: A^T (P^T dr) == dr and ker(A^T) is 100% invariant.
_H3_RGB_EXACT_PINV = torch.linalg.solve(
    _H3_LATENT_RGB_FACTORS.T @ _H3_LATENT_RGB_FACTORS,
    _H3_LATENT_RGB_FACTORS.T,
)  # [3, 24]


@dataclass(frozen=True)
class Phase0WindowSpec:
    """One Phase-0-aligned (`t_start % 5 == 0`) 3D-VAE decode window specification."""

    t_start: int
    t_end: int
    discard_head_frames: int
    discard_tail_frames: int
    overlap_in_frames: int
    hold_tail_frames: int


def hann_weights(length: int, *, device=None, dtype: torch.dtype = torch.float32) -> torch.Tensor:
    """Symmetric endpoint-exclusive $C^1$ Raised-Cosine / Hann weights in $(0, 1)$ satisfying $(1 - w) + w = 1$."""
    n = int(length)
    if n <= 0:
        return torch.empty((0,), device=device, dtype=dtype)
    t = torch.arange(1, n + 1, device=device, dtype=torch.float32) / float(n + 1)
    w = 0.5 * (1.0 - torch.cos(math.pi * t))
    return w.to(dtype=dtype)


def hann_crossfade_frames(tail_a: torch.Tensor, head_b: torch.Tensor, overlap: int) -> torch.Tensor:
    """Raised-Cosine (Hann) blend of last `overlap` frames of `tail_a` (`[F1, H, W, C]`) into `head_b` (`[F2, H, W, C]`)."""
    ov = min(int(overlap), int(tail_a.shape[0]), int(head_b.shape[0]))
    if ov <= 0:
        return head_b
    w = hann_weights(ov, device=head_b.device, dtype=head_b.dtype).view(ov, 1, 1, 1)
    blended = tail_a[-ov:] * (1.0 - w) + head_b[:ov] * w
    if ov < int(head_b.shape[0]):
        return torch.cat([blended, head_b[ov:]], dim=0)
    return blended


def hann_crossfade_1d(tail_a: torch.Tensor, head_b: torch.Tensor, overlap: int) -> torch.Tensor:
    """Raised-Cosine (Hann) blend along the trailing sample axis (`[C, S]`)."""
    ov = min(int(overlap), int(tail_a.shape[-1]), int(head_b.shape[-1]))
    if ov <= 0:
        return head_b
    w = hann_weights(ov, device=head_b.device, dtype=head_b.dtype).view(1, ov)
    blended = tail_a[..., -ov:] * (1.0 - w) + head_b[..., :ov] * w
    if ov < int(head_b.shape[-1]):
        return torch.cat([blended, head_b[..., ov:]], dim=-1)
    return blended


def resolve_block_geometry(
    chunk_frames: int = DEFAULT_VAE_CHUNK_FRAMES,
    halo_frames: int = DEFAULT_VAE_HALO_FRAMES,
    overlap_frames: int = DEFAULT_VAE_OVERLAP_FRAMES,
) -> tuple[int, int, int]:
    """Snap `(chunk_frames, halo_frames, overlap_frames)` onto H3's 5-token (`17`-frame) Phase-0 block grid.

    Returns `(window_blocks, halo_blocks, overlap_blocks)` where `window_blocks >= halo_blocks + overlap_blocks + 1`
    so every window has `5 * window_blocks + 2` tokens (`17 * window_blocks + 5` frames) and advances monotonically
    by at least 1 block (`17` frames).
    """
    if isinstance(chunk_frames, bool) or not isinstance(chunk_frames, int) or chunk_frames < 5:
        raise ValueError(f"H3 VAE Streaming Fusion: chunk_frames must be an int >= 5, got {chunk_frames!r}")
    if isinstance(halo_frames, bool) or not isinstance(halo_frames, int) or halo_frames < 0:
        raise ValueError(f"H3 VAE Streaming Fusion: halo_frames must be an int >= 0, got {halo_frames!r}")
    if isinstance(overlap_frames, bool) or not isinstance(overlap_frames, int) or overlap_frames < 0:
        raise ValueError(f"H3 VAE Streaming Fusion: overlap_frames must be an int >= 0, got {overlap_frames!r}")

    halo_blocks = 0 if halo_frames == 0 else max(1, math.ceil(halo_frames / timing.GRID_STEP))
    overlap_blocks = 0 if overlap_frames == 0 else max(1, math.ceil(overlap_frames / timing.GRID_STEP))
    req_blocks = max(1, round((max(22, chunk_frames) - 5) / timing.GRID_STEP))
    window_blocks = max(req_blocks, halo_blocks + overlap_blocks + 1)
    return window_blocks, halo_blocks, overlap_blocks


def plan_phase0_vae_windows(
    total_tokens: int,
    *,
    chunk_frames: int = DEFAULT_VAE_CHUNK_FRAMES,
    halo_frames: int = DEFAULT_VAE_HALO_FRAMES,
    overlap_frames: int = DEFAULT_VAE_OVERLAP_FRAMES,
    streaming_mode: str = "auto",
) -> list[Phase0WindowSpec]:
    """Plan Phase-0-aligned (`t_start % 5 == 0`, interior length `5m + 2`) 3D-VAE windows over `total_tokens`.

    When `total_tokens` fits within a single `5 * window_blocks + 2` window (or `streaming_mode == 'off'` or
    `total_tokens == 1`), returns a single unsplit pass `[Phase0WindowSpec(0, total_tokens, 0, 0, 0, 0)]` so short
    sequences decode bit-identically to a monolithic `vae.decode` call.
    """
    if isinstance(total_tokens, bool) or not isinstance(total_tokens, int) or total_tokens < 1:
        raise ValueError(f"H3 VAE Streaming Fusion: total_tokens must be an int >= 1, got {total_tokens!r}")
    if streaming_mode not in VAE_STREAMING_MODES:
        raise ValueError(
            f"H3 VAE Streaming Fusion: streaming_mode must be one of {VAE_STREAMING_MODES}, got {streaming_mode!r}"
        )

    window_blocks, halo_blocks, overlap_blocks = resolve_block_geometry(chunk_frames, halo_frames, overlap_frames)
    window_tokens = 5 * window_blocks + 2

    if total_tokens == 1 or streaming_mode == "off" or total_tokens <= window_tokens:
        return [Phase0WindowSpec(0, total_tokens, 0, 0, 0, 0)]

    specs: list[Phase0WindowSpec] = []
    ov_frames = timing.GRID_STEP * overlap_blocks

    # Window 0: starts at true scene origin (block 0), trims 5 trailing right-edge guard frames, holds overlap_tail.
    b0 = window_blocks
    specs.append(
        Phase0WindowSpec(
            t_start=0,
            t_end=5 * b0 + 2,
            discard_head_frames=0,
            discard_tail_frames=5,
            overlap_in_frames=0,
            hold_tail_frames=ov_frames,
        )
    )
    prev_end_blk = b0

    while True:
        ov_start_blk = prev_end_blk - overlap_blocks
        a_blk = max(0, ov_start_blk - halo_blocks)
        warm_frames = timing.GRID_STEP * (ov_start_blk - a_blk)
        t_start = 5 * a_blk

        if total_tokens - t_start <= window_tokens:
            specs.append(
                Phase0WindowSpec(
                    t_start=t_start,
                    t_end=total_tokens,
                    discard_head_frames=warm_frames,
                    discard_tail_frames=0,
                    overlap_in_frames=ov_frames,
                    hold_tail_frames=0,
                )
            )
            break

        b_blk = a_blk + window_blocks
        specs.append(
            Phase0WindowSpec(
                t_start=t_start,
                t_end=5 * b_blk + 2,
                discard_head_frames=warm_frames,
                discard_tail_frames=5,
                overlap_in_frames=ov_frames,
                hold_tail_frames=ov_frames,
            )
        )
        prev_end_blk = b_blk

    return specs


def _normalize_decoded_video_chunk(px: torch.Tensor, expected_frames: int) -> torch.Tensor:
    """Normalize `[B, F, H, W, C]`, `[F, H, W, C]`, or `[B, C, F, H, W]` VAE output to CPU float32 `[F, H, W, 3]`."""
    t = px.detach()
    if t.ndim == 5:
        # Disambiguate ComfyUI [B, F, H, W, C] vs raw PyTorch / TAEHV [B, C, F, H, W] even when H or W is 3 or 4.
        is_bfhwc_exact = int(t.shape[1]) == expected_frames and int(t.shape[-1]) in (3, 4)
        is_bcfhw_exact = int(t.shape[2]) == expected_frames and int(t.shape[1]) in (3, 4)
        if is_bfhwc_exact and not (is_bcfhw_exact and expected_frames in (3, 4) and int(t.shape[-1]) not in (3, 4)):
            out = t[0, ..., :3]
        elif is_bcfhw_exact:
            out = t[0, :3].permute(1, 2, 3, 0)
        elif int(t.shape[-1]) in (3, 4) and int(t.shape[1]) not in (3, 4):
            out = t[0, ..., :3]
        elif int(t.shape[1]) in (3, 4) and int(t.shape[-1]) not in (3, 4):
            out = t[0, :3].permute(1, 2, 3, 0)
        elif int(t.shape[-1]) in (3, 4):
            out = t[0, ..., :3]
        else:
            out = t.reshape(-1, *t.shape[-3:])[..., :3]
    elif t.ndim == 4:
        if int(t.shape[0]) == expected_frames and int(t.shape[-1]) in (3, 4):
            out = t[..., :3]
        elif int(t.shape[1]) == expected_frames and int(t.shape[0]) in (3, 4):
            out = t[:3].permute(1, 2, 3, 0)
        elif int(t.shape[-1]) in (3, 4):
            out = t[..., :3]
        else:
            raise ValueError(f"H3 VAE Streaming Fusion: unexpected 4D decoded video shape {tuple(t.shape)}")
    else:
        raise ValueError(f"H3 VAE Streaming Fusion: unexpected decoded video shape {tuple(t.shape)}")
    return out.float().cpu().contiguous()


def _decode_single_vae_window(vae, z_win: torch.Tensor) -> torch.Tensor:
    """Decode one bounded `[1, 24, T_win, H, W]` window into CPU float32 `[F_win, H_px, W_px, 3]`."""
    t_win = int(z_win.shape[2])
    expected_frames = 1 if t_win == 1 else timing.frames_for_tokens(t_win)
    if hasattr(vae, "prepare_decode") and not hasattr(vae, "first_stage_model"):
        dtype = getattr(vae, "vae_dtype", z_win.dtype)
        est = int(vae.memory_used_decode(z_win.shape, dtype)) if hasattr(vae, "memory_used_decode") else None
        vae.prepare_decode(tuple(z_win.shape), memory_required=est)
    raw = vae.decode(z_win)
    out = _normalize_decoded_video_chunk(raw, expected_frames)
    del raw
    return out


def _is_taehv_h3(vae) -> bool:
    """Detect ComfyUI's H3 `TAEHV` (`taeh3`), whose 9-MemBlock 3-stage TGrow cascade has a 5.25-token causal RF."""
    for obj in (vae, getattr(vae, "first_stage_model", None)):
        if obj is not None and type(obj).__name__ == "TAEHV" and bool(getattr(obj, "is_h3", False)):
            return True
    return False


def iter_causal_vae_overlap_add(
    vae,
    video_latent: torch.Tensor,
    *,
    chunk_frames: int = DEFAULT_VAE_CHUNK_FRAMES,
    halo_frames: int = DEFAULT_VAE_HALO_FRAMES,
    overlap_frames: int = DEFAULT_VAE_OVERLAP_FRAMES,
    streaming_mode: str = "auto",
    prepend_latent: torch.Tensor | None = None,
    check_cancel: Callable[[], None] | None = None,
) -> Iterator[torch.Tensor]:
    """Stream-decode `(B, 24, T, H, W)` video latents in $O(1)$ peak VRAM via Phase-0 Warm-Halo + Hann Overlap-Add.

    - Splits long sequences into Phase-0-aligned (`5m + 2` token = `17m + 5` frame) windows.
    - Discards `>= 5` tokens (`17f` per halo block) of causal warm-up before every non-initial window's overlap zone
      plus `5f` of trailing right-edge boundary padding on every non-final window.
    - Cross-fades consecutive windows over `17f` (per overlap block) with a $C^1$ Raised-Cosine (Hann) ramp.
    - Yields exact `17K + 5` total frames (or `1` frame when `T == 1`), matching monolithic single-pass `vae.decode`
      bit-for-bit whenever the sequence fits inside `chunk_frames` (with no external `prepend_latent`).
    """
    if vae is None or not hasattr(vae, "decode"):
        raise ValueError("H3 VAE Streaming Fusion: vae with decode() is required.")
    if (
        not isinstance(video_latent, torch.Tensor)
        or video_latent.ndim != 5
        or int(video_latent.shape[0]) < 1
        or int(video_latent.shape[2]) < 1
    ):
        raise ValueError(
            f"H3 VAE Streaming Fusion: expected 5D video latent [B, C, T, H, W], got {getattr(video_latent, 'shape', None)}"
        )

    z_core = video_latent[:1]
    core_tokens = int(z_core.shape[2])
    target_frames = 1 if core_tokens == 1 else timing.frames_for_tokens(core_tokens)

    # TAEHV's 9 causal MemBlocks span 3 + 1.5 + 0.75 = 5.25 tokens (> 5 tokens = 17f); in "auto" mode with non-zero
    # halo, promote to >= 34f (10 tokens) so default 73f windows (2 halo + 1 overlap + 1 stride = 4 blocks) hit ~1e-7.
    eff_halo_frames = int(halo_frames)
    if streaming_mode == "auto" and eff_halo_frames > 0 and eff_halo_frames < 34 and _is_taehv_h3(vae):
        eff_halo_frames = 34

    _, halo_blocks, _ = resolve_block_geometry(chunk_frames, eff_halo_frames, overlap_frames)
    pre_blocks = 0
    z_full = z_core
    if (
        prepend_latent is not None
        and core_tokens > 1
        and halo_blocks > 0
        and isinstance(prepend_latent, torch.Tensor)
        and prepend_latent.ndim == 5
        and tuple(prepend_latent.shape[3:]) == tuple(z_core.shape[3:])
        and int(prepend_latent.shape[1]) == int(z_core.shape[1])
        and int(prepend_latent.shape[2]) >= 5
    ):
        avail_blocks = int(prepend_latent.shape[2]) // 5
        pre_blocks = min(halo_blocks, avail_blocks)
        if pre_blocks > 0:
            pre_tok = 5 * pre_blocks
            pre_slice = prepend_latent[:1, :, -pre_tok:].to(device=z_core.device, dtype=z_core.dtype)
            z_full = torch.cat([pre_slice, z_core], dim=2)

    pre_frames = timing.GRID_STEP * pre_blocks
    full_tokens = int(z_full.shape[2])
    specs = plan_phase0_vae_windows(
        full_tokens,
        chunk_frames=chunk_frames,
        halo_frames=eff_halo_frames,
        overlap_frames=overlap_frames,
        streaming_mode=streaming_mode,
    )

    emitted_full = 0
    want_end = pre_frames + target_frames
    overlap_tail: torch.Tensor | None = None

    with torch.no_grad():
        for spec in specs:
            if check_cancel is not None:
                check_cancel()
            z_win = z_full[:, :, spec.t_start : spec.t_end]
            px = _decode_single_vae_window(vae, z_win)
            del z_win

            if spec.discard_tail_frames > 0 and int(px.shape[0]) > spec.discard_tail_frames:
                px = px[: int(px.shape[0]) - spec.discard_tail_frames]
            if spec.discard_head_frames > 0:
                px = px[spec.discard_head_frames :]
            if spec.overlap_in_frames > 0 and overlap_tail is not None:
                px = hann_crossfade_frames(overlap_tail, px, int(overlap_tail.shape[0]))
                overlap_tail = None

            if spec.hold_tail_frames > 0:
                hold = min(spec.hold_tail_frames, int(px.shape[0]))
                ready = px[:-hold]
                overlap_tail = px[-hold:].contiguous()
            else:
                ready = px
            del px

            n_ready = int(ready.shape[0])
            if n_ready <= 0:
                continue
            c0 = emitted_full
            c1 = c0 + n_ready
            emitted_full = c1
            lo = max(c0, pre_frames)
            hi = min(c1, want_end)
            if hi > lo:
                yield ready[lo - c0 : hi - c0].contiguous()
            del ready


def _minmod_vec(a: torch.Tensor, b: torch.Tensor) -> torch.Tensor:
    """Componentwise minmod slope limiter: preserves genuine monotone fades while zeroing step oscillations."""
    same_sign = (a * b) > 0.0
    mag = torch.minimum(a.abs(), b.abs())
    return torch.where(same_sign, torch.sign(a) * mag, torch.zeros_like(a))


def _project_token_dc_rgb(z_tokens: torch.Tensor) -> torch.Tensor:
    """Project `[1, 24, T, H, W]` latent tokens to frame-wide 3D linear RGB DC `[T, 3]` in `[-1, +1]`."""
    factors = _H3_LATENT_RGB_FACTORS.to(device=z_tokens.device, dtype=torch.float32)
    bias = _H3_LATENT_RGB_BIAS.to(device=z_tokens.device, dtype=torch.float32)
    spatial_mean = z_tokens[0].float().mean(dim=(-2, -1))  # [24, T]
    return spatial_mean.T @ factors + bias  # [T, 3]


def _gate_seam_rgb_step(step_rgb: torch.Tensor) -> torch.Tensor:
    """Soft-gate & clamp a 3D linear RGB seam step so intentional high-contrast flash cuts are preserved."""
    norm = float(step_rgb.norm().item())
    if norm <= 1e-6 or norm >= _SEAM_RGB_GATE_ZERO:
        return torch.zeros_like(step_rgb)
    if norm <= _SEAM_RGB_GATE_FULL:
        gate = 1.0
    else:
        u = (norm - _SEAM_RGB_GATE_FULL) / max(1e-6, _SEAM_RGB_GATE_ZERO - _SEAM_RGB_GATE_FULL)
        gate = 0.5 * (1.0 + math.cos(math.pi * min(1.0, max(0.0, u))))
    return step_rgb.clamp(-_SEAM_RGB_MAX_CHANNEL_STEP, _SEAM_RGB_MAX_CHANNEL_STEP) * gate


def _rgb_delta_to_latent_offset(delta_rgb: torch.Tensor, *, device, dtype: torch.dtype) -> torch.Tensor:
    """Map a 3D linear RGB DC shift `[3]` into `[1, 24, 1, 1, 1]` via exact Moore-Penrose pseudoinverse."""
    pinv = _H3_RGB_EXACT_PINV.to(device=device, dtype=torch.float32)
    dz = delta_rgb.to(device=device, dtype=torch.float32) @ pinv  # [24]
    return dz.view(1, 24, 1, 1, 1).to(dtype=dtype)


def _equalize_phase_branch_across_seam(
    acc_v: torch.Tensor,
    gen_v: torch.Tensor,
    pre_indices: list[int],
    post_local_indices: list[int],
    seam_tok: int,
    *,
    strength: float,
    feather_span: int,
) -> bool:
    """Equalize frame-wide 3D linear RGB (luma/chroma) DC step across `seam_tok` for one H3 temporal phase class."""
    if not pre_indices or not post_local_indices or strength <= 1e-6:
        return False

    pre_sub = acc_v[:, :, pre_indices]
    post_sub = gen_v[:, :, post_local_indices]
    pre_dc = _project_token_dc_rgb(pre_sub)   # [N_pre, 3]
    post_dc = _project_token_dc_rgb(post_sub)  # [N_post, 3]

    if len(pre_indices) >= 2 and len(post_local_indices) >= 2:
        dt_pre = max(1, pre_indices[-1] - pre_indices[-2])
        dt_post = max(1, post_local_indices[1] - post_local_indices[0])
        v_pre = (pre_dc[-1] - pre_dc[-2]) / float(dt_pre)
        v_post = (post_dc[1] - post_dc[0]) / float(dt_post)
        v_smooth = _minmod_vec(v_pre, v_post)
    else:
        v_smooth = torch.zeros_like(pre_dc[-1])

    dt_seam = max(1, (seam_tok + post_local_indices[0]) - pre_indices[-1])
    raw_step = (post_dc[0] - pre_dc[-1]) - v_smooth * float(dt_seam)
    gated_step = _gate_seam_rgb_step(raw_step)
    if float(gated_step.norm().item()) <= 1e-6:
        return False

    span = max(1, int(feather_span))
    nearest_pre = pre_indices[-1]
    nearest_post = post_local_indices[0]

    for t_idx in pre_indices:
        dist = nearest_pre - t_idx
        if dist >= span:
            continue
        decay = 0.5 * (1.0 + math.cos(math.pi * float(dist) / float(span)))
        shift = 0.5 * float(strength) * decay * gated_step
        acc_v[:, :, t_idx : t_idx + 1] = acc_v[:, :, t_idx : t_idx + 1] + _rgb_delta_to_latent_offset(
            shift, device=acc_v.device, dtype=acc_v.dtype
        )

    for u_idx in post_local_indices:
        dist = u_idx - nearest_post
        if dist >= span:
            continue
        decay = 0.5 * (1.0 + math.cos(math.pi * float(dist) / float(span)))
        shift = -0.5 * float(strength) * decay * gated_step
        gen_v[:, :, u_idx : u_idx + 1] = gen_v[:, :, u_idx : u_idx + 1] + _rgb_delta_to_latent_offset(
            shift, device=gen_v.device, dtype=gen_v.dtype
        )

    return True


def stitch_and_equalize_scene_latents(
    parts: list[tuple[torch.Tensor, torch.Tensor | None, int]],
    *,
    seam_continuity: float = DEFAULT_SEAM_CONTINUITY,
    feather_tokens: int = DEFAULT_SEAM_FEATHER_TOKENS,
    crossfade_ticks: int = latents.AUDIO_LATENT_CROSSFADE_TICKS,
    tolerance: float = latents.AUDIO_LATENT_EXACT_TOLERANCE,
) -> tuple[torch.Tensor, torch.Tensor | None, dict]:
    """Stitch one same-scene segment chain with optional phase-matched latent micro-feather & chromatic DC continuity.

    When `seam_continuity <= 0.0` (default), delegates directly to `latents.stitch_scene_latents` for bit-identical
    raw latent concatenation. When `0.0 < seam_continuity <= 1.0`:
    1. Applies a phase-matched raised-cosine micro-feather across the final `feather_tokens` carried overlap tokens
       whenever clip $k$'s carried prefix diverged slightly from clip $k-1$'s tail (e.g. context noise / quantization).
    2. Equalizes unexpected frame-wide 3D linear RGB (luma/chroma) DC steps across each seam token $S_k$ separately
       on non-Phase-0 (`t % 5 != 0`) and Phase-0 (`t % 5 == 0`) branches via the exact Moore-Penrose pseudoinverse,
       leaving all spatial high-frequency detail and all 21 orthogonal latent channels strictly untouched.
    """
    strength = float(seam_continuity)
    if math.isnan(strength) or math.isinf(strength) or not (0.0 <= strength <= 1.0):
        raise ValueError(f"H3 VAE Streaming Fusion: seam_continuity must be in [0.0, 1.0], got {seam_continuity!r}")

    if strength <= 0.0 or len(parts) <= 1:
        video, audio, stats = latents.stitch_scene_latents(
            parts, crossfade_ticks=crossfade_ticks, tolerance=tolerance
        )
        stats["equalized_seams"] = 0
        return video, audio, stats

    # Validate chain invariants and stitch audio via canonical latents.stitch_scene_latents first.
    raw_video, stitched_audio, stats = latents.stitch_scene_latents(
        parts, crossfade_ticks=crossfade_ticks, tolerance=tolerance
    )
    orig_dtype = raw_video.dtype
    orig_device = raw_video.device
    del raw_video

    span = max(1, int(feather_tokens))
    acc_v = parts[0][0][:1].detach().to(device=orig_device, dtype=torch.float32).clone()
    equalized_seams = 0

    for pos in range(1, len(parts)):
        cur_raw, _cur_aud, ctx_frames = parts[pos]
        ctx_tok = timing.tokens_for_frames(ctx_frames)
        cur_v = cur_raw[:1].detach().to(device=orig_device, dtype=torch.float32)
        seam_tok = int(acc_v.shape[2])
        gen_v = cur_v[:, :, ctx_tok:].clone()
        seam_touched = False

        # 1. Phase-matched carried-overlap micro-feather when carried prefix diverged slightly from prev tail.
        ov = min(ctx_tok, seam_tok)
        if ov > 0:
            prev_ov = acc_v[:, :, seam_tok - ov : seam_tok]
            cur_ov = cur_v[:, :, ctx_tok - ov : ctx_tok]
            ov_diff = float((prev_ov - cur_ov).abs().max().item())
            if 1e-6 < ov_diff <= _SEAM_OVERLAP_MAX_DIFF:
                m = min(span, ov)
                w = (0.5 * strength * hann_weights(m, device=orig_device, dtype=torch.float32)).view(1, 1, m, 1, 1)
                acc_v[:, :, seam_tok - m : seam_tok] = (
                    prev_ov[:, :, -m:] * (1.0 - w) + cur_ov[:, :, -m:] * w
                )
                seam_touched = True

        # 2. Separate Phase-1..4 (`t % 5 != 0`) and Phase-0 (`t % 5 == 0`) low-frequency RGB DC step equalization.
        gen_len = int(gen_v.shape[2])
        if seam_tok >= 2 and gen_len >= 1:
            np0_look = max(6, span + 2)
            pre_np0 = [t for t in range(max(0, seam_tok - np0_look), seam_tok) if (t % 5) != 0]
            post_np0 = [u for u in range(0, min(gen_len, np0_look)) if ((seam_tok + u) % 5) != 0]
            if _equalize_phase_branch_across_seam(
                acc_v, gen_v, pre_np0, post_np0, seam_tok, strength=strength, feather_span=span
            ):
                seam_touched = True

            p0_look = max(12, 5 * max(2, (span + 4) // 5))
            pre_p0 = [t for t in range(max(0, seam_tok - p0_look), seam_tok) if (t % 5) == 0]
            post_p0 = [u for u in range(0, min(gen_len, p0_look)) if ((seam_tok + u) % 5) == 0]
            if _equalize_phase_branch_across_seam(
                acc_v, gen_v, pre_p0, post_p0, seam_tok, strength=strength, feather_span=max(5, span * 2)
            ):
                seam_touched = True

        if seam_touched:
            equalized_seams += 1
        acc_v = torch.cat([acc_v, gen_v], dim=2)

    stats["equalized_seams"] = equalized_seams
    return acc_v.to(dtype=orig_dtype), stitched_audio, stats


def iter_audio_halo_chunks(
    audio_vae,
    audio_latent: torch.Tensor,
    *,
    core_ticks: int = audio_halo.DEFAULT_CORE_TICKS,
    halo_ticks: int = audio_halo.DEFAULT_HALO_TICKS,
    prepend_latent: torch.Tensor | None = None,
    append_latent: torch.Tensor | None = None,
    check_cancel: Callable[[], None] | None = None,
) -> tuple[int, Iterator[torch.Tensor]]:
    """Stream `[C_out, L_chunk]` float32 CPU audio chunks in $O(1)$ VRAM via BigVGAN overlap-discard + Hann guard.

    Each chunk moves at most `core_ticks + 2 * halo_ticks` 40 Hz ticks onto the Audio VAE device. When `halo_ticks >= 4`,
    consecutive chunks also cross-fade across a compact interior overlap (`<= 1` tick per side, sitting deep inside the
    warmed halo far from outer padding edges) so residual fp16/IIR/long-RF discrepancies never produce boundary clicks,
    while remaining exact (`< 1e-6`) whenever chunks agree inside BigVGAN's receptive field.
    """
    if audio_vae is None or not hasattr(audio_vae, "decode"):
        raise ValueError("H3 Audio Halo: audio_vae with decode() is required.")
    if (
        not isinstance(audio_latent, torch.Tensor)
        or audio_latent.ndim != 4
        or int(audio_latent.shape[0]) < 1
        or int(audio_latent.shape[-1]) < 1
    ):
        raise ValueError(
            f"H3 Audio Halo: expected 4D audio latent [B, C, S, T], got {getattr(audio_latent, 'shape', None)}"
        )
    if isinstance(core_ticks, bool) or not isinstance(core_ticks, int) or core_ticks < 1:
        raise ValueError(f"H3 Audio Halo: core_ticks must be an integer >= 1, got {core_ticks!r}")
    if isinstance(halo_ticks, bool) or not isinstance(halo_ticks, int) or halo_ticks < 0:
        raise ValueError(f"H3 Audio Halo: halo_ticks must be an integer >= 0, got {halo_ticks!r}")

    sr = audio_halo._resolve_sample_rate(audio_vae)
    init_hop = audio_halo._resolve_hop(audio_vae, sr)

    core_orig = audio_latent[:1]
    orig_device = core_orig.device
    orig_dtype = core_orig.dtype
    total_core = int(core_orig.shape[-1])

    # Keep full multi-minute stitched latents on CPU when multi-chunk streaming so GPU VRAM stays strictly O(1).
    core_cpu = core_orig.detach().cpu() if total_core > core_ticks else core_orig
    parts: list[torch.Tensor] = []
    pre_ticks = 0
    if (
        prepend_latent is not None
        and halo_ticks > 0
        and isinstance(prepend_latent, torch.Tensor)
        and prepend_latent.ndim == 4
        and prepend_latent.shape[1:3] == core_cpu.shape[1:3]
        and int(prepend_latent.shape[-1]) > 0
    ):
        pre_ticks = min(halo_ticks, int(prepend_latent.shape[-1]))
        parts.append(prepend_latent[:1, ..., -pre_ticks:].to(device=core_cpu.device, dtype=core_cpu.dtype))
    parts.append(core_cpu)
    if (
        append_latent is not None
        and halo_ticks > 0
        and isinstance(append_latent, torch.Tensor)
        and append_latent.ndim == 4
        and append_latent.shape[1:3] == core_cpu.shape[1:3]
        and int(append_latent.shape[-1]) > 0
    ):
        app_ticks = min(halo_ticks, int(append_latent.shape[-1]))
        parts.append(append_latent[:1, ..., :app_ticks].to(device=core_cpu.device, dtype=core_cpu.dtype))

    full = torch.cat(parts, dim=-1) if len(parts) > 1 else core_cpu
    full_ticks = int(full.shape[-1])
    core_start = pre_ticks
    core_end = pre_ticks + total_core

    def _resolve_chunk_target() -> tuple[torch.device, torch.dtype]:
        if hasattr(audio_vae, "patcher"):
            # ComfyUI's VAE.decode moves CPU tensors to (self.device, self.vae_dtype) per batch internally.
            return full.device, orig_dtype
        dev = getattr(audio_vae, "device", None)
        if dev is None and isinstance(audio_vae, torch.nn.Module):
            param = next(audio_vae.parameters(), None)
            if param is not None:
                dev = param.device
        return (torch.device(dev) if dev is not None else orig_device), getattr(audio_vae, "vae_dtype", orig_dtype)

    def _generator() -> Iterator[torch.Tensor]:
        hop = init_hop
        target_dev, target_dtype = _resolve_chunk_target()

        with torch.no_grad():
            # Single-chunk fast path with no external halo: bit-identical to unchunked decode.
            if pre_ticks == 0 and full_ticks == total_core and total_core <= core_ticks:
                if check_cancel is not None:
                    check_cancel()
                dec = audio_vae.decode(core_orig)
                yield audio_halo._normalize_decoded_chunk(dec, total_core * hop)
                return

            # Interior micro-crossfade half-width (in samples): sits deep inside the halo (<= halo // 8, max 1 tick),
            # keeping >= 87.5% of halo_ticks purely discarded against zero-padding transients.
            half_xf_ticks = min(1, halo_ticks // 8) if halo_ticks >= 8 else 0
            pending_tail: torch.Tensor | None = None
            c0 = core_start

            while c0 < core_end:
                if check_cancel is not None:
                    check_cancel()
                c1 = min(core_end, c0 + core_ticks)
                is_first = c0 == core_start
                is_last = c1 >= core_end
                s0 = max(0, c0 - halo_ticks)
                s1 = min(full_ticks, c1 + halo_ticks)

                chunk_z = full[..., s0:s1].to(device=target_dev, dtype=target_dtype)
                chunk_ticks = s1 - s0
                decoded = audio_vae.decode(chunk_z)
                wave = audio_halo._normalize_decoded_chunk(decoded, chunk_ticks * hop)
                del chunk_z, decoded

                if chunk_ticks > 0 and wave.shape[-1] != chunk_ticks * hop and wave.shape[-1] % chunk_ticks == 0:
                    hop = wave.shape[-1] // chunk_ticks

                half_xf = min(half_xf_ticks * hop, (core_ticks * hop) // 4) if half_xf_ticks > 0 else 0
                left_extra = half_xf if (not is_first and pending_tail is not None and (c0 - s0) * hop >= half_xf) else 0
                right_extra = half_xf if (not is_last and (s1 - c1) * hop >= half_xf) else 0

                src_a = (c0 - s0) * hop - left_extra
                src_b = (c1 - s0) * hop + right_extra
                sliced = wave[:, src_a:src_b].contiguous()
                del wave

                if pending_tail is not None:
                    ov_s = int(pending_tail.shape[-1])
                    if left_extra > 0 and ov_s == 2 * left_extra and int(sliced.shape[-1]) >= ov_s:
                        sliced = hann_crossfade_1d(pending_tail, sliced, ov_s)
                    else:
                        # Fallback if dynamic hop changed mid-stream: concatenate exact boundary point.
                        mid = ov_s // 2
                        sliced = torch.cat([pending_tail[:, :mid], sliced[:, left_extra:]], dim=-1)
                    pending_tail = None

                if right_extra > 0 and int(sliced.shape[-1]) > 2 * right_extra:
                    hold = 2 * right_extra
                    emit = sliced[:, :-hold].contiguous()
                    pending_tail = sliced[:, -hold:].contiguous()
                else:
                    emit = sliced
                del sliced

                if int(emit.shape[-1]) > 0:
                    yield emit
                c0 = c1

            if pending_tail is not None and int(pending_tail.shape[-1]) > 0:
                yield pending_tail

    return sr, _generator()


def decode_audio_halo_streaming(
    audio_vae,
    audio_latent: torch.Tensor,
    *,
    core_ticks: int = audio_halo.DEFAULT_CORE_TICKS,
    halo_ticks: int = audio_halo.DEFAULT_HALO_TICKS,
    prepend_latent: torch.Tensor | None = None,
    append_latent: torch.Tensor | None = None,
    normalize: str = "raw",
    check_cancel: Callable[[], None] | None = None,
) -> tuple[torch.Tensor, int]:
    """Decode an H3 40 Hz audio latent `[B, C, S, T]` via bounded-VRAM streaming overlap-discard + Hann seam guard."""
    if normalize not in audio_halo.AUDIO_NORMALIZE_MODES:
        raise ValueError(f"H3 Audio Halo: normalize must be one of {audio_halo.AUDIO_NORMALIZE_MODES}, got {normalize!r}")
    if check_cancel is not None:
        check_cancel()

    sr, chunk_iter = iter_audio_halo_chunks(
        audio_vae,
        audio_latent,
        core_ticks=core_ticks,
        halo_ticks=halo_ticks,
        prepend_latent=prepend_latent,
        append_latent=append_latent,
        check_cancel=check_cancel,
    )
    try:
        chunks = list(chunk_iter)
    finally:
        close = getattr(chunk_iter, "close", None)
        if callable(close):
            close()
    total_core = int(audio_latent.shape[-1])
    hop = audio_halo._resolve_hop(audio_vae, sr)
    if not chunks:
        out = torch.zeros((2, total_core * hop), dtype=torch.float32)
    elif len(chunks) == 1:
        out = chunks[0]
    else:
        out = torch.cat(chunks, dim=-1)

    if normalize == "std5":
        out = audio_halo.apply_std5_normalization(out)
    return out, sr
