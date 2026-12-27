"""Full-video assembly, audio mixing, preview rendering, and background rebuild jobs."""

import time
import copy
import hashlib
import json
import os
import shutil
import tempfile
import threading

import torch

from .. import atomic_io, audio_tracks, bridges, media, store, timing
from ..sequence_auth import authorize_sequence
from .locks import (
    PREVIEW_FRAMES,
    _notify,
    _plural,
    _prune_video_files,
    sequence_lock,
    sequence_read_lock,
    sequences_root,
)

def guide_frame(frames, entry):
    """The last frame `entry` plays, from `frames`: every frame of its latent decoded at 24 fps, carried ones first."""
    if frames.shape[0] != entry["frames"]:
        raise ValueError(f"H3 Save Segment: guide_frames has {frames.shape[0]} frames, but this run's latent decodes to "
                         f"{entry['frames']}. Connect the sampler's latent decoded as is, before any interpolation.")
    played = entry.get("played")
    front = int(entry["context_frames"]) + int(entry.get("trim_start_frames") or 0)
    return frames[front + played - 1 if played is not None else entry["frames"] - 1]


def _write_video(folder, entry, images, fps, crf, waveform, sample_rate, notes, color_space="sRGB", codec="H.264",
                 run=None, check_cancel=None):
    """Writes the video of the entry's new frames, without the carried ones, its last frame, and (for continuing
    segments) the trailing decoded overlap frames right before `trim` for seamless full-video blending. `run`
    (a `run_record.Run`) puts the run's workflow in the video and its models and LoRAs in the entry."""
    context = int(entry["context_frames"])
    trim_start = int(entry.get("trim_start_frames") or 0)
    front = context + trim_start
    frames, played = entry["frames"], entry.get("played")
    trim = timing.frames_at_fps(front, fps)
    if images.shape[0] <= trim:
        raise ValueError(f"H3 Save Segment: got {images.shape[0]} images, but the first {trim} repeat the "
                         "previous segment. Connect all frames of this run.")
    expected = timing.frames_at_fps(frames - front, fps)
    raw_new_images = images[trim:]
    new_images = raw_new_images
    if new_images.shape[0] != expected:
        fix = "repeated the last frame" if new_images.shape[0] < expected else "dropped the extra frames"
        notes.append(f"{new_images.shape[0]} new images for {expected} frames: {fix}.")
        new_images = media.fit_frame_count(new_images, expected)
    last_image = images[-1]
    end_sample = None
    tail_source = raw_new_images
    if played is not None:
        expected = max(1, timing.frames_at_fps(played, fps))
        new_images = new_images[:expected]
        tail_source = raw_new_images[:expected]
        last_image = new_images[-1]
        if waveform is not None:
            end_sample = timing.sample_at_frame(front + played, sample_rate)
    entry["exit_motion"] = round(media.exit_motion_score(tail_source, fps=fps), 4)
    segment_audio = None
    if waveform is not None:
        segment_audio = (waveform[:, timing.sample_at_frame(front, sample_rate):end_sample], sample_rate)
    file = entry["stem"] + ".mp4"
    video_path = os.path.join(folder, file)
    with atomic_io.atomic_write_path(video_path, prefix=f".{entry['stem']}.", suffix=".tmp.mp4") as tmp_video:
        encoded = media.write_segment_video(tmp_video, new_images, fps, crf, segment_audio,
                                            color_space=color_space, codec=codec, metadata=run and run.metadata,
                                            check_cancel=check_cancel)
    if run is not None and run.generation is not None:
        entry["generation"] = run.generation
    overlap_record = None
    if context > 0 and trim > 0:
        overlap_count = min(trim, max(4, round(float(fps) / 24.0) * 4))
        overlap_images = images[trim - overlap_count:trim]
        if overlap_images.shape[0] > 0:
            overlap_file = entry["stem"] + store.OVERLAP_SUFFIX
            overlap_path = os.path.join(folder, overlap_file)
            try:
                with atomic_io.atomic_write_path(overlap_path, prefix=f".{entry['stem']}_overlap.", suffix=".tmp.mp4") as overlap_tmp:
                    media.write_segment_video(overlap_tmp, overlap_images, fps, min(int(crf), 10), None,
                                              color_space=color_space, codec=codec, check_cancel=check_cancel)
            except BaseException:
                if os.path.exists(video_path):
                    try:
                        os.remove(video_path)
                    except OSError:
                        pass
                raise
            overlap_record = {"file": overlap_file, "frames": int(overlap_images.shape[0]), "fps": fps,
                              "color_space": color_space, "codec": codec}
    store.save_first_frame(folder, entry, new_images[0])
    store.save_last_frame(folder, entry, last_image)
    entry["video"] = {"file": file, "fps": fps, "width": encoded[0], "height": encoded[1], "frames": expected,
                      "color_space": color_space, "codec": codec}
    if overlap_record is not None:
        entry["video"]["overlap"] = overlap_record


def _spliced_bridges(folder, manifest, segment, keys):
    """Resolve current spliced bridges after a save, preferring `segment.bridge_splicer` so post-save edits
    invalidate stale bridges and preserve pinned `source_take`/`freeze` endpoints."""
    splicer = getattr(segment, "bridge_splicer", None)
    if callable(splicer):
        return splicer(folder, manifest)
    return bridges.spliced(folder, manifest, keys) if keys else []


def _replaced(folder, manifest, record):
    """The selected candidates a Timeline record lists that still play after this save."""
    if not (record or {}).get("replace"):
        return []
    from .. import replacement_candidates
    return replacement_candidates.selected_entries(folder, manifest, record["replace"])


def _not_rebuilt(error):
    return f"Full video not rebuilt: {str(error).removeprefix('H3 Timeline: ').rstrip('.')}."


def _prev_segment_for(segments, by_box, after, timeline=None, box_indices=None):
    if after is None:
        return None
    if timeline is not None and box_indices is not None:
        from .. import timeline as rules
        after_box = (after.get("timeline") or {}).get("box")
        if after_box in box_indices:
            prev_idx = rules.previous_index(timeline, box_indices[after_box])
            if prev_idx is not None:
                found = by_box.get(timeline.boxes[prev_idx].id)
                if found is not None:
                    return found
    return next((entry for entry in segments if entry["index"] == after["index"] - 1), None)


def ordered_parts(manifest, spliced=(), replaced=(), *, timeline=None, loop_trim=False):
    """The full video's parts in order, each (entry, first frame, frames, inserts time): every saved segment, each
    inserting (`insert`/`flf2va`) bridge before the segment of its box, and each zero-time `edit` bridge or legacy
    `replaced` candidate at its box's join in place of the frames it covers on both sides. When `timeline` is provided,
    raw (unstacked) segments are sliced to their non-destructive `[trim_in : trim_out]` visible range without
    double-trimming already-sliced stacks. When `loop_trim=True`, trims 1 duplicate wrap frame from the final part so
    the loop repeats seamlessly."""
    segments = manifest["segments"]
    by_box = {(entry.get("timeline") or {}).get("box"): entry for entry in segments}
    inserting = [entry for entry in spliced if (entry.get("timeline") or {}).get("mode", "insert") != "edit"]
    editing = [entry for entry in spliced if (entry.get("timeline") or {}).get("mode") == "edit"]
    leading = {entry["box"]: entry for entry in inserting}
    all_replacing = [*editing, *replaced]
    candidates = {entry["box"]: entry for entry in all_replacing}
    box_indices = {box.id: idx for idx, box in enumerate(timeline.boxes)} if timeline is not None else {}
    cuts = {}
    for candidate in all_replacing:
        after = by_box.get(candidate["box"])
        before = _prev_segment_for(segments, by_box, after, timeline=timeline, box_indices=box_indices)
        if before is None:
            label = candidate.get("candidate") or candidate.get("box")
            raise ValueError(f"H3 Timeline: replacement {label} has no saved boxes on both sides")
        record = candidate["timeline"]
        cuts[after["index"]] = (record["right"], cuts.get(after["index"], (0, 0))[1])
        cuts[before["index"]] = (cuts.get(before["index"], (0, 0))[0], record["left"])
    parts = []
    for entry in segments:
        box_id = (entry.get("timeline") or {}).get("box")
        if box_id in leading:
            parts.append((leading[box_id], 0, store.played_frames(leading[box_id]), True))
        if box_id in candidates:
            parts.append((candidates[box_id], 0, store.played_frames(candidates[box_id]), False))
        start, end = cuts.get(entry["index"], (0, 0))
        total_played = store.played_frames(entry)
        trim_in = 0
        trim_end = total_played
        if timeline is not None and "stack" not in entry and box_id in box_indices:
            b_idx = box_indices[box_id]
            ti_list = getattr(timeline, "trim_in", None) or []
            to_list = getattr(timeline, "trim_out", None) or []
            if b_idx < len(ti_list) and ti_list[b_idx]:
                trim_in = int(ti_list[b_idx])
            if b_idx < len(to_list) and to_list[b_idx] is not None:
                trim_end = min(total_played, int(to_list[b_idx]))
        first = trim_in + start
        count = (trim_end - trim_in) - start - end
        if count < 1:
            raise ValueError(f"H3 Timeline: replacements leave no frame of segment {entry['index']}")
        parts.append((entry, first, count, False))
    if loop_trim and parts:
        last_entry, last_first, last_count, last_inserted = parts[-1]
        if last_count > 1:
            parts[-1] = (last_entry, last_first, last_count - 1, last_inserted)
        elif len(parts) > 1 and last_count == 1:
            parts.pop()
    return parts


def _entry_trim_bounds(entry, box_id, timeline=None, box_indices=None):
    """(base_in, visible_frames) for `entry` in its clip's local frame coordinates."""
    if "stack" in entry:
        return int(entry.get("trim_in") or 0), store.played_frames(entry)
    total_played = store.played_frames(entry)
    if timeline is not None and box_indices is not None and box_id in box_indices:
        b_idx = box_indices[box_id]
        ti_list = getattr(timeline, "trim_in", None) or []
        to_list = getattr(timeline, "trim_out", None) or []
        trim_in = int(ti_list[b_idx] or 0) if b_idx < len(ti_list) else 0
        trim_end = (
            min(total_played, int(to_list[b_idx]))
            if (b_idx < len(to_list) and to_list[b_idx] is not None)
            else total_played
        )
        return trim_in, max(0, trim_end - trim_in)
    return 0, total_played


def audio_parts(manifest, ordered, *, timeline=None):
    """Delivered box ownership of every assembled frame, including zero-time `edit` bridges, legacy replacement
    regions, and trimmed stacks."""
    segments = manifest["segments"]
    by_box = {(e.get("timeline") or {}).get("box"): e for e in segments}
    box_indices = {box.id: idx for idx, box in enumerate(timeline.boxes)} if timeline is not None else {}
    result = []
    for entry, first, count, inserted in ordered:
        coverage = []
        record = entry.get("timeline") or {}
        if not inserted:
            is_edit = (record.get("mode") == "edit" or bool(entry.get("candidate"))) and "left" in record and "right" in record
            if is_edit:
                after = by_box.get(entry["box"])
                before = _prev_segment_for(segments, by_box, after, timeline=timeline, box_indices=box_indices)
                before_box = (before.get("timeline") or {}).get("box")
                after_box = (after.get("timeline") or {}).get("box")
                before_base, before_vis = _entry_trim_bounds(before, before_box, timeline, box_indices)
                after_base, _ = _entry_trim_bounds(after, after_box, timeline, box_indices)
                left_n, right_n = int(record["left"]), int(record["right"])
                original = [
                    dict(box=before_box, first=before_base + before_vis - left_n, frames=left_n),
                    dict(box=after_box, first=after_base, frames=right_n),
                ]
            else:
                base_offset = int(entry.get("trim_in") or 0) if "stack" in entry else 0
                original = [dict(box=record.get("box"), first=base_offset, frames=store.played_frames(entry))]
            cursor = 0
            for span in original:
                left, right = max(first, cursor), min(first + count, cursor + span["frames"])
                if right > left:
                    coverage.append(dict(box=span["box"], first=span["first"] + left - cursor, frames=right - left))
                cursor += span["frames"]
        result.append(dict(frames=count, coverage=coverage))
    return result


def _soundtrack_audio(folder, soundtrack, parts, ordered, *, loop_wrap=False):
    """The `soundtrack` clips over `ordered`'s `audio_parts`, with each inserted bridge's own audio over the bridge: a
    bridge pushes the clips, so the box after it starts with the sound it has on the Timeline."""
    heard = []
    for part, (entry, first, count, inserted) in zip(parts, ordered):
        if inserted and entry.get("audio_sample_rate"):
            part = {**part, "own": media.entry_audio_window(entry, first, count, store.load_waveform(folder, entry),
                                                            entry["audio_sample_rate"])}
        heard.append(part)
    return audio_tracks.soundtrack_audio(soundtrack, heard, loop_wrap=loop_wrap)


def _assemble_routed_audio(folder, soundtrack, parts_for_soundtrack, ordered, *, loop_wrap=False, manifest=None,
                           timeline=None, delivery=None):
    """Assemble final audio according to `delivery['audio_routing']` (`replace`, `mix`, `generated_only`),
    returning `(final_audio, generated_audio, soundtrack_slot_audios)`."""
    spec = delivery or {}
    routing = spec.get("audio_routing", "replace")
    gen_gain = float(spec.get("generated_gain_db", 0.0) or 0.0)
    st_gain = float(spec.get("soundtrack_gain_db", 0.0) or 0.0)
    need_stems = bool(spec.get("export_stems", False))

    need_gen = need_stems or routing in ("mix", "generated_only") or not soundtrack
    need_st = bool(soundtrack) and (need_stems or routing in ("replace", "mix"))

    gen_audio = (_generated_audio(folder, ordered, loop_wrap=loop_wrap, manifest=manifest, timeline=timeline)
                 if need_gen else None)
    st_audio = None
    slot_audios = {}
    if need_st:
        parts = parts_for_soundtrack if parts_for_soundtrack is not None else audio_parts(manifest, ordered, timeline=timeline)
        st_audio = _soundtrack_audio(folder, soundtrack, parts, ordered, loop_wrap=loop_wrap)
        if need_stems:
            slot_audios = audio_tracks.soundtrack_slot_audios(soundtrack, parts, loop_wrap=loop_wrap)
    final_audio = media.mix_audio_buses(
        gen_audio,
        st_audio,
        mode=routing,
        generated_gain_db=gen_gain,
        soundtrack_gain_db=st_gain,
    )
    return final_audio, gen_audio, slot_audios


def _generated_audio(folder, parts, *, loop_wrap=False, manifest=None, timeline=None):
    """The parts' own audio, each window from its saved waveform, tick-aligned across carried seams.
    Zero-time `edit` bridges with `audio_mode == 'keep_original'` expand into the untouched original audio
    of their `before` tail and `after` head (zero Audio-VAE generational loss)."""
    items = []
    segments = (manifest or {}).get("segments") or []
    by_box = {(e.get("timeline") or {}).get("box"): e for e in segments}
    box_indices = {box.id: idx for idx, box in enumerate(timeline.boxes)} if timeline is not None else {}
    for idx, part in enumerate(parts):
        e, first, count = part[:3]
        inserted = bool(part[3]) if len(part) > 3 else False
        rec = e.get("timeline") or {}
        is_edit = (rec.get("mode") == "edit" and "left" in rec and "right" in rec)
        if is_edit and rec.get("audio_mode", "keep_original") == "keep_original":
            left_n, right_n = int(rec["left"]), int(rec["right"])
            before_entry = after_entry = None
            before_cut_first = after_base_first = 0
            if idx > 0 and "box" not in parts[idx - 1][0]:
                before_entry, b_first, b_count = parts[idx - 1][:3]
                before_cut_first = b_first + b_count
            if idx + 1 < len(parts) and "box" not in parts[idx + 1][0]:
                after_entry, a_first, _ = parts[idx + 1][:3]
                after_base_first = max(0, a_first - right_n)
            if (before_entry is None or after_entry is None) and segments:
                after_seg = after_entry or by_box.get(e["box"])
                before_seg = before_entry or _prev_segment_for(segments, by_box, after_seg, timeline=timeline, box_indices=box_indices)
                if before_entry is None and before_seg is not None:
                    before_entry = before_seg
                    b_base, b_vis = _entry_trim_bounds(before_seg, (before_seg.get("timeline") or {}).get("box"), timeline, box_indices)
                    before_cut_first = (b_vis - left_n) if "stack" in before_seg else (b_base + b_vis - left_n)
                if after_entry is None and after_seg is not None:
                    after_entry = after_seg
                    a_base, _ = _entry_trim_bounds(after_seg, (after_seg.get("timeline") or {}).get("box"), timeline, box_indices)
                    after_base_first = 0 if "stack" in after_seg else a_base
            if before_entry is not None and after_entry is not None:
                sub_spans = [(before_entry, before_cut_first, left_n), (after_entry, after_base_first, right_n)]
                cursor = 0
                for sub_e, sub_base, sub_len in sub_spans:
                    lo = max(first, cursor)
                    hi = min(first + count, cursor + sub_len)
                    if hi > lo:
                        sub_sr = sub_e.get("audio_sample_rate")
                        sub_wave = store.load_waveform(folder, sub_e) if sub_sr else None
                        items.append((sub_e, sub_base + lo - cursor, hi - lo, store.played_frames(sub_e), sub_wave, sub_sr, False, False))
                    cursor += sub_len
                continue
        sr = e.get("audio_sample_rate")
        wave = store.load_waveform(folder, e) if sr else None
        break_seam = bool(inserted or is_edit)
        items.append((e, first, count, store.played_frames(e), wave, sr, break_seam))
    return media.assemble_entry_audio(items, loop_wrap=loop_wrap)


def _video_windows(folder, parts):
    return [(os.path.join(folder, e["video"]["file"]), *media.window_at_fps(first, count, e["video"].get("fps")))
            for e, first, count, *_ in parts]


def _video_seams(folder, parts):
    """Per-part incoming continuation seam descriptor aligned with `parts`, or None where no overlap blend applies."""
    seams = [None] * len(parts)
    for idx in range(1, len(parts)):
        prev_entry, prev_first, prev_count, prev_inserted = parts[idx - 1]
        entry, first, _, inserted = parts[idx]
        if inserted or prev_inserted or first != 0:
            continue
        if int(entry.get("context_frames") or 0) <= 0:
            continue
        if prev_first + prev_count != store.played_frames(prev_entry):
            continue
        if not store.has_overlap_video(folder, entry):
            continue
        overlap_meta = (entry.get("video") or {}).get("overlap") or {}
        seams[idx] = {
            "overlap": store.overlap_video_path(folder, entry),
            "fps": overlap_meta.get("fps") or (entry.get("video") or {}).get("fps") or 24.0,
            "color_space": overlap_meta.get("color_space") or (entry.get("video") or {}).get("color_space") or "sRGB",
        }
    return seams


def write_previews(folder, manifest, candidate, crf, spliced=(), soundtrack=()):
    """Writes the candidate between up to PREVIEW_FRAMES of the footage on each side (`{stem}_preview.mp4`) and the
    same moments as they play without it (`{stem}_original.mp4`), both with the same soundtrack, and records them in
    the candidate's entry as `preview`. Returns why they weren't written, or ""."""
    try:
        ordered = ordered_parts(manifest, spliced, [candidate])
    except ValueError as error:
        return f"No preview: {str(error).removeprefix('H3 Timeline: ')}."
    at = next(i for i, part in enumerate(ordered) if part[0] is candidate)
    (before, before_first, before_count, _), (after, after_first, after_count, _) = ordered[at - 1], ordered[at + 1]
    if not before.get("video") or not after.get("video"):
        return "No preview: a box beside it has no saved frames."
    lead, tail = min(PREVIEW_FRAMES, before_count), min(PREVIEW_FRAMES, after_count)
    record, played = candidate["timeline"], store.played_frames(candidate)
    start = before_first + before_count - lead
    versions = {"preview": [(before, start, lead), (candidate, 0, played), (after, after_first, tail)],
                "original": [(before, start, lead + record["left"]),
                             (after, after_first - record["right"], record["right"] + tail)]}
    heard = None
    if soundtrack:
        try:
            waveform, rate = _soundtrack_audio(folder, soundtrack, audio_parts(manifest, ordered), ordered)
        except ValueError as error:
            return f"No preview: {str(error).removeprefix('H3 Timeline: ').rstrip('.')}."
        offset = sum(count for _, _, count, _ in ordered[:at - 1]) + before_count - lead
        heard = (waveform[:, timing.sample_at_frame(offset, rate):
                          timing.sample_at_frame(offset + lead + played + tail, rate)], rate)
    files = {}
    for kind, windows in versions.items():
        file = f"{candidate['stem']}_{kind}.mp4"
        written, note = media.build_full_video(os.path.join(folder, file), _video_windows(folder, windows),
                                               heard if soundtrack else _generated_audio(folder, windows), crf)
        if written is None:
            return f"No preview: {note}"
        files[kind] = file
    candidate["preview"] = {"file": files["preview"], "original": files["original"], "frames": lead + played + tail,
                            "region": [lead, lead + played], "fps": candidate["video"]["fps"]}
    return ""


def rebuild_full_video(folder, name, manifest, crf, spliced=(), soundtrack=(), *, managed_owner=None, replaced=(),
                       background=False, kind="full", restack=None, blend_seams=None, preset=None, loop_trim=False,
                       timeline=None, delivery=None, check_cancel=None):
    """Joins the saved segments, each `spliced` bridge before the segment of its box and each `replaced` candidate in
    place of the frames it covers. With `soundtrack` clips (`audio_tracks.marked`), it routes audio according to
    `delivery['audio_routing']` (`replace`, `mix`, or `generated_only`).
    `manifest["segments"]` are the segments joined, in order (a Timeline passes the segments of its boxes only).
    The segments are read and checked under SEQUENCE_LOCK, then encoded without it (unless the caller holds it), so
    status requests never wait for an encode. With `background`, the encode runs on its own thread and this returns at
    once; `full_video_state(folder)` says whether it is still building. The result is recorded only when the saved
    segments are still the ones it joined.
    `kind` "full" builds the seam-blended master (`_full.mp4`), "draft" builds a fast packet-copy/veryfast draft
    (`_draft.mp4`, promoted directly to master when zero seams exist and packet-copy succeeds), and "preview" joins
    the first boxes rendered so far (`_sofar.mp4`) without seam blending.
    `restack` (stacks.restacker) puts each stacked clip's stack in its segment's place, building it when missing."""
    spec = delivery or media.resolve_delivery_spec(None, default_crf=crf, check_available=False)
    effective_crf = spec["crf"] if spec.get("crf") is not None else crf
    if blend_seams is None:
        blend_seams = (kind == "full")
    if preset is None:
        preset = "medium" if kind == "full" else "veryfast"
    effective_loop_trim = bool(loop_trim) and kind in ("full", "draft")
    from ..sequence_auth import authorize_sequence
    authorize_sequence(name, managed_owner, "full_video")
    if restack is not None:
        manifest = restack(folder, manifest, effective_crf)
    if manifest.get('_track_timeline') is not None:
        from .. import track_output
        mode = 'full' if kind in ('full', 'draft') else 'so_far'
        quality = 'master' if kind == 'full' else 'draft'
        record, building, note = track_output.ensure(
            folder, name, manifest['_track_timeline'], manifest, effective_crf, mode, quality=quality,
            active_bridges={e['box'] for e in spliced} if spliced is not None else None,
            delivery=spec,
        )
        return BUILDING if building else (f"Full video: {record['file']}" if record else note)
    with sequence_lock(folder):
        if kind == "draft" and spec.get("is_default_mp4", True):
            try:
                sources = audio_tracks.soundtrack_sources(soundtrack)
            except ValueError:
                sources = ()
            existing_master = store.current_full_video(folder, manifest, [*spliced, *replaced], sources,
                                                       key="full_video", blend_seams=True,
                                                       loop_trim=effective_loop_trim)
            if existing_master is not None:
                return f"Full video: {os.path.join(folder, existing_master['file'])}."
        if background:
            plan, note = _plan_full_video(folder, name, manifest, effective_crf, spliced, soundtrack, replaced,
                                          defer_audio=True, blend_seams=blend_seams, preset=preset,
                                          loop_trim=effective_loop_trim, timeline=timeline, delivery=spec)
        else:
            plan, note = _plan_full_video(folder, name, manifest, effective_crf, spliced, soundtrack, replaced,
                                          blend_seams=blend_seams, preset=preset,
                                          loop_trim=effective_loop_trim, timeline=timeline, delivery=spec)
        if plan is not None:
            plan["kind"] = kind if spec.get("is_default_mp4", True) else "delivery"
            plan["restack"] = restack
            if not background and check_cancel is not None:
                plan["check_cancel"] = check_cancel
        if plan is None:
            return note
        if background:
            return _start_full_video(plan)
    return _finish_full_video(plan)


_BUILDS = {}


_BUILDS_LOCK = threading.Lock()


BUILDING = "The full video is being built in the background."


VIDEO_KINDS = {
    "full": ("full_video", "_full.mp4"),
    "draft": ("draft_video", "_draft.mp4"),
    "preview": ("preview_video", "_sofar.mp4"),
    "delivery": ("delivery_video", "_delivery.mp4"),
}


def full_video_state(folder, kind="full"):
    """{"building": bool, "fingerprint": the sources being built or last failed, "error": why the last build failed
    or None} for sequence `folder`'s video of `kind`."""
    with _BUILDS_LOCK:
        build = _BUILDS.get((os.path.normcase(folder), kind)) or {}
        thread = build.get("thread")
        return {"building": bool(thread and thread.is_alive()), "fingerprint": build.get("fingerprint"),
                "error": build.get("error")}


def wait_full_video(folder, timeout=None):
    """Waits for the background builds of `folder`, if any (tests and shutdown)."""
    deadline = None if timeout is None else time.monotonic() + timeout
    norm = os.path.normcase(folder)
    from .. import partial_video, track_output
    while True:
        with _BUILDS_LOCK:
            threads = [(_BUILDS.get((norm, kind)) or {}).get("thread") for kind in VIDEO_KINDS]
        with partial_video._LOCK:
            threads.append((partial_video._JOBS.get(norm) or {}).get("thread"))
        with track_output._LOCK:
            threads.extend(job.get('thread') for key, job in track_output._JOBS.items() if key[0] == norm)
        alive = [thread for thread in threads if thread is not None and thread.is_alive()]
        if not alive:
            return
        for thread in alive:
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            thread.join(remaining)
            if deadline is not None and time.monotonic() >= deadline:
                return


def _start_full_video(plan):
    key = (os.path.normcase(plan["folder"]), plan.get("kind", "full"))
    with _BUILDS_LOCK:
        build = _BUILDS.get(key) or {}
        thread = build.get("thread")
        if thread is not None and thread.is_alive():
            return BUILDING
        if build.get("error") and build.get("fingerprint") == plan["fingerprint"]:
            return build["error"]  # the same segments failed already; a change to them tries again

        def run():
            try:
                note = _finish_full_video(plan)
                error = None if note.startswith("Full video:") else note
            except Exception as failure:  # an encode error must not kill ComfyUI's server thread
                error = f"Full video could not be saved: {failure}"
            with _BUILDS_LOCK:
                _BUILDS[key] = {"fingerprint": plan["fingerprint"], "thread": None, "error": error}
            _notify(plan["name"])

        thread = threading.Thread(target=run, name=f"h3c-{plan.get('kind', 'full')}-video-{plan['name']}", daemon=True)
        _BUILDS[key] = {"fingerprint": plan["fingerprint"], "thread": thread, "error": None}
        thread.start()
    return BUILDING


def _plan_full_video(folder, name, manifest, crf, spliced, soundtrack, replaced, *, defer_audio=False,
                     blend_seams=True, preset="medium", loop_trim=False, timeline=None, delivery=None):
    """(what to encode, None), or (None, why the full video can't be built). Holds no files open."""
    spec = delivery or media.resolve_delivery_spec(None, default_crf=crf, check_available=False)
    dkey = media.delivery_fingerprint_key(spec)
    segments = manifest["segments"]
    if not segments:
        return None, "Full video not rebuilt: no segments are saved."
    if [e["index"] for e in segments] != list(range(1, len(segments) + 1)):
        return None, "Full video not rebuilt: generate the missing earlier boxes first."
    missing = [str(e["index"]) for e in segments if not e.get("video")]
    if missing:
        return None, (f"Full video not rebuilt: {_plural(len(missing), 'segment')} {', '.join(missing)} "
                      f"{'has' if len(missing) == 1 else 'have'} no saved frames (connect images).")
    try:
        sources = audio_tracks.soundtrack_sources(soundtrack)
    except ValueError as error:
        return None, _not_rebuilt(error)
    fingerprint = store.full_video_fingerprint(folder, manifest, [*spliced, *replaced], sources,
                                               blend_seams=blend_seams, loop_trim=loop_trim, delivery_key=dkey)
    if fingerprint is None:
        return None, "Full video not rebuilt: a segment video or audio source is missing."
    master_fingerprint = (fingerprint if blend_seams
                          else store.full_video_fingerprint(folder, manifest, [*spliced, *replaced], sources,
                                                            blend_seams=True, loop_trim=loop_trim, delivery_key=dkey))
    try:
        ordered = ordered_parts(manifest, spliced, replaced, timeline=timeline, loop_trim=loop_trim)
    except ValueError as error:
        return None, _not_rebuilt(error)
    raw_seams = _video_seams(folder, ordered)
    has_active_seams = any(item is not None for item in raw_seams)
    deferred_audio = None
    gen_audio = None
    slot_audios = {}
    if defer_audio:
        audio = None
        deferred_audio = (
            list(soundtrack),
            audio_parts(manifest, ordered, timeline=timeline) if soundtrack else None,
            copy.deepcopy(ordered),
            copy.deepcopy(manifest),
            timeline,
        )
    else:
        try:
            audio, gen_audio, slot_audios = _assemble_routed_audio(
                folder,
                soundtrack,
                audio_parts(manifest, ordered, timeline=timeline) if soundtrack else None,
                ordered,
                loop_wrap=loop_trim,
                manifest=manifest,
                timeline=timeline,
                delivery=spec,
            )
        except ValueError as error:
            return None, _not_rebuilt(error)
    return {"folder": folder, "name": name, "manifest": manifest, "segments": copy.deepcopy(segments),
            "bridges": [copy.deepcopy(entry) for entry in [*spliced, *replaced]], "sources": sources,
            "fingerprint": fingerprint, "master_fingerprint": master_fingerprint,
            "blend_seams": blend_seams, "preset": preset, "has_active_seams": has_active_seams,
            "loop_trim": bool(loop_trim), "delivery": spec,
            "windows": _video_windows(folder, ordered),
            "seams": raw_seams if blend_seams else None, "audio": audio,
            "_generated_audio": gen_audio, "_slot_audios": slot_audios, "_deferred_audio": deferred_audio,
            "crf": crf, "heard": audio_tracks.named(soundtrack) if soundtrack else ""}, ""


def _finish_full_video(plan):
    folder, name = plan["folder"], plan["name"]
    kind = plan.get("kind", "full")
    spec = plan.get("delivery") or media.resolve_delivery_spec(None, default_crf=plan["crf"], check_available=False)
    dkey = media.delivery_fingerprint_key(spec)
    key, base_suffix = VIDEO_KINDS[kind]
    ext = spec.get("extension", ".mp4")
    if kind == "delivery":
        profile_tag = spec.get("profile") or spec.get("video_codec", "custom").lower().replace(" ", "_")
        suffix = f"_{profile_tag}_{plan['fingerprint'][:8]}{ext}"
    else:
        suffix = base_suffix
    loop_trim = bool(plan.get("loop_trim", False))
    audio = plan["audio"]
    gen_audio = plan.get("_generated_audio")
    slot_audios = plan.get("_slot_audios") or {}
    deferred = plan.get("_deferred_audio")
    if audio is None and deferred is not None:
        soundtrack, parts_for_soundtrack, ordered = deferred[:3]
        deferred_manifest = deferred[3] if len(deferred) > 3 else plan.get("manifest")
        deferred_timeline = deferred[4] if len(deferred) > 4 else None
        try:
            audio, gen_audio, slot_audios = _assemble_routed_audio(
                folder,
                soundtrack,
                parts_for_soundtrack,
                ordered,
                loop_wrap=loop_trim,
                manifest=deferred_manifest,
                timeline=deferred_timeline,
                delivery=spec,
            )
        except ValueError as error:
            return _not_rebuilt(error)
    stems = []
    if spec.get("export_stems"):
        stems = media.export_audio_stems(
            folder,
            f"{name}_{plan['fingerprint'][:8]}",
            generated=gen_audio,
            soundtrack_slots=slot_audios,
            mixed=audio,
            stem_format=spec.get("stem_format", "wav"),
        )
    temporary = os.path.join(folder, f"{name}{suffix.removesuffix(ext)}.{threading.get_ident()}.tmp{ext}")
    seams = plan.get("seams")
    report = {}
    kwargs = {
        "temporary": temporary,
        "preset": plan.get("preset", "medium"),
        "report": report,
        "codec": spec.get("video_codec") if not spec.get("is_default_mp4", True) else None,
        "container_format": spec.get("container"),
        "video_bitrate": spec.get("video_bitrate"),
        "audio_format": spec.get("audio_format", "aac"),
        "audio_bitrate": spec.get("audio_bitrate"),
    }
    if seams and any(item is not None for item in seams):
        kwargs["seams"] = seams
    if plan.get("check_cancel") is not None:
        kwargs["check_cancel"] = plan["check_cancel"]
    written, note = media.build_full_video(os.path.join(folder, f"{name}{suffix}"), plan["windows"], audio,
                                           plan["crf"], **kwargs)
    if written is None:
        return note
    promoted = (kind == "draft" and spec.get("is_default_mp4", True) and report.get("copy") is True
                and not plan.get("has_active_seams") and plan.get("master_fingerprint") is not None)
    expected_fp = plan["master_fingerprint"] if promoted else plan["fingerprint"]
    verify_blend = True if promoted else plan.get("blend_seams", kind == "full")
    target_key, target_suffix = VIDEO_KINDS["full"] if promoted else (key, suffix)
    discarded_written = False
    record = None
    with sequence_lock(folder):
        latest = store.load_manifest(folder)
        restack = plan.get("restack")
        view = restack(folder, latest, plan["crf"], make=False) if restack is not None else latest
        joined = [entry for entry in view["segments"] if 1 <= entry["index"] <= len(plan["segments"])]
        if (joined != plan["segments"] or store.full_video_fingerprint(
                folder, {**view, "segments": joined}, plan["bridges"], plan["sources"],
                blend_seams=verify_blend, loop_trim=loop_trim, delivery_key=dkey) != expected_fp):
            discarded_written = True
        elif kind == "draft" and store.current_full_video(
                folder, {**view, "segments": joined}, plan["bridges"], plan["sources"],
                key="full_video", blend_seams=True, loop_trim=loop_trim) is not None:
            discarded_written = True
            existing = latest["full_video"]["file"]
            try:
                os.remove(written)
            except OSError:
                pass
            return f"Full video: {os.path.join(folder, existing)}."
        else:
            if promoted:
                written, replace_note = media._replace(written, os.path.join(folder, f"{name}{target_suffix}"))
                if replace_note:
                    note = (note + " " + replace_note).strip()
            key, suffix = target_key, target_suffix
            record = {"file": os.path.basename(written), "sources": expected_fp}
            if key == "preview_video":
                record["boxes"] = len(plan["segments"])
            if not spec.get("is_default_mp4", True):
                record["delivery"] = {k: v for k, v in spec.items() if k != "is_default_mp4"}
            if stems:
                record["stems"] = [{k: v for k, v in s.items() if k != "path"} for s in stems]
            latest[key] = record
            if key == "full_video":
                latest.pop("draft_video", None)
                plan["manifest"].pop("draft_video", None)
            store.write_manifest(folder, latest)
            plan["manifest"][key] = record
    if discarded_written:
        try:
            os.remove(written)
        except OSError:
            pass
        return "Full video not recorded: the saved boxes changed while it was built; it is built again from them."
    if kind != "delivery":
        _prune_video_files(folder, name, suffix, keep_file=record["file"])
    if key == "full_video":
        _prune_video_files(folder, name, VIDEO_KINDS["draft"][1], keep_file=None)
    heard = f", with the soundtrack from {plan['heard']}" if plan["heard"] else ""
    return f"Full video: {written}{heard}." + (f" {note}" if note else "")

