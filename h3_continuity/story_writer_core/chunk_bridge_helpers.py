"""Sequence media lookup, chunk history, and bridge edge keyframe extraction."""

from ..timing import FPS
from PIL import Image
import av
import folder_paths
import hashlib
from .. import media
from .. import nodes
import os
from .. import patches
from .. import timeline as rules
import secrets
from .. import stacks
import io as stdlib_io
from .. import store
from .. import story_backend
from .schemas import (
    BRIDGE_EDGE_KEYFRAMES,
)
from .context import (
    _ctx_get,
    _extract_json,
)
from .prompt_blocks import (
    _resolve_sequence_from_snapshot,
)

def _resolve_sequence_folder(ctx) -> tuple[str | None, str | None, dict | None]:
    raw_seq = _ctx_get(ctx, "sequence")
    if raw_seq is not None:
        if not isinstance(raw_seq, str):
            raise ValueError("sequence must be a string.")
        seq = raw_seq.strip() or None
    else:
        seq = None
    if not seq:
        seq = _resolve_sequence_from_snapshot(_ctx_get(ctx, "snapshot"), _ctx_get(ctx, "timeline_id"))
    if not seq:
        return None, None, None
    seq_name = store.validate_name(seq)
    seq_root = os.path.realpath(nodes.sequences_root())
    folder = os.path.realpath(store.sequence_dir(seq_root, seq_name))
    if not folder_paths.is_within_directory(seq_root, folder):
        raise ValueError("H3 Sequence: sequence folder escapes sequences root.")
    if not os.path.isdir(folder):
        return seq_name, None, None
    try:
        manifest = store.load_manifest(folder)
    except (OSError, ValueError):
        return seq_name, None, None
    return seq_name, folder, manifest


def _resolve_clip_base_entry(
    folder: str | None,
    parsed,
    working: dict,
    manifest: dict | None,
    idx: int,
) -> tuple[str, dict] | None:
    """Resolve `(base_dir, base_entry)` for clip `idx` across native segments, `source_take`, and `freeze`."""
    if not folder or manifest is None:
        return None
    if parsed is not None and 0 <= idx < len(parsed.boxes):
        resolved = stacks._resolve_base_entry(folder, parsed, manifest, idx)
        if resolved is not None:
            return resolved
    boxes = working.get("boxes") or []
    if not 0 <= idx < len(boxes) or not isinstance(boxes[idx], dict):
        return None
    box = boxes[idx]
    freeze = box.get("freeze")
    if isinstance(freeze, dict) and freeze.get("source_take"):
        return stacks._find_take_by_created(folder, manifest, str(freeze["source_take"]))
    raw_source = box.get("source_take")
    if isinstance(raw_source, str) and raw_source.strip():
        return stacks._find_take_by_created(folder, manifest, raw_source.strip())
    box_id = str(box.get("id") or "")
    segments = (manifest or {}).get("segments") or []
    found = next((e for e in segments if isinstance(e, dict) and store.box_of(e) == box_id), None)
    if found is not None:
        return folder, found
    fallback = next(
        (e for e in segments if isinstance(e, dict) and e.get("index") == idx + 1 and store.box_of(e) in (None, box_id)),
        None,
    )
    return (folder, fallback) if fallback is not None else None


def _relative_sequence_path(seq_folder: str, directory: str, filename: str) -> str | None:
    if not seq_folder or not directory or not filename:
        return None
    candidate = os.path.realpath(os.path.join(directory, filename))
    if not os.path.isfile(candidate):
        return None
    if not folder_paths.is_within_directory(seq_folder, candidate):
        return None
    return os.path.relpath(candidate, seq_folder).replace("\\", "/")


def _build_chunk_media_spec(
    sequence: str | None,
    seq_folder: str | None,
    base_resolved: tuple[str, dict] | None,
    in_frame: int,
    out_frame: int,
) -> dict | None:
    """Build a validated `chunk_media` dict for `[in_frame, out_frame)` from native or split `source_take` footage."""
    if not sequence or not seq_folder or base_resolved is None:
        return None
    base_dir, base_entry = base_resolved
    if not isinstance(base_entry, dict):
        return None
    video = base_entry.get("video")
    if not isinstance(video, dict) or not video.get("file"):
        return None
    rel_video = _relative_sequence_path(seq_folder, base_dir, str(video["file"]))
    if rel_video is None:
        return None
    raw_fps = video.get("fps") or FPS
    try:
        fps = max(1, int(round(float(raw_fps))))
    except (TypeError, ValueError):
        fps = FPS
    rel_audio = ""
    stem = str(base_entry.get("stem") or "").strip()
    if stem:
        rel_st = _relative_sequence_path(seq_folder, base_dir, f"{stem}.safetensors")
        if rel_st is not None:
            rel_audio = rel_st
    if not rel_audio:
        rel_audio = rel_video
    return {
        "sequence": sequence,
        "video_file": rel_video,
        "audio_file": rel_audio,
        "start_frame": int(in_frame),
        "end_frame": int(out_frame),
        "fps": fps,
    }


def _resolve_effective_media_route(
    backend_ctx,
    chunk_media_mode: str | None,
    *,
    has_chunk_media: bool,
) -> tuple[str, dict]:
    base_settings = story_backend.load_ai_settings()
    ctx_settings = _ctx_get(backend_ctx, "settings")
    effective_settings = (
        story_backend._normalize_settings(ctx_settings, base=base_settings)
        if isinstance(ctx_settings, dict)
        else base_settings
    )
    req_mode = (
        story_backend._normalize_chunk_media_mode(chunk_media_mode)
        if chunk_media_mode is not None and str(chunk_media_mode).strip() != ""
        else effective_settings.get("chunk_media_mode", "auto")
    )
    snapshot = _ctx_get(backend_ctx, "snapshot")
    timeline_id = _ctx_get(backend_ctx, "timeline_id")
    active_backend = story_backend.resolve_backend(snapshot, timeline_id, effective_settings)
    pre_route = story_backend.resolve_chunk_media_mode(
        snapshot if active_backend == "comfy_node" else None,
        timeline_id if active_backend == "comfy_node" else None,
        requested_mode=req_mode,
    )
    if not has_chunk_media:
        pre_route = {
            "mode": "none",
            "reason": "No rendered clip video found · text-only draft",
            "clip_name": pre_route.get("clip_name", ""),
        }
    return req_mode, pre_route


def _format_chunk_history(history: list | None) -> str:
    if not history:
        return ""
    lines = []
    for item in history[-20:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        content = str(item.get("content") or item.get("text") or "").strip()
        instruction_txt = str(item.get("instruction") or "").strip()
        prompt_txt = str(item.get("prompt") or "").strip()
        note_txt = str(item.get("note") or "").strip()
        if role in ("user", "human"):
            msg = content or instruction_txt
            if msg:
                lines.append(f"- User: {msg}")
        elif role in ("assistant", "ai", "model"):
            parts = []
            if prompt_txt:
                parts.append(f"prompt: {prompt_txt}")
            elif content:
                parts.append(content)
            meta = []
            if item.get("exit_mode"):
                meta.append(f"exit_mode={item['exit_mode']}")
            if item.get("audio_mode"):
                meta.append(f"audio_mode={item['audio_mode']}")
            if isinstance(item.get("loosen_ref"), bool):
                meta.append(f"loosen_ref={str(item['loosen_ref']).lower()}")
            if meta:
                parts.append(f"({', '.join(meta)})")
            if note_txt:
                parts.append(f"note: {note_txt}")
            if parts:
                lines.append("- Assistant: " + " | ".join(parts))
        else:
            if instruction_txt:
                lines.append(f"- User: {instruction_txt}")
            if prompt_txt or note_txt or content:
                parts = []
                if prompt_txt:
                    parts.append(f"prompt: {prompt_txt}")
                elif content:
                    parts.append(content)
                if note_txt:
                    parts.append(f"note: {note_txt}")
                lines.append("- Assistant: " + " | ".join(parts))
    if not lines:
        return ""
    return "Previous refinement turns:\n" + "\n".join(lines)


def _parse_bool_flag(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "yes", "1"):
            return True
        if lowered in ("false", "no", "0"):
            return False
    return default


def _parse_chunk_edit_reply(
    reply: str,
    *,
    default_exit_mode: str,
    default_audio_mode: str,
    default_loosen_ref: bool,
) -> dict | None:
    data = _extract_json(reply)
    if not isinstance(data, dict):
        return None
    prompt = data.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return None

    raw_exit = str(data.get("exit_mode") or "").strip().lower()
    exit_mode = raw_exit if raw_exit in patches.EXIT_MODES else default_exit_mode

    raw_audio = str(data.get("audio_mode") or "").strip().lower()
    if raw_audio == "preserve_source":
        raw_audio = "keep_original"
    audio_mode = raw_audio if raw_audio in patches.VISUAL_AUDIO_MODES else default_audio_mode

    if "loosen_ref" in data:
        loosen_ref = _parse_bool_flag(data.get("loosen_ref"), default_loosen_ref)
    elif isinstance(data.get("ref_mode"), str):
        rm = data["ref_mode"].strip().lower()
        loosen_ref = True if rm == "no_video_ref" else (False if rm == "video_ref" else default_loosen_ref)
    else:
        loosen_ref = default_loosen_ref

    note = str(data.get("note") or "").strip()
    return {
        "prompt": prompt.strip(),
        "exit_mode": exit_mode,
        "audio_mode": audio_mode,
        "loosen_ref": loosen_ref,
        "note": note,
    }


def _parse_bridge_reply(reply: str) -> dict | None:
    data = _extract_json(reply)
    if not isinstance(data, dict):
        return None
    prompt = data.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    note = str(data.get("note") or "").strip()
    return {"prompt": prompt.strip(), "note": note}


def _box_trim_bounds(parsed, working: dict, idx: int, base_entry: dict | None) -> tuple[int, int, int, dict | None]:
    """Return `(trim_in, trim_end, base_frames, freeze)` in clip-local 24fps coordinates."""
    if parsed is not None and 0 <= idx < len(parsed.boxes):
        trim_in, trim_end, base_frames = stacks._box_trim(parsed, idx)
        freeze = stacks._box_freeze(parsed, idx)
        return trim_in, trim_end, base_frames, freeze
    box = working["boxes"][idx]
    freeze = box.get("freeze") if isinstance(box.get("freeze"), dict) else None
    if freeze is not None and type(freeze.get("frames")) is int and freeze["frames"] > 0:
        base_frames = freeze["frames"]
    elif base_entry is not None and type(base_entry.get("played")) is int and base_entry["played"] > 0:
        base_frames = int(base_entry["played"])
    elif base_entry is not None and type(base_entry.get("frames")) is int:
        base_frames = max(1, int(base_entry["frames"]) - int(base_entry.get("context_frames") or 0))
    else:
        base_frames = max(1, int(box.get("frames") or 107))
    raw_in = box.get("trim_in")
    trim_in = int(raw_in) if type(raw_in) is int and raw_in >= 0 else 0
    raw_out = box.get("trim_out")
    trim_end = min(base_frames, int(raw_out)) if type(raw_out) is int and raw_out > trim_in else base_frames
    return trim_in, trim_end, base_frames, freeze


def _clip_rendered_frames_and_ctx(
    parsed,
    working: dict,
    idx: int,
    base_entry: dict | None,
    *,
    context_frames: int = 39,
) -> tuple[int, int]:
    """Compute `(rendered_frames, base_ctx)` matching `timeline_node._render_ai_chunk_patch`."""
    box = working["boxes"][idx]
    if base_entry is not None:
        base_ctx = int(base_entry.get("context_frames") or 0)
        if type(base_entry.get("frames")) is int and base_entry["frames"] > base_ctx:
            return int(base_entry["frames"]) - base_ctx, base_ctx
        if type(base_entry.get("played")) is int and base_entry["played"] > 0:
            return int(base_entry["played"]), base_ctx
        video = base_entry.get("video")
        if isinstance(video, dict) and type(video.get("frames")) is int and video["frames"] > 0:
            fps = float(video.get("fps") or FPS)
            return max(1, round(int(video["frames"]) * FPS / fps)), base_ctx
    is_fresh = rules.is_fresh(parsed, idx) if (parsed is not None and idx < len(parsed.boxes)) else (idx == 0 or bool(box.get("cut")))
    base_ctx = 0 if is_fresh else max(0, int(context_frames))
    rendered = rules.played_frames(parsed, idx) if (parsed is not None and idx < len(parsed.boxes)) else max(1, int(box.get("frames") or 107))
    return rendered, base_ctx


def _save_bridge_keyframe_png(rgb_array, timeline_idx: int, label: str, side: str) -> dict:
    temp_root = os.path.realpath(folder_paths.get_temp_directory())
    cache_dir = os.path.join(temp_root, "h3c_bridge_keyframes")
    os.makedirs(cache_dir, exist_ok=True)
    img = Image.fromarray(rgb_array, mode="RGB")
    buf = stdlib_io.BytesIO()
    img.save(buf, format="PNG")
    png_bytes = buf.getvalue()
    digest = hashlib.sha256(png_bytes).hexdigest()
    filename = f"bf_{digest[:24]}_f{timeline_idx}.png"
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
    return {
        "file": {"filename": filename, "subfolder": "h3c_bridge_keyframes", "type": "temp"},
        "path": dest,
        "sha256": digest,
        "label": label,
        "frame": int(timeline_idx),
        "side": side,
    }


def _extract_bridge_edge_keyframes(
    folder: str | None,
    manifest: dict | None,
    parsed,
    working: dict,
    idx: int,
    side: str,
    *,
    count: int = BRIDGE_EDGE_KEYFRAMES,
    bridge_mode: str = "insert",
    anchor_inset: int | None = None,
) -> tuple[list[dict], str]:
    """Extract closing (`side='before'`) or opening (`side='after'`) keyframes via pure PyAV,
    respecting `trim_in`, `trim_out`, `source_take`, `freeze`, and composited `stack@` videos."""
    if not folder or manifest is None:
        return [], ""
    box = working["boxes"][idx]
    box_id = str(box.get("id") or f"box{idx + 1}")
    base_resolved = _resolve_clip_base_entry(folder, parsed, working, manifest, idx)
    base_entry = base_resolved[1] if base_resolved is not None else None
    trim_in, trim_end, base_frames, freeze = _box_trim_bounds(parsed, working, idx, base_entry)

    video_path = None
    fps = float(FPS)
    range_start = 0
    range_end = 0
    used_stack = False
    source_note = ""

    if base_resolved is not None:
        base_dir, main_entry = base_resolved
        stack_entry = None
        if parsed is not None and 0 <= idx < len(parsed.boxes):
            active = stacks._active_patches(folder, parsed, manifest, idx, main_entry)
            has_visual_patches = any(
                p.get("kind") in ("ai_chunk", "keyframe_chunk", "take") and pe is not None
                for p, _, pe in active
            )
            clip_id = parsed.boxes[idx].id
            has_layers = clip_id in parsed.layers and bool(stacks._takes(folder, parsed, manifest, clip_id)[0])
            if freeze is None or has_visual_patches or has_layers:
                # Only reuse a stack whose source fingerprint matches the current timeline edits.
                stack_entry = stacks._compose_clip(folder, parsed, manifest, idx, main_entry, base_dir, 16, True, make=False)
                if stack_entry is None and (has_visual_patches or has_layers):
                    try:
                        built = stacks.ensure_clip_stack(folder, parsed, manifest, idx, crf=16, partial=True)
                    except av.error.FFmpegError as err:
                        raise ValueError(f"Could not composite clip {box_id!r} stack: {err}") from None
                    if isinstance(built, dict) and built.get("stack") == clip_id:
                        stack_entry = built

        if stack_entry is not None and isinstance(stack_entry.get("video"), dict) and stack_entry["video"].get("file"):
            cand = os.path.realpath(os.path.join(folder, stack_entry["video"]["file"]))
            if os.path.isfile(cand) and folder_paths.is_within_directory(folder, cand):
                video_path = cand
                fps = float(stack_entry["video"].get("fps") or FPS)
                vis = int(stack_entry.get("played") or stack_entry.get("frames") or max(1, trim_end - trim_in))
                range_start, range_end = 0, max(1, vis)
                used_stack = True
                source_note = "composited stack"

        if video_path is None and isinstance(main_entry.get("video"), dict) and main_entry["video"].get("file"):
            cand = os.path.realpath(os.path.join(base_dir, main_entry["video"]["file"]))
            if os.path.isfile(cand) and folder_paths.is_within_directory(folder, cand):
                video_path = cand
                fps = float(main_entry["video"].get("fps") or FPS)
                if isinstance(freeze, dict) and freeze.get("source_frame") is not None:
                    sf = max(0, int(freeze["source_frame"]))
                    range_start, range_end = sf, sf + 1
                    source_note = f"freeze frame {sf}"
                else:
                    v_frames = main_entry["video"].get("frames")
                    max_24 = max(1, round(int(v_frames) * FPS / fps)) if type(v_frames) is int and v_frames > 0 else trim_end
                    range_start = max(0, min(trim_in, max_24 - 1))
                    range_end = max(range_start + 1, min(trim_end, max_24))
                    if trim_in > 0 or trim_end < base_frames or box.get("source_take"):
                        source_note = f"trimmed/split take [{range_start}, {range_end})"
                    else:
                        source_note = "base segment"

    if video_path is None or range_end <= range_start:
        return [], ""

    span = range_end - range_start
    edge_window = min(span, FPS)
    if bridge_mode == "edit" and anchor_inset is not None:
        inset = max(1, int(anchor_inset))
        if side == "before":
            anchor = max(range_start, range_end - inset - 1)
            cands = [max(range_start, anchor - offset) for offset in range(max(0, count - 1), -1, -1)]
        else:
            anchor = min(range_end - 1, range_start + inset)
            cands = [min(range_end - 1, anchor + offset) for offset in range(max(1, count))]
        local_indices = sorted(set(cands))
    elif bridge_mode == "flf2va":
        if side == "before":
            anchor = range_end - 1
            win_start = max(range_start, range_end - edge_window)
            local_indices = story_backend._keyframe_indices(win_start, range_end, count)
            if anchor not in local_indices:
                local_indices = sorted(set([*local_indices[: max(0, count - 1)], anchor]))
        else:
            anchor = range_start
            win_end = min(range_end, range_start + edge_window)
            local_indices = story_backend._keyframe_indices(range_start, win_end, count)
            if anchor not in local_indices:
                local_indices = sorted(set([anchor, *local_indices[1:count]]))
    elif side == "before":
        win_start = max(range_start, range_end - edge_window)
        local_indices = story_backend._keyframe_indices(win_start, range_end, count)
    else:
        win_end = min(range_end, range_start + edge_window)
        local_indices = story_backend._keyframe_indices(range_start, win_end, count)

    video_indices = (
        local_indices
        if abs(fps - FPS) < 1e-3
        else [round(f * fps / FPS) for f in local_indices]
    )
    try:
        decoded = media.read_frames(video_path, video_indices)
    except av.error.FFmpegError as err:
        raise ValueError(f"Could not decode clip {box_id!r} video: {err}") from None

    side_title = "Before" if side == "before" else "After"
    edge_word = "closing" if side == "before" else "opening"
    items = []
    for local_idx, vid_idx in zip(local_indices, video_indices):
        display_frame = (trim_in + local_idx) if used_stack else local_idx
        label = f"{side_title} clip ({box_id}) {edge_word} frame {display_frame} ({display_frame / FPS:.2f}s)"
        items.append(_save_bridge_keyframe_png(decoded[vid_idx], display_frame, label, side))
    return items, source_note

