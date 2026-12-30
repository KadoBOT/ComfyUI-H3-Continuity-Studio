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


def _record_clip_window(entry_dir, entry, record):
    """Return `(win_start_clip, win_end_clip, delivered, tokens)` in clip-local 24fps frames."""
    tokens = int(record.get("tokens", 2))
    is_imported = bool(entry.get("imported") or (entry.get("timeline") or {}).get("imported"))
    has_latents = (not is_imported) and store.has_segment_latents(entry_dir, entry)
    context = int(entry.get("context_frames") or 0) if has_latents else 0
    win_start_clip = max(0, int(record["frame"]) - context)
    if record.get("whole") and record.get("frames") is not None:
        delivered = max(1, int(record["frames"]))
    else:
        delivered = timing.frames_for_tokens(tokens)
    return win_start_clip, win_start_clip + delivered, delivered, tokens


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
        if video == timeline.boxes[source].id:
            box_patches = stacks._box_patches(timeline, source)
            if box_patches:
                if manifest is None and folder:
                    manifest = store.load_manifest(folder)
                if take_index is None and folder and any(p.get("source_take") for p in box_patches):
                    take_index = stacks.TakeIndex(folder)
                active_patches = stacks._active_patches(
                    folder, timeline, manifest, source, entry, take_index=take_index
                )
                win_start_clip, win_end_clip, _, _ = _record_clip_window(entry_dir, entry, record)
                overlapping = [
                    stacks.visual_patch_stamp_record(p, p_dir, p_entry)
                    for (p, p_dir, p_entry) in active_patches
                    if p.get("kind") in stacks.VISUAL_PATCH_KINDS
                    and p["out_frame"] > win_start_clip
                    and p["in_frame"] < win_end_clip
                ]
                if overlapping:
                    record["patches"] = overlapping
        if not any(item["index"] == record["index"] and item["frame"] == record["frame"]
                   and item.get("whole", False) == record.get("whole", False)
                   and item.get("layer") == record.get("layer") for item in result):
            result.append(record)
    return result


def load(folder, entries, records, layer_entries=None, *, vae=None, width=None, height=None,
         manifest=None, take_index=None, timeline=None):
    """Read just the selected slices; lazily VAE-encode 5-frame or capped-whole windows for imported or composited clips."""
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
        rec_patches = record.get("patches") or []
        video = None
        if rec_patches and "layer" not in record:
            if manifest is None and folder:
                manifest = store.load_manifest(folder)
            if take_index is None and folder and any(p.get("source_take") for p in rec_patches):
                take_index = stacks.TakeIndex(folder)
            win_start_clip, win_end_clip, delivered, _ = _record_clip_window(entry_dir, entry, record)
            # Zero-VAE fast path: single unfaded, unmasked AI patch covering the full window with valid latents.
            if len(rec_patches) == 1:
                p = rec_patches[0]
                if stacks.patch_raw_latent_eligible(p, win_start_clip, win_end_clip):
                    found = stacks._resolve_patch_entry(folder, manifest, p, take_index=take_index)
                    if found is not None:
                        p_dir, p_entry = found
                        if p_entry is not None and store.has_segment_latents(p_dir, p_entry):
                            patch_win = p_entry.get("patch_window") or (p_entry.get("timeline") or {}).get("patch_window") or {}
                            is_full = bool(p_entry.get("latent_is_full_clip") or patch_win.get("is_full_clip", True))
                            out_start_l = 0 if is_full else int(patch_win.get("output_start_l") or 0)
                            base_ctx = int(entry.get("context_frames") or 0)
                            base_start_l = (
                                int(record["frame"])
                                if (not is_imported and store.has_segment_latents(entry_dir, entry))
                                else (base_ctx + win_start_clip)
                            )
                            patch_start_l = base_start_l - out_start_l
                            if patch_start_l >= 0 and patch_start_l % timing.GRID_STEP == 0:
                                patch_start_tok = (patch_start_l // timing.GRID_STEP) * 5
                                patch_total_tok = store.video_tokens(p_dir, p_entry)
                                if patch_start_tok + tokens <= patch_total_tok:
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
                stack_entry = stacks.ensure_clip_stack(folder, timeline, manifest, source_index)
                if stack_entry is None or not stack_entry.get("video"):
                    raise ValueError(
                        f"H3 Timeline: clip {record['index']} has no composited video for patched visual memory"
                    )
                trim_in, _, _ = stacks._box_trim(timeline, source_index)
                stack_start = max(0, win_start_clip - trim_in)
                want_frames = min(max(1, delivered), rules.MAX_FRAMES) if record.get("whole") else timing.frames_for_tokens(tokens)
                vid = stack_entry.get("video") or {}
                target_w = int(width or entry.get("latent_width") or vid.get("width") or 0)
                target_h = int(height or entry.get("latent_height") or vid.get("height") or 0)
                video, _, _ = imported_videos.encode_clip_window(
                    folder, stack_entry, stack_start, want_frames, target_w, target_h, vae, carry_audio=False,
                )
                if video.shape[2] > tokens:
                    video = video[:, :, :tokens]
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
        raw_indices = [int(record["frame"]) + i for i in rel_indices]
        timestamps = [i / timing.FPS for i in rel_indices]
        lw, lh = entry.get("latent_width"), entry.get("latent_height")

        if rec_patches and "layer" not in record:
            if manifest_box[0] is None and folder:
                manifest_box[0] = store.load_manifest(folder)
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
                            trim_in, _, _ = stacks._box_trim(timeline, source_index)
                            stack_clip = [max(0, idx - trim_in) for idx in clip_indices]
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
