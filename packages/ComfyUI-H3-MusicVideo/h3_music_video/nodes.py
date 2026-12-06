"""Tier-0 ComfyUI V3 nodes for ComfyUI-H3-MusicVideo (`H3MV_*`)."""

import json
import math
import os

from comfy_api.latest import io

from . import (
    bvh as bvh_engine,
    face as face_engine,
    face_author as face_author_engine,
    master as master_engine,
    pose as pose_engine,
    previz3d as previz3d_engine,
    stems as stem_engine,
)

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
                io.Combo.Input("backend", options=["auto", "dwpose_onnx", "dwpose", "kinematic_fallback"], default="auto"),
                io.String.Input("sequence_name", default="default"),
                io.Boolean.Input("draw_hands", default=True, tooltip="Include 21-keypoint hand/finger bones on the skeleton reference."),
                io.Boolean.Input("draw_face", default=False, tooltip="Keep False when pairing with H3MV_FaceLandmarkOverlay (@video2) so body skeleton never competes with 478-pt face mesh."),
                io.Int.Input("max_persons", default=1, min=1, max=4, tooltip="Track only the primary foreground performer (1) or up to 4 dancers."),
                io.Combo.Input("render_style", options=["skeleton", "mannequin"], default="skeleton", tooltip="Output @video1 as Colored Skeleton Lines or lifted Colored 3D Mannequins."),
                io.Combo.Input("color_mode", options=["openpose", "performer_colors"], default="openpose", tooltip="Use classic OpenPose limb colors or solid performer identity colors (Cyan/Magenta/Yellow/Lime)."),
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
        draw_hands: bool = True,
        draw_face: bool = False,
        max_persons: int = 1,
        render_style: str = "skeleton",
        color_mode: str = "openpose",
    ) -> io.NodeOutput:
        res = pose_engine.extract_pose_sequence(
            images,
            src_fps=src_fps,
            normalize_to_24fps=normalize_to_24fps,
            keyframe_step=keyframe_step,
            backend=backend,
            cache_dir=pose_engine.pose_cache_dir(sequence_name),
            draw_hands=draw_hands,
            draw_face=draw_face,
            max_persons=max_persons,
            render_style=render_style,
            color_mode=color_mode,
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


class H3MV_FaceLandmarkOverlay(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_FaceLandmarkOverlay",
            display_name="H3MV Face Landmark Overlay (QC)",
            category=CATEGORY,
            description="Extracts dense color-coded facial landmarks (brows, eyes, irises, nose, lips, jaw) and optional side-by-side artist-to-character alignment QC.",
            inputs=[
                io.Image.Input("target_images"),
                io.Image.Input("driving_images", optional=True),
                io.Float.Input("driving_fps", default=16.0, min=1.0, max=240.0, step=0.1),
                io.Combo.Input("backend", options=["auto", "mediapipe", "analytic_fallback"], default="auto"),
                io.Float.Input("overlay_alpha", default=0.85, min=0.0, max=1.0, step=0.05),
                io.Boolean.Input("dark_bg", default=False),
                io.String.Input("sequence_name", default="default"),
            ],
            outputs=[
                io.Image.Output(display_name="overlay_images"),
                io.Image.Output(display_name="side_by_side_qc"),
                io.String.Output(display_name="alignment_json"),
            ],
        )

    @classmethod
    def execute(
        cls,
        target_images,
        driving_images=None,
        driving_fps: float = 16.0,
        backend: str = "auto",
        overlay_alpha: float = 0.85,
        dark_bg: bool = False,
        sequence_name: str = "default",
    ) -> io.NodeOutput:
        if driving_images is not None:
            qc = face_engine.build_side_by_side_qc(
                driving_images,
                target_images,
                driving_fps=driving_fps,
                backend=backend,
                overlay_alpha=overlay_alpha,
            )
            return io.NodeOutput(
                qc["overlay_images"],
                qc["side_by_side_qc"],
                json.dumps(qc["alignment"], indent=2),
            )
        frames_in = target_images
        if abs(float(driving_fps) - face_engine.FPS) > 1e-3:
            frames_in, _ = pose_engine.normalize_fps_to_24(target_images, src_fps=driving_fps, mode="blend", align_32px=True)
        res = face_engine.extract_face_landmarks(
            frames_in,
            backend=backend,
            overlay_alpha=overlay_alpha,
            dark_bg=dark_bg,
            cache_dir=face_engine.face_cache_dir(sequence_name),
        )
        return io.NodeOutput(
            res["overlay_images"],
            res["overlay_images"],
            json.dumps({"metadata": res["metadata"], "frame_count": len(res["frames"]), "expression_hint": res.get("expression_hint", "")}, indent=2),
        )


class H3MV_FacePerformancePass(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_FacePerformancePass",
            display_name="H3MV Face Performance Pass",
            category=CATEGORY,
            description="Video-driven facial expression & gaze re-enactment (LivePortrait / Wan-Animate crop / feathered warper) composited back onto H3 frames before grading.",
            inputs=[
                io.Image.Input("target_images"),
                io.Image.Input("driving_images"),
                io.Float.Input("driving_fps", default=16.0, min=1.0, max=240.0, step=0.1),
                io.Combo.Input("backend", options=["auto", "mediapipe_ref", "liveportrait", "wan_animate_crop", "warper_fallback"], default="auto"),
                io.Boolean.Input("vocals_on_screen", default=True),
                io.Boolean.Input("only_when_vocals_on_screen", default=True),
                io.Float.Input("expression_scale", default=1.0, min=0.0, max=2.0, step=0.05),
                io.Int.Input("feather_px", default=12, min=2, max=64),
            ],
            outputs=[
                io.Image.Output(display_name="composited_images"),
                io.Mask.Output(display_name="face_mask"),
                io.String.Output(display_name="performance_json"),
            ],
        )

    @classmethod
    def execute(
        cls,
        target_images,
        driving_images,
        driving_fps: float = 16.0,
        backend: str = "auto",
        vocals_on_screen: bool = True,
        only_when_vocals_on_screen: bool = True,
        expression_scale: float = 1.0,
        feather_px: int = 12,
    ) -> io.NodeOutput:
        res = face_engine.run_face_performance_pass(
            target_images,
            driving_images,
            driving_fps=driving_fps,
            backend=backend,
            vocals_on_screen=vocals_on_screen,
            only_when_vocals_on_screen=only_when_vocals_on_screen,
            expression_scale=expression_scale,
            feather_px=feather_px,
        )
        return io.NodeOutput(
            res["composited_images"],
            res["face_mask"],
            json.dumps(res["metadata"], indent=2),
        )


class H3MV_VocalLipSyncPass(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_VocalLipSyncPass",
            display_name="H3MV Vocal Lip-Sync Pass",
            category=CATEGORY,
            description="Audio-driven vocal lip-sync fallback (LatentSync / feathered envelope) driven directly by H3MV_AudioStemAnalyzer's isolated vocal stem.",
            inputs=[
                io.Image.Input("target_images"),
                io.Audio.Input("vocal_audio"),
                io.Boolean.Input("vocals_on_screen", default=True),
                io.Boolean.Input("only_when_vocals_on_screen", default=True),
                io.Float.Input("silence_gate_db", default=-36.0, min=-90.0, max=-6.0, step=1.0),
                io.Float.Input("lip_strength", default=1.0, min=0.0, max=2.0, step=0.05),
                io.Int.Input("feather_px", default=10, min=2, max=48),
                io.Combo.Input("backend", options=["auto", "latentsync", "audio_envelope_fallback"], default="auto"),
            ],
            outputs=[
                io.Image.Output(display_name="lipsync_images"),
                io.String.Output(display_name="lip_curve_json"),
            ],
        )

    @classmethod
    def execute(
        cls,
        target_images,
        vocal_audio: dict,
        vocals_on_screen: bool = True,
        only_when_vocals_on_screen: bool = True,
        silence_gate_db: float = -36.0,
        lip_strength: float = 1.0,
        feather_px: int = 10,
        backend: str = "auto",
    ) -> io.NodeOutput:
        res = face_engine.run_vocal_lipsync_pass(
            target_images,
            vocal_audio,
            vocals_on_screen=vocals_on_screen,
            only_when_vocals_on_screen=only_when_vocals_on_screen,
            silence_gate_db=silence_gate_db,
            lip_strength=lip_strength,
            feather_px=feather_px,
            backend=backend,
        )
        return io.NodeOutput(
            res["lipsync_images"],
            json.dumps(res["metadata"], indent=2),
        )


class H3MV_BeatMultiAngleCutter(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_BeatMultiAngleCutter",
            display_name="H3MV Beat-Synced Multi-Angle Cutter",
            category=CATEGORY,
            description="Generates a schema-valid H3 video-layers-1 switch plan cutting 2–4 performance layers onto bar/beat boundaries with 0–6f crossfades.",
            inputs=[
                io.String.Input("video_ids_csv", default="b001,b001b,b001c"),
                io.Int.Input("played_frames", default=144, min=8, max=144000),
                io.Float.Input("bpm", default=120.0, min=20.0, max=300.0, step=0.1),
                io.Float.Input("beats_per_cut", default=2.0, min=0.25, max=32.0, step=0.25),
                io.Float.Input("offset_seconds", default=0.0, min=0.0, max=60.0, step=0.01),
                io.Int.Input("fade_frames", default=0, min=0, max=6),
                io.Combo.Input("pattern", options=["round_robin", "ping_pong", "hero_accent"], default="round_robin"),
            ],
            outputs=[
                io.String.Output(display_name="switch_json"),
                io.String.Output(display_name="summary"),
            ],
        )

    @classmethod
    def execute(
        cls,
        video_ids_csv: str = "b001,b001b,b001c",
        played_frames: int = 144,
        bpm: float = 120.0,
        beats_per_cut: float = 2.0,
        offset_seconds: float = 0.0,
        fade_frames: int = 0,
        pattern: str = "round_robin",
    ) -> io.NodeOutput:
        ids = [part.strip() for part in str(video_ids_csv or "").split(",") if part.strip()]
        plan = master_engine.build_beat_synced_switch(
            ids,
            played_frames,
            bpm=bpm,
            beats_per_cut=beats_per_cut,
            offset_seconds=offset_seconds,
            fade_frames=fade_frames,
            pattern=pattern,
        )
        summary = f"{len(ids)} angles · {len(plan['cuts'])} beat cuts @ {bpm:.1f} BPM ({plan['fade']}f crossfade)"
        return io.NodeOutput(json.dumps(plan, indent=2), summary)


class H3MV_MasterExport(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_MasterExport",
            display_name="H3MV Master Export (24fps MP4 + 24-bit WAV)",
            category=CATEGORY,
            description="One-click MV Master Export: stitches 24 fps CFR video with exact-clock master 24-bit WAV + 320 kbps AAC MP4 (zero long-song drift) and optional LUT finishing hook.",
            inputs=[
                io.Image.Input("images"),
                io.Audio.Input("master_audio"),
                io.String.Input("export_name", default="music_video_master"),
                io.String.Input("sequence_name", default="music_video_starter"),
                io.Int.Input("crf", default=16, min=0, max=35),
                io.Float.Input("lut_strength", default=0.0, min=0.0, max=1.0, step=0.05),
            ],
            outputs=[
                io.String.Output(display_name="mp4_path"),
                io.String.Output(display_name="wav_path"),
                io.String.Output(display_name="export_report_json"),
            ],
        )

    @classmethod
    def execute(
        cls,
        images,
        master_audio: dict,
        export_name: str = "music_video_master",
        sequence_name: str = "music_video_starter",
        crf: int = 16,
        lut_strength: float = 0.0,
    ) -> io.NodeOutput:
        import folder_paths
        out_dir = os.path.join(
            folder_paths.get_output_directory(),
            "h3_sequences",
            pose_engine._safe_name(sequence_name),
            "mv_exports",
        )
        report = master_engine.export_mv_master(
            images,
            master_audio,
            output_dir=out_dir,
            export_name=export_name,
            fps=24,
            crf=crf,
            lut_strength=lut_strength,
        )
        return io.NodeOutput(
            report["mp4_path"],
            report["wav_path"],
            json.dumps(report, indent=2),
        )


class H3MV_PrevizStage3D(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_PrevizStage3D",
            display_name="H3MV 3D Previz Stage (@video1)",
            category=CATEGORY,
            description="Renders multi-performer color-coded 3D choreography in EITHER Colored 3D Mannequins OR Colored Skeleton Lines for native MiniMax H3 @video1 conditioning.",
            inputs=[
                io.Combo.Input("render_mode", options=["mannequin", "skeleton"], default="mannequin"),
                io.Combo.Input("dance_move", options=list(previz3d_engine.DANCE_MOVES.keys()), default="hip_hop_bounce"),
                io.Combo.Input("camera_preset", options=list(previz3d_engine.CAMERA_PRESETS.keys()), default="medium_front"),
                io.Int.Input("frames", default=73, min=1, max=2400),
                io.Int.Input("width", default=768, min=128, max=1920, step=32),
                io.Int.Input("height", default=448, min=128, max=1920, step=32),
                io.Float.Input("bpm", default=120.0, min=20.0, max=300.0, step=0.1),
                io.Int.Input("performer_count", default=1, min=1, max=4),
                io.String.Input("stage_spec_json", default="", multiline=True,
                                tooltip="Optional full previz_stage_spec JSON (from Studio 3D Stage or AI Director); overrides simple preset controls when provided."),
                io.String.Input("bvh_text", default="", multiline=True,
                                tooltip="Optional ASCII .bvh / Mixamo motion data applied to Performer 1."),
            ],
            outputs=[
                io.Image.Output(display_name="previz_images"),
                io.String.Output(display_name="prompt_directive"),
                io.String.Output(display_name="metadata_json"),
            ],
        )

    @classmethod
    def execute(
        cls,
        render_mode: str = "mannequin",
        dance_move: str = "hip_hop_bounce",
        camera_preset: str = "medium_front",
        frames: int = 73,
        width: int = 768,
        height: int = 448,
        bpm: float = 120.0,
        performer_count: int = 1,
        stage_spec_json: str = "",
        bvh_text: str = "",
    ) -> io.NodeOutput:
        raw_spec = str(stage_spec_json or "").strip()
        if raw_spec:
            spec = json.loads(raw_spec)
            if not isinstance(spec, dict):
                raise ValueError("H3MV PrevizStage3D: stage_spec_json must be a JSON object")
            spec.setdefault("render_mode", render_mode)
        else:
            count = max(1, min(4, int(performer_count)))
            offsets = {1: [0.0], 2: [-0.85, 0.85], 3: [-1.15, 0.0, 1.15], 4: [-1.4, -0.48, 0.48, 1.4]}[count]
            performers = [
                {
                    "id": f"p{i + 1}",
                    "image_slot": f"image{i + 1}",
                    "color": previz3d_engine.COLOR_ORDER[i],
                    "position": [offsets[i], 0.0, 0.0],
                    "dance_move": dance_move,
                    "phase_offset": i * 0.25 if count > 1 else 0.0,
                }
                for i in range(count)
            ]
            spec = {
                "render_mode": render_mode,
                "frames": int(frames),
                "width": int(width),
                "height": int(height),
                "bpm": float(bpm),
                "performers": performers,
                "camera": {"preset": camera_preset},
            }
        if str(bvh_text or "").strip() and spec.get("performers"):
            spec["performers"][0]["bvh_text"] = bvh_text
        res = previz3d_engine.render_previz_stage(spec)
        return io.NodeOutput(res["images"], res["directive"], json.dumps(res["metadata"], indent=2))


class H3MV_MultiPerformerPoseMerge(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_MultiPerformerPoseMerge",
            display_name="H3MV Multi-Performer Pose Merge (@video1)",
            category=CATEGORY,
            description="Extracts & merges 1–3 solo dance videos into a single color-coded multi-performer @video1 reference (Cyan=@image1, Magenta=@image2, Yellow=@image3).",
            inputs=[
                io.Image.Input("performer1_images"),
                io.Image.Input("performer2_images", optional=True),
                io.Image.Input("performer3_images", optional=True),
                io.Combo.Input("render_style", options=["skeleton", "mannequin"], default="skeleton"),
                io.Combo.Input("backend", options=["auto", "dwpose_onnx", "kinematic_fallback"], default="auto"),
                io.Boolean.Input("draw_hands", default=True),
            ],
            outputs=[
                io.Image.Output(display_name="merged_pose_images"),
                io.String.Output(display_name="prompt_directive"),
                io.String.Output(display_name="metadata_json"),
            ],
        )

    @classmethod
    def execute(
        cls,
        performer1_images,
        performer2_images=None,
        performer3_images=None,
        render_style: str = "skeleton",
        backend: str = "auto",
        draw_hands: bool = True,
    ) -> io.NodeOutput:
        vids = [v for v in (performer1_images, performer2_images, performer3_images) if v is not None]
        res = pose_engine.merge_performer_poses(
            vids, render_style=render_style, backend=backend, draw_hands=draw_hands
        )
        return io.NodeOutput(res["pose_images"], res["directive"], json.dumps(res["metadata"], indent=2))


class H3MV_FaceExpressionAuthor(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3MV_FaceExpressionAuthor",
            display_name="H3MV Face Expression Author (@video2)",
            category=CATEGORY,
            description="Authors 24 fps 478-point color-coded MediaPipe head+face motion for native H3 @video2 conditioning, optionally coupled to clip-local lyric cues.",
            inputs=[
                io.Combo.Input("preset", options=list(face_author_engine.FACE_PRESETS.keys()), default="intense_singing"),
                io.Boolean.Input("use_preset_defaults", default=True,
                                 tooltip="When True, use the chosen preset's yaw/pitch/roll/mouth/smile/brow curves; set False to override with manual sliders."),
                io.Int.Input("frames", default=73, min=1, max=2400),
                io.Int.Input("width", default=768, min=128, max=1920, step=32),
                io.Int.Input("height", default=448, min=128, max=1920, step=32),
                io.Float.Input("bpm", default=120.0, min=20.0, max=300.0, step=0.1),
                io.Float.Input("yaw", default=0.0, min=-45.0, max=45.0, step=1.0),
                io.Float.Input("pitch", default=0.0, min=-35.0, max=35.0, step=1.0),
                io.Float.Input("roll", default=0.0, min=-35.0, max=35.0, step=1.0),
                io.Float.Input("jaw_open", default=0.5, min=0.0, max=1.0, step=0.05),
                io.Float.Input("smile", default=0.2, min=0.0, max=1.0, step=0.05),
                io.Float.Input("brow_raise", default=0.4, min=0.0, max=1.0, step=0.05),
                io.String.Input("lyric_cues_json", default="", multiline=True,
                                tooltip="Optional JSON array of clip-local lyric cues [{start_ms, end_ms, text}] driving jaw articulation."),
                io.String.Input("face_spec_json", default="", multiline=True,
                                tooltip="Optional full authored face_spec JSON from Studio Face Authoring panel."),
            ],
            outputs=[
                io.Image.Output(display_name="face_images"),
                io.String.Output(display_name="expression_hint"),
                io.String.Output(display_name="metadata_json"),
            ],
        )

    @classmethod
    def execute(
        cls,
        preset: str = "intense_singing",
        use_preset_defaults: bool = True,
        frames: int = 73,
        width: int = 768,
        height: int = 448,
        bpm: float = 120.0,
        yaw: float = 0.0,
        pitch: float = 0.0,
        roll: float = 0.0,
        jaw_open: float = 0.5,
        smile: float = 0.2,
        brow_raise: float = 0.4,
        lyric_cues_json: str = "",
        face_spec_json: str = "",
    ) -> io.NodeOutput:
        raw_spec = str(face_spec_json or "").strip()
        if raw_spec:
            spec = json.loads(raw_spec)
            if not isinstance(spec, dict):
                raise ValueError("H3MV FaceExpressionAuthor: face_spec_json must be a JSON object")
        else:
            spec = {
                "preset": preset,
                "frames": int(frames),
                "width": int(width),
                "height": int(height),
                "bpm": float(bpm),
            }
            if not use_preset_defaults:
                spec.update({
                    "yaw": float(yaw),
                    "pitch": float(pitch),
                    "roll": float(roll),
                    "jaw_open": float(jaw_open),
                    "smile": float(smile),
                    "brow_raise": float(brow_raise),
                })
        if str(lyric_cues_json or "").strip():
            cues = json.loads(lyric_cues_json)
            if not isinstance(cues, list):
                raise ValueError("H3MV FaceExpressionAuthor: lyric_cues_json must be a JSON array")
            spec["lyric_cues"] = cues
            spec["couple_lyrics"] = True
        res = face_author_engine.render_authored_face_sequence(spec)
        return io.NodeOutput(res["face_images"], res["expression_hint"], json.dumps(res["metadata"], indent=2))
