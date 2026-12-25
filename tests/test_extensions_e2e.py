from __future__ import annotations

import logging
import math
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
import pytest

from h3_continuity.extensions import (
    ExtensionContext,
    call_tool,
    discover_extensions,
    install_extension,
    load_extension,
    resolve_active_stack,
    run_hook,
)

SIBLING_REPO = Path(__file__).resolve().parents[2] / "H3-Continuity-Extensions"
EXT_ID = "beat-sync-motion-graphics"


def _write_120bpm_click_wav(path: Path, *, duration_s: float = 16.0, sr: int = 22050) -> Path:
    """Synthesize a 16s 120 BPM click track (bars 0-3 quiet, bars 4-7 loud drop)."""
    n_samples = int(duration_s * sr)
    t = np.arange(n_samples, dtype=np.float64) / sr
    signal = np.zeros(n_samples, dtype=np.float64)

    beat_period = 0.5  # 120 BPM
    n_beats = int(duration_s / beat_period)
    for beat_idx in range(n_beats):
        start = int(round(beat_idx * beat_period * sr))
        bar_idx = beat_idx // 4
        is_downbeat = (beat_idx % 4) == 0
        amp = 0.12 if bar_idx < 4 else 0.78
        if is_downbeat:
            amp *= 1.25

        # Short low-end kick pulse (70 Hz decaying over 70 ms)
        pulse_len = min(int(0.07 * sr), n_samples - start)
        if pulse_len <= 0:
            continue
        pt = np.arange(pulse_len, dtype=np.float64) / sr
        env = np.exp(-pt * 45.0)
        kick = np.sin(2.0 * math.pi * 70.0 * pt) * env
        # Add crisp transient click for onset sharpness
        click = np.sin(2.0 * math.pi * 1200.0 * pt) * np.exp(-pt * 180.0) * 0.35
        signal[start : start + pulse_len] += amp * (kick + click)

    # Subtle background floor during loud section so bar RMS contrast is clean
    loud_start = int(8.0 * sr)
    signal[loud_start:] += 0.08 * np.sin(2.0 * math.pi * 110.0 * t[loud_start:])

    clipped = np.clip(signal, -0.98, 0.98)
    pcm16 = (clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())
    return path


def _make_synthetic_mp4(path: Path, *, frames: int, fps: int = 24, color: str = "blue") -> Path:
    duration_s = frames / fps
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c={color}:s=64x64:r={fps}:d={duration_s:.6f}",
        "-frames:v",
        str(frames),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return path


def _probe_frame_count(video_path: Path) -> int:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-count_frames",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=nb_read_frames",
        "-of",
        "default=nokey=1:noprint_wrappers=1",
        str(video_path),
    ]
    proc = subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return int(proc.stdout.strip())


def test_dogfood_beat_sync_extension_end_to_end(tmp_path: Path) -> None:
    if not SIBLING_REPO.is_dir():
        pytest.skip(f"Sibling repo not present at {SIBLING_REPO}")

    assert shutil.which("ffmpeg"), "ffmpeg must be available in PATH for E2E dogfood test"
    assert shutil.which("ffprobe"), "ffprobe must be available in PATH for E2E dogfood test"

    # 1. Validate companion repo registry and PoC extension
    validator = SIBLING_REPO / "scripts" / "validate_extension.py"
    val_proc = subprocess.run(
        [sys.executable, str(validator), "--all"],
        cwd=str(SIBLING_REPO),
        capture_output=True,
        text=True,
        check=False,
    )
    assert val_proc.returncode == 0, f"Validator failed:\n{val_proc.stdout}\n{val_proc.stderr}"

    # 2. Install beat-sync-motion-graphics from local sibling repo into isolated temp dir
    ext_root = tmp_path / "extensions"
    installed = install_extension(SIBLING_REPO, dest_root=ext_root, ext_id=EXT_ID)
    assert installed.id == EXT_ID
    assert (ext_root / EXT_ID / "extension.json").is_file()

    # 3. Discover, resolve stack, and load under synthetic package h3c_ext.beat_sync_motion_graphics
    discovered = discover_extensions(ext_root)
    assert EXT_ID in discovered

    resolved = resolve_active_stack(
        discovered,
        project_stack=[{"id": EXT_ID, "enabled": True, "config": {"fps": 24, "palette": "ao"}}],
    )
    assert len(resolved) == 1
    record, merged_cfg = resolved[0]

    loaded = load_extension(record, reload=True)
    assert loaded.package_name == "h3c_ext.beat_sync_motion_graphics"
    assert "analyze_audio" in loaded.tools

    stack = [(loaded, merged_cfg)]
    output_dir = tmp_path / "out"
    output_dir.mkdir(parents=True, exist_ok=True)
    ctx = ExtensionContext(
        project_id="e2e-dogfood",
        project_dir=tmp_path,
        output_dir=output_dir,
        timeline={},
        config=dict(merged_cfg),
        generate_text=None,
        queue_render=None,
        logger=logging.getLogger("test_extensions_e2e"),
    )

    # 4. Synthesize 120 BPM WAV and invoke analyze_audio reach-back tool
    wav_path = _write_120bpm_click_wav(tmp_path / "track_120bpm.wav")
    analysis = call_tool(loaded, "analyze_audio", {"audio_path": str(wav_path), "fps": 24}, ctx)
    assert 116.0 <= analysis["bpm"] <= 124.0
    assert len(analysis["bars"]) >= 6

    # 5. Run before_plan -> plan -> transform_prompt -> before_render
    bp_payload = run_hook(
        "before_plan",
        {"audio_path": str(wav_path), "brief": "Neon pulse kinetic drop"},
        stack,
        ctx,
    )
    assert "analysis" in bp_payload

    plan_payload = run_hook("plan", bp_payload, stack, ctx)
    boxes = plan_payload["boxes"]
    assert len(boxes) >= 2
    for box in boxes:
        assert box["fresh"] is True
        assert EXT_ID in box["ext"]
        meta = box["ext"][EXT_ID]
        assert meta["exact"] is True
        assert meta["exact_frames"] > 0

    tp_payload = run_hook(
        "transform_prompt",
        {"box": boxes[0], "prompt": boxes[0]["prompt"]},
        stack,
        ctx,
    )
    assert "whitelist" in tp_payload["prompt"].lower()
    assert "dissolve" in tp_payload["negative"].lower()

    br_payload = run_hook(
        "before_render",
        {"box": boxes[0], "box_index": 0, "master_audio": str(wav_path)},
        stack,
        ctx,
    )
    assert br_payload["conditioning_opts"]["audio_mode"] == "fully_copy"
    assert br_payload["conditioning_opts"]["fresh_box"] is True
    assert Path(br_payload["audio_ref"]["path"]).is_file()

    # 6. Synthesize 2 MP4 clips with extra tail frames and verify post_assemble trims + muxes
    target_boxes = boxes[:2]
    segments = []
    expected_total_frames = 0
    for idx, (box, color) in enumerate(zip(target_boxes, ("blue", "red"))):
        exact_frames = int(box["ext"][EXT_ID]["exact_frames"])
        expected_total_frames += exact_frames
        seg_mp4 = _make_synthetic_mp4(
            tmp_path / f"seg_{idx}.mp4",
            frames=exact_frames + 12,
            fps=24,
            color=color,
        )
        segments.append({"path": str(seg_mp4), "box": box, "exact_frames": exact_frames})

    final_mp4 = output_dir / "dogfood_final.mp4"
    assembled = run_hook(
        "post_assemble",
        {
            "segments": segments,
            "output_path": str(final_mp4),
            "master_audio": str(wav_path),
        },
        stack,
        ctx,
    )
    assert assembled["handled"] is True
    assert Path(assembled["output_path"]).is_file()
    assert _probe_frame_count(final_mp4) == expected_total_frames
    assert assembled["total_frames"] == expected_total_frames
