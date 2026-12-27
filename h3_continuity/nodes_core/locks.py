"""Leaf sequence locking, naming, notification, and core datatypes for H3 Continuity nodes."""

import hashlib
from .. import timing
import datetime
import os
import re
import threading
import time
from dataclasses import dataclass, field

import folder_paths
import torch

from .. import store
from ..node_contracts import CATEGORY, SegmentType, SequenceType

SEQUENCE_LOCK = threading.RLock()


class _SequenceRWLock:
    """Reentrant per-sequence reader-writer lock with writer preference and reentrant-reader safety."""

    def __init__(self):
        self._cond = threading.Condition(threading.Lock())
        self._readers = {}  # thread_id -> count
        self._writer = None
        self._writer_depth = 0
        self._writers_waiting = 0

    def acquire_read(self):
        tid = threading.get_ident()
        with self._cond:
            if self._writer == tid:
                self._readers[tid] = self._readers.get(tid, 0) + 1
                return
            if self._readers.get(tid, 0) > 0:
                self._readers[tid] += 1
                return
            while self._writer is not None or self._writers_waiting > 0:
                self._cond.wait()
            self._readers[tid] = self._readers.get(tid, 0) + 1

    def release_read(self):
        tid = threading.get_ident()
        with self._cond:
            count = self._readers.get(tid, 0) - 1
            if count <= 0:
                self._readers.pop(tid, None)
            else:
                self._readers[tid] = count
            if not self._readers:
                self._cond.notify_all()

    def acquire_write(self):
        tid = threading.get_ident()
        with self._cond:
            if self._writer == tid:
                self._writer_depth += 1
                return
            if self._readers.get(tid, 0) > 0:
                raise RuntimeError("Cannot upgrade sequence read lock to write lock on the same thread")
            self._writers_waiting += 1
            try:
                while self._writer is not None or self._readers:
                    self._cond.wait()
                self._writer = tid
                self._writer_depth = 1
            finally:
                self._writers_waiting -= 1

    def release_write(self):
        tid = threading.get_ident()
        with self._cond:
            if self._writer != tid:
                raise RuntimeError("release_write called by non-owner thread")
            self._writer_depth -= 1
            if self._writer_depth == 0:
                self._writer = None
                self._cond.notify_all()

    def __enter__(self):
        self.acquire_write()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release_write()
        return False

    def read_context(self):
        return _ReadLockContext(self)


class _ReadLockContext:
    __slots__ = ("_rw",)

    def __init__(self, rw):
        self._rw = rw

    def __enter__(self):
        self._rw.acquire_read()
        return self._rw

    def __exit__(self, exc_type, exc, tb):
        self._rw.release_read()
        return False


_SEQUENCE_LOCKS = {}


_SEQUENCE_LOCKS_GUARD = threading.Lock()


def _rw_lock(folder):
    key = os.path.normcase(os.path.abspath(os.fspath(folder)))
    with _SEQUENCE_LOCKS_GUARD:
        lock = _SEQUENCE_LOCKS.get(key)
        if lock is None:
            lock = _SequenceRWLock()
            _SEQUENCE_LOCKS[key] = lock
        return lock


def sequence_lock(folder):
    """Per-sequence exclusive reentrant lock keyed by normalized folder path."""
    if not folder:
        return SEQUENCE_LOCK
    return _rw_lock(folder)


def sequence_read_lock(folder):
    """Per-sequence shared reader lock allowing concurrent read-only status/takes/regeneration calls."""
    if not folder:
        return SEQUENCE_LOCK
    return _rw_lock(folder).read_context()


UNSAVED = (
    "splice",
    "replace",
    "soundtrack",
    "export_error",
    "layer_ids",
    "defer_full_video",
    "render_patch",
    "render_seed",
    "render_flatten",
    "render_continuous_export",
    "flatten",
    "skip_video_decode",
    "use_raw_audio_vae",
    "audio_only",
    "patch_meta",
    "stack_stem",
    "stack_video",
    "patch_ids",
    "loop_trim",
    "unfreeze_ending",
)


_UNCONNECTED = object()


PREVIEW_FRAMES = 48


def unique_created(folder: str, manifest: dict | None, now: datetime.datetime | None = None) -> tuple[datetime.datetime, str]:
    """Return `(now, created_iso)` strictly distinct from all existing active and archived take `created` IDs."""
    from .. import takes_index as takes
    now = now or datetime.datetime.now()
    existing = set()
    if isinstance(manifest, dict):
        for section in ("segments", "bridges", "layers", "patches"):
            for item in manifest.get(section) or []:
                if isinstance(item, dict) and isinstance(item.get("created"), str) and item["created"]:
                    existing.add(item["created"])
    if folder and os.path.isdir(folder):
        for item in takes.saved_takes(folder):
            entry = item.get("entry") if isinstance(item, dict) else None
            if isinstance(entry, dict) and isinstance(entry.get("created"), str) and entry["created"]:
                existing.add(entry["created"])
    created = now.isoformat(timespec="seconds")
    while created in existing:
        now = now + datetime.timedelta(seconds=1)
        created = now.isoformat(timespec="seconds")
    return now, created


def _frame_to_token(frame_l: int) -> int:
    """Convert an H3 grid-aligned saved-run frame index (`17q` or `17q + 5`) to its exact video token index."""
    if frame_l % timing.GRID_STEP == 0:
        return (frame_l // timing.GRID_STEP) * 5
    return timing.tokens_for_frames(frame_l)


def patch_stem(patch_id: str) -> str:
    """The patch's file stem, unique the way bridges.stem and layers.stem are."""
    if re.fullmatch(r"[a-z0-9]{1,40}", patch_id):
        return f"patch@{patch_id}"
    return "patch@_" + hashlib.sha1(patch_id.encode("utf-8")).hexdigest()[:12]


def decode_raw_audio_latent(audio_vae, audio_latent: torch.Tensor) -> tuple[torch.Tensor, int]:
    """Decode an H3 audio latent via chunked Halo decoding, bypassing ComfyUI `VAEDecodeAudio`'s
    global `std * 5.0` limiter so unedited clip loudness never drifts and long patches stay VRAM-bounded."""
    if audio_vae is None or not hasattr(audio_vae, "decode"):
        raise ValueError("H3 Save Segment: audio_vae with decode() is required for raw audio decoding.")
    from .. import audio_halo
    return audio_halo.decode_audio_halo(audio_vae, audio_latent, normalize="raw")


def sequences_root():
    return os.path.join(folder_paths.get_output_directory(), "h3_sequences")


@dataclass
class SequenceRef:
    name: str
    folder: str
    index: int
    base: dict | None
    video: torch.Tensor | None
    audio: torch.Tensor | None


@dataclass
class SegmentPlan:
    sequence: SequenceRef
    context_frames: int
    carried_ticks: int
    frames: int
    latent_size: tuple
    carried_video: torch.Tensor | None
    carried_audio: torch.Tensor | None
    description: str = ""
    timeline: dict | None = None
    preserve_following: bool = False
    ending_video: torch.Tensor | None = None
    ending_audio: torch.Tensor | None = None
    timeline_complete: bool = False
    carried_audio_start: int = 0
    # The Timeline's box ids in order: saving numbers every saved segment by its box (store.align).
    box_order: list | None = None
    # One queued regeneration's consent, never persisted into a take's metadata.
    regeneration: dict | None = None
    # A Timeline with several videos in a clip: puts each clip's stack in its segment's place (stacks.restacker).
    restack: object = None
    # Post-save bridge splice resolver `(folder, manifest) -> list[dict]` (runtime-only, never persisted).
    bridge_splicer: object = None
    protection_source: dict | None = None
    protection_receipt: object | None = None
    audio_vae: object = None
    patch_meta: dict | None = None
    audio_continuation: str = "freeze"
    lora_overrides: list = field(default_factory=list)

    def get(self, key: str, default=None):
        """Read optional runtime/patch metadata from timeline, patch_meta, or dataclass attributes."""
        if isinstance(self.timeline, dict) and key in self.timeline:
            return self.timeline[key]
        if isinstance(self.patch_meta, dict) and key in self.patch_meta:
            return self.patch_meta[key]
        if hasattr(self, key):
            value = getattr(self, key)
            return default if value is None else value
        return default


def _plural(count, word):
    return f"{word}{'s' if count != 1 else ''}"


def _notify(name):
    """Tells open Studios that a sequence's full video changed, so they ask for status again."""
    import sys
    instance = getattr(getattr(sys.modules.get("server"), "PromptServer", None), "instance", None)
    if instance is not None:
        try:
            instance.send_sync("h3c-full-video", {"name": name})
        except Exception:
            pass


def _prune_video_files(folder, name, suffix, keep_file=None):
    """Remove superseded `{name}{suffix}` and dated `{name}{stem}_*.mp4` files except `keep_file`."""
    stem = f"{name}{suffix.removesuffix('.mp4')}"
    try:
        entries = os.listdir(folder)
    except OSError:
        return
    for file in entries:
        if file != keep_file and (file == f"{stem}.mp4" or (file.startswith(f"{stem}_") and file.endswith(".mp4"))):
            try:
                os.remove(os.path.join(folder, file))
            except OSError:
                pass

