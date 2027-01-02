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

ASPECT_PRESETS: dict[str, dict[str, Any]] = {
    "native": {
        "id": "native",
        "label": "Native (timeline resolution)",
        "width": None,
        "height": None,
        "aspect_ratio": None,
    },
    "vertical_9_16": {
        "id": "vertical_9_16",
        "label": "9:16 Vertical (1080×1920)",
        "width": 1080,
        "height": 1920,
        "aspect_ratio": "9:16",
    },
    "square_1_1": {
        "id": "square_1_1",
        "label": "1:1 Square (1080×1080)",
        "width": 1080,
        "height": 1080,
        "aspect_ratio": "1:1",
    },
    "portrait_4_5": {
        "id": "portrait_4_5",
        "label": "4:5 Portrait (1080×1350)",
        "width": 1080,
        "height": 1350,
        "aspect_ratio": "4:5",
    },
    "landscape_16_9": {
        "id": "landscape_16_9",
        "label": "16:9 Landscape (1920×1080)",
        "width": 1920,
        "height": 1080,
        "aspect_ratio": "16:9",
    },
}

_ASPECT_PRESET_ALIASES: dict[str, str] = {
    "default": "native",
    "source": "native",
    "original": "native",
    "9:16": "vertical_9_16",
    "9x16": "vertical_9_16",
    "vertical": "vertical_9_16",
    "reels": "vertical_9_16",
    "tiktok": "vertical_9_16",
    "shorts": "vertical_9_16",
    "1:1": "square_1_1",
    "1x1": "square_1_1",
    "square": "square_1_1",
    "4:5": "portrait_4_5",
    "4x5": "portrait_4_5",
    "portrait": "portrait_4_5",
    "16:9": "landscape_16_9",
    "16x9": "landscape_16_9",
    "landscape": "landscape_16_9",
    "widescreen": "landscape_16_9",
}

FRAMING_MODES = ("center_crop", "fit_letterbox", "fit_blur_bg")

FRAMING_MODE_SPECS: dict[str, dict[str, Any]] = {
    "center_crop": {
        "id": "center_crop",
        "label": "Fill & Crop (uses per-clip pan)",
        "description": "Crop to fill target aspect ratio using each clip's horizontal pan anchor (crop_x).",
    },
    "fit_letterbox": {
        "id": "fit_letterbox",
        "label": "Fit (Black Letterbox)",
        "description": "Scale full frame to fit inside target dimensions with black bars.",
    },
    "fit_blur_bg": {
        "id": "fit_blur_bg",
        "label": "Fit (Blurred Background)",
        "description": "Scale full frame to fit inside target dimensions over a blurred background fill.",
    },
}

_FRAMING_MODE_ALIASES: dict[str, str] = {
    "crop": "center_crop",
    "fill": "center_crop",
    "letterbox": "fit_letterbox",
    "pad": "fit_letterbox",
    "blur": "fit_blur_bg",
    "blur_bg": "fit_blur_bg",
}

LOUDNESS_TRUE_PEAK_DBTP = -1.0
LOUDNESS_TRUE_PEAK_CEILING = math.pow(10.0, LOUDNESS_TRUE_PEAK_DBTP / 20.0)
LOUDNESS_ABSOLUTE_GATE_LUFS = -70.0
LOUDNESS_RELATIVE_GATE_OFFSET_LU = -10.0
LOUDNESS_TARGET_MIN_LUFS = -36.0
LOUDNESS_TARGET_MAX_LUFS = -5.0

LOUDNESS_PRESETS: dict[str, dict[str, Any]] = {
    "off": {
        "id": "off",
        "label": "Off (no normalization)",
        "target_lufs": None,
        "true_peak_dbtp": None,
    },
    "streaming_14": {
        "id": "streaming_14",
        "label": "Streaming / YouTube (-14 LUFS)",
        "target_lufs": -14.0,
        "true_peak_dbtp": LOUDNESS_TRUE_PEAK_DBTP,
    },
    "podcast_16": {
        "id": "podcast_16",
        "label": "Podcast / Mobile (-16 LUFS)",
        "target_lufs": -16.0,
        "true_peak_dbtp": LOUDNESS_TRUE_PEAK_DBTP,
    },
    "broadcast_24": {
        "id": "broadcast_24",
        "label": "Broadcast EBU R128 (-24 LUFS)",
        "target_lufs": -24.0,
        "true_peak_dbtp": LOUDNESS_TRUE_PEAK_DBTP,
    },
}

_LOUDNESS_PRESET_ALIASES: dict[str, str] = {
    "none": "off",
    "disabled": "off",
    "-14": "streaming_14",
    "-14_lufs": "streaming_14",
    "youtube": "streaming_14",
    "streaming": "streaming_14",
    "-16": "podcast_16",
    "-16_lufs": "podcast_16",
    "podcast": "podcast_16",
    "mobile": "podcast_16",
    "-24": "broadcast_24",
    "-24_lufs": "broadcast_24",
    "broadcast": "broadcast_24",
    "ebu_r128": "broadcast_24",
    "r128": "broadcast_24",
}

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
        "aspect_presets": [copy.deepcopy(spec) for spec in ASPECT_PRESETS.values()],
        "framing_modes": [copy.deepcopy(spec) for spec in FRAMING_MODE_SPECS.values()],
        "loudness_presets": [copy.deepcopy(spec) for spec in LOUDNESS_PRESETS.values()],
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

    rt_in = raw.get("room_tone_matching")
    if rt_in is None:
        room_tone_matching = True
    elif isinstance(rt_in, bool):
        room_tone_matching = rt_in
    else:
        raise ValueError("room_tone_matching must be a boolean.")

    raw_loudness_preset = raw.get("loudness_preset")
    raw_loudness_target = raw.get("loudness_target_lufs")
    has_loudness_target = raw_loudness_target is not None and raw_loudness_target != ""
    if raw_loudness_preset is not None and raw_loudness_preset != "":
        preset_norm = str(raw_loudness_preset).strip().lower()
        preset_norm = _LOUDNESS_PRESET_ALIASES.get(preset_norm, preset_norm)
        if preset_norm == "custom":
            if not has_loudness_target:
                raise ValueError("loudness_preset='custom' requires loudness_target_lufs.")
            loudness_preset = "custom"
        elif preset_norm in LOUDNESS_PRESETS:
            loudness_preset = preset_norm
        elif preset_norm in ("streaming_-14lufs", "broadcast_-23lufs", "cinema_-27lufs"):
            # Handled by sequence_mastering.master_audio to avoid double normalization.
            loudness_preset = "custom" if has_loudness_target else "off"
        else:
            raise ValueError(
                f"Unknown loudness_preset {raw_loudness_preset!r}; choose one of {', '.join(LOUDNESS_PRESETS)} or 'custom'."
            )
    else:
        loudness_preset = "custom" if has_loudness_target else "off"

    if has_loudness_target:
        if isinstance(raw_loudness_target, bool):
            raise ValueError("loudness_target_lufs must be a number between -36 and -5 LUFS.")
        try:
            loudness_target_lufs: float | None = round(float(raw_loudness_target), 2)
        except (TypeError, ValueError) as exc:
            raise ValueError("loudness_target_lufs must be a number between -36 and -5 LUFS.") from exc
        if not math.isfinite(loudness_target_lufs) or not (
            LOUDNESS_TARGET_MIN_LUFS <= loudness_target_lufs <= LOUDNESS_TARGET_MAX_LUFS
        ):
            raise ValueError(
                f"loudness_target_lufs must be between {LOUDNESS_TARGET_MIN_LUFS:g} and {LOUDNESS_TARGET_MAX_LUFS:g} LUFS, "
                f"got {loudness_target_lufs}."
            )
        if loudness_preset == "off":
            loudness_preset = "custom"
    elif loudness_preset in LOUDNESS_PRESETS:
        loudness_target_lufs = LOUDNESS_PRESETS[loudness_preset]["target_lufs"]
    else:
        loudness_target_lufs = None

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

    raw_aspect = raw.get("aspect_preset")
    if raw_aspect is not None and raw_aspect != "":
        if isinstance(raw_aspect, bool):
            raise ValueError(
                f"Unknown aspect_preset {raw_aspect!r}; choose one of {', '.join(ASPECT_PRESETS)}."
            )
        aspect_norm = str(raw_aspect).strip().lower()
        aspect_preset = _ASPECT_PRESET_ALIASES.get(aspect_norm, aspect_norm)
        if aspect_preset not in ASPECT_PRESETS:
            raise ValueError(
                f"Unknown aspect_preset {raw_aspect!r}; choose one of {', '.join(ASPECT_PRESETS)}."
            )
    else:
        aspect_preset = "native"
    aspect_spec = ASPECT_PRESETS[aspect_preset]
    target_width: int | None = aspect_spec["width"]
    target_height: int | None = aspect_spec["height"]

    raw_framing = raw.get("framing_mode")
    if raw_framing is not None and raw_framing != "":
        if isinstance(raw_framing, bool):
            raise ValueError(
                f"Unknown framing_mode {raw_framing!r}; choose one of {', '.join(FRAMING_MODES)}."
            )
        framing_norm = str(raw_framing).strip().lower()
        framing_mode = _FRAMING_MODE_ALIASES.get(framing_norm, framing_norm)
        if framing_mode not in FRAMING_MODES:
            raise ValueError(
                f"Unknown framing_mode {raw_framing!r}; choose one of {', '.join(FRAMING_MODES)}."
            )
    else:
        framing_mode = "center_crop"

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
        and room_tone_matching
        and loudness_preset == "off"
        and loudness_target_lufs is None
        and not export_stems
        and not export_subtitles
        and not burn_in_captions
        and not has_range
        and aspect_preset == "native"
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
        "room_tone_matching": room_tone_matching,
        "loudness_preset": loudness_preset,
        "loudness_target_lufs": loudness_target_lufs,
        "export_stems": export_stems,
        "stem_format": stem_format,
        "export_subtitles": export_subtitles,
        "subtitle_format": subtitle_format,
        "subtitle_source": subtitle_source,
        "subtitle_include_speakers": subtitle_include_speakers,
        "burn_in_captions": burn_in_captions,
        "in_frame": in_frame,
        "out_frame": out_frame,
        "aspect_preset": aspect_preset,
        "framing_mode": framing_mode,
        "target_width": target_width,
        "target_height": target_height,
        "is_default_mp4": is_default_mp4,
    }


def attach_reframing_digest(spec: dict[str, Any] | None, timeline: Any = None) -> dict[str, Any] | None:
    """Attach a deterministic digest of non-zero per-clip `crop_x` anchors when social reframing is active."""
    if not isinstance(spec, dict):
        return spec
    if spec.get("aspect_preset", "native") == "native":
        return spec
    if timeline is None:
        return spec
    crop_values = getattr(timeline, "crop_x", None) or ()
    boxes = getattr(timeline, "boxes", None) or ()
    entries = []
    for idx, box in enumerate(boxes):
        raw_val = crop_values[idx] if idx < len(crop_values) else None
        if raw_val is None or isinstance(raw_val, bool):
            val = 0.0
        else:
            try:
                val = float(raw_val)
            except (TypeError, ValueError):
                val = 0.0
            val = max(-1.0, min(1.0, val)) if math.isfinite(val) else 0.0
        if abs(val) > 1e-6:
            entries.append((getattr(box, "id", str(idx)), round(val, 4)))
    if not entries:
        if "reframing_digest" in spec:
            updated = dict(spec)
            updated.pop("reframing_digest", None)
            return updated
        return spec
    import hashlib
    import json
    digest = hashlib.sha1(json.dumps(entries, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]
    return {**spec, "reframing_digest": digest}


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
        "room_tone_matching": bool(spec.get("room_tone_matching", True)),
        "export_stems": spec["export_stems"],
        "stem_format": spec["stem_format"] if spec["export_stems"] else None,
    }
    if spec.get("loudness_target_lufs") is not None:
        key["loudness_preset"] = spec.get("loudness_preset", "custom")
        key["loudness_target_lufs"] = spec.get("loudness_target_lufs")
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
    if spec.get("aspect_preset", "native") != "native":
        key["aspect_preset"] = spec["aspect_preset"]
        key["framing_mode"] = spec.get("framing_mode", "center_crop")
        key["target_width"] = spec.get("target_width")
        key["target_height"] = spec.get("target_height")
        if spec.get("reframing_digest"):
            key["reframing_digest"] = spec["reframing_digest"]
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
    """Convert a [1, C, S], [C, S], or [S] waveform (torch.Tensor, numpy array, or nested list) to list[list[float]]."""
    was_torch = _is_torch_tensor(waveform)
    if was_torch:
        t = waveform.detach().float().cpu()
        if t.ndim == 3 and t.shape[0] == 1:
            t = t.squeeze(0)
        data = t.tolist()
    elif hasattr(waveform, "tolist"):
        arr = waveform
        if getattr(arr, "ndim", 0) == 3 and arr.shape[0] == 1:
            arr = arr[0]
        data = arr.tolist()
    else:
        data = waveform
    if not data:
        return [[]], was_torch
    if isinstance(data, list) and len(data) == 1 and isinstance(data[0], list) and data[0] and isinstance(data[0][0], list):
        data = data[0]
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


def _apply_clip_protection(channels: list[list[float]], *, threshold: float = 0.98, ceiling: float = 1.0) -> list[list[float]]:
    """Soft-knee limiter / peak protection keeping all samples strictly within [-ceiling, ceiling]."""
    peak = 0.0
    for ch in channels:
        for s in ch:
            a = abs(s)
            if a > peak:
                peak = a
    ceil_val = max(0.1, min(1.0, float(ceiling)))
    if peak <= ceil_val:
        return channels
    # Soft-knee tanh limiting above `threshold` with guaranteed [-ceiling, ceiling] ceiling.
    knee = max(0.1, min(ceil_val - 1e-4, float(threshold)))
    headroom = ceil_val - knee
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
                limited.append(sign * min(ceil_val, val))
        out.append(limited)
    return out


def _db_to_linear(db: float) -> float:
    return math.pow(10.0, float(db) / 20.0)


def is_audio_clip_audible(clip: dict[str, Any], clips: list[dict[str, Any]]) -> bool:
    """Whether `clip` is audible given per-clip `muted`/`disabled` and timeline-wide `solo` flags.

    When any clip has `solo: True`, all non-soloed clips are silenced while individual `muted: True`
    or `disabled: True` flags are always respected.
    """
    if clip.get("muted") is True or clip.get("disabled") is True:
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


AUDIO_VOLUME_KEYFRAMES_MAX = 256


def _normalize_volume_keyframes(volume_keyframes: Any, duration_sec: float) -> list[tuple[float, float]]:
    """Return sorted `[(t_sec, linear_gain), ...]` pairs from raw `volume_keyframes`, or `[]`."""
    if not isinstance(volume_keyframes, (list, tuple)) or len(volume_keyframes) == 0:
        return []
    dur = max(0.0, float(duration_sec or 0.0))
    pts: list[tuple[float, float]] = []
    for kf in volume_keyframes:
        if not isinstance(kf, dict):
            continue
        raw_t = kf.get("t_sec")
        raw_db = kf.get("gain_db")
        if (
            type(raw_t) is bool
            or not isinstance(raw_t, (int, float))
            or not math.isfinite(float(raw_t))
            or type(raw_db) is bool
            or not isinstance(raw_db, (int, float))
            or not math.isfinite(float(raw_db))
        ):
            continue
        t_val = max(0.0, min(dur, float(raw_t))) if dur > 0.0 else max(0.0, float(raw_t))
        db_val = max(-60.0, min(24.0, float(raw_db)))
        pts.append((t_val, _db_to_linear(db_val)))
    pts.sort(key=lambda item: item[0])
    if len(pts) > AUDIO_VOLUME_KEYFRAMES_MAX:
        pts = pts[:AUDIO_VOLUME_KEYFRAMES_MAX]
    return pts


def _eval_keyframe_gain_scalar(local_t: float, kfs: list[tuple[float, float]]) -> float:
    """Evaluate piecewise-linear keyframe linear gain at clip-local `local_t` (right-limit on duplicate t)."""
    if len(kfs) == 1 or local_t < kfs[0][0]:
        return kfs[0][1]
    if local_t >= kfs[-1][0]:
        return kfs[-1][1]
    lo = 0
    hi = len(kfs) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if kfs[mid][0] <= local_t:
            lo = mid
        else:
            hi = mid
    t0, g0 = kfs[lo]
    t1, g1 = kfs[hi]
    dt = t1 - t0
    if dt <= 1e-12:
        return g1
    return g0 + (g1 - g0) * ((local_t - t0) / dt)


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
    volume_keyframes: Any = None,
    source_offset_sec: float = 0.0,
    reverse: bool = False,
    keyframe_duration_sec: float | None = None,
    speed: float = 1.0,
) -> Any:
    """Apply per-clip dB gain (or piecewise-linear `volume_keyframes`) and linear fade-in/fade-out ramps over `[clip_start_sec, clip_end_sec]`.

    Supports `torch.Tensor`, `numpy.ndarray`, and nested Python `list[list[float]]`.
    `waveform` spans `[window_start_sec, window_start_sec + num_samples / sample_rate)`.
    When `source_offset_sec` or `reverse` is supplied, `volume_keyframes` are evaluated in
    clip-elapsed source time while clip-edge fade-in and fade-out ramps remain anchored to
    `[clip_start_sec, clip_end_sec]`.
    """
    sr = max(1, int(sample_rate))
    gain = _db_to_linear(max(-60.0, min(24.0, float(gain_db or 0.0))))
    dur = max(0.0, float(clip_end_sec) - float(clip_start_sec))
    fin, fout = clamp_audio_fades(fade_in_sec, fade_out_sec, dur)
    has_fade = fin > 1e-9 or fout > 1e-9
    kf_dur = (
        float(keyframe_duration_sec)
        if keyframe_duration_sec is not None and float(keyframe_duration_sec) > 0.0
        else dur
    )
    kfs = _normalize_volume_keyframes(volume_keyframes, kf_dur)
    has_kfs = len(kfs) > 0
    if not has_kfs and not has_fade and abs(gain - 1.0) <= 1e-9:
        return waveform
    src_off = float(source_offset_sec or 0.0)
    is_rev = bool(reverse)
    spd = (
        float(speed)
        if isinstance(speed, (int, float))
        and not isinstance(speed, bool)
        and math.isfinite(speed)
        and float(speed) > 0.0
        else 1.0
    )

    if _is_torch_tensor(waveform):
        import torch
        t = waveform.detach().float().clone()
        num_samples = t.shape[-1]
        if num_samples == 0:
            return t
        if not has_kfs and not has_fade:
            return t * gain
        times = float(window_start_sec) + torch.arange(num_samples, dtype=torch.float64, device=t.device) / float(sr)
        if has_kfs:
            local_t = (src_off + (float(clip_end_sec) - times) * spd) if is_rev else (src_off + (times - float(clip_start_sec)) * spd)
            if len(kfs) == 1:
                env = torch.full((num_samples,), float(kfs[0][1]), dtype=torch.float64, device=t.device)
            else:
                kt = torch.tensor([p[0] for p in kfs], dtype=torch.float64, device=t.device)
                kg = torch.tensor([p[1] for p in kfs], dtype=torch.float64, device=t.device)
                idx = torch.searchsorted(kt, local_t, right=True)
                idx_hi = idx.clamp(max=len(kfs) - 1)
                idx_lo = (idx - 1).clamp(min=0)
                t0 = kt[idx_lo]
                t1 = kt[idx_hi]
                g0 = kg[idx_lo]
                g1 = kg[idx_hi]
                dt = t1 - t0
                frac = torch.where(dt > 1e-12, (local_t - t0) / torch.where(dt > 1e-12, dt, torch.ones_like(dt)), torch.zeros_like(dt))
                env = torch.where(idx == 0, kg[0], torch.where(idx >= len(kfs), kg[-1], torch.where(dt > 1e-12, g0 + (g1 - g0) * frac, g1)))
        else:
            env = torch.full((num_samples,), float(gain), dtype=torch.float64, device=t.device)
        if fin > 1e-9:
            ramp_in = ((times - float(clip_start_sec)) / float(fin)).clamp(0.0, 1.0)
            env = env * ramp_in
        if fout > 1e-9:
            ramp_out = ((float(clip_end_sec) - times) / float(fout)).clamp(0.0, 1.0)
            env = env * ramp_out
        return t * env.to(dtype=torch.float32)

    if _is_numpy_array(waveform):
        np = _get_numpy()
        arr = np.asarray(waveform, dtype=np.float32).copy()
        num_samples = arr.shape[-1]
        if num_samples == 0:
            return arr
        if not has_kfs and not has_fade:
            return arr * np.float32(gain)
        times = float(window_start_sec) + np.arange(num_samples, dtype=np.float64) / float(sr)
        if has_kfs:
            local_t = (src_off + (float(clip_end_sec) - times) * spd) if is_rev else (src_off + (times - float(clip_start_sec)) * spd)
            if len(kfs) == 1:
                env = np.full(num_samples, float(kfs[0][1]), dtype=np.float64)
            else:
                kt = np.array([p[0] for p in kfs], dtype=np.float64)
                kg = np.array([p[1] for p in kfs], dtype=np.float64)
                idx = np.searchsorted(kt, local_t, side="right")
                idx_hi = np.minimum(idx, len(kfs) - 1)
                idx_lo = np.maximum(idx - 1, 0)
                t0 = kt[idx_lo]
                t1 = kt[idx_hi]
                g0 = kg[idx_lo]
                g1 = kg[idx_hi]
                dt = t1 - t0
                safe_dt = np.where(dt > 1e-12, dt, 1.0)
                frac = np.where(dt > 1e-12, (local_t - t0) / safe_dt, 0.0)
                env = np.where(
                    idx == 0,
                    kg[0],
                    np.where(idx >= len(kfs), kg[-1], np.where(dt > 1e-12, g0 + (g1 - g0) * frac, g1)),
                )
        else:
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
    if has_kfs or has_fade:
        inv_sr = 1.0 / float(sr)
        c_start = float(clip_start_sec)
        c_end = float(clip_end_sec)
        w_start = float(window_start_sec)
        for i in range(num_samples):
            t_val = w_start + i * inv_sr
            if has_kfs:
                local_t = (src_off + (c_end - t_val) * spd) if is_rev else (src_off + (t_val - c_start) * spd)
                base = _eval_keyframe_gain_scalar(local_t, kfs)
            else:
                base = gain
            factor = 1.0
            if fin > 1e-9 and t_val < c_start + fin:
                factor *= max(0.0, min(1.0, (t_val - c_start) / fin))
            if fout > 1e-9 and t_val > c_end - fout:
                factor *= max(0.0, min(1.0, (c_end - t_val) / fout))
            env_list[i] = base * factor
    out = [[s * env_list[i] for i, s in enumerate(ch)] for ch in channels]
    return _from_channel_lists(out, as_torch=was_torch)


def _apply_clip_protection_tensor(waveform: Any, *, threshold: float = 0.98, ceiling: float = 1.0) -> Any:
    """Vectorized PyTorch soft-knee limiter keeping all samples within [-ceiling, ceiling]."""
    ceil_val = max(0.1, min(1.0, float(ceiling)))
    if waveform.numel() == 0 or float(waveform.abs().max().item()) <= ceil_val:
        return waveform
    import torch
    knee = max(0.1, min(ceil_val - 1e-4, float(threshold)))
    headroom = ceil_val - knee
    abs_m = waveform.abs()
    excess = (abs_m - knee).clamp(min=0.0) / headroom
    limited = knee + headroom * torch.tanh(excess)
    return torch.where(abs_m <= knee, waveform, waveform.sign() * limited).clamp(-ceil_val, ceil_val)


def _apply_clip_protection_numpy(waveform: Any, *, threshold: float = 0.98, ceiling: float = 1.0) -> Any:
    """Vectorized NumPy soft-knee limiter keeping all samples within [-ceiling, ceiling]."""
    np = _get_numpy()
    arr = np.asarray(waveform, dtype=np.float32)
    ceil_val = max(0.1, min(1.0, float(ceiling)))
    if arr.size == 0 or float(np.max(np.abs(arr))) <= ceil_val:
        return arr
    knee = max(0.1, min(ceil_val - 1e-4, float(threshold)))
    headroom = ceil_val - knee
    abs_m = np.abs(arr)
    excess = np.maximum(abs_m - knee, 0.0) / headroom
    limited = knee + headroom * np.tanh(excess)
    return np.clip(np.where(abs_m <= knee, arr, np.sign(arr) * limited), -ceil_val, ceil_val).astype(np.float32)


def _scale_and_clip_protect(
    waveform: Any,
    gain_db: float,
    *,
    clip_protect: bool = True,
    threshold: float = 0.98,
    ceiling: float = 1.0,
) -> Any:
    """Apply dB gain and optional soft-knee clip protection using vectorized fast paths when available."""
    gain = _db_to_linear(gain_db)
    is_unity = abs(gain - 1.0) <= 1e-12
    if _is_torch_tensor(waveform):
        t = waveform.detach().float().cpu()
        if t.ndim == 3 and t.shape[0] == 1:
            t = t.squeeze(0)
        if t.ndim == 1:
            t = t.unsqueeze(0)
        scaled = t if is_unity else (t * gain)
        if clip_protect:
            scaled = _apply_clip_protection_tensor(scaled, threshold=threshold, ceiling=ceiling)
        return scaled
    if _is_numpy_array(waveform):
        np = _get_numpy()
        arr = np.asarray(waveform, dtype=np.float32)
        if arr.ndim == 3 and arr.shape[0] == 1:
            arr = arr[0]
        if arr.ndim == 1:
            arr = arr[np.newaxis, :]
        scaled = arr if is_unity else (arr * np.float32(gain))
        if clip_protect:
            scaled = _apply_clip_protection_numpy(scaled, threshold=threshold, ceiling=ceiling)
        return scaled
    channels, was_torch = _to_channel_lists(waveform)
    scaled = channels if is_unity else [[s * gain for s in ch] for ch in channels]
    if clip_protect:
        scaled = _apply_clip_protection(scaled, threshold=threshold, ceiling=ceiling)
    return _from_channel_lists(scaled, as_torch=was_torch)


# ---------------------------------------------------------------------------
# ITU-R BS.1770-4 K-weighted gated loudness measurement & LUFS normalization
# ---------------------------------------------------------------------------

def _k_weighting_biquads(sample_rate: int) -> tuple[tuple[float, float, float, float, float], tuple[float, float, float, float, float]]:
    """Return the two cascaded BS.1770-4 K-weighting biquad filters `(b0, b1, b2, a1, a2)` for `sample_rate`."""
    fs = max(8000.0, float(sample_rate))
    # Stage 1: pre-filter high-shelf (+4 dB above ~1681.97 Hz)
    f0_hs = 1681.974450955533
    g_hs = 3.999843853973347
    q_hs = 0.7071752369554196
    k_hs = math.tan(math.pi * f0_hs / fs)
    vh = math.pow(10.0, g_hs / 20.0)
    vb = math.pow(vh, 0.4996667741545416)
    a0_hs = 1.0 + k_hs / q_hs + k_hs * k_hs
    stage1 = (
        (vh + vb * k_hs / q_hs + k_hs * k_hs) / a0_hs,
        2.0 * (k_hs * k_hs - vh) / a0_hs,
        (vh - vb * k_hs / q_hs + k_hs * k_hs) / a0_hs,
        2.0 * (k_hs * k_hs - 1.0) / a0_hs,
        (1.0 - k_hs / q_hs + k_hs * k_hs) / a0_hs,
    )
    # Stage 2: RLB high-pass filter (~38.14 Hz)
    # Per ITU-R BS.1770-4 Table 2, the numerator is unnormalized (1.0, -2.0, 1.0);
    # only the denominator coefficients (a1, a2) are normalized by a0_hp.
    f0_hp = 38.13547087602444
    q_hp = 0.5003270373238773
    k_hp = math.tan(math.pi * f0_hp / fs)
    a0_hp = 1.0 + k_hp / q_hp + k_hp * k_hp
    stage2 = (
        1.0,
        -2.0,
        1.0,
        2.0 * (k_hp * k_hp - 1.0) / a0_hp,
        (1.0 - k_hp / q_hp + k_hp * k_hp) / a0_hp,
    )
    return stage1, stage2


_PYAV_FILTER_CHUNK_SAMPLES = 65536


def _biquad_filter_1d(samples: Any, b0: float, b1: float, b2: float, a1: float, a2: float) -> list[float]:
    """Direct Form II Transposed biquad filter over a 1D iterable of samples (pure-Python fallback)."""
    z1 = 0.0
    z2 = 0.0
    out: list[float] = []
    append = out.append
    for x in samples:
        xf = float(x)
        y = b0 * xf + z1
        z1 = b1 * xf - a1 * y + z2
        z2 = b2 * xf - a2 * y
        append(y)
    return out


def _bs1770_channel_weights(n_ch: int) -> list[float]:
    """ITU-R BS.1770-4 channel weights (L, R, C = 1.0; Ls, Rs = 1.41; LFE at index 3 skipped in 5.1+)."""
    if n_ch <= 3:
        return [1.0] * n_ch
    if n_ch == 4:
        return [1.0, 1.0, 1.41, 1.41]
    if n_ch == 5:
        return [1.0, 1.0, 1.0, 1.41, 1.41]
    return [1.0, 1.0, 1.0, 0.0, 1.41, 1.41] + [1.0] * (n_ch - 6)


def _gated_lufs_from_block_energies(block_energies: list[float]) -> float | None:
    """Apply ITU-R BS.1770-4 two-stage gating (-70 LUFS absolute, -10 LU relative) to 400 ms block energies."""
    if not block_energies:
        return None
    abs_gate_energy = math.pow(10.0, (LOUDNESS_ABSOLUTE_GATE_LUFS + 0.691) / 10.0)
    abs_blocks = [e for e in block_energies if e > abs_gate_energy]
    if not abs_blocks:
        return None
    mean_abs = sum(abs_blocks) / float(len(abs_blocks))
    if mean_abs <= 0.0:
        return None
    rel_gate_lufs = -0.691 + 10.0 * math.log10(mean_abs) + LOUDNESS_RELATIVE_GATE_OFFSET_LU
    rel_gate_energy = math.pow(10.0, (rel_gate_lufs + 0.691) / 10.0)
    rel_blocks = [e for e in abs_blocks if e > rel_gate_energy]
    gated = rel_blocks if rel_blocks else abs_blocks
    mean_gated = sum(gated) / float(len(gated))
    if mean_gated <= 0.0:
        return None
    return -0.691 + 10.0 * math.log10(mean_gated)


def _extract_waveform_2d_info(waveform: Any) -> tuple[str, Any, int, int]:
    """Normalize waveform into a lightweight 2D representation without copying to giant Python float lists.

    Returns `(kind, data, n_ch, n_samples)` where `kind` is `'torch'`, `'numpy'`, or `'list'`.
    """
    if _is_torch_tensor(waveform):
        t = waveform.detach().cpu()
        if t.ndim == 3 and t.shape[0] == 1:
            t = t.squeeze(0)
        elif t.ndim == 1:
            t = t.unsqueeze(0)
        elif t.ndim == 0:
            t = t.reshape(1, 1)
        return "torch", t, int(t.shape[0]), int(t.shape[-1])
    if _is_numpy_array(waveform):
        np = _get_numpy()
        arr = np.asarray(waveform)
        if arr.ndim == 3 and arr.shape[0] == 1:
            arr = arr[0]
        elif arr.ndim == 1:
            arr = arr[np.newaxis, :]
        elif arr.ndim == 0:
            arr = arr.reshape(1, 1)
        return "numpy", arr, int(arr.shape[0]), int(arr.shape[-1])
    channels, _ = _to_channel_lists(waveform)
    if not channels:
        return "list", [], 0, 0
    return "list", channels, len(channels), len(channels[0])


def _k_weight_channel_pyav_f64(
    ch_source: Any,
    kind: str,
    n_samples: int,
    sr: int,
    stage1: tuple[float, float, float, float, float],
    stage2: tuple[float, float, float, float, float],
    *,
    np_mod: Any = None,
) -> Any:
    """Run cascaded BS.1770-4 K-weighting biquads on a single channel via PyAV native C filter graph (`dbl`)."""
    graph = av.filter.Graph()
    abuf = graph.add_abuffer(format="dbl", sample_rate=sr, layout="mono")
    b1 = graph.add(
        "biquad",
        f"b0={stage1[0]:.16g}:b1={stage1[1]:.16g}:b2={stage1[2]:.16g}:a0=1:a1={stage1[3]:.16g}:a2={stage1[4]:.16g}",
    )
    b2 = graph.add(
        "biquad",
        f"b0={stage2[0]:.16g}:b1={stage2[1]:.16g}:b2={stage2[2]:.16g}:a0=1:a1={stage2[3]:.16g}:a2={stage2[4]:.16g}",
    )
    afmt = graph.add("aformat", "sample_fmts=dbl")
    sink = graph.add("abuffersink")
    abuf.link_to(b1)
    b1.link_to(b2)
    b2.link_to(afmt)
    afmt.link_to(sink)
    graph.configure()

    if np_mod is not None:
        out = np_mod.empty(n_samples, dtype=np_mod.float64)
        pos = 0
    else:
        out_bytes = bytearray()

    for start in range(0, n_samples, _PYAV_FILTER_CHUNK_SAMPLES):
        end = min(n_samples, start + _PYAV_FILTER_CHUNK_SAMPLES)
        count = end - start
        frame = av.AudioFrame(format="dbl", layout="mono", samples=count)
        frame.sample_rate = sr
        frame.pts = start
        if kind == "numpy":
            chunk_buf = np_mod.ascontiguousarray(ch_source[start:end], dtype=np_mod.float64)
            frame.planes[0].update(chunk_buf)
        elif kind == "torch":
            if np_mod is not None:
                chunk_buf = np_mod.ascontiguousarray(ch_source[start:end].double().numpy(), dtype=np_mod.float64)
                frame.planes[0].update(chunk_buf)
            else:
                frame.planes[0].update(array.array("d", ch_source[start:end].double().tolist()).tobytes())
        else:
            frame.planes[0].update(array.array("d", ch_source[start:end]).tobytes())
        graph.push(frame)
        while True:
            try:
                of = graph.pull()
            except av.BlockingIOError:
                break
            k = of.samples
            if k <= 0:
                continue
            if np_mod is not None:
                take = min(k, n_samples - pos)
                if take > 0:
                    out[pos:pos + take] = np_mod.frombuffer(of.planes[0], dtype=np_mod.float64, count=take)
                    pos += take
            else:
                out_bytes.extend(bytes(of.planes[0])[: k * 8])
    graph.push(None)
    while True:
        try:
            of = graph.pull()
        except av.EOFError:
            break
        k = of.samples
        if k <= 0:
            continue
        if np_mod is not None:
            take = min(k, n_samples - pos)
            if take > 0:
                out[pos:pos + take] = np_mod.frombuffer(of.planes[0], dtype=np_mod.float64, count=take)
                pos += take
        else:
            out_bytes.extend(bytes(of.planes[0])[: k * 8])

    if np_mod is not None:
        if pos < n_samples:
            out[pos:] = 0.0
        return out
    arr_d = array.array("d")
    arr_d.frombytes(out_bytes[: n_samples * 8])
    if len(arr_d) < n_samples:
        arr_d.extend([0.0] * (n_samples - len(arr_d)))
    return arr_d


def _waveform_peak_linear(waveform: Any) -> float:
    """Return peak absolute sample value across all channels."""
    if _is_torch_tensor(waveform):
        return float(waveform.detach().abs().max().item()) if waveform.numel() > 0 else 0.0
    if _is_numpy_array(waveform):
        np = _get_numpy()
        arr = np.asarray(waveform)
        return float(np.max(np.abs(arr))) if arr.size > 0 else 0.0
    channels, _ = _to_channel_lists(waveform)
    peak = 0.0
    for ch in channels:
        for s in ch:
            a = abs(s)
            if a > peak:
                peak = a
    return peak


def measure_true_peak_linear(waveform: Any, sample_rate: int) -> float:
    """Measure 4x oversampled ITU-R BS.1770-4 true peak (linear amplitude) via PyAV windowed-sinc resampling."""
    sr = max(1, int(sample_rate))
    kind, data, n_ch, n_samples = _extract_waveform_2d_info(waveform)
    if n_ch == 0 or n_samples == 0:
        return 0.0
    sample_peak = _waveform_peak_linear(waveform)
    if sample_peak <= 0.0 or n_samples < 4:
        return sample_peak

    np = _get_numpy()
    try:
        max_tp = sample_peak
        for c in range(n_ch):
            ch_src = data[c]
            graph = av.filter.Graph()
            abuf = graph.add_abuffer(format="fltp", sample_rate=sr, layout="mono")
            res = graph.add("aresample", f"{sr * 4}")
            afmt = graph.add("aformat", "sample_fmts=fltp")
            sink = graph.add("abuffersink")
            abuf.link_to(res)
            res.link_to(afmt)
            afmt.link_to(sink)
            graph.configure()

            def _scan_frame(of: Any) -> None:
                nonlocal max_tp
                k = of.samples
                if k <= 0:
                    return
                if np is not None:
                    buf = np.frombuffer(of.planes[0], dtype=np.float32, count=k)
                    p = float(np.max(np.abs(buf)))
                    if p > max_tp:
                        max_tp = p
                else:
                    vals = array.array("f")
                    vals.frombytes(bytes(of.planes[0])[: k * 4])
                    for v in vals:
                        av_v = abs(v)
                        if av_v > max_tp:
                            max_tp = av_v

            for start in range(0, n_samples, _PYAV_FILTER_CHUNK_SAMPLES):
                end = min(n_samples, start + _PYAV_FILTER_CHUNK_SAMPLES)
                count = end - start
                frame = av.AudioFrame(format="fltp", layout="mono", samples=count)
                frame.sample_rate = sr
                frame.pts = start
                if kind == "numpy":
                    frame.planes[0].update(np.ascontiguousarray(ch_src[start:end], dtype=np.float32))
                elif kind == "torch":
                    if np is not None:
                        frame.planes[0].update(np.ascontiguousarray(ch_src[start:end].float().numpy(), dtype=np.float32))
                    else:
                        frame.planes[0].update(array.array("f", ch_src[start:end].float().tolist()).tobytes())
                else:
                    frame.planes[0].update(array.array("f", ch_src[start:end]).tobytes())
                graph.push(frame)
                while True:
                    try:
                        _scan_frame(graph.pull())
                    except av.BlockingIOError:
                        break
            graph.push(None)
            while True:
                try:
                    _scan_frame(graph.pull())
                except av.EOFError:
                    break
        return max_tp
    except Exception:
        return sample_peak


def measure_true_peak_dbtp(waveform: Any, sample_rate: int) -> float | None:
    """Measure 4x oversampled true peak in dBTP (`None` for silent/empty waveforms)."""
    tp = measure_true_peak_linear(waveform, sample_rate)
    if tp <= 0.0:
        return None
    return 20.0 * math.log10(tp)


def _apply_true_peak_limiter(waveform: Any, sample_rate: int, ceiling_lin: float) -> tuple[Any, float]:
    """Apply 4x oversampled lookahead gain-envelope true-peak limiting via PyAV `alimiter` (zero `tanh` waveshaping).

    Preserves exact input sample count and container type (`torch.Tensor`, `np.ndarray`, or `list[list[float]]`).
    Returns `(limited_waveform, true_peak_linear_after)` so callers avoid redundant 4x true-peak scans.
    Falls back to peak-constrained linear scaling if the PyAV filter graph is unavailable.
    """
    sr = max(1, int(sample_rate))
    kind, data, n_ch, n_samples = _extract_waveform_2d_info(waveform)
    if n_ch == 0 or n_samples == 0:
        return waveform, 0.0

    ceil_val = max(0.05, min(1.0, float(ceiling_lin)))
    # Slightly conservative internal alimiter ceiling to absorb downsampling filter ringing,
    # followed by a single linear safety trim if 4x true peak still exceeds ceiling_lin.
    limiter_target = max(0.05, ceil_val * 0.992)
    np = _get_numpy()

    try:
        use_stereo_linked = n_ch == 2
        if use_stereo_linked:
            layout = "stereo"
            groups = [[0, 1]]
        else:
            layout = "mono"
            groups = [[c] for c in range(n_ch)]

        if kind == "numpy" or (kind == "torch" and np is not None):
            out_arr = np.empty((n_ch, n_samples), dtype=np.float32)
        else:
            out_lists: list[list[float]] = [[] for _ in range(n_ch)]

        for ch_indices in groups:
            grp_ch = len(ch_indices)
            graph = av.filter.Graph()
            abuf = graph.add_abuffer(format="fltp", sample_rate=sr, layout=layout)
            r_up = graph.add("aresample", f"{sr * 4}")
            lim = graph.add("alimiter", f"level=0:limit={limiter_target:.6f}:attack=5:release=50:asc=0:latency=1")
            r_dn = graph.add("aresample", f"{sr}")
            afmt = graph.add("aformat", "sample_fmts=fltp")
            sink = graph.add("abuffersink")
            abuf.link_to(r_up)
            r_up.link_to(lim)
            lim.link_to(r_dn)
            r_dn.link_to(afmt)
            afmt.link_to(sink)
            graph.configure()

            pos = 0
            grp_bytes = [bytearray() for _ in range(grp_ch)] if not (kind == "numpy" or (kind == "torch" and np is not None)) else None

            def _drain_frame(of: Any) -> None:
                nonlocal pos
                k = of.samples
                if k <= 0:
                    return
                if grp_bytes is None:
                    take = min(k, n_samples - pos)
                    if take > 0:
                        for p_idx, ch_idx in enumerate(ch_indices):
                            out_arr[ch_idx, pos:pos + take] = np.frombuffer(of.planes[p_idx], dtype=np.float32, count=take)
                        pos += take
                else:
                    for p_idx in range(grp_ch):
                        grp_bytes[p_idx].extend(bytes(of.planes[p_idx])[: k * 4])

            for start in range(0, n_samples, _PYAV_FILTER_CHUNK_SAMPLES):
                end = min(n_samples, start + _PYAV_FILTER_CHUNK_SAMPLES)
                count = end - start
                frame = av.AudioFrame(format="fltp", layout=layout, samples=count)
                frame.sample_rate = sr
                frame.pts = start
                for p_idx, ch_idx in enumerate(ch_indices):
                    ch_src = data[ch_idx]
                    if kind == "numpy":
                        frame.planes[p_idx].update(np.ascontiguousarray(ch_src[start:end], dtype=np.float32))
                    elif kind == "torch":
                        if np is not None:
                            frame.planes[p_idx].update(np.ascontiguousarray(ch_src[start:end].float().numpy(), dtype=np.float32))
                        else:
                            frame.planes[p_idx].update(array.array("f", ch_src[start:end].float().tolist()).tobytes())
                    else:
                        frame.planes[p_idx].update(array.array("f", ch_src[start:end]).tobytes())
                graph.push(frame)
                while True:
                    try:
                        _drain_frame(graph.pull())
                    except av.BlockingIOError:
                        break
            graph.push(None)
            while True:
                try:
                    _drain_frame(graph.pull())
                except av.EOFError:
                    break

            if grp_bytes is None:
                if pos < n_samples:
                    for ch_idx in ch_indices:
                        out_arr[ch_idx, pos:] = 0.0
            else:
                for p_idx, ch_idx in enumerate(ch_indices):
                    arr_f = array.array("f")
                    arr_f.frombytes(grp_bytes[p_idx][: n_samples * 4])
                    if len(arr_f) < n_samples:
                        arr_f.extend([0.0] * (n_samples - len(arr_f)))
                    out_lists[ch_idx] = list(arr_f)

        if kind == "torch":
            import torch
            if np is not None:
                result = torch.from_numpy(out_arr)
            else:
                result = torch.tensor(out_lists, dtype=torch.float32)
        elif kind == "numpy":
            result = out_arr
        else:
            result = out_lists

        # Final true-peak safety trim if downsampling introduced tiny overshoot above ceiling_lin
        tp_after = measure_true_peak_linear(result, sr)
        if tp_after > ceil_val:
            trim_scale = (ceil_val * 0.999) / tp_after
            trim_db = 20.0 * math.log10(trim_scale)
            result = _scale_and_clip_protect(result, trim_db, clip_protect=False)
            tp_after = tp_after * trim_scale
        return result, tp_after
    except Exception:
        # Clean linear fallback: cap gain strictly so 4x true peak <= ceiling_lin (no tanh distortion)
        tp_now = measure_true_peak_linear(waveform, sr)
        if tp_now > ceil_val:
            trim_db = 20.0 * math.log10(ceil_val / tp_now)
            return _scale_and_clip_protect(waveform, trim_db, clip_protect=False), ceil_val
        return waveform, tp_now


def measure_integrated_lufs(waveform: Any, sample_rate: int) -> float | None:
    """Measure ITU-R BS.1770-4 K-weighted gated integrated loudness (LUFS).

    Returns `None` when the waveform is empty or all gating blocks fall below the `-70` LUFS absolute gate.
    Uses native/vectorized fast paths (`torchaudio.functional.biquad`, `scipy.signal.sosfilt`, or chunked PyAV
    `biquad` filter graphs) with a pure-Python fallback.
    """
    sr = max(1, int(sample_rate))
    kind, data, n_ch, n_samples = _extract_waveform_2d_info(waveform)
    if n_ch == 0 or n_samples == 0:
        return None

    stage1, stage2 = _k_weighting_biquads(sr)
    weights = _bs1770_channel_weights(n_ch)
    block_len = max(1, int(round(0.400 * sr)))
    hop = max(1, int(round(0.100 * sr)))

    # Fast path 1: PyTorch + torchaudio.functional.biquad
    if kind == "torch":
        try:
            import torch
            import torchaudio.functional as TAF

            t64 = data.to(dtype=torch.float64)
            y1 = TAF.biquad(t64, stage1[0], stage1[1], stage1[2], 1.0, stage1[3], stage1[4])
            y2 = TAF.biquad(y1, stage2[0], stage2[1], stage2[2], 1.0, stage2[3], stage2[4])
            w = torch.tensor(weights, dtype=torch.float64).unsqueeze(1)
            weighted_sq = (w * (y2 * y2)).sum(dim=0)
            csum = torch.zeros(n_samples + 1, dtype=torch.float64)
            torch.cumsum(weighted_sq, dim=0, out=csum[1:])
            if n_samples < block_len:
                block_energies = [float((csum[n_samples] / float(n_samples)).item())]
            else:
                starts = torch.arange(0, n_samples - block_len + 1, hop, dtype=torch.long)
                energies = (csum[starts + block_len] - csum[starts]) / float(block_len)
                block_energies = energies.tolist()
            return _gated_lufs_from_block_energies(block_energies)
        except Exception:
            pass

    np = _get_numpy()

    # Fast path 2: SciPy sosfilt (when scipy + numpy are installed)
    if np is not None:
        try:
            from scipy import signal as scipy_signal

            if kind == "torch":
                arr = np.asarray(data.double().numpy(), dtype=np.float64)
            else:
                arr = np.asarray(data, dtype=np.float64)
            sos = np.asarray(
                [
                    [stage1[0], stage1[1], stage1[2], 1.0, stage1[3], stage1[4]],
                    [stage2[0], stage2[1], stage2[2], 1.0, stage2[3], stage2[4]],
                ],
                dtype=np.float64,
            )
            filtered_arr = scipy_signal.sosfilt(sos, arr, axis=-1)
            w = np.asarray(weights, dtype=np.float64)[:, np.newaxis]
            weighted_sq = np.sum(w * (filtered_arr * filtered_arr), axis=0)
            csum = np.empty(n_samples + 1, dtype=np.float64)
            csum[0] = 0.0
            np.cumsum(weighted_sq, out=csum[1:])
            if n_samples < block_len:
                block_energies = [float(csum[n_samples] / float(n_samples))]
            else:
                starts = np.arange(0, n_samples - block_len + 1, hop, dtype=np.int64)
                energies = (csum[starts + block_len] - csum[starts]) / float(block_len)
                block_energies = energies.tolist()
            return _gated_lufs_from_block_energies(block_energies)
        except Exception:
            pass

    # Fast path 3: Chunked PyAV native C biquad filter graph (always available with PyAV)
    filtered_native: list[Any] | None = None
    if n_samples >= 64:
        try:
            filtered_native = [
                _k_weight_channel_pyav_f64(data[c], kind, n_samples, sr, stage1, stage2, np_mod=np)
                for c in range(n_ch)
            ]
        except Exception:
            filtered_native = None

    if filtered_native is not None:
        if np is not None:
            arr = np.stack(filtered_native, axis=0)
            w = np.asarray(weights, dtype=np.float64)[:, np.newaxis]
            weighted_sq = np.sum(w * (arr * arr), axis=0)
            csum = np.empty(n_samples + 1, dtype=np.float64)
            csum[0] = 0.0
            np.cumsum(weighted_sq, out=csum[1:])
            if n_samples < block_len:
                block_energies = [float(csum[n_samples] / float(n_samples))]
            else:
                starts = np.arange(0, n_samples - block_len + 1, hop, dtype=np.int64)
                energies = (csum[starts + block_len] - csum[starts]) / float(block_len)
                block_energies = energies.tolist()
            return _gated_lufs_from_block_energies(block_energies)
        prefix = [0.0] * (n_samples + 1)
        acc = 0.0
        for i in range(n_samples):
            val = 0.0
            for c in range(n_ch):
                wc = weights[c]
                if wc > 0.0:
                    s = filtered_native[c][i]
                    val += wc * s * s
            acc += val
            prefix[i + 1] = acc
        if n_samples < block_len:
            block_energies = [prefix[n_samples] / float(n_samples)]
        else:
            inv_block = 1.0 / float(block_len)
            block_energies = [
                (prefix[start + block_len] - prefix[start]) * inv_block
                for start in range(0, n_samples - block_len + 1, hop)
            ]
        return _gated_lufs_from_block_energies(block_energies)

    # Pure-Python fallback
    channels, _ = _to_channel_lists(waveform)
    filtered: list[list[float]] = []
    for ch in channels:
        y1 = _biquad_filter_1d(ch, *stage1)
        y2 = _biquad_filter_1d(y1, *stage2)
        filtered.append(y2)

    if np is not None:
        arr = np.asarray(filtered, dtype=np.float64)
        w = np.asarray(weights, dtype=np.float64)[:, np.newaxis]
        weighted_sq = np.sum(w * (arr * arr), axis=0)
        csum = np.empty(n_samples + 1, dtype=np.float64)
        csum[0] = 0.0
        np.cumsum(weighted_sq, out=csum[1:])
        if n_samples < block_len:
            block_energies = [float(csum[n_samples] / float(n_samples))]
        else:
            starts = np.arange(0, n_samples - block_len + 1, hop, dtype=np.int64)
            energies = (csum[starts + block_len] - csum[starts]) / float(block_len)
            block_energies = energies.tolist()
    else:
        prefix = [0.0] * (n_samples + 1)
        acc = 0.0
        for i in range(n_samples):
            val = 0.0
            for c in range(n_ch):
                wc = weights[c]
                if wc > 0.0:
                    s = filtered[c][i]
                    val += wc * s * s
            acc += val
            prefix[i + 1] = acc
        if n_samples < block_len:
            block_energies = [prefix[n_samples] / float(n_samples)]
        else:
            inv_block = 1.0 / float(block_len)
            block_energies = [
                (prefix[start + block_len] - prefix[start]) * inv_block
                for start in range(0, n_samples - block_len + 1, hop)
            ]

    return _gated_lufs_from_block_energies(block_energies)


def normalize_audio_loudness(
    waveform: Any,
    sample_rate: int,
    target_lufs: float,
    *,
    preset: str = "custom",
    true_peak_dbtp: float = LOUDNESS_TRUE_PEAK_DBTP,
) -> tuple[Any, dict[str, Any]]:
    """Normalize `waveform` to `target_lufs` (ITU-R BS.1770-4) with 4x oversampled `-1.0` dBTP true-peak limiting.

    Silent or near-silent audio (below the `-70` LUFS gate) is returned untouched with zero gain boost.
    When linear gain keeps the 4x true peak strictly below the ceiling, pure linear scaling is applied
    with zero nonlinear distortion and redundant re-measurement is skipped.
    Returns `(normalized_waveform, report_dict)`.
    """
    sr = max(1, int(sample_rate))
    target = float(target_lufs)
    ceiling_dbtp = min(0.0, float(true_peak_dbtp))
    ceiling_lin = _db_to_linear(ceiling_dbtp)
    input_lufs = measure_integrated_lufs(waveform, sr)
    if input_lufs is None:
        peak_lin = _waveform_peak_linear(waveform)
        peak_db = round(20.0 * math.log10(peak_lin), 2) if peak_lin > 0.0 else None
        tp_lin = measure_true_peak_linear(waveform, sr)
        tp_db = round(20.0 * math.log10(tp_lin), 2) if tp_lin > 0.0 else None
        return waveform, {
            "preset": preset,
            "target_lufs": round(target, 2),
            "input_lufs": None,
            "output_lufs": None,
            "gain_db": 0.0,
            "peak_dbfs": peak_db,
            "true_peak_dbtp": tp_db,
            "true_peak_ceiling_dbtp": round(ceiling_dbtp, 2),
            "peak_limited": False,
            "applied": False,
            "skipped_reason": "below_gate",
        }

    total_gain_db = max(-36.0, min(36.0, target - input_lufs))
    gain_lin = _db_to_linear(total_gain_db)
    input_tp_lin = measure_true_peak_linear(waveform, sr)

    if input_tp_lin * gain_lin <= ceiling_lin:
        # Gain-only fast path: strictly below true-peak ceiling -> exact linear shift, no re-measurement needed.
        normalized = _scale_and_clip_protect(waveform, total_gain_db, clip_protect=False)
        output_lufs = input_lufs + total_gain_db
        output_tp_lin = input_tp_lin * gain_lin
        peak_lin = _waveform_peak_linear(waveform) * gain_lin
        peak_limited = False
    else:
        # True-peak limited path: apply linear gain then 4x oversampled lookahead gain-envelope limiter.
        scaled = _scale_and_clip_protect(waveform, total_gain_db, clip_protect=False)
        normalized, output_tp_lin = _apply_true_peak_limiter(scaled, sr, ceiling_lin)
        output_lufs = measure_integrated_lufs(normalized, sr)
        # If high-crest transient limiting left output LUFS below target, apply at most one bounded
        # make-up pass (<= +6 dB) through the lookahead gain-envelope limiter (never slamming into waveshaping).
        if output_lufs is not None and abs(target - output_lufs) > 0.35:
            err_db = target - output_lufs
            if err_db > 0.0 and output_tp_lin > 0.0 and output_tp_lin < ceiling_lin * 0.995:
                headroom_db = 20.0 * math.log10((ceiling_lin * 0.998) / output_tp_lin)
                if err_db <= headroom_db:
                    normalized = _scale_and_clip_protect(normalized, err_db, clip_protect=False)
                    output_lufs = output_lufs + err_db
                    output_tp_lin = output_tp_lin * _db_to_linear(err_db)
                    total_gain_db = max(-36.0, min(36.0, total_gain_db + err_db))
                    err_db = 0.0
            if abs(err_db) > 0.35:
                step_db = max(-6.0, min(6.0, err_db))
                next_total = max(-36.0, min(36.0, total_gain_db + step_db))
                if abs(next_total - total_gain_db) >= 0.05:
                    total_gain_db = next_total
                    scaled = _scale_and_clip_protect(waveform, total_gain_db, clip_protect=False)
                    normalized, output_tp_lin = _apply_true_peak_limiter(scaled, sr, ceiling_lin)
                    output_lufs = measure_integrated_lufs(normalized, sr)
        peak_lin = _waveform_peak_linear(normalized)
        peak_limited = True

    peak_db = round(20.0 * math.log10(peak_lin), 2) if peak_lin > 0.0 else None
    tp_db = round(20.0 * math.log10(output_tp_lin), 2) if output_tp_lin > 0.0 else None
    report = {
        "preset": preset,
        "target_lufs": round(target, 2),
        "input_lufs": round(input_lufs, 2),
        "output_lufs": round(output_lufs, 2) if output_lufs is not None else None,
        "gain_db": round(total_gain_db, 2),
        "peak_dbfs": peak_db,
        "true_peak_dbtp": tp_db,
        "true_peak_ceiling_dbtp": round(ceiling_dbtp, 2),
        "peak_limited": peak_limited,
        "applied": True,
    }
    return normalized, report


def mix_audio_buses(
    generated: tuple[Any, int] | None,
    soundtrack: tuple[Any, int] | None,
    *,
    mode: str = "replace",
    generated_gain_db: float = 0.0,
    soundtrack_gain_db: float = 0.0,
    clip_protect: bool = True,
    loudness_target_lufs: float | None = None,
    loudness_preset: str = "off",
    loudness_report: dict[str, Any] | None = None,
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
        loudness_target_lufs: Optional ITU-R BS.1770-4 integrated LUFS target (e.g. -14, -16, -24).
        loudness_preset: Optional preset name recorded in `loudness_report`.
        loudness_report: Optional dict populated in-place with measured input/output LUFS metadata.
    """
    if mode not in AUDIO_ROUTING_MODES:
        raise ValueError(f"Unknown audio_routing mode {mode!r}; choose one of {', '.join(AUDIO_ROUTING_MODES)}.")

    def _finalize(result: tuple[Any, int] | None) -> tuple[Any, int] | None:
        if result is None or loudness_target_lufs is None:
            return result
        sr = int(result[1])
        norm_wave, rep = normalize_audio_loudness(
            result[0],
            sr,
            float(loudness_target_lufs),
            preset=loudness_preset if loudness_preset and loudness_preset != "off" else "custom",
        )
        if not rep.get("applied") and clip_protect:
            peak_before = _waveform_peak_linear(norm_wave)
            norm_wave = _scale_and_clip_protect(norm_wave, 0.0, clip_protect=True)
            peak_after = _waveform_peak_linear(norm_wave)
            tp_after = measure_true_peak_linear(norm_wave, sr)
            rep["peak_dbfs"] = round(20.0 * math.log10(peak_after), 2) if peak_after > 0.0 else None
            rep["true_peak_dbtp"] = round(20.0 * math.log10(tp_after), 2) if tp_after > 0.0 else None
            rep["peak_limited"] = bool(peak_after < peak_before - 1e-6)
        if isinstance(loudness_report, dict):
            loudness_report.clear()
            loudness_report.update(rep)
        return norm_wave, sr

    effective_clip_protect = clip_protect and loudness_target_lufs is None

    if mode == "generated_only":
        if generated is None:
            return None
        if generated_gain_db == 0.0 and not effective_clip_protect:
            return _finalize(generated)
        return _finalize((_scale_and_clip_protect(generated[0], generated_gain_db, clip_protect=effective_clip_protect), int(generated[1])))

    if mode == "replace":
        if soundtrack is not None:
            if soundtrack_gain_db == 0.0 and not effective_clip_protect:
                return _finalize(soundtrack)
            return _finalize((_scale_and_clip_protect(soundtrack[0], soundtrack_gain_db, clip_protect=effective_clip_protect), int(soundtrack[1])))
        if generated is None:
            return None
        if generated_gain_db == 0.0 and not effective_clip_protect:
            return _finalize(generated)
        return _finalize((_scale_and_clip_protect(generated[0], generated_gain_db, clip_protect=effective_clip_protect), int(generated[1])))

    # mode == "mix"
    if generated is None and soundtrack is None:
        return None
    if generated is None:
        return mix_audio_buses(
            None,
            soundtrack,
            mode="replace",
            soundtrack_gain_db=soundtrack_gain_db,
            clip_protect=clip_protect,
            loudness_target_lufs=loudness_target_lufs,
            loudness_preset=loudness_preset,
            loudness_report=loudness_report,
        )
    if soundtrack is None:
        return mix_audio_buses(
            generated,
            None,
            mode="generated_only",
            generated_gain_db=generated_gain_db,
            clip_protect=clip_protect,
            loudness_target_lufs=loudness_target_lufs,
            loudness_preset=loudness_preset,
            loudness_report=loudness_report,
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
        if g.ndim == 3 and g.shape[0] == 1:
            g = g.squeeze(0)
        if s.ndim == 3 and s.shape[0] == 1:
            s = s.squeeze(0)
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
        if effective_clip_protect:
            mixed = _apply_clip_protection_tensor(mixed)
        return _finalize((mixed, target_sr))

    # Fast NumPy path when NumPy is available and arrays were supplied
    if _is_numpy_array(gen_wave) and _is_numpy_array(st_wave):
        np = _get_numpy()
        g = np.asarray(gen_wave, dtype=np.float32)
        s = np.asarray(st_wave, dtype=np.float32)
        if g.ndim == 3 and g.shape[0] == 1:
            g = g[0]
        if s.ndim == 3 and s.shape[0] == 1:
            s = s[0]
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
        if effective_clip_protect:
            mixed = _apply_clip_protection_numpy(mixed)
        return _finalize((mixed, target_sr))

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
    if effective_clip_protect:
        mixed_ch = _apply_clip_protection(mixed_ch)
    return _finalize((_from_channel_lists(mixed_ch, as_torch=(was_torch_g or was_torch_s)), target_sr))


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
