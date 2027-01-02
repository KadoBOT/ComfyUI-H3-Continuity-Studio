"""Bidirectional AI Generative Extend (Head Pre-Extend & Tail Extend) for H3 Continuity Studio.

Implements two Premiere-Pro-style NLE generative handle modes on MiniMax H3's `(1, 4, 4, 4, 4)`
5-token / 17-frame temporal phase grid:
1. `direction="tail"` (`+delta_frames` after clip end):
   - Uncovers existing non-destructive `trim_out` tail handle first when available.
   - Beyond rendered frames, plans and builds a forward H3 continuation latent (`latents.build_continuation`)
     carrying trailing `22f`/`39f`+ video tokens and 40 Hz audio ticks (`freeze` or `guide` + BigVGAN halo).
2. `direction="head"` (`+delta_frames` *before* raw frame 0):
   - Uncovers existing non-destructive `trim_in` head handle first when available.
   - Before frame 0 on fresh clips, plans and builds a reverse-anchored precursor latent leveraging
     `latents.build_ending` (`video[:, :, -tokens:]`, `video_mask = 0` suffix anchor) so H3 synthesizes
     missing lead-in action and room-tone landing seamlessly into frame 0, then losslessly stitches
     latent tokens (`stitch_extended_latents` / `build_headless_stitch_latents`) with zero VAE re-encode.

Pure-Python planning and timeline document operations run without importing `torch` or ComfyUI;
latent/audio tensor builders load `torch`, `comfy.nested_tensor`, `latents`, and `audio_halo` lazily.
"""

from __future__ import annotations

import copy
import math
from dataclasses import asdict, dataclass, replace
from typing import Any

from . import clip_edits
from .timing import (
    AUDIO_TICKS_PER_SECOND,
    FPS,
    GRID_STEP,
    audio_tail_start,
    frames_for_tokens,
    ticks_for_frames,
    tokens_for_frames,
)

GRID_BASE = 5
MAX_FRAMES = 362
LONG_MAX_FRAMES = 991
MAX_SEED = 2**64 - 1
DEFAULT_CONTEXT_FRAMES = 39
DEFAULT_HALO_TICKS = 40
MAX_HALO_TICKS = 128
MAX_AUDIO_FEATHER = 16

DIRECTIONS = ("head", "tail")
SNAP_MODES = ("grid", "exact")
AUDIO_CONTINUATION_MODES = ("freeze", "guide")


def _is_int(value: Any) -> bool:
    return type(value) is int


def _is_number(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def snap_box_frames(frames: int, fresh: bool) -> int:
    """Nearest length on H3's frame grid: `17k + 5` for fresh clips, `17k` for continuing clips (`k >= 1`)."""
    offset = GRID_BASE if fresh else 0
    return GRID_STEP * max(1, round((frames - offset) / GRID_STEP)) + offset


def ceiling_grid_frames(frames: int, fresh: bool) -> int:
    """Smallest length on H3's frame grid `>= frames`: `17k + 5` for fresh clips, `17k` for continuing clips."""
    offset = GRID_BASE if fresh else 0
    return GRID_STEP * max(1, math.ceil((frames - offset) / GRID_STEP)) + offset


def validate_anchor_context_frames(context_frames: int) -> int:
    """Validate that `context_frames` lies on H3's `17k + 5` phase-0 anchor grid (`>= 5`)."""
    if not _is_int(context_frames) or context_frames < GRID_BASE or (context_frames - GRID_BASE) % GRID_STEP != 0:
        raise ValueError(
            f"context_frames ({context_frames!r}) must be an integer on the H3 17k+5 grid (>= 5, e.g. 22 or 39)."
        )
    return context_frames


def _resolve_anchor_context(
    requested_context: int,
    available_latent_frames: int,
    generated_new_frames: int,
    max_frames: int,
) -> int:
    """Clamp `requested_context` to `<= available_latent_frames` on `17k + 5` and shrink if needed to fit `max_frames`."""
    validate_anchor_context_frames(requested_context)
    if available_latent_frames < GRID_BASE:
        raise ValueError(f"Source clip latent frames ({available_latent_frames}) must be at least {GRID_BASE}.")
    max_avail_grid = GRID_BASE + GRID_STEP * ((available_latent_frames - GRID_BASE) // GRID_STEP)
    anchor = min(requested_context, max_avail_grid)
    while anchor + generated_new_frames > max_frames and anchor >= GRID_BASE + GRID_STEP:
        anchor -= GRID_STEP
    if anchor + generated_new_frames > max_frames:
        raise ValueError(
            f"Generative extend run ({anchor + generated_new_frames} frames) exceeds max_frames ({max_frames})."
        )
    return anchor


@dataclass(frozen=True)
class GenerativeExtendPlan:
    """Deterministic plan for bidirectional NLE handle reveal and H3 latent synthesis."""

    direction: str
    mode: str
    snap_mode: str
    requested_delta_frames: int
    effective_added_frames: int
    revealed_handle_frames: int
    generative_requested_frames: int
    generated_new_frames: int
    generated_new_tokens: int
    needs_generation: bool
    anchor_context_frames: int
    anchor_tokens: int
    run_total_frames: int
    run_total_tokens: int
    run_audio_ticks: int
    previous_rendered_frames: int
    new_box_frames: int
    new_trim_in: int
    new_trim_out: int | None
    visible_frames_before: int
    visible_frames_after: int
    head_frame_shift: int
    carry_audio: bool
    audio_continuation: str
    audio_feather: int
    halo_ticks: int
    prompt: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_box_spec(self, *, seed: int | None = None) -> dict[str, Any] | None:
        """Compact persisted spec stored at `box['generative_extend']` when GPU generation is required."""
        if not self.needs_generation:
            return None
        spec: dict[str, Any] = {
            "direction": self.direction,
            "mode": self.mode,
            "snap_mode": self.snap_mode,
            "requested_delta_frames": self.requested_delta_frames,
            "effective_added_frames": self.effective_added_frames,
            "revealed_handle_frames": self.revealed_handle_frames,
            "generated_new_frames": self.generated_new_frames,
            "generated_new_tokens": self.generated_new_tokens,
            "anchor_context_frames": self.anchor_context_frames,
            "anchor_tokens": self.anchor_tokens,
            "run_total_frames": self.run_total_frames,
            "run_total_tokens": self.run_total_tokens,
            "run_audio_ticks": self.run_audio_ticks,
            "previous_rendered_frames": self.previous_rendered_frames,
            "head_frame_shift": self.head_frame_shift,
            "carry_audio": self.carry_audio,
            "audio_continuation": self.audio_continuation,
            "audio_feather": self.audio_feather,
            "halo_ticks": self.halo_ticks,
        }
        if self.prompt:
            spec["prompt"] = self.prompt
        if seed is not None:
            spec["seed"] = seed
        return spec


def plan_generative_extend(
    rendered_frames: int,
    direction: str,
    delta_frames: int,
    *,
    trim_in: int = 0,
    trim_out: int | None = None,
    fresh: bool = True,
    context_frames: int = DEFAULT_CONTEXT_FRAMES,
    timeline_context_frames: int | None = None,
    snap_mode: str = "grid",
    max_frames: int = MAX_FRAMES,
    carry_audio: bool = True,
    audio_continuation: str = "freeze",
    audio_feather: int = 0,
    halo_ticks: int = DEFAULT_HALO_TICKS,
    imported: bool = False,
    has_freeze: bool = False,
    raw_box_frames: int | None = None,
    prompt: str = "",
) -> GenerativeExtendPlan:
    """Plan a bidirectional NLE clip extension (`head` or `tail`).

    Uncovers existing non-destructive `trim_in` / `trim_out` handles first; only any remaining
    overflow schedules an H3 `17k + 5` continuation (`tail_continuation`) or reverse-anchored
    precursor (`head_precursor`) latent generation pass.
    """
    if not _is_int(rendered_frames) or rendered_frames < 1:
        raise ValueError("rendered_frames must be a positive integer.")
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be 'head' or 'tail', got {direction!r}.")
    if not _is_int(delta_frames) or delta_frames < 1:
        raise ValueError("delta_frames must be a positive integer (>= 1).")
    if not _is_int(trim_in) or trim_in < 0 or trim_in >= rendered_frames:
        raise ValueError(f"trim_in ({trim_in!r}) must be an integer in [0, {rendered_frames}).")
    if trim_out is not None and (not _is_int(trim_out) or not trim_in < trim_out <= rendered_frames):
        raise ValueError(f"trim_out ({trim_out!r}) must be an integer in ({trim_in}, {rendered_frames}].")
    if type(fresh) is not bool:
        raise ValueError("fresh must be a boolean.")
    if snap_mode not in SNAP_MODES:
        raise ValueError(f"snap_mode must be 'grid' or 'exact', got {snap_mode!r}.")
    if not _is_int(max_frames) or max_frames < 22:
        raise ValueError(f"max_frames ({max_frames!r}) must be an integer >= 22.")
    validate_anchor_context_frames(context_frames)
    tl_ctx = context_frames if timeline_context_frames is None else validate_anchor_context_frames(timeline_context_frames)
    if type(carry_audio) is not bool:
        raise ValueError("carry_audio must be a boolean.")
    if audio_continuation not in AUDIO_CONTINUATION_MODES:
        raise ValueError(f"audio_continuation must be 'freeze' or 'guide', got {audio_continuation!r}.")
    if not _is_int(audio_feather) or not 0 <= audio_feather <= MAX_AUDIO_FEATHER:
        raise ValueError(f"audio_feather must be an integer from 0 to {MAX_AUDIO_FEATHER}.")
    if not _is_int(halo_ticks) or not 0 <= halo_ticks <= MAX_HALO_TICKS:
        raise ValueError(f"halo_ticks must be an integer from 0 to {MAX_HALO_TICKS}.")
    if not isinstance(prompt, str):
        raise ValueError("prompt must be a string.")

    eff_trim_out = rendered_frames if trim_out is None else trim_out
    visible_before = eff_trim_out - trim_in
    preserved_box_frames = rendered_frames if raw_box_frames is None else int(raw_box_frames)

    if direction == "tail":
        avail_tail = max(0, rendered_frames - eff_trim_out)
        revealed = min(delta_frames, avail_tail)
        rem = delta_frames - revealed
        if rem == 0:
            uncovered_end = eff_trim_out + revealed
            new_trim_out = None if uncovered_end >= rendered_frames else uncovered_end
            return GenerativeExtendPlan(
                direction="tail",
                mode="handle_reveal",
                snap_mode=snap_mode,
                requested_delta_frames=delta_frames,
                effective_added_frames=revealed,
                revealed_handle_frames=revealed,
                generative_requested_frames=0,
                generated_new_frames=0,
                generated_new_tokens=0,
                needs_generation=False,
                anchor_context_frames=0,
                anchor_tokens=0,
                run_total_frames=0,
                run_total_tokens=0,
                run_audio_ticks=0,
                previous_rendered_frames=rendered_frames,
                new_box_frames=preserved_box_frames,
                new_trim_in=trim_in,
                new_trim_out=new_trim_out,
                visible_frames_before=visible_before,
                visible_frames_after=visible_before + revealed,
                head_frame_shift=0,
                carry_audio=carry_audio,
                audio_continuation=audio_continuation,
                audio_feather=audio_feather,
                halo_ticks=halo_ticks,
                prompt=prompt,
            )

        if imported or has_freeze:
            raise ValueError(
                "Cannot generatively extend an imported or freeze-frame clip beyond its rendered media handle."
            )

        target_raw = rendered_frames + rem
        base_grid = ceiling_grid_frames(rendered_frames, fresh)
        grid_target = max(ceiling_grid_frames(target_raw, fresh), base_grid + GRID_STEP)
        max_box_frames = max_frames if fresh else (max_frames - tl_ctx)
        if grid_target > max_box_frames:
            raise ValueError(
                f"Tail-extended clip length ({grid_target} frames) exceeds H3 box limit ({max_box_frames} frames)."
            )

        generated_new_frames = grid_target - base_grid
        generated_new_tokens = (generated_new_frames // GRID_STEP) * 5
        avail_latent_frames = base_grid if fresh else (tl_ctx + base_grid)
        anchor_ctx = _resolve_anchor_context(context_frames, avail_latent_frames, generated_new_frames, max_frames)
        anchor_toks = tokens_for_frames(anchor_ctx)
        run_total = anchor_ctx + generated_new_frames
        run_toks = tokens_for_frames(run_total)
        run_ticks = ticks_for_frames(run_total)

        new_trim_out = target_raw if (snap_mode == "exact" and target_raw < grid_target) else None
        eff_end_after = grid_target if new_trim_out is None else new_trim_out
        visible_after = eff_end_after - trim_in
        return GenerativeExtendPlan(
            direction="tail",
            mode="tail_continuation",
            snap_mode=snap_mode,
            requested_delta_frames=delta_frames,
            effective_added_frames=visible_after - visible_before,
            revealed_handle_frames=revealed,
            generative_requested_frames=rem,
            generated_new_frames=generated_new_frames,
            generated_new_tokens=generated_new_tokens,
            needs_generation=True,
            anchor_context_frames=anchor_ctx,
            anchor_tokens=anchor_toks,
            run_total_frames=run_total,
            run_total_tokens=run_toks,
            run_audio_ticks=run_ticks,
            previous_rendered_frames=rendered_frames,
            new_box_frames=grid_target,
            new_trim_in=trim_in,
            new_trim_out=new_trim_out,
            visible_frames_before=visible_before,
            visible_frames_after=visible_after,
            head_frame_shift=0,
            carry_audio=carry_audio,
            audio_continuation=audio_continuation,
            audio_feather=audio_feather,
            halo_ticks=halo_ticks,
            prompt=prompt,
        )

    # direction == "head"
    avail_head = max(0, trim_in)
    revealed = min(delta_frames, avail_head)
    rem = delta_frames - revealed
    if rem == 0:
        new_trim_in = trim_in - revealed
        return GenerativeExtendPlan(
            direction="head",
            mode="handle_reveal",
            snap_mode=snap_mode,
            requested_delta_frames=delta_frames,
            effective_added_frames=revealed,
            revealed_handle_frames=revealed,
            generative_requested_frames=0,
            generated_new_frames=0,
            generated_new_tokens=0,
            needs_generation=False,
            anchor_context_frames=0,
            anchor_tokens=0,
            run_total_frames=0,
            run_total_tokens=0,
            run_audio_ticks=0,
            previous_rendered_frames=rendered_frames,
            new_box_frames=preserved_box_frames,
            new_trim_in=new_trim_in,
            new_trim_out=trim_out,
            visible_frames_before=visible_before,
            visible_frames_after=visible_before + revealed,
            head_frame_shift=0,
            carry_audio=carry_audio,
            audio_continuation=audio_continuation,
            audio_feather=audio_feather,
            halo_ticks=halo_ticks,
            prompt=prompt,
        )

    if imported or has_freeze:
        raise ValueError(
            "Cannot generatively pre-extend an imported or freeze-frame clip before frame 0."
        )
    if not fresh:
        raise ValueError(
            "Generative head pre-extend before frame 0 requires a fresh clip (first clip or cut=True); "
            "reveal within trim_in or extend the preceding clip's tail instead."
        )

    generated_new_frames = GRID_STEP * max(1, math.ceil(rem / GRID_STEP))
    generated_new_tokens = (generated_new_frames // GRID_STEP) * 5
    base_grid = ceiling_grid_frames(rendered_frames, True)
    new_box_frames = generated_new_frames + base_grid
    if new_box_frames > max_frames:
        raise ValueError(
            f"Head-extended clip length ({new_box_frames} frames) exceeds H3 box limit ({max_frames} frames)."
        )

    anchor_ctx = _resolve_anchor_context(context_frames, base_grid, generated_new_frames, max_frames)
    anchor_toks = tokens_for_frames(anchor_ctx)
    run_total = anchor_ctx + generated_new_frames
    run_toks = tokens_for_frames(run_total)
    run_ticks = ticks_for_frames(run_total)

    shift = generated_new_frames
    shifted_end = eff_trim_out + shift
    new_trim_out = None if shifted_end >= new_box_frames else shifted_end
    new_trim_in = (generated_new_frames - rem) if snap_mode == "exact" else 0
    eff_end_after = new_box_frames if new_trim_out is None else new_trim_out
    visible_after = eff_end_after - new_trim_in

    return GenerativeExtendPlan(
        direction="head",
        mode="head_precursor",
        snap_mode=snap_mode,
        requested_delta_frames=delta_frames,
        effective_added_frames=visible_after - visible_before,
        revealed_handle_frames=revealed,
        generative_requested_frames=rem,
        generated_new_frames=generated_new_frames,
        generated_new_tokens=generated_new_tokens,
        needs_generation=True,
        anchor_context_frames=anchor_ctx,
        anchor_tokens=anchor_toks,
        run_total_frames=run_total,
        run_total_tokens=run_toks,
        run_audio_ticks=run_ticks,
        previous_rendered_frames=rendered_frames,
        new_box_frames=new_box_frames,
        new_trim_in=new_trim_in,
        new_trim_out=new_trim_out,
        visible_frames_before=visible_before,
        visible_frames_after=visible_after,
        head_frame_shift=shift,
        carry_audio=carry_audio,
        audio_continuation=audio_continuation,
        audio_feather=audio_feather,
        halo_ticks=halo_ticks,
        prompt=prompt,
    )


def _tracks_enabled(tl: dict[str, Any]) -> bool:
    return isinstance(tl.get("tracks"), list)


def _raw_box_frames(box: dict[str, Any]) -> int:
    if box.get("frames") is not None:
        if not _is_number(box["frames"]):
            raise ValueError("Box frames must be a finite number.")
        val = round(box["frames"])
    elif box.get("seconds") is not None:
        if not _is_number(box["seconds"]):
            raise ValueError("Box seconds must be a finite number.")
        val = round(box["seconds"] * FPS)
    else:
        raise ValueError(f"Box {box.get('id')!r} requires frames or seconds.")
    if val < 1:
        raise ValueError(f"Box {box.get('id')!r} must have at least 1 frame.")
    return int(val)


def _box_played_and_visible(tl: dict[str, Any], index: int) -> tuple[int, int, int | None, int, bool]:
    boxes = tl.get("boxes") or []
    box = boxes[index]
    fresh = _is_fresh_dict(tl, index)
    freeze = box.get("freeze")
    is_freeze = isinstance(freeze, dict)
    if is_freeze and _is_int(freeze.get("frames")):
        rendered = freeze["frames"]
    else:
        raw_f = _raw_box_frames(box)
        if box.get("exact") is True or box.get("imported") is True:
            rendered = raw_f
        else:
            rendered = snap_box_frames(raw_f, fresh)
    trim_in = box.get("trim_in")
    if trim_in is None:
        ti = 0
    elif _is_int(trim_in) and trim_in >= 0:
        ti = trim_in
    else:
        raise ValueError(f"Box {box.get('id')!r} trim_in must be a nonnegative integer.")
    raw_to = box.get("trim_out")
    if raw_to is not None and (not _is_int(raw_to) or raw_to <= ti):
        raise ValueError(f"Box {box.get('id')!r} trim_out must be an integer greater than trim_in.")
    eff_to = rendered if raw_to is None else min(rendered, raw_to)
    trimmed = max(0, eff_to - ti)
    visible = trimmed if (is_freeze or trimmed <= 0) else clip_edits.box_retimed_frames(trimmed, box)
    return rendered, ti, raw_to, visible, fresh


def _previous_index_dict(tl: dict[str, Any], index: int, *, adjacent: bool = True) -> int | None:
    boxes = tl.get("boxes") or []
    if not _tracks_enabled(tl):
        return index - 1 if index > 0 else None
    if not 0 <= index < len(boxes):
        return None
    box = boxes[index]
    track = box.get("track")
    target_start = box.get("start", 0)
    before: int | None = None
    best_start: int | None = None
    for i, other in enumerate(boxes):
        if not isinstance(other, dict) or other.get("track") != track:
            continue
        start = other.get("start", 0)
        if start < target_start or (start == target_start and i < index):
            if best_start is None or start > best_start or (start == best_start and (before is None or i > before)):
                before = i
                best_start = start
    if before is None:
        return None
    if adjacent:
        _, _, _, prev_vis, _ = _box_played_and_visible(tl, before)
        if boxes[before].get("start", 0) + prev_vis != target_start:
            return None
    return before


def _following_index_dict(tl: dict[str, Any], index: int) -> int | None:
    boxes = tl.get("boxes") or []
    if not _tracks_enabled(tl):
        return index + 1 if index + 1 < len(boxes) else None
    if not 0 <= index < len(boxes):
        return None
    box = boxes[index]
    track = box.get("track")
    target_start = box.get("start", 0)
    after: int | None = None
    best_start: int | None = None
    for i, other in enumerate(boxes):
        if not isinstance(other, dict) or other.get("track") != track:
            continue
        start = other.get("start", 0)
        if start > target_start or (start == target_start and i > index):
            if best_start is None or start < best_start or (start == best_start and (after is None or i < after)):
                after = i
                best_start = start
    if after is None:
        return None
    _, _, _, vis, _ = _box_played_and_visible(tl, index)
    if target_start + vis != boxes[after].get("start", 0):
        return None
    return after


def _is_fresh_dict(tl: dict[str, Any], index: int) -> bool:
    boxes = tl.get("boxes") or []
    if not 0 <= index < len(boxes):
        return True
    return bool(boxes[index].get("cut")) or _previous_index_dict(tl, index, adjacent=False) is None


def _last_clip_index_dict(tl: dict[str, Any]) -> int | None:
    boxes = tl.get("boxes") or []
    if not boxes:
        return None
    if not _tracks_enabled(tl):
        return len(boxes) - 1
    tracks = tl.get("tracks") or []
    priority = {t["id"]: i for i, t in enumerate(tracks) if isinstance(t, dict) and isinstance(t.get("id"), str)}
    spans = []
    for i, box in enumerate(boxes):
        if not isinstance(box, dict):
            continue
        start = box.get("start") if _is_int(box.get("start")) else 0
        _, _, _, vis, _ = _box_played_and_visible(tl, i)
        spans.append((i, start, start + vis, priority.get(box.get("track"), -1)))
    if not spans:
        return None
    max_end = max(s[2] for s in spans)
    at_end = [
        s for s in spans
        if s[2] == max_end and (_following_index_dict(tl, s[0]) is None or _is_fresh_dict(tl, _following_index_dict(tl, s[0])))
    ]
    if not at_end:
        return None
    return max(at_end, key=lambda s: (s[3], s[0]))[0]


def _cleanup_loop_flags_dict(tl: dict[str, Any]) -> None:
    boxes = tl.get("boxes") or []
    last_idx = _last_clip_index_dict(tl)
    for idx, box in enumerate(boxes):
        if not isinstance(box, dict):
            continue
        disallowed = bool(box.get("imported") is True or box.get("freeze") or box.get("layers"))
        if idx != last_idx or box.get("loop_to_start") is not True or disallowed:
            box.pop("loop_to_start", None)


def _shift_head_coordinates(tl: dict[str, Any], box: dict[str, Any], shift: int) -> None:
    """Shift clip-local frame indices on `box` (and cross-box `memories` targeting `box`) by `+shift` (`17 * j`)."""
    clip_edits.shift_head_coordinates(tl, box, shift)


def _coalesce_pending_extend(
    existing: dict[str, Any],
    *,
    box_id: str,
    rendered: int,
    trim_in: int,
    raw_trim_out: int | None,
    fresh: bool,
    direction: str,
    delta_frames: int,
    snap_mode: str,
    eff_ctx: int,
    tl_ctx: int,
    max_frames: int,
    eff_carry_audio: bool,
    eff_audio_cont: str,
    eff_audio_feather: int,
    halo_ticks: int,
    extend_prompt: str,
    seed: int | None,
) -> tuple[GenerativeExtendPlan, int, int | None]:
    """Coalesce a same-direction generative extend onto an unrendered pending spec, returning (plan, coord_shift, merged_seed)."""
    existing_dir = existing.get("direction")
    if direction != existing_dir:
        raise ValueError(
            f"Cannot generatively extend box {box_id!r} on {direction!r} while a pending "
            f"{existing_dir!r} generative_extend is unrendered; render the pending {existing_dir} extend first."
        )
    existing_prompt = str(existing.get("prompt") or "")
    if existing_prompt and extend_prompt and extend_prompt != existing_prompt:
        raise ValueError(
            f"Conflicting extend_prompt for pending {direction!r} extend on box {box_id!r}; "
            "render the pending extend first or omit the conflicting prompt override."
        )
    merged_prompt = extend_prompt or existing_prompt

    existing_seed = existing.get("seed")
    if existing_seed is not None and seed is not None and seed != existing_seed:
        raise ValueError(
            f"Conflicting seed ({seed} != {existing_seed}) for pending {direction!r} extend on box {box_id!r}; "
            "render the pending extend first or omit the conflicting seed override."
        )
    merged_seed = existing_seed if seed is None else seed

    prev_rendered = existing.get("previous_rendered_frames")
    if not _is_int(prev_rendered) or prev_rendered < 1:
        raise ValueError(
            f"Pending generative_extend on box {box_id!r} is missing valid previous_rendered_frames; "
            "render or clear the pending extend first."
        )
    prev_head_shift = int(existing.get("head_frame_shift") or 0)
    eff_trim_out = rendered if raw_trim_out is None else raw_trim_out
    trimmed_before = max(0, eff_trim_out - trim_in)
    validate_anchor_context_frames(eff_ctx)
    validate_anchor_context_frames(tl_ctx)

    if direction == "tail":
        avail_tail = max(0, rendered - eff_trim_out)
        revealed = min(delta_frames, avail_tail)
        rem = delta_frames - revealed
        target_raw = rendered + rem
        cur_grid = ceiling_grid_frames(rendered, fresh)
        grid_target = max(ceiling_grid_frames(target_raw, fresh), cur_grid + GRID_STEP)
        max_box_frames = max_frames if fresh else (max_frames - tl_ctx)
        if grid_target > max_box_frames:
            raise ValueError(
                f"Tail-extended clip length ({grid_target} frames) exceeds H3 box limit ({max_box_frames} frames)."
            )
        anchor_base_grid = ceiling_grid_frames(prev_rendered, fresh)
        generated_new_frames = grid_target - anchor_base_grid
        if generated_new_frames < GRID_STEP or generated_new_frames % GRID_STEP != 0:
            raise ValueError(
                f"Pending tail extend on box {box_id!r} cannot coalesce from previous_rendered_frames={prev_rendered} "
                f"to {grid_target}; render the pending extend first."
            )
        generated_new_tokens = (generated_new_frames // GRID_STEP) * 5
        avail_latent_frames = anchor_base_grid if fresh else (tl_ctx + anchor_base_grid)
        anchor_ctx = _resolve_anchor_context(eff_ctx, avail_latent_frames, generated_new_frames, max_frames)
        anchor_toks = tokens_for_frames(anchor_ctx)
        run_total = anchor_ctx + generated_new_frames
        run_toks = tokens_for_frames(run_total)
        run_ticks = ticks_for_frames(run_total)
        new_trim_out = target_raw if (snap_mode == "exact" and target_raw < grid_target) else None
        eff_end_after = grid_target if new_trim_out is None else new_trim_out
        trimmed_after = max(0, eff_end_after - trim_in)
        plan = GenerativeExtendPlan(
            direction="tail",
            mode="tail_continuation",
            snap_mode=snap_mode,
            requested_delta_frames=delta_frames,
            effective_added_frames=trimmed_after - trimmed_before,
            revealed_handle_frames=revealed,
            generative_requested_frames=rem,
            generated_new_frames=generated_new_frames,
            generated_new_tokens=generated_new_tokens,
            needs_generation=True,
            anchor_context_frames=anchor_ctx,
            anchor_tokens=anchor_toks,
            run_total_frames=run_total,
            run_total_tokens=run_toks,
            run_audio_ticks=run_ticks,
            previous_rendered_frames=prev_rendered,
            new_box_frames=grid_target,
            new_trim_in=trim_in,
            new_trim_out=new_trim_out,
            visible_frames_before=trimmed_before,
            visible_frames_after=trimmed_after,
            head_frame_shift=0,
            carry_audio=eff_carry_audio,
            audio_continuation=eff_audio_cont,
            audio_feather=eff_audio_feather,
            halo_ticks=halo_ticks,
            prompt=merged_prompt,
        )
        return plan, 0, merged_seed

    # direction == "head"
    if not fresh:
        raise ValueError(
            "Generative head pre-extend before frame 0 requires a fresh clip (first clip or cut=True); "
            "reveal within trim_in or extend the preceding clip's tail instead."
        )
    avail_head = max(0, trim_in)
    revealed = min(delta_frames, avail_head)
    rem = delta_frames - revealed
    additional_gen = GRID_STEP * max(1, math.ceil(rem / GRID_STEP))
    cur_grid = ceiling_grid_frames(rendered, True)
    new_box_frames = additional_gen + cur_grid
    if new_box_frames > max_frames:
        raise ValueError(
            f"Head-extended clip length ({new_box_frames} frames) exceeds H3 box limit ({max_frames} frames)."
        )
    anchor_base_grid = ceiling_grid_frames(prev_rendered, True)
    generated_new_frames = new_box_frames - anchor_base_grid
    if generated_new_frames < GRID_STEP or generated_new_frames % GRID_STEP != 0:
        raise ValueError(
            f"Pending head extend on box {box_id!r} cannot coalesce from previous_rendered_frames={prev_rendered} "
            f"to {new_box_frames}; render the pending extend first."
        )
    generated_new_tokens = (generated_new_frames // GRID_STEP) * 5
    anchor_ctx = _resolve_anchor_context(eff_ctx, anchor_base_grid, generated_new_frames, max_frames)
    anchor_toks = tokens_for_frames(anchor_ctx)
    run_total = anchor_ctx + generated_new_frames
    run_toks = tokens_for_frames(run_total)
    run_ticks = ticks_for_frames(run_total)
    net_head_shift = additional_gen
    total_head_shift = prev_head_shift + net_head_shift
    shifted_end = eff_trim_out + net_head_shift
    new_trim_out = None if shifted_end >= new_box_frames else shifted_end
    new_trim_in = (additional_gen - rem) if snap_mode == "exact" else 0
    eff_end_after = new_box_frames if new_trim_out is None else new_trim_out
    trimmed_after = max(0, eff_end_after - new_trim_in)
    plan = GenerativeExtendPlan(
        direction="head",
        mode="head_precursor",
        snap_mode=snap_mode,
        requested_delta_frames=delta_frames,
        effective_added_frames=trimmed_after - trimmed_before,
        revealed_handle_frames=revealed,
        generative_requested_frames=rem,
        generated_new_frames=generated_new_frames,
        generated_new_tokens=generated_new_tokens,
        needs_generation=True,
        anchor_context_frames=anchor_ctx,
        anchor_tokens=anchor_toks,
        run_total_frames=run_total,
        run_total_tokens=run_toks,
        run_audio_ticks=run_ticks,
        previous_rendered_frames=prev_rendered,
        new_box_frames=new_box_frames,
        new_trim_in=new_trim_in,
        new_trim_out=new_trim_out,
        visible_frames_before=trimmed_before,
        visible_frames_after=trimmed_after,
        head_frame_shift=total_head_shift,
        carry_audio=eff_carry_audio,
        audio_continuation=eff_audio_cont,
        audio_feather=eff_audio_feather,
        halo_ticks=halo_ticks,
        prompt=merged_prompt,
    )
    return plan, net_head_shift, merged_seed


def apply_extend_clip(
    document: dict[str, Any],
    *,
    box_id: str | None = None,
    box_index: int | None = None,
    direction: str,
    delta_frames: int,
    snap_mode: str = "grid",
    context_frames: int | None = None,
    ripple: bool = True,
    carry_audio: bool | None = None,
    audio_continuation: str | None = None,
    audio_feather: int | None = None,
    halo_ticks: int = DEFAULT_HALO_TICKS,
    extend_prompt: str = "",
    seed: int | None = None,
    rendered_extend_done: str | None = None,
) -> GenerativeExtendPlan:
    """Apply a bidirectional NLE `extend_clip` edit to an authored project document in-place."""
    if not isinstance(document, dict):
        raise ValueError("Document must be a JSON object.")
    tl = document.setdefault("timeline", {"version": 1, "boxes": []})
    if not isinstance(tl, dict):
        raise ValueError("Document timeline must be a JSON object.")
    boxes = tl.setdefault("boxes", [])
    if not isinstance(boxes, list) or not boxes:
        raise ValueError("Timeline has no clips to extend.")

    if box_id is not None:
        if not isinstance(box_id, str) or not box_id.strip():
            raise ValueError("box_id must be a non-empty string.")
        idx = next((i for i, b in enumerate(boxes) if isinstance(b, dict) and b.get("id") == box_id), None)
        if idx is None:
            raise ValueError(f"Timeline box {box_id!r} not found.")
    elif box_index is not None:
        if not _is_int(box_index) or not 0 <= box_index < len(boxes):
            raise ValueError(f"Timeline box index {box_index!r} out of range.")
        idx = box_index
    else:
        raise ValueError("extend_clip requires box_id or box_index.")

    box = boxes[idx]
    if not isinstance(box, dict) or not isinstance(box.get("id"), str) or not box["id"]:
        raise ValueError("Target timeline box must be a JSON object with a non-empty id.")
    if type(ripple) is not bool:
        raise ValueError("ripple must be a boolean.")
    if seed is not None and (not _is_int(seed) or not 0 <= seed <= MAX_SEED):
        raise ValueError(f"seed must be an integer between 0 and {MAX_SEED}.")

    settings = document.get("settings") if isinstance(document.get("settings"), dict) else {}
    raw_tl_ctx = settings.get("context_frames", DEFAULT_CONTEXT_FRAMES)
    tl_ctx = int(raw_tl_ctx) if _is_int(raw_tl_ctx) and raw_tl_ctx >= GRID_BASE and (raw_tl_ctx - GRID_BASE) % GRID_STEP == 0 else DEFAULT_CONTEXT_FRAMES
    eff_ctx = tl_ctx if context_frames is None else context_frames
    eff_carry_audio = bool(settings.get("carry_audio", True)) if carry_audio is None else carry_audio
    eff_audio_cont = tl.get("audio_continuation", "freeze") if audio_continuation is None else audio_continuation
    eff_audio_feather = tl.get("audio_feather", 0) if audio_feather is None else audio_feather
    max_frames = tl.get("max_frames", MAX_FRAMES) if _is_int(tl.get("max_frames")) else MAX_FRAMES

    rendered, trim_in, raw_trim_out, visible_before, fresh = _box_played_and_visible(tl, idx)
    has_freeze = isinstance(box.get("freeze"), dict)
    imported = box.get("imported") is True
    raw_f = rendered if has_freeze else _raw_box_frames(box)

    if _tracks_enabled(tl):
        clip_start_before = int(box.get("start", 0))
    else:
        clip_start_before = sum(_box_played_and_visible(tl, i)[3] for i in range(idx))
    clip_end_before = clip_start_before + visible_before

    existing_spec = box.get("generative_extend")
    existing_fp = spec_fingerprint(existing_spec)
    has_pending = existing_fp is not None and existing_fp != rendered_extend_done

    plan = plan_generative_extend(
        rendered,
        direction,
        delta_frames,
        trim_in=trim_in,
        trim_out=raw_trim_out,
        fresh=fresh,
        context_frames=eff_ctx,
        timeline_context_frames=tl_ctx,
        snap_mode=snap_mode,
        max_frames=max_frames,
        carry_audio=eff_carry_audio,
        audio_continuation=eff_audio_cont,
        audio_feather=eff_audio_feather,
        halo_ticks=halo_ticks,
        imported=imported,
        has_freeze=has_freeze,
        raw_box_frames=raw_f,
        prompt=extend_prompt,
    )

    coord_shift = plan.head_frame_shift
    effective_seed = seed
    coalescing = False
    if plan.needs_generation and has_pending:
        plan, coord_shift, effective_seed = _coalesce_pending_extend(
            existing_spec,
            box_id=box["id"],
            rendered=rendered,
            trim_in=trim_in,
            raw_trim_out=raw_trim_out,
            fresh=fresh,
            direction=direction,
            delta_frames=delta_frames,
            snap_mode=snap_mode,
            eff_ctx=eff_ctx,
            tl_ctx=tl_ctx,
            max_frames=max_frames,
            eff_carry_audio=eff_carry_audio,
            eff_audio_cont=eff_audio_cont,
            eff_audio_feather=eff_audio_feather,
            halo_ticks=halo_ticks,
            extend_prompt=extend_prompt,
            seed=seed,
        )
        coalescing = True

    visible_after = plan.visible_frames_after if has_freeze else clip_edits.box_retimed_frames(plan.visible_frames_after, box)
    added = visible_after - visible_before
    if _tracks_enabled(tl):
        track_id = box.get("track")
        if direction == "tail":
            if not ripple:
                next_starts = [
                    int(other.get("start", 0))
                    for i, other in enumerate(boxes)
                    if i != idx and isinstance(other, dict) and other.get("track") == track_id
                    and int(other.get("start", 0)) >= clip_end_before
                ]
                if next_starts and clip_end_before + added > min(next_starts):
                    raise ValueError(
                        f"Tail extend of {box['id']!r} by {added} frames overlaps clip starting at frame "
                        f"{min(next_starts)} on track {track_id!r}; set ripple=True or shorten delta_frames."
                    )
        else:  # direction == "head"
            if not ripple:
                new_start = clip_start_before - added
                if new_start < 0:
                    raise ValueError(
                        f"Head extend of {box['id']!r} by {added} frames with ripple=False would place start "
                        f"at {new_start} (< 0); set ripple=True."
                    )
                prev_ends = [
                    int(other.get("start", 0)) + _box_played_and_visible(tl, i)[3]
                    for i, other in enumerate(boxes)
                    if i != idx and isinstance(other, dict) and other.get("track") == track_id
                    and int(other.get("start", 0)) < clip_start_before
                ]
                if prev_ends and new_start < max(prev_ends):
                    raise ValueError(
                        f"Head extend of {box['id']!r} by {added} frames with ripple=False overlaps preceding "
                        f"clip ending at frame {max(prev_ends)} on track {track_id!r}; set ripple=True."
                    )

    # Apply non-destructive trim and/or generative extension geometry to the target box.
    if plan.needs_generation:
        box["frames"] = plan.new_box_frames
        box.pop("seconds", None)
        box.pop("exact", None)
    if plan.new_trim_in > 0:
        box["trim_in"] = plan.new_trim_in
    else:
        box.pop("trim_in", None)
    if plan.new_trim_out is not None:
        box["trim_out"] = plan.new_trim_out
    else:
        box.pop("trim_out", None)

    if coord_shift > 0:
        _shift_head_coordinates(tl, box, coord_shift)

    spec = plan.to_box_spec(seed=effective_seed)
    if spec is not None:
        if coalescing and isinstance(existing_spec, dict):
            prev_req = existing_spec.get("requested_delta_frames")
            prev_eff = existing_spec.get("effective_added_frames")
            prev_rev = existing_spec.get("revealed_handle_frames")
            if _is_int(prev_req) and prev_req > 0:
                spec["requested_delta_frames"] = prev_req + delta_frames
            if _is_int(prev_eff) and prev_eff > 0:
                spec["effective_added_frames"] = prev_eff + plan.effective_added_frames
            if _is_int(prev_rev) and prev_rev >= 0:
                spec["revealed_handle_frames"] = prev_rev + plan.revealed_handle_frames
        box["generative_extend"] = spec

    # Apply track & marker ripple updates.
    if _tracks_enabled(tl):
        track_id = box.get("track")
        if ripple:
            for i, other in enumerate(boxes):
                if i == idx or not isinstance(other, dict) or other.get("track") != track_id:
                    continue
                if int(other.get("start", 0)) >= clip_end_before:
                    other["start"] = int(other.get("start", 0)) + added
        elif direction == "head":
            box["start"] = clip_start_before - added

    if ripple:
        marker_origin = clip_start_before if direction == "head" else clip_end_before
        for marker in tl.get("markers") or ():
            if isinstance(marker, dict) and _is_int(marker.get("frame")) and marker["frame"] >= marker_origin:
                marker["frame"] += added

    reqs = tl.setdefault("requires", [])
    if not isinstance(reqs, list):
        reqs = []
        tl["requires"] = reqs
    if "clip-edits-1" not in reqs:
        reqs.append("clip-edits-1")
    _cleanup_loop_flags_dict(tl)
    return replace(plan, visible_frames_before=visible_before, visible_frames_after=visible_after)


# ---------------------------------------------------------------------------
# PyTorch / ComfyUI H3 Latent & BigVGAN Audio Handle Builders
# ---------------------------------------------------------------------------


def _unpack_source_av(source_video: Any, source_audio: Any, node: str):
    from . import latents

    if isinstance(source_video, dict) and "samples" in source_video:
        return latents.split_h3_latent(source_video, node)
    if hasattr(source_video, "is_nested") and getattr(source_video, "is_nested", False):
        tensors = source_video.tensors
        return tensors[0], tensors[1]
    return source_video, source_audio


def _validate_av_tensors(video: Any, audio: Any | None, node: str, *, require_audio: bool = True) -> tuple[int, int]:
    import torch

    if not isinstance(video, torch.Tensor) or video.ndim != 5 or video.shape[0] < 1 or video.shape[1] != 24:
        raise ValueError(f"{node}: expected 5D H3 video latent [B, 24, T, H, W].")
    source_frames = frames_for_tokens(int(video.shape[2]))
    tokens_for_frames(source_frames)  # ensures 17k + 5 phase grid
    if audio is None:
        if require_audio:
            raise ValueError(f"{node}: expected 4D H3 audio latent [B, C, 2, T_a].")
        return source_frames, 0
    if not isinstance(audio, torch.Tensor) or audio.ndim != 4 or audio.shape[0] < 1 or audio.shape[-1] < 1:
        raise ValueError(f"{node}: expected 4D H3 audio latent [B, C, 2, T_a].")
    return source_frames, int(audio.shape[-1])


def _resolve_builder_plan(
    source_frames: int,
    plan_or_new_frames: GenerativeExtendPlan | int,
    *,
    expected_direction: str,
    context_frames: int,
    max_frames: int,
    carry_audio: bool,
    audio_continuation: str,
    audio_feather: int,
    halo_ticks: int,
) -> GenerativeExtendPlan:
    if isinstance(plan_or_new_frames, GenerativeExtendPlan):
        plan = plan_or_new_frames
        if plan.direction != expected_direction:
            raise ValueError(f"Expected GenerativeExtendPlan with direction={expected_direction!r}, got {plan.direction!r}.")
        if not plan.needs_generation:
            raise ValueError("GenerativeExtendPlan is handle_reveal only and needs no latent generation.")
        return plan
    if not _is_int(plan_or_new_frames) or plan_or_new_frames < 1:
        raise ValueError("new_frames must be a positive integer or GenerativeExtendPlan.")
    # Allow total extended length > DEFAULT MAX_FRAMES when building standalone extension runs.
    eff_max_box = max(max_frames, source_frames + GRID_STEP * math.ceil(plan_or_new_frames / GRID_STEP))
    generated_new = GRID_STEP * max(1, math.ceil(plan_or_new_frames / GRID_STEP))
    anchor_ctx = _resolve_anchor_context(context_frames, source_frames, generated_new, max_frames)
    run_total = anchor_ctx + generated_new
    return GenerativeExtendPlan(
        direction=expected_direction,
        mode="tail_continuation" if expected_direction == "tail" else "head_precursor",
        snap_mode="grid",
        requested_delta_frames=plan_or_new_frames,
        effective_added_frames=generated_new,
        revealed_handle_frames=0,
        generative_requested_frames=plan_or_new_frames,
        generated_new_frames=generated_new,
        generated_new_tokens=(generated_new // GRID_STEP) * 5,
        needs_generation=True,
        anchor_context_frames=anchor_ctx,
        anchor_tokens=tokens_for_frames(anchor_ctx),
        run_total_frames=run_total,
        run_total_tokens=tokens_for_frames(run_total),
        run_audio_ticks=ticks_for_frames(run_total),
        previous_rendered_frames=source_frames,
        new_box_frames=min(eff_max_box, source_frames + generated_new),
        new_trim_in=0,
        new_trim_out=None,
        visible_frames_before=source_frames,
        visible_frames_after=source_frames + generated_new,
        head_frame_shift=generated_new if expected_direction == "head" else 0,
        carry_audio=carry_audio,
        audio_continuation=audio_continuation,
        audio_feather=audio_feather,
        halo_ticks=halo_ticks,
    )


def _sanitize_anchor_keyframes(
    positive: Any,
    *,
    direction: str,
    anchor_context_frames: int,
    generated_new_frames: int,
    run_total_frames: int,
) -> Any:
    """Strip video `minimax_keyframes` landing inside frozen anchor ranges without mutating caller inputs.

    - Tail extension freezes `[0, anchor_context_frames - 1]`.
    - Head pre-extend freezes `[generated_new_frames, run_total_frames - 1]`, positive out-of-range indices
      `>= run_total_frames`, and negative suffix indices such as `-1`.
    - Preserves audio-only `cond_audio` keyframes (`latent is None and audio_latent is not None`).
    - Strips empty `"minimax_keyframes"` (matching `latents.drop_guides_before`) and never aliases caller `meta`.
    """
    if positive is None:
        return None
    out = []
    for item in positive:
        if not (isinstance(item, (list, tuple)) and len(item) >= 2 and isinstance(item[1], dict)):
            out.append(item)
            continue
        embedding, meta = item[0], item[1]
        keyframes = meta.get("minimax_keyframes")
        if not keyframes:
            new_meta = {k: v for k, v in meta.items() if k != "minimax_keyframes"}
            out.append([embedding, new_meta])
            continue
        kept = []
        for kf in keyframes:
            if not isinstance(kf, dict):
                kept.append(kf)
                continue
            if kf.get("latent") is None and kf.get("audio_latent") is not None:
                kept.append(kf)
                continue
            rfi = kf.get("resolved_frame_index")
            if isinstance(rfi, bool) or not isinstance(rfi, (int, float)) or not math.isfinite(rfi):
                kept.append(kf)
                continue
            eff_rfi = (run_total_frames + rfi) if rfi < 0 else rfi
            if direction == "tail":
                in_frozen = 0 <= eff_rfi < anchor_context_frames
            else:
                in_frozen = eff_rfi >= generated_new_frames or rfi == -1
            if not in_frozen:
                kept.append(kf)
        new_meta = {k: v for k, v in meta.items() if k != "minimax_keyframes"}
        if kept:
            new_meta["minimax_keyframes"] = kept
        out.append([embedding, new_meta])
    return out


def build_tail_extend_latent(
    source_video: Any,
    source_audio: Any,
    plan_or_new_frames: GenerativeExtendPlan | int,
    *,
    context_frames: int = DEFAULT_CONTEXT_FRAMES,
    max_frames: int = LONG_MAX_FRAMES,
    carry_audio: bool = True,
    audio_continuation: str = "freeze",
    audio_context_frames: int = 0,
    audio_feather: int = 0,
    noise_vae: Any = None,
    positive: Any = None,
    halo_ticks: int = DEFAULT_HALO_TICKS,
    latent: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a forward H3 tail-extension latent carrying trailing `22f`/`39f`+ video tokens and BigVGAN audio halo."""
    import comfy.nested_tensor
    import torch

    from . import latents

    node = "H3 Tail Generative Extend"
    src_v, src_a = _unpack_source_av(source_video, source_audio, node)
    source_frames, source_ticks = _validate_av_tensors(src_v, src_a, node, require_audio=True)
    plan = _resolve_builder_plan(
        source_frames,
        plan_or_new_frames,
        expected_direction="tail",
        context_frames=context_frames,
        max_frames=max_frames,
        carry_audio=carry_audio,
        audio_continuation=audio_continuation,
        audio_feather=audio_feather,
        halo_ticks=halo_ticks,
    )

    if latent is None:
        empty_v = torch.zeros(
            (1, 24, plan.run_total_tokens, int(src_v.shape[3]), int(src_v.shape[4])),
            device=src_v.device,
            dtype=src_v.dtype,
        )
        empty_a = torch.zeros(
            (1, int(src_a.shape[1]), int(src_a.shape[2]), plan.run_audio_ticks),
            device=src_a.device,
            dtype=src_a.dtype,
        )
        latent = {"samples": comfy.nested_tensor.NestedTensor((empty_v, empty_a))}

    out, carried_video, carried_audio, carried_ticks = latents.build_continuation(
        latent,
        src_v,
        src_a,
        plan.anchor_context_frames,
        plan.carry_audio,
        node=node,
        audio_context_frames=audio_context_frames,
        noise_vae=noise_vae,
        audio_feather=plan.audio_feather,
        audio_continuation=plan.audio_continuation,
    )

    positive_out = _sanitize_anchor_keyframes(
        positive,
        direction="tail",
        anchor_context_frames=plan.anchor_context_frames,
        generated_new_frames=plan.generated_new_frames,
        run_total_frames=plan.run_total_frames,
    )
    if plan.carry_audio and plan.audio_continuation == "guide" and positive_out is not None:
        guide_audio, target_start_tick, _ = latents.extract_audio_guide(
            source_frames, src_a, plan.anchor_context_frames, audio_context_frames
        )
        positive_out = latents.inject_audio_guide(
            positive_out, guide_audio, target_start_tick, max_ticks=plan.run_audio_ticks
        )

    eff_halo = min(plan.halo_ticks, source_ticks)
    halo_prepend = src_a[:1, ..., -eff_halo:].clone() if eff_halo > 0 else None

    result = dict(out)
    result.update(
        direction="tail",
        mode="tail_continuation",
        plan=plan,
        anchor_context_frames=plan.anchor_context_frames,
        anchor_tokens=plan.anchor_tokens,
        generated_new_frames=plan.generated_new_frames,
        generated_new_tokens=plan.generated_new_tokens,
        run_total_frames=plan.run_total_frames,
        run_total_tokens=plan.run_total_tokens,
        carried_video=carried_video,
        carried_audio=carried_audio,
        anchor_video=carried_video,
        anchor_audio=carried_audio,
        carried_ticks=carried_ticks,
        halo_ticks=eff_halo,
        halo_prepend_audio=halo_prepend,
        positive=positive_out,
    )
    return result


def build_head_pre_extend_latent(
    source_video: Any,
    source_audio: Any,
    plan_or_new_frames: GenerativeExtendPlan | int,
    *,
    context_frames: int = DEFAULT_CONTEXT_FRAMES,
    max_frames: int = LONG_MAX_FRAMES,
    carry_audio: bool = True,
    audio_continuation: str = "freeze",
    positive: Any = None,
    halo_ticks: int = DEFAULT_HALO_TICKS,
    latent: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a reverse-anchored precursor latent (`latents.build_ending`) freezing opening `22f`/`39f`+ tokens at the suffix.

    Freezes `source_video[:1, :, :anchor_tokens]` into `video[:, :, -anchor_tokens:]` with strictly binary
    `video_mask[:, :, -anchor_tokens:] == 0.0` (and `1.0` on the leading `5*j` precursor tokens) so H3
    synthesizes missing lead-in action and room-tone that lands seamlessly into raw frame 0.
    """
    import comfy.nested_tensor
    import torch

    from . import latents

    node = "H3 Head Generative Pre-Extend"
    src_v, src_a = _unpack_source_av(source_video, source_audio, node)
    source_frames, source_ticks = _validate_av_tensors(src_v, src_a, node, require_audio=True)
    plan = _resolve_builder_plan(
        source_frames,
        plan_or_new_frames,
        expected_direction="head",
        context_frames=context_frames,
        max_frames=max_frames,
        carry_audio=carry_audio,
        audio_continuation=audio_continuation,
        audio_feather=0,
        halo_ticks=halo_ticks,
    )

    if latent is None:
        empty_v = torch.zeros(
            (1, 24, plan.run_total_tokens, int(src_v.shape[3]), int(src_v.shape[4])),
            device=src_v.device,
            dtype=src_v.dtype,
        )
        empty_a = torch.zeros(
            (1, int(src_a.shape[1]), int(src_a.shape[2]), plan.run_audio_ticks),
            device=src_a.device,
            dtype=src_a.dtype,
        )
        latent = {"samples": comfy.nested_tensor.NestedTensor((empty_v, empty_a))}
    elif "noise_mask" in latent:
        raise ValueError(f"{node}: incoming latent already has a noise_mask; combining masks is not supported.")

    out, ending_video, ending_audio = latents.build_ending(
        latent,
        src_v,
        src_a,
        plan.anchor_context_frames,
        plan.carry_audio,
        start_frames=0,
        audio_continuation=plan.audio_continuation,
    )

    anchor_audio_ticks = ticks_for_frames(plan.anchor_context_frames)
    audio_anchor_start = audio_tail_start(plan.run_total_frames, plan.run_audio_ticks, plan.anchor_context_frames)

    positive_out = _sanitize_anchor_keyframes(
        positive,
        direction="head",
        anchor_context_frames=plan.anchor_context_frames,
        generated_new_frames=plan.generated_new_frames,
        run_total_frames=plan.run_total_frames,
    )
    if plan.carry_audio and plan.audio_continuation == "guide" and positive_out is not None:
        if source_ticks < anchor_audio_ticks:
            raise ValueError(f"{node}: source clip has only {source_ticks} audio ticks, fewer than {anchor_audio_ticks}.")
        guide_audio = src_a[:1, ..., :anchor_audio_ticks].clone()
        positive_out = latents.inject_audio_guide(
            positive_out, guide_audio, target_start_tick=audio_anchor_start, max_ticks=plan.run_audio_ticks
        )

    eff_halo = min(plan.halo_ticks, source_ticks)
    halo_append = src_a[:1, ..., :eff_halo].clone() if eff_halo > 0 else None

    result = dict(out)
    result.update(
        direction="head",
        mode="head_precursor",
        plan=plan,
        anchor_context_frames=plan.anchor_context_frames,
        anchor_tokens=plan.anchor_tokens,
        generated_new_frames=plan.generated_new_frames,
        generated_new_tokens=plan.generated_new_tokens,
        run_total_frames=plan.run_total_frames,
        run_total_tokens=plan.run_total_tokens,
        ending_video=ending_video,
        ending_audio=ending_audio,
        anchor_video=ending_video,
        anchor_audio=ending_audio,
        audio_anchor_start_tick=audio_anchor_start,
        carried_ticks=anchor_audio_ticks if plan.carry_audio else 0,
        halo_ticks=eff_halo,
        halo_append_audio=halo_append,
        positive=positive_out,
    )
    return result


def stitch_extended_latents(
    base_video: Any,
    base_audio: Any,
    ext_video: Any = None,
    ext_audio: Any = None,
    *,
    direction: str,
    context_frames: int = DEFAULT_CONTEXT_FRAMES,
    crossfade_ticks: int = 4,
    tolerance: float = 1e-5,
) -> dict[str, Any]:
    """Losslessly stitch a sampled head-precursor or tail-continuation latent onto `(base_video, base_audio)`.

    Preserves every original token of `base_video` bit-for-bit on H3's `(1, 4, 4, 4, 4)` `5k + 2` phase grid
    with zero VAE re-encoding, and joins 40 Hz audio latents via bit-exact frozen splice or adaptive raised-cosine
    crossfade aligned to `ticks_for_frames(stitched_frames)`.
    """
    import comfy.nested_tensor
    import torch

    from . import latents

    node = "H3 Stitch Extended Latents"
    if direction not in DIRECTIONS:
        raise ValueError(f"{node}: direction must be 'head' or 'tail', got {direction!r}.")
    validate_anchor_context_frames(context_frames)

    # Support 2-dict convenience form: stitch_extended_latents(base_latent_dict, ext_latent_dict, direction=...)
    if isinstance(base_video, dict) and isinstance(base_audio, dict) and ext_video is None and ext_audio is None:
        b_v, b_a = latents.split_h3_latent(base_video, node)
        e_v, e_a = latents.split_h3_latent(base_audio, node)
    else:
        b_v, b_a = _unpack_source_av(base_video, base_audio, node)
        e_v, e_a = _unpack_source_av(ext_video, ext_audio, node)

    base_frames, _ = _validate_av_tensors(b_v, b_a, node, require_audio=False)
    ext_frames, _ = _validate_av_tensors(e_v, e_a, node, require_audio=False)
    if (b_a is None) != (e_a is None):
        raise ValueError(f"{node}: base_audio and ext_audio must both be provided or both be None.")
    if tuple(b_v.shape[3:]) != tuple(e_v.shape[3:]):
        raise ValueError(
            f"{node}: spatial resolution mismatch between base {tuple(b_v.shape[3:])} and extension {tuple(e_v.shape[3:])}."
        )

    anchor_tokens = tokens_for_frames(context_frames)
    t_base = int(b_v.shape[2])
    t_ext = int(e_v.shape[2])
    if t_base < anchor_tokens:
        raise ValueError(
            f"{node}: base_video has {t_base} tokens ({base_frames}f), fewer than anchor_tokens ({anchor_tokens} for {context_frames}f)."
        )
    if t_ext <= anchor_tokens:
        raise ValueError(
            f"{node}: ext_video has {t_ext} tokens ({ext_frames}f); must exceed anchor_tokens ({anchor_tokens} for {context_frames}f)."
        )
    new_tokens = t_ext - anchor_tokens
    if new_tokens % 5 != 0:
        raise ValueError(
            f"{node}: extension adds {new_tokens} tokens, which is off H3's 5-token (17-frame) phase grid."
        )

    b_v1 = b_v[:1]
    e_v1 = e_v[:1].to(device=b_v1.device, dtype=b_v1.dtype)

    if direction == "head":
        anchor_max_diff = float((e_v1[:, :, -anchor_tokens:].float() - b_v1[:, :, :anchor_tokens].float()).abs().max().cpu())
        stitched_video = torch.cat([e_v1[:, :, :new_tokens], b_v1], dim=2)
    else:
        anchor_max_diff = float((e_v1[:, :, :anchor_tokens].float() - b_v1[:, :, -anchor_tokens:].float()).abs().max().cpu())
        stitched_video = torch.cat([b_v1, e_v1[:, :, anchor_tokens:]], dim=2)

    stitched_frames = frames_for_tokens(int(stitched_video.shape[2]))
    target_ticks = ticks_for_frames(stitched_frames)

    stitched_audio = None
    crossfaded = False
    if b_a is not None and e_a is not None:
        b_a1 = b_a[:1]
        e_a1 = e_a[:1].to(device=b_a1.device, dtype=b_a1.dtype)
        if direction == "head":
            stitched_audio, crossfaded = latents.stitch_audio_latents(
                e_a1,
                b_a1,
                ext_frames,
                context_frames,
                crossfade_ticks=crossfade_ticks,
                tolerance=tolerance,
            )
            cur_ticks = int(stitched_audio.shape[-1])
            if cur_ticks > target_ticks:
                stitched_audio = stitched_audio[..., cur_ticks - target_ticks :]
            elif cur_ticks < target_ticks:
                pad_n = target_ticks - cur_ticks
                stitched_audio = torch.cat(
                    [stitched_audio[..., :1].expand(-1, -1, -1, pad_n), stitched_audio], dim=-1
                )
        else:
            stitched_audio, crossfaded = latents.stitch_audio_latents(
                b_a1,
                e_a1,
                base_frames,
                context_frames,
                crossfade_ticks=crossfade_ticks,
                tolerance=tolerance,
            )
            cur_ticks = int(stitched_audio.shape[-1])
            if cur_ticks > target_ticks:
                stitched_audio = stitched_audio[..., :target_ticks]
            elif cur_ticks < target_ticks:
                pad_n = target_ticks - cur_ticks
                stitched_audio = torch.cat(
                    [stitched_audio, stitched_audio[..., -1:].expand(-1, -1, -1, pad_n)], dim=-1
                )

    samples = (
        comfy.nested_tensor.NestedTensor((stitched_video, stitched_audio))
        if stitched_audio is not None
        else stitched_video
    )
    return {
        "samples": samples,
        "video": stitched_video,
        "audio": stitched_audio,
        "direction": direction,
        "stitched_frames": stitched_frames,
        "stitched_tokens": int(stitched_video.shape[2]),
        "stitched_audio_ticks": int(stitched_audio.shape[-1]) if stitched_audio is not None else 0,
        "added_frames": stitched_frames - base_frames,
        "added_tokens": new_tokens,
        "audio_crossfaded": crossfaded,
        "anchor_max_diff": anchor_max_diff,
    }


def build_headless_stitch_latents(
    base_video: Any,
    base_audio: Any,
    precursor_video: Any = None,
    precursor_audio: Any = None,
    *,
    context_frames: int = DEFAULT_CONTEXT_FRAMES,
    crossfade_ticks: int = 4,
    tolerance: float = 1e-5,
) -> dict[str, Any]:
    """Losslessly prepend a reverse-anchored precursor latent onto `(base_video, base_audio)` with zero VAE re-encode."""
    return stitch_extended_latents(
        base_video,
        base_audio,
        precursor_video,
        precursor_audio,
        direction="head",
        context_frames=context_frames,
        crossfade_ticks=crossfade_ticks,
        tolerance=tolerance,
    )


def decode_extended_audio_halo(
    audio_vae: Any,
    audio_latent: Any,
    *,
    core_ticks: int = 256,
    halo_ticks: int = DEFAULT_HALO_TICKS,
    prepend_latent: Any = None,
    append_latent: Any = None,
    normalize: str = "raw",
):
    """Decode an extended or stitched 40 Hz audio latent using BigVGAN overlap-discard Halo continuity."""
    from . import audio_halo

    return audio_halo.decode_audio_halo(
        audio_vae,
        audio_latent,
        core_ticks=core_ticks,
        halo_ticks=halo_ticks,
        prepend_latent=prepend_latent,
        append_latent=append_latent,
        normalize=normalize,
    )


def spec_fingerprint(spec: dict[str, Any] | None) -> str | None:
    """Deterministic fingerprint for a pending `box['generative_extend']` spec, or None when inactive."""
    if not isinstance(spec, dict):
        return None
    direction = spec.get("direction")
    gen_new = spec.get("generated_new_frames")
    if direction not in DIRECTIONS or not _is_int(gen_new) or gen_new < 1:
        return None
    import hashlib
    import json

    canonical = {
        "direction": direction,
        "mode": spec.get("mode") or ("head_precursor" if direction == "head" else "tail_continuation"),
        "generated_new_frames": int(gen_new),
        "anchor_context_frames": int(spec.get("anchor_context_frames") or DEFAULT_CONTEXT_FRAMES),
        "previous_rendered_frames": int(spec.get("previous_rendered_frames") or 0),
        "head_frame_shift": int(spec.get("head_frame_shift") or 0),
        "carry_audio": bool(spec.get("carry_audio", True)),
        "audio_continuation": str(spec.get("audio_continuation") or "freeze"),
        "audio_feather": int(spec.get("audio_feather") or 0),
        "prompt": str(spec.get("prompt") or ""),
        "seed": spec.get("seed"),
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def verify_stitched_extend_length(
    stitched_frames: int,
    base_context_frames: int,
    target_box_frames: int | None,
    direction: str = "tail",
) -> None:
    """Verify stitched played frames match target_box_frames before saving or stamping generative_extend_done."""
    if not _is_int(target_box_frames) or target_box_frames < 1:
        raise ValueError(
            f"H3 Save Segment: stitched generative {direction} extend is missing valid target_box_frames "
            f"({target_box_frames!r}); refusing to stamp generative_extend_done."
        )
    actual_played = int(stitched_frames) - int(base_context_frames)
    if actual_played != int(target_box_frames):
        raise ValueError(
            f"H3 Save Segment: stitched generative {direction} extend produced {actual_played} played frames "
            f"({int(stitched_frames)} total - {int(base_context_frames)} context), "
            f"expected target_box_frames={int(target_box_frames)}."
        )


build_head_precursor_latent = build_head_pre_extend_latent
build_tail_extension_latent = build_tail_extend_latent
