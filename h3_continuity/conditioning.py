"""A timeline box's H3 conditioning and empty latent, built with the core MiniMax H3 nodes."""

from . import frame_refmods, latents, refmods, store, timing, trajectory_carry


def _core():
    from comfy_extras import nodes_minimax_h3
    return nodes_minimax_h3


def sample_memory_indices(frame_count, full_video):
    """Frame indices presented to Qwen3-VL for a visual-memory video window.

    Five-frame views show frame 0. Multi-frame replay windows up to 1 second (<= 24 frames)
    present their start and closing frames (2 frames = 1 Qwen3-VL temporal block). Longer
    windows sample at 2 fps plus the closing frame, snapping a small trailing gap (< 0.25 s)
    onto the closing frame instead of adding an extra near-duplicate 2-frame block.
    """
    frame_count = max(1, int(frame_count))
    if not full_video or frame_count <= 1:
        return [0]
    last = frame_count - 1
    if frame_count <= timing.FPS:
        return [0, last]
    step = timing.FPS // 2
    indices = list(range(0, frame_count, step))
    if indices[-1] != last:
        if last - indices[-1] < step // 2:
            indices[-1] = last
        else:
            indices.append(last)
    return indices


def memory_references(clip, vae, memories, *, memory_frames=(), memory_pixels=()):
    """Present source pixels to CLIP while retaining original H3 reference latent dimensions."""
    memory_blocks = []
    if memories:
        items = []
        for i, video in enumerate(memories):
            cached = memory_pixels[i] if i < len(memory_pixels) else None
            if cached is not None:
                sampled, timestamps = cached
                items.append({"type": "video", "data": sampled.clone(), "timestamps": list(timestamps)})
            else:
                # Pixels present the reference to H3's text encoder; the DiT receives the original saved latent.
                frames = vae.decode(video)
                frames = frames.reshape(-1, *frames.shape[-3:])
                delivered = memory_frames[i] if i < len(memory_frames) else None
                if delivered is not None:
                    frames = frames[:delivered]
                full_video = delivered is not None or video.shape[2] > 2
                indices = sample_memory_indices(len(frames), full_video)
                items.append({"type": "video", "data": frames[indices].clone(),
                              "timestamps": [frame / timing.FPS for frame in indices]})
            memory_blocks.append({"kind": "video", "latent_t": video.shape[2], "latent_h": video.shape[3],
                                  "latent_w": video.shape[4], "ref_audio_t": 0, "latent": video, "audio_latent": None,
                                  "h3c_memory": True})
        clip = refmods.ReferenceClip(clip, items)
    return clip, memory_blocks


def encode(plan, clip, vae, audio_vae, width, height, ref_image_size, images, audios, memories=(), *,
           endpoint_images=None, memory_frames=(), memory_pixels=(), continuation_image=None, skip_ref_audios=(),
           carried_video=None, exit_motion=None):
    """(positive, latent) for `plan`, a timeline.BoxPlan; `images` / `audios` map slot names to inputs."""
    core = _core()
    slots = plan.slots
    ref_audio_slots = [name for name in slots.audio_inputs if name not in skip_ref_audios]
    endpoints = endpoint_images or {}
    first = endpoints.get("first") if plan.fresh else None
    if first is None and slots.first:
        first = images[slots.first]
    last = endpoints.get("last")
    if last is None and slots.last:
        last = images[slots.last]
    first = first[:1] if first is not None else None
    last = last[:1] if last is not None else None
    # A box that drops generated frames ends on its last played frame, not on the last generated one. A box that
    # plays one frame opens on its first frame, so it has no frame left for its last.
    end = plan.carried + plan.frames - 1 if plan.generated > plan.carried + plan.frames else -1
    if (first is not None and end == 0
            and not (slots.mode != "ref2va" and slots.last
                     and (endpoints.get("first") is not None or plan.box.flf_refmods))):
        last = None
    clip, memory_blocks = memory_references(clip, vae, memories, memory_frames=memory_frames, memory_pixels=memory_pixels)
    if slots.mode != "ref2va":
        blocks = []
        has_non_endpoint_refs = bool(slots.image_inputs or slots.refmods or ref_audio_slots)
        cached_refs = plan.box.flf_refmods and (not plan.fresh or first is not None or has_non_endpoint_refs)
        if cached_refs:
            references = [image for image in (first, last) if image is not None]
            references.extend(images[name] for name in slots.image_inputs)
            clip, blocks = frame_refmods.prepare(clip, vae, references, slots.refmods,
                                                 [audios[name] for name in ref_audio_slots], audio_vae)
        native_last = last if (end == -1 or (first is not None and endpoints.get("first") is not None)
                              or cached_refs) else None
        positive, latent = core.MiniMaxH3ImageToVideo.execute(clip, vae, plan.prompt, width, height, plan.generated,
                                                            first_frame=first,
                                                            last_frame=native_last).args
        if native_last is not None and end != -1:
            # Keep native text-image order/crop, placing Last at the delivered end; one frame belongs to First.
            positive = [[embedding, {**meta, "minimax_keyframes": [
                {**kf, "resolved_frame_index": end} if kf["resolved_frame_index"] == plan.generated - 1 else kf
                for kf in meta["minimax_keyframes"] if end != 0 or kf["resolved_frame_index"] != plan.generated - 1]}]
                for embedding, meta in positive]
        if blocks or memory_blocks:
            positive = [[embedding, {**meta, "minimax_refs": blocks + memory_blocks}] for embedding, meta in positive]
        if last is not None and end != -1 and native_last is None:
            positive = core.MiniMaxH3AddGuide.execute(positive, latent, end, vae=vae, image=last).args[0]
        return continuation_guide(
            positive, latent, vae, plan.carried, continuation_image,
            carried_video=carried_video, exit_motion=exit_motion,
        ), latent
    blocks = []
    if slots.refmods:
        clip, blocks = refmods.prepare(clip, vae, slots.refmods)
    positive, latent = core.MiniMaxH3ReferenceToVideo.execute(
        clip, plan.prompt, width, height, plan.generated, ref_image_size=ref_image_size, vae=vae,
        audio_vae=audio_vae,
        ref_images={f"ref_image_{i}": images[name] for i, name in enumerate(slots.image_inputs, 1)} or None,
        ref_videos={f"ref_video_{i}": images[name] for i, name in enumerate(slots.video_inputs, 1)} or None,
        ref_video_audios={f"ref_video_audio_{i}": audios[name.replace("video", "video_audio")]
                          for i, name in enumerate(slots.video_inputs, 1)
                          if name.replace("video", "video_audio") in slots.video_audio_inputs} or None,
        ref_audios={f"ref_audio_{i}": audios[name] for i, name in enumerate(ref_audio_slots, 1)} or None).args
    blocks += memory_blocks
    if blocks:
        positive = [[embedding, {**meta, "minimax_refs": list(meta.get("minimax_refs", [])) + blocks}]
                    for embedding, meta in positive]
    for frame_idx, image in ((0, first), (end, last)):
        if image is not None:
            positive = core.MiniMaxH3AddGuide.execute(positive, latent, frame_idx, vae=vae, image=image).args[0]
    return continuation_guide(
        positive, latent, vae, plan.carried, continuation_image,
        carried_video=carried_video, exit_motion=exit_motion,
    ), latent


def continuation_guide(positive, latent, vae, carried, image, *, carried_video=None, exit_motion=None):
    """The frozen replay does not constrain the first free frame's visible pose.

    Preserves exact static `prev[-1]` guide behavior when trailing motion is stationary, while
    kinematically forward-warping the guide latent when outgoing motion is active so moving
    continuations advance smoothly across `carried` instead of freezing for 1 frame (`v = 0`).
    """
    if not carried or any(kf['resolved_frame_index'] == carried
            for _, meta in positive for kf in meta.get('minimax_keyframes', [])):
        return positive
    if image is None and carried_video is None:
        return positive
    estimate = (
        trajectory_carry.estimate_trailing_trajectory(carried_video, exit_motion=exit_motion)
        if carried_video is not None
        else None
    )
    if image is not None:
        positive = _core().MiniMaxH3AddGuide.execute(positive, latent, carried, vae=vae, image=image[:1]).args[0]
        if estimate is None or not estimate.is_moving:
            return positive
        return trajectory_carry.apply_kinematic_guide_to_conditioning(
            positive, carried, carried_video, estimate=estimate
        )
    if estimate is None or not estimate.is_moving:
        return positive
    guide_latent, _ = trajectory_carry.extrapolate_kinematic_guide_latent(
        None, carried_video, estimate=estimate, lead_frames=1.0
    )
    return trajectory_carry.inject_latent_guide_keyframe(positive, carried, guide_latent)


def _insert_after_images(items, new_item, *, key="type"):
    """Insert `new_item` right after leading image entries so `@chunk` always owns `<Video 1>`."""
    out = list(items)
    insert_at = 0
    while insert_at < len(out) and out[insert_at].get(key) == "image":
        insert_at += 1
    out.insert(insert_at, new_item)
    return out


class _ChunkReferenceClip:
    """Inject `@chunk` as `<Video 1>` before any external ref videos (`<Video 2..3>`)."""

    def __init__(self, clip, item):
        self.clip, self.item = clip, item

    def tokenize(self, prompt, minimax_ref_items=None, images=None):
        items = list(minimax_ref_items or []) or [{"type": "image", "data": image} for image in (images or [])]
        items = _insert_after_images(items, self.item, key="type")
        return self.clip.tokenize(prompt, minimax_ref_items=items)

    def encode_from_tokens_scheduled(self, tokens):
        return self.clip.encode_from_tokens_scheduled(tokens)


def load_chunk_reference(base_dir, base_entry, window, vae):
    """Build `(chunk_item, chunk_block)` for `@chunk` (`<Video 1>`) covering `[window.ref_start_l, +ref_frames)`.

    Reads direct H3 video latent tokens via `store.load_video_window` whenever `ref_start_l % 17 == 0`
    (zero VAE re-encode), falling back to `latents.window(..., vae=vae)` only when off-grid.
    """
    if window.ref_start_l % timing.GRID_STEP == 0:
        start_tok = (window.ref_start_l // timing.GRID_STEP) * 5
        num_tok = timing.tokens_for_frames(window.ref_frames)
        chunk_video = store.load_video_window(base_dir, base_entry, start_tok, num_tok)
    else:
        base_video, base_audio = store.load_segment_latents(base_dir, base_entry)
        chunk_video, _ = latents.window(base_video, base_audio, window.ref_start_l, window.ref_frames, vae=vae)

    frames = vae.decode(chunk_video)
    frames = frames.reshape(-1, *frames.shape[-3:])[..., :3]
    sample_idx = list(range(0, len(frames), timing.FPS // 2)) or [0]
    chunk_item = {
        "type": "video",
        "data": frames[sample_idx].clone(),
        "timestamps": [i / 2.0 for i in range(len(sample_idx))],
    }
    chunk_block = {
        "kind": "video",
        "latent_t": chunk_video.shape[2],
        "latent_h": chunk_video.shape[3],
        "latent_w": chunk_video.shape[4],
        "ref_audio_t": 0,
        "latent": chunk_video,
        "audio_latent": None,
    }
    return chunk_item, chunk_block


def encode_chunk(prompt, run_frames, slots, clip, vae, audio_vae, width, height, ref_image_size, images, audios, *,
                 chunk_ref=None):
    """Encode conditioning and empty AV latent for a chunk patch run (`@chunk` `<Video 1>` + shifted external refs)."""
    core = _core()
    if chunk_ref is None and slots.mode != "ref2va":
        return core.MiniMaxH3ImageToVideo.execute(clip, vae, prompt, width, height, run_frames).args
    mod_blocks = []
    if slots.refmods:
        clip, mod_blocks = refmods.prepare(clip, vae, slots.refmods)
    chunk_block = None
    if chunk_ref is not None:
        chunk_item, chunk_block = chunk_ref
        clip = _ChunkReferenceClip(clip, chunk_item)
    positive, latent = core.MiniMaxH3ReferenceToVideo.execute(
        clip,
        prompt,
        width,
        height,
        run_frames,
        ref_image_size=ref_image_size,
        vae=vae,
        audio_vae=audio_vae,
        ref_images={f"ref_image_{i}": images[name] for i, name in enumerate(slots.image_inputs, 1)} or None,
        ref_videos={f"ref_video_{i}": images[name] for i, name in enumerate(slots.video_inputs, 1)} or None,
        ref_video_audios={
            f"ref_video_audio_{i}": audios[name.replace("video", "video_audio")]
            for i, name in enumerate(slots.video_inputs, 1)
            if name.replace("video", "video_audio") in slots.video_audio_inputs
        } or None,
        ref_audios={f"ref_audio_{i}": audios[name] for i, name in enumerate(slots.audio_inputs, 1)} or None,
    ).args
    if chunk_block is not None or mod_blocks:
        updated = []
        for embedding, meta in positive:
            refs = list(meta.get("minimax_refs", []))
            if chunk_block is not None:
                refs = _insert_after_images(refs, chunk_block, key="kind")
            if mod_blocks:
                refs.extend(mod_blocks)
            updated.append([embedding, {**meta, "minimax_refs": refs}])
        positive = updated
    return positive, latent
