"""Stacks: a clip with several videos or non-destructive edits composited into one, which the full video and "so far"
play in its place.

The picture blends legacy video layers by the switch's fade weights and applies active non-stale patches (single-pass
fast path when an unfaded full-clip AI patch applies, otherwise YUV 4:2:0 fade blending, trim slicing, source_take
resolution, or freeze-frame holds) at the main video's size, colour space, and frame rate; the sound follows the active
audio mode. A stack is saved as `stack@<clip id>` and rebuilt only when its sources or edit metadata change."""

import bisect
import contextlib
import copy
import datetime
import hashlib
import json
import math
import os
import re
import tempfile
from collections import OrderedDict
from fractions import Fraction

import av
import numpy as np
import torch
from comfy_api.latest._input_impl.video_types import set_video_color_properties
from PIL import Image, ImageFilter, ImageOps
from safetensors import safe_open

from . import audio_retime, cut_transitions, layers, media, patches, shot_preview, store, timing
from . import timeline as rules
from .timing import FPS

AUDIO_MODE_ALIASES = {"preserve_source": "keep_original"}
PATCH_AUDIO_CROSSFADE_SECONDS = 0.020
STACK_FORMAT_VERSION = 5


def normalize_audio_mode(mode: str | None) -> str:
    """Normalize audio_mode values (mapping legacy 'preserve_source' to 'keep_original')."""
    if mode is None:
        return "keep_original"
    return AUDIO_MODE_ALIASES.get(mode, mode)


def stem(clip_id):
    """The stack's file stem, unique the way bridges.stem is."""
    if re.fullmatch(r"[a-z0-9]{1,40}", clip_id):
        return f"stack@{clip_id}"
    return "stack@_" + hashlib.sha1(clip_id.encode("utf-8")).hexdigest()[:12]


def head_handle_frames(entry: dict | None) -> int:
    """Return baked pre-cut head handle frames for a stacked entry (0 for unstacked or legacy stacks)."""
    if not isinstance(entry, dict) or not entry.get("stack"):
        return 0
    return max(0, int(entry.get("trim_head_handle") or 0))


def tail_handle_frames(entry: dict | None) -> int:
    """Return baked post-cut tail handle frames for a stacked entry (0 for unstacked or legacy stacks)."""
    if not isinstance(entry, dict) or not entry.get("stack"):
        return 0
    return max(0, int(entry.get("trim_tail_handle") or 0))


def _box_freeze(timeline, index: int):
    freeze_list = getattr(timeline, "freeze", None) or []
    return freeze_list[index] if index < len(freeze_list) else None


def _box_speed(timeline, index: int) -> float:
    if _box_freeze(timeline, index) is not None:
        return rules.DEFAULT_CLIP_SPEED
    speed_list = getattr(timeline, "speed", None) or []
    if index < len(speed_list) and speed_list[index] is not None:
        return float(speed_list[index])
    return rules.DEFAULT_CLIP_SPEED


def _box_reverse(timeline, index: int) -> bool:
    if _box_freeze(timeline, index) is not None:
        return False
    rev_list = getattr(timeline, "reverse", None) or []
    return bool(rev_list[index]) if index < len(rev_list) else False


def _box_audio_pitch_preserve(timeline, index: int) -> bool:
    flag_list = getattr(timeline, "audio_pitch_preserve", None) or []
    if index < len(flag_list) and flag_list[index] is not None:
        return bool(flag_list[index])
    return True


def _is_retimed(timeline, index: int) -> bool:
    if _box_freeze(timeline, index) is not None:
        return False
    return _box_speed(timeline, index) != rules.DEFAULT_CLIP_SPEED or _box_reverse(timeline, index)


def _box_source_take(timeline, index: int):
    st_list = getattr(timeline, "source_take", None) or []
    return st_list[index] if index < len(st_list) else None


def _box_audio_source_take(timeline, index: int):
    ast_list = getattr(timeline, "audio_source_take", None) or []
    return ast_list[index] if index < len(ast_list) else None


def _box_patches(timeline, index: int) -> list[dict]:
    p_list = getattr(timeline, "patches", None) or []
    return p_list[index] if index < len(p_list) else []


def _box_trim(timeline, index: int) -> tuple[int, int, int]:
    """Return `(trim_in, trim_end, base_frames)` in clip-local 24fps coordinates."""
    freeze = _box_freeze(timeline, index)
    base_frames = freeze["frames"] if isinstance(freeze, dict) else rules.played_frames(timeline, index)
    ti_list = getattr(timeline, "trim_in", None) or []
    to_list = getattr(timeline, "trim_out", None) or []
    trim_in = int(ti_list[index] or 0) if index < len(ti_list) else 0
    trim_out = to_list[index] if index < len(to_list) else None
    trim_end = base_frames if trim_out is None else min(base_frames, int(trim_out))
    return trim_in, trim_end, base_frames


def _trim_handle_margins(
    trim_in: int,
    trim_end: int,
    base_frames: int,
    *,
    freeze=None,
    retimed: bool = False,
) -> tuple[int, int]:
    """Return bounded `(trim_head_handle, trim_tail_handle)` margins for trimmed, non-frozen, non-retimed clips."""
    if freeze is not None or retimed:
        return 0, 0
    cap = cut_transitions.MAX_AUDIO_RANGE_PAD
    head = min(max(0, int(trim_in)), cap)
    tail = min(max(0, int(base_frames) - int(trim_end)), cap)
    return head, tail


def has_clip_edits(timeline, index: int) -> bool:
    """Whether box `index` carries any non-destructive clip-edits-1 transform requiring compositing."""
    if not 0 <= index < len(timeline.boxes):
        return False
    if _box_freeze(timeline, index) is not None:
        return True
    if _is_retimed(timeline, index) or not _box_audio_pitch_preserve(timeline, index):
        return True
    if _box_source_take(timeline, index) is not None:
        return True
    if _box_audio_source_take(timeline, index) is not None:
        return True
    trim_in, trim_end, base_frames = _box_trim(timeline, index)
    if trim_in > 0 or trim_end < base_frames:
        return True
    return any(not p.get("bypass", False) for p in _box_patches(timeline, index))


def clip_edits_preserve_audio_tail(
    timeline,
    index: int,
    context_frames: int,
    *,
    expected_played_frames: int | None = None,
) -> bool:
    """Whether non-destructive clip-edits-1 settings on box `index` preserve played duration and outgoing audio tail.

    Returns True when the clip has no freeze hold, no speed/reverse retiming, no `source_take` or
    `audio_source_take` override, `trim_in == 0`, `trim_end` matches the clip's unedited played duration
    (and `expected_played_frames` when supplied), and no active non-bypassed patch overlaps
    `[tail_start_clip, trim_end)` (accounting for `snapped_start`/`snapped_end`, `continue_to_end`,
    and `< patches.GRID_BASE` suffix snapping on `ai_chunk`/`keyframe_chunk` patches).
    """
    if not 0 <= index < len(timeline.boxes):
        return False
    if _box_freeze(timeline, index) is not None:
        return False
    if _is_retimed(timeline, index):
        return False
    if _box_source_take(timeline, index) is not None:
        return False
    if _box_audio_source_take(timeline, index) is not None:
        return False
    trim_in, trim_end, base_frames = _box_trim(timeline, index)
    if trim_in != 0 or trim_end != base_frames:
        return False
    if expected_played_frames is not None and trim_end != int(expected_played_frames):
        return False
    tail_start_clip = max(0, trim_end - max(0, int(context_frames)))
    for patch in _box_patches(timeline, index):
        if not isinstance(patch, dict):
            return False
        if patch.get("bypass", False):
            continue
        p_in = patch.get("in_frame")
        p_out = patch.get("out_frame")
        if p_in is None or p_out is None:
            return False
        eff_in = int(p_in)
        eff_out = int(p_out)
        snapped_start = patch.get("snapped_start")
        if snapped_start is not None:
            eff_in = min(eff_in, int(snapped_start))
        snapped_end = patch.get("snapped_end")
        if snapped_end is not None:
            eff_out = max(eff_out, int(snapped_end))
        if patch.get("kind") in ("ai_chunk", "keyframe_chunk"):
            if patch.get("exit_mode") == "continue_to_end" or (trim_end - eff_out) < patches.GRID_BASE:
                eff_out = trim_end
        if eff_out > tail_start_clip and eff_in < trim_end:
            return False
    return True


class TakeIndex:
    """Lazy request-scoped index of archived takes in `folder`, mapping `created` -> `(take_dir, entry)`.

    Scans `takes.saved_takes(folder)` at most once on the first archived-take lookup and preserves
    exact `saved_takes` tie-breaking order (newest folder first)."""

    def __init__(self, folder: str | None, *, cancelled=None):
        self.folder = folder
        self._cancelled = cancelled
        self._by_created: dict | None = None
        self._saved: list | None = None

    def saved_items(self) -> list:
        if self._saved is None:
            from . import takes
            kwargs = {"cancelled": self._cancelled} if self._cancelled is not None else {}
            self._saved = takes.saved_takes(self.folder, **kwargs)
        return self._saved

    def find(self, created_id: str | None) -> tuple[str, dict] | None:
        if not created_id or not self.folder:
            return None
        if self._by_created is None:
            by_created: dict = {}
            for item in self.saved_items():
                entry = item.get("entry") if isinstance(item, dict) else None
                if not isinstance(entry, dict):
                    continue
                created = entry.get("created")
                if created and isinstance(created, (str, int, float)) and created not in by_created:
                    by_created[created] = (os.path.join(self.folder, item["folder"]), entry)
            self._by_created = by_created
        return self._by_created.get(created_id)


def _find_take_by_created(
    folder: str,
    manifest: dict | None,
    created_id: str | None,
    take_index: TakeIndex | None = None,
) -> tuple[str, dict] | None:
    """Locate an immutable take by its `created` timestamp across active manifest sections first, then `takes/`."""
    if not created_id:
        return None
    if manifest:
        for section in ("segments", "patches", "layers"):
            for entry in manifest.get(section) or []:
                if isinstance(entry, dict) and entry.get("created") == created_id:
                    return folder, entry
    if folder:
        if take_index is not None and take_index.folder == folder:
            return take_index.find(created_id)
        from . import takes
        for item in takes.saved_takes(folder):
            entry = item.get("entry") if isinstance(item, dict) else None
            if isinstance(entry, dict) and entry.get("created") == created_id:
                return os.path.join(folder, item["folder"]), entry
    return None


def _resolve_base_entry(
    folder: str,
    timeline,
    manifest: dict | None,
    index: int,
    take_index: TakeIndex | None = None,
) -> tuple[str, dict] | None:
    """Resolve `(entry_dir, entry)` for clip `index`'s base footage (native segment, `source_take`, or `freeze`)."""
    freeze = _box_freeze(timeline, index)
    if freeze is not None:
        return _find_take_by_created(folder, manifest, freeze.get("source_take"), take_index=take_index)
    source_take = _box_source_take(timeline, index)
    if source_take is not None:
        return _find_take_by_created(folder, manifest, source_take, take_index=take_index)
    clip_id = timeline.boxes[index].id
    segments = (manifest or {}).get("segments") or []
    found = next((e for e in segments if isinstance(e, dict) and store.box_of(e) == clip_id), None)
    if found is not None:
        return folder, found
    fallback = next(
        (e for e in segments if isinstance(e, dict) and e.get("index") == index + 1 and store.box_of(e) in (None, clip_id)),
        None,
    )
    return (folder, fallback) if fallback is not None else None


def _resolve_audio_base_entry(
    folder: str,
    timeline,
    manifest: dict | None,
    index: int,
    base_pair: tuple[str, dict] | None = None,
    take_index: TakeIndex | None = None,
    *,
    fallback_to_base: bool = True,
) -> tuple[str, dict] | None:
    """Resolve `(entry_dir, entry)` for clip `index`'s base audio (`audio_source_take` when present & found, else video base).

    When `fallback_to_base` is False and `audio_source_take` is set but missing, returns None instead of falling back
    to the visual base entry.
    """
    audio_source_take = _box_audio_source_take(timeline, index)
    if audio_source_take is not None:
        found = _find_take_by_created(folder, manifest, audio_source_take, take_index=take_index)
        if found is not None or not fallback_to_base:
            return found
    if base_pair is not None:
        return base_pair
    return _resolve_base_entry(folder, timeline, manifest, index, take_index=take_index)


def _resolve_patch_entry(
    folder: str,
    manifest: dict | None,
    patch: dict,
    take_index: TakeIndex | None = None,
) -> tuple[str, dict] | None:
    """Resolve `(entry_dir, entry)` for a patch via pinned `source_take` or active `manifest['patches']`."""
    pinned = patch.get("source_take")
    if pinned:
        return _find_take_by_created(folder, manifest, pinned, take_index=take_index)
    patch_id = patch.get("id")
    for entry in (manifest or {}).get("patches") or []:
        if isinstance(entry, dict) and entry.get("patch") == patch_id:
            return folder, entry
    return None


def _active_patches(
    folder: str,
    timeline,
    manifest: dict | None,
    index: int,
    main_entry: dict | None,
    take_index: TakeIndex | None = None,
) -> list[tuple[dict, str | None, dict | None]]:
    """Return active, non-stale `(patch, patch_dir, patch_entry)` tuples for clip `index` in `box.patches` order."""
    active_base_created = (main_entry or {}).get("created")
    result = []
    for patch in _box_patches(timeline, index):
        if patch.get("bypass", False):
            continue
        kind = patch.get("kind")
        audio_mode = normalize_audio_mode(patch.get("audio_mode"))
        if kind == "audio_patch" and audio_mode in ("mute", "duck"):
            result.append((patch, None, None))
            continue
        found = _resolve_patch_entry(folder, manifest, patch, take_index=take_index)
        if found is None:
            continue
        patch_dir, patch_entry = found
        if patches.is_stale_ai_patch(patch, patch_entry, active_base_created):
            continue
        if kind in ("ai_chunk", "keyframe_chunk", "take"):
            video = patch_entry.get("video")
            if not video or not os.path.isfile(os.path.join(patch_dir, video["file"])):
                continue
        elif kind == "audio_patch" and audio_mode == "ai_audio_only":
            if not store.has_segment_latents(patch_dir, patch_entry):
                continue
        result.append((patch, patch_dir, patch_entry))
    return result


def _patch_origin_frame(patch_entry: dict | None, *, base_context_frames: int = 0) -> int:
    """Clip-local frame index corresponding to frame 0 of `patch_entry`'s video/audio file."""
    if not isinstance(patch_entry, dict):
        return 0
    if "patch_origin_frame" in patch_entry and patch_entry["patch_origin_frame"] is not None:
        return int(patch_entry["patch_origin_frame"])
    tl = patch_entry.get("timeline") or {}
    win = (
        patch_entry.get("patch_window")
        or patch_entry.get("audio_window")
        or tl.get("patch_window")
        or tl.get("audio_window")
    )
    if isinstance(win, dict) and not win.get("is_full_clip", True):
        out_start = int(win.get("output_start_l") or 0)
        raw_ctx = win.get("context_frames")
        base_ctx = int(base_context_frames or 0) if raw_ctx is None else int(raw_ctx)
        return max(0, out_start - base_ctx)
    return 0


def _is_full_clip_patch(patch_entry: dict | None, played: int) -> bool:
    if not isinstance(patch_entry, dict):
        return False
    tl = patch_entry.get("timeline") or {}
    win = (
        patch_entry.get("patch_window")
        or patch_entry.get("audio_window")
        or tl.get("patch_window")
        or tl.get("audio_window")
    )
    if isinstance(win, dict) and "is_full_clip" in win:
        return bool(win["is_full_clip"])
    return _patch_origin_frame(patch_entry) == 0 and store.played_frames(patch_entry) >= played


def _patch_weight(patch: dict, frame_time: float) -> float:
    """Linear fade weight in `[0, 1]` for `patch` at base-clip 24fps time `frame_time`, strictly inside `[in, out)`."""
    p_in, p_out = float(patch["in_frame"]), float(patch["out_frame"])
    if frame_time < p_in or frame_time >= p_out:
        return 0.0
    w = 1.0
    fade_in = int(patch.get("fade_in") or 0)
    if fade_in > 0 and frame_time < p_in + fade_in:
        w = min(w, (frame_time - p_in + 1.0) / (fade_in + 1.0))
    fade_out = int(patch.get("fade_out") or 0)
    if fade_out > 0 and frame_time >= p_out - fade_out:
        w = min(w, (p_out - frame_time) / (fade_out + 1.0))
    return max(0.0, min(1.0, w))


def _switch(timeline, index, switch):
    if switch is not None:
        return switch
    clip_id = timeline.boxes[index].id
    return timeline.switches.get(clip_id)


def _used(clip_id, switch):
    """The videos a switch plays, the main one first."""
    if switch is None:
        return [clip_id]
    sound = [switch["sound"]] if switch["sound"] != "screen" else []
    return list(dict.fromkeys([clip_id, *(cut["to"] for cut in switch["cuts"]), *sound]))


def _file_stamp(directory: str, entry: dict | None, *, require_latents: bool = True, require_video: bool = True):
    if entry is None:
        return None
    video = entry.get("video")
    video_stamp = None
    if isinstance(video, dict) and video.get("file"):
        path = os.path.join(directory, video["file"])
        if not os.path.isfile(path):
            return None
        stat = os.stat(path)
        video_stamp = [stat.st_size, stat.st_mtime_ns, video.get("fps")]
    elif require_video:
        return None
    has_latents = store.has_segment_latents(directory, entry)
    if require_latents and not has_latents:
        return None
    lat_stamp = store.latent_stamp(directory, entry) if has_latents else None
    if video_stamp is None and lat_stamp is None:
        return None
    return [
        entry["stem"],
        entry.get("created"),
        video_stamp,
        lat_stamp,
        entry.get("context_frames", 0),
    ]


def _spatial_mask_file_stamp(file_desc):
    size = mtime_ns = None
    if isinstance(file_desc, dict):
        try:
            mask_path = shot_preview.resolve_patch_mask_path(file_desc)
            st = os.stat(mask_path)
            size, mtime_ns = st.st_size, st.st_mtime_ns
        except (OSError, ValueError):
            pass
    return [file_desc, size, mtime_ns]


def _spatial_mask_stamp(spatial_mask: dict | None):
    if not isinstance(spatial_mask, dict):
        return None
    file_desc = spatial_mask.get("file")
    _, size, mtime_ns = _spatial_mask_file_stamp(file_desc)
    kf_stamps = None
    raw_kfs = spatial_mask.get("keyframes")
    if isinstance(raw_kfs, list) and raw_kfs:
        kf_stamps = [
            [
                kf.get("frame"),
                float(kf.get("tx", 0.0)),
                float(kf.get("ty", 0.0)),
                float(kf.get("sx", 1.0)),
                float(kf.get("sy", 1.0)),
                float(kf.get("rot_deg", 0.0)),
                _spatial_mask_file_stamp(kf.get("file")) if kf.get("file") is not None else None,
            ]
            for kf in raw_kfs
            if isinstance(kf, dict)
        ]
    return [
        file_desc,
        size,
        mtime_ns,
        spatial_mask.get("feather_px", 0),
        bool(spatial_mask.get("invert", False)),
        spatial_mask.get("bbox"),
        spatial_mask.get("dilation_px"),
        kf_stamps,
    ]


def patch_raw_latent_eligible(
    patch: dict | None,
    start_frame: int,
    end_frame: int,
    *,
    allowed_kinds: tuple[str, ...] = ("ai_chunk", "keyframe_chunk"),
    allowed_audio_modes: tuple[str, ...] | None = None,
) -> bool:
    """Return True when raw patch latents may safely substitute for composited frames across `[start_frame, end_frame)`.

    Rejects any patch with an active `spatial_mask`, an overlapping temporal fade, unsupported kind/audio_mode,
    or incomplete coverage of the requested frame span.
    """
    if not isinstance(patch, dict):
        return False
    if patch.get("kind") not in allowed_kinds:
        return False
    if patch.get("spatial_mask") is not None:
        return False
    if allowed_audio_modes is not None and normalize_audio_mode(patch.get("audio_mode")) not in allowed_audio_modes:
        return False
    in_frame = patch.get("in_frame")
    out_frame = patch.get("out_frame")
    if in_frame is None or out_frame is None:
        return False
    start_f = int(start_frame)
    end_f = int(end_frame)
    if end_f <= start_f:
        return False
    in_f = int(in_frame)
    out_f = int(out_frame)
    if in_f > start_f or out_f < end_f:
        return False
    fade_in = int(patch.get("fade_in") or 0)
    fade_out = int(patch.get("fade_out") or 0)
    if fade_in < 0 or fade_out < 0:
        return False
    if fade_in > 0 and in_f + fade_in > start_f:
        return False
    if fade_out > 0 and out_f - fade_out < end_f:
        return False
    return True


VISUAL_PATCH_KINDS = ("ai_chunk", "keyframe_chunk", "take")


def patch_digest_record(
    patch: dict,
    patch_entry: dict | None = None,
    *,
    bound_keys: tuple[str, str] = ("in_frame", "out_frame"),
    include_source_take: bool = True,
) -> dict:
    """Build a normalized digest entry for `patch`, attaching `spatial_mask` only when set to preserve
    digest backward compatibility for unmasked patches."""
    in_key, out_key = bound_keys
    record = {
        "id": patch.get("id"),
        "kind": patch.get("kind"),
        in_key: patch["in_frame"],
        out_key: patch["out_frame"],
        "fade_in": int(patch.get("fade_in") or 0),
        "fade_out": int(patch.get("fade_out") or 0),
        "audio_mode": normalize_audio_mode(patch.get("audio_mode")),
        "gain_db": patch.get("gain_db"),
        "created": (patch_entry or {}).get("created"),
    }
    if include_source_take:
        record["source_take"] = patch.get("source_take")
    spatial_mask = patch.get("spatial_mask")
    if spatial_mask is not None:
        record["spatial_mask"] = _spatial_mask_stamp(spatial_mask)
    return record


def visual_patch_stamp_record(patch: dict, patch_dir: str | None, patch_entry: dict | None) -> dict:
    """Build a deterministic patch digest record with on-disk file stamp for visual memory and still pins."""
    record = patch_digest_record(patch, patch_entry)
    file_stamp = (
        _file_stamp(patch_dir, patch_entry, require_latents=False, require_video=False)
        if (patch_dir and patch_entry is not None)
        else None
    )
    if file_stamp is not None:
        record["file_stamp"] = file_stamp
    return record


def _affine_mask_coefficients(
    width: int,
    height: int,
    tx: float,
    ty: float,
    sx: float,
    sy: float,
    rot_deg: float,
) -> tuple[float, float, float, float, float, float]:
    """Inverse affine matrix `(a, b, c, d, e, f)` for Pillow `Image.Transform.AFFINE` mapping
    output `(x_out, y_out)` -> input `(x_in, y_in)` about the image center."""
    cx, cy = width / 2.0, height / 2.0
    theta = math.radians(rot_deg)
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    ox = cx + tx
    oy = cy + ty
    a = cos_t / sx
    b = sin_t / sx
    c = cx - (cos_t * ox + sin_t * oy) / sx
    d = -sin_t / sy
    e = cos_t / sy
    f = cy - (-sin_t * ox + cos_t * oy) / sy
    return (a, b, c, d, e, f)


def _dilate_mask_array(arr: np.ndarray, radius: int) -> np.ndarray:
    """Separable 2D morphological max-dilation with square radius `radius`."""
    if radius <= 0:
        return arr
    padded_y = np.pad(arr, ((radius, radius), (0, 0)), mode="constant", constant_values=0)
    win_y = np.lib.stride_tricks.sliding_window_view(padded_y, 2 * radius + 1, axis=0)
    dilated_y = win_y.max(axis=-1)
    padded_x = np.pad(dilated_y, ((0, 0), (radius, radius)), mode="constant", constant_values=0)
    win_x = np.lib.stride_tricks.sliding_window_view(padded_x, 2 * radius + 1, axis=1)
    return win_x.max(axis=-1)


EVALUATED_MASK_CACHE_MAX_ENTRIES = 16


def _get_lru_bucket(cache: dict, bucket_key: str) -> OrderedDict:
    bucket = cache.get(bucket_key)
    if not isinstance(bucket, OrderedDict):
        bucket = OrderedDict()
        cache[bucket_key] = bucket
    return bucket


def _lru_get(bucket: OrderedDict, key):
    if key in bucket:
        bucket.move_to_end(key)
        return bucket[key]
    return None


def _lru_put(
    bucket: OrderedDict,
    key,
    value,
    max_entries: int = EVALUATED_MASK_CACHE_MAX_ENTRIES,
) -> None:
    bucket[key] = value
    bucket.move_to_end(key)
    while len(bucket) > max_entries:
        bucket.popitem(last=False)


def _resolve_spatial_mask_key(
    spatial_mask: dict,
    width: int,
    height: int,
    frame: float | None = None,
    *,
    apply_feather: bool = True,
    apply_dilation: bool = False,
    ordered_keyframes: list[dict] | tuple[dict, ...] | None = None,
    image_cache: dict | None = None,
) -> tuple[dict, str, tuple]:
    """Resolve the active mask path and exact transform/filter cache key tuple."""
    resolved = patches.resolve_spatial_mask_at_frame(
        spatial_mask,
        frame,
        ordered_keyframes=ordered_keyframes,
    )
    file_ref = resolved["file"]
    if image_cache is not None and isinstance(file_ref, dict):
        path_key = (
            file_ref.get("filename"),
            "" if file_ref.get("subfolder") is None else file_ref.get("subfolder"),
            "output" if file_ref.get("type") is None else file_ref.get("type"),
        )
        path_cache = image_cache.get("_path_cache")
        if not isinstance(path_cache, dict):
            path_cache = {}
            image_cache["_path_cache"] = path_cache
        mask_path = path_cache.get(path_key)
        if mask_path is None:
            mask_path = shot_preview.resolve_patch_mask_path(file_ref)
            path_cache[path_key] = mask_path
    else:
        mask_path = shot_preview.resolve_patch_mask_path(file_ref)
    tx = float(resolved["tx"])
    ty = float(resolved["ty"])
    sx = float(resolved["sx"])
    sy = float(resolved["sy"])
    rot_deg = float(resolved["rot_deg"])
    invert = bool(spatial_mask.get("invert"))
    dilation_px = float(spatial_mask.get("dilation_px") or 0.0) if apply_dilation else 0.0
    feather_px = float(spatial_mask.get("feather_px") or 0.0) if apply_feather else 0.0
    eval_key = (
        mask_path,
        width,
        height,
        tx,
        ty,
        sx,
        sy,
        rot_deg,
        invert,
        dilation_px,
        feather_px,
    )
    return resolved, mask_path, eval_key


def evaluate_spatial_mask_luma(
    spatial_mask: dict,
    width: int,
    height: int,
    frame: float | None = None,
    *,
    apply_feather: bool = True,
    apply_dilation: bool = False,
    _image_cache: dict | None = None,
    _ordered_keyframes: list[dict] | tuple[dict, ...] | None = None,
    _resolved_params: tuple[dict, str, tuple] | None = None,
    _copy_cached: bool = True,
) -> Image.Image:
    """Evaluate a patch `spatial_mask` at clip-local `frame` and size `(width, height)` as an 8-bit `L` image."""
    if _resolved_params is None:
        resolved, mask_path, eval_key = _resolve_spatial_mask_key(
            spatial_mask,
            width,
            height,
            frame=frame,
            apply_feather=apply_feather,
            apply_dilation=apply_dilation,
            ordered_keyframes=_ordered_keyframes,
            image_cache=_image_cache,
        )
    else:
        resolved, mask_path, eval_key = _resolved_params

    luma_cache = _get_lru_bucket(_image_cache, "_luma_cache") if _image_cache is not None else None
    if luma_cache is not None:
        cached_luma = _lru_get(luma_cache, eval_key)
        if cached_luma is not None:
            return cached_luma.copy() if _copy_cached else cached_luma

    cache_key = (mask_path, width, height)
    mask_img = _image_cache.get(cache_key) if _image_cache is not None else None
    if mask_img is None:
        with Image.open(mask_path) as src:
            mask_img = ImageOps.exif_transpose(src).convert("L")
        if mask_img.size != (width, height):
            mask_img = mask_img.resize((width, height), resample=Image.Resampling.BILINEAR)
        if _image_cache is not None:
            _image_cache[cache_key] = mask_img

    tx = resolved["tx"]
    ty = resolved["ty"]
    sx = resolved["sx"]
    sy = resolved["sy"]
    rot_deg = resolved["rot_deg"]
    is_identity = (tx == 0.0 and ty == 0.0 and sx == 1.0 and sy == 1.0 and rot_deg == 0.0)
    if not is_identity:
        coeffs = _affine_mask_coefficients(width, height, tx, ty, sx, sy, rot_deg)
        mask_img = mask_img.transform(
            (width, height),
            Image.Transform.AFFINE,
            coeffs,
            resample=Image.Resampling.BILINEAR,
            fillcolor=0,
        )
    elif _image_cache is not None:
        mask_img = mask_img.copy()

    if spatial_mask.get("invert"):
        mask_img = ImageOps.invert(mask_img)

    if apply_dilation:
        dilation_px = float(spatial_mask.get("dilation_px") or 0.0)
        if dilation_px > 0.0:
            radius = int(math.ceil(dilation_px))
            dilated = _dilate_mask_array(np.asarray(mask_img, dtype=np.uint8), radius)
            mask_img = Image.fromarray(dilated, mode="L")

    if apply_feather:
        feather_px = float(spatial_mask.get("feather_px") or 0.0)
        if feather_px > 0.0:
            mask_img = mask_img.filter(ImageFilter.GaussianBlur(radius=feather_px))

    if luma_cache is not None:
        _lru_put(luma_cache, eval_key, mask_img)
        return mask_img.copy() if _copy_cached else mask_img

    return mask_img


def _load_spatial_mask_yuv420(
    spatial_mask: dict,
    width: int,
    height: int,
    *,
    frame: float | None = None,
    _image_cache: dict | None = None,
    _ordered_keyframes: list[dict] | tuple[dict, ...] | None = None,
) -> np.ndarray:
    """Load a patch spatial_mask PNG, apply per-frame affine transform, invert, and Gaussian feathering,
    and pack into 4:2:0 `[H * 3 // 2, W]` float32 alpha."""
    resolved_params = _resolve_spatial_mask_key(
        spatial_mask,
        width,
        height,
        frame=frame,
        apply_feather=True,
        apply_dilation=False,
        ordered_keyframes=_ordered_keyframes,
        image_cache=_image_cache,
    )
    eval_key = resolved_params[2]
    yuv_cache = _get_lru_bucket(_image_cache, "_yuv420_cache") if _image_cache is not None else None
    if yuv_cache is not None:
        cached_yuv = _lru_get(yuv_cache, eval_key)
        if cached_yuv is not None:
            return cached_yuv

    mask_img = evaluate_spatial_mask_luma(
        spatial_mask,
        width,
        height,
        frame=frame,
        apply_feather=True,
        apply_dilation=False,
        _image_cache=_image_cache,
        _ordered_keyframes=_ordered_keyframes,
        _resolved_params=resolved_params,
        _copy_cached=False,
    )
    alpha_y = np.asarray(mask_img, dtype=np.float32) * (1.0 / 255.0)
    # Exact 2x2 box average for 4:2:0 chroma subsampling: zero-alpha 2x2 blocks stay strictly 0.0 in U/V.
    alpha_uv = (
        alpha_y[0:height:2, 0:width:2]
        + alpha_y[0:height:2, 1:width:2]
        + alpha_y[1:height:2, 0:width:2]
        + alpha_y[1:height:2, 1:width:2]
    ) * 0.25
    packed = np.concatenate((alpha_y.reshape(-1), alpha_uv.reshape(-1), alpha_uv.reshape(-1)))
    packed = packed.reshape((height * 3 // 2, width))
    if yuv_cache is not None:
        packed.setflags(write=False)
        _lru_put(yuv_cache, eval_key, packed)
    return packed


def _blend_patch_yuv(
    picture: np.ndarray,
    incoming: np.ndarray,
    weight: float,
    spatial_alpha: np.ndarray | None = None,
) -> np.ndarray:
    """Blend `incoming` over `picture` in native packed 4:2:0 YUV using temporal `weight` and optional `spatial_alpha`."""
    if spatial_alpha is None:
        return (
            incoming
            if weight >= 1.0
            else picture.astype(np.float32) * (1.0 - weight) + incoming.astype(np.float32) * weight
        )
    alpha = spatial_alpha if weight >= 1.0 else (spatial_alpha * float(weight))
    base_f = picture.astype(np.float32)
    inc_f = incoming.astype(np.float32)
    blended = base_f * (1.0 - alpha) + inc_f * alpha
    blended = np.where(alpha <= 0.0, base_f, blended)
    blended = np.where(alpha >= 1.0, inc_f, blended)
    return blended


def sources(
    folder,
    timeline,
    index,
    main_entry,
    layer_entries=None,
    switch=None,
    *,
    manifest=None,
    base_dir=None,
    active_patches=None,
    take_index=None,
):
    """Fingerprint of what the stack is made of: each video/patch it plays, its files, switch, and clip edits.
    Returns None when a required video has no saved files."""
    switch = _switch(timeline, index, switch)
    clip_id = timeline.boxes[index].id
    layer_entries = layer_entries or {}
    base_dir = base_dir or folder
    entries = {**layer_entries, clip_id: main_entry}
    stamps = []
    require_latents = switch is not None
    for video in _used(clip_id, switch):
        entry = entries.get(video)
        entry_dir = base_dir if video == clip_id else folder
        stamped = _file_stamp(entry_dir, entry, require_latents=require_latents)
        if stamped is None:
            return None
        stamps.append([video, *stamped])
    payload = {
        "format": STACK_FORMAT_VERSION,
        "switch": switch,
        "played": rules.played_frames(timeline, index),
        "videos": stamps,
    }
    if has_clip_edits(timeline, index) or active_patches:
        if active_patches is None:
            active_patches = _active_patches(folder, timeline, manifest, index, main_entry, take_index=take_index)
        trim_in, trim_end, base_frames = _box_trim(timeline, index)
        patch_stamps = []
        for patch, p_dir, p_entry in active_patches:
            p_stamp = None
            if p_entry is not None:
                is_audio_only = (
                    patch.get("kind") == "audio_patch"
                    or normalize_audio_mode(patch.get("audio_mode")) == "ai_audio_only"
                )
                p_stamp = _file_stamp(
                    p_dir or folder,
                    p_entry,
                    require_latents=False,
                    require_video=not is_audio_only,
                )
            patch_stamps.append(
                {
                    "id": patch.get("id"),
                    "kind": patch.get("kind"),
                    "in_frame": patch.get("in_frame"),
                    "out_frame": patch.get("out_frame"),
                    "exit_mode": patch.get("exit_mode"),
                    "fade_in": patch.get("fade_in", 0),
                    "fade_out": patch.get("fade_out", 0),
                    "audio_mode": normalize_audio_mode(patch.get("audio_mode")),
                    "gain_db": patch.get("gain_db"),
                    "source_take": patch.get("source_take"),
                    "base_take": (p_entry or {}).get("base_take"),
                    "file": p_stamp,
                    "spatial_mask": _spatial_mask_stamp(patch.get("spatial_mask")),
                }
            )
        edits_payload = {
            "trim_in": trim_in,
            "trim_end": trim_end,
            "base_frames": base_frames,
            "source_take": _box_source_take(timeline, index),
            "audio_source_take": _box_audio_source_take(timeline, index),
            "freeze": _box_freeze(timeline, index),
            "patches": patch_stamps,
        }
        speed = _box_speed(timeline, index)
        reverse = _box_reverse(timeline, index)
        pitch_preserve = _box_audio_pitch_preserve(timeline, index)
        if speed != rules.DEFAULT_CLIP_SPEED or reverse or not pitch_preserve:
            edits_payload["speed"] = speed
            edits_payload["reverse"] = reverse
            edits_payload["audio_pitch_preserve"] = pitch_preserve
        payload["edits"] = edits_payload
    return rules._digest(payload)


def saved(folder, clip_id):
    """The entry of clip `clip_id`'s saved stack, read from its file, or None. Stacks aren't recorded in the manifest,
    so building one while answering a status request never rewrites it."""
    path = os.path.join(folder, stem(clip_id) + ".safetensors")
    try:
        with safe_open(path, framework="pt") as f:
            entry = json.loads((f.metadata() or {})["h3c"])
    except (OSError, KeyError, ValueError):
        return None
    return entry if entry.get("stack") == clip_id else None


def current(
    folder,
    timeline,
    index,
    main_entry,
    layer_entries=None,
    switch=None,
    *,
    manifest=None,
    base_dir=None,
    active_patches=None,
    take_index=None,
):
    """The saved stack of clip `index` while it is made of these sources and its files exist, or None."""
    entry = saved(folder, timeline.boxes[index].id)
    sig = sources(
        folder,
        timeline,
        index,
        main_entry,
        layer_entries,
        switch,
        manifest=manifest,
        base_dir=base_dir,
        active_patches=active_patches,
        take_index=take_index,
    )
    if entry is None or sig is None or entry.get("sources") != sig:
        return None
    return entry if os.path.isfile(os.path.join(folder, entry["video"]["file"])) else None


def _takes(folder, timeline, manifest, clip_id):
    """({layer id: saved take} of clip `clip_id`'s other videos, ids of those without one)."""
    found, waiting_ids = {}, []
    for item in timeline.layers.get(clip_id, []):
        entry = layers.saved(manifest, item["id"])
        if entry is not None and entry.get("video") and store.has_segment_latents(folder, entry):
            found[item["id"]] = entry
        else:
            waiting_ids.append(item["id"])
    return found, waiting_ids


def waiting(folder, timeline, manifest, count, *, indices=None):
    """Notes naming the other videos of the first `count` clips (or `indices` when given) that have no take yet."""
    return [
        f"Clip {index + 1}'s video {layers.label(timeline, index, video)} has no take yet."
        for index, clip in enumerate(timeline.boxes[:count])
        if (indices is None or index in indices)
        and not rules.clip_disabled(timeline, index)
        and clip.id in timeline.layers
        for video in _takes(folder, timeline, manifest, clip.id)[1]
    ]


def _needs_compositing(timeline, index, has_layers, active_patches):
    if has_layers or active_patches:
        return True
    if (
        _box_freeze(timeline, index) is not None
        or _box_source_take(timeline, index) is not None
        or _box_audio_source_take(timeline, index) is not None
        or _is_retimed(timeline, index)
    ):
        return True
    trim_in, trim_end, base_frames = _box_trim(timeline, index)
    return trim_in > 0 or trim_end < base_frames


def _compose_clip_state(folder, timeline, manifest, index, main_entry, base_dir, crf, partial, make, take_index=None):
    """Return `(stack_entry, needs_build)` for clip `index`."""
    clip_id = timeline.boxes[index].id
    has_layers = clip_id in timeline.layers
    found, missing, switch = {}, [], None
    if has_layers:
        found, missing = _takes(folder, timeline, manifest, clip_id)
        if not found or (missing and not partial):
            if not has_clip_edits(timeline, index):
                return None, False
            has_layers = False
            found = {}
        else:
            switch = timeline.switches[clip_id]
            if missing:
                switch = {
                    **switch,
                    "cuts": [cut for cut in switch["cuts"] if cut["to"] not in missing],
                    "sound": "screen" if switch["sound"] in missing else switch["sound"],
                }
    active = _active_patches(folder, timeline, manifest, index, main_entry, take_index=take_index)
    if not _needs_compositing(timeline, index, has_layers, active):
        return None, False
    stack = current(
        folder,
        timeline,
        index,
        main_entry,
        found,
        switch,
        manifest=manifest,
        base_dir=base_dir,
        active_patches=active,
        take_index=take_index,
    )
    if stack is None:
        if make:
            stack = build(
                folder,
                timeline,
                index,
                main_entry,
                found,
                crf,
                switch,
                manifest=manifest,
                base_dir=base_dir,
                active_patches=active,
            )
            return stack, False
        return None, True
    return stack, False


def _compose_clip(folder, timeline, manifest, index, main_entry, base_dir, crf, partial, make, take_index=None):
    """Return the current/built stack entry for clip `index`, or None when no compositing applies."""
    return _compose_clip_state(
        folder, timeline, manifest, index, main_entry, base_dir, crf, partial, make, take_index=take_index
    )[0]


def ensure_clip_stack(folder, timeline, manifest, index, crf=16, partial=True):
    """Ensure clip `index`'s composited `stack@<clip_id>` is up-to-date and return its entry.

    When clip `index` needs no compositing (no layers, no active non-stale rendered patches, no trim/split/freeze),
    returns its resolved base entry in `folder` (or None if base footage cannot be resolved).
    """
    resolved = _resolve_base_entry(folder, timeline, manifest, index)
    if resolved is None:
        return None
    base_dir, main_entry = resolved
    if not main_entry.get("video") or not os.path.isfile(os.path.join(base_dir, main_entry["video"]["file"])):
        return None
    stack = _compose_clip(folder, timeline, manifest, index, main_entry, base_dir, crf, partial, make=True)
    if stack is not None:
        return stack
    return main_entry if base_dir == folder else None


def _substitute(folder, timeline, manifest, count, crf=16, partial=False, make=True, take_index=None, indices=None):
    """Return `(view, waiting_notes, needs_build)` for the first `count` clips without mutating `manifest`."""
    limit = min(count, len(timeline.boxes))
    scoped = set(indices) if indices is not None else None
    check_indices = range(limit) if scoped is None else (i for i in scoped if 0 <= i < limit)
    any_edits = any(has_clip_edits(timeline, i) for i in check_indices)
    if not timeline.layers and not any_edits:
        return manifest, [], False
    positions = {clip.id: index for index, clip in enumerate(timeline.boxes[:limit])}
    segments = []
    handled = set()
    needs_build = False
    for entry in manifest["segments"]:
        clip_id = store.box_of(entry)
        index = positions.get(clip_id)
        if index is None or entry.get("index") != index + 1:
            segments.append(entry)
            continue
        if scoped is not None and index not in scoped:
            segments.append(entry)
            continue
        if "stack" in entry:
            handled.add(index)
            segments.append(entry)
            continue
        if clip_id not in timeline.layers and not has_clip_edits(timeline, index):
            handled.add(index)
            segments.append(entry)
            continue
        # If the box pins an explicit source_take or freeze, resolve that take rather than the positional segment.
        if _box_source_take(timeline, index) is not None or _box_freeze(timeline, index) is not None:
            resolved = _resolve_base_entry(folder, timeline, manifest, index, take_index=take_index)
            if resolved is None:
                segments.append(entry)
                continue
            base_dir, main_entry = resolved
            if not main_entry.get("video") or not os.path.isfile(os.path.join(base_dir, main_entry["video"]["file"])):
                segments.append(entry)
                continue
        else:
            if not entry.get("video"):
                segments.append(entry)
                continue
            base_dir, main_entry = folder, entry
        handled.add(index)
        stack, clip_needs_build = _compose_clip_state(
            folder, timeline, manifest, index, main_entry, base_dir, crf, partial, make, take_index=take_index
        )
        needs_build = needs_build or clip_needs_build
        segments.append(entry if stack is None else {**stack, "index": entry["index"]})

    # Synthesize stack entries for boxes without a placed native segment (e.g., split right-half or freeze hold).
    synthesized = []
    for index in range(limit):
        if scoped is not None and index not in scoped:
            continue
        if index in handled:
            continue
        if _box_source_take(timeline, index) is None and _box_freeze(timeline, index) is None:
            continue
        resolved = _resolve_base_entry(folder, timeline, manifest, index, take_index=take_index)
        if resolved is None:
            continue
        base_dir, main_entry = resolved
        if not main_entry.get("video") or not os.path.isfile(os.path.join(base_dir, main_entry["video"]["file"])):
            continue
        stack, clip_needs_build = _compose_clip_state(
            folder, timeline, manifest, index, main_entry, base_dir, crf, partial, make, take_index=take_index
        )
        needs_build = needs_build or clip_needs_build
        if stack is not None:
            synthesized.append({**stack, "index": index + 1})

    if synthesized:
        synth_indices = {e["index"] for e in synthesized}
        next_extra = max(
            [len(timeline.boxes), *(int(e.get("index") or 0) for e in segments), *synth_indices],
            default=len(timeline.boxes),
        ) + 1
        adjusted = []
        for entry in segments:
            clip_id = store.box_of(entry)
            if entry.get("index") in synth_indices and clip_id not in positions:
                adjusted.append({**entry, "index": next_extra})
                next_extra += 1
            else:
                adjusted.append(entry)
        segments = sorted(adjusted + synthesized, key=lambda e: e.get("index", 0))

    return {**manifest, "segments": segments}, waiting(folder, timeline, manifest, count, indices=scoped), needs_build


def inspect(folder, timeline, manifest, count, partial=False, take_index=None):
    """Read-only stack inspection for the first `count` clips.

    Returns `(view, waiting_notes, needs_build)` using `current()` freshness checks without ever calling `build()`.
    Never mutates `manifest` in place.
    """
    return _substitute(folder, timeline, manifest, count, partial=partial, make=False, take_index=take_index)


def substitute(folder, timeline, manifest, count, crf=16, partial=False, make=True, take_index=None, indices=None):
    """(`manifest` with each stacked or edited clip among the first `count` replaced by its stack,
    the notes of `waiting`).

    Also synthesizes stack entries for split right-halves (`box.source_take`) and freeze holds (`box.freeze`) that
    intentionally have no duplicate native entry in `manifest['segments']`. With `make` False, only a saved stack
    that is still current is used. Never mutates `manifest` in place."""
    view, notes, _ = _substitute(
        folder, timeline, manifest, count, crf=crf, partial=partial, make=make, take_index=take_index, indices=indices
    )
    return view, notes


def restacker(timeline, count, partial=False):
    """`substitute` bound to a Timeline, for nodes.rebuild_full_video: (folder, manifest, crf, make) -> manifest."""
    if timeline.tracks is not None or rules.has_disabled_clips(timeline):
        from . import track_output
        return track_output.restacker(timeline)
    return lambda folder, manifest, crf, make=True: substitute(folder, timeline, manifest, count, crf, partial, make)[0]


_NON_MONOTONIC_CACHE_MAX_BYTES = 256 * 1024 * 1024


def _estimate_frame_bytes(size, fmt) -> int:
    """Return exact decoded ndarray byte size for a `(width, height)` frame in pixel format `fmt`."""
    pixels = max(1, int(size[0]) * int(size[1]))
    raw_fmt = getattr(fmt, "name", fmt)
    name = (str(raw_fmt) if raw_fmt is not None else "").lower()
    if name in ("yuv420p", "yuvj420p", "nv12", "nv21"):
        return max(1, pixels * 3 // 2)
    if name in (
        "yuv420p10le", "yuv420p10be", "yuv420p12le", "yuv420p12be", "yuv420p16le", "yuv420p16be",
        "p010le", "p010be", "p016le", "p016be",
    ):
        return max(1, pixels * 3)
    if name in ("yuv422p10le", "yuv422p10be", "yuv422p12le", "yuv422p12be", "yuv422p16le", "yuv422p16be"):
        return max(1, pixels * 4)
    if name in ("yuva420p10le", "yuva420p10be", "yuva420p16le", "yuva420p16be"):
        return max(1, pixels * 5)
    if name in (
        "yuv444p10le", "yuv444p10be", "yuv444p12le", "yuv444p12be", "yuv444p16le", "yuv444p16be",
        "rgb48le", "rgb48be", "bgr48le", "bgr48be",
    ):
        return max(1, pixels * 6)
    if name in ("rgba64le", "rgba64be", "bgra64le", "bgra64be"):
        return max(1, pixels * 8)
    if name in ("rgb24", "bgr24", "yuv444p", "yuvj444p"):
        return max(1, pixels * 3)
    if name in ("rgba", "bgra", "argb", "abgr", "yuva420p"):
        return max(1, pixels * 4)
    if name in ("yuv422p", "yuvj422p", "yuyv422", "uyvy422", "gray16le", "gray16be"):
        return max(1, pixels * 2)
    if name in ("gray", "gray8"):
        return pixels
    return max(1, pixels * 3)


def _build_video_pts_index(container):
    """Build a presentation-order PTS and keyframe index without decoding.

    Returns `(video_stream, sorted_pts, pts_to_index, kf_pts, kf_dts)` or `None` if the container cannot
    be indexed cleanly (non-keyframe start, leading RASL B-frames, missing/duplicate/discarded/corrupt PTS,
    unexpected 0-byte coded packets, or demux error).
    """
    av_error = getattr(getattr(av, "error", None), "FFmpegError", None)
    index_errors = (av_error, OSError, ValueError, RuntimeError) if isinstance(av_error, type) else (OSError, ValueError, RuntimeError)
    try:
        video_streams = getattr(getattr(container, "streams", None), "video", None)
        if not video_streams:
            return None
        video_stream = video_streams[0]
        pts_list = []
        keyframes = []
        first_kf_pts = None
        for packet in container.demux(video_stream):
            if packet.dts is None and packet.pts is None and getattr(packet, "size", 0) == 0:
                continue
            if packet.pts is None or getattr(packet, "size", 1) == 0:
                return None
            if getattr(packet, "is_discard", False) or getattr(packet, "is_corrupt", False):
                return None
            pkt_pts = int(packet.pts)
            is_kf = bool(getattr(packet, "is_keyframe", False))
            if first_kf_pts is None:
                if not is_kf:
                    return None
                first_kf_pts = pkt_pts
            elif pkt_pts < first_kf_pts:
                return None
            pts_list.append(pkt_pts)
            if is_kf:
                pkt_dts = int(packet.dts) if packet.dts is not None else pkt_pts
                keyframes.append((pkt_pts, pkt_dts))
    except index_errors:
        return None
    if not pts_list or not keyframes:
        return None
    sorted_pts = sorted(pts_list)
    pts_to_index = {}
    for idx, pts in enumerate(sorted_pts):
        if pts in pts_to_index:
            return None
        pts_to_index[pts] = idx
    keyframes.sort(key=lambda item: item[0])
    kf_pts = [item[0] for item in keyframes]
    kf_dts = [item[1] for item in keyframes]
    return video_stream, sorted_pts, pts_to_index, kf_pts, kf_dts


def _decode_batch_sequential(path, batch, batch_needed, size, fmt, *, container=None):
    """Decode a single non-monotonic batch sequentially from frame 0, preserving out-of-range tail clamping."""
    max_pick = max(batch_needed)
    cached = {}
    last_arr = None
    last_frame = None

    def _scan(active_container):
        nonlocal last_arr, last_frame
        for number, frame in enumerate(active_container.decode(video=0)):
            if number > max_pick:
                break
            if number in batch_needed:
                arr = frame.reformat(width=size[0], height=size[1], format=fmt).to_ndarray()
                cached[number] = arr
                last_arr = arr
                last_frame = None
            else:
                last_frame = frame
        if last_frame is not None:
            last_arr = last_frame.reformat(width=size[0], height=size[1], format=fmt).to_ndarray()
            last_frame = None

    if container is not None:
        _scan(container)
    else:
        with av.open(path) as seq_container:
            _scan(seq_container)

    if last_arr is None:
        raise ValueError(f"{os.path.basename(path)} has no frames")
    for pick in batch:
        yield cached.get(pick, last_arr)
    cached.clear()


def _frames(path, picks, size, fmt, *, max_cache_bytes=_NON_MONOTONIC_CACHE_MAX_BYTES):
    """The frames of the video at `path` at source numbers `picks` (repeats and arbitrary order allowed), at `size`.
    A pick past the end gets the last frame."""
    if not picks:
        return
    monotonic = all(picks[i] <= picks[i + 1] for i in range(len(picks) - 1))
    if not monotonic:
        est_frame_bytes = _estimate_frame_bytes(size, fmt)
        max_cached_frames = max(1, int(max_cache_bytes) // est_frame_bytes)
        batches = []
        pos = 0
        total_picks = len(picks)
        while pos < total_picks:
            batch = []
            batch_needed = set()
            while pos < total_picks:
                p = picks[pos]
                if p not in batch_needed and len(batch_needed) >= max_cached_frames:
                    break
                batch.append(p)
                batch_needed.add(p)
                pos += 1
            batches.append((batch, batch_needed))

        av_error = getattr(getattr(av, "error", None), "FFmpegError", None)
        seek_errors = (av_error, OSError, ValueError, RuntimeError) if isinstance(av_error, type) else (OSError, ValueError, RuntimeError)
        batch_idx = 0
        with av.open(path) as container:
            can_index = (
                hasattr(container, "demux")
                and hasattr(container, "seek")
                and bool(getattr(getattr(container, "streams", None), "video", None))
            )
            if not can_index:
                batch, batch_needed = batches[0]
                yield from _decode_batch_sequential(path, batch, batch_needed, size, fmt, container=container)
                batch_idx = 1
            else:
                index = _build_video_pts_index(container)
                if index is not None:
                    video_stream, sorted_pts, pts_to_index, kf_pts, kf_dts = index
                    total_frames = len(sorted_pts)
                    while batch_idx < len(batches):
                        batch, batch_needed = batches[batch_idx]
                        if any(p < 0 for p in batch_needed):
                            yield from _decode_batch_sequential(path, batch, batch_needed, size, fmt)
                            batch_idx += 1
                            continue
                        effective_needed = {min(p, total_frames - 1) for p in batch_needed}
                        min_needed = min(effective_needed)
                        max_needed = max(effective_needed)
                        kf_idx = max(0, bisect.bisect_right(kf_pts, sorted_pts[min_needed]) - 1)
                        seek_candidates = [kf_pts[kf_idx]]
                        alt_ts = min(kf_pts[kf_idx], kf_dts[kf_idx])
                        if alt_ts < seek_candidates[-1]:
                            seek_candidates.append(alt_ts)
                        if kf_idx > 0:
                            prev_ts = min(kf_pts[kf_idx - 1], kf_dts[kf_idx - 1])
                            if prev_ts < seek_candidates[-1]:
                                seek_candidates.append(prev_ts)

                        cached = {}
                        fatal_seek_error = False
                        batch_ok = False
                        for seek_ts in seek_candidates:
                            cached.clear()
                            overshot = False
                            stream_ok = True
                            try:
                                container.seek(
                                    seek_ts,
                                    backward=True,
                                    any_frame=False,
                                    stream=video_stream,
                                )
                                prev_pts = None
                                for frame in container.decode(video_stream):
                                    if frame.pts is None:
                                        stream_ok = False
                                        break
                                    frame_pts = int(frame.pts)
                                    is_first = prev_pts is None
                                    if not is_first and frame_pts <= prev_pts:
                                        stream_ok = False
                                        break
                                    prev_pts = frame_pts
                                    number = pts_to_index.get(frame_pts)
                                    if number is None:
                                        stream_ok = False
                                        break
                                    if is_first and number > min_needed:
                                        overshot = True
                                        break
                                    if number > max_needed:
                                        break
                                    if number in effective_needed:
                                        cached[number] = frame.reformat(
                                            width=size[0], height=size[1], format=fmt
                                        ).to_ndarray()
                                        if len(cached) == len(effective_needed):
                                            break
                            except seek_errors:
                                fatal_seek_error = True
                                stream_ok = False
                            if fatal_seek_error or not stream_ok:
                                fatal_seek_error = True
                                break
                            if len(cached) == len(effective_needed):
                                batch_ok = True
                                break
                            if not overshot:
                                break

                        if fatal_seek_error:
                            cached.clear()
                            break
                        if not batch_ok:
                            cached.clear()
                            yield from _decode_batch_sequential(path, batch, batch_needed, size, fmt)
                            batch_idx += 1
                            continue
                        for pick in batch:
                            yield cached[min(pick, total_frames - 1)]
                        cached.clear()
                        batch_idx += 1

        while batch_idx < len(batches):
            batch, batch_needed = batches[batch_idx]
            yield from _decode_batch_sequential(path, batch, batch_needed, size, fmt)
            batch_idx += 1
        return
    position, last = 0, None
    with av.open(path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            if position >= len(picks):
                break
            if number < picks[position]:
                continue
            last = frame.reformat(width=size[0], height=size[1], format=fmt).to_ndarray()
            while position < len(picks) and picks[position] == number:
                yield last
                position += 1
    if last is None:
        raise ValueError(f"{os.path.basename(path)} has no frames")
    for _ in range(position, len(picks)):
        yield last


def _warp(plane, x, y, scale, fill):
    height, width = plane.shape
    middle_x, middle_y = width / 2, height / 2
    coefficients = (1 / scale, 0, middle_x - (middle_x + x) / scale, 0, 1 / scale, middle_y - (middle_y + y) / scale)
    return np.asarray(Image.fromarray(plane.astype(np.float32), mode="F").transform(
        (width, height), Image.Transform.AFFINE, coefficients, resample=Image.Resampling.BILINEAR, fillcolor=fill))


def _aligned(array, shift, bits):
    """Packed 4:2:0 `array` ([H * 3 / 2, W], limited range) shifted by x, y pixels and scaled about its centre; the
    uncovered edge is black."""
    if shift is None or (shift["x"], shift["y"], shift["scale"]) == (0, 0, 1):
        return array
    height, width = array.shape[0] * 2 // 3, array.shape[1]
    quarter = height // 2 * width // 2
    chroma = array[height:].reshape(-1)
    black, neutral = 16 << (bits - 8), 128 << (bits - 8)
    planes = [_warp(array[:height], shift["x"], shift["y"], shift["scale"], black).reshape(-1)]
    for part in (chroma[:quarter], chroma[quarter:]):
        planes.append(_warp(part.reshape(height // 2, width // 2), shift["x"] / 2, shift["y"] / 2, shift["scale"],
                            neutral).reshape(-1))
    packed = np.concatenate(planes).reshape(array.shape)
    return np.clip(np.rint(packed), 0, (1 << bits) - 1).astype(array.dtype)


def _audio_keep_original(waveform, sr, span, folder, played):
    return waveform, sr


def _audio_mute(waveform, sr, span, folder, played):
    """Mute clip-local `[in_frame, out_frame)` with a 20ms raised-cosine envelope (clamped on short spans)."""
    if waveform is None or not sr:
        return waveform, sr
    patch = span.get("patch") or span
    in_frame = max(0, int(patch["in_frame"]))
    out_frame = min(played, int(patch["out_frame"]))
    if out_frame <= in_frame:
        return waveform, sr
    sr = int(sr)
    s0 = timing.sample_at_frame(in_frame, sr)
    s1 = timing.sample_at_frame(out_frame, sr)
    return media.apply_gain_envelope(waveform, sr, s0, s1, 0.0, ramp_seconds=PATCH_AUDIO_CROSSFADE_SECONDS), sr


def _audio_duck(waveform, sr, span, folder, played):
    """Apply `gain_db` gain envelope over clip-local `[in_frame, out_frame)` with a 20ms raised-cosine ramp."""
    if waveform is None or not sr:
        return waveform, sr
    patch = span.get("patch") or span
    in_frame = max(0, int(patch["in_frame"]))
    out_frame = min(played, int(patch["out_frame"]))
    if out_frame <= in_frame:
        return waveform, sr
    raw_gain = patch.get("gain_db")
    gain_db = -12.0 if raw_gain is None else float(raw_gain)
    gain = 10.0 ** (gain_db / 20.0)
    sr = int(sr)
    s0 = timing.sample_at_frame(in_frame, sr)
    s1 = timing.sample_at_frame(out_frame, sr)
    return media.apply_gain_envelope(waveform, sr, s0, s1, gain, ramp_seconds=PATCH_AUDIO_CROSSFADE_SECONDS), sr


def _audio_splice_patch(waveform, sr, span, folder, played):
    """Splice regenerated or `ai_audio_only` patch audio for `[in_frame, out_frame)` into clip-local `waveform`
    offset past `context_frames`, with a 20ms raised-cosine crossfade strictly inside `[s0, s1)`."""
    patch = span.get("patch") or span
    p_entry = span.get("entry")
    p_dir = span.get("dir") or folder
    if p_entry is None:
        return waveform, sr
    p_wave = store.load_waveform(p_dir, p_entry)
    p_sr = p_entry.get("audio_sample_rate")
    if p_wave is None or not p_sr:
        return waveform, sr
    p_sr = int(p_sr)
    p_wave = p_wave.float().cpu()
    if waveform is None or not sr:
        sr = p_sr
        channels = min(2, p_wave.shape[0])
        waveform = torch.zeros((channels, timing.sample_at_frame(played, sr)), dtype=torch.float32)
    else:
        sr = int(sr)
        waveform = waveform.float().cpu()
        channels = min(2, max(waveform.shape[0], p_wave.shape[0]))
        if waveform.shape[0] < channels:
            waveform = waveform.repeat(channels, 1)
        elif waveform.shape[0] > channels:
            waveform = waveform[:channels]

    in_frame = max(0, int(patch["in_frame"]))
    out_frame = min(played, int(patch["out_frame"]))
    if out_frame <= in_frame:
        return waveform, sr
    s0 = timing.sample_at_frame(in_frame, sr)
    s1 = timing.sample_at_frame(out_frame, sr)

    p_ctx = int(p_entry.get("context_frames") or 0)
    base_ctx = int(span.get("base_context_frames") or 0)
    p_origin = _patch_origin_frame(p_entry, base_context_frames=base_ctx)
    p_ctx_samples = timing.sample_at_frame(p_ctx, p_sr) if p_ctx > 0 else 0
    p_aligned = p_wave[:, p_ctx_samples:] if p_ctx_samples > 0 else p_wave
    if p_origin > 0:
        p_aligned = torch.nn.functional.pad(p_aligned, (timing.sample_at_frame(p_origin, p_sr), 0))

    spliced = media.splice_audio_range(
        waveform,
        p_aligned,
        sr,
        s0,
        s1,
        PATCH_AUDIO_CROSSFADE_SECONDS,
        patch_sample_rate=p_sr,
    )
    return spliced, sr


_audio_regenerate = _audio_splice_patch

# Extensible dispatch table by normalized audio_mode.
_AUDIO_MODE_HANDLERS = {
    "keep_original": _audio_keep_original,
    "regenerate": _audio_splice_patch,
    "mute": _audio_mute,
    "duck": _audio_duck,
    "ai_audio_only": _audio_splice_patch,
}


def _sound(
    folder,
    clip_id,
    switch,
    entries,
    played,
    *,
    patch_spans=None,
    trim=(0, None),
    entry_dirs=None,
    audio_base=None,
    keep_context=False,
    speed=1.0,
    reverse=False,
    pitch_preserve=True,
    target_frames=None,
):
    """`(waveform, sample_rate)` of the stack in clip-local coordinates sliced by `trim`, or None when silent/absent.

    Applies legacy `switch` first (when provided), then dispatches each active non-stale `patch_spans` item by
    normalized `audio_mode` (`"keep_original"`, `"regenerate"`, `"mute"`, `"duck"`, `"ai_audio_only"`, mapping
    `"preserve_source"` -> `"keep_original"`) in base clip-local coordinates BEFORE slicing `[trim_in : trim_out]`.
    When `keep_context` is True and `trim_in == 0`, prepends the base segment's carried audio prefix (`context_frames`)
    so `stack@<clip_id>.safetensors` retains native incoming overlap audio for seam crossfades.
    """
    entry_dirs = entry_dirs or {}
    main_entry = entries[clip_id]
    main_dir = entry_dirs.get(clip_id, folder)
    base_entry = main_entry
    base_dir = main_dir
    base_sr = base_entry.get("audio_sample_rate")
    base_wave = None

    def part(start, end, video):
        entry = entries[video]
        carried = int(entry.get("context_frames") or 0)
        origin = _patch_origin_frame(entry)
        e_dir = entry_dirs.get(video, folder)
        waveform = store.load_waveform(e_dir, entry)
        local_start = max(0, start - origin)
        local_end = max(local_start, end - origin)
        return local_end + carried, local_start + carried, waveform, entry.get("audio_sample_rate") if waveform is not None else None

    if switch is not None:
        if switch["sound"] != "screen":
            sound = media.assemble_audio([part(0, played, switch["sound"])])
        else:
            spans = [(0, clip_id), *((cut["at"], cut["to"]) for cut in switch["cuts"])]
            sound = media.assemble_audio(
                [part(start, spans[k + 1][0] if k + 1 < len(spans) else played, video)
                 for k, (start, video) in enumerate(spans)]
            )
    else:
        if audio_base is not None:
            base_dir, base_entry = audio_base
            base_sr = base_entry.get("audio_sample_rate")
        base_wave = store.load_waveform(base_dir, base_entry) if base_sr else None
        if base_wave is None and audio_base is not None:
            base_entry = main_entry
            base_dir = main_dir
            base_sr = base_entry.get("audio_sample_rate")
            base_wave = store.load_waveform(base_dir, base_entry) if base_sr else None
        if base_wave is not None and base_sr:
            main_ctx = int(main_entry.get("context_frames") or 0)
            base_ctx = int(base_entry.get("context_frames") or 0)
            base_origin = _patch_origin_frame(base_entry, base_context_frames=main_ctx)
            s0 = timing.sample_at_frame(base_ctx, base_sr)
            want = timing.sample_at_frame(played, base_sr)
            if base_origin > 0:
                origin_s = timing.sample_at_frame(base_origin, base_sr)
                src = base_wave.float().cpu()[:, s0:]
                piece = torch.zeros((src.shape[0], want), dtype=torch.float32)
                copy_len = min(src.shape[1], max(0, want - origin_s))
                if copy_len > 0:
                    piece[:, origin_s:origin_s + copy_len] = src[:, :copy_len]
            else:
                s1 = timing.sample_at_frame(base_ctx + played, base_sr)
                piece = base_wave.float().cpu()[:, s0:s1]
                if piece.shape[1] < want:
                    piece = torch.nn.functional.pad(piece, (0, want - piece.shape[1]))
            sound = (piece, int(base_sr))
        else:
            sound = None

    if patch_spans:
        base_entry_meta = entries.get(clip_id) or {}
        active_base_created = base_entry_meta.get("created")
        base_context_frames = int(base_entry_meta.get("context_frames") or 0)
        wave, sr = sound if sound is not None else (None, None)
        for span in patch_spans:
            patch = span.get("patch") or span
            if patch.get("bypass", False):
                continue
            p_entry = span.get("entry")
            if p_entry is not None and patches.is_stale_ai_patch(patch, p_entry, active_base_created):
                continue
            mode = normalize_audio_mode(patch.get("audio_mode"))
            handler = _AUDIO_MODE_HANDLERS.get(mode, _audio_keep_original)
            span_ctx = span if "base_context_frames" in span else {**span, "base_context_frames": base_context_frames}
            wave, sr = handler(wave, sr, span_ctx, folder, played)
        sound = (wave, sr) if (wave is not None and sr) else None

    trim_in, trim_out = trim
    trim_in = int(trim_in or 0)
    trim_end = played if trim_out is None else min(played, int(trim_out))
    if sound is not None and (trim_in > 0 or trim_end < played):
        wave, sr = sound
        a0 = timing.sample_at_frame(trim_in, sr)
        a1 = timing.sample_at_frame(trim_end, sr)
        want = max(0, a1 - a0)
        sliced = wave[:, a0:a1]
        if sliced.shape[1] < want:
            sliced = torch.nn.functional.pad(sliced, (0, want - sliced.shape[1]))
        sound = (sliced, sr)

    if sound is not None and (float(speed) != 1.0 or bool(reverse)):
        wave, sr = sound
        target_samples = timing.sample_at_frame(int(target_frames), sr) if target_frames is not None else None
        retimed_wave = audio_retime.retime_waveform(
            wave,
            sr,
            speed=float(speed),
            reverse=bool(reverse),
            pitch_preserve=bool(pitch_preserve),
            target_samples=target_samples,
        )
        sound = (retimed_wave, sr)

    if keep_context and trim_in == 0 and float(speed) == 1.0 and not reverse and sound is not None:
        main_ctx = int(main_entry.get("context_frames") or 0)
        if main_ctx > 0 and _patch_origin_frame(main_entry, base_context_frames=main_ctx) == 0:
            wave, sr = sound
            prefix_len = timing.sample_at_frame(main_ctx, sr)
            use_base_prefix = switch is None or switch.get("sound") in ("screen", clip_id)
            if use_base_prefix and base_wave is None and base_sr:
                base_wave = store.load_waveform(base_dir, base_entry)
            base_ctx = int(base_entry.get("context_frames") or 0)
            if use_base_prefix and base_wave is not None and base_sr and base_ctx > 0 and _patch_origin_frame(base_entry, base_context_frames=main_ctx) == 0:
                lead = base_wave.float().cpu()
                if int(base_sr) != sr:
                    import comfy.audio
                    lead = comfy.audio.resample(lead, int(base_sr), sr)
                channels = wave.shape[0]
                lead = lead[:channels] if lead.shape[0] >= channels else lead.repeat(channels, 1)
                ctx_end = timing.sample_at_frame(base_ctx, sr)
                ctx_start = max(0, ctx_end - prefix_len)
                prefix = lead[:, ctx_start:ctx_end]
                if prefix.shape[1] < prefix_len:
                    prefix = torch.nn.functional.pad(prefix, (prefix_len - prefix.shape[1], 0))
            else:
                prefix = torch.zeros((wave.shape[0], prefix_len), dtype=torch.float32)
            sound = (torch.cat([prefix, wave], dim=1), sr)
    return sound


def _fast_patch_window(fast_entry: dict | None) -> dict | None:
    """Return the `patch_window` metadata dict for a single-pass patch entry, or None."""
    if not isinstance(fast_entry, dict):
        return None
    win = fast_entry.get("patch_window")
    if isinstance(win, dict) and win:
        return win
    tl = fast_entry.get("timeline")
    if isinstance(tl, dict):
        tl_win = tl.get("patch_window")
        if isinstance(tl_win, dict) and tl_win:
            return tl_win
    return None


def _incoming_video_intact(main_entry, clip_id, trim_in, freeze, fast, visual_patches, switch, *, retimed=False):
    """True when clip frame 0 is untouched from a continuing base segment with `context_frames > 0`."""
    base_ctx = int(main_entry.get("context_frames") or 0)
    if base_ctx <= 0:
        return False
    if trim_in != 0 or freeze is not None or retimed:
        return False
    if _patch_origin_frame(main_entry) != 0:
        return False
    if fast is not None:
        fast_patch, _, fast_entry = fast
        win = _fast_patch_window(fast_entry)
        patch_snapped_start = fast_patch.get("snapped_start")
        if patch_snapped_start is not None and int(patch_snapped_start) <= 0:
            return False
        win_edit_start_l = None
        win_snapped_start = None
        if isinstance(win, dict):
            if win.get("has_prefix_pin") is False:
                return False
            win_edit_start_l = win.get("edit_start_l")
            if win_edit_start_l is not None and int(win_edit_start_l) <= base_ctx:
                return False
            win_snapped_start = win.get("snapped_start")
            if win_snapped_start is not None and int(win_snapped_start) <= 0:
                return False
        if win_edit_start_l is None and win_snapped_start is None and patch_snapped_start is None:
            in_l = base_ctx + int(fast_patch.get("in_frame") or 0)
            snapped_edit_start_l = (
                0
                if in_l < patches.GRID_BASE
                else ((in_l - patches.GRID_BASE) // patches.GRID_STEP) * patches.GRID_STEP + patches.GRID_BASE
            )
            if snapped_edit_start_l <= base_ctx:
                return False
    if any(_patch_weight(p, 0.0) > 0.0 for p, _, _ in visual_patches):
        return False
    if switch is not None:
        if any(layers.weight(switch, cut, 0.0) > 0 for cut in switch.get("cuts", [])):
            return False
        shift = (switch.get("align") or {}).get(clip_id)
        if shift is not None and (shift.get("x", 0), shift.get("y", 0), shift.get("scale", 1)) != (0, 0, 1):
            return False
    return True


def _incoming_audio_intact(
    clip_id,
    incoming_video_intact,
    switch,
    active_patches=(),
    *,
    eff_audio=None,
    out_ctx=None,
    base_context_frames=0,
):
    """True when the stack preserves the effective audio entry's incoming carried audio boundary."""
    if not incoming_video_intact:
        return False
    if out_ctx is not None and int(out_ctx) <= 0:
        return False
    if eff_audio is not None:
        req_ctx = int(out_ctx) if out_ctx is not None else 0
        if req_ctx <= 0:
            return False
        if not eff_audio.get("carried_audio"):
            return False
        if int(eff_audio.get("context_frames") or 0) < req_ctx:
            return False
        if _patch_origin_frame(eff_audio, base_context_frames=base_context_frames) != 0:
            return False
    if switch is not None and switch.get("sound") not in ("screen", clip_id):
        return False
    if any(
        normalize_audio_mode(p.get("audio_mode")) in ("regenerate", "ai_audio_only", "mute")
        and int(p.get("in_frame") or 0) == 0
        and int(p.get("out_frame") or 0) > 0
        for p, _, _ in active_patches
    ):
        return False
    return True


def _video_tail_intact(main_entry, played, trim_end, freeze, fast, visual_patches, switch, *, retimed=False):
    """True when the clip video tail is untrimmed and unedited so outgoing clips keep video overlap lineage."""
    if freeze is not None or trim_end != played or retimed:
        return False
    if _patch_origin_frame(main_entry) != 0:
        return False
    if fast is not None:
        fast_patch, _, fast_entry = fast
        if fast_patch.get("exit_mode") == "continue_to_end":
            return False
        base_ctx = int(main_entry.get("context_frames") or 0)
        win = _fast_patch_window(fast_entry)
        patch_snapped_end = fast_patch.get("snapped_end")
        if patch_snapped_end is not None and int(patch_snapped_end) >= played:
            return False
        win_edit_end_l = None
        win_snapped_end = None
        if isinstance(win, dict):
            if win.get("has_suffix_pin") is False:
                return False
            win_edit_end_l = win.get("edit_end_l")
            if win_edit_end_l is not None and int(win_edit_end_l) >= base_ctx + played:
                return False
            win_snapped_end = win.get("snapped_end")
            if win_snapped_end is not None and int(win_snapped_end) >= played:
                return False
        if win_edit_end_l is None and win_snapped_end is None and patch_snapped_end is None:
            total_l = max(base_ctx + played, int(main_entry.get("frames") or 0))
            in_l = base_ctx + int(fast_patch.get("in_frame") or 0)
            out_l = base_ctx + int(fast_patch.get("out_frame") or 0)
            if in_l < patches.GRID_BASE:
                edit_start_l = 0
                has_prefix = False
            else:
                edit_start_l = ((in_l - patches.GRID_BASE) // patches.GRID_STEP) * patches.GRID_STEP + patches.GRID_BASE
                has_prefix = True
            if (total_l - out_l) < patches.GRID_BASE:
                snapped_edit_end_l = total_l
            else:
                min_edit = (patches.GRID_STEP - patches.GRID_BASE) if has_prefix else patches.GRID_STEP
                snapped_edit_end_l = max(
                    edit_start_l + min_edit,
                    ((out_l + patches.GRID_STEP - 1) // patches.GRID_STEP) * patches.GRID_STEP,
                )
                if total_l - snapped_edit_end_l < patches.GRID_BASE:
                    snapped_edit_end_l = total_l
            if snapped_edit_end_l >= base_ctx + played:
                return False
    tail_frame = float(max(0, played - 1))
    if any(_patch_weight(p, tail_frame) > 0.0 for p, _, _ in visual_patches):
        return False
    if switch is not None and any(layers.weight(switch, cut, tail_frame) > 0 for cut in switch.get("cuts", [])):
        return False
    return True


def _audio_tail_intact(
    eff_audio,
    clip_id,
    played,
    trim_end,
    freeze,
    active_patches,
    switch,
    *,
    retimed=False,
    base_context_frames=0,
):
    """True when the effective audio tail is untrimmed and unedited so outgoing clips keep 40 Hz tick alignment."""
    if not isinstance(eff_audio, dict):
        return False
    if freeze is not None or trim_end != played or retimed:
        return False
    if _patch_origin_frame(eff_audio, base_context_frames=base_context_frames) != 0:
        return False
    if ("played" in eff_audio or "frames" in eff_audio) and store.played_frames(eff_audio) != played:
        return False
    if any(
        normalize_audio_mode(p.get("audio_mode")) != "keep_original" and int(p.get("out_frame") or 0) >= played
        for p, _, _ in active_patches
    ):
        return False
    if switch is not None:
        if switch.get("sound") not in ("screen", clip_id):
            return False
        tail_frame = float(max(0, played - 1))
        if switch.get("sound") == "screen" and any(layers.weight(switch, cut, tail_frame) > 0 for cut in switch.get("cuts", [])):
            return False
    return True


def _stack_overlap_meta(folder, base_dir, main_entry):
    """Return overlap video metadata for a stack entry pointing at `main_entry`'s `_overlap.mp4`, or None."""
    if not store.has_overlap_video(base_dir, main_entry):
        return None
    src_overlap = store.overlap_video_path(base_dir, main_entry)
    base_overlap = (main_entry.get("video") or {}).get("overlap")
    if base_dir == folder and isinstance(base_overlap, dict) and base_overlap.get("file"):
        return {**base_overlap, "file": base_overlap["file"].replace("\\", "/")}
    rel_file = os.path.relpath(src_overlap, folder).replace("\\", "/")
    if isinstance(base_overlap, dict):
        return {**base_overlap, "file": rel_file}
    main_video = main_entry.get("video") or {}
    return {
        "file": rel_file,
        "fps": main_video.get("fps") or FPS,
        "color_space": main_video.get("color_space") or "sRGB",
        "codec": main_video.get("codec") or "H.264",
    }


def _apply_continuity_metadata(
    out_entry,
    folder,
    base_dir,
    main_entry,
    visible,
    trim_in,
    out_ctx,
    incoming_audio_intact,
    tail_intact=False,
    *,
    video_tail_intact=None,
    audio_tail_intact=None,
    audio_entry=None,
    trim_head_handle=0,
):
    """Populate incoming continuity fields, overlap sidecar metadata, and split video/audio outgoing tail lineage."""
    v_tail_intact = bool(tail_intact) if video_tail_intact is None else bool(video_tail_intact)
    a_tail_intact = bool(tail_intact) if audio_tail_intact is None else bool(audio_tail_intact)
    eff_audio = audio_entry if isinstance(audio_entry, dict) else main_entry
    baked_trim_start = max(0, int(trim_in or 0) - max(0, int(trim_head_handle or 0)))

    out_entry["context_frames"] = out_ctx
    out_entry["frames"] = out_ctx + visible
    out_entry["played"] = visible
    if out_ctx > 0:
        if main_entry.get("carried_from"):
            out_entry["carried_from"] = main_entry["carried_from"]
        if incoming_audio_intact:
            if eff_audio.get("carried_audio"):
                out_entry["carried_audio"] = bool(eff_audio["carried_audio"])
            if eff_audio.get("audio_pin") is not None:
                out_entry["audio_pin"] = copy.deepcopy(eff_audio["audio_pin"])
            audio_cf = eff_audio.get("audio_carried_from") or eff_audio.get("carried_from")
            if audio_cf:
                out_entry["audio_carried_from"] = audio_cf
        overlap_meta = _stack_overlap_meta(folder, base_dir, main_entry)
        if overlap_meta is not None:
            out_entry["video"]["overlap"] = overlap_meta
    if v_tail_intact and main_entry.get("created") and main_entry.get("frames"):
        out_entry["base_created"] = main_entry["created"]
        out_entry["base_frames"] = int(main_entry["frames"])
        base_ctx = int(main_entry.get("context_frames") or 0)
        offset_frames = (base_ctx - out_ctx) + baked_trim_start
        if offset_frames > 0:
            out_entry["base_offset_frames"] = offset_frames
        v_aliases = store.collect_video_lineage_aliases(main_entry, exclude_created=main_entry["created"])
        if v_aliases:
            out_entry["lineage_aliases"] = v_aliases
    if a_tail_intact and eff_audio.get("created") and eff_audio.get("frames"):
        out_entry["audio_base_created"] = eff_audio["created"]
        out_entry["audio_base_frames"] = int(eff_audio["frames"])
        audio_base_ctx = int(eff_audio.get("context_frames") or 0)
        audio_offset_frames = (audio_base_ctx - out_ctx) + baked_trim_start
        if audio_offset_frames != 0:
            out_entry["audio_base_offset_frames"] = audio_offset_frames
        a_aliases = store.collect_audio_lineage_aliases(
            eff_audio,
            offset_delta=audio_offset_frames,
            exclude_created=eff_audio["created"],
        )
        if a_aliases:
            out_entry["audio_lineage_aliases"] = a_aliases
    elif v_tail_intact:
        out_entry["audio_tail_intact"] = False


def _single_pass_patch(timeline, index, switch, active_patches, played):
    """Return `(patch, patch_dir, patch_entry)` when Spike Mandate #2 single-pass fast path applies, else None."""
    if switch is not None or _box_freeze(timeline, index) is not None:
        return None
    visual_patches = [item for item in active_patches if item[0].get("kind") != "audio_patch"]
    if len(visual_patches) != 1:
        return None
    patch, patch_dir, patch_entry = visual_patches[0]
    if patch.get("kind") not in ("ai_chunk", "keyframe_chunk"):
        return None
    if int(patch.get("fade_in") or 0) != 0 or int(patch.get("fade_out") or 0) != 0:
        return None
    if patch.get("spatial_mask") is not None:
        return None
    if not _is_full_clip_patch(patch_entry, played):
        return None
    return patch, patch_dir, patch_entry


def build(
    folder,
    timeline,
    index,
    main_entry,
    layer_entries=None,
    crf=16,
    switch=None,
    *,
    manifest=None,
    base_dir=None,
    active_patches=None,
):
    """Writes the stack of clip `index` from its saved videos/patches/trims/freeze and returns its entry."""
    switch = _switch(timeline, index, switch)
    clip_id = timeline.boxes[index].id
    layer_entries = layer_entries or {}
    base_dir = base_dir or folder
    if active_patches is None:
        active_patches = _active_patches(folder, timeline, manifest, index, main_entry)
    freeze = _box_freeze(timeline, index)
    speed = _box_speed(timeline, index)
    reverse = _box_reverse(timeline, index)
    pitch_preserve = _box_audio_pitch_preserve(timeline, index)
    retimed = freeze is None and (speed != rules.DEFAULT_CLIP_SPEED or reverse)
    trim_in, trim_end, base_frames = _box_trim(timeline, index)
    trimmed_frames = max(1, trim_end - trim_in)
    visible = trimmed_frames if freeze is not None else max(1, rules.retimed_frames(trimmed_frames, speed))
    played = base_frames
    trim_head_handle, trim_tail_handle = _trim_handle_margins(
        trim_in, trim_end, base_frames, freeze=freeze, retimed=retimed
    )
    bake_start = trim_in - trim_head_handle
    bake_end = trim_end + trim_tail_handle
    baked_frames = visible if (freeze is not None or retimed) else max(1, bake_end - bake_start)
    entries = {**layer_entries, clip_id: main_entry}
    entry_dirs = {clip_id: base_dir}
    main_path = os.path.join(base_dir, main_entry["video"]["file"])
    codec, _, width, height, rate, space = media._signature(main_path)
    # Blended in the encoder's own 4:2:0 format, so a frame showing one video passes through without a colour
    # conversion and loses only what the re-encode does.
    bits = 10 if space in ("HDR", "HDR PQ") else 8
    fmt = "yuv420p10le" if bits == 10 else "yuv420p"
    main_fps = main_entry["video"].get("fps") or FPS
    name = stem(clip_id)
    path = os.path.join(folder, name + ".mp4")

    fast = None if retimed else _single_pass_patch(timeline, index, switch, active_patches, played)
    if fast is not None:
        _, patch_dir, patch_entry = fast
        patch_video = patch_entry.get("video") or {}
        patch_w, patch_h = patch_video.get("width"), patch_video.get("height")
        if not patch_w or not patch_h:
            patch_path = os.path.join(patch_dir or folder, patch_video["file"])
            _, _, patch_w, patch_h, _, _ = media._signature(patch_path)
        if (int(patch_w), int(patch_h)) != (int(width), int(height)):
            fast = None
    untrimmed = trim_in == 0 and trim_end == played and not retimed
    visual_patches = [
        (p, pd, pe)
        for p, pd, pe in active_patches
        if p.get("kind") in ("ai_chunk", "keyframe_chunk", "take") and pe is not None
    ]
    if freeze is None and switch is None:
        audio_pair = _resolve_audio_base_entry(
            folder, timeline, manifest, index, base_pair=(base_dir, main_entry)
        )
        audio_override = (
            audio_pair
            if audio_pair is not None and (audio_pair[1] is not main_entry or audio_pair[0] != base_dir)
            else None
        )
        if audio_override is not None:
            ao_dir, ao_entry = audio_override
            ao_sr = ao_entry.get("audio_sample_rate")
            if not ao_sr or store.load_waveform(ao_dir, ao_entry) is None:
                audio_override = None
    else:
        audio_override = None
    eff_audio = audio_override[1] if audio_override is not None else main_entry

    base_ctx = int(main_entry.get("context_frames") or 0)
    incoming_video_intact = _incoming_video_intact(
        main_entry, clip_id, trim_in, freeze, fast, visual_patches, switch, retimed=retimed
    )
    out_ctx = base_ctx if incoming_video_intact else 0
    incoming_audio_intact = _incoming_audio_intact(
        clip_id,
        incoming_video_intact,
        switch,
        active_patches,
        eff_audio=eff_audio,
        out_ctx=out_ctx,
        base_context_frames=base_ctx,
    )
    video_tail_intact = _video_tail_intact(
        main_entry, played, trim_end, freeze, fast, visual_patches, switch, retimed=retimed
    )
    audio_tail_intact = _audio_tail_intact(
        eff_audio,
        clip_id,
        played,
        trim_end,
        freeze,
        active_patches,
        switch,
        retimed=retimed,
        base_context_frames=base_ctx,
    )

    patch_spans = [{"patch": p, "entry": pe, "dir": pd} for p, pd, pe in active_patches]
    if freeze is not None:
        base_sr = main_entry.get("audio_sample_rate")
        if base_sr:
            base_wave = store.load_waveform(base_dir, main_entry)
            channels = min(2, base_wave.shape[0]) if base_wave is not None else 2
            sound = (torch.zeros((channels, timing.sample_at_frame(visible, int(base_sr))), dtype=torch.float32), int(base_sr))
        else:
            sound = None
    else:
        sound = _sound(
            folder,
            clip_id,
            switch,
            entries,
            played,
            patch_spans=patch_spans,
            trim=(bake_start, bake_end),
            entry_dirs=entry_dirs,
            audio_base=audio_override,
            keep_context=(out_ctx > 0),
            speed=speed,
            reverse=reverse,
            pitch_preserve=pitch_preserve,
            target_frames=visible if retimed else None,
        )

    if sound is not None and out_ctx > 0:
        mp4_s0 = timing.sample_at_frame(out_ctx, sound[1])
        mp4_sound = (sound[0][:, mp4_s0:], sound[1])
    else:
        mp4_sound = sound

    effective_main_fps = float(rate) if rate else main_fps
    main_origin = _patch_origin_frame(main_entry)
    main_packets = media.window_at_fps(0, visible, effective_main_fps)[1]
    main_video_frames = int(main_entry["video"].get("frames") or 0)
    audio_only_copy = (
        fast is None
        and switch is None
        and not layer_entries
        and freeze is None
        and untrimmed
        and main_origin == 0
        and not visual_patches
        and (main_video_frames == 0 or main_video_frames >= main_packets)
    )
    if (fast is not None and untrimmed) or audio_only_copy:
        if fast is not None:
            _, patch_dir, patch_entry = fast
            patch_path = os.path.join(patch_dir or folder, patch_entry["video"]["file"])
            patch_fps = patch_entry["video"].get("fps") or FPS
            max_packets = media.window_at_fps(0, visible, patch_fps)[1]
            stream_meta = media.stream_copy_video_with_audio(patch_path, path, mp4_sound, max_frames=max_packets)
        else:
            stream_meta = media.stream_copy_video_with_audio(main_path, path, mp4_sound, max_frames=main_packets)
        video_meta = {"file": name + ".mp4", **stream_meta}
        out_entry = {
            "stack": clip_id,
            "stem": name,
            "frames": visible,
            "context_frames": 0,
            "played": visible,
            "trim_head_handle": 0,
            "trim_tail_handle": 0,
            "video": video_meta,
            "audio_sample_rate": sound[1] if sound is not None else None,
            "sources": sources(
                folder,
                timeline,
                index,
                main_entry,
                layer_entries,
                switch,
                manifest=manifest,
                base_dir=base_dir,
                active_patches=active_patches,
            ),
            "created": datetime.datetime.now().isoformat(timespec="seconds"),
            "timeline": {"box": clip_id},
        }
        _apply_continuity_metadata(
            out_entry,
            folder,
            base_dir,
            main_entry,
            visible,
            trim_in,
            out_ctx,
            incoming_audio_intact,
            video_tail_intact=video_tail_intact,
            audio_tail_intact=audio_tail_intact,
            audio_entry=eff_audio,
        )
        store.save_segment(
            folder,
            out_entry,
            torch.zeros(1, 1, 1, 1, 1),
            torch.zeros(1, 1, 1, 1),
            sound[0] if sound is not None else None,
        )
        return out_entry

    count = media.window_at_fps(0 if retimed else bake_start, baked_frames, main_fps)[1]

    def _source_frame_time(out_number: int) -> float:
        if not retimed:
            return bake_start + out_number * FPS / float(rate)
        out_t = (out_number + 0.5) * FPS / float(rate)
        src_local = out_t * speed
        if reverse:
            src_local = trimmed_frames - src_local
        src_local = min(max(0.0, src_local), max(0.0, trimmed_frames - 1e-6))
        return trim_in + src_local

    with contextlib.ExitStack() as decoder_stack:
        if freeze is not None:
            src_pick = media.window_at_fps(max(0, int(freeze["source_frame"]) - main_origin), 1, main_fps)[0]
            with contextlib.closing(_frames(main_path, [src_pick], (width, height), fmt)) as freeze_frames:
                held_frame = next(freeze_frames)
            streams = None
            patch_streams = []
        elif fast is not None:
            # Single-pass full-clip patch with trim: slice directly from patch@<id>.mp4 without base blending.
            _, patch_dir, patch_entry = fast
            patch_path = os.path.join(patch_dir or folder, patch_entry["video"]["file"])
            p_fps = patch_entry["video"].get("fps") or FPS
            p_start, p_count = media.window_at_fps(bake_start, baked_frames, p_fps)
            picks, _ = media._picks(p_start, p_count, p_fps, rate, Fraction(0))
            picks = (picks + picks[-1:] * count)[:count]
            streams = {
                clip_id: decoder_stack.enter_context(
                    contextlib.closing(_frames(patch_path, picks, (width, height), fmt))
                )
            }
            patch_streams = []
            held_frame = None
        else:
            used = _used(clip_id, switch)
            streams = {}
            for video in used:
                entry = entries[video]
                e_dir = entry_dirs.get(video, folder)
                fps = entry["video"].get("fps") or FPS
                e_origin = main_origin if video == clip_id else _patch_origin_frame(entry)
                if retimed:
                    picks = [
                        max(0, int(max(0.0, _source_frame_time(number) - e_origin) * float(fps) / FPS))
                        for number in range(count)
                    ]
                else:
                    v_start, v_count = media.window_at_fps(max(0, bake_start - e_origin), baked_frames, fps)
                    picks, _ = media._picks(v_start, v_count, fps, rate, Fraction(0))
                    picks = (picks + picks[-1:] * count)[:count]
                streams[video] = decoder_stack.enter_context(
                    contextlib.closing(_frames(os.path.join(e_dir, entry["video"]["file"]), picks, (width, height), fmt))
                )

            patch_streams = []
            base_context_frames = int(main_entry.get("context_frames") or 0)
            for patch, patch_dir, patch_entry in visual_patches:
                p_fps = patch_entry["video"].get("fps") or FPS
                p_origin = _patch_origin_frame(patch_entry, base_context_frames=base_context_frames)
                p_picks = []
                for number in range(count):
                    frame_time = _source_frame_time(number)
                    if _patch_weight(patch, frame_time) > 0.0:
                        center_time = frame_time if retimed else (bake_start + (number + 0.5) * FPS / float(rate))
                        local_f = max(0.0, center_time - p_origin)
                        p_picks.append(max(0, int(local_f * float(p_fps) / FPS)))
                p_iter = decoder_stack.enter_context(
                    contextlib.closing(
                        _frames(os.path.join(patch_dir or folder, patch_entry["video"]["file"]), p_picks, (width, height), fmt)
                    )
                )
                spatial_mask = patch.get("spatial_mask")
                if spatial_mask is None:
                    spatial_alpha = None
                    mask_cache = None
                    ordered_kfs = None
                elif spatial_mask.get("keyframes"):
                    spatial_alpha = None
                    mask_cache = {}
                    ordered_kfs = sorted(spatial_mask["keyframes"], key=lambda kf: kf["frame"])
                else:
                    spatial_alpha = _load_spatial_mask_yuv420(spatial_mask, width, height)
                    mask_cache = None
                    ordered_kfs = None
                patch_streams.append((patch, p_iter, spatial_alpha, mask_cache, ordered_kfs))
            held_frame = None

        align = (switch or {}).get("align", {})
        fd, temporary = tempfile.mkstemp(dir=folder, prefix=f".{name}.", suffix=".tmp.mp4")
        os.close(fd)
        try:
            with av.open(temporary, mode="w") as container:
                stream = media._add_video_stream(
                    container, rate, width, height, crf, space, media.CODEC_OF_STREAM.get(codec, "H.264"),
                    threads=media._export_encoder_threads(),
                )
                audio_stream = media._add_audio_stream(container, *mp4_sound) if mp4_sound is not None else None
                for number in range(count):
                    if held_frame is not None:
                        picture = held_frame
                    else:
                        arrays = {video: _aligned(next(frames), align.get(video), bits) for video, frames in streams.items()}
                        frame_time = _source_frame_time(number)
                        picture = arrays[clip_id]
                        if switch is not None:
                            for cut in switch["cuts"]:
                                weight = layers.weight(switch, cut, frame_time)
                                if weight <= 0:
                                    break
                                incoming = arrays[cut["to"]]
                                picture = incoming if weight >= 1 else picture.astype(np.float32) * (1 - weight) + incoming * weight
                        for patch, p_iter, spatial_alpha, mask_cache, ordered_kfs in patch_streams:
                            weight = _patch_weight(patch, frame_time)
                            if weight <= 0.0:
                                continue
                            incoming = next(p_iter)
                            frame_alpha = spatial_alpha
                            if frame_alpha is None and mask_cache is not None:
                                frame_alpha = _load_spatial_mask_yuv420(
                                    patch["spatial_mask"],
                                    width,
                                    height,
                                    frame=frame_time,
                                    _image_cache=mask_cache,
                                    _ordered_keyframes=ordered_kfs,
                                )
                            picture = _blend_patch_yuv(picture, incoming, weight, frame_alpha)
                    picture = np.clip(np.rint(picture), 0, (1 << bits) - 1).astype(np.uint16 if bits > 8 else np.uint8)
                    frame = av.VideoFrame.from_ndarray(picture, format=fmt)
                    set_video_color_properties(frame, space)
                    container.mux(stream.encode(frame))
                container.mux(stream.encode(None))
                if audio_stream is not None:
                    media._mux_audio(container, audio_stream, *mp4_sound)
            decoder_stack.close()
            media._replace_with_retry(temporary, path)
            temporary = None
        finally:
            if temporary and os.path.exists(temporary):
                os.remove(temporary)

    out_entry = {
        "stack": clip_id,
        "stem": name,
        "frames": visible,
        "context_frames": 0,
        "played": visible,
        "trim_head_handle": int(trim_head_handle),
        "trim_tail_handle": int(trim_tail_handle),
        "video": {
            "file": name + ".mp4",
            "fps": main_fps,
            "width": width,
            "height": height,
            "frames": count,
            "color_space": space,
            "codec": media.CODEC_OF_STREAM.get(codec, "H.264"),
        },
        "audio_sample_rate": sound[1] if sound is not None else None,
        "sources": sources(
            folder,
            timeline,
            index,
            main_entry,
            layer_entries,
            switch,
            manifest=manifest,
            base_dir=base_dir,
            active_patches=active_patches,
        ),
        "created": datetime.datetime.now().isoformat(timespec="seconds"),
        "timeline": {"box": clip_id},
    }
    _apply_continuity_metadata(
        out_entry,
        folder,
        base_dir,
        main_entry,
        visible,
        trim_in,
        out_ctx,
        incoming_audio_intact,
        video_tail_intact=video_tail_intact,
        audio_tail_intact=audio_tail_intact,
        audio_entry=eff_audio,
        trim_head_handle=trim_head_handle,
    )
    if trim_in > 0:
        out_entry["trim_in"] = trim_in
    store.save_segment(
        folder,
        out_entry,
        torch.zeros(1, 1, 1, 1, 1),
        torch.zeros(1, 1, 1, 1),
        sound[0] if sound is not None else None,
    )
    return out_entry
