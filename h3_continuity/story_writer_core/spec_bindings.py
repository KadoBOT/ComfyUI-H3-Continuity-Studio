"""Structured prompt_spec mention sanitization and cast bindings."""

from .. import prompt_fields
from .. import prompt_spec
import re
from .. import timeline as rules
from .. import story_bible
from .schemas import (
    _DOUBLE_COMMA,
    _EMPTY_PARENS,
    _MULTI_SPACE,
    _SPACE_BEFORE_PUNCT,
)
from .context import (
    _DANGLING_BARE_REF_RE,
    _DANGLING_REF_CLAUSE_RE,
    _close_dialogue_tags,
    _normalize_retention_target,
)
from .cast_mutations import (
    _cast_entities,
    _ensure_spec_full_ref_sections,
    _entity_look_for_box,
    _match_entity_for_subject_line,
)
from .clip_format import (
    _ensure_canonical_h3_structure,
)

def _apply_cast_bindings(
    timeline_dict: dict,
    box: dict,
    box_index: int,
    prompt: str,
    cast_names: list[str],
    place_name: str,
    allowed: dict[str, set[str]],
    shared: dict[str, set[str]],
    *,
    explicit_links: dict[str, str] | None = None,
) -> tuple[str, dict[str, str], dict | None]:
    """Bind matched Cast entities to `schedule`/`cast` and inject/link `subject_definitions:` cleanly."""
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

    def _build_schedule() -> dict | None:
        if not matched and not place_entity:
            return None
        return {
            "entities": [e["id"] for e in matched if not place_entity or e["id"] != place_entity["id"]],
            "place": place_entity["id"] if place_entity else None,
        }

    if "subject_definitions:" in prompt:
        repaired = _ensure_canonical_h3_structure(prompt)
        found_lines = story_bible.subject_lines(repaired)
        prior_cast = box.get("cast") if isinstance(box.get("cast"), dict) else {}
        cast_map: dict[str, str] = {}
        used_entity_ids: set[str] = set()
        # 1. Honour explicit subject links first (e.g. from AI Cast Director)
        for label in found_lines:
            exp_eid = (explicit_links or {}).get(label)
            if isinstance(exp_eid, str) and exp_eid in by_id:
                cast_map[label] = exp_eid
                used_entity_ids.add(exp_eid)
        # 2. Match remaining <Subject N> lines from their definition text + clip cast/place (works for text-only entities too)
        for label, (_start, _end, desc_text) in found_lines.items():
            if label in cast_map:
                continue
            ent = _match_entity_for_subject_line(
                label, desc_text, entities, used_entity_ids, preferred_order=matched
            )
            if ent is not None:
                cast_map[label] = ent["id"]
                used_entity_ids.add(ent["id"])
        # 3. Fallback to still-valid prior box.cast link only when unmatched above
        for label in found_lines:
            if label in cast_map:
                continue
            prev_eid = prior_cast.get(label)
            if isinstance(prev_eid, str) and prev_eid in by_id and prev_eid not in used_entity_ids:
                cast_map[label] = prev_eid
                used_entity_ids.add(prev_eid)
        # Ensure all linked entities are also reflected in schedule
        for eid in cast_map.values():
            ent = by_id.get(eid)
            if ent is None:
                continue
            if ent.get("kind") == "place":
                if place_entity is None:
                    place_entity = ent
                    _add_entity(eid)
            else:
                _add_entity(eid)
        return repaired, cast_map, _build_schedule()

    schedule = _build_schedule()
    boxes = timeline_dict.get("boxes") or []
    used_images = set(shared.get("image") or ()) | {
        slot for kind, slot in rules.mentions(prompt) if kind == "image"
    }
    subject_lines = []
    cast_map = {}
    subject_num = 1
    uses_subject_tokens = bool(re.search(r"<Subject [1-9]\d*>", prompt))
    for entity in matched:
        desc, pics = _entity_look_for_box(entity, boxes, box_index)
        usable_pics = [p for p in pics if p in allowed.get("image", set())]
        selected_pics = []
        for p in usable_pics:
            if p in used_images or len(used_images) < rules.MAX_REF_IMAGES:
                used_images.add(p)
                selected_pics.append(p)
        if not selected_pics and not uses_subject_tokens:
            continue
        label = f"<Subject {subject_num}>"
        subject_num += 1
        cast_map[label] = entity["id"]
        role = "environment" if entity.get("kind") == "place" else "appearance"
        base = f"{entity['name']}, {desc}" if desc else entity["name"]
        refs = "".join(f"; {role} reference: @{p}" for p in selected_pics)
        subject_lines.append(f"{label} is {base}{refs}")

    if not subject_lines:
        return prompt, {}, schedule

    header = "subject_definitions:\n" + "\n".join(subject_lines)
    body = prompt.strip()
    if not body:
        return header, cast_map, schedule
    parsed_sections = prompt_fields.sections(body)
    if parsed_sections is None:
        return f"{header}\n\ndetailed_description:\n{body}", cast_map, schedule
    body = re.sub(
        r"(?m)^([ \t]*)integrated_multimodal_description([ \t]*:)",
        r"\1detailed_description\2",
        body,
        count=1,
    )
    return f"{header}\n\n{body}", cast_map, schedule


def _sync_structured_requires(timeline_dict: dict) -> None:
    """Keep `prompt_spec.FEATURE` in `timeline_dict['requires']` iff any box or layer carries `prompt_spec`."""
    if not isinstance(timeline_dict, dict):
        return
    any_structured = False
    for b in timeline_dict.get("boxes") or ():
        if not isinstance(b, dict):
            continue
        if b.get("prompt_spec") is not None:
            any_structured = True
            break
        for lyr in b.get("layers") or ():
            if isinstance(lyr, dict) and lyr.get("prompt_spec") is not None:
                any_structured = True
                break
        if any_structured:
            break
    reqs = list(timeline_dict.get("requires") or ())
    if any_structured:
        if prompt_spec.FEATURE not in reqs:
            reqs.append(prompt_spec.FEATURE)
        timeline_dict["requires"] = reqs
    elif prompt_spec.FEATURE in reqs:
        reqs = [r for r in reqs if r != prompt_spec.FEATURE]
        if reqs:
            timeline_dict["requires"] = reqs
        else:
            timeline_dict.pop("requires", None)


def _sanitize_prompt_spec_mentions(
    spec: dict,
    allowed: dict[str, set[str]],
    shared: dict[str, set[str]],
    *,
    notes: list[str],
    max_videos: int | None = None,
) -> dict:
    """Strip unknown or over-limit `@slot` references directly on a `prompt_spec` v1 dict before compiling."""
    working = prompt_spec.normalize_prompt_spec(spec)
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
    stripped_unknown: list[str] = []
    trimmed_over_limit: list[str] = []

    def _allow_slot(kind: str, num: int) -> str | None:
        slot = f"{kind}{num}"
        if slot not in allowed.get(kind, set()):
            if slot not in stripped_unknown:
                stripped_unknown.append(slot)
            return None
        bucket = "video" if kind == "video_audio" else kind
        key_slot = slot.replace("video_audio", "video", 1) if kind == "video_audio" else slot
        if key_slot not in kept[bucket]:
            if len(kept[bucket]) >= limits[bucket]:
                if slot not in trimmed_over_limit:
                    trimmed_over_limit.append(slot)
                return None
            kept[bucket].add(key_slot)
        return slot

    def _clean_text(text: str) -> str:
        if not isinstance(text, str) or "@" not in text:
            return text if isinstance(text, str) else ""
        changed = False

        def _rep(match):
            nonlocal changed
            ok = _allow_slot(match.group(1).lower(), int(match.group(2)))
            if ok is None:
                changed = True
                return ""
            return f"@{ok}"

        cleaned = rules.MENTION.sub(_rep, text)
        if changed:
            cleaned = _DANGLING_REF_CLAUSE_RE.sub("", cleaned)
            cleaned = _DANGLING_BARE_REF_RE.sub("", cleaned)
            cleaned = _EMPTY_PARENS.sub("", cleaned)
            cleaned = _DOUBLE_COMMA.sub(",", cleaned)
            cleaned = _SPACE_BEFORE_PUNCT.sub(r"\1", cleaned)
            cleaned = _MULTI_SPACE.sub(" ", cleaned)
            cleaned = re.sub(r"\(\s*,\s*", "(", cleaned)
            cleaned = re.sub(r",\s*\)", ")", cleaned)
            cleaned = re.sub(r"[ \t]*;[ \t]*$", "", cleaned).strip()
        return _close_dialogue_tags(cleaned)

    # 1. Sanitize subject_definitions[].sources and descriptions first
    for item in working["subject_definitions"]:
        item["description"] = _clean_text(item.get("description") or "")
        clean_sources = []
        for src in item.get("sources") or ():
            raw_slot = str(src.get("slot") or "").lstrip("@").strip()
            m = re.fullmatch(r"(image|video_audio|video|audio)([1-9]\d*)", raw_slot, re.I)
            if not m:
                continue
            ok = _allow_slot(m.group(1).lower(), int(m.group(2)))
            if ok is not None:
                clean_sources.append({"slot": ok, "role": src.get("role") or ""})
        item["sources"] = clean_sources

    # 2. Sanitize top-level and retention strings
    for key in ("summary", "style", "overall_soundscape", "non_diegetic_music"):
        working[key] = _clean_text(working.get(key) or "")
    working["alignment"] = [_clean_text(a) for a in working.get("alignment") or () if _clean_text(a)]
    for ret in working["retention_analysis"]:
        ret["detail"] = _clean_text(ret.get("detail") or "")
        ret["scope"] = _clean_text(ret.get("scope") or "")

    # 3. Sanitize every shot leaf string
    for shot in working["shots"]:
        shot["style"] = _clean_text(shot.get("style") or "")
        shot["scene_sound"] = _clean_text(shot.get("scene_sound") or "")
        for grp in ("composition", "subject_state", "camera_chain", "lighting", "continuity"):
            obj = shot.get(grp) or {}
            for k, v in list(obj.items()):
                if k in ("framing_id", "movement_id", "variant_id"):
                    continue
                if isinstance(v, str):
                    obj[k] = _clean_text(v)
        act = shot.get("action_chain") or {}
        for k in ("initial_state", "trigger", "primary_action", "displacement", "contact_or_reaction", "final_state"):
            act[k] = _clean_text(act.get(k) or "")
        act["additional_actions"] = [_clean_text(a) for a in act.get("additional_actions") or () if _clean_text(a)]
        env = shot.get("environment_feedback") or {}
        env["physical_response"] = _clean_text(env.get("physical_response") or "")
        for eff in env.get("effects") or ():
            for k in ("trigger", "effect", "motion", "response"):
                eff[k] = _clean_text(eff.get(k) or "")
        for dlg in shot.get("dialogue") or ():
            for k in ("identity", "delivery", "text"):
                dlg[k] = _clean_text(dlg.get(k) or "")

    if stripped_unknown:
        tags = ", ".join(f"@{s}" for s in stripped_unknown)
        notes.append(f"Removed unknown reference(s) {tags} instead of failing the clip.")
    if trimmed_over_limit:
        tags = ", ".join(f"@{s}" for s in trimmed_over_limit)
        notes.append(f"Trimmed over-limit reference(s) {tags} to stay within H3's per-clip slot limit.")
    return prompt_spec.normalize_prompt_spec(working)


def _apply_cast_bindings_to_spec(
    timeline_dict: dict,
    box: dict,
    box_index: int,
    spec: dict,
    cast_names: list[str],
    place_name: str,
    allowed: dict[str, set[str]],
    shared: dict[str, set[str]],
    *,
    explicit_links: dict[str, str] | None = None,
    beat: str = "",
    has_keyframe_anchor: bool = False,
) -> tuple[dict, str, dict[str, str], dict | None]:
    """Bind matched Cast entities directly onto `spec` (before compiling) and return `(spec, compiled, cast_map, schedule)`."""
    working_spec = prompt_spec.normalize_prompt_spec(spec)
    entities = _cast_entities(timeline_dict)
    if not entities:
        working_spec = _ensure_spec_full_ref_sections(working_spec, beat=beat, has_keyframe_anchor=has_keyframe_anchor)
        return working_spec, prompt_spec.compile_prompt_spec(working_spec), {}, None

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

    def _build_schedule() -> dict | None:
        if not matched and not place_entity:
            return None
        return {
            "entities": [e["id"] for e in matched if not place_entity or e["id"] != place_entity["id"]],
            "place": place_entity["id"] if place_entity else None,
        }

    if working_spec["subject_definitions"]:
        prior_cast = box.get("cast") if isinstance(box.get("cast"), dict) else {}
        cast_map: dict[str, str] = {}
        used_entity_ids: set[str] = set()
        labels_and_descs = []
        for item in working_spec["subject_definitions"]:
            lbl = _normalize_retention_target(item.get("target") or "")
            if not lbl:
                continue
            item["target"] = lbl
            src_str = "".join(
                f"; {s['role']} reference: @{s['slot']}" if s.get("role") else f"; reference: @{s['slot']}"
                for s in (item.get("sources") or ())
                if s.get("slot")
            )
            labels_and_descs.append((lbl, f"{item.get('description') or ''}{src_str}"))

        for label, _ in labels_and_descs:
            exp_eid = (explicit_links or {}).get(label)
            if isinstance(exp_eid, str) and exp_eid in by_id:
                cast_map[label] = exp_eid
                used_entity_ids.add(exp_eid)
        for label, desc_text in labels_and_descs:
            if label in cast_map:
                continue
            ent = _match_entity_for_subject_line(
                label, desc_text, entities, used_entity_ids, preferred_order=matched
            )
            if ent is not None:
                cast_map[label] = ent["id"]
                used_entity_ids.add(ent["id"])
        for label, _ in labels_and_descs:
            if label in cast_map:
                continue
            prev_eid = prior_cast.get(label)
            if isinstance(prev_eid, str) and prev_eid in by_id and prev_eid not in used_entity_ids:
                cast_map[label] = prev_eid
                used_entity_ids.add(prev_eid)
        for eid in cast_map.values():
            ent = by_id.get(eid)
            if ent is None:
                continue
            if ent.get("kind") == "place":
                if place_entity is None:
                    place_entity = ent
                    _add_entity(eid)
            else:
                _add_entity(eid)
        working_spec = _ensure_spec_full_ref_sections(working_spec, beat=beat, has_keyframe_anchor=has_keyframe_anchor)
        return working_spec, prompt_spec.compile_prompt_spec(working_spec), cast_map, _build_schedule()

    schedule = _build_schedule()
    boxes = timeline_dict.get("boxes") or []
    compiled_so_far = prompt_spec.compile_prompt_spec(working_spec)
    used_images = set(shared.get("image") or ()) | {
        slot for kind, slot in rules.mentions(compiled_so_far) if kind == "image"
    }
    uses_subject_tokens = bool(re.search(r"<Subject [1-9]\d*>", compiled_so_far))
    subject_defs = []
    cast_map = {}
    subject_num = 1
    for entity in matched:
        desc, pics = _entity_look_for_box(entity, boxes, box_index)
        usable_pics = [p for p in pics if p in allowed.get("image", set())]
        selected_pics = []
        for p in usable_pics:
            if p in used_images or len(used_images) < rules.MAX_REF_IMAGES:
                used_images.add(p)
                selected_pics.append(p)
        if not selected_pics and not uses_subject_tokens:
            continue
        label = f"<Subject {subject_num}>"
        subject_num += 1
        cast_map[label] = entity["id"]
        role = "environment" if entity.get("kind") == "place" else "appearance"
        base = f"{entity['name']}, {desc}" if desc else entity["name"]
        subject_defs.append({
            "target": label,
            "description": base,
            "sources": [{"slot": p, "role": role} for p in selected_pics],
        })

    if not subject_defs:
        return working_spec, compiled_so_far, {}, schedule

    working_spec["subject_definitions"] = subject_defs
    if working_spec.get("mode") == "base":
        working_spec["mode"] = "auto"
    working_spec = _ensure_spec_full_ref_sections(working_spec, beat=beat, has_keyframe_anchor=has_keyframe_anchor)
    return working_spec, prompt_spec.compile_prompt_spec(working_spec), cast_map, schedule

