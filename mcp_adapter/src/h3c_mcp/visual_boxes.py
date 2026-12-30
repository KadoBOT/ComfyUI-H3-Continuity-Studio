"""Pure-stdlib validation for Stage visual feedback bounding boxes in the MCP adapter.

Mirrors `h3_continuity.visual_boxes.validate_visual_boxes` with zero ComfyUI, torch,
folder_paths, av, or Pillow imports so `h3c-mcp` stays strictly isolated.
"""

from __future__ import annotations

import copy
import math
from typing import Any

from .transport import StudioError

MAX_VISUAL_BOXES = 8
MAX_VISUAL_BOX_KEYFRAMES = 512
MAX_BOX_NOTE_CHARS = 200
MIN_BOX_SIZE = 0.01
VISUAL_BOX_INTENTS = ('change', 'keep')
CHUNK_MEDIA_MODES = ('auto', 'video_audio', 'video', 'keyframes')

_BBOX_UPPER_TOLERANCE = 1e-4


def _is_int(value: Any) -> bool:
    return type(value) is int


def _is_number(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(float(value))


def _validate_bbox(raw_bbox: Any, label: str) -> list[float]:
    if not isinstance(raw_bbox, (list, tuple)) or len(raw_bbox) != 4:
        raise StudioError(f'{label} must be a 4-element [x, y, w, h] list.', code='invalid_arguments')
    if any(not _is_number(v) for v in raw_bbox):
        raise StudioError(f'{label} coordinates must be finite numbers.', code='invalid_arguments')
    x, y, w, h = (float(v) for v in raw_bbox)
    if x < 0.0 or y < 0.0 or x > 1.0 or y > 1.0:
        raise StudioError(f'{label} origin (x={x}, y={y}) must be within [0, 1].', code='invalid_arguments')
    if w < MIN_BOX_SIZE or h < MIN_BOX_SIZE:
        raise StudioError(f'{label} size (w={w}, h={h}) must be at least {MIN_BOX_SIZE}.', code='invalid_arguments')
    if x + w > 1.0 + _BBOX_UPPER_TOLERANCE or y + h > 1.0 + _BBOX_UPPER_TOLERANCE:
        raise StudioError(f'{label} extent exceeds normalized [0, 1] bounds.', code='invalid_arguments')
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
    raw_boxes: Any,
    *,
    min_frame: int = 0,
    max_frame: int | None = None,
    label: str = 'visual_boxes',
) -> list[dict[str, Any]]:
    """Validate and normalize Stage visual feedback boxes client-side."""
    if raw_boxes is None:
        return []
    if not isinstance(raw_boxes, list):
        raise StudioError(f'{label} must be a list.', code='invalid_arguments')
    if not _is_int(min_frame) or min_frame < 0:
        raise StudioError(f'{label} min_frame must be a nonnegative integer.', code='invalid_arguments')
    if max_frame is not None and (not _is_int(max_frame) or max_frame <= min_frame):
        raise StudioError(f'{label} max_frame must be an integer greater than min_frame.', code='invalid_arguments')
    if len(raw_boxes) > MAX_VISUAL_BOXES:
        raise StudioError(
            f'{label} supports at most {MAX_VISUAL_BOXES} boxes (got {len(raw_boxes)}).',
            code='invalid_arguments',
        )

    normalized: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for idx, item in enumerate(raw_boxes):
        item_label = f'{label}[{idx}]'
        if not isinstance(item, dict):
            raise StudioError(f'{item_label} must be an object.', code='invalid_arguments')

        box_id = item.get('id')
        if not _is_int(box_id) or not 1 <= box_id <= MAX_VISUAL_BOXES:
            raise StudioError(
                f'{item_label}.id must be an integer from 1 to {MAX_VISUAL_BOXES}.',
                code='invalid_arguments',
            )
        if box_id in seen_ids:
            raise StudioError(f'{label} contains duplicate box id {box_id}.', code='invalid_arguments')
        seen_ids.add(box_id)

        raw_intent = item.get('intent')
        intent = 'change' if raw_intent is None else raw_intent
        if intent not in VISUAL_BOX_INTENTS:
            raise StudioError(
                f'{item_label}.intent must be one of {VISUAL_BOX_INTENTS!r}.',
                code='invalid_arguments',
            )

        raw_note = item.get('note')
        if raw_note is None:
            note = ''
        elif isinstance(raw_note, str):
            note = raw_note.strip()
            if len(note) > MAX_BOX_NOTE_CHARS:
                raise StudioError(
                    f'{item_label}.note exceeds {MAX_BOX_NOTE_CHARS} characters (got {len(note)}).',
                    code='invalid_arguments',
                )
        else:
            raise StudioError(f'{item_label}.note must be text.', code='invalid_arguments')

        raw_kfs = item.get('keyframes')
        if not isinstance(raw_kfs, list) or not raw_kfs:
            raise StudioError(f'{item_label}.keyframes must be a nonempty list.', code='invalid_arguments')
        if len(raw_kfs) > MAX_VISUAL_BOX_KEYFRAMES:
            raise StudioError(
                f'{item_label}.keyframes supports at most {MAX_VISUAL_BOX_KEYFRAMES} keyframes '
                f'(got {len(raw_kfs)}).',
                code='invalid_arguments',
            )

        norm_kfs: list[dict[str, Any]] = []
        prev_frame: int | None = None
        has_visible = False
        for kidx, kf in enumerate(raw_kfs):
            kf_label = f'{item_label}.keyframes[{kidx}]'
            if not isinstance(kf, dict):
                raise StudioError(f'{kf_label} must be an object.', code='invalid_arguments')

            kf_frame = kf.get('frame')
            if not _is_int(kf_frame):
                raise StudioError(f'{kf_label}.frame must be an integer.', code='invalid_arguments')
            if kf_frame < min_frame:
                raise StudioError(
                    f'{kf_label}.frame ({kf_frame}) must be >= {min_frame}.',
                    code='invalid_arguments',
                )
            if max_frame is not None and kf_frame >= max_frame:
                raise StudioError(
                    f'{kf_label}.frame ({kf_frame}) must be < {max_frame}.',
                    code='invalid_arguments',
                )
            if prev_frame is not None and kf_frame <= prev_frame:
                raise StudioError(
                    f'{item_label}.keyframes frames must be strictly ascending '
                    f'(got {kf_frame} after {prev_frame}).',
                    code='invalid_arguments',
                )
            prev_frame = kf_frame

            raw_vis = kf.get('visible', True)
            if raw_vis is None:
                visible = True
            elif type(raw_vis) is not bool:
                raise StudioError(f'{kf_label}.visible must be true or false.', code='invalid_arguments')
            else:
                visible = raw_vis

            raw_bbox = kf.get('bbox')
            if visible:
                norm_bbox: list[float] | None = _validate_bbox(raw_bbox, f'{kf_label}.bbox')
                has_visible = True
            else:
                norm_bbox = _validate_bbox(raw_bbox, f'{kf_label}.bbox') if raw_bbox is not None else None

            norm_kfs.append({
                'frame': kf_frame,
                'bbox': norm_bbox,
                'visible': visible,
            })

        if not has_visible:
            raise StudioError(f'{item_label} must have at least one visible keyframe.', code='invalid_arguments')

        normalized.append({
            'id': box_id,
            'intent': intent,
            'note': note,
            'keyframes': norm_kfs,
        })
    return normalized


def has_change_box(boxes: list[dict[str, Any]] | None) -> bool:
    if not isinstance(boxes, list):
        return False
    return any(isinstance(item, dict) and item.get('intent') == 'change' for item in boxes)


def _copy_bbox(kf: dict[str, Any]) -> list[float] | None:
    bbox = kf.get('bbox')
    if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
        return [float(v) for v in bbox]
    return None


def evaluate_box_at_frame(box: dict[str, Any], frame: float) -> dict[str, Any]:
    """Evaluate a visual box at clip-local `frame` (mirrors h3_continuity/visual_boxes.py)."""
    raw_kfs = box.get('keyframes') if isinstance(box, dict) else None
    if not isinstance(raw_kfs, list) or not raw_kfs:
        return {'visible': False, 'bbox': None, 'is_keyframe': False}

    ordered = sorted(raw_kfs, key=lambda kf: kf['frame'])
    f = float(frame)

    first = ordered[0]
    first_f = float(first['frame'])
    if f <= first_f:
        vis = bool(first.get('visible', True))
        return {
            'visible': vis,
            'bbox': _copy_bbox(first) if vis else None,
            'is_keyframe': f == first_f,
        }

    last = ordered[-1]
    last_f = float(last['frame'])
    if f >= last_f:
        vis = bool(last.get('visible', True))
        return {
            'visible': vis,
            'bbox': _copy_bbox(last) if vis else None,
            'is_keyframe': f == last_f,
        }

    for i in range(len(ordered) - 1):
        k0 = ordered[i]
        k1 = ordered[i + 1]
        f0 = float(k0['frame'])
        f1 = float(k1['frame'])
        if f0 <= f < f1:
            is_kf = f == f0
            vis0 = bool(k0.get('visible', True))
            if not vis0:
                return {'visible': False, 'bbox': None, 'is_keyframe': is_kf}
            b0 = _copy_bbox(k0)
            vis1 = bool(k1.get('visible', True))
            if not vis1 or b0 is None:
                return {'visible': True, 'bbox': b0, 'is_keyframe': is_kf}
            b1 = _copy_bbox(k1)
            if b1 is None:
                return {'visible': True, 'bbox': b0, 'is_keyframe': is_kf}
            span = f1 - f0
            t = 0.0 if span <= 0.0 else (f - f0) / span
            interp = [b0[j] + t * (b1[j] - b0[j]) for j in range(4)]
            return {'visible': True, 'bbox': interp, 'is_keyframe': is_kf}

    return {'visible': False, 'bbox': None, 'is_keyframe': False}


def rebase_visual_boxes_for_range(
    visual_boxes: list[dict[str, Any]] | None,
    in_frame: int,
    out_frame: int,
    *,
    shift: int = 0,
) -> list[dict[str, Any]] | None:
    """Rebase `visual_boxes` onto `[in_frame, out_frame)` and shift frames by `-shift`."""
    if not isinstance(visual_boxes, list) or not visual_boxes:
        return None
    if not _is_int(in_frame) or not _is_int(out_frame) or out_frame <= in_frame:
        return None

    last_keep = out_frame - 1
    rebased_boxes: list[dict[str, Any]] = []

    for box in visual_boxes:
        if not isinstance(box, dict):
            continue
        raw_kfs = box.get('keyframes')
        if not isinstance(raw_kfs, list) or not raw_kfs:
            continue
        orig_kfs = sorted(
            (kf for kf in raw_kfs if isinstance(kf, dict) and _is_int(kf.get('frame'))),
            key=lambda kf: kf['frame'],
        )
        if not orig_kfs:
            continue

        eval_box = {**box, 'keyframes': orig_kfs}
        has_before = any(kf['frame'] < in_frame for kf in orig_kfs)
        has_after = any(kf['frame'] >= out_frame for kf in orig_kfs)

        kept_by_frame: dict[int, dict[str, Any]] = {}
        for kf in orig_kfs:
            frame = kf['frame']
            if in_frame <= frame < out_frame and frame not in kept_by_frame:
                kept_by_frame[frame] = copy.deepcopy(kf)

        if has_before and in_frame not in kept_by_frame:
            ev_start = evaluate_box_at_frame(eval_box, in_frame)
            kept_by_frame[in_frame] = {
                'frame': in_frame,
                'bbox': ev_start['bbox'],
                'visible': ev_start['visible'],
            }

        if has_after and last_keep not in kept_by_frame:
            ev_end = evaluate_box_at_frame(eval_box, last_keep)
            last_kept_vis = None
            if kept_by_frame:
                last_kept_key = max(kept_by_frame)
                last_kept_vis = bool(kept_by_frame[last_kept_key].get('visible', True))
            if ev_end['visible'] or last_kept_vis is None or last_kept_vis:
                kept_by_frame[last_keep] = {
                    'frame': last_keep,
                    'bbox': ev_end['bbox'],
                    'visible': ev_end['visible'],
                }

        shifted_kfs = [
            {
                'frame': kf['frame'] - shift,
                'bbox': copy.deepcopy(kf.get('bbox')),
                'visible': bool(kf.get('visible', True)),
            }
            for kf in sorted(kept_by_frame.values(), key=lambda item: item['frame'])
        ]
        if not any(kf['visible'] for kf in shifted_kfs):
            continue

        next_box = copy.deepcopy(box)
        next_box['keyframes'] = shifted_kfs
        rebased_boxes.append(next_box)

    return rebased_boxes if rebased_boxes else None
