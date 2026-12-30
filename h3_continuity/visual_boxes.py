"""Pure-Python + Pillow visual bounding-box validation, annotation, anti-leak, and spatial mask compiler.

Contains zero imports of ComfyUI, torch, folder_paths, or av so it can be reused identically across
patch validation, Vision AI keyframe/video annotation, and host-side spatial mask compilation."""

from __future__ import annotations

import copy
import hashlib
import io
import math
import re
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image

MAX_VISUAL_BOXES = 8
MAX_VISUAL_BOX_KEYFRAMES = 512
MAX_BOX_NOTE_CHARS = 200
MIN_BOX_SIZE = 0.01
VISUAL_BOX_INTENTS = ("change", "keep")
MAX_COMPILED_MASK_KEYFRAMES = 24
MAX_MASK_DIMENSION = 8192
MAX_MASK_PIXELS = 33_554_432
MAX_MASK_FRAME_SPAN = 144_000

_BBOX_UPPER_TOLERANCE = 1e-4
_INTERMEDIATE_STEP_FRAMES = 4
_CHANGE_RGB = (255, 59, 48)   # #FF3B30
_KEEP_RGB = (34, 197, 94)     # #22C55E
_FILL_ALPHA = 32              # ~12.5% translucent fill

_NUM_RE = r"(?:\d+(?:\.\d+)?|\.\d+)"
_COORD_CORE = (
    rf"[\[(]\s*x\s*=\s*{_NUM_RE}\s*,\s*y\s*=\s*{_NUM_RE}"
    rf"(?:\s*,\s*w\s*=\s*{_NUM_RE}\s*,\s*h\s*=\s*{_NUM_RE})?\s*[\])]"
)
_BBOX_ASSIGN_CORE = r"\bbbox\s*[:=]\s*[\[(][^\]\)]+[\])]"
_BOUNDING_BOX_CORE = r"\bbounding\s+box(?:es)?(?:\s*#?\s*[1-8])?\b"
_ANNOTATION_BOX_CORE = r"\b(?:annotation|feedback)\s+box(?:es)?(?:\s*#?\s*[1-8])?\b"
_NUMBERED_BOX_CORE = r"\bbox(?:es)?\s*(?:#\s*[1-8]|[1-8])(?:\s*(?:,|and|&)\s*#?\s*[1-8])*\b"
_MARKED_NUM_CORE = r"\b(?:marked|labeled|labelled|numbered|tagged)\s+(?:as\s+)?#\s*[1-8]\b"

_LEAK_DETECT_RE = re.compile(
    "|".join((
        _COORD_CORE,
        _BBOX_ASSIGN_CORE,
        _BOUNDING_BOX_CORE,
        _ANNOTATION_BOX_CORE,
        _NUMBERED_BOX_CORE,
        _MARKED_NUM_CORE,
    )),
    re.IGNORECASE,
)

_LEAK_STRIP_RES = (
    # Parenthetical box references like "(Box #1)" or "(red box 2)"
    re.compile(
        r"\(\s*(?:(?:red|green|change|keep|bounding|annotation|feedback)\s+)?box(?:es)?\s*"
        r"(?:#\s*[1-8]|[1-8])(?:\s*(?:,|and|&)\s*#?\s*[1-8])*\s*\)",
        re.IGNORECASE,
    ),
    # Coordinate tuples like "at [x=0.13, y=0.21, w=0.14, h=0.57]"
    re.compile(r"(?:\bat\s+)?" + _COORD_CORE, re.IGNORECASE),
    # Explicit bbox=[...] assignments
    re.compile(_BBOX_ASSIGN_CORE, re.IGNORECASE),
    # Prepositional + bounding box(es) like "outside the bounding box"
    re.compile(
        r"(?:\b(?:inside|within|in|outside|from|around|of)\s+)?"
        r"(?:\bthe\s+)?(?:\b(?:red|green|change|keep)\s+)?" + _BOUNDING_BOX_CORE,
        re.IGNORECASE,
    ),
    # Prepositional + annotation/feedback box(es)
    re.compile(
        r"(?:\b(?:inside|within|in|outside|from|around|of)\s+)?"
        r"(?:\bthe\s+)?" + _ANNOTATION_BOX_CORE,
        re.IGNORECASE,
    ),
    # Prepositional + numbered box(es) like "inside Box #1", "keep box 2", "red box #1"
    re.compile(
        r"(?:\b(?:inside|within|in|outside|from|around|of)\s+)?"
        r"(?:\bthe\s+)?(?:\b(?:red|green|change|keep)\s+)?" + _NUMBERED_BOX_CORE,
        re.IGNORECASE,
    ),
    # Marked/labeled #N tags
    re.compile(_MARKED_NUM_CORE, re.IGNORECASE),
)

_EMPTY_PARENS_RE = re.compile(r"\(\s*\)|\[\s*\]")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"[ \t]+([,.;:!?])")


def _is_int(value) -> bool:
    return type(value) is int


def _is_number(value) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _validate_bbox(raw_bbox, label: str) -> list[float]:
    if not isinstance(raw_bbox, (list, tuple)) or len(raw_bbox) != 4:
        raise ValueError(f"{label} must be a 4-element [x, y, w, h] list")
    if any(not _is_number(v) for v in raw_bbox):
        raise ValueError(f"{label} coordinates must be finite numbers")
    x, y, w, h = (float(v) for v in raw_bbox)
    if x < 0.0 or y < 0.0 or x > 1.0 or y > 1.0:
        raise ValueError(f"{label} origin (x={x}, y={y}) must be within [0, 1]")
    if w < MIN_BOX_SIZE or h < MIN_BOX_SIZE:
        raise ValueError(f"{label} size (w={w}, h={h}) must be at least {MIN_BOX_SIZE}")
    if x + w > 1.0 + _BBOX_UPPER_TOLERANCE or y + h > 1.0 + _BBOX_UPPER_TOLERANCE:
        raise ValueError(f"{label} extent exceeds normalized [0, 1] bounds")
    if x + w > 1.0:
        w = max(MIN_BOX_SIZE, 1.0 - x)
        if x + w > 1.0:
            x = max(0.0, min(x, 1.0 - w))
    if y + h > 1.0:
        h = max(MIN_BOX_SIZE, 1.0 - y)
        if y + h > 1.0:
            y = max(0.0, min(y, 1.0 - h))
    return [x, y, w, h]


def validate_visual_boxes(
    raw_boxes,
    *,
    min_frame: int = 0,
    max_frame: int | None = None,
    label: str = "visual_boxes",
) -> list[dict]:
    """Validate and normalize a list of Stage visual feedback boxes.

    Enforces max 8 boxes, unique integer ids `1..8`, `intent` in `("change", "keep")`,
    trimmed `note <= 200` chars, strictly ascending integer keyframes within `[min_frame, max_frame)`,
    normalized `[x, y, w, h]` bounds (`w, h >= 0.01`, `x + w <= 1.0001`), and at least one
    `visible: True` keyframe per box.
    """
    if raw_boxes is None:
        return []
    if not isinstance(raw_boxes, list):
        raise ValueError(f"{label} must be a list")
    if not _is_int(min_frame) or min_frame < 0:
        raise ValueError(f"{label} min_frame must be a nonnegative integer")
    if max_frame is not None and (not _is_int(max_frame) or max_frame <= min_frame):
        raise ValueError(f"{label} max_frame must be an integer greater than min_frame")
    if len(raw_boxes) > MAX_VISUAL_BOXES:
        raise ValueError(f"{label} supports at most {MAX_VISUAL_BOXES} boxes (got {len(raw_boxes)})")

    normalized: list[dict] = []
    seen_ids: set[int] = set()
    for idx, item in enumerate(raw_boxes):
        item_label = f"{label}[{idx}]"
        if not isinstance(item, dict):
            raise ValueError(f"{item_label} must be an object")

        box_id = item.get("id")
        if not _is_int(box_id) or not 1 <= box_id <= MAX_VISUAL_BOXES:
            raise ValueError(f"{item_label}.id must be an integer from 1 to {MAX_VISUAL_BOXES}")
        if box_id in seen_ids:
            raise ValueError(f"{label} contains duplicate box id {box_id}")
        seen_ids.add(box_id)

        raw_intent = item.get("intent")
        intent = "change" if raw_intent is None else raw_intent
        if intent not in VISUAL_BOX_INTENTS:
            raise ValueError(f"{item_label}.intent must be one of {VISUAL_BOX_INTENTS!r}")

        raw_note = item.get("note")
        if raw_note is None:
            note = ""
        elif isinstance(raw_note, str):
            note = raw_note.strip()
            if len(note) > MAX_BOX_NOTE_CHARS:
                raise ValueError(
                    f"{item_label}.note exceeds {MAX_BOX_NOTE_CHARS} characters (got {len(note)})"
                )
        else:
            raise ValueError(f"{item_label}.note must be text")

        raw_kfs = item.get("keyframes")
        if not isinstance(raw_kfs, list) or not raw_kfs:
            raise ValueError(f"{item_label}.keyframes must be a nonempty list")
        if len(raw_kfs) > MAX_VISUAL_BOX_KEYFRAMES:
            raise ValueError(
                f"{item_label}.keyframes supports at most {MAX_VISUAL_BOX_KEYFRAMES} keyframes "
                f"(got {len(raw_kfs)})"
            )

        norm_kfs: list[dict] = []
        prev_frame: int | None = None
        has_visible = False
        for kidx, kf in enumerate(raw_kfs):
            kf_label = f"{item_label}.keyframes[{kidx}]"
            if not isinstance(kf, dict):
                raise ValueError(f"{kf_label} must be an object")

            kf_frame = kf.get("frame")
            if not _is_int(kf_frame):
                raise ValueError(f"{kf_label}.frame must be an integer")
            if kf_frame < min_frame:
                raise ValueError(f"{kf_label}.frame ({kf_frame}) must be >= {min_frame}")
            if max_frame is not None and kf_frame >= max_frame:
                raise ValueError(f"{kf_label}.frame ({kf_frame}) must be < {max_frame}")
            if prev_frame is not None and kf_frame <= prev_frame:
                raise ValueError(
                    f"{item_label}.keyframes frames must be strictly ascending "
                    f"(got {kf_frame} after {prev_frame})"
                )
            prev_frame = kf_frame

            raw_vis = kf.get("visible", True)
            if raw_vis is None:
                visible = True
            elif type(raw_vis) is not bool:
                raise ValueError(f"{kf_label}.visible must be true or false")
            else:
                visible = raw_vis

            raw_bbox = kf.get("bbox")
            if visible:
                norm_bbox: list[float] | None = _validate_bbox(raw_bbox, f"{kf_label}.bbox")
                has_visible = True
            else:
                norm_bbox = _validate_bbox(raw_bbox, f"{kf_label}.bbox") if raw_bbox is not None else None

            norm_kfs.append({
                "frame": kf_frame,
                "bbox": norm_bbox,
                "visible": visible,
            })

        if not has_visible:
            raise ValueError(f"{item_label} must have at least one visible keyframe")

        normalized.append({
            "id": box_id,
            "intent": intent,
            "note": note,
            "keyframes": norm_kfs,
        })
    return normalized


def _copy_bbox(kf: dict) -> list[float] | None:
    bbox = kf.get("bbox")
    if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
        return [float(v) for v in bbox]
    return None


def evaluate_box_at_frame(box: dict, frame: float) -> dict:
    """Evaluate a visual box at clip-local `frame`.

    Returns `{"visible": bool, "bbox": list[float] | None, "is_keyframe": bool}`.
    Clamps outside `[first.frame, last.frame]`, linearly interpolates between adjacent
    visible keyframes, holds `k0.bbox` across `[k0, k1)` when `k1.visible` is False,
    and hides across `[k0, k1)` when `k0.visible` is False.
    """
    raw_kfs = box.get("keyframes") if isinstance(box, dict) else None
    if not isinstance(raw_kfs, list) or not raw_kfs:
        return {"visible": False, "bbox": None, "is_keyframe": False}

    ordered = sorted(raw_kfs, key=lambda kf: kf["frame"])
    f = float(frame)

    first = ordered[0]
    first_f = float(first["frame"])
    if f <= first_f:
        vis = bool(first.get("visible", True))
        return {
            "visible": vis,
            "bbox": _copy_bbox(first) if vis else None,
            "is_keyframe": f == first_f,
        }

    last = ordered[-1]
    last_f = float(last["frame"])
    if f >= last_f:
        vis = bool(last.get("visible", True))
        return {
            "visible": vis,
            "bbox": _copy_bbox(last) if vis else None,
            "is_keyframe": f == last_f,
        }

    for i in range(len(ordered) - 1):
        k0 = ordered[i]
        k1 = ordered[i + 1]
        f0 = float(k0["frame"])
        f1 = float(k1["frame"])
        if f0 <= f < f1:
            is_kf = f == f0
            vis0 = bool(k0.get("visible", True))
            if not vis0:
                return {"visible": False, "bbox": None, "is_keyframe": is_kf}
            b0 = _copy_bbox(k0)
            vis1 = bool(k1.get("visible", True))
            if not vis1 or b0 is None:
                return {"visible": True, "bbox": b0, "is_keyframe": is_kf}
            b1 = _copy_bbox(k1)
            if b1 is None:
                return {"visible": True, "bbox": b0, "is_keyframe": is_kf}
            span = f1 - f0
            t = 0.0 if span <= 0.0 else (f - f0) / span
            interp = [b0[j] + t * (b1[j] - b0[j]) for j in range(4)]
            return {"visible": True, "bbox": interp, "is_keyframe": is_kf}

    return {"visible": False, "bbox": None, "is_keyframe": False}


def rebase_visual_boxes_for_range(
    visual_boxes: list[dict] | None,
    in_frame: int,
    out_frame: int,
    *,
    shift: int = 0,
    map_frame: Callable[[int], int] | None = None,
    reverse: bool = False,
) -> list[dict] | None:
    """Rebase `visual_boxes` onto `[in_frame, out_frame)` and shift frames by `-shift` (or `map_frame`).

    Clamps single-keyframe boxes into `[in_frame, out_frame)`, evaluates boundary keyframes
    when keyframes existed outside the kept window, inverts right-continuous visibility
    transitions when `reverse` is True (or `map_frame` reverses frame order), drops boxes
    that have zero visible keyframes surviving in the new range, and returns `None` when no
    boxes survive.
    """
    if not isinstance(visual_boxes, list) or not visual_boxes:
        return None
    if not _is_int(in_frame) or not _is_int(out_frame) or out_frame <= in_frame:
        return None

    last_keep = out_frame - 1
    is_reversed = bool(reverse) or (
        map_frame is not None and last_keep > in_frame and map_frame(in_frame) > map_frame(last_keep)
    )
    rebased_boxes: list[dict] = []

    for box in visual_boxes:
        if not isinstance(box, dict):
            continue
        raw_kfs = box.get("keyframes")
        if not isinstance(raw_kfs, list) or not raw_kfs:
            continue
        orig_kfs = sorted(
            (kf for kf in raw_kfs if isinstance(kf, dict) and _is_int(kf.get("frame"))),
            key=lambda kf: kf["frame"],
        )
        if not orig_kfs:
            continue

        eval_box = {**box, "keyframes": orig_kfs}
        has_before = any(kf["frame"] < in_frame for kf in orig_kfs)
        has_after = any(kf["frame"] >= out_frame for kf in orig_kfs)

        kept_by_frame: dict[int, dict] = {}
        for kf in orig_kfs:
            frame = kf["frame"]
            if in_frame <= frame < out_frame and frame not in kept_by_frame:
                kept_by_frame[frame] = copy.deepcopy(kf)

        if has_before and in_frame not in kept_by_frame:
            ev_start = evaluate_box_at_frame(eval_box, in_frame)
            kept_by_frame[in_frame] = {
                "frame": in_frame,
                "bbox": ev_start["bbox"],
                "visible": ev_start["visible"],
            }

        if has_after and last_keep not in kept_by_frame:
            ev_end = evaluate_box_at_frame(eval_box, last_keep)
            if is_reversed:
                kept_by_frame[last_keep] = {
                    "frame": last_keep,
                    "bbox": ev_end["bbox"],
                    "visible": ev_end["visible"],
                }
            else:
                # Avoid appending a redundant trailing hidden keyframe if already hidden.
                last_kept_vis = None
                if kept_by_frame:
                    last_kept_key = max(kept_by_frame)
                    last_kept_vis = bool(kept_by_frame[last_kept_key].get("visible", True))
                if ev_end["visible"] or last_kept_vis is None or last_kept_vis:
                    kept_by_frame[last_keep] = {
                        "frame": last_keep,
                        "bbox": ev_end["bbox"],
                        "visible": ev_end["visible"],
                    }

        if is_reversed:
            src_kfs = sorted(kept_by_frame.values(), key=lambda item: item["frame"])
            rev_by_frame: dict[int, dict] = {}
            for kf in src_kfs:
                if bool(kf.get("visible", True)):
                    rev_by_frame[kf["frame"]] = {
                        "frame": kf["frame"],
                        "bbox": copy.deepcopy(kf.get("bbox")),
                        "visible": True,
                    }
            idx = 0
            count = len(src_kfs)
            while idx < count:
                if bool(src_kfs[idx].get("visible", True)):
                    idx += 1
                    continue
                run_start = in_frame if idx == 0 else src_kfs[idx]["frame"]
                end_idx = idx
                while end_idx + 1 < count and not bool(src_kfs[end_idx + 1].get("visible", True)):
                    end_idx += 1
                run_end = out_frame if end_idx == count - 1 else src_kfs[end_idx + 1]["frame"]
                rev_by_frame[run_end - 1] = {
                    "frame": run_end - 1,
                    "bbox": None,
                    "visible": False,
                }
                if run_start > in_frame:
                    ev_prev = evaluate_box_at_frame(eval_box, run_start - 1)
                    rev_by_frame[run_start - 1] = {
                        "frame": run_start - 1,
                        "bbox": ev_prev["bbox"],
                        "visible": ev_prev["visible"],
                    }
                idx = end_idx + 1
            ordered_for_map = sorted(rev_by_frame.values(), key=lambda item: item["frame"], reverse=True)
        else:
            ordered_for_map = sorted(kept_by_frame.values(), key=lambda item: item["frame"])

        by_mapped: dict[int, dict] = {}
        for kf in ordered_for_map:
            next_frame = map_frame(kf["frame"]) if map_frame is not None else kf["frame"] - shift
            vis = bool(kf.get("visible", True))
            prev = by_mapped.get(next_frame)
            if prev is None or (not prev["visible"] and vis):
                by_mapped[next_frame] = {
                    "frame": next_frame,
                    "bbox": copy.deepcopy(kf.get("bbox")),
                    "visible": vis,
                }
        shifted_kfs = sorted(by_mapped.values(), key=lambda item: item["frame"])
        if not any(kf["visible"] for kf in shifted_kfs):
            continue

        next_box = copy.deepcopy(box)
        next_box["keyframes"] = shifted_kfs
        rebased_boxes.append(next_box)

    return rebased_boxes if rebased_boxes else None


def _load_badge_font(font_size: int):
    from PIL import ImageFont

    for name in ("DejaVuSans-Bold.ttf", "DejaVuSans.ttf", "arialbd.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size=font_size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=font_size)
    except TypeError:
        return ImageFont.load_default()


def render_boxes_on_pil_image(
    img: Image.Image,
    visual_boxes: list[dict],
    frame: int,
) -> Image.Image:
    """Burn visible `#N` bounding boxes and edge-safe corner pill badges onto a copy of `img`.

    Never mutates the input image. Draws red (`#FF3B30`) for `"change"` and green (`#22C55E`)
    for `"keep"`; omits any box with `visible: False` at `frame`.
    """
    from PIL import Image as PilImage
    from PIL import ImageDraw

    src_mode = img.mode
    out_mode = "RGBA" if src_mode == "RGBA" else "RGB"
    base_rgba = img.convert("RGBA")
    if not visual_boxes:
        return base_rgba.convert(out_mode)

    width, height = base_rgba.size
    if width <= 0 or height <= 0:
        return base_rgba.convert(out_mode)

    short_side = min(width, height)
    stroke = max(2, int(round(short_side * 0.006)))
    font_size = max(12, int(round(short_side * 0.038)))
    font = _load_badge_font(font_size)
    pad_x = max(4, int(round(font_size * 0.35)))
    pad_y = max(2, int(round(font_size * 0.22)))

    overlay = PilImage.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    for box in visual_boxes:
        ev = evaluate_box_at_frame(box, frame)
        if not ev["visible"] or not ev["bbox"]:
            continue
        bx, by, bw, bh = ev["bbox"]
        x0 = max(0, min(width - 1, int(round(bx * width))))
        y0 = max(0, min(height - 1, int(round(by * height))))
        x1 = max(x0, min(width - 1, int(round((bx + bw) * width)) - 1))
        y1 = max(y0, min(height - 1, int(round((by + bh) * height)) - 1))
        if x1 == x0 and width > 1:
            if x1 < width - 1:
                x1 += 1
            else:
                x0 -= 1
        if y1 == y0 and height > 1:
            if y1 < height - 1:
                y1 += 1
            else:
                y0 -= 1

        r, g, b = _KEEP_RGB if box.get("intent") == "keep" else _CHANGE_RGB
        # Translucent fill + crisp solid outline drawn strictly inside [x0, y0, x1, y1]
        draw.rectangle([x0, y0, x1, y1], fill=(r, g, b, _FILL_ALPHA), outline=(r, g, b, 255), width=stroke)

        # Edge-safe corner pill badge "#N"
        label = f"#{box['id']}"
        tb = draw.textbbox((0, 0), label, font=font)
        tw = max(1, tb[2] - tb[0])
        th = max(1, tb[3] - tb[1])
        pill_w = min(width, tw + 2 * pad_x)
        pill_h = min(height, th + 2 * pad_y)

        py0 = (y0 - pill_h) if y0 >= pill_h else y0
        py0 = max(0, min(py0, max(0, height - pill_h)))
        px0 = max(0, min(x0, max(0, width - pill_w)))
        px1 = min(width - 1, px0 + pill_w - 1)
        py1 = min(height - 1, py0 + pill_h - 1)

        radius = max(2, min(pill_h // 4, 8))
        if hasattr(draw, "rounded_rectangle") and (px1 - px0) >= 2 * radius and (py1 - py0) >= 2 * radius:
            draw.rounded_rectangle([px0, py0, px1, py1], radius=radius, fill=(r, g, b, 255))
        else:
            draw.rectangle([px0, py0, px1, py1], fill=(r, g, b, 255))

        tx = px0 + (pill_w - tw) // 2 - tb[0]
        ty = py0 + (pill_h - th) // 2 - tb[1]
        draw.text((tx, ty), label, fill=(255, 255, 255, 255), font=font)

    composited = PilImage.alpha_composite(base_rgba, overlay)
    return composited.convert(out_mode)


def format_visual_boxes_prompt_block(visual_boxes: list[dict], *, fps: int = 24) -> str:
    """Format visual feedback boxes as a concise structured summary for Vision AI prompts."""
    if not visual_boxes:
        return ""
    rate = float(fps) if fps and fps > 0 else 24.0
    lines = [
        "Visual feedback boxes drawn on the attached media "
        "(reference ONLY — NEVER write box numbers, 'box', 'bounding box', or coordinates "
        "in the output video prompt; describe regions in natural cinematography terms):"
    ]
    for box in visual_boxes:
        intent = str(box.get("intent") or "change").upper()
        color_name = "green" if intent == "KEEP" else "red"
        note = str(box.get("note") or "").strip()
        note_part = f' "{note}"' if note else ""
        kf_parts: list[str] = []
        for kf in box.get("keyframes") or []:
            f = kf["frame"]
            sec = f / rate
            if kf.get("visible", True) and kf.get("bbox"):
                x, y, w, h = kf["bbox"]
                kf_parts.append(f"f{f} ({sec:.2f}s) [x={x:.3f}, y={y:.3f}, w={w:.3f}, h={h:.3f}]")
            else:
                kf_parts.append(f"f{f} ({sec:.2f}s) [hidden/occluded]")
        lines.append(f"- #{box['id']} [{intent}] ({color_name}){note_part}: {' -> '.join(kf_parts)}")
    return "\n".join(lines)


def has_leaked_box_reference(text: str) -> bool:
    """Return True if `text` leaks Stage box numbers, bounding-box jargon, or bbox coordinates."""
    if not isinstance(text, str) or not text:
        return False
    return bool(_LEAK_DETECT_RE.search(text))


def strip_leaked_box_references(text: str) -> str:
    """Remove leaked Stage box labels/coordinates from `text` without harming normal prose."""
    if not isinstance(text, str) or not text:
        return text
    if not has_leaked_box_reference(text):
        return text

    cleaned = text
    for pattern in _LEAK_STRIP_RES:
        cleaned = pattern.sub("", cleaned)
    cleaned = _EMPTY_PARENS_RE.sub("", cleaned)
    lines = []
    for line in cleaned.splitlines():
        line = _MULTI_SPACE_RE.sub(" ", line)
        line = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", line)
        lines.append(line.strip())
    return "\n".join(lines).strip()


def _validate_mask_dimensions(width: int, height: int) -> None:
    if not _is_int(width) or width <= 0 or not _is_int(height) or height <= 0:
        raise ValueError("width and height must be positive integers")
    if width > MAX_MASK_DIMENSION or height > MAX_MASK_DIMENSION:
        raise ValueError(
            f"mask dimensions ({width}x{height}) exceed maximum {MAX_MASK_DIMENSION}px per side"
        )
    if width * height > MAX_MASK_PIXELS:
        raise ValueError(
            f"mask pixel count ({width * height}) exceeds maximum {MAX_MASK_PIXELS} pixels"
        )


def _rasterize_boxes_png(bboxes: list[list[float]], width: int, height: int) -> bytes:
    from PIL import Image as PilImage
    from PIL import ImageDraw

    _validate_mask_dimensions(width, height)
    mask_img = PilImage.new("L", (width, height), 0)
    if bboxes:
        draw = ImageDraw.Draw(mask_img)
        for bx, by, bw, bh in bboxes:
            x0 = max(0, min(width - 1, int(round(bx * width))))
            y0 = max(0, min(height - 1, int(round(by * height))))
            x1 = max(x0, min(width - 1, int(round((bx + bw) * width)) - 1))
            y1 = max(y0, min(height - 1, int(round((by + bh) * height)) - 1))
            draw.rectangle([x0, y0, x1, y1], fill=255)
    buf = io.BytesIO()
    mask_img.save(buf, format="PNG")
    return buf.getvalue()


def _union_bbox(change_boxes: list[dict]) -> list[float]:
    min_x, min_y = 1.0, 1.0
    max_x, max_y = 0.0, 0.0
    for box in change_boxes:
        for kf in box["keyframes"]:
            if kf["visible"] and kf["bbox"]:
                x, y, w, h = kf["bbox"]
                min_x = min(min_x, x)
                min_y = min(min_y, y)
                max_x = max(max_x, min(1.0, x + w))
                max_y = max(max_y, min(1.0, y + h))
    w = max(MIN_BOX_SIZE, min(1.0 - min_x, max_x - min_x))
    h = max(MIN_BOX_SIZE, min(1.0 - min_y, max_y - min_y))
    if min_x + w > 1.0:
        min_x = max(0.0, min(min_x, 1.0 - w))
    if min_y + h > 1.0:
        min_y = max(0.0, min(min_y, 1.0 - h))
    return [min_x, min_y, w, h]


def _evenly_subsample(items: list[int], count: int) -> list[int]:
    if count <= 0:
        return []
    if len(items) <= count:
        return list(items)
    if count == 1:
        return [items[len(items) // 2]]
    last = len(items) - 1
    return [items[round(i * last / (count - 1))] for i in range(count)]


def _evenly_subsample_ranges(ranges: list[range], count: int) -> list[int]:
    if count <= 0 or not ranges:
        return []
    total = sum(len(r) for r in ranges)
    if total == 0:
        return []
    if total <= count:
        return [frame for r in ranges for frame in r]
    if count == 1:
        indices = [total // 2]
    else:
        last = total - 1
        indices = [round(i * last / (count - 1)) for i in range(count)]
    out: list[int] = []
    r_idx = 0
    offset = 0
    for target in indices:
        while target >= offset + len(ranges[r_idx]):
            offset += len(ranges[r_idx])
            r_idx += 1
        out.append(ranges[r_idx][target - offset])
    return out


def _box_moves_across(box: dict, frame_a: int, frame_b: int) -> bool:
    ev_a = evaluate_box_at_frame(box, frame_a)
    if not ev_a["visible"] or not ev_a["bbox"]:
        return False
    ev_mid = evaluate_box_at_frame(box, (frame_a + frame_b) / 2.0)
    if not ev_mid["visible"] or not ev_mid["bbox"]:
        return False
    return any(abs(a - b) > 1e-6 for a, b in zip(ev_a["bbox"], ev_mid["bbox"]))


def compile_visual_boxes_to_spatial_mask(
    visual_boxes: list[dict],
    *,
    width: int,
    height: int,
    in_frame: int,
    out_frame: int,
    feather_px: float = 16.0,
    invert: bool = False,
    save_png_fn: Callable[[bytes], dict],
) -> dict:
    """Compile `"change"` visual boxes into Studio's `spatial_mask` schema.

    Ignores `"keep"` boxes completely and raises `ValueError` if no `"change"` box exists.
    - Single `"change"` box with all keyframes visible: rasterizes `keyframes[0]` once and
      emits exact affine `keyframes` matching `stacks._affine_mask_coefficients`.
    - Multiple `"change"` boxes or any occluded (`visible: False`) keyframe: samples union
      masks across authored keyframes + moving intermediates (capped at 24 PNGs, SHA-256
      deduplicated) using per-keyframe `file` overrides.
    """
    from . import patches

    _validate_mask_dimensions(width, height)
    if not _is_int(in_frame) or not _is_int(out_frame) or in_frame < 0 or out_frame <= in_frame:
        raise ValueError(f"invalid frame range [{in_frame}, {out_frame})")
    if out_frame - in_frame > MAX_MASK_FRAME_SPAN:
        raise ValueError(
            f"frame span ({out_frame - in_frame}) exceeds maximum {MAX_MASK_FRAME_SPAN} frames"
        )
    if not _is_number(feather_px) or not 0.0 <= float(feather_px) <= float(patches.MAX_MASK_FEATHER_PX):
        raise ValueError(f"feather_px must be between 0 and {patches.MAX_MASK_FEATHER_PX}")
    if type(invert) is not bool:
        raise ValueError("invert must be true or false")
    if not callable(save_png_fn):
        raise ValueError("save_png_fn must be callable")

    feather_val = float(feather_px)
    norm_feather: int | float = int(feather_val) if feather_val.is_integer() else feather_val

    validated = validate_visual_boxes(visual_boxes, min_frame=in_frame, max_frame=out_frame)
    change_boxes = [box for box in validated if box["intent"] == "change"]
    if not change_boxes:
        raise ValueError("At least one 'change' box is required to compile a spatial mask")

    union_bbox = _union_bbox(change_boxes)

    # Branch A: single "change" box with all keyframes visible -> single PNG + exact affine keyframes.
    if len(change_boxes) == 1 and all(kf["visible"] for kf in change_boxes[0]["keyframes"]):
        kfs = change_boxes[0]["keyframes"]
        x0, y0, w0, h0 = kfs[0]["bbox"]
        png_bytes = _rasterize_boxes_png([kfs[0]["bbox"]], width, height)
        base_file = copy.deepcopy(save_png_fn(png_bytes))

        result: dict = {
            "file": base_file,
            "feather_px": norm_feather,
            "invert": invert,
            "bbox": union_bbox,
        }
        if len(kfs) > 1:
            cx_0 = (x0 + w0 / 2.0) * width
            cy_0 = (y0 + h0 / 2.0) * height
            half_w = width / 2.0
            half_h = height / 2.0
            affine_kfs: list[dict] = []
            for kf in kfs:
                xi, yi, wi, hi = kf["bbox"]
                cx_i = (xi + wi / 2.0) * width
                cy_i = (yi + hi / 2.0) * height
                sx = wi / w0
                sy = hi / h0
                tx = (cx_i - half_w) - sx * (cx_0 - half_w)
                ty = (cy_i - half_h) - sy * (cy_0 - half_h)
                affine_kfs.append({
                    "frame": kf["frame"],
                    "tx": tx,
                    "ty": ty,
                    "sx": sx,
                    "sy": sy,
                    "rot_deg": 0.0,
                })
            result["keyframes"] = affine_kfs
        return result

    # Branch B: multiple "change" boxes or occlusion -> per-keyframe union PNG overrides (capped <= 24).
    authored_frames = sorted({
        kf["frame"]
        for box in change_boxes
        for kf in box["keyframes"]
        if in_frame <= kf["frame"] < out_frame
    })
    if len(authored_frames) <= MAX_COMPILED_MASK_KEYFRAMES:
        budget = MAX_COMPILED_MASK_KEYFRAMES - len(authored_frames)
        moving_ranges: list[range] = []
        if budget > 0:
            for fa, fb in zip(authored_frames, authored_frames[1:]):
                if fb - fa > _INTERMEDIATE_STEP_FRAMES and any(
                    _box_moves_across(box, fa, fb) for box in change_boxes
                ):
                    interval = range(fa + _INTERMEDIATE_STEP_FRAMES, fb, _INTERMEDIATE_STEP_FRAMES)
                    if interval:
                        moving_ranges.append(interval)
        selected_intermediates = _evenly_subsample_ranges(moving_ranges, budget)
        sampled_frames = sorted(set(authored_frames) | set(selected_intermediates))
    else:
        sampled_frames = _evenly_subsample(authored_frames, MAX_COMPILED_MASK_KEYFRAMES)

    png_cache: dict[str, dict] = {}
    override_kfs: list[dict] = []
    for frame in sampled_frames:
        visible_bboxes: list[list[float]] = []
        for box in change_boxes:
            ev = evaluate_box_at_frame(box, frame)
            if ev["visible"] and ev["bbox"] is not None:
                visible_bboxes.append(ev["bbox"])
        png_bytes = _rasterize_boxes_png(visible_bboxes, width, height)
        digest = hashlib.sha256(png_bytes).hexdigest()
        file_desc = png_cache.get(digest)
        if file_desc is None:
            file_desc = copy.deepcopy(save_png_fn(png_bytes))
            png_cache[digest] = file_desc
        override_kfs.append({
            "frame": frame,
            "tx": 0.0,
            "ty": 0.0,
            "sx": 1.0,
            "sy": 1.0,
            "rot_deg": 0.0,
            "file": copy.deepcopy(file_desc),
        })

    result = {
        "file": copy.deepcopy(override_kfs[0]["file"]),
        "feather_px": norm_feather,
        "invert": invert,
        "bbox": union_bbox,
    }
    if len(override_kfs) > 1:
        result["keyframes"] = override_kfs
    return result
