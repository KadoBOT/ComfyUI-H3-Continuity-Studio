"""Leaf ComfyUI audio/picture file path and reader helpers."""

from __future__ import annotations

import os

from .timeline_core import primitives as rules


def audio_file_path(file):
    import folder_paths

    rules.audio_file(file)
    root = folder_paths.get_directory_by_type(file["type"])
    path = os.path.realpath(os.path.join(root, file.get("subfolder", ""), file["filename"]))
    if not folder_paths.is_within_directory(os.path.realpath(root), path):
        raise ValueError("H3 Timeline: audio must stay inside its ComfyUI folder")
    if not os.path.isfile(path):
        raise ValueError(f"H3 Timeline: audio file is missing: {file['filename']}")
    return path


def read_audio(file):
    import av
    from comfy_extras.nodes_audio import load as load_audio

    try:
        waveform, sample_rate = load_audio(audio_file_path(file))
    except (av.error.FFmpegError, ValueError, OSError) as error:
        raise ValueError(f"H3 Timeline: could not read audio: {error}") from None
    return {"waveform": waveform.unsqueeze(0), "sample_rate": sample_rate}


def picture_file_path(file):
    """The file's path inside its ComfyUI folder, or None when the file is missing."""
    import folder_paths

    rules.picture_file(file)
    root = os.path.realpath(folder_paths.get_directory_by_type(file["type"]))
    found = os.path.realpath(os.path.join(root, file.get("subfolder", ""), file["filename"]))
    if not folder_paths.is_within_directory(root, found):
        raise ValueError("H3 Timeline: a Studio picture must stay inside its ComfyUI folder")
    return found if os.path.isfile(found) else None
