"""Text helpers, movement compatibility, and prompt-spec normalization."""

import copy
import re

from .constants import (
    MODE_ENUM,
    MOVEMENT_AXES,
    MOVEMENT_NAME_TO_ID,
    TRANSITION_ENUM,
    _AXIS_CLASH_REASONS,
    _CLAUSE_STARTERS,
    _COMPOUND_LOWER_STARTERS,
    _SPEAKER_ID_RE,
    _TRANSLATION_AXES,
)

def clean_line(value) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"[ \t\r\n]+", " ", value).strip()


def strip_end_punct(value) -> str:
    return re.sub(r"[.!?]+$", "", clean_line(value)).strip()


def sentence(value) -> str:
    text = clean_line(value)
    if not text:
        return ""
    if text.endswith((".", "!", "?", "</d>")):
        return text
    return text + "."


def clause_lower(value) -> str:
    text = clean_line(value)
    if len(text) < 2:
        return text
    if text.startswith(("<Subject", "<Picture", "<Video", "<Audio", "@", "I ")):
        return text
    if "A" <= text[0] <= "Z" and "a" <= text[1] <= "z":
        first = re.split(r"[\s\-/,;:]+", text, maxsplit=1)[0].lower()
        if first in _CLAUSE_STARTERS:
            return text[0].lower() + text[1:]
    return text


def _compound_clause_lower(value) -> str:
    text = clean_line(value)
    if len(text) < 2:
        return text
    if text.startswith(("<Subject", "<Picture", "<Video", "<Audio", "@", "I ")):
        return text
    if "A" <= text[0] <= "Z" and "a" <= text[1] <= "z":
        first = re.split(r"[\s\-/,;:]+", text, maxsplit=1)[0].lower()
        if first in _COMPOUND_LOWER_STARTERS:
            return text[0].lower() + text[1:]
    return text


def _resolve_movement_id(move) -> str:
    if isinstance(move, dict):
        mid = clean_line(move.get("id") or move.get("movement_id") or "")
        if mid:
            return mid
        move = move.get("movement") or ""
    text = clean_line(move or "")
    if not text:
        return ""
    if text in MOVEMENT_AXES:
        return text
    return MOVEMENT_NAME_TO_ID.get(text.lower(), "")


def can_combine_movements(move_a, move_b) -> tuple[bool, str]:
    id_a = _resolve_movement_id(move_a)
    id_b = _resolve_movement_id(move_b)
    if id_a and id_b and id_a == id_b:
        return False, "Already selected as primary move"
    axes_a = set(MOVEMENT_AXES.get(id_a, ()))
    axes_b = set(MOVEMENT_AXES.get(id_b, ()))
    if not axes_a or not axes_b:
        return True, ""
    if "lock" in axes_a or "lock" in axes_b:
        return False, "Static lock cannot combine with motion"
    if "rig_attached" in axes_a and "rig_attached" in axes_b:
        return False, "Only one body-mounted rig allowed"
    if ("rig_attached" in axes_a and (axes_b & _TRANSLATION_AXES)) or (
        "rig_attached" in axes_b and (axes_a & _TRANSLATION_AXES)
    ):
        return False, "Attached rig cannot fly independently"
    shared = axes_a & axes_b
    for axis, reason in _AXIS_CLASH_REASONS:
        if axis in shared:
            return False, reason
    return True, ""


def format_clock_ms(ms: int) -> str:
    total = max(0, int(round(ms)))
    return f"{total // 60000:02d}:{(total // 1000) % 60:02d}.{total % 1000:03d}"


def _normalize_na(value) -> str:
    text = clean_line(value)
    return "" if text.lower() == "n/a" else text


def _normalize_slot(value) -> str:
    text = clean_line(value)
    if text.startswith("@"):
        text = text[1:].strip()
    return text


def _normalize_role(value) -> str:
    text = clean_line(value)
    text = re.sub(r"\s*reference\s*$", "", text, flags=re.I).strip()
    return text


def _empty_shot(number: int = 1) -> dict:
    return {
        "number": int(number),
        "start_ms": 0,
        "transition": "",
        "style": "",
        "composition": {
            "framing_id": "",
            "shot_size": "",
            "framing": "",
        },
        "subject_state": {
            "summary": "",
            "gaze": "",
            "expression": "",
            "breathing": "",
            "posture": "",
            "hands": "",
        },
        "action_chain": {
            "initial_state": "",
            "trigger": "",
            "primary_action": "",
            "additional_actions": [],
            "displacement": "",
            "contact_or_reaction": "",
            "final_state": "",
        },
        "camera_chain": {
            "movement_id": "",
            "variant_id": "",
            "position": "",
            "movement": "",
            "direction": "",
            "speed": "",
            "amplitude": "",
            "subject_followed": "",
            "secondary_movement_id": "",
            "secondary_variant_id": "",
            "secondary_movement": "",
            "secondary_direction": "",
            "focus": "",
            "depth_of_field": "",
        },
        "environment_feedback": {
            "physical_response": "",
            "effects": [],
        },
        "lighting": {
            "lighting": "",
            "light_direction": "",
            "colour_contrast": "",
            "reflections": "",
            "atmosphere": "",
            "materials": "",
        },
        "continuity": {
            "continuity": "",
            "recovery": "",
        },
        "dialogue": [],
        "scene_sound": "",
    }


def create_empty_prompt_spec(*, advanced: bool = False) -> dict:
    return {
        "version": 1,
        "advanced": bool(advanced),
        "mode": "auto",
        "task_types": [],
        "subject_definitions": [],
        "summary": "",
        "retention_analysis": [],
        "alignment": [],
        "style": "",
        "shots": [_empty_shot(1)],
        "overall_soundscape": "",
        "non_diegetic_music": "",
    }


def _normalize_dialogue_item(item: dict) -> dict:
    raw_speakers = item.get("speakers")
    if isinstance(raw_speakers, str):
        raw_speakers = re.split(r"[,\s]+", raw_speakers.strip())
    speakers = [
        s.strip().upper()
        for s in (raw_speakers or [])
        if isinstance(s, str) and _SPEAKER_ID_RE.fullmatch(s.strip())
    ]
    if not speakers:
        speakers = ["S1"]
    language = re.sub(r"[\[\]\r\n<>]", "", clean_line(item.get("language") or "English")) or "English"
    voiceover = bool(item.get("voiceover", False))
    singing = bool(item.get("singing", False)) and not voiceover
    from_prev = bool(item.get("from_previous", False))
    to_next = bool(item.get("to_next", False))
    cutoff = bool(item.get("cutoff", False)) and not to_next
    return {
        "speakers": speakers,
        "identity": clean_line(item.get("identity") or ""),
        "language": language,
        "text": clean_line(item.get("text") or ""),
        "delivery": clean_line(item.get("delivery") or "").rstrip("."),
        "voiceover": voiceover,
        "singing": singing,
        "from_previous": from_prev,
        "to_next": to_next,
        "cutoff": cutoff,
    }


def _normalize_shot(raw: dict, idx: int) -> dict:
    shot = _empty_shot(idx)
    if not isinstance(raw, dict):
        return shot
    num = raw.get("number")
    shot["number"] = int(num) if (type(num) is int and num >= 1) else idx
    start_ms = raw.get("start_ms", 0)
    shot["start_ms"] = int(start_ms) if (type(start_ms) is int and start_ms >= 0) else 0
    if idx == 1:
        shot["start_ms"] = 0
    trans = clean_line(raw.get("transition") or "").lower()
    shot["transition"] = trans if trans in TRANSITION_ENUM else ""
    shot["style"] = clean_line(raw.get("style") or "")

    comp = raw.get("composition") if isinstance(raw.get("composition"), dict) else {}
    shot["composition"] = {
        "framing_id": clean_line(comp.get("framing_id") or ""),
        "shot_size": clean_line(comp.get("shot_size") or ""),
        "framing": clean_line(comp.get("framing") or ""),
    }

    state = raw.get("subject_state") if isinstance(raw.get("subject_state"), dict) else {}
    shot["subject_state"] = {k: clean_line(state.get(k) or "") for k in ("summary", "gaze", "expression", "breathing", "posture", "hands")}

    act = raw.get("action_chain") if isinstance(raw.get("action_chain"), dict) else {}
    extra_raw = act.get("additional_actions") if isinstance(act.get("additional_actions"), list) else []
    shot["action_chain"] = {
        "initial_state": clean_line(act.get("initial_state") or ""),
        "trigger": clean_line(act.get("trigger") or ""),
        "primary_action": clean_line(act.get("primary_action") or ""),
        "additional_actions": [clean_line(x) for x in extra_raw if clean_line(x)],
        "displacement": clean_line(act.get("displacement") or ""),
        "contact_or_reaction": clean_line(act.get("contact_or_reaction") or ""),
        "final_state": clean_line(act.get("final_state") or ""),
    }

    cam = raw.get("camera_chain") if isinstance(raw.get("camera_chain"), dict) else {}
    shot["camera_chain"] = {
        "movement_id": clean_line(cam.get("movement_id") or ""),
        "variant_id": clean_line(cam.get("variant_id") or ""),
        "position": clean_line(cam.get("position") or ""),
        "movement": clean_line(cam.get("movement") or ""),
        "direction": clean_line(cam.get("direction") or ""),
        "speed": clean_line(cam.get("speed") or "").lower(),
        "amplitude": clean_line(cam.get("amplitude") or "").lower(),
        "subject_followed": clean_line(cam.get("subject_followed") or ""),
        "secondary_movement_id": clean_line(cam.get("secondary_movement_id") or ""),
        "secondary_variant_id": clean_line(cam.get("secondary_variant_id") or ""),
        "secondary_movement": clean_line(cam.get("secondary_movement") or ""),
        "secondary_direction": clean_line(cam.get("secondary_direction") or ""),
        "focus": clean_line(cam.get("focus") or ""),
        "depth_of_field": clean_line(cam.get("depth_of_field") or ""),
    }

    env = raw.get("environment_feedback") if isinstance(raw.get("environment_feedback"), dict) else {}
    effs = []
    for eff in (env.get("effects") if isinstance(env.get("effects"), list) else []):
        if not isinstance(eff, dict):
            continue
        item = {k: clean_line(eff.get(k) or "") for k in ("trigger", "effect", "motion", "response")}
        if any(item.values()):
            effs.append(item)
    shot["environment_feedback"] = {
        "physical_response": clean_line(env.get("physical_response") or ""),
        "effects": effs,
    }

    light = raw.get("lighting") if isinstance(raw.get("lighting"), dict) else {}
    shot["lighting"] = {k: clean_line(light.get(k) or "") for k in ("lighting", "light_direction", "colour_contrast", "reflections", "atmosphere", "materials")}

    cont = raw.get("continuity") if isinstance(raw.get("continuity"), dict) else {}
    shot["continuity"] = {k: clean_line(cont.get(k) or "") for k in ("continuity", "recovery")}

    dlgs = []
    for d in (raw.get("dialogue") if isinstance(raw.get("dialogue"), list) else []):
        if isinstance(d, dict):
            item = _normalize_dialogue_item(d)
            if item["text"]:
                dlgs.append(item)
    shot["dialogue"] = dlgs
    shot["scene_sound"] = clean_line(raw.get("scene_sound") or "")
    return shot


def normalize_prompt_spec(spec: dict) -> dict:
    if not isinstance(spec, dict):
        return create_empty_prompt_spec()
    out = create_empty_prompt_spec(advanced=bool(spec.get("advanced", False)))
    mode = clean_line(spec.get("mode") or "auto").lower()
    out["mode"] = mode if mode in MODE_ENUM else "auto"
    raw_tasks = spec.get("task_types") if isinstance(spec.get("task_types"), list) else []
    out["task_types"] = [clean_line(t) for t in raw_tasks if clean_line(t)]

    defs = []
    for item in (spec.get("subject_definitions") if isinstance(spec.get("subject_definitions"), list) else []):
        if not isinstance(item, dict):
            continue
        sources = []
        for src in (item.get("sources") if isinstance(item.get("sources"), list) else []):
            if not isinstance(src, dict):
                continue
            slot = _normalize_slot(src.get("slot") or "")
            if slot:
                sources.append({"slot": slot, "role": _normalize_role(src.get("role") or "")})
        target = clean_line(item.get("target") or "")
        desc = re.sub(r"^is\s+", "", clean_line(item.get("description") or ""), flags=re.I).strip()
        if target or desc:
            defs.append({"target": target, "description": desc, "sources": sources})
    out["subject_definitions"] = defs

    out["summary"] = clean_line(spec.get("summary") or "")

    rets = []
    for item in (spec.get("retention_analysis") if isinstance(spec.get("retention_analysis"), list) else []):
        if not isinstance(item, dict):
            continue
        raw_shots = item.get("shots") if isinstance(item.get("shots"), list) else []
        shot_nums = sorted({int(n) for n in raw_shots if type(n) is int and n >= 1})
        rets.append({
            "target": clean_line(item.get("target") or ""),
            "shots": shot_nums,
            "scope": clean_line(item.get("scope") or ""),
            "relationship": clean_line(item.get("relationship") or ""),
            "detail": clean_line(item.get("detail") or ""),
        })
    out["retention_analysis"] = rets

    raw_align = spec.get("alignment") if isinstance(spec.get("alignment"), list) else []
    out["alignment"] = [clean_line(a) for a in raw_align if clean_line(a)]
    out["style"] = clean_line(spec.get("style") or "")

    raw_shots = spec.get("shots") if isinstance(spec.get("shots"), list) else []
    out["shots"] = [_normalize_shot(s, i) for i, s in enumerate(raw_shots, 1)] or [_empty_shot(1)]
    out["overall_soundscape"] = _normalize_na(spec.get("overall_soundscape") or "")
    out["non_diegetic_music"] = _normalize_na(spec.get("non_diegetic_music") or "")
    return out

