"""Raw prompt parser, patcher, and timeline prompt synchronization."""

from .lint import lint_prompt_spec
from .normalize import strip_end_punct
from .validate import validate_prompt_spec
import copy
import re

from .compile import compile_prompt_spec
from .constants import (
    AMPLITUDE_ENUM,
    FEATURE,
    SPEED_ENUM,
    _AUDIO_TAILS,
    _CLOCK_RE,
    _CONT_TRANS_RE,
    _CUE_PATTERNS,
    _CUT_TRANS_RE,
    _DEFINITION_RE,
    _DIALOGUE_TAG_RE,
    _HEADER_RE,
    _RETENTION_RE,
    _SECTION_NAMES,
    _SHOT_RE,
    _SOURCE_RE,
    _SPEECH_RE,
    _VOICEOVER_TAIL_RE,
)
from .normalize import (
    _empty_shot,
    _normalize_na,
    _normalize_role,
    _normalize_slot,
    clean_line,
    create_empty_prompt_spec,
    normalize_prompt_spec,
)

def _coerce_enum_cue(val: str, enum_vals: tuple[str, ...], aliases: dict[str, str], label: str, notes: list[str]) -> str:
    clean = clean_line(val).lower()
    if not clean:
        return ""
    if clean in enum_vals:
        return clean
    for k, target in aliases.items():
        if k in clean:
            return target
    notes.append(f"Ignored non-canonical {label} value {val!r} during conversion.")
    return ""


def _parse_dialogue_string(text: str) -> dict | None:
    raw = clean_line(text)
    if not raw:
        return None
    m = _SPEECH_RE.search(raw)
    if not m:
        return None
    identity = clean_line(m.group(1) or "")
    speakers = [s.strip().upper() for s in m.group(2).split(",") if s.strip()]
    delivery = clean_line(m.group(3) or "").rstrip(".")
    verb = m.group(4).lower()
    language = clean_line(m.group(5) or "English") or "English"
    words = m.group(6).strip()
    from_prev = words.startswith("<scenetrans>")
    if from_prev:
        words = words[len("<scenetrans>"):].lstrip()
    to_next = words.endswith("<scenetrans>")
    if to_next:
        words = words[:-len("<scenetrans>")].rstrip()
    cutoff = (not to_next) and words.endswith("<cutoff>")
    if cutoff:
        words = words[:-len("<cutoff>")].rstrip()
    return {
        "speakers": speakers or ["S1"],
        "identity": identity,
        "language": language,
        "text": words,
        "delivery": delivery,
        "voiceover": "voiceover" in verb,
        "singing": verb == "sings",
        "from_previous": from_prev,
        "to_next": to_next,
        "cutoff": cutoff,
    }


def _split_raw_sections(source: str):
    dialogue_spans = [m.span() for m in _DIALOGUE_TAG_RE.finditer(source)]
    headers = []
    for m in _HEADER_RE.finditer(source):
        if any(a <= m.start() < b for a, b in dialogue_spans):
            continue
        headers.append((m.start(), m.end(), m.group(1)))
    if not any(name in _SECTION_NAMES for _, _, name in headers):
        return None
    counts = {}
    for _, _, name in headers:
        counts[name] = counts.get(name, 0) + 1
    out = []
    if source[:headers[0][0]].strip():
        out.append(("alignment", source[:headers[0][0]].strip()))
    for i, (start, end, name) in enumerate(headers):
        next_start = headers[i + 1][0] if i + 1 < len(headers) else len(source)
        key = name if (name in _SECTION_NAMES and counts[name] == 1) else "existing"
        body = source[end:next_start].strip() if key != "existing" else source[start:next_start].strip()
        out.append((key, body))
    return out


def _parse_shot_block(body: str, shot_num: int, *, carry_ms: int, notes: list[str], dropped_narratives: list[dict], unparsed_prose_shots: list[int]) -> dict:
    shot = _empty_shot(shot_num)
    rest = body.strip()
    if shot_num > 1:
        cm = _CLOCK_RE.match(rest)
        if cm:
            native_ms = (int(cm.group(1)) * 60 + int(cm.group(2))) * 1000 + int(cm.group(3))
            shot["start_ms"] = max(0, native_ms - int(carry_ms))
            rest = rest[cm.end():].lstrip()
        if _CUT_TRANS_RE.match(rest):
            shot["transition"] = "cut"
            rest = _CUT_TRANS_RE.sub("", rest, count=1).lstrip()
        elif _CONT_TRANS_RE.match(rest):
            shot["transition"] = "continue"
            rest = _CONT_TRANS_RE.sub("", rest, count=1).lstrip()
    else:
        rest = _CLOCK_RE.sub("", rest, count=1).lstrip()

    # Locate all recognized cue starts outside <d>...</d>
    dialogue_spans = [m.span() for m in _DIALOGUE_TAG_RE.finditer(rest)]
    cue_hits = []
    for key, pat in _CUE_PATTERNS:
        for m in pat.finditer(rest):
            if any(a <= m.start() < b for a, b in dialogue_spans):
                continue
            idx_str = m.group(1) if m.lastindex else None
            cue_hits.append((m.start(), m.end(), key, int(idx_str) if idx_str else None))
    cue_hits.sort(key=lambda item: item[0])

    leading_narrative = rest[:cue_hits[0][0]].strip() if cue_hits else rest.strip()
    # Extract inline speech lines from leading_narrative
    if leading_narrative:
        cleaned_chunks = []
        cursor = 0
        for sm in _SPEECH_RE.finditer(leading_narrative):
            # Look back to include any leading identity on the same line/sentence
            parsed_dlg = _parse_dialogue_string(sm.group(0))
            if parsed_dlg:
                shot["dialogue"].append(parsed_dlg)
                end_pos = sm.end()
                tail = leading_narrative[end_pos:]
                vm = _VOICEOVER_TAIL_RE.match(tail)
                if vm:
                    end_pos += vm.end()
                    tail = leading_narrative[end_pos:]
                for atail in _AUDIO_TAILS:
                    if tail.startswith(atail):
                        end_pos += len(atail)
                        break
                before = leading_narrative[cursor:sm.start()].strip()
                if before:
                    cleaned_chunks.append(before)
                cursor = end_pos
        after = leading_narrative[cursor:].strip()
        if after:
            cleaned_chunks.append(after)
        leading_narrative = " ".join(cleaned_chunks).strip()

    actions_list = []
    effects_by_num = {}
    contact_val = ""
    reaction_val = ""
    has_structured_visual_cue = False

    for ci, (cstart, cend, key, num) in enumerate(cue_hits):
        next_start = cue_hits[ci + 1][0] if ci + 1 < len(cue_hits) else len(rest)
        val = clean_line(rest[cend:next_start])
        if not val:
            continue
        if key == "style":
            shot["style"] = val
        elif key == "composition":
            shot["composition"]["framing"] = val
            has_structured_visual_cue = True
        elif key == "shot_size":
            shot["composition"]["shot_size"] = val
            has_structured_visual_cue = True
        elif key == "initial_state":
            shot["action_chain"]["initial_state"] = val
            has_structured_visual_cue = True
        elif key == "trigger":
            shot["action_chain"]["trigger"] = val
            has_structured_visual_cue = True
        elif key == "action":
            actions_list.append((num if num is not None else len(actions_list) + 1, val))
            has_structured_visual_cue = True
        elif key == "contact":
            contact_val = val
            has_structured_visual_cue = True
        elif key == "reaction":
            reaction_val = val
            has_structured_visual_cue = True
        elif key == "end_state":
            shot["action_chain"]["final_state"] = val
            has_structured_visual_cue = True
        elif key == "camera_position":
            shot["camera_chain"]["position"] = val
            has_structured_visual_cue = True
        elif key == "camera_movement":
            shot["camera_chain"]["movement"] = val
            has_structured_visual_cue = True
        elif key == "camera_direction":
            shot["camera_chain"]["direction"] = val
            has_structured_visual_cue = True
        elif key == "camera_speed":
            shot["camera_chain"]["speed"] = _coerce_enum_cue(
                val, SPEED_ENUM, {"slow": "slow", "fast": "fast", "rapid": "fast", "normal": "normal", "medium": "normal", "moderate": "normal"},
                "camera_speed", notes,
            )
            has_structured_visual_cue = True
        elif key == "camera_amplitude":
            shot["camera_chain"]["amplitude"] = _coerce_enum_cue(
                val, AMPLITUDE_ENUM, {"small": "small", "subtle": "small", "large": "large", "wide": "large", "normal": "normal", "medium": "normal", "moderate": "normal"},
                "camera_amplitude", notes,
            )
            has_structured_visual_cue = True
        elif key == "camera_subject":
            shot["camera_chain"]["subject_followed"] = val
            has_structured_visual_cue = True
        elif key == "focus":
            shot["camera_chain"]["focus"] = val
            has_structured_visual_cue = True
        elif key == "depth_of_field":
            shot["camera_chain"]["depth_of_field"] = val
            has_structured_visual_cue = True
        elif key in ("effect_trigger", "effect", "effect_motion", "effect_response"):
            eff = effects_by_num.setdefault(num or 1, {"trigger": "", "effect": "", "motion": "", "response": ""})
            sub_k = {"effect_trigger": "trigger", "effect": "effect", "effect_motion": "motion", "effect_response": "response"}[key]
            eff[sub_k] = val
            has_structured_visual_cue = True
        elif key == "physical_response":
            shot["environment_feedback"]["physical_response"] = val
            has_structured_visual_cue = True
        elif key in ("lighting", "light_direction", "colour_contrast", "reflections", "atmosphere", "materials"):
            shot["lighting"][key] = val
            has_structured_visual_cue = True
        elif key in ("gaze", "expression", "breathing", "posture", "hands"):
            shot["subject_state"][key] = val
            has_structured_visual_cue = True
        elif key in ("continuity", "recovery"):
            shot["continuity"][key] = val
            has_structured_visual_cue = True
        elif key == "dialogue":
            parsed_dlg = _parse_dialogue_string(val)
            if parsed_dlg:
                shot["dialogue"].append(parsed_dlg)
        elif key == "scene_sound":
            shot["scene_sound"] = val

    if actions_list:
        actions_list.sort(key=lambda pair: pair[0])
        shot["action_chain"]["primary_action"] = actions_list[0][1]
        shot["action_chain"]["additional_actions"] = [a for _, a in actions_list[1:]]
    if contact_val and reaction_val:
        shot["action_chain"]["contact_or_reaction"] = f"{strip_end_punct(contact_val)}. {reaction_val}"
    elif contact_val or reaction_val:
        shot["action_chain"]["contact_or_reaction"] = contact_val or reaction_val
    if effects_by_num:
        shot["environment_feedback"]["effects"] = [effects_by_num[k] for k in sorted(effects_by_num)]

    if leading_narrative:
        if not has_structured_visual_cue:
            shot["action_chain"]["primary_action"] = leading_narrative
            unparsed_prose_shots.append(shot_num)
        elif not shot["action_chain"]["primary_action"] and not shot["subject_state"]["summary"]:
            shot["action_chain"]["primary_action"] = leading_narrative
        else:
            dropped_narratives.append({"shot": shot_num, "text": leading_narrative})
            notes.append(f"Dropped overlapping legacy Shot {shot_num} narrative prose in favor of structured cues.")
    return shot


def _has_advanced_fields(spec: dict) -> bool:
    for shot in spec["shots"]:
        act = shot["action_chain"]
        if any(act[k] for k in ("initial_state", "trigger", "displacement", "contact_or_reaction", "final_state")):
            return True
        st = shot["subject_state"]
        if any(st[k] for k in ("gaze", "expression", "breathing", "posture", "hands")):
            return True
        env = shot["environment_feedback"]
        if env["physical_response"] or env["effects"]:
            return True
        lt = shot["lighting"]
        if any(lt[k] for k in ("light_direction", "colour_contrast", "reflections", "atmosphere", "materials")):
            return True
        ct = shot["continuity"]
        if any(ct[k] for k in ("continuity", "recovery")):
            return True
    return False


def raw_to_prompt_spec(raw_text: str, *, advanced: bool | None = None, tags=(), carry_ms: int = 0) -> dict:
    source = raw_text if isinstance(raw_text, str) else ""
    spec = create_empty_prompt_spec(advanced=False)
    notes = []
    dropped_narratives = []
    unparsed_prose_shots = []

    parsed_sections = _split_raw_sections(source)
    visual_key_seen = None
    if parsed_sections is None:
        trimmed = source.strip()
        if trimmed:
            dialogue_spans = [m.span() for m in _DIALOGUE_TAG_RE.finditer(trimmed)]
            markers = [m for m in _SHOT_RE.finditer(trimmed) if not any(a <= m.start() < b for a, b in dialogue_spans)]
            if markers:
                shots = []
                if trimmed[:markers[0].start()].strip():
                    spec["style"] = clean_line(trimmed[:markers[0].start()])
                for i, m in enumerate(markers):
                    end = markers[i + 1].start() if i + 1 < len(markers) else len(trimmed)
                    shots.append(_parse_shot_block(
                        trimmed[m.end():end], i + 1,
                        carry_ms=carry_ms, notes=notes,
                        dropped_narratives=dropped_narratives,
                        unparsed_prose_shots=unparsed_prose_shots,
                    ))
                spec["shots"] = shots
            else:
                spec["shots"] = [_parse_shot_block(
                    trimmed, 1, carry_ms=carry_ms, notes=notes,
                    dropped_narratives=dropped_narratives,
                    unparsed_prose_shots=unparsed_prose_shots,
                )]
    else:
        for key, body in parsed_sections:
            if key == "alignment":
                spec["alignment"] = [clean_line(line) for line in body.splitlines() if clean_line(line)]
            elif key == "subject_definitions":
                for line in body.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    m = _DEFINITION_RE.match(line)
                    if not m:
                        continue
                    target = m.group(1)
                    desc = m.group(2).strip()
                    sources = []
                    while True:
                        sm = _SOURCE_RE.search(desc)
                        if not sm:
                            break
                        sources.insert(0, {"slot": _normalize_slot(sm.group(2)), "role": _normalize_role(sm.group(1) or "")})
                        desc = desc[:sm.start()].rstrip()
                    spec["subject_definitions"].append({"target": target, "description": clean_line(desc), "sources": sources})
            elif key == "summary":
                pm = re.match(r"\[([^\]]*)\]\s*", body)
                if pm:
                    spec["task_types"] = [clean_line(t) for t in re.split(r"\s*\+\s*", pm.group(1)) if clean_line(t)]
                    spec["summary"] = clean_line(body[pm.end():])
                else:
                    spec["summary"] = clean_line(body)
            elif key == "retention_analysis":
                for line in body.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    rm = _RETENTION_RE.match(line)
                    if not rm:
                        continue
                    scope_raw = rm.group(2) or ""
                    shot_nums = sorted({int(n) for n in re.findall(r"\[Shot ([0-9]+)\]", scope_raw)})
                    scope = re.sub(r"\[Shot [0-9]+\](?:,\s*)?", "", re.sub(r"appears in\s*", "", scope_raw, count=1)).strip()
                    spec["retention_analysis"].append({
                        "target": rm.group(1),
                        "shots": shot_nums,
                        "scope": clean_line(scope),
                        "relationship": clean_line(rm.group(3)),
                        "detail": clean_line(rm.group(4) or ""),
                    })
            elif key in ("detailed_description", "integrated_multimodal_description"):
                visual_key_seen = key
                dialogue_spans = [m.span() for m in _DIALOGUE_TAG_RE.finditer(body)]
                markers = [m for m in _SHOT_RE.finditer(body) if not any(a <= m.start() < b for a, b in dialogue_spans)]
                if markers:
                    if body[:markers[0].start()].strip():
                        spec["style"] = clean_line(body[:markers[0].start()])
                    shots = []
                    for i, m in enumerate(markers):
                        end = markers[i + 1].start() if i + 1 < len(markers) else len(body)
                        shots.append(_parse_shot_block(
                            body[m.end():end], i + 1,
                            carry_ms=carry_ms, notes=notes,
                            dropped_narratives=dropped_narratives,
                            unparsed_prose_shots=unparsed_prose_shots,
                        ))
                    spec["shots"] = shots
                elif body.strip():
                    spec["shots"] = [_parse_shot_block(
                        body, 1, carry_ms=carry_ms, notes=notes,
                        dropped_narratives=dropped_narratives,
                        unparsed_prose_shots=unparsed_prose_shots,
                    )]
            elif key == "overall_soundscape":
                spec["overall_soundscape"] = _normalize_na(body)
            elif key == "non_diegetic_music":
                spec["non_diegetic_music"] = _normalize_na(body)

    has_ref_sections = bool(spec["subject_definitions"] or spec["summary"] or spec["task_types"] or spec["retention_analysis"])
    if visual_key_seen == "detailed_description" and not has_ref_sections:
        spec["mode"] = "full_ref"
    elif visual_key_seen == "integrated_multimodal_description" and has_ref_sections:
        spec["mode"] = "base"
    else:
        spec["mode"] = "auto"

    spec["advanced"] = _has_advanced_fields(spec) if advanced is None else bool(advanced)
    norm = normalize_prompt_spec(spec)
    compiled = compile_prompt_spec(norm)
    return {
        "prompt_spec": norm,
        "compiled_prompt": compiled,
        "warnings": lint_prompt_spec(norm),
        "notes": notes,
        "dropped_narratives": dropped_narratives,
        "unparsed_prose_shots": unparsed_prose_shots,
    }


def patch_prompt_spec(spec: dict, patch: dict) -> dict:
    if not isinstance(patch, dict):
        raise ValueError("prompt_spec_patch must be a JSON object")
    working = normalize_prompt_spec(spec)
    for key in (
        "advanced", "mode", "task_types", "subject_definitions", "summary",
        "retention_analysis", "alignment", "style", "overall_soundscape", "non_diegetic_music",
    ):
        if key in patch:
            working[key] = copy.deepcopy(patch[key])

    if "shots" in patch:
        if not isinstance(patch["shots"], list):
            raise ValueError("prompt_spec_patch.shots must be a list")
        by_num = {shot["number"]: shot for shot in working["shots"]}
        for sp in patch["shots"]:
            if not isinstance(sp, dict):
                raise ValueError("Each shot patch must be an object")
            num = sp.get("number")
            if type(num) is not int or num < 1:
                raise ValueError("Each shot patch requires a positive integer 'number'")
            target = by_num.get(num)
            if target is None:
                target = _empty_shot(num)
                working["shots"].append(target)
                by_num[num] = target
            for scalar in ("start_ms", "transition", "style", "scene_sound", "dialogue"):
                if scalar in sp:
                    target[scalar] = copy.deepcopy(sp[scalar])
            for nested in ("composition", "subject_state", "action_chain", "camera_chain", "environment_feedback", "lighting", "continuity"):
                if nested in sp:
                    if not isinstance(sp[nested], dict):
                        raise ValueError(f"Shot {num} {nested} patch must be an object")
                    for sub_k, sub_v in sp[nested].items():
                        target[nested][sub_k] = copy.deepcopy(sub_v)
        working["shots"].sort(key=lambda s: s["number"])

    return validate_prompt_spec(working)


def sync_timeline_prompts(timeline_dict: dict) -> dict:
    """Validate every box/layer `prompt_spec`, recompile `prompt` authoritatively, and sync `requires`."""
    if not isinstance(timeline_dict, dict):
        return timeline_dict
    any_structured = False
    for box in timeline_dict.get("boxes") or ():
        if not isinstance(box, dict):
            continue
        if box.get("prompt_spec") is not None:
            valid = validate_prompt_spec(box["prompt_spec"])
            box["prompt_spec"] = valid
            box["prompt"] = compile_prompt_spec(valid)
            any_structured = True
        for layer in box.get("layers") or ():
            if isinstance(layer, dict) and layer.get("prompt_spec") is not None:
                valid_l = validate_prompt_spec(layer["prompt_spec"])
                layer["prompt_spec"] = valid_l
                layer["prompt"] = compile_prompt_spec(valid_l)
                any_structured = True

    requires = list(timeline_dict.get("requires") or ())
    if any_structured:
        if FEATURE not in requires:
            requires.append(FEATURE)
        timeline_dict["requires"] = requires
    elif FEATURE in requires:
        requires = [r for r in requires if r != FEATURE]
        if requires:
            timeline_dict["requires"] = requires
        else:
            timeline_dict.pop("requires", None)
    return timeline_dict

