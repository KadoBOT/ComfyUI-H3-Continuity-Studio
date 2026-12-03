"""Resolve video continuity settings and visual memory into still-generation continuity references."""

import copy
import dataclasses
import hashlib
import io
import json
import os
import re

from PIL import Image, ImageOps

from . import cast_memory, layers, media, store
from . import timeline as rules

MODES = ("off", "continue", "scene", "scene_tail", "selected", "cast")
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


def _manifest_entries(parsed, manifest, folder):
    """Map box_id -> newest placed segment entry, and layer_id -> layer entry, without mutating `manifest`."""
    if manifest is None and folder:
        manifest = store.load_manifest(folder)
    if not isinstance(manifest, dict):
        return {}, {}, ""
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
    return by_box, by_layer, seq_name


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
    return {
        "kind": "guide",
        "box": index,
        "box_id": parsed.boxes[index].id,
        "clip": index + 1,
        "frame": int(best["frame"]),
        "closing": False,
        "label": "earlier guide in this clip",
        "scope": "full",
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


def _resolve_video_entry(parsed, source_idx, frame, closing, by_box, by_layer, folder, seq_name, label, scope):
    """Resolve one video-memory moment to a ready source dict or a missing record."""
    src_box = parsed.boxes[source_idx]
    video_id = layers.closing(parsed, source_idx) if closing else layers.on_screen(parsed, source_idx, frame)
    is_layer = video_id != src_box.id
    entry = by_layer.get(video_id) if is_layer else by_box.get(src_box.id)
    missing_item = {
        "box": source_idx,
        "box_id": src_box.id,
        "clip": source_idx + 1,
        "label": label,
        "reason": "not_rendered",
    }
    if entry is None:
        return None, missing_item

    played = store.played_frames(entry) if ("frames" in entry or "played" in entry) else _box_played(parsed, source_idx)
    played = max(1, int(played))
    if closing:
        actual_frame = max(0, played - 1)
    elif label == MID_ACTION_LABEL and played >= MID_ACTION_MIN_FRAMES:
        actual_frame = min(max(1, int(played * MID_ACTION_RATIO)), max(0, played - 1))
    else:
        actual_frame = min(max(0, int(frame)), played - 1)
    effective_closing = bool(closing) or (actual_frame == played - 1 and played > 1)

    stem = entry.get("stem") or ""
    video_info = entry.get("video") if isinstance(entry.get("video"), dict) else None
    video_name = video_info.get("file") if video_info else None
    fps = float(video_info.get("fps") or rules.FPS) if video_info else float(rules.FPS)

    last_png = None
    video_path = None
    has_last_png = False
    has_video = False
    if folder:
        if stem:
            candidate_png = os.path.join(folder, stem + "_last.png")
            if os.path.isfile(candidate_png):
                last_png = candidate_png
                has_last_png = True
        if isinstance(video_name, str) and video_name and os.path.basename(video_name) == video_name:
            candidate_mp4 = os.path.join(folder, video_name)
            if os.path.isfile(candidate_mp4):
                video_path = candidate_mp4
                has_video = True
        ready = (effective_closing and has_last_png) or has_video
        if not ready:
            return None, missing_item
    else:
        if not video_info and not stem:
            return None, missing_item

    latent_stamp = None
    pixel_stamp = None
    if folder:
        if store.has_segment_latents(folder, entry):
            latent_stamp = store.latent_stamp(folder, entry)
        if has_video:
            pixel_stamp = _file_stamp(video_path)
        elif effective_closing and has_last_png:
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
    }
    if pixel_stamp is not None:
        pin["pixel_stamp"] = pixel_stamp
    if is_layer:
        pin["video_id"] = video_id

    return {
        "kind": "video_frame",
        "box": source_idx,
        "box_id": src_box.id,
        "clip": source_idx + 1,
        "frame": actual_frame,
        "closing": bool(effective_closing),
        "label": label,
        "scope": scope,
        "pin": pin,
        "file": last_png if (effective_closing and has_last_png) else None,
        "video_path": video_path if has_video else None,
        "fps": fps,
        "stem": stem or None,
        "video_id": video_id,
    }, None


def _cast_character_windows(parsed, index):
    """Character-only windows from Cast memory for `new_scene=True` (never carries old place/tail)."""
    story = parsed.story[index] if index < len(parsed.story) else {"schedule": None, "source": None, "cast": {}}
    schedule = story.get("schedule")
    if not parsed.bible or schedule is None:
        return []
    ids = [item.id for item in parsed.boxes]
    position = {box_id: number for number, box_id in enumerate(ids)}
    by_id = {entity["id"]: entity for entity in parsed.bible["entities"]}
    budget = max(
        0,
        cast_memory.MAX_WINDOWS - sum(ref["kind"] == "video" for ref in rules.box_slots(parsed, index).refmods),
    )
    found = []
    for entity_id in schedule["entities"]:
        entity = by_id.get(entity_id)
        if entity is not None and entity["kind"] == "character" and not cast_memory._shown(parsed, index, entity, ids):
            moment = cast_memory._moment(parsed, index, entity, ids, position, cast_memory._character_box)
            if moment is not None and all(moment[:2] != chosen[:2] for chosen in found):
                found.append(moment)
    return found[:budget]


def _raw_memory_candidates(parsed, index, fresh, new_scene, prev_idx):
    """Return ordered list of `(source_idx, frame, closing, label, scope)` specs before disk lookup."""
    box = parsed.boxes[index]
    candidates = []

    def add(src_idx, frame, closing, label, scope="full"):
        if src_idx is None:
            return
        played = _box_played(parsed, src_idx)
        actual_frame = max(0, played - 1) if closing else min(max(0, int(frame)), played - 1)
        for existing in candidates:
            if existing[0] != src_idx:
                continue
            # Deduplicate identical frames, and avoid redundant near-end tail when closing frame is already included.
            if existing[1] == actual_frame and existing[2] == closing:
                return
            if existing[2] and not closing and actual_frame >= max(0, played - 5):
                return
        candidates.append((src_idx, actual_frame, bool(closing), label, scope))

    def add_predecessor_pair(src_idx, closing_label, scope="full"):
        if src_idx is None:
            return
        played = _box_played(parsed, src_idx)
        last = max(0, played - 1)
        if played >= MID_ACTION_MIN_FRAMES:
            mid = max(1, int(played * MID_ACTION_RATIO))
            if mid < last:
                add(src_idx, mid, False, MID_ACTION_LABEL, scope)
        add(src_idx, last, True, closing_label, scope)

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
                src_idx = next((i for i, b in enumerate(parsed.boxes) if b.id == item.get("box")), None)
                if src_idx is not None:
                    played = _box_played(parsed, src_idx)
                    frame = int(item["frame"])
                    add(src_idx, frame, frame >= played - 1, item.get("label") or "visual continuity", "full")
        elif box.memory == "cast":
            for src_idx, frame, label in cast_memory.windows(parsed, index):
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
            has_near_end = any(
                item.get("box") == parsed.boxes[prev_idx].id and int(item.get("frame", -1)) >= max(0, prev_played - 5)
                for item in box.memories
            )
            if not box.memories:
                add_predecessor_pair(prev_idx, "moment before this cut", "full")
            elif not has_near_end:
                add(prev_idx, prev_played - 1, True, "moment before this cut", "full")
        for item in box.memories:
            src_idx = next((i for i, b in enumerate(parsed.boxes) if b.id == item.get("box")), None)
            if src_idx is not None:
                played = _box_played(parsed, src_idx)
                frame = int(item["frame"])
                add(src_idx, frame, frame >= played - 1, item.get("label") or "visual continuity", scope)
        return candidates

    if box.memory == "cast":
        if new_scene:
            for src_idx, frame, label in _cast_character_windows(parsed, index):
                add(src_idx, frame, False, label, "subject_only")
            return candidates
        if prev_idx is not None:
            add_predecessor_pair(prev_idx, "moment before this cut", "full")
        for src_idx, frame, label in cast_memory.windows(parsed, index):
            if label == "the moment before this cut" and src_idx == prev_idx:
                continue
            add(src_idx, frame, False, label, "full")
        return candidates

    return []


def _resolve_explicit_pin(parsed, pin, by_box, by_layer, folder, seq_name, new_scene, *, saved_takes=None):
    if not isinstance(pin, dict):
        return None
    box_id = pin.get("box")
    src_idx = next((i for i, b in enumerate(parsed.boxes) if b.id == box_id), None)
    if src_idx is None:
        return None
    moment = pin.get("moment", 0)
    if not isinstance(moment, int) or moment < 0:
        moment = 0
    closing = bool(pin.get("closing"))
    video_id = pin.get("video_id")
    entry = None
    entry_dir = folder
    if folder:
        # Match against current manifest or archived takes
        candidates = []
        if video_id and video_id in by_layer:
            candidates.append((folder, by_layer[video_id]))
        if box_id in by_box:
            candidates.append((folder, by_box[box_id]))
        if saved_takes is None:
            from . import takes
            saved_takes = takes.saved_takes(folder)
        for saved in saved_takes:
            if saved.get("entry"):
                candidates.append((os.path.join(folder, saved["folder"]), saved["entry"]))
        for directory, item in candidates:
            item_box = (item.get("timeline") or {}).get("box") or item.get("box")
            if (
                item_box == box_id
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
    actual_frame = min(moment, played - 1)
    effective_closing = closing or (actual_frame == played - 1 and played > 1)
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
    if entry_dir and not ((effective_closing and has_last_png) or has_video):
        return None
    normalized_pin = copy.deepcopy(pin)
    normalized_pin.setdefault("sequence", seq_name)
    normalized_pin["moment"] = actual_frame
    normalized_pin["closing"] = bool(effective_closing)
    if video_id:
        normalized_pin["video_id"] = video_id
    return {
        "kind": "video_frame",
        "box": src_idx,
        "box_id": box_id,
        "clip": src_idx + 1,
        "frame": actual_frame,
        "closing": bool(effective_closing),
        "label": "selected continuity frame",
        "scope": "subject_only" if new_scene else "full",
        "pin": normalized_pin,
        "file": last_png if (effective_closing and has_last_png) else None,
        "video_path": video_path if has_video else None,
        "fps": fps,
        "stem": stem or None,
        "video_id": video_id or box_id,
    }


def _mode_label(mode, reason):
    labels = {
        "continue": "Continue",
        "scene": "Scene",
        "scene_tail": "Scene tail",
        "selected": "Selected",
        "cast": "Cast",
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

    if continuity == "off" or (saved_preview and saved_preview.get("still_continuity") == "off"):
        return {
            "active": False,
            "mode": "off",
            "reason": "disabled_on_still",
            "new_scene": new_scene,
            "inherited": False,
            "summary": "Off for this shot",
            "sources": [],
            "missing": [],
        }

    fresh = rules.is_fresh(parsed, index)
    prev_idx = rules.previous_index(parsed, index, adjacent=not fresh)
    by_box, by_layer, seq_name = _manifest_entries(parsed, manifest, folder)

    explicit = _resolve_explicit_pin(
        parsed, explicit_source, by_box, by_layer, folder, seq_name, new_scene, saved_takes=saved_takes
    )

    if fresh and box.memory == "off" and explicit is None:
        return {
            "active": False,
            "mode": "off",
            "reason": "off",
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
            parsed, src_idx, frame, closing, by_box, by_layer, folder, seq_name, label, scope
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
            if source.get("closing"):
                png_path = source.get("file")
                if not png_path and folder and source.get("stem"):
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


def prompt_clause(plan, slot_entries, *, target_kind="first", vl_summary=""):
    """Build a concise continuity directive for the still prompt, or '' when inactive."""
    summary = (vl_summary or "").strip()
    entries = list(slot_entries or ())
    if not entries and not summary:
        return ""

    full_tokens = [token for token, src in entries if (src or {}).get("scope", "full") != "subject_only"]
    subject_tokens = [token for token, src in entries if (src or {}).get("scope") == "subject_only"]

    parts = []
    reason = (plan or {}).get("reason", "")
    if full_tokens:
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
        if active_tokens:
            parts.append(f"Continuity facts from {_join_tokens(active_tokens)}: {summary}")
        else:
            parts.append(f"Continuity details: {summary}")
    return "\n\n".join(parts)


def apply_prompt_continuity(prompt, plan, slot_entries, *, target_kind="first", vl_summary="", conflicting_phrases=()):
    """Apply continuity grounding to a still prompt; leaves prompt byte-for-byte untouched when inactive."""
    summary = (vl_summary or "").strip()
    entries = list(slot_entries or ())
    if not entries and not summary:
        return prompt, []
    cleaned = strip_video_only_sections(prompt)
    cleaned, stripped = strip_preamble_conflicts(cleaned, conflicting_phrases)
    clause = prompt_clause(plan, entries, target_kind=target_kind, vl_summary=summary)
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
