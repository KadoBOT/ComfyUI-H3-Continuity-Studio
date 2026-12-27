"""Full story writing, cast generation, and AI prompt conversion coroutines."""

import asyncio
import copy
import json
from .. import prompt_spec
import re
from .. import timeline as rules
from .. import story_bible
from .. import story_templates
from .schemas import (
    ADVANCED_CLIP_MIN_MAX_LENGTH,
    CAST_RESPONSE_FORMAT,
    OUTLINE_MIN_MAX_LENGTH,
    STRUCTURED_CLIP_MIN_MAX_LENGTH,
    VALID_CAST_MODES,
    VALID_WRITE_SCOPES,
)
from .context import (
    _allowed_slots,
    _ctx_get,
    _extract_json,
    _normalize_retention_target,
    _sanitize_mentions,
    _story_meta,
)
from .cast_mutations import (
    _apply_cast_mutations,
    _cast_entities,
    _empty_cast_changes,
    _ensure_spec_full_ref_sections,
    _merge_cast_changes,
    _normalize_cast_updates,
    _promote_box_memory_to_cast,
)
from .clip_format import (
    _adapt_story_reply_to_v1,
    _ensure_canonical_h3_structure,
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
    _format_available_pictures_block,
    _format_cast_block,
    _format_ref_descriptions,
    _format_story_direction_block,
    _rendered_box_ids_from_sequence,
)
from .outline import (
    outline,
)
from .clip_expand import (
    expand_clip,
)

async def write_story(
    timeline_dict: dict,
    *,
    scope: str = "full",
    total_seconds: float | None = None,
    pacing: str | None = None,
    clip_count: int | None = None,
    replace_existing: bool | None = None,
    advanced: bool | None = None,
    update_cast: bool = True,
    context_frames: int = 39,
    rendered_ids=(),
    backend_ctx=None,
) -> dict:
    """One-click full story authoring: plan timed clips + Cast, then expand every target clip sequentially."""
    clean_scope = str(scope or "full").strip().lower()
    if clean_scope not in VALID_WRITE_SCOPES:
        raise ValueError(f"scope must be one of {', '.join(VALID_WRITE_SCOPES)}.")

    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    story = _story_meta(working)
    eff_advanced = (story["prompt_detail"] == "advanced") if advanced is None else bool(advanced)
    rendered_set = {str(rid) for rid in (rendered_ids or ())}
    if not rendered_set:
        rendered_set = _rendered_box_ids_from_sequence(_ctx_get(backend_ctx, "sequence"))

    notes: list[str] = []
    suggestions: list[dict] = []
    cast_changes = _empty_cast_changes()
    expanded_box_ids: list[str] = []
    failed: list[dict] = []
    job = _ctx_get(backend_ctx, "job")

    if clean_scope == "full":
        if job is not None:
            job.report("Planning outline & cast...", stage="outline", current=0, total=1)
        out_res = await outline(
            working,
            total_seconds=total_seconds,
            pacing=pacing,
            clip_count=clip_count,
            replace_existing=replace_existing,
            update_cast=update_cast,
            context_frames=context_frames,
            rendered_ids=rendered_set,
            backend_ctx=backend_ctx,
        )
        working = out_res["timeline"]
        notes.extend(out_res.get("notes") or [])
        suggestions.extend(out_res.get("suggestions") or [])
        _merge_cast_changes(cast_changes, out_res.get("cast_changes"))

    boxes = working.get("boxes") or []
    target_indices: list[int] = []
    for idx, box in enumerate(boxes):
        if not isinstance(box, dict):
            continue
        bid = str(box.get("id") or "")
        is_rendered = bool(bid and bid in rendered_set)
        has_prompt = bool(str(box.get("prompt") or "").strip())
        is_manual = has_prompt and box.get("prompt_origin") == "manual"
        if clean_scope == "empty_prompts":
            if not has_prompt:
                target_indices.append(idx)
        elif clean_scope == "unrendered":
            if not is_rendered:
                target_indices.append(idx)
        else:  # "full"
            if not is_rendered and (not has_prompt or not is_manual):
                target_indices.append(idx)

    total_targets = len(target_indices)
    for step, idx in enumerate(target_indices, 1):
        box = working["boxes"][idx]
        bid = str(box.get("id") or f"box{idx + 1}")
        if job is not None:
            job.report(
                f"Writing clip {step} of {total_targets}...",
                stage="expand",
                current=step,
                total=total_targets,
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
            expanded_box_ids.append(bid)
            _merge_cast_changes(cast_changes, res.get("cast_changes"))
            notes.extend(res.get("notes") or [])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            failed.append({"box_id": bid, "error": str(exc)})
            notes.append(f"Clip {idx + 1} ({bid}): failed to write ({exc}); continued with remaining clips.")

    return {
        "timeline": working,
        "title": str((working.get("story") or {}).get("title") or ""),
        "notes": notes,
        "suggestions": suggestions,
        "cast_changes": cast_changes,
        "expanded_box_ids": expanded_box_ids,
        "failed": failed,
    }


def _parse_cast_reply(reply: str) -> dict | None:
    data = _extract_json(reply)
    if not isinstance(data, dict):
        return None
    if not any(k in data for k in ("cast_updates", "new_cast", "upsert", "entities", "clip_bindings")):
        return None
    raw_updates = data.get("cast_updates")
    if raw_updates is None and any(k in data for k in ("upsert", "remove", "style", "entities")):
        raw_updates = {
            "upsert": data.get("upsert") or data.get("entities") or [],
            "remove": data.get("remove") or [],
            "style": data.get("style") or "",
        }
    cast_updates = _normalize_cast_updates(
        raw_updates,
        legacy_new_cast=data.get("new_cast"),
        top_style=str(data.get("style") or ""),
    )
    raw_bindings = data.get("clip_bindings") if isinstance(data.get("clip_bindings"), list) else []
    bindings = []
    for item in raw_bindings:
        if not isinstance(item, dict):
            continue
        bid = str(item.get("box_id") or item.get("id") or "").strip()
        if not bid:
            continue
        cast_list = [str(c).strip() for c in (item.get("cast") or []) if str(c).strip()]
        place = str(item.get("place") or "").strip()
        subject_links = []
        for lk in item.get("subject_links") or []:
            if isinstance(lk, dict):
                lbl = str(lk.get("label") or "").strip()
                ent = str(lk.get("entity") or "").strip()
                if lbl and ent:
                    subject_links.append({"label": lbl, "entity": ent})
        bindings.append({
            "box_id": bid,
            "cast": cast_list,
            "place": place,
            "subject_links": subject_links,
        })
    raw_notes = data.get("notes") if isinstance(data.get("notes"), list) else []
    notes = [str(n).strip() for n in raw_notes if isinstance(n, str) and str(n).strip()]
    return {
        "cast_updates": cast_updates,
        "clip_bindings": bindings,
        "notes": notes,
    }


async def generate_cast(
    timeline_dict: dict,
    *,
    instruction: str = "",
    mode: str = "sync",
    bind_clips: bool = True,
    backend_ctx=None,
) -> dict:
    """Create/update Cast entities (`timeline.bible`) & visual style with AI, and bind clips cleanly."""
    clean_mode = str(mode or "sync").strip().lower()
    if clean_mode not in VALID_CAST_MODES:
        raise ValueError(f"mode must be one of {', '.join(VALID_CAST_MODES)}.")

    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    working.setdefault("version", 1)
    working.setdefault("prompt", "")
    boxes = working.setdefault("boxes", [])
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")

    story = _story_meta(working)
    clean_instruction = str(instruction or "").strip()
    notes: list[str] = []
    job = _ctx_get(backend_ctx, "job")
    if job is not None:
        job.report("Generating & syncing Cast with AI...", stage="cast", current=0, total=1)

    mode_rules = {
        "sync": (
            "Mode: SYNC. Reconcile the Cast registry and visual style with the Story Brief, existing clips, "
            "existing Cast entries, and any user instruction. Create missing characters, places, and key props, "
            "update descriptions/voices/looks where improved, and remove entries only if explicitly requested."
        ),
        "generate": (
            "Mode: GENERATE. Create or expand a cohesive Cast (characters, places, key props) and shared visual style "
            "primarily from the Story Brief (premise, rules, format, idea images) and user instruction."
        ),
        "extract": (
            "Mode: EXTRACT. Extract characters, places, and key props directly from the existing clips' prompts, "
            "`subject_definitions:`, and beats (plus any user instruction) without inventing unrelated cast."
        ),
    }

    template_block = story_templates.load_prompt_block(story["template"])
    system_parts = [
        "You are MiniMax H3 Continuity Studio's AI Cast Director. You create, update, and organize the project's "
        "Cast registry (`timeline.bible.entities` + `bible.style.look`) and map Cast entities to timeline clips.",
        mode_rules[clean_mode],
        "Return a single valid JSON object with keys: `cast_updates` (`{upsert, remove, style}`), `clip_bindings`, and `notes`.",
        "Cast entity rules:\n"
        "- Each `cast_updates.upsert` item has: `id` (existing `eN` id when updating, or `\"\"` when creating), "
        "`name` (clear memorable name — replace generic placeholders like 'Character 1' when appropriate), "
        "`kind` (`\"character\"`, `\"place\"`, or `\"prop\"`), `description` (concrete time-invariant visual traits, "
        "silhouette, materials, wardrobe, or architecture; no clip-specific action), `voice` (vocal quality for speaking "
        "characters, else `\"\"`), `pictures` (ONLY exact enabled slot names like `\"image17\"` from Available reference "
        "picture slots — NEVER invent `@image1`/`@image2`; use `[]` when no matching image slot exists), and `looks` "
        "(`[]` unless a mid-story look change starts at a known clip id).\n"
        "- Set `cast_updates.style` to a clean full-frame shared visual style sentence (no unsolicited vignette, film grain, or letterboxing) if appropriate, else `\"\"`.\n"
        "- For each clip in `clip_bindings`, provide `{box_id, cast: [entity names], place: location_name_or_empty, "
        "subject_links: [{label: \"<Subject 1>\", entity: \"Entity Name\"}]}` linking every `<Subject N>` in that clip's `subject_definitions:` to its Cast entity name.",
    ]
    if story["format"].strip():
        system_parts.append(f"Creative format / style guidance: {story['format'].strip()}")
    if story["rules"].strip():
        system_parts.append("Story Direction / Rules:\n" + story["rules"].strip())
    if template_block:
        system_parts.append(template_block)
    system = "\n\n".join(system_parts)

    user_parts = []
    if story["title"].strip():
        user_parts.append(f"Title: {story['title'].strip()}")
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
    cast_block = _format_cast_block(working, show_empty_hint=True)
    if cast_block:
        user_parts.append(cast_block)
    user_parts.append(_format_available_pictures_block(working, backend_ctx))
    ref_block = _format_ref_descriptions(working)
    if ref_block:
        user_parts.append(ref_block)

    if boxes:
        clip_lines = ["Timeline clips:"]
        for i, box in enumerate(boxes, 1):
            if not isinstance(box, dict):
                continue
            bid = str(box.get("id") or f"box{i}")
            beat = str(box.get("beat") or "").strip()
            prompt_str = str(box.get("prompt") or "").strip()
            subs = story_bible.subject_lines(prompt_str)
            parts = [f"- Clip {i} (box_id={bid})"]
            if beat:
                parts.append(f"beat: {beat}")
            if subs:
                sub_summary = "; ".join(f"{lbl}: {desc[:180]}" for lbl, (_, _, desc) in subs.items())
                parts.append(f"subject_definitions: {sub_summary}")
            elif prompt_str:
                parts.append(f"prompt: {prompt_str[:400]}")
            clip_lines.append(" | ".join(parts))
        user_parts.append("\n".join(clip_lines))

    if clean_instruction:
        user_parts.append(f"User Cast direction: {clean_instruction}")
    else:
        user_parts.append("Create or update all needed Cast entities (characters, places, props), visual style, and clip bindings.")

    user = "\n\n".join(user_parts)
    images = _collect_prompt_images(working, backend_ctx)

    first_reply = await _call_backend(
        system,
        user,
        images,
        ctx=backend_ctx,
        response_format=CAST_RESPONSE_FORMAT,
        min_max_length=OUTLINE_MIN_MAX_LENGTH,
        seed_offset=0,
    )
    parsed_cast = _parse_cast_reply(first_reply)
    if parsed_cast is None:
        retry_example = (
            '{"cast_updates": {"upsert": [{"id": "", "name": "...", "kind": "character", "description": "...", '
            '"voice": "", "pictures": [], "looks": []}], "remove": [], "style": ""}, '
            '"clip_bindings": [{"box_id": "...", "cast": ["..."], "place": "", "subject_links": []}], "notes": []}'
        )
        retry_reply = await _call_backend(
            system,
            user + f"\n\nPlease reply with ONLY a valid JSON object matching: {retry_example}.",
            images,
            ctx=backend_ctx,
            response_format=CAST_RESPONSE_FORMAT,
            min_max_length=OUTLINE_MIN_MAX_LENGTH,
            seed_offset=1,
        )
        parsed_cast = _parse_cast_reply(retry_reply)
        if parsed_cast is None:
            raise ValueError("The model returned an unusable Cast reply. Try again.")

    _, cast_changes = _apply_cast_mutations(working, parsed_cast["cast_updates"], backend_ctx=backend_ctx)
    notes.extend(parsed_cast.get("notes") or [])

    bound_box_ids: list[str] = []
    if bind_clips and boxes:
        entities = _cast_entities(working)
        by_id = {e["id"]: e for e in entities}
        by_name = {str(e.get("name") or "").strip().casefold(): e for e in entities if e.get("name")}
        bindings_by_id = {b["box_id"]: b for b in (parsed_cast.get("clip_bindings") or [])}

        for idx, box in enumerate(boxes):
            if not isinstance(box, dict):
                continue
            bid = str(box.get("id") or f"box{idx + 1}")
            before_box = copy.deepcopy(box)

            has_spec = isinstance(box.get("prompt_spec"), dict)
            prompt_str = str(box.get("prompt") or "")
            if has_spec:
                allowed, shared = _allowed_slots(working, box, backend_ctx)
                clean_spec = _sanitize_prompt_spec_mentions(box["prompt_spec"], allowed, shared, notes=notes)
                clean_spec = _ensure_spec_full_ref_sections(
                    clean_spec,
                    beat=str(box.get("beat") or ""),
                    has_keyframe_anchor=bool(box.get("first") or box.get("last")),
                )
                box["prompt_spec"] = prompt_spec.validate_prompt_spec(clean_spec)
                prompt_str = prompt_spec.compile_prompt_spec(box["prompt_spec"])
                box["prompt"] = prompt_str
            elif prompt_str:
                allowed, shared = _allowed_slots(working, box, backend_ctx)
                sanitized = _sanitize_mentions(prompt_str, allowed, shared, notes=notes)
                if "subject_definitions:" in sanitized:
                    sanitized = _ensure_canonical_h3_structure(
                        sanitized,
                        beat=str(box.get("beat") or ""),
                        has_keyframe_anchor=bool(box.get("first") or box.get("last")),
                    )
                box["prompt"] = sanitized
                prompt_str = sanitized

            if not entities:
                if has_spec:
                    _sync_structured_requires(working)
                if box != before_box and bid not in bound_box_ids:
                    bound_box_ids.append(bid)
                continue

            binding = bindings_by_id.get(bid)
            explicit_cast = list(binding["cast"]) if binding else []
            explicit_place = binding["place"] if binding else ""
            explicit_links = binding["subject_links"] if binding else []

            # Resolve explicit subject_links first if the clip has subject_definitions:
            found_lines = story_bible.subject_lines(prompt_str)
            resolved_explicit_links: dict[str, str] = {}
            for lk in explicit_links:
                lbl = _normalize_retention_target(lk["label"])
                if lbl not in found_lines:
                    continue
                target_key = lk["entity"]
                ent = by_id.get(target_key) or by_name.get(target_key.casefold())
                if ent is not None:
                    resolved_explicit_links[lbl] = ent["id"]

            allowed, shared = _allowed_slots(working, box, backend_ctx)

            # Infer entity mentions in prompt/beat if LLM didn't return an explicit clip_binding entry
            if not explicit_cast and not explicit_place and not found_lines:
                haystack = f"{box.get('beat') or ''}\n{prompt_str}"
                for ent in entities:
                    ename = str(ent.get("name") or "").strip()
                    if ename and re.search(rf"(?<!\w){re.escape(ename)}(?!\w)", haystack, re.IGNORECASE):
                        if ent.get("kind") == "place" and not explicit_place:
                            explicit_place = ename
                        else:
                            explicit_cast.append(ename)

            if found_lines or explicit_cast or explicit_place:
                if has_spec:
                    updated_spec, final_prompt, resolved_cast, resolved_sched = _apply_cast_bindings_to_spec(
                        working,
                        box,
                        idx,
                        box["prompt_spec"],
                        explicit_cast,
                        explicit_place,
                        allowed,
                        shared,
                        explicit_links=resolved_explicit_links,
                        beat=str(box.get("beat") or ""),
                        has_keyframe_anchor=bool(box.get("first") or box.get("last")),
                    )
                    box["prompt_spec"] = prompt_spec.validate_prompt_spec(updated_spec)
                    box["prompt"] = prompt_spec.compile_prompt_spec(box["prompt_spec"])
                    _sync_structured_requires(working)
                else:
                    final_prompt, resolved_cast, resolved_sched = _apply_cast_bindings(
                        working,
                        box,
                        idx,
                        prompt_str,
                        explicit_cast,
                        explicit_place,
                        allowed,
                        shared,
                        explicit_links=resolved_explicit_links,
                    )
                    if found_lines:
                        box["prompt"] = final_prompt
                if resolved_cast:
                    box["cast"] = resolved_cast
                if resolved_sched is not None:
                    box["schedule"] = resolved_sched
                _promote_box_memory_to_cast(working, box)

            if box != before_box and bid not in bound_box_ids:
                bound_box_ids.append(bid)

    if job is not None:
        job.report("Cast updated.", stage="cast", current=1, total=1)

    return {
        "timeline": working,
        "notes": notes,
        "cast_changes": cast_changes,
        "bound_box_ids": bound_box_ids,
    }


async def convert_prompt_with_ai(
    raw_text: str,
    *,
    advanced: bool | None = None,
    tags=(),
    carry_ms: int = 0,
    allowed_context: str = "",
    shared_prompt: str = "",
    backend_ctx=None,
) -> dict:
    """Decompose raw/pure-prose MiniMax H3 prompt text into validated `prompt_spec` v1 using the configured text LLM."""
    raw = str(raw_text or "").strip()
    if not raw:
        raise ValueError("prompt text is required for AI conversion.")

    baseline = prompt_spec.raw_to_prompt_spec(raw, advanced=advanced, tags=tags, carry_ms=carry_ms)
    eff_advanced = True if advanced is None else bool(advanced)
    schema = prompt_spec.prompt_spec_json_schema(advanced=eff_advanced, strict_llm=True)
    response_format = {
        "type": "json_schema",
        "json_schema": {
            "name": "h3_prompt_spec_convert",
            "strict": True,
            "schema": schema,
        },
    }

    preserved_slots = sorted({f"@{slot}" for _, slot in rules.mentions(raw)})
    preserved_subjects = sorted(set(re.findall(r"<Subject [1-9]\d*>", raw)))
    preserved_dialogues = re.findall(r"<d>[\s\S]*?</d>", raw)

    system_parts = [
        "You convert an existing MiniMax H3 clip prompt into a structured `prompt_spec` v1 JSON object.",
        "Return ONLY a single valid JSON object conforming strictly to the provided JSON schema.",
        "Decomposition rules:\n"
        "- Follow Shot = composition + subject_state + action_chain (initial_state -> trigger -> primary_action + additional_actions -> displacement -> contact_or_reaction -> final_state) + camera_chain (position -> movement + direction [+ secondary_movement + secondary_direction] -> speed -> amplitude -> subject_followed -> focus + depth_of_field) + environment_feedback + lighting + continuity + dialogue + scene_sound.\n"
        "- Strip ALL `Key: Value` cue prefixes from every string value; write clean natural clauses.\n"
        "- Strict camera isolation: strip ALL camera framing, shot size, angle, lens, camera movement, focus pull, bokeh, and depth-of-field phrasing out of `summary`, `style`, `subject_definitions`, `retention_analysis`, `shots[].style`, `subject_state`, `action_chain`, `lighting`, `environment_feedback`, `continuity`, `scene_sound`, and `overall_soundscape`, and relocate it cleanly into `shots[].composition` and `shots[].camera_chain` (so future visual-picker or MCP camera edits never contradict the rest of the prompt).\n"
        "- Preserve ALL existing `@imageN`, `@videoN`, `@audioN`, `<Subject N>`, and spoken dialogue lines verbatim (place dialogue lines inside `shots[].dialogue[]` with exact speakers, identity, language, delivery, and text).\n"
        "- Do NOT invent new subjects, events, or `@slot` mentions not present in the source prompt.\n"
        "- Leave inapplicable fields as `\"\"` or `[]`. Use lowercase `speed` (`\"\"`|`\"slow\"`|`\"normal\"`|`\"fast\"`) and `amplitude` (`\"\"`|`\"small\"`|`\"normal\"`|`\"large\"`).",
    ]
    if carry_ms > 0:
        system_parts.append(
            f"Clip-local timing: this clip has carry_ms={int(carry_ms)}ms; store Shot 2+ `start_ms` as clip-local milliseconds "
            f"(subtracting {int(carry_ms)}ms from any continuation `At MM:SS.mmm` clock; Shot 1 `start_ms` is always 0)."
        )
    system = "\n\n".join(system_parts)

    user_parts = [f"Source prompt to decompose into `prompt_spec` v1:\n{raw}"]
    preserve_lines = []
    if preserved_slots:
        preserve_lines.append("Reference slots to preserve verbatim: " + ", ".join(preserved_slots))
    if preserved_subjects:
        preserve_lines.append("Subject tags to preserve verbatim: " + ", ".join(preserved_subjects))
    if preserved_dialogues:
        preserve_lines.append("Dialogue tags to preserve verbatim in shots[].dialogue[]: " + " | ".join(preserved_dialogues))
    if tags:
        preserve_lines.append("Tag map: " + json.dumps(list(tags), ensure_ascii=False))
    if preserve_lines:
        user_parts.append("\n".join(preserve_lines))
    user = "\n\n".join(user_parts)

    min_max_length = ADVANCED_CLIP_MIN_MAX_LENGTH if eff_advanced else STRUCTURED_CLIP_MIN_MAX_LENGTH
    reply = await _call_backend(
        system,
        user,
        images=(),
        ctx=backend_ctx,
        response_format=response_format,
        min_max_length=min_max_length,
        seed_offset=0,
    )
    data = _extract_json(reply)
    if not isinstance(data, dict) or not isinstance(data.get("shots"), list) or not data["shots"]:
        retry_reply = await _call_backend(
            system,
            user + "\n\nYour previous reply was not valid `prompt_spec` v1 JSON with a non-empty `shots` list. Return ONLY the valid JSON object.",
            images=(),
            ctx=backend_ctx,
            response_format=response_format,
            min_max_length=min_max_length,
            seed_offset=1,
        )
        data = _extract_json(retry_reply)
        if not isinstance(data, dict) or not isinstance(data.get("shots"), list) or not data["shots"]:
            raise ValueError("The model returned an unusable prompt conversion reply. Try again.")

    adapted = _adapt_story_reply_to_v1(data)
    spec = prompt_spec.from_story_reply(adapted, advanced=eff_advanced)
    if not spec["alignment"] and baseline["prompt_spec"]["alignment"]:
        spec["alignment"] = list(baseline["prompt_spec"]["alignment"])
    if not spec["subject_definitions"] and baseline["prompt_spec"]["subject_definitions"]:
        spec["subject_definitions"] = copy.deepcopy(baseline["prompt_spec"]["subject_definitions"])
    spec = prompt_spec.validate_prompt_spec(spec)
    compiled = prompt_spec.compile_prompt_spec(spec)
    warnings = prompt_spec.lint_prompt_spec(
        spec,
        allowed_context=allowed_context,
        shared_prompt=shared_prompt,
    )
    notes: list[str] = []
    for tok in preserved_slots + preserved_subjects:
        if tok not in compiled:
            notes.append(f"AI decomposition omitted source token {tok}; review before saving.")
    return {
        "ok": True,
        "mode": "ai",
        "prompt_spec": spec,
        "compiled_prompt": compiled,
        "warnings": warnings,
        "notes": notes,
        "dropped_narratives": [],
        "unparsed_prose_shots": [],
    }

