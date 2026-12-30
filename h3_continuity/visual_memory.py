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


def records(timeline, index, folder, entries, is_done, width=None, height=None, layer_entries=None, *,
            manifest=None, take_index=None):
    """The memory windows of box `index`. A moment of a clip with several videos reads the video on screen then, and
    the whole-video replay reads the closing one, from `layer_entries` (the up-to-date layer renders, by layer id)."""
    if timeline.boxes[index].memory == "framepack":
        from . import framepack_memory
        return framepack_memory.build_records(
            timeline, index, folder, entries, is_done, width=width, height=height, layer_entries=layer_entries
        )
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
        if whole:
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
                   and item.get("layer") == record.get("layer") for item in result):
            result.append(record)
    return result


def load(folder, entries, records, layer_entries=None, *, vae=None, width=None, height=None,
         manifest=None, take_index=None):
    """Read just the selected slices; lazily VAE-encode 5-frame or capped-whole windows for imported clips."""
    if any("framepack_tier" in record for record in records):
        from . import framepack_memory
        return framepack_memory.load_packed_latents(
            folder, entries, records, layer_entries=layer_entries, vae=vae, width=width, height=height
        )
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
        if is_imported or (not store.has_segment_latents(entry_dir, entry) and store.has_segment_media(entry_dir, entry)):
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
        raw_indices = [int(record["frame"]) + i for i in rel_indices]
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
