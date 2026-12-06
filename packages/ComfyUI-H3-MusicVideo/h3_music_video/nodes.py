"""Tier-0 ComfyUI V3 nodes for ComfyUI-H3-MusicVideo (`H3MV_*`)."""

import json
import math
import os

from comfy_api.latest import io

from . import pose as pose_engine, stems as stem_engine

CATEGORY = "H3 Music Video"
FPS = 24.0
GRID = 17


def snap_h3_frames(frames: float, fresh: bool) -> int:
    """Nearest valid H3 box length: `17k + 5` for fresh/cut boxes, `17k` for continuations (k >= 1)."""
    offset = 5 if fresh else 0
    return GRID * max(1, round((frames - offset) / GRID)) + offset


def build_beat_grid(
    bpm: float,
    duration_seconds: float,
    beats_per_bar: int = 4,
    bars_per_clip: int = 2,
    offset_seconds: float = 0.0,
    cut_every_clips: int = 2,
) -> dict:
    """Build a 24 fps H3 musical grid (`17k+5` cuts / `17k` continuations) snapped near bar boundaries."""
    if bpm <= 0 or not math.isfinite(bpm):
        raise ValueError("H3MV Beat Grid: bpm must be a positive number")
    if duration_seconds <= 0 or not math.isfinite(duration_seconds):
        raise ValueError("H3MV Beat Grid: duration_seconds must be a positive number")
    beats_per_bar = max(1, int(beats_per_bar))
    bars_per_clip = max(1, int(bars_per_clip))
    cut_every_clips = max(1, int(cut_every_clips))

    seconds_per_beat = 60.0 / bpm
    seconds_per_bar = seconds_per_beat * beats_per_bar
    total_frames = max(22, round(duration_seconds * FPS))

    beats = []
    t = max(0.0, float(offset_seconds))
    beat_index = 0
    while t <= duration_seconds + 1e-6:
        beats.append({
            "beat": beat_index + 1,
            "bar": (beat_index // beats_per_bar) + 1,
            "beat_in_bar": (beat_index % beats_per_bar) + 1,
            "seconds": round(t, 4),
            "frame": round(t * FPS),
        })
        beat_index += 1
        t = offset_seconds + beat_index * seconds_per_beat

    clips = []
    cursor = 0
    clip_idx = 0
    target_clip_frames = seconds_per_bar * bars_per_clip * FPS
    while cursor < total_frames:
        fresh = clip_idx == 0 or (clip_idx % cut_every_clips == 0)
        remaining = total_frames - cursor
        desired = min(target_clip_frames, remaining)
        frames = snap_h3_frames(desired, fresh)
        if cursor + frames > total_frames and remaining >= (22 if fresh else 17):
            # Pull down to the largest grid length that fits before song end.
            offset = 5 if fresh else 0
            k = max(1, (remaining - offset) // GRID)
            frames = GRID * k + offset
        clips.append({
            "id": f"b{clip_idx + 1:03d}",
            "start_frame": cursor,
            "frames": frames,
            "cut": fresh,
            "start_seconds": round(cursor / FPS, 4),
            "duration_seconds": round(frames / FPS, 4),
        })
        cursor += frames
        clip_idx += 1

    return {
        "fps": FPS,
        "bpm": bpm,
        "beats_per_bar": beats_per_bar,
        "bars_per_clip": bars_per_clip,
        "offset_seconds": offset_seconds,
        "duration_seconds": duration_seconds,
        "total_frames": cursor,
        "beats": beats,
        "clips": clips,
    }


class H3MV_BeatGrid(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_BeatGrid",
            display_name="H3MV Beat Grid",
            category=CATEGORY,
            description="Computes a 24 fps H3 musical beat/bar grid aligned to 17k+5 cut and 17k continuation lengths.",
            inputs=[
                io.Float.Input("bpm", default=120.0, min=20.0, max=300.0, step=0.1),
                io.Float.Input("duration_seconds", default=30.0, min=1.0, max=1200.0, step=0.1),
                io.Int.Input("beats_per_bar", default=4, min=1, max=16),
                io.Int.Input("bars_per_clip", default=2, min=1, max=16),
                io.Float.Input("offset_seconds", default=0.0, min=0.0, max=60.0, step=0.01),
                io.Int.Input("cut_every_clips", default=2, min=1, max=32),
            ],
            outputs=[
                io.String.Output(display_name="beat_grid_json"),
                io.String.Output(display_name="summary"),
            ],
        )

    @classmethod
    def execute(
        cls,
        bpm: float,
        duration_seconds: float,
        beats_per_bar: int = 4,
        bars_per_clip: int = 2,
        offset_seconds: float = 0.0,
        cut_every_clips: int = 2,
    ) -> io.NodeOutput:
        grid = build_beat_grid(
            bpm=bpm,
            duration_seconds=duration_seconds,
            beats_per_bar=beats_per_bar,
            bars_per_clip=bars_per_clip,
            offset_seconds=offset_seconds,
            cut_every_clips=cut_every_clips,
        )
        summary = (
            f"{bpm:.1f} BPM · {len(grid['beats'])} beats · {len(grid['clips'])} H3 clips "
            f"({grid['total_frames']} frames / {grid['total_frames'] / FPS:.2f} s @ 24 fps)"
        )
        return io.NodeOutput(json.dumps(grid, indent=2), summary)


class H3MV_LyricsTag(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_LyricsTag",
            display_name="H3MV Lyrics Tag",
            category=CATEGORY,
            description="Wraps artist lyrics in <|lyrics_start|>...<|lyrics_end|> for on-screen singing shots, or omits them on rear/instrumental shots.",
            inputs=[
                io.String.Input("prompt", default="", multiline=True),
                io.String.Input("lyrics", default="", multiline=True),
                io.Boolean.Input("vocals_on_screen", default=True),
            ],
            outputs=[
                io.String.Output(display_name="prompt"),
            ],
        )

    @classmethod
    def execute(cls, prompt: str = "", lyrics: str = "", vocals_on_screen: bool = True) -> io.NodeOutput:
        base = (prompt or "").strip()
        words = " ".join((lyrics or "").split())
        if not vocals_on_screen or not words:
            return io.NodeOutput(base)
        tagged = f"<|lyrics_start|>{words}<|lyrics_end|>"
        if tagged in base:
            return io.NodeOutput(base)
        return io.NodeOutput(f"{base} {tagged}".strip() if base else tagged)


class H3MV_AudioStemAnalyzer(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_AudioStemAnalyzer",
            display_name="H3MV Audio Stem Analyzer",
            category=CATEGORY,
            description="Separates song audio into vocals, drums, bass, and other stems with BPM/beat analysis and mv_cache/stems disk caching.",
            inputs=[
                io.Audio.Input("audio"),
                io.Combo.Input("backend", options=["auto", "spectral", "demucs"], default="auto"),
                io.String.Input("sequence_name", default="default",
                                tooltip="Sequence folder under output/h3_sequences/<name>/mv_cache/stems/ for caching stems."),
            ],
            outputs=[
                io.Audio.Output(display_name="vocals"),
                io.Audio.Output(display_name="drums"),
                io.Audio.Output(display_name="bass"),
                io.Audio.Output(display_name="other"),
                io.Float.Output(display_name="bpm"),
                io.String.Output(display_name="analysis_json"),
            ],
        )

    @classmethod
    def execute(cls, audio: dict, backend: str = "auto", sequence_name: str = "default") -> io.NodeOutput:
        result = stem_engine.separate_stems(
            audio,
            backend=backend,
            cache_dir=stem_engine.default_cache_dir(sequence_name),
        )
        meta = {
            "bpm": result["bpm"],
            "beats": result["beats"],
            "backend": result["backend"],
            "cached": result["cached"],
            "digest": result["digest"],
        }
        return io.NodeOutput(
            result["vocals"],
            result["drums"],
            result["bass"],
            result["other"],
            float(result["bpm"]),
            json.dumps(meta, indent=2),
        )


class H3MV_StereoStemPacker(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_StereoStemPacker",
            display_name="H3MV Stereo Stem Packer",
            category=CATEGORY,
            description="Packs CH-L = gated/AGC vocals and CH-R = weighted rhythm (drums+bass+other) for H3C_Timeline pin_target_audio=True.",
            inputs=[
                io.Audio.Input("vocals"),
                io.Audio.Input("drums"),
                io.Audio.Input("bass"),
                io.Audio.Input("other"),
                io.Float.Input("vocal_gate_db", default=-38.0, min=-90.0, max=-6.0, step=1.0),
                io.Boolean.Input("vocal_agc", default=True),
                io.Float.Input("drums_weight", default=0.7, min=0.0, max=2.0, step=0.05),
                io.Float.Input("bass_weight", default=0.7, min=0.0, max=2.0, step=0.05),
                io.Float.Input("other_weight", default=0.3, min=0.0, max=2.0, step=0.05),
                io.Float.Input("dither_amp", default=0.0001, min=0.0, max=0.01, step=0.0001),
            ],
            outputs=[
                io.Audio.Output(display_name="stereo_stem_audio"),
                io.String.Output(display_name="info"),
            ],
        )

    @classmethod
    def execute(
        cls,
        vocals: dict,
        drums: dict,
        bass: dict,
        other: dict,
        vocal_gate_db: float = -38.0,
        vocal_agc: bool = True,
        drums_weight: float = 0.7,
        bass_weight: float = 0.7,
        other_weight: float = 0.3,
        dither_amp: float = 0.0001,
    ) -> io.NodeOutput:
        packed, stats = stem_engine.pack_stereo_stems(
            vocals, drums, bass, other,
            vocal_gate_db=vocal_gate_db,
            vocal_agc=vocal_agc,
            drums_weight=drums_weight,
            bass_weight=bass_weight,
            other_weight=other_weight,
            dither_amp=dither_amp,
        )
        return io.NodeOutput(packed, json.dumps(stats, indent=2))


class H3MV_FPSNormalize24(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_FPSNormalize24",
            display_name="H3MV FPS Normalize 24fps",
            category=CATEGORY,
            description="Smoothly converts external video renders (e.g. 16 fps Wan-Animate / VACE) to 24 fps CFR with 32px-aligned sizing before H3 Timeline ingest.",
            inputs=[
                io.Image.Input("images"),
                io.Float.Input("src_fps", default=16.0, min=1.0, max=240.0, step=0.1),
                io.Combo.Input("mode", options=["blend", "nearest"], default="blend"),
                io.Boolean.Input("align_32px", default=True),
            ],
            outputs=[
                io.Image.Output(display_name="images_24fps"),
                io.String.Output(display_name="info"),
            ],
        )

    @classmethod
    def execute(cls, images, src_fps: float = 16.0, mode: str = "blend", align_32px: bool = True) -> io.NodeOutput:
        out, info = pose_engine.normalize_fps_to_24(images, src_fps=src_fps, mode=mode, align_32px=align_32px)
        return io.NodeOutput(out, json.dumps(info, indent=2))


class H3MV_DWPoseExtractor(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_DWPoseExtractor",
            display_name="H3MV DWPose Extractor",
            category=CATEGORY,
            description="Extracts a 24 fps dance/body skeleton sequence and 17-frame-aligned pose keyframes for H3 AddGuide or Wan-Animate/VACE.",
            inputs=[
                io.Image.Input("images"),
                io.Float.Input("src_fps", default=24.0, min=1.0, max=240.0, step=0.1),
                io.Boolean.Input("normalize_to_24fps", default=True),
                io.Int.Input("keyframe_step", default=17, min=1, max=90),
                io.Combo.Input("backend", options=["auto", "dwpose", "kinematic_fallback"], default="auto"),
                io.String.Input("sequence_name", default="default"),
            ],
            outputs=[
                io.Image.Output(display_name="pose_images"),
                io.Image.Output(display_name="keyframe_poses"),
                io.String.Output(display_name="keyframe_indices_json"),
                io.String.Output(display_name="pose_metadata_json"),
            ],
        )

    @classmethod
    def execute(
        cls,
        images,
        src_fps: float = 24.0,
        normalize_to_24fps: bool = True,
        keyframe_step: int = 17,
        backend: str = "auto",
        sequence_name: str = "default",
    ) -> io.NodeOutput:
        res = pose_engine.extract_pose_sequence(
            images,
            src_fps=src_fps,
            normalize_to_24fps=normalize_to_24fps,
            keyframe_step=keyframe_step,
            backend=backend,
            cache_dir=pose_engine.pose_cache_dir(sequence_name),
        )
        return io.NodeOutput(
            res["pose_images"],
            res["keyframe_poses"],
            json.dumps(res["keyframe_indices"]),
            json.dumps(res["metadata"], indent=2),
        )


class H3MV_PoseGuideExport(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_PoseGuideExport",
            display_name="H3MV Pose Guide Export",
            category=CATEGORY,
            description="Exports 17-frame-aligned pose keyframes into output/h3_previews for H3C_Timeline AddGuide / First / Last wiring.",
            inputs=[
                io.Image.Input("keyframe_poses"),
                io.String.Input("keyframe_indices_json", default="[0]"),
                io.String.Input("box_id", default="b001"),
            ],
            outputs=[
                io.String.Output(display_name="guide_manifest_json"),
                io.Image.Output(display_name="first_frame"),
                io.Image.Output(display_name="last_frame"),
            ],
        )

    @classmethod
    def execute(cls, keyframe_poses, keyframe_indices_json: str = "[0]", box_id: str = "b001") -> io.NodeOutput:
        indices = json.loads(keyframe_indices_json or "[0]")
        manifest = pose_engine.export_pose_guides(keyframe_poses, indices, box_id=box_id)
        return io.NodeOutput(json.dumps(manifest, indent=2), keyframe_poses[:1], keyframe_poses[-1:])


class H3MV_PoseClipIngest(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_PoseClipIngest",
            display_name="H3MV Pose Clip Ingest (imported-videos-1)",
            category=CATEGORY,
            description="Normalizes a Wan-Animate/VACE rendered dance clip to 24 fps CFR and ingests it into an H3 Timeline sequence via imported-videos-1.",
            inputs=[
                io.Image.Input("images"),
                io.String.Input("sequence_name", default="music_video_starter"),
                io.String.Input("box_id", default="b_pose_001"),
                io.Float.Input("src_fps", default=16.0, min=1.0, max=240.0, step=0.1),
                io.Combo.Input("vfi_mode", options=["blend", "nearest"], default="blend"),
                io.String.Input("clip_name", default="pose_dance"),
                io.Boolean.Input("has_native_scene_root", default=True),
            ],
            outputs=[
                io.String.Output(display_name="timeline_box_json"),
                io.String.Output(display_name="info"),
            ],
        )

    @classmethod
    def execute(
        cls,
        images,
        sequence_name: str = "music_video_starter",
        box_id: str = "b_pose_001",
        src_fps: float = 16.0,
        vfi_mode: str = "blend",
        clip_name: str = "pose_dance",
        has_native_scene_root: bool = True,
    ) -> io.NodeOutput:
        import folder_paths
        seq_folder = os.path.join(folder_paths.get_output_directory(), "h3_sequences", pose_engine._safe_name(sequence_name))
        res = pose_engine.ingest_pose_rendered_clip(
            seq_folder,
            images,
            box_id=box_id,
            clip_name=clip_name,
            src_fps=src_fps,
            vfi_mode=vfi_mode,
            has_native_scene_root=has_native_scene_root,
        )
        return io.NodeOutput(
            json.dumps(res["timeline_box"], indent=2),
            json.dumps({"normalization": res["normalization"], "advisory": res["advisory"]}, indent=2),
        )
