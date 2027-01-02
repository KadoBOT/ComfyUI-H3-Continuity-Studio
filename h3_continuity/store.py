"""Sequence folders: manifest, segment files and archived takes."""

import datetime
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import time
import zipfile

import numpy as np
import torch
from PIL import Image
from safetensors import safe_open
from safetensors.torch import save_file

from . import atomic_io
from .timing import seconds

MANIFEST = "manifest.json"
# What a file in use put off in a sequence folder: see `release_held`.
HELD = "held.json"
OVERLAP_SUFFIX = "_overlap.mp4"
MEMORY_FRAMES_SUFFIX = "_mem.zip"
_NAME = re.compile(r"[A-Za-z0-9_\-. ]{1,64}")


def validate_name(name):
    name = name.strip()
    if not _NAME.fullmatch(name) or name.startswith(".") or name.endswith("."):
        raise ValueError(f"H3 Sequence: invalid name {name!r}; use 1-64 letters, digits, spaces, '_', '-' or '.', "
                         "not starting or ending with '.'")
    return name


def sequence_dir(root, name):
    return os.path.join(root, validate_name(name))


def stem(index):
    return f"seg_{index:04d}"


def empty_manifest(name):
    return {"version": 1, "name": name, "segments": [], "takes": []}


def load_manifest(folder):
    path = os.path.join(folder, MANIFEST)
    if not os.path.exists(path):
        return empty_manifest(os.path.basename(folder))
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def flush_held(folder, manifest):
    """Release held files and takes not referenced by `manifest`, re-dumping manifest if any were archived."""
    # Only files the manifest on disk no longer names are released.
    try:
        if release_held(folder, manifest):
            _dump_manifest(folder, manifest)
    except OSError:
        pass  # what could not be released stays listed for the next write


def write_manifest(folder, manifest, *, release_held_files: bool = True):
    vacated = manifest.get("vacated")
    if isinstance(vacated, list):
        active = {box_of(item) for item in manifest.get("segments", [])}
        kept = [box_id for box_id in vacated if box_id not in active]
        if kept:
            manifest["vacated"] = kept
        else:
            manifest.pop("vacated", None)
    os.makedirs(folder, exist_ok=True)
    _dump_manifest(folder, manifest)
    if release_held_files:
        flush_held(folder, manifest)


def _dump_manifest(folder, manifest):
    path = os.path.join(folder, MANIFEST)
    atomic_io.atomic_write_json(path, manifest, indent=2, prefix=".manifest_", suffix=".tmp")


def manifest_fingerprint(folder):
    path = os.path.join(folder, MANIFEST)
    if not os.path.exists(path):
        return "none"
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()


def manifest_stamp(folder):
    """Cheap stat stamp for `manifest.json` (or None when missing) used to detect concurrent replacement."""
    path = os.path.join(folder, MANIFEST)
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ctime_ns, st.st_ino)


# How a soundtrack plays around an inserted bridge. A full video built before the bridge pushed the soundtrack and
# played its own audio is out of date; one without both a soundtrack and an inserted bridge is not.
BRIDGE_SOUND = "bridge-pushes-soundtrack-1"


def full_video_fingerprint(folder, manifest, bridges=(), soundtrack_sources=(), *, blend_seams=True, loop_trim=False,
                           cut_transitions=(), delivery_key=None, color_grade_hash=None):
    """Version the ordered delivered videos and their saved audio sources, then those of the spliced `bridges`, then
    the `soundtrack_sources` of the clips the full video plays instead of their audio.
    With `blend_seams=False` (fast draft/preview), omits overlap sidecars and uses a distinct prefix."""
    sources = []
    for entry in [*manifest["segments"], *bridges]:
        if not entry.get("video"):
            return None
        files = [entry["video"]["file"]]
        if entry.get("audio_sample_rate"):
            files.append(entry["stem"] + ".safetensors")
        stamps = []
        for filename in files:
            try:
                stat = os.stat(os.path.join(folder, filename))
            except FileNotFoundError:
                return None
            stamps.append([filename, stat.st_mtime_ns, stat.st_size])
        if blend_seams:
            overlap = entry["video"].get("overlap")
            if isinstance(overlap, dict) and overlap.get("file"):
                try:
                    stat = os.stat(os.path.join(folder, overlap["file"]))
                    stamps.append([overlap["file"], stat.st_mtime_ns, stat.st_size])
                except FileNotFoundError:
                    stamps.append([overlap["file"], None])
        sources.append([entry, stamps])
    if sources and soundtrack_sources:
        sources.append(["soundtrack", list(soundtrack_sources)])
        if any(not entry.get("candidate") for entry in bridges):
            sources.append(["bridge_sound", BRIDGE_SOUND])
    if sources and loop_trim:
        sources.append(["loop_trim", True])
    if sources and cut_transitions:
        sources.append(["cut_transitions", list(cut_transitions)])
    if sources and delivery_key:
        sources.append(["delivery", delivery_key])
    if sources and color_grade_hash:
        sources.append(["color_grade", color_grade_hash])
    prefix = "smallest-clip-size-1" if blend_seams else "fast-draft-1"
    return hashlib.sha1(json.dumps([prefix, sources], sort_keys=True).encode("utf-8")).hexdigest() if sources else None


def current_full_video(folder, manifest, bridges=(), soundtrack_sources=(), key="full_video", *, blend_seams=None,
                       loop_trim=False, mastering=None, cut_transitions=(), delivery_key=None, color_grade_hash=None):
    """The saved video recorded under `key` ("full_video", "draft_video", or "preview_video") while its sources
    are the ones it was built from (and its `mastering` matches when requested), else None."""
    if blend_seams is None:
        blend_seams = (key == "full_video")
    record = manifest.get(key)
    if (record and os.path.basename(record["file"]) == record["file"]
            and record["sources"] == full_video_fingerprint(folder, manifest, bridges, soundtrack_sources,
                                                            blend_seams=blend_seams, loop_trim=loop_trim,
                                                            cut_transitions=cut_transitions, delivery_key=delivery_key,
                                                            color_grade_hash=color_grade_hash)
            and os.path.isfile(os.path.join(folder, record["file"]))):
        if mastering is not None:
            from . import sequence_mastering
            if not sequence_mastering.options_match(record.get("mastering"), mastering):
                return None
        return record
    return None


def played_frames(entry):
    """The frames a saved segment adds to the movie; a segment that dropped generated frames records them."""
    return entry["played"] if "played" in entry else entry["frames"] - int(entry.get("context_frames", 0) or 0)


def _normalize_audio_lineage_aliases(raw_aliases, *, seen=None):
    """Return deduplicated `{"created", "frames", "offset_frames"}` records from a raw alias list."""
    out = []
    seen_ids = set(seen) if seen is not None else set()
    if not isinstance(raw_aliases, (list, tuple)):
        return out
    for item in raw_aliases:
        if not isinstance(item, dict):
            continue
        created = item.get("created")
        if not isinstance(created, str) or not created or created in seen_ids:
            continue
        try:
            frames = int(item.get("frames") or 0)
            offset_frames = int(item.get("offset_frames") or 0)
        except (TypeError, ValueError):
            continue
        if frames <= 0:
            continue
        seen_ids.add(created)
        out.append({"created": created, "frames": frames, "offset_frames": offset_frames})
    return out


def video_lineage_ids(entry):
    """Return ordered, deduplicated video lineage `created` timestamps represented by `entry`."""
    if not isinstance(entry, dict):
        return ()
    ids = []
    seen = set()

    def _add(val):
        if isinstance(val, str) and val and val not in seen:
            seen.add(val)
            ids.append(val)

    if entry.get("stack"):
        base_created = entry.get("base_created")
        if not base_created:
            return ()
        _add(base_created)
    else:
        _add(entry.get("created"))

    raw_aliases = entry.get("lineage_aliases")
    if isinstance(raw_aliases, (list, tuple)):
        for alias in raw_aliases:
            _add(alias)
    return tuple(ids)


def audio_lineage_records(entry):
    """Return ordered, deduplicated audio lineage records `{"created", "frames", "offset_frames"}` for `entry`."""
    if not isinstance(entry, dict):
        return []
    records = []
    seen = set()
    if entry.get("stack"):
        if entry.get("audio_base_created") and entry.get("audio_base_frames"):
            created = entry["audio_base_created"]
            frames = int(entry["audio_base_frames"])
            offset = int(entry.get("audio_base_offset_frames") or 0)
            if isinstance(created, str) and created and frames > 0:
                seen.add(created)
                records.append({"created": created, "frames": frames, "offset_frames": offset})
        elif entry.get("audio_tail_intact") is False:
            return []
        elif entry.get("base_created") and entry.get("base_frames"):
            created = entry["base_created"]
            frames = int(entry["base_frames"])
            offset = int(entry.get("base_offset_frames") or 0)
            if isinstance(created, str) and created and frames > 0:
                seen.add(created)
                records.append({"created": created, "frames": frames, "offset_frames": offset})
        else:
            return []
    else:
        created = entry.get("created")
        frames = int(entry.get("frames") or 0)
        if isinstance(created, str) and created and frames > 0:
            seen.add(created)
            records.append({"created": created, "frames": frames, "offset_frames": 0})
    records.extend(_normalize_audio_lineage_aliases(entry.get("audio_lineage_aliases"), seen=seen))
    return records


def matches_lineage(prev_entry, carried_from, *, channel="video"):
    """True when `carried_from` matches `prev_entry`'s primary timestamp or recorded lineage aliases."""
    if not isinstance(prev_entry, dict) or not isinstance(carried_from, str) or not carried_from:
        return False
    if channel == "audio":
        return any(rec["created"] == carried_from for rec in audio_lineage_records(prev_entry))
    return carried_from in video_lineage_ids(prev_entry)


def resolve_audio_lineage(prev_entry, carried_from):
    """Resolve `(source_frames, offset_frames)` for 40 Hz audio alignment against `prev_entry`, or None."""
    if not isinstance(prev_entry, dict):
        return None
    records = audio_lineage_records(prev_entry)
    if carried_from:
        for rec in records:
            if rec["created"] == carried_from:
                return rec["frames"], rec["offset_frames"]
        # Preserve legacy/synthetic non-stack entries that omit `created` altogether.
        if not prev_entry.get("stack") and not prev_entry.get("created"):
            frames = int(prev_entry.get("frames") or 0)
            if frames > 0:
                return frames, 0
        return None
    if records:
        return records[0]["frames"], records[0]["offset_frames"]
    if not prev_entry.get("stack"):
        frames = int(prev_entry.get("frames") or 0)
        if frames > 0:
            return frames, 0
    return None


def collect_video_lineage_aliases(base_entry, *, exclude_created=None):
    """Collect deduplicated video lineage alias timestamps from `base_entry` for an intact outgoing tail."""
    return [cid for cid in video_lineage_ids(base_entry) if cid != exclude_created]


def collect_audio_lineage_aliases(audio_entry, *, offset_delta=0, exclude_created=None):
    """Collect deduplicated audio lineage alias records from `audio_entry` with `offset_delta` applied."""
    delta = int(offset_delta or 0)
    aliases = []
    for rec in audio_lineage_records(audio_entry):
        if rec["created"] == exclude_created:
            continue
        new_offset = rec["offset_frames"] + delta
        alias = {"created": rec["created"], "frames": rec["frames"]}
        if new_offset != 0:
            alias["offset_frames"] = new_offset
        aliases.append(alias)
    return aliases


def scene_cumulative_frames(manifest, base_entry):
    """Total video frames of the contiguous same-scene chain ending at `base_entry`."""
    if not base_entry or base_entry.get("has_latents") is False:
        return 0
    base_ctx = int(base_entry.get("context_frames") or 0)
    base_full_new = int(base_entry.get("frames") or 0) - base_ctx
    if played_frames(base_entry) != base_full_new:
        return 0
    segments = (manifest or {}).get("segments") or []
    by_index = {entry.get("index"): entry for entry in segments if entry.get("index") is not None}
    by_created = {entry["created"]: entry for entry in segments if entry.get("created")}
    for entry in segments:
        for alias in video_lineage_ids(entry):
            by_created.setdefault(alias, entry)
    chain = [base_entry]
    seen = {id(base_entry)}
    cur = base_entry
    while int(cur.get("context_frames") or 0) > 0:
        cur_idx = cur.get("index")
        prev = by_index.get(cur_idx - 1) if isinstance(cur_idx, int) else None
        carried_from = cur.get("carried_from")
        if carried_from and (prev is None or (prev.get("created") and not matches_lineage(prev, carried_from))):
            matched = by_created.get(carried_from)
            if matched is not None:
                prev = matched
        if prev is None or id(prev) in seen or prev.get("has_latents") is False:
            break
        lineage_break = bool(
            carried_from
            and prev.get("created")
            and not matches_lineage(prev, carried_from)
        )
        res_break = (
            cur.get("latent_width") is not None
            and prev.get("latent_width") is not None
            and (cur.get("latent_width"), cur.get("latent_height"))
            != (prev.get("latent_width"), prev.get("latent_height"))
        )
        prev_ctx = int(prev.get("context_frames") or 0)
        prev_full_new = int(prev.get("frames") or 0) - prev_ctx
        trim_break = played_frames(prev) != prev_full_new
        if lineage_break or res_break or trim_break:
            break
        chain.append(prev)
        seen.add(id(prev))
        cur = prev
    chain.reverse()
    total = int(chain[0].get("frames") or 0)
    for entry in chain[1:]:
        total += max(0, int(entry.get("frames") or 0) - int(entry.get("context_frames") or 0))
    return total


def sequence_seconds(manifest, bridges=()):
    inserting = [e for e in bridges if (e.get("timeline") or {}).get("mode", "insert") != "edit"]
    return seconds(sum(played_frames(e) for e in [*manifest["segments"], *inserting]))


def resolve_base(manifest, continue_from):
    """Return (entry of the segment this run continues or None, index this run writes)."""
    segments = manifest["segments"]
    if continue_from == 0:
        return None, 1
    if continue_from == -1:
        base = segments[-1] if segments else None
    else:
        base = next((e for e in segments if e["index"] == continue_from), None)
        if base is None:
            raise ValueError(f"H3 Sequence: continue_from is {continue_from}, but the sequence has {len(segments)} segments")
    return base, (base["index"] + 1 if base else 1)


def _latent_path(folder, entry):
    return os.path.join(folder, entry["stem"] + ".safetensors")


def _replace_with_retry(src, dst, retries=8):
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == retries - 1:
                raise
            time.sleep(0.015 * (attempt + 1))


def save_segment(folder, entry, video, audio, waveform):
    tensors = {"video": video.contiguous().cpu()}
    if audio is not None:
        tensors["audio"] = audio.contiguous().cpu()
    if waveform is not None:
        tensors["waveform"] = waveform.float().contiguous().cpu()
    # A crash mid-write must not leave a truncated file where a finished segment is expected.
    path = _latent_path(folder, entry)
    os.makedirs(folder, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=folder, prefix=f".{entry['stem']}.", suffix=".tmp")
    os.close(fd)
    try:
        save_file(tensors, tmp_path, metadata={"h3c": json.dumps(entry)})
        _replace_with_retry(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def save_imported_segment(folder, entry, waveform):
    """Atomically write an immutable `<stem>.safetensors` for an imported segment.

    Carries `metadata={"h3c": json.dumps(entry)}` and `"waveform"` when audio is present,
    or a 0-element `"_imported"` uint8 sentinel for silent videos. Returns the saved path.
    """
    if waveform is not None:
        tensors = {"waveform": waveform.float().contiguous().cpu()}
    else:
        tensors = {"_imported": torch.empty(0, dtype=torch.uint8)}
    path = _latent_path(folder, entry)
    os.makedirs(folder, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=folder, prefix=f".{entry['stem']}.", suffix=".tmp")
    os.close(fd)
    try:
        save_file(tensors, tmp_path, metadata={"h3c": json.dumps(entry)})
        _replace_with_retry(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return path


def _open_segment(folder, entry):
    path = _latent_path(folder, entry)
    if not os.path.exists(path):
        what = f"segment {entry['index']}" if "index" in entry else f"the bridge before box {entry['box']!r}"
        raise ValueError(f"H3 Sequence: {what} is missing its latent file {path}")
    return safe_open(path, framework="pt")


def load_segment_latents(folder, entry):
    # clones, so no tensor keeps the file mapped and the segment can still be moved to takes/ on Windows
    with _open_segment(folder, entry) as f:
        audio = f.get_tensor("audio").clone() if "audio" in f.keys() else None
        return f.get_tensor("video").clone(), audio


def load_waveform(folder, entry):
    with _open_segment(folder, entry) as f:
        return f.get_tensor("waveform").clone() if "waveform" in f.keys() else None


def load_video_window(folder, entry, start, tokens):
    """`tokens` video latent frames from `start`, read without loading the whole segment."""
    with _open_segment(folder, entry) as f:
        return f.get_slice("video")[:1, :, start:start + tokens].clone()


def load_video_edge(folder, entry, tokens, first=True, *, return_total=False):
    """Read the first or last `tokens` video latent frames in a single safe_open call.
    Clones so no tensor keeps the file mapped on Windows."""
    with _open_segment(folder, entry) as f:
        sl = f.get_slice("video")
        total = sl.get_shape()[2]
        start = 0 if first else max(0, total - tokens)
        tensor = sl[:1, :, start:start + tokens].clone()
    return (total, tensor) if return_total else tensor


def video_tokens(folder, entry):
    """How many video latent frames saved segment `entry` holds."""
    with _open_segment(folder, entry) as f:
        return f.get_slice("video").get_shape()[2]


def video_latent_shape(folder, entry):
    """Shape `(B, C, T, H, W)` of saved segment `entry`'s video latent without loading tensor data."""
    with _open_segment(folder, entry) as f:
        return tuple(f.get_slice("video").get_shape())


def audio_latent_shape(folder, entry):
    """Shape `(B, C, S, T_audio)` of saved segment `entry`'s audio latent without loading tensor data, or None if absent."""
    with _open_segment(folder, entry) as f:
        return tuple(f.get_slice("audio").get_shape()) if "audio" in f.keys() else None


def has_audio_latent(folder, entry) -> bool:
    """Return True if saved segment `entry` contains an `"audio"` latent tensor (header-only, no tensor payload I/O)."""
    with _open_segment(folder, entry) as f:
        return "audio" in f.keys()


def latent_stamp(folder, entry):
    stat = os.stat(_latent_path(folder, entry))
    return [stat.st_mtime_ns, stat.st_size]


def box_of(entry):
    """The Timeline box id saved segment `entry` was rendered for, or None (H3 Sequence segments)."""
    return (entry.get("timeline") or {}).get("box")


def align(manifest, box_ids):
    """Number the saved segments by the Timeline's box order `box_ids`: the segment of the box at position i gets index
    i + 1, wherever it was saved. Segments of boxes the Timeline no longer has (or without a box id) keep their files
    and follow, numbered after the last box, so they can come back with their box. When a box has several segments the
    newest is in place. Returns whether any index changed; `manifest` is changed in place."""
    if box_ids is None:
        return False
    positions = {box_id: number for number, box_id in enumerate(box_ids)}
    chosen, rest = {}, []
    for entry in manifest["segments"]:
        box_id = box_of(entry)
        if box_id in positions:
            held = chosen.get(box_id)
            if held is None or str(entry.get("created", "")) >= str(held.get("created", "")):
                if held is not None:
                    rest.append(held)
                chosen[box_id] = entry
                continue
        rest.append(entry)
    before = [(entry["stem"], entry["index"]) for entry in manifest["segments"]]
    placed = [chosen[box_id] for box_id in box_ids if box_id in chosen]
    for entry in placed:
        entry["index"] = positions[box_of(entry)] + 1
    rest.sort(key=lambda entry: entry["index"])
    for number, entry in enumerate(rest):
        entry["index"] = len(box_ids) + number + 1
    manifest["segments"] = sorted(placed, key=lambda entry: entry["index"]) + rest
    return before != [(entry["stem"], entry["index"]) for entry in manifest["segments"]]


def latest_segments_by_box(manifest, box_ids=None):
    """Return `{box_id: newest_entry}` using the same `created` recency tie-breaking as `align`."""
    allowed = set(box_ids) if box_ids is not None else None
    chosen = {}
    for entry in (manifest or {}).get("segments") or ():
        if not isinstance(entry, dict):
            continue
        box_id = box_of(entry)
        if not isinstance(box_id, str) or not box_id:
            continue
        if allowed is not None and box_id not in allowed:
            continue
        held = chosen.get(box_id)
        if held is None or str(entry.get("created", "")) >= str(held.get("created", "")):
            chosen[box_id] = entry
    return chosen


def rendered_extend_done_map(manifest, box_ids=None):
    """Return `{box_id: generative_extend_done}` from the active/newest take of each box."""
    result = {}
    for box_id, entry in latest_segments_by_box(manifest, box_ids=box_ids).items():
        ge_done = (entry.get("timeline") or {}).get("generative_extend_done")
        if isinstance(ge_done, str) and ge_done:
            result[box_id] = ge_done
    return result


def placed(manifest, count):
    """The saved segments in place for the first `count` boxes, in order (an aligned manifest's leading segments)."""
    return [entry for entry in manifest["segments"] if 1 <= entry["index"] <= count]


def free_stem_for(folder, manifest, base_stem, *, extra_used=()):
    """Return `base_stem`, or `base_stem-2`, `-3`... when any manifest entry or file in `folder` already uses it."""
    if (
        not isinstance(base_stem, str)
        or not base_stem
        or base_stem in (".", "..")
        or base_stem.startswith(".")
        or "/" in base_stem
        or "\\" in base_stem
        or "\x00" in base_stem
        or os.path.basename(base_stem) != base_stem
    ):
        raise ValueError(f"Invalid stem: {base_stem!r}")
    used = {s.lower() for s in _stems(manifest) if isinstance(s, str) and s}
    if extra_used:
        used.update(s.lower() for s in extra_used if isinstance(s, str) and s)
    names = [name.lower() for name in (os.listdir(folder) if os.path.isdir(folder) else [])]
    candidate, number = base_stem, 1
    while True:
        cand_lower = candidate.lower()
        if cand_lower not in used and not any(
            name == cand_lower or name.startswith((cand_lower + ".", cand_lower + "_")) for name in names
        ):
            return candidate
        number += 1
        candidate = f"{base_stem}-{number}"


def free_stem(folder, manifest, index):
    """`seg_{index}`, or `seg_{index}-2`, `-3`... when files or another saved entry already use that name, so a
    box that moved never writes over the files of the box that was there."""
    return free_stem_for(folder, manifest, stem(index))


def archive_box(folder, manifest, box_id, now, *, waiting=None):
    """Move the saved segments of box `box_id` (only those) into takes/; returns their indices. With a `waiting`
    list, a segment whose files another program keeps from being moved or copied leaves the manifest all the same
    and its index joins the list: `release_held` moves it to takes/ once its files are free, so the take that
    replaces it never waits for that program."""
    moved = []
    for entry in [item for item in manifest["segments"] if box_id is not None and box_of(item) == box_id]:
        try:
            relative = move_take(folder, entry["stem"], now)
        except OSError:
            if waiting is None:
                raise
            _hold(folder, takes=[{"stem": entry["stem"], "index": entry["index"]}])
            waiting.append(entry["index"])
        else:
            manifest.setdefault("takes", []).append(
                {"index": entry["index"], "archived": now.isoformat(timespec="seconds"), "folder": relative})
            moved.append(entry["index"])
        manifest["segments"] = [item for item in manifest["segments"] if item is not entry]
    return moved


def archive_from(folder, manifest, index, now, only=False):
    """Move segment `index` and later ones into takes/ (only `index` when requested)."""
    kept, moved = [], []
    for entry in manifest["segments"]:
        if entry["index"] < index or (only and entry["index"] != index):
            kept.append(entry)
            continue
        relative = move_take(folder, entry["stem"], now)
        manifest.setdefault("takes", []).append(
            {"index": entry["index"], "archived": now.isoformat(timespec="seconds"), "folder": relative})
        moved.append(entry["index"])
    manifest["segments"] = kept
    return moved


def _stem_files(folder, stem):
    return [name for name in os.listdir(folder) if name.startswith((stem + ".", stem + "_"))]


def remove_stem_files(folder, stem):
    """Best-effort removal of every file belonging to `stem` in `folder`."""
    if not stem or not os.path.isdir(folder):
        return
    for name in _stem_files(folder, stem):
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass


def restore_takes(folder, relatives):
    """Best-effort rollback of takes moved into `takes/` folders `relatives` during a failed commit."""
    for relative in reversed(relatives):
        if not relative:
            continue
        take_dir = os.path.join(folder, relative)
        if not os.path.isdir(take_dir):
            continue
        try:
            entries = list(os.listdir(take_dir))
        except OSError:
            continue
        for name in entries:
            src = os.path.join(take_dir, name)
            dst = os.path.join(folder, name)
            try:
                if os.path.exists(dst):
                    os.remove(src)
                else:
                    _replace_with_retry(src, dst)
            except OSError:
                pass
        try:
            if not os.listdir(take_dir):
                os.rmdir(take_dir)
        except OSError:
            pass
    takes_root = os.path.join(folder, "takes")
    if os.path.isdir(takes_root):
        try:
            if not os.listdir(takes_root):
                os.rmdir(takes_root)
        except OSError:
            pass


class SaveTransaction:
    """Transactional save guard for sequence writes, deferred take archival, and manifest commits.

    Allocates collision-free stems before writing outputs, tracks newly written stems and staged temp files,
    and records archived take folders appended to `manifest["takes"]`. On any `BaseException` (including
    ComfyUI `InterruptProcessingException`) before `commit()` succeeds, restores every take archived during
    the transaction, removes all files belonging to tracked new stems and staged files, and re-raises.
    """

    def __init__(self, folder, manifest):
        self.folder = folder
        self.manifest = manifest
        self.stems = []
        self.staged_paths = []
        self.takes_before = len((manifest or {}).get("takes") or [])
        self.committed = False

    def allocate_stem(self, base_or_index):
        """Allocate and track a collision-free stem for an arbitrary prefix (`bridge@`, `layer@`, `patch@`,
        `replace@`, `seg_`) or 1-based segment index."""
        if isinstance(base_or_index, bool):
            raise ValueError(f"Invalid stem: {base_or_index!r}")
        base_stem = stem(base_or_index) if isinstance(base_or_index, int) else base_or_index
        allocated = free_stem_for(self.folder, self.manifest, base_stem, extra_used=self.stems)
        return self.track_stem(allocated)

    def track_stem(self, stem_name):
        if stem_name and stem_name not in self.stems:
            self.stems.append(stem_name)
        return stem_name

    def track_staged(self, path):
        if path and path not in self.staged_paths:
            self.staged_paths.append(path)
        return path

    def untrack_staged(self, path):
        if path in self.staged_paths:
            self.staged_paths.remove(path)

    def commit(self, manifest=None):
        """Persist `manifest` atomically and mark the transaction committed before releasing held files."""
        target = self.manifest if manifest is None else manifest
        write_manifest(self.folder, target, release_held_files=False)
        self.committed = True
        flush_held(self.folder, target)
        return target

    def mark_committed(self):
        """Mark the transaction committed when an external helper persisted the manifest."""
        self.committed = True

    def rollback(self):
        """Best-effort rollback of archived takes, tracked new stems, and tracked staged temp files."""
        relatives = []
        for item in ((self.manifest or {}).get("takes") or [])[self.takes_before:]:
            if isinstance(item, dict) and item.get("folder"):
                rel = item["folder"]
                if rel not in relatives:
                    relatives.append(rel)
        if relatives:
            restore_takes(self.folder, relatives)
        for stem_name in reversed(self.stems):
            remove_stem_files(self.folder, stem_name)
        for path in reversed(self.staged_paths):
            try:
                if path and os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is not None and not self.committed:
            self.rollback()
        return False


def _take_folder(folder, stem, now):
    """Makes a new, empty folder under takes/ for the files of `stem`; returns it relative to `folder`."""
    stamp = now.strftime("%Y%m%d-%H%M%S")
    relative = f"takes/{stem}_{stamp}"
    suffix = 1
    while os.path.exists(os.path.join(folder, relative)):
        suffix += 1
        relative = f"takes/{stem}_{stamp}-{suffix}"
    os.makedirs(os.path.join(folder, relative))
    return relative


def move_take(folder, stem, now):
    """Moves the files named `stem.*` and `stem_*` into a new folder under takes/; returns that folder. A file
    another program has open is copied there and removed once it is free (see `move_files`). When a file can be
    neither moved nor copied, the files already moved go back and the error is raised, so a take is never split
    between two folders."""
    relative = _take_folder(folder, stem, now)
    moves = []
    try:
        _hold(folder, files=move_files(folder, stem, relative, moves))
    except BaseException:
        undo_moves(folder, moves, None)
        shutil.rmtree(os.path.join(folder, relative), ignore_errors=True)
        raise
    return relative


def move_files(folder, stem, relative, moves):
    """Moves the files of `stem` into takes/ folder `relative`, adding each as (from, to) to `moves`. Windows
    renames no file another program has open, such as a take playing in the Studio viewer: that file is copied, and
    the names of the originals that stay behind are returned for `hold_files`."""
    left = []
    for name in _stem_files(folder, stem):
        source, target = os.path.join(folder, name), os.path.join(folder, relative, name)
        try:
            _replace_with_retry(source, target)
        except OSError:
            shutil.copy2(source, target)
            try:
                os.remove(source)
            except OSError:
                left.append(name)
                continue
        moves.append((source, target))
    return left


def hold_files(folder, names):
    """Lists files `move_files` left behind in `folder`, for `release_held` to remove once they are free."""
    _hold(folder, files=names)


def _held(folder):
    """{"files": names to remove, "takes": {"stem", "index"} of takes to move}: what `release_held` has left to do."""
    try:
        with open(os.path.join(folder, HELD), encoding="utf-8") as f:
            found = json.load(f)
    except (OSError, ValueError):
        found = None
    found = found if isinstance(found, dict) else {}

    def named(name):  # a file or stem of this folder, never a path out of it
        return isinstance(name, str) and name not in ("", ".", "..") and os.path.basename(name) == name

    return {"files": [name for name in found.get("files") or [] if named(name)],
            "takes": [take for take in found.get("takes") or [] if isinstance(take, dict) and named(take.get("stem"))]}


def _hold(folder, files=(), takes=()):
    if not files and not takes:
        return
    held = _held(folder)
    held["files"] += [name for name in files if name not in held["files"]]
    held["takes"] += [take for take in takes if take["stem"] not in {item["stem"] for item in held["takes"]}]
    _write_held(folder, held)


def _write_held(folder, held):
    path = os.path.join(folder, HELD)
    if not held["files"] and not held["takes"]:
        if os.path.exists(path):
            os.remove(path)
        return
    atomic_io.atomic_write_json(path, {"version": 1, **held}, indent=1, prefix=".held_", suffix=".tmp")


def _stems(found):
    """Every file stem named anywhere in a manifest."""
    if isinstance(found, dict):
        if isinstance(found.get("stem"), str):
            yield found["stem"]
        found = list(found.values())
    if isinstance(found, list):
        for value in found:
            yield from _stems(value)


def release_held(folder, manifest):
    """Finishes what a file in use put off, as far as the files are free now: moves the takes `archive_box` left
    waiting to takes/, and removes the originals `move_files` copied. Files of a stem `manifest` names are in use
    again and are left alone. Returns whether it listed a moved take in `manifest`."""
    if not os.path.exists(os.path.join(folder, HELD)):
        return False
    stems = set(_stems(manifest))
    waiting, listed = [], False
    for take in _held(folder)["takes"]:
        if take["stem"] in stems or not _stem_files(folder, take["stem"]):
            continue
        now = datetime.datetime.now()
        try:
            relative = move_take(folder, take["stem"], now)
        except OSError:
            waiting.append(take)
            continue
        manifest.setdefault("takes", []).append(
            {"index": take.get("index"), "archived": now.isoformat(timespec="seconds"), "folder": relative})
        listed = True
    left = []
    for name in _held(folder)["files"]:  # read again: a take moved above may have left files of its own
        if any(name.startswith((stem + ".", stem + "_")) for stem in stems):
            continue
        try:
            os.remove(os.path.join(folder, name))
        except FileNotFoundError:
            pass
        except OSError:
            left.append(name)
    _write_held(folder, {"files": left, "takes": waiting})
    return listed


def put_back_take(folder, stem, relative, now):
    """Moves the files of `stem` into a new folder under takes/, when there are any, then the files of the take in
    folder `relative` into their place, and removes that folder. Returns (the new folder or None, the moves as
    (from, to) paths). When anything fails, the moves made are undone and the error raised."""
    moves, archived = [], None
    try:
        names = _stem_files(folder, stem)
        if names:
            archived = _take_folder(folder, stem, now)
        for name in names:
            _move(os.path.join(folder, name), os.path.join(folder, archived, name), moves)
        source = os.path.join(folder, relative)
        for name in os.listdir(source):
            _move(os.path.join(source, name), os.path.join(folder, name), moves)
        os.rmdir(source)
    except OSError:
        undo_moves(folder, moves, archived)
        raise
    return archived, moves


def _move(source, target, moves):
    shutil.move(source, target)
    moves.append((source, target))


def undo_moves(folder, moves, archived):
    """Moves each (from, to) of `moves` back, the last first, recreating the folders they left; then removes the
    takes/ folder `archived` once it is empty."""
    for source, target in reversed(moves):
        os.makedirs(os.path.dirname(source), exist_ok=True)
        shutil.move(target, source)
    if archived and os.path.isdir(os.path.join(folder, archived)) and not os.listdir(os.path.join(folder, archived)):
        os.rmdir(os.path.join(folder, archived))


def _save_frame(path, image):
    if getattr(image, "ndim", 0) == 4 and image.shape[0] == 1:
        image = image[0]
    array = (image[..., :3].clamp(0, 1) * 255).round().to(torch.uint8).cpu().numpy()
    with atomic_io.atomic_write_path(path, suffix=".tmp.png") as tmp_path:
        Image.fromarray(array).save(tmp_path, format="PNG")


def _load_frame(path):
    if not os.path.exists(path):
        return None
    with Image.open(path) as image:
        array = np.asarray(image.convert("RGB"), dtype=np.float32) / 255.0
    return torch.from_numpy(array)[None]


def save_first_frame(folder, entry, image):
    _save_frame(os.path.join(folder, entry["stem"] + "_first.png"), image)


def load_first_frame(folder, entry):
    return _load_frame(os.path.join(folder, entry["stem"] + "_first.png"))


def save_first_guide_frame(folder, entry, image):
    """The first played frame of a fresh segment's raw 24 fps latent decode, before any upscale or grade."""
    _save_frame(os.path.join(folder, entry["stem"] + "_first_guide.png"), image)


def load_first_guide_frame(folder, entry):
    return _load_frame(os.path.join(folder, entry["stem"] + "_first_guide.png"))


def has_first_guide_frame(folder, entry):
    return os.path.isfile(os.path.join(folder, entry["stem"] + "_first_guide.png"))


def save_last_frame(folder, entry, image):
    _save_frame(os.path.join(folder, entry["stem"] + "_last.png"), image)


def load_last_frame(folder, entry):
    return _load_frame(os.path.join(folder, entry["stem"] + "_last.png"))


def save_guide_frame(folder, entry, image):
    """The last played frame of the latent the next box carries, before any upscale or grade."""
    _save_frame(os.path.join(folder, entry["stem"] + "_guide.png"), image)


def load_continuation_frame(folder, entry):
    """The image a continuing box is guided to start from: the saved guide frame, else the finished last frame."""
    guide = _load_frame(os.path.join(folder, entry["stem"] + "_guide.png"))
    return guide if guide is not None else load_last_frame(folder, entry)


def has_guide_frame(folder, entry):
    return os.path.isfile(os.path.join(folder, entry["stem"] + "_guide.png"))


def memory_frames_path(folder, entry):
    return os.path.join(folder, entry["stem"] + MEMORY_FRAMES_SUFFIX)


def save_memory_frames(folder, entry, frames):
    """Cache raw 24 fps keyframes (17-frame boundaries, 2 fps samples, and closing played frame) in
    `<stem>_mem.zip` so downstream visual memory can feed Qwen3-VL without re-decoding the H3 video VAE."""
    if frames is None or getattr(frames, "ndim", 0) != 4 or frames.shape[0] < 1:
        return None
    end_idx = min(int(frames.shape[0]), int(entry.get("context_frames") or 0) + max(1, played_frames(entry)))
    if end_idx < 1:
        return None
    picks = sorted(set(range(0, end_idx, 17)) | set(range(0, end_idx, 12)) | {end_idx - 1})
    return save_memory_frames_map(folder, entry, {idx: frames[idx] for idx in picks})


def save_memory_frames_map(folder, entry, frame_map):
    """Atomically write an `{index: frame_or_jpeg_bytes}` mapping into `<stem>_mem.zip`."""
    if not frame_map:
        return None
    path = memory_frames_path(folder, entry)
    os.makedirs(folder, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=folder, prefix=f".{entry['stem']}_mem.", suffix=".tmp")
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_STORED) as zf:
            for idx in sorted(frame_map):
                item = frame_map[idx]
                if isinstance(item, (bytes, bytearray)):
                    zf.writestr(f"{int(idx):06d}.jpg", bytes(item))
                    continue
                if isinstance(item, torch.Tensor):
                    array = (item[..., :3].float().clamp(0, 1) * 255).round().to(torch.uint8).cpu().numpy()
                else:
                    arr = np.asarray(item)[..., :3]
                    if arr.dtype != np.uint8:
                        arr = np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
                    array = arr
                buf = io.BytesIO()
                Image.fromarray(array).save(buf, format="JPEG", quality=95, subsampling=0)
                zf.writestr(f"{int(idx):06d}.jpg", buf.getvalue())
        _replace_with_retry(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return path


def load_memory_frames(folder, entry, indices):
    """Load exact cached raw frame `indices` from `<stem>_mem.zip` as float32 `[K, H, W, 3]`, or None."""
    if not indices:
        return None
    path = memory_frames_path(folder, entry)
    if not os.path.isfile(path):
        return None
    names = [f"{int(idx):06d}.jpg" for idx in indices]
    try:
        with zipfile.ZipFile(path, "r") as zf:
            available = set(zf.namelist())
            if not all(name in available for name in names):
                return None
            decoded = []
            for name in names:
                with Image.open(io.BytesIO(zf.read(name))) as image:
                    decoded.append(np.asarray(image.convert("RGB"), dtype=np.float32) / 255.0)
        return torch.from_numpy(np.stack(decoded, axis=0))
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        return None


def overlap_video_path(folder, entry):
    overlap = (entry.get("video") or {}).get("overlap")
    filename = overlap["file"] if isinstance(overlap, dict) and overlap.get("file") else entry["stem"] + OVERLAP_SUFFIX
    return os.path.join(folder, filename)


def has_overlap_video(folder, entry):
    return os.path.isfile(overlap_video_path(folder, entry))


def has_segment_latents(folder, entry):
    if not isinstance(entry, dict) or not entry.get("stem"):
        return False
    if entry.get("imported"):
        return False
    return os.path.exists(_latent_path(folder, entry))


def has_segment_media(folder, entry):
    """True when `entry` has its saved video on disk plus either H3 latents or an imported segment file."""
    if not isinstance(entry, dict) or not entry.get("stem"):
        return False
    video = entry.get("video")
    if not isinstance(video, dict) or not video.get("file"):
        return False
    if not os.path.isfile(os.path.join(folder, video["file"])):
        return False
    if has_segment_latents(folder, entry):
        return True
    return bool(entry.get("imported")) and os.path.exists(_latent_path(folder, entry))
