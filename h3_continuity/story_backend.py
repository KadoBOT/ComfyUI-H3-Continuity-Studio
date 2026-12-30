"""Unified dual AI backend: wired ComfyUI text_generator node + single OpenAI-compatible HTTP endpoint."""

import asyncio
import base64
import copy
import hashlib
import io as stdlib_io
import json
import os
import re
import secrets
import threading
from pathlib import Path
from typing import Literal

import folder_paths
from PIL import Image

from . import chunk_media_nodes, llm, media, project_store, store, story_inputs, story_keys, story_vram, studio_db, studio_pictures, timeline as rules, timing, visual_boxes, vram_fit

AI_SETTINGS_FILE = "_ai_settings.json"
AI_SETTINGS_KEY = "ai_settings"
DEFAULT_MAX_LENGTH = 512
MAX_TEXTGEN_IMAGES = 50
ALLOWED_BACKENDS = ("auto", "comfy_node", "http")
ALLOWED_CHUNK_MEDIA_MODES = ("auto", "video_audio", "video", "keyframes")
GEMMA4_MAX_AUDIO_SECONDS = 30.0
DEFAULT_CHUNK_KEYFRAMES = 6
MAX_CHUNK_KEYFRAMES = 8
CLIP_LOADER_INPUT_KEYS = ("clip_name", "clip_name1", "clip_name2", "clip_name3", "clip_name4")
_CLIP_LINK_KEYS = ("clip", "clip1", "clip2", "clip_a", "clip_b")
_QWEN3_VL_RE = re.compile(r"qwen[-_]?3[-_]?vl", re.IGNORECASE)
_QWEN35_RE = re.compile(r"qwen[-_]?3(?:\.[58](?![0-9])|[58](?![0-9b]))", re.IGNORECASE)
_GEMMA4_RE = re.compile(r"gemma[-_]?4(?![0-9])", re.IGNORECASE)
_GEMMA4_31B_RE = re.compile(r"(?:^|[^0-9])31b(?:$|[^a-z0-9])", re.IGNORECASE)
_DATA_VIDEO_MP4_URL_RE = re.compile(
    r"\Adata:video/mp4;base64,[A-Za-z0-9+/]+={0,2}\Z",
    re.IGNORECASE,
)
SYSTEM_PROMPT_CLASSES = frozenset({
    "TextGenerateV2",
    "TextGenerate",
    "GeminiNode",
    "GeminiNodeV2",
    "AnthropicNode",
    "ClaudeNode",
})
TEXTGEN_AUTOGROW_IMAGE_CLASSES = frozenset({"TextGenerateV2"})
TEXTGEN_SINGLE_IMAGE_CLASSES = frozenset({"TextGenerate"})
PROMPT_INPUT_CANDIDATES = ("prompt", "text", "user_prompt")
UNREADABLE_IMAGE = "Story AI couldn't read the picture for {label}, so the model didn't see it."


def _settings_path() -> str:
    return os.path.join(project_store.projects_root(), AI_SETTINGS_FILE)


def _default_settings() -> dict:
    return {
        "base_url": "",
        "model": "",
        "pictures": True,
        "thinking": "off",
        "preferred_backend": "auto",
        "chunk_media_mode": "auto",
    }


def _normalize_thinking(value) -> str:
    if value is None or value == "":
        return "off"
    if isinstance(value, bool):
        return "on" if value else "off"
    if not isinstance(value, str):
        raise ValueError("AI thinking setting must be a string or boolean.")
    cleaned = value.strip().lower()
    if not cleaned:
        return "off"
    if cleaned not in llm.EFFORTS:
        raise ValueError(f"Unknown AI thinking level: {value!r}")
    return cleaned


def _normalize_settings(data: dict, base: dict | None = None) -> dict:
    if not isinstance(data, dict):
        raise ValueError("AI settings must be a JSON object.")
    merged = copy.deepcopy(base if base is not None else _default_settings())

    if "base_url" in data:
        raw_url = data["base_url"]
        if raw_url is None:
            merged["base_url"] = ""
        elif isinstance(raw_url, str):
            cleaned_url = raw_url.strip()
            if cleaned_url:
                story_keys.validate_outbound_url(cleaned_url)
            merged["base_url"] = cleaned_url
        else:
            raise ValueError("AI base_url must be a string.")

    if "model" in data:
        raw_model = data["model"]
        if raw_model is None:
            merged["model"] = ""
        elif isinstance(raw_model, str):
            merged["model"] = raw_model.strip()
        else:
            raise ValueError("AI model must be a string.")

    if "pictures" in data:
        if not isinstance(data["pictures"], bool):
            raise ValueError("AI pictures setting must be a boolean.")
        merged["pictures"] = data["pictures"]

    if "thinking" in data:
        merged["thinking"] = _normalize_thinking(data["thinking"])

    if "preferred_backend" in data:
        raw_pref = data["preferred_backend"]
        if raw_pref is None or raw_pref == "":
            merged["preferred_backend"] = "auto"
        elif isinstance(raw_pref, str) and raw_pref.strip().lower() in ALLOWED_BACKENDS:
            merged["preferred_backend"] = raw_pref.strip().lower()
        else:
            raise ValueError(f"AI preferred_backend must be one of {', '.join(ALLOWED_BACKENDS)}.")

    if "chunk_media_mode" in data:
        raw_cmm = data["chunk_media_mode"]
        if raw_cmm is None or raw_cmm == "":
            merged["chunk_media_mode"] = "auto"
        elif isinstance(raw_cmm, str) and raw_cmm.strip().lower() in ALLOWED_CHUNK_MEDIA_MODES:
            merged["chunk_media_mode"] = raw_cmm.strip().lower()
        else:
            raise ValueError(f"AI chunk_media_mode must be one of {', '.join(ALLOWED_CHUNK_MEDIA_MODES)}.")

    return {
        "base_url": merged["base_url"],
        "model": merged["model"],
        "pictures": bool(merged["pictures"]),
        "thinking": merged["thinking"],
        "preferred_backend": merged["preferred_backend"],
        "chunk_media_mode": merged["chunk_media_mode"],
    }


def load_ai_settings() -> dict:
    """Load persisted Studio AI settings from studio.sqlite3 (auto-migrating legacy _ai_settings.json)."""
    with project_store.LOCK:
        try:
            stored = studio_db.setting_get(AI_SETTINGS_KEY)
            if stored is None:
                legacy = project_store.read_json(_settings_path())
                if isinstance(legacy, dict):
                    normalized = _normalize_settings(legacy)
                    studio_db.setting_set(AI_SETTINGS_KEY, normalized)
                    return normalized
                return _default_settings()
            if not isinstance(stored, dict):
                return _default_settings()
            return _normalize_settings(stored)
        except (OSError, ValueError):
            return _default_settings()


def save_ai_settings(data: dict) -> dict:
    """Validate and atomically persist Studio AI settings in studio.sqlite3 (API keys stay in story_keys.py)."""
    if not isinstance(data, dict):
        raise ValueError("AI settings must be a JSON object.")
    with project_store.LOCK:
        current = load_ai_settings()
        updated = _normalize_settings(data, base=current)
        studio_db.setting_set(AI_SETTINGS_KEY, updated)
        return updated


def _is_link(value) -> bool:
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    )


def _schema_input_names(class_type: str) -> set[str] | None:
    """Best-effort ComfyUI node input names from NODE_CLASS_MAPPINGS (V3 schema or V1 INPUT_TYPES)."""
    if not class_type:
        return None
    try:
        import nodes as comfy_nodes
    except ImportError:
        return None
    cls = getattr(comfy_nodes, "NODE_CLASS_MAPPINGS", {}).get(class_type)
    if cls is None:
        return None
    try:
        define_schema = getattr(cls, "define_schema", None)
        if callable(define_schema):
            schema = define_schema()
            names = set()
            for inp in getattr(schema, "inputs", ()) or ():
                inp_id = getattr(inp, "id", None)
                if inp_id:
                    names.add(str(inp_id))
            return names
        input_types = getattr(cls, "INPUT_TYPES", None)
        if callable(input_types):
            spec = input_types() or {}
            names = set()
            for section in ("required", "optional"):
                section_dict = spec.get(section)
                if isinstance(section_dict, dict):
                    names.update(str(k) for k in section_dict)
            return names
    except Exception:
        return None
    return None


def _find_timeline_node(snapshot: dict, timeline_id: str | None) -> dict | None:
    if not isinstance(snapshot, dict):
        return None
    if timeline_id is not None and str(timeline_id).strip():
        node = snapshot.get(str(timeline_id))
        return node if isinstance(node, dict) else None
    matches = [
        node for node in snapshot.values()
        if isinstance(node, dict) and node.get("class_type") == "H3C_Timeline"
    ]
    return matches[0] if len(matches) == 1 else None


def detect_text_generator(snapshot: dict | None, timeline_id: str | None) -> dict | None:
    """Resolve H3C_Timeline.text_generator raw link to node capability metadata, or None if unwired."""
    tl_node = _find_timeline_node(snapshot, timeline_id)
    if not isinstance(tl_node, dict):
        return None
    link = (tl_node.get("inputs") or {}).get("text_generator")
    if not _is_link(link):
        return None
    node_id = str(link[0])
    output_slot = int(link[1])
    target = snapshot.get(node_id)
    if not isinstance(target, dict):
        return None

    class_type = str(target.get("class_type") or "")
    target_inputs = target.get("inputs") if isinstance(target.get("inputs"), dict) else {}
    schema_inputs = _schema_input_names(class_type)

    if schema_inputs is not None:
        supports_system_prompt = "system_prompt" in schema_inputs
    else:
        supports_system_prompt = class_type in SYSTEM_PROMPT_CLASSES or "system_prompt" in target_inputs

    supports_images = class_type in TEXTGEN_AUTOGROW_IMAGE_CLASSES or class_type in TEXTGEN_SINGLE_IMAGE_CLASSES

    raw_max = target_inputs.get("max_length")
    if isinstance(raw_max, int) and not isinstance(raw_max, bool):
        max_length = raw_max
    elif class_type in ("TextGenerateV2", "TextGenerate"):
        max_length = DEFAULT_MAX_LENGTH
    else:
        max_length = None

    return {
        "node_id": node_id,
        "output_slot": output_slot,
        "class_type": class_type,
        "supports_system_prompt": supports_system_prompt,
        "supports_images": supports_images,
        "max_length": max_length,
    }


def resolve_backend(snapshot, timeline_id, settings) -> Literal["comfy_node", "http"]:
    """Auto-select 'comfy_node' when wired unless preferred_backend=='http' and HTTP base_url/model are set."""
    effective = settings if isinstance(settings, dict) else load_ai_settings()
    wired = detect_text_generator(snapshot, timeline_id) is not None
    http_configured = bool(
        str(effective.get("base_url") or "").strip()
        and str(effective.get("model") or "").strip()
    )
    preferred = str(effective.get("preferred_backend") or "auto").strip().lower()
    if wired:
        if preferred == "http" and http_configured:
            return "http"
        return "comfy_node"
    return "http"


def _classify_clip_name(clip_name: str) -> tuple[str, str]:
    """Classify a normalized CLIP filename into `(family, auto_mode)`.

    Review Focus #4: Qwen3-VL, Gemma 4 31B, and unknown CLIPs MUST route to `"keyframes"` in `"auto"`
    so ComfyUI never silently drops `videos`/`audios` inputs.
    """
    raw = str(clip_name or "").strip()
    if not raw:
        return "unknown", "keyframes"
    base = raw.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if _QWEN3_VL_RE.search(base):
        return "qwen3vl", "keyframes"
    if _QWEN35_RE.search(base):
        return "qwen35", "video"
    if _GEMMA4_RE.search(base):
        if _GEMMA4_31B_RE.search(base):
            return "gemma4_31b", "keyframes"
        return "gemma4", "video_audio"
    return "unknown", "keyframes"


def _resolve_linked_string(snapshot: dict, link, *, _depth: int = 0) -> str:
    if _depth > 8 or not isinstance(snapshot, dict) or not _is_link(link):
        return ""
    node = snapshot.get(str(link[0]))
    if not isinstance(node, dict):
        return ""
    inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
    for key in ("value", "string", "text"):
        val = inputs.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if _is_link(val):
            resolved = _resolve_linked_string(snapshot, val, _depth=_depth + 1)
            if resolved:
                return resolved
    return ""


def _collect_upstream_clip_names(snapshot: dict | None, node_id: str | int | None) -> list[str]:
    """Walk upstream `clip` links from `node_id` to find CLIPLoader/DualCLIPLoader `clip_name*` values."""
    if not isinstance(snapshot, dict) or node_id is None:
        return []
    start_id = str(node_id)
    start_node = snapshot.get(start_id)
    if not isinstance(start_node, dict):
        return []
    start_inputs = start_node.get("inputs") if isinstance(start_node.get("inputs"), dict) else {}

    if any(k in start_inputs for k in CLIP_LOADER_INPUT_KEYS):
        queue = [start_id]
    elif _is_link(start_inputs.get("clip")):
        queue = [str(start_inputs["clip"][0])]
    else:
        return []

    visited = set()
    names = []
    while queue:
        nid = queue.pop(0)
        if nid in visited:
            continue
        visited.add(nid)
        node = snapshot.get(nid)
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
        found_here = False
        for key in CLIP_LOADER_INPUT_KEYS:
            if key not in inputs:
                continue
            val = inputs[key]
            if isinstance(val, str) and val.strip():
                names.append(val.strip())
                found_here = True
            elif _is_link(val):
                resolved = _resolve_linked_string(snapshot, val)
                if resolved:
                    names.append(resolved)
                    found_here = True
        if found_here:
            continue
        clip_links = [str(inputs[k][0]) for k in _CLIP_LINK_KEYS if _is_link(inputs.get(k))]
        if clip_links:
            queue.extend(clip_links)
        else:
            for val in inputs.values():
                if _is_link(val):
                    queue.append(str(val[0]))
    return names


def detect_clip_family(snapshot: dict | None, node_id: str | int | None) -> dict:
    """Detect upstream generative CLIP family for `node_id` and its safe Auto chunk-media route."""
    names = _collect_upstream_clip_names(snapshot, node_id)
    if not names:
        return {"family": "unknown", "clip_name": "", "auto_mode": "keyframes"}
    for name in names:
        family, auto_mode = _classify_clip_name(name)
        if family != "unknown":
            return {"family": family, "clip_name": name, "auto_mode": auto_mode}
    return {"family": "unknown", "clip_name": names[0], "auto_mode": "keyframes"}


def _normalize_chunk_media_mode(requested_mode) -> str:
    if requested_mode is None or requested_mode == "":
        return "auto"
    if not isinstance(requested_mode, str):
        raise ValueError(f"chunk_media_mode must be one of {', '.join(ALLOWED_CHUNK_MEDIA_MODES)}.")
    cleaned = requested_mode.strip().lower()
    if cleaned not in ALLOWED_CHUNK_MEDIA_MODES:
        raise ValueError(f"chunk_media_mode must be one of {', '.join(ALLOWED_CHUNK_MEDIA_MODES)}.")
    return cleaned


def resolve_chunk_media_mode(
    snapshot: dict | None,
    timeline_id: str | None,
    requested_mode: str | None = "auto",
) -> dict:
    """Resolve effective chunk media routing (`video`, `video_audio`, `keyframes`, or `none`) with human-readable reason."""
    req = _normalize_chunk_media_mode(requested_mode)
    info = detect_text_generator(snapshot, timeline_id) if isinstance(snapshot, dict) else None
    if info is None:
        reason = (
            "HTTP vision backend · sending keyframes"
            if req == "auto"
            else f"HTTP vision backend · sending keyframes (requested {req})"
        )
        return {"mode": "keyframes", "reason": reason, "clip_name": ""}

    class_type = info["class_type"]
    supports_video_audio = (
        class_type in TEXTGEN_AUTOGROW_IMAGE_CLASSES or class_type in TEXTGEN_SINGLE_IMAGE_CLASSES
    )
    supports_images = bool(info.get("supports_images"))
    clip_info = detect_clip_family(snapshot, info["node_id"])
    clip_name = clip_info["clip_name"]
    family = clip_info["family"]

    if not supports_video_audio and not supports_images:
        detail = f" (requested {req})" if req != "auto" else ""
        return {
            "mode": "none",
            "reason": f"{class_type} node does not support video/image chunk media inputs{detail}",
            "clip_name": clip_name,
        }

    if not supports_video_audio:
        detail = f" (requested {req})" if req in ("video", "video_audio") else ""
        return {
            "mode": "keyframes",
            "reason": f"{class_type} node supports image inputs only · sending keyframes{detail}",
            "clip_name": clip_name,
        }

    if req != "auto":
        detail = f" ({clip_name})" if clip_name else ""
        return {
            "mode": req,
            "reason": f"Manual override · {req}{detail}",
            "clip_name": clip_name,
        }

    if family == "qwen35":
        return {
            "mode": "video",
            "reason": "Qwen 3.5/3.8 detected · sending chunk video (2fps)",
            "clip_name": clip_name,
        }
    if family == "gemma4":
        return {
            "mode": "video_audio",
            "reason": "Gemma 4 detected · sending chunk video + audio (30s cap)",
            "clip_name": clip_name,
        }
    if family == "gemma4_31b":
        return {
            "mode": "keyframes",
            "reason": "Gemma 4 31B detected · sending keyframes",
            "clip_name": clip_name,
        }
    if family == "qwen3vl":
        return {
            "mode": "keyframes",
            "reason": "Qwen3-VL detected · sending keyframes",
            "clip_name": clip_name,
        }
    return {
        "mode": "keyframes",
        "reason": "Unknown CLIP detected · sending keyframes",
        "clip_name": clip_name,
    }


def _parse_chunk_media(chunk_media: dict) -> dict:
    if not isinstance(chunk_media, dict):
        raise ValueError("chunk_media must be a JSON object.")
    sequence = store.validate_name(str(chunk_media.get("sequence") or ""))
    video_file = chunk_media_nodes.validate_relative_media_path(
        str(chunk_media.get("video_file") or ""),
        label="video_file",
    )
    raw_audio = "" if chunk_media.get("audio_file") is None else str(chunk_media.get("audio_file"))
    audio_file = (
        chunk_media_nodes.validate_relative_media_path(raw_audio, label="audio_file")
        if raw_audio.strip()
        else ""
    )
    raw_start = chunk_media.get("start_frame", chunk_media.get("in_frame"))
    raw_end = chunk_media.get("end_frame", chunk_media.get("out_frame"))
    raw_fps = chunk_media.get("fps", timing.FPS)
    if (
        raw_start is None
        or raw_end is None
        or isinstance(raw_start, bool)
        or isinstance(raw_end, bool)
        or isinstance(raw_fps, bool)
    ):
        raise ValueError("chunk_media requires integer start_frame and end_frame.")
    start_frame = int(raw_start)
    end_frame = int(raw_end)
    fps = int(raw_fps or timing.FPS)
    if start_frame < 0 or end_frame <= start_frame:
        raise ValueError(f"chunk_media has invalid frame range [{start_frame}, {end_frame}).")
    if fps <= 0:
        raise ValueError(f"chunk_media has invalid fps {fps}.")
    raw_count = chunk_media.get("keyframe_count", DEFAULT_CHUNK_KEYFRAMES)
    if isinstance(raw_count, bool):
        raw_count = DEFAULT_CHUNK_KEYFRAMES
    keyframe_count = max(2, min(MAX_CHUNK_KEYFRAMES, int(raw_count or DEFAULT_CHUNK_KEYFRAMES)))
    raw_boxes = chunk_media.get("visual_boxes")
    validated_boxes = (
        visual_boxes.validate_visual_boxes(
            raw_boxes,
            min_frame=start_frame,
            max_frame=end_frame,
            label="chunk_media.visual_boxes",
        )
        if raw_boxes is not None
        else []
    )
    return {
        "sequence": sequence,
        "video_file": video_file,
        "audio_file": audio_file,
        "start_frame": start_frame,
        "end_frame": end_frame,
        "fps": fps,
        "keyframe_count": keyframe_count,
        "visual_boxes": validated_boxes,
    }


def _keyframe_indices(start_frame: int, end_frame: int, count: int = DEFAULT_CHUNK_KEYFRAMES) -> list[int]:
    """Evenly spaced frame indices in `[start_frame, end_frame)`, always including `start_frame` and `end_frame - 1`."""
    span = end_frame - start_frame
    if span <= 1:
        return [start_frame]
    k = min(span, max(2, int(count or DEFAULT_CHUNK_KEYFRAMES)))
    raw = [start_frame + round(i * (span - 1) / (k - 1)) for i in range(k)]
    return list(dict.fromkeys(raw))


def _annotated_keyframe_indices(
    start_frame: int,
    end_frame: int,
    boxes: list[dict],
    *,
    keyframe_count: int = DEFAULT_CHUNK_KEYFRAMES,
    max_frames: int | None = None,
) -> list[int]:
    """Choose authored visible keyframe frames inside `[start_frame, end_frame)` (supplementing boundaries if < 2)."""
    cap = MAX_TEXTGEN_IMAGES
    if max_frames is not None:
        cap = max(1, min(cap, int(max_frames)))
    authored = sorted({
        kf["frame"]
        for box in boxes
        for kf in box.get("keyframes") or ()
        if kf.get("visible", True) and start_frame <= kf["frame"] < end_frame
    })
    if not authored:
        return [start_frame] if cap <= 1 else _keyframe_indices(start_frame, end_frame, min(keyframe_count, cap))
    if cap == 1:
        return [authored[0]]
    if len(authored) >= 2:
        if len(authored) <= cap:
            return authored
        last = len(authored) - 1
        return list(dict.fromkeys(authored[round(i * last / (cap - 1))] for i in range(cap)))
    # Fewer than 2 authored frames: include start/end boundary context alongside the authored frame.
    candidates = sorted({start_frame, authored[0], end_frame - 1})
    if len(candidates) <= cap:
        return candidates
    # cap == 2 and authored[0] sits strictly inside (start_frame, end_frame - 1)
    return sorted({start_frame, authored[0]})


def sample_chunk_keyframes(
    chunk_media: dict,
    *,
    as_data_urls: bool = False,
    max_frames: int | None = None,
) -> list[dict]:
    """Extract evenly spaced (or box-authored) PNG keyframes via pure PyAV, burning `visual_boxes` when present."""
    spec = _parse_chunk_media(chunk_media)
    video_path = chunk_media_nodes.resolve_sequence_media_path(
        spec["sequence"], spec["video_file"], label="video_file"
    )
    boxes = spec.get("visual_boxes") or []
    if boxes:
        frame_indices = _annotated_keyframe_indices(
            spec["start_frame"],
            spec["end_frame"],
            boxes,
            keyframe_count=spec["keyframe_count"],
            max_frames=max_frames,
        )
    elif max_frames is not None and int(max_frames) <= 1:
        frame_indices = [spec["start_frame"]]
    else:
        desired = spec["keyframe_count"]
        if max_frames is not None:
            desired = min(desired, int(max_frames))
        frame_indices = _keyframe_indices(spec["start_frame"], spec["end_frame"], desired)
    fps = spec["fps"]
    video_indices = (
        frame_indices
        if fps == timing.FPS
        else [round(f * fps / timing.FPS) for f in frame_indices]
    )
    decoded = media.read_frames(video_path, video_indices)

    box_digest = ""
    if boxes:
        canonical_boxes = json.dumps(boxes, sort_keys=True, separators=(",", ":"))
        box_digest = hashlib.sha256(canonical_boxes.encode("utf-8")).hexdigest()[:12]

    items = []
    if as_data_urls:
        for timeline_idx, video_idx in zip(frame_indices, video_indices):
            img = Image.fromarray(decoded[video_idx], mode="RGB")
            if boxes:
                img = visual_boxes.render_boxes_on_pil_image(img, boxes, timeline_idx)
            img.thumbnail((llm.PICTURE_SIDE, llm.PICTURE_SIDE))
            buf = stdlib_io.BytesIO()
            img.save(buf, format="PNG")
            encoded = base64.b64encode(buf.getvalue()).decode("ascii")
            items.append({
                "label": f"Chunk frame {timeline_idx} ({timeline_idx / timing.FPS:.2f}s)",
                "url": f"data:image/png;base64,{encoded}",
                "frame": timeline_idx,
            })
        return items

    temp_root = os.path.realpath(folder_paths.get_temp_directory())
    cache_dir = os.path.join(temp_root, "h3c_chunk_keyframes")
    os.makedirs(cache_dir, exist_ok=True)
    for timeline_idx, video_idx in zip(frame_indices, video_indices):
        img = Image.fromarray(decoded[video_idx], mode="RGB")
        if boxes:
            img = visual_boxes.render_boxes_on_pil_image(img, boxes, timeline_idx)
        buf = stdlib_io.BytesIO()
        img.save(buf, format="PNG")
        png_bytes = buf.getvalue()
        digest = hashlib.sha256(png_bytes).hexdigest()
        filename = (
            f"kf_{digest[:24]}_f{timeline_idx}_b{box_digest}.png"
            if box_digest
            else f"kf_{digest[:24]}_f{timeline_idx}.png"
        )
        dest = os.path.join(cache_dir, filename)
        if not os.path.isfile(dest):
            tmp_path = f"{dest}.{secrets.token_hex(4)}.tmp"
            try:
                with open(tmp_path, "wb") as handle:
                    handle.write(png_bytes)
                os.replace(tmp_path, dest)
            except BaseException:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
                raise
        items.append({
            "file": {"filename": filename, "subfolder": "h3c_chunk_keyframes", "type": "temp"},
            "path": dest,
            "sha256": digest,
            "label": f"Chunk frame {timeline_idx} ({timeline_idx / timing.FPS:.2f}s)",
            "frame": timeline_idx,
        })
    return items


def _encode_chunk_video_data_url(
    chunk_media: dict,
    *,
    fps: int = 8,
    max_side: int = llm.PICTURE_SIDE,
) -> str:
    """Encode a silent H.264 MP4 `data:video/mp4;base64,...` via PyAV with `visual_boxes` burned when present."""
    import av
    import numpy as np

    spec = _parse_chunk_media(chunk_media)
    video_path = chunk_media_nodes.resolve_sequence_media_path(
        spec["sequence"], spec["video_file"], label="video_file"
    )
    start = spec["start_frame"]
    end = spec["end_frame"]
    span = end - start
    out_fps = max(1, min(timing.FPS, int(fps or 8)))
    n_out = max(1, int(round(span * out_fps / float(timing.FPS))))
    if span <= 1:
        timeline_frames = [start]
    elif n_out >= span:
        timeline_frames = list(range(start, end))
    elif n_out == 1:
        timeline_frames = [start]
    else:
        timeline_frames = list(dict.fromkeys(
            start + round(i * (span - 1) / (n_out - 1)) for i in range(n_out)
        ))

    src_fps = spec["fps"]
    video_indices = (
        timeline_frames
        if src_fps == timing.FPS
        else [round(f * src_fps / timing.FPS) for f in timeline_frames]
    )
    decoded = media.read_frames(video_path, video_indices)
    first_arr = decoded[video_indices[0]]
    src_h, src_w = int(first_arr.shape[0]), int(first_arr.shape[1])

    out_w, out_h = src_w, src_h
    limit = int(max_side or llm.PICTURE_SIDE)
    if limit > 0 and max(src_w, src_h) > limit:
        scale = limit / float(max(src_w, src_h))
        out_w = max(2, int(round(src_w * scale)))
        out_h = max(2, int(round(src_h * scale)))
    out_w = max(2, out_w - (out_w % 2))
    out_h = max(2, out_h - (out_h % 2))

    boxes = spec.get("visual_boxes") or []
    buf = stdlib_io.BytesIO()
    with av.open(buf, mode="w", format="mp4") as container:
        stream = container.add_stream("libx264", rate=out_fps)
        cctx = getattr(stream, "codec_context", stream)
        cctx.width = out_w
        cctx.height = out_h
        cctx.pix_fmt = "yuv420p"
        cctx.options = {"crf": "23", "preset": "veryfast"}
        cctx.max_b_frames = 0
        for idx, (timeline_idx, video_idx) in enumerate(zip(timeline_frames, video_indices)):
            arr = decoded[video_idx]
            if boxes or arr.shape[1] != out_w or arr.shape[0] != out_h:
                img = Image.fromarray(arr, mode="RGB")
                if boxes:
                    img = visual_boxes.render_boxes_on_pil_image(img, boxes, timeline_idx)
                if img.size != (out_w, out_h):
                    img = img.resize((out_w, out_h), Image.Resampling.LANCZOS)
                arr = np.asarray(img.convert("RGB"), dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(arr), format="rgb24")
            frame.pts = idx
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    return "data:video/mp4;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _file_descriptor_for_path(path_str: str) -> dict | None:
    """Map an existing local file inside ComfyUI's input/output/temp directory to a ComfyUI file dict."""
    real = os.path.realpath(path_str)
    for kind in ("input", "output", "temp"):
        try:
            root = os.path.realpath(folder_paths.get_directory_by_type(kind))
        except Exception:
            continue
        if not root:
            continue
        try:
            if not folder_paths.is_within_directory(root, real):
                continue
        except Exception:
            continue
        if not os.path.isfile(real):
            return None
        rel = os.path.relpath(real, root).replace("\\", "/")
        parts = rel.rsplit("/", 1)
        if len(parts) == 2:
            subfolder, filename = parts
        else:
            subfolder, filename = "", parts[0]
        return {"filename": filename, "subfolder": subfolder, "type": kind}
    return None


def _sha256_file(path_str: str) -> str | None:
    try:
        if os.path.isfile(path_str):
            return hashlib.sha256(Path(path_str).read_bytes()).hexdigest()
    except OSError:
        return None
    return None


def _extract_file_dict(item: dict) -> dict | None:
    """Accept canonical {file: {filename, subfolder, type}} or bare {filename, subfolder, type}."""
    if not isinstance(item, dict):
        return None
    if isinstance(item.get("file"), dict):
        return item["file"]
    filename = item.get("filename")
    if isinstance(filename, str) and filename.strip():
        return {
            "filename": filename.strip(),
            "subfolder": str(item.get("subfolder") or ""),
            "type": str(item.get("type") or "input"),
        }
    return None


def _to_still_image_source(item: dict) -> dict | None:
    """Build a valid H3C_StillImageSource payload satisfying stills.load_pixel_source, or None if invalid/unreadable."""
    if not isinstance(item, dict):
        return None
    if isinstance(item.get("pin"), dict):
        sha = item.get("sha256")
        if not isinstance(item.get("body"), dict) or not isinstance(sha, str) or not sha.strip():
            return None
        source = {
            "pin": copy.deepcopy(item["pin"]),
            "body": copy.deepcopy(item["body"]),
            "sha256": sha.strip(),
        }
        if isinstance(item.get("size"), dict):
            source["size"] = copy.deepcopy(item["size"])
        return source
    file_dict = _extract_file_dict(item)
    if file_dict is not None:
        try:
            resolved = studio_pictures.path(file_dict)
        except ValueError:
            return None
        if not resolved:
            return None
        sha = item.get("sha256")
        digest = sha.strip() if isinstance(sha, str) and sha.strip() else _sha256_file(resolved)
        if not digest:
            return None
        source = {"file": copy.deepcopy(file_dict), "sha256": digest}
        if isinstance(item.get("size"), dict):
            source["size"] = copy.deepcopy(item["size"])
        return source
    raw_path = item.get("path")
    if isinstance(raw_path, str) and raw_path.strip():
        cleaned_path = raw_path.strip()
        descriptor = _file_descriptor_for_path(cleaned_path)
        if descriptor is None:
            return None
        try:
            resolved = studio_pictures.path(descriptor)
        except ValueError:
            return None
        if not resolved:
            return None
        digest = _sha256_file(resolved)
        if not digest:
            return None
        return {"file": descriptor, "sha256": digest}
    return None


def _select_prompt_key(class_type: str, target_inputs: dict) -> str:
    schema_inputs = _schema_input_names(class_type) or set()
    for candidate in PROMPT_INPUT_CANDIDATES:
        if candidate in schema_inputs or candidate in target_inputs:
            return candidate
    return "prompt"


def _bump_seed(inputs: dict, seed_offset: int) -> None:
    if not seed_offset:
        return
    offset = int(seed_offset)
    mask = 1 << 64
    sampling = inputs.get("sampling_mode")
    if sampling == "on":
        if "sampling_mode.seed" in inputs and isinstance(inputs["sampling_mode.seed"], int) and not isinstance(inputs["sampling_mode.seed"], bool):
            inputs["sampling_mode.seed"] = (int(inputs["sampling_mode.seed"]) + offset) % mask
        elif "seed" in inputs and isinstance(inputs["seed"], int) and not isinstance(inputs["seed"], bool):
            inputs["seed"] = (int(inputs["seed"]) + offset) % mask
        else:
            inputs["sampling_mode.seed"] = offset % mask
        return
    if isinstance(sampling, dict):
        if sampling.get("sampling_mode") == "on":
            current = sampling.get("seed", 0)
            if isinstance(current, int) and not isinstance(current, bool):
                sampling["seed"] = (int(current) + offset) % mask
        return
    if sampling == "off":
        return
    if "seed" in inputs and isinstance(inputs["seed"], int) and not isinstance(inputs["seed"], bool):
        inputs["seed"] = (int(inputs["seed"]) + offset) % mask


def _allocate_node_id(prompt: dict, prefix: str) -> str:
    index = 1
    while f"{prefix}_{index}" in prompt:
        index += 1
    return f"{prefix}_{index}"


def build_comfy_prompt(
    snapshot: dict,
    timeline_id: str | None,
    system: str,
    user: str,
    images: list[dict] | tuple[dict, ...] = (),
    *,
    min_max_length: int | None = None,
    seed_offset: int = 0,
    chunk_media: dict | None = None,
    chunk_media_mode: str | None = "auto",
    media_route_out: dict | None = None,
) -> tuple[dict, str, int]:
    """Clone the wired text_generator ancestry without mutating `snapshot`, inject prompts/images/chunk media, and attach PreviewAny."""
    info = detect_text_generator(snapshot, timeline_id)
    if info is None:
        raise ValueError("No text_generator node is wired to H3C_Timeline.")

    node_id = info["node_id"]
    output_slot = info["output_slot"]
    class_type = info["class_type"]

    needed = story_inputs._needed(snapshot, [(node_id, output_slot)])
    prompt = {nid: copy.deepcopy(node) for nid, node in snapshot.items() if nid in needed}
    target = prompt[node_id]
    inputs = target.setdefault("inputs", {})

    prompt_key = _select_prompt_key(class_type, inputs)
    can_use_system = bool(info["supports_system_prompt"])
    if class_type in ("TextGenerateV2", "TextGenerate") and inputs.get("use_default_template") is False:
        can_use_system = False

    system_text = str(system or "")
    user_text = str(user or "")
    if can_use_system:
        if system_text:
            inputs["system_prompt"] = system_text
        else:
            inputs.pop("system_prompt", None)
        inputs[prompt_key] = user_text
    else:
        if class_type in ("TextGenerateV2", "TextGenerate"):
            inputs.pop("system_prompt", None)
        combined = f"{system_text.strip()}\n\n{user_text}" if system_text.strip() else user_text
        inputs[prompt_key] = combined

    if min_max_length is not None and int(min_max_length) > DEFAULT_MAX_LENGTH:
        if class_type in ("TextGenerateV2", "TextGenerate") or "max_length" in inputs:
            current_max = inputs.get("max_length")
            if current_max is None or (
                isinstance(current_max, int)
                and not isinstance(current_max, bool)
                and current_max == DEFAULT_MAX_LENGTH
            ):
                inputs["max_length"] = int(min_max_length)

    _bump_seed(inputs, seed_offset)

    # Clear any stale canvas video/audio links on TextGenerateV2 / TextGenerate before routing chunk media.
    if class_type in TEXTGEN_AUTOGROW_IMAGE_CLASSES:
        for existing_key in [k for k in list(inputs) if k.startswith(("videos.video", "audios.audio"))]:
            inputs.pop(existing_key, None)
    elif class_type in TEXTGEN_SINGLE_IMAGE_CLASSES:
        inputs.pop("video", None)
        inputs.pop("audio", None)

    resolved_route = resolve_chunk_media_mode(snapshot, timeline_id, requested_mode=chunk_media_mode)
    effective_images = list(images or ())

    if chunk_media is not None:
        chunk_spec = _parse_chunk_media(chunk_media)
        route_mode = resolved_route["mode"]
        supports_video_audio = (
            class_type in TEXTGEN_AUTOGROW_IMAGE_CLASSES or class_type in TEXTGEN_SINGLE_IMAGE_CLASSES
        )
        if route_mode in ("video", "video_audio") and supports_video_audio:
            media_id = _allocate_node_id(prompt, "h3c_chunk_media")
            node_inputs = {
                "sequence": chunk_spec["sequence"],
                "video_file": chunk_spec["video_file"],
                "start_frame": chunk_spec["start_frame"],
                "end_frame": chunk_spec["end_frame"],
                "audio_file": chunk_spec["audio_file"] if route_mode == "video_audio" else "",
                "fps": chunk_spec["fps"],
            }
            if chunk_spec.get("visual_boxes"):
                node_inputs["annotations_json"] = json.dumps(
                    chunk_spec["visual_boxes"], separators=(",", ":")
                )
            if route_mode == "video_audio":
                node_inputs["max_audio_seconds"] = GEMMA4_MAX_AUDIO_SECONDS
                duration_s = (chunk_spec["end_frame"] - chunk_spec["start_frame"]) / float(timing.FPS)
                if duration_s > GEMMA4_MAX_AUDIO_SECONDS and "30s" not in resolved_route["reason"]:
                    resolved_route["reason"] = f"{resolved_route['reason']} (audio clamped to 30s)"
            prompt[media_id] = {
                "class_type": "H3C_ChunkMediaSource",
                "inputs": node_inputs,
            }
            if class_type in TEXTGEN_AUTOGROW_IMAGE_CLASSES:
                inputs["videos.video1"] = [media_id, 0]
                if route_mode == "video_audio":
                    inputs["audios.audio1"] = [media_id, 1]
            else:
                inputs["video"] = [media_id, 0]
                if route_mode == "video_audio":
                    inputs["audio"] = [media_id, 1]
        elif route_mode == "keyframes" and info["supports_images"]:
            if class_type in TEXTGEN_SINGLE_IMAGE_CLASSES:
                has_caller_image = any(
                    (isinstance(item, dict) and _is_link(item.get("output")) and str(item["output"][0]) in snapshot)
                    or _to_still_image_source(item) is not None
                    for item in effective_images
                )
                has_visual_boxes = bool(chunk_spec.get("visual_boxes"))
                if has_caller_image and not has_visual_boxes:
                    resolved_route["mode"] = "none"
                    resolved_route["reason"] = (
                        f"{class_type} single image slot occupied by caller image · 0 chunk keyframes sent"
                    )
                else:
                    keyframes = sample_chunk_keyframes(chunk_spec, as_data_urls=False, max_frames=1)
                    if has_visual_boxes:
                        effective_images = list(keyframes) + effective_images
                    else:
                        effective_images.extend(keyframes)
                    if "sending keyframes" in resolved_route["reason"]:
                        resolved_route["reason"] = resolved_route["reason"].replace(
                            "sending keyframes",
                            f"sending {len(keyframes)} keyframe (single image slot)",
                            1,
                        )
                    else:
                        resolved_route["reason"] = (
                            f"{resolved_route['reason']} · sending {len(keyframes)} keyframe (single image slot)"
                        )
            else:
                keyframes = sample_chunk_keyframes(chunk_spec, as_data_urls=False)
                effective_images.extend(keyframes)
                if "sending keyframes" in resolved_route["reason"]:
                    resolved_route["reason"] = resolved_route["reason"].replace(
                        "sending keyframes",
                        f"sending {len(keyframes)} keyframes",
                        1,
                    )

    if isinstance(media_route_out, dict):
        media_route_out.clear()
        media_route_out.update(resolved_route)

    if info["supports_images"]:
        if class_type in TEXTGEN_AUTOGROW_IMAGE_CLASSES:
            for existing_key in [k for k in list(inputs) if k.startswith("images.image")]:
                inputs.pop(existing_key, None)
            slot = 1
            for item in effective_images:
                if slot > MAX_TEXTGEN_IMAGES:
                    break
                if isinstance(item, dict) and _is_link(item.get("output")):
                    ref_id, ref_slot = str(item["output"][0]), int(item["output"][1])
                    if ref_id in snapshot:
                        for extra_id in story_inputs._needed(snapshot, [(ref_id, ref_slot)]):
                            prompt.setdefault(extra_id, copy.deepcopy(snapshot[extra_id]))
                        inputs[f"images.image{slot}"] = [ref_id, ref_slot]
                        slot += 1
                    continue
                source_payload = _to_still_image_source(item)
                if source_payload is None:
                    continue
                src_id = _allocate_node_id(prompt, "h3c_story_image")
                prompt[src_id] = {
                    "class_type": "H3C_StillImageSource",
                    "inputs": {"source": json.dumps(source_payload)},
                }
                inputs[f"images.image{slot}"] = [src_id, 0]
                slot += 1
        elif class_type in TEXTGEN_SINGLE_IMAGE_CLASSES:
            inputs.pop("image", None)
            for item in effective_images:
                if isinstance(item, dict) and _is_link(item.get("output")):
                    ref_id, ref_slot = str(item["output"][0]), int(item["output"][1])
                    if ref_id in snapshot:
                        for extra_id in story_inputs._needed(snapshot, [(ref_id, ref_slot)]):
                            prompt.setdefault(extra_id, copy.deepcopy(snapshot[extra_id]))
                        inputs["image"] = [ref_id, ref_slot]
                        break
                    continue
                source_payload = _to_still_image_source(item)
                if source_payload is None:
                    continue
                src_id = _allocate_node_id(prompt, "h3c_story_image")
                prompt[src_id] = {
                    "class_type": "H3C_StillImageSource",
                    "inputs": {"source": json.dumps(source_payload)},
                }
                inputs["image"] = [src_id, 0]
                break

    # Prune any upstream nodes orphaned by overwritten inputs, then attach PreviewAny.
    final_needed = story_inputs._needed(prompt, [(node_id, output_slot)])
    pruned = {nid: node for nid, node in prompt.items() if nid in final_needed}
    pruned["h3c_text_1"] = {
        "class_type": story_inputs.PREVIEW,
        "inputs": {"source": [node_id, output_slot]},
    }
    return pruned, node_id, output_slot


async def _prepare_http_pictures(images, job=None) -> list[dict]:
    items = []
    for image in images or ():
        if not isinstance(image, dict):
            continue
        label = str(image.get("label") or image.get("name") or "Image")
        url = image.get("url")
        if isinstance(url, str) and url.strip():
            cleaned_url = url.strip()
            if image.get("kind") == "video" and _DATA_VIDEO_MP4_URL_RE.match(cleaned_url):
                items.append({"kind": "video", "label": label, "url": cleaned_url})
                continue
            if rules.is_valid_data_image_url(cleaned_url):
                items.append({"label": label, "url": cleaned_url})
                continue
        path = None
        rejected = False
        file_dict = _extract_file_dict(image)
        if file_dict is not None:
            try:
                path = studio_pictures.path(file_dict)
            except ValueError:
                path = None
                rejected = True
        elif isinstance(image.get("path"), str) and image["path"].strip():
            cleaned_path = image["path"].strip()
            descriptor = _file_descriptor_for_path(cleaned_path)
            if descriptor is not None:
                try:
                    path = studio_pictures.path(descriptor)
                except ValueError:
                    path = None
                    rejected = True
            else:
                rejected = True
        elif isinstance(url, str) and url.strip():
            rejected = True
        if not path:
            if rejected and job is not None and isinstance(getattr(job, "notes", None), list):
                job.notes.append(UNREADABLE_IMAGE.format(label=label))
            continue
        try:
            data_url = await asyncio.to_thread(llm.picture_url, path)
        except (OSError, ValueError):
            if job is not None and isinstance(getattr(job, "notes", None), list):
                job.notes.append(UNREADABLE_IMAGE.format(label=label))
            continue
        items.append({"label": label, "url": data_url})
    return items


async def _generate_via_http(
    system: str,
    user: str,
    images,
    *,
    effective_settings: dict,
    comfy=None,
    job=None,
    response_format=None,
    require_vision: bool = False,
) -> str:
    base_url = str(effective_settings.get("base_url") or "").strip()
    model = str(effective_settings.get("model") or "").strip()
    if not base_url or not model:
        raise ValueError(
            "Configure an AI API URL and model in Studio Settings, "
            "or wire a Generate Text node to H3C_Timeline.text_generator."
        )

    key = story_keys.key_for(base_url)
    use_pictures = bool(effective_settings.get("pictures", True))
    picture_items = await _prepare_http_pictures(images, job=job) if use_pictures and images else []

    messages = []
    if system:
        messages.append({"role": "system", "content": str(system)})
    user_message = {"role": "user", "content": str(user)}
    if picture_items:
        user_message["pictures"] = picture_items
    messages.append(user_message)

    raw_thinking = effective_settings.get("thinking")
    if isinstance(raw_thinking, bool):
        thinking = "on" if raw_thinking else "off"
    elif isinstance(raw_thinking, str) and raw_thinking.strip().lower() in llm.EFFORTS:
        thinking = raw_thinking.strip().lower()
    else:
        thinking = None

    reply_format = response_format
    stream = True

    turn = getattr(job, "turn", None) if job is not None else None
    already_has_turn = turn is not None
    is_local = await asyncio.to_thread(story_vram.on_this_pc, base_url)
    comfy_client = None
    turn_id = None
    needs_turn = False
    entered_active = False
    fast_handle = None
    clear_gen = story_vram.resident_clear_generation()

    if is_local:
        comfy_client = comfy or story_vram.Comfy()
        turn_id = getattr(job, "id", None) or f"h3c_ai_{secrets.token_urlsafe(8)}"
        report = getattr(job, "report", None) or (lambda _msg: None)
        host = story_keys.host_of(base_url).lower()
        resident = story_vram.get_resident()
        same_resident = resident is not None and resident.host == host and resident.model == model

        if resident is not None and not same_resident:
            await story_vram.release_if_needed(force=True, reason="switching local AI model", comfy=comfy_client)
            resident = None

        needs_turn = not already_has_turn
        if needs_turn and same_resident and not comfy_client.busy() and not story_vram.is_releasing():
            loaded = await story_vram.is_server_loaded(resident)
            if loaded is False:
                story_vram.clear_resident(resident)
                same_resident = False
            elif not comfy_client.busy():
                driver_free = vram_fit.raw_free_vram()
                comfy_loaded = vram_fit.comfy_has_loaded_models()
                driver_ok = (
                    (driver_free >= story_vram.LLM_KVCACHE_HEADROOM_BYTES)
                    if driver_free is not None
                    else (not comfy_loaded)
                )
                server_ok = (loaded is True) or (loaded is None and not comfy_loaded)
                if driver_ok and server_ok:
                    claimed = story_vram.try_enter_fast_local_ai(resident, comfy_client)
                    if claimed:
                        needs_turn = False
                        entered_active = True
                        if isinstance(getattr(claimed, "interrupted", None), threading.Event):
                            fast_handle = claimed
                            turn = claimed

        if needs_turn:
            turn = await story_vram.take_turn(comfy_client, turn_id, report)

        clear_gen = story_vram.resident_clear_generation()
        if not entered_active:
            story_vram.enter_active_local_ai()
            entered_active = True

    reached = False
    try:
        while True:
            if is_local and story_vram.is_turn_interrupted(turn):
                raise story_vram.TurnInterruptedError()
            prev_reached = reached
            reached = True
            try:
                coro = llm.complete(
                    base_url,
                    model,
                    messages,
                    key=key,
                    pictures=use_pictures,
                    reply_format=reply_format,
                    thinking=thinking,
                    stream=stream,
                )
                if is_local:
                    reply = await story_vram.run_with_turn(turn, coro)
                else:
                    reply = await coro
                return llm.scrub(reply, key)
            except llm.ChatError as error:
                reached = prev_reached or bool(error.reached)
                if is_local and story_vram.is_turn_interrupted(turn):
                    raise story_vram.TurnInterruptedError() from None
                changed = False
                if error.refuses_format and reply_format is not None:
                    reply_format = None
                    changed = True
                if error.refuses_thinking and thinking is not None:
                    thinking = None
                    changed = True
                if error.refuses_stream and stream:
                    stream = False
                    changed = True
                if error.refuses_pictures and use_pictures and not require_vision:
                    use_pictures = False
                    changed = True
                if not changed:
                    raise
            except (ValueError, OSError):
                reached = prev_reached
                raise
    finally:
        if is_local:
            if reached:
                story_vram.mark_resident_if_unreleased(base_url, model, key, clear_gen=clear_gen)
            if entered_active:
                if fast_handle is not None:
                    story_vram.exit_active_local_ai(fast_handle)
                else:
                    story_vram.exit_active_local_ai()
            if needs_turn:
                story_vram.end_turn(comfy_client, turn_id)


async def generate_text(
    system: str,
    user: str,
    images: list[dict] = (),
    *,
    snapshot=None,
    timeline_id=None,
    settings=None,
    comfy=None,
    job=None,
    response_format=None,
    min_max_length: int | None = None,
    seed_offset: int = 0,
    require_vision: bool = False,
    chunk_media: dict | None = None,
    chunk_media_mode: str | None = None,
    media_route_out: dict | None = None,
) -> str:
    """Generate text via the wired ComfyUI text_generator node or the Studio OpenAI-compatible HTTP endpoint."""
    base_settings = load_ai_settings()
    effective_settings = _normalize_settings(settings, base=base_settings) if isinstance(settings, dict) else base_settings
    backend = resolve_backend(snapshot, timeline_id, effective_settings)
    effective_chunk_mode = (
        _normalize_chunk_media_mode(chunk_media_mode)
        if chunk_media_mode is not None and str(chunk_media_mode).strip() != ""
        else effective_settings.get("chunk_media_mode", "auto")
    )

    if backend == "comfy_node":
        if require_vision:
            info = detect_text_generator(snapshot, timeline_id)
            if info is None or not info.get("supports_images"):
                ctype = info.get("class_type") if isinstance(info, dict) else "unknown"
                raise ValueError(f"Wired text_generator node ({ctype}) does not support image inputs.")
        comfy_images = images if effective_settings.get("pictures", True) else ()
        resolved_route = {}
        if chunk_media is not None:
            built_prompt, node_id, output_slot = await asyncio.to_thread(
                build_comfy_prompt,
                snapshot,
                timeline_id,
                system,
                user,
                comfy_images,
                min_max_length=min_max_length,
                seed_offset=seed_offset,
                chunk_media=chunk_media,
                chunk_media_mode=effective_chunk_mode,
                media_route_out=resolved_route,
            )
        else:
            built_prompt, node_id, output_slot = build_comfy_prompt(
                snapshot,
                timeline_id,
                system,
                user,
                comfy_images,
                min_max_length=min_max_length,
                seed_offset=seed_offset,
                chunk_media=None,
                chunk_media_mode=effective_chunk_mode,
                media_route_out=resolved_route,
            )
        if isinstance(media_route_out, dict):
            media_route_out.clear()
            media_route_out.update(resolved_route)
        if job is not None:
            try:
                setattr(job, "media_route", dict(resolved_route))
            except AttributeError:
                pass
        comfy_client = comfy or story_vram.Comfy()
        report = getattr(job, "report", None)
        texts = await story_inputs.resolve(
            comfy_client,
            built_prompt,
            {"text_generator": [node_id, output_slot]},
            report=report,
            front=True,
        )
        return texts["text_generator"]

    base_http_images = list(images or ()) if effective_settings.get("pictures", True) else []
    http_images = list(base_http_images)
    http_settings = effective_settings
    resolved_route = {
        "mode": "keyframes",
        "reason": "HTTP vision backend · sending keyframes",
        "clip_name": "",
    }
    attempted_http_video = False
    if chunk_media is not None:
        if not http_settings.get("pictures", True):
            http_settings = {**http_settings, "pictures": True}
        if effective_chunk_mode in ("video", "video_audio"):
            chunk_spec = _parse_chunk_media(chunk_media)
            video_url = await asyncio.to_thread(_encode_chunk_video_data_url, chunk_spec)
            video_label = (
                f"Chunk video frames {chunk_spec['start_frame']}-{chunk_spec['end_frame'] - 1} "
                f"({chunk_spec['start_frame'] / timing.FPS:.2f}s-{chunk_spec['end_frame'] / timing.FPS:.2f}s, "
                "silent 8fps)"
            )
            http_images.append({"kind": "video", "label": video_label, "url": video_url})
            resolved_route = {
                "mode": "video",
                "reason": (
                    "HTTP vision backend · sending silent 8fps video (audio omitted on HTTP video_url)"
                    if effective_chunk_mode == "video_audio"
                    else "HTTP vision backend · sending silent 8fps video"
                ),
                "clip_name": "",
            }
            attempted_http_video = True
        else:
            keyframe_items = await asyncio.to_thread(sample_chunk_keyframes, chunk_media, as_data_urls=True)
            http_images.extend(keyframe_items)
            resolved_route["reason"] = f"HTTP vision backend · sending {len(keyframe_items)} keyframes"
    if isinstance(media_route_out, dict):
        media_route_out.clear()
        media_route_out.update(resolved_route)
    if job is not None:
        try:
            setattr(job, "media_route", dict(resolved_route))
        except AttributeError:
            pass

    try:
        return await _generate_via_http(
            system,
            user,
            http_images,
            effective_settings=http_settings,
            comfy=comfy,
            job=job,
            response_format=response_format,
            require_vision=require_vision,
        )
    except llm.ChatError as error:
        if not (attempted_http_video and error.refuses_video and chunk_media is not None):
            raise
        keyframe_items = await asyncio.to_thread(sample_chunk_keyframes, chunk_media, as_data_urls=True)
        fallback_images = list(base_http_images) + keyframe_items
        resolved_route = {
            "mode": "keyframes",
            "reason": (
                f"HTTP vision backend · video_url rejected; fallback to keyframes "
                f"({len(keyframe_items)} frames)"
            ),
            "clip_name": "",
        }
        if isinstance(media_route_out, dict):
            media_route_out.clear()
            media_route_out.update(resolved_route)
        if job is not None:
            try:
                setattr(job, "media_route", dict(resolved_route))
            except AttributeError:
                pass
        return await _generate_via_http(
            system,
            user,
            fallback_images,
            effective_settings=http_settings,
            comfy=comfy,
            job=job,
            response_format=response_format,
            require_vision=require_vision,
        )
