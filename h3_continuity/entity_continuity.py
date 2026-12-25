"""Persistent symbolic scene-state & entity presence ledger, disconnection/pop-in auditor,
Story Writer continuity contract builder, and CFG=1 positive occupancy lock.

Tracks on-stage entities, off-stage (exited) entities, active place, outgoing camera state,
and synthesized clip ending states across all non-`new_scene` spans (`continue` and same-scene
`cut`) on single-track and multi-track H3 Timelines. Pure Python stdlib + lightweight internal
schema helpers (zero torch or ComfyUI runtime dependencies).
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from . import prompt_spec, story_bible, timeline as rules
from .h3_prompt_validate import SETTING, places as analysis_places

# Diagnostic codes emitted by `audit_timeline_continuity`
CODE_UNANNOUNCED_POP_IN = "unannounced_entity_pop_in"
CODE_UNEXPLAINED_VANISH = "unexplained_entity_vanish"
CODE_PLACE_JUMP = "place_jump_without_new_scene"
CODE_SAME_SCENE_CUT_MEMORY_OFF = "same_scene_cut_memory_off"

_DIALOGUE_TAG_RE = re.compile(r"<d>[\s\S]*?(?:</d>|\Z)", re.IGNORECASE)
_SECTION_HEADER_RE = re.compile(
    r"(?m)^[ \t]*(subject_definitions|summary|retention_analysis|detailed_description|"
    r"integrated_multimodal_description|overall_soundscape|non_diegetic_music)[ \t]*:"
)
_SHOT_MARKER_RE = re.compile(r"(?m)^[ \t]*\[Shot ([1-9]\d*)\](?=\s|$)")
_SUBJECT_TAG_RE = re.compile(r"<Subject [1-9]\d*>")
_CLAUSE_SPLIT_RE = re.compile(
    r"(?<=[.!?;])\s+|\n+|,\s+(?=(?:while|whereas|leaving|as\s+(?:<Subject|[A-Z]))\b)|\s+(?=while\b|whereas\b)",
    re.IGNORECASE,
)

# Absence / negation guards so "without Marco" or "Marco is gone" does not mark Marco as present,
# and "does not leave" does not mark an entity as exited.
_NEGATED_ACTION_RE = re.compile(
    r"\b(?:never|not|don't|doesn't|didn't|won't|wouldn't|refuses?\s+to|hesitates?\s+to|stops?\s+before)\b",
    re.IGNORECASE,
)
_ENTITY_ABSENCE_CONTEXT_RE = re.compile(
    r"\b(?:without|no\s+sign\s+of|no\s+trace\s+of|absent|after\s+[\w<>' -]{1,30}\s+(?:left|exited|departed)|"
    r"where\s+[\w<>' -]{1,30}\s+(?:stood|sat|was))\b",
    re.IGNORECASE,
)

# Physical entrance / arrival verbs motivating a new or returning entity in frame.
_ENTRANCE_RE = re.compile(
    r"\b(?:"
    r"re-?enters?|re-?entering|re-?entered|"
    r"enters?|entering|entered|"
    r"walks?\s+(?:in|into|inside|back\s+in|back\s+into|through|up(?:\s+to)?|over(?:\s+to)?|onto)|"
    r"walking\s+(?:in|into|inside|back\s+in|through|up(?:\s+to)?)|"
    r"steps?\s+(?:in|into|inside|back\s+in|through|forth|out\s+from|onto|into\s+(?:the\s+)?(?:frame|view|shot|room))|"
    r"stepping\s+(?:in|into|inside|through|into\s+(?:the\s+)?(?:frame|view|shot|room))|"
    r"comes?\s+(?:in|into|inside|through|back(?:\s+in)?|around\s+the\s+corner|down\s+the\s+(?:stairs|hall\w*))|"
    r"coming\s+(?:in|into|inside|through|back)|"
    r"bursts?\s+(?:in|into|through)|rushes?\s+(?:in|into|through)|strides?\s+(?:in|into|onto|through)|"
    r"runs?\s+(?:in|into|up(?:\s+to)?|onto)|sprints?\s+(?:in|into|onto)|"
    r"arrives?|arriving|arrived|"
    r"approaches?(?:\s+from)?|approaching(?:\s+from)?|"
    r"emerges?\s+(?:from|out\s+of|into)|emerging\s+(?:from|out\s+of|into)|"
    r"appears?\s+(?:at|in|from|behind|around|through|beside)|appearing\s+(?:at|in|from|behind|through)|"
    r"materializes?|climbs?\s+(?:in|into|onto|up\s+onto|through)|lands?\s+(?:on|in|beside)|"
    r"opens?\s+the\s+(?:door|gate|curtain|hatch|window)|pushes?\s+open\s+the\s+door|"
    r"peeks?\s+(?:in|into|around|through)|leans?\s+into\s+(?:the\s+)?(?:frame|view|shot|doorway)|"
    r"joins?\s+(?:him|her|them|<Subject\s+\d+>|[A-Z][\w'-]*)|"
    r"returns?\s+(?:to\s+the|into|inside|from|through)|returning\s+(?:to\s+the|into|inside)"
    r")\b",
    re.IGNORECASE,
)

# Camera-reveal / spatial discovery actions motivating a previously unseen in-room entity.
_CAMERA_REVEAL_RE = re.compile(
    r"\b(?:"
    r"reveals?|revealing|uncovers?|uncovering|"
    r"(?:pans?|whip-?pans?|tilts?|tracks?|trucks?|dollies|pulls?\s+(?:back|out)|zooms?\s+out|cranes?|arcs?|orbits?|swings?)"
    r"(?:\s+[\w'-]+){0,5}\s+to\s+(?:reveal|show|frame|find|include|expose|catch)|"
    r"lateral\s+reveal(?:\s+(?:left|right))?|"
    r"racks?\s+focus\s+(?:[\w'-]+\s+){0,4}to|shifts?\s+focus\s+(?:[\w'-]+\s+){0,4}to|"
    r"turns?\s+(?:around\s+)?to\s+(?:reveal|see|face|find)|"
    r"cuts?\s+to\s+reveal"
    r")\b",
    re.IGNORECASE,
)
_REVEAL_CAMERA_MOVEMENTS = frozenset({
    "lateral reveal left",
    "lateral reveal right",
    "pull out",
    "dolly out",
    "zoom out",
    "whip-pan",
    "180° arc",
})

# Physical exit / departure actions moving an on-stage entity to `off_stage_entities`.
_EXIT_RE = re.compile(
    r"\b(?:"
    r"exits?|exiting|exited|"
    r"leaves?\s+(?:the\s+)?(?:room|frame|shot|view|scene|space|kitchen|hall\w*|chamber|porch|street|alley|building|house|office|table|cabin|cavern|pier|roof\w*|area)|"
    r"leaving\s+(?:the\s+)?(?:room|frame|shot|view|scene|space|kitchen|hall\w*|chamber|porch|area)|"
    r"left\s+the\s+(?:room|frame|shot|view|scene|space)|"
    r"walks?\s+(?:out(?:\s+of)?|away|off|off-?screen|out\s+of\s+(?:frame|view|sight))|"
    r"walking\s+(?:out(?:\s+of)?|away|off-?screen)|"
    r"steps?\s+(?:out(?:\s+of)?|outside|away|off-?screen|through\s+the\s+(?:exit|door\w*))|"
    r"runs?\s+(?:out(?:\s+of)?|away|off|off-?screen)|sprints?\s+(?:out(?:\s+of)?|away|off)|"
    r"slips?\s+(?:out(?:\s+of)?|away|through\s+the\s+door)|"
    r"backs?\s+out(?:\s+of)?|retreats?\s+(?:out|from|into\s+the\s+hall\w*)|"
    r"departs?|departing|departed|"
    r"disappears?\s+(?:into|behind|down|through|beneath|under|around|out)|"
    r"vanishes?\s+(?:into|behind|down|through|beneath|under|around|out)|"
    r"closes?\s+the\s+door\s+behind\s+(?:him|her|them|himself|herself|themselves)|"
    r"is\s+gone|no\s+longer\s+(?:in\s+the\s+room|visible|present)"
    r")\b",
    re.IGNORECASE,
)

# Camera pan-away or tight insert/macro shot isolating one subject on a `continue` join without
# implying other on-stage characters physically vanished from the room.
_PAN_AWAY_RE = re.compile(
    r"\b(?:"
    r"pans?\s+away(?:\s+from)?|whip-?pans?\s+away|tilts?\s+away(?:\s+from)?|tracks?\s+away(?:\s+from)?|"
    r"turns?\s+away\s+from|pulls?\s+away\s+from|"
    r"pushes?\s+(?:closely\s+|cleanly\s+|in\s+)?past|dollies?\s+(?:in\s+)?past|"
    r"leaves?\s+[\w<>' -]{1,35}\s+(?:out\s+of\s+frame|off-?screen|behind\s+the\s+camera)|"
    r"racks?\s+focus\s+away\s+from"
    r")\b",
    re.IGNORECASE,
)
_TIGHT_ISOLATION_SHOT_RE = re.compile(
    r"\b(?:extreme\s+close-?up|ecu\b|macro\s+(?:shot|close-?up|insert|view)|insert\s+(?:shot|close-?up)|"
    r"tight\s+(?:insert|macro|detail\s+shot)|detail\s+close-?up\s+of\s+[\w<>' -]{1,25}\b(?:hands?|fingers?|eyes?|boots?|feet|watch|key|lantern|letter))\b",
    re.IGNORECASE,
)

# Heuristics distinguishing environment/place subject definitions or inanimate props from animate characters.
_PERSON_WORD_RE = re.compile(
    r"\b(?:man|woman|boy|girl|person|people|child|teen\w*|elder\w*|courier|diver|hiker|soldier|guard|detective|"
    r"officer|doctor|nurse|pilot|driver|singer|musician|dancer|actor|worker|stranger|figure|character|"
    r"stalker|creature|monster|beast|dog|cat|wolf|horse|bird|robot|android|hero|villain|mother|father|"
    r"sister|brother|friend|partner|agent|captain|chef|waiter|barista)\b",
    re.IGNORECASE,
)
_PLACE_WORD_RE = re.compile(
    rf"\b(?:{SETTING}|cavern|chamber|pier|rooftop|alley|corridor|lobby|elevator|porch| courtyard|"
    r"warehouse|laboratory|station|cabin|apartment|bedroom|bathroom|living\s+room|dining\s+room|cafe|bar)\b",
    re.IGNORECASE,
)
_PROP_WORD_RE = re.compile(
    r"\b(?:lantern|key|sword|gun|pistol|rifle|knife|book|letter|map|phone|laptop|camera|clock|watch|"
    r"ring|amulet|satchel|bag|briefcase|cup|mug|glass|bottle|umbrella|lamp|candle|torch|vehicle|car|truck|train|boat)\b",
    re.IGNORECASE,
)

# Smart CFG=1 Positive Occupancy Lock crowd / public-space opt-out & idempotency patterns.
_OPEN_CROWD_RE = re.compile(
    r"\b(?:"
    r"crowds?|crowded|bystanders?|passersby|passers-by|pedestrians?|extras|onlookers?|spectators?|audience|"
    r"commuters?|shoppers?|patrons?|diners?|guests?|partygoers?|villagers?|townspeople|citizens?|"
    r"bustling|packed\s+(?:street|room|hall|cafe|bar|plaza|market|station|square)|"
    r"busy\s+(?:street|sidewalk|intersection|market|plaza|cafe|terminal|lobby|station)|"
    r"throng|mob|procession|parade|choir|chorus|orchestra|ensemble|troops|soldiers\s+marching"
    r")\b",
    re.IGNORECASE,
)
_EXISTING_OCCUPANCY_RE = re.compile(
    r"(?:"
    r"\bonly\s+.{1,120}?\boccup(?:y|ies)\s+the\s+(?:scene|space|room|frame)\b|"
    r"\bbackground\s+doorways\s+and\s+walkways\s+remain\s+clear\b|"
    r"\bsurrounding\s+walkways\s+and\s+doorways\s+remain\s+(?:empty|clear)\b|"
    r"\bthe\s+space\s+stands\s+clear\s+and\s+unoccupied\b"
    r")",
    re.IGNORECASE,
)
_FRAMING_SHOT_SIZE_RE = re.compile(
    r"\b(extreme\s+wide\s+shot|wide\s+shot| establishing\s+shot|full\s+shot|medium\s+wide\s+shot|"
    r"cowboy\s+shot|medium\s+shot|medium\s+close-?up|close-?up|extreme\s+close-?up|macro\s+shot|"
    r"over-the-shoulder\s+shot|two-?shot|insert\s+shot)\b",
    re.IGNORECASE,
)
_PROSE_CAMERA_SENTENCE_RE = re.compile(
    r"([^.!?\n]*\b(?:the\s+camera|camera\s+movement)\b[^.!?\n]*[.!?]?)",
    re.IGNORECASE,
)


def _clean_space(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    return re.sub(r"\s+", " ", text).strip()


def _listing(items: list[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


def _strip_dialogue(text: str) -> str:
    if not text:
        return ""
    return _DIALOGUE_TAG_RE.sub(" ", text)


def _extract_prompt_sections(prompt: str) -> dict[str, str]:
    """Split a canonical MiniMax H3 prompt into its named sections, or `{'visual': prompt}` for flat prose."""
    if not isinstance(prompt, str) or not prompt.strip():
        return {}
    no_dlg = _DIALOGUE_TAG_RE.sub(lambda m: " " * len(m.group(0)), prompt)
    matches = list(_SECTION_HEADER_RE.finditer(no_dlg))
    if not matches:
        return {"visual": prompt.strip()}
    sections: dict[str, str] = {}
    if matches[0].start() > 0:
        prefix = prompt[:matches[0].start()].strip()
        if prefix:
            sections["alignment"] = prefix
    for idx, match in enumerate(matches):
        key = match.group(1).lower()
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(prompt)
        body = prompt[start:end].strip()
        if key in ("detailed_description", "integrated_multimodal_description"):
            sections["visual"] = (sections.get("visual", "") + "\n" + body).strip() if "visual" in sections else body
            sections["visual_key"] = key
        else:
            sections[key] = body
    return sections


def _split_shots(visual_text: str) -> list[str]:
    """Return per-shot visual bodies (`[Shot 1] ...`, `[Shot 2] ...`) without dialogue tags."""
    cleaned = _strip_dialogue(visual_text).strip()
    if not cleaned:
        return []
    markers = list(_SHOT_MARKER_RE.finditer(cleaned))
    if not markers:
        return [cleaned]
    shots = []
    for idx, match in enumerate(markers):
        start = match.end()
        end = markers[idx + 1].start() if idx + 1 < len(markers) else len(cleaned)
        shot_body = cleaned[start:end].strip()
        if shot_body:
            shots.append(shot_body)
    return shots or [cleaned]


def _timeline_to_dict(timeline_input: dict | rules.Timeline | str | None) -> dict:
    """Normalize a raw timeline dict, JSON string, or parsed `rules.Timeline` into a uniform dict view."""
    if timeline_input is None:
        return {"version": 1, "prompt": "", "boxes": []}
    if isinstance(timeline_input, str):
        parsed_json = json.loads(timeline_input)
        return parsed_json if isinstance(parsed_json, dict) else {"version": 1, "prompt": "", "boxes": []}
    if isinstance(timeline_input, dict):
        return timeline_input
    if isinstance(timeline_input, rules.Timeline):
        tl = timeline_input
        boxes_out = []
        story_list = getattr(tl, "story", None) or []
        placements = getattr(tl, "placements", None) or {}
        for idx, b in enumerate(tl.boxes):
            st = story_list[idx] if idx < len(story_list) and isinstance(story_list[idx], dict) else {}
            item: dict[str, Any] = {
                "id": b.id,
                "frames": b.frames,
                "prompt": b.prompt,
                "seed": b.seed,
                "cut": bool(b.cut),
                "first": b.first,
                "last": b.last,
                "memory": b.memory,
                "memories": list(b.memories or ()),
                "new_scene": bool(b.new_scene),
                "beat": getattr(b, "beat", "") or "",
                "ending_summary": getattr(b, "ending_summary", "") or "",
                "story_outdated": bool(getattr(b, "story_outdated", False)),
                "prompt_origin": getattr(b, "prompt_origin", "ai") or "ai",
                "loop_to_start": bool(getattr(b, "loop_to_start", False)),
            }
            if getattr(b, "prompt_spec", None) is not None:
                item["prompt_spec"] = copy.deepcopy(b.prompt_spec)
            if isinstance(st.get("cast"), dict):
                item["cast"] = dict(st["cast"])
            if isinstance(st.get("schedule"), dict):
                item["schedule"] = copy.deepcopy(st["schedule"])
            if isinstance(st.get("join"), dict):
                item["join"] = dict(st["join"])
            pl = placements.get(b.id)
            if isinstance(pl, dict):
                if pl.get("track"):
                    item["track"] = pl["track"]
                if isinstance(pl.get("start"), int):
                    item["start"] = pl["start"]
            boxes_out.append(item)
        doc: dict[str, Any] = {
            "version": 1,
            "prompt": tl.prompt or "",
            "boxes": boxes_out,
        }
        if tl.bible is not None:
            doc["bible"] = copy.deepcopy(tl.bible)
        if tl.story_data is not None:
            doc["story"] = copy.deepcopy(tl.story_data)
        if tl.tracks is not None:
            doc["tracks"] = copy.deepcopy(tl.tracks)
        return doc
    raise TypeError(f"Unsupported timeline input type: {type(timeline_input)!r}")


def _video_track_sequences(timeline_dict: dict) -> list[tuple[str | None, list[int]]]:
    """Return `[(track_id_or_None, ordered_box_indices), ...]` across all video tracks."""
    boxes = timeline_dict.get("boxes")
    if not isinstance(boxes, list) or not boxes:
        return []
    tracks_raw = timeline_dict.get("tracks")
    if not isinstance(tracks_raw, list) or not tracks_raw:
        valid = [i for i, b in enumerate(boxes) if isinstance(b, dict)]
        return [(None, valid)] if valid else []

    video_track_ids: list[str] = []
    for tr in tracks_raw:
        if not isinstance(tr, dict):
            continue
        t_kind = tr.get("type") or tr.get("kind")
        tid = tr.get("id")
        if t_kind == "video" and isinstance(tid, str) and tid and tid not in video_track_ids:
            video_track_ids.append(tid)

    if not video_track_ids:
        valid = [i for i, b in enumerate(boxes) if isinstance(b, dict)]
        return [(None, valid)] if valid else []

    by_track: dict[str, list[tuple[int, int]]] = {tid: [] for tid in video_track_ids}
    default_tid = video_track_ids[0]
    for idx, box in enumerate(boxes):
        if not isinstance(box, dict):
            continue
        tid = box.get("track")
        target_tid = tid if isinstance(tid, str) and tid in by_track else default_tid
        start = box.get("start")
        start_val = int(start) if type(start) is int else idx * 100000
        by_track[target_tid].append((start_val, idx))

    sequences: list[tuple[str | None, list[int]]] = []
    for tid in video_track_ids:
        entries = by_track[tid]
        if entries:
            entries.sort(key=lambda pair: (pair[0], pair[1]))
            sequences.append((tid, [idx for _, idx in entries]))
    return sequences


def extract_outgoing_camera(box: dict) -> dict[str, str]:
    """Extract a structured outgoing camera state from `box.prompt_spec.shots[-1]` or raw `box.prompt`."""
    empty = {
        "shot_size": "",
        "framing": "",
        "position": "",
        "movement": "",
        "direction": "",
        "secondary_movement": "",
        "secondary_direction": "",
        "speed": "",
        "amplitude": "",
        "subject_followed": "",
        "focus": "",
        "depth_of_field": "",
        "summary": "",
    }
    if not isinstance(box, dict):
        return empty

    spec = box.get("prompt_spec")
    if isinstance(spec, dict) and isinstance(spec.get("shots"), list) and spec["shots"]:
        last_shot = spec["shots"][-1]
        if isinstance(last_shot, dict):
            comp = last_shot.get("composition") if isinstance(last_shot.get("composition"), dict) else {}
            cam = last_shot.get("camera_chain") if isinstance(last_shot.get("camera_chain"), dict) else {}
            out = {
                "shot_size": _clean_space(comp.get("shot_size")),
                "framing": _clean_space(comp.get("framing")),
                "position": _clean_space(cam.get("position")),
                "movement": _clean_space(cam.get("movement")),
                "direction": _clean_space(cam.get("direction")),
                "secondary_movement": _clean_space(cam.get("secondary_movement")),
                "secondary_direction": _clean_space(cam.get("secondary_direction")),
                "speed": _clean_space(cam.get("speed")),
                "amplitude": _clean_space(cam.get("amplitude")),
                "subject_followed": _clean_space(cam.get("subject_followed")),
                "focus": _clean_space(cam.get("focus")),
                "depth_of_field": _clean_space(cam.get("depth_of_field")),
                "summary": "",
            }
            summary_parts = []
            framing_bits = [b for b in (out["shot_size"], out["framing"]) if b]
            if framing_bits:
                summary_parts.append(", ".join(framing_bits))
            move_bits = []
            if out["position"]:
                move_bits.append(out["position"])
            if out["movement"]:
                mv = out["movement"]
                if out["direction"]:
                    mv += f" ({out['direction']})"
                if out["secondary_movement"]:
                    sec = out["secondary_movement"]
                    if out["secondary_direction"]:
                        sec += f" ({out['secondary_direction']})"
                    mv += f" + {sec}"
                if out["speed"] and out["speed"] != "normal":
                    mv += f" at {out['speed']} speed"
                if out["amplitude"] and out["amplitude"] != "normal":
                    mv += f" ({out['amplitude']} amplitude)"
                if out["subject_followed"]:
                    mv += f" following {out['subject_followed']}"
                move_bits.append(mv)
            if move_bits:
                summary_parts.append("; ".join(move_bits))
            optics_bits = [b for b in (out["focus"], out["depth_of_field"]) if b]
            if optics_bits:
                summary_parts.append(", ".join(optics_bits))
            out["summary"] = "; ".join(summary_parts)
            return out

    # Fallback: extract from the last `[Shot N]` of raw `box.prompt`
    prompt = str(box.get("prompt") or "")
    sections = _extract_prompt_sections(prompt)
    shots = _split_shots(sections.get("visual", ""))
    if not shots:
        return empty
    last_text = shots[-1]
    out = dict(empty)
    size_match = _FRAMING_SHOT_SIZE_RE.search(last_text)
    if size_match:
        out["shot_size"] = _clean_space(size_match.group(1))
    cam_matches = list(_PROSE_CAMERA_SENTENCE_RE.finditer(last_text))
    if cam_matches:
        out["movement"] = _clean_space(cam_matches[-1].group(1)).rstrip(".")
    bits = [b for b in (out["shot_size"], out["movement"]) if b]
    out["summary"] = "; ".join(bits)
    return out


def _annotate_subject_tags(text: str, label_to_name: dict[str, str]) -> str:
    """Annotate `<Subject N>` as `<Subject N> (Name)` on first clarity pass when not already named nearby."""
    if not text or not label_to_name:
        return text

    def _sub(match):
        lbl = match.group(0)
        name = label_to_name.get(lbl)
        if not name or name == lbl or name == "Subject":
            return lbl
        after = text[match.end():match.end() + len(name) + 6]
        if re.search(rf"\b{re.escape(name)}\b", after, re.IGNORECASE):
            return lbl
        return f"{lbl} ({name})"

    return _SUBJECT_TAG_RE.sub(_sub, text)


def _label_name_map_for_box(box: dict, bible_by_id: dict[str, dict]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    box_cast = box.get("cast") if isinstance(box.get("cast"), dict) else {}
    for lbl, eid in box_cast.items():
        ent = bible_by_id.get(str(eid))
        if ent and ent.get("name"):
            mapping[str(lbl)] = str(ent["name"]).strip()

    spec = box.get("prompt_spec")
    if isinstance(spec, dict):
        for item in spec.get("subject_definitions") or ():
            if not isinstance(item, dict):
                continue
            lbl = _clean_space(item.get("target"))
            desc = _clean_space(item.get("description"))
            if lbl.startswith("<Subject ") and lbl not in mapping and desc:
                slots = [
                    str(s.get("slot")).lstrip("@")
                    for s in (item.get("sources") or ())
                    if isinstance(s, dict) and s.get("slot")
                ]
                mapping[lbl] = story_bible.opening_name(desc, slots)
    else:
        for lbl, (_s, _e, desc) in story_bible.subject_lines(str(box.get("prompt") or "")).items():
            if lbl not in mapping and desc:
                mapping[lbl] = story_bible.opening_name(desc, story_bible.pictures_of(desc))
    return mapping


def synthesize_ending_state(
    box: dict,
    *,
    timeline_dict: dict | None = None,
    outgoing_camera: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Return `(ending_state_text, source)` for `box`.

    Prefers explicit `box['ending_summary']`; when blank, synthesizes a concrete closing state from
    `prompt_spec.shots[-1]` (`action_chain.final_state` + `subject_state` + `continuity` + `camera_chain`),
    falling back to the last `[Shot N]` of `box['prompt']` or `box['beat']`.
    """
    if not isinstance(box, dict):
        return "", "empty"

    bible_entities = (
        ((timeline_dict or {}).get("bible") or {}).get("entities")
        if isinstance((timeline_dict or {}).get("bible"), dict)
        else []
    )
    bible_by_id = {
        str(e["id"]): e
        for e in (bible_entities or ())
        if isinstance(e, dict) and isinstance(e.get("id"), str)
    }
    label_names = _label_name_map_for_box(box, bible_by_id)
    cam = outgoing_camera if outgoing_camera is not None else extract_outgoing_camera(box)

    explicit = _clean_space(box.get("ending_summary"))
    if explicit:
        return _annotate_subject_tags(explicit, label_names), "ending_summary"

    spec = box.get("prompt_spec")
    if isinstance(spec, dict) and isinstance(spec.get("shots"), list) and spec["shots"]:
        last_shot = spec["shots"][-1]
        if isinstance(last_shot, dict):
            act = last_shot.get("action_chain") if isinstance(last_shot.get("action_chain"), dict) else {}
            st = last_shot.get("subject_state") if isinstance(last_shot.get("subject_state"), dict) else {}
            cont = last_shot.get("continuity") if isinstance(last_shot.get("continuity"), dict) else {}

            pieces: list[str] = []
            final_state = _clean_space(act.get("final_state"))
            if final_state:
                pieces.append(final_state.rstrip("."))
            else:
                fallback_act = (
                    _clean_space(act.get("contact_or_reaction"))
                    or _clean_space(act.get("displacement"))
                    or _clean_space((act.get("additional_actions") or [""])[-1] if act.get("additional_actions") else "")
                    or _clean_space(act.get("primary_action"))
                )
                if fallback_act:
                    pieces.append(fallback_act.rstrip("."))

            state_bits: list[str] = []
            for key in ("summary", "posture", "hands", "gaze", "expression"):
                val = _clean_space(st.get(key))
                if val and not any(val.casefold() in p.casefold() for p in pieces + state_bits):
                    state_bits.append(val.rstrip("."))
            if state_bits:
                pieces.append("; ".join(state_bits[:3]))

            for key in ("recovery", "continuity"):
                val = _clean_space(cont.get(key))
                if val and not any(val.casefold() in p.casefold() for p in pieces):
                    pieces.append(val.rstrip("."))

            cam_summary = _clean_space(cam.get("summary"))
            if cam_summary and not any(cam_summary.casefold() in p.casefold() for p in pieces):
                pieces.append(f"Outgoing camera: {cam_summary.rstrip('.')}")

            if pieces:
                joined = ". ".join(pieces)
                if joined[-1:] not in ".!?":
                    joined += "."
                return _annotate_subject_tags(joined, label_names), "prompt_spec"

    prompt = str(box.get("prompt") or "").strip()
    if prompt:
        sections = _extract_prompt_sections(prompt)
        shots = _split_shots(sections.get("visual", ""))
        if shots:
            last_shot_text = shots[-1]
            sentences = [
                _clean_space(s)
                for s in re.split(r"(?<=[.!?])\s+", last_shot_text)
                if _clean_space(s)
            ]
            non_cam = [s for s in sentences if not _PROSE_CAMERA_SENTENCE_RE.fullmatch(s)]
            picked = non_cam[-1] if non_cam else (sentences[-1] if sentences else "")
            if picked:
                cam_summary = _clean_space(cam.get("summary"))
                if cam_summary and cam_summary.casefold() not in picked.casefold():
                    picked = f"{picked.rstrip('.')}. Outgoing camera: {cam_summary.rstrip('.')}."
                return _annotate_subject_tags(picked, label_names), "prompt"

    beat = _clean_space(box.get("beat"))
    if beat:
        return _annotate_subject_tags(beat, label_names), "beat"

    return "", "empty"


def _infer_unlinked_definition_kind(description: str, roles: set[str]) -> str:
    if roles and roles <= {"environment"}:
        return "place"
    if _PERSON_WORD_RE.search(description):
        return "character"
    if _PLACE_WORD_RE.search(description) and not _PROP_WORD_RE.search(description):
        return "place"
    if _PROP_WORD_RE.search(description):
        return "prop"
    return "character"


def _build_bible_lookup(timeline_dict: dict) -> tuple[dict[str, dict], dict[str, dict], dict[str, dict], list[dict]]:
    bible = timeline_dict.get("bible")
    raw_entities = bible.get("entities") if isinstance(bible, dict) and isinstance(bible.get("entities"), list) else []
    by_id: dict[str, dict] = {}
    by_name: dict[str, dict] = {}
    slot_owners: dict[str, list[dict]] = {}
    ordered: list[dict] = []

    for item in raw_entities:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        eid = item["id"].strip()
        if not eid:
            continue
        name = _clean_space(item.get("name")) or eid
        kind = item.get("kind") if item.get("kind") in ("character", "place", "prop") else "character"
        slots: list[str] = []
        for p in item.get("pictures") or ():
            if isinstance(p, str) and rules.is_picture_slot(p) and p not in slots:
                slots.append(p)
        for look in item.get("looks") or ():
            if isinstance(look, dict):
                for p in look.get("pictures") or ():
                    if isinstance(p, str) and rules.is_picture_slot(p) and p not in slots:
                        slots.append(p)
        rec = {
            "key": f"entity:{eid}",
            "id": eid,
            "name": name,
            "kind": kind,
            "slots": slots,
        }
        by_id[eid] = rec
        by_name[name.casefold()] = rec
        ordered.append(rec)
        for s in slots:
            slot_owners.setdefault(s, []).append(rec)

    by_unique_slot = {slot: owners[0] for slot, owners in slot_owners.items() if len(owners) == 1}
    return by_id, by_name, by_unique_slot, ordered


def _extract_box_subject_defs(box: dict) -> list[dict]:
    """Return normalized subject definition entries `[{label, description, slots, roles}, ...]` from `prompt_spec` or `prompt`."""
    defs: list[dict] = []
    spec = box.get("prompt_spec")
    if isinstance(spec, dict) and isinstance(spec.get("subject_definitions"), list):
        for item in spec["subject_definitions"]:
            if not isinstance(item, dict):
                continue
            label = _clean_space(item.get("target"))
            if not label.startswith("<Subject "):
                continue
            desc = _clean_space(item.get("description"))
            slots: list[str] = []
            roles: set[str] = set()
            for src in item.get("sources") or ():
                if not isinstance(src, dict):
                    continue
                slot = _clean_space(src.get("slot")).lstrip("@")
                if rules.is_picture_slot(slot) and slot not in slots:
                    slots.append(slot)
                role = _clean_space(src.get("role")).lower()
                if role:
                    roles.add(role)
            for slot in story_bible.pictures_of(desc):
                if slot not in slots:
                    slots.append(slot)
            defs.append({"label": label, "description": desc, "slots": slots, "roles": roles})
        if defs:
            return defs

    prompt = str(box.get("prompt") or "")
    for label, (_start, _end, desc_raw) in story_bible.subject_lines(prompt).items():
        desc = _clean_space(desc_raw)
        slots = story_bible.pictures_of(desc)
        roles: set[str] = set()
        for m in re.finditer(r";\s*([a-z_ ]+?)\s+reference:\s*@image\d+", desc, re.IGNORECASE):
            roles.add(_clean_space(m.group(1)).lower())
        if re.search(r"\benvironment\s+reference\b", desc, re.IGNORECASE):
            roles.add("environment")
        defs.append({"label": label, "description": desc, "slots": slots, "roles": roles})
    return defs


def _visual_text_for_box(box: dict, *, part: str = "all") -> str:
    """Extract dialogue-free visual prose for `box` (`part` in `{'all', 'opening', 'closing'}`)."""
    chunks: list[str] = []
    if part in ("all", "opening"):
        join_obj = box.get("join")
        if isinstance(join_obj, dict) and join_obj.get("note"):
            chunks.append(str(join_obj["note"]))
        if box.get("beat"):
            chunks.append(str(box["beat"]))

    spec = box.get("prompt_spec")
    if isinstance(spec, dict) and isinstance(spec.get("shots"), list) and spec["shots"]:
        if part == "all" and spec.get("summary"):
            chunks.append(str(spec["summary"]))
        shots = [s for s in spec["shots"] if isinstance(s, dict)]
        selected_shots = (
            shots[:1] if part == "opening"
            else (shots[-1:] if part == "closing" else shots)
        )
        for shot in selected_shots:
            comp = shot.get("composition") if isinstance(shot.get("composition"), dict) else {}
            st = shot.get("subject_state") if isinstance(shot.get("subject_state"), dict) else {}
            act = shot.get("action_chain") if isinstance(shot.get("action_chain"), dict) else {}
            cam = shot.get("camera_chain") if isinstance(shot.get("camera_chain"), dict) else {}
            cont = shot.get("continuity") if isinstance(shot.get("continuity"), dict) else {}
            for val in (
                comp.get("shot_size"),
                comp.get("framing"),
                st.get("summary"),
                st.get("posture"),
                act.get("initial_state") if part != "closing" else "",
                act.get("trigger") if part != "closing" else "",
                act.get("primary_action"),
                " ".join(str(a) for a in (act.get("additional_actions") or ()) if a),
                act.get("displacement"),
                act.get("contact_or_reaction"),
                act.get("final_state"),
                cam.get("movement"),
                cam.get("direction"),
                cam.get("secondary_movement"),
                cont.get("continuity"),
                cont.get("recovery"),
            ):
                if isinstance(val, str) and val.strip():
                    chunks.append(val.strip())
    else:
        prompt = str(box.get("prompt") or "")
        if prompt:
            sections = _extract_prompt_sections(prompt)
            if part == "all" and sections.get("summary"):
                chunks.append(_strip_dialogue(sections["summary"]))
            shots = _split_shots(sections.get("visual", ""))
            if shots:
                if part == "opening":
                    chunks.append(shots[0])
                elif part == "closing":
                    chunks.append(shots[-1])
                else:
                    chunks.extend(shots)

    if part in ("all", "closing") and box.get("ending_summary"):
        chunks.append(str(box["ending_summary"]))
    if part == "closing" and not chunks and box.get("beat"):
        chunks.append(str(box["beat"]))
    return _strip_dialogue("\n".join(c for c in chunks if c))


def _is_box_authored(box: dict) -> bool:
    if not isinstance(box, dict):
        return False
    if _clean_space(box.get("prompt")) or _clean_space(box.get("beat")) or _clean_space(box.get("ending_summary")):
        return True
    if isinstance(box.get("prompt_spec"), dict):
        return True
    if box.get("cast"):
        return True
    sched = box.get("schedule")
    if isinstance(sched, dict) and (sched.get("entities") or sched.get("place")):
        return True
    return False


def _resolve_box_entities_and_place(
    box: dict,
    by_id: dict[str, dict],
    by_name: dict[str, dict],
    by_unique_slot: dict[str, dict],
    ordered_bible: list[dict],
) -> tuple[list[dict], dict | None]:
    """Resolve `(in_frame_entities, explicit_place)` for `box` across schedule, cast, subject_definitions, and prose."""
    entities_by_key: dict[str, dict] = {}
    entity_order: list[str] = []
    explicit_place: dict | None = None

    def _register(rec: dict, *, label: str = "", slots: list[str] | None = None):
        nonlocal explicit_place
        if rec["kind"] == "place":
            if explicit_place is None:
                explicit_place = {
                    "key": rec["key"],
                    "id": rec.get("id", ""),
                    "name": rec["name"],
                    "kind": "place",
                }
            return
        key = rec["key"]
        if key not in entities_by_key:
            entities_by_key[key] = {
                "key": key,
                "id": rec.get("id", ""),
                "name": rec["name"],
                "kind": rec.get("kind", "character"),
                "labels": [],
                "slots": list(rec.get("slots") or ()),
            }
            entity_order.append(key)
        entry = entities_by_key[key]
        if label and label not in entry["labels"]:
            entry["labels"].append(label)
        for s in slots or ():
            if s not in entry["slots"]:
                entry["slots"].append(s)

    # 1. Explicit `schedule` (`{"entities": [...], "place": ...}`)
    sched = box.get("schedule")
    if isinstance(sched, dict):
        place_id = sched.get("place")
        if isinstance(place_id, str) and place_id.strip():
            p_rec = by_id.get(place_id.strip()) or by_name.get(place_id.strip().casefold())
            if p_rec is not None:
                explicit_place = {
                    "key": p_rec["key"],
                    "id": p_rec["id"],
                    "name": p_rec["name"],
                    "kind": "place",
                }
            else:
                explicit_place = {
                    "key": f"place:{place_id.strip().casefold()}",
                    "id": "",
                    "name": place_id.strip(),
                    "kind": "place",
                }
        for raw_eid in sched.get("entities") or ():
            if not isinstance(raw_eid, str) or not raw_eid.strip():
                continue
            ent = by_id.get(raw_eid.strip()) or by_name.get(raw_eid.strip().casefold())
            if ent is not None:
                _register(ent)

    # Optional raw draft `box["place"]` string
    raw_place = box.get("place")
    if explicit_place is None and isinstance(raw_place, str) and raw_place.strip():
        p_rec = by_id.get(raw_place.strip()) or by_name.get(raw_place.strip().casefold())
        if p_rec is not None:
            explicit_place = {
                "key": p_rec["key"],
                "id": p_rec["id"],
                "name": p_rec["name"],
                "kind": "place",
            }
        else:
            explicit_place = {
                "key": f"place:{raw_place.strip().casefold()}",
                "id": "",
                "name": raw_place.strip(),
                "kind": "place",
            }

    # 2. Explicit `box.cast` (`{"<Subject 1>": "e1"}` or draft list `["Elena"]`)
    raw_cast = box.get("cast")
    cast_map: dict[str, str] = {}
    if isinstance(raw_cast, dict):
        for lbl, target in raw_cast.items():
            if not isinstance(lbl, str) or not isinstance(target, str):
                continue
            cast_map[lbl.strip()] = target.strip()
            ent = by_id.get(target.strip()) or by_name.get(target.strip().casefold())
            if ent is not None:
                _register(ent, label=lbl.strip())
    elif isinstance(raw_cast, list):
        for cname in raw_cast:
            if not isinstance(cname, str) or not cname.strip():
                continue
            ent = by_id.get(cname.strip()) or by_name.get(cname.strip().casefold())
            if ent is not None:
                _register(ent)
            else:
                _register({
                    "key": f"name:{cname.strip().casefold()}",
                    "id": "",
                    "name": cname.strip(),
                    "kind": "character",
                    "slots": [],
                })

    # 3. `subject_definitions` in `prompt_spec` or `prompt`
    bible_by_len = sorted(ordered_bible, key=lambda e: len(e["name"]), reverse=True)
    for sdef in _extract_box_subject_defs(box):
        lbl = sdef["label"]
        desc = sdef["description"]
        slots = sdef["slots"]
        roles = sdef["roles"]

        matched_ent: dict | None = None
        linked_id = cast_map.get(lbl)
        if linked_id:
            matched_ent = by_id.get(linked_id) or by_name.get(linked_id.casefold())
        if matched_ent is None and desc:
            for cand in bible_by_len:
                if re.search(rf"(?<!\w){re.escape(cand['name'])}(?!\w)", desc, re.IGNORECASE):
                    matched_ent = cand
                    break
        if matched_ent is None and slots:
            for sl in slots:
                if sl in by_unique_slot:
                    matched_ent = by_unique_slot[sl]
                    break

        if matched_ent is not None:
            _register(matched_ent, label=lbl, slots=slots)
            continue

        inferred_kind = _infer_unlinked_definition_kind(desc, roles)
        extracted_name = story_bible.opening_name(desc, slots) if desc else lbl
        clean_cf = extracted_name.casefold()
        is_generic_slot_name = clean_cf.startswith("subject from @") or clean_cf == "subject"
        if slots and is_generic_slot_name:
            key = f"slot:{slots[0]}"
            disp_name = f"{lbl} (@{slots[0]})"
        elif clean_cf and not is_generic_slot_name:
            key = f"name:{clean_cf}"
            disp_name = extracted_name
        elif slots:
            key = f"slot:{slots[0]}"
            disp_name = extracted_name
        else:
            key = f"subject:{lbl}"
            disp_name = lbl

        _register(
            {
                "key": key,
                "id": "",
                "name": disp_name,
                "kind": inferred_kind,
                "slots": slots,
            },
            label=lbl,
            slots=slots,
        )

    # 4. Whole-word mentions of known `bible` entities in visual prose / beat (guarded against absence phrasing)
    visual_all = _visual_text_for_box(box, part="all")
    if visual_all and bible_by_len:
        clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(visual_all) if c.strip()]
        for cand in bible_by_len:
            if cand["key"] in entities_by_key:
                continue
            if cand["kind"] == "place" and explicit_place is not None:
                continue
            pat = re.compile(rf"(?<!\w){re.escape(cand['name'])}(?!\w)", re.IGNORECASE)
            positive_hit = False
            for clause_text in clauses:
                if not pat.search(clause_text):
                    continue
                if _ENTITY_ABSENCE_CONTEXT_RE.search(clause_text):
                    continue
                positive_hit = True
                break
            if positive_hit:
                _register(cand)

    return [entities_by_key[k] for k in entity_order], explicit_place


def _entity_mentioned_in_clause(entity: dict, clause_text: str) -> bool:
    for lbl in entity.get("labels") or ():
        if lbl and lbl in clause_text:
            return True
    name = entity.get("name") or ""
    if name and not name.startswith("<Subject "):
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", clause_text, re.IGNORECASE):
            return True
    return False


def _entity_matches_action(
    entity: dict,
    all_clip_entities: list[dict],
    text: str,
    pattern: re.Pattern,
) -> str:
    """Return the matched action snippet if `pattern` applies to `entity` in `text` (non-negated), else `""`."""
    if not text:
        return ""
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(text) if c.strip()]
    sole_entity = len(all_clip_entities) <= 1

    for clause_text in clauses:
        m = pattern.search(clause_text)
        if not m:
            continue
        # Reject negated verbs immediately preceding the match ("does not leave", "never enters")
        prefix = clause_text[max(0, m.start() - 32):m.start()]
        if _NEGATED_ACTION_RE.search(prefix):
            continue
        if _entity_mentioned_in_clause(entity, clause_text):
            return _clean_space(m.group(0))
        if sole_entity:
            other_named = any(
                other["key"] != entity["key"] and _entity_mentioned_in_clause(other, clause_text)
                for other in all_clip_entities
            )
            if not other_named:
                return _clean_space(m.group(0))
    return ""


def _box_has_camera_reveal(box: dict, all_visual_text: str) -> str:
    m = _CAMERA_REVEAL_RE.search(all_visual_text)
    if m:
        return _clean_space(m.group(0))
    spec = box.get("prompt_spec")
    if isinstance(spec, dict) and isinstance(spec.get("shots"), list) and spec["shots"]:
        first_shot = spec["shots"][0]
        if isinstance(first_shot, dict):
            cam = first_shot.get("camera_chain") if isinstance(first_shot.get("camera_chain"), dict) else {}
            for key in ("movement", "secondary_movement"):
                mv = _clean_space(cam.get(key)).lower()
                if mv in _REVEAL_CAMERA_MOVEMENTS:
                    return mv
    return ""


def _box_has_pan_away_or_tight_isolation(box: dict, opening_and_all_text: str) -> bool:
    if _PAN_AWAY_RE.search(opening_and_all_text) or _TIGHT_ISOLATION_SHOT_RE.search(opening_and_all_text):
        return True
    spec = box.get("prompt_spec")
    if isinstance(spec, dict) and isinstance(spec.get("shots"), list) and spec["shots"]:
        first_shot = spec["shots"][0]
        if isinstance(first_shot, dict):
            comp = first_shot.get("composition") if isinstance(first_shot.get("composition"), dict) else {}
            shot_size = _clean_space(comp.get("shot_size"))
            framing = _clean_space(comp.get("framing"))
            if _TIGHT_ISOLATION_SHOT_RE.search(f"{shot_size} {framing}"):
                return True
    return False


def _public_entity_summary(ent: dict, **extra) -> dict[str, Any]:
    out: dict[str, Any] = {
        "key": ent["key"],
        "id": ent.get("id", ""),
        "name": ent["name"],
        "kind": ent.get("kind", "character"),
    }
    if ent.get("labels"):
        out["labels"] = list(ent["labels"])
    if ent.get("slots"):
        out["slots"] = list(ent["slots"])
    out.update(extra)
    return out


def _analyze_timeline(timeline_input: dict | rules.Timeline | str | None) -> tuple[list[dict], list[dict]]:
    """Core single-pass symbolic scene-state ledger & continuity auditor across all video tracks."""
    timeline_dict = _timeline_to_dict(timeline_input)
    boxes = timeline_dict.get("boxes")
    if not isinstance(boxes, list) or not boxes:
        return [], []

    by_id, by_name, by_unique_slot, ordered_bible = _build_bible_lookup(timeline_dict)
    has_bible_entities = bool(ordered_bible)
    ledger_by_index: dict[int, dict] = {}
    diagnostics: list[dict] = []

    for track_id, track_indices in _video_track_sequences(timeline_dict):
        scene_id = 0
        on_stage: dict[str, dict] = {}
        off_stage: dict[str, dict] = {}
        active_place: dict | None = None
        scene_seeded = False
        prev_idx: int | None = None

        for pos, idx in enumerate(track_indices):
            box = boxes[idx]
            box_id = str(box.get("id") or f"box{idx + 1}")
            is_cut = bool(box.get("cut"))
            is_new_scene = bool(box.get("new_scene"))
            raw_join_kind = ((box.get("join") or {}).get("kind") if isinstance(box.get("join"), dict) else "") or ""

            if pos == 0:
                join_kind = "opening"
                starts_new_scene = True
            elif is_new_scene:
                join_kind = "new_scene"
                starts_new_scene = True
            elif is_cut:
                join_kind = "cut"
                starts_new_scene = False
            elif raw_join_kind == "transition":
                join_kind = "transition"
                starts_new_scene = False
            else:
                join_kind = "continue"
                starts_new_scene = False

            if starts_new_scene:
                scene_id += 1
                on_stage = {}
                off_stage = {}
                active_place = None
                scene_seeded = False

            incoming_on_stage = [_public_entity_summary(e) for e in on_stage.values()]
            incoming_off_stage = [dict(e) for e in off_stage.values()]
            prev_place = copy.deepcopy(active_place)
            prev_box = boxes[prev_idx] if prev_idx is not None else None
            prev_box_id = str(prev_box.get("id") or f"box{(prev_idx or 0) + 1}") if prev_box is not None else ""

            in_frame, explicit_place = _resolve_box_entities_and_place(
                box, by_id, by_name, by_unique_slot, ordered_bible
            )
            authored = _is_box_authored(box)
            visual_all = _visual_text_for_box(box, part="all")
            visual_closing = _visual_text_for_box(box, part="closing")
            camera_reveal_cue = _box_has_camera_reveal(box, visual_all)
            pan_away_or_tight = _box_has_pan_away_or_tight_isolation(box, visual_all)

            entered_entities: list[dict] = []
            exited_entities: list[dict] = []

            # Audit 1: Same-scene cut with `memory == "off"`
            if not starts_new_scene and join_kind == "cut":
                mem = str(box.get("memory") or "off").strip().lower()
                if mem == "off":
                    has_cast_binding = has_bible_entities and (
                        bool(box.get("cast"))
                        or (
                            isinstance(box.get("schedule"), dict)
                            and bool(box["schedule"].get("entities") or box["schedule"].get("place"))
                        )
                    )
                    suggested = "cast" if has_cast_binding else "scene"
                    diagnostics.append({
                        "code": CODE_SAME_SCENE_CUT_MEMORY_OFF,
                        "kind": CODE_SAME_SCENE_CUT_MEMORY_OFF,
                        "severity": "warning",
                        "box_id": box_id,
                        "box_index": idx,
                        "clip_number": idx + 1,
                        "previous_box_id": prev_box_id,
                        "previous_index": prev_idx,
                        "join_kind": join_kind,
                        "memory": "off",
                        "suggested_memory": suggested,
                        "message": (
                            f"Clip {idx + 1} ({box_id}) is a same-scene cut from Clip {(prev_idx or 0) + 1} "
                            f"with visual memory set to 'off'; switch memory to {suggested!r} so H3 preserves "
                            "room layout, lighting, and character appearance across the cut."
                        ),
                    })

            # Audit 2: Location / place jump without `new_scene=True`
            if not starts_new_scene and explicit_place is not None and prev_place is not None:
                same_place = (
                    explicit_place["key"] == prev_place["key"]
                    or explicit_place["name"].casefold() == prev_place["name"].casefold()
                )
                if not same_place and join_kind != "transition":
                    diagnostics.append({
                        "code": CODE_PLACE_JUMP,
                        "kind": CODE_PLACE_JUMP,
                        "severity": "warning",
                        "box_id": box_id,
                        "box_index": idx,
                        "clip_number": idx + 1,
                        "previous_box_id": prev_box_id,
                        "previous_index": prev_idx,
                        "join_kind": join_kind,
                        "previous_place": prev_place["name"],
                        "next_place": explicit_place["name"],
                        "previous_place_id": prev_place.get("id", ""),
                        "next_place_id": explicit_place.get("id", ""),
                        "message": (
                            f"Clip {idx + 1} ({box_id}) changes location from {prev_place['name']!r} to "
                            f"{explicit_place['name']!r} on a {join_kind!r} join without new_scene=True; "
                            "mark new_scene=True or add an explicit spatial transition."
                        ),
                    })

            if explicit_place is not None:
                active_place = copy.deepcopy(explicit_place)

            # Audit 3 & Ledger Update: Presence transitions across non-`new_scene` joins
            in_frame_keys = {e["key"] for e in in_frame}

            if starts_new_scene or not scene_seeded:
                for ent in in_frame:
                    on_stage[ent["key"]] = copy.deepcopy(ent)
                if authored:
                    scene_seeded = True
            else:
                # 3a. Newly appearing entities (not currently in `on_stage`)
                for ent in in_frame:
                    ekey = ent["key"]
                    if ekey in on_stage:
                        # Refresh labels/slots for current clip
                        on_stage[ekey]["labels"] = list(ent.get("labels") or ())
                        for s in ent.get("slots") or ():
                            if s not in on_stage[ekey]["slots"]:
                                on_stage[ekey]["slots"].append(s)
                        continue

                    was_off_stage = off_stage.get(ekey)
                    entrance_cue = _entity_matches_action(ent, in_frame, visual_all, _ENTRANCE_RE)
                    # An entity who already exited the scene earlier must physically enter/return;
                    # a never-seen entity in the room can be motivated by either an entrance verb or a camera reveal.
                    if was_off_stage is not None:
                        motivated = bool(entrance_cue)
                        reason = entrance_cue
                    else:
                        motivated = bool(entrance_cue or camera_reveal_cue)
                        reason = entrance_cue or camera_reveal_cue

                    entered_entities.append(
                        _public_entity_summary(
                            ent,
                            motivated=motivated,
                            reason=reason,
                            previously_exited=was_off_stage is not None,
                        )
                    )
                    if not motivated and ent.get("kind") != "prop":
                        exited_box = was_off_stage.get("exited_in_box") if was_off_stage else None
                        exit_note = (
                            f" after exiting earlier in Clip {(was_off_stage['exited_at_index'] + 1)} ({exited_box})"
                            if was_off_stage
                            else f" after being absent in Clip {(prev_idx or 0) + 1} ({prev_box_id})"
                        )
                        diagnostics.append({
                            "code": CODE_UNANNOUNCED_POP_IN,
                            "kind": CODE_UNANNOUNCED_POP_IN,
                            "severity": "warning",
                            "box_id": box_id,
                            "box_index": idx,
                            "clip_number": idx + 1,
                            "previous_box_id": prev_box_id,
                            "previous_index": prev_idx,
                            "join_kind": join_kind,
                            "entity": ent["name"],
                            "entity_id": ent.get("id", ""),
                            "previously_exited": was_off_stage is not None,
                            "exited_in_box": exited_box,
                            "message": (
                                f"{ent['name']!r} appears in Clip {idx + 1} ({box_id}) on a {join_kind!r} join"
                                f"{exit_note} without an entrance action or camera-reveal cue."
                            ),
                        })

                    off_stage.pop(ekey, None)
                    on_stage[ekey] = copy.deepcopy(ent)

                # 3b. Missing on-stage entities on continuous (`continue` / `transition`) joins
                if join_kind in ("continue", "transition") and authored:
                    for ekey, staged_ent in list(on_stage.items()):
                        if ekey in in_frame_keys:
                            continue
                        if staged_ent.get("kind") == "prop":
                            continue
                        exit_in_curr = _entity_matches_action(staged_ent, in_frame, visual_all, _EXIT_RE)
                        if exit_in_curr:
                            exited_rec = _public_entity_summary(
                                staged_ent,
                                exited_in_box=box_id,
                                exited_at_index=idx,
                                reason=exit_in_curr,
                            )
                            exited_entities.append(exited_rec)
                            off_stage[ekey] = exited_rec
                            on_stage.pop(ekey, None)
                            continue
                        if pan_away_or_tight:
                            # Camera panned away or pushed into a tight detail insert; entity stays on-stage in room.
                            continue
                        diagnostics.append({
                            "code": CODE_UNEXPLAINED_VANISH,
                            "kind": CODE_UNEXPLAINED_VANISH,
                            "severity": "warning",
                            "box_id": box_id,
                            "box_index": idx,
                            "clip_number": idx + 1,
                            "previous_box_id": prev_box_id,
                            "previous_index": prev_idx,
                            "join_kind": join_kind,
                            "entity": staged_ent["name"],
                            "entity_id": staged_ent.get("id", ""),
                            "message": (
                                f"On-stage entity {staged_ent['name']!r} from Clip {(prev_idx or 0) + 1} ({prev_box_id}) "
                                f"vanishes in continuing Clip {idx + 1} ({box_id}) without an exit action or camera pan-away."
                            ),
                        })
                        # Remove from active on-stage so a sudden re-appearance in Clip N+1 is also caught.
                        on_stage.pop(ekey, None)

            # 4. Explicit exits occurring during Clip `idx` (applies to opening, cut, and continue clips alike)
            exit_scan_text = f"{visual_all}\n{visual_closing}".strip()
            for ent in list(in_frame):
                ekey = ent["key"]
                if ekey not in on_stage:
                    continue
                exit_cue = _entity_matches_action(ent, in_frame, exit_scan_text, _EXIT_RE)
                if exit_cue:
                    exited_rec = _public_entity_summary(
                        ent,
                        exited_in_box=box_id,
                        exited_at_index=idx,
                        reason=exit_cue,
                    )
                    exited_entities.append(exited_rec)
                    off_stage[ekey] = exited_rec
                    on_stage.pop(ekey, None)

            outgoing_cam = extract_outgoing_camera(box)
            ending_state, ending_source = synthesize_ending_state(
                box,
                timeline_dict=timeline_dict,
                outgoing_camera=outgoing_cam,
            )

            ledger_by_index[idx] = {
                "box_id": box_id,
                "box_index": idx,
                "clip_number": idx + 1,
                "track": track_id,
                "scene_id": scene_id,
                "join_kind": join_kind,
                "incoming_on_stage_entities": incoming_on_stage,
                "incoming_off_stage_entities": incoming_off_stage,
                "in_frame_entities": [_public_entity_summary(e) for e in in_frame],
                "entered_entities": entered_entities,
                "exited_entities": exited_entities,
                "on_stage_entities": [_public_entity_summary(e) for e in on_stage.values()],
                "off_stage_entities": [dict(e) for e in off_stage.values()],
                "active_place": copy.deepcopy(active_place),
                "explicit_place": copy.deepcopy(explicit_place),
                "outgoing_camera": outgoing_cam,
                "ending_state": ending_state,
                "ending_state_source": ending_source,
            }
            prev_idx = idx

    ordered_ledger = [ledger_by_index[i] for i in sorted(ledger_by_index)]
    diagnostics.sort(key=lambda d: (d["box_index"], d["code"], d.get("entity", "")))
    return ordered_ledger, diagnostics


def build_scene_ledger(timeline_dict: dict | rules.Timeline | str | None) -> list[dict]:
    """Build per-clip symbolic scene-state & entity presence ledger snapshots across the timeline."""
    ledger, _ = _analyze_timeline(timeline_dict)
    return ledger


def audit_timeline_continuity(timeline_dict: dict | rules.Timeline | str | None) -> list[dict]:
    """Audit a timeline for entity pop-ins, unexplained vanishes on continuations, place jumps, and memory='off' same-scene cuts."""
    _, diagnostics = _analyze_timeline(timeline_dict)
    return diagnostics


def audit_timeline_continuity_by_box(timeline_dict: dict | rules.Timeline | str | None) -> dict[int, list[dict]]:
    """Return `audit_timeline_continuity` diagnostics grouped by 0-based `box_index`."""
    grouped: dict[int, list[dict]] = {}
    for item in audit_timeline_continuity(timeline_dict):
        grouped.setdefault(item["box_index"], []).append(item)
    return grouped


def resolve_same_scene_cut_memory(timeline_dict: dict, box: dict) -> str:
    """Choose `'cast'` when Cast entities exist and `box` binds cast/schedule, else `'scene'`."""
    bible = timeline_dict.get("bible") if isinstance(timeline_dict, dict) else None
    has_entities = bool(
        isinstance(bible, dict)
        and isinstance(bible.get("entities"), list)
        and any(isinstance(e, dict) and e.get("id") for e in bible["entities"])
    )
    if has_entities and isinstance(box, dict):
        has_cast = bool(box.get("cast"))
        sched = box.get("schedule")
        has_sched = isinstance(sched, dict) and bool(sched.get("entities") or sched.get("place"))
        if has_cast or has_sched:
            return "cast"
    return "scene"


def upgrade_same_scene_cut_memory(
    timeline_dict: dict,
    box: dict,
    *,
    has_preceding_clip: bool = True,
) -> bool:
    """When `box` is a same-scene `cut` (`cut=True, new_scene=False`) with `memory == 'off'`, upgrade to `'cast'` or `'scene'`.

    Returns True if `box['memory']` was upgraded.
    """
    if not has_preceding_clip or not isinstance(box, dict):
        return False
    if not bool(box.get("cut")) or bool(box.get("new_scene")):
        return False
    mem = box.get("memory")
    if mem not in (None, "", "off"):
        return False
    box["memory"] = resolve_same_scene_cut_memory(timeline_dict, box)
    return True


def _format_entity_tag(ent: dict) -> str:
    eid = ent.get("id")
    return f"{ent['name']} [{eid}]" if eid else str(ent["name"])


def build_continuity_contract_block(
    timeline_dict: dict,
    *,
    box_index: int | None = None,
    for_outline: bool = False,
    seed_boxes: list[dict] | None = None,
) -> str:
    """Build the explicit `ON-STAGE ROSTER` / `OFF-STAGE / EXITED` / `INCOMING SEAM STATE` contract for Story Writer."""
    working = _timeline_to_dict(timeline_dict)
    if for_outline:
        if seed_boxes:
            seed_tl = dict(working, boxes=list(seed_boxes))
            ledger = build_scene_ledger(seed_tl)
        else:
            ledger = build_scene_ledger(working)

        last = ledger[-1] if ledger else None
        if last is not None and (seed_boxes or any(_is_box_authored(b) for b in (working.get("boxes") or ()))):
            on_list = [_format_entity_tag(e) for e in last["on_stage_entities"]]
            off_list = [
                f"{_format_entity_tag(e)} (exited in Clip {e['exited_at_index'] + 1})"
                for e in last["off_stage_entities"]
            ]
            place_str = _format_entity_tag(last["active_place"]) if last["active_place"] else "Current established location"
            end_str = last["ending_state"] or "Continue smoothly from the preceding locked clip."
            cam_str = (last["outgoing_camera"] or {}).get("summary") or ""
            seam_bits = [f"Active location: {place_str}.", f"Outgoing state of Clip {last['clip_number']}: {end_str}"]
            if cam_str and cam_str.casefold() not in end_str.casefold():
                seam_bits.append(f"Outgoing camera: {cam_str}.")
            on_text = ", ".join(on_list) if on_list else "None currently in frame (introduce any entering character explicitly)."
            off_text = (
                ", ".join(off_list)
                if off_list
                else "None exited yet (once a character exits in an earlier beat, keep them off-stage in same-scene beats unless a beat explicitly depicts their entrance/return)."
            )
            seam_text = " ".join(seam_bits)
        else:
            bible_ents = (working.get("bible") or {}).get("entities") if isinstance(working.get("bible"), dict) else []
            char_names = [
                f"{e.get('name')} [{e['id']}]"
                for e in (bible_ents or ())
                if isinstance(e, dict) and e.get("id") and e.get("name") and e.get("kind") != "place"
            ]
            on_text = (
                "Track per-beat `cast` explicitly across every scene span"
                + (f" (available Cast: {', '.join(char_names)})." if char_names else ".")
                + " Never pop an unannounced person into a `continue` or same-scene `cut` beat without writing their physical entrance or camera reveal in `beat`."
            )
            off_text = (
                "Once any character exits a room/space in a beat, omit them from subsequent same-scene beats' `cast` "
                "and visuals unless a later beat explicitly depicts their entrance or return."
            )
            seam_text = (
                "Keep `place` identical across `'continue'` and same-scene `'cut'` beats; use `join: 'new_scene'` "
                "whenever jumping to a new location or resetting room occupancy."
            )

        return "\n".join([
            "Scene Continuity & Presence Contract (CFG=1 Anti-Popping Ledger):",
            f"- ON-STAGE ROSTER: {on_text}",
            f"- OFF-STAGE / EXITED (DO NOT SPAWN WITHOUT EXPLICIT ENTRANCE ACTION): {off_text}",
            f"- INCOMING SEAM STATE: {seam_text}",
        ])

    # Single-clip `expand_clip` contract
    boxes = working.get("boxes") or []
    if box_index is None or not (0 <= box_index < len(boxes)):
        return ""
    ledger = build_scene_ledger(working)
    entry = next((item for item in ledger if item["box_index"] == box_index), None)
    if entry is None:
        return ""

    join_kind = entry["join_kind"]
    box = boxes[box_index]
    by_id, _, _, _ = _build_bible_lookup(working)

    # Identify who is scheduled/targeted in this clip as well
    scheduled_names: list[str] = []
    sched = box.get("schedule") if isinstance(box.get("schedule"), dict) else {}
    for eid in sched.get("entities") or ():
        ent = by_id.get(str(eid))
        if ent:
            tag = _format_entity_tag(ent)
            if tag not in scheduled_names:
                scheduled_names.append(tag)

    if join_kind in ("opening", "new_scene"):
        on_text = (
            ", ".join(scheduled_names)
            if scheduled_names
            else "Establish only the characters required by this opening scene beat; keep background spaces free of unscheduled bystanders."
        )
        off_text = "None (fresh scene boundary resets prior room occupancy; do NOT carry over characters from unrelated earlier scenes unless scheduled here)."
        seam_text = (
            "Opening clip of the sequence — establish clean spatial layout, consistent lighting, and clear subject positions."
            if join_kind == "opening"
            else "Starts a NEW SCENE (`new_scene=True`) — establish the new location cleanly without carrying old room state."
        )
    else:
        # Find preceding clip on the same track
        prev_entry = None
        for _, seq in _video_track_sequences(working):
            if box_index in seq:
                pos = seq.index(box_index)
                if pos > 0:
                    prev_idx = seq[pos - 1]
                    prev_entry = next((it for it in ledger if it["box_index"] == prev_idx), None)
                break

        inc_on = [_format_entity_tag(e) for e in entry["incoming_on_stage_entities"]]
        inc_off = [
            f"{_format_entity_tag(e)} (exited in Clip {e['exited_at_index'] + 1})"
            for e in entry["incoming_off_stage_entities"]
        ]
        newly_scheduled = [n for n in scheduled_names if n not in inc_on]

        if inc_on:
            on_text = ", ".join(inc_on)
            if newly_scheduled:
                on_text += (
                    f" | Newly scheduled in this clip: {', '.join(newly_scheduled)} "
                    "(MUST depict an explicit physical entrance action or camera-reveal movement — never pop them into frame)."
                )
        elif scheduled_names:
            on_text = (
                f"{', '.join(scheduled_names)} "
                "(absent in preceding clip — depict an explicit entrance or camera reveal rather than an unmotivated pop-in)."
            )
        else:
            on_text = "No previously established on-stage characters (do not spawn unannounced people without an explicit entrance or reveal)."

        off_text = (
            ", ".join(inc_off)
            if inc_off
            else "None exited in this scene yet"
        ) + " — NEVER place exited or unscheduled people in the frame or background without an explicit entrance action."

        place_obj = (prev_entry or entry).get("active_place")
        place_bit = f"Active location: {_format_entity_tag(place_obj)}. " if place_obj else ""
        if prev_entry is not None:
            prev_num = prev_entry["clip_number"]
            prev_end = prev_entry["ending_state"] or "Maintain visual, lighting, and spatial continuity from the preceding clip."
            prev_cam = (prev_entry.get("outgoing_camera") or {}).get("summary") or ""
            cam_bit = (
                f" Outgoing camera: {prev_cam}."
                if prev_cam and prev_cam.casefold() not in prev_end.casefold()
                else ""
            )
            if join_kind in ("continue", "transition"):
                mode_rule = (
                    f"Seamless continuation from Clip {prev_num} (`cut=False`): match Clip {prev_num}'s exact final subject "
                    "positions, poses, prop ownership, motion trajectory, camera framing, and exposure at t=0.0s with zero reset, "
                    "and keep all on-stage subjects accounted for unless they physically exit or the camera pans away."
                )
            else:
                mode_rule = (
                    f"Same-scene camera cut from Clip {prev_num} (`cut=True, new_scene=False`): new camera angle in the "
                    "exact same room and moment; preserve 180-degree spatial blocking, wardrobe, props, and lighting."
                )
            seam_text = f"{place_bit}{mode_rule} Incoming state from Clip {prev_num}: {prev_end}{cam_bit}"
        else:
            seam_text = f"{place_bit}Maintain strict same-scene spatial, wardrobe, and lighting continuity."

    cfg_note = (
        "- CFG=1 POSITIVE OCCUPANCY RULE: MiniMax H3 runs at CFG=1 with no negative prompt; never write negative "
        "exclusions like 'no strangers' or 'no bystanders'. Keep the room roster closed using positive literal framing "
        "describing only the active on-stage subjects and clear background space."
    )
    return "\n".join([
        "Scene Continuity & Presence Contract (CFG=1 Anti-Popping Ledger):",
        f"- ON-STAGE ROSTER: {on_text}",
        f"- OFF-STAGE / EXITED (DO NOT SPAWN WITHOUT EXPLICIT ENTRANCE ACTION): {off_text}",
        f"- INCOMING SEAM STATE: {seam_text}",
        cfg_note,
    ])


def should_apply_occupancy_lock(prompt_context: str = "") -> bool:
    """Return True when `prompt_context` describes a closed-roster scene without crowds and lacks an existing lock."""
    text = _strip_dialogue(str(prompt_context or ""))
    if not text.strip():
        return True
    if _EXISTING_OCCUPANCY_RE.search(text):
        return False
    if _OPEN_CROWD_RE.search(text):
        return False
    return True


def build_positive_occupancy_clause(
    active_subjects: list[str] | tuple[str, ...] | None,
    *,
    empty_room: bool = False,
    prompt_context: str = "",
    smart: bool = True,
) -> str:
    """Build a CFG=1 positive literal occupancy clause (zero negative-noun tokens like 'strangers' or 'bystanders')."""
    if smart and not should_apply_occupancy_lock(prompt_context):
        return ""

    cleaned: list[str] = []
    for item in active_subjects or ():
        tok = _clean_space(item)
        if tok and tok not in cleaned:
            cleaned.append(tok)

    if cleaned:
        verb = "occupies" if len(cleaned) == 1 else "occupy"
        return f"Only {_listing(cleaned)} {verb} the scene; background doorways and walkways remain clear."
    if empty_room:
        return "The space stands clear and unoccupied; background doorways and walkways remain clear."
    return ""


def _active_character_subjects_from_prompt_or_ledger(
    prompt_text: str,
    *,
    timeline_dict: dict | None = None,
    box_index: int | None = None,
) -> tuple[list[str], bool]:
    """Derive `(active_subject_labels_or_names, is_empty_room)` excluding places and inanimate props."""
    if timeline_dict is not None and box_index is not None:
        working = _timeline_to_dict(timeline_dict)
        boxes = working.get("boxes") or []
        if 0 <= box_index < len(boxes):
            box = boxes[box_index]
            by_id, by_name, by_unique_slot, ordered_bible = _build_bible_lookup(working)
            in_frame, explicit_place = _resolve_box_entities_and_place(
                box, by_id, by_name, by_unique_slot, ordered_bible
            )
            char_tokens: list[str] = []
            for ent in in_frame:
                if ent.get("kind") != "character":
                    continue
                labels = ent.get("labels") or []
                tok = labels[0] if labels else ent["name"]
                if tok and tok not in char_tokens:
                    char_tokens.append(tok)
            if char_tokens:
                return char_tokens, False
            if not in_frame and (explicit_place is not None or _is_box_authored(box)):
                return [], True

    # Fallback: inspect `subject_definitions:` in `prompt_text`
    found_defs = story_bible.subject_lines(prompt_text)
    if found_defs:
        subjects: list[str] = []
        for label, (_s, _e, desc) in found_defs.items():
            roles: set[str] = set()
            if re.search(r"\benvironment\s+reference\b", desc, re.IGNORECASE):
                roles.add("environment")
            kind = _infer_unlinked_definition_kind(desc, roles)
            if kind == "character":
                subjects.append(label)
        return subjects, (len(subjects) == 0)

    return [], False


def inject_positive_occupancy_lock(
    prompt_text: str,
    active_subjects: list[str] | tuple[str, ...] | None = None,
    *,
    empty_room: bool = False,
    timeline_dict: dict | None = None,
    box_index: int | None = None,
    smart: bool = True,
) -> str:
    """Idempotently inject a CFG=1 positive occupancy clause into `[Shot 1]` (or prose body) of `prompt_text`."""
    text = str(prompt_text or "")
    if not text.strip():
        return text

    resolved_subjects = list(active_subjects) if active_subjects is not None else None
    resolved_empty = empty_room
    if resolved_subjects is None:
        resolved_subjects, inferred_empty = _active_character_subjects_from_prompt_or_ledger(
            text, timeline_dict=timeline_dict, box_index=box_index
        )
        if not resolved_empty:
            resolved_empty = inferred_empty

    clause_text = build_positive_occupancy_clause(
        resolved_subjects,
        empty_room=resolved_empty,
        prompt_context=text,
        smart=smart,
    )
    if not clause_text:
        return text

    # Locate visual section (`detailed_description:` or `integrated_multimodal_description:`) if structured
    no_dlg = _DIALOGUE_TAG_RE.sub(lambda m: " " * len(m.group(0)), text)
    matches = list(_SECTION_HEADER_RE.finditer(no_dlg))
    if not matches:
        shot2 = re.search(r"(?m)^[ \t]*\[Shot 2\](?=\s|$)", no_dlg)
        if shot2:
            head = text[:shot2.start()].rstrip()
            tail = text[shot2.start():]
            sep = "" if head.endswith((".", "!", "?")) else "."
            return f"{head}{sep} {clause_text}\n{tail}"
        stripped = text.rstrip()
        sep = "" if stripped.endswith((".", "!", "?")) else "."
        return f"{stripped}{sep} {clause_text}"

    vis_idx = next(
        (
            i
            for i, m in enumerate(matches)
            if m.group(1).lower() in ("detailed_description", "integrated_multimodal_description")
        ),
        None,
    )
    if vis_idx is None:
        return text

    vis_start = matches[vis_idx].end()
    vis_end = matches[vis_idx + 1].start() if vis_idx + 1 < len(matches) else len(text)
    vis_slice_no_dlg = no_dlg[vis_start:vis_end]
    shot2_rel = re.search(r"(?m)^[ \t]*\[Shot 2\](?=\s|$)", vis_slice_no_dlg)
    insert_at = (vis_start + shot2_rel.start()) if shot2_rel else vis_end

    before = text[:insert_at].rstrip()
    after = text[insert_at:]
    sep = "" if before.endswith((".", "!", "?")) else "."
    injected_before = f"{before}{sep} {clause_text}"
    if after and not after.startswith("\n"):
        return f"{injected_before}\n{after}"
    if after.startswith("\n") and not shot2_rel and not after.startswith("\n\n"):
        return f"{injected_before}\n{after}"
    return f"{injected_before}{after}"


def active_character_labels_for_analysis(analysis: dict | None, labels: dict[str, str], used: dict[str, list[int]]) -> list[str]:
    """Return ordered `<Subject N>` labels for active non-place subjects appearing in shots of `analysis`."""
    if not isinstance(analysis, dict) or not isinstance(analysis.get("subjects"), list):
        return []
    place_ids = analysis_places(analysis)
    active: list[str] = []
    for item in analysis["subjects"]:
        sid = item.get("id")
        if not sid or sid in place_ids:
            continue
        if used and not used.get(sid):
            continue
        defn = str(item.get("definition") or "")
        if _PROP_WORD_RE.search(defn) and not _PERSON_WORD_RE.search(defn):
            continue
        lbl = labels.get(sid)
        if lbl and lbl not in active:
            active.append(lbl)
    return active
