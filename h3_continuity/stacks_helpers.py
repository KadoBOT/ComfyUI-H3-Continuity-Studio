"""Pure clip-edit, take-resolution, and patch-metadata helpers for stacks.

Extracted from ``stacks.py`` so ``patches``, ``bridges``, ``protection``,
``box_checks``, ``visual_memory``, and ``nodes_core`` can query clip edits and
resolve base/patch entries without importing the full FFmpeg/PyAV compositing
engine in ``stacks.py``.
"""

import hashlib
import os
import re

from . import store, takes_index
from .timeline_core import frame_grid as rules

AUDIO_MODE_ALIASES = {"preserve_source": "keep_original"}
PATCH_AUDIO_CROSSFADE_SECONDS = 0.020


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


def _box_freeze(timeline, index: int):
    freeze_list = getattr(timeline, "freeze", None) or []
    return freeze_list[index] if index < len(freeze_list) else None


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


def has_clip_edits(timeline, index: int) -> bool:
    """Whether box `index` carries any non-destructive clip-edits-1 transform requiring compositing."""
    if not 0 <= index < len(timeline.boxes):
        return False
    if _box_freeze(timeline, index) is not None:
        return True
    if _box_source_take(timeline, index) is not None:
        return True
    if _box_audio_source_take(timeline, index) is not None:
        return True
    trim_in, trim_end, base_frames = _box_trim(timeline, index)
    if trim_in > 0 or trim_end < base_frames:
        return True
    return any(not p.get("bypass", False) for p in _box_patches(timeline, index))


class TakeIndex:
    """Lazy request-scoped index of archived takes in `folder`, mapping `created` -> `(take_dir, entry)`.

    Scans `takes_index.saved_takes(folder)` at most once on the first archived-take lookup and preserves
    exact `saved_takes` tie-breaking order (newest folder first)."""

    def __init__(self, folder: str | None, *, cancelled=None):
        self.folder = folder
        self._cancelled = cancelled
        self._by_created: dict | None = None

    def find(self, created_id: str | None) -> tuple[str, dict] | None:
        if not created_id or not self.folder:
            return None
        if self._by_created is None:
            by_created: dict = {}
            kwargs = {"cancelled": self._cancelled} if self._cancelled is not None else {}
            for item in takes_index.saved_takes(self.folder, **kwargs):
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
        for item in takes_index.saved_takes(folder):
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


def is_stale_ai_patch(
    patch: dict,
    manifest_entry: dict | None,
    active_base_created: str | None,
) -> bool:
    """Whether a rendered AI patch was produced against a different base take than `active_base_created`."""
    kind = patch.get("kind")
    audio_mode = patch.get("audio_mode")
    is_ai = kind in ("ai_chunk", "keyframe_chunk") or audio_mode == "ai_audio_only"
    if not is_ai or manifest_entry is None:
        return False
    return manifest_entry.get("base_take") != active_base_created


def _active_patches(
    folder: str,
    timeline,
    manifest: dict | None,
    index: int,
    main_entry: dict | None,
    take_index: TakeIndex | None = None,
) -> list[tuple[dict, str | None, dict | None]]:
    """Return sorted active, non-stale `(patch, patch_dir, patch_entry)` tuples for clip `index`."""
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
        if is_stale_ai_patch(patch, patch_entry, active_base_created):
            continue
        if kind in ("ai_chunk", "keyframe_chunk", "take"):
            video = patch_entry.get("video")
            if not video or not os.path.isfile(os.path.join(patch_dir, video["file"])):
                continue
        elif kind == "audio_patch" and audio_mode == "ai_audio_only":
            if not store.has_segment_latents(patch_dir, patch_entry):
                continue
        result.append((patch, patch_dir, patch_entry))
    result.sort(key=lambda item: (item[0]["in_frame"], item[0]["out_frame"], str(item[0].get("id") or "")))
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
