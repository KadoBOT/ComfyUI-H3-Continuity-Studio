"""Chunk edit and bridge prompt drafting coroutines."""

from ..timing import FPS
import asyncio
import copy
from .. import nodes
from .. import patches
import re
from .. import timeline as rules
from .. import story_templates
from .schemas import (
    BRIDGE_DRAFT_RESPONSE_FORMAT,
    CHUNK_EDIT_RESPONSE_FORMAT,
)
from .context import (
    _allowed_slots,
    _box_index_by_id,
    _clean_prose,
    _extract_json,
    _parse_timeline_safe,
    _sanitize_mentions,
    _story_meta,
)
from .prompt_blocks import (
    _call_backend,
    _format_cast_block,
    _format_ref_descriptions,
)
from .chunk_bridge_helpers import (
    _build_chunk_media_spec,
    _clip_rendered_frames_and_ctx,
    _extract_bridge_edge_keyframes,
    _format_chunk_history,
    _parse_bridge_reply,
    _parse_chunk_edit_reply,
    _resolve_clip_base_entry,
    _resolve_effective_media_route,
    _resolve_sequence_folder,
)

async def draft_chunk_edit(
    timeline_dict: dict,
    box_id: str,
    patch_id: str | None = None,
    *,
    patch_kind: str | None = None,
    instruction: str = "",
    history: list | None = None,
    in_frame: int | None = None,
    out_frame: int | None = None,
    exit_mode: str | None = None,
    audio_mode: str | None = None,
    loosen_ref: bool | None = None,
    current_prompt: str | None = None,
    context_frames: int = 39,
    chunk_media_mode: str | None = None,
    backend_ctx=None,
) -> dict:
    """Multi-turn AI Assist for editing a `[in_frame, out_frame)` chunk patch. Never queues GPU video generation."""
    if not isinstance(timeline_dict, dict):
        raise ValueError("timeline must be a JSON object.")
    working = copy.deepcopy(timeline_dict)
    boxes = working.get("boxes")
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")
    clean_box_id = str(box_id or "").strip()
    if not clean_box_id:
        raise ValueError("box_id is required.")
    idx = _box_index_by_id(working, clean_box_id)
    if idx is None:
        raise ValueError(f"Clip {clean_box_id!r} was not found in the timeline.")
    box = boxes[idx]

    patch = None
    clean_patch_id = str(patch_id or "").strip() or None
    if clean_patch_id is not None:
        for item in box.get("patches") or []:
            if isinstance(item, dict) and str(item.get("id") or "") == clean_patch_id:
                patch = item
                break
        if patch is None and (in_frame is None or out_frame is None):
            raise ValueError(f"Patch {clean_patch_id!r} was not found on clip {clean_box_id!r}.")

    eff_in = patch.get("in_frame") if (in_frame is None and patch is not None) else in_frame
    eff_out = patch.get("out_frame") if (out_frame is None and patch is not None) else out_frame
    if type(eff_in) is not int or type(eff_out) is not int:
        raise ValueError("Chunk edit requires integer in_frame and out_frame (or an existing patch_id).")
    if eff_in < 0 or eff_out <= eff_in:
        raise ValueError(f"Chunk range [{eff_in}, {eff_out}) is invalid.")

    raw_kind = patch_kind if patch_kind is not None else ((patch.get("kind") if patch else None) or "ai_chunk")
    eff_kind = str(raw_kind or "ai_chunk").strip().lower()
    if eff_kind not in patches.PATCH_KINDS:
        raise ValueError(f"patch_kind must be one of {patches.PATCH_KINDS!r}.")
    is_audio_patch = eff_kind == "audio_patch"

    raw_exit = exit_mode if exit_mode is not None else (patch.get("exit_mode") if patch else "keep_ending")
    default_exit_mode = str(raw_exit or "keep_ending").strip().lower()
    if default_exit_mode not in patches.EXIT_MODES:
        raise ValueError(f"exit_mode must be one of {patches.EXIT_MODES!r}.")

    raw_audio = audio_mode if audio_mode is not None else (patch.get("audio_mode") if patch else ("regenerate" if is_audio_patch else "keep_original"))
    default_audio_mode = str(raw_audio or ("regenerate" if is_audio_patch else "keep_original")).strip().lower()
    if default_audio_mode == "preserve_source":
        default_audio_mode = "keep_original"
    if is_audio_patch and default_audio_mode in patches.AUDIO_PATCH_MODES:
        default_audio_mode = "regenerate"
    if default_audio_mode not in patches.VISUAL_AUDIO_MODES:
        raise ValueError(f"audio_mode must be one of {patches.VISUAL_AUDIO_MODES!r}.")

    if loosen_ref is not None:
        if not isinstance(loosen_ref, bool):
            raise ValueError("loosen_ref must be a boolean.")
        default_loosen_ref = loosen_ref
    elif patch is not None:
        default_loosen_ref = str(patch.get("ref_mode") or "video_ref").strip().lower() == "no_video_ref"
    else:
        default_loosen_ref = False

    eff_prompt = str(
        current_prompt if current_prompt is not None else ((patch.get("prompt") if patch else "") or "")
    ).strip()

    if history is None:
        eff_history = copy.deepcopy(patch.get("ai_history")) if (patch and isinstance(patch.get("ai_history"), list)) else []
    else:
        if not isinstance(history, list):
            raise ValueError("history must be a list of conversation turns.")
        eff_history = history

    clean_instruction = str(instruction or "").strip()
    if not clean_instruction and not eff_history:
        raise ValueError("instruction is required.")

    parsed = _parse_timeline_safe(working)

    def _resolve_media_sync():
        with nodes.SEQUENCE_LOCK:
            seq_name, seq_folder, manifest = _resolve_sequence_folder(backend_ctx)
            base_res = _resolve_clip_base_entry(seq_folder, parsed, working, manifest, idx)
            base_ent = base_res[1] if base_res is not None else None
            cm = _build_chunk_media_spec(seq_name, seq_folder, base_res, eff_in, eff_out)
        req, pre = _resolve_effective_media_route(
            backend_ctx,
            chunk_media_mode,
            has_chunk_media=cm is not None,
        )
        return base_ent, cm, req, pre

    base_entry, chunk_media, req_mode, pre_route = await asyncio.to_thread(_resolve_media_sync)

    rendered_frames, base_ctx = _clip_rendered_frames_and_ctx(
        parsed, working, idx, base_entry, context_frames=context_frames
    )
    max_limit = int(working.get("max_frames") or patches.MAX_FRAMES)
    try:
        window = patches.compute_window(
            rendered_frames=rendered_frames,
            context_frames=base_ctx,
            in_frame=eff_in,
            out_frame=eff_out,
            exit_mode=default_exit_mode,
            max_frames=patches.MAX_FRAMES,
            carry_budget=max(patches.GRID_BASE, int(context_frames)),
        )
    except ValueError:
        if max_limit > patches.MAX_FRAMES:
            window = patches.compute_window(
                rendered_frames=rendered_frames,
                context_frames=base_ctx,
                in_frame=eff_in,
                out_frame=eff_out,
                exit_mode=default_exit_mode,
                max_frames=max_limit,
                carry_budget=max(patches.GRID_BASE, int(context_frames)),
            )
        else:
            raise

    story = _story_meta(working)
    template_block = story_templates.load_prompt_block(story["template"])
    if is_audio_patch:
        json_example = (
            '{"prompt": "...", "exit_mode": "keep_ending", "audio_mode": "regenerate", '
            '"loosen_ref": true, "note": "..."}'
        )
        system_parts = [
            "You are MiniMax H3's Audio Patch AI Assistant. You draft a concise, ready-to-render AUDIO-ONLY prompt "
            "to re-synthesize ONLY the soundtrack over a selected sub-clip range `[in_frame, out_frame)` while the "
            "existing video frames remain completely frozen.",
            "Reference rule: NEVER write `@chunk`, `@imageN`, or `@videoN` — video tokens are frozen in audio-only "
            "mode. You may mention connected voice/audio reference slots (`@audio1`–`@audio3`) when appropriate.",
            "Prompt guidance: Focus strictly on sound design — spoken dialogue (wrapped in "
            "`<d>[Language] spoken words</d>`), vocal delivery/tone, room ambience, footsteps, foley, sound effects, "
            "and musical cues synced to the on-screen action. Avoid describing new visual blocking or camera moves.",
            "Always set `exit_mode` to `\"keep_ending\"`, `audio_mode` to `\"regenerate\"`, and `loosen_ref` to `true`.",
            f"Reply with a single flat JSON object: {json_example}.",
            "Put a brief 1-sentence explanation of your audio edit in `note`.",
        ]
    else:
        json_example = (
            '{"prompt": "...", "exit_mode": "keep_ending", "audio_mode": "keep_original", '
            '"loosen_ref": false, "note": "..."}'
        )
        system_parts = [
            "You are MiniMax H3's Chunk Edit AI Assistant. You draft a concise, ready-to-render prompt and render settings "
            "to re-render ONLY a selected sub-clip chunk `[in_frame, out_frame)` of an existing video clip.",
            "Reference rule: ALWAYS refer to the selected original video chunk as `@chunk` (NEVER write raw `@video1` — "
            "H3 maps `@chunk` to `<Video 1>` automatically and shifts any external `@videoN` references).",
            "If you set `loosen_ref` to `true`, omit `@chunk` so H3 generates fresh motion/lip-sync unconstrained by the "
            "original chunk video reference.",
            "Mode recommendation rules:\n"
            "- Set `exit_mode` to `\"continue_to_end\"` when the edit makes a major blocking, camera, staging, lighting, "
            "costume, or prop change that should carry forward to the end of the clip instead of snapping back to the "
            "original ending; otherwise use `\"keep_ending\"` for localized fixes that blend smoothly back into the tail.\n"
            "- Set `loosen_ref` to `true` (and `audio_mode` to `\"regenerate\"`) when changing spoken dialogue / lip-sync "
            "or replacing subject motion substantially so the original footage reference does not fight the new speech or "
            "blocking; otherwise keep `loosen_ref` `false`.\n"
            "- Set `audio_mode` to `\"keep_original\"` for visual-only edits, or `\"regenerate\"` when dialogue, voice, "
            "foley, or sound effects must change.",
            f"Reply with a single flat JSON object: {json_example}.",
            "Write natural visual prose in `prompt`, wrap any spoken dialogue in `<d>[Language] spoken words</d>`, "
            "and put a brief 1-sentence explanation of your edit and mode choices in `note`.",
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
        user_parts.append(f"Story title: {story['title'].strip()}")
    if story["premise"].strip():
        user_parts.append(f"Premise: {story['premise'].strip()}")
    if story["continuity_notes"].strip():
        user_parts.append(f"Continuity notes: {story['continuity_notes'].strip()}")
    if working.get("prompt"):
        user_parts.append(f"Shared style/direction: {working['prompt']}")

    cast_block = _format_cast_block(working, box_index=idx)
    if cast_block:
        user_parts.append(cast_block)
    ref_block = _format_ref_descriptions(working)
    if ref_block:
        user_parts.append(ref_block)

    clip_dur_s = rendered_frames / FPS
    chunk_frames = eff_out - eff_in
    chunk_dur_s = chunk_frames / FPS
    snapped_dur_s = max(0, window.snapped_end - window.snapped_start) / FPS
    clip_lines = [
        f"Target clip: Clip {idx + 1} ({clean_box_id}), total duration {clip_dur_s:.2f}s ({rendered_frames} frames).",
        f"Selected chunk range: frames [{eff_in}, {eff_out}) ({eff_in / FPS:.2f}s–{eff_out / FPS:.2f}s, {chunk_dur_s:.2f}s / {chunk_frames} frames).",
        *(
            ["Patch kind: audio_patch (audio-only re-synthesis; video frames stay frozen)."]
            if is_audio_patch
            else [
                f"Snapped H3 17-frame patch window: frames [{window.snapped_start}, {window.snapped_end}) ({snapped_dur_s:.2f}s; "
                f"prefix_pin={window.has_prefix_pin}, suffix_pin={window.has_suffix_pin}, full_clip={window.is_full_clip})."
            ]
        ),
        f"Current patch settings: exit_mode={default_exit_mode}, audio_mode={default_audio_mode}, loosen_ref={str(default_loosen_ref).lower()}.",
    ]
    beat_text = str(box.get("beat") or "").strip()
    if beat_text:
        clip_lines.append(f"Clip beat: {beat_text}")
    box_prompt = str(box.get("prompt") or "").strip()
    if box_prompt:
        clip_lines.append(f"Clip prompt:\n{box_prompt}")
    ending_summary = str(box.get("ending_summary") or "").strip()
    if ending_summary:
        clip_lines.append(f"Clip ending summary: {ending_summary}")
    if eff_prompt:
        clip_lines.append(f"Current patch draft prompt:\n{eff_prompt}")
    user_parts.append("\n".join(clip_lines))

    history_block = _format_chunk_history(eff_history)
    if history_block:
        user_parts.append(history_block)

    if clean_instruction:
        user_parts.append(f"User edit instruction: {clean_instruction}")
    else:
        user_parts.append("Refine the patch prompt based on the conversation above.")

    user = "\n\n".join(user_parts)
    media_route = {}
    first_reply = await _call_backend(
        system,
        user,
        (),
        ctx=backend_ctx,
        response_format=CHUNK_EDIT_RESPONSE_FORMAT,
        seed_offset=0,
        chunk_media=chunk_media,
        chunk_media_mode=req_mode,
        media_route_out=media_route,
    )
    parsed_edit = _parse_chunk_edit_reply(
        first_reply,
        default_exit_mode=default_exit_mode,
        default_audio_mode=default_audio_mode,
        default_loosen_ref=default_loosen_ref,
    )
    used_prose_fallback = False

    if parsed_edit is None:
        retry_user = user + f"\n\nPlease reply with ONLY a valid JSON object: {json_example}."
        retry_reply = await _call_backend(
            system,
            retry_user,
            (),
            ctx=backend_ctx,
            response_format=CHUNK_EDIT_RESPONSE_FORMAT,
            seed_offset=1,
            chunk_media=chunk_media,
            chunk_media_mode=req_mode,
            media_route_out=media_route,
        )
        parsed_edit = _parse_chunk_edit_reply(
            retry_reply,
            default_exit_mode=default_exit_mode,
            default_audio_mode=default_audio_mode,
            default_loosen_ref=default_loosen_ref,
        )
        if parsed_edit is None:
            prose = _clean_prose(retry_reply) or _clean_prose(first_reply)
            if not prose or (prose.lstrip().startswith(("{", "[")) and isinstance(_extract_json(prose), (dict, list))):
                raise ValueError(f"Model returned an unusable chunk edit reply for clip {clean_box_id}.")
            used_prose_fallback = True
            parsed_edit = {
                "prompt": prose,
                "exit_mode": default_exit_mode,
                "audio_mode": default_audio_mode,
                "loosen_ref": default_loosen_ref,
                "note": "Model returned plain prose after retry; accepted directly as patch prompt.",
            }

    allowed, shared = _allowed_slots(working, box, backend_ctx)
    sanitize_notes = []
    max_ext_videos = rules.MAX_REF_VIDEOS if parsed_edit["loosen_ref"] else (rules.MAX_REF_VIDEOS - 1)
    final_prompt = _sanitize_mentions(
        parsed_edit["prompt"],
        allowed,
        shared,
        notes=sanitize_notes,
        max_videos=max_ext_videos,
    )
    note_parts = [parsed_edit["note"]] if parsed_edit["note"] else []
    note_parts.extend(sanitize_notes)
    final_note = " ".join(part for part in note_parts if part).strip()

    final_media_route = dict(media_route) if media_route else dict(pre_route)
    if chunk_media is None:
        final_media_route = dict(pre_route)

    return {
        "ok": True,
        "prompt": final_prompt,
        "exit_mode": parsed_edit["exit_mode"],
        "audio_mode": parsed_edit["audio_mode"],
        "loosen_ref": parsed_edit["loosen_ref"],
        "note": final_note,
        "media_route": final_media_route,
        "window": {
            "in_frame": eff_in,
            "out_frame": eff_out,
            "snapped_start": window.snapped_start,
            "snapped_end": window.snapped_end,
            "has_prefix_pin": window.has_prefix_pin,
            "has_suffix_pin": window.has_suffix_pin,
            "is_full_clip": window.is_full_clip,
        },
        "used_prose_fallback": used_prose_fallback,
    }


async def draft_bridge_prompt(
    timeline_dict: dict,
    before_box_id: str | None,
    after_box_id: str,
    *,
    instruction: str = "",
    bridge_frames: int | None = None,
    bridge_mode: str | None = None,
    left_frames: int | None = None,
    right_frames: int | None = None,
    camera: dict | None = None,
    seam_mode: str | None = None,
    audio_mode: str | None = None,
    backend_ctx=None,
) -> dict:
    """Draft a transition bridge prompt (`insert`, `flf2va`, or zero-time `edit`) from boundary keyframes via PyAV."""
    if not isinstance(timeline_dict, dict):
        raise ValueError("timeline must be a JSON object.")
    working = copy.deepcopy(timeline_dict)
    boxes = working.get("boxes")
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")

    clean_after_id = str(after_box_id or "").strip()
    if not clean_after_id:
        raise ValueError("after_box_id is required.")
    after_idx = _box_index_by_id(working, clean_after_id)
    if after_idx is None:
        raise ValueError(f"After clip {clean_after_id!r} was not found in the timeline.")

    parsed = _parse_timeline_safe(working)
    clean_before_id = str(before_box_id or "").strip()
    if not clean_before_id:
        prev_idx = rules.previous_index(parsed, after_idx) if (parsed is not None and after_idx < len(parsed.boxes)) else (after_idx - 1 if after_idx > 0 else None)
        if prev_idx is None:
            raise ValueError("before_box_id is required.")
        before_idx = prev_idx
        clean_before_id = str(boxes[before_idx].get("id") or "")
    else:
        before_idx = _box_index_by_id(working, clean_before_id)
        if before_idx is None:
            raise ValueError(f"Before clip {clean_before_id!r} was not found in the timeline.")

    if clean_before_id == clean_after_id:
        raise ValueError("before_box_id and after_box_id must be different clips.")

    existing_bridge = next(
        (br for br in (working.get("bridges") or [])
         if isinstance(br, dict) and str(br.get("before") or "") == clean_after_id),
        None,
    )
    eff_mode = bridge_mode if bridge_mode is not None else (
        str(existing_bridge.get("mode") or "insert") if existing_bridge else "insert"
    )
    if eff_mode not in ("insert", "flf2va", "edit"):
        raise ValueError(f"bridge_mode must be 'insert', 'flf2va', or 'edit', got {eff_mode!r}.")

    eff_left = left_frames if left_frames is not None else (
        existing_bridge.get("left") if (existing_bridge and type(existing_bridge.get("left")) is int) else None
    )
    eff_right = right_frames if right_frames is not None else (
        existing_bridge.get("right") if (existing_bridge and type(existing_bridge.get("right")) is int) else None
    )
    if eff_mode == "edit":
        if eff_left is None or eff_right is None:
            eff_left = eff_left if eff_left is not None else 18
            eff_right = eff_right if eff_right is not None else 19
        if isinstance(eff_left, bool) or not isinstance(eff_left, int) or eff_left < 1:
            raise ValueError("left_frames must be a positive integer.")
        if isinstance(eff_right, bool) or not isinstance(eff_right, int) or eff_right < 1:
            raise ValueError("right_frames must be a positive integer.")

    eff_camera = camera if camera is not None else (
        existing_bridge.get("camera") if (existing_bridge and isinstance(existing_bridge.get("camera"), dict)) else None
    )
    if eff_camera is not None and not isinstance(eff_camera, dict):
        raise ValueError("camera must be a JSON object.")

    eff_seam_mode = seam_mode if seam_mode is not None else (
        str(existing_bridge.get("seam_mode") or "auto") if existing_bridge else "auto"
    )
    if eff_seam_mode not in rules.BRIDGE_SEAM_MODES:
        raise ValueError(f"seam_mode must be one of {rules.BRIDGE_SEAM_MODES}, got {eff_seam_mode!r}.")

    eff_audio_mode = audio_mode if audio_mode is not None else (
        str(existing_bridge.get("audio_mode") or "keep_original") if existing_bridge else "keep_original"
    )
    if eff_audio_mode not in rules.BRIDGE_AUDIO_MODES:
        raise ValueError(f"audio_mode must be one of {rules.BRIDGE_AUDIO_MODES}, got {eff_audio_mode!r}.")

    before_box = boxes[before_idx]
    after_box = boxes[after_idx]

    def _extract_edges_sync():
        with nodes.SEQUENCE_LOCK:
            _, seq_folder, manifest = _resolve_sequence_folder(backend_ctx)
            b_imgs, b_src = _extract_bridge_edge_keyframes(
                seq_folder, manifest, parsed, working, before_idx, "before",
                bridge_mode=eff_mode, anchor_inset=eff_left if eff_mode == "edit" else None,
            )
            a_imgs, a_src = _extract_bridge_edge_keyframes(
                seq_folder, manifest, parsed, working, after_idx, "after",
                bridge_mode=eff_mode, anchor_inset=eff_right if eff_mode == "edit" else None,
            )
        return b_imgs, b_src, a_imgs, a_src

    before_imgs, before_src, after_imgs, after_src = await asyncio.to_thread(_extract_edges_sync)
    edge_images = [*before_imgs, *after_imgs]

    eff_bridge_frames = bridge_frames
    if eff_mode == "edit":
        eff_bridge_frames = int(eff_left) + int(eff_right)
    elif eff_bridge_frames is None and existing_bridge and type(existing_bridge.get("frames")) is int:
        eff_bridge_frames = existing_bridge["frames"]

    story = _story_meta(working)
    template_block = story_templates.load_prompt_block(story["template"])
    json_example = '{"prompt": "...", "note": "..."}'
    if eff_mode == "edit":
        system_parts = [
            "You write one concise MiniMax H3 zero-time in-place Ref2VA transition bridge that moves seamlessly "
            "from the outgoing shot into the incoming shot in one continuous single-take camera shot with zero hard cuts.",
            "Write natural visual transition prose describing the continuous camera move, lighting shift, and "
            "subjects sweeping smoothly from the outgoing anchor into the incoming anchor. Honor any requested "
            "camera movement and seam_mode.",
            "STRICT RULES: Do NOT include `@imageN`, `@videoN`, `@audioN`, `@chunk`, `<Video 1>`, or `<Video 2>` tags "
            "(the studio supplies the `<Video 1>`/`<Video 2>` transition header automatically). "
            "Do NOT use screen-FX or film-artifact words (`lens flare`, `light leak`, `flicker`, `overlay`, "
            "`vignette`, `grain`, `35mm`, `16mm`, `anamorphic`, `vintage`, `analog`, `scratches`, `letterbox`, `VHS`, `CRT`).",
            f"Reply with a single flat JSON object: {json_example}.",
            "Put the ready-to-render bridge transition prose in `prompt`, and a concise 1-sentence director's note in `note`.",
        ]
    elif eff_mode == "flf2va":
        system_parts = [
            "You write one concise MiniMax H3 FL2VA insertion bridge connecting Picture 1 (final frame of BEFORE) "
            "into Picture 2 (first frame of AFTER).",
            "Write natural visual transition prose describing the continuous camera move, lighting shift, and "
            "subjects connecting Picture 1 into Picture 2. Honor any requested camera movement and seam_mode.",
            "STRICT RULES: Do NOT include `@imageN`, `@videoN`, `@audioN`, `@chunk`, or `<Video 1>` tags. "
            "Do NOT use screen-FX or film-artifact words (`lens flare`, `light leak`, `flicker`, `overlay`, "
            "`vignette`, `grain`, `35mm`, `16mm`, `anamorphic`, `vintage`, `analog`, `scratches`, `letterbox`, `VHS`, `CRT`).",
            f"Reply with a single flat JSON object: {json_example}.",
            "Put the ready-to-render bridge transition prose in `prompt`, and a concise 1-sentence director's note in `note`.",
        ]
    else:
        system_parts = [
            "You write one concise MiniMax H3 insertion-bridge prompt that connects the closing moments of the BEFORE clip "
            "smoothly into the opening moments of the AFTER clip.",
            "H3 insertion bridges render between the carried tail of BEFORE and the frozen opening of AFTER without external "
            "reference slots: describe subjects, clothing, setting, camera movement, lighting change, and continuous soundscape "
            "directly in natural visual prose. Do NOT include `@imageN`, `@videoN`, `@audioN`, or `@chunk` tags.",
            f"Reply with a single flat JSON object: {json_example}.",
            "Put the ready-to-render bridge transition prompt in `prompt`, and a concise 1-sentence director's note in `note`.",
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
        user_parts.append(f"Story title: {story['title'].strip()}")
    if story["premise"].strip():
        user_parts.append(f"Premise: {story['premise'].strip()}")
    if story["continuity_notes"].strip():
        user_parts.append(f"Continuity notes: {story['continuity_notes'].strip()}")
    if working.get("prompt"):
        user_parts.append(f"Shared style/direction: {working['prompt']}")

    cast_block = _format_cast_block(working, include_refs=False)
    if cast_block:
        user_parts.append(cast_block)

    if eff_mode == "edit":
        user_parts.append(
            f"Bridge mode: edit (zero-time in-place Ref2VA two-clip transition across {eff_left} frames "
            f"before cut + {eff_right} frames after cut = {eff_bridge_frames} frames, {eff_bridge_frames / FPS:.2f}s)."
        )
        user_parts.append(
            f"Audio mode: {eff_audio_mode} "
            + ("(original untouched audio is kept and pinned during generation)."
               if eff_audio_mode == "keep_original"
               else "(fresh synchronized transition audio will be generated).")
        )
    elif eff_mode == "flf2va":
        if eff_bridge_frames:
            user_parts.append(f"Bridge mode: flf2va insert, {eff_bridge_frames} frames ({eff_bridge_frames / FPS:.2f}s).")
        else:
            user_parts.append("Bridge mode: flf2va insert.")
    elif eff_bridge_frames:
        user_parts.append(f"Bridge length: {eff_bridge_frames} frames ({eff_bridge_frames / FPS:.2f}s).")

    if eff_camera:
        cam_bits = [
            f"{k}={eff_camera[k]}"
            for k in (
                "movement", "direction",
                "secondary_movement", "secondary_direction",
                "speed", "amplitude",
                "movement_id", "variant_id",
                "secondary_movement_id", "secondary_variant_id",
            )
            if eff_camera.get(k)
        ]
        if cam_bits:
            user_parts.append("Requested camera movement: " + ", ".join(cam_bits))
    if eff_mode in ("flf2va", "edit"):
        user_parts.append(f"Seam handling (seam_mode): {eff_seam_mode}")

    before_lines = [f"BEFORE clip: Clip {before_idx + 1} ({clean_before_id})"]
    if before_src:
        anchor_lbl = (
            "anchor keyframe(s) ending at the outgoing anchor"
            if eff_mode == "edit"
            else ("anchor keyframe(s) ending at outgoing Picture 1" if eff_mode == "flf2va" else "closing keyframe(s)")
        )
        before_lines.append(f"Visual source: {before_src} ({len(before_imgs)} {anchor_lbl} attached)")
    if str(before_box.get("beat") or "").strip():
        before_lines.append(f"Beat: {str(before_box['beat']).strip()}")
    if str(before_box.get("prompt") or "").strip():
        before_lines.append(f"Prompt: {str(before_box['prompt']).strip()}")
    if str(before_box.get("ending_summary") or "").strip():
        before_lines.append(f"Ending summary: {str(before_box['ending_summary']).strip()}")
    user_parts.append("\n".join(before_lines))

    after_lines = [f"AFTER clip: Clip {after_idx + 1} ({clean_after_id})"]
    if after_src:
        anchor_lbl = (
            "anchor keyframe(s) starting at the incoming anchor"
            if eff_mode == "edit"
            else ("anchor keyframe(s) starting at incoming Picture 2" if eff_mode == "flf2va" else "opening keyframe(s)")
        )
        after_lines.append(f"Visual source: {after_src} ({len(after_imgs)} {anchor_lbl} attached)")
    if str(after_box.get("beat") or "").strip():
        after_lines.append(f"Beat: {str(after_box['beat']).strip()}")
    if str(after_box.get("prompt") or "").strip():
        after_lines.append(f"Prompt: {str(after_box['prompt']).strip()}")
    join_note = (after_box.get("join") or {}).get("note") if isinstance(after_box.get("join"), dict) else ""
    if join_note:
        after_lines.append(f"Join cue: {join_note}")
    user_parts.append("\n".join(after_lines))

    clean_instruction = str(instruction or "").strip()
    if clean_instruction:
        user_parts.append(f"User bridge direction: {clean_instruction}")
    else:
        user_parts.append("Draft a seamless visual and audio transition prompt bridging BEFORE into AFTER.")

    user = "\n\n".join(user_parts)
    first_reply = await _call_backend(
        system,
        user,
        edge_images,
        ctx=backend_ctx,
        response_format=BRIDGE_DRAFT_RESPONSE_FORMAT,
        seed_offset=0,
    )
    parsed_bridge = _parse_bridge_reply(first_reply)
    used_prose_fallback = False

    if parsed_bridge is None:
        retry_user = user + f"\n\nPlease reply with ONLY a valid JSON object: {json_example}."
        retry_reply = await _call_backend(
            system,
            retry_user,
            edge_images,
            ctx=backend_ctx,
            response_format=BRIDGE_DRAFT_RESPONSE_FORMAT,
            seed_offset=1,
        )
        parsed_bridge = _parse_bridge_reply(retry_reply)
        if parsed_bridge is None:
            prose = _clean_prose(retry_reply) or _clean_prose(first_reply)
            if not prose or (prose.lstrip().startswith(("{", "[")) and isinstance(_extract_json(prose), (dict, list))):
                raise ValueError(f"Model returned an unusable bridge draft reply for {clean_before_id} -> {clean_after_id}.")
            used_prose_fallback = True
            parsed_bridge = {
                "prompt": prose,
                "note": "Model returned plain prose after retry; accepted directly as bridge prompt.",
            }

    stripped_bridge = rules._strip_chunk_mention(parsed_bridge["prompt"])
    stripped_bridge = re.sub(r"<Video \d+>\s*", "", stripped_bridge, flags=re.IGNORECASE)
    no_refs = {"image": set(), "audio": set(), "video": set(), "video_audio": set()}
    no_shared = {"image": set(), "audio": set(), "video": set()}
    bridge_prompt = _sanitize_mentions(stripped_bridge, no_refs, no_shared, notes=[]).strip()
    return {
        "ok": True,
        "prompt": bridge_prompt,
        "note": parsed_bridge["note"],
        "before_box_id": clean_before_id,
        "after_box_id": clean_after_id,
        "keyframes": {
            "before": [im["frame"] for im in before_imgs],
            "after": [im["frame"] for im in after_imgs],
        },
        "used_prose_fallback": used_prose_fallback,
    }

