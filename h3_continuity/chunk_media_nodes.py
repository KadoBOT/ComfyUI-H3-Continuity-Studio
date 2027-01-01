"""Internal media loader node supplying exact sub-clip frames and aligned audio to Generate Text."""

import hashlib
import json
import os
from pathlib import PurePosixPath, PureWindowsPath

import av
import folder_paths
import numpy as np
import torch
from comfy_api.latest import io
from safetensors import safe_open

from . import media, nodes as continuity, store, timing, validation, visual_boxes

DEFAULT_AUDIO_SAMPLE_RATE = 32000
_UNSET = object()


def validate_relative_media_path(rel_path: str, *, label: str = "file") -> str:
    """Validate that `rel_path` is a clean relative path without traversal, drive letters, or absolute roots."""
    if not isinstance(rel_path, str):
        raise ValueError(f"H3 Chunk Media Source: {label} must be a string.")
    if not rel_path or not rel_path.strip():
        raise ValueError(f"H3 Chunk Media Source: {label} is required.")
    if rel_path != rel_path.strip():
        raise ValueError(f"H3 Chunk Media Source: {label} must not have leading or trailing whitespace.")
    cleaned = rel_path
    if "\x00" in cleaned:
        raise ValueError(f"H3 Chunk Media Source: {label} contains invalid null characters.")
    if (
        cleaned.startswith(("/", "\\"))
        or os.path.isabs(cleaned)
        or PurePosixPath(cleaned).is_absolute()
        or PureWindowsPath(cleaned).is_absolute()
        or bool(PureWindowsPath(cleaned).drive)
    ):
        raise ValueError(f"H3 Chunk Media Source: {label} must be a relative path inside the sequence folder.")
    parts = cleaned.replace("\\", "/").split("/")
    if any(
        part in ("", ".", "..")
        or part.strip(" .") == ""
        or part != part.rstrip(" .")
        or ":" in part
        for part in parts
    ):
        raise ValueError(f"H3 Chunk Media Source: {label} contains invalid path traversal segments.")
    return "/".join(parts)


def resolve_sequence_media_path(sequence: str, rel_path: str, *, label: str = "file") -> str:
    """Resolve `rel_path` strictly inside the validated sequence folder and require an existing file."""
    seq_name = store.validate_name(str(sequence or ""))
    seq_root = os.path.realpath(continuity.sequences_root())
    seq_folder = os.path.realpath(store.sequence_dir(seq_root, seq_name))
    if not folder_paths.is_within_directory(seq_root, seq_folder):
        raise ValueError("H3 Chunk Media Source: sequence folder escapes sequences root.")
    clean_rel = validate_relative_media_path(rel_path, label=label)
    candidate = os.path.realpath(os.path.join(seq_folder, *clean_rel.split("/")))
    if not folder_paths.is_within_directory(seq_folder, candidate):
        raise ValueError(f"H3 Chunk Media Source: {label} escapes the sequence folder.")
    if not os.path.isfile(candidate):
        raise ValueError(f"H3 Chunk Media Source: {label} not found: {clean_rel}")
    return candidate


def _safetensors_audio_meta(seq_folder: str, audio_path: str, stem: str) -> tuple[int, int]:
    """Read (sample_rate, context_frames) from safetensors `h3c` metadata, falling back to manifest.json and defaults."""
    sample_rate = None
    context_frames = None
    try:
        with safe_open(audio_path, framework="pt") as handle:
            meta = handle.metadata() or {}
            if "h3c" in meta:
                entry = json.loads(meta["h3c"])
                if isinstance(entry, dict):
                    raw_sr = entry.get("audio_sample_rate")
                    if isinstance(raw_sr, (int, float)) and not isinstance(raw_sr, bool) and int(raw_sr) > 0:
                        sample_rate = int(raw_sr)
                    raw_ctx = entry.get("context_frames")
                    if isinstance(raw_ctx, int) and not isinstance(raw_ctx, bool) and raw_ctx >= 0:
                        context_frames = raw_ctx
    except (OSError, ValueError, TypeError):
        pass

    if sample_rate is None or context_frames is None:
        try:
            manifest = store.load_manifest(seq_folder)
            for bucket in ("segments", "patches", "layers", "bridges"):
                for entry in manifest.get(bucket) or ():
                    if isinstance(entry, dict) and entry.get("stem") == stem:
                        if sample_rate is None:
                            raw_sr = entry.get("audio_sample_rate")
                            if isinstance(raw_sr, (int, float)) and not isinstance(raw_sr, bool) and int(raw_sr) > 0:
                                sample_rate = int(raw_sr)
                        if context_frames is None:
                            raw_ctx = entry.get("context_frames")
                            if isinstance(raw_ctx, int) and not isinstance(raw_ctx, bool) and raw_ctx >= 0:
                                context_frames = raw_ctx
                        break
        except (OSError, ValueError, TypeError):
            pass

    return (
        sample_rate if sample_rate is not None else DEFAULT_AUDIO_SAMPLE_RATE,
        context_frames if context_frames is not None else 0,
    )


def _decode_container_audio(audio_path: str) -> tuple[torch.Tensor | None, int]:
    """Decode an audio/video container's first audio stream into float32 [C, L] using pure PyAV."""
    try:
        with av.open(audio_path) as container:
            if not container.streams.audio:
                return None, DEFAULT_AUDIO_SAMPLE_RATE
            stream = container.streams.audio[0]
            rate = int(stream.rate or DEFAULT_AUDIO_SAMPLE_RATE)
            resampler = av.AudioResampler(format="fltp", rate=rate)
            chunks = []
            for frame in container.decode(stream):
                for out_frame in resampler.resample(frame):
                    arr = out_frame.to_ndarray()
                    if arr.ndim == 1:
                        arr = arr[np.newaxis, :]
                    chunks.append(arr.astype(np.float32, copy=False))
            for out_frame in resampler.resample(None):
                arr = out_frame.to_ndarray()
                if arr.ndim == 1:
                    arr = arr[np.newaxis, :]
                chunks.append(arr.astype(np.float32, copy=False))
            if not chunks:
                return None, rate
            merged = np.concatenate(chunks, axis=1)
            return torch.from_numpy(np.ascontiguousarray(merged)).float(), rate
    except (OSError, ValueError, av.error.FFmpegError) as exc:
        raise ValueError(
            f"H3 Chunk Media Source: failed to decode audio from {os.path.basename(audio_path)}: {exc}"
        ) from exc


def _normalize_waveform_2d(wave: torch.Tensor) -> torch.Tensor:
    wave = wave.detach().float().cpu()
    if wave.ndim == 1:
        return wave.unsqueeze(0)
    if wave.ndim == 3:
        return wave[0]
    if wave.ndim == 2:
        return wave
    raise ValueError(f"H3 Chunk Media Source: unsupported waveform shape {tuple(wave.shape)}")


def _parse_annotations_json(annotations_json, *, min_frame: int = 0, max_frame: int | None = None) -> list[dict]:
    if annotations_json is None:
        return []
    if not isinstance(annotations_json, str):
        raise ValueError("H3 Chunk Media Source: annotations_json must be a string.")
    cleaned = annotations_json.strip()
    if not cleaned:
        return []
    try:
        parsed = json.loads(cleaned)
    except ValueError as exc:
        raise ValueError(f"H3 Chunk Media Source: annotations_json is not valid JSON: {exc}") from None
    return visual_boxes.validate_visual_boxes(
        parsed,
        min_frame=min_frame,
        max_frame=max_frame,
        label="annotations_json",
    )


class H3C_ChunkMediaSource(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_ChunkMediaSource",
            display_name="H3 Chunk Media Source",
            category=continuity.CATEGORY,
            inputs=[
                io.String.Input("sequence", default=""),
                io.String.Input("video_file", default=""),
                io.Int.Input("start_frame", default=0, min=0),
                io.Int.Input("end_frame", default=24, min=1),
                io.String.Input("audio_file", default="", optional=True),
                io.Int.Input("fps", default=timing.FPS, min=1, max=240, optional=True),
                io.Float.Input("max_audio_seconds", default=0.0, min=0.0, optional=True),
                io.String.Input("annotations_json", default="", optional=True),
            ],
            outputs=[
                io.Image.Output(display_name="images"),
                io.Audio.Output(display_name="audio"),
            ],
        )

    @classmethod
    def fingerprint_inputs(
        cls,
        sequence=None,
        video_file=None,
        start_frame=None,
        end_frame=None,
        audio_file=_UNSET,
        fps=None,
        max_audio_seconds=None,
        annotations_json=_UNSET,
        **kwargs,
    ):
        if sequence is None or video_file is None or audio_file is None or annotations_json is None:
            return float("nan")
        try:
            video_path = resolve_sequence_media_path(sequence, video_file, label="video_file")
            video_stat = os.stat(video_path)
            video_stamp = (video_stat.st_mtime_ns, video_stat.st_size)
            audio_stamp = None
            raw_audio = "" if audio_file is _UNSET else str(audio_file)
            if raw_audio.strip():
                audio_path = resolve_sequence_media_path(sequence, raw_audio, label="audio_file")
                audio_stat = os.stat(audio_path)
                audio_stamp = (audio_stat.st_mtime_ns, audio_stat.st_size)
            annotations_digest = ""
            if annotations_json is not _UNSET:
                min_f = start_frame if type(start_frame) is int and start_frame >= 0 else 0
                max_f = end_frame if type(end_frame) is int and end_frame > min_f else None
                boxes = _parse_annotations_json(annotations_json, min_frame=min_f, max_frame=max_f)
                if boxes:
                    canonical = json.dumps(boxes, sort_keys=True, separators=(",", ":"))
                    annotations_digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        except (OSError, ValueError, TypeError):
            return float("nan")
        return (video_stamp, audio_stamp, annotations_digest)

    @classmethod
    def validate_inputs(
        cls,
        sequence=None,
        video_file=None,
        start_frame=None,
        end_frame=None,
        audio_file=None,
        fps=None,
        max_audio_seconds=None,
        annotations_json=None,
        **kwargs,
    ):
        checks = [
            validation.validate_frame_range(start_frame, end_frame, node="H3 Chunk Media Source"),
            validation.validate_int_range(fps, label="fps", min_value=1, max_value=240, node="H3 Chunk Media Source"),
            validation.validate_float_range(
                max_audio_seconds, label="max_audio_seconds", min_value=0.0, node="H3 Chunk Media Source"
            ),
        ]
        if sequence is not None:
            if not isinstance(sequence, str):
                checks.append("H3 Chunk Media Source: sequence must be a string.")
            else:
                checks.append(validation.validate_callable(store.validate_name, sequence))
        if video_file is not None:
            checks.append(validation.validate_callable(validate_relative_media_path, video_file, label="video_file"))
            if isinstance(sequence, str) and validation.validate_callable(store.validate_name, sequence) is None:
                checks.append(
                    validation.validate_callable(resolve_sequence_media_path, sequence, video_file, label="video_file")
                )
        if audio_file is not None:
            if not isinstance(audio_file, str):
                checks.append("H3 Chunk Media Source: audio_file must be a string.")
            elif audio_file.strip():
                checks.append(validation.validate_callable(validate_relative_media_path, audio_file, label="audio_file"))
                if isinstance(sequence, str) and validation.validate_callable(store.validate_name, sequence) is None:
                    checks.append(
                        validation.validate_callable(
                            resolve_sequence_media_path, sequence, audio_file, label="audio_file"
                        )
                    )
        if annotations_json is not None:
            min_f = start_frame if type(start_frame) is int and start_frame >= 0 else 0
            max_f = end_frame if type(end_frame) is int and end_frame > min_f else None
            checks.append(
                validation.validate_callable(
                    _parse_annotations_json, annotations_json, min_frame=min_f, max_frame=max_f
                )
            )
        return validation.first_error(*checks)

    @classmethod
    def execute(
        cls,
        sequence,
        video_file,
        start_frame,
        end_frame,
        audio_file="",
        fps=timing.FPS,
        max_audio_seconds=0.0,
        annotations_json="",
    ) -> io.NodeOutput:
        if isinstance(start_frame, bool) or isinstance(end_frame, bool) or isinstance(fps, bool):
            raise ValueError("H3 Chunk Media Source: start_frame, end_frame, and fps must be integers.")
        start = int(start_frame)
        end = int(end_frame)
        rate = int(fps or timing.FPS)
        if start < 0 or end <= start:
            raise ValueError(f"H3 Chunk Media Source: invalid frame range [{start}, {end}).")
        if rate <= 0:
            raise ValueError(f"H3 Chunk Media Source: invalid fps {rate}.")
        max_sec = float(max_audio_seconds or 0.0)
        if max_sec < 0.0:
            raise ValueError(f"H3 Chunk Media Source: max_audio_seconds must be >= 0 (got {max_sec}).")
        boxes = _parse_annotations_json(annotations_json, min_frame=start, max_frame=end)

        seq_name = store.validate_name(str(sequence or ""))
        seq_folder = os.path.realpath(store.sequence_dir(continuity.sequences_root(), seq_name))
        video_path = resolve_sequence_media_path(seq_name, video_file, label="video_file")

        if rate == timing.FPS:
            indices = list(range(start, end))
        else:
            indices = [round(frame_idx * rate / timing.FPS) for frame_idx in range(start, end)]
        found = media.read_frames(video_path, indices)
        if boxes:
            from PIL import Image

            annotated_frames = []
            for offset, video_idx in enumerate(indices):
                timeline_frame = start + offset
                raw_arr = found[video_idx]
                if any(visual_boxes.evaluate_box_at_frame(box, timeline_frame)["visible"] for box in boxes):
                    pil_img = visual_boxes.render_boxes_on_pil_image(
                        Image.fromarray(raw_arr, mode="RGB"), boxes, timeline_frame
                    )
                    annotated_frames.append(np.asarray(pil_img.convert("RGB"), dtype=np.uint8))
                else:
                    annotated_frames.append(raw_arr)
            stacked = np.stack(annotated_frames, axis=0)
        else:
            stacked = np.stack([found[i] for i in indices], axis=0)
        images_tensor = torch.from_numpy(stacked.astype(np.float32) / 255.0).clamp(0.0, 1.0).contiguous()

        wave = None
        sample_rate = DEFAULT_AUDIO_SAMPLE_RATE
        context_frames = 0
        raw_audio = "" if audio_file is None else str(audio_file)
        if raw_audio.strip():
            audio_path = resolve_sequence_media_path(seq_name, raw_audio, label="audio_file")
            if audio_path.lower().endswith(".safetensors"):
                audio_folder = os.path.dirname(audio_path)
                stem = os.path.splitext(os.path.basename(audio_path))[0]
                wave = store.load_waveform(audio_folder, {"stem": stem})
                sample_rate, context_frames = _safetensors_audio_meta(seq_folder, audio_path, stem)
            else:
                wave, sample_rate = _decode_container_audio(audio_path)
                context_frames = 0

        if wave is not None:
            wave_2d = _normalize_waveform_2d(wave)
            s0 = timing.sample_at_frame(context_frames + start, sample_rate)
            s1 = timing.sample_at_frame(context_frames + end, sample_rate)
            target_len = max(1, s1 - s0)
            if max_sec > 0.0:
                target_len = min(target_len, max(1, int(round(max_sec * sample_rate))))
                s1 = s0 + target_len
            if s0 < wave_2d.shape[1]:
                piece = wave_2d[:, s0:s1]
            else:
                piece = wave_2d.new_zeros((wave_2d.shape[0], 0))
            if piece.shape[1] < target_len:
                piece = torch.nn.functional.pad(piece, (0, target_len - piece.shape[1]))
            waveform_3d = piece.unsqueeze(0).contiguous()
        else:
            sample_rate = DEFAULT_AUDIO_SAMPLE_RATE
            target_len = max(1, timing.sample_at_frame(end, sample_rate) - timing.sample_at_frame(start, sample_rate))
            if max_sec > 0.0:
                target_len = min(target_len, max(1, int(round(max_sec * sample_rate))))
            waveform_3d = torch.zeros((1, 2, target_len), dtype=torch.float32)

        return io.NodeOutput(images_tensor, {"waveform": waveform_3d, "sample_rate": int(sample_rate)})
