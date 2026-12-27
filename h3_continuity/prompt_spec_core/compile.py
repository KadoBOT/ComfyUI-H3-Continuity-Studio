"""Deterministic compiler from structured prompt_spec to H3 prompt text."""

from .normalize import _normalize_dialogue_item, _normalize_role, _normalize_slot
import re

from .constants import (
    CAMERA_PARTICIPLE_MAP,
    CAMERA_VERB_MAP,
    FEEL_MOVEMENTS,
    STATIC_MOVEMENTS,
)
from .normalize import (
    _compound_clause_lower,
    _resolve_movement_id,
    clean_line,
    clause_lower,
    format_clock_ms,
    normalize_prompt_spec,
    sentence,
    strip_end_punct,
)

def _format_dialogue_line(item: dict) -> str:
    """Verbatim mirror of h3_continuity/story_writer.py:2755-2790."""
    text = clean_line(item.get("text") or "")
    if not text:
        return ""
    norm = _normalize_dialogue_item(item)
    words = norm["text"]
    if norm["from_previous"] and not words.startswith("<scenetrans>"):
        words = "<scenetrans>" + words
    if norm["to_next"] and not words.endswith("<scenetrans>"):
        words += "<scenetrans>"
    elif norm["cutoff"] and not words.endswith("<cutoff>"):
        words += "<cutoff>"
    action = "says in an off-screen voiceover" if norm["voiceover"] else ("sings" if norm["singing"] else "says")
    lead = f"{norm['identity']} " if norm["identity"] else ""
    deliv = f", {norm['delivery']}," if norm["delivery"] else ""
    spoken = f"{lead}({','.join(norm['speakers'])}){deliv} {action}: <d>[{norm['language']}] {words}</d>"
    if norm["voiceover"]:
        spoken += " while the corresponding on-screen characters' lips remain completely closed."
    if norm["from_previous"] or norm["to_next"]:
        spoken += " The audio continues seamlessly across the cut."
    return spoken


def _compile_camera_movement(cam: dict) -> str:
    movement = clean_line(cam.get("movement") or "")
    direction = clean_line(cam.get("direction") or "")
    speed = clean_line(cam.get("speed") or "").lower()
    amplitude = clean_line(cam.get("amplitude") or "").lower()
    subject = clean_line(cam.get("subject_followed") or "")
    sec_move = clean_line(cam.get("secondary_movement") or "")
    sec_dir = clean_line(cam.get("secondary_direction") or "")

    move_lc = movement.lower()
    sec_lc = sec_move.lower()

    # Rule 3a: Static primary suppresses any secondary motion
    if move_lc in STATIC_MOVEMENTS:
        out = "The camera remains static"
        if subject:
            out += f", framing {strip_end_punct(subject)}"
        return out + "."

    # Rule 2: Orphan secondary movement promotes cleanly when primary is empty
    if not movement and sec_move:
        movement, direction = sec_move, sec_dir
        move_lc = sec_lc
        sec_move, sec_dir, sec_lc = "", "", ""
        if move_lc in STATIC_MOVEMENTS:
            out = "The camera remains static"
            if subject:
                out += f", framing {strip_end_punct(subject)}"
            return out + "."

    # Rule 3b: Suppress static secondary cleanly (lint flags both clash codes)
    if sec_lc in STATIC_MOVEMENTS:
        sec_move, sec_dir, sec_lc = "", "", ""

    # Rule 1: Single-move fast path (orphan secondary_direction ignored; frozen clause_lower preserves byte parity)
    if not sec_move:
        if not (movement or direction or speed or amplitude or subject):
            return ""
        if movement:
            if move_lc in CAMERA_VERB_MAP:
                lead = f"The camera {CAMERA_VERB_MAP[move_lc]}"
            elif move_lc.startswith(("the camera ", "camera ")):
                lead = strip_end_punct(movement)
            else:
                lead = f"The camera moves with {clause_lower(strip_end_punct(movement))}"
        else:
            lead = "The camera moves"

        parts = [lead]
        if direction:
            parts.append(f", {clause_lower(strip_end_punct(direction))}")
        if speed and amplitude:
            parts.append(f" at {speed} speed with {amplitude} amplitude")
        elif speed:
            parts.append(f" at {speed} speed")
        elif amplitude:
            parts.append(f" with {amplitude} amplitude")
        if subject and subject.lower() not in direction.lower():
            parts.append(f", following {strip_end_punct(subject)}")
        return "".join(parts) + "."

    # Rule 4: Feel-as-Primary + Spatial/Optical-as-Secondary auto-canonicalization
    if move_lc in FEEL_MOVEMENTS and sec_lc not in FEEL_MOVEMENTS:
        movement, direction, sec_move, sec_dir = sec_move, sec_dir, movement, direction
        move_lc, sec_lc = sec_lc, move_lc

    if move_lc in CAMERA_VERB_MAP:
        lead = f"The camera {CAMERA_VERB_MAP[move_lc]}"
    elif move_lc.startswith(("the camera ", "camera ")):
        lead = strip_end_punct(movement)
    else:
        lead = f"The camera moves with {_compound_clause_lower(strip_end_punct(movement))}"

    parts = [lead]
    if direction:
        parts.append(f", {_compound_clause_lower(strip_end_punct(direction))}")

    # Rule 6: Standard Primary + Feel Secondary
    if sec_lc in FEEL_MOVEMENTS:
        if speed and amplitude:
            parts.append(f"{',' if direction else ''} at {speed} speed with {amplitude} amplitude")
        elif speed:
            parts.append(f"{',' if direction else ''} at {speed} speed")
        elif amplitude:
            parts.append(f"{',' if direction else ''} with {amplitude} amplitude")
        if sec_dir:
            parts.append(f", with {_compound_clause_lower(strip_end_punct(sec_dir))}")
        else:
            parts.append(f", {CAMERA_PARTICIPLE_MAP[sec_lc]}")
        if subject and subject.lower() not in direction.lower() and subject.lower() not in sec_dir.lower():
            parts.append(f", following {strip_end_punct(subject)}")
        return "".join(parts) + "."

    # Rule 5: Standard Primary + Standard/Roll Secondary
    sec_phrase = CAMERA_PARTICIPLE_MAP.get(sec_lc) or f"while adding {_compound_clause_lower(strip_end_punct(sec_move))}"
    parts.append(f", {sec_phrase}" if direction else f" {sec_phrase}")
    if sec_dir:
        parts.append(f", {_compound_clause_lower(strip_end_punct(sec_dir))}")
    mod_sep = ", " if sec_dir else " "
    if speed and amplitude:
        parts.append(f"{mod_sep}at {speed} speed with {amplitude} amplitude")
    elif speed:
        parts.append(f"{mod_sep}at {speed} speed")
    elif amplitude:
        parts.append(f"{mod_sep}with {amplitude} amplitude")
    if subject and subject.lower() not in direction.lower() and subject.lower() not in sec_dir.lower():
        parts.append(f", following {strip_end_punct(subject)}")
    return "".join(parts) + "."


def _compile_shot(shot: dict, index: int, *, advanced: bool, is_full_ref: bool, clip_style: str, carry_ms: int) -> str:
    num = index + 1
    parts = []
    if num == 1:
        parts.append("[Shot 1]")
    else:
        clock = format_clock_ms(int(shot.get("start_ms", 0)) + int(carry_ms))
        trans = clean_line(shot.get("transition") or "").lower()
        if trans == "cut":
            parts.append(f"[Shot {num}] At {clock}, the camera cuts to a new shot.")
        elif trans == "continue":
            parts.append(f"[Shot {num}] At {clock}, the view continues without a cut.")
        else:
            parts.append(f"[Shot {num}] At {clock},")

    # 1. Shot style (Shot 1 inherits clip_style in base mode if shot.style empty)
    shot_style = clean_line(shot.get("style") or "")
    if not shot_style and num == 1 and not is_full_ref and clip_style:
        shot_style = clip_style
    if shot_style:
        parts.append(sentence(shot_style))

    # 2. Composition
    comp = shot.get("composition") or {}
    shot_size = clean_line(comp.get("shot_size") or "")
    framing = clean_line(comp.get("framing") or "")
    if shot_size and framing:
        if framing.lower().startswith(shot_size.lower()):
            parts.append(sentence(framing))
        else:
            parts.append(f"{strip_end_punct(shot_size)}, {clause_lower(strip_end_punct(framing))}.")
    elif shot_size:
        parts.append(sentence(shot_size))
    elif framing:
        parts.append(sentence(framing))

    # 3. Subject state
    state = shot.get("subject_state") or {}
    state_order = ("summary", "posture", "gaze", "expression", "hands", "breathing") if advanced else ("summary",)
    for key in state_order:
        val = sentence(state.get(key) or "")
        if val:
            parts.append(val)

    # 4. Action chain
    act = shot.get("action_chain") or {}
    if advanced:
        for key in ("initial_state", "trigger", "primary_action"):
            val = sentence(act.get(key) or "")
            if val:
                parts.append(val)
        for extra in act.get("additional_actions") or ():
            val = sentence(extra)
            if val:
                parts.append(val)
        for key in ("displacement", "contact_or_reaction", "final_state"):
            val = sentence(act.get(key) or "")
            if val:
                parts.append(val)
    else:
        val = sentence(act.get("primary_action") or "")
        if val:
            parts.append(val)
        for extra in act.get("additional_actions") or ():
            val = sentence(extra)
            if val:
                parts.append(val)

    # 5. Camera chain (always compiled in full)
    cam = shot.get("camera_chain") or {}
    pos = sentence(cam.get("position") or "")
    if pos:
        parts.append(pos)
    move_line = _compile_camera_movement(cam)
    if move_line:
        parts.append(move_line)
    focus = sentence(cam.get("focus") or "")
    if focus:
        parts.append(focus)
    dof = sentence(cam.get("depth_of_field") or "")
    if dof:
        parts.append(dof)

    # 6. Environment & physical feedback (advanced only)
    if advanced:
        env = shot.get("environment_feedback") or {}
        phys = sentence(env.get("physical_response") or "")
        if phys:
            parts.append(phys)
        for eff in env.get("effects") or ():
            clauses = [strip_end_punct(eff.get(k) or "") for k in ("trigger", "effect", "motion", "response")]
            clauses = [c for c in clauses if c]
            if clauses:
                joined = clauses[0]
                if len(clauses) > 1:
                    joined += ", " + ", ".join(clause_lower(c) for c in clauses[1:])
                parts.append(joined + ".")

    # 7. Lighting
    light = shot.get("lighting") or {}
    light_order = ("lighting", "light_direction", "colour_contrast", "reflections", "atmosphere", "materials") if advanced else ("lighting",)
    for key in light_order:
        val = sentence(light.get(key) or "")
        if val:
            parts.append(val)

    # 8. Continuity (advanced only)
    if advanced:
        cont = shot.get("continuity") or {}
        for key in ("continuity", "recovery"):
            val = sentence(cont.get(key) or "")
            if val:
                parts.append(val)

    # 9. Dialogue (verbatim H3 format, no Dialogue: cue prefix)
    for dlg in shot.get("dialogue") or ():
        line = _format_dialogue_line(dlg)
        if line:
            parts.append(line)

    # 10. Diegetic sound (no Scene sound: cue prefix)
    sound = sentence(shot.get("scene_sound") or "")
    if sound:
        parts.append(sound)

    return " ".join(parts).strip()


def compile_prompt_spec(spec: dict, *, carry_ms: int = 0) -> str:
    norm = normalize_prompt_spec(spec)
    advanced = bool(norm["advanced"])

    def_lines = []
    for item in norm["subject_definitions"]:
        desc = clean_line(item.get("description") or "")
        target = clean_line(item.get("target") or "")
        if not (target and desc):
            continue
        desc = re.sub(r"^is\s+", "", desc, flags=re.I).strip()
        src_parts = []
        for src in item.get("sources") or ():
            slot = _normalize_slot(src.get("slot") or "")
            role = _normalize_role(src.get("role") or "")
            if not slot:
                continue
            src_parts.append(f"; {role} reference: @{slot}" if role else f"; reference: @{slot}")
        def_lines.append(f"{target} is {desc}{''.join(src_parts)}")

    tasks = [clean_line(t) for t in norm["task_types"] if clean_line(t)]
    summary_body = clean_line(norm["summary"])
    summary_line = ""
    if tasks or summary_body:
        prefix = f"[{' + '.join(tasks)}] " if tasks else ""
        summary_line = f"{prefix}{summary_body}".strip()

    ret_lines = []
    for item in norm["retention_analysis"]:
        target = clean_line(item.get("target") or "")
        rel = clean_line(item.get("relationship") or "")
        if not (target and rel):
            continue
        shot_nums = sorted({int(n) for n in (item.get("shots") or ()) if type(n) is int and n >= 1})
        scope = clean_line(item.get("scope") or "")
        detail = clean_line(item.get("detail") or "")
        shots_str = ", ".join(f"[Shot {n}]" for n in shot_nums)
        if shots_str:
            where = f"{'appears in ' if target.startswith('<Subject ') else ''}{shots_str}{' ' + scope if scope else ''}".strip()
        else:
            where = scope
        where_part = f" ({where})" if where else ""
        detail_part = f" - {detail}" if detail else ""
        ret_lines.append(f"{target}{where_part}: {rel}{detail_part}")

    mode = norm["mode"]
    if mode == "full_ref":
        is_full_ref = True
    elif mode == "base":
        is_full_ref = False
    else:
        # alignment alone NEVER forces full_ref
        is_full_ref = bool(def_lines or summary_line or ret_lines)

    visual_key = "detailed_description" if is_full_ref else "integrated_multimodal_description"
    clip_style = clean_line(norm["style"])

    shot_lines = [
        _compile_shot(s, i, advanced=advanced, is_full_ref=is_full_ref, clip_style=clip_style, carry_ms=carry_ms)
        for i, s in enumerate(norm["shots"])
    ]
    visual_parts = []
    if is_full_ref and clip_style:
        visual_parts.append(sentence(clip_style))
    visual_parts.extend(shot_lines)

    sections = []
    if norm["alignment"]:
        sections.append("\n".join(norm["alignment"]))
    if def_lines:
        sections.append("subject_definitions:\n" + "\n".join(def_lines))
    if is_full_ref and summary_line:
        sections.append("summary:\n" + summary_line)
    if ret_lines:
        sections.append("retention_analysis:\n" + "\n".join(ret_lines))
    sections.append(f"{visual_key}:\n" + "\n".join(visual_parts))
    sections.append("overall_soundscape:\n" + (clean_line(norm["overall_soundscape"]) or "N/A"))
    sections.append("non_diegetic_music:\n" + (clean_line(norm["non_diegetic_music"]) or "N/A"))
    return "\n\n".join(sections)

