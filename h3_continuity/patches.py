"""Non-destructive clip edits (`clip-edits-1`): exact 17-frame zero-VAE patch window math,
patch schema validation, staleness checks, and two-tier flatten eligibility. Pure Python, no torch."""

import copy
import math
import re
from dataclasses import dataclass

from . import timing, visual_boxes
from .timing import AUDIO_TICKS_PER_SECOND, FPS, GRID_STEP

FEATURE = "clip-edits-1"
GRID_BASE = 5
MAX_FRAMES = 362
MAX_FADE = 12
MAX_MASK_FEATHER_PX = 128
MAX_MASK_DILATION_PX = 128
MAX_SEED = 2**64 - 1

PATCH_KINDS = ("ai_chunk", "take", "audio_patch", "keyframe_chunk")
EXIT_MODES = ("keep_ending", "continue_to_end")
VISUAL_AUDIO_MODES = ("keep_original", "regenerate")
AUDIO_PATCH_MODES = ("mute", "duck", "ai_audio_only")
REF_MODES = ("video_ref", "no_video_ref")
SEED_MODES = ("fixed", "randomize")


@dataclass
class PatchWindow:
    prefix_start_l: int
    edit_start_l: int
    edit_end_l: int
    suffix_end_l: int
    total_l: int
    context_frames: int
    output_start_l: int
    output_end_l: int
    ref_start_l: int
    ref_frames: int
    snapped_start: int
    snapped_end: int
    has_prefix_pin: bool
    has_suffix_pin: bool
    is_full_clip: bool


@dataclass
class AudioPatchWindow:
    in_tick: int
    out_tick: int
    rel_in_tick: int
    rel_out_tick: int
    output_start_l: int
    output_end_l: int
    run_frames: int
    is_full_clip: bool


@dataclass
class FlattenEligibility:
    mode: str
    reason: str
    needs_audio_vae: bool
    blocked: bool = False


def _is_int(value) -> bool:
    return type(value) is int


def _is_number(value) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def compute_window(
    rendered_frames: int,
    context_frames: int,
    in_frame: int,
    out_frame: int,
    exit_mode: str,
    max_frames: int = MAX_FRAMES,
    carry_budget: int = 39,
) -> PatchWindow:
    """Compute exact zero-VAE-reencode 17-frame grid coordinates in saved-run latent space.

    `rendered_frames` is the saved latent's generated frame count so `total_l = context_frames + rendered_frames`
    is on the H3 `17T + 5` latent grid even on `exact=True` clips.
    """
    for name, value in (
        ("rendered_frames", rendered_frames),
        ("context_frames", context_frames),
        ("in_frame", in_frame),
        ("out_frame", out_frame),
        ("max_frames", max_frames),
        ("carry_budget", carry_budget),
    ):
        if not _is_int(value):
            raise ValueError(f"{name} must be an integer")
    if rendered_frames <= 0:
        raise ValueError("rendered_frames must be positive")
    if context_frames < 0:
        raise ValueError("context_frames must be nonnegative")
    if not 0 <= in_frame < out_frame <= rendered_frames:
        raise ValueError(f"patch range [{in_frame}, {out_frame}) is outside [0, {rendered_frames})")
    if exit_mode not in EXIT_MODES:
        raise ValueError(f"exit_mode must be one of {EXIT_MODES!r}")
    if max_frames < GRID_BASE:
        raise ValueError(f"max_frames must be at least {GRID_BASE}")
    if carry_budget < GRID_BASE:
        raise ValueError(f"carry_budget must be at least {GRID_BASE}")

    total_l = context_frames + rendered_frames
    if total_l < GRID_BASE:
        raise ValueError(f"total frames ({total_l}) must be at least {GRID_BASE}")
    in_l = context_frames + in_frame
    out_l = context_frames + out_frame
    carry = max(GRID_BASE, ((carry_budget - GRID_BASE) // GRID_STEP) * GRID_STEP + GRID_BASE)

    if in_l < GRID_BASE:
        prefix_start_l = edit_start_l = 0
        c_len = 0
        has_prefix = False
    else:
        edit_start_l = ((in_l - GRID_BASE) // GRID_STEP) * GRID_STEP + GRID_BASE
        c_len = min(carry, edit_start_l)
        prefix_start_l = edit_start_l - c_len  # guaranteed 0 mod 17
        has_prefix = True

    if exit_mode == "continue_to_end" or (total_l - out_l) < GRID_BASE:
        edit_end_l = suffix_end_l = total_l
        e_len = 0
        has_suffix = False
    else:
        min_edit = (GRID_STEP - GRID_BASE) if has_prefix else GRID_STEP
        edit_end_l = max(edit_start_l + min_edit, ((out_l + GRID_STEP - 1) // GRID_STEP) * GRID_STEP)
        if total_l - edit_end_l < GRID_BASE:
            edit_end_l = suffix_end_l = total_l
            e_len = 0
            has_suffix = False
        else:
            e_len = min(carry, ((total_l - edit_end_l - GRID_BASE) // GRID_STEP) * GRID_STEP + GRID_BASE)
            suffix_end_l = edit_end_l + e_len
            has_suffix = True

    is_full_clip = total_l <= max_frames
    if not is_full_clip:
        # Shrink carry pins in 17-frame steps (down to minimum 5f) if needed to stay within max_frames.
        while (suffix_end_l - prefix_start_l) > max_frames:
            shrunk = False
            if has_suffix and e_len >= GRID_BASE + GRID_STEP and (not has_prefix or e_len >= c_len):
                e_len -= GRID_STEP
                suffix_end_l = edit_end_l + e_len
                shrunk = True
            elif has_prefix and c_len >= GRID_BASE + GRID_STEP:
                c_len -= GRID_STEP
                prefix_start_l = edit_start_l - c_len
                shrunk = True
            if not shrunk:
                break
        if (suffix_end_l - prefix_start_l) > max_frames:
            raise ValueError(
                f"Patch window ({suffix_end_l - prefix_start_l} frames) exceeds max_frames ({max_frames})"
            )

    output_start_l, output_end_l = (0, total_l) if is_full_clip else (prefix_start_l, suffix_end_l)

    # <Video 1> reference slice: 17k + 5 covering [edit_start_l, edit_end_l) within [0, total_l],
    # preferring ref_start_l % 17 == 0 for zero-VAE-reencode latent slicing.
    ref_start_l = (edit_start_l // GRID_STEP) * GRID_STEP
    needed = max(GRID_BASE, edit_end_l - ref_start_l)
    ref_frames = GRID_STEP * max(0, math.ceil((needed - GRID_BASE) / GRID_STEP)) + GRID_BASE
    if ref_start_l + ref_frames > total_l:
        if ref_frames <= total_l:
            ref_start_l = total_l - ref_frames
        else:
            ref_start_l = 0
            ref_frames = max(GRID_BASE, ((total_l - GRID_BASE) // GRID_STEP) * GRID_STEP + GRID_BASE)

    snapped_start = max(0, edit_start_l - context_frames)
    snapped_end = min(rendered_frames, edit_end_l - context_frames)

    return PatchWindow(
        prefix_start_l=prefix_start_l,
        edit_start_l=edit_start_l,
        edit_end_l=edit_end_l,
        suffix_end_l=suffix_end_l,
        total_l=total_l,
        context_frames=context_frames,
        output_start_l=output_start_l,
        output_end_l=output_end_l,
        ref_start_l=ref_start_l,
        ref_frames=ref_frames,
        snapped_start=snapped_start,
        snapped_end=snapped_end,
        has_prefix_pin=has_prefix,
        has_suffix_pin=has_suffix,
        is_full_clip=is_full_clip,
    )


def compute_audio_tick_window(
    rendered_frames: int,
    context_frames: int,
    in_frame: int,
    out_frame: int,
    total_audio_ticks: int,
    max_frames: int = MAX_FRAMES,
) -> AudioPatchWindow:
    """Compute 40 Hz audio latent tick bounds (and 17f-aligned window for >max_frames clips)."""
    for name, value in (
        ("rendered_frames", rendered_frames),
        ("context_frames", context_frames),
        ("in_frame", in_frame),
        ("out_frame", out_frame),
        ("total_audio_ticks", total_audio_ticks),
        ("max_frames", max_frames),
    ):
        if not _is_int(value):
            raise ValueError(f"{name} must be an integer")
    if rendered_frames <= 0:
        raise ValueError("rendered_frames must be positive")
    if context_frames < 0:
        raise ValueError("context_frames must be nonnegative")
    if not 0 <= in_frame < out_frame <= rendered_frames:
        raise ValueError(f"patch range [{in_frame}, {out_frame}) is outside [0, {rendered_frames})")
    if total_audio_ticks <= 0:
        raise ValueError("total_audio_ticks must be positive")
    if max_frames < GRID_BASE:
        raise ValueError(f"max_frames must be at least {GRID_BASE}")

    total_l = context_frames + rendered_frames
    in_l = context_frames + in_frame
    out_l = context_frames + out_frame
    in_tick = max(0, min(math.floor(in_l * AUDIO_TICKS_PER_SECOND / FPS), total_audio_ticks - 1))
    out_tick = max(in_tick + 1, min(math.ceil(out_l * AUDIO_TICKS_PER_SECOND / FPS), total_audio_ticks))
    if total_l <= max_frames:
        return AudioPatchWindow(in_tick, out_tick, in_tick, out_tick, 0, total_l, total_l, True)

    output_start_l = (in_l // GRID_STEP) * GRID_STEP
    output_end_l = min(
        total_l,
        max(
            output_start_l + GRID_BASE,
            ((max(out_l - GRID_BASE, 0) + GRID_STEP - 1) // GRID_STEP) * GRID_STEP + GRID_BASE,
        ),
    )
    run_frames = output_end_l - output_start_l
    if run_frames > max_frames:
        raise ValueError(f"Audio patch span ({run_frames}f) exceeds max_frames ({max_frames})")

    def _window_ticks(start_l: int, frames: int) -> tuple[int, int]:
        w_ticks = timing.ticks_for_frames(frames)
        b_tick = max(0, min(round(start_l * AUDIO_TICKS_PER_SECOND / FPS), max(0, total_audio_ticks - w_ticks)))
        return b_tick, w_ticks

    base_tick, win_ticks = _window_ticks(output_start_l, run_frames)
    if in_tick < base_tick and output_start_l >= GRID_STEP and (output_end_l - (output_start_l - GRID_STEP)) <= max_frames:
        output_start_l -= GRID_STEP
        run_frames = output_end_l - output_start_l
        base_tick, win_ticks = _window_ticks(output_start_l, run_frames)
    if out_tick > base_tick + win_ticks:
        if output_end_l + GRID_STEP <= total_l and ((output_end_l + GRID_STEP) - output_start_l) <= max_frames:
            output_end_l += GRID_STEP
            run_frames = output_end_l - output_start_l
            base_tick, win_ticks = _window_ticks(output_start_l, run_frames)
        elif output_start_l >= GRID_STEP and (output_end_l - (output_start_l - GRID_STEP)) <= max_frames:
            output_start_l -= GRID_STEP
            run_frames = output_end_l - output_start_l
            base_tick, win_ticks = _window_ticks(output_start_l, run_frames)

    if in_tick < base_tick or out_tick > base_tick + win_ticks:
        if run_frames + GRID_STEP > max_frames:
            raise ValueError(f"Audio patch span ({run_frames + GRID_STEP}f) exceeds max_frames ({max_frames})")
        raise ValueError(
            f"Audio patch tick span [{in_tick}, {out_tick}) cannot be covered by window "
            f"[{base_tick}, {base_tick + win_ticks}) within total_audio_ticks ({total_audio_ticks})"
        )

    rel_in = max(0, min(in_tick - base_tick, win_ticks - 1))
    rel_out = max(rel_in + 1, min(out_tick - base_tick, win_ticks))
    return AudioPatchWindow(in_tick, out_tick, rel_in, rel_out, output_start_l, output_end_l, run_frames, False)


def compute_keyframe_guide_index(context_frames: int, guide_frame: int, window: PatchWindow) -> int:
    """Resolve clip-local `guide_frame` to the sampler-local `MiniMaxH3AddGuide` frame index."""
    if not _is_int(context_frames) or context_frames < 0:
        raise ValueError("context_frames must be a nonnegative integer")
    if not _is_int(guide_frame) or guide_frame < 0:
        raise ValueError("guide_frame must be a nonnegative integer")
    if not isinstance(window, PatchWindow):
        raise ValueError("window must be a PatchWindow")
    if context_frames != window.context_frames:
        raise ValueError(
            f"context_frames ({context_frames}) does not match PatchWindow.context_frames ({window.context_frames})"
        )
    idx = (context_frames + guide_frame) - window.output_start_l
    edit_start_rel = window.edit_start_l - window.output_start_l
    edit_end_rel = window.edit_end_l - window.output_start_l
    if not (edit_start_rel <= idx < edit_end_rel):
        raise ValueError(
            f"Keyframe guide frame {guide_frame} resolves to index {idx}, "
            f"outside editable window span [{edit_start_rel}, {edit_end_rel})"
        )
    return idx


def _validate_keyframe_image(patch_id: str, image) -> dict:
    if not isinstance(image, dict):
        raise ValueError(f"patch {patch_id!r} keyframe_image must be an object")
    from . import timeline as rules

    raw_subfolder = image.get("subfolder")
    if (
        image.get("type") == "output"
        and isinstance(raw_subfolder, str)
        and not raw_subfolder.startswith(("/", "\\"))
        and raw_subfolder.strip("/\\") == "h3_previews"
    ):
        normalized = copy.deepcopy(image)
        normalized["subfolder"] = "h3_previews"
        rules.preview_file(normalized)
        return normalized
    rules.picture_file(image)
    subfolder = image.get("subfolder", "")
    if (
        subfolder.startswith(("/", "\\"))
        or ":" in subfolder
        or "\x00" in subfolder
        or ".." in re.split(r"[\\/]", subfolder)
    ):
        raise ValueError(f"patch {patch_id!r} keyframe_image subfolder must stay inside its ComfyUI folder")
    return copy.deepcopy(image)


def _parse_keyframe_guides(patch_id: str, item: dict, in_frame: int, out_frame: int) -> tuple[list[dict], int | None, dict | None]:
    """Validate and normalize `keyframe_guides` for a `keyframe_chunk` patch.

    Returns `(keyframe_guides, guide_frame, keyframe_image)` where `keyframe_guides`
    is sorted in ascending `frame` order and `guide_frame` / `keyframe_image` mirror
    the first guide entry for backward compatibility.
    """
    raw_guides = item.get("keyframe_guides")
    if raw_guides is not None:
        if not isinstance(raw_guides, list):
            raise ValueError(f"patch {patch_id!r} keyframe_guides must be a list")
        normalized: list[dict] = []
        seen_frames: set[int] = set()
        for idx, entry in enumerate(raw_guides):
            if not isinstance(entry, dict):
                raise ValueError(f"patch {patch_id!r} keyframe_guides[{idx}] must be an object")
            frame = entry.get("frame")
            if not _is_int(frame):
                raise ValueError(f"patch {patch_id!r} keyframe_guides[{idx}].frame must be a whole number")
            if not in_frame <= frame < out_frame:
                raise ValueError(
                    f"patch {patch_id!r} keyframe_guides[{idx}].frame ({frame}) must be within [{in_frame}, {out_frame})"
                )
            if frame in seen_frames:
                raise ValueError(f"patch {patch_id!r} keyframe_guides contains duplicate frame {frame}")
            seen_frames.add(frame)
            raw_img = entry.get("image")
            image = _validate_keyframe_image(patch_id, raw_img) if raw_img is not None else None
            raw_prompt = entry.get("retouch_prompt")
            if raw_prompt is None:
                retouch_prompt = ""
            elif isinstance(raw_prompt, str):
                retouch_prompt = raw_prompt
            else:
                raise ValueError(f"patch {patch_id!r} keyframe_guides[{idx}].retouch_prompt must be text")
            normalized.append({
                "frame": frame,
                "image": image,
                "retouch_prompt": retouch_prompt,
            })
        normalized.sort(key=lambda g: g["frame"])
        if normalized:
            primary = normalized[0]
            return normalized, primary["frame"], copy.deepcopy(primary["image"])
        return [], in_frame, None

    raw_image = item.get("keyframe_image")
    if raw_image is None:
        raw_image = item.get("guide_image")
    keyframe_image = _validate_keyframe_image(patch_id, raw_image) if raw_image is not None else None
    raw_guide_frame = item.get("guide_frame")
    if raw_guide_frame is None:
        guide_frame = in_frame
    else:
        if not _is_int(raw_guide_frame):
            raise ValueError(f"patch {patch_id!r} guide_frame must be a whole number")
        if not in_frame <= raw_guide_frame < out_frame:
            raise ValueError(
                f"patch {patch_id!r} guide_frame ({raw_guide_frame}) must be within [{in_frame}, {out_frame})"
            )
        guide_frame = raw_guide_frame
    raw_retouch = item.get("retouch_prompt")
    if raw_retouch is None:
        retouch_prompt = ""
    elif isinstance(raw_retouch, str):
        retouch_prompt = raw_retouch
    else:
        raise ValueError(f"patch {patch_id!r} retouch_prompt must be text")
    guides = [{
        "frame": guide_frame,
        "image": copy.deepcopy(keyframe_image),
        "retouch_prompt": retouch_prompt,
    }]
    return guides, guide_frame, keyframe_image


def _validate_spatial_mask_file(patch_id: str, raw_file, label: str = "spatial_mask.file") -> dict:
    if not isinstance(raw_file, dict):
        raise ValueError(f"patch {patch_id!r} {label} must be an object")
    from . import timeline as rules

    raw_subfolder = raw_file.get("subfolder")
    if (
        raw_file.get("type") == "output"
        and isinstance(raw_subfolder, str)
        and not raw_subfolder.startswith(("/", "\\"))
        and raw_subfolder.strip("/\\") == "h3_previews"
    ):
        normalized_file = copy.deepcopy(raw_file)
        normalized_file["subfolder"] = "h3_previews"
        rules.preview_file(normalized_file)
    else:
        rules.picture_file(raw_file)
        subfolder = raw_file.get("subfolder", "")
        if (
            subfolder.startswith(("/", "\\"))
            or ":" in subfolder
            or "\x00" in subfolder
            or ".." in re.split(r"[\\/]", subfolder)
        ):
            raise ValueError(f"patch {patch_id!r} {label} subfolder must stay inside its ComfyUI folder")
        filename = str(raw_file.get("filename", ""))
        if not filename.lower().endswith(".png"):
            raise ValueError(f"patch {patch_id!r} {label} must be a PNG image")
        normalized_file = copy.deepcopy(raw_file)
    return normalized_file


def _validate_spatial_mask(
    patch_id: str,
    raw_mask,
    *,
    in_frame: int | None = None,
    out_frame: int | None = None,
    limit: int | None = None,
) -> dict:
    if not isinstance(raw_mask, dict):
        raise ValueError(f"patch {patch_id!r} spatial_mask must be an object")
    normalized_file = _validate_spatial_mask_file(patch_id, raw_mask.get("file"), "spatial_mask.file")

    raw_feather = raw_mask.get("feather_px", 0)
    if raw_feather is None:
        feather_px = 0
    else:
        if not _is_number(raw_feather):
            raise ValueError(f"patch {patch_id!r} spatial_mask.feather_px must be a number from 0 to {MAX_MASK_FEATHER_PX}")
        feather_val = float(raw_feather)
        if not 0.0 <= feather_val <= float(MAX_MASK_FEATHER_PX):
            raise ValueError(f"patch {patch_id!r} spatial_mask.feather_px must be between 0 and {MAX_MASK_FEATHER_PX}")
        feather_px = int(feather_val) if feather_val.is_integer() else feather_val

    raw_dilation = raw_mask.get("dilation_px")
    dilation_px = None
    if raw_dilation is not None:
        if not _is_number(raw_dilation):
            raise ValueError(
                f"patch {patch_id!r} spatial_mask.dilation_px must be a number from 0 to {MAX_MASK_DILATION_PX}"
            )
        dilation_val = float(raw_dilation)
        if not 0.0 <= dilation_val <= float(MAX_MASK_DILATION_PX):
            raise ValueError(
                f"patch {patch_id!r} spatial_mask.dilation_px must be between 0 and {MAX_MASK_DILATION_PX}"
            )
        dilation_px = int(dilation_val) if dilation_val.is_integer() else dilation_val

    raw_invert = raw_mask.get("invert", False)
    if raw_invert is None:
        invert = False
    elif type(raw_invert) is not bool:
        raise ValueError(f"patch {patch_id!r} spatial_mask.invert must be true or false")
    else:
        invert = raw_invert

    raw_bbox = raw_mask.get("bbox")
    if raw_bbox is None:
        bbox = None
    else:
        if not isinstance(raw_bbox, (list, tuple)) or len(raw_bbox) != 4:
            raise ValueError(f"patch {patch_id!r} spatial_mask.bbox must be a 4-element [x, y, w, h] list")
        if any(not _is_number(v) for v in raw_bbox):
            raise ValueError(f"patch {patch_id!r} spatial_mask.bbox coordinates must be finite numbers")
        bx, by, bw, bh = (float(v) for v in raw_bbox)
        if not (0.0 <= bx <= 1.0 and 0.0 <= by <= 1.0 and bw > 0.0 and bh > 0.0 and bx + bw <= 1.0 + 1e-6 and by + bh <= 1.0 + 1e-6):
            raise ValueError(f"patch {patch_id!r} spatial_mask.bbox must be normalized within [0, 1]")
        bbox = [bx, by, bw, bh]

    raw_keyframes = raw_mask.get("keyframes")
    keyframes = None
    if raw_keyframes is not None:
        if not isinstance(raw_keyframes, list):
            raise ValueError(f"patch {patch_id!r} spatial_mask.keyframes must be a list")
        normalized_kfs: list[dict] = []
        seen_frames: set[int] = set()
        for idx, entry in enumerate(raw_keyframes):
            if not isinstance(entry, dict):
                raise ValueError(f"patch {patch_id!r} spatial_mask.keyframes[{idx}] must be an object")
            kf_frame = entry.get("frame")
            if not _is_int(kf_frame):
                raise ValueError(f"patch {patch_id!r} spatial_mask.keyframes[{idx}].frame must be a whole number")
            if kf_frame < 0:
                raise ValueError(f"patch {patch_id!r} spatial_mask.keyframes[{idx}].frame ({kf_frame}) must be >= 0")
            if in_frame is not None and out_frame is not None and not (in_frame <= kf_frame < out_frame):
                raise ValueError(
                    f"patch {patch_id!r} spatial_mask.keyframes[{idx}].frame ({kf_frame}) "
                    f"must be within [{in_frame}, {out_frame})"
                )
            if limit is not None and kf_frame >= limit:
                raise ValueError(
                    f"patch {patch_id!r} spatial_mask.keyframes[{idx}].frame ({kf_frame}) "
                    f"exceeds clip frames ({limit})"
                )
            if kf_frame in seen_frames:
                raise ValueError(f"patch {patch_id!r} spatial_mask.keyframes contains duplicate frame {kf_frame}")
            seen_frames.add(kf_frame)

            kf_norm: dict = {"frame": kf_frame}
            for field, default, positive_only in (
                ("tx", 0.0, False),
                ("ty", 0.0, False),
                ("sx", 1.0, True),
                ("sy", 1.0, True),
                ("rot_deg", 0.0, False),
            ):
                raw_val = entry.get(field)
                if raw_val is None:
                    val = default
                else:
                    if not _is_number(raw_val):
                        raise ValueError(
                            f"patch {patch_id!r} spatial_mask.keyframes[{idx}].{field} must be a finite number"
                        )
                    val = float(raw_val)
                    if positive_only and val <= 0.0:
                        raise ValueError(
                            f"patch {patch_id!r} spatial_mask.keyframes[{idx}].{field} must be > 0"
                        )
                kf_norm[field] = val

            raw_kf_file = entry.get("file")
            if raw_kf_file is not None:
                kf_norm["file"] = _validate_spatial_mask_file(
                    patch_id, raw_kf_file, f"spatial_mask.keyframes[{idx}].file"
                )
            normalized_kfs.append(kf_norm)

        normalized_kfs.sort(key=lambda kf: kf["frame"])
        if normalized_kfs:
            keyframes = normalized_kfs

    result = {
        "file": normalized_file,
        "feather_px": feather_px,
        "invert": invert,
    }
    if dilation_px is not None:
        result["dilation_px"] = dilation_px
    if bbox is not None:
        result["bbox"] = bbox
    if keyframes is not None:
        result["keyframes"] = keyframes
    return result


def resolve_spatial_mask_at_frame(
    spatial_mask: dict,
    frame: float | None = None,
    *,
    ordered_keyframes: list[dict] | tuple[dict, ...] | None = None,
) -> dict:
    """Resolve the active mask file and interpolated affine transform at clip-local `frame`.

    Returns `{file, tx, ty, sx, sy, rot_deg}`. Static masks (without `keyframes`) return the
    base `file` with identity transform. Keyframed masks linearly interpolate `(tx, ty, sx, sy, rot_deg)`,
    clamp outside `[first.frame, last.frame]`, and hold-forward any keyframe override `file`.
    Callers evaluating many frames in a loop may pass pre-sorted `ordered_keyframes` to avoid
    re-sorting on every call.
    """
    base_file = spatial_mask["file"]
    if ordered_keyframes is not None:
        ordered = ordered_keyframes
        if not ordered:
            return {
                "file": base_file,
                "tx": 0.0,
                "ty": 0.0,
                "sx": 1.0,
                "sy": 1.0,
                "rot_deg": 0.0,
            }
    else:
        keyframes = spatial_mask.get("keyframes")
        if not keyframes:
            return {
                "file": base_file,
                "tx": 0.0,
                "ty": 0.0,
                "sx": 1.0,
                "sy": 1.0,
                "rot_deg": 0.0,
            }
        ordered = sorted(keyframes, key=lambda kf: kf["frame"])
    f = float(ordered[0]["frame"]) if frame is None else float(frame)

    def _kf_num(kf: dict, field: str, default: float) -> float:
        raw = kf.get(field)
        return float(raw) if _is_number(raw) else default

    def _active_file_up_to(idx: int) -> dict:
        for i in range(idx, -1, -1):
            override = ordered[i].get("file")
            if isinstance(override, dict):
                return override
        return base_file

    if f <= float(ordered[0]["frame"]):
        kf = ordered[0]
        return {
            "file": _active_file_up_to(0),
            "tx": _kf_num(kf, "tx", 0.0),
            "ty": _kf_num(kf, "ty", 0.0),
            "sx": _kf_num(kf, "sx", 1.0),
            "sy": _kf_num(kf, "sy", 1.0),
            "rot_deg": _kf_num(kf, "rot_deg", 0.0),
        }
    if f >= float(ordered[-1]["frame"]):
        last_idx = len(ordered) - 1
        kf = ordered[last_idx]
        return {
            "file": _active_file_up_to(last_idx),
            "tx": _kf_num(kf, "tx", 0.0),
            "ty": _kf_num(kf, "ty", 0.0),
            "sx": _kf_num(kf, "sx", 1.0),
            "sy": _kf_num(kf, "sy", 1.0),
            "rot_deg": _kf_num(kf, "rot_deg", 0.0),
        }

    for i in range(len(ordered) - 1):
        kf_a = ordered[i]
        kf_b = ordered[i + 1]
        fa = float(kf_a["frame"])
        fb = float(kf_b["frame"])
        if fa <= f <= fb:
            if f == fb:
                return {
                    "file": _active_file_up_to(i + 1),
                    "tx": _kf_num(kf_b, "tx", 0.0),
                    "ty": _kf_num(kf_b, "ty", 0.0),
                    "sx": _kf_num(kf_b, "sx", 1.0),
                    "sy": _kf_num(kf_b, "sy", 1.0),
                    "rot_deg": _kf_num(kf_b, "rot_deg", 0.0),
                }
            span = fb - fa
            t = 0.0 if span <= 0.0 else (f - fa) / span
            tx_a, tx_b = _kf_num(kf_a, "tx", 0.0), _kf_num(kf_b, "tx", 0.0)
            ty_a, ty_b = _kf_num(kf_a, "ty", 0.0), _kf_num(kf_b, "ty", 0.0)
            sx_a, sx_b = _kf_num(kf_a, "sx", 1.0), _kf_num(kf_b, "sx", 1.0)
            sy_a, sy_b = _kf_num(kf_a, "sy", 1.0), _kf_num(kf_b, "sy", 1.0)
            rot_a, rot_b = _kf_num(kf_a, "rot_deg", 0.0), _kf_num(kf_b, "rot_deg", 0.0)
            return {
                "file": _active_file_up_to(i),
                "tx": tx_a + t * (tx_b - tx_a),
                "ty": ty_a + t * (ty_b - ty_a),
                "sx": sx_a + t * (sx_b - sx_a),
                "sy": sy_a + t * (sy_b - sy_a),
                "rot_deg": rot_a + t * (rot_b - rot_a),
            }

    return {
        "file": base_file,
        "tx": 0.0,
        "ty": 0.0,
        "sx": 1.0,
        "sy": 1.0,
        "rot_deg": 0.0,
    }


def _same_spatial_mask_file(a, b) -> bool:
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    a_sub = "" if a.get("subfolder") is None else a.get("subfolder")
    b_sub = "" if b.get("subfolder") is None else b.get("subfolder")
    a_type = "output" if a.get("type") is None else a.get("type")
    b_type = "output" if b.get("type") is None else b.get("type")
    return a.get("filename") == b.get("filename") and a_sub == b_sub and a_type == b_type


def rebase_spatial_mask_keyframes(
    patch_copy: dict,
    keep_in: int,
    keep_out: int,
    shift: int = 0,
    *,
    map_frame=None,
    reverse: bool = False,
) -> None:
    """Rebase `patch_copy["spatial_mask"]["keyframes"]` onto `[keep_in, keep_out)` shifted by `-shift`.

    Matches `rebaseSpatialMaskKeyframes` in `web/h3c_timeline_model.mjs`: filters valid integer
    keyframes, interpolates boundary keyframes at `keep_in` and `keep_out - 1` when keyframes
    existed outside the kept window, preserves override `file` hold-forward semantics (inverting
    transitions when `reverse` is True or `map_frame` reverses frame order), shifts remaining
    frame indices by `-shift` (or `map_frame`), and drops `keyframes` when empty.
    """
    if not isinstance(patch_copy, dict):
        return
    mask = patch_copy.get("spatial_mask")
    if not isinstance(mask, dict):
        return
    raw_keyframes = mask.get("keyframes")
    if not isinstance(raw_keyframes, list) or not raw_keyframes:
        return
    if not _is_int(keep_in) or not _is_int(keep_out) or keep_out <= keep_in:
        return

    orig_kfs = sorted(
        (kf for kf in raw_keyframes if isinstance(kf, dict) and _is_int(kf.get("frame"))),
        key=lambda kf: kf["frame"],
    )
    next_mask = copy.deepcopy(mask)
    if not orig_kfs:
        next_mask.pop("keyframes", None)
        patch_copy["spatial_mask"] = next_mask
        return

    last_keep_frame = keep_out - 1
    is_reversed = bool(reverse) or (
        map_frame is not None and last_keep_frame > keep_in and map_frame(keep_in) > map_frame(last_keep_frame)
    )
    has_before = any(kf["frame"] < keep_in for kf in orig_kfs)
    has_after = any(kf["frame"] >= keep_out for kf in orig_kfs)

    kept_by_frame: dict[int, dict] = {}
    for kf in orig_kfs:
        frame = kf["frame"]
        if keep_in <= frame < keep_out and frame not in kept_by_frame:
            kept_by_frame[frame] = copy.deepcopy(kf)

    base_file = mask.get("file")
    can_resolve = isinstance(base_file, dict)
    resolved_mask = {**mask, "keyframes": orig_kfs} if can_resolve else None

    if has_before and can_resolve:
        resolved_start = resolve_spatial_mask_at_frame(resolved_mask, keep_in)
        resolved_start_file = resolved_start.get("file")
        has_override_file = isinstance(resolved_start_file, dict) and not _same_spatial_mask_file(
            resolved_start_file, base_file
        )
        existing = kept_by_frame.get(keep_in)
        if existing is not None:
            if not isinstance(existing.get("file"), dict) and has_override_file:
                existing["file"] = copy.deepcopy(resolved_start_file)
        else:
            start_entry = {
                "frame": keep_in,
                "tx": resolved_start["tx"],
                "ty": resolved_start["ty"],
                "sx": resolved_start["sx"],
                "sy": resolved_start["sy"],
                "rot_deg": resolved_start["rot_deg"],
            }
            if has_override_file:
                start_entry["file"] = copy.deepcopy(resolved_start_file)
            kept_by_frame[keep_in] = start_entry

    if has_after and last_keep_frame not in kept_by_frame and can_resolve:
        resolved_end = resolve_spatial_mask_at_frame(resolved_mask, last_keep_frame)
        resolved_end_file = resolved_end.get("file")
        had_earlier = len(kept_by_frame) > 0
        end_entry = {
            "frame": last_keep_frame,
            "tx": resolved_end["tx"],
            "ty": resolved_end["ty"],
            "sx": resolved_end["sx"],
            "sy": resolved_end["sy"],
            "rot_deg": resolved_end["rot_deg"],
        }
        if (
            not had_earlier
            and isinstance(resolved_end_file, dict)
            and not _same_spatial_mask_file(resolved_end_file, base_file)
        ):
            end_entry["file"] = copy.deepcopy(resolved_end_file)
        kept_by_frame[last_keep_frame] = end_entry

    if is_reversed and can_resolve:
        src_kfs = sorted(kept_by_frame.values(), key=lambda kf: kf["frame"])
        src_files = [resolve_spatial_mask_at_frame(resolved_mask, kf["frame"]).get("file") for kf in src_kfs]
        rev_entries: dict[int, tuple[dict, dict | None]] = {}
        for kf, active_file in zip(src_kfs, src_files):
            clean_kf = {k: v for k, v in kf.items() if k != "file"}
            rev_entries[kf["frame"]] = (clean_kf, active_file)
        for idx in range(1, len(src_kfs)):
            if not _same_spatial_mask_file(src_files[idx], src_files[idx - 1]):
                trans_frame = src_kfs[idx]["frame"] - 1
                if trans_frame >= keep_in and trans_frame not in rev_entries:
                    res = resolve_spatial_mask_at_frame(resolved_mask, trans_frame)
                    trans_kf = {
                        "frame": trans_frame,
                        "tx": res["tx"],
                        "ty": res["ty"],
                        "sx": res["sx"],
                        "sy": res["sy"],
                        "rot_deg": res["rot_deg"],
                    }
                    rev_entries[trans_frame] = (trans_kf, src_files[idx - 1])
        by_mapped_rev: dict[int, tuple[dict, dict | None]] = {}
        for src_frame in sorted(rev_entries, reverse=True):
            kf_base, active_file = rev_entries[src_frame]
            next_frame = map_frame(src_frame) if map_frame is not None else src_frame - shift
            if next_frame not in by_mapped_rev:
                by_mapped_rev[next_frame] = ({**kf_base, "frame": next_frame}, active_file)
        rebased: list[dict] = []
        prev_file = base_file
        for next_frame in sorted(by_mapped_rev):
            kf_out, active_file = by_mapped_rev[next_frame]
            if isinstance(active_file, dict) and not _same_spatial_mask_file(active_file, prev_file):
                kf_out["file"] = copy.deepcopy(active_file)
                prev_file = active_file
            rebased.append(kf_out)
    else:
        by_mapped: dict[int, dict] = {}
        ordered_src = sorted(kept_by_frame.values(), key=lambda kf: kf["frame"], reverse=is_reversed)
        for kf in ordered_src:
            next_frame = map_frame(kf["frame"]) if map_frame is not None else kf["frame"] - shift
            if next_frame not in by_mapped:
                by_mapped[next_frame] = {**kf, "frame": next_frame}
        rebased = sorted(by_mapped.values(), key=lambda kf: kf["frame"])

    if rebased:
        next_mask["keyframes"] = rebased
    else:
        next_mask.pop("keyframes", None)
    patch_copy["spatial_mask"] = next_mask


def rebase_visual_boxes(
    patch_copy: dict,
    keep_in: int,
    keep_out: int,
    shift: int = 0,
    *,
    map_frame=None,
    reverse: bool = False,
) -> None:
    """Rebase `patch_copy["visual_boxes"]` onto `[keep_in, keep_out)` shifted by `-shift` (or `map_frame`)."""
    if not isinstance(patch_copy, dict):
        return
    raw_boxes = patch_copy.get("visual_boxes")
    if not isinstance(raw_boxes, list) or not raw_boxes:
        return
    if not _is_int(keep_in) or not _is_int(keep_out) or keep_out <= keep_in:
        return
    rebased = visual_boxes.rebase_visual_boxes_for_range(
        raw_boxes, keep_in, keep_out, shift=shift, map_frame=map_frame, reverse=reverse
    )
    patch_copy["visual_boxes"] = rebased
    has_change = isinstance(rebased, list) and any(
        isinstance(b, dict) and b.get("intent") == "change" for b in rebased
    )
    if not has_change and patch_copy.get("lock_to_boxes"):
        patch_copy["lock_to_boxes"] = False


def parse_patches(raw_box: dict, *, rendered_frames: int | None = None) -> list[dict]:
    """Validate and normalize `raw_box["patches"]`.

    Drops any persisted `active_take` key (authoritative truth lives in `manifest["patches"]`),
    normalizes legacy `"preserve_source"` audio_mode to `"keep_original"`, and validates frame bounds.
    """
    if not isinstance(raw_box, dict):
        raise ValueError("box must be a JSON object")
    raw_patches = raw_box.get("patches")
    if raw_patches is None:
        return []
    if not isinstance(raw_patches, list):
        raise ValueError("patches must be a list")

    if rendered_frames is not None:
        if not _is_int(rendered_frames) or rendered_frames < 1:
            raise ValueError("rendered_frames must be a positive integer")
        limit = rendered_frames
    elif raw_box.get("frames") is not None:
        if not _is_number(raw_box["frames"]):
            raise ValueError("box frames must be a number")
        limit = round(raw_box["frames"])
    elif raw_box.get("seconds") is not None:
        if not _is_number(raw_box["seconds"]):
            raise ValueError("box seconds must be a number")
        limit = round(raw_box["seconds"] * FPS)
    else:
        limit = None

    parsed = []
    seen_ids = set()
    for index, item in enumerate(raw_patches, 1):
        if not isinstance(item, dict):
            raise ValueError(f"patch {index} must be a JSON object")
        patch_id = item.get("id")
        if not isinstance(patch_id, str) or not patch_id.strip():
            raise ValueError(f"patch {index} needs a nonempty id")
        if patch_id in seen_ids:
            raise ValueError(f"duplicate patch id {patch_id!r}")
        seen_ids.add(patch_id)

        kind = item.get("kind")
        if kind not in PATCH_KINDS:
            raise ValueError(f"patch {patch_id!r} kind must be one of {PATCH_KINDS!r}")

        in_frame = item.get("in_frame")
        out_frame = item.get("out_frame")
        if not _is_int(in_frame) or not _is_int(out_frame):
            raise ValueError(f"patch {patch_id!r} in_frame and out_frame must be whole numbers")
        if in_frame < 0 or out_frame <= in_frame:
            raise ValueError(f"patch {patch_id!r} range [{in_frame}, {out_frame}) is invalid")
        if limit is not None and out_frame > limit:
            raise ValueError(f"patch {patch_id!r} out_frame ({out_frame}) exceeds clip frames ({limit})")

        bypass = item.get("bypass", False)
        if type(bypass) is not bool:
            raise ValueError(f"patch {patch_id!r} bypass must be true or false")

        fade_in = item.get("fade_in", 0)
        fade_out = item.get("fade_out", 0)
        if not _is_int(fade_in) or not 0 <= fade_in <= MAX_FADE:
            raise ValueError(f"patch {patch_id!r} fade_in must be a whole number from 0 to {MAX_FADE}")
        if not _is_int(fade_out) or not 0 <= fade_out <= MAX_FADE:
            raise ValueError(f"patch {patch_id!r} fade_out must be a whole number from 0 to {MAX_FADE}")

        raw_audio_mode = item.get("audio_mode")
        if raw_audio_mode == "preserve_source":
            raw_audio_mode = "keep_original"
        if kind in ("ai_chunk", "keyframe_chunk"):
            audio_mode = "keep_original" if raw_audio_mode is None else raw_audio_mode
            if audio_mode not in VISUAL_AUDIO_MODES:
                raise ValueError(f"patch {patch_id!r} audio_mode must be one of {VISUAL_AUDIO_MODES!r}")
        elif kind == "take":
            audio_mode = "regenerate" if raw_audio_mode is None else raw_audio_mode
            if audio_mode not in VISUAL_AUDIO_MODES:
                raise ValueError(f"patch {patch_id!r} audio_mode must be one of {VISUAL_AUDIO_MODES!r}")
        else:
            audio_mode = "mute" if raw_audio_mode is None else raw_audio_mode
            if audio_mode not in AUDIO_PATCH_MODES:
                raise ValueError(f"patch {patch_id!r} audio_mode must be one of {AUDIO_PATCH_MODES!r}")

        if kind in ("ai_chunk", "keyframe_chunk"):
            exit_mode = item.get("exit_mode")
            if exit_mode is None:
                exit_mode = "keep_ending"
            elif exit_mode not in EXIT_MODES:
                raise ValueError(f"patch {patch_id!r} exit_mode must be one of {EXIT_MODES!r}")
            ref_mode = item.get("ref_mode")
            if ref_mode is None:
                ref_mode = "video_ref"
            elif ref_mode not in REF_MODES:
                raise ValueError(f"patch {patch_id!r} ref_mode must be one of {REF_MODES!r}")
            snapped_start = item.get("snapped_start")
            snapped_end = item.get("snapped_end")
            if snapped_start is not None and (not _is_int(snapped_start) or snapped_start < 0):
                raise ValueError(f"patch {patch_id!r} snapped_start must be a nonnegative whole number")
            if snapped_end is not None and (not _is_int(snapped_end) or snapped_end < 0):
                raise ValueError(f"patch {patch_id!r} snapped_end must be a nonnegative whole number")
            if snapped_start is not None and snapped_end is not None and snapped_start >= snapped_end:
                raise ValueError(f"patch {patch_id!r} snapped range [{snapped_start}, {snapped_end}) is invalid")
            if limit is not None:
                if snapped_start is not None and snapped_start >= limit:
                    raise ValueError(
                        f"patch {patch_id!r} snapped_start ({snapped_start}) must be less than clip frames ({limit})"
                    )
                if snapped_end is not None and snapped_end > limit:
                    raise ValueError(
                        f"patch {patch_id!r} snapped_end ({snapped_end}) exceeds clip frames ({limit})"
                    )
        else:
            exit_mode = None
            ref_mode = None
            snapped_start = None
            snapped_end = None

        prompt = item.get("prompt")
        if prompt is not None and not isinstance(prompt, str):
            raise ValueError(f"patch {patch_id!r} prompt must be text")

        raw_history = item.get("ai_history")
        if raw_history is None:
            ai_history = []
        elif isinstance(raw_history, list) and all(isinstance(turn, dict) for turn in raw_history):
            ai_history = copy.deepcopy(raw_history)
        else:
            raise ValueError(f"patch {patch_id!r} ai_history must be a list of objects")

        seed = item.get("seed")
        if seed is not None and (not _is_int(seed) or not 0 <= seed <= MAX_SEED):
            raise ValueError(f"patch {patch_id!r} seed must be a whole number from 0 to {MAX_SEED}")

        seed_mode = item.get("seed_mode")
        if seed_mode is not None and seed_mode not in SEED_MODES:
            raise ValueError(f"patch {patch_id!r} seed_mode must be one of {SEED_MODES!r}")

        source_take = item.get("source_take")
        if kind == "take":
            if not isinstance(source_take, str) or not source_take.strip():
                raise ValueError(f"patch {patch_id!r} of kind 'take' needs a nonempty source_take")
        elif source_take is not None and (not isinstance(source_take, str) or not source_take.strip()):
            raise ValueError(f"patch {patch_id!r} source_take must be a nonempty string")

        if kind == "audio_patch":
            keyframe_image = None
            guide_frame = None
            keyframe_guides = []
        elif kind == "keyframe_chunk":
            keyframe_guides, guide_frame, keyframe_image = _parse_keyframe_guides(patch_id, item, in_frame, out_frame)
        else:
            guide_frame = None
            raw_image = item.get("keyframe_image")
            keyframe_image = _validate_keyframe_image(patch_id, raw_image) if raw_image is not None else None
            keyframe_guides = []

        if kind == "audio_patch" and audio_mode == "duck":
            raw_gain = item.get("gain_db")
            if raw_gain is None:
                gain_db = -12.0
            else:
                if not _is_number(raw_gain) or not -60.0 <= float(raw_gain) <= 12.0:
                    raise ValueError(f"patch {patch_id!r} gain_db must be between -60.0 and 12.0")
                gain_db = float(raw_gain)
        else:
            gain_db = None

        if kind in ("ai_chunk", "keyframe_chunk"):
            raw_mask = item.get("spatial_mask")
            spatial_mask = (
                _validate_spatial_mask(patch_id, raw_mask, in_frame=in_frame, out_frame=out_frame, limit=limit)
                if raw_mask is not None
                else None
            )
            raw_visual_boxes = item.get("visual_boxes")
            if raw_visual_boxes is None:
                parsed_visual_boxes = None
            else:
                validated_boxes = visual_boxes.validate_visual_boxes(
                    raw_visual_boxes,
                    min_frame=in_frame,
                    max_frame=out_frame,
                    label=f"patch {patch_id!r} visual_boxes",
                )
                parsed_visual_boxes = validated_boxes if validated_boxes else None
            raw_lock_to_boxes = item.get("lock_to_boxes")
            if raw_lock_to_boxes is None:
                lock_to_boxes = False
            elif type(raw_lock_to_boxes) is not bool:
                raise ValueError(f"patch {patch_id!r} lock_to_boxes must be true or false")
            else:
                lock_to_boxes = raw_lock_to_boxes
        else:
            spatial_mask = None
            parsed_visual_boxes = None
            lock_to_boxes = False

        # Intentionally omit any `active_take` key: manifest["patches"] is the sole active truth.
        parsed.append({
            "id": patch_id,
            "kind": kind,
            "in_frame": in_frame,
            "out_frame": out_frame,
            "snapped_start": snapped_start,
            "snapped_end": snapped_end,
            "exit_mode": exit_mode,
            "prompt": prompt,
            "ai_history": ai_history,
            "audio_mode": audio_mode,
            "ref_mode": ref_mode,
            "fade_in": fade_in,
            "fade_out": fade_out,
            "bypass": bypass,
            "seed": seed,
            "seed_mode": seed_mode,
            "source_take": source_take,
            "keyframe_image": keyframe_image,
            "guide_frame": guide_frame,
            "keyframe_guides": keyframe_guides,
            "gain_db": gain_db,
            "spatial_mask": spatial_mask,
            "visual_boxes": parsed_visual_boxes,
            "lock_to_boxes": lock_to_boxes,
        })
    return parsed


def patch_channels(patch: dict) -> frozenset[str]:
    """Return the set of channels (`'video'`, `'audio'`) modified by `patch`.

    Visual patches (`ai_chunk`, `keyframe_chunk`, `take`) occupy the `'video'` channel.
    Patches with `kind == 'audio_patch'` or normalized `audio_mode == 'regenerate'` occupy the `'audio'` channel.
    """
    kind = patch.get("kind") or "ai_chunk"
    raw_audio_mode = patch.get("audio_mode")
    if raw_audio_mode == "preserve_source":
        audio_mode = "keep_original"
    elif raw_audio_mode is None:
        if kind == "take":
            audio_mode = "regenerate"
        elif kind == "audio_patch":
            audio_mode = "mute"
        else:
            audio_mode = "keep_original"
    else:
        audio_mode = raw_audio_mode

    channels: set[str] = set()
    if kind != "audio_patch":
        channels.add("video")
    if kind == "audio_patch" or audio_mode == "regenerate":
        channels.add("audio")
    return frozenset(channels)


def validate_non_overlapping(patches: list[dict]) -> None:
    """Ensure active (`bypass=False`) patches on a box have mutually disjoint `[in_frame, out_frame)` spans per channel,
    except on the `video` channel where two patches with non-null `spatial_mask` values may overlap and composite in
    `box.patches` order.

    Video writers (`ai_chunk`, `keyframe_chunk`, `take`) and audio writers (`audio_patch` or normalized
    `audio_mode == "regenerate"`) are validated independently, so an active video-only patch (`keep_original`)
    and an overlapping active `audio_patch` may coexist. Bypassed (`bypass=True`) patches may freely overlap
    active or other bypassed patches on either channel.
    """
    active = [p for p in patches if not p.get("bypass", False)]
    for channel in ("video", "audio"):
        lane = [p for p in active if channel in patch_channels(p)]
        lane.sort(key=lambda p: (p["in_frame"], p["out_frame"]))
        if channel == "video":
            max_any: dict | None = None
            max_unmasked: dict | None = None
            for curr in lane:
                curr_masked = curr.get("kind") in ("ai_chunk", "keyframe_chunk", None) and curr.get("spatial_mask") is not None
                conflict_prev = max_unmasked if curr_masked else max_any
                if conflict_prev is not None and curr["in_frame"] < conflict_prev["out_frame"]:
                    raise ValueError(
                        f"Active patches {conflict_prev.get('id')!r} [{conflict_prev['in_frame']}, {conflict_prev['out_frame']}) "
                        f"and {curr.get('id')!r} [{curr['in_frame']}, {curr['out_frame']}) overlap on the {channel} channel"
                    )
                if max_any is None or curr["out_frame"] > max_any["out_frame"]:
                    max_any = curr
                if not curr_masked and (max_unmasked is None or curr["out_frame"] > max_unmasked["out_frame"]):
                    max_unmasked = curr
        else:
            for prev, curr in zip(lane, lane[1:]):
                if curr["in_frame"] < prev["out_frame"]:
                    raise ValueError(
                        f"Active patches {prev.get('id')!r} [{prev['in_frame']}, {prev['out_frame']}) "
                        f"and {curr.get('id')!r} [{curr['in_frame']}, {curr['out_frame']}) overlap on the {channel} channel"
                    )


def is_stale_ai_patch(
    patch: dict,
    manifest_entry: dict | None,
    active_base_created: str | None,
) -> bool:
    """Whether a rendered AI patch was produced against a different base take than `active_base_created`."""
    kind = patch.get("kind")
    audio_mode = patch.get("audio_mode")
    is_ai = kind in ("ai_chunk", "keyframe_chunk") or audio_mode == "ai_audio_only"
    if not is_ai or manifest_entry is None:
        return False
    return manifest_entry.get("base_take") != active_base_created


def _find_base_entry(timeline, box_index: int, folder: str, manifest: dict, take_index=None) -> dict | None:
    segments = (manifest or {}).get("segments") or []
    source_take = timeline.source_take[box_index] if box_index < len(getattr(timeline, "source_take", [])) else None
    if source_take:
        found = next((e for e in segments if isinstance(e, dict) and e.get("created") == source_take), None)
        if found is not None:
            return found
        if folder:
            if take_index is not None and take_index.folder == folder:
                resolved = take_index.find(source_take)
                return resolved[1] if resolved is not None else None
            from . import takes

            for item in takes.saved_takes(folder):
                entry = item.get("entry") if isinstance(item, dict) else None
                if isinstance(entry, dict) and entry.get("created") == source_take:
                    return entry
        # Pinned source_take must never fall back to another clip's positional segment.
        return None
    box_id = timeline.boxes[box_index].id
    found = next(
        (e for e in segments if isinstance(e, dict) and (e.get("timeline") or {}).get("box") == box_id),
        None,
    )
    if found is not None:
        return found
    return next(
        (
            e
            for e in segments
            if isinstance(e, dict)
            and e.get("index") == box_index + 1
            and (e.get("timeline") or {}).get("box") in (None, box_id)
        ),
        None,
    )


def _entry_latent_shape(entry_dir: str | None, entry: dict | None, store_mod) -> tuple[int, ...] | None:
    if not entry_dir or not isinstance(entry, dict) or not entry.get("stem"):
        return None
    if not store_mod.has_segment_latents(entry_dir, entry):
        return None
    try:
        return store_mod.video_latent_shape(entry_dir, entry)
    except (OSError, ValueError):
        return None


def _spatial_mismatch(
    base_entry: dict | None,
    base_shape: tuple[int, ...] | None,
    patch_entry: dict | None,
    patch_shape: tuple[int, ...] | None,
) -> bool:
    if base_shape is not None and patch_shape is not None and len(base_shape) >= 5 and len(patch_shape) >= 5:
        return tuple(base_shape[3:5]) != tuple(patch_shape[3:5])
    if (
        isinstance(base_entry, dict)
        and isinstance(patch_entry, dict)
        and base_entry.get("latent_width") is not None
        and base_entry.get("latent_height") is not None
        and patch_entry.get("latent_width") is not None
        and patch_entry.get("latent_height") is not None
    ):
        return (
            int(base_entry["latent_height"]),
            int(base_entry["latent_width"]),
        ) != (
            int(patch_entry["latent_height"]),
            int(patch_entry["latent_width"]),
        )
    return False


def check_flatten_eligibility(
    timeline,
    box_index: int,
    folder: str,
    manifest: dict,
    take_index=None,
) -> FlattenEligibility:
    """Decide whether flattening clip `box_index` can run losslessly on CPU (`instant`) or needs GPU VAE (`gpu`)."""
    res = _check_flatten_eligibility_core(timeline, box_index, folder, manifest, take_index=take_index)
    if res.mode != "gpu" or res.blocked:
        return res

    from . import flatten, stacks, timeline as rules

    visible = max(1, rules.visible_frames(timeline, box_index))
    trim_in = int(timeline.trim_in[box_index] or 0) if box_index < len(getattr(timeline, "trim_in", []) or []) else 0
    freeze = stacks._box_freeze(timeline, box_index)
    resolved_base = stacks._resolve_base_entry(folder, timeline, manifest, box_index, take_index=take_index)
    base_dir, base_entry = resolved_base if resolved_base is not None else (None, None)
    resolved_audio = stacks._resolve_audio_base_entry(
        folder, timeline, manifest, box_index, base_pair=resolved_base, take_index=take_index
    )
    audio_entry = resolved_audio[1] if resolved_audio is not None else base_entry
    if base_entry is not None:
        if folder:
            active = stacks._active_patches(
                folder, timeline, manifest, box_index, base_entry, take_index=take_index
            )
        else:
            active_base_created = base_entry.get("created")
            active = []
            for patch in stacks._box_patches(timeline, box_index):
                if patch.get("bypass"):
                    continue
                kind = patch.get("kind")
                audio_mode = stacks.normalize_audio_mode(patch.get("audio_mode"))
                if kind == "audio_patch" and audio_mode in ("mute", "duck"):
                    active.append((patch, None, None))
                    continue
                resolved_patch = stacks._resolve_patch_entry(folder, manifest, patch, take_index=take_index)
                p_dir, p_entry = resolved_patch if resolved_patch is not None else (None, None)
                if is_stale_ai_patch(patch, p_entry, active_base_created):
                    continue
                active.append((patch, p_dir, p_entry))
    else:
        active = []

    cont = flatten.resolve_flatten_continuity(
        base_dir,
        base_entry,
        audio_entry,
        trim_in,
        active,
        freeze=freeze,
        retimed=stacks._is_retimed(timeline, box_index),
        switch=stacks._switch(timeline, box_index, None),
        clip_id=timeline.boxes[box_index].id,
        require_base_latents=bool(folder),
        require_overlap=bool(folder),
    )
    out_ctx = max(0, int(cont.out_ctx))
    max_gpu_frames = flatten.MAX_GPU_FLATTEN_FRAMES
    grid_frames = flatten._grid_frames_for(out_ctx + visible)
    if grid_frames > max_gpu_frames:
        span_desc = (
            f"{visible} visible + {out_ctx} context frames ({grid_frames} grid frames)"
            if out_ctx > 0
            else f"{visible} visible frames ({grid_frames} grid frames)"
        )
        return FlattenEligibility(
            "gpu",
            f"Clip {box_index + 1} is {span_desc}, exceeding the GPU Flatten maximum of "
            f"{max_gpu_frames} frames. Trim or split the clip before flattening.",
            res.needs_audio_vae,
            blocked=True,
        )
    return res


def _check_flatten_eligibility_core(
    timeline,
    box_index: int,
    folder: str,
    manifest: dict,
    take_index=None,
) -> FlattenEligibility:
    from . import stacks, store, timeline as rules

    source_take = timeline.source_take[box_index] if box_index < len(getattr(timeline, "source_take", [])) else None
    resolved_base = stacks._resolve_base_entry(folder, timeline, manifest, box_index, take_index=take_index)
    base_dir, base_entry = resolved_base if resolved_base is not None else (None, None)
    audio_source_take = stacks._box_audio_source_take(timeline, box_index)
    resolved_audio = stacks._resolve_audio_base_entry(
        folder,
        timeline,
        manifest,
        box_index,
        base_pair=resolved_base,
        take_index=take_index,
        fallback_to_base=False,
    )
    audio_override_missing = audio_source_take is not None and resolved_audio is None
    audio_dir, audio_entry = resolved_audio if resolved_audio is not None else (base_dir, base_entry)
    has_audio_override = not audio_override_missing and (audio_entry is not base_entry or audio_dir != base_dir)
    is_imported = rules.is_imported(timeline, box_index) or bool(base_entry and base_entry.get("imported"))

    active_base_created = base_entry.get("created") if base_entry else source_take
    box_patches = timeline.patches[box_index] if box_index < len(getattr(timeline, "patches", [])) else []
    active = []
    unrendered = []
    for patch in box_patches:
        if patch.get("bypass"):
            continue
        kind = patch.get("kind")
        audio_mode = stacks.normalize_audio_mode(patch.get("audio_mode"))
        if kind == "audio_patch" and audio_mode in ("mute", "duck"):
            active.append((patch, None, None))
            continue
        resolved_patch = stacks._resolve_patch_entry(folder, manifest, patch, take_index=take_index)
        p_dir, entry = resolved_patch if resolved_patch is not None else (None, None)
        if is_stale_ai_patch(patch, entry, active_base_created):
            continue
        is_ai = kind in ("ai_chunk", "keyframe_chunk") or audio_mode == "ai_audio_only"
        if entry is None:
            if is_ai or (kind == "take" and folder):
                unrendered.append(patch)
                continue
        active.append((patch, p_dir, entry))

    if unrendered:
        ids = ", ".join(repr(p["id"]) for p in unrendered)
        return FlattenEligibility(
            "gpu",
            f"Active patch {ids} is unrendered or missing its take; render, bypass, or delete it before flattening.",
            True,
            blocked=True,
        )

    box_id = timeline.boxes[box_index].id
    if box_id in getattr(timeline, "layers", {}) and timeline.layers[box_id]:
        return FlattenEligibility("gpu", "Clip has legacy video layers; requires GPU VAE flatten.", True)

    freeze = timeline.freeze[box_index] if box_index < len(getattr(timeline, "freeze", [])) else None
    if freeze is not None:
        return FlattenEligibility("gpu", "Freeze frame hold has no native H3 latents; requires GPU VAE flatten.", True)

    if stacks._is_retimed(timeline, box_index):
        return FlattenEligibility("gpu", "Retimed or reversed clip requires GPU VAE flatten.", True)

    context_frames = int(base_entry.get("context_frames", 0)) if base_entry else 0
    rendered = rules.played_frames(timeline, box_index)
    if base_entry is not None and _is_int(base_entry.get("frames")):
        saved_total_l = int(base_entry["frames"])
    else:
        saved_total_l = context_frames + rendered + rules.dropped_frames(timeline, box_index)

    if any(
        stacks.normalize_audio_mode(p.get("audio_mode")) in ("mute", "duck") or p.get("gain_db") is not None
        for p, _, _ in active
    ):
        return FlattenEligibility("gpu", "Active audio mute/duck envelope requires GPU Audio VAE flatten.", True)

    trim_in = timeline.trim_in[box_index] if box_index < len(getattr(timeline, "trim_in", [])) else 0
    trim_out = timeline.trim_out[box_index] if box_index < len(getattr(timeline, "trim_out", [])) else None
    has_trim_in = trim_in > 0
    has_trim_out = trim_out is not None and trim_out < rendered
    has_trim = has_trim_in or has_trim_out
    any_audio_edit = audio_override_missing or any(
        stacks.normalize_audio_mode(p.get("audio_mode")) in ("regenerate", "ai_audio_only", "mute", "duck")
        for p, _, _ in active
    )

    if is_imported:
        has_audio = (
            bool(base_entry and base_entry.get("audio_sample_rate"))
            or bool(audio_entry and audio_entry.get("audio_sample_rate"))
            or any_audio_edit
        )
        return FlattenEligibility(
            "gpu",
            "Imported clip has no native H3 latents; requires GPU VAE flatten.",
            has_audio,
            blocked=False,
        )

    if folder and base_entry is not None and base_entry.get("stem") and not store.has_segment_latents(base_dir, base_entry):
        return FlattenEligibility("gpu", "Base clip is missing its latent file; requires GPU VAE flatten.", True)
    base_shape = _entry_latent_shape(base_dir, base_entry, store) if folder else None

    clip_start_l = (context_frames + trim_in) if has_trim_in else 0
    clip_end_l = context_frames + (rendered if trim_out is None else trim_out)
    if has_trim:
        span_l = clip_end_l - clip_start_l
        if clip_start_l % GRID_STEP != 0 or span_l < GRID_BASE or (span_l - GRID_BASE) % GRID_STEP != 0:
            return FlattenEligibility("gpu", "Off-grid trim boundaries require GPU VAE flatten.", True)

    if audio_override_missing:
        return FlattenEligibility(
            "gpu",
            "Audio source take is missing; requires GPU Audio VAE flatten.",
            True,
        )

    if has_audio_override and audio_entry is not None:
        if audio_entry.get("imported"):
            return FlattenEligibility(
                "gpu",
                "Audio source take is imported and has no native H3 latents; requires GPU Audio VAE flatten.",
                True,
            )
        if folder and (not audio_entry.get("stem") or not store.has_segment_latents(audio_dir, audio_entry)):
            return FlattenEligibility(
                "gpu",
                "Audio source take is missing its latent file; requires GPU Audio VAE flatten.",
                True,
            )
        audio_ctx = int(audio_entry.get("context_frames") or 0)
        audio_origin = 0 if audio_entry.get("latent_is_full_clip") else stacks._patch_origin_frame(audio_entry)
        flat_clip_start = trim_in if has_trim_in else -context_frames
        flat_span = (clip_end_l - clip_start_l) if has_trim else saved_total_l
        if audio_origin > 0 and flat_clip_start < audio_origin:
            return FlattenEligibility(
                "gpu",
                "Audio source take does not cover the flattened span; requires GPU Audio VAE flatten.",
                True,
            )
        audio_start_l = audio_ctx + (flat_clip_start - audio_origin)
        if audio_start_l < 0:
            return FlattenEligibility(
                "gpu",
                "Audio source take lacks incoming context frames for the flattened span; requires GPU Audio VAE flatten.",
                True,
            )
        audio_end_l = audio_start_l + flat_span
        if folder and audio_dir and audio_entry.get("stem"):
            try:
                audio_shape = store.audio_latent_shape(audio_dir, audio_entry)
            except (OSError, ValueError):
                return FlattenEligibility(
                    "gpu",
                    "Audio source take latent file could not be read; requires GPU Audio VAE flatten.",
                    True,
                )
            audio_ticks = audio_shape[-1] if audio_shape else 0
            if audio_ticks < timing.ticks_for_frames(flat_span) or audio_ticks < timing.ticks_for_frames(audio_end_l):
                return FlattenEligibility(
                    "gpu",
                    "Audio source take does not cover the flattened span; requires GPU Audio VAE flatten.",
                    True,
                )
        elif _is_int(audio_entry.get("frames")) and audio_end_l > int(audio_entry["frames"]):
            return FlattenEligibility(
                "gpu",
                "Audio source take does not cover the flattened span; requires GPU Audio VAE flatten.",
                True,
            )

    if any(p.get("fade_in", 0) > 0 or p.get("fade_out", 0) > 0 for p, _, _ in active):
        return FlattenEligibility("gpu", "Non-zero patch fade requires GPU VAE flatten.", any_audio_edit)

    if any(
        p.get("kind") in ("ai_chunk", "keyframe_chunk") and p.get("spatial_mask") is not None
        for p, _, _ in active
    ):
        return FlattenEligibility("gpu", "Active spatial mask requires GPU VAE flatten.", any_audio_edit)

    # Verify latent availability and spatial shape parity for all active resolved patches before instant eligibility.
    patch_shapes = []
    for patch, p_dir, entry in active:
        p_shape = None
        if entry is not None:
            if folder and p_dir:
                if not entry.get("stem") or not store.has_segment_latents(p_dir, entry):
                    return FlattenEligibility(
                        "gpu",
                        f"Patch {patch['id']!r} is missing its latent file; requires GPU VAE flatten.",
                        any_audio_edit,
                    )
                p_shape = _entry_latent_shape(p_dir, entry, store)
            if _spatial_mismatch(base_entry, base_shape, entry, p_shape):
                return FlattenEligibility(
                    "gpu",
                    f"Patch {patch['id']!r} resolution does not match base clip; requires GPU VAE flatten.",
                    any_audio_edit,
                )
        patch_shapes.append(p_shape)

    def _is_full_clip_ai_entry(entry: dict | None, p_shape) -> bool:
        if entry is None:
            return False
        window_meta = (
            entry.get("patch_window")
            or entry.get("audio_window")
            or entry.get("window")
            or (entry.get("timeline") or {}).get("patch_window")
            or (entry.get("timeline") or {}).get("audio_window")
        )
        if isinstance(window_meta, dict) and "is_full_clip" in window_meta:
            full_clip = bool(window_meta["is_full_clip"])
        elif _is_int(entry.get("frames")):
            full_clip = (
                stacks._patch_origin_frame(entry, base_context_frames=context_frames) == 0
                and int(entry["frames"]) >= saved_total_l
            )
        else:
            full_clip = saved_total_l <= MAX_FRAMES
        tokens_match = base_shape is None or p_shape is None or p_shape[2] == base_shape[2]
        return full_clip and tokens_match

    # Full-clip unfaded AI patches already carry complete [0..saved_total_l) latents for their channel(s)
    # when untrimmed, so they do not require 17-frame grid alignment on their edit span.
    full_video_patch_id: str | None = None
    full_audio_patch_id: str | None = None
    if not has_trim:
        video_items = [
            (patch, entry, p_shape)
            for (patch, _p_dir, entry), p_shape in zip(active, patch_shapes)
            if "video" in patch_channels(patch)
        ]
        audio_items = [
            (patch, entry, p_shape)
            for (patch, _p_dir, entry), p_shape in zip(active, patch_shapes)
            if "audio" in patch_channels(patch)
        ]
        if len(video_items) == 1:
            v_patch, v_entry, v_shape = video_items[0]
            if v_patch.get("kind") in ("ai_chunk", "keyframe_chunk") and _is_full_clip_ai_entry(v_entry, v_shape):
                full_video_patch_id = v_patch["id"]
        if len(audio_items) == 1:
            a_patch, a_entry, a_shape = audio_items[0]
            a_mode = stacks.normalize_audio_mode(a_patch.get("audio_mode"))
            a_is_ai = a_patch.get("kind") in ("ai_chunk", "keyframe_chunk") or a_mode == "ai_audio_only"
            if a_is_ai and _is_full_clip_ai_entry(a_entry, a_shape):
                full_audio_patch_id = a_patch["id"]

        if active and all(
            ("video" not in patch_channels(p) or p["id"] == full_video_patch_id)
            and ("audio" not in patch_channels(p) or p["id"] == full_audio_patch_id)
            for p, _, _ in active
        ):
            return FlattenEligibility(
                "instant",
                "Full-clip unfaded AI patch(es) are eligible for instant CPU flatten.",
                False,
            )

    clip_end_on_grid = (clip_end_l - clip_start_l) >= GRID_BASE and (clip_end_l - clip_start_l - GRID_BASE) % GRID_STEP == 0
    for (patch, _p_dir, entry), p_shape in zip(active, patch_shapes):
        channels = patch_channels(patch)
        video_done = "video" not in channels or patch["id"] == full_video_patch_id
        audio_done = "audio" not in channels or patch["id"] == full_audio_patch_id
        if video_done and audio_done:
            continue
        start_l = context_frames + patch["in_frame"]
        end_l = context_frames + patch["out_frame"]
        end_ok = (
            end_l % GRID_STEP == 0
            or end_l == saved_total_l
            or (end_l == clip_end_l and clip_end_on_grid)
        )
        if start_l % GRID_STEP != 0 or not end_ok:
            return FlattenEligibility(
                "gpu",
                f"Patch {patch['id']!r} span [{start_l}, {end_l}) is off the 17-frame latent grid; requires GPU VAE flatten.",
                any_audio_edit,
            )
        if entry is not None:
            p_ctx = int(entry.get("context_frames") or 0)
            p_origin = stacks._patch_origin_frame(entry, base_context_frames=context_frames)
            p_full_latents = bool(entry.get("latent_is_full_clip"))
            if not p_full_latents and p_origin > 0 and p_shape is not None and base_shape is not None and p_shape[2] == base_shape[2]:
                p_full_latents = True
            p_start_l = start_l if p_full_latents else (int(patch["in_frame"]) - p_origin) + p_ctx
            if p_start_l < 0 or p_start_l % GRID_STEP != 0:
                return FlattenEligibility(
                    "gpu",
                    f"Patch {patch['id']!r} source latent offset {p_start_l} is off the 17-frame grid; requires GPU VAE flatten.",
                    any_audio_edit,
                )
            t0 = (start_l // GRID_STEP) * 5
            if end_l == saved_total_l:
                t1 = base_shape[2] if base_shape is not None else timing.tokens_for_frames(saved_total_l)
            elif end_l % GRID_STEP == 0:
                t1 = (end_l // GRID_STEP) * 5
            else:
                t1 = ((end_l - GRID_BASE) // GRID_STEP) * 5 + 2
            pt0 = (p_start_l // GRID_STEP) * 5
            tok_count = t1 - t0
            if p_shape is not None:
                if pt0 < 0 or pt0 + tok_count > p_shape[2]:
                    return FlattenEligibility(
                        "gpu",
                        f"Patch {patch['id']!r} has too few video latent tokens; requires GPU VAE flatten.",
                        any_audio_edit,
                    )
            else:
                p_frames = saved_total_l if p_full_latents else (int(entry["frames"]) if _is_int(entry.get("frames")) else 0)
                if p_frames >= GRID_BASE and (p_frames - GRID_BASE) % GRID_STEP == 0:
                    p_tokens = timing.tokens_for_frames(p_frames)
                    if pt0 < 0 or pt0 + tok_count > p_tokens:
                        return FlattenEligibility(
                            "gpu",
                            f"Patch {patch['id']!r} has too few video latent tokens; requires GPU VAE flatten.",
                            any_audio_edit,
                        )

    return FlattenEligibility(
        "instant",
        "All active spans are on-grid and unfaded; eligible for instant CPU flatten.",
        False,
    )


flatten_eligibility = check_flatten_eligibility
