"""Schema validation for structured prompt specifications."""

from .normalize import normalize_prompt_spec
from .constants import (
    AMPLITUDE_ENUM,
    MODE_ENUM,
    SPEED_ENUM,
    TRANSITION_ENUM,
    _ACTION_KEYS,
    _CAMERA_KEYS,
    _COMP_KEYS,
    _CONTINUITY_KEYS,
    _DIALOGUE_KEYS,
    _EFFECT_KEYS,
    _ENV_KEYS,
    _LIGHTING_KEYS,
    _RETENTION_KEYS,
    _SHOT_KEYS,
    _SOURCE_KEYS,
    _STATE_KEYS,
    _SUBJECT_DEF_KEYS,
    _TOP_KEYS,
)
from .normalize import can_combine_movements, clean_line

def _check_keys(obj: dict, allowed: frozenset[str], path: str) -> None:
    extra = sorted(set(obj.keys()) - allowed)
    if extra:
        raise ValueError(f"{path} has unknown key(s): {', '.join(extra)}")


def _check_catalog_id(value, path: str) -> None:
    if value is None:
        return
    if not isinstance(value, str):
        raise ValueError(f"{path} must be a string")
    if len(value.strip()) > 64:
        raise ValueError(f"{path} must be at most 64 characters")


def validate_prompt_spec(spec: dict, *, strict_keys: bool = True) -> dict:
    if not isinstance(spec, dict):
        raise ValueError("prompt_spec must be a JSON object")
    version = spec.get("version")
    if type(version) is not int or version != 1:
        raise ValueError("prompt_spec.version must be 1")
    if strict_keys:
        _check_keys(spec, _TOP_KEYS, "prompt_spec")
    if "advanced" in spec and type(spec["advanced"]) is not bool:
        raise ValueError("prompt_spec.advanced must be a boolean")
    mode = spec.get("mode", "auto")
    if not isinstance(mode, str) or mode.lower() not in MODE_ENUM:
        raise ValueError(f"prompt_spec.mode must be one of {', '.join(MODE_ENUM)}")
    if "subject_definitions" in spec:
        if not isinstance(spec["subject_definitions"], list):
            raise ValueError("prompt_spec.subject_definitions must be a list")
        for i, item in enumerate(spec["subject_definitions"]):
            if not isinstance(item, dict):
                raise ValueError(f"prompt_spec.subject_definitions[{i}] must be an object")
            if strict_keys:
                _check_keys(item, _SUBJECT_DEF_KEYS, f"prompt_spec.subject_definitions[{i}]")
            if "sources" in item:
                if not isinstance(item["sources"], list):
                    raise ValueError(f"prompt_spec.subject_definitions[{i}].sources must be a list")
                for j, src in enumerate(item["sources"]):
                    if not isinstance(src, dict):
                        raise ValueError(f"prompt_spec.subject_definitions[{i}].sources[{j}] must be an object")
                    if strict_keys:
                        _check_keys(src, _SOURCE_KEYS, f"prompt_spec.subject_definitions[{i}].sources[{j}]")
    if "retention_analysis" in spec:
        if not isinstance(spec["retention_analysis"], list):
            raise ValueError("prompt_spec.retention_analysis must be a list")
        for i, item in enumerate(spec["retention_analysis"]):
            if not isinstance(item, dict):
                raise ValueError(f"prompt_spec.retention_analysis[{i}] must be an object")
            if strict_keys:
                _check_keys(item, _RETENTION_KEYS, f"prompt_spec.retention_analysis[{i}]")

    raw_shots = spec.get("shots")
    if not isinstance(raw_shots, list) or not raw_shots:
        raise ValueError("prompt_spec.shots must be a non-empty list")
    prev_ms = -1
    for i, raw_shot in enumerate(raw_shots):
        sp = f"prompt_spec.shots[{i}]"
        if not isinstance(raw_shot, dict):
            raise ValueError(f"{sp} must be an object")
        if strict_keys:
            _check_keys(raw_shot, _SHOT_KEYS, sp)
        start_ms = raw_shot.get("start_ms", 0)
        if type(start_ms) is not int or start_ms < 0:
            raise ValueError(f"{sp}.start_ms must be a non-negative integer")
        if i == 0 and start_ms != 0:
            raise ValueError("prompt_spec.shots[0].start_ms must be 0")
        if i > 0 and start_ms <= prev_ms:
            raise ValueError(f"{sp}.start_ms must strictly increase")
        prev_ms = start_ms
        trans = raw_shot.get("transition", "")
        if not isinstance(trans, str) or trans.strip().lower() not in TRANSITION_ENUM:
            raise ValueError(f"{sp}.transition must be '', 'cut', or 'continue'")

        for field_name, allowed in (
            ("composition", _COMP_KEYS),
            ("subject_state", _STATE_KEYS),
            ("action_chain", _ACTION_KEYS),
            ("camera_chain", _CAMERA_KEYS),
            ("environment_feedback", _ENV_KEYS),
            ("lighting", _LIGHTING_KEYS),
            ("continuity", _CONTINUITY_KEYS),
        ):
            sub = raw_shot.get(field_name)
            if sub is not None:
                if not isinstance(sub, dict):
                    raise ValueError(f"{sp}.{field_name} must be an object")
                if strict_keys:
                    _check_keys(sub, allowed, f"{sp}.{field_name}")

        comp = raw_shot.get("composition") or {}
        _check_catalog_id(comp.get("framing_id"), f"{sp}.composition.framing_id")

        cam = raw_shot.get("camera_chain") or {}
        _check_catalog_id(cam.get("movement_id"), f"{sp}.camera_chain.movement_id")
        _check_catalog_id(cam.get("variant_id"), f"{sp}.camera_chain.variant_id")
        _check_catalog_id(cam.get("secondary_movement_id"), f"{sp}.camera_chain.secondary_movement_id")
        _check_catalog_id(cam.get("secondary_variant_id"), f"{sp}.camera_chain.secondary_variant_id")
        spd = cam.get("speed", "")
        if not isinstance(spd, str) or spd.strip().lower() not in SPEED_ENUM:
            raise ValueError(f"{sp}.camera_chain.speed must be one of slow, normal, fast or empty")
        amp = cam.get("amplitude", "")
        if not isinstance(amp, str) or amp.strip().lower() not in AMPLITUDE_ENUM:
            raise ValueError(f"{sp}.camera_chain.amplitude must be one of small, normal, large or empty")

        env = raw_shot.get("environment_feedback") or {}
        if "effects" in env:
            if not isinstance(env["effects"], list):
                raise ValueError(f"{sp}.environment_feedback.effects must be a list")
            for j, eff in enumerate(env["effects"]):
                if not isinstance(eff, dict):
                    raise ValueError(f"{sp}.environment_feedback.effects[{j}] must be an object")
                if strict_keys:
                    _check_keys(eff, _EFFECT_KEYS, f"{sp}.environment_feedback.effects[{j}]")

        if "dialogue" in raw_shot:
            if not isinstance(raw_shot["dialogue"], list):
                raise ValueError(f"{sp}.dialogue must be a list")
            for j, dlg in enumerate(raw_shot["dialogue"]):
                if not isinstance(dlg, dict):
                    raise ValueError(f"{sp}.dialogue[{j}] must be an object")
                if strict_keys:
                    _check_keys(dlg, _DIALOGUE_KEYS, f"{sp}.dialogue[{j}]")

    return normalize_prompt_spec(spec)

