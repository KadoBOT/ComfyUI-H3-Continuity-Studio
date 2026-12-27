"""H3C_SaveSegment ComfyUI node delegating patch/flatten/replacement paths to save_patch_helpers."""

import datetime
import copy
import json
import os
import shutil
import tempfile

import torch
from comfy_api.latest import io, ui

from .. import audio_tracks, bridges, latents, media, run_record, store, timing, validation
from ..interrupt import check_interrupted
from ..node_contracts import CATEGORY, SegmentType
from ..sequence_auth import authorize_sequence, sequence_owner
from .save_patch_helpers import (
    _save_audio_only_patch as _save_audio_only_patch_impl,
    save_flatten as _save_flatten,
    save_patch as _save_patch,
    save_replacement as _save_replacement,
)
from .locks import (
    UNSAVED,
    _UNCONNECTED,
    _notify,
    _plural,
    sequence_lock,
)
from .assembly import (
    _spliced_bridges,
    _write_video,
    guide_frame,
    rebuild_full_video,
)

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
    def check_lazy_status(cls, segment, latent, fps, write_full_video, crf, images=_UNCONNECTED, audio=_UNCONNECTED,
                          description="", color_space="sRGB", codec="H.264", guide_frames=_UNCONNECTED):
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
        from ..sequence_auth import authorize_sequence, sequence_owner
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
        if drift > 1e-3:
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
            if segment.regeneration:
                from .. import regeneration, timeline as rules
                recovery = segment.regeneration
                approved = regeneration.validate(folder, rules.parse(json.dumps(recovery["timeline"])),
                                                 recovery["settings"], recovery["box"], recovery["receipt"])
                archived = []
                stem = store.free_stem(folder, manifest, sequence.index)
            elif segment.box_order is not None:
                # A Timeline box replaces only its own earlier take; every other box keeps its saved segment. This
                # take is written first, under file names nothing uses, and the earlier one moves to takes/ after:
                # a program that has the earlier take open must never cost this run.
                store.align(manifest, segment.box_order)
                archived = []
                stem = store.free_stem(folder, manifest, sequence.index)
            else:
                archived = store.archive_from(folder, manifest, sequence.index, now, only=segment.preserve_following)
                stem = store.stem(sequence.index)
            context = segment.context_frames
            width, height = latents.pixel_size(video)
            entry = {
                "index": sequence.index, "stem": stem, "frames": frames,
                "context_frames": context, "carried_audio": segment.carried_ticks > 0,
                "latent_width": width, "latent_height": height, "video": None, "audio_sample_rate": sample_rate,
                "description": description or segment.description or "", "created": now.isoformat(timespec="seconds"),
            }
            if segment.carried_audio_start:
                entry['audio_pin'] = {'start_tick': segment.carried_audio_start, 'ticks': segment.carried_ticks}
            if getattr(segment, "audio_continuation", "freeze") != "freeze" and segment.carried_ticks > 0:
                entry['audio_continuation'] = segment.audio_continuation
            if segment.carried_video is not None and (sequence.base or {}).get("created"):
                # the render this box continued, for takes and lineage
                entry["carried_from"] = sequence.base["created"]
            if segment.timeline:
                entry["timeline"] = {key: value for key, value in segment.timeline.items() if key not in UNSAVED}
            # A box that drops generated frames plays only its first `played` new frames; its latent keeps them all.
            played = (segment.timeline or {}).get("played")
            if played is not None:
                entry["played"] = played
            try:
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
                    from .. import color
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
                    manifest = regeneration.commit(folder, entry, segment.regeneration, now)
                    archived = [sequence.index, *(item["number"] for item in approved["affected"])]
            except Exception:
                if segment.regeneration or segment.box_order is not None:
                    # This stem was free before the save; only this failed attempt's files can use it.
                    for file in store._stem_files(folder, stem):
                        try:
                            os.remove(os.path.join(folder, file))
                        except OSError:
                            pass  # the save's own error is the one to report
                raise
            if not segment.regeneration:
                if segment.box_order is not None:
                    waiting = []
                    archived = store.archive_box(folder, manifest, (segment.timeline or {}).get("box"), now,
                                                 waiting=waiting)
                    if waiting:
                        notes.append("Its earlier take is open in another program; it moves to takes/ once that "
                                     "program closes it.")
                for key in ("full_video", "draft_video", "preview_video", "partial_video"):
                    manifest.pop(key, None)
                manifest["segments"].append(entry)
                manifest["segments"].sort(key=lambda e: e["index"])
            # The Timeline lists its bridges in `splice`; a Timeline record without it lists none.
            keys = (segment.timeline or {}).get("splice", {})
            if segment.timeline and not segment.regeneration:
                bridges.keep(folder, manifest, keys, now)
            if not segment.regeneration:
                store.write_manifest(folder, manifest)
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
        from ..sequence_auth import authorize_sequence, sequence_owner
        keys = record.get("splice", {})
        with sequence_lock(sequence.folder):
            authorize_sequence(sequence.name, sequence_owner(cls), "save_segment")
            now = datetime.datetime.now()
            folder = sequence.folder
            os.makedirs(folder, exist_ok=True)
            manifest = store.load_manifest(folder)
            for key in ("full_video", "draft_video", "preview_video", "partial_video"):
                manifest.pop(key, None)
            store.align(manifest, segment.box_order)
            earlier = bridges.saved(manifest, record["bridge"])
            if earlier is not None:
                bridges.archive(folder, manifest, earlier, now)
            width, height = latents.pixel_size(video)
            entry = {
                "box": record["bridge"], "stem": bridges.stem(record["bridge"]), "frames": frames,
                "context_frames": segment.context_frames, "carried_audio": segment.carried_ticks > 0,
                "latent_width": width, "latent_height": height, "video": None, "audio_sample_rate": sample_rate,
                "description": description or segment.description or "", "created": now.isoformat(timespec="seconds"),
                "timeline": {key: value for key, value in record.items() if key not in UNSAVED}, "played": record["played"],
            }
            trim_start = int(record.get("trim_start_frames") or 0)
            if trim_start > 0:
                entry["trim_start_frames"] = trim_start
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
            manifest.setdefault("bridges", []).append(entry)
            bridges.keep(folder, manifest, keys, now)
            store.write_manifest(folder, manifest)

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
        from .. import layers
        sequence, record = segment.sequence, segment.timeline
        from ..sequence_auth import authorize_sequence, sequence_owner
        keys = record.get("splice", {})
        with sequence_lock(sequence.folder):
            authorize_sequence(sequence.name, sequence_owner(cls), "save_segment")
            now = datetime.datetime.now()
            folder = sequence.folder
            os.makedirs(folder, exist_ok=True)
            manifest = store.load_manifest(folder)
            for key in ("full_video", "draft_video", "preview_video", "partial_video"):
                manifest.pop(key, None)
            store.align(manifest, segment.box_order)
            earlier = layers.saved(manifest, record["layer"])
            if earlier is not None:
                layers.archive(folder, manifest, earlier, now)
            width, height = latents.pixel_size(video)
            entry = {
                "layer": record["layer"], "box": record["box"], "stem": layers.stem(record["layer"]), "frames": frames,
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
                from .. import color
                if (abs(float(fps) - 24.0) <= 1e-3 and images.shape[0] >= entry["frames"]
                        and images.shape[1] == height and images.shape[2] == width
                        and color_space not in color.HDR_SPACES):
                    store.save_memory_frames(folder, entry, images)
            store.save_segment(folder, entry, video, audio_latent, waveform)
            manifest.setdefault("layers", []).append(entry)
            layers.keep(folder, manifest, set(record.get("layer_ids", [record["layer"]])), now)
            store.write_manifest(folder, manifest)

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
    def save_patch(cls, *args, **kwargs):
        return _save_patch(cls, *args, **kwargs)

    @classmethod
    def _save_audio_only_patch(cls, *args, **kwargs):
        return _save_audio_only_patch_impl(cls, *args, **kwargs)

    @classmethod
    def save_flatten(cls, *args, **kwargs):
        return _save_flatten(cls, *args, **kwargs)

    @classmethod
    def save_replacement(cls, *args, **kwargs):
        return _save_replacement(cls, *args, **kwargs)
