"""Declarative PyAV delivery profiles, runtime encoder probing, audio bus mixing, and lossless stem export.

Pure Python + PyAV (no torch or ComfyUI runtime dependency) so Timeline API capabilities,
export validation, and unit tests work in any environment where PyAV is installed.
"""

from __future__ import annotations

import array
import copy
import math
import os
import struct
import threading
from fractions import Fraction
from typing import Any

import av

DEFAULT_CRF = 16
DEFAULT_AUDIO_BIT_RATE = 192000

AUDIO_ROUTING_MODES = ("replace", "mix", "generated_only")
STEM_FORMATS = ("wav", "flac")

CONTAINERS: dict[str, dict[str, Any]] = {
    "mp4": {
        "id": "mp4",
        "label": "MP4",
        "extension": ".mp4",
        "mime_type": "video/mp4",
        "video_codecs": ("H.264", "HEVC"),
        "audio_formats": ("aac",),
    },
    "mov": {
        "id": "mov",
        "label": "QuickTime MOV",
        "extension": ".mov",
        "mime_type": "video/quicktime",
        "video_codecs": ("H.264", "HEVC", "ProRes 422", "ProRes 422 HQ", "DNxHR"),
        "audio_formats": ("pcm_s24le", "pcm_s16le", "aac"),
    },
    "mkv": {
        "id": "mkv",
        "label": "Matroska MKV",
        "extension": ".mkv",
        "mime_type": "video/x-matroska",
        "video_codecs": ("H.264", "HEVC", "FFV1", "ProRes 422", "ProRes 422 HQ"),
        "audio_formats": ("flac", "pcm_s24le", "pcm_s16le", "aac"),
    },
}

VIDEO_CODECS: dict[str, dict[str, Any]] = {
    "H.264": {
        "id": "H.264",
        "encoder": "libx264",
        "stream_name": "h264",
        "supports_crf": True,
        "supports_bitrate": True,
        "default_crf": 16,
        "sdr_pix_fmt": "yuv420p",
        "hdr_pix_fmt": "yuv420p10le",
        "containers": ("mp4", "mov", "mkv"),
        "options": {},
    },
    "HEVC": {
        "id": "HEVC",
        "encoder": "libx265",
        "stream_name": "hevc",
        "supports_crf": True,
        "supports_bitrate": True,
        "default_crf": 18,
        "sdr_pix_fmt": "yuv420p",
        "hdr_pix_fmt": "yuv420p10le",
        "containers": ("mp4", "mov", "mkv"),
        "codec_tag": "hvc1",
        "options": {},
    },
    "ProRes 422": {
        "id": "ProRes 422",
        "encoder": "prores_ks",
        "stream_name": "prores",
        "supports_crf": False,
        "supports_bitrate": False,
        "default_crf": None,
        "sdr_pix_fmt": "yuv422p10le",
        "hdr_pix_fmt": "yuv422p10le",
        "containers": ("mov", "mkv"),
        "options": {"profile": "2"},
    },
    "ProRes 422 HQ": {
        "id": "ProRes 422 HQ",
        "encoder": "prores_ks",
        "stream_name": "prores",
        "supports_crf": False,
        "supports_bitrate": False,
        "default_crf": None,
        "sdr_pix_fmt": "yuv422p10le",
        "hdr_pix_fmt": "yuv422p10le",
        "containers": ("mov", "mkv"),
        "options": {"profile": "3"},
    },
    "DNxHR": {
        "id": "DNxHR",
        "encoder": "dnxhd",
        "stream_name": "dnxhd",
        "supports_crf": False,
        "supports_bitrate": False,
        "default_crf": None,
        "sdr_pix_fmt": "yuv422p",
        "hdr_pix_fmt": "yuv422p10le",
        "containers": ("mov",),
        "options": {"profile": "dnxhr_hq"},
        "hdr_options": {"profile": "dnxhr_hqx"},
    },
    "FFV1": {
        "id": "FFV1",
        "encoder": "ffv1",
        "stream_name": "ffv1",
        "supports_crf": False,
        "supports_bitrate": False,
        "default_crf": None,
        "sdr_pix_fmt": "yuv422p10le",
        "hdr_pix_fmt": "yuv422p10le",
        "containers": ("mkv",),
        "options": {"level": "3"},
    },
}

AUDIO_FORMATS: dict[str, dict[str, Any]] = {
    "aac": {
        "id": "aac",
        "label": "AAC (lossy)",
        "encoder": "aac",
        "lossless": False,
        "default_bitrate": DEFAULT_AUDIO_BIT_RATE,
        "sample_format": "fltp",
        "containers": ("mp4", "mov", "mkv"),
    },
    "pcm_s24le": {
        "id": "pcm_s24le",
        "label": "24-bit PCM (lossless)",
        "encoder": "pcm_s24le",
        "lossless": True,
        "default_bitrate": None,
        "sample_format": "s32",
        "containers": ("mov", "mkv", "wav"),
    },
    "pcm_s16le": {
        "id": "pcm_s16le",
        "label": "16-bit PCM (lossless)",
        "encoder": "pcm_s16le",
        "lossless": True,
        "default_bitrate": None,
        "sample_format": "s16",
        "containers": ("mov", "mkv", "wav"),
    },
    "flac": {
        "id": "flac",
        "label": "FLAC (lossless)",
        "encoder": "flac",
        "lossless": True,
        "default_bitrate": None,
        "sample_format": "s32",
        "containers": ("mkv", "flac"),
    },
}

DELIVERY_PROFILES: dict[str, dict[str, Any]] = {
    "h264_mp4": {
        "id": "h264_mp4",
        "label": "H.264 MP4",
        "description": "Universal H.264 MP4 delivery with AAC audio.",
        "container": "mp4",
        "video_codec": "H.264",
        "audio_format": "aac",
        "default_crf": 16,
        "mezzanine": False,
    },
    "hevc_mp4": {
        "id": "hevc_mp4",
        "label": "HEVC MP4",
        "description": "High-efficiency H.265 / HEVC MP4 (10-bit HDR capable) with AAC audio.",
        "container": "mp4",
        "video_codec": "HEVC",
        "audio_format": "aac",
        "default_crf": 18,
        "mezzanine": False,
    },
    "prores_422_mov": {
        "id": "prores_422_mov",
        "label": "ProRes 422 MOV",
        "description": "Apple ProRes 422 (10-bit 4:2:2) QuickTime mezzanine with 24-bit PCM audio.",
        "container": "mov",
        "video_codec": "ProRes 422",
        "audio_format": "pcm_s24le",
        "default_crf": None,
        "mezzanine": True,
    },
    "prores_422_hq_mov": {
        "id": "prores_422_hq_mov",
        "label": "ProRes 422 HQ MOV",
        "description": "Apple ProRes 422 HQ (10-bit 4:2:2) mastering mezzanine with 24-bit PCM audio.",
        "container": "mov",
        "video_codec": "ProRes 422 HQ",
        "audio_format": "pcm_s24le",
        "default_crf": None,
        "mezzanine": True,
    },
    "dnxhr_mov": {
        "id": "dnxhr_mov",
        "label": "DNxHR MOV",
        "description": "Avid DNxHR HQ / HQX QuickTime mezzanine with 24-bit PCM audio.",
        "container": "mov",
        "video_codec": "DNxHR",
        "audio_format": "pcm_s24le",
        "default_crf": None,
        "mezzanine": True,
    },
    "ffv1_mkv": {
        "id": "ffv1_mkv",
        "label": "FFV1 MKV",
        "description": "Mathematically lossless FFV1 Level 3 Matroska archive with lossless FLAC audio.",
        "container": "mkv",
        "video_codec": "FFV1",
        "audio_format": "flac",
        "default_crf": None,
        "mezzanine": True,
    },
}

_CAPABILITIES_LOCK = threading.Lock()
_CAPABILITIES_CACHE: dict[str, Any] | None = None


def _has_encoder(encoder_name: str) -> bool:
    if encoder_name not in av.codecs_available:
        return False
    try:
        av.Codec(encoder_name, "w")
        return True
    except Exception:
        return False


def probe_capabilities(*, force: bool = False) -> dict[str, Any]:
    """Probe `av.codecs_available` at runtime and return supported delivery codecs, containers, and profiles."""
    global _CAPABILITIES_CACHE
    with _CAPABILITIES_LOCK:
        if _CAPABILITIES_CACHE is not None and not force:
            return copy.deepcopy(_CAPABILITIES_CACHE)

    video_codecs = {}
    for cid, spec in VIDEO_CODECS.items():
        video_codecs[cid] = {
            "id": cid,
            "encoder": spec["encoder"],
            "available": _has_encoder(spec["encoder"]),
            "supports_crf": spec["supports_crf"],
            "supports_bitrate": spec["supports_bitrate"],
            "default_crf": spec["default_crf"],
            "containers": list(spec["containers"]),
        }

    audio_formats = {}
    for aid, spec in AUDIO_FORMATS.items():
        audio_formats[aid] = {
            "id": aid,
            "label": spec["label"],
            "encoder": spec["encoder"],
            "available": _has_encoder(spec["encoder"]),
            "lossless": spec["lossless"],
            "default_bitrate": spec["default_bitrate"],
            "containers": list(spec["containers"]),
        }

    containers = {}
    for cname, spec in CONTAINERS.items():
        avail_video = [c for c in spec["video_codecs"] if video_codecs.get(c, {}).get("available")]
        avail_audio = [a for a in spec["audio_formats"] if audio_formats.get(a, {}).get("available")]
        containers[cname] = {
            "id": cname,
            "label": spec["label"],
            "extension": spec["extension"],
            "mime_type": spec["mime_type"],
            "available": bool(avail_video and avail_audio),
            "video_codecs": avail_video,
            "audio_formats": avail_audio,
        }

    profiles = []
    for pid, spec in DELIVERY_PROFILES.items():
        v_ok = video_codecs.get(spec["video_codec"], {}).get("available", False)
        a_ok = audio_formats.get(spec["audio_format"], {}).get("available", False)
        profiles.append({
            **spec,
            "extension": CONTAINERS[spec["container"]]["extension"],
            "available": bool(v_ok and a_ok),
        })

    from .nle_interchange import INTERCHANGE_FORMATS
    from .subtitles import SUBTITLE_FORMATS, SUBTITLE_SOURCES, pillow_available

    result = {
        "pyav_version": getattr(av, "__version__", ""),
        "video_codecs": video_codecs,
        "audio_formats": audio_formats,
        "containers": containers,
        "profiles": profiles,
        "audio_routing_modes": list(AUDIO_ROUTING_MODES),
        "stem_formats": [
            {"id": "wav", "label": "24-bit WAV", "extension": ".wav", "available": audio_formats["pcm_s24le"]["available"]},
            {"id": "flac", "label": "FLAC (lossless)", "extension": ".flac", "available": audio_formats["flac"]["available"]},
        ],
        "interchange_formats": [copy.deepcopy(spec) for spec in INTERCHANGE_FORMATS.values()],
        "subtitle_formats": [copy.deepcopy(spec) for spec in SUBTITLE_FORMATS.values()],
        "subtitle_sources": list(SUBTITLE_SOURCES),
        "caption_burn_in": pillow_available(),
    }
    with _CAPABILITIES_LOCK:
        _CAPABILITIES_CACHE = result
    return copy.deepcopy(result)


_VIDEO_CODEC_ALIASES: dict[str, str] = {
    "h264": "H.264",
    "h.264": "H.264",
    "libx264": "H.264",
    "hevc": "HEVC",
    "h265": "HEVC",
    "h.265": "HEVC",
    "libx265": "HEVC",
    "prores_422": "ProRes 422",
    "prores422": "ProRes 422",
    "prores_422_hq": "ProRes 422 HQ",
    "prores422hq": "ProRes 422 HQ",
    "dnxhr": "DNxHR",
    "dnxhr_hq": "DNxHR",
    "dnxhr_hqx": "DNxHR",
    "dnxhd": "DNxHR",
    "ffv1": "FFV1",
}

_PROFILE_ALIASES: dict[str, str] = {
    "dnxhr_hq_mov": "dnxhr_mov",
}


def resolve_delivery_spec(
    params: dict[str, Any] | None = None,
    *,
    default_crf: int = DEFAULT_CRF,
    check_available: bool = True,
) -> dict[str, Any]:
    """Resolve and validate delivery profile / codec / container / audio / stem options.

    Returns a normalized dict with deterministic keys suitable for fingerprinting and encoding.
    When `params` omits all delivery fields, returns the backward-compatible default H.264 MP4 spec
    with `is_default_mp4=True`.
    """
    raw = params if isinstance(params, dict) else {}
    profile_id = raw.get("profile")
    if profile_id is not None and profile_id != "":
        profile_id = _PROFILE_ALIASES.get(str(profile_id).lower(), profile_id)
        if profile_id not in DELIVERY_PROFILES:
            raise ValueError(
                f"Unknown delivery profile {profile_id!r}; choose one of {', '.join(DELIVERY_PROFILES)}."
            )
        base = DELIVERY_PROFILES[profile_id]
    else:
        profile_id = None
        base = DELIVERY_PROFILES["h264_mp4"]

    raw_codec = raw.get("video_codec") or raw.get("codec")
    if raw_codec is not None and raw_codec != "":
        video_codec = raw_codec if raw_codec in VIDEO_CODECS else _VIDEO_CODEC_ALIASES.get(str(raw_codec).lower(), raw_codec)
    else:
        video_codec = base["video_codec"]
    if video_codec not in VIDEO_CODECS:
        raise ValueError(f"Unknown video codec {video_codec!r}; choose one of {', '.join(VIDEO_CODECS)}.")
    vspec = VIDEO_CODECS[video_codec]

    container = raw.get("container")
    if not container:
        if raw.get("video_codec") or raw.get("codec"):
            container = base["container"] if base["container"] in vspec["containers"] else vspec["containers"][0]
        else:
            container = base["container"]
    container = str(container).lower().lstrip(".")
    if container not in CONTAINERS:
        raise ValueError(f"Unknown container {container!r}; choose one of {', '.join(CONTAINERS)}.")
    cspec = CONTAINERS[container]
    if video_codec not in cspec["video_codecs"]:
        raise ValueError(
            f"Video codec {video_codec!r} is not supported in {container!r} container "
            f"(supported containers: {', '.join(vspec['containers'])})."
        )

    audio_format = raw.get("audio_format")
    if not audio_format:
        if base["audio_format"] in cspec["audio_formats"]:
            audio_format = base["audio_format"]
        else:
            audio_format = cspec["audio_formats"][0]
    audio_format = str(audio_format).lower()
    if audio_format not in AUDIO_FORMATS:
        raise ValueError(f"Unknown audio format {audio_format!r}; choose one of {', '.join(AUDIO_FORMATS)}.")
    if audio_format not in cspec["audio_formats"]:
        raise ValueError(
            f"Audio format {audio_format!r} is not supported in {container!r} container "
            f"(supported audio formats: {', '.join(cspec['audio_formats'])})."
        )

    crf_in = raw.get("crf")
    if crf_in is not None and crf_in != "":
        if isinstance(crf_in, bool):
            raise ValueError("CRF must be an integer between 0 and 51.")
        crf = int(crf_in)
        if not 0 <= crf <= 51:
            raise ValueError(f"CRF must be between 0 and 51, got {crf}.")
    else:
        if profile_id is None:
            crf = default_crf
        else:
            crf = base["default_crf"] if base["default_crf"] is not None else default_crf

    video_bitrate = raw.get("video_bitrate")
    if video_bitrate is not None and video_bitrate != "":
        if isinstance(video_bitrate, bool):
            raise ValueError("video_bitrate must be a positive integer.")
        video_bitrate = int(video_bitrate)
        if video_bitrate <= 0:
            raise ValueError("video_bitrate must be positive.")
    else:
        video_bitrate = None

    audio_bitrate = raw.get("audio_bitrate")
    if audio_bitrate is not None and audio_bitrate != "":
        if isinstance(audio_bitrate, bool):
            raise ValueError("audio_bitrate must be a positive integer.")
        audio_bitrate = int(audio_bitrate)
        if audio_bitrate <= 0:
            raise ValueError("audio_bitrate must be positive.")
    else:
        audio_bitrate = AUDIO_FORMATS[audio_format]["default_bitrate"]

    audio_routing = str(raw.get("audio_routing") or "replace").lower()
    if audio_routing not in AUDIO_ROUTING_MODES:
        raise ValueError(
            f"Unknown audio_routing {audio_routing!r}; choose one of {', '.join(AUDIO_ROUTING_MODES)}."
        )

    generated_gain_db = float(raw.get("generated_gain_db", 0.0) or 0.0)
    soundtrack_gain_db = float(raw.get("soundtrack_gain_db", 0.0) or 0.0)
    if not (-60.0 <= generated_gain_db <= 24.0):
        raise ValueError("generated_gain_db must be between -60 and +24 dB.")
    if not (-60.0 <= soundtrack_gain_db <= 24.0):
        raise ValueError("soundtrack_gain_db must be between -60 and +24 dB.")

    export_stems = bool(raw.get("export_stems", False))
    stem_format = str(raw.get("stem_format") or "wav").lower().lstrip(".")
    if stem_format not in STEM_FORMATS:
        raise ValueError(f"Unknown stem_format {stem_format!r}; choose one of {', '.join(STEM_FORMATS)}.")

    from . import subtitles as _subtitles
    export_subtitles = bool(raw.get("export_subtitles", False))
    subtitle_format = _subtitles.normalize_sidecar_format(raw.get("subtitle_format"))
    subtitle_source = _subtitles.normalize_source(raw.get("subtitle_source"))
    subtitle_include_speakers = bool(raw.get("subtitle_include_speakers", False))
    burn_in_captions = bool(raw.get("burn_in_captions", False))

    clip_in = raw.get("audio_clip_protection")
    if clip_in is None:
        audio_clip_protection = True
    elif isinstance(clip_in, bool):
        audio_clip_protection = clip_in
    else:
        raise ValueError("audio_clip_protection must be a boolean.")

    in_raw = raw.get("in_frame")
    out_raw = raw.get("out_frame")
    has_in = in_raw is not None and in_raw != ""
    has_out = out_raw is not None and out_raw != ""
    if has_in != has_out:
        raise ValueError("Both in_frame and out_frame must be provided together for range export.")
    if has_in and has_out:
        def _parse_frame_bound(val: Any, field_name: str) -> int:
            if isinstance(val, bool):
                raise ValueError(f"{field_name} must be an integer.")
            if isinstance(val, int):
                return val
            if isinstance(val, str):
                try:
                    return int(val.strip())
                except ValueError:
                    pass
            raise ValueError(f"{field_name} must be an integer.")

        in_frame: int | None = _parse_frame_bound(in_raw, "in_frame")
        out_frame: int | None = _parse_frame_bound(out_raw, "out_frame")
        if in_frame < 0:
            raise ValueError(f"in_frame must be >= 0, got {in_frame}.")
        if out_frame <= in_frame:
            raise ValueError(f"out_frame ({out_frame}) must be greater than in_frame ({in_frame}).")
    else:
        in_frame = None
        out_frame = None
    has_range = in_frame is not None and out_frame is not None

    if check_available:
        caps = probe_capabilities()
        if not caps["video_codecs"][video_codec]["available"]:
            raise ValueError(f"Video encoder {vspec['encoder']!r} for {video_codec!r} is unavailable in this PyAV build.")
        if not caps["audio_formats"][audio_format]["available"]:
            raise ValueError(f"Audio encoder {AUDIO_FORMATS[audio_format]['encoder']!r} is unavailable in this PyAV build.")
        if export_stems:
            stem_encoder = "pcm_s24le" if stem_format == "wav" else "flac"
            if not caps["audio_formats"][stem_encoder]["available"]:
                raise ValueError(f"Stem audio encoder {stem_encoder!r} is unavailable in this PyAV build.")
        if burn_in_captions and not caps.get("caption_burn_in", False):
            raise ValueError(
                "Caption burn-in requires Pillow (PIL), which is unavailable in this Python environment."
            )

    is_default_mp4 = (
        profile_id in (None, "h264_mp4")
        and container == "mp4"
        and video_codec == "H.264"
        and audio_format == "aac"
        and int(crf) == int(default_crf)
        and video_bitrate is None
        and audio_bitrate == DEFAULT_AUDIO_BIT_RATE
        and audio_routing == "replace"
        and generated_gain_db == 0.0
        and soundtrack_gain_db == 0.0
        and audio_clip_protection
        and not export_stems
        and not export_subtitles
        and not burn_in_captions
        and not has_range
    )

    return {
        "profile": profile_id or ("h264_mp4" if is_default_mp4 else None),
        "container": container,
        "extension": cspec["extension"],
        "video_codec": video_codec,
        "encoder": vspec["encoder"],
        "crf": int(crf) if vspec["supports_crf"] else None,
        "video_bitrate": video_bitrate,
        "audio_format": audio_format,
        "audio_bitrate": audio_bitrate,
        "audio_routing": audio_routing,
        "generated_gain_db": round(generated_gain_db, 3),
        "soundtrack_gain_db": round(soundtrack_gain_db, 3),
        "audio_clip_protection": audio_clip_protection,
        "export_stems": export_stems,
        "stem_format": stem_format,
        "export_subtitles": export_subtitles,
        "subtitle_format": subtitle_format,
        "subtitle_source": subtitle_source,
        "subtitle_include_speakers": subtitle_include_speakers,
        "burn_in_captions": burn_in_captions,
        "in_frame": in_frame,
        "out_frame": out_frame,
        "is_default_mp4": is_default_mp4,
    }


def delivery_fingerprint_key(spec: dict[str, Any] | None) -> dict[str, Any] | None:
    """Compact deterministic dict for fingerprinting non-default delivery builds, or None for default MP4."""
    if not spec or spec.get("is_default_mp4"):
        return None
    key: dict[str, Any] = {
        "container": spec["container"],
        "video_codec": spec["video_codec"],
        "crf": spec["crf"],
        "video_bitrate": spec["video_bitrate"],
        "audio_format": spec["audio_format"],
        "audio_bitrate": spec["audio_bitrate"],
        "audio_routing": spec["audio_routing"],
        "generated_gain_db": spec["generated_gain_db"],
        "soundtrack_gain_db": spec["soundtrack_gain_db"],
        "audio_clip_protection": bool(spec.get("audio_clip_protection", True)),
        "export_stems": spec["export_stems"],
        "stem_format": spec["stem_format"] if spec["export_stems"] else None,
    }
    if spec.get("export_subtitles") or spec.get("burn_in_captions"):
        key["export_subtitles"] = bool(spec.get("export_subtitles", False))
        key["subtitle_format"] = spec.get("subtitle_format", "srt") if spec.get("export_subtitles") else None
        key["burn_in_captions"] = bool(spec.get("burn_in_captions", False))
        key["subtitle_source"] = spec.get("subtitle_source", "both")
        key["subtitle_include_speakers"] = bool(spec.get("subtitle_include_speakers", False))
        if spec.get("subtitle_digest"):
            key["subtitle_digest"] = spec["subtitle_digest"]
    if spec.get("in_frame") is not None or spec.get("out_frame") is not None:
        key["in_frame"] = spec.get("in_frame")
        key["out_frame"] = spec.get("out_frame")
    return key


# ---------------------------------------------------------------------------
# Audio bus routing, dB gain scaling, clipping protection & stem export
# ---------------------------------------------------------------------------

def _is_torch_tensor(value: Any) -> bool:
    return type(value).__module__.startswith("torch") and hasattr(value, "detach")


def _get_numpy():
    try:
        import numpy as np
        return np
    except ImportError:
        return None


def _is_numpy_array(value: Any) -> bool:
    np = _get_numpy()
    return np is not None and isinstance(value, np.ndarray)


def _to_channel_lists(waveform: Any) -> tuple[list[list[float]], bool]:
    """Convert a [C, S] or [S] waveform (torch.Tensor, numpy array, or nested list) to list[list[float]]."""
    was_torch = _is_torch_tensor(waveform)
    if was_torch:
        data = waveform.detach().float().cpu().tolist()
    elif hasattr(waveform, "tolist"):
        data = waveform.tolist()
    else:
        data = waveform
    if not data:
        return [[]], was_torch
    if isinstance(data[0], (int, float)):
        return [[float(x) for x in data]], was_torch
    return [[float(x) for x in ch] for ch in data], was_torch


def _from_channel_lists(channels: list[list[float]], *, as_torch: bool) -> Any:
    if as_torch:
        import torch
        return torch.tensor(channels, dtype=torch.float32)
    return channels


def _resample_linear_lists(channels: list[list[float]], src_rate: int, dst_rate: int) -> list[list[float]]:
    if src_rate == dst_rate or not channels or not channels[0]:
        return channels
    src_len = len(channels[0])
    dst_len = max(1, int(round(src_len * dst_rate / src_rate)))
    ratio = src_rate / dst_rate
    out: list[list[float]] = []
    for ch in channels:
        dst_ch = [0.0] * dst_len
        for i in range(dst_len):
            pos = i * ratio
            idx = int(pos)
            frac = pos - idx
            if idx + 1 < src_len:
                dst_ch[i] = ch[idx] * (1.0 - frac) + ch[idx + 1] * frac
            else:
                dst_ch[i] = ch[src_len - 1]
        out.append(dst_ch)
    return out


def _apply_clip_protection(channels: list[list[float]], *, threshold: float = 0.98) -> list[list[float]]:
    """Soft-knee limiter / peak protection keeping all samples strictly within [-1.0, 1.0]."""
    peak = 0.0
    for ch in channels:
        for s in ch:
            a = abs(s)
            if a > peak:
                peak = a
    if peak <= 1.0:
        return channels
    # Soft-knee tanh limiting above `threshold` with guaranteed [-1, 1] ceiling.
    knee = max(0.5, min(0.99, threshold))
    headroom = 1.0 - knee
    out: list[list[float]] = []
    for ch in channels:
        limited = []
        for s in ch:
            a = abs(s)
            if a <= knee:
                limited.append(s)
            else:
                sign = 1.0 if s >= 0.0 else -1.0
                excess = (a - knee) / headroom
                val = knee + headroom * math.tanh(excess)
                limited.append(sign * min(1.0, val))
        out.append(limited)
    return out


def _db_to_linear(db: float) -> float:
    return math.pow(10.0, float(db) / 20.0)


def is_audio_clip_audible(clip: dict[str, Any], clips: list[dict[str, Any]]) -> bool:
    """Whether `clip` is audible given per-clip `muted` and timeline-wide `solo` flags.

    When any clip has `solo: True`, all non-soloed clips are silenced while individual `muted: True`
    flags are always respected.
    """
    if clip.get("muted") is True:
        return False
    any_solo = any(isinstance(c, dict) and c.get("solo") is True for c in clips)
    if any_solo and clip.get("solo") is not True:
        return False
    return True


def clamp_audio_fades(fade_in_sec: float, fade_out_sec: float, duration_sec: float) -> tuple[float, float]:
    """Clamp non-negative fade durations proportionally so `fade_in + fade_out <= duration`."""
    dur = max(0.0, float(duration_sec or 0.0))
    fin = max(0.0, float(fade_in_sec or 0.0))
    fout = max(0.0, float(fade_out_sec or 0.0))
    total = fin + fout
    if dur <= 0.0:
        return 0.0, 0.0
    if total > dur and total > 0.0:
        scale = dur / total
        fin *= scale
        fout *= scale
    return fin, fout


def apply_clip_mix_envelope(
    waveform: Any,
    sample_rate: int,
    *,
    window_start_sec: float,
    clip_start_sec: float,
    clip_end_sec: float,
    gain_db: float = 0.0,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.0,
) -> Any:
    """Apply per-clip dB gain and linear fade-in/fade-out ramps over `[clip_start_sec, clip_end_sec]`.

    Supports `torch.Tensor`, `numpy.ndarray`, and nested Python `list[list[float]]`.
    `waveform` spans `[window_start_sec, window_start_sec + num_samples / sample_rate)`.
    """
    sr = max(1, int(sample_rate))
    gain = _db_to_linear(max(-60.0, min(24.0, float(gain_db or 0.0))))
    dur = max(0.0, float(clip_end_sec) - float(clip_start_sec))
    fin, fout = clamp_audio_fades(fade_in_sec, fade_out_sec, dur)
    has_fade = fin > 1e-9 or fout > 1e-9
    if not has_fade and abs(gain - 1.0) <= 1e-9:
        return waveform

    if _is_torch_tensor(waveform):
        import torch
        t = waveform.detach().float().clone()
        num_samples = t.shape[-1]
        if num_samples == 0:
            return t
        if not has_fade:
            return t * gain
        times = float(window_start_sec) + torch.arange(num_samples, dtype=torch.float32, device=t.device) / float(sr)
        env = torch.full((num_samples,), float(gain), dtype=torch.float32, device=t.device)
        if fin > 1e-9:
            ramp_in = ((times - float(clip_start_sec)) / float(fin)).clamp(0.0, 1.0)
            env = env * ramp_in
        if fout > 1e-9:
            ramp_out = ((float(clip_end_sec) - times) / float(fout)).clamp(0.0, 1.0)
            env = env * ramp_out
        return t * env

    if _is_numpy_array(waveform):
        np = _get_numpy()
        arr = np.asarray(waveform, dtype=np.float32).copy()
        num_samples = arr.shape[-1]
        if num_samples == 0:
            return arr
        if not has_fade:
            return arr * np.float32(gain)
        times = float(window_start_sec) + np.arange(num_samples, dtype=np.float64) / float(sr)
        env = np.full(num_samples, float(gain), dtype=np.float64)
        if fin > 1e-9:
            env *= np.clip((times - float(clip_start_sec)) / float(fin), 0.0, 1.0)
        if fout > 1e-9:
            env *= np.clip((float(clip_end_sec) - times) / float(fout), 0.0, 1.0)
        return (arr * env.astype(np.float32)).astype(np.float32)

    channels, was_torch = _to_channel_lists(waveform)
    num_samples = len(channels[0]) if channels else 0
    if num_samples == 0:
        return _from_channel_lists(channels, as_torch=was_torch)
    env_list = [gain] * num_samples
    if has_fade:
        inv_sr = 1.0 / float(sr)
        c_start = float(clip_start_sec)
        c_end = float(clip_end_sec)
        w_start = float(window_start_sec)
        for i in range(num_samples):
            t = w_start + i * inv_sr
            factor = 1.0
            if fin > 1e-9 and t < c_start + fin:
                factor *= max(0.0, min(1.0, (t - c_start) / fin))
            if fout > 1e-9 and t > c_end - fout:
                factor *= max(0.0, min(1.0, (c_end - t) / fout))
            env_list[i] = gain * factor
    out = [[s * env_list[i] for i, s in enumerate(ch)] for ch in channels]
    return _from_channel_lists(out, as_torch=was_torch)


def _apply_clip_protection_tensor(waveform: Any, *, threshold: float = 0.98) -> Any:
    """Vectorized PyTorch soft-knee limiter keeping all samples within [-1.0, 1.0]."""
    if waveform.numel() == 0 or float(waveform.abs().max().item()) <= 1.0:
        return waveform
    import torch
    knee = max(0.5, min(0.99, float(threshold)))
    headroom = 1.0 - knee
    abs_m = waveform.abs()
    excess = (abs_m - knee).clamp(min=0.0) / headroom
    limited = knee + headroom * torch.tanh(excess)
    return torch.where(abs_m <= knee, waveform, waveform.sign() * limited).clamp(-1.0, 1.0)


def _apply_clip_protection_numpy(waveform: Any, *, threshold: float = 0.98) -> Any:
    """Vectorized NumPy soft-knee limiter keeping all samples within [-1.0, 1.0]."""
    np = _get_numpy()
    arr = np.asarray(waveform, dtype=np.float32)
    if arr.size == 0 or float(np.max(np.abs(arr))) <= 1.0:
        return arr
    knee = max(0.5, min(0.99, float(threshold)))
    headroom = 1.0 - knee
    abs_m = np.abs(arr)
    excess = np.maximum(abs_m - knee, 0.0) / headroom
    limited = knee + headroom * np.tanh(excess)
    return np.clip(np.where(abs_m <= knee, arr, np.sign(arr) * limited), -1.0, 1.0).astype(np.float32)


def _scale_and_clip_protect(
    waveform: Any,
    gain_db: float,
    *,
    clip_protect: bool = True,
    threshold: float = 0.98,
) -> Any:
    """Apply dB gain and optional soft-knee clip protection using vectorized fast paths when available."""
    gain = _db_to_linear(gain_db)
    if _is_torch_tensor(waveform):
        t = waveform.detach().float().cpu()
        if t.ndim == 1:
            t = t.unsqueeze(0)
        scaled = t * gain
        if clip_protect:
            scaled = _apply_clip_protection_tensor(scaled, threshold=threshold)
        return scaled
    if _is_numpy_array(waveform):
        np = _get_numpy()
        arr = np.asarray(waveform, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr[np.newaxis, :]
        scaled = arr * np.float32(gain)
        if clip_protect:
            scaled = _apply_clip_protection_numpy(scaled, threshold=threshold)
        return scaled
    channels, was_torch = _to_channel_lists(waveform)
    scaled = [[s * gain for s in ch] for ch in channels]
    if clip_protect:
        scaled = _apply_clip_protection(scaled, threshold=threshold)
    return _from_channel_lists(scaled, as_torch=was_torch)


def mix_audio_buses(
    generated: tuple[Any, int] | None,
    soundtrack: tuple[Any, int] | None,
    *,
    mode: str = "replace",
    generated_gain_db: float = 0.0,
    soundtrack_gain_db: float = 0.0,
    clip_protect: bool = True,
) -> tuple[Any, int] | None:
    """Route and mix generated clip audio and soundtrack audio buses.

    Args:
        generated: `(waveform [C, S], sample_rate)` or None.
        soundtrack: `(waveform [C, S], sample_rate)` or None.
        mode: `'replace'` (soundtrack replaces generated when active),
              `'mix'` (combines both buses with per-bus dB gain & clipping protection),
              `'generated_only'` (ignores soundtrack bus).
        generated_gain_db: Gain in dB for generated bus (default 0.0).
        soundtrack_gain_db: Gain in dB for soundtrack bus (default 0.0).
        clip_protect: If True, apply soft-knee clipping protection so samples stay in [-1, 1].
    """
    if mode not in AUDIO_ROUTING_MODES:
        raise ValueError(f"Unknown audio_routing mode {mode!r}; choose one of {', '.join(AUDIO_ROUTING_MODES)}.")

    if mode == "generated_only":
        if generated is None:
            return None
        if generated_gain_db == 0.0:
            return generated
        return _scale_and_clip_protect(generated[0], generated_gain_db, clip_protect=clip_protect), int(generated[1])

    if mode == "replace":
        if soundtrack is not None:
            if soundtrack_gain_db == 0.0:
                return soundtrack
            return _scale_and_clip_protect(soundtrack[0], soundtrack_gain_db, clip_protect=clip_protect), int(soundtrack[1])
        if generated is None:
            return None
        if generated_gain_db == 0.0:
            return generated
        return _scale_and_clip_protect(generated[0], generated_gain_db, clip_protect=clip_protect), int(generated[1])

    # mode == "mix"
    if generated is None and soundtrack is None:
        return None
    if generated is None:
        return mix_audio_buses(
            None, soundtrack, mode="replace", soundtrack_gain_db=soundtrack_gain_db, clip_protect=clip_protect
        )
    if soundtrack is None:
        return mix_audio_buses(
            generated, None, mode="generated_only", generated_gain_db=generated_gain_db, clip_protect=clip_protect
        )

    gen_wave, gen_sr = generated
    st_wave, st_sr = soundtrack
    gen_sr, st_sr = int(gen_sr), int(st_sr)
    target_sr = max(gen_sr, st_sr)

    # Fast torch path when torch is available and tensors were supplied
    if _is_torch_tensor(gen_wave) and _is_torch_tensor(st_wave):
        import torch
        g = gen_wave.detach().float().cpu()
        s = st_wave.detach().float().cpu()
        if g.ndim == 1:
            g = g.unsqueeze(0)
        if s.ndim == 1:
            s = s.unsqueeze(0)
        if gen_sr != target_sr:
            new_len = max(1, int(round(g.shape[-1] * target_sr / gen_sr)))
            g = torch.nn.functional.interpolate(g.unsqueeze(0), size=new_len, mode="linear", align_corners=False)[0]
        if st_sr != target_sr:
            new_len = max(1, int(round(s.shape[-1] * target_sr / st_sr)))
            s = torch.nn.functional.interpolate(s.unsqueeze(0), size=new_len, mode="linear", align_corners=False)[0]
        channels = max(g.shape[0], s.shape[0], 1)
        if g.shape[0] < channels:
            g = g.repeat(channels, 1)[:channels]
        if s.shape[0] < channels:
            s = s.repeat(channels, 1)[:channels]
        length = max(g.shape[-1], s.shape[-1])
        if g.shape[-1] < length:
            g = torch.nn.functional.pad(g, (0, length - g.shape[-1]))
        if s.shape[-1] < length:
            s = torch.nn.functional.pad(s, (0, length - s.shape[-1]))
        mixed = g * _db_to_linear(generated_gain_db) + s * _db_to_linear(soundtrack_gain_db)
        if clip_protect:
            mixed = _apply_clip_protection_tensor(mixed)
        return mixed, target_sr

    # Fast NumPy path when NumPy is available and arrays were supplied
    if _is_numpy_array(gen_wave) and _is_numpy_array(st_wave):
        np = _get_numpy()
        g = np.asarray(gen_wave, dtype=np.float32)
        s = np.asarray(st_wave, dtype=np.float32)
        if g.ndim == 1:
            g = g[np.newaxis, :]
        if s.ndim == 1:
            s = s[np.newaxis, :]
        if gen_sr != target_sr and g.shape[-1] > 0:
            new_len = max(1, int(round(g.shape[-1] * target_sr / gen_sr)))
            x_src = np.arange(g.shape[-1], dtype=np.float64)
            x_dst = np.minimum(np.arange(new_len, dtype=np.float64) * (gen_sr / target_sr), g.shape[-1] - 1)
            g = np.stack([np.interp(x_dst, x_src, ch) for ch in g], axis=0).astype(np.float32)
        if st_sr != target_sr and s.shape[-1] > 0:
            new_len = max(1, int(round(s.shape[-1] * target_sr / st_sr)))
            x_src = np.arange(s.shape[-1], dtype=np.float64)
            x_dst = np.minimum(np.arange(new_len, dtype=np.float64) * (st_sr / target_sr), s.shape[-1] - 1)
            s = np.stack([np.interp(x_dst, x_src, ch) for ch in s], axis=0).astype(np.float32)
        channels = max(g.shape[0], s.shape[0], 1)
        if g.shape[0] < channels:
            g = np.tile(g, (channels, 1))[:channels]
        if s.shape[0] < channels:
            s = np.tile(s, (channels, 1))[:channels]
        length = max(g.shape[-1], s.shape[-1])
        if g.shape[-1] < length:
            g = np.pad(g, ((0, 0), (0, length - g.shape[-1])))
        if s.shape[-1] < length:
            s = np.pad(s, ((0, 0), (0, length - s.shape[-1])))
        mixed = g * np.float32(_db_to_linear(generated_gain_db)) + s * np.float32(_db_to_linear(soundtrack_gain_db))
        if clip_protect:
            mixed = _apply_clip_protection_numpy(mixed)
        return mixed, target_sr

    # Pure Python fallback (no torch/numpy needed)
    gen_ch, was_torch_g = _to_channel_lists(gen_wave)
    st_ch, was_torch_s = _to_channel_lists(st_wave)
    if gen_sr != target_sr:
        gen_ch = _resample_linear_lists(gen_ch, gen_sr, target_sr)
    if st_sr != target_sr:
        st_ch = _resample_linear_lists(st_ch, st_sr, target_sr)
    n_ch = max(len(gen_ch), len(st_ch), 1)
    while len(gen_ch) < n_ch:
        gen_ch.append(list(gen_ch[0]))
    while len(st_ch) < n_ch:
        st_ch.append(list(st_ch[0]))
    length = max(len(gen_ch[0]), len(st_ch[0]))
    g_gain = _db_to_linear(generated_gain_db)
    s_gain = _db_to_linear(soundtrack_gain_db)
    mixed_ch: list[list[float]] = []
    for c in range(n_ch):
        gc, sc = gen_ch[c], st_ch[c]
        gl, sl = len(gc), len(sc)
        out_c = [
            (gc[i] if i < gl else 0.0) * g_gain + (sc[i] if i < sl else 0.0) * s_gain
            for i in range(length)
        ]
        mixed_ch.append(out_c)
    if clip_protect:
        mixed_ch = _apply_clip_protection(mixed_ch)
    return _from_channel_lists(mixed_ch, as_torch=(was_torch_g or was_torch_s)), target_sr


def _normalize_audio_waveform(waveform: Any) -> tuple[Any, int, int, bool]:
    """Normalize waveform once to a 2D [C, S] float32 NumPy array (when available) or list[list[float]]."""
    np = _get_numpy()
    if np is not None:
        if _is_torch_tensor(waveform):
            arr = np.asarray(waveform.detach().float().cpu().numpy(), dtype=np.float32)
        elif isinstance(waveform, np.ndarray):
            arr = np.asarray(waveform, dtype=np.float32)
        else:
            arr = None
        if arr is not None:
            if arr.ndim == 0:
                arr = arr.reshape(1, 1)
            elif arr.ndim == 1:
                arr = arr[np.newaxis, :]
            if arr.shape[0] == 0:
                arr = np.empty((1, 0), dtype=np.float32)
            return arr, int(arr.shape[0]), int(arr.shape[1]), True
    channels, _ = _to_channel_lists(waveform)
    n_ch = len(channels)
    n_samples = len(channels[0]) if n_ch else 0
    return channels, n_ch, n_samples, False


def _pack_audio_planes_numpy(channels: Any, sample_format: str) -> list[bytes]:
    """Vectorized NumPy packing of float32 [-1, 1] [C, S] array into raw byte planes for PyAV AudioFrame."""
    np = _get_numpy()
    n_ch = int(channels.shape[0])
    n_samples = int(channels.shape[1]) if channels.ndim > 1 else 0
    if sample_format == "fltp":
        if n_samples == 0:
            return [b"" for _ in range(n_ch)]
        clipped = np.clip(np.asarray(channels, dtype=np.float32), -1.0, 1.0)
        return [np.ascontiguousarray(clipped[c], dtype=np.float32).tobytes() for c in range(n_ch)]
    if sample_format == "s16":
        if n_samples == 0 or n_ch == 0:
            return [b""]
        clipped = np.clip(np.asarray(channels, dtype=np.float64), -1.0, 1.0)
        scaled = np.rint(clipped.T * 32767.0)
        interleaved = np.clip(scaled, -32768.0, 32767.0).astype(np.int16)
        return [np.ascontiguousarray(interleaved).tobytes()]
    if sample_format == "s32":
        if n_samples == 0 or n_ch == 0:
            return [b""]
        clipped = np.clip(np.asarray(channels, dtype=np.float64), -1.0, 1.0)
        scaled = np.rint(clipped.T * 2147483647.0)
        # Quantize to 24-bit precision aligned to upper 24 bits of s32 for pcm_s24le / 24-bit flac
        iv = np.clip(scaled, -2147483648.0, 2147483647.0).astype(np.int32)
        interleaved = np.bitwise_and(iv, np.int32(-256))
        return [np.ascontiguousarray(interleaved).tobytes()]
    raise ValueError(f"Unsupported sample_format {sample_format!r}")


def _pack_audio_planes_python(channels: list[list[float]], sample_format: str) -> list[bytes]:
    """Pure-Python packing of float32 [-1, 1] channel lists into raw byte planes for PyAV AudioFrame."""
    n_ch = len(channels)
    n_samples = len(channels[0]) if n_ch else 0
    if sample_format == "fltp":
        planes = []
        for ch in channels:
            arr = array.array("f", (max(-1.0, min(1.0, s)) for s in ch))
            planes.append(arr.tobytes())
        return planes
    if sample_format == "s16":
        interleaved = array.array("h")
        for i in range(n_samples):
            for c in range(n_ch):
                v = max(-1.0, min(1.0, channels[c][i]))
                interleaved.append(max(-32768, min(32767, int(round(v * 32767.0)))))
        return [interleaved.tobytes()]
    if sample_format == "s32":
        interleaved = array.array("i")
        scale = 2147483647.0
        for i in range(n_samples):
            for c in range(n_ch):
                v = max(-1.0, min(1.0, channels[c][i]))
                # Quantize to 24-bit precision aligned to upper 24 bits of s32 for pcm_s24le / 24-bit flac
                iv = max(-2147483648, min(2147483647, int(round(v * scale))))
                interleaved.append(iv & ~0xFF)
        return [interleaved.tobytes()]
    raise ValueError(f"Unsupported sample_format {sample_format!r}")


def _pack_audio_planes(channels: Any, sample_format: str) -> list[bytes]:
    """Pack float32 [-1, 1] channels (NumPy array or channel lists) into raw byte planes for PyAV AudioFrame."""
    if _is_numpy_array(channels):
        return _pack_audio_planes_numpy(channels, sample_format)
    return _pack_audio_planes_python(channels, sample_format)


def _encode_normalized_audio_to_stream(
    container,
    stream,
    channels: Any,
    n_ch: int,
    n_samples: int,
    is_numpy: bool,
    sample_rate: int,
    audio_format: str = "aac",
) -> int:
    if n_samples == 0:
        return 0
    layout = "mono" if n_ch == 1 else "stereo"
    if n_ch > 2:
        channels = channels[:2]
        n_ch = 2
    target_fmt = stream.codec_context.format.name if stream.codec_context.format else AUDIO_FORMATS[audio_format]["sample_format"]
    chunk_size = 4096
    pts = 0
    for start in range(0, n_samples, chunk_size):
        end = min(n_samples, start + chunk_size)
        sub = channels[:, start:end] if is_numpy else [ch[start:end] for ch in channels]
        frame = av.AudioFrame(format=target_fmt, layout=layout, samples=end - start)
        frame.sample_rate = int(sample_rate)
        frame.pts = pts
        planes = _pack_audio_planes(sub, target_fmt)
        for idx, raw_bytes in enumerate(planes):
            frame.planes[idx].update(raw_bytes)
        for pkt in stream.encode(frame):
            container.mux(pkt)
        pts += end - start
    for pkt in stream.encode(None):
        container.mux(pkt)
    return n_samples


def encode_audio_to_stream(container, stream, waveform: Any, sample_rate: int, audio_format: str = "aac") -> int:
    """Mux `waveform` ([C, S] float in [-1, 1]) into an open PyAV `container` and `stream`. Returns sample count."""
    channels, n_ch, n_samples, is_numpy = _normalize_audio_waveform(waveform)
    return _encode_normalized_audio_to_stream(
        container, stream, channels, n_ch, n_samples, is_numpy, sample_rate, audio_format=audio_format
    )


def write_audio_file(path: str, waveform: Any, sample_rate: int, audio_format: str = "pcm_s24le") -> dict[str, Any]:
    """Write a standalone lossless audio file (24-bit WAV or FLAC) via PyAV atomically."""
    if audio_format not in ("pcm_s24le", "pcm_s16le", "flac"):
        raise ValueError(f"Standalone audio export requires pcm_s24le, pcm_s16le, or flac; got {audio_format!r}.")
    channels, raw_n_ch, n_samples, is_numpy = _normalize_audio_waveform(waveform)
    n_ch = min(2, max(1, raw_n_ch))
    if raw_n_ch > n_ch:
        channels = channels[:n_ch]
    layout = "mono" if n_ch == 1 else "stereo"
    ext = ".flac" if audio_format == "flac" else ".wav"
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.{threading.get_ident()}.tmp{ext}"
    try:
        with av.open(tmp_path, mode="w") as container:
            stream = container.add_stream(audio_format, rate=int(sample_rate), layout=layout)
            if audio_format == "flac":
                stream.codec_context.format = "s32"
            _encode_normalized_audio_to_stream(
                container, stream, channels, n_ch, n_samples, is_numpy, int(sample_rate), audio_format=audio_format
            )
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return {
        "file": os.path.basename(path),
        "path": path,
        "format": "flac" if audio_format == "flac" else "wav",
        "codec": audio_format,
        "sample_rate": int(sample_rate),
        "channels": n_ch,
        "samples": n_samples,
        "duration": n_samples / float(sample_rate) if sample_rate else 0.0,
    }


def export_audio_stems(
    folder: str,
    prefix: str,
    *,
    generated: tuple[Any, int] | None = None,
    soundtrack_slots: dict[str, tuple[Any, int]] | None = None,
    mixed: tuple[Any, int] | None = None,
    stem_format: str = "wav",
) -> list[dict[str, Any]]:
    """Export aligned lossless audio stems (24-bit WAV or FLAC) for generated, soundtrack slots, and combined mix."""
    fmt = str(stem_format or "wav").lower().lstrip(".")
    if fmt not in STEM_FORMATS:
        raise ValueError(f"Unknown stem_format {stem_format!r}; choose one of {', '.join(STEM_FORMATS)}.")
    audio_codec = "pcm_s24le" if fmt == "wav" else "flac"
    ext = ".wav" if fmt == "wav" else ".flac"
    os.makedirs(folder, exist_ok=True)
    stems: list[dict[str, Any]] = []

    if generated is not None:
        wave, sr = generated
        fname = f"{prefix}_stem_generated{ext}"
        info = write_audio_file(os.path.join(folder, fname), wave, int(sr), audio_format=audio_codec)
        stems.append({"bus": "generated", "role": "generated", **info})

    for slot in sorted((soundtrack_slots or {}).keys()):
        pair = soundtrack_slots[slot]
        if pair is None:
            continue
        wave, sr = pair
        safe_slot = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in str(slot))
        fname = f"{prefix}_stem_{safe_slot}{ext}"
        info = write_audio_file(os.path.join(folder, fname), wave, int(sr), audio_format=audio_codec)
        stems.append({"bus": slot, "role": f"soundtrack_{safe_slot}", **info})

    if mixed is not None:
        wave, sr = mixed
        fname = f"{prefix}_stem_mix{ext}"
        info = write_audio_file(os.path.join(folder, fname), wave, int(sr), audio_format=audio_codec)
        stems.append({"bus": "mix", "role": "mix", **info})

    return stems
