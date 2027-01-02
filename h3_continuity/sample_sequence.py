"""On-demand procedural two-clip sample sequence generator for H3 Continuity Studio onboarding.

Synthesizes two lightweight, H3-grid-aligned MP4 clips with stereo 40 Hz-aligned audio
purely on CPU using PyAV and NumPy — zero binary media in git and zero GPU/model weights required.
"""

from __future__ import annotations

import datetime
import math
import os
import re
import shutil
import tempfile
import threading
from fractions import Fraction

import av
import numpy as np
from PIL import Image

from . import timing

SAMPLE_CACHE_VERSION = "v1"
SAMPLE_WIDTH = 512
SAMPLE_HEIGHT = 288
SAMPLE_FPS = timing.FPS  # 24
SAMPLE_AUDIO_RATE = 48000  # 48000 / 40 Hz = 1200 samples per tick (exact)
SAMPLE_AUDIO_CHANNELS = 2
SAMPLE_AUDIO_SAMPLES_PER_TICK = SAMPLE_AUDIO_RATE // timing.AUDIO_TICKS_PER_SECOND
SAMPLE_CACHE_DIRNAME = ".sample_sequence_cache"
_BOX_ID_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,128}$")

# MiniMax H3 domain grid:
# - Clip 1 (fresh): 17k + 5 frames -> 17*3 + 5 = 56 frames (93 ticks @ 40 Hz)
# - Clip 2 (continuing): 17k frames -> 17*3 = 51 frames (85 ticks @ 40 Hz, cumulative 107f -> 178 ticks)
SAMPLE_CLIP_SPECS = (
    {
        "clip_index": 0,
        "default_box_id": "sample1",
        "frames": 56,
        "cut": False,
        "source_name": "Sample Demo · Clip 1 (Procedural)",
        "cache_stem": "sample_clip_1",
    },
    {
        "clip_index": 1,
        "default_box_id": "sample2",
        "frames": 51,
        "cut": False,
        "source_name": "Sample Demo · Clip 2 (Procedural)",
        "cache_stem": "sample_clip_2",
    },
)

_CACHE_LOCK = threading.Lock()
_CREATED_LOCK = threading.Lock()
_LAST_CREATED = None


def validate_sample_grid(clip1_frames: int, clip2_frames: int) -> tuple[int, int]:
    """Verify H3 17k+5 / 17k frame grid and return exact 40 Hz audio tick counts for (clip1, clip2)."""
    timing.tokens_for_frames(clip1_frames)  # raises ValueError if not 17k+5 >= 22
    if clip2_frames < timing.GRID_STEP or clip2_frames % timing.GRID_STEP != 0:
        raise ValueError(f"{clip2_frames} frames is not on the H3 continuing 17k frame grid")
    ticks1 = timing.ticks_for_frames(clip1_frames)
    total_ticks = timing.cumulative_ticks_for_frames(clip1_frames + clip2_frames)
    ticks2 = total_ticks - ticks1
    if ticks1 <= 0 or ticks2 <= 0:
        raise ValueError("Sample clips must produce positive 40 Hz audio tick counts")
    return ticks1, ticks2


def _render_procedural_frame(
    global_frame: int,
    total_frames: int,
    width: int,
    height: int,
    clip_index: int,
    local_frame: int,
    clip_frames: int,
    x_grid: np.ndarray,
    y_grid: np.ndarray,
) -> np.ndarray:
    """Render one smooth, phase-continuous procedural twilight harbor RGB uint8 frame [H, W, 3]."""
    t = float(global_frame) / float(max(1, total_frames))
    phase = 2.0 * math.pi * t

    # Smooth twilight sky gradient shifting gently from deep indigo to warm dusk amber.
    horizon_y = 0.56 + 0.025 * math.sin(phase)
    sky_t = np.clip(y_grid / max(horizon_y, 0.1), 0.0, 1.0)
    warmth = 0.18 + 0.16 * t

    r = np.where(
        y_grid <= horizon_y,
        22.0 + 95.0 * (sky_t ** 1.7) + 45.0 * warmth,
        14.0 + 48.0 * np.exp(-((y_grid - horizon_y) * 5.5) ** 2),
    )
    g = np.where(
        y_grid <= horizon_y,
        28.0 + 62.0 * (sky_t ** 1.9) + 22.0 * warmth,
        24.0 + 36.0 * np.exp(-((y_grid - horizon_y) * 6.0) ** 2),
    )
    b = np.where(
        y_grid <= horizon_y,
        58.0 + 78.0 * (1.0 - 0.35 * sky_t),
        48.0 + 32.0 * (1.0 - y_grid),
    )

    # Drifting warm golden lantern orb that moves seamlessly across the Clip 1 -> Clip 2 join.
    orb_x = 0.22 + 0.56 * t
    orb_y = 0.34 - 0.05 * math.sin(phase * 1.2)
    dx = (x_grid - orb_x) * (float(width) / float(height))
    dy = y_grid - orb_y
    dist2 = dx * dx + dy * dy
    orb_glow = np.exp(-dist2 / 0.018)
    orb_core = np.exp(-dist2 / 0.0018)

    r = r + 185.0 * orb_glow + 70.0 * orb_core
    g = g + 125.0 * orb_glow + 85.0 * orb_core
    b = b + 35.0 * orb_glow + 45.0 * orb_core

    # Shimmering reflection on the water below the horizon.
    water_mask = y_grid > horizon_y
    if np.any(water_mask):
        ripple = 0.5 + 0.5 * np.sin(42.0 * y_grid - 6.0 * phase + 8.0 * x_grid)
        refl_dx = (x_grid - orb_x) * (float(width) / float(height))
        refl_band = np.exp(-(refl_dx * refl_dx) / 0.032) * np.exp(-((y_grid - horizon_y) * 3.0))
        shimmer = np.where(water_mask, refl_band * (0.45 + 0.55 * ripple), 0.0)
        r = r + 170.0 * shimmer
        g = g + 115.0 * shimmer
        b = b + 32.0 * shimmer

    frame = np.stack(
        (
            np.clip(r, 0, 255).astype(np.uint8),
            np.clip(g, 0, 255).astype(np.uint8),
            np.clip(b, 0, 255).astype(np.uint8),
        ),
        axis=-1,
    )

    # Subtle bottom timeline progress bar (amber for Clip 1, cyan-teal for Clip 2) for clear visual scrub feedback.
    bar_h = max(4, height // 48)
    bar_y0 = height - bar_h - 8
    bar_x0 = 16
    bar_w = width - 32
    progress_w = max(2, int(round(bar_w * float(local_frame + 1) / float(max(1, clip_frames)))))
    frame[bar_y0 : bar_y0 + bar_h, bar_x0 : bar_x0 + bar_w] = (32, 38, 50)
    bar_color = (242, 178, 76) if clip_index == 0 else (92, 196, 224)
    frame[bar_y0 : bar_y0 + bar_h, bar_x0 : bar_x0 + progress_w] = bar_color

    return np.ascontiguousarray(frame)


def synthesize_sample_audio(
    start_tick: int,
    num_ticks: int,
    total_ticks: int,
    *,
    sample_rate: int = SAMPLE_AUDIO_RATE,
) -> np.ndarray:
    """Synthesize phase-continuous 40 Hz-aligned stereo float32 audio [2, S] for a sample clip."""
    samples_per_tick = int(round(sample_rate / timing.AUDIO_TICKS_PER_SECOND))
    start_sample = int(start_tick) * samples_per_tick
    num_samples = int(num_ticks) * samples_per_tick
    total_samples = int(total_ticks) * samples_per_tick

    idx = np.arange(start_sample, start_sample + num_samples, dtype=np.float64)
    t = idx / float(sample_rate)

    # Warm, gentle C-major-9 ambient pad with subtle stereo panning across the sequence.
    base = (
        0.16 * np.sin(2.0 * math.pi * 220.0 * t)
        + 0.11 * np.sin(2.0 * math.pi * 277.18 * t + 0.3)
        + 0.09 * np.sin(2.0 * math.pi * 329.63 * t + 0.7)
        + 0.05 * np.sin(2.0 * math.pi * 440.0 * t + 1.1)
    )
    lfo = 0.85 + 0.15 * np.sin(2.0 * math.pi * 0.45 * t)
    pan = 0.5 + 0.18 * np.sin(2.0 * math.pi * 0.25 * t)

    # Smooth fade-in at start of Clip 1 and fade-out at end of Clip 2; continuous across the seam.
    env = np.ones(num_samples, dtype=np.float64)
    fade_len = min(int(0.18 * sample_rate), max(1, total_samples // 6))
    if start_sample < fade_len:
        n = min(num_samples, fade_len - start_sample)
        ramp = (np.arange(start_sample, start_sample + n, dtype=np.float64) / float(fade_len))
        env[:n] *= 0.5 - 0.5 * np.cos(math.pi * ramp)
    end_sample = start_sample + num_samples
    if end_sample > total_samples - fade_len:
        fade_start = max(start_sample, total_samples - fade_len)
        offset = fade_start - start_sample
        n = end_sample - fade_start
        rem = (total_samples - np.arange(fade_start, end_sample, dtype=np.float64)) / float(fade_len)
        env[offset : offset + n] *= 0.5 - 0.5 * np.cos(math.pi * np.clip(rem, 0.0, 1.0))

    left = (base * lfo * env * np.sqrt(1.0 - pan)).astype(np.float32)
    right = (base * lfo * env * np.sqrt(pan)).astype(np.float32)
    return np.ascontiguousarray(np.stack((left, right), axis=0))


def synthesize_sample_clip(
    out_mp4_path: str,
    *,
    clip_index: int,
    frames: int,
    global_start_frame: int,
    total_frames: int,
    start_tick: int,
    audio_ticks: int,
    total_ticks: int,
    width: int = SAMPLE_WIDTH,
    height: int = SAMPLE_HEIGHT,
    fps: int = SAMPLE_FPS,
    sample_rate: int = SAMPLE_AUDIO_RATE,
) -> tuple[dict, np.ndarray, np.ndarray, np.ndarray]:
    """Encode one procedural sample clip MP4 (H.264 + stereo AAC) and return (video_meta, waveform, first_rgb, last_rgb)."""
    os.makedirs(os.path.dirname(out_mp4_path) or ".", exist_ok=True)
    x_grid = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    y_grid = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]

    waveform = synthesize_sample_audio(start_tick, audio_ticks, total_ticks, sample_rate=sample_rate)

    first_rgb = None
    last_rgb = None
    fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(out_mp4_path) or ".", prefix=".sample_", suffix=".tmp.mp4")
    os.close(fd)
    try:
        with av.open(tmp_path, mode="w") as container:
            container.metadata["title"] = f"H3 Continuity Studio Sample Demo Clip {clip_index + 1} (Procedural)"
            container.metadata["comment"] = "Procedural demo media synthesized by H3 Continuity Studio"
            vstream = container.add_stream("libx264", rate=Fraction(int(fps), 1))
            vstream.width = int(width)
            vstream.height = int(height)
            vstream.pix_fmt = "yuv420p"
            vstream.options = {"crf": "24", "preset": "ultrafast", "tune": "fastdecode", "bf": "0"}

            astream = container.add_stream("aac", rate=int(sample_rate))
            astream.layout = "stereo"
            astream.bit_rate = 128000

            for local_idx in range(int(frames)):
                rgb = _render_procedural_frame(
                    global_frame=global_start_frame + local_idx,
                    total_frames=total_frames,
                    width=width,
                    height=height,
                    clip_index=clip_index,
                    local_frame=local_idx,
                    clip_frames=frames,
                    x_grid=x_grid,
                    y_grid=y_grid,
                )
                if local_idx == 0:
                    first_rgb = rgb.copy()
                last_rgb = rgb
                vframe = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                vframe = vframe.reformat(width=width, height=height, format="yuv420p")
                vframe.pts = local_idx
                for packet in vstream.encode(vframe):
                    container.mux(packet)

            for packet in vstream.encode(None):
                container.mux(packet)

            aframe = av.AudioFrame.from_ndarray(waveform, format="fltp", layout="stereo")
            aframe.sample_rate = int(sample_rate)
            aframe.pts = 0
            for packet in astream.encode(aframe):
                container.mux(packet)
            for packet in astream.encode(None):
                container.mux(packet)

        os.replace(tmp_path, out_mp4_path)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    video_meta = {
        "file": os.path.basename(out_mp4_path),
        "frames": int(frames),
        "fps": int(fps),
        "width": int(width),
        "height": int(height),
        "color_space": "sRGB",
        "codec": "H.264",
    }
    return video_meta, waveform, first_rgb, last_rgb


def _save_png_atomic(path: str, rgb_uint8: np.ndarray) -> None:
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=folder, prefix=f".{os.path.basename(path)}.", suffix=".tmp.png")
    os.close(fd)
    try:
        Image.fromarray(rgb_uint8, mode="RGB").save(tmp_path)
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _save_npy_atomic(path: str, arr: np.ndarray) -> None:
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=folder, prefix=f".{os.path.basename(path)}.", suffix=".tmp.npy")
    os.close(fd)
    try:
        with open(tmp_path, "wb") as f:
            np.save(f, arr, allow_pickle=False)
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def sample_cache_dir(cache_root: str) -> str:
    c1 = SAMPLE_CLIP_SPECS[0]["frames"]
    c2 = SAMPLE_CLIP_SPECS[1]["frames"]
    return os.path.join(cache_root, SAMPLE_CACHE_DIRNAME, f"{SAMPLE_CACHE_VERSION}_{SAMPLE_WIDTH}x{SAMPLE_HEIGHT}_{c1}_{c2}")


def ensure_sample_cache(cache_root: str) -> tuple[list[dict], bool]:
    """Ensure the two procedural sample clips exist in `cache_root` and return `(items, was_cached)`."""
    c1_frames = int(SAMPLE_CLIP_SPECS[0]["frames"])
    c2_frames = int(SAMPLE_CLIP_SPECS[1]["frames"])
    ticks1, ticks2 = validate_sample_grid(c1_frames, c2_frames)
    total_frames = c1_frames + c2_frames
    total_ticks = ticks1 + ticks2
    clip_ticks = (ticks1, ticks2)
    clip_start_frames = (0, c1_frames)
    clip_start_ticks = (0, ticks1)

    target_dir = sample_cache_dir(cache_root)
    with _CACHE_LOCK:
        os.makedirs(target_dir, exist_ok=True)
        items = []
        all_cached = True
        for spec, n_ticks, start_frame, start_tick in zip(
            SAMPLE_CLIP_SPECS, clip_ticks, clip_start_frames, clip_start_ticks
        ):
            stem = spec["cache_stem"]
            mp4_path = os.path.join(target_dir, f"{stem}.mp4")
            first_path = os.path.join(target_dir, f"{stem}_first.png")
            last_path = os.path.join(target_dir, f"{stem}_last.png")
            wav_path = os.path.join(target_dir, f"{stem}_audio.npy")
            ready = all(os.path.isfile(p) and os.path.getsize(p) > 0 for p in (mp4_path, first_path, last_path, wav_path))
            if not ready:
                all_cached = False
                _, waveform, first_rgb, last_rgb = synthesize_sample_clip(
                    mp4_path,
                    clip_index=spec["clip_index"],
                    frames=spec["frames"],
                    global_start_frame=start_frame,
                    total_frames=total_frames,
                    start_tick=start_tick,
                    audio_ticks=n_ticks,
                    total_ticks=total_ticks,
                    width=SAMPLE_WIDTH,
                    height=SAMPLE_HEIGHT,
                    fps=SAMPLE_FPS,
                    sample_rate=SAMPLE_AUDIO_RATE,
                )
                _save_png_atomic(first_path, first_rgb)
                _save_png_atomic(last_path, last_rgb)
                _save_npy_atomic(wav_path, waveform)
            items.append(
                {
                    "clip_index": spec["clip_index"],
                    "default_box_id": spec["default_box_id"],
                    "frames": int(spec["frames"]),
                    "fps": int(SAMPLE_FPS),
                    "width": int(SAMPLE_WIDTH),
                    "height": int(SAMPLE_HEIGHT),
                    "audio_ticks": int(n_ticks),
                    "audio_sample_rate": int(SAMPLE_AUDIO_RATE),
                    "source_name": spec["source_name"],
                    "mp4_path": mp4_path,
                    "first_png_path": first_path,
                    "last_png_path": last_path,
                    "waveform_path": wav_path,
                }
            )
        return items, all_cached


def _next_created(manifest: dict) -> tuple[datetime.datetime, str]:
    global _LAST_CREATED
    existing = {str(seg.get("created") or "") for seg in manifest.get("segments", ())}
    with _CREATED_LOCK:
        now = datetime.datetime.now()
        if _LAST_CREATED is not None and now <= _LAST_CREATED:
            now = _LAST_CREATED + datetime.timedelta(microseconds=1)
        while now.isoformat(timespec="microseconds") in existing:
            now = now + datetime.timedelta(microseconds=1)
        _LAST_CREATED = now
        return now, now.isoformat(timespec="microseconds")


def validate_sample_boxes(boxes: list[dict] | None, clip_specs: tuple[dict, ...] = SAMPLE_CLIP_SPECS) -> list[dict]:
    """Validate optional caller-supplied `boxes` list and return normalized `(box_id, seed)` specs."""
    if boxes is not None and not isinstance(boxes, list):
        raise ValueError("H3 Timeline: sample sequence boxes must be a list")
    requested_boxes = boxes if isinstance(boxes, list) else []

    seen_box_ids: set[str] = set()
    # First validate every caller-supplied entry (even if more entries were passed).
    for idx, req in enumerate(requested_boxes):
        if not isinstance(req, dict):
            raise ValueError(f"H3 Timeline: sample sequence box entry at index {idx} must be an object")
        if "id" in req or "box_id" in req:
            raw_val = req.get("id") if "id" in req else req.get("box_id")
            raw_box_id = "" if raw_val is None else str(raw_val).strip()
            if not raw_box_id or not _BOX_ID_RE.fullmatch(raw_box_id):
                raise ValueError(f"H3 Timeline: invalid clip ID {raw_box_id!r}")

    normalized: list[dict] = []
    for idx, spec in enumerate(clip_specs):
        req = requested_boxes[idx] if idx < len(requested_boxes) else {}
        if "id" in req or "box_id" in req:
            raw_val = req.get("id") if "id" in req else req.get("box_id")
            box_id = "" if raw_val is None else str(raw_val).strip()
        else:
            box_id = str(spec["default_box_id"])
        if not box_id or not _BOX_ID_RE.fullmatch(box_id):
            raise ValueError(f"H3 Timeline: invalid clip ID {box_id!r}")
        if box_id in seen_box_ids:
            raise ValueError(f"H3 Timeline: duplicate clip ID {box_id!r}")
        seen_box_ids.add(box_id)
        try:
            seed = int(req.get("seed", 1001 + idx))
        except (TypeError, ValueError):
            seed = 1001 + idx
        normalized.append({"box_id": box_id, "seed": seed})

    return normalized


def create_sample_sequence(
    folder: str,
    *,
    boxes: list[dict] | None = None,
    cache_root: str | None = None,
) -> dict:
    """Synthesize/reuse the cached procedural sample clips and register them as playable takes in `folder`."""
    import torch

    from . import nodes as continuity, store

    normalized_boxes = validate_sample_boxes(boxes, SAMPLE_CLIP_SPECS)

    resolved_cache_root = cache_root or continuity.sequences_root()
    cached_items, was_cached = ensure_sample_cache(resolved_cache_root)

    os.makedirs(folder, exist_ok=True)
    registered_clips = []

    with continuity.sequence_lock(folder):
        manifest = store.load_manifest(folder)
        placed_files: list[str] = []
        placed_stems: list[str] = []
        takes_before = len(manifest.get("takes") or [])
        staged: list[dict] = []
        reserved_indices: set[int] = set()
        reserved_created: set[str] = {str(seg.get("created") or "") for seg in manifest.get("segments", ())}

        try:
            # Phase 1: Stage and copy all clip assets and safetensors before mutating manifest or archiving takes.
            for item, box_spec in zip(cached_items, normalized_boxes):
                box_id = box_spec["box_id"]
                seed = box_spec["seed"]

                now, created = _next_created(manifest)
                while created in reserved_created:
                    now = now + datetime.timedelta(microseconds=1)
                    created = now.isoformat(timespec="microseconds")
                reserved_created.add(created)

                existing = [seg for seg in manifest["segments"] if store.box_of(seg) == box_id]
                existing_index = int(existing[0]["index"]) if existing else None
                if existing_index is not None:
                    next_index = existing_index
                else:
                    max_existing = max((int(seg.get("index", 0)) for seg in manifest["segments"]), default=0)
                    max_reserved = max(reserved_indices, default=0)
                    next_index = max(max_existing, max_reserved) + 1
                reserved_indices.add(next_index)

                stem_name = store.free_stem_for(folder, manifest, store.stem(next_index), extra_used=placed_stems)
                placed_stems.append(stem_name)
                mp4_filename = f"{stem_name}.mp4"
                mp4_path = os.path.join(folder, mp4_filename)
                first_thumb_path = os.path.join(folder, f"{stem_name}_first.png")
                last_thumb_path = os.path.join(folder, f"{stem_name}_last.png")

                waveform_np = np.load(item["waveform_path"], allow_pickle=False)
                waveform_tensor = torch.from_numpy(np.ascontiguousarray(waveform_np, dtype=np.float32))

                entry = {
                    "index": next_index,
                    "stem": stem_name,
                    "frames": int(item["frames"]),
                    "played": int(item["frames"]),
                    "context_frames": 0,
                    "carried_audio": False,
                    "imported": True,
                    "sample_demo": True,
                    "has_latents": False,
                    "source_name": item["source_name"],
                    "source_fps": float(item["fps"]),
                    "created": created,
                    "audio_sample_rate": int(item["audio_sample_rate"]),
                    "video": {
                        "file": mp4_filename,
                        "frames": int(item["frames"]),
                        "fps": int(item["fps"]),
                        "width": int(item["width"]),
                        "height": int(item["height"]),
                        "color_space": "sRGB",
                        "codec": "H.264",
                    },
                    "timeline": {
                        "box": box_id,
                        "seed": int(seed),
                        "imported": True,
                        "sample_demo": True,
                        "source_name": item["source_name"],
                    },
                }

                shutil.copy2(item["mp4_path"], mp4_path)
                placed_files.append(mp4_path)
                shutil.copy2(item["first_png_path"], first_thumb_path)
                placed_files.append(first_thumb_path)
                shutil.copy2(item["last_png_path"], last_thumb_path)
                placed_files.append(last_thumb_path)

                st_path = store.save_imported_segment(folder, entry, waveform_tensor)
                placed_files.append(st_path)

                staged.append({
                    "box_id": box_id,
                    "seed": int(seed),
                    "item": item,
                    "entry": entry,
                    "now": now,
                    "has_existing": bool(existing),
                })

            # Phase 2: Archive any replaced boxes and commit manifest.json once for all clips.
            for st in staged:
                if st["has_existing"]:
                    store.archive_box(folder, manifest, st["box_id"], st["now"])
            for st in staged:
                manifest["segments"].append(st["entry"])
            manifest["segments"].sort(key=lambda seg: int(seg.get("index", 0)))
            store.write_manifest(folder, manifest)
        except BaseException:
            archived_relatives = [
                t["folder"]
                for t in (manifest.get("takes") or [])[takes_before:]
                if isinstance(t, dict) and t.get("folder")
            ]
            if archived_relatives:
                store.restore_takes(folder, archived_relatives)
            for path in placed_files:
                try:
                    if os.path.exists(path):
                        os.remove(path)
                except OSError:
                    pass
            for stem_name in placed_stems:
                store.remove_stem_files(folder, stem_name)
            raise

        for st in staged:
            item = st["item"]
            registered_clips.append(
                {
                    "box_id": st["box_id"],
                    "seed": st["seed"],
                    "frames": int(item["frames"]),
                    "fps": int(item["fps"]),
                    "width": int(item["width"]),
                    "height": int(item["height"]),
                    "audio_ticks": int(item["audio_ticks"]),
                    "audio_sample_rate": int(item["audio_sample_rate"]),
                    "source_name": item["source_name"],
                    "sample_demo": True,
                    "entry": st["entry"],
                }
            )

    return {
        "ok": True,
        "cached": bool(was_cached),
        "sample_demo": True,
        "clips": registered_clips,
    }
