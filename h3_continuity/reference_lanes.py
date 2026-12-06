"""Auto-referenced pose/choreography (`@video1`) and face-expression (`@video2`) timeline lanes.

Pure Python at import time (no torch import at module top) so `h3_continuity.timeline` stays pure Python.
Video decoding loads lazily via PyAV + torch only when `slice_for_window` executes during render.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re

from .timing import FPS

KINDS = ("pose", "face", "previz")
RENDER_MODES = ("mannequin", "skeleton", "face_mesh", "video")
VIDEO_SLOT_RE = re.compile(r"^video[1-3]$")
IMAGE_SLOT_RE = re.compile(r"^image[1-9]\d*$")

_DEFAULT_PERFORMER_COLORS = ("cyan", "magenta", "yellow", "lime")


def _error(message: str) -> ValueError:
    return ValueError(f"H3 Timeline reference_lanes: {message}")


def validate(value) -> list[dict]:
    """Validate optional `reference_lanes` array on a Timeline JSON; return a clean independent copy."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise _error("must be a list")
    from . import timeline as rules

    seen_ids: set[str] = set()
    result: list[dict] = []
    for idx, raw in enumerate(value):
        if not isinstance(raw, dict):
            raise _error(f"item {idx + 1} must be an object")
        item_id = raw.get("id")
        if not isinstance(item_id, str) or not item_id.strip() or item_id in seen_ids:
            raise _error(f"item {idx + 1} id must be unique nonempty text")
        seen_ids.add(item_id)

        slot = raw.get("slot")
        if not isinstance(slot, str) or not VIDEO_SLOT_RE.fullmatch(slot):
            raise _error(f"item {item_id} slot must be video1, video2, or video3")

        kind = raw.get("kind", "face" if slot == "video2" else "pose")
        if kind not in KINDS:
            raise _error(f"item {item_id} kind must be one of {', '.join(KINDS)}")

        start = raw.get("start", 0)
        if type(start) is not int or start < 0:
            raise _error(f"item {item_id} start must be a nonnegative integer frame")

        frames = raw.get("frames")
        if type(frames) is not int or frames < 1:
            raise _error(f"item {item_id} frames must be a positive integer")

        source_start = raw.get("source_start", 0)
        if type(source_start) is not int or source_start < 0:
            raise _error(f"item {item_id} source_start must be a nonnegative integer frame")

        render_mode = raw.get("render_mode")
        if render_mode is None:
            render_mode = "face_mesh" if kind == "face" else "mannequin"
        if render_mode not in RENDER_MODES:
            raise _error(f"item {item_id} render_mode must be one of {', '.join(RENDER_MODES)}")

        file_desc = raw.get("file")
        if file_desc is not None:
            rules.audio_file(file_desc)

        auto_prompt = raw.get("auto_prompt", True)
        if type(auto_prompt) is not bool:
            raise _error(f"item {item_id} auto_prompt must be a boolean")

        enabled = raw.get("enabled", True)
        if type(enabled) is not bool:
            raise _error(f"item {item_id} enabled must be a boolean")

        label = raw.get("label", "")
        if not isinstance(label, str):
            raise _error(f"item {item_id} label must be text")

        raw_performers = raw.get("performers", [])
        if not isinstance(raw_performers, list):
            raise _error(f"item {item_id} performers must be a list")
        performers: list[dict] = []
        for p_idx, perf in enumerate(raw_performers):
            if not isinstance(perf, dict):
                raise _error(f"item {item_id} performers[{p_idx}] must be an object")
            p_slot = str(perf.get("slot") or perf.get("image_slot") or f"image{p_idx + 1}").lstrip("@")
            if not IMAGE_SLOT_RE.fullmatch(p_slot):
                raise _error(f"item {item_id} performers[{p_idx}] slot must be image1, image2, ...")
            color = str(perf.get("color") or _DEFAULT_PERFORMER_COLORS[p_idx % len(_DEFAULT_PERFORMER_COLORS)]).strip()
            p_label = str(perf.get("label") or "").strip()
            entry = {"slot": p_slot, "color": color}
            if p_label:
                entry["label"] = p_label
            performers.append(entry)

        cleaned = {
            "id": item_id,
            "slot": slot,
            "kind": kind,
            "start": start,
            "frames": frames,
            "source_start": source_start,
            "render_mode": render_mode,
            "auto_prompt": auto_prompt,
            "enabled": enabled,
            "label": label,
            "performers": performers,
        }
        if file_desc is not None:
            cleaned["file"] = copy.deepcopy(file_desc)
        if isinstance(raw.get("stage_spec"), dict):
            cleaned["stage_spec"] = copy.deepcopy(raw["stage_spec"])
        if isinstance(raw.get("face_spec"), dict):
            cleaned["face_spec"] = copy.deepcopy(raw["face_spec"])
        if isinstance(raw.get("expression_hint"), str) and raw["expression_hint"].strip():
            cleaned["expression_hint"] = raw["expression_hint"].strip()
        result.append(cleaned)
    return result


def box_frame_span(timeline, index: int) -> tuple[int, int]:
    """Return `(start_frame, end_frame)` of box `index` on the 24 fps timeline."""
    from . import timeline as rules

    start = round(rules.base_start(timeline, index) * FPS)
    count = rules.played_frames(timeline, index)
    return start, start + count


def overlapping(timeline, start_frame: int, count: int) -> dict[str, list[dict]]:
    """Return enabled reference_lanes clips overlapping `[start_frame, start_frame + count)`, grouped by slot."""
    lanes = getattr(timeline, "reference_lanes", None) or []
    if not lanes or count <= 0:
        return {}
    disabled = set(getattr(timeline, "disabled_refs", None) or ())
    end_frame = start_frame + count
    by_slot: dict[str, list[dict]] = {}
    for item in lanes:
        if not item.get("enabled", True):
            continue
        slot = item["slot"]
        if slot in disabled:
            continue
        c_start = int(item["start"])
        c_end = c_start + int(item["frames"])
        if c_end > start_frame and c_start < end_frame:
            by_slot.setdefault(slot, []).append(item)
    for items in by_slot.values():
        items.sort(key=lambda entry: (int(entry["start"]), entry["id"]))
    return by_slot


def has_active_face_lane(timeline, index: int) -> bool:
    """Return True when box `index` is overlapped by an enabled face reference lane (usually `@video2`)."""
    start, end = box_frame_span(timeline, index)
    by_slot = overlapping(timeline, start, end - start)
    for items in by_slot.values():
        if any(item.get("kind") == "face" for item in items):
            return True
    return False


def format_performer_mapping(performers: list[dict], *, noun: str = "mannequin") -> str:
    """Format color-to-@imageN mapping, e.g. `cyan mannequin = @image1, magenta mannequin = @image2`."""
    if not performers:
        return ""
    parts = []
    for perf in performers:
        color = perf.get("color", "cyan")
        slot = str(perf.get("slot") or "image1").lstrip("@")
        label = perf.get("label", "")
        desc = f"{color} {noun} = @{slot}" + (f" ({label})" if label else "")
        parts.append(desc)
    return ", ".join(parts)


def directive_for_item(item: dict, *, disabled_refs=()) -> str:
    """Generate a native MiniMax H3 reference-following directive for one reference lane item."""
    slot = item["slot"]
    tag = f"@{slot}"
    kind = item.get("kind", "pose")
    render_mode = item.get("render_mode", "mannequin")
    disabled = set(disabled_refs or ())
    performers = [
        p for p in (item.get("performers") or [])
        if str(p.get("slot") or "").lstrip("@") not in disabled
    ]

    if kind == "face" or render_mode == "face_mesh":
        hint = item.get("expression_hint", "")
        base = (
            f"Match the exact head motion, eyebrow articulation, eye gaze, and expressive lip movements "
            f"tracked by the 478-point color-coded facial landmark mesh in {tag}"
        )
        return f"{base} ({hint})." if hint else f"{base}."

    if render_mode == "mannequin":
        mapping = format_performer_mapping(performers, noun="mannequin")
        if mapping:
            return (
                f"Follow the exact full-body choreography, limb trajectories, camera framing, and spatial blocking "
                f"of the color-coded 3D mannequins in {tag} ({mapping})."
            )
        return (
            f"Follow the exact full-body choreography, limb trajectories, camera framing, and spatial blocking "
            f"of the 3D mannequin performer in {tag}."
        )

    if render_mode == "skeleton":
        mapping = format_performer_mapping(performers, noun="skeleton")
        anti_bleed = " Use the stick-figure guide strictly as an invisible motion blueprint; never draw glowing lines, bones, or wireframe markings on the performer's clothes or skin."
        if mapping:
            return (
                f"Follow the exact full-body choreography, arm and leg trajectories, hand gestures, and stance "
                f"of the color-coded skeletons in {tag} ({mapping}).{anti_bleed}"
            )
        return (
            f"Follow the exact full-body choreography, arm and leg trajectories, hand gestures, and stance "
            f"of the skeleton reference in {tag}.{anti_bleed}"
        )

    return f"Follow the motion, framing, and timing shown in {tag}."


def auto_prompt_text(timeline, index: int, existing_prompt: str = "") -> str:
    """Build auto-injected `@videoN` directives for overlapping reference lanes not already mentioned."""
    lanes = getattr(timeline, "reference_lanes", None) or []
    if not lanes:
        return ""
    start, end = box_frame_span(timeline, index)
    by_slot = overlapping(timeline, start, end - start)
    if not by_slot:
        return ""

    disabled = getattr(timeline, "disabled_refs", ()) or ()
    directives: list[str] = []
    for slot in sorted(by_slot.keys(), key=lambda s: int(s.replace("video", ""))):
        # Skip if the prompt already explicitly mentions this @videoN slot.
        if re.search(rf"(?<![\w@])@{re.escape(slot)}(?!\w)", existing_prompt or "", re.IGNORECASE):
            continue
        # Pick the item with the largest overlap on this slot whose auto_prompt is True.
        candidates = [item for item in by_slot[slot] if item.get("auto_prompt", True)]
        if not candidates:
            continue
        best = max(
            candidates,
            key=lambda item: max(0, min(end, int(item["start"]) + int(item["frames"])) - max(start, int(item["start"]))),
        )
        directives.append(directive_for_item(best, disabled_refs=disabled))
    return " ".join(directives)


def fingerprint_for_box(timeline, index: int, context: int = 39) -> list[dict]:
    """Stable per-box layout_key contribution for overlapping reference lane clips actually used by box `index`."""
    lanes = getattr(timeline, "reference_lanes", None) or []
    if not lanes:
        return []
    from . import timeline as rules

    used_slots = set(rules.box_slots(timeline, index, context).video_inputs)
    if not used_slots:
        return []
    win_start, win_count = rules.video_window(timeline, index, context)
    by_slot = overlapping(timeline, win_start, win_count)
    if not by_slot:
        return []
    records: list[dict] = []
    for slot in sorted(by_slot.keys()):
        if slot not in used_slots:
            continue
        for item in by_slot[slot]:
            c_start = int(item["start"])
            c_end = c_start + int(item["frames"])
            ov_start = max(win_start, c_start)
            ov_end = min(win_start + win_count, c_end)
            src_off = int(item.get("source_start", 0)) + (ov_start - c_start)
            records.append({
                "slot": slot,
                "kind": item.get("kind"),
                "render_mode": item.get("render_mode"),
                "file": item.get("file"),
                "dst_offset": ov_start - win_start,
                "src_offset": src_off,
                "count": ov_end - ov_start,
                "window_count": win_count,
                "performers": item.get("performers") or [],
                **({"expression_hint": item["expression_hint"]} if item.get("expression_hint") else {}),
            })
    return records


def _decode_video_frames_24fps(path: str):
    """Decode an MP4/MOV/WebM video into `[T, H, W, 3]` float32 CPU tensor normalized to 24 fps CFR."""
    import av
    import numpy as np
    import torch

    frames_rgb = []
    src_fps = FPS
    with av.open(path, mode="r") as container:
        stream = next((s for s in container.streams if s.type == "video"), None)
        if stream is None:
            raise ValueError(f"H3 Timeline reference_lanes: no video stream in {os.path.basename(path)}")
        if stream.average_rate:
            src_fps = float(stream.average_rate)
        elif stream.base_rate:
            src_fps = float(stream.base_rate)
        for frame in container.decode(stream):
            frames_rgb.append(frame.to_ndarray(format="rgb24"))

    if not frames_rgb:
        raise ValueError(f"H3 Timeline reference_lanes: video has 0 frames: {os.path.basename(path)}")

    arr = np.stack(frames_rgb, axis=0).astype(np.float32) / 255.0
    tensor = torch.from_numpy(arr).contiguous()
    if abs(src_fps - FPS) > 0.25 and tensor.shape[0] > 1:
        target_count = max(1, int(round(tensor.shape[0] * FPS / src_fps)))
        indices = torch.linspace(0, tensor.shape[0] - 1, steps=target_count).round().long().clamp(0, tensor.shape[0] - 1)
        tensor = tensor[indices].contiguous()
    return tensor


def _load_lane_video(file_desc: dict, cache: dict | None):
    from . import studio_pictures

    path = studio_pictures.path(file_desc)
    if path is None or not os.path.isfile(path):
        raise ValueError(
            f"H3 Timeline reference_lanes: missing reference video file {file_desc.get('filename', '?')!r}"
        )
    stat = os.stat(path)
    key = ("ref_lane_video", path, stat.st_mtime_ns, stat.st_size)
    if cache is not None and key in cache:
        return cache[key]
    tensor = _decode_video_frames_24fps(path)
    if cache is not None:
        cache[key] = tensor
    return tensor


def slice_for_window(timeline, start_frame: int, count: int, cache: dict | None = None, *, slots=None) -> dict:
    """Return `{slot: [count, H, W, 3] float32 tensor}` for every enabled reference lane overlapping the window.

    When `slots` is provided, only slices those requested video slots (so a continuation box never pulls in
    an earlier box's pose/face lane from its carry prefix when it does not use that slot).
    Uncovered leading/trailing/gap frames hold the nearest valid reference frame instead of flashing pure black.
    """
    by_slot = overlapping(timeline, start_frame, count)
    if not by_slot:
        return {}
    allowed = set(slots) if slots is not None else None
    import torch
    import torch.nn.functional as F

    result = {}
    win_end = start_frame + count
    for slot, items in by_slot.items():
        if allowed is not None and slot not in allowed:
            continue
        file_items = [item for item in items if item.get("file")]
        if not file_items:
            continue
        first_vid = _load_lane_video(file_items[0]["file"], cache)
        _, h, w, c = first_vid.shape
        canvas = torch.zeros((count, h, w, c), dtype=torch.float32)
        covered = torch.zeros(count, dtype=torch.bool)
        for idx, item in enumerate(file_items):
            vid = first_vid if idx == 0 else _load_lane_video(item["file"], cache)
            if vid.shape[1] != h or vid.shape[2] != w:
                vid = (
                    F.interpolate(vid.permute(0, 3, 1, 2), size=(h, w), mode="bilinear", align_corners=False)
                    .permute(0, 2, 3, 1)
                    .clamp(0.0, 1.0)
                )
            c_start = int(item["start"])
            c_end = c_start + int(item["frames"])
            ov_start = max(start_frame, c_start)
            ov_end = min(win_end, c_end)
            if ov_end <= ov_start:
                continue
            src_start = int(item.get("source_start", 0)) + (ov_start - c_start)
            take = ov_end - ov_start
            dst_off = ov_start - start_frame
            # Clamp gracefully to last frame if source video is slightly shorter than the lane span.
            src_indices = torch.arange(src_start, src_start + take, dtype=torch.long).clamp(0, vid.shape[0] - 1)
            canvas[dst_off:dst_off + take] = vid[src_indices]
            covered[dst_off:dst_off + take] = True
        if covered.any() and not covered.all():
            covered_idx = torch.nonzero(covered, as_tuple=False).flatten()
            first_cov = int(covered_idx[0].item())
            if first_cov > 0:
                canvas[:first_cov] = canvas[first_cov].unsqueeze(0)
            last_seen = first_cov
            for f_i in range(first_cov + 1, count):
                if bool(covered[f_i].item()):
                    last_seen = f_i
                else:
                    canvas[f_i] = canvas[last_seen]
        result[slot] = canvas.contiguous()
    return result


def digest_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
