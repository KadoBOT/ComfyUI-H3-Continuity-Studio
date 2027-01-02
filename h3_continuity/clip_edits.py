"""Shared pure-Python clip-annotation rebasing for trim, speed retiming, reverse, and freeze commits.

Contains zero imports of ComfyUI, torch, numpy, folder_paths, or av so it can be reused identically
across server-side batch commits (`studio_batches.py`), offline unit tests, and `mcp_adapter`.
Mirrors `rebaseAfterLengthChange` in `web/h3c_timeline_model.mjs` 1:1.
"""

from __future__ import annotations

import copy
import math
from typing import Any, Callable

from . import patches

DEFAULT_CLIP_SPEED = 1.0
MIN_CLIP_SPEED = 0.25
MAX_CLIP_SPEED = 4.0

DEFAULT_COLOR_GRADE: dict[str, Any] = {
    "exposure": 0.0,
    "contrast": 1.0,
    "saturation": 1.0,
    "temperature": 0.0,
    "tint": 0.0,
    "lift": [0.0, 0.0, 0.0],
    "gamma": [1.0, 1.0, 1.0],
    "gain": [1.0, 1.0, 1.0],
    "lut_name": None,
    "lut_intensity": 1.0,
    "enabled": True,
}

COLOR_GRADE_SCALAR_RANGES: dict[str, tuple[float, float]] = {
    "exposure": (-4.0, 4.0),
    "contrast": (0.0, 3.0),
    "saturation": (0.0, 3.0),
    "temperature": (-1.0, 1.0),
    "tint": (-1.0, 1.0),
    "lut_intensity": (0.0, 1.0),
}

COLOR_GRADE_RGB_RANGES: dict[str, tuple[float, float]] = {
    "lift": (-1.0, 1.0),
    "gamma": (0.1, 4.0),
    "gain": (0.0, 4.0),
}

_GRADE_EPS = 1e-6


def _is_int(value: Any) -> bool:
    return type(value) is int


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and type(value) is not bool and math.isfinite(value)


def validate_lut_name(raw: Any, label: str = "lut_name") -> str | None:
    """Validate a `.cube` LUT filename, rejecting path traversal and unsafe characters."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError(f"{label} must be a string or null")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise ValueError(f"{label} must not contain control characters")
    name = raw.strip()
    if not name:
        return None
    if "/" in name or "\\" in name or ".." in name or ":" in name:
        raise ValueError(f"{label} must be a plain .cube filename without path separators, ':', or '..'")
    if name in (".", "..") or name.startswith("."):
        raise ValueError(f"{label} must not start with '.'")
    if not name.lower().endswith(".cube"):
        raise ValueError(f"{label} must end with '.cube'")
    if len(name) > 255:
        raise ValueError(f"{label} is too long")
    return name


def _normalize_rgb_triplet(raw: Any, default: list[float], bounds: tuple[float, float], label: str) -> list[float]:
    if raw is None:
        return list(default)
    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        raise ValueError(f"{label} must be a 3-element [r, g, b] list")
    lo, hi = bounds
    out: list[float] = []
    for idx, item in enumerate(raw):
        if not _is_finite_number(item):
            raise ValueError(f"{label}[{idx}] must be a finite number")
        val = float(item)
        if val < lo or val > hi:
            raise ValueError(f"{label}[{idx}] must be between {lo} and {hi}")
        out.append(round(val, 6))
    return out


def normalize_color_grade(raw: Any, label: str = "color_grade") -> dict[str, Any] | None:
    """Validate and canonicalize a per-clip `color_grade` dict, returning None when omitted."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"{label} must be a JSON object")
    unknown = set(raw.keys()) - set(DEFAULT_COLOR_GRADE.keys())
    if unknown:
        raise ValueError(f"{label} has unknown fields: {', '.join(sorted(unknown))}")

    result: dict[str, Any] = {}
    for key, (lo, hi) in COLOR_GRADE_SCALAR_RANGES.items():
        val = raw.get(key, DEFAULT_COLOR_GRADE[key])
        if val is None:
            val = DEFAULT_COLOR_GRADE[key]
        if not _is_finite_number(val):
            raise ValueError(f"{label}.{key} must be a finite number")
        fval = float(val)
        if fval < lo or fval > hi:
            raise ValueError(f"{label}.{key} must be between {lo} and {hi}")
        result[key] = round(fval, 6)

    for key, bounds in COLOR_GRADE_RGB_RANGES.items():
        result[key] = _normalize_rgb_triplet(raw.get(key), DEFAULT_COLOR_GRADE[key], bounds, f"{label}.{key}")

    result["lut_name"] = validate_lut_name(raw.get("lut_name"), f"{label}.lut_name")

    enabled = raw.get("enabled", True)
    if enabled is None:
        enabled = True
    if type(enabled) is not bool:
        raise ValueError(f"{label}.enabled must be true or false")
    result["enabled"] = enabled
    return result


def is_color_grade_active(grade: dict[str, Any] | None) -> bool:
    """Return True when `grade` is enabled and has any non-identity primary adjustment or LUT."""
    if not isinstance(grade, dict):
        return False
    if grade.get("enabled", True) is False:
        return False
    for key in ("exposure", "contrast", "saturation", "temperature", "tint"):
        val = grade.get(key, DEFAULT_COLOR_GRADE[key])
        if _is_finite_number(val) and abs(float(val) - float(DEFAULT_COLOR_GRADE[key])) > _GRADE_EPS:
            return True
    for key in ("lift", "gamma", "gain"):
        vec = grade.get(key)
        default_vec = DEFAULT_COLOR_GRADE[key]
        if isinstance(vec, (list, tuple)) and len(vec) == 3:
            if any(_is_finite_number(v) and abs(float(v) - d) > _GRADE_EPS for v, d in zip(vec, default_vec)):
                return True
    lut_name = grade.get("lut_name")
    lut_intensity = grade.get("lut_intensity", 1.0)
    if isinstance(lut_name, str) and lut_name.strip() and _is_finite_number(lut_intensity) and float(lut_intensity) > _GRADE_EPS:
        return True
    return False


def has_primary_grade_adjustments(grade: dict[str, Any] | None) -> bool:
    """Return True when `grade` is enabled and has non-identity primary controls (excluding LUT)."""
    if not isinstance(grade, dict) or grade.get("enabled", True) is False:
        return False
    for key in ("exposure", "contrast", "saturation", "temperature", "tint"):
        val = grade.get(key, DEFAULT_COLOR_GRADE[key])
        if _is_finite_number(val) and abs(float(val) - float(DEFAULT_COLOR_GRADE[key])) > _GRADE_EPS:
            return True
    for key in ("lift", "gamma", "gain"):
        vec = grade.get(key)
        default_vec = DEFAULT_COLOR_GRADE[key]
        if isinstance(vec, (list, tuple)) and len(vec) == 3:
            if any(_is_finite_number(v) and abs(float(v) - d) > _GRADE_EPS for v, d in zip(vec, default_vec)):
                return True
    return False


def normalize_look_lut(raw: Any, label: str = "look_lut") -> dict[str, Any] | None:
    """Validate and canonicalize optional sequence-level `look_lut` (string filename or dict)."""
    if raw is None:
        return None
    if isinstance(raw, str):
        lut_name = validate_lut_name(raw, label)
        if lut_name is None:
            return None
        return {"lut_name": lut_name, "lut_intensity": 1.0, "enabled": True}
    if not isinstance(raw, dict):
        raise ValueError(f"{label} must be a .cube filename string or JSON object")
    unknown = set(raw.keys()) - {"lut_name", "lut_intensity", "enabled"}
    if unknown:
        raise ValueError(f"{label} has unknown fields: {', '.join(sorted(unknown))}")
    lut_name = validate_lut_name(raw.get("lut_name"), f"{label}.lut_name")
    if lut_name is None:
        return None
    raw_int = raw.get("lut_intensity", 1.0)
    if raw_int is None:
        raw_int = 1.0
    if not _is_finite_number(raw_int):
        raise ValueError(f"{label}.lut_intensity must be a finite number")
    intensity = float(raw_int)
    if intensity < 0.0 or intensity > 1.0:
        raise ValueError(f"{label}.lut_intensity must be between 0.0 and 1.0")
    enabled = raw.get("enabled", True)
    if enabled is None:
        enabled = True
    if type(enabled) is not bool:
        raise ValueError(f"{label}.enabled must be true or false")
    return {"lut_name": lut_name, "lut_intensity": round(intensity, 6), "enabled": enabled}


def is_look_lut_active(look_lut: dict[str, Any] | None) -> bool:
    """Return True when a sequence-level `look_lut` is enabled and has non-zero intensity."""
    if not isinstance(look_lut, dict):
        return False
    if look_lut.get("enabled", True) is False:
        return False
    name = look_lut.get("lut_name")
    intensity = look_lut.get("lut_intensity", 1.0)
    return isinstance(name, str) and bool(name.strip()) and _is_finite_number(intensity) and float(intensity) > _GRADE_EPS


def retimed_frames(trimmed_frames: int, speed: float) -> int:
    """Output frame count for `trimmed_frames` at constant `speed` (half-up rounding matching JS)."""
    if trimmed_frames <= 0:
        return 0
    rate = float(speed)
    if rate == 1.0:
        return int(trimmed_frames)
    return max(1, math.floor(trimmed_frames / rate + 0.5))


def box_speed(box: dict[str, Any]) -> float:
    """Effective constant playback speed for raw `box` dict (1.0 for freeze clips or unset/invalid)."""
    if not isinstance(box, dict) or isinstance(box.get("freeze"), dict):
        return DEFAULT_CLIP_SPEED
    raw_speed = box.get("speed")
    if _is_finite_number(raw_speed):
        speed = float(raw_speed)
        if MIN_CLIP_SPEED <= speed <= MAX_CLIP_SPEED:
            return speed
    return DEFAULT_CLIP_SPEED


def box_retimed_frames(trimmed_frames: int, box: dict[str, Any]) -> int:
    """Retimed visible frame count for `trimmed_frames` on `box` (unretimed for freeze clips or speed=1.0)."""
    if trimmed_frames <= 0:
        return 0
    if isinstance(box, dict) and isinstance(box.get("freeze"), dict):
        return int(trimmed_frames)
    return retimed_frames(trimmed_frames, box_speed(box))


def _shift_non_first_previews(previews: Any, shift: int) -> None:
    for preview in previews or ():
        if not isinstance(preview, dict) or not _is_int(preview.get("frame")):
            continue
        target = preview.get("target") if isinstance(preview.get("target"), dict) else None
        is_first = (target is not None and target.get("kind") == "first") or (target is None and preview.get("shot") == 1)
        if not is_first:
            preview["frame"] += shift


def shift_head_coordinates(tl: dict[str, Any], box: dict[str, Any], shift: int) -> None:
    """Shift all clip-local frame indices on `box` (and cross-box/bible refs targeting `box`) by `+shift`."""
    if not _is_int(shift) or shift <= 0 or not isinstance(box, dict):
        return
    for patch in box.get("patches") or ():
        if not isinstance(patch, dict):
            continue
        for key in ("in_frame", "out_frame", "snapped_start", "snapped_end", "guide_frame"):
            if _is_int(patch.get(key)):
                patch[key] += shift
        raw_guides = patch.get("keyframe_guides")
        if isinstance(raw_guides, list):
            for guide in raw_guides:
                if isinstance(guide, dict) and _is_int(guide.get("frame")):
                    guide["frame"] += shift
        spatial_mask = patch.get("spatial_mask")
        if isinstance(spatial_mask, dict) and isinstance(spatial_mask.get("keyframes"), list):
            for kf in spatial_mask["keyframes"]:
                if isinstance(kf, dict) and _is_int(kf.get("frame")):
                    kf["frame"] += shift
        raw_vboxes = patch.get("visual_boxes")
        if isinstance(raw_vboxes, list):
            for vbox in raw_vboxes:
                if isinstance(vbox, dict) and isinstance(vbox.get("keyframes"), list):
                    for kf in vbox["keyframes"]:
                        if isinstance(kf, dict) and _is_int(kf.get("frame")):
                            kf["frame"] += shift
    switch = box.get("switch")
    if isinstance(switch, dict) and isinstance(switch.get("cuts"), list):
        for cut in switch["cuts"]:
            if isinstance(cut, dict) and _is_int(cut.get("at")):
                cut["at"] += shift
    for change in box.get("plate_changes") or ():
        if isinstance(change, dict) and _is_int(change.get("frame")):
            change["frame"] += shift
    _shift_non_first_previews(box.get("previews"), shift)
    for layer in box.get("layers") or ():
        if isinstance(layer, dict):
            _shift_non_first_previews(layer.get("previews"), shift)
    box_id = box.get("id")
    if isinstance(box_id, str) and box_id and isinstance(tl, dict):
        for other in tl.get("boxes") or ():
            if not isinstance(other, dict):
                continue
            for mem in other.get("memories") or ():
                if isinstance(mem, dict) and mem.get("box") == box_id and _is_int(mem.get("frame")):
                    mem["frame"] += shift
            for layer in other.get("layers") or ():
                if not isinstance(layer, dict):
                    continue
                for mem in layer.get("memories") or ():
                    if isinstance(mem, dict) and mem.get("box") == box_id and _is_int(mem.get("frame")):
                        mem["frame"] += shift
        bible = tl.get("bible")
        if isinstance(bible, dict):
            for entity in bible.get("entities") or ():
                if not isinstance(entity, dict):
                    continue
                for pin in entity.get("pins") or ():
                    if isinstance(pin, dict) and pin.get("box") == box_id and _is_int(pin.get("frame")):
                        pin["frame"] += shift


def _rebase_keyframe_guides(
    patch_copy: dict[str, Any],
    keep_in: int,
    keep_out: int,
    shift: int = 0,
    *,
    fallback_guide_frame: int | None = None,
    map_frame: Callable[[int], int] | None = None,
) -> None:
    def _map(frame: int) -> int:
        return map_frame(frame) if map_frame is not None else frame - shift

    raw_guides = patch_copy.get("keyframe_guides")
    if isinstance(raw_guides, list):
        kept: list[dict[str, Any]] = []
        seen: set[int] = set()
        for entry in raw_guides:
            if not isinstance(entry, dict) or not _is_int(entry.get("frame")):
                continue
            frame = entry["frame"]
            if keep_in <= frame < keep_out:
                next_frame = _map(frame)
                if next_frame in seen:
                    continue
                seen.add(next_frame)
                kept.append({**copy.deepcopy(entry), "frame": next_frame})
        kept.sort(key=lambda g: g["frame"])
        patch_copy["keyframe_guides"] = kept
        if kept:
            patch_copy["guide_frame"] = kept[0]["frame"]
            patch_copy["keyframe_image"] = copy.deepcopy(kept[0].get("image")) if kept[0].get("image") else None
        else:
            patch_copy.pop("guide_frame", None)
            patch_copy["keyframe_image"] = None
    elif patch_copy.get("kind") == "keyframe_chunk":
        effective_guide = patch_copy.get("guide_frame")
        if effective_guide is None:
            effective_guide = fallback_guide_frame if fallback_guide_frame is not None else patch_copy.get("in_frame")
        if _is_int(effective_guide) and keep_in <= effective_guide < keep_out:
            patch_copy["guide_frame"] = _map(effective_guide)
        else:
            patch_copy.pop("guide_frame", None)
            patch_copy["keyframe_image"] = None
    elif patch_copy.get("guide_frame") is not None:
        gf = patch_copy["guide_frame"]
        if _is_int(gf) and keep_in <= gf < keep_out:
            patch_copy["guide_frame"] = _map(gf)
        else:
            patch_copy.pop("guide_frame", None)


def rebase_clip_annotations(
    box: dict[str, Any],
    *,
    trim_in: int,
    trim_out: int | None,
    new_frames: int,
    fresh: bool,
    speed: float = DEFAULT_CLIP_SPEED,
    reverse: bool = False,
    is_freeze: bool = False,
) -> None:
    """Rebase all frame-indexed annotations on `box` in place after trim/retime/freeze commit.

    Inverts `_source_frame_time` from `h3_continuity/stacks.py` for trim, constant-speed scaling,
    and reverse playback, updating `patches` (including `keyframe_guides`, `guide_frame`,
    `spatial_mask.keyframes`, and `visual_boxes`), `previews`, `plate_changes`, and `switch.cuts`.
    """
    t_in = trim_in if _is_int(trim_in) and trim_in > 0 else 0
    eff_speed = (
        DEFAULT_CLIP_SPEED
        if is_freeze
        else (float(speed) if _is_finite_number(speed) and float(speed) > 0 else DEFAULT_CLIP_SPEED)
    )
    eff_reverse = False if is_freeze else bool(reverse)
    retimed = (not is_freeze) and (abs(eff_speed - DEFAULT_CLIP_SPEED) > 1e-6 or eff_reverse)

    if _is_int(trim_out):
        eff_trim_out = max(t_in + 1, trim_out)
    elif not retimed:
        eff_trim_out = t_in + max(1, new_frames)
    else:
        eff_trim_out = t_in + max(1, math.floor(new_frames * eff_speed + 0.5))

    trimmed = max(1, eff_trim_out - t_in)
    visible = trimmed if not retimed else retimed_frames(trimmed, eff_speed)
    max_local = max(0, new_frames - (1 if fresh else 0))

    def map_boundary(src_edge: int) -> int:
        if not retimed:
            return src_edge - t_in
        local = trimmed - (src_edge - t_in) if eff_reverse else (src_edge - t_in)
        return math.floor(local / eff_speed + 0.5)

    def map_point(src_frame: int | float) -> int | float:
        if not retimed:
            return src_frame - t_in
        local = (src_frame - t_in) + 0.5
        if eff_reverse:
            local = trimmed - local
        mapped = math.floor(local / eff_speed)
        return max(0, min(visible - 1, mapped))

    if isinstance(box.get("patches"), list):
        kept_patches: list[dict[str, Any]] = []
        for raw in box["patches"]:
            if not isinstance(raw, dict) or raw.get("kind") == "take":
                continue
            raw_in = raw["in_frame"]
            raw_out = raw["out_frame"]
            clip_in = max(t_in, raw_in)
            clip_out = min(eff_trim_out, raw_out)
            if clip_in >= clip_out:
                continue

            edge_a = map_boundary(clip_in)
            edge_b = map_boundary(clip_out)
            raw_out_in, raw_out_out = (edge_b, edge_a) if eff_reverse else (edge_a, edge_b)
            out_in = max(0, min(new_frames, raw_out_in))
            out_out = max(0, min(new_frames, raw_out_out))
            if out_in >= out_out:
                continue

            if not retimed:
                keep_src_in = out_in + t_in
                keep_src_out = out_out + t_in
                patch_map_frame: Callable[[int], int] | None = None
            else:
                if raw_out_in == out_in and raw_out_out == out_out:
                    keep_src_in = clip_in
                    keep_src_out = clip_out
                elif not eff_reverse:
                    src_end = t_in + math.floor(out_out * eff_speed + 0.5)
                    keep_src_in = clip_in
                    keep_src_out = max(clip_in + 1, min(clip_out, src_end))
                else:
                    src_start = eff_trim_out - math.floor(out_out * eff_speed + 0.5)
                    keep_src_in = min(clip_out - 1, max(clip_in, src_start))
                    keep_src_out = clip_out

                def _make_patch_mapper(lo: int, hi: int) -> Callable[[int], int]:
                    return lambda f: max(lo, min(hi, int(map_point(f))))

                patch_map_frame = _make_patch_mapper(out_in, out_out - 1)

            copied = {
                **raw,
                "in_frame": out_in,
                "out_frame": out_out,
                "snapped_start": None,
                "snapped_end": None,
            }
            _rebase_keyframe_guides(
                copied,
                keep_src_in,
                keep_src_out,
                t_in,
                fallback_guide_frame=raw_in,
                map_frame=patch_map_frame,
            )
            if isinstance(copied.get("spatial_mask"), dict):
                patches.rebase_spatial_mask_keyframes(
                    copied,
                    keep_src_in,
                    keep_src_out,
                    t_in,
                    map_frame=patch_map_frame,
                    reverse=eff_reverse,
                )
            if isinstance(copied.get("visual_boxes"), list):
                patches.rebase_visual_boxes(
                    copied,
                    keep_src_in,
                    keep_src_out,
                    t_in,
                    map_frame=patch_map_frame,
                    reverse=eff_reverse,
                )
            kept_patches.append(copied)
        if eff_reverse and len(kept_patches) > 1:
            ordered_patches = sorted(kept_patches, key=lambda p: (p["in_frame"], p["out_frame"]))
            has_overlap = any(
                ordered_patches[i]["out_frame"] > ordered_patches[i + 1]["in_frame"]
                for i in range(len(ordered_patches) - 1)
            )
            if not has_overlap:
                kept_patches = ordered_patches
        if kept_patches:
            box["patches"] = kept_patches
        else:
            box.pop("patches", None)

    if isinstance(box.get("previews"), list):
        kept_previews: list[Any] = []
        for item in box["previews"]:
            if isinstance(item, dict) and _is_finite_number(item.get("frame")):
                src_frame = item["frame"]
                if not retimed:
                    if trim_out is not None and src_frame > eff_trim_out - (1 if fresh else 0):
                        continue
                    next_frame = src_frame - t_in
                else:
                    if src_frame < t_in:
                        continue
                    if fresh:
                        if src_frame >= eff_trim_out:
                            continue
                        next_frame = map_point(src_frame)
                    else:
                        if src_frame > eff_trim_out:
                            continue
                        if src_frame == eff_trim_out:
                            next_frame = 0 if eff_reverse else visible
                        else:
                            next_frame = map_point(src_frame)
                if next_frame < 0 or next_frame > max_local:
                    continue
                kept_previews.append({**item, "frame": next_frame})
            else:
                kept_previews.append(item)
        if kept_previews:
            box["previews"] = kept_previews
        else:
            box.pop("previews", None)

    if isinstance(box.get("plate_changes"), list):
        at_zero: dict[Any, dict[str, Any]] = {}
        later_by_key: dict[tuple[Any, int | float], dict[str, Any]] = {}
        if eff_reverse:
            by_slot: dict[Any, list[dict[str, Any]]] = {}
            for change in sorted(box["plate_changes"], key=lambda item: item["frame"]):
                if change["frame"] >= eff_trim_out:
                    continue
                by_slot.setdefault(change["slot"], []).append(change)
            for slot, entries in by_slot.items():
                initial: dict[str, Any] | None = None
                inside_by_frame: dict[int | float, dict[str, Any]] = {}
                for entry in entries:
                    if entry["frame"] <= t_in:
                        initial = entry
                    else:
                        inside_by_frame[entry["frame"]] = entry
                segments: list[tuple[int | float, dict[str, Any]]] = []
                if initial is not None:
                    segments.append((t_in, initial))
                for src_f in sorted(inside_by_frame):
                    segments.append((src_f, inside_by_frame[src_f]))
                if not segments:
                    continue
                at_zero[slot] = {**segments[-1][1], "frame": 0}
                for idx in range(len(segments) - 2, -1, -1):
                    src_last = segments[idx + 1][0] - 1
                    next_frame = map_point(src_last)
                    if next_frame <= 0:
                        at_zero[slot] = {**segments[idx][1], "frame": 0}
                    elif next_frame <= max_local:
                        later_by_key[(slot, next_frame)] = {**segments[idx][1], "frame": next_frame}
        else:
            for change in sorted(box["plate_changes"], key=lambda item: item["frame"]):
                src_frame = change["frame"]
                slot = change["slot"]
                if not retimed:
                    if trim_out is not None and src_frame > eff_trim_out - (1 if fresh else 0):
                        continue
                    next_frame = src_frame - t_in
                else:
                    if src_frame < t_in:
                        at_zero[slot] = {**change, "frame": 0}
                        continue
                    if src_frame >= eff_trim_out:
                        continue
                    next_frame = map_point(src_frame)
                if next_frame <= 0:
                    at_zero[slot] = {**change, "frame": 0}
                elif next_frame <= max_local:
                    later_by_key[(slot, next_frame)] = {**change, "frame": next_frame}
        kept_changes = sorted([*at_zero.values(), *later_by_key.values()], key=lambda item: item["frame"])
        if kept_changes:
            box["plate_changes"] = kept_changes
        else:
            box.pop("plate_changes", None)

    switch = box.get("switch")
    if isinstance(switch, dict) and isinstance(switch.get("cuts"), list):
        fade_raw = switch.get("fade")
        fade = fade_raw if _is_int(fade_raw) and fade_raw > 0 else 0
        before_fade = fade // 2
        after_fade = math.ceil(fade / 2)
        min_at = 1 + before_fade
        max_at = min(new_frames - 1, new_frames - after_fade)
        base_video = box.get("id") if isinstance(box.get("id"), str) else None

        src_cuts = sorted(
            (cut for cut in switch["cuts"] if isinstance(cut, dict) and _is_int(cut.get("at"))),
            key=lambda cut: cut["at"],
        )
        candidates: list[tuple[int, Any, dict[str, Any]]] = []
        src_screen = base_video
        for cut in src_cuts:
            src_at = cut["at"]
            cut_to = cut.get("to")
            prev_video = src_screen
            if cut_to is not None:
                src_screen = cut_to
            if src_at <= t_in or src_at >= eff_trim_out:
                continue
            next_at = map_boundary(src_at)
            target_to = prev_video if eff_reverse else cut_to
            candidates.append((next_at, target_to, cut))

        candidates.sort(key=lambda item: item[0])
        kept_cuts: list[dict[str, Any]] = []
        out_screen = base_video
        last_at: int | None = None
        for next_at, target_to, raw_cut in candidates:
            if next_at < min_at or next_at > max_at:
                continue
            if last_at is not None and (next_at <= last_at or next_at - last_at < fade):
                continue
            if out_screen is not None and target_to is not None and target_to == out_screen:
                continue
            entry = {**raw_cut, "at": next_at}
            if target_to is not None:
                entry["to"] = target_to
            kept_cuts.append(entry)
            if target_to is not None:
                out_screen = target_to
            last_at = next_at
        switch["cuts"] = kept_cuts
