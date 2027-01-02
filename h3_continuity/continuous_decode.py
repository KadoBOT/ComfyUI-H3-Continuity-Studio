"""Streaming scene-aware continuous latent master export and context-warmed single-clip AV decode.

Streaming temporal chunk decoding, adaptive audio latent stitching, and Halo audio continuation
follow public ideas from ComfyUI-MiniMaxH3-PrefixStream (MIT) and sfumato-ai/tela (MIT).
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import math
import os
import re
import threading
from dataclasses import dataclass
from typing import Any, Callable, Iterator

import av
import numpy as np
import torch

import comfy.model_management
from comfy_api.latest import io, ui
from comfy_api.latest._input_impl.video_types import set_video_color_properties

from . import audio_halo, continuity_resolution, cut_transitions, delivery, disk_cache, latents, media, store, subtitles, timeline as rules, timing, vae_streaming_fusion, validation, vram_fit
from .interrupt import check_interrupted
from .nodes import CATEGORY, SegmentType, sequence_read_lock, sequences_root

_LOGGER = logging.getLogger(__name__)
_CANCEL_CHECK_INTERVAL = 16

EXPORT_AUDIO_NORMALIZE_MODES = ("raw", "film_std5")
CONTEXT_VIDEO_OUTPUT_MODES = ("full_clip", "new_frames_only")
_SUFFIX_SAFE_RE = re.compile(r"[^A-Za-z0-9_-]+")
_RESERVED_OUTPUT_SUFFIXES = frozenset({"_full", "_draft", "_preview", "_partial"})


@dataclass
class SceneRun:
    """One contiguous same-scene chain of saved segments sharing latent geometry and lineage."""

    entries: list[dict]
    leading_skip_frames: int
    played_frames: int
    split_reason: str | None = None


def _sanitize_suffix(suffix: str) -> str:
    cleaned = _SUFFIX_SAFE_RE.sub("", str(suffix or ""))
    if not cleaned:
        return "_continuous"
    normalized = cleaned if cleaned.startswith(("_", "-")) else "_" + cleaned
    if normalized.lower() in _RESERVED_OUTPUT_SUFFIXES:
        raise ValueError(
            f"H3 Export Continuous Latent: output_suffix {suffix!r} is reserved for Studio's own exports "
            f"({', '.join(sorted(_RESERVED_OUTPUT_SUFFIXES))}); choose another suffix such as '_continuous'."
        )
    return normalized


def _linear_blend_frames(a: torch.Tensor, b: torch.Tensor, overlap: int) -> torch.Tensor:
    """Linearly blend last `overlap` frames of `a` (`[F1, H, W, 3]`) into first `overlap` frames of `b`."""
    ov = min(int(overlap), int(a.shape[0]), int(b.shape[0]))
    if ov <= 0:
        return b
    w = torch.linspace(0.0, 1.0, ov, device=b.device, dtype=b.dtype).view(ov, 1, 1, 1)
    blended = a[-ov:] * (1.0 - w) + b[:ov] * w
    return torch.cat([blended, b[ov:]], dim=0)


def partition_scenes(entries: list[dict], *, folder: str | None = None) -> list[SceneRun]:
    """Partition ordered saved segment entries into contiguous same-scene runs at cuts, lineage breaks, or res jumps."""
    if not entries:
        raise ValueError("H3 Export Continuous Latent: no segments to export.")

    for entry in entries:
        if entry.get("has_latents") is False or (folder is not None and not store.has_segment_latents(folder, entry)):
            idx = entry.get("index", "?")
            raise ValueError(
                f"H3 Export Continuous Latent: segment {idx} has no native H3 latents (imported clip). "
                "Use Studio's standard full-video export or select a native segment range via first_segment/last_segment."
            )

    groups: list[tuple[list[dict], str | None]] = []
    for entry in entries:
        if not groups:
            groups.append(([entry], None))
            continue
        prev = groups[-1][0][-1]
        ctx = int(entry.get("context_frames") or 0)
        prev_ctx = int(prev.get("context_frames") or 0)
        prev_played = store.played_frames(prev)
        prev_full_new = int(prev.get("frames") or 0) - prev_ctx

        lineage_break = bool(
            entry.get("carried_from")
            and prev.get("created")
            and not store.matches_lineage(prev, entry["carried_from"])
        )
        res_break = (
            entry.get("latent_width") is not None
            and prev.get("latent_width") is not None
            and (entry.get("latent_width"), entry.get("latent_height"))
            != (prev.get("latent_width"), prev.get("latent_height"))
        )
        trim_break = prev_played != prev_full_new

        if ctx <= 0 or lineage_break or res_break or trim_break:
            split_reason = (
                f"Note: segment {prev.get('index')} dropped generated frames "
                f"({prev_played} played of {prev_full_new} new), so continuing segment {entry.get('index')} "
                "started a new scene run with zero-latency audio de-click."
                if (ctx > 0 and not lineage_break and not res_break and trim_break)
                else None
            )
            groups.append(([entry], split_reason))
        else:
            groups[-1][0].append(entry)

    runs: list[SceneRun] = []
    for group, split_reason in groups:
        leading_skip = int(group[0].get("context_frames") or 0)
        total_played = sum(store.played_frames(e) for e in group)
        runs.append(
            SceneRun(
                entries=group,
                leading_skip_frames=leading_skip,
                played_frames=total_played,
                split_reason=split_reason,
            )
        )
    return runs


def _iter_temporal_stream(
    vae,
    fsm,
    z: torch.Tensor,
    *,
    check_cancel: Callable[[], None] | None = None,
) -> Iterator[torch.Tensor]:
    """Path A: chunk-by-chunk temporal decode mirroring `MiniMaxH3VideoVAE.decode_temporal` in O(1) RAM."""
    if check_cancel is not None:
        check_cancel()
    device = getattr(vae, "device", z.device)
    dtype = getattr(vae, "vae_dtype", z.dtype)
    z_len = int(z.shape[2])
    total_frames = int(fsm.decode_output_shape(z.shape)[2])

    chunk_tokens = int(fsm.tokens_chunk_size)
    overlap_tokens = int(fsm.token_overlap)
    probe_t = min(z_len, chunk_tokens + overlap_tokens)
    chunk_shape = (1, int(z.shape[1]), probe_t, int(z.shape[3]), int(z.shape[4]))
    _prepare_vae_decode(vae, chunk_shape, dtype)

    latents_mean = fsm.latents_mean.view(1, -1, 1, 1, 1).to(device=device, dtype=dtype)
    latents_std = fsm.latents_std.view(1, -1, 1, 1, 1).to(device=device, dtype=dtype)

    with comfy.model_management.cuda_device_context(device), torch.no_grad():
        if z_len == 1:
            if check_cancel is not None:
                check_cancel()
            z1 = z[:1].to(device=device, dtype=dtype) * latents_std + latents_mean
            if getattr(fsm, "still_frame", None) is not None:
                dec = fsm._adaptive_decode(z1, slice(fsm.still_frame, fsm.still_frame + 1))
            else:
                first = slice(fsm.frame_pre_padding, fsm.frame_pre_padding + 1)
                dec = fsm._adaptive_decode(z1.repeat(1, 1, chunk_tokens, 1, 1), first)
            part = fsm._finalize_pixels(dec)[0, :3].permute(1, 2, 3, 0).detach().float().cpu().contiguous()
            yield part[:total_frames]
            return

        chunk_dec = chunk_tokens * int(fsm.vae_ratio_t)
        split_count = int(getattr(fsm, "token_drop", 0) > 0) + 1
        pad_tokens, num_chunks = fsm._decode_temporal_chunks(z_len)
        padded_len = z_len + pad_tokens

        dec_overlap = None
        emitted = 0

        def _finalize_chunk(raw_part: torch.Tensor) -> torch.Tensor | None:
            nonlocal emitted
            remaining = total_frames - emitted
            if remaining <= 0 or raw_part.shape[2] <= 0:
                return None
            px = fsm._finalize_pixels(raw_part)
            take = min(int(px.shape[2]), remaining)
            if take <= 0:
                return None
            emitted += take
            return px[0, :3, :take].permute(1, 2, 3, 0).detach().float().cpu().contiguous()

        for i in range(num_chunks):
            if check_cancel is not None:
                check_cancel()
            t0 = i * chunk_tokens
            t1 = min(padded_len, t0 + chunk_tokens + overlap_tokens)
            if t1 <= z_len:
                clip_z = z[:1, :, t0:t1]
            else:
                real_part = z[:1, :, min(t0, z_len) : z_len]
                need_pad = t1 - max(t0, z_len)
                tail = z[:1, :, -1:].repeat(1, 1, need_pad, 1, 1)
                clip_z = torch.cat([real_part, tail], dim=2) if real_part.shape[2] > 0 else tail

            clip_z = clip_z.to(device=device, dtype=dtype) * latents_std + latents_mean
            clip_dec = fsm._adaptive_decode(clip_z)

            for j in range(split_count):
                f0 = j * chunk_dec
                f1 = min(f0 + chunk_dec, int(clip_dec.shape[2]))
                clip_dec_chunk = clip_dec[:, :, f0:f1][:, :, fsm.frame_pre_padding :]
                if j == 0:
                    if dec_overlap is not None:
                        clip_dec_chunk = fsm.blend(dec_overlap, clip_dec_chunk, fsm.frame_overlap, dim=-3)
                        dec_overlap = None
                    out_chunk = _finalize_chunk(clip_dec_chunk)
                    if out_chunk is not None:
                        yield out_chunk
                else:
                    dec_overlap = clip_dec_chunk.contiguous()

            if i == num_chunks - 1 and dec_overlap is not None:
                out_chunk = _finalize_chunk(dec_overlap)
                dec_overlap = None
                if out_chunk is not None:
                    yield out_chunk

            del clip_dec, clip_z


def _iter_noncausal_stream(
    vae,
    fsm,
    z: torch.Tensor,
    est_vram: int | None,
    *,
    check_cancel: Callable[[], None] | None = None,
) -> Iterator[torch.Tensor]:
    """Path B1: stream blocks directly out of `NonCausalViT3DDecoder.iter_decode` without full-scene RAM buffer."""
    if check_cancel is not None:
        check_cancel()
    device = getattr(vae, "device", z.device)
    dtype = getattr(vae, "vae_dtype", z.dtype)
    _prepare_vae_decode(vae, tuple(z.shape), dtype, memory_required=est_vram)

    latents_mean = fsm.latents_mean.view(1, -1, 1, 1, 1).to(device=device, dtype=dtype)
    latents_std = fsm.latents_std.view(1, -1, 1, 1, 1).to(device=device, dtype=dtype)

    with comfy.model_management.cuda_device_context(device), torch.no_grad():
        if check_cancel is not None:
            check_cancel()
        still = z.shape[2] == 1
        z_in = z[:1].to(device=device, dtype=dtype) * latents_std + latents_mean
        if still:
            z_in = z_in.repeat(1, 1, int(fsm.decoder.block), 1, 1)
        dec_iter = fsm.decoder.iter_decode(fsm.post_quant_conv(z_in))
        try:
            for _f0, part in dec_iter:
                if check_cancel is not None:
                    check_cancel()
                px = fsm._finalize_pixels(part[:, :, :1] if still else part)
                yield px[0, :3].permute(1, 2, 3, 0).detach().float().cpu().contiguous()
                if still:
                    break
        finally:
            close = getattr(dec_iter, "close", None)
            if callable(close):
                close()


def _iter_noncausal_windowed(
    vae,
    fsm,
    z: torch.Tensor,
    w_blocks: int,
    block: int,
    *,
    check_cancel: Callable[[], None] | None = None,
) -> Iterator[torch.Tensor]:
    """Path B2: VRAM-bounded 3-block (15-token) overlapping super-windows for oversized `Sol-H3-VAE` scenes.

    Each non-final window discards its noisy outer trailing 5-token block (17 frames) and holds its penultimate
    5-token block (17 frames) as `overlap_tail`; the next window (starting 15 tokens earlier) discards its noisy
    outer leading 5-token block and linearly blends its interior second 5-token block against `overlap_tail`.
    """
    if check_cancel is not None:
        check_cancel()
    device = getattr(vae, "device", z.device)
    dtype = getattr(vae, "vae_dtype", z.dtype)
    z_len = int(z.shape[2])
    w_tokens = w_blocks * block
    step_tokens = (w_blocks - 3) * block

    windows: list[tuple[int, int]] = []
    t0 = 0
    while t0 + w_tokens < z_len:
        windows.append((t0, t0 + w_tokens))
        t0 += step_tokens
    windows.append((t0, z_len))

    latents_mean = fsm.latents_mean.view(1, -1, 1, 1, 1).to(device=device, dtype=dtype)
    latents_std = fsm.latents_std.view(1, -1, 1, 1, 1).to(device=device, dtype=dtype)
    overlap_tail: torch.Tensor | None = None

    with comfy.model_management.cuda_device_context(device), torch.no_grad():
        for w_idx, (a, b) in enumerate(windows):
            if check_cancel is not None:
                check_cancel()
            is_first = w_idx == 0
            is_last = w_idx == len(windows) - 1
            sub = z[:1, :, a:b]
            _prepare_vae_decode(vae, tuple(sub.shape), dtype)
            sub_denorm = sub.to(device=device, dtype=dtype) * latents_std + latents_mean

            # Stream blocks immediately with a 2-block sliding queue so CPU RAM stays O(1) (~2 blocks).
            pending: list[torch.Tensor] = []
            blk_idx = 0
            dec_iter = fsm.decoder.iter_decode(fsm.post_quant_conv(sub_denorm))
            try:
                for _f0, part in dec_iter:
                    if check_cancel is not None:
                        check_cancel()
                    px = fsm._finalize_pixels(part)[0, :3].permute(1, 2, 3, 0).detach().float().cpu().contiguous()
                    if not is_first and blk_idx == 0:
                        blk_idx += 1
                        continue
                    if not is_first and blk_idx == 1 and overlap_tail is not None:
                        px = vae_streaming_fusion.hann_crossfade_frames(overlap_tail, px, int(px.shape[0]))
                        overlap_tail = None
                    if is_last:
                        yield px
                    else:
                        pending.append(px)
                        if len(pending) > 2:
                            yield pending.pop(0)
                    blk_idx += 1
            finally:
                close = getattr(dec_iter, "close", None)
                if callable(close):
                    close()
            del sub_denorm

            if not is_last:
                # Hold penultimate block (pending[0]), discard noisy outer trailing block (pending[-1]).
                overlap_tail = pending[0] if len(pending) >= 2 else None
                pending.clear()


def _iter_temporal_stream_with_prepend(
    vae,
    fsm,
    z: torch.Tensor,
    prepend_latent: torch.Tensor | None,
    halo_frames: int,
    *,
    check_cancel: Callable[[], None] | None = None,
) -> Iterator[torch.Tensor]:
    """Wrap `_iter_temporal_stream` with optional Phase-0 `5*k`-token causal prepend warm-up."""
    z_core = z[:1]
    core_tokens = int(z_core.shape[2])
    if (
        prepend_latent is None
        or core_tokens <= 1
        or halo_frames <= 0
        or not isinstance(prepend_latent, torch.Tensor)
        or prepend_latent.ndim != 5
        or tuple(prepend_latent.shape[3:]) != tuple(z_core.shape[3:])
        or int(prepend_latent.shape[1]) != int(z_core.shape[1])
        or int(prepend_latent.shape[2]) < 5
    ):
        yield from _iter_temporal_stream(vae, fsm, z_core, check_cancel=check_cancel)
        return

    halo_blocks = max(1, (int(halo_frames) + timing.GRID_STEP - 1) // timing.GRID_STEP)
    pre_blocks = min(halo_blocks, int(prepend_latent.shape[2]) // 5)
    if pre_blocks <= 0:
        yield from _iter_temporal_stream(vae, fsm, z_core, check_cancel=check_cancel)
        return

    pre_tok = 5 * pre_blocks
    pre_frames = timing.GRID_STEP * pre_blocks
    target_frames = timing.frames_for_tokens(core_tokens)
    want_end = pre_frames + target_frames
    z_full = torch.cat([prepend_latent[:1, :, -pre_tok:].to(device=z_core.device, dtype=z_core.dtype), z_core], dim=2)

    cursor = 0
    for chunk in _iter_temporal_stream(vae, fsm, z_full, check_cancel=check_cancel):
        c0 = cursor
        c1 = c0 + int(chunk.shape[0])
        cursor = c1
        lo = max(c0, pre_frames)
        hi = min(c1, want_end)
        if hi > lo:
            yield chunk[lo - c0 : hi - c0].contiguous()


def _iter_generic_vae_chunked(
    vae,
    z: torch.Tensor,
    *,
    check_cancel: Callable[[], None] | None = None,
) -> Iterator[torch.Tensor]:
    """Path C: generic `vae.decode` fallback sliding 12-token (39-frame) windows with 5-frame overlap blend."""
    if check_cancel is not None:
        check_cancel()
    z_len = int(z.shape[2])
    window_tokens = 12
    step_tokens = 10
    overlap_frames = 5

    with torch.no_grad():
        if z_len <= window_tokens:
            if check_cancel is not None:
                check_cancel()
            px = vae.decode(z[:1])
            px = px.reshape(-1, *px.shape[-3:])[..., :3].detach().float().cpu().contiguous()
            yield px
            return

        dec_overlap: torch.Tensor | None = None
        t0 = 0
        while t0 < z_len:
            if check_cancel is not None:
                check_cancel()
            t1 = min(z_len, t0 + window_tokens)
            is_last = t1 >= z_len
            px = vae.decode(z[:1, :, t0:t1])
            px = px.reshape(-1, *px.shape[-3:])[..., :3].detach().float().cpu().contiguous()
            if dec_overlap is not None:
                px = _linear_blend_frames(dec_overlap, px, overlap_frames)
                dec_overlap = None
            if is_last:
                yield px
                break
            dec_overlap = px[-overlap_frames:].clone()
            yield px[:-overlap_frames]
            t0 += step_tokens


_DEFAULT_FREE_VRAM_BYTES = 16 * 1024**3


def _vae_vram_deduction_bytes(vae, device) -> int:
    """Return `(vae_in_reclaimable + vae_still_to_load)` bytes to deduct from `effective_free_vram`."""
    return vram_fit.vae_vram_deduction_bytes(vae, device)


def _prepare_vae_decode(
    vae,
    shape: tuple[int, ...],
    dtype,
    *,
    memory_required: int | None = None,
) -> None:
    """Load/prepare `vae` on GPU for decoding `shape`, falling back to `load_models_gpu` when needed."""
    est: int | None
    if memory_required is not None:
        est = int(memory_required)
    else:
        mem_fn = getattr(vae, "memory_used_decode", None)
        est = int(mem_fn(shape, dtype)) if callable(mem_fn) else None

    prepare = getattr(vae, "prepare_decode", None)
    if callable(prepare):
        prepare(shape, memory_required=est)
        return

    patcher = getattr(vae, "patcher", None)
    if patcher is None:
        return
    load_models_gpu = getattr(comfy.model_management, "load_models_gpu", None)
    if callable(load_models_gpu):
        load_models_gpu([patcher], memory_required=max(0, int(est)) if est is not None else 0)


def _get_free_vram_bytes(device, *, vae=None) -> int:
    """Query reclaimable-aware free VRAM in bytes, reserving VAE weight headroom and falling back cleanly."""
    return vram_fit.vae_free_vram_bytes(device, vae=vae, default_bytes=_DEFAULT_FREE_VRAM_BYTES)


def iter_video_vae_chunks(
    vae,
    video_latent: torch.Tensor,
    *,
    vae_streaming: str = "auto",
    chunk_frames: int = vae_streaming_fusion.DEFAULT_VAE_CHUNK_FRAMES,
    halo_frames: int = vae_streaming_fusion.DEFAULT_VAE_HALO_FRAMES,
    overlap_frames: int = vae_streaming_fusion.DEFAULT_VAE_OVERLAP_FRAMES,
    prepend_latent: torch.Tensor | None = None,
    check_cancel: Callable[[], None] | None = None,
) -> tuple[str, Iterator[torch.Tensor]]:
    """Return `(decoder_mode, chunk_iterator)` streaming float32 CPU `[F_chunk, H, W, 3]` frames in O(1) RAM/VRAM."""
    if vae is None:
        raise ValueError("H3 Continuous Decode: vae is required.")
    if vae_streaming not in vae_streaming_fusion.VAE_STREAMING_MODES:
        raise ValueError(
            f"H3 Continuous Decode: vae_streaming must be one of {vae_streaming_fusion.VAE_STREAMING_MODES}, got {vae_streaming!r}."
        )
    if check_cancel is not None:
        check_cancel()
    z = video_latent[:1]
    fsm = getattr(vae, "first_stage_model", None)

    if vae_streaming == "off" and hasattr(vae, "decode"):
        return (
            "vae_single_pass",
            vae_streaming_fusion.iter_causal_vae_overlap_add(
                vae,
                z,
                chunk_frames=int(chunk_frames),
                halo_frames=int(halo_frames),
                overlap_frames=int(overlap_frames),
                streaming_mode="off",
                prepend_latent=prepend_latent,
                check_cancel=check_cancel,
            ),
        )

    if vae_streaming == "overlap_add" and hasattr(vae, "decode"):
        return (
            "vae_overlap_add",
            vae_streaming_fusion.iter_causal_vae_overlap_add(
                vae,
                z,
                chunk_frames=int(chunk_frames),
                halo_frames=int(halo_frames),
                overlap_frames=int(overlap_frames),
                streaming_mode="overlap_add",
                prepend_latent=prepend_latent,
                check_cancel=check_cancel,
            ),
        )

    if (
        fsm is not None
        and not getattr(fsm, "noncausal", False)
        and all(
            hasattr(fsm, attr)
            for attr in ("_decode_temporal_chunks", "_adaptive_decode", "blend", "_finalize_pixels", "latents_mean", "latents_std", "decode_output_shape")
        )
    ):
        return (
            "temporal_stream",
            _iter_temporal_stream_with_prepend(vae, fsm, z, prepend_latent, int(halo_frames), check_cancel=check_cancel),
        )

    if (
        fsm is not None
        and getattr(fsm, "noncausal", False)
        and hasattr(getattr(fsm, "decoder", None), "iter_decode")
        and hasattr(fsm, "post_quant_conv")
        and hasattr(fsm, "_finalize_pixels")
    ):
        device = getattr(vae, "device", z.device)
        dtype = getattr(vae, "vae_dtype", z.dtype)
        block = int(getattr(fsm.decoder, "block", 5))
        free_vram = _get_free_vram_bytes(device, vae=vae)
        mem_fn = getattr(vae, "memory_used_decode", None)
        est: int | None = int(mem_fn(z.shape, dtype)) if callable(mem_fn) else None
        if est is None or est < int(0.85 * free_vram) or int(z.shape[2]) <= 4 * block:
            return "noncausal_stream", _iter_noncausal_stream(vae, fsm, z, est, check_cancel=check_cancel)
        # Choose largest block-aligned super-window W_blocks >= 4 fitting inside 0.70 * free_vram
        budget = int(0.70 * free_vram)
        max_blocks = max(4, (int(z.shape[2]) - 1) // block)
        w_blocks = 4
        for cand in range(4, max_blocks + 1):
            cand_est = int(mem_fn((1, int(z.shape[1]), cand * block, int(z.shape[3]), int(z.shape[4])), dtype))
            if cand_est < budget:
                w_blocks = cand
            else:
                break
        return "noncausal_windowed", _iter_noncausal_windowed(vae, fsm, z, w_blocks, block, check_cancel=check_cancel)

    if not hasattr(vae, "decode"):
        raise ValueError("H3 Continuous Decode: vae must expose decode().")
    return (
        "vae_chunked",
        vae_streaming_fusion.iter_causal_vae_overlap_add(
            vae,
            z,
            chunk_frames=int(chunk_frames),
            halo_frames=int(halo_frames),
            overlap_frames=int(overlap_frames),
            streaming_mode="auto",
            prepend_latent=prepend_latent,
            check_cancel=check_cancel,
        ),
    )


def _mux_audio_chunked(
    container,
    stream,
    waveform: torch.Tensor,
    sample_rate: int,
    *,
    check_cancel: Callable[[], None] | None = None,
) -> None:
    """Mux `[C, S]` float32 CPU audio in 1-second frames so AAC encoding stays O(1) memory."""
    arr = np.ascontiguousarray(waveform.float().cpu().numpy())
    channels, total = arr.shape[0], arr.shape[1]
    layout = media._layout(channels)
    pts = 0
    step = max(1, int(sample_rate))
    for s0 in range(0, total, step):
        if check_cancel is not None:
            check_cancel()
        chunk = np.ascontiguousarray(arr[:, s0 : min(total, s0 + step)])
        frame = av.AudioFrame.from_ndarray(chunk, format="fltp", layout=layout)
        frame.sample_rate = int(sample_rate)
        frame.pts = pts
        pts += chunk.shape[1]
        container.mux(stream.encode(frame))
    if check_cancel is not None:
        check_cancel()
    container.mux(stream.encode(None))


def _entry_join_mode(
    entry: dict,
    *,
    parsed_timeline=None,
    box_by_id: dict[str, Any] | None = None,
) -> str:
    """Resolve `"new_scene"` vs `"cut"` / `"continue"` for a manifest segment entry."""
    tl_meta = entry.get("timeline") if isinstance(entry, dict) else None
    if parsed_timeline is not None and getattr(parsed_timeline, "boxes", None):
        box = None
        box_id = tl_meta.get("box") if isinstance(tl_meta, dict) else None
        if isinstance(box_id, str) and box_by_id is not None and box_id in box_by_id:
            box = box_by_id[box_id]
        elif "index" in entry:
            raw_idx = int(entry["index"]) - 1
            if 0 <= raw_idx < len(parsed_timeline.boxes):
                box = parsed_timeline.boxes[raw_idx]
        if box is not None:
            if bool(getattr(box, "new_scene", False)):
                return "new_scene"
            return "cut" if bool(getattr(box, "cut", False)) else "continue"
    if isinstance(entry, dict):
        if entry.get("new_scene") or (isinstance(tl_meta, dict) and tl_meta.get("new_scene")):
            return "new_scene"
        raw_join = entry.get("join") or (tl_meta.get("join") if isinstance(tl_meta, dict) else None)
        if isinstance(raw_join, str) and raw_join.strip().lower() == "new_scene":
            return "new_scene"
    return "cut"


def _assemble_fallback_audio(
    folder: str,
    entries: list[dict],
    *,
    loop_trim: bool,
    scene_start_indices: set[int] | None = None,
    parsed_timeline=None,
    room_tone_matching: bool = True,
) -> tuple[torch.Tensor, int] | None:
    """Reuse saved segment waveforms via `media.assemble_entry_audio` when `audio_vae` is not connected."""
    box_by_id = (
        {box.id: box for box in parsed_timeline.boxes}
        if (parsed_timeline is not None and getattr(parsed_timeline, "boxes", None))
        else None
    )
    items = []
    joins = []
    for idx, entry in enumerate(entries):
        sr = entry.get("audio_sample_rate")
        wave = store.load_waveform(folder, entry) if sr else None
        played = store.played_frames(entry)
        count = played - 1 if (loop_trim and idx == len(entries) - 1 and played > 1) else played
        continues_prev = (
            idx > 0
            and int(entry.get("context_frames") or 0) > 0
            and not (scene_start_indices is not None and entry.get("index") in scene_start_indices)
        )
        items.append((entry, 0, count, played, wave, sr, False, continues_prev))
        joins.append(_entry_join_mode(entry, parsed_timeline=parsed_timeline, box_by_id=box_by_id))
    return media.assemble_entry_audio(
        items,
        loop_wrap=loop_trim,
        joins=joins,
        room_tone_matching=room_tone_matching,
    )


_NON_LATENT_CONSTRUCT_KEYS = (
    ("bridges", "bridges"),
    ("replacements", "replacements"),
    ("layers", "layers"),
    ("patches", "patches"),
    ("reference_audio", "reference_audio"),
)


def _normalize_auto(value):
    if value is None:
        return None
    if isinstance(value, str) and value.strip().lower() in ("", "auto"):
        return None
    return value


def _parse_optional_timeline(timeline_input):
    """Parse an optional timeline JSON string, dict, or Timeline object."""
    if timeline_input is None:
        return None
    if isinstance(timeline_input, rules.Timeline):
        return timeline_input
    if isinstance(timeline_input, dict):
        if not timeline_input:
            return None
        return rules.parse(json.dumps(timeline_input))
    if isinstance(timeline_input, str):
        if not timeline_input.strip():
            return None
        return rules.parse(timeline_input)
    raise ValueError("H3 Export Continuous Latent: timeline must be a JSON string or object.")


def _selected_box_span(parsed, entries: list[dict]) -> tuple[list[int], set[str], tuple[float, float] | None]:
    """Map selected manifest entries to timeline box indices, box IDs, and time span in seconds."""
    if not parsed or not parsed.boxes:
        return [], set(), None
    box_index_by_id = {box.id: i for i, box in enumerate(parsed.boxes)}
    selected_indices: list[int] = []
    selected_ids: set[str] = set()
    for entry in entries:
        tl_meta = entry.get("timeline")
        box_id = tl_meta.get("box") if isinstance(tl_meta, dict) else None
        if isinstance(box_id, str) and box_id in box_index_by_id:
            idx = box_index_by_id[box_id]
        else:
            raw_idx = int(entry["index"]) - 1
            if 0 <= raw_idx < len(parsed.boxes):
                idx = raw_idx
            else:
                continue
        if idx not in selected_indices:
            selected_indices.append(idx)
            selected_ids.add(parsed.boxes[idx].id)

    if not selected_indices:
        return selected_indices, selected_ids, None

    if parsed.placements:
        starts = [parsed.placements[bid]["start"] for bid in selected_ids if bid in parsed.placements]
        ends = [parsed.placements[bid]["end"] for bid in selected_ids if bid in parsed.placements]
        if starts and ends:
            return selected_indices, selected_ids, (timing.seconds(min(starts)), timing.seconds(max(ends)))

    cursor = 0
    min_frame = None
    max_frame = None
    selected_set = set(selected_indices)
    for i in range(len(parsed.boxes)):
        dur = rules.visible_frames(parsed, i)
        if i in selected_set:
            if min_frame is None or cursor < min_frame:
                min_frame = cursor
            if max_frame is None or cursor + dur > max_frame:
                max_frame = cursor + dur
        cursor += dur
    if min_frame is not None and max_frame is not None:
        return selected_indices, selected_ids, (timing.seconds(min_frame), timing.seconds(max_frame))
    return selected_indices, selected_ids, None


def _overlaps_time_range(start_sec: float, duration_sec: float, time_range: tuple[float, float] | None) -> bool:
    if time_range is None:
        return True
    range_start, range_end = time_range
    end_sec = start_sec + max(0.0, duration_sec)
    return start_sec < range_end and end_sec > range_start


def _timeline_non_latent_constructs(parsed, entries: list[dict]) -> list[str]:
    """Detect non-latent timeline edits active within the selected segment range."""
    if parsed is None:
        return []
    selected_indices, selected_ids, time_range = _selected_box_span(parsed, entries)
    found: list[str] = []

    def add(label: str):
        if label not in found:
            found.append(label)

    if any(
        isinstance(b, dict) and b.get("bypass") is not True and b.get("before") in selected_ids
        for b in (parsed.bridges or ())
    ):
        add("bridges")

    if any(
        isinstance(r, dict) and r.get("bypass") is not True and r.get("before") in selected_ids
        for r in (parsed.replacements or ())
    ):
        add("replacements")

    if any(
        (parsed.layers and parsed.layers.get(bid)) or (parsed.switches and parsed.switches.get(bid))
        for bid in selected_ids
    ):
        add("layers")

    if any(
        i < len(parsed.patches)
        and any(isinstance(p, dict) and p.get("bypass") is not True for p in (parsed.patches[i] or ()))
        for i in selected_indices
    ):
        add("patches")

    if any(
        cut_transitions.is_active(tr) and tr.get("before") in selected_ids
        for tr in (parsed.cut_transitions or ())
    ):
        add("cut_transitions")

    if any(
        i < len(parsed.trim_in) and int(parsed.trim_in[i] or 0) > 0
        for i in selected_indices
    ):
        add("trim_in")

    if any(
        i < len(parsed.trim_out) and parsed.trim_out[i] is not None
        for i in selected_indices
    ):
        add("trim_out")

    if any(
        i < len(parsed.freeze) and parsed.freeze[i] is not None
        for i in selected_indices
    ):
        add("freeze")

    if any(
        abs(rules.clip_speed(parsed, i) - rules.DEFAULT_CLIP_SPEED) > 1e-6
        for i in selected_indices
    ):
        add("speed")

    if any(
        rules.clip_reverse(parsed, i)
        for i in selected_indices
    ):
        add("reverse")

    if any(
        rules.clip_disabled(parsed, i)
        for i in selected_indices
    ):
        add("disabled")

    if any(
        i < len(parsed.source_take) and bool(parsed.source_take[i])
        for i in selected_indices
    ):
        add("source_take")

    if any(
        i < len(parsed.audio_source_take) and bool(parsed.audio_source_take[i])
        for i in selected_indices
    ):
        add("audio_source_take")

    if isinstance(parsed.tracks, list):
        video_tracks = [t for t in parsed.tracks if isinstance(t, dict) and t.get("type") == "video"]
        selected_placements = [parsed.placements[bid] for bid in selected_ids if bid in parsed.placements]
        selected_tracks = {p["track"] for p in selected_placements}
        has_track_gap = False
        if len(selected_tracks) == 1 and selected_placements:
            ordered = sorted(selected_placements, key=lambda p: p["start"])
            if (0 in selected_indices and ordered[0]["start"] > 0) or any(
                nxt["start"] != cur["end"] for cur, nxt in zip(ordered, ordered[1:])
            ):
                has_track_gap = True
        if len(video_tracks) > 1 or len(selected_tracks) > 1 or has_track_gap:
            add("tracks")

    if any(
        isinstance(sw, dict) and (sw.get("from") in selected_ids or sw.get("to") in selected_ids)
        for sw in (parsed.overlap_switches or ())
    ):
        add("overlap_switches")

    if any(
        isinstance(clip, dict)
        and clip.get("in_full_video") is True
        and _overlaps_time_range(float(clip.get("start") or 0.0), float(clip.get("duration") or 0.0), time_range)
        for clip in (parsed.audio_clips or ())
    ):
        add("audio_clips")

    has_timed_text = False
    if isinstance(parsed.timed_text, dict) and parsed.timed_text.get("enabled") is True:
        if _overlaps_time_range(
            float(parsed.timed_text.get("start") or 0.0),
            float(parsed.timed_text.get("duration") or 0.0),
            time_range,
        ):
            has_timed_text = True
    if not has_timed_text:
        for lane in (parsed.text_lanes or ()):
            att = lane.get("attachment") if isinstance(lane, dict) else None
            if isinstance(att, dict) and att.get("enabled") is True:
                if _overlaps_time_range(
                    float(att.get("start") or 0.0),
                    float(att.get("duration") or 0.0),
                    time_range,
                ):
                    has_timed_text = True
                    break
    if has_timed_text:
        add("timed_text")

    if any(
        i < len(parsed.imported) and bool(parsed.imported[i])
        for i in selected_indices
    ):
        add("imported")

    return found


def _non_latent_constructs(
    manifest: dict,
    *,
    parsed_timeline=None,
    entries: list[dict] | None = None,
) -> list[str]:
    found = [label for key, label in _NON_LATENT_CONSTRUCT_KEYS if manifest.get(key)]
    if parsed_timeline is not None:
        for label in _timeline_non_latent_constructs(parsed_timeline, entries or []):
            if label not in found:
                found.append(label)
    return found


_SUBTITLE_TIMING_EDITS = frozenset({
    "bridges",
    "trim_in",
    "trim_out",
    "freeze",
    "speed",
    "reverse",
    "disabled",
    "tracks",
    "overlap_switches",
})


def _entry_box_id(
    parsed_timeline,
    entry: dict,
    box_index_by_id: dict[str, int] | None = None,
) -> str | None:
    """Resolve a manifest segment entry to its timeline box ID."""
    if parsed_timeline is None or not getattr(parsed_timeline, "boxes", None):
        return None
    tl_meta = entry.get("timeline")
    box_id = tl_meta.get("box") if isinstance(tl_meta, dict) else None
    if isinstance(box_id, str):
        if box_index_by_id is None:
            if any(b.id == box_id for b in parsed_timeline.boxes):
                return box_id
        elif box_id in box_index_by_id:
            return box_id
    if "index" in entry:
        raw_idx = int(entry["index"]) - 1
        if 0 <= raw_idx < len(parsed_timeline.boxes):
            return parsed_timeline.boxes[raw_idx].id
    return None


def _build_continuous_subtitle_clock(
    parsed_timeline,
    by_index: dict[int, dict],
    first_segment: int,
    scene_windows: list[tuple[int, SceneRun, int, int, bool]],
    full_movie_frames: int,
) -> dict[str, Any]:
    """Build a 0-based raw segment frame clock for subtitle burn-in and sidecar export."""
    boxes = getattr(parsed_timeline, "boxes", None) or () if parsed_timeline is not None else ()
    preceding_frames = 0
    for idx in range(1, first_segment):
        if idx in by_index:
            preceding_frames += int(store.played_frames(by_index[idx]))
        elif idx - 1 < len(boxes):
            preceding_frames += int(rules.played_frames(parsed_timeline, idx - 1))
    box_index_by_id = (
        {box.id: i for i, box in enumerate(parsed_timeline.boxes)}
        if (parsed_timeline is not None and getattr(parsed_timeline, "boxes", None))
        else {}
    )
    raw_placements: list[dict[str, Any]] = []
    for _s_idx, scene, sc_start, sc_end, _is_last in scene_windows:
        cursor = int(sc_start)
        for entry in scene.entries:
            played = int(store.played_frames(entry))
            seg_start = cursor
            seg_end = min(int(sc_end), seg_start + played)
            vis = max(0, seg_end - seg_start)
            cursor = seg_end
            box_id = _entry_box_id(parsed_timeline, entry, box_index_by_id)
            if box_id is not None and vis > 0:
                raw_placements.append({
                    "id": box_id,
                    "track": None,
                    "start": seg_start,
                    "end": seg_end,
                    "trim_in": 0,
                    "trim_out": vis,
                    "base_start": seg_start,
                    "played": played,
                    "visible": vis,
                    "speed": 1.0,
                    "reverse": False,
                    "disabled": False,
                })
    return {
        "box_placements": raw_placements,
        "timeline_offset_frames": int(preceding_frames),
        "duration_frames": int(full_movie_frames),
    }


def _subtitle_raw_clock_note(
    parsed_timeline,
    by_index: dict[int, dict],
    last_segment: int,
    spec: dict[str, Any],
) -> str | None:
    """Return a transparency note when ignored timeline timing edits affect raw-frame subtitle projection."""
    if parsed_timeline is None or not (spec.get("burn_in_captions") or spec.get("export_subtitles")):
        return None
    boxes = getattr(parsed_timeline, "boxes", None) or ()
    scope_entries: list[dict] = []
    for idx in range(1, last_segment + 1):
        if idx in by_index:
            scope_entries.append(by_index[idx])
        elif idx - 1 < len(boxes):
            scope_entries.append({"index": idx})
    timing_edits = [
        c for c in _timeline_non_latent_constructs(parsed_timeline, scope_entries)
        if c in _SUBTITLE_TIMING_EDITS
    ]
    if not timing_edits:
        return None
    return (
        "Note: subtitle/caption timing projected onto raw decoded segment frames "
        f"(ignoring timeline timing edits: {', '.join(timing_edits)})."
    )


def _collect_transparency_notes(
    manifest: dict,
    entries: list[dict],
    scenes: list[SceneRun] | None = None,
    *,
    parsed_timeline=None,
) -> list[str]:
    notes: list[str] = []
    if scenes:
        for scene in scenes:
            if scene.split_reason:
                notes.append(scene.split_reason)
    post_processed = []
    for entry in entries:
        v = entry.get("video")
        if not isinstance(v, dict):
            continue
        lw, lh = entry.get("latent_width"), entry.get("latent_height")
        if (
            abs(float(v.get("fps") or 24.0) - 24.0) > 1e-3
            or (v.get("color_space") and v.get("color_space") != "sRGB")
            or (lw and abs(int(v.get("width") or lw) - int(lw)) > 1)
            or (lh and abs(int(v.get("height") or lh) - int(lh)) > 1)
        ):
            post_processed.append(str(entry.get("index")))
    if post_processed:
        notes.append(
            f"Note: continuous latent export decodes native 24 fps sRGB H3 latents "
            f"(bypassing post-processing on segment(s) {', '.join(post_processed)}). "
            "Use Studio's standard full-video export to preserve upscaling, interpolation, or HDR."
        )
    non_latent_constructs = _non_latent_constructs(
        manifest,
        parsed_timeline=parsed_timeline,
        entries=entries,
    )
    retimed_constructs = [c for c in non_latent_constructs if c in ("speed", "reverse")]
    if retimed_constructs:
        notes.append(
            f"Warning: timeline retiming edits ({', '.join(retimed_constructs)}) are ignored by raw latent decoding "
            "and would export raw 1.0x forward frames. Explicitly confirm raw 1.0x latent export "
            "(allow_ignored_edits=True) or use Studio's standard pixel export to preserve clip speed/reverse."
        )
    if non_latent_constructs:
        notes.append(
            f"Note: exported raw saved segment latents directly (ignoring {', '.join(non_latent_constructs)}; "
            "flatten clips first or use Studio's standard export to include pixel layers/bridges/patches/tracks)."
        )
    return notes


def _build_delivery_params(
    *,
    profile: str | None = None,
    codec: str | None = None,
    container: str | None = None,
    crf: int | None = None,
    video_bitrate: int | None = None,
    audio_format: str | None = None,
    audio_bitrate: int | None = None,
    audio_routing: str | None = None,
    generated_gain_db: float | None = None,
    soundtrack_gain_db: float | None = None,
    audio_clip_protection: bool | None = None,
    room_tone_matching: bool | None = None,
    loudness_preset: str | None = None,
    loudness_target_lufs: float | None = None,
    export_stems: bool | None = None,
    stem_format: str | None = None,
    export_subtitles: bool | None = None,
    subtitle_format: str | None = None,
    subtitle_source: str | None = None,
    subtitle_include_speakers: bool | None = None,
    burn_in_captions: bool | None = None,
    in_frame: int | None = None,
    out_frame: int | None = None,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "profile": _normalize_auto(profile),
        "codec": _normalize_auto(codec),
        "container": _normalize_auto(container),
        "crf": crf,
        "video_bitrate": video_bitrate,
        "audio_format": _normalize_auto(audio_format),
        "audio_bitrate": audio_bitrate,
    }
    if audio_routing is not None:
        params["audio_routing"] = audio_routing
    if generated_gain_db is not None:
        params["generated_gain_db"] = generated_gain_db
    if soundtrack_gain_db is not None:
        params["soundtrack_gain_db"] = soundtrack_gain_db
    if audio_clip_protection is not None:
        params["audio_clip_protection"] = audio_clip_protection
    if room_tone_matching is not None:
        params["room_tone_matching"] = room_tone_matching
    if loudness_preset is not None:
        params["loudness_preset"] = loudness_preset
    if loudness_target_lufs is not None:
        params["loudness_target_lufs"] = loudness_target_lufs
    if export_stems is not None:
        params["export_stems"] = export_stems
    if stem_format is not None:
        params["stem_format"] = stem_format
    if export_subtitles is not None:
        params["export_subtitles"] = export_subtitles
    if subtitle_format is not None:
        params["subtitle_format"] = subtitle_format
    if subtitle_source is not None:
        params["subtitle_source"] = subtitle_source
    if subtitle_include_speakers is not None:
        params["subtitle_include_speakers"] = subtitle_include_speakers
    if burn_in_captions is not None:
        params["burn_in_captions"] = burn_in_captions
    if in_frame is not None:
        params["in_frame"] = in_frame
    if out_frame is not None:
        params["out_frame"] = out_frame
    return params


def _node_delivery_params(
    *,
    profile: Any = "auto",
    codec: Any = "auto",
    container: Any = "auto",
    crf: Any = 16,
    video_bitrate: Any = 0,
    audio_format: Any = "auto",
    audio_bitrate: Any = 0,
    audio_routing: Any = "replace",
    generated_gain_db: Any = 0.0,
    soundtrack_gain_db: Any = 0.0,
    audio_clip_protection: Any = True,
    loudness_preset: Any = "off",
    loudness_target_lufs: Any = 0.0,
    export_stems: Any = False,
    stem_format: Any = "wav",
    export_subtitles: Any = False,
    subtitle_format: Any = "srt",
    subtitle_source: Any = "both",
    subtitle_include_speakers: Any = False,
    burn_in_captions: Any = False,
    in_frame: Any = -1,
    out_frame: Any = -1,
) -> dict[str, Any]:
    """Convert ComfyUI node widget values (with sentinel defaults) into resolve_delivery_spec params."""
    norm_vbr = None if (video_bitrate is None or (not isinstance(video_bitrate, bool) and video_bitrate == 0)) else video_bitrate
    norm_abr = None if (audio_bitrate is None or (not isinstance(audio_bitrate, bool) and audio_bitrate == 0)) else audio_bitrate
    norm_lufs = (
        None
        if (loudness_target_lufs is None or (not isinstance(loudness_target_lufs, bool) and float(loudness_target_lufs) == 0.0))
        else loudness_target_lufs
    )
    norm_in = None if (in_frame is None or (not isinstance(in_frame, bool) and in_frame == -1)) else in_frame
    norm_out = None if (out_frame is None or (not isinstance(out_frame, bool) and out_frame == -1)) else out_frame
    return _build_delivery_params(
        profile=profile,
        codec=codec,
        container=container,
        crf=crf,
        video_bitrate=norm_vbr,
        audio_format=audio_format,
        audio_bitrate=norm_abr,
        audio_routing=audio_routing,
        generated_gain_db=generated_gain_db,
        soundtrack_gain_db=soundtrack_gain_db,
        audio_clip_protection=audio_clip_protection,
        loudness_preset=loudness_preset,
        loudness_target_lufs=norm_lufs,
        export_stems=export_stems,
        stem_format=stem_format,
        export_subtitles=export_subtitles,
        subtitle_format=subtitle_format,
        subtitle_source=subtitle_source,
        subtitle_include_speakers=subtitle_include_speakers,
        burn_in_captions=burn_in_captions,
        in_frame=norm_in,
        out_frame=norm_out,
    )


def preflight_continuous_export(
    folder: str,
    name: str,
    *,
    first_segment: int = 1,
    last_segment: int = 0,
    output_suffix: str = "_continuous",
    timeline: str | dict | rules.Timeline | None = None,
    profile: str | None = None,
    codec: str | None = None,
    container: str | None = None,
    crf: int | None = None,
    video_bitrate: int | None = None,
    audio_format: str | None = None,
    audio_bitrate: int | None = None,
    audio_routing: str | None = None,
    generated_gain_db: float | None = None,
    soundtrack_gain_db: float | None = None,
    audio_clip_protection: bool | None = None,
    room_tone_matching: bool | None = None,
    loudness_preset: str | None = None,
    loudness_target_lufs: float | None = None,
    export_stems: bool | None = None,
    stem_format: str | None = None,
    export_subtitles: bool | None = None,
    subtitle_format: str | None = None,
    subtitle_source: str | None = None,
    subtitle_include_speakers: bool | None = None,
    burn_in_captions: bool | None = None,
    in_frame: int | None = None,
    out_frame: int | None = None,
) -> dict:
    """Read-only pre-flight validation for Studio Continuous Export without loading VAEs or writing files."""
    safe_suffix = _sanitize_suffix(output_suffix)
    try:
        spec = delivery.resolve_delivery_spec(
            _build_delivery_params(
                profile=profile,
                codec=codec,
                container=container,
                crf=crf,
                video_bitrate=video_bitrate,
                audio_format=audio_format,
                audio_bitrate=audio_bitrate,
                audio_routing=audio_routing,
                generated_gain_db=generated_gain_db,
                soundtrack_gain_db=soundtrack_gain_db,
                audio_clip_protection=audio_clip_protection,
                room_tone_matching=room_tone_matching,
                loudness_preset=loudness_preset,
                loudness_target_lufs=loudness_target_lufs,
                export_stems=export_stems,
                stem_format=stem_format,
                export_subtitles=export_subtitles,
                subtitle_format=subtitle_format,
                subtitle_source=subtitle_source,
                subtitle_include_speakers=subtitle_include_speakers,
                burn_in_captions=burn_in_captions,
                in_frame=in_frame,
                out_frame=out_frame,
            ),
            default_crf=16,
            check_available=True,
        )
    except (ValueError, TypeError) as err:
        return {
            "ok": True,
            "eligible": False,
            "name": name,
            "reason": str(err),
            "scenes": [],
            "warnings": [],
            "notes": [],
            "has_warnings": False,
        }

    try:
        parsed_timeline = _parse_optional_timeline(timeline)
    except ValueError as err:
        return {
            "ok": True,
            "eligible": False,
            "name": name,
            "reason": str(err),
            "scenes": [],
            "warnings": [],
            "notes": [],
            "has_warnings": False,
        }

    with sequence_read_lock(folder):
        manifest = copy.deepcopy(store.load_manifest(folder))

    by_index = {int(e["index"]): e for e in manifest.get("segments", []) if "index" in e}
    if not by_index:
        return {
            "ok": True,
            "eligible": False,
            "name": name,
            "reason": f"Sequence '{name}' has no saved segments.",
            "scenes": [],
            "warnings": [],
            "notes": [],
            "has_warnings": False,
        }

    first = int(first_segment)
    last = int(last_segment) or max(by_index)
    if first < 1 or last < first:
        return {
            "ok": True,
            "eligible": False,
            "name": name,
            "reason": f"Invalid segment range {first}..{last}.",
            "scenes": [],
            "warnings": [],
            "notes": [],
            "has_warnings": False,
        }

    missing = [idx for idx in range(first, last + 1) if idx not in by_index]
    if missing:
        return {
            "ok": True,
            "eligible": False,
            "name": name,
            "reason": f"Missing segment(s) {', '.join(map(str, missing))} in range {first}..{last}.",
            "scenes": [],
            "warnings": [],
            "notes": [],
            "has_warnings": False,
        }

    entries = [by_index[idx] for idx in range(first, last + 1)]
    try:
        scenes = partition_scenes(entries, folder=folder)
    except ValueError as err:
        return {
            "ok": True,
            "eligible": False,
            "name": name,
            "reason": str(err),
            "scenes": [],
            "warnings": [],
            "notes": [],
            "has_warnings": False,
        }

    warnings = _non_latent_constructs(
        manifest,
        parsed_timeline=parsed_timeline,
        entries=entries,
    )
    notes = _collect_transparency_notes(
        manifest,
        entries,
        scenes=scenes,
        parsed_timeline=parsed_timeline,
    )
    subtitle_clock_note = _subtitle_raw_clock_note(parsed_timeline, by_index, last, spec)
    if subtitle_clock_note:
        notes.append(subtitle_clock_note)
    full_total_frames = sum(scene.played_frames for scene in scenes)
    range_in = spec.get("in_frame")
    range_out = spec.get("out_frame")
    has_range = range_in is not None and range_out is not None
    if has_range:
        if range_in >= full_total_frames:
            return {
                "ok": True,
                "eligible": False,
                "name": name,
                "reason": (
                    f"H3 Export Continuous Latent: requested range [{range_in}, {range_out}) "
                    f"starts at or beyond sequence length ({full_total_frames} frames)."
                ),
                "scenes": [],
                "warnings": warnings,
                "notes": notes,
                "has_warnings": bool(warnings),
            }
        effective_out = min(range_out, full_total_frames)
        total_frames = effective_out - range_in
    else:
        effective_out = None
        total_frames = full_total_frames
    scene_list = []
    scene_cursor = 0
    for scene in scenes:
        sc_start = scene_cursor
        sc_end = sc_start + int(scene.played_frames)
        scene_cursor = sc_end
        if has_range:
            ov_start = max(sc_start, range_in)
            ov_end = min(sc_end, effective_out)
            if ov_end <= ov_start:
                continue
            sc_played = ov_end - ov_start
            sc_skip = int(scene.leading_skip_frames) + (ov_start - sc_start)
        else:
            sc_played = int(scene.played_frames)
            sc_skip = int(scene.leading_skip_frames)
        scene_list.append({
            "first": int(scene.entries[0]["index"]),
            "last": int(scene.entries[-1]["index"]),
            "segments": [int(e["index"]) for e in scene.entries],
            "played_frames": int(sc_played),
            "leading_skip_frames": int(sc_skip),
            **({"split_reason": scene.split_reason} if scene.split_reason else {}),
        })
    result = {
        "ok": True,
        "eligible": True,
        "name": name,
        "output_suffix": safe_suffix,
        "output_filename": f"{name}{safe_suffix}{spec['extension']}",
        "first_segment": first,
        "last_segment": last,
        "segment_count": len(entries),
        "total_frames": int(total_frames),
        "seconds": round(timing.seconds(total_frames), 2),
        "scenes": scene_list,
        "warnings": warnings,
        "notes": notes,
        "has_warnings": bool(warnings),
        "delivery": spec,
    }
    if has_range:
        result["in_frame"] = int(range_in)
        result["out_frame"] = int(effective_out)
    return result


def export_continuous_latent(
    folder: str,
    name: str,
    vae,
    *,
    audio_vae=None,
    crf: int = 16,
    codec: str | None = None,
    profile: str | None = None,
    audio_normalize: str = "raw",
    first_segment: int = 1,
    last_segment: int = 0,
    output_suffix: str = "_continuous",
    audio_core_ticks: int = audio_halo.DEFAULT_CORE_TICKS,
    audio_halo_ticks: int = audio_halo.DEFAULT_HALO_TICKS,
    loop_trim: bool = False,
    vae_streaming: str = "auto",
    vae_chunk_frames: int = vae_streaming_fusion.DEFAULT_VAE_CHUNK_FRAMES,
    vae_halo_frames: int = vae_streaming_fusion.DEFAULT_VAE_HALO_FRAMES,
    vae_overlap_frames: int = vae_streaming_fusion.DEFAULT_VAE_OVERLAP_FRAMES,
    seam_continuity: float = vae_streaming_fusion.DEFAULT_SEAM_CONTINUITY,
    container: str | None = None,
    video_bitrate: int | None = None,
    audio_format: str | None = None,
    audio_bitrate: int | None = None,
    audio_routing: str = "replace",
    generated_gain_db: float = 0.0,
    soundtrack_gain_db: float = 0.0,
    audio_clip_protection: bool = True,
    room_tone_matching: bool = True,
    loudness_preset: str = "off",
    loudness_target_lufs: float | None = None,
    export_stems: bool = False,
    stem_format: str = "wav",
    export_subtitles: bool = False,
    subtitle_format: str = "srt",
    subtitle_source: str = "both",
    subtitle_include_speakers: bool = False,
    burn_in_captions: bool = False,
    in_frame: int | None = None,
    out_frame: int | None = None,
    timeline: str | dict | rules.Timeline | None = None,
    allow_ignored_edits: bool = False,
    vae_calibrator_strength: float = 0.0,
    artifacts: dict[str, Any] | None = None,
    check_cancel: Callable[[], None] | None = None,
) -> tuple[str, str]:
    """Stream scene-partitioned stitched H3 latents directly to a PyAV container in bounded RAM/VRAM."""
    if (isinstance(vae_calibrator_strength, bool)
            or not isinstance(vae_calibrator_strength, (int, float))
            or not math.isfinite(float(vae_calibrator_strength))
            or not 0.0 <= float(vae_calibrator_strength) <= 1.0):
        raise ValueError(
            f"H3 Export Continuous Latent: vae_calibrator_strength must be a finite number from 0.0 to 1.0, got {vae_calibrator_strength!r}."
        )
    cal_strength = float(vae_calibrator_strength)
    if cal_strength > 0.0:
        _LOGGER.warning(
            "H3 Export Continuous Latent: vae_calibrator_strength=%.2f is deprecated and ignored; "
            "VAE calibration now runs strictly at encode time via H3C_Timeline settings.",
            cal_strength,
        )
    while vae is not None and type(vae).__name__ == "CalibratedVAEWrapper" and hasattr(vae, "_vae"):
        vae = vae._vae
    norm_profile = _normalize_auto(profile)
    norm_codec = _normalize_auto(codec)
    if norm_codec is None and norm_profile is None:
        norm_codec = "H.264"
    spec = delivery.resolve_delivery_spec(
        _build_delivery_params(
            profile=norm_profile,
            codec=norm_codec,
            container=container,
            crf=crf,
            video_bitrate=video_bitrate,
            audio_format=audio_format,
            audio_bitrate=audio_bitrate,
            audio_routing=audio_routing,
            generated_gain_db=generated_gain_db,
            soundtrack_gain_db=soundtrack_gain_db,
            audio_clip_protection=audio_clip_protection,
            room_tone_matching=room_tone_matching,
            loudness_preset=loudness_preset,
            loudness_target_lufs=loudness_target_lufs,
            export_stems=export_stems,
            stem_format=stem_format,
            export_subtitles=export_subtitles,
            subtitle_format=subtitle_format,
            subtitle_source=subtitle_source,
            subtitle_include_speakers=subtitle_include_speakers,
            burn_in_captions=burn_in_captions,
            in_frame=in_frame,
            out_frame=out_frame,
        ),
        default_crf=delivery.DEFAULT_CRF,
        check_available=True,
    )
    if audio_normalize not in EXPORT_AUDIO_NORMALIZE_MODES:
        raise ValueError(
            f"H3 Export Continuous Latent: audio_normalize must be one of {EXPORT_AUDIO_NORMALIZE_MODES}, got {audio_normalize!r}."
        )
    if vae_streaming not in vae_streaming_fusion.VAE_STREAMING_MODES:
        raise ValueError(
            f"H3 Export Continuous Latent: vae_streaming must be one of {vae_streaming_fusion.VAE_STREAMING_MODES}, got {vae_streaming!r}."
        )
    if check_cancel is not None:
        check_cancel()

    parsed_timeline = _parse_optional_timeline(timeline)

    with sequence_read_lock(folder):
        manifest = copy.deepcopy(store.load_manifest(folder))

    by_index = {int(e["index"]): e for e in manifest.get("segments", []) if "index" in e}
    if not by_index:
        raise ValueError(f"H3 Export Continuous Latent: sequence '{name}' has no saved segments.")
    first = int(first_segment)
    last = int(last_segment) or max(by_index)
    if first < 1 or last < first:
        raise ValueError(f"H3 Export Continuous Latent: invalid segment range {first}..{last}.")
    missing = [idx for idx in range(first, last + 1) if idx not in by_index]
    if missing:
        raise ValueError(
            f"H3 Export Continuous Latent: missing segment(s) {', '.join(map(str, missing))} in range {first}..{last}."
        )
    entries = [by_index[idx] for idx in range(first, last + 1)]
    scenes = partition_scenes(entries, folder=folder)
    if parsed_timeline is not None and not bool(allow_ignored_edits):
        retimed = [
            c for c in _timeline_non_latent_constructs(parsed_timeline, entries)
            if c in ("speed", "reverse")
        ]
        if retimed:
            raise ValueError(
                f"H3 Export Continuous Latent: timeline contains retiming edits ({', '.join(retimed)}) "
                "that cannot be applied by raw latent decoding. Pass allow_ignored_edits=True to explicitly "
                "export raw 1.0x forward frames, or use Studio's standard pixel export to preserve retiming."
            )
    notes = _collect_transparency_notes(
        manifest,
        entries,
        scenes=scenes,
        parsed_timeline=parsed_timeline,
    )
    scene_start_indices = {int(s.entries[0]["index"]) for s in scenes if s.entries}

    # Compute scene movie spans and resolve optional [in_frame, out_frame) range slicing
    range_in = spec.get("in_frame")
    range_out = spec.get("out_frame")
    has_range = range_in is not None and range_out is not None
    effective_loop_trim = False if has_range else bool(loop_trim)

    scene_windows: list[tuple[int, SceneRun, int, int, bool]] = []
    full_movie_frames = 0
    for s_idx, scene in enumerate(scenes):
        is_last_scene = s_idx == len(scenes) - 1
        base_keep = int(scene.played_frames)
        if effective_loop_trim and is_last_scene and base_keep > 1:
            base_keep -= 1
        sc_start = full_movie_frames
        sc_end = sc_start + base_keep
        full_movie_frames = sc_end
        scene_windows.append((s_idx, scene, sc_start, sc_end, is_last_scene))

    effective_out: int | None = None
    active_scene_windows: list[tuple[int, SceneRun, int, int, bool]] = []
    if has_range:
        assert range_in is not None and range_out is not None
        if range_in >= full_movie_frames:
            raise ValueError(
                f"H3 Export Continuous Latent: requested range [{range_in}, {range_out}) "
                f"starts at or beyond sequence length ({full_movie_frames} frames)."
            )
        effective_out = min(range_out, full_movie_frames)
        for s_idx, scene, sc_start, sc_end, is_last_scene in scene_windows:
            ov_start = max(sc_start, range_in)
            ov_end = min(sc_end, effective_out)
            if ov_end <= ov_start:
                continue
            drop_head = int(scene.leading_skip_frames) + (ov_start - sc_start)
            keep_frames = ov_end - ov_start
            active_scene_windows.append((s_idx, scene, drop_head, keep_frames, is_last_scene))
    else:
        for s_idx, scene, sc_start, sc_end, is_last_scene in scene_windows:
            active_scene_windows.append(
                (s_idx, scene, int(scene.leading_skip_frames), sc_end - sc_start, is_last_scene)
            )

    subtitle_raw_clock = (
        _build_continuous_subtitle_clock(
            parsed_timeline,
            by_index,
            first,
            scene_windows,
            full_movie_frames,
        )
        if parsed_timeline is not None
        else None
    )
    sub_spec = (
        {**spec, "in_frame": int(range_in), "out_frame": int(effective_out)}
        if has_range
        else spec
    )
    subtitle_clock_note = _subtitle_raw_clock_note(parsed_timeline, by_index, last, spec)
    if subtitle_clock_note:
        notes.append(subtitle_clock_note)
    caption_renderer = None
    if spec.get("burn_in_captions"):
        if parsed_timeline is not None:
            caption_renderer = subtitles.make_burn_in_renderer(
                parsed_timeline,
                sub_spec,
                active_bridges=(),
                raw_clock=subtitle_raw_clock,
            )
        else:
            notes.append("Note: burn_in_captions requested without a timeline; no caption cues available.")
    if spec.get("export_subtitles") and parsed_timeline is None:
        notes.append("Note: export_subtitles requested without a timeline; no subtitle cues available.")

    # Determine output resolution from first active scene's latent geometry (even-padded for yuv420p)
    first_active_scene = active_scene_windows[0][1]
    first_entry = first_active_scene.entries[0]
    first_video, first_audio = store.load_segment_latents(folder, first_entry)
    base_w, base_h = latents.pixel_size(first_video)
    out_width = base_w + (base_w % 2)
    out_height = base_h + (base_h % 2)
    has_latent_audio = False
    first_audio_window_pos: int | None = None
    if audio_vae is not None:
        if first_audio is not None:
            has_latent_audio = True
            first_audio_window_pos = 0
        else:
            for _win_pos, (_s_idx, _scene, _drop_head, _keep_frames, _is_last) in enumerate(active_scene_windows):
                for _entry in _scene.entries:
                    if _entry is first_entry:
                        continue
                    if check_cancel is not None:
                        check_cancel()
                    if store.has_audio_latent(folder, _entry):
                        has_latent_audio = True
                        first_audio_window_pos = _win_pos
                        break
                if has_latent_audio:
                    break
    del first_video, first_audio

    fallback_audio = None
    if not has_latent_audio:
        fallback_audio = _assemble_fallback_audio(
            folder,
            entries,
            loop_trim=effective_loop_trim,
            scene_start_indices=scene_start_indices,
            parsed_timeline=parsed_timeline,
            room_tone_matching=bool(spec.get("room_tone_matching", True)),
        )
        if fallback_audio is not None and has_range:
            assert range_in is not None and effective_out is not None
            fb_wave, fb_sr = fallback_audio
            start_s = timing.sample_at_frame(range_in, int(fb_sr))
            want_s = timing.sample_at_frame(effective_out - range_in, int(fb_sr))
            sliced = fb_wave[:, start_s : start_s + want_s]
            if sliced.shape[1] < want_s:
                pad = torch.zeros((sliced.shape[0], want_s - sliced.shape[1]), dtype=sliced.dtype)
                sliced = torch.cat([sliced, pad], dim=-1)
            fallback_audio = (sliced, int(fb_sr))
        if fallback_audio is not None:
            if audio_vae is None:
                if audio_normalize == "film_std5":
                    notes.append(
                        "audio_vae not connected: reused saved segment waveforms "
                        "(film_std5 skipped to avoid double normalization)."
                    )
                else:
                    notes.append("audio_vae not connected: reused saved segment waveforms.")
            else:
                if audio_normalize == "film_std5":
                    notes.append(
                        "no audio latents in active scenes: reused saved segment waveforms "
                        "(film_std5 skipped to avoid double normalization)."
                    )
                else:
                    notes.append("no audio latents in active scenes: reused saved segment waveforms.")

    safe_suffix = _sanitize_suffix(output_suffix)
    ext = spec["extension"]
    target_audio_fmt = spec["audio_format"]
    dst_path = os.path.join(folder, f"{name}{safe_suffix}{ext}")
    tmp_path = os.path.join(folder, f".{name}{safe_suffix}.{threading.get_ident()}.tmp{ext}")

    total_written_frames = 0
    total_crossfaded = 0
    total_exact = 0
    total_equalized_seams = 0
    decoder_modes: list[str] = []
    scene_waves: list[tuple] = []
    scene_joins: list[str] = []
    box_by_id = (
        {box.id: box for box in parsed_timeline.boxes}
        if (parsed_timeline is not None and getattr(parsed_timeline, "boxes", None))
        else None
    )
    silent_scene_labels: list[str] = []
    fallback_scene_labels: list[str] = []
    intra_silent_scene_labels: list[str] = []
    loop_extra_tail: torch.Tensor | None = None
    loudness_report: dict[str, Any] = {}
    stems_out: list[dict[str, Any]] = []
    subtitles_out: list[dict[str, Any]] = []

    try:
        with av.open(tmp_path, mode="w") as container_out:
            video_stream = None
            high_bit_depth = False
            audio_stream = None
            stream_sr: int | None = None
            stream_audio_channels = 2
            if not has_latent_audio and fallback_audio is not None:
                stream_sr = int(fallback_audio[1])
                stream_audio_channels = min(2, max(1, int(fallback_audio[0].shape[0])))
                audio_stream = media._add_audio_stream(
                    container_out,
                    torch.zeros((stream_audio_channels, 1)),
                    stream_sr,
                    audio_format=target_audio_fmt,
                    audio_bitrate=spec["audio_bitrate"],
                )

            def _ensure_video_stream(first_h: int | None = None, first_w: int | None = None) -> None:
                nonlocal video_stream, high_bit_depth, out_width, out_height
                if video_stream is not None:
                    return
                if first_h is not None and first_w is not None and first_h > 0 and first_w > 0:
                    out_width = int(first_w) + (int(first_w) % 2)
                    out_height = int(first_h) + (int(first_h) % 2)
                video_stream = media._add_video_stream(
                    container_out,
                    timing.FPS,
                    out_width,
                    out_height,
                    spec["crf"] if spec["crf"] is not None else int(crf),
                    color_space="sRGB",
                    codec=spec["video_codec"],
                    threads=media._export_encoder_threads(),
                    video_bitrate=spec["video_bitrate"],
                )
                high_bit_depth = media._is_high_bit_depth_pix_fmt(video_stream.pix_fmt)

            predecoded_audio: dict[int, tuple[torch.Tensor, int]] = {}
            if has_latent_audio and first_audio_window_pos is not None and first_audio_window_pos > 0:
                pre_s_idx, pre_scene, _pre_drop, _pre_keep, _pre_last = active_scene_windows[first_audio_window_pos]
                pre_parts = []
                for pre_pos, pre_entry in enumerate(pre_scene.entries):
                    if check_cancel is not None:
                        check_cancel()
                    pre_v, pre_a = store.load_segment_latents(folder, pre_entry)
                    pre_ctx = int(pre_entry.get("context_frames") or 0) if pre_pos > 0 else 0
                    pre_parts.append((pre_v, pre_a, pre_ctx))
                _pre_vid, pre_scene_audio, _pre_stats = latents.stitch_scene_latents(pre_parts)
                del pre_parts, _pre_vid
                if pre_scene_audio is not None:
                    if check_cancel is not None:
                        check_cancel()
                    pre_raw_wave, pre_wave_sr = vae_streaming_fusion.decode_audio_halo_streaming(
                        audio_vae,
                        pre_scene_audio,
                        core_ticks=int(audio_core_ticks),
                        halo_ticks=int(audio_halo_ticks),
                        normalize="raw",
                        check_cancel=check_cancel,
                    )
                    del pre_scene_audio
                    stream_sr = int(pre_wave_sr)
                    stream_audio_channels = min(2, max(1, int(pre_raw_wave.shape[0])))
                    audio_stream = media._add_audio_stream(
                        container_out,
                        torch.zeros((stream_audio_channels, 1)),
                        stream_sr,
                        audio_format=target_audio_fmt,
                        audio_bitrate=spec["audio_bitrate"],
                    )
                    predecoded_audio[pre_s_idx] = (pre_raw_wave, stream_sr)

            for s_idx, scene, drop_head, keep_frames, is_last_scene in active_scene_windows:
                if check_cancel is not None:
                    check_cancel()
                parts = []
                for pos, entry in enumerate(scene.entries):
                    if check_cancel is not None:
                        check_cancel()
                    v, a = store.load_segment_latents(folder, entry)
                    ctx = int(entry.get("context_frames") or 0) if pos > 0 else 0
                    parts.append((v, a if has_latent_audio else None, ctx))

                scene_video, scene_audio, stats = vae_streaming_fusion.stitch_and_equalize_scene_latents(
                    parts,
                    seam_continuity=float(seam_continuity),
                )
                del parts
                total_crossfaded += stats["crossfaded_seams"]
                total_exact += stats["exact_seams"]
                total_equalized_seams += int(stats.get("equalized_seams") or 0)

                end_frame = drop_head + keep_frames

                if has_latent_audio and scene_audio is not None:
                    if check_cancel is not None:
                        check_cancel()
                    if s_idx in predecoded_audio:
                        raw_wave, wave_sr = predecoded_audio.pop(s_idx)
                    else:
                        raw_wave, wave_sr = vae_streaming_fusion.decode_audio_halo_streaming(
                            audio_vae,
                            scene_audio,
                            core_ticks=int(audio_core_ticks),
                            halo_ticks=int(audio_halo_ticks),
                            normalize="raw",
                            check_cancel=check_cancel,
                        )
                    wave_sr = int(wave_sr)
                    if audio_stream is None:
                        stream_sr = wave_sr
                        stream_audio_channels = min(2, max(1, int(raw_wave.shape[0])))
                        audio_stream = media._add_audio_stream(
                            container_out,
                            torch.zeros((stream_audio_channels, 1)),
                            stream_sr,
                            audio_format=target_audio_fmt,
                            audio_bitrate=spec["audio_bitrate"],
                        )
                    elif wave_sr != stream_sr and raw_wave.shape[-1] > 1:
                        target_len = max(2, round(int(raw_wave.shape[-1]) * stream_sr / wave_sr))
                        raw_wave = audio_halo._sinc_resample(
                            raw_wave.detach().float().cpu(), target_len, check_cancel=check_cancel
                        )
                    assert stream_sr is not None
                    hop = audio_halo._resolve_hop(audio_vae, stream_sr)
                    tol = max(hop, 800)
                    leading_skip_s = timing.sample_at_frame(int(scene.leading_skip_frames), stream_sr)
                    if leading_skip_s > 0:
                        raw_wave = raw_wave[:, leading_skip_s:]
                    full_want_s = timing.sample_at_frame(int(scene.played_frames), stream_sr)
                    fitted_full = audio_halo.fit_audio_samples(
                        raw_wave, full_want_s, stream_sr, tolerance_samples=tol, check_cancel=check_cancel
                    )
                    silent_spans = stats.get("silent_frame_spans") or ()
                    if silent_spans:
                        total_samples = int(fitted_full.shape[1])
                        raw_sample_spans: list[tuple[int, int]] = []
                        for span_start, span_end in silent_spans:
                            adj_start = max(0, int(span_start) - int(scene.leading_skip_frames))
                            adj_end = min(int(scene.played_frames), int(span_end) - int(scene.leading_skip_frames))
                            if adj_end <= adj_start:
                                continue
                            s0 = timing.sample_at_frame(adj_start, stream_sr)
                            s1 = min(total_samples, timing.sample_at_frame(adj_end, stream_sr))
                            if s1 > s0:
                                raw_sample_spans.append((s0, s1))
                        if raw_sample_spans:
                            raw_sample_spans.sort()
                            merged_sample_spans: list[tuple[int, int]] = []
                            for s0, s1 in raw_sample_spans:
                                if merged_sample_spans and s0 <= merged_sample_spans[-1][1]:
                                    prev_s0, prev_s1 = merged_sample_spans[-1]
                                    merged_sample_spans[-1] = (prev_s0, max(prev_s1, s1))
                                else:
                                    merged_sample_spans.append((s0, s1))
                            for s0, s1 in merged_sample_spans:
                                fitted_full[:, s0:s1] = 0.0
                            fade_max = round(0.003 * stream_sr)
                            if fade_max >= 1:
                                for span_i, (s0, s1) in enumerate(merged_sample_spans):
                                    if s0 > 0:
                                        prev_s1 = merged_sample_spans[span_i - 1][1] if span_i > 0 else 0
                                        fade_out = min(fade_max, s0 - prev_s1)
                                        if fade_out >= 1:
                                            t = (
                                                torch.arange(fade_out, device=fitted_full.device, dtype=fitted_full.dtype)
                                                + 0.5
                                            ) / fade_out
                                            fitted_full[:, s0 - fade_out : s0] *= 0.5 * (1.0 + torch.cos(math.pi * t))
                                    if s1 < total_samples:
                                        next_s0 = (
                                            merged_sample_spans[span_i + 1][0]
                                            if span_i + 1 < len(merged_sample_spans)
                                            else total_samples
                                        )
                                        fade_in = min(fade_max, next_s0 - s1)
                                        if fade_in >= 1:
                                            t = (
                                                torch.arange(fade_in, device=fitted_full.device, dtype=fitted_full.dtype)
                                                + 0.5
                                            ) / fade_in
                                            fitted_full[:, s1 : s1 + fade_in] *= 0.5 * (1.0 - torch.cos(math.pi * t))
                            scene_range = (
                                f"{scene.entries[0]['index']}"
                                if len(scene.entries) == 1
                                else f"{scene.entries[0]['index']}-{scene.entries[-1]['index']}"
                            )
                            intra_silent_scene_labels.append(scene_range)
                    rel_skip_frames = max(0, int(drop_head) - int(scene.leading_skip_frames))
                    rel_skip_s = timing.sample_at_frame(rel_skip_frames, stream_sr)
                    want_s = timing.sample_at_frame(keep_frames, stream_sr)
                    fitted = fitted_full[:, rel_skip_s : rel_skip_s + want_s]
                    if fitted.shape[1] < want_s:
                        pad = torch.zeros((fitted.shape[0], want_s - fitted.shape[1]), dtype=fitted.dtype)
                        fitted = torch.cat([fitted, pad], dim=-1)
                    if effective_loop_trim and is_last_scene and scene.played_frames > keep_frames:
                        extra_want = max(
                            timing.sample_at_frame(1, stream_sr),
                            round(media.LOOP_AUDIO_CROSSFADE_SECONDS * stream_sr),
                        )
                        tail_slice = fitted_full[:, rel_skip_s + want_s : rel_skip_s + want_s + extra_want]
                        if tail_slice.shape[1] >= 2:
                            loop_extra_tail = tail_slice.clone()
                    del fitted_full
                    scene_waves.append(("wave", fitted))
                    first_scene_entry = scene.entries[0] if scene.entries else {}
                    scene_joins.append(
                        _entry_join_mode(first_scene_entry, parsed_timeline=parsed_timeline, box_by_id=box_by_id)
                    )
                    del raw_wave
                elif has_latent_audio:
                    rel_skip_frames = max(0, int(drop_head) - int(scene.leading_skip_frames))
                    scene_fb = _assemble_fallback_audio(
                        folder,
                        scene.entries,
                        loop_trim=False,
                        scene_start_indices=scene_start_indices,
                        parsed_timeline=parsed_timeline,
                        room_tone_matching=bool(spec.get("room_tone_matching", True)),
                    )
                    scene_range = (
                        f"{scene.entries[0]['index']}"
                        if len(scene.entries) == 1
                        else f"{scene.entries[0]['index']}-{scene.entries[-1]['index']}"
                    )
                    first_scene_entry = scene.entries[0] if scene.entries else {}
                    scene_joins.append(
                        _entry_join_mode(first_scene_entry, parsed_timeline=parsed_timeline, box_by_id=box_by_id)
                    )
                    if scene_fb is not None:
                        fb_wave, fb_sr = scene_fb
                        scene_waves.append((
                            "fallback",
                            fb_wave,
                            int(fb_sr),
                            rel_skip_frames,
                            int(keep_frames),
                            bool(is_last_scene),
                            int(scene.played_frames),
                        ))
                        fallback_scene_labels.append(scene_range)
                    else:
                        scene_waves.append(("silence", int(keep_frames)))
                        silent_scene_labels.append(scene_range)
                del scene_audio

                dec_mode, chunk_iter = iter_video_vae_chunks(
                    vae,
                    scene_video,
                    vae_streaming=vae_streaming,
                    chunk_frames=int(vae_chunk_frames),
                    halo_frames=int(vae_halo_frames),
                    overlap_frames=int(vae_overlap_frames),
                    check_cancel=check_cancel,
                )
                if dec_mode not in decoder_modes:
                    decoder_modes.append(dec_mode)

                cursor = 0
                try:
                    for chunk in chunk_iter:
                        if check_cancel is not None:
                            check_cancel()
                        c_len = int(chunk.shape[0])
                        c_start = cursor
                        c_end = cursor + c_len
                        cursor = c_end
                        if c_start >= end_frame:
                            del chunk
                            break
                        lo = max(c_start, drop_head)
                        hi = min(c_end, end_frame)
                        if hi <= lo:
                            del chunk
                            continue
                        sub = chunk[lo - c_start : hi - c_start]
                        if video_stream is None and int(sub.shape[0]) > 0:
                            _ensure_video_stream(int(sub.shape[1]), int(sub.shape[2]))
                        for img_idx, img in enumerate(sub):
                            if check_cancel is not None and (img_idx % _CANCEL_CHECK_INTERVAL == 0):
                                check_cancel()
                            frame_time_sec = total_written_frames / float(timing.FPS)
                            if high_bit_depth:
                                rgb_f = img[..., :3].float().clamp(0.0, 1.0).numpy()
                                h_img, w_img = rgb_f.shape[0], rgb_f.shape[1]
                                if (h_img % 2) or (w_img % 2):
                                    rgb_f = np.pad(rgb_f, ((0, h_img % 2), (0, w_img % 2), (0, 0)), mode="edge")
                                if caption_renderer is not None and caption_renderer.has_caption_at(frame_time_sec):
                                    rgb_f = caption_renderer.apply(rgb_f, frame_time_sec, target_space="sRGB")
                                arr = np.clip(np.rint(rgb_f * 65535.0), 0.0, 65535.0).astype(np.uint16)
                            else:
                                arr = (img[..., :3].float().clamp(0.0, 1.0) * 255.0).round().numpy().astype(np.uint8)
                                h_img, w_img = arr.shape[0], arr.shape[1]
                                if (h_img % 2) or (w_img % 2):
                                    arr = np.pad(arr, ((0, h_img % 2), (0, w_img % 2), (0, 0)), mode="edge")
                                if caption_renderer is not None and caption_renderer.has_caption_at(frame_time_sec):
                                    arr = caption_renderer.apply(arr, frame_time_sec, target_space="sRGB")
                            frame = av.VideoFrame.from_ndarray(arr, format="rgb48le" if high_bit_depth else "rgb24")
                            frame = frame.reformat(
                                width=out_width,
                                height=out_height,
                                format=video_stream.pix_fmt,
                                dst_colorspace=video_stream.codec_context.colorspace,
                            )
                            set_video_color_properties(frame, "sRGB")
                            container_out.mux(video_stream.encode(frame))
                            total_written_frames += 1
                        del chunk, sub
                finally:
                    chunk_iter.close()

                del scene_video

            _ensure_video_stream()
            if check_cancel is not None:
                check_cancel()
            container_out.mux(video_stream.encode(None))

            gen_audio: tuple[torch.Tensor, int] | None = None
            if has_latent_audio and scene_waves and stream_sr is not None:
                max_ch = stream_audio_channels
                materialized_waves: list[torch.Tensor] = []
                for item in scene_waves:
                    kind = item[0]
                    if kind == "wave":
                        w = item[1]
                    elif kind == "fallback":
                        _, fb_wave, fb_sr, rel_skip_frames, keep_f, is_last_sc, sc_played = item
                        w_full = fb_wave.detach().float().cpu()
                        if w_full.ndim == 1:
                            w_full = w_full.unsqueeze(0)
                        if fb_sr != stream_sr and w_full.shape[-1] > 1:
                            target_len = max(2, round(int(w_full.shape[-1]) * stream_sr / fb_sr))
                            w_full = audio_halo._sinc_resample(w_full, target_len, check_cancel=check_cancel)
                        rel_skip_s = timing.sample_at_frame(rel_skip_frames, stream_sr)
                        want_s = timing.sample_at_frame(keep_f, stream_sr)
                        w = w_full[:, rel_skip_s : rel_skip_s + want_s]
                        if w.shape[1] < want_s:
                            pad = torch.zeros((w.shape[0], want_s - w.shape[1]), dtype=w.dtype)
                            w = torch.cat([w, pad], dim=-1)
                        if effective_loop_trim and is_last_sc and sc_played > keep_f and loop_extra_tail is None:
                            extra_want = max(
                                timing.sample_at_frame(1, stream_sr),
                                round(media.LOOP_AUDIO_CROSSFADE_SECONDS * stream_sr),
                            )
                            tail_slice = w_full[:, rel_skip_s + want_s : rel_skip_s + want_s + extra_want]
                            if tail_slice.shape[1] >= 2:
                                loop_extra_tail = tail_slice.clone()
                    else:
                        _, keep_f = item
                        want_s = timing.sample_at_frame(keep_f, stream_sr)
                        w = torch.zeros((max_ch, want_s), dtype=torch.float32)
                    materialized_waves.append(w)

                norm_waves = [
                    w[:max_ch] if w.shape[0] >= max_ch else w.repeat(max_ch, 1)[:max_ch]
                    for w in materialized_waves
                ]
                if bool(spec.get("room_tone_matching", True)) and len(norm_waves) > 1:
                    effective_joins: list[str] = []
                    prev_was_silence = False
                    for item, raw_join in zip(scene_waves, scene_joins):
                        is_silence = item[0] == "silence"
                        effective_joins.append("new_scene" if (is_silence or prev_was_silence) else raw_join)
                        prev_was_silence = is_silence
                    full_wave = audio_halo.crossbed_cut_audio_waveforms(
                        norm_waves,
                        stream_sr,
                        joins=effective_joins,
                        preserve_length=True,
                    )
                else:
                    cut_positions: list[int] = []
                    pos_s = 0
                    for idx_w, w in enumerate(norm_waves):
                        if idx_w > 0:
                            cut_positions.append(pos_s)
                        pos_s += int(w.shape[1])
                    full_wave = torch.cat(norm_waves, dim=-1)
                    total_s = int(full_wave.shape[1])
                    for idx_c, cut_pos in enumerate(cut_positions):
                        seg_len = int(norm_waves[idx_c + 1].shape[1])
                        media._declick_cut(full_wave, cut_pos, seg_len, total_s, stream_sr)
                if effective_loop_trim:
                    full_wave = media.apply_loop_audio_crossfade(full_wave, stream_sr, extra_tail=loop_extra_tail)
                if audio_normalize == "film_std5":
                    full_wave = audio_halo.apply_std5_normalization(full_wave)
                gen_audio = (full_wave, stream_sr)
            elif fallback_audio is not None:
                fallback_sr = stream_sr or int(fallback_audio[1])
                gen_audio = (fallback_audio[0], fallback_sr)

            if silent_scene_labels:
                notes.append(
                    f"Note: inserted exact-duration digital silence for audio-less scene(s) "
                    f"({', '.join(silent_scene_labels)})."
                )
            if fallback_scene_labels:
                notes.append(
                    f"Note: reused saved segment waveforms for scene(s) without audio latents "
                    f"({', '.join(fallback_scene_labels)})."
                )
            if intra_silent_scene_labels:
                notes.append(
                    f"Note: padded silent span(s) inside mixed-audio scene(s) "
                    f"({', '.join(intra_silent_scene_labels)})."
                )

            mixed_audio = None
            if gen_audio is not None:
                if check_cancel is not None:
                    check_cancel()
                mixed_audio = delivery.mix_audio_buses(
                    gen_audio,
                    None,
                    mode=spec.get("audio_routing", "replace"),
                    generated_gain_db=spec.get("generated_gain_db", 0.0),
                    soundtrack_gain_db=spec.get("soundtrack_gain_db", 0.0),
                    clip_protect=spec.get("audio_clip_protection", True),
                    loudness_target_lufs=spec.get("loudness_target_lufs"),
                    loudness_preset=spec.get("loudness_preset", "off"),
                    loudness_report=loudness_report,
                )

            if spec.get("export_stems") and (gen_audio is not None or mixed_audio is not None):
                if check_cancel is not None:
                    check_cancel()
                stems_out = delivery.export_audio_stems(
                    folder,
                    f"{name}{safe_suffix}",
                    generated=gen_audio,
                    soundtrack_slots=None,
                    mixed=mixed_audio,
                    stem_format=spec.get("stem_format", "wav"),
                )

            if audio_stream is not None and mixed_audio is not None:
                if check_cancel is not None:
                    check_cancel()
                mux_wave, mux_sr = mixed_audio
                if target_audio_fmt == "aac":
                    _mux_audio_chunked(container_out, audio_stream, mux_wave, int(mux_sr), check_cancel=check_cancel)
                else:
                    media._mux_audio(container_out, audio_stream, mux_wave, int(mux_sr), audio_format=target_audio_fmt)

        if check_cancel is not None:
            check_cancel()
        written_path, replace_note = media._replace(tmp_path, dst_path)
        tmp_path = None
        if replace_note:
            notes.append(replace_note)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    if spec.get("export_subtitles") and parsed_timeline is not None:
        if check_cancel is not None:
            check_cancel()
        subtitles_out = subtitles.export_delivery_subtitles(
            folder,
            f"{name}{safe_suffix}",
            parsed_timeline,
            sub_spec,
            active_bridges=(),
            raw_clock=subtitle_raw_clock,
        )

    if written_path and len(entries) >= 2 and not has_range:
        from . import export_seams
        boundaries = export_seams.boundaries_from_continuous_entries(
            entries,
            scene_start_indices=scene_start_indices,
        )
        entries_by_box = {
            ((e.get("timeline") or {}).get("box") or f"segment_{e['index']}"): e
            for e in entries
        }
        export_seams.verify_and_save(
            folder,
            written_path,
            boundaries,
            export_kind="continuous_latent",
            entries_by_box=entries_by_box,
            out_fps=timing.FPS,
        )

    if isinstance(artifacts, dict):
        artifacts.clear()
        artifacts["delivery"] = spec
        artifacts["output_frames"] = int(total_written_frames)
        artifacts["stems"] = stems_out
        artifacts["subtitles"] = subtitles_out
        artifacts["loudness"] = loudness_report or None
        if has_range:
            artifacts["in_frame"] = int(range_in)
            artifacts["out_frame"] = int(effective_out)

    active_scenes = [sc for _, sc, _, _, _ in active_scene_windows]
    scene_label = f"{len(active_scenes)} {'scene' if len(active_scenes) == 1 else 'scenes'}"
    ranges = ", ".join(
        f"{s.entries[0]['index']}" if len(s.entries) == 1 else f"{s.entries[0]['index']}-{s.entries[-1]['index']}"
        for s in active_scenes
    )
    audio_desc = (
        f"halo {audio_normalize}" if has_latent_audio
        else ("saved waveforms" if fallback_audio is not None else "no audio")
    )
    seam_desc = f"{total_exact} exact, {total_crossfaded} crossfaded"
    if float(seam_continuity) > 0.0:
        seam_desc += f", {total_equalized_seams} chroma-equalized"
    info = (
        f"Continuous latent master: {written_path} — {scene_label} ({ranges}), "
        f"{total_written_frames} frames ({timing.seconds(total_written_frames):.2f} s), "
        f"video={','.join(decoder_modes)}, audio={audio_desc}, seams=({seam_desc})."
    )
    delivery_parts: list[str] = []
    if has_range:
        delivery_parts.append(f"range=[{range_in}, {effective_out})")
    if loudness_report:
        if loudness_report.get("applied") and loudness_report.get("output_lufs") is not None:
            delivery_parts.append(
                f"loudness={loudness_report['output_lufs']:.1f} LUFS (gain {loudness_report.get('gain_db', 0.0):+.1f} dB)"
            )
        elif loudness_report.get("skipped_reason"):
            delivery_parts.append(f"loudness=skipped ({loudness_report['skipped_reason']})")
    if caption_renderer is not None:
        delivery_parts.append("captions=burned-in")
    if stems_out:
        stem_files = ", ".join(s["file"] for s in stems_out)
        delivery_parts.append(f"stems={len(stems_out)} {spec['stem_format']} ({stem_files})")
    if subtitles_out:
        sub_files = ", ".join(s["file"] for s in subtitles_out)
        delivery_parts.append(f"subtitles={len(subtitles_out)} ({sub_files})")
    if delivery_parts:
        info += " Delivery: " + "; ".join(delivery_parts) + "."
    if notes:
        info += " " + " ".join(notes)
    return written_path, info


class H3C_ExportContinuousLatent(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_ExportContinuousLatent",
            display_name="H3 Export Continuous Latent",
            category=CATEGORY,
            description="Export saved H3 sequence segments by stitching native latents per scene, streaming Video VAE "
                        "chunks directly to PyAV in bounded RAM, and decoding audio with chunked BigVGAN Halo overlap-discard. "
                        "Reads saved segment latents directly (Timeline-only trims, multi-track compositing, post-processing, "
                        "and external in_full_video audio lanes require Studio's standard pixel export or flattening).",
            is_output_node=True,
            inputs=[
                io.String.Input("name", default="timeline", tooltip="Sequence folder under output/h3_sequences."),
                io.Vae.Input("vae", tooltip="MiniMax H3 Video VAE (ViT3DDecoder or Sol-H3-VAE)."),
                io.Vae.Input("audio_vae", optional=True,
                             tooltip="MiniMax H3 Audio VAE (BigVGAN). Unconnected: reuses saved segment waveforms."),
                io.Int.Input("crf", default=16, min=0, max=51, tooltip="H.264 / HEVC CRF quality (lower is higher quality)."),
                io.Combo.Input("codec", options=["auto", *media.CODECS], default="auto",
                               tooltip="Video codec (auto follows profile, or H.264 when profile is auto)."),
                io.Combo.Input("audio_normalize", options=list(EXPORT_AUDIO_NORMALIZE_MODES), default="raw",
                               tooltip="raw: native BigVGAN [-1, 1] gain (matches H3 Context AV Decode). "
                                       "film_std5: ComfyUI VAEDecodeAudio max(1, std*5) computed once across the whole movie."),
                io.Int.Input("first_segment", default=1, min=1, optional=True),
                io.Int.Input("last_segment", default=0, min=0, optional=True,
                             tooltip="0 exports through the last saved segment."),
                io.String.Input("output_suffix", default="_continuous", optional=True,
                                tooltip="Filename suffix inside the sequence folder (writes <name><suffix>.<ext>)."),
                io.Int.Input("audio_core_ticks", default=audio_halo.DEFAULT_CORE_TICKS, min=32, max=1024, step=32,
                             optional=True, advanced=True,
                             tooltip="Core 40 Hz ticks decoded per BigVGAN chunk (256 = 6.4 s)."),
                io.Int.Input("audio_halo_ticks", default=audio_halo.DEFAULT_HALO_TICKS, min=0, max=128, step=8,
                             optional=True, advanced=True,
                             tooltip="Overlap-discard halo ticks per side (40 = 1.0 s; >= 32 covers BigVGAN's ~30.5-tick half-RF)."),
                io.Boolean.Input("loop_trim", default=False, optional=True, advanced=True,
                                 tooltip="Trim 1 wrap frame on the final scene and apply cyclic loop audio crossfade."),
                io.Combo.Input("container", options=["auto", *media.CONTAINERS.keys()], default="auto", optional=True, advanced=True,
                               tooltip="Output container format (auto chooses default container for the selected codec)."),
                io.Combo.Input("audio_format", options=["auto", *media.AUDIO_FORMATS.keys()], default="auto", optional=True, advanced=True,
                               tooltip="Audio stream codec (auto chooses default audio format for the container)."),
                io.Float.Input("vae_calibrator_strength", default=0.0, min=0.0, max=1.0, step=0.05,
                               optional=True, advanced=True,
                               tooltip="Deprecated (ignored): VAE calibration runs strictly at encode time via "
                                       "H3C_Timeline chain settings (vae_calibrator_strength). "
                                       "Kept for saved workflow compatibility."),
                io.Combo.Input("vae_streaming", options=list(vae_streaming_fusion.VAE_STREAMING_MODES), default="auto",
                               optional=True, advanced=True,
                               tooltip="auto: native ViT3D/Sol-H3 streaming or Phase-0 Warm-Halo + Hann Overlap-Add on generic/causal VAEs; "
                                       "overlap_add: force VRAM-bounded Phase-0 Warm-Halo + Hann Overlap-Add across vae.decode(); "
                                       "off: single-pass unchunked vae.decode()."),
                io.Int.Input("vae_chunk_frames", default=vae_streaming_fusion.DEFAULT_VAE_CHUNK_FRAMES,
                             min=22, max=515, step=17, optional=True, advanced=True,
                             tooltip="Phase-0-aligned (17m + 5) max frames per overlap-add Video VAE decode window (73 = 22 tokens)."),
                io.Int.Input("vae_halo_frames", default=vae_streaming_fusion.DEFAULT_VAE_HALO_FRAMES,
                             min=0, max=102, step=17, optional=True, advanced=True,
                             tooltip="Discarded causal warm-up frames before each non-initial Video VAE window (17 = 5 tokens)."),
                io.Int.Input("vae_overlap_frames", default=vae_streaming_fusion.DEFAULT_VAE_OVERLAP_FRAMES,
                             min=0, max=102, step=17, optional=True, advanced=True,
                             tooltip="Raised-Cosine (Hann) pixel cross-fade overlap frames between Video VAE windows (17 = 5 tokens)."),
                io.Float.Input("seam_continuity", default=vae_streaming_fusion.DEFAULT_SEAM_CONTINUITY,
                               min=0.0, max=1.0, step=0.05, optional=True, advanced=True,
                               tooltip="0.0 = raw stitched latents; 0.05-1.0 = phase-matched seam micro-feather and low-frequency "
                                       "luma/chroma DC step equalizer across continuing clip boundaries."),
                io.Combo.Input("profile", options=["auto", *delivery.DELIVERY_PROFILES.keys()], default="auto",
                               optional=True, advanced=True,
                               tooltip="Delivery profile preset (auto uses codec/container/audio_format directly; leave codec on auto to use the profile's video codec)."),
                io.Int.Input("video_bitrate", default=0, min=0, max=200000000, step=100000,
                             optional=True, advanced=True,
                             tooltip="Target video bitrate in bits/sec (0 = auto / CRF)."),
                io.Int.Input("audio_bitrate", default=0, min=0, max=1024000, step=16000,
                             optional=True, advanced=True,
                             tooltip="Target audio bitrate in bits/sec (0 = codec default)."),
                io.Combo.Input("loudness_preset", options=[*delivery.LOUDNESS_PRESETS.keys(), "custom"], default="off",
                               optional=True, advanced=True,
                               tooltip="ITU-R BS.1770-4 loudness mastering preset (off, streaming_14, podcast_16, broadcast_24, custom)."),
                io.Float.Input("loudness_target_lufs", default=0.0, min=-36.0, max=0.0, step=0.5,
                               optional=True, advanced=True,
                               tooltip="Custom BS.1770-4 integrated LUFS target (-36 to -5; 0.0 = unused / follow loudness_preset)."),
                io.Combo.Input("audio_routing", options=list(delivery.AUDIO_ROUTING_MODES), default="replace",
                               optional=True, advanced=True,
                               tooltip="Audio bus routing mode (replace, mix, generated_only)."),
                io.Float.Input("generated_gain_db", default=0.0, min=-60.0, max=24.0, step=0.5,
                               optional=True, advanced=True,
                               tooltip="Gain in dB applied to the generated audio bus (-60 to +24 dB)."),
                io.Float.Input("soundtrack_gain_db", default=0.0, min=-60.0, max=24.0, step=0.5,
                               optional=True, advanced=True,
                               tooltip="Gain in dB applied to the soundtrack audio bus (-60 to +24 dB)."),
                io.Boolean.Input("audio_clip_protection", default=True, optional=True, advanced=True,
                                 tooltip="Soft-knee peak limiter keeping audio samples within [-1, 1]."),
                io.Boolean.Input("export_stems", default=False, optional=True, advanced=True,
                                 tooltip="Export aligned lossless audio stems alongside the video."),
                io.Combo.Input("stem_format", options=list(delivery.STEM_FORMATS), default="wav",
                               optional=True, advanced=True,
                               tooltip="Lossless stem format (wav or flac)."),
                io.Boolean.Input("export_subtitles", default=False, optional=True, advanced=True,
                                 tooltip="Export paired .srt / .vtt subtitle sidecar(s) when a timeline is supplied."),
                io.Combo.Input("subtitle_format", options=list(subtitles.SUBTITLE_SIDECAR_FORMATS), default="srt",
                               optional=True, advanced=True,
                               tooltip="Subtitle sidecar format (srt, vtt, or both)."),
                io.Combo.Input("subtitle_source", options=list(subtitles.SUBTITLE_SOURCES), default="both",
                               optional=True, advanced=True,
                               tooltip="Subtitle cue source (dialogue, timed_text, or both)."),
                io.Boolean.Input("subtitle_include_speakers", default=False, optional=True, advanced=True,
                                 tooltip="Prefix dialogue captions with speaker names."),
                io.Boolean.Input("burn_in_captions", default=False, optional=True, advanced=True,
                                 tooltip="Burn open captions directly into decoded video frames (requires Pillow)."),
                io.Int.Input("in_frame", default=-1, min=-1, max=10000000, optional=True, advanced=True,
                             tooltip="Inclusive start frame for range export (-1 = full sequence)."),
                io.Int.Input("out_frame", default=-1, min=-1, max=10000000, optional=True, advanced=True,
                             tooltip="Exclusive end frame for range export (-1 = full sequence)."),
                io.String.Input("timeline", default="", multiline=True, optional=True, advanced=True,
                                tooltip="Optional Timeline JSON for subtitle sidecars and burned-in captions "
                                        "(paste Timeline JSON or connect a STRING node supplying Timeline JSON)."),
            ],
            outputs=[
                io.String.Output(display_name="video_path"),
                io.String.Output(display_name="info"),
            ],
        )

    @classmethod
    def fingerprint_inputs(
        cls,
        name=None,
        first_segment=1,
        last_segment=0,
        output_suffix="_continuous",
        vae_calibrator_strength=0.0,
        crf=16,
        codec="auto",
        container="auto",
        audio_format="auto",
        profile="auto",
        video_bitrate=0,
        audio_bitrate=0,
        loudness_preset="off",
        loudness_target_lufs=0.0,
        audio_routing="replace",
        generated_gain_db=0.0,
        soundtrack_gain_db=0.0,
        audio_clip_protection=True,
        export_stems=False,
        stem_format="wav",
        export_subtitles=False,
        subtitle_format="srt",
        subtitle_source="both",
        subtitle_include_speakers=False,
        burn_in_captions=False,
        in_frame=-1,
        out_frame=-1,
        timeline="",
        **kwargs,
    ):
        if (
            name is None
            or first_segment is None
            or last_segment is None
            or output_suffix is None
            or vae_calibrator_strength is None
            or timeline is None
            or not isinstance(timeline, str)
            or isinstance(first_segment, bool)
            or isinstance(last_segment, bool)
            or isinstance(vae_calibrator_strength, bool)
        ):
            return float("nan")
        try:
            cal_strength = float(vae_calibrator_strength)
            if not math.isfinite(cal_strength):
                return float("nan")
            spec = delivery.resolve_delivery_spec(
                _node_delivery_params(
                    profile=profile,
                    codec=codec,
                    container=container,
                    crf=crf,
                    video_bitrate=video_bitrate,
                    audio_format=audio_format,
                    audio_bitrate=audio_bitrate,
                    audio_routing=audio_routing,
                    generated_gain_db=generated_gain_db,
                    soundtrack_gain_db=soundtrack_gain_db,
                    audio_clip_protection=audio_clip_protection,
                    loudness_preset=loudness_preset,
                    loudness_target_lufs=loudness_target_lufs,
                    export_stems=export_stems,
                    stem_format=stem_format,
                    export_subtitles=export_subtitles,
                    subtitle_format=subtitle_format,
                    subtitle_source=subtitle_source,
                    subtitle_include_speakers=subtitle_include_speakers,
                    burn_in_captions=burn_in_captions,
                    in_frame=in_frame,
                    out_frame=out_frame,
                ),
                default_crf=delivery.DEFAULT_CRF,
                check_available=False,
            )
            dkey = delivery.delivery_fingerprint_key(spec)
            dkey_fp = json.dumps(dkey, sort_keys=True, separators=(",", ":")) if dkey is not None else None
            folder = store.sequence_dir(sequences_root(), name)
            safe_suffix = _sanitize_suffix(output_suffix)
            manifest_fp = store.manifest_fingerprint(folder)
            if manifest_fp == "none":
                return float("nan")
            manifest = store.load_manifest(folder)
            by_index = {int(e["index"]): e for e in manifest.get("segments", []) if "index" in e}
            if not by_index:
                return float("nan")
            first = int(first_segment)
            last = int(last_segment) or max(by_index)
            if first < 1 or last < first:
                return float("nan")
            stamps = []
            for idx in range(first, last + 1):
                entry = by_index.get(idx)
                if entry is None:
                    return float("nan")
                stamps.append((idx, *store.latent_stamp(folder, entry)))
            trimmed_timeline = timeline.strip()
            timeline_fp = hashlib.sha256(trimmed_timeline.encode("utf-8")).hexdigest() if trimmed_timeline else ""
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            return float("nan")
        cal_fp = disk_cache.bundled_weight_fingerprint(
            "vae_calibrator",
            continuity_resolution.vae_calibrator_path,
            continuity_resolution.vae_calibrator_filename,
            cal_strength,
        )
        if disk_cache._is_nan(cal_fp):
            return float("nan")
        return (manifest_fp, first, last, tuple(stamps), safe_suffix, cal_strength, cal_fp, dkey_fp, timeline_fp)

    @classmethod
    def validate_inputs(
        cls,
        name=None,
        crf=None,
        codec=None,
        audio_normalize=None,
        first_segment=None,
        last_segment=None,
        output_suffix=None,
        audio_core_ticks=None,
        audio_halo_ticks=None,
        vae_streaming=None,
        vae_chunk_frames=None,
        vae_halo_frames=None,
        vae_overlap_frames=None,
        seam_continuity=None,
        container=None,
        audio_format=None,
        vae_calibrator_strength=None,
        profile=None,
        video_bitrate=None,
        audio_bitrate=None,
        loudness_preset=None,
        loudness_target_lufs=None,
        audio_routing=None,
        generated_gain_db=None,
        soundtrack_gain_db=None,
        audio_clip_protection=None,
        export_stems=None,
        stem_format=None,
        export_subtitles=None,
        subtitle_format=None,
        subtitle_source=None,
        subtitle_include_speakers=None,
        burn_in_captions=None,
        in_frame=None,
        out_frame=None,
        timeline=None,
        **kwargs,
    ):
        checks = [
            validation.validate_int_range(crf, label="crf", min_value=0, max_value=51,
                                          node="H3 Export Continuous Latent"),
            validation.validate_choice(codec, ("auto", *media.CODECS), label="codec",
                                       node="H3 Export Continuous Latent"),
            validation.validate_choice(audio_normalize, EXPORT_AUDIO_NORMALIZE_MODES, label="audio_normalize",
                                       node="H3 Export Continuous Latent"),
            validation.validate_segment_range(first_segment, last_segment, node="H3 Export Continuous Latent"),
            validation.validate_int_range(audio_core_ticks, label="audio_core_ticks", min_value=32, max_value=1024,
                                          node="H3 Export Continuous Latent"),
            validation.validate_int_range(audio_halo_ticks, label="audio_halo_ticks", min_value=0, max_value=128,
                                          node="H3 Export Continuous Latent"),
            validation.validate_choice(vae_streaming, vae_streaming_fusion.VAE_STREAMING_MODES,
                                       label="vae_streaming", node="H3 Export Continuous Latent"),
            validation.validate_int_range(vae_chunk_frames, label="vae_chunk_frames", min_value=22, max_value=515,
                                          node="H3 Export Continuous Latent"),
            validation.validate_int_range(vae_halo_frames, label="vae_halo_frames", min_value=0, max_value=102,
                                          node="H3 Export Continuous Latent"),
            validation.validate_int_range(vae_overlap_frames, label="vae_overlap_frames", min_value=0, max_value=102,
                                          node="H3 Export Continuous Latent"),
            validation.validate_float_range(seam_continuity, label="seam_continuity", min_value=0.0, max_value=1.0,
                                            node="H3 Export Continuous Latent"),
            validation.validate_choice(container, ("auto", *media.CONTAINERS.keys()), label="container",
                                       node="H3 Export Continuous Latent"),
            validation.validate_choice(audio_format, ("auto", *media.AUDIO_FORMATS.keys()), label="audio_format",
                                       node="H3 Export Continuous Latent"),
            validation.validate_float_range(
                vae_calibrator_strength, label="vae_calibrator_strength", min_value=0.0, max_value=1.0,
                node="H3 Export Continuous Latent",
            ),
            validation.validate_choice(profile, ("auto", *delivery.DELIVERY_PROFILES.keys()), label="profile",
                                       node="H3 Export Continuous Latent"),
            validation.validate_int_range(video_bitrate, label="video_bitrate", min_value=0, max_value=200000000,
                                          node="H3 Export Continuous Latent"),
            validation.validate_int_range(audio_bitrate, label="audio_bitrate", min_value=0, max_value=1024000,
                                          node="H3 Export Continuous Latent"),
            validation.validate_choice(loudness_preset, (*delivery.LOUDNESS_PRESETS.keys(), "custom"),
                                       label="loudness_preset", node="H3 Export Continuous Latent"),
            validation.validate_float_range(loudness_target_lufs, label="loudness_target_lufs",
                                            min_value=-36.0, max_value=0.0, node="H3 Export Continuous Latent"),
            validation.validate_choice(audio_routing, delivery.AUDIO_ROUTING_MODES, label="audio_routing",
                                       node="H3 Export Continuous Latent"),
            validation.validate_float_range(generated_gain_db, label="generated_gain_db",
                                            min_value=-60.0, max_value=24.0, node="H3 Export Continuous Latent"),
            validation.validate_float_range(soundtrack_gain_db, label="soundtrack_gain_db",
                                            min_value=-60.0, max_value=24.0, node="H3 Export Continuous Latent"),
            validation.validate_choice(stem_format, delivery.STEM_FORMATS, label="stem_format",
                                       node="H3 Export Continuous Latent"),
            validation.validate_choice(subtitle_format, subtitles.SUBTITLE_SIDECAR_FORMATS,
                                       label="subtitle_format", node="H3 Export Continuous Latent"),
            validation.validate_choice(subtitle_source, subtitles.SUBTITLE_SOURCES,
                                       label="subtitle_source", node="H3 Export Continuous Latent"),
            validation.validate_int_range(in_frame, label="in_frame", min_value=-1, max_value=10000000,
                                          node="H3 Export Continuous Latent"),
            validation.validate_int_range(out_frame, label="out_frame", min_value=-1, max_value=10000000,
                                          node="H3 Export Continuous Latent"),
        ]
        if name is not None:
            if not isinstance(name, str):
                checks.append("H3 Export Continuous Latent: name must be a string.")
            else:
                checks.append(validation.validate_callable(store.validate_name, name))
        if output_suffix is not None:
            if not isinstance(output_suffix, str):
                checks.append("H3 Export Continuous Latent: output_suffix must be a string.")
            else:
                checks.append(validation.validate_callable(_sanitize_suffix, output_suffix))
        if timeline is not None:
            if not isinstance(timeline, str):
                checks.append(
                    validation.validate_timeline_json(timeline, rules.parse, node="H3 Export Continuous Latent")
                )
            elif timeline.strip():
                checks.append(
                    validation.validate_timeline_json(timeline, rules.parse, node="H3 Export Continuous Latent")
                )
            elif bool(export_subtitles) or bool(burn_in_captions):
                checks.append(
                    "H3 Export Continuous Latent: timeline JSON is required when "
                    "export_subtitles or burn_in_captions is enabled."
                )
        if validation.first_error(*checks) is True:
            delivery_params = _node_delivery_params(
                profile=profile,
                codec=codec,
                container=container,
                crf=crf,
                video_bitrate=video_bitrate,
                audio_format=audio_format,
                audio_bitrate=audio_bitrate,
                audio_routing=audio_routing,
                generated_gain_db=generated_gain_db,
                soundtrack_gain_db=soundtrack_gain_db,
                audio_clip_protection=audio_clip_protection,
                loudness_preset=loudness_preset,
                loudness_target_lufs=loudness_target_lufs,
                export_stems=export_stems,
                stem_format=stem_format,
                export_subtitles=export_subtitles,
                subtitle_format=subtitle_format,
                subtitle_source=subtitle_source,
                subtitle_include_speakers=subtitle_include_speakers,
                burn_in_captions=burn_in_captions,
                in_frame=in_frame,
                out_frame=out_frame,
            )
            # Preserve linked (None) inputs vs explicit "auto" so linked inputs do not
            # trigger false cross-field rejections against unresolved peer values.
            if container is None:
                delivery_params["audio_format"] = None
            norm_container = delivery_params.get("container")
            if delivery_params.get("codec") is None and delivery_params.get("profile") is None and norm_container is not None:
                delivery_params["codec"] = media.CONTAINERS[norm_container]["video_codecs"][0]
            if loudness_target_lufs is None:
                delivery_params.pop("loudness_preset", None)
            if in_frame is None or out_frame is None:
                delivery_params.pop("in_frame", None)
                delivery_params.pop("out_frame", None)
            checks.append(
                validation.validate_callable(
                    delivery.resolve_delivery_spec,
                    delivery_params,
                    default_crf=delivery.DEFAULT_CRF,
                    check_available=False,
                )
            )
        return validation.first_error(*checks)

    @classmethod
    def execute(
        cls,
        name,
        vae,
        crf,
        codec,
        audio_normalize,
        audio_vae=None,
        first_segment=1,
        last_segment=0,
        output_suffix="_continuous",
        container="auto",
        audio_format="auto",
        audio_core_ticks=audio_halo.DEFAULT_CORE_TICKS,
        audio_halo_ticks=audio_halo.DEFAULT_HALO_TICKS,
        loop_trim=False,
        vae_streaming="auto",
        vae_chunk_frames=vae_streaming_fusion.DEFAULT_VAE_CHUNK_FRAMES,
        vae_halo_frames=vae_streaming_fusion.DEFAULT_VAE_HALO_FRAMES,
        vae_overlap_frames=vae_streaming_fusion.DEFAULT_VAE_OVERLAP_FRAMES,
        seam_continuity=vae_streaming_fusion.DEFAULT_SEAM_CONTINUITY,
        vae_calibrator_strength=0.0,
        profile="auto",
        video_bitrate=0,
        audio_bitrate=0,
        loudness_preset="off",
        loudness_target_lufs=0.0,
        audio_routing="replace",
        generated_gain_db=0.0,
        soundtrack_gain_db=0.0,
        audio_clip_protection=True,
        export_stems=False,
        stem_format="wav",
        export_subtitles=False,
        subtitle_format="srt",
        subtitle_source="both",
        subtitle_include_speakers=False,
        burn_in_captions=False,
        in_frame=-1,
        out_frame=-1,
        timeline="",
    ) -> io.NodeOutput:
        folder = store.sequence_dir(sequences_root(), name)
        seq_name = os.path.basename(folder)
        params = _node_delivery_params(
            profile=profile,
            codec=codec,
            container=container,
            crf=crf,
            video_bitrate=video_bitrate,
            audio_format=audio_format,
            audio_bitrate=audio_bitrate,
            audio_routing=audio_routing,
            generated_gain_db=generated_gain_db,
            soundtrack_gain_db=soundtrack_gain_db,
            audio_clip_protection=audio_clip_protection,
            loudness_preset=loudness_preset,
            loudness_target_lufs=loudness_target_lufs,
            export_stems=export_stems,
            stem_format=stem_format,
            export_subtitles=export_subtitles,
            subtitle_format=subtitle_format,
            subtitle_source=subtitle_source,
            subtitle_include_speakers=subtitle_include_speakers,
            burn_in_captions=burn_in_captions,
            in_frame=in_frame,
            out_frame=out_frame,
        )
        video_path, info = export_continuous_latent(
            folder,
            seq_name,
            vae,
            audio_vae=audio_vae,
            crf=crf,
            codec=params["codec"],
            profile=params["profile"],
            audio_normalize=audio_normalize,
            first_segment=first_segment,
            last_segment=last_segment,
            output_suffix=output_suffix,
            container=params["container"],
            video_bitrate=params["video_bitrate"],
            audio_format=params["audio_format"],
            audio_bitrate=params["audio_bitrate"],
            audio_routing=params["audio_routing"],
            generated_gain_db=params["generated_gain_db"],
            soundtrack_gain_db=params["soundtrack_gain_db"],
            audio_clip_protection=params["audio_clip_protection"],
            loudness_preset=params["loudness_preset"],
            loudness_target_lufs=params.get("loudness_target_lufs"),
            export_stems=params["export_stems"],
            stem_format=params["stem_format"],
            export_subtitles=params["export_subtitles"],
            subtitle_format=params["subtitle_format"],
            subtitle_source=params["subtitle_source"],
            subtitle_include_speakers=params["subtitle_include_speakers"],
            burn_in_captions=params["burn_in_captions"],
            in_frame=params.get("in_frame"),
            out_frame=params.get("out_frame"),
            timeline=timeline,
            audio_core_ticks=audio_core_ticks,
            audio_halo_ticks=audio_halo_ticks,
            loop_trim=loop_trim,
            vae_streaming=vae_streaming,
            vae_chunk_frames=vae_chunk_frames,
            vae_halo_frames=vae_halo_frames,
            vae_overlap_frames=vae_overlap_frames,
            seam_continuity=seam_continuity,
            vae_calibrator_strength=vae_calibrator_strength,
            check_cancel=check_interrupted,
        )
        return io.NodeOutput(video_path, info, ui=ui.PreviewText(info))


def _collect_video_chunks(chunks: Iterator[torch.Tensor]) -> torch.Tensor:
    """Consume a Video VAE chunk generator and guarantee it is closed on completion or interruption."""
    try:
        return torch.cat(list(chunks), dim=0)
    finally:
        close = getattr(chunks, "close", None)
        if callable(close):
            close()


def decode_context_av(
    samples: dict,
    vae,
    *,
    audio_vae=None,
    segment=None,
    audio_normalize: str = "raw",
    halo_ticks: int = audio_halo.DEFAULT_HALO_TICKS,
    core_ticks: int = audio_halo.DEFAULT_CORE_TICKS,
    video_output: str = "full_clip",
    vae_streaming: str = "auto",
    vae_chunk_frames: int = vae_streaming_fusion.DEFAULT_VAE_CHUNK_FRAMES,
    vae_halo_frames: int = vae_streaming_fusion.DEFAULT_VAE_HALO_FRAMES,
    vae_overlap_frames: int = vae_streaming_fusion.DEFAULT_VAE_OVERLAP_FRAMES,
    vae_calibrator_strength: float = 0.0,
    check_cancel: Callable[[], None] | None = None,
) -> tuple[torch.Tensor, dict | None, str]:
    """Decode one MiniMax H3 AV latent with Halo audio lookback and Phase-0 causal 3D-VAE streaming fusion."""
    if video_output not in CONTEXT_VIDEO_OUTPUT_MODES:
        raise ValueError(
            f"H3 Context AV Decode: video_output must be one of {CONTEXT_VIDEO_OUTPUT_MODES}, got {video_output!r}."
        )
    if audio_normalize not in audio_halo.AUDIO_NORMALIZE_MODES:
        raise ValueError(
            f"H3 Context AV Decode: audio_normalize must be one of {audio_halo.AUDIO_NORMALIZE_MODES}, got {audio_normalize!r}."
        )
    if vae_streaming not in vae_streaming_fusion.VAE_STREAMING_MODES:
        raise ValueError(
            f"H3 Context AV Decode: vae_streaming must be one of {vae_streaming_fusion.VAE_STREAMING_MODES}, got {vae_streaming!r}."
        )
    if check_cancel is not None:
        check_cancel()

    video, audio_latent = latents.split_h3_latent(samples, "H3 Context AV Decode")
    video, audio_latent = video[:1], audio_latent[:1]
    total_frames = timing.frames_for_tokens(int(video.shape[2]))

    context_frames = int(getattr(segment, "context_frames", 0) or 0) if segment is not None else 0
    cal_strength = float(vae_calibrator_strength or 0.0)
    if cal_strength > 0.0:
        _LOGGER.warning(
            "H3 Context AV Decode: vae_calibrator_strength=%.2f is deprecated and ignored; "
            "VAE calibration now runs strictly at encode time via H3C_Timeline settings.",
            cal_strength,
        )
    while vae is not None and type(vae).__name__ == "CalibratedVAEWrapper" and hasattr(vae, "_vae"):
        vae = vae._vae

    seq = getattr(segment, "sequence", None) if segment is not None else None
    prev_video = getattr(seq, "video", None) if seq is not None else None
    prev_audio = getattr(seq, "audio", None) if seq is not None else None
    prev_frames = 0
    if prev_video is not None and getattr(prev_video, "ndim", 0) == 5:
        prev_frames = timing.frames_for_tokens(int(prev_video.shape[2]))
    elif seq is not None and isinstance(getattr(seq, "base", None), dict):
        prev_frames = int(seq.base.get("frames") or 0)

    fsm = getattr(vae, "first_stage_model", None)
    is_noncausal = bool(getattr(fsm, "noncausal", False))
    is_native_temporal_fsm = (
        vae_streaming == "auto"
        and fsm is not None
        and not is_noncausal
        and all(
            hasattr(fsm, attr)
            for attr in ("_decode_temporal_chunks", "_adaptive_decode", "blend", "_finalize_pixels", "latents_mean", "latents_std", "decode_output_shape")
        )
    )
    vae_kw = {
        "vae_streaming": vae_streaming,
        "chunk_frames": int(vae_chunk_frames),
        "halo_frames": int(vae_halo_frames),
        "overlap_frames": int(vae_overlap_frames),
    }
    has_compat_prev_video = (
        prev_video is not None
        and getattr(prev_video, "ndim", 0) == 5
        and tuple(prev_video.shape[3:]) == tuple(video.shape[3:])
        and int(prev_video.shape[1]) == int(video.shape[1])
    )
    on_h3_ctx_grid = context_frames >= 5 and (context_frames % timing.GRID_STEP) == 5
    skipped_chunks = 0
    video_note = ""

    if video_output == "full_clip" or context_frames <= 0:
        if (
            context_frames == 5
            and not is_noncausal
            and has_compat_prev_video
            and int(prev_video.shape[2]) >= 7
        ):
            pre_v = prev_video[:1, :, -7:-2].to(device=video.device, dtype=video.dtype)
            warmed_v = torch.cat([pre_v, video], dim=2)
            dec_mode, chunks = iter_video_vae_chunks(vae, warmed_v, check_cancel=check_cancel, **vae_kw)
            images = _collect_video_chunks(chunks)[17 : 17 + total_frames]
            video_note = f"{dec_mode} (5-token seam warm-up)"
        elif (
            not is_native_temporal_fsm
            and not is_noncausal
            and on_h3_ctx_grid
            and int(vae_halo_frames) > 0
            and has_compat_prev_video
        ):
            ctx_tokens = timing.tokens_for_frames(context_frames)
            prev_head_len = int(prev_video.shape[2]) - ctx_tokens
            if prev_head_len >= 5:
                pre_v = prev_video[:1, :, :prev_head_len]
                dec_mode, chunks = iter_video_vae_chunks(vae, video, prepend_latent=pre_v, check_cancel=check_cancel, **vae_kw)
                images = _collect_video_chunks(chunks)[:total_frames]
                _, halo_blocks, _ = vae_streaming_fusion.resolve_block_geometry(
                    int(vae_chunk_frames), int(vae_halo_frames), int(vae_overlap_frames)
                )
                used_tok = 5 * min(halo_blocks, prev_head_len // 5)
                video_note = f"{dec_mode} ({used_tok}-token prev warm-up)"
            else:
                dec_mode, chunks = iter_video_vae_chunks(vae, video, check_cancel=check_cancel, **vae_kw)
                images = _collect_video_chunks(chunks)[:total_frames]
                video_note = dec_mode
        else:
            dec_mode, chunks = iter_video_vae_chunks(vae, video, check_cancel=check_cancel, **vae_kw)
            images = _collect_video_chunks(chunks)[:total_frames]
            video_note = dec_mode
    else:
        # Lightweight `new_frames_only` mode
        if is_noncausal and vae_streaming == "auto":
            dec_mode, chunks = iter_video_vae_chunks(vae, video, check_cancel=check_cancel, **vae_kw)
            images = _collect_video_chunks(chunks)[context_frames:total_frames]
            video_note = f"{dec_mode} (noncausal cropped to new frames)"
        elif on_h3_ctx_grid:
            ctx_tokens = timing.tokens_for_frames(context_frames)
            _, halo_blocks, _ = vae_streaming_fusion.resolve_block_geometry(
                int(vae_chunk_frames), int(vae_halo_frames), int(vae_overlap_frames)
            )
            eff_halo_blocks = 1 if is_native_temporal_fsm else max(1, halo_blocks)
            need_warm_tokens = 5 * eff_halo_blocks + 2
            if ctx_tokens >= need_warm_tokens:
                start_tok = ctx_tokens - need_warm_tokens
                skipped_chunks = start_tok // 5
                dec_mode, chunks = iter_video_vae_chunks(vae, video[:, :, start_tok:], check_cancel=check_cancel, **vae_kw)
                warmup_frames = timing.frames_for_tokens(need_warm_tokens)
                images = _collect_video_chunks(chunks)[warmup_frames:]
                video_note = f"{dec_mode} (skipped {skipped_chunks} carried {'chunk' if skipped_chunks == 1 else 'chunks'})"
            elif has_compat_prev_video and int(prev_video.shape[2]) >= 7:
                prev_head_len = int(prev_video.shape[2]) - ctx_tokens
                rem_blocks = max(1, eff_halo_blocks - (ctx_tokens - 2) // 5)
                pre_blocks = min(rem_blocks, max(0, prev_head_len // 5))
                if pre_blocks > 0:
                    pre_tok = 5 * pre_blocks
                    pre_v = prev_video[:1, :, prev_head_len - pre_tok : prev_head_len].to(
                        device=video.device, dtype=video.dtype
                    )
                    warmed_v = torch.cat([pre_v, video], dim=2)
                    dec_mode, chunks = iter_video_vae_chunks(vae, warmed_v, check_cancel=check_cancel, **vae_kw)
                    warmup_frames = timing.GRID_STEP * pre_blocks + context_frames
                    images = _collect_video_chunks(chunks)[warmup_frames:]
                    video_note = f"{dec_mode} ({pre_tok}-token prev warm-up)"
                else:
                    dec_mode, chunks = iter_video_vae_chunks(vae, video, check_cancel=check_cancel, **vae_kw)
                    images = _collect_video_chunks(chunks)[context_frames:total_frames]
                    video_note = dec_mode
            else:
                dec_mode, chunks = iter_video_vae_chunks(vae, video, check_cancel=check_cancel, **vae_kw)
                images = _collect_video_chunks(chunks)[context_frames:total_frames]
                video_note = dec_mode
        else:
            dec_mode, chunks = iter_video_vae_chunks(vae, video, check_cancel=check_cancel, **vae_kw)
            images = _collect_video_chunks(chunks)[context_frames:total_frames]
            video_note = dec_mode

    audio_out = None
    audio_note = "no audio_vae"
    if audio_vae is not None:
        if check_cancel is not None:
            check_cancel()
        sr = audio_halo._resolve_sample_rate(audio_vae)
        hop = audio_halo._resolve_hop(audio_vae, sr)
        carried_ticks = int(getattr(segment, "carried_ticks", 0) or 0) if segment is not None else 0
        carried_audio_start = int(getattr(segment, "carried_audio_start", 0) or 0) if segment is not None else 0
        carried_audio_source_start = (
            getattr(segment, "carried_audio_source_start", None) if segment is not None else None
        )
        allow_prev_audio_halo = (
            context_frames > 0
            and carried_ticks > 0
            and carried_audio_start == 0
            and prev_audio is not None
            and prev_frames >= context_frames
        )
        if allow_prev_audio_halo:
            if carried_audio_source_start is not None:
                tail_start = max(0, min(int(carried_audio_source_start), int(prev_audio.shape[-1])))
            else:
                tail_start = timing.audio_tail_start(prev_frames, int(prev_audio.shape[-1]), context_frames)
        else:
            tail_start = None
        if video_output == "full_clip" or context_frames <= 0:
            prepend_audio = (
                prev_audio[:1, ..., max(0, tail_start - int(halo_ticks)) : tail_start]
                if (tail_start is not None and tail_start > 0 and int(halo_ticks) > 0)
                else None
            )
            wave, sr = vae_streaming_fusion.decode_audio_halo_streaming(
                audio_vae,
                audio_latent,
                core_ticks=int(core_ticks),
                halo_ticks=int(halo_ticks),
                prepend_latent=prepend_audio,
                normalize=audio_normalize,
                check_cancel=check_cancel,
            )
            pre_used = min(int(halo_ticks), int(prepend_audio.shape[-1])) if prepend_audio is not None else 0
            audio_out = {"waveform": wave.unsqueeze(0), "sample_rate": sr}
            audio_note = f"halo={int(halo_ticks)} (prev_lookback={pre_used}), gain={audio_normalize}"
        else:
            start_sample = timing.sample_at_frame(context_frames, sr)
            want_samples = max(0, timing.sample_at_frame(total_frames, sr) - start_sample)
            start_tick = min(start_sample // hop, max(0, int(audio_latent.shape[-1]) - 1))
            local_offset = max(0, start_sample - start_tick * hop)

            cur_pre = audio_latent[:1, ..., max(0, start_tick - int(halo_ticks)) : start_tick]
            if start_tick < int(halo_ticks) and tail_start is not None and tail_start > 0:
                need_prev = int(halo_ticks) - start_tick
                prev_pre = prev_audio[:1, ..., max(0, tail_start - need_prev) : tail_start].to(
                    device=audio_latent.device, dtype=audio_latent.dtype
                )
                prepend_audio = torch.cat([prev_pre, cur_pre], dim=-1) if cur_pre.shape[-1] > 0 else prev_pre
            else:
                prepend_audio = cur_pre if cur_pre.shape[-1] > 0 else None

            raw_wave, sr = vae_streaming_fusion.decode_audio_halo_streaming(
                audio_vae,
                audio_latent[..., start_tick:],
                core_ticks=int(core_ticks),
                halo_ticks=int(halo_ticks),
                prepend_latent=prepend_audio,
                normalize="raw",
                check_cancel=check_cancel,
            )
            sliced = raw_wave[:, local_offset : local_offset + want_samples]
            wave = audio_halo.fit_audio_samples(
                sliced, want_samples, sr, tolerance_samples=max(hop, 800), check_cancel=check_cancel
            )
            if audio_normalize == "std5":
                wave = audio_halo.apply_std5_normalization(wave)
            pre_used = min(int(halo_ticks), int(prepend_audio.shape[-1])) if prepend_audio is not None else 0
            audio_out = {"waveform": wave.unsqueeze(0), "sample_rate": sr}
            audio_note = f"halo={int(halo_ticks)} (lookback={pre_used}), gain={audio_normalize}"

    info = (
        f"H3 Context AV Decode ({video_output}): {int(images.shape[0])} frames "
        f"({timing.seconds(int(images.shape[0])):.2f} s), video={video_note}, audio={audio_note}."
    )
    return images, audio_out, info


class H3C_ContextAVDecode(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_ContextAVDecode",
            display_name="H3 Context AV Decode",
            category=CATEGORY,
            description="Decode one MiniMax H3 AV latent with chunked BigVGAN Halo audio lookback and native raw gain "
                        "(matching H3 Export Continuous Latent without per-clip VAEDecodeAudio loudness jumps). "
                        "Use video_output='full_clip' (default) as a drop-in replacement for SeparateAVLatent + VAEDecode + "
                        "VAEDecodeAudio wired into H3 Save Segment, or 'new_frames_only' for lightweight preview.",
            inputs=[
                io.Latent.Input("samples", tooltip="MiniMax H3 sampler output nested AV latent."),
                io.Vae.Input("vae", tooltip="MiniMax H3 Video VAE."),
                io.Vae.Input("audio_vae", optional=True, tooltip="MiniMax H3 Audio VAE (BigVGAN)."),
                SegmentType.Input("segment", optional=True,
                                  tooltip="From H3 Timeline or H3 Continue: supplies context_frames and previous audio/video halo."),
                io.Combo.Input("audio_normalize", options=list(audio_halo.AUDIO_NORMALIZE_MODES), default="raw",
                               optional=True,
                               tooltip="raw (default): native BigVGAN [-1, 1] gain matching continuous export. "
                                       "std5: ComfyUI VAEDecodeAudio per-clip max(1, std*5) normalization."),
                io.Int.Input("halo_ticks", default=audio_halo.DEFAULT_HALO_TICKS, min=0, max=128, step=8,
                             optional=True, advanced=True,
                             tooltip="Overlap-discard audio halo ticks per side (40 = 1.0 s; >= 32 covers BigVGAN's ~30.5-tick half-RF)."),
                io.Int.Input("core_ticks", default=audio_halo.DEFAULT_CORE_TICKS, min=32, max=1024, step=32,
                             optional=True, advanced=True,
                             tooltip="Core 40 Hz ticks per BigVGAN chunk (256 = 6.4 s)."),
                io.Combo.Input("video_output", options=list(CONTEXT_VIDEO_OUTPUT_MODES), default="full_clip",
                               optional=True, advanced=True,
                               tooltip="full_clip: full segment length for H3 Save Segment / RIFE / upscalers; "
                                       "new_frames_only: lightweight 1-chunk-warmed decode of only new frames for fast preview."),
                io.Float.Input("vae_calibrator_strength", default=0.0, min=0.0, max=1.0, step=0.05,
                               optional=True, advanced=True,
                               tooltip="Deprecated (ignored): VAE calibration runs strictly at encode time via "
                                       "H3C_Timeline chain settings (vae_calibrator_strength). "
                                       "Kept for saved workflow compatibility."),
                io.Combo.Input("vae_streaming", options=list(vae_streaming_fusion.VAE_STREAMING_MODES), default="auto",
                               optional=True, advanced=True,
                               tooltip="auto: native ViT3D/Sol-H3 streaming or Phase-0 Warm-Halo + Hann Overlap-Add on generic/causal VAEs; "
                                       "overlap_add: force VRAM-bounded Phase-0 Warm-Halo + Hann Overlap-Add across vae.decode(); "
                                       "off: single-pass unchunked vae.decode()."),
                io.Int.Input("vae_chunk_frames", default=vae_streaming_fusion.DEFAULT_VAE_CHUNK_FRAMES,
                             min=22, max=515, step=17, optional=True, advanced=True,
                             tooltip="Phase-0-aligned (17m + 5) max frames per overlap-add Video VAE decode window (73 = 22 tokens)."),
                io.Int.Input("vae_halo_frames", default=vae_streaming_fusion.DEFAULT_VAE_HALO_FRAMES,
                             min=0, max=102, step=17, optional=True, advanced=True,
                             tooltip="Discarded causal warm-up frames before each non-initial Video VAE window (17 = 5 tokens)."),
                io.Int.Input("vae_overlap_frames", default=vae_streaming_fusion.DEFAULT_VAE_OVERLAP_FRAMES,
                             min=0, max=102, step=17, optional=True, advanced=True,
                             tooltip="Raised-Cosine (Hann) pixel cross-fade overlap frames between Video VAE windows (17 = 5 tokens)."),
            ],
            outputs=[
                io.Image.Output(display_name="images"),
                io.Audio.Output(display_name="audio"),
                io.String.Output(display_name="info"),
            ],
        )

    @classmethod
    def validate_inputs(
        cls,
        audio_normalize=None,
        halo_ticks=None,
        core_ticks=None,
        video_output=None,
        vae_streaming=None,
        vae_chunk_frames=None,
        vae_halo_frames=None,
        vae_overlap_frames=None,
        vae_calibrator_strength=None,
        **kwargs,
    ):
        return validation.first_error(
            validation.validate_choice(
                audio_normalize, audio_halo.AUDIO_NORMALIZE_MODES, label="audio_normalize",
                node="H3 Context AV Decode",
            ),
            validation.validate_int_range(halo_ticks, label="halo_ticks", min_value=0, max_value=128,
                                          node="H3 Context AV Decode"),
            validation.validate_int_range(core_ticks, label="core_ticks", min_value=32, max_value=1024,
                                          node="H3 Context AV Decode"),
            validation.validate_choice(
                video_output, CONTEXT_VIDEO_OUTPUT_MODES, label="video_output",
                node="H3 Context AV Decode",
            ),
            validation.validate_choice(
                vae_streaming, vae_streaming_fusion.VAE_STREAMING_MODES, label="vae_streaming",
                node="H3 Context AV Decode",
            ),
            validation.validate_int_range(vae_chunk_frames, label="vae_chunk_frames", min_value=22, max_value=515,
                                          node="H3 Context AV Decode"),
            validation.validate_int_range(vae_halo_frames, label="vae_halo_frames", min_value=0, max_value=102,
                                          node="H3 Context AV Decode"),
            validation.validate_int_range(vae_overlap_frames, label="vae_overlap_frames", min_value=0, max_value=102,
                                          node="H3 Context AV Decode"),
            validation.validate_float_range(
                vae_calibrator_strength, label="vae_calibrator_strength", min_value=0.0, max_value=1.0,
                node="H3 Context AV Decode",
            ),
        )

    @classmethod
    def fingerprint_inputs(cls, vae_calibrator_strength=0.0, **kwargs):
        return disk_cache.bundled_weight_fingerprint(
            "vae_calibrator",
            continuity_resolution.vae_calibrator_path,
            continuity_resolution.vae_calibrator_filename,
            vae_calibrator_strength,
        )

    @classmethod
    def execute(
        cls,
        samples,
        vae,
        audio_vae=None,
        segment=None,
        audio_normalize="raw",
        halo_ticks=audio_halo.DEFAULT_HALO_TICKS,
        core_ticks=audio_halo.DEFAULT_CORE_TICKS,
        video_output="full_clip",
        vae_streaming="auto",
        vae_chunk_frames=vae_streaming_fusion.DEFAULT_VAE_CHUNK_FRAMES,
        vae_halo_frames=vae_streaming_fusion.DEFAULT_VAE_HALO_FRAMES,
        vae_overlap_frames=vae_streaming_fusion.DEFAULT_VAE_OVERLAP_FRAMES,
        vae_calibrator_strength=0.0,
    ) -> io.NodeOutput:
        images, audio_out, info = decode_context_av(
            samples,
            vae,
            audio_vae=audio_vae,
            segment=segment,
            audio_normalize=audio_normalize,
            halo_ticks=halo_ticks,
            core_ticks=core_ticks,
            video_output=video_output,
            vae_streaming=vae_streaming,
            vae_chunk_frames=vae_chunk_frames,
            vae_halo_frames=vae_halo_frames,
            vae_overlap_frames=vae_overlap_frames,
            vae_calibrator_strength=vae_calibrator_strength,
            check_cancel=check_interrupted,
        )
        return io.NodeOutput(images, audio_out, info)
