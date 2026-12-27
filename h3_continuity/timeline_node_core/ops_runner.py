"""Layer, bridge, replace, flatten, and finish execution helpers for H3C_Timeline."""

from comfy_execution.graph_utils import ExecutionBlocker
from .. import bridges
from .. import conditioning
from .. import nodes as continuity
import datetime
from comfy_api.latest import io
from .. import latents
from .. import layers
import os
from .. import replacement_candidates
from .. import timeline as rules
from .. import shot_preview
from .. import stacks
from .. import store
from .. import timing
from .. import visual_memory
from .helpers import (
    FULL_VIDEO_CRF,
    MediaHashes,
    _is_imported_entry,
    _layer_entries,
    _missing_media_error,
    attach_soundtrack,
    layers_taken,
    selections,
)
from .status import (
    _status,
)
from .bridge_media import (
    _render_flf2va_bridge,
    _resolve_bridge_edge,
)

def layer(cls, state, parsed, name, folder, manifest, by_index, is_done, known, bridge_known, complete, media,
          clip, vae, audio_vae, negative, *, render_seed=None, defer_full_video=False, pin_target_audio=False):
    """Renders the video of `state` as a fresh generation of its clip's time, planned on the layer view."""
    index, item = state.index, state.layer
    width, height, context, carry_audio, ref_image_size, audio_context_frames = (known[key] for key in (
        "width", "height", "context_frames", "carry_audio", "ref_image_size", "audio_context_frames"))
    view = layers.view(parsed, index, item)
    images, audios = media(view, index)
    plan = layers.plan(parsed, index, item, context, carry_audio, width, height, ref_image_size, images, audios,
                       audio_context_frames=audio_context_frames)
    hashes = MediaHashes(images, audios)
    layer_entries = _layer_entries(manifest)
    memories = visual_memory.records(view, index, folder, by_index, is_done, width, height, layer_entries)
    memory_args = {}
    if memories:
        memory_args["memories"] = visual_memory.load(
            folder, by_index, memories, layer_entries, vae=vae, width=width, height=height
        )
        memory_args["memory_frames"] = [record.get("frames") for record in memories]
        memory_args["memory_pixels"] = visual_memory.load_pixels(folder, by_index, memories, layer_entries)
        plan.prompt = visual_memory.box_prompt(view, index, context, plan, memories)
    guides = rules.frame_guides(view, index, context)
    end = plan.frames - 1
    endpoint_files = {("first" if frame == 0 else "last"): file for frame, file in guides if frame in (0, end)}
    if endpoint_files:
        memory_args["endpoint_images"] = {key: shot_preview.load_image(file) for key, file in endpoint_files.items()}
    positive, latent = conditioning.encode(plan, clip, vae, audio_vae, width, height, ref_image_size, images, audios,
                                           **memory_args)
    positive = shot_preview.add_guides(positive, latent, vae, [(frame, file) for frame, file in guides
                                                               if frame not in (0, end)])
    sequence = continuity.SequenceRef(name, folder, index + 1, None, None, None)
    latent, positive, negative, segment, _ = continuity.prepare_segment(
        sequence, latent, context, carry_audio, positive, negative, node="H3 Timeline",
        audio_context_frames=audio_context_frames, audio_feather=parsed.audio_feather)
    segment.preserve_following = True
    segment.box_order = [box.id for box in parsed.boxes]
    segment.restack = stacks.restacker(parsed, len(parsed.boxes))
    segment.description = plan.prompt
    segment.lora_overrides = rules.active_lora_overrides(parsed.boxes[index].lora_overrides)
    effective_seed = render_seed if render_seed is not None else item["seed"]
    seeded_item = item if effective_seed == item["seed"] else {**item, "seed": effective_seed}
    segment.timeline = {"layer": item["id"], "box": parsed.boxes[index].id,
                        "layout": layers.layer_key(parsed, index, seeded_item, context), "mode": plan.slots.mode,
                        "settings": plan.settings, "media": hashes.of(plan.slots),
                        "references": hashes.of(plan.slots, keyframes=False), "seed": effective_seed,
                        "layer_ids": layers.ids(parsed)}
    if defer_full_video:
        segment.timeline["defer_full_video"] = True
    if plan.generated > plan.frames:
        segment.timeline["played"] = plan.frames
    if memories:
        segment.timeline["memories"] = memories
    if parsed.bridges:
        segment.timeline["splice"] = bridges.splice(parsed, bridge_known, folder=folder, manifest=manifest,
                                                    pin_target_audio=pin_target_audio)
        segment.bridge_splicer = bridges.splicer(parsed, bridge_known, pin_target_audio=pin_target_audio)
    if parsed.replacements:
        segment.timeline["replace"] = selections(folder, parsed, manifest, by_index, is_done, bridge_known)
    attach_soundtrack(segment.timeline, parsed, manifest)
    segment.timeline_complete = complete
    label = layers.label(parsed, index, item["id"])
    info = (f"Clip {index + 1} video {label}: {plan.slots.mode.upper()}, a fresh generation of the clip's "
            f"{plan.frames} frames ({timing.seconds(plan.frames):.2f} s). Seed {effective_seed}.")
    if state.entry is not None:
        info += " Saving it moves its earlier take to takes/."
    info = " ".join([info, *plan.notes])
    status = _status(name, folder, parsed, manifest, is_done, known=bridge_known, pin_target_audio=pin_target_audio)
    status["rendering"] = {"kind": "layer", "id": item["id"], "box_id": parsed.boxes[index].id, "index": index + 1}
    return io.NodeOutput(positive, negative, latent, segment, effective_seed, plan.prompt, info,
                         ui={"h3c_timeline": [status]})


def bridge(cls, state, parsed, name, folder, manifest, by_index, is_done, known, complete,
           clip, vae, audio_vae, ref_image_size, negative, *, render_seed=None, defer_full_video=False,
           audios=None, pin_target_audio=False):
    """Renders the bridge of `state` between the effective visible edges of its two boxes."""
    before_idx = rules.previous_index(parsed, state.index)
    after_idx = state.index
    before_pair = stacks._resolve_base_entry(folder, parsed, manifest, before_idx)
    after_pair = stacks._resolve_base_entry(folder, parsed, manifest, after_idx)
    before_dir, before = before_pair if before_pair is not None else (folder, by_index[before_idx + 1])
    after_dir, after = after_pair if after_pair is not None else (folder, by_index[after_idx + 1])
    width, height, context, carry_audio = (known[key] for key in ("width", "height", "context_frames", "carry_audio"))
    audio_context_frames = known.get('audio_context_frames', 0)
    effective_seed = render_seed if render_seed is not None else state.bridge["seed"]
    bridge_spec = state.bridge if effective_seed == state.bridge["seed"] else {**state.bridge, "seed": effective_seed}
    plan = bridges.plan(parsed, bridge_spec, context, carry_audio, width, height, before, after,
                        audio_context_frames=audio_context_frames)
    if bridges.bridge_mode(bridge_spec) in ("flf2va", "edit"):
        return _render_flf2va_bridge(
            state, parsed, name, folder, manifest, by_index, is_done, known, complete,
            clip, vae, audio_vae, ref_image_size, negative,
            before_idx=before_idx, after_idx=after_idx,
            before_dir=before_dir, before=before, after_dir=after_dir, after=after,
            bridge_spec=bridge_spec, plan=plan, effective_seed=effective_seed,
            audios=audios, pin_target_audio=pin_target_audio, defer_full_video=defer_full_video,
        )
    c_frames = plan.carried
    e_frames = plan.generated - plan.carried - plan.frames
    video, audio, before_edited = _resolve_bridge_edge(
        folder, parsed, manifest, before_idx, c_frames, "before", width, height, carry_audio, vae, audio_vae,
    )
    next_video, next_audio, after_edited = _resolve_bridge_edge(
        folder, parsed, manifest, after_idx, e_frames, "after", width, height, carry_audio, vae, audio_vae,
    )
    positive, latent = conditioning.encode(plan, clip, vae, audio_vae, width, height, ref_image_size, {}, {})
    sequence = continuity.SequenceRef(name, folder, state.index + 1, before, video, audio)
    latent, positive, negative, segment, _ = continuity.prepare_segment(
        sequence, latent, c_frames, carry_audio, positive, negative, node="H3 Timeline",
        audio_context_frames=audio_context_frames,
    )
    latent, segment.ending_video, segment.ending_audio = latents.build_ending(
        latent, next_video, next_audio, e_frames, carry_audio, segment.context_frames,
    )
    segment.preserve_following = True
    segment.box_order = [item.id for item in parsed.boxes]
    has_edits = any(stacks.has_clip_edits(parsed, i) for i in range(len(parsed.boxes)))
    segment.restack = stacks.restacker(parsed, len(parsed.boxes)) if parsed.layers or parsed.tracks is not None or has_edits else None
    segment.description = plan.prompt
    segment.timeline = bridges.record(
        folder, parsed, bridge_spec, plan, before, after, known, manifest=manifest,
        before_index=before_idx, after_index=after_idx,
        before_dir=before_dir, after_dir=after_dir,
        used_edited_edge=before_edited or after_edited,
        pin_target_audio=pin_target_audio,
    )
    segment.bridge_splicer = bridges.splicer(parsed, known, pin_target_audio=pin_target_audio)
    if defer_full_video:
        segment.timeline["defer_full_video"] = True
    if parsed.replacements:
        segment.timeline["replace"] = selections(folder, parsed, manifest, by_index, is_done, known)
    attach_soundtrack(segment.timeline, parsed, manifest)
    segment.timeline_complete = complete
    n = after_idx + 1
    prev_n = before_idx + 1
    info = (f"Bridge before box {n}: {plan.frames} new frames, from box {prev_n}'s last {c_frames} frames "
            f"to box {n}'s first {e_frames}. Seed {effective_seed}.")
    if state.entry is not None:
        info += " Saving it moves its earlier take to takes/."
    status = _status(name, folder, parsed, manifest, is_done, known=known, pin_target_audio=pin_target_audio)
    status["rendering"] = {
        "kind": "bridge",
        "id": state.bridge["before"],
        "index": after_idx + 1,
        "mode": bridges.bridge_mode(bridge_spec),
    }
    return io.NodeOutput(positive, negative, latent, segment, effective_seed, plan.prompt, info,
                         ui={"h3c_timeline": [status]})


def replace(cls, state, parsed, name, folder, manifest, by_index, is_done, known,
            clip, vae, audio_vae, ref_image_size, negative, *, pin_target_audio=False):
    """Renders a candidate for the reviewed replacement of `state` from the footage that survives around it."""
    before, after = by_index[rules.previous_index(parsed,state.index)+1], by_index[state.index + 1]
    width, height, context, carry_audio = (known[key] for key in ("width", "height", "context_frames", "carry_audio"))
    audio_context_frames = known.get('audio_context_frames', 0)
    plan = replacement_candidates.plan(parsed, state, width, height, context, carry_audio,
                                       audio_context_frames=audio_context_frames)
    positive, latent = conditioning.encode(plan, clip, vae, audio_vae, width, height, ref_image_size, {}, {})
    latent, positive, negative, segment = replacement_candidates.prepare(
        state, latent, positive, negative, (name, folder, state.index + 1, before),
        store.load_segment_latents(folder, before), store.load_segment_latents(folder, after), vae, carry_audio,
        audio_context_frames=audio_context_frames)
    shape, bridge = state.geometry, state.bridge
    segment.description = plan.prompt
    segment.timeline = {"replacement": bridge["before"], "region": state.region, "recipe": state.recipe,
                        "settings": plan.settings, "from": bridges.link(folder, before),
                        "to": bridges.link(folder, after), "left": shape.left, "right": shape.right,
                        "windows": [list(shape.left_window), list(shape.right_window)],
                        "played": shape.frames, "seed": bridge["seed"]}
    if parsed.bridges:
        segment.timeline["splice"] = bridges.splice(parsed, known, folder=folder, manifest=manifest,
                                                    pin_target_audio=pin_target_audio)
    attach_soundtrack(segment.timeline, parsed, manifest)
    n = state.index + 1
    info = (f"Replacement candidate before box {n}: {shape.frames} frames in place of the last {shape.left} of box "
            f"{n - 1} and the first {shape.right} of box {n}, from box {n - 1}'s surviving {shape.context_frames} "
            f"frames to box {n}'s next {shape.ending_frames}. Seed {bridge['seed']}. It plays in the full video "
            "only once you select it.")
    status = _status(name, folder, parsed, manifest, is_done, known=known, pin_target_audio=pin_target_audio)
    status["rendering"] = {"kind": "replacement", "id": bridge["before"], "index": state.index + 1}
    return io.NodeOutput(positive, negative, latent, segment, bridge["seed"], plan.prompt, info,
                         ui={"h3c_timeline": [status]})


def flatten(cls, index, parsed, name, folder, manifest, width, height, context, carry_audio, ref_image_size,
            audio_context_frames, clip, vae, audio_vae, negative, *, defer_full_video=False,
            pin_target_audio=False):
    """GPU Flatten (Tier 2): encode clip `index`'s composited `stack@<clip_id>.mp4` + waveform through Video VAE
    and Audio VAE into real H3 latents with all-zero noise_mask and lazy video/audio skip flags."""
    import copy
    from fractions import Fraction
    import av
    import numpy as np
    import torch
    import comfy.nested_tensor
    from .. import color as color_mod, flatten as flatten_mod, media as media_mod

    box = parsed.boxes[index]
    plan = flatten_mod.build_gpu_flatten_plan(folder, parsed, manifest, index)
    stack_entry = stacks.ensure_clip_stack(folder, parsed, manifest, index, crf=FULL_VIDEO_CRF)
    if stack_entry is None or not stack_entry.get("video"):
        raise ValueError(f"H3 Timeline: clip {index + 1} has no composited video to flatten")

    video_path = os.path.join(folder, stack_entry["video"]["file"])
    _, _, _, _, src_rate, src_space = media_mod._signature(video_path)
    visible = plan["visible_frames"]
    grid_frames = plan["grid_frames"]
    src_count = media_mod._source_frames(video_path, 0, None)
    picks, _ = media_mod._picks(0, src_count, src_rate, Fraction(timing.FPS), Fraction(0))
    if not picks:
        raise ValueError(f"H3 Timeline: {os.path.basename(video_path)} has no frames to flatten")
    picks = (picks + picks[-1:] * visible)[:visible]

    decoded = []
    position, last_rgb = 0, None
    with av.open(video_path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            if position >= len(picks):
                break
            if number < picks[position]:
                continue
            last_rgb = media_mod._frame_to_rgb(frame, src_space, "sRGB", width, height, color_mod)
            while position < len(picks) and picks[position] == number:
                decoded.append(last_rgb)
                position += 1
    while position < len(picks) and last_rgb is not None:
        decoded.append(last_rgb)
        position += 1
    frames_t = torch.from_numpy(np.stack(decoded, axis=0)).float()
    padded = media_mod.fit_frame_count(frames_t, grid_frames)
    video_latent = vae.encode(padded)
    if video_latent.ndim == 4:
        video_latent = video_latent.unsqueeze(0)
    video_latent = video_latent[:1]
    expected_tokens = timing.tokens_for_frames(grid_frames)
    if video_latent.ndim != 5 or video_latent.shape[1] != 24 or video_latent.shape[2] != expected_tokens:
        raise ValueError(
            f"H3 Timeline: VAE encoded flattened clip as {tuple(video_latent.shape)}, "
            f"expected (1, 24, {expected_tokens}, H/16, W/16)"
        )

    expected_ticks = timing.ticks_for_frames(grid_frames)
    stack_sr = stack_entry.get("audio_sample_rate")
    stack_wave = store.load_waveform(folder, stack_entry) if stack_sr else None
    if stack_wave is not None and stack_sr:
        if plan["needs_audio_vae"]:
            if audio_vae is None:
                raise ValueError("H3 Timeline: connect audio_vae to GPU-flatten composited audio")
            vae_sr = int(getattr(audio_vae, "audio_sample_rate", 32000))
            wave = stack_wave.float().cpu()
            if int(stack_entry.get("context_frames") or 0) > 0:
                s_ctx = int(stack_entry["context_frames"])
                p0 = timing.sample_at_frame(s_ctx, int(stack_sr))
                want_vis = timing.sample_at_frame(visible, int(stack_sr))
                wave = wave[:, p0:p0 + want_vis]
            if int(stack_sr) != vae_sr:
                import comfy.audio
                wave = comfy.audio.resample(wave, int(stack_sr), vae_sr)
            wave = wave[:2] if wave.shape[0] >= 2 else wave.repeat(2, 1)
            want_samples = timing.sample_at_frame(grid_frames, vae_sr)
            if wave.shape[1] < want_samples:
                wave = torch.nn.functional.pad(wave, (0, want_samples - wave.shape[1]))
            elif wave.shape[1] > want_samples:
                wave = wave[:, :want_samples]
            audio_latent = audio_vae.encode(wave.unsqueeze(0).movedim(1, -1))[:1]
            if audio_latent.shape[-1] < expected_ticks:
                audio_latent = torch.nn.functional.pad(audio_latent, (0, expected_ticks - audio_latent.shape[-1]))
            elif audio_latent.shape[-1] > expected_ticks:
                audio_latent = audio_latent[..., :expected_ticks]
        else:
            base_pair = stacks._resolve_base_entry(folder, parsed, manifest, index)
            if base_pair is not None and store.has_segment_latents(*base_pair):
                _, base_audio = store.load_segment_latents(*base_pair)
                base_ctx = int(base_pair[1].get("context_frames") or 0)
                t0 = timing.ticks_for_frames(base_ctx)
                audio_latent = base_audio[:1, ..., t0:t0 + expected_ticks].clone()
                if audio_latent.shape[-1] < expected_ticks:
                    audio_latent = torch.nn.functional.pad(audio_latent, (0, expected_ticks - audio_latent.shape[-1]))
            else:
                audio_latent = torch.zeros((1, 32, 2, expected_ticks), dtype=video_latent.dtype, device=video_latent.device)
    else:
        audio_latent = torch.zeros((1, 32, 2, expected_ticks), dtype=video_latent.dtype, device=video_latent.device)

    video_mask = torch.zeros((1, 1) + tuple(video_latent.shape[2:]), device=video_latent.device)
    audio_mask = torch.zeros((1, 1) + tuple(audio_latent.shape[2:]), device=audio_latent.device)
    latent = {
        "samples": comfy.nested_tensor.NestedTensor((video_latent, audio_latent)),
        "noise_mask": comfy.nested_tensor.NestedTensor((video_mask, audio_mask)),
    }

    # Build post-flatten timeline view with box `index`'s edits and legacy layers cleared so restacking and
    # layout/settings match the saved native flattened clip cleanly.
    parsed_after = copy.deepcopy(parsed)
    flatten_mod._apply_flattened_box_state(parsed_after, index, visible)

    base_pair = stacks._resolve_base_entry(folder, parsed, manifest, index)
    base_tl = {
        k: v
        for k, v in ((base_pair[1].get("timeline") if base_pair else None) or {}).items()
        if k not in continuity.UNSAVED
    }
    slots_after = rules.box_slots(parsed_after, index, context)
    flat_layout = rules.layout_key(parsed_after, index, context)
    flat_settings = rules.box_settings(
        rules.is_fresh(parsed_after, index),
        slots_after.mode,
        width,
        height,
        context,
        False if pin_target_audio else carry_audio,
        ref_image_size,
        audio_context_frames=audio_context_frames,
    )
    if pin_target_audio:
        flat_settings["pin_target_audio"] = True
    has_edits_after = any(stacks.has_clip_edits(parsed_after, i) for i in range(len(parsed_after.boxes)))
    restack_after = (
        stacks.restacker(parsed_after, len(parsed_after.boxes))
        if parsed_after.layers or parsed_after.tracks is not None or has_edits_after
        else None
    )

    sequence = continuity.SequenceRef(name, folder, index + 1, None, None, None)
    segment = continuity.SegmentPlan(
        sequence=sequence,
        context_frames=0,
        carried_ticks=audio_latent.shape[-1],
        frames=grid_frames,
        latent_size=tuple(video_latent.shape[3:]),
        carried_video=video_latent,
        carried_audio=audio_latent,
        description=box.prompt,
        preserve_following=True,
        box_order=[b.id for b in parsed_after.boxes],
        restack=restack_after,
        protection_source={"status": "skip", "reason": "GPU flatten"},
        timeline={
            **base_tl,
            "flatten": box.id,
            "render_flatten": box.id,
            "box": box.id,
            "layout": flat_layout,
            "mode": slots_after.mode,
            "settings": flat_settings,
            "seed": box.seed,
            "played": visible,
            "stack_stem": stack_entry["stem"],
            "stack_video": copy.deepcopy(stack_entry["video"]),
            "patch_ids": [p["id"] for p in stacks._box_patches(parsed, index)],
            "skip_video_decode": True,
            "use_raw_audio_vae": True,
            "defer_full_video": defer_full_video,
            "flattened": True,
        },
    )
    known = bridges.settings(width, height, context, carry_audio, audio_context_frames=audio_context_frames)
    by_index = {entry["index"]: entry for entry in manifest["segments"]}
    taken = {
        i for i in range(len(parsed_after.boxes))
        if i + 1 in by_index and (
            store.has_segment_latents(folder, by_index[i + 1])
            or (_is_imported_entry(by_index[i + 1]) and store.has_segment_media(folder, by_index[i + 1]))
        )
    }
    for i in range(len(parsed_after.boxes)):
        if i not in taken and (stacks._box_source_take(parsed_after, i) is not None
                               or stacks._box_freeze(parsed_after, i) is not None):
            res = stacks._resolve_base_entry(folder, parsed_after, manifest, i)
            if res is not None and res[1].get("video") and os.path.isfile(os.path.join(res[0], res[1]["video"]["file"])):
                taken.add(i)
    segment.timeline_complete = (
        all(i == index or i in taken for i in range(len(parsed_after.boxes)))
        and layers_taken(folder, parsed_after, manifest)
    )
    if parsed_after.bridges:
        segment.timeline["splice"] = bridges.splice(parsed_after, known, folder=folder, manifest=manifest,
                                                    pin_target_audio=pin_target_audio)
        segment.bridge_splicer = bridges.splicer(parsed_after, known, pin_target_audio=pin_target_audio)
    attach_soundtrack(segment.timeline, parsed_after, manifest)
    # Empty positive/negative conditionings skip DiT sampling (0 steps) even when `negative` is wired.
    positive = []
    neg_out = []
    info = f"GPU Flatten clip {index + 1} ({box.id}): {visible} visible frames encoded to {grid_frames}-frame H3 latents."
    return io.NodeOutput(positive, neg_out, latent, segment, box.seed, box.prompt, info)


def finish(cls, name, folder, parsed, manifest, is_done, known=None, *, missing=(), pin_target_audio=False):
    """Every box has a saved take: move bridges the Timeline no longer has to takes/, start the full video in the
    background and block the sampling nodes. Takes of boxes the Timeline no longer has stay where they are, so
    the box finds its take again when it comes back."""
    with continuity.sequence_lock(folder):
        from ..sequence_auth import authorize_sequence, sequence_owner
        authorize_sequence(name, sequence_owner(cls), "conditioning")
        latest = store.load_manifest(folder)
        aligned = store.align(latest, [box.id for box in parsed.boxes])
        if latest["segments"] != manifest["segments"]:
            raise ValueError("H3 Timeline: saved boxes changed during completion; queue again to use their current versions")
        manifest = latest
        count = len(parsed.boxes)
        if missing:
            info = _missing_media_error(parsed, missing)
        else:
            info = ("The box" if count == 1 else f"All {count} boxes") + f" of '{name}' {'is' if count == 1 else 'are'} rendered"
        now = datetime.datetime.now()
        moved = bridges.keep(folder, manifest, {bridge["before"] for bridge in parsed.bridges}, now)
        moved_layers = layers.keep(folder, manifest, set(layers.ids(parsed)), now)
        if moved or moved_layers or aligned:
            store.write_manifest(folder, manifest)
        if moved:
            info += f"; moved {moved} bridge{'s' if moved > 1 else ''} the Timeline no longer has to takes/"
        if moved_layers:
            info += f"; moved {moved_layers} video{'s' if moved_layers > 1 else ''} the Timeline no longer has to takes/"
        keys = bridges.splice(parsed, known or {}, folder=folder, manifest=manifest, pin_target_audio=pin_target_audio)
        spliced = bridges.spliced(folder, manifest, keys, timeline=parsed) if keys else []
        joined = {**manifest, "segments": store.placed(manifest, count)}
        finish_seconds = store.sequence_seconds(joined, spliced)
        if rules.is_loop_trim_active(parsed) and finish_seconds > 1 / timing.FPS:
            finish_seconds -= 1 / timing.FPS
        info += f" ({finish_seconds:.1f} s). Nothing to generate."
        blocked = ExecutionBlocker(None)
        status = _status(name, folder, parsed, manifest, is_done, materialize=False, known=known,
                         managed_owner=sequence_owner(cls), _lock_held=True, pin_target_audio=pin_target_audio)
        return io.NodeOutput(blocked, blocked, blocked, blocked, blocked, blocked, info, ui={"h3c_timeline": [status]})

