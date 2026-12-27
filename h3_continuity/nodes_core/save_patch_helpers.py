"""Patch, audio-only patch, flatten, and replacement save helpers for H3C_SaveSegment."""

import datetime
import copy
import json
import os
import shutil
import tempfile

import torch
from comfy_api.latest import io, ui

from .. import audio_tracks, bridges, latents, media, run_record, store, timing
from ..interrupt import check_interrupted
from ..sequence_auth import authorize_sequence, sequence_owner
from .locks import (
    UNSAVED,
    _frame_to_token,
    _notify,
    decode_raw_audio_latent,
    patch_stem,
    sequence_lock,
    unique_created,
)
from .assembly import (
    _replaced,
    _spliced_bridges,
    _write_video,
    rebuild_full_video,
    write_previews,
)

def save_patch(cls, folder, manifest, segment, latent, images, audio, fps, crf=16,
               description="", color_space="sRGB", codec="H.264", notes=None):
    """Saves a clip patch run under `patch@<id>`, archiving any previous take, recording `base_take` in
    `manifest['patches']`, and respecting `defer_full_video`."""
    sequence, record = segment.sequence, (segment.timeline or {})
    notes = list(notes) if notes is not None else []
    from ..sequence_auth import authorize_sequence, sequence_owner
    video, audio_latent = latents.split_h3_latent(latent, "H3 Save Segment")
    video, audio_latent = video[:1], audio_latent[:1]
    frames = timing.frames_for_tokens(video.shape[2])
    waveform = sample_rate = None
    if audio is not None:
        if isinstance(audio, dict):
            waveform, sample_rate = audio["waveform"][0, :2].float().cpu(), int(audio["sample_rate"])
        elif isinstance(audio, tuple) and len(audio) == 2:
            w = audio[0].float().cpu()
            if w.ndim == 1:
                w = w.unsqueeze(0)
            waveform = w[0, :2] if w.ndim == 3 else w[:2]
            sample_rate = int(audio[1])
    patch_id = record["patch"]
    keys = record.get("splice", {})
    with sequence_lock(folder):
        authorize_sequence(sequence.name, sequence_owner(cls), "save_segment")
        os.makedirs(folder, exist_ok=True)
        if manifest is None:
            manifest = store.load_manifest(folder)
        now, created = unique_created(folder, manifest)
        earlier = next((item for item in manifest.get("patches", []) if item.get("patch") == patch_id), None)

        if record.get("audio_only") or segment.get("audio_only"):
            entry = cls._save_audio_only_patch(
                folder,
                manifest,
                segment,
                record,
                patch_id,
                audio_latent,
                waveform,
                sample_rate,
                description,
                now,
                created,
                earlier,
                video_latent=video,
            )
        else:
            for key in ("full_video", "draft_video", "preview_video", "partial_video"):
                manifest.pop(key, None)
            if segment.box_order is not None:
                store.align(manifest, segment.box_order)
            if earlier is not None:
                relative = store.move_take(folder, earlier["stem"], now)
                manifest.setdefault("takes", []).append(
                    {"patch": patch_id, "archived": created, "folder": relative}
                )
                manifest["patches"] = [other for other in manifest.get("patches", []) if other is not earlier]

            base_take = record.get("base_take") or segment.get("base_take")
            if base_take is None and record.get("box"):
                base_seg = next(
                    (e for e in manifest.get("segments", []) if store.box_of(e) == record.get("box")),
                    None,
                )
                if base_seg is not None:
                    base_take = base_seg.get("created")

            patch_window = record.get("patch_window") or segment.get("patch_window")
            save_video, save_audio = video, audio_latent
            entry_context = segment.context_frames
            entry_origin = 0
            latent_is_full_clip = False
            if isinstance(patch_window, dict) and not patch_window.get("is_full_clip", True):
                out_start_l = int(patch_window.get("output_start_l") or 0)
                base_ctx = int(patch_window.get("context_frames") or 0)
                entry_context = max(0, base_ctx - out_start_l)
                entry_origin = max(0, out_start_l - base_ctx)
                # Splice edited tokens into base full latent when available and grid-aligned.
                edit_start_l = patch_window.get("edit_start_l")
                edit_end_l = patch_window.get("edit_end_l")
                if (edit_start_l is not None and edit_end_l is not None and out_start_l % timing.GRID_STEP == 0
                        and base_take):
                    from .. import stacks_helpers as stacks
                    base_found = stacks._find_take_by_created(folder, manifest, base_take)
                    if base_found is not None and store.has_segment_latents(*base_found):
                        base_v, base_a = store.load_segment_latents(*base_found)
                        if base_v.shape[3:] == video.shape[3:]:
                            spliced_v = base_v[:1].clone()
                            spliced_a = base_a[:1].clone()
                            t_off = _frame_to_token(out_start_l)
                            t0 = _frame_to_token(int(edit_start_l))
                            total_base_frames = timing.frames_for_tokens(spliced_v.shape[2])
                            t1 = (spliced_v.shape[2] if int(edit_end_l) >= total_base_frames
                                  else _frame_to_token(int(edit_end_l)))
                            rel0, rel1 = t0 - t_off, t1 - t_off
                            if 0 <= rel0 < rel1 <= video.shape[2] and t1 <= spliced_v.shape[2]:
                                spliced_v[:, :, t0:t1] = video[:, :, rel0:rel1].to(device=spliced_v.device, dtype=spliced_v.dtype)
                                a_off = timing.ticks_for_frames(out_start_l)
                                a0 = timing.ticks_for_frames(int(edit_start_l))
                                a1 = min(spliced_a.shape[-1], timing.ticks_for_frames(int(edit_end_l)))
                                ra0, ra1 = a0 - a_off, a1 - a_off
                                if 0 <= ra0 < ra1 <= audio_latent.shape[-1]:
                                    spliced_a[..., a0:a1] = audio_latent[..., ra0:ra1].to(
                                        device=spliced_a.device, dtype=spliced_a.dtype
                                    )
                                save_video, save_audio = spliced_v, spliced_a
                                latent_is_full_clip = True

            width, height = latents.pixel_size(video)
            entry = {
                "patch": patch_id,
                "box": record.get("box"),
                "stem": patch_stem(patch_id),
                "frames": frames,
                "context_frames": entry_context,
                "base_take": base_take,
                "latent_width": width,
                "latent_height": height,
                "video": None,
                "audio_sample_rate": sample_rate,
                "description": description or segment.description or "",
                "created": created,
                "timeline": {key: value for key, value in record.items() if key not in UNSAVED},
            }
            if patch_window is not None:
                entry["patch_window"] = copy.deepcopy(patch_window)
            if entry_origin:
                entry["patch_origin_frame"] = entry_origin
            if latent_is_full_clip:
                entry["latent_is_full_clip"] = True
            if "played" in record:
                entry["played"] = record["played"]
            base_played = record.get("base_played")
            if base_played is None and isinstance(segment.patch_meta, dict):
                base_played = segment.patch_meta.get("base_played")
            is_full_window = not isinstance(patch_window, dict) or patch_window.get("is_full_clip", True)
            if base_played is not None and is_full_window and int(base_played) > 0:
                entry["played"] = int(base_played)
            if images is not None:
                _write_video(folder, entry, images, fps, crf, waveform, sample_rate, notes, color_space, codec,
                             run_record.of(cls, segment), check_cancel=check_interrupted)
            store.save_segment(folder, entry, save_video, save_audio, waveform)

        manifest.setdefault("patches", []).append(entry)
        store.write_manifest(folder, manifest)

        played = store.played_frames(entry)
        info = (f"Saved patch {patch_id} of clip {sequence.index} of '{sequence.name}': {played} frames "
                f"({timing.seconds(played):.2f} s).")
        if earlier is not None:
            info += " Moved its earlier take to takes/."
        if segment.timeline_complete and not segment.get("defer_full_video"):
            info += " " + (record['export_error'] if record.get('export_error') else
                           rebuild_full_video(folder, sequence.name, manifest if segment.box_order is None else
                                              {**manifest, "segments": store.placed(manifest, len(segment.box_order))},
                                              crf, _spliced_bridges(folder, manifest, segment, keys),
                                              record.get("soundtrack", ()), managed_owner=sequence_owner(cls),
                                              replaced=_replaced(folder, manifest, record), background=True,
                                              restack=segment.restack, loop_trim=bool(record.get("loop_trim"))))
        if notes:
            info += " " + " ".join(notes)
    _notify(sequence.name)
    return io.NodeOutput(info, ui=ui.PreviewText(info))


def _save_audio_only_patch(
    cls,
    folder,
    manifest,
    segment,
    record,
    patch_id,
    audio_latent,
    waveform,
    sample_rate,
    description,
    now,
    created,
    earlier,
    *,
    video_latent=None,
):
    """Arm D audio-only patch save: splice regenerated 40 Hz audio ticks into the base clip's full latent
    (or save windowed latents for latentless imported clips), decode via raw `audio_vae` (or lazy workflow
    `audio` fallback), splice strictly `[in_frame, out_frame)` with 20 ms cosine crossfades into the base
    waveform (or zeros for silent imported clips), and stream-copy base video packets with zero re-encode."""
    from .. import patches as patches_mod, stacks_helpers as stacks

    base_take = record.get("base_take") or segment.get("base_take")
    base_found = None
    if base_take:
        base_found = stacks._find_take_by_created(folder, manifest, base_take)
    else:
        seq_base = getattr(segment.sequence, "base", None)
        if isinstance(seq_base, dict) and seq_base.get("created"):
            base_found = stacks._find_take_by_created(folder, manifest, seq_base["created"])
        if base_found is None and record.get("box"):
            base_seg = next(
                (e for e in manifest.get("segments", []) if store.box_of(e) == record.get("box")),
                None,
            )
            if base_seg is not None:
                base_found = (folder, base_seg)
        if base_found is None and isinstance(seq_base, dict) and store.has_segment_media(folder, seq_base):
            base_found = (folder, seq_base)
    if base_found is None:
        raise ValueError(
            f"H3 Save Segment: base clip take {base_take!r} for audio patch {patch_id!r} could not be found"
        )
    base_dir, base_entry = base_found
    has_base_latents = store.has_segment_latents(base_dir, base_entry)
    if not has_base_latents and not store.has_segment_media(base_dir, base_entry):
        raise ValueError(
            f"H3 Save Segment: base clip take {base_entry.get('created')!r} for audio patch {patch_id!r} "
            "is missing its saved latent file"
        )
    base_take = base_entry.get("created") or base_take

    audio_window = record.get("audio_window") or segment.get("audio_window")
    audio_window = audio_window if isinstance(audio_window, dict) else {}
    in_frame = record.get("in_frame")
    out_frame = record.get("out_frame")
    if in_frame is None or out_frame is None:
        raise ValueError(f"H3 Save Segment: audio patch {patch_id!r} is missing in_frame/out_frame")
    in_frame, out_frame = int(in_frame), int(out_frame)

    base_ctx = int(base_entry.get("context_frames") or 0)
    base_played = int(store.played_frames(base_entry))
    output_start_l = int(
        record.get("output_start_l")
        if record.get("output_start_l") is not None
        else (audio_window.get("output_start_l") or 0)
    )
    in_tick = record.get("in_tick") if record.get("in_tick") is not None else audio_window.get("in_tick")
    out_tick = record.get("out_tick") if record.get("out_tick") is not None else audio_window.get("out_tick")
    rel_in_tick = (
        record.get("rel_in_tick") if record.get("rel_in_tick") is not None else audio_window.get("rel_in_tick")
    )
    rel_out_tick = (
        record.get("rel_out_tick") if record.get("rel_out_tick") is not None else audio_window.get("rel_out_tick")
    )

    if has_base_latents:
        base_video, base_audio = store.load_segment_latents(base_dir, base_entry)
        base_video, base_audio = base_video[:1], base_audio[:1]
        base_total_frames = timing.frames_for_tokens(base_video.shape[2])
        if not 0 <= in_frame < out_frame or base_ctx + out_frame > base_total_frames:
            raise ValueError(
                f"H3 Save Segment: audio patch {patch_id!r} has invalid frame range [{in_frame}, {out_frame}) "
                f"for clip length {base_total_frames - base_ctx}"
            )
        if in_tick is None or out_tick is None:
            derived = patches_mod.compute_audio_tick_window(
                rendered_frames=max(1, base_total_frames - base_ctx),
                context_frames=base_ctx,
                in_frame=in_frame,
                out_frame=out_frame,
                total_audio_ticks=int(base_audio.shape[-1]),
            )
            in_tick, out_tick = derived.in_tick, derived.out_tick
            if rel_in_tick is None:
                rel_in_tick = derived.rel_in_tick if output_start_l == derived.output_start_l else in_tick
            if rel_out_tick is None:
                rel_out_tick = derived.rel_out_tick if output_start_l == derived.output_start_l else out_tick
        else:
            in_tick, out_tick = int(in_tick), int(out_tick)
            rel_in_tick = int(in_tick if rel_in_tick is None else rel_in_tick)
            rel_out_tick = int(out_tick if rel_out_tick is None else rel_out_tick)

        if (
            not 0 <= in_tick < out_tick <= base_audio.shape[-1]
            or not 0 <= rel_in_tick < rel_out_tick <= audio_latent.shape[-1]
            or (out_tick - in_tick) != (rel_out_tick - rel_in_tick)
            or audio_latent.shape[1:3] != base_audio.shape[1:3]
        ):
            raise ValueError(
                f"H3 Save Segment: audio patch {patch_id!r} tick slice [{rel_in_tick}:{rel_out_tick}] -> "
                f"[{in_tick}:{out_tick}] is incompatible with audio latent shapes "
                f"{tuple(audio_latent.shape)} / {tuple(base_audio.shape)}"
            )

        save_video_latent = base_video
        save_audio_latent = base_audio.clone()
        save_audio_latent[..., in_tick:out_tick] = audio_latent[:1, ..., rel_in_tick:rel_out_tick].to(
            device=save_audio_latent.device, dtype=save_audio_latent.dtype
        )
        entry_frames = base_total_frames
        entry_context = base_ctx
        latent_is_full_clip = True
    else:
        run_video = (
            segment.carried_video[:1]
            if segment.carried_video is not None
            else (video_latent[:1] if video_latent is not None else None)
        )
        if run_video is None:
            raise ValueError(
                f"H3 Save Segment: audio patch {patch_id!r} on imported clip is missing video latent geometry"
            )
        is_full_clip = bool(audio_window.get("is_full_clip", False))
        base_total_frames = max(base_ctx + base_played, int(audio_window.get("output_end_l") or (base_ctx + base_played)))
        if not 0 <= in_frame < out_frame <= base_played:
            raise ValueError(
                f"H3 Save Segment: audio patch {patch_id!r} has invalid frame range [{in_frame}, {out_frame}) "
                f"for clip length {base_played}"
            )
        if in_tick is None or out_tick is None:
            derived = patches_mod.compute_audio_tick_window(
                rendered_frames=max(1, base_total_frames - base_ctx),
                context_frames=base_ctx,
                in_frame=in_frame,
                out_frame=out_frame,
                total_audio_ticks=timing.ticks_for_frames(base_total_frames),
            )
            in_tick, out_tick = derived.in_tick, derived.out_tick
            if rel_in_tick is None:
                rel_in_tick = derived.rel_in_tick if output_start_l == derived.output_start_l else in_tick
            if rel_out_tick is None:
                rel_out_tick = derived.rel_out_tick if output_start_l == derived.output_start_l else out_tick
        else:
            in_tick, out_tick = int(in_tick), int(out_tick)
            rel_in_tick = int(in_tick if rel_in_tick is None else rel_in_tick)
            rel_out_tick = int(out_tick if rel_out_tick is None else rel_out_tick)

        if (
            not 0 <= in_tick < out_tick
            or not 0 <= rel_in_tick < rel_out_tick <= audio_latent.shape[-1]
            or (out_tick - in_tick) != (rel_out_tick - rel_in_tick)
        ):
            raise ValueError(
                f"H3 Save Segment: audio patch {patch_id!r} tick slice [{rel_in_tick}:{rel_out_tick}] -> "
                f"[{in_tick}:{out_tick}] is incompatible with audio latent shape {tuple(audio_latent.shape)}"
            )

        save_video_latent = run_video
        save_audio_latent = audio_latent[:1].clone()
        entry_frames = timing.frames_for_tokens(save_video_latent.shape[2])
        entry_context = base_ctx if is_full_clip else max(0, base_ctx - output_start_l)
        latent_is_full_clip = is_full_clip

    if segment.audio_vae is not None:
        new_wave, new_sr = decode_raw_audio_latent(segment.audio_vae, audio_latent)
    elif waveform is not None and sample_rate:
        new_wave, new_sr = waveform.float().cpu(), int(sample_rate)
    else:
        raise ValueError(
            f"H3 Save Segment: audio patch {patch_id!r} requires either H3 Timeline's audio_vae "
            "or a connected lazy audio input."
        )
    if new_sr <= 0:
        raise ValueError(f"H3 Save Segment: invalid audio sample rate {new_sr!r} for audio patch {patch_id!r}")

    base_wave = store.load_waveform(base_dir, base_entry)
    base_sr = int(base_entry.get("audio_sample_rate") or 0)
    sr = base_sr if (base_wave is not None and base_sr > 0) else new_sr
    if base_wave is None:
        channels = max(1, min(2, int(new_wave.shape[0]))) if new_wave.ndim >= 2 else 1
        base_wave = torch.zeros((channels, timing.sample_at_frame(base_total_frames, sr)), dtype=torch.float32)
    else:
        base_wave = base_wave.float().cpu()
        if base_wave.ndim == 1:
            base_wave = base_wave.unsqueeze(0)

    in_s = timing.sample_at_frame(base_ctx + in_frame, sr)
    out_s = timing.sample_at_frame(base_ctx + out_frame, sr)
    if base_wave.shape[1] < out_s:
        base_wave = torch.nn.functional.pad(base_wave, (0, out_s - base_wave.shape[1]))

    aligned_new = new_wave.float().cpu()
    if aligned_new.ndim == 1:
        aligned_new = aligned_new.unsqueeze(0)
    if new_sr != sr and aligned_new.shape[0] > 0 and aligned_new.shape[1] > 0:
        import comfy.audio
        aligned_new = comfy.audio.resample(aligned_new, new_sr, sr)
    base_tick = max(0, in_tick - rel_in_tick)
    if base_tick > 0:
        pad_samples = round(base_tick * sr / timing.AUDIO_TICKS_PER_SECOND)
        aligned_new = torch.nn.functional.pad(aligned_new, (pad_samples, 0))
    elif output_start_l > 0:
        pad_samples = timing.sample_at_frame(output_start_l, sr)
        aligned_new = torch.nn.functional.pad(aligned_new, (pad_samples, 0))

    spliced_wave = media.splice_audio_range(
        base_wave,
        aligned_new,
        sr,
        in_s,
        out_s,
        crossfade_seconds=0.020,
    )
    play_s0 = timing.sample_at_frame(base_ctx, sr)
    play_s1 = timing.sample_at_frame(base_ctx + base_played, sr)
    want_played = max(0, play_s1 - play_s0)
    played_wave = spliced_wave[:, play_s0:play_s1]
    if played_wave.shape[1] < want_played:
        played_wave = torch.nn.functional.pad(played_wave, (0, want_played - played_wave.shape[1]))

    base_vid_meta = base_entry.get("video")
    base_mp4_path = (
        os.path.join(base_dir, base_vid_meta["file"])
        if isinstance(base_vid_meta, dict) and base_vid_meta.get("file")
        else None
    )
    if base_mp4_path is not None and not os.path.isfile(base_mp4_path):
        raise ValueError(f"H3 Save Segment: base clip video {base_vid_meta['file']!r} is missing")

    stem = patch_stem(patch_id)
    video_meta = None
    staged_mp4 = None
    if base_mp4_path is not None:
        base_fps = float(base_vid_meta.get("fps") or 0)
        max_packets = None
        if base_fps > 0 and base_played > 0:
            expected_packets = media.window_at_fps(0, base_played, base_fps)[1]
            if int(base_vid_meta.get("frames") or 0) > expected_packets:
                max_packets = expected_packets
        fd, staged_mp4 = tempfile.mkstemp(dir=folder, prefix=".h3c_audio_patch_", suffix=".staged.mp4")
        os.close(fd)
        try:
            video_meta = media.stream_copy_video_with_audio(
                base_mp4_path, staged_mp4, (played_wave, sr), max_frames=max_packets
            )
        except BaseException:
            if os.path.exists(staged_mp4):
                os.remove(staged_mp4)
            raise
        if isinstance(video_meta, dict):
            video_meta = {**video_meta, "file": stem + ".mp4"}

    # All validation, decoding, splicing, and stream-copy muxing succeeded; now archive prior take and persist.
    try:
        for key in ("full_video", "draft_video", "preview_video", "partial_video"):
            manifest.pop(key, None)
        if segment.box_order is not None:
            store.align(manifest, segment.box_order)
        if earlier is not None:
            relative = store.move_take(folder, earlier["stem"], now)
            manifest.setdefault("takes", []).append(
                {"patch": patch_id, "archived": created, "folder": relative}
            )
            manifest["patches"] = [other for other in manifest.get("patches", []) if other is not earlier]

        if staged_mp4 is not None:
            os.replace(staged_mp4, os.path.join(folder, stem + ".mp4"))
            staged_mp4 = None
        base_first = os.path.join(base_dir, base_entry["stem"] + "_first.png")
        dst_first = os.path.join(folder, stem + "_first.png")
        if os.path.isfile(base_first) and os.path.abspath(base_first) != os.path.abspath(dst_first):
            shutil.copy2(base_first, dst_first)
        base_last = os.path.join(base_dir, base_entry["stem"] + "_last.png")
        dst_last = os.path.join(folder, stem + "_last.png")
        if os.path.isfile(base_last) and os.path.abspath(base_last) != os.path.abspath(dst_last):
            shutil.copy2(base_last, dst_last)
    finally:
        if staged_mp4 and os.path.exists(staged_mp4):
            os.remove(staged_mp4)

    width, height = latents.pixel_size(save_video_latent)
    entry = {
        "patch": patch_id,
        "box": record.get("box") or store.box_of(base_entry),
        "stem": stem,
        "frames": entry_frames,
        "context_frames": entry_context,
        "played": base_played,
        "base_take": base_take,
        "patch_origin_frame": 0,
        "latent_is_full_clip": bool(latent_is_full_clip),
        "latent_width": width,
        "latent_height": height,
        "video": video_meta,
        "audio_sample_rate": sr,
        "description": description or segment.description or "",
        "created": created,
        "timeline": {key: value for key, value in record.items() if key not in UNSAVED},
    }
    if audio_window:
        entry["audio_window"] = copy.deepcopy(audio_window)
    store.save_segment(folder, entry, save_video_latent, save_audio_latent, spliced_wave)
    return entry


def save_flatten(cls, segment, video, audio_latent, frames, fps, crf, images, waveform, sample_rate,
                 description, notes, color_space="sRGB", codec="H.264"):
    """Saves a GPU-flattened clip as a native segment with real H3 video+audio latents, archiving the previous
    clip take and flattened patch takes to `takes/`."""
    sequence, record = segment.sequence, (segment.timeline or {})
    from ..sequence_auth import authorize_sequence, sequence_owner
    box_id = record.get("flatten") or record.get("box")
    keys = record.get("splice", {})
    with sequence_lock(sequence.folder):
        authorize_sequence(sequence.name, sequence_owner(cls), "save_segment")
        folder = sequence.folder
        os.makedirs(folder, exist_ok=True)
        manifest = store.load_manifest(folder)
        now, created = unique_created(folder, manifest)
        for key in ("full_video", "draft_video", "preview_video", "partial_video"):
            manifest.pop(key, None)
        if segment.box_order is not None:
            store.align(manifest, segment.box_order)

        # Stage waveform and video copy BEFORE archiving box_id/patches so returning base_entry never moves
        # source files out from under us or leaves manifest desynced on error.
        stack_stem = record.get("stack_stem")
        stack_video = record.get("stack_video")
        if waveform is None and stack_stem:
            stack_stub = {"stem": stack_stem}
            if store.has_segment_latents(folder, stack_stub):
                from .. import takes_index as takes
                raw_wave = store.load_waveform(folder, stack_stub)
                stack_meta = takes.read_entry(os.path.join(folder, stack_stem + ".safetensors")) or {}
                sample_rate = stack_meta.get("audio_sample_rate")
                if raw_wave is not None and sample_rate:
                    if int(stack_meta.get("context_frames") or 0) > 0:
                        s_ctx = int(stack_meta["context_frames"])
                        vis = int(record.get("played") or store.played_frames(stack_meta))
                        p0 = timing.sample_at_frame(s_ctx, int(sample_rate))
                        want = timing.sample_at_frame(vis, int(sample_rate))
                        raw_wave = raw_wave[:, p0:p0 + want]
                        if raw_wave.shape[1] < want:
                            raw_wave = torch.nn.functional.pad(raw_wave, (0, want - raw_wave.shape[1]))
                    waveform = raw_wave

        staged_mp4 = None
        staged_first_rgb = None
        staged_last_rgb = None
        if images is None and isinstance(stack_video, dict) and stack_video.get("file"):
            src_mp4 = os.path.join(folder, stack_video["file"])
            if not os.path.isfile(src_mp4):
                raise ValueError(f"H3 Save Segment: flattened stack video {stack_video['file']!r} is missing")
            fd, staged_mp4 = tempfile.mkstemp(dir=folder, prefix=".h3c_flatten_", suffix=".tmp.mp4")
            os.close(fd)
            try:
                shutil.copy2(src_mp4, staged_mp4)
                frame_total = int(stack_video.get("frames") or record.get("played") or frames)
                last_idx = max(0, frame_total - 1)
                edge_frames = media.read_frames(staged_mp4, [0, last_idx])
                staged_first_rgb = edge_frames[0]
                staged_last_rgb = edge_frames[last_idx]
            except BaseException:
                if os.path.exists(staged_mp4):
                    os.remove(staged_mp4)
                raise

        try:
            archived = store.archive_box(folder, manifest, box_id, now)
            patch_ids = set(record.get("patch_ids") or [])
            if patch_ids and manifest.get("patches"):
                kept_patches = []
                for p_entry in manifest["patches"]:
                    if p_entry.get("patch") in patch_ids:
                        rel = store.move_take(folder, p_entry["stem"], now)
                        manifest.setdefault("takes", []).append(
                            {"patch": p_entry["patch"], "archived": created, "folder": rel}
                        )
                    else:
                        kept_patches.append(p_entry)
                manifest["patches"] = kept_patches

            new_stem = store.free_stem(folder, manifest, sequence.index)
            width, height = latents.pixel_size(video)
            entry = {
                "index": sequence.index,
                "stem": new_stem,
                "frames": frames,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": width,
                "latent_height": height,
                "video": None,
                "audio_sample_rate": sample_rate,
                "description": description or segment.description or "",
                "created": created,
                "timeline": {key: value for key, value in record.items() if key not in UNSAVED},
            }
            if "played" in record and record["played"] is not None:
                entry["played"] = int(record["played"])

            if images is not None:
                _write_video(folder, entry, images, fps, crf, waveform, sample_rate, notes, color_space, codec,
                             run_record.of(cls, segment), check_cancel=check_interrupted)
            elif staged_mp4 is not None:
                dst_file = new_stem + ".mp4"
                dst_mp4 = os.path.join(folder, dst_file)
                os.replace(staged_mp4, dst_mp4)
                staged_mp4 = None
                store.save_first_frame(folder, entry, torch.from_numpy(staged_first_rgb.astype("float32") / 255.0))
                store.save_last_frame(folder, entry, torch.from_numpy(staged_last_rgb.astype("float32") / 255.0))
                entry["video"] = {**stack_video, "file": dst_file}

            store.save_segment(folder, entry, video, audio_latent, waveform)
            manifest["segments"].append(entry)
            manifest["segments"].sort(key=lambda e: e["index"])
            store.write_manifest(folder, manifest)
        finally:
            if staged_mp4 and os.path.exists(staged_mp4):
                os.remove(staged_mp4)

        played = store.played_frames(entry)
        info = (f"Flattened clip {sequence.index} of '{sequence.name}' into native segment {new_stem}: "
                f"{played} frames ({timing.seconds(played):.2f} s).")
        if archived:
            info += f" Moved earlier take to takes/."
        if segment.timeline_complete and not segment.get("defer_full_video"):
            info += " " + (record['export_error'] if record.get('export_error') else
                           rebuild_full_video(folder, sequence.name, manifest if segment.box_order is None else
                                              {**manifest, "segments": store.placed(manifest, len(segment.box_order))},
                                              crf, _spliced_bridges(folder, manifest, segment, keys),
                                              record.get("soundtrack", ()), managed_owner=sequence_owner(cls),
                                              replaced=_replaced(folder, manifest, record), background=True,
                                              restack=segment.restack, loop_trim=bool(record.get("loop_trim"))))
        if notes:
            info += " " + " ".join(notes)
    _notify(sequence.name)
    return io.NodeOutput(info, ui=ui.PreviewText(info))


def save_replacement(cls, segment, video, audio_latent, frames, fps, crf, images, waveform, sample_rate,
                     description, notes, color_space="sRGB", codec="H.264"):
    """Saves a replacement candidate beside the earlier ones; nothing is moved and nothing is selected."""
    from .. import replacement_candidates
    sequence, record = segment.sequence, segment.timeline
    from ..sequence_auth import authorize_sequence, sequence_owner
    with sequence_lock(sequence.folder):
        authorize_sequence(sequence.name, sequence_owner(cls), "save_segment")
        now = datetime.datetime.now()
        folder = sequence.folder
        os.makedirs(folder, exist_ok=True)
        manifest = store.load_manifest(folder)
        box = record["replacement"]
        taken = {entry.get("candidate") for entry in replacement_candidates.entries(manifest, box)}
        salt, candidate = 0, None
        while candidate is None or candidate in taken:
            candidate = replacement_candidates.candidate_id(box, f"{now.isoformat()}#{salt}", record["seed"],
                                                            record["region"])
            salt += 1
        width, height = latents.pixel_size(video)
        entry = {
            "box": box, "candidate": candidate, "stem": replacement_candidates.stem(box, candidate),
            "frames": frames, "context_frames": segment.context_frames, "carried_audio": segment.carried_ticks > 0,
            "latent_width": width, "latent_height": height, "video": None, "audio_sample_rate": sample_rate,
            "description": description or segment.description or "", "created": now.isoformat(timespec="seconds"),
            "timeline": {**{key: value for key, value in record.items() if key not in UNSAVED},
                         "candidate": candidate},
            "played": record["played"],
        }
        if segment.carried_audio_start:
            entry['audio_pin'] = {'start_tick': segment.carried_audio_start, 'ticks': segment.carried_ticks}
        if getattr(segment, "audio_continuation", "freeze") != "freeze" and segment.carried_ticks > 0:
            entry['audio_continuation'] = segment.audio_continuation
        if images is not None:
            _write_video(folder, entry, images, fps, crf, waveform, sample_rate, notes, color_space, codec,
                         run_record.of(cls, segment), check_cancel=check_interrupted)
            from .. import color
            if (abs(float(fps) - 24.0) <= 1e-3 and images.shape[0] >= entry["frames"]
                    and images.shape[1] == height and images.shape[2] == width
                    and color_space not in color.HDR_SPACES):
                store.save_memory_frames(folder, entry, images)
        store.save_segment(folder, entry, video, audio_latent, waveform)
        if images is not None:
            try:
                note = write_previews(folder, manifest, entry, crf,
                                      bridges.spliced(folder, manifest, record["splice"]) if record.get("splice") else [],
                                      record.get("soundtrack", ()))
            except (OSError, ValueError, RuntimeError) as error:
                note = f"No preview: {error}"
            if note:
                notes.append(note)
        replacement_candidates.add(manifest, entry)
        store.write_manifest(folder, manifest)
        info = (f"Saved replacement candidate {candidate} before box {sequence.index} of '{sequence.name}': "
                f"{entry['played']} frames ({timing.seconds(entry['played']):.2f} s) in place of the same number. "
                "Select it in the Studio to play it in the full video.")
        if images is None:
            info += " No images were connected, so it has no video to review or play."
        if notes:
            info += " " + " ".join(notes)
    _notify(sequence.name)
    return io.NodeOutput(info, ui=ui.PreviewText(info))

