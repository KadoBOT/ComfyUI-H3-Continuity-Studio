"""Clip-edit patch execution helpers for H3C_Timeline."""

from .. import bridges
from .. import conditioning
from .. import nodes as continuity
from .. import imported_videos
from comfy_api.latest import io
from .. import latents
from .. import patches
import re
from .. import refmods
from .. import timeline as rules
from .. import shot_preview
from .. import stacks
from .. import store
from .. import studio_pictures
from .. import timing
from .. import voice_clips
from .helpers import (
    _is_imported_entry,
    attach_soundtrack,
    selections,
)
from .status import (
    _status,
)

def patch(cls, parsed, patch_id, *, name, folder, manifest, by_index, is_done, known, ref_image_size,
          complete, media, clip, vae, audio_vae, negative, connected_videos=(), render_seed=None,
          defer_full_video=False, pin_target_audio=False):
    """Dispatch a `render_patch` run by `patch['kind']` using extensible `cls.PATCH_HANDLERS`."""
    found = None
    for idx, box_patches in enumerate(getattr(parsed, "patches", ())):
        for item in box_patches:
            if item.get("id") == patch_id:
                found = (idx, item)
                break
        if found is not None:
            break
    if found is None:
        raise ValueError(f"H3 Timeline: render_patch {patch_id!r} is not in this timeline")
    index, patch = found
    kind = patch.get("kind")
    handler = cls.PATCH_HANDLERS.get(kind)
    if handler is None:
        raise ValueError(f"H3 Timeline: patch {patch_id!r} of kind {kind!r} cannot be rendered on GPU")
    if isinstance(handler, classmethod):
        handler = handler.__get__(None, cls)
    return handler(
        index,
        patch,
        parsed,
        name=name,
        folder=folder,
        manifest=manifest,
        by_index=by_index,
        is_done=is_done,
        known=known,
        ref_image_size=ref_image_size,
        complete=complete,
        media=media,
        clip=clip,
        vae=vae,
        audio_vae=audio_vae,
        negative=negative,
        connected_videos=connected_videos,
        render_seed=render_seed,
        defer_full_video=defer_full_video,
        pin_target_audio=pin_target_audio,
    )


def _render_ai_chunk_patch(cls, index, patch, parsed, *, name, folder, manifest, by_index, is_done, known,
                           ref_image_size, complete, media, clip, vae, audio_vae, negative,
                           connected_videos=(), render_seed=None, defer_full_video=False,
                           pin_target_audio=False):
    """Arm A visual chunk edit engine: REF2VA + `@chunk` `<Video 1>` + exact 17f binary pins (`0.0`/`1.0`)
    + `H3C_ContinuityProtection` rooted at host clip + drop-in full-clip (<=362f) or windowed (>362f) latent."""
    from dataclasses import asdict
    from .. import protection

    box = parsed.boxes[index]
    patch_id = patch["id"]
    base_resolved = stacks._resolve_base_entry(folder, parsed, manifest, index)
    if base_resolved is None:
        raise ValueError(f"H3 Timeline: render clip {index + 1} before rendering patch {patch_id!r}")
    base_dir, base_entry = base_resolved
    base_is_imported = _is_imported_entry(base_entry) or not store.has_segment_latents(base_dir, base_entry)
    if base_is_imported:
        if not store.has_segment_media(base_dir, base_entry):
            raise ValueError(
                f"H3 Timeline: clip {index + 1} is missing imported media required to render patch {patch_id!r}"
            )
    elif not store.has_segment_latents(base_dir, base_entry):
        raise ValueError(f"H3 Timeline: clip {index + 1} is missing saved latents required to render patch {patch_id!r}")

    raw_prompt = (patch.get("prompt") or "").strip()
    if not raw_prompt:
        raise ValueError(f"H3 Timeline: patch {patch_id!r} has no prompt")

    width, height, context, carry_audio = (
        known["width"], known["height"], known["context_frames"], known["carry_audio"]
    )
    base_ctx = int(base_entry.get("context_frames") or 0)
    base_take = base_entry.get("created")
    base_played = int(store.played_frames(base_entry))
    exit_mode = patch.get("exit_mode") or "keep_ending"

    if base_is_imported:
        base_video, base_audio, window, _ = imported_videos.resolve_visual_patch_latents(
            folder,
            base_dir,
            base_entry,
            width,
            height,
            vae,
            audio_vae,
            in_frame=patch["in_frame"],
            out_frame=patch["out_frame"],
            exit_mode=exit_mode,
            carry_budget=context,
            max_frames=parsed.max_frames,
            carry_audio=carry_audio,
        )
        latents_origin_l = 0 if window.is_full_clip else window.output_start_l
    else:
        base_video, base_audio = store.load_segment_latents(base_dir, base_entry)
        base_w, base_h = latents.pixel_size(base_video)
        if (base_w, base_h) != (width, height):
            raise ValueError(
                f"H3 Timeline: clip {index + 1} was rendered at {base_w}x{base_h}, not {width}x{height}; "
                "match Timeline resolution to patch it"
            )
        total_l = timing.frames_for_tokens(base_video.shape[2])
        rendered_frames = total_l - base_ctx
        # Single-pass full-clip threshold is native MAX_FRAMES (362); only fall back to parsed.max_frames if a huge
        # edit span exceeds 362 even with minimal pins.
        try:
            window = patches.compute_window(
                rendered_frames=rendered_frames,
                context_frames=base_ctx,
                in_frame=patch["in_frame"],
                out_frame=patch["out_frame"],
                exit_mode=exit_mode,
                max_frames=patches.MAX_FRAMES,
                carry_budget=context,
            )
        except ValueError:
            if parsed.max_frames > patches.MAX_FRAMES:
                window = patches.compute_window(
                    rendered_frames=rendered_frames,
                    context_frames=base_ctx,
                    in_frame=patch["in_frame"],
                    out_frame=patch["out_frame"],
                    exit_mode=exit_mode,
                    max_frames=parsed.max_frames,
                    carry_budget=context,
                )
            else:
                raise
        latents_origin_l = 0
    run_frames = window.output_end_l - window.output_start_l

    box_images, box_audios = media(parsed, index)
    loosen_ref = (patch.get("ref_mode") or "video_ref") == "no_video_ref"
    clean_prompt = rules.without_disabled_refs(raw_prompt, parsed.disabled_refs)
    ext_connected = sorted(
        {s for s in connected_videos if not rules.reference_disabled(s, parsed.disabled_refs)}
        | {k for k in box_images if k in rules.VIDEO_SLOTS and not rules.reference_disabled(k, parsed.disabled_refs)},
        key=rules.slot_number,
    )
    chunk_prompt, video_tags = rules.resolve_chunk_prompt(clean_prompt, ext_connected, loosen_ref=loosen_ref)
    used_chunk_ref = (not loosen_ref) and ("chunk" in video_tags)
    silent_video1_alias = used_chunk_ref and (not ext_connected) and (video_tags.get("video1") == "<Video 1>")

    found = rules.mentions(clean_prompt)
    img_slots = sorted({slot for kind, slot in found if kind == "image"}, key=rules.slot_number)
    aud_slots = sorted({slot for kind, slot in found if kind == "audio"}, key=rules.slot_number)
    vid_aud_slots = sorted({slot for kind, slot in found if kind == "video_audio"}, key=rules.slot_number)
    ext_vid_slots = sorted(
        [
            slot for slot, tag in video_tags.items()
            if slot != "chunk" and not (silent_video1_alias and slot == "video1" and tag == "<Video 1>")
        ],
        key=rules.slot_number,
    )
    assigned = {ref["slot"]: ref for ref in parsed.refmods if ref.get("strength", 1) > 0}
    mods = [
        assigned[slot]
        for slot in sorted(img_slots + aud_slots, key=lambda n: (n.startswith("audio"), rules.slot_number(n)))
        if slot in assigned
    ]
    mod_slots = {ref["slot"] for ref in mods}
    img_slots = [slot for slot in img_slots if slot not in mod_slots]
    aud_slots = [slot for slot in aud_slots if slot not in mod_slots]

    if parsed.pictures and img_slots:
        missing_imgs = [slot for slot in img_slots if slot not in box_images]
        if missing_imgs:
            extra_imgs = studio_pictures.load_slots(parsed, missing_imgs, {}, label=f"patch {patch_id!r}")
            if extra_imgs:
                box_images = {**box_images, **extra_imgs}
    if parsed.voice_clips and aud_slots:
        sent_voices = sorted(
            (
                clip["slot"] for clip in parsed.voice_clips
                if clip["slot"] in aud_slots
                and not rules.reference_disabled(clip["slot"], parsed.disabled_refs)
                and clip["slot"] not in parsed.reference_replacements
            ),
            key=rules.slot_number,
        )
        if sent_voices and audio_vae is None:
            raise ValueError(
                f"H3 Timeline: patch {patch_id!r} sends {voice_clips.title(parsed, sent_voices[0])}, "
                "so connect an audio VAE to Timeline"
            )
        missing_auds = [slot for slot in sent_voices if slot not in box_audios]
        if missing_auds:
            extra_auds = voice_clips.load_slots(parsed, missing_auds, {}, label=f"patch {patch_id!r}")
            if extra_auds:
                box_audios = {**box_audios, **extra_auds}

    for kind, slot in found:
        if silent_video1_alias and kind == "video" and slot == "video1":
            continue
        pool = box_images if kind in ("image", "video") else box_audios
        if slot not in pool and slot not in assigned:
            listed = ", ".join(sorted(pool, key=rules.slot_number)) or "none"
            raise ValueError(
                f"H3 Timeline: patch {patch_id!r} mentions @{slot}, but {slot} is not connected "
                f"(connected {kind} slots: {listed})"
            )
    for slot in ext_vid_slots:
        if slot not in box_images:
            raise ValueError(f"H3 Timeline: patch {patch_id!r} needs {slot}, but {slot} is not connected")
    if len(img_slots) > rules.MAX_REF_IMAGES:
        raise ValueError(f"H3 Timeline: patch {patch_id!r} mentions {len(img_slots)} images; H3 takes at most {rules.MAX_REF_IMAGES}")
    if len(aud_slots) > rules.MAX_REF_AUDIOS:
        raise ValueError(f"H3 Timeline: patch {patch_id!r} mentions {len(aud_slots)} audios; H3 takes at most {rules.MAX_REF_AUDIOS}")

    other_tags = {slot: f"<Picture {num}>" for num, slot in enumerate(img_slots, 1)}
    other_tags.update({slot: f"<Audio {num}>" for num, slot in enumerate(vid_aud_slots + aud_slots, 1)})
    counters = {
        "image": len(img_slots),
        "audio": len(vid_aud_slots) + len(aud_slots),
        "video": (1 if used_chunk_ref else 0) + len(ext_vid_slots),
    }
    labels = {"image": "Picture", "audio": "Audio", "video": "Video"}
    for ref in mods:
        counters[ref["kind"]] += 1
        other_tags[ref["slot"]] = f"<{labels[ref['kind']]} {counters[ref['kind']]}>"
    all_tags = {**video_tags, **other_tags}
    final_prompt = rules.rewrite(chunk_prompt, all_tags) if other_tags else chunk_prompt

    has_refs = used_chunk_ref or bool(img_slots or ext_vid_slots or aud_slots or vid_aud_slots or mods)
    patch_slots = rules.Slots(
        "ref2va" if has_refs else "t2va",
        sorted(img_slots + [ref["slot"] for ref in mods if ref["kind"] != "audio"], key=rules.slot_number) + ext_vid_slots,
        vid_aud_slots + sorted(aud_slots + [ref["slot"] for ref in mods if ref["kind"] == "audio"], key=rules.slot_number),
        "",
        "",
        all_tags,
        mods,
    )

    if used_chunk_ref:
        if base_is_imported:
            chunk_ref = imported_videos.build_chunk_reference(
                base_dir, base_entry, window, width, height, vae,
                src_video=base_video, src_origin_l=latents_origin_l,
            )
        else:
            chunk_ref = conditioning.load_chunk_reference(base_dir, base_entry, window, vae)
    else:
        chunk_ref = None
    positive, latent = conditioning.encode_chunk(
        final_prompt,
        run_frames,
        patch_slots,
        clip,
        vae,
        audio_vae,
        width,
        height,
        ref_image_size,
        box_images,
        box_audios,
        chunk_ref=chunk_ref,
    )

    # Build exact zero-VAE-reencode prefix/suffix pins with strictly binary masks (0.0 frozen, 1.0 active;
    # NEVER fractional < 1.0 per Arm B2 GPU spike proof).
    carried_video = carried_audio = None
    carried_ticks = 0
    prefix_frames = 0
    if window.has_prefix_pin:
        prefix_frames = window.edit_start_l - window.output_start_l
        prefix_v, prefix_a = latents.window(
            base_video, base_audio, window.output_start_l - latents_origin_l, prefix_frames
        )
        latent, carried_video, carried_audio, carried_ticks = latents.build_continuation(
            latent,
            prefix_v,
            prefix_a,
            prefix_frames,
            carry_audio,
            node="H3 Timeline",
            audio_context_frames=0,
            audio_feather=0,
        )
        positive, _ = latents.drop_guides_before(positive, prefix_frames)
        negative, _ = latents.drop_guides_before(negative, prefix_frames)

    ending_video = ending_audio = None
    if window.has_suffix_pin:
        suffix_frames = window.output_end_l - window.edit_end_l
        suffix_v, suffix_a = latents.window(
            base_video, base_audio, window.edit_end_l - latents_origin_l, suffix_frames
        )
        latent, ending_video, ending_audio = latents.build_ending(
            latent,
            suffix_v,
            suffix_a,
            suffix_frames,
            carry_audio,
            start_frames=prefix_frames,
        )
        end_frame = run_frames - suffix_frames
        positive, _ = latents.drop_guides_before(positive, 0, end_frame)
        negative, _ = latents.drop_guides_before(negative, 0, end_frame)

    patch_window_dict = asdict(window)
    effective_seed = (
        render_seed if render_seed is not None
        else (patch["seed"] if patch.get("seed") is not None else box.seed)
    )
    run_video, _ = latents.split_h3_latent(latent, "H3 Timeline")
    seg_context = base_ctx if window.is_full_clip else max(0, base_ctx - window.output_start_l)
    sequence = continuity.SequenceRef(name, folder, index + 1, base_entry, None, None)
    segment = continuity.SegmentPlan(
        sequence=sequence,
        context_frames=seg_context,
        carried_ticks=carried_ticks,
        frames=run_frames,
        latent_size=tuple(run_video.shape[3:]),
        carried_video=carried_video,
        carried_audio=carried_audio,
        description=final_prompt,
        preserve_following=True,
        ending_video=ending_video,
        ending_audio=ending_audio,
        timeline_complete=complete,
        carried_audio_start=0,
        box_order=[b.id for b in parsed.boxes],
        restack=stacks.restacker(parsed, len(parsed.boxes)),
        protection_source=protection.patch_source_info(
            parsed,
            index,
            base_entry,
            base_dir=base_dir,
            folder=folder,
            has_prefix_pin=window.has_prefix_pin,
            has_suffix_pin=window.has_suffix_pin,
        ),
        audio_vae=audio_vae,
        patch_meta={
            "patch": patch_id,
            "box": box.id,
            "patch_kind": patch["kind"],
            "base_take": base_take,
            "base_played": base_played,
            "patch_window": patch_window_dict,
        },
        lora_overrides=rules.active_lora_overrides(box.lora_overrides),
    )
    segment.timeline = {
        "patch": patch_id,
        "box": box.id,
        "patch_kind": patch["kind"],
        "exit_mode": exit_mode,
        "audio_mode": stacks.normalize_audio_mode(patch.get("audio_mode")),
        "ref_mode": patch.get("ref_mode") or "video_ref",
        "in_frame": patch["in_frame"],
        "out_frame": patch["out_frame"],
        "base_take": base_take,
        "patch_window": patch_window_dict,
        "mode": patch_slots.mode,
        "seed": effective_seed,
    }
    if defer_full_video:
        segment.timeline["defer_full_video"] = True
    if window.is_full_clip:
        if "played" in base_entry:
            segment.timeline["played"] = base_entry["played"]
        if base_is_imported:
            segment.timeline["base_played"] = base_played
    if parsed.bridges:
        segment.timeline["splice"] = bridges.splice(parsed, known, folder=folder, manifest=manifest,
                                                    pin_target_audio=pin_target_audio)
        segment.bridge_splicer = bridges.splicer(parsed, known, pin_target_audio=pin_target_audio)
    if parsed.replacements:
        segment.timeline["replace"] = selections(folder, parsed, manifest, by_index, is_done, known)
    attach_soundtrack(segment.timeline, parsed, manifest)

    mode_label = "full-clip single-pass" if window.is_full_clip else f"windowed {run_frames}f"
    info = (
        f"Patch {patch_id} on clip {index + 1} ({box.id}): {patch_slots.mode.upper()}, {mode_label}, "
        f"snapped [{window.snapped_start}, {window.snapped_end}), exit={exit_mode}. Seed {effective_seed}."
    )
    status = _status(name, folder, parsed, manifest, is_done, known=known, pin_target_audio=pin_target_audio)
    status["rendering"] = {"kind": "patch", "id": patch_id, "box_id": box.id, "index": index + 1}
    return io.NodeOutput(positive, negative, latent, segment, effective_seed, final_prompt, info,
                         ui={"h3c_timeline": [status]})


def _render_keyframe_chunk_patch(cls, index, patch, parsed, *, name, folder, manifest, by_index, is_done, known,
                                 ref_image_size, complete, media, clip, vae, audio_vae, negative,
                                 connected_videos=(), render_seed=None, defer_full_video=False,
                                 pin_target_audio=False):
    """Keyframe-first surgical still engine: Arm A visual chunk patch + `MiniMaxH3AddGuide` pinned at
    sampler-local `(context_frames + guide_frame) - window.output_start_l` for each anchor in
    `keyframe_guides` (ascending frame order) after prefix/suffix guide drops."""
    patch_id = patch["id"]
    in_frame, out_frame = patch["in_frame"], patch["out_frame"]

    raw_guides = patch.get("keyframe_guides")
    if isinstance(raw_guides, list):
        guides = raw_guides
    else:
        guides = [{"frame": patch.get("guide_frame"), "image": patch.get("keyframe_image")}]

    active_guides = []
    seen_frames = set()
    for entry in guides:
        if not isinstance(entry, dict):
            raise ValueError(f"H3 Timeline: keyframe patch {patch_id!r} guide entry must be an object")
        gf = entry.get("frame")
        if type(gf) is not int or not (in_frame <= gf < out_frame):
            raise ValueError(
                f"H3 Timeline: keyframe patch {patch_id!r} guide_frame ({gf!r}) "
                f"must be within [{in_frame}, {out_frame})"
            )
        if gf in seen_frames:
            raise ValueError(f"H3 Timeline: keyframe patch {patch_id!r} contains duplicate guide frame {gf}")
        seen_frames.add(gf)
        img = entry.get("image")
        if img:
            active_guides.append((gf, img))

    if not active_guides:
        raise ValueError(
            "H3 Timeline: generate or upload a guide still image before rendering this keyframe patch."
        )

    active_guides.sort(key=lambda pair: pair[0])
    loaded_guides = [(gf, shot_preview.load_patch_guide_image(img)[:1]) for gf, img in active_guides]

    base_out = cls._render_ai_chunk_patch(
        index,
        patch,
        parsed,
        name=name,
        folder=folder,
        manifest=manifest,
        by_index=by_index,
        is_done=is_done,
        known=known,
        ref_image_size=ref_image_size,
        complete=complete,
        media=media,
        clip=clip,
        vae=vae,
        audio_vae=audio_vae,
        negative=negative,
        connected_videos=connected_videos,
        render_seed=render_seed,
        defer_full_video=defer_full_video,
        pin_target_audio=pin_target_audio,
    )
    positive, neg_out, latent, segment, effective_seed, final_prompt, info = base_out.args
    window = patches.PatchWindow(**segment.timeline["patch_window"])
    resolved_guides = [
        (gf, patches.compute_keyframe_guide_index(window.context_frames, gf, window), pixels)
        for gf, pixels in loaded_guides
    ]
    target_indices = {frame_idx for _, frame_idx, _ in resolved_guides}
    positive = [
        [
            embedding,
            {
                **meta,
                "minimax_keyframes": [
                    kf
                    for kf in meta.get("minimax_keyframes", [])
                    if kf.get("resolved_frame_index") not in target_indices
                ],
            },
        ]
        for embedding, meta in positive
    ]
    for _gf, frame_idx, pixels in resolved_guides:
        positive = conditioning._core().MiniMaxH3AddGuide.execute(
            positive, latent, frame_idx, vae=vae, image=pixels
        ).args[0]
    if isinstance(segment.protection_source, dict) and segment.protection_source.get("status") == "ready":
        segment.protection_source["capstone_suppressed"] = "Patch keyframe guide owns the target pose."
    guide_frames = [gf for gf, _, _ in resolved_guides]
    segment.timeline["patch_kind"] = "keyframe_chunk"
    segment.timeline["guide_frame"] = guide_frames[0]
    segment.timeline["guide_frames"] = guide_frames
    if isinstance(segment.patch_meta, dict):
        segment.patch_meta["patch_kind"] = "keyframe_chunk"
        segment.patch_meta["guide_frame"] = guide_frames[0]
        segment.patch_meta["guide_frames"] = guide_frames
    if len(resolved_guides) == 1:
        info = f"{info} Guide frame {guide_frames[0]} (index {resolved_guides[0][1]})."
    else:
        summary = ", ".join(f"{gf} (index {idx})" for gf, idx, _ in resolved_guides)
        info = f"{info} Guide frames {summary}."
    return io.NodeOutput(
        positive, neg_out, latent, segment, effective_seed, final_prompt, info,
        ui=base_out.ui,
    )


def _render_audio_patch(cls, index, patch, parsed, *, name, folder, manifest, by_index, is_done, known,
                        ref_image_size, complete, media, clip, vae, audio_vae, negative,
                        connected_videos=(), render_seed=None, defer_full_video=False,
                        pin_target_audio=False):
    """Arm D audio-only patch engine: video locked (`video_mask = 0`), exact 40 Hz audio ticks unmasked
    (`audio_mask = 1.0` strictly on `[rel_in_tick:rel_out_tick]`), T2VA by default (zero `<Video 1>` ref),
    `H3C_ContinuityProtection` passthrough, and lazy video/audio decode flags for `H3C_SaveSegment`."""
    from dataclasses import asdict

    box = parsed.boxes[index]
    patch_id = patch["id"]
    audio_mode = patch.get("audio_mode") or "mute"
    if audio_mode in ("mute", "duck"):
        raise ValueError(
            f"H3 Timeline: audio patch {patch_id!r} uses CPU mode {audio_mode!r} "
            "and does not require GPU rendering"
        )
    if audio_mode != "ai_audio_only":
        raise ValueError(
            f"H3 Timeline: audio patch {patch_id!r} has unsupported audio_mode {audio_mode!r}"
        )
    raw_prompt = (patch.get("prompt") or "").strip()
    if not raw_prompt:
        raise ValueError(f"H3 Timeline: audio patch {patch_id!r} requires a non-empty prompt")

    base_resolved = stacks._resolve_base_entry(folder, parsed, manifest, index)
    if base_resolved is None:
        raise ValueError(f"H3 Timeline: render clip {index + 1} before rendering patch {patch_id!r}")
    base_dir, base_entry = base_resolved
    width, height = known["width"], known["height"]
    base_ctx = int(base_entry.get("context_frames") or 0)
    base_take = base_entry.get("created")
    base_is_imported = _is_imported_entry(base_entry) or not store.has_segment_latents(base_dir, base_entry)
    if base_is_imported:
        if not store.has_segment_media(base_dir, base_entry):
            raise ValueError(
                f"H3 Timeline: clip {index + 1} is missing imported media required to render patch {patch_id!r}"
            )
        run_video, run_audio, win, _ = imported_videos.resolve_audio_patch_latents(
            folder,
            base_dir,
            base_entry,
            width,
            height,
            vae,
            audio_vae,
            in_frame=patch["in_frame"],
            out_frame=patch["out_frame"],
            max_frames=parsed.max_frames,
        )
    else:
        if not store.has_segment_latents(base_dir, base_entry):
            raise ValueError(f"H3 Timeline: clip {index + 1} is missing saved latents required to render patch {patch_id!r}")
        src_video, src_audio = store.load_segment_latents(base_dir, base_entry)
        base_w, base_h = latents.pixel_size(src_video)
        if (base_w, base_h) != (width, height):
            raise ValueError(
                f"H3 Timeline: clip {index + 1} was rendered at {base_w}x{base_h}, not {width}x{height}; "
                "match Timeline resolution to patch it"
            )
        total_l = timing.frames_for_tokens(src_video.shape[2])
        rendered_frames = total_l - base_ctx
        try:
            win = patches.compute_audio_tick_window(
                rendered_frames=rendered_frames,
                context_frames=base_ctx,
                in_frame=patch["in_frame"],
                out_frame=patch["out_frame"],
                total_audio_ticks=int(src_audio.shape[-1]),
                max_frames=patches.MAX_FRAMES,
            )
        except ValueError:
            if parsed.max_frames > patches.MAX_FRAMES:
                win = patches.compute_audio_tick_window(
                    rendered_frames=rendered_frames,
                    context_frames=base_ctx,
                    in_frame=patch["in_frame"],
                    out_frame=patch["out_frame"],
                    total_audio_ticks=int(src_audio.shape[-1]),
                    max_frames=parsed.max_frames,
                )
            else:
                raise

        if win.is_full_clip:
            run_video, run_audio = src_video[:1], src_audio[:1]
        else:
            run_video, run_audio = latents.window(src_video, src_audio, win.output_start_l, win.run_frames)

    clean_prompt = rules.without_disabled_refs(raw_prompt, parsed.disabled_refs)
    aud_slots = sorted(
        {slot for kind, slot in rules.mentions(clean_prompt) if kind == "audio"},
        key=rules.slot_number,
    )
    core = conditioning._core()
    if aud_slots:
        _, box_audios = media(parsed, index)
        assigned = {
            ref["slot"]: ref
            for ref in parsed.refmods
            if ref.get("strength", 1) > 0 and ref.get("kind") == "audio"
        }
        mods = [assigned[slot] for slot in aud_slots if slot in assigned]
        mod_slots = {ref["slot"] for ref in mods}
        raw_aud_slots = [slot for slot in aud_slots if slot not in mod_slots]
        if parsed.voice_clips and raw_aud_slots:
            sent_voices = sorted(
                (
                    clip["slot"] for clip in parsed.voice_clips
                    if clip["slot"] in raw_aud_slots
                    and not rules.reference_disabled(clip["slot"], parsed.disabled_refs)
                    and clip["slot"] not in parsed.reference_replacements
                ),
                key=rules.slot_number,
            )
            if sent_voices and audio_vae is None:
                raise ValueError(
                    f"H3 Timeline: patch {patch_id!r} sends {voice_clips.title(parsed, sent_voices[0])}, "
                    "so connect an audio VAE to Timeline"
                )
            missing_auds = [slot for slot in sent_voices if slot not in box_audios]
            if missing_auds:
                extra_auds = voice_clips.load_slots(parsed, missing_auds, {}, label=f"patch {patch_id!r}")
                if extra_auds:
                    box_audios = {**box_audios, **extra_auds}
        for slot in aud_slots:
            if slot not in box_audios and slot not in assigned:
                listed = ", ".join(sorted(box_audios, key=rules.slot_number)) or "none"
                raise ValueError(
                    f"H3 Timeline: patch {patch_id!r} mentions @{slot}, but {slot} is not connected "
                    f"(connected audio slots: {listed})"
                )
        if len(raw_aud_slots) > rules.MAX_REF_AUDIOS:
            raise ValueError(
                f"H3 Timeline: patch {patch_id!r} mentions {len(raw_aud_slots)} audios; "
                f"H3 takes at most {rules.MAX_REF_AUDIOS}"
            )
        audio_tags = {slot: f"<Audio {num}>" for num, slot in enumerate(raw_aud_slots, 1)}
        for offset, ref in enumerate(mods, len(raw_aud_slots) + 1):
            audio_tags[ref["slot"]] = f"<Audio {offset}>"
        final_prompt = rules.MENTION.sub(
            lambda m: audio_tags.get(f"{m.group(1).lower()}{int(m.group(2))}", m.group(0)),
            clean_prompt,
        )
        final_prompt = re.sub(
            r"(?<![\w@])(audio)(\d+)(?!\w)",
            lambda m: audio_tags.get(f"{m.group(1).lower()}{int(m.group(2))}", m.group(0)),
            final_prompt,
            flags=re.IGNORECASE,
        )
        eff_clip, mod_blocks = refmods.prepare(clip, vae, mods) if mods else (clip, [])
        positive, _ = core.MiniMaxH3ReferenceToVideo.execute(
            eff_clip,
            final_prompt,
            width,
            height,
            win.run_frames,
            ref_image_size=ref_image_size,
            vae=vae,
            audio_vae=audio_vae,
            ref_images=None,
            ref_videos=None,
            ref_video_audios=None,
            ref_audios={f"ref_audio_{i}": box_audios[slot] for i, slot in enumerate(raw_aud_slots, 1)} or None,
        ).args
        if mod_blocks:
            positive = [
                [embedding, {**meta, "minimax_refs": list(meta.get("minimax_refs", [])) + mod_blocks}]
                for embedding, meta in positive
            ]
        mode = "ref2va"
    else:
        final_prompt = clean_prompt
        positive, _ = core.MiniMaxH3ImageToVideo.execute(
            clip, vae, final_prompt, width, height, win.run_frames
        ).args
        mode = "t2va"

    latent = latents.build_audio_patch(run_video, run_audio, win.rel_in_tick, win.rel_out_tick)
    audio_window_dict = asdict(win)
    audio_window_dict["context_frames"] = base_ctx
    effective_seed = (
        render_seed if render_seed is not None
        else (patch["seed"] if patch.get("seed") is not None else box.seed)
    )
    sequence = continuity.SequenceRef(name, folder, index + 1, base_entry, None, None)
    segment = continuity.SegmentPlan(
        sequence=sequence,
        context_frames=base_ctx,
        carried_ticks=0,
        frames=win.run_frames,
        latent_size=tuple(run_video.shape[3:]),
        carried_video=run_video,
        carried_audio=None,
        description=final_prompt,
        preserve_following=True,
        timeline_complete=complete,
        carried_audio_start=0,
        box_order=[b.id for b in parsed.boxes],
        restack=stacks.restacker(parsed, len(parsed.boxes)),
        protection_source={"status": "skip", "reason": "Audio-only patch"},
        audio_vae=audio_vae,
        patch_meta={
            "patch": patch_id,
            "box": box.id,
            "patch_kind": "audio_patch",
            "base_take": base_take,
            "audio_window": audio_window_dict,
        },
        lora_overrides=rules.active_lora_overrides(box.lora_overrides),
    )
    segment.timeline = {
        "patch": patch_id,
        "box": box.id,
        "patch_kind": "audio_patch",
        "audio_mode": "ai_audio_only",
        "base_take": base_take,
        "in_frame": patch["in_frame"],
        "out_frame": patch["out_frame"],
        "in_tick": win.in_tick,
        "out_tick": win.out_tick,
        "rel_in_tick": win.rel_in_tick,
        "rel_out_tick": win.rel_out_tick,
        "output_start_l": win.output_start_l,
        "audio_window": audio_window_dict,
        "mode": mode,
        "skip_video_decode": True,
        "use_raw_audio_vae": (audio_vae is not None),
        "audio_only": True,
        "seed": effective_seed,
    }
    if defer_full_video:
        segment.timeline["defer_full_video"] = True
    if "played" in base_entry:
        segment.timeline["played"] = base_entry["played"]
    if parsed.bridges:
        segment.timeline["splice"] = bridges.splice(parsed, known, folder=folder, manifest=manifest,
                                                    pin_target_audio=pin_target_audio)
        segment.bridge_splicer = bridges.splicer(parsed, known, pin_target_audio=pin_target_audio)
    if parsed.replacements:
        segment.timeline["replace"] = selections(folder, parsed, manifest, by_index, is_done, known)
    attach_soundtrack(segment.timeline, parsed, manifest)

    mode_label = "full-clip" if win.is_full_clip else f"windowed {win.run_frames}f"
    info = (
        f"Audio patch {patch_id} on clip {index + 1} ({box.id}): {mode.upper()} (video locked), {mode_label}, "
        f"frames [{patch['in_frame']}, {patch['out_frame']}) -> ticks [{win.in_tick}:{win.out_tick}]. "
        f"Seed {effective_seed}."
    )
    status = _status(name, folder, parsed, manifest, is_done, known=known, pin_target_audio=pin_target_audio)
    status["rendering"] = {"kind": "patch", "id": patch_id, "box_id": box.id, "index": index + 1}
    return io.NodeOutput(positive, negative, latent, segment, effective_seed, final_prompt, info,
                         ui={"h3c_timeline": [status]})

