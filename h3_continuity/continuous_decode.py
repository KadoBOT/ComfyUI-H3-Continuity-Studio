"""Streaming scene-aware continuous latent master export and context-warmed single-clip AV decode.

Streaming temporal chunk decoding, adaptive audio latent stitching, and Halo audio continuation
follow public ideas from ComfyUI-MiniMaxH3-PrefixStream (MIT) and sfumato-ai/tela (MIT).
"""

from __future__ import annotations

import copy
import os
import re
import threading
from dataclasses import dataclass
from typing import Iterator

import av
import numpy as np
import torch

import comfy.model_management
from comfy_api.latest import io, ui
from comfy_api.latest._input_impl.video_types import set_video_color_properties

from . import audio_halo, latents, media, store, timing
from .nodes import CATEGORY, SegmentType, sequence_read_lock, sequences_root

EXPORT_AUDIO_NORMALIZE_MODES = ("raw", "film_std5")
_SUFFIX_SAFE_RE = re.compile(r"[^A-Za-z0-9_-]+")


@dataclass
class SceneRun:
    """One contiguous same-scene chain of saved segments sharing latent geometry and lineage."""

    entries: list[dict]
    leading_skip_frames: int
    played_frames: int


def _sanitize_suffix(suffix: str) -> str:
    cleaned = _SUFFIX_SAFE_RE.sub("", str(suffix or ""))
    if not cleaned:
        return "_continuous"
    return cleaned if cleaned.startswith(("_", "-")) else "_" + cleaned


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

    groups: list[list[dict]] = []
    for entry in entries:
        if not groups:
            groups.append([entry])
            continue
        prev = groups[-1][-1]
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

        if ctx <= 0 or lineage_break or res_break:
            groups.append([entry])
        else:
            if prev_played != prev_full_new:
                raise ValueError(
                    f"H3 Export Continuous Latent: segment {prev.get('index')} dropped generated frames "
                    f"({prev_played} played of {prev_full_new} new), so continuing segment {entry.get('index')} "
                    "cannot stitch continuously."
                )
            groups[-1].append(entry)

    runs: list[SceneRun] = []
    for group in groups:
        leading_skip = int(group[0].get("context_frames") or 0)
        total_played = sum(store.played_frames(e) for e in group)
        runs.append(SceneRun(entries=group, leading_skip_frames=leading_skip, played_frames=total_played))
    return runs


def _iter_temporal_stream(vae, fsm, z: torch.Tensor) -> Iterator[torch.Tensor]:
    """Path A: chunk-by-chunk temporal decode mirroring `MiniMaxH3VideoVAE.decode_temporal` in O(1) RAM."""
    device = getattr(vae, "device", z.device)
    dtype = getattr(vae, "vae_dtype", z.dtype)
    z_len = int(z.shape[2])
    total_frames = int(fsm.decode_output_shape(z.shape)[2])

    chunk_tokens = int(fsm.tokens_chunk_size)
    overlap_tokens = int(fsm.token_overlap)
    probe_t = min(z_len, chunk_tokens + overlap_tokens)
    if hasattr(vae, "prepare_decode"):
        vae.prepare_decode((1, int(z.shape[1]), probe_t, int(z.shape[3]), int(z.shape[4])))

    latents_mean = fsm.latents_mean.view(1, -1, 1, 1, 1).to(device=device, dtype=dtype)
    latents_std = fsm.latents_std.view(1, -1, 1, 1, 1).to(device=device, dtype=dtype)

    with comfy.model_management.cuda_device_context(device), torch.no_grad():
        if z_len == 1:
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


def _iter_noncausal_stream(vae, fsm, z: torch.Tensor, est_vram: int) -> Iterator[torch.Tensor]:
    """Path B1: stream blocks directly out of `NonCausalViT3DDecoder.iter_decode` without full-scene RAM buffer."""
    device = getattr(vae, "device", z.device)
    dtype = getattr(vae, "vae_dtype", z.dtype)
    if hasattr(vae, "prepare_decode"):
        vae.prepare_decode(tuple(z.shape), memory_required=est_vram)

    latents_mean = fsm.latents_mean.view(1, -1, 1, 1, 1).to(device=device, dtype=dtype)
    latents_std = fsm.latents_std.view(1, -1, 1, 1, 1).to(device=device, dtype=dtype)

    with comfy.model_management.cuda_device_context(device), torch.no_grad():
        still = z.shape[2] == 1
        z_in = z[:1].to(device=device, dtype=dtype) * latents_std + latents_mean
        if still:
            z_in = z_in.repeat(1, 1, int(fsm.decoder.block), 1, 1)
        for _f0, part in fsm.decoder.iter_decode(fsm.post_quant_conv(z_in)):
            px = fsm._finalize_pixels(part[:, :, :1] if still else part)
            yield px[0, :3].permute(1, 2, 3, 0).detach().float().cpu().contiguous()
            if still:
                break


def _iter_noncausal_windowed(vae, fsm, z: torch.Tensor, w_blocks: int, block: int) -> Iterator[torch.Tensor]:
    """Path B2: VRAM-bounded 3-block (15-token) overlapping super-windows for oversized `Sol-H3-VAE` scenes.

    Each non-final window discards its noisy outer trailing 5-token block (17 frames) and holds its penultimate
    5-token block (17 frames) as `overlap_tail`; the next window (starting 15 tokens earlier) discards its noisy
    outer leading 5-token block and linearly blends its interior second 5-token block against `overlap_tail`.
    """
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
            is_first = w_idx == 0
            is_last = w_idx == len(windows) - 1
            sub = z[:1, :, a:b]
            if hasattr(vae, "prepare_decode"):
                est = int(vae.memory_used_decode(sub.shape, dtype)) if hasattr(vae, "memory_used_decode") else None
                vae.prepare_decode(tuple(sub.shape), memory_required=est)
            sub_denorm = sub.to(device=device, dtype=dtype) * latents_std + latents_mean

            blocks_out: list[torch.Tensor] = []
            for _f0, part in fsm.decoder.iter_decode(fsm.post_quant_conv(sub_denorm)):
                px = fsm._finalize_pixels(part)[0, :3].permute(1, 2, 3, 0).detach().float().cpu().contiguous()
                blocks_out.append(px)
            del sub_denorm

            start_blk = 0 if is_first else 1
            if not is_first and overlap_tail is not None and start_blk < len(blocks_out):
                blended = _linear_blend_frames(overlap_tail, blocks_out[start_blk], int(blocks_out[start_blk].shape[0]))
                blocks_out[start_blk] = blended
                overlap_tail = None

            if is_last:
                for blk in blocks_out[start_blk:]:
                    yield blk
            else:
                # Hold penultimate block (index -2), discard noisy outer trailing block (index -1).
                emit_end = max(start_blk, len(blocks_out) - 2)
                for blk in blocks_out[start_blk:emit_end]:
                    yield blk
                if len(blocks_out) >= 2:
                    overlap_tail = blocks_out[-2]
            del blocks_out


def _iter_generic_vae_chunked(vae, z: torch.Tensor) -> Iterator[torch.Tensor]:
    """Path C: generic `vae.decode` fallback sliding 12-token (39-frame) windows with 5-frame overlap blend."""
    z_len = int(z.shape[2])
    window_tokens = 12
    step_tokens = 10
    overlap_frames = 5

    with torch.no_grad():
        if z_len <= window_tokens:
            px = vae.decode(z[:1])
            px = px.reshape(-1, *px.shape[-3:])[..., :3].detach().float().cpu().contiguous()
            yield px
            return

        dec_overlap: torch.Tensor | None = None
        t0 = 0
        while t0 < z_len:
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


def iter_video_vae_chunks(vae, video_latent: torch.Tensor) -> tuple[str, Iterator[torch.Tensor]]:
    """Return `(decoder_mode, chunk_iterator)` streaming float32 CPU `[F_chunk, H, W, 3]` frames in O(1) RAM."""
    if vae is None:
        raise ValueError("H3 Continuous Decode: vae is required.")
    z = video_latent[:1]
    fsm = getattr(vae, "first_stage_model", None)

    if (
        fsm is not None
        and not getattr(fsm, "noncausal", False)
        and all(
            hasattr(fsm, attr)
            for attr in ("_decode_temporal_chunks", "_adaptive_decode", "blend", "_finalize_pixels", "latents_mean", "latents_std", "decode_output_shape")
        )
    ):
        return "temporal_stream", _iter_temporal_stream(vae, fsm, z)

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
        probe_shape = (1, int(z.shape[1]), min(int(z.shape[2]), block), int(z.shape[3]), int(z.shape[4]))
        if hasattr(vae, "prepare_decode"):
            vae.prepare_decode(probe_shape)
        free_vram = (
            int(vae.patcher.get_free_memory(device))
            if hasattr(vae, "patcher") and hasattr(vae.patcher, "get_free_memory")
            else 16 * 1024**3
        )
        est = int(vae.memory_used_decode(z.shape, dtype)) if hasattr(vae, "memory_used_decode") else 0
        if est < int(0.85 * free_vram) or int(z.shape[2]) <= 4 * block:
            return "noncausal_stream", _iter_noncausal_stream(vae, fsm, z, est)
        # Choose largest block-aligned super-window W_blocks >= 4 fitting inside 0.70 * free_vram
        budget = int(0.70 * free_vram)
        max_blocks = max(4, (int(z.shape[2]) - 1) // block)
        w_blocks = 4
        for cand in range(4, max_blocks + 1):
            cand_est = int(vae.memory_used_decode((1, int(z.shape[1]), cand * block, int(z.shape[3]), int(z.shape[4])), dtype))
            if cand_est < budget:
                w_blocks = cand
            else:
                break
        return "noncausal_windowed", _iter_noncausal_windowed(vae, fsm, z, w_blocks, block)

    if not hasattr(vae, "decode"):
        raise ValueError("H3 Continuous Decode: vae must expose decode().")
    return "vae_chunked", _iter_generic_vae_chunked(vae, z)


def _mux_audio_chunked(container, stream, waveform: torch.Tensor, sample_rate: int) -> None:
    """Mux `[C, S]` float32 CPU audio in 1-second frames so AAC encoding stays O(1) memory."""
    arr = np.ascontiguousarray(waveform.float().cpu().numpy())
    channels, total = arr.shape[0], arr.shape[1]
    layout = media._layout(channels)
    pts = 0
    step = max(1, int(sample_rate))
    for s0 in range(0, total, step):
        chunk = np.ascontiguousarray(arr[:, s0 : min(total, s0 + step)])
        frame = av.AudioFrame.from_ndarray(chunk, format="fltp", layout=layout)
        frame.sample_rate = int(sample_rate)
        frame.pts = pts
        pts += chunk.shape[1]
        container.mux(stream.encode(frame))
    container.mux(stream.encode(None))


def _assemble_fallback_audio(folder: str, entries: list[dict], *, loop_trim: bool) -> tuple[torch.Tensor, int] | None:
    """Reuse saved segment waveforms via `media.assemble_entry_audio` when `audio_vae` is not connected."""
    items = []
    for idx, entry in enumerate(entries):
        sr = entry.get("audio_sample_rate")
        wave = store.load_waveform(folder, entry) if sr else None
        played = store.played_frames(entry)
        count = played - 1 if (loop_trim and idx == len(entries) - 1 and played > 1) else played
        break_seam = idx == 0 or int(entry.get("context_frames") or 0) <= 0
        items.append((entry, 0, count, played, wave, sr, break_seam))
    return media.assemble_entry_audio(items, loop_wrap=loop_trim)


def _collect_transparency_notes(manifest: dict, entries: list[dict]) -> list[str]:
    notes: list[str] = []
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
    non_latent_constructs = [
        label
        for key, label in (
            ("bridges", "bridges"),
            ("replacements", "replacements"),
            ("layers", "layers"),
            ("patches", "patches"),
            ("reference_audio", "reference_audio"),
        )
        if manifest.get(key)
    ]
    if non_latent_constructs:
        notes.append(
            f"Note: exported raw saved segment latents directly (ignoring {', '.join(non_latent_constructs)}; "
            "flatten clips first or use Studio's standard export to include pixel layers/bridges/patches/tracks)."
        )
    return notes


def export_continuous_latent(
    folder: str,
    name: str,
    vae,
    *,
    audio_vae=None,
    crf: int = 16,
    codec: str = "H.264",
    audio_normalize: str = "raw",
    first_segment: int = 1,
    last_segment: int = 0,
    output_suffix: str = "_continuous",
    audio_core_ticks: int = audio_halo.DEFAULT_CORE_TICKS,
    audio_halo_ticks: int = audio_halo.DEFAULT_HALO_TICKS,
    loop_trim: bool = False,
) -> tuple[str, str]:
    """Stream scene-partitioned stitched H3 latents directly to a PyAV MP4 in bounded RAM."""
    if codec not in media.CODECS:
        raise ValueError(f"H3 Export Continuous Latent: unknown codec {codec!r}; choose from {list(media.CODECS)}.")
    if audio_normalize not in EXPORT_AUDIO_NORMALIZE_MODES:
        raise ValueError(
            f"H3 Export Continuous Latent: audio_normalize must be one of {EXPORT_AUDIO_NORMALIZE_MODES}, got {audio_normalize!r}."
        )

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
    notes = _collect_transparency_notes(manifest, entries)

    # Determine output resolution from first scene's latent geometry (even-padded for yuv420p)
    first_video, first_audio = store.load_segment_latents(folder, scenes[0].entries[0])
    base_w, base_h = latents.pixel_size(first_video)
    out_width = base_w + (base_w % 2)
    out_height = base_h + (base_h % 2)
    has_latent_audio = first_audio is not None and audio_vae is not None
    del first_video, first_audio

    fallback_audio = None
    if audio_vae is None:
        fallback_audio = _assemble_fallback_audio(folder, entries, loop_trim=bool(loop_trim))
        if fallback_audio is not None:
            if audio_normalize == "film_std5":
                notes.append(
                    "audio_vae not connected: reused saved segment waveforms "
                    "(film_std5 skipped to avoid double normalization)."
                )
            else:
                notes.append("audio_vae not connected: reused saved segment waveforms.")

    sr = audio_halo._resolve_sample_rate(audio_vae) if has_latent_audio else (fallback_audio[1] if fallback_audio else 32000)
    will_mux_audio = has_latent_audio or (fallback_audio is not None)

    safe_suffix = _sanitize_suffix(output_suffix)
    dst_path = os.path.join(folder, f"{name}{safe_suffix}.mp4")
    tmp_path = os.path.join(folder, f".{name}{safe_suffix}.{threading.get_ident()}.tmp.mp4")

    total_written_frames = 0
    total_crossfaded = 0
    total_exact = 0
    decoder_modes: list[str] = []
    scene_waves: list[torch.Tensor] = []
    loop_extra_tail: torch.Tensor | None = None

    try:
        with av.open(tmp_path, mode="w") as container:
            video_stream = media._add_video_stream(
                container, timing.FPS, out_width, out_height, int(crf), color_space="sRGB", codec=codec
            )
            audio_stream = None
            if will_mux_audio:
                audio_channels = fallback_audio[0].shape[0] if fallback_audio is not None else 2
                audio_stream = container.add_stream("aac", rate=sr, layout=media._layout(audio_channels))
                audio_stream.bit_rate = media.AUDIO_BIT_RATE

            for s_idx, scene in enumerate(scenes):
                is_last_scene = s_idx == len(scenes) - 1
                parts = []
                for pos, entry in enumerate(scene.entries):
                    v, a = store.load_segment_latents(folder, entry)
                    ctx = int(entry.get("context_frames") or 0) if pos > 0 else 0
                    parts.append((v, a if has_latent_audio else None, ctx))

                scene_video, scene_audio, stats = latents.stitch_scene_latents(parts)
                del parts
                total_crossfaded += stats["crossfaded_seams"]
                total_exact += stats["exact_seams"]

                drop_head = scene.leading_skip_frames
                keep_frames = scene.played_frames
                if loop_trim and is_last_scene and keep_frames > 1:
                    keep_frames -= 1
                end_frame = drop_head + keep_frames

                dec_mode, chunk_iter = iter_video_vae_chunks(vae, scene_video)
                if dec_mode not in decoder_modes:
                    decoder_modes.append(dec_mode)

                cursor = 0
                for chunk in chunk_iter:
                    c_len = int(chunk.shape[0])
                    c_start = cursor
                    c_end = cursor + c_len
                    cursor = c_end
                    lo = max(c_start, drop_head)
                    hi = min(c_end, end_frame)
                    if hi <= lo:
                        del chunk
                        continue
                    sub = chunk[lo - c_start : hi - c_start]
                    for img in sub:
                        arr = (img[..., :3].float().clamp(0.0, 1.0) * 255.0).round().numpy().astype(np.uint8)
                        h_img, w_img = arr.shape[0], arr.shape[1]
                        if (h_img % 2) or (w_img % 2):
                            arr = np.pad(arr, ((0, h_img % 2), (0, w_img % 2), (0, 0)), mode="edge")
                        frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
                        frame = frame.reformat(
                            width=out_width,
                            height=out_height,
                            format=video_stream.pix_fmt,
                            dst_colorspace=video_stream.codec_context.colorspace,
                        )
                        set_video_color_properties(frame, "sRGB")
                        container.mux(video_stream.encode(frame))
                        total_written_frames += 1
                    del chunk, sub

                if has_latent_audio and scene_audio is not None:
                    raw_wave, wave_sr = audio_halo.decode_audio_halo(
                        audio_vae,
                        scene_audio,
                        core_ticks=int(audio_core_ticks),
                        halo_ticks=int(audio_halo_ticks),
                        normalize="raw",
                    )
                    sr = wave_sr
                    skip_s = timing.sample_at_frame(drop_head, sr)
                    if skip_s > 0:
                        raw_wave = raw_wave[:, skip_s:]
                    want_s = timing.sample_at_frame(keep_frames, sr)
                    if loop_trim and is_last_scene and raw_wave.shape[1] > want_s:
                        extra_want = max(timing.sample_at_frame(1, sr), round(media.LOOP_AUDIO_CROSSFADE_SECONDS * sr))
                        tail_slice = raw_wave[:, want_s : want_s + extra_want]
                        if tail_slice.shape[1] >= 2:
                            loop_extra_tail = tail_slice.clone()
                    fitted = audio_halo.fit_audio_samples(raw_wave, want_s, sr)
                    scene_waves.append(fitted)
                    del raw_wave

                del scene_video, scene_audio

            container.mux(video_stream.encode(None))

            if audio_stream is not None:
                if has_latent_audio and scene_waves:
                    max_ch = min(2, max(w.shape[0] for w in scene_waves))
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
                        media._declick_cut(full_wave, cut_pos, seg_len, total_s, sr)
                    if loop_trim:
                        full_wave = media.apply_loop_audio_crossfade(full_wave, sr, extra_tail=loop_extra_tail)
                    if audio_normalize == "film_std5":
                        full_wave = audio_halo.apply_std5_normalization(full_wave)
                    _mux_audio_chunked(container, audio_stream, full_wave, sr)
                elif fallback_audio is not None:
                    _mux_audio_chunked(container, audio_stream, fallback_audio[0], fallback_audio[1])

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
                                tooltip="Filename suffix inside the sequence folder (writes <name><suffix>.mp4)."),
                io.Int.Input("audio_core_ticks", default=audio_halo.DEFAULT_CORE_TICKS, min=32, max=1024, step=32,
                             optional=True, advanced=True,
                             tooltip="Core 40 Hz ticks decoded per BigVGAN chunk (256 = 6.4 s)."),
                io.Int.Input("audio_halo_ticks", default=audio_halo.DEFAULT_HALO_TICKS, min=0, max=128, step=8,
                             optional=True, advanced=True,
                             tooltip="Overlap-discard halo ticks per side (40 = 1.0 s; >= 32 covers BigVGAN's ~30.5-tick half-RF)."),
                io.Boolean.Input("loop_trim", default=False, optional=True, advanced=True,
                                 tooltip="Trim 1 wrap frame on the final scene and apply cyclic loop audio crossfade."),
            ],
            outputs=[
                io.String.Output(display_name="video_path"),
                io.String.Output(display_name="info"),
            ],
        )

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
        audio_core_ticks=audio_halo.DEFAULT_CORE_TICKS,
        audio_halo_ticks=audio_halo.DEFAULT_HALO_TICKS,
        loop_trim=False,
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
            audio_core_ticks=audio_core_ticks,
            audio_halo_ticks=audio_halo_ticks,
            loop_trim=loop_trim,
        )
        return io.NodeOutput(video_path, info, ui=ui.PreviewText(info))
