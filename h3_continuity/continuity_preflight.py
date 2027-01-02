"""Zero-GPU pre-render sequence continuity preflight guard and 1-click safe auto-fix engine.

Mirrored 1-to-1 by `web/h3c_continuity_preflight.mjs`. Pure Python stdlib so preflight
runs in < 5 ms without touching ComfyUI, PyTorch, or disk media.
"""

from __future__ import annotations

import bisect
import copy
import json
import math
import re
import time
from typing import Any

from . import _look_scope

GRID = 17
MIN_FRESH_FRAMES = 22
MIN_CONTINUING_FRAMES = 17
DEFAULT_MAX_FRAMES = 362
DEFAULT_CONTEXT_FRAMES = 39
DEFAULT_CLIP_SPEED = 1.0
MIN_CLIP_SPEED = 0.25
MAX_CLIP_SPEED = 4.0

# FramePack metadata-only Tier-1 landmark selection constants
_FP_MAX_TIER1_LANDMARKS = 6
_FP_RECENCY_HALF_LIFE = 12.0
_FP_RECENCY_FLOOR = 0.25
_FP_NOVELTY_WEIGHT = 0.55
_FP_ENTITY_WEIGHT = 0.65
_FP_RECENCY_WEIGHT = 0.25
_FP_PIN_BONUS = 1.00
_FP_RECENCY_TABLE = tuple(
    _FP_RECENCY_FLOOR + (1.0 - _FP_RECENCY_FLOOR) * (2.0 ** (-(max(1, d) - 1.0) / _FP_RECENCY_HALF_LIFE))
    for d in range(2049)
)

REVEAL_CAMERA_MOVEMENT_IDS = frozenset({
    "move-lateral-reveal",
    "move-pan",
    "move-whip-pan",
    "move-backward-track",
    "move-arc-180",
    "move-orbit-360",
    "move-drone",
    "move-crane",
})

REVEAL_CAMERA_MOVEMENTS = frozenset({
    "pull out",
    "dolly out",
    "zoom out",
    "backward tracking",
    "pan left",
    "pan right",
    "whip-pan",
    "lateral reveal left",
    "lateral reveal right",
    "180° arc",
    "orbit",
    "reverse orbit",
    "crane up",
    "drone aerial",
})

ISOLATION_CAMERA_MOVEMENTS = frozenset({
    "push in",
    "dolly in",
    "zoom in",
    "crash zoom",
    "snap zoom",
})

# Keep regex patterns 1:1 aligned with web/h3c_continuity_preflight.mjs.
_ENTRANCE_OR_REVEAL_RE = re.compile(
    r"\b(?:"
    r"enter(?:s|ing|ed)?|arrive(?:s|d|ing)?|approach(?:es|ed|ing)?|emerge(?:s|d|ing)?|"
    r"join(?:s|ed|ing)?|reveal(?:s|ed|ing)?|uncover(?:s|ed|ing)?|discover(?:s|ed|ing)?|"
    r"appear(?:s|ed|ing)?(?:\s+(?:in|at|on|by|near|behind|beside|from|through|inside|outside|out\s+of|into|within)\b|(?=\s*(?:$|[.,;!?])))|"
    r"(?:walk(?:s|ing|ed)?|step(?:s|ping|ped)?|come(?:s|ing)?|came|burst(?:s|ing)?|rush(?:es|ed|ing)?|"
    r"run(?:s|ning)?|ran|stride(?:s|d|ing)?|strode|slip(?:s|ping|ped)?|pop(?:s|ping|ped)?)"
    r"\s+(?:in|into|onto|through|out|up|over|forward|around|toward|towards|from)\b|"
    r"show(?:s|n|ing|ed)?\s+up|"
    r"turn(?:s|ed|ing)?\s+(?:the\s+corner|around|to\s+face|to\s+see|toward|towards)\b|"
    r"open(?:s|ed|ing)?\s+the\s+door\b|through\s+the\s+door(?:way)?\b|"
    r"into\s+(?:the\s+)?(?:frame|view|shot|room|hall|office|scene)\b|"
    r"from\s+off[- ]?screen\b|off[- ]?screen\s+entrance\b|"
    r"pan(?:s|ned|ning)?\s+(?:to|left|right|across|over)\b|whip[- ]?pan(?:s|ned|ning)?\b|"
    r"tilt(?:s|ed|ing)?\s+(?:up|down|to)\b|pull(?:s|ed|ing)?\s+(?:back|out)\b|"
    r"dolly(?:ing)?\s+out\b|dollies\s+out\b|zoom(?:s|ed|ing)?\s+out\b|"
    r"crane(?:s|d|ing)?\s+(?:up|down)\b|track(?:s|ed|ing)?\s+(?:back|backward|sideways|left|right)\b|"
    r"lateral\s+reveal\b|cut(?:s|ting)?\s+to\s+(?:reveal|show)\b"
    r")",
    re.IGNORECASE,
)

_EXIT_RE = re.compile(
    r"\b(?:"
    r"exit(?:s|ed|ing)?|depart(?:s|ed|ing)?|disappear(?:s|ed|ing)?|vanish(?:es|ed|ing)?|"
    r"leave(?:s)?|leaving|"
    r"left\s+(?:the\s+)?(?:room|frame|shot|scene|table|desk|house|building|area)\b|"
    r"(?:walk(?:s|ing|ed)?|step(?:s|ping|ped)?|run(?:s|ning)?|ran|rush(?:es|ed|ing)?|slip(?:s|ping|ped)?|head(?:s|ed|ing)?)"
    r"\s+(?:out|away|off)\b|"
    r"out\s+of\s+(?:the\s+)?(?:frame|view|shot|room|scene)\b|off[- ]?screen\b|"
    r"close(?:s|d|ing)?\s+the\s+door\s+behind\b"
    r")",
    re.IGNORECASE,
)

_ISOLATION_RE = re.compile(
    r"\b(?:"
    r"extreme\s+close[- ]?up|medium\s+close[- ]?up|close[- ]?up|ECU|MCU|macro(?:\s+shot)?|"
    r"tight\s+(?:on|shot|framing|close[- ]?up)|single\s+(?:on|shot)|solo\s+shot|"
    r"push(?:es|ed|ing)?\s+in|dolly(?:ing)?\s+in|dollies\s+in|zoom(?:s|ed|ing)?\s+in|"
    r"crash\s+zoom|snap\s+zoom|pan(?:s|ned|ning)?\s+away|turn(?:s|ed|ing)?\s+away|"
    r"rack(?:s|ed|ing)?\s+focus"
    r")\b",
    re.IGNORECASE,
)

_SUBJECT_DEF_LINE_RE = re.compile(r"^[ \t]*(<Subject [1-9]\d*>)\s+is\s+(.+?)[ \t]*$", re.MULTILINE | re.IGNORECASE)
_SUBJECT_TAG_RE = re.compile(r"<Subject ([1-9]\d*)>", re.IGNORECASE)
_VISUAL_SLOT_RE = re.compile(r"@?((?:image|video)[1-9]\d*)\b", re.IGNORECASE)
_IMAGE_MENTION_RE = re.compile(r"(?<![\w@])@(image[1-9]\d*)\b", re.IGNORECASE)
_IMAGE_SLOT_RE = re.compile(r"image[1-9]\d*", re.IGNORECASE)

_RULE_ORDER = {
    "timing_grid_conflict": 1,
    "upstream_prerequisite_missing": 2,
    "disconnected_same_scene_cut": 3,
    "same_scene_place_drop": 4,
    "same_scene_place_jump": 5,
    "unannounced_subject_pop_in": 6,
    "same_scene_cast_drop": 7,
}


def _clean_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value).strip()


def _canonical_subject_tag(tag: str) -> str:
    match = _SUBJECT_TAG_RE.fullmatch(tag.strip())
    return f"<Subject {int(match.group(1))}>" if match else tag.strip()


def _clean_subject_desc(text: str) -> str:
    cleaned = re.sub(r";\s*(?:[^;\r\n]*?\s+)?reference:\s*@?(?:image|video_audio|video|audio)\d+.*$", "", text, flags=re.IGNORECASE)
    cleaned = re.sub(r",?\s+(?:in|from|shown\s+in)\s+@(?:image|video_audio|video|audio)\d+", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"@(?:image|video_audio|video|audio)\d+", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"[.!?]+$", "", _clean_text(cleaned))
    return cleaned.strip(" ,;:-")


def _extract_bible_info(bible: Any) -> tuple[dict[str, dict], dict[str, dict]]:
    entities_by_id: dict[str, dict] = {}
    slot_to_entity: dict[str, dict] = {}
    raw_entities = bible.get("entities") if isinstance(bible, dict) else None
    if not isinstance(raw_entities, list):
        return entities_by_id, slot_to_entity
    for item in raw_entities:
        if not isinstance(item, dict):
            continue
        ent_id = item.get("id")
        if not isinstance(ent_id, str) or not ent_id.strip():
            continue
        ent_id = ent_id.strip()
        kind = str(item.get("kind") or "character").strip()
        name = _clean_text(item.get("name")) or ent_id
        base_pics = [p.strip().lower() for p in (item.get("pictures") or ()) if isinstance(p, str) and p.strip()]
        pics = list(base_pics)
        looks = []
        for lk in item.get("looks") or ():
            if not isinstance(lk, dict):
                continue
            lk_pics = [p.strip().lower() for p in (lk.get("pictures") or ()) if isinstance(p, str) and p.strip()]
            looks.append({
                "from": lk.get("from") if isinstance(lk.get("from"), str) else "",
                "description": str(lk.get("description") or ""),
                "pictures": lk_pics,
            })
            pics.extend(lk_pics)
        pins = [
            {"box": pin["box"], "frame": pin["frame"]}
            for pin in (item.get("pins") or ())
            if isinstance(pin, dict) and isinstance(pin.get("box"), str) and type(pin.get("frame")) is int and pin["frame"] >= 0
        ]
        record = {
            "id": ent_id,
            "kind": kind,
            "name": name,
            "base_pictures": base_pics,
            "pictures": pics,
            "looks": looks,
            "pins": pins,
        }
        entities_by_id[ent_id] = record
        for slot in pics:
            slot_to_entity.setdefault(slot, record)
    return entities_by_id, slot_to_entity


def _normalize_speed(raw_speed: Any, freeze: Any) -> float:
    """Return effective constant playback speed (1.0 when unset, out-of-range, invalid, or freeze hold)."""
    if isinstance(freeze, dict):
        return DEFAULT_CLIP_SPEED
    if (
        isinstance(raw_speed, (int, float))
        and type(raw_speed) is not bool
        and math.isfinite(raw_speed)
        and MIN_CLIP_SPEED <= raw_speed <= MAX_CLIP_SPEED
    ):
        return float(raw_speed)
    return DEFAULT_CLIP_SPEED


def _normalize_reverse(raw_reverse: Any, freeze: Any) -> bool:
    """Return effective reverse playback flag (False when unset or freeze hold)."""
    if isinstance(freeze, dict):
        return False
    return bool(raw_reverse)


def _retimed_frames(trimmed_frames: int, speed: float) -> int:
    """Output frame count for `trimmed_frames` played at constant `speed` (half-up rounding matching clip_edits/JS)."""
    if trimmed_frames <= 0:
        return 0
    rate = float(speed)
    if not math.isfinite(rate) or rate < MIN_CLIP_SPEED or rate > MAX_CLIP_SPEED or rate == 1.0:
        return int(trimmed_frames)
    return max(1, math.floor(trimmed_frames / rate + 0.5))


def build_preflight_timeline_snapshot(timeline: Any, *, context_frames: int | None = None) -> dict:
    """Build a compact JSON-serializable continuity snapshot from a parsed Timeline or dict."""
    norm = normalize_preflight_timeline(timeline, context_frames=context_frames)
    bible_out = None
    if norm["has_bible"]:
        bible_out = {
            "entities": [
                {
                    "id": ent["id"],
                    "kind": ent["kind"],
                    "name": ent["name"],
                    "description": "",
                    "pictures": list(ent["base_pictures"]),
                    "looks": list(ent["looks"]),
                    "pins": list(ent["pins"]),
                }
                for ent in norm["bible_entities"].values()
            ]
        }
    return {
        "version": 1,
        "max_frames": norm["max_frames"],
        "context_frames": norm["context_frames"],
        "tracks": copy.deepcopy(norm["tracks"]),
        "bible": bible_out,
        "boxes": [copy.deepcopy(box) for box in norm["boxes"]],
    }


def normalize_preflight_timeline(timeline: Any, *, context_frames: int | None = None) -> dict:
    """Normalize either a parsed `Timeline` dataclass or a raw JSON dict/string into canonical form."""
    if isinstance(timeline, str):
        timeline = json.loads(timeline) if timeline.strip() else {"boxes": []}

    eff_ctx = DEFAULT_CONTEXT_FRAMES if context_frames is None else int(context_frames)

    if isinstance(timeline, dict):
        if context_frames is None and isinstance(timeline.get("context_frames"), int):
            eff_ctx = int(timeline["context_frames"])
        max_frames = int(timeline.get("max_frames") or DEFAULT_MAX_FRAMES)
        raw_tracks = copy.deepcopy(timeline.get("tracks")) if isinstance(timeline.get("tracks"), list) else None
        raw_bible = timeline.get("bible")
        bible_entities, slot_to_entity = _extract_bible_info(raw_bible)
        raw_boxes = timeline.get("boxes") if isinstance(timeline.get("boxes"), list) else []
        boxes = []
        for idx, raw in enumerate(raw_boxes):
            if not isinstance(raw, dict):
                continue
            box_id = str(raw.get("id") or f"box{idx + 1}")
            raw_frames = raw.get("frames")
            if raw_frames is not None:
                frames = int(round(float(raw_frames)))
            elif raw.get("seconds") is not None:
                frames = int(round(float(raw["seconds"]) * 24))
            else:
                frames = MIN_FRESH_FRAMES
            sched = raw.get("schedule")
            norm_sched = None
            if isinstance(sched, dict):
                ents = [str(e) for e in (sched.get("entities") or ()) if isinstance(e, str) and e]
                place = sched.get("place") if isinstance(sched.get("place"), str) and sched.get("place") else None
                norm_sched = {"entities": ents, "place": place}
            cast_raw = raw.get("cast")
            norm_cast = (
                {_canonical_subject_tag(str(k)): str(v) for k, v in cast_raw.items() if isinstance(k, str) and isinstance(v, str) and v}
                if isinstance(cast_raw, dict) else {}
            )
            patches_raw = raw.get("patches")
            patches_count = (
                int(raw["patches_count"])
                if type(raw.get("patches_count")) is int
                else (len(patches_raw) if isinstance(patches_raw, list) else 0)
            )
            memories = [
                {"box": m["box"], "frame": int(m["frame"]) if type(m.get("frame")) is int else 0}
                for m in (raw.get("memories") or ())
                if isinstance(m, dict) and isinstance(m.get("box"), str)
            ]
            norm_freeze = copy.deepcopy(raw["freeze"]) if isinstance(raw.get("freeze"), dict) else None
            boxes.append({
                "index": idx,
                "number": idx + 1,
                "id": box_id,
                "frames": frames,
                "exact": bool(raw.get("exact", False)),
                "imported": bool(raw.get("imported", False)),
                "disabled": bool(raw.get("disabled", False)),
                "cut": bool(raw.get("cut", False)),
                "new_scene": bool(raw.get("new_scene", False)),
                "memory": str(raw.get("memory") or "off"),
                "memories": memories,
                "loop_to_start": bool(raw.get("loop_to_start", False)),
                "prompt": str(raw.get("prompt") or ""),
                "beat": str(raw.get("beat") or ""),
                "prompt_spec": copy.deepcopy(raw["prompt_spec"]) if isinstance(raw.get("prompt_spec"), dict) else None,
                "schedule": norm_sched,
                "cast": norm_cast,
                "plate_changes": list(raw["plate_changes"]) if isinstance(raw.get("plate_changes"), list) else [],
                "trim_in": int(raw["trim_in"]) if type(raw.get("trim_in")) is int and raw["trim_in"] > 0 else 0,
                "trim_out": int(raw["trim_out"]) if type(raw.get("trim_out")) is int else None,
                "freeze": norm_freeze,
                "speed": _normalize_speed(raw.get("speed"), norm_freeze),
                "reverse": _normalize_reverse(raw.get("reverse"), norm_freeze),
                "source_take": str(raw["source_take"]) if isinstance(raw.get("source_take"), str) and raw["source_take"] else None,
                "patches_count": patches_count,
                "track": str(raw["track"]) if isinstance(raw.get("track"), str) else None,
                "start": int(raw["start"]) if type(raw.get("start")) is int else None,
            })
        return {
            "max_frames": max_frames,
            "context_frames": eff_ctx,
            "tracks": raw_tracks,
            "has_bible": isinstance(raw_bible, dict),
            "bible_entities": bible_entities,
            "slot_to_entity": slot_to_entity,
            "boxes": boxes,
        }

    # Parsed h3_continuity.timeline.Timeline dataclass instance
    max_frames = int(getattr(timeline, "max_frames", DEFAULT_MAX_FRAMES) or DEFAULT_MAX_FRAMES)
    raw_tracks = copy.deepcopy(getattr(timeline, "tracks", None))
    raw_bible = getattr(timeline, "bible", None)
    bible_entities, slot_to_entity = _extract_bible_info(raw_bible)
    story_list = getattr(timeline, "story", None) or []
    exact_list = getattr(timeline, "exact", None) or []
    imported_list = getattr(timeline, "imported", None) or []
    disabled_list = getattr(timeline, "disabled", None) or []
    trim_in_list = getattr(timeline, "trim_in", None) or []
    trim_out_list = getattr(timeline, "trim_out", None) or []
    freeze_list = getattr(timeline, "freeze", None) or []
    speed_list = getattr(timeline, "speed", None) or []
    reverse_list = getattr(timeline, "reverse", None) or []
    source_take_list = getattr(timeline, "source_take", None) or []
    patches_list = getattr(timeline, "patches", None) or []
    placements_map = getattr(timeline, "placements", None) or {}

    boxes = []
    for idx, box in enumerate(getattr(timeline, "boxes", ()) or ()):
        story_item = story_list[idx] if idx < len(story_list) and isinstance(story_list[idx], dict) else {}
        sched = story_item.get("schedule")
        norm_sched = None
        if isinstance(sched, dict):
            ents = [str(e) for e in (sched.get("entities") or ()) if isinstance(e, str) and e]
            place = sched.get("place") if isinstance(sched.get("place"), str) and sched.get("place") else None
            norm_sched = {"entities": ents, "place": place}
        cast_raw = story_item.get("cast")
        norm_cast = (
            {_canonical_subject_tag(str(k)): str(v) for k, v in cast_raw.items() if isinstance(k, str) and isinstance(v, str) and v}
            if isinstance(cast_raw, dict) else {}
        )
        placement = placements_map.get(box.id) if isinstance(placements_map, dict) else None
        raw_t_in = trim_in_list[idx] if idx < len(trim_in_list) else 0
        raw_t_out = trim_out_list[idx] if idx < len(trim_out_list) else None
        raw_freeze = freeze_list[idx] if idx < len(freeze_list) else None
        raw_speed = speed_list[idx] if idx < len(speed_list) else None
        raw_reverse = reverse_list[idx] if idx < len(reverse_list) else False
        raw_take = source_take_list[idx] if idx < len(source_take_list) else None
        raw_patches = patches_list[idx] if idx < len(patches_list) else None
        memories = [
            {"box": m["box"], "frame": int(m["frame"]) if type(m.get("frame")) is int else 0}
            for m in (getattr(box, "memories", None) or ())
            if isinstance(m, dict) and isinstance(m.get("box"), str)
        ]
        norm_freeze = copy.deepcopy(raw_freeze) if isinstance(raw_freeze, dict) else None
        boxes.append({
            "index": idx,
            "number": idx + 1,
            "id": box.id,
            "frames": int(box.frames),
            "exact": bool(exact_list[idx]) if idx < len(exact_list) else False,
            "imported": bool(imported_list[idx]) if idx < len(imported_list) else False,
            "disabled": bool(disabled_list[idx]) if idx < len(disabled_list) else False,
            "cut": bool(box.cut),
            "new_scene": bool(box.new_scene),
            "memory": str(box.memory or "off"),
            "memories": memories,
            "loop_to_start": bool(getattr(box, "loop_to_start", False)),
            "prompt": str(box.prompt or ""),
            "beat": str(getattr(box, "beat", "") or ""),
            "prompt_spec": copy.deepcopy(box.prompt_spec) if isinstance(getattr(box, "prompt_spec", None), dict) else None,
            "schedule": norm_sched,
            "cast": norm_cast,
            "plate_changes": list(getattr(box, "plate_changes", None) or ()),
            "trim_in": int(raw_t_in) if type(raw_t_in) is int and raw_t_in > 0 else 0,
            "trim_out": int(raw_t_out) if type(raw_t_out) is int else None,
            "freeze": norm_freeze,
            "speed": _normalize_speed(raw_speed, norm_freeze),
            "reverse": _normalize_reverse(raw_reverse, norm_freeze),
            "source_take": str(raw_take) if isinstance(raw_take, str) and raw_take else None,
            "patches_count": len(raw_patches) if isinstance(raw_patches, list) else 0,
            "track": str(placement["track"]) if isinstance(placement, dict) and isinstance(placement.get("track"), str) else None,
            "start": int(placement["start"]) if isinstance(placement, dict) and type(placement.get("start")) is int else None,
        })

    return {
        "max_frames": max_frames,
        "context_frames": eff_ctx,
        "tracks": raw_tracks,
        "has_bible": isinstance(raw_bible, dict),
        "bible_entities": bible_entities,
        "slot_to_entity": slot_to_entity,
        "boxes": boxes,
    }


def _snap_frames(frames: int, fresh: bool) -> int:
    offset = 5 if fresh else 0
    return GRID * max(1, round((frames - offset) / GRID)) + offset


def _generated_frames(frames: int, fresh: bool) -> int:
    offset = 5 if fresh else 0
    return GRID * max(1, math.ceil((frames - offset) / GRID)) + offset


def _frame_limits(fresh: bool, context: int, max_frames: int) -> tuple[int, int]:
    return (MIN_FRESH_FRAMES, max_frames) if fresh else (MIN_CONTINUING_FRAMES, max_frames - context)


def _is_excluded(box: dict) -> bool:
    return bool(box["imported"] or box.get("disabled") or box["source_take"] is not None or box["freeze"] is not None)


def _build_layout(norm: dict) -> dict:
    boxes = norm["boxes"]
    n = len(boxes)
    is_tracks = isinstance(norm["tracks"], list)
    index_by_id = {b["id"]: i for i, b in enumerate(boxes)}
    track_groups: dict[str, list[int]] = {}
    pos_in_track = [0] * n
    prev_any = [None] * n
    next_any = [None] * n

    if not is_tracks:
        seq = list(range(n))
        track_groups["legacy"] = seq
        for p, i in enumerate(seq):
            pos_in_track[i] = p
            prev_any[i] = seq[p - 1] if p > 0 else None
            next_any[i] = seq[p + 1] if p + 1 < n else None
    else:
        for i, b in enumerate(boxes):
            key = b["track"] or "v1"
            track_groups.setdefault(key, []).append(i)
        for group in track_groups.values():
            group.sort(key=lambda idx: (boxes[idx]["start"] if boxes[idx]["start"] is not None else 0, idx))
            for p, i in enumerate(group):
                pos_in_track[i] = p
                prev_any[i] = group[p - 1] if p > 0 else None
                next_any[i] = group[p + 1] if p + 1 < len(group) else None

    fresh_flags = [
        bool(boxes[i]["cut"]) or (i == 0 if not is_tracks else prev_any[i] is None)
        for i in range(n)
    ]
    played = [
        boxes[i]["frames"] if (boxes[i]["exact"] or boxes[i]["imported"]) else _snap_frames(boxes[i]["frames"], fresh_flags[i])
        for i in range(n)
    ]
    visible = []
    for i, b in enumerate(boxes):
        is_freeze = isinstance(b["freeze"], dict)
        rendered = (
            b["freeze"]["frames"]
            if is_freeze and type(b["freeze"].get("frames")) is int
            else played[i]
        )
        t_in = b["trim_in"] if b["trim_in"] > 0 else 0
        t_out = min(rendered, b["trim_out"]) if b["trim_out"] is not None else rendered
        trimmed = max(0, t_out - t_in)
        visible.append(trimmed if is_freeze else _retimed_frames(trimmed, b.get("speed", DEFAULT_CLIP_SPEED)))

    starts = [0] * n
    ends = [0] * n
    if not is_tracks:
        cursor = 0
        for i in range(n):
            starts[i] = cursor
            ends[i] = cursor + visible[i]
            cursor = ends[i]
    else:
        for i, b in enumerate(boxes):
            s = b["start"] if b["start"] is not None else 0
            starts[i] = s
            ends[i] = s + visible[i]

    prev_adj = [None] * n
    next_adj = [None] * n
    if not is_tracks:
        for i in range(n):
            prev_adj[i] = prev_any[i]
            next_adj[i] = next_any[i]
    else:
        for i in range(n):
            pa = prev_any[i]
            na = next_any[i]
            prev_adj[i] = pa if (pa is not None and ends[pa] == starts[i]) else None
            next_adj[i] = na if (na is not None and ends[i] == starts[na]) else None

    if not boxes:
        first_clip_idx = None
        render_order = []
    elif not is_tracks:
        first_clip_idx = 0
        render_order = list(range(n))
    else:
        track_rank = {
            str(t.get("id")): rank
            for rank, t in enumerate(norm["tracks"] or ())
            if isinstance(t, dict) and t.get("id") is not None
        }
        render_order = sorted(
            range(n),
            key=lambda i: (starts[i], track_rank.get(boxes[i]["track"] or "", 999), i),
        )
        first_clip_idx = render_order[0] if render_order else None

    active_prev_same_scene: list[int | None] = [None] * n
    for group in track_groups.values():
        last_active_in_scene: int | None = None
        for p, i in enumerate(group):
            b = boxes[i]
            if p == 0 or (b["cut"] and b["new_scene"]):
                last_active_in_scene = None
            active_prev_same_scene[i] = last_active_in_scene
            if not b.get("disabled"):
                last_active_in_scene = i

    return {
        "is_tracks": is_tracks,
        "index_by_id": index_by_id,
        "track_groups": track_groups,
        "pos_in_track": pos_in_track,
        "prev_any": prev_any,
        "active_prev_same_scene": active_prev_same_scene,
        "next_any": next_any,
        "prev_adj": prev_adj,
        "next_adj": next_adj,
        "fresh": fresh_flags,
        "played": played,
        "visible": visible,
        "starts": starts,
        "ends": ends,
        "first_clip_idx": first_clip_idx,
        "render_order": render_order,
    }


def _track_slice_for(norm: dict, layout: dict, index: int) -> list[int]:
    if not layout["is_tracks"]:
        return list(range(index + 1))
    key = norm["boxes"][index]["track"] or "v1"
    group = layout["track_groups"].get(key, [])
    pos = layout["pos_in_track"][index]
    return group[: pos + 1]


def _collect_box_text_and_camera(box: dict) -> tuple[str, set[str], set[str], set[str]]:
    parts = [box.get("prompt") or "", box.get("beat") or ""]
    move_ids: set[str] = set()
    movements: set[str] = set()
    shot_sizes: set[str] = set()
    spec = box.get("prompt_spec")
    if isinstance(spec, dict):
        if isinstance(spec.get("summary"), str):
            parts.append(spec["summary"])
        for shot in spec.get("shots") or ():
            if not isinstance(shot, dict):
                continue
            if isinstance(shot.get("transition"), str):
                parts.append(shot["transition"])
            comp = shot.get("composition")
            if isinstance(comp, dict):
                if isinstance(comp.get("shot_size"), str):
                    shot_sizes.add(comp["shot_size"].strip().lower())
                    parts.append(comp["shot_size"])
                if isinstance(comp.get("framing"), str):
                    parts.append(comp["framing"])
            state = shot.get("subject_state")
            if isinstance(state, dict):
                for k in ("summary", "gaze", "expression", "posture", "hands"):
                    if isinstance(state.get(k), str):
                        parts.append(state[k])
            act = shot.get("action_chain")
            if isinstance(act, dict):
                for k in ("initial_state", "trigger", "primary_action", "displacement", "contact_or_reaction", "final_state"):
                    if isinstance(act.get(k), str):
                        parts.append(act[k])
                for extra in act.get("additional_actions") or ():
                    if isinstance(extra, str):
                        parts.append(extra)
            cam = shot.get("camera_chain")
            if isinstance(cam, dict):
                for k in ("movement_id", "secondary_movement_id"):
                    if isinstance(cam.get(k), str) and cam[k].strip():
                        move_ids.add(cam[k].strip().lower())
                for k in ("movement", "secondary_movement"):
                    if isinstance(cam.get(k), str) and cam[k].strip():
                        movements.add(cam[k].strip().lower())
                        parts.append(cam[k])
                for k in ("position", "direction", "secondary_direction", "focus"):
                    if isinstance(cam.get(k), str):
                        parts.append(cam[k])
            cont = shot.get("continuity")
            if isinstance(cont, dict):
                for k in ("continuity", "recovery"):
                    if isinstance(cont.get(k), str):
                        parts.append(cont[k])
    return "\n".join(p for p in parts if p), move_ids, movements, shot_sizes


def has_entrance_or_reveal_cue(box: dict) -> bool:
    """Return True if `box` announces a character entrance or camera reveal."""
    text, move_ids, movements, _ = _collect_box_text_and_camera(box)
    if move_ids & REVEAL_CAMERA_MOVEMENT_IDS:
        return True
    if movements & REVEAL_CAMERA_MOVEMENTS:
        return True
    return bool(_ENTRANCE_OR_REVEAL_RE.search(text))


def has_exit_cue(box: dict) -> bool:
    """Return True if `box` describes a character exit / departure from frame or room."""
    text, _, _, _ = _collect_box_text_and_camera(box)
    return bool(_EXIT_RE.search(text))


def has_isolation_framing_cue(box: dict) -> bool:
    """Return True if `box` isolates framing (close-up, tight single, push-in) away from other subjects."""
    text, _, movements, shot_sizes = _collect_box_text_and_camera(box)
    if movements & ISOLATION_CAMERA_MOVEMENTS:
        return True
    if any("close" in s or s in ("ecu", "mcu", "macro") for s in shot_sizes):
        return True
    return bool(_ISOLATION_RE.search(text))


def extract_clip_subjects(norm: dict, box_index: int) -> list[dict]:
    """Extract canonical character/subject presence records `[{key, label}]` for `box_index`."""
    box = norm["boxes"][box_index]
    bible_entities = norm["bible_entities"]
    slot_to_entity = norm["slot_to_entity"]
    name_to_entity = {
        ent["name"].lower(): ent
        for ent in bible_entities.values()
        if ent["kind"] == "character" and ent["name"]
    }

    found: list[dict] = []
    seen_keys: set[str] = set()
    bound_tags: set[str] = set()

    def add(key: str, label: str) -> None:
        if key in seen_keys:
            return
        seen_keys.add(key)
        found.append({"key": key, "label": label})

    # 1. Scheduled Cast entities
    sched = box.get("schedule")
    if isinstance(sched, dict):
        for ent_id in sched.get("entities") or ():
            ent = bible_entities.get(ent_id)
            if ent is not None and ent["kind"] in ("place", "prop"):
                continue
            add(f"entity:{ent_id}", ent["name"] if ent else ent_id)

    # 2. Explicit box.cast subject bindings
    cast_map = box.get("cast") or {}
    for tag, ent_id in cast_map.items():
        bound_tags.add(_canonical_subject_tag(tag))
        ent = bible_entities.get(ent_id)
        if ent is not None and ent["kind"] in ("place", "prop"):
            continue
        add(f"entity:{ent_id}", ent["name"] if ent else f"{tag} ({ent_id})")

    # 3. Structured prompt subject_definitions
    spec = box.get("prompt_spec")
    if isinstance(spec, dict) and isinstance(spec.get("subject_definitions"), list):
        for sdef in spec["subject_definitions"]:
            if not isinstance(sdef, dict):
                continue
            raw_target = _clean_text(sdef.get("target"))
            canon_target = _canonical_subject_tag(raw_target) if raw_target else ""
            if canon_target and canon_target in bound_tags:
                continue
            slot = ""
            for src in sdef.get("sources") or ():
                if isinstance(src, dict) and isinstance(src.get("slot"), str):
                    m = _VISUAL_SLOT_RE.fullmatch(src["slot"].strip())
                    if m:
                        slot = m.group(1).lower()
                        break
            if not slot and raw_target:
                m = _VISUAL_SLOT_RE.fullmatch(raw_target)
                if m:
                    slot = m.group(1).lower()
            if slot and slot in slot_to_entity:
                ent = slot_to_entity[slot]
                if ent["kind"] not in ("place", "prop"):
                    add(f"entity:{ent['id']}", ent["name"])
                if canon_target:
                    bound_tags.add(canon_target)
                continue
            if slot:
                label = f"{canon_target} (@{slot})" if canon_target and not canon_target.startswith("@") else f"@{slot}"
                add(f"slot:{slot}", label)
                if canon_target:
                    bound_tags.add(canon_target)
                continue
            desc = _clean_subject_desc(str(sdef.get("description") or ""))
            if desc:
                matched_ent = name_to_entity.get(desc.lower())
                if matched_ent is not None:
                    add(f"entity:{matched_ent['id']}", matched_ent["name"])
                else:
                    short = desc if len(desc) <= 36 else f"{desc[:33]}..."
                    label = f"{canon_target} ({short})" if canon_target else short
                    add(f"desc:{desc.lower()}", label)
                if canon_target:
                    bound_tags.add(canon_target)

    # 4. Raw prompt `subject_definitions:` lines (`<Subject N> is ...`)
    prompt_text = box.get("prompt") or ""
    for match in _SUBJECT_DEF_LINE_RE.finditer(prompt_text):
        canon_target = _canonical_subject_tag(match.group(1))
        if canon_target in bound_tags:
            continue
        rhs = match.group(2)
        slot_match = _VISUAL_SLOT_RE.search(rhs)
        slot = slot_match.group(1).lower() if slot_match else ""
        if slot and slot in slot_to_entity:
            ent = slot_to_entity[slot]
            if ent["kind"] not in ("place", "prop"):
                add(f"entity:{ent['id']}", ent["name"])
            bound_tags.add(canon_target)
            continue
        if slot:
            add(f"slot:{slot}", f"{canon_target} (@{slot})")
            bound_tags.add(canon_target)
            continue
        desc = _clean_subject_desc(rhs)
        if desc:
            matched_ent = name_to_entity.get(desc.lower())
            if matched_ent is not None:
                add(f"entity:{matched_ent['id']}", matched_ent["name"])
            else:
                short = desc if len(desc) <= 36 else f"{desc[:33]}..."
                add(f"desc:{desc.lower()}", f"{canon_target} ({short})")
            bound_tags.add(canon_target)

    # 5. Fallback inline `<Subject N>` tags when no structured/defined subjects were declared
    if not found and not bound_tags:
        for tag_match in _SUBJECT_TAG_RE.finditer(prompt_text):
            canon = f"<Subject {int(tag_match.group(1))}>"
            add(f"tag:{canon}", canon)

    return found


def _has_cast_binding(box: dict, carried_place: str | None = None) -> bool:
    if box.get("cast"):
        return True
    sched = box.get("schedule")
    if isinstance(sched, dict) and (sched.get("entities") or sched.get("place")):
        return True
    return bool(carried_place)


def _layout_track_scope(norm: dict, layout: dict) -> dict | None:
    if not layout["is_tracks"]:
        return None
    return {
        "track": [box["track"] or "v1" for box in norm["boxes"]],
        "start": list(layout["starts"]),
    }


def _active_look_info(
    ent: dict,
    index_by_id: dict[str, int],
    index: int,
    *,
    scope: dict | None = None,
) -> tuple[int | None, dict | None]:
    _, look_start, chosen_look = _look_scope.active_look_info(
        ent, (), index, position=index_by_id, scope=scope
    )
    return look_start, chosen_look


def _framepack_box_entities(norm: dict, idx: int) -> set[str]:
    box = norm["boxes"][idx]
    found: set[str] = set()
    sched = box.get("schedule")
    if isinstance(sched, dict):
        for eid in sched.get("entities") or ():
            if isinstance(eid, str) and eid:
                found.add(eid)
    cast_map = box.get("cast")
    if isinstance(cast_map, dict):
        for eid in cast_map.values():
            if isinstance(eid, str) and eid:
                found.add(eid)
    by_id = norm["bible_entities"]
    if by_id:
        found = {eid for eid in found if eid in by_id and by_id[eid]["kind"] == "character"}
    return found


def _box_mentioned_images(box: dict) -> set[str]:
    mentioned: set[str] = set()
    prompt_text = box.get("prompt") or ""
    for m in _IMAGE_MENTION_RE.finditer(prompt_text):
        mentioned.add(m.group(1).lower())
    spec = box.get("prompt_spec")
    if isinstance(spec, dict):
        if isinstance(spec.get("summary"), str):
            for m in _IMAGE_MENTION_RE.finditer(spec["summary"]):
                mentioned.add(m.group(1).lower())
        for sdef in spec.get("subject_definitions") or ():
            if not isinstance(sdef, dict):
                continue
            for src in sdef.get("sources") or ():
                if isinstance(src, dict) and isinstance(src.get("slot"), str):
                    slot = src["slot"].strip().lstrip("@").lower()
                    if _IMAGE_SLOT_RE.fullmatch(slot):
                        mentioned.add(slot)
            desc = sdef.get("description")
            if isinstance(desc, str):
                for m in _IMAGE_MENTION_RE.finditer(desc):
                    mentioned.add(m.group(1).lower())
    return mentioned


def _shown_by_picture(
    box: dict,
    index_by_id: dict[str, int],
    index: int,
    ent: dict,
    *,
    scope: dict | None = None,
    mentioned_cache: list[set[str] | None] | None = None,
) -> bool:
    if ent.get("looks"):
        _, chosen_look = _active_look_info(ent, index_by_id, index, scope=scope)
        own = chosen_look["pictures"] if chosen_look is not None else ent.get("base_pictures", ())
    else:
        own = ent.get("base_pictures", ())
    if not own:
        return False
    if mentioned_cache is not None:
        mentioned = mentioned_cache[index]
        if mentioned is None:
            mentioned = _box_mentioned_images(box)
            mentioned_cache[index] = mentioned
    else:
        mentioned = _box_mentioned_images(box)
    if not mentioned:
        return False
    return any(slot in mentioned for slot in own)


def _effective_source_frames(norm: dict, layout: dict, source: int) -> int:
    """Effective clip span for FramePack pin bounds and landmark offsets.

    Mirrors `framepack_memory._effective_source_frames`: returns `visible` when the
    source clip is retimed (`speed != 1.0` or `reverse`), and `played` otherwise.
    """
    box = norm["boxes"][source]
    source_retimed = (
        box.get("speed", DEFAULT_CLIP_SPEED) != DEFAULT_CLIP_SPEED
        or bool(box.get("reverse", False))
    )
    return int(layout["visible"][source] if source_retimed else layout["played"][source])


def _finalize_entity_buckets(
    raw_buckets: dict[frozenset[str], tuple[list[int], list[int]]],
) -> list[tuple[frozenset[str], list[int], list[int] | None, bool]]:
    """Convert raw `(sources, positions)` buckets into `(entities, sorted_sources, positions_or_none, is_monotonic)`."""
    result: list[tuple[frozenset[str], list[int], list[int] | None, bool]] = []
    for entities, (sources, positions) in raw_buckets.items():
        is_monotonic = True
        for i in range(1, len(sources)):
            if sources[i] <= sources[i - 1]:
                is_monotonic = False
                break
        if is_monotonic:
            result.append((entities, sources, positions, True))
        else:
            sources.sort()
            result.append((entities, sources, None, False))
    return result


def _build_scan_index(norm: dict, layout: dict) -> dict[str, Any]:
    """Precompute reusable per-scan structures for `_memory_source_dependencies`."""
    boxes = norm["boxes"]
    n = len(boxes)
    is_tracks = layout["is_tracks"]
    starts = layout["starts"]
    track_scope = _layout_track_scope(norm, layout)

    effective_frames = [_effective_source_frames(norm, layout, i) for i in range(n)]
    mid_frames = [max(0, min(max(0, f - 5), f // 2)) for f in effective_frames]
    box_entities = [frozenset(_framepack_box_entities(norm, i)) for i in range(n)]
    box_track = [box["track"] or "v1" for box in boxes] if is_tracks else None
    box_place: list[str | None] = []
    for box in boxes:
        sched = box.get("schedule")
        place_id = sched.get("place") if isinstance(sched, dict) else None
        box_place.append(place_id if isinstance(place_id, str) and place_id else None)

    scene_key = [0] * n
    scene_start = [0] * n
    scene_start_pos = [0] * n
    scene_prev_active: list[int | None] = [None] * n
    scene_ent_before: list[frozenset[str]] = [frozenset()] * n
    scene_buckets: dict[int, list[tuple[frozenset[str], list[int], list[int] | None, bool]]] = {}
    track_place_clips: dict[str, dict[str, tuple[list[int], list[int], list[int]]]] = {}
    track_place_buckets: dict[str, dict[str, list[tuple[frozenset[str], list[int], list[int] | None, bool]]]] = {}
    track_char_clips: dict[str, dict[str, tuple[list[int], list[int]]]] = {}

    for track_key, group in layout["track_groups"].items():
        if not group:
            continue
        p_clips: dict[str, tuple[list[int], list[int], list[int]]] = {}
        p_raw_buckets: dict[str, dict[frozenset[str], tuple[list[int], list[int]]]] = {}
        c_clips: dict[str, tuple[list[int], list[int]]] = {}

        cur_scene_key = group[0]
        cur_scene_pos = 0
        cur_first_active: int | None = None
        cur_last_active: int | None = None
        running_ent: frozenset[str] = frozenset()
        cur_scene_raw: dict[frozenset[str], tuple[list[int], list[int]]] = {}

        for pos, idx in enumerate(group):
            b = boxes[idx]
            if pos > 0 and ((b["cut"] and b["new_scene"]) or b["plate_changes"]):
                scene_buckets[cur_scene_key] = _finalize_entity_buckets(cur_scene_raw)
                cur_scene_key = idx
                cur_scene_pos = pos
                cur_first_active = None
                cur_last_active = None
                running_ent = frozenset()
                cur_scene_raw = {}
            elif pos == 0 and ((b["cut"] and b["new_scene"]) or b["plate_changes"]):
                cur_scene_key = idx
                cur_scene_pos = 0

            scene_key[idx] = cur_scene_key
            scene_start[idx] = cur_first_active if cur_first_active is not None else idx
            scene_start_pos[idx] = cur_scene_pos
            scene_prev_active[idx] = cur_last_active
            scene_ent_before[idx] = running_ent

            if b.get("disabled"):
                continue

            if cur_first_active is None:
                cur_first_active = idx
            cur_last_active = idx

            ents = box_entities[idx]
            if ents and not ents.issubset(running_ent):
                running_ent = running_ent | ents

            bucket_entry = cur_scene_raw.get(ents)
            if bucket_entry is None:
                cur_scene_raw[ents] = ([idx], [pos])
            else:
                bucket_entry[0].append(idx)
                bucket_entry[1].append(pos)

            place_id = box_place[idx]
            if place_id is not None:
                pl = p_clips.get(place_id)
                if pl is None:
                    p_clips[place_id] = ([idx], [pos], [starts[idx]])
                else:
                    pl[0].append(idx)
                    pl[1].append(pos)
                    pl[2].append(starts[idx])

                pb = p_raw_buckets.get(place_id)
                if pb is None:
                    pb = {}
                    p_raw_buckets[place_id] = pb
                pbe = pb.get(ents)
                if pbe is None:
                    pb[ents] = ([idx], [pos])
                else:
                    pbe[0].append(idx)
                    pbe[1].append(pos)

            for eid in ents:
                cl = c_clips.get(eid)
                if cl is None:
                    c_clips[eid] = ([idx], [pos])
                else:
                    cl[0].append(idx)
                    cl[1].append(pos)

        scene_buckets[cur_scene_key] = _finalize_entity_buckets(cur_scene_raw)
        track_place_clips[track_key] = p_clips
        track_place_buckets[track_key] = {
            pid: _finalize_entity_buckets(raw_b) for pid, raw_b in p_raw_buckets.items()
        }
        track_char_clips[track_key] = c_clips

    return {
        "track_scope": track_scope,
        "effective_frames": effective_frames,
        "mid_frames": mid_frames,
        "box_entities": box_entities,
        "mentioned_images": [None] * n,
        "box_track": box_track,
        "box_place": box_place,
        "scene_key": scene_key,
        "scene_start": scene_start,
        "scene_start_pos": scene_start_pos,
        "scene_prev_active": scene_prev_active,
        "scene_ent_before": scene_ent_before,
        "scene_buckets": scene_buckets,
        "track_place_clips": track_place_clips,
        "track_place_buckets": track_place_buckets,
        "track_char_clips": track_char_clips,
    }


def _memory_source_dependencies(
    norm: dict,
    layout: dict,
    index: int,
    plan: dict | None = None,
    scan_index: dict[str, Any] | None = None,
) -> list[tuple[int, str]]:
    """Return upstream `(source_box_index, dependency_kind)` pairs referenced by `index`."""
    boxes = norm["boxes"]
    box = boxes[index]
    deps: list[tuple[int, str]] = []
    seen: set[int] = set()

    def add_dep(src_idx: int | None, kind: str) -> None:
        if src_idx is None or src_idx == index or src_idx < 0 or src_idx >= len(boxes):
            return
        if boxes[src_idx].get("disabled"):
            return
        if src_idx in seen:
            return
        seen.add(src_idx)
        deps.append((src_idx, kind))

    if scan_index is None:
        scan_index = _build_scan_index(norm, layout)

    is_tracks = layout["is_tracks"]
    track_key = (box["track"] or "v1") if is_tracks else "legacy"
    group = layout["track_groups"].get(track_key, [])
    pos = layout["pos_in_track"][index]
    scene_key = scan_index["scene_key"][index]
    scene_start = scan_index["scene_start"][index]
    scene_pos = scan_index["scene_start_pos"][index]
    scene_prev_active = scan_index["scene_prev_active"][index]
    prev_active = layout["active_prev_same_scene"][index]

    mem = box["memory"]
    if mem == "scene":
        if scene_prev_active is not None:
            add_dep(scene_start, "memory")
            add_dep(scene_prev_active, "memory")
    elif mem == "scene_tail":
        if scene_prev_active is not None:
            add_dep(scene_prev_active, "memory")
    elif mem == "selected":
        for item in box["memories"]:
            add_dep(layout["index_by_id"].get(item["box"]), "memory")
        if box["cut"] and not box["new_scene"]:
            add_dep(prev_active, "memory")
    elif mem == "cast":
        sched = box.get("schedule")
        if norm["bible_entities"] and isinstance(sched, dict):
            scope = scan_index["track_scope"]
            index_by_id = layout["index_by_id"]
            played = layout["played"]
            for ent_id in sched.get("entities") or ():
                ent = norm["bible_entities"].get(ent_id)
                if ent is None or ent["kind"] != "character":
                    continue
                look_start = _look_scope.active_look_start(ent, (), index, position=index_by_id, scope=scope)
                valid_pins = [
                    pin
                    for pin in _look_scope.valid_entity_pins(
                        ent,
                        (),
                        index,
                        position=index_by_id,
                        scope=scope,
                        look_start=look_start,
                        played_frames_fn=lambda src: played[src],
                    )
                    if not boxes[pin[1]].get("disabled")
                ]
                if valid_pins:
                    best_pin = max(valid_pins)
                    add_dep(best_pin[1], "memory")
                else:
                    for p in range(pos):
                        cand = group[p]
                        if boxes[cand].get("disabled"):
                            continue
                        if not _look_scope.in_look_window(cand, index, look_start, scope=scope):
                            continue
                        c_sched = boxes[cand].get("schedule")
                        if isinstance(c_sched, dict) and ent_id in (c_sched.get("entities") or ()):
                            add_dep(cand, "memory")
                            break
            place_id = sched.get("place")
            if isinstance(place_id, str) and place_id:
                place_ent = norm["bible_entities"].get(place_id)
                place_start = (
                    _look_scope.active_look_start(place_ent, (), index, position=index_by_id, scope=scope)
                    if place_ent is not None
                    else None
                )
                pl_entry = scan_index["track_place_clips"].get(track_key, {}).get(place_id)
                if pl_entry is not None:
                    pl_sources, pl_positions, _ = pl_entry
                    hi = bisect.bisect_left(pl_positions, pos)
                    for k in range(hi - 1, -1, -1):
                        cand = pl_sources[k]
                        if _look_scope.in_look_window(cand, index, place_start, scope=scope):
                            add_dep(cand, "memory")
                            break
            if box["cut"] and not box["new_scene"]:
                add_dep(prev_active, "memory")
        elif scene_prev_active is not None:
            add_dep(scene_start, "memory")
            add_dep(scene_prev_active, "memory")
    elif mem == "framepack":
        by_id = norm["bible_entities"]
        index_by_id = layout["index_by_id"]
        starts = layout["starts"]
        pos_in_track = layout["pos_in_track"]
        effective_frames = scan_index["effective_frames"]
        mid_frames = scan_index["mid_frames"]
        box_entities = scan_index["box_entities"]
        mentioned_cache = scan_index["mentioned_images"]
        box_track = scan_index["box_track"]
        box_place = scan_index["box_place"]
        scope = scan_index["track_scope"]
        is_new_scene_cut = bool(box["cut"] and box["new_scene"])
        n = len(boxes)

        tier0: tuple[int, int] | None = None
        tier2: tuple[int, int] | None = None
        place_id: str | None = None
        place_look_start: int | None = None
        # Each active bucket: (entities, sources, b_hi, is_monotonic)
        active_buckets: list[tuple[frozenset[str], list[int], int, bool]] = []
        entities_in_active_place: set[str] | frozenset[str] = frozenset()

        if not is_new_scene_cut:
            if scene_prev_active is not None:
                tier0 = (scene_start, 0)
                prev_scene = scene_prev_active
                prev_played = effective_frames[prev_scene]
                if box["cut"]:
                    tier2 = (prev_scene, max(0, prev_played - 5))
                else:
                    pre_carry_end = prev_played - 39
                    if pre_carry_end >= GRID:
                        tier2 = (prev_scene, max(0, pre_carry_end - 5))

                entities_in_active_place = scan_index["scene_ent_before"][index]
                for b_ents, b_sources, b_positions, b_mono in scan_index["scene_buckets"].get(scene_key, ()):
                    if b_mono and b_positions is not None:
                        b_hi = bisect.bisect_left(b_positions, pos)
                        if b_hi > 0:
                            active_buckets.append((b_ents, b_sources, b_hi, True))
                    else:
                        active_buckets.append((b_ents, b_sources, len(b_sources), False))
        else:
            place_id = box_place[index]
            if place_id is not None:
                place_ent = by_id.get(place_id)
                place_look_start = (
                    _active_look_info(place_ent, index_by_id, index, scope=scope)[0]
                    if (place_ent and place_ent.get("looks"))
                    else None
                )
                pl_entry = scan_index["track_place_clips"].get(track_key, {}).get(place_id)
                if pl_entry is not None:
                    pl_sources, pl_positions, pl_starts = pl_entry
                    hi = bisect.bisect_left(pl_positions, pos)
                    if place_look_start is None:
                        lo = 0
                    elif not is_tracks:
                        lo = bisect.bisect_left(pl_sources, place_look_start, 0, hi)
                    elif 0 <= place_look_start < n:
                        lo = bisect.bisect_left(pl_starts, starts[place_look_start], 0, hi)
                    else:
                        lo = hi

                    if lo < hi and _look_scope.in_look_window(pl_sources[lo], index, place_look_start, scope=scope):
                        tier0 = (pl_sources[lo], 0)
                        active_place_ents = set(box_entities[tier0[0]])
                        for b_ents, b_sources, b_positions, b_mono in scan_index["track_place_buckets"].get(track_key, {}).get(place_id, ()):
                            b_hi = bisect.bisect_left(b_positions, pos) if (b_mono and b_positions is not None) else len(b_sources)
                            has_valid = False
                            for k in range(b_hi - 1, -1, -1):
                                src = b_sources[k]
                                if not b_mono and pos_in_track[src] >= pos:
                                    continue
                                if not _look_scope.in_look_window(src, index, place_look_start, scope=scope):
                                    if b_mono and place_look_start is not None:
                                        if not is_tracks and src < place_look_start:
                                            break
                                        if is_tracks and 0 <= place_look_start < n and starts[src] < starts[place_look_start]:
                                            break
                                    continue
                                if src == tier0[0]:
                                    continue
                                has_valid = True
                                break
                            if has_valid:
                                active_buckets.append((b_ents, b_sources, b_hi, b_mono))
                                active_place_ents.update(b_ents)
                        entities_in_active_place = active_place_ents

        target_entities = box_entities[index]
        unshown_target_entities = {
            eid
            for eid in target_entities
            if eid not in by_id or not _shown_by_picture(box, index_by_id, index, by_id[eid], scope=scope, mentioned_cache=mentioned_cache)
        }
        extra_unpinned: dict[int, dict[str, Any]] = {}
        if unshown_target_entities and by_id:
            char_clips_for_track = scan_index["track_char_clips"].get(track_key, {})
            for eid in sorted(unshown_target_entities):
                ent = by_id.get(eid)
                if not ent:
                    continue
                has_pins = bool(ent.get("pins"))
                if not has_pins and eid in entities_in_active_place:
                    continue
                look_start = (
                    _active_look_info(ent, index_by_id, index, scope=scope)[0]
                    if ent.get("looks")
                    else None
                )
                chosen_src_frame: tuple[int, int] | None = None
                if has_pins:
                    valid_pins = [
                        pin
                        for pin in _look_scope.valid_entity_pins(
                            ent,
                            (),
                            index,
                            position=index_by_id,
                            scope=scope,
                            look_start=look_start,
                            played_frames_fn=lambda src: effective_frames[src],
                        )
                        if not boxes[pin[1]].get("disabled")
                    ]
                    if valid_pins:
                        best_pin = max(valid_pins)
                        chosen_src_frame = (best_pin[1], best_pin[3])
                if chosen_src_frame is None and eid not in entities_in_active_place:
                    cl_entry = char_clips_for_track.get(eid)
                    if cl_entry is not None:
                        cl_sources, cl_positions = cl_entry
                        hi = bisect.bisect_left(cl_positions, pos)
                        for k in range(hi - 1, -1, -1):
                            src = cl_sources[k]
                            if not is_tracks:
                                if src >= index:
                                    continue
                                if look_start is not None and src < look_start:
                                    break
                            else:
                                if starts[src] >= starts[index]:
                                    continue
                                if look_start is not None and (not (0 <= look_start < n) or starts[src] < starts[look_start]):
                                    break
                            if _look_scope.in_look_window(src, index, look_start, scope=scope):
                                chosen_src_frame = (src, max(0, effective_frames[src] - 5))
                                break
                if chosen_src_frame is not None:
                    c_src, c_frame = chosen_src_frame
                    if c_src in extra_unpinned:
                        continue
                    in_base = False
                    if not is_new_scene_cut:
                        if scene_prev_active is not None:
                            same_track = True if not is_tracks else (box_track is not None and box_track[c_src] == track_key)
                            if same_track and scene_pos <= pos_in_track[c_src] < pos:
                                in_base = True
                    else:
                        if (
                            tier0 is not None
                            and c_src != tier0[0]
                            and box_place[c_src] == place_id
                            and (not is_tracks or (box_track is not None and box_track[c_src] == track_key))
                            and pos_in_track[c_src] < pos
                            and _look_scope.in_look_window(c_src, index, place_look_start, scope=scope)
                        ):
                            in_base = True
                    if not in_base:
                        extra_unpinned[c_src] = {
                            "source": c_src,
                            "frame": c_frame,
                            "entities": box_entities[c_src] | {eid},
                            "pinned": False,
                        }

        pinned_map: dict[tuple[int, int], dict[str, Any]] = {}
        overwritten_unpinned: set[int] = set()
        for item in box["memories"]:
            p_idx = index_by_id.get(item["box"])
            if p_idx is None or boxes[p_idx].get("disabled"):
                continue
            p_frame = item["frame"]
            if not is_tracks:
                if p_idx >= index:
                    continue
            else:
                if starts[p_idx] + p_frame >= starts[index]:
                    continue
            if 0 <= p_frame < effective_frames[p_idx]:
                pinned_map[(p_idx, p_frame)] = {
                    "source": p_idx,
                    "frame": p_frame,
                    "entities": box_entities[p_idx],
                    "pinned": True,
                }
                if p_frame == mid_frames[p_idx]:
                    overwritten_unpinned.add(p_idx)
                ex = extra_unpinned.get(p_idx)
                if ex is not None and ex["frame"] == p_frame:
                    del extra_unpinned[p_idx]

        covered_boxes: set[int] = set()
        covered_ent: set[str] = set()
        if tier0 is not None:
            covered_boxes.add(tier0[0])
            covered_ent.update(box_entities[tier0[0]])
        if tier2 is not None:
            if tier0 is not None and tier2[0] == tier0[0] and abs(tier2[1] - tier0[1]) < GRID:
                tier2 = None
            else:
                covered_boxes.add(tier2[0])
                covered_ent.update(box_entities[tier2[0]])

        pinned_candidates: list[dict[str, Any]] = []
        if pinned_map:
            for item in pinned_map.values():
                src = item["source"]
                if tier0 is not None and src == tier0[0] and abs(item["frame"] - tier0[1]) < GRID:
                    continue
                if tier2 is not None and src == tier2[0] and abs(item["frame"] - tier2[1]) < GRID:
                    continue
                pinned_candidates.append(item)
            if len(pinned_candidates) > 1:
                pinned_candidates.sort(key=lambda d: (*_look_scope.order_key(d["source"], scope), d["frame"]))

        extra_candidates: list[dict[str, Any]] = []
        if extra_unpinned:
            for item in extra_unpinned.values():
                src = item["source"]
                if src in covered_boxes:
                    continue
                extra_candidates.append(item)

        chosen_mid: list[tuple[int, int]] = []
        if active_buckets or pinned_candidates or extra_candidates:
            all_scene_ent = set(covered_ent)
            all_scene_ent.update(unshown_target_entities)
            all_scene_ent.update(entities_in_active_place)
            for cand in pinned_candidates:
                all_scene_ent.update(cand["entities"])
            for cand in extra_candidates:
                all_scene_ent.update(cand["entities"])
            all_scene_ent_count = len(all_scene_ent)
            secondary_pool = all_scene_ent - unshown_target_entities
            ent_denom = max(1.0, float(len(unshown_target_entities)) + 0.35 * float(len(secondary_pool)))
            covered = set(covered_ent)
            selected_sources: list[int] = []
            selected_pinned: set[int] = set()
            selected_extra: set[int] = set()
            excluded_bucket_sources = set(covered_boxes)
            if overwritten_unpinned:
                excluded_bucket_sources.update(overwritten_unpinned)
            rec_table = _FP_RECENCY_TABLE
            rec_table_len = len(rec_table)

            for _ in range(_FP_MAX_TIER1_LANDMARKS):
                best_score = -1e18
                best_src = -1
                best_kind: str | None = None
                best_payload: Any = None
                has_selected = bool(selected_sources)
                all_covered = len(covered) >= all_scene_ent_count

                # 1. Evaluate all remaining pinned candidates (sorted by order_key, frame)
                for p_i, cand in enumerate(pinned_candidates):
                    if p_i in selected_pinned:
                        continue
                    src = cand["source"]
                    if not has_selected:
                        nov = 0.5
                    else:
                        min_gap = 4
                        for s in selected_sources:
                            g = src - s
                            if g < 0:
                                g = -g
                            if g < min_gap:
                                min_gap = g
                                if min_gap == 0:
                                    break
                        nov = min_gap * 0.25
                    c_ents = cand["entities"]
                    if all_covered or not c_ents or c_ents.issubset(covered):
                        ent_gain = 0.0
                    else:
                        new_target = len((c_ents & unshown_target_entities) - covered)
                        new_secondary = len((c_ents - unshown_target_entities) - covered)
                        ent_gain = (float(new_target) + 0.35 * float(new_secondary)) / ent_denom
                    dist = index - src
                    if dist < 1:
                        dist = 1
                    rec = rec_table[dist] if dist < rec_table_len else (
                        _FP_RECENCY_FLOOR + (1.0 - _FP_RECENCY_FLOOR) * (2.0 ** (-(dist - 1.0) / _FP_RECENCY_HALF_LIFE))
                    )
                    score = _FP_NOVELTY_WEIGHT * nov + _FP_ENTITY_WEIGHT * ent_gain + _FP_RECENCY_WEIGHT * rec + _FP_PIN_BONUS
                    if score > best_score or (score == best_score and src > best_src):
                        best_score = score
                        best_src = src
                        best_kind = "pinned"
                        best_payload = p_i

                # 2. Evaluate all remaining extra unpinned candidates (cross-scene character fallback)
                for e_i, cand in enumerate(extra_candidates):
                    if e_i in selected_extra:
                        continue
                    src = cand["source"]
                    if not has_selected:
                        nov = 0.5
                    else:
                        min_gap = 4
                        for s in selected_sources:
                            g = src - s
                            if g < 0:
                                g = -g
                            if g < min_gap:
                                min_gap = g
                                if min_gap == 0:
                                    break
                        nov = min_gap * 0.25
                    c_ents = cand["entities"]
                    if all_covered or not c_ents or c_ents.issubset(covered):
                        ent_gain = 0.0
                    else:
                        new_target = len((c_ents & unshown_target_entities) - covered)
                        new_secondary = len((c_ents - unshown_target_entities) - covered)
                        ent_gain = (float(new_target) + 0.35 * float(new_secondary)) / ent_denom
                    dist = index - src
                    if dist < 1:
                        dist = 1
                    rec = rec_table[dist] if dist < rec_table_len else (
                        _FP_RECENCY_FLOOR + (1.0 - _FP_RECENCY_FLOOR) * (2.0 ** (-(dist - 1.0) / _FP_RECENCY_HALF_LIFE))
                    )
                    score = _FP_NOVELTY_WEIGHT * nov + _FP_ENTITY_WEIGHT * ent_gain + _FP_RECENCY_WEIGHT * rec
                    if score > best_score or (score == best_score and src > best_src):
                        best_score = score
                        best_src = src
                        best_kind = "extra"
                        best_payload = e_i

                # 3. Reverse-scan each entity-signature bucket
                for b_ents, b_sources, b_hi, b_mono in active_buckets:
                    if all_covered or not b_ents or b_ents.issubset(covered):
                        ent_term = 0.0
                    else:
                        new_target = len((b_ents & unshown_target_entities) - covered)
                        new_secondary = len((b_ents - unshown_target_entities) - covered)
                        ent_term = _FP_ENTITY_WEIGHT * ((float(new_target) + 0.35 * float(new_secondary)) / ent_denom)
                    max_base = _FP_NOVELTY_WEIGHT + ent_term
                    for k in range(b_hi - 1, -1, -1):
                        src = b_sources[k]
                        if src in excluded_bucket_sources:
                            continue
                        if not b_mono and pos_in_track[src] >= pos:
                            continue
                        if is_new_scene_cut and not _look_scope.in_look_window(src, index, place_look_start, scope=scope):
                            if b_mono and place_look_start is not None:
                                if not is_tracks and src < place_look_start:
                                    break
                                if is_tracks and 0 <= place_look_start < n and starts[src] < starts[place_look_start]:
                                    break
                            continue
                        dist = index - src
                        if dist < 1:
                            dist = 1
                        rec = rec_table[dist] if dist < rec_table_len else (
                            _FP_RECENCY_FLOOR + (1.0 - _FP_RECENCY_FLOOR) * (2.0 ** (-(dist - 1.0) / _FP_RECENCY_HALF_LIFE))
                        )
                        rec_term = _FP_RECENCY_WEIGHT * rec
                        if max_base + rec_term < best_score:
                            break
                        if not has_selected:
                            nov = 0.5
                        else:
                            min_gap = 4
                            for s in selected_sources:
                                g = src - s
                                if g < 0:
                                    g = -g
                                if g < min_gap:
                                    min_gap = g
                                    if min_gap == 0:
                                        break
                            nov = min_gap * 0.25
                        score = _FP_NOVELTY_WEIGHT * nov + ent_term + rec_term
                        if score > best_score or (score == best_score and src > best_src):
                            best_score = score
                            best_src = src
                            best_kind = "bucket"
                            best_payload = (src, b_ents)
                        if not has_selected or nov >= 1.0:
                            break

                if best_kind is None:
                    break
                if best_kind == "pinned":
                    selected_pinned.add(best_payload)
                    cand = pinned_candidates[best_payload]
                    chosen_mid.append((cand["source"], cand["frame"]))
                    selected_sources.append(cand["source"])
                    covered.update(cand["entities"])
                elif best_kind == "extra":
                    selected_extra.add(best_payload)
                    cand = extra_candidates[best_payload]
                    chosen_mid.append((cand["source"], cand["frame"]))
                    selected_sources.append(cand["source"])
                    covered.update(cand["entities"])
                else:
                    src, b_ents = best_payload
                    excluded_bucket_sources.add(src)
                    chosen_mid.append((src, mid_frames[src]))
                    selected_sources.append(src)
                    covered.update(b_ents)

            if len(chosen_mid) > 1:
                if scope is None:
                    chosen_mid.sort()
                else:
                    chosen_mid.sort(key=lambda item: (*_look_scope.order_key(item[0], scope), item[1]))

        if tier0 is not None:
            add_dep(tier0[0], "memory")
        for c_src, _ in chosen_mid:
            add_dep(c_src, "memory")
        if tier2 is not None:
            add_dep(tier2[0], "memory")

    if box["loop_to_start"] and layout["first_clip_idx"] is not None:
        add_dep(layout["first_clip_idx"], "loop")

    if isinstance(plan, dict):
        box_meta = plan.get("box_meta")
        meta = box_meta.get(box["id"]) if isinstance(box_meta, dict) else None
        if isinstance(meta, dict):
            for pre in meta.get("upstream_prerequisites") or ():
                if isinstance(pre, dict) and isinstance(pre.get("id"), str):
                    add_dep(layout["index_by_id"].get(pre["id"]), "memory")

    return deps


def _resolve_queued_and_statuses(
    norm: dict,
    layout: dict,
    *,
    plan: dict | None,
    steps: list[dict] | None,
    selected_keys: Any,
    box_statuses: dict[str, str] | None,
) -> tuple[set[str], dict[str, str]]:
    statuses: dict[str, str] = {}
    if isinstance(plan, dict) and isinstance(plan.get("box_meta"), dict):
        for box_id, meta in plan["box_meta"].items():
            if isinstance(meta, dict) and isinstance(meta.get("status"), str):
                statuses[box_id] = meta["status"]
    if isinstance(box_statuses, dict):
        for box_id, st in box_statuses.items():
            if isinstance(box_id, str) and isinstance(st, str):
                statuses[box_id] = st

    effective_steps = steps
    if effective_steps is None and isinstance(plan, dict):
        if selected_keys is not None and isinstance(plan.get("order"), list) and isinstance(plan.get("box_meta"), dict):
            from . import batch_plan
            resolved = batch_plan.resolve_steps(
                plan["order"],
                plan["box_meta"],
                plan.get("layers_meta") or [],
                plan.get("bridges_meta") or [],
                selected_keys,
            )
            effective_steps = resolved["steps"]
        elif isinstance(plan.get("steps"), list):
            effective_steps = plan["steps"]

    if effective_steps is not None:
        queued_ids = {
            str(step["id"])
            for step in effective_steps
            if isinstance(step, dict) and step.get("kind") == "box" and isinstance(step.get("id"), str)
        }
    else:
        queued_ids = {
            norm["boxes"][i]["id"]
            for i in layout["render_order"]
            if not _is_excluded(norm["boxes"][i])
        }

    for b in norm["boxes"]:
        statuses.setdefault(b["id"], "pending" if b["id"] in queued_ids else "done")

    return queued_ids, statuses


def _drop_conflict_warning(norm: dict, layout: dict, source_idx: int, after_idx: int, context: int) -> dict | None:
    boxes = norm["boxes"]
    source_box = boxes[source_idx]
    if source_box["imported"] or not source_box["exact"]:
        return None
    fresh = layout["fresh"][source_idx]
    dropped = _generated_frames(source_box["frames"], fresh) - source_box["frames"]
    if dropped <= 0:
        return None
    has_trim_out = source_box["trim_out"] is not None and source_box["trim_out"] < layout["played"][source_idx]
    if has_trim_out or source_box["patches_count"] > 0:
        return None
    low, high = _frame_limits(fresh, context, norm["max_frames"])
    above = _generated_frames(source_box["frames"], fresh)
    lengths = " or ".join(str(val) for val in (above - GRID, above) if low <= val <= high)
    after_box = boxes[after_idx]
    return {
        "id": f"timing_grid_conflict:drop:{source_box['id']}->{after_box['id']}",
        "kind": "timing_grid_conflict",
        "severity": "error",
        "box_id": after_box["id"],
        "box_number": after_box["number"],
        "prev_box_id": source_box["id"],
        "prev_box_number": source_box["number"],
        "title": "Off-grid dropped frames block continuation",
        "message": (
            f"Clip {source_box['number']} drops {dropped} generated frames ({source_box['frames']}f exact), "
            f"so continuing Clip {after_box['number']} will fail on render."
        ),
        "suggestion": (
            f"Make Clip {after_box['number']} a Cut, or snap Clip {source_box['number']} onto the H3 grid "
            f"({lengths} frames)."
        ),
        "auto_fixable": False,
        "fix_action": None,
        "fix_target": None,
        "details": {
            "conflict_type": "drop_conflict",
            "dropped_frames": dropped,
            "grid_lengths": lengths,
            "context_frames": context,
        },
    }


def _carry_conflict_warning(norm: dict, layout: dict, prev_idx: int, cont_idx: int, context: int) -> dict | None:
    boxes = norm["boxes"]
    if layout["fresh"][cont_idx]:
        return None
    prev_box = boxes[prev_idx]
    has_left_trim = prev_box["trim_in"] > 0
    has_freeze = prev_box["freeze"] is not None
    if not layout["fresh"][prev_idx] and not has_freeze and not has_left_trim:
        return None
    played_vis = layout["visible"][prev_idx]
    if played_vis >= context:
        return None
    cont_box = boxes[cont_idx]
    return {
        "id": f"timing_grid_conflict:carry:{prev_box['id']}->{cont_box['id']}",
        "kind": "timing_grid_conflict",
        "severity": "error",
        "box_id": cont_box["id"],
        "box_number": cont_box["number"],
        "prev_box_id": prev_box["id"],
        "prev_box_number": prev_box["number"],
        "title": "Preceding clip shorter than carried context",
        "message": (
            f"Clip {cont_box['number']} continues Clip {prev_box['number']}, which plays {played_vis} visible frames "
            f"(fewer than the {context} context frames H3 carries)."
        ),
        "suggestion": (
            f"Make Clip {cont_box['number']} a Cut, or lengthen Clip {prev_box['number']} to at least {context} frames."
        ),
        "auto_fixable": False,
        "fix_action": None,
        "fix_target": None,
        "details": {
            "conflict_type": "carry_conflict",
            "visible_frames": played_vis,
            "context_frames": context,
        },
    }


def run_continuity_preflight(
    timeline: Any,
    *,
    plan: dict | None = None,
    steps: list[dict] | None = None,
    selected_keys: Any = None,
    context_frames: int | None = None,
    box_statuses: dict[str, str] | None = None,
) -> dict:
    """Scan the planned batch and upstream sequence dependencies in < 5 ms (zero GPU)."""
    t0 = time.perf_counter()
    norm = normalize_preflight_timeline(timeline, context_frames=context_frames)
    context = norm["context_frames"]
    boxes = norm["boxes"]
    layout = _build_layout(norm)
    queued_ids, statuses = _resolve_queued_and_statuses(
        norm,
        layout,
        plan=plan,
        steps=steps,
        selected_keys=selected_keys,
        box_statuses=box_statuses,
    )

    warnings: list[dict] = []
    seen_warning_ids: set[str] = set()

    def push(warning: dict | None) -> None:
        if warning is None or warning["id"] in seen_warning_ids:
            return
        seen_warning_ids.add(warning["id"])
        warnings.append(warning)

    subjects_by_idx = [extract_clip_subjects(norm, i) for i in range(len(boxes))]
    has_disabled_box = any(b.get("disabled") for b in boxes)
    has_unqueued_blocking = any(
        not b.get("disabled")
        and b["id"] not in queued_ids
        and statuses.get(b["id"], "done") in ("pending", "outdated")
        for b in boxes
    )
    scan_index: dict[str, Any] | None = None

    # Walk each track in chronological order to track active scene place & on-set cast/subjects.
    for group in layout["track_groups"].values():
        active_place: str | None = None
        scene_on_set: dict[str, str] = {}

        for pos, idx in enumerate(group):
            box = boxes[idx]
            if box.get("disabled"):
                if box["cut"] and box["new_scene"]:
                    active_place = None
                    scene_on_set = {}
                continue
            prev_any = layout["prev_any"][idx]
            prev_active = layout["active_prev_same_scene"][idx]
            prev_adj = layout["prev_adj"][idx]
            next_adj = layout["next_adj"][idx]
            fresh = layout["fresh"][idx]
            is_new_scene = prev_active is None or (box["cut"] and box["new_scene"])
            join = "start" if pos == 0 else ("new_scene" if (box["cut"] and box["new_scene"]) else ("cut" if box["cut"] else "continue"))

            if is_new_scene:
                active_place = None
                scene_on_set = {}
            elif prev_active is not None and has_exit_cue(boxes[prev_active]):
                # Characters absent from `prev_active` or exiting in `prev_active` leave the active scene roster.
                prev_keys = {s["key"] for s in subjects_by_idx[prev_active]}
                scene_on_set = {k: v for k, v in scene_on_set.items() if k in prev_keys}

            curr_sched = box.get("schedule")
            curr_place = curr_sched.get("place") if isinstance(curr_sched, dict) else None
            curr_subjects = subjects_by_idx[idx]
            curr_subject_map = {s["key"]: s["label"] for s in curr_subjects}

            is_queued = box["id"] in queued_ids and not _is_excluded(box)

            if is_queued:
                # --- Rule 4: H3 Timing / Carry Grid Conflicts ---
                if layout["is_tracks"] and not box["cut"] and prev_adj is None:
                    push({
                        "id": f"timing_grid_conflict:orphan_continue:{box['id']}",
                        "kind": "timing_grid_conflict",
                        "severity": "error",
                        "box_id": box["id"],
                        "box_number": box["number"],
                        "prev_box_id": boxes[prev_any]["id"] if prev_any is not None else None,
                        "prev_box_number": boxes[prev_any]["number"] if prev_any is not None else None,
                        "title": "Continue clip has a gap before it on track",
                        "message": (
                            f"Clip {box['number']} is set to Continue without an adjacent preceding clip on its track."
                        ),
                        "suggestion": f"Switch Clip {box['number']} to Cut or New scene, or close the track gap.",
                        "auto_fixable": False,
                        "fix_action": None,
                        "fix_target": None,
                        "details": {"conflict_type": "orphan_continue", "context_frames": context},
                    })

                if prev_adj is not None and not fresh:
                    push(_drop_conflict_warning(norm, layout, prev_adj, idx, context))
                    push(_carry_conflict_warning(norm, layout, prev_adj, idx, context))
                if next_adj is not None and not layout["fresh"][next_adj]:
                    push(_drop_conflict_warning(norm, layout, idx, next_adj, context))
                    push(_carry_conflict_warning(norm, layout, idx, next_adj, context))

                if not box["imported"]:
                    _, max_allowed = _frame_limits(fresh, context, norm["max_frames"])
                    if layout["played"][idx] > max_allowed:
                        push({
                            "id": f"timing_grid_conflict:max_frames:{box['id']}",
                            "kind": "timing_grid_conflict",
                            "severity": "error",
                            "box_id": box["id"],
                            "box_number": box["number"],
                            "prev_box_id": boxes[prev_adj]["id"] if prev_adj is not None else None,
                            "prev_box_number": boxes[prev_adj]["number"] if prev_adj is not None else None,
                            "title": "Clip exceeds H3 maximum frame budget",
                            "message": (
                                f"Clip {box['number']} plays {layout['played'][idx]} frames, exceeding the "
                                f"{max_allowed}-frame H3 limit"
                                + ("" if fresh else f" ({norm['max_frames']} max minus {context} carried)")
                                + "."
                            ),
                            "suggestion": f"Shorten Clip {box['number']} to at most {max_allowed} frames or split the shot.",
                            "auto_fixable": False,
                            "fix_action": None,
                            "fix_target": None,
                            "details": {
                                "conflict_type": "max_frames_exceeded",
                                "played_frames": layout["played"][idx],
                                "max_allowed": max_allowed,
                                "context_frames": context,
                            },
                        })

                # --- Rule 3: Unrendered / Outdated Upstream Continuation or Memory Prerequisite ---
                seen_upstream_for_box: set[str] = set()
                if not fresh and prev_adj is not None:
                    chain_cursor: int | None = prev_adj
                    while chain_cursor is not None:
                        up_box = boxes[chain_cursor]
                        if up_box["id"] in queued_ids:
                            break
                        up_status = statuses.get(up_box["id"], "done")
                        if up_box.get("disabled"):
                            seen_upstream_for_box.add(up_box["id"])
                            is_pending = up_status == "pending"
                            push({
                                "id": f"upstream_prerequisite_missing:disabled_continuation:{box['id']}<-{up_box['id']}",
                                "kind": "upstream_prerequisite_missing",
                                "severity": "error" if is_pending else "warning",
                                "box_id": box["id"],
                                "box_number": box["number"],
                                "prev_box_id": up_box["id"],
                                "prev_box_number": up_box["number"],
                                "title": "Disabled upstream continuation clip",
                                "message": (
                                    f"Clip {box['number']} continues from Clip {up_box['number']}, which is muted (disabled)."
                                ),
                                "suggestion": (
                                    f"Switch Clip {box['number']} to a Cut or unmute Clip {up_box['number']}."
                                ),
                                "auto_fixable": False,
                                "fix_action": None,
                                "fix_target": None,
                                "details": {
                                    "dependency_kind": "continuation",
                                    "disabled_box_id": up_box["id"],
                                    "disabled_box_number": up_box["number"],
                                    "upstream_status": up_status,
                                },
                            })
                        elif up_status in ("pending", "outdated") and up_box["id"] not in queued_ids:
                            seen_upstream_for_box.add(up_box["id"])
                            can_include = not _is_excluded(up_box)
                            is_pending = up_status == "pending"
                            push({
                                "id": f"upstream_prerequisite_missing:{box['id']}<-{up_box['id']}",
                                "kind": "upstream_prerequisite_missing",
                                "severity": "error" if is_pending else "warning",
                                "box_id": box["id"],
                                "box_number": box["number"],
                                "prev_box_id": up_box["id"],
                                "prev_box_number": up_box["number"],
                                "title": (
                                    "Unrendered upstream continuation clip"
                                    if is_pending
                                    else "Outdated upstream continuation clip skipped"
                                ),
                                "message": (
                                    f"Clip {box['number']} continues from Clip {up_box['number']}, which is "
                                    f"{'unrendered' if is_pending else 'outdated'} and not included in this batch."
                                ),
                                "suggestion": (
                                    f"Include Clip {up_box['number']} in this batch before rendering Clip {box['number']}."
                                ),
                                "auto_fixable": can_include,
                                "fix_action": "include_upstream_box" if can_include else None,
                                "fix_target": {
                                    "box_id": up_box["id"],
                                    "box_number": up_box["number"],
                                    "key": f"box:{up_box['id']}",
                                    "dependency_kind": "continuation",
                                    "upstream_status": up_status,
                                },
                            })
                        if layout["fresh"][chain_cursor]:
                            break
                        chain_cursor = layout["prev_adj"][chain_cursor]

                # Flag disabled `loop_to_start` anchor clip (runtime requires raw first_clip_index).
                first_idx = layout["first_clip_idx"]
                if box["loop_to_start"] and first_idx is not None and first_idx != idx:
                    loop_box = boxes[first_idx]
                    if (
                        loop_box.get("disabled")
                        and loop_box["id"] not in queued_ids
                        and loop_box["id"] not in seen_upstream_for_box
                    ):
                        seen_upstream_for_box.add(loop_box["id"])
                        up_status = statuses.get(loop_box["id"], "done")
                        is_pending = up_status == "pending"
                        push({
                            "id": f"upstream_prerequisite_missing:disabled_loop:{box['id']}<-{loop_box['id']}",
                            "kind": "upstream_prerequisite_missing",
                            "severity": "error" if is_pending else "warning",
                            "box_id": box["id"],
                            "box_number": box["number"],
                            "prev_box_id": loop_box["id"],
                            "prev_box_number": loop_box["number"],
                            "title": "Disabled loop-to-start anchor clip",
                            "message": (
                                f"Clip {box['number']} loops back to Clip {loop_box['number']}, which is muted (disabled)."
                            ),
                            "suggestion": (
                                f"Turn off Loop to start on Clip {box['number']} or unmute Clip {loop_box['number']}."
                            ),
                            "auto_fixable": False,
                            "fix_action": None,
                            "fix_target": None,
                            "details": {
                                "dependency_kind": "loop",
                                "disabled_box_id": loop_box["id"],
                                "disabled_box_number": loop_box["number"],
                                "upstream_status": up_status,
                            },
                        })

                # Warn (non-blocking) when an active clip explicitly pins a disabled clip.
                if has_disabled_box:
                    if box["memory"] in ("selected", "framepack"):
                        for item in box["memories"]:
                            pin_idx = layout["index_by_id"].get(item["box"])
                            if pin_idx is None or not boxes[pin_idx].get("disabled"):
                                continue
                            pin_box = boxes[pin_idx]
                            push({
                                "id": f"upstream_prerequisite_missing:disabled_pin:{box['id']}<-{pin_box['id']}",
                                "kind": "upstream_prerequisite_missing",
                                "severity": "warning",
                                "box_id": box["id"],
                                "box_number": box["number"],
                                "prev_box_id": pin_box["id"],
                                "prev_box_number": pin_box["number"],
                                "title": "Pinned visual memory clip is muted",
                                "message": (
                                    f"Clip {box['number']} explicitly pins Clip {pin_box['number']} for visual memory, "
                                    f"but Clip {pin_box['number']} is muted (disabled) and will be skipped."
                                ),
                                "suggestion": (
                                    f"Unmute Clip {pin_box['number']} to restore this pin, or remove the pin from Clip {box['number']}."
                                ),
                                "auto_fixable": False,
                                "fix_action": None,
                                "fix_target": None,
                                "details": {
                                    "dependency_kind": "disabled_pin",
                                    "pin_source": "box_memories",
                                    "disabled_box_id": pin_box["id"],
                                    "disabled_box_number": pin_box["number"],
                                },
                            })
                    if box["memory"] in ("cast", "framepack") and norm["bible_entities"]:
                        if scan_index is None:
                            scan_index = _build_scan_index(norm, layout)
                        pin_entity_ids: list[str] = []
                        if box["memory"] == "cast":
                            if isinstance(curr_sched, dict):
                                pin_entity_ids.extend(curr_sched.get("entities") or ())
                                if not box["new_scene"] and curr_sched.get("place"):
                                    pin_entity_ids.append(curr_sched["place"])
                        else:
                            pin_entity_ids.extend(sorted(scan_index["box_entities"][idx]))
                        if pin_entity_ids:
                            pin_scope = scan_index["track_scope"]
                            pin_index_by_id = layout["index_by_id"]
                            pin_played = (
                                scan_index["effective_frames"]
                                if box["memory"] == "framepack"
                                else layout["played"]
                            )
                            pin_mentioned = scan_index["mentioned_images"]
                            for ent_id in dict.fromkeys(pin_entity_ids):
                                ent = norm["bible_entities"].get(ent_id)
                                if (
                                    ent is None
                                    or not ent.get("pins")
                                    or _shown_by_picture(
                                        box,
                                        pin_index_by_id,
                                        idx,
                                        ent,
                                        scope=pin_scope,
                                        mentioned_cache=pin_mentioned,
                                    )
                                ):
                                    continue
                                look_start = _look_scope.active_look_start(
                                    ent, (), idx, position=pin_index_by_id, scope=pin_scope
                                )
                                all_valid_pins = _look_scope.valid_entity_pins(
                                    ent,
                                    (),
                                    idx,
                                    position=pin_index_by_id,
                                    scope=pin_scope,
                                    look_start=look_start,
                                    played_frames_fn=lambda src: pin_played[src],
                                )
                                if not all_valid_pins:
                                    continue
                                winning_pin = max(all_valid_pins)
                                pin_idx = winning_pin[1]
                                if not boxes[pin_idx].get("disabled"):
                                    continue
                                pin_box = boxes[pin_idx]
                                push({
                                    "id": f"upstream_prerequisite_missing:disabled_entity_pin:{box['id']}<-{pin_box['id']}:{ent_id}",
                                    "kind": "upstream_prerequisite_missing",
                                    "severity": "warning",
                                    "box_id": box["id"],
                                    "box_number": box["number"],
                                    "prev_box_id": pin_box["id"],
                                    "prev_box_number": pin_box["number"],
                                    "title": "Pinned Story bible clip is muted",
                                    "message": (
                                        f"Clip {box['number']} references {ent['name']}, whose Story bible pin targets "
                                        f"muted (disabled) Clip {pin_box['number']} and will be skipped."
                                    ),
                                    "suggestion": (
                                        f"Unmute Clip {pin_box['number']} to restore the pin for {ent['name']}, "
                                        f"or update the Story bible pin."
                                    ),
                                    "auto_fixable": False,
                                    "fix_action": None,
                                    "fix_target": None,
                                    "details": {
                                        "dependency_kind": "disabled_pin",
                                        "pin_source": "story_bible",
                                        "entity_id": ent_id,
                                        "entity_name": ent["name"],
                                        "disabled_box_id": pin_box["id"],
                                        "disabled_box_number": pin_box["number"],
                                    },
                                })

                if has_unqueued_blocking:
                    if scan_index is None:
                        scan_index = _build_scan_index(norm, layout)
                    for src_idx, dep_kind in _memory_source_dependencies(norm, layout, idx, plan, scan_index):
                        up_box = boxes[src_idx]
                        if up_box["id"] in seen_upstream_for_box:
                            continue
                        up_status = statuses.get(up_box["id"], "done")
                        if up_status in ("pending", "outdated") and up_box["id"] not in queued_ids:
                            seen_upstream_for_box.add(up_box["id"])
                            can_include = not _is_excluded(up_box)
                            is_pending = up_status == "pending"
                            dep_label = "loop-to-start anchor" if dep_kind == "loop" else "visual memory source"
                            push({
                                "id": f"upstream_prerequisite_missing:{box['id']}<-{up_box['id']}",
                                "kind": "upstream_prerequisite_missing",
                                "severity": "error" if is_pending else "warning",
                                "box_id": box["id"],
                                "box_number": box["number"],
                                "prev_box_id": up_box["id"],
                                "prev_box_number": up_box["number"],
                                "title": (
                                    f"Unrendered upstream {dep_label}"
                                    if is_pending
                                    else f"Outdated upstream {dep_label} skipped"
                                ),
                                "message": (
                                    f"Clip {box['number']} references Clip {up_box['number']} ({dep_label}), which is "
                                    f"{'unrendered' if is_pending else 'outdated'} and not included in this batch."
                                ),
                                "suggestion": (
                                    f"Include Clip {up_box['number']} in this batch so Clip {box['number']} uses current frames."
                                ),
                                "auto_fixable": can_include,
                                "fix_action": "include_upstream_box" if can_include else None,
                                "fix_target": {
                                    "box_id": up_box["id"],
                                    "box_number": up_box["number"],
                                    "key": f"box:{up_box['id']}",
                                    "dependency_kind": dep_kind,
                                    "upstream_status": up_status,
                                },
                            })

                # --- Rule 1: Disconnected Same-Scene Cut (cut: true, new_scene: false, memory: 'off') ---
                if prev_active is not None and box["cut"] and not box["new_scene"] and box["memory"] == "off":
                    prev_box = boxes[prev_active]
                    carried_place = active_place if not curr_place else curr_place
                    target_mem = "cast" if _has_cast_binding(box, carried_place) else "scene"
                    push({
                        "id": f"disconnected_same_scene_cut:{box['id']}",
                        "kind": "disconnected_same_scene_cut",
                        "severity": "warning",
                        "box_id": box["id"],
                        "box_number": box["number"],
                        "prev_box_id": prev_box["id"],
                        "prev_box_number": prev_box["number"],
                        "title": "Disconnected same-scene cut (Visual Memory is Off)",
                        "message": (
                            f"Clip {box['number']} cuts within the same scene as Clip {prev_box['number']} with "
                            f"Visual Memory set to Off, causing H3 to forget the room and on-set characters."
                        ),
                        "suggestion": (
                            f"Upgrade Clip {box['number']} Visual Memory from Off to "
                            f"{'Cast' if target_mem == 'cast' else 'Scene'}."
                        ),
                        "auto_fixable": True,
                        "fix_action": "upgrade_memory",
                        "fix_target": {
                            "box_id": box["id"],
                            "box_number": box["number"],
                            "field": "memory",
                            "from": "off",
                            "to": target_mem,
                        },
                    })

                # --- Rule 2: Same-Scene Place / Cast Drop or Unannounced Subject Pop-In ---
                if prev_active is not None and not is_new_scene:
                    prev_box = boxes[prev_active]
                    # 2A & 2B: schedule.place vanished or jumped without new_scene
                    if active_place and not curr_place:
                        place_ent = norm["bible_entities"].get(active_place)
                        place_name = place_ent["name"] if place_ent else active_place
                        push({
                            "id": f"same_scene_place_drop:{box['id']}",
                            "kind": "same_scene_place_drop",
                            "severity": "warning",
                            "box_id": box["id"],
                            "box_number": box["number"],
                            "prev_box_id": prev_box["id"],
                            "prev_box_number": prev_box["number"],
                            "title": "Same-scene location dropped from schedule",
                            "message": (
                                f"Clip {box['number']} stays in the same scene as Clip {prev_box['number']} "
                                f"({place_name}), but schedule.place is unset."
                            ),
                            "suggestion": f"Carry schedule.place ({place_name}) onto Clip {box['number']}.",
                            "auto_fixable": True,
                            "fix_action": "carry_schedule_place",
                            "fix_target": {
                                "box_id": box["id"],
                                "box_number": box["number"],
                                "field": "schedule.place",
                                "from": None,
                                "to": active_place,
                                "place_name": place_name,
                            },
                        })
                    elif active_place and curr_place and curr_place != active_place and not box["plate_changes"]:
                        from_ent = norm["bible_entities"].get(active_place)
                        to_ent = norm["bible_entities"].get(curr_place)
                        from_name = from_ent["name"] if from_ent else active_place
                        to_name = to_ent["name"] if to_ent else curr_place
                        push({
                            "id": f"same_scene_place_jump:{box['id']}",
                            "kind": "same_scene_place_jump",
                            "severity": "warning",
                            "box_id": box["id"],
                            "box_number": box["number"],
                            "prev_box_id": prev_box["id"],
                            "prev_box_number": prev_box["number"],
                            "title": "Location jumped without New scene",
                            "message": (
                                f"Clip {box['number']} changes schedule.place from {from_name} to {to_name} "
                                f"while join is '{join}' (not New scene)."
                            ),
                            "suggestion": (
                                f"Mark Clip {box['number']} as New scene, or keep schedule.place at {from_name}."
                            ),
                            "auto_fixable": False,
                            "fix_action": None,
                            "fix_target": None,
                            "details": {
                                "from_place": active_place,
                                "from_place_name": from_name,
                                "to_place": curr_place,
                                "to_place_name": to_name,
                                "join": join,
                            },
                        })

                    # 2C: Unannounced Subject Pop-In ("person showing from nowhere")
                    prev_subjects = subjects_by_idx[prev_active]
                    prev_subject_keys = {s["key"] for s in prev_subjects}
                    baseline_keys = prev_subject_keys if join == "continue" else (prev_subject_keys | set(scene_on_set.keys()))
                    if curr_subjects and (prev_subjects or scene_on_set):
                        pop_ins = [s for s in curr_subjects if s["key"] not in baseline_keys]
                        if pop_ins and not has_entrance_or_reveal_cue(box):
                            names = ", ".join(s["label"] for s in pop_ins)
                            push({
                                "id": f"unannounced_subject_pop_in:{box['id']}",
                                "kind": "unannounced_subject_pop_in",
                                "severity": "warning",
                                "box_id": box["id"],
                                "box_number": box["number"],
                                "prev_box_id": prev_box["id"],
                                "prev_box_number": prev_box["number"],
                                "title": "Unannounced character / subject pop-in",
                                "message": (
                                    f"{names} appears in Clip {box['number']} ({join} from Clip {prev_box['number']}) "
                                    f"without being on-set in Clip {prev_box['number']} and without an entrance or camera-reveal cue."
                                ),
                                "suggestion": (
                                    f"Add an entrance or camera-reveal verb in Clip {box['number']}, "
                                    f"include {names} in Clip {prev_box['number']}, or mark Clip {box['number']} as New scene."
                                ),
                                "auto_fixable": False,
                                "fix_action": None,
                                "fix_target": None,
                                "details": {
                                    "subjects": [s["label"] for s in pop_ins],
                                    "subject_keys": [s["key"] for s in pop_ins],
                                    "join": join,
                                },
                            })

                    # 2D: Same-Scene Cast Drop (continuing clip or dropped schedule loses on-set character without exit/close-up)
                    if prev_subjects:
                        dropped_all_schedule = (
                            isinstance(prev_box.get("schedule"), dict)
                            and bool(prev_box["schedule"].get("entities"))
                            and box.get("schedule") is None
                            and not curr_subjects
                        )
                        if join == "continue" or dropped_all_schedule:
                            dropped = [s for s in prev_subjects if s["key"] not in curr_subject_map]
                            if dropped and not has_exit_cue(prev_box) and not has_exit_cue(box) and not has_isolation_framing_cue(box):
                                names = ", ".join(s["label"] for s in dropped)
                                push({
                                    "id": f"same_scene_cast_drop:{box['id']}",
                                    "kind": "same_scene_cast_drop",
                                    "severity": "warning",
                                    "box_id": box["id"],
                                    "box_number": box["number"],
                                    "prev_box_id": prev_box["id"],
                                    "prev_box_number": prev_box["number"],
                                    "title": "On-set character dropped across continuous join",
                                    "message": (
                                        f"{names} was on-set in Clip {prev_box['number']} but vanishes from "
                                        f"Clip {box['number']} ({join}) without an exit or close-up framing cue."
                                    ),
                                    "suggestion": (
                                        f"Keep {names} scheduled in Clip {box['number']}, add an exit or close-up cue, "
                                        f"or switch Clip {box['number']} to a Cut."
                                    ),
                                    "auto_fixable": False,
                                    "fix_action": None,
                                    "fix_target": None,
                                    "details": {
                                        "subjects": [s["label"] for s in dropped],
                                        "subject_keys": [s["key"] for s in dropped],
                                        "join": join,
                                    },
                                })

            # Advance scene state along track
            if curr_place:
                active_place = curr_place
            if has_exit_cue(box):
                scene_on_set = dict(curr_subject_map)
            else:
                scene_on_set.update(curr_subject_map)

    render_rank = {boxes[i]["id"]: pos for pos, i in enumerate(layout["render_order"])}
    warnings.sort(
        key=lambda w: (
            render_rank.get(w["box_id"], 999999),
            _RULE_ORDER.get(w["kind"], 99),
            w["id"],
        )
    )

    by_kind: dict[str, int] = {}
    error_count = 0
    warning_count = 0
    auto_fixable_count = 0
    for w in warnings:
        by_kind[w["kind"]] = by_kind.get(w["kind"], 0) + 1
        if w["severity"] == "error":
            error_count += 1
        else:
            warning_count += 1
        if w["auto_fixable"]:
            auto_fixable_count += 1

    queued_ordered = [
        boxes[i]["id"]
        for i in layout["render_order"]
        if boxes[i]["id"] in queued_ids and not _is_excluded(boxes[i])
    ]
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    return {
        "ok": True,
        "clean": len(warnings) == 0,
        "elapsed_ms": elapsed_ms,
        "context_frames": context,
        "queued_box_ids": queued_ordered,
        "warnings": warnings,
        "summary": {
            "total": len(warnings),
            "error_count": error_count,
            "warning_count": warning_count,
            "auto_fixable_count": auto_fixable_count,
            "manual_count": len(warnings) - auto_fixable_count,
            "queued_box_count": len(queued_ordered),
            "clean": len(warnings) == 0,
            "by_kind": by_kind,
        },
    }


def _set_box_memory(timeline: Any, index: int, value: str) -> None:
    if isinstance(timeline, dict):
        timeline["boxes"][index]["memory"] = value
    else:
        timeline.boxes[index].memory = value


def _set_box_place(timeline: Any, index: int, place_id: str | None, restore_none: bool = False) -> None:
    if isinstance(timeline, dict):
        box = timeline["boxes"][index]
        if restore_none:
            box.pop("schedule", None)
            return
        sched = box.get("schedule")
        if not isinstance(sched, dict):
            box["schedule"] = {"entities": [], "place": place_id}
        else:
            if not isinstance(sched.get("entities"), list):
                sched["entities"] = []
            sched["place"] = place_id
    else:
        while len(timeline.story) <= index:
            timeline.story.append({"schedule": None, "source": None, "cast": {}})
        entry = timeline.story[index]
        if restore_none:
            entry["schedule"] = None
            return
        sched = entry.get("schedule")
        if not isinstance(sched, dict):
            entry["schedule"] = {"entities": [], "place": place_id}
        else:
            if not isinstance(sched.get("entities"), list):
                sched["entities"] = []
            sched["place"] = place_id


def apply_continuity_auto_fixes(
    timeline: Any,
    *,
    plan: dict | None = None,
    steps: list[dict] | None = None,
    selected_keys: Any = None,
    context_frames: int | None = None,
    box_statuses: dict[str, str] | None = None,
    include_upstream: bool = True,
    mutate_timeline: bool = True,
) -> dict:
    """Apply safe 1-click continuity fixes in-place and return an undo-capable receipt."""
    initial = run_continuity_preflight(
        timeline,
        plan=plan,
        steps=steps,
        selected_keys=selected_keys,
        context_frames=context_frames,
        box_statuses=box_statuses,
    )
    norm = normalize_preflight_timeline(timeline, context_frames=context_frames)
    index_by_id = {b["id"]: i for i, b in enumerate(norm["boxes"])}

    next_selected: list[str] = list(selected_keys) if selected_keys is not None else []
    selected_set = set(next_selected)

    applied: list[dict] = []
    rollbacks: list[ Any ] = []
    timeline_mutated = False

    # Pass 1 & 2: Carry missing schedule.place and upgrade disconnected same-scene cuts.
    carried_places_by_id: dict[str, str] = {}
    if mutate_timeline:
        for w in initial["warnings"]:
            if w["kind"] != "same_scene_place_drop" or not w["auto_fixable"]:
                continue
            target = w["fix_target"]
            idx = index_by_id.get(target["box_id"])
            if idx is None:
                continue
            box_norm = norm["boxes"][idx]
            had_schedule = box_norm["schedule"] is not None
            prev_place = box_norm["schedule"]["place"] if had_schedule else None
            new_place = target["to"]
            _set_box_place(timeline, idx, new_place)
            carried_places_by_id[target["box_id"]] = new_place
            timeline_mutated = True
            rollbacks.append(("place", idx, prev_place, not had_schedule))
            applied.append({
                "kind": "same_scene_place_drop",
                "box_id": target["box_id"],
                "box_number": target["box_number"],
                "field": "schedule.place",
                "from": prev_place,
                "to": new_place,
                "summary": f"Carried schedule.place '{target.get('place_name') or new_place}' onto Clip {target['box_number']}",
            })

        for w in initial["warnings"]:
            if w["kind"] != "disconnected_same_scene_cut" or not w["auto_fixable"]:
                continue
            target = w["fix_target"]
            idx = index_by_id.get(target["box_id"])
            if idx is None:
                continue
            box_norm = norm["boxes"][idx]
            prev_mem = box_norm["memory"]
            new_mem = "cast" if _has_cast_binding(box_norm, carried_places_by_id.get(target["box_id"])) else target["to"]
            if prev_mem == new_mem:
                continue
            _set_box_memory(timeline, idx, new_mem)
            timeline_mutated = True
            rollbacks.append(("memory", idx, prev_mem, False))
            applied.append({
                "kind": "disconnected_same_scene_cut",
                "box_id": target["box_id"],
                "box_number": target["box_number"],
                "field": "memory",
                "from": prev_mem,
                "to": new_mem,
                "summary": f"Upgraded Clip {target['box_number']} Visual Memory from Off to {'Cast' if new_mem == 'cast' else 'Scene'}",
            })

    # Pass 3: Optionally expand batch selection to include missing/outdated upstream prerequisites (transitively).
    added_keys: list[str] = []
    sim_steps = list(steps) if isinstance(steps, list) else None
    if include_upstream:
        for _ in range(len(norm["boxes"]) + 1):
            interim = run_continuity_preflight(
                timeline,
                plan=plan,
                steps=sim_steps,
                selected_keys=next_selected if selected_keys is not None else None,
                context_frames=context_frames,
                box_statuses=box_statuses,
            )
            newly_added = False
            for w in interim["warnings"]:
                if w["kind"] != "upstream_prerequisite_missing" or not w["auto_fixable"]:
                    continue
                target = w["fix_target"]
                key = target["key"]
                up_id = target["box_id"]
                if key not in selected_set:
                    selected_set.add(key)
                    next_selected.append(key)
                    added_keys.append(key)
                    newly_added = True
                    applied.append({
                        "kind": "upstream_prerequisite_missing",
                        "box_id": up_id,
                        "box_number": target["box_number"],
                        "field": "selected_keys",
                        "from": False,
                        "to": True,
                        "summary": f"Included upstream Clip {target['box_number']} ({target['dependency_kind']}) in batch",
                    })
                if sim_steps is not None and not any(s.get("kind") == "box" and s.get("id") == up_id for s in sim_steps):
                    sim_steps.append({
                        "kind": "box",
                        "id": up_id,
                        "number": target["box_number"],
                        "role": "outdated" if target["upstream_status"] == "outdated" else "unrendered",
                    })
                    newly_added = True
            if not newly_added:
                break

        if sim_steps is not None:
            order_rank = {b["id"]: i for i, b in enumerate(norm["boxes"])}
            sim_steps.sort(key=lambda s: order_rank.get(s.get("id", ""), 999999) if s.get("kind") == "box" else 999999)

    post = run_continuity_preflight(
        timeline,
        plan=plan,
        steps=sim_steps,
        selected_keys=next_selected if (selected_keys is not None or added_keys) else None,
        context_frames=context_frames,
        box_statuses=box_statuses,
    )

    def undo() -> None:
        for kind, idx, prev_val, restore_none in reversed(rollbacks):
            if kind == "place":
                _set_box_place(timeline, idx, prev_val, restore_none=restore_none)
            elif kind == "memory":
                _set_box_memory(timeline, idx, prev_val)

    return {
        "applied": applied,
        "timeline_mutated": timeline_mutated,
        "selection_expanded": len(added_keys) > 0,
        "added_keys": added_keys,
        "selected_keys": next_selected,
        "preflight": post,
        "undo": undo,
    }
