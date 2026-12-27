"""Story outline drafting coroutine and beat normalization."""

from ..timing import FPS
import copy
import random
import re
from .. import timeline as rules
from .. import story_templates
from .schemas import (
    ID_CHARACTERS,
    ID_LENGTH,
    MAX_PLANNED_BOXES,
    MAX_TOTAL_SECONDS,
    OUTLINE_MIN_MAX_LENGTH,
    OUTLINE_NO_CAST_RESPONSE_FORMAT,
    OUTLINE_RESPONSE_FORMAT,
    PACING_GUIDANCE,
    VALID_PACINGS,
    _box_visible_frames,
    _fit_frames,
    _planned_timeline,
    _slow_note,
)
from .context import (
    _ctx_get,
    _normalize_choice,
    _story_meta,
)
from .cast_mutations import (
    _apply_cast_mutations,
    _cast_entities,
    _empty_cast_changes,
    _normalize_cast_updates,
    _promote_box_memory_to_cast,
)
from .prompt_blocks import (
    _backfill_missing_beat_cast,
    _box_track_visible_frames,
    _call_backend,
    _can_continue_from_box,
    _collect_prompt_images,
    _format_audio_clips_block,
    _format_available_pictures_block,
    _format_cast_block,
    _format_ref_descriptions,
    _format_rendered_clip_summary,
    _format_story_direction_block,
    _format_timed_text_block,
    _is_blank_starter_box,
    _parse_outline_reply,
    _prose_fallback_beats,
    _prune_stale_links,
    _rendered_box_ids_from_sequence,
)

async def outline(
    timeline_dict: dict,
    *,
    total_seconds: float | None = None,
    pacing: str | None = None,
    clip_count: int | None = None,
    replace_existing: bool | None = None,
    update_cast: bool = True,
    context_frames: int = 39,
    rendered_ids=(),
    backend_ctx=None,
) -> dict:
    """Populate or create living per-clip beats and Cast entities on `timeline_dict` using the unified dual AI backend."""
    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    working.setdefault("version", 1)
    working.setdefault("prompt", "")
    boxes = working.setdefault("boxes", [])
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")

    story = _story_meta(working)
    eff_total = float(story["total_seconds"]) if total_seconds is None else float(total_seconds)
    if eff_total < 0 or eff_total > MAX_TOTAL_SECONDS:
        raise ValueError(f"total_seconds must be between 0 and {MAX_TOTAL_SECONDS}.")
    eff_pacing = story["pacing"] if pacing is None else _normalize_choice(pacing, VALID_PACINGS, "")
    if pacing is not None and not eff_pacing:
        raise ValueError(f"pacing must be one of {', '.join(VALID_PACINGS)}.")
    if clip_count is None:
        eff_clip_count = int(story["clip_count"])
    else:
        if isinstance(clip_count, bool) or not isinstance(clip_count, int) or not 0 <= clip_count <= MAX_PLANNED_BOXES:
            raise ValueError(f"clip_count must be an integer between 0 and {MAX_PLANNED_BOXES}.")
        eff_clip_count = clip_count

    notes = []
    job = _ctx_get(backend_ctx, "job")
    if job is not None:
        job.report("Outlining story beats & cast...", stage="outline", current=0, total=1)

    rendered_set = {str(rid) for rid in (rendered_ids or ())}
    if not rendered_set:
        rendered_set = _rendered_box_ids_from_sequence(_ctx_get(backend_ctx, "sequence"))

    is_starter_blank = len(boxes) == 1 and _is_blank_starter_box(boxes[0], rendered_set)
    current_s = sum(_box_visible_frames(b) for b in boxes if isinstance(b, dict)) / FPS if boxes else 0.0
    duration_mismatch = eff_total > 0 and abs(current_s - eff_total) > 1.0
    count_mismatch = eff_clip_count > 0 and len(boxes) != eff_clip_count

    if replace_existing is True:
        creating = True
    elif replace_existing is False:
        creating = len(boxes) == 0 or is_starter_blank
        if not creating and (duration_mismatch or count_mismatch):
            reasons = []
            if duration_mismatch:
                reasons.append(f"target duration ({eff_total:g}s vs current {current_s:.1f}s)")
            if count_mismatch:
                reasons.append(f"target clip count ({eff_clip_count} vs current {len(boxes)})")
            notes.append(
                f"Existing clip structure was kept (replace_existing=False), so {' and '.join(reasons)} "
                "was not applied. Switch Existing clips to Auto or Replace unrendered to adapt clip count or duration."
            )
    else:
        creating = len(boxes) == 0 or is_starter_blank or duration_mismatch or count_mismatch

    protected_rendered = []
    if creating and boxes:
        protected_rendered = [
            copy.deepcopy(b)
            for b in boxes
            if isinstance(b, dict) and str(b.get("id") or "") in rendered_set
        ]

    used_s = sum(_box_visible_frames(b) for b in protected_rendered) / FPS if protected_rendered else 0.0
    remaining_s = max(0.0, eff_total - used_s) if eff_total > 0 else 0.0
    remaining_clips = max(0, eff_clip_count - len(protected_rendered)) if eff_clip_count > 0 else 0

    def _outline_result(suggestions=None, cast_changes=None):
        return {
            "timeline": working,
            "title": story["title"],
            "beats": [
                {
                    "box_id": b["id"],
                    "beat": b.get("beat", ""),
                    "frames": b.get("frames"),
                    "cut": bool(b.get("cut")),
                    "new_scene": bool(b.get("new_scene")),
                }
                for b in working["boxes"]
            ],
            "notes": notes,
            "suggestions": list(suggestions or ()),
            "cast_changes": cast_changes if cast_changes is not None else _empty_cast_changes(),
        }

    if creating and protected_rendered:
        target_duration_met = eff_total > 0 and remaining_s < (rules.MIN_FRESH_FRAMES / FPS)
        target_count_met = eff_clip_count > 0 and remaining_clips == 0
        if target_duration_met or target_count_met:
            dropped_unrendered = len(boxes) - len(protected_rendered)
            working["boxes"] = list(protected_rendered)
            surviving_ids = {str(b.get("id") or "") for b in working["boxes"]}
            _prune_stale_links(working, surviving_ids)
            covered_parts = []
            if target_duration_met:
                covered_parts.append(f"target duration ({used_s:.1f}s vs {eff_total:g}s)")
            if target_count_met:
                covered_parts.append(f"target clip count ({len(protected_rendered)} vs {eff_clip_count})")
            drop_suffix = (
                f" Removed {dropped_unrendered} unrendered clip(s)."
                if dropped_unrendered > 0
                else ""
            )
            notes.append(
                f"Preserved {len(protected_rendered)} already-rendered clip(s), which already cover the "
                f"{' and '.join(covered_parts)}; no new clips were added.{drop_suffix}"
            )
            return _outline_result()

    rendered_in_existing = [
        i for i, b in enumerate(boxes)
        if isinstance(b, dict) and str(b.get("id") or "") in rendered_set
    ]
    unrendered_indices = [
        i for i, b in enumerate(boxes)
        if isinstance(b, dict) and str(b.get("id") or "") not in rendered_set
    ]
    if not creating and boxes and not unrendered_indices:
        notes.append(
            f"All {len(boxes)} existing clip(s) are already rendered and locked; kept existing beats and metadata untouched."
        )
        return _outline_result()

    response_format = OUTLINE_RESPONSE_FORMAT if update_cast else OUTLINE_NO_CAST_RESPONSE_FORMAT
    template_block = story_templates.load_prompt_block(story["template"])
    system_parts = [
        "You outline a short film as a sequence of playable video clips (beats) for MiniMax H3.",
        (
            "Return a single JSON object with keys: title, continuity_notes, style, cast_updates, suggestions, beats."
            if update_cast
            else "Return a single JSON object with keys: title, continuity_notes, suggestions, beats."
        ),
        "Each beat has: beat (1-2 concrete visual sentences), seconds (number, typically 3-8s), "
        "join ('continue', 'cut', 'new_scene', or 'transition'), cast (list of exact Cast entity names appearing in that clip), "
        "place (exact Cast location entity name).",
        "Use `suggestions` to list optional missing reference images that would improve visual consistency "
        "(each with what, why, description, boxes: 1-based clip numbers), or [] if none are needed.",
    ]
    if update_cast:
        system_parts.append(
            "Cast & Style authoring (CRITICAL — populate `cast_updates`):\n"
            "- Put EVERY recurring character, creature, place/location, and key prop in `cast_updates.upsert` with "
            "`id` (existing id like `e1` when updating, or `\"\"` when creating), `name`, `kind` (`\"character\"`, `\"place\"`, or `\"prop\"`), "
            "a concrete persistent visual `description`, `voice` (for speaking characters, else `\"\"`), `pictures` "
            "(ONLY exact enabled `@imageN` slot names like `\"image17\"` from Available reference picture slots — NEVER invent `@image1`/`@image2`; use `[]` if none match), "
            "and `looks` (`[]` unless a mid-story look change starts at a known clip id).\n"
            "- Set `style` / `cast_updates.style` to a concise clean full-frame visual style sentence (no unsolicited vignette, film grain, or letterboxing) if the project has no visual style yet or needs one updated; otherwise `\"\"`.\n"
            "- Use `cast_updates.remove` only to remove obsolete Cast entities by id or name; otherwise `[]`."
        )
    if eff_pacing in PACING_GUIDANCE:
        system_parts.append(PACING_GUIDANCE[eff_pacing])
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
    cast_block = _format_cast_block(working, show_empty_hint=update_cast)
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

    if creating:
        plan_reqs = []
        if protected_rendered:
            if eff_total > 0:
                plan_reqs.append(
                    f"Plan NEW clips totaling approximately {remaining_s:.1f} seconds "
                    f"(to reach {eff_total:g}s total after {used_s:.1f}s across {len(protected_rendered)} already-rendered clip(s))."
                )
            else:
                plan_reqs.append(
                    "Choose a natural number of short playable NEW clips (typically 3-6 seconds each) to follow the already-rendered clip(s)."
                )
            if eff_clip_count > 0:
                plan_reqs.append(
                    f"Return EXACTLY {remaining_clips} new beat(s) in `beats` "
                    f"(to reach {eff_clip_count} total clip(s) after {len(protected_rendered)} already-rendered clip(s))."
                )
            if eff_pacing in PACING_GUIDANCE:
                plan_reqs.append(PACING_GUIDANCE[eff_pacing])
            plan_reqs.append(
                "Already-rendered clips locked at the start (read-only continuity context — DO NOT recreate or repeat them in `beats`; "
                "continue smoothly from the final rendered clip using `join: 'continue'` or `'cut'` as appropriate rather than restarting from scratch):"
            )
            for idx_r, rbox in enumerate(protected_rendered, 1):
                plan_reqs.append(_format_rendered_clip_summary(rbox, idx_r))
        else:
            if eff_total > 0:
                plan_reqs.append(f"Plan clips totaling approximately {eff_total:g} seconds.")
            else:
                plan_reqs.append("Choose a natural number of short playable clips (typically 3-6 seconds each).")
            if eff_clip_count > 0:
                plan_reqs.append(f"Return EXACTLY {eff_clip_count} beat(s) in `beats`.")
            if eff_pacing in PACING_GUIDANCE:
                plan_reqs.append(PACING_GUIDANCE[eff_pacing])
        user_parts.append("\n".join(plan_reqs))
    elif rendered_in_existing:
        lines = [
            "Existing clips in order (clips marked [RENDERED - LOCKED] are already rendered and read-only; DO NOT rewrite them):"
        ]
        for i, box in enumerate(boxes, 1):
            bid = str(box.get("id") or "")
            if bid and bid in rendered_set:
                lines.append(_format_rendered_clip_summary(box, i))
            else:
                dur = round(_box_visible_frames(box) / FPS, 1)
                kind = "new scene" if box.get("new_scene") else ("cut" if box.get("cut") else ("opening" if i == 1 else "continue"))
                existing = f" (current beat: {box['beat']})" if box.get("beat") else ""
                lines.append(f"- Clip {i} ({dur}s, {kind}) [UNRENDERED - NEEDS BEAT]{existing}")
        lines.append(
            f"Return EXACTLY {len(unrendered_indices)} beat(s) in `beats` for ONLY the [UNRENDERED - NEEDS BEAT] clip(s) in order."
        )
        user_parts.append("\n".join(lines))
    else:
        lines = [f"Populate one beat for each of the {len(boxes)} existing clips in order:"]
        for i, box in enumerate(boxes, 1):
            dur = round(_box_visible_frames(box) / FPS, 1)
            kind = "new scene" if box.get("new_scene") else ("cut" if box.get("cut") else ("opening" if i == 1 else "continue"))
            existing = f" (current beat: {box['beat']})" if box.get("beat") else ""
            lines.append(f"- Clip {i} ({dur}s, {kind}){existing}")
        user_parts.append("\n".join(lines))

    user = "\n\n".join(user_parts) or "Outline a short 3-clip visual scene."
    images = _collect_prompt_images(working, backend_ctx)

    first_reply = await _call_backend(
        system,
        user,
        images,
        ctx=backend_ctx,
        response_format=response_format,
        min_max_length=OUTLINE_MIN_MAX_LENGTH,
        seed_offset=0,
    )
    parsed_outline = _parse_outline_reply(first_reply)
    if parsed_outline is None:
        retry_example = (
            '{"title": "...", "continuity_notes": "...", "style": "...", '
            '"cast_updates": {"upsert": [{"id": "", "name": "...", "kind": "character", "description": "...", "voice": "", "pictures": [], "looks": []}], "remove": [], "style": ""}, '
            '"suggestions": [], "beats": [{"beat": "...", "seconds": 5, "join": "continue", "cast": ["..."], "place": "..."}]}'
            if update_cast
            else '{"title": "...", "continuity_notes": "...", "suggestions": [], "beats": [{"beat": "...", "seconds": 5, "join": "continue", "cast": [], "place": "..."}]}'
        )
        retry_user = user + f"\n\nPlease reply with ONLY a valid JSON object matching {retry_example}."
        retry_reply = await _call_backend(
            system,
            retry_user,
            images,
            ctx=backend_ctx,
            response_format=response_format,
            min_max_length=OUTLINE_MIN_MAX_LENGTH,
            seed_offset=1,
        )
        parsed_outline = _parse_outline_reply(retry_reply)
        if parsed_outline is None:
            fallback_beats = _prose_fallback_beats(retry_reply) or _prose_fallback_beats(first_reply)
            if not fallback_beats:
                raise ValueError("The model returned an empty outline reply.")
            parsed_outline = {
                "title": "",
                "continuity_notes": "",
                "style": "",
                "cast_updates": _normalize_cast_updates(None),
                "new_cast": [],
                "suggestions": [],
                "beats": fallback_beats,
            }
            notes.append("Model returned plain text instead of JSON for outline; converted lines into beats.")

    if creating and eff_clip_count > 0:
        max_beats = remaining_clips if protected_rendered else eff_clip_count
    else:
        max_beats = MAX_PLANNED_BOXES
    beats = parsed_outline["beats"][:max_beats]
    if parsed_outline["title"] and not story["title"].strip():
        story["title"] = parsed_outline["title"]
    if parsed_outline["continuity_notes"]:
        story["continuity_notes"] = parsed_outline["continuity_notes"]
    working["story"] = story

    cast_changes = _empty_cast_changes()
    if update_cast:
        enriched_updates = _backfill_missing_beat_cast(working, parsed_outline["cast_updates"], beats)
        _, cast_changes = _apply_cast_mutations(working, enriched_updates, backend_ctx=backend_ctx)

    entities = _cast_entities(working)
    by_name = {str(e.get("name") or "").strip().casefold(): e for e in entities if e.get("name")}
    has_bible_entities = bool(entities)

    def _schedule_for_beat(item):
        ent_ids = []
        for cname in item.get("cast") or ():
            ent = by_name.get(cname.casefold())
            if ent and ent["id"] not in ent_ids:
                ent_ids.append(ent["id"])
        place_ent = by_name.get(str(item.get("place") or "").casefold())
        if place_ent and place_ent.get("kind") != "place":
            place_ent = None
        if not ent_ids and not place_ent:
            return None
        return {"entities": [eid for eid in ent_ids if not place_ent or eid != place_ent["id"]],
                "place": place_ent["id"] if place_ent else None}

    if creating:
        tracks_list = working.get("tracks") if isinstance(working.get("tracks"), list) else None
        video_track_id = (
            next(
                (
                    t["id"]
                    for t in tracks_list
                    if isinstance(t, dict)
                    and t.get("type") == "video"
                    and isinstance(t.get("id"), str)
                    and t["id"]
                ),
                None,
            )
            if tracks_list is not None
            else None
        )
        track_cursor = 0
        prev_box = None
        prev_is_first_on_track = False
        if protected_rendered:
            if video_track_id is not None:
                same_track = sorted(
                    (
                        b
                        for b in protected_rendered
                        if b.get("track") == video_track_id and type(b.get("start")) is int
                    ),
                    key=lambda b: b["start"],
                )
                if same_track:
                    for pos_r, rbox in enumerate(same_track):
                        r_fresh = bool(rbox.get("cut")) or pos_r == 0
                        end_f = rbox["start"] + _box_track_visible_frames(rbox, is_fresh=r_fresh)
                        if end_f >= track_cursor:
                            track_cursor = end_f
                            prev_box = rbox
                            prev_is_first_on_track = (pos_r == 0)
            else:
                prev_box = protected_rendered[-1]
                prev_is_first_on_track = (len(protected_rendered) == 1)

        if protected_rendered:
            can_continue_first = _can_continue_from_box(
                prev_box,
                is_first_on_track=prev_is_first_on_track,
                context_frames=context_frames,
            )
            first_is_cut = (not can_continue_first) or (beats[0]["join"] in ("cut", "new_scene"))
            first_is_scene = first_is_cut and (beats[0]["join"] == "new_scene")
            cuts = [first_is_cut if i == 0 else (item["join"] in ("cut", "new_scene")) for i, item in enumerate(beats)]
            scenes = [first_is_scene if i == 0 else (item["join"] == "new_scene") for i, item in enumerate(beats)]
            fresh = [bool(cut) for cut in cuts]
        else:
            cuts = [i > 0 and item["join"] in ("cut", "new_scene") for i, item in enumerate(beats)]
            scenes = [i > 0 and item["join"] == "new_scene" for i, item in enumerate(beats)]
            fresh = [i == 0 or cut for i, cut in enumerate(cuts)]

        secs = [item["seconds"] for item in beats]
        target_for_new = remaining_s if (protected_rendered and eff_total > 0) else eff_total
        try:
            frames = _fit_frames(secs, fresh, context_frames, target_for_new or 0)
        except ValueError as err:
            notes.append(f"Adjusted clip lengths individually because target total couldn't fit exactly: {err}")
            frames = [
                min(rules.snap_frames(round(s * FPS), is_new), rules.frame_limits(is_new, context_frames)[1])
                for s, is_new in zip(secs, fresh)
            ]
        slow = _slow_note(frames, fresh, context_frames)
        if slow:
            notes.append(slow)
        planned = _planned_timeline(working.get("prompt", ""), frames, cuts, scenes)
        used_box_ids = {str(b.get("id") or "") for b in protected_rendered}
        if tracks_list is not None:
            for t in tracks_list:
                if isinstance(t, dict) and isinstance(t.get("id"), str) and t["id"]:
                    used_box_ids.add(t["id"])
            for b in protected_rendered:
                for lyr in b.get("layers") or ():
                    if isinstance(lyr, dict) and isinstance(lyr.get("id"), str) and lyr["id"]:
                        used_box_ids.add(lyr["id"])
        new_boxes = list(protected_rendered)
        for idx_new, (box_obj, item) in enumerate(zip(planned.boxes, beats)):
            bid = box_obj.id
            while not bid or bid in used_box_ids:
                bid = "".join(random.choice(ID_CHARACTERS) for _ in range(ID_LENGTH))
            used_box_ids.add(bid)
            sched = _schedule_for_beat(item)
            entry_cut = bool(cuts[idx_new])
            entry_new_scene = bool(entry_cut and scenes[idx_new])
            entry = {
                "id": bid,
                "frames": box_obj.frames,
                "prompt": "",
                "seed": box_obj.seed,
                "cut": entry_cut,
                "first": "",
                "last": "",
                "memory": "cast" if (has_bible_entities and sched is not None) else "scene",
                "beat": item["beat"],
                "ending_summary": "",
                "story_outdated": False,
                "prompt_origin": "ai",
            }
            if video_track_id is not None:
                entry["track"] = video_track_id
                entry["start"] = track_cursor
                track_cursor += int(box_obj.frames)
            if entry_new_scene:
                entry["new_scene"] = True
            if item["join"] == "transition":
                entry["join"] = {"kind": "transition", "note": ""}
            if sched is not None:
                entry["schedule"] = sched
            new_boxes.append(entry)
        working["boxes"] = new_boxes
        surviving_ids = {str(b.get("id") or "") for b in new_boxes}
        _prune_stale_links(working, surviving_ids)
        if protected_rendered:
            dropped_unrendered = len(boxes) - len(protected_rendered)
            if dropped_unrendered > 0 and eff_total > 0:
                notes.append(
                    f"Preserved {len(protected_rendered)} already-rendered clip(s) ({used_s:.1f}s), "
                    f"replaced {dropped_unrendered} unrendered clip(s), and planned {len(beats)} new clip(s) toward {eff_total:g}s."
                )
            elif eff_total > 0:
                notes.append(
                    f"Preserved {len(protected_rendered)} already-rendered clip(s) ({used_s:.1f}s) "
                    f"and planned {len(beats)} new unrendered clip(s) to reach ~{eff_total:g}s."
                )
            elif dropped_unrendered > 0:
                notes.append(
                    f"Preserved {len(protected_rendered)} already-rendered clip(s) while replacing {dropped_unrendered} unrendered clip(s)."
                )
            else:
                notes.append(
                    f"Preserved {len(protected_rendered)} already-rendered clip(s) and planned {len(beats)} new unrendered clip(s)."
                )
    else:
        if rendered_in_existing:
            if len(beats) == len(boxes):
                pairs = [(idx, beats[idx]) for idx in unrendered_indices]
            else:
                pairs = list(zip(unrendered_indices, beats))
            notes.append(
                f"Kept {len(rendered_in_existing)} already-rendered clip(s) untouched while updating {len(unrendered_indices)} unrendered clip(s)."
            )
        else:
            pairs = [(idx, beats[idx]) for idx in range(min(len(boxes), len(beats)))]
        for idx, item in pairs:
            box = boxes[idx]
            if str(box.get("id") or "") in rendered_set:
                continue
            box["beat"] = item["beat"]
            if "prompt_origin" not in box:
                box["prompt_origin"] = "manual" if str(box.get("prompt") or "").strip() else "ai"
            sched = _schedule_for_beat(item)
            if sched is not None and (not box.get("schedule") or update_cast):
                box["schedule"] = sched
                _promote_box_memory_to_cast(working, box)

    return _outline_result(parsed_outline.get("suggestions") or [], cast_changes)


_SHOT_TRANSITION_RE = re.compile(
    r"^(?:the camera cuts to|the shot (?:cuts|transitions|changes|switches) to|the view continues without a cut\.)\s*",
    re.IGNORECASE,
)


_DEF_LINE_START_RE = re.compile(
    r"^[ \t]*(?:<(?:Subject|Picture|Video|Audio)\s+[1-9]\d*>|@(?:image|video_audio|video|audio)[1-9]\d*)\b"
)

