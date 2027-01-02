"""Pure-Python NLE timeline interchange exporter: FCPXML 1.11 (.fcpxml), CMX 3600 EDL (.edl),
OpenTimelineIO (.otio), and portable NLE ZIP bundles (.zip).

Uses only the Python standard library (`xml.etree.ElementTree`, `fractions`, `pathlib`, `urllib.parse`,
`json`, `zipfile`, `hashlib`, `io`) with zero `torch`, `av`, or ComfyUI runtime imports so unit tests
and Timeline API validation run standalone.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from fractions import Fraction
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import atomic_io, audio_windows, cut_transitions, tracks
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
    "otio": {
        "id": "otio",
        "label": "OpenTimelineIO (Timeline.1)",
        "extension": ".otio",
        "mime_type": "application/json",
        "version": "Timeline.1",
        "available": True,
    },
    "zip": {
        "id": "zip",
        "label": "Portable NLE Bundle (.zip)",
        "extension": ".zip",
        "mime_type": "application/zip",
        "version": "1",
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
    "otio": "otio",
    "opentimelineio": "otio",
    "zip": "zip",
    "bundle": "zip",
    "nle_zip": "zip",
    "nle-zip": "zip",
}

_COMPRESSED_EXTS = frozenset((".mp4", ".mov", ".mkv", ".webm", ".flac", ".m4a", ".aac", ".mp3", ".ogg", ".opus"))

_OTIO_PALETTE: tuple[tuple[str, tuple[int, int, int]], ...] = (
    ("RED", (239, 68, 68)),
    ("ORANGE", (249, 115, 22)),
    ("YELLOW", (234, 179, 8)),
    ("GREEN", (34, 197, 94)),
    ("CYAN", (6, 182, 212)),
    ("BLUE", (78, 161, 243)),
    ("PURPLE", (168, 85, 247)),
    ("MAGENTA", (217, 70, 239)),
    ("PINK", (236, 72, 153)),
    ("WHITE", (255, 255, 255)),
    ("BLACK", (17, 24, 39)),
)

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


def sanitize_slug(value: str | None, fallback: str = "timeline") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.\-]+", "_", (value or "").strip()).strip("._-")
    return cleaned[:80] if cleaned else fallback


def otio_time(frames: int | float, rate: float = float(FPS)) -> dict[str, Any]:
    return {
        "OTIO_SCHEMA": "RationalTime.1",
        "rate": float(rate),
        "value": float(frames),
    }


def otio_range(start_frames: int | float, duration_frames: int | float, rate: float = float(FPS)) -> dict[str, Any]:
    return {
        "OTIO_SCHEMA": "TimeRange.1",
        "duration": otio_time(duration_frames, rate),
        "start_time": otio_time(start_frames, rate),
    }


def seconds_to_srt_tc(seconds_val: float) -> str:
    """Convert floating-point seconds into SubRip ``HH:MM:SS,mmm``."""
    ms_total = max(0, int(round(float(seconds_val) * 1000.0)))
    ms = ms_total % 1000
    sec = ms_total // 1000
    ss = sec % 60
    mm = (sec // 60) % 60
    hh = sec // 3600
    return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"


def marker_color_to_otio(color: str | None) -> str:
    """Map CSS hex or named color strings to canonical OpenTimelineIO / Avid marker color names."""
    raw = (color or "").strip()
    if not raw:
        return "BLUE"
    upper = raw.upper()
    for name, _ in _OTIO_PALETTE:
        if upper == name:
            return name
    m = re.fullmatch(r"#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})", raw)
    if not m:
        return "BLUE"
    hex_str = m.group(1)
    if len(hex_str) == 3:
        hex_str = "".join(ch * 2 for ch in hex_str)
    rgb = (int(hex_str[0:2], 16), int(hex_str[2:4], 16), int(hex_str[4:6], 16))
    best_name = "BLUE"
    best_dist = 10**9
    for name, ref in _OTIO_PALETTE:
        dist = (rgb[0] - ref[0]) ** 2 + (rgb[1] - ref[1]) ** 2 + (rgb[2] - ref[2]) ** 2
        if dist < best_dist:
            best_dist = dist
            best_name = name
    return best_name


def normalize_format(fmt: str | None) -> str:
    """Normalize an interchange format name or alias to `'fcpxml'`, `'edl'`, `'otio'`, or `'zip'`."""
    key = str(fmt or "fcpxml").strip().lower()
    resolved = _FORMAT_ALIASES.get(key)
    if resolved is None:
        raise ValueError(
            f"Unsupported interchange format {fmt!r}; choose 'fcpxml', 'edl', 'otio', or 'zip'."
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
            prev = seg_map.get(bid)
            if prev is None:
                seg_map[bid] = entry
            else:
                prev_is_stack = bool(prev.get("stack"))
                cur_is_stack = bool(entry.get("stack"))
                if cur_is_stack and not prev_is_stack:
                    seg_map[bid] = entry
                elif cur_is_stack == prev_is_stack:
                    prev_idx = prev.get("index")
                    cur_idx = entry.get("index")
                    if isinstance(cur_idx, int) and (not isinstance(prev_idx, int) or cur_idx < prev_idx):
                        seg_map[bid] = entry
        else:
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


def _trim_bounds(parsed: Any, idx: int, base_frames: int) -> tuple[int, int, int, float, bool, bool]:
    """Return `(trim_in, trimmed_source_frames, visible_frames, speed, reverse, audio_pitch_preserve)` for box `idx`."""
    trim_in_list = getattr(parsed, "trim_in", None) or []
    trim_out_list = getattr(parsed, "trim_out", None) or []
    freeze_list = getattr(parsed, "freeze", None) or []
    freeze = freeze_list[idx] if idx < len(freeze_list) else None
    is_freeze = isinstance(freeze, dict)
    ti = int(trim_in_list[idx] or 0) if idx < len(trim_in_list) else 0
    to = trim_out_list[idx] if idx < len(trim_out_list) else None
    if to is not None:
        trimmed = max(1, int(to) - ti)
    else:
        trimmed = max(1, int(base_frames) - ti)
    if is_freeze:
        speed = 1.0
        reverse = False
        pitch = True
        vis = trimmed
    else:
        speed_list = getattr(parsed, "speed", None) or []
        raw_speed = speed_list[idx] if idx < len(speed_list) else 1.0
        try:
            speed_val = float(raw_speed)
        except (TypeError, ValueError):
            speed_val = 1.0
        speed = 1.0 if not math.isfinite(speed_val) or speed_val <= 0 else min(4.0, max(0.25, speed_val))
        rev_list = getattr(parsed, "reverse", None) or []
        reverse = bool(rev_list[idx]) if idx < len(rev_list) else False
        pitch_list = getattr(parsed, "audio_pitch_preserve", None) or []
        pitch = True if idx >= len(pitch_list) else bool(pitch_list[idx])
        vis = trimmed if abs(speed - 1.0) <= 1e-6 else max(1, math.floor(trimmed / speed + 0.5))
    return ti, trimmed, vis, speed, reverse, pitch


def _slice_item_source(
    item: dict[str, Any],
    lead_trim: int,
    trail_trim: int,
    new_duration: int,
) -> tuple[int, int | None]:
    """Compute `(source_start, source_duration)` when slicing an item by `lead_trim` / `trail_trim` timeline frames."""
    orig_src_start = int(item.get("source_start", 0) or 0)
    has_src_dur = "source_duration" in item
    orig_src_dur = int(item.get("source_duration", item["duration"]) or item["duration"])
    speed = float(item.get("speed", 1.0) or 1.0)
    reverse = bool(item.get("reverse", False))
    if lead_trim == 0 and trail_trim == 0:
        return orig_src_start, (orig_src_dur if has_src_dur else None)
    if speed == 1.0 and not reverse:
        return orig_src_start + lead_trim, (new_duration if has_src_dur else None)
    new_src_dur = max(1, math.floor(new_duration * speed + 0.5))
    rel_src = math.floor(lead_trim * speed + 0.5) if speed != 1.0 else lead_trim
    if reverse:
        src_end = orig_src_start + orig_src_dur - rel_src
        new_src_start = max(orig_src_start, src_end - new_src_dur)
        new_src_dur = max(1, src_end - new_src_start)
    else:
        new_src_start = orig_src_start + rel_src
        max_avail = max(1, (orig_src_start + orig_src_dur) - new_src_start)
        new_src_dur = min(new_src_dur, max_avail)
    return new_src_start, new_src_dur


def _scale_signed_offset(offset: int, speed: float) -> int:
    """Scale a signed timeline-frame offset into source frames with symmetric half-up rounding."""
    if offset == 0 or speed == 1.0:
        return offset
    scaled = math.floor(abs(offset) * speed + 0.5)
    return -scaled if offset < 0 else scaled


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


class _BridgeProjector:
    """Unified timeline-clock -> output-clock mapper accounting for inserted bridges."""

    def __init__(self, inserted_events: list[dict[str, Any]], raw_end: int) -> None:
        events = sorted(
            (e for e in inserted_events if int(e.get("frames") or 0) > 0),
            key=lambda e: int(e["at"]),
        )
        spans: list[dict[str, Any]] = []
        frame = 0
        output = 0
        for ev in events:
            at = max(0, int(ev["at"]))
            dur = int(ev["frames"])
            if at > frame:
                spans.append({
                    "start": frame,
                    "end": at,
                    "outputStart": output,
                    "outputEnd": output + (at - frame),
                    "bridgeId": None,
                })
                output += at - frame
                frame = at
            spans.append({
                "start": at,
                "end": at,
                "outputStart": output,
                "outputEnd": output + dur,
                "bridgeId": ev["id"],
            })
            output += dur
        end = max(frame, int(raw_end or 0))
        if end > frame:
            spans.append({
                "start": frame,
                "end": end,
                "outputStart": output,
                "outputEnd": output + (end - frame),
                "bridgeId": None,
            })
            output += end - frame
        self.spans = spans
        self.raw_end = end
        self.output_end = output

    def to_output(self, frame: int) -> int:
        f = int(frame)
        return f + sum(
            s["outputEnd"] - s["outputStart"]
            for s in self.spans
            if s["bridgeId"] is not None and s["start"] <= f
        )

    def split_interval(
        self,
        tl_start: int,
        tl_end: int,
        *,
        through_bridges: bool = False,
    ) -> list[tuple[int, int, int]]:
        """Project `[tl_start, tl_end)` onto output clock as `(out_start, seg_tl_start, seg_tl_end)` pieces.

        When `through_bridges` is True, returns a single continuous output span from the first covered
        content piece's output start to the last covered content piece's output end (bridging across any
        inserted bridges that lie strictly inside the covered range), encoded as
        `(out_start, first_seg_tl_start, first_seg_tl_start + (out_end - out_start))`.
        """
        s_in = int(tl_start)
        e_in = int(tl_end)
        if e_in <= s_in:
            return []
        pieces: list[tuple[int, int, int]] = []
        for span in self.spans:
            if span["bridgeId"] is not None:
                continue
            seg_s = max(s_in, span["start"])
            seg_e = min(e_in, span["end"])
            if seg_e > seg_s:
                out_s = span["outputStart"] + (seg_s - span["start"])
                pieces.append((out_s, seg_s, seg_e))
        if not pieces:
            return []
        if through_bridges:
            first_out, first_tl, _ = pieces[0]
            last_out, last_tl_s, last_tl_e = pieces[-1]
            total_out_dur = (last_out + (last_tl_e - last_tl_s)) - first_out
            return [(first_out, first_tl, first_tl + total_out_dur)]
        return pieces


def multitrack_range_scope(
    parsed: Any,
    manifest: dict[str, Any],
    active_bridges: set[str] | None,
    in_frame: int,
    out_frame: int,
) -> tuple[int, set[int]]:
    """Compute `(total_frames, box_indices)` across all multi-track placements intersecting `[in_frame, out_frame)`.

    Projects every placement through `_BridgeProjector` built from rendered `active_bridges`
    so occluded lower-track clips are included and unrendered insert bridges do not shift coordinates.
    """
    _, bridge_map = _manifest_entries(manifest)
    active_brs = _active_bridges_list(parsed, active_bridges)
    mt_inserted_events: list[dict[str, Any]] = []
    doc = tracks.document(parsed)
    disabled_list = getattr(parsed, "disabled", None) or []
    disabled_ids = {
        box.id
        for idx, box in enumerate(getattr(parsed, "boxes", None) or ())
        if idx < len(disabled_list) and disabled_list[idx]
    }
    placements = getattr(parsed, "placements", None) or {}
    for br in active_brs:
        bid = br["before"]
        b_mode = br.get("mode", "insert")
        if b_mode in ("insert", "flf2va") and bid in placements:
            if bid in disabled_ids:
                continue
            prev_bid = tracks.predecessor(doc, bid)
            if prev_bid and prev_bid in disabled_ids:
                continue
            b_entry = bridge_map.get(bid)
            b_played = _entry_played_frames(b_entry) if b_entry else 0
            b_frames = int(br.get("frames") or b_played or 1)
            mt_inserted_events.append({
                "at": placements[bid]["start"],
                "frames": b_frames,
                "id": bid,
            })
    projector = _BridgeProjector(mt_inserted_events, tracks.duration_frames(doc))
    total_frames = projector.output_end
    if out_frame > total_frames:
        return total_frames, set()
    box_idx_by_id = {box.id: idx for idx, box in enumerate(getattr(parsed, "boxes", None) or ())}
    range_boxes: set[int] = set()
    for p in placements.values():
        idx = box_idx_by_id.get(p["id"])
        if idx is None:
            continue
        for out_s, seg_s, seg_e in projector.split_interval(p["start"], p["end"]):
            out_e = out_s + (seg_e - seg_s)
            if out_s < out_frame and out_e > in_frame:
                range_boxes.add(idx)
                break
    return total_frames, range_boxes


def _finite_float(val: Any, default: float = 0.0) -> float:
    if isinstance(val, (int, float)) and type(val) is not bool:
        f = float(val)
        if math.isfinite(f):
            return f
    return default


def _is_soundtrack_audible(clip: dict[str, Any], clips: list[dict[str, Any]]) -> bool:
    """Whether `clip` is audible given per-clip `muted`/`disabled` and timeline-wide `solo` flags."""
    if clip.get("muted") is True or clip.get("disabled") is True:
        return False
    any_solo = any(isinstance(c, dict) and c.get("solo") is True for c in clips)
    if any_solo and clip.get("solo") is not True:
        return False
    return True


def _clamp_audio_fades(fade_in_sec: float, fade_out_sec: float, duration_sec: float) -> tuple[float, float]:
    """Clamp non-negative fade durations proportionally so `fade_in + fade_out <= duration`."""
    dur = max(0.0, float(duration_sec or 0.0))
    fin = max(0.0, float(fade_in_sec or 0.0))
    fout = max(0.0, float(fade_out_sec or 0.0))
    total = fin + fout
    if dur <= 0.0:
        return 0.0, 0.0
    if total > dur and total > 0.0:
        scale = dur / total
        fin *= scale
        fout *= scale
    return fin, fout


def _format_db(db: float) -> str:
    clamped = max(-60.0, min(24.0, float(db)))
    if abs(clamped) < 1e-9:
        return "0dB"
    return f"{round(clamped, 4):g}dB"


def _coalesce_audio_segments(
    segments: list[tuple[int, int, int, bool, float, int]],
) -> list[tuple[int, int, int, bool, float, int]]:
    """Merge adjacent forward output- and source-continuous same-speed `(out_start, src_start, duration, reverse, speed, src_duration)` tuples."""
    merged: list[tuple[int, int, int, bool, float, int]] = []
    for out_s, src_s, dur, rev, spd, src_dur in sorted(segments, key=lambda item: item[0]):
        if dur <= 0:
            continue
        if (
            merged
            and not merged[-1][3]
            and not rev
            and abs(merged[-1][4] - spd) < 1e-9
            and merged[-1][0] + merged[-1][2] == out_s
            and merged[-1][1] + merged[-1][5] == src_s
        ):
            prev_out, prev_src, prev_dur, _, prev_spd, prev_src_dur = merged[-1]
            merged[-1] = (prev_out, prev_src, prev_dur + dur, False, prev_spd, prev_src_dur + src_dur)
        else:
            merged.append((out_s, src_s, dur, rev, spd, src_dur))
    return merged


def _piece_fade_keyframes(
    seg_start_sec: float,
    seg_end_sec: float,
    span_start_sec: float,
    span_end_sec: float,
    gain_db: float,
    fin_sec: float,
    fout_sec: float,
    clip_src_start_f: int,
    clip_dur_f: int,
    fps: float,
) -> list[tuple[int, str]]:
    """Compute clip-local `(frame, dB_str)` keyframes for a piece intersecting clamped `[span_start, span_end]` fades."""
    if clip_dur_f <= 0 or seg_end_sec <= seg_start_sec:
        return []
    fade_in_end = span_start_sec + fin_sec
    fade_out_start = span_end_sec - fout_sec
    hits_in = fin_sec > 1e-9 and seg_start_sec < fade_in_end - 1e-9
    hits_out = fout_sec > 1e-9 and seg_end_sec > fade_out_start + 1e-9
    if not hits_in and not hits_out:
        return []

    def _eval_db(t: float) -> str:
        ramp_in = min(1.0, max(0.0, (t - span_start_sec) / fin_sec)) if fin_sec > 1e-9 else 1.0
        ramp_out = min(1.0, max(0.0, (span_end_sec - t) / fout_sec)) if fout_sec > 1e-9 else 1.0
        env = ramp_in * ramp_out
        if env <= 1e-9:
            return "-96dB"
        db = gain_db + 20.0 * math.log10(env)
        if db <= -96.0:
            return "-96dB"
        clamped = min(24.0, db)
        if abs(clamped) < 1e-9:
            return "0dB"
        return f"{round(clamped, 4):g}dB"

    def _to_frame(t: float) -> int:
        rel_f = round((t - seg_start_sec) * fps)
        return clip_src_start_f + min(clip_dur_f, max(0, rel_f))

    points: list[float] = []
    if hits_in:
        points.append(seg_start_sec)
        points.append(min(seg_end_sec, fade_in_end))
    if hits_out:
        points.append(max(seg_start_sec, fade_out_start))
        points.append(seg_end_sec)

    kfs: list[tuple[int, str]] = []
    for t in points:
        kf_f = _to_frame(t)
        kf_db = _eval_db(t)
        if kfs and kfs[-1][0] == kf_f:
            kfs[-1] = (kf_f, kf_db)
        else:
            kfs.append((kf_f, kf_db))
    if len(kfs) < 2:
        return []
    return kfs


def _normalize_volume_keyframes(raw_kfs: Any) -> list[tuple[float, float]]:
    """Return sorted `(t_sec, gain_db)` tuples from a soundtrack clip's `volume_keyframes`, or `[]`."""
    if not isinstance(raw_kfs, (list, tuple)) or not raw_kfs:
        return []
    pts: list[tuple[float, float]] = []
    for item in raw_kfs:
        if not isinstance(item, dict):
            continue
        t = _finite_float(item.get("t_sec"), -1.0)
        db = _finite_float(item.get("gain_db"), float("nan"))
        if t < 0.0 or not math.isfinite(db):
            continue
        pts.append((t, max(-60.0, min(24.0, db))))
    pts.sort(key=lambda pair: pair[0])
    return pts


def _piece_volume_keyframes(
    seg_start_sec: float,
    seg_end_sec: float,
    span_start_sec: float,
    span_end_sec: float,
    gain_db: float,
    fin_sec: float,
    fout_sec: float,
    volume_keyframes: Any,
    clip_src_start_f: int,
    clip_dur_f: int,
    fps: float,
    *,
    source_offset_sec: float | None = None,
    reverse: bool = False,
    speed: float = 1.0,
) -> list[tuple[int, str]]:
    """Compute clip-local `(frame, dB_str)` keyframes combining `volume_keyframes` and fades."""
    vkfs = _normalize_volume_keyframes(volume_keyframes)
    if not vkfs:
        return _piece_fade_keyframes(
            seg_start_sec,
            seg_end_sec,
            span_start_sec,
            span_end_sec,
            gain_db,
            fin_sec,
            fout_sec,
            clip_src_start_f,
            clip_dur_f,
            fps,
        )
    if clip_dur_f <= 0 or seg_end_sec <= seg_start_sec:
        return []

    src_off = (
        float(source_offset_sec)
        if source_offset_sec is not None and math.isfinite(float(source_offset_sec))
        else max(0.0, seg_start_sec - span_start_sec)
    )
    is_rev = bool(reverse)
    spd = _finite_float(speed, 1.0)
    if spd <= 0.0:
        spd = 1.0

    def _eval_base_db(t_abs: float) -> float:
        if is_rev:
            rel_t = max(0.0, src_off + (seg_end_sec - t_abs) * spd)
        else:
            rel_t = max(0.0, src_off + (t_abs - seg_start_sec) * spd)
        if rel_t <= vkfs[0][0]:
            return vkfs[0][1]
        if rel_t >= vkfs[-1][0]:
            return vkfs[-1][1]
        for (t0, db0), (t1, db1) in zip(vkfs, vkfs[1:]):
            if t0 <= rel_t <= t1:
                if abs(t1 - t0) < 1e-9:
                    return db1
                alpha = (rel_t - t0) / (t1 - t0)
                return db0 + alpha * (db1 - db0)
        return vkfs[-1][1]

    def _eval_db_str(t_abs: float) -> str:
        base_db = _eval_base_db(t_abs)
        ramp_in = min(1.0, max(0.0, (t_abs - span_start_sec) / fin_sec)) if fin_sec > 1e-9 else 1.0
        ramp_out = min(1.0, max(0.0, (span_end_sec - t_abs) / fout_sec)) if fout_sec > 1e-9 else 1.0
        env = ramp_in * ramp_out
        if env <= 1e-9:
            return "-96dB"
        db = base_db + 20.0 * math.log10(env)
        if db <= -96.0:
            return "-96dB"
        clamped = min(24.0, db)
        if abs(clamped) < 1e-9:
            return "0dB"
        return f"{round(clamped, 4):g}dB"

    def _to_frame(t_abs: float) -> int:
        rel_f = round((t_abs - seg_start_sec) * fps)
        return clip_src_start_f + min(clip_dur_f, max(0, rel_f))

    points: list[float] = [seg_start_sec, seg_end_sec]
    if fin_sec > 1e-9:
        fi_end = span_start_sec + fin_sec
        if seg_start_sec < fi_end < seg_end_sec:
            points.append(fi_end)
    if fout_sec > 1e-9:
        fo_start = span_end_sec - fout_sec
        if seg_start_sec < fo_start < seg_end_sec:
            points.append(fo_start)
    for kt, _ in vkfs:
        t_abs = (seg_end_sec - (kt - src_off) / spd) if is_rev else (seg_start_sec + (kt - src_off) / spd)
        if seg_start_sec < t_abs < seg_end_sec:
            points.append(t_abs)
    points.sort()

    kfs: list[tuple[int, str]] = []
    for t_abs in points:
        kf_f = _to_frame(t_abs)
        kf_db = _eval_db_str(t_abs)
        if kfs and kfs[-1][0] == kf_f:
            kfs[-1] = (kf_f, kf_db)
        else:
            kfs.append((kf_f, kf_db))
    if len(kfs) < 2:
        return []
    return kfs


def _resolve_output_captions(
    parsed: Any,
    projector: _BridgeProjector,
    coverage_parts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Project `timed_text` and `text_lanes` cues onto output timeline coordinates (24 fps)."""
    raw_tt = getattr(parsed, "timed_text", None)
    raw_lanes = getattr(parsed, "text_lanes", None) or ()
    candidates: list[tuple[str, dict[str, Any]]] = []
    if isinstance(raw_tt, dict) and raw_tt.get("enabled", True):
        candidates.append(("Captions", raw_tt))
    for l_idx, lane in enumerate(raw_lanes):
        if isinstance(lane, dict) and lane.get("enabled", True):
            candidates.append((str(lane.get("track") or f"Text {l_idx + 1}"), lane))
    if not candidates:
        return []

    attachments: list[tuple[str, dict[str, Any]]] = []
    seen_hashes: set[str] = set()
    for lane_name, att in candidates:
        sig = hashlib.sha1(
            json.dumps(
                [att.get("audio_slot"), att.get("start"), att.get("source_start"), att.get("duration"), att.get("cues")],
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        if sig not in seen_hashes:
            seen_hashes.add(sig)
            attachments.append((lane_name, att))

    audio_clips = list(getattr(parsed, "audio_clips", None) or ())
    box_spans: list[dict[str, Any]] = []
    try:
        from . import timeline as _rules
        if isinstance(parsed, _rules.Timeline) and parsed.boxes:
            box_spans = _rules.audio_box_spans(parsed)
    except Exception:
        box_spans = []

    coalesced_parts = _coalesce_coverage_parts(coverage_parts) if coverage_parts else []
    cues_out: list[dict[str, Any]] = []
    for lane_name, att in attachments:
        raw_cues = att.get("cues") or ()
        if not raw_cues:
            continue
        windows: list[dict[str, Any]] = []
        if att.get("sync_audio"):
            src_clip = next((c for c in audio_clips if isinstance(c, dict) and c.get("slot") == att.get("audio_slot")), None)
            if src_clip is not None:
                resolved_w = audio_windows.resolve(src_clip, box_spans)
                if coalesced_parts:
                    windows = audio_windows.on_output(src_clip, resolved_w, coalesced_parts)
                else:
                    windows = [{
                        "start": float(src_clip.get("start", 0.0)),
                        "source_start": float(src_clip.get("source_start", 0.0)),
                        "duration": float(src_clip.get("duration", 0.0)),
                    }]
        if not windows:
            eff_start = _finite_float(att.get("start"), 0.0)
            eff_src = _finite_float(att.get("source_start"), 0.0)
            eff_dur = _finite_float(att.get("duration"), 0.0)
            try:
                from . import timed_text as _timed_text
                eff = _timed_text.clock(att, audio_clips)
                eff_start = float(eff["start"])
                eff_src = float(eff["source_start"])
                eff_dur = float(eff["duration"])
            except Exception:
                pass
            tl_start_f = int(round(eff_start * float(FPS)))
            out_start_sec = projector.to_output(tl_start_f) / float(FPS) + (eff_start - tl_start_f / float(FPS))
            windows = [{
                "start": max(0.0, out_start_sec),
                "source_start": eff_src,
                "duration": eff_dur,
            }]

        for win in windows:
            win_speed = float(win.get("speed", 1.0) or 1.0)
            src_dur = float(win.get("source_duration", win["duration"]))
            w_src_s = float(win["source_start"])
            w_src_e = w_src_s + src_dur
            w_out_s = float(win["start"])
            is_rev = bool(win.get("reverse"))
            for item in raw_cues:
                if not isinstance(item, dict):
                    continue
                c_s = max(_finite_float(item.get("start"), 0.0), w_src_s)
                c_e = min(_finite_float(item.get("end"), 0.0), w_src_e)
                text_val = str(item.get("text") or "").strip()
                if c_e > c_s + 1e-6 and text_val:
                    if is_rev:
                        out_s = max(0.0, w_out_s + (w_src_e - c_e) / win_speed)
                        out_e = max(out_s + 1.0 / float(FPS), w_out_s + (w_src_e - c_s) / win_speed)
                    else:
                        out_s = max(0.0, w_out_s + (c_s - w_src_s) / win_speed)
                        out_e = max(out_s + 1.0 / float(FPS), w_out_s + (c_e - w_src_s) / win_speed)
                    start_f = max(0, int(round(out_s * float(FPS))))
                    end_f = max(start_f + 1, int(round(out_e * float(FPS))))
                    cues_out.append({
                        "id": str(item.get("id") or f"cue{len(cues_out) + 1}"),
                        "lane": lane_name,
                        "text": text_val,
                        "start_sec": round(out_s, 4),
                        "end_sec": round(out_e, 4),
                        "start_frame": start_f,
                        "end_frame": end_f,
                    })

    cues_out.sort(key=lambda c: (c["start_sec"], c["end_sec"], c["id"]))
    for idx, cue in enumerate(cues_out, 1):
        cue["index"] = idx
    return cues_out


def _coalesce_coverage_parts(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Coalesce adjacent inserted-bridge parts into maximal runs so `through_bridges` bridges contiguous inserts."""
    merged: list[dict[str, Any]] = []
    for part in parts:
        frames = int(part.get("frames") or 0)
        if frames <= 0:
            continue
        is_ins = bool(part.get("inserted")) and not part.get("coverage")
        if is_ins and merged and bool(merged[-1].get("inserted")) and not merged[-1].get("coverage"):
            merged[-1] = {**merged[-1], "frames": merged[-1]["frames"] + frames}
        else:
            merged.append({"frames": frames, "coverage": list(part.get("coverage") or ()), "inserted": is_ins})
    return merged


def _cover_for_box(
    parsed: Any,
    box_id: str,
    ba: dict[str, Any],
    raw_first: int,
    cnt: int,
) -> dict[str, Any]:
    idx = ba.get("index")
    if idx is not None:
        boxes = getattr(parsed, "boxes", None) or ()
        base_frames = (
            int(getattr(boxes[idx], "frames", 0) or 0)
            if idx < len(boxes)
            else int(ba.get("source_frames") or 0)
        )
        ti, trimmed_src, vis, spd, rev, _ = _trim_bounds(parsed, idx, base_frames)
        if abs(spd - 1.0) > 1e-6 or rev:
            return {
                "box": box_id,
                "first": raw_first,
                "frames": cnt,
                "speed": spd,
                "reverse": rev,
                "source_start": ti,
                "source_end": ti + trimmed_src,
                "visible_frames": vis,
            }
    return {"box": box_id, "first": ba["audio_trim_in"] + raw_first, "frames": cnt}


def _build_multitrack_coverage_parts(
    parsed: Any,
    box_assets: dict[str, dict[str, Any]],
    projector: _BridgeProjector,
) -> list[dict[str, Any]]:
    """Build non-overlapping output coverage parts matching `track_output.py`'s active owning box per span."""
    priority = {t["id"]: i for i, t in enumerate(getattr(parsed, "tracks", None) or ())}
    placements = [
        p
        for p in (getattr(parsed, "placements", None) or {}).values()
        if not (box_assets.get(p["id"]) or {}).get("disabled")
    ]
    switches_by_box: dict[str, list[dict[str, Any]]] = {}
    for sw in getattr(parsed, "overlap_switches", None) or ():
        if isinstance(sw, dict) and sw.get("from") and sw.get("to"):
            switches_by_box.setdefault(sw["from"], []).append(sw)
            switches_by_box.setdefault(sw["to"], []).append(sw)

    parts: list[dict[str, Any]] = []
    for span in projector.spans:
        if span["bridgeId"] is not None:
            dur = span["outputEnd"] - span["outputStart"]
            if dur > 0:
                parts.append({"frames": dur, "coverage": [], "inserted": True})
            continue
        s_start, s_end = span["start"], span["end"]
        if s_end <= s_start:
            continue
        cuts: set[int] = {s_start, s_end}
        for p in placements:
            if p["end"] <= s_start or p["start"] >= s_end:
                continue
            if s_start < p["start"] < s_end:
                cuts.add(p["start"])
            if s_start < p["end"] < s_end:
                cuts.add(p["end"])
        for sw in getattr(parsed, "overlap_switches", None) or ():
            if not isinstance(sw, dict):
                continue
            sw_at = int(sw.get("at") or 0)
            sw_fade = int(sw.get("fade") or 0)
            if sw_fade > 0:
                fade_end = sw_at - (sw_fade // 2) + sw_fade
                if s_start < fade_end < s_end:
                    cuts.add(fade_end)
            elif s_start < sw_at < s_end:
                cuts.add(sw_at)

        points = sorted(cuts)
        for seg_start, seg_end in zip(points, points[1:]):
            cnt = seg_end - seg_start
            if cnt <= 0:
                continue
            active = sorted(
                (p for p in placements if p["start"] <= seg_start < p["end"]),
                key=lambda p: priority.get(p["track"], 0),
            )
            if not active:
                parts.append({"frames": cnt, "coverage": [], "inserted": False})
                continue
            active_by_id = {p["id"]: p for p in active}
            top = active[-1]
            owner_id = top["id"]
            for sw in switches_by_box.get(top["id"], ()):
                if sw["from"] in active_by_id and sw["to"] in active_by_id:
                    sw_at = int(sw.get("at") or 0)
                    sw_fade = int(sw.get("fade") or 0)
                    switch_point = (sw_at - (sw_fade // 2) + sw_fade) if sw_fade > 0 else sw_at
                    owner_id = sw["to"] if seg_start >= switch_point else sw["from"]
                    break
            owner_p = active_by_id[owner_id]
            ba = box_assets.get(owner_id)
            if ba is None:
                parts.append({"frames": cnt, "coverage": [], "inserted": False})
                continue
            cov = _cover_for_box(parsed, owner_id, ba, seg_start - owner_p["start"], cnt)
            parts.append({
                "frames": cnt,
                "coverage": [cov],
                "inserted": False,
            })
    return parts


def _project_soundtrack_segments(
    sc: dict[str, Any],
    projector: _BridgeProjector,
    coverage_parts: list[dict[str, Any]] | None = None,
) -> list[tuple[int, int, int, bool, float, int]]:
    """Project a soundtrack clip (with optional `windows` and `through_bridges`) into output `(out_start, src_start, dur, reverse, speed, src_dur)` pieces."""
    through = sc.get("through_bridges") is True
    raw_windows = sc.get("windows")
    if isinstance(raw_windows, list) and raw_windows:
        has_box_offsets = (
            coverage_parts is not None
            and any(isinstance(w, dict) and w.get("box") is not None and "offset" in w for w in raw_windows)
        )
        if has_box_offsets:
            coalesced_parts = _coalesce_coverage_parts(coverage_parts)
            out_wins = audio_windows.on_output(sc, raw_windows, coalesced_parts)
            projected_cov: list[tuple[int, int, int, bool, float, int]] = []
            for win in out_wins:
                w_start = _finite_float(win.get("start"), 0.0)
                w_dur = _finite_float(win.get("duration"), 0.0)
                w_src = _finite_float(win.get("source_start"), 0.0)
                w_speed = _finite_float(win.get("speed"), 1.0)
                if w_speed <= 0.0:
                    w_speed = 1.0
                w_rev = bool(win.get("reverse"))
                out_s = max(0, round(w_start * float(FPS)))
                out_e = max(out_s, round((w_start + w_dur) * float(FPS)))
                dur_f = out_e - out_s
                if dur_f <= 0:
                    continue
                src_s = max(0, round(w_src * float(FPS)))
                if abs(w_speed - 1.0) > 1e-9 or w_rev:
                    w_src_dur = _finite_float(win.get("source_duration"), w_dur * w_speed)
                    src_e = max(src_s, round((w_src + w_src_dur) * float(FPS)))
                    src_dur_f = max(1, src_e - src_s)
                else:
                    src_dur_f = dur_f
                projected_cov.append((out_s, src_s, dur_f, w_rev, w_speed, src_dur_f))
            return _coalesce_audio_segments(projected_cov)

        projected: list[tuple[int, int, int, bool, float, int]] = []
        for win in raw_windows:
            if not isinstance(win, dict):
                continue
            w_start_f = max(0, round(_finite_float(win.get("start"), 0.0) * float(FPS)))
            w_src_f = max(0, round(_finite_float(win.get("source_start"), 0.0) * float(FPS)))
            w_dur_f = max(0, round(_finite_float(win.get("duration"), 0.0) * float(FPS)))
            w_rev = bool(win.get("reverse"))
            if w_dur_f <= 0:
                continue
            for out_s, seg_tl_s, seg_tl_e in projector.split_interval(w_start_f, w_start_f + w_dur_f):
                piece_dur = seg_tl_e - seg_tl_s
                projected.append((out_s, w_src_f + (seg_tl_s - w_start_f), piece_dur, w_rev, 1.0, piece_dur))
        if through and projected:
            bridge_runs: list[tuple[int, int]] = []
            for span in projector.spans:
                if span["bridgeId"] is None:
                    continue
                b_s, b_e = span["outputStart"], span["outputEnd"]
                if b_e <= b_s:
                    continue
                if bridge_runs and bridge_runs[-1][1] == b_s:
                    bridge_runs[-1] = (bridge_runs[-1][0], b_e)
                else:
                    bridge_runs.append((b_s, b_e))
            for b_start, b_end in bridge_runs:
                b_dur = b_end - b_start
                after = next((seg for seg in projected if seg[0] == b_end), None)
                before = next((seg for seg in projected if seg[0] + seg[2] == b_start), None)
                if after is not None and before is not None:
                    projected.append((b_start, max(0, after[1] - b_dur), b_dur, False, 1.0, b_dur))
        return _coalesce_audio_segments(projected)

    sc_start_sec = _finite_float(sc.get("start"), 0.0)
    sc_src_start_sec = _finite_float(sc.get("source_start"), 0.0)
    sc_dur_val = sc.get("duration")
    sc_dur_sec = (
        _finite_float(sc_dur_val, projector.raw_end / float(FPS))
        if sc_dur_val is not None
        else (projector.raw_end / float(FPS))
    )
    sc_start_f = max(0, round(sc_start_sec * float(FPS)))
    sc_src_f = max(0, round(sc_src_start_sec * float(FPS)))
    sc_dur_f = max(1, round(sc_dur_sec * float(FPS)))
    pieces = projector.split_interval(sc_start_f, sc_start_f + sc_dur_f, through_bridges=through)
    return [
        (out_s, sc_src_f + (seg_tl_s - sc_start_f), seg_tl_e - seg_tl_s, False, 1.0, seg_tl_e - seg_tl_s)
        for out_s, seg_tl_s, seg_tl_e in pieces
        if seg_tl_e > seg_tl_s
    ]


def _collect_interchange_model(
    folder: str | None,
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
    allow_offline_media: bool = False,
    include_captions: bool = False,
    apply_loop_trim: bool = False,
    split_sync_audio_for_keep_original: bool = False,
    dedupe_shared_media: bool = False,
    soundtrack_active: bool | None = None,
    slug: str | None = None,
) -> dict[str, Any]:
    """Build a validated, format-independent interchange model from `parsed` + `manifest`."""
    resolved_in, resolved_out = resolve_range_bounds(in_frame, out_frame)
    has_range = resolved_in is not None and resolved_out is not None
    boxes = list(getattr(parsed, "boxes", None) or ())
    if not boxes and not allow_offline_media:
        raise ValueError("H3 Interchange: timeline has no clips to export.")

    out_fps = _resolve_output_fps(manifest, output_fps)
    out_w, out_h = _resolve_dimensions(parsed, manifest, width, height)
    seg_map, bridge_map = _manifest_entries(manifest)
    active_brs = _active_bridges_list(parsed, active_bridges)
    br_by_before = {br["before"]: br for br in active_brs}
    tr_by_box = cut_transitions.by_before(getattr(parsed, "cut_transitions", None))

    if soundtrack_active is None:
        disabled_refs = set(getattr(parsed, "disabled_refs", None) or ())
        soundtrack_active = any(
            isinstance(c, dict) and c.get("in_full_video") is True and c.get("slot") not in disabled_refs
            for c in (getattr(parsed, "audio_clips", None) or ())
        )

    assets: dict[str, dict[str, Any]] = {}
    asset_order: list[str] = []
    used_archive_names: dict[str, str] = {}
    used_archive_lower: set[str] = set()

    def register_asset(
        key: str,
        media_path: str | None,
        display_name: str,
        duration_tl_frames: int,
        *,
        has_video: bool = True,
        has_audio: bool = True,
        audio_sample_rate: int | None = 48000,
        audio_channels: int = 2,
        preferred_filename: str | None = None,
        kind: str = "clip",
        metadata: dict[str, Any] | None = None,
    ) -> str:
        exists = bool(media_path and os.path.isfile(media_path))
        norm_abs = os.path.normcase(os.path.abspath(media_path)) if exists and media_path else None
        effective_key = key
        if dedupe_shared_media and norm_abs is not None:
            media_hash = hashlib.sha1(norm_abs.encode("utf-8")).hexdigest()[:16]
            if not has_video and has_audio:
                effective_key = f"media_audio:{media_hash}"
            elif has_video and not has_audio:
                effective_key = f"media_video:{media_hash}"
            else:
                effective_key = f"media:{media_hash}"
        if effective_key in assets:
            scaled_dur = max(1, _scale_frames(duration_tl_frames, out_fps))
            if scaled_dur > assets[effective_key]["duration_frames"]:
                assets[effective_key]["duration_frames"] = scaled_dur
            return assets[effective_key]["id"]
        if norm_abs and norm_abs in used_archive_names:
            archive_name = used_archive_names[norm_abs]
        else:
            raw_pref = preferred_filename or (os.path.basename(media_path) if media_path else f"{display_name}.mp4")
            base_fn = sanitize_slug(os.path.splitext(os.path.basename(raw_pref))[0], "clip")
            ext = os.path.splitext(raw_pref)[1].lower() or (".mp4" if has_video else ".wav")
            candidate = f"{base_fn}{ext}"
            suffix_n = 2
            while candidate.lower() in used_archive_lower:
                candidate = f"{base_fn}_{suffix_n}{ext}"
                suffix_n += 1
            archive_name = candidate
            used_archive_lower.add(archive_name.lower())
            if norm_abs:
                used_archive_names[norm_abs] = archive_name

        archive_path = f"media/{archive_name}"
        if media_path and exists:
            src_uri = _file_uri(media_path, media_path_mode=media_path_mode, base_folder=folder)
            filename = os.path.basename(media_path)
        else:
            parts = "/".join(quote(seg, safe="") for seg in archive_path.split("/") if seg)
            src_uri = f"./{parts}"
            filename = os.path.basename(preferred_filename or archive_name)

        asset_id = f"r{len(asset_order) + 2}"  # r1 is reserved for <format>
        assets[effective_key] = {
            "id": asset_id,
            "key": effective_key,
            "name": display_name,
            "kind": kind,
            "path": os.path.abspath(media_path) if (exists and media_path) else None,
            "exists": exists,
            "filename": filename,
            "archive_filename": archive_name,
            "archive_path": archive_path,
            "src": src_uri,
            "duration_frames": max(1, _scale_frames(duration_tl_frames, out_fps)),
            "has_video": has_video,
            "has_audio": has_audio,
            "audio_sample_rate": int(audio_sample_rate or 48000),
            "audio_channels": int(audio_channels or 2),
            "metadata": dict(metadata or {}),
        }
        asset_order.append(effective_key)
        return asset_id

    # Collect clip metadata for every box; defer media validation in range mode until after slicing
    box_assets: dict[str, dict[str, Any]] = {}
    for idx, box in enumerate(boxes):
        entry = seg_map.get(box.id) or seg_map.get(f"__idx_{idx}")
        played = _entry_played_frames(entry) if entry else 0
        if entry and entry.get("stack"):
            head_h = max(0, int(entry.get("trim_head_handle") or 0))
            tail_h = max(0, int(entry.get("trim_tail_handle") or 0))
            ti = head_h
            audio_trim_in = int(entry.get("trim_in") or 0)
            _, _, fallback_vis, _, _, _ = _trim_bounds(parsed, idx, int(getattr(box, "frames", 0) or 0))
            vis = played if played > 0 else fallback_vis
            trimmed_src = vis
            speed = 1.0
            reverse = False
            pitch = True
            full_src_frames = max(1, head_h + vis + tail_h)
        else:
            played = played or int(getattr(box, "frames", 0) or 0)
            ti, trimmed_src, vis, speed, reverse, pitch = _trim_bounds(
                parsed, idx, int(getattr(box, "frames", played) or played)
            )
            audio_trim_in = ti
            full_src_frames = max(played, ti + trimmed_src)
        if entry is not None:
            has_audio = bool(entry.get("audio_sample_rate"))
        else:
            has_audio = bool(allow_offline_media)
        disabled_list = getattr(parsed, "disabled", None) or []
        is_disabled = bool(disabled_list[idx]) if idx < len(disabled_list) else False
        clip_name = getattr(box, "name", None) or getattr(box, "label", None) or f"Clip {idx + 1} ({box.id})"
        box_assets[box.id] = {
            "asset_id": None,
            "name": clip_name,
            "path": None,
            "entry": entry,
            "trim_in": ti,
            "source_duration": trimmed_src,
            "audio_trim_in": audio_trim_in,
            "visible_frames": vis,
            "source_frames": full_src_frames,
            "speed": speed,
            "reverse": reverse,
            "audio_pitch_preserve": pitch,
            "disabled": is_disabled,
            "has_audio": has_audio,
            "audio_sample_rate": (entry.get("audio_sample_rate") if entry else None) or 48000,
            "index": idx,
            "using_stack": bool(entry and entry.get("stack")),
        }

    def _ensure_box_asset(box_id: str) -> dict[str, Any]:
        ba = box_assets[box_id]
        if ba["asset_id"] is not None:
            return ba
        entry = ba["entry"]
        vid_dict = entry.get("video") if isinstance(entry, dict) and isinstance(entry.get("video"), dict) else None
        raw_file = vid_dict.get("file") if isinstance(vid_dict, dict) else None
        entry_dir = (entry.get("_dir") if isinstance(entry, dict) and isinstance(entry.get("_dir"), str) else None) or folder
        media_path: str | None = None
        if raw_file and entry_dir:
            try:
                media_path = _validate_media_file(
                    entry_dir, raw_file, f"clip {box_id!r}", allow_external=bool(entry and entry.get("_dir"))
                )
            except ValueError as err:
                if "escapes the sequence folder" in str(err):
                    raise
                if ba["disabled"] and not allow_offline_media:
                    return ba
                if not allow_offline_media:
                    raise
        else:
            if not allow_offline_media:
                if ba["disabled"]:
                    return ba
                raise ValueError(
                    f"H3 Interchange: clip {box_id!r} (box {ba['index'] + 1}) has no rendered video in the sequence manifest."
                )
        pref_fn = (
            raw_file
            if isinstance(raw_file, str) and raw_file
            else f"clip_{ba['index'] + 1:03d}_{sanitize_slug(box_id, 'box')}.mp4"
        )
        source_take = None
        st_list = getattr(parsed, "source_take", None) or ()
        if ba["index"] < len(st_list) and st_list[ba["index"]]:
            source_take = str(st_list[ba["index"]])
        asset_key = (
            f"take:{sanitize_slug(source_take, box_id)}"
            if (dedupe_shared_media and source_take and not media_path)
            else f"clip:{box_id}"
        )
        aid = register_asset(
            asset_key,
            media_path,
            os.path.basename(pref_fn) if allow_offline_media else ba["name"],
            ba["source_frames"],
            has_video=True,
            has_audio=ba["has_audio"],
            audio_sample_rate=ba["audio_sample_rate"],
            preferred_filename=pref_fn,
            kind="comp_stack" if ba["using_stack"] else "clip",
            metadata={"box_id": box_id, "box_index": ba["index"] + 1, "is_comp_stack": ba["using_stack"]},
        )
        ba["asset_id"] = aid
        ba["path"] = media_path
        return ba

    def _try_ensure_box_audio_asset(box_id: str) -> dict[str, Any] | None:
        """Register an audio-only asset for a dropped boundary neighbor when it has audio and its media file exists."""
        ba = box_assets.get(box_id)
        if not ba or not ba.get("has_audio"):
            return None
        entry = ba.get("entry")
        if not entry or not isinstance(entry.get("video"), dict):
            return None
        video_file = entry["video"].get("file")
        if not video_file:
            return None
        raw_dir = entry.get("_dir") if isinstance(entry.get("_dir"), str) and entry.get("_dir") else None
        entry_dir = raw_dir or folder
        if not entry_dir:
            return None
        try:
            media_path = _validate_media_file(
                entry_dir, video_file, f"clip {box_id!r}", allow_external=bool(raw_dir)
            )
        except ValueError:
            return None
        aid = register_asset(
            f"clip_audio:{box_id}",
            media_path,
            f"{ba['name']} (Audio)",
            ba["source_frames"],
            has_video=False,
            has_audio=True,
            audio_sample_rate=ba["audio_sample_rate"],
        )
        return {"asset_id": aid, "path": media_path, "name": ba["name"]}

    # Collect active bridge metadata; defer media validation in range mode until after slicing
    is_multitrack = getattr(parsed, "tracks", None) is not None
    mt_doc = tracks.document(parsed) if is_multitrack else None
    box_index_by_id = {b.id: idx for idx, b in enumerate(boxes)}
    bridge_assets: dict[str, dict[str, Any]] = {}
    for br in active_brs:
        bid = br["before"]
        b_mode = br.get("mode", "insert")
        is_zero_time = b_mode in ("edit", "replace")
        # Skip any bridge whose target or preceding clip is disabled
        if bid in box_assets and box_assets[bid]["disabled"]:
            continue
        if is_multitrack:
            prev_bid = tracks.predecessor(mt_doc, bid) if bid in parsed.placements else None
            if prev_bid and prev_bid in box_assets and box_assets[prev_bid]["disabled"]:
                continue
            if is_zero_time and (bid not in parsed.placements or prev_bid is None):
                continue
        else:
            after_idx = box_index_by_id.get(bid, 0)
            if after_idx > 0 and box_assets[boxes[after_idx - 1].id]["disabled"]:
                continue
            if is_zero_time and after_idx <= 0:
                continue
        b_entry = bridge_map.get(bid)
        b_played = _entry_played_frames(b_entry) if b_entry else 0
        if is_zero_time:
            b_frames = int(br.get("left") or 0) + int(br.get("right") or 0)
            if b_frames <= 0:
                b_frames = int(br.get("frames") or b_played or 1)
        else:
            b_frames = int(br.get("frames") or b_played or 1)
        b_name = f"Bridge -> {bid}"
        if b_entry is not None:
            b_has_audio = bool(b_entry.get("audio_sample_rate"))
        else:
            b_has_audio = bool(allow_offline_media)
        bridge_assets[bid] = {
            "asset_id": None,
            "name": b_name,
            "path": None,
            "entry": b_entry,
            "frames": b_frames,
            "mode": b_mode,
            "left": int(br.get("left") or 0),
            "right": int(br.get("right") or 0),
            "audio_mode": br.get("audio_mode", "keep_original"),
            "has_audio": b_has_audio,
            "audio_sample_rate": (b_entry.get("audio_sample_rate") if b_entry else None) or 48000,
        }

    def _ensure_bridge_asset(bid: str) -> dict[str, Any]:
        br_info = bridge_assets[bid]
        if br_info["asset_id"] is not None:
            return br_info
        b_entry = br_info["entry"]
        b_vid = b_entry.get("video") if isinstance(b_entry, dict) and isinstance(b_entry.get("video"), dict) else None
        b_raw = b_vid.get("file") if isinstance(b_vid, dict) else None
        b_path: str | None = None
        if b_raw and folder:
            try:
                b_path = _validate_media_file(folder, b_raw, f"bridge before {bid!r}")
            except ValueError as err:
                if "escapes the sequence folder" in str(err):
                    raise
                if not allow_offline_media:
                    raise
        else:
            if not allow_offline_media:
                raise ValueError(
                    f"H3 Interchange: active bridge before clip {bid!r} has no rendered video in the sequence manifest."
                )
        pref_fn = b_raw if isinstance(b_raw, str) and b_raw else f"bridge_{sanitize_slug(bid, 'b')}.mp4"
        aid = register_asset(
            f"bridge:{bid}",
            b_path,
            os.path.basename(pref_fn) if allow_offline_media else br_info["name"],
            br_info["frames"],
            has_video=True,
            has_audio=br_info["has_audio"],
            audio_sample_rate=br_info["audio_sample_rate"],
            preferred_filename=pref_fn,
            kind=f"bridge_{br_info['mode']}",
            metadata={"before_box_id": bid, "bridge_mode": br_info["mode"], "audio_mode": br_info["audio_mode"]},
        )
        br_info["asset_id"] = aid
        br_info["path"] = b_path
        return br_info

    if not has_range:
        for box in boxes:
            _ensure_box_asset(box.id)
        for bid in bridge_assets:
            _ensure_bridge_asset(bid)

    spine_items: list[dict[str, Any]] = []
    connected_video: list[dict[str, Any]] = []
    transitions_out: list[dict[str, Any]] = []
    overlap_switches_out: list[dict[str, Any]] = []

    if not is_multitrack:
        # Build unified bridge projector for single-track timeline
        st_tl_cursor = 0
        st_inserted_events: list[dict[str, Any]] = []
        for box in boxes:
            br_info = bridge_assets.get(box.id)
            if br_info and br_info["mode"] in ("insert", "flf2va"):
                st_inserted_events.append({
                    "at": st_tl_cursor,
                    "frames": br_info["frames"],
                    "id": box.id,
                })
            st_tl_cursor += box_assets[box.id]["visible_frames"]
        projector = _BridgeProjector(st_inserted_events, st_tl_cursor)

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

            left_trim = edit_left_trim.get(box.id, 0)
            right_trim = edit_right_trim.get(box.id, 0)
            speed = ba["speed"]
            dur_tl = max(1, ba["visible_frames"] - left_trim - right_trim)
            full_span = left_trim == 0 and right_trim == 0
            src_dur = ba["source_duration"] if full_span else max(1, math.floor(dur_tl * speed + 0.5))
            if full_span:
                src_start = ba["trim_in"]
            elif ba["reverse"]:
                rel_src = math.floor(left_trim * speed + 0.5) if speed != 1.0 else left_trim
                src_end = ba["trim_in"] + ba["source_duration"] - rel_src
                src_start = max(ba["trim_in"], src_end - src_dur)
                src_dur = max(1, src_end - src_start)
            else:
                src_start = ba["trim_in"] + (math.floor(left_trim * speed + 0.5) if speed != 1.0 else left_trim)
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
                "source_duration": src_dur,
                "source_frames": ba["source_frames"],
                "speed": speed,
                "reverse": ba["reverse"],
                "audio_pitch_preserve": ba["audio_pitch_preserve"],
                "disabled": ba["disabled"],
                "has_audio": ba["has_audio"],
                "lane": 0,
                "audio_offset_in": 0,
                "audio_offset_out": 0,
                "audio_crossfade": 0,
            }
            if (
                tr is not None
                and not item.get("disabled")
                and spine_items
                and spine_items[-1]["kind"] == "clip"
                and not spine_items[-1].get("disabled")
            ):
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

        coverage_parts: list[dict[str, Any]] = []
        for item in spine_items:
            dur = int(item["duration"])
            if item["kind"] == "bridge":
                br_info = bridge_assets.get(item["box_id"])
                if br_info and br_info["mode"] in ("insert", "flf2va"):
                    coverage_parts.append({"frames": dur, "coverage": [], "inserted": True})
                elif br_info and br_info["mode"] in ("edit", "replace"):
                    after_id = item["box_id"]
                    after_idx = box_index_by_id.get(after_id, 0)
                    cov: list[dict[str, Any]] = []
                    if after_idx > 0 and br_info["left"] > 0:
                        prev_id = boxes[after_idx - 1].id
                        prev_ba = box_assets[prev_id]
                        cov.append(_cover_for_box(parsed, prev_id, prev_ba, prev_ba["visible_frames"] - br_info["left"], br_info["left"]))
                    if br_info["right"] > 0:
                        after_ba = box_assets[after_id]
                        cov.append(_cover_for_box(parsed, after_id, after_ba, 0, br_info["right"]))
                    coverage_parts.append({"frames": dur, "coverage": cov, "inserted": False})
                else:
                    coverage_parts.append({"frames": dur, "coverage": [], "inserted": False})
            elif item["kind"] == "clip":
                bid = item["box_id"]
                ba = box_assets[bid]
                if ba.get("disabled"):
                    coverage_parts.append({"frames": dur, "coverage": [], "inserted": False})
                else:
                    cov = _cover_for_box(parsed, bid, ba, edit_left_trim.get(bid, 0), dur)
                    coverage_parts.append({
                        "frames": dur,
                        "coverage": [cov],
                        "inserted": False,
                    })
            else:
                coverage_parts.append({"frames": dur, "coverage": [], "inserted": False})
    else:
        # Multi-track timeline
        doc = mt_doc
        mt_inserted_events: list[dict[str, Any]] = []
        for bid, br_info in bridge_assets.items():
            if br_info["mode"] in ("insert", "flf2va") and bid in parsed.placements:
                mt_inserted_events.append({
                    "at": parsed.placements[bid]["start"],
                    "frames": br_info["frames"],
                    "id": bid,
                })
        projector = _BridgeProjector(mt_inserted_events, tracks.duration_frames(doc))
        spans = projector.spans
        video_tracks = [t for t in parsed.tracks if t.get("type") == "video"]
        if not video_tracks:
            raise ValueError("H3 Interchange: multi-track timeline has no video tracks.")
        track_lane = {t["id"]: idx for idx, t in enumerate(video_tracks)}
        primary_track_id = video_tracks[0]["id"]

        # Helper to map timeline frame -> output frame (accounting for inserted bridges)
        def tl_to_out(frame: int) -> int:
            return projector.to_output(frame)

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
                speed = ba["speed"]
                seg_rel = seg_start - p["start"]
                full_span = seg_start == p["start"] and seg_end == p["end"]
                src_dur = ba["source_duration"] if full_span else max(1, math.floor(dur_tl * speed + 0.5))
                if full_span:
                    src_start = ba["trim_in"]
                elif ba["reverse"]:
                    rel_src = math.floor(seg_rel * speed + 0.5) if speed != 1.0 else seg_rel
                    src_end = ba["trim_in"] + ba["source_duration"] - rel_src
                    src_start = max(ba["trim_in"], src_end - src_dur)
                    src_dur = max(1, src_end - src_start)
                else:
                    src_start = ba["trim_in"] + (math.floor(seg_rel * speed + 0.5) if speed != 1.0 else seg_rel)
                raw_primary.append({
                    "kind": "clip",
                    "id": p["id"],
                    "box_id": p["id"],
                    "asset_id": ba["asset_id"],
                    "name": ba["name"],
                    "path": ba["path"],
                    "timeline_start": out_s,
                    "duration": dur_tl,
                    "source_start": src_start,
                    "source_duration": src_dur,
                    "source_frames": ba["source_frames"],
                    "speed": speed,
                    "reverse": ba["reverse"],
                    "audio_pitch_preserve": ba["audio_pitch_preserve"],
                    "disabled": ba["disabled"],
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
                and not row.get("disabled")
                and spine_items
                and spine_items[-1]["kind"] == "clip"
                and not spine_items[-1].get("disabled")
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

        # Connected clips on higher video tracks (lane >= 1), split across inserted bridge spans
        for p in sorted(parsed.placements.values(), key=lambda x: (track_lane.get(x["track"], 0), x["start"])):
            lane = track_lane.get(p["track"], 0)
            if lane == 0:
                continue
            eff_start = p["start"] + mt_edit_left_trim.get(p["id"], 0)
            eff_end = p["end"] - mt_edit_right_trim.get(p["id"], 0)
            if eff_end <= eff_start:
                continue
            ba = box_assets[p["id"]]
            for out_s, seg_start, seg_end in projector.split_interval(eff_start, eff_end):
                dur_tl = seg_end - seg_start
                speed = ba["speed"]
                seg_rel = seg_start - p["start"]
                full_span = seg_start == p["start"] and seg_end == p["end"]
                src_dur = ba["source_duration"] if full_span else max(1, math.floor(dur_tl * speed + 0.5))
                if full_span:
                    src_start = ba["trim_in"]
                elif ba["reverse"]:
                    rel_src = math.floor(seg_rel * speed + 0.5) if speed != 1.0 else seg_rel
                    src_end = ba["trim_in"] + ba["source_duration"] - rel_src
                    src_start = max(ba["trim_in"], src_end - src_dur)
                    src_dur = max(1, src_end - src_start)
                else:
                    src_start = ba["trim_in"] + (math.floor(seg_rel * speed + 0.5) if speed != 1.0 else seg_rel)
                connected_video.append({
                    "kind": "clip",
                    "id": p["id"],
                    "box_id": p["id"],
                    "asset_id": ba["asset_id"],
                    "name": ba["name"],
                    "path": ba["path"],
                    "timeline_start": out_s,
                    "duration": dur_tl,
                    "source_start": src_start,
                    "source_duration": src_dur,
                    "source_frames": ba["source_frames"],
                    "speed": speed,
                    "reverse": ba["reverse"],
                    "audio_pitch_preserve": ba["audio_pitch_preserve"],
                    "disabled": ba["disabled"],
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
            for out_s, seg_start, seg_end in projector.split_interval(zb["start"], zb["end"]):
                dur_tl = seg_end - seg_start
                connected_video.append({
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
        coverage_parts = _build_multitrack_coverage_parts(parsed, box_assets, projector)

    # Soundtrack audio clips and optional stems on negative audio lanes
    connected_audio: list[dict[str, Any]] = []
    sync_audio_items: list[dict[str, Any]] = []
    audio_lane_cursor = -1

    # Split sync dialogue audio for single-track zero-time edit bridges with audio_mode="keep_original"
    if (
        split_sync_audio_for_keep_original
        and not is_multitrack
        and not soundtrack_active
        and any(
            br_info["mode"] in ("edit", "replace") and br_info.get("audio_mode") == "keep_original"
            for br_info in bridge_assets.values()
        )
    ):
        sync_cursor = 0
        for idx, box in enumerate(boxes):
            ba = box_assets[box.id]
            br_info = bridge_assets.get(box.id)
            if br_info and br_info["mode"] in ("insert", "flf2va"):
                dur_tl = br_info["frames"]
                if br_info["has_audio"] and br_info.get("asset_id"):
                    sync_audio_items.append({
                        "asset_id": br_info["asset_id"],
                        "name": br_info["name"],
                        "role": "dialogue",
                        "lane": audio_lane_cursor,
                        "timeline_start": sync_cursor,
                        "source_start": 0,
                        "duration": dur_tl,
                        "path": br_info["path"],
                        "audible": True,
                        "gain_db": 0.0,
                        "fade_in_sec": 0.0,
                        "fade_out_sec": 0.0,
                        "slot": "sync",
                    })
                sync_cursor += dur_tl
            eb_in = br_info if (br_info and br_info["mode"] in ("edit", "replace") and idx > 0) else None
            eb_out = (
                bridge_assets.get(boxes[idx + 1].id)
                if idx + 1 < len(boxes)
                else None
            )
            if eb_out is not None and eb_out["mode"] not in ("edit", "replace"):
                eb_out = None
            h_cut = 0 if (eb_in is not None and eb_in.get("audio_mode") == "keep_original") else (eb_in["right"] if eb_in else 0)
            t_cut = 0 if (eb_out is not None and eb_out.get("audio_mode") == "keep_original") else (eb_out["left"] if eb_out else 0)
            if eb_in is not None and eb_in.get("audio_mode") != "keep_original":
                dur_eb = eb_in["frames"]
                if eb_in["has_audio"] and eb_in.get("asset_id"):
                    sync_audio_items.append({
                        "asset_id": eb_in["asset_id"],
                        "name": eb_in["name"],
                        "role": "dialogue",
                        "lane": audio_lane_cursor,
                        "timeline_start": sync_cursor,
                        "source_start": 0,
                        "duration": dur_eb,
                        "path": eb_in["path"],
                        "audible": True,
                        "gain_db": 0.0,
                        "fade_in_sec": 0.0,
                        "fade_out_sec": 0.0,
                        "slot": "sync",
                    })
                sync_cursor += dur_eb
            sync_dur = max(0, ba["visible_frames"] - h_cut - t_cut)
            if not ba["disabled"] and ba["has_audio"] and ba.get("asset_id") and sync_dur > 0:
                sync_audio_items.append({
                    "asset_id": ba["asset_id"],
                    "name": ba["name"],
                    "role": "dialogue",
                    "lane": audio_lane_cursor,
                    "timeline_start": sync_cursor,
                    "source_start": ba["trim_in"] + h_cut,
                    "duration": sync_dur,
                    "path": ba["path"],
                    "audible": True,
                    "gain_db": 0.0,
                    "fade_in_sec": 0.0,
                    "fade_out_sec": 0.0,
                    "slot": "sync",
                })
            sync_cursor += sync_dur
        if sync_audio_items:
            audio_lane_cursor -= 1

    # Explicit soundtrack clips passed by caller (already resolved to file paths)
    sc_list = list(soundtrack_clips or ())
    for sc in sc_list:
        sc_path = sc.get("path")
        if not sc_path and not allow_offline_media:
            continue
        projected_segs = _project_soundtrack_segments(sc, projector, coverage_parts)
        if not projected_segs:
            continue
        if has_range:
            assert resolved_in is not None and resolved_out is not None
            if not any(out_s < resolved_out and (out_s + dur_f) > resolved_in for out_s, _, dur_f, _, _, _ in projected_segs):
                continue
        resolved_sc: str | None = None
        if sc_path:
            if folder:
                try:
                    resolved_sc = _validate_media_file(
                        folder, sc_path, f"soundtrack slot {sc.get('slot', 'audio')!r}", allow_external=True
                    )
                except ValueError as err:
                    if "escapes the sequence folder" in str(err) or not allow_offline_media:
                        raise
            elif os.path.isfile(sc_path):
                resolved_sc = os.path.abspath(sc_path)
            elif not allow_offline_media:
                raise ValueError(f"H3 Interchange: missing media file for soundtrack slot {sc.get('slot', 'audio')!r}: {sc_path}")
        slot_name = str(sc.get("slot") or f"audio{abs(audio_lane_cursor)}")
        pref_audio_fn = str(sc.get("filename") or (os.path.basename(resolved_sc) if resolved_sc else f"{slot_name}.wav"))
        max_src_end = max(src_s + src_dur_f for _, src_s, _, _, _, src_dur_f in projected_segs)
        aid = register_asset(
            f"soundtrack:{slot_name}:{resolved_sc or pref_audio_fn}",
            resolved_sc,
            os.path.basename(pref_audio_fn) if allow_offline_media else f"Soundtrack ({slot_name})",
            max(1, max_src_end),
            has_video=False,
            has_audio=True,
            audio_sample_rate=int(sc.get("sample_rate") or 48000),
            preferred_filename=pref_audio_fn,
            kind="soundtrack" if sc.get("in_full_video") else "audio_clip",
            metadata={"slot": slot_name, "in_full_video": bool(sc.get("in_full_video"))},
        )
        audible = _is_soundtrack_audible(sc, sc_list)
        gain_db = max(-60.0, min(24.0, _finite_float(sc.get("gain_db"), 0.0)))
        clip_src_start_sec = _finite_float(sc.get("source_start"), 0.0)
        span_start_sec = projected_segs[0][0] / float(FPS)
        span_end_sec = (projected_segs[-1][0] + projected_segs[-1][2]) / float(FPS)
        clamped_fin, clamped_fout = _clamp_audio_fades(
            max(0.0, _finite_float(sc.get("fade_in_sec"), 0.0)),
            max(0.0, _finite_float(sc.get("fade_out_sec"), 0.0)),
            max(0.0, span_end_sec - span_start_sec),
        )
        raw_vkfs = sc.get("volume_keyframes")
        for out_s, src_s, dur_f, is_rev, seg_speed, src_dur_f in projected_segs:
            seg_src_start_sec = src_s / float(FPS)
            item: dict[str, Any] = {
                "asset_id": aid,
                "name": f"Soundtrack ({slot_name})",
                "slot": slot_name,
                "role": str(sc.get("role") or "music"),
                "in_full_video": bool(sc.get("in_full_video")),
                "lane": audio_lane_cursor,
                "timeline_start": out_s,
                "source_start": src_s,
                "duration": dur_f,
                "path": resolved_sc,
                "audible": audible,
                "gain_db": gain_db,
                "fade_in_sec": clamped_fin,
                "fade_out_sec": clamped_fout,
                "volume_keyframes": list(raw_vkfs) if isinstance(raw_vkfs, list) else None,
                "span_start_sec": span_start_sec,
                "span_end_sec": span_end_sec,
                "source_offset_sec": seg_src_start_sec - clip_src_start_sec,
            }
            if abs(seg_speed - 1.0) > 1e-9:
                item["speed"] = seg_speed
                item["source_duration"] = src_dur_f
            if is_rev:
                item["reverse"] = True
                item.setdefault("source_duration", src_dur_f)
            connected_audio.append(item)
        audio_lane_cursor -= 1

    markers_out: list[dict[str, Any]] = []
    for mk in getattr(parsed, "markers", None) or ():
        if not isinstance(mk, dict):
            continue
        frame = mk.get("frame")
        if type(frame) is not int or frame < 0:
            continue
        label_str = str(mk.get("label") or "")
        color_str = str(mk.get("color") or "#4EA1F3")
        entry: dict[str, Any] = {
            "id": str(mk.get("id") or ""),
            "timeline_frame": frame,
            "frame": projector.to_output(frame),
            "label": label_str,
            "color": color_str,
            "otio_color": marker_color_to_otio(color_str),
            "is_chapter": label_str.strip().lower().startswith("chapter"),
        }
        notes = str(mk.get("notes") or "").strip()
        if notes:
            entry["notes"] = notes
        markers_out.append(entry)
    markers_out.sort(key=lambda item: item["frame"])

    captions_out: list[dict[str, Any]] = []
    if include_captions or getattr(parsed, "timed_text", None) or getattr(parsed, "text_lanes", None):
        captions_out = _resolve_output_captions(parsed, projector, coverage_parts)

    loop_trim_applied = False
    if apply_loop_trim and not has_range and total_tl_frames > 1:
        try:
            from . import timeline as _rules
            if isinstance(parsed, _rules.Timeline) and _rules.is_loop_trim_active(parsed):
                loop_trim_applied = True
        except Exception:
            loop_trim_applied = False
    if loop_trim_applied:
        total_tl_frames -= 1
        for lst in (spine_items, connected_video, sync_audio_items, connected_audio):
            trimmed_lst: list[dict[str, Any]] = []
            for it in lst:
                if it["timeline_start"] >= total_tl_frames:
                    continue
                if it["timeline_start"] + it["duration"] > total_tl_frames:
                    it = dict(it)
                    it["duration"] = total_tl_frames - it["timeline_start"]
                if it["duration"] > 0:
                    trimmed_lst.append(it)
            lst[:] = trimmed_lst

    if has_range:
        assert resolved_in is not None and resolved_out is not None
        if resolved_out > total_tl_frames:
            raise ValueError(
                f"H3 Interchange: export range out_frame ({resolved_out}) exceeds timeline length ({total_tl_frames} frames)."
            )

        # 1. Project primary spine (clips, bridges, gaps) onto [resolved_in, resolved_out)
        sliced_spine: list[dict[str, Any]] = []
        old_to_new_idx: dict[int, int] = {}
        for old_idx, item in enumerate(spine_items):
            item_start = item["timeline_start"]
            item_end = item_start + item["duration"]
            lo = max(resolved_in, item_start)
            hi = min(resolved_out, item_end)
            if hi <= lo:
                continue
            lead_trim = lo - item_start
            trail_trim = item_end - hi
            new_dur = hi - lo
            new_item = dict(item)
            new_item["timeline_start"] = lo - resolved_in
            new_item["duration"] = new_dur
            if new_item["kind"] != "gap":
                new_src_start, new_src_dur = _slice_item_source(item, lead_trim, trail_trim, new_dur)
                new_item["source_start"] = new_src_start
                if new_src_dur is not None:
                    new_item["source_duration"] = new_src_dur
                if lead_trim > 0:
                    new_item["audio_offset_in"] = 0
                    new_item["audio_crossfade"] = 0
                if trail_trim > 0:
                    new_item["audio_offset_out"] = 0
            old_to_new_idx[old_idx] = len(sliced_spine)
            sliced_spine.append(new_item)

        # Clear J/L audio offsets whose neighbor clip across the cut was dropped,
        # and clamp surviving adjacent pairs against trimmed neighbor durations.
        for old_idx, new_idx in old_to_new_idx.items():
            cur = sliced_spine[new_idx]
            if cur["kind"] == "gap":
                continue
            if (old_idx - 1) not in old_to_new_idx:
                cur["audio_offset_in"] = 0
                cur["audio_crossfade"] = 0
            if (old_idx + 1) not in old_to_new_idx:
                cur["audio_offset_out"] = 0

        for old_idx, new_idx in old_to_new_idx.items():
            next_old = old_idx + 1
            if next_old not in old_to_new_idx:
                continue
            prev_item = sliced_spine[new_idx]
            next_item = sliced_spine[old_to_new_idx[next_old]]
            if prev_item["kind"] == "gap" or next_item["kind"] == "gap":
                continue
            ao = int(next_item.get("audio_offset_in") or 0)
            if ao < 0:
                clamped_ao = max(ao, -int(prev_item["duration"]))
                prev_item["audio_offset_out"] = clamped_ao
                next_item["audio_offset_in"] = clamped_ao
            elif ao > 0:
                clamped_ao = min(ao, int(next_item["duration"]))
                prev_item["audio_offset_out"] = clamped_ao
                next_item["audio_offset_in"] = clamped_ao
            axf = int(next_item.get("audio_crossfade") or 0)
            if axf > 0:
                next_item["audio_crossfade"] = min(axf, int(prev_item["duration"]), int(next_item["duration"]))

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
            lead_trim = lo - vc_start
            trail_trim = vc_end - hi
            new_dur = hi - lo
            new_vc = dict(vc)
            new_vc["timeline_start"] = lo - resolved_in
            new_vc["duration"] = new_dur
            new_src_start, new_src_dur = _slice_item_source(vc, lead_trim, trail_trim, new_dur)
            new_vc["source_start"] = new_src_start
            if new_src_dur is not None:
                new_vc["source_duration"] = new_src_dur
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
            lead_trim = lo - ac_start
            trail_trim = ac_end - hi
            new_dur = hi - lo
            new_ac = dict(ac)
            new_ac["timeline_start"] = lo - resolved_in
            new_ac["duration"] = new_dur
            orig_src_start = int(ac.get("source_start", 0) or 0)
            new_src_start, new_src_dur = _slice_item_source(ac, lead_trim, trail_trim, new_dur)
            src_delta = new_src_start - orig_src_start
            new_ac["source_start"] = new_src_start
            if new_src_dur is not None:
                new_ac["source_duration"] = new_src_dur
            if "source_offset_sec" in ac and ac["source_offset_sec"] is not None:
                new_ac["source_offset_sec"] = ac["source_offset_sec"] + (src_delta / float(FPS))
            if "span_start_sec" in ac:
                new_ac["span_start_sec"] = ac["span_start_sec"] - (resolved_in / float(FPS))
            if "span_end_sec" in ac:
                new_ac["span_end_sec"] = ac["span_end_sec"] - (resolved_in / float(FPS))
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

        # 6. Filter and rebase user markers & captions
        sliced_markers: list[dict[str, Any]] = [
            {**mk, "frame": mk["frame"] - resolved_in}
            for mk in markers_out
            if resolved_in <= mk["frame"] < resolved_out
        ]
        sliced_captions: list[dict[str, Any]] = []
        for cue in captions_out:
            lo = max(resolved_in, cue["start_frame"])
            hi = min(resolved_out, cue["end_frame"])
            if hi <= lo:
                continue
            new_sf = lo - resolved_in
            new_ef = hi - resolved_in
            sliced_captions.append({
                **cue,
                "index": len(sliced_captions) + 1,
                "start_frame": new_sf,
                "end_frame": new_ef,
                "start_sec": round(new_sf / float(FPS), 4),
                "end_sec": round(new_ef / float(FPS), 4),
            })

        # Validate media and register assets strictly for boxes/bridges surviving inside [resolved_in, resolved_out)
        # before registering dropped-neighbor audio-only spillover assets so dedupe_shared_media preserves hasVideo=1.
        for item in (*sliced_spine, *sliced_connected_video):
            if item["kind"] == "clip":
                ba = _ensure_box_asset(item["box_id"])
                item["asset_id"] = ba["asset_id"]
                item["path"] = ba["path"]
            elif item["kind"] == "bridge":
                br_info = _ensure_bridge_asset(item["box_id"])
                item["asset_id"] = br_info["asset_id"]
                item["path"] = br_info["path"]

        # 7. Preserve cross-boundary J/L audio spillover across dropped range neighbors
        # Bounded to real media handles (#572), aligned to source frames for retimed/reversed clips (#583),
        # and suppressed when soundtrack or split sync audio mutes primary spine dialogue.
        if old_to_new_idx and not soundtrack_active and not sync_audio_items:
            def _clip_handle_info(clip_item: dict[str, Any]) -> tuple[float, bool, int, int, int, int, int, int]:
                c_speed = float(clip_item.get("speed", 1.0) or 1.0)
                c_rev = bool(clip_item.get("reverse", False))
                c_src_start = int(clip_item.get("source_start", 0) or 0)
                c_src_dur = int(clip_item.get("source_duration", clip_item["duration"]) or clip_item["duration"])
                c_src_end = c_src_start + c_src_dur
                c_src_frames = int(clip_item.get("source_frames") or c_src_end)
                if c_rev:
                    head_src = max(0, c_src_frames - c_src_end)
                    tail_src = max(0, c_src_start)
                else:
                    head_src = max(0, c_src_start)
                    tail_src = max(0, c_src_frames - c_src_end)
                return c_speed, c_rev, c_src_start, c_src_end, c_src_frames, head_src, tail_src, c_src_dur

            first_old = min(old_to_new_idx)
            prev_old = first_old - 1
            if (
                prev_old >= 0
                and spine_items[prev_old]["kind"] == "clip"
                and spine_items[first_old]["kind"] == "clip"
                and not spine_items[prev_old].get("disabled")
                and not spine_items[first_old].get("disabled")
                and spine_items[prev_old]["timeline_start"] + spine_items[prev_old]["duration"]
                == spine_items[first_old]["timeline_start"]
            ):
                prev_orig = spine_items[prev_old]
                first_orig = spine_items[first_old]
                ao_in = int(first_orig.get("audio_offset_in") or 0)
                if ao_in > 0:
                    p_speed, p_rev, p_src_start, p_src_end, p_src_frames, _, avail_tail_src, _ = _clip_handle_info(prev_orig)
                    avail_tail_tl = avail_tail_src if p_speed == 1.0 else int(math.floor(avail_tail_src / p_speed))
                    cut_frame = first_orig["timeline_start"]
                    eff_ao = min(ao_in, int(first_orig["duration"]), avail_tail_tl)
                    spill_dur = min(resolved_out, cut_frame + eff_ao) - resolved_in
                    if spill_dur > 0:
                        lead_trim = max(0, resolved_in - cut_frame)
                        lead_src = _scale_signed_offset(lead_trim, p_speed)
                        spill_src_dur = min(
                            max(1, _scale_signed_offset(spill_dur, p_speed)),
                            max(0, avail_tail_src - lead_src),
                        )
                        if spill_src_dur > 0:
                            spill_asset = _try_ensure_box_audio_asset(prev_orig["box_id"])
                            if spill_asset is not None:
                                cur = sliced_spine[old_to_new_idx[first_old]]
                                cur["audio_offset_in"] = spill_dur
                                orig_axf = int(first_orig.get("audio_crossfade") or 0)
                                if orig_axf > 0 and spill_dur < int(cur["duration"]):
                                    f_speed, _, _, _, _, f_head_src, _, _ = _clip_handle_info(first_orig)
                                    f_head_tl = f_head_src if f_speed == 1.0 else int(math.floor(f_head_src / f_speed))
                                    rem_tail_tl = max(0, avail_tail_tl - eff_ao)
                                    real_overlap_tl = min(spill_dur, eff_ao + f_head_tl) + min(
                                        int(cur["duration"]) - spill_dur, rem_tail_tl
                                    )
                                    clamped_axf = min(orig_axf, int(cur["duration"]), real_overlap_tl)
                                    if clamped_axf > 0:
                                        cur["audio_crossfade"] = clamped_axf
                                if p_rev:
                                    spill_src_end = max(0, p_src_start - lead_src)
                                    spill_src_start = max(0, spill_src_end - spill_src_dur)
                                else:
                                    spill_src_start = max(
                                        0,
                                        min(p_src_end + lead_src, max(0, p_src_frames - spill_src_dur)),
                                    )
                                spill_entry: dict[str, Any] = {
                                    "asset_id": spill_asset["asset_id"],
                                    "name": f"{spill_asset['name']} (L-cut Audio)",
                                    "role": "dialogue",
                                    "lane": audio_lane_cursor,
                                    "timeline_start": 0,
                                    "source_start": spill_src_start,
                                    "source_duration": spill_src_dur,
                                    "duration": spill_dur,
                                    "speed": p_speed,
                                    "reverse": p_rev,
                                    "path": spill_asset["path"],
                                    "audible": True,
                                    "gain_db": 0.0,
                                    "fade_in_sec": 0.0,
                                    "fade_out_sec": 0.0,
                                }
                                sliced_connected_audio.append(spill_entry)
                                audio_lane_cursor -= 1

            last_old = max(old_to_new_idx)
            next_old = last_old + 1
            if (
                next_old < len(spine_items)
                and spine_items[last_old]["kind"] == "clip"
                and spine_items[next_old]["kind"] == "clip"
                and not spine_items[last_old].get("disabled")
                and not spine_items[next_old].get("disabled")
                and spine_items[last_old]["timeline_start"] + spine_items[last_old]["duration"]
                == spine_items[next_old]["timeline_start"]
            ):
                last_orig = spine_items[last_old]
                next_orig = spine_items[next_old]
                ao_out = int(next_orig.get("audio_offset_in") or 0)
                if ao_out < 0:
                    n_speed, n_rev, n_src_start, n_src_end, n_src_frames, avail_head_src, _, _ = _clip_handle_info(next_orig)
                    avail_head_tl = avail_head_src if n_speed == 1.0 else int(math.floor(avail_head_src / n_speed))
                    cut_frame = next_orig["timeline_start"]
                    eff_ao = max(ao_out, -int(last_orig["duration"]), -avail_head_tl)
                    spill_start = max(resolved_in, cut_frame + eff_ao)
                    spill_dur = resolved_out - spill_start
                    if spill_dur > 0:
                        before_cut = max(0, cut_frame - spill_start)
                        before_cut_src = _scale_signed_offset(before_cut, n_speed)
                        spill_src_dur = min(
                            max(1, _scale_signed_offset(spill_dur, n_speed)),
                            avail_head_src,
                        )
                        if spill_src_dur > 0:
                            spill_asset = _try_ensure_box_audio_asset(next_orig["box_id"])
                            if spill_asset is not None:
                                cur = sliced_spine[old_to_new_idx[last_old]]
                                cur["audio_offset_out"] = -spill_dur
                                if n_rev:
                                    spill_src_end = min(n_src_frames, n_src_end + before_cut_src)
                                    spill_src_start = max(0, spill_src_end - spill_src_dur)
                                else:
                                    spill_src_start = max(
                                        0,
                                        min(n_src_start - before_cut_src, max(0, n_src_frames - spill_src_dur)),
                                    )
                                spill_entry = {
                                    "asset_id": spill_asset["asset_id"],
                                    "name": f"{spill_asset['name']} (J-cut Audio)",
                                    "role": "dialogue",
                                    "lane": audio_lane_cursor,
                                    "timeline_start": spill_start - resolved_in,
                                    "source_start": spill_src_start,
                                    "source_duration": spill_src_dur,
                                    "duration": spill_dur,
                                    "speed": n_speed,
                                    "reverse": n_rev,
                                    "path": spill_asset["path"],
                                    "audible": True,
                                    "gain_db": 0.0,
                                    "fade_in_sec": 0.0,
                                    "fade_out_sec": 0.0,
                                }
                                sliced_connected_audio.append(spill_entry)
                                audio_lane_cursor -= 1

        spine_items = sliced_spine
        transitions_out = sliced_transitions
        connected_video = sliced_connected_video
        connected_audio = sliced_connected_audio
        overlap_switches_out = sliced_switches
        markers_out = sliced_markers
        captions_out = sliced_captions
        total_tl_frames = resolved_out - resolved_in

    # Optional exported stems (already sliced to the active range when range export is used)
    for st in stems or ():
        st_path = st.get("path") or (os.path.join(folder, st["file"]) if st.get("file") else None)
        if not st_path:
            continue
        resolved_st = _validate_media_file(folder, st_path, f"audio stem {st.get('role', 'mix')!r}")
        role = str(st.get("role") or "dialogue")
        fcpxml_role = (
            "dialogue"
            if role == "generated"
            else ("music" if role.startswith(("soundtrack_", "audio")) else "effects")
        )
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
            for item in (*spine_items, *connected_video, *sync_audio_items, *connected_audio)
            if item.get("asset_id")
        }
        emitted_assets = [a for a in emitted_assets if a["id"] in used_asset_ids]

    max_video_lane = max((int(c["lane"]) for c in connected_video), default=0)
    resolved_name = name or "H3 Timeline"
    resolved_slug = sanitize_slug(slug or resolved_name, "timeline")
    return {
        "name": resolved_name,
        "slug": resolved_slug,
        "folder": folder,
        "media_path_mode": media_path_mode,
        "fps": out_fps,
        "width": out_w,
        "height": out_h,
        "total_tl_frames": total_tl_frames,
        "in_frame": resolved_in,
        "out_frame": resolved_out,
        "assets": emitted_assets,
        "spine": spine_items,
        "connected_video": connected_video,
        "sync_audio": sync_audio_items,
        "connected_audio": connected_audio,
        "transitions": transitions_out,
        "overlap_switches": overlap_switches_out,
        "markers": markers_out,
        "captions": captions_out,
        "max_video_lane": max_video_lane,
        "soundtrack_active": bool(soundtrack_active),
        "loop_trim": bool(loop_trim_applied),
        "track_mode": bool(is_multitrack),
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


def _bundle_rel_uri(archive_path: str) -> str:
    clean = archive_path.lstrip("./")
    parts = "/".join(quote(seg, safe="") for seg in clean.split("/") if seg)
    return f"./{parts}"


def _asset_src_uri(asset: dict[str, Any], *, relative_media: bool = False) -> str:
    if relative_media or not asset.get("path"):
        return _bundle_rel_uri(asset["archive_path"])
    return asset["src"]


def _otio_target_url(
    asset: dict[str, Any],
    *,
    relative_media: bool = False,
    media_path_mode: str = "absolute",
) -> str:
    if relative_media or not asset.get("path"):
        return asset["archive_path"].lstrip("./")
    src = asset.get("src")
    if isinstance(src, str) and src:
        if media_path_mode == "relative" and src.startswith("file://"):
            return asset["archive_path"].lstrip("./")
        return src
    if media_path_mode == "relative":
        return asset["archive_path"].lstrip("./")
    return Path(asset["path"]).resolve().as_uri()


def _render_fcpxml(
    model: dict[str, Any],
    *,
    relative_media: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Serialize a canonical interchange model to FCPXML 1.11 and summary stats."""
    fps = model["fps"]
    fmt_id = "r1"
    f_dur = frame_duration_str(fps)
    has_split_sync = bool(model.get("sync_audio"))
    soundtrack_active = bool(model.get("soundtrack_active"))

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
        ET.SubElement(
            asset_el,
            "media-rep",
            {"kind": "original-media", "src": _asset_src_uri(asset, relative_media=relative_media)},
        )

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
    # Index connected video, sync audio, & soundtrack/stem audio clips by their anchor spine element
    connected_by_anchor: dict[int, list[tuple[str, dict[str, Any]]]] = {}
    if model["spine"]:
        for vc in model["connected_video"]:
            aidx = _find_anchor_index(model["spine"], vc["timeline_start"])
            connected_by_anchor.setdefault(aidx, []).append(("video", vc))
        for sa in model.get("sync_audio") or ():
            aidx = _find_anchor_index(model["spine"], sa["timeline_start"])
            connected_by_anchor.setdefault(aidx, []).append(("audio", sa))
        for ac in model["connected_audio"]:
            aidx = _find_anchor_index(model["spine"], ac["timeline_start"])
            connected_by_anchor.setdefault(aidx, []).append(("audio", ac))

    # Index overlap switches by `to` clip id
    switches_by_clip: dict[str, list[dict[str, Any]]] = {}
    for sw in model["overlap_switches"]:
        switches_by_clip.setdefault(sw["to"], []).append(sw)

    # Index captions by covering spine element (placed on lane = max_video_lane + 1 to never collide with V2+)
    caption_lane = int(model.get("max_video_lane", 0)) + 1
    captions_by_anchor: dict[int, list[dict[str, Any]]] = {}
    if model["spine"]:
        for cue in model.get("captions") or ():
            aidx = _find_anchor_index(model["spine"], cue["start_frame"])
            captions_by_anchor.setdefault(aidx, []).append(cue)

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

        is_gap_el = item["kind"] == "gap" or (
            item["kind"] == "clip" and item.get("disabled") and not item.get("asset_id")
        )
        parent_src_start = 0 if is_gap_el else item.get("source_start", 0)

        if is_gap_el:
            gap_name = item["name"] if item["kind"] == "gap" else f"{item['name']} (Disabled)"
            el = ET.SubElement(
                spine,
                "gap",
                {
                    "name": gap_name,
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
            if item.get("disabled"):
                attrs["enabled"] = "0"
            # Apply J/L audio split offsets (FCPXML 1.11 audioStart / audioDuration)
            item_speed = float(item.get("speed", 1.0) or 1.0)
            item_reverse = bool(item.get("reverse", False))
            ao_in = int(item.get("audio_offset_in") or 0)
            ao_out = int(item.get("audio_offset_out") or 0)
            axf = int(item.get("audio_crossfade") or 0)
            audio_eclipsed = False
            if item.get("has_audio") and (ao_in != 0 or ao_out != 0):
                src_start_tl = int(item.get("source_start", 0) or 0)
                if item_speed == 1.0 and not item_reverse:
                    # Shift audio start by ao_in (negative = J-cut earlier, positive = L-cut later)
                    a_start_tl = max(0, src_start_tl + ao_in)
                    # Shift audio end by ao_out (negative = J-cut shorter, positive = L-cut longer)
                    a_end_tl = src_start_tl + item["duration"] + ao_out
                else:
                    src_dur_tl = int(item.get("source_duration", item["duration"]) or item["duration"])
                    src_end_tl = src_start_tl + src_dur_tl
                    src_frames = (
                        int(item["source_frames"])
                        if item.get("source_frames") is not None
                        else src_end_tl
                    )
                    ao_in_src = _scale_signed_offset(ao_in, item_speed)
                    ao_out_src = _scale_signed_offset(ao_out, item_speed)
                    if item_reverse:
                        # Reversed playback maps timeline head to src_end_tl and tail to src_start_tl.
                        a_start_tl = min(src_frames, max(0, src_start_tl - ao_out_src))
                        a_end_tl = min(src_frames, max(0, src_end_tl - ao_in_src))
                    else:
                        a_start_tl = min(src_frames, max(0, src_start_tl + ao_in_src))
                        a_end_tl = min(src_frames, max(0, src_end_tl + ao_out_src))
                if a_end_tl <= a_start_tl:
                    audio_eclipsed = True
                else:
                    a_dur_tl = a_end_tl - a_start_tl
                    attrs["audioStart"] = rational_time(_scale_frames(a_start_tl, fps), fps)
                    attrs["audioDuration"] = rational_time(_scale_frames(a_dur_tl, fps), fps)
            el = ET.SubElement(spine, "asset-clip", attrs)
            # FCPXML 1.11 DTD requires <note> before <timeMap> inside <asset-clip>.
            if axf > 0:
                note_el = ET.SubElement(el, "note")
                note_el.text = f"audio_crossfade={axf}f"
            if item_speed != 1.0 or item_reverse:
                src_dur_out = _scale_frames(item.get("source_duration", item["duration"]), fps)
                src_end_out = out_src_start + src_dur_out
                tm = ET.SubElement(el, "timeMap")
                if item_reverse:
                    ET.SubElement(tm, "timept", {"time": "0s", "value": rational_time(src_end_out, fps), "interp": "linear"})
                    ET.SubElement(tm, "timept", {"time": rational_time(out_dur, fps), "value": rational_time(out_src_start, fps), "interp": "linear"})
                else:
                    ET.SubElement(tm, "timept", {"time": "0s", "value": rational_time(out_src_start, fps), "interp": "linear"})
                    ET.SubElement(tm, "timept", {"time": rational_time(out_dur, fps), "value": rational_time(src_end_out, fps), "interp": "linear"})
            if audio_eclipsed or (item.get("has_audio") and (has_split_sync or soundtrack_active)):
                ET.SubElement(el, "adjust-volume", {"amount": "-96dB"})

        # Attach connected clips anchored to this spine element BEFORE <caption> and <marker> children
        # (FCPXML 1.11 DTD requires connected clips & captions to precede marker elements).
        for kind_tag, child in connected_by_anchor.get(idx, ()):
            if kind_tag == "video" and child.get("disabled") and not child.get("asset_id"):
                continue
            parent_rel_tl = parent_src_start + (child["timeline_start"] - item["timeline_start"])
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
                c_attrs["audioRole"] = child["role"]
                if child.get("audible") is False:
                    c_attrs["enabled"] = "0"
            else:
                if child.get("has_audio"):
                    c_attrs["audioRole"] = "dialogue"
                if child.get("disabled"):
                    c_attrs["enabled"] = "0"
            child_el = ET.SubElement(el, "asset-clip", c_attrs)
            if kind_tag == "audio":
                c_speed = float(child.get("speed", 1.0) or 1.0)
                c_reverse = bool(child.get("reverse", False))
                if c_speed != 1.0 or c_reverse:
                    c_src_dur = _scale_frames(child.get("source_duration", child["duration"]), fps)
                    c_src_end = child_src_start + c_src_dur
                    tm = ET.SubElement(child_el, "timeMap")
                    if c_reverse:
                        ET.SubElement(tm, "timept", {"time": "0s", "value": rational_time(c_src_end, fps), "interp": "linear"})
                        ET.SubElement(tm, "timept", {"time": rational_time(child_dur, fps), "value": rational_time(child_src_start, fps), "interp": "linear"})
                    else:
                        ET.SubElement(tm, "timept", {"time": "0s", "value": rational_time(child_src_start, fps), "interp": "linear"})
                        ET.SubElement(tm, "timept", {"time": rational_time(child_dur, fps), "value": rational_time(c_src_end, fps), "interp": "linear"})
                gain_db = _finite_float(child.get("gain_db"), 0.0)
                seg_start_sec = child["timeline_start"] / float(FPS)
                seg_end_sec = (child["timeline_start"] + child["duration"]) / float(FPS)
                span_start_sec = _finite_float(child.get("span_start_sec"), seg_start_sec)
                span_end_sec = _finite_float(child.get("span_end_sec"), seg_end_sec)
                fin_sec, fout_sec = _clamp_audio_fades(
                    _finite_float(child.get("fade_in_sec"), 0.0),
                    _finite_float(child.get("fade_out_sec"), 0.0),
                    max(0.0, span_end_sec - span_start_sec),
                )
                kfs = _piece_volume_keyframes(
                    seg_start_sec,
                    seg_end_sec,
                    span_start_sec,
                    span_end_sec,
                    gain_db,
                    fin_sec,
                    fout_sec,
                    child.get("volume_keyframes"),
                    child_src_start,
                    child_dur,
                    fps,
                    source_offset_sec=child.get("source_offset_sec"),
                    reverse=c_reverse,
                    speed=c_speed,
                )
                has_gain = abs(gain_db) > 1e-9
                if has_gain or kfs:
                    gain_str = _format_db(gain_db)
                    vol_el = ET.SubElement(child_el, "adjust-volume", {"amount": gain_str})
                    if kfs:
                        param = ET.SubElement(vol_el, "param", {"name": "amount"})
                        kf_anim = ET.SubElement(param, "keyframeAnimation")
                        for kf_time, kf_val in kfs:
                            ET.SubElement(
                                kf_anim,
                                "keyframe",
                                {"time": rational_time(kf_time, fps), "value": kf_val},
                            )
            elif kind_tag == "video":
                c_speed = float(child.get("speed", 1.0) or 1.0)
                c_reverse = bool(child.get("reverse", False))
                if c_speed != 1.0 or c_reverse:
                    c_src_dur = _scale_frames(child.get("source_duration", child["duration"]), fps)
                    c_src_end = child_src_start + c_src_dur
                    tm = ET.SubElement(child_el, "timeMap")
                    if c_reverse:
                        ET.SubElement(tm, "timept", {"time": "0s", "value": rational_time(c_src_end, fps), "interp": "linear"})
                        ET.SubElement(tm, "timept", {"time": rational_time(child_dur, fps), "value": rational_time(child_src_start, fps), "interp": "linear"})
                    else:
                        ET.SubElement(tm, "timept", {"time": "0s", "value": rational_time(child_src_start, fps), "interp": "linear"})
                        ET.SubElement(tm, "timept", {"time": rational_time(child_dur, fps), "value": rational_time(c_src_end, fps), "interp": "linear"})
                covering_switches = sorted(
                    (
                        sw
                        for sw in switches_by_clip.get(child.get("box_id", ""), ())
                        if child["timeline_start"] <= sw["at"] < child["timeline_start"] + child["duration"]
                    ),
                    key=lambda sw: sw["at"],
                )
                blend_kfs: list[tuple[int, str]] = []
                for sw in covering_switches:
                    if sw["fade"] > 0:
                        sw_rel = _scale_frames(
                            child["source_start"] + (sw["at"] - child["timeline_start"]), fps
                        )
                        fade_start = max(0, sw_rel - _scale_frames(sw["fade"] // 2, fps))
                        fade_end = fade_start + max(1, _scale_frames(sw["fade"], fps))
                        blend_kfs.append((fade_start, "0"))
                        blend_kfs.append((fade_end, "1"))
                if blend_kfs:
                    blend_el = ET.SubElement(child_el, "adjust-blend", {"amount": "1.0"})
                    param = ET.SubElement(blend_el, "param", {"name": "Opacity"})
                    kf_anim = ET.SubElement(param, "keyframeAnimation")
                    for kf_time, kf_val in blend_kfs:
                        ET.SubElement(
                            kf_anim,
                            "keyframe",
                            {"time": rational_time(kf_time, fps), "value": kf_val},
                        )
                for sw in covering_switches:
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

        # Attach connected captions on lane = max_video_lane + 1 with valid FCPXML 1.11 <text-style-def>
        for cue in captions_by_anchor.get(idx, ()):
            dur_tl = max(1, int(cue["end_frame"]) - int(cue["start_frame"]))
            parent_rel_tl = parent_src_start + (int(cue["start_frame"]) - item["timeline_start"])
            cap_offset_out = _scale_frames(max(0, parent_rel_tl), fps)
            cap_dur_out = max(1, _scale_frames(dur_tl, fps))
            style_id = f"ts{cue['index']}"
            cap_el = ET.SubElement(
                el,
                "caption",
                {
                    "lane": str(caption_lane),
                    "offset": rational_time(cap_offset_out, fps),
                    "name": cue["text"][:48],
                    "start": "0s",
                    "duration": rational_time(cap_dur_out, fps),
                    "role": "iTT?captionFormat=ITT.en",
                },
            )
            txt_el = ET.SubElement(cap_el, "text")
            ts_el = ET.SubElement(txt_el, "text-style", {"ref": style_id})
            ts_el.text = cue["text"]
            tsd_el = ET.SubElement(cap_el, "text-style-def", {"id": style_id})
            ET.SubElement(
                tsd_el,
                "text-style",
                {
                    "font": "Helvetica",
                    "fontSize": "36",
                    "fontColor": "1 1 1 1",
                    "alignment": "center",
                },
            )

        # Attach overlap switch markers if this spine clip is targeted (after connected clips/captions per DTD)
        for sw in switches_by_clip.get(item.get("box_id", ""), ()):
            if not (item["timeline_start"] <= sw["at"] < item["timeline_start"] + item["duration"]):
                continue
            sw_rel = _scale_frames(parent_src_start + (sw["at"] - item["timeline_start"]), fps)
            ET.SubElement(
                el,
                "marker",
                {
                    "start": rational_time(max(0, sw_rel), fps),
                    "duration": rational_time(max(1, _scale_frames(sw["fade"] or 1, fps)), fps),
                    "value": f"Overlap Switch: {sw['from']} -> {sw['to']} (fade={sw['fade']}f, sound={sw['sound']})",
                },
            )

        # Attach user timeline markers anchored to this spine element (after connected clips/captions per DTD)
        for mk in markers_by_anchor.get(idx, ()):
            max_tl = item["timeline_start"] + max(0, item["duration"] - 1)
            clamped_tl = min(max(mk["frame"], item["timeline_start"]), max_tl)
            mk_rel = _scale_frames(parent_src_start + (clamped_tl - item["timeline_start"]), fps)
            mk_label = str(mk.get("label") or "").strip() or str(mk.get("id") or "").strip() or "Marker"
            if mk.get("is_chapter"):
                cm_attrs = {
                    "start": rational_time(max(0, mk_rel), fps),
                    "duration": rational_time(max(1, _scale_frames(1, fps)), fps),
                    "value": mk_label,
                    "posterOffset": "0s",
                }
                ET.SubElement(el, "chapter-marker", cm_attrs)
            else:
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
        "clips": sum(1 for s in model["spine"] if s["kind"] != "gap" and s.get("asset_id"))
        + sum(1 for c in model["connected_video"] if c.get("asset_id")),
        "tracks": model["track_count"],
        "transitions": len(model["transitions"]),
        "audio_clips": len(model["connected_audio"]) + len(model.get("sync_audio") or ()),
        "markers": emitted_markers,
        "captions": len(model.get("captions") or ()),
        "duration_frames": total_out_frames,
        "in_frame": model.get("in_frame"),
        "out_frame": model.get("out_frame"),
    }
    return xml_text, stats


def build_fcpxml(
    folder: str | None,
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
    return _render_fcpxml(model, relative_media=False)


def _render_edl(
    model: dict[str, Any],
    *,
    start_tc_frames: int = 0,
    media_path_mode: str | None = None,
    relative_media: bool = False,
    include_audio_events: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Serialize a canonical interchange model to CMX 3600 EDL and summary stats."""
    fps = model["fps"]
    folder = model.get("folder")
    path_mode = media_path_mode or model.get("media_path_mode") or "absolute"
    tc_base = max(0, int(start_tc_frames or 0))
    assets_by_id = {a["id"]: a for a in model["assets"]}
    tr_by_before = {tr["before"]: tr for tr in model["transitions"]}
    markers_by_anchor: dict[int, list[dict[str, Any]]] = {}
    if model["spine"]:
        for mk in model["markers"]:
            aidx = _find_anchor_index(model["spine"], mk["frame"])
            markers_by_anchor.setdefault(aidx, []).append(mk)
    captions_by_anchor: dict[int, list[dict[str, Any]]] = {}
    if model["spine"]:
        for cue in model.get("captions") or ():
            aidx = _find_anchor_index(model["spine"], cue["start_frame"])
            captions_by_anchor.setdefault(aidx, []).append(cue)

    lines: list[str] = [
        f"TITLE: {model['name']}",
        "FCM: NON-DROP FRAME",
        "",
    ]

    event_num = 1
    dissolve_count = 0
    clip_count = 0
    emitted_markers = 0

    def _source_ref(item: dict[str, Any]) -> str:
        asset = assets_by_id.get(item.get("asset_id"))
        if relative_media and asset is not None:
            return asset["archive_path"]
        item_path = item.get("path")
        if item_path:
            if path_mode == "relative" and folder:
                return Path(os.path.relpath(item_path, folder)).as_posix()
            return Path(os.path.abspath(item_path)).as_posix()
        if asset is not None:
            return asset["archive_path"]
        return item.get("name", "offline.mp4")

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
        for cue in captions_by_anchor.get(item_idx, ()):
            c0 = frames_to_timecode(tc_base + _scale_frames(cue["start_frame"], fps), fps)
            c1 = frames_to_timecode(tc_base + _scale_frames(cue["end_frame"], fps), fps)
            one_line = re.sub(r"\s+", " ", cue["text"]).strip()
            lines.append(f"* SUBTITLE: {c0} - {c1} {one_line}")

    for idx, item in enumerate(model["spine"]):
        rec_in_f = tc_base + _scale_frames(item["timeline_start"], fps)
        dur_f = _scale_frames(item["duration"], fps)
        rec_out_f = rec_in_f + dur_f
        src_in_f = _scale_frames(item.get("source_start", 0), fps)
        item_speed = float(item.get("speed", 1.0) or 1.0)
        item_reverse = bool(item.get("reverse", False))
        src_dur_f = _scale_frames(item.get("source_duration", item["duration"]), fps)
        src_out_f = src_in_f + (src_dur_f if (item_speed != 1.0 or item_reverse) else dur_f)

        if item["kind"] == "gap" or (item["kind"] == "clip" and item.get("disabled")):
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
        has_prev_clip = (
            idx > 0
            and model["spine"][idx - 1]["kind"] == "clip"
            and not model["spine"][idx - 1].get("disabled")
        )

        is_dissolve = False
        event_src_in_f = src_in_f
        if tr is not None and has_prev_clip:
            left_f = _scale_frames(tr["left"], fps)
            max_rec_left = max(0, rec_in_f - tc_base)
            if item_speed == 1.0 and not item_reverse:
                actual_left = min(left_f, src_in_f, max_rec_left)
                d_src_in = src_in_f - actual_left
                d_src_out = src_out_f
            elif item_reverse:
                src_frames_f = (
                    _scale_frames(item["source_frames"], fps)
                    if item.get("source_frames") is not None
                    else src_out_f
                )
                avail_tail_f = max(0, src_frames_f - src_out_f)
                max_tl_from_tail = (
                    avail_tail_f if item_speed == 1.0 else int(math.floor(avail_tail_f / item_speed))
                )
                actual_left = min(left_f, max_tl_from_tail, max_rec_left)
                src_left_f = (
                    actual_left
                    if item_speed == 1.0
                    else min(avail_tail_f, math.floor(actual_left * item_speed + 0.5))
                )
                d_src_in = src_in_f
                d_src_out = src_out_f + src_left_f
            else:
                max_tl_from_src = int(math.floor(src_in_f / item_speed))
                actual_left = min(left_f, max_tl_from_src, max_rec_left)
                src_left_f = min(src_in_f, math.floor(actual_left * item_speed + 0.5))
                d_src_in = src_in_f - src_left_f
                d_src_out = src_out_f
            d_rec_in = rec_in_f - actual_left
            raw_dissolve = min(999, _scale_frames(tr["frames"], fps))
            dissolve_dur = min(raw_dissolve, max(0, rec_out_f - d_rec_in))
            if dissolve_dur > 0:
                is_dissolve = True
                event_rec_in_f = d_rec_in
                event_src_in_f = d_src_in
                lines.append(
                    f"{event_num:03d}  {reel:<8s} V     D    {dissolve_dur:03d} "
                    f"{frames_to_timecode(d_src_in, fps)} {frames_to_timecode(d_src_out, fps)} "
                    f"{frames_to_timecode(d_rec_in, fps)} {frames_to_timecode(rec_out_f, fps)}"
                )
                dissolve_count += 1
        if not is_dissolve:
            event_rec_in_f = rec_in_f
            lines.append(
                f"{event_num:03d}  {reel:<8s} V     C        "
                f"{frames_to_timecode(src_in_f, fps)} {frames_to_timecode(src_out_f, fps)} "
                f"{frames_to_timecode(rec_in_f, fps)} {frames_to_timecode(rec_out_f, fps)}"
            )

        lines.append(f"* FROM CLIP NAME: {item['name']}")
        if item_speed != 1.0 or item_reverse:
            signed_fps = (-fps * item_speed) if item_reverse else (fps * item_speed)
            lines.append(
                f"M2   {reel:<8s}       {signed_fps:05.1f}                {frames_to_timecode(event_src_in_f, fps)}"
            )
        lines.append(f"* SOURCE FILE: {_source_ref(item)}")
        if is_dissolve:
            note = tr["type"]
            if tr["type"] == "wipe":
                note = f"wipe ({tr.get('direction', 'left')})"
            lines.append(f"* COMMENT: TRANSITION {note} {tr['frames']}f")
        _append_event_markers(idx, item, event_rec_in_f)
        lines.append("")
        event_num += 1

    if include_audio_events:
        audio_lanes: dict[int, list[dict[str, Any]]] = {}
        for item in (*(model.get("sync_audio") or ()), *model["connected_audio"]):
            audio_lanes.setdefault(int(item["lane"]), []).append(item)
        chan_codes = ("AA", "A2", "A3", "A4")
        for a_idx, lane_key in enumerate(sorted(audio_lanes.keys(), reverse=True)):
            chan_code = chan_codes[min(a_idx, len(chan_codes) - 1)]
            for item in sorted(audio_lanes[lane_key], key=lambda x: x["timeline_start"]):
                dur_f = _scale_frames(item["duration"], fps)
                if dur_f <= 0 or item.get("audible") is False:
                    continue
                rec_in_f = tc_base + _scale_frames(item["timeline_start"], fps)
                rec_out_f = rec_in_f + dur_f
                src_in_f = _scale_frames(item.get("source_start", 0), fps)
                item_speed = float(item.get("speed", 1.0) or 1.0)
                item_reverse = bool(item.get("reverse", False))
                src_dur_f = _scale_frames(item.get("source_duration", item["duration"]), fps)
                src_out_f = src_in_f + (src_dur_f if (item_speed != 1.0 or item_reverse) else dur_f)
                asset = assets_by_id.get(item.get("asset_id"))
                reel = _reel_name(item.get("slot") or item["name"], event_num)
                lines.append(
                    f"{event_num:03d}  {reel:<8s} {chan_code:<5s} C        "
                    f"{frames_to_timecode(src_in_f, fps)} {frames_to_timecode(src_out_f, fps)} "
                    f"{frames_to_timecode(rec_in_f, fps)} {frames_to_timecode(rec_out_f, fps)}"
                )
                clip_disp = asset["filename"] if asset is not None else item["name"]
                lines.append(f"* FROM CLIP NAME: {clip_disp}")
                if item_speed != 1.0 or item_reverse:
                    signed_fps = (-fps * item_speed) if item_reverse else (fps * item_speed)
                    lines.append(
                        f"M2   {reel:<8s}       {signed_fps:05.1f}                {frames_to_timecode(src_in_f, fps)}"
                    )
                lines.append(f"* SOURCE FILE: {_source_ref(item)}")
                lines.append(f"* AUDIO TRACK: {item['name']} ({item.get('role', 'music')})")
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
        "captions": len(model.get("captions") or ()),
        "duration_frames": _scale_frames(model["total_tl_frames"], fps),
        "in_frame": model.get("in_frame"),
        "out_frame": model.get("out_frame"),
    }
    return edl_text, stats


def build_edl(
    folder: str | None,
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
    return _render_edl(
        model,
        start_tc_frames=start_tc_frames,
        media_path_mode=media_path_mode,
        relative_media=False,
        include_audio_events=False,
    )


def build_srt(model: dict[str, Any]) -> str:
    """Format canonical interchange model captions as standard UTF-8 SubRip (``.srt``)."""
    blocks: list[str] = []
    for idx, cue in enumerate(model.get("captions") or (), 1):
        t0 = seconds_to_srt_tc(cue["start_sec"])
        t1 = seconds_to_srt_tc(cue["end_sec"])
        blocks.append(f"{idx}\n{t0} --> {t1}\n{cue['text']}")
    return ("\n\n".join(blocks) + "\n") if blocks else ""


def _render_otio(
    model: dict[str, Any],
    *,
    relative_media: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Serialize a canonical interchange model as OpenTimelineIO ``Timeline.1`` JSON."""
    fps = float(model["fps"])
    path_mode = str(model.get("media_path_mode") or "absolute").strip().lower()
    assets_by_id = {a["id"]: a for a in model["assets"]}
    has_split_sync = bool(model.get("sync_audio"))
    soundtrack_active = bool(model.get("soundtrack_active"))

    def make_media_ref(asset_id: str | None) -> dict[str, Any]:
        asset = assets_by_id.get(asset_id) if asset_id else None
        if asset is None:
            return {"OTIO_SCHEMA": "MissingReference.1", "metadata": {}, "name": ""}
        return {
            "OTIO_SCHEMA": "ExternalReference.1",
            "available_range": otio_range(0, asset["duration_frames"], fps),
            "metadata": {
                "h3c": {
                    "asset_id": asset["key"],
                    "kind": asset["kind"],
                    "exists": asset["exists"],
                }
            },
            "name": asset["name"],
            "target_url": _otio_target_url(asset, relative_media=relative_media, media_path_mode=path_mode),
        }

    def make_gap(duration_frames: int, name: str = "") -> dict[str, Any]:
        return {
            "OTIO_SCHEMA": "Gap.1",
            "effects": [],
            "markers": [],
            "metadata": {},
            "name": name,
            "source_range": otio_range(0, duration_frames, fps),
        }

    def make_transition(name: str, in_frames: int, out_frames: int, tr_type: str = "SMPTE_Dissolve") -> dict[str, Any]:
        return {
            "OTIO_SCHEMA": "Transition.1",
            "in_offset": otio_time(in_frames, fps),
            "metadata": {},
            "name": name,
            "out_offset": otio_time(out_frames, fps),
            "transition_type": tr_type,
        }

    def make_video_effects(item: dict[str, Any]) -> list[dict[str, Any]]:
        effects: list[dict[str, Any]] = []
        spd = float(item.get("speed", 1.0) or 1.0)
        rev = bool(item.get("reverse", False))
        if abs(spd - 1.0) > 1e-6 or rev:
            effects.append({
                "OTIO_SCHEMA": "LinearTimeWarp.1",
                "effect_name": "LinearTimeWarp",
                "metadata": {
                    "h3c": {
                        "speed": spd,
                        "reverse": rev,
                        "audio_pitch_preserve": bool(item.get("audio_pitch_preserve", True)),
                    }
                },
                "name": "Reverse" if (rev and abs(spd - 1.0) <= 1e-6) else f"Speed {spd:g}x",
                "time_scalar": -spd if rev else spd,
            })
        return effects

    otio_tracks: list[dict[str, Any]] = []

    # Primary video track V1 from model["spine"] + cut transitions
    tr_after = {tr["after_index"]: tr for tr in model["transitions"]}
    v1_children: list[dict[str, Any]] = []
    for idx, item in enumerate(model["spine"]):
        dur_out = _scale_frames(item["duration"], fps)
        if dur_out <= 0:
            continue
        if item["kind"] == "gap" or (item["kind"] == "clip" and item.get("disabled") and not item.get("asset_id")):
            v1_children.append(make_gap(dur_out, item.get("name", "")))
        else:
            src_in_out = _scale_frames(item.get("source_start", 0), fps)
            clip_meta: dict[str, Any] = {
                "item_kind": "bridge" if item["kind"] == "bridge" else "box",
                "box_id": item.get("box_id"),
                "audio_enabled": bool(item.get("has_audio")) and not has_split_sync and not soundtrack_active,
            }
            if item.get("disabled"):
                clip_meta["disabled"] = True
            if item.get("audio_offset_in"):
                clip_meta["audio_offset_in"] = item["audio_offset_in"]
            if item.get("audio_offset_out"):
                clip_meta["audio_offset_out"] = item["audio_offset_out"]
            if item.get("audio_crossfade"):
                clip_meta["audio_crossfade"] = item["audio_crossfade"]
            clip_obj: dict[str, Any] = {
                "OTIO_SCHEMA": "Clip.1",
                "effects": make_video_effects(item),
                "enabled": not bool(item.get("disabled")),
                "markers": [],
                "media_reference": make_media_ref(item.get("asset_id")),
                "metadata": {"h3c": clip_meta},
                "name": item["name"],
                "source_range": otio_range(src_in_out, dur_out, fps),
            }
            v1_children.append(clip_obj)
        tr = tr_after.get(idx)
        if tr is not None:
            v1_children.append(
                make_transition(
                    _TRANSITION_LABELS.get(tr["type"], "Cross Dissolve"),
                    _scale_frames(tr["left"], fps),
                    _scale_frames(tr["right"], fps),
                )
            )
    otio_tracks.append({
        "OTIO_SCHEMA": "Track.1",
        "children": v1_children,
        "effects": [],
        "kind": "Video",
        "markers": [],
        "metadata": {"h3c": {"track_id": "v1", "lane": 0}},
        "name": "V1",
        "source_range": None,
    })

    # Higher video tracks V2..Vn from model["connected_video"] grouped by lane
    switches_to: dict[str, list[dict[str, Any]]] = {}
    switches_from: dict[str, list[dict[str, Any]]] = {}
    for sw in model["overlap_switches"]:
        switches_to.setdefault(sw["to"], []).append(sw)
        switches_from.setdefault(sw["from"], []).append(sw)

    by_vlane: dict[int, list[dict[str, Any]]] = {}
    for vc in model["connected_video"]:
        by_vlane.setdefault(int(vc["lane"]), []).append(vc)
    for lane_num in sorted(by_vlane.keys()):
        lane_clips = sorted(by_vlane[lane_num], key=lambda x: x["timeline_start"])
        v_children: list[dict[str, Any]] = []
        cursor_out = 0
        for vc in lane_clips:
            st_out = _scale_frames(vc["timeline_start"], fps)
            dur_out = _scale_frames(vc["duration"], fps)
            if dur_out <= 0:
                continue
            if st_out > cursor_out:
                v_children.append(make_gap(st_out - cursor_out))
                cursor_out = st_out
            src_in_out = _scale_frames(vc.get("source_start", 0), fps)
            sw_in = next(
                (sw for sw in switches_to.get(vc.get("box_id", ""), ()) if int(sw.get("fade") or 0) > 0),
                None,
            )
            sw_out = next(
                (sw for sw in switches_from.get(vc.get("box_id", ""), ()) if int(sw.get("fade") or 0) > 0),
                None,
            )
            if sw_in is not None:
                fi = _scale_frames(int(sw_in["fade"]), fps)
                if 0 < fi < dur_out:
                    v_children.append(make_transition("Cross Dissolve", fi // 2, fi - (fi // 2)))
            clip_meta = {
                "item_kind": "bridge" if vc["kind"] == "bridge" else "box",
                "box_id": vc.get("box_id"),
                "audio_enabled": bool(vc.get("has_audio")) and not soundtrack_active,
            }
            if vc.get("disabled"):
                clip_meta["disabled"] = True
            v_children.append({
                "OTIO_SCHEMA": "Clip.1",
                "effects": make_video_effects(vc),
                "enabled": not bool(vc.get("disabled")),
                "markers": [],
                "media_reference": make_media_ref(vc.get("asset_id")),
                "metadata": {"h3c": clip_meta},
                "name": vc["name"],
                "source_range": otio_range(src_in_out, dur_out, fps),
            })
            if sw_out is not None:
                fo = _scale_frames(int(sw_out["fade"]), fps)
                if 0 < fo < dur_out:
                    v_children.append(make_transition("Cross Dissolve", fo // 2, fo - (fo // 2)))
            cursor_out = st_out + dur_out
        otio_tracks.append({
            "OTIO_SCHEMA": "Track.1",
            "children": v_children,
            "effects": [],
            "kind": "Video",
            "markers": [],
            "metadata": {"h3c": {"track_id": lane_clips[0].get("track_id") or f"v{lane_num + 1}", "lane": lane_num}},
            "name": f"V{lane_num + 1}",
            "source_range": None,
        })

    # Audio tracks (sync_audio + connected_audio grouped by negative lane)
    audio_groups: list[tuple[str, str, str, list[dict[str, Any]]]] = []
    if model.get("sync_audio"):
        audio_groups.append(("sync_audio", "A1 (Sync Dialogue)", "dialogue", list(model["sync_audio"])))
    by_alane: dict[int, list[dict[str, Any]]] = {}
    for ac in model["connected_audio"]:
        by_alane.setdefault(int(ac["lane"]), []).append(ac)
    for lane_num in sorted(by_alane.keys(), reverse=True):
        items_in_lane = sorted(by_alane[lane_num], key=lambda x: x["timeline_start"])
        first_item = items_in_lane[0]
        slot = str(first_item.get("slot") or f"audio{abs(lane_num)}")
        role = str(first_item.get("role") or "music")
        audio_groups.append((f"audio_{slot}", first_item["name"], role, items_in_lane))

    for tid, tname, role, items_in_lane in audio_groups:
        a_children: list[dict[str, Any]] = []
        a_cur = 0
        for it in sorted(items_in_lane, key=lambda x: x["timeline_start"]):
            st_out = _scale_frames(it["timeline_start"], fps)
            dur_out = _scale_frames(it["duration"], fps)
            if dur_out <= 0:
                continue
            if st_out > a_cur:
                a_children.append(make_gap(st_out - a_cur))
                a_cur = st_out
            src_in_out = _scale_frames(it.get("source_start", 0), fps)
            a_meta: dict[str, Any] = {
                "slot": it.get("slot") or tid,
                "role": it.get("role") or role,
                "in_full_video": bool(it.get("in_full_video")),
                "gain_db": _finite_float(it.get("gain_db"), 0.0),
                "fade_in_sec": _finite_float(it.get("fade_in_sec"), 0.0),
                "fade_out_sec": _finite_float(it.get("fade_out_sec"), 0.0),
            }
            if it.get("volume_keyframes"):
                a_meta["volume_keyframes"] = it["volume_keyframes"]
            a_children.append({
                "OTIO_SCHEMA": "Clip.1",
                "effects": make_video_effects(it),
                "enabled": it.get("audible") is not False,
                "markers": [],
                "media_reference": make_media_ref(it.get("asset_id")),
                "metadata": {"h3c": a_meta},
                "name": it["name"],
                "source_range": otio_range(src_in_out, dur_out, fps),
            })
            a_cur = st_out + dur_out
        otio_tracks.append({
            "OTIO_SCHEMA": "Track.1",
            "children": a_children,
            "effects": [],
            "kind": "Audio",
            "markers": [],
            "metadata": {"h3c": {"track_id": tid, "role": role}},
            "name": tname,
            "source_range": None,
        })

    otio_markers = [
        {
            "OTIO_SCHEMA": "Marker.2",
            "color": mk.get("otio_color") or marker_color_to_otio(mk.get("color")),
            "marked_range": otio_range(_scale_frames(mk["frame"], fps), 1, fps),
            "metadata": {
                "h3c": {
                    "id": mk["id"],
                    "color": mk.get("color", "#4EA1F3"),
                    "timeline_frame": mk.get("timeline_frame", mk["frame"]),
                    "is_chapter": bool(mk.get("is_chapter")),
                    **({"notes": mk["notes"]} if mk.get("notes") else {}),
                }
            },
            "name": mk.get("label") or mk["id"] or "Marker",
        }
        for mk in model["markers"]
    ]

    total_out_frames = _scale_frames(model["total_tl_frames"], fps)
    doc = {
        "OTIO_SCHEMA": "Timeline.1",
        "global_start_time": otio_time(0, fps),
        "metadata": {
            "h3c": {
                "generator": "H3 Continuity Studio",
                "fps": fps,
                "width": model["width"],
                "height": model["height"],
                "total_frames": total_out_frames,
                "track_mode": bool(model.get("track_mode")),
                "overlap_switches": model["overlap_switches"],
                "captions": model.get("captions") or [],
                "in_frame": model.get("in_frame"),
                "out_frame": model.get("out_frame"),
            }
        },
        "name": model["name"],
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "children": otio_tracks,
            "effects": [],
            "markers": otio_markers,
            "metadata": {},
            "name": "tracks",
            "source_range": None,
        },
    }
    otio_text = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    stats = {
        "format": "otio",
        "version": "Timeline.1",
        "fps": fps,
        "width": model["width"],
        "height": model["height"],
        "clips": sum(1 for s in model["spine"] if s["kind"] != "gap" and s.get("asset_id"))
        + sum(1 for c in model["connected_video"] if c.get("asset_id")),
        "tracks": len([t for t in otio_tracks if t["kind"] == "Video"]),
        "transitions": len(model["transitions"]),
        "audio_clips": len(model["connected_audio"]) + len(model.get("sync_audio") or ()),
        "markers": len(otio_markers),
        "captions": len(model.get("captions") or ()),
        "duration_frames": total_out_frames,
        "in_frame": model.get("in_frame"),
        "out_frame": model.get("out_frame"),
    }
    return otio_text, stats


def build_otio(
    folder: str | None,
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
    """Generate an OpenTimelineIO ``Timeline.1`` JSON string and summary stats."""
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
        include_captions=True,
    )
    return _render_otio(model, relative_media=(media_path_mode == "relative"))


def _write_portable_zip_bundle(
    zf: zipfile.ZipFile,
    model: dict[str, Any],
    *,
    include_media: bool = False,
    slug: str | None = None,
    start_tc_frames: int = 0,
    include_audio_events_in_edl: bool = True,
) -> tuple[list[str], dict[str, Any]]:
    """Populate `zf` with FCPXML 1.11, OTIO Timeline.1, CMX 3600 EDL, SRT, media/manifest.json, and optional media."""
    file_slug = sanitize_slug(slug or model.get("slug") or model["name"], "timeline")
    fcpxml_str, _ = _render_fcpxml(model, relative_media=True)
    otio_str, _ = _render_otio(model, relative_media=True)
    edl_str, _ = _render_edl(
        model,
        start_tc_frames=start_tc_frames,
        relative_media=True,
        include_audio_events=include_audio_events_in_edl,
    )
    srt_str = build_srt(model)

    zf.writestr(f"{file_slug}.fcpxml", fcpxml_str.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
    zf.writestr(f"{file_slug}.otio", otio_str.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
    zf.writestr(f"{file_slug}.edl", edl_str.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
    zf.writestr(f"{file_slug}.srt", srt_str.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)

    media_entries: list[dict[str, Any]] = []
    written_archive_paths: set[str] = set()
    bundled_hashes: dict[str, str] = {}
    bundled_count = 0

    for asset in model["assets"]:
        arc_path = asset["archive_path"]
        abs_path = asset.get("path")
        bundled = False
        size_bytes = None
        sha256_hex = None
        if abs_path and os.path.isfile(abs_path):
            try:
                size_bytes = int(os.stat(abs_path).st_size)
            except OSError:
                size_bytes = None
            if include_media:
                if arc_path not in written_archive_paths:
                    ext = os.path.splitext(arc_path)[1].lower()
                    ctype = zipfile.ZIP_STORED if ext in _COMPRESSED_EXTS else zipfile.ZIP_DEFLATED
                    zinfo = zipfile.ZipInfo(arc_path)
                    zinfo.compress_type = ctype
                    hasher = hashlib.sha256()
                    with zf.open(zinfo, "w") as dest_stream, open(abs_path, "rb") as src_stream:
                        while True:
                            chunk = src_stream.read(1024 * 1024)
                            if not chunk:
                                break
                            hasher.update(chunk)
                            dest_stream.write(chunk)
                    sha256_hex = hasher.hexdigest()
                    bundled_hashes[arc_path] = sha256_hex
                    written_archive_paths.add(arc_path)
                    bundled_count += 1
                else:
                    sha256_hex = bundled_hashes.get(arc_path)
                bundled = True

        media_entries.append({
            "id": asset["key"],
            "name": asset["name"],
            "kind": asset["kind"],
            "archive_path": arc_path,
            "original_filename": asset["filename"],
            "exists_on_host": bool(asset["exists"]),
            "bundled": bundled,
            "size": size_bytes,
            "sha256": sha256_hex,
            "media_frames": asset["duration_frames"],
            "fps": model["fps"],
            "has_video": asset["has_video"],
            "has_audio": asset["has_audio"],
            "metadata": asset["metadata"],
        })

    total_out_frames = _scale_frames(model["total_tl_frames"], model["fps"])
    relocation_manifest = {
        "version": 1,
        "generator": "H3 Continuity Studio",
        "title": model["name"],
        "slug": file_slug,
        "fps": model["fps"],
        "width": model["width"],
        "height": model["height"],
        "total_frames": total_out_frames,
        "include_media": bool(include_media),
        "bundled_media_files": bundled_count,
        "interchange_files": {
            "fcpxml": f"{file_slug}.fcpxml",
            "otio": f"{file_slug}.otio",
            "edl": f"{file_slug}.edl",
            "srt": f"{file_slug}.srt",
        },
        "media": media_entries,
    }
    zf.writestr(
        "media/manifest.json",
        (json.dumps(relocation_manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        compress_type=zipfile.ZIP_DEFLATED,
    )
    return list(zf.namelist()), relocation_manifest


def build_zip(
    folder: str | None,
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
    start_tc_frames: int = 0,
    media_path_mode: str = "relative",
    in_frame: int | None = None,
    out_frame: int | None = None,
    include_media: bool = False,
) -> tuple[bytes, dict[str, Any]]:
    """Build a portable NLE `.zip` bundle in memory and return `(zip_bytes, stats)`."""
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
        include_captions=True,
        dedupe_shared_media=True,
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w") as zf:
        archive_files, reloc = _write_portable_zip_bundle(
            zf,
            model,
            include_media=include_media,
            slug=model["slug"],
            start_tc_frames=start_tc_frames,
        )
    raw = buf.getvalue()
    stats = {
        "format": "zip",
        "version": "1",
        "fps": model["fps"],
        "width": model["width"],
        "height": model["height"],
        "clips": sum(1 for s in model["spine"] if s["kind"] != "gap" and s.get("asset_id"))
        + sum(1 for c in model["connected_video"] if c.get("asset_id")),
        "tracks": model["track_count"],
        "transitions": len(model["transitions"]),
        "audio_clips": len(model["connected_audio"]) + len(model.get("sync_audio") or ()),
        "markers": len(model["markers"]),
        "captions": len(model.get("captions") or ()),
        "bundled_media_files": reloc["bundled_media_files"],
        "archive_files": archive_files,
        "duration_frames": _scale_frames(model["total_tl_frames"], model["fps"]),
        "in_frame": model.get("in_frame"),
        "out_frame": model.get("out_frame"),
    }
    return raw, stats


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
    include_media: bool = False,
) -> dict[str, Any]:
    """Build and atomically write an FCPXML 1.11, CMX 3600 EDL, OTIO Timeline.1, or portable ZIP bundle into `folder`."""
    resolved_fmt = normalize_format(fmt)
    spec = INTERCHANGE_FORMATS[resolved_fmt]
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "timeline")).strip("._") or "timeline"
    default_suffix = f"_nle_bundle{spec['extension']}" if resolved_fmt == "zip" else f"_timeline{spec['extension']}"
    out_filename = filename or f"{safe_name}{default_suffix}"
    if os.path.basename(out_filename) != out_filename:
        raise ValueError(f"H3 Interchange: output filename {out_filename!r} must not contain path separators.")
    if not out_filename.lower().endswith(spec["extension"]):
        out_filename = out_filename + spec["extension"]
    out_path = os.path.join(folder, out_filename)

    if resolved_fmt == "zip":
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
            include_captions=True,
            dedupe_shared_media=True,
        )
        with atomic_io.atomic_write_path(out_path) as tmp_path:
            with zipfile.ZipFile(tmp_path, mode="w") as zf:
                archive_files, reloc = _write_portable_zip_bundle(
                    zf,
                    model,
                    include_media=include_media,
                    slug=model["slug"],
                    start_tc_frames=start_tc_frames,
                )
        size_bytes = int(os.stat(out_path).st_size)
        stats = {
            "format": "zip",
            "version": "1",
            "fps": model["fps"],
            "width": model["width"],
            "height": model["height"],
            "clips": sum(1 for s in model["spine"] if s["kind"] != "gap" and s.get("asset_id"))
            + sum(1 for c in model["connected_video"] if c.get("asset_id")),
            "tracks": model["track_count"],
            "transitions": len(model["transitions"]),
            "audio_clips": len(model["connected_audio"]) + len(model.get("sync_audio") or ()),
            "markers": len(model["markers"]),
            "captions": len(model.get("captions") or ()),
            "bundled_media_files": reloc["bundled_media_files"],
            "archive_files": archive_files,
            "duration_frames": _scale_frames(model["total_tl_frames"], model["fps"]),
            "in_frame": model.get("in_frame"),
            "out_frame": model.get("out_frame"),
        }
        return {
            **stats,
            "filename": out_filename,
            "path": out_path,
            "extension": spec["extension"],
            "mime_type": spec["mime_type"],
            "size": size_bytes,
        }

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
    elif resolved_fmt == "otio":
        content, stats = build_otio(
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
