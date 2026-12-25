"""Surgical non-windowed seam-straddling latent micro-refiner for joined MiniMax H3 chains.

Extracts bounded 39f (12-token) or 56f (17-token) H3-phase-aligned (`start_token % 5 == 0`) latent
windows straddling segment boundaries, constructs C1-continuous raised-cosine partial `denoise_mask`s
with strictly zeroed outer `>= 5`-token anchor margins across both video and 40 Hz audio streams, and
splices refined windows back into the full continuous chain latent losslessly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Sequence

import comfy.nested_tensor
import torch

from . import latents, timing

DEFAULT_WINDOW_FRAMES = 56  # 17 tokens: >=5 anchor tokens on each side + symmetric 4-token interior across 5q+2 seams
SUPPORTED_WINDOW_PRESETS = (39, 56)
MIN_ANCHOR_TOKENS = 5
DEFAULT_SEAM_DENOISE = 0.35
DEFAULT_POP_RATIO_THRESHOLD = 1.35
DEFAULT_LUMA_STEP_THRESHOLD = 6.0


@dataclass(frozen=True)
class SeamPosition:
    """Exact token, pixel-frame, and 40 Hz audio-tick coordinate of a continuing segment join."""

    seam_index: int
    left_segment_offset: int
    right_segment_offset: int
    token_index: int
    frame_index: int
    audio_tick: int


@dataclass(frozen=True)
class SeamWindowSpec:
    """H3-phase-aligned (`start_token % 5 == 0`) window geometry straddling one seam."""

    seam_token: int
    start_token: int
    window_tokens: int
    local_seam_token: int
    anchor_tokens: int
    start_frame: int
    window_frames: int
    audio_start_tick: int
    audio_ticks: int
    audio_left_anchor_ticks: int
    audio_right_anchor_ticks: int
    seam_denoise: float
    refine_audio: bool
    profile_center: float
    profile_plateau_half: float
    profile_ramp_radius: float


@dataclass
class SeamWindow:
    """Extracted standalone H3 AV latent window (`samples` + `noise_mask`) paired with its splice spec."""

    spec: SeamWindowSpec
    latent: dict[str, Any]
    video_blend_weights: torch.Tensor  # [1, 1, W_tok, 1, 1] float32 CPU in [0, 1], 0 on outer anchors
    audio_blend_weights: torch.Tensor  # [1, 1, 1, W_aud] float32 CPU in [0, 1], 0 on outer anchors


def resolve_part_seams(parts: Sequence[tuple[torch.Tensor, torch.Tensor | None, int]]) -> list[SeamPosition]:
    """Return exact `SeamPosition`s inside `latents.join_chain(parts)` for `(video, audio, context_frames)` tuples."""
    if len(parts) <= 1:
        return []
    seams: list[SeamPosition] = []
    cursor_tokens = 0
    for idx, (video, _audio, context_frames) in enumerate(parts):
        if idx == 0:
            cursor_tokens += int(video.shape[2])
            continue
        ctx_tokens = timing.tokens_for_frames(int(context_frames)) if context_frames else 0
        kept_tokens = int(video.shape[2]) - ctx_tokens
        if kept_tokens <= 0:
            raise ValueError(f"H3 Seam Refiner: segment at offset {idx} contributes {kept_tokens} new tokens.")
        frame_idx = timing.frames_for_tokens(cursor_tokens)
        seams.append(
            SeamPosition(
                seam_index=len(seams),
                left_segment_offset=idx - 1,
                right_segment_offset=idx,
                token_index=cursor_tokens,
                frame_index=frame_idx,
                audio_tick=timing.ticks_for_frames(frame_idx),
            )
        )
        cursor_tokens += kept_tokens
    return seams


def select_flagged_seams(
    seam_tokens: Sequence[int],
    seam_metrics: Sequence[dict[str, Any]] | None = None,
    *,
    chain_video: torch.Tensor | None = None,
    pop_ratio_threshold: float = DEFAULT_POP_RATIO_THRESHOLD,
    luma_step_threshold: float = DEFAULT_LUMA_STEP_THRESHOLD,
    latent_jump_ratio_threshold: float = 1.35,
    include_freeze: bool = True,
    include_flash: bool = True,
) -> list[int]:
    """Filter `seam_tokens` down to high-jump / frozen / flashing seams.

    - When `seam_metrics` (`seam_checks.video_join` dicts aligned 1:1 with `seam_tokens`) are supplied,
      flags seams with `join_pop_ratio > pop_ratio_threshold`, `abs(boundary_luma_step) > luma_step_threshold`,
      `seam_freeze == True`, or `seam_flash == True`.
    - Otherwise, when `chain_video` (`[B, 24, T, H, W]`) is supplied, measures local phase-normalized latent
      step ratio across each `seam_token` and flags jumps exceeding `latent_jump_ratio_threshold`.
    - When neither is supplied, returns all `seam_tokens` in ascending order.
    """
    ordered = [int(t) for t in seam_tokens]
    if seam_metrics is not None:
        if len(seam_metrics) != len(ordered):
            raise ValueError(
                f"H3 Seam Refiner: seam_metrics length ({len(seam_metrics)}) must match seam_tokens ({len(ordered)})."
            )
        flagged: list[int] = []
        for tok, metric in zip(ordered, seam_metrics):
            if not isinstance(metric, dict) or metric.get("status") != "ok":
                continue
            pop = metric.get("join_pop_ratio")
            luma = metric.get("boundary_luma_step")
            is_pop = pop is not None and float(pop) > float(pop_ratio_threshold)
            is_luma = luma is not None and abs(float(luma)) > float(luma_step_threshold)
            is_freeze = bool(include_freeze and metric.get("seam_freeze"))
            is_flash = bool(include_flash and metric.get("seam_flash"))
            if is_pop or is_luma or is_freeze or is_flash:
                flagged.append(tok)
        return flagged

    if chain_video is not None:
        if not torch.is_tensor(chain_video) or chain_video.ndim != 5:
            raise ValueError("H3 Seam Refiner: chain_video must be a 5D H3 video latent [B, 24, T, H, W].")
        total_t = int(chain_video.shape[2])
        vid = chain_video[:1].detach().float()
        flagged = []
        for tok in ordered:
            if tok <= 1 or tok >= total_t - 1:
                continue
            # Normalize per-step MAD by the pixel-frame duration of the destination token so 1f Phase-0
            # tokens and 4f Phase-1..4 tokens are compared on a common per-frame velocity scale.
            lo = max(1, tok - 5)
            hi = min(total_t, tok + 6)
            seam_rate = float((vid[:, :, tok] - vid[:, :, tok - 1]).abs().mean().item()) / float(
                timing.FRAME_PER_TOKEN[tok % 5]
            )
            neighbor_rates = [
                float((vid[:, :, k] - vid[:, :, k - 1]).abs().mean().item()) / float(timing.FRAME_PER_TOKEN[k % 5])
                for k in range(lo, hi)
                if k != tok
            ]
            if not neighbor_rates:
                continue
            neighbor_rates.sort()
            med = neighbor_rates[len(neighbor_rates) // 2]
            if med > 1e-8 and (seam_rate / med) > float(latent_jump_ratio_threshold):
                flagged.append(tok)
        return flagged

    return sorted(set(ordered))


def c1_raised_cosine_envelope(
    positions: torch.Tensor,
    center: float,
    plateau_half: float,
    ramp_radius: float,
    *,
    peak: float = 1.0,
) -> torch.Tensor:
    """Evaluate C1-continuous Tukey / plateau-raised-cosine envelope at 1D `positions`.

    For `d = |x - center|`:
      - `d <= plateau_half`: `peak`
      - `plateau_half < d < plateau_half + ramp_radius`: `peak * 0.5 * (1 + cos(pi * (d - plateau_half) / ramp_radius))`
      - `d >= plateau_half + ramp_radius`: `0.0` (exact)

    Both value and first derivative are continuous everywhere on R (`m' = 0` at `|x - c| = plateau_half`
    and `m = 0, m' = 0` at `|x - c| = plateau_half + ramp_radius`).
    """
    if ramp_radius <= 0.0:
        raise ValueError(f"H3 Seam Refiner: ramp_radius must be > 0, got {ramp_radius!r}.")
    if plateau_half < 0.0:
        raise ValueError(f"H3 Seam Refiner: plateau_half must be >= 0, got {plateau_half!r}.")
    x = positions.to(torch.float32)
    dist = (x - float(center)).abs()
    out = torch.zeros_like(x)

    in_plateau = dist <= float(plateau_half)
    in_ramp = (dist > float(plateau_half)) & (dist < float(plateau_half + ramp_radius))

    if bool(in_plateau.any()):
        out[in_plateau] = float(peak)
    if bool(in_ramp.any()):
        u = (dist[in_ramp] - float(plateau_half)) / float(ramp_radius)
        out[in_ramp] = float(peak) * 0.5 * (1.0 + torch.cos(math.pi * u))
    return out


def _validate_window_params(
    window_frames: int | str,
    anchor_tokens: int,
    seam_denoise: float,
) -> tuple[int, int, int, float]:
    w_frames = int(window_frames)
    w_tokens = timing.tokens_for_frames(w_frames)  # enforces 17k + 5 frame grid -> 5k + 2 tokens
    a_tokens = int(anchor_tokens)
    if a_tokens < MIN_ANCHOR_TOKENS:
        raise ValueError(
            f"H3 Seam Refiner: anchor_tokens must be >= {MIN_ANCHOR_TOKENS} for zero boundary error, got {anchor_tokens!r}."
        )
    if w_tokens - 2 * a_tokens < 2:
        raise ValueError(
            f"H3 Seam Refiner: window_frames={w_frames} ({w_tokens} tokens) is too short for two "
            f"{a_tokens}-token outer anchor margins plus >=2 interior seam tokens (use >= 39 frames)."
        )
    denoise = float(seam_denoise)
    if not math.isfinite(denoise) or not 0.0 < denoise <= 1.0:
        raise ValueError(f"H3 Seam Refiner: seam_denoise must be in (0.0, 1.0], got {seam_denoise!r}.")
    return w_frames, w_tokens, a_tokens, denoise


def plan_seam_window(
    total_tokens: int,
    total_audio_ticks: int,
    seam_token: int,
    *,
    window_frames: int | str = DEFAULT_WINDOW_FRAMES,
    anchor_tokens: int = MIN_ANCHOR_TOKENS,
    seam_denoise: float = DEFAULT_SEAM_DENOISE,
    refine_audio: bool = True,
    max_ramp_tokens: float = 2.0,
) -> SeamWindowSpec:
    """Compute H3-phase-aligned (`start_token % 5 == 0`) window bounds and C1 profile parameters for `seam_token`."""
    w_frames, w_tokens, a_tokens, denoise = _validate_window_params(window_frames, anchor_tokens, seam_denoise)
    if total_tokens < w_tokens:
        raise ValueError(
            f"H3 Seam Refiner: chain has {total_tokens} video tokens ({timing.frames_for_tokens(total_tokens)} frames), "
            f"fewer than seam window {w_tokens} tokens ({w_frames} frames)."
        )
    s_tok = int(seam_token)
    if not 1 <= s_tok < total_tokens:
        raise ValueError(f"H3 Seam Refiner: seam_token {s_tok} must lie strictly inside (0, {total_tokens}).")

    # Ideal phase-0 start places seam_token near the center of [start_token, start_token + w_tokens)
    # while strictly preserving (start_token % 5 == 0) so H3's (1, 4, 4, 4, 4) token cadence never shifts.
    max_aligned_start = ((total_tokens - w_tokens) // 5) * 5
    ideal_start = round((s_tok - 0.5 * w_tokens) / 5.0) * 5
    start_token = int(max(0, min(max_aligned_start, ideal_start)))
    assert start_token % 5 == 0

    local_seam = s_tok - start_token
    lo_zero = float(a_tokens - 1)
    hi_zero = float(w_tokens - a_tokens)
    plateau_half = 0.5  # pair of boundary tokens [center - 0.5, center + 0.5] reaches full seam_denoise peak
    min_center = lo_zero + plateau_half + 1.0
    max_center = hi_zero - plateau_half - 1.0
    ideal_center = float(local_seam) - 0.5
    center = max(min_center, min(max_center, ideal_center))
    avail_ramp = min(center - lo_zero, hi_zero - center) - plateau_half
    ramp_radius = max(1.0, min(avail_ramp, float(max_ramp_tokens)))

    start_frame = timing.frames_for_tokens(start_token)
    w_audio_ticks = timing.ticks_for_frames(w_frames)
    if total_audio_ticks < w_audio_ticks:
        raise ValueError(
            f"H3 Seam Refiner: chain has {total_audio_ticks} audio ticks, fewer than {w_audio_ticks} needed for {w_frames}f."
        )
    raw_audio_start = round(start_frame * timing.AUDIO_TICKS_PER_SECOND / timing.FPS)
    audio_start_tick = int(max(0, min(total_audio_ticks - w_audio_ticks, raw_audio_start)))

    # Outer anchor frame counts inside the phase-aligned window:
    left_anchor_frames = timing.frames_for_tokens(a_tokens)
    right_anchor_frames = w_frames - timing.frames_for_tokens(w_tokens - a_tokens)
    audio_left_anchor = timing.ticks_for_frames(left_anchor_frames)
    audio_right_anchor = timing.ticks_for_frames(right_anchor_frames)

    return SeamWindowSpec(
        seam_token=s_tok,
        start_token=start_token,
        window_tokens=w_tokens,
        local_seam_token=local_seam,
        anchor_tokens=a_tokens,
        start_frame=start_frame,
        window_frames=w_frames,
        audio_start_tick=audio_start_tick,
        audio_ticks=w_audio_ticks,
        audio_left_anchor_ticks=audio_left_anchor,
        audio_right_anchor_ticks=audio_right_anchor,
        seam_denoise=denoise,
        refine_audio=bool(refine_audio),
        profile_center=center,
        profile_plateau_half=plateau_half,
        profile_ramp_radius=ramp_radius,
    )


def _token_to_local_frame(spec: SeamWindowSpec, token_coord: float) -> float:
    """Map continuous local video token coordinate in `[0, W_tok]` to continuous local pixel frame in `[0, W_frames]`."""
    starts = [0.0]
    for k in range(spec.window_tokens):
        starts.append(starts[-1] + float(timing.FRAME_PER_TOKEN[k % 5]))
    clamped = max(0.0, min(float(spec.window_tokens), float(token_coord)))
    idx = min(int(math.floor(clamped)), spec.window_tokens - 1)
    frac = clamped - idx
    return starts[idx] + frac * (starts[idx + 1] - starts[idx])


def build_seam_window_profiles(spec: SeamWindowSpec) -> tuple[torch.Tensor, torch.Tensor]:
    """Return `(video_unit_profile [W_tok], audio_unit_profile [W_aud])` in `[0.0, 1.0]` (float32 CPU).

    - `video_unit_profile[:anchor_tokens] == 0.0` and `video_unit_profile[-anchor_tokens:] == 0.0` strictly.
    - `audio_unit_profile[:audio_left_anchor_ticks] == 0.0` and `audio_unit_profile[-audio_right_anchor_ticks:] == 0.0`
      strictly, peaking in sync with the video seam on H3's shared 40 Hz / 24 fps clock.
    """
    tok_pos = torch.arange(spec.window_tokens, dtype=torch.float32)
    v_unit = c1_raised_cosine_envelope(
        tok_pos,
        spec.profile_center,
        spec.profile_plateau_half,
        spec.profile_ramp_radius,
        peak=1.0,
    )
    v_unit[: spec.anchor_tokens] = 0.0
    v_unit[spec.window_tokens - spec.anchor_tokens :] = 0.0

    # Map the video profile's center and support from token coordinates -> pixel frames -> 40 Hz audio ticks
    # (token index tau corresponds to token interval midpoint tau + 0.5).
    lo_tok = spec.profile_center - spec.profile_plateau_half - spec.profile_ramp_radius + 0.5
    pl_lo_tok = spec.profile_center - spec.profile_plateau_half + 0.5
    pl_hi_tok = spec.profile_center + spec.profile_plateau_half + 0.5
    hi_tok = spec.profile_center + spec.profile_plateau_half + spec.profile_ramp_radius + 0.5

    ticks_per_frame = timing.AUDIO_TICKS_PER_SECOND / timing.FPS
    lo_tick = max(float(spec.audio_left_anchor_ticks - 1), _token_to_local_frame(spec, lo_tok) * ticks_per_frame)
    hi_tick = min(
        float(spec.audio_ticks - spec.audio_right_anchor_ticks),
        _token_to_local_frame(spec, hi_tok) * ticks_per_frame,
    )
    pl_lo_tick = _token_to_local_frame(spec, pl_lo_tok) * ticks_per_frame
    pl_hi_tick = _token_to_local_frame(spec, pl_hi_tok) * ticks_per_frame

    a_center = 0.5 * (pl_lo_tick + pl_hi_tick)
    max_half_span = max(1.0, min(a_center - lo_tick, hi_tick - a_center))
    a_plateau = min(max(0.5, 0.5 * (pl_hi_tick - pl_lo_tick)), max(0.0, max_half_span - 1.0))
    a_ramp = max(1.0, max_half_span - a_plateau)

    aud_pos = torch.arange(spec.audio_ticks, dtype=torch.float32)
    a_unit = c1_raised_cosine_envelope(aud_pos, a_center, a_plateau, a_ramp, peak=1.0)
    a_unit[: spec.audio_left_anchor_ticks] = 0.0
    if spec.audio_right_anchor_ticks > 0:
        a_unit[spec.audio_ticks - spec.audio_right_anchor_ticks :] = 0.0
    return v_unit, a_unit


def build_seam_denoise_mask(
    spec: SeamWindowSpec,
    video_shape: Sequence[int],
    audio_shape: Sequence[int],
    *,
    video_device: torch.device | str = "cpu",
    audio_device: torch.device | str | None = None,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Build `(video_mask [1, 1, W_tok, H_lat, W_lat], audio_mask [1, 1, Ch, W_aud])` for a `SeamWindowSpec`."""
    if len(video_shape) != 5 or int(video_shape[2]) != spec.window_tokens:
        raise ValueError(
            f"H3 Seam Refiner: video_shape {tuple(video_shape)} does not match window_tokens={spec.window_tokens}."
        )
    if len(audio_shape) != 4 or int(audio_shape[-1]) != spec.audio_ticks:
        raise ValueError(
            f"H3 Seam Refiner: audio_shape {tuple(audio_shape)} does not match audio_ticks={spec.audio_ticks}."
        )

    v_dev = torch.device(video_device)
    a_dev = v_dev if audio_device is None else torch.device(audio_device)
    v_unit, a_unit = build_seam_window_profiles(spec)

    v_1d = (v_unit * float(spec.seam_denoise)).to(device=v_dev, dtype=torch.float32)
    video_mask = v_1d.view(1, 1, spec.window_tokens, 1, 1).expand(
        1, 1, spec.window_tokens, int(video_shape[3]), int(video_shape[4])
    ).clone()

    if spec.refine_audio:
        a_1d = (a_unit * float(spec.seam_denoise)).to(device=a_dev, dtype=torch.float32)
        audio_mask = a_1d.view(1, 1, 1, spec.audio_ticks).expand(
            1, 1, int(audio_shape[2]), spec.audio_ticks
        ).clone()
    else:
        audio_mask = torch.zeros((1, 1, int(audio_shape[2]), spec.audio_ticks), device=a_dev, dtype=torch.float32)

    return video_mask, audio_mask


def extract_seam_windows(
    chain_latent: dict[str, Any] | Any,
    seam_tokens: Sequence[int],
    *,
    window_frames: int | str = DEFAULT_WINDOW_FRAMES,
    anchor_tokens: int = MIN_ANCHOR_TOKENS,
    seam_denoise: float = DEFAULT_SEAM_DENOISE,
    refine_audio: bool = True,
) -> list[SeamWindow]:
    """Extract bounded H3-phase-aligned (`start_token % 5 == 0`) seam-straddling AV windows with partial masks."""
    wrapped = chain_latent if isinstance(chain_latent, dict) else {"samples": chain_latent}
    video, audio = latents.split_h3_latent(wrapped, "H3 Seam Refiner")
    total_tokens = int(video.shape[2])
    total_ticks = int(audio.shape[-1])

    windows: list[SeamWindow] = []
    for s_tok in seam_tokens:
        spec = plan_seam_window(
            total_tokens,
            total_ticks,
            int(s_tok),
            window_frames=window_frames,
            anchor_tokens=anchor_tokens,
            seam_denoise=seam_denoise,
            refine_audio=refine_audio,
        )
        t0, t1 = spec.start_token, spec.start_token + spec.window_tokens
        a0, a1 = spec.audio_start_tick, spec.audio_start_tick + spec.audio_ticks
        win_video = video[:1, :, t0:t1].clone()
        win_audio = audio[:1, ..., a0:a1].clone()

        v_mask, a_mask = build_seam_denoise_mask(
            spec,
            win_video.shape,
            win_audio.shape,
            video_device=win_video.device,
            audio_device=win_audio.device,
        )
        v_unit, a_unit = build_seam_window_profiles(spec)
        a_blend = a_unit if spec.refine_audio else torch.zeros_like(a_unit)

        win_latent = {
            "samples": comfy.nested_tensor.NestedTensor((win_video, win_audio)),
            "noise_mask": comfy.nested_tensor.NestedTensor((v_mask, a_mask)),
        }
        windows.append(
            SeamWindow(
                spec=spec,
                latent=win_latent,
                video_blend_weights=v_unit.view(1, 1, spec.window_tokens, 1, 1),
                audio_blend_weights=a_blend.view(1, 1, 1, spec.audio_ticks),
            )
        )
    return windows


def _blend_slice_lossless(orig: torch.Tensor, refined: torch.Tensor, weights: torch.Tensor) -> torch.Tensor:
    """Blend `refined` into `orig` along `weights` in `[0, 1]` with exact identity when unchanged or `w in {0, 1}`."""
    ref = refined.to(device=orig.device, dtype=orig.dtype)
    if torch.equal(orig, ref):
        return orig.clone()
    w = weights.to(device=orig.device, dtype=torch.float32)
    if not bool((w > 0.0).any()):
        return orig.clone()
    # Using orig + w * (ref - orig) in fp32 guarantees zero rounding drift where ref == orig or w == 0,
    # while explicit where-masks keep bit-exact orig at w <= 0 and bit-exact ref at w >= 1.
    orig_f32 = orig.to(torch.float32)
    ref_f32 = ref.to(torch.float32)
    mixed = (orig_f32 + w * (ref_f32 - orig_f32)).to(orig.dtype)
    w_exp = w.expand_as(orig)
    mixed = torch.where(w_exp <= 0.0, orig, mixed)
    mixed = torch.where(w_exp >= 1.0, ref, mixed)
    return mixed


def splice_seam_windows(
    chain_latent: dict[str, Any] | Any,
    refined_windows: Sequence[tuple[SeamWindow | SeamWindowSpec, dict[str, Any] | Any]],
) -> dict[str, Any]:
    """Losslessly splice refined seam windows back into `chain_latent` with C1 boundary continuity.

    Outer `>= 5`-token anchor margins have weight strictly `0.0`, guaranteeing `0.0` boundary stitch error
    even if a sampler injected residual conditioning noise on `denoise_mask == 0` tokens.
    """
    is_dict = isinstance(chain_latent, dict)
    wrapped = chain_latent if is_dict else {"samples": chain_latent}
    base_video, base_audio = latents.split_h3_latent(wrapped, "H3 Seam Refiner")
    out_video = base_video[:1].clone()
    out_audio = base_audio[:1].clone()

    for item, refined in refined_windows:
        if isinstance(item, SeamWindow):
            spec = item.spec
            v_weights = item.video_blend_weights
            a_weights = item.audio_blend_weights
        elif isinstance(item, SeamWindowSpec):
            spec = item
            v_unit, a_unit = build_seam_window_profiles(spec)
            v_weights = v_unit.view(1, 1, spec.window_tokens, 1, 1)
            a_weights = (a_unit if spec.refine_audio else torch.zeros_like(a_unit)).view(1, 1, 1, spec.audio_ticks)
        else:
            raise TypeError(f"H3 Seam Refiner: expected SeamWindow or SeamWindowSpec, got {type(item).__name__}.")

        ref_wrapped = refined if isinstance(refined, dict) else {"samples": refined}
        ref_video, ref_audio = latents.split_h3_latent(ref_wrapped, "H3 Seam Refiner")
        ref_video, ref_audio = ref_video[:1], ref_audio[:1]

        if int(ref_video.shape[2]) != spec.window_tokens or tuple(ref_video.shape[3:]) != tuple(out_video.shape[3:]):
            raise ValueError(
                f"H3 Seam Refiner: refined video shape {tuple(ref_video.shape)} does not match "
                f"expected (1, 24, {spec.window_tokens}, {out_video.shape[3]}, {out_video.shape[4]})."
            )
        if int(ref_audio.shape[-1]) != spec.audio_ticks or tuple(ref_audio.shape[1:3]) != tuple(out_audio.shape[1:3]):
            raise ValueError(
                f"H3 Seam Refiner: refined audio shape {tuple(ref_audio.shape)} does not match "
                f"expected (1, {out_audio.shape[1]}, {out_audio.shape[2]}, {spec.audio_ticks})."
            )

        t0, t1 = spec.start_token, spec.start_token + spec.window_tokens
        out_video[:, :, t0:t1] = _blend_slice_lossless(out_video[:, :, t0:t1], ref_video, v_weights)

        if spec.refine_audio:
            a0, a1 = spec.audio_start_tick, spec.audio_start_tick + spec.audio_ticks
            out_audio[..., a0:a1] = _blend_slice_lossless(out_audio[..., a0:a1], ref_audio, a_weights)

    result = dict(wrapped)
    result["samples"] = comfy.nested_tensor.NestedTensor((out_video, out_audio))
    return result


def build_chain_seam_mask(
    joined_samples: Any,
    seam_tokens: Sequence[int],
    *,
    window_frames: int | str = DEFAULT_WINDOW_FRAMES,
    anchor_tokens: int = MIN_ANCHOR_TOKENS,
    seam_denoise: float = DEFAULT_SEAM_DENOISE,
    refine_audio: bool = True,
) -> Any:
    """Build a full-chain `NestedTensor((video_mask, audio_mask))` unlocking only raised-cosine seam zones."""
    video, audio = latents.split_h3_latent({"samples": joined_samples}, "H3 Seam Refiner")
    total_tokens = int(video.shape[2])
    total_ticks = int(audio.shape[-1])
    _validate_window_params(window_frames, anchor_tokens, seam_denoise)

    chain_v_mask = torch.zeros(
        (1, 1, total_tokens, int(video.shape[3]), int(video.shape[4])),
        device=video.device,
        dtype=torch.float32,
    )
    chain_a_mask = torch.zeros(
        (1, 1, int(audio.shape[2]), total_ticks),
        device=audio.device,
        dtype=torch.float32,
    )

    if not seam_tokens or total_tokens < timing.tokens_for_frames(int(window_frames)):
        return comfy.nested_tensor.NestedTensor((chain_v_mask, chain_a_mask))

    for s_tok in seam_tokens:
        spec = plan_seam_window(
            total_tokens,
            total_ticks,
            int(s_tok),
            window_frames=window_frames,
            anchor_tokens=anchor_tokens,
            seam_denoise=seam_denoise,
            refine_audio=refine_audio,
        )
        t0, t1 = spec.start_token, spec.start_token + spec.window_tokens
        a0, a1 = spec.audio_start_tick, spec.audio_start_tick + spec.audio_ticks
        win_v_mask, win_a_mask = build_seam_denoise_mask(
            spec,
            (1, int(video.shape[1]), spec.window_tokens, int(video.shape[3]), int(video.shape[4])),
            (1, int(audio.shape[1]), int(audio.shape[2]), spec.audio_ticks),
            video_device=video.device,
            audio_device=audio.device,
        )
        chain_v_mask[:, :, t0:t1] = torch.maximum(chain_v_mask[:, :, t0:t1], win_v_mask)
        if spec.refine_audio:
            chain_a_mask[..., a0:a1] = torch.maximum(chain_a_mask[..., a0:a1], win_a_mask)

    return comfy.nested_tensor.NestedTensor((chain_v_mask, chain_a_mask))


def refine_chain_seams(
    chain_latent: dict[str, Any] | Any,
    seam_tokens: Sequence[int],
    sample_fn: Callable[[dict[str, Any], SeamWindowSpec], dict[str, Any] | Any],
    *,
    seam_metrics: Sequence[dict[str, Any]] | None = None,
    only_flagged: bool = False,
    window_frames: int | str = DEFAULT_WINDOW_FRAMES,
    anchor_tokens: int = MIN_ANCHOR_TOKENS,
    seam_denoise: float = DEFAULT_SEAM_DENOISE,
    refine_audio: bool = True,
    pop_ratio_threshold: float = DEFAULT_POP_RATIO_THRESHOLD,
    luma_step_threshold: float = DEFAULT_LUMA_STEP_THRESHOLD,
) -> tuple[dict[str, Any], list[SeamWindowSpec]]:
    """Run non-windowed surgical seam micro-refinement across selected seams and splice back losslessly."""
    wrapped = chain_latent if isinstance(chain_latent, dict) else {"samples": chain_latent}
    video, _audio = latents.split_h3_latent(wrapped, "H3 Seam Refiner")

    if only_flagged or seam_metrics is not None:
        selected = select_flagged_seams(
            seam_tokens,
            seam_metrics,
            chain_video=video if seam_metrics is None else None,
            pop_ratio_threshold=pop_ratio_threshold,
            luma_step_threshold=luma_step_threshold,
        )
    else:
        selected = [int(t) for t in seam_tokens]

    if not selected:
        out = dict(wrapped)
        v_clone, a_clone = latents.split_h3_latent(wrapped, "H3 Seam Refiner")
        out["samples"] = comfy.nested_tensor.NestedTensor((v_clone[:1].clone(), a_clone[:1].clone()))
        return out, []

    windows = extract_seam_windows(
        wrapped,
        selected,
        window_frames=window_frames,
        anchor_tokens=anchor_tokens,
        seam_denoise=seam_denoise,
        refine_audio=refine_audio,
    )
    refined_pairs = [(win, sample_fn(win.latent, win.spec)) for win in windows]
    spliced = splice_seam_windows(wrapped, refined_pairs)
    return spliced, [win.spec for win in windows]


def protect_seam_window(
    model: Any,
    seam_window: SeamWindow,
    *,
    folder: str,
    source_entry: dict[str, Any],
    anchor_video: torch.Tensor | None = None,
    anchor_offset: int = 0,
    strength: float | None = None,
    mode: str = "full",
    feature_guard: float | None = None,
    tail_noise_aug: float = 0.0,
) -> tuple[Any, dict[str, Any], Any]:
    """Attach non-windowed `H3C_ContinuityProtection` (`protection.patch_model`) to an extracted `SeamWindow`.

    Validates against the saved sequence `folder` and `source_entry` (e.g. the scene-root segment in
    `manifest["segments"]`) so `H3C_ContinuityProtection`'s real source-stamp integrity checks pass with
    zero mocks, ready for `SamplerCustomAdvanced` + `H3C_SigmasTail` on 1,000+ frame chains.
    """
    import os
    from . import nodes, protection, store

    spec = seam_window.spec
    win_video, win_audio = latents.split_h3_latent(seam_window.latent, "H3 Seam Refiner")
    win_video, win_audio = win_video[:1].clone(), win_audio[:1].clone()
    v_mask, a_mask = seam_window.latent["noise_mask"].tensors

    prepared = {
        "samples": comfy.nested_tensor.NestedTensor((win_video, win_audio)),
        "noise_mask": comfy.nested_tensor.NestedTensor((v_mask.clone(), a_mask.clone())),
    }
    originals = win_video[:, :, : spec.anchor_tokens].clone()
    ending_video = win_video[:, :, -spec.anchor_tokens :].clone()

    end_frames = timing.frames_for_tokens(spec.anchor_tokens)
    end_ticks = timing.ticks_for_frames(end_frames)
    end_audio_start = timing.audio_tail_start(spec.window_frames, int(win_audio.shape[-1]), end_frames)
    carried_audio = win_audio[..., : spec.audio_left_anchor_ticks].clone()
    ending_audio = win_audio[..., end_audio_start : end_audio_start + end_ticks].clone()

    prot_src = protection.patch_source_info(
        None,
        0,
        source_entry,
        folder=folder,
        has_prefix_pin=True,
        has_suffix_pin=True,
    )
    if prot_src.get("status") != "ready":
        raise ValueError(
            f"H3 Seam Refiner: cannot attach continuity protection ({prot_src.get('reason', 'source unavailable')})."
        )
    stamp = store.latent_stamp(folder, source_entry)

    seq_ref = nodes.SequenceRef(
        name=os.path.basename(os.path.normpath(folder)) or "seam_refine",
        folder=folder,
        index=int(source_entry.get("index", 1)),
        base=source_entry,
        video=originals,
        audio=carried_audio,
    )
    plan = nodes.SegmentPlan(
        sequence=seq_ref,
        context_frames=timing.frames_for_tokens(spec.anchor_tokens),
        carried_ticks=int(carried_audio.shape[-1]),
        frames=spec.window_frames,
        latent_size=(int(win_video.shape[3]), int(win_video.shape[4])),
        carried_video=originals,
        carried_audio=carried_audio,
        ending_video=ending_video,
        ending_audio=ending_audio,
        protection_source=prot_src,
    )
    eff_anchor = anchor_video if anchor_video is not None else originals
    eff_strength = protection.DEFAULT_STRENGTH if strength is None else float(strength)
    eff_fg = protection.DEFAULT_FEATURE_GUARD if feature_guard is None else float(feature_guard)
    descriptor = {
        "method": protection.METHOD,
        "mode": "seam_refiner",
        "seam_token": spec.seam_token,
        "source_stamp": stamp,
    }

    patched_model, receipt = protection.patch_model(
        model,
        prepared,
        plan,
        originals,
        eff_anchor,
        descriptor,
        anchor_video=eff_anchor,
        anchor_offset=int(anchor_offset if anchor_video is not None else spec.start_token),
        strength=eff_strength,
        mode=mode,
        feature_guard=eff_fg,
        tail_noise_aug=float(tail_noise_aug),
    )
    prepared[protection.RECEIPT_KEY] = receipt
    return patched_model, prepared, receipt

