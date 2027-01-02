"""Operations on MiniMax H3 audio+video latents."""

import math

import torch

import comfy.nested_tensor

from .latent_handover import ZeroVaeCarryWindow, offgrid_window_video, snap_zero_vae_carry_window
from .timing import (AUDIO_TICKS_PER_SECOND, FPS, GRID_STEP, audio_context_window, audio_tail_start,
                     cumulative_ticks_for_frames, frames_for_tokens, seam_overlap_ticks, ticks_for_frames,
                     tokens_for_frames)

AUDIO_LATENT_CROSSFADE_TICKS = 4
AUDIO_LATENT_EXACT_TOLERANCE = 1e-5


def split_h3_latent(latent, node):
    samples = latent["samples"]
    if (not getattr(samples, "is_nested", False) or len(samples.tensors) != 2 or samples.tensors[0].ndim != 5
            or samples.tensors[0].shape[1] != 24 or samples.tensors[1].ndim != 4):
        raise ValueError(f"{node} expects a MiniMax H3 audio+video latent")
    return samples.tensors[0], samples.tensors[1]


def pixel_size(video):
    return video.shape[4] * 16, video.shape[3] * 16


def context_noise_strengths(count, amplitude=0.4):
    """Pixel-noise strength per carried frame: a cosine from `amplitude` down to 0 at the last frame."""
    if count <= 1:
        return torch.zeros(count)
    return amplitude / 2 * (1 + torch.cos(torch.pi * torch.arange(count) / (count - 1)))


def context_noise_delta(vae, source_video, context_frames, amplitude=0.4, seed=0):
    """E(noisy) - E(clean) of the source's last `context_frames` decoded frames, after PrefixStream's paired context
    noise: adding it to the carried latent changes it by the noise's effect alone, without the VAE's round-trip error.
    The noise is seeded, so the same source gives the same delta."""
    if type(vae).__name__ == "CalibratedVAEWrapper" and hasattr(vae, "_vae"):
        vae = vae._vae
    images = vae.decode(source_video[:1])
    clean = images.reshape(-1, *images.shape[-3:])[-context_frames:, ..., :3].float()
    noise = torch.randn(clean.shape, generator=torch.Generator().manual_seed(seed)).to(clean)
    strengths = context_noise_strengths(clean.shape[0], amplitude).to(clean).view(-1, 1, 1, 1)
    noisy = (clean + strengths * noise).clamp(0, 1)
    delta = vae.encode(noisy).float() - vae.encode(clean).float()
    expected = tokens_for_frames(context_frames)
    if delta.shape[2] != expected or tuple(delta.shape[3:]) != tuple(source_video.shape[3:]):
        raise ValueError(f"context noise needs the H3 video VAE: got {tuple(delta.shape)} for {expected} carried steps")
    return delta


def extract_audio_guide(source_frames: int, source_audio: torch.Tensor, context_frames: int,
                        audio_context_frames: int = 0, *, cumulative_frames: int | None = None,
                        target_frames: int | None = None, target_ticks: int | None = None) -> tuple[torch.Tensor, int, int]:
    """Slice carried audio ticks for native `cond_audio` keyframe guidance: `(guide_audio, target_start_tick, ticks)`."""
    start, target_start, ticks = audio_context_window(
        source_frames, source_audio.shape[-1], context_frames, audio_context_frames,
        cumulative_frames=cumulative_frames, target_frames=target_frames, target_ticks=target_ticks,
    )
    guide_audio = source_audio[:1, ..., start:start + ticks]
    if guide_audio.shape[-1] != ticks:
        raise ValueError(f"H3 Timeline: the previous segment has only {source_audio.shape[-1]} audio ticks")
    return guide_audio.clone(), target_start, ticks


def inject_audio_guide(conditioning, audio_latent: torch.Tensor, target_start_tick: int = 0, *,
                       max_ticks: int | None = None):
    """Attach an audio-only `cond_audio` keyframe to `conditioning` without mutating caller dicts.

    `target_start_tick` is placed on H3's shared 40 Hz audio axis via `resolved_frame_index = target_start_tick * 24/40`
    so `MiniMaxH3Model`'s `FRAME_RESCALE * resolved_frame_index == target_start_tick`.
    """
    if conditioning is None or audio_latent is None or audio_latent.shape[-1] < 1:
        return conditioning
    clip_audio = audio_latent[:1].clone()
    if max_ticks is not None:
        avail = int(max_ticks) - int(target_start_tick)
        if avail < 1:
            return conditioning
        if clip_audio.shape[-1] > avail:
            clip_audio = clip_audio[..., :avail].clone()
    resolved_frame_index = 0 if target_start_tick == 0 else target_start_tick * (FPS / AUDIO_TICKS_PER_SECOND)
    keyframe = {"resolved_frame_index": resolved_frame_index, "audio_latent": clip_audio}
    out = []
    for embedding, meta in conditioning:
        new_meta = dict(meta)
        keyframes = list(meta.get("minimax_keyframes", []))
        keyframes.append(keyframe)
        new_meta["minimax_keyframes"] = keyframes
        out.append([embedding, new_meta])
    return out


def build_continuation(latent, source_video, source_audio, context_frames, carry_audio, node="H3 Continue", *, audio_context_frames=0,
                       noise_vae=None, audio_feather=0, audio_continuation="freeze", cumulative_frames=None):
    """Write the source's last `context_frames` frames into the start of `latent` and freeze them.

    Returns (latent, carried_video, carried_audio, carried_ticks); carried_audio is None and
    carried_ticks is 0 when `carry_audio` is off. When `audio_continuation == 'guide'`, video carry
    stays frozen while target audio stays free (`audio_mask = 1.0`, `carried_audio = None`, `carried_ticks = ticks`)
    for native `cond_audio` keyframe guidance. With `noise_vae`, the carried video gets the paired context noise.
    `audio_feather` lets the last carried audio ticks regenerate in freeze mode, rising by cosine to fully free;
    the returned carried_audio then holds only the frozen ticks.
    """
    if audio_continuation not in ("freeze", "guide"):
        raise ValueError(f"{node}: audio_continuation must be 'freeze' or 'guide', got {audio_continuation!r}")
    video, audio = split_h3_latent(latent, node)
    if "noise_mask" in latent:
        raise ValueError(f"{node}: the incoming latent already has a noise mask; combining masks is not supported")
    if source_video.shape[3:] != video.shape[3:]:
        raise ValueError("{}: resolution changed: the previous segment is {}x{}, this latent is {}x{}".format(
            node, *pixel_size(source_video), *pixel_size(video)))
    source_frames = frames_for_tokens(source_video.shape[2])
    frames = frames_for_tokens(video.shape[2])
    if context_frames > source_frames:
        raise ValueError(f"{node}: context_frames ({context_frames}) is longer than the previous segment ({source_frames} frames)")
    if context_frames >= frames:
        raise ValueError(f"{node}: this run has {frames} frames; it must be longer than context_frames ({context_frames})")

    tokens = tokens_for_frames(context_frames)
    carried_video = source_video[:1, :, -tokens:].to(device=video.device, dtype=video.dtype)
    if noise_vae is not None:
        delta = context_noise_delta(noise_vae, source_video, context_frames)
        carried_video = (carried_video.float() + delta.to(carried_video.device)).to(video.dtype)
    video = video.clone()
    video[:, :, :tokens] = carried_video
    video_mask = torch.ones((1, 1) + tuple(video.shape[2:]), device=video.device)
    video_mask[:, :, :tokens] = 0

    audio_mask = torch.ones((1, 1) + tuple(audio.shape[2:]), device=audio.device)
    carried_audio, ticks = None, 0
    if carry_audio:
        start, target_start, ticks = audio_context_window(
            source_frames, source_audio.shape[-1], context_frames, audio_context_frames,
            cumulative_frames=cumulative_frames, target_frames=frames, target_ticks=int(audio.shape[-1]),
        )
        end = target_start + ticks
        if audio.shape[-1] < end:
            raise ValueError(f"{node}: this latent has {audio.shape[-1]} audio ticks, fewer than the {end} to carry")
        if audio_continuation == "freeze":
            carried_audio = source_audio[:1, ..., start:start + ticks].to(device=audio.device, dtype=audio.dtype)
            if carried_audio.shape[-1] != ticks:
                raise ValueError(f"{node}: the previous segment has only {source_audio.shape[-1]} audio ticks")
            audio = audio.clone()
            audio[..., target_start:end] = carried_audio
            audio_mask[..., target_start:end] = 0
            feather = min(int(audio_feather), ticks)
            if feather:
                ramp = torch.arange(1, feather + 1, device=audio_mask.device, dtype=audio_mask.dtype)
                audio_mask[..., end - feather:end] = 0.5 - 0.5 * torch.cos(torch.pi * ramp / feather)
                carried_audio = carried_audio[..., :ticks - feather]
        else:
            if source_audio.shape[-1] < start + ticks:
                raise ValueError(f"{node}: the previous segment has only {source_audio.shape[-1]} audio ticks")

    out = dict(latent)
    out["samples"] = comfy.nested_tensor.NestedTensor((video, audio))
    out["noise_mask"] = comfy.nested_tensor.NestedTensor((video_mask, audio_mask))
    return out, carried_video, carried_audio, ticks


def build_ending(latent, source_video, source_audio, context_frames, carry_audio, start_frames=0, *,
                 audio_continuation="freeze"):
    """Freeze the next segment's opening overlap at this segment's end, keeping its start mask."""
    node = "H3 Timeline"
    if audio_continuation not in ("freeze", "guide"):
        raise ValueError(f"{node}: audio_continuation must be 'freeze' or 'guide', got {audio_continuation!r}")
    video, audio = split_h3_latent(latent, node)
    if source_video.shape[3:] != video.shape[3:]:
        raise ValueError(f"{node}: the next box has a different resolution; render it at this resolution first")
    tokens = tokens_for_frames(context_frames)
    start_tokens = tokens_for_frames(start_frames) if start_frames else 0
    if source_video.shape[2] < tokens:
        raise ValueError(f"{node}: the next box is shorter than its saved overlap")
    if start_tokens + tokens >= video.shape[2]:
        raise ValueError(f"{node}: this box is too short to keep both neighbors and generate new frames; lengthen it")
    masks = latent.get("noise_mask")
    if masks is None:
        video_mask = torch.ones((1, 1) + tuple(video.shape[2:]), device=video.device)
        audio_mask = torch.ones((1, 1) + tuple(audio.shape[2:]), device=audio.device)
    else:
        video_mask, audio_mask = (mask.clone() for mask in masks.tensors)
    ending_video = source_video[:1, :, :tokens].to(device=video.device, dtype=video.dtype)
    video = video.clone()
    video[:, :, -tokens:] = ending_video
    video_mask[:, :, -tokens:] = 0
    ending_audio = None
    if carry_audio and audio_continuation == "freeze":
        ticks = ticks_for_frames(context_frames)
        start = audio_tail_start(frames_for_tokens(video.shape[2]), audio.shape[-1], context_frames)
        if source_audio.shape[-1] < ticks or audio.shape[-1] < ticks:
            raise ValueError(f"{node}: not enough audio ticks to keep the next box's opening")
        if start < ticks_for_frames(start_frames):
            raise ValueError(f"{node}: this box is too short to keep both neighbors' audio; lengthen it")
        ending_audio = source_audio[:1, ..., :ticks].to(device=audio.device, dtype=audio.dtype)
        audio = audio.clone()
        audio[..., start:start + ticks] = ending_audio
        audio_mask[..., start:start + ticks] = 0
    out = dict(latent)
    out["samples"] = comfy.nested_tensor.NestedTensor((video, audio))
    out["noise_mask"] = comfy.nested_tensor.NestedTensor((video_mask, audio_mask))
    return out, ending_video, ending_audio


def pin_target_audio(latent, audio, audio_vae, node="H3 Timeline"):
    """Encode `audio` (`{waveform, sample_rate}`) via `audio_vae` and pin it into the target audio latent
    with `audio_mask = 0.0` (seg_t["audio"] = 1.0), preserving any existing `video_mask` and exact L/R stereo channels."""
    if audio_vae is None:
        raise ValueError(f"{node}: connect audio_vae to use pin_target_audio")
    from . import chunked_encode

    video, audio_lat = split_h3_latent(latent, node)
    expected_ticks = int(audio_lat.shape[-1])

    wave = audio["waveform"].detach().float().cpu()
    if wave.ndim == 3:
        wave = wave[0]
    elif wave.ndim == 1:
        wave = wave.unsqueeze(0)
    sr = int(audio["sample_rate"])

    # Preserve exact stereo L/R channel separation (e.g. Stereo-Stem AudioLock L=Vocals, R=Rhythm).
    pinned_audio = chunked_encode.encode_audio_chunked(
        audio_vae, wave, sr, frames_for_tokens(video.shape[2])
    )
    if pinned_audio.shape[-1] < expected_ticks:
        pinned_audio = torch.nn.functional.pad(pinned_audio, (0, expected_ticks - pinned_audio.shape[-1]))
    elif pinned_audio.shape[-1] > expected_ticks:
        pinned_audio = pinned_audio[..., :expected_ticks]
    pinned_audio = pinned_audio.to(device=audio_lat.device, dtype=audio_lat.dtype)

    masks = latent.get("noise_mask")
    if masks is not None and getattr(masks, "is_nested", False) and len(masks.tensors) == 2:
        video_mask = masks.tensors[0].clone()
    else:
        video_mask = torch.ones((1, 1) + tuple(video.shape[2:]), device=video.device)
    audio_mask = torch.zeros((1, 1) + tuple(pinned_audio.shape[2:]), device=pinned_audio.device, dtype=video_mask.dtype)

    out = dict(latent)
    out["samples"] = comfy.nested_tensor.NestedTensor((video.clone(), pinned_audio))
    out["noise_mask"] = comfy.nested_tensor.NestedTensor((video_mask, audio_mask))
    return out


def build_audio_patch(source_video: torch.Tensor, source_audio: torch.Tensor, in_tick: int, out_tick: int) -> dict:
    """Build an Arm D audio-only patch latent: freeze all video tokens (`0.0`) and unmask only `[in_tick:out_tick]`
    in the 40 Hz audio latent (`1.0` inside, `0.0` outside; strictly binary)."""
    if (not isinstance(source_video, torch.Tensor) or source_video.ndim != 5
            or source_video.shape[0] < 1 or source_video.shape[1] != 24 or source_video.shape[2] < 1):
        raise ValueError("H3 Timeline: build_audio_patch expects a 5D H3 video latent [B, 24, T, H, W]")
    if (not isinstance(source_audio, torch.Tensor) or source_audio.ndim != 4
            or source_audio.shape[0] < 1 or source_audio.shape[-1] < 1):
        raise ValueError("H3 Timeline: build_audio_patch expects a 4D H3 audio latent [B, C, 2, T_a]")
    if isinstance(in_tick, bool) or not isinstance(in_tick, int) or isinstance(out_tick, bool) or not isinstance(out_tick, int):
        raise ValueError("H3 Timeline: build_audio_patch tick bounds must be integers")
    total_ticks = int(source_audio.shape[-1])
    if not 0 <= in_tick < out_tick <= total_ticks:
        raise ValueError(
            f"H3 Timeline: audio patch ticks [{in_tick}, {out_tick}) are outside [0, {total_ticks})"
        )

    video = source_video[:1].clone()
    audio = source_audio[:1].clone()
    video_mask = torch.zeros((1, 1) + tuple(video.shape[2:]), device=video.device)
    audio_mask = torch.zeros((1, 1) + tuple(audio.shape[2:]), device=audio.device)
    audio_mask[..., in_tick:out_tick] = 1.0
    return {
        "samples": comfy.nested_tensor.NestedTensor((video, audio)),
        "noise_mask": comfy.nested_tensor.NestedTensor((video_mask, audio_mask)),
    }


def project_spatial_mask_to_latent(
    spatial_mask: dict,
    width: int,
    height: int,
    run_frames: int,
    *,
    start_clip_frame: int = 0,
    _slice_cache: dict | None = None,
) -> torch.Tensor:
    """Project a static or keyframed `spatial_mask` to the H3 video latent grid `[1, 1, T, H//16, W//16]`.

    Uses `16x` spatial max-pooling matching `pixel_size(video)` and max-pooling across each H3
    temporal token bucket (`FRAME_PER_TOKEN = (1, 4, 4, 4, 4)`), with optional `dilation_px`
    applied before downsampling and NO Gaussian feathering. Strictly binarizes output to `0.0` or `1.0`.
    """
    from collections import OrderedDict

    import numpy as np
    from . import stacks
    from .timing import FRAME_PER_TOKEN

    if width < 16 or height < 16 or width % 16 != 0 or height % 16 != 0:
        raise ValueError(f"H3 Timeline: spatial mask pixel size {width}x{height} must be multiples of 16")
    tokens = tokens_for_frames(run_frames)
    h_lat, w_lat = height // 16, width // 16

    keyframes = spatial_mask.get("keyframes")
    ordered_keyframes = sorted(keyframes, key=lambda kf: kf["frame"]) if keyframes else None
    image_cache: dict = {}
    slice_cache = _slice_cache if isinstance(_slice_cache, OrderedDict) else OrderedDict()

    def _frame_to_latent_slice(frame_num: float | None) -> np.ndarray:
        resolved_params = stacks._resolve_spatial_mask_key(
            spatial_mask,
            width,
            height,
            frame=frame_num,
            apply_feather=False,
            apply_dilation=True,
            ordered_keyframes=ordered_keyframes,
            image_cache=image_cache,
        )
        eval_key = resolved_params[2]
        cached_slice = stacks._lru_get(slice_cache, eval_key)
        if cached_slice is not None:
            return cached_slice

        luma = stacks.evaluate_spatial_mask_luma(
            spatial_mask,
            width,
            height,
            frame=frame_num,
            apply_feather=False,
            apply_dilation=True,
            _image_cache=image_cache,
            _ordered_keyframes=ordered_keyframes,
            _resolved_params=resolved_params,
            _copy_cached=False,
        )
        arr = np.asarray(luma, dtype=np.uint8)
        pooled = arr.reshape(h_lat, 16, w_lat, 16).max(axis=(1, 3))
        slice_bin = (pooled > 0).astype(np.float32)
        slice_bin.setflags(write=False)
        stacks._lru_put(slice_cache, eval_key, slice_bin)
        return slice_bin

    if not keyframes:
        single = _frame_to_latent_slice(None)
        grid = np.broadcast_to(single[None, None, None, :, :], (1, 1, tokens, h_lat, w_lat)).copy()
        return torch.from_numpy(grid)

    grid = np.zeros((1, 1, tokens, h_lat, w_lat), dtype=np.float32)
    run_frame = 0
    for token_idx in range(tokens):
        bucket_len = FRAME_PER_TOKEN[token_idx % 5]
        bucket_max = np.zeros((h_lat, w_lat), dtype=np.float32)
        for offset in range(bucket_len):
            clip_frame = start_clip_frame + run_frame + offset
            slice_bin = _frame_to_latent_slice(clip_frame)
            np.maximum(bucket_max, slice_bin, out=bucket_max)
        grid[0, 0, token_idx] = (bucket_max > 0.0).astype(np.float32)
        run_frame += bucket_len
    return torch.from_numpy(grid)


def apply_spatial_mask(
    latent: dict,
    base_video: torch.Tensor,
    spatial_video_mask: torch.Tensor,
    *,
    edit_start_token: int = 0,
    edit_end_token: int | None = None,
    node: str = "H3 Timeline",
) -> dict:
    """Copy the sliced `base_video` latent into the edit span of `latent["samples"]` and apply a
    strictly binary 5D `video_mask` (`0.0` frozen, `1.0` active) inside `latent["noise_mask"]`.

    Preserves any existing `0.0` prefix/suffix temporal pin masks and leaves `audio` / `audio_mask` untouched.
    """
    video, audio = split_h3_latent(latent, node)
    total_tokens = int(video.shape[2])
    if (
        not isinstance(base_video, torch.Tensor)
        or base_video.ndim != 5
        or base_video.shape[0] < 1
        or base_video.shape[1] != video.shape[1]
        or base_video.shape[2] != total_tokens
        or tuple(base_video.shape[3:]) != tuple(video.shape[3:])
    ):
        raise ValueError(
            f"{node}: apply_spatial_mask base_video shape {tuple(base_video.shape) if isinstance(base_video, torch.Tensor) else type(base_video)} "
            f"does not match target video latent {tuple(video.shape)}"
        )

    mask_t = spatial_video_mask
    if not isinstance(mask_t, torch.Tensor):
        raise ValueError(f"{node}: spatial_video_mask must be a torch.Tensor")
    if mask_t.ndim == 3:
        mask_t = mask_t.unsqueeze(0).unsqueeze(0)
    elif mask_t.ndim != 5:
        raise ValueError(f"{node}: spatial_video_mask must be 5D [1, 1, T, H, W], got {tuple(mask_t.shape)}")
    expected_spatial = (1, 1) + tuple(video.shape[2:])
    if tuple(mask_t.shape) != expected_spatial:
        raise ValueError(
            f"{node}: spatial_video_mask shape {tuple(mask_t.shape)} does not match {expected_spatial}"
        )

    start_tok = int(edit_start_token)
    end_tok = total_tokens if edit_end_token is None else int(edit_end_token)
    if not 0 <= start_tok <= end_tok <= total_tokens:
        raise ValueError(f"{node}: invalid edit token span [{start_tok}, {end_tok}) for {total_tokens} tokens")

    masks = latent.get("noise_mask")
    if masks is not None and getattr(masks, "is_nested", False) and len(masks.tensors) == 2:
        video_mask = masks.tensors[0].clone()
        audio_mask = masks.tensors[1].clone()
    else:
        video_mask = torch.ones((1, 1) + tuple(video.shape[2:]), device=video.device)
        audio_mask = torch.ones((1, 1) + tuple(audio.shape[2:]), device=audio.device)

    binary_mask = (mask_t.to(device=video_mask.device) > 0).to(dtype=video_mask.dtype)
    video = video.clone()
    if end_tok > start_tok:
        video[:, :, start_tok:end_tok] = base_video[:1, :, start_tok:end_tok].to(
            device=video.device, dtype=video.dtype
        )
        # Preserve existing 0.0 temporal pins; strictly binarize resulting edit-span entries to 0.0 or 1.0.
        combined = (video_mask[:, :, start_tok:end_tok] > 0) & (binary_mask[:, :, start_tok:end_tok] > 0)
        video_mask[:, :, start_tok:end_tok] = combined.to(dtype=video_mask.dtype)

    out = dict(latent)
    out["samples"] = comfy.nested_tensor.NestedTensor((video, audio.clone()))
    out["noise_mask"] = comfy.nested_tensor.NestedTensor((video_mask, audio_mask))
    return out


def window(video, audio, start, frames, vae=None, *, warm_halo=None, bias_cancel=None, prepend_video=None):
    """`frames` frames of a saved run from frame `start`, as a run of their own: (video latent, audio ticks).

    A run's latent restarts its temporal grid every 17 frames, so a window starting on such a boundary is an exact
    token slice. Any other start has no latent of its own: the covering chunks are decoded (with a preceding 1-chunk
    causal warm-up halo when available), the window is cut from the frames and encoded again with `vae`, applying
    paired VAE round-trip bias cancellation on real H3 video VAEs (or when `warm_halo` / `bias_cancel` are enabled).
    The audio ticks are cut at the window's own position."""
    tokens = tokens_for_frames(frames)
    total = frames_for_tokens(video.shape[2])
    if start < 0 or start + frames > total:
        raise ValueError(f"H3 Timeline: frames {start}-{start + frames} are outside the saved run's {total} frames")
    ticks = ticks_for_frames(frames)
    if audio.shape[-1] < ticks:
        raise ValueError(f"H3 Timeline: the saved run has {audio.shape[-1]} audio ticks, fewer than the {ticks} needed")
    tick = max(0, min(round(start * AUDIO_TICKS_PER_SECOND / FPS), audio.shape[-1] - ticks))
    audio_window = audio[:1, ..., tick:tick + ticks]
    if start % GRID_STEP == 0:
        first = start // GRID_STEP * 5
        return video[:1, :, first:first + tokens], audio_window
    if vae is None:
        raise ValueError("H3 Timeline: a window off the 17-frame grid needs the VAE to encode it again")
    has_real_vae = (
        getattr(vae, "first_stage_model", None) is not None
        or bool(getattr(vae, "supports_latent_handover", False))
    )
    use_warm = has_real_vae if warm_halo is None else bool(warm_halo)
    use_bias = has_real_vae if bias_cancel is None else bool(bias_cancel)
    encoded = offgrid_window_video(
        video,
        start,
        frames,
        vae,
        warm_halo=use_warm,
        bias_cancel=use_bias,
        prepend_video=prepend_video,
    )
    return encoded, audio_window


def drop_guides_before(conditioning, frame, end_frame=None):
    """Remove video guides in frozen start/end frames; preserves audio-only `cond_audio` guides.
    Returns (conditioning, count removed)."""
    if conditioning is None:
        return None, 0
    out, removed = [], 0
    for embedding, meta in conditioning:
        keyframes = meta.get("minimax_keyframes")
        if keyframes:
            kept = [
                kf for kf in keyframes
                if (kf.get("latent") is None and kf.get("audio_latent") is not None)
                or (kf["resolved_frame_index"] >= frame
                    and (end_frame is None or kf["resolved_frame_index"] < end_frame))
            ]
            removed = max(removed, len(keyframes) - len(kept))
            # the model treats any keyframe list as present, so an empty one must go entirely
            meta = {k: v for k, v in meta.items() if k != "minimax_keyframes"}
            if kept:
                meta["minimax_keyframes"] = kept
        out.append([embedding, meta])
    return out, removed


def carried_difference(video, audio, carried_video, carried_audio, at_end=False, *, audio_start=None):
    """Largest absolute change of the carried rows between H3 Continue and the sampler output."""
    if carried_video is None:
        return 0.0
    tokens = carried_video.shape[2]
    part = video[:1, :, -tokens:] if at_end else video[:1, :, :tokens]
    diff = (part.float().cpu() - carried_video.float().cpu()).abs().max().item()
    if carried_audio is not None:
        ticks = carried_audio.shape[-1]
        start = audio_start
        if start is None:
            start = audio_tail_start(frames_for_tokens(video.shape[2]), audio.shape[-1], frames_for_tokens(tokens)) if at_end else 0
        diff = max(diff, (audio[:1, ..., start:start + ticks].float().cpu() - carried_audio.float().cpu()).abs().max().item())
    return diff


def stitch_audio_latents(
    prev_audio: torch.Tensor,
    cur_audio: torch.Tensor,
    prev_frames: int,
    context_frames: int,
    *,
    crossfade_ticks: int = AUDIO_LATENT_CROSSFADE_TICKS,
    tolerance: float = AUDIO_LATENT_EXACT_TOLERANCE,
    prev_clip_ticks: int | None = None,
    cumulative_frames: int | None = None,
    cur_frames: int | None = None,
) -> tuple[torch.Tensor, bool]:
    """Join two continuing audio latents `[B, 32, 2, T]` on H3's 40 Hz grid with adaptive cosine crossfade.

    `prev_audio` may be an already-stitched cumulative scene latent; when `cumulative_frames` and
    `cur_frames` are provided, derives the seam overlap from the exact rational 24 fps -> 40 Hz
    cumulative tick target so multi-segment chains stay locked within 0.5 tick. When omitted, falls
    back to single-seam `audio_tail_start` using `prev_clip_ticks`.

    Returns `(stitched_audio, crossfaded)`. When the carried overlap matches within `tolerance` (standard
    frozen carry), concatenates bit-exact without modifying any tick. When overlaps diverge (`guide` mode,
    `audio_feather > 0`, `carry_audio=False`, or a 1-tick phase shift on legacy renders), applies a
    symmetric raised-cosine blend across up to `crossfade_ticks` ticks right before the seam.
    """
    prev = prev_audio[:1]
    cur = cur_audio[:1].to(device=prev.device, dtype=prev.dtype)
    if context_frames <= 0:
        return torch.cat([prev, cur], dim=-1), False
    if cumulative_frames is not None and cur_frames is not None:
        ov = seam_overlap_ticks(
            cumulative_frames,
            cur_frames,
            context_frames,
            prev_stitched_ticks=int(prev.shape[-1]),
            cur_ticks=int(cur.shape[-1]),
        )
        prev_head_end = int(prev.shape[-1])
    else:
        ov = ticks_for_frames(context_frames)
        if ov <= 0:
            return torch.cat([prev, cur], dim=-1), False
        last_clip_ticks = int(prev.shape[-1]) if prev_clip_ticks is None else int(prev_clip_ticks)
        local_tail_start = audio_tail_start(prev_frames, last_clip_ticks, context_frames)
        drop_tail = max(0, last_clip_ticks - (local_tail_start + ov))
        prev_head_end = max(0, int(prev.shape[-1]) - drop_tail)
    eff_ov = min(ov, prev_head_end, int(cur.shape[-1]))
    if eff_ov <= 0:
        return torch.cat([prev[..., :prev_head_end], cur], dim=-1), False

    prev_ov = prev[..., prev_head_end - eff_ov : prev_head_end]
    cur_ov = cur[..., :eff_ov]
    max_diff = float((prev_ov.float() - cur_ov.float()).abs().max())
    if max_diff <= tolerance:
        return torch.cat([prev[..., :prev_head_end], cur[..., eff_ov:]], dim=-1), False

    b = min(max(0, int(crossfade_ticks)), eff_ov)
    if b <= 0:
        return torch.cat([prev[..., :prev_head_end], cur[..., eff_ov:]], dim=-1), False
    t = (torch.arange(b, device=prev.device, dtype=torch.float32) + 0.5) / b
    w = (0.5 * (1.0 - torch.cos(math.pi * t))).view(1, 1, 1, b)
    blended = (
        (1.0 - w) * prev[..., prev_head_end - b : prev_head_end].float()
        + w * cur[..., eff_ov - b : eff_ov].float()
    ).to(prev.dtype)
    stitched = torch.cat([prev[..., : prev_head_end - b], blended, cur[..., eff_ov:]], dim=-1)
    return stitched, True


def stitch_scene_latents(
    parts,
    *,
    crossfade_ticks: int = AUDIO_LATENT_CROSSFADE_TICKS,
    tolerance: float = AUDIO_LATENT_EXACT_TOLERANCE,
) -> tuple[torch.Tensor, torch.Tensor | None, dict]:
    """Stitch one contiguous same-scene chain of `(video, audio, context_frames)` segments.

    Returns `(stitched_video, stitched_audio_or_none, stats)` where `stats` records `crossfaded_seams`
    and `exact_seams`. Unlike `join_chain`, allows `parts[0]` to carry a non-zero leading `context_frames`
    (for mid-chain exports or stale-lineage scene starts) while still requiring `context_frames > 0` for
    every continuation after `parts[0]`.
    """
    if not parts:
        raise ValueError("a chain needs at least one segment")
    videos = []
    stitched_audio = None
    prev_frames = 0
    prev_audio_ticks = 0
    cumulative_video_frames = 0
    prev_had_audio = False
    silent_frame_spans: list[tuple[int, int]] = []
    crossfaded_seams = 0
    exact_seams = 0

    def _record_silent_span(start_f: int, end_f: int) -> None:
        if end_f <= start_f:
            return
        if silent_frame_spans and silent_frame_spans[-1][1] == start_f:
            silent_frame_spans[-1] = (silent_frame_spans[-1][0], end_f)
        else:
            silent_frame_spans.append((start_f, end_f))

    for position, (video, audio, context) in enumerate(parts):
        if position and not context:
            raise ValueError(f"segment {position + 1} is a cut, not a continuation; only continuing segments join")
        if video.shape[3:] != parts[0][0].shape[3:]:
            raise ValueError("resolution changed inside the chain")
        cur_frames = frames_for_tokens(video.shape[2])
        tokens = tokens_for_frames(context) if (position and context) else 0
        videos.append(video[:1, :, tokens:])
        prev_cumulative = cumulative_video_frames
        new_frames = cur_frames if position == 0 else max(0, cur_frames - context)
        next_cumulative = prev_cumulative + new_frames

        if audio is not None:
            cur_a = audio[:1]
            if stitched_audio is None:
                if prev_cumulative > 0:
                    prefix_ticks = cumulative_ticks_for_frames(prev_cumulative)
                    prefix = torch.zeros(
                        (*cur_a.shape[:-1], prefix_ticks),
                        device=cur_a.device,
                        dtype=cur_a.dtype,
                    )
                    ov = seam_overlap_ticks(
                        prev_cumulative,
                        cur_frames,
                        context,
                        prev_stitched_ticks=prefix_ticks,
                        cur_ticks=int(cur_a.shape[-1]),
                    )
                    if ov >= 0:
                        eff_ov = min(ov, int(cur_a.shape[-1]))
                        stitched_audio = torch.cat([prefix, cur_a[..., eff_ov:]], dim=-1)
                    else:
                        extra = torch.zeros(
                            (*cur_a.shape[:-1], -ov),
                            device=cur_a.device,
                            dtype=cur_a.dtype,
                        )
                        stitched_audio = torch.cat([prefix, extra, cur_a], dim=-1)
                else:
                    stitched_audio = cur_a
            elif prev_had_audio:
                stitched_audio, faded = stitch_audio_latents(
                    stitched_audio,
                    cur_a,
                    prev_frames,
                    context,
                    crossfade_ticks=crossfade_ticks,
                    tolerance=tolerance,
                    prev_clip_ticks=prev_audio_ticks,
                    cumulative_frames=prev_cumulative,
                    cur_frames=cur_frames,
                )
                if faded:
                    crossfaded_seams += 1
                else:
                    exact_seams += 1
            else:
                cur_a = cur_a.to(device=stitched_audio.device, dtype=stitched_audio.dtype)
                ov = seam_overlap_ticks(
                    prev_cumulative,
                    cur_frames,
                    context,
                    prev_stitched_ticks=int(stitched_audio.shape[-1]),
                    cur_ticks=int(cur_a.shape[-1]),
                )
                if ov >= 0:
                    eff_ov = min(ov, int(cur_a.shape[-1]))
                    stitched_audio = torch.cat([stitched_audio, cur_a[..., eff_ov:]], dim=-1)
                else:
                    extra = torch.zeros(
                        (*stitched_audio.shape[:-1], -ov),
                        device=stitched_audio.device,
                        dtype=stitched_audio.dtype,
                    )
                    stitched_audio = torch.cat([stitched_audio, extra, cur_a], dim=-1)
            prev_audio_ticks = int(audio.shape[-1])
            prev_had_audio = True
        else:
            _record_silent_span(prev_cumulative, next_cumulative)
            if stitched_audio is not None:
                target_ticks = cumulative_ticks_for_frames(next_cumulative)
                pad_ticks = max(0, target_ticks - int(stitched_audio.shape[-1]))
                if pad_ticks > 0:
                    pad = torch.zeros(
                        (*stitched_audio.shape[:-1], pad_ticks),
                        device=stitched_audio.device,
                        dtype=stitched_audio.dtype,
                    )
                    stitched_audio = torch.cat([stitched_audio, pad], dim=-1)
            prev_had_audio = False

        cumulative_video_frames = next_cumulative
        prev_frames = cur_frames
    return torch.cat(videos, dim=2), stitched_audio, {
        "crossfaded_seams": crossfaded_seams,
        "exact_seams": exact_seams,
        "silent_frame_spans": silent_frame_spans,
    }


def join_chain(parts):
    """One H3 audio+video latent for a run of continuing segments: `parts` are (video, audio, context_frames) in
    order. Each segment after the first loses the leading latents it carried, so the result is the movie once, on
    the 5k+2 latent grid that windowed sampling needs, with adaptive 4-tick audio crossfade on diverged overlaps."""
    if not parts:
        raise ValueError("a chain needs at least one segment")
    if parts[0][2]:
        raise ValueError("the first segment of a chain must start fresh")
    video, audio, _ = stitch_scene_latents(parts)
    return comfy.nested_tensor.NestedTensor((video, audio))
