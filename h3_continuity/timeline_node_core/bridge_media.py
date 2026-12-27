"""Bridge edge extraction, edit carry clips, audio pins, and FLF2VA bridge rendering."""

from .. import audio_tracks
from .. import bridges
from .. import conditioning
from .. import nodes as continuity
from .. import imported_videos
from comfy_api.latest import io
from .. import latents
import os
from .. import reference_replacements
from .. import timeline as rules
from .. import stacks
from .. import store
from .. import timing
from .helpers import (
    FULL_VIDEO_CRF,
    attach_soundtrack,
    selections,
)
from .media_frames import (
    _slice_audio_ticks,
)
from .status import (
    _status,
)

def _resolve_bridge_edge(
    folder,
    parsed,
    manifest,
    index,
    edge_frames,
    side,
    width,
    height,
    carry_audio,
    vae,
    audio_vae,
):
    """Extract `(edge_video, edge_audio, used_edited_edge)` for one side (`"before"` or `"after"`) of an insertion
    bridge.

    Fast-paths exact on-grid `.safetensors` slicing from the intact base take or a single active unfaded AI patch
    (zero VAE re-encode), and decodes + VAE-encodes from `stack@<clip_id>.mp4` via `stacks.ensure_clip_stack` when
    off-grid, faded-patched, frozen, or layered.
    """
    from fractions import Fraction
    import av
    import numpy as np
    import torch
    from .. import color as color_mod, media as media_mod

    if side not in ("before", "after"):
        raise ValueError(f"H3 Timeline: bridge edge side must be 'before' or 'after', got {side!r}")
    resolved = stacks._resolve_base_entry(folder, parsed, manifest, index)
    if resolved is None:
        raise ValueError(f"H3 Timeline: box {index + 1} has no rendered take for bridge")
    base_dir, base_entry = resolved

    edge_frames = int(edge_frames)
    trim_in, trim_end, _base_frames = stacks._box_trim(parsed, index)
    visible = max(0, trim_end - trim_in)
    if visible < edge_frames:
        raise ValueError(
            f"H3 Timeline: box {index + 1} plays only {visible} visible frames, fewer than the {edge_frames} needed"
        )
    if side == "before":
        edge_start_clip = trim_end - edge_frames
        edge_end_clip = trim_end
    else:
        edge_start_clip = trim_in
        edge_end_clip = trim_in + edge_frames

    freeze = stacks._box_freeze(parsed, index)
    clip_id = parsed.boxes[index].id
    has_layers = bool(clip_id in parsed.layers and parsed.layers[clip_id])
    active_patches = stacks._active_patches(folder, parsed, manifest, index, base_entry)
    edge_patches = [
        (p, p_dir, p_entry)
        for (p, p_dir, p_entry) in active_patches
        if p["out_frame"] > edge_start_clip and p["in_frame"] < edge_end_clip
    ]
    base_has_latents = store.has_segment_latents(base_dir, base_entry)
    base_ctx = int(base_entry.get("context_frames") or 0)
    start_l = base_ctx + edge_start_clip
    used_edited = (
        stacks.has_clip_edits(parsed, index)
        or has_layers
        or rules.dropped_frames(parsed, index) > 0
        or bool(edge_patches)
    )

    # Fast path 1: exact on-grid unpatched/unlayered/non-freeze edge directly from base `.safetensors` (zero VAE).
    if freeze is None and not has_layers and not edge_patches and base_has_latents and start_l >= 0 and start_l % timing.GRID_STEP == 0:
        base_v, base_a = store.load_segment_latents(base_dir, base_entry)
        if start_l + edge_frames <= timing.frames_for_tokens(base_v.shape[2]):
            edge_v, edge_a = latents.window(base_v, base_a, start_l, edge_frames)
            return edge_v, edge_a, used_edited

    # Fast path 2: single active unfaded AI patch covering the entire edge on the 17-frame grid (zero VAE).
    if freeze is None and not has_layers and len(edge_patches) == 1 and start_l >= 0:
        p, p_dir, p_entry = edge_patches[0]
        fade_in = int(p.get("fade_in") or 0)
        fade_out = int(p.get("fade_out") or 0)
        covers_edge = p["in_frame"] <= edge_start_clip and p["out_frame"] >= edge_end_clip
        fade_clear = (fade_in == 0 or p["in_frame"] + fade_in <= edge_start_clip) and (
            fade_out == 0 or p["out_frame"] - fade_out >= edge_end_clip
        )
        audio_mode = stacks.normalize_audio_mode(p.get("audio_mode"))
        if (
            p.get("kind") in ("ai_chunk", "keyframe_chunk")
            and audio_mode in ("keep_original", "regenerate")
            and covers_edge
            and fade_clear
            and p_entry is not None
            and store.has_segment_latents(p_dir, p_entry)
        ):
            patch_v, patch_a = store.load_segment_latents(p_dir, p_entry)
            patch_win = p_entry.get("patch_window") or (p_entry.get("timeline") or {}).get("patch_window") or {}
            is_full = bool(p_entry.get("latent_is_full_clip") or patch_win.get("is_full_clip", True))
            out_start_l = 0 if is_full else int(patch_win.get("output_start_l") or 0)
            patch_start_l = start_l - out_start_l
            patch_total = timing.frames_for_tokens(patch_v.shape[2])
            if 0 <= patch_start_l and patch_start_l % timing.GRID_STEP == 0 and patch_start_l + edge_frames <= patch_total:
                edge_v, patch_edge_a = latents.window(patch_v, patch_a, patch_start_l, edge_frames)
                if audio_mode == "keep_original" and base_has_latents:
                    _, base_a = store.load_segment_latents(base_dir, base_entry)
                    edge_a = _slice_audio_ticks(base_a, start_l, edge_frames)
                else:
                    edge_a = patch_edge_a
                return edge_v, edge_a, True

    # Fast path 2b: unedited imported clip -> encode ONLY the `edge_frames` edge window directly (no stack@ build).
    if freeze is None and not has_layers and not edge_patches and not base_has_latents and store.has_segment_media(base_dir, base_entry):
        if vae is None:
            raise ValueError(f"H3 Timeline: connect vae to extract bridge edge from imported clip {index + 1}")
        edge_v, edge_a, _ = imported_videos.encode_clip_window(
            base_dir, base_entry, edge_start_clip, edge_frames, width, height, vae, audio_vae,
            carry_audio=carry_audio,
        )
        return edge_v, edge_a, used_edited

    # General path 3: off-grid or composited edge from `stack@<clip_id>.mp4` encoded via `vae` (+ optional `audio_vae`).
    if vae is None:
        raise ValueError(
            f"H3 Timeline: connect vae to extract off-grid or composited bridge edge from clip {index + 1}"
        )
    stack_entry = stacks.ensure_clip_stack(folder, parsed, manifest, index, crf=FULL_VIDEO_CRF)
    if stack_entry is None or not stack_entry.get("video"):
        if freeze is None and not has_layers and not edge_patches and base_has_latents and start_l >= 0:
            base_v, base_a = store.load_segment_latents(base_dir, base_entry)
            edge_v, edge_a = latents.window(base_v, base_a, start_l, edge_frames, vae=vae)
            return edge_v, edge_a, used_edited
        raise ValueError(f"H3 Timeline: clip {index + 1} has no composited video for bridge")

    video_path = os.path.join(folder, stack_entry["video"]["file"])
    _, _, _, _, src_rate, src_space = media_mod._signature(video_path)
    src_count = media_mod._source_frames(video_path, 0, None)
    picks, _ = media_mod._picks(0, src_count, src_rate, Fraction(timing.FPS), Fraction(0))
    if not picks:
        raise ValueError(f"H3 Timeline: {os.path.basename(video_path)} has no frames for bridge")
    vis_len = max(1, visible)
    picks = (picks + picks[-1:] * vis_len)[:vis_len]
    if len(picks) < edge_frames:
        raise ValueError(
            f"H3 Timeline: clip {index + 1} plays only {len(picks)} visible frames, fewer than the {edge_frames} needed"
        )
    edge_picks = picks[-edge_frames:] if side == "before" else picks[:edge_frames]
    decoded = []
    pos, last_rgb = 0, None
    with av.open(video_path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            if pos >= len(edge_picks):
                break
            if number < edge_picks[pos]:
                continue
            last_rgb = media_mod._frame_to_rgb(frame, src_space, "sRGB", width, height, color_mod)
            while pos < len(edge_picks) and edge_picks[pos] == number:
                decoded.append(last_rgb)
                pos += 1
    while pos < len(edge_picks) and last_rgb is not None:
        decoded.append(last_rgb)
        pos += 1
    frames_t = torch.from_numpy(np.stack(decoded, axis=0)).float()
    edge_v = vae.encode(frames_t)
    if edge_v.ndim == 4:
        edge_v = edge_v.unsqueeze(0)
    edge_v = edge_v[:1]
    expected_tokens = timing.tokens_for_frames(edge_frames)
    if edge_v.ndim != 5 or edge_v.shape[1] != 24 or edge_v.shape[2] != expected_tokens:
        raise ValueError(
            f"H3 Timeline: VAE encoded bridge edge as {tuple(edge_v.shape)}, "
            f"expected (1, 24, {expected_tokens}, H/16, W/16)"
        )

    expected_ticks = timing.ticks_for_frames(edge_frames)
    audio_changed = (
        freeze is not None
        or has_layers
        or any(
            stacks.normalize_audio_mode(p.get("audio_mode")) != "keep_original"
            for p, _, _ in edge_patches
        )
    )
    if not carry_audio:
        edge_a = torch.zeros((1, 32, 2, expected_ticks), dtype=edge_v.dtype, device=edge_v.device)
    elif not audio_changed and base_has_latents and start_l >= 0:
        _, base_a = store.load_segment_latents(base_dir, base_entry)
        edge_a = _slice_audio_ticks(base_a, start_l, edge_frames)
    else:
        stack_sr = stack_entry.get("audio_sample_rate")
        stack_wave = store.load_waveform(folder, stack_entry) if stack_sr else None
        if stack_wave is not None and stack_sr:
            if audio_vae is None:
                raise ValueError(
                    f"H3 Timeline: connect audio_vae to carry composited bridge audio from clip {index + 1}"
                )
            vae_sr = int(getattr(audio_vae, "audio_sample_rate", 32000))
            wave = stack_wave.float().cpu()
            s_ctx = int(stack_entry.get("context_frames") or 0)
            if not stack_entry.get("stack"):
                p0 = timing.sample_at_frame(s_ctx + trim_in, int(stack_sr))
                want_vis = timing.sample_at_frame(vis_len, int(stack_sr))
                wave = wave[:, p0:p0 + want_vis]
            elif s_ctx > 0:
                p0 = timing.sample_at_frame(s_ctx, int(stack_sr))
                want_vis = timing.sample_at_frame(vis_len, int(stack_sr))
                wave = wave[:, p0:p0 + want_vis]
            want_src = timing.sample_at_frame(edge_frames, int(stack_sr))
            if wave.shape[1] >= want_src:
                wave = wave[:, -want_src:] if side == "before" else wave[:, :want_src]
            if int(stack_sr) != vae_sr:
                import comfy.audio
                wave = comfy.audio.resample(wave, int(stack_sr), vae_sr)
            wave = wave[:2] if wave.shape[0] >= 2 else wave.repeat(2, 1)
            want_samples = timing.sample_at_frame(edge_frames, vae_sr)
            if wave.shape[1] < want_samples:
                wave = torch.nn.functional.pad(wave, (0, want_samples - wave.shape[1]))
            elif wave.shape[1] > want_samples:
                wave = wave[:, -want_samples:] if side == "before" else wave[:, :want_samples]
            edge_a = audio_vae.encode(wave.unsqueeze(0).movedim(1, -1))[:1]
            if edge_a.shape[-1] < expected_ticks:
                edge_a = torch.nn.functional.pad(edge_a, (0, expected_ticks - edge_a.shape[-1]))
            elif edge_a.shape[-1] > expected_ticks:
                edge_a = edge_a[..., -expected_ticks:] if side == "before" else edge_a[..., :expected_ticks]
        else:
            edge_a = torch.zeros((1, 32, 2, expected_ticks), dtype=edge_v.dtype, device=edge_v.device)
    return edge_v, edge_a, True


def _resize_frames_srgb(frames, width, height):
    """Resize `[N, H, W, 3]` float32 sRGB tensor to `(width, height)` with `crop='disabled'` bilinear stretch."""
    import torch
    frames = frames[..., :3].float().cpu()
    if frames.ndim == 3:
        frames = frames.unsqueeze(0)
    if (frames.shape[2], frames.shape[1]) != (width, height):
        frames = torch.nn.functional.interpolate(
            frames.permute(0, 3, 1, 2), size=(height, width), mode="bilinear", align_corners=False
        ).permute(0, 2, 3, 1)
    return frames.clamp(0.0, 1.0)


def _extract_visible_frames_srgb(folder, parsed, manifest, clip_index, visible_indices, width, height, *, vae=None):
    """Extract clip `clip_index`'s visible frames `visible_indices` (24 fps timeline clock) as `[N, H, W, 3]`
    float32 sRGB `[0, 1]`, stretched (`crop='disabled'`) to `(width, height)`.

    For unedited native H3 clips, decodes raw ungraded Pass-1 frames directly from the saved `.safetensors` latent
    (or raw `_guide.png` / `_first_guide.png` for single endpoints) so bridges never suffer double-grading or
    HDR->SDR clipping from finished post-processed MP4s. Falls back to single-pass PyAV MP4 decoding (with
    highlight-preserving HDR->sRGB tone-mapping) for imported, layered, patched, or frozen clips."""
    from fractions import Fraction
    import av
    import numpy as np
    import torch
    from .. import color as color_mod, media as media_mod

    if not visible_indices:
        raise ValueError(f"H3 Timeline: clip {clip_index + 1} bridge frame extraction requires at least one frame")
    clip_id = parsed.boxes[clip_index].id
    base_pair = bridges._resolve_side(folder, parsed, manifest, clip_index)
    if base_pair is None:
        raise ValueError(f"H3 Timeline: clip {clip_index + 1} has no resolvable footage for bridge endpoint")
    base_dir, base_entry = base_pair
    trim_in, trim_end, _ = stacks._box_trim(parsed, clip_index)
    visible = max(1, trim_end - trim_in)
    clamped_vis = [max(0, min(visible - 1, int(idx))) for idx in visible_indices]

    has_layers = bool(clip_id in parsed.layers and parsed.layers[clip_id])
    freeze = stacks._box_freeze(parsed, clip_index)
    active_patches = stacks._active_patches(folder, parsed, manifest, clip_index, base_entry)
    has_visual_patches = any(
        p.get("kind") in ("ai_chunk", "keyframe_chunk", "take") and pe is not None
        for p, _, pe in active_patches
    )
    is_unedited_native = (
        not has_layers
        and freeze is None
        and not has_visual_patches
        and not base_entry.get("stack")
        and store.has_segment_latents(base_dir, base_entry)
    )

    if is_unedited_native:
        base_ctx = int(base_entry.get("context_frames") or 0)
        trim_start = int(base_entry.get("trim_start_frames") or 0)
        front = base_ctx + trim_start

        # Fast path A: saved raw Pass-1 endpoint PNGs (zero VAE decode for single-frame endpoints).
        if len(clamped_vis) == 1:
            vis_idx = clamped_vis[0]
            if trim_in == 0 and vis_idx == 0 and front == 0 and store.has_first_guide_frame(base_dir, base_entry):
                first_raw = store.load_first_guide_frame(base_dir, base_entry)
                if first_raw is not None:
                    return _resize_frames_srgb(first_raw, width, height)
            if (vis_idx == visible - 1 and trim_end == store.played_frames(base_entry)
                    and store.has_guide_frame(base_dir, base_entry)):
                guide_raw = store._load_frame(os.path.join(base_dir, base_entry["stem"] + "_guide.png"))
                if guide_raw is not None:
                    return _resize_frames_srgb(guide_raw, width, height)

        # Fast path B: decode minimal covering 17-frame chunks directly from raw Pass-1 `.safetensors`.
        if vae is not None and callable(getattr(vae, "decode", None)):
            l_indices = [front + trim_in + v for v in clamped_vis]
            lo, hi = min(l_indices), max(l_indices) + 1
            total_tokens = store.video_tokens(base_dir, base_entry)
            total_latent_frames = timing.frames_for_tokens(total_tokens)
            if total_tokens >= 2 and 0 <= lo and hi <= total_latent_frames:
                chunk = lo // timing.GRID_STEP
                spans = max(0, -(-(hi - chunk * timing.GRID_STEP - 5) // timing.GRID_STEP))
                start_tok = chunk * 5
                num_tok = spans * 5 + 2
                if start_tok + num_tok <= total_tokens:
                    covering = store.load_video_window(base_dir, base_entry, start_tok, num_tok)
                    pixels = vae.decode(covering)
                    pixels = pixels.reshape(-1, *pixels.shape[-3:])[..., :3].float().cpu()
                    base_f = chunk * timing.GRID_STEP
                    rel = [idx - base_f for idx in l_indices]
                    if all(0 <= r < pixels.shape[0] for r in rel):
                        return _resize_frames_srgb(pixels[rel], width, height)

    # Fallback path C: single-pass PyAV MP4 decode (imported, layered, patched, frozen, or no live VAE).
    video_path = None
    target_offset = trim_in
    if has_layers or freeze is not None or has_visual_patches:
        stack_entry = stacks.ensure_clip_stack(folder, parsed, manifest, clip_index, crf=FULL_VIDEO_CRF)
        if stack_entry is not None and isinstance(stack_entry.get("video"), dict) and stack_entry["video"].get("file"):
            cand = os.path.join(folder, stack_entry["video"]["file"])
            if os.path.isfile(cand):
                video_path = cand
                target_offset = 0

    if video_path is None:
        video_meta = base_entry.get("video") if isinstance(base_entry, dict) else None
        if not isinstance(video_meta, dict) or not video_meta.get("file"):
            raise ValueError(f"H3 Timeline: clip {clip_index + 1} has no video file for bridge endpoint")
        video_path = os.path.join(base_dir, video_meta["file"])
        if not os.path.isfile(video_path):
            raise ValueError(f"H3 Timeline: clip {clip_index + 1} video file is missing for bridge endpoint")

    _, _, _, _, src_rate, src_space = media_mod._signature(video_path)
    src_count = media_mod._source_frames(video_path, 0, None)
    picks, _ = media_mod._picks(0, src_count, src_rate, Fraction(timing.FPS), Fraction(0))
    if not picks:
        raise ValueError(f"H3 Timeline: {os.path.basename(video_path)} has no decodable frames for bridge")

    wanted_picks = [picks[min(target_offset + v, len(picks) - 1)] for v in clamped_vis]
    need = set(wanted_picks)
    max_pick = max(need)
    decoded = {}
    with av.open(video_path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            if number in need:
                decoded[number] = media_mod._frame_to_rgb(frame, src_space, "sRGB", width, height, color_mod)
            if number >= max_pick:
                break
    missing = [p for p in wanted_picks if p not in decoded]
    if missing:
        raise ValueError(f"H3 Timeline: could not decode frame {missing[0]} from {os.path.basename(video_path)}")
    return torch.from_numpy(np.stack([decoded[p] for p in wanted_picks], axis=0)).float().clamp(0.0, 1.0)


def _extract_visible_frame_srgb(folder, parsed, manifest, clip_index, visible_frame_index, width, height, *, vae=None):
    """Extract clip `clip_index`'s visible frame `visible_frame_index` (24 fps timeline clock) as `[1, H, W, 3]`
    float32 sRGB `[0, 1]`, stretched (`crop='disabled'`) to match full-video exports."""
    return _extract_visible_frames_srgb(folder, parsed, manifest, clip_index, [visible_frame_index], width, height, vae=vae)


def _extract_edit_carry_clip(folder, parsed, manifest, clip_index, start_vis, width, height, vae):
    """Extract `(clip_srgb [5, H, W, 3], clip_latent [1, 24, 2, H/16, W/16])` for an `edit` bridge's 5-frame
    surviving carry window `[start_vis .. start_vis + 4]` (24 fps visible clock).

    Zero-VAE path: when `clip_index` is an unedited native H3 clip at matching `(width, height)` and the window
    starts on an exact 17-frame latent boundary, slices the 2 latent tokens straight from `.safetensors` without
    VAE re-encoding and decodes only those 2 tokens for `<Video 1>`/`<Video 2>` sRGB reference frames. Otherwise
    decodes raw Pass-1 frames (or HDR-tonemapped MP4 for edited/imported clips) and encodes the 5f clip once."""
    ref_n = bridges.EDIT_CARRY_FRAMES
    clip_id = parsed.boxes[clip_index].id
    base_pair = bridges._resolve_side(folder, parsed, manifest, clip_index)
    if base_pair is None:
        raise ValueError(f"H3 Timeline: clip {clip_index + 1} has no resolvable footage for bridge carry")
    base_dir, base_entry = base_pair
    trim_in, trim_end, _ = stacks._box_trim(parsed, clip_index)
    visible = max(1, trim_end - trim_in)
    indices = [max(0, min(visible - 1, int(start_vis) + i)) for i in range(ref_n)]

    has_layers = bool(clip_id in parsed.layers and parsed.layers[clip_id])
    freeze = stacks._box_freeze(parsed, clip_index)
    active_patches = stacks._active_patches(folder, parsed, manifest, clip_index, base_entry)
    has_visual_patches = any(
        p.get("kind") in ("ai_chunk", "keyframe_chunk", "take") and pe is not None
        for p, _, pe in active_patches
    )
    is_unedited_native = (
        not has_layers
        and freeze is None
        and not has_visual_patches
        and not base_entry.get("stack")
        and store.has_segment_latents(base_dir, base_entry)
    )
    want_toks = timing.tokens_for_frames(ref_n)
    if is_unedited_native and indices == list(range(indices[0], indices[0] + ref_n)):
        base_ctx = int(base_entry.get("context_frames") or 0)
        trim_start = int(base_entry.get("trim_start_frames") or 0)
        start_l = base_ctx + trim_start + trim_in + indices[0]
        total_tokens = store.video_tokens(base_dir, base_entry)
        if start_l % timing.GRID_STEP == 0:
            start_tok = (start_l // timing.GRID_STEP) * 5
            if start_tok + want_toks <= total_tokens:
                clip_v = store.load_video_window(base_dir, base_entry, start_tok, want_toks)
                if latents.pixel_size(clip_v) == (width, height):
                    if vae is not None and callable(getattr(vae, "decode", None)):
                        pixels = vae.decode(clip_v)
                        pixels = pixels.reshape(-1, *pixels.shape[-3:])[:ref_n, ..., :3].float().cpu()
                        clip_srgb = _resize_frames_srgb(pixels, width, height)
                    else:
                        clip_srgb = _extract_visible_frames_srgb(
                            folder, parsed, manifest, clip_index, indices, width, height, vae=vae
                        )
                    return clip_srgb, clip_v[:1]

    clip_srgb = _extract_visible_frames_srgb(folder, parsed, manifest, clip_index, indices, width, height, vae=vae)
    if vae is None or not callable(getattr(vae, "encode", None)):
        raise ValueError(f"H3 Timeline: connect vae to encode 5-frame carry clip from box {clip_index + 1}")
    clip_v = vae.encode(clip_srgb)
    if clip_v.ndim == 4:
        clip_v = clip_v.unsqueeze(0)
    clip_v = clip_v[:1]
    if clip_v.ndim != 5 or clip_v.shape[1] != 24 or clip_v.shape[2] != want_toks:
        raise ValueError(
            f"H3 Timeline: VAE encoded bridge carry clip as {tuple(clip_v.shape)}, "
            f"expected (1, 24, {want_toks}, H/16, W/16)"
        )
    return clip_srgb, clip_v


def _resolve_edit_audio_pin(folder, parsed, manifest, bridge, before_idx, after_idx, generated_frames, audios=None, *,
                            pin_target_audio=False, lead_frames=1):
    """Resolve `({"waveform": [1, 2, S], "sample_rate": sr}, pinned_audio_digest)` for `edit` + `keep_original`
    over `[cut - left - lead_frames, cut - left - lead_frames + generated_frames)` using strict 3-tier precedence:
      1) Active `pin_target_audio=True` lane / wired `audio1..3`
      2) Overlapping `locked: true, in_full_video: true` audio track(s)
      3) Fallback spliced `A`/`B` clip waveforms (only when overlapping dialogue/speech needs lip-sync; digest=None)."""
    import torch
    from .. import audio_windows, media as media_mod

    cut_frame = round(rules.box_start(parsed, after_idx) * timing.FPS)
    left = int(bridge["left"])
    right = int(bridge["right"])
    lead = max(1, int(lead_frames))
    run_start_frame = cut_frame - left - lead
    win_start = (cut_frame - left) / timing.FPS
    win_end = (cut_frame + right) / timing.FPS
    run_start_sec = run_start_frame / timing.FPS
    run_end_sec = (run_start_frame + int(generated_frames)) / timing.FPS
    spans = rules.audio_box_spans(parsed)
    audios = audios or {}

    def _clip_windows(clip_item):
        if "box_windows" in clip_item:
            return audio_windows.resolve(clip_item, spans)
        return [{"start": clip_item["start"], "source_start": clip_item["source_start"], "duration": clip_item["duration"]}]

    def _overlaps(windows):
        return any(w["start"] < win_end - 1e-6 and (w["start"] + w["duration"]) > win_start + 1e-6 for w in windows)

    def _load_clip_source(clip_item):
        slot = clip_item["slot"]
        if slot in audios:
            return audios[slot]
        file_ref = reference_replacements.file_for(parsed, slot)
        if file_ref is None:
            file_ref = clip_item.get("file")
        if file_ref is None:
            snap = ((manifest or {}).get("reference_audio") or {}).get(slot) or {}
            file_ref = snap.get("file")
        if file_ref is not None:
            return audio_tracks.read(file_ref)
        return None

    enabled = [
        clip_item
        for clip_item in sorted(parsed.audio_clips, key=lambda c: rules.slot_number(c["slot"]))
        if clip_item["slot"] not in parsed.disabled_refs
        and not any(ref["slot"] == clip_item["slot"] and ref.get("strength", 1) > 0 for ref in parsed.refmods)
    ]

    # Priority 1: Active pin_target_audio lane or wired audio1..3
    if pin_target_audio:
        for clip_item in enabled:
            wins = _clip_windows(clip_item)
            if _overlaps(wins):
                src = _load_clip_source(clip_item)
                if src is not None:
                    sr = int(src["sample_rate"])
                    first_s, last_s = round(run_start_sec * sr), round(run_end_sec * sr)
                    chunk = audio_tracks.samples(src, wins, first_s, last_s,
                                                 (clip_item.get("box_windows") or {}).get("placement"))
                    digest = bridges.pinned_audio_digest(parsed, bridge, manifest=manifest, pin_target_audio=True)
                    return {"waveform": chunk, "sample_rate": sr}, digest
        for slot in ("audio1", "audio2", "audio3"):
            if slot in audios:
                src = audios[slot]
                sr = int(src["sample_rate"])
                first_s, last_s = round(run_start_sec * sr), round(run_end_sec * sr)
                wave = src["waveform"].detach().float().cpu()
                if wave.ndim == 2:
                    wave = wave.unsqueeze(0)
                want = max(1, last_s - first_s)
                chunk = wave.new_zeros((*wave.shape[:-1], want))
                lo = max(0, first_s)
                hi = min(wave.shape[-1], last_s)
                if hi > lo:
                    chunk[..., lo - first_s : hi - first_s] = wave[..., lo:hi]
                digest = bridges.pinned_audio_digest(parsed, bridge, manifest=manifest, pin_target_audio=True)
                return {"waveform": chunk, "sample_rate": sr}, digest

    # Priority 2: Overlapping locked in_full_video audio tracks
    locked_matches = []
    for clip_item in enabled:
        if clip_item.get("locked") is True and clip_item.get("in_full_video") is True:
            wins = _clip_windows(clip_item)
            if _overlaps(wins):
                src = _load_clip_source(clip_item)
                if src is not None:
                    locked_matches.append((clip_item, wins, src))
    if locked_matches:
        out_sr = max(int(src["sample_rate"]) for _, _, src in locked_matches)
        first_s, last_s = round(run_start_sec * out_sr), round(run_end_sec * out_sr)
        want = max(1, last_s - first_s)
        mixed = None
        for clip_item, wins, src in locked_matches:
            sr = int(src["sample_rate"])
            c_first, c_last = round(run_start_sec * sr), round(run_end_sec * sr)
            chunk = audio_tracks.samples(src, wins, c_first, c_last,
                                         (clip_item.get("box_windows") or {}).get("placement")).detach().float().cpu()
            if chunk.ndim == 3:
                chunk = chunk[0]
            if sr != out_sr:
                import comfy.audio
                chunk = comfy.audio.resample(chunk, sr, out_sr)
            chunk = chunk[:2] if chunk.shape[0] >= 2 else chunk.repeat(2, 1)
            if chunk.shape[1] < want:
                chunk = torch.nn.functional.pad(chunk, (0, want - chunk.shape[1]))
            elif chunk.shape[1] > want:
                chunk = chunk[:, :want]
            mixed = chunk if mixed is None else (mixed + chunk)
        digest = bridges.pinned_audio_digest(parsed, bridge, manifest=manifest, pin_target_audio=False)
        return {"waveform": mixed.unsqueeze(0), "sample_rate": out_sr}, digest

    # Priority 3: Spliced A/B clip waveforms ONLY when overlapping dialogue/speech needs lip-sync.
    # Without overlapping speech, freezing a discontinuous `seg_A | seg_B` splice at frame `left + 1` into
    # `audio_mask = 0` cues joint AV diffusion (and AudioLock) to cut the video at the midpoint; `keep_original`
    # still restores the untouched original audio losslessly on export.
    has_speech = bool(bridges.dialogue_warnings(parsed, bridge)) or any(
        "<d>" in (parsed.boxes[i].prompt or "").lower() for i in (before_idx, after_idx)
    )
    if not has_speech:
        return None, None

    def _resolve_clip_audio(c_idx):
        pair = bridges._resolve_side(folder, parsed, manifest, c_idx)
        if pair is None:
            return None, None, None, 0
        c_dir, c_entry = pair
        c_id = parsed.boxes[c_idx].id
        t_in, t_end, _ = stacks._box_trim(parsed, c_idx)
        vis = max(1, t_end - t_in)
        active_p = stacks._active_patches(folder, parsed, manifest, c_idx, c_entry)
        has_audio_edits = (
            (c_id in parsed.layers and bool(parsed.layers[c_id]))
            or stacks._box_freeze(parsed, c_idx) is not None
            or any(stacks.normalize_audio_mode(p.get("audio_mode")) != "keep_original" for p, _, _ in active_p)
        )
        if has_audio_edits:
            st = stacks.ensure_clip_stack(folder, parsed, manifest, c_idx, crf=FULL_VIDEO_CRF)
            if st is not None and st.get("audio_sample_rate"):
                w = store.load_waveform(folder, st)
                if w is not None:
                    return st, w, int(st["audio_sample_rate"]), 0
        sr = c_entry.get("audio_sample_rate")
        w = store.load_waveform(c_dir, c_entry) if sr else None
        if w is not None and sr:
            return c_entry, w, int(sr), (0 if "stack" in c_entry else t_in)
        return c_entry, None, None, 0

    v_a = rules.visible_frames(parsed, before_idx)
    v_b = rules.visible_frames(parsed, after_idx)
    a_entry, a_wave, a_sr, a_base = _resolve_clip_audio(before_idx)
    b_entry, b_wave, b_sr, b_base = _resolve_clip_audio(after_idx)
    if a_wave is None and b_wave is None:
        return None, None

    a_count = left + lead
    a_first = a_base + max(0, v_a - a_count)
    b_want = max(0, int(generated_frames) - a_count)
    b_count = min(v_b, b_want)
    items = []
    if a_count > 0:
        items.append((a_entry, a_first, a_count, store.played_frames(a_entry) if a_entry else a_count, a_wave, a_sr, False, False))
    if b_count > 0:
        items.append((b_entry, b_base, b_count, store.played_frames(b_entry) if b_entry else b_count, b_wave, b_sr, False, False))
    assembled = media_mod.assemble_entry_audio(items)
    if assembled is None:
        return None, None
    wave, out_sr = assembled
    want_samples = timing.sample_at_frame(int(generated_frames), out_sr)
    if wave.shape[1] < want_samples:
        wave = torch.nn.functional.pad(wave, (0, want_samples - wave.shape[1]))
    elif wave.shape[1] > want_samples:
        wave = wave[:, :want_samples]
    return {"waveform": wave.unsqueeze(0), "sample_rate": out_sr}, None


def _render_flf2va_bridge(state, parsed, name, folder, manifest, by_index, is_done, known, complete,
                          clip, vae, audio_vae, ref_image_size, negative, *,
                          before_idx, after_idx, before_dir, before, after_dir, after,
                          bridge_spec, plan, effective_seed, audios=None, pin_target_audio=False,
                          defer_full_video=False):
    """Bridge engine for `mode == 'flf2va'` (FLF2VA Insert) and `mode == 'edit'` (Ref2VA Zero-Time Replace)."""
    import torch
    width, height = known["width"], known["height"]
    mode = bridges.bridge_mode(bridge_spec)
    target_frames = bridges.bridge_frames(bridge_spec)
    v_a = rules.visible_frames(parsed, before_idx)

    use_carry = (mode == "edit" and plan.carried == bridges.EDIT_CARRY_FRAMES)
    carried_video = ending_video = None
    context_frames = 0
    trim_start_frames = 1

    if mode == "flf2va":
        first_vis_idx = v_a - 1
        last_vis_idx = 0
        audio_pin, pin_digest = None, None
        first_srgb = _extract_visible_frame_srgb(folder, parsed, manifest, before_idx, first_vis_idx, width, height, vae=vae)
        last_srgb = _extract_visible_frame_srgb(folder, parsed, manifest, after_idx, last_vis_idx, width, height, vae=vae)
        images_arg = {}
        endpoint_images = {"first": first_srgb, "last": last_srgb}
    elif use_carry:
        left = int(bridge_spec["left"])
        right = int(bridge_spec["right"])
        carry_n = bridges.EDIT_CARRY_FRAMES
        start_vis_a = v_a - left - carry_n
        start_vis_b = right
        # Zero-VAE 5f prefix/suffix latent carry (`noise_mask = 0.0`) + two cut-free 5f Ref2VA video references,
        # with NO `AddGuide` (`minimax_keyframes`) so ref2va checkpoints preserve native clip sharpness without
        # mid-transition blur/cross-dissolve collapse.
        a_ref_srgb, prefix_v = _extract_edit_carry_clip(
            folder, parsed, manifest, before_idx, start_vis_a, width, height, vae
        )
        b_ref_srgb, suffix_v = _extract_edit_carry_clip(
            folder, parsed, manifest, after_idx, start_vis_b, width, height, vae
        )
        images_arg = {"video1": a_ref_srgb, "video2": b_ref_srgb}
        endpoint_images = None
        context_frames = carry_n
        trim_start_frames = 0
        if bridge_spec.get("audio_mode", "keep_original") == "keep_original":
            audio_pin, pin_digest = _resolve_edit_audio_pin(
                folder, parsed, manifest, bridge_spec, before_idx, after_idx, plan.generated,
                audios=audios, pin_target_audio=pin_target_audio, lead_frames=carry_n,
            )
        else:
            audio_pin, pin_digest = None, None
    else:
        left = int(bridge_spec["left"])
        right = int(bridge_spec["right"])
        ref_n = bridges.EDIT_REF_FRAMES
        v_b = rules.visible_frames(parsed, after_idx)
        anchor_a = v_a - left - 1
        anchor_b = right
        # Off-grid / <5f-surviving fallback: two separate cut-free 5f surviving reference clips + outer AddGuide.
        a_indices = [max(0, anchor_a - (ref_n - 1) + i) for i in range(ref_n)]
        b_indices = [min(v_b - 1, anchor_b + i) for i in range(ref_n)]
        a_ref_srgb = _extract_visible_frames_srgb(folder, parsed, manifest, before_idx, a_indices, width, height, vae=vae)
        b_ref_srgb = _extract_visible_frames_srgb(folder, parsed, manifest, after_idx, b_indices, width, height, vae=vae)
        images_arg = {"video1": a_ref_srgb, "video2": b_ref_srgb}
        endpoint_images = {"first": a_ref_srgb[-1:], "last": b_ref_srgb[:1]}
        if bridge_spec.get("audio_mode", "keep_original") == "keep_original":
            audio_pin, pin_digest = _resolve_edit_audio_pin(
                folder, parsed, manifest, bridge_spec, before_idx, after_idx, plan.generated,
                audios=audios, pin_target_audio=pin_target_audio, lead_frames=1,
            )
        else:
            audio_pin, pin_digest = None, None

    positive, latent = conditioning.encode(
        plan, clip, vae, audio_vae, width, height, ref_image_size, images_arg, {},
        endpoint_images=endpoint_images,
    )
    if use_carry:
        carry_n = bridges.EDIT_CARRY_FRAMES
        latent, carried_video, _, _ = latents.build_continuation(
            latent, prefix_v, None, carry_n, False, node="H3 Timeline"
        )
        latent, ending_video, _ = latents.build_ending(
            latent, suffix_v, None, carry_n, False, start_frames=carry_n
        )
    if audio_pin is not None and audio_vae is not None:
        latent = latents.pin_target_audio(latent, audio_pin, audio_vae, node="H3 Timeline")

    run_video, _ = latents.split_h3_latent(latent, "H3 Timeline")
    before_edited = bridges._is_edited_side(folder, parsed, manifest, before_idx, before)
    after_edited = bridges._is_edited_side(folder, parsed, manifest, after_idx, after)
    sequence = continuity.SequenceRef(name, folder, state.index + 1, before, None, None)
    segment = continuity.SegmentPlan(
        sequence=sequence,
        context_frames=context_frames,
        carried_ticks=0,
        frames=plan.generated,
        latent_size=tuple(run_video.shape[3:]),
        carried_video=carried_video,
        carried_audio=None,
        description=plan.prompt,
        preserve_following=True,
        ending_video=ending_video,
        ending_audio=None,
        timeline_complete=complete,
        carried_audio_start=0,
        box_order=[item.id for item in parsed.boxes],
        restack=(stacks.restacker(parsed, len(parsed.boxes))
                 if (parsed.layers or parsed.tracks is not None
                     or any(stacks.has_clip_edits(parsed, i) for i in range(len(parsed.boxes))))
                 else None),
        audio_vae=audio_vae,
    )
    segment.timeline = bridges.record(
        folder, parsed, bridge_spec, plan, before, after, known, manifest=manifest,
        before_index=before_idx, after_index=after_idx,
        before_dir=before_dir, after_dir=after_dir,
        used_edited_edge=before_edited or after_edited,
        trim_start_frames=trim_start_frames,
        pinned_audio_digest_value=pin_digest,
        pin_target_audio=pin_target_audio,
    )
    segment.bridge_splicer = bridges.splicer(parsed, known, pin_target_audio=pin_target_audio)
    if defer_full_video:
        segment.timeline["defer_full_video"] = True
    if parsed.replacements:
        segment.timeline["replace"] = selections(folder, parsed, manifest, by_index, is_done, known)
    attach_soundtrack(segment.timeline, parsed, manifest)

    n = after_idx + 1
    prev_n = before_idx + 1
    if mode == "edit" and use_carry:
        info = (f"In-place edit bridge before box {n}: {target_frames} frames ({bridge_spec['left']}f before + "
                f"{bridge_spec['right']}f after, 0s delta) via Ref2VA + {bridges.EDIT_CARRY_FRAMES}f latent carry "
                f"({plan.generated}f, 2x{bridges.EDIT_REF_FRAMES}f refs, no AddGuide). Seed {effective_seed}.")
    elif mode == "edit":
        info = (f"In-place edit bridge before box {n}: {target_frames} frames ({bridge_spec['left']}f before + "
                f"{bridge_spec['right']}f after, 0s delta) via Ref2VA ({plan.generated}f, 2x{bridges.EDIT_REF_FRAMES}f "
                f"refs, trimmed 1f/end). Seed {effective_seed}.")
    else:
        info = (f"FLF2VA bridge before box {n}: {target_frames} inserted frames from box {prev_n}'s last frame to "
                f"box {n}'s first frame ({plan.generated}f trimmed 1f/end). Seed {effective_seed}.")
    if state.entry is not None:
        info += " Saving it moves its earlier take to takes/."
    status = _status(name, folder, parsed, manifest, is_done, known=known, pin_target_audio=pin_target_audio)
    status["rendering"] = {"kind": "bridge", "id": bridge_spec["before"], "index": after_idx + 1, "mode": mode}
    return io.NodeOutput(positive, negative, latent, segment, effective_seed, plan.prompt, info,
                         ui={"h3c_timeline": [status]})

