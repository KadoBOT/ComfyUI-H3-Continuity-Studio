"""Resolve video continuity settings and visual memory into still-generation continuity references."""

import copy
import dataclasses
import hashlib
import io
import json
import math
import os
import re

from PIL import Image, ImageOps

from . import cast_memory, layers, media, prompt_fields, store, story_bible
from . import timeline as rules
from .timing import FPS

MODES = ("off", "continue", "scene", "scene_tail", "selected", "cast", "framepack")
MID_ACTION_MIN_FRAMES = 15
MID_ACTION_RATIO = 0.40
MID_ACTION_LABEL = "mid-action view from previous clip"
_SHOT_1_RE = re.compile(r"\[Shot\s+1\]", re.IGNORECASE)
_VIDEO_FOOTER_RE = re.compile(r"\n[ \t]*(?:overall_soundscape|non_diegetic_music)[ \t]*:", re.IGNORECASE)
_VIDEO_HEADER_RE = re.compile(r"^\s*integrated_multimodal_description[ \t]*:[ \t]*\r?\n?", re.IGNORECASE)


def _normalize_target(target):
    if not isinstance(target, dict):
        return {"kind": "first"}
    kind = target.get("kind")
    if kind == "shot":
        shot = target.get("shot")
        if shot == 1:
            return {"kind": "first"}
        return {"kind": "shot", "shot": shot}
    if kind in ("first", "last"):
        return {"kind": kind}
    return {"kind": "first"}


def _preview_target_key(item):
    if not isinstance(item, dict):
        return None
    if "target" in item and isinstance(item["target"], dict):
        norm = _normalize_target(item["target"])
        return (norm["kind"], norm.get("shot"))
    shot = item.get("shot")
    if isinstance(shot, int) and shot >= 1:
        return ("first", None) if shot == 1 else ("shot", shot)
    return None


def _matching_preview(previews, target):
    want = (target["kind"], target.get("shot"))
    for item in previews or ():
        if _preview_target_key(item) == want:
            return item
    return None


def _take_hash(entry):
    logical = [
        entry.get("created"),
        (entry.get("timeline") or {}).get("box"),
        (entry.get("timeline") or {}).get("layout"),
    ]
    return hashlib.sha256(json.dumps(logical, sort_keys=True).encode()).hexdigest()


def _file_stamp(path):
    stat = os.stat(path)
    return [stat.st_mtime_ns, stat.st_size]


def _box_source_take(parsed, index):
    source_takes = getattr(parsed, "source_take", None) or ()
    if 0 <= index < len(source_takes):
        value = source_takes[index]
        if isinstance(value, str) and value:
            return value
    return None


def _trim_window(parsed, index, played):
    """Return `(trim_in, trim_end)` clamped to `[0, played]` with at least one visible frame."""
    played = max(1, int(played))
    ti_list = getattr(parsed, "trim_in", None) or ()
    to_list = getattr(parsed, "trim_out", None) or ()
    raw_in = int(ti_list[index] or 0) if 0 <= index < len(ti_list) else 0
    raw_out = to_list[index] if 0 <= index < len(to_list) else None
    trim_in = min(max(0, raw_in), played - 1)
    if raw_out is None:
        trim_end = played
    else:
        trim_end = min(played, max(trim_in + 1, int(raw_out)))
    return trim_in, trim_end


def _get_saved_takes(folder, saved_takes_cache):
    """Return cached or caller-provided `saved_takes`, scanning `takes/` at most once per resolve()."""
    if saved_takes_cache is not None and saved_takes_cache["takes"] is not None:
        return saved_takes_cache["takes"]
    if not folder:
        return []
    from . import takes
    loaded = takes.saved_takes(folder)
    if saved_takes_cache is not None:
        saved_takes_cache["takes"] = loaded
    return loaded


def _find_take_by_created(folder, manifest, created_id, saved_takes_cache=None):
    """Locate an immutable take by `created` across active manifest sections first, then archived `takes/`."""
    if not created_id:
        return None
    if isinstance(manifest, dict):
        for section in ("segments", "patches", "layers"):
            for entry in manifest.get(section) or ():
                if isinstance(entry, dict) and entry.get("created") == created_id:
                    return folder, entry
    for saved in _get_saved_takes(folder, saved_takes_cache):
        if not isinstance(saved, dict):
            continue
        entry = saved.get("entry")
        if isinstance(entry, dict) and entry.get("created") == created_id:
            rel = saved.get("folder")
            entry_dir = os.path.join(folder, rel) if (folder and isinstance(rel, str) and rel) else folder
            return entry_dir, entry
    return None


def _manifest_entries(parsed, manifest, folder):
    """Map box_id -> newest placed segment entry, and layer_id -> layer entry, without mutating `manifest`."""
    if manifest is None and folder:
        manifest = store.load_manifest(folder)
    if not isinstance(manifest, dict):
        return {}, {}, "", None
    seq_name = os.path.basename(folder) if folder else str(manifest.get("name") or "")
    ids = {box.id for box in parsed.boxes}
    by_box = {}
    for entry in manifest.get("segments", []) or ():
        if not isinstance(entry, dict):
            continue
        box_id = store.box_of(entry)
        if box_id in ids:
            held = by_box.get(box_id)
            if held is None or str(entry.get("created", "")) >= str(held.get("created", "")):
                by_box[box_id] = entry
    # Legacy fallback for segments indexed without timeline.box
    for entry in manifest.get("segments", []) or ():
        if not isinstance(entry, dict) or store.box_of(entry) is not None:
            continue
        idx = entry.get("index")
        if isinstance(idx, int) and 1 <= idx <= len(parsed.boxes):
            box_id = parsed.boxes[idx - 1].id
            by_box.setdefault(box_id, entry)
    by_layer = {
        entry["layer"]: entry
        for entry in (manifest.get("layers", []) or ())
        if isinstance(entry, dict) and entry.get("layer")
    }
    return by_box, by_layer, seq_name, manifest


def _scene_start_index(parsed, index):
    indices = rules.track_indices(parsed, index)
    indices = indices[: indices.index(index) + 1]
    pos = max(
        p
        for p, i in enumerate(indices)
        if p == 0 or (parsed.boxes[i].cut and parsed.boxes[i].new_scene) or parsed.boxes[i].plate_changes
    )
    return indices[pos]


def _box_played(parsed, index):
    return max(1, rules.played_frames(parsed, index))


def _target_frame(parsed, index, target, context_frames):
    probe = rules.with_box(parsed, index, dataclasses.replace(parsed.boxes[index], previews=[{"target": dict(target), "frame": 0}]))
    try:
        resolved = rules.resolved_previews(probe, index, context_frames)
    except ValueError:
        resolved = []
    if resolved:
        return int(resolved[0]["frame"])
    if target["kind"] == "first":
        return 0
    try:
        frames, carried = rules.box_length(parsed, index, context_frames)
    except ValueError:
        frames, carried = _box_played(parsed, index), 0
    return max(0, frames - (0 if carried else 1))


def _guide_file_exists(guide_file):
    if not isinstance(guide_file, dict):
        return False
    try:
        from . import stills
        stills.file_path(guide_file)
        return True
    except (ValueError, OSError, KeyError, TypeError):
        return False


def _within_box_guide(parsed, index, target, context_frames, folder):
    """Nearest earlier accepted preview guide inside box `index` for `shot N > 1` or `last`."""
    if target["kind"] == "first":
        return None
    if not any(isinstance(p, dict) and p.get("guide") for p in parsed.boxes[index].previews):
        return None
    frame = _target_frame(parsed, index, target, context_frames)
    if frame <= 0:
        return None
    try:
        resolved = rules.resolved_previews(parsed, index, context_frames)
    except ValueError:
        resolved = []
    earlier = [
        item
        for item in resolved
        if isinstance(item, dict) and item.get("guide") and 0 <= item.get("frame", -1) < frame
    ]
    if not earlier:
        return None
    best = max(earlier, key=lambda item: item["frame"])
    if folder is not None and not _guide_file_exists(best["guide"]):
        return None
    best_frame = int(best["frame"])
    same_clip_opening = best_frame == 0
    if same_clip_opening:
        guide_label = "opening frame of this clip (t=0s)"
    else:
        elapsed_s = round(best_frame / FPS, 1)
        guide_label = f"earlier guide in this clip (t={elapsed_s:g}s)"
    return {
        "kind": "guide",
        "box": index,
        "box_id": parsed.boxes[index].id,
        "clip": index + 1,
        "frame": best_frame,
        "closing": False,
        "label": guide_label,
        "scope": "full",
        "same_clip": True,
        "same_clip_opening": same_clip_opening,
        "pin": None,
        "file": copy.deepcopy(best["guide"]),
        "video_path": None,
        "fps": None,
    }


def _same_scene_fallback_guide(parsed, index, context_frames, folder):
    """Nearest earlier accepted preview guide in an earlier box of the same scene on the same track."""
    start = _scene_start_index(parsed, index)
    track = rules.track_indices(parsed, index)
    pos = track.index(index)
    start_pos = track.index(start)
    for at in reversed(track[start_pos:pos]):
        if not any(isinstance(p, dict) and p.get("guide") for p in parsed.boxes[at].previews):
            continue
        try:
            frames, carried = rules.box_length(parsed, at, context_frames)
            last = frames - (0 if carried else 1)
            resolved = rules.resolved_previews(parsed, at, context_frames)
        except ValueError:
            continue
        candidates = [
            item
            for item in resolved
            if isinstance(item, dict) and item.get("guide") and 0 <= item.get("frame", -1) <= last
        ]
        if not candidates:
            continue
        best = max(candidates, key=lambda item: item["frame"])
        if folder is not None and not _guide_file_exists(best["guide"]):
            continue
        return {
            "kind": "guide",
            "box": at,
            "box_id": parsed.boxes[at].id,
            "clip": at + 1,
            "frame": int(best["frame"]),
            "closing": False,
            "label": "earlier accepted guide",
            "scope": "full",
            "pin": None,
            "file": copy.deepcopy(best["guide"]),
            "video_path": None,
            "fps": None,
        }
    return None


_TAIL_MEMORY_LABELS = rules.TAIL_MEMORY_LABELS


def _is_tail_memory_label(label):
    return rules.is_tail_memory_label(label)


def _clip_retiming(parsed, source_idx):
    """Return normalized `(speed, reverse, is_retimed)` for `source_idx`."""
    speed = float(rules.clip_speed(parsed, source_idx) or rules.DEFAULT_CLIP_SPEED)
    reverse = bool(rules.clip_reverse(parsed, source_idx))
    is_retimed = abs(speed - float(rules.DEFAULT_CLIP_SPEED)) > 1e-6 or reverse
    return speed, reverse, is_retimed


def _pin_retiming_matches(parsed, source_idx, pin):
    """True when `pin`'s speed/reverse metadata (defaulting legacy pins to 1.0/False) matches the current clip."""
    if not isinstance(pin, dict):
        return False
    cur_speed, cur_reverse, _ = _clip_retiming(parsed, source_idx)
    if "speed" not in pin:
        pin_speed = float(rules.DEFAULT_CLIP_SPEED)
    else:
        raw_speed = pin["speed"]
        if isinstance(raw_speed, bool) or not isinstance(raw_speed, (int, float)):
            return False
        pin_speed = float(raw_speed)
        if not math.isfinite(pin_speed) or pin_speed <= 0.0:
            return False
    if "reverse" not in pin:
        pin_reverse = False
    else:
        raw_reverse = pin["reverse"]
        if not isinstance(raw_reverse, bool):
            return False
        pin_reverse = raw_reverse
    return abs(pin_speed - cur_speed) <= 1e-6 and pin_reverse == cur_reverse


def _resolve_actual_frame(parsed, source_idx, entry, frame, closing, label):
    """Return `(played, actual_frame, effective_closing)` mapped into trimmed source coordinates, or `None` if suppressed."""
    played = (
        store.played_frames(entry)
        if (isinstance(entry, dict) and ("frames" in entry or "played" in entry))
        else _box_played(parsed, source_idx)
    )
    played = max(1, int(played))
    trim_in, trim_end = _trim_window(parsed, source_idx, played)
    trimmed_len = max(1, trim_end - trim_in)
    speed, reverse, is_retimed = _clip_retiming(parsed, source_idx)
    visible_len = max(1, rules.retimed_frames(trimmed_len, speed))
    last_visible = max(trim_in, trim_end - 1)
    if closing:
        actual_frame = rules.map_retimed_playback_frame(
            0, trim_in, trim_end, speed, reverse, delivered=1, closing=True
        )
    elif label == MID_ACTION_LABEL:
        if visible_len < MID_ACTION_MIN_FRAMES:
            return None
        mid_vis = max(1, int(visible_len * MID_ACTION_RATIO))
        if mid_vis >= visible_len - 1:
            return None
        actual_frame = rules.map_retimed_playback_frame(
            mid_vis, trim_in, trim_end, speed, reverse, delivered=1, closing=False
        )
        closing_frame = rules.map_retimed_playback_frame(
            0, trim_in, trim_end, speed, reverse, delivered=1, closing=True
        )
        if actual_frame == closing_frame:
            return None
    elif is_retimed:
        actual_frame = rules.map_retimed_playback_frame(
            frame, trim_in, trim_end, speed, reverse, delivered=1, closing=False
        )
    else:
        actual_frame = min(max(trim_in, int(frame)), last_visible)
    effective_closing = (actual_frame == played - 1) and (bool(closing) or (not reverse and played > 1))
    return played, actual_frame, effective_closing


def stack_playback_frame(parsed, source_idx, actual_frame):
    """Map a clip-local source frame into composited `stack@<clip_id>.mp4` playback coordinates."""
    from . import stacks
    trim_in, trim_end, _ = stacks._box_trim(parsed, source_idx)
    speed = float(rules.clip_speed(parsed, source_idx) or rules.DEFAULT_CLIP_SPEED)
    reverse = bool(rules.clip_reverse(parsed, source_idx))
    span = max(1, trim_end - trim_in)
    visible = max(1, rules.retimed_frames(span, speed))
    if abs(speed - 1.0) > 1e-6 or reverse:
        clamped = max(trim_in, min(trim_end - 1, int(actual_frame)))
        offset = (trim_end - 1 - clamped) if reverse else (clamped - trim_in)
        scaled = offset if abs(speed - 1.0) <= 1e-6 else math.floor(offset / speed + 0.5)
        return max(0, min(visible - 1, scaled))
    return max(0, int(actual_frame) - trim_in)


def _resolve_frame_patches(folder, parsed, manifest, source_idx, base_entry, actual_frame):
    """Return `(covering_patches, patch_records, single_eligible)` for visual patches covering `actual_frame`."""
    from . import stacks
    if not folder or not stacks._box_patches(parsed, source_idx):
        return [], [], None
    if manifest is None:
        manifest = store.load_manifest(folder)
    active_patches = stacks._active_patches(folder, parsed, manifest, source_idx, base_entry)
    covering = [
        (p, p_dir, p_entry)
        for (p, p_dir, p_entry) in active_patches
        if p.get("kind") in stacks.VISUAL_PATCH_KINDS
        and p["in_frame"] <= actual_frame < p["out_frame"]
    ]
    if not covering:
        return [], [], None
    patch_records = [
        stacks.visual_patch_stamp_record(p, p_dir, p_entry)
        for (p, p_dir, p_entry) in covering
    ]
    single_eligible = None
    if len(covering) == 1:
        p, p_dir, p_entry = covering[0]
        if (
            p_entry is not None
            and stacks.patch_raw_latent_eligible(
                p, actual_frame, actual_frame + 1, allowed_kinds=stacks.VISUAL_PATCH_KINDS
            )
        ):
            p_origin = stacks._patch_origin_frame(
                p_entry, base_context_frames=int(base_entry.get("context_frames") or 0)
            )
            p_played = store.played_frames(p_entry)
            if 0 <= actual_frame - p_origin < p_played:
                single_eligible = (p, p_dir, p_entry)
    return covering, patch_records, single_eligible


def _resolve_video_entry(
    parsed,
    source_idx,
    frame,
    closing,
    by_box,
    by_layer,
    folder,
    seq_name,
    label,
    scope,
    *,
    manifest=None,
    saved_takes_cache=None,
):
    """Resolve one video-memory moment to a ready source dict or a missing record."""
    from . import stacks
    src_box = parsed.boxes[source_idx]
    missing_item = {
        "box": source_idx,
        "box_id": src_box.id,
        "clip": source_idx + 1,
        "label": label,
        "reason": "not_rendered",
    }
    entry_dir = folder
    pinned_source = _box_source_take(parsed, source_idx)
    if pinned_source is not None:
        resolved = _find_take_by_created(folder, manifest, pinned_source, saved_takes_cache)
        if resolved is not None:
            entry_dir, base_entry = resolved
        else:
            base_entry = None
    else:
        base_entry = by_box.get(src_box.id)

    frame_info = _resolve_actual_frame(parsed, source_idx, base_entry, frame, closing, label)
    if frame_info is None:
        return None, None
    played, actual_frame, effective_closing = frame_info

    video_id = layers.on_screen(parsed, source_idx, actual_frame)
    is_layer = video_id != src_box.id
    if is_layer:
        entry = by_layer.get(video_id)
        entry_dir = folder
        if entry is None:
            return None, missing_item
        layer_frame_info = _resolve_actual_frame(parsed, source_idx, entry, frame, closing, label)
        if layer_frame_info is None:
            return None, None
        played, actual_frame, effective_closing = layer_frame_info
    else:
        entry = base_entry
        if entry is None:
            return None, missing_item

    stem = entry.get("stem") or ""
    video_info = entry.get("video") if isinstance(entry.get("video"), dict) else None
    video_name = video_info.get("file") if video_info else None
    fps = float(video_info.get("fps") or rules.FPS) if video_info else float(rules.FPS)

    last_png = None
    video_path = None
    has_last_png = False
    has_video = False
    last_png_eligible = actual_frame == played - 1
    if entry_dir:
        if stem:
            candidate_png = os.path.join(entry_dir, stem + "_last.png")
            if os.path.isfile(candidate_png):
                last_png = candidate_png
                has_last_png = True
        if isinstance(video_name, str) and video_name and os.path.basename(video_name) == video_name:
            candidate_mp4 = os.path.join(entry_dir, video_name)
            if os.path.isfile(candidate_mp4):
                video_path = candidate_mp4
                has_video = True
        ready = (last_png_eligible and has_last_png) or has_video
        if not ready:
            return None, missing_item
    else:
        if not video_info and not stem:
            return None, missing_item

    covering_patches, patch_records, single_eligible = (
        _resolve_frame_patches(folder, parsed, manifest, source_idx, entry, actual_frame)
        if (not is_layer and folder)
        else ([], [], None)
    )

    patch_mode = None
    patch_id = None
    video_frame_override = None
    stack_args = None
    if covering_patches:
        if single_eligible is not None:
            p, p_dir, p_entry = single_eligible
            p_video = p_entry.get("video") if isinstance(p_entry.get("video"), dict) else None
            p_video_name = p_video.get("file") if p_video else None
            p_video_path = (
                os.path.join(p_dir, p_video_name)
                if (p_dir and isinstance(p_video_name, str) and p_video_name and os.path.basename(p_video_name) == p_video_name)
                else None
            )
            if p_video_path and os.path.isfile(p_video_path):
                p_origin = stacks._patch_origin_frame(
                    p_entry, base_context_frames=int(entry.get("context_frames") or 0)
                )
                patch_mode = "patch"
                patch_id = p.get("id")
                video_path = p_video_path
                has_video = True
                fps = float(p_video.get("fps") or rules.FPS) if p_video else float(rules.FPS)
                video_frame_override = max(0, actual_frame - p_origin)
        if patch_mode is None:
            if not has_video:
                return None, missing_item
            patch_mode = "stack"
            stack_frame = stack_playback_frame(parsed, source_idx, actual_frame)
            video_frame_override = stack_frame
            stack_args = (parsed, manifest, source_idx, stack_frame)

    use_last_png = last_png_eligible and has_last_png and patch_mode is None
    speed, reverse, _ = _clip_retiming(parsed, source_idx)
    latent_stamp = None
    pixel_stamp = None
    if entry_dir:
        if patch_mode is None and store.has_segment_latents(entry_dir, entry):
            latent_stamp = store.latent_stamp(entry_dir, entry)
        if has_video:
            pixel_stamp = _file_stamp(video_path)
        elif use_last_png:
            pixel_stamp = _file_stamp(last_png)

    pin = {
        "sequence": seq_name,
        "box": src_box.id,
        "take": _take_hash(entry),
        "created": entry.get("created"),
        "layout": (entry.get("timeline") or {}).get("layout"),
        "latent_stamp": latent_stamp,
        "moment": actual_frame,
        "closing": bool(effective_closing),
        "speed": speed,
        "reverse": reverse,
    }
    if pixel_stamp is not None:
        pin["pixel_stamp"] = pixel_stamp
    if is_layer:
        pin["video_id"] = video_id
    if patch_mode is not None:
        pin["patch_mode"] = patch_mode
        pin["patches"] = patch_records
        if patch_id is not None:
            pin["patch_id"] = patch_id

    source_out = {
        "kind": "video_frame",
        "box": source_idx,
        "box_id": src_box.id,
        "clip": source_idx + 1,
        "frame": actual_frame,
        "closing": bool(effective_closing),
        "label": label,
        "scope": scope,
        "pin": pin,
        "file": last_png if use_last_png else None,
        "video_path": video_path if has_video else None,
        "fps": fps,
        "stem": stem or None,
        "video_id": video_id,
    }
    if patch_mode is not None:
        source_out["patch_mode"] = patch_mode
        if patch_id is not None:
            source_out["patch_id"] = patch_id
        if video_frame_override is not None:
            source_out["video_frame"] = video_frame_override
        if stack_args is not None:
            source_out["_stack_args"] = stack_args
            source_out["_folder"] = folder
    return source_out, None


def _raw_memory_candidates(parsed, index, fresh, new_scene, prev_idx):
    """Return ordered list of `(source_idx, frame, closing, label, scope)` specs before disk lookup."""
    box = parsed.boxes[index]
    candidates = []

    def add(src_idx, frame, closing, label, scope="full", *, is_selected=False):
        if src_idx is None:
            return
        played = _box_played(parsed, src_idx)
        trim_in, trim_end = _trim_window(parsed, src_idx, played)
        trimmed_len = max(1, trim_end - trim_in)
        speed, _, is_retimed = _clip_retiming(parsed, src_idx)
        vis_len = max(1, rules.retimed_frames(trimmed_len, speed))
        is_closing = bool(closing)
        if is_retimed:
            vis_last = max(0, vis_len - 1)
            if not is_closing and not is_selected and int(frame) >= max(0, played - 5) and _is_tail_memory_label(label):
                is_closing = True
            cand_frame = vis_last if is_closing else min(max(0, int(frame)), vis_last)
            near_end_lo = max(0, vis_len - 5)
        else:
            last = max(trim_in, trim_end - 1)
            cand_frame = last if is_closing else min(max(trim_in, int(frame)), last)
            near_end_lo = max(trim_in, trim_end - 5)
        for existing in candidates:
            if existing[0] != src_idx:
                continue
            # Deduplicate identical frames, and avoid redundant near-end tail when closing frame is already included.
            if existing[1] == cand_frame and existing[2] == is_closing:
                return
            if existing[2] and not is_closing and cand_frame >= near_end_lo:
                return
        candidates.append((src_idx, cand_frame, is_closing, label, scope))

    def add_predecessor_pair(src_idx, closing_label, scope="full"):
        if src_idx is None:
            return
        played = _box_played(parsed, src_idx)
        trim_in, trim_end = _trim_window(parsed, src_idx, played)
        trimmed_len = max(1, trim_end - trim_in)
        speed, _, is_retimed = _clip_retiming(parsed, src_idx)
        visible_len = max(1, rules.retimed_frames(trimmed_len, speed))
        if is_retimed:
            vis_last = max(0, visible_len - 1)
            if visible_len >= MID_ACTION_MIN_FRAMES:
                mid_vis = max(1, int(visible_len * MID_ACTION_RATIO))
                if mid_vis < vis_last:
                    add(src_idx, mid_vis, False, MID_ACTION_LABEL, scope)
            add(src_idx, vis_last, True, closing_label, scope)
        else:
            last = max(trim_in, trim_end - 1)
            if visible_len >= MID_ACTION_MIN_FRAMES:
                mid = trim_in + max(1, int(visible_len * MID_ACTION_RATIO))
                if mid < last:
                    add(src_idx, mid, False, MID_ACTION_LABEL, scope)
            add(src_idx, last, True, closing_label, scope)

    def add_selected_item(item, scope):
        src_idx = next((i for i, b in enumerate(parsed.boxes) if b.id == item.get("box")), None)
        if src_idx is None:
            return
        played = _box_played(parsed, src_idx)
        trim_in, trim_end = _trim_window(parsed, src_idx, played)
        trimmed_len = max(1, trim_end - trim_in)
        speed, _, is_retimed = _clip_retiming(parsed, src_idx)
        if is_retimed:
            vis_len = max(1, rules.retimed_frames(trimmed_len, speed))
            vis_last = max(0, vis_len - 1)
            vis_frame = min(max(0, int(item["frame"])), vis_last)
            add(src_idx, vis_frame, vis_frame >= vis_last, item.get("label") or "visual continuity", scope, is_selected=True)
        else:
            last = max(trim_in, trim_end - 1)
            frame = min(max(trim_in, int(item["frame"])), last)
            add(src_idx, frame, frame >= last, item.get("label") or "visual continuity", scope, is_selected=True)

    if not fresh:
        # Continuing clip: ALWAYS carries adjacent predecessor frames even when memory == "off".
        if prev_idx is not None:
            add_predecessor_pair(prev_idx, "continuing from previous clip end", "full")
        if box.memory == "scene":
            for src_idx, frame, label in rules.scene_sources(parsed, index):
                add(src_idx, frame, False, label, "full")
        elif box.memory == "scene_tail":
            for src_idx, frame, label in rules.scene_tail_sources(parsed, index):
                add(src_idx, frame, False, label, "full")
        elif box.memory == "selected":
            for item in box.memories:
                add_selected_item(item, "full")
        elif box.memory == "cast":
            for src_idx, frame, label in cast_memory.windows(parsed, index):
                add(src_idx, frame, False, label, "full")
        elif box.memory == "framepack":
            for src_idx, frame, label in rules.memory_sources(parsed, index):
                add(src_idx, frame, False, label, "full")
        return candidates

    # Cut / fresh clip
    if box.memory == "off":
        return []

    if box.memory == "scene":
        if new_scene or prev_idx is None:
            return []
        start = _scene_start_index(parsed, index)
        if start == index:
            return []
        add_predecessor_pair(prev_idx, "moment before this cut", "full")
        if start != prev_idx:
            add(start, 0, False, "scene establishing view", "full")
        return candidates

    if box.memory == "scene_tail":
        if new_scene or prev_idx is None:
            return []
        start = _scene_start_index(parsed, index)
        if start == index:
            return []
        add_predecessor_pair(prev_idx, "moment before this cut", "full")
        return candidates

    if box.memory == "selected":
        scope = "subject_only" if new_scene else "full"
        if not new_scene and prev_idx is not None:
            prev_played = _box_played(parsed, prev_idx)
            prev_trim_in, prev_trim_end = _trim_window(parsed, prev_idx, prev_played)
            prev_speed, _, prev_is_retimed = _clip_retiming(parsed, prev_idx)
            if prev_is_retimed:
                prev_vis_len = max(1, rules.retimed_frames(max(1, prev_trim_end - prev_trim_in), prev_speed))
                prev_last = max(0, prev_vis_len - 1)
                prev_near_lo = max(0, prev_vis_len - 5)
                has_near_end = any(
                    item.get("box") == parsed.boxes[prev_idx].id
                    and min(max(0, int(item.get("frame", -1))), prev_last) >= prev_near_lo
                    for item in box.memories
                )
            else:
                prev_last = max(prev_trim_in, prev_trim_end - 1)
                has_near_end = any(
                    item.get("box") == parsed.boxes[prev_idx].id
                    and min(max(prev_trim_in, int(item.get("frame", -1))), prev_last) >= max(prev_trim_in, prev_trim_end - 5)
                    for item in box.memories
                )
            if not box.memories:
                add_predecessor_pair(prev_idx, "moment before this cut", "full")
            elif not has_near_end:
                add(prev_idx, prev_last, True, "moment before this cut", "full")
        for item in box.memories:
            add_selected_item(item, scope)
        return candidates

    if box.memory == "cast":
        if new_scene:
            for src_idx, frame, label in cast_memory.windows(parsed, index):
                add(src_idx, frame, False, label, "subject_only")
            return candidates
        same_place = cast_memory.allows_predecessor_continuity(parsed, index)
        if prev_idx is not None and same_place:
            add_predecessor_pair(prev_idx, "moment before this cut", "full")
        for src_idx, frame, label in cast_memory.windows(parsed, index):
            if same_place and label == "the moment before this cut" and src_idx == prev_idx:
                continue
            scope = "full" if (same_place or cast_memory.matches_place(parsed, index, src_idx, frame)) else "subject_only"
            add(src_idx, frame, False, label, scope)
        return candidates

    if box.memory == "framepack":
        default_scope = "subject_only" if new_scene else "full"
        if not new_scene and prev_idx is not None:
            add_predecessor_pair(prev_idx, "moment before this cut", "full")
        for src_idx, frame, label in rules.memory_sources(parsed, index):
            if not new_scene and src_idx == prev_idx and label in ("the moment before this cut", "recent pre-seam scene state"):
                continue
            item_scope = "full" if (not new_scene or "environment" in label or "establishing" in label) else default_scope
            add(src_idx, frame, False, label, item_scope)
        return candidates

    return []


def _resolve_explicit_pin(
    parsed,
    pin,
    by_box,
    by_layer,
    folder,
    seq_name,
    new_scene,
    *,
    manifest=None,
    saved_takes=None,
    saved_takes_cache=None,
):
    if not isinstance(pin, dict):
        return None
    box_id = pin.get("box")
    src_idx = next((i for i, b in enumerate(parsed.boxes) if b.id == box_id), None)
    if src_idx is None:
        return None
    if not _pin_retiming_matches(parsed, src_idx, pin):
        return None
    moment = pin.get("moment")
    if type(moment) is not int or moment < 0:
        return None
    closing = bool(pin.get("closing"))
    video_id = pin.get("video_id")
    pinned_source = _box_source_take(parsed, src_idx)
    allow_pinned_take = bool(pinned_source) and pin.get("created") == pinned_source
    entry = None
    entry_dir = folder
    candidates = []
    if video_id and video_id in by_layer:
        candidates.append((folder, by_layer[video_id]))
    if box_id in by_box:
        candidates.append((folder, by_box[box_id]))
    if isinstance(manifest, dict):
        for section in ("segments", "patches", "layers"):
            for item in manifest.get(section) or ():
                if isinstance(item, dict):
                    candidates.append((folder, item))
    if folder:
        # Match against current manifest or archived takes
        if saved_takes_cache is not None:
            resolved_saved = _get_saved_takes(folder, saved_takes_cache)
        elif saved_takes is not None:
            resolved_saved = saved_takes
        else:
            resolved_saved = _get_saved_takes(folder, None)
        for saved in resolved_saved:
            if saved.get("entry"):
                candidates.append((os.path.join(folder, saved["folder"]), saved["entry"]))
    if folder or isinstance(manifest, dict):
        for directory, item in candidates:
            item_box = (item.get("timeline") or {}).get("box") or item.get("box")
            if (
                (allow_pinned_take or item_box == box_id)
                and item.get("created") == pin.get("created")
                and (item.get("timeline") or {}).get("layout") == pin.get("layout")
                and _take_hash(item) == pin.get("take")
            ):
                entry = item
                entry_dir = directory
                break
    else:
        entry = by_layer.get(video_id) if video_id else by_box.get(box_id)
    if entry is None:
        return None
    played = store.played_frames(entry) if ("frames" in entry or "played" in entry) else _box_played(parsed, src_idx)
    played = max(1, int(played))
    if moment >= played:
        return None
    actual_frame = moment
    speed, reverse, _ = _clip_retiming(parsed, src_idx)
    last_png_eligible = actual_frame == played - 1
    effective_closing = last_png_eligible and (closing or (not reverse and played > 1))
    stem = entry.get("stem") or ""
    video_info = entry.get("video") if isinstance(entry.get("video"), dict) else None
    video_name = video_info.get("file") if video_info else None
    fps = float(video_info.get("fps") or rules.FPS) if video_info else float(rules.FPS)
    last_png = os.path.join(entry_dir, stem + "_last.png") if (entry_dir and stem) else None
    has_last_png = bool(last_png and os.path.isfile(last_png))
    video_path = (
        os.path.join(entry_dir, video_name)
        if (entry_dir and isinstance(video_name, str) and video_name and os.path.basename(video_name) == video_name)
        else None
    )
    has_video = bool(video_path and os.path.isfile(video_path))
    if entry_dir and not ((last_png_eligible and has_last_png) or has_video):
        return None
    normalized_pin = copy.deepcopy(pin)
    normalized_pin.setdefault("sequence", seq_name)
    normalized_pin["moment"] = actual_frame
    normalized_pin["closing"] = bool(effective_closing)
    normalized_pin["speed"] = speed
    normalized_pin["reverse"] = reverse
    if video_id:
        normalized_pin["video_id"] = video_id
    patch_mode = pin.get("patch_mode")
    patch_id = pin.get("patch_id")
    video_frame_override = None
    stack_args = None
    if not video_id and folder:
        from . import stacks
        if stacks._box_patches(parsed, src_idx) or patch_mode or pin.get("patches"):
            covering, patch_records, single_eligible = _resolve_frame_patches(
                folder, parsed, manifest, src_idx, entry, actual_frame
            )
            if patch_records != (pin.get("patches") or []):
                return None
            if patch_records:
                if patch_mode == "patch":
                    if single_eligible is None:
                        return None
                    p, p_dir, p_entry = single_eligible
                    if patch_id is not None and p.get("id") != patch_id:
                        return None
                    p_video = p_entry.get("video") if isinstance(p_entry.get("video"), dict) else None
                    p_video_name = p_video.get("file") if p_video else None
                    p_video_path = (
                        os.path.join(p_dir, p_video_name)
                        if (p_dir and isinstance(p_video_name, str) and p_video_name and os.path.basename(p_video_name) == p_video_name)
                        else None
                    )
                    if not (p_video_path and os.path.isfile(p_video_path)):
                        return None
                    p_origin = stacks._patch_origin_frame(
                        p_entry, base_context_frames=int(entry.get("context_frames") or 0)
                    )
                    if not (0 <= actual_frame - p_origin < store.played_frames(p_entry)):
                        return None
                    video_path = p_video_path
                    has_video = True
                    fps = float(p_video.get("fps") or rules.FPS) if p_video else float(rules.FPS)
                    video_frame_override = actual_frame - p_origin
                elif patch_mode == "stack":
                    if not has_video:
                        return None
                    stack_frame = stack_playback_frame(parsed, src_idx, actual_frame)
                    video_frame_override = stack_frame
                    stack_args = (parsed, manifest, src_idx, stack_frame)
                else:
                    return None
            elif patch_mode is not None:
                return None
    source_out = {
        "kind": "video_frame",
        "box": src_idx,
        "box_id": box_id,
        "clip": src_idx + 1,
        "frame": actual_frame,
        "closing": bool(effective_closing),
        "label": "selected continuity frame",
        "scope": "subject_only" if new_scene else "full",
        "pin": normalized_pin,
        "file": last_png if (last_png_eligible and has_last_png and not patch_mode) else None,
        "video_path": video_path if has_video else None,
        "fps": fps,
        "stem": stem or None,
        "video_id": video_id or box_id,
    }
    if patch_mode:
        source_out["patch_mode"] = patch_mode
        if patch_id is not None:
            source_out["patch_id"] = patch_id
        if video_frame_override is not None:
            source_out["video_frame"] = video_frame_override
        if stack_args is not None:
            source_out["_stack_args"] = stack_args
            source_out["_folder"] = folder
    return source_out


def _mode_label(mode, reason):
    labels = {
        "continue": "Continue",
        "scene": "Scene",
        "scene_tail": "Scene tail",
        "selected": "Selected",
        "cast": "Cast",
        "framepack": "FramePack",
        "off": "Off",
    }
    if reason == "continue" and mode == "continue":
        return "Continue"
    return labels.get(mode, mode.replace("_", " ").title())


def _source_brief(src):
    if src["kind"] == "guide":
        return f"Clip {src['clip']} guide"
    if src.get("closing"):
        return f"Clip {src['clip']} last frame"
    if src.get("label") == MID_ACTION_LABEL:
        return f"Clip {src['clip']} mid-action"
    return f"Clip {src['clip']} frame {src['frame']}"


def _build_summary(active, mode, reason, sources, missing):
    if reason == "disabled_on_still":
        return "Off for this shot"
    if reason == "off":
        return "Off (Visual memory is off)"
    if reason == "new_scene" and not active:
        return "Off (New scene)"
    if reason == "no_previous" and not active:
        return "Off (First clip)"
    prefix = _mode_label(mode, reason)
    if sources:
        briefs = [_source_brief(src) for src in sources[:2]]
        return f"{prefix} · {', '.join(briefs)}"
    if missing:
        first = missing[0]
        return f"{prefix} · Clip {first['clip']} not rendered yet"
    return f"{prefix} · No prior frames"


def resolve(
    parsed,
    index,
    target,
    *,
    manifest=None,
    folder=None,
    continuity="auto",
    box_previews=None,
    explicit_source=None,
    context_frames=39,
    saved_takes=None,
):
    """Resolve video continuity & visual memory settings into still continuity sources."""
    box = parsed.boxes[index]
    norm_target = _normalize_target(target)
    previews = box.previews if box_previews is None else box_previews
    saved_preview = _matching_preview(previews, norm_target)
    new_scene = bool(box.new_scene)
    duration_seconds = round(_box_played(parsed, index) / FPS, 1)

    if continuity == "off" or (saved_preview and saved_preview.get("still_continuity") == "off"):
        return {
            "active": False,
            "mode": "off",
            "reason": "disabled_on_still",
            "target_kind": norm_target["kind"],
            "duration_seconds": duration_seconds,
            "new_scene": new_scene,
            "inherited": False,
            "summary": "Off for this shot",
            "sources": [],
            "missing": [],
        }

    fresh = rules.is_fresh(parsed, index)
    prev_idx = rules.previous_index(parsed, index, adjacent=not fresh)
    by_box, by_layer, seq_name, loaded_manifest = _manifest_entries(parsed, manifest, folder)
    saved_takes_cache = {"takes": saved_takes}

    explicit = _resolve_explicit_pin(
        parsed,
        explicit_source,
        by_box,
        by_layer,
        folder,
        seq_name,
        new_scene,
        manifest=loaded_manifest,
        saved_takes_cache=saved_takes_cache,
    )

    if fresh and box.memory == "off" and explicit is None:
        return {
            "active": False,
            "mode": "off",
            "reason": "off",
            "target_kind": norm_target["kind"],
            "duration_seconds": duration_seconds,
            "new_scene": new_scene,
            "inherited": True,
            "summary": "Off (Visual memory is off)",
            "sources": [],
            "missing": [],
        }

    reason = "continue" if not fresh else "cut"
    mode = ("continue" if box.memory == "off" else box.memory) if not fresh else box.memory
    if fresh and box.memory == "off" and explicit is not None:
        mode = "selected"
        reason = "explicit"

    raw_specs = _raw_memory_candidates(parsed, index, fresh, new_scene, prev_idx)
    sources = []
    missing = []

    if explicit is not None:
        sources.append(explicit)

    in_box_guide = _within_box_guide(parsed, index, norm_target, context_frames, folder)
    if in_box_guide is not None:
        sources.append(in_box_guide)

    for src_idx, frame, closing, label, scope in raw_specs:
        ready, missed = _resolve_video_entry(
            parsed,
            src_idx,
            frame,
            closing,
            by_box,
            by_layer,
            folder,
            seq_name,
            label,
            scope,
            manifest=loaded_manifest,
            saved_takes_cache=saved_takes_cache,
        )
        if ready is not None:
            if not any(
                item["kind"] == "video_frame"
                and item["box"] == ready["box"]
                and item["frame"] == ready["frame"]
                and item.get("video_id") == ready.get("video_id")
                for item in sources
            ):
                sources.append(ready)
        elif missed is not None:
            if not any(m["box"] == missed["box"] for m in missing):
                missing.append(missed)

    # If a clip resolved at least one video frame (e.g. closing _last.png without an .mp4 file), do not also mark it missing.
    ready_video_boxes = {item["box_id"] for item in sources if item.get("kind") == "video_frame"}
    if ready_video_boxes and missing:
        missing = [item for item in missing if item.get("box_id") not in ready_video_boxes]

    # Graceful fallback to earlier accepted same-scene guide when video sources aren't rendered yet.
    if not sources and not new_scene:
        fallback = _same_scene_fallback_guide(parsed, index, context_frames, folder)
        if fallback is not None:
            sources.append(fallback)

    if not sources and not missing:
        if fresh and new_scene:
            reason = "new_scene"
        elif prev_idx is None:
            reason = "no_previous"
        return {
            "active": False,
            "mode": mode,
            "reason": reason,
            "target_kind": norm_target["kind"],
            "duration_seconds": duration_seconds,
            "new_scene": new_scene,
            "inherited": explicit is None,
            "summary": _build_summary(False, mode, reason, [], []),
            "sources": [],
            "missing": [],
        }

    return {
        "active": True,
        "mode": mode,
        "reason": reason,
        "target_kind": norm_target["kind"],
        "duration_seconds": duration_seconds,
        "new_scene": new_scene,
        "inherited": explicit is None,
        "summary": _build_summary(True, mode, reason, sources, missing),
        "sources": sources,
        "missing": missing,
    }


def extract_frame_image(source, folder=None):
    """Return a PIL RGB Image for a resolved continuity source, or None if unreadable."""
    if not isinstance(source, dict):
        return None
    kind = source.get("kind")
    try:
        if kind == "guide":
            file_ref = source.get("file")
            path = None
            if isinstance(file_ref, dict):
                from . import stills
                path = stills.file_path(file_ref)
            elif isinstance(file_ref, str) and os.path.isfile(file_ref):
                path = file_ref
            if not path or not os.path.isfile(path):
                return None
            with Image.open(path) as img:
                return ImageOps.exif_transpose(img).convert("RGB").copy()

        if kind == "video_frame":
            patch_mode = source.get("patch_mode")
            if patch_mode == "stack":
                stack_args = source.get("_stack_args")
                use_folder = folder or source.get("_folder")
                if stack_args is not None and use_folder:
                    from . import stacks
                    parsed_tl, manifest_data, box_idx, stack_frame = stack_args
                    if manifest_data is None:
                        manifest_data = store.load_manifest(use_folder)
                    stack_entry = stacks.ensure_clip_stack(use_folder, parsed_tl, manifest_data, box_idx)
                    s_video = stack_entry.get("video") if isinstance(stack_entry, dict) and isinstance(stack_entry.get("video"), dict) else None
                    s_name = s_video.get("file") if s_video else None
                    if not isinstance(s_name, str) or not s_name or os.path.basename(s_name) != s_name:
                        return None
                    video_path = os.path.join(use_folder, s_name)
                    fps = float(s_video.get("fps") or rules.FPS)
                    frame_24 = stacks.head_handle_frames(stack_entry) + max(0, int(stack_frame))
                else:
                    video_path = source.get("video_path")
                    fps = float(source.get("fps") or rules.FPS)
                    frame_24 = int(
                        source["video_frame"]
                        if source.get("video_frame") is not None
                        else (source.get("frame") or 0)
                    )
                if not isinstance(video_path, str) or not os.path.isfile(video_path):
                    return None
                video_idx = media.window_at_fps(frame_24, 1, fps)[0]
                decoded = media.read_frames(video_path, [video_idx])
                if video_idx not in decoded:
                    return None
                return Image.fromarray(decoded[video_idx], mode="RGB")
            if patch_mode == "patch":
                video_path = source.get("video_path")
                if not isinstance(video_path, str) or not os.path.isfile(video_path):
                    return None
                fps = float(source.get("fps") or rules.FPS)
                frame_24 = int(
                    source["video_frame"]
                    if source.get("video_frame") is not None
                    else (source.get("frame") or 0)
                )
                video_idx = media.window_at_fps(frame_24, 1, fps)[0]
                decoded = media.read_frames(video_path, [video_idx])
                if video_idx not in decoded:
                    return None
                return Image.fromarray(decoded[video_idx], mode="RGB")
            png_path = source.get("file")
            if (
                not png_path
                and source.get("closing")
                and not (source.get("pin") or {}).get("reverse")
                and folder
                and source.get("stem")
                and not source.get("video_path")
            ):
                png_path = os.path.join(folder, source["stem"] + "_last.png")
            if isinstance(png_path, str) and os.path.isfile(png_path):
                with Image.open(png_path) as img:
                    return img.convert("RGB").copy()
            video_path = source.get("video_path")
            if not isinstance(video_path, str) or not os.path.isfile(video_path):
                return None
            fps = float(source.get("fps") or rules.FPS)
            frame_24 = int(source.get("frame") or 0)
            video_idx = media.window_at_fps(frame_24, 1, fps)[0]
            decoded = media.read_frames(video_path, [video_idx])
            if video_idx not in decoded:
                return None
            return Image.fromarray(decoded[video_idx], mode="RGB")
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None


def extract_frame_png(source, folder=None):
    """Encode a resolved continuity source frame as PNG bytes, or None."""
    image = extract_frame_image(source, folder)
    if image is None:
        return None
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def _join_tokens(tokens):
    if len(tokens) == 1:
        return tokens[0]
    if len(tokens) == 2:
        return f"{tokens[0]} and {tokens[1]}"
    return ", ".join(tokens[:-1]) + f" and {tokens[-1]}"


def strip_video_only_sections(prompt):
    """Strip video-only wrapper header and audio/music footers from a clip prompt for still generation."""
    if not isinstance(prompt, str):
        return ""
    cleaned = _VIDEO_FOOTER_RE.split(prompt, maxsplit=1)[0]
    cleaned = _VIDEO_HEADER_RE.sub("", cleaned, count=1)
    return cleaned.strip()


def extract_preamble(prompt):
    """Return the opening global style preamble before `[Shot 1]`, or '' if none exists."""
    cleaned = strip_video_only_sections(prompt)
    match = _SHOT_1_RE.search(cleaned)
    if not match or match.start() <= 0:
        return ""
    return cleaned[: match.start()].strip()


def strip_preamble_conflicts(prompt, conflicting_phrases):
    """Deterministically remove conflicting phrases ONLY from the opening preamble before `[Shot 1]`.

    Never mutates text inside or after `[Shot 1]`. Returns `(cleaned_prompt, stripped_list)`.
    """
    if not isinstance(prompt, str) or not conflicting_phrases:
        return prompt, []
    match = _SHOT_1_RE.search(prompt)
    if not match or match.start() <= 0:
        return prompt, []
    preamble = prompt[: match.start()]
    body = prompt[match.start() :]
    stripped = []
    for raw in conflicting_phrases:
        if not isinstance(raw, str):
            continue
        phrase = raw.strip()
        if len(phrase) < 8:
            continue
        pattern = re.compile(re.escape(phrase), re.IGNORECASE)
        if pattern.search(preamble):
            preamble = pattern.sub("", preamble)
            stripped.append(phrase)
    if not stripped:
        return prompt, []
    # Clean dangling punctuation/whitespace left by removed preamble clauses
    preamble = re.sub(r"[ \t]*[,;][ \t]*([.;,])", r"\1", preamble)
    preamble = re.sub(r"[,;][ \t]*$", ".", preamble.strip())
    preamble = re.sub(r"[ \t]{2,}", " ", preamble)
    preamble = re.sub(r"\.\.+", ".", preamble).strip()
    if preamble:
        return preamble + "\n" + body, stripped
    return body, stripped


_OPENING_ONLY_CUES = frozenset({"initial_state", "trigger"})
_AUDIO_ONLY_CUES = frozenset({"dialogue", "scene_sound"})
_PRESERVED_VISUAL_CUES = frozenset({
    "style", "lighting", "light_direction", "colour_contrast", "reflections",
    "atmosphere", "materials", "depth_of_field", "continuity", "recovery",
})
_DIALOGUE_TAG_RE = re.compile(r"<d>[\s\S]*?(?:</d>|$)", re.IGNORECASE)
_SHOT_CLOCK_PREFIX_RE = re.compile(r"^\s*At\s+\d+:[0-5]\d\.\d{3},\s*", re.IGNORECASE)
_INLINE_OPENING_CUE_RE = re.compile(r"(?:^|\s)(?:Initial state|Trigger):\s*[^\n]+", re.IGNORECASE)
_STRUCTURED_STYLE_HEADER_RE = re.compile(r"^\s*(?:subject_definitions|summary|retention_analysis|detailed_description|integrated_multimodal_description)\s*:\s*$", re.IGNORECASE)


def extract_closing_end_state(prompt, *, shot_number=None, prompt_spec=None):
    """Extract the closing (or requested) shot's end state from `prompt_spec.action_chain.final_state` or legacy `End state:` cue."""
    if isinstance(prompt_spec, dict) and isinstance(prompt_spec.get("shots"), list) and prompt_spec["shots"]:
        from . import prompt_spec as ps_mod
        norm = ps_mod.normalize_prompt_spec(prompt_spec)
        shots = norm["shots"]
        chosen = next((s for s in shots if s["number"] == shot_number), shots[-1]) if shot_number is not None else shots[-1]
        final_state = str((chosen.get("action_chain") or {}).get("final_state") or "").strip()
        if final_state:
            return final_state
    if not isinstance(prompt, str) or not prompt.strip():
        return ""
    parsed_fields = prompt_fields.read(prompt)
    shot_end_states = {}
    for section in parsed_fields.get("sections", ()):
        if section.get("key") not in prompt_fields.SHOTS:
            continue
        for entry in section.get("entries", ()):
            if entry.get("kind") == "cue" and (entry.get("value") or {}).get("key") == "end_state":
                text = str(entry["value"].get("text") or "").strip()
                if text:
                    shot_end_states[entry.get("shot")] = text
    if not shot_end_states:
        matches = re.findall(r"(?im)^[ \t]*End state:\s*(.+)$", prompt)
        return matches[-1].strip() if matches else ""
    if shot_number is not None and shot_number in shot_end_states:
        return shot_end_states[shot_number]
    ordered = sorted(
        ((k if isinstance(k, int) else 0, v) for k, v in shot_end_states.items()),
        key=lambda pair: pair[0],
    )
    return ordered[-1][1]


def project_last_frame_prompt(
    prompt,
    *,
    duration_s=None,
    ending_summary="",
    frame=None,
    played=None,
    carried=0,
    prompt_spec=None,
):
    """Project a clip's video prompt into a focused final-frame still prompt representing the scene after N seconds.

    Preserves `@imageN` / `@stillN` mentions and subject definitions needed by the closing shot so reference
    discovery and native `<Picture N>` rewriting stay intact, while foregrounding the completed end state Y
    and suppressing opening-only `Initial state:` / earlier shots / audio sections.
    """
    if isinstance(prompt_spec, dict) and isinstance(prompt_spec.get("shots"), list) and prompt_spec["shots"]:
        from . import prompt_spec as ps_mod
        norm = ps_mod.normalize_prompt_spec(prompt_spec)
        shots_spec = norm["shots"]
        chosen_num = shots_spec[-1]["number"]
        if len(shots_spec) > 1 and frame is not None and played is not None:
            last_frame = max(0, int(played) - (0 if carried else 1))
            carry_ms = round(int(carried or 0) * 1000 / rules.FPS) if carried else 0
            compiled_for_timing = ps_mod.compile_prompt_spec(norm, carry_ms=carry_ms)
            shot_frames = rules._shot_frames(compiled_for_timing, int(carried or 0), last_frame)
            timed = [s for s in shots_spec if s["number"] in shot_frames and shot_frames[s["number"]] <= int(frame)]
            if timed:
                chosen_num = timed[-1]["number"]
        selected_spec = next((s for s in shots_spec if s["number"] == chosen_num), shots_spec[-1])
        end_state = str((selected_spec.get("action_chain") or {}).get("final_state") or "").strip()
        clean_ending = str(ending_summary or "").strip()
        has_explicit_end = bool(end_state or clean_ending)

        # Keep closing visual context only — explicitly omitting initial_state, trigger, earlier shots, and audio.
        ctx_parts = []
        comp = selected_spec.get("composition") or {}
        if comp.get("shot_size"):
            ctx_parts.append(ps_mod.sentence(comp["shot_size"]))
        if comp.get("framing"):
            ctx_parts.append(ps_mod.sentence(comp["framing"]))
        cam = selected_spec.get("camera_chain") or {}
        if cam.get("depth_of_field"):
            ctx_parts.append(ps_mod.sentence(cam["depth_of_field"]))
        env = selected_spec.get("environment_feedback") or {}
        if env.get("physical_response"):
            ctx_parts.append(ps_mod.sentence(env["physical_response"]))
        light = selected_spec.get("lighting") or {}
        for k in ("lighting", "light_direction", "colour_contrast", "reflections", "atmosphere", "materials"):
            if light.get(k):
                ctx_parts.append(ps_mod.sentence(light[k]))
        cont = selected_spec.get("continuity") or {}
        if cont.get("continuity"):
            ctx_parts.append(ps_mod.sentence(cont["continuity"]))
        if not has_explicit_end:
            act = selected_spec.get("action_chain") or {}
            if act.get("primary_action"):
                ctx_parts.append(ps_mod.sentence(act["primary_action"]))
            if act.get("contact_or_reaction"):
                ctx_parts.append(ps_mod.sentence(act["contact_or_reaction"]))
        shot_context = " ".join(ctx_parts).strip()

        closing_blob = "\n".join(filter(None, [end_state, clean_ending, shot_context]))
        labels = set(re.findall(r"<Subject [1-9]\d*>", closing_blob))
        def_lines = []
        for item in norm["subject_definitions"]:
            tgt = item.get("target") or ""
            desc = item.get("description") or ""
            if not (tgt and desc):
                continue
            if labels and tgt not in labels and len(shots_spec) > 1:
                continue
            src_parts = [
                f"; {s['role']} reference: @{s['slot']}" if s.get("role") else f"; reference: @{s['slot']}"
                for s in (item.get("sources") or ()) if s.get("slot")
            ]
            def_lines.append(f"{tgt} is {desc}{''.join(src_parts)}")

        clean_style = "\n".join(filter(None, [norm.get("style") or "", selected_spec.get("style") or ""])).strip()
        dur_label = f"{duration_s:g} seconds" if isinstance(duration_s, (int, float)) and duration_s > 0 else "the full clip duration"
        parts = []
        if has_explicit_end:
            end_pieces = []
            if end_state:
                end_pieces.append(end_state.rstrip(". ") + ".")
            if clean_ending and clean_ending.casefold().rstrip(". ") not in end_state.casefold():
                end_pieces.append(clean_ending.rstrip(". ") + ".")
            parts.append(
                f"Single still frame at the END of a {dur_label} shot (t = {dur_label}, after {dur_label} have elapsed). "
                f"Depict ONLY this completed final state: {' '.join(end_pieces)} "
                f"Do NOT depict the opening pose, starting positions, or initial framing."
            )
        else:
            parts.append(
                f"Single still frame at the END of a {dur_label} shot (t = {dur_label}, after all described action, "
                f"movement, and camera motion have completely finished). Depict ONLY the final reached end state of the "
                f"scene after {dur_label} have elapsed, NOT the opening pose, starting positions, or initial framing."
            )
        if def_lines:
            parts.append("\n".join(def_lines))
        if clean_style:
            parts.append(clean_style)
        if shot_context:
            if has_explicit_end:
                parts.append(
                    f"Clip context (the {dur_label} of action that just completed — render ONLY the final state above, "
                    f"not the starting state):\n{shot_context}"
                )
            else:
                parts.append(shot_context)
        return "\n\n".join(parts).strip()

    if not isinstance(prompt, str) or not prompt.strip():
        return ""
    from .still_prompt_preparation import _shots

    shots, style = _shots(prompt)
    chosen_num = shots[-1]["number"]
    if len(shots) > 1 and frame is not None and played is not None:
        last_frame = max(0, int(played) - (0 if carried else 1))
        shot_frames = rules._shot_frames(prompt, int(carried or 0), last_frame)
        timed = [s for s in shots if s["number"] in shot_frames and shot_frames[s["number"]] <= int(frame)]
        if timed:
            chosen_num = timed[-1]["number"]
    selected = next((s for s in shots if s["number"] == chosen_num), shots[-1])

    end_state = extract_closing_end_state(prompt, shot_number=chosen_num)
    clean_ending = str(ending_summary or "").strip()
    has_explicit_end = bool(end_state or clean_ending)

    # Pull structured visual entries for the closing shot when available so we drop audio/dialogue
    # and opening-only `Initial state:` / `Trigger:` cues (which anchor the model on X).
    closing_narrative = ""
    kept_cues = []
    parsed_fields = prompt_fields.read(prompt)
    shot_entries = [
        entry
        for section in parsed_fields.get("sections", ())
        if section.get("key") in prompt_fields.SHOTS
        for entry in section.get("entries", ())
        if entry.get("shot") == chosen_num
    ]
    if shot_entries:
        for entry in shot_entries:
            kind = entry.get("kind")
            val = entry.get("value") or {}
            if kind == "narrative":
                text = _DIALOGUE_TAG_RE.sub("", str(val.get("text") or "")).strip()
                if has_explicit_end and text:
                    text = _INLINE_OPENING_CUE_RE.sub("", text).strip()
                if text:
                    closing_narrative = (closing_narrative + " " + text).strip()
            elif kind == "cue":
                ckey = val.get("key")
                ctext = _DIALOGUE_TAG_RE.sub("", str(val.get("text") or "")).strip()
                if not ctext or ckey in _AUDIO_ONLY_CUES or ckey == "end_state":
                    continue
                if has_explicit_end and ckey in _OPENING_ONLY_CUES:
                    continue
                if ckey in _PRESERVED_VISUAL_CUES or not has_explicit_end:
                    spec = next((f for f in prompt_fields.SHOT_FIELDS if f["key"] == ckey), None)
                    prefix = spec["prefix"].replace(" N", f" {val['index']}" if val.get("index") else "") if spec else ckey
                    kept_cues.append(f"{prefix}: {ctext}")
            elif kind == "existing":
                text = _DIALOGUE_TAG_RE.sub("", str(val.get("text") or "")).strip()
                if has_explicit_end and text:
                    text = _INLINE_OPENING_CUE_RE.sub("", text).strip()
                if text:
                    kept_cues.append(text)
    if not closing_narrative and not kept_cues:
        raw_shot = _DIALOGUE_TAG_RE.sub("", selected.get("text") or "")
        raw_shot = _VIDEO_FOOTER_RE.split(raw_shot, maxsplit=1)[0]
        raw_shot = _SHOT_CLOCK_PREFIX_RE.sub("", raw_shot).strip()
        if has_explicit_end:
            raw_shot = _INLINE_OPENING_CUE_RE.sub("", raw_shot).strip()
        closing_narrative = raw_shot

    # Preserve subject definitions referenced in the closing shot, end state, or ending summary.
    closing_blob = "\n".join(filter(None, [end_state, clean_ending, closing_narrative, *kept_cues]))
    all_defs = story_bible.subject_lines(prompt)
    labels = set(re.findall(r"<Subject [1-9]\d*>", closing_blob))
    if not labels and len(shots) == 1:
        labels = set(all_defs.keys())
    def_lines = [f"{label} is {all_defs[label][2]}" for label in sorted(labels & all_defs.keys())]

    # Extract clean visual style (avoiding duplicating subject_definitions or raw section headers).
    style_pieces = [
        _DIALOGUE_TAG_RE.sub("", str((entry.get("value") or {}).get("text") or "")).strip()
        for section in parsed_fields.get("sections", ())
        if section.get("key") in prompt_fields.SHOTS
        for entry in section.get("entries", ())
        if entry.get("kind") == "style" and entry.get("shot") is None
    ]
    style_pieces = [piece for piece in style_pieces if piece]
    if style_pieces:
        clean_style = "\n".join(style_pieces)
    else:
        raw_style = _DIALOGUE_TAG_RE.sub("", strip_video_only_sections(style)).strip()
        # Strip any subject_definitions block or structured section headers if `_shots` returned pre-shot text.
        if re.search(r"^\s*subject_definitions\s*:", raw_style, re.IGNORECASE | re.MULTILINE):
            parts_style = re.split(
                r"^\s*(?:detailed_description|integrated_multimodal_description)\s*:\s*$",
                raw_style,
                maxsplit=1,
                flags=re.IGNORECASE | re.MULTILINE,
            )
            raw_style = parts_style[1].strip() if len(parts_style) > 1 else ""
        clean_style = "\n".join(
            line for line in raw_style.splitlines() if not _STRUCTURED_STYLE_HEADER_RE.match(line)
        ).strip()
    dur_label = f"{duration_s:g} seconds" if isinstance(duration_s, (int, float)) and duration_s > 0 else "the full clip duration"

    parts = []
    if has_explicit_end:
        end_pieces = []
        if end_state:
            end_pieces.append(end_state.rstrip(". ") + ".")
        if clean_ending and clean_ending.casefold().rstrip(". ") not in end_state.casefold():
            end_pieces.append(clean_ending.rstrip(". ") + ".")
        parts.append(
            f"Single still frame at the END of a {dur_label} shot (t = {dur_label}, after {dur_label} have elapsed). "
            f"Depict ONLY this completed final state: {' '.join(end_pieces)} "
            f"Do NOT depict the opening pose, starting positions, or initial framing."
        )
    else:
        parts.append(
            f"Single still frame at the END of a {dur_label} shot (t = {dur_label}, after all described action, "
            f"movement, and camera motion have completely finished). Depict ONLY the final reached end state of the "
            f"scene after {dur_label} have elapsed, NOT the opening pose, starting positions, or initial framing."
        )

    if def_lines:
        parts.append("\n".join(def_lines))
    if clean_style:
        parts.append(clean_style)
    shot_context = "\n".join(filter(None, [closing_narrative, *kept_cues])).strip()
    if shot_context:
        if has_explicit_end:
            parts.append(
                f"Clip context (the {dur_label} of action that just completed — render ONLY the final state above, "
                f"not the starting state):\n{shot_context}"
            )
        else:
            parts.append(shot_context)
    return "\n\n".join(parts).strip()


def prompt_clause(plan, slot_entries, *, target_kind="first", vl_summary="", duration_s=None):
    """Build a concise continuity directive for the still prompt, or '' when inactive."""
    summary = (vl_summary or "").strip()
    entries = list(slot_entries or ())
    if not entries and not summary:
        return ""

    full_entries = [(token, src) for token, src in entries if (src or {}).get("scope", "full") != "subject_only"]
    full_tokens = [token for token, _ in full_entries]
    subject_tokens = [token for token, src in entries if (src or {}).get("scope") == "subject_only"]

    parts = []
    reason = (plan or {}).get("reason", "")
    effective_dur = duration_s if isinstance(duration_s, (int, float)) and duration_s > 0 else (plan or {}).get("duration_seconds")
    elapsed = f"{effective_dur:g} seconds" if isinstance(effective_dur, (int, float)) and effective_dur > 0 else "the full clip duration"

    if full_tokens:
        if target_kind == "last":
            opening_tokens = [token for token, src in full_entries if (src or {}).get("same_clip")]
            prior_tokens = [token for token, src in full_entries if not (src or {}).get("same_clip")]
            if opening_tokens:
                refs = _join_tokens(opening_tokens)
                parts.append(
                    f"{refs} shows an EARLIER opening moment (t = 0s) of this same {elapsed} clip — NOT the target moment. "
                    f"Render the FINAL frame {elapsed} later, after all described movement, action, and camera motion have "
                    f"completely finished. Preserve ONLY the time-invariant identity (same people, facial features, hair, "
                    f"wardrobe), architectural setting, materials, and visual style from {refs}, while depicting the "
                    f"progressed end state (new subject positions, completed poses, updated prop/object states, and final "
                    f"camera framing after {elapsed}) — do NOT copy the opening pose, starting positions, held-object states, "
                    f"or initial framing of {refs}."
                )
            if prior_tokens:
                refs = _join_tokens(prior_tokens)
                parts.append(
                    f"Maintain visual continuity of people, wardrobe, setting, materials, and lighting style with {refs}, "
                    f"while depicting ONLY the completed final frame at the end of this {elapsed} clip rather than copying "
                    f"{refs}'s pose, positions, or framing."
                )
        else:
            refs = _join_tokens(full_tokens)
            if reason == "continue" and target_kind == "first":
                parts.append(
                    f"Seamlessly continue from {refs}, keeping the exact same people, hair, wardrobe, carried props, "
                    f"architectural setting, lighting, color grade, and spatial composition."
                )
            else:
                parts.append(
                    f"Maintain strict visual continuity with {refs}: preserve the exact same returning people, hair, "
                    f"facial features, wardrobe, carried props, architectural setting, materials, light fixtures, "
                    f"lighting warmth, and color grade, while rendering the exact new camera angle, framing, "
                    f"composition, and subject facing/movement direction described in this shot rather than copying "
                    f"{refs}'s pose or composition."
                )
    if subject_tokens:
        refs = _join_tokens(subject_tokens)
        parts.append(
            f"Preserve only the carried subject identity, age, hair, wardrobe, and props from {refs}; follow the "
            f"new setting, lighting, camera angle, and composition described for this shot."
        )
    if summary:
        active_tokens = full_tokens or subject_tokens
        if target_kind == "last":
            if active_tokens:
                parts.append(f"Time-invariant identity and setting traits from {_join_tokens(active_tokens)}: {summary}")
            else:
                parts.append(
                    f"Time-invariant identity and setting traits (preserve while depicting the FINAL frame after {elapsed}): {summary}"
                )
        elif active_tokens:
            parts.append(f"Continuity facts from {_join_tokens(active_tokens)}: {summary}")
        else:
            parts.append(f"Continuity details: {summary}")
    return "\n\n".join(parts)


def apply_prompt_continuity(prompt, plan, slot_entries, *, target_kind="first", vl_summary="", conflicting_phrases=(), duration_s=None):
    """Apply continuity grounding to a still prompt; leaves prompt byte-for-byte untouched when inactive."""
    summary = (vl_summary or "").strip()
    entries = list(slot_entries or ())
    if not entries and not summary:
        return prompt, []
    cleaned = strip_video_only_sections(prompt)
    cleaned, stripped = strip_preamble_conflicts(cleaned, conflicting_phrases)
    clause = prompt_clause(plan, entries, target_kind=target_kind, vl_summary=summary, duration_s=duration_s)
    if not clause:
        return cleaned, stripped
    return cleaned.rstrip() + "\n\n" + clause, stripped


def api_summary(plan, *, vl_available=False):
    """Return a JSON-safe continuity summary for `/h3c/stills/sources`."""
    return {
        "active": bool(plan.get("active")),
        "mode": plan.get("mode", "off"),
        "reason": plan.get("reason", "off"),
        "new_scene": bool(plan.get("new_scene")),
        "inherited": bool(plan.get("inherited")),
        "summary": plan.get("summary", ""),
        "vl_available": bool(vl_available),
        "sources": [
            {
                "kind": item["kind"],
                "box": item["box"],
                "box_id": item["box_id"],
                "clip": item["clip"],
                "frame": item["frame"],
                "label": item["label"],
                "ready": True,
            }
            for item in plan.get("sources", [])
        ],
        "missing": [
            {
                "box": item["box"],
                "box_id": item["box_id"],
                "clip": item["clip"],
                "label": item["label"],
                "reason": item.get("reason", "not_rendered"),
            }
            for item in plan.get("missing", [])
        ],
    }
