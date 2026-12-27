"""Clip expansion and downstream ripple coroutines."""

from ..timing import FPS
from ..prompt_guidance import SELF_CONTAINED
import asyncio
import copy
from .. import prompt_fields
from .. import prompt_spec
from .. import timeline as rules
from .. import story_templates
from .schemas import (
    ADVANCED_CLIP_MIN_MAX_LENGTH,
    ADVANCED_PROMPT_INSTRUCTIONS,
    CLIP_ADVANCED_NO_CAST_RESPONSE_FORMAT,
    CLIP_ADVANCED_NO_CAST_REVISION_FORMAT,
    CLIP_ADVANCED_NO_CAST_REVISION_PREMISE_FORMAT,
    CLIP_ADVANCED_RESPONSE_FORMAT,
    CLIP_ADVANCED_REVISION_FORMAT,
    CLIP_ADVANCED_REVISION_PREMISE_FORMAT,
    CLIP_STRUCTURED_NO_CAST_RESPONSE_FORMAT,
    CLIP_STRUCTURED_NO_CAST_REVISION_FORMAT,
    CLIP_STRUCTURED_NO_CAST_REVISION_PREMISE_FORMAT,
    CLIP_STRUCTURED_RESPONSE_FORMAT,
    CLIP_STRUCTURED_REVISION_FORMAT,
    CLIP_STRUCTURED_REVISION_PREMISE_FORMAT,
    STRUCTURED_CLIP_MIN_MAX_LENGTH,
    STRUCTURED_PROMPT_INSTRUCTIONS,
    _box_visible_frames,
)
from .context import (
    _allowed_slots,
    _box_index_by_id,
    _clean_prose,
    _ctx_get,
    _downstream_indices,
    _extract_json,
    _parse_timeline_safe,
    _sanitize_mentions,
    _story_meta,
    _track_order,
)
from .cast_mutations import (
    _apply_cast_mutations,
    _cast_entities,
    _empty_cast_changes,
    _merge_cast_changes,
    _normalize_cast_updates,
    _promote_box_memory_to_cast,
)
from .clip_format import (
    _clip_json_example,
    _ensure_canonical_h3_structure,
    _parse_clip_reply,
)
from .spec_bindings import (
    _apply_cast_bindings,
    _apply_cast_bindings_to_spec,
    _sanitize_prompt_spec_mentions,
    _sync_structured_requires,
)
from .prompt_blocks import (
    _call_backend,
    _collect_prompt_images,
    _format_audio_clips_block,
    _format_available_pictures_block,
    _format_cast_block,
    _format_ref_descriptions,
    _format_story_direction_block,
    _format_timed_text_block,
    _previous_rendered_frame,
)

def _advanced_cue_count(prompt_text: str) -> int:
    if not prompt_text:
        return 0
    return int(prompt_fields.inspect(prompt_text)["summary"]["advanced_cues"])


def _advanced_spec_field_count(spec: dict | None) -> int:
    if not isinstance(spec, dict):
        return 0
    count = 0
    for shot in spec.get("shots") or ():
        if not isinstance(shot, dict):
            continue
        comp = shot.get("composition") or {}
        for k in ("shot_size", "framing"):
            if str(comp.get(k) or "").strip():
                count += 1
        st = shot.get("subject_state") or {}
        for k in ("gaze", "expression", "breathing", "posture", "hands"):
            if str(st.get(k) or "").strip():
                count += 1
        act = shot.get("action_chain") or {}
        for k in ("initial_state", "trigger", "displacement", "contact_or_reaction", "final_state"):
            if str(act.get(k) or "").strip():
                count += 1
        cam = shot.get("camera_chain") or {}
        for k in ("position", "movement", "direction", "secondary_movement", "secondary_direction", "speed", "amplitude", "subject_followed", "focus", "depth_of_field"):
            if str(cam.get(k) or "").strip():
                count += 1
        env = shot.get("environment_feedback") or {}
        if str(env.get("physical_response") or "").strip():
            count += 1
        for eff in env.get("effects") or ():
            if isinstance(eff, dict) and any(str(eff.get(ek) or "").strip() for ek in ("trigger", "effect", "motion", "response")):
                count += 1
        lt = shot.get("lighting") or {}
        for k in ("lighting", "light_direction", "colour_contrast", "reflections", "atmosphere", "materials"):
            if str(lt.get(k) or "").strip():
                count += 1
        ct = shot.get("continuity") or {}
        for k in ("continuity", "recovery"):
            if str(ct.get(k) or "").strip():
                count += 1
    return count


def _advanced_field_count(parsed_clip: dict | None) -> int:
    if not isinstance(parsed_clip, dict):
        return 0
    if isinstance(parsed_clip.get("prompt_spec"), dict):
        return _advanced_spec_field_count(parsed_clip["prompt_spec"])
    return _advanced_cue_count(parsed_clip.get("prompt") or "")


def _needs_clip_retry(parsed_clip: dict | None, *, advanced: bool) -> str | None:
    if parsed_clip is None:
        return "Your previous reply was not valid JSON."
    if not advanced:
        return None
    cues = _advanced_field_count(parsed_clip)
    if not parsed_clip.get("structured") and cues < 3:
        return (
            "Your previous reply returned a flat 'prompt' string instead of the required structured JSON object with "
            "'shots' and populated advanced fields."
        )
    if cues < 3:
        return (
            "Advanced mode is ON, but your previous reply left almost all per-shot advanced fields empty. Populate "
            "meaningful fields across composition, subject_state, action_chain, camera_chain, lighting, and continuity inside each shot."
        )
    return None


async def expand_clip(
    timeline_dict: dict,
    box_id: str,
    *,
    backend_ctx=None,
    force: bool = False,
    instruction: str = "",
    update_premise: bool = False,
    update_cast: bool = True,
    advanced: bool = False,
) -> dict:
    """Expand or revise a single clip into a complete, renderable MiniMax H3 prompt using live preceding track clips."""
    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    boxes = working.get("boxes")
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")
    idx = _box_index_by_id(working, box_id)
    if idx is None:
        raise ValueError(f"Clip {box_id!r} was not found in the timeline.")

    box = boxes[idx]
    notes = []
    clean_instruction = str(instruction or "").strip()
    effective_force = bool(force or clean_instruction)
    if not effective_force and box.get("prompt_origin") == "manual" and str(box.get("prompt") or "").strip():
        notes.append(f"Skipped clip {box_id} because its prompt was manually edited (pass force=True to overwrite).")
        return {
            "timeline": working,
            "box_id": box_id,
            "prompt": str(box.get("prompt") or ""),
            "beat": str(box.get("beat") or ""),
            "premise": str((working.get("story") or {}).get("premise") or ""),
            "ending_summary": str(box.get("ending_summary") or ""),
            "cast": [],
            "place": "",
            "sound_note": "",
            "cast_changes": _empty_cast_changes(),
            "used_prose_fallback": False,
            "skipped": True,
            "reason": "manual",
            "notes": notes,
        }

    job = _ctx_get(backend_ctx, "job")
    if job is not None and not getattr(job, "stage", ""):
        job.report(f"Revising clip {idx + 1}..." if clean_instruction else f"Writing clip {idx + 1}...", stage="expand", current=1, total=1)

    story = _story_meta(working)
    parsed = _parse_timeline_safe(working)
    order = _track_order(working, idx, parsed=parsed)
    pos = order.index(idx) if idx in order else idx

    prev_indices = order[max(0, pos - 4):pos]
    next_idx = order[pos + 1] if pos + 1 < len(order) else None
    immediate_prev_idx = prev_indices[-1] if prev_indices else None
    is_fresh = bool(box.get("cut")) or immediate_prev_idx is None
    if parsed is not None and idx < len(parsed.boxes):
        is_fresh = rules.is_fresh(parsed, idx)

    template_block = story_templates.load_prompt_block(story["template"])
    if advanced:
        if update_cast:
            if update_premise:
                response_format = CLIP_ADVANCED_REVISION_PREMISE_FORMAT
            elif clean_instruction:
                response_format = CLIP_ADVANCED_REVISION_FORMAT
            else:
                response_format = CLIP_ADVANCED_RESPONSE_FORMAT
        else:
            if update_premise:
                response_format = CLIP_ADVANCED_NO_CAST_REVISION_PREMISE_FORMAT
            elif clean_instruction:
                response_format = CLIP_ADVANCED_NO_CAST_REVISION_FORMAT
            else:
                response_format = CLIP_ADVANCED_NO_CAST_RESPONSE_FORMAT
    else:
        if update_cast:
            if update_premise:
                response_format = CLIP_STRUCTURED_REVISION_PREMISE_FORMAT
            elif clean_instruction:
                response_format = CLIP_STRUCTURED_REVISION_FORMAT
            else:
                response_format = CLIP_STRUCTURED_RESPONSE_FORMAT
        else:
            if update_premise:
                response_format = CLIP_STRUCTURED_NO_CAST_REVISION_PREMISE_FORMAT
            elif clean_instruction:
                response_format = CLIP_STRUCTURED_NO_CAST_REVISION_FORMAT
            else:
                response_format = CLIP_STRUCTURED_NO_CAST_RESPONSE_FORMAT
    json_example = _clip_json_example(
        advanced=advanced,
        revision=bool(clean_instruction or update_premise),
        update_premise=update_premise,
        update_cast=update_cast,
    )

    system_parts = [
        "You write one self-contained MiniMax H3 video clip prompt from the clip's beat and live scene context.",
        "Authority rule: the clip's current Beat, live preceding clips, and any user revision instruction ALWAYS "
        "override the original Story Premise, continuity notes, and earlier drafts. Never refuse or push back on a "
        "requested change — apply it directly.",
        SELF_CONTAINED,
        f"Reply with a single valid JSON object matching this structure (NEVER return a flat 'prompt' string): {json_example}.",
        "Always return the COMPLETE ready-to-render clip in structured JSON (never a partial diff or snippet). "
        "Use exact @imageN/@audioN/@videoN mentions ONLY for provided available slots — NEVER invent `@image1` or `@image2` "
        "when no picture slot exists. Put spoken lines in each shot's 'dialogue' array (or wrap inline dialogue in <d>[Language] spoken words</d>).",
        STRUCTURED_PROMPT_INSTRUCTIONS,
    ]
    if update_cast:
        system_parts.append(
            "Cast & Visual Style permissions (`cast_updates`):\n"
            "- You HAVE full write access to the project's Cast registry (`timeline.bible`) via `cast_updates`.\n"
            "- Whenever the user asks to create, name, rename, update, or remove characters/places/props — OR whenever a "
            "new recurring character, creature, location, or key prop appears in this clip and is not yet in Cast — populate "
            "`cast_updates.upsert` with `{id (existing eN or \"\"), name, kind (\"character\"|\"place\"|\"prop\"), description, "
            "voice, pictures (ONLY valid enabled slot names like \"image17\" from Available reference picture slots, else []), looks: []}`.\n"
            "- Populate `cast_updates.remove` with entity ids or names only when removing obsolete Cast entities; otherwise `[]`.\n"
            "- Populate `cast_updates.style` to set/update the shared project visual style (`bible.style.look`) when requested or establishing style; otherwise `\"\"`.\n"
            "- List exact Cast entity names present in this clip in `cast` and the location name in `place` so the Studio binds `box.cast` and `box.schedule` cleanly."
        )
    if advanced:
        system_parts.append(ADVANCED_PROMPT_INSTRUCTIONS)
    if clean_instruction:
        system_parts.append(
            "In-place revision: integrate the user's requested change into the clip's current prompt, return the "
            "complete rewritten structured clip, and return an updated 1-line summary in 'beat'."
        )
    if update_premise:
        system_parts.append(
            "Also return an updated 'premise' string reflecting the revised story direction so the Story Premise "
            "stays aligned with the user's change."
        )
    if story["format"].strip():
        system_parts.append(f"Creative format / style guidance: {story['format'].strip()}")
    if story["rules"].strip():
        system_parts.append("Story Direction / Rules:\n" + story["rules"].strip())
    if template_block:
        system_parts.append(template_block)
    system = "\n\n".join(system_parts)

    user_parts = []
    if story["title"].strip():
        user_parts.append(f"Story title: {story['title'].strip()}")
    if story["format"].strip():
        user_parts.append(f"Story format: {story['format'].strip()}")
    if story["premise"].strip():
        user_parts.append(f"Premise: {story['premise'].strip()}")
    if story["continuity_notes"].strip():
        user_parts.append(f"Continuity notes: {story['continuity_notes'].strip()}")
    if working.get("prompt"):
        user_parts.append(f"Shared style/direction: {working['prompt']}")
    direction_block = _format_story_direction_block(story)
    if direction_block:
        user_parts.append(direction_block)

    cast_block = _format_cast_block(working, box_index=idx, show_empty_hint=update_cast)
    if cast_block:
        user_parts.append(cast_block)
    user_parts.append(_format_available_pictures_block(working, backend_ctx))
    ref_block = _format_ref_descriptions(working)
    if ref_block:
        user_parts.append(ref_block)
    audio_block = _format_audio_clips_block(working)
    if audio_block:
        user_parts.append(audio_block)
    tt_block = _format_timed_text_block(working)
    if tt_block:
        user_parts.append(tt_block)

    if prev_indices:
        prev_lines = ["Live preceding clips (most recent last):"]
        for p_idx in prev_indices:
            p_box = boxes[p_idx]
            p_beat = str(p_box.get("beat") or "").strip()
            p_end = str(p_box.get("ending_summary") or "").strip()
            p_prompt = str(p_box.get("prompt") or "").strip()
            if len(p_prompt) > 400:
                p_prompt = p_prompt[:400].rstrip() + "..."
            pieces = [f"- Clip {p_idx + 1} ({p_box.get('id')})"]
            if p_beat:
                pieces.append(f"beat: {p_beat}")
            if p_end:
                pieces.append(f"ending: {p_end}")
            if p_prompt:
                pieces.append(f"prompt: {p_prompt}")
            prev_lines.append(" | ".join(pieces))
        user_parts.append("\n".join(prev_lines))

    frames = _box_visible_frames(box)
    dur_s = round(frames / FPS, 2)
    transition_desc = (
        "Starts a new scene" if box.get("new_scene")
        else ("Starts with a camera cut within the same scene" if is_fresh and immediate_prev_idx is not None
              else ("Opening clip" if is_fresh else "Continues seamlessly from the immediately preceding clip"))
    )
    join_note = (box.get("join") or {}).get("note") if isinstance(box.get("join"), dict) else ""
    clip_lines = [
        f"Target clip: Clip {idx + 1} ({box_id}), {dur_s}s ({frames} frames). {transition_desc}.",
    ]
    if join_note:
        clip_lines.append(f"Join cue: {join_note}")
    beat_text = str(box.get("beat") or "").strip()
    if beat_text:
        clip_lines.append(f"Beat to expand: {beat_text}")
    else:
        clip_lines.append("Beat: (empty — propose the natural next beat from the premise and preceding clips)")
    current_prompt = str(box.get("prompt") or "").strip()
    if clean_instruction:
        if current_prompt:
            clip_lines.append(f"Current clip prompt:\n{current_prompt}")
        clip_lines.append(
            "User revision instruction (overrides original premise — apply directly and return the complete rewritten "
            f"clip in the required structured JSON schema with shots[], not a flat prompt string): {clean_instruction}"
        )
        if update_premise:
            clip_lines.append("Update the 'premise' field so the Story Premise matches this revised direction.")
    has_existing_entities = bool(_cast_entities(working))
    expects_full_ref = (
        "subject_definitions:" in current_prompt
        or has_existing_entities
        or bool(box.get("first") or box.get("last"))
        or bool(rules.mentions(current_prompt))
    )
    if expects_full_ref:
        clip_lines.append(
            "Full-Reference mode: this clip uses subjects/references — populate subject_definitions, summary "
            "(task_types + text), retention_analysis (one entry per defined subject/reference using exact `<Subject N>` targets), "
            "style, shots, overall_soundscape, and non_diegetic_music ('N/A' if none)."
        )
    if advanced:
        clip_lines.append(
            "Advanced mode is ON (Singularity enhanced structure): structure each shot as a causal progression "
            "(composition/initial state -> trigger -> continuous action -> camera bound to action -> physical/lighting "
            "feedback -> end state) and populate all meaningful optional per-shot fields across action, camera, "
            "effects (only when real FX occur), lighting, acting (observable micro-actions), and continuity."
        )
    if box.get("first"):
        clip_lines.append(f"First frame reference: @{box['first']}")
    if box.get("last"):
        clip_lines.append(f"Last frame reference: @{box['last']}")
    user_parts.append("\n".join(clip_lines))

    if next_idx is not None:
        next_box = boxes[next_idx]
        next_transition = (
            "starts a new scene" if next_box.get("new_scene")
            else ("starts with a camera cut" if next_box.get("cut") else "continues seamlessly from this clip's ending")
        )
        next_beat = str(next_box.get("beat") or "").strip()
        boundary_line = f"Following clip boundary: Clip {next_idx + 1} {next_transition}."
        if next_beat:
            boundary_line += f" Upcoming next clip beat (for smooth flow only; do not play it yet): {next_beat}"
        user_parts.append(boundary_line)
    else:
        if box.get("loop_to_start") is True:
            first_beat = str(boxes[0].get("beat") or "").strip() if boxes else ""
            loop_line = (
                "Following clip boundary: this final clip loops seamlessly back into Clip 1's opening frame "
                "(guide motion, camera framing, and lighting smoothly back toward Clip 1's opening state without a sudden snap)."
            )
            if first_beat:
                loop_line += f" Clip 1 opening beat: {first_beat}"
            user_parts.append(loop_line)
        else:
            user_parts.append("Following clip boundary: final clip of the sequence.")
    user_parts.append(
        f"For `ending_summary`, write a concrete visual snapshot of the exact final frame after {dur_s}s "
        "(final subject positions, completed poses/expressions, updated prop states, final camera framing, and physical consequences)."
    )

    extra_imgs = []
    if immediate_prev_idx is not None:
        prev_frame = _previous_rendered_frame(str(boxes[immediate_prev_idx].get("id") or ""), backend_ctx)
        if prev_frame is not None:
            extra_imgs.append(prev_frame)
    images = _collect_prompt_images(working, backend_ctx, extra_images=extra_imgs)

    min_max_length = ADVANCED_CLIP_MIN_MAX_LENGTH if advanced else STRUCTURED_CLIP_MIN_MAX_LENGTH
    user = "\n\n".join(user_parts)
    first_reply = await _call_backend(
        system,
        user,
        images,
        ctx=backend_ctx,
        response_format=response_format,
        min_max_length=min_max_length,
        seed_offset=0,
    )
    has_keyframe_anchor = bool(box.get("first") or box.get("last"))
    parsed_clip = _parse_clip_reply(
        first_reply,
        duration_s=dur_s,
        advanced=advanced,
        beat=beat_text,
        has_keyframe_anchor=has_keyframe_anchor,
    )
    used_prose_fallback = False

    retry_reason = _needs_clip_retry(parsed_clip, advanced=advanced)
    if retry_reason is not None:
        retry_user = (
            user
            + f"\n\n{retry_reason} Reply with ONLY a valid structured JSON object matching: {json_example}."
        )
        retry_reply = await _call_backend(
            system,
            retry_user,
            images,
            ctx=backend_ctx,
            response_format=response_format,
            min_max_length=min_max_length,
            seed_offset=1,
        )
        second_clip = _parse_clip_reply(
            retry_reply,
            duration_s=dur_s,
            advanced=advanced,
            beat=beat_text,
            has_keyframe_anchor=has_keyframe_anchor,
        )
        if second_clip is not None and (
            parsed_clip is None
            or (second_clip["structured"], _advanced_field_count(second_clip))
            >= (parsed_clip["structured"], _advanced_field_count(parsed_clip))
        ):
            parsed_clip = second_clip
        if parsed_clip is None:
            prose = _clean_prose(retry_reply) or _clean_prose(first_reply)
            if not prose or (prose.lstrip().startswith(("{", "[")) and isinstance(_extract_json(prose), (dict, list))):
                raise ValueError(f"Model returned an unusable reply for clip {box_id}.")
            used_prose_fallback = True
            notes.append("Model returned plain prose after retry; accepted directly as clip prompt.")
            parsed_clip = {
                "prompt": prose,
                "prompt_spec": None,
                "structured": False,
                "beat": "",
                "premise": "",
                "ending_summary": "",
                "cast": [],
                "place": "",
                "sound_note": "",
                "cast_updates": _normalize_cast_updates(None),
            }

    cast_changes = _empty_cast_changes()
    if update_cast:
        _, cast_changes = _apply_cast_mutations(
            working,
            parsed_clip.get("cast_updates"),
            backend_ctx=backend_ctx,
        )

    allowed, shared = _allowed_slots(working, box, backend_ctx)
    sound_note = _sanitize_mentions(parsed_clip["sound_note"], allowed, shared, notes=[]) if parsed_clip["sound_note"] else ""
    effective_beat = parsed_clip.get("beat") or beat_text
    final_spec = None

    if isinstance(parsed_clip.get("prompt_spec"), dict) and not used_prose_fallback:
        spec = _sanitize_prompt_spec_mentions(parsed_clip["prompt_spec"], allowed, shared, notes=notes)
        if not spec.get("overall_soundscape") and sound_note:
            spec["overall_soundscape"] = sound_note
        spec, final_prompt, cast_map, schedule = _apply_cast_bindings_to_spec(
            working,
            box,
            idx,
            spec,
            parsed_clip["cast"],
            parsed_clip["place"],
            allowed,
            shared,
            beat=effective_beat,
            has_keyframe_anchor=has_keyframe_anchor,
        )
        final_spec = prompt_spec.validate_prompt_spec(spec)
        final_prompt = prompt_spec.compile_prompt_spec(final_spec)
        box["prompt_spec"] = final_spec
    else:
        prompt_text = _sanitize_mentions(parsed_clip["prompt"], allowed, shared, notes=notes)
        final_prompt, cast_map, schedule = _apply_cast_bindings(
            working,
            box,
            idx,
            prompt_text,
            parsed_clip["cast"],
            parsed_clip["place"],
            allowed,
            shared,
        )
        final_prompt = _ensure_canonical_h3_structure(
            final_prompt,
            sound_note=sound_note,
            advanced=advanced,
            beat=effective_beat,
            has_keyframe_anchor=has_keyframe_anchor,
        )
        box.pop("prompt_spec", None)

    _sync_structured_requires(working)

    ending_summary = parsed_clip["ending_summary"]
    box["prompt"] = final_prompt
    box["ending_summary"] = ending_summary
    box["story_outdated"] = False
    box["prompt_origin"] = "ai"
    if clean_instruction and parsed_clip.get("beat"):
        box["beat"] = parsed_clip["beat"]
    if update_premise and parsed_clip.get("premise"):
        story["premise"] = parsed_clip["premise"]
        working["story"] = story
    if cast_map:
        box["cast"] = cast_map
    elif "subject_definitions:" not in final_prompt:
        box.pop("cast", None)
    if schedule is not None:
        box["schedule"] = schedule
    _promote_box_memory_to_cast(working, box)

    result_payload = {
        "timeline": working,
        "box_id": box_id,
        "prompt": final_prompt,
        "beat": str(box.get("beat") or ""),
        "premise": str((working.get("story") or {}).get("premise") or ""),
        "ending_summary": ending_summary,
        "cast": parsed_clip["cast"],
        "place": parsed_clip["place"],
        "sound_note": sound_note,
        "cast_changes": cast_changes,
        "used_prose_fallback": used_prose_fallback,
        "skipped": False,
        "notes": notes,
    }
    if final_spec is not None:
        result_payload["prompt_spec"] = final_spec
    return result_payload


async def ripple_downstream(
    timeline_dict: dict,
    from_box_id: str | None = None,
    *,
    rendered_ids=(),
    include_protected: bool = False,
    all_later: bool = False,
    advanced: bool | None = None,
    update_cast: bool = True,
    all_unexpanded: bool = False,
    backend_ctx=None,
) -> dict:
    """Rewrite eligible downstream `story_outdated` (or unexpanded) clips without cascade-blocking on single failures."""
    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    boxes = working.get("boxes")
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")

    clean_from = str(from_box_id or "").strip()
    if clean_from:
        if _box_index_by_id(working, clean_from) is None:
            raise ValueError(f"Clip {clean_from!r} was not found in the timeline.")
    elif not all_unexpanded:
        raise ValueError("from_box_id is required unless all_unexpanded is true.")

    story = _story_meta(working)
    eff_advanced = (story["prompt_detail"] == "advanced") if advanced is None else bool(advanced)
    rendered_set = {str(rid) for rid in (rendered_ids or ())}

    if all_unexpanded:
        if clean_from:
            start_idx = _box_index_by_id(working, clean_from)
            candidate_indices = ([start_idx] if start_idx is not None else []) + _downstream_indices(
                working, clean_from, all_later=True
            )
        else:
            candidate_indices = list(range(len(boxes)))
        target_indices = [
            idx for idx in candidate_indices
            if isinstance(boxes[idx], dict)
            and (not str(boxes[idx].get("prompt") or "").strip() or bool(boxes[idx].get("story_outdated")))
        ]
    else:
        downstream = _downstream_indices(working, clean_from, all_later=all_later)
        target_indices = [idx for idx in downstream if bool(boxes[idx].get("story_outdated"))]

    updated = []
    skipped = []
    failed = []
    notes = []
    cast_changes = _empty_cast_changes()
    job = _ctx_get(backend_ctx, "job")

    for step, idx in enumerate(target_indices, 1):
        box = working["boxes"][idx]
        bid = str(box.get("id") or f"box{idx + 1}")
        is_manual = box.get("prompt_origin") == "manual" and bool(str(box.get("prompt") or "").strip())
        is_rendered = bid in rendered_set

        if not include_protected and (is_manual or is_rendered):
            reason = (
                "manual_and_rendered"
                if (is_manual and is_rendered)
                else ("manual" if is_manual else "rendered")
            )
            skipped.append({"box_id": bid, "reason": reason, "manual": is_manual, "rendered": is_rendered})
            notes.append(f"Skipped clip {idx + 1} ({bid}): protected ({reason}).")
            continue

        if job is not None:
            job.report(
                f"Updating downstream clip {idx + 1} ({step} of {len(target_indices)})...",
                stage="ripple",
                current=step,
                total=len(target_indices),
            )

        try:
            res = await expand_clip(
                working,
                bid,
                backend_ctx=backend_ctx,
                force=True,
                update_cast=update_cast,
                advanced=eff_advanced,
            )
            working = res["timeline"]
            updated.append(bid)
            _merge_cast_changes(cast_changes, res.get("cast_changes"))
            notes.extend(res.get("notes") or [])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            failed.append({"box_id": bid, "error": str(exc)})
            notes.append(
                f"Clip {idx + 1} ({bid}): failed to update ({exc}); kept existing prompt and continued with following clips."
            )

    return {
        "timeline": working,
        "updated": updated,
        "expanded_box_ids": list(updated),
        "skipped": skipped,
        "failed": failed,
        "notes": notes,
        "cast_changes": cast_changes,
    }

