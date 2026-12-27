"""Timeline/slot context helpers, mention sanitization, and text extraction."""

import copy
import json
from .. import prompt_fields
import re
from .. import timeline as rules
from .. import story_backend
from .schemas import (
    MAX_PLANNED_BOXES,
    MAX_TOTAL_SECONDS,
    VALID_DIALOGUE_MODES,
    VALID_PACINGS,
    VALID_PROMPT_DETAILS,
    _DOUBLE_COMMA,
    _EMPTY_PARENS,
    _FENCE,
    _MULTI_SPACE,
    _SPACE_BEFORE_PUNCT,
    _THINK_BLOCK,
    _THINK_CLOSE,
)

def _ctx_get(ctx, key, default=None):
    if ctx is None:
        return default
    if isinstance(ctx, dict):
        return ctx.get(key, default)
    return getattr(ctx, key, default)


def _clamp_story_int(value, lo: int, hi: int, default: int = 0) -> int:
    if value is None or value == "" or isinstance(value, bool):
        return default
    try:
        num = round(float(value))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, int(num)))


def _normalize_choice(value, allowed: tuple[str, ...], default: str) -> str:
    if not isinstance(value, str):
        return default
    cleaned = value.strip().lower()
    return cleaned if cleaned in allowed else default


def _story_meta(timeline_dict: dict) -> dict:
    raw = timeline_dict.get("story")
    if not isinstance(raw, dict):
        raw = {}
    idea_images = raw.get("idea_images")
    sanitized_idea_images = (
        [rules.sanitize_idea_image(item) for item in idea_images if isinstance(item, dict)]
        if isinstance(idea_images, list)
        else []
    )
    return {
        "title": str(raw.get("title") or ""),
        "premise": str(raw.get("premise") or ""),
        "rules": str(raw.get("rules") or ""),
        "format": str(raw.get("format") or ""),
        "template": str(raw.get("template") or ""),
        "idea_images": sanitized_idea_images,
        "continuity_notes": str(raw.get("continuity_notes") or ""),
        "total_seconds": _clamp_story_int(raw.get("total_seconds"), 0, MAX_TOTAL_SECONDS, 0),
        "pacing": _normalize_choice(raw.get("pacing"), VALID_PACINGS, "auto"),
        "clip_count": _clamp_story_int(raw.get("clip_count"), 0, MAX_PLANNED_BOXES, 0),
        "dialogue_mode": _normalize_choice(raw.get("dialogue_mode"), VALID_DIALOGUE_MODES, "auto"),
        "dialogue_language": str(raw.get("dialogue_language") or ""),
        "audio_mood": str(raw.get("audio_mood") or ""),
        "prompt_detail": _normalize_choice(raw.get("prompt_detail"), VALID_PROMPT_DETAILS, "standard"),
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


def _wired_images_from_snapshot(snapshot, timeline_id=None) -> set[str] | None:
    if not isinstance(snapshot, dict):
        return None
    node = story_backend._find_timeline_node(snapshot, timeline_id)
    if not isinstance(node, dict):
        return None
    inputs = node.get("inputs")
    if not isinstance(inputs, dict):
        return set()
    wired = set()
    for key, val in inputs.items():
        if rules.is_picture_slot(key) and isinstance(val, (list, tuple)) and len(val) == 2:
            wired.add(key)
    return wired


def _active_picture_slots(
    timeline_dict: dict,
    existing_pictures=None,
    backend_ctx=None,
) -> set[str]:
    """Return active image slots backed by real project/connected pictures (never hallucinated image1..16)."""
    disabled = set(timeline_dict.get("disabled_refs") or [])
    slots: set[str] = set()
    if existing_pictures is not None:
        for item in existing_pictures:
            if isinstance(item, str):
                cleaned = item.strip().lstrip("@")
                if rules.is_picture_slot(cleaned):
                    slots.add(cleaned)
            elif isinstance(item, dict):
                cleaned = str(item.get("slot") or "").strip().lstrip("@")
                if rules.is_picture_slot(cleaned):
                    slots.add(cleaned)
    for pic in timeline_dict.get("pictures") or []:
        if isinstance(pic, dict):
            cleaned = str(pic.get("slot") or "").strip().lstrip("@")
            if rules.is_picture_slot(cleaned):
                slots.add(cleaned)
    for ref in timeline_dict.get("refmods") or []:
        if isinstance(ref, dict):
            cleaned = str(ref.get("slot") or "").strip().lstrip("@")
            if rules.is_picture_slot(cleaned):
                slots.add(cleaned)
    for slot in (timeline_dict.get("reference_descriptions") or {}).keys():
        if isinstance(slot, str) and rules.is_picture_slot(slot):
            slots.add(slot)
    for slot in (timeline_dict.get("reference_replacements") or {}).keys():
        if isinstance(slot, str) and rules.is_picture_slot(slot):
            slots.add(slot)
    bible = timeline_dict.get("bible")
    if isinstance(bible, dict):
        for entity in bible.get("entities") or []:
            if not isinstance(entity, dict):
                continue
            for p in entity.get("pictures") or []:
                if isinstance(p, str) and rules.is_picture_slot(p):
                    slots.add(p)
            for look in entity.get("looks") or []:
                if isinstance(look, dict):
                    for p in look.get("pictures") or []:
                        if isinstance(p, str) and rules.is_picture_slot(p):
                            slots.add(p)
    if backend_ctx is not None:
        conn_images = _ctx_get(backend_ctx, "connected_images")
        if conn_images is not None:
            for s in conn_images:
                cleaned = str(s or "").strip().lstrip("@")
                if rules.is_picture_slot(cleaned):
                    slots.add(cleaned)
        refs = _ctx_get(backend_ctx, "references")
        if refs is not None:
            for s in refs:
                cleaned = str(s or "").strip().lstrip("@")
                if rules.is_picture_slot(cleaned):
                    slots.add(cleaned)
        wired = _wired_images_from_snapshot(_ctx_get(backend_ctx, "snapshot"), _ctx_get(backend_ctx, "timeline_id"))
        if wired:
            slots.update(wired)
    return {s for s in slots if not rules.reference_disabled(s, disabled)}


def _allowed_slots(timeline_dict: dict, box: dict, ctx) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Return (allowed_by_kind, shared_by_kind) slot sets for deterministic mention sanitization."""
    disabled = set(timeline_dict.get("disabled_refs") or [])

    conn_images = _ctx_get(ctx, "connected_images")
    conn_audios = _ctx_get(ctx, "connected_audios")
    conn_videos = _ctx_get(ctx, "connected_videos")
    explicit_refs = _ctx_get(ctx, "references")
    wired_images = _wired_images_from_snapshot(_ctx_get(ctx, "snapshot"), _ctx_get(ctx, "timeline_id"))

    if conn_images is not None:
        images = set(conn_images)
    elif explicit_refs is not None:
        images = {str(s).strip().lstrip("@") for s in explicit_refs if isinstance(s, str) and str(s).strip().lstrip("@").startswith("image")}
    elif wired_images is not None:
        images = set(wired_images)
    elif "pictures" in timeline_dict:
        # Timeline explicitly tracks picture slots (e.g. Studio project with uploaded/disabled refs):
        # never fall back to phantom image1..image16 slots that do not exist.
        images = set()
    else:
        images = set(rules.IMAGE_SLOTS)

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


_DANGLING_REF_CLAUSE_RE = re.compile(
    r"[ \t]*;[ \t]*(?:(?:appearance|environment|style|audio|voice|motion|character|prop|scene)[ \t]+)?reference[ \t]*:[ \t]*(?=[;\n\)]|$)",
    re.IGNORECASE,
)


_DANGLING_BARE_REF_RE = re.compile(
    r"\b(?:appearance|environment|style|audio|voice)[ \t]+reference[ \t]*:[ \t]*(?=[;\n\)]|$)",
    re.IGNORECASE,
)


def _sanitize_mentions(
    text: str,
    allowed: dict[str, set[str]],
    shared: dict[str, set[str]],
    *,
    notes: list[str],
    max_videos: int | None = None,
) -> str:
    """Strip unknown @slots and trim over-limit image/audio/video refs cleanly with warning notes (never raises)."""
    kept = {
        "image": set(shared.get("image") or ()),
        "audio": set(shared.get("audio") or ()),
        "video": set(shared.get("video") or ()),
    }
    limits = {
        "image": rules.MAX_REF_IMAGES,
        "audio": rules.MAX_REF_AUDIOS,
        "video": rules.MAX_REF_VIDEOS if max_videos is None else max(0, int(max_videos)),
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
        cleaned = _DANGLING_REF_CLAUSE_RE.sub("", cleaned)
        cleaned = _DANGLING_BARE_REF_RE.sub("", cleaned)
        cleaned = _EMPTY_PARENS.sub("", cleaned)
        cleaned = _DOUBLE_COMMA.sub(",", cleaned)
        cleaned = _SPACE_BEFORE_PUNCT.sub(r"\1", cleaned)
        cleaned = _MULTI_SPACE.sub(" ", cleaned)
        cleaned = re.sub(r"\(\s*,\s*", "(", cleaned)
        cleaned = re.sub(r",\s*\)", ")", cleaned)
        cleaned = re.sub(r"[ \t]*;[ \t]*(?=\n|$)", "", cleaned)
        cleaned = "\n".join(line.strip() for line in cleaned.splitlines()).strip()

    if stripped_unknown:
        tags = ", ".join(f"@{s}" for s in stripped_unknown)
        notes.append(f"Removed unknown reference(s) {tags} instead of failing the clip.")
    if trimmed_over_limit:
        tags = ", ".join(f"@{s}" for s in trimmed_over_limit)
        notes.append(f"Trimmed over-limit reference(s) {tags} to stay within H3's per-clip slot limit.")
    return _close_dialogue_tags(cleaned)


_SHOT_CLOCK_RE = re.compile(r"^At\s+\d+:[0-5]\d\.\d{3},\s*", re.IGNORECASE)


_BARE_SOUND_BLOCK_RE = re.compile(
    r"(?m)(?:^|\n)[ \t]*Sound:[ \t]*([^\n]+(?:\n(?![A-Za-z_]+:|\[Shot \d+\]|[ \t]*Sound:|[ \t]*$)[^\n]+)*)"
)


_INLINE_CUE_PREFIX_RE = re.compile(
    r"(?<=[.!?])[ \t]+(?=(?:"
    + "|".join(
        re.escape(f["prefix"]).replace(r"\ N", r" [1-9]\d*") + (r"(?: [1-9]\d*)?" if f["repeatable"] else "")
        for f in prompt_fields.SHOT_FIELDS
    )
    + r"):[ \t]*)"
)


_DEF_LABEL_RE = re.compile(
    r"^[ \t]*(<(?:Subject|Picture|Video|Audio)\s+[1-9]\d*>|@(?:image|video_audio|video|audio)[1-9]\d*)\s+is\b",
    re.M,
)


_BARE_TARGET_TOKEN_RE = re.compile(r"^(Subject|Picture|Video|Audio)\s+([1-9]\d*)$", re.IGNORECASE)


_RETENTION_TARGET_RE = re.compile(
    r"^[ \t]*(?:<(Subject|Picture|Video|Audio)\s+([1-9]\d*)>|(Subject|Picture|Video|Audio)\s+([1-9]\d*)\b|(@(?:image|video_audio|video|audio)[1-9]\d*)\b)",
    re.M | re.IGNORECASE,
)


_SYNTH_RETENTION_BOILERPLATE_RE = re.compile(
    r"(?::\s*(?:fully_preserved\s*-\s*(?:Retains the defined appearance and traits of <Subject [1-9]\d*>\.|Preserves the defined visual reference\.)|"
    r"reference\s*-\s*Guides the target audio according to its defined role\.)|"
    r"\bmaintains consistent appearance and identity across shots?\b[^\n]*)\s*$",
    re.IGNORECASE,
)


def _normalize_retention_target(raw: str) -> str:
    cleaned = _clean_single_line(raw)
    if not cleaned:
        return ""
    m = _BARE_TARGET_TOKEN_RE.fullmatch(cleaned)
    if m:
        return f"<{m.group(1).capitalize()} {int(m.group(2))}>"
    m_bracket = re.fullmatch(r"<(Subject|Picture|Video|Audio)\s+([1-9]\d*)>", cleaned, re.IGNORECASE)
    if m_bracket:
        return f"<{m_bracket.group(1).capitalize()} {int(m_bracket.group(2))}>"
    return cleaned


def _clean_single_line(text) -> str:
    if not isinstance(text, str):
        return ""
    return re.sub(r"\s+", " ", text).strip()

