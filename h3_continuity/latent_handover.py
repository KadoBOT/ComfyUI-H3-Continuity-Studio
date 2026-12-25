"""Warm-halo causal decode, paired VAE round-trip bias cancellation, and zero-VAE carry snapping."""

from __future__ import annotations

from dataclasses import dataclass

import torch
import torch.nn.functional as F

from .timing import FRAME_PER_TOKEN, GRID_STEP, frames_for_tokens, tokens_for_frames

WARM_HALO_CHUNKS = 1
WARM_HALO_TOKENS = WARM_HALO_CHUNKS * 5
BIAS_GAIN_MIN = 0.75
BIAS_GAIN_MAX = 1.35
BIAS_GAIN_EPS = 1e-4


@dataclass(frozen=True)
class ZeroVaeCarryWindow:
    """A 17-frame-grid-aligned `(start_frame, end_frame, context_frames)` slice requiring zero VAE re-encode."""

    start_frame: int
    end_frame: int
    context_frames: int
    start_token: int
    tokens: int
    end_delta_frames: int
    is_exact: bool


def _valid_grid_lengths(low: int, high: int) -> list[int]:
    if high < 5:
        return []
    k_min = max(0, -(-(max(5, low) - 5) // GRID_STEP))
    k_max = (high - 5) // GRID_STEP
    if k_min > k_max:
        return []
    return [5 + GRID_STEP * k for k in range(k_min, k_max + 1)]


def snap_zero_vae_carry_window(
    total_frames: int,
    context_frames: int,
    *,
    end_frame: int | None = None,
    new_frames: int = 0,
    max_total_frames: int | None = None,
    min_context_frames: int = 5,
    prefer: str = "nearest",
) -> ZeroVaeCarryWindow:
    """Snap a desired continuation carry window to H3's 17-frame zero-VAE slice boundary.

    Any zero-VAE slice of `latents.window(video, audio, start_frame, context_frames, vae=None)` requires:
      1. `start_frame % 17 == 0` (chunk-aligned token start `(start_frame // 17) * 5`), and
      2. `context_frames == 17 * k + 5 >= 5` (valid H3 clip/carry token length `5 * k + 2`),
    which together imply `end_frame = start_frame + context_frames == 17 * M + 5 <= total_frames`.

    When `max_total_frames` is supplied alongside `new_frames`, `context_frames` is also capped so
    `snapped_context + new_frames <= max_total_frames`.
    """
    if prefer not in ("nearest", "at_or_before", "at_or_after"):
        raise ValueError(f"prefer must be 'nearest', 'at_or_before', or 'at_or_after', got {prefer!r}")
    total = int(total_frames)
    if total < 5:
        raise ValueError(f"source segment has {total} frames; at least 5 frames are required")
    target_end = total if end_frame is None else int(end_frame)
    if target_end < 5 or target_end > total:
        raise ValueError(f"end_frame ({target_end}) must lie within [5, {total}]")

    max_ctx = total
    if max_total_frames is not None:
        budget = int(max_total_frames) - max(0, int(new_frames))
        if budget < 5:
            raise ValueError(
                f"max_total_frames ({max_total_frames}) with new_frames ({new_frames}) leaves < 5 carry frames"
            )
        max_ctx = min(max_ctx, budget)

    min_ctx = max(5, int(min_context_frames))
    candidates_ctx = _valid_grid_lengths(min_ctx, max_ctx)
    if not candidates_ctx:
        candidates_ctx = _valid_grid_lengths(5, max_ctx)
    if not candidates_ctx:
        raise ValueError(f"no valid 17k+5 carry length fits within {max_ctx} frames")

    desired_ctx = int(context_frames)
    snapped_ctx = min(candidates_ctx, key=lambda c: (abs(c - desired_ctx), -c))

    # If target_end is smaller than snapped_ctx and prefer == 'at_or_before', allow shrinking carry to fit <= target_end.
    if prefer == "at_or_before" and target_end < snapped_ctx:
        smaller = [c for c in candidates_ctx if c <= target_end]
        if smaller:
            snapped_ctx = max(smaller)

    max_start_m = (total - snapped_ctx) // GRID_STEP
    valid_ends = [snapped_ctx + GRID_STEP * m for m in range(max_start_m + 1)]

    if prefer == "at_or_before":
        le = [e for e in valid_ends if e <= target_end]
        chosen_end = max(le) if le else min(valid_ends)
    elif prefer == "at_or_after":
        ge = [e for e in valid_ends if e >= target_end]
        chosen_end = min(ge) if ge else max(valid_ends)
    else:
        chosen_end = min(valid_ends, key=lambda e: (abs(e - target_end), e > target_end))

    chosen_start = chosen_end - snapped_ctx
    start_tok = (chosen_start // GRID_STEP) * 5
    tok_count = tokens_for_frames(snapped_ctx)
    return ZeroVaeCarryWindow(
        start_frame=chosen_start,
        end_frame=chosen_end,
        context_frames=snapped_ctx,
        start_token=start_tok,
        tokens=tok_count,
        end_delta_frames=chosen_end - target_end,
        is_exact=(chosen_end == target_end and snapped_ctx == desired_ctx),
    )


def _token_frame_spans(num_tokens: int) -> tuple[list[int], list[int], list[float]]:
    starts: list[int] = []
    ends: list[int] = []
    centers: list[float] = []
    cursor = 0
    for idx in range(int(num_tokens)):
        width = FRAME_PER_TOKEN[idx % 5]
        starts.append(cursor)
        ends.append(cursor + width)
        centers.append(cursor + 0.5 * width)
        cursor += width
    return starts, ends, centers


def _spatial_lowpass(x: torch.Tensor) -> torch.Tensor:
    """Separable 2D reflect-padded binomial low-pass filter on `[B, C, T, H, W]`."""
    b, c, t, h, w = x.shape
    out = x.permute(0, 2, 1, 3, 4).reshape(b * t, c, h, w)

    if h >= 5:
        ky = torch.tensor([1.0, 4.0, 6.0, 4.0, 1.0], device=x.device, dtype=x.dtype) / 16.0
        out = F.pad(out, (0, 0, 2, 2), mode="reflect")
        out = F.conv2d(out, ky.view(1, 1, 5, 1).expand(c, 1, 5, 1), groups=c)
    elif h >= 3:
        ky = torch.tensor([1.0, 2.0, 1.0], device=x.device, dtype=x.dtype) / 4.0
        out = F.pad(out, (0, 0, 1, 1), mode="reflect")
        out = F.conv2d(out, ky.view(1, 1, 3, 1).expand(c, 1, 3, 1), groups=c)

    if w >= 5:
        kx = torch.tensor([1.0, 4.0, 6.0, 4.0, 1.0], device=x.device, dtype=x.dtype) / 16.0
        out = F.pad(out, (2, 2, 0, 0), mode="reflect")
        out = F.conv2d(out, kx.view(1, 1, 1, 5).expand(c, 1, 1, 5), groups=c)
    elif w >= 3:
        kx = torch.tensor([1.0, 2.0, 1.0], device=x.device, dtype=x.dtype) / 4.0
        out = F.pad(out, (1, 1, 0, 0), mode="reflect")
        out = F.conv2d(out, kx.view(1, 1, 1, 3).expand(c, 1, 1, 3), groups=c)

    return out.reshape(b, t, c, h, w).permute(0, 2, 1, 3, 4)


def _temporal_lowpass(x: torch.Tensor) -> torch.Tensor:
    """3-tap replicate-padded `[0.25, 0.5, 0.25]` temporal smoothing on `[B, C, T, H, W]`."""
    t = int(x.shape[2])
    if t < 3:
        return x
    left = torch.cat([x[:, :, :1], x[:, :, :-1]], dim=2)
    right = torch.cat([x[:, :, 1:], x[:, :, -1:]], dim=2)
    return 0.25 * left + 0.5 * x + 0.25 * right


def _spatiotemporal_lowpass(x: torch.Tensor) -> torch.Tensor:
    return _temporal_lowpass(_spatial_lowpass(x))


def _interp_temporal_field(
    field: torch.Tensor,
    src_centers: list[float],
    dst_centers: list[float],
) -> torch.Tensor:
    """Linearly interpolate `[1, C, T_src, H, W]` along frame-time centers onto `dst_centers`."""
    t_src = int(field.shape[2])
    if t_src == 1:
        return field.expand(-1, -1, len(dst_centers), -1, -1).clone()
    src_t = torch.tensor(src_centers, device=field.device, dtype=torch.float32)
    dst_t = torch.tensor(dst_centers, device=field.device, dtype=torch.float32).clamp(
        float(src_centers[0]), float(src_centers[-1])
    )
    hi = torch.searchsorted(src_t, dst_t, right=False).clamp(1, t_src - 1)
    lo = hi - 1
    t0 = src_t[lo]
    t1 = src_t[hi]
    denom = (t1 - t0).clamp_min(1e-6)
    alpha = ((dst_t - t0) / denom).view(1, 1, -1, 1, 1).to(field.dtype)
    return (1.0 - alpha) * field[:, :, lo] + alpha * field[:, :, hi]


def _phase_offsets(z: torch.Tensor, valid_indices: list[int]) -> torch.Tensor:
    """Per-phase (`t % 5`) channel offset relative to the overall channel mean (`[1, C, 5, 1, 1]`)."""
    c = int(z.shape[1])
    t = int(z.shape[2])
    idx_tensor = torch.tensor(valid_indices, device=z.device, dtype=torch.long)
    global_mean = z[:, :, idx_tensor].mean(dim=(2, 3, 4), keepdim=True)  # [1, C, 1, 1, 1]
    table = torch.zeros((1, c, 5, 1, 1), device=z.device, dtype=z.dtype)
    valid_set = set(valid_indices)
    for phase in range(5):
        p_idx = [k for k in range(t) if (k % 5 == phase and k in valid_set)]
        if not p_idx:
            p_idx = [k for k in range(t) if k % 5 == phase]
        if p_idx:
            pt = torch.tensor(p_idx, device=z.device, dtype=torch.long)
            table[:, :, phase : phase + 1] = z[:, :, pt].mean(dim=(2, 3, 4), keepdim=True) - global_mean
    return table


def _expand_phase_table(table: torch.Tensor, num_tokens: int) -> torch.Tensor:
    phases = torch.tensor([k % 5 for k in range(num_tokens)], device=table.device, dtype=torch.long)
    return table[:, :, phases]


def apply_paired_roundtrip_bias_cancellation(
    z_window_raw: torch.Tensor,
    z_cover: torch.Tensor,
    z_cover_roundtrip: torch.Tensor,
    *,
    offset_frames: int,
    window_frames: int,
    min_gain: float = BIAS_GAIN_MIN,
    max_gain: float = BIAS_GAIN_MAX,
    eps: float = BIAS_GAIN_EPS,
) -> torch.Tensor:
    """Cancel systematic VAE round-trip luma/chroma/phase drift and AC contrast compression.

    Measures `delta = z_cover - E(D(z_cover))` on the covering 17f-aligned chunk window, separates
    H3's 5-token phase ripple plus smooth 3D spatio-temporal low-frequency drift, time-aligns that
    low-pass bias onto `z_window_raw`'s shifted token centers, and restores attenuated 3D AC detail
    energy via clamped per-channel RMS gain matching.
    """
    z_orig = z_cover[:1].float()
    z_rt = z_cover_roundtrip[:1].to(device=z_orig.device, dtype=torch.float32)
    z_win = z_window_raw[:1].to(device=z_orig.device, dtype=torch.float32)

    if not (torch.isfinite(z_orig).all() and torch.isfinite(z_rt).all() and torch.isfinite(z_win).all()):
        return z_window_raw[:1]

    t_cover = int(z_orig.shape[2])
    t_win = int(z_win.shape[2])
    c_starts, c_ends, c_centers = _token_frame_spans(t_cover)
    _, _, w_local_centers = _token_frame_spans(t_win)
    w_centers = [float(offset_frames) + c for c in w_local_centers]

    win_lo = int(offset_frames)
    win_hi = int(offset_frames + window_frames)
    ov_indices = [k for k in range(t_cover) if c_ends[k] > win_lo and c_starts[k] < win_hi]
    if not ov_indices:
        ov_indices = list(range(t_cover))

    # 1. Phase-calibrated 3D low-pass bias cancellation: delta = z_cover - E(D(z_cover))
    delta = z_orig - z_rt
    delta_phase_table = _phase_offsets(delta, ov_indices)
    delta_dephased = delta - _expand_phase_table(delta_phase_table, t_cover)
    delta_lp_cover = _spatiotemporal_lowpass(delta_dephased)
    delta_lp_win = _interp_temporal_field(delta_lp_cover, c_centers, w_centers)
    delta_bias_win = delta_lp_win + _expand_phase_table(delta_phase_table, t_win)

    # 2. Complementary 3D high-pass / AC detail contrast restoration
    orig_phase_table = _phase_offsets(z_orig, ov_indices)
    rt_phase_table = _phase_offsets(z_rt, ov_indices)
    hp_orig = (z_orig - _expand_phase_table(orig_phase_table, t_cover)) - _spatiotemporal_lowpass(
        z_orig - _expand_phase_table(orig_phase_table, t_cover)
    )
    hp_rt = (z_rt - _expand_phase_table(rt_phase_table, t_cover)) - _spatiotemporal_lowpass(
        z_rt - _expand_phase_table(rt_phase_table, t_cover)
    )

    ov_t = torch.tensor(ov_indices, device=z_orig.device, dtype=torch.long)
    rms_orig = torch.sqrt(hp_orig[:, :, ov_t].square().mean(dim=(2, 3, 4), keepdim=True))
    rms_rt = torch.sqrt(hp_rt[:, :, ov_t].square().mean(dim=(2, 3, 4), keepdim=True))
    gain = ((rms_orig + float(eps)) / (rms_rt + float(eps))).clamp(float(min_gain), float(max_gain))

    win_all_indices = list(range(t_win))
    win_phase_table = _phase_offsets(z_win, win_all_indices)
    win_phase_exp = _expand_phase_table(win_phase_table, t_win)
    win_dephased = z_win - win_phase_exp
    lp_win = _spatiotemporal_lowpass(win_dephased) + win_phase_exp
    hp_win = z_win - lp_win

    corrected = lp_win + delta_bias_win + gain * hp_win
    return corrected.to(device=z_window_raw.device, dtype=z_window_raw.dtype)


def _decode_to_frames(vae, z: torch.Tensor) -> torch.Tensor:
    pixels = vae.decode(z)
    if pixels.ndim == 5 and pixels.shape[1] in (3, 4) and pixels.shape[-1] not in (3, 4):
        pixels = pixels[0].permute(1, 2, 3, 0)
    else:
        pixels = pixels.reshape(-1, *pixels.shape[-3:])
    return pixels[..., :3]


def _encode_frames(vae, frames_fhwc: torch.Tensor, *, expected_tokens: int, spatial_shape: tuple[int, ...]) -> torch.Tensor:
    encoded = vae.encode(frames_fhwc)
    if encoded.ndim == 4:
        encoded = encoded.unsqueeze(0)
    if encoded.shape[2] != expected_tokens or tuple(encoded.shape[3:]) != tuple(spatial_shape):
        raise ValueError(
            f"H3 Timeline: the VAE encoded the {frames_fhwc.shape[0]}-frame window as {tuple(encoded.shape)}, "
            f"not {expected_tokens} latent frames of {tuple(spatial_shape)}"
        )
    return encoded[:1]


def offgrid_window_video(
    video: torch.Tensor,
    start: int,
    frames: int,
    vae,
    *,
    warm_halo: bool = True,
    bias_cancel: bool = True,
    halo_chunks: int = WARM_HALO_CHUNKS,
    prepend_video: torch.Tensor | None = None,
) -> torch.Tensor:
    """Slice an off-grid `[start, start + frames)` video latent window with causal warm-up halo and
    paired VAE round-trip bias cancellation."""
    if vae is None:
        raise ValueError("H3 Timeline: a window off the 17-frame grid needs the VAE to encode it again")
    tokens = tokens_for_frames(frames)
    total = frames_for_tokens(video.shape[2])
    if start < 0 or start + frames > total:
        raise ValueError(f"H3 Timeline: frames {start}-{start + frames} are outside the saved run's {total} frames")
    if start % GRID_STEP == 0:
        first = (start // GRID_STEP) * 5
        return video[:1, :, first : first + tokens]

    chunk = start // GRID_STEP
    spans = max(0, -(-(start + frames - chunk * GRID_STEP - 5) // GRID_STEP))
    cover_start_tok = chunk * 5
    cover_end_tok = cover_start_tok + spans * 5 + 2
    z_cover = video[:1, :, cover_start_tok:cover_end_tok]
    cover_frames = frames_for_tokens(int(z_cover.shape[2]))

    halo_frames = 0
    z_decode = z_cover
    if warm_halo and int(halo_chunks) > 0:
        if chunk > 0:
            used_chunks = min(int(halo_chunks), chunk)
            decode_start_tok = (chunk - used_chunks) * 5
            z_decode = video[:1, :, decode_start_tok:cover_end_tok]
            halo_frames = used_chunks * GRID_STEP
        elif (
            prepend_video is not None
            and isinstance(prepend_video, torch.Tensor)
            and prepend_video.ndim == 5
            and int(prepend_video.shape[2]) >= 7
            and tuple(prepend_video.shape[3:]) == tuple(video.shape[3:])
        ):
            pre_chunk = prepend_video[:1, :, -7:-2].to(device=video.device, dtype=video.dtype)
            z_decode = torch.cat([pre_chunk, z_cover], dim=2)
            halo_frames = GRID_STEP

    decoded_pixels = _decode_to_frames(vae, z_decode)
    cover_pixels = decoded_pixels[halo_frames : halo_frames + cover_frames]
    offset = start - chunk * GRID_STEP
    window_pixels = cover_pixels[offset : offset + frames]

    spatial_shape = tuple(video.shape[3:])
    encoded = _encode_frames(vae, window_pixels, expected_tokens=tokens, spatial_shape=spatial_shape)
    if bias_cancel:
        z_cover_rt = _encode_frames(
            vae, cover_pixels, expected_tokens=int(z_cover.shape[2]), spatial_shape=spatial_shape
        )
        encoded = apply_paired_roundtrip_bias_cancellation(
            encoded,
            z_cover,
            z_cover_rt,
            offset_frames=offset,
            window_frames=frames,
        )
    return encoded[:1].to(device=video.device, dtype=video.dtype)
