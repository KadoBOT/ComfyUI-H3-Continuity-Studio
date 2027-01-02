"""Original H3 video latents used as visual references, separate from seam context."""

import math
import re

from . import layers, store, timeline as rules, timing

_TAIL_MEMORY_LABELS = (
    "the moment before this cut",
    "latest state of the current scene",
    "outgoing state of the current scene",
    "matching camera angle in the current scene",
)


def _is_retimed_record(record):
    """True when `record` carries non-default speed or reverse metadata."""
    if not isinstance(record, dict):
        return False
    if bool(record.get("reverse", False)):
        return True
    speed = record.get("speed")
    return speed is not None and float(speed) != rules.DEFAULT_CLIP_SPEED


def _is_tail_memory_moment(frame, base_frames, label, *, is_selected=False):
    """True when `timeline.memory_sources` or `cast_memory` emitted a source-tail moment (`played - 5`)."""
    if is_selected:
        return False
    if int(frame) < max(0, base_frames - 5):
        return False
    return label in _TAIL_MEMORY_LABELS or (isinstance(label, str) and label.startswith("showing "))


def _retimed_window_span(delivered, speed):
    """Source-frame span covered by `delivered` visible frames at `speed`."""
    return max(1, int(math.floor(max(0, int(delivered) - 1) * float(speed))) + 1)


def _map_retimed_moment(
    frame,
    trim_in,
    trim_end,
    base_frames,
    speed,
    reverse,
    label,
    *,
    is_selected=False,
    is_tail=None,
):
    """Map a visible-playback moment offset into trimmed source coordinates `[trim_in, max(trim_in, trim_end - span)]`."""
    trimmed_frames = max(1, trim_end - trim_in)
    vis_frames = max(1, rules.retimed_frames(trimmed_frames, speed))
    span = _retimed_window_span(5, speed)
    upper = max(trim_in, trim_end - span)
    tail_moment = (
        bool(is_tail)
        if is_tail is not None
        else _is_tail_memory_moment(frame, base_frames, label, is_selected=is_selected)
    )
    if tail_moment:
        return trim_in if reverse else upper
    vis_offset = max(0, min(int(frame), max(0, vis_frames - 5)))
    if reverse:
        mapped = trim_end - int(round(vis_offset * float(speed))) - span
    else:
        mapped = trim_in + int(round(vis_offset * float(speed)))
    return max(trim_in, min(mapped, upper))


def _retimed_frame_indices(record, entry, entry_dir, delivered):
    """Return `(local_indices, context)` for `delivered` frames in visible playback order."""
    speed = float(record.get("speed") or rules.DEFAULT_CLIP_SPEED)
    reverse = bool(record.get("reverse", False))
    is_imported = bool(entry.get("imported") or (entry.get("timeline") or {}).get("imported"))
    has_latents = store.has_segment_latents(entry_dir, entry)
    context = 0 if (is_imported or not has_latents) else int(entry.get("context_frames") or 0)
    played = max(1, store.played_frames(entry))
    trim_in = min(played - 1, max(0, int(record.get("trim_in", 0))))
    trim_end = min(played, int(record["trim_end"])) if record.get("trim_end") is not None else played
    trim_end = max(trim_in + 1, trim_end)
    start_local = max(trim_in, int(record["frame"]) - context)
    count = max(1, int(delivered))
    if reverse:
        local_indices = [
            min(trim_end - 1, max(trim_in, start_local + int(math.floor((count - 1 - k) * speed))))
            for k in range(count)
        ]
    else:
        local_indices = [
            min(trim_end - 1, max(trim_in, start_local + int(math.floor(k * speed))))
            for k in range(count)
        ]
    return local_indices, context


def _load_retimed_video_frames(video_path, local_indices, width, height):
    """Decode exact 24fps clip-local `local_indices` from `video_path` as float32 sRGB `[N, H, W, 3]`."""
    from fractions import Fraction
    import av
    import numpy as np
    import torch
    from . import color as color_mod, media

    _, _, src_w, src_h, src_rate, src_space = media._signature(video_path)
    target_w = int(width or src_w)
    target_h = int(height or src_h)
    src_count = media._source_frames(video_path, 0, None)
    picks, _ = media._picks(0, src_count, src_rate, Fraction(timing.FPS), Fraction(0))
    if not picks:
        raise ValueError(f"H3 Timeline: {video_path!r} has no decodable frames")
    max_pick = len(picks) - 1
    pkt_indices = [picks[min(max(0, int(idx)), max_pick)] for idx in local_indices]
    needed = set(pkt_indices)
    max_needed = max(needed)
    decoded_by_pkt = {}
    last_rgb = None
    with av.open(video_path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            if number > max_needed:
                break
            if number in needed:
                last_rgb = media._frame_to_rgb(frame, src_space, "sRGB", target_w, target_h, color_mod)
                decoded_by_pkt[number] = last_rgb
    if not decoded_by_pkt:
        raise ValueError(f"H3 Timeline: failed to decode frames from {video_path!r}")
    ordered = [decoded_by_pkt.get(pkt, last_rgb) for pkt in pkt_indices]
    return torch.from_numpy(np.stack(ordered, axis=0)).float()

DEFINITIONS = re.compile(r"(?m)^subject_definitions:.*$")
SECTION_BREAK = re.compile(r"\n\s*\n")
# The first shot of the description, not "(from [Shot 1])" in an I2VA or L2VA alignment line.
FIRST_SHOT = re.compile(r"(?m)(?:^|:)[ \t]*(\[Shot 1\])")
# Cap same-scene silent-cut replay to a trailing 22-frame (~0.92 s, 7 latent tokens) window:
# one full 17-frame H3 cycle plus the closing 5-frame cycle, keeping Qwen3-VL to 1 video block
# instead of replaying an entire 124-209f clip through Qwen3-VL and Veda dense global attention.
MAX_REPLAY_FRAMES = 22


def window_frame(entry, moment):
    """Phase-aligned five-frame source window, after carried context and within saved generation."""
    context = entry.get("context_frames", 0)
    upper = max(0, (entry["frames"] - 5) // 17 * 17)
    return min(max((moment + context) // 17 * 17, -(-context // 17) * 17), upper)


def _record_clip_window(entry_dir, entry, record):
    """Return `(win_start_clip, win_end_clip, delivered, tokens)` in clip-local 24fps frames."""
    tokens = int(record.get("tokens", 2))
    if record.get("whole") and record.get("frames") is not None:
        delivered = max(1, int(record["frames"]))
    else:
        delivered = timing.frames_for_tokens(tokens)
    if _is_retimed_record(record):
        retime_count = max(5, delivered) if not record.get("whole") else delivered
        local_indices, _ = _retimed_frame_indices(record, entry, entry_dir, retime_count)
        return min(local_indices), max(local_indices) + 1, retime_count, tokens
    is_imported = bool(entry.get("imported") or (entry.get("timeline") or {}).get("imported"))
    has_latents = (not is_imported) and store.has_segment_latents(entry_dir, entry)
    context = int(entry.get("context_frames") or 0) if has_latents else 0
    win_start_clip = max(0, int(record["frame"]) - context)
    return win_start_clip, win_start_clip + delivered, delivered, tokens


def _resolve_source_edit_frame(timeline, source, frame, label, *, is_selected=False, is_tail=None):
    """Resolve clip trim/speed/reverse bounds and map `frame` into trimmed clip-local coordinates."""
    from . import stacks

    trim_in, trim_end, base_frames = stacks._box_trim(timeline, source)
    speed = rules.clip_speed(timeline, source)
    reverse = rules.clip_reverse(timeline, source)
    is_retimed = (speed != rules.DEFAULT_CLIP_SPEED or reverse)
    if is_retimed:
        clamped_frame = _map_retimed_moment(
            frame,
            trim_in,
            trim_end,
            base_frames,
            speed,
            reverse,
            label,
            is_selected=is_selected,
            is_tail=is_tail,
        )
    else:
        clamped_frame = frame
        if trim_in > 0 or trim_end < base_frames:
            clamped_frame = max(trim_in, min(frame, max(trim_in, trim_end - 5)))
    return trim_in, trim_end, base_frames, speed, reverse, is_retimed, clamped_frame


def _raw_frame_for_source(entry_dir, entry, clamped_frame, trim_in, is_imported, is_retimed):
    """Convert a trimmed clip-local frame to the raw segment frame coordinate stored on a memory record."""
    if is_retimed:
        if is_imported or not store.has_segment_latents(entry_dir, entry):
            return clamped_frame
        context = int(entry.get("context_frames") or 0)
        return min(max(context + trim_in, context + clamped_frame), max(0, entry["frames"] - 1))
    # Two tokens are five frames. Starting on a full 17-frame cycle preserves H3's temporal phase; the first
    # cycle after the carried frames keeps the window on the source box's own frames.
    return window_frame(entry, clamped_frame)


def _overlapping_visual_patches(folder, timeline, source, entry_dir, entry, record, manifest_box, take_index_box):
    """Return `stacks.visual_patch_stamp_record` entries for active visual patches overlapping `record`."""
    from . import stacks

    box_patches = stacks._box_patches(timeline, source)
    if not box_patches:
        return []
    if manifest_box[0] is None and folder:
        manifest_box[0] = store.load_manifest(folder)
    if take_index_box[0] is None and folder and any(p.get("source_take") for p in box_patches):
        take_index_box[0] = stacks.TakeIndex(folder)
    active_patches = stacks._active_patches(
        folder, timeline, manifest_box[0], source, entry, take_index=take_index_box[0]
    )
    win_start_clip, win_end_clip, _, _ = _record_clip_window(entry_dir, entry, record)
    return [
        stacks.visual_patch_stamp_record(p, p_dir, p_entry)
        for (p, p_dir, p_entry) in active_patches
        if p.get("kind") in stacks.VISUAL_PATCH_KINDS
        and p["out_frame"] > win_start_clip
        and p["in_frame"] < win_end_clip
    ]


def _resolve_single_patch_latent_slice(
    folder,
    entry_dir,
    entry,
    raw_frame,
    win_start_clip,
    win_end_clip,
    tokens,
    patch,
    *,
    is_imported,
    width=None,
    height=None,
    manifest_box,
    take_index_box,
):
    """Return `(p_dir, p_entry, patch_start_tok)` for a zero-VAE single-patch raw latent load, or `None`."""
    from . import stacks

    if not stacks.patch_raw_latent_eligible(patch, win_start_clip, win_end_clip):
        return None
    if manifest_box[0] is None and folder:
        manifest_box[0] = store.load_manifest(folder)
    if take_index_box[0] is None and folder and patch.get("source_take"):
        take_index_box[0] = stacks.TakeIndex(folder)
    found = stacks._resolve_patch_entry(folder, manifest_box[0], patch, take_index=take_index_box[0])
    if found is None:
        return None
    p_dir, p_entry = found
    dim_ok = (
        (not width or not p_entry.get("latent_width") or int(p_entry["latent_width"]) == int(width))
        and (not height or not p_entry.get("latent_height") or int(p_entry["latent_height"]) == int(height))
    )
    if p_entry is None or not dim_ok or not store.has_segment_latents(p_dir, p_entry):
        return None
    patch_win = p_entry.get("patch_window") or (p_entry.get("timeline") or {}).get("patch_window") or {}
    is_full = bool(p_entry.get("latent_is_full_clip") or patch_win.get("is_full_clip", True))
    out_start_l = 0 if is_full else int(patch_win.get("output_start_l") or 0)
    base_ctx = int(entry.get("context_frames") or 0)
    base_start_l = (
        int(raw_frame)
        if (not is_imported and store.has_segment_latents(entry_dir, entry))
        else (base_ctx + win_start_clip)
    )
    patch_start_l = base_start_l - out_start_l
    if patch_start_l < 0 or patch_start_l % timing.GRID_STEP != 0:
        return None
    patch_start_tok = (patch_start_l // timing.GRID_STEP) * 5
    patch_total_tok = store.video_tokens(p_dir, p_entry)
    if patch_start_tok + int(tokens) > patch_total_tok:
        return None
    return p_dir, p_entry, patch_start_tok


def _resolve_source_index(timeline, record):
    """Return the 0-based box index in `timeline` for `record`."""
    if timeline is None:
        return None
    box_id = record.get("box")
    if box_id is not None:
        for i, box in enumerate(timeline.boxes):
            if box.id == box_id:
                return i
    idx = int(record.get("index", 1)) - 1
    if 0 <= idx < len(timeline.boxes):
        return idx
    return None


def records(timeline, index, folder, entries, is_done, width=None, height=None, layer_entries=None, *,
            manifest=None, take_index=None):
    """The memory windows of box `index`. A moment of a clip with several videos reads the video on screen then, and
    the whole-video replay reads the closing one, from `layer_entries` (the up-to-date layer renders, by layer id)."""
    if timeline.boxes[index].memory == "framepack":
        from . import framepack_memory
        return framepack_memory.build_records(
            timeline, index, folder, entries, is_done, width=width, height=height, layer_entries=layer_entries,
            manifest=manifest, take_index=take_index,
        )
    from . import stacks
    result = []
    manifest_box = [manifest]
    take_index_box = [take_index]
    is_selected = timeline.boxes[index].memory == "selected"
    user_selected = (
        {(m.get("box"), m.get("frame"), m.get("label") or "visual continuity")
         for m in timeline.boxes[index].memories}
        if is_selected else set()
    )
    for number, (source, frame, label) in enumerate(rules.memory_sources(timeline, index)):
        whole = number == 0 and rules.replays_previous(timeline, index)
        item_is_selected = is_selected and (timeline.boxes[source].id, frame, label) in user_selected
        trim_in, trim_end, base_frames, speed, reverse, is_retimed, clamped_frame = _resolve_source_edit_frame(
            timeline, source, frame, label, is_selected=item_is_selected
        )
        if whole:
            if reverse:
                video = layers.on_screen(timeline, source, trim_in)
            elif trim_end < base_frames:
                video = layers.on_screen(timeline, source, max(trim_in, trim_end - 1))
            else:
                video = layers.closing(timeline, source)
        else:
            video = layers.on_screen(timeline, source, clamped_frame)
        entry_dir = folder
        pinned_source = None
        if video != timeline.boxes[source].id:
            entry = (layer_entries or {}).get(video)
            if (entry is None or (entry.get("timeline") or {}).get("layer") != video
                    or not store.has_segment_latents(folder, entry)):
                raise ValueError(f"H3 Timeline: memory source box {source + 1}'s video "
                                 f"{layers.label(timeline, source, video)} needs rendering first, "
                                 f"or set box {index + 1}'s Visual memory to Off")
        else:
            pinned_source = stacks._box_source_take(timeline, source)
            if pinned_source is not None:
                if manifest_box[0] is None:
                    manifest_box[0] = store.load_manifest(folder)
                if take_index_box[0] is None:
                    take_index_box[0] = stacks.TakeIndex(folder)
                resolved = stacks._find_take_by_created(
                    folder, manifest_box[0], pinned_source, take_index=take_index_box[0]
                )
                if resolved is None or not (
                    store.has_segment_latents(resolved[0], resolved[1])
                    or store.has_segment_media(resolved[0], resolved[1])
                ):
                    raise ValueError(f"H3 Timeline: memory source box {source + 1} needs rendering first, "
                                     f"or set box {index + 1}'s Visual memory to Off")
                entry_dir, entry = resolved
            else:
                entry = entries.get(source + 1)
                if (entry is None or (entry.get("timeline") or {}).get("box") != timeline.boxes[source].id
                        or not (store.has_segment_latents(folder, entry) or store.has_segment_media(folder, entry))):
                    raise ValueError(f"H3 Timeline: memory source box {source + 1} needs rendering first, "
                                     f"or set box {index + 1}'s Visual memory to Off")
                # Cuts reference the saved take on disk; continuations still require current memory sources.
                if not rules.is_fresh(timeline, index) and not is_done(source, entry):
                    raise ValueError(f"H3 Timeline: memory source box {source + 1} is outdated and needs re-rendering first, "
                                     f"or set box {index + 1}'s Visual memory to Off")
        is_imported = bool(entry.get("imported") or (entry.get("timeline") or {}).get("imported"))
        if (not is_imported and store.has_segment_latents(entry_dir, entry)
                and ((width is not None and entry.get("latent_width") != width)
                     or (height is not None and entry.get("latent_height") != height))):
            raise ValueError(f"H3 Timeline: memory source box {source + 1} has a different resolution; render it again")
        raw = _raw_frame_for_source(entry_dir, entry, clamped_frame, trim_in, is_imported, is_retimed)
        record = {"box": timeline.boxes[source].id, "index": source + 1, "frame": raw, "label": label,
                  "created": entry.get("created"), "layout": (entry.get("timeline") or {}).get("layout"),
                  "file_stamp": store.latent_stamp(entry_dir, entry)}
        if is_retimed:
            record["speed"] = speed
            record["reverse"] = reverse
            record["trim_in"] = trim_in
            record["trim_end"] = trim_end
        if pinned_source is not None:
            record["source_take"] = pinned_source
        if video != timeline.boxes[source].id:
            record["layer"] = video
        if timeline.boxes[index].new_scene:
            record["new_scene"] = True
        if whole:
            # Cap silent-cut replay to a trailing phase-aligned window of the source clip's own played frames
            # (never replaying prior carried context_frames or an entire 124-209f video through Qwen3-VL + Veda).
            context = entry.get("context_frames", 0)
            effective_played = min(store.played_frames(entry), trim_end) if trim_end < base_frames else store.played_frames(entry)
            if is_imported or not store.has_segment_latents(entry_dir, entry):
                own_lo = max(0, trim_in)
                own_hi = max(own_lo + 1, effective_played)
                if is_retimed:
                    avail_vis = max(1, rules.retimed_frames(max(1, own_hi - own_lo), speed))
                    delivered = min(MAX_REPLAY_FRAMES, avail_vis)
                    if reverse:
                        start_frame = own_lo
                    else:
                        start_frame = max(own_lo, own_hi - _retimed_window_span(delivered, speed))
                else:
                    start_frame = max(own_lo, own_hi - MAX_REPLAY_FRAMES)
                    delivered = min(MAX_REPLAY_FRAMES, max(1, own_hi - start_frame))
                grid_total = (5 if delivered <= 5
                              else timing.GRID_STEP * -(-(delivered - 5) // timing.GRID_STEP) + 5)
                tokens = timing.tokens_for_frames(grid_total)
            elif is_retimed:
                own_lo = context + max(0, trim_in)
                own_hi = min(entry["frames"], context + max(1, effective_played))
                avail_vis = max(1, rules.retimed_frames(max(1, own_hi - own_lo), speed))
                delivered = min(MAX_REPLAY_FRAMES, avail_vis)
                if reverse:
                    start_frame = own_lo
                else:
                    start_frame = max(own_lo, own_hi - _retimed_window_span(delivered, speed))
                grid_total = (5 if delivered <= 5
                              else timing.GRID_STEP * -(-(delivered - 5) // timing.GRID_STEP) + 5)
                tokens = timing.tokens_for_frames(grid_total)
            else:
                upper = max(0, (entry["frames"] - 5) // timing.GRID_STEP * timing.GRID_STEP)
                own_lo = context + max(0, trim_in)
                own_hi = min(entry["frames"], context + max(1, effective_played))
                earliest = min(-(-own_lo // timing.GRID_STEP) * timing.GRID_STEP, upper)
                avail_end = max(earliest + 1, own_hi)
                if avail_end - earliest > MAX_REPLAY_FRAMES:
                    start_frame = min(
                        upper,
                        max(earliest, -(-(avail_end - MAX_REPLAY_FRAMES) // timing.GRID_STEP) * timing.GRID_STEP),
                    )
                else:
                    start_frame = earliest
                delivered = max(1, avail_end - start_frame)
                start_tok = start_frame // timing.GRID_STEP * 5
                total_tok = timing.tokens_for_frames(entry["frames"])
                max_tok = max(1, total_tok - start_tok)
                tokens = next((t for t in range(1, max_tok + 1)
                               if timing.frames_for_tokens(t) >= delivered), max_tok)
            record.update(frame=start_frame, tokens=tokens, frames=delivered, whole=True,
                          new_scene=timeline.boxes[index].new_scene)
        if video == timeline.boxes[source].id:
            overlapping = _overlapping_visual_patches(
                folder, timeline, source, entry_dir, entry, record, manifest_box, take_index_box
            )
            if overlapping:
                record["patches"] = overlapping
        if not any(item["index"] == record["index"] and item["frame"] == record["frame"]
                   and item.get("whole", False) == record.get("whole", False)
                   and item.get("layer") == record.get("layer") for item in result):
            result.append(record)
    return result


def load_record_latent(
    folder,
    entries,
    record,
    layer_entries=None,
    *,
    vae=None,
    width=None,
    height=None,
    manifest_box=None,
    take_index_box=None,
    timeline=None,
    default_tokens=2,
):
    """Load one memory record's H3 video latent window `[1, 24, tokens, H, W]`, honoring patches, retiming, and imports."""
    from . import imported_videos, stacks

    if manifest_box is None:
        manifest_box = [None]
    if take_index_box is None:
        take_index_box = [None]

    tokens = int(record.get("tokens", default_tokens))
    entry_dir = folder
    if "layer" in record:
        entry = (layer_entries or {}).get(record["layer"])
        if entry is None:
            raise ValueError(
                f"H3 Timeline: memory source box {record['index']}'s video layer {record['layer']!r} is missing"
            )
    elif record.get("source_take"):
        if manifest_box[0] is None:
            manifest_box[0] = store.load_manifest(folder)
        if take_index_box[0] is None:
            take_index_box[0] = stacks.TakeIndex(folder)
        resolved = stacks._find_take_by_created(
            folder, manifest_box[0], record["source_take"], take_index=take_index_box[0]
        )
        if resolved is None:
            raise ValueError(f"H3 Timeline: memory source box {record['index']} pinned take is missing")
        entry_dir, entry = resolved
    else:
        entry = entries[record["index"]]

    is_imported = bool(entry.get("imported") or (entry.get("timeline") or {}).get("imported"))
    rec_patches = record.get("patches") or []
    is_retimed = _is_retimed_record(record) and "stack" not in entry
    video = None

    if rec_patches and "layer" not in record:
        if manifest_box[0] is None and folder:
            manifest_box[0] = store.load_manifest(folder)
        if take_index_box[0] is None and folder and any(p.get("source_take") for p in rec_patches):
            take_index_box[0] = stacks.TakeIndex(folder)
        win_start_clip, win_end_clip, delivered, _ = _record_clip_window(entry_dir, entry, record)
        # Zero-VAE fast path: single unfaded, unmasked AI patch covering the full window with valid latents
        # (never slice raw causal H3 latents when retimed/reversed).
        if len(rec_patches) == 1 and not is_retimed:
            patch_slice = _resolve_single_patch_latent_slice(
                folder,
                entry_dir,
                entry,
                record["frame"],
                win_start_clip,
                win_end_clip,
                tokens,
                rec_patches[0],
                is_imported=is_imported,
                width=width,
                height=height,
                manifest_box=manifest_box,
                take_index_box=take_index_box,
            )
            if patch_slice is not None:
                p_dir, p_entry, patch_start_tok = patch_slice
                video = store.load_video_window(p_dir, p_entry, patch_start_tok, tokens)
        # Composited fallback: build/reuse stack@<clip_id>.mp4 and VAE-encode only the selected window.
        if video is None:
            if vae is None:
                raise ValueError(
                    f"H3 Timeline: connect vae to load patched visual memory from clip {record['index']}"
                )
            source_index = _resolve_source_index(timeline, record)
            if timeline is None or source_index is None:
                raise ValueError(
                    f"H3 Timeline: timeline is required to composite patched visual memory for clip {record['index']}"
                )
            stack_entry = stacks.ensure_clip_stack(folder, timeline, manifest_box[0], source_index)
            if stack_entry is None or not stack_entry.get("video"):
                raise ValueError(
                    f"H3 Timeline: clip {record['index']} has no composited video for patched visual memory"
                )
            trim_in, trim_end, _ = stacks._box_trim(timeline, source_index)
            if is_retimed:
                local_indices, _ = _retimed_frame_indices(record, entry, entry_dir, delivered)
                speed = float(record.get("speed") or rules.DEFAULT_CLIP_SPEED)
                reverse = bool(record.get("reverse", False))
                visible = max(1, rules.retimed_frames(max(1, trim_end - trim_in), speed))
                first_src = local_indices[0]
                stack_start = max(
                    0,
                    min(
                        visible - 1,
                        int(round(((trim_end - 1 - first_src) if reverse else (first_src - trim_in)) / speed)),
                    ),
                )
            else:
                stack_start = stacks.head_handle_frames(stack_entry) + max(0, win_start_clip - trim_in)
            want_frames = (
                min(max(1, delivered), rules.MAX_FRAMES)
                if record.get("whole")
                else max(5, timing.frames_for_tokens(tokens))
            )
            vid = stack_entry.get("video") or {}
            target_w = int(width or entry.get("latent_width") or vid.get("width") or 0)
            target_h = int(height or entry.get("latent_height") or vid.get("height") or 0)
            video, _, _ = imported_videos.encode_clip_window(
                folder, stack_entry, stack_start, want_frames, target_w, target_h, vae, carry_audio=False,
            )
            if video.shape[2] > tokens:
                video = video[:, :, :tokens].clone()
    elif is_retimed:
        if vae is None:
            raise ValueError(
                f"H3 Timeline: connect vae to load retimed visual memory from box {record['index']}"
            )
        import os
        from . import box_checks, color
        delivered = (
            int(record["frames"])
            if record.get("frames") is not None
            else max(5, timing.frames_for_tokens(tokens))
        )
        grid_frames = max(5, timing.frames_for_tokens(tokens))
        local_indices, context = _retimed_frame_indices(record, entry, entry_dir, delivered)
        if len(local_indices) < grid_frames:
            local_indices = local_indices + local_indices[-1:] * (grid_frames - len(local_indices))
        else:
            local_indices = local_indices[:grid_frames]
        vid = entry.get("video") if isinstance(entry.get("video"), dict) else {}
        video_file = vid.get("file")
        video_path = os.path.join(entry_dir, video_file) if video_file else None
        has_video = bool(video_path and os.path.isfile(video_path))
        has_latents = store.has_segment_latents(entry_dir, entry)
        can_decode_latents = has_latents and hasattr(vae, "decode")
        space = (vid.get("color_space") or "sRGB") if vid else "sRGB"
        mp4_clean = (
            has_video
            and not box_checks.is_post_processed_video(entry)
            and space not in color.HDR_SPACES
        )
        if mp4_clean or (has_video and not can_decode_latents):
            target_w = int(width or entry.get("latent_width") or vid.get("width") or 0)
            target_h = int(height or entry.get("latent_height") or vid.get("height") or 0)
            frames_t = _load_retimed_video_frames(video_path, local_indices, target_w, target_h)
            video = vae.encode(frames_t)
        elif can_decode_latents:
            # Reorder/retime in pixel space and re-encode; never reverse raw causal H3 latents.
            raw_indices = [context + idx for idx in local_indices]
            lo_raw, hi_raw = min(raw_indices), max(raw_indices)
            lo_win = lo_raw // timing.GRID_STEP * timing.GRID_STEP
            start_tok = lo_win // timing.GRID_STEP * 5
            span_frames = hi_raw - lo_win + 1
            total_tok = timing.tokens_for_frames(entry["frames"])
            max_tok = max(1, total_tok - start_tok)
            span_tok = next((t for t in range(1, max_tok + 1)
                             if timing.frames_for_tokens(t) >= span_frames), max_tok)
            raw_lat = store.load_video_window(entry_dir, entry, start_tok, span_tok)
            decoded = vae.decode(raw_lat)
            decoded = decoded.reshape(-1, *decoded.shape[-3:])
            pick_idx = [min(len(decoded) - 1, max(0, r - lo_win)) for r in raw_indices]
            video = vae.encode(decoded[pick_idx])
        else:
            raise ValueError(f"H3 Timeline: memory source box {record['index']} has no decodable media to retime")
        if video.ndim == 4:
            video = video.unsqueeze(0)
        video = video[:1]
        if video.shape[2] > tokens:
            video = video[:, :, :tokens].clone()
    elif is_imported or (not store.has_segment_latents(entry_dir, entry) and store.has_segment_media(entry_dir, entry)):
        if vae is None:
            raise ValueError(
                f"H3 Timeline: connect vae to load visual memory from imported clip {record['index']}"
            )
        vid = entry.get("video") or {}
        target_w = int(width or vid.get("width") or 0)
        target_h = int(height or vid.get("height") or 0)
        if record.get("whole"):
            want_frames = min(max(1, int(record.get("frames") or store.played_frames(entry))), rules.MAX_FRAMES)
        else:
            want_frames = max(5, timing.frames_for_tokens(tokens))
        video, _, _ = imported_videos.encode_clip_window(
            entry_dir, entry, int(record["frame"]), want_frames, target_w, target_h, vae, carry_audio=False,
        )
        if video.shape[2] > tokens:
            video = video[:, :, :tokens].clone()
    else:
        video = store.load_video_window(entry_dir, entry, (int(record["frame"]) // timing.GRID_STEP) * 5, tokens)

    if video.ndim != 5 or video.shape[1] != 24 or video.shape[2] != tokens:
        raise ValueError(f"H3 Timeline: memory source box {record['index']} has an invalid H3 latent window")
    return video


def load(folder, entries, records, layer_entries=None, *, vae=None, width=None, height=None,
         manifest=None, take_index=None, timeline=None):
    """Read just the selected slices; lazily VAE-encode 5-frame or capped-whole windows for imported or composited clips."""
    if any("framepack_tier" in record for record in records):
        from . import framepack_memory
        return framepack_memory.load_packed_latents(
            folder, entries, records, layer_entries=layer_entries, vae=vae, width=width, height=height,
            manifest=manifest, take_index=take_index, timeline=timeline,
        )
    manifest_box = [manifest]
    take_index_box = [take_index]
    return [
        load_record_latent(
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
            default_tokens=2,
        )
        for record in records
    ]


def _resolve_record_entry(folder, entries, record, layer_entries, manifest_box, take_index=None):
    from . import stacks
    entry_dir = folder
    if "layer" in record:
        entry = (layer_entries or {}).get(record["layer"])
        if entry is None:
            return None, None
    elif record.get("source_take"):
        if manifest_box[0] is None:
            manifest_box[0] = store.load_manifest(folder)
        if take_index is None:
            take_index = stacks.TakeIndex(folder)
        resolved = stacks._find_take_by_created(folder, manifest_box[0], record["source_take"], take_index=take_index)
        if resolved is None:
            return None, None
        entry_dir, entry = resolved
    else:
        entry = entries.get(record["index"])
        if entry is None:
            return None, None
    return entry_dir, entry


def load_pixels(folder, entries, records, layer_entries=None, *, manifest=None, take_index=None, timeline=None):
    """Load pre-decoded RGB presentation frames for Qwen3-VL without running the H3 Video VAE.

    Checks `<stem>_mem.zip` first (raw 24 fps keyframes saved by `H3C_SaveSegment`), then falls back
    to targeted PyAV reads from an un-post-processed SDR 24 fps `<stem>.mp4` on disk, and returns
    `None` for any record that still needs `vae.decode(video)`.
    """
    import os
    import numpy as np
    import torch
    from . import box_checks, color, conditioning, media, stacks

    results = []
    manifest_box = [manifest]
    local_take_index = take_index
    for record in records:
        rec_patches = record.get("patches") or []
        if local_take_index is None and (record.get("source_take") or any(p.get("source_take") for p in rec_patches)):
            local_take_index = stacks.TakeIndex(folder)
        entry_dir, entry = _resolve_record_entry(
            folder, entries, record, layer_entries, manifest_box, take_index=local_take_index
        )
        if entry is None:
            results.append(None)
            continue
        tokens = int(record.get("tokens", 2))
        full_video = record.get("frames") is not None or tokens > 2
        delivered = int(record["frames"]) if record.get("frames") is not None else timing.frames_for_tokens(tokens)
        rel_indices = conditioning.sample_memory_indices(delivered, full_video)
        is_imported = bool(entry.get("imported") or (entry.get("timeline") or {}).get("imported"))
        context = int(entry.get("context_frames") or 0)
        is_retimed = _is_retimed_record(record) and "stack" not in entry
        sampled_local = None
        if is_retimed:
            retime_count = max(5, delivered) if not record.get("whole") else delivered
            local_indices, _ = _retimed_frame_indices(record, entry, entry_dir, retime_count)
            sampled_local = [local_indices[i] for i in rel_indices]
            mem_context = 0 if is_imported else context
            raw_indices = [mem_context + idx for idx in sampled_local]
        else:
            raw_indices = [int(record["frame"]) + i for i in rel_indices]
        timestamps = [i / timing.FPS for i in rel_indices]
        lw, lh = entry.get("latent_width"), entry.get("latent_height")

        if rec_patches and "layer" not in record:
            if manifest_box[0] is None and folder:
                manifest_box[0] = store.load_manifest(folder)
            if is_retimed and sampled_local is not None:
                clip_indices = sampled_local
                win_start_clip = min(clip_indices)
                win_end_clip = max(clip_indices) + 1
            else:
                win_start_clip, win_end_clip, _, _ = _record_clip_window(entry_dir, entry, record)
                clip_indices = [win_start_clip + i for i in rel_indices]
            context = int(entry.get("context_frames") or 0)
            loaded_patched = None

            # Fast path: single unfaded, unmasked patch covering the full window -> read patch@ _mem.zip or MP4.
            if len(rec_patches) == 1:
                p = rec_patches[0]
                if stacks.patch_raw_latent_eligible(p, win_start_clip, win_end_clip, allowed_kinds=stacks.VISUAL_PATCH_KINDS):
                    found = stacks._resolve_patch_entry(folder, manifest_box[0], p, take_index=local_take_index)
                    if found is not None:
                        p_dir, p_entry = found
                        if p_entry is not None:
                            p_origin = stacks._patch_origin_frame(p_entry, base_context_frames=context)
                            p_ctx = int(p_entry.get("context_frames") or 0)
                            p_lw = p_entry.get("latent_width") or lw
                            p_lh = p_entry.get("latent_height") or lh
                            mem_indices = [p_ctx + idx - p_origin for idx in clip_indices]
                            if all(idx >= 0 for idx in mem_indices):
                                cached = store.load_memory_frames(p_dir, p_entry, mem_indices)
                                if cached is not None and ((not p_lw or not p_lh) or (cached.shape[2] == int(p_lw) and cached.shape[1] == int(p_lh))):
                                    loaded_patched = (cached, timestamps)
                            if loaded_patched is None:
                                p_video = p_entry.get("video") if isinstance(p_entry.get("video"), dict) else None
                                p_filename = p_video.get("file") if p_video else None
                                p_space = (p_video.get("color_space") or "sRGB") if p_video else "sRGB"
                                p_fps = float(p_video.get("fps") or timing.FPS) if p_video else float(timing.FPS)
                                mp4_clip = [idx - p_origin for idx in clip_indices]
                                if (p_filename and os.path.basename(p_filename) == p_filename
                                        and p_space not in color.HDR_SPACES
                                        and all(0 <= idx < store.played_frames(p_entry) for idx in mp4_clip)):
                                    p_video_path = os.path.join(p_dir, p_filename)
                                    if os.path.isfile(p_video_path):
                                        mp4_indices = [media.window_at_fps(idx, 1, p_fps)[0] for idx in mp4_clip]
                                        try:
                                            found_frames = media.read_frames(p_video_path, mp4_indices)
                                            stacked = np.stack([found_frames[idx] for idx in mp4_indices], axis=0).astype(np.float32) / 255.0
                                            if (not p_lw or not p_lh) or (stacked.shape[2] == int(p_lw) and stacked.shape[1] == int(p_lh)):
                                                loaded_patched = (torch.from_numpy(stacked), timestamps)
                                        except Exception:
                                            pass

            # Composited path: read from stack@<clip_id>.mp4 with trim_in offset.
            if loaded_patched is None and timeline is not None:
                source_index = _resolve_source_index(timeline, record)
                if source_index is not None:
                    stack_entry = stacks.ensure_clip_stack(folder, timeline, manifest_box[0], source_index)
                    s_video = stack_entry.get("video") if isinstance(stack_entry, dict) and isinstance(stack_entry.get("video"), dict) else None
                    s_filename = s_video.get("file") if s_video else None
                    s_space = (s_video.get("color_space") or "sRGB") if s_video else "sRGB"
                    s_fps = float(s_video.get("fps") or timing.FPS) if s_video else float(timing.FPS)
                    if s_filename and os.path.basename(s_filename) == s_filename and s_space not in color.HDR_SPACES:
                        s_video_path = os.path.join(folder, s_filename)
                        if os.path.isfile(s_video_path):
                            trim_in, trim_end, _ = stacks._box_trim(timeline, source_index)
                            if is_retimed:
                                speed = float(record.get("speed") or rules.DEFAULT_CLIP_SPEED)
                                reverse = bool(record.get("reverse", False))
                                visible = max(1, rules.retimed_frames(max(1, trim_end - trim_in), speed))
                                stack_clip = [
                                    max(
                                        0,
                                        min(
                                            visible - 1,
                                            int(round(((trim_end - 1 - idx) if reverse else (idx - trim_in)) / speed)),
                                        ),
                                    )
                                    for idx in clip_indices
                                ]
                            else:
                                head_h = stacks.head_handle_frames(stack_entry)
                                stack_clip = [head_h + max(0, idx - trim_in) for idx in clip_indices]
                            stack_indices = [media.window_at_fps(idx, 1, s_fps)[0] for idx in stack_clip]
                            try:
                                found_frames = media.read_frames(s_video_path, stack_indices)
                                stacked = np.stack([found_frames[idx] for idx in stack_indices], axis=0).astype(np.float32) / 255.0
                                if (not lw or not lh) or (stacked.shape[2] == int(lw) and stacked.shape[1] == int(lh)):
                                    loaded_patched = (torch.from_numpy(stacked), timestamps)
                            except Exception:
                                pass

            results.append(loaded_patched)
            continue

        # Tier 1: cached raw keyframes written by H3C_SaveSegment (<stem>_mem.zip).
        cached = store.load_memory_frames(entry_dir, entry, raw_indices)
        if cached is not None and ((not lw or not lh) or (cached.shape[2] == int(lw) and cached.shape[1] == int(lh))):
            results.append((cached, timestamps))
            continue

        # Tier 2: un-post-processed SDR 24 fps native segment MP4 already on disk.
        video_info = entry.get("video") if isinstance(entry.get("video"), dict) else None
        filename = video_info.get("file") if video_info else None
        space = (video_info.get("color_space") or "sRGB") if video_info else "sRGB"
        played = store.played_frames(entry)
        mp4_indices = sampled_local if sampled_local is not None else [idx - context for idx in raw_indices]
        if (not is_imported and lw and lh
                and filename and os.path.basename(filename) == filename
                and not box_checks.is_post_processed_video(entry)
                and space not in color.HDR_SPACES
                and all(0 <= idx < played for idx in mp4_indices)):
            video_path = os.path.join(entry_dir, filename)
            if os.path.isfile(video_path):
                try:
                    found = media.read_frames(video_path, mp4_indices)
                    stacked = np.stack([found[idx] for idx in mp4_indices], axis=0).astype(np.float32) / 255.0
                    if stacked.shape[2] == int(lw) and stacked.shape[1] == int(lh):
                        results.append((torch.from_numpy(stacked), timestamps))
                        continue
                except Exception:
                    pass

        results.append(None)
    if any(record.get("spatial_scale", 1) > 1 for record in records):
        from . import framepack_memory
        results = [
            framepack_memory.downsample_pixels_for_record(rec, item)
            for rec, item in zip(records, results)
        ]
    return results


_CONTINUATION_LABELS = (
    "outgoing state of the current scene",
    "scene environment and lighting anchor",
    "latest state of the current scene",
    "earlier view of the current scene",
)


def with_note(prompt, records, first_video, cast=False, *, continuing=None, same_scene_cut=None):
    """`prompt` with the windows defined where H3 reads reference roles: in subject_definitions, else before
    [Shot 1]. H3 knows nothing of Timeline boxes. On Cast memory, a label that says what the window is "showing"
    ends the sentence; every other label is in brackets."""
    if continuing is None:
        continuing = any(item.get("label") in _CONTINUATION_LABELS for item in records)
    if same_scene_cut is None:
        same_scene_cut = not continuing and any(item.get("label") == "the moment before this cut" for item in records)
    note = "\n".join(f"<Video {first_video + i}> is an earlier moment of this film "
                     + (item["label"] if cast and item["label"].startswith("showing ") else f"({item['label']})") + "."
                     for i, item in enumerate(records))
    has_whole = any(item.get("whole") for item in records)
    is_new_scene = any(item.get("new_scene") for item in records)
    if has_whole:
        note += "\nUse these videos for reference generation of this new shot."
        if is_new_scene:
            note += ("\nThe preceding video provides visual history for details and movement carried forward; "
                     "this description defines the new setting, time, appearance, lighting, camera, composition and action.")
        else:
            note += ("\nKeep the scene's people, clothing, object appearance, layout, spatial relationships, lighting "
                     "and ongoing movement shown in these videos; the camera, composition and action follow this description.")
        note += (" Do not retain the reference camera, composition or shot progression. Begin the new shot "
                 "immediately: it starts already at the requested camera position and framing, without replaying, "
                 "moving or blending from the preceding shot.")
    elif is_new_scene:
        note += ("\nThis is a new scene: keep only the carried people, clothing and subject details shown in these videos; "
                 "this description defines the new setting, time, lighting, style, camera, composition and action.")
    elif continuing:
        has_env_anchor = any(
            "environment" in item.get("label", "") or "establishing" in item.get("label", "")
            for item in records
        )
        if has_env_anchor:
            note += (
                "\nContinue seamlessly from the outgoing state: preserve the environment, lighting and color palette "
                "from the scene anchor without re-introducing exited people or resetting the outgoing camera framing; "
                "only subjects currently active in the outgoing state or explicitly entering in this description appear, "
                "and camera movement, composition and action follow this description."
            )
        else:
            note += (
                "\nContinue seamlessly from the outgoing state: keep the active subjects' appearance, clothing, "
                "environment, lighting and color palette shown in these videos without re-introducing exited people or "
                "resetting the outgoing camera framing; camera movement, composition and action follow this description."
            )
    elif same_scene_cut:
        note += (
            "\nKeep the scene's active people, clothing, object appearance, room layout, spatial relationships and "
            "lighting shown in these videos without introducing unscheduled people; the camera, composition and action "
            "follow this description. Do not retain the reference camera or composition: begin the new shot immediately "
            "at the requested camera position and framing."
        )
    else:
        note += ("\nThe target video keeps the people, clothing, setting, lighting and style these videos show; "
                 "its camera, composition and action follow this description.")
    definitions = DEFINITIONS.search(prompt)
    if definitions:
        end = SECTION_BREAK.search(prompt, definitions.end())
        at = end.start() if end else len(prompt)
        return prompt[:at] + "\n" + note + prompt[at:]
    shot = FIRST_SHOT.search(prompt)
    if shot:
        return prompt[:shot.start(1)] + note + "\n" + prompt[shot.start(1):]
    return prompt + "\n" + note


def box_prompt(timeline, index, context, plan, records, *, trigger_words=""):
    """What H3 receives for box `index` planned as `plan`, with `records` noted before its timed text and dialogue."""
    slots = plan.slots
    box = timeline.boxes[index]
    prose = rules.inject_trigger_words(rules.rewrite(rules.assemble_prompt(timeline, index, context), slots.tags),
                                       trigger_words)
    first_video = 1 + len(slots.video_inputs) + sum(ref["kind"] == "video" for ref in slots.refmods)
    if box.memory == "framepack":
        from . import framepack_memory
        prose = framepack_memory.format_prompt_note(
            prose, records, first_video, continuing=not rules.is_fresh(timeline, index), new_scene=bool(box.cut and box.new_scene)
        )
        return rules.timed_prompt(timeline, index, context, prose, slots.mode, plan.text_window)
    prose = with_note(
        prose,
        records,
        first_video,
        cast=box.memory == "cast",
        continuing=not plan.fresh,
        same_scene_cut=bool(box.cut and not box.new_scene),
    )
    return rules.timed_prompt(timeline, index, context, prose, slots.mode, plan.text_window)
