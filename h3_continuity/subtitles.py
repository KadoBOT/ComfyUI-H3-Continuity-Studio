"""SRT and WebVTT subtitle serialization and optional Pillow caption burn-in.

Pure Python at import time (zero torch, av, PIL, numpy, or ComfyUI imports) so offline
unit tests run standalone. Pillow and NumPy are imported lazily only when burning
captions onto video frames.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import tempfile
from typing import Any

from . import dialogue, timed_text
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

_FONT_CANDIDATES: tuple[str, ...] = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/arial.ttf",
)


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


def _resolve_placements(timeline: Any, placements: Any) -> Any:
    if placements is not None:
        return placements
    audio_clips = getattr(timeline, "audio_clips", None) or ()
    needs_placements = any(
        isinstance(clip, dict) and ("box_windows" in clip or clip.get("through_bridges") is True)
        for clip in audio_clips
    )
    if not needs_placements:
        return None
    try:
        from . import timeline as rules
        return rules.resolved_audio(timeline)
    except Exception:
        return None


def _collect_timed_text_attachment(
    attachment: dict[str, Any] | None,
    audio_clips: Any,
    placements: Any,
    *,
    id_prefix: str = "",
) -> list[dict[str, Any]]:
    if not isinstance(attachment, dict) or not attachment.get("enabled"):
        return []
    effective = timed_text.clock(attachment, audio_clips)
    if not effective.get("resolved"):
        return []
    windows = timed_text._per_box(attachment, effective, placements)
    items: list[dict[str, Any]] = []
    if windows is not None:
        for window in windows:
            win_eff = {
                "start": window["start"],
                "source_start": window["source_start"],
                "duration": window["duration"],
                "resolved": True,
            }
            items.extend(
                timed_text._ranges(
                    attachment.get("cues", []),
                    win_eff,
                    win_eff["source_start"],
                    win_eff["source_start"] + win_eff["duration"],
                )
            )
    else:
        items.extend(
            timed_text._ranges(
                attachment.get("cues", []),
                effective,
                effective["source_start"],
                effective["source_start"] + effective["duration"],
            )
        )
    out: list[dict[str, Any]] = []
    for item in items:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        start = float(item["movie_start"])
        end = float(item["movie_end"])
        if end - start <= EPSILON:
            continue
        out.append({
            "id": f"{id_prefix}{item['id']}",
            "source": "timed_text",
            "start": start,
            "end": end,
            "text": text,
            "speaker": "",
        })
    return out


def _projected_dialogue(timeline: Any) -> list[dict[str, Any]]:
    try:
        return dialogue.projected(timeline)
    except ImportError:
        pass
    # Pure-Python fallback when optional runtime dependencies (e.g. numpy via timeline/store)
    # are not installed. Mirrors dialogue.binding + dialogue.projected for standard clips.
    audio_clips = getattr(timeline, "audio_clips", None) or ()
    disabled_refs = set(getattr(timeline, "disabled_refs", None) or ())
    replacements = getattr(timeline, "reference_replacements", None) or {}
    result: list[dict[str, Any]] = []
    for cue in dialogue.cues(timeline):
        slot = cue["recording"]["slot"]
        clip = next((item for item in audio_clips if item.get("slot") == slot), None)
        if clip is None or slot in disabled_refs:
            state = "missing"
            clip = None
        else:
            slot_file = replacements.get(slot)
            if isinstance(slot_file, dict) and "file" in slot_file:
                slot_file = slot_file["file"]
            elif slot_file is None:
                slot_file = clip.get("file")
            if not dialogue._same_file(slot_file, cue["recording"]["file"]):
                state = "changed"
            else:
                state = "bound"
        where = dialogue.placed(cue, clip) if state == "bound" and clip is not None else None
        result.append({
            "id": cue["id"],
            "cue": cue,
            "state": state,
            "slot": slot,
            "aligned": dialogue.is_aligned(cue),
            "placed": where is not None,
            "cut": bool(where and where["cut"]),
            "sequence": where and where["sequence"],
            "frames": where and where["frames"],
            "segments": where["segments"] if where else [],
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
) -> list[dict[str, Any]]:
    """Collect sequence-aligned subtitle cues from dialogue and/or timed_text.

    When `in_frame` and `out_frame` are provided, clips cues to `[in_frame / FPS, out_frame / FPS)`
    and shifts surviving timestamps to zero relative to `in_frame / FPS`.
    """
    src = normalize_source(source)
    in_f, out_f = _parse_range(in_frame, out_frame)
    raw: list[dict[str, Any]] = []

    if src in ("dialogue", "both"):
        for item in _projected_dialogue(timeline):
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
        resolved_placements = _resolve_placements(timeline, placements)
        audio_clips = getattr(timeline, "audio_clips", None) or ()
        text_lanes = getattr(timeline, "text_lanes", None) or ()
        if text_lanes:
            for lane in text_lanes:
                if isinstance(lane, dict) and lane.get("attachment"):
                    prefix = f"{lane.get('track', 'text')}:"
                    raw.extend(
                        _collect_timed_text_attachment(
                            lane["attachment"], audio_clips, resolved_placements, id_prefix=prefix
                        )
                    )
        else:
            raw.extend(
                _collect_timed_text_attachment(
                    getattr(timeline, "timed_text", None), audio_clips, resolved_placements
                )
            )

    range_start = (in_f / float(FPS)) if in_f is not None else None
    range_end = (out_f / float(FPS)) if out_f is not None else None

    result: list[dict[str, Any]] = []
    for item in raw:
        s, e = item["start"], item["end"]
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


def count_cues(timeline: Any, *, placements: Any = None) -> dict[str, int]:
    """Return lightweight sequence-aligned cue counts per source for UI readiness."""
    dlg = len(collect_cues(timeline, source="dialogue", placements=placements))
    tt = len(collect_cues(timeline, source="timed_text", placements=placements))
    return {"dialogue": dlg, "timed_text": tt, "total": dlg + tt}


def format_cue_text(text: str, speaker: str = "", *, include_speakers: bool = False) -> str:
    clean = str(text or "").strip()
    if include_speakers and speaker:
        return f"{speaker.strip()}: {clean}"
    return clean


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
            format_cue_text(c["text"], c.get("speaker", ""), include_speakers=include_speakers),
        ]
        for c in cues
    ]
    return hashlib.sha1(json.dumps(payload, separators=(",", ":")).encode("utf-8")).hexdigest()


def attach_subtitle_digest(
    spec: dict[str, Any],
    timeline: Any,
    *,
    placements: Any = None,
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
        joined = joined.replace("-->", "-\u200b->")
    return joined


def serialize_srt(cues: list[dict[str, Any]], *, include_speakers: bool = False) -> str:
    """Serialize projected cues into a valid UTF-8 SubRip (.srt) string."""
    blocks: list[str] = []
    for idx, cue in enumerate(cues, 1):
        text = cue.get("display_text") if not include_speakers else format_cue_text(
            cue["text"], cue.get("speaker", ""), include_speakers=True
        )
        if not text:
            text = format_cue_text(cue["text"], cue.get("speaker", ""), include_speakers=include_speakers)
        body = _sanitize_cue_lines(text, vtt=False)
        if not body:
            continue
        start_tc = format_srt_timestamp(cue["start_ms"])
        end_tc = format_srt_timestamp(cue["end_ms"])
        blocks.append(f"{idx}\n{start_tc} --> {end_tc}\n{body}")
    return ("\n\n".join(blocks) + "\n") if blocks else ""


def serialize_vtt(cues: list[dict[str, Any]], *, include_speakers: bool = False) -> str:
    """Serialize projected cues into a valid UTF-8 WebVTT (.vtt) string."""
    blocks: list[str] = []
    for cue in cues:
        text = cue.get("display_text") if not include_speakers else format_cue_text(
            cue["text"], cue.get("speaker", ""), include_speakers=True
        )
        if not text:
            text = format_cue_text(cue["text"], cue.get("speaker", ""), include_speakers=include_speakers)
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
    file_prefix: str | None = None,
    allow_empty: bool = False,
) -> dict[str, Any]:
    """Export sequence-aligned cues to a UTF-8 `.srt` or `.vtt` file inside `folder`."""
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
            text = cue.get("display_text") if not include_speakers else format_cue_text(
                cue["text"], cue.get("speaker", ""), include_speakers=True
            )
            if not text:
                text = format_cue_text(cue["text"], cue.get("speaker", ""), include_speakers=include_speakers)
            if text:
                active.append(text)
    return active


def _load_caption_font(size_px: int):
    from PIL import ImageFont

    size = max(12, int(size_px))
    for candidate in _FONT_CANDIDATES:
        if os.path.isfile(candidate):
            try:
                return ImageFont.truetype(candidate, size=size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _wrap_text(draw: Any, text: str, font: Any, max_width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        words = paragraph.split()
        if not words:
            continue
        current = words[0]
        for word in words[1:]:
            trial = f"{current} {word}"
            bbox = draw.textbbox((0, 0), trial, font=font)
            if (bbox[2] - bbox[0]) <= max_width:
                current = trial
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


class CaptionBurnInRenderer:
    """Renders wrapped open captions onto float32 RGB `[H, W, 3]` frames using Pillow.

    Caches rendered RGBA overlays by `(active_texts, width, height)` so consecutive
    frames displaying the same caption incur only a lightweight array blend.
    """

    def __init__(self, cues: list[dict[str, Any]], *, include_speakers: bool = False):
        self.cues = list(cues)
        self.include_speakers = bool(include_speakers)
        self._cache: dict[tuple[tuple[str, ...], int, int], tuple[Any, Any]] = {}
        self._fonts: dict[int, Any] = {}

    @property
    def has_cues(self) -> bool:
        return bool(self.cues)

    def active_texts(self, time_sec: float) -> tuple[str, ...]:
        if not self.cues:
            return ()
        return tuple(active_captions_at(self.cues, time_sec, include_speakers=self.include_speakers))

    def has_caption_at(self, time_sec: float) -> bool:
        return bool(self.active_texts(time_sec))

    def _font_for(self, height: int):
        size = max(14, int(round(height * 0.045)))
        font = self._fonts.get(size)
        if font is None:
            font = _load_caption_font(size)
            self._fonts[size] = font
        return font, size

    def _render_overlay(self, texts: tuple[str, ...], width: int, height: int):
        key = (texts, width, height)
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        import numpy as np
        from PIL import Image, ImageDraw

        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        font, font_size = self._font_for(height)
        max_text_w = max(40, int(width * 0.86))
        wrapped: list[str] = []
        for t in texts:
            wrapped.extend(_wrap_text(draw, t, font, max_text_w))
        if not wrapped:
            empty = (None, None)
            self._cache[key] = empty
            return empty

        line_metrics = []
        stroke_w = max(1, font_size // 12)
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
        rgb_ov = rgba[:, :, :3]
        alpha_ov = rgba[:, :, 3:4]
        if len(self._cache) >= 64:
            self._cache.clear()
        self._cache[key] = (rgb_ov, alpha_ov)
        return rgb_ov, alpha_ov

    def apply(self, rgb: Any, time_sec: float) -> Any:
        """Composite active captions onto a uint8 `[0, 255]` or float32 `[0, 1]` RGB `[H, W, 3]` array."""
        texts = self.active_texts(time_sec)
        if not texts:
            return rgb
        import numpy as np

        height, width = int(rgb.shape[0]), int(rgb.shape[1])
        rgb_ov, alpha_ov = self._render_overlay(texts, width, height)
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
) -> CaptionBurnInRenderer | None:
    """Create a CaptionBurnInRenderer for `spec` if burn-in is enabled and cues exist."""
    if timeline is None or not isinstance(spec, dict) or not spec.get("burn_in_captions"):
        return None
    include_speakers = bool(spec.get("subtitle_include_speakers", False))
    cues = collect_cues(
        timeline,
        source=spec.get("subtitle_source", DEFAULT_SOURCE),
        include_speakers=include_speakers,
        in_frame=spec.get("in_frame"),
        out_frame=spec.get("out_frame"),
        placements=placements,
    )
    if not cues:
        return None
    return CaptionBurnInRenderer(cues, include_speakers=include_speakers)
