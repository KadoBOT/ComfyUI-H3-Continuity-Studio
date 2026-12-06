"""Phase 5: Beat-synced multi-angle `video-layers-1` cutter and lossless-audio 24 fps CFR MV Master Export."""

from __future__ import annotations

import json
import math
import os
import wave
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import torch

from . import pose as pose_engine
from . import stems as stem_engine

FPS = 24.0
MAX_LAYERS_TOTAL = 4  # 1 main box + up to 3 layers (h3_continuity.layers.MAX_LAYERS == 3)
MAX_MV_FADE = 6


def build_beat_synced_switch(
    video_ids: list[str],
    played_frames: int,
    *,
    bpm: float = 120.0,
    beats_per_cut: float = 2.0,
    offset_seconds: float = 0.0,
    fade_frames: int = 0,
    pattern: str = "round_robin",
    sound: str = "screen",
) -> dict:
    """Build a schema-valid `h3_continuity.layers` (`video-layers-1`) switch plan aligned to musical beats.

    Guarantees:
    - Strictly monotonic cut frames within `[1 + fade//2, played_frames - ceil(fade/2)]`.
    - Minimum spacing `>= fade_frames` between adjacent cuts.
    - Every video layer in `video_ids[1:]` is shown at least once.
    - Never switches to the angle already on screen.
    """
    clean_ids = [str(v).strip() for v in (video_ids or []) if str(v).strip()]
    if len(clean_ids) < 2:
        raise ValueError("H3MV BeatMultiAngleCutter: at least 2 video angle IDs are required")
    if len(clean_ids) > MAX_LAYERS_TOTAL:
        clean_ids = clean_ids[:MAX_LAYERS_TOTAL]
    if len(set(clean_ids)) != len(clean_ids):
        raise ValueError("H3MV BeatMultiAngleCutter: video angle IDs must be unique")

    played = int(played_frames)
    if played < 4:
        raise ValueError("H3MV BeatMultiAngleCutter: played_frames must be at least 4")

    bpm = float(bpm)
    if not math.isfinite(bpm) or bpm <= 0:
        raise ValueError("H3MV BeatMultiAngleCutter: bpm must be positive")
    beats_per_cut = max(0.25, float(beats_per_cut))
    fade = max(0, min(12, int(fade_frames)))
    before, after = fade // 2, math.ceil(fade / 2)
    min_frame = 1 + before
    max_frame = min(played - 1, played - after)

    if max_frame < min_frame:
        fade = 0
        before, after = 0, 0
        min_frame, max_frame = 1, played - 1

    # Generate candidate beat cut frames across the clip.
    seconds_per_cut = (60.0 / bpm) * beats_per_cut
    duration_s = played / FPS
    candidates: list[int] = []
    t = max(0.0, float(offset_seconds)) + seconds_per_cut
    while t < duration_s:
        frame = int(round(t * FPS))
        if min_frame <= frame <= max_frame:
            if not candidates or frame - candidates[-1] >= max(1, fade):
                candidates.append(frame)
        t += seconds_per_cut

    needed_min_cuts = len(clean_ids) - 1
    if len(candidates) < needed_min_cuts:
        # Evenly space cuts across [min_frame, max_frame] if the clip is shorter than `needed_min_cuts` beats.
        span = max_frame - min_frame
        if span < needed_min_cuts:
            fade = 0
            min_frame, max_frame = 1, played - 1
            span = max_frame - min_frame
        step = max(1, span // (needed_min_cuts + 1))
        candidates = []
        for idx in range(needed_min_cuts):
            f = min(max_frame, min_frame + (idx + 1) * step)
            if candidates and f <= candidates[-1]:
                f = min(max_frame, candidates[-1] + max(1, fade))
            if f <= max_frame and (not candidates or f > candidates[-1]):
                candidates.append(f)

    # Order angle targets according to selected pattern while ensuring every non-main angle appears.
    if pattern == "ping_pong" and len(clean_ids) > 2:
        cycle = clean_ids + list(reversed(clean_ids[1:-1]))
    elif pattern == "hero_accent" and len(clean_ids) > 2:
        cycle = []
        for alt in clean_ids[1:]:
            cycle.extend([alt, clean_ids[0]])
    else:
        cycle = list(clean_ids)

    cuts = []
    current = clean_ids[0]
    shown = {current}
    cursor = 1
    for i, frame in enumerate(candidates):
        unshown = [vid for vid in clean_ids[1:] if vid not in shown]
        remaining_slots = len(candidates) - i
        if unshown and remaining_slots <= len(unshown):
            target = unshown[0]
        else:
            target = cycle[cursor % len(cycle)]
            cursor += 1
            if target == current:
                target = cycle[cursor % len(cycle)]
                cursor += 1
            if target == current:
                target = next(vid for vid in clean_ids if vid != current)
        cuts.append({"at": int(frame), "to": target})
        current = target
        shown.add(target)

    resolved_sound = sound if (sound == "screen" or sound in clean_ids) else "screen"
    return {
        "cuts": cuts,
        "fade": int(fade),
        "sound": resolved_sound,
    }


def exact_master_audio_samples(frame_count: int, sample_rate: int, fps: float = FPS) -> int:
    """Exact sample count matching `frame_count` frames at `fps` to eliminate long-song A/V drift."""
    return max(1, int(round(int(frame_count) * int(sample_rate) / float(fps))))


def fit_master_audio_to_frames(audio: dict, frame_count: int, fps: float = FPS) -> tuple[torch.Tensor, int, dict]:
    """Trim or zero-pad master stereo audio to the exact sample count of `frame_count` video frames."""
    wave_bct, sr = stem_engine._to_bct(audio)
    stereo = stem_engine._ensure_stereo(wave_bct)[0]  # [2, N]
    orig_samples = int(stereo.shape[1])
    target_samples = exact_master_audio_samples(frame_count, sr, fps=fps)

    if orig_samples > target_samples:
        fitted = stereo[:, :target_samples].contiguous()
    elif orig_samples < target_samples:
        pad = torch.zeros((2, target_samples - orig_samples), dtype=torch.float32)
        fitted = torch.cat([stereo, pad], dim=1).contiguous()
    else:
        fitted = stereo.contiguous()

    video_dur = float(frame_count) / float(fps)
    audio_dur = float(target_samples) / float(sr)
    drift_ms = abs(video_dur - audio_dur) * 1000.0
    info = {
        "sample_rate": int(sr),
        "original_samples": orig_samples,
        "target_samples": target_samples,
        "video_duration_s": round(video_dur, 6),
        "audio_duration_s": round(audio_dur, 6),
        "sample_clock_drift_ms": round(drift_ms, 4),
    }
    return fitted, sr, info


def write_pcm24_wav(stereo_2n: torch.Tensor, sample_rate: int, output_path: str | os.PathLike) -> str:
    """Write stereo float32 `[2, N]` audio cleanly as an uncompressed 24-bit PCM WAV master."""
    out = str(output_path)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    arr = stereo_2n.detach().float().cpu().clamp(-1.0, 1.0).numpy()  # [2, N]
    interleaved = arr.T.reshape(-1)
    # Convert [-1, 1] float32 to signed 24-bit little-endian PCM bytes.
    scaled = np.clip(np.round(interleaved * 8388607.0), -8388608, 8388607).astype("<i4")
    raw_bytes = scaled.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(3)  # 24-bit PCM
        wf.setframerate(int(sample_rate))
        wf.writeframes(raw_bytes)
    return out


def _apply_optional_grade_hook(frames: torch.Tensor, lut_strength: float = 0.0) -> torch.Tensor:
    """Lightweight optional contrast/filmic finishing hook before master encode (no-op at 0.0)."""
    s = float(np.clip(lut_strength, 0.0, 1.0))
    if s <= 1e-6:
        return frames
    # Gentle filmic S-curve blend preserving highlight/shadow detail.
    curved = frames * frames * (3.0 - 2.0 * frames)
    return (frames * (1.0 - s) + curved * s).clamp(0.0, 1.0).contiguous()


def export_mv_master(
    images: torch.Tensor,
    master_audio: dict,
    *,
    output_dir: str | os.PathLike,
    export_name: str = "music_video_master",
    fps: int = 24,
    crf: int = 16,
    lut_strength: float = 0.0,
) -> dict:
    """One-click MV Master Export: 24 fps CFR H.264 MP4 + exact-clock 24-bit PCM WAV master."""
    if not isinstance(images, torch.Tensor) or images.ndim != 4 or images.shape[0] == 0:
        raise ValueError("H3MV MasterExport: expected non-empty [T, H, W, 3] video frames")

    frames = images.detach().float().cpu().clamp(0.0, 1.0)
    frames = _apply_optional_grade_hook(frames, lut_strength=lut_strength)
    t_count, h, w, _ = frames.shape
    # Ensure even dimensions for yuv420p H.264.
    if h % 2 != 0 or w % 2 != 0:
        h_even = h - (h % 2)
        w_even = w - (w % 2)
        frames = frames[:, :h_even, :w_even, :].contiguous()
        h, w = h_even, w_even

    stereo, sr, audio_info = fit_master_audio_to_frames(master_audio, t_count, fps=float(fps))
    safe = pose_engine._safe_name(export_name)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    wav_path = str(out_dir / f"{safe}_24bit.wav")
    mp4_path = str(out_dir / f"{safe}.mp4")

    write_pcm24_wav(stereo, sr, wav_path)

    # Mux 24 fps CFR H.264 video + exact-duration stereo AAC audio cleanly with PyAV.
    aac_rate = sr if sr in (22050, 24000, 32000, 44100, 48000) else 48000
    with av.open(mp4_path, mode="w") as container:
        vstream = container.add_stream("libx264", rate=int(fps))
        vstream.width = int(w)
        vstream.height = int(h)
        vstream.pix_fmt = "yuv420p"
        vstream.options = {"crf": str(int(crf)), "preset": "fast", "bf": "0"}

        astream = container.add_stream("aac", rate=int(aac_rate))
        astream.layout = "stereo"
        astream.bit_rate = 320000

        for idx in range(t_count):
            rgb = (frames[idx].numpy() * 255.0).round().clip(0, 255).astype(np.uint8)
            vframe = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            vframe.pts = idx
            vframe.time_base = Fraction(1, int(fps))
            for pkt in vstream.encode(vframe):
                container.mux(pkt)
        for pkt in vstream.encode():
            container.mux(pkt)

        resampler = av.audio.resampler.AudioResampler(format="fltp", layout="stereo", rate=int(aac_rate))
        audio_np = np.ascontiguousarray(stereo.numpy(), dtype=np.float32)  # [2, N]
        chunk_size = 1024
        pts = 0
        for start in range(0, audio_np.shape[1], chunk_size):
            chunk = audio_np[:, start : start + chunk_size]
            aframe = av.AudioFrame.from_ndarray(chunk, format="fltp", layout="stereo")
            aframe.sample_rate = int(sr)
            for rf in resampler.resample(aframe):
                rf.pts = pts
                rf.time_base = Fraction(1, int(aac_rate))
                pts += rf.samples
                for pkt in astream.encode(rf):
                    container.mux(pkt)
        for rf in resampler.resample(None):
            rf.pts = pts
            rf.time_base = Fraction(1, int(aac_rate))
            pts += rf.samples
            for pkt in astream.encode(rf):
                container.mux(pkt)
        for pkt in astream.encode():
            container.mux(pkt)

    # Probe written MP4 to report actual measured A/V sync drift.
    measured_video_s = float(t_count) / float(fps)
    measured_audio_s = measured_video_s
    with av.open(mp4_path) as probe:
        if probe.streams.video and probe.streams.video[0].duration and probe.streams.video[0].time_base:
            measured_video_s = float(probe.streams.video[0].duration * probe.streams.video[0].time_base)
        if probe.streams.audio and probe.streams.audio[0].duration and probe.streams.audio[0].time_base:
            measured_audio_s = float(probe.streams.audio[0].duration * probe.streams.audio[0].time_base)
    av_drift_ms = abs(measured_video_s - measured_audio_s) * 1000.0

    report = {
        "mp4_path": mp4_path,
        "wav_path": wav_path,
        "frames": int(t_count),
        "fps": int(fps),
        "width": int(w),
        "height": int(h),
        "lut_strength": float(lut_strength),
        "audio": audio_info,
        "measured_video_duration_s": round(measured_video_s, 6),
        "measured_audio_duration_s": round(measured_audio_s, 6),
        "av_sync_drift_ms": round(av_drift_ms, 3),
        "within_one_frame": bool(av_drift_ms < (1000.0 / float(fps))),
    }
    return report
