"""Partial video for `video_slices`: the boxes rendered so far at the Timeline's full length, with the split video's own
frames and sound in place of the others. The source reaches H3 Timeline only as a frame batch while the graph runs, so
the node saves it into the sequence folder at render size, and the status builds the partial video from it."""

import copy
import hashlib
import json
import os
import threading
import time
import uuid

from safetensors import safe_open
from safetensors.torch import save_file

from . import audio_tracks, media, store, timing
from . import timeline as rules
from .nodes import SEQUENCE_LOCK

SOURCE_CRF = 18
NO_FRAMES = "Partial video skipped: a rendered clip's video or audio file is missing."
BUILDING = "The partial video is being built in the background."

# Background partial-video builds by normalized sequence folder: {"fingerprint", "thread", "error"}.
# At most one partial-video build thread runs per sequence folder at a time.
_BUILDS = {}
_BUILDS_LOCK = threading.Lock()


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
    with SEQUENCE_LOCK:
        record = store.load_manifest(folder).get("source") or {}
    if record.get("fingerprint") == fingerprint and os.path.isfile(os.path.join(folder, record.get("file", ""))):
        return False
    os.makedirs(folder, exist_ok=True)
    frames = images[slot]
    temporary = os.path.join(folder, f"{name}_source.mp4.tmp.mp4")
    media.write_segment_video(temporary, frames, timing.FPS, SOURCE_CRF, size=(width, height))
    written, _ = media._replace(temporary, os.path.join(folder, f"{name}_source.mp4"))
    audio_file = f"{name}_source.safetensors"
    if heard:
        waveform = audios[sound]["waveform"][0, :2].float().cpu().contiguous()
        save_file({"waveform": waveform}, os.path.join(folder, audio_file),
                  metadata={"sample_rate": str(int(audios[sound]["sample_rate"]))})
    with SEQUENCE_LOCK:
        manifest = store.load_manifest(folder)
        manifest["source"] = {"file": os.path.basename(written), "audio": audio_file if heard else None, "slot": slot,
                              "frames": int(frames.shape[0]), "width": width, "height": height,
                              "fingerprint": fingerprint}
        store.write_manifest(folder, manifest)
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
        count = rules.played_frames(parsed, index)
        entry = by_index.get(index + 1)
        if index in done and entry is not None and entry.get("video"):
            found.append((entry, 0, store.played_frames(entry)))
        else:
            found.append((None, position, count))
        position += count
    return found


def _inspect(folder, parsed, manifest, done, soundtrack):
    """Validate inputs and compute the cache fingerprint without decoding or encoding media.
    Returns (kind, payload, note): 'skip', 'cached', or 'build'."""
    source = manifest.get("source")
    if not source or source.get("slot") not in parsed.video_slices:
        return "skip", None, ""
    found = parts(parsed, manifest, done)
    rendered = [entry for entry, _, _ in found if entry is not None]
    gaps = [first + count for entry, first, count in found if entry is None]
    if not rendered or not gaps:
        return "skip", None, ""
    needed = max(gaps)
    if source["frames"] < needed:
        return "skip", None, (f"Partial video skipped: {source['slot']} has {source['frames']} frames, but the Timeline needs "
                              f"{needed}.")
    sources = [_stamp(folder, source["file"]), _stamp(folder, source["audio"]) if source.get("audio") else []]
    if None in sources:
        return "skip", None, ""
    items = [["source", source, sources]]
    for entry, first, count in found:
        if entry is None:
            items.append([None, first, count])
            continue
        files = [entry["video"]["file"], *([entry["stem"] + ".safetensors"] if entry.get("audio_sample_rate") else [])]
        overlap_file = ((entry.get("video") or {}).get("overlap") or {}).get("file") if store.has_overlap_video(folder, entry) else None
        if overlap_file:
            files.append(overlap_file)
        stamps = [_stamp(folder, filename) for filename in files]
        if None in stamps:
            return "skip", None, NO_FRAMES
        items.append([entry, stamps, first, count])
    if soundtrack:
        items.append(["soundtrack", audio_tracks.soundtrack_sources(soundtrack)])
    fingerprint = hashlib.sha1(json.dumps(["smallest-clip-size-1", items], sort_keys=True).encode("utf-8")).hexdigest()
    record = manifest.get("partial_video")
    if (record and record.get("sources") == fingerprint and os.path.basename(record["file"]) == record["file"]
            and os.path.isfile(os.path.join(folder, record["file"]))):
        return "cached", record, ""
    return "build", {
        "source": source,
        "found": found,
        "rendered": len(rendered),
        "boxes": len(found),
        "fingerprint": fingerprint,
    }, ""


def _build_audio(folder, parsed, source, found, soundtrack):
    if soundtrack:
        return audio_tracks.soundtrack_audio(
            soundtrack,
            [dict(frames=count, coverage=[dict(box=parsed.boxes[index].id, first=0, frames=count)])
             for index, (_, _, count) in enumerate(found)],
        )
    heard, pieces = _source_audio(folder, source), []
    idx = 0
    while idx < len(found):
        entry, first, count = found[idx]
        if entry is not None:
            sr = entry.get("audio_sample_rate")
            wave = store.load_waveform(folder, entry) if sr else None
            pieces.append((entry, first, count, store.played_frames(entry), wave, sr, False))
            idx += 1
            continue
        run_start, run_count = first, count
        idx += 1
        while idx < len(found) and found[idx][0] is None and found[idx][1] == run_start + run_count:
            run_count += found[idx][2]
            idx += 1
        if heard is not None:
            waveform, rate = heard
            wave = waveform[:, timing.sample_at_frame(run_start, rate):timing.sample_at_frame(run_start + run_count, rate)]
            pieces.append((None, 0, run_count, None, wave, rate, True))
        else:
            pieces.append((None, 0, run_count, None, None, None, True))
    return media.assemble_entry_audio(pieces)


def _build_windows_and_seams(folder, source, found):
    """Build `(windows, seams)` for `media.build_full_video`, coalescing contiguous unrendered source windows."""
    seams = [None] * len(found)
    for idx in range(1, len(found)):
        prev_entry, prev_first, prev_count = found[idx - 1]
        entry, first, _ = found[idx]
        if prev_entry is None or entry is None or first != 0:
            continue
        if int(entry.get("context_frames") or 0) <= 0 or prev_first + prev_count != store.played_frames(prev_entry):
            continue
        if not store.has_overlap_video(folder, entry):
            continue
        overlap_meta = (entry.get("video") or {}).get("overlap") or {}
        seams[idx] = {
            "overlap": store.overlap_video_path(folder, entry),
            "fps": overlap_meta.get("fps") or (entry.get("video") or {}).get("fps") or timing.FPS,
            "color_space": overlap_meta.get("color_space") or (entry.get("video") or {}).get("color_space") or "sRGB",
        }
    source_path = os.path.join(folder, source["file"])
    windows, merged_seams = [], []
    for (entry, first, count), seam in zip(found, seams):
        if entry is None:
            start, frames = media.window_at_fps(first, count, None)
            if (windows and seam is None and windows[-1][0] == source_path
                    and windows[-1][2] is not None and frames is not None
                    and windows[-1][1] + windows[-1][2] == start):
                prev_path, prev_start, prev_frames = windows[-1]
                windows[-1] = (prev_path, prev_start, prev_frames + frames)
                continue
            windows.append((source_path, start, frames))
            merged_seams.append(seam)
        else:
            windows.append((os.path.join(folder, entry["video"]["file"]),
                            *media.window_at_fps(first, count, entry["video"].get("fps"))))
            merged_seams.append(seam)
    return windows, merged_seams


def _encode(folder, name, parsed, info, soundtrack, crf, *, output_path=None, temporary=None):
    source, found = info["source"], info["found"]
    audio = _build_audio(folder, parsed, source, found, soundtrack)
    windows, seams = _build_windows_and_seams(folder, source, found)
    kwargs = {"seams": seams} if any(item is not None for item in seams) else {}
    if temporary is not None:
        kwargs["temporary"] = temporary
    target = output_path or os.path.join(folder, f"{name}_partial.mp4")
    written, note = media.build_full_video(target, windows, audio, crf, **kwargs)
    if written is None:
        return None, f"Partial video skipped: {note.removeprefix('Full video skipped: ')}"
    record = {"file": os.path.basename(written), "sources": info["fingerprint"],
              "rendered": info["rendered"], "boxes": info["boxes"]}
    return record, ""


def _cleanup_old_partial_files(folder, name, keep_file):
    stem = f"{name}_partial"
    try:
        entries = os.listdir(folder)
    except OSError:
        return
    for file in entries:
        if file == keep_file or file.startswith(f"{stem}_stage_"):
            continue
        if file == f"{stem}.mp4" or (file.startswith(f"{stem}_") and file.endswith(".mp4")):
            try:
                os.remove(os.path.join(folder, file))
            except OSError:
                pass


def _earlier_record(folder, manifest, boxes):
    earlier = manifest.get("partial_video")
    if not isinstance(earlier, dict):
        return None
    file = earlier.get("file")
    if (file and os.path.basename(file) == file and earlier.get("boxes") == boxes
            and os.path.isfile(os.path.join(folder, file))):
        return earlier
    return None


def state(folder):
    """{"building": bool, "fingerprint": str or None, "error": str or None} for sequence `folder`'s partial video."""
    with _BUILDS_LOCK:
        entry = _BUILDS.get(os.path.normcase(folder)) or {}
        thread = entry.get("thread")
        return {"building": bool(thread and thread.is_alive()), "fingerprint": entry.get("fingerprint"),
                "error": entry.get("error")}


def wait(folder, timeout=None):
    """Waits for any background partial-video build (including chained rebuilds) of `folder`."""
    deadline = None if timeout is None else time.monotonic() + timeout
    key = os.path.normcase(folder)
    while True:
        with _BUILDS_LOCK:
            thread = (_BUILDS.get(key) or {}).get("thread")
        if thread is None or not thread.is_alive():
            return
        remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
        thread.join(remaining)
        if deadline is not None and time.monotonic() >= deadline:
            return


def build(folder, name, parsed, manifest, done, soundtrack, crf):
    """`{name}_partial.mp4` from `parts`, with the marked `soundtrack` clips, or else each saved segment's audio and the
    source's soundtrack (silence without one). The saved file is reused while its sources are unchanged.
    Returns (manifest record or None, why it was not built or "")."""
    kind, payload, note = _inspect(folder, parsed, manifest, done, soundtrack)
    if kind == "skip":
        return None, note
    if kind == "cached":
        return payload, ""
    record, note = _encode(folder, name, parsed, payload, soundtrack, crf)
    if record is None:
        return None, note
    manifest["partial_video"] = record
    store.write_manifest(folder, manifest)
    return record, ""


def ensure(folder, name, parsed, manifest, done, soundtrack, crf):
    """Non-blocking partial-video build for status requests.
    Plans under the caller's lock, encodes off-lock into a staged file on a single background thread per folder,
    publishes and commits under SEQUENCE_LOCK only if the inputs have not changed, chains any newer fingerprint that
    arrived mid-encode, and emits `h3c-full-video` when finished.
    Returns (manifest record or None, building: bool, error note or "")."""
    kind, payload, note = _inspect(folder, parsed, manifest, done, soundtrack)
    if kind == "skip":
        return None, False, note
    if kind == "cached":
        return payload, False, ""

    fingerprint = payload["fingerprint"]
    earlier = _earlier_record(folder, manifest, payload["boxes"])
    key = os.path.normcase(folder)

    def make_job():
        return {
            "parsed": parsed,
            "manifest": manifest,
            "snap_info": copy.deepcopy(payload),
            "snap_segments": copy.deepcopy(manifest.get("segments")),
            "snap_source": copy.deepcopy(manifest.get("source")),
            "snap_done": frozenset(done),
            "snap_soundtrack": copy.deepcopy(soundtrack),
            "crf": crf,
            "fingerprint": fingerprint,
        }

    with _BUILDS_LOCK:
        entry = _BUILDS.get(key) or {}
        thread = entry.get("thread")
        if thread is not None and thread.is_alive():
            if entry.get("fingerprint") == fingerprint:
                entry["pending"] = None
            elif (entry.get("pending") or {}).get("fingerprint") != fingerprint:
                entry["pending"] = make_job()
            return earlier, True, ""
        if entry.get("error") and entry.get("fingerprint") == fingerprint:
            return earlier, False, entry["error"]

        initial_job = make_job()

        def run():
            from . import nodes as continuity
            job = initial_job
            try:
                while True:
                    job_fp = job["fingerprint"]
                    error = None
                    staged = temporary = written_path = None
                    committed = False
                    try:
                        token = f"{threading.get_ident()}_{uuid.uuid4().hex[:8]}"
                        staged = os.path.join(folder, f"{name}_partial_stage_{token}.mp4")
                        temporary = os.path.join(folder, f"{name}_partial_stage_{token}.tmp.mp4")
                        record, encode_note = _encode(
                            folder, name, job["parsed"], job["snap_info"], job["snap_soundtrack"], job["crf"],
                            output_path=staged, temporary=temporary,
                        )
                        if record is not None:
                            written_path = os.path.join(folder, record["file"])
                            keep_file = None
                            with SEQUENCE_LOCK:
                                latest = store.load_manifest(folder)
                                check_kind, check_payload, _ = _inspect(
                                    folder, job["parsed"], latest, job["snap_done"], job["snap_soundtrack"],
                                )
                                check_fp = (check_payload["sources"] if check_kind == "cached"
                                            else check_payload["fingerprint"] if check_kind == "build" else None)
                                if (latest.get("segments") == job["snap_segments"]
                                        and latest.get("source") == job["snap_source"]
                                        and check_fp == job_fp):
                                    published, _ = media._replace(written_path, os.path.join(folder, f"{name}_partial.mp4"))
                                    record["file"] = os.path.basename(published)
                                    latest["partial_video"] = record
                                    store.write_manifest(folder, latest)
                                    job["manifest"]["partial_video"] = record
                                    committed = True
                                    keep_file = record["file"]
                            if committed:
                                _cleanup_old_partial_files(folder, name, keep_file)
                        elif encode_note:
                            error = encode_note
                    except Exception as failure:
                        error = f"Partial video could not be saved: {failure}"
                    finally:
                        if not committed:
                            for leftover in {written_path, staged, temporary}:
                                if leftover and os.path.exists(leftover):
                                    try:
                                        os.remove(leftover)
                                    except OSError:
                                        pass

                    next_job = None
                    with _BUILDS_LOCK:
                        current = _BUILDS.get(key) or {}
                        pending = current.get("pending")
                        if pending is not None:
                            next_job = pending
                            _BUILDS[key] = {
                                "fingerprint": pending["fingerprint"],
                                "thread": threading.current_thread(),
                                "error": None,
                                "pending": None,
                            }
                        else:
                            _BUILDS[key] = {
                                "fingerprint": job_fp,
                                "thread": None,
                                "error": error,
                                "pending": None,
                            }
                    continuity._notify(name)
                    if next_job is None:
                        return
                    job = next_job
            finally:
                with _BUILDS_LOCK:
                    current = _BUILDS.get(key)
                    if current and current.get("thread") is threading.current_thread():
                        current["thread"] = None
                        current["pending"] = None

        thread = threading.Thread(target=run, name=f"h3c-partial-video-{name}", daemon=True)
        _BUILDS[key] = {"fingerprint": fingerprint, "thread": thread, "error": None, "pending": None}
        thread.start()
    return earlier, True, ""
