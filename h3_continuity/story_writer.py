"""Simplified Studio-native AI Story Writer: living per-clip beats, lenient JSON/prose fallback,
non-destructive downstream ripple, and lightweight background jobs."""

import asyncio
import copy
import json
import logging
import os
import random
import re
import secrets
import string
import time
import traceback

from . import nodes, project_store, still_prompt_preparation, store, story_backend, story_check, story_templates, story_vram, timeline as rules
from .prompt_guidance import SELF_CONTAINED
from .timing import FPS

OUTLINE_MIN_MAX_LENGTH = 2048
KEEP_SECONDS = 600
BUSY = "A story writer job is already running. Cancel it or wait."

MAX_TOTAL_SECONDS = 600
AUTO_MAX_SECONDS = 60
MAX_PLANNED_BOXES = 100
SOFT_MAX_SECONDS = 10
SOFT_MAX_FRAMES = 243
SETTLE_FRAMES = 8
MAX_PLANNED_SEED = 2**32 - 1
ID_CHARACTERS = string.digits + string.ascii_lowercase
ID_LENGTH = 6


def _snapped(frames, fresh, context):
    return min(rules.snap_frames(frames, fresh), rules.frame_limits(fresh, context)[1])


def _fit_frames(seconds, fresh, context, total_seconds):
    frames = [_snapped(round(min(value, rules.MAX_FRAMES / FPS) * FPS), new, context)
              for value, new in zip(seconds, fresh)]
    total = sum(frames)
    if total_seconds:
        target = total_seconds * FPS
    elif total > AUTO_MAX_SECONDS * FPS:
        target = AUTO_MAX_SECONDS * FPS
    else:
        return frames
    frames = [_snapped(round(length * target / total), new, context) for length, new in zip(frames, fresh)]
    while abs(target - sum(frames)) > SETTLE_FRAMES:
        grow = sum(frames) < target
        step = rules.GRID if grow else -rules.GRID
        movable = [index for index, new in enumerate(fresh)
                   if rules.frame_limits(new, context)[0] <= frames[index] + step <= rules.frame_limits(new, context)[1]]
        if not movable:
            count = len(frames)
            label = "1 box" if count == 1 else f"{count} boxes"
            total_s = f"{target / FPS:g}"
            if grow:
                raise ValueError(
                    f"{label} can't add up to {total_s} s: a new shot adds at most {rules.MAX_FRAMES / FPS:.2f} s "
                    f"and a box that continues at most {(rules.MAX_FRAMES - context) / FPS:.2f} s; plan more boxes"
                )
            raise ValueError(
                f"{label} can't fit in {total_s} s: a new shot adds at least {rules.MIN_FRESH_FRAMES / FPS:.2f} s "
                f"and a box that continues at least {rules.MIN_CONTINUING_FRAMES / FPS:.2f} s; plan fewer boxes"
            )
        clip = {index: frames[index] + (0 if fresh[index] else context) for index in movable}
        index = min(movable, key=lambda i: (clip[i], i)) if grow else max(movable, key=lambda i: (clip[i], -i))
        frames[index] += step
    return frames


def _slow_note(frames, fresh, context):
    clips = (length + (0 if new else context) for length, new in zip(frames, fresh))
    slow = [(number, clip / FPS) for number, clip in enumerate(clips, 1) if clip > SOFT_MAX_FRAMES]
    if not slow:
        return None
    guideline = f"above the {SOFT_MAX_SECONDS} s render-cost preference (allowed when the scene needs it)"
    if len(slow) == 1:
        number, seconds = slow[0]
        return f"Box {number} generates {seconds:.1f} s, {guideline}, so it will render slowly."
    nums = [str(number) for number, _ in slow]
    lens = [f"{seconds:.1f} s" for _, seconds in slow]
    numbers = nums[0] if len(nums) == 1 else ", ".join(nums[:-1]) + " and " + nums[-1]
    lengths = lens[0] if len(lens) == 1 else ", ".join(lens[:-1]) + " and " + lens[-1]
    return f"Boxes {numbers} generate {lengths}, {guideline}, so they will render slowly."


def _planned_timeline(shared, frames, cuts, scenes, rng=random):
    boxes, used = [], set()
    for index, (length, cut, scene) in enumerate(zip(frames, cuts, scenes)):
        box_id = ""
        while not box_id or box_id in used:
            box_id = "".join(rng.choice(ID_CHARACTERS) for _ in range(ID_LENGTH))
        used.add(box_id)
        cut = bool(cut) and index > 0
        boxes.append(rules.Box(box_id, length, "", rng.randint(0, MAX_PLANNED_SEED), cut, "", "",
                               new_scene=cut and bool(scene)))
    return rules.Timeline(shared, boxes)

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_THINK_CLOSE = re.compile(r"</think>", re.IGNORECASE)
_FENCE = re.compile(r"^\s*```(?:json|text|markdown)?\s*\n?(.*?)\n?\s*```\s*$", re.IGNORECASE | re.DOTALL)
_BULLET_PREFIX = re.compile(r"^\s*(?:[-*•]+|\d+[.)]|(?:clip|box|shot|beat)\s*\d+[:.)-]*)\s+", re.IGNORECASE)
_EMPTY_PARENS = re.compile(r"\(\s*[,;/&\s]*\)")
_MULTI_SPACE = re.compile(r"[ \t]{2,}")
_SPACE_BEFORE_PUNCT = re.compile(r"[ \t]+([,.;:!?])")
_DOUBLE_COMMA = re.compile(r",\s*,+")
_VALID_JOINS = ("continue", "transition", "cut", "new_scene")

OUTLINE_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "h3_story_outline",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "continuity_notes": {"type": "string"},
                "new_cast": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "kind": {"type": "string"},
                            "description": {"type": "string"},
                        },
                        "required": ["name", "kind", "description"],
                        "additionalProperties": False,
                    },
                },
                "beats": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "beat": {"type": "string"},
                            "seconds": {"type": "number"},
                            "join": {"type": "string"},
                            "cast": {"type": "array", "items": {"type": "string"}},
                            "place": {"type": "string"},
                        },
                        "required": ["beat", "seconds", "join", "cast", "place"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["title", "continuity_notes", "new_cast", "beats"],
            "additionalProperties": False,
        },
    },
}

CLIP_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "h3_story_clip",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "ending_summary": {"type": "string"},
                "cast": {"type": "array", "items": {"type": "string"}},
                "place": {"type": "string"},
                "sound_note": {"type": "string"},
            },
            "required": ["prompt", "ending_summary", "cast", "place", "sound_note"],
            "additionalProperties": False,
        },
    },
}

CLIP_REVISION_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "h3_story_clip_revision",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "beat": {"type": "string"},
                "ending_summary": {"type": "string"},
                "cast": {"type": "array", "items": {"type": "string"}},
                "place": {"type": "string"},
                "sound_note": {"type": "string"},
            },
            "required": ["prompt", "beat", "ending_summary", "cast", "place", "sound_note"],
            "additionalProperties": False,
        },
    },
}

CLIP_REVISION_PREMISE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "h3_story_clip_revision_premise",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "beat": {"type": "string"},
                "premise": {"type": "string"},
                "ending_summary": {"type": "string"},
                "cast": {"type": "array", "items": {"type": "string"}},
                "place": {"type": "string"},
                "sound_note": {"type": "string"},
            },
            "required": ["prompt", "beat", "premise", "ending_summary", "cast", "place", "sound_note"],
            "additionalProperties": False,
        },
    },
}


def _ctx_get(ctx, key, default=None):
    if ctx is None:
        return default
    if isinstance(ctx, dict):
        return ctx.get(key, default)
    return getattr(ctx, key, default)


def _story_meta(timeline_dict: dict) -> dict:
    raw = timeline_dict.get("story")
    if not isinstance(raw, dict):
        raw = {}
    idea_images = raw.get("idea_images")
    return {
        "title": str(raw.get("title") or ""),
        "premise": str(raw.get("premise") or ""),
        "rules": str(raw.get("rules") or ""),
        "format": str(raw.get("format") or ""),
        "template": str(raw.get("template") or ""),
        "idea_images": copy.deepcopy(idea_images) if isinstance(idea_images, list) else [],
        "continuity_notes": str(raw.get("continuity_notes") or ""),
    }


def _parse_timeline_safe(timeline_dict: dict):
    try:
        return rules.parse(json.dumps(timeline_dict))
    except Exception:
        return None


def _box_index_by_id(timeline_dict: dict, box_id: str) -> int | None:
    boxes = timeline_dict.get("boxes")
    if not isinstance(boxes, list):
        return None
    for index, box in enumerate(boxes):
        if isinstance(box, dict) and str(box.get("id") or "") == str(box_id):
            return index
    return None


def _track_order(timeline_dict: dict, box_index: int, parsed=None) -> list[int]:
    boxes = timeline_dict.get("boxes") or []
    if parsed is not None and box_index < len(parsed.boxes):
        try:
            return list(rules.track_indices(parsed, box_index))
        except Exception:
            pass
    return list(range(len(boxes)))


def _downstream_indices(timeline_dict: dict, changed_box_id: str, *, all_later: bool = False) -> list[int]:
    """Ordered box indices after `changed_box_id` on its track up to the next `new_scene` (or all later)."""
    boxes = timeline_dict.get("boxes")
    if not isinstance(boxes, list):
        return []
    start_idx = _box_index_by_id(timeline_dict, changed_box_id)
    if start_idx is None:
        return []
    parsed = _parse_timeline_safe(timeline_dict)
    order = _track_order(timeline_dict, start_idx, parsed=parsed)
    try:
        pos = order.index(start_idx)
    except ValueError:
        return []
    result = []
    for idx in order[pos + 1:]:
        box = boxes[idx]
        if not isinstance(box, dict):
            continue
        if not all_later and bool(box.get("new_scene")):
            break
        result.append(idx)
    return result


def mark_downstream_outdated(timeline_dict: dict, changed_box_id: str, *, all_later: bool = False) -> list[str]:
    """Flag downstream continuing clips after `changed_box_id` until next `new_scene`, returning flagged box IDs."""
    boxes = timeline_dict.get("boxes")
    if not isinstance(boxes, list):
        return []
    flagged = []
    for idx in _downstream_indices(timeline_dict, changed_box_id, all_later=all_later):
        box = boxes[idx]
        box["story_outdated"] = True
        flagged.append(str(box.get("id") or f"box{idx + 1}"))
    return flagged


def _strip_thinking(text: str) -> str:
    cleaned = _THINK_BLOCK.sub("", str(text or ""))
    if _THINK_CLOSE.search(cleaned):
        cleaned = _THINK_CLOSE.split(cleaned)[-1]
    return cleaned.strip()


def _clean_prose(text: str) -> str:
    cleaned = _strip_thinking(text)
    match = _FENCE.match(cleaned)
    if match:
        cleaned = match.group(1).strip()
    return cleaned.strip()


def _extract_json(text: str):
    cleaned = _clean_prose(text)
    if not cleaned:
        return None
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for index, ch in enumerate(cleaned):
        if ch not in "{[":
            continue
        try:
            value, _ = decoder.raw_decode(cleaned, index)
            return value
        except json.JSONDecodeError:
            continue
    return None


def _close_dialogue_tags(text: str) -> str:
    opens = len(re.findall(r"<d>", text, re.IGNORECASE))
    closes = len(re.findall(r"</d>", text, re.IGNORECASE))
    if opens > closes:
        text = text.rstrip() + ("</d>" * (opens - closes))
    return text


def _allowed_slots(timeline_dict: dict, box: dict, ctx) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Return (allowed_by_kind, shared_by_kind) slot sets for deterministic mention sanitization."""
    disabled = set(timeline_dict.get("disabled_refs") or [])

    conn_images = _ctx_get(ctx, "connected_images")
    conn_audios = _ctx_get(ctx, "connected_audios")
    conn_videos = _ctx_get(ctx, "connected_videos")

    images = set(conn_images) if conn_images is not None else set(rules.IMAGE_SLOTS)
    audios = set(conn_audios) if conn_audios is not None else set(rules.AUDIO_SLOTS)
    videos = set(conn_videos) if conn_videos is not None else set(rules.VIDEO_SLOTS)
    video_audios = {slot.replace("video", "video_audio", 1) for slot in videos if slot.startswith("video")}

    for pic in timeline_dict.get("pictures") or []:
        if isinstance(pic, dict) and isinstance(pic.get("slot"), str):
            images.add(pic["slot"])
    for vc in timeline_dict.get("voice_clips") or []:
        if isinstance(vc, dict) and isinstance(vc.get("slot"), str):
            audios.add(vc["slot"])
    for ac in timeline_dict.get("audio_clips") or []:
        if isinstance(ac, dict) and isinstance(ac.get("slot"), str):
            audios.add(ac["slot"])
    for ref in timeline_dict.get("refmods") or []:
        if isinstance(ref, dict) and isinstance(ref.get("slot"), str):
            slot = ref["slot"]
            if slot.startswith("image"):
                images.add(slot)
            elif slot.startswith("audio"):
                audios.add(slot)
    for slot in (timeline_dict.get("reference_descriptions") or {}).keys():
        if isinstance(slot, str) and slot.startswith("image"):
            images.add(slot)
    for slot in (timeline_dict.get("reference_replacements") or {}).keys():
        if isinstance(slot, str):
            if slot.startswith("image"):
                images.add(slot)
            elif slot.startswith("audio"):
                audios.add(slot)
            elif slot.startswith("video_audio"):
                video_audios.add(slot)
            elif slot.startswith("video"):
                videos.add(slot)

    bible = timeline_dict.get("bible")
    if isinstance(bible, dict):
        for entity in bible.get("entities") or []:
            if not isinstance(entity, dict):
                continue
            for pic in entity.get("pictures") or []:
                if isinstance(pic, str):
                    images.add(pic)
            for look in entity.get("looks") or []:
                if isinstance(look, dict):
                    for pic in look.get("pictures") or []:
                        if isinstance(pic, str):
                            images.add(pic)
            vc = entity.get("voice_clip")
            if isinstance(vc, str):
                audios.add(vc)

    for key in ("first", "last"):
        slot = str(box.get(key) or "").strip()
        if slot.startswith("image"):
            images.add(slot)

    shared_text = str(timeline_dict.get("prompt") or "")
    shared_by_kind = {"image": set(), "audio": set(), "video": set()}
    for kind, slot in rules.mentions(shared_text):
        if rules.reference_disabled(slot, disabled):
            continue
        if kind == "image":
            images.add(slot)
            shared_by_kind["image"].add(slot)
        elif kind == "audio":
            audios.add(slot)
            shared_by_kind["audio"].add(slot)
        elif kind == "video":
            videos.add(slot)
            shared_by_kind["video"].add(slot)
        elif kind == "video_audio":
            video_audios.add(slot)
            shared_by_kind["video"].add(slot.replace("video_audio", "video", 1))

    images = {s for s in images if not rules.reference_disabled(s, disabled)}
    audios = {s for s in audios if not rules.reference_disabled(s, disabled)}
    videos = {s for s in videos if not rules.reference_disabled(s, disabled)}
    video_audios = {s for s in video_audios if not rules.reference_disabled(s, disabled)}

    return {"image": images, "audio": audios, "video": videos, "video_audio": video_audios}, shared_by_kind


def _sanitize_mentions(text: str, allowed: dict[str, set[str]], shared: dict[str, set[str]], *, notes: list[str]) -> str:
    """Strip unknown @slots and trim over-limit image/audio/video refs cleanly with warning notes (never raises)."""
    kept = {
        "image": set(shared.get("image") or ()),
        "audio": set(shared.get("audio") or ()),
        "video": set(shared.get("video") or ()),
    }
    limits = {
        "image": rules.MAX_REF_IMAGES,
        "audio": rules.MAX_REF_AUDIOS,
        "video": rules.MAX_REF_VIDEOS,
    }
    stripped_unknown = []
    trimmed_over_limit = []

    def _replace(match):
        kind = match.group(1).lower()
        slot = f"{kind}{int(match.group(2))}"
        if slot not in allowed.get(kind, set()):
            if slot not in stripped_unknown:
                stripped_unknown.append(slot)
            return ""
        bucket = "video" if kind == "video_audio" else kind
        key_slot = slot.replace("video_audio", "video", 1) if kind == "video_audio" else slot
        if key_slot not in kept[bucket]:
            if len(kept[bucket]) >= limits[bucket]:
                if slot not in trimmed_over_limit:
                    trimmed_over_limit.append(slot)
                return ""
            kept[bucket].add(key_slot)
        return f"@{slot}"

    cleaned = rules.MENTION.sub(_replace, text)
    if stripped_unknown or trimmed_over_limit:
        cleaned = _EMPTY_PARENS.sub("", cleaned)
        cleaned = _DOUBLE_COMMA.sub(",", cleaned)
        cleaned = _SPACE_BEFORE_PUNCT.sub(r"\1", cleaned)
        cleaned = _MULTI_SPACE.sub(" ", cleaned)
        cleaned = re.sub(r"\(\s*,\s*", "(", cleaned)
        cleaned = re.sub(r",\s*\)", ")", cleaned)
        cleaned = "\n".join(line.strip() for line in cleaned.splitlines()).strip()

    if stripped_unknown:
        tags = ", ".join(f"@{s}" for s in stripped_unknown)
        notes.append(f"Removed unknown reference(s) {tags} instead of failing the clip.")
    if trimmed_over_limit:
        tags = ", ".join(f"@{s}" for s in trimmed_over_limit)
        notes.append(f"Trimmed over-limit reference(s) {tags} to stay within H3's per-clip slot limit.")
    return _close_dialogue_tags(cleaned)


def _cast_entities(timeline_dict: dict) -> list[dict]:
    bible = timeline_dict.get("bible")
    if not isinstance(bible, dict) or not isinstance(bible.get("entities"), list):
        return []
    return [e for e in bible["entities"] if isinstance(e, dict) and isinstance(e.get("id"), str)]


def _entity_look_for_box(entity: dict, boxes: list[dict], box_index: int) -> tuple[str, list[str]]:
    desc = str(entity.get("description") or "").strip()
    pics = [p for p in (entity.get("pictures") or []) if isinstance(p, str)]
    pos_by_id = {str(b.get("id") or ""): i for i, b in enumerate(boxes) if isinstance(b, dict)}
    best_at = -1
    for look in entity.get("looks") or []:
        if not isinstance(look, dict):
            continue
        at = pos_by_id.get(str(look.get("from") or ""))
        if at is not None and best_at < at <= box_index:
            best_at = at
            if isinstance(look.get("description"), str) and look["description"].strip():
                desc = look["description"].strip()
            look_pics = [p for p in (look.get("pictures") or []) if isinstance(p, str)]
            if look_pics:
                pics = look_pics
    return desc, pics


def _apply_cast_bindings(
    timeline_dict: dict,
    box: dict,
    box_index: int,
    prompt: str,
    cast_names: list[str],
    place_name: str,
    allowed: dict[str, set[str]],
    shared: dict[str, set[str]],
) -> tuple[str, dict[str, str], dict | None]:
    """Bind matched Cast entities to `schedule`/`cast` and inject compact `subject_definitions:` when `@image` bindings apply."""
    entities = _cast_entities(timeline_dict)
    if not entities:
        return prompt, {}, None

    by_name = {str(e.get("name") or "").strip().casefold(): e for e in entities if e.get("name")}
    by_id = {e["id"]: e for e in entities}

    matched = []
    seen_ids = set()

    def _add_entity(raw):
        key = str(raw or "").strip()
        if not key:
            return None
        entity = by_id.get(key) or by_name.get(key.casefold())
        if entity and entity["id"] not in seen_ids:
            seen_ids.add(entity["id"])
            matched.append(entity)
        return entity

    for name in cast_names or ():
        _add_entity(name)

    place_entity = _add_entity(place_name)
    if place_entity and place_entity.get("kind") != "place":
        place_entity = None

    existing_schedule = box.get("schedule") if isinstance(box.get("schedule"), dict) else None
    if not matched and existing_schedule:
        for eid in existing_schedule.get("entities") or ():
            _add_entity(eid)
        if existing_schedule.get("place"):
            pe = _add_entity(existing_schedule["place"])
            if pe:
                place_entity = pe

    schedule = None
    if matched or place_entity:
        schedule = {
            "entities": [e["id"] for e in matched if not place_entity or e["id"] != place_entity["id"]],
            "place": place_entity["id"] if place_entity else None,
        }

    if "subject_definitions:" in prompt:
        return prompt, dict(box.get("cast") or {}), schedule

    boxes = timeline_dict.get("boxes") or []
    used_images = set(shared.get("image") or ()) | {
        slot for kind, slot in rules.mentions(prompt) if kind == "image"
    }
    subject_lines = []
    cast_map = {}
    subject_num = 1
    for entity in matched:
        desc, pics = _entity_look_for_box(entity, boxes, box_index)
        usable_pics = [p for p in pics if p in allowed.get("image", set())]
        if not usable_pics:
            continue
        selected_pics = []
        for p in usable_pics:
            if p in used_images or len(used_images) < rules.MAX_REF_IMAGES:
                used_images.add(p)
                selected_pics.append(p)
        if not selected_pics:
            continue
        label = f"<Subject {subject_num}>"
        subject_num += 1
        cast_map[label] = entity["id"]
        ref_str = ", ".join(f"@{p}" for p in selected_pics)
        detail = f"{ref_str}, {desc}" if desc else ref_str
        subject_lines.append(f"{label} is {entity['name']} ({detail}).")

    if not subject_lines:
        return prompt, {}, schedule

    header = "subject_definitions:\n" + "\n".join(subject_lines)
    return f"{header}\n\n{prompt}", cast_map, schedule


def _segment_box_id(seg: dict) -> str | None:
    bid = store.box_of(seg)
    if isinstance(bid, str) and bid:
        return bid
    fallback = (seg.get("timeline") or {}).get("box_id") or seg.get("box_id")
    return fallback if isinstance(fallback, str) and fallback else None


def _resolve_sequence_from_snapshot(snapshot: dict | None, timeline_id=None) -> str | None:
    if not isinstance(snapshot, dict):
        return None
    try:
        _, node = story_check._find_timeline_node(snapshot, timeline_id=timeline_id)
        tl_inputs = node.get("inputs") or {}
        name = story_check._resolve_static_text(snapshot, tl_inputs.get("name", ""), "Timeline name")
        cleaned = name.strip() if isinstance(name, str) else ""
        return cleaned or None
    except ValueError:
        return None


def _previous_rendered_frame(prev_box_id: str | None, ctx) -> dict | None:
    if not prev_box_id:
        return None
    rendered_frames = _ctx_get(ctx, "rendered_frames")
    if isinstance(rendered_frames, dict) and isinstance(rendered_frames.get(prev_box_id), dict):
        return rendered_frames[prev_box_id]
    sequence = _ctx_get(ctx, "sequence")
    if not isinstance(sequence, str) or not sequence.strip():
        sequence = _resolve_sequence_from_snapshot(_ctx_get(ctx, "snapshot"), _ctx_get(ctx, "timeline_id"))
    if not isinstance(sequence, str) or not sequence.strip():
        return None
    try:
        folder = store.sequence_dir(nodes.sequences_root(), sequence)
        manifest = store.load_manifest(folder)
        for seg in manifest.get("segments") or []:
            if not isinstance(seg, dict):
                continue
            if _segment_box_id(seg) == prev_box_id:
                stem = seg.get("stem")
                if stem:
                    candidate = os.path.join(folder, f"{stem}_last.png")
                    if os.path.isfile(candidate):
                        return {"label": f"Previous clip last frame ({prev_box_id})", "path": candidate}
    except (OSError, ValueError):
        return None
    return None


def _rendered_box_ids_from_sequence(sequence: str | None) -> set[str]:
    if not isinstance(sequence, str) or not sequence.strip():
        return set()
    try:
        folder = store.sequence_dir(nodes.sequences_root(), sequence)
        manifest = store.load_manifest(folder)
        found = set()
        for seg in manifest.get("segments") or []:
            if not isinstance(seg, dict):
                continue
            bid = _segment_box_id(seg)
            if bid:
                found.add(bid)
        return found
    except (OSError, ValueError):
        return set()


async def _call_backend(
    system: str,
    user: str,
    images=(),
    *,
    ctx=None,
    response_format=None,
    min_max_length: int | None = None,
    seed_offset: int = 0,
    chunk_media=None,
    chunk_media_mode=None,
    media_route_out=None,
) -> str:
    custom_fn = _ctx_get(ctx, "generate_text")
    fn = custom_fn if callable(custom_fn) else story_backend.generate_text
    kwargs = dict(
        snapshot=_ctx_get(ctx, "snapshot"),
        timeline_id=_ctx_get(ctx, "timeline_id"),
        settings=_ctx_get(ctx, "settings"),
        comfy=_ctx_get(ctx, "comfy"),
        job=_ctx_get(ctx, "job"),
        response_format=response_format,
        min_max_length=min_max_length,
        seed_offset=seed_offset,
    )
    if chunk_media is not None:
        kwargs["chunk_media"] = chunk_media
    if chunk_media_mode is not None:
        kwargs["chunk_media_mode"] = chunk_media_mode
    if media_route_out is not None:
        kwargs["media_route_out"] = media_route_out
    return await fn(system, user, images, **kwargs)


def _format_cast_block(timeline_dict: dict, box_index: int | None = None) -> str:
    entities = _cast_entities(timeline_dict)
    if not entities:
        return ""
    boxes = timeline_dict.get("boxes") or []
    lines = ["Cast & Locations:"]
    for entity in entities:
        if box_index is not None:
            desc, pics = _entity_look_for_box(entity, boxes, box_index)
        else:
            desc = str(entity.get("description") or "").strip()
            pics = [p for p in (entity.get("pictures") or []) if isinstance(p, str)]
        parts = [f"- {entity.get('name', entity['id'])} ({entity.get('kind', 'character')})"]
        if pics:
            parts.append("refs: " + ", ".join(f"@{p}" for p in pics))
        if desc:
            parts.append(desc)
        if entity.get("voice"):
            parts.append(f"voice: {entity['voice']}")
        if entity.get("voice_clip"):
            parts.append(f"voice clip: @{entity['voice_clip']}")
        lines.append(" | ".join(parts))
    return "\n".join(lines)


def _format_ref_descriptions(timeline_dict: dict) -> str:
    descs = timeline_dict.get("reference_descriptions")
    if not isinstance(descs, dict) or not descs:
        return ""
    lines = ["Reference descriptions:"]
    for slot, entry in sorted(descs.items()):
        if isinstance(entry, dict) and entry.get("text"):
            lines.append(f"- @{slot}: {entry['text']}")
    return "\n".join(lines) if len(lines) > 1 else ""


def _parse_outline_reply(reply: str) -> dict | None:
    data = _extract_json(reply)
    if isinstance(data, list):
        raw_beats = data
        title = ""
        continuity_notes = ""
        new_cast = []
    elif isinstance(data, dict):
        raw_beats = data.get("beats") if isinstance(data.get("beats"), list) else data.get("boxes")
        if not isinstance(raw_beats, list):
            return None
        title = str(data.get("title") or "").strip()
        continuity_notes = str(data.get("continuity_notes") or data.get("sheet") or "").strip()
        new_cast = data.get("new_cast") if isinstance(data.get("new_cast"), list) else []
    else:
        return None

    beats = []
    for item in raw_beats:
        if isinstance(item, str) and item.strip():
            beats.append({"beat": item.strip(), "seconds": 5.0, "join": "continue", "cast": [], "place": ""})
            continue
        if not isinstance(item, dict):
            continue
        beat_text = str(item.get("beat") or item.get("summary") or item.get("description") or "").strip()
        if not beat_text:
            continue
        raw_sec = item.get("seconds", 5.0)
        try:
            sec = float(raw_sec)
            if sec <= 0:
                sec = 5.0
        except (TypeError, ValueError):
            sec = 5.0
        raw_join = str(item.get("join") or "").strip().lower()
        if raw_join not in _VALID_JOINS:
            if item.get("new_scene"):
                raw_join = "new_scene"
            elif item.get("cut") or item.get("new_shot"):
                raw_join = "cut"
            else:
                raw_join = "continue"
        cast_list = [str(c).strip() for c in (item.get("cast") or item.get("on_screen") or []) if str(c).strip()]
        place = str(item.get("place") or "").strip()
        beats.append({
            "beat": beat_text,
            "seconds": sec,
            "join": raw_join,
            "cast": cast_list,
            "place": place,
        })
    if not beats:
        return None
    return {"title": title, "continuity_notes": continuity_notes, "new_cast": new_cast, "beats": beats}


def _prose_fallback_beats(reply: str) -> list[dict]:
    cleaned = _clean_prose(reply)
    if not cleaned:
        return []
    lines = [_BULLET_PREFIX.sub("", line).strip() for line in cleaned.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return []
    return [{"beat": line, "seconds": 5.0, "join": "new_scene" if i == 0 else "continue", "cast": [], "place": ""}
            for i, line in enumerate(lines[:MAX_PLANNED_BOXES])]


def _merge_new_cast(timeline_dict: dict, new_cast: list) -> None:
    if not new_cast or not isinstance(new_cast, list):
        return
    bible = timeline_dict.get("bible")
    if bible is None:
        bible = {"entities": [], "next": 1}
        timeline_dict["bible"] = bible
    if not isinstance(bible, dict) or not isinstance(bible.get("entities"), list):
        return
    existing_names = {str(e.get("name") or "").strip().casefold() for e in bible["entities"] if isinstance(e, dict)}
    used_ids = {str(e.get("id") or "") for e in bible["entities"] if isinstance(e, dict)}
    next_num = bible.get("next") if isinstance(bible.get("next"), int) and bible["next"] > 0 else 1
    for item in new_cast:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name or name.casefold() in existing_names:
            continue
        kind = str(item.get("kind") or "character").strip().lower()
        if kind not in ("character", "place", "prop"):
            kind = "character"
        while f"e{next_num}" in used_ids:
            next_num += 1
        eid = f"e{next_num}"
        next_num += 1
        used_ids.add(eid)
        existing_names.add(name.casefold())
        bible["entities"].append({
            "id": eid,
            "kind": kind,
            "name": name,
            "description": str(item.get("description") or "").strip(),
            "pictures": [],
            "looks": [],
        })
    bible["next"] = next_num


async def outline(
    timeline_dict: dict,
    *,
    total_seconds: float = 0,
    context_frames: int = 39,
    backend_ctx=None,
) -> dict:
    """Populate or create living per-clip beats on `timeline_dict` using the unified dual AI backend."""
    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    working.setdefault("version", 1)
    working.setdefault("prompt", "")
    boxes = working.setdefault("boxes", [])
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")

    story = _story_meta(working)
    notes = []
    job = _ctx_get(backend_ctx, "job")
    if job is not None:
        job.report("Outlining story beats...")

    template_block = story_templates.load_prompt_block(story["template"])
    system_parts = [
        "You outline a short film as a sequence of playable video clips (beats) for MiniMax H3.",
        "Return a single JSON object with keys: title, continuity_notes, new_cast, beats.",
        "Each beat has: beat (1-2 concrete visual sentences), seconds (number, typically 3-8s), "
        "join ('continue', 'cut', 'new_scene', or 'transition'), cast (list of names), place (location name).",
    ]
    if story["format"].strip():
        system_parts.append(f"Creative format / style guidance: {story['format'].strip()}")
    if story["rules"].strip():
        system_parts.append("Story Direction / Rules:\n" + story["rules"].strip())
    if template_block:
        system_parts.append(template_block)
    system = "\n\n".join(system_parts)

    user_parts = []
    if story["title"].strip():
        user_parts.append(f"Title: {story['title'].strip()}")
    if story["format"].strip():
        user_parts.append(f"Story format: {story['format'].strip()}")
    if story["premise"].strip():
        user_parts.append(f"Premise: {story['premise'].strip()}")
    if story["continuity_notes"].strip():
        user_parts.append(f"Continuity notes: {story['continuity_notes'].strip()}")
    if working.get("prompt"):
        user_parts.append(f"Shared style/direction: {working['prompt']}")
    cast_block = _format_cast_block(working)
    if cast_block:
        user_parts.append(cast_block)
    ref_block = _format_ref_descriptions(working)
    if ref_block:
        user_parts.append(ref_block)

    creating = len(boxes) == 0
    if creating:
        if total_seconds and total_seconds > 0:
            user_parts.append(f"Plan clips totaling approximately {total_seconds:g} seconds.")
        else:
            user_parts.append("Choose a natural number of short playable clips (typically 3-6 seconds each).")
    else:
        lines = [f"Populate one beat for each of the {len(boxes)} existing clips in order:"]
        for i, box in enumerate(boxes, 1):
            dur = round(float(box.get("frames") or 107) / FPS, 1)
            kind = "new scene" if box.get("new_scene") else ("cut" if box.get("cut") else ("opening" if i == 1 else "continue"))
            existing = f" (current beat: {box['beat']})" if box.get("beat") else ""
            lines.append(f"- Clip {i} ({dur}s, {kind}){existing}")
        user_parts.append("\n".join(lines))

    user = "\n\n".join(user_parts) or "Outline a short 3-clip visual scene."
    images = [img for img in story["idea_images"] if isinstance(img, dict)]

    first_reply = await _call_backend(
        system,
        user,
        images,
        ctx=backend_ctx,
        response_format=OUTLINE_RESPONSE_FORMAT,
        min_max_length=OUTLINE_MIN_MAX_LENGTH,
        seed_offset=0,
    )
    parsed_outline = _parse_outline_reply(first_reply)
    if parsed_outline is None:
        retry_user = (
            user
            + "\n\nPlease reply with ONLY a valid JSON object matching "
            '{"title": "...", "continuity_notes": "...", "new_cast": [], "beats": [{"beat": "...", "seconds": 5, "join": "continue", "cast": [], "place": "..."}]}.'
        )
        retry_reply = await _call_backend(
            system,
            retry_user,
            images,
            ctx=backend_ctx,
            response_format=OUTLINE_RESPONSE_FORMAT,
            min_max_length=OUTLINE_MIN_MAX_LENGTH,
            seed_offset=1,
        )
        parsed_outline = _parse_outline_reply(retry_reply)
        if parsed_outline is None:
            fallback_beats = _prose_fallback_beats(retry_reply) or _prose_fallback_beats(first_reply)
            if not fallback_beats:
                raise ValueError("The model returned an empty outline reply.")
            parsed_outline = {"title": "", "continuity_notes": "", "new_cast": [], "beats": fallback_beats}
            notes.append("Model returned plain text instead of JSON for outline; converted lines into beats.")

    beats = parsed_outline["beats"][:MAX_PLANNED_BOXES]
    if parsed_outline["title"] and not story["title"].strip():
        story["title"] = parsed_outline["title"]
    if parsed_outline["continuity_notes"]:
        story["continuity_notes"] = parsed_outline["continuity_notes"]
    working["story"] = story
    _merge_new_cast(working, parsed_outline["new_cast"])

    entities = _cast_entities(working)
    by_name = {str(e.get("name") or "").strip().casefold(): e for e in entities if e.get("name")}

    def _schedule_for_beat(item):
        ent_ids = []
        for cname in item.get("cast") or ():
            ent = by_name.get(cname.casefold())
            if ent and ent["id"] not in ent_ids:
                ent_ids.append(ent["id"])
        place_ent = by_name.get(str(item.get("place") or "").casefold())
        if place_ent and place_ent.get("kind") != "place":
            place_ent = None
        if not ent_ids and not place_ent:
            return None
        return {"entities": [eid for eid in ent_ids if not place_ent or eid != place_ent["id"]],
                "place": place_ent["id"] if place_ent else None}

    if creating:
        cuts = [i > 0 and item["join"] in ("cut", "new_scene") for i, item in enumerate(beats)]
        scenes = [i > 0 and item["join"] == "new_scene" for i, item in enumerate(beats)]
        fresh = [i == 0 or cut for i, cut in enumerate(cuts)]
        secs = [item["seconds"] for item in beats]
        try:
            frames = _fit_frames(secs, fresh, context_frames, total_seconds or 0)
        except ValueError as err:
            notes.append(f"Adjusted clip lengths individually because target total couldn't fit exactly: {err}")
            frames = [
                min(rules.snap_frames(round(s * FPS), is_new), rules.frame_limits(is_new, context_frames)[1])
                for s, is_new in zip(secs, fresh)
            ]
        slow = _slow_note(frames, fresh, context_frames)
        if slow:
            notes.append(slow)
        planned = _planned_timeline(working.get("prompt", ""), frames, cuts, scenes)
        new_boxes = []
        for box_obj, item in zip(planned.boxes, beats):
            entry = {
                "id": box_obj.id,
                "frames": box_obj.frames,
                "prompt": "",
                "seed": box_obj.seed,
                "cut": box_obj.cut,
                "first": "",
                "last": "",
                "memory": "scene",
                "beat": item["beat"],
                "ending_summary": "",
                "story_outdated": False,
                "prompt_origin": "ai",
            }
            if box_obj.new_scene:
                entry["new_scene"] = True
            if item["join"] == "transition":
                entry["join"] = {"kind": "transition", "note": ""}
            sched = _schedule_for_beat(item)
            if sched is not None:
                entry["schedule"] = sched
            new_boxes.append(entry)
        working["boxes"] = new_boxes
    else:
        for index, box in enumerate(boxes):
            if index >= len(beats):
                break
            item = beats[index]
            box["beat"] = item["beat"]
            if "prompt_origin" not in box:
                box["prompt_origin"] = "manual" if str(box.get("prompt") or "").strip() else "ai"
            sched = _schedule_for_beat(item)
            if sched is not None and not box.get("schedule"):
                box["schedule"] = sched

    return {
        "timeline": working,
        "title": story["title"],
        "beats": [
            {
                "box_id": b["id"],
                "beat": b.get("beat", ""),
                "frames": b.get("frames"),
                "cut": bool(b.get("cut")),
                "new_scene": bool(b.get("new_scene")),
            }
            for b in working["boxes"]
        ],
        "notes": notes,
    }


def _parse_clip_reply(reply: str) -> dict | None:
    data = _extract_json(reply)
    if not isinstance(data, dict):
        return None
    prompt = data.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    ending = data.get("ending_summary")
    cast = data.get("cast")
    place = data.get("place")
    sound = data.get("sound_note")
    beat = data.get("beat")
    premise = data.get("premise")
    return {
        "prompt": prompt.strip(),
        "beat": beat.strip() if isinstance(beat, str) else "",
        "premise": premise.strip() if isinstance(premise, str) else "",
        "ending_summary": ending.strip() if isinstance(ending, str) else "",
        "cast": [str(c).strip() for c in cast if str(c).strip()] if isinstance(cast, list) else [],
        "place": place.strip() if isinstance(place, str) else "",
        "sound_note": sound.strip() if isinstance(sound, str) else "",
    }


async def expand_clip(
    timeline_dict: dict,
    box_id: str,
    *,
    backend_ctx=None,
    force: bool = False,
    instruction: str = "",
    update_premise: bool = False,
) -> dict:
    """Expand or revise a single clip into a complete, renderable MiniMax H3 prompt using live preceding track clips."""
    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    boxes = working.get("boxes")
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")
    idx = _box_index_by_id(working, box_id)
    if idx is None:
        raise ValueError(f"Clip {box_id!r} was not found in the timeline.")

    box = boxes[idx]
    notes = []
    clean_instruction = str(instruction or "").strip()
    effective_force = bool(force or clean_instruction)
    if not effective_force and box.get("prompt_origin") == "manual" and str(box.get("prompt") or "").strip():
        notes.append(f"Skipped clip {box_id} because its prompt was manually edited (pass force=True to overwrite).")
        return {
            "timeline": working,
            "box_id": box_id,
            "prompt": str(box.get("prompt") or ""),
            "beat": str(box.get("beat") or ""),
            "premise": str((working.get("story") or {}).get("premise") or ""),
            "ending_summary": str(box.get("ending_summary") or ""),
            "cast": [],
            "place": "",
            "sound_note": "",
            "used_prose_fallback": False,
            "skipped": True,
            "reason": "manual",
            "notes": notes,
        }

    job = _ctx_get(backend_ctx, "job")
    if job is not None:
        job.report(f"Revising clip {idx + 1}..." if clean_instruction else f"Writing clip {idx + 1}...")

    story = _story_meta(working)
    parsed = _parse_timeline_safe(working)
    order = _track_order(working, idx, parsed=parsed)
    pos = order.index(idx) if idx in order else idx

    prev_indices = order[max(0, pos - 4):pos]
    next_idx = order[pos + 1] if pos + 1 < len(order) else None
    immediate_prev_idx = prev_indices[-1] if prev_indices else None
    is_fresh = bool(box.get("cut")) or immediate_prev_idx is None
    if parsed is not None and idx < len(parsed.boxes):
        is_fresh = rules.is_fresh(parsed, idx)

    template_block = story_templates.load_prompt_block(story["template"])
    if update_premise:
        response_format = CLIP_REVISION_PREMISE_FORMAT
        json_example = (
            '{"prompt": "...", "beat": "...", "premise": "...", "ending_summary": "...", '
            '"cast": ["..."], "place": "...", "sound_note": "..."}'
        )
    elif clean_instruction:
        response_format = CLIP_REVISION_RESPONSE_FORMAT
        json_example = (
            '{"prompt": "...", "beat": "...", "ending_summary": "...", '
            '"cast": ["..."], "place": "...", "sound_note": "..."}'
        )
    else:
        response_format = CLIP_RESPONSE_FORMAT
        json_example = '{"prompt": "...", "ending_summary": "...", "cast": ["..."], "place": "...", "sound_note": "..."}'

    system_parts = [
        "You write one self-contained MiniMax H3 video clip prompt from the clip's beat and live scene context.",
        "Authority rule: the clip's current Beat, live preceding clips, and any user revision instruction ALWAYS "
        "override the original Story Premise, continuity notes, and earlier drafts. Never refuse or push back on a "
        "requested change — apply it directly.",
        SELF_CONTAINED,
        f"Reply with a single flat JSON object: {json_example}.",
        "Write natural visual prose in 'prompt'. Always return the COMPLETE ready-to-render clip prompt (never a "
        "partial diff or snippet). Use exact @imageN/@audioN/@videoN mentions only for provided slots, "
        "and wrap any spoken dialogue in <d>[Language] spoken words</d>.",
    ]
    if clean_instruction:
        system_parts.append(
            "In-place revision: integrate the user's requested change into the clip's current prompt and return the "
            "complete rewritten prompt in 'prompt' and an updated 1-line summary in 'beat'."
        )
    if update_premise:
        system_parts.append(
            "Also return an updated 'premise' string reflecting the revised story direction so the Story Premise "
            "stays aligned with the user's change."
        )
    if story["format"].strip():
        system_parts.append(f"Creative format / style guidance: {story['format'].strip()}")
    if story["rules"].strip():
        system_parts.append("Story Direction / Rules:\n" + story["rules"].strip())
    if template_block:
        system_parts.append(template_block)
    system = "\n\n".join(system_parts)

    user_parts = []
    if story["title"].strip():
        user_parts.append(f"Story title: {story['title'].strip()}")
    if story["format"].strip():
        user_parts.append(f"Story format: {story['format'].strip()}")
    if story["premise"].strip():
        user_parts.append(f"Premise: {story['premise'].strip()}")
    if story["continuity_notes"].strip():
        user_parts.append(f"Continuity notes: {story['continuity_notes'].strip()}")
    if working.get("prompt"):
        user_parts.append(f"Shared style/direction: {working['prompt']}")

    cast_block = _format_cast_block(working, box_index=idx)
    if cast_block:
        user_parts.append(cast_block)
    ref_block = _format_ref_descriptions(working)
    if ref_block:
        user_parts.append(ref_block)

    if prev_indices:
        prev_lines = ["Live preceding clips (most recent last):"]
        for p_idx in prev_indices:
            p_box = boxes[p_idx]
            p_beat = str(p_box.get("beat") or "").strip()
            p_end = str(p_box.get("ending_summary") or "").strip()
            p_prompt = str(p_box.get("prompt") or "").strip()
            if len(p_prompt) > 400:
                p_prompt = p_prompt[:400].rstrip() + "..."
            pieces = [f"- Clip {p_idx + 1} ({p_box.get('id')})"]
            if p_beat:
                pieces.append(f"beat: {p_beat}")
            if p_end:
                pieces.append(f"ending: {p_end}")
            if p_prompt:
                pieces.append(f"prompt: {p_prompt}")
            prev_lines.append(" | ".join(pieces))
        user_parts.append("\n".join(prev_lines))

    frames = int(box.get("frames") or 107)
    dur_s = round(frames / FPS, 2)
    transition_desc = (
        "Starts a new scene" if box.get("new_scene")
        else ("Starts with a camera cut within the same scene" if is_fresh and immediate_prev_idx is not None
              else ("Opening clip" if is_fresh else "Continues seamlessly from the immediately preceding clip"))
    )
    join_note = (box.get("join") or {}).get("note") if isinstance(box.get("join"), dict) else ""
    clip_lines = [
        f"Target clip: Clip {idx + 1} ({box_id}), {dur_s}s ({frames} frames). {transition_desc}.",
    ]
    if join_note:
        clip_lines.append(f"Join cue: {join_note}")
    beat_text = str(box.get("beat") or "").strip()
    if beat_text:
        clip_lines.append(f"Beat to expand: {beat_text}")
    else:
        clip_lines.append("Beat: (empty — propose the natural next beat from the premise and preceding clips)")
    if clean_instruction:
        current_prompt = str(box.get("prompt") or "").strip()
        if current_prompt:
            clip_lines.append(f"Current clip prompt:\n{current_prompt}")
        clip_lines.append(
            f"User revision instruction (overrides original premise — apply directly and return the full rewritten prompt): {clean_instruction}"
        )
        if update_premise:
            clip_lines.append("Update the 'premise' field so the Story Premise matches this revised direction.")
    if box.get("first"):
        clip_lines.append(f"First frame reference: @{box['first']}")
    if box.get("last"):
        clip_lines.append(f"Last frame reference: @{box['last']}")
    user_parts.append("\n".join(clip_lines))

    if next_idx is not None:
        next_beat = str(boxes[next_idx].get("beat") or "").strip()
        if next_beat:
            user_parts.append(f"Upcoming next clip beat (for smooth flow only; do not play it yet): {next_beat}")

    images = [img for img in story["idea_images"] if isinstance(img, dict)]
    if immediate_prev_idx is not None:
        prev_frame = _previous_rendered_frame(str(boxes[immediate_prev_idx].get("id") or ""), backend_ctx)
        if prev_frame is not None:
            images.append(prev_frame)

    user = "\n\n".join(user_parts)
    first_reply = await _call_backend(
        system,
        user,
        images,
        ctx=backend_ctx,
        response_format=response_format,
        seed_offset=0,
    )
    parsed_clip = _parse_clip_reply(first_reply)
    used_prose_fallback = False

    if parsed_clip is None:
        retry_user = user + f"\n\nPlease reply with ONLY a valid JSON object: {json_example}."
        retry_reply = await _call_backend(
            system,
            retry_user,
            images,
            ctx=backend_ctx,
            response_format=response_format,
            seed_offset=1,
        )
        parsed_clip = _parse_clip_reply(retry_reply)
        if parsed_clip is None:
            prose = _clean_prose(retry_reply) or _clean_prose(first_reply)
            if not prose or (prose.lstrip().startswith(("{", "[")) and isinstance(_extract_json(prose), (dict, list))):
                raise ValueError(f"Model returned an unusable reply for clip {box_id}.")
            used_prose_fallback = True
            notes.append("Model returned plain prose after retry; accepted directly as clip prompt.")
            parsed_clip = {
                "prompt": prose,
                "beat": "",
                "premise": "",
                "ending_summary": "",
                "cast": [],
                "place": "",
                "sound_note": "",
            }

    allowed, shared = _allowed_slots(working, box, backend_ctx)
    raw_prompt = parsed_clip["prompt"]
    sound_note = parsed_clip["sound_note"]
    if sound_note and sound_note.casefold() not in raw_prompt.casefold() and "overall_soundscape:" not in raw_prompt:
        raw_prompt = f"{raw_prompt}\n\nSound: {sound_note}"
    prompt_text = _sanitize_mentions(raw_prompt, allowed, shared, notes=notes)

    final_prompt, cast_map, schedule = _apply_cast_bindings(
        working,
        box,
        idx,
        prompt_text,
        parsed_clip["cast"],
        parsed_clip["place"],
        allowed,
        shared,
    )

    ending_summary = parsed_clip["ending_summary"]
    box["prompt"] = final_prompt
    box["ending_summary"] = ending_summary
    box["story_outdated"] = False
    box["prompt_origin"] = "ai"
    if clean_instruction and parsed_clip.get("beat"):
        box["beat"] = parsed_clip["beat"]
    if update_premise and parsed_clip.get("premise"):
        story["premise"] = parsed_clip["premise"]
        working["story"] = story
    if cast_map:
        box["cast"] = cast_map
    elif "subject_definitions:" not in final_prompt:
        box.pop("cast", None)
    if schedule is not None:
        box["schedule"] = schedule

    return {
        "timeline": working,
        "box_id": box_id,
        "prompt": final_prompt,
        "beat": str(box.get("beat") or ""),
        "premise": str((working.get("story") or {}).get("premise") or ""),
        "ending_summary": ending_summary,
        "cast": parsed_clip["cast"],
        "place": parsed_clip["place"],
        "sound_note": sound_note,
        "used_prose_fallback": used_prose_fallback,
        "skipped": False,
        "notes": notes,
    }


async def ripple_downstream(
    timeline_dict: dict,
    from_box_id: str,
    *,
    rendered_ids=(),
    include_protected: bool = False,
    all_later: bool = False,
    backend_ctx=None,
) -> dict:
    """Rewrite eligible downstream `story_outdated` clips without cascade-blocking on single failures."""
    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    boxes = working.get("boxes")
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")
    if _box_index_by_id(working, from_box_id) is None:
        raise ValueError(f"Clip {from_box_id!r} was not found in the timeline.")

    rendered_set = {str(rid) for rid in (rendered_ids or ())}
    downstream = _downstream_indices(working, from_box_id, all_later=all_later)
    target_indices = [idx for idx in downstream if bool(boxes[idx].get("story_outdated"))]

    updated = []
    skipped = []
    failed = []
    notes = []
    job = _ctx_get(backend_ctx, "job")

    for step, idx in enumerate(target_indices, 1):
        box = working["boxes"][idx]
        bid = str(box.get("id") or f"box{idx + 1}")
        is_manual = box.get("prompt_origin") == "manual"
        is_rendered = bid in rendered_set

        if not include_protected and (is_manual or is_rendered):
            reason = (
                "manual_and_rendered"
                if (is_manual and is_rendered)
                else ("manual" if is_manual else "rendered")
            )
            skipped.append({"box_id": bid, "reason": reason, "manual": is_manual, "rendered": is_rendered})
            notes.append(f"Skipped clip {idx + 1} ({bid}): protected ({reason}).")
            continue

        if job is not None:
            job.report(f"Updating downstream clip {idx + 1} ({step} of {len(target_indices)})...")

        try:
            res = await expand_clip(working, bid, backend_ctx=backend_ctx, force=True)
            working = res["timeline"]
            updated.append(bid)
            notes.extend(res.get("notes") or [])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            failed.append({"box_id": bid, "error": str(exc)})
            notes.append(
                f"Clip {idx + 1} ({bid}): failed to update ({exc}); kept existing prompt and continued with following clips."
            )

    return {
        "timeline": working,
        "updated": updated,
        "skipped": skipped,
        "failed": failed,
        "notes": notes,
    }


def _resolve_timeline_from_body(body: dict) -> tuple[dict, str | None]:
    project_id = str(body.get("project_id") or "").strip()
    raw_timeline = body.get("timeline")
    raw_seq = body.get("sequence")
    sequence = raw_seq.strip() if isinstance(raw_seq, str) and raw_seq.strip() else None

    if raw_timeline is None and project_id:
        current = project_store.load_current(project_id)
        if current is None:
            raise ValueError(f"Project {project_id!r} not found.")
        raw_timeline = current.get("timeline")
        if sequence is None:
            cur_seq = current.get("sequence")
            sequence = cur_seq.strip() if isinstance(cur_seq, str) and cur_seq.strip() else None
    elif sequence is None and project_id:
        current = project_store.load_current(project_id)
        if isinstance(current, dict):
            cur_seq = current.get("sequence")
            sequence = cur_seq.strip() if isinstance(cur_seq, str) and cur_seq.strip() else None

    if sequence is None:
        snapshot = _resolve_snapshot_from_body(body)
        sequence = _resolve_sequence_from_snapshot(snapshot, body.get("timeline_id"))

    if isinstance(raw_timeline, str):
        try:
            raw_timeline = json.loads(raw_timeline)
        except json.JSONDecodeError as err:
            raise ValueError(f"timeline JSON could not be parsed: {err.msg}") from None
    if not isinstance(raw_timeline, dict):
        raise ValueError("Request needs a timeline JSON object (or a valid project_id).")
    return raw_timeline, sequence


def _resolve_snapshot_from_body(body: dict) -> dict | None:
    for key in ("snapshot", "prompt"):
        val = body.get(key)
        if isinstance(val, dict):
            return val
    workflow = body.get("workflow")
    if isinstance(workflow, dict):
        if isinstance(workflow.get("workflow_api"), dict):
            return workflow["workflow_api"]
        if any(isinstance(v, dict) and "class_type" in v for v in workflow.values()):
            return workflow
    project_id = str(body.get("project_id") or "").strip()
    if project_id:
        snap = project_store.load_workflow_snapshot(project_id)
        if isinstance(snap, dict) and isinstance(snap.get("workflow_api"), dict):
            return snap["workflow_api"]
    return None


class WriterJob:
    """One background Story job (`outline`, `expand`, `ripple`, or `still_prompts`)."""

    def __init__(self, kind: str, project_id: str = "", request_id: str | None = None, client: str = ""):
        self.id = secrets.token_urlsafe(12)
        self.kind = kind
        self.project_id = project_id
        self.request_id = str(request_id).strip() if request_id else ""
        self.client = str(client or "")
        self.state = "running"
        self.progress = f"Starting {kind}..."
        self.notes = []
        self.result = None
        self.error = None
        self.task = None
        self.ended = None
        self.ctx = None
        self.comfy = None
        self.still_plan = None

    def report(self, message: str):
        self.progress = str(message)

    def view(self) -> dict:
        payload = {
            "id": self.id,
            "kind": self.kind,
            "state": self.state,
            "progress": self.progress,
            "notes": list(self.notes),
        }
        if self.project_id:
            payload["project_id"] = self.project_id
        if self.request_id:
            payload["request_id"] = self.request_id
        if self.kind == "still_prompts" and isinstance(self.still_plan, dict) and "source" in self.still_plan:
            payload["source"] = copy.deepcopy(self.still_plan["source"])
        if self.result is not None:
            payload["result"] = self.result
        if self.error is not None:
            payload["error"] = self.error
        return payload


class WriterJobs:
    """Manages active & recent Story jobs (`outline`, `expand`, `ripple`, `check`, `still_prompts`)."""

    def __init__(self, keep: int = KEEP_SECONDS, comfy=None):
        self.keep = keep
        self.comfy = comfy or story_vram.Comfy()
        self.jobs: dict[str, object] = {}
        self.updated = lambda job: None

    def forget(self):
        now = time.monotonic()
        self.jobs = {
            jid: job for jid, job in self.jobs.items()
            if job.ended is None or now - job.ended < self.keep
        }

    def busy(self):
        running = next((job for job in self.jobs.values() if job.state == "running"), None)
        if running is not None:
            return {"ok": False, "error": BUSY}
        return None

    def _build_ctx(self, body: dict, job: WriterJob, sequence: str | None) -> dict:
        return {
            "snapshot": _resolve_snapshot_from_body(body),
            "timeline_id": body.get("timeline_id"),
            "settings": body.get("settings") if isinstance(body.get("settings"), dict) else None,
            "comfy": self.comfy,
            "job": job,
            "sequence": sequence,
            "connected_images": body.get("connected_images"),
            "connected_audios": body.get("connected_audios"),
            "connected_videos": body.get("connected_videos"),
        }

    def _launch(self, kind: str, project_id: str, coro_factory, *, request_id=None, client="", extra_setup=None):
        job = WriterJob(kind, project_id=project_id, request_id=request_id, client=client)
        job.comfy = self.comfy
        if callable(extra_setup):
            extra_setup(job)
        self.jobs[job.id] = job

        async def _runner():
            try:
                result = await coro_factory(job)
                if isinstance(result, dict):
                    for note in result.get("notes") or ():
                        if note not in job.notes:
                            job.notes.append(note)
                job.result = result
                partial = bool(isinstance(result, dict) and result.get("failed"))
                job.state = "partial" if partial else "done"
                job.progress = "Done with warnings." if partial else "Done."
            except asyncio.CancelledError:
                job.state = "cancelled"
                job.progress = "Cancelled."
            except ValueError as err:
                job.state = "failed"
                job.error = str(err)
                job.progress = "Failed."
            except Exception:
                logging.error("H3 Story writer (%s) failed.\n%s", kind, traceback.format_exc())
                job.state = "failed"
                job.error = "Story writer failed unexpectedly; check the ComfyUI console for details."
                job.progress = "Failed."
            finally:
                job.ended = time.monotonic()
                self.updated(job)

        job.task = asyncio.get_running_loop().create_task(_runner())
        return {"ok": True, "job": job.id, "kind": kind}

    def start_outline(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The outline request must be a JSON object.")
            tl, sequence = _resolve_timeline_from_body(body)
            total_seconds = float(0 if body.get("total_seconds") is None else body.get("total_seconds"))
            context_frames = int(39 if body.get("context_frames") is None else body.get("context_frames"))
            if total_seconds < 0:
                raise ValueError("total_seconds must be non-negative.")
            if context_frames < 0:
                raise ValueError("context_frames must be non-negative.")
        except (ValueError, TypeError) as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()
        return self._launch(
            "outline",
            project_id,
            lambda job: outline(
                tl,
                total_seconds=total_seconds,
                context_frames=context_frames,
                backend_ctx=self._build_ctx(body, job, sequence),
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )

    def start_expand(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The expand request must be a JSON object.")
            tl, sequence = _resolve_timeline_from_body(body)
            box_id = str(body.get("box_id") or "").strip()
            if not box_id:
                raise ValueError("box_id is required.")
            force = bool(body.get("force", False))
            instruction = str(body.get("instruction") or "").strip()
            update_premise = bool(body.get("update_premise", False))
        except (ValueError, TypeError) as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()
        return self._launch(
            "expand",
            project_id,
            lambda job: expand_clip(
                tl,
                box_id,
                backend_ctx=self._build_ctx(body, job, sequence),
                force=force,
                instruction=instruction,
                update_premise=update_premise,
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )

    def start_ripple(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The ripple request must be a JSON object.")
            tl, sequence = _resolve_timeline_from_body(body)
            from_box_id = str(body.get("from_box_id") or "").strip()
            if not from_box_id:
                raise ValueError("from_box_id is required.")
            include_protected = bool(body.get("include_protected", False))
            all_later = bool(body.get("all_later", False))
            raw_rendered = body.get("rendered_ids")
            rendered_ids = set(str(r) for r in raw_rendered) if isinstance(raw_rendered, (list, tuple, set)) else set()
            rendered_ids |= _rendered_box_ids_from_sequence(sequence)
        except (ValueError, TypeError) as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()
        return self._launch(
            "ripple",
            project_id,
            lambda job: ripple_downstream(
                tl,
                from_box_id,
                rendered_ids=rendered_ids,
                include_protected=include_protected,
                all_later=all_later,
                backend_ctx=self._build_ctx(body, job, sequence),
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )

    def start_check(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        if self.comfy.busy():
            return {"ok": False, "error": story_check.RENDERING}
        try:
            if not isinstance(body, dict):
                raise ValueError("The check request must be a JSON object.")
            ctx = story_check.read(
                body.get("prompt"),
                body.get("story"),
                body.get("boxes"),
                timeline_id=body.get("timeline_id") or body.get("timeline"),
                settings=body.get("settings"),
                sequence=body.get("sequence"),
            )
        except ValueError as err:
            return {"ok": False, "error": str(err)}
        job = story_check.CheckJob(ctx, str(body.get("client") or ""), str(body.get("project_id") or body.get("graph") or ""))
        job.agent_request_id = str(body.get("request_id") or "").strip() or None
        job.updated = lambda item: self.updated(item)
        self.jobs[job.id] = job
        job.task = asyncio.get_running_loop().create_task(story_check.run(self, job))
        return {"ok": True, "job": job.id, "timeline": ctx.timeline_id, "kind": "check"}

    def start_still_prompts(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The still prompt request must be a JSON object.")
            ctx, prepared = still_prompt_preparation.read(body)
        except ValueError as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()

        def _setup(job):
            job.ctx = ctx
            job.still_plan = prepared
            job.report("Preparing still prompts...")

        started = self._launch(
            "still_prompts",
            project_id,
            lambda job: still_prompt_preparation.convert(job, ctx),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
            extra_setup=_setup,
        )
        started["timeline"] = ctx.timeline_id
        return started

    def poll(self, job_id: str, *, request_id: str | None = None) -> dict | None:
        self.forget()
        job = self.jobs.get(job_id) if job_id else None
        if job is None and request_id:
            target_req = str(request_id).strip()
            for candidate in reversed(list(self.jobs.values())):
                cand_req = getattr(candidate, "request_id", None) or getattr(candidate, "agent_request_id", None)
                if cand_req and cand_req == target_req:
                    job = candidate
                    break
        return job.view() if job is not None else None

    def cancel(self, job_id: str) -> dict | None:
        job = self.jobs.get(job_id)
        if job is None:
            return None
        if job.state != "running" or job.task is None or getattr(job, "releasing", False):
            return {"ok": False}
        job.task.cancel()
        return {"ok": True}


WRITER_JOBS = WriterJobs()
