"""Two-tier Flatten Comp to Take (B4):
- Tier 1 (`flatten_instant_cpu`): lossless H3 latent stitching on CPU when every active span is unfaded and on the
  17-frame grid (single full-clip AI patch or on-grid unfaded patches/trims).
- Tier 2 (`build_gpu_flatten_plan` + `H3C_Timeline.flatten`): ComfyUI Video VAE + Audio VAE re-encode of
  `stack@<clip_id>.mp4` + composited waveform into real H3 `.safetensors` when fades, off-grid spans/trims, audio
  envelopes, freeze holds, or legacy layers are present."""

import copy
from dataclasses import dataclass
import datetime
import math
import os
import shutil
import tempfile

import torch

from . import latents, layers, media, nodes, patches, scene_join, stacks, store, takes, timing
from . import timeline as rules
from .timing import FPS, GRID_STEP


@dataclass(frozen=True)
class FlattenContinuity:
    """Resolved incoming continuity metadata shared by CPU and GPU flatten."""

    out_ctx: int
    incoming_video_intact: bool
    incoming_audio_intact: bool
    carried_from: str | None
    audio_pin: dict | None
    overlap_source: str | None
    overlap_meta: dict | None
    audio_carried_from: str | None = None


def resolve_flatten_continuity(
    base_dir: str | None,
    base_entry: dict | None,
    audio_entry: dict | None,
    trim_in: int,
    active,
    *,
    freeze=None,
    retimed: bool = False,
    switch=None,
    clip_id: str | None = None,
    out_ctx_override: int | None = None,
    require_base_latents: bool = False,
    require_overlap: bool = False,
) -> FlattenContinuity:
    """Resolve incoming continuity, carried lineage, audio pin, and overlap eligibility for flatten.

    Used by both CPU instant flatten (passing `out_ctx_override` from its stitched latent tensor) and
    GPU flatten (`require_base_latents=True, require_overlap=True`).
    """
    if not isinstance(base_entry, dict):
        return FlattenContinuity(0, False, False, None, None, None, None)

    base_ctx = int(base_entry.get("context_frames") or 0)
    valid_ctx = base_ctx >= patches.GRID_BASE and (base_ctx - patches.GRID_BASE) % GRID_STEP == 0
    frame0_visual_replaced = any(
        p.get("kind") in ("ai_chunk", "keyframe_chunk", "take")
        and int(p.get("in_frame") or 0) == 0
        and int(p.get("out_frame") or 0) > 0
        for p, _, _ in (active or ())
    )
    switch_breaks_video = False
    if switch is not None:
        if any(layers.weight(switch, cut, 0.0) > 0 for cut in switch.get("cuts", [])):
            switch_breaks_video = True
        else:
            shift = (switch.get("align") or {}).get(clip_id) if clip_id else None
            if shift is not None and (shift.get("x", 0), shift.get("y", 0), shift.get("scale", 1)) != (0, 0, 1):
                switch_breaks_video = True

    has_latents = bool(base_dir and store.has_segment_latents(base_dir, base_entry))
    has_overlap = bool(base_dir and store.has_overlap_video(base_dir, base_entry))

    incoming_video_intact = (
        valid_ctx
        and int(trim_in or 0) == 0
        and freeze is None
        and not retimed
        and stacks._patch_origin_frame(base_entry) == 0
        and not frame0_visual_replaced
        and not switch_breaks_video
        and (has_latents if require_base_latents else True)
        and (has_overlap if require_overlap else True)
    )

    if out_ctx_override is not None:
        out_ctx = int(out_ctx_override)
    else:
        out_ctx = base_ctx if incoming_video_intact else 0

    frame0_audio_replaced = any(
        stacks.normalize_audio_mode(p.get("audio_mode")) in ("regenerate", "ai_audio_only", "mute")
        and int(p.get("in_frame") or 0) == 0
        and int(p.get("out_frame") or 0) > 0
        for p, _, _ in (active or ())
    )
    switch_breaks_audio = switch is not None and switch.get("sound") not in ("screen", clip_id)
    eff_audio = audio_entry if isinstance(audio_entry, dict) else base_entry
    incoming_audio_intact = (
        out_ctx > 0
        and bool(eff_audio.get("carried_audio"))
        and int(eff_audio.get("context_frames") or 0) >= out_ctx
        and stacks._patch_origin_frame(eff_audio, base_context_frames=base_ctx) == 0
        and not frame0_audio_replaced
        and not switch_breaks_audio
    )

    carried_from = (
        base_entry.get("carried_from")
        if (out_ctx > 0 and (incoming_video_intact or out_ctx_override is not None) and base_entry.get("carried_from"))
        else None
    )
    audio_cf_val = eff_audio.get("audio_carried_from") or eff_audio.get("carried_from")
    audio_carried_from = audio_cf_val if (incoming_audio_intact and audio_cf_val) else None
    audio_pin = (
        copy.deepcopy(eff_audio["audio_pin"])
        if (incoming_audio_intact and eff_audio.get("audio_pin") is not None)
        else None
    )
    overlap_source = None
    overlap_meta = None
    if incoming_video_intact and out_ctx > 0 and has_overlap and base_dir:
        overlap_source = store.overlap_video_path(base_dir, base_entry)
        raw_ov = (base_entry.get("video") or {}).get("overlap")
        overlap_meta = copy.deepcopy(raw_ov) if isinstance(raw_ov, dict) else None

    return FlattenContinuity(
        out_ctx=out_ctx,
        incoming_video_intact=incoming_video_intact,
        incoming_audio_intact=incoming_audio_intact,
        carried_from=carried_from,
        audio_pin=audio_pin,
        overlap_source=overlap_source,
        overlap_meta=overlap_meta,
        audio_carried_from=audio_carried_from,
    )


def _resolve_single_pass_patch(active_list, played: int, *, freeze=None, switch=None, retimed: bool = False):
    """Return `(patch, patch_dir, patch_entry)` matching `stacks._single_pass_patch` criteria, else None."""
    if retimed or switch is not None or freeze is not None:
        return None
    visual_patches = [item for item in active_list if item[0].get("kind") != "audio_patch"]
    if len(visual_patches) != 1:
        return None
    patch, patch_dir, patch_entry = visual_patches[0]
    if patch.get("kind") not in ("ai_chunk", "keyframe_chunk"):
        return None
    if int(patch.get("fade_in") or 0) != 0 or int(patch.get("fade_out") or 0) != 0:
        return None
    if patch.get("spatial_mask") is not None:
        return None
    if not stacks._is_full_clip_patch(patch_entry, played):
        return None
    return patch, patch_dir, patch_entry


def _full_clip_patch_touches_tail(base_entry: dict, played: int, patch: dict, patch_entry: dict | None) -> bool:
    """True when a full-clip patch modifies the outgoing tail via `continue_to_end` or snapped end reaching `played`."""
    if patch.get("exit_mode") == "continue_to_end":
        return True
    base_ctx = int(base_entry.get("context_frames") or 0)
    patch_snapped_end = patch.get("snapped_end")
    if patch_snapped_end is not None and int(patch_snapped_end) >= played:
        return True
    win = None
    if isinstance(patch_entry, dict):
        tl = patch_entry.get("timeline") or {}
        win = (
            patch_entry.get("patch_window")
            or patch_entry.get("audio_window")
            or (tl.get("patch_window") if isinstance(tl, dict) else None)
            or (tl.get("audio_window") if isinstance(tl, dict) else None)
        )
    win_edit_end_l = None
    win_snapped_end = None
    if isinstance(win, dict):
        if win.get("has_suffix_pin") is False:
            return True
        win_edit_end_l = win.get("edit_end_l")
        if win_edit_end_l is not None and int(win_edit_end_l) >= base_ctx + played:
            return True
        win_snapped_end = win.get("snapped_end")
        if win_snapped_end is not None and int(win_snapped_end) >= played:
            return True
    if win_edit_end_l is None and win_snapped_end is None and patch_snapped_end is None:
        total_l = max(base_ctx + played, int(base_entry.get("frames") or 0))
        in_l = base_ctx + int(patch.get("in_frame") or 0)
        out_l = base_ctx + int(patch.get("out_frame") or 0)
        if in_l < patches.GRID_BASE:
            edit_start_l = 0
            has_prefix = False
        else:
            edit_start_l = ((in_l - patches.GRID_BASE) // patches.GRID_STEP) * patches.GRID_STEP + patches.GRID_BASE
            has_prefix = True
        if (total_l - out_l) < patches.GRID_BASE:
            snapped_edit_end_l = total_l
        else:
            min_edit = (patches.GRID_STEP - patches.GRID_BASE) if has_prefix else patches.GRID_STEP
            snapped_edit_end_l = max(
                edit_start_l + min_edit,
                ((out_l + patches.GRID_STEP - 1) // patches.GRID_STEP) * patches.GRID_STEP,
            )
            if total_l - snapped_edit_end_l < patches.GRID_BASE:
                snapped_edit_end_l = total_l
        if snapped_edit_end_l >= base_ctx + played:
            return True
    return False


def resolve_flatten_outgoing_lineage(
    base_entry: dict | None,
    audio_entry: dict | None,
    played: int,
    trim_in: int,
    trim_end: int,
    out_ctx: int,
    active,
    *,
    freeze=None,
    retimed: bool = False,
    switch=None,
    clip_id: str | None = None,
    exclude_created: str | None = None,
    fast=None,
) -> tuple[list[str], list[dict]]:
    """Evaluate outgoing video/audio tail intactness and return `(video_aliases, audio_aliases)` for flatten.

    Keeps video and audio tail intactness independent (matching `stacks._video_tail_intact` and
    `stacks._audio_tail_intact`) and computes cumulative 40 Hz audio frame-offset metadata across `trim_in`
    and repeated flattens. Omits the affected aliases whenever the outgoing tail is modified.
    """
    if not isinstance(base_entry, dict):
        return [], []
    base_ctx = int(base_entry.get("context_frames") or 0)
    eff_audio = audio_entry if isinstance(audio_entry, dict) else base_entry
    active_list = list(active or ())
    if fast is None:
        fast = _resolve_single_pass_patch(active_list, played, freeze=freeze, switch=switch, retimed=retimed)
    visual_patches = [
        (p, pd, pe)
        for p, pd, pe in active_list
        if p.get("kind") in ("ai_chunk", "keyframe_chunk", "take")
    ]
    video_tail_intact = stacks._video_tail_intact(
        base_entry,
        played,
        trim_end,
        freeze,
        fast,
        visual_patches,
        switch,
        retimed=retimed,
    )
    if video_tail_intact and switch is not None and clip_id:
        shift = (switch.get("align") or {}).get(clip_id)
        if shift is not None and (shift.get("x", 0), shift.get("y", 0), shift.get("scale", 1)) != (0, 0, 1):
            video_tail_intact = False

    audio_tail_intact = stacks._audio_tail_intact(
        eff_audio,
        clip_id,
        played,
        trim_end,
        freeze,
        active_list,
        switch,
        retimed=retimed,
        base_context_frames=base_ctx,
    )
    if audio_tail_intact:
        for ap, _, ap_entry in active_list:
            if (
                stacks.normalize_audio_mode(ap.get("audio_mode")) != "keep_original"
                and ap_entry is not None
                and stacks._is_full_clip_patch(ap_entry, played)
                and _full_clip_patch_touches_tail(base_entry, played, ap, ap_entry)
            ):
                audio_tail_intact = False
                break

    video_aliases = (
        store.collect_video_lineage_aliases(base_entry, exclude_created=exclude_created)
        if video_tail_intact
        else []
    )
    audio_aliases = []
    if audio_tail_intact:
        audio_base_ctx = int(eff_audio.get("context_frames") or 0)
        audio_offset_delta = (audio_base_ctx - int(out_ctx or 0)) + int(trim_in or 0)
        audio_aliases = store.collect_audio_lineage_aliases(
            eff_audio,
            offset_delta=audio_offset_delta,
            exclude_created=exclude_created,
        )
    return video_aliases, audio_aliases


def slice_audio_latent_window(
    audio_latent: torch.Tensor,
    audio_entry: dict,
    trim_in: int,
    out_ctx: int,
    span_frames: int,
    *,
    base_context_frames: int = 0,
    strict: bool = True,
    clip_label: str = "clip",
) -> torch.Tensor:
    """Slice `audio_latent` for a flattened clip starting at `flat_clip_start` (`trim_in` or `-out_ctx`).

    Matches CPU flatten's offset math `audio_ctx + (flat_clip_start - audio_origin)`. When `strict=True`,
    raises `ValueError` if `audio_latent` does not cover the full span; when `strict=False` (GPU flatten
    with `17k + 5` grid padding), pads any out-of-range leading/trailing ticks with zeros without shifting
    the aligned start tick.
    """
    audio_ctx = int(audio_entry.get("context_frames") or 0)
    audio_origin = (
        0
        if audio_entry.get("latent_is_full_clip")
        else stacks._patch_origin_frame(audio_entry, base_context_frames=base_context_frames)
    )
    flat_clip_start = int(trim_in) if int(trim_in) > 0 else -int(out_ctx)
    if strict and audio_origin > 0 and flat_clip_start < audio_origin:
        raise ValueError(f"H3 Timeline: {clip_label}'s audio_source_take does not cover the flattened span")
    audio_start_l = audio_ctx + (flat_clip_start - audio_origin)
    needed_ticks = timing.ticks_for_frames(span_frames)
    total_ticks = int(audio_latent.shape[-1])
    if strict:
        needed_end_ticks = timing.ticks_for_frames(audio_start_l + span_frames)
        if audio_start_l < 0 or total_ticks < needed_ticks or total_ticks < needed_end_ticks:
            raise ValueError(f"H3 Timeline: {clip_label}'s audio_source_take does not cover the flattened span")
        src_tick = max(0, min(timing.ticks_for_frames(audio_start_l), total_ticks - needed_ticks))
        return audio_latent[:1, ..., src_tick:src_tick + needed_ticks].clone()

    if audio_start_l < 0:
        pad_left = min(needed_ticks, timing.ticks_for_frames(-audio_start_l))
        take_ticks = max(0, min(needed_ticks - pad_left, total_ticks))
        parts = []
        if pad_left > 0:
            parts.append(torch.zeros((*audio_latent[:1].shape[:-1], pad_left), dtype=audio_latent.dtype, device=audio_latent.device))
        if take_ticks > 0:
            parts.append(audio_latent[:1, ..., :take_ticks].clone())
        sliced = torch.cat(parts, dim=-1) if parts else torch.zeros((*audio_latent[:1].shape[:-1], 0), dtype=audio_latent.dtype, device=audio_latent.device)
    else:
        src_tick = timing.ticks_for_frames(audio_start_l)
        if src_tick >= total_ticks:
            sliced = torch.zeros((*audio_latent[:1].shape[:-1], 0), dtype=audio_latent.dtype, device=audio_latent.device)
        else:
            sliced = audio_latent[:1, ..., src_tick:src_tick + needed_ticks].clone()

    if sliced.shape[-1] < needed_ticks:
        sliced = torch.nn.functional.pad(sliced, (0, needed_ticks - sliced.shape[-1]))
    elif sliced.shape[-1] > needed_ticks:
        sliced = sliced[..., :needed_ticks]
    return sliced


def _grid_frames_for(visible_frames: int) -> int:
    """Smallest H3 `17k + 5` grid frame count >= `visible_frames` (at least 5)."""
    if visible_frames <= patches.GRID_BASE:
        return patches.GRID_BASE
    return patches.GRID_BASE + GRID_STEP * math.ceil((visible_frames - patches.GRID_BASE) / GRID_STEP)


def _apply_flattened_box_state(timeline, index: int, out_played: int, *, out_ctx: int = 0) -> None:
    """Clear clip-edits and legacy layers on `timeline` box `index` and update its flattened length/exact flag."""
    was_tail_trimmed = rules.is_loop_tail_trimmed(timeline, index)
    was_retimed = stacks._is_retimed(timeline, index)
    was_imported = rules.is_imported(timeline, index)
    if index < len(getattr(timeline, "patches", [])):
        timeline.patches[index] = []
    if index < len(getattr(timeline, "trim_in", [])):
        timeline.trim_in[index] = 0
    if index < len(getattr(timeline, "trim_out", [])):
        timeline.trim_out[index] = None
    if index < len(getattr(timeline, "source_take", [])):
        timeline.source_take[index] = None
    if index < len(getattr(timeline, "audio_source_take", [])):
        timeline.audio_source_take[index] = None
    if index < len(getattr(timeline, "source_box", [])):
        timeline.source_box[index] = None
    if index < len(getattr(timeline, "freeze", [])):
        timeline.freeze[index] = None
    if index < len(getattr(timeline, "speed", [])):
        timeline.speed[index] = rules.DEFAULT_CLIP_SPEED
    if index < len(getattr(timeline, "reverse", [])):
        timeline.reverse[index] = False
    if index < len(getattr(timeline, "audio_pitch_preserve", [])):
        timeline.audio_pitch_preserve[index] = True
    if index < len(getattr(timeline, "imported", [])):
        timeline.imported[index] = False
    if index < len(getattr(timeline, "import_name", [])):
        timeline.import_name[index] = ""
    box = timeline.boxes[index]
    timeline.layers.pop(box.id, None)
    timeline.switches.pop(box.id, None)
    box.frames = int(out_played)
    if was_imported and not box.cut and int(out_ctx) == 0:
        box.cut = True
    if box.loop_to_start and (was_tail_trimmed or was_retimed or (len(timeline.boxes) == 1 and box.frames < 2)):
        box.loop_to_start = False
    fresh = rules.is_fresh(timeline, index)
    exact_flag = box.frames != rules.snap_frames(box.frames, fresh)
    if len(timeline.exact) < len(timeline.boxes):
        timeline.exact.extend([False] * (len(timeline.boxes) - len(timeline.exact)))
    timeline.exact[index] = exact_flag
    cur_max = getattr(timeline, "max_frames", rules.MAX_FRAMES)
    required = _grid_frames_for(max(0, int(out_ctx)) + box.frames)
    if required > cur_max:
        timeline.max_frames = min(rules.LONG_MAX_FRAMES, max(cur_max, required))
    if hasattr(timeline, "clear_cache"):
        timeline.clear_cache()


MAX_GPU_FLATTEN_FRAMES = rules.LONG_MAX_FRAMES


def build_gpu_flatten_plan(folder: str, timeline, manifest: dict, index: int, *, out_ctx: int | None = None) -> dict:
    """Return a JSON-serializable GPU Flatten plan for ComfyUI `H3C_Timeline` (`render_flatten`)."""
    if not 0 <= index < len(timeline.boxes):
        raise ValueError(f"H3 Timeline: box index {index} is out of range")
    box = timeline.boxes[index]
    eligibility = patches.check_flatten_eligibility(timeline, index, folder, manifest)
    if eligibility.blocked:
        raise ValueError(f"H3 Timeline: {eligibility.reason}")
    visible = max(1, rules.visible_frames(timeline, index))
    if out_ctx is None:
        trim_in, _, _ = stacks._box_trim(timeline, index)
        base_pair = stacks._resolve_base_entry(folder, timeline, manifest, index)
        base_dir, base_entry = base_pair if base_pair is not None else (folder, None)
        audio_pair = stacks._resolve_audio_base_entry(folder, timeline, manifest, index, base_pair=base_pair)
        audio_entry = audio_pair[1] if audio_pair is not None else base_entry
        active = stacks._active_patches(folder, timeline, manifest, index, base_entry) if base_entry is not None else []
        cont = resolve_flatten_continuity(
            base_dir,
            base_entry,
            audio_entry,
            trim_in,
            active,
            freeze=stacks._box_freeze(timeline, index),
            retimed=stacks._is_retimed(timeline, index),
            switch=stacks._switch(timeline, index, None),
            clip_id=box.id,
            require_base_latents=True,
            require_overlap=True,
        )
        ctx = max(0, int(cont.out_ctx))
    else:
        ctx = max(0, int(out_ctx))
    grid_frames = _grid_frames_for(ctx + visible)
    if grid_frames > MAX_GPU_FLATTEN_FRAMES:
        span_desc = (
            f"{visible} visible + {ctx} context frames ({grid_frames} grid frames)"
            if ctx > 0
            else f"{visible} visible frames ({grid_frames} grid frames)"
        )
        raise ValueError(
            f"H3 Timeline: clip {index + 1} is {span_desc}, "
            f"exceeding the GPU Flatten maximum of {MAX_GPU_FLATTEN_FRAMES} frames. "
            "Trim or split the clip before flattening."
        )
    return {
        "box": box.id,
        "index": index + 1,
        "mode": "gpu",
        "reason": eligibility.reason,
        "needs_audio_vae": bool(eligibility.needs_audio_vae),
        "context_frames": ctx,
        "visible_frames": visible,
        "grid_frames": grid_frames,
        "render_flatten": box.id,
        "stack_stem": stacks.stem(box.id),
    }


def _build_flattened_waveform(
    folder: str,
    stack_dir: str,
    stack_entry: dict,
    base_dir: str,
    base_entry: dict,
    out_ctx: int,
    out_played: int,
):
    """Build waveform matching `[0 .. out_ctx + out_played)` for a flattened segment."""
    stack_sr = stack_entry.get("audio_sample_rate")
    stack_wave = store.load_waveform(stack_dir, stack_entry) if stack_sr else None
    if stack_wave is None or not stack_sr:
        return None, None
    sr = int(stack_sr)
    stack_wave = stack_wave.float().cpu()
    s_ctx = int(stack_entry.get("context_frames") or 0)
    s_head = stacks.head_handle_frames(stack_entry)
    p0 = timing.sample_at_frame(s_ctx + s_head, sr)
    want_played = timing.sample_at_frame(out_played, sr)
    played_wave = stack_wave[:, p0:p0 + want_played]
    if played_wave.shape[1] < want_played:
        played_wave = torch.nn.functional.pad(played_wave, (0, want_played - played_wave.shape[1]))
    elif played_wave.shape[1] > want_played:
        played_wave = played_wave[:, :want_played]

    if out_ctx <= 0:
        return played_wave, sr

    ctx_samples = timing.sample_at_frame(out_ctx, sr)
    base_sr = base_entry.get("audio_sample_rate")
    base_ctx = int(base_entry.get("context_frames") or 0)
    base_origin = stacks._patch_origin_frame(base_entry)
    base_wave = (
        store.load_waveform(base_dir, base_entry)
        if (base_sr and base_ctx > 0 and base_origin == 0)
        else None
    )
    if base_wave is not None and base_sr:
        base_wave = base_wave.float().cpu()
        if int(base_sr) != sr:
            import comfy.audio
            base_wave = comfy.audio.resample(base_wave, int(base_sr), sr)
        channels = played_wave.shape[0]
        base_wave = base_wave[:channels] if base_wave.shape[0] >= channels else base_wave.repeat(channels, 1)
        ctx_end = timing.sample_at_frame(base_ctx, sr)
        ctx_start = max(0, ctx_end - ctx_samples)
        lead = base_wave[:, ctx_start:ctx_end]
        if lead.shape[1] < ctx_samples:
            lead = torch.nn.functional.pad(lead, (ctx_samples - lead.shape[1], 0))
    else:
        lead = torch.zeros((played_wave.shape[0], ctx_samples), dtype=torch.float32)
    return torch.cat([lead, played_wave], dim=1), sr


def flatten_instant_cpu(
    folder: str,
    timeline,
    manifest: dict,
    index: int,
    *,
    crf: int = 16,
    known: dict | None = None,
    context: int | None = None,
) -> dict:
    """Losslessly stitch an on-grid, unfaded clip comp into a first-class native segment on CPU.

    Writes real H3 video+audio `.safetensors` + `.mp4` + `_last.png`, archives the previous clip take (and flattened
    patch takes) into `takes/`, updates `manifest.json`, and clears `timeline.patches[index]` / trims / `source_take`.
    """
    if not 0 <= index < len(timeline.boxes):
        raise ValueError(f"H3 Timeline: box index {index} is out of range")
    cleared_patch_ids = [p["id"] for p in stacks._box_patches(timeline, index)]
    with nodes.sequence_lock(folder):
        live_manifest = (
            store.load_manifest(folder)
            if os.path.isfile(os.path.join(folder, store.MANIFEST))
            else copy.deepcopy(manifest)
        )
        store.align(live_manifest, [b.id for b in timeline.boxes])
        eligibility = patches.check_flatten_eligibility(timeline, index, folder, live_manifest)
        if eligibility.mode != "instant":
            raise ValueError(f"H3 Timeline: clip {index + 1} cannot use instant CPU flatten: {eligibility.reason}")

        resolved = stacks._resolve_base_entry(folder, timeline, live_manifest, index)
        if resolved is None:
            raise ValueError(f"H3 Timeline: clip {index + 1} has no saved base take to flatten")
        base_dir, base_entry = resolved
        if not store.has_segment_latents(base_dir, base_entry):
            raise ValueError(f"H3 Timeline: clip {index + 1}'s base take is missing its latent file")
        audio_resolved = stacks._resolve_audio_base_entry(
            folder, timeline, live_manifest, index, base_pair=(base_dir, base_entry)
        )
        audio_dir, audio_entry = audio_resolved if audio_resolved is not None else (base_dir, base_entry)
        has_audio_override = audio_entry is not base_entry or audio_dir != base_dir

        box = timeline.boxes[index]
        base_video, base_audio = store.load_segment_latents(base_dir, base_entry)
        base_ctx = int(base_entry.get("context_frames") or 0)
        base_total_l = timing.frames_for_tokens(base_video.shape[2])
        rendered = rules.played_frames(timeline, index)
        trim_in, trim_end, _ = stacks._box_trim(timeline, index)
        visible = max(1, trim_end - trim_in)
        has_trim = trim_in > 0 or trim_end < rendered

        if has_audio_override:
            if not store.has_segment_latents(audio_dir, audio_entry):
                raise ValueError(f"H3 Timeline: clip {index + 1}'s audio_source_take is missing its latent file")
            _, override_audio_raw = store.load_segment_latents(audio_dir, audio_entry)
            clip_start_l = (base_ctx + trim_in) if trim_in > 0 else 0
            clip_end_l = base_ctx + trim_end
            flat_span = (clip_end_l - clip_start_l) if has_trim else base_total_l
            override_out_ctx = 0 if trim_in > 0 else base_ctx
            sliced_override = slice_audio_latent_window(
                override_audio_raw,
                audio_entry,
                trim_in,
                override_out_ctx,
                flat_span,
                base_context_frames=base_ctx,
                strict=True,
                clip_label=f"clip {index + 1}",
            ).to(device=base_audio.device, dtype=base_audio.dtype)
            needed_ticks = sliced_override.shape[-1]
            if has_trim:
                base_audio = base_audio[:1].clone()
                dest_tick = max(0, min(timing.ticks_for_frames(clip_start_l), base_audio.shape[-1] - needed_ticks))
                base_audio[..., dest_tick:dest_tick + needed_ticks] = sliced_override
            else:
                base_audio = sliced_override.clone()

        active = stacks._active_patches(folder, timeline, live_manifest, index, base_entry)

        # Compute stitched H3 video + audio latents.
        full_video_item = None
        full_audio_item = None
        if not has_trim:
            video_items = [item for item in active if "video" in patches.patch_channels(item[0])]
            audio_items = [item for item in active if "audio" in patches.patch_channels(item[0])]
            if len(video_items) == 1:
                vp, vp_dir, vp_entry = video_items[0]
                if vp.get("kind") in ("ai_chunk", "keyframe_chunk") and vp_entry is not None and stacks._is_full_clip_patch(vp_entry, rendered):
                    full_video_item = (vp, vp_dir, vp_entry)
            if len(audio_items) == 1:
                ap, ap_dir, ap_entry = audio_items[0]
                a_mode = stacks.normalize_audio_mode(ap.get("audio_mode"))
                a_is_ai = ap.get("kind") in ("ai_chunk", "keyframe_chunk") or a_mode == "ai_audio_only"
                if a_is_ai and ap_entry is not None and stacks._is_full_clip_patch(ap_entry, rendered):
                    full_audio_item = (ap, ap_dir, ap_entry)

        full_video_patch_id = full_video_item[0]["id"] if full_video_item is not None else None
        full_audio_patch_id = full_audio_item[0]["id"] if full_audio_item is not None else None

        loaded_full_video = None
        loaded_full_audio = None
        if full_video_item is not None:
            vp, vp_dir, vp_entry = full_video_item
            v_lat, a_lat = store.load_segment_latents(vp_dir or folder, vp_entry)
            if v_lat.shape[2] != base_video.shape[2] or v_lat.shape[3:] != base_video.shape[3:]:
                raise ValueError(
                    f"H3 Timeline: patch {vp['id']!r} latent shape {tuple(v_lat.shape)} "
                    f"does not match base shape {tuple(base_video.shape)}"
                )
            loaded_full_video = v_lat[:1].clone()
            if full_audio_patch_id == vp["id"]:
                loaded_full_audio = a_lat[:1].clone()

        if full_audio_item is not None and loaded_full_audio is None:
            ap, ap_dir, ap_entry = full_audio_item
            v_lat, a_lat = store.load_segment_latents(ap_dir or folder, ap_entry)
            if v_lat.shape[2] != base_video.shape[2] or v_lat.shape[3:] != base_video.shape[3:]:
                raise ValueError(
                    f"H3 Timeline: patch {ap['id']!r} latent shape {tuple(v_lat.shape)} "
                    f"does not match base shape {tuple(base_video.shape)}"
                )
            loaded_full_audio = a_lat[:1].clone()

        all_full_clip = bool(active) and not has_trim and all(
            ("video" not in patches.patch_channels(p) or p["id"] == full_video_patch_id)
            and ("audio" not in patches.patch_channels(p) or p["id"] == full_audio_patch_id)
            for p, _, _ in active
        )

        if all_full_clip:
            out_video = loaded_full_video if loaded_full_video is not None else base_video[:1].clone()
            out_audio = loaded_full_audio if loaded_full_audio is not None else base_audio[:1].clone()
            out_ctx = base_ctx
            out_frames = base_total_l
            out_played = rendered
        else:
            full_video = loaded_full_video if loaded_full_video is not None else base_video[:1].clone()
            full_audio = loaded_full_audio if loaded_full_audio is not None else base_audio[:1].clone()
            clip_start_l = (base_ctx + trim_in) if trim_in > 0 else 0
            clip_end_l = base_ctx + trim_end
            clip_end_on_grid = (
                (clip_end_l - clip_start_l) >= patches.GRID_BASE
                and (clip_end_l - clip_start_l - patches.GRID_BASE) % GRID_STEP == 0
            )

            for patch, patch_dir, patch_entry in active:
                channels = patches.patch_channels(patch)
                write_video = "video" in channels and patch["id"] != full_video_patch_id
                write_audio = "audio" in channels and patch["id"] != full_audio_patch_id
                if not write_video and not write_audio:
                    continue
                if patch_entry is None or not store.has_segment_latents(patch_dir or folder, patch_entry):
                    raise ValueError(f"H3 Timeline: patch {patch['id']!r} is missing its latent file")
                p_video, p_audio = store.load_segment_latents(patch_dir or folder, patch_entry)
                if p_video.shape[3:] != full_video.shape[3:]:
                    raise ValueError(f"H3 Timeline: patch {patch['id']!r} resolution does not match base clip")
                start_l = base_ctx + int(patch["in_frame"])
                end_l = base_ctx + int(patch["out_frame"])
                if start_l % GRID_STEP != 0:
                    raise ValueError(f"H3 Timeline: patch {patch['id']!r} start {start_l} is off the 17-frame grid")
                t0 = (start_l // GRID_STEP) * 5
                if end_l == base_total_l:
                    t1 = full_video.shape[2]
                elif end_l % GRID_STEP == 0:
                    t1 = (end_l // GRID_STEP) * 5
                elif end_l == clip_end_l and clip_end_on_grid:
                    t1 = ((end_l - patches.GRID_BASE) // GRID_STEP) * 5 + 2
                else:
                    raise ValueError(f"H3 Timeline: patch {patch['id']!r} end {end_l} is off the 17-frame grid")

                p_ctx = int(patch_entry.get("context_frames") or 0)
                p_origin = stacks._patch_origin_frame(patch_entry, base_context_frames=base_ctx)
                if patch_entry.get("latent_is_full_clip") or (p_origin > 0 and p_video.shape[2] == full_video.shape[2]):
                    p_start_l = start_l
                else:
                    p_start_l = (int(patch["in_frame"]) - p_origin) + p_ctx
                if p_start_l % GRID_STEP != 0:
                    raise ValueError(f"H3 Timeline: patch {patch['id']!r} source offset {p_start_l} is off the 17-frame grid")
                pt0 = (p_start_l // GRID_STEP) * 5
                tok_count = t1 - t0
                if pt0 < 0 or pt0 + tok_count > p_video.shape[2]:
                    raise ValueError(f"H3 Timeline: patch {patch['id']!r} has too few video latent tokens")
                if write_video:
                    full_video[:, :, t0:t1] = p_video[:1, :, pt0:pt0 + tok_count].to(
                        device=full_video.device, dtype=full_video.dtype
                    )
                if write_audio and stacks.normalize_audio_mode(patch.get("audio_mode")) in ("regenerate", "ai_audio_only"):
                    a0 = timing.ticks_for_frames(start_l)
                    a1 = min(full_audio.shape[-1], timing.ticks_for_frames(end_l))
                    pa0 = timing.ticks_for_frames(p_start_l)
                    ac = min(max(0, a1 - a0), max(0, p_audio.shape[-1] - pa0))
                    if ac > 0:
                        full_audio[..., a0:a0 + ac] = p_audio[:1, ..., pa0:pa0 + ac].to(
                            device=full_audio.device, dtype=full_audio.dtype
                        )

            if has_trim:
                span_l = clip_end_l - clip_start_l
                out_video, out_audio = latents.window(full_video, full_audio, clip_start_l, span_l)
                out_ctx = 0 if trim_in > 0 else base_ctx
                out_frames = span_l
                out_played = visible
            else:
                out_video, out_audio = full_video, full_audio
                out_ctx = base_ctx
                out_frames = base_total_l
                out_played = rendered

        # Materialize composited video + audio via stacks so delivery codec/HDR/FPS/audio stay exact.
        stack_entry = stacks.ensure_clip_stack(folder, timeline, live_manifest, index, crf=crf)
        if stack_entry is None or not stack_entry.get("video"):
            raise ValueError(f"H3 Timeline: clip {index + 1} has no video to flatten")
        stack_dir = folder if stack_entry is not base_entry else base_dir
        out_wave, out_sr = _build_flattened_waveform(
            folder, stack_dir, stack_entry, audio_dir, audio_entry, out_ctx, out_played
        )

        now, created = nodes.unique_created(folder, live_manifest)

        # Stage the copied .mp4, base _overlap.mp4 sidecar (when incoming video is intact), and edge frames
        # BEFORE archiving box.id/patches, so archive_box never moves source files out from under us.
        cont = resolve_flatten_continuity(
            base_dir,
            base_entry,
            audio_entry,
            trim_in,
            active,
            freeze=stacks._box_freeze(timeline, index),
            retimed=stacks._is_retimed(timeline, index),
            switch=stacks._switch(timeline, index, None),
            clip_id=box.id,
            out_ctx_override=out_ctx,
        )
        video_aliases, audio_aliases = resolve_flatten_outgoing_lineage(
            base_entry,
            audio_entry,
            rendered,
            trim_in,
            trim_end,
            out_ctx,
            active,
            freeze=stacks._box_freeze(timeline, index),
            retimed=stacks._is_retimed(timeline, index),
            switch=stacks._switch(timeline, index, None),
            clip_id=box.id,
            exclude_created=created,
        )

        src_mp4 = os.path.join(stack_dir, stack_entry["video"]["file"])
        if not os.path.isfile(src_mp4):
            raise ValueError(f"H3 Timeline: clip {index + 1}'s video {stack_entry['video']['file']!r} is missing")
        fd, staged_mp4 = tempfile.mkstemp(dir=folder, prefix=".h3c_flatten_", suffix=".tmp.mp4")
        os.close(fd)
        staged_overlap = None
        src_overlap = cont.overlap_source
        base_overlap_meta = cont.overlap_meta
        if src_overlap is not None:
            ofd, staged_overlap = tempfile.mkstemp(dir=folder, prefix=".h3c_flatten_overlap_", suffix=".tmp.mp4")
            os.close(ofd)
        new_stem = None
        takes_before = None
        try:
            head_h = stacks.head_handle_frames(stack_entry)
            tail_h = stacks.tail_handle_frames(stack_entry)
            if head_h > 0 or tail_h > 0:
                vis_audio = (
                    (out_wave[:, timing.sample_at_frame(out_ctx, out_sr):], out_sr)
                    if (out_wave is not None and out_sr)
                    else None
                )
                start_f, count_f = media.window_at_fps(
                    head_h, out_played, stack_entry["video"].get("fps") or FPS
                )
                written, note = media.build_full_video(
                    staged_mp4,
                    [(src_mp4, start_f, count_f)],
                    vis_audio,
                    crf,
                    codec=stack_entry["video"].get("codec") or "H.264",
                    temporary=staged_mp4 + ".part.mp4",
                )
                if written is None:
                    raise ValueError(
                        note or f"H3 Timeline: failed to slice stacked video for clip {index + 1}"
                    )
                video_frames = (
                    media._source_frames(staged_mp4, 0, None)
                    or count_f
                )
            else:
                shutil.copy2(src_mp4, staged_mp4)
                video_frames = int(stack_entry["video"].get("frames") or out_played)
            if staged_overlap is not None and src_overlap is not None:
                shutil.copy2(src_overlap, staged_overlap)
            last_idx = max(0, video_frames - 1)
            edge_frames = media.read_frames(staged_mp4, [0, last_idx])
            first_rgb = edge_frames[0]
            last_rgb = edge_frames[last_idx]

            store.align(live_manifest, [b.id for b in timeline.boxes])
            new_stem = store.free_stem(folder, live_manifest, index + 1)
            dst_file = new_stem + ".mp4"
            dst_mp4 = os.path.join(folder, dst_file)
            os.replace(staged_mp4, dst_mp4)
            staged_mp4 = None
            dst_overlap_record = None
            if staged_overlap is not None:
                dst_overlap_file = new_stem + store.OVERLAP_SUFFIX
                dst_overlap_path = os.path.join(folder, dst_overlap_file)
                os.replace(staged_overlap, dst_overlap_path)
                staged_overlap = None
                if isinstance(base_overlap_meta, dict):
                    dst_overlap_record = {**base_overlap_meta, "file": dst_overlap_file}
                else:
                    dst_overlap_record = {
                        "file": dst_overlap_file,
                        "fps": stack_entry["video"].get("fps") or FPS,
                        "color_space": stack_entry["video"].get("color_space") or "sRGB",
                        "codec": stack_entry["video"].get("codec") or "H.264",
                    }

            width, height = latents.pixel_size(out_video)
            base_tl = {k: v for k, v in (base_entry.get("timeline") or {}).items() if k not in nodes.UNSAVED}
            base_settings = base_tl.get("settings") if isinstance(base_tl.get("settings"), dict) else {}
            eff_known = {**base_settings, **{k: v for k, v in (known or {}).items() if v is not None}}
            if context is not None:
                eff_context = int(context)
            elif eff_known.get("context_frames") not in (None, "", 0):
                eff_context = int(eff_known["context_frames"])
            elif base_ctx > 0:
                eff_context = base_ctx
            else:
                eff_context = 39
            parsed_after = copy.deepcopy(timeline)
            _apply_flattened_box_state(parsed_after, index, out_played, out_ctx=out_ctx)
            fresh_after = rules.is_fresh(parsed_after, index)
            slots_after = rules.box_slots(parsed_after, index, eff_context)
            flat_layout = rules.layout_key(parsed_after, index, eff_context)
            carry_audio = eff_known.get("carry_audio")
            if carry_audio is None:
                carry_audio = bool(audio_entry.get("carried_audio")) if not fresh_after else False
            flat_settings = rules.box_settings(
                fresh_after,
                slots_after.mode,
                eff_known.get("width") if eff_known.get("width") is not None else width,
                eff_known.get("height") if eff_known.get("height") is not None else height,
                eff_context,
                carry_audio,
                eff_known.get("ref_image_size"),
                audio_context_frames=eff_known.get("audio_context_frames", 0),
                trigger_words=eff_known.get("trigger_words", ""),
            )
            entry = {
                "index": index + 1,
                "stem": new_stem,
                "frames": out_frames,
                "context_frames": out_ctx,
                "carried_audio": bool(cont.incoming_audio_intact),
                "latent_width": width,
                "latent_height": height,
                "video": {
                    "file": dst_file,
                    "fps": stack_entry["video"].get("fps") or FPS,
                    "width": stack_entry["video"].get("width") or width,
                    "height": stack_entry["video"].get("height") or height,
                    "frames": video_frames,
                    "color_space": stack_entry["video"].get("color_space") or "sRGB",
                    "codec": stack_entry["video"].get("codec") or "H.264",
                },
                "audio_sample_rate": out_sr,
                "description": base_entry.get("description") or box.prompt or "",
                "created": created,
                "timeline": {
                    **base_tl,
                    "box": box.id,
                    "layout": flat_layout,
                    "mode": slots_after.mode,
                    "settings": flat_settings,
                    "seed": box.seed,
                    "flattened": True,
                    **scene_join.box_boundary_metadata(parsed_after.boxes[index]),
                },
            }
            if dst_overlap_record is not None:
                entry["video"]["overlap"] = dst_overlap_record
            if cont.carried_from:
                entry["carried_from"] = cont.carried_from
            if cont.audio_carried_from:
                entry["audio_carried_from"] = cont.audio_carried_from
            if cont.audio_pin is not None:
                entry["audio_pin"] = copy.deepcopy(cont.audio_pin)
            if video_aliases:
                entry["lineage_aliases"] = video_aliases
            if audio_aliases:
                entry["audio_lineage_aliases"] = audio_aliases
            if out_frames > out_ctx + out_played:
                entry["played"] = out_played

            store.save_first_frame(folder, entry, torch.from_numpy(first_rgb.astype("float32") / 255.0))
            store.save_last_frame(folder, entry, torch.from_numpy(last_rgb.astype("float32") / 255.0))
            store.save_segment(folder, entry, out_video, out_audio, out_wave)

            takes_before = len(live_manifest.get("takes") or [])
            store.archive_box(folder, live_manifest, box.id, now)
            if cleared_patch_ids and live_manifest.get("patches"):
                cleared_set = set(cleared_patch_ids)
                kept_patches = []
                for p_entry in live_manifest["patches"]:
                    if p_entry.get("patch") in cleared_set:
                        rel = store.move_take(folder, p_entry["stem"], now)
                        live_manifest.setdefault("takes", []).append(
                            {"patch": p_entry["patch"], "archived": created, "folder": rel}
                        )
                    else:
                        kept_patches.append(p_entry)
                live_manifest["patches"] = kept_patches

            for key in ("full_video", "draft_video", "preview_video", "partial_video"):
                live_manifest.pop(key, None)
            live_manifest["segments"].append(entry)
            live_manifest["segments"].sort(key=lambda e: e["index"])
            store.write_manifest(folder, live_manifest)
            if live_manifest is not manifest:
                manifest.clear()
                manifest.update(live_manifest)
        except BaseException:
            if takes_before is not None:
                archived_relatives = [
                    t["folder"] for t in (live_manifest.get("takes") or [])[takes_before:]
                    if isinstance(t, dict) and t.get("folder")
                ]
                if archived_relatives:
                    store.restore_takes(folder, archived_relatives)
            if new_stem:
                store.remove_stem_files(folder, new_stem)
            raise
        finally:
            if staged_mp4 and os.path.exists(staged_mp4):
                os.remove(staged_mp4)
            if staged_overlap and os.path.exists(staged_overlap):
                os.remove(staged_overlap)

    # Clear non-destructive edits and update length/exact on the parsed timeline object so callers observe the flattened state.
    _apply_flattened_box_state(timeline, index, out_played, out_ctx=out_ctx)

    return {
        "ok": True,
        "mode": "instant",
        "box": box.id,
        "index": index + 1,
        "entry": entry,
        "cleared_patches": cleared_patch_ids,
        "frames": out_played,
    }


def request(body: dict) -> dict:
    """HTTP handler payload for `POST /h3c/timeline/flatten`."""
    if not isinstance(body, dict):
        return {"ok": False, "error": "H3 Timeline: flatten requires a JSON object"}
    from . import timeline_node
    from .timeline_api.service import authorize_sequence

    try:
        authorize_sequence(body.get("name"), None, "save_segment")
        parsed, folder, known, context = timeline_node.read_request(body)
        with nodes.sequence_lock(folder):
            if takes.busy(folder):
                return {"ok": False, "error": takes.BUSY}
            box_id = body.get("box")
            if not isinstance(box_id, str) or not box_id:
                return {"ok": False, "error": "H3 Timeline: flatten needs a box id"}
            index = next((i for i, b in enumerate(parsed.boxes) if b.id == box_id), None)
            if index is None:
                return {"ok": False, "error": f"H3 Timeline: there is no box {box_id!r}"}
            manifest = timeline_node.saved_manifest(folder, parsed)
            eligibility = patches.check_flatten_eligibility(parsed, index, folder, manifest)
            if eligibility.blocked:
                if body.get("dry_run") is True:
                    return {
                        "ok": True,
                        "mode": eligibility.mode,
                        "blocked": True,
                        "reason": eligibility.reason,
                        "needs_audio_vae": bool(eligibility.needs_audio_vae),
                        "box": box_id,
                        "index": index + 1,
                    }
                return {"ok": False, "blocked": True, "error": f"H3 Timeline: {eligibility.reason}"}
            if eligibility.mode == "instant":
                if body.get("dry_run") is True:
                    return {
                        "ok": True,
                        "mode": "instant",
                        "reason": eligibility.reason,
                        "needs_audio_vae": False,
                        "box": box_id,
                        "index": index + 1,
                    }
                crf = int(body.get("crf", timeline_node.FULL_VIDEO_CRF))
                return flatten_instant_cpu(
                    folder, parsed, manifest, index, crf=crf, known=known, context=context
                )
            plan = build_gpu_flatten_plan(folder, parsed, manifest, index)
            return {
                "ok": True,
                "mode": "gpu",
                "reason": eligibility.reason,
                "needs_audio_vae": eligibility.needs_audio_vae,
                "box": box_id,
                "index": index + 1,
                "plan": plan,
            }
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
        return {"ok": False, "error": str(error)}
