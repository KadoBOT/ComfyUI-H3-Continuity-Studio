"""CPU-only PyAV video probing, CFR 24fps normalization, immutable segment ingestion, and sidecar latent cache."""

import datetime
import hashlib
import math
import os
import struct
import tempfile
import threading

import av
import numpy as np
import torch
from PIL import Image
from safetensors import SafetensorError, safe_open
from safetensors.torch import save_file

from comfy_api.latest._input_impl.video_types import set_video_color_properties, video_stream_color_space

from . import media, nodes as continuity, store, timing
from .timing import FPS

IMPORT_MAX_BYTES = 2 * 1024 * 1024 * 1024
IMPORTED_MAX_FRAMES = 144000
LATENT_CACHE_DIR = ".latent_cache"

_MIN_DIM = 32
_MAX_DIM = 16384
_FAST_COPY_FORMATS = frozenset({"mp4", "mov", "m4v", "m4a"})
_FAST_COPY_CODECS = frozenset({"h264", "hevc"})
_FAST_COPY_FPS = (24, 48, 72)
_STANDARD_AUDIO_RATES = frozenset({22050, 24000, 32000, 44100, 48000})
_VFR_DELTA_TOLERANCE = 0.02

_CREATED_LOCK = threading.Lock()
_LAST_CREATED = None


def _snap32(value: float) -> int:
    snapped = int(math.floor(float(value) / 32.0 + 0.5)) * 32
    return max(_MIN_DIM, min(_MAX_DIM, snapped))


def recommended_timeline_size(width: int, height: int, max_long_edge: int = 1344) -> tuple[int, int]:
    """Return an H3-friendly multiple-of-32 `(width, height)` preserving aspect ratio within `max_long_edge`."""
    w, h = int(width), int(height)
    if w <= 0 or h <= 0:
        raise ValueError(f"Video dimensions must be positive, got {width}x{height}")
    fw, fh = float(w), float(h)
    if max_long_edge and max(fw, fh) > float(max_long_edge):
        scale = float(max_long_edge) / max(fw, fh)
        fw *= scale
        fh *= scale
    return _snap32(fw), _snap32(fh)


def _canonical_ccw_degrees(degrees: float) -> int:
    return (int(round(float(degrees) / 90.0)) * 90) % 360


def _parse_display_matrix_ccw(raw_bytes: bytes) -> int | None:
    if len(raw_bytes) < 36:
        return None
    m = struct.unpack("<9i", raw_bytes[:36])
    s0 = math.hypot(m[0] / 65536.0, m[3] / 65536.0)
    s1 = math.hypot(m[1] / 65536.0, m[4] / 65536.0)
    if s0 <= 1e-6 or s1 <= 1e-6:
        return None
    deg = -math.degrees(math.atan2((m[1] / 65536.0) / s1, (m[0] / 65536.0) / s0))
    return _canonical_ccw_degrees(deg)


def _detect_rotation_ccw(stream, first_frame) -> int:
    """Detect canonical counter-clockwise upright rotation in `{0, 90, 180, 270}`."""
    rot = getattr(first_frame, "rotation", None)
    if rot is not None and int(rot) != 0:
        return _canonical_ccw_degrees(rot)
    side_data = getattr(first_frame, "side_data", None)
    if side_data is not None:
        dm = side_data.get("DISPLAYMATRIX") if hasattr(side_data, "get") else None
        if dm is not None:
            parsed = _parse_display_matrix_ccw(bytes(dm))
            if parsed:
                return parsed
    meta = getattr(stream, "metadata", None) or {}
    raw_rotate = meta.get("rotate")
    if raw_rotate is not None:
        try:
            cw = float(raw_rotate)
            if abs(cw) > 1e-3:
                return _canonical_ccw_degrees(-cw)
        except (TypeError, ValueError):
            pass
    return 0


def _rotate_array(arr: np.ndarray, rotation_ccw: int) -> np.ndarray:
    k = (int(rotation_ccw) // 90) % 4
    if k == 0:
        return arr
    return np.ascontiguousarray(np.rot90(arr, k=k, axes=(0, 1)))


def probe_video(path: str) -> dict:
    """Inspect a video file with PyAV and decide fast-copy vs CFR 24fps normalization eligibility."""
    if not path or not os.path.isfile(path):
        raise ValueError(f"Video file does not exist: {path!r}")
    if os.path.getsize(path) <= 0:
        raise ValueError("Video file is empty.")

    try:
        with av.open(path) as container:
            if not container.streams.video:
                raise ValueError("File contains no video stream.")
            vstream = container.streams.video[0]
            first_frame = None
            for frame in container.decode(vstream):
                first_frame = frame
                break
            if first_frame is None:
                raise ValueError("Video file has no decodable video frames.")

            raw_width = int(first_frame.width or vstream.width or 0)
            raw_height = int(first_frame.height or vstream.height or 0)
            rotation_ccw = _detect_rotation_ccw(vstream, first_frame)
            if rotation_ccw in (90, 270):
                width, height = raw_height, raw_width
            else:
                width, height = raw_width, raw_height
            if width < _MIN_DIM or height < _MIN_DIM:
                raise ValueError(f"Video resolution {width}x{height} is smaller than minimum {_MIN_DIM}x{_MIN_DIM}.")

            format_names = {part.strip().lower() for part in (container.format.name or "").split(",") if part.strip()}
            is_mp4_mov = bool(format_names & _FAST_COPY_FORMATS)
            codec_name = (vstream.codec_context.name or "").lower()
            color_space = video_stream_color_space(vstream) or "sRGB"
            has_b_frames = bool(getattr(vstream.codec_context, "has_b_frames", False))
            avg_rate = float(vstream.average_rate) if vstream.average_rate else 0.0
            guessed_rate = float(vstream.guessed_rate) if vstream.guessed_rate else 0.0
            time_base = float(vstream.time_base) if vstream.time_base else 0.0
            stream_duration = (
                float(vstream.duration) * time_base
                if (vstream.duration and vstream.duration > 0 and time_base > 0)
                else 0.0
            )
            container_duration = (
                float(container.duration) / float(av.time_base)
                if (container.duration and container.duration > 0)
                else 0.0
            )
            has_audio = len(container.streams.audio) > 0
            audio_sample_rate = (
                int(container.streams.audio[0].rate)
                if (has_audio and container.streams.audio[0].rate)
                else None
            )
            audio_channels = (
                int(container.streams.audio[0].channels)
                if (has_audio and container.streams.audio[0].channels)
                else 0
            )
    except ValueError:
        raise
    except (av.error.FFmpegError, OSError) as exc:
        raise ValueError(f"Could not read video file: {exc}") from exc

    # Separate demux pass cleanly inspects every video packet's PTS/DTS for B-frames and VFR.
    packet_count = 0
    pts_values = []
    missing_pts = False
    prev_pts = None
    last_pkt_duration = 0
    try:
        with av.open(path) as container:
            vstream = container.streams.video[0]
            if getattr(vstream.codec_context, "has_b_frames", False):
                has_b_frames = True
            for pkt in container.demux(vstream):
                if pkt.size == 0:
                    continue
                packet_count += 1
                if pkt.pts is None:
                    missing_pts = True
                    continue
                if pkt.dts is not None and pkt.pts != pkt.dts:
                    has_b_frames = True
                if prev_pts is not None and pkt.pts <= prev_pts:
                    has_b_frames = True
                prev_pts = pkt.pts
                pts_values.append(int(pkt.pts))
                if pkt.duration and pkt.duration > 0:
                    last_pkt_duration = int(pkt.duration)
    except (av.error.FFmpegError, OSError) as exc:
        raise ValueError(f"Could not inspect video packets: {exc}") from exc

    if packet_count <= 0:
        raise ValueError("Video stream contains no packets.")

    sorted_pts = sorted(pts_values)
    deltas = [b - a for a, b in zip(sorted_pts, sorted_pts[1:]) if b > a]
    median_delta = float(np.median(deltas)) if deltas else 0.0
    is_vfr = missing_pts
    if len(deltas) >= 2:
        if median_delta <= 0.0:
            is_vfr = True
        else:
            tol = max(1.0, _VFR_DELTA_TOLERANCE * median_delta)
            if any(abs(d - median_delta) > tol for d in deltas):
                is_vfr = True

    measured_fps = (1.0 / (median_delta * time_base)) if (median_delta > 0.0 and time_base > 0.0) else 0.0
    source_fps = avg_rate if avg_rate > 0.0 else (guessed_rate if guessed_rate > 0.0 else (measured_fps or float(FPS)))

    pts_duration = 0.0
    if sorted_pts and time_base > 0.0:
        tail_ticks = (
            float(last_pkt_duration)
            if last_pkt_duration > 0
            else (median_delta if median_delta > 0.0 else (1.0 / (source_fps * time_base) if source_fps > 0 else 0.0))
        )
        pts_duration = ((sorted_pts[-1] - sorted_pts[0]) + tail_ticks) * time_base

    if pts_duration > 0.0:
        duration = pts_duration
    elif stream_duration > 0.0:
        duration = stream_duration
    elif container_duration > 0.0:
        duration = container_duration
    else:
        duration = packet_count / max(source_fps, 1.0)

    exact_h3_fps = None
    for candidate in _FAST_COPY_FPS:
        if abs(source_fps - candidate) <= 0.01:
            if measured_fps <= 0.0 or abs(measured_fps - candidate) <= 0.05:
                exact_h3_fps = candidate
                break

    fast_copy_eligible = (
        is_mp4_mov
        and codec_name in _FAST_COPY_CODECS
        and rotation_ccw == 0
        and not has_b_frames
        and not is_vfr
        and exact_h3_fps in _FAST_COPY_FPS
        and (packet_count % (exact_h3_fps // FPS) == 0)
        and (width % 2 == 0)
        and (height % 2 == 0)
    )

    return {
        "raw_width": raw_width,
        "raw_height": raw_height,
        "width": width,
        "height": height,
        "rotation_ccw": rotation_ccw,
        "codec": codec_name,
        "color_space": color_space,
        "source_fps": source_fps,
        "exact_h3_fps": exact_h3_fps,
        "packet_count": packet_count,
        "duration": duration,
        "median_frame_duration": (median_delta * time_base) if (median_delta > 0.0 and time_base > 0.0) else (1.0 / max(source_fps, 1.0)),
        "has_b_frames": has_b_frames,
        "is_vfr": is_vfr,
        "is_mp4_mov": is_mp4_mov,
        "has_audio": has_audio,
        "audio_sample_rate": audio_sample_rate,
        "audio_channels": audio_channels,
        "fast_copy_eligible": fast_copy_eligible,
    }


def _decode_audio_raw(path: str) -> tuple[torch.Tensor | None, int | None]:
    """Decode the first audio stream to planar float32 `[C, S]` (mono or stereo) at a standard AAC sample rate."""
    with av.open(path) as container:
        if not container.streams.audio:
            return None, None
        astream = container.streams.audio[0]
        src_rate = int(astream.rate or 48000)
        target_rate = src_rate if src_rate in _STANDARD_AUDIO_RATES else 48000
        src_ch = int(astream.channels or 2)
        out_ch = 1 if src_ch == 1 else 2
        out_layout = "mono" if out_ch == 1 else "stereo"
        resampler = av.audio.resampler.AudioResampler(format="fltp", layout=out_layout, rate=target_rate)

        chunks = []
        for frame in container.decode(astream):
            for resampled in resampler.resample(frame):
                arr = np.asarray(resampled.to_ndarray(), dtype=np.float32)
                if arr.ndim == 1:
                    arr = arr[None, :]
                if arr.shape[1] > 0:
                    chunks.append(arr[:out_ch])
        for resampled in resampler.resample(None):
            arr = np.asarray(resampled.to_ndarray(), dtype=np.float32)
            if arr.ndim == 1:
                arr = arr[None, :]
            if arr.shape[1] > 0:
                chunks.append(arr[:out_ch])

    if not chunks:
        return None, None
    merged = np.ascontiguousarray(np.concatenate(chunks, axis=1), dtype=np.float32)
    if merged.shape[1] == 0:
        return None, None
    return torch.from_numpy(merged), target_rate


def _fit_waveform_to_frames(waveform: torch.Tensor | None, sample_rate: int | None, played_24fps: int) -> tuple[torch.Tensor | None, int | None]:
    if waveform is None or not sample_rate:
        return None, None
    target_samples = timing.sample_at_frame(played_24fps, sample_rate)
    if target_samples <= 0:
        return None, None
    cur = waveform.shape[1]
    if cur < target_samples:
        waveform = torch.nn.functional.pad(waveform, (0, target_samples - cur))
    elif cur > target_samples:
        waveform = waveform[:, :target_samples].contiguous()
    return waveform.float().contiguous(), int(sample_rate)


def _extract_last_frame_rgb(path: str, rotation_ccw: int = 0) -> np.ndarray:
    """Decode the last video frame as an upright RGB uint8 array, using a tail seek on longer videos."""
    last = None
    with av.open(path) as container:
        vstream = container.streams.video[0]
        if vstream.duration and vstream.time_base:
            dur_sec = float(vstream.duration * vstream.time_base)
            if dur_sec > 3.0:
                try:
                    seek_pts = max(0, int((dur_sec - 2.0) / float(vstream.time_base)))
                    container.seek(seek_pts, stream=vstream, backward=True)
                except (av.error.FFmpegError, ValueError):
                    pass
        for frame in container.decode(vstream):
            last = frame

    if last is None:
        with av.open(path) as container:
            vstream = container.streams.video[0]
            for frame in container.decode(vstream):
                last = frame

    if last is None:
        raise ValueError(f"Could not decode last frame from {os.path.basename(path)}")
    return _rotate_array(last.to_ndarray(format="rgb24"), rotation_ccw)


def _to_uint8_rgb(arr: np.ndarray, hdr: bool) -> np.ndarray:
    if not hdr:
        return np.ascontiguousarray(arr, dtype=np.uint8)
    return np.ascontiguousarray((arr.astype(np.float32) * (255.0 / 65535.0)).round().clip(0, 255), dtype=np.uint8)


def _normalize_to_cfr_mp4(
    source_path: str,
    out_mp4_path: str,
    probe: dict,
    *,
    raw_audio: tuple[torch.Tensor | None, int | None],
    crf: int = 18,
    preset: str = "veryfast",
) -> tuple[dict, int, torch.Tensor | None, int | None, np.ndarray]:
    """Decode, rotate upright, pad odd dims, and PTS-resample onto CFR 24fps MP4 (max_b_frames=0)."""
    rotation_ccw = int(probe["rotation_ccw"])
    upright_w, upright_h = int(probe["width"]), int(probe["height"])
    pad_w, pad_h = upright_w % 2, upright_h % 2
    out_w, out_h = upright_w + pad_w, upright_h + pad_h
    color_space = probe["color_space"]
    hdr = color_space in ("HDR", "HDR PQ")
    codec_name = "HEVC" if hdr else "H.264"
    pix_in_fmt = "rgb48le" if hdr else "rgb24"

    raw_wave, raw_sr = raw_audio
    encoded_frames = 0
    last_rgb = None

    with av.open(source_path) as src_c, av.open(out_mp4_path, mode="w") as dst_c:
        src_v = src_c.streams.video[0]
        dst_v = media._add_video_stream(dst_c, FPS, out_w, out_h, crf, color_space=color_space, codec=codec_name, preset=preset)
        dst_a = media._add_audio_stream(dst_c, raw_wave, raw_sr) if (raw_wave is not None and raw_sr) else None

        time_base = float(src_v.time_base) if src_v.time_base else 0.0
        fallback_dt = 1.0 / max(float(probe["source_fps"] or FPS), 1.0)

        def _prep_rgb(frame):
            arr = _rotate_array(frame.to_ndarray(format=pix_in_fmt), rotation_ccw)
            if pad_h or pad_w:
                arr = np.pad(arr, ((0, pad_h), (0, pad_w), (0, 0)), mode="edge")
            return np.ascontiguousarray(arr)

        def _emit(arr):
            nonlocal encoded_frames, last_rgb
            if encoded_frames >= IMPORTED_MAX_FRAMES:
                raise ValueError(f"Imported video exceeds maximum length of {IMPORTED_MAX_FRAMES} frames.")
            vf = av.VideoFrame.from_ndarray(arr, format=pix_in_fmt)
            vf = vf.reformat(
                width=out_w,
                height=out_h,
                format=dst_v.pix_fmt,
                dst_colorspace=dst_v.codec_context.colorspace,
            )
            set_video_color_properties(vf, color_space)
            dst_c.mux(dst_v.encode(vf))
            encoded_frames += 1
            last_rgb = arr

        origin_sec = None
        prev_arr = None
        prev_t = 0.0
        last_frame_dur = 0.0
        decoded_idx = 0

        for frame in src_c.decode(src_v):
            if frame.pts is not None and time_base > 0.0:
                pts_sec = float(frame.pts) * time_base
            else:
                pts_sec = decoded_idx * fallback_dt
            decoded_idx += 1

            if origin_sec is None:
                origin_sec = pts_sec
            curr_t = max(0.0, pts_sec - origin_sec)
            if frame.duration and frame.duration > 0 and time_base > 0.0:
                last_frame_dur = float(frame.duration) * time_base
            curr_arr = _prep_rgb(frame)

            if prev_arr is None:
                prev_arr = curr_arr
                prev_t = curr_t
                continue

            if curr_t < prev_t:
                curr_t = prev_t

            while (encoded_frames / float(FPS)) <= curr_t:
                target_t = encoded_frames / float(FPS)
                if abs(target_t - prev_t) <= abs(curr_t - target_t):
                    _emit(prev_arr)
                else:
                    _emit(curr_arr)

            prev_arr = curr_arr
            prev_t = curr_t

        if prev_arr is None:
            raise ValueError("Video file yielded no decodable frames during normalization.")

        tail_dur = last_frame_dur if last_frame_dur > 0.0 else float(probe.get("median_frame_duration") or fallback_dt)
        measured_end = prev_t + tail_dur
        if decoded_idx == 1 and probe["duration"] > measured_end:
            end_sec = float(probe["duration"])
        else:
            end_sec = measured_end
        target_frames = max(1, int(round(end_sec * FPS)))
        if target_frames > IMPORTED_MAX_FRAMES:
            raise ValueError(f"Imported video exceeds maximum length of {IMPORTED_MAX_FRAMES} frames.")

        while encoded_frames < target_frames:
            _emit(prev_arr)

        dst_c.mux(dst_v.encode(None))
        waveform, audio_sr = _fit_waveform_to_frames(raw_wave, raw_sr, encoded_frames)
        if dst_a is not None and waveform is not None:
            media._mux_audio(dst_c, dst_a, waveform, audio_sr)

    video_meta = {
        "file": os.path.basename(out_mp4_path),
        "frames": encoded_frames,
        "fps": FPS,
        "width": out_w,
        "height": out_h,
        "color_space": color_space,
        "codec": codec_name,
    }
    return video_meta, encoded_frames, waveform, audio_sr, _to_uint8_rgb(last_rgb, hdr)


def _next_created(manifest: dict) -> tuple[datetime.datetime, str]:
    """Generate a strictly monotonic, microsecond-precision timestamp unique within `manifest`."""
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


def _save_png_atomic(path: str, rgb_uint8: np.ndarray) -> None:
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=folder, prefix=f".{os.path.basename(path)}.", suffix=".tmp.png")
    os.close(fd)
    try:
        Image.fromarray(rgb_uint8, mode="RGB").save(tmp_path)
        store._replace_with_retry(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def ingest_video(
    folder: str,
    source_path: str,
    box_id: str,
    source_name: str,
    *,
    seed: int = 0,
    crf: int = 18,
    preset: str = "veryfast",
) -> dict:
    """Ingest an external video into `folder` as a first-class immutable imported segment.

    Fast-copies clean 24/48/72fps H.264/HEVC MP4/MOV streams (0 B-frames, 0 rotation, even dims)
    and normalizes all other footage (VFR, B-frames, rotation, odd dims, non-MP4) to CFR 24fps MP4.
    Relinking an existing `box_id` archives the prior segment via `store.archive_box`.
    """
    if not box_id or not isinstance(box_id, str):
        raise ValueError("box_id must be a non-empty string.")
    display_name = (source_name or os.path.basename(source_path) or "imported.mp4").strip()

    # Validate before creating or touching anything inside `folder`.
    probe = probe_video(source_path)
    est_frames = max(1, int(round(probe["duration"] * FPS)))
    if est_frames > IMPORTED_MAX_FRAMES:
        raise ValueError(f"Imported video exceeds maximum length of {IMPORTED_MAX_FRAMES} frames.")

    os.makedirs(folder, exist_ok=True)
    fd, staged_mp4 = tempfile.mkstemp(dir=folder, prefix=".import_", suffix=".tmp.mp4")
    os.close(fd)

    try:
        raw_audio = _decode_audio_raw(source_path) if probe["has_audio"] else (None, None)
        if probe["fast_copy_eligible"]:
            normalized = False
            video_fps = int(probe["exact_h3_fps"])
            mult = video_fps // FPS
            played_24fps = max(1, int(probe["packet_count"]) // mult)
            if played_24fps > IMPORTED_MAX_FRAMES:
                raise ValueError(f"Imported video exceeds maximum length of {IMPORTED_MAX_FRAMES} frames.")
            waveform, audio_sr = _fit_waveform_to_frames(raw_audio[0], raw_audio[1], played_24fps)
            video_meta = media.stream_copy_video_with_audio(
                source_path,
                staged_mp4,
                audio=(waveform, audio_sr) if (waveform is not None and audio_sr) else None,
                max_frames=played_24fps * mult,
            )
            last_rgb = _extract_last_frame_rgb(source_path, rotation_ccw=0)
        else:
            normalized = True
            video_meta, played_24fps, waveform, audio_sr, last_rgb = _normalize_to_cfr_mp4(
                source_path,
                staged_mp4,
                probe,
                raw_audio=raw_audio,
                crf=crf,
                preset=preset,
            )

        out_w = int(video_meta["width"])
        out_h = int(video_meta["height"])
        out_fps = video_meta["fps"]

        with continuity.sequence_lock(folder):
            manifest = store.load_manifest(folder)
            now, created = _next_created(manifest)

            existing = [seg for seg in manifest["segments"] if store.box_of(seg) == box_id]
            existing_index = int(existing[0]["index"]) if existing else None
            if existing:
                store.archive_box(folder, manifest, box_id, now)

            if existing_index is not None:
                next_index = existing_index
            else:
                next_index = max((int(seg.get("index", 0)) for seg in manifest["segments"]), default=0) + 1

            stem_name = store.free_stem(folder, manifest, next_index)
            mp4_filename = f"{stem_name}.mp4"
            mp4_path = os.path.join(folder, mp4_filename)
            thumb_path = os.path.join(folder, f"{stem_name}_last.png")

            entry = {
                "index": next_index,
                "stem": stem_name,
                "frames": int(played_24fps),
                "played": int(played_24fps),
                "context_frames": 0,
                "carried_audio": False,
                "imported": True,
                "has_latents": False,
                "source_name": display_name,
                "source_fps": round(float(probe["source_fps"]), 4),
                "created": created,
                "video": {
                    "file": mp4_filename,
                    "frames": int(video_meta["frames"]),
                    "fps": out_fps,
                    "width": out_w,
                    "height": out_h,
                    "color_space": video_meta["color_space"],
                    "codec": video_meta["codec"],
                },
                "timeline": {
                    "box": box_id,
                    "seed": int(seed),
                    "imported": True,
                    "source_name": display_name,
                },
            }
            if audio_sr is not None and waveform is not None:
                entry["audio_sample_rate"] = int(audio_sr)

            placed_files = []
            try:
                store._replace_with_retry(staged_mp4, mp4_path)
                staged_mp4 = None
                placed_files.append(mp4_path)

                _save_png_atomic(thumb_path, last_rgb)
                placed_files.append(thumb_path)

                st_path = store.save_imported_segment(folder, entry, waveform)
                placed_files.append(st_path)

                manifest["segments"].append(entry)
                manifest["segments"].sort(key=lambda seg: int(seg.get("index", 0)))
                store.write_manifest(folder, manifest)
            except Exception:
                for path in placed_files:
                    try:
                        if os.path.exists(path):
                            os.remove(path)
                    except OSError:
                        pass
                raise
    finally:
        if staged_mp4 and os.path.exists(staged_mp4):
            try:
                os.remove(staged_mp4)
            except OSError:
                pass

    return {
        "ok": True,
        "box_id": box_id,
        "entry": entry,
        "frames": int(played_24fps),
        "width": out_w,
        "height": out_h,
        "fps": out_fps,
        "has_audio": waveform is not None,
        "audio_sample_rate": int(audio_sr) if (waveform is not None and audio_sr is not None) else None,
        "normalized": normalized,
        "recommended_size": list(recommended_timeline_size(out_w, out_h)),
    }


def latent_cache_path(seq_folder: str, created: str, width: int, height: int) -> str:
    """Path to the disposable sidecar VAE cache file for `(created, width, height)`."""
    if not created:
        raise ValueError("Segment entry is missing 'created' timestamp for latent cache key.")
    digest = hashlib.sha1(str(created).encode("utf-8")).hexdigest()[:16]
    return os.path.join(seq_folder, LATENT_CACHE_DIR, f"{digest}_{int(width)}x{int(height)}.safetensors")


def save_cached_latents(
    seq_folder: str,
    entry: dict,
    width: int,
    height: int,
    video: torch.Tensor,
    audio: torch.Tensor,
    padded_frames: int,
) -> str:
    """Atomically store lazily encoded `(video, audio)` latents in `.latent_cache/` without mutating `<stem>.safetensors`."""
    created = (entry or {}).get("created")
    path = latent_cache_path(seq_folder, created, width, height)
    cache_dir = os.path.dirname(path)
    os.makedirs(cache_dir, exist_ok=True)
    tensors = {
        "video": video.contiguous().cpu(),
        "audio": audio.contiguous().cpu(),
    }
    metadata = {
        "created": str(created),
        "played": str(int(store.played_frames(entry))),
        "padded_frames": str(int(padded_frames)),
        "width": str(int(width)),
        "height": str(int(height)),
    }
    fd, tmp_path = tempfile.mkstemp(dir=cache_dir, prefix=".cache.", suffix=".tmp")
    os.close(fd)
    try:
        save_file(tensors, tmp_path, metadata=metadata)
        store._replace_with_retry(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return path


def load_cached_latents(
    seq_folder: str,
    entry: dict,
    width: int,
    height: int,
) -> tuple[torch.Tensor, torch.Tensor, int] | None:
    """Load `(video, audio, padded_frames)` from `.latent_cache/`, or return `None` on miss/mismatch."""
    created = (entry or {}).get("created") if isinstance(entry, dict) else None
    if not created:
        return None
    path = latent_cache_path(seq_folder, created, width, height)
    if not os.path.isfile(path):
        return None
    try:
        with safe_open(path, framework="pt") as f:
            meta = f.metadata() or {}
            if (
                meta.get("created") != str(created)
                or int(meta.get("width", -1)) != int(width)
                or int(meta.get("height", -1)) != int(height)
                or int(meta.get("played", -1)) != int(store.played_frames(entry))
            ):
                return None
            padded_frames = int(meta["padded_frames"])
            video = f.get_tensor("video").clone()
            audio = f.get_tensor("audio").clone()
            return video, audio, padded_frames
    except (OSError, KeyError, ValueError, SafetensorError):
        return None
