"""Motivated Cutaway, Reaction & B-Roll Seam-Cover Layer Assistant (pure Python stdlib, zero GPU).

Mirrored 1-to-1 by ``web/h3c_cutaway_assistant.mjs``:
- ``analyze_cutaway_context(timeline_dict, clip_index)``
- ``plan_cutaway_window(timeline_dict, clip_index, ...)``
- ``recommend_cutaways(timeline_dict, clip_index, ...)``
- ``apply_cutaway_recipe(timeline_dict, clip_index, ...)``
"""

from __future__ import annotations

import copy
import json
import math
import re
import sys

LAYERS_FEATURE = "video-layers-1"
FPS = 24
GRID = 17
GRID_BASE = 5
MAX_VIDEOS = 4
MAX_LAYERS = 3
MAX_FADE = 12
DEFAULT_FADE = 6
DEFAULT_CONTEXT_FRAMES = 39
MIN_TAIL_GUARD = 17
MAX_MEMORY_WINDOWS = 3
LETTERS = "bcd"

RECIPE_KINDS = (
    "listener_reaction",
    "prop_or_hands_insert",
    "environment_cutaway",
    "reverse_angle_coverage",
)

PLACEMENT_MODES = (
    "mid_clip_insert",
    "head_seam_cover",
    "tail_bridge_lead",
)

_MEDIA_SLOT_RE = re.compile(r"^(?:image|audio|video|video_audio)\d+$", re.IGNORECASE)
_IMAGE_SLOT_RE = re.compile(r"^image[1-9]\d*$", re.IGNORECASE)
_AT_MENTION_RE = re.compile(r"(?<![\w@])@([A-Za-z][A-Za-z0-9_-]{0,39})(?![\w])")
_IMAGE_MENTION_RE = re.compile(r"(?<![\w@])@(image[1-9]\d*)(?!\w)", re.IGNORECASE)
_SUBJECT_DEF_RE = re.compile(r"(?m)^[ \t]*(<Subject [1-9]\d*>)\s+is\s+([^\n]+)$")
_DIALOGUE_TAG_RE = re.compile(r"<d>([\s\S]*?)(?:</d>|$)", re.IGNORECASE)
_RECORDING_BLOCK_RE = re.compile(
    r"(?m)^[ \t]*(?:Dialogue from the recording:.*|From \d{2}:\d{2}\.\d{3} to \d{2}:\d{2}\.\d{3}:.*)$"
)
_SHOT_HEADER_RE = re.compile(r"(?m)^[ \t]*\[Shot [1-9]\d*\][ \t]*")
_SECTION_HEADER_RE = re.compile(
    r"(?m)^[ \t]*(?:subject_definitions|detailed_description|integrated_multimodal_description|"
    r"overall_soundscape|non_diegetic_music|summary|retention_analysis|alignment|style)\s*:\s*",
    re.IGNORECASE,
)
_NEGATION_CLAUSE_RE = re.compile(
    r"\b(?:no|not|never|without|avoid(?:ing)?|don't|do\s+not|doesn't|does\s+not|free\s+of)\b",
    re.IGNORECASE,
)
_BANNED_FX_RE = re.compile(
    r"\b(?:vignett(?:e|ed|ing)|film\s+grain|grain(?:y|iness)?|crackl(?:e|ed|ing)|35\s*mm|16\s*mm|"
    r"anamorphic|vintage|analog(?:ue)?|scratch(?:es|ed|ing)?|light\s+leaks?|lens\s+flares?|"
    r"letterbox(?:ed|ing)?|vhs|crt|flicker(?:s|ed|ing)?|overlays?)\b",
    re.IGNORECASE,
)
_SPEECH_VERB_RE = re.compile(
    r"\b(?:speaks?|speaking|says?|saying|asks?|asking|tells?|telling|explains?|explaining|"
    r"argues?|arguing|whispers?|whispering|shouts?|shouting|replies|replying|answers?|answering|"
    r"talks?|talking|announces?|pleads?)\b",
    re.IGNORECASE,
)

_TACTILE_PROP_PATTERNS = (
    ("brass compass", re.compile(r"\b(?:brass\s+)?compass\b", re.IGNORECASE)),
    ("pocket watch", re.compile(r"\b(?:pocket\s+|wrist)?watch\b", re.IGNORECASE)),
    ("coffee mug", re.compile(r"\b(?:coffee\s+|ceramic\s+)?mug\b", re.IGNORECASE)),
    ("teacup", re.compile(r"\b(?:tea)?cup\b", re.IGNORECASE)),
    ("drinking glass", re.compile(r"\b(?:whiskey\s+|water\s+|wine\s+|drinking\s+)?glass\b", re.IGNORECASE)),
    ("handwritten letter", re.compile(r"\b(?:handwritten\s+|folded\s+|sealed\s+)?letter\b", re.IGNORECASE)),
    ("field notebook", re.compile(r"\b(?:field\s+|leather\s+)?(?:notebook|journal|ledger)\b", re.IGNORECASE)),
    ("photograph", re.compile(r"\b(?:faded\s+|printed\s+|framed\s+)?photo(?:graph)?\b", re.IGNORECASE)),
    ("folded map", re.compile(r"\b(?:folded\s+|paper\s+|nautical\s+)?map\b", re.IGNORECASE)),
    ("metal keys", re.compile(r"\b(?:brass\s+|iron\s+|metal\s+|car\s+)?keys?\b", re.IGNORECASE)),
    ("smartphone", re.compile(r"\b(?:smart)?phone\b", re.IGNORECASE)),
    ("lantern", re.compile(r"\b(?:oil\s+|brass\s+|storm\s+)?lantern\b", re.IGNORECASE)),
    ("candle flame", re.compile(r"\bcandles?\b", re.IGNORECASE)),
    ("fountain pen", re.compile(r"\b(?:fountain\s+|ink\s+)?pen\b", re.IGNORECASE)),
    ("manila dossier", re.compile(r"\b(?:manila\s+|case\s+)?(?:folder|dossier|envelope)\b", re.IGNORECASE)),
    ("silver ring", re.compile(r"\b(?:silver\s+|gold\s+|wedding\s+|signet\s+)?ring\b", re.IGNORECASE)),
    ("badge", re.compile(r"\b(?:detective\s+|metal\s+|id\s+)?badge\b", re.IGNORECASE)),
    ("steering wheel", re.compile(r"\bsteering\s+wheel\b", re.IGNORECASE)),
    ("hands", re.compile(r"\b(?:hands|fingers|knuckles|palms)\b", re.IGNORECASE)),
)

_LIGHTING_PATTERNS = (
    ("warm amber tungsten light", re.compile(r"\b(?:amber|tungsten|warm\s+lamp|warm\s+glow|warm\s+key)\b", re.IGNORECASE)),
    ("golden-hour sunlight", re.compile(r"\b(?:golden\s+hour|sunset\s+light|late-afternoon\s+sun\w*)\b", re.IGNORECASE)),
    ("cool rain-streaked neon reflections", re.compile(r"\b(?:neon|rain-lit|rain-streaked)\b", re.IGNORECASE)),
    ("cool blue moonlight", re.compile(r"\b(?:moonlit|moonlight|cool\s+night)\b", re.IGNORECASE)),
    ("soft diffused daylight", re.compile(r"\b(?:daylight|window\s+light|overcast|morning\s+light|sunlit)\b", re.IGNORECASE)),
    ("flickering hearth firelight", re.compile(r"\b(?:firelight|hearth|campfire|candlelit|candlelight)\b", re.IGNORECASE)),
    ("crisp overhead fluorescent light", re.compile(r"\b(?:fluorescent|overhead\s+light\w*)\b", re.IGNORECASE)),
    ("moody low-key directional light", re.compile(r"\b(?:low-key|shadowy|dimly\s+lit|chiaroscuro)\b", re.IGNORECASE)),
)

_ENV_PATTERNS = (
    ("harbor diner booth", re.compile(r"\bdiner(?:\s+booth)?\b", re.IGNORECASE)),
    ("rain-slicked city street", re.compile(r"\b(?:city\s+)?(?:street|alley|sidewalk|crosswalk)\b", re.IGNORECASE)),
    ("wood-paneled study", re.compile(r"\b(?:study|library|office|desk)\b", re.IGNORECASE)),
    ("kitchen counter", re.compile(r"\bkitchen\b", re.IGNORECASE)),
    ("train compartment", re.compile(r"\b(?:train|compartment|carriage|subway)\b", re.IGNORECASE)),
    ("harbor pier", re.compile(r"\b(?:harbor|pier|dock|wharf)\b", re.IGNORECASE)),
    ("forest clearing", re.compile(r"\b(?:forest|woods|clearing|trail)\b", re.IGNORECASE)),
    ("stone corridor", re.compile(r"\b(?:corridor|hallway|stairwell|chamber)\b", re.IGNORECASE)),
    ("apartment living room", re.compile(r"\b(?:apartment|living\s+room|parlor|bedroom)\b", re.IGNORECASE)),
    ("cockpit cabin", re.compile(r"\b(?:cockpit|bridge|cabin|helm)\b", re.IGNORECASE)),
)


def _half_up_round(value: float) -> int:
    return int(math.floor(float(value) + 0.5))


def _is_record(value) -> bool:
    return isinstance(value, dict)


def _tracks_enabled(doc: dict) -> bool:
    tracks = doc.get("tracks")
    return isinstance(tracks, list) and len(tracks) > 0


def _raw_box_frames(box: dict) -> int:
    if isinstance(box.get("frames"), (int, float)) and not isinstance(box.get("frames"), bool):
        return max(1, _half_up_round(float(box["frames"])))
    if isinstance(box.get("seconds"), (int, float)) and not isinstance(box.get("seconds"), bool):
        return max(1, _half_up_round(float(box["seconds"]) * FPS))
    return 192


def _track_order_indices(doc: dict, index: int) -> list[int]:
    boxes = doc.get("boxes") if isinstance(doc.get("boxes"), list) else []
    if not (0 <= index < len(boxes)):
        return []
    if not _tracks_enabled(doc):
        return list(range(len(boxes)))
    target_track = boxes[index].get("track")
    same = [
        (int(boxes[i].get("start", 0)) if isinstance(boxes[i].get("start"), int) else 0, i)
        for i in range(len(boxes))
        if _is_record(boxes[i]) and boxes[i].get("track") == target_track
    ]
    same.sort(key=lambda pair: (pair[0], pair[1]))
    return [i for _, i in same]


def _played_frames_raw(box: dict, fresh: bool) -> int:
    raw = _raw_box_frames(box)
    if box.get("exact") is True or box.get("imported") is True:
        return max(1, raw)
    offset = GRID_BASE if fresh else 0
    return GRID * max(1, _half_up_round((raw - offset) / float(GRID))) + offset


def _visible_frames_with_played(box: dict, played: int) -> int:
    freeze = box.get("freeze")
    rendered = (
        int(freeze["frames"])
        if _is_record(freeze) and type(freeze.get("frames")) is int and freeze["frames"] > 0
        else played
    )
    trim_in = int(box["trim_in"]) if type(box.get("trim_in")) is int and box["trim_in"] > 0 else 0
    trim_out = int(box["trim_out"]) if type(box.get("trim_out")) is int and box["trim_out"] > 0 else rendered
    return max(0, min(rendered, trim_out) - trim_in)


def _compute_clip_timing(doc: dict) -> list[dict]:
    """Compute played_frames, visible_frames, is_fresh, start_frame, previous_index, following_index for every box."""
    boxes = doc.get("boxes") if isinstance(doc.get("boxes"), list) else []
    n = len(boxes)
    if n == 0:
        return []
    info = [
        {
            "index": i,
            "is_fresh": True,
            "played": 1,
            "visible": 1,
            "start_frame": 0,
            "end_frame": 0,
            "prev_on_track": None,
            "prev_adjacent": None,
            "next_adjacent": None,
        }
        for i in range(n)
    ]
    if not _tracks_enabled(doc):
        cursor = 0
        for i, box in enumerate(boxes):
            b = box if _is_record(box) else {}
            fresh = bool(b.get("cut")) or i == 0
            played = _played_frames_raw(b, fresh)
            visible = _visible_frames_with_played(b, played)
            info[i]["is_fresh"] = fresh
            info[i]["played"] = played
            info[i]["visible"] = visible
            info[i]["start_frame"] = cursor
            info[i]["end_frame"] = cursor + visible
            info[i]["prev_on_track"] = i - 1 if i > 0 else None
            info[i]["prev_adjacent"] = i - 1 if i > 0 else None
            info[i]["next_adjacent"] = i + 1 if i + 1 < n else None
            cursor += visible
        return info

    # Multi-track placement order per track.
    tracks_seen = []
    for i, box in enumerate(boxes):
        tid = box.get("track") if _is_record(box) else None
        if tid not in tracks_seen:
            tracks_seen.append(tid)
    for tid in tracks_seen:
        ordered = sorted(
            [
                (int(boxes[i].get("start", 0)) if type(boxes[i].get("start")) is int else 0, i)
                for i in range(n)
                if _is_record(boxes[i]) and boxes[i].get("track") == tid
            ],
            key=lambda item: (item[0], item[1]),
        )
        prev_idx = None
        prev_end = -1
        for start_val, idx in ordered:
            b = boxes[idx]
            adjacent_prev = prev_idx if (prev_idx is not None and prev_end == start_val) else None
            fresh = bool(b.get("cut")) or adjacent_prev is None
            played = _played_frames_raw(b, fresh)
            visible = _visible_frames_with_played(b, played)
            info[idx]["is_fresh"] = fresh
            info[idx]["played"] = played
            info[idx]["visible"] = visible
            info[idx]["start_frame"] = start_val
            info[idx]["end_frame"] = start_val + visible
            info[idx]["prev_on_track"] = prev_idx
            info[idx]["prev_adjacent"] = adjacent_prev
            if adjacent_prev is not None:
                info[adjacent_prev]["next_adjacent"] = idx
            prev_idx = idx
            prev_end = start_val + visible
    return info


def _clean_positive_phrase(text: str, max_len: int = 120) -> str:
    """Sanitize extracted prompt prose to CFG=1 positive phrasing without <d>, headers, negations, or screen FX."""
    if not isinstance(text, str) or not text.strip():
        return ""
    cleaned = _DIALOGUE_TAG_RE.sub(" ", text)
    cleaned = _RECORDING_BLOCK_RE.sub(" ", cleaned)
    cleaned = _SHOT_HEADER_RE.sub(" ", cleaned)
    cleaned = _SECTION_HEADER_RE.sub(" ", cleaned)
    clauses = re.split(r"[.!?;]+|\n+", cleaned)
    kept = []
    for raw_clause in clauses:
        clause = re.sub(r"\s+", " ", raw_clause).strip(" ,:-")
        if not clause:
            continue
        if _NEGATION_CLAUSE_RE.search(clause):
            continue
        clause = _BANNED_FX_RE.sub("", clause)
        clause = re.sub(r"\s{2,}", " ", clause).strip(" ,:-")
        if len(clause) >= 4:
            kept.append(clause)
    joined = ", ".join(kept).strip(" ,.")
    if len(joined) > max_len:
        cut = joined[:max_len].rsplit(" ", 1)[0].strip(" ,;:-")
        return cut or joined[:max_len].strip(" ,;:-")
    return joined


def _disabled_slots(doc: dict) -> set[str]:
    raw = doc.get("disabled_refs") if _is_record(doc) and isinstance(doc.get("disabled_refs"), list) else []
    return {str(s).lstrip("@").lower() for s in raw if isinstance(s, str) and s.strip()}


def _resolve_entity_at_clip(
    entity: dict,
    box_pos_by_id: dict[str, int],
    clip_index: int,
    disabled_slots: set[str] | None = None,
) -> dict:
    disabled = disabled_slots or set()
    looks = entity.get("looks") if isinstance(entity.get("looks"), list) else []
    best_pos = -1
    active_look = None
    for look in looks:
        if not _is_record(look):
            continue
        from_id = look.get("from")
        pos = box_pos_by_id.get(from_id, -1) if isinstance(from_id, str) else -1
        if 0 <= pos <= clip_index and pos >= best_pos:
            best_pos = pos
            active_look = look
    raw_desc = (
        active_look.get("description")
        if active_look and isinstance(active_look.get("description"), str) and active_look["description"].strip()
        else entity.get("description", "")
    )
    raw_pics = (
        active_look.get("pictures")
        if active_look and isinstance(active_look.get("pictures"), list) and len(active_look["pictures"]) > 0
        else (entity.get("pictures") if isinstance(entity.get("pictures"), list) else [])
    )
    pics = [
        str(p).lstrip("@").lower()
        for p in raw_pics
        if isinstance(p, str)
        and _IMAGE_SLOT_RE.fullmatch(str(p).lstrip("@"))
        and str(p).lstrip("@").lower() not in disabled
    ]
    clean_desc = re.sub(r",?\s*(?:in|from)\s+@image\d+|@image\d+", "", str(raw_desc or ""), flags=re.IGNORECASE)
    clean_desc = _clean_positive_phrase(clean_desc, 110)
    return {
        "id": str(entity.get("id", "")),
        "kind": str(entity.get("kind", "character")),
        "name": str(entity.get("name", "")).strip() or str(entity.get("id", "")),
        "description": clean_desc,
        "pictures": pics,
        "look_start_index": best_pos if best_pos >= 0 else 0,
        "pins": [
            {"box": str(pin["box"]), "frame": int(pin["frame"])}
            for pin in (entity.get("pins") if isinstance(entity.get("pins"), list) else [])
            if _is_record(pin) and isinstance(pin.get("box"), str) and type(pin.get("frame")) is int and pin["frame"] >= 0
        ],
    }


def _box_mentions_entity(box: dict, entity: dict) -> bool:
    eid = entity["id"]
    schedule = box.get("schedule")
    if _is_record(schedule):
        ents = schedule.get("entities")
        if isinstance(ents, list) and eid in ents:
            return True
        if schedule.get("place") == eid:
            return True
    cast_map = box.get("cast")
    if _is_record(cast_map) and eid in cast_map.values():
        return True
    text = str(box.get("prompt") or "")
    name = entity["name"]
    if name and re.search(rf"(?<!\w)@?{re.escape(name)}(?!\w)", text, re.IGNORECASE):
        return True
    for pic in entity["pictures"]:
        if re.search(rf"(?<![\w@])@{re.escape(pic)}(?!\w)", text, re.IGNORECASE):
            return True
    return False


def _extract_speech_info(doc: dict, timing_info: list[dict], clip_index: int) -> tuple[bool, list[str], list[dict]]:
    boxes = doc.get("boxes") if isinstance(doc.get("boxes"), list) else []
    box = boxes[clip_index] if 0 <= clip_index < len(boxes) and _is_record(boxes[clip_index]) else {}
    clip_t = timing_info[clip_index]
    start_f = clip_t["start_frame"]
    played = clip_t["played"]
    end_f = start_f + played
    disabled = set(doc.get("disabled_refs") or []) if isinstance(doc.get("disabled_refs"), list) else set()

    speakers: list[str] = []
    windows: list[dict] = []

    def add_speaker(name: str):
        clean = str(name or "").strip().lstrip("@")
        if clean and all(clean.lower() != s.lower() for s in speakers):
            speakers.append(clean)

    # 1. Bound timeline dialogue cues (unless clip is manual dialogue).
    if box.get("dialogue") != "manual" and _is_record(doc.get("dialogue")):
        cues = doc["dialogue"].get("cues") if isinstance(doc["dialogue"].get("cues"), list) else []
        audio_clips = doc.get("audio_clips") if isinstance(doc.get("audio_clips"), list) else []
        for cue in cues:
            if not _is_record(cue):
                continue
            if cue.get("portrayal") == "voiceover":
                continue
            c_start = cue.get("start")
            c_end = cue.get("end")
            if not isinstance(c_start, (int, float)) or not isinstance(c_end, (int, float)) or isinstance(c_start, bool) or isinstance(c_end, bool):
                continue
            if c_end <= c_start:
                continue
            rec = cue.get("recording") if _is_record(cue.get("recording")) else {}
            slot = rec.get("slot")
            ac = next((a for a in audio_clips if _is_record(a) and a.get("slot") == slot), None) if isinstance(slot, str) else None
            if isinstance(slot, str) and slot in disabled:
                continue
            if ac is not None and isinstance(ac.get("start"), (int, float)) and isinstance(ac.get("source_start"), (int, float)) and isinstance(ac.get("duration"), (int, float)):
                low = float(ac["source_start"])
                high = low + float(ac["duration"])
                ov_s = max(float(c_start), low)
                ov_e = min(float(c_end), high)
                if ov_e - ov_s <= 1e-6:
                    continue
                seq_s = float(ac["start"]) + (ov_s - low)
                seq_e = float(ac["start"]) + (ov_e - low)
            else:
                seq_s = float(c_start)
                seq_e = float(c_end)
            f0 = int(math.floor(seq_s * FPS + 1e-6))
            f1 = int(math.ceil(seq_e * FPS - 1e-6))
            if f1 > start_f and f0 < end_f:
                loc0 = max(0, min(played - 1, f0 - start_f))
                loc1 = max(loc0 + 1, min(played, f1 - start_f))
                spk = str(cue.get("speaker") or "").strip()
                add_speaker(spk)
                windows.append({
                    "start_frame": loc0,
                    "end_frame": loc1,
                    "speaker": spk,
                    "text": str(cue.get("text") or "").strip(),
                })

    # 2. Structured prompt_spec shot dialogue entries.
    ps = box.get("prompt_spec")
    if _is_record(ps) and isinstance(ps.get("shots"), list):
        shots = [s for s in ps["shots"] if _is_record(s)]
        for s_idx, shot in enumerate(shots):
            d_list = shot.get("dialogue") if isinstance(shot.get("dialogue"), list) else []
            if not d_list:
                continue
            start_ms = shot.get("start_ms") if isinstance(shot.get("start_ms"), (int, float)) else 0
            next_ms = (
                shots[s_idx + 1].get("start_ms")
                if s_idx + 1 < len(shots) and isinstance(shots[s_idx + 1].get("start_ms"), (int, float))
                else (played * 1000.0 / FPS)
            )
            loc0 = max(0, min(played - 1, _half_up_round(float(start_ms) * FPS / 1000.0)))
            loc1 = max(loc0 + 1, min(played, _half_up_round(float(next_ms) * FPS / 1000.0)))
            for d_item in d_list:
                if not _is_record(d_item) or d_item.get("voiceover") is True:
                    continue
                spk = str(d_item.get("speakers") or d_item.get("identity") or "").strip()
                txt = str(d_item.get("text") or "").strip()
                if spk or txt:
                    add_speaker(spk)
                    windows.append({
                        "start_frame": loc0,
                        "end_frame": loc1,
                        "speaker": spk,
                        "text": txt,
                    })

    # 3. Timed text segments overlapping clip.
    tt = doc.get("timed_text")
    if _is_record(tt):
        segs = tt.get("segments") or tt.get("lines") or tt.get("cues") or []
        if isinstance(segs, list):
            for seg in segs:
                if not _is_record(seg):
                    continue
                s0 = seg.get("start")
                s1 = seg.get("end")
                if not isinstance(s0, (int, float)) or not isinstance(s1, (int, float)) or s1 <= s0:
                    continue
                f0 = int(math.floor(float(s0) * FPS + 1e-6))
                f1 = int(math.ceil(float(s1) * FPS - 1e-6))
                if f1 > start_f and f0 < end_f:
                    loc0 = max(0, min(played - 1, f0 - start_f))
                    loc1 = max(loc0 + 1, min(played, f1 - start_f))
                    spk = str(seg.get("speaker") or "").strip()
                    add_speaker(spk)
                    windows.append({
                        "start_frame": loc0,
                        "end_frame": loc1,
                        "speaker": spk,
                        "text": str(seg.get("text") or "").strip(),
                    })

    # 4. Inline <d>...</d> or speech verbs in prompt text.
    prompt_text = str(box.get("prompt") or "")
    shared_text = str(doc.get("prompt") or "")
    d_matches = [m.group(1).strip() for m in _DIALOGUE_TAG_RE.finditer(prompt_text) if m.group(1).strip()]
    has_d_tag = bool(d_matches) or "<d>" in shared_text.lower()
    has_speech_verb = bool(_SPEECH_VERB_RE.search(prompt_text))
    if has_d_tag and not windows:
        windows.append({
            "start_frame": max(0, _half_up_round(played * 0.15)),
            "end_frame": max(1, _half_up_round(played * 0.82)),
            "speaker": speakers[0] if speakers else "",
            "text": d_matches[0] if d_matches else "",
        })

    # Detect explicit "<Name> speaks / says / asks" in prompt_text if speaker_names is still empty.
    if (windows or has_d_tag or has_speech_verb) and not speakers:
        m = re.search(
            r"(?:@([A-Za-z][A-Za-z0-9_-]{1,30})|\b([A-Z][a-z]{1,20}))\s+"
            r"(?:speaks?|says?|asks?|tells?|explains?|argues?|whispers?|shouts?|replies|talks?)\b",
            prompt_text,
        )
        if m:
            add_speaker(m.group(1) or m.group(2))

    windows.sort(key=lambda w: (w["start_frame"], w["end_frame"]))
    speaks = bool(windows or has_d_tag or has_speech_verb)
    return speaks, speakers, windows


def _extract_environment_and_lighting(doc: dict, scene_boxes: list[dict], current_box: dict, place_entity: dict | None) -> tuple[str, str]:
    env_parts: list[str] = []
    light_parts: list[str] = []

    if place_entity:
        p_name = place_entity["name"]
        p_desc = place_entity["description"]
        p_pics = place_entity["pictures"]
        pic_tag = f" (@{p_pics[0]})" if p_pics else ""
        if p_desc and p_name.lower() not in p_desc.lower():
            env_parts.append(f"{p_name}{pic_tag}, {p_desc}")
        else:
            env_parts.append(f"{p_desc or p_name}{pic_tag}")

    # Check prompt_spec lighting & environment_feedback on current_box, then scene root.
    for candidate in (current_box, *(b for b in scene_boxes if b is not current_box)):
        ps = candidate.get("prompt_spec")
        if not _is_record(ps):
            continue
        for shot in (ps.get("shots") if isinstance(ps.get("shots"), list) else []):
            if not _is_record(shot):
                continue
            lt = shot.get("lighting")
            if _is_record(lt):
                for key in ("lighting", "light_direction", "colour_contrast", "atmosphere"):
                    val = _clean_positive_phrase(str(lt.get(key) or ""), 70)
                    if val and val not in light_parts:
                        light_parts.append(val)
            ef = shot.get("environment_feedback")
            if _is_record(ef):
                val = _clean_positive_phrase(str(ef.get("physical_response") or ""), 70)
                if val and not env_parts:
                    env_parts.append(val)
        if light_parts and env_parts:
            break

    combined_prompts = " ".join(
        [str(current_box.get("prompt") or ""), *(str(b.get("prompt") or "") for b in scene_boxes), str(doc.get("prompt") or "")]
    )

    if not env_parts:
        for label, pattern in _ENV_PATTERNS:
            if pattern.search(combined_prompts):
                env_parts.append(label)
                break

    if not light_parts:
        for label, pattern in _LIGHTING_PATTERNS:
            if pattern.search(combined_prompts):
                light_parts.append(label)
                if len(light_parts) >= 2:
                    break

    if not light_parts and _is_record(doc.get("bible")) and _is_record(doc["bible"].get("style")):
        look_style = _clean_positive_phrase(str(doc["bible"]["style"].get("look") or ""), 70)
        if look_style:
            light_parts.append(look_style)

    env_summary = env_parts[0] if env_parts else "the active scene environment"
    light_summary = ", ".join(light_parts[:2]) if light_parts else "consistent natural scene key and ambient fill lighting"
    return env_summary, light_summary


def _extract_tactile_focus(current_box: dict, props: list[dict]) -> tuple[str, list[str], list[str]]:
    """Return (tactile_description, entity_ids, reference_slots) for prop_or_hands_insert."""
    in_clip_props = [p for p in props if p.get("in_clip")] or props
    if in_clip_props:
        top = in_clip_props[0]
        pic_tag = f" (@{top['pictures'][0]})" if top["pictures"] else ""
        desc = (
            f"{top['name']}{pic_tag}, {top['description']}"
            if top["description"] and top["name"].lower() not in top["description"].lower()
            else f"{top['description'] or top['name']}{pic_tag}"
        )
        return desc, [top["id"]] if top["id"].startswith("e") else [], list(top["pictures"][:1])

    ps = current_box.get("prompt_spec")
    if _is_record(ps) and isinstance(ps.get("shots"), list):
        for shot in ps["shots"]:
            if not _is_record(shot):
                continue
            st = shot.get("subject_state")
            if _is_record(st) and isinstance(st.get("hands"), str) and st["hands"].strip():
                hands_clean = _clean_positive_phrase(st["hands"], 80)
                if hands_clean:
                    return hands_clean, [], []

    prompt_text = str(current_box.get("prompt") or "")
    for label, pattern in _TACTILE_PROP_PATTERNS:
        if pattern.search(prompt_text):
            if label == "hands":
                return "expressive hands resting with natural tactile detail in the foreground", [], []
            return f"the {label} held in steady close detail", [], []

    return "foreground hands and tabletop surface textures in quiet tactile stillness", [], []


def cutaway_blocked_reason(timeline_dict: dict, clip_index: int, context_frames: int = DEFAULT_CONTEXT_FRAMES) -> str:
    """Fast check returning '' when clip `clip_index` can open/accept a cutaway layer, else human-readable reason."""
    if not _is_record(timeline_dict):
        return "Timeline state is unavailable."
    boxes = timeline_dict.get("boxes")
    if not isinstance(boxes, list) or not (0 <= clip_index < len(boxes)) or not _is_record(boxes[clip_index]):
        return "Select a clip first."
    box = boxes[clip_index]
    if box.get("imported") is True:
        return "Imported video clips cannot host H3 cutaway layers; use a multi-track cutaway clip instead."
    if _is_record(box.get("freeze")):
        return "Freeze-frame clips cannot host H3 cutaway layers."
    layers_list = box.get("layers") if isinstance(box.get("layers"), list) else []
    if len(layers_list) >= MAX_LAYERS:
        return f"A clip holds at most {MAX_VIDEOS} videos."
    timing_info = _compute_clip_timing(timeline_dict)
    clip_t = timing_info[clip_index]
    following = clip_t["next_adjacent"]
    downstream_continues = bool(following is not None and not timing_info[following]["is_fresh"])
    # Check if at least one legal placement fits with fade=0..DEFAULT_FADE.
    for test_placement in ("mid_clip_insert", "head_seam_cover", "tail_bridge_lead"):
        if test_placement == "tail_bridge_lead" and downstream_continues:
            continue
        for test_fade in (DEFAULT_FADE, 0):
            win = plan_cutaway_window(
                timeline_dict,
                clip_index,
                placement=test_placement,
                fade=test_fade,
                context_frames=context_frames,
            )
            if win["ok"]:
                return ""
    return f"Clip {clip_index + 1} ({clip_t['played']} frames) is too short for a cutaway swap."


def analyze_cutaway_context(
    timeline_dict: dict,
    clip_index: int,
    *,
    context_frames: int = DEFAULT_CONTEXT_FRAMES,
) -> dict:
    """Analyze clip `clip_index` and its active scene context for cutaway & B-roll planning."""
    if not _is_record(timeline_dict):
        return {"ok": False, "blocked_reason": "Timeline state is unavailable."}
    boxes = timeline_dict.get("boxes")
    if not isinstance(boxes, list) or not (0 <= clip_index < len(boxes)) or not _is_record(boxes[clip_index]):
        return {"ok": False, "blocked_reason": "Select a clip first."}

    box = boxes[clip_index]
    timing_info = _compute_clip_timing(timeline_dict)
    clip_t = timing_info[clip_index]
    played = clip_t["played"]
    existing_layers = box.get("layers") if isinstance(box.get("layers"), list) else []
    existing_count = len(existing_layers)
    next_letter = LETTERS[existing_count] if existing_count < len(LETTERS) else "x"
    next_label = f"{clip_index + 1}{next_letter}"

    track_indices = _track_order_indices(timeline_dict, clip_index)
    pos_in_track = track_indices.index(clip_index) if clip_index in track_indices else 0

    scene_start_pos = 0
    for p in range(pos_in_track + 1):
        idx = track_indices[p]
        b = boxes[idx]
        if p == 0 or (bool(b.get("cut")) and bool(b.get("new_scene"))) or bool(b.get("plate_changes")):
            scene_start_pos = p
    scene_end_pos = pos_in_track
    for p in range(pos_in_track + 1, len(track_indices)):
        idx = track_indices[p]
        b = boxes[idx]
        if bool(b.get("cut")) and bool(b.get("new_scene")):
            break
        scene_end_pos = p

    scene_indices = track_indices[scene_start_pos : scene_end_pos + 1]
    scene_boxes = [boxes[i] for i in scene_indices]

    following_idx = clip_t["next_adjacent"]
    downstream_continues = bool(following_idx is not None and not timing_info[following_idx]["is_fresh"])

    speaks, speaker_names, speech_windows = _extract_speech_info(timeline_dict, timing_info, clip_index)
    speaker_lower = {s.lower() for s in speaker_names}

    disabled_slots = _disabled_slots(timeline_dict)
    box_pos_by_id = {str(b.get("id", "")): i for i, b in enumerate(boxes) if _is_record(b) and isinstance(b.get("id"), str)}
    bible_entities = (
        timeline_dict["bible"].get("entities")
        if _is_record(timeline_dict.get("bible")) and isinstance(timeline_dict["bible"].get("entities"), list)
        else []
    )
    resolved_entities = [
        _resolve_entity_at_clip(ent, box_pos_by_id, clip_index, disabled_slots)
        for ent in bible_entities
        if _is_record(ent) and isinstance(ent.get("id"), str)
    ]

    characters: list[dict] = []
    props: list[dict] = []
    place_entity: dict | None = None

    # Gather characters, props, and place active in clip_index or same-scene neighbor clips.
    for ent in resolved_entities:
        in_clip = _box_mentions_entity(box, ent)
        in_scene = in_clip or any(_box_mentions_entity(boxes[i], ent) for i in scene_indices if i != clip_index)
        if not in_scene:
            continue
        if ent["kind"] == "character":
            is_spk = ent["name"].lower() in speaker_lower or any(
                ent["name"].lower() in s.lower() or s.lower() in ent["name"].lower() for s in speaker_names if s
            )
            characters.append({
                "id": ent["id"],
                "name": ent["name"],
                "description": ent["description"],
                "pictures": ent["pictures"],
                "in_clip": in_clip,
                "is_speaker": is_spk,
                "look_start_index": ent["look_start_index"],
                "pins": ent["pins"],
            })
        elif ent["kind"] == "prop":
            props.append({
                "id": ent["id"],
                "name": ent["name"],
                "description": ent["description"],
                "pictures": ent["pictures"],
                "in_clip": in_clip,
                "look_start_index": ent["look_start_index"],
                "pins": ent["pins"],
            })
        elif ent["kind"] == "place":
            if place_entity is None or in_clip:
                place_entity = {
                    "id": ent["id"],
                    "name": ent["name"],
                    "description": ent["description"],
                    "pictures": ent["pictures"],
                    "look_start_index": ent["look_start_index"],
                    "pins": ent["pins"],
                }

    # Supplement with <Subject N> definitions and @handle mentions from current + neighbor scene clips when not in bible.
    known_names = {c["name"].lower() for c in characters} | {p["name"].lower() for p in props}
    if place_entity:
        known_names.add(place_entity["name"].lower())

    neighbor_order = [clip_index, *(i for i in scene_indices if i != clip_index)]
    for idx in neighbor_order:
        b = boxes[idx]
        p_text = str(b.get("prompt") or "")
        # <Subject N> definitions in raw prompt.
        for subj_match in _SUBJECT_DEF_RE.finditer(p_text):
            raw_line = subj_match.group(2).strip().rstrip(".")
            pics = [
                m.group(1).lower()
                for m in _IMAGE_MENTION_RE.finditer(raw_line)
                if m.group(1).lower() not in disabled_slots
            ]
            name_match = re.match(r"^([A-Z][A-Za-z0-9' -]{1,24})(?:,|\s+\(@image|\s+in\s+@image)", raw_line)
            cand_name = (name_match.group(1).strip() if name_match else subj_match.group(1)).strip()
            if cand_name.lower() in known_names:
                continue
            known_names.add(cand_name.lower())
            desc_clean = _clean_positive_phrase(
                re.sub(r",?\s*(?:in|from)\s+@image\d+|\(@image\d+\)|@image\d+", "", raw_line, flags=re.IGNORECASE),
                100,
            )
            is_spk = cand_name.lower() in speaker_lower
            characters.append({
                "id": f"subj_{len(characters) + 1}",
                "name": cand_name,
                "description": desc_clean,
                "pictures": pics[:1],
                "in_clip": idx == clip_index,
                "is_speaker": is_spk,
                "look_start_index": scene_indices[0],
                "pins": [],
            })

        # Structured prompt_spec subject_definitions.
        ps = b.get("prompt_spec")
        if _is_record(ps) and isinstance(ps.get("subject_definitions"), list):
            for sdef in ps["subject_definitions"]:
                if not _is_record(sdef):
                    continue
                target = str(sdef.get("target") or "").strip()
                raw_desc = str(sdef.get("description") or "").strip()
                srcs = [
                    str(s["slot"]).lstrip("@").lower()
                    for s in (sdef.get("sources") if isinstance(sdef.get("sources"), list) else [])
                    if _is_record(s)
                    and isinstance(s.get("slot"), str)
                    and _IMAGE_SLOT_RE.fullmatch(str(s["slot"]).lstrip("@"))
                    and str(s["slot"]).lstrip("@").lower() not in disabled_slots
                ]
                name_m = re.match(r"^([A-Z][A-Za-z0-9' -]{1,24})(?:,|$)", raw_desc)
                cand_name = name_m.group(1).strip() if name_m else target
                if not cand_name or cand_name.lower() in known_names:
                    continue
                known_names.add(cand_name.lower())
                characters.append({
                    "id": f"spec_{len(characters) + 1}",
                    "name": cand_name,
                    "description": _clean_positive_phrase(raw_desc, 100),
                    "pictures": srcs[:1],
                    "in_clip": idx == clip_index,
                    "is_speaker": cand_name.lower() in speaker_lower,
                    "look_start_index": scene_indices[0],
                    "pins": [],
                })

        # Plain @handle mentions (excluding @image1/@audio1/@video1/@chunk).
        for m in _AT_MENTION_RE.finditer(p_text):
            handle = m.group(1)
            low = handle.lower()
            if low == "chunk" or _MEDIA_SLOT_RE.fullmatch(low) or low in known_names:
                continue
            known_names.add(low)
            display = handle[:1].upper() + handle[1:]
            is_prop_handle = any(pat.search(handle) for lbl, pat in _TACTILE_PROP_PATTERNS if lbl != "hands")
            if is_prop_handle:
                props.append({
                    "id": f"mention_prop_{len(props) + 1}",
                    "name": display,
                    "description": display.replace("_", " ").replace("-", " "),
                    "pictures": [],
                    "in_clip": idx == clip_index,
                    "look_start_index": scene_indices[0],
                    "pins": [],
                })
            else:
                characters.append({
                    "id": f"mention_char_{len(characters) + 1}",
                    "name": display,
                    "description": display.replace("_", " ").replace("-", " "),
                    "pictures": [],
                    "in_clip": idx == clip_index,
                    "is_speaker": low in speaker_lower,
                    "look_start_index": scene_indices[0],
                    "pins": [],
                })

    # If a speaker was detected in cues/prompt but none of the characters was flagged is_speaker yet:
    if speaks and characters and not any(c["is_speaker"] for c in characters):
        # Flag the first in-clip character as the active speaker when 2+ characters exist.
        in_clip_chars = [c for c in characters if c["in_clip"]]
        primary = in_clip_chars[0] if in_clip_chars else characters[0]
        primary["is_speaker"] = True
        if not speaker_names:
            speaker_names = [primary["name"]]

    env_summary, light_summary = _extract_environment_and_lighting(timeline_dict, scene_boxes, box, place_entity)
    tactile_desc, _, _ = _extract_tactile_focus(box, props)

    allowed_placements = ["mid_clip_insert", "head_seam_cover"]
    placement_notes: dict[str, str] = {}
    if downstream_continues:
        placement_notes["tail_bridge_lead"] = (
            f"Disabled because Clip {following_idx + 1} continues seamlessly from Clip {clip_index + 1}; "
            f"closing frames must return to {clip_index + 1} · main."
        )
    else:
        allowed_placements.append("tail_bridge_lead")

    blocked = cutaway_blocked_reason(timeline_dict, clip_index, context_frames=context_frames)

    return {
        "ok": blocked == "",
        "blocked_reason": blocked,
        "clip_index": clip_index,
        "clip_number": clip_index + 1,
        "box_id": str(box.get("id", f"box{clip_index + 1}")),
        "played_frames": played,
        "existing_layer_count": existing_count,
        "next_layer_label": next_label,
        "is_fresh": clip_t["is_fresh"],
        "is_new_scene": bool(box.get("cut") and box.get("new_scene")),
        "scene_start_index": scene_indices[0],
        "scene_end_index": scene_indices[-1],
        "downstream_continues": downstream_continues,
        "following_index": following_idx,
        "speaks": speaks,
        "speaker_names": speaker_names,
        "speech_windows": speech_windows,
        "characters": [
            {
                "id": c["id"],
                "name": c["name"],
                "description": c["description"],
                "pictures": c["pictures"],
                "in_clip": c["in_clip"],
                "is_speaker": c["is_speaker"],
            }
            for c in characters
        ],
        "props": [
            {
                "id": p["id"],
                "name": p["name"],
                "description": p["description"],
                "pictures": p["pictures"],
                "in_clip": p["in_clip"],
            }
            for p in props
        ],
        "place": (
            {
                "id": place_entity["id"],
                "name": place_entity["name"],
                "description": place_entity["description"],
                "pictures": place_entity["pictures"],
            }
            if place_entity
            else None
        ),
        "environment_summary": env_summary,
        "lighting_summary": light_summary,
        "tactile_focus": tactile_desc,
        "allowed_placements": allowed_placements,
        "placement_notes": placement_notes,
    }


def _on_screen_bars(box_id: str, cuts: list[dict], frames: int) -> list[dict]:
    bars = [{"id": box_id, "start": 0, "end": frames}]
    for cut in cuts:
        bars[-1]["end"] = int(cut["at"])
        bars.append({"id": str(cut["to"]), "start": int(cut["at"]), "end": frames})
    return bars


def _room(fade: int, frames: int) -> tuple[int, int, int]:
    lo = 1 + (fade // 2)
    hi = min(frames - ((fade + 1) // 2), frames - 1)
    gap = max(fade, 1)
    return lo, hi, gap


def _clamp_cuts_in_place(cuts: list[dict], fade: int, frames: int) -> bool:
    lo, hi, gap = _room(fade, frames)
    for i, cut in enumerate(cuts):
        low = cuts[i - 1]["at"] + gap if i > 0 else lo
        cut["at"] = max(int(cut["at"]), low)
    for i in range(len(cuts) - 1, -1, -1):
        high = cuts[i + 1]["at"] - gap if i < len(cuts) - 1 else hi
        cuts[i]["at"] = min(int(cuts[i]["at"]), high)
    return all(
        lo <= cut["at"] <= hi and (i == 0 or cut["at"] - cuts[i - 1]["at"] >= gap)
        for i, cut in enumerate(cuts)
    )


def _normalize_alternating_cuts(box_id: str, cuts: list[dict]) -> list[dict]:
    out: list[dict] = []
    screen = box_id
    for cut in sorted(cuts, key=lambda c: int(c["at"])):
        to_id = str(cut["to"])
        at_val = int(cut["at"])
        if to_id == screen:
            continue
        if out and out[-1]["at"] == at_val:
            out[-1] = {"at": at_val, "to": to_id}
            # Re-verify alternation with preceding screen.
            prev_screen = out[-2]["to"] if len(out) >= 2 else box_id
            if out[-1]["to"] == prev_screen:
                out.pop()
                screen = prev_screen
                continue
        else:
            out.append({"at": at_val, "to": to_id})
        screen = to_id
    return out


def _cuts_valid(
    box_id: str,
    all_layer_ids: list[str],
    cuts: list[dict],
    fade: int,
    frames: int,
    *,
    require_main_closing: bool,
    tail_guard: int,
) -> bool:
    if not cuts:
        return False
    lo, hi, gap = _room(fade, frames)
    screen = box_id
    shown = {box_id}
    last_at = None
    for cut in cuts:
        at = int(cut["at"])
        to = str(cut["to"])
        if not (lo <= at <= hi):
            return False
        if last_at is not None and at - last_at < gap:
            return False
        if to == screen:
            return False
        screen = to
        last_at = at
        shown.add(to)
    for lid in all_layer_ids:
        if lid not in shown:
            return False
    if require_main_closing:
        if screen != box_id:
            return False
        if last_at is not None and frames - last_at < tail_guard:
            return False
    return True


def plan_cutaway_window(
    timeline_dict: dict,
    clip_index: int,
    *,
    placement: str = "mid_clip_insert",
    fade: int = DEFAULT_FADE,
    in_frame: int | None = None,
    out_frame: int | None = None,
    layer_id: str | None = None,
    speech_windows: list[dict] | None = None,
    context_frames: int = DEFAULT_CONTEXT_FRAMES,
) -> dict:
    """Plan and validate continuity-safe cutaway swap frames and switch cuts for clip `clip_index`."""
    if not _is_record(timeline_dict):
        return {"ok": False, "blocked_reason": "Timeline state is unavailable."}
    boxes = timeline_dict.get("boxes")
    if not isinstance(boxes, list) or not (0 <= clip_index < len(boxes)) or not _is_record(boxes[clip_index]):
        return {"ok": False, "blocked_reason": "Select a clip first."}

    box = boxes[clip_index]
    box_id = str(box.get("id", f"box{clip_index + 1}"))
    if box.get("imported") is True:
        return {"ok": False, "blocked_reason": "Imported video clips cannot host H3 cutaway layers."}
    if _is_record(box.get("freeze")):
        return {"ok": False, "blocked_reason": "Freeze-frame clips cannot host H3 cutaway layers."}

    if placement not in PLACEMENT_MODES:
        placement = "mid_clip_insert"
    fade_val = max(0, min(MAX_FADE, _half_up_round(float(fade))))
    ctx_val = max(0, _half_up_round(float(context_frames)))
    after = (fade_val + 1) // 2

    timing_info = _compute_clip_timing(timeline_dict)
    clip_t = timing_info[clip_index]
    played = clip_t["played"]
    following_idx = clip_t["next_adjacent"]
    downstream_continues = bool(following_idx is not None and not timing_info[following_idx]["is_fresh"])

    existing_layers = [
        item for item in (box.get("layers") if isinstance(box.get("layers"), list) else []) if _is_record(item) and item.get("id")
    ]
    if len(existing_layers) >= MAX_LAYERS:
        return {"ok": False, "blocked_reason": f"A clip holds at most {MAX_VIDEOS} videos."}

    if placement == "tail_bridge_lead" and downstream_continues:
        return {
            "ok": False,
            "blocked_reason": (
                f"Outgoing Cut Lead is disabled because Clip {following_idx + 1} continues seamlessly from "
                f"Clip {clip_index + 1}; use Mid-Clip Reaction/Insert or Incoming Seam Cover to keep the closing "
                "frames on the main video."
            ),
        }

    preview_layer_id = str(layer_id) if layer_id else _next_layer_id(timeline_dict, clip_index)
    all_layer_ids = [str(item["id"]) for item in existing_layers] + [preview_layer_id]
    existing_cuts = [
        {"at": int(c["at"]), "to": str(c["to"])}
        for c in ((box.get("switch") or {}).get("cuts") if _is_record(box.get("switch")) and isinstance((box.get("switch") or {}).get("cuts"), list) else [])
        if _is_record(c) and isinstance(c.get("at"), (int, float)) and isinstance(c.get("to"), str)
    ]

    lo, hi, gap = _room(fade_val, played)
    returns_to_main = placement != "tail_bridge_lead" or downstream_continues
    min_pure_tail = MIN_TAIL_GUARD + after
    full_carry_tail = max(MIN_TAIL_GUARD, ctx_val) + after
    if returns_to_main:
        if downstream_continues and (min(hi, played - full_carry_tail) - lo >= gap):
            tail_guard = full_carry_tail
        else:
            tail_guard = min_pure_tail
    else:
        tail_guard = 0

    if speech_windows is None:
        _, _, speech_windows = _extract_speech_info(timeline_dict, timing_info, clip_index)

    if returns_to_main:
        max_out = min(hi, played - tail_guard)
        if max_out - lo < gap:
            return {
                "ok": False,
                "blocked_reason": (
                    f"Clip {clip_index + 1} ({played} frames) is too short for a cutaway + return bracket "
                    f"with a {fade_val}-frame fade while keeping {tail_guard} tail frames on the main video."
                ),
                "placement": placement,
                "fade": fade_val,
                "played_frames": played,
            }
        if placement == "head_seam_cover":
            def_in = min(lo + 2, max_out - gap) if (max_out - lo >= gap + 4) else lo
            target_hold = min(42, max(gap, _half_up_round(played * 0.40)))
            def_out = min(max_out, max(def_in + gap, def_in + target_hold))
        else:
            target_hold = min(48, max(gap, min(max_out - lo, max(18, _half_up_round(played * 0.38)))))
            if speech_windows:
                w0 = speech_windows[0]
                anchor = _half_up_round(w0["start_frame"] + (w0["end_frame"] - w0["start_frame"]) * 0.58)
                center = max(lo + (target_hold // 2), min(max_out - (target_hold // 2), anchor))
            else:
                center = _half_up_round((lo + max_out) * 0.52)
            def_in = max(lo, min(max_out - target_hold, center - (target_hold // 2)))
            def_out = min(max_out, max(def_in + gap, def_in + target_hold))

        chosen_in = max(lo, min(max_out - gap, _half_up_round(float(in_frame)))) if in_frame is not None else def_in
        chosen_out = (
            max(chosen_in + gap, min(max_out, _half_up_round(float(out_frame))))
            if out_frame is not None
            else max(chosen_in + gap, min(max_out, def_out))
        )
    else:
        if hi < lo:
            return {
                "ok": False,
                "blocked_reason": f"Clip {clip_index + 1} ({played} frames) is too short for a {fade_val}-frame fade.",
                "placement": placement,
                "fade": fade_val,
                "played_frames": played,
            }
        lead_len = max(18, gap, _half_up_round(played * 0.38))
        def_in = max(lo, min(hi, played - lead_len))
        chosen_in = max(lo, min(hi, _half_up_round(float(in_frame)))) if in_frame is not None else def_in
        chosen_out = played

    merged_cuts = _build_merged_cuts(
        box_id,
        all_layer_ids,
        existing_cuts,
        preview_layer_id,
        chosen_in,
        chosen_out,
        fade_val,
        played,
        returns_to_main=returns_to_main,
        tail_guard=tail_guard,
    )
    if merged_cuts is None:
        return {
            "ok": False,
            "blocked_reason": (
                f"Clip {clip_index + 1} does not have enough room alongside its existing video swaps "
                f"for another cutaway with a {fade_val}-frame fade."
            ),
            "placement": placement,
            "fade": fade_val,
            "played_frames": played,
        }

    bars = _on_screen_bars(box_id, merged_cuts, played)
    cutaway_bars = [b for b in bars if b["id"] == preview_layer_id]
    eff_in = cutaway_bars[0]["start"] if cutaway_bars else chosen_in
    eff_out = cutaway_bars[0]["end"] if cutaway_bars else chosen_out
    closing_id = bars[-1]["id"] if bars else box_id
    tail_main = (played - bars[-1]["start"]) if closing_id == box_id else 0
    pure_tail_main = (
        max(0, played - (bars[-1]["start"] + (after if merged_cuts else 0)))
        if closing_id == box_id
        else 0
    )
    tail_start_carry = max(0, played - ctx_val)
    tail_zero_vae = (not downstream_continues) or (
        closing_id == box_id and all(int(c["at"]) + after <= tail_start_carry for c in merged_cuts)
    )

    next_label = f"{clip_index + 1}{LETTERS[len(existing_layers)]}"
    label_map = {box_id: f"{clip_index + 1} · main", preview_layer_id: next_label}
    for idx_l, item in enumerate(existing_layers):
        label_map[str(item["id"])] = f"{clip_index + 1}{LETTERS[idx_l]}"

    labeled_bars = [
        {
            "id": b["id"],
            "label": label_map.get(b["id"], b["id"]),
            "role": "main" if b["id"] == box_id else ("cutaway" if b["id"] == preview_layer_id else "layer"),
            "start": b["start"],
            "end": b["end"],
        }
        for b in bars
    ]

    return {
        "ok": True,
        "blocked_reason": "",
        "placement": placement,
        "fade": fade_val,
        "played_frames": played,
        "lo": lo,
        "hi": hi,
        "max_out": min(hi, played - tail_guard) if returns_to_main else played,
        "in_frame": eff_in,
        "out_frame": eff_out,
        "duration_frames": max(0, eff_out - eff_in),
        "tail_main_frames": tail_main,
        "pure_tail_main_frames": pure_tail_main,
        "returns_to_main": closing_id == box_id,
        "closing_video": closing_id,
        "preserves_downstream_continue": (not downstream_continues) or (closing_id == box_id and pure_tail_main >= MIN_TAIL_GUARD),
        "tail_carry_zero_vae": tail_zero_vae,
        "cuts": merged_cuts,
        "bars": labeled_bars,
    }


def _build_merged_cuts(
    box_id: str,
    all_layer_ids: list[str],
    existing_cuts: list[dict],
    new_layer_id: str,
    in_frame: int,
    out_frame: int,
    fade: int,
    played: int,
    *,
    returns_to_main: bool,
    tail_guard: int,
) -> list[dict] | None:
    lo, hi, gap = _room(fade, played)
    max_return_at = min(hi, played - tail_guard) if returns_to_main else hi

    if not existing_cuts:
        raw = (
            [{"at": in_frame, "to": new_layer_id}, {"at": out_frame, "to": box_id}]
            if returns_to_main
            else [{"at": in_frame, "to": new_layer_id}]
        )
        trial = copy.deepcopy(raw)
        if _clamp_cuts_in_place(trial, fade, played) and _cuts_valid(
            box_id, all_layer_ids, trial, fade, played, require_main_closing=returns_to_main, tail_guard=tail_guard
        ):
            return trial
        return None

    # Try inserting into requested [in_frame, out_frame] first, preserving active video after out_frame
    # and ensuring a final return to box_id if returns_to_main is True.
    bars = _on_screen_bars(box_id, existing_cuts, played)

    def attempt_window(w_in: int, w_out: int) -> list[dict] | None:
        kept = [c for c in existing_cuts if not (w_in <= c["at"] <= w_out)]
        resume_id = box_id
        for bar in bars:
            if bar["start"] <= w_out < bar["end"]:
                resume_id = bar["id"]
                break
        added = [{"at": w_in, "to": new_layer_id}]
        if returns_to_main or w_out < played:
            target_after = box_id if (returns_to_main and not any(c["at"] > w_out for c in kept)) else resume_id
            added.append({"at": min(w_out, max_return_at if target_after == box_id and returns_to_main else hi), "to": target_after})
        combined = _normalize_alternating_cuts(box_id, kept + added)
        if returns_to_main and combined and combined[-1]["to"] != box_id:
            combined.append({"at": max_return_at, "to": box_id})
            combined = _normalize_alternating_cuts(box_id, combined)
        if not _clamp_cuts_in_place(combined, fade, played):
            return None
        if returns_to_main and combined[-1]["to"] == box_id and played - combined[-1]["at"] < tail_guard:
            # Pull the final return swap back to max_return_at and re-clamp.
            combined[-1]["at"] = max_return_at
            for i in range(len(combined) - 2, -1, -1):
                combined[i]["at"] = min(combined[i]["at"], combined[i + 1]["at"] - gap)
            if not _clamp_cuts_in_place(combined, fade, played):
                return None
        if _cuts_valid(
            box_id, all_layer_ids, combined, fade, played, require_main_closing=returns_to_main, tail_guard=tail_guard
        ):
            return combined
        return None

    direct = attempt_window(in_frame, out_frame)
    if direct is not None:
        return direct

    # Fallback: try subdividing the widest existing bar so every existing layer stays on screen.
    ranked_bars = sorted(bars, key=lambda b: (b["end"] - b["start"], 1 if b["id"] == box_id else 0), reverse=True)
    for bar in ranked_bars:
        b_lo = max(lo, bar["start"] + (gap if bar["start"] > 0 else 0))
        b_hi = min(max_return_at if returns_to_main else hi, bar["end"] - (gap if bar["end"] < played else 0))
        if returns_to_main:
            if b_hi - b_lo < gap:
                continue
            mid_in = b_lo + max(0, (b_hi - b_lo - gap) // 3)
            mid_out = min(b_hi, max(mid_in + gap, mid_in + max(gap, (b_hi - b_lo) // 2)))
            cand = attempt_window(mid_in, mid_out)
        else:
            if b_hi < b_lo:
                continue
            mid_in = (b_lo + b_hi) // 2
            cand = attempt_window(mid_in, played)
        if cand is not None:
            return cand
    return None


def _plan_cutaway_memory(
    doc: dict,
    timing_info: list[dict],
    clip_index: int,
    scene_start_index: int,
    target_entities: list[dict],
    place_entity: dict | None,
) -> tuple[str, list[dict], str]:
    """Select anti-pop-in visual memory ('selected' with 1..3 valid earlier moments, else 'scene')."""
    boxes = doc.get("boxes") if isinstance(doc.get("boxes"), list) else []
    track_indices = _track_order_indices(doc, clip_index)
    clip_start = timing_info[clip_index]["start_frame"]

    def is_valid_earlier(src_idx: int, frame: int) -> bool:
        if not (0 <= src_idx < len(boxes)) or src_idx == clip_index:
            return False
        src_played = timing_info[src_idx]["played"]
        if not (0 <= frame < src_played):
            return False
        if not _tracks_enabled(doc):
            return src_idx < clip_index
        return timing_info[src_idx]["start_frame"] + frame < clip_start

    def clean_moment_frame(src_idx: int, prefer_start: bool = False) -> int:
        b = boxes[src_idx]
        played = timing_info[src_idx]["played"]
        trim_in = int(b["trim_in"]) if type(b.get("trim_in")) is int and b["trim_in"] > 0 else 0
        trim_out = int(b["trim_out"]) if type(b.get("trim_out")) is int and b["trim_out"] > 0 else played
        eff_end = max(trim_in + 1, min(played, trim_out))
        if _tracks_enabled(doc):
            max_before_clip = clip_start - timing_info[src_idx]["start_frame"] - 1
            if max_before_clip < 0:
                return -1
            upper = min(played - 1, max_before_clip)
            if prefer_start:
                return min(upper, max(0, trim_in))
            return min(upper, max(0, min(trim_in, upper), min(eff_end - 5, upper)))
        if prefer_start:
            return min(played - 1, max(0, trim_in))
        return min(played - 1, max(trim_in, eff_end - 5))

    earlier_track = [
        i for i in track_indices
        if i != clip_index and (i < clip_index if not _tracks_enabled(doc) else timing_info[i]["start_frame"] < clip_start)
    ]
    has_any_earlier_box = bool(earlier_track) or (
        _tracks_enabled(doc)
        and any(i != clip_index and timing_info[i]["start_frame"] < clip_start for i in range(len(boxes)))
    )
    if not has_any_earlier_box:
        return "scene", [], "Same scene (Clip 1 establishing view)"

    # Reserve 1 memory slot if replays_previous will add the silent preceding-cut replay window.
    cur_box = boxes[clip_index]
    prev_idx = timing_info[clip_index]["prev_on_track"]
    cur_speaks, _, _ = _extract_speech_info(doc, timing_info, clip_index)
    prev_speaks = _extract_speech_info(doc, timing_info, prev_idx)[0] if prev_idx is not None else False
    silent_same_scene_replay = bool(
        prev_idx is not None
        and not bool(cur_box.get("new_scene") and cur_box.get("cut"))
        and not (cur_speaks or prev_speaks)
    )
    budget = 2 if silent_same_scene_replay else MAX_MEMORY_WINDOWS

    box_pos_by_id = {str(b.get("id", "")): i for i, b in enumerate(boxes) if _is_record(b) and isinstance(b.get("id"), str)}
    moments: list[dict] = []
    anchor_labels: list[str] = []

    def push_moment(src_idx: int, frame: int, label: str, short_tag: str):
        if len(moments) >= budget or not is_valid_earlier(src_idx, frame):
            return
        src_id = str(boxes[src_idx].get("id", ""))
        if not src_id:
            return
        if any(m["box"] == src_id and m["frame"] == frame for m in moments):
            return
        moments.append({"box": src_id, "frame": int(frame), "label": label})
        if short_tag and short_tag not in anchor_labels:
            anchor_labels.append(short_tag)

    # 1. Target cast / prop pins or earlier active-look appearances.
    for ent in target_entities:
        look_start = int(ent.get("look_start_index", 0))
        pins = ent.get("pins") if isinstance(ent.get("pins"), list) else []
        valid_pins = [
            (box_pos_by_id[p["box"]], idx_p, int(p["frame"]))
            for idx_p, p in enumerate(pins)
            if p.get("box") in box_pos_by_id
            and look_start <= box_pos_by_id[p["box"]]
            and is_valid_earlier(box_pos_by_id[p["box"]], int(p["frame"]))
        ]
        if valid_pins:
            src_idx, _, pin_frame = max(valid_pins)
            push_moment(src_idx, pin_frame, f"showing {ent['name']}", ent["name"])
            continue
        for src_idx in earlier_track:
            if src_idx < look_start:
                continue
            if _box_mentions_entity(boxes[src_idx], ent):
                push_moment(src_idx, clean_moment_frame(src_idx, False), f"showing {ent['name']}", ent["name"])
                break

    # 2. Place entity anchor from earlier clip at the same place.
    if place_entity and len(moments) < budget:
        look_start = int(place_entity.get("look_start_index", 0))
        for src_idx in reversed(earlier_track):
            if src_idx < look_start:
                continue
            if _box_mentions_entity(boxes[src_idx], place_entity):
                push_moment(src_idx, clean_moment_frame(src_idx, False), f"showing {place_entity['name']}", place_entity["name"])
                break

    # 3. Same-scene establishing root & immediate preceding same-scene tail (when clip is not starting a new scene).
    is_new_scene = bool(cur_box.get("cut") and cur_box.get("new_scene"))
    if not is_new_scene:
        if scene_start_index != clip_index:
            push_moment(
                scene_start_index,
                clean_moment_frame(scene_start_index, True),
                "scene establishing view",
                "Scene root",
            )
        if prev_idx is not None and prev_idx >= scene_start_index:
            push_moment(
                prev_idx,
                clean_moment_frame(prev_idx, False),
                "latest state of the current scene",
                f"Clip {prev_idx + 1} tail",
            )

    if moments:
        count = len(moments)
        plural = "anchor" if count == 1 else "anchors"
        summary_tags = " + ".join(anchor_labels[:2])
        badge = f"Selected ({count} {plural}" + (f" · {summary_tags})" if summary_tags else ")")
        return "selected", moments, badge

    return "scene", [], "Same scene"


def _format_subject_phrase(subject: dict | None, fallback: str) -> str:
    if not subject:
        return fallback
    name = subject["name"]
    pics = subject.get("pictures") or []
    pic_tag = f" (@{pics[0]})" if pics else ""
    desc = subject.get("description") or ""
    if desc and desc.lower() != name.lower() and name.lower() not in desc.lower():
        return f"{name}{pic_tag}, {desc}"
    if desc and pic_tag and f"@{pics[0]}" not in desc.lower():
        return f"{desc}{pic_tag}"
    return f"{desc or name}{pic_tag}"


def recommend_cutaways(
    timeline_dict: dict,
    clip_index: int,
    *,
    placement: str | None = None,
    fade: int = DEFAULT_FADE,
    context_frames: int = DEFAULT_CONTEXT_FRAMES,
) -> dict:
    """Return ranked, context-aware cutaway & B-roll recipes for clip `clip_index`."""
    ctx = analyze_cutaway_context(timeline_dict, clip_index, context_frames=context_frames)
    if not _is_record(timeline_dict) or not isinstance(timeline_dict.get("boxes"), list) or not (0 <= clip_index < len(timeline_dict["boxes"])):
        return {
            "ok": False,
            "blocked_reason": ctx.get("blocked_reason", "Select a clip first."),
            "context": ctx,
            "default_placement": "mid_clip_insert",
            "default_fade": DEFAULT_FADE,
            "recipes": [],
        }

    fade_val = max(0, min(MAX_FADE, _half_up_round(float(fade))))
    chosen_placement = (
        placement
        if placement in ctx["allowed_placements"]
        else ("mid_clip_insert" if "mid_clip_insert" in ctx["allowed_placements"] else ctx["allowed_placements"][0])
    )

    timing_info = _compute_clip_timing(timeline_dict)
    boxes = timeline_dict["boxes"]
    box = boxes[clip_index]
    disabled_slots = _disabled_slots(timeline_dict)
    box_pos_by_id = {str(b.get("id", "")): i for i, b in enumerate(boxes) if _is_record(b) and isinstance(b.get("id"), str)}
    bible_entities = (
        timeline_dict["bible"].get("entities")
        if _is_record(timeline_dict.get("bible")) and isinstance(timeline_dict["bible"].get("entities"), list)
        else []
    )
    resolved_by_id = {
        str(ent["id"]): _resolve_entity_at_clip(ent, box_pos_by_id, clip_index, disabled_slots)
        for ent in bible_entities
        if _is_record(ent) and isinstance(ent.get("id"), str)
    }

    chars = ctx["characters"]
    props = ctx["props"]
    place_info = ctx["place"]
    place_full = resolved_by_id.get(place_info["id"]) if place_info and place_info["id"] in resolved_by_id else place_info
    env_summary = ctx["environment_summary"]
    light_summary = ctx["lighting_summary"]
    speaks = ctx["speaks"]
    speaker_names = ctx["speaker_names"]

    non_speakers = [c for c in chars if not c["is_speaker"]]
    speakers_list = [c for c in chars if c["is_speaker"]]
    listener = non_speakers[0] if non_speakers else (chars[1] if len(chars) >= 2 else (chars[0] if chars and not speaks else None))
    primary_subject = (
        speakers_list[0]
        if speakers_list
        else (next((c for c in chars if c["in_clip"]), None) or (chars[0] if chars else None))
    )

    def full_entity(item: dict | None) -> list[dict]:
        if not item:
            return []
        if item["id"] in resolved_by_id:
            return [resolved_by_id[item["id"]]]
        return [{
            "id": item["id"],
            "name": item["name"],
            "description": item["description"],
            "pictures": item["pictures"],
            "look_start_index": ctx["scene_start_index"],
            "pins": [],
        }]

    win = plan_cutaway_window(
        timeline_dict,
        clip_index,
        placement=chosen_placement,
        fade=fade_val,
        speech_windows=ctx["speech_windows"],
        context_frames=context_frames,
    )

    # 1. listener_reaction
    listener_phrase = _format_subject_phrase(listener, "the attentive scene partner across the space")
    listener_name = listener["name"] if listener else "Scene partner"
    speaker_label = speaker_names[0] if speaker_names else (primary_subject["name"] if primary_subject else "the speaker")
    if len(chars) >= 2 and speaks:
        lr_score = 96
        lr_sub = f"Silent reaction of {listener_name} while {speaker_label} speaks"
        lr_rat = (
            f"2+ scene characters with active speech; locks main dialogue audio to {clip_index + 1} · main "
            f"while {listener_name} listens silently."
        )
    elif len(chars) >= 2:
        lr_score = 88
        lr_sub = f"Silent reaction close-up of {listener_name}"
        lr_rat = f"2+ characters share this scene; cuts cleanly to {listener_name}'s silent reaction in matched lighting."
    elif speaks:
        lr_score = 78
        lr_sub = f"Silent listener reaction while {speaker_label} speaks"
        lr_rat = f"Active speech detected on Clip {clip_index + 1}; covers pose seams while keeping {speaker_label}'s audio continuous."
    else:
        lr_score = 54
        lr_sub = "Silent reaction medium close-up"
        lr_rat = "Covers mid-clip pacing or pose discontinuities with a calm, silent reaction shot."

    lr_prompt = (
        f"Medium close-up reaction shot of {listener_phrase} listening intently with lips gently closed, "
        f"subtle attentive eye movement, and a calm measured breath inside {env_summary}, "
        f"bathed in {light_summary}. Steady shallow-focus framing holds on composed expression and natural room stillness."
    )
    lr_mem, lr_mems, lr_badge = _plan_cutaway_memory(
        timeline_dict, timing_info, clip_index, ctx["scene_start_index"], full_entity(listener), place_full
    )

    # 2. prop_or_hands_insert
    tactile_desc, prop_eids, prop_slots = _extract_tactile_focus(box, props)
    has_named_prop = len(props) > 0
    has_lexical_prop = tactile_desc != "foreground hands and tabletop surface textures in quiet tactile stillness"
    if has_named_prop:
        pr_score = 90 if not (len(chars) >= 2 and speaks) else 86
        pr_target = props[0]["name"]
        pr_sub = f"Tight tactile insert on {pr_target}"
        pr_rat = f"Named Cast prop {pr_target} is active in this scene; bridges posture seams with a matched detail insert."
    elif has_lexical_prop:
        pr_score = 82
        pr_target = tactile_desc
        pr_sub = f"Tight detail insert on {tactile_desc}"
        pr_rat = "Concrete tactile object/hands detail detected in clip prompt; ideal editor cutaway to hide body-pose jumps."
    else:
        pr_score = 66
        pr_target = "Hands & surface detail"
        pr_sub = "Tactile hands & foreground detail insert"
        pr_rat = "Classic film-editing hands/surface insert matched to active scene palette and key light."

    pr_prompt = (
        f"Tight close-up detail insert of {tactile_desc} inside {env_summary}, "
        f"illuminated by {light_summary}. Locked-off macro composition with shallow depth of field highlights "
        "authentic material texture and quiet physical continuity."
    )
    prop_target_ents = [resolved_by_id[eid] for eid in prop_eids if eid in resolved_by_id]
    if not prop_target_ents and primary_subject:
        prop_target_ents = full_entity(primary_subject)
    pr_mem, pr_mems, pr_badge = _plan_cutaway_memory(
        timeline_dict, timing_info, clip_index, ctx["scene_start_index"], prop_target_ents, place_full
    )

    # 3. environment_cutaway
    place_title = place_info["name"] if place_info else env_summary
    env_score = 76 if place_info else 70
    if not chars and not has_named_prop:
        env_score = 89
    env_prompt = (
        f"Locked-off medium architectural and atmospheric cutaway of {env_summary}, "
        f"bathed in {light_summary}. Calm steady framing captures spatial depth, surface reflections, "
        "and natural ambient stillness of the active location."
    )
    env_mem, env_mems, env_badge = _plan_cutaway_memory(
        timeline_dict, timing_info, clip_index, ctx["scene_start_index"], [], place_full
    )

    # 4. reverse_angle_coverage
    rev_phrase = _format_subject_phrase(primary_subject, "the primary subject in matched wardrobe")
    rev_name = primary_subject["name"] if primary_subject else "Active subject"
    rev_score = 74 if primary_subject else 60
    if len(chars) == 1 and not speaks and not has_named_prop:
        rev_score = 85
    rev_action = (
        "holding an attentive composed expression with lips gently closed"
        if speaks
        else "maintaining natural posture and steady eyeline continuity"
    )
    rev_prompt = (
        f"Complementary three-quarter reverse-angle medium shot of {rev_phrase} {rev_action} "
        f"inside {env_summary}, lit by {light_summary}. Camera holds a steady complementary angle "
        "preserving wardrobe, spatial axis, and directional lighting continuity."
    )
    rev_mem, rev_mems, rev_badge = _plan_cutaway_memory(
        timeline_dict, timing_info, clip_index, ctx["scene_start_index"], full_entity(primary_subject), place_full
    )

    raw_recipes = [
        (
            0,
            {
                "kind": "listener_reaction",
                "title": "Listener Reaction",
                "score": lr_score,
                "subtitle": lr_sub,
                "rationale": lr_rat,
                "target_name": listener_name,
                "target_entity_ids": [listener["id"]] if listener and listener["id"].startswith("e") else [],
                "reference_slots": list(listener["pictures"][:1]) if listener else [],
                "prompt": lr_prompt,
                "memory": lr_mem,
                "memories": lr_mems,
                "memory_badge": lr_badge,
            },
        ),
        (
            1,
            {
                "kind": "prop_or_hands_insert",
                "title": "Prop / Detail Insert",
                "score": pr_score,
                "subtitle": pr_sub,
                "rationale": pr_rat,
                "target_name": pr_target,
                "target_entity_ids": prop_eids,
                "reference_slots": prop_slots,
                "prompt": pr_prompt,
                "memory": pr_mem,
                "memories": pr_mems,
                "memory_badge": pr_badge,
            },
        ),
        (
            2,
            {
                "kind": "environment_cutaway",
                "title": "Environment Cutaway",
                "score": env_score,
                "subtitle": f"Atmospheric cutaway of {place_title}",
                "rationale": "Anchors spatial geography and lighting while covering mid-clip pacing or seam transitions.",
                "target_name": place_title,
                "target_entity_ids": [place_info["id"]] if place_info and place_info["id"].startswith("e") else [],
                "reference_slots": list(place_info["pictures"][:1]) if place_info else [],
                "prompt": env_prompt,
                "memory": env_mem,
                "memories": env_mems,
                "memory_badge": env_badge,
            },
        ),
        (
            3,
            {
                "kind": "reverse_angle_coverage",
                "title": "Reverse Angle Coverage",
                "score": rev_score,
                "subtitle": f"Complementary 3/4 coverage of {rev_name}",
                "rationale": "Motivated complementary camera angle with matched wardrobe, eyeline, and scene lighting.",
                "target_name": rev_name,
                "target_entity_ids": [primary_subject["id"]] if primary_subject and primary_subject["id"].startswith("e") else [],
                "reference_slots": list(primary_subject["pictures"][:1]) if primary_subject else [],
                "prompt": rev_prompt,
                "memory": rev_mem,
                "memories": rev_mems,
                "memory_badge": rev_badge,
            },
        ),
    ]

    raw_recipes.sort(key=lambda pair: (-pair[1]["score"], pair[0]))
    recipes = []
    for rank_idx, (_, item) in enumerate(raw_recipes, 1):
        recipes.append({
            "kind": item["kind"],
            "title": item["title"],
            "rank": rank_idx,
            "score": item["score"],
            "recommended": rank_idx == 1,
            "subtitle": item["subtitle"],
            "rationale": item["rationale"],
            "target_name": item["target_name"],
            "target_entity_ids": item["target_entity_ids"],
            "reference_slots": item["reference_slots"],
            "prompt": item["prompt"],
            "memory": item["memory"],
            "memories": item["memories"],
            "memory_badge": item["memory_badge"],
            "window": copy.deepcopy(win),
        })

    return {
        "ok": bool(ctx["ok"] and win["ok"]),
        "blocked_reason": ctx["blocked_reason"] or win.get("blocked_reason", ""),
        "context": ctx,
        "default_placement": chosen_placement,
        "default_fade": fade_val,
        "recipes": recipes,
    }


def _used_ids(doc: dict) -> set[str]:
    used: set[str] = set()
    for key in ("boxes", "bridges", "markers", "tracks", "overlap_switches"):
        items = doc.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if _is_record(item) and isinstance(item.get("id"), str) and item["id"]:
                used.add(item["id"])
            if key == "boxes" and _is_record(item) and isinstance(item.get("layers"), list):
                for layer in item["layers"]:
                    if _is_record(layer) and isinstance(layer.get("id"), str) and layer["id"]:
                        used.add(layer["id"])
    return used


def _next_layer_id(doc: dict, clip_index: int) -> str:
    boxes = doc.get("boxes") if isinstance(doc.get("boxes"), list) else []
    raw_box_id = str(boxes[clip_index].get("id", f"b{clip_index + 1}")) if 0 <= clip_index < len(boxes) else f"b{clip_index + 1}"
    stem = re.sub(r"[^a-z0-9]", "", raw_box_id.lower())[:24] or f"b{clip_index + 1}"
    used = _used_ids(doc)
    n = 1
    while f"{stem}c{n}" in used:
        n += 1
    return f"{stem}c{n}"


def _derive_cutaway_seed(box_seed, layer_order: int) -> int:
    base = int(box_seed) if type(box_seed) is int and box_seed >= 0 else 1000
    return ((base + 101 * (layer_order + 1)) & 0x7FFFFFFF) or 101


def apply_cutaway_recipe(
    timeline_dict: dict,
    clip_index: int,
    *,
    recipe_kind: str | None = None,
    placement: str = "mid_clip_insert",
    fade: int = DEFAULT_FADE,
    in_frame: int | None = None,
    out_frame: int | None = None,
    prompt: str | None = None,
    layer_id: str | None = None,
    seed: int | None = None,
    context_frames: int = DEFAULT_CONTEXT_FRAMES,
) -> dict:
    """Return a deep-copied timeline dict with the continuity-safe cutaway layer & switch applied.

    Raises ``ValueError`` when blocked or invalid.
    """
    rec_bundle = recommend_cutaways(
        timeline_dict, clip_index, placement=placement, fade=fade, context_frames=context_frames
    )
    if not rec_bundle["context"].get("ok"):
        raise ValueError(rec_bundle["context"].get("blocked_reason") or "Cannot add cutaway layer to this clip.")

    recipes = rec_bundle["recipes"]
    chosen = (
        next((r for r in recipes if r["kind"] == recipe_kind), None)
        if recipe_kind
        else (recipes[0] if recipes else None)
    )
    if chosen is None:
        raise ValueError(f"Unknown cutaway recipe {recipe_kind!r}.")

    patched = copy.deepcopy(timeline_dict)
    used = _used_ids(patched)
    final_layer_id = (
        str(layer_id)
        if isinstance(layer_id, str) and layer_id and layer_id not in used
        else _next_layer_id(patched, clip_index)
    )

    win = plan_cutaway_window(
        patched,
        clip_index,
        placement=placement,
        fade=fade,
        in_frame=in_frame,
        out_frame=out_frame,
        layer_id=final_layer_id,
        speech_windows=rec_bundle["context"]["speech_windows"],
        context_frames=context_frames,
    )
    if not win["ok"]:
        raise ValueError(win.get("blocked_reason") or "Cutaway swaps do not fit this clip.")

    box = patched["boxes"][clip_index]
    box_id = str(box["id"])
    existing_layers = list(box.get("layers") if isinstance(box.get("layers"), list) else [])

    final_prompt = str(prompt).strip() if isinstance(prompt, str) and prompt.strip() else chosen["prompt"]
    # Strip any accidental <d> tags to preserve the silent-cutaway lip-sync lock.
    final_prompt = re.sub(r"</?d>", "", final_prompt, flags=re.IGNORECASE).strip()

    final_seed = (
        int(seed)
        if type(seed) is int and seed >= 0
        else _derive_cutaway_seed(box.get("seed"), len(existing_layers))
    )

    new_layer = {
        "id": final_layer_id,
        "seed": final_seed,
        "prompt": final_prompt,
        "first": "",
        "last": "",
        "previews": [],
        "memory": chosen["memory"],
        "memories": copy.deepcopy(chosen["memories"]),
        "dialogue": "cues",
    }

    existing_layers.append(new_layer)
    box["layers"] = existing_layers
    box.pop("loop_to_start", None)

    prev_sw = box.get("switch") if _is_record(box.get("switch")) else {}
    new_switch = {
        "cuts": win["cuts"],
        "fade": win["fade"],
        "sound": box_id,
    }
    if _is_record(prev_sw.get("align")) and prev_sw["align"]:
        new_switch["align"] = copy.deepcopy(prev_sw["align"])
    box["switch"] = new_switch

    # Prune legacy replacement bridges touching a stacked clip (matching web/h3c_timeline_model.mjs:keptBridges).
    if isinstance(patched.get("bridges"), list):
        timing_info = _compute_clip_timing(patched)
        next_adj = timing_info[clip_index]["next_adjacent"]
        next_id = str(patched["boxes"][next_adj].get("id", "")) if next_adj is not None else ""
        blocked_before = {box_id, next_id}
        kept_bridges = [
            br
            for br in patched["bridges"]
            if not (_is_record(br) and br.get("mode") == "replace" and br.get("before") in blocked_before)
        ]
        if kept_bridges:
            patched["bridges"] = kept_bridges
        else:
            patched.pop("bridges", None)

    reqs = [str(r) for r in (patched.get("requires") if isinstance(patched.get("requires"), list) else []) if isinstance(r, str)]
    has_any_replace = any(
        _is_record(br) and br.get("mode") == "replace"
        for br in (patched.get("bridges") if isinstance(patched.get("bridges"), list) else [])
    )
    if not has_any_replace and "replacement-bridges-1" in reqs:
        reqs = [r for r in reqs if r != "replacement-bridges-1"]
    if LAYERS_FEATURE not in reqs:
        reqs.append(LAYERS_FEATURE)
    patched["requires"] = sorted(set(reqs))

    layer_label = f"{clip_index + 1}{LETTERS[len(existing_layers) - 1]}"
    return {
        "timeline": patched,
        "layer_id": final_layer_id,
        "layer_label": layer_label,
        "recipe_kind": chosen["kind"],
        "placement": win["placement"],
        "fade": win["fade"],
        "in_frame": win["in_frame"],
        "out_frame": win["out_frame"],
        "returns_to_main": win["returns_to_main"],
        "closing_video": win["closing_video"],
        "sound": box_id,
        "memory": new_layer["memory"],
        "memories": new_layer["memories"],
        "memory_badge": chosen["memory_badge"],
    }


def _cli_main() -> int:
    payload = json.loads(sys.stdin.read() or "{}")
    action = payload.get("action", "recommend")
    timeline = payload.get("timeline") or {}
    clip_index = int(payload.get("clip_index", 0))
    ctx_frames = int(payload.get("context_frames", DEFAULT_CONTEXT_FRAMES))
    if action == "context":
        out = analyze_cutaway_context(timeline, clip_index, context_frames=ctx_frames)
    elif action == "window":
        out = plan_cutaway_window(
            timeline,
            clip_index,
            placement=payload.get("placement", "mid_clip_insert"),
            fade=payload.get("fade", DEFAULT_FADE),
            in_frame=payload.get("in_frame"),
            out_frame=payload.get("out_frame"),
            layer_id=payload.get("layer_id"),
            context_frames=ctx_frames,
        )
    elif action == "apply":
        out = apply_cutaway_recipe(
            timeline,
            clip_index,
            recipe_kind=payload.get("recipe_kind"),
            placement=payload.get("placement", "mid_clip_insert"),
            fade=payload.get("fade", DEFAULT_FADE),
            in_frame=payload.get("in_frame"),
            out_frame=payload.get("out_frame"),
            prompt=payload.get("prompt"),
            layer_id=payload.get("layer_id"),
            seed=payload.get("seed"),
            context_frames=ctx_frames,
        )
    else:
        out = recommend_cutaways(
            timeline,
            clip_index,
            placement=payload.get("placement"),
            fade=payload.get("fade", DEFAULT_FADE),
            context_frames=ctx_frames,
        )
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
