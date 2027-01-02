"""Partial video for `video_slices`: the boxes rendered so far at the Timeline's full length, with the split video's own
frames and sound in place of the others. The source reaches H3 Timeline only as a frame batch while the graph runs, so
the node saves it into the sequence folder at render size, and explicit video builds produce the partial video from it."""

import copy
import hashlib
import json
import os
import tempfile
import threading

from safetensors import safe_open
from safetensors.torch import save_file

from . import atomic_io, audio_tracks, cut_transitions, delivery, media, sequence_mastering, stacks, store, timing
from . import timeline as rules
from .nodes import _kept_manifest_videos, _notify, _prune_video_files, sequence_lock

SOURCE_CRF = 18
NO_FRAMES = "Partial video skipped: a rendered clip's video or audio file is missing."
_LOCK = threading.RLock()
_JOBS = {}


def _sound_slot(slot):
    return slot.replace("video", "video_audio")


def keep_source(folder, name, slot, images, audios, width, height, digest):
    """Saves `slot`'s whole frame batch as `{name}_source.mp4`, scaled to width x height at 24 fps, and its
    same-numbered soundtrack as `{name}_source.safetensors`, unless the manifest's source already holds the same media
    at that size. `digest(slot)` hashes an input the way the boxes' media hashes do. Returns True when it wrote them."""
    sound = _sound_slot(slot)
    heard = sound in audios
    fingerprint = hashlib.sha1(json.dumps([slot, digest(slot), digest(sound) if heard else None, width, height])
                               .encode("utf-8")).hexdigest()
    with sequence_lock(folder):
        record = store.load_manifest(folder).get("source") or {}
    if record.get("fingerprint") == fingerprint and os.path.isfile(os.path.join(folder, record.get("file", ""))):
        return False
    os.makedirs(folder, exist_ok=True)
    frames = images[slot]
    video_dst = os.path.join(folder, f"{name}_source.mp4")
    audio_file = f"{name}_source.safetensors"
    audio_dst = os.path.join(folder, audio_file)
    video_tmp = None
    audio_tmp = None
    try:
        fd, video_tmp = tempfile.mkstemp(dir=folder, prefix=f".{name}_source.", suffix=".tmp.mp4")
        os.close(fd)
        media.write_segment_video(video_tmp, frames, timing.FPS, SOURCE_CRF, size=(width, height))
        atomic_io.fsync_path(video_tmp)
        if heard:
            waveform = audios[sound]["waveform"][0, :2].float().cpu().contiguous()
            fd, audio_tmp = tempfile.mkstemp(dir=folder, prefix=f".{name}_source.", suffix=".tmp.safetensors")
            os.close(fd)
            save_file({"waveform": waveform}, audio_tmp,
                      metadata={"sample_rate": str(int(audios[sound]["sample_rate"]))})
            atomic_io.fsync_path(audio_tmp)
        with sequence_lock(folder):
            written, _ = media._replace(video_tmp, video_dst)
            video_tmp = None
            if heard:
                atomic_io.replace_with_retry(audio_tmp, audio_dst)
                audio_tmp = None
            manifest = store.load_manifest(folder)
            manifest["source"] = {"file": os.path.basename(written), "audio": audio_file if heard else None, "slot": slot,
                                  "frames": int(frames.shape[0]), "width": width, "height": height,
                                  "fingerprint": fingerprint}
            store.write_manifest(folder, manifest)
    finally:
        atomic_io._remove_quiet(video_tmp)
        atomic_io._remove_quiet(audio_tmp)
    return True


def _source_audio(folder, source):
    if not source.get("audio"):
        return None
    with safe_open(os.path.join(folder, source["audio"]), framework="pt") as f:
        return f.get_tensor("waveform"), int(f.metadata()["sample_rate"])


def _stamp(folder, filename):
    try:
        stat = os.stat(os.path.join(folder, filename))
    except FileNotFoundError:
        return None
    return [filename, stat.st_mtime_ns, stat.st_size]


def parts(parsed, manifest, done):
    """Each box in Timeline order as (saved entry, first frame, frames): its saved segment from its first frame when
    the box is in `done` and has saved frames, else (None, the box's first frame in the Timeline, its frames)."""
    by_index = {entry["index"]: entry for entry in manifest["segments"]}
    found, position = [], 0
    for index in range(len(parsed.boxes)):
        count = rules.visible_frames(parsed, index)
        entry = by_index.get(index + 1)
        if index in done and entry is not None and entry.get("video"):
            found.append((entry, stacks.head_handle_frames(entry), store.played_frames(entry)))
        else:
            found.append((None, position, count))
        position += count
    return found


def _prepare(folder, parsed, manifest, done, soundtrack, *, blend_seams=True):
    """Returns `(found, source, rendered_count, fingerprint, error_note)` without encoding."""
    source = manifest.get("source")
    if not source or source.get("slot") not in parsed.video_slices:
        return None, None, 0, None, ""
    found = parts(parsed, manifest, done)
    rendered = [entry for entry, _, _ in found if entry is not None]
    gaps = [first + count for entry, first, count in found if entry is None]
    if not rendered or not gaps:
        return None, None, 0, None, ""
    needed = max(gaps)
    if source["frames"] < needed:
        return None, None, 0, None, (f"Partial video skipped: {source['slot']} has {source['frames']} frames, but the Timeline needs "
                                     f"{needed}.")
    sources = [_stamp(folder, source["file"]), _stamp(folder, source["audio"]) if source.get("audio") else []]
    if None in sources:
        return None, None, 0, None, ""
    items = [["source", source, sources]]
    for entry, first, count in found:
        if entry is None:
            items.append([None, first, count])
            continue
        files = [entry["video"]["file"], *([entry["stem"] + ".safetensors"] if entry.get("audio_sample_rate") else [])]
        if blend_seams:
            overlap_file = ((entry.get("video") or {}).get("overlap") or {}).get("file") if store.has_overlap_video(folder, entry) else None
            if overlap_file:
                files.append(overlap_file)
        stamps = [_stamp(folder, filename) for filename in files]
        if None in stamps:
            return None, None, 0, None, NO_FRAMES
        items.append([entry, stamps, first, count])
    if soundtrack:
        try:
            items.append(["soundtrack", audio_tracks.soundtrack_sources(soundtrack)])
        except ValueError as error:
            return None, None, len(rendered), None, str(error)
    ct_fp = cut_transitions.fingerprint_payload(getattr(parsed, "cut_transitions", None))
    if ct_fp:
        items.append(["cut_transitions", ct_fp])
        ct_boxes = {tr["before"] for tr in ct_fp}
        bridge_suppressed = sorted(
            bridge["before"]
            for bridge in getattr(parsed, "all_bridges", ()) or ()
            if isinstance(bridge, dict) and bridge.get("bypass") is not True and bridge.get("before") in ct_boxes
        )
        if bridge_suppressed:
            items.append(["cut_transition_bridges", bridge_suppressed])
    cg_fp = sequence_mastering.grade_fingerprint(parsed)
    if cg_fp:
        items.append(["color_grade", cg_fp])
    prefix = "smallest-clip-size-1" if blend_seams else "fast-draft-1"
    fingerprint = hashlib.sha1(json.dumps([prefix, items], sort_keys=True).encode("utf-8")).hexdigest()
    return found, source, len(rendered), fingerprint, ""


def current(folder, parsed, manifest, done, soundtrack, *, blend_seams=False, mastering=None):
    """Returns the current saved `partial_video` record if up to date on disk (and matching `mastering` when given), else None."""
    _, _, _, fingerprint, _ = _prepare(folder, parsed, manifest, done, soundtrack, blend_seams=blend_seams)
    if not fingerprint:
        return None
    record = manifest.get("partial_video")
    if (record and record.get("sources") == fingerprint and os.path.basename(record["file"]) == record["file"]
            and os.path.isfile(os.path.join(folder, record["file"]))
            and sequence_mastering.options_match(record.get("mastering"), mastering)):
        return record
    return None


def state(folder):
    """{"building": bool, "fingerprint": str or None, "error": str or None} for `folder`'s partial video."""
    with _LOCK:
        job = _JOBS.get(os.path.normcase(folder)) or {}
        thread = job.get("thread")
        return {"building": bool(thread and thread.is_alive()), "fingerprint": job.get("fingerprint"),
                "error": job.get("error")}


def wait(folder, timeout=None):
    """Waits for any active background partial-video build of `folder`."""
    with _LOCK:
        thread = (_JOBS.get(os.path.normcase(folder)) or {}).get("thread")
    if thread is not None:
        thread.join(timeout)


def _build_audio(folder, parsed, source, found, soundtrack, *, clip_protect=True):
    if soundtrack:
        parts = []
        ti_list = getattr(parsed, "trim_in", None) or ()
        to_list = getattr(parsed, "trim_out", None) or ()
        for index, (_, _, count) in enumerate(found):
            box_id = parsed.boxes[index].id
            spd = rules.clip_speed(parsed, index)
            rev = rules.clip_reverse(parsed, index)
            if spd != 1.0 or rev:
                t_in = int(ti_list[index] or 0) if index < len(ti_list) else 0
                played = rules._rendered_frames(parsed, index)
                t_out = (
                    min(played, int(to_list[index]))
                    if (index < len(to_list) and to_list[index] is not None)
                    else played
                )
                vis = rules.visible_frames(parsed, index)
                cov = dict(
                    box=box_id,
                    first=0,
                    frames=count,
                    speed=spd,
                    reverse=rev,
                    source_start=t_in,
                    source_end=t_out,
                    visible_frames=vis,
                )
            else:
                cov = dict(box=box_id, first=0, frames=count)
            parts.append(dict(frames=count, coverage=[cov]))
        wave, rate = audio_tracks.soundtrack_audio(soundtrack, parts)
        return delivery._scale_and_clip_protect(wave, 0.0, clip_protect=clip_protect), rate
    tr_by_box = cut_transitions.by_before(getattr(parsed, "cut_transitions", None))
    active_bridge_boxes = {
        bridge["before"]
        for bridge in getattr(parsed, "all_bridges", ()) or ()
        if isinstance(bridge, dict) and bridge.get("bypass") is not True
    }
    part_cut_audio = [None] * len(found)
    for part_idx in range(1, min(len(found), len(parsed.boxes))):
        box_id = parsed.boxes[part_idx].id
        if box_id in active_bridge_boxes:
            continue
        tr = tr_by_box.get(box_id)
        if cut_transitions.is_audio_active(tr):
            part_cut_audio[part_idx] = {
                "offset_frames": int(tr.get("audio_offset") or 0),
                "crossfade_frames": int(tr.get("audio_crossfade") or 0),
            }
    has_cut_audio = any(item is not None for item in part_cut_audio)
    heard, pieces, cut_audio = _source_audio(folder, source), [], []
    idx = 0
    while idx < len(found):
        entry, first, count = found[idx]
        ca = part_cut_audio[idx]
        if entry is not None:
            sr = entry.get("audio_sample_rate")
            wave = store.load_waveform(folder, entry) if sr else None
            pieces.append((entry, first, count, store.played_frames(entry), wave, sr, False))
            cut_audio.append(ca)
            idx += 1
            continue
        run_start, run_count = first, count
        can_extend = (ca is None) and (idx + 1 >= len(found) or part_cut_audio[idx + 1] is None)
        idx += 1
        while (can_extend and idx < len(found) and found[idx][0] is None
               and found[idx][1] == run_start + run_count
               and part_cut_audio[idx] is None
               and (idx + 1 >= len(found) or part_cut_audio[idx + 1] is None)):
            run_count += found[idx][2]
            idx += 1
        if heard is not None:
            waveform, rate = heard
            if has_cut_audio:
                if ca is not None:
                    pieces.append((None, run_start, run_count, None, waveform, rate, True))
                else:
                    wave = waveform[:, timing.sample_at_frame(run_start, rate):]
                    pieces.append((None, 0, run_count, None, wave, rate, True))
            else:
                wave = waveform[:, timing.sample_at_frame(run_start, rate):timing.sample_at_frame(run_start + run_count, rate)]
                pieces.append((None, 0, run_count, None, wave, rate, True))
        else:
            pieces.append((None, 0, run_count, None, None, None, True))
        cut_audio.append(ca)
    if has_cut_audio:
        return media.assemble_entry_audio(pieces, cut_audio=cut_audio)
    return media.assemble_entry_audio(pieces)


def _encode_partial(folder, name, parsed, source, found, rendered_count, fingerprint, soundtrack, crf,
                    *, blend_seams=True, preset="medium", temporary=None, mastering=None, stage_only=False):
    opts = sequence_mastering.normalize_options(mastering)
    audio = _build_audio(
        folder,
        parsed,
        source,
        found,
        soundtrack,
        clip_protect=not sequence_mastering.is_audio_active(opts),
    )
    if audio is not None and sequence_mastering.is_audio_active(opts):
        seam_samples, clip_spans = sequence_mastering.audio_layout_for_partial(
            found, audio[1], timeline=parsed, has_soundtrack=bool(soundtrack)
        )
        audio, _ = sequence_mastering.master_audio(
            audio,
            loudness_preset=opts["loudness_preset"],
            declick_seams=opts["declick_seams"],
            balance_clips=opts["balance_clips"] and not bool(soundtrack),
            seam_samples=seam_samples,
            clip_spans=clip_spans,
        )
    seams = [None] * len(found)
    if blend_seams:
        for idx in range(1, len(found)):
            prev_entry, prev_first, prev_count = found[idx - 1]
            entry, first, _ = found[idx]
            if prev_entry is None or entry is None or first != 0:
                continue
            if not media.continuation_seam_eligible(prev_entry, entry):
                continue
            if prev_first + prev_count != stacks.head_handle_frames(prev_entry) + store.played_frames(prev_entry):
                continue
            if not store.has_overlap_video(folder, entry):
                continue
            overlap_meta = (entry.get("video") or {}).get("overlap") or {}
            seams[idx] = {
                "overlap": store.overlap_video_path(folder, entry),
                "fps": overlap_meta.get("fps") or (entry.get("video") or {}).get("fps") or timing.FPS,
                "color_space": overlap_meta.get("color_space") or (entry.get("video") or {}).get("color_space") or "sRGB",
            }
    tr_by_box = cut_transitions.by_before(getattr(parsed, "cut_transitions", None))
    part_visual_tr = [None] * len(found)
    for part_idx in range(1, min(len(found), len(parsed.boxes))):
        tr = tr_by_box.get(parsed.boxes[part_idx].id)
        if cut_transitions.is_visual_active(tr):
            part_visual_tr[part_idx] = {
                "type": tr["type"],
                "frames": int(tr["frames"]),
                "direction": tr.get("direction", "left"),
            }
    source_path = os.path.join(folder, source["file"])
    windows, merged_seams, merged_transitions, window_part_indices = [], [], [], []
    for part_idx, ((entry, first, count), seam) in enumerate(zip(found, seams)):
        visual_tr = part_visual_tr[part_idx]
        if entry is None:
            start, frames = media.window_at_fps(first, count, None)
            can_coalesce = (
                visual_tr is None
                and (part_idx == 0 or part_visual_tr[part_idx - 1] is None)
                and (part_idx + 1 >= len(found) or part_visual_tr[part_idx + 1] is None)
            )
            if (windows and seam is None and can_coalesce and windows[-1][0] == source_path
                    and windows[-1][2] is not None and frames is not None
                    and windows[-1][1] + windows[-1][2] == start):
                prev_path, prev_start, prev_frames = windows[-1]
                windows[-1] = (prev_path, prev_start, prev_frames + frames)
                continue
            windows.append((source_path, start, frames))
            merged_seams.append(seam)
            merged_transitions.append(visual_tr)
            window_part_indices.append(part_idx)
        else:
            windows.append((os.path.join(folder, entry["video"]["file"]),
                            *media.window_at_fps(first, count, entry["video"].get("fps"))))
            merged_seams.append(seam)
            merged_transitions.append(visual_tr)
            window_part_indices.append(part_idx)
    kwargs = {}
    if temporary is not None:
        kwargs["temporary"] = temporary
    if preset != "medium":
        kwargs["preset"] = preset
    if blend_seams and any(item is not None for item in merged_seams):
        kwargs["seams"] = merged_seams
    if any(item is not None for item in merged_transitions):
        kwargs["transitions"] = merged_transitions
    from . import timeline as _rules
    has_grades = parsed is not None and _rules.has_active_color_grades(parsed)
    if sequence_mastering.is_video_active(opts) or has_grades:
        kwargs["color_match"] = opts["color_match"]
        kwargs["window_scenes"] = sequence_mastering.window_scenes_for_partial(
            found, window_part_indices, timeline=parsed
        )
        if parsed is not None:
            partial_look = _rules.timeline_look_lut(parsed)
            if partial_look is not None:
                kwargs["look_lut"] = partial_look
    if stage_only:
        kwargs["stage_only"] = True
    written, note = media.build_full_video(os.path.join(folder, f"{name}_partial.mp4"), windows, audio, crf, **kwargs)
    if written is None:
        return None, f"Partial video skipped: {note.removeprefix('Full video skipped: ')}"
    record = {"file": os.path.basename(written), "sources": fingerprint, "rendered": rendered_count, "boxes": len(found)}
    if sequence_mastering.is_active(opts):
        record["mastering"] = opts
    return record, ""


def build(folder, name, parsed, manifest, done, soundtrack, crf, *, blend_seams=True, preset="medium",
          mastering=None, color_match=None, loudness_preset=None, declick_seams=None, balance_clips=None):
    """`{name}_partial.mp4` from `parts`, with the marked `soundtrack` clips, or else each saved segment's audio and the
    source's soundtrack (silence without one). The saved file is reused while its sources and mastering options are unchanged.
    Returns (manifest record or None, why it was not built or "")."""
    opts = sequence_mastering.normalize_options(
        mastering,
        color_match=color_match,
        loudness_preset=loudness_preset,
        declick_seams=declick_seams,
        balance_clips=balance_clips,
    )
    found, source, rendered_count, fingerprint, note = _prepare(folder, parsed, manifest, done, soundtrack,
                                                                blend_seams=blend_seams)
    if not fingerprint:
        return None, note
    record = manifest.get("partial_video")
    if (record and record.get("sources") == fingerprint and os.path.basename(record["file"]) == record["file"]
            and os.path.isfile(os.path.join(folder, record["file"]))
            and sequence_mastering.options_match(record.get("mastering"), opts)):
        return record, ""
    temporary = os.path.join(folder, f"{name}_partial.{threading.get_ident()}.tmp.mp4")
    staged = None
    try:
        record, note = _encode_partial(folder, name, parsed, source, found, rendered_count, fingerprint, soundtrack, crf,
                                       blend_seams=blend_seams, preset=preset, temporary=temporary, mastering=opts,
                                       stage_only=True)
        if record is None:
            return None, note
        staged = os.path.join(folder, record["file"])
        dest_path = os.path.join(folder, f"{name}_partial.mp4")
        with sequence_lock(folder):
            latest = store.load_manifest(folder) if os.path.exists(os.path.join(folder, store.MANIFEST)) else None
            with media.staged_replace(staged, dest_path) as (written, _):
                staged = None
                record["file"] = os.path.basename(written)
                updated = dict(latest) if latest is not None else dict(manifest)
                updated["partial_video"] = record
                store.write_manifest(folder, updated)
            manifest["partial_video"] = record
            _prune_video_files(
                folder, name, "_partial.mp4",
                keep_file=record["file"],
                keep_files=_kept_manifest_videos(updated),
            )
    finally:
        if staged and os.path.exists(staged):
            try:
                os.remove(staged)
            except OSError:
                pass
    return record, ""


def start_build(folder, name, parsed, manifest, done, soundtrack, crf, *, blend_seams=False, preset="veryfast",
                restack=None, mastering=None, color_match=None, loudness_preset=None, declick_seams=None,
                balance_clips=None):
    """Non-blocking background partial-video build. Returns `(record_or_None, building, note)`."""
    opts = sequence_mastering.normalize_options(
        mastering,
        color_match=color_match,
        loudness_preset=loudness_preset,
        declick_seams=declick_seams,
        balance_clips=balance_clips,
    )
    found, source, rendered_count, fingerprint, note = _prepare(folder, parsed, manifest, done, soundtrack,
                                                                blend_seams=blend_seams)
    if not fingerprint:
        return None, False, note
    record = manifest.get("partial_video")
    if (record and record.get("sources") == fingerprint and os.path.basename(record["file"]) == record["file"]
            and os.path.isfile(os.path.join(folder, record["file"]))
            and sequence_mastering.options_match(record.get("mastering"), opts)):
        return record, False, ""
    build_fp = sequence_mastering.cache_tag(fingerprint, opts, timeline=parsed)
    job_key = os.path.normcase(folder)
    with _LOCK:
        job = _JOBS.get(job_key) or {}
        if job.get("thread") and job["thread"].is_alive():
            return None, True, ""
        if job.get("error") and job.get("fingerprint") == build_fp:
            return None, False, job["error"]
        snap_source = copy.deepcopy(source)
        snap_found = copy.deepcopy(found)
        snap_done = set(done)
        snap_soundtrack = list(soundtrack)

        def run():
            error = None
            staged = None
            discard = False
            try:
                temporary = os.path.join(folder, f"{name}_partial.{threading.get_ident()}.tmp.mp4")
                built, err = _encode_partial(folder, name, parsed, snap_source, snap_found, rendered_count,
                                             fingerprint, snap_soundtrack, crf, blend_seams=blend_seams, preset=preset,
                                             temporary=temporary, mastering=opts, stage_only=True)
                if built is None:
                    error = err or "Partial video could not be saved."
                else:
                    staged = os.path.join(folder, built["file"])
                    with sequence_lock(folder):
                        latest = store.load_manifest(folder)
                        check_manifest = restack(folder, latest, crf, make=False) if callable(restack) else latest
                        _, _, _, current_fp, _ = _prepare(folder, parsed, check_manifest, snap_done, snap_soundtrack,
                                                          blend_seams=blend_seams)
                        if current_fp == fingerprint:
                            dest_path = os.path.join(folder, f"{name}_partial.mp4")
                            with media.staged_replace(staged, dest_path) as (written, _):
                                staged = None
                                built["file"] = os.path.basename(written)
                                latest["partial_video"] = built
                                store.write_manifest(folder, latest)
                            _prune_video_files(
                                folder, name, "_partial.mp4",
                                keep_file=built["file"],
                                keep_files=_kept_manifest_videos(latest),
                            )
                        else:
                            discard = True
            except Exception as failure:
                error = f"Partial video could not be saved: {failure}"
            finally:
                if staged and os.path.exists(staged):
                    try:
                        os.remove(staged)
                    except OSError:
                        pass
            with _LOCK:
                if discard:
                    if (_JOBS.get(job_key) or {}).get("thread") is thread:
                        _JOBS.pop(job_key, None)
                else:
                    _JOBS[job_key] = {"fingerprint": build_fp, "thread": None, "error": error}
            _notify(name)

        thread = threading.Thread(target=run, name=f"h3c-partial-video-{name}", daemon=True)
        _JOBS[job_key] = {"fingerprint": build_fp, "thread": thread, "error": None}
        thread.start()
    return None, True, ""
