"""Prompt formatting blocks, rendered-frame context, and outline reply parsing."""

from ..timing import FPS
import copy
from .. import nodes
import os
from .. import timeline as rules
from .. import store
from .. import story_backend
from .. import story_bible
from .. import story_check
from .schemas import (
    MAX_CONTEXT_REF_IMAGES,
    MAX_PLANNED_BOXES,
    _BULLET_PREFIX,
    _VALID_JOINS,
    _box_visible_frames,
)
from .context import (
    _active_picture_slots,
    _clean_prose,
    _clean_single_line,
    _ctx_get,
    _extract_json,
    _story_meta,
)
from .cast_mutations import (
    _apply_cast_mutations,
    _cast_entities,
    _entity_look_for_box,
    _normalize_cast_updates,
)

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


def _format_cast_block(
    timeline_dict: dict,
    box_index: int | None = None,
    *,
    include_refs: bool = True,
    show_empty_hint: bool = False,
) -> str:
    entities = _cast_entities(timeline_dict)
    style_look = story_bible.style(timeline_dict.get("bible")).strip()
    lines = []
    if style_look:
        lines.append(f"Visual style (Cast/Bible): {style_look}")
    if not entities:
        if show_empty_hint:
            lines.append("Cast & Locations: (empty — create characters, places, and key props via cast_updates.upsert)")
        return "\n".join(lines)
    boxes = timeline_dict.get("boxes") or []
    lines.append("Cast & Locations:")
    for entity in entities:
        if box_index is not None:
            desc, pics = _entity_look_for_box(entity, boxes, box_index)
        else:
            desc = str(entity.get("description") or "").strip()
            pics = [p for p in (entity.get("pictures") or []) if isinstance(p, str)]
        parts = [f"- [{entity['id']}] {entity.get('name', entity['id'])} ({entity.get('kind', 'character')})"]
        if include_refs and pics:
            parts.append("refs: " + ", ".join(f"@{p}" for p in pics))
        if desc:
            parts.append(desc)
        if entity.get("voice"):
            parts.append(f"voice: {entity['voice']}")
        if include_refs and entity.get("voice_clip"):
            parts.append(f"voice clip: @{entity['voice_clip']}")
        lines.append(" | ".join(parts))
    return "\n".join(lines)


def _format_story_direction_block(story: dict) -> str:
    lines = []
    d_mode = story.get("dialogue_mode") or "auto"
    d_lang = str(story.get("dialogue_language") or "").strip()
    audio_mood = str(story.get("audio_mood") or "").strip()
    if d_mode == "none":
        lines.append("- Dialogue mode: NONE (strictly silent / zero spoken dialogue lines or <d> tags).")
    elif d_mode == "minimal":
        lines.append("- Dialogue mode: MINIMAL (mostly visual storytelling; use brief spoken lines only when essential).")
    elif d_mode == "dialogue":
        lines.append("- Dialogue mode: DIALOGUE-DRIVEN (include natural character dialogue in shots using <d> tags).")
    if d_lang:
        lines.append(f"- Spoken language: {d_lang} (use [{d_lang}] inside <d> tags).")
    if audio_mood:
        lines.append(f"- Audio & music mood: {audio_mood}")
    if not lines:
        return ""
    return "Dialogue & Audio Direction:\n" + "\n".join(lines)


def _format_audio_clips_block(timeline_dict: dict) -> str:
    disabled = set(timeline_dict.get("disabled_refs") or [])
    clips = timeline_dict.get("audio_clips") or []
    lines = []
    for clip in clips:
        if not isinstance(clip, dict):
            continue
        slot = str(clip.get("slot") or "").strip()
        if slot and rules.reference_disabled(slot, disabled):
            continue
        title = str(
            clip.get("title")
            or clip.get("description")
            or clip.get("label")
            or clip.get("name")
            or (clip.get("file") or {}).get("filename")
            or ""
        ).strip()
        start = clip.get("start")
        label = f"@{slot}" if slot else (title or "Audio clip")
        parts = [f"- {label}"]
        if title and slot:
            parts.append(title)
        if isinstance(start, (int, float)):
            parts.append(f"starts at {round(float(start) / FPS, 2)}s")
        lines.append(" | ".join(parts))
    if not lines:
        return ""
    return "Timeline audio clips:\n" + "\n".join(lines[:16])


def _format_timed_text_block(timeline_dict: dict) -> str:
    lines = []
    tt = timeline_dict.get("timed_text")
    entries = []
    if isinstance(tt, list):
        entries = tt
    elif isinstance(tt, dict):
        raw_entries = tt.get("lines") or tt.get("entries") or tt.get("segments") or tt.get("cues") or []
        if isinstance(raw_entries, list):
            entries = raw_entries
    for entry in entries[:25]:
        if not isinstance(entry, dict):
            continue
        txt = str(entry.get("text") or entry.get("line") or "").strip()
        if not txt:
            continue
        t0 = entry.get("start") if entry.get("start") is not None else entry.get("start_s")
        t1 = entry.get("end") if entry.get("end") is not None else entry.get("end_s")
        if t0 is None and isinstance(entry.get("start_frame"), (int, float)):
            t0 = round(float(entry["start_frame"]) / FPS, 2)
        stamp = f"[{t0}–{t1}s] " if t0 is not None and t1 is not None else (f"[{t0}s] " if t0 is not None else "")
        lines.append(f"- {stamp}{txt}")
    for lane in timeline_dict.get("text_lanes") or []:
        if not isinstance(lane, dict) or len(lines) >= 25:
            continue
        lane_name = str(lane.get("name") or lane.get("kind") or "Text").strip()
        for item in (lane.get("items") or lane.get("cues") or [])[:15]:
            if not isinstance(item, dict) or len(lines) >= 25:
                continue
            txt = str(item.get("text") or "").strip()
            if txt:
                lines.append(f"- ({lane_name}) {txt}")
    if not lines:
        return ""
    joined = "\n".join(lines)
    if len(joined) > 1500:
        joined = joined[:1500].rstrip() + "..."
    return "Timed text / lyrics cues:\n" + joined


def _format_available_pictures_block(timeline_dict: dict, backend_ctx=None) -> str:
    active = sorted(_active_picture_slots(timeline_dict, backend_ctx=backend_ctx))
    if not active:
        return "Available reference picture slots: NONE (do NOT invent @imageN slots; leave entity pictures as [])."
    titles = {}
    for pic in timeline_dict.get("pictures") or []:
        if isinstance(pic, dict) and isinstance(pic.get("slot"), str):
            titles[pic["slot"]] = str(pic.get("title") or "").strip()
    descs = timeline_dict.get("reference_descriptions") if isinstance(timeline_dict.get("reference_descriptions"), dict) else {}
    lines = ["Available reference picture slots (ONLY use these exact @imageN slots):"]
    for slot in active:
        parts = [f"- @{slot}"]
        if titles.get(slot):
            parts.append(titles[slot])
        entry = descs.get(slot)
        if isinstance(entry, dict) and entry.get("text"):
            parts.append(str(entry["text"]).strip()[:180])
        lines.append(" | ".join(parts))
    return "\n".join(lines)


def _has_idea_image_source(item: dict) -> bool:
    file_dict = item.get("file")
    if isinstance(file_dict, dict) and isinstance(file_dict.get("filename"), str) and file_dict["filename"].strip():
        return True
    filename = item.get("filename")
    if isinstance(filename, str) and filename.strip():
        return True
    if rules.is_valid_data_image_url(item.get("url")):
        return True
    if isinstance(item.get("pin"), dict) and isinstance(item.get("body"), dict):
        return True
    return False


def _collect_prompt_images(timeline_dict: dict, backend_ctx=None, *, extra_images=()) -> list[dict]:
    story = _story_meta(timeline_dict)
    images = []
    for img in story["idea_images"]:
        if not isinstance(img, dict):
            continue
        cleaned = rules.sanitize_idea_image(img)
        if _has_idea_image_source(cleaned):
            images.append(cleaned)
    ctx_settings = _ctx_get(backend_ctx, "settings")
    allow_pictures = True
    if isinstance(ctx_settings, dict) and ctx_settings.get("pictures") is False:
        allow_pictures = False
    if allow_pictures:
        disabled = set(timeline_dict.get("disabled_refs") or [])
        added = 0
        for pic in timeline_dict.get("pictures") or []:
            if added >= MAX_CONTEXT_REF_IMAGES:
                break
            if not isinstance(pic, dict):
                continue
            slot = str(pic.get("slot") or "").strip()
            if not slot or rules.reference_disabled(slot, disabled):
                continue
            file_dict = pic.get("file")
            if not isinstance(file_dict, dict) or not file_dict.get("filename"):
                continue
            title = str(pic.get("title") or "").strip()
            label = f"@{slot} ({title})" if title else f"@{slot}"
            images.append({"label": label, "file": copy.deepcopy(file_dict)})
            added += 1
    for img in extra_images or ():
        if isinstance(img, dict):
            images.append(img)
    return images


def _format_ref_descriptions(timeline_dict: dict) -> str:
    disabled = set(timeline_dict.get("disabled_refs") or [])
    descs = timeline_dict.get("reference_descriptions")
    if not isinstance(descs, dict) or not descs:
        return ""
    lines = ["Reference descriptions:"]
    for slot, entry in sorted(descs.items()):
        if rules.reference_disabled(str(slot), disabled):
            continue
        if isinstance(entry, dict) and entry.get("text"):
            lines.append(f"- @{slot}: {entry['text']}")
    return "\n".join(lines) if len(lines) > 1 else ""


def _parse_suggestions(raw) -> list[dict]:
    if not isinstance(raw, list):
        return []
    result = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        what = str(item.get("what") or item.get("name") or "").strip()
        why = str(item.get("why") or item.get("reason") or "").strip()
        desc = str(item.get("description") or "").strip()
        kind = str(item.get("kind") or "").strip()
        raw_boxes = item.get("boxes") if isinstance(item.get("boxes"), list) else []
        boxes = [int(b) for b in raw_boxes if isinstance(b, (int, float)) and not isinstance(b, bool) and int(b) >= 1]
        if what or desc:
            entry = {"what": what, "why": why, "description": desc, "boxes": boxes}
            if kind:
                entry["kind"] = kind
            result.append(entry)
    return result


def _parse_outline_reply(reply: str) -> dict | None:
    data = _extract_json(reply)
    if isinstance(data, list):
        raw_beats = data
        title = ""
        continuity_notes = ""
        style_text = ""
        cast_updates = _normalize_cast_updates(None)
        suggestions = []
    elif isinstance(data, dict):
        raw_beats = data.get("beats") if isinstance(data.get("beats"), list) else data.get("boxes")
        if not isinstance(raw_beats, list):
            return None
        title = str(data.get("title") or "").strip()
        continuity_notes = str(data.get("continuity_notes") or data.get("sheet") or "").strip()
        style_text = str(data.get("style") or "").strip()
        cast_updates = _normalize_cast_updates(
            data.get("cast_updates"),
            legacy_new_cast=data.get("new_cast"),
            top_style=style_text,
        )
        suggestions = _parse_suggestions(data.get("suggestions"))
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
    return {
        "title": title,
        "continuity_notes": continuity_notes,
        "style": style_text,
        "cast_updates": cast_updates,
        "new_cast": cast_updates["upsert"],
        "suggestions": suggestions,
        "beats": beats,
    }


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
    """Backwards-compatible wrapper delegating to `_apply_cast_mutations`."""
    _apply_cast_mutations(timeline_dict, {"upsert": new_cast or [], "remove": [], "style": ""})


def _is_blank_starter_box(box: dict, rendered_ids: set[str]) -> bool:
    if not isinstance(box, dict):
        return False
    bid = str(box.get("id") or "")
    if bid and bid in rendered_ids:
        return False
    if str(box.get("prompt") or "").strip():
        return False
    if str(box.get("beat") or "").strip():
        return False
    if box.get("imported") is True or box.get("freeze") or box.get("patches") or box.get("layers"):
        return False
    return True


def _backfill_missing_beat_cast(timeline_dict: dict, cast_updates: dict, beats: list[dict]) -> dict:
    """Auto-create missing place/character entities referenced by outline beats instead of silently dropping them."""
    existing_names = {
        str(e.get("name") or "").strip().casefold()
        for e in _cast_entities(timeline_dict)
        if e.get("name")
    }
    queued_names = {
        str(item.get("name") or "").strip().casefold()
        for item in (cast_updates.get("upsert") or [])
        if isinstance(item, dict) and item.get("name")
    }
    removed_cf = {str(r).strip().casefold() for r in (cast_updates.get("remove") or []) if isinstance(r, str)}
    added_upserts = list(cast_updates.get("upsert") or [])

    for item in beats:
        place_name = str(item.get("place") or "").strip()
        if place_name:
            pcf = place_name.casefold()
            if pcf not in existing_names and pcf not in queued_names and pcf not in removed_cf:
                added_upserts.append({
                    "id": "",
                    "name": place_name,
                    "kind": "place",
                    "description": "",
                    "voice": "",
                    "pictures": [],
                    "looks": [],
                })
                queued_names.add(pcf)
        for cname in item.get("cast") or ():
            clean_c = str(cname or "").strip()
            if not clean_c:
                continue
            ccf = clean_c.casefold()
            if ccf not in existing_names and ccf not in queued_names and ccf not in removed_cf:
                added_upserts.append({
                    "id": "",
                    "name": clean_c,
                    "kind": "character",
                    "description": "",
                    "voice": "",
                    "pictures": [],
                    "looks": [],
                })
                queued_names.add(ccf)
    return {
        "upsert": added_upserts,
        "remove": list(cast_updates.get("remove") or []),
        "style": str(cast_updates.get("style") or ""),
    }


def _truncate_text(text, limit: int = 240) -> str:
    cleaned = _clean_single_line(text)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(0, limit - 1)].rstrip() + "…"


def _format_rendered_clip_summary(box: dict, clip_num: int) -> str:
    dur = round(_box_visible_frames(box) / FPS, 1)
    parts = []
    beat = _truncate_text(box.get("beat") or "", 240)
    ending = _truncate_text(box.get("ending_summary") or "", 240)
    if beat:
        parts.append(f"beat: {beat}")
    if ending:
        parts.append(f"ending: {ending}")
    if not parts:
        prompt_snip = _truncate_text(box.get("prompt") or "", 200)
        if prompt_snip:
            parts.append(f"prompt: {prompt_snip}")
    detail = f" — {' | '.join(parts)}" if parts else ""
    return f"- Clip {clip_num} ({dur:.1f}s) [RENDERED - LOCKED]{detail}"


def _box_track_visible_frames(box: dict, *, is_fresh: bool) -> int:
    """Visible 24fps frame count matching `timeline.visible_frames` (snapping non-exact, non-imported boxes)."""
    freeze = box.get("freeze")
    if isinstance(freeze, dict) and type(freeze.get("frames")) is int and freeze["frames"] > 0:
        rendered = freeze["frames"]
    else:
        raw_frames = max(1, int(box.get("frames") or 107))
        if box.get("exact") is True or box.get("imported") is True:
            rendered = raw_frames
        else:
            rendered = rules.snap_frames(raw_frames, is_fresh)
    t_in = int(box["trim_in"]) if type(box.get("trim_in")) is int and box["trim_in"] > 0 else 0
    raw_out = box.get("trim_out")
    t_out = min(rendered, int(raw_out)) if type(raw_out) is int else rendered
    return max(1, t_out - t_in)


def _can_continue_from_box(
    prev_box: dict | None,
    *,
    is_first_on_track: bool = False,
    context_frames: int = 0,
) -> bool:
    """Return True when a following clip can safely use `cut=False` without hitting timeline parse or carry conflicts."""
    if not isinstance(prev_box, dict):
        return False
    if prev_box.get("freeze") or prev_box.get("layers"):
        return False
    prev_fresh = bool(prev_box.get("cut")) or is_first_on_track
    prev_trim_in = int(prev_box["trim_in"]) if type(prev_box.get("trim_in")) is int and prev_box["trim_in"] > 0 else 0
    if context_frames > 0 and (prev_fresh or prev_trim_in > 0):
        if _box_track_visible_frames(prev_box, is_fresh=prev_fresh) < context_frames:
            return False
    if prev_box.get("exact") is True and not prev_box.get("imported"):
        prev_frames = int(prev_box.get("frames") or 0)
        has_trim_or_patches = (
            (type(prev_box.get("trim_out")) is int and prev_box["trim_out"] < prev_frames)
            or bool(prev_box.get("patches"))
        )
        if not has_trim_or_patches and rules.generated_frames(prev_frames, prev_fresh) != prev_frames:
            return False
    return True


def _prune_stale_links(timeline_dict: dict, surviving_ids: set[str]) -> None:
    if isinstance(timeline_dict.get("overlap_switches"), list):
        timeline_dict["overlap_switches"] = [
            sw
            for sw in timeline_dict["overlap_switches"]
            if isinstance(sw, dict)
            and sw.get("from") in surviving_ids
            and sw.get("to") in surviving_ids
        ]
    if isinstance(timeline_dict.get("bridges"), list):
        timeline_dict["bridges"] = [
            br
            for br in timeline_dict["bridges"]
            if isinstance(br, dict) and br.get("before") in surviving_ids
        ]

