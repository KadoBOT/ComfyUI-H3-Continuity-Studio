"""Main execute() implementation for H3C_Timeline."""

from .. import audio_tracks
from .. import box_checks
from .. import bridges
from .. import conditioning
from .. import nodes as continuity
import copy
from comfy_api.latest import io
from comfy_execution.graph_utils import ExecutionBlocker
import json
from ..interrupt import check_interrupted
from .. import latents
from .. import layers
import os
from .. import partial_video
from .. import reference_replacements
from .. import refmods
from .. import regeneration
from .. import replacement_candidates
from .. import timeline as rules
from .. import shot_preview
from .. import stacks
from .. import store
from .. import timing
from .. import visual_memory
from .. import voice_clips
from .helpers import (
    MediaHashes,
    _is_imported_entry,
    _layer_entries,
    attach_soundtrack,
    box_media,
    layers_taken,
    saved_manifest,
    selections,
)
from .media_frames import (
    _load_loop_target_image,
    _resolve_loop_source,
    _resolve_tail_carry,
    _tail_carry_digest,
    resolve_continuation_guide,
)
from .status import (
    _status,
)
from .requests import (
    describe,
)

def execute(cls, clip=None, vae=None, name="h3_story", width=1024, height=576, context_frames=39, carry_audio=True, ref_image_size="match", timeline="{}",
            audio_vae=None, images=None, audios=None, negative=None, story=None, videos=None, video_audios=None, still_recipe=None, audio_context_frames=0, still_image=None, project_id="", text_generator=None, pin_target_audio=False) -> io.NodeOutput:
    from ..sequence_auth import authorize_sequence, sequence_owner
    owner_job = authorize_sequence(name, sequence_owner(cls), "conditioning")
    parsed = rules.parse(timeline)
    raw_timeline = json.loads(timeline or "{}")
    if not isinstance(raw_timeline, dict):
        raw_timeline = {}
    render_flatten = raw_timeline.get("render_flatten")
    render_continuous_export = raw_timeline.get("render_continuous_export")
    render_patch = raw_timeline.get("render_patch")
    render_seed = raw_timeline.get("render_seed")
    if render_seed is not None and (type(render_seed) is not int or not 0 <= render_seed <= rules.MAX_SEED):
        raise ValueError(f"H3 Timeline: render_seed must be a whole number from 0 to {rules.MAX_SEED}")
    defer_full_video = bool(raw_timeline.get("defer_full_video", False))
    unfreeze_ending = raw_timeline.get("unfreeze_ending", False)
    receipt = raw_timeline.get("rebuild_continuity")
    if type(unfreeze_ending) is not bool:
        raise ValueError("H3 Timeline: unfreeze_ending must be true or false")
    if unfreeze_ending and parsed.render_box is None:
        raise ValueError("H3 Timeline: unfreeze_ending requires render_box")
    if unfreeze_ending and receipt is not None:
        raise ValueError("H3 Timeline: unfreeze_ending cannot be combined with rebuild_continuity")
    if render_continuous_export:
        if vae is None:
            raise ValueError("H3 Timeline: Continuous Export requires an H3 VAE")
        from .. import continuous_decode
        opts = render_continuous_export if isinstance(render_continuous_export, dict) else {}
        folder = store.sequence_dir(continuity.sequences_root(), name)
        seq_name = os.path.basename(folder)
        video_path, info = continuous_decode.export_continuous_latent(
            folder,
            seq_name,
            vae,
            audio_vae=audio_vae,
            crf=int(opts.get("crf", 16)),
            codec=str(opts.get("codec", "H.264")),
            audio_normalize=str(opts.get("audio_normalize", "raw")),
            first_segment=int(opts.get("first_segment", 1)),
            last_segment=int(opts.get("last_segment", 0)),
            output_suffix=str(opts.get("output_suffix", "_continuous")),
            loop_trim=bool(opts.get("loop_trim", rules.is_loop_trim_active(parsed))),
            check_cancel=check_interrupted,
        )
        filename = os.path.basename(video_path)
        try:
            import folder_paths
            subfolder = os.path.relpath(os.path.dirname(video_path), folder_paths.get_output_directory()).replace("\\", "/")
        except Exception:
            subfolder = f"h3_sequences/{seq_name}"
        if subfolder == ".":
            subfolder = ""
        blocked = ExecutionBlocker(None)
        payload = {
            "ok": True,
            "name": seq_name,
            "video_path": video_path,
            "info": info,
            "file": {"filename": filename, "subfolder": subfolder, "type": "output"},
        }
        return io.NodeOutput(blocked, blocked, blocked, blocked, blocked, blocked, info, ui={"h3c_continuous_export": [payload]})
    if render_flatten is not None:
        if vae is None:
            raise ValueError("H3 Timeline: GPU flatten requires an H3 VAE")
        reference_replacements.refmods(parsed)
        folder = store.sequence_dir(continuity.sequences_root(), name)
        name = os.path.basename(folder)
        manifest = saved_manifest(folder, parsed)
        index = next((i for i, b in enumerate(parsed.boxes) if b.id == render_flatten), None)
        if index is None:
            raise ValueError(f"H3 Timeline: render_flatten box {render_flatten!r} is not in this timeline")
        return cls.flatten(index, parsed, name, folder, manifest, width, height, int(context_frames), carry_audio,
                           ref_image_size, audio_context_frames, clip, vae, audio_vae, negative,
                           defer_full_video=defer_full_video, pin_target_audio=bool(pin_target_audio))
    if clip is None or vae is None:
        raise ValueError("H3 Timeline video generation requires an H3 CLIP and VAE")
    reference_replacements.refmods(parsed)
    if not parsed.boxes:
        raise ValueError("H3 Timeline: the timeline has no boxes; draw one in the editor")
    context = int(context_frames)
    pin_target_audio = bool(pin_target_audio)
    effective_carry_audio = False if pin_target_audio else carry_audio
    timing.effective_audio_context(context, effective_carry_audio, audio_context_frames)
    images = {key: value for key, value in (images or {}).items() if value is not None}
    audios = {key: value for key, value in (audios or {}).items() if value is not None}
    images.update({key: value for key, value in (videos or {}).items()
                   if value is not None})
    audios.update({key: value for key, value in (video_audios or {}).items()
                   if value is not None})
    audios = audio_tracks.load_sources(parsed, audios)
    if audio_vae is None and any(rules.active_audio_clips(parsed, i) for i in range(len(parsed.boxes))):
        raise ValueError("H3 Timeline: connect an audio VAE to use Timeline audio clips as H3 references")
    if audio_vae is None and parsed.voice_clips:
        for index in range(len(parsed.boxes)):
            sent = voice_clips.used(parsed, index)
            if sent:
                raise ValueError(f"H3 Timeline: box {index + 1} sends {voice_clips.title(parsed, sent[0]['slot'])}, "
                                 "so connect an audio VAE to Timeline")
    replaced = reference_replacements.effective(parsed)
    refmods.resolve(parsed, set(images) - replaced.keys(), set(audios) - replaced.keys())
    loaded = {}
    source_audios = audios
    images, audios = reference_replacements.media(parsed, images, audios, loaded)
    folder = store.sequence_dir(continuity.sequences_root(), name)
    name = os.path.basename(folder)
    manifest = saved_manifest(folder, parsed)
    recovery = None
    scheduled_following = rules.following_index(parsed, parsed.render_box - 1) if parsed.render_box is not None else None
    scheduled_next = bool(unfreeze_ending) or bool(
        owner_job and scheduled_following is not None
        and any(attempt["unit_id"] == "box:" + parsed.boxes[scheduled_following].id
                and attempt["state"] == "pending" for attempt in owner_job["attempts"]))
    if render_patch is None and parsed.render_box is not None and (receipt is not None or not scheduled_next):
        known = dict(width=width, height=height, context_frames=context, carry_audio=carry_audio,
                     ref_image_size=ref_image_size, audio_context_frames=audio_context_frames)
        box_id = parsed.boxes[parsed.render_box - 1].id
        with continuity.sequence_read_lock(folder):
            check = (regeneration.validate(folder, parsed, known, box_id, receipt) if receipt is not None
                     else regeneration.inspect(folder, parsed, known, box_id))
        if check["needs_rebuild"]:
            if receipt is None:
                raise ValueError(f"H3 Timeline: {check['reason']} Regenerate this clip in the Studio and "
                                 "confirm rebuilding the affected clips.")
            recovery = dict(timeline=raw_timeline, settings=known, box=box_id, receipt=receipt)
    elif render_patch is None and parsed.render_box is None and receipt is not None:
        raise ValueError("H3 Timeline: continuity recovery requires a selected clip")
    with continuity.sequence_lock(folder):
        records = manifest.get('reference_audio', {})
        if audio_tracks.snapshot_replacements(parsed, {**source_audios, **audios}, name,
                                              records):
            manifest['reference_audio'] = records
            store.write_manifest(folder, manifest)
    effective_images = {}
    effective_audios = {}
    hashes = {}
    plans = {}
    checked = {}
    by_index = {entry["index"]: entry for entry in manifest["segments"]}
    layer_entries = _layer_entries(manifest)
    voices = {}

    def media(target, index):
        return box_media(target, index, context, images, audios, loaded, voices)

    def refs(index):
        if index not in effective_images:
            effective_images[index], effective_audios[index] = media(parsed, index)
            hashes[index] = MediaHashes(effective_images[index], effective_audios[index])
        return effective_images[index]

    def plan(index):
        if index not in plans:
            planned = rules.plan_box(parsed, index, context, effective_carry_audio, width, height, ref_image_size,
                                     refs(index), effective_audios[index], audio_context_frames=audio_context_frames)
            if pin_target_audio:
                planned.settings["pin_target_audio"] = True
            plans[index] = planned
        return plans[index]

    def is_done(index, entry):
        if index in checked:
            return checked[index]
        if _is_imported_entry(entry):
            checked[index] = store.has_segment_media(folder, entry)
            return checked[index]
        try:
            box = plan(index)
            memories = visual_memory.records(parsed, index, folder, by_index, is_done, width, height, layer_entries)
        except ValueError:
            checked[index] = False
            return False
        checked[index] = (store.has_segment_latents(folder, entry)
                          and rules.segment_matches(entry, rules.layout_keys(parsed, index, context),
                                                    {**box.settings, "pin_target_audio": pin_target_audio},
                                                    hashes[index].of(box.slots))
                          and (entry.get("timeline") or {}).get("memories", []) == memories)
        if checked[index] and rules.is_loop_closing(parsed, index):
            loop_info = _resolve_loop_source(folder, name, parsed, manifest, context=context)
            saved_loop = (entry.get("timeline") or {}).get("loop_source")
            if loop_info is None or not loop_info["ready"] or saved_loop != loop_info["source_record"]:
                checked[index] = False
            elif loop_info["source_kind"] == "slot":
                saved_lm = (entry.get("timeline") or {}).get("loop_media")
                try:
                    loop_img = _load_loop_target_image(
                        folder, parsed, manifest, loop_info, images, loaded, width, height, vae, context=context
                    )
                    cur_lm = MediaHashes({loop_info["slot"]: loop_img}, {}).digest(loop_info["slot"])
                    if saved_lm != cur_lm:
                        checked[index] = False
                except ValueError:
                    checked[index] = False
        return checked[index]

    def references_match(index, entry):
        try:
            box = plan(index)
        except ValueError:
            return False
        record = entry.get("timeline") or {}
        if "references" in record:
            return record["references"] == hashes[index].of(box.slots, keyframes=False)
        return ((record.get("mode") == box.slots.mode and record.get("media") == hashes[index].of(box.slots))
                or (record.get("mode") != "ref2va" and box.slots.mode != "ref2va"))

    # Render renders the boxes without a saved take; an outdated box is rendered again only when selected.
    known = bridges.settings(width, height, context, carry_audio, audio_context_frames=audio_context_frames)
    taken = {
        i for i in range(len(parsed.boxes))
        if i + 1 in by_index and (
            store.has_segment_latents(folder, by_index[i + 1])
            or (_is_imported_entry(by_index[i + 1]) and store.has_segment_media(folder, by_index[i + 1]))
        )
    }
    for i in range(len(parsed.boxes)):
        if i not in taken and (stacks._box_source_take(parsed, i) is not None
                               or stacks._box_freeze(parsed, i) is not None):
            res = stacks._resolve_base_entry(folder, parsed, manifest, i)
            if res is not None and res[1].get("video") and os.path.isfile(os.path.join(res[0], res[1]["video"]["file"])):
                taken.add(i)
    missing = {i for i in range(len(parsed.boxes)) if rules.is_imported(parsed, i) and i not in taken}
    next_index = (parsed.render_box - 1 if parsed.render_box is not None
                  else next((i for i in rules.render_order(parsed) if i not in taken and i not in missing), None))
    if render_patch is None and parsed.render_box is not None and next_index in missing:
        raise ValueError(
            f"H3 Timeline: clip {next_index + 1} is an imported video whose file is missing; "
            "relink the video or clear/regenerate it."
        )
    if render_patch is not None:
        if not isinstance(render_patch, str) or not render_patch.strip():
            raise ValueError("H3 Timeline: render_patch must be a nonempty patch id")
        complete = len(taken) == len(parsed.boxes) and layers_taken(folder, parsed, manifest)
        # Include all wired autogrow `videos` keys (even lazy-unevaluated None slots) so another wired video
        # can never leak into silent `@video1` aliasing.
        connected_videos = sorted(
            {k for k in (videos or {}) if k in rules.VIDEO_SLOTS}
            | {k for k in images if k in rules.VIDEO_SLOTS},
            key=rules.slot_number,
        )
        return cls.patch(
            parsed,
            render_patch,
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
    # A clip's other videos render right after its main video, before the next box, bridges and replacements.
    if parsed.layers and parsed.render_box is None and parsed.render_bridge is None:
        box_known = dict(width=width, height=height, context_frames=context, carry_audio=carry_audio,
                         ref_image_size=ref_image_size, audio_context_frames=audio_context_frames)
        found = layers.states(folder, parsed, manifest, taken, box_known, context, next_index)
        if parsed.render_layer is not None:
            chosen = next(state for state in found if state.layer["id"] == parsed.render_layer)
            if chosen.status == "waiting":
                raise ValueError(f"H3 Timeline: {chosen.note}")
        else:
            chosen = next((state for state in found if state.status == "next"), None)
        if chosen is not None:
            complete = (len(taken) == len(parsed.boxes)
                        and layers_taken(folder, parsed, manifest, but=chosen.layer["id"]))
            return cls.layer(chosen, parsed, name, folder, manifest, by_index, is_done, box_known, known, complete,
                             media, clip, vae, audio_vae, negative,
                             render_seed=render_seed, defer_full_video=defer_full_video,
                             pin_target_audio=pin_target_audio)
    replacing = parsed.render_bridge in {item["before"] for item in parsed.replacements}
    if (parsed.render_bridge is not None and not replacing) or (next_index is None and parsed.bridges):
        done = {i for i in range(len(parsed.boxes)) if i + 1 in by_index and is_done(i, by_index[i + 1])}
        found = bridges.states(folder, parsed, manifest, done | taken, known, pin_target_audio=pin_target_audio)
        if parsed.render_bridge is not None:
            chosen = next(state for state in found if state.bridge["before"] == parsed.render_bridge)
            if chosen.status in ("problem", "waiting"):
                raise ValueError(f"H3 Timeline: {chosen.note}")
        else:
            chosen = next((state for state in found if state.status == "next"), None)
        if chosen is not None:
            complete = len(taken) == len(parsed.boxes) and layers_taken(folder, parsed, manifest)
            return cls.bridge(chosen, parsed, name, folder, manifest, by_index, is_done, known, complete,
                              clip, vae, audio_vae, ref_image_size, negative,
                              render_seed=render_seed, defer_full_video=defer_full_video,
                              audios={**source_audios, **audios}, pin_target_audio=pin_target_audio)
    if replacing or (next_index is None and parsed.replacements):
        done = {i for i in range(len(parsed.boxes)) if i + 1 in by_index and is_done(i, by_index[i + 1])}
        found = replacement_candidates.states(folder, parsed, manifest, done, known, context)
        if replacing:
            chosen = next(state for state in found if state.bridge["before"] == parsed.render_bridge)
            if chosen.status in ("unavailable", "problem", "waiting", "review"):
                raise ValueError(f"H3 Timeline: the replacement before box {chosen.index + 1}: {chosen.note}")
        else:
            chosen = next((state for state in found if state.status == "next"), None)
        if chosen is not None:
            return cls.replace(chosen, parsed, name, folder, manifest, by_index, is_done, known,
                               clip, vae, audio_vae, ref_image_size, negative,
                               pin_target_audio=pin_target_audio)
    if next_index is None:
        finish_kw = {}
        if missing:
            finish_kw["missing"] = missing
        if pin_target_audio:
            finish_kw["pin_target_audio"] = True
        return cls.finish(name, folder, parsed, manifest, is_done, known, **finish_kw)
    if parsed.video_slices and parsed.video_slices[0] in images:
        partial_video.keep_source(folder, name, parsed.video_slices[0], images, audios, width, height,
                                  MediaHashes(images, audios).digest)
    box = plan(next_index)
    conflict = rules.carry_conflict(parsed, next_index, context)
    if conflict:
        raise ValueError(f"H3 Timeline: {conflict}")
    previous_index = rules.previous_index(parsed,next_index)
    previous = by_index.get(previous_index+1) if previous_index is not None else None
    video = audio = tail_guide = None
    carried_tail_digest = None
    if not box.fresh:
        prev_resolved = None
        if previous_index is not None and (
            stacks._box_source_take(parsed, previous_index) is not None
            or stacks._box_freeze(parsed, previous_index) is not None
        ):
            prev_resolved = stacks._resolve_base_entry(folder, parsed, manifest, previous_index)
            previous = prev_resolved[1] if prev_resolved is not None else None
        prev_is_imported = (
            previous is not None
            and _is_imported_entry(previous)
            and store.has_segment_media(folder, previous)
            and (previous.get("timeline") or {}).get("box") == parsed.boxes[previous_index].id
        )
        if (previous is None
                or (prev_resolved is None and not prev_is_imported
                    and (not store.has_segment_latents(folder, previous)
                         or (previous.get("timeline") or {}).get("box") != parsed.boxes[previous_index].id))):
            raise ValueError(f"H3 Timeline: render box {next_index} first, or enable Cut on box {next_index + 1}")
        if prev_resolved is None and not prev_is_imported:
            if ((previous.get("timeline") or {}).get("guide_chain", "") != rules.guide_chain(parsed, previous_index, context)
                    or (rules.guide_chain(parsed, previous_index, context) and not is_done(previous_index, previous))):
                raise ValueError(f"H3 Timeline: preview guides changed; render box {next_index} first to rebuild continuity")
            if (previous.get("timeline") or {}).get("plate_chain", "") != rules.plate_chain(parsed, previous_index):
                raise ValueError(f"H3 Timeline: appearance plates changed; render box {next_index} first to rebuild continuity")
            if (previous.get("timeline") or {}).get("text_chain", "") != rules.text_chain(parsed, previous_index, context):
                raise ValueError(f"H3 Timeline: timed text changed; render box {next_index} first to rebuild continuity")
            if rules.memory_sources(parsed, previous_index) and not is_done(previous_index, previous):
                raise ValueError(f"H3 Timeline: visual memory changed; render box {next_index} first to rebuild continuity")
            if not references_match(previous_index, previous):
                raise ValueError(f"H3 Timeline: references changed; render box {next_index} first, "
                                 f"or enable Cut on box {next_index + 1}")
        video, audio, tail_guide = _resolve_tail_carry(
            folder, parsed, previous_index, previous if prev_resolved is None else None,
            context, effective_carry_audio, vae, audio_vae, width=width, height=height,
        )
        carried_tail_digest = _tail_carry_digest(
            folder, parsed, previous_index, previous if prev_resolved is None else None,
            manifest, context, carried_audio=effective_carry_audio,
        )
    sequence = continuity.SequenceRef(name, folder, next_index + 1, previous, video, audio)
    memories = visual_memory.records(parsed, next_index, folder, by_index, is_done, width, height, layer_entries)
    memory_args = {}
    if video is not None:
        use_guide, guide_note = resolve_continuation_guide(
            parsed.continuation_guide, folder, previous, box_mode=box.slots.mode
        )
        if guide_note:
            box.notes.append(guide_note)
        if use_guide:
            memory_args['continuation_image'] = (
                tail_guide if tail_guide is not None else store.load_continuation_frame(folder, previous)
            )
            if (not stacks.has_clip_edits(parsed, previous_index)
                    and box_checks.is_post_processed_video(previous)
                    and not store.has_guide_frame(folder, previous)):
                box.notes.append(
                    f"Warning: box {previous_index + 1} has no saved guide_frames on a post-processed/interpolated "
                    "video; falling back to finished _last.png, which may mismatch carried latents."
                )
    if memories:
        memory_args["memories"] = visual_memory.load(
            folder, by_index, memories, layer_entries, vae=vae, width=width, height=height
        )
        memory_args["memory_frames"] = [item.get("frames") for item in memories]
        memory_args["memory_pixels"] = visual_memory.load_pixels(folder, by_index, memories, layer_entries)
        box.prompt = visual_memory.box_prompt(parsed, next_index, context, box, memories)
        sources = list(dict.fromkeys(str(item["index"]) for item in memories))
        views = "video references (preceding clip tail included)" if any(item.get("whole") for item in memories) else "earlier 5-frame views"
        box.notes.append(f"Visual memory: {len(memories)} {views} from box{'es' if len(sources) > 1 else ''} "
                         f"{', '.join(sources)}.")
    guides = rules.frame_guides(parsed, next_index, context)
    end = box.carried + box.frames - 1
    endpoint_files = {}
    for frame, file in guides:
        if frame == 0 and box.fresh:
            endpoint_files["first"] = file
        elif frame == end:
            endpoint_files["last"] = file
    if endpoint_files:
        memory_args["endpoint_images"] = {key: shot_preview.load_image(file) for key, file in endpoint_files.items()}
    loop_source_record = None
    loop_media_hash = None
    if rules.is_loop_closing(parsed, next_index):
        loop_info = _resolve_loop_source(folder, name, parsed, manifest, context=context)
        if loop_info is None or not loop_info["ready"]:
            raise ValueError(f"H3 Timeline: {(loop_info or {}).get('reason') or 'Loop target frame is not ready.'}")
        loop_img = _load_loop_target_image(
            folder, parsed, manifest, loop_info, images, loaded, width, height, vae, context=context
        )
        ep = dict(memory_args.get("endpoint_images") or {})
        ep["last"] = loop_img
        memory_args["endpoint_images"] = ep
        loop_source_record = loop_info["source_record"]
        if loop_info["source_kind"] == "slot":
            loop_media_hash = MediaHashes({loop_info["slot"]: loop_img}, {}).digest(loop_info["slot"])
        src_n = loop_info["source_box_index"] + 1
        box.notes.append(
            f"Loop to start: closing frame guided to box {src_n}'s opening frame ({loop_info['source_kind']})."
        )
    pin_slot = None
    if pin_target_audio:
        box_audios = effective_audios[next_index]
        pin_slot = next(
            (clip_item["slot"] for clip_item in rules.active_audio_clips(parsed, next_index, context)
             if clip_item["slot"] in box_audios),
            next((slot for slot in ("audio1", "audio2", "audio3") if slot in box_audios), None),
        )
        if pin_slot is None:
            raise ValueError("H3 Timeline: pin_target_audio is enabled, but no active audio input or lane covers this clip")
    positive, latent = conditioning.encode(box, clip, vae, audio_vae, width, height, ref_image_size,
                                           refs(next_index), effective_audios[next_index],
                                           skip_ref_audios=(pin_slot,) if pin_slot else (), **memory_args)
    internal_guides = [(frame, file) for frame, file in guides
                       if frame >= box.carried and frame != end and not (box.fresh and frame == 0)]
    positive = shot_preview.add_guides(positive, latent, vae, internal_guides)
    latent, positive, negative, segment, _ = continuity.prepare_segment(
        sequence, latent, context, effective_carry_audio, positive, negative, node="H3 Timeline", audio_context_frames=audio_context_frames,
        noise_vae=vae if parsed.context_noise else None, audio_feather=parsed.audio_feather,
        audio_continuation=parsed.audio_continuation)
    segment.preserve_following = True
    segment.regeneration = recovery
    segment.lora_overrides = rules.active_lora_overrides(box.box.lora_overrides)
    following_index = rules.following_index(parsed,next_index)
    following = by_index.get(following_index+1) if following_index is not None else None
    ending = 0
    if following is not None:
        same_box = (following.get("timeline") or {}).get("box") == parsed.boxes[following_index].id
        cut = rules.is_fresh(parsed, following_index)
        saved = by_index.get(next_index+1)
        references_changed = (saved is not None and (saved.get("timeline") or {}).get("box") == box.box.id
                              and not references_match(next_index, saved))
        guides_changed = ((following.get("timeline") or {}).get("guide_chain", "")
                          != rules.guide_chain(parsed, following_index, context))
        guides_changed |= ((following.get("timeline") or {}).get("plate_chain", "")
                           != rules.plate_chain(parsed, following_index))
        compatible = (same_box and store.has_segment_latents(folder, following)
                      and following.get("latent_width") == width and following.get("latent_height") == height
                      and following.get("context_frames", 0) > 0)
        text_changed = ((following.get("timeline") or {}).get("text_chain", "")
                        != rules.text_chain(parsed, following_index, context))
        rebuilding_next_job = bool(owner_job and any(
            attempt["unit_id"] == "box:" + parsed.boxes[following_index].id
            and attempt["state"] == "pending" for attempt in owner_job["attempts"]))
        rebuilding_next = bool(unfreeze_ending) or rebuilding_next_job
        if recovery:
            box.notes.append("Affected clips will move to Takes only after this render saves successfully.")
        elif rebuilding_next and not cut:
            # The durable API plan or ordered batch owns this continuation's replacement.
            # Retain its old bytes as a take, but generate an unfrozen end.
            box.notes.append("Following continuation is scheduled for rebuilding in this batch."
                             if unfreeze_ending else
                             "Following continuation is scheduled for rebuilding by the project job.")
        elif text_changed and not cut:
            box.notes.append("Timed text changed; rebuild following continuations up to the next cut.")
        elif guides_changed and not cut:
            # Rebuild this end from the accepted guide, not the obsolete neighbor's frozen overlap.
            segment.preserve_following = True
        elif same_box and not cut and (references_changed or not references_match(following_index, following)):
            box.notes.append("References changed; the boxes that continue this one are outdated until you "
                             "regenerate them.")
        elif compatible and not cut:
            ending = following["context_frames"]
            next_video, next_audio = store.load_segment_latents(folder, following)
            latent, segment.ending_video, segment.ending_audio = latents.build_ending(
                latent, next_video, next_audio, ending, effective_carry_audio, segment.context_frames,
                audio_continuation=parsed.audio_continuation)
            end_frame = segment.frames - ending
            positive, _ = latents.drop_guides_before(positive, 0, end_frame)
            negative, _ = latents.drop_guides_before(negative, 0, end_frame)
            if effective_carry_audio and parsed.audio_continuation == "guide" and next_audio is not None:
                _, cur_audio = latents.split_h3_latent(latent, "H3 Timeline")
                end_ticks = timing.ticks_for_frames(ending)
                if next_audio.shape[-1] < end_ticks:
                    raise ValueError(
                        f"H3 Timeline: following clip audio is shorter than the {ending}-frame overlap."
                    )
                end_start = timing.audio_tail_start(segment.frames, int(cur_audio.shape[-1]), ending)
                if end_start >= timing.ticks_for_frames(segment.context_frames):
                    positive = latents.inject_audio_guide(
                        positive, next_audio[:1, ..., :end_ticks], end_start, max_ticks=int(cur_audio.shape[-1])
                    )
            segment.preserve_following = True
        elif same_box and cut:
            segment.preserve_following = True
        elif parsed.render_box is not None and same_box and not cut:
            raise ValueError(f"H3 Timeline: box {next_index + 2} has no compatible saved overlap; "
                             "render the remaining boxes to rebuild continuity")
    if pin_slot is not None:
        latent = latents.pin_target_audio(latent, effective_audios[next_index][pin_slot], audio_vae, node="H3 Timeline")
        box.notes.append(f"Target audio pinned from {pin_slot} (audio_noise_mask = 0.0).")
    from .. import protection
    segment.protection_source = protection.source_info(parsed, next_index, by_index, is_done, guides, ending, folder=folder)
    segment.box_order = [item.id for item in parsed.boxes]
    has_edits = any(stacks.has_clip_edits(parsed, i) for i in range(len(parsed.boxes)))
    segment.restack = stacks.restacker(parsed, len(parsed.boxes)) if parsed.layers or parsed.tracks is not None or has_edits else None
    segment.description = box.prompt
    effective_seed = render_seed if render_seed is not None else box.box.seed
    box_layout = box.layout
    if effective_seed != box.box.seed:
        seeded_timeline = copy.deepcopy(parsed)
        seeded_timeline.boxes[next_index].seed = effective_seed
        box_layout = rules.layout_key(seeded_timeline, next_index, context)
    segment.timeline = {"box": box.box.id, "layout": box_layout, "mode": box.slots.mode,
                        "settings": box.settings, "media": hashes[next_index].of(box.slots),
                        "references": hashes[next_index].of(box.slots, keyframes=False),
                        "guide_chain": rules.guide_chain(parsed, next_index, context), "seed": effective_seed}
    if carried_tail_digest is not None:
        segment.timeline["carried_tail"] = carried_tail_digest
    if loop_source_record is not None:
        segment.timeline["loop_source"] = loop_source_record
    if loop_media_hash is not None:
        segment.timeline["loop_media"] = loop_media_hash
    if defer_full_video:
        segment.timeline["defer_full_video"] = True
    if box.generated > box.frames + box.carried:
        segment.timeline["played"] = box.frames
    if rules.text_chain(parsed, next_index, context):
        segment.timeline["text_chain"] = rules.text_chain(parsed, next_index, context)
    # Saving the last box without a take starts the full video; outdated boxes play in it until regenerated.
    segment.timeline_complete = (recovery is None and all(i == next_index or i in taken for i in range(len(parsed.boxes)))
                                 and layers_taken(folder, parsed, manifest))
    if rules.plate_chain(parsed, next_index):
        segment.timeline["plate_chain"] = rules.plate_chain(parsed, next_index)
    if memories:
        segment.timeline["memories"] = memories
    if ending:
        segment.timeline["ending_context_frames"] = ending
    if parsed.bridges:
        segment.timeline["splice"] = bridges.splice(parsed, known, folder=folder, manifest=manifest,
                                                    pin_target_audio=pin_target_audio)
        segment.bridge_splicer = bridges.splicer(parsed, known, pin_target_audio=pin_target_audio)
    if parsed.replacements:
        segment.timeline["replace"] = selections(folder, parsed, manifest, by_index, is_done, known)
    attach_soundtrack(segment.timeline, parsed, manifest)
    saved = next_index + 1 if next_index + 1 in by_index else 0
    info = describe(box, len(parsed.boxes), saved, segment.preserve_following)
    if ending:
        info += f" Ending frozen to the first {ending} frames of box {next_index + 2}; later boxes are kept."
    status = _status(name, folder, parsed, manifest, is_done, known=known, pin_target_audio=pin_target_audio)
    status["rendering"] = {"kind": "box", "id": box.box.id, "index": next_index + 1}
    return io.NodeOutput(positive, negative, latent, segment, effective_seed, box.prompt, info,
                         ui={"h3c_timeline": [status]})

