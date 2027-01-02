"""Typed Timeline API document operations (including bidirectional NLE `extend_clip`)."""

from __future__ import annotations

from typing import Any

from .. import generative_extend
from .contracts import APIError


def extend_clip(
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
    halo_ticks: int = generative_extend.DEFAULT_HALO_TICKS,
    extend_prompt: str = "",
    seed: int | None = None,
    rendered_extend_done: str | None = None,
) -> generative_extend.GenerativeExtendPlan:
    """Apply a bidirectional NLE `extend_clip` (`head` or `tail`) edit to `document`, raising `APIError` on bad input."""
    try:
        return generative_extend.apply_extend_clip(
            document,
            box_id=box_id,
            box_index=box_index,
            direction=direction,
            delta_frames=delta_frames,
            snap_mode=snap_mode,
            context_frames=context_frames,
            ripple=ripple,
            carry_audio=carry_audio,
            audio_continuation=audio_continuation,
            audio_feather=audio_feather,
            halo_ticks=halo_ticks,
            extend_prompt=extend_prompt,
            seed=seed,
            rendered_extend_done=rendered_extend_done,
        )
    except ValueError as err:
        raise APIError("invalid_arguments", str(err), status=400) from err
