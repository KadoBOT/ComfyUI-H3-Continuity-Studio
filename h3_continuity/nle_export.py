"""Pure-Python NLE timeline interchange serializers and schema validators.

Supports OpenTimelineIO (.otio), Final Cut Pro XML 1.10 (.fcpxml), and CMX 3600 (.edl)
with zero external binary dependencies.
"""

from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import tracks

INTERCHANGE_FORMATS = ("otio", "fcpxml", "edl")
INTERCHANGE_EXTENSIONS = {
    "otio": ".otio",
    "fcpxml": ".fcpxml",
    "edl": ".edl",
}
INTERCHANGE_MIME_TYPES = {
    "otio": "application/json",
    "fcpxml": "application/xml",
    "edl": "text/plain; charset=utf-8",
}


def _file_url(path: str) -> str:
    if not path:
        return ""
    norm = path.replace("\\", "/")
    if norm.startswith("file://"):
        return norm
    if not norm.startswith("/"):
        norm = "/" + norm
    return "file://" + quote(norm, safe="/:")


def _format_timecode(frames: int, fps: int | float = 24) -> str:
    """Format a nonnegative frame index as SMPTE non-drop-frame HH:MM:SS:FF."""
    rate = max(1, int(round(float(fps or 24))))
    total = max(0, int(frames))
    ff = total % rate
    total_sec = total // rate
    ss = total_sec % 60
    mm = (total_sec // 60) % 60
    hh = (total_sec // 3600) % 100
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def _fcpxml_time(frames: int, fps: int | float = 24) -> str:
    """Format frames as an FCPXML rational time string (e.g. '48/24s' or '0s')."""
    f = int(frames)
    if f == 0:
        return "0s"
    rate = Fraction(str(round(float(fps or 24), 6))).limit_denominator(1001)
    dur = Fraction(f) / rate
    return f"{dur.numerator}/{dur.denominator}s"


def _reel_name(name: str, fallback: str = "AX") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "", str(name or "")).upper()
    return (cleaned[:8] or fallback)[:8]


def _box_trim_in(parsed: Any, box_index: int) -> int:
    trim_in = getattr(parsed, "trim_in", None) or []
    return int(trim_in[box_index] or 0) if box_index < len(trim_in) else 0


def _segment_media_path(folder: str | None, entry: dict[str, Any] | None) -> str:
    if not entry:
        return ""
    video = entry.get("video") or {}
    filename = video.get("file") or ""
    if not filename:
        return ""
    if folder:
        return os.path.abspath(os.path.join(folder, filename))
    return filename


def _build_track_items(
    track_id: str,
    placements_by_track: list[dict[str, Any]],
    output_spans: list[dict[str, Any]],
    *,
    is_primary_track: bool,
    box_index_by_id: dict[str, int],
    parsed: Any,
    entries_by_box: dict[str, dict[str, Any]],
    bridge_entries: dict[str, dict[str, Any]],
    folder: str | None,
    loop_trim: bool,
    total_output_frames: int,
) -> list[dict[str, Any]]:
    """Build ordered clip/gap items on one video track aligned to `tracks.output_spans`."""
    items: list[dict[str, Any]] = []
    cursor = 0

    def push_gap(duration: int) -> None:
        nonlocal cursor
        if duration <= 0:
            return
        if items and items[-1]["kind"] == "gap":
            items[-1]["duration"] += duration
            items[-1]["record_end"] += duration
        else:
            items.append({
                "kind": "gap",
                "record_start": cursor,
                "record_end": cursor + duration,
                "duration": duration,
            })
        cursor += duration

    def push_clip(
        clip_id: str,
        name: str,
        media_path: str,
        source_start: int,
        duration: int,
        *,
        is_bridge: bool = False,
        bridge_id: str | None = None,
    ) -> None:
        nonlocal cursor
        if duration <= 0:
            return
        items.append({
            "kind": "clip",
            "id": clip_id,
            "name": name,
            "media_path": media_path,
            "source_start": max(0, int(source_start)),
            "duration": int(duration),
            "record_start": cursor,
            "record_end": cursor + int(duration),
            "is_bridge": is_bridge,
            "bridge_id": bridge_id,
        })
        cursor += int(duration)

    for span in output_spans:
        out_start = int(span["outputStart"])
        out_end = int(span["outputEnd"])
        if loop_trim and out_end > total_output_frames:
            out_end = total_output_frames
        span_len = out_end - out_start
        if span_len <= 0:
            continue

        if out_start > cursor:
            push_gap(out_start - cursor)

        if span.get("bridgeId"):
            bid = span["bridgeId"]
            if is_primary_track:
                b_entry = bridge_entries.get(bid)
                b_path = _segment_media_path(folder, b_entry)
                push_clip(
                    f"bridge:{bid}",
                    f"Bridge_{bid}",
                    b_path,
                    0,
                    span_len,
                    is_bridge=True,
                    bridge_id=bid,
                )
            else:
                push_gap(span_len)
            continue

        t_start = int(span["start"])
        t_end = t_start + span_len
        local_pos = t_start
        overlapping = sorted(
            (p for p in placements_by_track if p["end"] > t_start and p["start"] < t_end),
            key=lambda p: p["start"],
        )
        for p in overlapping:
            seg_start = max(local_pos, int(p["start"]))
            seg_end = min(t_end, int(p["end"]))
            if seg_start > local_pos:
                push_gap(seg_start - local_pos)
            dur = seg_end - seg_start
            if dur > 0:
                box_id = p["id"]
                b_idx = box_index_by_id.get(box_id, 0)
                trim_in = _box_trim_in(parsed, b_idx)
                entry = entries_by_box.get(box_id)
                src_start = trim_in + (seg_start - int(p["start"]))
                push_clip(
                    box_id,
                    f"Clip_{b_idx + 1}_{box_id}",
                    _segment_media_path(folder, entry),
                    src_start,
                    dur,
                    is_bridge=False,
                )
                local_pos = seg_end
        if local_pos < t_end:
            push_gap(t_end - local_pos)

    if cursor < total_output_frames:
        push_gap(total_output_frames - cursor)
    return items


def build_timeline_model(
    parsed: Any,
    manifest: dict[str, Any] | None = None,
    folder: str | None = None,
    *,
    name: str = "timeline",
    fps: int | float = 24,
    width: int = 1344,
    height: int = 768,
    loop_trim: bool = False,
    stems: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a canonical NLE interchange model from `tracks.document(parsed)`, `manifest`, and optional `stems`."""
    if getattr(parsed, "tracks", None) is not None and getattr(parsed, "placements", None):
        doc = tracks.document(parsed)
    else:
        from . import timeline as rules
        boxes_doc = []
        cursor = 0
        for idx, b in enumerate(getattr(parsed, "boxes", []) or []):
            vis = rules.visible_frames(parsed, idx)
            boxes_doc.append({"id": b.id, "track": "legacy", "start": cursor, "frames": vis})
            cursor += vis
        doc = {
            "boxes": boxes_doc,
            "bridges": list(getattr(parsed, "all_bridges", None) or getattr(parsed, "bridges", None) or []),
            "overlap_switches": list(getattr(parsed, "overlap_switches", None) or []),
        }
    placements = tracks.placements(doc)
    spans = tracks.output_spans(doc)
    raw_total = spans[-1]["outputEnd"] if spans else 0
    total_frames = max(0, raw_total - 1) if (loop_trim and raw_total > 1) else raw_total

    manifest = manifest or {}
    entries_by_box: dict[str, dict[str, Any]] = {}
    for seg in manifest.get("segments", []):
        box_id = (seg.get("timeline") or {}).get("box")
        if box_id:
            entries_by_box[box_id] = seg
    bridge_entries = {e.get("box"): e for e in manifest.get("bridges", []) if e.get("box")}
    box_index_by_id = {b.id: idx for idx, b in enumerate(getattr(parsed, "boxes", []) or [])}

    # Resolve video tracks (either multi-track or single legacy V1)
    raw_tracks = doc.get("tracks")
    if raw_tracks:
        video_track_defs = [t for t in raw_tracks if t.get("type") == "video"]
    else:
        video_track_defs = [{"id": "legacy", "name": "V1", "type": "video"}]
    if not video_track_defs:
        video_track_defs = [{"id": "legacy", "name": "V1", "type": "video"}]

    video_tracks = []
    for idx, tdef in enumerate(video_track_defs):
        tid = tdef["id"]
        t_placements = [p for p in placements if p["track"] == tid]
        items = _build_track_items(
            tid,
            t_placements,
            spans,
            is_primary_track=(idx == 0),
            box_index_by_id=box_index_by_id,
            parsed=parsed,
            entries_by_box=entries_by_box,
            bridge_entries=bridge_entries,
            folder=folder,
            loop_trim=loop_trim,
            total_output_frames=total_frames,
        )
        video_tracks.append({
            "id": tid,
            "name": tdef.get("name") or f"V{idx + 1}",
            "index": idx + 1,
            "items": items,
        })

    # Resolve audio tracks: exported stems (if provided) + soundtrack audio_clips
    audio_tracks_model: list[dict[str, Any]] = []
    if stems:
        for idx, stem in enumerate(stems):
            stem_path = stem.get("path") or (
                os.path.abspath(os.path.join(folder, stem["file"])) if folder and stem.get("file") else stem.get("file", "")
            )
            audio_tracks_model.append({
                "id": f"stem:{stem.get('bus', idx)}",
                "name": f"A{idx + 1}_{stem.get('bus', 'stem')}",
                "kind": "stem",
                "items": [{
                    "kind": "clip",
                    "id": f"stem_{stem.get('bus', idx)}",
                    "name": stem.get("file") or f"stem_{stem.get('bus', idx)}",
                    "media_path": stem_path,
                    "source_start": 0,
                    "duration": total_frames,
                    "record_start": 0,
                    "record_end": total_frames,
                }] if total_frames > 0 else [],
            })

    audio_clips = getattr(parsed, "audio_clips", None) or []
    for idx, clip in enumerate(audio_clips):
        slot = clip.get("slot") or f"audio{idx + 1}"
        file_desc = clip.get("file") or {}
        filename = file_desc.get("filename") or f"{slot}.wav"
        subfolder = file_desc.get("subfolder") or ""
        media_path = os.path.join(subfolder, filename) if subfolder else filename
        start_frames = max(0, int(round(float(clip.get("start") or 0.0) * float(fps))))
        src_start_frames = max(0, int(round(float(clip.get("source_start") or 0.0) * float(fps))))
        dur_frames = max(1, int(round(float(clip.get("duration") or 0.0) * float(fps))))
        if total_frames > 0:
            dur_frames = min(dur_frames, max(0, total_frames - start_frames))
        items = []
        if start_frames > 0:
            items.append({
                "kind": "gap",
                "record_start": 0,
                "record_end": start_frames,
                "duration": start_frames,
            })
        if dur_frames > 0:
            items.append({
                "kind": "clip",
                "id": f"soundtrack:{slot}",
                "name": f"Soundtrack_{slot}",
                "media_path": media_path,
                "source_start": src_start_frames,
                "duration": dur_frames,
                "record_start": start_frames,
                "record_end": start_frames + dur_frames,
            })
        audio_tracks_model.append({
            "id": f"audio:{slot}",
            "name": f"Soundtrack_{slot}",
            "kind": "soundtrack",
            "in_full_video": bool(clip.get("in_full_video")),
            "items": items,
        })

    return {
        "name": str(name or "timeline"),
        "fps": float(fps or 24),
        "width": int(width or 1344),
        "height": int(height or 768),
        "duration_frames": total_frames,
        "loop_trim": bool(loop_trim),
        "output_spans": spans,
        "video_tracks": video_tracks,
        "audio_tracks": audio_tracks_model,
    }


def _otio_rational(value: int | float, rate: float) -> dict[str, Any]:
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": float(rate), "value": float(value)}


def _otio_range(start: int | float, duration: int | float, rate: float) -> dict[str, Any]:
    return {
        "OTIO_SCHEMA": "TimeRange.1",
        "start_time": _otio_rational(start, rate),
        "duration": _otio_rational(duration, rate),
    }


def export_otio(model: dict[str, Any]) -> str:
    """Serialize a canonical timeline model to an OpenTimelineIO (.otio) JSON string."""
    rate = float(model["fps"])

    def serialize_track(track: dict[str, Any], kind: str) -> dict[str, Any]:
        children = []
        for item in track.get("items", []):
            if item["kind"] == "gap":
                children.append({
                    "OTIO_SCHEMA": "Gap.1",
                    "name": "",
                    "source_range": _otio_range(0, item["duration"], rate),
                    "metadata": {},
                })
            else:
                children.append({
                    "OTIO_SCHEMA": "Clip.2",
                    "name": item["name"],
                    "source_range": _otio_range(item["source_start"], item["duration"], rate),
                    "media_references": {
                        "DEFAULT_MEDIA": {
                            "OTIO_SCHEMA": "ExternalReference.1",
                            "name": os.path.basename(item["media_path"]) if item["media_path"] else item["name"],
                            "target_url": _file_url(item["media_path"]),
                            "available_range": _otio_range(0, item["source_start"] + item["duration"], rate),
                            "metadata": {},
                        }
                    },
                    "active_media_reference_key": "DEFAULT_MEDIA",
                    "metadata": {
                        "h3_continuity": {
                            "id": item["id"],
                            "is_bridge": bool(item.get("is_bridge")),
                            "bridge_id": item.get("bridge_id"),
                        }
                    },
                })
        return {
            "OTIO_SCHEMA": "Track.1",
            "name": track["name"],
            "kind": kind,
            "children": children,
            "metadata": {"h3_continuity": {"track_id": track["id"]}},
        }

    stack_children = [serialize_track(t, "Video") for t in model.get("video_tracks", [])]
    stack_children.extend(serialize_track(t, "Audio") for t in model.get("audio_tracks", []))

    otio_doc = {
        "OTIO_SCHEMA": "Timeline.1",
        "name": model["name"],
        "global_start_time": _otio_rational(0, rate),
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "name": "tracks",
            "children": stack_children,
            "metadata": {},
        },
        "metadata": {
            "h3_continuity": {
                "fps": rate,
                "width": model["width"],
                "height": model["height"],
                "duration_frames": model["duration_frames"],
                "loop_trim": bool(model.get("loop_trim")),
            }
        },
    }
    return json.dumps(otio_doc, indent=2) + "\n"


def export_fcpxml(model: dict[str, Any]) -> str:
    """Serialize a canonical timeline model to a Final Cut Pro XML 1.10 (.fcpxml) string."""
    rate = float(model["fps"])
    width = int(model["width"])
    height = int(model["height"])
    total_dur = _fcpxml_time(model["duration_frames"], rate)
    frame_dur = _fcpxml_time(1, rate)

    root = ET.Element("fcpxml", version="1.10")
    resources = ET.SubElement(root, "resources")
    ET.SubElement(
        resources,
        "format",
        id="r1",
        name=f"FFVideoFormat{width}x{height}p{int(round(rate))}",
        frameDuration=frame_dur,
        width=str(width),
        height=str(height),
    )

    asset_ids: dict[str, str] = {}
    asset_counter = 2

    def register_asset(item: dict[str, Any], has_video: bool, has_audio: bool) -> str:
        nonlocal asset_counter
        key = f"{item.get('media_path') or item['id']}|{has_video}|{has_audio}"
        if key in asset_ids:
            return asset_ids[key]
        rid = f"r{asset_counter}"
        asset_counter += 1
        asset_ids[key] = rid
        attrs = {
            "id": rid,
            "name": item["name"],
            "start": "0s",
            "duration": _fcpxml_time(item["source_start"] + item["duration"], rate),
            "hasVideo": "1" if has_video else "0",
            "hasAudio": "1" if has_audio else "0",
        }
        if has_video:
            attrs["format"] = "r1"
        asset_el = ET.SubElement(resources, "asset", **attrs)
        ET.SubElement(asset_el, "media-rep", kind="original-media", src=_file_url(item.get("media_path", "")))
        return rid

    library = ET.SubElement(root, "library")
    event = ET.SubElement(library, "event", name=model["name"])
    project = ET.SubElement(event, "project", name=model["name"])
    sequence = ET.SubElement(
        project,
        "sequence",
        format="r1",
        duration=total_dur,
        tcStart="0s",
        tcFormat="NDF",
    )
    spine = ET.SubElement(sequence, "spine")

    video_tracks = model.get("video_tracks", [])
    primary = video_tracks[0] if video_tracks else {"items": []}
    for item in primary.get("items", []):
        if item["kind"] == "gap":
            ET.SubElement(
                spine,
                "gap",
                name="Gap",
                offset=_fcpxml_time(item["record_start"], rate),
                duration=_fcpxml_time(item["duration"], rate),
                start="0s",
            )
        else:
            rid = register_asset(item, has_video=True, has_audio=True)
            ET.SubElement(
                spine,
                "asset-clip",
                ref=rid,
                name=item["name"],
                offset=_fcpxml_time(item["record_start"], rate),
                start=_fcpxml_time(item["source_start"], rate),
                duration=_fcpxml_time(item["duration"], rate),
                format="r1",
            )

    # Secondary video tracks as connected clips on positive lanes (+1, +2, ...)
    for lane_idx, vtrack in enumerate(video_tracks[1:], start=1):
        for item in vtrack.get("items", []):
            if item["kind"] != "clip":
                continue
            rid = register_asset(item, has_video=True, has_audio=False)
            ET.SubElement(
                spine,
                "asset-clip",
                ref=rid,
                lane=str(lane_idx),
                name=item["name"],
                offset=_fcpxml_time(item["record_start"], rate),
                start=_fcpxml_time(item["source_start"], rate),
                duration=_fcpxml_time(item["duration"], rate),
                format="r1",
            )

    # Audio tracks (stems / soundtracks) on negative lanes (-1, -2, ...)
    for lane_idx, atrack in enumerate(model.get("audio_tracks", []), start=1):
        for item in atrack.get("items", []):
            if item["kind"] != "clip":
                continue
            rid = register_asset(item, has_video=False, has_audio=True)
            ET.SubElement(
                spine,
                "asset-clip",
                ref=rid,
                lane=str(-lane_idx),
                name=item["name"],
                offset=_fcpxml_time(item["record_start"], rate),
                start=_fcpxml_time(item["source_start"], rate),
                duration=_fcpxml_time(item["duration"], rate),
            )

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + ET.tostring(root, encoding="unicode") + "\n"


def export_edl(model: dict[str, Any]) -> str:
    """Serialize a canonical timeline model to a CMX 3600 EDL (.edl) string."""
    rate = float(model["fps"])
    lines = [
        f"TITLE: {model['name']}",
        "FCM: NON-DROP FRAME",
        "",
    ]
    event_num = 1
    video_tracks = model.get("video_tracks", [])
    primary = video_tracks[0] if video_tracks else {"items": []}

    for item in primary.get("items", []):
        if item["kind"] != "clip":
            continue
        reel = _reel_name(item["id"], fallback=f"R{event_num:03d}")
        src_in = _format_timecode(item["source_start"], rate)
        src_out = _format_timecode(item["source_start"] + item["duration"], rate)
        rec_in = _format_timecode(item["record_start"], rate)
        rec_out = _format_timecode(item["record_end"], rate)
        lines.append(f"{event_num:03d}  {reel:<8s} V     C        {src_in} {src_out} {rec_in} {rec_out}")
        lines.append(f"* FROM CLIP NAME: {os.path.basename(item['media_path']) if item['media_path'] else item['name']}")
        if item.get("is_bridge"):
            lines.append(f"* COMMENT: INSERTION BRIDGE {item.get('bridge_id')}")
        lines.append("")
        event_num += 1

    for atrack in model.get("audio_tracks", []):
        for item in atrack.get("items", []):
            if item["kind"] != "clip":
                continue
            reel = _reel_name(item["id"], fallback=f"A{event_num:03d}")
            src_in = _format_timecode(item["source_start"], rate)
            src_out = _format_timecode(item["source_start"] + item["duration"], rate)
            rec_in = _format_timecode(item["record_start"], rate)
            rec_out = _format_timecode(item["record_end"], rate)
            lines.append(f"{event_num:03d}  {reel:<8s} AA    C        {src_in} {src_out} {rec_in} {rec_out}")
            lines.append(f"* FROM CLIP NAME: {os.path.basename(item['media_path']) if item['media_path'] else item['name']}")
            lines.append("")
            event_num += 1

    return "\n".join(lines)


def serialize_interchange(fmt: str, model: dict[str, Any]) -> str:
    fmt = str(fmt or "").lower().lstrip(".")
    if fmt == "otio":
        return export_otio(model)
    if fmt == "fcpxml":
        return export_fcpxml(model)
    if fmt == "edl":
        return export_edl(model)
    raise ValueError(f"Unsupported interchange format {fmt!r}; choose one of {', '.join(INTERCHANGE_FORMATS)}.")


_EDL_EVENT_RE = re.compile(
    r"^(\d{3})\s+(\S+)\s+(V|A|AA|AA/V|B)\s+(C|D|W\d+)\s+"
    r"(\d{2}:\d{2}:\d{2}:\d{2})\s+(\d{2}:\d{2}:\d{2}:\d{2})\s+"
    r"(\d{2}:\d{2}:\d{2}:\d{2})\s+(\d{2}:\d{2}:\d{2}:\d{2})$"
)


def validate_interchange(fmt: str, content: str) -> dict[str, Any]:
    """Validate an exported `.otio`, `.fcpxml`, or `.edl` document and return typed summary metadata."""
    fmt = str(fmt or "").lower().lstrip(".")
    if fmt == "otio":
        data = json.loads(content)
        if not isinstance(data, dict) or data.get("OTIO_SCHEMA") != "Timeline.1":
            raise ValueError("Invalid OTIO document: expected OTIO_SCHEMA 'Timeline.1'.")
        stack = data.get("tracks")
        if not isinstance(stack, dict) or stack.get("OTIO_SCHEMA") != "Stack.1":
            raise ValueError("Invalid OTIO document: missing Stack.1 tracks container.")
        track_list = stack.get("children")
        if not isinstance(track_list, list):
            raise ValueError("Invalid OTIO document: tracks.children must be a list.")
        clip_count = 0
        for tr in track_list:
            if not isinstance(tr, dict) or tr.get("OTIO_SCHEMA") != "Track.1":
                raise ValueError("Invalid OTIO document: track child must be Track.1.")
            for child in tr.get("children") or []:
                if isinstance(child, dict) and child.get("OTIO_SCHEMA") == "Clip.2":
                    clip_count += 1
        return {
            "format": "otio",
            "media_type": INTERCHANGE_MIME_TYPES["otio"],
            "track_count": len(track_list),
            "clip_count": clip_count,
            "name": data.get("name", ""),
        }

    if fmt == "fcpxml":
        root = ET.fromstring(content)
        if root.tag != "fcpxml" or not root.attrib.get("version"):
            raise ValueError("Invalid FCPXML document: root element must be <fcpxml version='...'>.")
        resources = root.find("resources")
        sequence = root.find(".//sequence")
        spine = root.find(".//sequence/spine")
        if resources is None or sequence is None or spine is None:
            raise ValueError("Invalid FCPXML document: missing resources, sequence, or spine.")
        clips = list(spine.findall("asset-clip"))
        return {
            "format": "fcpxml",
            "media_type": INTERCHANGE_MIME_TYPES["fcpxml"],
            "version": root.attrib["version"],
            "clip_count": len(clips),
            "duration": sequence.attrib.get("duration", "0s"),
        }

    if fmt == "edl":
        lines = [line.strip() for line in content.splitlines() if line.strip()]
        if not lines or not lines[0].startswith("TITLE:"):
            raise ValueError("Invalid EDL document: must begin with 'TITLE:'.")
        events = [line for line in lines if _EDL_EVENT_RE.match(line)]
        return {
            "format": "edl",
            "media_type": INTERCHANGE_MIME_TYPES["edl"],
            "title": lines[0].removeprefix("TITLE:").strip(),
            "event_count": len(events),
        }

    raise ValueError(f"Unsupported interchange format {fmt!r}; choose one of {', '.join(INTERCHANGE_FORMATS)}.")


def write_interchange_file(folder: str, prefix: str, fmt: str, model: dict[str, Any]) -> dict[str, Any]:
    """Serialize, validate, and atomically write an NLE interchange file in `folder`."""
    fmt = str(fmt or "").lower().lstrip(".")
    if fmt not in INTERCHANGE_FORMATS:
        raise ValueError(f"Unsupported interchange format {fmt!r}; choose one of {', '.join(INTERCHANGE_FORMATS)}.")
    content = serialize_interchange(fmt, model)
    summary = validate_interchange(fmt, content)
    ext = INTERCHANGE_EXTENSIONS[fmt]
    filename = f"{prefix}{ext}"
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, filename)
    tmp_path = f"{path}.{os.getpid()}.tmp"
    try:
        Path(tmp_path).write_text(content, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return {
        "file": filename,
        "path": path,
        "extension": ext,
        "content": content,
        **summary,
    }
