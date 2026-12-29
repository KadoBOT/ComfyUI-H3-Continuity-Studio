"""Streaming scene-aware continuous latent master export and context-warmed single-clip AV decode.

Streaming temporal chunk decoding, adaptive audio latent stitching, and Halo audio continuation
follow public ideas from ComfyUI-MiniMaxH3-PrefixStream (MIT) and sfumato-ai/tela (MIT).
"""

from __future__ import annotations

import copy
import json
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

from . import audio_halo, continuity_resolution, cut_transitions, disk_cache, latents, media, store, timeline as rules, timing, vae_streaming_fusion, validation, vram_fit
from .interrupt import check_interrupted
from .nodes import CATEGORY, SegmentType, sequence_read_lock, sequences_root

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
            and entry["carried_from"] != prev["created"]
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


def _coerce_nonneg_bytes(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    try:
        num = int(value)
    except (ValueError, OverflowError):
        return None
    return num if num >= 0 else None


def _coerce_positive_bytes(value) -> int | None:
    num = _coerce_nonneg_bytes(value)
    return num if num is not None and num > 0 else None


def _vae_vram_deduction_bytes(vae, device) -> int:
    """Return `(vae_in_reclaimable + vae_still_to_load)` bytes to deduct from `effective_free_vram`.

    - `vae_in_reclaimable`: bytes of `vae.patcher` that `vram_fit._comfy_reclaimable_bytes` actually added
      (`lm.model_loaded_memory()` on `device` when not `is_dynamic()`, or `loaded_size()` when Aimdo VBARs
      are enabled for a dynamic patcher). Untracked or non-Aimdo `is_dynamic()` patchers are excluded by
      `_comfy_reclaimable_bytes`, so they contribute 0 and are not double-subtracted.
    - `vae_still_to_load`: `max(0, model_size - loaded_size)` for VAE weights not yet resident on `device`
      that `load_models_gpu` will allocate in addition to decode activations.
    """
    patcher = getattr(vae, "patcher", None)
    if patcher is None:
        return 0

    if device is None:
        try:
            device = vram_fit._resolve_gpu_device(comfy.model_management, None)
        except Exception:
            device = None
    else:
        device = vram_fit.normalize_device(device)

    is_dynamic = False
    is_dyn_fn = getattr(patcher, "is_dynamic", None)
    if callable(is_dyn_fn):
        try:
            is_dynamic = bool(is_dyn_fn())
        except Exception:
            is_dynamic = False

    aimdo_enabled = False
    if is_dynamic:
        try:
            import comfy.memory_management as memory_management

            aimdo_enabled = bool(getattr(memory_management, "aimdo_enabled", False))
        except Exception:
            aimdo_enabled = False

    clm_loaded = 0
    try:
        for lm in list(getattr(comfy.model_management, "current_loaded_models", None) or ()):
            if not vram_fit.devices_match(device, getattr(lm, "device", None)):
                continue
            if getattr(lm, "model", None) is not patcher:
                continue
            mem = _coerce_positive_bytes(lm.model_loaded_memory())
            if mem is not None:
                clm_loaded += mem
    except Exception:
        clm_loaded = 0

    loaded_on_device: int | None = None
    loaded_size_fn = getattr(patcher, "loaded_size", None)
    if callable(loaded_size_fn):
        if vram_fit.devices_match(device, getattr(patcher, "load_device", None)):
            try:
                loaded_on_device = _coerce_nonneg_bytes(loaded_size_fn())
            except Exception:
                loaded_on_device = None
        else:
            loaded_on_device = 0

    effective_loaded = loaded_on_device if loaded_on_device is not None else clm_loaded

    if not is_dynamic:
        vae_in_reclaimable = clm_loaded
    elif aimdo_enabled:
        vae_in_reclaimable = effective_loaded
    else:
        vae_in_reclaimable = 0

    model_size = 0
    model_size_fn = getattr(patcher, "model_size", None)
    if callable(model_size_fn):
        try:
            ms = _coerce_positive_bytes(model_size_fn())
            if ms is not None:
                model_size = ms
        except Exception:
            model_size = 0

    vae_still_to_load = max(0, model_size - effective_loaded)
    return vae_in_reclaimable + vae_still_to_load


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
    try:
        eff_info = vram_fit.effective_free_vram(device)
    except Exception:
        eff_info = None
    if isinstance(eff_info, (tuple, list)) and len(eff_info) >= 1:
        eff_bytes = _coerce_positive_bytes(eff_info[0])
        if eff_bytes is not None:
            vae_deduction = _vae_vram_deduction_bytes(vae, device) if vae is not None else 0
            return max(1, eff_bytes - vae_deduction)

    get_free_memory = getattr(comfy.model_management, "get_free_memory", None)
    if not callable(get_free_memory):
        return _DEFAULT_FREE_VRAM_BYTES
    try:
        free = get_free_memory(device)
    except Exception:
        return _DEFAULT_FREE_VRAM_BYTES
    free_bytes = _coerce_positive_bytes(free)
    return free_bytes if free_bytes is not None else _DEFAULT_FREE_VRAM_BYTES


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


def _assemble_fallback_audio(
    folder: str,
    entries: list[dict],
    *,
    loop_trim: bool,
    scene_start_indices: set[int] | None = None,
) -> tuple[torch.Tensor, int] | None:
    """Reuse saved segment waveforms via `media.assemble_entry_audio` when `audio_vae` is not connected."""
    items = []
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
    return media.assemble_entry_audio(items, loop_wrap=loop_trim)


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
    if non_latent_constructs:
        notes.append(
            f"Note: exported raw saved segment latents directly (ignoring {', '.join(non_latent_constructs)}; "
            "flatten clips first or use Studio's standard export to include pixel layers/bridges/patches/tracks)."
        )
    return notes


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
) -> dict:
    """Read-only pre-flight validation for Studio Continuous Export without loading VAEs or writing files."""
    safe_suffix = _sanitize_suffix(output_suffix)
    try:
        spec = media.resolve_delivery_spec(
            {
                "profile": _normalize_auto(profile),
                "codec": _normalize_auto(codec),
                "container": _normalize_auto(container),
                "crf": crf,
                "video_bitrate": video_bitrate,
                "audio_format": _normalize_auto(audio_format),
                "audio_bitrate": audio_bitrate,
            },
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
    total_frames = sum(scene.played_frames for scene in scenes)
    scene_list = [
        {
            "first": int(scene.entries[0]["index"]),
            "last": int(scene.entries[-1]["index"]),
            "segments": [int(e["index"]) for e in scene.entries],
            "played_frames": int(scene.played_frames),
            "leading_skip_frames": int(scene.leading_skip_frames),
            **({"split_reason": scene.split_reason} if scene.split_reason else {}),
        }
        for scene in scenes
    ]
    return {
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
    }


_CALIBRATE_WINDOW_TOKENS = 25  # Phase-aligned multiple of 5 tokens (H3 5-token cycle)
_CALIBRATE_HALO_TOKENS = 1     # Matches 3-tap temporal Conv3d radius in H3LatentRoundtripCalibrator


def _calibrate_scene_video_windowed(
    scene_video: torch.Tensor,
    calibrator: Any,
    *,
    strength: float,
    vae: Any = None,
    window_tokens: int = _CALIBRATE_WINDOW_TOKENS,
    halo_tokens: int = _CALIBRATE_HALO_TOKENS,
    check_cancel: Callable[[], None] | None = None,
) -> torch.Tensor:
    """Calibrate stitched `scene_video` in bounded phase-aligned token windows to preserve O(1) RAM streaming."""
    squeeze_4d = scene_video.ndim == 4
    z5 = scene_video.unsqueeze(0) if squeeze_4d else scene_video
    t_total = int(z5.shape[2])
    if t_total <= 0 or float(strength) <= 0.0:
        return scene_video

    step = max(5, int(window_tokens))
    step = ((step + 4) // 5) * 5
    halo = max(0, int(halo_tokens))
    target_device = getattr(vae, "device", None)
    if target_device is None:
        target_device = z5.device

    chunks = []
    with torch.no_grad():
        for start in range(0, t_total, step):
            if check_cancel is not None:
                check_cancel()
            end = min(t_total, start + step)
            pad_left = min(halo, start)
            pad_right = min(halo, t_total - end)
            win_start = start - pad_left
            win_end = end + pad_right

            window = z5[:, :, win_start:win_end]
            if target_device is not None and window.device != target_device:
                window = window.to(device=target_device)
            calibrated = calibrator(
                window,
                abs_offset=win_start,
                strength=strength,
                preserve_prefix_tokens=0,
            )
            keep_end = (win_end - win_start) - pad_right
            core = calibrated[:, :, pad_left:keep_end]
            if core.device != z5.device or core.dtype != z5.dtype:
                core = core.to(device=z5.device, dtype=z5.dtype)
            elif hasattr(core, "cpu"):
                core = core.cpu()
            chunks.append(core)
            del window, calibrated

    out = chunks[0] if len(chunks) == 1 else torch.cat(chunks, dim=2)
    return out.squeeze(0) if squeeze_4d else out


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
    timeline: str | dict | rules.Timeline | None = None,
    vae_calibrator_strength: float = 0.0,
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
    while vae is not None and type(vae).__name__ == "CalibratedVAEWrapper" and hasattr(vae, "_vae"):
        vae = vae._vae
    norm_profile = _normalize_auto(profile)
    norm_codec = _normalize_auto(codec)
    if norm_codec is None and norm_profile is None:
        norm_codec = "H.264"
    spec = media.resolve_delivery_spec(
        {
            "profile": norm_profile,
            "codec": norm_codec,
            "container": _normalize_auto(container),
            "crf": crf,
            "video_bitrate": video_bitrate,
            "audio_format": _normalize_auto(audio_format),
            "audio_bitrate": audio_bitrate,
        },
        default_crf=int(crf),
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
    notes = _collect_transparency_notes(
        manifest,
        entries,
        scenes=scenes,
        parsed_timeline=parsed_timeline,
    )
    scene_start_indices = {int(s.entries[0]["index"]) for s in scenes if s.entries}

    # Determine output resolution from first scene's latent geometry (even-padded for yuv420p)
    first_video, first_audio = store.load_segment_latents(folder, scenes[0].entries[0])
    base_w, base_h = latents.pixel_size(first_video)
    out_width = base_w + (base_w % 2)
    out_height = base_h + (base_h % 2)
    has_latent_audio = first_audio is not None and audio_vae is not None
    del first_video, first_audio

    fallback_audio = None
    if audio_vae is None:
        fallback_audio = _assemble_fallback_audio(
            folder,
            entries,
            loop_trim=bool(loop_trim),
            scene_start_indices=scene_start_indices,
        )
        if fallback_audio is not None:
            if audio_normalize == "film_std5":
                notes.append(
                    "audio_vae not connected: reused saved segment waveforms "
                    "(film_std5 skipped to avoid double normalization)."
                )
            else:
                notes.append("audio_vae not connected: reused saved segment waveforms.")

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
    scene_waves: list[torch.Tensor] = []
    loop_extra_tail: torch.Tensor | None = None
    calibrator = None
    if cal_strength > 0.0:
        import sys as _sys
        lc_mod = _sys.modules.get("h3_continuity.learned_continuity")
        if lc_mod is None:
            from . import learned_continuity as lc_mod
        _, calibrator = lc_mod.load_vae_roundtrip_calibrator()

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

            for s_idx, scene in enumerate(scenes):
                if check_cancel is not None:
                    check_cancel()
                is_last_scene = s_idx == len(scenes) - 1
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

                drop_head = scene.leading_skip_frames
                keep_frames = scene.played_frames
                if loop_trim and is_last_scene and keep_frames > 1:
                    keep_frames -= 1
                end_frame = drop_head + keep_frames

                if has_latent_audio and scene_audio is not None:
                    if check_cancel is not None:
                        check_cancel()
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
                    skip_s = timing.sample_at_frame(drop_head, stream_sr)
                    if skip_s > 0:
                        raw_wave = raw_wave[:, skip_s:]
                    want_s = timing.sample_at_frame(keep_frames, stream_sr)
                    if loop_trim and is_last_scene and scene.played_frames > keep_frames:
                        full_want_s = timing.sample_at_frame(scene.played_frames, stream_sr)
                        fitted_full = audio_halo.fit_audio_samples(
                            raw_wave, full_want_s, stream_sr, tolerance_samples=tol, check_cancel=check_cancel
                        )
                        fitted = fitted_full[:, :want_s]
                        extra_want = max(timing.sample_at_frame(1, stream_sr), round(media.LOOP_AUDIO_CROSSFADE_SECONDS * stream_sr))
                        tail_slice = fitted_full[:, want_s : want_s + extra_want]
                        if tail_slice.shape[1] >= 2:
                            loop_extra_tail = tail_slice.clone()
                        del fitted_full
                    else:
                        fitted = audio_halo.fit_audio_samples(
                            raw_wave, want_s, stream_sr, tolerance_samples=tol, check_cancel=check_cancel
                        )
                    scene_waves.append(fitted)
                    del raw_wave
                del scene_audio

                if calibrator is not None:
                    scene_video = _calibrate_scene_video_windowed(
                        scene_video,
                        calibrator,
                        strength=cal_strength,
                        vae=vae,
                        check_cancel=check_cancel,
                    )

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
                            if high_bit_depth:
                                arr = (img[..., :3].float().clamp(0.0, 1.0) * 65535.0).round().numpy().astype(np.uint16)
                            else:
                                arr = (img[..., :3].float().clamp(0.0, 1.0) * 255.0).round().numpy().astype(np.uint8)
                            h_img, w_img = arr.shape[0], arr.shape[1]
                            if (h_img % 2) or (w_img % 2):
                                arr = np.pad(arr, ((0, h_img % 2), (0, w_img % 2), (0, 0)), mode="edge")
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

            if audio_stream is not None:
                if check_cancel is not None:
                    check_cancel()
                if has_latent_audio and scene_waves:
                    assert stream_sr is not None
                    max_ch = stream_audio_channels
                    norm_waves = [
                        w[:max_ch] if w.shape[0] >= max_ch else w.repeat(max_ch, 1)[:max_ch]
                        for w in scene_waves
                    ]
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
                    if loop_trim:
                        full_wave = media.apply_loop_audio_crossfade(full_wave, stream_sr, extra_tail=loop_extra_tail)
                    if audio_normalize == "film_std5":
                        full_wave = audio_halo.apply_std5_normalization(full_wave)
                    if target_audio_fmt == "aac":
                        _mux_audio_chunked(container_out, audio_stream, full_wave, stream_sr, check_cancel=check_cancel)
                    else:
                        media._mux_audio(container_out, audio_stream, full_wave, stream_sr, audio_format=target_audio_fmt)
                elif fallback_audio is not None:
                    fallback_sr = stream_sr or fallback_audio[1]
                    if target_audio_fmt == "aac":
                        _mux_audio_chunked(container_out, audio_stream, fallback_audio[0], fallback_sr, check_cancel=check_cancel)
                    else:
                        media._mux_audio(container_out, audio_stream, fallback_audio[0], fallback_sr, audio_format=target_audio_fmt)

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

    if written_path and len(entries) >= 2:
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

    scene_label = f"{len(scenes)} {'scene' if len(scenes) == 1 else 'scenes'}"
    ranges = ", ".join(
        f"{s.entries[0]['index']}" if len(s.entries) == 1 else f"{s.entries[0]['index']}-{s.entries[-1]['index']}"
        for s in scenes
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
                io.Combo.Input("codec", options=list(media.CODECS), default="H.264"),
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
                io.Combo.Input("container", options=["auto", *media.CONTAINERS.keys()], default="auto", optional=True, advanced=True,
                               tooltip="Output container format (auto chooses default container for the selected codec)."),
                io.Combo.Input("audio_format", options=["auto", *media.AUDIO_FORMATS.keys()], default="auto", optional=True, advanced=True,
                               tooltip="Audio stream codec (auto chooses default audio format for the container)."),
                io.Float.Input("vae_calibrator_strength", default=0.0, min=0.0, max=1.0, step=0.05,
                               optional=True, advanced=True,
                               tooltip="Opt-in bundled H3LatentRoundtripCalibrator pre-decode video latent calibration "
                                       "(0 = off, default export output unchanged)."),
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
        **kwargs,
    ):
        if (
            name is None
            or first_segment is None
            or last_segment is None
            or output_suffix is None
            or vae_calibrator_strength is None
            or isinstance(first_segment, bool)
            or isinstance(last_segment, bool)
            or isinstance(vae_calibrator_strength, bool)
        ):
            return float("nan")
        try:
            cal_strength = float(vae_calibrator_strength)
            if not math.isfinite(cal_strength):
                return float("nan")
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
        return (manifest_fp, first, last, tuple(stamps), safe_suffix, cal_strength, cal_fp)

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
        **kwargs,
    ):
        checks = [
            validation.validate_int_range(crf, label="crf", min_value=0, max_value=51,
                                          node="H3 Export Continuous Latent"),
            validation.validate_choice(codec, tuple(media.CODECS), label="codec",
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
        if validation.first_error(*checks) is True:
            norm_container = _normalize_auto(container)
            norm_audio_format = _normalize_auto(audio_format)
            if codec is not None and container is not None:
                checks.append(
                    validation.validate_callable(
                        media.resolve_delivery_spec,
                        {
                            "codec": codec,
                            "container": norm_container,
                            "audio_format": norm_audio_format,
                        },
                        check_available=False,
                    )
                )
            elif codec is None and norm_container is not None and norm_audio_format is not None:
                checks.append(
                    validation.validate_callable(
                        media.resolve_delivery_spec,
                        {
                            "codec": media.CONTAINERS[norm_container]["video_codecs"][0],
                            "container": norm_container,
                            "audio_format": norm_audio_format,
                        },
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
    ) -> io.NodeOutput:
        folder = store.sequence_dir(sequences_root(), name)
        seq_name = os.path.basename(folder)
        video_path, info = export_continuous_latent(
            folder,
            seq_name,
            vae,
            audio_vae=audio_vae,
            crf=crf,
            codec=codec,
            audio_normalize=audio_normalize,
            first_segment=first_segment,
            last_segment=last_segment,
            output_suffix=output_suffix,
            container=None if container == "auto" else container,
            audio_format=None if audio_format == "auto" else audio_format,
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
    calibrator = None
    if cal_strength > 0.0:
        import sys as _sys
        lc_mod = _sys.modules.get("h3_continuity.learned_continuity")
        if lc_mod is None:
            from . import learned_continuity as lc_mod
        _, calibrator = lc_mod.load_vae_roundtrip_calibrator()

    def _calibrate_video(z: torch.Tensor) -> torch.Tensor:
        if calibrator is None:
            return z
        with torch.no_grad():
            return calibrator(z, strength=cal_strength, preserve_prefix_tokens=0)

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
            warmed_v = _calibrate_video(torch.cat([pre_v, video], dim=2))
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
                dec_mode, chunks = iter_video_vae_chunks(vae, _calibrate_video(video), prepend_latent=_calibrate_video(pre_v), check_cancel=check_cancel, **vae_kw)
                images = _collect_video_chunks(chunks)[:total_frames]
                _, halo_blocks, _ = vae_streaming_fusion.resolve_block_geometry(
                    int(vae_chunk_frames), int(vae_halo_frames), int(vae_overlap_frames)
                )
                used_tok = 5 * min(halo_blocks, prev_head_len // 5)
                video_note = f"{dec_mode} ({used_tok}-token prev warm-up)"
            else:
                cal_video = _calibrate_video(video)
                dec_mode, chunks = iter_video_vae_chunks(vae, cal_video, check_cancel=check_cancel, **vae_kw)
                images = _collect_video_chunks(chunks)[:total_frames]
                video_note = dec_mode
        else:
            cal_video = _calibrate_video(video)
            dec_mode, chunks = iter_video_vae_chunks(vae, cal_video, check_cancel=check_cancel, **vae_kw)
            images = _collect_video_chunks(chunks)[:total_frames]
            video_note = dec_mode
    else:
        # Lightweight `new_frames_only` mode
        if is_noncausal and vae_streaming == "auto":
            cal_video = _calibrate_video(video)
            dec_mode, chunks = iter_video_vae_chunks(vae, cal_video, check_cancel=check_cancel, **vae_kw)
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
                cal_video = _calibrate_video(video)
                start_tok = ctx_tokens - need_warm_tokens
                skipped_chunks = start_tok // 5
                dec_mode, chunks = iter_video_vae_chunks(vae, cal_video[:, :, start_tok:], check_cancel=check_cancel, **vae_kw)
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
                    warmed_v = _calibrate_video(torch.cat([pre_v, video], dim=2))
                    dec_mode, chunks = iter_video_vae_chunks(vae, warmed_v, check_cancel=check_cancel, **vae_kw)
                    warmup_frames = timing.GRID_STEP * pre_blocks + context_frames
                    images = _collect_video_chunks(chunks)[warmup_frames:]
                    video_note = f"{dec_mode} ({pre_tok}-token prev warm-up)"
                else:
                    cal_video = _calibrate_video(video)
                    dec_mode, chunks = iter_video_vae_chunks(vae, cal_video, check_cancel=check_cancel, **vae_kw)
                    images = _collect_video_chunks(chunks)[context_frames:total_frames]
                    video_note = dec_mode
            else:
                cal_video = _calibrate_video(video)
                dec_mode, chunks = iter_video_vae_chunks(vae, cal_video, check_cancel=check_cancel, **vae_kw)
                images = _collect_video_chunks(chunks)[context_frames:total_frames]
                video_note = dec_mode
        else:
            cal_video = _calibrate_video(video)
            dec_mode, chunks = iter_video_vae_chunks(vae, cal_video, check_cancel=check_cancel, **vae_kw)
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
        allow_prev_audio_halo = (
            context_frames > 0
            and carried_ticks > 0
            and carried_audio_start == 0
            and prev_audio is not None
            and prev_frames >= context_frames
        )
        tail_start = (
            timing.audio_tail_start(prev_frames, int(prev_audio.shape[-1]), context_frames)
            if allow_prev_audio_halo
            else None
        )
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
                io.Float.Input("vae_calibrator_strength", default=0.0, min=0.0, max=1.0, step=0.05,
                               optional=True, advanced=True,
                               tooltip="Opt-in bundled H3LatentRoundtripCalibrator pre-decode video latent calibration "
                                       "(0 = off, default render output unchanged)."),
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
