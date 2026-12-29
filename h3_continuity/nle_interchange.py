"""Pure-Python NLE timeline interchange exporter: FCPXML 1.11 (.fcpxml) and CMX 3600 EDL (.edl).

Uses only the Python standard library (`xml.etree.ElementTree`, `fractions`, `pathlib`, `urllib.parse`)
with zero `torch`, `av`, or ComfyUI runtime imports so unit tests and Timeline API validation run standalone.
"""

from __future__ import annotations

import math
import os
import re
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import atomic_io, cut_transitions, tracks
from .timing import FPS

INTERCHANGE_FORMATS: dict[str, dict[str, Any]] = {
    "fcpxml": {
        "id": "fcpxml",
        "label": "Final Cut Pro XML (FCPXML 1.11)",
        "extension": ".fcpxml",
        "mime_type": "application/xml",
        "version": "1.11",
        "available": True,
    },
    "edl": {
        "id": "edl",
        "label": "CMX 3600 EDL",
        "extension": ".edl",
        "mime_type": "text/plain",
        "version": "CMX 3600",
        "available": True,
    },
}

_FORMAT_ALIASES: dict[str, str] = {
    "fcpxml": "fcpxml",
    "fcpxml11": "fcpxml",
    "fcpxml_1_11": "fcpxml",
    "fcpxml-1.11": "fcpxml",
    "xml": "fcpxml",
    "edl": "edl",
    "cmx3600": "edl",
    "cmx_3600": "edl",
    "cmx-3600": "edl",
}

_TRANSITION_LABELS: dict[str, str] = {
    "cross_dissolve": "Cross Dissolve",
    "dip_to_black": "Fade to Color",
    "dip_to_white": "Fade to Color",
    "wipe": "Wipe",
}

_TRANSITION_UIDS: dict[str, str] = {
    "cross_dissolve": "FxPlug:4731E73A-8DAC-4113-9A30-AE85B1761265",
    "dip_to_black": "FxPlug:6B58168E-7D65-4347-BD8B-8F00A3588332",
    "dip_to_white": "FxPlug:6B58168E-7D65-4347-BD8B-8F00A3588332",
    "wipe": "FxPlug:23E9C2F1-4D88-4C7A-9F7B-74F195A9C4C0",
}

_REEL_SAFE_RE = re.compile(r"[^A-Z0-9_]+")


def normalize_format(fmt: str | None) -> str:
    """Normalize an interchange format name or alias to `'fcpxml'` or `'edl'`."""
    key = str(fmt or "fcpxml").strip().lower()
    resolved = _FORMAT_ALIASES.get(key)
    if resolved is None:
        raise ValueError(
            f"Unsupported interchange format {fmt!r}; choose 'fcpxml' or 'edl'."
        )
    return resolved


def frame_rate_fraction(fps: float | int | Fraction | None = FPS) -> tuple[int, int]:
    """Return canonical `(frame_num, frame_den)` for one frame duration in FCPXML rational seconds.

    Examples:
        24 -> `(100, 2400)` -> `"100/2400s"`
        48 -> `(100, 4800)` -> `"100/4800s"`
        23.976 -> `(1001, 24000)` -> `"1001/24000s"`
    """
    val = float(FPS if fps is None else fps)
    if not math.isfinite(val) or val <= 0:
        raise ValueError(f"Invalid output fps {fps!r}; must be a positive number.")
    # Standard NTSC drop/non-drop rates
    for ntsc_num in (24000, 30000, 60000):
        if abs(val - (ntsc_num / 1001.0)) < 1e-3:
            return 1001, ntsc_num
    nearest = round(val)
    if abs(val - nearest) < 1e-3 and nearest > 0:
        return 100, nearest * 100
    frac = Fraction(val).limit_denominator(10000)
    return frac.denominator, frac.numerator


def frame_duration_str(fps: float | int | Fraction | None = FPS) -> str:
    """Return FCPXML `frameDuration` string such as `'100/2400s'`."""
    num, den = frame_rate_fraction(fps)
    return f"{num}/{den}s"


def rational_time(frames: int, fps: float | int | Fraction | None = FPS) -> str:
    """Return FCPXML rational time string for `frames` at `fps` (e.g. `'0s'`, `'100/2400s'`, `'4800/2400s'`)."""
    n = int(frames)
    if n == 0:
        return "0s"
    num, den = frame_rate_fraction(fps)
    return f"{n * num}/{den}s"


def rational_seconds(seconds: float, fps: float | int | Fraction | None = FPS) -> str:
    """Quantize `seconds` to the nearest frame at `fps` and format as an FCPXML rational time."""
    rate = float(FPS if fps is None else fps)
    frames = round(float(seconds) * rate)
    return rational_time(frames, fps)


def frames_to_timecode(frames: int, fps: float | int | Fraction | None = FPS) -> str:
    """Format `frames` as CMX 3600 non-drop-frame timecode `HH:MM:SS:FF`."""
    rate = max(1, int(round(float(FPS if fps is None else fps))))
    total = max(0, int(frames))
    ff = total % rate
    total_sec = total // rate
    ss = total_sec % 60
    total_min = total_sec // 60
    mm = total_min % 60
    hh = total_min // 60
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def _scale_frames(timeline_frames: int, out_fps: float) -> int:
    """Convert 24 fps timeline frame count to output fps frame count."""
    if abs(out_fps - float(FPS)) < 1e-3:
        return int(timeline_frames)
    return int(round(int(timeline_frames) * out_fps / float(FPS)))


def _file_uri(path: str, *, media_path_mode: str = "absolute", base_folder: str | None = None) -> str:
    """Convert a local filesystem path into a file:// URI or relative URI."""
    if media_path_mode == "relative" and base_folder:
        try:
            rel = os.path.relpath(path, base_folder)
            return Path(rel).as_posix()
        except ValueError:
            pass
    abs_path = os.path.abspath(path)
    posix = Path(abs_path).as_posix()
    if not posix.startswith("/"):
        posix = "/" + posix
    return "file://" + quote(posix, safe="/:@")


def _reel_name(identifier: str, fallback_index: int) -> str:
    """Derive a valid CMX 3600 8-character uppercase reel name."""
    cleaned = _REEL_SAFE_RE.sub("", str(identifier or "").upper())
    if not cleaned:
        cleaned = f"AX{fallback_index:03d}"
    return cleaned[:8]


def _box_of(entry: dict[str, Any]) -> str | None:
    tl = entry.get("timeline")
    if isinstance(tl, dict) and tl.get("box"):
        return str(tl["box"])
    if entry.get("box"):
        return str(entry["box"])
    return None


def _entry_played_frames(entry: dict[str, Any]) -> int:
    """Total playable frames of a manifest segment or bridge entry at 24 fps."""
    if "frames" in entry and entry["frames"] is not None:
        carried = int(entry.get("context_frames") or 0)
        return max(0, int(entry["frames"]) - carried)
    video = entry.get("video") or {}
    if video.get("frames"):
        return int(video["frames"])
    return 0


def _manifest_entries(manifest: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Return `(segments_by_box_id, bridges_by_before_id)` from a sequence manifest."""
    seg_map: dict[str, dict[str, Any]] = {}
    for idx, entry in enumerate(manifest.get("segments") or ()):
        if not isinstance(entry, dict):
            continue
        bid = _box_of(entry)
        if bid:
            seg_map[bid] = entry
        seg_map[f"__idx_{idx}"] = entry
    bridge_map: dict[str, dict[str, Any]] = {}
    for entry in manifest.get("bridges") or ():
        if not isinstance(entry, dict):
            continue
        bid = entry.get("box") or _box_of(entry)
        if bid:
            bridge_map[str(bid)] = entry
    return seg_map, bridge_map


def _validate_media_file(
    folder: str,
    rel_or_abs: str | None,
    label: str,
    *,
    allow_external: bool = False,
) -> str:
    """Validate that a media path is non-empty, contained in `folder` (unless `allow_external=True` for absolute paths), and exists on disk."""
    if not isinstance(rel_or_abs, str) or not rel_or_abs.strip():
        raise ValueError(f"H3 Interchange: {label} has no media file recorded in the sequence manifest.")
    candidate = rel_or_abs.strip()
    base = os.path.realpath(folder)
    if os.path.isabs(candidate):
        resolved = os.path.realpath(candidate)
    else:
        resolved = os.path.realpath(os.path.join(base, candidate))
    if not (allow_external and os.path.isabs(candidate)):
        try:
            common = os.path.commonpath([base, resolved])
        except ValueError:
            common = ""
        if common != base:
            raise ValueError(
                f"H3 Interchange: {label} media path {candidate!r} escapes the sequence folder."
            )
    if not os.path.isfile(resolved):
        raise ValueError(
            f"H3 Interchange: missing media file for {label}: {resolved}"
        )
    return resolved


def _resolve_dimensions(
    parsed: Any,
    manifest: dict[str, Any],
    width: int | None,
    height: int | None,
) -> tuple[int, int]:
    if width and height:
        return int(width), int(height)
    for seg in manifest.get("segments") or ():
        if not isinstance(seg, dict):
            continue
        video = seg.get("video") or {}
        w = video.get("width") or seg.get("width")
        h = video.get("height") or seg.get("height")
        if w and h:
            return int(w), int(h)
    src = manifest.get("source") or {}
    if src.get("width") and src.get("height"):
        return int(src["width"]), int(src["height"])
    return int(width or 1920), int(height or 1080)


def _resolve_output_fps(
    manifest: dict[str, Any],
    output_fps: float | int | None,
) -> float:
    if output_fps is not None:
        val = float(output_fps)
        if not math.isfinite(val) or val <= 0:
            raise ValueError(f"H3 Interchange: invalid output_fps {output_fps!r}.")
        return val
    found = [
        float((seg.get("video") or {}).get("fps") or FPS)
        for seg in (manifest.get("segments") or ())
        if isinstance(seg, dict) and isinstance(seg.get("video"), dict) and (seg.get("video") or {}).get("fps")
    ]
    return max(found) if found else float(FPS)


def _trim_bounds(parsed: Any, idx: int, base_frames: int) -> tuple[int, int]:
    """Return `(trim_in, visible_frames)` for box `idx`."""
    trim_in_list = getattr(parsed, "trim_in", None) or []
    trim_out_list = getattr(parsed, "trim_out", None) or []
    ti = int(trim_in_list[idx] or 0) if idx < len(trim_in_list) else 0
    to = trim_out_list[idx] if idx < len(trim_out_list) else None
    if to is not None:
        vis = max(1, int(to) - ti)
    else:
        vis = max(1, int(base_frames) - ti)
    return ti, vis


def _active_bridges_list(parsed: Any, active_bridges: set[str] | None) -> list[dict[str, Any]]:
    raw = getattr(parsed, "all_bridges", None)
    if raw is None:
        raw = getattr(parsed, "bridges", None) or []
    result = []
    for br in raw:
        if not isinstance(br, dict) or br.get("bypass") is True:
            continue
        bid = br.get("before")
        if not bid:
            continue
        if active_bridges is not None and bid not in active_bridges:
            continue
        result.append(br)
    return result


def resolve_range_bounds(
    in_frame: Any = None,
    out_frame: Any = None,
) -> tuple[int | None, int | None]:
    """Validate optional half-open `[in_frame, out_frame)` export range bounds."""
    has_in = in_frame is not None and in_frame != ""
    has_out = out_frame is not None and out_frame != ""
    if not has_in and not has_out:
        return None, None
    if has_in != has_out:
        raise ValueError("H3 Interchange: both in_frame and out_frame must be provided together for range export.")

    def _parse_bound(val: Any, field_name: str) -> int:
        if isinstance(val, bool):
            raise ValueError(f"H3 Interchange: {field_name} must be an integer.")
        if isinstance(val, int):
            return val
        if isinstance(val, str):
            try:
                return int(val.strip())
            except ValueError:
                pass
        raise ValueError(f"H3 Interchange: {field_name} must be an integer.")

    resolved_in = _parse_bound(in_frame, "in_frame")
    resolved_out = _parse_bound(out_frame, "out_frame")
    if resolved_in < 0:
        raise ValueError(f"H3 Interchange: in_frame must be >= 0, got {resolved_in}.")
    if resolved_out <= resolved_in:
        raise ValueError(
            f"H3 Interchange: out_frame ({resolved_out}) must be greater than in_frame ({resolved_in})."
        )
    return resolved_in, resolved_out


def _collect_interchange_model(
    folder: str,
    name: str,
    parsed: Any,
    manifest: dict[str, Any],
    *,
    output_fps: float | int | None = None,
    width: int | None = None,
    height: int | None = None,
    active_bridges: set[str] | None = None,
    soundtrack_clips: list[dict[str, Any]] | None = None,
    stems: list[dict[str, Any]] | None = None,
    media_path_mode: str = "absolute",
    in_frame: int | None = None,
    out_frame: int | None = None,
) -> dict[str, Any]:
    """Build a validated, format-independent interchange model from `parsed` + `manifest`."""
    resolved_in, resolved_out = resolve_range_bounds(in_frame, out_frame)
    has_range = resolved_in is not None and resolved_out is not None
    boxes = list(getattr(parsed, "boxes", None) or ())
    if not boxes:
        raise ValueError("H3 Interchange: timeline has no clips to export.")

    out_fps = _resolve_output_fps(manifest, output_fps)
    out_w, out_h = _resolve_dimensions(parsed, manifest, width, height)
    seg_map, bridge_map = _manifest_entries(manifest)
    active_brs = _active_bridges_list(parsed, active_bridges)
    br_by_before = {br["before"]: br for br in active_brs}
    tr_by_box = cut_transitions.by_before(getattr(parsed, "cut_transitions", None))

    assets: dict[str, dict[str, Any]] = {}
    asset_order: list[str] = []

    def register_asset(
        key: str,
        media_path: str,
        display_name: str,
        duration_tl_frames: int,
        *,
        has_video: bool = True,
        has_audio: bool = True,
        audio_sample_rate: int | None = 48000,
        audio_channels: int = 2,
    ) -> str:
        if key in assets:
            return assets[key]["id"]
        asset_id = f"r{len(asset_order) + 2}"  # r1 is reserved for <format>
        assets[key] = {
            "id": asset_id,
            "name": display_name,
            "path": media_path,
            "src": _file_uri(media_path, media_path_mode=media_path_mode, base_folder=folder),
            "duration_frames": max(1, _scale_frames(duration_tl_frames, out_fps)),
            "has_video": has_video,
            "has_audio": has_audio,
            "audio_sample_rate": int(audio_sample_rate or 48000),
            "audio_channels": int(audio_channels or 2),
        }
        asset_order.append(key)
        return asset_id

    # Validate and register clip assets for every box
    box_assets: dict[str, dict[str, Any]] = {}
    for idx, box in enumerate(boxes):
        entry = seg_map.get(box.id) or seg_map.get(f"__idx_{idx}")
        if not entry or not isinstance(entry.get("video"), dict):
            raise ValueError(
                f"H3 Interchange: clip {box.id!r} (box {idx + 1}) has no rendered video in the sequence manifest."
            )
        media_path = _validate_media_file(folder, entry["video"].get("file"), f"clip {box.id!r}")
        played = _entry_played_frames(entry) or int(getattr(box, "frames", 0) or 0)
        ti, vis = _trim_bounds(parsed, idx, int(getattr(box, "frames", played) or played))
        full_src_frames = max(played, ti + vis)
        has_audio = bool(entry.get("audio_sample_rate"))
        clip_name = getattr(box, "name", None) or getattr(box, "label", None) or f"Clip {idx + 1} ({box.id})"
        aid = register_asset(
            f"clip:{box.id}",
            media_path,
            clip_name,
            full_src_frames,
            has_video=True,
            has_audio=has_audio,
            audio_sample_rate=entry.get("audio_sample_rate") or 48000,
        )
        box_assets[box.id] = {
            "asset_id": aid,
            "name": clip_name,
            "path": media_path,
            "trim_in": ti,
            "visible_frames": vis,
            "source_frames": full_src_frames,
            "has_audio": has_audio,
            "index": idx,
        }

    # Validate and register active bridge assets
    is_multitrack = getattr(parsed, "tracks", None) is not None
    mt_doc = tracks.document(parsed) if is_multitrack else None
    box_index_by_id = {b.id: idx for idx, b in enumerate(boxes)}
    bridge_assets: dict[str, dict[str, Any]] = {}
    for br in active_brs:
        bid = br["before"]
        b_mode = br.get("mode", "insert")
        is_zero_time = b_mode in ("edit", "replace")
        # Zero-time edit/replace bridges require a preceding clip on the same track
        if is_zero_time:
            if is_multitrack:
                if bid not in parsed.placements or tracks.predecessor(mt_doc, bid) is None:
                    continue
            else:
                if box_index_by_id.get(bid, 0) <= 0:
                    continue
        b_entry = bridge_map.get(bid)
        if not b_entry or not isinstance(b_entry.get("video"), dict):
            raise ValueError(
                f"H3 Interchange: active bridge before clip {bid!r} has no rendered video in the sequence manifest."
            )
        b_path = _validate_media_file(folder, b_entry["video"].get("file"), f"bridge before {bid!r}")
        if is_zero_time:
            b_frames = int(br.get("left") or 0) + int(br.get("right") or 0)
            if b_frames <= 0:
                b_frames = int(br.get("frames") or _entry_played_frames(b_entry) or 1)
        else:
            b_frames = int(br.get("frames") or _entry_played_frames(b_entry) or 1)
        b_name = f"Bridge -> {bid}"
        b_has_audio = bool(b_entry.get("audio_sample_rate"))
        aid = register_asset(
            f"bridge:{bid}",
            b_path,
            b_name,
            b_frames,
            has_video=True,
            has_audio=b_has_audio,
            audio_sample_rate=b_entry.get("audio_sample_rate") or 48000,
        )
        bridge_assets[bid] = {
            "asset_id": aid,
            "name": b_name,
            "path": b_path,
            "frames": b_frames,
            "mode": b_mode,
            "left": int(br.get("left") or 0),
            "right": int(br.get("right") or 0),
            "audio_mode": br.get("audio_mode", "keep_original"),
            "has_audio": b_has_audio,
        }

    spine_items: list[dict[str, Any]] = []
    connected_video: list[dict[str, Any]] = []
    transitions_out: list[dict[str, Any]] = []
    overlap_switches_out: list[dict[str, Any]] = []

    if not is_multitrack:
        # Single-track sequential timeline
        cursor = 0
        # Precompute zero-time edit/replace bridge trims on adjacent boxes
        edit_right_trim: dict[str, int] = {}
        edit_left_trim: dict[str, int] = {}
        for idx, box in enumerate(boxes):
            br_info = bridge_assets.get(box.id)
            if br_info and br_info["mode"] in ("edit", "replace") and idx > 0:
                prev_id = boxes[idx - 1].id
                edit_right_trim[prev_id] = br_info["left"]
                edit_left_trim[box.id] = br_info["right"]

        for idx, box in enumerate(boxes):
            ba = box_assets[box.id]
            br_info = bridge_assets.get(box.id)
            # Active visual or audio cut transition before this box
            tr = tr_by_box.get(box.id)
            if br_info and br_info["mode"] in ("insert", "flf2va"):
                dur_tl = br_info["frames"]
                spine_items.append({
                    "kind": "bridge",
                    "id": f"bridge:{box.id}",
                    "box_id": box.id,
                    "asset_id": br_info["asset_id"],
                    "name": br_info["name"],
                    "path": br_info["path"],
                    "timeline_start": cursor,
                    "duration": dur_tl,
                    "source_start": 0,
                    "source_frames": br_info["frames"],
                    "has_audio": br_info["has_audio"],
                    "lane": 0,
                    "audio_offset_in": 0,
                    "audio_offset_out": 0,
                    "audio_crossfade": 0,
                })
                cursor += dur_tl
            elif br_info and br_info["mode"] in ("edit", "replace") and idx > 0:
                dur_tl = br_info["frames"]
                spine_items.append({
                    "kind": "bridge",
                    "id": f"bridge:{box.id}",
                    "box_id": box.id,
                    "asset_id": br_info["asset_id"],
                    "name": br_info["name"],
                    "path": br_info["path"],
                    "timeline_start": cursor,
                    "duration": dur_tl,
                    "source_start": 0,
                    "source_frames": br_info["frames"],
                    "has_audio": br_info["has_audio"],
                    "lane": 0,
                    "audio_offset_in": 0,
                    "audio_offset_out": 0,
                    "audio_crossfade": 0,
                })
                cursor += dur_tl

            src_start = ba["trim_in"] + edit_left_trim.get(box.id, 0)
            dur_tl = max(1, ba["visible_frames"] - edit_left_trim.get(box.id, 0) - edit_right_trim.get(box.id, 0))
            item = {
                "kind": "clip",
                "id": box.id,
                "box_id": box.id,
                "asset_id": ba["asset_id"],
                "name": ba["name"],
                "path": ba["path"],
                "timeline_start": cursor,
                "duration": dur_tl,
                "source_start": src_start,
                "source_frames": ba["source_frames"],
                "has_audio": ba["has_audio"],
                "lane": 0,
                "audio_offset_in": 0,
                "audio_offset_out": 0,
                "audio_crossfade": 0,
            }
            if tr is not None and spine_items and spine_items[-1]["kind"] == "clip":
                prev_item = spine_items[-1]
                if cut_transitions.is_visual_active(tr):
                    left, right = cut_transitions.transition_span(
                        int(tr["frames"]), prev_item["duration"], dur_tl
                    )
                    if left + right > 0:
                        transitions_out.append({
                            "before": box.id,
                            "after_index": len(spine_items) - 1,
                            "type": tr["type"],
                            "direction": tr.get("direction", "left"),
                            "frames": left + right,
                            "left": left,
                            "right": right,
                            "timeline_offset": cursor - left,
                        })
                if cut_transitions.is_audio_active(tr):
                    ao = int(tr.get("audio_offset") or 0)
                    axf = int(tr.get("audio_crossfade") or 0)
                    # Negative audio_offset = J-cut (incoming B audio enters early)
                    # Positive audio_offset = L-cut (outgoing A audio extends into B)
                    prev_item["audio_offset_out"] = ao
                    item["audio_offset_in"] = ao
                    item["audio_crossfade"] = axf
            spine_items.append(item)
            cursor += dur_tl
        total_tl_frames = cursor
    else:
        # Multi-track timeline
        doc = mt_doc
        spans = tracks.output_spans(doc)
        video_tracks = [t for t in parsed.tracks if t.get("type") == "video"]
        if not video_tracks:
            raise ValueError("H3 Interchange: multi-track timeline has no video tracks.")
        track_lane = {t["id"]: idx for idx, t in enumerate(video_tracks)}
        primary_track_id = video_tracks[0]["id"]

        # Helper to map timeline frame -> output frame (accounting for inserted bridges)
        def tl_to_out(frame: int) -> int:
            return tracks.output_frame(doc, frame)

        # Precompute zero-time edit/replace bridge trims and windows per track
        mt_edit_left_trim: dict[str, int] = {}
        mt_edit_right_trim: dict[str, int] = {}
        mt_zero_time_bridges: list[dict[str, Any]] = []
        for bid, br_info in bridge_assets.items():
            if br_info["mode"] not in ("edit", "replace"):
                continue
            after_p = parsed.placements.get(bid)
            prev_id = tracks.predecessor(doc, bid) if after_p is not None else None
            if after_p is None or prev_id is None:
                continue
            cut = after_p["start"]
            left_n = br_info["left"]
            right_n = br_info["right"]
            mt_edit_right_trim[prev_id] = left_n
            mt_edit_left_trim[bid] = right_n
            mt_zero_time_bridges.append({
                "bid": bid,
                "track": after_p["track"],
                "start": cut - left_n,
                "end": cut + right_n,
                "info": br_info,
            })

        # Build primary spine items (track 0 clips + inserted & zero-time bridges + gaps)
        primary_placements = sorted(
            (p for p in parsed.placements.values() if p["track"] == primary_track_id),
            key=lambda p: p["start"],
        )
        primary_zero_bridges = sorted(
            (zb for zb in mt_zero_time_bridges if zb["track"] == primary_track_id),
            key=lambda zb: zb["start"],
        )
        # Collect primary events in output-clock order
        raw_primary: list[dict[str, Any]] = []
        for span in spans:
            if span["bridgeId"]:
                bid = span["bridgeId"]
                br_info = bridge_assets.get(bid)
                if br_info is not None:
                    raw_primary.append({
                        "kind": "bridge",
                        "id": f"bridge:{bid}",
                        "box_id": bid,
                        "asset_id": br_info["asset_id"],
                        "name": br_info["name"],
                        "path": br_info["path"],
                        "timeline_start": span["outputStart"],
                        "duration": span["outputEnd"] - span["outputStart"],
                        "source_start": 0,
                        "source_frames": br_info["frames"],
                        "has_audio": br_info["has_audio"],
                        "lane": 0,
                        "audio_offset_in": 0,
                        "audio_offset_out": 0,
                        "audio_crossfade": 0,
                    })
                continue
            for p in primary_placements:
                eff_start = p["start"] + mt_edit_left_trim.get(p["id"], 0)
                eff_end = p["end"] - mt_edit_right_trim.get(p["id"], 0)
                seg_start = max(eff_start, span["start"])
                seg_end = min(eff_end, span["end"])
                if seg_end <= seg_start:
                    continue
                ba = box_assets[p["id"]]
                out_s = span["outputStart"] + (seg_start - span["start"])
                dur_tl = seg_end - seg_start
                raw_primary.append({
                    "kind": "clip",
                    "id": p["id"],
                    "box_id": p["id"],
                    "asset_id": ba["asset_id"],
                    "name": ba["name"],
                    "path": ba["path"],
                    "timeline_start": out_s,
                    "duration": dur_tl,
                    "source_start": ba["trim_in"] + (seg_start - p["start"]),
                    "source_frames": ba["source_frames"],
                    "has_audio": ba["has_audio"],
                    "lane": 0,
                    "audio_offset_in": 0,
                    "audio_offset_out": 0,
                    "audio_crossfade": 0,
                })
            for zb in primary_zero_bridges:
                seg_start = max(zb["start"], span["start"])
                seg_end = min(zb["end"], span["end"])
                if seg_end <= seg_start:
                    continue
                br_info = zb["info"]
                bid = zb["bid"]
                out_s = span["outputStart"] + (seg_start - span["start"])
                dur_tl = seg_end - seg_start
                raw_primary.append({
                    "kind": "bridge",
                    "id": f"bridge:{bid}",
                    "box_id": bid,
                    "asset_id": br_info["asset_id"],
                    "name": br_info["name"],
                    "path": br_info["path"],
                    "timeline_start": out_s,
                    "duration": dur_tl,
                    "source_start": seg_start - zb["start"],
                    "source_frames": br_info["frames"],
                    "has_audio": br_info["has_audio"],
                    "lane": 0,
                    "audio_offset_in": 0,
                    "audio_offset_out": 0,
                    "audio_crossfade": 0,
                })

        total_tl_frames = spans[-1]["outputEnd"] if spans else 0
        raw_primary.sort(key=lambda r: r["timeline_start"])

        # Fill gaps on primary spine so spine is contiguous from 0 to total_tl_frames
        cursor = 0
        for row in raw_primary:
            if row["timeline_start"] > cursor:
                spine_items.append({
                    "kind": "gap",
                    "id": f"gap_{cursor}",
                    "name": "Gap",
                    "timeline_start": cursor,
                    "duration": row["timeline_start"] - cursor,
                    "source_start": 0,
                    "lane": 0,
                })
                cursor = row["timeline_start"]
            # Check same-track cut transition from immediately preceding spine clip
            if (
                row["kind"] == "clip"
                and spine_items
                and spine_items[-1]["kind"] == "clip"
                and spine_items[-1]["timeline_start"] + spine_items[-1]["duration"] == row["timeline_start"]
            ):
                tr = tr_by_box.get(row["box_id"])
                if tr is not None:
                    prev_item = spine_items[-1]
                    if cut_transitions.is_visual_active(tr):
                        left, right = cut_transitions.transition_span(
                            int(tr["frames"]), prev_item["duration"], row["duration"]
                        )
                        if left + right > 0:
                            transitions_out.append({
                                "before": row["box_id"],
                                "after_index": len(spine_items) - 1,
                                "type": tr["type"],
                                "direction": tr.get("direction", "left"),
                                "frames": left + right,
                                "left": left,
                                "right": right,
                                "timeline_offset": row["timeline_start"] - left,
                            })
                    if cut_transitions.is_audio_active(tr):
                        ao = int(tr.get("audio_offset") or 0)
                        axf = int(tr.get("audio_crossfade") or 0)
                        prev_item["audio_offset_out"] = ao
                        row["audio_offset_in"] = ao
                        row["audio_crossfade"] = axf
            spine_items.append(row)
            cursor = row["timeline_start"] + row["duration"]

        if total_tl_frames > cursor:
            spine_items.append({
                "kind": "gap",
                "id": f"gap_{cursor}",
                "name": "Gap",
                "timeline_start": cursor,
                "duration": total_tl_frames - cursor,
                "source_start": 0,
                "lane": 0,
            })

        # Connected clips on higher video tracks (lane >= 1)
        for p in sorted(parsed.placements.values(), key=lambda x: (track_lane.get(x["track"], 0), x["start"])):
            lane = track_lane.get(p["track"], 0)
            if lane == 0:
                continue
            eff_start = p["start"] + mt_edit_left_trim.get(p["id"], 0)
            eff_end = p["end"] - mt_edit_right_trim.get(p["id"], 0)
            if eff_end <= eff_start:
                continue
            ba = box_assets[p["id"]]
            out_s = tl_to_out(eff_start)
            dur_tl = eff_end - eff_start
            connected_video.append({
                "kind": "clip",
                "id": p["id"],
                "box_id": p["id"],
                "asset_id": ba["asset_id"],
                "name": ba["name"],
                "path": ba["path"],
                "timeline_start": out_s,
                "duration": dur_tl,
                "source_start": ba["trim_in"] + (eff_start - p["start"]),
                "source_frames": ba["source_frames"],
                "has_audio": ba["has_audio"],
                "lane": lane,
                "track_id": p["track"],
            })
        for zb in sorted(mt_zero_time_bridges, key=lambda x: (track_lane.get(x["track"], 0), x["start"])):
            lane = track_lane.get(zb["track"], 0)
            if lane == 0 or zb["end"] <= zb["start"]:
                continue
            br_info = zb["info"]
            bid = zb["bid"]
            connected_video.append({
                "kind": "bridge",
                "id": f"bridge:{bid}",
                "box_id": bid,
                "asset_id": br_info["asset_id"],
                "name": br_info["name"],
                "path": br_info["path"],
                "timeline_start": tl_to_out(zb["start"]),
                "duration": zb["end"] - zb["start"],
                "source_start": 0,
                "source_frames": br_info["frames"],
                "has_audio": br_info["has_audio"],
                "lane": lane,
                "track_id": zb["track"],
            })
        connected_video.sort(key=lambda x: (x["lane"], x["timeline_start"]))

        # Overlap switches metadata
        for sw in getattr(parsed, "overlap_switches", None) or ():
            if not isinstance(sw, dict):
                continue
            out_at = tl_to_out(int(sw["at"]))
            overlap_switches_out.append({
                "id": sw.get("id", ""),
                "from": sw["from"],
                "to": sw["to"],
                "at": out_at,
                "fade": int(sw.get("fade") or 0),
                "sound": sw.get("sound", "screen"),
            })

    # Soundtrack audio clips and optional stems on negative audio lanes
    connected_audio: list[dict[str, Any]] = []
    audio_lane_cursor = -1

    # Explicit soundtrack clips passed by caller (already resolved to file paths)
    for sc in soundtrack_clips or ():
        sc_path = sc.get("path")
        if not sc_path:
            continue
        resolved_sc = _validate_media_file(
            folder, sc_path, f"soundtrack slot {sc.get('slot', 'audio')!r}", allow_external=True
        )
        sc_start_sec = float(sc.get("start") or 0.0)
        sc_src_start_sec = float(sc.get("source_start") or 0.0)
        sc_dur_sec = float(sc.get("duration") or (total_tl_frames / float(FPS)))
        sc_start_frames = max(0, round(sc_start_sec * float(FPS)))
        sc_src_frames = max(0, round(sc_src_start_sec * float(FPS)))
        sc_dur_frames = max(1, round(sc_dur_sec * float(FPS)))
        slot_name = str(sc.get("slot") or f"audio{abs(audio_lane_cursor)}")
        aid = register_asset(
            f"soundtrack:{slot_name}:{resolved_sc}",
            resolved_sc,
            f"Soundtrack ({slot_name})",
            sc_src_frames + sc_dur_frames,
            has_video=False,
            has_audio=True,
            audio_sample_rate=int(sc.get("sample_rate") or 48000),
        )
        connected_audio.append({
            "asset_id": aid,
            "name": f"Soundtrack ({slot_name})",
            "role": str(sc.get("role") or "music"),
            "lane": audio_lane_cursor,
            "timeline_start": sc_start_frames,
            "source_start": sc_src_frames,
            "duration": sc_dur_frames,
            "path": resolved_sc,
        })
        audio_lane_cursor -= 1

    markers_out: list[dict[str, Any]] = []
    for mk in getattr(parsed, "markers", None) or ():
        if not isinstance(mk, dict):
            continue
        frame = mk.get("frame")
        if type(frame) is not int or frame < 0:
            continue
        entry: dict[str, Any] = {
            "id": str(mk.get("id") or ""),
            "frame": frame,
            "label": str(mk.get("label") or ""),
            "color": str(mk.get("color") or "#4EA1F3"),
        }
        notes = str(mk.get("notes") or "").strip()
        if notes:
            entry["notes"] = notes
        markers_out.append(entry)
    markers_out.sort(key=lambda item: item["frame"])

    if has_range:
        assert resolved_in is not None and resolved_out is not None
        if resolved_out > total_tl_frames:
            raise ValueError(
                f"H3 Interchange: export range out_frame ({resolved_out}) exceeds timeline length ({total_tl_frames} frames)."
            )

        # 1. Project primary spine (clips, bridges, gaps) onto [resolved_in, resolved_out)
        sliced_spine: list[dict[str, Any]] = []
        old_to_new_idx: dict[int, int] = {}
        item_trim_info: dict[int, tuple[int, int]] = {}
        for old_idx, item in enumerate(spine_items):
            item_start = item["timeline_start"]
            item_end = item_start + item["duration"]
            lo = max(resolved_in, item_start)
            hi = min(resolved_out, item_end)
            if hi <= lo:
                continue
            lead_trim = lo - item_start
            trail_trim = item_end - hi
            new_item = dict(item)
            new_item["timeline_start"] = lo - resolved_in
            new_item["duration"] = hi - lo
            if new_item["kind"] != "gap":
                new_item["source_start"] = item.get("source_start", 0) + lead_trim
                if lead_trim > 0:
                    new_item["audio_offset_in"] = 0
                    new_item["audio_crossfade"] = 0
                if trail_trim > 0:
                    new_item["audio_offset_out"] = 0
            old_to_new_idx[old_idx] = len(sliced_spine)
            item_trim_info[old_idx] = (lead_trim, trail_trim)
            sliced_spine.append(new_item)

        # Clear J/L audio offsets whose neighbor clip across the cut was dropped
        for old_idx, new_idx in old_to_new_idx.items():
            cur = sliced_spine[new_idx]
            if cur["kind"] == "gap":
                continue
            if (old_idx - 1) not in old_to_new_idx:
                cur["audio_offset_in"] = 0
                cur["audio_crossfade"] = 0
            if (old_idx + 1) not in old_to_new_idx:
                cur["audio_offset_out"] = 0

        # 2. Filter and clamp visual cut transitions to surviving internal cuts
        sliced_transitions: list[dict[str, Any]] = []
        for tr in transitions_out:
            old_after = tr["after_index"]
            old_next = old_after + 1
            if old_after not in old_to_new_idx or old_next not in old_to_new_idx:
                continue
            new_after = old_to_new_idx[old_after]
            new_next = old_to_new_idx[old_next]
            if new_next != new_after + 1:
                continue
            cut_frame = spine_items[old_after]["timeline_start"] + spine_items[old_after]["duration"]
            if not (resolved_in < cut_frame < resolved_out):
                continue
            prev_item = sliced_spine[new_after]
            next_item = sliced_spine[new_next]
            left, right = cut_transitions.transition_span(
                int(tr["frames"]), prev_item["duration"], next_item["duration"]
            )
            if left + right <= 0:
                continue
            sliced_transitions.append({
                **tr,
                "after_index": new_after,
                "frames": left + right,
                "left": left,
                "right": right,
                "timeline_offset": next_item["timeline_start"] - left,
            })

        # 3. Project connected video clips onto [resolved_in, resolved_out)
        sliced_connected_video: list[dict[str, Any]] = []
        for vc in connected_video:
            vc_start = vc["timeline_start"]
            vc_end = vc_start + vc["duration"]
            lo = max(resolved_in, vc_start)
            hi = min(resolved_out, vc_end)
            if hi <= lo:
                continue
            new_vc = dict(vc)
            new_vc["timeline_start"] = lo - resolved_in
            new_vc["duration"] = hi - lo
            new_vc["source_start"] = vc.get("source_start", 0) + (lo - vc_start)
            sliced_connected_video.append(new_vc)

        # 4. Project soundtrack audio clips onto [resolved_in, resolved_out)
        sliced_connected_audio: list[dict[str, Any]] = []
        for ac in connected_audio:
            ac_start = ac["timeline_start"]
            ac_end = ac_start + ac["duration"]
            lo = max(resolved_in, ac_start)
            hi = min(resolved_out, ac_end)
            if hi <= lo:
                continue
            new_ac = dict(ac)
            new_ac["timeline_start"] = lo - resolved_in
            new_ac["duration"] = hi - lo
            new_ac["source_start"] = ac.get("source_start", 0) + (lo - ac_start)
            sliced_connected_audio.append(new_ac)

        # 5. Filter and rebase overlap switches
        surviving_box_ids = {
            item["box_id"]
            for item in (*sliced_spine, *sliced_connected_video)
            if item.get("box_id")
        }
        sliced_switches: list[dict[str, Any]] = []
        for sw in overlap_switches_out:
            if resolved_in <= sw["at"] < resolved_out and sw["to"] in surviving_box_ids:
                sliced_switches.append({**sw, "at": sw["at"] - resolved_in})

        # 6. Filter and rebase user markers
        sliced_markers: list[dict[str, Any]] = [
            {**mk, "frame": mk["frame"] - resolved_in}
            for mk in markers_out
            if resolved_in <= mk["frame"] < resolved_out
        ]

        spine_items = sliced_spine
        transitions_out = sliced_transitions
        connected_video = sliced_connected_video
        connected_audio = sliced_connected_audio
        overlap_switches_out = sliced_switches
        markers_out = sliced_markers
        total_tl_frames = resolved_out - resolved_in

    # Optional exported stems (already sliced to the active range when range export is used)
    for st in stems or ():
        st_path = st.get("path") or (os.path.join(folder, st["file"]) if st.get("file") else None)
        if not st_path:
            continue
        resolved_st = _validate_media_file(folder, st_path, f"audio stem {st.get('role', 'mix')!r}")
        role = str(st.get("role") or "dialogue")
        fcpxml_role = "dialogue" if role == "generated" else ("music" if role.startswith("audio") else "effects")
        aid = register_asset(
            f"stem:{role}:{resolved_st}",
            resolved_st,
            f"Stem ({role})",
            max(1, total_tl_frames),
            has_video=False,
            has_audio=True,
            audio_sample_rate=int(st.get("sample_rate") or 48000),
            audio_channels=int(st.get("channels") or 2),
        )
        connected_audio.append({
            "asset_id": aid,
            "name": f"Stem ({role})",
            "role": fcpxml_role,
            "lane": audio_lane_cursor,
            "timeline_start": 0,
            "source_start": 0,
            "duration": max(1, total_tl_frames),
            "path": resolved_st,
        })
        audio_lane_cursor -= 1

    emitted_assets = [assets[k] for k in asset_order]
    if has_range:
        used_asset_ids = {
            item["asset_id"]
            for item in (*spine_items, *connected_video, *connected_audio)
            if item.get("asset_id")
        }
        emitted_assets = [a for a in emitted_assets if a["id"] in used_asset_ids]

    return {
        "name": name or "H3 Timeline",
        "fps": out_fps,
        "width": out_w,
        "height": out_h,
        "total_tl_frames": total_tl_frames,
        "in_frame": resolved_in,
        "out_frame": resolved_out,
        "assets": emitted_assets,
        "spine": spine_items,
        "connected_video": connected_video,
        "connected_audio": connected_audio,
        "transitions": transitions_out,
        "overlap_switches": overlap_switches_out,
        "markers": markers_out,
        "track_count": (
            len([t for t in getattr(parsed, "tracks", None) or () if t.get("type") == "video"])
            if is_multitrack
            else 1
        ),
    }


_RESOLVE_MARKER_COLORS: tuple[tuple[str, tuple[int, int, int]], ...] = (
    ("ResolveColorBlue", (0x4E, 0xA1, 0xF3)),
    ("ResolveColorCyan", (0x4F, 0xD1, 0xC5)),
    ("ResolveColorGreen", (0x52, 0xC4, 0x8A)),
    ("ResolveColorYellow", (0xF0, 0xC6, 0x74)),
    ("ResolveColorRed", (0xE0, 0x60, 0x5A)),
    ("ResolveColorPink", (0xE8, 0x79, 0xA8)),
    ("ResolveColorPurple", (0xA7, 0x8B, 0xFA)),
    ("ResolveColorSand", (0xE5, 0xA9, 0x7C)),
)


def _resolve_marker_color(hex_color: str | None) -> str:
    """Map a hex color string to the nearest DaVinci Resolve EDL marker color name."""
    raw = str(hex_color or "").strip().lstrip("#")
    if len(raw) == 3 and all(c in "0123456789abcdefABCDEF" for c in raw):
        raw = "".join(c * 2 for c in raw)
    if len(raw) != 6 or not all(c in "0123456789abcdefABCDEF" for c in raw):
        return "ResolveColorBlue"
    r, g, b = int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
    best_name = "ResolveColorBlue"
    best_dist = float("inf")
    for name, (cr, cg, cb) in _RESOLVE_MARKER_COLORS:
        dist = (r - cr) ** 2 + (g - cg) ** 2 + (b - cb) ** 2
        if dist < best_dist:
            best_dist = dist
            best_name = name
    return best_name


def _edl_marker_label(marker: dict[str, Any]) -> str:
    raw = str(marker.get("label") or "").strip() or str(marker.get("id") or "").strip() or "Marker"
    return re.sub(r"[\r\n]+", " ", raw).replace("|", "/").strip() or "Marker"


def _edl_marker_comment(marker: dict[str, Any]) -> str:
    """Format a single-line DaVinci Resolve-compatible CMX 3600 EDL marker comment."""
    color = _resolve_marker_color(marker.get("color"))
    label = _edl_marker_label(marker)
    notes = re.sub(r"[\r\n]+", " ", str(marker.get("notes") or "")).replace("|", "/").strip()
    if notes:
        return f"* {notes} |C:{color} |M:{label} |D:1"
    return f"* |C:{color} |M:{label} |D:1"


def _edl_timestamped_marker_comment(marker: dict[str, Any], tc: str) -> str:
    """Format an explicit timestamped CMX 3600 comment for mid-clip or colliding markers."""
    color = _resolve_marker_color(marker.get("color"))
    label = _edl_marker_label(marker)
    notes = re.sub(r"[\r\n]+", " ", str(marker.get("notes") or "")).replace("|", "/").strip()
    if notes:
        return f"* COMMENT: MARKER {tc} [{color}] {label} — {notes}"
    return f"* COMMENT: MARKER {tc} [{color}] {label}"


def _find_anchor_index(spine: list[dict[str, Any]], timeline_start: int) -> int:
    """Find the spine element index covering `timeline_start` (clamped to valid spine indices)."""
    for idx, item in enumerate(spine):
        start = item["timeline_start"]
        end = start + item["duration"]
        if start <= timeline_start < end:
            return idx
    return max(0, len(spine) - 1)


def build_fcpxml(
    folder: str,
    name: str,
    parsed: Any,
    manifest: dict[str, Any],
    *,
    output_fps: float | int | None = None,
    width: int | None = None,
    height: int | None = None,
    active_bridges: set[str] | None = None,
    soundtrack_clips: list[dict[str, Any]] | None = None,
    stems: list[dict[str, Any]] | None = None,
    media_path_mode: str = "absolute",
    in_frame: int | None = None,
    out_frame: int | None = None,
) -> tuple[str, dict[str, Any]]:
    """Generate an FCPXML 1.11 document string and summary stats."""
    model = _collect_interchange_model(
        folder,
        name,
        parsed,
        manifest,
        output_fps=output_fps,
        width=width,
        height=height,
        active_bridges=active_bridges,
        soundtrack_clips=soundtrack_clips,
        stems=stems,
        media_path_mode=media_path_mode,
        in_frame=in_frame,
        out_frame=out_frame,
    )
    fps = model["fps"]
    fmt_id = "r1"
    f_dur = frame_duration_str(fps)

    root = ET.Element("fcpxml", {"version": "1.11"})
    resources = ET.SubElement(root, "resources")
    ET.SubElement(
        resources,
        "format",
        {
            "id": fmt_id,
            "name": f"FFVideoFormat{model['height']}p{int(round(fps))}",
            "frameDuration": f_dur,
            "width": str(model["width"]),
            "height": str(model["height"]),
        },
    )
    for asset in model["assets"]:
        attrs = {
            "id": asset["id"],
            "name": asset["name"],
            "start": "0s",
            "duration": rational_time(asset["duration_frames"], fps),
            "hasVideo": "1" if asset["has_video"] else "0",
            "hasAudio": "1" if asset["has_audio"] else "0",
        }
        if asset["has_video"]:
            attrs["format"] = fmt_id
        if asset["has_audio"]:
            attrs["audioSources"] = "1"
            attrs["audioChannels"] = str(asset["audio_channels"])
            attrs["audioRate"] = str(asset["audio_sample_rate"])
        asset_el = ET.SubElement(resources, "asset", attrs)
        ET.SubElement(asset_el, "media-rep", {"kind": "original-media", "src": asset["src"]})

    library = ET.SubElement(root, "library")
    event = ET.SubElement(library, "event", {"name": model["name"]})
    project = ET.SubElement(event, "project", {"name": model["name"]})
    total_out_frames = _scale_frames(model["total_tl_frames"], fps)
    sequence = ET.SubElement(
        project,
        "sequence",
        {
            "format": fmt_id,
            "duration": rational_time(total_out_frames, fps),
            "tcStart": "0s",
            "tcFormat": "NDF",
            "audioLayout": "stereo",
            "audioRate": "48k",
        },
    )
    spine = ET.SubElement(sequence, "spine")

    # Index transitions by the spine item they follow
    tr_after: dict[int, dict[str, Any]] = {
        tr["after_index"]: tr for tr in model["transitions"]
    }
    # Index connected video & audio clips by their anchor spine element
    connected_by_anchor: dict[int, list[tuple[str, dict[str, Any]]]] = {}
    for vc in model["connected_video"]:
        aidx = _find_anchor_index(model["spine"], vc["timeline_start"])
        connected_by_anchor.setdefault(aidx, []).append(("video", vc))
    for ac in model["connected_audio"]:
        aidx = _find_anchor_index(model["spine"], ac["timeline_start"])
        connected_by_anchor.setdefault(aidx, []).append(("audio", ac))

    # Index overlap switches by `to` clip id (or `from` if `to` is on spine)
    switches_by_clip: dict[str, list[dict[str, Any]]] = {}
    for sw in model["overlap_switches"]:
        switches_by_clip.setdefault(sw["to"], []).append(sw)

    # Index user timeline markers by covering spine element (clamping past-end frames to final spine element)
    markers_by_anchor: dict[int, list[dict[str, Any]]] = {}
    if model["spine"]:
        for mk in model["markers"]:
            aidx = _find_anchor_index(model["spine"], mk["frame"])
            markers_by_anchor.setdefault(aidx, []).append(mk)

    emitted_markers = 0
    for idx, item in enumerate(model["spine"]):
        out_offset = _scale_frames(item["timeline_start"], fps)
        out_dur = _scale_frames(item["duration"], fps)
        out_src_start = _scale_frames(item.get("source_start", 0), fps)

        if item["kind"] == "gap":
            el = ET.SubElement(
                spine,
                "gap",
                {
                    "name": item["name"],
                    "offset": rational_time(out_offset, fps),
                    "start": "0s",
                    "duration": rational_time(out_dur, fps),
                },
            )
        else:
            attrs = {
                "ref": item["asset_id"],
                "name": item["name"],
                "offset": rational_time(out_offset, fps),
                "start": rational_time(out_src_start, fps),
                "duration": rational_time(out_dur, fps),
            }
            if item.get("has_audio"):
                attrs["audioRole"] = "dialogue"
            # Apply J/L audio split offsets (FCPXML 1.11 audioStart / audioDuration)
            ao_in = int(item.get("audio_offset_in") or 0)
            ao_out = int(item.get("audio_offset_out") or 0)
            axf = int(item.get("audio_crossfade") or 0)
            if item.get("has_audio") and (ao_in != 0 or ao_out != 0):
                # Shift audio start by ao_in (negative = J-cut earlier, positive = L-cut later)
                a_start_tl = max(0, item.get("source_start", 0) + ao_in)
                # Shift audio end by ao_out (negative = J-cut shorter, positive = L-cut longer)
                a_end_tl = max(a_start_tl + 1, item.get("source_start", 0) + item["duration"] + ao_out)
                a_dur_tl = max(1, a_end_tl - a_start_tl)
                attrs["audioStart"] = rational_time(_scale_frames(a_start_tl, fps), fps)
                attrs["audioDuration"] = rational_time(_scale_frames(a_dur_tl, fps), fps)
            el = ET.SubElement(spine, "asset-clip", attrs)
            if axf > 0:
                note_el = ET.SubElement(el, "note")
                note_el.text = f"audio_crossfade={axf}f"

        # Attach connected clips anchored to this spine element BEFORE <marker> children
        # (FCPXML 1.11 DTD requires connected clips to precede marker elements).
        for kind_tag, child in connected_by_anchor.get(idx, ()):
            # FCPXML 1.11 parent-relative offset: parent.start + (child.timeline_start - parent.timeline_start)
            parent_rel_tl = item.get("source_start", 0) + (child["timeline_start"] - item["timeline_start"])
            child_offset_out = _scale_frames(parent_rel_tl, fps)
            child_src_start = _scale_frames(child["source_start"], fps)
            child_dur = _scale_frames(child["duration"], fps)
            c_attrs = {
                "ref": child["asset_id"],
                "lane": str(child["lane"]),
                "name": child["name"],
                "offset": rational_time(child_offset_out, fps),
                "start": rational_time(child_src_start, fps),
                "duration": rational_time(child_dur, fps),
            }
            if kind_tag == "audio":
                c_attrs["role"] = child["role"]
            elif child.get("has_audio"):
                c_attrs["audioRole"] = "dialogue"
            child_el = ET.SubElement(el, "asset-clip", c_attrs)
            if kind_tag == "video":
                for sw in switches_by_clip.get(child.get("box_id", ""), ()):
                    sw_rel = _scale_frames(
                        child["source_start"] + (sw["at"] - child["timeline_start"]), fps
                    )
                    ET.SubElement(
                        child_el,
                        "marker",
                        {
                            "start": rational_time(max(0, sw_rel), fps),
                            "duration": rational_time(max(1, _scale_frames(sw["fade"] or 1, fps)), fps),
                            "value": f"Overlap Switch: {sw['from']} -> {sw['to']} (fade={sw['fade']}f, sound={sw['sound']})",
                        },
                    )
                    if sw["fade"] > 0:
                        blend_el = ET.SubElement(child_el, "adjust-blend", {"amount": "1.0"})
                        param = ET.SubElement(blend_el, "param", {"name": "Opacity"})
                        kf_anim = ET.SubElement(param, "keyframeAnimation")
                        fade_start = max(0, sw_rel - _scale_frames(sw["fade"] // 2, fps))
                        fade_end = fade_start + max(1, _scale_frames(sw["fade"], fps))
                        ET.SubElement(kf_anim, "keyframe", {"time": rational_time(fade_start, fps), "value": "0"})
                        ET.SubElement(kf_anim, "keyframe", {"time": rational_time(fade_end, fps), "value": "1"})

        # Attach overlap switch markers if this spine clip is targeted (after connected clips per DTD)
        for sw in switches_by_clip.get(item.get("box_id", ""), ()):
            sw_rel = _scale_frames(item.get("source_start", 0) + (sw["at"] - item["timeline_start"]), fps)
            ET.SubElement(
                el,
                "marker",
                {
                    "start": rational_time(max(0, sw_rel), fps),
                    "duration": rational_time(max(1, _scale_frames(sw["fade"] or 1, fps)), fps),
                    "value": f"Overlap Switch: {sw['from']} -> {sw['to']} (fade={sw['fade']}f, sound={sw['sound']})",
                },
            )

        # Attach user timeline markers anchored to this spine element (after connected clips per DTD)
        for mk in markers_by_anchor.get(idx, ()):
            max_tl = item["timeline_start"] + max(0, item["duration"] - 1)
            clamped_tl = min(max(mk["frame"], item["timeline_start"]), max_tl)
            mk_rel = _scale_frames(item.get("source_start", 0) + (clamped_tl - item["timeline_start"]), fps)
            mk_label = str(mk.get("label") or "").strip() or str(mk.get("id") or "").strip() or "Marker"
            mk_attrs = {
                "start": rational_time(max(0, mk_rel), fps),
                "duration": rational_time(max(1, _scale_frames(1, fps)), fps),
                "value": mk_label,
            }
            if mk.get("notes"):
                mk_attrs["note"] = mk["notes"]
            ET.SubElement(el, "marker", mk_attrs)
            emitted_markers += 1

        # Emit visual cut transition element immediately after this spine clip
        tr = tr_after.get(idx)
        if tr is not None:
            tr_offset = _scale_frames(tr["timeline_offset"], fps)
            tr_dur = max(1, _scale_frames(tr["frames"], fps))
            tr_name = _TRANSITION_LABELS.get(tr["type"], "Cross Dissolve")
            tr_el = ET.SubElement(
                spine,
                "transition",
                {
                    "name": tr_name,
                    "offset": rational_time(tr_offset, fps),
                    "duration": rational_time(tr_dur, fps),
                },
            )
            filter_attrs = {
                "ref": fmt_id,
                "name": tr_name,
            }
            if tr["type"] in _TRANSITION_UIDS:
                filter_attrs["uid"] = _TRANSITION_UIDS[tr["type"]]
            fv = ET.SubElement(tr_el, "filter-video", filter_attrs)
            if tr["type"] == "wipe":
                ET.SubElement(fv, "param", {"name": "Direction", "value": tr.get("direction", "left")})
            elif tr["type"] == "dip_to_black":
                ET.SubElement(fv, "param", {"name": "Color", "value": "0 0 0 1"})
            elif tr["type"] == "dip_to_white":
                ET.SubElement(fv, "param", {"name": "Color", "value": "1 1 1 1"})

    ET.indent(root, space="  ")
    xml_body = ET.tostring(root, encoding="unicode", xml_declaration=False)
    xml_text = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + xml_body + "\n"
    stats = {
        "format": "fcpxml",
        "version": "1.11",
        "fps": fps,
        "width": model["width"],
        "height": model["height"],
        "clips": sum(1 for s in model["spine"] if s["kind"] != "gap") + len(model["connected_video"]),
        "tracks": model["track_count"],
        "transitions": len(model["transitions"]),
        "audio_clips": len(model["connected_audio"]),
        "markers": emitted_markers,
        "duration_frames": total_out_frames,
        "in_frame": model.get("in_frame"),
        "out_frame": model.get("out_frame"),
    }
    return xml_text, stats


def build_edl(
    folder: str,
    name: str,
    parsed: Any,
    manifest: dict[str, Any],
    *,
    output_fps: float | int | None = None,
    width: int | None = None,
    height: int | None = None,
    active_bridges: set[str] | None = None,
    start_tc_frames: int = 0,
    media_path_mode: str = "absolute",
    in_frame: int | None = None,
    out_frame: int | None = None,
) -> tuple[str, dict[str, Any]]:
    """Generate a CMX 3600 EDL string and summary stats for the primary video track."""
    model = _collect_interchange_model(
        folder,
        name,
        parsed,
        manifest,
        output_fps=output_fps,
        width=width,
        height=height,
        active_bridges=active_bridges,
        media_path_mode=media_path_mode,
        in_frame=in_frame,
        out_frame=out_frame,
    )
    fps = model["fps"]
    tc_base = max(0, int(start_tc_frames or 0))
    tr_by_before = {tr["before"]: tr for tr in model["transitions"]}
    markers_by_anchor: dict[int, list[dict[str, Any]]] = {}
    if model["spine"]:
        for mk in model["markers"]:
            aidx = _find_anchor_index(model["spine"], mk["frame"])
            markers_by_anchor.setdefault(aidx, []).append(mk)

    lines: list[str] = [
        f"TITLE: {model['name']}",
        "FCM: NON-DROP FRAME",
        "",
    ]

    event_num = 1
    dissolve_count = 0
    clip_count = 0
    emitted_markers = 0

    def _append_event_markers(item_idx: int, spine_item: dict[str, Any], event_rec_in_f: int) -> None:
        nonlocal emitted_markers
        resolve_emitted = False
        max_tl = spine_item["timeline_start"] + max(0, spine_item["duration"] - 1)
        for mk in markers_by_anchor.get(item_idx, ()):
            clamped_tl = min(max(mk["frame"], spine_item["timeline_start"]), max_tl)
            mk_rec_f = tc_base + _scale_frames(clamped_tl, fps)
            if mk_rec_f == event_rec_in_f and not resolve_emitted:
                lines.append(_edl_marker_comment(mk))
                resolve_emitted = True
            else:
                lines.append(_edl_timestamped_marker_comment(mk, frames_to_timecode(mk_rec_f, fps)))
            emitted_markers += 1

    for idx, item in enumerate(model["spine"]):
        rec_in_f = tc_base + _scale_frames(item["timeline_start"], fps)
        dur_f = _scale_frames(item["duration"], fps)
        rec_out_f = rec_in_f + dur_f
        src_in_f = _scale_frames(item.get("source_start", 0), fps)
        src_out_f = src_in_f + dur_f

        if item["kind"] == "gap":
            lines.append(
                f"{event_num:03d}  {'BL':<8s} V     C        "
                f"{frames_to_timecode(0, fps)} {frames_to_timecode(dur_f, fps)} "
                f"{frames_to_timecode(rec_in_f, fps)} {frames_to_timecode(rec_out_f, fps)}"
            )
            _append_event_markers(idx, item, rec_in_f)
            lines.append("")
            event_num += 1
            continue

        clip_count += 1
        reel = _reel_name(item["id"], event_num)
        tr = tr_by_before.get(item.get("box_id", "")) if item["kind"] == "clip" else None
        has_prev_clip = idx > 0 and model["spine"][idx - 1]["kind"] == "clip"

        if tr is not None and has_prev_clip:
            dissolve_dur = max(1, min(999, _scale_frames(tr["frames"], fps)))
            left_f = _scale_frames(tr["left"], fps)
            # CMX 3600 dissolve: incoming clip transitions over `dissolve_dur` frames
            d_rec_in = max(tc_base, rec_in_f - left_f)
            d_src_in = max(0, src_in_f - left_f)
            event_rec_in_f = d_rec_in
            lines.append(
                f"{event_num:03d}  {reel:<8s} V     D    {dissolve_dur:03d} "
                f"{frames_to_timecode(d_src_in, fps)} {frames_to_timecode(src_out_f, fps)} "
                f"{frames_to_timecode(d_rec_in, fps)} {frames_to_timecode(rec_out_f, fps)}"
            )
            dissolve_count += 1
        else:
            event_rec_in_f = rec_in_f
            lines.append(
                f"{event_num:03d}  {reel:<8s} V     C        "
                f"{frames_to_timecode(src_in_f, fps)} {frames_to_timecode(src_out_f, fps)} "
                f"{frames_to_timecode(rec_in_f, fps)} {frames_to_timecode(rec_out_f, fps)}"
            )

        lines.append(f"* FROM CLIP NAME: {item['name']}")
        media_ref = (
            os.path.relpath(item["path"], folder)
            if media_path_mode == "relative"
            else os.path.abspath(item["path"])
        )
        lines.append(f"* SOURCE FILE: {Path(media_ref).as_posix()}")
        if tr is not None and has_prev_clip:
            note = tr["type"]
            if tr["type"] == "wipe":
                note = f"wipe ({tr.get('direction', 'left')})"
            lines.append(f"* COMMENT: TRANSITION {note} {tr['frames']}f")
        _append_event_markers(idx, item, event_rec_in_f)
        lines.append("")
        event_num += 1

    edl_text = "\n".join(lines).rstrip() + "\n"
    stats = {
        "format": "edl",
        "version": "CMX 3600",
        "fps": fps,
        "width": model["width"],
        "height": model["height"],
        "clips": clip_count,
        "tracks": 1,
        "transitions": dissolve_count,
        "markers": emitted_markers,
        "duration_frames": _scale_frames(model["total_tl_frames"], fps),
        "in_frame": model.get("in_frame"),
        "out_frame": model.get("out_frame"),
    }
    return edl_text, stats


def export_interchange(
    folder: str,
    name: str,
    parsed: Any,
    manifest: dict[str, Any],
    *,
    fmt: str = "fcpxml",
    output_fps: float | int | None = None,
    width: int | None = None,
    height: int | None = None,
    active_bridges: set[str] | None = None,
    soundtrack_clips: list[dict[str, Any]] | None = None,
    stems: list[dict[str, Any]] | None = None,
    start_tc_frames: int = 0,
    media_path_mode: str = "absolute",
    filename: str | None = None,
    in_frame: int | None = None,
    out_frame: int | None = None,
) -> dict[str, Any]:
    """Build and atomically write an FCPXML 1.11 or CMX 3600 EDL file into `folder`."""
    resolved_fmt = normalize_format(fmt)
    spec = INTERCHANGE_FORMATS[resolved_fmt]
    if resolved_fmt == "fcpxml":
        content, stats = build_fcpxml(
            folder,
            name,
            parsed,
            manifest,
            output_fps=output_fps,
            width=width,
            height=height,
            active_bridges=active_bridges,
            soundtrack_clips=soundtrack_clips,
            stems=stems,
            media_path_mode=media_path_mode,
            in_frame=in_frame,
            out_frame=out_frame,
        )
    else:
        content, stats = build_edl(
            folder,
            name,
            parsed,
            manifest,
            output_fps=output_fps,
            width=width,
            height=height,
            active_bridges=active_bridges,
            start_tc_frames=start_tc_frames,
            media_path_mode=media_path_mode,
            in_frame=in_frame,
            out_frame=out_frame,
        )

    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "timeline")).strip("._") or "timeline"
    out_filename = filename or f"{safe_name}_timeline{spec['extension']}"
    if os.path.basename(out_filename) != out_filename:
        raise ValueError(f"H3 Interchange: output filename {out_filename!r} must not contain path separators.")
    if not out_filename.lower().endswith(spec["extension"]):
        out_filename = out_filename + spec["extension"]
    out_path = os.path.join(folder, out_filename)

    data_bytes = content.encode("utf-8")
    with atomic_io.atomic_write_path(out_path) as tmp_path:
        with open(tmp_path, "wb") as handle:
            handle.write(data_bytes)
            handle.flush()

    return {
        **stats,
        "filename": out_filename,
        "path": out_path,
        "extension": spec["extension"],
        "mime_type": spec["mime_type"],
        "size": len(data_bytes),
    }
