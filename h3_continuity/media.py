"""Segment videos and full-movie assembly with PyAV."""

import bisect
import contextlib
import datetime
import json
import math
import os
import tempfile
import time
import uuid
from fractions import Fraction

import av
import numpy as np
import torch

try:
    from comfy_api.latest._input_impl.video_types import set_video_color_properties, video_stream_color_space
except ImportError:
    def set_video_color_properties(*_args, **_kwargs):
        return None

    def video_stream_color_space(*_args, **_kwargs):
        return None

from . import atomic_io, store
from .timing import AUDIO_TICKS_PER_SECOND, audio_tail_start, sample_at_frame, ticks_for_frames
from .delivery import (
    ASPECT_PRESETS,
    AUDIO_FORMATS,
    AUDIO_ROUTING_MODES,
    CONTAINERS,
    DELIVERY_PROFILES,
    FRAMING_MODES,
    LOUDNESS_PRESETS,
    STEM_FORMATS,
    VIDEO_CODECS,
    attach_reframing_digest,
    delivery_fingerprint_key,
    encode_audio_to_stream,
    export_audio_stems,
    measure_integrated_lufs,
    measure_true_peak_dbtp,
    measure_true_peak_linear,
    mix_audio_buses,
    normalize_audio_loudness,
    probe_capabilities,
    resolve_delivery_spec,
    write_audio_file,
)

AUDIO_BIT_RATE = 192000
CROSSFADE_SECONDS = 0.1
AUDIO_ENVELOPE_RAMP_SECONDS = 0.020
AUDIO_SPLICE_CROSSFADE_MIN_SECONDS = 0.015
AUDIO_SPLICE_CROSSFADE_MAX_SECONDS = 0.025
EXIT_MOTION_THRESHOLD = 3.5
OVERLAP_EXPOSURE_GAIN_MIN = 0.88
OVERLAP_EXPOSURE_GAIN_MAX = 1.12
OVERLAP_EXPOSURE_DECAY_SECONDS = 1.0
OVERLAP_MAX_ALIGNED_MAD = 0.12
OVERLAP_MAX_RAW_MAD = 0.25
_BT709 = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
_BT2020 = np.array([0.2627, 0.6780, 0.0593], dtype=np.float32)
_CANCEL_CHECK_INTERVAL = 16
_SEQUENTIAL_READ_MAX_FRAME = 48
_SEEK_CLUSTER_GAP = 48
_CLUSTER_SEEK_OVERHEAD_FRAMES = 4


def _layout(channels):
    return "mono" if channels == 1 else "stereo"


def window_at_fps(first, count, fps):
    """A window of `count` frames from `first` on the 24 fps timeline, as frame numbers in a video saved at `fps`
    (interpolated segments hold more frames per timeline frame). Both ends are rounded, so rounding never accumulates."""
    if not fps or fps == 24:
        return first, count
    start = round(first * fps / 24)
    return start, max(1, round((first + count) * fps / 24) - start)


def fit_frame_count(images, count):
    """Drop extra frames or repeat the last one so `images` has exactly `count` frames."""
    if images.shape[0] >= count:
        return images[:count]
    return torch.cat([images, images[-1:].expand(count - images.shape[0], -1, -1, -1)])


def _fps_multiplier(fps):
    """Integer interpolation factor relative to 24 fps when `fps` is an integer multiple of 24, else 1."""
    if not fps or float(fps) <= 24.0 + 1e-3:
        return 1
    ratio = float(fps) / 24.0
    nearest = round(ratio)
    return max(1, nearest) if abs(ratio - nearest) < 1e-2 else 1


def _native_tail_indices(count, fps, tail_frames=6):
    """Up to `tail_frames` frame indices spaced on the 24 fps clock at the end of a `count`-frame clip at `fps`
    (skipping trailing duplicate padding frames on integer-multiplied streams such as 48/72 fps)."""
    if count <= 1:
        return list(range(count))
    rate = float(fps or 24.0)
    mult = _fps_multiplier(rate)
    if mult > 1:
        return list(range(0, count, mult))[-tail_frames:]
    if rate > 24.0 + 1e-3:
        total_24 = max(2, int(round(count * 24.0 / rate)))
        start_24 = max(0, total_24 - tail_frames)
        return [min(count - 1, int(round(i * rate / 24.0))) for i in range(start_24, total_24)]
    return list(range(max(0, count - tail_frames), count))


def exit_motion_score(images, fps=24.0, tail_frames=6):
    """Median block-averaged luma frame diff (0..255 scale) over the last ~`tail_frames` native-24fps frames."""
    if images is None:
        return 0.0
    count = int(images.shape[0]) if hasattr(images, "shape") else len(images)
    if count < 2:
        return 0.0
    indices = _native_tail_indices(count, fps, tail_frames)
    if len(indices) < 2:
        return 0.0
    if isinstance(images, torch.Tensor):
        sample = images[indices, ..., :3].detach().float().cpu().numpy()
        scale = 255.0 if float(sample.max()) <= 1.0 + 1e-6 else 1.0
        sample = sample * scale
    else:
        arr = np.asarray([images[i] for i in indices], dtype=np.float32)[..., :3]
        raw_dtype = np.asarray(images[indices[0]]).dtype
        scale = 255.0 if (np.issubdtype(raw_dtype, np.floating) and float(arr.max()) <= 1.0 + 1e-6) else 1.0
        sample = arr * scale
    luma = sample @ _BT709 if sample.shape[-1] >= 3 else sample[..., 0]
    h, w = luma.shape[1], luma.shape[2]
    k = max(1, w // 240)
    bh, bw = max(1, h // k) * k, max(1, w // k) * k
    small = (luma[:, :bh, :bw].reshape(luma.shape[0], bh // k, k, bw // k, k).mean(axis=(2, 4))
             if bh <= h and bw <= w else luma)
    steps = np.abs(np.diff(small, axis=0)).mean(axis=(1, 2))
    return float(np.median(steps)) if len(steps) else 0.0


def read_tail_exit_motion(folder, entry, tail_frames=6):
    """Fallback exit-motion measurement directly from `entry`'s saved segment video, or None if unavailable."""
    video = (entry or {}).get("video")
    if not isinstance(video, dict) or not video.get("file"):
        return None
    path = os.path.join(folder, video["file"])
    if not os.path.isfile(path):
        return None
    try:
        fps = float(video.get("fps") or 24.0)
        count = int(video.get("frames") or 0) or _source_frames(path, 0, None)
        if count < 2:
            return 0.0
        indices = _native_tail_indices(count, fps, tail_frames)
        if len(indices) < 2:
            return 0.0
        found = read_frames(path, indices)
        frames = np.stack([found[i] for i in indices], axis=0)
        return exit_motion_score(frames, fps=24.0, tail_frames=len(frames))
    except (OSError, ValueError, av.error.FFmpegError):
        return None


# Delivery codecs of saved videos. H.264 plays everywhere; HEVC (Main10 for HDR, tagged hvc1) is what phones
# decode in hardware for 10-bit HDR and what Apple players need to show HLG. Mezzanine codecs (ProRes 422,
# ProRes 422 HQ, DNxHR, FFV1) are supported for full-timeline delivery and continuous latent export.
CODECS = {cid: spec["encoder"] for cid, spec in VIDEO_CODECS.items()}
CODEC_OF_STREAM = {
    "h264": "H.264",
    "hevc": "HEVC",
    "prores": "ProRes 422 HQ",
    "dnxhd": "DNxHR",
    "ffv1": "FFV1",
}


def video_codec(path):
    """The CODECS name of the video at `path`; H.264 for anything else."""
    with av.open(path) as container:
        return CODEC_OF_STREAM.get(container.streams.video[0].codec_context.name, "H.264")


def _export_encoder_threads() -> int:
    """Cap CPU threads used by background video exports so ComfyUI's event loop and GPU worker stay responsive."""
    return min(4, max(1, (os.cpu_count() or 4) // 2))


def _proxy_encoder_threads() -> int:
    """Cap CPU threads per on-demand proxy transcode so concurrent proxy jobs do not oversubscribe the host."""
    return min(2, _export_encoder_threads())


def _is_high_bit_depth_pix_fmt(pix_fmt) -> bool:
    """Return True when `pix_fmt` (format name or `av.VideoFormat`) has any component wider than 8 bits."""
    if not pix_fmt:
        return False
    try:
        fmt = pix_fmt if isinstance(pix_fmt, av.VideoFormat) else av.VideoFormat(pix_fmt)
    except (TypeError, ValueError):
        return False
    return any(component.bits > 8 for component in fmt.components)


def _add_video_stream(container, fps, width, height, crf, color_space="sRGB", codec="H.264", preset="medium",
                      threads: int | None = None, video_bitrate: int | None = None):
    if codec not in VIDEO_CODECS:
        raise ValueError(f"Unknown video codec {codec!r}; choose one of {', '.join(VIDEO_CODECS)}.")
    spec = VIDEO_CODECS[codec]
    hdr = color_space in ("HDR", "HDR PQ")
    stream = container.add_stream(spec["encoder"], rate=Fraction(fps).limit_denominator(1001))
    stream.width, stream.height = width, height
    stream.pix_fmt = spec["hdr_pix_fmt"] if hdr else spec["sdr_pix_fmt"]
    set_video_color_properties(stream.codec_context, color_space)
    options = dict(spec.get("hdr_options") if hdr and spec.get("hdr_options") else spec.get("options") or {})
    if spec["supports_crf"]:
        if video_bitrate is not None:
            stream.bit_rate = int(video_bitrate)
        elif crf is not None:
            options["crf"] = str(int(crf))
        options["preset"] = preset
    if threads is not None:
        thread_count = max(1, int(threads))
        options["threads"] = str(thread_count)
    if codec == "HEVC":
        stream.codec_tag = "hvc1"
        x265_params = "log-level=error:bframes=0"
        if threads is not None:
            x265_params += f":pools={max(1, int(threads))}"
        if min(width, height) < 64 and color_space in ("HDR", "HDR PQ"):
            # libx265 10-bit AVX2 CTU-64 plane-copy kernels overrun sub-64px buffers on Windows.
            x265_params += ":asm=0"
        options["x265-params"] = x265_params
    stream.options = options
    # decode order must equal presentation order so segments can be joined by packet copy
    if codec in ("H.264", "HEVC"):
        stream.codec_context.max_b_frames = 0
    return stream


def _add_audio_stream(container, waveform, sample_rate, audio_format="aac", audio_bitrate=None):
    fmt = str(audio_format or "aac").lower()
    if fmt not in AUDIO_FORMATS:
        raise ValueError(f"Unknown audio format {fmt!r}; choose one of {', '.join(AUDIO_FORMATS)}.")
    spec = AUDIO_FORMATS[fmt]
    n_ch = waveform.shape[0] if hasattr(waveform, "shape") else len(waveform)
    stream = container.add_stream(spec["encoder"], rate=int(sample_rate), layout=_layout(n_ch))
    if fmt == "aac":
        stream.bit_rate = int(audio_bitrate) if audio_bitrate is not None else AUDIO_BIT_RATE
    elif fmt == "flac":
        stream.codec_context.format = "s32"
    return stream


def _mux_audio(container, stream, waveform, sample_rate, audio_format="aac"):
    fmt = str(audio_format or "aac").lower()
    if fmt == "aac" and hasattr(waveform, "float"):
        frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(waveform.float().cpu().numpy()), format="fltp",
                                           layout=_layout(waveform.shape[0]))
        frame.sample_rate = sample_rate
        frame.pts = 0
        container.mux(stream.encode(frame))
        container.mux(stream.encode(None))
        return
    encode_audio_to_stream(container, stream, waveform, int(sample_rate), audio_format=fmt)


def write_segment_video(path, images, fps, crf, audio=None, color_space="sRGB", size=None, codec="H.264",
                        metadata=None, check_cancel=None):
    """Encode `images` ([N, H, W, C], 0-1) with optional `audio` = (waveform [C, S], sample_rate) in `codec`
    (a CODECS name). Returns the encoded (width, height); odd sizes are padded by one edge pixel, unless
    `size` = (width, height) scales every frame to it. `metadata` ({tag: text or a JSON value}) is written as the
    file's tags the way ComfyUI's Save Video writes them, so ComfyUI loads a `workflow` tag from the dropped file."""
    if check_cancel is not None:
        check_cancel()
    height, width = images.shape[1], images.shape[2]
    pad_h, pad_w = (0, 0) if size else (height % 2, width % 2)
    out_width, out_height = size or (width + pad_w, height + pad_h)
    hdr = color_space in ("HDR", "HDR PQ")
    # Without this flag the MP4 muxer keeps only the tags it knows, such as title.
    options = {"movflags": "use_metadata_tags"} if metadata else None
    completed = False
    try:
        with av.open(path, mode="w", options=options) as container:
            for key, value in (metadata or {}).items():
                container.metadata[key] = value if isinstance(value, str) else json.dumps(value)
            video_stream = _add_video_stream(container, fps, out_width, out_height, crf, color_space, codec)
            high_bit_depth = hdr or _is_high_bit_depth_pix_fmt(video_stream.pix_fmt)
            audio_stream = _add_audio_stream(container, *audio) if audio is not None else None
            for idx, image in enumerate(images):
                if check_cancel is not None and (idx % _CANCEL_CHECK_INTERVAL == 0):
                    check_cancel()
                array = (image[..., :3].float().clamp(0, 1) * (65535 if high_bit_depth else 255)).round().cpu().numpy().astype(np.uint16 if high_bit_depth else np.uint8)
                if pad_h or pad_w:
                    array = np.pad(array, ((0, pad_h), (0, pad_w), (0, 0)), mode="edge")
                frame = av.VideoFrame.from_ndarray(array, format="rgb48le" if high_bit_depth else "rgb24")
                frame = frame.reformat(width=out_width, height=out_height, format=video_stream.pix_fmt,
                                       dst_colorspace=video_stream.codec_context.colorspace)
                set_video_color_properties(frame, color_space)
                container.mux(video_stream.encode(frame))
            if check_cancel is not None:
                check_cancel()
            container.mux(video_stream.encode(None))
            if audio_stream is not None:
                if check_cancel is not None:
                    check_cancel()
                _mux_audio(container, audio_stream, *audio)
        completed = True
    finally:
        if not completed and path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass
    return out_width, out_height


def _default_rgb24_converter(frame):
    return frame.to_ndarray(format="rgb24")


def _build_video_pts_index(container, video_stream=None):
    """Build a presentation-order PTS and keyframe index without decoding.

    Returns `(video_stream, sorted_pts, pts_to_index, kf_pts, kf_dts)` or `None` if the container cannot
    be indexed cleanly (non-keyframe start, leading RASL B-frames, missing/duplicate/discarded/corrupt PTS,
    unexpected 0-byte coded packets, or demux error).
    """
    av_error = getattr(getattr(av, "error", None), "FFmpegError", None)
    index_errors = (
        (av_error, OSError, ValueError, RuntimeError)
        if isinstance(av_error, type)
        else (OSError, ValueError, RuntimeError)
    )
    try:
        if video_stream is None:
            video_streams = getattr(getattr(container, "streams", None), "video", None)
            if not video_streams:
                return None
            video_stream = video_streams[0]
        pts_list = []
        keyframes = []
        first_kf_pts = None
        for packet in container.demux(video_stream):
            if packet.dts is None and packet.pts is None and getattr(packet, "size", 0) == 0:
                continue
            if packet.pts is None or getattr(packet, "size", 1) == 0:
                return None
            if getattr(packet, "is_discard", False) or getattr(packet, "is_corrupt", False):
                return None
            pkt_pts = int(packet.pts)
            is_kf = bool(getattr(packet, "is_keyframe", False))
            if first_kf_pts is None:
                if not is_kf:
                    return None
                first_kf_pts = pkt_pts
            elif pkt_pts < first_kf_pts:
                return None
            pts_list.append(pkt_pts)
            if is_kf:
                pkt_dts = int(packet.dts) if packet.dts is not None else pkt_pts
                keyframes.append((pkt_pts, pkt_dts))
    except index_errors:
        return None
    if not pts_list or not keyframes:
        return None
    sorted_pts = sorted(pts_list)
    pts_to_index = {}
    for idx, pts in enumerate(sorted_pts):
        if pts in pts_to_index:
            return None
        pts_to_index[pts] = idx
    keyframes.sort(key=lambda item: item[0])
    kf_pts = [item[0] for item in keyframes]
    kf_dts = [item[1] for item in keyframes]
    return video_stream, sorted_pts, pts_to_index, kf_pts, kf_dts


def _should_use_sequential(
    wanted, *, max_seq_frame=_SEQUENTIAL_READ_MAX_FRAME, max_gap=_SEEK_CLUSTER_GAP
):
    """Return True when sequential decoding from frame 0 is faster or safer than PTS-indexed seeking."""
    if not wanted:
        return True
    if any(i < 0 for i in wanted):
        return True
    ordered = sorted(wanted)
    if ordered[-1] < max_seq_frame:
        return True
    if ordered[0] >= max_seq_frame:
        return False
    return all((b - a) <= max_gap for a, b in zip(ordered, ordered[1:]))


def _cluster_indices_by_gop(effective_needed, sorted_pts, pts_to_index, kf_pts):
    """Group sorted clamped frame indices into `(cluster_set, kf_idx)` seek clusters."""
    clusters = []
    current_set = None
    current_kf = None
    prev_idx = None
    for idx in effective_needed:
        kf_idx = max(0, bisect.bisect_right(kf_pts, sorted_pts[idx]) - 1)
        if current_set is None:
            current_set = {idx}
            current_kf = kf_idx
        else:
            kf_start_idx = pts_to_index[kf_pts[kf_idx]]
            if kf_idx == current_kf or (kf_start_idx - prev_idx) <= _CLUSTER_SEEK_OVERHEAD_FRAMES:
                current_set.add(idx)
            else:
                clusters.append((current_set, current_kf))
                current_set = {idx}
                current_kf = kf_idx
        prev_idx = idx
    if current_set is not None:
        clusters.append((current_set, current_kf))
    return clusters


def _decode_frames_sequential(container, video_stream, wanted, converter, path):
    """Decode `wanted` frames sequentially from frame 0 with exact out-of-range tail clamping."""
    end = max(wanted)
    found = {}
    last_frame = None
    last_number = -1
    decoded_count = 0
    for number, frame in enumerate(container.decode(video_stream)):
        decoded_count = number + 1
        last_frame = frame
        last_number = number
        if number in wanted:
            found[number] = converter(frame)
        if number >= end:
            break
    missing = wanted - found.keys()
    if missing:
        if last_frame is None:
            raise ValueError(f"{os.path.basename(path)} has no frames")
        final = found[last_number] if last_number in found else converter(last_frame)
        for index in missing:
            found[index] = final
    return found, decoded_count


def _decode_frames_indexed(container, index, wanted, converter):
    """Decode `wanted` frames using a PTS keyframe index with GOP clustering and overshoot retries.

    Returns `(found_by_requested_index, ok)`. When `ok` is False, the caller should fall back to
    sequential decoding.
    """
    video_stream, sorted_pts, pts_to_index, kf_pts, kf_dts = index
    total_frames = len(sorted_pts)
    if total_frames <= 0:
        return {}, False
    av_error = getattr(getattr(av, "error", None), "FFmpegError", None)
    seek_errors = (
        (av_error, OSError, ValueError, RuntimeError)
        if isinstance(av_error, type)
        else (OSError, ValueError, RuntimeError)
    )
    effective_needed = sorted({min(idx, total_frames - 1) for idx in wanted})
    clusters = _cluster_indices_by_gop(effective_needed, sorted_pts, pts_to_index, kf_pts)
    decoded_effective = {}

    for cluster_needed, kf_idx in clusters:
        min_needed = min(cluster_needed)
        max_needed = max(cluster_needed)
        seek_candidates = [kf_pts[kf_idx]]
        alt_ts = min(kf_pts[kf_idx], kf_dts[kf_idx])
        if alt_ts < seek_candidates[-1]:
            seek_candidates.append(alt_ts)
        if kf_idx > 0:
            prev_ts = min(kf_pts[kf_idx - 1], kf_dts[kf_idx - 1])
            if prev_ts < seek_candidates[-1]:
                seek_candidates.append(prev_ts)

        cluster_decoded = {}
        cluster_ok = False
        for seek_ts in seek_candidates:
            cluster_decoded.clear()
            overshot = False
            stream_ok = True
            try:
                container.seek(seek_ts, backward=True, any_frame=False, stream=video_stream)
                prev_pts = None
                for frame in container.decode(video_stream):
                    if frame.pts is None:
                        stream_ok = False
                        break
                    frame_pts = int(frame.pts)
                    is_first = prev_pts is None
                    if not is_first and frame_pts <= prev_pts:
                        stream_ok = False
                        break
                    prev_pts = frame_pts
                    number = pts_to_index.get(frame_pts)
                    if number is None:
                        stream_ok = False
                        break
                    if is_first and number > min_needed:
                        overshot = True
                        break
                    if number > max_needed:
                        break
                    if number in cluster_needed:
                        cluster_decoded[number] = converter(frame)
                        if len(cluster_decoded) == len(cluster_needed):
                            break
            except seek_errors:
                stream_ok = False
            if not stream_ok:
                return {}, False
            if len(cluster_decoded) == len(cluster_needed):
                cluster_ok = True
                break
            if not overshot:
                break

        if not cluster_ok:
            return {}, False
        decoded_effective.update(cluster_decoded)

    found = {idx: decoded_effective[min(idx, total_frames - 1)] for idx in wanted}
    return found, True


def read_video_frames(path, indices, *, converter=None):
    """Open `path` once and return `(signature, total_frames, frames_by_index)`.

    `indices` may be an iterable of target frame indices, or a callable
    `indices(signature, total_frames) -> iterable[int]` evaluated after inspecting the open video stream.
    Each decoded PyAV frame is converted with `converter(frame)` (defaulting to RGB24 uint8 ndarray).
    Out-of-range indices clamp to the last frame; audio-only files raise `IndexError`; empty video streams
    raise `ValueError`.
    """
    convert = _default_rgb24_converter if converter is None else converter
    with av.open(path) as container:
        video_stream = container.streams.video[0]
        sig = _stream_signature(video_stream)
        meta_frames = int(getattr(video_stream, "frames", 0) or 0)
        can_index = hasattr(container, "demux") and hasattr(container, "seek")
        index = None
        demuxed = False
        total_frames = meta_frames if meta_frames > 0 else None

        if callable(indices):
            if total_frames is None:
                if can_index:
                    index = _build_video_pts_index(container, video_stream)
                    demuxed = True
                if index is not None:
                    total_frames = len(index[1])
                else:
                    if demuxed:
                        with av.open(path) as count_container:
                            total_frames = _stream_frame_count(count_container)
                    else:
                        total_frames = _stream_frame_count(container, video_stream)
                        demuxed = True
            wanted = set(indices(sig, total_frames))
        else:
            wanted = set(indices)

        # Preserve ValueError on empty `indices`.
        max(wanted)

        if index is None and not demuxed and _should_use_sequential(wanted):
            found, decoded_total = _decode_frames_sequential(
                container, video_stream, wanted, convert, path
            )
            return sig, (total_frames if total_frames is not None else decoded_total), found

        if index is None and can_index and not demuxed and not any(i < 0 for i in wanted):
            index = _build_video_pts_index(container, video_stream)
            demuxed = True

        if index is not None and not any(i < 0 for i in wanted):
            found, ok = _decode_frames_indexed(container, index, wanted, convert)
            if ok:
                return sig, len(index[1]), found

        if not demuxed:
            found, decoded_total = _decode_frames_sequential(
                container, video_stream, wanted, convert, path
            )
            return sig, (total_frames if total_frames is not None else decoded_total), found

    with av.open(path) as seq_container:
        seq_stream = seq_container.streams.video[0]
        found, decoded_total = _decode_frames_sequential(
            seq_container, seq_stream, wanted, convert, path
        )
    return sig, (total_frames if total_frames is not None else decoded_total), found


def read_frames(path, indices):
    """The frames at `indices` of the video at `path`, as RGB uint8 arrays by index, using PTS-indexed
    keyframe seeking for sparse/late reads and fast sequential decoding for short/dense reads.
    An index past the end gets the last frame."""
    _, _, found = read_video_frames(path, indices)
    return found


def carried_local_sample(prev_entry, prev_end_sample, entry, first, sample_rate):
    """Sample offset inside `entry`'s waveform matching `prev_end_sample` on H3's 40 Hz audio tick grid, or None.

    H3 copies carried audio on the 40-ticks/s (25 ms) latent grid (`audio_tail_start`), which differs from
    `sample_at_frame(context_frames, sr)` on the 24 fps video clock by +/-8.33 ms whenever
    `(source_frames - context_frames) % 3 != 0`. Aligning to `prev_end_sample` eliminates crossfade phase flanging.
    """
    if prev_entry is None or prev_end_sample is None or first != 0 or not sample_rate:
        return None
    if not entry.get("carried_audio"):
        return None
    context = int(entry.get("context_frames") or 0)
    if context <= 0:
        return None
    entry_carried_from = entry.get("audio_carried_from") or entry.get("carried_from")
    resolved_audio = store.resolve_audio_lineage(prev_entry, entry_carried_from)
    if resolved_audio is None:
        return None
    source_frames, prev_offset_frames = resolved_audio
    if source_frames < context:
        return None
    audio_pin = entry.get("audio_pin") or {}
    target_start = int(audio_pin.get("start_tick") or 0)
    source_ticks = ticks_for_frames(source_frames)
    tail_start = audio_tail_start(source_frames, source_ticks, context)
    expected_source_start = tail_start + target_start
    raw_source_start = audio_pin.get("source_start_tick")
    if raw_source_start is not None:
        candidate = int(raw_source_start)
        if 0 <= candidate <= source_ticks and abs(candidate - expected_source_start) <= 2:
            source_start = candidate
        else:
            source_start = expected_source_start
    else:
        source_start = expected_source_start
    effective_end_sample = int(prev_end_sample)
    if prev_offset_frames:
        effective_end_sample += sample_at_frame(int(prev_offset_frames), sample_rate)
    return max(0, effective_end_sample - round(source_start * sample_rate / AUDIO_TICKS_PER_SECOND)
               + round(target_start * sample_rate / AUDIO_TICKS_PER_SECOND))


def continuation_seam_eligible(prev_entry, entry):
    """True when `entry`'s incoming overlap sidecar is lineage-valid and untrimmed for blending after `prev_entry`.

    Enforces the same predecessor lineage rule as `carried_local_sample`: a stack predecessor must have
    `base_created` (tail intact), otherwise `created` (or recorded video `lineage_aliases`) is used, and any
    recorded `carried_from` on `entry` must match. Legacy entries without `carried_from` remain eligible when
    structural checks pass. Rejects positive `trim_start_frames`, since dropped opening frames break temporal
    adjacency with the predecessor tail.
    """
    if not prev_entry or not entry:
        return False
    if int(entry.get("context_frames") or 0) <= 0:
        return False
    if int(entry.get("trim_start_frames") or 0) > 0:
        return False
    if prev_entry.get("stack") and not prev_entry.get("base_created"):
        return False
    carried_from = entry.get("carried_from")
    if carried_from and not store.matches_lineage(prev_entry, carried_from):
        return False
    return True


def entry_audio_window(entry, first, count, waveform, sample_rate):
    """(`count` frames of `entry`'s saved `waveform` from its played frame `first`, `sample_rate`), or None without
    a waveform. The saved audio starts with the entry's carried frames, which it does not play."""
    if waveform is None or not sample_rate:
        return None
    start = sample_at_frame(int(entry.get("context_frames") or 0) + first, sample_rate)
    return waveform[..., start:start + sample_at_frame(count, sample_rate)], sample_rate


def assemble_entry_audio(
    items,
    crossfade_seconds=CROSSFADE_SECONDS,
    *,
    loop_wrap=False,
    cut_audio=None,
    joins=None,
    room_tone_matching: bool = True,
):
    """Assemble audio for `(entry, first, count, played, waveform, sample_rate, break_seam[, continues_prev])` items.

    Tracks cumulative decoded sample positions and applies `carried_local_sample` across contiguous
    continuations (`break_seam=False`, `continues_prev=True`, `first == 0`, matching `played` end of previous entry).
    When `cut_audio` is provided (sequence aligned with `items` of `{"offset_frames", "crossfade_frames"}` or None),
    applies per-cut J/L audio split offsets and raised-cosine crossfades strictly bounded to real audio handles
    (with +/-3 ms de-click fallback when no real overlap exists).
    When `loop_wrap=True`, cyclically crossfades the loop wrap boundary using any extra tail samples remaining
    past the final trimmed frame (or falls back to +/-3 ms symmetric wrap de-clicking).
    """
    parts = []
    prev_entry = prev_end_sample = prev_played = None
    prev_first = prev_count = 0
    prev_break = True
    last_wave = last_sr = last_end_sample = None
    cursor = 0
    for idx, item in enumerate(items):
        entry, first, count, played, wave, sr, break_seam = item[:7]
        continues_prev = bool(item[7]) if len(item) > 7 else (not break_seam)
        context = int(entry.get("context_frames") or 0) if entry is not None else 0
        trim_start = int(entry.get("trim_start_frames") or 0) if entry is not None else 0
        front = context + trim_start
        prev_head = (
            max(0, int(prev_entry.get("trim_head_handle") or 0))
            if (prev_entry is not None and "stack" in prev_entry)
            else 0
        )
        contiguous = (continues_prev and prev_entry is not None and not break_seam and not prev_break
                      and entry is not None and first == 0 and prev_played is not None
                      and prev_first + prev_count == prev_head + prev_played)
        local = (carried_local_sample(prev_entry, prev_end_sample, entry, first, sr)
                 if contiguous and wave is not None else None)
        if wave is not None and sr:
            this_local = local if local is not None else sample_at_frame(front + first, sr)
            span_samples = sample_at_frame(cursor + count, sr) - sample_at_frame(cursor, sr)
            prev_end_sample = this_local + span_samples
            last_wave, last_sr, last_end_sample = wave, sr, prev_end_sample
        else:
            prev_end_sample = None
            last_wave, last_sr, last_end_sample = None, None, None
        cursor += count
        prev_entry, prev_first, prev_count, prev_played, prev_break = entry, first, count, played, break_seam
        ca = cut_audio[idx] if (cut_audio is not None and idx < len(cut_audio)) else None
        head_floor = (
            sample_at_frame(context, sr)
            if (entry is not None and context > 0 and not bool(entry.get("carried_audio")) and sr)
            else 0
        )
        parts.append((front + first + count, front + first, wave, sr, local, ca, head_floor))
    assembled = assemble_audio(
        parts,
        crossfade_seconds=crossfade_seconds,
        joins=joins,
        room_tone_matching=room_tone_matching,
    )
    if assembled is None or not loop_wrap:
        return assembled
    out, out_sr = assembled
    extra_tail = None
    if last_wave is not None and last_sr and last_end_sample is not None:
        lw = last_wave.float().cpu()
        if lw.ndim == 1:
            lw = lw.unsqueeze(0)
        if last_end_sample < lw.shape[1]:
            want = max(sample_at_frame(1, last_sr), round(LOOP_AUDIO_CROSSFADE_SECONDS * last_sr))
            tail = lw[:, last_end_sample:last_end_sample + want]
            if tail.shape[1] >= 2:
                if last_sr != out_sr:
                    import comfy.audio
                    tail = comfy.audio.resample(tail, last_sr, out_sr)
                extra_tail = tail
    return apply_loop_audio_crossfade(out, out_sr, extra_tail=extra_tail), out_sr


def slice_audio_frames(assembled, offset_frames: int, count_frames: int):
    """Slice an `(waveform, sample_rate)` pair to exact sample bounds for `count_frames` starting at `offset_frames`."""
    if assembled is None:
        return None
    waveform, sample_rate = assembled
    start = sample_at_frame(max(0, int(offset_frames)), sample_rate)
    target = sample_at_frame(max(0, int(count_frames)), sample_rate)
    avail = waveform.shape[-1]
    sliced = waveform[..., min(start, avail):min(avail, start + target)]
    if sliced.shape[-1] < target:
        sliced = torch.nn.functional.pad(sliced, (0, target - sliced.shape[-1]))
    return sliced, sample_rate


LOOP_AUDIO_CROSSFADE_SECONDS = 0.035


def apply_loop_audio_crossfade(
    waveform: torch.Tensor,
    sample_rate: int,
    extra_tail: torch.Tensor | None = None,
    crossfade_seconds: float = LOOP_AUDIO_CROSSFADE_SECONDS,
) -> torch.Tensor:
    """Smooth the cyclic wrap boundary (`end -> 0`) of a looped audio track without changing duration.

    Supports 1D `[S]`, 2D `[C, S]`, and 3D `[B, C, S]` waveforms (and matching `extra_tail`).
    When `extra_tail` (samples immediately following the loop cut point, e.g. from the 1 trimmed wrap frame)
    is supplied, overlap-adds a raised-cosine crossfade of up to `crossfade_seconds` into `out[..., :fade]` so
    `out[..., -1] -> out[..., 0]` is sample-continuous. Otherwise applies a +/-3 ms symmetric cyclic de-click.
    """
    out = waveform.float().cpu().clone()
    orig_ndim = out.ndim
    if orig_ndim == 1:
        out = out.unsqueeze(0).unsqueeze(0)
    elif orig_ndim == 2:
        out = out.unsqueeze(0)
    elif orig_ndim != 3:
        return out

    def _restore(tensor: torch.Tensor) -> torch.Tensor:
        if orig_ndim == 1:
            return tensor[0, 0]
        if orig_ndim == 2:
            return tensor[0]
        return tensor

    batch, channels, total = out.shape[0], out.shape[1], out.shape[2]
    sr = int(sample_rate or 0)
    if sr <= 0 or batch <= 0 or channels <= 0 or total < 4:
        return _restore(out)

    if extra_tail is not None:
        tail = extra_tail.float().cpu()
        if tail.ndim == 1:
            tail = tail.unsqueeze(0).unsqueeze(0)
        elif tail.ndim == 2:
            tail = tail.unsqueeze(0)
        if tail.ndim == 3 and tail.shape[0] > 0 and tail.shape[1] > 0 and tail.shape[2] >= 2:
            if tail.shape[0] > batch:
                tail = tail[:batch]
            elif tail.shape[0] < batch:
                tail = tail.repeat(math.ceil(batch / tail.shape[0]), 1, 1)[:batch]
            if tail.shape[1] > channels:
                tail = tail[:, :channels]
            elif tail.shape[1] < channels:
                tail = tail.repeat(1, math.ceil(channels / tail.shape[1]), 1)[:, :channels]
            fade = (
                min(round(float(crossfade_seconds) * sr), int(tail.shape[2]), total // 4)
                if crossfade_seconds > 0
                else 0
            )
            if fade >= 2:
                t = (torch.arange(fade, dtype=torch.float32) + 0.5) / fade
                w_in = 0.5 * (1.0 - torch.cos(math.pi * t))
                w_out = 1.0 - w_in
                was_unit = (
                    float(out[:, :, :fade].abs().max()) <= 1.0 + 1e-6
                    and float(tail[:, :, :fade].abs().max()) <= 1.0 + 1e-6
                )
                out[:, :, :fade] = out[:, :, :fade] * w_in + tail[:, :, :fade] * w_out
                if was_unit:
                    out[:, :, :fade].clamp_(-1.0, 1.0)
                return _restore(out)

    # Fallback: +/-3 ms symmetric wrap de-click across the cyclic seam (out[..., -1] -> out[..., 0]).
    jump = out[:, :, 0:1] - out[:, :, total - 1:total]
    if float(jump.abs().max()) > 1e-4:
        half = min(round(0.003 * sr), total // 2)
        if half > 1:
            left_was_unit = float(out[:, :, total - half:total].abs().max()) <= 1.0 + 1e-6
            right_was_unit = float(out[:, :, :half].abs().max()) <= 1.0 + 1e-6
            t = (torch.arange(half, dtype=torch.float32) + 0.5) / half
            left_curve = 0.5 * (0.5 - 0.5 * torch.cos(math.pi * t))
            right_curve = -0.5 * (0.5 + 0.5 * torch.cos(math.pi * t))
            out[:, :, total - half:total] += jump * left_curve
            out[:, :, :half] += jump * right_curve
            if left_was_unit:
                out[:, :, total - half:total].clamp_(-1.0, 1.0)
            if right_was_unit:
                out[:, :, :half].clamp_(-1.0, 1.0)
    return _restore(out)


def _taper_tail(merged, real_end, sample_rate):
    """Apply a 2 ms raised-cosine tail fade-out before trailing zero padding so tick-deficit endings do not click."""
    if real_end <= 0 or float(merged[:, real_end - 1].abs().max()) <= 1e-4:
        return
    taper = min(round(0.002 * sample_rate), real_end)
    if taper <= 1:
        return
    t = (torch.arange(taper, dtype=torch.float32) + 0.5) / taper
    merged[:, real_end - taper:real_end] *= 0.5 * (1.0 + torch.cos(math.pi * t))


def _declick_cut(merged, cut, actual_len, end, sample_rate):
    """Smooth a non-crossfaded hard cut step discontinuity across +/-3 ms without adding latency."""
    if cut <= 0 or actual_len <= 0 or end <= cut:
        return
    jump = merged[:, cut:cut + 1] - merged[:, cut - 1:cut]
    if float(jump.abs().max()) <= 1e-4:
        return
    half = min(round(0.003 * sample_rate), cut, actual_len, end - cut)
    if half <= 1:
        return
    left_was_unit = float(merged[:, cut - half:cut].abs().max()) <= 1.0 + 1e-6
    right_was_unit = float(merged[:, cut:cut + half].abs().max()) <= 1.0 + 1e-6
    t = (torch.arange(half, dtype=torch.float32) + 0.5) / half
    left_curve = 0.5 * (0.5 - 0.5 * torch.cos(math.pi * t))
    right_curve = -0.5 * (0.5 + 0.5 * torch.cos(math.pi * t))
    merged[:, cut - half:cut] += jump * left_curve
    merged[:, cut:cut + half] += jump * right_curve
    if left_was_unit:
        merged[:, cut - half:cut].clamp_(-1.0, 1.0)
    if right_was_unit:
        merged[:, cut:cut + half].clamp_(-1.0, 1.0)


def _slice_wave_padded(waveform, start_sample, length, channels):
    """Extract `[channels, length]` from `waveform` starting at signed `start_sample` (zero-padding <0 and past end)."""
    length = int(length)
    if length <= 0:
        return torch.zeros(channels, 0)
    if waveform is None:
        return torch.zeros(channels, length)
    s0 = int(start_sample)
    s1 = s0 + length
    avail = waveform.shape[1]
    if s1 <= 0 or s0 >= avail:
        return torch.zeros(channels, length)
    pad_left = max(0, -s0)
    src_start = max(0, s0)
    src_end = min(avail, s1)
    piece = waveform[:, src_start:src_end]
    pad_right = length - pad_left - piece.shape[1]
    if pad_left > 0 or pad_right > 0:
        piece = torch.nn.functional.pad(piece, (pad_left, max(0, pad_right)))
    return piece


def _assemble_audio_with_cuts(
    normalized,
    sample_rate,
    channels,
    crossfade_seconds,
    *,
    joins=None,
    room_tone_matching: bool = True,
):
    """Assemble audio when one or more parts carry per-cut J/L `audio_offset` or `audio_crossfade` settings."""
    from . import cut_transitions

    n = len(normalized)
    orig_starts = []
    orig_ends = []
    position = 0
    for frames, context, *_ in normalized:
        orig_starts.append(sample_at_frame(position, sample_rate))
        position += frames - context
        orig_ends.append(sample_at_frame(position, sample_rate))
    total = orig_ends[-1] if orig_ends else 0
    out = torch.zeros(channels, total)

    # Prepare resampled/channel-matched waveforms, local sample origins, and head handle floors.
    waves = []
    locals_ = []
    head_floors = []
    for frames, context, waveform, rate, local_override, _, head_floor in normalized:
        if waveform is None:
            waves.append(None)
            locals_.append(0)
            head_floors.append(0)
            continue
        w = waveform.float().cpu()
        hf = max(0, int(head_floor or 0))
        if rate != sample_rate:
            import comfy.audio
            w = comfy.audio.resample(w, rate, sample_rate)
            if rate and hf > 0:
                hf = round(hf * sample_rate / rate)
        w = w[:channels] if w.shape[0] >= channels else w.repeat(channels, 1)
        loc = sample_at_frame(context, sample_rate) if local_override is None else max(0, int(local_override))
        loc = min(loc, w.shape[1])
        hf = min(hf, w.shape[1])
        waves.append(w)
        locals_.append(loc)
        head_floors.append(hf)

    # Resolve shifted cut boundaries and raised-cosine fade spans per boundary.
    cuts = [0] + [orig_starts[i] for i in range(1, n)] + [total]
    is_custom = [False] * n
    fade_lefts = [0] * n
    fade_rights = [0] * n
    for i in range(1, n):
        ca = normalized[i][5]
        if not isinstance(ca, dict):
            continue
        offset_frames = int(ca.get("offset_frames") or 0)
        fade_frames = int(ca.get("crossfade_frames") or 0)
        if offset_frames == 0 and fade_frames <= 0:
            continue
        is_custom[i] = True
        prev_vis = max(0, orig_ends[i - 1] - cuts[i - 1])
        curr_vis = max(0, orig_ends[i] - orig_starts[i])
        prev_w = waves[i - 1]
        curr_w = waves[i]
        prev_end_local = locals_[i - 1] + (orig_ends[i - 1] - orig_starts[i - 1])
        prev_tail_handle = max(0, prev_w.shape[1] - prev_end_local) if prev_w is not None else 0
        curr_head_handle = max(0, locals_[i] - head_floors[i]) if curr_w is not None else 0
        resolved = cut_transitions.resolve_audio_cut(
            offset_frames,
            fade_frames,
            prev_vis,
            curr_vis,
            prev_tail_handle,
            curr_head_handle,
            sample_rate,
        )
        shift = resolved["shift_samples"]
        cut_pos = max(cuts[i - 1], min(orig_ends[i], orig_starts[i] + shift))
        cuts[i] = cut_pos
        fade_lefts[i] = resolved["fade_left_samples"]
        fade_rights[i] = resolved["fade_right_samples"]

    def _source_pos_for(idx, out_sample):
        """Signed source sample index in `waves[idx]` corresponding to timeline `out_sample`."""
        return locals_[idx] + (out_sample - orig_starts[idx])

    # Fill each segment's non-overlapping primary span `[cuts[i], cuts[i+1])`.
    real_end = 0
    taper_ends: set[int] = set()
    std_fade_lefts = [0] * n
    pending_declicks = []
    for i in range(n):
        seg_s, seg_e = cuts[i], cuts[i + 1]
        span = max(0, seg_e - seg_s)
        w = waves[i]
        if w is None or w.shape[1] <= 0 or span <= 0:
            if w is None and crossfade_seconds > 0 and 0 < real_end <= seg_s:
                taper_ends.add(real_end)
            continue
        src_start = _source_pos_for(i, seg_s)
        pad_left = min(span, max(0, -src_start))
        main_s = seg_s + pad_left
        main_src = max(0, src_start)
        avail_main = max(0, min(seg_e - main_s, w.shape[1] - main_src))
        if avail_main > 0:
            out[:, main_s:main_s + avail_main] = w[:, main_src:main_src + avail_main]
            if main_s + avail_main < seg_e and crossfade_seconds > 0:
                taper_ends.add(main_s + avail_main)
        # If no custom cut_audio on boundary i, preserve standard continuation crossfade or defer declick.
        if i > 0 and not is_custom[i]:
            avail_preroll = max(0, locals_[i] - head_floors[i])
            fade = min(round(crossfade_seconds * sample_rate), avail_preroll, seg_s) if w.shape[1] >= locals_[i] else 0
            if fade > 0:
                valid_fade = max(0, min(fade, real_end - (seg_s - fade)))
                if valid_fade > 0:
                    ramp = torch.linspace(0, 1, valid_fade + 2)[1:-1]
                    fstart = seg_s - fade
                    pre = _slice_wave_padded(w, max(0, locals_[i] - fade), valid_fade, channels)
                    out[:, fstart:fstart + valid_fade] = (
                        out[:, fstart:fstart + valid_fade] * (1 - ramp) + pre * ramp
                    )
                    std_fade_lefts[i] = fade
            elif crossfade_seconds > 0 and real_end >= seg_s:
                pending_declicks.append((seg_s, span, seg_e))
        if avail_main > 0:
            real_end = min(total, main_s + avail_main)

    # Pre-compute per-cut crossfade windows bounded by actual decoded waveforms and segment spans.
    eff_fade_l = [0] * n
    eff_fade_r = [0] * n
    for i in range(1, n):
        if not is_custom[i]:
            continue
        if (fade_lefts[i] + fade_rights[i]) < 2 or waves[i - 1] is None or waves[i] is None:
            continue
        cut_pos = cuts[i]
        len_a = waves[i - 1].shape[1]
        len_b = waves[i].shape[1]
        a_cut = _source_pos_for(i - 1, cut_pos)
        b_cut = _source_pos_for(i, cut_pos)
        if head_floors[i - 1] <= a_cut <= len_a and head_floors[i] <= b_cut <= len_b:
            avail_l = min(max(0, cut_pos - cuts[i - 1]), max(0, a_cut - head_floors[i - 1]), max(0, b_cut - head_floors[i]))
            avail_r = min(max(0, cuts[i + 1] - cut_pos), len_a - a_cut, len_b - b_cut)
            eff_fade_l[i] = min(fade_lefts[i], avail_l)
            eff_fade_r[i] = min(fade_rights[i], avail_r)

    # Clamp adjacent fade pairs so windows stay disjoint (`c1[j] <= c0[j + 1]`) and never clobber Loop-1 fades.
    for j in range(1, n - 1):
        span_mid = max(0, cuts[j + 1] - cuts[j])
        r = eff_fade_r[j]
        if r <= 0:
            continue
        if not is_custom[j + 1]:
            l_std = std_fade_lefts[j + 1]
            if r + l_std > span_mid:
                eff_fade_r[j] = max(0, span_mid - l_std)
        else:
            l = eff_fade_l[j + 1]
            if l > 0 and r + l > span_mid:
                new_r = (span_mid * r) // (r + l)
                new_l = min(l, span_mid - new_r)
                eff_fade_r[j] = new_r
                eff_fade_l[j + 1] = new_l

    # Write all custom raised-cosine crossfades; queue de-click fallbacks for boundaries with no real overlap.
    for i in range(1, n):
        if not is_custom[i]:
            continue
        ca = normalized[i][5]
        fade_frames = int(ca.get("crossfade_frames") or 0)
        cut_pos = cuts[i]
        fade_l = eff_fade_l[i]
        fade_r = eff_fade_r[i]
        actual_fade = fade_l + fade_r
        if actual_fade >= 2 and waves[i - 1] is not None and waves[i] is not None:
            c0 = cut_pos - fade_l
            c1 = cut_pos + fade_r
            a_src = _source_pos_for(i - 1, c0)
            b_src = _source_pos_for(i, c0)
            a_slice = waves[i - 1][:, a_src:a_src + actual_fade]
            b_slice = waves[i][:, b_src:b_src + actual_fade]
            t = (torch.arange(actual_fade, dtype=torch.float32) + 0.5) / actual_fade
            w_in = 0.5 * (1.0 - torch.cos(math.pi * t))
            w_out = 1.0 - w_in
            out[:, c0:c1] = a_slice * w_out + b_slice * w_in
        elif (crossfade_seconds > 0 or fade_frames > 0) and waves[i - 1] is not None and waves[i] is not None:
            pending_declicks.append((cut_pos, cuts[i + 1] - cut_pos, cuts[i + 1]))

    # Apply scene-scoped room-tone continuity on plain same-scene cuts without pre-roll or custom cut_audio,
    # keeping all J/L split edits and explicit raised-cosine crossfades untouched.
    if room_tone_matching and crossfade_seconds > 0 and pending_declicks:
        from . import audio_continuity

        declick_by_pos = {cp: idx_d for idx_d, (cp, _, _) in enumerate(pending_declicks)}
        handled_declicks: set[int] = set()
        target_fade = max(0, round(float(crossfade_seconds) * sample_rate))
        min_margin = max(2 * target_fade, 2 * max(2, round(0.005 * sample_rate)), 64)
        scene_root_idx: int | None = None
        scene_profile = None
        matched_segs: set[int] = set()

        def _seg_safe_bounds(seg_idx: int) -> tuple[int, int]:
            lo = cuts[seg_idx] + (eff_fade_r[seg_idx] if is_custom[seg_idx] else 0)
            hi = cuts[seg_idx + 1]
            if seg_idx + 1 < n:
                hi -= eff_fade_l[seg_idx + 1] if is_custom[seg_idx + 1] else std_fade_lefts[seg_idx + 1]
            return lo, max(lo, hi)

        for i in range(n):
            join_mode = joins[i] if (joins is not None and i < len(joins)) else "cut"
            is_new_scene = i > 0 and str(join_mode).strip().lower() == "new_scene"
            if is_new_scene:
                scene_root_idx = None
                scene_profile = None
            if waves[i] is None or cuts[i + 1] <= cuts[i]:
                continue
            if scene_root_idx is None:
                scene_root_idx = i
            if i == 0 or is_custom[i] or std_fade_lefts[i] > 0:
                continue
            cut_pos = cuts[i]
            d_idx = declick_by_pos.get(cut_pos)
            if d_idx is None or waves[i - 1] is None:
                continue
            if is_new_scene:
                audio_continuity._micro_declick_seam(out, cut_pos, sample_rate)
                handled_declicks.add(d_idx)
                continue
            if scene_profile is None and scene_root_idx is not None:
                r_lo, r_hi = _seg_safe_bounds(scene_root_idx)
                if r_hi - r_lo >= 16:
                    scene_profile = audio_continuity.extract_room_tone_profile(out[:, r_lo:r_hi], sample_rate)
            if scene_profile is None or float(scene_profile.rms.max()) <= 1e-8:
                continue
            prev_lo, prev_hi = _seg_safe_bounds(i - 1)
            cur_lo, cur_hi = _seg_safe_bounds(i)
            if (i - 1) not in matched_segs and prev_hi - prev_lo >= 16:
                matched_p = audio_continuity.match_scene_room_tone(
                    out[:, prev_lo:prev_hi], scene_profile, sample_rate, join="cut", seed=(i - 1) * 97 + 101
                )
                assert isinstance(matched_p, torch.Tensor)
                out[:, prev_lo:prev_hi] = matched_p
                matched_segs.add(i - 1)
            if i not in matched_segs and cur_hi - cur_lo >= 16:
                matched_c = audio_continuity.match_scene_room_tone(
                    out[:, cur_lo:cur_hi], scene_profile, sample_rate, join=str(join_mode), seed=i * 97 + 101
                )
                assert isinstance(matched_c, torch.Tensor)
                out[:, cur_lo:cur_hi] = matched_c
                matched_segs.add(i)
            tail_n = min(max(0, cut_pos - prev_lo), min_margin)
            head_n = min(max(0, cur_hi - cut_pos), min_margin)
            if tail_n > 0 and head_n > 0:
                seam = audio_continuity.crossbed_same_scene_cut_audio(
                    out[:, cut_pos - tail_n : cut_pos],
                    out[:, cut_pos : cut_pos + head_n],
                    sample_rate,
                    root_profile=scene_profile,
                    join=str(join_mode),
                    crossfade_seconds=float(crossfade_seconds),
                    preserve_length=True,
                    match_room_tone=False,
                    seed=i * 97,
                )
                assert isinstance(seam, torch.Tensor)
                out[:, cut_pos - tail_n : cut_pos] = seam[:, :tail_n]
                out[:, cut_pos : cut_pos + head_n] = seam[:, tail_n:]
                handled_declicks.add(d_idx)
        pending_declicks = [item for idx_d, item in enumerate(pending_declicks) if idx_d not in handled_declicks]

    # Apply deferred de-click fallbacks after all crossfades so adjacent fades cannot overwrite them.
    for cut_pos, span, seg_e in pending_declicks:
        _declick_cut(out, cut_pos, span, seg_e, sample_rate)

    # Apply deficit/silence tail tapers once per unique end after all crossfades and de-clicks finish.
    if crossfade_seconds > 0 and 0 < real_end < total:
        taper_ends.add(real_end)
    for end in sorted(taper_ends):
        _taper_tail(out, end, sample_rate)
    return out, sample_rate


def assemble_audio(
    parts,
    crossfade_seconds=CROSSFADE_SECONDS,
    *,
    joins=None,
    room_tone_matching: bool = True,
):
    """Join segment audio on the 24 fps timeline.

    `parts` holds `(frames, context_frames, waveform [C, S] or None, sample_rate or None)` or a 5-tuple ending
    with an explicit `local_sample` override for tick-aligned H3 continuations, a 6-tuple ending with a
    `cut_audio` dict (`{"offset_frames", "crossfade_frames"}`) for J/L split edits and per-cut crossfades, or a
    7-tuple ending with an integer `head_floor` (minimum source sample index treated as real audio, e.g.
    `sample_at_frame(context_frames, sr)` to exclude a zero-filled non-carried context prefix from pre-roll and
    J/L head handles).
    Each segment fills the span of its new frames from its own waveform, starting after its carried
    frames, and fades in over the end of the previous segment from its own decode of that moment.
    On same-scene cuts without pre-roll overlap (`fade == 0`, `crossfade_seconds > 0`, `room_tone_matching=True`),
    applies scene-scoped O(N) room-tone matching (at most once per clip) and boundary-only equal-power
    cross-bedding while isolating `join == "new_scene"` boundaries with micro-declick.
    Returns `(waveform, sample_rate)`, or `None` when no segment has audio."""
    normalized = [
        (
            part[0],
            part[1],
            part[2],
            part[3],
            part[4] if len(part) > 4 else None,
            part[5] if len(part) > 5 else None,
            max(0, int(part[6])) if (len(part) > 6 and part[6] is not None) else 0,
        )
        for part in parts
    ]
    with_audio = [(waveform, rate) for _, _, waveform, rate, *_ in normalized if waveform is not None]
    if not with_audio:
        return None
    sample_rate = with_audio[0][1]
    channels = min(2, max(waveform.shape[0] for waveform, _ in with_audio))
    has_cut_audio = any(
        isinstance(ca, dict) and (int(ca.get("offset_frames") or 0) != 0 or int(ca.get("crossfade_frames") or 0) > 0)
        for _, _, _, _, _, ca, _ in normalized[1:]
    )
    if has_cut_audio:
        return _assemble_audio_with_cuts(
            normalized,
            sample_rate,
            channels,
            crossfade_seconds,
            joins=joins,
            room_tone_matching=room_tone_matching,
        )
    total = sample_at_frame(sum(f - c for f, c, *_ in normalized), sample_rate)
    out = torch.zeros(channels, total)
    position = 0
    real_end = 0
    scene_root_span: tuple[int, int] | None = None
    scene_profile = None
    prev_span: tuple[int, int] | None = None
    prev_matched = False
    target_fade = max(0, round(float(crossfade_seconds) * sample_rate)) if crossfade_seconds > 0 else 0
    min_margin = max(2 * target_fade, 2 * max(2, round(0.005 * sample_rate)), 64) if crossfade_seconds > 0 else 0

    for index, (frames, context, waveform, rate, local_override, _, head_floor) in enumerate(normalized):
        join_mode = joins[index] if (joins is not None and index < len(joins)) else "cut"
        is_new_scene = index > 0 and str(join_mode).strip().lower() == "new_scene"
        if is_new_scene:
            scene_profile = None
            scene_root_span = None
            prev_matched = False
        start = sample_at_frame(position, sample_rate)
        position += frames - context
        end = sample_at_frame(position, sample_rate)
        if waveform is None:
            if crossfade_seconds > 0 and 0 < real_end <= start:
                _taper_tail(out, real_end, sample_rate)
            prev_span = None
            prev_matched = False
            continue
        waveform = waveform.float().cpu()
        hf = max(0, int(head_floor or 0))
        if rate != sample_rate:
            import comfy.audio
            waveform = comfy.audio.resample(waveform, rate, sample_rate)
            if rate and hf > 0:
                hf = round(hf * sample_rate / rate)
        waveform = waveform[:channels] if waveform.shape[0] >= channels else waveform.repeat(channels, 1)
        local = sample_at_frame(context, sample_rate) if local_override is None else max(0, int(local_override))
        local = min(local, waveform.shape[1])
        avail_preroll = max(0, local - hf)
        fade = (
            min(round(crossfade_seconds * sample_rate), avail_preroll, start)
            if index and waveform.shape[1] >= local
            else 0
        )
        span = max(0, end - start)
        piece = waveform[:, local - fade:local + span]
        actual_len = piece.shape[1]
        if actual_len > fade + span:
            piece = piece[:, :fade + span]
            actual_len = fade + span
        elif actual_len < fade + span:
            piece = torch.nn.functional.pad(piece, (0, fade + span - actual_len))
        real_piece_len = min(max(0, actual_len - fade), span)
        if fade > 0:
            valid_fade = max(0, min(fade, real_end - (start - fade)))
            if valid_fade > 0:
                ramp = torch.linspace(0, 1, valid_fade + 2)[1:-1]
                fstart = start - fade
                out[:, fstart:fstart + valid_fade] = (
                    out[:, fstart:fstart + valid_fade] * (1 - ramp) + piece[:, :valid_fade] * ramp
                )
            if valid_fade < fade:
                out[:, start - fade + valid_fade:start] = piece[:, valid_fade:fade]
            out[:, start:end] = piece[:, fade:]
            if scene_root_span is None and real_piece_len > 0:
                scene_root_span = (start, start + real_piece_len)
            prev_span = (start, start + real_piece_len) if real_piece_len > 0 else None
            prev_matched = False
        else:
            if (
                room_tone_matching
                and crossfade_seconds > 0
                and index > 0
                and real_end >= start
                and prev_span is not None
                and real_piece_len > 0
            ):
                from . import audio_continuity

                if is_new_scene:
                    out[:, start:end] = piece
                    audio_continuity._micro_declick_seam(out, start, sample_rate)
                    scene_root_span = (start, start + real_piece_len)
                    scene_profile = None
                    prev_span = (start, start + real_piece_len)
                    prev_matched = False
                else:
                    if scene_profile is None:
                        rs, re = scene_root_span if scene_root_span is not None else prev_span
                        if re - rs >= 16:
                            scene_profile = audio_continuity.extract_room_tone_profile(out[:, rs:re], sample_rate)
                    if scene_profile is not None and float(scene_profile.rms.max()) > 1e-8:
                        ps, pe = prev_span
                        if not prev_matched and pe - ps >= 16:
                            matched_prev = audio_continuity.match_scene_room_tone(
                                out[:, ps:pe],
                                scene_profile,
                                sample_rate,
                                join="cut",
                                seed=(index - 1) * 97 + 101,
                            )
                            assert isinstance(matched_prev, torch.Tensor)
                            out[:, ps:pe] = matched_prev
                            prev_matched = True
                        if real_piece_len >= 16:
                            matched_cur = audio_continuity.match_scene_room_tone(
                                piece[:, :real_piece_len],
                                scene_profile,
                                sample_rate,
                                join=str(join_mode),
                                seed=index * 97 + 101,
                            )
                            assert isinstance(matched_cur, torch.Tensor)
                            piece = piece.clone()
                            piece[:, :real_piece_len] = matched_cur
                        out[:, start:end] = piece
                        tail_n = min(max(0, start - ps), min_margin)
                        head_n = min(real_piece_len, min_margin)
                        if tail_n > 0 and head_n > 0:
                            seam = audio_continuity.crossbed_same_scene_cut_audio(
                                out[:, start - tail_n : start],
                                out[:, start : start + head_n],
                                sample_rate,
                                root_profile=scene_profile,
                                join=str(join_mode),
                                crossfade_seconds=float(crossfade_seconds),
                                preserve_length=True,
                                match_room_tone=False,
                                seed=index * 97,
                            )
                            assert isinstance(seam, torch.Tensor)
                            out[:, start - tail_n : start] = seam[:, :tail_n]
                            out[:, start : start + head_n] = seam[:, tail_n:]
                        prev_span = (start, start + real_piece_len)
                        prev_matched = True
                    else:
                        out[:, start:end] = piece
                        _declick_cut(out, start, actual_len, end, sample_rate)
                        prev_span = (start, start + real_piece_len)
                        prev_matched = False
            else:
                out[:, start:end] = piece
                if crossfade_seconds > 0 and real_end >= start:
                    _declick_cut(out, start, actual_len, end, sample_rate)
                if scene_root_span is None and real_piece_len > 0:
                    scene_root_span = (start, start + real_piece_len)
                prev_span = (start, start + real_piece_len) if real_piece_len > 0 else None
                prev_matched = False
        real_end = min(total, start - fade + min(actual_len, fade + span))
    if crossfade_seconds > 0 and 0 < real_end < total:
        _taper_tail(out, real_end, sample_rate)
    return out, sample_rate


def apply_gain_envelope(
    waveform: torch.Tensor,
    sample_rate: int,
    start_sample: int,
    end_sample: int,
    gain: float,
    ramp_seconds: float = AUDIO_ENVELOPE_RAMP_SECONDS,
) -> torch.Tensor:
    """Apply a raised-cosine gain envelope over `[start_sample, end_sample)` leaving outside samples bit-identical.

    Clamps ramp width `r` to `(s1 - s0) // 2` so spans shorter than `2 * ramp_seconds` never bleed outside `[s0, s1)`.
    """
    out = waveform.float().cpu().clone()
    total = out.shape[-1]
    s0 = max(0, min(total, int(start_sample)))
    s1 = max(s0, min(total, int(end_sample)))
    if s1 <= s0:
        return out
    g = float(gain)
    r = (
        min(max(0, round(float(ramp_seconds) * int(sample_rate))), max(0, (s1 - s0) // 2))
        if ramp_seconds > 0 and sample_rate > 0
        else 0
    )
    r_in = r if s0 > 0 else 0
    r_out = r if s1 < total else 0
    if r_in > 0:
        t = (torch.arange(r_in, dtype=torch.float32) + 0.5) / r_in
        fall = g + (1.0 - g) * 0.5 * (1.0 + torch.cos(math.pi * t))
        out[..., s0:s0 + r_in] = out[..., s0:s0 + r_in] * fall
    if s1 - r_out > s0 + r_in:
        if g == 0.0:
            out[..., s0 + r_in:s1 - r_out].zero_()
        else:
            out[..., s0 + r_in:s1 - r_out] = out[..., s0 + r_in:s1 - r_out] * g
    if r_out > 0:
        t = (torch.arange(r_out, dtype=torch.float32) + 0.5) / r_out
        rise = g + (1.0 - g) * 0.5 * (1.0 - torch.cos(math.pi * t))
        out[..., s1 - r_out:s1] = out[..., s1 - r_out:s1] * rise
    return out


def splice_audio_range(
    base_waveform: torch.Tensor,
    patch_waveform: torch.Tensor,
    sample_rate: int,
    start_sample: int,
    end_sample: int,
    crossfade_seconds: float = AUDIO_ENVELOPE_RAMP_SECONDS,
    *,
    patch_sample_rate: int | None = None,
) -> torch.Tensor:
    """Splice `patch_waveform` into `base_waveform` over `[start_sample, end_sample)` with raised-cosine crossfades.

    Clamps positive `crossfade_seconds` to `[0.015, 0.025]`, resamples `patch_waveform` via `comfy.audio.resample`
    when `patch_sample_rate` differs from `sample_rate`, matches channel count and length to `base_waveform`, and
    crossfades strictly inside `[s0, s1)` so samples `< s0` and `>= s1` remain bit-identical to `base_waveform`.
    """
    out = base_waveform.float().cpu().clone()
    squeeze = out.ndim == 1
    if squeeze:
        out = out.unsqueeze(0)
    channels, total = out.shape[0], out.shape[1]
    s0 = max(0, min(total, int(start_sample)))
    s1 = max(s0, min(total, int(end_sample)))
    if s1 <= s0:
        return out[0] if squeeze else out

    patch = patch_waveform.float().cpu()
    if patch.ndim == 1:
        patch = patch.unsqueeze(0)
    if (
        patch_sample_rate is not None
        and patch.shape[0] > 0
        and patch.shape[1] > 0
        and int(patch_sample_rate) > 0
        and int(sample_rate) > 0
        and int(patch_sample_rate) != int(sample_rate)
    ):
        import comfy.audio
        patch = comfy.audio.resample(patch, int(patch_sample_rate), int(sample_rate))
    if patch.shape[0] == 0:
        patch = torch.zeros((channels, patch.shape[1]), dtype=torch.float32)
    elif patch.shape[0] > channels:
        patch = patch[:channels]
    elif patch.shape[0] < channels:
        patch = patch.repeat(math.ceil(channels / patch.shape[0]), 1)[:channels]
    if patch.shape[1] < total:
        patch = torch.nn.functional.pad(patch, (0, total - patch.shape[1]))
    elif patch.shape[1] > total:
        patch = patch[:, :total]

    span_len = s1 - s0
    if crossfade_seconds > 0 and sample_rate > 0:
        cf = max(AUDIO_SPLICE_CROSSFADE_MIN_SECONDS, min(AUDIO_SPLICE_CROSSFADE_MAX_SECONDS, float(crossfade_seconds)))
        xf = min(round(cf * int(sample_rate)), max(0, span_len // 2))
    else:
        xf = 0
    entry_xf = xf if (s0 > 0 and xf > 0) else 0
    exit_xf = xf if (s1 < total and xf > 0) else 0

    piece = patch[:, s0:s1]
    if entry_xf > 0:
        t = (torch.arange(entry_xf, dtype=torch.float32) + 0.5) / entry_xf
        w_in = 0.5 * (1.0 - torch.cos(math.pi * t))
        out[:, s0:s0 + entry_xf] = out[:, s0:s0 + entry_xf] * (1.0 - w_in) + piece[:, :entry_xf] * w_in
    mid_start = entry_xf
    mid_end = span_len - exit_xf
    if mid_end > mid_start:
        out[:, s0 + mid_start:s0 + mid_end] = piece[:, mid_start:mid_end]
    if exit_xf > 0:
        t = (torch.arange(exit_xf, dtype=torch.float32) + 0.5) / exit_xf
        w_out = 0.5 * (1.0 + torch.cos(math.pi * t))
        out[:, s1 - exit_xf:s1] = out[:, s1 - exit_xf:s1] * (1.0 - w_out) + piece[:, span_len - exit_xf:] * w_out
    return out[0] if squeeze else out


def stream_copy_video_with_audio(
    source_video_path: str,
    output_path: str,
    audio: tuple[torch.Tensor, int] | None = None,
    *,
    max_frames: int | None = None,
) -> dict:
    """Zero-reencode PyAV video packet copy from `source_video_path` to `output_path` with optional muxed `audio`.

    Preserves HEVC (`hvc1`), 10-bit HDR (`yuv420p10le`, BT.2020/HLG/PQ), and exact packet PTS/DTS/duration/time_base
    (rebasing by `-origin` only when the first packet's PTS is non-zero). Writes atomically via `.tmp.mp4`.
    """
    codec, _, width, height, rate, space = _signature(source_video_path)
    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        dir=parent or ".",
        prefix=f".{os.path.basename(output_path)}.",
        suffix=".tmp.mp4",
    )
    os.close(fd)
    frames = 0
    has_audio = audio is not None and audio[0] is not None and audio[0].shape[-1] > 0 and bool(audio[1])
    try:
        with av.open(source_video_path) as src_container, av.open(temporary, mode="w") as dst_container:
            src_stream = src_container.streams.video[0]
            dst_stream = dst_container.add_stream_from_template(src_stream, opaque=True)
            if src_stream.codec_context.name == "hevc":
                dst_stream.codec_tag = "hvc1"  # the mp4 muxer would otherwise write hev1, which Apple refuses
            audio_stream = _add_audio_stream(dst_container, *audio) if has_audio else None
            origin = None
            for packet in src_container.demux(src_stream):
                if packet.pts is None or packet.size == 0:
                    continue
                if max_frames is not None and frames >= max_frames:
                    break
                if origin is None:
                    origin = packet.pts
                if origin != 0:
                    packet.pts -= origin
                    if packet.dts is not None:
                        packet.dts -= origin
                packet.stream = dst_stream
                dst_container.mux(packet)
                frames += 1
            if audio_stream is not None:
                _mux_audio(dst_container, audio_stream, *audio)
        _replace_with_retry(temporary, output_path)
        temporary = None
    finally:
        if temporary and os.path.exists(temporary):
            os.remove(temporary)
    fps_val = float(rate) if rate is not None else 24.0
    return {
        "file": os.path.basename(output_path),
        "codec": CODEC_OF_STREAM.get(codec, "H.264"),
        "width": width,
        "height": height,
        "fps": fps_val if abs(fps_val - round(fps_val)) > 1e-3 else int(round(fps_val)),
        "frames": frames,
        "color_space": space,
    }


def _stream_signature(stream):
    context = stream.codec_context
    return (
        context.name,
        bytes(context.extradata or b""),
        context.width,
        context.height,
        stream.average_rate,
        video_stream_color_space(stream) or "sRGB",
    )


def _signature(path):
    with av.open(path) as container:
        return _stream_signature(container.streams.video[0])


def _replace_with_retry(src, dst, attempts=5, delay=0.02):
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt + 1 >= attempts:
                raise
            time.sleep(delay * (attempt + 1))


def _unique_final_path(dest_path):
    """Return a non-existent final path derived from `dest_path` with a timestamp and unique token."""
    stem, ext = os.path.splitext(dest_path)
    ext = ext or ".mp4"
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    while True:
        candidate = f"{stem}_{stamp}_{uuid.uuid4().hex[:8]}{ext}"
        if not os.path.lexists(candidate):
            return candidate


def _replace(temporary, path):
    try:
        os.replace(temporary, path)
        return path, ""
    except PermissionError:
        alternative = _unique_final_path(path)
        os.replace(temporary, alternative)
        return alternative, f"{os.path.basename(path)} is open in another program, so this version is {os.path.basename(alternative)}."


@contextlib.contextmanager
def staged_replace(staged, dest_path):
    """Publish `staged` to a final path without modifying any existing file at `dest_path`.

    When `dest_path` already exists, leaves it completely untouched and publishes `staged` to a
    fresh unique final filename (`_unique_final_path(dest_path)`) so any previously committed
    manifest continues to resolve to its exact original bytes if the manifest commit fails. When
    `dest_path` does not exist, promotes `staged` directly to `dest_path` (falling back to a fresh
    unique filename if `dest_path` is locked with `PermissionError`).

    Yields `(written, replace_note)`. If an exception is raised before the body completes (e.g.
    `store.write_manifest` fails), best-effort removes the uncommitted `written` file while the
    old committed path remains untouched.
    """
    written = None
    replace_note = ""
    if os.path.lexists(dest_path):
        target = _unique_final_path(dest_path)
        os.replace(staged, target)
        written = target
    else:
        try:
            os.replace(staged, dest_path)
            written = dest_path
        except PermissionError:
            target = _unique_final_path(dest_path)
            os.replace(staged, target)
            written = target
            replace_note = (
                f"{os.path.basename(dest_path)} is open in another program, "
                f"so this version is {os.path.basename(target)}."
            )
    try:
        yield written, replace_note
    except BaseException:
        if written is not None and os.path.lexists(written):
            try:
                os.remove(written)
            except OSError:
                pass
        raise


def _stream_frame_count(container, video_stream=None):
    """Return total video frames from `video_stream.frames` in O(1), falling back to packet demuxing."""
    stream = container.streams.video[0] if video_stream is None else video_stream
    meta_frames = int(getattr(stream, "frames", 0) or 0)
    if meta_frames > 0:
        return meta_frames
    return sum(1 for packet in container.demux(stream) if packet.pts is not None and packet.size)


def _source_frames(path, start, frames):
    """How many frames a window of video `path` from `start` holds: `frames`, or the rest of the video."""
    if frames is not None:
        return frames
    with av.open(path) as container:
        count = _stream_frame_count(container)
    return max(0, count - start)


def _picks(start, count, source_rate, rate, begin, *, clip_origin=None, clip_start=None):
    """(source frame numbers a window plays at the join's `rate`, the running clock after it). The window holds `count`
    frames from `start` at `source_rate` and begins at `begin` seconds; frames are rounded on the running clock, so
    no window drifts, and a slower video repeats frames.

    When `clip_origin` is provided (the unpadded clip's start time on the full timeline in seconds, with
    `clip_start` as its unpadded source frame index), picks are computed from the absolute output-frame index
    relative to `clip_origin` so sliced padded-range windows keep identical pulldown phase to full-timeline renders."""
    src_rate = Fraction(source_rate)
    out_rate = Fraction(rate)
    end = begin + Fraction(count) / src_rate
    out_begin = round(begin * out_rate)
    out_end = round(end * out_rate)
    wanted = out_end - out_begin
    if clip_origin is not None:
        origin_out = round(Fraction(clip_origin) * out_rate)
        base_start = start if clip_start is None else clip_start
        max_idx = start + count - 1
        return [
            min(
                max_idx,
                max(0, base_start + int((out_begin - origin_out + number + Fraction(1, 2)) * src_rate / out_rate)),
            )
            for number in range(wanted)
        ], end
    return [start + min(count - 1, int((number + Fraction(1, 2)) * src_rate / out_rate))
            for number in range(wanted)], end


_BT709_KR = 0.2126
_BT709_KG = 0.7152
_BT709_KB = 0.0722
_BT709_U_SCALE = 2.0 * (1.0 - _BT709_KB)  # 1.8556
_BT709_V_SCALE = 2.0 * (1.0 - _BT709_KR)  # 1.5748
_BT709_G_U = (_BT709_KB * _BT709_U_SCALE) / _BT709_KG  # 0.18732427...
_BT709_G_V = (_BT709_KR * _BT709_V_SCALE) / _BT709_KG  # 0.46812427...


def _yuv420p_bt709_to_rgb(frame):
    """Exact float32 BT.709 limited-range YUV420p -> sRGB [0, 1] avoiding libswscale floor-truncation bias."""
    h, w = frame.height, frame.width
    y = np.asarray(frame.planes[0], dtype=np.uint8).reshape(h, frame.planes[0].line_size)[:, :w].astype(np.float32)
    u = np.asarray(frame.planes[1], dtype=np.uint8).reshape(h // 2, frame.planes[1].line_size)[:, :w // 2].astype(np.float32)
    v = np.asarray(frame.planes[2], dtype=np.uint8).reshape(h // 2, frame.planes[2].line_size)[:, :w // 2].astype(np.float32)
    u_up = np.repeat(np.repeat(u, 2, axis=0), 2, axis=1)
    v_up = np.repeat(np.repeat(v, 2, axis=0), 2, axis=1)
    yn = (y - np.float32(16.0)) * np.float32(1.0 / 219.0)
    un = (u_up - np.float32(128.0)) * np.float32(1.0 / 224.0)
    vn = (v_up - np.float32(128.0)) * np.float32(1.0 / 224.0)
    r = yn + np.float32(_BT709_V_SCALE) * vn
    g = yn - np.float32(_BT709_G_U) * un - np.float32(_BT709_G_V) * vn
    b = yn + np.float32(_BT709_U_SCALE) * un
    return np.clip(np.stack((r, g, b), axis=-1), 0.0, 1.0)


def _rgb_to_yuv420p_bt709_frame(rgb, width, height, target_space):
    """Exact float32 sRGB [0, 1] -> BT.709 limited-range YUV420p PyAV frame matching `_yuv420p_bt709_to_rgb`."""
    arr = np.clip(np.asarray(rgb, dtype=np.float32), 0.0, 1.0)
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    y_lin = np.float32(_BT709_KR) * r + np.float32(_BT709_KG) * g + np.float32(_BT709_KB) * b
    y_u8 = np.clip(np.rint(np.float32(16.0) + np.float32(219.0) * y_lin), 16.0, 235.0).astype(np.uint8)
    r2 = r.reshape(height // 2, 2, width // 2, 2).mean(axis=(1, 3))
    g2 = g.reshape(height // 2, 2, width // 2, 2).mean(axis=(1, 3))
    b2 = b.reshape(height // 2, 2, width // 2, 2).mean(axis=(1, 3))
    y2 = np.float32(_BT709_KR) * r2 + np.float32(_BT709_KG) * g2 + np.float32(_BT709_KB) * b2
    u_u8 = np.clip(
        np.rint(np.float32(128.0) + np.float32(224.0 / _BT709_U_SCALE) * (b2 - y2)), 16.0, 240.0
    ).astype(np.uint8)
    v_u8 = np.clip(
        np.rint(np.float32(128.0) + np.float32(224.0 / _BT709_V_SCALE) * (r2 - y2)), 16.0, 240.0
    ).astype(np.uint8)
    frame = av.VideoFrame(width, height, "yuv420p")
    for plane, data in zip(frame.planes, (y_u8, u_u8, v_u8)):
        buf = np.frombuffer(plane, dtype=np.uint8).reshape(data.shape[0], plane.line_size)
        buf[:, :data.shape[1]] = data
    set_video_color_properties(frame, target_space)
    return frame


def compute_crop_window(src_w: int, src_h: int, dst_w: int, dst_h: int, crop_x: float = 0.0) -> tuple[int, int, int, int]:
    """Compute `(x0, y0, crop_w, crop_h)` in source pixels for filling `(dst_w, dst_h)` with horizontal pan `crop_x` in [-1, 1]."""
    sw = max(1, int(src_w))
    sh = max(1, int(src_h))
    dw = max(1, int(dst_w))
    dh = max(1, int(dst_h))
    raw_pan = 0.0 if crop_x is None or isinstance(crop_x, bool) else float(crop_x)
    pan = max(-1.0, min(1.0, raw_pan)) if math.isfinite(raw_pan) else 0.0
    src_aspect = sw / sh
    dst_aspect = dw / dh
    if src_aspect > dst_aspect:
        crop_h = sh
        crop_w = max(1, min(sw, int(round(sh * dst_aspect))))
        slack_x = sw - crop_w
        x0 = max(0, min(slack_x, int(round(((pan + 1.0) * 0.5) * slack_x))))
        y0 = 0
    else:
        crop_w = sw
        crop_h = max(1, min(sh, int(round(sw / dst_aspect))))
        x0 = 0
        y0 = max(0, min(sh - crop_h, int(round((sh - crop_h) * 0.5))))
    return x0, y0, crop_w, crop_h


def _resize_rgb_pyav(rgb: np.ndarray, dst_w: int, dst_h: int, *, high_bit_depth: bool = False) -> np.ndarray:
    """Resize float32 `[H, W, 3]` RGB array in `[0, 1]` to `(dst_w, dst_h)` on CPU using PyAV swscale."""
    src_h, src_w = rgb.shape[:2]
    if src_w == dst_w and src_h == dst_h:
        return rgb
    clipped = np.clip(rgb, 0.0, 1.0)
    if high_bit_depth:
        arr = np.ascontiguousarray(np.rint(clipped * 65535.0).astype(np.uint16))
        vf = av.VideoFrame.from_ndarray(arr, format="rgb48le").reformat(
            width=dst_w, height=dst_h, format="rgb48le"
        )
        return vf.to_ndarray(format="rgb48le").astype(np.float32) / 65535.0
    arr = np.ascontiguousarray(np.rint(clipped * 255.0).astype(np.uint8))
    vf = av.VideoFrame.from_ndarray(arr, format="rgb24").reformat(
        width=dst_w, height=dst_h, format="rgb24"
    )
    return vf.to_ndarray(format="rgb24").astype(np.float32) / 255.0


def _box_blur_rgb(rgb: np.ndarray, radius: int = 4, passes: int = 2) -> np.ndarray:
    """Separable 1D box blur in numpy (CPU, float32, HDR-safe)."""
    out = rgb.astype(np.float32, copy=True)
    r = max(1, int(radius))
    k = 2 * r + 1
    for _ in range(max(1, int(passes))):
        # Horizontal pass
        padded = np.pad(out, ((0, 0), (r, r), (0, 0)), mode="edge")
        cs = np.cumsum(padded, axis=1, dtype=np.float32)
        cs = np.concatenate([np.zeros((out.shape[0], 1, 3), dtype=np.float32), cs], axis=1)
        out = (cs[:, k:, :] - cs[:, :-k, :]) / float(k)
        # Vertical pass
        padded = np.pad(out, ((r, r), (0, 0), (0, 0)), mode="edge")
        cs = np.cumsum(padded, axis=0, dtype=np.float32)
        cs = np.concatenate([np.zeros((1, out.shape[1], 3), dtype=np.float32), cs], axis=0)
        out = (cs[k:, :, :] - cs[:-k, :, :]) / float(k)
    return np.clip(out, 0.0, 1.0)


def reframe_rgb_frame(
    rgb: np.ndarray,
    dst_w: int,
    dst_h: int,
    *,
    framing_mode: str = "center_crop",
    crop_x: float = 0.0,
    high_bit_depth: bool = False,
) -> np.ndarray:
    """Reframe float32 `[H, W, 3]` RGB frame into `(dst_w, dst_h)` using `center_crop`, `fit_letterbox`, or `fit_blur_bg`."""
    src_h, src_w = rgb.shape[:2]
    mode = framing_mode if framing_mode in FRAMING_MODES else "center_crop"
    if mode == "center_crop":
        x0, y0, crop_w, crop_h = compute_crop_window(src_w, src_h, dst_w, dst_h, crop_x)
        cropped = rgb[y0:y0 + crop_h, x0:x0 + crop_w, :]
        return _resize_rgb_pyav(cropped, dst_w, dst_h, high_bit_depth=high_bit_depth)

    scale = min(dst_w / max(1, src_w), dst_h / max(1, src_h))
    fit_w = max(1, min(dst_w, int(round(src_w * scale))))
    fit_h = max(1, min(dst_h, int(round(src_h * scale))))
    fg = _resize_rgb_pyav(rgb, fit_w, fit_h, high_bit_depth=high_bit_depth)
    ox = (dst_w - fit_w) // 2
    oy = (dst_h - fit_h) // 2
    if mode == "fit_letterbox":
        canvas = np.zeros((dst_h, dst_w, 3), dtype=np.float32)
    else:
        bg_x0, bg_y0, bg_cw, bg_ch = compute_crop_window(src_w, src_h, dst_w, dst_h, 0.0)
        bg_crop = rgb[bg_y0:bg_y0 + bg_ch, bg_x0:bg_x0 + bg_cw, :]
        small_w = max(16, min(dst_w, int(round(dst_w / 12))))
        small_h = max(16, min(dst_h, int(round(dst_h / 12))))
        small = _resize_rgb_pyav(bg_crop, small_w, small_h, high_bit_depth=high_bit_depth)
        blurred = _box_blur_rgb(small, radius=4, passes=2) * 0.65
        canvas = _resize_rgb_pyav(blurred, dst_w, dst_h, high_bit_depth=high_bit_depth)
    canvas[oy:oy + fit_h, ox:ox + fit_w, :] = fg
    return canvas


def _frame_to_rgb(frame, source_space, target_space, width, height, color_mod, *,
                  framing_mode="center_crop", crop_x=0.0, reframe=False):
    """Decode PyAV `frame` into float32 [H, W, 3] in [0, 1] in `target_space` at `(width, height)`."""
    hdr_src = source_space in color_mod.HDR_SPACES
    hdr_dst = target_space in color_mod.HDR_SPACES
    if reframe:
        if source_space != target_space:
            array = frame.to_ndarray(format="rgb48le", src_colorspace="bt2020" if hdr_src else "itu709")
            rgb_native = color_mod.convert(
                torch.from_numpy(array.astype(np.float32) / 65535.0), source_space, target_space
            ).clamp(0.0, 1.0).numpy()
        elif (
            not hdr_dst
            and target_space == "sRGB"
            and frame.format.name == "yuv420p"
            and (frame.width % 2 == 0)
            and (frame.height % 2 == 0)
            and frame.color_range != 2
            and frame.colorspace in (0, 1, 2)
        ):
            rgb_native = _yuv420p_bt709_to_rgb(frame)
        else:
            high_bit_depth = hdr_dst or _is_high_bit_depth_pix_fmt(frame.format)
            src_colorspace = "bt2020" if hdr_dst else "itu709"
            if high_bit_depth:
                array = frame.to_ndarray(format="rgb48le", src_colorspace=src_colorspace)
                rgb_native = array.astype(np.float32) / 65535.0
            else:
                rgb_native = frame.to_ndarray(format="rgb24", src_colorspace=src_colorspace).astype(np.float32) / 255.0
        return reframe_rgb_frame(
            rgb_native, width, height,
            framing_mode=framing_mode, crop_x=crop_x,
            high_bit_depth=(hdr_dst or _is_high_bit_depth_pix_fmt(frame.format)),
        )
    if source_space != target_space:
        array = frame.to_ndarray(format="rgb48le", src_colorspace="bt2020" if hdr_src else "itu709")
        rgb = color_mod.convert(torch.from_numpy(array.astype(np.float32) / 65535.0), source_space, target_space)
        if (rgb.shape[1], rgb.shape[0]) != (width, height):
            rgb = torch.nn.functional.interpolate(
                rgb.permute(2, 0, 1).unsqueeze(0), size=(height, width), mode="bilinear", align_corners=False
            )[0].permute(1, 2, 0)
        return rgb.clamp(0.0, 1.0).numpy()
    if (
        not hdr_dst
        and target_space == "sRGB"
        and frame.format.name == "yuv420p"
        and (frame.width % 2 == 0)
        and (frame.height % 2 == 0)
        and frame.color_range != 2
        and frame.colorspace in (0, 1, 2)
    ):
        rgb_np = _yuv420p_bt709_to_rgb(frame)
        if (frame.width, frame.height) != (width, height):
            t_rgb = torch.from_numpy(rgb_np).permute(2, 0, 1).unsqueeze(0)
            rgb_np = (
                torch.nn.functional.interpolate(t_rgb, size=(height, width), mode="bilinear", align_corners=False)[0]
                .permute(1, 2, 0)
                .clamp(0.0, 1.0)
                .numpy()
            )
        return rgb_np
    if (frame.width, frame.height) != (width, height):
        frame = frame.reformat(width=width, height=height)
    high_bit_depth = hdr_dst or _is_high_bit_depth_pix_fmt(frame.format)
    src_colorspace = "bt2020" if hdr_dst else "itu709"
    if high_bit_depth:
        array = frame.to_ndarray(format="rgb48le", src_colorspace=src_colorspace)
        return array.astype(np.float32) / 65535.0
    return frame.to_ndarray(format="rgb24", src_colorspace=src_colorspace).astype(np.float32) / 255.0


def _rgb_to_frame(rgb, video_stream, target_space, hdr):
    rgb = np.clip(rgb, 0.0, 1.0)
    if (
        not hdr
        and target_space == "sRGB"
        and video_stream.pix_fmt == "yuv420p"
        and rgb.shape[0] == video_stream.height
        and rgb.shape[1] == video_stream.width
        and (video_stream.width % 2 == 0)
        and (video_stream.height % 2 == 0)
        and getattr(video_stream.codec_context, "color_range", 1) != 2
    ):
        return _rgb_to_yuv420p_bt709_frame(rgb, video_stream.width, video_stream.height, target_space)
    if bool(hdr) or _is_high_bit_depth_pix_fmt(video_stream.pix_fmt):
        array = np.rint(rgb * 65535.0).astype(np.uint16)
        frame = av.VideoFrame.from_ndarray(array, format="rgb48le")
    else:
        array = np.rint(rgb * 255.0).astype(np.uint8)
        frame = av.VideoFrame.from_ndarray(array, format="rgb24")
    frame = frame.reformat(width=video_stream.width, height=video_stream.height,
                           format=video_stream.pix_fmt,
                           dst_colorspace=video_stream.codec_context.colorspace)
    set_video_color_properties(frame, target_space)
    return frame


def _decode_overlap(overlap_path, target_space, width, height, rate, color_mod, *,
                    framing_mode="center_crop", crop_x=0.0, reframe=False):
    """Decode saved overlap sidecar into float32 [M, H, W, 3] in `target_space`, or None if incompatible."""
    try:
        with av.open(overlap_path) as container:
            stream = container.streams.video[0]
            if stream.average_rate is not None and abs(float(stream.average_rate) - float(rate)) > 1e-2:
                return None
            source_space = video_stream_color_space(stream) or "sRGB"
            decoded = [
                _frame_to_rgb(
                    frame, source_space, target_space, width, height, color_mod,
                    framing_mode=framing_mode, crop_x=crop_x, reframe=reframe,
                )
                for frame in container.decode(stream)
            ]
    except (OSError, ValueError, IndexError, av.error.FFmpegError):
        return None
    return np.stack(decoded, axis=0) if decoded else None


def _apply_exposure_gain(rgb, gain, space="sRGB", color_mod=None):
    """Apply scalar exposure `gain` to float32 `[..., 3]` RGB in `space` (`'sRGB'`, `'HDR'`, or `'HDR PQ'`).

    For sRGB, performs fast float32 scaling. For HDR (HLG/PQ), applies gain in perceptual sRGB projection and
    transfers the delta back to `space`, matching `ClipColorGrader.grade_in_space` so highlights above SDR white
    are preserved instead of multiplying raw non-linear transfer code values."""
    arr = np.asarray(rgb, dtype=np.float32)
    if arr.size == 0 or abs(float(gain) - 1.0) < 1e-7:
        return np.clip(arr, 0.0, 1.0)
    hdr_spaces = getattr(color_mod, "HDR_SPACES", ("HDR", "HDR PQ"))
    if space not in hdr_spaces:
        return np.clip(arr * np.float32(gain), 0.0, 1.0)
    if color_mod is None:
        from . import color as color_mod
    t_in = torch.from_numpy(np.ascontiguousarray(arr, dtype=np.float32))
    sdr_before = color_mod.convert(t_in, space, "sRGB").clamp(0.0, 1.0)
    sdr_after = (sdr_before * float(gain)).clamp(0.0, 1.0)
    hdr_delta = (
        color_mod.convert(sdr_after, "sRGB", space)
        - color_mod.convert(sdr_before, "sRGB", space)
    ).numpy()
    return np.clip(arr + hdr_delta, 0.0, 1.0)


def _grader_affects_overlap(next_grader):
    """Return True when `next_grader` has a non-identity LUT or an active frame-0 boundary ramp."""
    if next_grader is None:
        return False
    has_ramp = (
        next_grader.boundary_ramp_frames > 0
        and any(abs(v) > 1e-4 for v in next_grader.boundary_delta_lab)
    )
    return (not next_grader.is_identity) or has_ramp


def _grade_overlap_frames(overlap_rgb, next_grader, space, color_mod, total_frames=1):
    """Grade decoded continuation overlap frames at frame 0 of the incoming clip.

    Applies `next_grader.grade_in_space(..., frame_idx=0, total_frames=...)` whenever `next_grader` has a
    non-identity LUT or an active boundary ramp (`boundary_ramp_frames > 0` and non-zero `boundary_delta_lab`),
    so `_blend_continuation_seam` measures only residual luminance deltas after the frame-0 boundary ramp."""
    if overlap_rgb is None or len(overlap_rgb) == 0 or not _grader_affects_overlap(next_grader):
        return overlap_rgb
    clip_frames = max(1, int(total_frames))
    return np.stack(
        [
            next_grader.grade_in_space(
                o_frame, space, color_mod, frame_idx=0, total_frames=clip_frames
            )
            for o_frame in overlap_rgb
        ],
        axis=0,
    )


def _blend_continuation_seam(tail_frames, overlap_frames, k, hdr, *, space=None, color_mod=None):
    """Blend `tail_frames` (end of Box A) into `overlap_frames` (Box B's decoded overlap right before trim).

    Replaces Box A's trailing `k - 1` duplicate/pad frames with Box B's true cross-seam interpolated midpoints,
    linearly crossfades the preceding `min(available, 3 * k)` identical carried frames, and computes a bounded
    exposure gain (`[0.88, 1.12]`) to carry into Box B's opening frames. Skipped cleanly if the overlap does not
    match Box A's tail (e.g. a stale re-render).
    Returns `(output_frames, incoming_gain_for_next_box, applied)` preserving `len(tail_frames)` exactly."""
    if not tail_frames or overlap_frames is None or len(overlap_frames) == 0:
        return tail_frames, 1.0, False
    t_tail = len(tail_frames)
    m = len(overlap_frames)
    replace_tail = min(max(0, k - 1), max(0, m - 1), max(0, t_tail - 1))
    carried = overlap_frames[:m - replace_tail]
    blend_len = min(len(carried), 3 * max(1, k), t_tail - replace_tail)
    if blend_len < 1:
        return tail_frames, 1.0, False

    a_start = t_tail - replace_tail - blend_len
    a_end = t_tail - replace_tail
    a_match = np.stack(tail_frames[a_start:a_end], axis=0)
    o_match = carried[-blend_len:]

    target_space = space if space is not None else ("HDR" if hdr else "sRGB")
    is_hdr = target_space in getattr(color_mod, "HDR_SPACES", ("HDR", "HDR PQ"))
    if is_hdr:
        if color_mod is None:
            from . import color as color_mod
        a_luma_rgb = color_mod.convert(
            torch.from_numpy(np.ascontiguousarray(a_match, dtype=np.float32)),
            target_space,
            "sRGB",
        ).clamp(0.0, 1.0).numpy()
        o_luma_rgb = color_mod.convert(
            torch.from_numpy(np.ascontiguousarray(o_match, dtype=np.float32)),
            target_space,
            "sRGB",
        ).clamp(0.0, 1.0).numpy()
        y_a = float((a_luma_rgb @ _BT709).mean())
        y_o = float((o_luma_rgb @ _BT709).mean())
    else:
        y_a = float((a_match @ _BT709).mean())
        y_o = float((o_match @ _BT709).mean())
    if y_a >= 0.02 and y_o >= 0.02:
        gain = float(np.clip(y_a / y_o, OVERLAP_EXPOSURE_GAIN_MIN, OVERLAP_EXPOSURE_GAIN_MAX))
        if abs(gain - 1.0) < 0.005:
            gain = 1.0
    else:
        gain = 1.0

    o_adj = _apply_exposure_gain(o_match, gain, target_space, color_mod)
    aligned_mad = float(np.abs(a_match - o_adj).mean())
    raw_mad = float(np.abs(a_match - o_match).mean())
    if aligned_mad > OVERLAP_MAX_ALIGNED_MAD or raw_mad > OVERLAP_MAX_RAW_MAD:
        return tail_frames, 1.0, False

    out = list(tail_frames)
    for j in range(blend_len):
        alpha = (j + 1) / (blend_len + 1)
        out[a_start + j] = np.clip((1.0 - alpha) * a_match[j] + alpha * o_adj[j], 0.0, 1.0)
    if replace_tail > 0:
        o_mid = _apply_exposure_gain(overlap_frames[m - replace_tail:], gain, target_space, color_mod)
        for r in range(replace_tail):
            out[a_end + r] = o_mid[r]
    return out, gain, True


def _active_seams(windows, signatures, rate, seams):
    """Validate optional per-window incoming continuation seams aligned with `windows`."""
    if not seams:
        return [None] * len(windows)
    result = [None] * len(windows)
    if float(rate) < 24.0 - 1e-3:
        return result
    for idx in range(1, min(len(windows), len(seams))):
        seam = seams[idx]
        if not isinstance(seam, dict) or not seam.get("overlap") or not os.path.isfile(seam["overlap"]):
            continue
        if windows[idx][1] != 0:
            continue
        if signatures[idx - 1][4] != rate or signatures[idx][4] != rate:
            continue
        prev_video, prev_start, prev_frames = windows[idx - 1]
        if prev_frames is not None:
            prev_total = _source_frames(prev_video, 0, None)
            if prev_start + prev_frames < prev_total:
                continue
        result[idx] = seam
    return result


def _active_transitions(windows, transitions):
    """Validate optional per-window incoming deterministic visual cut transitions aligned with `windows`."""
    from . import cut_transitions

    if not transitions:
        return [None] * len(windows)
    result = [None] * len(windows)
    for idx in range(1, min(len(windows), len(transitions))):
        tr = transitions[idx]
        if cut_transitions.is_visual_active(tr):
            result[idx] = {
                "type": tr["type"],
                "frames": int(tr["frames"]),
                "direction": tr.get("direction", "left"),
            }
    return result


def build_full_video(path, videos, audio, crf, size=None, temporary=None, *, seams=None, transitions=None,
                     preset="medium", report=None, color_match="off", window_scenes=None, window_grades=None,
                     look_lut=None, lut_dir=None, codec=None,
                     container_format=None, video_bitrate=None, audio_format="aac", audio_bitrate=None,
                     caption_burn_in=None, check_cancel=None, output_trim=None, clock_origin=None, stage_only=False,
                     framing_mode="center_crop", window_crop_x=None):
    """Concatenate segment videos into `path` with `audio` = (waveform, sample_rate) or None. Each video is a path, or
    (path, first frame, frames) for a window of it.
    Videos may differ in frame rate, size, aspect ratio, colour space and codec: the join takes
    the best of them (the highest frame rate, repeating frames of slower videos; HDR when any video is HDR, converting
    SDR into it; the smallest clip's dimensions, or `size` = (width, height) when given). Larger clips are resized
    to those dimensions, including when their aspect ratios differ. Every window keeps its duration.
    When `seams` provides saved continuation overlap sidecars, matching continuation boundaries replace trailing
    interpolator duplicate frames with true cross-seam midpoints, crossfade the overlapping carried frames, and
    smoothly decay residual exposure steps across the join.
    When `transitions` provides active deterministic visual cut transitions (`cross_dissolve`, `dip_to_black`,
    `dip_to_white`, `wipe`), blends frames in-place across the cut boundary in HDR-safe float32 RGB using available
    trim handles or surviving edge frames while preserving exact total frame count.
    Packets are copied when every file has the same encoding, every window starts at its first frame, no seam
    blending or visual transitions are needed, and the requested output is standard MP4 with matching codec and
    default AAC audio; otherwise the frames are re-encoded in the requested codec (or the first video's codec).
    When `stage_only=True`, leaves the muxed output in the temporary file instead of calling `_replace(temporary, path)`
    and returns `(temporary_path, note)` so the caller can promote or discard it under lock.
    Returns (written path or None, note)."""
    if check_cancel is not None:
        check_cancel()
    from . import color, cut_transitions
    windows = [(video, 0, None) if isinstance(video, str) else tuple(video) for video in videos]
    signatures = [_signature(video) for video, _, _ in windows]
    first = signatures[0]
    rate = max(signature[4] for signature in signatures)
    space = color.target_space([signature[5] for signature in signatures])
    hdr = space in color.HDR_SPACES
    width, height = size or min((signature[2:4] for signature in signatures), key=lambda pair: pair[0] * pair[1])
    if size is not None:
        width = max(2, int(width) - (int(width) % 2))
        height = max(2, int(height) - (int(height) % 2))
    has_crop_x = bool(window_crop_x and any(abs(float(x or 0.0)) > 1e-6 for x in window_crop_x))
    size_differs = any(sig[2:4] != (width, height) for sig in signatures)
    has_reframe = (
        (size is not None and (size_differs or framing_mode != "center_crop" or has_crop_x))
        or framing_mode != "center_crop"
    )
    active_seams = _active_seams(windows, signatures, rate, seams)
    active_trs = _active_transitions(windows, transitions)
    has_seams = any(item is not None for item in active_seams)
    has_transitions = any(item is not None for item in active_trs)
    from . import clip_edits
    has_user_grades = (
        clip_edits.is_look_lut_active(clip_edits.normalize_look_lut(look_lut) if look_lut is not None else None)
        or any(clip_edits.is_color_grade_active(g) for g in (window_grades or ()))
        or any(
            isinstance(meta, dict) and clip_edits.is_color_grade_active(meta.get("color_grade"))
            for meta in (window_scenes or ())
        )
    )
    window_graders = None
    graded_clips = 0
    if color_match != "off" or has_user_grades:
        from . import sequence_mastering
        if color_match not in sequence_mastering.COLOR_MATCH_MODES:
            raise ValueError(
                f"H3 Timeline: color_match must be one of {', '.join(repr(m) for m in sequence_mastering.COLOR_MATCH_MODES)}"
            )
        window_graders = sequence_mastering.prepare_window_graders(
            windows, signatures, width, height, color,
            color_match=color_match,
            window_scenes=window_scenes,
            window_grades=window_grades,
            look_lut=look_lut,
            lut_dir=lut_dir,
        )
        graded_clips = sum(1 for g in window_graders if g.has_any_grade)
    has_color_grade = graded_clips > 0
    source_codec = CODEC_OF_STREAM.get(first[0], "H.264")
    target_codec = codec or source_codec
    target_ext = os.path.splitext(path)[1].lower() or ".mp4"
    target_container = (container_format or target_ext.lstrip(".")).lower()
    target_audio_fmt = str(audio_format or "aac").lower()
    has_burn_in = caption_burn_in is not None and getattr(caption_burn_in, "has_cues", True)
    custom_encode = (
        target_container != "mp4"
        or target_codec != source_codec
        or target_codec not in ("H.264", "HEVC")
        or video_bitrate is not None
        or target_audio_fmt != "aac"
        or (audio_bitrate is not None and int(audio_bitrate) != AUDIO_BIT_RATE)
        or has_burn_in
        or has_reframe
    )
    if clock_origin is None:
        clip0_clock = None
        clip0_src_start = 0
        win0_clock = Fraction(0)
    else:
        if isinstance(clock_origin, tuple):
            clip0_clock = Fraction(clock_origin[0])
            clip0_full_first = int(clock_origin[1])
        else:
            clip0_clock = Fraction(clock_origin)
            clip0_full_first = 0
        src0_rate = Fraction(signatures[0][4])
        clip0_src_start = round(Fraction(clip0_full_first, 24) * src0_rate) if clip0_full_first else 0
        win0_clock = clip0_clock + Fraction(windows[0][1] - clip0_src_start, src0_rate)
    has_output_trim = output_trim is not None
    if has_output_trim:
        if len(output_trim) == 3:
            eff_pad_in, trim_in_frame, trim_out_frame = output_trim
            pad_start_out = (
                round(Fraction(int(eff_pad_in), 24) * Fraction(rate))
                if clock_origin is None
                else round(win0_clock * Fraction(rate))
            )
            in_out = round(Fraction(int(trim_in_frame), 24) * Fraction(rate))
            out_out = round(Fraction(int(trim_out_frame), 24) * Fraction(rate))
            trim_start = max(0, in_out - pad_start_out)
            trim_count = max(1, out_out - in_out)
        else:
            trim_start = max(0, int(output_trim[0]))
            trim_count = max(0, int(output_trim[1]))
        trim_end = trim_start + trim_count
    else:
        trim_start, trim_end = 0, None
    formats_match = (all(signature[:2] == first[:2] and signature[2:4] == (width, height) and signature[4:] == first[4:]
                         for signature in signatures)
                     and all(start == 0 for _, start, _ in windows))
    copy = (formats_match and not has_seams and not has_transitions and not has_color_grade
            and not custom_encode and not has_output_trim)
    k_mult = _fps_multiplier(float(rate))
    decay_len = max(1, round(OVERLAP_EXPOSURE_DECAY_SECONDS * float(rate)))
    if temporary is None:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd, temporary = tempfile.mkstemp(
            dir=parent or ".",
            prefix=f".{os.path.basename(path)}.",
            suffix=f".tmp{target_ext}",
        )
        os.close(fd)
    converted = set()
    blended_seams = 0
    applied_transitions = 0
    # Precompute frame picks & transition spans when re-encoding with active visual transitions.
    pre_picks = None
    pre_src_counts = None
    tr_spans = [(0, 0)] * len(windows)
    if not copy and has_transitions:
        pre_picks = []
        pre_src_counts = []
        pre_clock = win0_clock
        for idx, ((video, start, frames), signature) in enumerate(zip(windows, signatures)):
            src_count = _source_frames(video, start, frames)
            pre_src_counts.append(src_count)
            if idx == 0 and clip0_clock is not None:
                p, pre_clock = _picks(
                    start, src_count, signature[4], rate, pre_clock,
                    clip_origin=clip0_clock, clip_start=clip0_src_start,
                )
            else:
                p, pre_clock = _picks(start, src_count, signature[4], rate, pre_clock)
            pre_picks.append(p)
        for idx in range(1, len(windows)):
            tr = active_trs[idx]
            if tr is not None:
                tr_out_frames = max(1, round(tr["frames"] * float(rate) / 24.0))
                tr_spans[idx] = cut_transitions.transition_span(tr_out_frames, len(pre_picks[idx - 1]), len(pre_picks[idx]))
    try:
        with av.open(windows[0][0]) as template, av.open(temporary, mode="w") as container:
            if copy:
                video_stream = container.add_stream_from_template(template.streams.video[0], opaque=True)
                if first[0] == "hevc":
                    video_stream.codec_tag = "hvc1"  # the mp4 muxer would otherwise write hev1, which Apple refuses
            else:
                video_stream = _add_video_stream(container, rate, width, height, crf, space,
                                                 target_codec, preset=preset,
                                                 threads=_export_encoder_threads(),
                                                 video_bitrate=video_bitrate)
            audio_stream = (_add_audio_stream(container, *audio, audio_format=target_audio_fmt,
                                              audio_bitrate=audio_bitrate)
                            if audio is not None else None)
            offset, rendered, encoded = Fraction(0), 0, 0
            clock = win0_clock
            rate_float = float(rate)

            def _encode_rgb_frame(rgb_arr):
                nonlocal rendered, encoded
                frame_idx = rendered
                rendered += 1
                if has_output_trim and not (trim_start <= frame_idx < trim_end):
                    return
                if has_burn_in:
                    rgb_arr = caption_burn_in.apply(rgb_arr, encoded / rate_float, target_space=space)
                out_frame = _rgb_to_frame(rgb_arr, video_stream, space, hdr)
                out_frame.pts, out_frame.time_base = encoded, 1 / rate
                encoded += 1
                container.mux(video_stream.encode(out_frame))

            incoming_gain = 1.0
            pending_tr = None  # {"tr", "left", "right", "a_tail": [rgb], "a_handles": [rgb], "a_last": rgb}
            for idx, ((video, start, frames), signature) in enumerate(zip(windows, signatures)):
                if not copy and has_output_trim and rendered >= trim_end and pending_tr is None:
                    break
                if check_cancel is not None:
                    check_cancel()
                with av.open(video) as source_container:
                    source = source_container.streams.video[0]
                    if not copy:
                        source_space = signature[5]
                        source_rate = Fraction(signature[4])
                        if pre_picks is not None:
                            picks = pre_picks[idx]
                            src_count = pre_src_counts[idx]
                        else:
                            src_count = _source_frames(video, start, frames)
                            if idx == 0 and clip0_clock is not None:
                                picks, clock = _picks(
                                    start, src_count, source_rate, rate, clock,
                                    clip_origin=clip0_clock, clip_start=clip0_src_start,
                                )
                            else:
                                picks, clock = _picks(start, src_count, source_rate, rate, clock)
                        convert = source_space != space
                        if convert:
                            converted.add(os.path.basename(video))
                        next_seam = active_seams[idx + 1] if idx + 1 < len(active_seams) else None
                        grader = window_graders[idx] if window_graders is not None else None
                        next_tr = active_trs[idx + 1] if idx + 1 < len(active_trs) else None
                        next_left, next_right = tr_spans[idx + 1] if idx + 1 < len(tr_spans) else (0, 0)
                        if next_tr is not None and next_left + next_right > 0:
                            next_seam = None  # visual cut transition owns the cut boundary
                        tail_keep = min(len(picks), 3 * k_mult + max(0, k_mult - 1)) if next_seam is not None else 0
                        tr_tail_keep = next_left if (next_tr is not None and next_left + next_right > 0) else 0
                        tail_start = len(picks) - tail_keep
                        tr_tail_start = len(picks) - tr_tail_keep
                        tail_buf = []
                        tr_tail_buf = []
                        tr_a_handles = []
                        # Incoming transition state from previous window
                        in_tr = pending_tr
                        pending_tr = None
                        in_left = in_tr["left"] if in_tr is not None else 0
                        in_right = in_tr["right"] if in_tr is not None else 0
                        in_total = in_left + in_right
                        b_pre_handles = {}
                        b_pre_indices = (
                            [
                                max(0, start + math.floor((k - in_left + Fraction(1, 2)) * source_rate / rate))
                                for k in range(in_left)
                            ]
                            if (in_tr is not None and picks and in_left > 0)
                            else []
                        )
                        b_pre_needed = {h for h in b_pre_indices if h < picks[0]} if picks else set()
                        in_a_flushed = False
                        a_end_src = start + src_count
                        a_post_indices = (
                            [
                                a_end_src + math.floor((j + Fraction(1, 2)) * source_rate / rate)
                                for j in range(next_right)
                            ]
                            if (next_tr is not None and next_right > 0 and picks)
                            else []
                        )
                        a_post_needed = set(a_post_indices)
                        a_post_max = max(a_post_needed) if a_post_needed else -1
                        a_post_decoded = {}
                        last_visible_rgb = None
                        win_crop_x = (
                            float(window_crop_x[idx])
                            if (window_crop_x and idx < len(window_crop_x) and window_crop_x[idx] is not None)
                            else 0.0
                        )
                        position = 0
                        for number, frame in enumerate(source_container.decode(source)):
                            if check_cancel is not None and (number % _CANCEL_CHECK_INTERVAL == 0):
                                check_cancel()
                            # Collect incoming B pre-roll trim handles before picks[0]
                            if in_tr is not None and not in_a_flushed and number in b_pre_needed:
                                b_handle_rgb = _frame_to_rgb(
                                    frame, source_space, space, width, height, color,
                                    framing_mode=framing_mode, crop_x=win_crop_x, reframe=has_reframe,
                                )
                                if grader is not None and (not grader.is_identity or grader.has_user_grade):
                                    b_handle_rgb = grader.grade_in_space(
                                        b_handle_rgb, space, color, frame_idx=0, total_frames=len(picks)
                                    )
                                b_pre_handles[number] = b_handle_rgb
                                continue
                            if position >= len(picks):
                                # Collect outgoing A post-roll trim handles after picks[-1]
                                if a_post_needed and number <= a_post_max:
                                    if number in a_post_needed:
                                        a_handle_rgb = _frame_to_rgb(
                                            frame, source_space, space, width, height, color,
                                            framing_mode=framing_mode, crop_x=win_crop_x, reframe=has_reframe,
                                        )
                                        if grader is not None and (not grader.is_identity or grader.has_user_grade):
                                            a_handle_rgb = grader.grade_in_space(
                                                a_handle_rgb,
                                                space,
                                                color,
                                                frame_idx=max(0, len(picks) - 1),
                                                total_frames=len(picks),
                                            )
                                        a_post_decoded[number] = a_handle_rgb
                                    if number >= a_post_max:
                                        break
                                    continue
                                break
                            if number < picks[position]:
                                continue
                            rgb_cached = None
                            base_frame = None
                            while position < len(picks) and picks[position] == number:
                                # Flush pending A-side transition frames once B[0] is available
                                if in_tr is not None and not in_a_flushed:
                                    if rgb_cached is None:
                                        rgb_cached = _frame_to_rgb(
                                            frame, source_space, space, width, height, color,
                                            framing_mode=framing_mode, crop_x=win_crop_x, reframe=has_reframe,
                                        )
                                    b0_rgb = rgb_cached
                                    if grader is not None and (not grader.is_identity or grader.has_user_grade):
                                        b0_rgb = grader.grade_in_space(
                                            b0_rgb, space, color, frame_idx=0, total_frames=len(picks)
                                        )
                                    tr_info = in_tr["tr"]
                                    for k, a_rgb in enumerate(in_tr["a_tail"]):
                                        progress = (k + 0.5) / max(1, in_total)
                                        h_idx = b_pre_indices[k] if k < len(b_pre_indices) else picks[0]
                                        b_ref = b_pre_handles.get(h_idx, b0_rgb)
                                        blended_rgb = cut_transitions.blend_frame(
                                            a_rgb, b_ref, tr_info["type"], progress, tr_info["direction"], space=space
                                        )
                                        _encode_rgb_frame(blended_rgb)
                                    in_a_flushed = True
                                    applied_transitions += 1

                                needs_grade = grader is not None and (
                                    not grader.is_identity
                                    or grader.has_user_grade
                                    or (grader.boundary_ramp_frames > 0 and position < grader.boundary_ramp_frames)
                                )
                                in_b_blend = in_tr is not None and position < in_right
                                needs_gain = incoming_gain != 1.0 and position < decay_len
                                in_tail = tail_keep > 0 and position >= tail_start
                                in_tr_tail = tr_tail_keep > 0 and position >= tr_tail_start
                                need_last_rgb = (next_tr is not None and next_left == 0 and next_right > 0 and position == len(picks) - 1)
                                emit_now = (not has_output_trim) or (trim_start <= rendered < trim_end)
                                if not emit_now and not in_tr_tail and not in_tail and not need_last_rgb:
                                    rendered += 1
                                    position += 1
                                    continue
                                needs_caption = emit_now and has_burn_in and caption_burn_in.has_caption_at(encoded / rate_float)
                                if needs_grade or in_b_blend or needs_gain or in_tail or in_tr_tail or need_last_rgb or needs_caption or has_reframe:
                                    if rgb_cached is None:
                                        rgb_cached = _frame_to_rgb(
                                            frame, source_space, space, width, height, color,
                                            framing_mode=framing_mode, crop_x=win_crop_x, reframe=has_reframe,
                                        )
                                    rgb = rgb_cached
                                    if needs_grade:
                                        rgb = grader.grade_in_space(
                                            rgb, space, color, frame_idx=position, total_frames=len(picks)
                                        )
                                    if in_b_blend:
                                        tr_info = in_tr["tr"]
                                        progress = (in_left + position + 0.5) / max(1, in_total)
                                        a_handles = in_tr["a_handles"]
                                        a_ref = a_handles[position] if position < len(a_handles) else in_tr["a_last"]
                                        rgb = cut_transitions.blend_frame(
                                            a_ref, rgb, tr_info["type"], progress, tr_info["direction"], space=space
                                        )
                                    if needs_gain:
                                        w_decay = 0.5 * (1.0 + math.cos(math.pi * (position + 1) / (decay_len + 1)))
                                        frame_gain = 1.0 + (incoming_gain - 1.0) * w_decay
                                        rgb = _apply_exposure_gain(rgb, frame_gain, space, color)
                                    last_visible_rgb = rgb
                                    if in_tr_tail:
                                        tr_tail_buf.append(rgb.copy())
                                        position += 1
                                        continue
                                    if in_tail:
                                        tail_buf.append(rgb.copy())
                                        position += 1
                                        continue
                                    if not emit_now:
                                        rendered += 1
                                        position += 1
                                        continue
                                    if needs_caption:
                                        rgb = caption_burn_in.apply(rgb, encoded / rate_float, target_space=space)
                                    out = _rgb_to_frame(rgb, video_stream, space, hdr)
                                else:
                                    if base_frame is None:
                                        if convert:
                                            array = frame.to_ndarray(format="rgb48le", src_colorspace="bt2020"
                                                                     if source_space in color.HDR_SPACES else "itu709")
                                            rgb = color.convert(torch.from_numpy(array.astype(np.float32) / 65535),
                                                                source_space, space)
                                            base_frame = av.VideoFrame.from_ndarray(
                                                (rgb * 65535).round().numpy().astype(np.uint16), format="rgb48le")
                                            base_frame = base_frame.reformat(
                                                width=width, height=height, format=video_stream.pix_fmt,
                                                dst_colorspace=video_stream.codec_context.colorspace)
                                            set_video_color_properties(base_frame, space)
                                        elif (frame.width, frame.height) != (width, height):
                                            base_frame = frame.reformat(width=width, height=height)
                                        else:
                                            base_frame = frame
                                    # each output frame gets its own object: a decoded frame keeps its source time base,
                                    # so it is renumbered on the join's clock
                                    out = base_frame if position + 1 >= len(picks) or picks[position + 1] != number \
                                        else base_frame.reformat(format=base_frame.format.name)
                                out.pts, out.time_base = encoded, 1 / rate
                                rendered += 1
                                encoded += 1
                                position += 1
                                container.mux(video_stream.encode(out))
                        if in_tr is not None and not in_a_flushed and in_tr["a_tail"]:
                            for a_idx, a_rgb in enumerate(in_tr["a_tail"]):
                                if check_cancel is not None and (a_idx % _CANCEL_CHECK_INTERVAL == 0):
                                    check_cancel()
                                _encode_rgb_frame(a_rgb)
                            in_a_flushed = True
                        incoming_gain = 1.0
                        if next_tr is not None and next_left + next_right > 0:
                            if a_post_indices and a_post_decoded:
                                last_post = None
                                for h_idx in a_post_indices:
                                    if h_idx in a_post_decoded:
                                        last_post = a_post_decoded[h_idx]
                                    if last_post is not None:
                                        tr_a_handles.append(last_post)
                            a_last = tr_tail_buf[-1] if tr_tail_buf else last_visible_rgb
                            pending_tr = {
                                "tr": next_tr,
                                "left": next_left,
                                "right": next_right,
                                "a_tail": tr_tail_buf,
                                "a_handles": tr_a_handles,
                                "a_last": a_last,
                            }
                        elif next_seam is not None and tail_buf:
                            next_crop_x = (
                                float(window_crop_x[idx + 1])
                                if (window_crop_x and idx + 1 < len(window_crop_x) and window_crop_x[idx + 1] is not None)
                                else 0.0
                            )
                            overlap_rgb = _decode_overlap(
                                next_seam["overlap"], space, width, height, rate, color,
                                framing_mode=framing_mode, crop_x=next_crop_x, reframe=has_reframe,
                            )
                            next_grader = (
                                window_graders[idx + 1]
                                if (window_graders is not None and idx + 1 < len(window_graders))
                                else None
                            )
                            if overlap_rgb is not None and _grader_affects_overlap(next_grader):
                                if pre_picks is not None and idx + 1 < len(pre_picks):
                                    next_total_frames = len(pre_picks[idx + 1])
                                elif idx + 1 < len(windows):
                                    next_video, next_start, next_frames = windows[idx + 1]
                                    next_total_frames = _source_frames(next_video, next_start, next_frames)
                                else:
                                    next_total_frames = 1
                                overlap_rgb = _grade_overlap_frames(
                                    overlap_rgb, next_grader, space, color, total_frames=next_total_frames
                                )
                            blended, incoming_gain, applied = _blend_continuation_seam(
                                tail_buf, overlap_rgb, k_mult, hdr, space=space, color_mod=color
                            )
                            if applied:
                                blended_seams += 1
                            for rgb_idx, rgb in enumerate(blended):
                                if check_cancel is not None and (rgb_idx % _CANCEL_CHECK_INTERVAL == 0):
                                    check_cancel()
                                _encode_rgb_frame(rgb)
                        continue
                    origin, count = None, 0
                    end = None if frames is None else start + frames
                    for pkt_idx, packet in enumerate(source_container.demux(source)):
                        if check_cancel is not None and (pkt_idx % _CANCEL_CHECK_INTERVAL == 0):
                            check_cancel()
                        if packet.pts is None or packet.size == 0:
                            continue
                        if end is not None and count >= end:
                            break
                        if origin is None:
                            origin = packet.pts
                        shift = offset / packet.time_base - origin
                        packet.pts = round(packet.pts + shift)
                        packet.dts = round(packet.dts + shift) if packet.dts is not None else packet.pts
                        packet.stream = video_stream
                        container.mux(packet)
                        count += 1
                    encoded += count
                    offset += Fraction(count) / source.average_rate
            if not copy and pending_tr is not None and pending_tr["a_tail"]:
                for a_idx, a_rgb in enumerate(pending_tr["a_tail"]):
                    if check_cancel is not None and (a_idx % _CANCEL_CHECK_INTERVAL == 0):
                        check_cancel()
                    _encode_rgb_frame(a_rgb)
                pending_tr = None
            if check_cancel is not None:
                check_cancel()
            if not copy:
                container.mux(video_stream.encode(None))
            if audio_stream is not None:
                if check_cancel is not None:
                    check_cancel()
                _mux_audio(container, audio_stream, *audio, audio_format=target_audio_fmt)
        if check_cancel is not None:
            check_cancel()
        if stage_only:
            written, note = temporary, ""
        else:
            written, note = _replace(temporary, path)
        temporary = None
    finally:
        if temporary and os.path.exists(temporary):
            os.remove(temporary)
    if isinstance(report, dict):
        report["copy"] = bool(copy)
        report["frames"] = int(encoded)
        report["blended_seams"] = int(blended_seams)
        if color_match != "off":
            report["color_graded_clips"] = int(graded_clips)
        report["applied_transitions"] = int(applied_transitions)
    if not copy:
        details = []
        if len({signature[4] for signature in signatures}) > 1:
            details.append(f"clips joined at {float(rate):g} fps")
        if converted:
            details.append(f"{len(converted)} clip{'s' if len(converted) > 1 else ''} converted to {space}")
        if len({signature[2:4] for signature in signatures}) > 1 or size:
            details.append(f"scaled to {width}x{height}")
        if blended_seams:
            details.append(f"blended {blended_seams} continuation seam{'s' if blended_seams != 1 else ''}")
        if graded_clips:
            details.append(f"color-matched {graded_clips} clip{'s' if graded_clips != 1 else ''} ({color_match})")
        if formats_match and blended_seams and graded_clips:
            joined = (
                f"Blended {blended_seams} continuation seam{'s' if blended_seams != 1 else ''} and "
                f"color-matched {graded_clips} clip{'s' if graded_clips != 1 else ''} ({color_match})."
            )
        elif formats_match and graded_clips:
            joined = f"Color-matched {graded_clips} clip{'s' if graded_clips != 1 else ''} ({color_match})."
        elif formats_match and blended_seams:
            joined = f"Blended {blended_seams} continuation seam{'s' if blended_seams != 1 else ''}."
        elif formats_match:
            joined = "Skipped mismatched continuation seam overlap; re-encoded full video."
        else:
            joined = ("Segment encodings differ, so the full video was re-encoded"
                      + (f" ({', '.join(details)})" if details else "") + ".")
        note = (joined + " " + note).strip()
    return written, note


def stitch_extended_waveform(
    base_waveform,
    base_sample_rate,
    ext_waveform,
    ext_sample_rate,
    *,
    direction: str,
    base_frames: int,
    anchor_context_frames: int,
    stitched_frames: int,
    crossfade_seconds: float = CROSSFADE_SECONDS,
):
    """Stitch prior take waveform and generative-extend waveform with a raised-cosine crossfade across the anchor seam.

    Returns `(stitched_waveform [C, S], target_sample_rate)` or `(None, None)` when neither side has audio.
    """
    if direction not in ("head", "tail"):
        raise ValueError(f"stitch_extended_waveform: direction must be 'head' or 'tail', got {direction!r}")
    if base_waveform is None and ext_waveform is None:
        return None, None
    target_sr = int(ext_sample_rate or base_sample_rate or 0)
    if target_sr <= 0:
        return None, None

    def _chan_count(w):
        if w.ndim == 1:
            return 1
        return int(w.shape[-2])

    channels = min(2, max(_chan_count(w) for w in (base_waveform, ext_waveform) if w is not None))

    def _prep(w, sr):
        if w is None:
            return None
        t = w.float().cpu()
        if t.ndim == 1:
            t = t.unsqueeze(0)
        elif t.ndim == 3:
            t = t[0]
        if sr and int(sr) > 0 and int(sr) != target_sr and t.shape[-1] > 0:
            import comfy.audio
            t = comfy.audio.resample(t, int(sr), target_sr)
        if t.shape[0] >= channels:
            t = t[:channels]
        else:
            t = t.repeat(math.ceil(channels / t.shape[0]), 1)[:channels]
        return t

    base_w = _prep(base_waveform, base_sample_rate)
    ext_w = _prep(ext_waveform, ext_sample_rate)
    target_samples = sample_at_frame(int(stitched_frames), target_sr)
    out = torch.zeros((channels, target_samples), dtype=torch.float32)

    if direction == "tail":
        seam = min(target_samples, sample_at_frame(int(base_frames), target_sr))
        base_ticks = ticks_for_frames(int(base_frames))
        tail_start_tick = audio_tail_start(int(base_frames), base_ticks, int(anchor_context_frames))
        tail_start_sample = round(tail_start_tick * target_sr / AUDIO_TICKS_PER_SECOND)
        if base_w is not None and tail_start_sample <= base_w.shape[1] < seam:
            seam = base_w.shape[1]
        ext_local = max(0, seam - tail_start_sample)
        if base_w is not None:
            n_base = min(seam, base_w.shape[1])
            if n_base > 0:
                out[:, :n_base] = base_w[:, :n_base]
        if ext_w is not None:
            tail_avail = max(0, ext_w.shape[1] - ext_local)
            tail_want = max(0, target_samples - seam)
            n_tail = min(tail_avail, tail_want)
            if n_tail > 0:
                out[:, seam:seam + n_tail] = ext_w[:, ext_local:ext_local + n_tail]
            if base_w is not None and crossfade_seconds > 0 and ext_w.shape[1] >= ext_local and base_w.shape[1] >= seam:
                xf = min(
                    round(float(crossfade_seconds) * target_sr),
                    ext_local,
                    seam,
                )
                if xf > 0:
                    t = (torch.arange(xf, dtype=torch.float32) + 0.5) / xf
                    w = 0.5 * (1.0 - torch.cos(math.pi * t))
                    ext_pre = ext_w[:, ext_local - xf:ext_local]
                    out[:, seam - xf:seam] = out[:, seam - xf:seam] * (1.0 - w) + ext_pre * w
    else:
        added_frames = max(0, int(stitched_frames) - int(base_frames))
        ext_run_frames = added_frames + int(anchor_context_frames)
        ext_run_ticks = ticks_for_frames(ext_run_frames)
        anchor_start_tick = audio_tail_start(ext_run_frames, ext_run_ticks, int(anchor_context_frames))
        ext_anchor_sample = min(target_samples, round(anchor_start_tick * target_sr / AUDIO_TICKS_PER_SECOND))
        if ext_w is not None:
            n_pre = min(ext_anchor_sample, ext_w.shape[1])
            if n_pre > 0:
                out[:, :n_pre] = ext_w[:, :n_pre]
        if base_w is not None:
            base_want = max(0, target_samples - ext_anchor_sample)
            n_base = min(base_want, base_w.shape[1])
            if n_base > 0:
                out[:, ext_anchor_sample:ext_anchor_sample + n_base] = base_w[:, :n_base]
            if ext_w is not None and crossfade_seconds > 0 and ext_w.shape[1] > ext_anchor_sample:
                ext_post_avail = max(0, ext_w.shape[1] - ext_anchor_sample)
                xf = min(
                    round(float(crossfade_seconds) * target_sr),
                    ext_post_avail,
                    n_base,
                    sample_at_frame(int(anchor_context_frames), target_sr),
                )
                if xf > 0:
                    t = (torch.arange(xf, dtype=torch.float32) + 0.5) / xf
                    w = 0.5 * (1.0 - torch.cos(math.pi * t))
                    ext_post = ext_w[:, ext_anchor_sample:ext_anchor_sample + xf]
                    out[:, ext_anchor_sample:ext_anchor_sample + xf] = (
                        ext_post * (1.0 - w) + out[:, ext_anchor_sample:ext_anchor_sample + xf] * w
                    )

    return out, target_sr


def _blend_head_extend_seam(head_frames, suffix_overlap, hdr, *, space=None, color_mod=None):
    """Blend `suffix_overlap` (extension's decoded suffix anchor) into `head_frames` (opening of prior take).

    Symmetric counterpart to `_blend_continuation_seam`: aligns exposure across the head-extend seam with a bounded
    gain (`[0.88, 1.12]`), linearly crossfades the overlapping frames into `head_frames`, and skips cleanly when
    the overlap does not match. Returns `(blended_head_frames, precursor_gain, applied)`.
    """
    if not head_frames or suffix_overlap is None or len(suffix_overlap) == 0:
        return head_frames, 1.0, False
    blend_len = min(len(head_frames), len(suffix_overlap))
    if blend_len < 1:
        return head_frames, 1.0, False

    p_match = np.stack(head_frames[:blend_len], axis=0)
    e_match = suffix_overlap[:blend_len]

    target_space = space if space is not None else ("HDR" if hdr else "sRGB")
    is_hdr = target_space in getattr(color_mod, "HDR_SPACES", ("HDR", "HDR PQ"))
    if is_hdr:
        if color_mod is None:
            from . import color as color_mod
        p_luma_rgb = color_mod.convert(
            torch.from_numpy(np.ascontiguousarray(p_match, dtype=np.float32)),
            target_space,
            "sRGB",
        ).clamp(0.0, 1.0).numpy()
        e_luma_rgb = color_mod.convert(
            torch.from_numpy(np.ascontiguousarray(e_match, dtype=np.float32)),
            target_space,
            "sRGB",
        ).clamp(0.0, 1.0).numpy()
        y_p = float((p_luma_rgb @ _BT709).mean())
        y_e = float((e_luma_rgb @ _BT709).mean())
    else:
        y_p = float((p_match @ _BT709).mean())
        y_e = float((e_match @ _BT709).mean())
    if y_p >= 0.02 and y_e >= 0.02:
        gain = float(np.clip(y_p / y_e, OVERLAP_EXPOSURE_GAIN_MIN, OVERLAP_EXPOSURE_GAIN_MAX))
        if abs(gain - 1.0) < 0.005:
            gain = 1.0
    else:
        gain = 1.0

    e_adj = _apply_exposure_gain(e_match, gain, target_space, color_mod)
    aligned_mad = float(np.abs(p_match - e_adj).mean())
    raw_mad = float(np.abs(p_match - e_match).mean())
    if aligned_mad > OVERLAP_MAX_ALIGNED_MAD or raw_mad > OVERLAP_MAX_RAW_MAD:
        return head_frames, 1.0, False

    out = list(head_frames)
    for j in range(blend_len):
        alpha = (j + 1) / (blend_len + 1)
        out[j] = np.clip((1.0 - alpha) * e_adj[j] + alpha * p_match[j], 0.0, 1.0)
    return out, gain, True


def stitch_extended_video_frames(
    prior_video_path: str,
    ext_images: torch.Tensor,
    *,
    direction: str,
    fps: float,
    anchor_context_frames: int,
    generated_new_frames: int,
    base_played: int | None = None,
    color_space: str = "sRGB",
    notes: list[str] | None = None,
    check_cancel=None,
):
    """Read `prior_video_path`, normalize finishing mismatches if needed, and stitch with `ext_images`.

    For `direction == 'tail'`, preserves all prior take frames and appends only the new frames after
    `anchor_context_frames` with seam blending across the anchor boundary.
    For `direction == 'head'`, prepends only the new precursor frames before `anchor_context_frames` onto the
    prior take with seam blending across the suffix anchor boundary, keeping all prior pixels intact after the seam.
    Returns `(stitched_images [N, H, W, 3] float32, prior_frame_count)`.
    """
    if direction not in ("head", "tail"):
        raise ValueError(f"stitch_extended_video_frames: direction must be 'head' or 'tail', got {direction!r}")
    if not prior_video_path or not os.path.isfile(prior_video_path):
        raise ValueError(
            f"H3 Save Segment: prior take video {os.path.basename(prior_video_path) if prior_video_path else None!r} "
            f"is missing on disk; cannot stitch generative {direction} extend video."
        )
    if check_cancel is not None:
        check_cancel()

    from . import color
    from .timing import frames_at_fps

    _, _, prior_w, prior_h, prior_rate, prior_space = _signature(prior_video_path)
    ext_t = ext_images[..., :3].float().clamp(0.0, 1.0).cpu()
    ext_h, ext_w = int(ext_t.shape[1]), int(ext_t.shape[2])
    pad_h, pad_w = ext_h % 2, ext_w % 2
    out_w, out_h = ext_w + pad_w, ext_h + pad_h
    if pad_h or pad_w:
        ext_t = torch.nn.functional.pad(
            ext_t.permute(0, 3, 1, 2), (0, pad_w, 0, pad_h), mode="replicate"
        ).permute(0, 2, 3, 1)

    target_rate = Fraction(fps).limit_denominator(1001)
    prior_rate_frac = Fraction(prior_rate) if prior_rate else Fraction(24)
    mismatches = []
    if (prior_w, prior_h) != (out_w, out_h):
        mismatches.append(f"size {prior_w}x{prior_h} -> {out_w}x{out_h}")
    if abs(float(prior_rate_frac) - float(target_rate)) > 1e-2:
        mismatches.append(f"fps {float(prior_rate_frac):g} -> {float(target_rate):g}")
    if prior_space != color_space:
        mismatches.append(f"color_space {prior_space} -> {color_space}")
    if mismatches and notes is not None:
        notes.append(
            f"Normalized prior take video ({', '.join(mismatches)}) during generative {direction} extend stitch."
        )

    src_count = _source_frames(prior_video_path, 0, None)
    if src_count < 1:
        raise ValueError(
            f"H3 Save Segment: prior take video {os.path.basename(prior_video_path)!r} has no frames."
        )
    picks, _ = _picks(0, src_count, prior_rate_frac, target_rate, Fraction(0))
    prior_frames = []
    with av.open(prior_video_path) as container:
        stream = container.streams.video[0]
        pos = 0
        last_rgb = None
        for number, frame in enumerate(container.decode(stream)):
            if check_cancel is not None and (number % _CANCEL_CHECK_INTERVAL == 0):
                check_cancel()
            if pos >= len(picks):
                break
            if number < picks[pos]:
                continue
            rgb = _frame_to_rgb(frame, prior_space, color_space, out_w, out_h, color)
            last_rgb = rgb
            while pos < len(picks) and picks[pos] == number:
                prior_frames.append(rgb.copy())
                pos += 1
        while pos < len(picks) and last_rgb is not None:
            prior_frames.append(last_rgb.copy())
            pos += 1
    if not prior_frames:
        raise ValueError(
            f"H3 Save Segment: could not decode any frames from prior take video {os.path.basename(prior_video_path)!r}."
        )

    anchor_n = frames_at_fps(int(anchor_context_frames), fps)
    ext_np = ext_t.numpy()
    hdr = color_space in color.HDR_SPACES
    k = _fps_multiplier(float(fps))
    decay_len = max(1, round(OVERLAP_EXPOSURE_DECAY_SECONDS * float(fps)))
    if base_played is not None:
        expected_prior_frames = frames_at_fps(int(base_played), fps)
        if abs(len(prior_frames) - expected_prior_frames) > 1:
            raise ValueError(
                f"H3 Save Segment: prior take video {os.path.basename(prior_video_path)!r} decoded to "
                f"{len(prior_frames)} frames at {float(fps):g} fps, expected {expected_prior_frames} (±1) for "
                f"{int(base_played)} base frames; cannot stitch generative {direction} extend video."
            )
        need_new = max(1, frames_at_fps(int(base_played) + int(generated_new_frames), fps) - len(prior_frames))
        prior_shortfall = max(0, expected_prior_frames - len(prior_frames))
        max_shortfall = max(1, k - 1) + min(max(1, k - 1), prior_shortfall)
    else:
        need_new = max(1, frames_at_fps(int(generated_new_frames), fps))
        max_shortfall = max(1, k - 1)

    if direction == "tail":
        if ext_np.shape[0] <= anchor_n:
            raise ValueError(
                f"H3 Save Segment: generative tail extend received {ext_np.shape[0]} images, "
                f"which does not exceed the {anchor_n}-frame anchor window."
            )
        ext_anchor = ext_np[:anchor_n]
        ext_new = ext_np[anchor_n:]
        if ext_new.shape[0] + max_shortfall < need_new:
            raise ValueError(
                f"H3 Save Segment: generative tail extend decoded {ext_new.shape[0]} new frames, "
                f"fewer than expected {need_new}."
            )
        if ext_new.shape[0] != need_new:
            if notes is not None:
                fix = "repeated the last frame" if ext_new.shape[0] < need_new else "dropped the extra frames"
                notes.append(f"{ext_new.shape[0]} new images for {need_new} frames: {fix}.")
            ext_new = fit_frame_count(torch.from_numpy(ext_new), need_new).numpy().copy()
        else:
            ext_new = ext_new.copy()
        overlap_count = min(ext_anchor.shape[0], max(4, k * 4))
        tail_keep = min(len(prior_frames), 3 * k + max(0, k - 1))
        if overlap_count > 0 and tail_keep > 0:
            blended_tail, incoming_gain, applied = _blend_continuation_seam(
                prior_frames[-tail_keep:], ext_anchor[-overlap_count:], k, hdr,
                space=color_space, color_mod=color,
            )
            prior_frames[-tail_keep:] = blended_tail
            if applied and abs(incoming_gain - 1.0) >= 1e-4:
                for j in range(min(ext_new.shape[0], decay_len)):
                    g = 1.0 + (incoming_gain - 1.0) * (1.0 - j / decay_len)
                    ext_new[j] = _apply_exposure_gain(ext_new[j], g, color_space, color)
        stitched_np = np.concatenate([np.stack(prior_frames, axis=0), ext_new], axis=0)
    else:
        if ext_np.shape[0] + max_shortfall < need_new:
            raise ValueError(
                f"H3 Save Segment: generative head extend decoded {ext_np.shape[0]} frames, "
                f"fewer than expected {need_new} precursor frames."
            )
        raw_pre = ext_np[:need_new]
        ext_suffix = ext_np[need_new:]
        if raw_pre.shape[0] != need_new:
            if notes is not None:
                fix = "repeated the last frame" if raw_pre.shape[0] < need_new else "dropped the extra frames"
                notes.append(f"{raw_pre.shape[0]} new images for {need_new} frames: {fix}.")
            ext_precursor = fit_frame_count(torch.from_numpy(raw_pre), need_new).numpy().copy()
        else:
            ext_precursor = raw_pre.copy()
        head_keep = min(len(prior_frames), ext_suffix.shape[0], max(4, 3 * k))
        if head_keep > 0:
            blended_head, pre_gain, applied = _blend_head_extend_seam(
                prior_frames[:head_keep], ext_suffix[:head_keep], hdr,
                space=color_space, color_mod=color,
            )
            prior_frames[:head_keep] = blended_head
            if applied and abs(pre_gain - 1.0) >= 1e-4:
                n_decay = min(ext_precursor.shape[0], decay_len)
                for j in range(n_decay):
                    idx = ext_precursor.shape[0] - 1 - j
                    g = 1.0 + (pre_gain - 1.0) * (1.0 - j / decay_len)
                    ext_precursor[idx] = _apply_exposure_gain(ext_precursor[idx], g, color_space, color)
        stitched_np = np.concatenate([ext_precursor, np.stack(prior_frames, axis=0)], axis=0)

    return torch.from_numpy(stitched_np), len(prior_frames)


PROXY_SCALES = {"half": 2, "quarter": 4}
PROXY_MIN_DIMENSION = 64
_AAC_SUPPORTED_SAMPLE_RATES = frozenset({
    8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000, 64000, 88200, 96000,
})


def proxy_dimensions(width: int, height: int, scale: str) -> tuple[int, int]:
    """Compute downscaled even H.264-safe (width, height) >= 64px for `scale` ('half' or 'quarter')."""
    key = str(scale or "").strip().lower()
    divisor = PROXY_SCALES.get(key)
    if divisor is None:
        raise ValueError(f"Unknown proxy scale {scale!r}; choose one of {', '.join(PROXY_SCALES)}.")
    w = int(width)
    h = int(height)
    if w <= 0 or h <= 0:
        raise ValueError(f"Invalid source video dimensions: {w}x{h}")
    scaled_w = w / divisor
    scaled_h = h / divisor
    min_side = min(scaled_w, scaled_h)
    if min_side < PROXY_MIN_DIMENSION:
        boost = PROXY_MIN_DIMENSION / min_side
        scaled_w *= boost
        scaled_h *= boost
    out_w = max(PROXY_MIN_DIMENSION, int(scaled_w) & ~1)
    out_h = max(PROXY_MIN_DIMENSION, int(scaled_h) & ~1)
    return out_w, out_h


def _is_link_or_junction(path: str) -> bool:
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction):
        try:
            return bool(isjunction(path))
        except OSError:
            return True
    return False


def _proxy_parent_sequence_dir(out_dir: str, sequence_folder: str | None = None) -> str | None:
    if sequence_folder:
        return os.path.abspath(sequence_folder)
    cur = os.path.abspath(out_dir)
    parent = os.path.dirname(cur)
    if os.path.basename(cur) == ".proxies":
        return parent
    if os.path.basename(parent) == ".proxies":
        return os.path.dirname(parent)
    return None


def _assert_proxy_output_contained(seq_dir: str, out_dir: str, output_path: str) -> None:
    seq_real = os.path.realpath(seq_dir)
    seq_abs = os.path.abspath(seq_dir)
    cur = os.path.abspath(out_dir)
    while True:
        if os.path.normcase(cur) == os.path.normcase(seq_abs):
            break
        if _is_link_or_junction(cur):
            raise ValueError(f"Proxy output directory cannot be a symlink or junction: {cur}")
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    if _is_link_or_junction(output_path):
        raise ValueError(f"Proxy output path cannot be a symlink or junction: {output_path}")
    out_real = os.path.realpath(out_dir)
    try:
        if os.path.commonpath([seq_real, out_real]) != seq_real:
            raise ValueError(f"Proxy output directory escapes sequence folder: {out_dir}")
    except ValueError as exc:
        raise ValueError(f"Proxy output directory escapes sequence folder: {out_dir}") from exc


def transcode_proxy_video(
    source_path: str,
    output_path: str,
    scale: str,
    *,
    check_cancel=None,
    crf: int = 26,
    preset: str = "veryfast",
    sequence_folder: str | None = None,
    before_commit=None,
) -> dict:
    """Transcode `source_path` into an even-dimension H.264 proxy MP4 (`max_b_frames=0`) at `output_path` atomically.

    Preserves the first audio stream (re-encoded to AAC via PyAV) when present and writes via a sibling temp file
    before committing with `atomic_io.replace_with_retry`.
    """
    key = str(scale or "").strip().lower()
    if key not in PROXY_SCALES:
        raise ValueError(f"Unknown proxy scale {scale!r}; choose one of {', '.join(PROXY_SCALES)}.")
    if not source_path or not os.path.isfile(source_path):
        raise FileNotFoundError(f"Proxy source video not found: {source_path}")
    if check_cancel is not None:
        check_cancel()

    out_dir = os.path.dirname(os.path.abspath(output_path))
    seq_dir = _proxy_parent_sequence_dir(out_dir, sequence_folder)
    if seq_dir is not None:
        if not os.path.isdir(seq_dir):
            raise FileNotFoundError(f"Proxy sequence folder not found: {seq_dir}")
        _assert_proxy_output_contained(seq_dir, out_dir, output_path)
    os.makedirs(out_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=out_dir, prefix=".proxy_", suffix=".mp4")
    os.close(fd)
    committed = False
    try:
        with av.open(source_path) as src:
            if not src.streams.video:
                raise ValueError(f"{os.path.basename(source_path)} has no video stream")
            src_video = src.streams.video[0]
            out_w, out_h = proxy_dimensions(src_video.width, src_video.height, key)
            fps = src_video.average_rate or src_video.guessed_rate or Fraction(24, 1)
            if fps <= 0:
                fps = Fraction(24, 1)
            src_audio = src.streams.audio[0] if src.streams.audio else None
            source_space = video_stream_color_space(src_video) or "sRGB"
            is_hdr_source = source_space in ("HDR", "HDR PQ")
            color_mod = None
            if is_hdr_source:
                from . import color as color_mod

            with av.open(tmp_path, mode="w", options={"movflags": "faststart"}) as dst:
                dst_video = _add_video_stream(
                    dst,
                    fps,
                    out_w,
                    out_h,
                    crf,
                    color_space="sRGB",
                    codec="H.264",
                    preset=preset,
                    threads=_proxy_encoder_threads(),
                )
                dst_video.codec_context.gop_size = max(1, int(round(float(fps))))

                dst_audio = None
                resampler = None
                if src_audio is not None:
                    raw_audio_rate = int(src_audio.rate or 48000)
                    audio_rate = raw_audio_rate if raw_audio_rate in _AAC_SUPPORTED_SAMPLE_RATES else 48000
                    audio_channels = int(getattr(src_audio, "channels", 0) or (src_audio.layout.nb_channels if src_audio.layout else 2) or 2)
                    audio_layout = _layout(audio_channels)
                    dst_audio = dst.add_stream("aac", rate=audio_rate, layout=audio_layout)
                    dst_audio.bit_rate = min(AUDIO_BIT_RATE, 128000)
                    resampler = av.AudioResampler(format="fltp", layout=audio_layout, rate=audio_rate)

                demux_streams = [src_video, src_audio] if src_audio is not None else [src_video]
                video_frames = 0
                audio_frames = 0
                for packet in src.demux(demux_streams):
                    if packet.stream.type == "video":
                        for frame in packet.decode():
                            if check_cancel is not None and (video_frames % _CANCEL_CHECK_INTERVAL == 0):
                                check_cancel()
                            if is_hdr_source:
                                rgb = _frame_to_rgb(frame, source_space, "sRGB", out_w, out_h, color_mod)
                                reformatted = _rgb_to_frame(rgb, dst_video, "sRGB", False)
                            else:
                                reformatted = frame.reformat(
                                    width=out_w,
                                    height=out_h,
                                    format=dst_video.pix_fmt,
                                    dst_colorspace=dst_video.codec_context.colorspace,
                                )
                                set_video_color_properties(reformatted, "sRGB")
                            reformatted.pts = None
                            for out_pkt in dst_video.encode(reformatted):
                                dst.mux(out_pkt)
                            video_frames += 1
                    elif packet.stream.type == "audio" and dst_audio is not None and resampler is not None:
                        for aframe in packet.decode():
                            if check_cancel is not None and (audio_frames % _CANCEL_CHECK_INTERVAL == 0):
                                check_cancel()
                            for resampled in resampler.resample(aframe):
                                resampled.pts = None
                                for out_pkt in dst_audio.encode(resampled):
                                    dst.mux(out_pkt)
                            audio_frames += 1

                if check_cancel is not None:
                    check_cancel()
                if video_frames == 0:
                    raise ValueError(f"{os.path.basename(source_path)} has no decodable video frames")
                for out_pkt in dst_video.encode(None):
                    dst.mux(out_pkt)
                if dst_audio is not None and resampler is not None:
                    for resampled in resampler.resample(None):
                        resampled.pts = None
                        for out_pkt in dst_audio.encode(resampled):
                            dst.mux(out_pkt)
                    for out_pkt in dst_audio.encode(None):
                        dst.mux(out_pkt)

        if before_commit is not None:
            before_commit()
        if seq_dir is not None:
            if not os.path.isdir(seq_dir):
                raise FileNotFoundError(f"Proxy sequence folder not found: {seq_dir}")
            _assert_proxy_output_contained(seq_dir, out_dir, output_path)
        if not os.path.isfile(source_path):
            raise FileNotFoundError(f"Proxy source video not found: {source_path}")
        atomic_io.replace_with_retry(tmp_path, output_path)
        committed = True
        return {
            "path": output_path,
            "width": out_w,
            "height": out_h,
            "scale": key,
            "frames": video_frames,
            "has_audio": src_audio is not None,
        }
    finally:
        if not committed and tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


