"""Original H3 video latents used as visual references, separate from seam context."""

import re

from . import layers, store, timeline as rules, timing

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


def _is_retimed_record(record):
    """Whether `record` applies non-default reverse or constant-speed retiming."""
    return bool(record.get("reverse", False)) or float(record.get("speed", 1.0)) != 1.0


def _record_source_indices(record, entry, rel_indices):
    """Map visible relative frame indices `rel_indices` to raw `entry` frame indices."""
    base = int(record["frame"])
    if not _is_retimed_record(record):
        return [base + int(i) for i in rel_indices]

    reverse = bool(record.get("reverse", False))
    speed = float(record.get("speed", 1.0))
    tokens = int(record.get("tokens", 2))
    delivered = int(record["frames"]) if record.get("frames") is not None else timing.frames_for_tokens(tokens)
    retime_win = record.get("retime_window")
    if isinstance(retime_win, (list, tuple)) and len(retime_win) == 3:
        raw_lo, raw_hi, out_start = int(retime_win[0]), int(retime_win[1]), int(retime_win[2])
        trimmed = max(0, raw_hi - raw_lo)
        return [
            rules.retimed_source_frame(out_start + int(i), trimmed, raw_lo, speed, reverse)
            for i in rel_indices
        ]

    # Fallback for synthetic retimed records without `retime_window`:
    # treat [base, base + delivered * speed) as the local source span.
    span = max(1.0, float(delivered) * speed)
    upper = max(0, int(entry.get("frames") or 0) - 1) if entry and entry.get("frames") else None
    indices = []
    for i in rel_indices:
        out_t = int(i) + 0.5
        src_local = out_t * speed
        if reverse:
            src_local = span - src_local
        src_local = min(max(0.0, src_local), max(0.0, span - 1e-6))
        idx = base + int(src_local)
        if upper is not None:
            idx = min(max(0, idx), upper)
        indices.append(idx)
    return indices


def _load_retimed_video_frames(video_path, raw_indices, width, height):
    """Stream-decode only the unique frames needed for `raw_indices` and return `[K, H, W, 3]` float32 tensor."""
    from fractions import Fraction
    import av
    import numpy as np
    import torch
    from . import color as color_mod, media

    src_w, src_h, _, _, src_rate, src_space = media._signature(video_path)
    target_w = int(width or src_w)
    target_h = int(height or src_h)
    src_count = media._source_frames(video_path, 0, None)
    picks, _ = media._picks(0, src_count, src_rate, Fraction(timing.FPS), Fraction(0))
    if not picks:
        raise ValueError(f"H3 Timeline: {video_path!r} has no decodable frames.")
    mapped_picks = [picks[min(max(0, int(idx)), len(picks) - 1)] for idx in raw_indices]
    wanted = set(mapped_picks)
    end_pick = max(wanted)
    found = {}
    last_frame = None
    with av.open(video_path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            if number in wanted:
                found[number] = media._frame_to_rgb(frame, src_space, "sRGB", target_w, target_h, color_mod)
            if number >= end_pick:
                break
            last_frame = frame
    missing = wanted - found.keys()
    if missing:
        if last_frame is None:
            raise ValueError(f"H3 Timeline: {video_path!r} has no decodable frames.")
        fallback = media._frame_to_rgb(last_frame, src_space, "sRGB", target_w, target_h, color_mod)
        for p in missing:
            found[p] = fallback
    stacked = np.stack([found[p] for p in mapped_picks], axis=0).astype(np.float32, copy=False)
    return torch.from_numpy(stacked)


def _encode_retimed_window(entry_dir, entry, record, tokens, vae, width, height, is_imported):
    """Decode only the minimal source slice, resample in retimed playback order, and VAE-encode."""
    import os
    import torch

    if vae is None:
        raise ValueError(
            f"H3 Timeline: connect vae to load retimed visual memory from clip {record['index']}"
        )
    if record.get("whole"):
        want_frames = min(max(1, int(record.get("frames") or store.played_frames(entry))), rules.MAX_FRAMES)
    else:
        want_frames = timing.frames_for_tokens(tokens)
    grid_frames = (5 if want_frames <= 5
                   else timing.GRID_STEP * -(-(want_frames - 5) // timing.GRID_STEP) + 5)
    raw_indices = _record_source_indices(record, entry, range(want_frames))

    if is_imported or (not store.has_segment_latents(entry_dir, entry) and store.has_segment_media(entry_dir, entry)):
        vid = entry.get("video") or {}
        if not vid.get("file"):
            raise ValueError(f"H3 Timeline: memory source box {record['index']} has no video file to encode.")
        video_path = os.path.join(entry_dir, vid["file"])
        target_w = int(width or vid.get("width") or 0)
        target_h = int(height or vid.get("height") or 0)
        resampled = _load_retimed_video_frames(video_path, raw_indices, target_w, target_h)
    else:
        min_raw = max(0, min(raw_indices))
        max_raw = max(min_raw, max(raw_indices))
        slice_start_frame = (min_raw // timing.GRID_STEP) * timing.GRID_STEP
        slice_start_tok = (slice_start_frame // timing.GRID_STEP) * 5
        total_tok = timing.tokens_for_frames(entry["frames"])
        needed_frames = max_raw - slice_start_frame + 1
        slice_grid_frames = (5 if needed_frames <= 5
                             else timing.GRID_STEP * -(-(needed_frames - 5) // timing.GRID_STEP) + 5)
        slice_tokens = min(max(1, total_tok - slice_start_tok), timing.tokens_for_frames(slice_grid_frames))
        raw_latent = store.load_video_window(entry_dir, entry, slice_start_tok, slice_tokens)
        with torch.no_grad():
            decoded = vae.decode(raw_latent)
        decoded = decoded.reshape(-1, *decoded.shape[-3:])
        local_picks = [min(max(0, idx - slice_start_frame), int(decoded.shape[0]) - 1) for idx in raw_indices]
        resampled = decoded[local_picks].contiguous()
        target_w = int(width or 0)
        target_h = int(height or 0)
        if target_w > 0 and target_h > 0 and (int(resampled.shape[2]) != target_w or int(resampled.shape[1]) != target_h):
            resampled = (
                torch.nn.functional.interpolate(
                    resampled.permute(0, 3, 1, 2),
                    size=(target_h, target_w),
                    mode="bilinear",
                    align_corners=False,
                )
                .permute(0, 2, 3, 1)
                .contiguous()
            )

    if int(resampled.shape[0]) < grid_frames:
        pad = resampled[-1:].expand(grid_frames - int(resampled.shape[0]), -1, -1, -1)
        resampled = torch.cat([resampled, pad], dim=0)

    with torch.no_grad():
        video = vae.encode(resampled)
    if video.ndim == 4:
        video = video.unsqueeze(0)
    video = video[:1]
    if video.shape[2] > tokens:
        video = video[:, :, :tokens]
    return video


def records(timeline, index, folder, entries, is_done, width=None, height=None, layer_entries=None, *,
            manifest=None, take_index=None):
    """The memory windows of box `index`. A moment of a clip with several videos reads the video on screen then, and
    the whole-video replay reads the closing one, from `layer_entries` (the up-to-date layer renders, by layer id)."""
    from . import stacks
    result = []
    for number, (source, frame, label) in enumerate(rules.memory_sources(timeline, index)):
        whole = number == 0 and rules.replays_previous(timeline, index)
        video = layers.closing(timeline, source) if whole else layers.on_screen(timeline, source, frame)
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
                if manifest is None:
                    manifest = store.load_manifest(folder)
                if take_index is None:
                    take_index = stacks.TakeIndex(folder)
                resolved = stacks._find_take_by_created(folder, manifest, pinned_source, take_index=take_index)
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
        trim_in, trim_end, base_frames = stacks._box_trim(timeline, source)
        speed = rules.clip_speed(timeline, source)
        reverse = rules.clip_reverse(timeline, source)
        retimed = reverse or speed != 1.0
        clamped_frame = frame
        if trim_in > 0 or trim_end < base_frames:
            clamped_frame = max(trim_in, min(frame, max(trim_in, trim_end - 5)))
        # Two tokens are five frames. Starting on a full 17-frame cycle preserves H3's temporal phase; the first
        # cycle after the carried frames keeps the window on the source box's own frames.
        raw = window_frame(entry, clamped_frame)
        record = {"box": timeline.boxes[source].id, "index": source + 1, "frame": raw, "label": label,
                  "created": entry.get("created"), "layout": (entry.get("timeline") or {}).get("layout"),
                  "file_stamp": store.latent_stamp(entry_dir, entry)}
        if pinned_source is not None:
            record["source_take"] = pinned_source
        if video != timeline.boxes[source].id:
            record["layer"] = video
        if timeline.boxes[index].new_scene:
            record["new_scene"] = True
        if retimed:
            context = int(entry.get("context_frames") or 0)
            raw_base = 0 if (is_imported or not store.has_segment_latents(entry_dir, entry)) else context
            entry_played = store.played_frames(entry)
            effective_end = min(entry_played, trim_end) if trim_end < base_frames else entry_played
            effective_trim_in = min(max(0, trim_in), max(0, effective_end - 1)) if effective_end > 0 else 0
            trimmed_frames = max(0, effective_end - effective_trim_in)
            visible = rules.retimed_frames(trimmed_frames, speed)
            if whole:
                delivered = min(MAX_REPLAY_FRAMES, max(1, visible))
                out_start = max(0, visible - delivered)
                grid_total = (5 if delivered <= 5
                              else timing.GRID_STEP * -(-(delivered - 5) // timing.GRID_STEP) + 5)
                tokens = timing.tokens_for_frames(grid_total)
                src_indices = [
                    raw_base + rules.retimed_source_frame(out_start + i, trimmed_frames, effective_trim_in, speed, reverse)
                    for i in range(delivered)
                ]
                start_frame = min(src_indices) if src_indices else (raw_base + effective_trim_in)
                record.update(frame=start_frame, tokens=tokens, frames=delivered, whole=True,
                              new_scene=timeline.boxes[index].new_scene)
            else:
                win_len = min(5, max(1, visible))
                clamped = max(effective_trim_in, min(int(frame), max(effective_trim_in, effective_end - 1)))
                max_out = max(0, visible - win_len)
                if reverse:
                    out_start = min(max_out, max(0, int((effective_end - 1 - clamped) / speed)))
                else:
                    out_start = min(max_out, max(0, int((clamped - effective_trim_in) / speed)))
                src_indices = [
                    raw_base + rules.retimed_source_frame(out_start + i, trimmed_frames, effective_trim_in, speed, reverse)
                    for i in range(win_len)
                ]
                record["frame"] = min(src_indices) if src_indices else (raw_base + effective_trim_in)
            if reverse:
                record["reverse"] = True
            if speed != 1.0:
                record["speed"] = speed
            record["retime_window"] = [raw_base + effective_trim_in, raw_base + effective_end, out_start]
        elif whole:
            # Cap silent-cut replay to a trailing phase-aligned window of the source clip's own played frames
            # (never replaying prior carried context_frames or an entire 124-209f video through Qwen3-VL + Veda).
            context = entry.get("context_frames", 0)
            effective_played = min(store.played_frames(entry), trim_end) if trim_end < base_frames else store.played_frames(entry)
            if is_imported or not store.has_segment_latents(entry_dir, entry):
                own_lo = max(0, trim_in)
                own_hi = max(own_lo + 1, effective_played)
                start_frame = max(own_lo, own_hi - MAX_REPLAY_FRAMES)
                delivered = min(MAX_REPLAY_FRAMES, max(1, own_hi - start_frame))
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
        if not any(item["index"] == record["index"] and item["frame"] == record["frame"]
                   and item.get("whole", False) == record.get("whole", False)
                   and item.get("layer") == record.get("layer")
                   and bool(item.get("reverse", False)) == bool(record.get("reverse", False))
                   and float(item.get("speed", 1.0)) == float(record.get("speed", 1.0))
                   for item in result):
            result.append(record)
    return result


def load(folder, entries, records, layer_entries=None, *, vae=None, width=None, height=None,
         manifest=None, take_index=None):
    """Read just the selected slices; lazily VAE-encode 5-frame or capped-whole windows for imported clips."""
    from . import imported_videos, stacks
    windows = []
    for record in records:
        tokens = record.get("tokens", 2)
        entry_dir = folder
        if "layer" in record:
            entry = (layer_entries or {}).get(record["layer"])
            if entry is None:
                raise ValueError(
                    f"H3 Timeline: memory source box {record['index']}'s video layer {record['layer']!r} is missing"
                )
        elif record.get("source_take"):
            if manifest is None:
                manifest = store.load_manifest(folder)
            if take_index is None:
                take_index = stacks.TakeIndex(folder)
            resolved = stacks._find_take_by_created(folder, manifest, record["source_take"], take_index=take_index)
            if resolved is None:
                raise ValueError(f"H3 Timeline: memory source box {record['index']} pinned take is missing")
            entry_dir, entry = resolved
        else:
            entry = entries[record["index"]]
        is_imported = bool(entry.get("imported") or (entry.get("timeline") or {}).get("imported"))
        if _is_retimed_record(record):
            video = _encode_retimed_window(entry_dir, entry, record, tokens, vae, width, height, is_imported)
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
                want_frames = timing.frames_for_tokens(tokens)
            video, _, _ = imported_videos.encode_clip_window(
                entry_dir, entry, int(record["frame"]), want_frames, target_w, target_h, vae, carry_audio=False,
            )
            if video.shape[2] > tokens:
                video = video[:, :, :tokens]
        else:
            video = store.load_video_window(entry_dir, entry, record["frame"] // 17 * 5, tokens)
        if video.ndim != 5 or video.shape[1] != 24 or video.shape[2] != tokens:
            raise ValueError(f"H3 Timeline: memory source box {record['index']} has an invalid H3 latent window")
        windows.append(video)
    return windows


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


def load_pixels(folder, entries, records, layer_entries=None, *, manifest=None, take_index=None):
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
        if local_take_index is None and record.get("source_take"):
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
        raw_indices = _record_source_indices(record, entry, rel_indices)
        timestamps = [i / timing.FPS for i in rel_indices]

        # Tier 1: cached raw keyframes written by H3C_SaveSegment (<stem>_mem.zip).
        lw, lh = entry.get("latent_width"), entry.get("latent_height")
        cached = store.load_memory_frames(entry_dir, entry, raw_indices)
        if cached is not None and ((not lw or not lh) or (cached.shape[2] == int(lw) and cached.shape[1] == int(lh))):
            results.append((cached, timestamps))
            continue

        # Tier 2: un-post-processed SDR 24 fps native segment MP4 already on disk.
        is_imported = bool(entry.get("imported") or (entry.get("timeline") or {}).get("imported"))
        video_info = entry.get("video") if isinstance(entry.get("video"), dict) else None
        filename = video_info.get("file") if video_info else None
        space = (video_info.get("color_space") or "sRGB") if video_info else "sRGB"
        context = int(entry.get("context_frames") or 0)
        played = store.played_frames(entry)
        if (not is_imported and lw and lh
                and filename and os.path.basename(filename) == filename
                and not box_checks.is_post_processed_video(entry)
                and space not in color.HDR_SPACES
                and all(context <= idx < context + played for idx in raw_indices)):
            video_path = os.path.join(entry_dir, filename)
            if os.path.isfile(video_path):
                mp4_indices = [idx - context for idx in raw_indices]
                try:
                    found = media.read_frames(video_path, mp4_indices)
                    stacked = np.stack([found[idx] for idx in mp4_indices], axis=0).astype(np.float32) / 255.0
                    if stacked.shape[2] == int(lw) and stacked.shape[1] == int(lh):
                        results.append((torch.from_numpy(stacked), timestamps))
                        continue
                except Exception:
                    pass

        results.append(None)
    return results


def with_note(prompt, records, first_video, cast=False):
    """`prompt` with the windows defined where H3 reads reference roles: in subject_definitions, else before
    [Shot 1]. H3 knows nothing of Timeline boxes. On Cast memory, a label that says what the window is "showing"
    ends the sentence; every other label is in brackets."""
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
    prose = rules.inject_trigger_words(rules.rewrite(rules.assemble_prompt(timeline, index, context), slots.tags),
                                       trigger_words)
    prose = with_note(prose, records, 1 + len(slots.video_inputs) + sum(ref["kind"] == "video" for ref in slots.refmods),
                      cast=timeline.boxes[index].memory == "cast")
    return rules.timed_prompt(timeline, index, context, prose, slots.mode, plan.text_window)
