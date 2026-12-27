"""Cast entity mutation and look merging helpers."""

import copy
import json
from .. import prompt_spec
import re
from .. import timeline as rules
from .. import story_bible
from .context import (
    _active_picture_slots,
    _clean_single_line,
    _normalize_retention_target,
)

def _empty_cast_changes() -> dict:
    return {"created": [], "updated": [], "removed": [], "style_updated": False}


def _merge_cast_changes(target: dict, delta: dict | None) -> dict:
    if not isinstance(delta, dict):
        return target
    for key in ("created", "updated", "removed"):
        for name in delta.get(key) or ():
            if isinstance(name, str) and name and name not in target[key]:
                target[key].append(name)
    if delta.get("style_updated"):
        target["style_updated"] = True
    return target


_KIND_ALIASES = {
    "character": "character",
    "person": "character",
    "creature": "character",
    "monster": "character",
    "animal": "character",
    "subject": "character",
    "place": "place",
    "location": "place",
    "setting": "place",
    "environment": "place",
    "scene": "place",
    "prop": "prop",
    "object": "prop",
    "item": "prop",
    "vehicle": "prop",
}


def _normalize_cast_kind(raw, *, default: str | None = "character") -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return default
    return _KIND_ALIASES.get(raw.strip().lower(), default)


def _normalize_cast_updates(raw_updates, *, legacy_new_cast=None, top_style: str = "") -> dict:
    upsert = []
    remove = []
    style = str(top_style or "").strip()
    if isinstance(raw_updates, list):
        upsert.extend(item for item in raw_updates if isinstance(item, dict))
    elif isinstance(raw_updates, dict):
        raw_up = raw_updates.get("upsert")
        if isinstance(raw_up, list):
            upsert.extend(item for item in raw_up if isinstance(item, dict))
        raw_nc = raw_updates.get("new_cast")
        if isinstance(raw_nc, list):
            upsert.extend(item for item in raw_nc if isinstance(item, dict))
        raw_rem = raw_updates.get("remove")
        if isinstance(raw_rem, list):
            remove.extend(str(r).strip() for r in raw_rem if isinstance(r, str) and r.strip())
        raw_st = raw_updates.get("style")
        if isinstance(raw_st, str) and raw_st.strip():
            style = raw_st.strip()
    if isinstance(legacy_new_cast, list):
        upsert.extend(item for item in legacy_new_cast if isinstance(item, dict))
    return {"upsert": upsert, "remove": remove, "style": style}


def _clean_picture_slots(raw_pics, active_slots: set[str]) -> list[str]:
    if not isinstance(raw_pics, list):
        return []
    result = []
    seen = set()
    for item in raw_pics:
        if not isinstance(item, str):
            continue
        cleaned = item.strip().lstrip("@")
        if rules.is_picture_slot(cleaned) and cleaned in active_slots and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _merge_entity_looks(existing_looks: list[dict], raw_looks, active_slots: set[str]) -> tuple[list[dict], bool]:
    if not isinstance(raw_looks, list) or not raw_looks:
        return copy.deepcopy(existing_looks), False
    merged = copy.deepcopy(existing_looks)
    by_from = {str(lk.get("from") or ""): i for i, lk in enumerate(merged) if isinstance(lk, dict)}
    changed = False
    for item in raw_looks:
        if not isinstance(item, dict):
            continue
        box_from = str(item.get("from") or "").strip()
        desc = str(item.get("description") or "").strip()
        if not box_from or not desc:
            continue
        pics = _clean_picture_slots(item.get("pictures"), active_slots)
        if box_from in by_from:
            cur = merged[by_from[box_from]]
            if cur.get("description") != desc:
                cur["description"] = desc
                changed = True
            if pics and cur.get("pictures") != pics:
                cur["pictures"] = pics
                changed = True
        else:
            entry = {"from": box_from, "description": desc}
            if pics:
                entry["pictures"] = pics
            by_from[box_from] = len(merged)
            merged.append(entry)
            changed = True
    return merged, changed


def _apply_cast_mutations(
    timeline_dict: dict,
    cast_updates,
    existing_pictures=None,
    *,
    backend_ctx=None,
) -> tuple[dict | None, dict]:
    """Apply structured AI Cast mutations (`upsert`, `remove`, `style`) onto `timeline_dict['bible']`.

    Matches existing entities by `id` then case-insensitive `name`, preserves user pictures unless valid active
    `@imageN` slots are supplied, prunes removed entities from every box's `cast`/`schedule`, and returns
    `(bible, cast_changes)`.
    """
    changes = _empty_cast_changes()
    normalized = _normalize_cast_updates(cast_updates)
    upserts = normalized["upsert"]
    removes = normalized["remove"]
    style_text = normalized["style"]

    if not upserts and not removes and not style_text:
        return timeline_dict.get("bible") if isinstance(timeline_dict.get("bible"), dict) else None, changes

    existing_bible = timeline_dict.get("bible")
    had_bible = isinstance(existing_bible, dict)
    if had_bible:
        bible = copy.deepcopy(existing_bible)
        if not isinstance(bible.get("entities"), list):
            bible["entities"] = []
    else:
        bible = {"entities": [], "next": 1}

    active_slots = _active_picture_slots(timeline_dict, existing_pictures=existing_pictures, backend_ctx=backend_ctx)
    entities = [e for e in bible["entities"] if isinstance(e, dict) and isinstance(e.get("id"), str)]
    bible["entities"] = entities

    by_id = {e["id"]: e for e in entities}
    by_name = {str(e.get("name") or "").strip().casefold(): e for e in entities if e.get("name")}
    used_ids = set(by_id.keys())
    next_num = story_bible.next_number(bible)

    # 1. Removals first (so a remove + recreate with same name behaves cleanly)
    removed_ids: set[str] = set()
    for target in removes:
        key = str(target or "").strip()
        if not key:
            continue
        ent = by_id.get(key) or by_name.get(key.casefold())
        if ent is None or ent["id"] in removed_ids:
            continue
        removed_ids.add(ent["id"])
        ent_name = str(ent.get("name") or ent["id"])
        if ent_name not in changes["removed"]:
            changes["removed"].append(ent_name)

    if removed_ids:
        entities = [e for e in entities if e["id"] not in removed_ids]
        bible["entities"] = entities
        by_id = {e["id"]: e for e in entities}
        by_name = {str(e.get("name") or "").strip().casefold(): e for e in entities if e.get("name")}
        for box in timeline_dict.get("boxes") or []:
            if not isinstance(box, dict):
                continue
            b_cast = box.get("cast")
            if isinstance(b_cast, dict):
                cleaned_cast = {lbl: eid for lbl, eid in b_cast.items() if eid not in removed_ids}
                if cleaned_cast != b_cast:
                    if cleaned_cast or "subject_definitions:" in str(box.get("prompt") or ""):
                        box["cast"] = cleaned_cast
                    else:
                        box.pop("cast", None)
            b_sched = box.get("schedule")
            if isinstance(b_sched, dict):
                old_ents = b_sched.get("entities") if isinstance(b_sched.get("entities"), list) else []
                new_ents = [eid for eid in old_ents if eid not in removed_ids]
                new_place = None if b_sched.get("place") in removed_ids else b_sched.get("place")
                b_sched["entities"] = new_ents
                b_sched["place"] = new_place

    # 2. Upserts (match by id first, then case-insensitive name)
    for item in upserts:
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("id") or "").strip()
        raw_name = str(item.get("name") or "").strip()
        ent = None
        if raw_id and raw_id in by_id:
            ent = by_id[raw_id]
        elif raw_name and raw_name.casefold() in by_name:
            ent = by_name[raw_name.casefold()]

        raw_desc = str(item.get("description") or "").strip()
        raw_voice = str(item.get("voice") or "").strip()
        valid_pics = _clean_picture_slots(item.get("pictures"), active_slots)

        if ent is not None:
            modified = False
            old_name_cf = str(ent.get("name") or "").strip().casefold()
            if raw_name and raw_name != ent.get("name"):
                # Avoid colliding with another distinct entity's name
                other = by_name.get(raw_name.casefold())
                if other is None or other["id"] == ent["id"]:
                    ent["name"] = raw_name
                    by_name.pop(old_name_cf, None)
                    by_name[raw_name.casefold()] = ent
                    modified = True
            new_kind = _normalize_cast_kind(item.get("kind"), default=None)
            if new_kind is not None and new_kind != ent.get("kind"):
                ent["kind"] = new_kind
                if new_kind != "character" and "voice_clip" in ent:
                    ent.pop("voice_clip", None)
                modified = True
            if raw_desc and raw_desc != ent.get("description"):
                ent["description"] = raw_desc
                modified = True
            if raw_voice and raw_voice != ent.get("voice", ""):
                ent["voice"] = raw_voice
                modified = True
            # Preserve existing user pictures unless AI supplies valid active picture slots
            if valid_pics and valid_pics != ent.get("pictures"):
                ent["pictures"] = valid_pics
                modified = True
            if not isinstance(ent.get("pictures"), list):
                ent["pictures"] = []
            if not isinstance(ent.get("looks"), list):
                ent["looks"] = []
            merged_looks, looks_changed = _merge_entity_looks(ent["looks"], item.get("looks"), active_slots)
            if looks_changed:
                ent["looks"] = merged_looks
                modified = True
            if modified:
                ent_name = str(ent.get("name") or ent["id"])
                if ent_name not in changes["created"] and ent_name not in changes["updated"]:
                    changes["updated"].append(ent_name)
        else:
            if not raw_name:
                continue
            kind = _normalize_cast_kind(item.get("kind"), default="character") or "character"
            while f"e{next_num}" in used_ids:
                next_num += 1
            eid = f"e{next_num}"
            next_num += 1
            used_ids.add(eid)
            merged_looks, _ = _merge_entity_looks([], item.get("looks"), active_slots)
            made = {
                "id": eid,
                "kind": kind,
                "name": raw_name,
                "description": raw_desc,
                "pictures": valid_pics,
                "looks": merged_looks,
            }
            if raw_voice:
                made["voice"] = raw_voice
            entities.append(made)
            by_id[eid] = made
            by_name[raw_name.casefold()] = made
            if raw_name not in changes["created"]:
                changes["created"].append(raw_name)

    # 3. Visual style (`bible.style.look`)
    if style_text:
        current_style = story_bible.style(bible).strip()
        if style_text != current_style:
            bible["style"] = {"look": style_text}
            changes["style_updated"] = True

    bible["next"] = max(next_num, story_bible.next_number(bible))
    any_change = bool(changes["created"] or changes["updated"] or changes["removed"] or changes["style_updated"])
    if had_bible or any_change:
        story_bible.entities(bible)
        timeline_dict["bible"] = bible
        return bible, changes
    return None, changes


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


def _promote_box_memory_to_cast(timeline_dict: dict, box: dict) -> None:
    """Promote default/scene box memory to `cast` when a bible has entities and this clip binds Cast, preserving off/selected."""
    if not _cast_entities(timeline_dict):
        return
    has_binding = bool(box.get("cast")) or bool(
        isinstance(box.get("schedule"), dict)
        and (box["schedule"].get("entities") or box["schedule"].get("place"))
    )
    if not has_binding:
        return
    if box.get("memory") in (None, "", "scene"):
        box["memory"] = "cast"


def _match_entity_for_subject_line(
    label: str,
    desc_text: str,
    entities: list[dict],
    used_entity_ids: set[str],
    *,
    preferred_order: list[dict] | None = None,
) -> dict | None:
    """Match a `<Subject N> is <desc_text>` line to a bible entity by name, slot, or fallback order."""
    if not entities:
        return None
    lowered = desc_text.casefold()
    # 1. Exact/substring match on entity name (longest name first to avoid partial shadowing)
    candidates = sorted(
        (e for e in entities if str(e.get("name") or "").strip()),
        key=lambda e: len(str(e["name"]).strip()),
        reverse=True,
    )
    for ent in candidates:
        name = str(ent["name"]).strip()
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", desc_text, re.IGNORECASE):
            return ent
    # 2. Match via shared picture @imageN slot mentioned in the definition line
    line_pics = set(story_bible.pictures_of(desc_text))
    if line_pics:
        for ent in entities:
            ent_pics = set(story_bible.owned(ent))
            if line_pics & ent_pics:
                return ent
    # 3. Match by significant word overlap with entity name/description
    line_words = {w for w in re.findall(r"[a-z0-9]{3,}", lowered) if w not in ("the", "and", "with", "character", "subject", "appearance", "reference", "environment")}
    if line_words:
        best_ent = None
        best_score = 0
        for ent in entities:
            if ent["id"] in used_entity_ids:
                continue
            ent_text = f"{ent.get('name', '')} {ent.get('description', '')}".casefold()
            ent_words = {w for w in re.findall(r"[a-z0-9]{3,}", ent_text) if w not in ("the", "and", "with", "character", "subject")}
            overlap = len(line_words & ent_words)
            if overlap >= 2 and overlap > best_score:
                best_score = overlap
                best_ent = ent
        if best_ent is not None:
            return best_ent
    # 4. Fallback: next unbound entity in preferred_order (from parsed cast/place)
    for ent in (preferred_order or ()):
        if ent["id"] not in used_entity_ids:
            return ent
    return None


def _ensure_spec_full_ref_sections(
    spec: dict,
    *,
    beat: str = "",
    has_keyframe_anchor: bool = False,
) -> dict:
    """When `spec.subject_definitions` is non-empty, ensure `task_types`, camera-free `summary`, and deduplicated
    `retention_analysis` entries exist directly on `spec`."""
    working = prompt_spec.normalize_prompt_spec(spec)
    defs = [d for d in working["subject_definitions"] if d.get("target") and d.get("description")]
    if not defs:
        return working

    # 1. Task types
    if not working["task_types"]:
        tasks = ["keyframe completion", "reference generation"] if has_keyframe_anchor else ["reference generation"]
        if any(
            d["target"].startswith("<Audio ")
            or any(str(s.get("slot") or "").startswith(("audio", "video_audio")) for s in d.get("sources") or ())
            for d in defs
        ):
            tasks.append("audio reference")
        working["task_types"] = tasks

    # 2. Camera-free summary backfill when empty
    if not working["summary"]:
        base = _clean_single_line(beat)
        if not base:
            first_shot = working["shots"][0] if working["shots"] else {}
            base = _clean_single_line(
                (first_shot.get("action_chain") or {}).get("primary_action")
                or (first_shot.get("subject_state") or {}).get("summary")
                or ""
            )
        if not base:
            labels = [d["target"] for d in defs]
            base = f"Scene featuring {', '.join(labels)}."
        working["summary"] = prompt_spec.sentence(base)

    # 3. Deduplicate & backfill retention_analysis directly on spec
    deduped = []
    covered: set[str] = set()
    for item in working["retention_analysis"]:
        target = _normalize_retention_target(item.get("target") or "")
        rel = _clean_single_line(item.get("relationship") or "")
        if not target or not rel or target in covered:
            continue
        covered.add(target)
        deduped.append({
            "target": target,
            "shots": list(item.get("shots") or ()),
            "scope": item.get("scope") or "",
            "relationship": rel,
            "detail": item.get("detail") or "",
        })

    all_shots = [s["number"] for s in working["shots"]] or [1]
    shot_texts = {s["number"]: json.dumps(s, ensure_ascii=False) for s in working["shots"]}
    for item in defs:
        target = _normalize_retention_target(item["target"])
        if not target or target in covered:
            continue
        covered.add(target)
        mentioned_shots = [n for n, blob in shot_texts.items() if target in blob] or all_shots
        if target.startswith("<Subject "):
            deduped.append({
                "target": target,
                "shots": mentioned_shots,
                "scope": "",
                "relationship": "fully_preserved",
                "detail": f"Retains the defined appearance and traits of {target}.",
            })
        elif target.startswith(("<Audio ", "@audio", "@video_audio")):
            deduped.append({
                "target": target,
                "shots": [],
                "scope": "",
                "relationship": "reference",
                "detail": "Guides the target audio according to its defined role.",
            })
        else:
            deduped.append({
                "target": target,
                "shots": mentioned_shots,
                "scope": "",
                "relationship": "fully_preserved",
                "detail": "Preserves the defined visual reference.",
            })
    working["retention_analysis"] = deduped
    return prompt_spec.normalize_prompt_spec(working)

