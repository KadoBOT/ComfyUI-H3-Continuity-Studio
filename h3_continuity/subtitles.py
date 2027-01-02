"""SRT and WebVTT subtitle serialization and optional Pillow caption burn-in.

Pure Python at import time (zero torch, av, PIL, numpy, or ComfyUI imports) so offline
unit tests run standalone. Pillow and NumPy are imported lazily only when burning
captions onto video frames.
"""

from __future__ import annotations

import copy
import glob
import hashlib
import importlib.util
import json
import math
import os
import re
import tempfile
from typing import Any

from . import audio_windows, dialogue, timed_text, tracks
from .timing import FPS

EPSILON = 1e-6

SUBTITLE_FORMATS: dict[str, dict[str, Any]] = {
    "srt": {
        "id": "srt",
        "label": "SubRip (.srt)",
        "extension": ".srt",
        "mime_type": "application/x-subrip",
        "available": True,
    },
    "vtt": {
        "id": "vtt",
        "label": "WebVTT (.vtt)",
        "extension": ".vtt",
        "mime_type": "text/vtt",
        "available": True,
    },
}

SUBTITLE_SOURCES: tuple[str, ...] = ("dialogue", "timed_text", "both")
SUBTITLE_SIDECAR_FORMATS: tuple[str, ...] = ("srt", "vtt", "both")
DEFAULT_FORMAT = "srt"
DEFAULT_SOURCE = "both"

_FORMAT_ALIASES: dict[str, str] = {
    "srt": "srt",
    "subrip": "srt",
    "vtt": "vtt",
    "webvtt": "vtt",
}

_CJK_RE = re.compile(r"[\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]")


def pillow_available() -> bool:
    """Return True if Pillow (PIL) is importable in the current Python environment."""
    return importlib.util.find_spec("PIL") is not None


def _has_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text or ""))


def _font_candidates(*, cjk: bool = False) -> list[str]:
    windir = os.environ.get("WINDIR") or "C:/Windows"
    win_fonts = os.path.join(windir, "Fonts")
    latin = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        os.path.join(win_fonts, "arialbd.ttf"),
        os.path.join(win_fonts, "arial.ttf"),
    ]
    if not cjk:
        return latin
    cjk_fonts = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        os.path.join(win_fonts, "meiryo.ttc"),
        os.path.join(win_fonts, "msyh.ttc"),
        os.path.join(win_fonts, "malgun.ttf"),
    ]
    seen = set(cjk_fonts)
    if os.path.isdir("/usr/share/fonts"):
        for found in sorted(glob.glob("/usr/share/fonts/**/NotoSansCJK*", recursive=True)):
            if found not in seen and os.path.isfile(found):
                cjk_fonts.append(found)
                seen.add(found)
    return cjk_fonts + latin


def normalize_format(fmt: Any) -> str:
    """Normalize a standalone subtitle format to 'srt' or 'vtt'."""
    if fmt is None or fmt == "":
        return DEFAULT_FORMAT
    key = str(fmt).strip().lower().lstrip(".")
    resolved = _FORMAT_ALIASES.get(key)
    if resolved is None:
        raise ValueError(
            f"H3 Subtitles: unknown subtitle format {fmt!r}; choose 'srt' or 'vtt'."
        )
    return resolved


def normalize_sidecar_format(fmt: Any) -> str:
    """Normalize a delivery sidecar format to 'srt', 'vtt', or 'both'."""
    if fmt is None or fmt == "":
        return DEFAULT_FORMAT
    key = str(fmt).strip().lower().lstrip(".")
    if key == "both":
        return "both"
    resolved = _FORMAT_ALIASES.get(key)
    if resolved is None:
        raise ValueError(
            f"H3 Subtitles: unknown subtitle_format {fmt!r}; choose 'srt', 'vtt', or 'both'."
        )
    return resolved


def normalize_source(source: Any) -> str:
    """Normalize cue source selection to 'dialogue', 'timed_text', or 'both'."""
    if source is None or source == "":
        return DEFAULT_SOURCE
    key = str(source).strip().lower()
    if key not in SUBTITLE_SOURCES:
        raise ValueError(
            f"H3 Subtitles: unknown subtitle source {source!r}; choose {', '.join(SUBTITLE_SOURCES)}."
        )
    return key


def _parse_range(in_frame: Any, out_frame: Any) -> tuple[int | None, int | None]:
    has_in = in_frame is not None and in_frame != ""
    has_out = out_frame is not None and out_frame != ""
    if has_in != has_out:
        raise ValueError("H3 Subtitles: both in_frame and out_frame must be provided together.")
    if not has_in:
        return None, None
    if isinstance(in_frame, bool) or isinstance(out_frame, bool):
        raise ValueError("H3 Subtitles: in_frame and out_frame must be integers.")
    try:
        a = int(in_frame)
        b = int(out_frame)
    except (TypeError, ValueError) as exc:
        raise ValueError("H3 Subtitles: in_frame and out_frame must be integers.") from exc
    if a < 0:
        raise ValueError(f"H3 Subtitles: in_frame must be >= 0, got {a}.")
    if b <= a:
        raise ValueError(f"H3 Subtitles: out_frame ({b}) must be greater than in_frame ({a}).")
    return a, b


def _milliseconds(seconds: float) -> int:
    return max(0, math.floor(seconds * 1000.0 + 0.5))


def format_srt_timestamp(ms: int) -> str:
    """Format non-negative milliseconds as SRT timestamp `HH:MM:SS,mmm`."""
    total = max(0, int(ms))
    hours = total // 3_600_000
    minutes = (total % 3_600_000) // 60_000
    seconds = (total % 60_000) // 1000
    millis = total % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def format_vtt_timestamp(ms: int) -> str:
    """Format non-negative milliseconds as WebVTT timestamp `HH:MM:SS.mmm`."""
    total = max(0, int(ms))
    hours = total // 3_600_000
    minutes = (total % 3_600_000) // 60_000
    seconds = (total % 60_000) // 1000
    millis = total % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def _resolve_placements(
    timeline: Any,
    placements: Any,
    *,
    audio_boxes: list[dict[str, Any]] | None = None,
    active_bridges: Any = None,
    raw_clock_active: bool = False,
) -> Any:
    if placements is not None:
        return placements
    audio_clips = getattr(timeline, "audio_clips", None) or ()
    needs_placements = any(
        isinstance(clip, dict) and ("box_windows" in clip or clip.get("through_bridges") is True)
        for clip in audio_clips
    )
    if not needs_placements:
        return None
    if audio_boxes is not None and (
        raw_clock_active or active_bridges is not None or any(getattr(timeline, "disabled", ()) or ())
    ):
        disabled = set(getattr(timeline, "disabled_refs", None) or ())
        return [
            dict(window, slot=clip["slot"])
            for clip in audio_clips
            if isinstance(clip, dict) and clip.get("slot") not in disabled
            for window in audio_windows.resolve(clip, audio_boxes)
        ]
    try:
        from . import timeline as rules
        return rules.resolved_audio(timeline)
    except Exception:
        if audio_boxes is not None:
            disabled = set(getattr(timeline, "disabled_refs", None) or ())
            return [
                dict(window, slot=clip["slot"])
                for clip in audio_clips
                if isinstance(clip, dict) and clip.get("slot") not in disabled
                for window in audio_windows.resolve(clip, audio_boxes)
            ]
        return None


def _box_trim_in_frames(timeline: Any, idx: int | None, box: Any) -> int:
    trim_list = getattr(timeline, "trim_in", None)
    if idx is not None and isinstance(trim_list, (list, tuple)) and idx < len(trim_list):
        return max(0, int(trim_list[idx] or 0))
    if isinstance(box, dict):
        return max(0, int(box.get("trim_in", 0) or 0))
    if box is not None:
        return max(0, int(getattr(box, "trim_in", 0) or 0))
    return 0


def _box_trim_out_frames(timeline: Any, idx: int | None, box: Any) -> int | None:
    trim_list = getattr(timeline, "trim_out", None)
    if idx is not None and isinstance(trim_list, (list, tuple)) and idx < len(trim_list):
        val = trim_list[idx]
        return None if val is None else max(0, int(val))
    if isinstance(box, dict):
        val = box.get("trim_out")
        return None if val is None else max(0, int(val))
    if box is not None:
        val = getattr(box, "trim_out", None)
        return None if val is None else max(0, int(val))
    return None


def _box_freeze(timeline: Any, idx: int | None, box: Any) -> dict[str, Any] | None:
    freeze_list = getattr(timeline, "freeze", None)
    if idx is not None and isinstance(freeze_list, (list, tuple)) and idx < len(freeze_list):
        val = freeze_list[idx]
        if isinstance(val, dict):
            return val
    if isinstance(box, dict):
        val = box.get("freeze")
        return val if isinstance(val, dict) else None
    if box is not None:
        val = getattr(box, "freeze", None)
        return val if isinstance(val, dict) else None
    return None


def _box_speed(timeline: Any, idx: int | None, box: Any, rules: Any) -> float:
    if _box_freeze(timeline, idx, box) is not None:
        return 1.0
    if rules is not None and idx is not None and box is not None and not isinstance(box, dict):
        try:
            return float(rules.clip_speed(timeline, idx))
        except Exception:
            pass
    speed_list = getattr(timeline, "speed", None)
    raw = None
    if idx is not None and isinstance(speed_list, (list, tuple)) and idx < len(speed_list):
        raw = speed_list[idx]
    elif isinstance(box, dict):
        raw = box.get("speed")
    elif box is not None:
        raw = getattr(box, "speed", None)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw) and 0.25 <= raw <= 4.0:
        return float(raw)
    return 1.0


def _box_reverse(timeline: Any, idx: int | None, box: Any, rules: Any) -> bool:
    if _box_freeze(timeline, idx, box) is not None:
        return False
    if rules is not None and idx is not None and box is not None and not isinstance(box, dict):
        try:
            return bool(rules.clip_reverse(timeline, idx))
        except Exception:
            pass
    rev_list = getattr(timeline, "reverse", None)
    if idx is not None and isinstance(rev_list, (list, tuple)) and idx < len(rev_list):
        return bool(rev_list[idx])
    if isinstance(box, dict):
        return box.get("reverse") is True
    if box is not None:
        return getattr(box, "reverse", False) is True
    return False


def _retimed_frames(trimmed_frames: int, speed: float) -> int:
    if trimmed_frames <= 0:
        return 0
    if speed == 1.0:
        return int(trimmed_frames)
    return max(1, math.floor(trimmed_frames / speed + 0.5))


def _box_disabled(timeline: Any, idx: int | None, box: Any) -> bool:
    flags = getattr(timeline, "disabled", None)
    if idx is not None and isinstance(flags, (list, tuple)) and 0 <= idx < len(flags):
        return bool(flags[idx])
    if isinstance(box, dict):
        return box.get("disabled") is True
    if box is not None:
        return getattr(box, "disabled", False) is True
    return False


def _box_played_frames(timeline: Any, idx: int | None, box: Any, rules: Any, *, default: int = 0) -> int:
    freeze = _box_freeze(timeline, idx, box)
    if isinstance(freeze, dict) and type(freeze.get("frames")) is int and freeze["frames"] > 0:
        return int(freeze["frames"])
    if rules is not None and idx is not None and box is not None and not isinstance(box, dict):
        try:
            return max(0, int(rules.played_frames(timeline, idx)))
        except Exception:
            pass
    if isinstance(box, dict):
        val = int(box.get("frames", 0) or 0)
        return max(0, val) if val > 0 else max(0, int(default))
    if box is not None:
        val = int(getattr(box, "frames", 0) or 0)
        return max(0, val) if val > 0 else max(0, int(default))
    return max(0, int(default))


def _box_placements(timeline: Any) -> list[dict[str, Any]]:
    """Return Timeline-frame box placements with track, trim_in, trim_out, base_start, played, visible, speed, and reverse."""
    rules = None
    try:
        from . import timeline as _rules
        rules = _rules
    except ImportError:
        pass
    boxes = getattr(timeline, "boxes", None) or ()
    if getattr(timeline, "tracks", None) is not None and getattr(timeline, "placements", None):
        box_by_id: dict[str, tuple[int, Any]] = {}
        for idx, box in enumerate(boxes):
            bid = box["id"] if isinstance(box, dict) else getattr(box, "id", f"box_{idx}")
            box_by_id[bid] = (idx, box)
        result: list[dict[str, Any]] = []
        for p in timeline.placements.values():
            bid = p["id"]
            start = int(p["start"])
            end = int(p["end"])
            idx, box = box_by_id.get(bid, (None, None))
            trim_in = _box_trim_in_frames(timeline, idx, box)
            trim_out = _box_trim_out_frames(timeline, idx, box)
            played = _box_played_frames(timeline, idx, box, rules, default=trim_in + max(0, end - start))
            source_end = played if trim_out is None else min(played, trim_out)
            speed = _box_speed(timeline, idx, box, rules)
            reverse = _box_reverse(timeline, idx, box, rules)
            is_retimed = speed != 1.0 or reverse
            vis = max(0, end - start)
            result.append({
                "id": bid,
                "track": p.get("track"),
                "start": start,
                "end": end,
                "trim_in": trim_in,
                "trim_out": source_end,
                "base_start": start if is_retimed else start - trim_in,
                "played": played,
                "visible": vis,
                "speed": speed,
                "reverse": reverse,
                "disabled": _box_disabled(timeline, idx, box),
            })
        return result
    if not boxes:
        return []
    cursor = 0
    result = []
    for idx, box in enumerate(boxes):
        bid = box["id"] if isinstance(box, dict) else getattr(box, "id", f"box_{idx}")
        trim_in = _box_trim_in_frames(timeline, idx, box)
        trim_out = _box_trim_out_frames(timeline, idx, box)
        freeze = _box_freeze(timeline, idx, box)
        played = _box_played_frames(timeline, idx, box, rules)
        source_end = played if trim_out is None else min(played, trim_out)
        speed = _box_speed(timeline, idx, box, rules)
        reverse = _box_reverse(timeline, idx, box, rules)
        vis = None
        if rules is not None and not isinstance(box, dict):
            try:
                vis = int(rules.visible_frames(timeline, idx))
            except Exception:
                vis = None
        if vis is None:
            trimmed = max(0, source_end - trim_in)
            vis = trimmed if freeze is not None else _retimed_frames(trimmed, speed)
        result.append({
            "id": bid,
            "track": None,
            "start": cursor,
            "end": cursor + vis,
            "trim_in": trim_in,
            "trim_out": source_end,
            "base_start": cursor,
            "played": played,
            "visible": vis,
            "speed": speed,
            "reverse": reverse,
            "disabled": _box_disabled(timeline, idx, box),
        })
        cursor += vis
    return result


def _output_spans(timeline: Any, *, active_bridges: Any = None) -> list[dict[str, Any]]:
    """Compute output spans mapping Timeline frames to output video frames (including active inserted bridges)."""
    if getattr(timeline, "tracks", None) is not None and getattr(timeline, "placements", None):
        return tracks.output_spans(tracks.document(timeline), active_bridges=active_bridges)

    active_set = set(active_bridges) if active_bridges is not None else None
    box_spans = _box_placements(timeline)
    if not box_spans:
        return []
    end = max((p["end"] for p in box_spans), default=0)
    bridges = getattr(timeline, "all_bridges", None)
    if bridges is None:
        bridges = getattr(timeline, "bridges", None) or ()
    start_by_id = {p["id"]: p["start"] for p in box_spans}
    disabled_ids = {p["id"] for p in box_spans if p.get("disabled")}
    pred_by_id: dict[str, str] = {}
    if disabled_ids:
        ordered = sorted(box_spans, key=lambda p: p["start"])
        for prev, curr in zip(ordered, ordered[1:]):
            if prev["end"] == curr["start"]:
                pred_by_id[curr["id"]] = prev["id"]
    events = sorted(
        (
            {"at": start_by_id[b["before"]], "frames": int(b.get("frames") or 0), "id": b["before"]}
            for b in bridges
            if isinstance(b, dict)
            and b.get("mode", "insert") in ("insert", "flf2va")
            and not b.get("bypass")
            and b.get("before") in start_by_id
            and b.get("before") not in disabled_ids
            and pred_by_id.get(b.get("before")) not in disabled_ids
            and int(b.get("frames") or 0) > 0
            and (active_set is None or b.get("before") in active_set)
        ),
        key=lambda item: item["at"],
    )
    if not events:
        return (
            [{"start": 0, "end": end, "outputStart": 0, "outputEnd": end, "bridgeId": None}]
            if end > 0
            else []
        )
    result: list[dict[str, Any]] = []
    frame = 0
    output = 0
    for event in events:
        at = event["at"]
        if at > frame:
            result.append({
                "start": frame,
                "end": at,
                "outputStart": output,
                "outputEnd": output + at - frame,
                "bridgeId": None,
            })
            output += at - frame
        result.append({
            "start": at,
            "end": at,
            "outputStart": output,
            "outputEnd": output + event["frames"],
            "bridgeId": event["id"],
        })
        output += event["frames"]
        frame = at
    end = max((p["end"] for p in box_spans), default=0)
    if end > frame:
        result.append({
            "start": frame,
            "end": end,
            "outputStart": output,
            "outputEnd": output + end - frame,
            "bridgeId": None,
        })
    return result


def _output_parts(
    timeline: Any,
    box_placements: list[dict[str, Any]],
    spans: list[dict[str, Any]],
    *,
    ignore_timeline_edits: bool = False,
) -> list[dict[str, Any]]:
    """Build ordered output parts (`{frames, coverage, inserted}`) for `audio_windows.on_output`.

    Emits at most one winning top-track (or active overlap-switch) box owner per interval `[a, b)`
    so `sum(c["frames"] for c in part["coverage"]) == part["frames"]` matches `track_output.py`.
    """
    track_list = () if ignore_timeline_edits else (getattr(timeline, "tracks", None) or ())
    priority = {
        t["id"]: i
        for i, t in enumerate(track_list)
        if isinstance(t, dict) and t.get("id")
    }
    disabled_ids: set[str] = set()
    if not ignore_timeline_edits:
        boxes = getattr(timeline, "boxes", None) or ()
        for box_idx, box in enumerate(boxes):
            if _box_disabled(timeline, box_idx, box):
                bid = box["id"] if isinstance(box, dict) else getattr(box, "id", f"box_{box_idx}")
                disabled_ids.add(bid)

    ranked_placements = [
        ((priority.get(p.get("track"), -1), idx), p)
        for idx, p in enumerate(box_placements)
        if p["end"] > p["start"] and not p.get("disabled") and p.get("id") not in disabled_ids
    ]
    overlap_switches = () if ignore_timeline_edits else (getattr(timeline, "overlap_switches", None) or ())
    switches_by_box: dict[str, list[dict[str, Any]]] = {}
    for sw in overlap_switches:
        if not isinstance(sw, dict):
            continue
        sw_from, sw_to = sw.get("from"), sw.get("to")
        if sw_from and sw_to:
            switches_by_box.setdefault(sw_from, []).append(sw)
            if sw_to != sw_from:
                switches_by_box.setdefault(sw_to, []).append(sw)

    parts: list[dict[str, Any]] = []
    for span in spans:
        if span.get("bridgeId"):
            frames = span["outputEnd"] - span["outputStart"]
            if frames > 0:
                parts.append({"frames": frames, "coverage": [], "inserted": True})
            continue
        s0, s1 = span["start"], span["end"]
        if s1 <= s0:
            continue
        cuts = {s0, s1}
        for _, p in ranked_placements:
            if p["start"] < s1 and p["end"] > s0:
                cuts.add(max(s0, p["start"]))
                cuts.add(min(s1, p["end"]))
        for sw in overlap_switches:
            if isinstance(sw, dict) and isinstance(sw.get("at"), int):
                at = sw["at"]
                if s0 < at < s1:
                    cuts.add(at)
        ordered_cuts = sorted(cuts)
        for a, b in zip(ordered_cuts, ordered_cuts[1:]):
            if b <= a:
                continue
            active = [
                (rank, p)
                for rank, p in ranked_placements
                if p["start"] < b and p["end"] > a
            ]
            if not active:
                parts.append({"frames": b - a, "coverage": [], "inserted": False})
                continue
            top = max(active, key=lambda item: item[0])[1]
            active_by_id = {p["id"]: p for _, p in active}
            winner = top
            for sw in switches_by_box.get(top["id"], ()):
                sw_a = active_by_id.get(sw.get("from"))
                sw_b = active_by_id.get(sw.get("to"))
                if sw_a is not None and sw_b is not None:
                    winner = sw_b if a >= int(sw["at"]) else sw_a
                    break
            speed = float(winner.get("speed", 1.0) or 1.0)
            reverse = bool(winner.get("reverse", False))
            if speed != 1.0 or reverse:
                cov = [{
                    "box": winner["id"],
                    "first": a - winner["start"],
                    "frames": b - a,
                    "speed": speed,
                    "reverse": reverse,
                    "source_start": int(winner.get("trim_in", 0) or 0),
                    "source_end": int(winner.get("trim_out", winner.get("played", 0)) or 0),
                    "visible_frames": max(0, winner["end"] - winner["start"]),
                }]
            else:
                cov = [{
                    "box": winner["id"],
                    "first": winner.get("trim_in", 0) + (a - winner["start"]),
                    "frames": b - a,
                }]
            parts.append({"frames": b - a, "coverage": cov, "inserted": False})
    return parts


def _audio_box_spans_from_spans(
    box_placements: list[dict[str, Any]],
    spans: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build `{id, start, duration, inserted}` in seconds for `audio_windows.resolve`."""
    bridge_events = [
        (s["start"], s["outputEnd"] - s["outputStart"])
        for s in spans
        if s.get("bridgeId")
    ]
    result: list[dict[str, Any]] = []
    for p in box_placements:
        inserted_frames = sum(frames for at, frames in bridge_events if at <= p["start"])
        is_retimed = bool(p.get("reverse")) or float(p.get("speed", 1.0) or 1.0) != 1.0
        played_frames = p.get("played", max(0, p["end"] - p["start"]))
        if is_retimed:
            span_start_frames = p["start"]
            span_dur_frames = p.get("visible", max(0, p["end"] - p["start"]))
        else:
            span_start_frames = p.get("base_start", p["start"])
            span_dur_frames = played_frames
        item: dict[str, Any] = {
            "id": p["id"],
            "start": span_start_frames / float(FPS),
            "duration": span_dur_frames / float(FPS),
        }
        if is_retimed and played_frames != span_dur_frames:
            item["base_duration"] = played_frames / float(FPS)
        if inserted_frames:
            item["inserted"] = inserted_frames / float(FPS)
        result.append(item)
    return result


def _project_interval_to_output(
    start: float,
    end: float,
    spans: list[dict[str, Any]],
) -> list[tuple[float, float]]:
    """Project a Timeline-second interval `[start, end)` onto output video seconds."""
    if not spans or not any(s.get("bridgeId") for s in spans):
        return [(start, end)]
    projected: list[tuple[float, float]] = []
    for span in spans:
        if span.get("bridgeId"):
            continue
        s0 = span["start"] / float(FPS)
        s1 = span["end"] / float(FPS)
        lo = max(start, s0)
        hi = min(end, s1)
        if hi - lo > EPSILON:
            shift = (span["outputStart"] - span["start"]) / float(FPS)
            projected.append((lo + shift, hi + shift))
    last = spans[-1]
    last_end = last["end"] / float(FPS)
    if end > last_end + EPSILON:
        lo = max(start, last_end)
        tail_shift = (last["outputEnd"] - last["end"]) / float(FPS)
        if end - lo > EPSILON:
            projected.append((lo + tail_shift, end + tail_shift))
    return projected


def _collect_timed_text_attachment(
    attachment: dict[str, Any] | None,
    audio_clips: Any,
    placements: Any,
    *,
    id_prefix: str = "",
    spans: list[dict[str, Any]] | None = None,
    parts: list[dict[str, Any]] | None = None,
    audio_boxes: list[dict[str, Any]] | None = None,
    disabled_refs: Any = None,
    timeline_offset_sec: float = 0.0,
) -> list[dict[str, Any]]:
    if not isinstance(attachment, dict) or not attachment.get("enabled"):
        return []
    effective = timed_text.clock(attachment, audio_clips)
    if not effective.get("resolved"):
        return []
    has_inserted = bool(spans and any(s.get("bridgeId") for s in spans))
    disabled_set = set(disabled_refs or ())
    synced_clip = None
    if attachment.get("sync_audio"):
        slot = attachment.get("audio_slot")
        if slot not in disabled_set:
            synced_clip = next(
                (clip for clip in (audio_clips or ()) if isinstance(clip, dict) and clip.get("slot") == slot),
                None,
            )
    already_on_output = False
    windows = None
    if (
        synced_clip is not None
        and parts is not None
        and audio_boxes is not None
        and (
            "box_windows" in synced_clip
            or (has_inserted and synced_clip.get("through_bridges") is True)
        )
    ):
        resolved = audio_windows.resolve(synced_clip, audio_boxes)
        windows = audio_windows.coalesce(audio_windows.on_output(synced_clip, resolved, parts))
        already_on_output = True
    else:
        windows = timed_text._per_box(attachment, effective, placements)

    items: list[dict[str, Any]] = []
    if windows is not None:
        for window in windows:
            win_speed = float(window.get("speed", 1.0) or 1.0)
            src_dur = float(window.get("source_duration", window["duration"]))
            win_eff = {
                "start": window["start"],
                "source_start": window["source_start"],
                "duration": src_dur,
                "resolved": True,
            }
            win_items = timed_text._ranges(
                attachment.get("cues", []),
                win_eff,
                win_eff["source_start"],
                win_eff["source_start"] + src_dur,
            )
            if window.get("reverse"):
                win_high = win_eff["source_start"] + src_dur
                for item in win_items:
                    item["movie_start"] = win_eff["start"] + (win_high - item["source_end"]) / win_speed
                    item["movie_end"] = win_eff["start"] + (win_high - item["source_start"]) / win_speed
            elif abs(win_speed - 1.0) > 1e-9:
                for item in win_items:
                    item["movie_start"] = win_eff["start"] + (item["source_start"] - win_eff["source_start"]) / win_speed
                    item["movie_end"] = win_eff["start"] + (item["source_end"] - win_eff["source_start"]) / win_speed
            if window.get("box") is None and timeline_offset_sec:
                for item in win_items:
                    item["movie_start"] = float(item["movie_start"]) - timeline_offset_sec
                    item["movie_end"] = float(item["movie_end"]) - timeline_offset_sec
            items.extend(win_items)
    else:
        global_items = timed_text._ranges(
            attachment.get("cues", []),
            effective,
            effective["source_start"],
            effective["source_start"] + effective["duration"],
        )
        if timeline_offset_sec:
            for item in global_items:
                item["movie_start"] = float(item["movie_start"]) - timeline_offset_sec
                item["movie_end"] = float(item["movie_end"]) - timeline_offset_sec
        items.extend(global_items)
    out: list[dict[str, Any]] = []
    for item in items:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        start = float(item["movie_start"])
        end = float(item["movie_end"])
        if end - start <= EPSILON:
            continue
        intervals = (
            [(start, end)]
            if (already_on_output or not has_inserted or not spans)
            else _project_interval_to_output(start, end, spans)
        )
        for seg_start, seg_end in intervals:
            if seg_end - seg_start <= EPSILON:
                continue
            out.append({
                "id": f"{id_prefix}{item['id']}",
                "source": "timed_text",
                "start": seg_start,
                "end": seg_end,
                "text": text,
                "speaker": "",
            })
    return out


def _dialogue_binding(cue: dict[str, Any], timeline: Any) -> tuple[str, dict[str, Any] | None]:
    try:
        return dialogue.binding(cue, timeline)
    except ImportError:
        pass
    audio_clips = getattr(timeline, "audio_clips", None) or ()
    disabled_refs = set(getattr(timeline, "disabled_refs", None) or ())
    replacements = getattr(timeline, "reference_replacements", None) or {}
    slot = cue["recording"]["slot"]
    clip = next((item for item in audio_clips if item.get("slot") == slot), None)
    if clip is None or slot in disabled_refs:
        return "missing", None
    slot_file = replacements.get(slot)
    if isinstance(slot_file, dict) and "file" in slot_file:
        slot_file = slot_file["file"]
    elif slot_file is None:
        slot_file = clip.get("file")
    if not dialogue._same_file(slot_file, cue["recording"]["file"]):
        return "changed", clip
    return "bound", clip


def _projected_dialogue(
    timeline: Any,
    *,
    spans: list[dict[str, Any]] | None = None,
    parts: list[dict[str, Any]] | None = None,
    audio_boxes: list[dict[str, Any]] | None = None,
    active_bridges: Any = None,
    timeline_offset_sec: float = 0.0,
) -> list[dict[str, Any]]:
    has_inserted = bool(spans and any(s.get("bridgeId") for s in spans))
    result: list[dict[str, Any]] = []
    for cue in dialogue.cues(timeline):
        state, clip = _dialogue_binding(cue, timeline)
        if state != "bound" or clip is None:
            result.append({
                "id": cue["id"],
                "cue": cue,
                "state": state,
                "slot": cue["recording"]["slot"],
                "aligned": dialogue.is_aligned(cue),
                "placed": False,
                "cut": False,
                "sequence": None,
                "frames": None,
                "segments": [],
            })
            continue
        if audio_boxes is not None and (
            "box_windows" in clip or clip.get("through_bridges") is True
        ):
            resolved = audio_windows.resolve(clip, audio_boxes)
            if parts is not None and (
                "box_windows" in clip
                or (has_inserted and clip.get("through_bridges") is True)
            ):
                out_windows = audio_windows.coalesce(audio_windows.on_output(clip, resolved, parts))
            else:
                out_windows = audio_windows.coalesce(resolved)
            places = []
            for win in out_windows:
                win_speed = float(win.get("speed", 1.0) or 1.0)
                src_dur = float(win.get("source_duration", win["duration"]))
                win_for_placed = win if src_dur == win["duration"] else {**win, "duration": src_dur}
                where = dialogue.placed(cue, win_for_placed)
                if where is None:
                    continue
                if win.get("reverse"):
                    win_high = win["source_start"] + src_dur
                    src_s, src_e = where["source"]
                    rev_start = win["start"] + (win_high - src_e) / win_speed
                    rev_end = win["start"] + (win_high - src_s) / win_speed
                    rev_segments = []
                    for seg_first, seg_last, portrayal in dialogue._segments(cue):
                        seg_first, seg_last = max(seg_first, src_s), min(seg_last, src_e)
                        if seg_last - seg_first > dialogue.EPSILON:
                            r_s = win["start"] + (win_high - seg_last) / win_speed
                            r_e = win["start"] + (win_high - seg_first) / win_speed
                            rev_segments.append((dialogue.frame_floor(r_s), dialogue.frame_ceil(r_e), portrayal))
                    rev_segments.reverse()
                    where = {
                        **where,
                        "sequence": (rev_start, rev_end),
                        "frames": (dialogue.frame_floor(rev_start), dialogue.frame_ceil(rev_end)),
                        "segments": rev_segments,
                    }
                elif abs(win_speed - 1.0) > 1e-9:
                    src_s, src_e = where["source"]
                    sc_start = win["start"] + (src_s - win["source_start"]) / win_speed
                    sc_end = win["start"] + (src_e - win["source_start"]) / win_speed
                    sc_segments = []
                    for seg_first, seg_last, portrayal in dialogue._segments(cue):
                        seg_first, seg_last = max(seg_first, src_s), min(seg_last, src_e)
                        if seg_last - seg_first > dialogue.EPSILON:
                            s_s = win["start"] + (seg_first - win["source_start"]) / win_speed
                            s_e = win["start"] + (seg_last - win["source_start"]) / win_speed
                            sc_segments.append((dialogue.frame_floor(s_s), dialogue.frame_ceil(s_e), portrayal))
                    where = {
                        **where,
                        "sequence": (sc_start, sc_end),
                        "frames": (dialogue.frame_floor(sc_start), dialogue.frame_ceil(sc_end)),
                        "segments": sc_segments,
                    }
                if win.get("box") is None and timeline_offset_sec:
                    s0, e0 = where["sequence"]
                    ps, pe = s0 - timeline_offset_sec, e0 - timeline_offset_sec
                    where = {
                        **where,
                        "sequence": (ps, pe),
                        "frames": (dialogue.frame_floor(ps), dialogue.frame_ceil(pe)),
                    }
                places.append(where)
            for where in places or [None]:
                result.append({
                    "id": cue["id"],
                    "cue": cue,
                    "state": state,
                    "slot": cue["recording"]["slot"],
                    "aligned": dialogue.is_aligned(cue),
                    "placed": where is not None,
                    "cut": bool(where and where["cut"]),
                    "sequence": where and where["sequence"],
                    "frames": where and where["frames"],
                    "segments": where["segments"] if where else [],
                })
        else:
            where = dialogue.placed(cue, clip)
            if where is None:
                result.append({
                    "id": cue["id"],
                    "cue": cue,
                    "state": state,
                    "slot": cue["recording"]["slot"],
                    "aligned": dialogue.is_aligned(cue),
                    "placed": False,
                    "cut": False,
                    "sequence": None,
                    "frames": None,
                    "segments": [],
                })
            else:
                s0, e0 = where["sequence"]
                if timeline_offset_sec:
                    s0 -= timeline_offset_sec
                    e0 -= timeline_offset_sec
                if has_inserted and spans:
                    for ps, pe in _project_interval_to_output(s0, e0, spans):
                        result.append({
                            "id": cue["id"],
                            "cue": cue,
                            "state": state,
                            "slot": cue["recording"]["slot"],
                            "aligned": dialogue.is_aligned(cue),
                            "placed": True,
                            "cut": bool(where["cut"]),
                            "sequence": (ps, pe),
                            "frames": (dialogue.frame_floor(ps), dialogue.frame_ceil(pe)),
                            "segments": where["segments"],
                        })
                else:
                    result.append({
                        "id": cue["id"],
                        "cue": cue,
                        "state": state,
                        "slot": cue["recording"]["slot"],
                        "aligned": dialogue.is_aligned(cue),
                        "placed": True,
                        "cut": bool(where["cut"]),
                        "sequence": (s0, e0),
                        "frames": (dialogue.frame_floor(s0), dialogue.frame_ceil(e0)),
                        "segments": where["segments"],
                    })
    return result


def collect_cues(
    timeline: Any,
    *,
    source: str = DEFAULT_SOURCE,
    include_speakers: bool = False,
    in_frame: int | None = None,
    out_frame: int | None = None,
    placements: Any = None,
    active_bridges: Any = None,
    raw_clock: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Collect output-timeline-aligned subtitle cues from dialogue and/or timed_text.

    Accounts for active inserted bridges (`insert`/`flf2va`) so timestamps match exported video
    seconds. When `raw_clock` is provided (e.g. continuous raw-latent segment export), projects
    dialogue and timed_text cues onto the raw decoded segment clock (`box_placements`,
    `timeline_offset_frames`, `duration_frames`) instead of edited NLE placements. When
    `in_frame` and `out_frame` are provided, clips cues to output frames
    `[in_frame / FPS, out_frame / FPS)` and shifts surviving timestamps to zero relative to
    `in_frame / FPS`.
    """
    src = normalize_source(source)
    in_f, out_f = _parse_range(in_frame, out_frame)
    timeline_offset_sec = 0.0
    clock_end_sec: float | None = None
    if raw_clock is not None:
        box_placements = list(raw_clock.get("box_placements") or ())
        timeline_offset_frames = max(0, int(raw_clock.get("timeline_offset_frames") or 0))
        timeline_offset_sec = timeline_offset_frames / float(FPS)
        raw_dur = raw_clock.get("duration_frames")
        duration_frames = (
            max(0, int(raw_dur))
            if raw_dur is not None
            else max((int(p.get("end", 0)) for p in box_placements), default=0)
        )
        clock_end_sec = duration_frames / float(FPS)
        spans = (
            [{"start": 0, "end": duration_frames, "outputStart": 0, "outputEnd": duration_frames, "bridgeId": None}]
            if duration_frames > 0
            else []
        )
        parts = _output_parts(timeline, box_placements, spans, ignore_timeline_edits=True) if (box_placements and spans) else None
        audio_boxes = _audio_box_spans_from_spans(box_placements, spans) if box_placements else []
    else:
        box_placements = _box_placements(timeline)
        spans = _output_spans(timeline, active_bridges=active_bridges)
        parts = _output_parts(timeline, box_placements, spans) if (box_placements and spans) else None
        audio_boxes = _audio_box_spans_from_spans(box_placements, spans) if box_placements else None
    raw: list[dict[str, Any]] = []

    if src in ("dialogue", "both"):
        for item in _projected_dialogue(
            timeline,
            spans=spans,
            parts=parts,
            audio_boxes=audio_boxes,
            active_bridges=active_bridges,
            timeline_offset_sec=timeline_offset_sec,
        ):
            if not item.get("placed") or not item.get("sequence"):
                continue
            start, end = float(item["sequence"][0]), float(item["sequence"][1])
            if end - start <= EPSILON:
                continue
            cue = item["cue"]
            text = str(cue.get("text") or "").strip()
            if not text:
                continue
            speaker = str(cue.get("speaker") or "").strip()
            raw.append({
                "id": str(item["id"]),
                "source": "dialogue",
                "start": start,
                "end": end,
                "text": text,
                "speaker": speaker,
            })

    if src in ("timed_text", "both"):
        resolved_placements = _resolve_placements(
            timeline,
            placements,
            audio_boxes=audio_boxes,
            active_bridges=active_bridges,
            raw_clock_active=raw_clock is not None,
        )
        audio_clips = getattr(timeline, "audio_clips", None) or ()
        disabled_refs = getattr(timeline, "disabled_refs", None)
        text_lanes = getattr(timeline, "text_lanes", None) or ()
        if text_lanes:
            for lane in text_lanes:
                if isinstance(lane, dict) and lane.get("attachment"):
                    prefix = f"{lane.get('track', 'text')}:"
                    raw.extend(
                        _collect_timed_text_attachment(
                            lane["attachment"],
                            audio_clips,
                            resolved_placements,
                            id_prefix=prefix,
                            spans=spans,
                            parts=parts,
                            audio_boxes=audio_boxes,
                            disabled_refs=disabled_refs,
                            timeline_offset_sec=timeline_offset_sec,
                        )
                    )
        else:
            raw.extend(
                _collect_timed_text_attachment(
                    getattr(timeline, "timed_text", None),
                    audio_clips,
                    resolved_placements,
                    spans=spans,
                    parts=parts,
                    audio_boxes=audio_boxes,
                    disabled_refs=disabled_refs,
                    timeline_offset_sec=timeline_offset_sec,
                )
            )

    range_start = (in_f / float(FPS)) if in_f is not None else None
    range_end = (out_f / float(FPS)) if out_f is not None else None

    result: list[dict[str, Any]] = []
    for item in raw:
        s, e = item["start"], item["end"]
        if clock_end_sec is not None:
            s = max(s, 0.0)
            e = min(e, clock_end_sec)
            if e - s <= EPSILON:
                continue
        if range_start is not None and range_end is not None:
            s = max(s, range_start)
            e = min(e, range_end)
            if e - s <= EPSILON:
                continue
            s -= range_start
            e -= range_start
        start_ms = _milliseconds(s)
        end_ms = _milliseconds(e)
        if end_ms <= start_ms:
            continue
        display_text = format_cue_text(item["text"], item["speaker"], include_speakers=include_speakers)
        result.append({
            "id": item["id"],
            "source": item["source"],
            "start": s,
            "end": e,
            "start_ms": start_ms,
            "end_ms": end_ms,
            "text": item["text"],
            "speaker": item["speaker"],
            "display_text": display_text,
        })

    result.sort(key=lambda c: (c["start_ms"], c["end_ms"], c["source"], c["id"]))
    return result


def count_cues(timeline: Any, *, placements: Any = None, active_bridges: Any = None) -> dict[str, int]:
    """Return lightweight sequence-aligned cue counts per source for UI readiness."""
    dlg = len(collect_cues(timeline, source="dialogue", placements=placements, active_bridges=active_bridges))
    tt = len(collect_cues(timeline, source="timed_text", placements=placements, active_bridges=active_bridges))
    return {"dialogue": dlg, "timed_text": tt, "total": dlg + tt}


def format_cue_text(text: str, speaker: str = "", *, include_speakers: bool = False) -> str:
    clean = str(text or "").strip()
    if include_speakers and speaker:
        return f"{speaker.strip()}: {clean}"
    return clean


def _cue_text(cue: dict[str, Any], *, include_speakers: bool = False) -> str:
    if "text" in cue:
        return format_cue_text(cue["text"], cue.get("speaker", ""), include_speakers=include_speakers)
    return str(cue.get("display_text") or "").strip()


def cue_digest(
    cues: list[dict[str, Any]],
    *,
    include_speakers: bool = False,
) -> str:
    """Deterministic SHA-1 digest of projected subtitle cues for cache invalidation."""
    payload = [
        [
            c["start_ms"],
            c["end_ms"],
            _cue_text(c, include_speakers=include_speakers),
        ]
        for c in cues
    ]
    return hashlib.sha1(json.dumps(payload, separators=(",", ":")).encode("utf-8")).hexdigest()


def attach_subtitle_digest(
    spec: dict[str, Any],
    timeline: Any,
    *,
    placements: Any = None,
    active_bridges: Any = None,
) -> dict[str, Any]:
    """Return a copy of `spec` annotated with `subtitle_digest` when subtitles or burn-in are active."""
    if not isinstance(spec, dict) or timeline is None:
        return spec
    if not spec.get("burn_in_captions") and not spec.get("export_subtitles"):
        return spec
    cues = collect_cues(
        timeline,
        source=spec.get("subtitle_source", DEFAULT_SOURCE),
        include_speakers=bool(spec.get("subtitle_include_speakers", False)),
        in_frame=spec.get("in_frame"),
        out_frame=spec.get("out_frame"),
        placements=placements,
        active_bridges=active_bridges,
    )
    updated = dict(spec)
    updated["subtitle_digest"] = cue_digest(
        cues, include_speakers=bool(spec.get("subtitle_include_speakers", False))
    )
    return updated


def _sanitize_cue_lines(text: str, *, vtt: bool = False) -> str:
    # Collapse blank lines so SRT/VTT cue blocks are never split mid-cue.
    lines = [line.strip() for line in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    lines = [line for line in lines if line]
    joined = "\n".join(lines)
    if vtt:
        joined = joined.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return joined


def serialize_srt(cues: list[dict[str, Any]], *, include_speakers: bool = False) -> str:
    """Serialize projected cues into a valid UTF-8 SubRip (.srt) string."""
    blocks: list[str] = []
    for cue in cues:
        text = _cue_text(cue, include_speakers=include_speakers)
        body = _sanitize_cue_lines(text, vtt=False)
        if not body:
            continue
        start_tc = format_srt_timestamp(cue["start_ms"])
        end_tc = format_srt_timestamp(cue["end_ms"])
        blocks.append(f"{len(blocks) + 1}\n{start_tc} --> {end_tc}\n{body}")
    return ("\n\n".join(blocks) + "\n") if blocks else ""


def serialize_vtt(cues: list[dict[str, Any]], *, include_speakers: bool = False) -> str:
    """Serialize projected cues into a valid UTF-8 WebVTT (.vtt) string."""
    blocks: list[str] = []
    for cue in cues:
        text = _cue_text(cue, include_speakers=include_speakers)
        body = _sanitize_cue_lines(text, vtt=True)
        if not body:
            continue
        start_tc = format_vtt_timestamp(cue["start_ms"])
        end_tc = format_vtt_timestamp(cue["end_ms"])
        blocks.append(f"{start_tc} --> {end_tc}\n{body}")
    if not blocks:
        return "WEBVTT\n"
    return "WEBVTT\n\n" + "\n\n".join(blocks) + "\n"


def serialize_subtitles(
    cues: list[dict[str, Any]],
    *,
    fmt: str = DEFAULT_FORMAT,
    include_speakers: bool = False,
) -> str:
    resolved = normalize_format(fmt)
    if resolved == "vtt":
        return serialize_vtt(cues, include_speakers=include_speakers)
    return serialize_srt(cues, include_speakers=include_speakers)


# ---------------------------------------------------------------------------
# Pure-Python SRT and WebVTT parsers
# ---------------------------------------------------------------------------

_IMPORT_FORMAT_ALIASES: dict[str, str] = {
    "srt": "srt",
    "subrip": "srt",
    "vtt": "vtt",
    "webvtt": "vtt",
    "json": "json",
    "whisper": "json",
}

MAX_SUBTITLE_BYTES = 10 * 1024 * 1024
MAX_SUBTITLE_CUES = 10000

_TS_RE = re.compile(
    r"^(?P<neg>-)?(?:(?P<h>[0-9]+):)?(?P<m>[0-9]{1,2}):(?P<s>[0-9]{1,2})(?P<sep>[,.])(?P<ms>[0-9]{1,3})$"
)
_SRT_INDEX_RE = re.compile(r"^[0-9]+$")
_VTT_VOICE_OPEN_RE = re.compile(r"<v(?:\.[^.<>\s]+)*[ \t]+([^\s<>\n][^<>\n]*)>", re.IGNORECASE)
_VTT_INLINE_TAG_RE = re.compile(
    r"</?(?:v|c|i|b|u|ruby|rt|lang|font)(?:\.[^.<>\s]*)*(?:\s[^<>]*)?>|<[0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?\.[0-9]{1,3}>",
    re.IGNORECASE,
)
_SRT_INLINE_TAG_RE = re.compile(r"</?(?:i|b|u|font)(?:\s[^<>]*)?>", re.IGNORECASE)
_SPEAKER_PREFIX_RE = re.compile(r"^([^\W\d_](?:[^\W_]|[ .'\-]){0,39}):\s+(.+)$", re.DOTALL)
_VTT_ENTITIES = (
    ("&nbsp;", "\u00a0"),
    ("&lrm;", "\u200e"),
    ("&rlm;", "\u200f"),
    ("&lt;", "<"),
    ("&gt;", ">"),
    ("&amp;", "&"),
)


def _strip_bom_and_normalize(text: str) -> str:
    if not isinstance(text, str):
        raise ValueError("H3 Subtitles: subtitle content must be UTF-8 text.")
    if len(text.encode("utf-8")) > MAX_SUBTITLE_BYTES:
        raise ValueError(
            f"H3 Subtitles: subtitle content exceeds maximum size of {MAX_SUBTITLE_BYTES // (1024 * 1024)} MiB."
        )
    if text.startswith("\ufeff"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _unescape_vtt_entities(text: str) -> str:
    out = text
    for entity, replacement in _VTT_ENTITIES:
        if entity in out:
            out = out.replace(entity, replacement)
    return out


def _parse_timestamp_ms(token: str, *, line_no: int, allow_comma: bool = True) -> int:
    raw = token.strip()
    match = _TS_RE.match(raw)
    if not match:
        raise ValueError(f"H3 Subtitles: line {line_no}: invalid timestamp {raw!r}.")
    if match.group("neg"):
        raise ValueError(f"H3 Subtitles: line {line_no}: negative timestamp {raw!r} is not allowed.")
    if not allow_comma and match.group("sep") == ",":
        raise ValueError(f"H3 Subtitles: line {line_no}: WebVTT timestamp must use '.' not ',' ({raw!r}).")
    hours = int(match.group("h")) if match.group("h") is not None else 0
    minutes = int(match.group("m"))
    seconds = int(match.group("s"))
    if minutes >= 60 or seconds >= 60:
        raise ValueError(f"H3 Subtitles: line {line_no}: timestamp minutes/seconds out of range ({raw!r}).")
    ms_str = match.group("ms").ljust(3, "0")
    millis = int(ms_str)
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def _parse_timing_line(
    timing_line: str,
    *,
    line_no: int,
    vtt: bool = False,
) -> tuple[int, int]:
    if "-->" not in timing_line:
        raise ValueError(f"H3 Subtitles: line {line_no}: expected '-->' cue timing line.")
    left, right = timing_line.split("-->", 1)
    start_tok = left.strip()
    right_parts = right.strip().split()
    if not start_tok or not right_parts:
        raise ValueError(f"H3 Subtitles: line {line_no}: incomplete cue timing line {timing_line!r}.")
    end_tok = right_parts[0]
    start_ms = _parse_timestamp_ms(start_tok, line_no=line_no, allow_comma=not vtt)
    end_ms = _parse_timestamp_ms(end_tok, line_no=line_no, allow_comma=not vtt)
    if end_ms <= start_ms:
        raise ValueError(
            f"H3 Subtitles: line {line_no}: cue end ({end_tok}) must be after start ({start_tok})."
        )
    return start_ms, end_ms


def _clean_cue_body(
    lines: list[str],
    *,
    line_no: int,
    cue_index: int,
    vtt: bool = False,
    extract_speakers: bool = True,
) -> tuple[str, str]:
    raw_text = "\n".join(line.strip() for line in lines if line.strip()).strip()
    speaker = ""
    if vtt:
        if extract_speakers:
            voice_match = _VTT_VOICE_OPEN_RE.search(raw_text)
            if voice_match:
                speaker = _unescape_vtt_entities(voice_match.group(1)).strip()
        cleaned = _VTT_INLINE_TAG_RE.sub("", raw_text)
        cleaned = _unescape_vtt_entities(cleaned)
    else:
        cleaned = _SRT_INLINE_TAG_RE.sub("", raw_text)

    cleaned = "\n".join(part.strip() for part in cleaned.split("\n") if part.strip()).strip()
    if not cleaned:
        raise ValueError(f"H3 Subtitles: line {line_no}: cue {cue_index} has empty text.")

    token = timed_text.CONTROL.search(cleaned)
    if token:
        raise ValueError(
            f"H3 Subtitles: line {line_no}: cue {cue_index} contains unsupported H3 control token {token.group(0)!r}."
        )
    if speaker:
        speaker_token = timed_text.CONTROL.search(speaker)
        if speaker_token:
            raise ValueError(
                f"H3 Subtitles: line {line_no}: cue {cue_index} speaker contains unsupported H3 control token {speaker_token.group(0)!r}."
            )

    if extract_speakers and not speaker:
        prefix_match = _SPEAKER_PREFIX_RE.match(cleaned)
        if prefix_match and "://" not in cleaned[: prefix_match.end(1) + 3]:
            candidate_speaker = prefix_match.group(1).strip()
            remainder = prefix_match.group(2).strip()
            if candidate_speaker and remainder:
                speaker = candidate_speaker
                cleaned = remainder

    if not cleaned:
        raise ValueError(f"H3 Subtitles: line {line_no}: cue {cue_index} has empty text.")
    return cleaned, speaker


def _split_blocks_with_lines(normalized: str) -> list[tuple[int, list[str]]]:
    blocks: list[tuple[int, list[str]]] = []
    current: list[str] = []
    block_start = 1
    for idx, line in enumerate(normalized.split("\n"), 1):
        if line.strip() == "":
            if current:
                blocks.append((block_start, current))
                current = []
        else:
            if not current:
                block_start = idx
            current.append(line)
    if current:
        blocks.append((block_start, current))
    return blocks


def detect_subtitle_format(text: str, *, filename: str | None = None) -> str:
    """Detect subtitle format ('vtt', 'srt', or 'json') from content and optional filename."""
    normalized = _strip_bom_and_normalize(text)
    stripped = normalized.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        return "json"
    if stripped.startswith("WEBVTT") and (len(stripped) == 6 or stripped[6] in (" ", "\t", "\n")):
        return "vtt"
    if filename:
        ext = os.path.splitext(str(filename).strip().lower())[1]
        if ext == ".vtt":
            return "vtt"
        if ext == ".srt":
            return "srt"
        if ext == ".json":
            return "json"
    return "srt"


def parse_srt(text: str, *, extract_speakers: bool = True) -> list[dict[str, Any]]:
    """Parse UTF-8 SubRip (.srt) text into validated cue dicts."""
    normalized = _strip_bom_and_normalize(text)
    blocks = _split_blocks_with_lines(normalized)
    if not blocks:
        raise ValueError("H3 Subtitles: SRT content contains no subtitle cues.")
    cues: list[dict[str, Any]] = []
    for start_line, lines in blocks:
        timing_idx = 0
        if "-->" not in lines[0]:
            if len(lines) >= 2 and "-->" in lines[1]:
                # Optional numeric SRT sequence index on first line
                if not _SRT_INDEX_RE.fullmatch(lines[0].strip()):
                    raise ValueError(
                        f"H3 Subtitles: line {start_line}: invalid SRT cue index {lines[0].strip()!r}."
                    )
                timing_idx = 1
            else:
                raise ValueError(
                    f"H3 Subtitles: line {start_line}: expected SRT cue timing line ('-->')."
                )
        if len(cues) >= MAX_SUBTITLE_CUES:
            raise ValueError(f"H3 Subtitles: subtitle content exceeds maximum of {MAX_SUBTITLE_CUES} cues.")
        timing_line_no = start_line + timing_idx
        start_ms, end_ms = _parse_timing_line(lines[timing_idx], line_no=timing_line_no, vtt=False)
        body_lines = lines[timing_idx + 1 :]
        if not body_lines:
            raise ValueError(
                f"H3 Subtitles: line {timing_line_no}: cue {len(cues) + 1} has empty text."
            )
        clean_text, speaker = _clean_cue_body(
            body_lines,
            line_no=timing_line_no + 1,
            cue_index=len(cues) + 1,
            vtt=False,
            extract_speakers=extract_speakers,
        )
        cues.append({
            "id": f"cue{len(cues) + 1}",
            "start": start_ms / 1000.0,
            "end": end_ms / 1000.0,
            "start_ms": start_ms,
            "end_ms": end_ms,
            "text": clean_text,
            "speaker": speaker,
        })
    if not cues:
        raise ValueError("H3 Subtitles: SRT content contains no subtitle cues.")
    return cues


def parse_vtt(text: str, *, extract_speakers: bool = True) -> list[dict[str, Any]]:
    """Parse UTF-8 WebVTT (.vtt) text into validated cue dicts."""
    normalized = _strip_bom_and_normalize(text)
    blocks = _split_blocks_with_lines(normalized)
    if not blocks:
        raise ValueError("H3 Subtitles: WebVTT content is empty (missing WEBVTT header).")
    header_line_no, header_lines = blocks[0]
    first_header = header_lines[0].strip()
    if not (first_header == "WEBVTT" or first_header.startswith(("WEBVTT ", "WEBVTT\t"))):
        raise ValueError(f"H3 Subtitles: line {header_line_no}: WebVTT file must begin with 'WEBVTT' header.")

    cues: list[dict[str, Any]] = []
    for start_line, lines in blocks[1:]:
        head = lines[0].strip()
        if (
            head == "NOTE"
            or head.startswith(("NOTE ", "NOTE\t"))
            or head == "STYLE"
            or head.startswith(("STYLE ", "STYLE\t"))
            or head == "REGION"
            or head.startswith(("REGION ", "REGION\t"))
        ):
            continue
        timing_idx = 0
        if "-->" not in lines[0]:
            if len(lines) >= 2 and "-->" in lines[1]:
                timing_idx = 1
            else:
                raise ValueError(
                    f"H3 Subtitles: line {start_line}: expected WebVTT cue timing line ('-->')."
                )
        timing_line_no = start_line + timing_idx
        if len(cues) >= MAX_SUBTITLE_CUES:
            raise ValueError(f"H3 Subtitles: subtitle content exceeds maximum of {MAX_SUBTITLE_CUES} cues.")
        start_ms, end_ms = _parse_timing_line(lines[timing_idx], line_no=timing_line_no, vtt=True)
        body_lines = lines[timing_idx + 1 :]
        if not body_lines:
            raise ValueError(
                f"H3 Subtitles: line {timing_line_no}: cue {len(cues) + 1} has empty text."
            )
        clean_text, speaker = _clean_cue_body(
            body_lines,
            line_no=timing_line_no + 1,
            cue_index=len(cues) + 1,
            vtt=True,
            extract_speakers=extract_speakers,
        )
        cues.append({
            "id": f"cue{len(cues) + 1}",
            "start": start_ms / 1000.0,
            "end": end_ms / 1000.0,
            "start_ms": start_ms,
            "end_ms": end_ms,
            "text": clean_text,
            "speaker": speaker,
        })
    if not cues:
        raise ValueError("H3 Subtitles: WebVTT content contains no subtitle cues.")
    return cues


def parse_subtitles(
    text: str,
    *,
    fmt: str | None = None,
    filename: str | None = None,
    extract_speakers: bool = True,
) -> list[dict[str, Any]]:
    """Parse UTF-8 SRT or WebVTT text (with optional format auto-detection) into cue dicts."""
    if fmt is None or str(fmt).strip().lower() in ("", "auto"):
        resolved = detect_subtitle_format(text, filename=filename)
    else:
        key = str(fmt).strip().lower()
        if key not in _IMPORT_FORMAT_ALIASES:
            raise ValueError(f"H3 Subtitles: unknown subtitle format {fmt!r}; choose srt or vtt.")
        resolved = _IMPORT_FORMAT_ALIASES[key]
    if resolved == "vtt":
        return parse_vtt(text, extract_speakers=extract_speakers)
    if resolved == "srt":
        return parse_srt(text, extract_speakers=extract_speakers)
    raise ValueError(f"H3 Subtitles: unsupported subtitle format {resolved!r}; choose srt or vtt.")


def import_subtitles_request(body: Any, *, check_cancelled: Any = None) -> dict[str, Any]:
    """Parse and validate UTF-8 SRT, WebVTT, or Whisper JSON subtitles into timed_text or dialogue cues."""
    if not isinstance(body, dict):
        return {"ok": False, "error": "H3 Timeline: the subtitle import request must be a JSON object"}
    try:
        import copy as _copy
        import hashlib as _hashlib
        import json as _json
        import math as _math
        from . import dialogue as _dialogue

        if check_cancelled is not None:
            check_cancelled()
        content = body.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("H3 Subtitles: 'content' must be a non-empty UTF-8 subtitle string.")
        content_bytes = content.encode("utf-8")
        if len(content_bytes) > MAX_SUBTITLE_BYTES:
            raise ValueError(
                f"H3 Subtitles: subtitle content exceeds maximum size of {MAX_SUBTITLE_BYTES // (1024 * 1024)} MiB."
            )
        fmt_raw = body.get("format", "auto")
        fmt_norm = str(fmt_raw or "auto").strip().lower()
        if fmt_norm not in ("auto", "srt", "subrip", "vtt", "webvtt", "json", "whisper"):
            raise ValueError(f"H3 Subtitles: unknown subtitle format {fmt_raw!r}; choose auto, srt, vtt, or json.")
        target_type = str(body.get("target_type") or "timed_text").strip().lower()
        if target_type not in ("timed_text", "dialogue"):
            raise ValueError(
                f"H3 Subtitles: unknown target_type {target_type!r}; choose timed_text or dialogue."
            )
        audio_slot = str(body.get("audio_slot") or "audio1").strip()
        if re.fullmatch(r"audio[1-9][0-9]*", audio_slot) is None:
            raise ValueError(
                f"H3 Subtitles: audio_slot must be a canonical audio slot such as audio1 or audio4, got {audio_slot!r}."
            )
        raw_filename = body.get("filename")
        detected_fmt = (
            timed_text.detect_format(content, filename=raw_filename)
            if fmt_norm == "auto"
            else ("json" if fmt_norm in ("json", "whisper") else "vtt" if fmt_norm in ("vtt", "webvtt") else "srt")
        )
        default_ext = ".json" if detected_fmt == "json" else f".{detected_fmt}"
        source_name = str(raw_filename).strip() if isinstance(raw_filename, str) and raw_filename.strip() else f"subtitles{default_ext}"
        source_sha256 = _hashlib.sha256(content_bytes).hexdigest()

        if target_type == "timed_text":
            attachment = timed_text.import_subtitles(content, source_name, source_sha256, fmt=detected_fmt)
            attachment["audio_slot"] = audio_slot
            attachment = timed_text.validate(attachment)
            return {
                "ok": True,
                "format": detected_fmt,
                "target_type": "timed_text",
                "source_name": source_name,
                "source_sha256": source_sha256,
                "audio_slot": audio_slot,
                "cue_count": len(attachment.get("cues", [])),
                "timed_text": attachment,
            }

        # target_type == "dialogue"
        rec_file = body.get("recording_file")
        if rec_file is None and body.get("timeline") is not None:
            tl_raw = body["timeline"]
            tl_obj = _json.loads(tl_raw) if isinstance(tl_raw, str) else tl_raw
            if isinstance(tl_obj, dict):
                for clip in tl_obj.get("audio_clips") or ():
                    if isinstance(clip, dict) and clip.get("slot") == audio_slot and isinstance(clip.get("file"), dict):
                        rec_file = _copy.deepcopy(clip["file"])
                        break
        if not isinstance(rec_file, dict) or not isinstance(rec_file.get("filename"), str) or not rec_file["filename"].strip():
            raise ValueError(
                f"H3 Subtitles: dialogue import requires recording_file or a timeline audio clip on {audio_slot!r}."
            )
        recording = {
            "slot": audio_slot,
            "file": {
                "type": str(rec_file.get("type") or "input"),
                "subfolder": str(rec_file.get("subfolder") or ""),
                "filename": rec_file["filename"],
            },
        }
        raw_existing_ids = body.get("existing_ids")
        if raw_existing_ids is not None and not isinstance(raw_existing_ids, (list, tuple)):
            raise ValueError("H3 Subtitles: 'existing_ids' must be a list of cue ID strings.")
        used_ids = {
            str(item) for item in (raw_existing_ids or ())
            if isinstance(item, str) and item
        }
        next_idx = 0

        def _next_id() -> str:
            nonlocal next_idx
            while True:
                next_idx += 1
                candidate = f"c{next_idx}"
                if candidate not in used_ids:
                    used_ids.add(candidate)
                    return candidate

        if detected_fmt == "json":
            data = _json.loads(content.lstrip("\ufeff"))
            if isinstance(data, list):
                raw_segments = data
            elif isinstance(data, dict) and isinstance(data.get("segments"), list):
                raw_segments = data["segments"]
            elif isinstance(data, dict) and isinstance(data.get("chunks"), list):
                raw_segments = data["chunks"]
            else:
                raise ValueError(
                    "H3 Subtitles: JSON dialogue transcript needs segments, chunks, or a timing array."
                )
            if len(raw_segments) > MAX_SUBTITLE_CUES:
                raise ValueError(
                    f"H3 Subtitles: subtitle content exceeds maximum of {MAX_SUBTITLE_CUES} cues."
                )
            parsed_items = []
            for idx, seg in enumerate(raw_segments, 1):
                if not isinstance(seg, dict):
                    raise ValueError(f"H3 Subtitles: transcript segment {idx} must be an object.")
                s_val, e_val = seg.get("start"), seg.get("end")
                if "timestamp" in seg:
                    ts = seg["timestamp"]
                    if not isinstance(ts, (list, tuple)) or len(ts) != 2:
                        raise ValueError(f"H3 Subtitles: transcript segment {idx} timestamp must have start and end.")
                    s_val, e_val = ts
                text_val = str(seg.get("text") if seg.get("text") is not None else seg.get("value") or "").strip()
                speaker_val = seg.get("speaker") if isinstance(seg.get("speaker"), str) else ""
                if not text_val:
                    raise ValueError(f"H3 Subtitles: transcript segment {idx} has empty text.")
                token = timed_text.CONTROL.search(text_val)
                if token:
                    raise ValueError(
                        f"H3 Subtitles: transcript segment {idx} contains unsupported H3 control token {token.group(0)!r}."
                    )
                if speaker_val:
                    sp_token = timed_text.CONTROL.search(speaker_val)
                    if sp_token:
                        raise ValueError(
                            f"H3 Subtitles: transcript segment {idx} speaker contains unsupported H3 control token {sp_token.group(0)!r}."
                        )
                if (
                    isinstance(s_val, bool)
                    or isinstance(e_val, bool)
                    or not isinstance(s_val, (int, float))
                    or not isinstance(e_val, (int, float))
                    or not _math.isfinite(s_val)
                    or not _math.isfinite(e_val)
                    or s_val < 0
                    or e_val <= s_val
                ):
                    raise ValueError(f"H3 Subtitles: transcript segment {idx} has invalid timing ({s_val!r} -> {e_val!r}).")
                parsed_items.append({"start": float(s_val), "end": float(e_val), "text": text_val, "speaker": speaker_val})
        else:
            parsed_items = parse_subtitles(
                content, fmt=detected_fmt, filename=source_name, extract_speakers=True
            )

        if not parsed_items:
            raise ValueError("H3 Subtitles: subtitle content contains no dialogue cues.")
        cues = [
            {
                "id": _next_id(),
                "recording": _copy.deepcopy(recording),
                "start": item["start"],
                "end": item["end"],
                "text": item["text"],
                "speaker": item.get("speaker", ""),
                "portrayal": "unknown",
                "origin": "transcript",
            }
            for item in parsed_items
        ]
        validated = _dialogue.validate({"version": _dialogue.VERSION, "cues": cues, "observed": []})
        return {
            "ok": True,
            "format": detected_fmt,
            "target_type": "dialogue",
            "source_name": source_name,
            "source_sha256": source_sha256,
            "audio_slot": audio_slot,
            "cue_count": len(validated["cues"]),
            "cues": validated["cues"],
        }
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}


def _atomic_write_utf8(path: str, content: str) -> int:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    data = content.encode("utf-8")
    fd, tmp_path = tempfile.mkstemp(dir=parent or ".", prefix=f".{os.path.basename(path)}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return len(data)


def export_subtitles(
    folder: str,
    name: str,
    timeline: Any,
    *,
    fmt: str = DEFAULT_FORMAT,
    source: str = DEFAULT_SOURCE,
    include_speakers: bool = False,
    in_frame: int | None = None,
    out_frame: int | None = None,
    placements: Any = None,
    active_bridges: Any = None,
    raw_clock: dict[str, Any] | None = None,
    file_prefix: str | None = None,
    allow_empty: bool = False,
) -> dict[str, Any]:
    """Export output-timeline-aligned cues to a UTF-8 `.srt` or `.vtt` file inside `folder`."""
    resolved_fmt = normalize_format(fmt)
    resolved_src = normalize_source(source)
    in_f, out_f = _parse_range(in_frame, out_frame)
    cues = collect_cues(
        timeline,
        source=resolved_src,
        include_speakers=bool(include_speakers),
        in_frame=in_f,
        out_frame=out_f,
        placements=placements,
        active_bridges=active_bridges,
        raw_clock=raw_clock,
    )
    if not cues and not allow_empty:
        raise ValueError(
            "H3 Subtitles: no subtitle cues found for the selected source and range."
        )
    spec = SUBTITLE_FORMATS[resolved_fmt]
    ext = spec["extension"]
    filename = f"{file_prefix or name}{ext}"
    path = os.path.join(folder, filename)
    text = serialize_subtitles(cues, fmt=resolved_fmt, include_speakers=bool(include_speakers))
    size = _atomic_write_utf8(path, text)
    digest = cue_digest(cues, include_speakers=bool(include_speakers))
    return {
        "format": resolved_fmt,
        "source": resolved_src,
        "filename": filename,
        "file": filename,
        "path": path,
        "extension": ext,
        "mime_type": spec["mime_type"],
        "cues": len(cues),
        "size": size,
        "digest": digest,
        "include_speakers": bool(include_speakers),
        "in_frame": in_f,
        "out_frame": out_f,
    }


def export_delivery_subtitles(
    folder: str,
    file_prefix: str,
    timeline: Any,
    spec: dict[str, Any],
    *,
    placements: Any = None,
    active_bridges: Any = None,
    raw_clock: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Export paired `.srt` and/or `.vtt` sidecar(s) for a delivery video build."""
    if not isinstance(spec, dict) or not spec.get("export_subtitles") or timeline is None:
        return []
    sidecar_fmt = normalize_sidecar_format(spec.get("subtitle_format", DEFAULT_FORMAT))
    formats = ("srt", "vtt") if sidecar_fmt == "both" else (sidecar_fmt,)
    source = normalize_source(spec.get("subtitle_source", DEFAULT_SOURCE))
    include_speakers = bool(spec.get("subtitle_include_speakers", False))
    in_f = spec.get("in_frame")
    out_f = spec.get("out_frame")
    cues = collect_cues(
        timeline,
        source=source,
        include_speakers=include_speakers,
        in_frame=in_f,
        out_frame=out_f,
        placements=placements,
        active_bridges=active_bridges,
        raw_clock=raw_clock,
    )
    if not cues:
        return []
    written: list[dict[str, Any]] = []
    for fmt in formats:
        written.append(
            export_subtitles(
                folder,
                file_prefix,
                timeline,
                fmt=fmt,
                source=source,
                include_speakers=include_speakers,
                in_frame=in_f,
                out_frame=out_f,
                placements=placements,
                active_bridges=active_bridges,
                raw_clock=raw_clock,
                file_prefix=file_prefix,
                allow_empty=False,
            )
        )
    return written


# ---------------------------------------------------------------------------
# Caption burn-in (lazy PIL / NumPy imports only when rendering frames)
# ---------------------------------------------------------------------------

def active_captions_at(
    cues: list[dict[str, Any]],
    time_sec: float,
    *,
    include_speakers: bool = False,
) -> list[str]:
    """Return active cue strings at `time_sec` (half-open `[start, end)`)."""
    t = float(time_sec)
    active: list[str] = []
    for cue in cues:
        if cue["start"] - EPSILON <= t < cue["end"] - EPSILON:
            text = _cue_text(cue, include_speakers=include_speakers)
            if text:
                active.append(text)
    return active


def _load_caption_font(size_px: int, *, cjk: bool = False):
    from PIL import ImageFont

    size = max(12, int(size_px))
    for candidate in _font_candidates(cjk=cjk):
        if os.path.isfile(candidate):
            try:
                return ImageFont.truetype(candidate, size=size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _wrap_text(
    draw: Any,
    text: str,
    font: Any,
    max_width: int,
    *,
    stroke_width: int = 0,
) -> list[str]:
    def _measure(sample: str) -> int:
        bbox = draw.textbbox((0, 0), sample, font=font, stroke_width=stroke_width)
        return int(bbox[2] - bbox[0])

    def _split_token(token: str) -> list[str]:
        if _measure(token) <= max_width or len(token) <= 1:
            return [token]
        pieces: list[str] = []
        buf = ""
        for ch in token:
            trial = buf + ch
            if buf and _measure(trial) > max_width:
                pieces.append(buf)
                buf = ch
            else:
                buf = trial
        if buf:
            pieces.append(buf)
        return pieces

    lines: list[str] = []
    for paragraph in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        words = paragraph.split()
        if not words:
            continue
        current = ""
        for word in words:
            pieces = _split_token(word)
            for idx, piece in enumerate(pieces):
                if not current:
                    current = piece
                elif idx == 0 and _measure(f"{current} {piece}") <= max_width:
                    current = f"{current} {piece}"
                else:
                    lines.append(current)
                    current = piece
        if current:
            lines.append(current)
    return lines


_HDR_SPACES = ("HDR", "HDR PQ")
_BT709_TO_BT2020_ROWS = (
    (0.6274040, 0.3292820, 0.0433136),
    (0.0690970, 0.9195400, 0.0113612),
    (0.0163916, 0.0880132, 0.8955950),
)
_BT2020_LUMA_WEIGHTS = (0.2627, 0.6780, 0.0593)
_HLG_A, _HLG_B, _HLG_C = 0.17883277, 0.28466892, 0.55991073
_PQ_M1, _PQ_M2, _PQ_C1, _PQ_C2, _PQ_C3 = 0.1593017578125, 78.84375, 0.8359375, 18.8515625, 18.6875
_HLG_PEAK = 1000.0
_SDR_WHITE_PQ = 203.0


def _srgb_overlay_to_target_space(rgb_ov: Any, target_space: str) -> Any:
    """Map float32 `[H, W, 3]` sRGB overlay values to `target_space` (`HDR PQ` or `HDR`) using NumPy.

    Matches ITU-R BT.2408 / `h3_continuity.color.convert` (203 nits for PQ, ~75% signal for HLG)
    without importing `torch`.
    """
    if target_space not in _HDR_SPACES:
        return rgb_ov
    import numpy as np

    v = np.clip(rgb_ov.astype(np.float32, copy=False), 0.0, 1.0)
    srgb_lin = np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)
    bt709_to_bt2020 = np.asarray(_BT709_TO_BT2020_ROWS, dtype=np.float32)
    linear = np.maximum(srgb_lin @ bt709_to_bt2020.T, 0.0)
    if target_space == "HDR PQ":
        y = np.clip((linear * _SDR_WHITE_PQ) / 10000.0, 0.0, 1.0) ** _PQ_M1
        out = ((_PQ_C1 + _PQ_C2 * y) / (1.0 + _PQ_C3 * y)) ** _PQ_M2
    else:
        display = linear * (_SDR_WHITE_PQ / _HLG_PEAK)
        luma_weights = np.asarray(_BT2020_LUMA_WEIGHTS, dtype=np.float32)
        luma = np.maximum(np.sum(display * luma_weights, axis=-1, keepdims=True), 1e-9)
        scene = np.maximum(display * (luma ** (-0.2 / 1.2)), 0.0)
        out = np.where(
            scene <= (1.0 / 12.0),
            np.sqrt(3.0 * scene),
            _HLG_A * np.log(np.maximum(12.0 * scene - _HLG_B, 1e-12)) + _HLG_C,
        )
    return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)


class CaptionBurnInRenderer:
    """Renders wrapped open captions onto float32 RGB `[H, W, 3]` frames using Pillow.

    Caches rendered RGBA overlays by `(active_texts, width, height, target_space)` so consecutive
    frames displaying the same caption incur only a lightweight array blend.
    """

    def __init__(self, cues: list[dict[str, Any]], *, include_speakers: bool = False):
        self.cues = list(cues)
        self.include_speakers = bool(include_speakers)
        self._cache: dict[tuple[tuple[str, ...], int, int, str], tuple[Any, Any]] = {}
        self._fonts: dict[tuple[int, bool], Any] = {}

    @property
    def has_cues(self) -> bool:
        return bool(self.cues)

    def active_texts(self, time_sec: float) -> tuple[str, ...]:
        if not self.cues:
            return ()
        return tuple(active_captions_at(self.cues, time_sec, include_speakers=self.include_speakers))

    def has_caption_at(self, time_sec: float) -> bool:
        return bool(self.active_texts(time_sec))

    def _font_for(self, height: int, *, cjk: bool = False):
        size = max(14, int(round(height * 0.045)))
        cache_key = (size, bool(cjk))
        font = self._fonts.get(cache_key)
        if font is None:
            font = _load_caption_font(size, cjk=cjk)
            self._fonts[cache_key] = font
        return font, size

    def _render_overlay(
        self,
        texts: tuple[str, ...],
        width: int,
        height: int,
        target_space: str = "sRGB",
    ):
        cache_space = target_space if target_space in _HDR_SPACES else "sRGB"
        key = (texts, width, height, cache_space)
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        import numpy as np
        from PIL import Image, ImageDraw

        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        needs_cjk = any(_has_cjk(t) for t in texts)
        font, font_size = self._font_for(height, cjk=needs_cjk)
        stroke_w = max(1, font_size // 12)
        max_text_w = max(40, int(width * 0.86))
        wrapped: list[str] = []
        for t in texts:
            wrapped.extend(_wrap_text(draw, t, font, max_text_w, stroke_width=stroke_w))
        if not wrapped:
            empty = (None, None)
            self._cache[key] = empty
            return empty

        line_metrics = []
        for line in wrapped:
            bbox = draw.textbbox((0, 0), line, font=font, stroke_width=stroke_w)
            lw = max(1, bbox[2] - bbox[0])
            lh = max(font_size, bbox[3] - bbox[1])
            line_metrics.append((line, lw, lh, bbox[0], bbox[1]))

        line_gap = max(4, font_size // 5)
        pad_x = max(10, font_size // 2)
        pad_y = max(6, font_size // 3)
        block_w = min(width - 8, max(m[1] for m in line_metrics) + pad_x * 2)
        block_h = sum(m[2] for m in line_metrics) + line_gap * (len(line_metrics) - 1) + pad_y * 2
        margin_bottom = max(10, int(height * 0.06))

        box_x0 = max(4, (width - block_w) // 2)
        box_y1 = max(block_h + 4, height - margin_bottom)
        box_y0 = max(4, box_y1 - block_h)
        box_x1 = min(width - 4, box_x0 + block_w)
        radius = max(4, font_size // 4)
        try:
            draw.rounded_rectangle((box_x0, box_y0, box_x1, box_y1), radius=radius, fill=(0, 0, 0, 178))
        except AttributeError:
            draw.rectangle((box_x0, box_y0, box_x1, box_y1), fill=(0, 0, 0, 178))

        cursor_y = box_y0 + pad_y
        for line, lw, lh, bx0, by0 in line_metrics:
            text_x = (width - lw) // 2 - bx0
            text_y = cursor_y - by0
            draw.text(
                (text_x, text_y),
                line,
                font=font,
                fill=(255, 255, 255, 255),
                stroke_width=stroke_w,
                stroke_fill=(0, 0, 0, 235),
            )
            cursor_y += lh + line_gap

        rgba = np.asarray(overlay, dtype=np.float32) / 255.0
        if cache_space in _HDR_SPACES:
            rgb_ov = _srgb_overlay_to_target_space(rgba[:, :, :3], cache_space)
            alpha_ov = rgba[:, :, 3:4].copy()
        else:
            rgb_ov = rgba[:, :, :3]
            alpha_ov = rgba[:, :, 3:4]
        if len(self._cache) >= 64:
            self._cache.clear()
        self._cache[key] = (rgb_ov, alpha_ov)
        return rgb_ov, alpha_ov

    def apply(self, rgb: Any, time_sec: float, target_space: str = "sRGB") -> Any:
        """Composite active captions onto a uint8 `[0, 255]` or float32 `[0, 1]` RGB `[H, W, 3]` array."""
        texts = self.active_texts(time_sec)
        if not texts:
            return rgb
        import numpy as np

        height, width = int(rgb.shape[0]), int(rgb.shape[1])
        rgb_ov, alpha_ov = self._render_overlay(texts, width, height, target_space=target_space)
        if rgb_ov is None:
            return rgb
        if rgb.dtype == np.uint8:
            base = rgb.astype(np.float32) * (1.0 / 255.0)
            blended = base * (1.0 - alpha_ov) + rgb_ov * alpha_ov
            return np.clip(np.rint(blended * 255.0), 0.0, 255.0).astype(np.uint8)
        blended = rgb * (1.0 - alpha_ov) + rgb_ov * alpha_ov
        return np.clip(blended, 0.0, 1.0).astype(np.float32, copy=False)


def make_burn_in_renderer(
    timeline: Any,
    spec: dict[str, Any] | None,
    *,
    placements: Any = None,
    active_bridges: Any = None,
    raw_clock: dict[str, Any] | None = None,
) -> CaptionBurnInRenderer | None:
    """Create a CaptionBurnInRenderer for `spec` if burn-in is enabled and cues exist."""
    if timeline is None or not isinstance(spec, dict) or not spec.get("burn_in_captions"):
        return None
    if not pillow_available():
        raise ValueError(
            "H3 Subtitles: caption burn-in requires Pillow (PIL), which is unavailable in this Python environment."
        )
    include_speakers = bool(spec.get("subtitle_include_speakers", False))
    cues = collect_cues(
        timeline,
        source=spec.get("subtitle_source", DEFAULT_SOURCE),
        include_speakers=include_speakers,
        in_frame=spec.get("in_frame"),
        out_frame=spec.get("out_frame"),
        placements=placements,
        active_bridges=active_bridges,
        raw_clock=raw_clock,
    )
    if not cues:
        return None
    return CaptionBurnInRenderer(cues, include_speakers=include_speakers)
