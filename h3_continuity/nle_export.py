"""Industry NLE timeline interchange export for H3 Continuity Studio.

Thin pure-stdlib wrapper over the canonical ``h3_continuity.nle_interchange`` projection engine,
adding native/managed project target resolution, archived take & composited stack lookup,
and binary HTTP download / portable ZIP bundle packaging:
- ``fcpxml``: Final Cut Pro / DaVinci Resolve / Premiere Pro FCPXML 1.11
- ``otio``:   OpenTimelineIO ``Timeline.1`` JSON schema
- ``edl``:    CMX 3600 Non-Drop-Frame Edit Decision List (``HH:MM:SS:FF``)
- ``zip``:    Self-contained portable NLE package (``.fcpxml`` + ``.otio`` + ``.edl`` + ``.srt`` + ``media/manifest.json``,
              optionally bundling deduplicated active rendered clip/bridge/audio files under ``media/``).
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import re
import struct
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from . import atomic_io, audio_windows, nle_interchange, timeline as rules
from .nle_interchange import (
    marker_color_to_otio,
    otio_range,
    otio_time,
    sanitize_slug,
    seconds_to_srt_tc,
)
from .timing import FPS

FORMATS = ("fcpxml", "otio", "edl", "zip")
DEFAULT_RECORD_START_FRAMES = 3600 * FPS  # 01:00:00:00 standard CMX3600 record start

MIME_TYPES = {
    "fcpxml": "application/xml",
    "otio": "application/json",
    "edl": "text/plain",
    "zip": "application/zip",
}

EXTENSIONS = {
    "fcpxml": ".fcpxml",
    "otio": ".otio",
    "edl": ".edl",
    "zip": ".zip",
}


def fcpxml_time(frames: int, fps: float | int = FPS) -> str:
    """Format an exact frame count on the canonical FCPXML 1.11 rational grid."""
    return nle_interchange.rational_time(frames, fps)


def frames_to_tc(frames: int, fps: float | int = FPS) -> str:
    """Convert non-negative frame count into non-drop SMPTE ``HH:MM:SS:FF``."""
    return nle_interchange.frames_to_timecode(frames, fps)


def _played_frames_of_entry(entry: dict[str, Any] | None, fallback: int = 0) -> int:
    if not isinstance(entry, dict):
        return max(0, int(fallback))
    video = entry.get("video")
    if isinstance(video, dict) and isinstance(video.get("played_frames"), int) and video["played_frames"] > 0:
        return int(video["played_frames"])
    frames = entry.get("frames")
    context = entry.get("context_frames", 0) or 0
    if isinstance(frames, int) and frames > 0:
        played = frames - int(context)
        if played > 0:
            return played
    if isinstance(video, dict) and isinstance(video.get("frames"), int) and video["frames"] > 0:
        v_fps = float(video.get("fps") or FPS)
        mult = max(1, int(round(v_fps / FPS))) if v_fps > FPS else 1
        return max(1, int(round(video["frames"] / mult)))
    return max(0, int(fallback))


def _read_safetensors_h3c_entry(path: str) -> dict[str, Any] | None:
    """Pure-stdlib safetensors header reader extracting ``__metadata__.h3c`` without torch or safetensors."""
    try:
        with open(path, "rb") as stream:
            head = stream.read(8)
            if len(head) != 8:
                return None
            header_len = struct.unpack("<Q", head)[0]
            if header_len <= 0 or header_len > 16 * 1024 * 1024:
                return None
            header = json.loads(stream.read(header_len).decode("utf-8"))
        meta = header.get("__metadata__") if isinstance(header, dict) else None
        raw = meta.get("h3c") if isinstance(meta, dict) else None
        parsed = json.loads(raw) if isinstance(raw, str) else None
        return parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError, TypeError, UnicodeDecodeError, struct.error):
        return None


def _load_manifest_pure(folder: str | None, box_ids: list[str]) -> dict[str, Any]:
    if not folder:
        return {"version": 1, "name": "timeline", "segments": [], "bridges": [], "patches": [], "layers": []}
    manifest_path = os.path.join(folder, "manifest.json")
    if not os.path.exists(manifest_path):
        return {"version": 1, "name": os.path.basename(folder), "segments": [], "bridges": [], "patches": [], "layers": []}
    try:
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
    except OSError as exc:
        raise OSError(f"Failed to read sequence manifest {manifest_path}: {exc}") from exc
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"Corrupt sequence manifest {manifest_path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ValueError(
            f"Corrupt sequence manifest {manifest_path}: expected a JSON object, got {type(manifest).__name__}."
        )
    manifest = copy.deepcopy(manifest)
    segments = [s for s in (manifest.get("segments") or []) if isinstance(s, dict)]
    by_box = {}
    for seg in segments:
        bid = (seg.get("timeline") or {}).get("box")
        if isinstance(bid, str) and bid:
            by_box[bid] = seg
    aligned = []
    for idx, bid in enumerate(box_ids, 1):
        seg = by_box.get(bid)
        if seg is None:
            seg = next(
                (s for s in segments if s.get("index") == idx and not (s.get("timeline") or {}).get("box")),
                None,
            )
        if seg is not None:
            seg_copy = dict(seg)
            seg_copy["index"] = idx
            aligned.append(seg_copy)
    manifest["segments"] = aligned
    return manifest


def _find_take_by_created_pure(
    folder: str | None,
    manifest: dict[str, Any] | None,
    created_id: str | None,
) -> tuple[str | None, dict[str, Any]] | None:
    if not created_id:
        return None
    if isinstance(manifest, dict):
        for section in ("segments", "patches", "layers", "bridges"):
            for entry in manifest.get(section) or ():
                if isinstance(entry, dict) and entry.get("created") == created_id:
                    return folder, entry
    if folder:
        takes_root = os.path.join(folder, "takes")
        if os.path.isdir(takes_root):
            try:
                subdirs = sorted(os.scandir(takes_root), key=lambda e: e.name, reverse=True)
            except OSError:
                subdirs = []
            for sub in subdirs:
                if not sub.is_dir():
                    continue
                try:
                    st_files = [it.path for it in os.scandir(sub.path) if it.is_file() and it.name.endswith(".safetensors")]
                except OSError:
                    continue
                if len(st_files) == 1:
                    entry = _read_safetensors_h3c_entry(st_files[0])
                    if entry and entry.get("created") == created_id:
                        return sub.path, entry
    return None


def _stack_stem(clip_id: str) -> str:
    if re.fullmatch(r"[a-z0-9]{1,40}", clip_id):
        return f"stack@{clip_id}"
    return "stack@_" + hashlib.sha1(clip_id.encode("utf-8")).hexdigest()[:12]


def _box_needs_composited_stack(parsed: rules.Timeline, index: int) -> bool:
    """True when clip ``index`` has pixel/audio compositing (active patches, layers, or freeze) beyond pure trim/split."""
    freeze_list = getattr(parsed, "freeze", None) or []
    if index < len(freeze_list) and freeze_list[index] is not None:
        return True
    box = parsed.boxes[index]
    if parsed.layers and parsed.layers.get(box.id):
        return True
    patches_list = getattr(parsed, "patches", None) or []
    box_patches = patches_list[index] if index < len(patches_list) else ()
    return any(isinstance(p, dict) and not p.get("bypass", False) for p in box_patches)


def _resolve_audio_descriptor_file(
    file_desc: dict[str, Any] | None,
    folder: str | None,
    extra_roots: dict[str, str] | None = None,
) -> str | None:
    if not isinstance(file_desc, dict) or not isinstance(file_desc.get("filename"), str) or not file_desc["filename"]:
        return None
    filename = os.path.basename(file_desc["filename"])
    subfolder = str(file_desc.get("subfolder") or "").strip("/\\")
    ftype = str(file_desc.get("type") or "input")

    roots: list[str] = []
    if isinstance(extra_roots, dict) and ftype in extra_roots and extra_roots[ftype]:
        roots.append(extra_roots[ftype])
    try:
        import folder_paths  # type: ignore[import-not-found]
        root = folder_paths.get_directory_by_type(ftype)
        if root:
            roots.append(root)
    except Exception:
        pass
    if folder:
        seq_parent = os.path.dirname(os.path.abspath(folder))
        out_root = os.path.dirname(seq_parent)
        comfy_root = os.path.dirname(out_root)
        if ftype == "output":
            roots.append(out_root)
        elif ftype in ("input", "temp"):
            roots.append(os.path.join(comfy_root, ftype))
        roots.append(folder)

    for base in roots:
        base_real = os.path.realpath(base)
        candidate = (
            os.path.realpath(os.path.join(base_real, subfolder, filename))
            if subfolder
            else os.path.realpath(os.path.join(base_real, filename))
        )
        try:
            if os.path.commonpath([base_real, candidate]) == base_real and os.path.isfile(candidate):
                return candidate
        except ValueError:
            continue
    return None


def _resolve_audio_clip_descriptor(
    parsed: rules.Timeline,
    clip: dict[str, Any],
    manifest: dict[str, Any] | None,
) -> dict[str, Any] | None:
    slot = clip.get("slot")
    repls = dict(getattr(parsed, "reference_replacements", None) or {})
    visited = set()
    cur = slot
    while isinstance(cur, str) and cur in repls and cur not in visited:
        visited.add(cur)
        rep = repls[cur]
        if isinstance(rep, dict):
            if isinstance(rep.get("file"), dict):
                return rep["file"]
            if isinstance(rep.get("source"), str):
                cur = rep["source"]
                continue
        break
    for item in parsed.audio_clips:
        if item.get("slot") == cur and isinstance(item.get("file"), dict):
            return item["file"]
    if isinstance(clip.get("file"), dict):
        return clip["file"]
    ref_audio = (manifest or {}).get("reference_audio")
    if isinstance(ref_audio, dict) and isinstance(slot, str) and isinstance(ref_audio.get(slot), dict):
        rec_file = ref_audio[slot].get("file")
        if isinstance(rec_file, dict):
            return rec_file
    return None


def _parse_input_timeline(timeline: dict[str, Any] | str | rules.Timeline) -> tuple[rules.Timeline, dict[str, Any]]:
    if isinstance(timeline, rules.Timeline):
        return timeline, {}
    if isinstance(timeline, dict):
        raw_dict = timeline
        raw_str = json.dumps(timeline, ensure_ascii=False)
    elif isinstance(timeline, str):
        raw_str = timeline.strip() or '{"version": 1, "prompt": "", "boxes": []}'
        raw_dict = json.loads(raw_str)
        if not isinstance(raw_dict, dict):
            raise ValueError("timeline must be a JSON object.")
    else:
        raise ValueError("timeline must be a JSON object or JSON string.")
    return rules.parse(raw_str), raw_dict


def _has_rendered_video(entry_dir: str | None, entry: dict[str, Any] | None) -> bool:
    if not entry_dir or not isinstance(entry, dict):
        return False
    vid = entry.get("video")
    v_file = vid.get("file") if isinstance(vid, dict) else None
    if not isinstance(v_file, str) or not v_file:
        return False
    return os.path.isfile(os.path.join(entry_dir, v_file))


def _resolve_base_box_entry(
    folder: str | None,
    base_manifest: dict[str, Any],
    base_seg_by_box: dict[str, dict[str, Any]],
    idx: int,
    box_id: str,
    freeze_cfg: Any,
    pinned_take: Any,
) -> tuple[str | None, dict[str, Any] | None]:
    if isinstance(freeze_cfg, dict) and freeze_cfg.get("source_take"):
        found = _find_take_by_created_pure(folder, base_manifest, freeze_cfg.get("source_take"))
        if found is not None:
            return found[0], copy.deepcopy(found[1])
    elif pinned_take:
        found = _find_take_by_created_pure(folder, base_manifest, pinned_take)
        if found is not None:
            return found[0], copy.deepcopy(found[1])
    found_base = base_seg_by_box.get(box_id)
    if found_base is None:
        found_base = next(
            (
                e
                for e in (base_manifest.get("segments") or ())
                if isinstance(e, dict) and e.get("index") == idx + 1
            ),
            None,
        )
    if found_base is not None:
        return folder, copy.deepcopy(found_base)
    return folder, None


def _range_box_indices(
    parsed: rules.Timeline,
    base_manifest: dict[str, Any],
    in_frame: int,
    out_frame: int,
) -> set[int]:
    """Return 0-based box indices overlapping `[in_frame, out_frame)` on the projected export timeline."""
    if getattr(parsed, "tracks", None) is not None:
        _, range_boxes = nle_interchange.multitrack_range_scope(
            parsed, base_manifest, None, in_frame, out_frame
        )
        return range_boxes

    boxes = list(getattr(parsed, "boxes", None) or ())
    seg_map, bridge_map = nle_interchange._manifest_entries(base_manifest)
    active_brs = nle_interchange._active_bridges_list(parsed, None)
    disabled_list = getattr(parsed, "disabled", None) or ()
    box_index_by_id = {b.id: idx for idx, b in enumerate(boxes)}

    def _is_disabled(index: int) -> bool:
        return index < len(disabled_list) and bool(disabled_list[index])

    bridge_info: dict[str, dict[str, Any]] = {}
    for br in active_brs:
        bid = br["before"]
        b_mode = br.get("mode", "insert")
        is_zero_time = b_mode in ("edit", "replace")
        after_idx = box_index_by_id.get(bid)
        if after_idx is None or _is_disabled(after_idx):
            continue
        if after_idx > 0 and _is_disabled(after_idx - 1):
            continue
        if is_zero_time and after_idx <= 0:
            continue
        b_entry = bridge_map.get(bid)
        b_played = nle_interchange._entry_played_frames(b_entry) if b_entry else 0
        if is_zero_time:
            b_frames = int(br.get("left") or 0) + int(br.get("right") or 0)
            if b_frames <= 0:
                b_frames = int(br.get("frames") or b_played or 1)
        else:
            b_frames = int(br.get("frames") or b_played or 1)
        bridge_info[bid] = {
            "mode": b_mode,
            "frames": b_frames,
            "left": int(br.get("left") or 0),
            "right": int(br.get("right") or 0),
        }

    edit_right_trim: dict[str, int] = {}
    edit_left_trim: dict[str, int] = {}
    for idx, box in enumerate(boxes):
        br = bridge_info.get(box.id)
        if br and br["mode"] in ("edit", "replace") and idx > 0:
            edit_right_trim[boxes[idx - 1].id] = br["left"]
            edit_left_trim[box.id] = br["right"]

    cursor = 0
    in_range: set[int] = set()
    for idx, box in enumerate(boxes):
        br = bridge_info.get(box.id)
        if br and (br["mode"] in ("insert", "flf2va") or (br["mode"] in ("edit", "replace") and idx > 0)):
            cursor += br["frames"]
        entry = seg_map.get(box.id) or seg_map.get(f"__idx_{idx}")
        played = nle_interchange._entry_played_frames(entry) if entry else 0
        if entry and entry.get("stack"):
            _, _, fallback_vis, _, _, _ = nle_interchange._trim_bounds(parsed, idx, int(getattr(box, "frames", 0) or 0))
            vis = played if played > 0 else fallback_vis
        else:
            played = played or int(getattr(box, "frames", 0) or 0)
            _, _, vis, _, _, _ = nle_interchange._trim_bounds(
                parsed, idx, int(getattr(box, "frames", played) or played)
            )
        dur_tl = max(1, vis - edit_left_trim.get(box.id, 0) - edit_right_trim.get(box.id, 0))
        if cursor < out_frame and cursor + dur_tl > in_frame:
            in_range.add(idx)
        cursor += dur_tl

    if out_frame > cursor:
        return set()
    return in_range


def _prepare_manifest_and_audio(
    parsed: rules.Timeline,
    *,
    folder: str | None,
    manifest: dict[str, Any] | None,
    materialize_stacks: bool,
    audio_roots: dict[str, str] | None,
    in_frame: int | None = None,
    out_frame: int | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Resolve active stacks, archived `source_take` / `freeze` takes, and `audio_clips` paths for canonical projection."""
    resolved_in, resolved_out = nle_interchange.resolve_range_bounds(in_frame, out_frame)
    box_ids = [b.id for b in parsed.boxes]
    base_manifest = copy.deepcopy(manifest) if isinstance(manifest, dict) else _load_manifest_pure(folder, box_ids)
    view_manifest = base_manifest

    base_seg_by_box = {
        (e.get("timeline") or {}).get("box"): e
        for e in (base_manifest.get("segments") or ())
        if isinstance(e, dict) and (e.get("timeline") or {}).get("box")
    }

    st_list = getattr(parsed, "source_take", None) or []
    freeze_list = getattr(parsed, "freeze", None) or []
    disabled_list = getattr(parsed, "disabled", None) or []

    in_range_indices: set[int] | None = (
        _range_box_indices(parsed, base_manifest, resolved_in, resolved_out)
        if (resolved_in is not None and resolved_out is not None)
        else None
    )

    pre_resolved: list[tuple[str | None, dict[str, Any] | None]] = []
    expected_stack_indices: set[int] = set()
    for idx, box in enumerate(parsed.boxes):
        freeze_cfg = freeze_list[idx] if idx < len(freeze_list) else None
        pinned_take = st_list[idx] if idx < len(st_list) else None
        base_dir, base_entry = _resolve_base_box_entry(
            folder, base_manifest, base_seg_by_box, idx, box.id, freeze_cfg, pinned_take
        )
        pre_resolved.append((base_dir, base_entry))
        if in_range_indices is not None and idx not in in_range_indices:
            continue
        if idx < len(disabled_list) and disabled_list[idx]:
            continue
        if _box_needs_composited_stack(parsed, idx) and _has_rendered_video(base_dir, base_entry):
            expected_stack_indices.add(idx)

    if folder and os.path.isdir(folder) and expected_stack_indices:
        try:
            from . import stacks as host_stacks
            substituted, _ = host_stacks.substitute(
                folder,
                parsed,
                base_manifest,
                len(parsed.boxes),
                16,
                partial=True,
                make=bool(materialize_stacks),
                indices=expected_stack_indices,
            )
            if isinstance(substituted, dict):
                view_manifest = substituted
        except Exception:
            if materialize_stacks:
                raise
            view_manifest = base_manifest

    view_seg_by_box = {
        (e.get("timeline") or {}).get("box"): e
        for e in (view_manifest.get("segments") or ())
        if isinstance(e, dict) and (e.get("timeline") or {}).get("box")
    }

    resolved_segments: list[dict[str, Any]] = []
    for idx, box in enumerate(parsed.boxes):
        base_dir, base_entry = pre_resolved[idx]
        chosen_entry: dict[str, Any] | None = None
        entry_dir: str | None = base_dir

        if idx in expected_stack_indices:
            v_entry = view_seg_by_box.get(box.id)
            if isinstance(v_entry, dict) and bool(v_entry.get("stack")) and isinstance(v_entry.get("video"), dict):
                v_file = v_entry["video"].get("file")
                cand = os.path.join(folder, v_file) if (folder and isinstance(v_file, str) and v_file) else None
                if cand and os.path.isfile(cand):
                    chosen_entry = copy.deepcopy(v_entry)
                    entry_dir = folder
            if chosen_entry is None and materialize_stacks:
                raise ValueError(
                    f"Clip {box.id!r} requires a composited stack for NLE export, "
                    "but no validated stack media was materialized."
                )

        if chosen_entry is None:
            chosen_entry = base_entry

        if chosen_entry is not None:
            tl_meta = dict(chosen_entry.get("timeline") or {})
            tl_meta["box"] = box.id
            chosen_entry["timeline"] = tl_meta
            chosen_entry["index"] = idx + 1
            if entry_dir and entry_dir != folder:
                chosen_entry["_dir"] = entry_dir
            resolved_segments.append(chosen_entry)

    resolved_manifest = {**base_manifest, "segments": resolved_segments}

    # Resolve timeline audio_clips (including box-relative windows & mix keys such as volume_keyframes)
    box_spans = rules.audio_box_spans(parsed) if parsed.boxes else []
    soundtrack_clips: list[dict[str, Any]] = []
    for a_clip in parsed.audio_clips:
        slot = a_clip.get("slot")
        if not isinstance(slot, str) or slot in parsed.disabled_refs:
            continue
        file_desc = _resolve_audio_clip_descriptor(parsed, a_clip, base_manifest)
        abs_audio = _resolve_audio_descriptor_file(file_desc, folder, audio_roots)
        pref_audio_fn = (
            file_desc.get("filename")
            if isinstance(file_desc, dict) and isinstance(file_desc.get("filename"), str) and file_desc["filename"]
            else f"{slot}.wav"
        )
        windows = audio_windows.resolve(a_clip, box_spans)
        sc_entry: dict[str, Any] = {
            "slot": slot,
            "path": abs_audio,
            "filename": pref_audio_fn,
            "start": float(a_clip.get("start", 0.0)),
            "source_start": float(a_clip.get("source_start", 0.0)),
            "duration": a_clip.get("duration"),
            "role": "music" if a_clip.get("in_full_video") else "dialogue",
            "in_full_video": bool(a_clip.get("in_full_video")),
            "through_bridges": bool(a_clip.get("through_bridges")),
            "windows": windows,
        }
        if "box_windows" in a_clip:
            sc_entry["box_locked"] = True
        for mix_key in ("gain_db", "fade_in_sec", "fade_out_sec", "muted", "solo", "disabled", "volume_keyframes"):
            if mix_key in a_clip:
                sc_entry[mix_key] = a_clip[mix_key]
        soundtrack_clips.append(sc_entry)

    return resolved_manifest, soundtrack_clips


def build_nle_sequence(
    timeline: dict[str, Any] | str | rules.Timeline,
    *,
    folder: str | None = None,
    manifest: dict[str, Any] | None = None,
    settings: dict[str, Any] | None = None,
    title: str | None = None,
    materialize_stacks: bool = False,
    audio_roots: dict[str, str] | None = None,
    record_start_frames: int = DEFAULT_RECORD_START_FRAMES,
    output_fps: float | int | None = None,
    media_path_mode: str = "absolute",
    in_frame: int | None = None,
    out_frame: int | None = None,
    slug: str | None = None,
) -> dict[str, Any]:
    """Compile a non-destructive Studio timeline + optional sequence folder into the canonical NLE interchange model."""
    parsed, raw_dict = _parse_input_timeline(timeline)
    known = dict(settings or {})

    resolved_manifest, soundtrack_clips = _prepare_manifest_and_audio(
        parsed,
        folder=folder,
        manifest=manifest,
        materialize_stacks=materialize_stacks,
        audio_roots=audio_roots,
        in_frame=in_frame,
        out_frame=out_frame,
    )

    width = int(known.get("width") or 0) or None
    height = int(known.get("height") or 0) or None
    if width is None or height is None:
        for seg in resolved_manifest.get("segments") or ():
            vid = seg.get("video") if isinstance(seg, dict) else None
            if isinstance(vid, dict) and int(vid.get("width") or 0) > 0 and int(vid.get("height") or 0) > 0:
                width = width or int(vid["width"])
                height = height or int(vid["height"])
                break
    width = width or 1280
    height = height or 720

    seq_title = (
        (title.strip() if isinstance(title, str) and title.strip() else None)
        or ((parsed.story_data or {}).get("title") if isinstance(parsed.story_data, dict) else None)
        or (os.path.basename(folder) if folder else None)
        or "H3 Continuity Timeline"
    )

    model = nle_interchange._collect_interchange_model(
        folder,
        seq_title,
        parsed,
        resolved_manifest,
        output_fps=output_fps,
        width=width,
        height=height,
        active_bridges=None,
        soundtrack_clips=soundtrack_clips,
        stems=None,
        media_path_mode=media_path_mode,
        in_frame=in_frame,
        out_frame=out_frame,
        allow_offline_media=True,
        include_captions=True,
        apply_loop_trim=True,
        split_sync_audio_for_keep_original=True,
        dedupe_shared_media=True,
        slug=slug or seq_title,
    )
    model["title"] = seq_title
    model["total_frames"] = nle_interchange._scale_frames(model["total_tl_frames"], model["fps"])
    model["record_start_frames"] = int(record_start_frames)
    model["raw_requires"] = list(raw_dict.get("requires") or ()) if isinstance(raw_dict, dict) else []
    return model


def export_srt(model: dict[str, Any]) -> str:
    """Format timeline ``timed_text`` / ``text_lanes`` cues as standard UTF-8 SubRip (``.srt``)."""
    return nle_interchange.build_srt(model)


def export_fcpxml(model: dict[str, Any], *, relative_media: bool = False) -> str:
    """Serialize a canonical Studio NLE sequence model as FCPXML 1.11 (``.fcpxml``)."""
    xml_text, _ = nle_interchange._render_fcpxml(model, relative_media=relative_media)
    return xml_text


def export_otio(model: dict[str, Any], *, relative_media: bool = False) -> str:
    """Serialize a canonical Studio NLE sequence model as OpenTimelineIO ``Timeline.1`` JSON (``.otio``)."""
    otio_text, _ = nle_interchange._render_otio(model, relative_media=relative_media)
    return otio_text


def export_edl(model: dict[str, Any], *, relative_media: bool = False) -> str:
    """Serialize a canonical Studio NLE sequence model as CMX 3600 Non-Drop-Frame EDL (``.edl``)."""
    edl_text, _ = nle_interchange._render_edl(
        model,
        start_tc_frames=int(model.get("record_start_frames", DEFAULT_RECORD_START_FRAMES)),
        relative_media=relative_media,
        include_audio_events=True,
    )
    return edl_text


def _write_zip_archive(
    zf: zipfile.ZipFile,
    model: dict[str, Any],
    *,
    include_media: bool,
    slug: str,
) -> tuple[list[str], dict[str, Any]]:
    return nle_interchange._write_portable_zip_bundle(
        zf,
        model,
        include_media=include_media,
        slug=slug,
        start_tc_frames=int(model.get("record_start_frames", DEFAULT_RECORD_START_FRAMES)),
        include_audio_events_in_edl=True,
    )


def model_summary(model: dict[str, Any]) -> dict[str, Any]:
    spine_clips = [s for s in model["spine"] if s["kind"] == "clip"]
    spine_bridges = [s for s in model["spine"] if s["kind"] == "bridge"]
    conn_clips = [c for c in model["connected_video"] if c["kind"] == "clip"]
    conn_bridges = [c for c in model["connected_video"] if c["kind"] == "bridge"]
    audio_lanes = {int(a["lane"]) for a in (*(model.get("sync_audio") or ()), *model["connected_audio"])}
    total_frames = int(model.get("total_frames", nle_interchange._scale_frames(model["total_tl_frames"], model["fps"])))
    return {
        "title": model.get("title") or model["name"],
        "fps": model["fps"],
        "width": model["width"],
        "height": model["height"],
        "total_frames": total_frames,
        "duration_seconds": round(total_frames / float(model["fps"]), 4),
        "video_tracks": int(model.get("track_count", 1)),
        "audio_tracks": len(audio_lanes),
        "clips": len(spine_clips) + len(conn_clips),
        "bridges": len(spine_bridges) + len(conn_bridges),
        "overlap_switches": len(model["overlap_switches"]),
        "markers": len(model["markers"]),
        "captions": len(model.get("captions") or ()),
        "assets": len(model["assets"]),
        "online_assets": sum(1 for a in model["assets"] if a.get("exists")),
    }


_STREAM_CHUNK_BYTES = 1024 * 1024


def _sha256_and_size(path: Path) -> tuple[str, int]:
    hasher = hashlib.sha256()
    total_size = 0
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(_STREAM_CHUNK_BYTES)
            if not chunk:
                break
            total_size += len(chunk)
            hasher.update(chunk)
    return hasher.hexdigest(), total_size


def _copy_and_sha256(src: Path, dst: Path) -> tuple[str, int]:
    hasher = hashlib.sha256()
    total_size = 0
    with open(src, "rb") as src_handle, open(dst, "wb") as dst_handle:
        while True:
            chunk = src_handle.read(_STREAM_CHUNK_BYTES)
            if not chunk:
                break
            total_size += len(chunk)
            hasher.update(chunk)
            dst_handle.write(chunk)
    return hasher.hexdigest(), total_size


def _create_temp_zip_path(temp_dir: str | Path | None) -> Path:
    stage_dir: str | None = None
    if temp_dir is not None:
        stage_dir = str(temp_dir)
        os.makedirs(stage_dir, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=stage_dir, prefix=".h3c_nle_export_", suffix=".zip")
    os.close(fd)
    return Path(tmp_name)


def _atomic_write_bytes(dest_path: Path, data: bytes) -> str:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_io.atomic_write_path(str(dest_path)) as tmp_path:
        with open(tmp_path, "wb") as out_f:
            out_f.write(data)
            out_f.flush()
    return str(dest_path)


def export_timeline(
    timeline: dict[str, Any] | str | rules.Timeline,
    *,
    format: str = "fcpxml",
    include_media: bool = False,
    folder: str | None = None,
    manifest: dict[str, Any] | None = None,
    settings: dict[str, Any] | None = None,
    title: str | None = None,
    slug: str | None = None,
    materialize_stacks: bool = False,
    audio_roots: dict[str, str] | None = None,
    output_path: str | Path | None = None,
    return_bytes: bool = False,
    return_file_path: bool = False,
    temp_dir: str | Path | None = None,
    output_fps: float | int | None = None,
    media_path_mode: str = "absolute",
    start_tc_frames: int = DEFAULT_RECORD_START_FRAMES,
    in_frame: int | None = None,
    out_frame: int | None = None,
) -> dict[str, Any]:
    """Export a Studio timeline into ``fcpxml``, ``otio``, ``edl``, or ``zip`` and optionally write ``output_path``."""
    raw_fmt = (format or "").strip().lower() if isinstance(format, str) else ""
    try:
        fmt = nle_interchange.normalize_format(raw_fmt) if raw_fmt else ""
    except ValueError:
        fmt = ""
    if fmt not in FORMATS:
        raise ValueError(f"Unsupported NLE export format {format!r}; choose one of {', '.join(FORMATS)}.")
    if not isinstance(include_media, bool):
        raise ValueError("include_media must be a boolean.")

    model = build_nle_sequence(
        timeline,
        folder=folder,
        manifest=manifest,
        settings=settings,
        title=title,
        materialize_stacks=materialize_stacks,
        audio_roots=audio_roots,
        record_start_frames=start_tc_frames,
        output_fps=output_fps,
        media_path_mode=media_path_mode,
        in_frame=in_frame,
        out_frame=out_frame,
        slug=slug,
    )
    file_slug = sanitize_slug(slug or model["slug"], "timeline")
    ext = EXTENSIONS[fmt]
    filename = f"{file_slug}_nle_bundle{ext}" if fmt == "zip" else f"{file_slug}{ext}"
    mime_type = MIME_TYPES[fmt]
    summary = model_summary(model)

    dest_path = Path(output_path) if output_path is not None else None

    if fmt in ("fcpxml", "otio", "edl"):
        effective_path_mode = str(model.get("media_path_mode") or media_path_mode or "absolute").strip().lower()
        effective_otio_relative = effective_path_mode == "relative" and not folder
        text = (
            export_fcpxml(model, relative_media=False)
            if fmt == "fcpxml"
            else export_otio(model, relative_media=effective_otio_relative)
            if fmt == "otio"
            else export_edl(model, relative_media=False)
        )
        raw_bytes = text.encode("utf-8")
        sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
        saved_str = _atomic_write_bytes(dest_path, raw_bytes) if dest_path is not None else None
        res: dict[str, Any] = {
            "ok": True,
            "format": fmt,
            "filename": filename,
            "mime_type": mime_type,
            "size": len(raw_bytes),
            "sha256": sha256_hex,
            "summary": summary,
            "content": text,
        }
        if saved_str is not None:
            res["saved_path"] = saved_str
        if return_bytes:
            res["raw_bytes"] = raw_bytes
        return res

    # ZIP bundle export: always write directly to disk (dest_path or a managed temp file)
    # and hash in 1 MB chunks so peak Python heap stays independent of bundled media size.
    # Always hash/read/stream from a request-private file (atomic_tmp or a dedicated temp copy)
    # so concurrent downloads targeting the same output_path cannot race on size, digest, or bytes.
    private_zip_path: Path | None = None
    raw_bytes_out: bytes | None = None
    content_b64_out: str | None = None
    try:
        if dest_path is not None:
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            with atomic_io.atomic_write_path(str(dest_path)) as atomic_tmp:
                atomic_tmp_path = Path(atomic_tmp)
                with zipfile.ZipFile(atomic_tmp_path, mode="w") as zf:
                    archive_files, reloc = _write_zip_archive(zf, model, include_media=include_media, slug=file_slug)
                if return_file_path:
                    private_zip_path = _create_temp_zip_path(temp_dir)
                    sha256_hex, total_size = _copy_and_sha256(atomic_tmp_path, private_zip_path)
                else:
                    sha256_hex, total_size = _sha256_and_size(atomic_tmp_path)
                    if return_bytes:
                        raw_bytes_out = atomic_tmp_path.read_bytes()
        else:
            private_zip_path = _create_temp_zip_path(temp_dir)
            with zipfile.ZipFile(private_zip_path, mode="w") as zf:
                archive_files, reloc = _write_zip_archive(zf, model, include_media=include_media, slug=file_slug)
            sha256_hex, total_size = _sha256_and_size(private_zip_path)
            if not return_file_path:
                if return_bytes:
                    raw_bytes_out = private_zip_path.read_bytes()
                elif total_size <= 16 * 1024 * 1024:
                    content_b64_out = base64.b64encode(private_zip_path.read_bytes()).decode("ascii")

        zip_res: dict[str, Any] = {
            "ok": True,
            "format": "zip",
            "filename": filename,
            "mime_type": mime_type,
            "size": total_size,
            "sha256": sha256_hex,
            "summary": {**summary, "bundled_media_files": reloc["bundled_media_files"]},
            "archive_files": archive_files,
        }
        if dest_path is not None:
            zip_res["saved_path"] = str(dest_path)

        if return_file_path:
            zip_res["file_path"] = str(private_zip_path)
            zip_res["temp_file"] = True
            return zip_res

        if raw_bytes_out is not None:
            zip_res["raw_bytes"] = raw_bytes_out
        elif content_b64_out is not None:
            zip_res["content_base64"] = content_b64_out
        return zip_res
    except BaseException:
        if private_zip_path is not None:
            try:
                os.unlink(private_zip_path)
            except OSError:
                pass
        raise
    finally:
        if not return_file_path and private_zip_path is not None:
            try:
                os.unlink(private_zip_path)
            except OSError:
                pass


def _resolve_contained_output_path(raw_output_path: Any, fallback_root: str) -> Path:
    if not isinstance(raw_output_path, str) or not raw_output_path.strip() or "\x00" in raw_output_path:
        raise ValueError("output_path must be a non-empty file path string.")
    out_root = fallback_root
    try:
        import folder_paths  # type: ignore[import-not-found]
        cand = folder_paths.get_output_directory()
        if cand:
            out_root = cand
    except Exception:
        pass
    root_path = Path(out_root).resolve()
    raw_p = Path(raw_output_path.strip())
    resolved = (root_path / raw_p).resolve() if not raw_p.is_absolute() else raw_p.resolve()
    if not resolved.is_relative_to(root_path):
        raise ValueError("output_path on the Studio host must remain inside the ComfyUI output directory.")
    return resolved


def _resolve_managed_api(server_instance: Any = None) -> Any:
    if server_instance is not None and getattr(server_instance, "h3c_timeline_api", None) is not None:
        return server_instance.h3c_timeline_api
    try:
        import sys
        srv = getattr(getattr(sys.modules.get("server"), "PromptServer", None), "instance", None)
        if srv is not None and getattr(srv, "h3c_timeline_api", None) is not None:
            return srv.h3c_timeline_api
    except Exception:
        srv = None
    from .timeline_api import routes as timeline_api_routes
    return timeline_api_routes.runtime(srv)


def handle_export_request(
    body: Any,
    *,
    download: bool = False,
    server_instance: Any = None,
) -> dict[str, Any]:
    """Resolve native/managed ``target`` or direct Studio request body and run ``export_timeline``."""
    from .timeline_api.contracts import APIError

    if not isinstance(body, dict):
        raise ValueError("H3 Timeline: NLE export request must be a JSON object.")

    fmt = body.get("format", "fcpxml")
    include_media = body.get("include_media", False)
    if not isinstance(include_media, bool):
        raise ValueError("include_media must be a boolean.")
    want_download = bool(download or body.get("download", False))
    raw_output_path = body.get("output_path")
    output_fps = body.get("output_fps")
    media_path_mode = str(body.get("media_path_mode") or "absolute").strip().lower()
    if media_path_mode not in ("absolute", "relative"):
        raise ValueError(f"media_path_mode must be 'absolute' or 'relative', got {media_path_mode!r}.")
    raw_tc = body.get("start_tc_frames")
    if isinstance(raw_tc, bool):
        raise ValueError("start_tc_frames must be an integer.")
    start_tc_frames = DEFAULT_RECORD_START_FRAMES if raw_tc is None else int(raw_tc)
    in_frame = body.get("in_frame")
    out_frame = body.get("out_frame")

    target_out: dict[str, Any] | None = None
    revision_out: dict[str, int] | None = None
    seq_name = ""
    tl_obj: Any = None
    settings: dict[str, Any] = {}
    title: str | None = body.get("title") if isinstance(body.get("title"), str) else None
    slug: str | None = body.get("slug") if isinstance(body.get("slug"), str) else None

    if body.get("target") is not None:
        target = body["target"]
        if not isinstance(target, dict) or target.get("kind") not in ("native", "managed"):
            raise APIError("invalid_target", "target.kind must be 'native' or 'managed'.", status=400)
        expected_rev = body.get("expected_revision")

        if target["kind"] == "managed":
            pid = target.get("id")
            if not isinstance(pid, str) or not pid.strip():
                raise APIError("invalid_target", "Managed target requires a non-empty project id.", status=400)
            api = _resolve_managed_api(server_instance)
            project = api.records.get_project(pid)
            actual_rev = int(project["revision"])
            if expected_rev is not None:
                if isinstance(expected_rev, dict):
                    if set(expected_rev.keys()) != {"project"} or type(expected_rev["project"]) is not int:
                        raise APIError("revision_conflict", "Use the current managed project revision {'project': N}.", status=409)
                    exp_num = expected_rev["project"]
                elif type(expected_rev) is int:
                    exp_num = expected_rev
                else:
                    raise APIError("revision_conflict", "Invalid expected_revision for managed project.", status=409)
                if exp_num != actual_rev:
                    raise APIError(
                        "revision_conflict",
                        "Managed project revision changed; reread before retrying.",
                        status=409,
                        details={"current_revision": {"project": actual_rev}},
                    )
            target_out = {"kind": "managed", "id": pid}
            revision_out = {"project": actual_rev}
            seq_name = str(project.get("sequence") or "")
            tl_obj = project["prepared"]["timeline"]
            settings = dict(project["prepared"].get("settings") or {})
            if not title:
                title = project.get("name") or seq_name or pid
            if not slug:
                slug = project.get("name") or pid
        else:
            from . import project_store
            from .agent_api import projects as agent_projects

            if expected_rev is not None:
                ctx = agent_projects.context(target, expected_rev, "saved")
                target_out = ctx["target"]
                revision_out = ctx["revision"]
                seq_name = str(ctx.get("name") or "")
                tl_obj = ctx["timeline"]
                settings = dict(ctx.get("settings") or {})
                cur = project_store.load_current(target_out["project_id"])
                if not title:
                    title = (
                        (cur.get("title") if isinstance(cur, dict) and cur.get("title") else None)
                        or ((tl_obj.get("story") or {}).get("title") if isinstance(tl_obj, dict) else None)
                        or seq_name
                        or target_out["project_id"]
                    )
            else:
                view = agent_projects.read(target)
                doc = json.loads(view["document_json"])
                target_out = view["target"]
                revision_out = view["revision"]
                seq_name = str(doc.get("sequence") or "")
                tl_obj = doc.get("timeline") or {}
                settings = dict(doc.get("settings") or {})
                if not title:
                    title = doc.get("title") or seq_name or target_out["project_id"]
            if not slug:
                slug = title or seq_name or target_out["project_id"]
    else:
        if "timeline" not in body and "name" not in body:
            raise ValueError("Provide target ({kind: 'native'|'managed', ...}) or timeline + sequence name.")
        seq_name = str(body.get("name") or "").strip()
        tl_obj = body.get("timeline") if body.get("timeline") is not None else '{"version": 1, "prompt": "", "boxes": []}'
        settings = dict(body["settings"]) if isinstance(body.get("settings"), dict) else {}

    from . import nodes as continuity, store

    seq_root = continuity.sequences_root()
    folder = store.sequence_dir(seq_root, seq_name) if seq_name else None
    out_dest: Path | None = None
    if raw_output_path is not None:
        out_dest = _resolve_contained_output_path(raw_output_path, os.path.dirname(os.path.abspath(seq_root)))

    result = export_timeline(
        tl_obj,
        format=fmt,
        include_media=include_media,
        folder=folder,
        settings=settings,
        title=title,
        slug=slug,
        materialize_stacks=True,
        output_path=out_dest,
        return_bytes=want_download,
        return_file_path=want_download,
        temp_dir=seq_root,
        output_fps=output_fps,
        media_path_mode=media_path_mode,
        start_tc_frames=start_tc_frames,
        in_frame=in_frame,
        out_frame=out_frame,
    )
    if target_out is not None:
        result["target"] = target_out
    if revision_out is not None:
        result["revision"] = revision_out
    return result
