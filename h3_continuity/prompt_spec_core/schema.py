"""JSON schema generation and story-reply conversion for prompt specifications."""

import copy
import re
from .normalize import _empty_shot, _normalize_na, _normalize_role, _normalize_shot, _normalize_slot
from .parse import _coerce_enum_cue
from .validate import validate_prompt_spec
from .constants import (
    AMPLITUDE_ENUM,
    MODE_ENUM,
    SPEED_ENUM,
    TRANSITION_ENUM,
    _SOURCE_RE,
)
from .normalize import clean_line, create_empty_prompt_spec, normalize_prompt_spec
from .parse import _parse_dialogue_string

def _obj_schema(properties: dict, *, required: list[str] | None = None, strict_llm: bool = False) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties.keys()) if strict_llm else list(required or ()),
        "additionalProperties": False,
    }


def prompt_spec_json_schema(*, advanced: bool = True, strict_llm: bool = False) -> dict:
    str_t = {"type": "string"}
    bool_t = {"type": "boolean"}
    int_nn = {"type": "integer", "minimum": 0}
    cat_id = {"type": "string", "maxLength": 64}
    source_s = _obj_schema({"slot": str_t, "role": str_t}, strict_llm=strict_llm)
    subject_s = _obj_schema(
        {"target": str_t, "description": str_t, "sources": {"type": "array", "items": source_s}},
        strict_llm=strict_llm,
    )
    retention_s = _obj_schema(
        {
            "target": str_t,
            "shots": {"type": "array", "items": {"type": "integer", "minimum": 1}},
            "scope": str_t,
            "relationship": str_t,
            "detail": str_t,
        },
        strict_llm=strict_llm,
    )
    dialogue_s = _obj_schema(
        {
            "speakers": {"type": "array", "items": str_t},
            "identity": str_t,
            "language": str_t,
            "text": str_t,
            "delivery": str_t,
            "voiceover": bool_t,
            "singing": bool_t,
            "from_previous": bool_t,
            "to_next": bool_t,
            "cutoff": bool_t,
        },
        strict_llm=strict_llm,
    )
    comp_s = _obj_schema({"framing_id": cat_id, "shot_size": str_t, "framing": str_t}, strict_llm=strict_llm)
    state_props = {"summary": str_t}
    if advanced or not strict_llm:
        state_props.update({"gaze": str_t, "expression": str_t, "breathing": str_t, "posture": str_t, "hands": str_t})
    state_s = _obj_schema(state_props, strict_llm=strict_llm)

    act_props = {"primary_action": str_t, "additional_actions": {"type": "array", "items": str_t}}
    if advanced or not strict_llm:
        act_props.update({
            "initial_state": str_t,
            "trigger": str_t,
            "displacement": str_t,
            "contact_or_reaction": str_t,
            "final_state": str_t,
        })
    act_s = _obj_schema(act_props, strict_llm=strict_llm)

    cam_s = _obj_schema(
        {
            "movement_id": cat_id,
            "variant_id": cat_id,
            "position": str_t,
            "movement": str_t,
            "direction": str_t,
            "speed": {"type": "string", "enum": list(SPEED_ENUM)},
            "amplitude": {"type": "string", "enum": list(AMPLITUDE_ENUM)},
            "subject_followed": str_t,
            "secondary_movement_id": cat_id,
            "secondary_variant_id": cat_id,
            "secondary_movement": str_t,
            "secondary_direction": str_t,
            "focus": str_t,
            "depth_of_field": str_t,
        },
        strict_llm=strict_llm,
    )

    effect_s = _obj_schema({"trigger": str_t, "effect": str_t, "motion": str_t, "response": str_t}, strict_llm=strict_llm)
    env_s = _obj_schema({"physical_response": str_t, "effects": {"type": "array", "items": effect_s}}, strict_llm=strict_llm)

    light_props = {"lighting": str_t}
    if advanced or not strict_llm:
        light_props.update({
            "light_direction": str_t,
            "colour_contrast": str_t,
            "reflections": str_t,
            "atmosphere": str_t,
            "materials": str_t,
        })
    light_s = _obj_schema(light_props, strict_llm=strict_llm)
    cont_s = _obj_schema({"continuity": str_t, "recovery": str_t}, strict_llm=strict_llm)

    shot_props = {
        "number": {"type": "integer", "minimum": 1},
        "start_ms": int_nn,
        "transition": {"type": "string", "enum": list(TRANSITION_ENUM)},
        "style": str_t,
        "composition": comp_s,
        "subject_state": state_s,
        "action_chain": act_s,
        "camera_chain": cam_s,
        "lighting": light_s,
        "dialogue": {"type": "array", "items": dialogue_s},
        "scene_sound": str_t,
    }
    if advanced or not strict_llm:
        shot_props["environment_feedback"] = env_s
        shot_props["continuity"] = cont_s
    shot_s = _obj_schema(shot_props, required=["number"] if not strict_llm else None, strict_llm=strict_llm)

    top_props = {
        "version": {"type": "integer", "enum": [1]},
        "advanced": bool_t,
        "mode": {"type": "string", "enum": list(MODE_ENUM)},
        "task_types": {"type": "array", "items": str_t},
        "subject_definitions": {"type": "array", "items": subject_s},
        "summary": str_t,
        "retention_analysis": {"type": "array", "items": retention_s},
        "alignment": {"type": "array", "items": str_t},
        "style": str_t,
        "shots": {"type": "array", "items": shot_s, "minItems": 1},
        "overall_soundscape": str_t,
        "non_diegetic_music": str_t,
    }
    return _obj_schema(top_props, required=["version", "shots"] if not strict_llm else None, strict_llm=strict_llm)


def from_story_reply(data: dict, *, advanced: bool = False, duration_s: float | None = None) -> dict:
    """Normalize a Story Writer / AI-Convert JSON reply into a validated `prompt_spec` v1 dict."""
    if not isinstance(data, dict):
        raise ValueError("Structured reply must be a JSON object")
    spec = create_empty_prompt_spec(advanced=bool(advanced))
    spec["mode"] = clean_line(data.get("mode") or "auto").lower()
    if spec["mode"] not in MODE_ENUM:
        spec["mode"] = "auto"

    # Subject definitions (supports {target, description, sources} and legacy {label, description})
    auto_num = 1
    for item in (data.get("subject_definitions") if isinstance(data.get("subject_definitions"), list) else []):
        if not isinstance(item, dict):
            continue
        desc = clean_line(item.get("description") or "")
        if not desc:
            continue
        target = clean_line(item.get("target") or item.get("label") or "")
        if not target or not target.startswith(("<", "@")):
            target = f"<Subject {auto_num}>"
            auto_num += 1
        sources = []
        if isinstance(item.get("sources"), list):
            for src in item["sources"]:
                if isinstance(src, dict) and _normalize_slot(src.get("slot") or ""):
                    sources.append({"slot": _normalize_slot(src["slot"]), "role": _normalize_role(src.get("role") or "")})
        else:
            # Extract trailing "; ... reference: @slot" if embedded in legacy description
            while True:
                sm = _SOURCE_RE.search(desc)
                if not sm:
                    break
                sources.insert(0, {"slot": _normalize_slot(sm.group(2)), "role": _normalize_role(sm.group(1) or "")})
                desc = desc[:sm.start()].rstrip()
        spec["subject_definitions"].append({
            "target": target,
            "description": re.sub(r"^is\s+", "", desc, flags=re.I).strip(),
            "sources": sources,
        })

    # Summary (supports string + task_types[] OR nested {task_types, text})
    raw_summary = data.get("summary")
    if isinstance(raw_summary, dict):
        spec["task_types"] = [clean_line(t) for t in (raw_summary.get("task_types") or ()) if clean_line(t)]
        spec["summary"] = clean_line(raw_summary.get("text") or "")
    else:
        spec["summary"] = clean_line(raw_summary or "")
        if isinstance(data.get("task_types"), list):
            spec["task_types"] = [clean_line(t) for t in data["task_types"] if clean_line(t)]

    # Retention & alignment & style
    if isinstance(data.get("retention_analysis"), list):
        spec["retention_analysis"] = copy.deepcopy(data["retention_analysis"])
    if isinstance(data.get("alignment"), list):
        spec["alignment"] = [clean_line(a) for a in data["alignment"] if clean_line(a)]
    spec["style"] = clean_line(data.get("style") or "")

    # Shots with monotonic clamping to duration_s
    raw_shots = data.get("shots") if isinstance(data.get("shots"), list) else []
    shots = []
    prev_ms = 0
    for idx, rs in enumerate(raw_shots, 1):
        if not isinstance(rs, dict):
            continue
        shot = _normalize_shot(rs, idx)
        shot["number"] = idx
        if idx == 1:
            shot["start_ms"] = 0
            prev_ms = 0
        else:
            if type(rs.get("start_ms")) is int and rs["start_ms"] > 0:
                ms = rs["start_ms"]
            else:
                try:
                    ms = int(round(float(rs.get("start_seconds") or 0.0) * 1000))
                except (TypeError, ValueError):
                    ms = 0
            if duration_s is not None and duration_s > 0:
                max_ms = max(prev_ms + 100, int(round(duration_s * 1000)) - 100)
                if ms <= prev_ms:
                    ms = min(prev_ms + 1000, max_ms)
                elif ms >= int(round(duration_s * 1000)):
                    ms = max_ms
            elif ms <= prev_ms:
                ms = prev_ms + 1000
            shot["start_ms"] = ms
            prev_ms = ms
        # Coerce non-canonical LLM speed/amplitude gracefully
        if shot["camera_chain"]["speed"] not in SPEED_ENUM:
            shot["camera_chain"]["speed"] = _coerce_enum_cue(
                shot["camera_chain"]["speed"], SPEED_ENUM,
                {"slow": "slow", "fast": "fast", "rapid": "fast", "normal": "normal", "medium": "normal"},
                "camera_speed", [],
            )
        if shot["camera_chain"]["amplitude"] not in AMPLITUDE_ENUM:
            shot["camera_chain"]["amplitude"] = _coerce_enum_cue(
                shot["camera_chain"]["amplitude"], AMPLITUDE_ENUM,
                {"small": "small", "subtle": "small", "large": "large", "wide": "large", "normal": "normal", "medium": "normal"},
                "camera_amplitude", [],
            )
        shots.append(shot)
    spec["shots"] = shots or [_empty_shot(1)]
    spec["overall_soundscape"] = _normalize_na(data.get("overall_soundscape") or data.get("sound_note") or "")
    spec["non_diegetic_music"] = _normalize_na(data.get("non_diegetic_music") or "")
    return validate_prompt_spec(spec)
