"""ComfyUI nodes: H3 Sequence, H3 Continue, H3 Continuation Model and H3 Save Segment."""

import copy
import datetime
import hashlib
import json
import math
import os
import re
import shutil
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field

import torch

import folder_paths
from comfy_api.latest import io, ui

from . import atomic_io, audio_tracks, bridges, continuity_resolution, disk_cache, generation_history, latents, media, run_record, scene_join, store, timing, validation
from .interrupt import check_interrupted

CATEGORY = "H3 Continuity"
SequenceType = io.Custom("H3C_SEQUENCE")
SegmentType = io.Custom("H3C_SEGMENT")
# Legacy global lock kept exported for backward compatibility; internal callers use per-sequence RW locks.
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
# The Timeline hands H3 Save these record keys for this save only; saved entries never hold them.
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
    "flatten_meta",
    "loop_trim",
    "unfreeze_ending",
    "generative_extend_stitch",
)
# Sentinel distinguishing an omitted/unconnected optional lazy socket from a connected unevaluated one (None).
_UNCONNECTED = object()
# Frames of footage a candidate's previews show on each side of it.
PREVIEW_FRAMES = 48


def unique_created(folder: str, manifest: dict | None, now: datetime.datetime | None = None) -> tuple[datetime.datetime, str]:
    """Return `(now, created_iso)` strictly distinct from all existing active and archived take `created` IDs."""
    from . import takes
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


def decode_raw_audio_latent(
    audio_vae,
    audio_latent: torch.Tensor,
    *,
    room_tone_profile=None,
    room_tone_join: str = "continue",
) -> tuple[torch.Tensor, int]:
    """Decode an H3 audio latent via chunked Halo decoding, bypassing ComfyUI `VAEDecodeAudio`'s
    global `std * 5.0` limiter so unedited clip loudness never drifts and long patches stay VRAM-bounded.

    Optional `room_tone_profile` and `room_tone_join` forward to `audio_halo.decode_audio_halo` so
    single-segment callers can opt into scene room-tone matching cleanly.
    """
    if audio_vae is None or not hasattr(audio_vae, "decode"):
        raise ValueError("H3 Save Segment: audio_vae with decode() is required for raw audio decoding.")
    from . import audio_halo
    return audio_halo.decode_audio_halo(
        audio_vae,
        audio_latent,
        normalize="raw",
        room_tone_profile=room_tone_profile,
        room_tone_join=room_tone_join,
    )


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
    freenoise_window: int = 0
    cumulative_frames: int = 0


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
    carried_audio_source_start: int | None = None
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
    scene_lora_source: dict | None = None
    audio_vae: object = None
    patch_meta: dict | None = None
    audio_continuation: str = "freeze"
    soft_prefix: object = None
    freenoise_window: int = 0
    lora_overrides: list = field(default_factory=list)
    # Stripped fresh base latents for generative head-extend stitching (runtime-only, never persisted).
    ge_base_video: torch.Tensor | None = None
    ge_base_audio: torch.Tensor | None = None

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


def prepare_segment(sequence, latent, context_frames, carry_audio, positive=None, negative=None, node="H3 Continue", *, audio_context_frames=0,
                    noise_vae=None, audio_feather=0, audio_continuation="freeze",
                    soft_prefix_sigma=0.0, soft_prefix_tail_tokens=3, cumulative_frames=None):
    """Carries the end of the previous segment into `latent`. Returns the latent, the conditionings
    without guides inside the carried frames, the SegmentPlan for H3 Save Segment and the number of
    removed guides. Without a previous latent nothing is carried and `latent` is returned as is."""
    from . import soft_prefix_subspace
    soft_sigma, soft_tail, _ = soft_prefix_subspace.validate_soft_prefix_params(
        soft_prefix_sigma, soft_prefix_tail_tokens, node=node
    )
    video, audio = latents.split_h3_latent(latent, node)
    frames = timing.frames_for_tokens(video.shape[2])
    size = tuple(video.shape[3:])
    fn_win = int(getattr(sequence, "freenoise_window", 0) or 0)
    if sequence.video is None:
        return latent, positive, negative, SegmentPlan(sequence, 0, 0, frames, size, None, None,
                                                       freenoise_window=fn_win), 0
    context = int(context_frames)
    eff_cum = cumulative_frames if cumulative_frames is not None else getattr(sequence, "cumulative_frames", 0)
    eff_cum = max(0, int(eff_cum)) if eff_cum else 0
    out, carried_video, carried_audio, ticks = latents.build_continuation(
        latent, sequence.video, sequence.audio, context, carry_audio, node=node, audio_context_frames=audio_context_frames,
        noise_vae=noise_vae, audio_feather=audio_feather, audio_continuation=audio_continuation,
        cumulative_frames=eff_cum or None)
    soft_cfg = None
    if soft_sigma > 0.0:
        out, soft_cfg = soft_prefix_subspace.build_soft_prefix_latent(
            out, carried_video, soft_prefix_sigma=soft_sigma, tail_tokens=soft_tail, node=node
        )
    positive, removed_positive = latents.drop_guides_before(positive, context)
    negative, removed_negative = latents.drop_guides_before(negative, context)
    source_frames = timing.frames_for_tokens(sequence.video.shape[2])
    if carry_audio and audio_continuation == "guide" and sequence.audio is not None:
        if positive is None:
            raise ValueError(f"{node}: audio_continuation='guide' requires a connected positive conditioning.")
        guide_audio, target_start, _ = latents.extract_audio_guide(
            source_frames, sequence.audio, context, audio_context_frames,
            cumulative_frames=eff_cum or None, target_frames=frames, target_ticks=int(audio.shape[-1]),
        )
        positive = latents.inject_audio_guide(positive, guide_audio, target_start, max_ticks=int(audio.shape[-1]))
    plan = SegmentPlan(sequence, context, ticks, frames, size, carried_video, carried_audio,
                       audio_continuation=audio_continuation if carry_audio else "freeze",
                       soft_prefix=soft_cfg,
                       freenoise_window=fn_win)
    if carry_audio and ticks and sequence.audio is not None:
        source_start, target_start, _ = timing.audio_context_window(
            source_frames, sequence.audio.shape[-1], context, audio_context_frames,
            cumulative_frames=eff_cum or None, target_frames=frames, target_ticks=int(audio.shape[-1]),
        )
        plan.carried_audio_start = target_start
        base_frames = int((sequence.base or {}).get("frames") or source_frames)
        if eff_cum > 0 and source_frames == base_frames:
            plan.carried_audio_source_start = source_start
    else:
        plan.carried_audio_start = 0
    return out, positive, negative, plan, max(removed_positive, removed_negative)


class H3C_Sequence(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_Sequence",
            hidden=[io.Hidden.extra_pnginfo],
            display_name="H3 Sequence",
            category=CATEGORY,
            description="Deprecated: use H3 Timeline. Picks the long-video sequence and the segment this run "
                        "continues. Connect sequence to H3 Continue and last_frame to your first-frame, reference "
                        "or prompt nodes.",
            is_deprecated=True,
            inputs=[
                io.String.Input("name", default="sequence", tooltip="Folder under output/h3_sequences."),
                io.Int.Input("continue_from", default=-1, min=-1, max=9999,
                             tooltip="-1 continues the latest segment. N continues segment N; saving replaces "
                                     "N+1 and later, keeping the old takes in takes/. 0 starts over as segment 1."),
                io.Image.Input("start_image", optional=True,
                               tooltip="Returned as last_frame when there is no previous segment, so segment 1 "
                                       "can use the same wiring."),
                io.Int.Input("freenoise_window", default=0, min=0, max=2000, step=17, optional=True, advanced=True,
                             tooltip="Optional FreeNoise base window in 24 fps frames (snapped to 17f H3 5-token "
                                     "cycles; 0 = disabled / exact pass-through)."),
            ],
            outputs=[
                SequenceType.Output(display_name="sequence"),
                io.Image.Output(display_name="last_frame"),
                io.String.Output(display_name="previous_description"),
                io.String.Output(display_name="info"),
            ],
        )

    @classmethod
    def fingerprint_inputs(cls, name=None, continue_from=None, freenoise_window=0, **kwargs):
        if not isinstance(name, str) or continue_from is None:
            return float("nan")
        fn_win = int(freenoise_window or 0)
        return validation.safe_fingerprint(
            lambda: (
                f"{store.manifest_fingerprint(store.sequence_dir(sequences_root(), name))}:{continue_from}"
                + (f":fn{fn_win}" if fn_win > 0 else "")
            )
        )

    @classmethod
    def validate_inputs(cls, name=None, continue_from=None, freenoise_window=None, **kwargs):
        checks = [
            validation.validate_int_range(continue_from, label="continue_from", min_value=-1, max_value=9999,
                                          node="H3 Sequence"),
            validation.validate_int_range(freenoise_window, label="freenoise_window", min_value=0, max_value=2000,
                                          node="H3 Sequence"),
        ]
        if name is not None:
            if not isinstance(name, str):
                checks.append("H3 Sequence: name must be a string.")
            else:
                checks.append(validation.validate_callable(store.validate_name, name))
        return validation.first_error(*checks)

    @classmethod
    def execute(cls, name, continue_from, start_image=None, freenoise_window=0) -> io.NodeOutput:
        from .timeline_api.service import authorize_sequence, sequence_owner
        authorize_sequence(name, sequence_owner(cls), "sequence")
        fn_win = int(freenoise_window or 0)
        if fn_win < 0:
            raise ValueError(f"H3 Sequence: freenoise_window must be >= 0, got {fn_win}")
        folder = store.sequence_dir(sequences_root(), name)
        name = os.path.basename(folder)
        manifest = store.load_manifest(folder)
        base, index = store.resolve_base(manifest, continue_from)
        video = audio = None
        description = ""
        if base is None:
            last_frame = start_image if start_image is not None else torch.zeros(1, 64, 64, 3)
        else:
            video, audio = store.load_segment_latents(folder, base)
            last_frame = store.load_last_frame(folder, base)
            if last_frame is None:
                width, height = latents.pixel_size(video)
                last_frame = torch.zeros(1, height, width, 3)
            description = base.get("description", "")
        count = len(manifest["segments"])
        info = f"sequence '{name}': "
        info += f"{count} {_plural(count, 'segment')}, {store.sequence_seconds(manifest):.1f} s. " if count else "new. "
        info += f"This run writes segment {index}" + (f", continuing from segment {base['index']}." if base else ".")
        if index <= count:
            moved = f"segments {index}-{count}" if count > index else f"segment {index}"
            info += f" Saving it moves {moved} to takes/."
        cum_frames = store.scene_cumulative_frames(manifest, base) if base is not None else 0
        return io.NodeOutput(
            SequenceRef(name, folder, index, base, video, audio, freenoise_window=fn_win, cumulative_frames=cum_frames),
            last_frame, description, info,
        )


class H3C_Continue(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_Continue",
            display_name="H3 Continue",
            category=CATEGORY,
            description="Deprecated: use H3 Timeline. Place between the H3 conditioning node and the sampler. "
                        "Copies the end of the previous segment's latent (video and audio) into the start of this "
                        "run and freezes it, so the new segment continues the motion and sound. On the first "
                        "segment it changes nothing.",
            is_deprecated=True,
            inputs=[
                SequenceType.Input("sequence"),
                io.Latent.Input("latent", tooltip="This run's H3 audio+video latent, e.g. from MiniMax H3 Image to "
                                                  "Video or Reference to Video."),
                io.Combo.Input("context_frames", options=list(timing.CONTEXT_OPTIONS), default="39",
                               tooltip="Frames carried from the previous segment: 22 = 0.9 s, 39 = 1.6 s, 90 = 3.75 s, "
                                       "141 = 5.9 s. Longer carries more memory but leaves fewer new frames."),
                io.Boolean.Input("carry_audio", default=True,
                                 tooltip="Also carry and freeze the matching audio. Off: the whole soundtrack "
                                         "is generated fresh."),
                io.Conditioning.Input("positive", optional=True,
                                      tooltip="Guides that land inside the carried frames are removed."),
                io.Conditioning.Input("negative", optional=True),
                io.Int.Input('audio_context_frames', optional=True, default=0, min=0,
                             tooltip='Incoming audio context in 24 fps frames; 0 follows video. Longer requests are bounded to the video context. Ending pins stay full length.'),
                io.Combo.Input('audio_continuation', options=['freeze', 'guide'], default='freeze', optional=True,
                               tooltip='freeze: freeze carried audio in the target latent. guide: keep target audio free (audio_mask=1.0) and condition via native cond_audio keyframe.'),
                io.Float.Input('soft_prefix_sigma', optional=True, default=0.0, min=0.0, max=0.08, step=0.005,
                               tooltip='Opt-in CausVid / Diffusion-Forcing monotone tail-ramped prefix micro-uncertainty (0.0 = exact frozen pass-through; try 0.02-0.05 on long chains). Connect model (or use H3C_ContinuityProtection or H3C_SeamLatentPolish before VAEDecode) so carried prefix tokens are restored before decoding and decoded video frames match saved latents.'),
                io.Int.Input('soft_prefix_tail_tokens', optional=True, default=3, min=1, max=16,
                             tooltip='Trailing carried prefix video tokens ramped smoothly up to soft_prefix_sigma while leading anchor tokens stay frozen at 0.0.'),
                io.Model.Input('model', optional=True,
                               tooltip='Optional model pass-through. When soft_prefix_sigma > 0, attaches a lightweight OUTER_SAMPLE wrapper that restores exact carried prefix tokens immediately after sampling so VAEDecode and H3C_SeamLatentPolish see zero prefix drift. Passed through untouched when soft_prefix_sigma == 0.0.'),
            ],
            outputs=[
                io.Latent.Output(display_name="latent"),
                io.Conditioning.Output(display_name="positive"),
                io.Conditioning.Output(display_name="negative"),
                SegmentType.Output(display_name="segment"),
                io.String.Output(display_name="info"),
                io.Model.Output(display_name="model"),
            ],
        )

    @classmethod
    def validate_inputs(cls, context_frames=None, audio_context_frames=None, audio_continuation=None,
                        soft_prefix_sigma=None, soft_prefix_tail_tokens=None, **kwargs):
        return validation.first_error(
            validation.validate_context_frames(context_frames, timing.CONTEXT_OPTIONS, node="H3 Continue"),
            validation.validate_int_range(audio_context_frames, label="audio_context_frames", min_value=0,
                                          node="H3 Continue"),
            validation.validate_choice(audio_continuation, ("freeze", "guide"), label="audio_continuation",
                                       node="H3 Continue"),
            validation.validate_float_range(soft_prefix_sigma, label="soft_prefix_sigma", min_value=0.0, max_value=0.08,
                                            node="H3 Continue"),
            validation.validate_int_range(soft_prefix_tail_tokens, label="soft_prefix_tail_tokens", min_value=1,
                                          max_value=16, node="H3 Continue"),
        )

    @classmethod
    def execute(cls, sequence, latent, context_frames, carry_audio, positive=None, negative=None,
                audio_context_frames=0, audio_continuation="freeze",
                soft_prefix_sigma=0.0, soft_prefix_tail_tokens=3, model=None) -> io.NodeOutput:
        out, positive, negative, plan, removed = prepare_segment(
            sequence, latent, context_frames, carry_audio, positive, negative,
            audio_context_frames=audio_context_frames, audio_continuation=audio_continuation,
            soft_prefix_sigma=soft_prefix_sigma, soft_prefix_tail_tokens=soft_prefix_tail_tokens)
        out_model = model
        frames = plan.frames
        if sequence.video is None:
            info = (f"Segment {sequence.index}: first segment, nothing carried; "
                    f"{frames} frames ({timing.seconds(frames):.2f} s).")
            return io.NodeOutput(out, positive, negative, plan, info, out_model)
        context, ticks = plan.context_frames, plan.carried_ticks
        new = frames - context
        info = (f"Segment {sequence.index}: carrying the last {context} frames ({timing.seconds(context):.2f} s)"
                + (f" and {ticks} audio ticks" if ticks else ", video only")
                + f" of segment {sequence.base['index']}; {new} new frames ({timing.seconds(new):.2f} s).")
        if removed:
            info += f" Removed {removed} {_plural(removed, 'guide')} inside the carried frames."
        if plan.carried_audio_start:
            info += f" Audio frozen at target ticks {plan.carried_audio_start}–{plan.carried_audio_start + ticks}."
        if plan.soft_prefix is not None:
            tail_n = plan.soft_prefix.effective_tail_tokens
            info += f" Soft-prefix micro-uncertainty {plan.soft_prefix.sigma:.3f} on last {tail_n} prefix {_plural(tail_n, 'token')}."
            if model is not None:
                from . import soft_prefix_subspace
                out_model, _ = soft_prefix_subspace.attach_soft_prefix_restorer(
                    model,
                    carried_video=plan.carried_video,
                    carried_audio=plan.carried_audio,
                    audio_start=plan.carried_audio_start,
                    ending_video=plan.ending_video,
                    ending_audio=plan.ending_audio,
                )
                info += " Sampler-exit prefix restoration attached."
        return io.NodeOutput(out, positive, negative, plan, info, out_model)


_UNSET = object()
_CLIP_STRENGTH_INPUTS = continuity_resolution._CLIP_STRENGTH_INPUTS


def _seam_lora_fingerprint(seam_lora_strength=0.0):
    """Return a deterministic off-sentinel when seam_lora_strength <= 0, or stamp the bundled seam LoRA file."""
    return disk_cache.bundled_weight_fingerprint(
        "seam_lora",
        continuity_resolution.seam_lora_path,
        continuity_resolution.seam_lora_filename,
        seam_lora_strength,
    )


_is_lora_stack_link_key = continuity_resolution._is_lora_stack_link_key
_extract_static_lora_names_from_inputs = continuity_resolution._extract_static_lora_names_from_inputs
_resolve_static_lora_stack_names = continuity_resolution.resolve_static_lora_stack_names


def _lookup_dynprompt_node(dynprompt, unique_id):
    if dynprompt is None or unique_id is None:
        return None
    str_id = str(unique_id)
    if dynprompt.has_node(str_id):
        return dynprompt.get_node(str_id)
    if unique_id != str_id and dynprompt.has_node(unique_id):
        return dynprompt.get_node(unique_id)
    return None


def _validate_stg_inputs(
    *,
    stg_scale=None,
    stg_mode=None,
    stg_blocks=None,
    stg_start=None,
    stg_end=None,
    node: str,
) -> str | None:
    """Validate optional STG parameters for ComfyUI preflight while preserving the ``None``-safe contract."""
    from . import continuity_stg

    scale_err = validation.validate_float_range(
        stg_scale, label="stg_scale", min_value=0.0, max_value=5.0, node=node,
    )
    mode_err = validation.validate_choice(
        stg_mode, continuity_stg.STG_MODES, label="stg_mode", node=node,
    )

    blocks_err = None
    if stg_blocks is not None:
        if not isinstance(stg_blocks, str):
            blocks_err = f"{node}: stg_blocks must be a string; got {stg_blocks!r}."
        else:
            try:
                parsed_blocks = continuity_stg.parse_stg_blocks(stg_blocks, who=node)
            except ValueError as error:
                blocks_err = str(error)
            else:
                if (
                    scale_err is None
                    and stg_scale is not None
                    and float(stg_scale) > 0.0
                    and not parsed_blocks
                ):
                    blocks_err = f"{node}: stg_blocks must specify at least one DiT block when stg_scale > 0."

    start_err = validation.validate_float_range(
        stg_start, label="stg_start", min_value=0.0, max_value=1.0, node=node,
    )
    end_err = validation.validate_float_range(
        stg_end, label="stg_end", min_value=0.0, max_value=1.0, node=node,
    )
    window_err = None
    if start_err is None and end_err is None and stg_start is not None and stg_end is not None:
        start = float(stg_start)
        end = float(stg_end)
        if start > end:
            window_err = f"{node}: stg_start ({start:g}) must be <= stg_end ({end:g})."

    for err in (scale_err, mode_err, blocks_err, start_err, end_err, window_err):
        if err:
            return err
    return None


class H3C_ContinuationModel(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        from . import continuity_stg
        return io.Schema(
            node_id="H3C_ContinuationModel",
            display_name="H3 Continuation Model",
            category=CATEGORY,
            description="Samples boxes that continue the box before (and bridges) with continuation_model, for "
                        "example the model with a LoRA trained for continuations, and every other box with model. "
                        "Optionally applies Veda-compatible Context-Contrastive Spatio-Temporal Guidance (STG) "
                        "when stg_scale > 0.",
            inputs=[
                io.Model.Input("model", tooltip="The model for boxes that start fresh or cut."),
                SegmentType.Input("segment", tooltip="From H3 Timeline or H3 Continue."),
                io.Model.Input("continuation_model", optional=True,
                               tooltip="The model for continuing boxes. Unconnected: every box uses model."),
                io.Float.Input("seam_lora_strength", default=0.0, min=0.0, max=2.0, step=0.05,
                               optional=True, advanced=True,
                               tooltip="Opt-in bundled H3 seam-continuity LoRA strength on continuing boxes "
                                       "(0 = off, default render output unchanged)."),
                io.Boolean.Input("seam_lora_scoped", default=False, optional=True, advanced=True,
                                 tooltip="When seam_lora_strength > 0, apply via quantized-safe seam-window-scoped "
                                         "FP32 sidecar hooks instead of global ModelPatcher weight patching."),
                io.Float.Input("stg_scale", default=continuity_stg.DEFAULT_STG_SCALE, min=0.0, max=5.0, step=0.05,
                               optional=True,
                               tooltip="Veda-compatible Context-Contrastive STG strength for CFG=1 distilled H3 "
                                       "(0.0 = off, exact pass-through; try 0.5-1.2)."),
                io.Combo.Input("stg_mode", options=list(continuity_stg.STG_MODES),
                               default=continuity_stg.DEFAULT_STG_MODE, optional=True,
                               tooltip="context_contrast: steers toward strict prefix continuity and away from "
                                       "unanchored pop-ins. temporal_skip: classic video STG residual skip on "
                                       "generated tokens. hybrid: combines prefix contrast and temporal skip."),
                io.String.Input("stg_blocks", default=continuity_stg.DEFAULT_STG_BLOCKS, optional=True,
                                tooltip="DiT double_block indices or ranges perturbed during STG (default '28')."),
                io.Float.Input("stg_start", default=continuity_stg.DEFAULT_STG_START, min=0.0, max=1.0, step=0.01,
                               optional=True,
                               tooltip="Normalized step/sigma progress where STG begins (default 0.10)."),
                io.Float.Input("stg_end", default=continuity_stg.DEFAULT_STG_END, min=0.0, max=1.0, step=0.01,
                               optional=True,
                               tooltip="Normalized step/sigma progress where STG ends (default 0.38; ~2 of 8 steps)."),
            ],
            outputs=[io.Model.Output(display_name="model")],
        )

    @classmethod
    def validate_inputs(cls, stg_scale=None, stg_mode=None, stg_blocks=None, stg_start=None, stg_end=None,
                        seam_lora_strength=None, seam_lora_scoped=None, **kwargs):
        scoped_err = (
            f"H3 Continuation Model: seam_lora_scoped must be a boolean; got {seam_lora_scoped!r}."
            if seam_lora_scoped is not None and not isinstance(seam_lora_scoped, bool)
            else None
        )
        return validation.first_error(
            _validate_stg_inputs(
                stg_scale=stg_scale,
                stg_mode=stg_mode,
                stg_blocks=stg_blocks,
                stg_start=stg_start,
                stg_end=stg_end,
                node="H3 Continuation Model",
            ),
            validation.validate_float_range(
                seam_lora_strength, label="seam_lora_strength", min_value=0.0, max_value=2.0,
                node="H3 Continuation Model",
            ),
            scoped_err,
        )

    @classmethod
    def fingerprint_inputs(cls, seam_lora_strength=0.0, **kwargs):
        return _seam_lora_fingerprint(seam_lora_strength)

    @classmethod
    def execute(
        cls,
        model,
        segment,
        continuation_model=None,
        stg_scale=0.0,
        stg_mode="context_contrast",
        stg_blocks="28",
        stg_start=0.10,
        stg_end=0.38,
        seam_lora_strength=0.0,
        seam_lora_scoped=False,
    ) -> io.NodeOutput:
        from . import continuity_stg
        continues = getattr(segment, "carried_video", None) is not None
        selected = continuation_model if continues and continuation_model is not None else model
        fn_win = int(getattr(segment, "freenoise_window", 0) or 0)
        if fn_win > 0 and hasattr(selected, "clone"):
            from . import freenoise
            selected = freenoise.patch_model_freenoise(selected, window_frames=fn_win)
        if continues and float(seam_lora_strength or 0.0) > 0.0:
            from . import learned_continuity
            selected = learned_continuity.apply_seam_continuity_lora(
                selected,
                strength=float(seam_lora_strength),
                seam_scoped=bool(seam_lora_scoped),
            )
        guided = continuity_stg.apply_continuity_stg(
            selected,
            segment,
            stg_scale=stg_scale,
            stg_mode=stg_mode,
            stg_blocks=stg_blocks,
            stg_start=stg_start,
            stg_end=stg_end,
        )
        return io.NodeOutput(guided)


def _iter_router_loras(lora_stack=None, lora_overrides=None):
    """Yield ordered (lora_name, strength_model, strength_clip) tuples from lora_stack then per-clip overrides."""
    for item in lora_stack or ():
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        name = item[0]
        if not isinstance(name, str) or not name.strip() or name in ("None",):
            continue
        sm = float(item[1])
        sc = float(item[2]) if len(item) >= 3 and item[2] is not None else 0.0
        if sm == 0.0 and sc == 0.0:
            continue
        yield (name.strip(), sm, sc)
    for override in lora_overrides or ():
        if not isinstance(override, dict) or not override.get("enabled", True):
            continue
        name = override.get("name")
        if not isinstance(name, str) or not name.strip() or name in ("None",):
            continue
        sm = float(override.get("strength_model", 1.0))
        sc_raw = override.get("strength_clip")
        sc = 0.0 if sc_raw is None else float(sc_raw)
        if sm == 0.0 and sc == 0.0:
            continue
        yield (name.strip(), sm, sc)


_CLIP_LORA_CACHE: OrderedDict = OrderedDict()
_CLIP_LORA_CACHE_LOCK = threading.Lock()
_CLIP_LORA_CACHE_MAX = 8


def _clip_lora_cache_key(lora_path: str):
    """Build a cache key from resolved path and stat metadata, falling back for virtual/mocked paths."""
    return continuity_resolution.file_stat_key(lora_path)


def clear_clip_lora_cache() -> None:
    """Clear the bounded in-memory LoRA state-dict cache used by H3C_ClipLoraRouter."""
    with _CLIP_LORA_CACHE_LOCK:
        _CLIP_LORA_CACHE.clear()


def _load_clip_lora_cached(lora_path: str):
    """Load a LoRA state dict through a bounded, thread-safe LRU cache keyed by path and file stat."""
    key = _clip_lora_cache_key(lora_path)
    with _CLIP_LORA_CACHE_LOCK:
        cached = _CLIP_LORA_CACHE.get(key)
        if cached is not None:
            _CLIP_LORA_CACHE.move_to_end(key)
            return cached
    import comfy.utils
    lora_sd = comfy.utils.load_torch_file(lora_path, safe_load=True)
    with _CLIP_LORA_CACHE_LOCK:
        stale_keys = [k for k in _CLIP_LORA_CACHE if k[0] == key[0] and k != key]
        for stale in stale_keys:
            _CLIP_LORA_CACHE.pop(stale, None)
        _CLIP_LORA_CACHE[key] = lora_sd
        _CLIP_LORA_CACHE.move_to_end(key)
        limit = max(0, int(_CLIP_LORA_CACHE_MAX))
        while len(_CLIP_LORA_CACHE) > limit:
            _CLIP_LORA_CACHE.popitem(last=False)
    return lora_sd


def apply_clip_loras_to_clip(clip, lora_overrides):
    """Apply active per-clip lora_overrides with non-zero strength_clip to a cloned clip
    without mutating the shared upstream clip."""
    if clip is None:
        return clip
    entries = [
        (lora_name, strength_clip)
        for lora_name, _strength_model, strength_clip in _iter_router_loras(lora_overrides=lora_overrides)
        if strength_clip != 0.0
    ]
    if not entries:
        return clip
    import comfy.sd
    active_clip = clip
    for lora_name, strength_clip in entries:
        lora_path = folder_paths.get_full_path("loras", lora_name)
        if not lora_path:
            raise ValueError(f"H3 Timeline: LoRA '{lora_name}' was not found in models/loras.")
        lora_sd = _load_clip_lora_cached(lora_path)
        _, active_clip = comfy.sd.load_lora_for_models(
            None, active_clip, lora_sd, 0.0, strength_clip
        )
    return active_clip


def apply_clip_loras(
    model,
    clip,
    segment,
    continuation_model=None,
    lora_stack=None,
    seam_lora_strength=0.0,
    seam_lora_scoped=False,
    stg_scale=0.0,
    stg_mode="context_contrast",
    stg_blocks="28",
    stg_start=0.10,
    stg_end=0.38,
):
    """Select base vs continuation model, apply FreeNoise rescheduling, optional bundled seam LoRA
    on continuing clips, optional lora_stack + per-clip lora_overrides, and optional Context-Contrastive
    STG guidance in order without mutating the shared upstream base model or clip."""
    continues = getattr(segment, "carried_video", None) is not None
    active_model = continuation_model if continues and continuation_model is not None else model
    fn_win = int(getattr(segment, "freenoise_window", 0) or 0)
    if fn_win > 0 and hasattr(active_model, "clone"):
        from . import freenoise
        active_model = freenoise.patch_model_freenoise(active_model, window_frames=fn_win)
    if continues and float(seam_lora_strength or 0.0) > 0.0:
        from . import learned_continuity
        active_model = learned_continuity.apply_seam_continuity_lora(
            active_model,
            strength=float(seam_lora_strength),
            seam_scoped=bool(seam_lora_scoped),
        )
    active_clip = clip
    overrides = getattr(segment, "lora_overrides", None)
    effective_entries = []
    for lora_name, strength_model, strength_clip in _iter_router_loras(lora_stack=lora_stack, lora_overrides=overrides):
        eff_clip_strength = strength_clip if active_clip is not None else 0.0
        if strength_model == 0.0 and eff_clip_strength == 0.0:
            continue
        effective_entries.append((lora_name, strength_model, eff_clip_strength))
    if effective_entries:
        import comfy.sd
        for lora_name, strength_model, eff_clip_strength in effective_entries:
            lora_path = folder_paths.get_full_path("loras", lora_name)
            if not lora_path:
                raise ValueError(f"H3 Clip LoRA Router: LoRA '{lora_name}' was not found in models/loras.")
            lora_sd = _load_clip_lora_cached(lora_path)
            active_model, active_clip = comfy.sd.load_lora_for_models(
                active_model, active_clip, lora_sd, strength_model, eff_clip_strength
            )
    from . import continuity_stg
    active_model = continuity_stg.apply_continuity_stg(
        active_model,
        segment,
        stg_scale=stg_scale,
        stg_mode=stg_mode,
        stg_blocks=stg_blocks,
        stg_start=stg_start,
        stg_end=stg_end,
    )
    return active_model, active_clip


class H3C_ClipLoraRouter(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        from . import continuity_stg
        return io.Schema(
            node_id="H3C_ClipLoraRouter",
            display_name="H3 Clip LoRA Router",
            category=CATEGORY,
            description="Routes fresh vs. continuing models like H3 Continuation Model (including FreeNoise and "
                        "optional Context-Contrastive STG) and applies an optional LORA_STACK followed by the active "
                        "clip's per-box LoRA overrides without mutating the shared base model.",
            inputs=[
                io.Model.Input("model", tooltip="The model for boxes that start fresh or cut."),
                SegmentType.Input("segment", tooltip="From H3 Timeline or H3 Continue."),
                io.Clip.Input("clip", optional=True,
                              tooltip="Optional CLIP model for LoRAs that specify strength_clip."),
                io.Model.Input("continuation_model", optional=True,
                               tooltip="The model for continuing boxes. Unconnected: every box uses model."),
                io.Custom("LORA_STACK").Input("lora_stack", optional=True,
                                              tooltip="Optional base LoRA stack applied before per-clip overrides."),
                io.Float.Input("seam_lora_strength", default=0.0, min=0.0, max=2.0, step=0.05,
                               optional=True, advanced=True,
                               tooltip="Opt-in bundled H3 seam-continuity LoRA strength on continuing boxes "
                                       "(0 = off, default render output unchanged)."),
                io.Boolean.Input("seam_lora_scoped", default=False, optional=True, advanced=True,
                                 tooltip="When seam_lora_strength > 0, apply via quantized-safe seam-window-scoped "
                                         "FP32 sidecar hooks instead of global ModelPatcher weight patching."),
                io.Float.Input("stg_scale", default=continuity_stg.DEFAULT_STG_SCALE, min=0.0, max=5.0, step=0.05,
                               optional=True, advanced=True,
                               tooltip="Veda-compatible Context-Contrastive STG strength for CFG=1 distilled H3 "
                                       "(0.0 = off, exact pass-through; try 0.5-1.2)."),
                io.Combo.Input("stg_mode", options=list(continuity_stg.STG_MODES),
                               default=continuity_stg.DEFAULT_STG_MODE, optional=True, advanced=True,
                               tooltip="context_contrast: steers toward strict prefix continuity and away from "
                                       "unanchored pop-ins. temporal_skip: classic video STG residual skip on "
                                       "generated tokens. hybrid: combines prefix contrast and temporal skip."),
                io.String.Input("stg_blocks", default=continuity_stg.DEFAULT_STG_BLOCKS,
                                optional=True, advanced=True,
                                tooltip="DiT double_block indices or ranges perturbed during STG (default '28')."),
                io.Float.Input("stg_start", default=continuity_stg.DEFAULT_STG_START, min=0.0, max=1.0, step=0.01,
                               optional=True, advanced=True,
                               tooltip="Normalized step/sigma progress where STG begins (default 0.10)."),
                io.Float.Input("stg_end", default=continuity_stg.DEFAULT_STG_END, min=0.0, max=1.0, step=0.01,
                               optional=True, advanced=True,
                               tooltip="Normalized step/sigma progress where STG ends (default 0.38; ~2 of 8 steps)."),
            ],
            outputs=[
                io.Model.Output(display_name="model"),
                io.Clip.Output(display_name="clip"),
            ],
            hidden=[io.Hidden.dynprompt, io.Hidden.unique_id],
        )

    @classmethod
    def validate_inputs(cls, seam_lora_strength=None, seam_lora_scoped=None,
                        stg_scale=None, stg_mode=None, stg_blocks=None, stg_start=None, stg_end=None, **kwargs):
        scoped_err = (
            f"H3 Clip LoRA Router: seam_lora_scoped must be a boolean; got {seam_lora_scoped!r}."
            if seam_lora_scoped is not None and not isinstance(seam_lora_scoped, bool)
            else None
        )
        return validation.first_error(
            validation.validate_float_range(
                seam_lora_strength, label="seam_lora_strength", min_value=0.0, max_value=2.0,
                node="H3 Clip LoRA Router",
            ),
            scoped_err,
            _validate_stg_inputs(
                stg_scale=stg_scale,
                stg_mode=stg_mode,
                stg_blocks=stg_blocks,
                stg_start=stg_start,
                stg_end=stg_end,
                node="H3 Clip LoRA Router",
            ),
        )

    @classmethod
    def fingerprint_inputs(cls, lora_stack=_UNSET, seam_lora_strength=0.0, **kwargs):
        def _compute():
            seam_stamp = _seam_lora_fingerprint(seam_lora_strength)
            if isinstance(seam_stamp, float) and math.isnan(seam_stamp):
                return float("nan")

            hidden = getattr(cls, "hidden", None)
            dynprompt = kwargs.get("dynprompt") if kwargs.get("dynprompt") is not None else getattr(hidden, "dynprompt", None)
            unique_id = kwargs.get("unique_id") if kwargs.get("unique_id") is not None else getattr(hidden, "unique_id", None)
            node = _lookup_dynprompt_node(dynprompt, unique_id)

            lora_names: list[str] = []
            if node is not None and isinstance(node.get("inputs"), dict):
                stack_input = node["inputs"].get("lora_stack")
                if stack_input is None:
                    lora_names = []
                elif continuity_resolution.is_link(stack_input):
                    resolved = _resolve_static_lora_stack_names(dynprompt, str(stack_input[0]))
                    if resolved is None:
                        return float("nan")
                    lora_names = resolved
                elif isinstance(stack_input, (list, tuple)):
                    seen: set[str] = set()
                    for name, _sm, _sc in _iter_router_loras(lora_stack=stack_input):
                        if name not in seen:
                            seen.add(name)
                            lora_names.append(name)
                else:
                    return float("nan")
            else:
                if lora_stack is _UNSET:
                    lora_names = []
                elif lora_stack is None or continuity_resolution.is_link(lora_stack):
                    return float("nan")
                elif isinstance(lora_stack, (list, tuple)):
                    seen = set()
                    for name, _sm, _sc in _iter_router_loras(lora_stack=lora_stack):
                        if name not in seen:
                            seen.add(name)
                            lora_names.append(name)
                else:
                    return float("nan")

            stack_stamps = tuple(
                (name, disk_cache.weight_fingerprint(name, ("loras",)))
                for name in lora_names
            )
            return (seam_stamp, stack_stamps)

        return validation.safe_fingerprint(_compute)

    @classmethod
    def execute(
        cls,
        model,
        segment,
        clip=None,
        continuation_model=None,
        lora_stack=None,
        seam_lora_strength=0.0,
        seam_lora_scoped=False,
        stg_scale=0.0,
        stg_mode="context_contrast",
        stg_blocks="28",
        stg_start=0.10,
        stg_end=0.38,
    ) -> io.NodeOutput:
        patched_model, patched_clip = apply_clip_loras(
            model, clip, segment,
            continuation_model=continuation_model,
            lora_stack=lora_stack,
            seam_lora_strength=seam_lora_strength,
            seam_lora_scoped=seam_lora_scoped,
            stg_scale=stg_scale,
            stg_mode=stg_mode,
            stg_blocks=stg_blocks,
            stg_start=stg_start,
            stg_end=stg_end,
        )
        return io.NodeOutput(patched_model, patched_clip)


class H3C_SigmasTail(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_SigmasTail",
            display_name="H3 Sigmas Tail",
            category=CATEGORY,
            description="Experimental. Raises (or lowers) the last noise levels before zero, so a distilled model "
                        "settles less fine detail in its final step. With segment, only continuing boxes change.",
            inputs=[
                io.Sigmas.Input("sigmas"),
                io.Int.Input("tail_steps", default=3, min=1, max=20, tooltip="Levels before the final zero to move."),
                io.Float.Input("strength", default=0.5, min=-0.9, max=3.0, step=0.05,
                               tooltip="Above 0 raises the tail toward the level before it; 0 changes nothing."),
                SegmentType.Input("segment", optional=True,
                                  tooltip="From H3 Timeline: fresh and cut boxes keep their schedule."),
            ],
            outputs=[io.Sigmas.Output(display_name="sigmas")],
        )

    @classmethod
    def validate_inputs(cls, tail_steps=None, strength=None, **kwargs):
        return validation.first_error(
            validation.validate_int_range(tail_steps, label="tail_steps", min_value=1, max_value=20,
                                          node="H3 Sigmas Tail"),
            validation.validate_float_range(strength, label="strength", min_value=-0.9, max_value=3.0,
                                            node="H3 Sigmas Tail"),
        )

    @classmethod
    def execute(cls, sigmas, tail_steps, strength, segment=None) -> io.NodeOutput:
        values = [float(value) for value in sigmas]
        end = len(values) - 1 if values and values[-1] == 0 else len(values)
        start = max(1, end - int(tail_steps))
        if not strength or (segment is not None and segment.carried_video is None) or start >= end:
            return io.NodeOutput(sigmas)
        # each moved level keeps its ratio to the level above the tail, raised to 1 / (1 + strength)
        anchor = values[start - 1]
        for index in range(start, end):
            values[index] = min(anchor * (values[index] / anchor) ** (1 / (1 + strength)),
                                values[index - 1] * 0.999)
        return io.NodeOutput(torch.tensor(values, dtype=sigmas.dtype, device=sigmas.device))


class H3C_SaveSegment(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_SaveSegment",
            hidden=[io.Hidden.extra_pnginfo, io.Hidden.prompt, io.Hidden.unique_id],
            display_name="H3 Save Segment",
            category=CATEGORY,
            description="Saves this run as the next segment of the sequence: the latent for the next run and the "
                        "finished video without the repeated frames. Then rebuilds the full video.",
            is_output_node=True,
            inputs=[
                SegmentType.Input("segment"),
                io.Latent.Input("latent", tooltip="The sampler's output latent."),
                io.Image.Input("images", optional=True, lazy=True,
                               tooltip="Finished frames of this run, after any upscaling or grading. Needed for "
                                       "the segment and full videos."),
                io.Audio.Input("audio", optional=True, lazy=True, tooltip="Decoded audio of this run."),
                io.Float.Input("fps", default=24.0, min=1.0, max=240.0, step=0.001,
                               tooltip="Frame rate of images: 24 unless you interpolate."),
                io.String.Input("description", optional=True, force_input=True,
                                tooltip="Text stored with the segment and returned by H3 Sequence as "
                                        "previous_description, such as the prompt."),
                io.Boolean.Input("write_full_video", default=True,
                                 tooltip="Rebuild after each H3 Sequence segment. H3 Timeline exports when all current boxes finish."),
                io.Int.Input("crf", default=16, min=0, max=51,
                             tooltip="Quality of the saved videos (H.264 or HEVC CRF); lower is better and larger."),
                io.Combo.Input("color_space", options=["sRGB", "HDR", "HDR PQ"], default="sRGB", optional=True,
                               tooltip="Colorspace of the finished frames. HDR videos use 10-bit BT.2020."),
                io.Combo.Input("codec", options=list(media.CODECS), default="H.264", optional=True,
                               tooltip="Codec of the saved videos. H.264 plays everywhere. HEVC (10-bit for HDR) is "
                                       "what phones decode in hardware for HDR and what Apple players need for HLG; "
                                       "a browser without HEVC support can't play it in the Studio. The full video "
                                       "keeps the codec of its segments."),
                io.Image.Input("guide_frames", optional=True, lazy=True,
                               tooltip="The sampler's latent decoded as is (24 fps, before any second pass, upscale "
                                       "or grade). When connected, the next H3 Timeline box is guided from this "
                                       "run's last frame as it is in the latent it carries, not as finished, so a "
                                       "change to the finishing steps does not change the next box's first pass."),
            ],
            outputs=[io.String.Output(display_name="info")],
        )

    @classmethod
    def validate_inputs(cls, fps=None, crf=None, color_space=None, codec=None, **kwargs):
        return validation.first_error(
            validation.validate_float_range(fps, label="fps", min_value=1.0, max_value=240.0, node="H3 Save Segment"),
            validation.validate_int_range(crf, label="crf", min_value=0, max_value=51, node="H3 Save Segment"),
            validation.validate_choice(color_space, ("sRGB", "HDR", "HDR PQ"), label="color_space",
                                       node="H3 Save Segment"),
            validation.validate_choice(codec, tuple(media.CODECS), label="codec", node="H3 Save Segment"),
        )

    @classmethod
    def check_lazy_status(cls, segment=None, latent=None, fps=None, write_full_video=None, crf=None,
                          images=_UNCONNECTED, audio=_UNCONNECTED, description="", color_space="sRGB",
                          codec="H.264", guide_frames=_UNCONNECTED, **kwargs):
        """Request only connected, unevaluated lazy inputs required by this run.

        ComfyUI passes `None` for connected-but-unevaluated lazy inputs and omits unconnected optional inputs.
        Using `_UNCONNECTED` as the default ensures unconnected optional sockets (e.g., `guide_frames` in standard
        workflows) are never requested."""
        from comfy_execution.graph_utils import ExecutionBlocker
        if isinstance(segment, ExecutionBlocker):
            return []
        needed = []
        skip_video = bool(segment is not None and segment.get("skip_video_decode"))
        use_raw_audio = bool(segment is not None and segment.get("use_raw_audio_vae"))
        if not skip_video:
            if images is None:
                needed.append("images")
            if guide_frames is None:
                needed.append("guide_frames")
        if not use_raw_audio and audio is None:
            needed.append("audio")
        return needed

    @classmethod
    def execute(cls, segment, latent, fps, write_full_video, crf, images=None, audio=None, description="", color_space="sRGB",
                codec="H.264", guide_frames=None) -> io.NodeOutput:
        if segment.protection_receipt is not None or '_h3c_protection_receipt' in latent:
            from .protection import validate_save
            applied = validate_save(segment, latent)
            segment.timeline = dict(segment.timeline or {}, degradation_protection=applied)
        sequence = segment.sequence
        from .timeline_api.service import authorize_sequence, sequence_owner
        authorize_sequence(sequence.name, sequence_owner(cls), "save_segment")
        video, audio_latent = latents.split_h3_latent(latent, "H3 Save Segment")
        frames = timing.frames_for_tokens(video.shape[2])
        if frames != segment.frames or tuple(video.shape[3:]) != segment.latent_size:
            raise ValueError(f"H3 Save Segment: this latent ({frames} frames) does not match the one H3 Continue or "
                             f"H3 Timeline prepared ({segment.frames} frames). Connect the output of the sampler that "
                             "received its latent.")
        notes = []
        if video.shape[0] > 1:
            notes.append(f"Batch of {video.shape[0]}: saved the first item only.")
        video, audio_latent = video[:1], audio_latent[:1]
        drift = latents.carried_difference(video, audio_latent, segment.carried_video, segment.carried_audio,
                                          audio_start=segment.carried_audio_start)
        drift = max(drift, latents.carried_difference(video, audio_latent, segment.ending_video,
                                                    segment.ending_audio, at_end=True))
        if getattr(segment, "soft_prefix", None) is not None:
            from . import soft_prefix_subspace
            latent = soft_prefix_subspace.restore_exact_carried_prefix(
                latent, segment.carried_video, segment.carried_audio,
                audio_start=segment.carried_audio_start,
                ending_video=segment.ending_video, ending_audio=segment.ending_audio)
            video, audio_latent = latents.split_h3_latent(latent, "H3 Save Segment")
            video, audio_latent = video[:1], audio_latent[:1]
            if drift > 1e-3:
                notes.append(
                    f"Warning: soft-prefix carried tokens drifted before save (max difference {drift:.3g}); "
                    "the saved latent was restored to exact carried anchors, but decoded MP4 frames came from drifted "
                    "prefix tokens. Connect H3 Continue's model output, H3C_ContinuityProtection, or "
                    "H3C_SeamLatentPolish before VAEDecode to keep decoded video and saved latents synchronized."
                )
        elif drift > 1e-3:
            notes.append(f"Warning: the carried frames changed during sampling (max difference {drift:.3g}). "
                         "Make sure the sampler gets its latent from H3 Continue or H3 Timeline.")
        waveform = sample_rate = None
        if audio is not None:
            waveform, sample_rate = audio["waveform"][0, :2].float().cpu(), int(audio["sample_rate"])
        if "flatten" in (segment.timeline or {}):
            return cls.save_flatten(segment, video, audio_latent, frames, fps, crf, images, waveform, sample_rate,
                                    description, notes, color_space, codec)
        if "patch" in (segment.timeline or {}):
            return cls.save_patch(sequence.folder, None, segment, latent, images, audio, fps, crf=crf,
                                  description=description, color_space=color_space, codec=codec, notes=notes)
        if "bridge" in (segment.timeline or {}):
            return cls.save_bridge(segment, video, audio_latent, frames, fps, crf, images, waveform, sample_rate,
                                   description, notes, color_space, codec)
        if "replacement" in (segment.timeline or {}):
            return cls.save_replacement(segment, video, audio_latent, frames, fps, crf, images, waveform, sample_rate,
                                        description, notes, color_space, codec)
        if "layer" in (segment.timeline or {}):
            return cls.save_layer(segment, video, audio_latent, frames, fps, crf, images, waveform, sample_rate,
                                  description, notes, color_space, codec)

        with sequence_lock(sequence.folder):
            authorize_sequence(sequence.name, sequence_owner(cls), "save_segment")
            now = datetime.datetime.now()
            folder = sequence.folder
            os.makedirs(folder, exist_ok=True)
            manifest = store.load_manifest(folder)
            takes_before = len(manifest.get("takes") or [])
            keys = (segment.timeline or {}).get("splice", {})
            with store.SaveTransaction(folder, manifest) as tx:
                if segment.regeneration:
                    from . import regeneration, timeline as rules
                    recovery = segment.regeneration
                    approved = regeneration.validate(folder, rules.parse(json.dumps(recovery["timeline"])),
                                                     recovery["settings"], recovery["box"], recovery["receipt"])
                    archived = []
                    stem = tx.allocate_stem(sequence.index)
                elif segment.box_order is not None:
                    # A Timeline box replaces only its own earlier take; every other box keeps its saved segment. This
                    # take is written first, under file names nothing uses, and the earlier one moves to takes/ after:
                    # a program that has the earlier take open must never cost this run.
                    store.align(manifest, segment.box_order)
                    archived = []
                    stem = tx.allocate_stem(sequence.index)
                else:
                    # Write new outputs to a free stem before archiving prior sequence takes so an interrupt or disk
                    # error never leaves manifest.json pointing at missing files.
                    archived = []
                    stem = tx.allocate_stem(sequence.index)
                context = segment.context_frames
                carried_audio_flag = segment.carried_ticks > 0
                carried_audio_source_start = getattr(segment, "carried_audio_source_start", None)
                if segment.carried_audio_start or carried_audio_source_start is not None:
                    audio_pin_rec = {'start_tick': segment.carried_audio_start, 'ticks': segment.carried_ticks}
                    if carried_audio_source_start is not None:
                        audio_pin_rec['source_start_tick'] = carried_audio_source_start
                else:
                    audio_pin_rec = None
                carried_from_rec = (sequence.base or {}).get("created") if segment.carried_video is not None else None
                ge_applied_rec = None
                ge_active_stitch = None
                ext_run_frames = frames
                ge_stitch = (segment.timeline or {}).get("generative_extend_stitch")
                if isinstance(ge_stitch, dict) and ge_stitch.get("base_stem"):
                    from . import generative_extend
                    base_stub = {"stem": ge_stitch["base_stem"]}
                    if segment.ge_base_video is not None:
                        base_video = segment.ge_base_video
                        base_audio = segment.ge_base_audio
                    else:
                        base_video, base_audio = store.load_segment_latents(folder, base_stub)
                    stitched = generative_extend.stitch_extended_latents(
                        base_video,
                        base_audio,
                        video,
                        audio_latent,
                        direction=ge_stitch["direction"],
                        context_frames=int(ge_stitch["anchor_context_frames"]),
                    )
                    video = stitched["video"]
                    audio_latent = stitched["audio"]
                    frames = int(stitched["stitched_frames"])
                    context = int(ge_stitch.get("base_context_frames") or 0)
                    generative_extend.verify_stitched_extend_length(
                        frames,
                        context,
                        ge_stitch.get("target_box_frames"),
                        direction=str(ge_stitch["direction"]),
                    )
                    carried_audio_flag = bool(ge_stitch.get("base_carried_audio"))
                    audio_pin_rec = copy.deepcopy(ge_stitch.get("base_audio_pin"))
                    carried_from_rec = ge_stitch.get("base_carried_from")
                    base_frames = int(ge_stitch.get("base_frames") or timing.frames_for_tokens(int(base_video.shape[2])))
                    base_waveform = store.load_waveform(folder, base_stub)
                    base_sr = ge_stitch.get("base_audio_sample_rate")
                    strip_ctx = int(ge_stitch.get("base_strip_context_frames") or 0)
                    strip_sr = int(base_sr or sample_rate or 0)
                    if strip_ctx > 0 and base_waveform is not None and strip_sr > 0:
                        strip_samples = timing.sample_at_frame(strip_ctx, strip_sr)
                        base_waveform = (
                            base_waveform[..., strip_samples:]
                            if strip_samples < base_waveform.shape[-1]
                            else base_waveform[..., :0]
                        )
                    if base_waveform is not None or waveform is not None:
                        waveform, sample_rate = media.stitch_extended_waveform(
                            base_waveform,
                            base_sr,
                            waveform,
                            sample_rate,
                            direction=ge_stitch["direction"],
                            base_frames=base_frames,
                            anchor_context_frames=int(ge_stitch["anchor_context_frames"]),
                            stitched_frames=frames,
                        )
                    ge_active_stitch = {
                        **ge_stitch,
                        "base_frames": base_frames,
                        "ext_run_frames": ext_run_frames,
                        "added_frames": int(stitched["added_frames"]),
                    }
                    ge_applied_rec = {
                        "direction": ge_stitch["direction"],
                        "added_frames": int(stitched["added_frames"]),
                        "anchor_context_frames": int(ge_stitch["anchor_context_frames"]),
                        "anchor_max_diff": round(float(stitched["anchor_max_diff"]), 8),
                    }
                    notes.append(
                        f"Stitched generative {ge_stitch['direction']} extend (+{stitched['added_frames']}f, "
                        f"total {frames}f, carryErr=0.0)."
                    )
                width, height = latents.pixel_size(video)
                entry = {
                    "index": sequence.index, "stem": stem, "frames": frames,
                    "context_frames": context, "carried_audio": carried_audio_flag,
                    "latent_width": width, "latent_height": height, "video": None, "audio_sample_rate": sample_rate,
                    "description": description or segment.description or "", "created": now.isoformat(timespec="seconds"),
                }
                if audio_pin_rec:
                    entry['audio_pin'] = audio_pin_rec
                if getattr(segment, "audio_continuation", "freeze") != "freeze" and carried_audio_flag:
                    entry['audio_continuation'] = segment.audio_continuation
                if carried_from_rec:
                    # the render this box continued, for takes and lineage
                    entry["carried_from"] = carried_from_rec
                if segment.timeline:
                    entry["timeline"] = {key: value for key, value in segment.timeline.items() if key not in UNSAVED}
                    if ge_applied_rec is not None:
                        entry["timeline"]["generative_extend_applied"] = ge_applied_rec
                # A box that drops generated frames plays only its first `played` new frames; its latent keeps them all.
                played = (segment.timeline or {}).get("played")
                if played is not None:
                    entry["played"] = played
                if ge_active_stitch is not None:
                    stitched_images = None
                    if images is not None:
                        stitched_images = _write_ge_stitched_video(
                            folder, entry, images, fps, crf, waveform, sample_rate, notes, ge_active_stitch,
                            color_space=color_space, codec=codec, run=run_record.of(cls, segment),
                            check_cancel=check_interrupted,
                        )
                    _save_ge_stitched_guides_and_memory(
                        folder, entry, guide_frames, stitched_images, images, fps, width, height, color_space, notes,
                        ge_active_stitch,
                    )
                else:
                    if images is not None:
                        _write_video(folder, entry, images, fps, crf, waveform, sample_rate, notes, color_space, codec,
                                     run_record.of(cls, segment), check_cancel=check_interrupted)
                    if guide_frames is not None:
                        store.save_guide_frame(folder, entry, guide_frame(guide_frames, entry))
                        if entry["context_frames"] == 0 and guide_frames.shape[0] > 0:
                            store.save_first_guide_frame(folder, entry, guide_frames[0])
                        store.save_memory_frames(folder, entry, guide_frames)
                        end_idx = entry["context_frames"] + played if played is not None else entry["frames"]
                        entry["exit_motion"] = round(media.exit_motion_score(guide_frames[:end_idx], fps=24.0), 4)
                    elif images is not None and entry.get("video"):
                        from . import color
                        v = entry["video"]
                        if (abs(float(fps) - 24.0) > 1e-3
                                or abs(int(v["width"]) - int(width)) > 1 or abs(int(v["height"]) - int(height)) > 1):
                            notes.append("Warning: guide_frames is not connected on a post-processed/interpolated clip; "
                                         "connect the 24 fps first-pass decode to guide_frames so continuing clips do not "
                                         "guide from finished frames.")
                        elif (images.shape[0] >= entry["frames"] and images.shape[1] == height
                              and images.shape[2] == width and color_space not in color.HDR_SPACES):
                            store.save_memory_frames(folder, entry, images)
                store.save_segment(folder, entry, video, audio_latent, waveform)
                if segment.regeneration:
                    manifest = regeneration.commit(
                        folder, entry, segment.regeneration, now, on_committed=tx.mark_committed
                    )
                    tx.mark_committed()
                    archived = [sequence.index, *(item["number"] for item in approved["affected"])]
                else:
                    if segment.box_order is not None:
                        waiting = []
                        archived = store.archive_box(folder, manifest, (segment.timeline or {}).get("box"), now,
                                                     waiting=waiting)
                        if waiting:
                            notes.append("Its earlier take is open in another program; it moves to takes/ once that "
                                         "program closes it.")
                    else:
                        archived = store.archive_from(folder, manifest, sequence.index, now,
                                                      only=segment.preserve_following)
                    for key in ("full_video", "draft_video", "preview_video", "partial_video"):
                        manifest.pop(key, None)
                    manifest["segments"].append(entry)
                    manifest["segments"].sort(key=lambda e: e["index"])
                    # The Timeline lists its bridges in `splice`; a Timeline record without it lists none.
                    if segment.timeline:
                        bridges.keep(folder, manifest, keys, now)
                    tx.commit(manifest)
            archived_folders = [
                t["folder"]
                for t in (manifest.get("takes") or [])[takes_before:]
                if isinstance(t, dict) and t.get("folder")
            ]
            generation_history.record_saved_entry(
                sequence.name,
                folder,
                entry,
                kind="box",
                archived_folders=archived_folders,
            )
            spliced = _spliced_bridges(folder, manifest, segment, keys)

            new = store.played_frames(entry)
            count = len(manifest["segments"])
            info = (f"Saved segment {sequence.index} of '{sequence.name}': {new} new frames ({timing.seconds(new):.2f} s). "
                    f"Sequence: {count} {_plural(count, 'segment')}, {store.sequence_seconds(manifest, spliced):.1f} s.")
            if archived:
                info += f" Moved {_plural(len(archived), 'segment')} {', '.join(map(str, archived))} to takes/."
            if write_full_video and not segment.timeline:
                joined = (manifest if segment.box_order is None
                          else {**manifest, "segments": store.placed(manifest, len(segment.box_order))})
                info += " " + rebuild_full_video(folder, sequence.name, joined, crf, spliced,
                                                 managed_owner=sequence_owner(cls), restack=segment.restack,
                                                 check_cancel=check_interrupted)
            if notes:
                info += " " + " ".join(notes)
        _notify(sequence.name)
        return io.NodeOutput(info, ui=ui.PreviewText(info))

    @classmethod
    def save_bridge(cls, segment, video, audio_latent, frames, fps, crf, images, waveform, sample_rate, description,
                    notes, color_space="sRGB", codec="H.264"):
        """Saves a bridge run beside the segments, moving only the bridge's own earlier take."""
        sequence, record = segment.sequence, segment.timeline
        from .timeline_api.service import authorize_sequence, sequence_owner
        keys = record.get("splice", {})
        with sequence_lock(sequence.folder):
            authorize_sequence(sequence.name, sequence_owner(cls), "save_segment")
            now = datetime.datetime.now()
            folder = sequence.folder
            os.makedirs(folder, exist_ok=True)
            manifest = store.load_manifest(folder)
            takes_before = len(manifest.get("takes") or [])
            store.align(manifest, segment.box_order)
            earlier = bridges.saved(manifest, record["bridge"])
            with store.SaveTransaction(folder, manifest) as tx:
                stem = tx.allocate_stem(bridges.stem(record["bridge"]))
                width, height = latents.pixel_size(video)
                entry = {
                    "box": record["bridge"], "stem": stem, "frames": frames,
                    "context_frames": segment.context_frames, "carried_audio": segment.carried_ticks > 0,
                    "latent_width": width, "latent_height": height, "video": None, "audio_sample_rate": sample_rate,
                    "description": description or segment.description or "", "created": now.isoformat(timespec="seconds"),
                    "timeline": {key: value for key, value in record.items() if key not in UNSAVED}, "played": record["played"],
                }
                trim_start = int(record.get("trim_start_frames") or 0)
                if trim_start > 0:
                    entry["trim_start_frames"] = trim_start
                carried_audio_source_start = getattr(segment, "carried_audio_source_start", None)
                if segment.carried_audio_start or carried_audio_source_start is not None:
                    pin = {'start_tick': segment.carried_audio_start, 'ticks': segment.carried_ticks}
                    if carried_audio_source_start is not None:
                        pin['source_start_tick'] = carried_audio_source_start
                    entry['audio_pin'] = pin
                if getattr(segment, "audio_continuation", "freeze") != "freeze" and segment.carried_ticks > 0:
                    entry['audio_continuation'] = segment.audio_continuation
                if images is not None:
                    _write_video(folder, entry, images, fps, crf, waveform, sample_rate, notes, color_space, codec,
                                 run_record.of(cls, segment), check_cancel=check_interrupted)
                    from . import color
                    if (abs(float(fps) - 24.0) <= 1e-3 and images.shape[0] >= entry["frames"]
                            and images.shape[1] == height and images.shape[2] == width
                            and color_space not in color.HDR_SPACES):
                        store.save_memory_frames(folder, entry, images)
                store.save_segment(folder, entry, video, audio_latent, waveform)
                for key in ("full_video", "draft_video", "preview_video", "partial_video"):
                    manifest.pop(key, None)
                if earlier is not None:
                    bridges.archive(folder, manifest, earlier, now)
                manifest.setdefault("bridges", []).append(entry)
                bridges.keep(folder, manifest, keys, now)
                tx.commit(manifest)

            archived_folders = [
                t["folder"]
                for t in (manifest.get("takes") or [])[takes_before:]
                if isinstance(t, dict) and t.get("folder")
            ]
            generation_history.record_saved_entry(
                sequence.name,
                folder,
                entry,
                kind="bridge",
                archived_folders=archived_folders,
            )

            played = entry["played"]
            info = (f"Saved the bridge before box {sequence.index} of '{sequence.name}': {played} new frames "
                    f"({timing.seconds(played):.2f} s).")
            if earlier is not None:
                info += " Moved its earlier take to takes/."
            if notes:
                info += " " + " ".join(notes)
        _notify(sequence.name)
        return io.NodeOutput(info, ui=ui.PreviewText(info))


    @classmethod
    def save_layer(cls, segment, video, audio_latent, frames, fps, crf, images, waveform, sample_rate, description,
                   notes, color_space="sRGB", codec="H.264"):
        """Saves a clip's other video beside the segments, moving only that video's earlier take and the videos the
        Timeline no longer has."""
        from . import layers
        sequence, record = segment.sequence, segment.timeline
        from .timeline_api.service import authorize_sequence, sequence_owner
        keys = record.get("splice", {})
        with sequence_lock(sequence.folder):
            authorize_sequence(sequence.name, sequence_owner(cls), "save_segment")
            now = datetime.datetime.now()
            folder = sequence.folder
            os.makedirs(folder, exist_ok=True)
            manifest = store.load_manifest(folder)
            takes_before = len(manifest.get("takes") or [])
            store.align(manifest, segment.box_order)
            earlier = layers.saved(manifest, record["layer"])
            with store.SaveTransaction(folder, manifest) as tx:
                stem = tx.allocate_stem(layers.stem(record["layer"]))
                width, height = latents.pixel_size(video)
                entry = {
                    "layer": record["layer"], "box": record["box"], "stem": stem, "frames": frames,
                    "context_frames": segment.context_frames, "latent_width": width, "latent_height": height,
                    "video": None, "audio_sample_rate": sample_rate,
                    "description": description or segment.description or "", "created": now.isoformat(timespec="seconds"),
                    "timeline": {key: value for key, value in record.items() if key not in UNSAVED},
                }
                if "played" in record:
                    entry["played"] = record["played"]
                if images is not None:
                    _write_video(folder, entry, images, fps, crf, waveform, sample_rate, notes, color_space, codec,
                                 run_record.of(cls, segment), check_cancel=check_interrupted)
                    from . import color
                    if (abs(float(fps) - 24.0) <= 1e-3 and images.shape[0] >= entry["frames"]
                            and images.shape[1] == height and images.shape[2] == width
                            and color_space not in color.HDR_SPACES):
                        store.save_memory_frames(folder, entry, images)
                store.save_segment(folder, entry, video, audio_latent, waveform)
                for key in ("full_video", "draft_video", "preview_video", "partial_video"):
                    manifest.pop(key, None)
                if earlier is not None:
                    layers.archive(folder, manifest, earlier, now)
                manifest.setdefault("layers", []).append(entry)
                layers.keep(folder, manifest, set(record.get("layer_ids", [record["layer"]])), now)
                tx.commit(manifest)

            archived_folders = [
                t["folder"]
                for t in (manifest.get("takes") or [])[takes_before:]
                if isinstance(t, dict) and t.get("folder")
            ]
            generation_history.record_saved_entry(
                sequence.name,
                folder,
                entry,
                kind="layer",
                archived_folders=archived_folders,
            )

            played = store.played_frames(entry)
            info = (f"Saved video {record['layer']} of clip {sequence.index} of '{sequence.name}': {played} frames "
                    f"({timing.seconds(played):.2f} s).")
            if earlier is not None:
                info += " Moved its earlier take to takes/."
            if notes:
                info += " " + " ".join(notes)
        _notify(sequence.name)
        return io.NodeOutput(info, ui=ui.PreviewText(info))

    @classmethod
    def save_patch(cls, folder, manifest, segment, latent, images, audio, fps, crf=16,
                   description="", color_space="sRGB", codec="H.264", notes=None):
        """Saves a clip patch run under `patch@<id>`, archiving any previous take, recording `base_take` in
        `manifest['patches']`, and respecting `defer_full_video`."""
        sequence, record = segment.sequence, (segment.timeline or {})
        notes = list(notes) if notes is not None else []
        from .timeline_api.service import authorize_sequence, sequence_owner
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
            takes_before = len(manifest.get("takes") or [])
            now, created = unique_created(folder, manifest)
            earlier = next((item for item in manifest.get("patches", []) if item.get("patch") == patch_id), None)

            with store.SaveTransaction(folder, manifest) as tx:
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
                        tx=tx,
                    )
                else:
                    if segment.box_order is not None:
                        store.align(manifest, segment.box_order)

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
                    is_full_window = not isinstance(patch_window, dict) or bool(patch_window.get("is_full_clip", True))
                    latent_is_full_clip = is_full_window
                    if not is_full_window:
                        out_start_l = int(patch_window.get("output_start_l") or 0)
                        base_ctx = int(patch_window.get("context_frames") or 0)
                        entry_context = max(0, base_ctx - out_start_l)
                        entry_origin = max(0, out_start_l - base_ctx)
                        # Splice edited tokens into base full latent when available and grid-aligned.
                        edit_start_l = patch_window.get("edit_start_l")
                        edit_end_l = patch_window.get("edit_end_l")
                        if (edit_start_l is not None and edit_end_l is not None and out_start_l % timing.GRID_STEP == 0
                                and base_take):
                            from . import stacks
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

                    stem = tx.allocate_stem(patch_stem(patch_id))
                    width, height = latents.pixel_size(video)
                    entry = {
                        "patch": patch_id,
                        "box": record.get("box"),
                        "stem": stem,
                        "frames": frames,
                        "context_frames": entry_context,
                        "base_take": base_take,
                        "latent_is_full_clip": bool(latent_is_full_clip),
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
                    if "played" in record:
                        entry["played"] = record["played"]
                    base_played = record.get("base_played")
                    if base_played is None and isinstance(segment.patch_meta, dict):
                        base_played = segment.patch_meta.get("base_played")
                    if base_played is not None and is_full_window and int(base_played) > 0:
                        entry["played"] = int(base_played)
                    if images is not None:
                        _write_video(folder, entry, images, fps, crf, waveform, sample_rate, notes, color_space, codec,
                                     run_record.of(cls, segment), check_cancel=check_interrupted)
                    store.save_segment(folder, entry, save_video, save_audio, waveform)

                    for key in ("full_video", "draft_video", "preview_video", "partial_video"):
                        manifest.pop(key, None)
                    if earlier is not None:
                        relative = store.move_take(folder, earlier["stem"], now)
                        manifest.setdefault("takes", []).append(
                            {"patch": patch_id, "archived": created, "folder": relative}
                        )
                        manifest["patches"] = [other for other in manifest.get("patches", []) if other is not earlier]

                manifest.setdefault("patches", []).append(entry)
                tx.commit(manifest)

            archived_folders = [
                t["folder"]
                for t in (manifest.get("takes") or [])[takes_before:]
                if isinstance(t, dict) and t.get("folder")
            ]
            generation_history.record_saved_entry(
                sequence.name,
                folder,
                entry,
                kind="patch",
                archived_folders=archived_folders,
            )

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

    @classmethod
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
        tx=None,
    ):
        """Arm D audio-only patch save: splice regenerated 40 Hz audio ticks into the base clip's full latent
        (or save windowed latents for latentless imported clips), decode via raw `audio_vae` (or lazy workflow
        `audio` fallback), splice strictly `[in_frame, out_frame)` with 20 ms cosine crossfades into the base
        waveform (or zeros for silent imported clips), and stream-copy base video packets with zero re-encode."""
        from . import patches as patches_mod, stacks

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

        own_tx = store.SaveTransaction(folder, manifest) if tx is None else None
        active_tx = tx if tx is not None else own_tx
        stem = active_tx.allocate_stem(patch_stem(patch_id))
        video_meta = None
        staged_mp4 = None
        try:
            if base_mp4_path is not None:
                base_fps = float(base_vid_meta.get("fps") or 0)
                max_packets = None
                if base_fps > 0 and base_played > 0:
                    expected_packets = media.window_at_fps(0, base_played, base_fps)[1]
                    if int(base_vid_meta.get("frames") or 0) > expected_packets:
                        max_packets = expected_packets
                fd, staged_mp4 = tempfile.mkstemp(dir=folder, prefix=".h3c_audio_patch_", suffix=".staged.mp4")
                os.close(fd)
                active_tx.track_staged(staged_mp4)
                video_meta = media.stream_copy_video_with_audio(
                    base_mp4_path, staged_mp4, (played_wave, sr), max_frames=max_packets
                )
                if isinstance(video_meta, dict):
                    video_meta = {**video_meta, "file": stem + ".mp4"}

            # Write all new files to the free stem before archiving any earlier take.
            if staged_mp4 is not None:
                store._replace_with_retry(staged_mp4, os.path.join(folder, stem + ".mp4"))
                active_tx.untrack_staged(staged_mp4)
                staged_mp4 = None
            base_first = os.path.join(base_dir, base_entry["stem"] + "_first.png")
            dst_first = os.path.join(folder, stem + "_first.png")
            if os.path.isfile(base_first) and os.path.abspath(base_first) != os.path.abspath(dst_first):
                shutil.copy2(base_first, dst_first)
            base_last = os.path.join(base_dir, base_entry["stem"] + "_last.png")
            dst_last = os.path.join(folder, stem + "_last.png")
            if os.path.isfile(base_last) and os.path.abspath(base_last) != os.path.abspath(dst_last):
                shutil.copy2(base_last, dst_last)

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

            # All new outputs succeeded; now archive prior take right before caller writes manifest.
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
            if own_tx is not None:
                own_tx.mark_committed()
            return entry
        except BaseException:
            if own_tx is not None:
                own_tx.rollback()
            raise

    @classmethod
    def save_flatten(cls, segment, video, audio_latent, frames, fps, crf, images, waveform, sample_rate,
                     description, notes, color_space="sRGB", codec="H.264"):
        """Saves a GPU-flattened clip as a native segment with real H3 video+audio latents, archiving the previous
        clip take and flattened patch takes to `takes/`."""
        sequence, record = segment.sequence, (segment.timeline or {})
        from .timeline_api.service import authorize_sequence, sequence_owner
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

            # Stage waveform, video copy, and base _overlap.mp4 BEFORE archiving box_id/patches so returning
            # base_entry never moves source files out from under us or leaves manifest desynced on error.
            flatten_meta = record.get("flatten_meta") if isinstance(record.get("flatten_meta"), dict) else {}
            out_ctx = int(flatten_meta.get("context_frames", segment.context_frames) or 0)
            out_played = int(record.get("played") or max(1, frames - out_ctx))
            stack_stem = record.get("stack_stem")
            stack_video = record.get("stack_video")
            stack_dir = flatten_meta.get("stack_dir") or folder
            audio_dir = flatten_meta.get("audio_dir") or folder
            audio_entry = flatten_meta.get("audio_entry") if isinstance(flatten_meta.get("audio_entry"), dict) else {}
            if waveform is None and stack_stem:
                stack_stub = {"stem": stack_stem}
                if store.has_segment_latents(stack_dir, stack_stub):
                    from . import flatten as flatten_mod, takes
                    stack_meta = takes.read_entry(os.path.join(stack_dir, stack_stem + ".safetensors")) or {}
                    stack_meta = {**stack_meta, "stem": stack_stem}
                    built_wave, built_sr = flatten_mod._build_flattened_waveform(
                        folder, stack_dir, stack_meta, audio_dir, audio_entry, out_ctx, out_played
                    )
                    if built_wave is not None and built_sr:
                        waveform, sample_rate = built_wave, built_sr

            staged_mp4 = None
            staged_overlap = None
            staged_first_rgb = None
            staged_last_rgb = None
            overlap_src = flatten_meta.get("overlap_source")
            overlap_meta = flatten_meta.get("overlap_meta")
            try:
                with store.SaveTransaction(folder, manifest) as tx:
                    if images is None and isinstance(stack_video, dict) and stack_video.get("file"):
                        src_mp4 = os.path.join(stack_dir, stack_video["file"])
                        if not os.path.isfile(src_mp4):
                            raise ValueError(f"H3 Save Segment: flattened stack video {stack_video['file']!r} is missing")
                        fd, staged_mp4 = tempfile.mkstemp(dir=folder, prefix=".h3c_flatten_", suffix=".tmp.mp4")
                        os.close(fd)
                        tx.track_staged(staged_mp4)
                        shutil.copy2(src_mp4, staged_mp4)
                        frame_total = int(stack_video.get("frames") or record.get("played") or frames)
                        last_idx = max(0, frame_total - 1)
                        edge_frames = media.read_frames(staged_mp4, [0, last_idx])
                        staged_first_rgb = edge_frames[0]
                        staged_last_rgb = edge_frames[last_idx]

                    if out_ctx > 0 and isinstance(overlap_src, str) and os.path.isfile(overlap_src):
                        ofd, staged_overlap = tempfile.mkstemp(dir=folder, prefix=".h3c_flatten_overlap_", suffix=".tmp.mp4")
                        os.close(ofd)
                        tx.track_staged(staged_overlap)
                        shutil.copy2(overlap_src, staged_overlap)

                    new_stem = tx.allocate_stem(sequence.index)
                    width, height = latents.pixel_size(video)
                    entry = {
                        "index": sequence.index,
                        "stem": new_stem,
                        "frames": frames,
                        "context_frames": out_ctx,
                        "carried_audio": bool(out_ctx > 0 and flatten_meta.get("carried_audio")),
                        "latent_width": width,
                        "latent_height": height,
                        "video": None,
                        "audio_sample_rate": sample_rate,
                        "description": description or segment.description or "",
                        "created": created,
                        "timeline": {key: value for key, value in record.items() if key not in UNSAVED},
                    }
                    if out_ctx > 0 and flatten_meta.get("carried_from"):
                        entry["carried_from"] = flatten_meta["carried_from"]
                    if out_ctx > 0 and flatten_meta.get("carried_audio") and flatten_meta.get("audio_carried_from"):
                        entry["audio_carried_from"] = flatten_meta["audio_carried_from"]
                    if out_ctx > 0 and flatten_meta.get("audio_pin") is not None:
                        entry["audio_pin"] = copy.deepcopy(flatten_meta["audio_pin"])
                    raw_v_aliases = flatten_meta.get("lineage_aliases")
                    if isinstance(raw_v_aliases, list):
                        v_aliases = [a for a in raw_v_aliases if isinstance(a, str) and a and a != created]
                        if v_aliases:
                            entry["lineage_aliases"] = v_aliases
                    raw_a_aliases = flatten_meta.get("audio_lineage_aliases")
                    if isinstance(raw_a_aliases, list):
                        a_aliases = [
                            copy.deepcopy(a)
                            for a in raw_a_aliases
                            if isinstance(a, dict)
                            and isinstance(a.get("created"), str)
                            and a["created"]
                            and a["created"] != created
                        ]
                        if a_aliases:
                            entry["audio_lineage_aliases"] = a_aliases
                    if "played" in record and record["played"] is not None:
                        entry["played"] = int(record["played"])

                    if images is not None:
                        _write_video(folder, entry, images, fps, crf, waveform, sample_rate, notes, color_space, codec,
                                     run_record.of(cls, segment), check_cancel=check_interrupted)
                    elif staged_mp4 is not None:
                        dst_file = new_stem + ".mp4"
                        dst_mp4 = os.path.join(folder, dst_file)
                        store._replace_with_retry(staged_mp4, dst_mp4)
                        tx.untrack_staged(staged_mp4)
                        staged_mp4 = None
                        store.save_first_frame(folder, entry, torch.from_numpy(staged_first_rgb.astype("float32") / 255.0))
                        store.save_last_frame(folder, entry, torch.from_numpy(staged_last_rgb.astype("float32") / 255.0))
                        entry["video"] = {k: v for k, v in stack_video.items() if k != "overlap"} | {"file": dst_file}

                    if staged_overlap is not None and isinstance(entry.get("video"), dict):
                        dst_overlap_file = new_stem + store.OVERLAP_SUFFIX
                        dst_overlap_path = os.path.join(folder, dst_overlap_file)
                        store._replace_with_retry(staged_overlap, dst_overlap_path)
                        tx.untrack_staged(staged_overlap)
                        staged_overlap = None
                        if isinstance(overlap_meta, dict):
                            entry["video"]["overlap"] = {**overlap_meta, "file": dst_overlap_file}
                        else:
                            entry["video"]["overlap"] = {
                                "file": dst_overlap_file,
                                "fps": entry["video"].get("fps") or timing.FPS,
                                "color_space": entry["video"].get("color_space") or "sRGB",
                                "codec": entry["video"].get("codec") or "H.264",
                            }

                    store.save_segment(folder, entry, video, audio_latent, waveform)

                    takes_before = len(manifest.get("takes") or [])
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

                    manifest["segments"].append(entry)
                    manifest["segments"].sort(key=lambda e: e["index"])
                    tx.commit(manifest)
                archived_folders = [
                    t["folder"]
                    for t in (manifest.get("takes") or [])[takes_before:]
                    if isinstance(t, dict) and t.get("folder")
                ]
                generation_history.record_saved_entry(
                    sequence.name,
                    folder,
                    entry,
                    kind="box",
                    archived_folders=archived_folders,
                )
            finally:
                if staged_mp4 and os.path.exists(staged_mp4):
                    os.remove(staged_mp4)
                if staged_overlap and os.path.exists(staged_overlap):
                    os.remove(staged_overlap)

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

    @classmethod
    def save_replacement(cls, segment, video, audio_latent, frames, fps, crf, images, waveform, sample_rate,
                         description, notes, color_space="sRGB", codec="H.264"):
        """Saves a replacement candidate beside the earlier ones; nothing is moved and nothing is selected."""
        from . import replacement_candidates
        sequence, record = segment.sequence, segment.timeline
        from .timeline_api.service import authorize_sequence, sequence_owner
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
            with store.SaveTransaction(folder, manifest) as tx:
                stem = tx.allocate_stem(replacement_candidates.stem(box, candidate))
                width, height = latents.pixel_size(video)
                entry = {
                    "box": box, "candidate": candidate, "stem": stem,
                    "frames": frames, "context_frames": segment.context_frames, "carried_audio": segment.carried_ticks > 0,
                    "latent_width": width, "latent_height": height, "video": None, "audio_sample_rate": sample_rate,
                    "description": description or segment.description or "", "created": now.isoformat(timespec="seconds"),
                    "timeline": {**{key: value for key, value in record.items() if key not in UNSAVED},
                                 "candidate": candidate},
                    "played": record["played"],
                }
                carried_audio_source_start = getattr(segment, "carried_audio_source_start", None)
                if segment.carried_audio_start or carried_audio_source_start is not None:
                    pin = {'start_tick': segment.carried_audio_start, 'ticks': segment.carried_ticks}
                    if carried_audio_source_start is not None:
                        pin['source_start_tick'] = carried_audio_source_start
                    entry['audio_pin'] = pin
                if getattr(segment, "audio_continuation", "freeze") != "freeze" and segment.carried_ticks > 0:
                    entry['audio_continuation'] = segment.audio_continuation
                if images is not None:
                    _write_video(folder, entry, images, fps, crf, waveform, sample_rate, notes, color_space, codec,
                                 run_record.of(cls, segment), check_cancel=check_interrupted)
                    from . import color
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
                tx.commit(manifest)
            info = (f"Saved replacement candidate {candidate} before box {sequence.index} of '{sequence.name}': "
                    f"{entry['played']} frames ({timing.seconds(entry['played']):.2f} s) in place of the same number. "
                    "Select it in the Studio to play it in the full video.")
            if images is None:
                info += " No images were connected, so it has no video to review or play."
            if notes:
                info += " " + " ".join(notes)
        _notify(sequence.name)
        return io.NodeOutput(info, ui=ui.PreviewText(info))


def guide_frame(frames, entry):
    """The last frame `entry` plays, from `frames`: every frame of its latent decoded at 24 fps, carried ones first."""
    if frames.shape[0] != entry["frames"]:
        raise ValueError(f"H3 Save Segment: guide_frames has {frames.shape[0]} frames, but this run's latent decodes to "
                         f"{entry['frames']}. Connect the sampler's latent decoded as is, before any interpolation.")
    played = entry.get("played")
    front = int(entry["context_frames"]) + int(entry.get("trim_start_frames") or 0)
    return frames[front + played - 1 if played is not None else entry["frames"] - 1]


def _write_staged_video(dst_path, *, prefix, writer):
    """Stage an encoded video into a temp file, fsync it, and commit atomically.

    Falls back to an in-place overwrite only when `os.replace` raises `PermissionError` (e.g., Windows when a
    browser viewer holds an open read handle on an existing bridge video without delete sharing).
    """
    dst_abs = os.path.abspath(dst_path)
    parent = os.path.dirname(dst_abs) or "."
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=parent, prefix=prefix, suffix=".tmp.mp4")
    os.close(fd)
    try:
        result = writer(tmp_path)
        atomic_io.fsync_path(tmp_path)
        try:
            atomic_io.replace_with_retry(tmp_path, dst_abs)
            tmp_path = None
        except PermissionError:
            with open(tmp_path, "rb") as src, open(dst_abs, "wb") as dst:
                shutil.copyfileobj(src, dst)
                dst.flush()
                try:
                    os.fsync(dst.fileno())
                except OSError:
                    pass
            os.remove(tmp_path)
            tmp_path = None
        return result
    finally:
        if tmp_path is not None and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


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
    encoded = _write_staged_video(
        video_path,
        prefix=f".{entry['stem']}.",
        writer=lambda tmp_video: media.write_segment_video(
            tmp_video, new_images, fps, crf, segment_audio,
            color_space=color_space, codec=codec, metadata=run and run.metadata,
            check_cancel=check_cancel,
        ),
    )
    if run is not None and run.generation is not None:
        entry["generation"] = run.generation
    overlap_record = None
    if context > 0 and trim_start == 0 and trim > 0:
        overlap_count = min(trim, max(4, round(float(fps) / 24.0) * 4))
        overlap_images = images[trim - overlap_count:trim]
        if overlap_images.shape[0] > 0:
            overlap_file = entry["stem"] + store.OVERLAP_SUFFIX
            overlap_path = os.path.join(folder, overlap_file)
            try:
                _write_staged_video(
                    overlap_path,
                    prefix=f".{entry['stem']}_overlap.",
                    writer=lambda overlap_tmp: media.write_segment_video(
                        overlap_tmp, overlap_images, fps, min(int(crf), 10), None,
                        color_space=color_space, codec=codec, check_cancel=check_cancel,
                    ),
                )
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


def _write_ge_stitched_video(folder, entry, images, fps, crf, waveform, sample_rate, notes, ge_stitch,
                             color_space="sRGB", codec="H.264", run=None, check_cancel=None):
    """Stitch prior take MP4 with extension `images`, mux stitched audio, and preserve prior `_overlap.mp4`."""
    direction = ge_stitch["direction"]
    base_video_file = ge_stitch.get("base_video_file")
    if not base_video_file:
        raise ValueError(
            f"H3 Save Segment: prior take video metadata is missing; cannot stitch generative {direction} extend video."
        )
    prior_video_path = os.path.join(folder, base_video_file)
    if not os.path.isfile(prior_video_path):
        raise ValueError(
            f"H3 Save Segment: prior take video {base_video_file!r} is missing on disk; "
            f"cannot stitch generative {direction} extend video."
        )

    context = int(entry["context_frames"])
    trim_start = int(entry.get("trim_start_frames") or 0)
    front = context + trim_start
    base_frames = int(ge_stitch["base_frames"])
    base_played = int(ge_stitch.get("base_played") or 0)
    if base_played < 1:
        base_played = max(1, base_frames - context)

    stitched_images, prior_frame_count = media.stitch_extended_video_frames(
        prior_video_path,
        images,
        direction=direction,
        fps=fps,
        anchor_context_frames=int(ge_stitch["anchor_context_frames"]),
        generated_new_frames=int(ge_stitch["added_frames"]),
        base_played=base_played,
        color_space=color_space,
        notes=notes,
        check_cancel=check_cancel,
    )
    expected_prior_frames = timing.frames_at_fps(base_played, fps)
    if abs(int(prior_frame_count) - expected_prior_frames) > 1:
        raise ValueError(
            f"H3 Save Segment: prior take video {base_video_file!r} decoded to {prior_frame_count} frames at "
            f"{float(fps):g} fps, expected {expected_prior_frames} (±1) for {base_played} base frames; "
            f"cannot stitch generative {direction} extend video."
        )

    played = entry.get("played")
    out_images = stitched_images
    end_sample = None
    if played is not None:
        expected_played = max(1, timing.frames_at_fps(played, fps))
        out_images = stitched_images[:expected_played]
        if waveform is not None and sample_rate:
            end_sample = timing.sample_at_frame(front + played, sample_rate)
    elif waveform is not None and sample_rate:
        end_sample = timing.sample_at_frame(entry["frames"], sample_rate)

    last_image = out_images[-1]
    entry["exit_motion"] = round(media.exit_motion_score(out_images, fps=fps), 4)
    segment_audio = None
    if waveform is not None and sample_rate:
        start_sample = timing.sample_at_frame(front, sample_rate)
        segment_audio = (waveform[:, start_sample:end_sample], sample_rate)

    file = entry["stem"] + ".mp4"
    video_path = os.path.join(folder, file)
    encoded = _write_staged_video(
        video_path,
        prefix=f".{entry['stem']}.",
        writer=lambda tmp_video: media.write_segment_video(
            tmp_video, out_images, fps, crf, segment_audio,
            color_space=color_space, codec=codec, metadata=run and run.metadata,
            check_cancel=check_cancel,
        ),
    )
    if run is not None and run.generation is not None:
        entry["generation"] = run.generation

    overlap_record = None
    if context > 0 and trim_start == 0:
        base_overlap_meta = ge_stitch.get("base_overlap")
        prior_overlap_name = (
            base_overlap_meta.get("file")
            if isinstance(base_overlap_meta, dict) and base_overlap_meta.get("file")
            else ge_stitch["base_stem"] + store.OVERLAP_SUFFIX
        )
        prior_overlap_path = os.path.join(folder, prior_overlap_name)
        if os.path.isfile(prior_overlap_path):
            dst_overlap_file = entry["stem"] + store.OVERLAP_SUFFIX
            dst_overlap_path = os.path.join(folder, dst_overlap_file)
            try:
                _write_staged_video(
                    dst_overlap_path,
                    prefix=f".{entry['stem']}_overlap.",
                    writer=lambda overlap_tmp: shutil.copy2(prior_overlap_path, overlap_tmp),
                )
            except BaseException:
                if os.path.exists(video_path):
                    try:
                        os.remove(video_path)
                    except OSError:
                        pass
                raise
            if isinstance(base_overlap_meta, dict):
                overlap_record = {**copy.deepcopy(base_overlap_meta), "file": dst_overlap_file}
            else:
                import av
                try:
                    _, _, _, _, ov_rate, ov_space = media._signature(prior_overlap_path)
                    ov_frames = media._source_frames(prior_overlap_path, 0, None)
                    ov_fps = float(ov_rate) if ov_rate else fps
                except (OSError, ValueError, av.error.FFmpegError):
                    ov_frames = None
                    ov_fps = fps
                    ov_space = color_space
                overlap_record = {
                    "file": dst_overlap_file,
                    "fps": ov_fps,
                    "color_space": ov_space,
                    "codec": codec,
                }
                if ov_frames is not None:
                    overlap_record["frames"] = int(ov_frames)

    store.save_first_frame(folder, entry, out_images[0])
    store.save_last_frame(folder, entry, last_image)
    entry["video"] = {
        "file": file,
        "fps": fps,
        "width": encoded[0],
        "height": encoded[1],
        "frames": int(out_images.shape[0]),
        "color_space": color_space,
        "codec": codec,
    }
    if overlap_record is not None:
        entry["video"]["overlap"] = overlap_record
    return stitched_images


def _save_ge_stitched_guides_and_memory(folder, entry, guide_frames, stitched_images, ext_images, fps, width, height,
                                        color_space, notes, ge_stitch):
    """Update `_guide.png`, `_first_guide.png`, `exit_motion`, and `_mem.zip` across the full stitched frame range."""
    import zipfile
    from . import color

    direction = ge_stitch["direction"]
    base_stub = {"stem": ge_stitch["base_stem"]}
    base_frames = int(ge_stitch["base_frames"])
    base_context = int(ge_stitch.get("base_context_frames") or 0)
    strip_ctx = int(ge_stitch.get("base_strip_context_frames") or 0)
    base_played = int(ge_stitch.get("base_played") or 0)
    added_frames = int(ge_stitch["added_frames"])
    ext_run_frames = int(ge_stitch["ext_run_frames"])
    context = int(entry["context_frames"])
    played = entry.get("played")
    trim_start = int(entry.get("trim_start_frames") or 0)
    front = context + trim_start
    total_frames = int(entry["frames"])
    end_idx = (front + played) if played is not None else total_frames
    end_idx = max(1, min(total_frames, end_idx))

    def _build_and_save_mem(raw_ext):
        picks = sorted(set(range(0, end_idx, 17)) | set(range(0, end_idx, 12)) | {end_idx - 1})
        prior_mem_bytes = {}
        prior_mem_path = store.memory_frames_path(folder, base_stub)
        if os.path.isfile(prior_mem_path):
            try:
                with zipfile.ZipFile(prior_mem_path, "r") as zf:
                    for name in zf.namelist():
                        if name.endswith(".jpg"):
                            try:
                                prior_mem_bytes[int(name[:-4])] = zf.read(name)
                            except ValueError:
                                pass
            except (OSError, zipfile.BadZipFile):
                prior_mem_bytes = {}

        frame_map = {}
        missing_prior_24 = {}
        use_stitched_24 = (
            stitched_images is not None
            and abs(float(fps) - 24.0) <= 1e-3
            and stitched_images.shape[1] == height
            and stitched_images.shape[2] == width
            and color_space not in color.HDR_SPACES
        )
        ext_start = (total_frames - ext_run_frames) if direction == "tail" else 0
        ext_end = ext_start + int(raw_ext.shape[0])

        for idx in picks:
            if direction == "tail":
                if idx >= base_frames and ext_start <= idx < ext_end:
                    frame_map[idx] = raw_ext[idx - ext_start]
                elif idx in prior_mem_bytes:
                    frame_map[idx] = prior_mem_bytes[idx]
                elif ext_start <= idx < ext_end:
                    frame_map[idx] = raw_ext[idx - ext_start]
                elif use_stitched_24 and idx >= front and (idx - front) < stitched_images.shape[0]:
                    frame_map[idx] = stitched_images[idx - front]
                elif idx >= base_context:
                    missing_prior_24[idx] = idx - base_context
            else:
                if idx < added_frames and idx < raw_ext.shape[0]:
                    frame_map[idx] = raw_ext[idx]
                else:
                    prior_context = base_context + strip_ctx
                    prior_idx = (idx - added_frames) + strip_ctx
                    if prior_idx in prior_mem_bytes:
                        frame_map[idx] = prior_mem_bytes[prior_idx]
                    elif idx < raw_ext.shape[0]:
                        frame_map[idx] = raw_ext[idx]
                    elif use_stitched_24 and idx >= front and (idx - front) < stitched_images.shape[0]:
                        frame_map[idx] = stitched_images[idx - front]
                    elif prior_idx >= prior_context:
                        missing_prior_24[idx] = prior_idx - prior_context

        base_video_file = ge_stitch.get("base_video_file")
        prior_video_path = os.path.join(folder, base_video_file) if base_video_file else None
        if missing_prior_24 and prior_video_path and os.path.isfile(prior_video_path):
            import av
            try:
                _, _, _, _, prior_rate, prior_space = media._signature(prior_video_path)
                prior_fps = float(prior_rate) if prior_rate else 24.0
                vid_indices = {idx: timing.frames_at_fps(p_off, prior_fps) for idx, p_off in missing_prior_24.items()}
                if prior_space in color.HDR_SPACES:
                    wanted = set(vid_indices.values())
                    max_want = max(wanted)
                    decoded_srgb = {}
                    last_frame = None
                    with av.open(prior_video_path) as container:
                        for number, frame in enumerate(container.decode(video=0)):
                            if number in wanted:
                                decoded_srgb[number] = torch.from_numpy(
                                    media._frame_to_rgb(frame, prior_space, "sRGB", width, height, color)
                                )
                            if number >= max_want:
                                break
                            last_frame = frame
                        if wanted - decoded_srgb.keys() and last_frame is not None:
                            final = torch.from_numpy(
                                media._frame_to_rgb(last_frame, prior_space, "sRGB", width, height, color)
                            )
                            for missing_num in wanted - decoded_srgb.keys():
                                decoded_srgb[missing_num] = final
                    for idx, v_idx in vid_indices.items():
                        if v_idx in decoded_srgb:
                            frame_map[idx] = decoded_srgb[v_idx]
                else:
                    decoded = media.read_frames(prior_video_path, sorted(set(vid_indices.values())))
                    for idx, v_idx in vid_indices.items():
                        if v_idx in decoded:
                            arr = decoded[v_idx]
                            if arr.shape[0] != height or arr.shape[1] != width:
                                t = torch.from_numpy(arr.astype("float32") / 255.0).permute(2, 0, 1).unsqueeze(0)
                                t = torch.nn.functional.interpolate(
                                    t, size=(height, width), mode="bilinear", align_corners=False
                                )[0].permute(1, 2, 0).clamp(0.0, 1.0)
                                frame_map[idx] = t
                            else:
                                frame_map[idx] = arr
            except (OSError, ValueError, av.error.FFmpegError):
                pass

        if frame_map:
            store.save_memory_frames_map(folder, entry, frame_map)

    if guide_frames is not None:
        if guide_frames.shape[0] != ext_run_frames:
            raise ValueError(
                f"H3 Save Segment: guide_frames has {guide_frames.shape[0]} frames, but this generative {direction} "
                f"extend run's latent decodes to {ext_run_frames}. Connect the sampler's latent decoded as is, before "
                "any interpolation."
            )
        if direction == "tail":
            ext_start = total_frames - ext_run_frames
            if end_idx - 1 >= ext_start:
                g_last = guide_frames[end_idx - 1 - ext_start]
            else:
                g_last = store.load_continuation_frame(folder, base_stub)
                if g_last is None:
                    g_last = guide_frames[-1]
            store.save_guide_frame(folder, entry, g_last)
            if context == 0:
                first_g = store.load_first_guide_frame(folder, base_stub)
                if first_g is None:
                    first_g = store.load_first_frame(folder, base_stub)
                if first_g is None and stitched_images is not None and stitched_images.shape[0] > 0:
                    first_g = stitched_images[0]
                if first_g is not None:
                    store.save_first_guide_frame(folder, entry, first_g)
            if end_idx - ext_start >= 2:
                ext_end = min(ext_run_frames, end_idx - ext_start)
                entry["exit_motion"] = round(media.exit_motion_score(guide_frames[:ext_end], fps=24.0), 4)
        else:
            at_base_tail = end_idx == total_frames or (
                base_played > 0 and end_idx == front + added_frames + base_played
            )
            if at_base_tail:
                g_last = store.load_continuation_frame(folder, base_stub)
                if g_last is None and stitched_images is not None and stitched_images.shape[0] > 0:
                    g_last = stitched_images[-1]
                if g_last is None:
                    g_last = guide_frames[-1]
            elif end_idx - 1 < ext_run_frames:
                g_last = guide_frames[end_idx - 1]
            else:
                g_last = None
                if stitched_images is not None and stitched_images.shape[0] > 0:
                    sample_idx = max(0, min(stitched_images.shape[0] - 1, timing.frames_at_fps(end_idx - front, fps) - 1))
                    g_last = stitched_images[sample_idx]
                if g_last is None:
                    g_last = store.load_continuation_frame(folder, base_stub)
                if g_last is None:
                    g_last = guide_frames[-1]
            store.save_guide_frame(folder, entry, g_last)
            if context == 0 and guide_frames.shape[0] > 0:
                store.save_first_guide_frame(folder, entry, guide_frames[0])
            if stitched_images is not None:
                played_out = stitched_images[:max(1, timing.frames_at_fps(played, fps))] if played is not None else stitched_images
                entry["exit_motion"] = round(media.exit_motion_score(played_out, fps=fps), 4)
        _build_and_save_mem(guide_frames)
    elif ext_images is not None and entry.get("video"):
        v = entry["video"]
        if (abs(float(fps) - 24.0) > 1e-3
                or abs(int(v["width"]) - int(width)) > 1 or abs(int(v["height"]) - int(height)) > 1):
            notes.append("Warning: guide_frames is not connected on a post-processed/interpolated clip; "
                         "connect the 24 fps first-pass decode to guide_frames so continuing clips do not "
                         "guide from finished frames.")
        elif (ext_images.shape[0] >= ext_run_frames and ext_images.shape[1] == height
              and ext_images.shape[2] == width and color_space not in color.HDR_SPACES):
            _build_and_save_mem(ext_images)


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
    from . import replacement_candidates
    return replacement_candidates.selected_entries(folder, manifest, record["replace"])


def _not_rebuilt(error):
    return f"Full video not rebuilt: {str(error).removeprefix('H3 Timeline: ').rstrip('.')}."


def _prev_segment_for(segments, by_box, after, timeline=None, box_indices=None):
    if after is None:
        return None
    if timeline is not None and box_indices is not None:
        from . import timeline as rules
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
        if "stack" in entry:
            head_handle = max(0, int(entry.get("trim_head_handle") or 0))
            first = head_handle + start
            count = total_played - start - end
        else:
            trim_in = 0
            trim_end = total_played
            if timeline is not None and box_id in box_indices:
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


def _slice_parts_to_range(parts, in_frame, out_frame, *, allow_missing=False):
    """Slice a list of `(entry, first, count, inserted[, label])` parts to `[in_frame, out_frame)`.

    When `allow_missing=True` (used for padded audio margins outside the exported video range),
    unrendered parts are retained as `(None, 0, frames, inserted)` silent placeholders instead of raising.
    """
    total_frames = sum(part[2] for part in parts)
    if out_frame > total_frames:
        raise ValueError(
            f"Export range out_frame ({out_frame}) exceeds timeline length ({total_frames} frames)."
        )
    sliced = []
    cursor = 0
    for part in parts:
        entry, first, count, inserted = part[:4]
        label = part[4] if len(part) > 4 else f"segment {entry['index'] if isinstance(entry, dict) and 'index' in entry else '?'}"
        part_end = cursor + count
        lo = max(in_frame, cursor)
        hi = min(out_frame, part_end)
        if hi > lo:
            if entry is None or not entry.get("video"):
                if not allow_missing:
                    raise ValueError(
                        f"Cannot export range [{in_frame}, {out_frame}): {label} has no saved frames."
                    )
                sliced.append((None, 0, hi - lo, inserted))
            else:
                sliced.append((entry, first + (lo - cursor), hi - lo, inserted))
        cursor = part_end
    if not sliced:
        raise ValueError(f"Export range [{in_frame}, {out_frame}) contains no frames.")
    return sliced


def _leading_movie_frames(parts, in_frame):
    """Count non-inserted Timeline movie frames strictly preceding `in_frame` in `parts`."""
    movie = 0
    cursor = 0
    for part in parts:
        count, inserted = part[2], part[3]
        part_end = cursor + count
        if cursor >= in_frame:
            break
        if not inserted:
            movie += min(in_frame, part_end) - cursor
        cursor = part_end
    return movie


def _virtual_parts_for_range(manifest, spliced, replaced, *, timeline=None, layout_spliced=None):
    """Build full-timeline virtual parts for range slicing, preserving earlier inserting-bridge durations."""
    spliced_for_layout = spliced if layout_spliced is None else layout_spliced
    if timeline is None:
        return ordered_parts(manifest, spliced_for_layout, replaced, timeline=None, loop_trim=False)
    from . import timeline as rules

    segments = manifest["segments"]
    by_box = {(entry.get("timeline") or {}).get("box"): entry for entry in segments}
    by_index = {entry["index"]: entry for entry in segments if "index" in entry}
    inserting = [entry for entry in spliced_for_layout if (entry.get("timeline") or {}).get("mode", "insert") != "edit"]
    editing = [entry for entry in spliced if (entry.get("timeline") or {}).get("mode") == "edit"]
    leading = {entry["box"]: entry for entry in inserting}
    all_replacing = [*editing, *replaced]
    candidates = {entry["box"]: entry for entry in all_replacing}
    box_indices = {box.id: idx for idx, box in enumerate(timeline.boxes)}
    cuts = {}
    for candidate in all_replacing:
        after_idx = box_indices.get(candidate["box"])
        if after_idx is None:
            continue
        before_idx = rules.previous_index(timeline, after_idx)
        if before_idx is None:
            label = candidate.get("candidate") or candidate.get("box")
            raise ValueError(f"H3 Timeline: replacement {label} has no saved boxes on both sides")
        record = candidate["timeline"]
        cuts[after_idx] = (record["right"], cuts.get(after_idx, (0, 0))[1])
        cuts[before_idx] = (cuts.get(before_idx, (0, 0))[0], record["left"])
    ti_list = getattr(timeline, "trim_in", None) or []
    to_list = getattr(timeline, "trim_out", None) or []
    virtual_parts = []
    for b_idx, box in enumerate(timeline.boxes):
        box_id = box.id
        entry = by_box.get(box_id) or by_index.get(b_idx + 1)
        if box_id in leading:
            virtual_parts.append((leading[box_id], 0, store.played_frames(leading[box_id]), True, f"bridge before {box_id}"))
        if box_id in candidates:
            virtual_parts.append((candidates[box_id], 0, store.played_frames(candidates[box_id]), False, f"bridge before {box_id}"))
        start, end = cuts.get(b_idx, (0, 0))
        if entry is not None:
            total_played = store.played_frames(entry)
            if "stack" in entry:
                head_handle = max(0, int(entry.get("trim_head_handle") or 0))
                first = head_handle + start
                count = total_played - start - end
            else:
                trim_in = 0
                trim_end = total_played
                if b_idx < len(ti_list) and ti_list[b_idx]:
                    trim_in = int(ti_list[b_idx])
                if b_idx < len(to_list) and to_list[b_idx] is not None:
                    trim_end = min(total_played, int(to_list[b_idx]))
                first = trim_in + start
                count = (trim_end - trim_in) - start - end
            if count < 1:
                raise ValueError(f"H3 Timeline: replacements leave no frame of segment {entry['index']}")
            virtual_parts.append((entry, first, count, False, f"clip {b_idx + 1} ({box_id})"))
        else:
            vis = max(0, rules.visible_frames(timeline, b_idx) - start - end)
            if vis > 0:
                virtual_parts.append((None, 0, vis, False, f"clip {b_idx + 1} ({box_id})"))
    return virtual_parts


def _ordered_parts_for_range(manifest, spliced, replaced, in_frame, out_frame, *, timeline=None, layout_spliced=None):
    """Build ordered video/audio parts sliced to `[in_frame, out_frame)`, allowing unrendered boxes outside the range."""
    virtual_parts = _virtual_parts_for_range(
        manifest, spliced, replaced, timeline=timeline, layout_spliced=layout_spliced
    )
    return _slice_parts_to_range(virtual_parts, in_frame, out_frame)


def _entry_trim_bounds(entry, box_id, timeline=None, box_indices=None):
    """(base_in, visible_frames) for `entry` in its clip's local frame coordinates."""
    if timeline is not None and box_indices is not None and box_id in box_indices:
        from . import timeline as rules
        b_idx = box_indices[box_id]
        if rules.clip_speed(timeline, b_idx) != 1.0 or rules.clip_reverse(timeline, b_idx):
            vis = store.played_frames(entry) if "stack" in entry else rules.visible_frames(timeline, b_idx)
            return 0, vis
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


def _cover_for_box(box_id, raw_first, count, timeline=None, box_indices=None):
    if timeline is not None and box_indices is not None and box_id in box_indices:
        from . import timeline as rules
        b_idx = box_indices[box_id]
        spd = rules.clip_speed(timeline, b_idx)
        rev = rules.clip_reverse(timeline, b_idx)
        if spd != 1.0 or rev:
            ti_list = getattr(timeline, "trim_in", None) or ()
            to_list = getattr(timeline, "trim_out", None) or ()
            t_in = int(ti_list[b_idx] or 0) if b_idx < len(ti_list) else 0
            played = rules._rendered_frames(timeline, b_idx)
            t_out = (
                min(played, int(to_list[b_idx]))
                if (b_idx < len(to_list) and to_list[b_idx] is not None)
                else played
            )
            vis = rules.visible_frames(timeline, b_idx)
            return dict(
                box=box_id,
                first=raw_first,
                frames=count,
                speed=spd,
                reverse=rev,
                source_start=t_in,
                source_end=t_out,
                visible_frames=vis,
            )
    return dict(box=box_id, first=raw_first, frames=count)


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
                box_id = record.get("box")
                is_retimed = False
                if timeline is not None and box_id in box_indices:
                    from . import timeline as rules
                    b_idx = box_indices[box_id]
                    is_retimed = rules.clip_speed(timeline, b_idx) != 1.0 or rules.clip_reverse(timeline, b_idx)
                base_offset = 0 if is_retimed else (int(entry.get("trim_in") or 0) if "stack" in entry else 0)
                original = [dict(box=box_id, first=base_offset, frames=store.played_frames(entry))]
            part_first = (
                max(0, first - max(0, int(entry.get("trim_head_handle") or 0)))
                if (not is_edit and "stack" in entry)
                else first
            )
            cursor = 0
            for span in original:
                left, right = max(part_first, cursor), min(part_first + count, cursor + span["frames"])
                if right > left:
                    coverage.append(_cover_for_box(span["box"], span["first"] + left - cursor, right - left, timeline, box_indices))
                cursor += span["frames"]
        result.append(dict(frames=count, coverage=coverage))
    return result


def _virtual_audio_parts(manifest, virtual_parts, *, timeline=None):
    """Build full-timeline audio parts from `virtual_parts`, including unrendered boxes outside an In/Out range."""
    box_indices = {box.id: idx for idx, box in enumerate(timeline.boxes)} if timeline is not None else {}
    ti_list = getattr(timeline, "trim_in", None) or [] if timeline is not None else []
    result = []
    for part in virtual_parts:
        entry, first, count, inserted = part[:4]
        if entry is not None:
            result.extend(audio_parts(manifest, [(entry, first, count, inserted)], timeline=timeline))
        elif inserted:
            result.append(dict(frames=count, coverage=[]))
        else:
            label = part[4] if len(part) > 4 else ""
            match = re.search(r"\(([^)]+)\)$", label) if isinstance(label, str) else None
            box_id = match.group(1) if match else None
            is_retimed = False
            if box_id and timeline is not None and box_id in box_indices:
                from . import timeline as rules
                b_idx = box_indices[box_id]
                is_retimed = rules.clip_speed(timeline, b_idx) != 1.0 or rules.clip_reverse(timeline, b_idx)
            if is_retimed:
                cov = [_cover_for_box(box_id, first, count, timeline, box_indices)]
            else:
                trim_in = 0
                if box_id in box_indices:
                    b_idx = box_indices[box_id]
                    if b_idx < len(ti_list) and ti_list[b_idx]:
                        trim_in = int(ti_list[b_idx])
                cov = [dict(box=box_id, first=trim_in + first, frames=count)] if box_id else []
            result.append(dict(frames=count, coverage=cov, inserted=False))
    return result


def _soundtrack_audio(folder, soundtrack, parts, ordered, *, loop_wrap=False, movie_offset=0, clip_spans=None):
    """The `soundtrack` clips over `ordered`'s `audio_parts`, with each inserted bridge's own audio over the bridge: a
    bridge pushes the clips, so the box after it starts with the sound it has on the Timeline."""
    heard = []
    for part, (entry, first, count, inserted) in zip(parts, ordered):
        if inserted and entry.get("audio_sample_rate"):
            part = {**part, "own": media.entry_audio_window(entry, first, count, store.load_waveform(folder, entry),
                                                            entry["audio_sample_rate"])}
        heard.append(part)
    return audio_tracks.soundtrack_audio(
        soundtrack, heard, loop_wrap=loop_wrap, movie_offset=movie_offset, clip_spans=clip_spans
    )


def _assemble_routed_audio(folder, soundtrack, parts_for_soundtrack, ordered, *, loop_wrap=False, manifest=None,
                           timeline=None, delivery=None, movie_offset=0, loudness_report=None, clip_spans=None,
                           audio_ordered=None, audio_trim=None):
    """Assemble final audio according to `delivery['audio_routing']` (`replace`, `mix`, `generated_only`),
    returning `(final_audio, generated_audio, soundtrack_slot_audios)`."""
    spec = delivery or {}
    routing = spec.get("audio_routing", "replace")
    gen_gain = float(spec.get("generated_gain_db", 0.0) or 0.0)
    st_gain = float(spec.get("soundtrack_gain_db", 0.0) or 0.0)
    clip_protect = bool(spec.get("audio_clip_protection", True))
    need_stems = bool(spec.get("export_stems", False))

    need_gen = need_stems or routing in ("mix", "generated_only") or not soundtrack
    need_st = bool(soundtrack) and (need_stems or routing in ("replace", "mix"))

    gen_parts = audio_ordered if audio_ordered is not None else ordered
    room_tone_matching = bool(spec.get("room_tone_matching", True))
    gen_audio = (_generated_audio(folder, gen_parts, loop_wrap=loop_wrap, manifest=manifest, timeline=timeline,
                                  audio_trim=audio_trim, room_tone_matching=room_tone_matching)
                 if need_gen else None)
    st_audio = None
    slot_audios = {}
    if need_st:
        parts = parts_for_soundtrack if parts_for_soundtrack is not None else audio_parts(manifest, ordered, timeline=timeline)
        st_audio = _soundtrack_audio(
            folder, soundtrack, parts, ordered, loop_wrap=loop_wrap, movie_offset=movie_offset, clip_spans=clip_spans
        )
        if need_stems:
            slot_audios = audio_tracks.soundtrack_slot_audios(
                soundtrack, parts, loop_wrap=loop_wrap, movie_offset=movie_offset, clip_protect=clip_protect,
                clip_spans=clip_spans,
            )
    final_audio = media.mix_audio_buses(
        gen_audio,
        st_audio,
        mode=routing,
        generated_gain_db=gen_gain,
        soundtrack_gain_db=st_gain,
        clip_protect=clip_protect,
        loudness_target_lufs=spec.get("loudness_target_lufs"),
        loudness_preset=spec.get("loudness_preset", "off"),
        loudness_report=loudness_report,
    )
    return final_audio, gen_audio, slot_audios


def _generated_audio(
    folder,
    parts,
    *,
    loop_wrap=False,
    manifest=None,
    timeline=None,
    audio_trim=None,
    room_tone_matching: bool = True,
):
    """The parts' own audio, each window from its saved waveform, tick-aligned across carried seams.
    Zero-time `edit` bridges with `audio_mode == 'keep_original'` expand into the untouched original audio
    of their `before` tail and `after` head (zero Audio-VAE generational loss).
    Active `cut_transitions` with `audio_offset` or `audio_crossfade` apply per-cut J/L offsets and
    raised-cosine crossfades strictly bounded to real audio handles (with +/-3 ms de-click fallback).
    When `audio_trim=(offset_frames, count_frames)` is provided, parts outside `[offset_frames, offset_frames + count_frames)`
    tolerate unrendered entries or missing waveforms as silent placeholders, and the assembled waveform is sliced to
    exact sample bounds for `count_frames` starting at `offset_frames`."""
    from . import cut_transitions as ct

    items = []
    cut_audio = []
    item_joins = []
    prev_was_bridge = False
    tr_by_box = ct.by_before(getattr(timeline, "cut_transitions", None)) if timeline is not None else {}
    active_bridge_boxes = {
        bridge["before"]
        for bridge in getattr(timeline, "all_bridges", ()) or ()
        if isinstance(bridge, dict) and bridge.get("bypass") is not True
    } if timeline is not None else set()
    segments = (manifest or {}).get("segments") or []
    by_box = {(e.get("timeline") or {}).get("box"): e for e in segments}
    box_indices = {box.id: idx for idx, box in enumerate(timeline.boxes)} if timeline is not None else {}
    trim_lo = audio_trim[0] if audio_trim is not None else None
    trim_hi = (audio_trim[0] + audio_trim[1]) if audio_trim is not None else None
    part_cursor = 0

    def _entry_join(entry, box_id_val):
        box_obj = timeline.boxes[box_indices[box_id_val]] if (timeline is not None and box_id_val in box_indices) else None
        return scene_join.resolve_entry_join(entry, box=box_obj)

    def _load_wave(entry, allow_missing_file):
        sr_val = entry.get("audio_sample_rate") if entry is not None else None
        if not sr_val:
            return None, None
        try:
            return store.load_waveform(folder, entry), sr_val
        except (FileNotFoundError, OSError):
            if allow_missing_file:
                return None, None
            raise

    for idx, part in enumerate(parts):
        e, first, count = part[:3]
        inserted = bool(part[3]) if len(part) > 3 else False
        in_pad_margin = (
            trim_lo is not None and (part_cursor + count <= trim_lo or part_cursor >= trim_hi)
        )
        part_cursor += count
        if e is None:
            items.append((None, 0, count, None, None, None, True, False))
            cut_audio.append(None)
            item_joins.append("new_scene")
            prev_was_bridge = False
            continue
        rec = e.get("timeline") or {}
        is_edit = (rec.get("mode") == "edit" and "left" in rec and "right" in rec)
        if is_edit and rec.get("audio_mode", "keep_original") == "keep_original":
            left_n, right_n = int(rec["left"]), int(rec["right"])
            before_entry = after_entry = None
            before_cut_first = after_base_first = 0
            if idx > 0 and parts[idx - 1][0] is not None and "box" not in parts[idx - 1][0]:
                before_entry, b_first, b_count = parts[idx - 1][:3]
                before_cut_first = b_first + b_count
            if idx + 1 < len(parts) and parts[idx + 1][0] is not None and "box" not in parts[idx + 1][0]:
                after_entry, a_first, _ = parts[idx + 1][:3]
                after_base_first = max(0, a_first - right_n)
            if (before_entry is None or after_entry is None) and segments:
                after_seg = after_entry or by_box.get(e["box"])
                before_seg = before_entry or _prev_segment_for(segments, by_box, after_seg, timeline=timeline, box_indices=box_indices)
                if before_entry is None and before_seg is not None:
                    before_entry = before_seg
                    b_base, b_vis = _entry_trim_bounds(before_seg, (before_seg.get("timeline") or {}).get("box"), timeline, box_indices)
                    b_head = max(0, int(before_seg.get("trim_head_handle") or 0)) if "stack" in before_seg else 0
                    before_cut_first = (b_head + b_vis - left_n) if "stack" in before_seg else (b_base + b_vis - left_n)
                if after_entry is None and after_seg is not None:
                    after_entry = after_seg
                    a_base, _ = _entry_trim_bounds(after_seg, (after_seg.get("timeline") or {}).get("box"), timeline, box_indices)
                    a_head = max(0, int(after_seg.get("trim_head_handle") or 0)) if "stack" in after_seg else 0
                    after_base_first = a_head if "stack" in after_seg else a_base
            if before_entry is not None and after_entry is not None:
                sub_spans = [(before_entry, before_cut_first, left_n), (after_entry, after_base_first, right_n)]
                cursor = 0
                added_any = False
                for sub_e, sub_base, sub_len in sub_spans:
                    lo = max(first, cursor)
                    hi = min(first + count, cursor + sub_len)
                    if hi > lo:
                        sub_wave, sub_sr = _load_wave(sub_e, in_pad_margin)
                        items.append((sub_e, sub_base + lo - cursor, hi - lo, store.played_frames(sub_e), sub_wave, sub_sr, False, False))
                        cut_audio.append(None)
                        sub_box = (sub_e.get("timeline") or {}).get("box") if isinstance(sub_e, dict) else None
                        item_joins.append(_entry_join(sub_e, sub_box))
                        added_any = True
                    cursor += sub_len
                if added_any:
                    prev_was_bridge = True
                continue
        wave, sr = _load_wave(e, in_pad_margin)
        is_bridge = bool(inserted or is_edit or "box" in e)
        break_seam = bool(inserted or is_edit)
        box_id = rec.get("box") if not is_bridge else None
        tr = tr_by_box.get(box_id) if box_id else None
        ca = None
        if (len(items) > 0 and not is_bridge and not prev_was_bridge
                and box_id not in active_bridge_boxes and ct.is_audio_active(tr)):
            ca = {
                "offset_frames": int(tr.get("audio_offset") or 0),
                "crossfade_frames": int(tr.get("audio_crossfade") or 0),
            }
        items.append((e, first, count, store.played_frames(e), wave, sr, break_seam))
        cut_audio.append(ca)
        item_joins.append(_entry_join(e, box_id))
        prev_was_bridge = is_bridge
    assemble_kwargs = {
        "loop_wrap": loop_wrap,
        "cut_audio": cut_audio if any(cut_audio) else None,
    }
    if any(j == "new_scene" for j in item_joins):
        assemble_kwargs["joins"] = item_joins
    if not room_tone_matching:
        assemble_kwargs["room_tone_matching"] = False
    assembled = media.assemble_entry_audio(items, **assemble_kwargs)
    if audio_trim is not None:
        return media.slice_audio_frames(assembled, audio_trim[0], audio_trim[1])
    return assembled


def _video_windows(folder, parts):
    return [(os.path.join(folder, e["video"]["file"]), *media.window_at_fps(first, count, e["video"].get("fps")))
            for e, first, count, *_ in parts]


def _window_crop_x(parts, timeline):
    """Per-part normalized horizontal pan anchor `crop_x` aligned with `parts` (0.0 when unset)."""
    if timeline is None or not getattr(timeline, "crop_x", None):
        return None
    by_id = {
        box.id: float(timeline.crop_x[idx]) if idx < len(timeline.crop_x) and timeline.crop_x[idx] is not None else 0.0
        for idx, box in enumerate(getattr(timeline, "boxes", ()))
    }
    result = []
    any_nonzero = False
    for entry, _, _, _ in parts:
        val = 0.0
        if isinstance(entry, dict):
            box_id = (entry.get("timeline") or {}).get("box") or entry.get("box")
            if box_id in by_id:
                val = by_id[box_id]
            elif isinstance(entry.get("index"), int):
                bidx = entry["index"] - 1
                if 0 <= bidx < len(timeline.crop_x) and timeline.crop_x[bidx] is not None:
                    val = float(timeline.crop_x[bidx])
        if abs(val) > 1e-6:
            any_nonzero = True
        result.append(val)
    return result if any_nonzero else None


def _video_transitions(parts, timeline):
    """Per-part incoming deterministic visual cut transition aligned with `parts`, or None."""
    from . import cut_transitions as ct

    if timeline is None or not getattr(timeline, "cut_transitions", None):
        return [None] * len(parts)
    tr_by_box = ct.by_before(timeline.cut_transitions)
    result = [None] * len(parts)
    for idx in range(1, len(parts)):
        prev_entry, _, _, prev_inserted = parts[idx - 1]
        entry, _, _, inserted = parts[idx]
        if prev_entry is None or entry is None or inserted or prev_inserted or "box" in entry or "box" in prev_entry:
            continue
        box_id = (entry.get("timeline") or {}).get("box")
        tr = tr_by_box.get(box_id) if box_id else None
        if ct.is_visual_active(tr):
            result[idx] = {
                "type": tr["type"],
                "frames": int(tr["frames"]),
                "direction": tr.get("direction", "left"),
            }
    return result


def _video_seams(folder, parts):
    """Per-part incoming continuation seam descriptor aligned with `parts`, or None where no overlap blend applies."""
    seams = [None] * len(parts)
    for idx in range(1, len(parts)):
        prev_entry, prev_first, prev_count, prev_inserted = parts[idx - 1]
        entry, first, _, inserted = parts[idx]
        if inserted or prev_inserted or first != 0:
            continue
        if not media.continuation_seam_eligible(prev_entry, entry):
            continue
        prev_head = max(0, int(prev_entry.get("trim_head_handle") or 0)) if "stack" in prev_entry else 0
        if prev_first + prev_count != prev_head + store.played_frames(prev_entry):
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
            preview_parts = audio_parts(manifest, ordered)
            preview_spans = audio_tracks.clip_spans_on_output(soundtrack, preview_parts, output_offset_sec=0.0)
            waveform, rate = _soundtrack_audio(folder, soundtrack, preview_parts, ordered, clip_spans=preview_spans)
        except ValueError as error:
            return f"No preview: {str(error).removeprefix('H3 Timeline: ').rstrip('.')}."
        waveform, rate = media.mix_audio_buses(None, (waveform, rate), mode="replace", clip_protect=True)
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
                       timeline=None, mastering=None, color_match=None, loudness_preset=None, declick_seams=None,
                       balance_clips=None, delivery=None, check_cancel=None, layout_spliced=None,
                       unique_filename=False):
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
    from . import sequence_mastering
    mastering_opts = sequence_mastering.normalize_options(
        mastering,
        color_match=color_match,
        loudness_preset=loudness_preset,
        declick_seams=declick_seams,
        balance_clips=balance_clips,
    )
    from .timeline_api.service import authorize_sequence
    authorize_sequence(name, managed_owner, "full_video")
    if restack is not None:
        manifest = restack(folder, manifest, effective_crf)
    if manifest.get('_track_timeline') is not None:
        from . import track_output
        mode = 'full' if kind in ('full', 'draft') else 'so_far'
        quality = 'master' if kind == 'full' else 'draft'
        record, building, note = track_output.ensure(
            folder, name, manifest['_track_timeline'], manifest, effective_crf, mode, quality=quality,
            active_bridges={e['box'] for e in spliced} if spliced is not None else None,
            mastering=mastering_opts,
            delivery=spec,
            check_cancel=check_cancel,
        )
        return BUILDING if building else (f"Full video: {record['file']}" if record else note)
    with sequence_lock(folder):
        from . import cut_transitions as ct
        ct_fp = ct.fingerprint_payload(getattr(timeline, "cut_transitions", None)) if timeline is not None else ()
        cg_fp = sequence_mastering.grade_fingerprint(timeline) if timeline is not None else None
        if kind == "draft" and spec.get("is_default_mp4", True):
            try:
                sources = audio_tracks.soundtrack_sources(soundtrack)
            except ValueError:
                sources = ()
            existing_master = store.current_full_video(folder, manifest, [*spliced, *replaced], sources,
                                                       key="full_video", blend_seams=True,
                                                       loop_trim=effective_loop_trim, mastering=mastering_opts,
                                                       cut_transitions=ct_fp, color_grade_hash=cg_fp)
            if existing_master is not None and not (unique_filename and existing_master.get("file") == f"{name}{VIDEO_KINDS['full'][1]}"):
                return f"Full video: {os.path.join(folder, existing_master['file'])}."
        if background:
            plan, note = _plan_full_video(folder, name, manifest, effective_crf, spliced, soundtrack, replaced,
                                          defer_audio=True, blend_seams=blend_seams, preset=preset,
                                          loop_trim=effective_loop_trim, timeline=timeline, mastering=mastering_opts,
                                          delivery=spec, layout_spliced=layout_spliced)
        else:
            plan, note = _plan_full_video(folder, name, manifest, effective_crf, spliced, soundtrack, replaced,
                                          blend_seams=blend_seams, preset=preset,
                                          loop_trim=effective_loop_trim, timeline=timeline, mastering=mastering_opts,
                                          delivery=spec, layout_spliced=layout_spliced)
        if plan is not None:
            plan["kind"] = kind if spec.get("is_default_mp4", True) else "delivery"
            plan["restack"] = restack
            plan["unique_filename"] = bool(unique_filename)
            if check_cancel is not None:
                plan["check_cancel"] = check_cancel
        if plan is None:
            return note
        if background:
            return _start_full_video(plan)
    return _finish_full_video(plan)


# Background builds by (sequence folder, kind): {"fingerprint", "thread", "error"}. One build of each kind per folder
# at a time. Each kind is (the manifest key that records it, its file's suffix).
_BUILDS = {}
_BUILDS_LOCK = threading.Lock()
BUILDING = "The full video is being built in the background."
_STALE_FULL_VIDEO = "Full video not recorded: the saved boxes changed while it was built; it is built again from them."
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


def _same_folder(a, b):
    if not isinstance(a, str) or not isinstance(b, str) or not a or not b:
        return False
    if os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b)):
        return True
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except OSError:
        return False


_ACTIVE_VIDEO_BUILD_REQUESTS: dict[str, int] = {}


def _begin_video_build_request(folder: str) -> str:
    """Register an in-flight `request_video_build` call for `folder` before releasing `sequence_lock`."""
    key = os.path.normcase(os.path.normpath(folder))
    with _BUILDS_LOCK:
        _ACTIVE_VIDEO_BUILD_REQUESTS[key] = _ACTIVE_VIDEO_BUILD_REQUESTS.get(key, 0) + 1
    return key


def _end_video_build_request(key: str | None) -> None:
    """Unregister a previously registered `request_video_build` call."""
    if not key:
        return
    with _BUILDS_LOCK:
        count = _ACTIVE_VIDEO_BUILD_REQUESTS.get(key, 0)
        if count <= 1:
            _ACTIVE_VIDEO_BUILD_REQUESTS.pop(key, None)
        else:
            _ACTIVE_VIDEO_BUILD_REQUESTS[key] = count - 1


def has_active_video_build(folder):
    """Return True if any background video build thread or in-flight build request is active for sequence `folder`."""
    if not isinstance(folder, str) or not folder.strip():
        return False
    import sys

    with _BUILDS_LOCK:
        for req_folder, count in _ACTIVE_VIDEO_BUILD_REQUESTS.items():
            if count > 0 and _same_folder(req_folder, folder):
                return True
        for key, build in _BUILDS.items():
            thread = (build or {}).get("thread")
            if thread is None or not thread.is_alive():
                continue
            build_folder = key[0] if isinstance(key, tuple) and key else key
            if _same_folder(build_folder, folder):
                return True

    pkg = __package__ or "h3_continuity"
    partial_video = sys.modules.get(f"{pkg}.partial_video")
    if partial_video is not None:
        with partial_video._LOCK:
            for job_folder, job in partial_video._JOBS.items():
                thread = (job or {}).get("thread")
                if thread is None or not thread.is_alive():
                    continue
                if _same_folder(job_folder, folder):
                    return True

    track_output = sys.modules.get(f"{pkg}.track_output")
    if track_output is not None:
        with track_output._LOCK:
            for key, job in track_output._JOBS.items():
                thread = (job or {}).get("thread")
                if thread is None or not thread.is_alive():
                    continue
                job_folder = key[0] if isinstance(key, tuple) and key else key
                if _same_folder(job_folder, folder):
                    return True

    return False


def wait_full_video(folder, timeout=None):
    """Waits for the background builds of `folder`, if any (tests and shutdown)."""
    deadline = None if timeout is None else time.monotonic() + timeout
    norm = os.path.normcase(folder)
    from . import partial_video, track_output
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


def clear_video_build_errors(folder):
    """Clear cached non-running video build error entries for `folder` so retries run a fresh encode."""
    if not isinstance(folder, str) or not folder.strip():
        return 0
    cleared = 0
    with _BUILDS_LOCK:
        to_delete = []
        for key, build in _BUILDS.items():
            if not isinstance(build, dict):
                continue
            thread = build.get("thread")
            if thread is not None and thread.is_alive():
                continue
            if not build.get("error"):
                continue
            build_folder = key[0] if isinstance(key, tuple) and key else key
            if _same_folder(build_folder, folder):
                to_delete.append(key)
        for key in to_delete:
            _BUILDS.pop(key, None)
            cleared += 1
    return cleared


def _is_request_cancelled(exc):
    try:
        from .takes import RequestCancelled
        if isinstance(exc, RequestCancelled):
            return True
    except Exception:
        pass
    return type(exc).__name__ == "RequestCancelled"


def _queue_pinned_files(sequence):
    if not isinstance(sequence, str) or not sequence.strip():
        return set()
    try:
        from . import delivery_queue
        return delivery_queue.pinned_output_files(sequence)
    except Exception:
        return set()


def _start_full_video(plan):
    key = (os.path.normcase(plan["folder"]), plan.get("kind", "full"))
    build_fp = plan.get("build_fingerprint") or plan["fingerprint"]
    with _BUILDS_LOCK:
        build = _BUILDS.get(key) or {}
        thread = build.get("thread")
        if thread is not None and thread.is_alive():
            return BUILDING
        if build.get("error") and build.get("fingerprint") == build_fp:
            return build["error"]  # the same segments failed already; a change to them tries again

        def run():
            stale = False
            cancelled_exc = False
            try:
                note = _finish_full_video(plan)
                if note == _STALE_FULL_VIDEO or note.startswith("Full video not recorded:"):
                    stale = True
                    error = None
                else:
                    error = None if note.startswith("Full video:") else note
            except Exception as failure:  # an encode error must not kill ComfyUI's server thread
                if _is_request_cancelled(failure):
                    cancelled_exc = True
                    error = None
                else:
                    error = f"Full video could not be saved: {failure}"
            with _BUILDS_LOCK:
                if stale or cancelled_exc:
                    if (_BUILDS.get(key) or {}).get("thread") is thread:
                        _BUILDS.pop(key, None)
                else:
                    _BUILDS[key] = {"fingerprint": build_fp, "thread": None, "error": error}
            _notify(plan["name"])

        thread = threading.Thread(target=run, name=f"h3c-{plan.get('kind', 'full')}-video-{plan['name']}", daemon=True)
        _BUILDS[key] = {"fingerprint": build_fp, "thread": thread, "error": None}
        thread.start()
    return BUILDING


def _notify(name):
    """Tells open Studios that a sequence's full video changed, so they ask for status again."""
    import sys
    instance = getattr(getattr(sys.modules.get("server"), "PromptServer", None), "instance", None)
    if instance is not None:
        try:
            instance.send_sync("h3c-full-video", {"name": name})
        except Exception:
            pass


def _plan_full_video(folder, name, manifest, crf, spliced, soundtrack, replaced, *, defer_audio=False,
                     blend_seams=True, preset="medium", loop_trim=False, timeline=None, mastering=None, delivery=None,
                     layout_spliced=None):
    """(what to encode, None), or (None, why the full video can't be built). Holds no files open."""
    from . import sequence_mastering, subtitles as _subtitles
    mastering_opts = sequence_mastering.normalize_options(mastering)
    active_bridge_ids = {
        e["box"]
        for e in (layout_spliced if layout_spliced is not None else spliced)
        if isinstance(e, dict) and e.get("box")
    }
    spec = delivery or media.resolve_delivery_spec(None, default_crf=crf, check_available=False)
    spec = _subtitles.attach_subtitle_digest(spec, timeline, active_bridges=active_bridge_ids)
    spec = media.attach_reframing_digest(spec, timeline)
    dkey = media.delivery_fingerprint_key(spec)
    in_frame = spec.get("in_frame")
    out_frame = spec.get("out_frame")
    has_range = in_frame is not None and out_frame is not None
    if has_range:
        loop_trim = False
    segments = manifest["segments"]
    if not segments and not (has_range and spliced):
        return None, "Full video not rebuilt: no segments are saved."
    if not (has_range and timeline is not None):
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
    from . import cut_transitions as ct
    ct_fp = ct.fingerprint_payload(getattr(timeline, "cut_transitions", None)) if timeline is not None else ()
    cg_fp = sequence_mastering.grade_fingerprint(timeline) if timeline is not None else None
    fingerprint = store.full_video_fingerprint(folder, manifest, [*spliced, *replaced], sources,
                                               blend_seams=blend_seams, loop_trim=loop_trim,
                                               cut_transitions=ct_fp, delivery_key=dkey, color_grade_hash=cg_fp)
    if fingerprint is None:
        return None, "Full video not rebuilt: a segment video or audio source is missing."
    master_fingerprint = (fingerprint if blend_seams
                          else store.full_video_fingerprint(folder, manifest, [*spliced, *replaced], sources,
                                                            blend_seams=True, loop_trim=loop_trim,
                                                            cut_transitions=ct_fp, delivery_key=dkey,
                                                            color_grade_hash=cg_fp))
    try:
        if has_range:
            virtual_parts = _virtual_parts_for_range(
                manifest, spliced, replaced, timeline=timeline, layout_spliced=layout_spliced
            )
            ordered = _slice_parts_to_range(virtual_parts, in_frame, out_frame)
            total_vframes = sum(p[2] for p in virtual_parts)
            audio_pad = ct.audio_range_pad(getattr(timeline, "cut_transitions", None)) if timeline is not None else 0
            if audio_pad > 0:
                pad_in, pad_out = ct.padded_audio_range(in_frame, out_frame, total_vframes, pad=audio_pad)
                audio_ordered = _slice_parts_to_range(virtual_parts, pad_in, pad_out, allow_missing=True)
                audio_trim = (in_frame - pad_in, out_frame - in_frame)
            else:
                audio_ordered = None
                audio_trim = None
            video_ordered = ordered
            video_output_trim = None
            video_clock_origin = None
            visual_pad = ct.visual_range_pad(getattr(timeline, "cut_transitions", None)) if timeline is not None else 0
            if visual_pad > 0:
                vpad_in, vpad_out = ct.padded_visual_range(in_frame, out_frame, total_vframes, pad=visual_pad)
                raw_vparts = _slice_parts_to_range(virtual_parts, vpad_in, vpad_out, allow_missing=True)
                part_spans = []
                cur = vpad_in
                for part in raw_vparts:
                    part_spans.append((cur, cur + part[2], part))
                    cur += part[2]
                in_range_idxs = [
                    i for i, (p_start, p_end, _) in enumerate(part_spans)
                    if p_end > in_frame and p_start < out_frame
                ]
                if in_range_idxs:
                    def _has_video_media(part):
                        entry = part[0]
                        if not isinstance(entry, dict) or not isinstance(entry.get("video"), dict):
                            return False
                        vfile = entry["video"].get("file")
                        return bool(vfile) and os.path.isfile(os.path.join(folder, vfile))

                    lo_i = in_range_idxs[0]
                    while lo_i > 0 and _has_video_media(part_spans[lo_i - 1][2]):
                        lo_i -= 1
                    hi_i = in_range_idxs[-1]
                    while hi_i + 1 < len(part_spans) and _has_video_media(part_spans[hi_i + 1][2]):
                        hi_i += 1
                    cand_vparts = [p for _, _, p in part_spans[lo_i:hi_i + 1]]
                    eff_pad_in = part_spans[lo_i][0]
                    eff_pad_out = part_spans[hi_i][1]
                    if (eff_pad_in < in_frame or eff_pad_out > out_frame) and any(
                        item is not None for item in _video_transitions(cand_vparts, timeline)
                    ):
                        from fractions import Fraction
                        video_ordered = cand_vparts
                        first_clip_tl_start = eff_pad_in
                        first_clip_full_first = 0
                        vcur = 0
                        for vpart in virtual_parts:
                            vcount = vpart[2]
                            if vcur <= eff_pad_in < vcur + vcount:
                                first_clip_tl_start = vcur
                                first_clip_full_first = vpart[1]
                                break
                            vcur += vcount
                        video_output_trim = (eff_pad_in, in_frame, out_frame)
                        clip0_clock = Fraction(first_clip_tl_start, timing.FPS)
                        video_clock_origin = (
                            (clip0_clock, first_clip_full_first) if first_clip_full_first else clip0_clock
                        )
            movie_offset = _leading_movie_frames(virtual_parts, in_frame)
            soundtrack_parts = audio_parts(manifest, ordered, timeline=timeline) if soundtrack else None
            full_soundtrack_parts = _virtual_audio_parts(manifest, virtual_parts, timeline=timeline) if soundtrack else None
            soundtrack_clip_spans = (
                audio_tracks.clip_spans_on_output(
                    soundtrack, full_soundtrack_parts, output_offset_sec=float(in_frame) / timing.FPS
                )
                if soundtrack and full_soundtrack_parts is not None else None
            )
        else:
            ordered = ordered_parts(manifest, spliced, replaced, timeline=timeline, loop_trim=loop_trim)
            video_ordered = ordered
            video_output_trim = None
            video_clock_origin = None
            audio_ordered = None
            audio_trim = None
            movie_offset = 0
            soundtrack_parts = audio_parts(manifest, ordered, timeline=timeline) if soundtrack else None
            if soundtrack and soundtrack_parts is not None:
                if timeline is not None and len(segments) < len(timeline.boxes):
                    full_virtual = _virtual_parts_for_range(
                        manifest, spliced, replaced, timeline=timeline, layout_spliced=layout_spliced
                    )
                    full_soundtrack_parts = _virtual_audio_parts(manifest, full_virtual, timeline=timeline)
                else:
                    full_soundtrack_parts = soundtrack_parts
                soundtrack_clip_spans = audio_tracks.clip_spans_on_output(
                    soundtrack, full_soundtrack_parts, output_offset_sec=0.0
                )
            else:
                soundtrack_clip_spans = None
    except ValueError as error:
        return None, _not_rebuilt(error)
    raw_seams = _video_seams(folder, video_ordered)
    has_active_seams = any(item is not None for item in raw_seams)
    raw_transitions = _video_transitions(video_ordered, timeline)
    has_active_transitions = any(item is not None for item in raw_transitions)
    ordered_transitions = raw_transitions if video_ordered is ordered else _video_transitions(ordered, timeline)
    deferred_audio = None
    gen_audio = None
    slot_audios = {}
    loudness_report = {}
    if defer_audio:
        audio = None
        deferred_audio = (
            list(soundtrack),
            soundtrack_parts,
            copy.deepcopy(ordered),
            copy.deepcopy(manifest),
            timeline,
            movie_offset,
            soundtrack_clip_spans,
            copy.deepcopy(audio_ordered) if audio_ordered is not None else None,
            audio_trim,
        )
    else:
        try:
            audio, gen_audio, slot_audios = _assemble_routed_audio(
                folder,
                soundtrack,
                soundtrack_parts,
                ordered,
                loop_wrap=loop_trim,
                manifest=manifest,
                timeline=timeline,
                delivery=spec,
                movie_offset=movie_offset,
                loudness_report=loudness_report,
                clip_spans=soundtrack_clip_spans,
                audio_ordered=audio_ordered,
                audio_trim=audio_trim,
            )
        except ValueError as error:
            return None, _not_rebuilt(error)
    if audio is not None and sequence_mastering.is_audio_active(mastering_opts):
        seam_samples, clip_spans = sequence_mastering.audio_layout_for_ordered_parts(
            ordered, audio[1], timeline=timeline, has_soundtrack=bool(soundtrack)
        )
        audio, _ = sequence_mastering.master_audio(
            audio,
            loudness_preset=mastering_opts["loudness_preset"],
            declick_seams=mastering_opts["declick_seams"],
            balance_clips=mastering_opts["balance_clips"] and not bool(soundtrack),
            seam_samples=seam_samples,
            clip_spans=clip_spans,
        )
    from . import timeline as rules
    has_grades = timeline is not None and rules.has_active_color_grades(timeline)
    window_scenes = (
        sequence_mastering.window_scenes_for_ordered_parts(video_ordered, timeline=timeline)
        if (sequence_mastering.is_video_active(mastering_opts) or has_grades)
        else None
    )
    from . import export_seams
    seam_boundaries = export_seams.boundaries_from_ordered_parts(
        ordered,
        timeline=timeline,
        transitions=ordered_transitions if any(item is not None for item in ordered_transitions) else None,
    )
    return {"folder": folder, "name": name, "manifest": manifest, "segments": copy.deepcopy(segments),
            "segment_indices": [seg["index"] for seg in segments] if has_range else None,
            "bridges": [copy.deepcopy(entry) for entry in [*spliced, *replaced]], "sources": sources,
            "fingerprint": fingerprint, "master_fingerprint": master_fingerprint,
            "build_fingerprint": sequence_mastering.cache_tag(fingerprint, mastering_opts, timeline=timeline),
            "mastering": mastering_opts, "window_scenes": window_scenes,
            "has_soundtrack": bool(soundtrack), "ordered": copy.deepcopy(ordered), "timeline": timeline,
            "blend_seams": blend_seams, "preset": preset, "has_active_seams": has_active_seams,
            "has_active_transitions": has_active_transitions, "cut_transitions": ct_fp,
            "color_grade_hash": cg_fp,
            "loop_trim": bool(loop_trim), "delivery": spec,
            "active_bridges": active_bridge_ids,
            "windows": _video_windows(folder, video_ordered),
            "window_crop_x": _window_crop_x(video_ordered, timeline),
            "output_trim": video_output_trim,
            "clock_origin": video_clock_origin,
            "seam_boundaries": seam_boundaries,
            "seams": raw_seams if blend_seams else None,
            "transitions": raw_transitions if has_active_transitions else None,
            "audio": audio, "_generated_audio": gen_audio, "_slot_audios": slot_audios,
            "_deferred_audio": deferred_audio, "_loudness_report": loudness_report,
            "crf": crf, "heard": audio_tracks.named(soundtrack) if soundtrack else ""}, ""


def _kept_manifest_videos(manifest):
    """Return the set of video filenames currently referenced by manifest records."""
    kept = set()
    for record in (manifest or {}).values():
        if isinstance(record, dict) and isinstance(record.get("file"), str) and record["file"]:
            kept.add(record["file"])
    return kept


def _kept_manifest_stems(manifest):
    """Return the set of stem filenames currently referenced by manifest video records."""
    kept = set()
    for record in (manifest or {}).values():
        if isinstance(record, dict):
            for item in record.get("stems") or ():
                if isinstance(item, dict) and item.get("file"):
                    kept.add(item["file"])
    return kept


def _kept_manifest_subtitles(manifest):
    """Return the set of paired subtitle sidecar filenames referenced by manifest video records."""
    kept = set()
    for record in (manifest or {}).values():
        if isinstance(record, dict):
            for item in record.get("subtitles") or ():
                if isinstance(item, dict) and item.get("file"):
                    kept.add(item["file"])
    return kept


def _prune_video_stem_files(folder, name, keep_files=()):
    """Remove superseded `{name}_{fp8}_stem_*.wav`/`.flac` files not in `keep_files`."""
    pattern = re.compile(rf"^{re.escape(name)}_[0-9a-f]{{8}}_stem_")
    keep = set(keep_files)
    try:
        entries = os.listdir(folder)
    except OSError:
        return
    for file in entries:
        if file not in keep and file.endswith((".wav", ".flac")) and pattern.match(file):
            try:
                os.remove(os.path.join(folder, file))
            except OSError:
                pass


def _prune_video_subtitle_files(folder, name, keep_files=()):
    """Remove superseded paired `{name}_{fp8}.srt`/`.vtt` files not in `keep_files`."""
    pattern = re.compile(rf"^{re.escape(name)}_[0-9a-f]{{8}}\.(?:srt|vtt)$")
    keep = set(keep_files)
    try:
        entries = os.listdir(folder)
    except OSError:
        return
    for file in entries:
        if file not in keep and pattern.match(file):
            try:
                os.remove(os.path.join(folder, file))
            except OSError:
                pass


def _prune_video_files(folder, name, suffix, keep_file=None, keep_files=()):
    """Remove superseded `{name}{suffix}` and dated `{name}{stem}_*.mp4` files except kept files."""
    stem = f"{name}{suffix.removesuffix('.mp4')}"
    keep = set(keep_files)
    if keep_file:
        keep.add(keep_file)
    try:
        entries = os.listdir(folder)
    except OSError:
        return
    for file in entries:
        if file not in keep and (file == f"{stem}.mp4" or (file.startswith(f"{stem}_") and file.endswith(".mp4"))):
            try:
                os.remove(os.path.join(folder, file))
            except OSError:
                pass


def _remove_unreferenced_sidecars(folder, stems, kept_stems, subtitles_out, kept_subtitles):
    for s in stems:
        if isinstance(s, dict) and s.get("file") and s["file"] not in kept_stems:
            try:
                os.remove(os.path.join(folder, s["file"]))
            except OSError:
                pass
    for s in subtitles_out:
        if isinstance(s, dict) and s.get("file") and s["file"] not in kept_subtitles:
            try:
                os.remove(os.path.join(folder, s["file"]))
            except OSError:
                pass


def _finish_full_video(plan):
    check_cancel = plan.get("check_cancel")
    if check_cancel is not None:
        check_cancel()
    folder, name = plan["folder"], plan["name"]
    kind = plan.get("kind", "full")
    spec = plan.get("delivery") or media.resolve_delivery_spec(None, default_crf=plan["crf"], check_available=False)
    dkey = media.delivery_fingerprint_key(spec)
    key, base_suffix = VIDEO_KINDS[kind]
    ext = spec.get("extension", ".mp4")
    unique_filename = bool(plan.get("unique_filename", False))
    if kind == "delivery":
        profile_tag = spec.get("profile") or spec.get("video_codec", "custom").lower().replace(" ", "_")
        suffix = f"_{profile_tag}_{plan['fingerprint'][:8]}{ext}"
    elif unique_filename:
        suffix = f"{base_suffix.removesuffix(ext)}_{plan['fingerprint'][:8]}{ext}"
    else:
        suffix = base_suffix
    loop_trim = bool(plan.get("loop_trim", False))
    from . import sequence_mastering
    mastering_opts = sequence_mastering.normalize_options(plan.get("mastering"))
    audio = plan["audio"]
    gen_audio = plan.get("_generated_audio")
    slot_audios = plan.get("_slot_audios") or {}
    loudness_report = dict(plan.get("_loudness_report") or {})
    deferred = plan.get("_deferred_audio")
    if audio is None and deferred is not None:
        soundtrack, parts_for_soundtrack, ordered = deferred[:3]
        deferred_manifest = deferred[3] if len(deferred) > 3 else plan.get("manifest")
        deferred_timeline = deferred[4] if len(deferred) > 4 else None
        deferred_movie_offset = deferred[5] if len(deferred) > 5 else 0
        deferred_clip_spans = deferred[6] if len(deferred) > 6 else None
        deferred_audio_ordered = deferred[7] if len(deferred) > 7 else None
        deferred_audio_trim = deferred[8] if len(deferred) > 8 else None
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
                movie_offset=deferred_movie_offset,
                loudness_report=loudness_report,
                clip_spans=deferred_clip_spans,
                audio_ordered=deferred_audio_ordered,
                audio_trim=deferred_audio_trim,
            )
        except ValueError as error:
            return _not_rebuilt(error)
        if audio is not None and sequence_mastering.is_audio_active(mastering_opts):
            seam_samples, clip_spans = sequence_mastering.audio_layout_for_ordered_parts(
                ordered, audio[1], timeline=deferred_timeline, has_soundtrack=bool(soundtrack)
            )
            audio, _ = sequence_mastering.master_audio(
                audio,
                loudness_preset=mastering_opts["loudness_preset"],
                declick_seams=mastering_opts["declick_seams"],
                balance_clips=mastering_opts["balance_clips"] and not bool(soundtrack),
                seam_samples=seam_samples,
                clip_spans=clip_spans,
            )
    from . import subtitles as _subtitles
    caption_renderer = (
        _subtitles.make_burn_in_renderer(
            plan.get("timeline"),
            spec,
            active_bridges=plan.get("active_bridges"),
        )
        if spec.get("burn_in_captions") else None
    )
    check_cancel = plan.get("check_cancel")
    if check_cancel is not None:
        check_cancel()
    stems = []
    if spec.get("export_stems"):
        if check_cancel is not None:
            check_cancel()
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
    transitions = plan.get("transitions")
    ct_fp = plan.get("cut_transitions") or ()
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
    from . import timeline as rules
    plan_tl = plan.get("timeline")
    plan_has_grades = plan_tl is not None and rules.has_active_color_grades(plan_tl)
    if sequence_mastering.is_video_active(mastering_opts) or plan_has_grades:
        kwargs["color_match"] = mastering_opts["color_match"]
        kwargs["window_scenes"] = plan.get("window_scenes")
        if plan_tl is not None:
            plan_look = rules.timeline_look_lut(plan_tl)
            if plan_look is not None:
                kwargs["look_lut"] = plan_look
    if transitions and any(item is not None for item in transitions):
        kwargs["transitions"] = transitions
    if caption_renderer is not None:
        kwargs["caption_burn_in"] = caption_renderer
    if spec.get("target_width") and spec.get("target_height"):
        kwargs["size"] = (int(spec["target_width"]), int(spec["target_height"]))
        kwargs["framing_mode"] = spec.get("framing_mode", "center_crop")
        if plan.get("window_crop_x") is not None:
            kwargs["window_crop_x"] = plan["window_crop_x"]
    if plan.get("output_trim") is not None:
        kwargs["output_trim"] = plan["output_trim"]
    if plan.get("clock_origin") is not None:
        kwargs["clock_origin"] = plan["clock_origin"]
    if plan.get("check_cancel") is not None:
        kwargs["check_cancel"] = plan["check_cancel"]
    staged = None
    written = None
    subtitles_out = []
    discarded_written = False
    superseded_existing = None
    record = None
    pinned = None
    sidecars_handled = False
    kept_stems = set()
    kept_subtitles = set()
    pruned_superseded_master = False
    try:
        staged, note = media.build_full_video(
            os.path.join(folder, f"{name}{suffix}"),
            plan["windows"],
            audio,
            plan["crf"],
            stage_only=True,
            **kwargs,
        )
        if staged is None:
            return note
        if check_cancel is not None:
            check_cancel()
        if spec.get("export_subtitles") and plan.get("timeline") is not None:
            subtitles_out = _subtitles.export_delivery_subtitles(
                folder,
                f"{name}_{plan['fingerprint'][:8]}",
                plan["timeline"],
                spec,
                active_bridges=plan.get("active_bridges"),
            )
        if check_cancel is not None:
            check_cancel()
        pinned = _queue_pinned_files(name)
        promoted = (kind == "draft" and spec.get("is_default_mp4", True) and report.get("copy") is True
                    and not plan.get("has_active_seams") and not plan.get("has_active_transitions")
                    and plan.get("master_fingerprint") is not None)
        expected_fp = plan["master_fingerprint"] if promoted else plan["fingerprint"]
        verify_blend = True if promoted else plan.get("blend_seams", kind == "full")
        if promoted:
            target_key, target_base = VIDEO_KINDS["full"]
            target_suffix = (
                f"{target_base.removesuffix(ext)}_{expected_fp[:8]}{ext}"
                if unique_filename
                else target_base
            )
        else:
            target_key, target_suffix = key, suffix
        with sequence_lock(folder):
            if check_cancel is not None:
                check_cancel()
            latest = store.load_manifest(folder)
            restack = plan.get("restack")
            view = restack(folder, latest, plan["crf"], make=False) if restack is not None else latest
            plan_indices = plan.get("segment_indices")
            if plan_indices is not None:
                index_set = set(plan_indices)
                joined = [entry for entry in view["segments"] if entry["index"] in index_set]
            else:
                joined = [entry for entry in view["segments"] if 1 <= entry["index"] <= len(plan["segments"])]
            cg_fp = plan.get("color_grade_hash")
            if (joined != plan["segments"] or store.full_video_fingerprint(
                    folder, {**view, "segments": joined}, plan["bridges"], plan["sources"],
                    blend_seams=verify_blend, loop_trim=loop_trim, cut_transitions=ct_fp, delivery_key=dkey,
                    color_grade_hash=cg_fp) != expected_fp):
                discarded_written = True
                kept_stems = _kept_manifest_stems(latest) | pinned
                kept_subtitles = _kept_manifest_subtitles(latest) | pinned
                _remove_unreferenced_sidecars(folder, stems, kept_stems, subtitles_out, kept_subtitles)
                sidecars_handled = True
            elif (not unique_filename and kind == "draft" and store.current_full_video(
                    folder, {**view, "segments": joined}, plan["bridges"], plan["sources"],
                    key="full_video", blend_seams=True, loop_trim=loop_trim,
                    mastering=mastering_opts, cut_transitions=ct_fp, color_grade_hash=cg_fp) is not None):
                superseded_existing = latest["full_video"]["file"]
                kept_stems = _kept_manifest_stems(latest) | pinned
                kept_subtitles = _kept_manifest_subtitles(latest) | pinned
                _remove_unreferenced_sidecars(folder, stems, kept_stems, subtitles_out, kept_subtitles)
                sidecars_handled = True
            else:
                dest_path = os.path.join(folder, f"{name}{target_suffix}")
                with media.staged_replace(staged, dest_path) as (written, replace_note):
                    staged = None
                    if replace_note:
                        note = (note + " " + replace_note).strip()
                    key, suffix = target_key, target_suffix
                    record = {"file": os.path.basename(written), "sources": expected_fp}
                    if sequence_mastering.is_active(mastering_opts):
                        record["mastering"] = mastering_opts
                    if isinstance(report.get("frames"), int) and report["frames"] > 0:
                        record["output_frames"] = int(report["frames"])
                    if key == "preview_video":
                        record["boxes"] = len(plan["segments"])
                    if not spec.get("is_default_mp4", True):
                        record["delivery"] = {k: v for k, v in spec.items() if k != "is_default_mp4"}
                    if loudness_report:
                        record["loudness"] = dict(loudness_report)
                    if stems:
                        record["stems"] = [{k: v for k, v in s.items() if k != "path"} for s in stems]
                    if subtitles_out:
                        record["subtitles"] = [{k: v for k, v in s.items() if k != "path"} for s in subtitles_out]
                    latest[key] = record
                    if key == "full_video":
                        latest.pop("draft_video", None)
                    elif key == "draft_video" and isinstance(latest.get("full_video"), dict):
                        if not sequence_mastering.options_match(latest["full_video"].get("mastering"), mastering_opts):
                            latest.pop("full_video", None)
                            pruned_superseded_master = True
                    store.write_manifest(folder, latest)
                    sidecars_handled = True
                if key == "full_video":
                    plan["manifest"].pop("draft_video", None)
                elif pruned_superseded_master:
                    plan["manifest"].pop("full_video", None)
                plan["manifest"][key] = record
                kept_videos = _kept_manifest_videos(latest) | pinned
                kept_stems = _kept_manifest_stems(latest) | pinned
                kept_subtitles = _kept_manifest_subtitles(latest) | pinned
                if kind != "delivery":
                    prune_suffix = VIDEO_KINDS["full"][1] if key == "full_video" else base_suffix
                    _prune_video_files(folder, name, prune_suffix, keep_file=record["file"], keep_files=kept_videos)
                if key == "full_video":
                    _prune_video_files(folder, name, VIDEO_KINDS["draft"][1], keep_file=None, keep_files=kept_videos)
                elif pruned_superseded_master:
                    _prune_video_files(folder, name, VIDEO_KINDS["full"][1], keep_file=None, keep_files=kept_videos)
                _prune_video_stem_files(folder, name, keep_files=kept_stems)
                _prune_video_subtitle_files(folder, name, keep_files=kept_subtitles)
    finally:
        if staged and os.path.exists(staged):
            try:
                os.remove(staged)
            except OSError:
                pass
        if temporary and os.path.exists(temporary):
            try:
                os.remove(temporary)
            except OSError:
                pass
        if not sidecars_handled and (stems or subtitles_out):
            if pinned is None:
                pinned = _queue_pinned_files(name)
            try:
                with sequence_lock(folder):
                    latest_for_cleanup = store.load_manifest(folder)
                    kept_stems = _kept_manifest_stems(latest_for_cleanup) | pinned
                    kept_subtitles = _kept_manifest_subtitles(latest_for_cleanup) | pinned
                    _remove_unreferenced_sidecars(folder, stems, kept_stems, subtitles_out, kept_subtitles)
            except Exception:
                latest_for_cleanup = plan.get("manifest") or {}
                kept_stems = _kept_manifest_stems(latest_for_cleanup) | pinned
                kept_subtitles = _kept_manifest_subtitles(latest_for_cleanup) | pinned
                _remove_unreferenced_sidecars(folder, stems, kept_stems, subtitles_out, kept_subtitles)
    if superseded_existing is not None:
        return f"Full video: {os.path.join(folder, superseded_existing)}."
    if discarded_written:
        return _STALE_FULL_VIDEO
    seam_boundaries = plan.get("seam_boundaries") or []
    if seam_boundaries:
        if check_cancel is not None:
            check_cancel()
        from . import export_seams
        entries_by_box = {
            ((seg.get("timeline") or {}).get("box") or f"segment_{seg['index']}"): seg
            for seg in (plan.get("segments") or ())
            if isinstance(seg, dict) and ("index" in seg or (seg.get("timeline") or {}).get("box"))
        }
        export_seams.verify_and_save(
            folder,
            written,
            seam_boundaries,
            export_kind=key,
            entries_by_box=entries_by_box,
        )
    heard = f", with the soundtrack from {plan['heard']}" if plan["heard"] else ""
    return f"Full video: {written}{heard}." + (f" {note}" if note else "")
