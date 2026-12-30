"""Shared streaming chunked Video and Audio VAE encoder with overlap-discard.

Streams PyAV video frames into bounded H3 ``17k + 5`` windows and chunks long stereo
audio waveforms into bounded 40 Hz overlap-discard windows so GPU Flatten and
imported-video encoding stay within host RAM and GPU VRAM budgets while responding
promptly to ComfyUI cancellation requests.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from fractions import Fraction
from typing import Callable, Iterator

import av
import numpy as np
import torch

from . import audio_halo, media, timing, vram_fit
from .interrupt import check_interrupted
from .timing import AUDIO_TICKS_PER_SECOND, FPS, GRID_STEP

CANCEL_CHECK_INTERVAL = 16
HALO_BLOCKS = 1  # 17 frames = 5 tokens outer discard halo per side
HALO_FRAMES = GRID_STEP * HALO_BLOCKS  # 17
HALO_TOKENS = 5 * HALO_BLOCKS  # 5
NONCAUSAL_BLEND_BLOCKS = 1  # 17 frames = 5 tokens inner linear-blend block for noncausal VAEs
NONCAUSAL_BLEND_TOKENS = 5 * NONCAUSAL_BLEND_BLOCKS  # 5
GRID_BASE = 5

_DEFAULT_FREE_VRAM_BYTES = 16 * 1024**3
# Cap per-chunk CPU float32 pixel buffer (~1.5 GiB) so 1080p/4K clips stay bounded in host RAM.
DEFAULT_MAX_CHUNK_CPU_BYTES = 1536 * 1024 * 1024
# Conservative fallback GPU activation estimates (bytes per pixel-frame) when vae.memory_used_encode is absent.
_FALLBACK_GPU_BYTES_PER_PX_FRAME_CAUSAL = 96
_FALLBACK_GPU_BYTES_PER_PX_FRAME_NONCAUSAL = 144


@dataclass(frozen=True)
class VideoEncodeChunk:
    """One H3 ``17m + 5`` video encode window and the interior token slice to keep/blend."""

    start_frame: int
    end_frame: int
    keep_token_start: int
    keep_token_end: int
    blend_in_tokens: int = 0
    blend_out_tokens: int = 0

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame

    @property
    def kept_tokens(self) -> int:
        return self.keep_token_end - self.keep_token_start


def _linear_blend_latents(prev_tail: torch.Tensor, cur: torch.Tensor, overlap: int) -> torch.Tensor:
    """Linearly blend ``prev_tail`` into the leading ``overlap`` tokens of ``cur`` along dim 2."""
    ov = min(int(overlap), int(prev_tail.shape[2]), int(cur.shape[2]))
    if ov <= 0:
        return cur
    w = torch.linspace(0.0, 1.0, ov, device=cur.device, dtype=cur.dtype).view(1, 1, ov, 1, 1)
    blended = prev_tail[:, :, -ov:].to(device=cur.device, dtype=cur.dtype) * (1.0 - w) + cur[:, :, :ov] * w
    if int(cur.shape[2]) == ov:
        return blended
    return torch.cat([blended, cur[:, :, ov:]], dim=2)


def _get_free_vram_bytes(device, *, vae=None) -> int:
    """Query reclaimable-aware free VRAM in bytes, reserving VAE weight headroom and falling back cleanly."""
    return vram_fit.vae_free_vram_bytes(device, vae=vae, default_bytes=_DEFAULT_FREE_VRAM_BYTES)


def detect_video_vae_variant(vae) -> str:
    """Detect whether ``vae`` wraps a ``noncausal``, ``causal``, or ``generic`` Video VAE.

    Mirrors ``continuous_decode.iter_video_vae_chunks`` while remaining safe for
    wrappers (such as ``CalibratedVAEWrapper``) and generic/mock VAEs.
    """
    fsm = getattr(vae, "first_stage_model", None)
    if fsm is None:
        return "generic"
    if bool(getattr(fsm, "noncausal", False)):
        return "noncausal"
    if getattr(fsm, "noncausal", None) is False or any(
        hasattr(fsm, attr)
        for attr in ("_decode_temporal_chunks", "tokens_chunk_size", "latents_mean", "latents_std")
    ):
        return "causal"
    return "generic"


def _estimate_encode_vram_bytes(vae, variant: str, frames: int, width: int, height: int) -> int:
    """Estimate GPU VRAM required to encode ``frames`` at ``width x height``."""
    per_px = (
        _FALLBACK_GPU_BYTES_PER_PX_FRAME_NONCAUSAL
        if variant == "noncausal"
        else _FALLBACK_GPU_BYTES_PER_PX_FRAME_CAUSAL
    )
    fallback_est = int(frames) * int(width) * int(height) * per_px

    dtype = getattr(vae, "vae_dtype", torch.float16)
    dtype_bytes = dtype.itemsize if isinstance(dtype, torch.dtype) else 2
    # Minimum sanity floor: input float32 pixel tensor + output 5D video latent tensor bytes.
    # Protects against 2D VAE.memory_used_encode implementations that only multiply shape[2] * shape[3].
    input_bytes = int(frames) * int(height) * int(width) * 3 * max(4, dtype_bytes)
    if int(frames) >= GRID_BASE and (int(frames) - GRID_BASE) % GRID_STEP == 0:
        out_tokens = timing.tokens_for_frames(int(frames))
    else:
        out_tokens = max(1, (int(frames) * 5 + GRID_STEP - 1) // GRID_STEP)
    output_bytes = 24 * out_tokens * max(1, int(height) // 16) * max(1, int(width) // 16) * max(2, dtype_bytes)
    min_sanity = input_bytes + output_bytes

    mem_fn = getattr(vae, "memory_used_encode", None)
    if callable(mem_fn):
        try:
            est = mem_fn((1, 3, int(frames), int(height), int(width)), dtype)
            if not isinstance(est, bool) and isinstance(est, (int, float)) and est > 0:
                floor = fallback_est if variant == "generic" else min_sanity
                return max(int(est), floor)
        except Exception:
            pass
    return fallback_est


def _select_max_chunk_blocks(
    vae,
    variant: str,
    total_blocks: int,
    width: int,
    height: int,
    *,
    max_chunk_frames: int | None = None,
    free_vram_bytes: int | None = None,
    max_chunk_cpu_bytes: int = DEFAULT_MAX_CHUNK_CPU_BYTES,
) -> int:
    """Choose the largest H3 17-frame block count per chunk fitting inside VRAM and CPU RAM budgets."""
    # Non-causal uses 2-block overlap per seam side (1 outer discard + 1 inner blend), requiring >= 4 blocks
    # (73 frames) so each window advances by at least 1 block (w_blocks - 3 >= 1).
    min_blocks = 4 if variant == "noncausal" else 2
    if max_chunk_frames is not None:
        requested = max(GRID_BASE, int(max_chunk_frames))
        req_blocks = max(0, (requested - GRID_BASE) // GRID_STEP)
        if total_blocks <= req_blocks:
            return total_blocks
        return max(min_blocks, req_blocks)

    if total_blocks <= 0:
        return 0

    device = getattr(vae, "device", None)
    free_vram = (
        int(free_vram_bytes)
        if (free_vram_bytes is not None and free_vram_bytes > 0)
        else _get_free_vram_bytes(device, vae=vae)
    )
    bytes_per_frame_cpu = max(1, int(width) * int(height) * 3 * 4)
    total_frames = GRID_STEP * total_blocks + GRID_BASE

    # Single-pass fast path: account for transient buf + chunk_tensor copy (2x) in host RAM.
    full_vram = _estimate_encode_vram_bytes(vae, variant, total_frames, width, height)
    full_cpu = total_frames * bytes_per_frame_cpu * 2
    if full_vram < int(0.85 * free_vram) and full_cpu <= int(max_chunk_cpu_bytes):
        return total_blocks

    # Multi-chunk path: choose largest block count >= min_blocks fitting inside 70% free VRAM and CPU budget.
    # Account for both chunk_tensor and sliding buf copy/halo (2x frame bytes) so peak host RAM stays bounded.
    vram_budget = int(0.70 * free_vram)
    cpu_budget = max(1, int(max_chunk_cpu_bytes))
    max_cpu_frames = max(GRID_BASE, cpu_budget // (2 * bytes_per_frame_cpu))
    max_cpu_blocks = max(min_blocks, (max_cpu_frames - GRID_BASE) // GRID_STEP)
    upper_blocks = min(total_blocks, max_cpu_blocks)

    best = min_blocks
    for cand in range(min_blocks, upper_blocks + 1):
        cand_frames = GRID_STEP * cand + GRID_BASE
        if _estimate_encode_vram_bytes(vae, variant, cand_frames, width, height) < vram_budget:
            best = cand
        else:
            break
    return best


def plan_video_encode_chunks(
    vae,
    grid_frames: int,
    width: int,
    height: int,
    *,
    max_chunk_frames: int | None = None,
    free_vram_bytes: int | None = None,
    max_chunk_cpu_bytes: int = DEFAULT_MAX_CHUNK_CPU_BYTES,
) -> tuple[str, list[VideoEncodeChunk]]:
    """Plan H3 ``17k + 5`` overlap-discard video encode chunks for ``grid_frames``.

    Returns ``(variant, chunks)`` where ``variant`` is ``"causal"``, ``"noncausal"``,
    or ``"generic"``, and ``sum(c.kept_tokens for c in chunks) == timing.tokens_for_frames(grid_frames)``.
    """
    total_tokens = timing.tokens_for_frames(int(grid_frames))
    total_blocks = (int(grid_frames) - GRID_BASE) // GRID_STEP
    variant = detect_video_vae_variant(vae)
    max_blocks = _select_max_chunk_blocks(
        vae,
        variant,
        total_blocks,
        width,
        height,
        max_chunk_frames=max_chunk_frames,
        free_vram_bytes=free_vram_bytes,
        max_chunk_cpu_bytes=max_chunk_cpu_bytes,
    )

    # Single-chunk fast path (zero overlap overhead).
    if total_blocks <= max_blocks:
        return variant, [
            VideoEncodeChunk(
                start_frame=0,
                end_frame=int(grid_frames),
                keep_token_start=0,
                keep_token_end=total_tokens,
            )
        ]

    chunks: list[VideoEncodeChunk] = []
    if variant == "noncausal":
        # Mirror continuous_decode._iter_noncausal_windowed: each seam discards 1 outer 5-token block
        # on both sides and linearly blends the adjacent inner 5-token block (3-block inter-window overlap).
        emit_block = 0
        while emit_block < total_blocks:
            is_first = emit_block == 0
            lead_discard = 0 if is_first else HALO_BLOCKS
            blend_in_blocks = 0 if is_first else NONCAUSAL_BLEND_BLOCKS
            start_block = emit_block - lead_discard
            if total_blocks - start_block <= max_blocks:
                end_frame = int(grid_frames)
                chunk_tokens = timing.tokens_for_frames(end_frame - start_block * GRID_STEP)
                chunks.append(
                    VideoEncodeChunk(
                        start_frame=start_block * GRID_STEP,
                        end_frame=end_frame,
                        keep_token_start=lead_discard * 5,
                        keep_token_end=chunk_tokens,
                        blend_in_tokens=blend_in_blocks * 5,
                        blend_out_tokens=0,
                    )
                )
                break

            end_block = start_block + max_blocks
            keep_end_block = end_block - (HALO_BLOCKS + NONCAUSAL_BLEND_BLOCKS)
            start_frame = start_block * GRID_STEP
            end_frame = end_block * GRID_STEP + GRID_BASE
            keep_start = lead_discard * 5
            keep_end = (keep_end_block - start_block) * 5
            chunks.append(
                VideoEncodeChunk(
                    start_frame=start_frame,
                    end_frame=end_frame,
                    keep_token_start=keep_start,
                    keep_token_end=keep_end,
                    blend_in_tokens=blend_in_blocks * 5,
                    blend_out_tokens=NONCAUSAL_BLEND_BLOCKS * 5,
                )
            )
            emit_block = keep_end_block

        return variant, chunks

    core_start = 0
    while core_start < total_blocks:
        lead_blocks = 0 if core_start == 0 else HALO_BLOCKS
        remaining = total_blocks - core_start
        if remaining <= max_blocks - lead_blocks:
            # Final chunk: no trailing halo needed; keep through the final +2 tail tokens.
            start_block = core_start - lead_blocks
            end_frame = int(grid_frames)
            chunk_tokens = timing.tokens_for_frames(end_frame - start_block * GRID_STEP)
            chunks.append(
                VideoEncodeChunk(
                    start_frame=start_block * GRID_STEP,
                    end_frame=end_frame,
                    keep_token_start=lead_blocks * 5,
                    keep_token_end=chunk_tokens,
                )
            )
            break

        avail_core = max(1, max_blocks - lead_blocks)
        core_end = min(total_blocks, core_start + avail_core)
        start_block = core_start - lead_blocks
        end_block = core_end
        start_frame = start_block * GRID_STEP
        end_frame = end_block * GRID_STEP + GRID_BASE
        keep_start = lead_blocks * 5
        keep_end = keep_start + (core_end - core_start) * 5
        chunks.append(
            VideoEncodeChunk(
                start_frame=start_frame,
                end_frame=end_frame,
                keep_token_start=keep_start,
                keep_token_end=keep_end,
            )
        )
        core_start = core_end

    return variant, chunks


def _iter_picked_rgb_frames(
    video_path: str,
    picks: list[int],
    width: int,
    height: int,
    src_space: str,
    *,
    check_cancel: Callable[[], None] | None = check_interrupted,
) -> Iterator[np.ndarray]:
    """Stream float32 ``[H, W, 3]`` RGB frames matching ``picks`` from ``video_path`` with cancel checks."""
    from . import color as color_mod

    if check_cancel is not None:
        check_cancel()

    pos = 0
    last_rgb: np.ndarray | None = None
    total_picks = len(picks)

    with av.open(video_path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            if check_cancel is not None and number % CANCEL_CHECK_INTERVAL == 0:
                check_cancel()
            if pos >= total_picks:
                break
            if number < picks[pos]:
                continue
            last_rgb = media._frame_to_rgb(frame, src_space, "sRGB", width, height, color_mod)
            while pos < total_picks and picks[pos] == number:
                yield last_rgb
                pos += 1

    while pos < total_picks and last_rgb is not None:
        if check_cancel is not None and pos % CANCEL_CHECK_INTERVAL == 0:
            check_cancel()
        yield last_rgb
        pos += 1


def _iter_with_prefix(
    prefix_frames: torch.Tensor,
    video_iter: Iterator[np.ndarray],
    width: int,
    height: int,
    *,
    check_cancel: Callable[[], None] | None = check_interrupted,
) -> Iterator[np.ndarray]:
    """Yield float32 ``[H, W, 3]`` frames from ``prefix_frames`` followed by ``video_iter``."""
    try:
        n_prefix = int(prefix_frames.shape[0])
        needs_resize = int(prefix_frames.shape[1]) != height or int(prefix_frames.shape[2]) != width
        for idx in range(n_prefix):
            if check_cancel is not None and idx % CANCEL_CHECK_INTERVAL == 0:
                check_cancel()
            frame_t = prefix_frames[idx].detach().float().cpu()
            if needs_resize:
                frame_t = (
                    torch.nn.functional.interpolate(
                        frame_t.permute(2, 0, 1).unsqueeze(0),
                        size=(height, width),
                        mode="bilinear",
                        align_corners=False,
                    )[0]
                    .permute(1, 2, 0)
                )
            yield frame_t.contiguous().numpy()
        yield from video_iter
    finally:
        close = getattr(video_iter, "close", None)
        if callable(close):
            close()


def encode_video_file(
    video_path: str,
    *,
    start_frame: int,
    frame_count: int,
    grid_frames: int,
    width: int,
    height: int,
    vae,
    prefix_frames: torch.Tensor | None = None,
    return_frames: bool = False,
    max_chunk_frames: int | None = None,
    free_vram_bytes: int | None = None,
    max_chunk_cpu_bytes: int = DEFAULT_MAX_CHUNK_CPU_BYTES,
    check_cancel: Callable[[], None] | None = check_interrupted,
    error_context: str = "imported clip window",
) -> tuple[torch.Tensor, torch.Tensor | None]:
    """Stream-decode ``[start_frame, start_frame + frame_count)`` padded to ``grid_frames`` and VAE-encode in chunks.

    When ``prefix_frames`` (``[N, H, W, 3]``) is supplied, those ``N`` frames are prepended ahead
    of the streamed video window (so ``grid_frames >= N + frame_count`` and tail padding covers
    ``grid_frames - (N + frame_count)``). Returns ``(video_latent, frames_or_none)`` where
    ``video_latent`` has exact shape ``(1, 24, timing.tokens_for_frames(grid_frames), H/16, W/16)``.
    When ``return_frames=True``, ``frames_or_none`` is float32 CPU ``[N + frame_count, H, W, 3]``;
    otherwise ``None`` so full-clip frames are never retained in memory.
    """
    if vae is None or not hasattr(vae, "encode"):
        raise ValueError("H3 Timeline: connect vae to encode video footage.")
    if not os.path.isfile(video_path):
        raise ValueError(f"H3 Timeline: video file {os.path.basename(video_path)!r} is missing.")

    start_frame = int(start_frame)
    frame_count = int(frame_count)
    grid_frames = int(grid_frames)
    width = int(width)
    height = int(height)
    if start_frame < 0 or frame_count <= 0:
        raise ValueError(f"H3 Timeline: invalid clip window [{start_frame}, +{frame_count}).")
    if width <= 0 or height <= 0:
        raise ValueError(f"H3 Timeline: invalid target dimensions {width}x{height}.")

    prefix_count = 0
    if prefix_frames is not None:
        if not isinstance(prefix_frames, torch.Tensor) or prefix_frames.ndim != 4 or int(prefix_frames.shape[-1]) != 3:
            raise ValueError(
                f"H3 Timeline: prefix_frames must be a 4D [N, H, W, 3] tensor, got {getattr(prefix_frames, 'shape', None)}."
            )
        prefix_count = int(prefix_frames.shape[0])

    total_unpadded = prefix_count + frame_count
    if grid_frames < total_unpadded:
        raise ValueError(
            f"H3 Timeline: grid_frames ({grid_frames}) must be >= prefix + frame_count ({total_unpadded})."
        )

    expected_tokens = timing.tokens_for_frames(grid_frames)
    if check_cancel is not None:
        check_cancel()

    _, _, _, _, src_rate, src_space = media._signature(video_path)
    src_count = media._source_frames(video_path, 0, None)
    picks, _ = media._picks(0, src_count, src_rate, Fraction(FPS), Fraction(0))
    if not picks:
        raise ValueError(f"H3 Timeline: {os.path.basename(video_path)} has no decodable frames.")

    need_len = start_frame + frame_count
    if len(picks) < need_len:
        picks = picks + picks[-1:] * (need_len - len(picks))
    window_picks = picks[start_frame : start_frame + frame_count]
    if grid_frames > total_unpadded:
        padded_picks = window_picks + window_picks[-1:] * (grid_frames - total_unpadded)
    else:
        padded_picks = window_picks

    cal_wrapper = None
    encode_vae = vae
    if type(vae).__name__ == "CalibratedVAEWrapper" and hasattr(vae, "_vae"):
        cal_wrapper = vae
        while encode_vae is not None and type(encode_vae).__name__ == "CalibratedVAEWrapper" and hasattr(encode_vae, "_vae"):
            encode_vae = encode_vae._vae

    _, chunks = plan_video_encode_chunks(
        encode_vae,
        grid_frames,
        width,
        height,
        max_chunk_frames=max_chunk_frames,
        free_vram_bytes=free_vram_bytes,
        max_chunk_cpu_bytes=max_chunk_cpu_bytes,
    )

    video_iter = _iter_picked_rgb_frames(
        video_path,
        padded_picks,
        width,
        height,
        src_space,
        check_cancel=check_cancel,
    )
    frame_iter: Iterator[np.ndarray] = (
        _iter_with_prefix(prefix_frames, video_iter, width, height, check_cancel=check_cancel)
        if (prefix_frames is not None and prefix_count > 0)
        else video_iter
    )

    buf: list[np.ndarray] = []
    buf_start = 0
    collected_frames: list[np.ndarray] | None = [] if return_frames else None
    latent_parts: list[torch.Tensor] = []
    overlap_tail: torch.Tensor | None = None

    try:
        for chunk_idx, chunk in enumerate(chunks):
            while buf_start + len(buf) < chunk.end_frame:
                try:
                    rgb = next(frame_iter)
                except StopIteration:
                    break
                global_idx = buf_start + len(buf)
                buf.append(rgb)
                if collected_frames is not None and global_idx < total_unpadded:
                    collected_frames.append(rgb)
            rgb = None

            if buf_start + len(buf) < chunk.end_frame:
                raise ValueError(
                    f"H3 Timeline: decoded {buf_start + len(buf)} frames for window "
                    f"[{start_frame}, +{frame_count}) from {os.path.basename(video_path)}."
                )

            drop = chunk.start_frame - buf_start
            if drop > 0:
                del buf[:drop]
                buf_start = chunk.start_frame

            if check_cancel is not None:
                check_cancel()

            chunk_len = chunk.frame_count
            chunk_tensor = torch.empty((chunk_len, height, width, 3), dtype=torch.float32)
            for i in range(chunk_len):
                chunk_tensor[i].copy_(torch.from_numpy(buf[i]))

            # Immediately prune buf down to the next chunk's overlap halo BEFORE vae.encode()
            # so peak host RAM during encode stays bounded to chunk_tensor + remaining overlap halo.
            if chunk_idx + 1 < len(chunks):
                next_drop = chunks[chunk_idx + 1].start_frame - buf_start
                if next_drop > 0:
                    del buf[:next_drop]
                    buf_start += next_drop
            else:
                buf.clear()

            with torch.no_grad():
                z_chunk = encode_vae.encode(chunk_tensor)
            del chunk_tensor

            if z_chunk.ndim == 4:
                z_chunk = z_chunk.unsqueeze(0)
            z_chunk = z_chunk[:1]
            chunk_expected_tokens = timing.tokens_for_frames(chunk_len)
            if z_chunk.ndim != 5 or z_chunk.shape[1] != 24 or z_chunk.shape[2] != chunk_expected_tokens:
                raise ValueError(
                    f"H3 Timeline: VAE encoded {error_context} as {tuple(z_chunk.shape)}, "
                    f"expected (1, 24, {chunk_expected_tokens}, H/16, W/16)."
                )

            z_kept = z_chunk[:, :, chunk.keep_token_start : chunk.keep_token_end]
            if chunk.blend_in_tokens > 0 and overlap_tail is not None:
                z_kept = _linear_blend_latents(overlap_tail, z_kept, chunk.blend_in_tokens)
                overlap_tail = None
            if chunk.blend_out_tokens > 0:
                overlap_tail = z_chunk[
                    :, :, chunk.keep_token_end : chunk.keep_token_end + chunk.blend_out_tokens
                ].contiguous()
            latent_parts.append(z_kept.contiguous() if len(chunks) > 1 else z_kept)
            del z_chunk
    finally:
        close = getattr(frame_iter, "close", None)
        if callable(close):
            close()

    video_latent = latent_parts[0] if len(latent_parts) == 1 else torch.cat(latent_parts, dim=2)
    if video_latent.ndim != 5 or video_latent.shape[1] != 24 or video_latent.shape[2] != expected_tokens:
        raise ValueError(
            f"H3 Timeline: VAE encoded {error_context} as {tuple(video_latent.shape)}, "
            f"expected (1, 24, {expected_tokens}, H/16, W/16)."
        )

    if cal_wrapper is not None and float(getattr(cal_wrapper, "strength", 0.0)) > 0.0:
        if check_cancel is not None:
            check_cancel()
        if hasattr(cal_wrapper, "calibrate") and callable(cal_wrapper.calibrate):
            video_latent = cal_wrapper.calibrate(video_latent)
        elif getattr(cal_wrapper, "_calibrator", None) is not None:
            with torch.no_grad():
                video_latent = cal_wrapper._calibrator(
                    video_latent,
                    abs_offset=int(getattr(cal_wrapper, "abs_offset", 0)),
                    strength=float(cal_wrapper.strength),
                )

    frames_out: torch.Tensor | None = None
    if collected_frames is not None:
        if len(collected_frames) != total_unpadded:
            raise ValueError(
                f"H3 Timeline: decoded {len(collected_frames)} frames for window "
                f"[{start_frame}, +{frame_count}) from {os.path.basename(video_path)}."
            )
        frames_out = torch.from_numpy(np.stack(collected_frames, axis=0)).float()

    return video_latent, frames_out


def _resolve_encode_sample_rate(audio_vae) -> int:
    for attr in ("audio_sample_rate", "audio_sample_rate_output", "sample_rate"):
        raw = getattr(audio_vae, attr, None)
        if raw:
            return int(raw)
    fsm = getattr(audio_vae, "first_stage_model", None)
    if fsm is not None:
        for attr in ("sample_rate", "output_sample_rate"):
            raw = getattr(fsm, attr, None)
            if raw:
                return int(raw)
    return 32000


def _resolve_encode_hop(audio_vae, vae_sr: int) -> int:
    """Resolve samples-per-latent-tick for Audio VAE encoding.

    Prefers explicit encoder attributes (``downscale_ratio`` / ``downsample_ratio`` /
    ``encode_hop_length``) and only falls back to decode ``upscale_ratio`` when encoder input
    and decoder output sample rates match, preventing sample-offset drift on asymmetric Audio
    VAEs (e.g. 32 kHz in / 44.1 kHz out).
    """
    for attr in ("downscale_ratio", "downsample_ratio", "encode_hop_length"):
        raw = getattr(audio_vae, attr, None)
        if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
            return raw
    fsm = getattr(audio_vae, "first_stage_model", None)
    if fsm is not None:
        for attr in ("downscale_ratio", "downsample_ratio", "encode_hop_length"):
            raw = getattr(fsm, attr, None)
            if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
                return raw
    if int(vae_sr) == audio_halo._resolve_sample_rate(audio_vae):
        return audio_halo._resolve_hop(audio_vae, int(vae_sr))
    return max(1, round(int(vae_sr) / AUDIO_TICKS_PER_SECOND))


def _resample_audio(wave: torch.Tensor, src_sr: int, dst_sr: int, *, check_cancel=None) -> torch.Tensor:
    if src_sr == dst_sr or wave.shape[0] == 0 or wave.shape[1] == 0:
        return wave
    try:
        import comfy.audio

        return comfy.audio.resample(wave, int(src_sr), int(dst_sr))
    except ImportError:
        n_out = max(1, round(int(wave.shape[1]) * int(dst_sr) / int(src_sr)))
        if wave.shape[1] <= 1 or n_out <= 1:
            return wave[:, :1].repeat(1, n_out)
        return audio_halo._sinc_resample(wave, n_out, check_cancel=check_cancel)


def encode_audio_chunked(
    audio_vae,
    waveform: torch.Tensor,
    src_sample_rate: int,
    grid_frames: int,
    *,
    core_ticks: int = audio_halo.DEFAULT_CORE_TICKS,
    halo_ticks: int = audio_halo.DEFAULT_HALO_TICKS,
    check_cancel: Callable[[], None] | None = check_interrupted,
    align: str = "start",
) -> torch.Tensor:
    """Encode a stereo waveform to exact ``(1, 32, 2, ticks_for_frames(grid_frames))`` via overlap-discard chunking.

    Mirrors ``audio_halo.decode_audio_halo`` at 40 Hz (``DEFAULT_CORE_TICKS = 256``,
    ``DEFAULT_HALO_TICKS = 40``) so long waveforms do not spike Audio VAE VRAM and
    cancel requests abort cleanly between chunks.

    When ``align == "end"``, slices the trailing ``want_samples`` samples and left-pads
    short waveforms or short latent outputs so real audio stays anchored at the right seam.
    """
    if audio_vae is None or not hasattr(audio_vae, "encode"):
        raise ValueError("H3 Timeline: connect audio_vae to encode audio.")
    if isinstance(core_ticks, bool) or not isinstance(core_ticks, int) or core_ticks < 1:
        raise ValueError(f"H3 Timeline: core_ticks must be an integer >= 1, got {core_ticks!r}")
    if isinstance(halo_ticks, bool) or not isinstance(halo_ticks, int) or halo_ticks < 0:
        raise ValueError(f"H3 Timeline: halo_ticks must be an integer >= 0, got {halo_ticks!r}")
    if align not in ("start", "end"):
        raise ValueError(f"H3 Timeline: align must be 'start' or 'end', got {align!r}")
    if isinstance(grid_frames, bool):
        raise ValueError(f"H3 Timeline: grid_frames must be an integer >= 1, got {grid_frames!r}")

    expected_ticks = timing.ticks_for_frames(int(grid_frames))
    if expected_ticks < 1:
        raise ValueError(
            f"H3 Timeline: grid_frames must produce at least 1 audio tick, got {grid_frames!r} ({expected_ticks} ticks)"
        )
    if check_cancel is not None:
        check_cancel()

    vae_sr = _resolve_encode_sample_rate(audio_vae)
    hop = _resolve_encode_hop(audio_vae, vae_sr)
    want_samples = expected_ticks * hop

    w = waveform.detach().float().cpu()
    if w.ndim == 1:
        w = w.unsqueeze(0)
    if w.shape[0] == 0:
        w = torch.zeros((2, want_samples), dtype=torch.float32)
    else:
        if int(src_sample_rate) != vae_sr and w.shape[1] > 0:
            w = _resample_audio(w, int(src_sample_rate), vae_sr, check_cancel=check_cancel)
        w = w[:2] if w.shape[0] >= 2 else w.repeat(2, 1)
        if w.shape[1] < want_samples:
            pad = want_samples - w.shape[1]
            w = torch.nn.functional.pad(w, (pad, 0) if align == "end" else (0, pad))
        elif w.shape[1] > want_samples:
            w = w[:, -want_samples:] if align == "end" else w[:, :want_samples]

    # Single-chunk fast path: zero overlap overhead.
    if expected_ticks <= core_ticks:
        if check_cancel is not None:
            check_cancel()
        with torch.no_grad():
            audio_latent = audio_vae.encode(w.unsqueeze(0).movedim(1, -1))[:1]
        if audio_latent.shape[-1] < expected_ticks:
            pad = expected_ticks - audio_latent.shape[-1]
            audio_latent = torch.nn.functional.pad(audio_latent, (pad, 0) if align == "end" else (0, pad))
        elif audio_latent.shape[-1] > expected_ticks:
            audio_latent = audio_latent[..., -expected_ticks:] if align == "end" else audio_latent[..., :expected_ticks]
        return audio_latent

    # Multi-chunk overlap-discard path at 40 Hz ticks.
    parts: list[torch.Tensor] = []
    c0 = 0
    with torch.no_grad():
        while c0 < expected_ticks:
            if check_cancel is not None:
                check_cancel()
            c1 = min(expected_ticks, c0 + core_ticks)
            s0 = max(0, c0 - halo_ticks)
            s1 = min(expected_ticks, c1 + halo_ticks)
            samp0 = s0 * hop
            samp1 = s1 * hop
            chunk_w = w[:, samp0 : min(w.shape[1], samp1)]
            need_samples = (s1 - s0) * hop
            if chunk_w.shape[1] < need_samples:
                chunk_w = torch.nn.functional.pad(chunk_w, (0, need_samples - chunk_w.shape[1]))

            z_chunk = audio_vae.encode(chunk_w.unsqueeze(0).movedim(1, -1))[:1]
            drop_left = c0 - s0
            keep_ticks = c1 - c0
            core_z = z_chunk[..., drop_left : drop_left + keep_ticks]
            if core_z.shape[-1] < keep_ticks and not (align == "end" and c1 == expected_ticks):
                core_z = torch.nn.functional.pad(core_z, (0, keep_ticks - core_z.shape[-1]))
            parts.append(core_z.contiguous())
            del chunk_w, z_chunk
            c0 = c1

    audio_latent = torch.cat(parts, dim=-1)
    if audio_latent.shape[-1] < expected_ticks:
        pad = expected_ticks - audio_latent.shape[-1]
        audio_latent = torch.nn.functional.pad(audio_latent, (pad, 0) if align == "end" else (0, pad))
    elif audio_latent.shape[-1] > expected_ticks:
        audio_latent = audio_latent[..., -expected_ticks:] if align == "end" else audio_latent[..., :expected_ticks]
    return audio_latent
