"""Non-blocking lint checks for structured prompt specifications."""

import re
from .constants import (
    HIGH_FRAMING_IDS,
    LOW_FRAMING_IDS,
    STATIC_MOVEMENTS,
    _DEEP_DOF_RE,
    _DEEP_FOCUS_RE,
    _DIEGETIC_CRACKLE,
    _FX_CLAUSE_BREAK,
    _FX_CONTRAST,
    _FX_FINITE_VERB,
    _FX_NEGATION,
    _FX_NONVISUAL_NO,
    _HIGH_FRAMING_RE,
    _HIGH_POSITION_RE,
    _LOW_FRAMING_RE,
    _LOW_POSITION_RE,
    _NON_CAMERA_FIELD_CAMERA_RE,
    _SCREEN_FX_PATTERNS,
    _SHALLOW_DOF_RE,
    _SHALLOW_FOCUS_RE,
    _SUBJECT_TAG_RE,
    _SUMMARY_CAMERA_RE,
)
from .normalize import _resolve_movement_id, can_combine_movements, clean_line, normalize_prompt_spec

def _fx_negated(text: str, start: int) -> bool:
    breaks = list(_FX_CLAUSE_BREAK.finditer(text, 0, start))
    boundary = breaks[-1].end() if breaks else 0
    prefix = re.sub(r"\s+", " ", text[boundary:start])
    matches = list(_FX_NEGATION.finditer(prefix))
    if not matches:
        return False
    neg = matches[-1]
    between = prefix[neg.end():].strip()
    if _FX_CONTRAST.search(between):
        return False
    if "," not in between:
        return len(re.findall(r"[\w-]+", between)) <= 6
    if _FX_FINITE_VERB.search(between):
        return False
    items = [part.strip() for part in re.split(r",|\band\b|\bor\b", between, flags=re.I) if part.strip()]
    if not items:
        return False
    if neg.group(0).strip().lower() == "no" and _FX_NONVISUAL_NO.match(items[0]):
        return False
    return all(len(re.findall(r"[\w-]+", item)) <= 6 for item in items)


def _fx_hits(text: str) -> dict[str, str]:
    found = {}
    for token, pattern in _SCREEN_FX_PATTERNS:
        for match in pattern.finditer(text):
            if _fx_negated(text, match.start()):
                continue
            if token == "crackle":
                window = text[max(0, match.start() - 28):min(len(text), match.end() + 28)]
                if _DIEGETIC_CRACKLE.search(window):
                    continue
            found.setdefault(token, match.group(0))
            break
    return found


def _iter_leaf_strings(spec: dict):
    yield None, "style", spec.get("style") or ""
    yield None, "summary", spec.get("summary") or ""
    yield None, "overall_soundscape", spec.get("overall_soundscape") or ""
    yield None, "non_diegetic_music", spec.get("non_diegetic_music") or ""
    for i, shot in enumerate(spec.get("shots") or ()):
        shot_num = i + 1
        prefix = f"shots[{i}]"
        yield shot_num, f"{prefix}.style", shot.get("style") or ""
        yield shot_num, f"{prefix}.scene_sound", shot.get("scene_sound") or ""
        for grp in ("composition", "subject_state", "camera_chain", "lighting", "continuity"):
            obj = shot.get(grp) or {}
            for key, val in obj.items():
                if key in ("framing_id", "movement_id", "variant_id", "secondary_movement_id", "secondary_variant_id"):
                    continue
                yield shot_num, f"{prefix}.{grp}.{key}", val or ""
        act = shot.get("action_chain") or {}
        for key in ("initial_state", "trigger", "primary_action", "displacement", "contact_or_reaction", "final_state"):
            yield shot_num, f"{prefix}.action_chain.{key}", act.get(key) or ""
        for j, extra in enumerate(act.get("additional_actions") or ()):
            yield shot_num, f"{prefix}.action_chain.additional_actions[{j}]", extra or ""
        env = shot.get("environment_feedback") or {}
        yield shot_num, f"{prefix}.environment_feedback.physical_response", env.get("physical_response") or ""
        for j, eff in enumerate(env.get("effects") or ()):
            for key in ("trigger", "effect", "motion", "response"):
                yield shot_num, f"{prefix}.environment_feedback.effects[{j}].{key}", eff.get(key) or ""
        for j, dlg in enumerate(shot.get("dialogue") or ()):
            yield shot_num, f"{prefix}.dialogue[{j}].identity", dlg.get("identity") or ""
            yield shot_num, f"{prefix}.dialogue[{j}].delivery", dlg.get("delivery") or ""
            yield shot_num, f"{prefix}.dialogue[{j}].text", dlg.get("text") or ""


def _iter_non_camera_strings(spec: dict):
    yield None, "style", spec.get("style") or ""
    for i, item in enumerate(spec.get("subject_definitions") or ()):
        yield None, f"subject_definitions[{i}].description", item.get("description") or ""
    for i, item in enumerate(spec.get("retention_analysis") or ()):
        yield None, f"retention_analysis[{i}].detail", item.get("detail") or ""
    yield None, "overall_soundscape", spec.get("overall_soundscape") or ""
    yield None, "non_diegetic_music", spec.get("non_diegetic_music") or ""
    for i, shot in enumerate(spec.get("shots") or ()):
        shot_num = i + 1
        prefix = f"shots[{i}]"
        yield shot_num, f"{prefix}.style", shot.get("style") or ""
        state = shot.get("subject_state") or {}
        for key in ("summary", "gaze", "expression", "breathing", "posture", "hands"):
            yield shot_num, f"{prefix}.subject_state.{key}", state.get(key) or ""
        act = shot.get("action_chain") or {}
        for key in ("initial_state", "trigger", "primary_action"):
            yield shot_num, f"{prefix}.action_chain.{key}", act.get(key) or ""
        for j, extra in enumerate(act.get("additional_actions") or ()):
            yield shot_num, f"{prefix}.action_chain.additional_actions[{j}]", extra or ""
        for key in ("displacement", "contact_or_reaction", "final_state"):
            yield shot_num, f"{prefix}.action_chain.{key}", act.get(key) or ""
        env = shot.get("environment_feedback") or {}
        yield shot_num, f"{prefix}.environment_feedback.physical_response", env.get("physical_response") or ""
        for j, eff in enumerate(env.get("effects") or ()):
            for key in ("trigger", "effect", "motion", "response"):
                yield shot_num, f"{prefix}.environment_feedback.effects[{j}].{key}", eff.get(key) or ""
        light = shot.get("lighting") or {}
        for key in ("lighting", "light_direction", "colour_contrast", "reflections", "atmosphere", "materials"):
            yield shot_num, f"{prefix}.lighting.{key}", light.get(key) or ""
        cont = shot.get("continuity") or {}
        for key in ("continuity", "recovery"):
            yield shot_num, f"{prefix}.continuity.{key}", cont.get(key) or ""
        yield shot_num, f"{prefix}.scene_sound", shot.get("scene_sound") or ""


def lint_prompt_spec(spec: dict, *, allowed_context: str = "", shared_prompt: str = "") -> list[dict]:
    norm = normalize_prompt_spec(spec)
    warnings = []

    # 1. Summary camera leak
    if norm["summary"] and _SUMMARY_CAMERA_RE.search(norm["summary"]):
        m = _SUMMARY_CAMERA_RE.search(norm["summary"])
        warnings.append({
            "code": "summary_camera_leak",
            "severity": "warning",
            "shot": None,
            "path": "summary",
            "message": f"Summary contains camera framing/movement phrasing ({m.group(0)!r}); keep summary camera-free so shot camera edits never contradict it.",
        })

    # Per-shot checks
    for i, shot in enumerate(norm["shots"]):
        shot_num = i + 1
        comp = shot["composition"]
        cam = shot["camera_chain"]

        # 2. Camera height clash
        low_framing = (comp["framing_id"] in LOW_FRAMING_IDS) or bool(_LOW_FRAMING_RE.search(comp["framing"]))
        high_framing = (comp["framing_id"] in HIGH_FRAMING_IDS) or bool(_HIGH_FRAMING_RE.search(comp["framing"]))
        high_pos = bool(_HIGH_POSITION_RE.search(cam["position"]))
        low_pos = bool(_LOW_POSITION_RE.search(cam["position"]))
        if low_framing and high_pos:
            warnings.append({
                "code": "camera_height_clash",
                "severity": "warning",
                "shot": shot_num,
                "path": f"shots[{i}].camera_chain.position",
                "message": f"Shot {shot_num} framing implies a low angle ({comp['framing'] or comp['framing_id']!r}), but Camera position specifies an elevated/aerial placement ({cam['position']!r}).",
            })
        elif high_framing and low_pos:
            warnings.append({
                "code": "camera_height_clash",
                "severity": "warning",
                "shot": shot_num,
                "path": f"shots[{i}].camera_chain.position",
                "message": f"Shot {shot_num} framing implies a high/overhead angle ({comp['framing'] or comp['framing_id']!r}), but Camera position specifies a low/ground placement ({cam['position']!r}).",
            })

        # 3. DoF vs Focus clash
        dof = cam["depth_of_field"]
        focus = cam["focus"]
        if (_DEEP_DOF_RE.search(dof) and _SHALLOW_FOCUS_RE.search(focus)) or (_SHALLOW_DOF_RE.search(dof) and _DEEP_FOCUS_RE.search(focus)):
            warnings.append({
                "code": "dof_focus_clash",
                "severity": "warning",
                "shot": shot_num,
                "path": f"shots[{i}].camera_chain.depth_of_field",
                "message": f"Shot {shot_num} Depth of field ({dof!r}) conflicts with Focus ({focus!r}).",
            })

        # 4. Static camera motion clash & 2-axis camera compatibility clash
        primary_is_static = cam["movement"].lower() in STATIC_MOVEMENTS
        sec_is_static = cam["secondary_movement"].lower() in STATIC_MOVEMENTS
        has_primary = bool(cam["movement_id"] or cam["movement"])
        has_secondary = bool(cam["secondary_movement_id"] or cam["secondary_movement"])
        if primary_is_static and (
            cam["direction"] or cam["speed"] or cam["amplitude"]
            or cam["secondary_movement"] or cam["secondary_movement_id"] or cam["secondary_direction"]
        ):
            warnings.append({
                "code": "static_camera_motion_clash",
                "severity": "warning",
                "shot": shot_num,
                "path": f"shots[{i}].camera_chain.movement",
                "message": f"Shot {shot_num} uses static camera ('{cam['movement']}') while motion direction/speed/amplitude is also set.",
            })
        elif sec_is_static and has_primary and not primary_is_static:
            warnings.append({
                "code": "static_camera_motion_clash",
                "severity": "warning",
                "shot": shot_num,
                "path": f"shots[{i}].camera_chain.movement",
                "message": f"Shot {shot_num} pairs moving camera ('{cam['movement'] or cam['movement_id']}') with static secondary movement ('{cam['secondary_movement']}').",
            })

        if has_primary and has_secondary and not primary_is_static:
            pri_key = cam["movement_id"] or cam["movement"]
            sec_key = cam["secondary_movement_id"] or cam["secondary_movement"]
            ok, reason = can_combine_movements(pri_key, sec_key)
            if not ok:
                sec_lbl = cam["secondary_movement"] or cam["secondary_movement_id"]
                pri_lbl = cam["movement"] or cam["movement_id"]
                warnings.append({
                    "code": "camera_axis_clash",
                    "severity": "warning",
                    "shot": shot_num,
                    "path": f"shots[{i}].camera_chain.secondary_movement",
                    "message": f"Shot {shot_num} secondary camera movement ('{sec_lbl}') conflicts with primary movement ('{pri_lbl}'): {reason}.",
                })

    # 5. Unsolicited screen-FX (CFG=1)
    allowed_fx = set(_fx_hits(allowed_context or ""))
    seen_fx = set()
    for shot_num, path, text in _iter_leaf_strings(norm):
        if not text:
            continue
        for token, matched in _fx_hits(text).items():
            if token in allowed_fx or (path, token) in seen_fx:
                continue
            seen_fx.add((path, token))
            warnings.append({
                "code": "unsolicited_screen_fx",
                "severity": "warning",
                "shot": shot_num,
                "path": path,
                "token": token,
                "match": matched,
                "message": f"Unsolicited screen-FX trigger {matched!r} ({token}) at {path}; under CFG=1 this can introduce spontaneous vignette, grain, crackle, or overlays.",
            })

    # 6. Unbound <Subject N> references
    defined_subjects = {
        d["target"]
        for d in norm["subject_definitions"]
        if isinstance(d.get("target"), str) and d["target"].startswith("<Subject ")
    }
    defined_subjects.update(_SUBJECT_TAG_RE.findall(shared_prompt or ""))
    seen_unbound = set()
    for shot_num, path, text in _iter_leaf_strings(norm):
        if not text:
            continue
        for tag in _SUBJECT_TAG_RE.findall(text):
            if tag not in defined_subjects and (path, tag) not in seen_unbound:
                seen_unbound.add((path, tag))
                warnings.append({
                    "code": "unbound_subject_ref",
                    "severity": "warning",
                    "shot": shot_num,
                    "path": path,
                    "subject": tag,
                    "message": f"{tag} referenced at {path} is not defined in subject_definitions or shared timeline prompt.",
                })

    # 7. Non-camera field camera leak (at most 1 warning per path; skips summary, composition, camera_chain, dialogue)
    seen_camera_leak = set()
    for shot_num, path, text in _iter_non_camera_strings(norm):
        if not text or path in seen_camera_leak:
            continue
        m = _NON_CAMERA_FIELD_CAMERA_RE.search(text)
        if not m:
            continue
        seen_camera_leak.add(path)
        matched = m.group(0)
        warnings.append({
            "code": "non_camera_field_camera_leak",
            "severity": "warning",
            "shot": shot_num,
            "path": path,
            "match": matched,
            "message": f"Non-camera field {path} contains camera/framing/lens phrasing ('{matched}'); move camera, lens, and focus wording into composition or camera_chain so camera edits never contradict this field.",
        })

    return warnings

