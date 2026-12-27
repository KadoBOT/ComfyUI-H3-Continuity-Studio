"""Canonical H3 clip structure compilation, retention synthesis, and reply parsing."""

import copy
import json
from .. import prompt_fields
from .. import prompt_spec
import re
from .context import (
    _BARE_SOUND_BLOCK_RE,
    _DEF_LABEL_RE,
    _INLINE_CUE_PREFIX_RE,
    _RETENTION_TARGET_RE,
    _SHOT_CLOCK_RE,
    _SYNTH_RETENTION_BOILERPLATE_RE,
    _clean_single_line,
    _extract_json,
    _normalize_retention_target,
)
from .cast_mutations import (
    _ensure_spec_full_ref_sections,
    _normalize_cast_updates,
)

def _normalize_retention_line(line: str) -> tuple[str | None, str]:
    """Normalize a retention line so bare `Subject 1` matches `<Subject 1>`, returning `(canonical_target, line)`."""
    stripped = line.strip()
    if not stripped:
        return None, ""
    m = _RETENTION_TARGET_RE.match(stripped)
    if not m:
        return None, stripped
    if m.group(1) and m.group(2):
        canon = f"<{m.group(1).capitalize()} {int(m.group(2))}>"
        norm_line = canon + stripped[m.end():]
        return canon, norm_line
    if m.group(3) and m.group(4):
        canon = f"<{m.group(3).capitalize()} {int(m.group(4))}>"
        norm_line = canon + stripped[m.end():]
        return canon, norm_line
    canon = m.group(5).lower()
    return canon, canon + stripped[m.end():]


def _repair_subject_definition_line(line: str) -> str:
    """Fix unbalanced closing parenthesis before @slot (e.g. `Name @image36, desc).` -> `Name (@image36, desc).`)."""
    text = line.strip()
    if not text or text.count("(") >= text.count(")"):
        return text
    match = re.search(r"(?<=\s)(@(?:image|video_audio|video|audio)[1-9]\d*\b)", text)
    if match and ")" in text[match.end():]:
        return text[:match.start()] + "(" + text[match.start():]
    return text


def _synthesize_full_ref_summary(
    def_lines: list[str],
    visual_body: str,
    *,
    beat: str = "",
    has_keyframe_anchor: bool = False,
) -> str:
    task_types = []
    if has_keyframe_anchor:
        task_types.append("keyframe completion")
    task_types.append("reference generation")
    if any(re.search(r"<Audio \d+>|@(?:audio|video_audio)\d+", line) for line in def_lines):
        task_types.append("audio reference")
    base = _clean_single_line(beat)
    if not base:
        shot_line = next(
            (ln.strip() for ln in visual_body.splitlines() if prompt_fields.SHOT.match(ln)),
            "",
        )
        if shot_line:
            body = re.sub(r"^\[Shot \d+\]\s*", "", shot_line)
            body = _SHOT_CLOCK_RE.sub("", body)
            first_sent = re.split(r"(?<=[.!?])\s+", body, maxsplit=1)[0].strip()
            base = first_sent[:220].rstrip()
    if not base:
        labels = [m.group(1) for ln in def_lines for m in [_DEF_LABEL_RE.match(ln)] if m]
        base = f"Scene featuring {', '.join(labels)}." if labels else "Reference-guided video clip."
    if base[-1:] not in ".!?":
        base += "."
    return f"[{' + '.join(task_types)}] {base}"


def _synthesize_retention_lines(def_lines: list[str], existing_ret_lines: list[str], visual_body: str) -> list[str]:
    normalized_entries: list[tuple[str | None, str, bool]] = []
    rich_targets: set[str] = set()
    for ln in existing_ret_lines:
        canon, norm_line = _normalize_retention_line(ln)
        if not norm_line:
            continue
        is_boilerplate = bool(_SYNTH_RETENTION_BOILERPLATE_RE.search(norm_line))
        if canon and not is_boilerplate:
            rich_targets.add(canon)
        normalized_entries.append((canon, norm_line, is_boilerplate))

    result: list[str] = []
    covered: set[str] = set()
    seen_lines: set[str] = set()
    for canon, norm_line, is_boilerplate in normalized_entries:
        if is_boilerplate and canon and (canon in rich_targets or canon in covered):
            continue
        dedup_key = norm_line.casefold()
        if dedup_key in seen_lines:
            continue
        seen_lines.add(dedup_key)
        if canon:
            covered.add(canon)
        result.append(norm_line)

    shot_nums = [int(m.group(1)) for m in re.finditer(r"\[Shot ([1-9]\d*)\]", prompt_fields.without_dialogue(visual_body))]
    all_shots = sorted(set(shot_nums)) or [1]
    shot_chunks = {}
    markers = list(re.finditer(r"(?m)^[ \t]*\[Shot ([1-9]\d*)\]", prompt_fields.without_dialogue(visual_body)))
    for i, m in enumerate(markers):
        num = int(m.group(1))
        end = markers[i + 1].start() if i + 1 < len(markers) else len(visual_body)
        shot_chunks[num] = visual_body[m.start():end]

    for ln in def_lines:
        m = _DEF_LABEL_RE.match(ln)
        if not m:
            continue
        target = _normalize_retention_target(m.group(1))
        if not target or target in covered:
            continue
        covered.add(target)
        mentioned_shots = [n for n, chunk in shot_chunks.items() if target in chunk] or all_shots
        shots_str = ", ".join(f"[Shot {n}]" for n in mentioned_shots)
        if target.startswith("<Subject "):
            result.append(f"{target} (appears in {shots_str}): fully_preserved - Retains the defined appearance and traits of {target}.")
        elif target.startswith(("<Audio ", "@audio", "@video_audio")):
            result.append(f"{target}: reference - Guides the target audio according to its defined role.")
        else:
            result.append(f"{target} ({shots_str}): fully_preserved - Preserves the defined visual reference.")
    return result


def _split_inline_cues(text: str) -> str:
    """Break canonical `SHOT_FIELDS` cue prefixes accidentally placed inline after sentence punctuation."""
    parts = re.split(r"(<d>[\s\S]*?(?:</d>|\Z))", text)
    return "".join(
        p if p.startswith("<d>") else _INLINE_CUE_PREFIX_RE.sub("\n", p)
        for p in parts
    )


def _extract_bare_sound_blocks(text: str) -> tuple[str, list[str]]:
    """Remove all standalone `Sound:` blocks outside dialogue and return `(cleaned_text, extracted_notes)`."""
    extracted = []
    parts = re.split(r"(<d>[\s\S]*?(?:</d>|\Z))", text)
    rebuilt = []
    for part in parts:
        if part.startswith("<d>"):
            rebuilt.append(part)
            continue

        def _take(match):
            val = _clean_single_line(match.group(1))
            if val and not any(val.casefold() in prev.casefold() for prev in extracted):
                extracted.append(val)
            return ""

        rebuilt.append(_BARE_SOUND_BLOCK_RE.sub(_take, part))
    cleaned = re.sub(r"\n{3,}", "\n\n", "".join(rebuilt)).strip()
    return cleaned, extracted


def _cue_indent(text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        return ""
    parts = re.split(r"(<d>[\s\S]*?(?:</d>|\Z))", cleaned)
    return "".join(
        p if p.startswith("<d>") else re.sub(r"\r?\n", "\n  ", p)
        for p in parts
    )


def _format_clock_ms(ms: int) -> str:
    ms = max(0, int(round(ms)))
    return f"{ms // 60000:02d}:{(ms // 1000) % 60:02d}.{ms % 1000:03d}"


def _format_dialogue_line(item: dict) -> str:
    if not isinstance(item, dict):
        return ""
    text = str(item.get("text") or "").strip()
    if not text:
        return ""
    raw_speakers = item.get("speakers")
    if isinstance(raw_speakers, str):
        raw_speakers = re.split(r"[,\s]+", raw_speakers.strip())
    speakers = [s.strip().upper() for s in (raw_speakers or []) if isinstance(s, str) and re.fullmatch(r"S[1-9]\d*", s.strip(), re.I)]
    if not speakers:
        speakers = ["S1"]
    language = re.sub(r"[\[\]\r\n<>]", "", str(item.get("language") or "English")).strip() or "English"
    identity = _clean_single_line(item.get("identity") or "")
    delivery = _clean_single_line(item.get("delivery") or "").rstrip(".")
    voiceover = bool(item.get("voiceover"))
    singing = bool(item.get("singing")) and not voiceover
    from_prev = bool(item.get("from_previous"))
    to_next = bool(item.get("to_next"))
    cutoff = bool(item.get("cutoff")) and not to_next
    words = text
    if from_prev and not words.startswith("<scenetrans>"):
        words = "<scenetrans>" + words
    if to_next and not words.endswith("<scenetrans>"):
        words += "<scenetrans>"
    elif cutoff and not words.endswith("<cutoff>"):
        words += "<cutoff>"
    action = "says in an off-screen voiceover" if voiceover else ("sings" if singing else "says")
    lead = f"{identity} " if identity else ""
    deliv = f", {delivery}," if delivery else ""
    spoken = f"{lead}({','.join(speakers)}){deliv} {action}: <d>[{language}] {words}</d>"
    if voiceover:
        spoken += " while the corresponding on-screen characters' lips remain completely closed."
    if from_prev or to_next:
        spoken += " The audio continues seamlessly across the cut."
    return spoken


def _adapt_story_reply_to_v1(data: dict) -> dict:
    """Normalize both native `prompt_spec` v1 replies and legacy Story Writer JSON payloads into v1 input."""
    if not isinstance(data, dict):
        return {}
    out = copy.deepcopy(data)

    # Repair unbalanced ')' before @slot inside subject_definitions entries (both legacy label and v1 target)
    raw_defs = out.get("subject_definitions")
    if isinstance(raw_defs, list):
        repaired_defs = []
        auto_num = 1
        for item in raw_defs:
            if isinstance(item, str):
                line = _repair_subject_definition_line(_clean_single_line(item))
                m = re.match(r"((?:<(?:Subject|Picture|Video|Audio)\s+[1-9]\d*>|@(?:image|video_audio|video|audio)[1-9]\d*))\s+is\s+([\s\S]+)\Z", line, re.I)
                if m:
                    repaired_defs.append({"target": _normalize_retention_target(m.group(1)), "description": m.group(2).strip()})
                continue
            if not isinstance(item, dict):
                continue
            desc = _clean_single_line(item.get("description") or "")
            if not desc:
                continue
            target = _normalize_retention_target(item.get("target") or item.get("label") or "")
            if not target or not target.startswith(("<", "@")):
                target = f"<Subject {auto_num}>"
                auto_num += 1
            desc = re.sub(r"^is\s+", "", desc, flags=re.I).strip()
            fixed_line = _repair_subject_definition_line(f"{target} is {desc}")
            fixed_desc = re.sub(rf"^{re.escape(target)}\s+is\s+", "", fixed_line, count=1, flags=re.I).strip()
            entry = {"target": target, "description": fixed_desc}
            if isinstance(item.get("sources"), list):
                entry["sources"] = item["sources"]
            repaired_defs.append(entry)
        out["subject_definitions"] = repaired_defs

    # Normalize retention targets (bare `Subject 1` -> `<Subject 1>`)
    if isinstance(out.get("retention_analysis"), list):
        for ret in out["retention_analysis"]:
            if isinstance(ret, dict) and ret.get("target"):
                ret["target"] = _normalize_retention_target(ret["target"])

    # Adapt legacy shot keys (`action`, `camera`, `acting`, `effects`, `continuity.end_state`, `description`)
    raw_shots = out.get("shots")
    if isinstance(raw_shots, list):
        adapted_shots = []
        for idx, rs in enumerate(raw_shots, 1):
            if not isinstance(rs, dict):
                continue
            has_v1_groups = any(k in rs for k in ("composition", "subject_state", "action_chain", "camera_chain", "environment_feedback"))
            if has_v1_groups:
                adapted_shots.append(rs)
                continue
            legacy_action = rs.get("action") if isinstance(rs.get("action"), dict) else {}
            legacy_cam = rs.get("camera") if isinstance(rs.get("camera"), dict) else {}
            legacy_acting = rs.get("acting") if isinstance(rs.get("acting"), dict) else {}
            legacy_light = rs.get("lighting") if isinstance(rs.get("lighting"), dict) else {}
            legacy_cont = rs.get("continuity") if isinstance(rs.get("continuity"), dict) else {}
            raw_actions = legacy_action.get("actions") if isinstance(legacy_action.get("actions"), list) else []
            actions_clean = [_clean_single_line(a) for a in raw_actions if isinstance(a, str) and _clean_single_line(a)]
            desc = _clean_single_line(rs.get("description") or rs.get("narrative") or "")
            desc = re.sub(r"^\[Shot\s+\d+\]\s*", "", desc, flags=re.I)
            desc = _SHOT_CLOCK_RE.sub("", desc).strip()
            primary = actions_clean[0] if actions_clean else desc
            additional = actions_clean[1:] if len(actions_clean) > 1 else []
            contact_parts = [p for p in (_clean_single_line(legacy_action.get("contact") or ""), _clean_single_line(legacy_action.get("reaction") or "")) if p]
            contact_or_reaction = ". ".join(prompt_spec.strip_end_punct(p) for p in contact_parts) if len(contact_parts) > 1 else (contact_parts[0] if contact_parts else "")
            shot_v1 = {
                "number": rs.get("number", idx),
                "start_ms": rs.get("start_ms"),
                "start_seconds": rs.get("start_seconds"),
                "transition": rs.get("transition") or "",
                "style": rs.get("style") or "",
                "composition": {
                    "framing_id": "",
                    "shot_size": legacy_cam.get("shot_size") or "",
                    "framing": legacy_cam.get("composition") or "",
                },
                "subject_state": {
                    "summary": desc if (actions_clean and desc and desc != primary) else "",
                    "gaze": legacy_acting.get("gaze") or "",
                    "expression": legacy_acting.get("expression") or "",
                    "breathing": legacy_acting.get("breathing") or "",
                    "posture": legacy_acting.get("posture") or "",
                    "hands": legacy_acting.get("hands") or "",
                },
                "action_chain": {
                    "initial_state": legacy_action.get("initial_state") or "",
                    "trigger": legacy_action.get("trigger") or "",
                    "primary_action": primary,
                    "additional_actions": additional,
                    "displacement": "",
                    "contact_or_reaction": contact_or_reaction,
                    "final_state": legacy_cont.get("end_state") or "",
                },
                "camera_chain": {
                    "movement_id": "",
                    "variant_id": "",
                    "position": legacy_cam.get("camera_position") or "",
                    "movement": legacy_cam.get("camera_movement") or "",
                    "direction": legacy_cam.get("camera_direction") or "",
                    "speed": legacy_cam.get("camera_speed") or "",
                    "amplitude": legacy_cam.get("camera_amplitude") or "",
                    "subject_followed": legacy_cam.get("camera_subject") or "",
                    "focus": legacy_cam.get("focus") or "",
                    "depth_of_field": legacy_cam.get("depth_of_field") or "",
                },
                "environment_feedback": {
                    "physical_response": legacy_action.get("physical_response") or "",
                    "effects": rs.get("effects") if isinstance(rs.get("effects"), list) else [],
                },
                "lighting": {
                    "lighting": legacy_light.get("lighting") or "",
                    "light_direction": legacy_light.get("light_direction") or "",
                    "colour_contrast": legacy_light.get("colour_contrast") or "",
                    "reflections": legacy_light.get("reflections") or "",
                    "atmosphere": legacy_light.get("atmosphere") or "",
                    "materials": legacy_light.get("materials") or "",
                },
                "continuity": {
                    "continuity": legacy_cont.get("continuity") or "",
                    "recovery": legacy_cont.get("recovery") or "",
                },
                "dialogue": rs.get("dialogue") if isinstance(rs.get("dialogue"), list) else [],
                "scene_sound": rs.get("scene_sound") or "",
            }
            if shot_v1["start_ms"] is None:
                shot_v1.pop("start_ms", None)
            adapted_shots.append(shot_v1)
        out["shots"] = adapted_shots
    return out


def compile_structured_clip_prompt(
    data: dict,
    *,
    duration_s: float | None = None,
    advanced: bool = False,
    beat: str = "",
    has_keyframe_anchor: bool = False,
) -> str:
    """Deterministically compile a structured clip JSON object into clean label-free MiniMax H3 prose via `prompt_spec` v1."""
    if not isinstance(data, dict):
        return ""
    raw_shots = data.get("shots")
    if not isinstance(raw_shots, list) or not any(isinstance(s, dict) for s in raw_shots):
        return ""
    adapted = _adapt_story_reply_to_v1(data)
    spec = prompt_spec.from_story_reply(adapted, advanced=advanced, duration_s=duration_s)
    spec = _ensure_spec_full_ref_sections(
        spec,
        beat=beat or str(data.get("beat") or ""),
        has_keyframe_anchor=has_keyframe_anchor,
    )
    return prompt_spec.compile_prompt_spec(spec)


def _ensure_canonical_h3_structure(
    prompt: str,
    *,
    sound_note: str = "",
    advanced: bool = False,
    beat: str = "",
    has_keyframe_anchor: bool = False,
) -> str:
    """Guarantee structured prompts follow MiniMax H3 Base/Full-Reference sections with no bare Sound: or swallowed shots."""
    text = str(prompt or "").strip()
    if not text:
        return text

    parsed = prompt_fields.sections(text)

    # Repair malformed subject_definitions that swallowed prose or [Shot 1] without a visual section header.
    if parsed is not None:
        has_visual = any(s["key"] in prompt_fields.SHOTS for s in parsed)
        if not has_visual:
            sub_sec = next((s for s in parsed if s["key"] == "subject_definitions"), None)
            if sub_sec is not None:
                sec_body = text[sub_sec["bodyStart"]:sub_sec["end"]]
                split_match = re.search(
                    r"\n[ \t]*\n(?=[ \t]*(?!<(?:Subject|Picture|Video|Audio)\s+[1-9]\d*>|@(?:image|video_audio|video|audio)[1-9]\d*\s+is\b)\S)",
                    sec_body,
                )
                shot_match = prompt_fields.SHOT.search(prompt_fields.without_dialogue(sec_body))
                cut_at = None
                if split_match is not None and (shot_match is None or split_match.start() <= shot_match.start()):
                    cut_at = sub_sec["bodyStart"] + split_match.start()
                    body_start = sub_sec["bodyStart"] + split_match.end()
                elif shot_match is not None:
                    cut_at = sub_sec["bodyStart"] + shot_match.start()
                    body_start = cut_at
                if cut_at is not None:
                    before = text[:cut_at].rstrip()
                    after = text[body_start:].lstrip()
                    text = f"{before}\n\ndetailed_description:\n{after}"
                    parsed = prompt_fields.sections(text)

    # Advanced mode always produces canonical structured H3 sections (even on fallback prose).
    if parsed is None:
        if not advanced:
            clean_sound = str(sound_note or "").strip()
            if clean_sound and clean_sound.casefold() not in text.casefold():
                text = f"{text}\n\nSound: {clean_sound}"
            return text
        text, extracted_sounds = _extract_bare_sound_blocks(text)
        body = text if prompt_fields.SHOT.search(prompt_fields.without_dialogue(text)) else f"[Shot 1] {text}"
        body = _split_inline_cues(body)
        soundscape = extracted_sounds[0] if extracted_sounds else str(sound_note or "").strip()
        return "\n\n".join([
            f"integrated_multimodal_description:\n{body}",
            f"overall_soundscape:\n{soundscape or 'N/A'}",
            "non_diegetic_music:\nN/A",
        ])

    # Extract all bare `Sound:` blocks outside dialogue before assembling canonical sections.
    text, extracted_sounds = _extract_bare_sound_blocks(text)
    parsed = prompt_fields.sections(text) or []

    # Collect section bodies in order, preserving any alignment/other prefix sections.
    by_key: dict[str, list[str]] = {}
    prefix_blocks: list[str] = []
    extra_blocks: list[str] = []
    canonical_keys = (
        "subject_definitions",
        "summary",
        "retention_analysis",
        "detailed_description",
        "integrated_multimodal_description",
        "overall_soundscape",
        "non_diegetic_music",
    )
    for sec in parsed:
        key = sec["key"]
        body = text[sec["bodyStart"]:sec["end"]].strip()
        if key == "alignment":
            if body:
                prefix_blocks.append(body)
        elif key in canonical_keys:
            if body:
                by_key.setdefault(key, []).append(body)
        else:
            raw_block = text[sec["headerStart"]:sec["end"]].strip()
            if raw_block:
                extra_blocks.append(raw_block)

    def_lines = [
        _repair_subject_definition_line(ln)
        for chunk in by_key.get("subject_definitions", [])
        for ln in chunk.splitlines()
        if ln.strip()
    ]
    has_ref = bool(def_lines or by_key.get("summary") or by_key.get("retention_analysis"))
    visual_key = "detailed_description" if has_ref else "integrated_multimodal_description"
    visual_parts = by_key.get("detailed_description", []) + by_key.get("integrated_multimodal_description", [])
    visual_body = "\n".join(p for p in visual_parts if p).strip()
    if visual_body and not prompt_fields.SHOT.search(prompt_fields.without_dialogue(visual_body)):
        visual_body = f"[Shot 1] {visual_body}"
    if advanced and visual_body:
        visual_body = _split_inline_cues(visual_body)

    summary_text = "\n".join(by_key.get("summary", [])).strip()
    ret_lines = [
        ln.strip()
        for chunk in by_key.get("retention_analysis", [])
        for ln in chunk.splitlines()
        if ln.strip()
    ]
    if def_lines:
        if not summary_text:
            summary_text = _synthesize_full_ref_summary(
                def_lines,
                visual_body,
                beat=beat,
                has_keyframe_anchor=has_keyframe_anchor,
            )
        elif not summary_text.startswith("["):
            prefix_tasks = ["keyframe completion", "reference generation"] if has_keyframe_anchor else ["reference generation"]
            summary_text = f"[{' + '.join(prefix_tasks)}] {summary_text}"
        ret_lines = _synthesize_retention_lines(def_lines, ret_lines, visual_body)

    soundscape = "\n".join(by_key.get("overall_soundscape", [])).strip()
    if not soundscape:
        if extracted_sounds:
            soundscape = max(extracted_sounds, key=len)
        else:
            clean_sound = str(sound_note or "").strip()
            if clean_sound and clean_sound.casefold() not in visual_body.casefold():
                soundscape = clean_sound
            else:
                soundscape = "N/A"

    music = "\n".join(by_key.get("non_diegetic_music", [])).strip() or "N/A"

    out_sections = list(prefix_blocks)
    if def_lines:
        out_sections.append("subject_definitions:\n" + "\n".join(def_lines))
    if summary_text:
        out_sections.append("summary:\n" + summary_text)
    if ret_lines:
        out_sections.append("retention_analysis:\n" + "\n".join(ret_lines))
    if visual_body:
        out_sections.append(f"{visual_key}:\n{visual_body}")
    out_sections.append(f"overall_soundscape:\n{soundscape}")
    out_sections.append(f"non_diegetic_music:\n{music}")
    out_sections.extend(extra_blocks)
    return "\n\n".join(out_sections)


def _parse_clip_reply(
    reply: str,
    *,
    duration_s: float | None = None,
    advanced: bool = False,
    beat: str = "",
    has_keyframe_anchor: bool = False,
) -> dict | None:
    data = _extract_json(reply)
    if not isinstance(data, dict):
        return None
    structured = False
    spec = None
    prompt = ""
    if isinstance(data.get("shots"), list) and any(isinstance(s, dict) for s in data["shots"]):
        adapted = _adapt_story_reply_to_v1(data)
        try:
            spec = prompt_spec.from_story_reply(adapted, advanced=advanced, duration_s=duration_s)
            spec = _ensure_spec_full_ref_sections(
                spec,
                beat=beat or str(data.get("beat") or ""),
                has_keyframe_anchor=has_keyframe_anchor,
            )
            compiled = prompt_spec.compile_prompt_spec(spec)
        except ValueError:
            spec = None
            compiled = ""
        if compiled and spec is not None:
            prompt = compiled
            structured = True
    if not prompt:
        raw_prompt = data.get("prompt")
        if not isinstance(raw_prompt, str) or not raw_prompt.strip():
            return None
        prompt = raw_prompt.strip()
        spec = None
    ending = data.get("ending_summary")
    cast = data.get("cast")
    place = data.get("place")
    sound = data.get("sound_note") or data.get("overall_soundscape")
    beat_val = data.get("beat")
    premise = data.get("premise")
    cast_updates = _normalize_cast_updates(
        data.get("cast_updates"),
        legacy_new_cast=data.get("new_cast"),
    )
    return {
        "prompt": prompt,
        "prompt_spec": spec,
        "structured": structured,
        "beat": beat_val.strip() if isinstance(beat_val, str) else "",
        "premise": premise.strip() if isinstance(premise, str) else "",
        "ending_summary": ending.strip() if isinstance(ending, str) else "",
        "cast": [str(c).strip() for c in cast if str(c).strip()] if isinstance(cast, list) else [],
        "place": place.strip() if isinstance(place, str) else "",
        "sound_note": sound.strip() if isinstance(sound, str) else "",
        "cast_updates": cast_updates,
    }


def _clip_json_example(
    *,
    advanced: bool,
    revision: bool,
    update_premise: bool,
    update_cast: bool = True,
) -> str:
    subject_state = {"summary": "..."}
    action_chain = {"primary_action": "...", "additional_actions": []}
    lighting = {"lighting": "Natural daylight"}
    if advanced:
        subject_state.update({"gaze": "...", "expression": "...", "breathing": "", "posture": "...", "hands": "..."})
        action_chain = {
            "initial_state": "...",
            "trigger": "...",
            "primary_action": "...",
            "additional_actions": [],
            "displacement": "...",
            "contact_or_reaction": "...",
            "final_state": "...",
        }
        lighting.update({
            "light_direction": "...",
            "colour_contrast": "...",
            "reflections": "",
            "atmosphere": "...",
            "materials": "...",
        })
    shot_obj = {
        "number": 1,
        "start_ms": 0,
        "transition": "",
        "style": "",
        "composition": {"shot_size": "Medium shot", "framing": "..."},
        "subject_state": subject_state,
        "action_chain": action_chain,
        "camera_chain": {
            "position": "...",
            "movement": "Static Shot",
            "direction": "",
            "secondary_movement": "",
            "secondary_direction": "",
            "speed": "",
            "amplitude": "",
            "subject_followed": "...",
            "focus": "...",
            "depth_of_field": "...",
        },
        "lighting": lighting,
        "dialogue": [],
        "scene_sound": "",
    }
    if advanced:
        shot_obj["environment_feedback"] = {"physical_response": "...", "effects": []}
        shot_obj["continuity"] = {"continuity": "...", "recovery": ""}
    obj = {
        "subject_definitions": [
            {"target": "<Subject 1>", "description": "...", "sources": []}
        ],
        "task_types": ["reference generation"],
        "summary": "...",
        "retention_analysis": [
            {"target": "<Subject 1>", "shots": [1], "scope": "", "relationship": "fully_preserved", "detail": "..."}
        ],
        "style": "...",
        "shots": [shot_obj],
        "overall_soundscape": "...",
        "non_diegetic_music": "N/A",
    }
    if revision:
        obj["beat"] = "..."
    if update_premise:
        obj["premise"] = "..."
    if update_cast:
        obj["cast_updates"] = {"upsert": [], "remove": [], "style": ""}
    obj.update({"ending_summary": "...", "cast": ["..."], "place": "...", "sound_note": "..."})
    return json.dumps(obj, ensure_ascii=False)

