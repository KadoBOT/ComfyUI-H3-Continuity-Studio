"""Video frame extraction, loop source resolution, and tail-carry helpers."""

from .. import imported_videos
from .. import latents
import os
from .. import reference_replacements
from .. import timeline as rules
from .. import shot_preview
from .. import stacks
from .. import store
from .. import studio_pictures
from .. import timing
from .helpers import (
    FULL_VIDEO_CRF,
    _view,
)

def resolve_continuation_guide(mode, folder, previous, *, box_mode=None):
    """Decide whether to pin the first generated frame of a continuation to `previous`'s last frame.
    Returns (use_guide: bool, note: str | None)."""
    from .. import media as segment_media

    if mode is False:
        return False, None
    if mode is True:
        return True, None
    if box_mode == "t2va":
        return True, "Continuation guide: auto-enabled for t2va continuation (preserves visual anchor)."
    exit_motion = previous.get("exit_motion") if isinstance(previous, dict) else None
    if exit_motion is None:
        exit_motion = segment_media.read_tail_exit_motion(folder, previous)
    if exit_motion is not None and float(exit_motion) >= segment_media.EXIT_MOTION_THRESHOLD:
        return False, (f"Continuation guide: auto-disabled (previous box exit motion {float(exit_motion):.2f} >= "
                       f"{segment_media.EXIT_MOTION_THRESHOLD:.1f}).")
    if exit_motion is not None:
        return True, (f"Continuation guide: auto-enabled for static exit (previous box exit motion "
                      f"{float(exit_motion):.2f} < {segment_media.EXIT_MOTION_THRESHOLD:.1f}).")
    return True, None


def _read_video_frame_at_24fps(entry_dir, entry, clip_frame, *, origin_frame=0):
    """Extract clip-local 24fps frame `clip_frame` from `entry`'s saved video as `[1, H, W, 3]` float32 in `[0, 1]`."""
    import torch
    from .. import media as media_mod

    video = (entry or {}).get("video")
    if not isinstance(video, dict) or not video.get("file"):
        return None
    path = os.path.join(entry_dir, video["file"])
    if not os.path.isfile(path):
        return None
    fps = float(video.get("fps") or timing.FPS)
    local_frame = max(0, int(clip_frame) - int(origin_frame))
    file_idx = media_mod.window_at_fps(local_frame, 1, fps)[0]
    frame_u8 = media_mod.read_frames(path, [file_idx])[file_idx]
    return torch.from_numpy(frame_u8.astype("float32") / 255.0).unsqueeze(0)


def _read_video_frame_srgb(entry_dir, entry, clip_frame, *, origin_frame=0):
    """Extract clip-local 24fps frame `clip_frame` from `entry` as sRGB `[1, H, W, 3]` float32 in `[0, 1]`,
    converting HDR sources through `color.convert`."""
    import av
    import numpy as np
    import torch
    from .. import color as color_mod, media as media_mod

    video = (entry or {}).get("video")
    if not isinstance(video, dict) or not video.get("file"):
        return None
    color_space = video.get("color_space") or "sRGB"
    if color_space not in color_mod.HDR_SPACES:
        return _read_video_frame_at_24fps(entry_dir, entry, clip_frame, origin_frame=origin_frame)
    path = os.path.join(entry_dir, video["file"])
    if not os.path.isfile(path):
        return None
    fps = float(video.get("fps") or timing.FPS)
    local_frame = max(0, int(clip_frame) - int(origin_frame))
    file_idx = media_mod.window_at_fps(local_frame, 1, fps)[0]
    chosen = None
    with av.open(path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            chosen = frame
            if number >= file_idx:
                break
    if chosen is None:
        return None
    arr = chosen.reformat(format="rgb48le", src_colorspace="bt2020").to_ndarray()
    rgb = color_mod.convert(torch.from_numpy(arr.astype(np.float32) / 65535.0), color_space, "sRGB")
    return rgb.clamp(0.0, 1.0).unsqueeze(0)


def _resize_to_canvas(image, width, height, *, crop="disabled"):
    """Resize `[1, H, W, 3]` image to `(height, width)` matching MiniMax H3's `nodes_minimax_h3._resize`
    (`lanczos` + `crop='disabled'` for ImageToVideo `first_frame`, or `crop='center'` for AddGuide in `ref2va`)."""
    import comfy.utils
    img = image[:1, ..., :3].float().cpu()
    if img.shape[1] == height and img.shape[2] == width:
        return img
    resized = comfy.utils.common_upscale(img.movedim(-1, 1), int(width), int(height), "lanczos", crop)
    return resized.movedim(1, -1).contiguous()


def _resize_stretch_to_canvas(image, width, height):
    """Stretch `[1, H, W, 3]` image to `(height, width)` with `crop='disabled'`."""
    return _resize_to_canvas(image, width, height, crop="disabled")


def _resolve_loop_source(folder, name, parsed, manifest, *, context=39, take_index=None):
    """Metadata-only (zero PyAV decode) descriptor of the timeline's Loop-to-start source and readiness."""
    first_idx = rules.first_clip_index(parsed)
    last_idx = rules.last_clip_index(parsed)
    if first_idx is None or last_idx is None:
        return None
    first_box = parsed.boxes[first_idx]
    last_box = parsed.boxes[last_idx]
    is_single = (first_idx == last_idx)
    ineligible = rules.loop_ineligible_reason(parsed, last_idx)
    enabled = bool(last_box.loop_to_start) and not ineligible

    source_kind = "missing"
    source_record = None
    preview = None
    ready = False
    reason = ""
    base_dir = base_entry = None
    trim_in = 0
    freeze = None
    patches_at_start = []
    has_layers = False
    guide_file = None
    slot = ""

    # Priority 1 (multi-clip only): active rendered/imported/pinned/frozen Clip 1 visible Frame 0.
    if not is_single:
        resolved = stacks._resolve_base_entry(folder, parsed, manifest, first_idx, take_index=take_index)
        if resolved is not None:
            cand_dir, cand_entry = resolved
            vid = cand_entry.get("video") if isinstance(cand_entry, dict) else None
            if isinstance(vid, dict) and vid.get("file") and os.path.isfile(os.path.join(cand_dir, vid["file"])):
                base_dir, base_entry = cand_dir, cand_entry
                trim_in = stacks._box_trim(parsed, first_idx)[0]
                freeze = stacks._box_freeze(parsed, first_idx)
                active_patches = stacks._active_patches(
                    folder, parsed, manifest, first_idx, base_entry, take_index=take_index
                )
                patches_at_start = [
                    (p, p_dir, p_entry)
                    for (p, p_dir, p_entry) in active_patches
                    if p.get("kind") != "audio_patch" and p["in_frame"] <= trim_in < p["out_frame"]
                ]
                has_layers = bool(first_box.id in parsed.layers and parsed.layers[first_box.id])
                layer_info = None
                if has_layers:
                    sw = parsed.switches.get(first_box.id)
                    layer_entries = {
                        item.get("layer"): item.get("created")
                        for item in manifest.get("layers", [])
                        if item.get("box") == first_box.id
                    }
                    layer_info = {"switch": sw, "created": layer_entries}
                source_kind = "segment"
                ready = True
                source_record = {
                    "kind": "segment",
                    "box": first_box.id,
                    "created": base_entry.get("created"),
                    "stem": base_entry.get("stem"),
                    "trim_in": int(trim_in),
                    "freeze_frame": freeze.get("source_frame") if isinstance(freeze, dict) else None,
                    "patches": [
                        {"id": p.get("id"), "created": (pe or {}).get("created"), "in": p["in_frame"], "out": p["out_frame"]}
                        for p, _pd, pe in patches_at_start
                    ],
                    "layers": layer_info,
                }
                if trim_in == 0 and freeze is None and not patches_at_start and not has_layers and base_dir == folder:
                    first_png = base_entry["stem"] + "_first.png"
                    first_guide = base_entry["stem"] + "_first_guide.png"
                    if os.path.isfile(os.path.join(folder, first_png)):
                        preview = _view(name, first_png, base_entry.get("created", ""))
                    elif os.path.isfile(os.path.join(folder, first_guide)):
                        preview = _view(name, first_guide, base_entry.get("created", ""))

    # Priority 2: Clip 1 accepted `first` preview guide.
    if source_kind == "missing":
        eff_ctx = int(context) if context is not None else 39
        try:
            first_previews = rules.resolved_previews(parsed, first_idx, eff_ctx)
        except ValueError:
            first_previews = []
        for item in first_previews:
            if item.get("frame") == 0 and item.get("guide"):
                guide_file = item["guide"]
                source_kind = "guide"
                ready = True
                clean_file = {
                    "filename": guide_file["filename"],
                    "subfolder": guide_file.get("subfolder", ""),
                    "type": guide_file.get("type", "output"),
                }
                source_record = {"kind": "guide", "box": first_box.id, "file": clean_file}
                preview = dict(clean_file)
                break

    # Priority 3: Clip 1 active `first` image slot (not disabled, not RefMod).
    if source_kind == "missing" and first_box.first and first_box.first not in parsed.disabled_refs:
        cand_slot = first_box.first
        active_refmods = {r["slot"] for r in parsed.refmods if r.get("strength", 1) > 0}
        if cand_slot not in active_refmods:
            slot = cand_slot
            source_kind = "slot"
            ready = True
            origin = reference_replacements.origin(slot, reference_replacements.effective(parsed))
            slot_file = origin.get("file") or next(
                (p["file"] for p in parsed.pictures if p["slot"] == origin.get("source")), None
            )
            source_record = {"kind": "slot", "box": first_box.id, "slot": slot}
            if isinstance(slot_file, dict) and slot_file.get("filename"):
                clean_file = {
                    "filename": slot_file["filename"],
                    "subfolder": slot_file.get("subfolder", ""),
                    "type": slot_file.get("type", "input"),
                }
                source_record["file"] = clean_file
                preview = dict(clean_file)

    if source_kind == "missing":
        ready = False
        if is_single:
            reason = f"Add a First frame (image slot or accepted First guide) on Box {first_idx + 1} to loop a 1-clip timeline."
        else:
            reason = f"Render Box {first_idx + 1} first or set Box {first_idx + 1}'s First frame so the loop has a target frame."

    if is_single and rules.played_frames(parsed, last_idx) < 2:
        ready = False
        reason = f"Box {last_idx + 1} needs at least 2 frames to loop to start."

    if last_box.loop_to_start and ineligible:
        ready = False
        reason = ineligible

    return {
        "enabled": enabled,
        "box_index": last_idx,
        "box_id": last_box.id,
        "source_box_index": first_idx,
        "source_box_id": first_box.id,
        "source_kind": source_kind,
        "ready": ready,
        "reason": reason,
        "preview": preview,
        "source_record": source_record,
        "base_dir": base_dir,
        "base_entry": base_entry,
        "trim_in": trim_in,
        "freeze": freeze,
        "patches_at_start": patches_at_start,
        "has_layers": has_layers,
        "guide_file": guide_file,
        "slot": slot,
    }


def _load_loop_target_image(folder, parsed, manifest, loop_info, images, loaded, width, height, vae=None, *, context=39):
    """Load the `[1, H, W, 3]` float32 RGB image tensor for the looped last clip's closing guide.

    Pre-resizes unrendered Clip 1 `first` images (`guide` / `slot`) using the same `lanczos` + crop mode
    that MiniMax H3 applies to Clip 1's Frame 0 (`crop='center'` when Clip 1 runs in `ref2va`, else
    `crop='disabled'` for `flf2va`/`t2va`) so Frame 0 and Frame `end` have identical framing.
    """
    kind = loop_info["source_kind"]
    first_idx = loop_info["source_box_index"]
    if kind == "segment":
        base_dir = loop_info["base_dir"]
        base_entry = loop_info["base_entry"]
        trim_in = int(loop_info["trim_in"] or 0)
        freeze = loop_info["freeze"]
        patches_at_start = loop_info["patches_at_start"]
        has_layers = bool(loop_info["has_layers"])
        img = None
        if trim_in == 0 and freeze is None and not patches_at_start and not has_layers:
            ctx = int(base_entry.get("context_frames") or 0)
            if ctx == 0:
                img = store.load_first_guide_frame(base_dir, base_entry)
            if img is None:
                mem = store.load_memory_frames(base_dir, base_entry, [ctx])
                if mem is not None and mem.shape[0] > 0:
                    img = mem[:1]
            if img is None:
                img = store.load_first_frame(base_dir, base_entry)
            if img is None:
                img = _read_video_frame_srgb(base_dir, base_entry, 0)
        elif freeze is not None and not patches_at_start and not has_layers:
            source_frame = int(freeze.get("source_frame") or 0)
            img = _read_video_frame_srgb(base_dir, base_entry, source_frame)
        elif trim_in > 0 and not patches_at_start and not has_layers:
            ctx = int(base_entry.get("context_frames") or 0)
            mem = store.load_memory_frames(base_dir, base_entry, [ctx + trim_in])
            if mem is not None and mem.shape[0] > 0:
                img = mem[:1]
            if img is None:
                img = _read_video_frame_srgb(base_dir, base_entry, trim_in)
        else:
            stack_entry = stacks.ensure_clip_stack(folder, parsed, manifest, first_idx, crf=FULL_VIDEO_CRF)
            if stack_entry is not None:
                img = _read_video_frame_srgb(folder, stack_entry, 0)
            if img is None:
                img = _read_video_frame_srgb(base_dir, base_entry, trim_in)
        if img is None:
            raise ValueError(f"H3 Timeline: could not read box {first_idx + 1}'s opening frame for Loop to start")
        return img[:1, ..., :3].float().cpu()
    if kind in ("guide", "slot"):
        first_mode = rules.box_slots(parsed, first_idx, context).mode
        crop_mode = "center" if first_mode == "ref2va" else "disabled"
        if kind == "guide":
            img = shot_preview.load_image(loop_info["guide_file"])
            return _resize_to_canvas(img, width, height, crop=crop_mode)
        slot = loop_info["slot"]
        img = images.get(slot)
        if img is None:
            loaded_slots = studio_pictures.load_slots(parsed, [slot], loaded, label=f"box {first_idx + 1} loop target")
            img = loaded_slots.get(slot)
        if img is None:
            raise ValueError(f"H3 Timeline: loop target uses {slot} from box {first_idx + 1}, but {slot} is not connected")
        return _resize_to_canvas(img, width, height, crop=crop_mode)
    raise ValueError(f"H3 Timeline: {loop_info.get('reason') or 'Loop target frame is missing.'}")


def _slice_audio_ticks(audio_latent, start_l, frames):
    """Slice exact 40Hz audio latent ticks for `[start_l, start_l + frames)` without requiring video VAE."""
    ticks = timing.ticks_for_frames(frames)
    if audio_latent.shape[-1] < ticks:
        raise ValueError(
            f"H3 Timeline: the saved run has {audio_latent.shape[-1]} audio ticks, fewer than the {ticks} needed"
        )
    tick = max(0, min(round(start_l * timing.AUDIO_TICKS_PER_SECOND / timing.FPS), audio_latent.shape[-1] - ticks))
    return audio_latent[:1, ..., tick:tick + ticks]


def _default_tail_digest(base_entry, context, *, has_layers=False):
    """Digest representing an unedited clip's closing `context` frames at its full played end."""
    if not isinstance(base_entry, dict):
        return None
    return rules._digest({
        "base": base_entry.get("created"),
        "end": store.played_frames(base_entry),
        "context": int(context),
        "freeze": None,
        "layers": bool(has_layers),
        "patches": [],
    })


def _tail_carry_digest(folder, parsed, prev_index, prev_entry, manifest, context, *, carried_audio=True, take_index=None):
    """Fingerprint of clip `prev_index`'s effective closing `context` frames (trim_out, freeze, layers, active patches)."""
    has_pinned = (
        stacks._box_source_take(parsed, prev_index) is not None
        or stacks._box_freeze(parsed, prev_index) is not None
    )
    base_pair = (
        stacks._resolve_base_entry(folder, parsed, manifest, prev_index, take_index=take_index)
        if (has_pinned or prev_entry is None)
        else (folder, prev_entry)
    )
    if base_pair is None:
        return None
    _, base_entry = base_pair
    trim_in, trim_end, _ = stacks._box_trim(parsed, prev_index)
    freeze = stacks._box_freeze(parsed, prev_index)
    tail_start = max(trim_in, trim_end - int(context))
    active = stacks._active_patches(folder, parsed, manifest, prev_index, base_entry, take_index=take_index)
    tail_patches = []
    for p, _pdir, p_entry in active:
        if p["out_frame"] <= tail_start or p["in_frame"] >= trim_end:
            continue
        kind = p.get("kind")
        amode = stacks.normalize_audio_mode(p.get("audio_mode"))
        if kind == "audio_patch" and not carried_audio:
            continue
        tail_patches.append({
            "id": p.get("id"),
            "kind": kind,
            "in": p["in_frame"],
            "out": p["out_frame"],
            "fade_in": int(p.get("fade_in") or 0),
            "fade_out": int(p.get("fade_out") or 0),
            "audio_mode": amode,
            "gain_db": p.get("gain_db"),
            "created": (p_entry or {}).get("created"),
        })
    clip_id = parsed.boxes[prev_index].id
    has_layers = bool(clip_id in parsed.layers and parsed.layers[clip_id])
    return rules._digest({
        "base": base_entry.get("created"),
        "end": int(trim_end),
        "context": int(context),
        "freeze": freeze,
        "layers": has_layers,
        "patches": tail_patches,
    })


def _resolve_tail_carry(folder, parsed, previous_index, previous_entry, context, carry_audio, vae, audio_vae, *, width=None, height=None):
    """Resolve `(video_latent, audio_latent, guide_image)` for continuing from clip `previous_index`'s
    effective visible tail (`trim_out`, active tail patches, layers, or freeze hold).

    Preserves exact zero-VAE-reencode slicing whenever the closing `context` frames align on the 17-frame grid
    inside the base segment or a single unfaded AI tail patch, falling back to `latents.window(..., vae=vae)` or
    `stacks.ensure_clip_stack` + VAE encoding only when off-grid or composited.
    """
    from fractions import Fraction
    import av
    import numpy as np
    import torch
    from .. import color as color_mod, media as media_mod

    manifest = store.load_manifest(folder)
    has_pinned = (
        stacks._box_source_take(parsed, previous_index) is not None
        or stacks._box_freeze(parsed, previous_index) is not None
    )
    if not has_pinned and previous_entry is not None and store.has_segment_media(folder, previous_entry):
        base_dir, base_entry = folder, previous_entry
    else:
        resolved = stacks._resolve_base_entry(folder, parsed, manifest, previous_index)
        if resolved is None:
            raise ValueError(f"H3 Timeline: box {previous_index + 1} has no rendered take to continue from")
        base_dir, base_entry = resolved

    context = int(context)
    trim_in, trim_end, _base_frames = stacks._box_trim(parsed, previous_index)
    visible = max(0, trim_end - trim_in)
    freeze = stacks._box_freeze(parsed, previous_index)
    clip_id = parsed.boxes[previous_index].id
    has_layers = bool(clip_id in parsed.layers and parsed.layers[clip_id])
    active_patches = stacks._active_patches(folder, parsed, manifest, previous_index, base_entry)

    if trim_in > 0 and visible < context:
        raise ValueError(
            f"H3 Timeline: box {previous_index + 1} has only {visible} visible frames after trimming, "
            f"fewer than the {context} carried"
        )
    if freeze is not None and visible < context:
        raise ValueError(
            f"H3 Timeline: freeze clip {previous_index + 1} plays {visible} frames, fewer than the {context} carried"
        )

    tail_start_clip = max(trim_in, trim_end - context)
    tail_patches = [
        (p, p_dir, p_entry)
        for (p, p_dir, p_entry) in active_patches
        if p["out_frame"] > tail_start_clip and p["in_frame"] < trim_end
    ]

    base_has_latents = store.has_segment_latents(base_dir, base_entry)
    base_ctx = int(base_entry.get("context_frames") or 0)
    effective_end_l = base_ctx + trim_end
    start_l = effective_end_l - context

    # Fast path 1 & 2: unedited or unpatched trimmed tail directly from base segment latents.
    if freeze is None and not has_layers and not tail_patches and base_has_latents:
        base_v, base_a = store.load_segment_latents(base_dir, base_entry)
        total_l = timing.frames_for_tokens(base_v.shape[2])
        if start_l < 0:
            raise ValueError(
                f"H3 Timeline: box {previous_index + 1} has only {effective_end_l} frames up to trim_out, "
                f"fewer than the {context} carried"
            )
        if effective_end_l == total_l and trim_end == store.played_frames(base_entry):
            return base_v, base_a, store.load_continuation_frame(base_dir, base_entry)
        tail_v, tail_a = latents.window(base_v, base_a, start_l, context, vae=vae)
        guide = _read_video_frame_at_24fps(base_dir, base_entry, trim_end - 1)
        if guide is None and vae is not None:
            decoded = vae.decode(tail_v)
            guide = decoded.reshape(-1, *decoded.shape[-3:])[-1:, ..., :3].float().cpu()
        return tail_v, tail_a, guide

    # Fast path 3: single unfaded active AI patch covering the entire closing `context` frames.
    if freeze is None and not has_layers and len(tail_patches) == 1 and start_l >= 0:
        p, p_dir, p_entry = tail_patches[0]
        fade_in = int(p.get("fade_in") or 0)
        fade_out = int(p.get("fade_out") or 0)
        covers_tail = p["in_frame"] <= tail_start_clip and p["out_frame"] >= trim_end
        fade_clear = (fade_in == 0 or p["in_frame"] + fade_in <= tail_start_clip) and (
            fade_out == 0 or p["out_frame"] - fade_out >= trim_end
        )
        if (
            p.get("kind") in ("ai_chunk", "keyframe_chunk")
            and covers_tail
            and fade_clear
            and p_entry is not None
            and store.has_segment_latents(p_dir, p_entry)
        ):
            patch_v, patch_a = store.load_segment_latents(p_dir, p_entry)
            is_full = bool(
                p_entry.get("latent_is_full_clip")
                or (p_entry.get("patch_window") or {}).get("is_full_clip", True)
            )
            out_start_l = 0 if is_full else int((p_entry.get("patch_window") or {}).get("output_start_l") or 0)
            patch_start_l = start_l - out_start_l
            patch_total = timing.frames_for_tokens(patch_v.shape[2])
            if 0 <= patch_start_l and patch_start_l + context <= patch_total:
                tail_v, patch_tail_a = latents.window(patch_v, patch_a, patch_start_l, context, vae=vae)
                audio_mode = stacks.normalize_audio_mode(p.get("audio_mode"))
                if audio_mode == "keep_original" and base_has_latents:
                    _, base_a = store.load_segment_latents(base_dir, base_entry)
                    tail_a = _slice_audio_ticks(base_a, start_l, context)
                else:
                    tail_a = patch_tail_a
                origin = stacks._patch_origin_frame(p_entry)
                guide = _read_video_frame_at_24fps(p_dir, p_entry, trim_end - 1, origin_frame=origin)
                if guide is None and vae is not None:
                    decoded = vae.decode(tail_v)
                    guide = decoded.reshape(-1, *decoded.shape[-3:])[-1:, ..., :3].float().cpu()
                return tail_v, tail_a, guide

    # Fast path 3b: unedited imported clip -> encode ONLY the closing `context` frames directly (no stack@ build).
    if freeze is None and not has_layers and not tail_patches and not base_has_latents and store.has_segment_media(base_dir, base_entry):
        if vae is None:
            raise ValueError(f"H3 Timeline: connect vae to continue from imported clip {previous_index + 1}")
        if trim_end < context:
            raise ValueError(
                f"H3 Timeline: box {previous_index + 1} has only {trim_end} frames up to trim_out, "
                f"fewer than the {context} carried"
            )
        vid_meta = base_entry.get("video") or {}
        target_w = int(width or base_entry.get("latent_width") or vid_meta.get("width") or 0)
        target_h = int(height or base_entry.get("latent_height") or vid_meta.get("height") or 0)
        tail_v, tail_a, _, frames_t = imported_videos.encode_clip_window(
            base_dir, base_entry, trim_end - context, context, target_w, target_h, vae, audio_vae,
            carry_audio=carry_audio, return_frames=True,
        )
        return tail_v, tail_a, frames_t[-1:].clone()

    # General path 4: composited tail from `stack@<clip_id>.mp4` encoded via optional `vae` / `audio_vae`.
    if vae is None:
        raise ValueError(f"H3 Timeline: connect vae to continue from composited clip {previous_index + 1}")
    stack_entry = stacks.ensure_clip_stack(folder, parsed, manifest, previous_index, crf=FULL_VIDEO_CRF)
    if stack_entry is None or not stack_entry.get("video"):
        raise ValueError(f"H3 Timeline: clip {previous_index + 1} has no composited video to continue from")
    video_path = os.path.join(folder, stack_entry["video"]["file"])
    _, _, _, _, src_rate, src_space = media_mod._signature(video_path)
    src_count = media_mod._source_frames(video_path, 0, None)
    picks, _ = media_mod._picks(0, src_count, src_rate, Fraction(timing.FPS), Fraction(0))
    if not picks:
        raise ValueError(f"H3 Timeline: {os.path.basename(video_path)} has no frames to continue from")
    vis_len = max(1, visible)
    picks = (picks + picks[-1:] * vis_len)[:vis_len]
    if len(picks) < context:
        raise ValueError(
            f"H3 Timeline: clip {previous_index + 1} plays only {len(picks)} visible frames, "
            f"fewer than the {context} carried"
        )
    tail_picks = picks[-context:]
    target_w = int(width or base_entry.get("latent_width") or stack_entry["video"]["width"])
    target_h = int(height or base_entry.get("latent_height") or stack_entry["video"]["height"])
    decoded = []
    pos, last_rgb = 0, None
    with av.open(video_path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            if pos >= len(tail_picks):
                break
            if number < tail_picks[pos]:
                continue
            last_rgb = media_mod._frame_to_rgb(frame, src_space, "sRGB", target_w, target_h, color_mod)
            while pos < len(tail_picks) and tail_picks[pos] == number:
                decoded.append(last_rgb)
                pos += 1
    while pos < len(tail_picks) and last_rgb is not None:
        decoded.append(last_rgb)
        pos += 1
    frames_t = torch.from_numpy(np.stack(decoded, axis=0)).float()
    tail_v = vae.encode(frames_t)
    if tail_v.ndim == 4:
        tail_v = tail_v.unsqueeze(0)
    tail_v = tail_v[:1]
    expected_tokens = timing.tokens_for_frames(context)
    if tail_v.ndim != 5 or tail_v.shape[1] != 24 or tail_v.shape[2] != expected_tokens:
        raise ValueError(
            f"H3 Timeline: VAE encoded composited tail as {tuple(tail_v.shape)}, "
            f"expected (1, 24, {expected_tokens}, H/16, W/16)"
        )
    guide = frames_t[-1:].clone()

    expected_ticks = timing.ticks_for_frames(context)
    audio_changed = (
        freeze is not None
        or has_layers
        or any(
            stacks.normalize_audio_mode(p.get("audio_mode")) != "keep_original"
            for p, _, _ in tail_patches
        )
    )
    if not carry_audio:
        tail_a = torch.zeros((1, 32, 2, expected_ticks), dtype=tail_v.dtype, device=tail_v.device)
    elif not audio_changed and base_has_latents and start_l >= 0:
        _, base_a = store.load_segment_latents(base_dir, base_entry)
        tail_a = _slice_audio_ticks(base_a, start_l, context)
    else:
        stack_sr = stack_entry.get("audio_sample_rate")
        stack_wave = store.load_waveform(folder, stack_entry) if stack_sr else None
        if stack_wave is not None and stack_sr:
            if audio_vae is None:
                raise ValueError(
                    f"H3 Timeline: connect audio_vae to carry composited tail audio from clip {previous_index + 1}"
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
            want_src = timing.sample_at_frame(context, int(stack_sr))
            if wave.shape[1] >= want_src:
                wave = wave[:, -want_src:]
            if int(stack_sr) != vae_sr:
                import comfy.audio
                wave = comfy.audio.resample(wave, int(stack_sr), vae_sr)
            wave = wave[:2] if wave.shape[0] >= 2 else wave.repeat(2, 1)
            want_samples = timing.sample_at_frame(context, vae_sr)
            if wave.shape[1] < want_samples:
                wave = torch.nn.functional.pad(wave, (0, want_samples - wave.shape[1]))
            elif wave.shape[1] > want_samples:
                wave = wave[:, -want_samples:]
            tail_a = audio_vae.encode(wave.unsqueeze(0).movedim(1, -1))[:1]
            if tail_a.shape[-1] < expected_ticks:
                tail_a = torch.nn.functional.pad(tail_a, (0, expected_ticks - tail_a.shape[-1]))
            elif tail_a.shape[-1] > expected_ticks:
                tail_a = tail_a[..., -expected_ticks:]
        else:
            tail_a = torch.zeros((1, 32, 2, expected_ticks), dtype=tail_v.dtype, device=tail_v.device)
    return tail_v, tail_a, guide

