"""Audio-visual latent & acoustic room-tone continuity for MiniMax H3.

Eliminates the two dominant acoustic failure modes in multi-clip H3 timelines:
1. 40 Hz BigVGAN audio-latent channel-mean drift & tick-to-tick HF hiss inflation
   across 10-40 clip continuations (`stabilize_audio_latent_continuity`).
2. Unnatural digital-zero room-tone drop-outs, background hiss color jumps, and seam
   energy dips across same-scene cuts (`extract_room_tone_profile`,
   `match_scene_room_tone`, `crossbed_same_scene_cut_audio`).

Pure PyTorch / NumPy / stdlib; CPU & CUDA and fp16 / bf16 / fp32 safe.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import torch
import torch.nn.functional as F

AUDIO_BG_QUANTILE_LOW = 0.10
AUDIO_BG_QUANTILE_HIGH = 0.45
AUDIO_SPEECH_QUANTILE = 0.60
DEFAULT_LATENT_STABILIZE_STRENGTH = 1.0
DEFAULT_SEAM_FEATHER_TICKS = 4
LATENT_RMS_OVERSHOOT_RATIO = 1.00
LATENT_RMS_KNEE_HEADROOM = 0.05
LATENT_HF_OVERSHOOT_RATIO = 1.00
LATENT_HF_KNEE_HEADROOM = 0.05

DEFAULT_ROOM_TONE_N_FFT = 1024
DEFAULT_ROOM_TONE_HOP = 256
DEFAULT_ROOM_TONE_QUANTILE = 0.15
DEFAULT_CUT_CROSSFADE_SECONDS = 0.035
DEFAULT_SPEECH_DUCK = 0.92
DEFAULT_COLOR_MATCH_STRENGTH = 0.85

__all__ = [
    "AUDIO_BG_QUANTILE_LOW",
    "AUDIO_BG_QUANTILE_HIGH",
    "AUDIO_SPEECH_QUANTILE",
    "DEFAULT_LATENT_STABILIZE_STRENGTH",
    "DEFAULT_SEAM_FEATHER_TICKS",
    "DEFAULT_ROOM_TONE_N_FFT",
    "DEFAULT_ROOM_TONE_HOP",
    "DEFAULT_ROOM_TONE_QUANTILE",
    "DEFAULT_CUT_CROSSFADE_SECONDS",
    "DEFAULT_SPEECH_DUCK",
    "AudioLatentStats",
    "RoomToneProfile",
    "compute_audio_latent_stats",
    "stabilize_audio_latent_continuity",
    "extract_room_tone_profile",
    "synthesize_room_tone",
    "match_scene_room_tone",
    "equal_power_crossfade",
    "crossbed_same_scene_cut_audio",
]


# ---------------------------------------------------------------------------
# 1. 40 Hz BigVGAN Audio Latent Multi-Hop Drift & Hiss Stabilizer
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AudioLatentStats:
    """Per-channel background/noise-floor statistics on H3's 40 Hz audio latent grid.

    All tensor fields have 4D shape `(B, C, S, 1)` in `float32`.
    """

    bg_mean: torch.Tensor
    bg_rms: torch.Tensor
    bg_q25: torch.Tensor
    bg_q50: torch.Tensor
    bg_q75: torch.Tensor
    bg_hf_rms: torch.Tensor
    energy_q_low: torch.Tensor
    energy_q_high: torch.Tensor


def _as_4d_audio_latent(latent: torch.Tensor, label: str = "audio_latent") -> tuple[torch.Tensor, bool]:
    """Validate 3D `(B, C, T)` or 4D `(B, C, S, T)` audio latent and return `(z_4d, was_3d)`."""
    if not isinstance(latent, torch.Tensor):
        raise ValueError(f"H3 Audio Continuity: {label} must be a torch.Tensor, got {type(latent).__name__}")
    if latent.ndim == 3:
        if latent.shape[0] < 1 or latent.shape[1] < 1 or latent.shape[2] < 1:
            raise ValueError(f"H3 Audio Continuity: {label} must be non-empty 3D (B, C, T), got {tuple(latent.shape)}")
        return latent.unsqueeze(2), True
    if latent.ndim == 4:
        if latent.shape[0] < 1 or latent.shape[1] < 1 or latent.shape[2] < 1 or latent.shape[3] < 1:
            raise ValueError(
                f"H3 Audio Continuity: {label} must be non-empty 4D (B, C, S, T), got {tuple(latent.shape)}"
            )
        return latent, False
    raise ValueError(
        f"H3 Audio Continuity: {label} expected 3D (B, C, T) or 4D (B, C, S, T), got shape {tuple(latent.shape)}"
    )


def _replicate_pad_last(x: torch.Tensor, left: int, right: int) -> torch.Tensor:
    """Replicate-pad along the last dimension (`dim=-1`) for tensors of arbitrary rank (`ndim >= 1`)."""
    parts: list[torch.Tensor] = []
    if left > 0:
        parts.append(x[..., :1].expand(*x.shape[:-1], left))
    parts.append(x)
    if right > 0:
        parts.append(x[..., -1:].expand(*x.shape[:-1], right))
    return torch.cat(parts, dim=-1)


def _compute_tick_activity_energy(z4_f32: torch.Tensor) -> torch.Tensor:
    """DC-drift-invariant cross-channel tick activity energy `[B, T]` in `float32`."""
    med = z4_f32.median(dim=-1, keepdim=True).values
    dev_sq = (z4_f32 - med).pow(2).mean(dim=(1, 2))
    ticks = int(z4_f32.shape[-1])
    if ticks >= 2:
        dz_sq = (z4_f32[..., 1:] - z4_f32[..., :-1]).pow(2)
        diff_sq = 0.5 * (
            _replicate_pad_last(dz_sq, 1, 0) + _replicate_pad_last(dz_sq, 0, 1)
        ).mean(dim=(1, 2))
    else:
        diff_sq = torch.zeros_like(dev_sq)
    return torch.sqrt(dev_sq + 0.5 * diff_sq + 1e-12)


def _compute_stats_and_masks(
    z4_f32: torch.Tensor,
    *,
    q_low: float,
    q_high: float,
) -> tuple[AudioLatentStats, torch.Tensor, torch.Tensor]:
    """Compute `AudioLatentStats`, tick energy `[B, T]`, and background pair mask `[B, max(1, T-1)]`."""
    if not (0.0 <= q_low < q_high <= 1.0):
        raise ValueError(f"H3 Audio Continuity: expected 0 <= q_low < q_high <= 1, got ({q_low}, {q_high})")

    energy = _compute_tick_activity_energy(z4_f32)  # [B, T]
    e_lo = torch.quantile(energy, float(q_low), dim=-1, keepdim=True)
    e_hi = torch.quantile(energy, float(q_high), dim=-1, keepdim=True)
    bg_mask = (energy >= e_lo - 1e-7) & (energy <= e_hi + 1e-7)

    # Guarantee at least 1 valid tick per batch item even on constant or degenerate tensors.
    empty_rows = bg_mask.sum(dim=-1) == 0
    if bool(empty_rows.any()):
        fallback = energy <= (e_hi + 1e-6)
        still_empty = fallback.sum(dim=-1) == 0
        if bool(still_empty.any()):
            fallback = torch.where(still_empty.unsqueeze(-1), torch.ones_like(fallback), fallback)
        bg_mask = torch.where(empty_rows.unsqueeze(-1), fallback, bg_mask)

    bg_w = bg_mask.float().unsqueeze(1).unsqueeze(2)  # [B, 1, 1, T]
    bg_den = bg_w.sum(dim=-1, keepdim=True).clamp_min(1.0)
    bg_mean = (z4_f32 * bg_w).sum(dim=-1, keepdim=True) / bg_den
    bg_rms = torch.sqrt(((z4_f32 - bg_mean).pow(2) * bg_w).sum(dim=-1, keepdim=True) / bg_den + 1e-12).clamp_min(1e-5)

    batch = int(z4_f32.shape[0])
    q25_list: list[torch.Tensor] = []
    q50_list: list[torch.Tensor] = []
    q75_list: list[torch.Tensor] = []
    for b_idx in range(batch):
        sel = z4_f32[b_idx, :, :, bg_mask[b_idx]]  # [C, S, K]
        qs = torch.quantile(
            sel,
            torch.tensor([0.25, 0.50, 0.75], device=z4_f32.device, dtype=torch.float32),
            dim=-1,
            keepdim=True,
        )  # [3, C, S, 1]
        q25_list.append(qs[0])
        q50_list.append(qs[1])
        q75_list.append(qs[2])
    bg_q25 = torch.stack(q25_list, dim=0)
    bg_q50 = torch.stack(q50_list, dim=0)
    bg_q75 = torch.stack(q75_list, dim=0)

    ticks = int(z4_f32.shape[-1])
    if ticks >= 2:
        dz = z4_f32[..., 1:] - z4_f32[..., :-1]
        pair_e = 0.5 * (energy[:, 1:] + energy[:, :-1])
        pair_mask = pair_e <= (e_hi + 1e-7)
        empty_pairs = pair_mask.sum(dim=-1) == 0
        if bool(empty_pairs.any()):
            min_pair_e = pair_e.min(dim=-1, keepdim=True).values
            pair_fallback = pair_e <= (min_pair_e + 1e-6)
            pair_mask = torch.where(empty_pairs.unsqueeze(-1), pair_fallback, pair_mask)
        pw = pair_mask.float().unsqueeze(1).unsqueeze(2)
        pw_den = pw.sum(dim=-1, keepdim=True).clamp_min(1.0)
        bg_hf_rms = torch.sqrt((dz.pow(2) * pw).sum(dim=-1, keepdim=True) / pw_den + 1e-12).clamp_min(1e-5)
    else:
        pair_mask = torch.ones((batch, 1), device=z4_f32.device, dtype=torch.bool)
        bg_hf_rms = bg_rms * math.sqrt(2.0)

    stats = AudioLatentStats(
        bg_mean=bg_mean,
        bg_rms=bg_rms,
        bg_q25=bg_q25,
        bg_q50=bg_q50,
        bg_q75=bg_q75,
        bg_hf_rms=bg_hf_rms,
        energy_q_low=e_lo,
        energy_q_high=e_hi,
    )
    return stats, energy, pair_mask


def compute_audio_latent_stats(
    audio_latent: torch.Tensor,
    *,
    q_low: float = AUDIO_BG_QUANTILE_LOW,
    q_high: float = AUDIO_BG_QUANTILE_HIGH,
) -> AudioLatentStats:
    """Compute clean scene-root 40 Hz audio latent background quantiles, RMS, and HF first-diff stats."""
    z4, _ = _as_4d_audio_latent(audio_latent, "root_audio_latent")
    stats, _, _ = _compute_stats_and_masks(z4.detach().float(), q_low=q_low, q_high=q_high)
    return stats


def _adapt_root_stats(
    root_stats: AudioLatentStats,
    *,
    batch: int,
    channels: int,
    spatial: int,
    device: torch.device,
) -> AudioLatentStats:
    """Move `root_stats` onto `device` and validate/adapt `(B, C, S)` against target latent."""
    r_b, r_c, r_s, _ = root_stats.bg_mean.shape
    if r_c != channels:
        raise ValueError(
            f"H3 Audio Continuity: root latent channels ({r_c}) do not match target channels ({channels})"
        )
    if r_b not in (1, batch):
        raise ValueError(f"H3 Audio Continuity: root batch size ({r_b}) incompatible with target batch ({batch})")

    def _xf(t: torch.Tensor, is_4d: bool = True) -> torch.Tensor:
        out = t.to(device=device, dtype=torch.float32)
        if is_4d and r_s != spatial:
            if spatial == 1:
                out = out.mean(dim=2, keepdim=True)
            elif r_s == 1:
                out = out.expand(-1, -1, spatial, -1)
            else:
                raise ValueError(
                    f"H3 Audio Continuity: root sub-channels ({r_s}) incompatible with target ({spatial})"
                )
        return out

    return AudioLatentStats(
        bg_mean=_xf(root_stats.bg_mean),
        bg_rms=_xf(root_stats.bg_rms),
        bg_q25=_xf(root_stats.bg_q25),
        bg_q50=_xf(root_stats.bg_q50),
        bg_q75=_xf(root_stats.bg_q75),
        bg_hf_rms=_xf(root_stats.bg_hf_rms),
        energy_q_low=_xf(root_stats.energy_q_low, is_4d=False),
        energy_q_high=_xf(root_stats.energy_q_high, is_4d=False),
    )


def _build_seam_ramp(
    free_ticks: int,
    *,
    has_start_pin: bool,
    has_end_pin: bool,
    seam_feather_ticks: int,
    device: torch.device,
) -> torch.Tensor:
    """Raised-cosine seam feather `[1, 1, 1, T_free]` adjacent to frozen prefix/suffix ticks."""
    ramp = torch.ones(free_ticks, device=device, dtype=torch.float32)
    feather = max(0, int(seam_feather_ticks))
    if feather <= 0 or free_ticks <= 1:
        return ramp.view(1, 1, 1, free_ticks)

    eff = min(feather, max(0, free_ticks // 4))
    if eff <= 0:
        return ramp.view(1, 1, 1, free_ticks)

    k = torch.arange(1, eff + 1, device=device, dtype=torch.float32)
    curve = 0.5 * (1.0 - torch.cos(math.pi * k / float(eff + 1)))
    if has_start_pin:
        ramp[:eff] = torch.minimum(ramp[:eff], curve)
    if has_end_pin:
        ramp[-eff:] = torch.minimum(ramp[-eff:], curve.flip(0))
    return ramp.view(1, 1, 1, free_ticks)


def stabilize_audio_latent_continuity(
    audio_latent: torch.Tensor,
    root_audio_latent: torch.Tensor | AudioLatentStats,
    *,
    ctx_ticks: int = 0,
    end_ticks: int = 0,
    strength: float = DEFAULT_LATENT_STABILIZE_STRENGTH,
    seam_feather_ticks: int = DEFAULT_SEAM_FEATHER_TICKS,
    q_low: float = AUDIO_BG_QUANTILE_LOW,
    q_high: float = AUDIO_BG_QUANTILE_HIGH,
    speech_quantile: float = AUDIO_SPEECH_QUANTILE,
    rms_overshoot_ratio: float = LATENT_RMS_OVERSHOOT_RATIO,
    rms_knee_headroom: float = LATENT_RMS_KNEE_HEADROOM,
    hf_overshoot_ratio: float = LATENT_HF_OVERSHOOT_RATIO,
    hf_knee_headroom: float = LATENT_HF_KNEE_HEADROOM,
) -> torch.Tensor:
    """Stabilize H3 40 Hz BigVGAN audio latents against multi-hop drift and HF hiss accumulation.

    Supports both 3D `(B, C, T_ticks)` and 4D `(B, C, S, T_ticks)` tensors (e.g. H3's native
    `(B, 32, 2, T_ticks)`) across `fp16`, `bf16`, and `fp32` on CPU or CUDA:
    - Anchors low-energy background/noise-floor quantiles (`[q_low..q_high]`, default `[p10..p45]`)
      to the clean scene-root latent.
    - Soft-clamps upper channel background RMS, quantile IQR spread, and first-difference HF tick
      overshoot while leaving active speech and transient peaks (`> speech_quantile`, default `> p60`)
      completely uncompressed (`eff_scale == 1.0`, `hf_damp == 0.0`).
    - Strictly preserves frozen `:ctx_ticks` and `-end_ticks:` bit-for-bit (`carryErr == 0.0`).
    """
    if isinstance(ctx_ticks, bool) or not isinstance(ctx_ticks, int) or ctx_ticks < 0:
        raise ValueError(f"H3 Audio Continuity: ctx_ticks must be an integer >= 0, got {ctx_ticks!r}")
    if isinstance(end_ticks, bool) or not isinstance(end_ticks, int) or end_ticks < 0:
        raise ValueError(f"H3 Audio Continuity: end_ticks must be an integer >= 0, got {end_ticks!r}")
    if not (0.0 <= q_low < q_high < speech_quantile <= 1.0):
        raise ValueError(
            "H3 Audio Continuity: expected 0 <= q_low < q_high < speech_quantile <= 1, "
            f"got ({q_low}, {q_high}, {speech_quantile})"
        )

    z4_orig, was_3d = _as_4d_audio_latent(audio_latent, "audio_latent")
    orig_dtype = audio_latent.dtype
    device = audio_latent.device
    batch, channels, spatial, total_ticks = z4_orig.shape

    w_strength = float(strength)
    if w_strength <= 0.0 or (ctx_ticks + end_ticks >= total_ticks):
        return audio_latent.clone()

    if isinstance(root_audio_latent, AudioLatentStats):
        raw_root_stats = root_audio_latent
    else:
        raw_root_stats = compute_audio_latent_stats(root_audio_latent, q_low=q_low, q_high=q_high)
    root_stats = _adapt_root_stats(
        raw_root_stats, batch=batch, channels=channels, spatial=spatial, device=device
    )

    free_start = ctx_ticks
    free_end = total_ticks - end_ticks
    free_ticks = free_end - free_start
    z_free = z4_orig[..., free_start:free_end].float()

    cur_stats, e_cur, pair_mask_cur = _compute_stats_and_masks(z_free, q_low=q_low, q_high=q_high)
    seam_ramp = _build_seam_ramp(
        free_ticks,
        has_start_pin=(ctx_ticks > 0),
        has_end_pin=(end_ticks > 0),
        seam_feather_ticks=seam_feather_ticks,
        device=device,
    )

    # Distinguish bimodal (background + speech/transients) from unimodal stationary noise/hiss.
    e_45 = cur_stats.energy_q_high  # [B, 1]
    e_sp = torch.quantile(e_cur, float(speech_quantile), dim=-1, keepdim=True)
    e_95 = torch.quantile(e_cur, 0.95, dim=-1, keepdim=True)
    dim_cs = max(1, channels * spatial)
    gauss_95_45 = 1.0 + 1.85 / math.sqrt(2.0 * dim_cs)
    has_speech = (e_95 / e_45.clamp_min(1e-6)) > (gauss_95_45 * 1.15)

    stat_lo = e_45 * (1.0 + 2.2 / math.sqrt(2.0 * dim_cs))
    stat_hi = e_45 * (1.0 + 3.0 / math.sqrt(2.0 * dim_cs))
    gate_lo = torch.where(has_speech, e_45, stat_lo)
    gate_hi = torch.where(has_speech, e_sp, stat_hi)

    span_e = (gate_hi - gate_lo).clamp_min(1e-6)
    u_e = ((e_cur - gate_lo) / span_e).clamp(0.0, 1.0)
    bg_gate_2d = 0.5 * (1.0 + torch.cos(math.pi * u_e))
    # Guarantee bit-exact 0.0 gate on every active speech/transient tick (> speech_quantile).
    bg_gate_2d = torch.where(e_cur >= gate_hi, torch.zeros_like(bg_gate_2d), bg_gate_2d)
    bg_gate = bg_gate_2d.unsqueeze(1).unsqueeze(2)  # [B, 1, 1, T_free]

    # 1. Anchor background/noise-floor baseline ([p10..p45] mean + median center).
    root_center = 0.5 * (root_stats.bg_mean + root_stats.bg_q50)
    cur_center = 0.5 * (cur_stats.bg_mean + cur_stats.bg_q50)
    mean_shift = (min(1.0, w_strength) * seam_ramp) * (root_center - cur_center)
    local_center = cur_center + mean_shift
    ac = z_free - cur_center

    # 2. One-sided C1 tanh soft-clamp on upper background RMS and IQR spread (strictly 1.0 on speech).
    cap_rms = root_stats.bg_rms * float(rms_overshoot_ratio)
    excess_rms = (cur_stats.bg_rms - cap_rms).clamp_min(0.0)
    hcap_rms = (cap_rms * float(rms_knee_headroom)).clamp_min(1e-5)
    target_rms = cap_rms + hcap_rms * torch.tanh(excess_rms / hcap_rms)
    scale_rms = torch.where(
        cur_stats.bg_rms > cap_rms,
        (target_rms / cur_stats.bg_rms).clamp(0.0, 1.0),
        torch.ones_like(cur_stats.bg_rms),
    )

    cur_iqr = (cur_stats.bg_q75 - cur_stats.bg_q25).clamp_min(1e-5)
    cap_iqr = (root_stats.bg_q75 - root_stats.bg_q25).clamp_min(1e-5) * float(rms_overshoot_ratio)
    excess_iqr = (cur_iqr - cap_iqr).clamp_min(0.0)
    hcap_iqr = (cap_iqr * float(rms_knee_headroom)).clamp_min(1e-5)
    target_iqr = cap_iqr + hcap_iqr * torch.tanh(excess_iqr / hcap_iqr)
    scale_iqr = torch.where(cur_iqr > cap_iqr, (target_iqr / cur_iqr).clamp(0.0, 1.0), torch.ones_like(cur_iqr))

    raw_scale = torch.minimum(scale_rms, scale_iqr)
    w_bg = (min(1.0, w_strength) * seam_ramp * bg_gate).clamp(0.0, 1.0)
    eff_scale = 1.0 - w_bg * (1.0 - raw_scale)
    z_scaled = local_center + ac * eff_scale

    # 3. First-difference HF tick overshoot soft-clamp with 3-tick onset guard (zero pre-echo on transients).
    if free_ticks >= 2:
        dz_post = z_scaled[..., 1:] - z_scaled[..., :-1]
        pw = pair_mask_cur.float().unsqueeze(1).unsqueeze(2)
        pw_den = pw.sum(dim=-1, keepdim=True).clamp_min(1.0)
        post_hf_rms = torch.sqrt((dz_post.pow(2) * pw).sum(dim=-1, keepdim=True) / pw_den + 1e-12).clamp_min(1e-5)

        cap_hf = root_stats.bg_hf_rms * float(hf_overshoot_ratio)
        excess_hf = (post_hf_rms - cap_hf).clamp_min(0.0)
        if float(excess_hf.max()) > 1e-7:
            hcap_hf = (cap_hf * float(hf_knee_headroom)).clamp_min(1e-5)
            target_hf = cap_hf + hcap_hf * torch.tanh(excess_hf / hcap_hf)

            if free_ticks >= 3:
                padded = _replicate_pad_last(z_scaled, 1, 1)
                low_t = 0.25 * padded[..., :-2] + 0.50 * padded[..., 1:-1] + 0.25 * padded[..., 2:]
                g_pad = _replicate_pad_last(bg_gate, 1, 1)
                bg_gate_3 = torch.minimum(g_pad[..., :-2], torch.minimum(g_pad[..., 1:-1], g_pad[..., 2:]))
            else:
                low_t = 0.5 * z_scaled.mean(dim=-1, keepdim=True).expand_as(z_scaled) + 0.5 * z_scaled
                bg_gate_3 = torch.minimum(bg_gate[..., :1], bg_gate[..., 1:]).expand_as(bg_gate)

            high_t = z_scaled - low_t
            gated_high = bg_gate_3 * high_t
            d_corr = gated_high[..., 1:] - gated_high[..., :-1]

            qa = ((d_corr.pow(2) * pw).sum(dim=-1, keepdim=True) / pw_den)
            qb = (((dz_post * d_corr) * pw).sum(dim=-1, keepdim=True) / pw_den)
            qc = post_hf_rms.pow(2) - target_hf.pow(2)
            disc = (qb.pow(2) - qa * qc).clamp_min(0.0)
            alpha_raw = torch.where(
                (qc > 0.0) & (qb > 0.0) & (qa > 1e-12),
                ((qb - torch.sqrt(disc)) / qa.clamp_min(1e-12)).clamp(0.0, 1.0),
                torch.zeros_like(qa),
            )
            alpha_eff = (alpha_raw * min(1.0, w_strength) * seam_ramp).clamp(0.0, 1.0)
            z_out_free = z_scaled - alpha_eff * gated_high
        else:
            z_out_free = z_scaled
    else:
        z_out_free = z_scaled

    # 4. Copy into output tensor leaving frozen [:ctx_ticks] and [-end_ticks:] bit-exact (carryErr == 0.0).
    out4 = z4_orig.clone()
    out4[..., free_start:free_end] = z_out_free.to(dtype=orig_dtype)
    return out4.squeeze(2) if was_3d else out4


# ---------------------------------------------------------------------------
# 2. Minimum-Statistics Scene Room-Tone Extractor, Spectral Matcher & Cross-Bed
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RoomToneProfile:
    """Estimated stationary acoustic room-tone floor of a scene root."""

    psd: torch.Tensor
    magnitude_envelope: torch.Tensor
    freqs: torch.Tensor
    rms: torch.Tensor
    rms_db: float
    spectral_tilt_db_per_oct: float
    sample_rate: int
    n_fft: int
    hop_length: int
    pause_frame_ratio: float


@dataclass(frozen=True)
class _WaveformMeta:
    is_numpy: bool
    orig_dtype: torch.dtype | np.dtype
    orig_device: torch.device
    orig_ndim: int
    batch: int
    channels: int


def _to_2d_waveform(waveform: torch.Tensor | np.ndarray, label: str = "waveform") -> tuple[torch.Tensor, _WaveformMeta]:
    """Normalize 1D `[L]`, 2D `[C, L]`, or 3D `[B, C, L]` Tensor/ndarray into float32 `[C_flat, L]`."""
    is_np = isinstance(waveform, np.ndarray)
    if is_np:
        orig_dtype: torch.dtype | np.dtype = waveform.dtype
        t = torch.from_numpy(np.ascontiguousarray(waveform))
        orig_device = torch.device("cpu")
    elif isinstance(waveform, torch.Tensor):
        orig_dtype = waveform.dtype
        orig_device = waveform.device
        t = waveform.detach()
    else:
        raise ValueError(f"H3 Audio Continuity: {label} must be a torch.Tensor or numpy.ndarray")

    if t.ndim == 1:
        meta = _WaveformMeta(is_np, orig_dtype, orig_device, 1, 1, 1)
        return t.float().unsqueeze(0), meta
    if t.ndim == 2:
        if t.shape[0] < 1:
            raise ValueError(f"H3 Audio Continuity: {label} must have >= 1 channel, got {tuple(t.shape)}")
        meta = _WaveformMeta(is_np, orig_dtype, orig_device, 2, 1, int(t.shape[0]))
        return t.float(), meta
    if t.ndim == 3:
        if t.shape[0] < 1 or t.shape[1] < 1:
            raise ValueError(f"H3 Audio Continuity: {label} must be non-empty 3D [B, C, L], got {tuple(t.shape)}")
        b, c, length = int(t.shape[0]), int(t.shape[1]), int(t.shape[2])
        meta = _WaveformMeta(is_np, orig_dtype, orig_device, 3, b, c)
        return t.float().reshape(b * c, length), meta
    raise ValueError(f"H3 Audio Continuity: {label} expected 1D, 2D, or 3D waveform, got shape {tuple(t.shape)}")


def _restore_waveform(w2d: torch.Tensor, meta: _WaveformMeta) -> torch.Tensor | np.ndarray:
    """Restore `[C_flat, L]` float32 tensor back to caller's shape, device, dtype, and array type."""
    length = int(w2d.shape[-1])
    if meta.orig_ndim == 1:
        shaped = w2d[0]
    elif meta.orig_ndim == 2:
        shaped = w2d
    else:
        shaped = w2d.reshape(meta.batch, meta.channels, length)

    if meta.is_numpy:
        arr = shaped.detach().cpu().numpy()
        if np.issubdtype(meta.orig_dtype, np.floating):
            return arr.astype(meta.orig_dtype, copy=False)
        return arr.astype(np.float32, copy=False)

    out = shaped.to(device=meta.orig_device)
    if isinstance(meta.orig_dtype, torch.dtype) and meta.orig_dtype.is_floating_point:
        out = out.to(dtype=meta.orig_dtype)
    return out


def _resolve_stft_grid(num_samples: int, n_fft: int, hop_length: int) -> tuple[int, int]:
    if n_fft < 16:
        raise ValueError(f"H3 Audio Continuity: n_fft must be >= 16, got {n_fft}")
    eff_n_fft = int(n_fft)
    if num_samples < eff_n_fft:
        p2 = 1 << max(4, int(math.floor(math.log2(max(16, num_samples)))))
        eff_n_fft = min(eff_n_fft, p2)
    eff_hop = max(1, min(int(hop_length), eff_n_fft // 4))
    return eff_n_fft, eff_hop


def _exp_order_stat_bias(m_frames: int, k_lo: int, k_hi: int) -> float:
    """Exact finite-sample expectation of mean_{k=k_lo..k_hi} U_{(k)} for `m_frames` i.i.d. Exp(1) draws (Renyi)."""
    m = max(1, int(m_frames))
    lo = max(0, min(m - 1, int(k_lo)))
    hi = max(lo, min(m - 1, int(k_hi)))
    harmonic = 0.0
    acc = 0.0
    for k in range(hi + 1):
        harmonic += 1.0 / float(m - k)
        if k >= lo:
            acc += harmonic
    return max(1e-6, acc / float(hi - lo + 1))


def _sliding_spectral_median(log_psd: torch.Tensor, kernel_bins: int = 19) -> torch.Tensor:
    """1D reflect-padded sliding median along frequency bins `[C, F_int]` to reject narrowband tonal spikes."""
    f_len = int(log_psd.shape[-1])
    k = min(int(kernel_bins), f_len if (f_len % 2 == 1) else max(1, f_len - 1))
    if k < 3:
        return log_psd
    pad = k // 2
    padded = F.pad(log_psd.unsqueeze(1), (pad, pad), mode="reflect").squeeze(1)
    windows = padded.unfold(dimension=-1, size=k, step=1)  # [C, F_int, k]
    return windows.median(dim=-1).values


def _notch_narrowband_tonal_spikes(log_int: torch.Tensor, freqs_int: torch.Tensor) -> torch.Tensor:
    """Remove narrowband tonal spikes (e.g. 440 Hz sine tones) without clipping monotonic 1/f low-frequency tilt."""
    f_len = int(log_int.shape[-1])
    if f_len < 9:
        return log_int
    # Detrend coarse log-frequency slope first so monotonic 1/f pink/brown low-end bins (30-120 Hz)
    # never appear as outliers relative to reflect-padded higher-frequency neighbors.
    log_f = torch.log2(freqs_int.clamp_min(1.0)).unsqueeze(0)  # [1, F_int]
    x_c = log_f - log_f.mean(dim=-1, keepdim=True)
    y_c = log_int - log_int.mean(dim=-1, keepdim=True)
    slope = (x_c * y_c).sum(dim=-1, keepdim=True) / x_c.pow(2).sum(dim=-1, keepdim=True).clamp_min(1e-8)
    trend = log_int.mean(dim=-1, keepdim=True) + slope * x_c
    resid = log_int - trend

    med_resid = _sliding_spectral_median(resid, kernel_bins=19)
    # Narrowband tonal spikes exceed the detrended local 19-bin spectral median by > +5.5 dB (0.55 bel).
    clean_resid = torch.where(resid > (med_resid + 0.55), med_resid, resid)
    return trend + clean_resid


def _estimate_spectral_tilt_db_per_oct(psd: torch.Tensor, freqs: torch.Tensor, sample_rate: int) -> float:
    """Octave-weighted linear regression slope of `10 * log10(psd)` vs `log2(f)` in dB/octave."""
    mean_psd = psd.detach().float().mean(dim=0)
    if freqs.numel() < 6 or float(mean_psd.max()) <= 1e-18:
        return 0.0
    df = float(freqs[1] - freqs[0]) if freqs.numel() > 1 else 31.25
    f_min = max(100.0, 3.0 * df)
    f_max = min(10000.0, 0.42 * float(sample_rate))
    mask = (freqs >= f_min) & (freqs <= f_max) & (mean_psd > 1e-18)
    if int(mask.sum()) < 4:
        mask = (freqs > 0.0) & (mean_psd > 1e-18)
    if int(mask.sum()) < 2:
        return 0.0

    f_sel = freqs[mask].double()
    x = torch.log2(f_sel)
    y = 10.0 * torch.log10(mean_psd[mask].double().clamp_min(1e-18))
    # Weight by 1/f so every octave contributes equally regardless of linear FFT bin density.
    w = (1.0 / f_sel.clamp_min(1.0))
    w = w / w.sum().clamp_min(1e-12)
    x_bar = (w * x).sum()
    y_bar = (w * y).sum()
    var_x = (w * (x - x_bar).pow(2)).sum()
    if float(var_x) <= 1e-12:
        return 0.0
    cov_xy = (w * (x - x_bar) * (y - y_bar)).sum()
    return float((cov_xy / var_x).item())


def extract_room_tone_profile(
    waveform: torch.Tensor | np.ndarray,
    sample_rate: int = 32000,
    *,
    n_fft: int = DEFAULT_ROOM_TONE_N_FFT,
    hop_length: int = DEFAULT_ROOM_TONE_HOP,
    quantile: float = DEFAULT_ROOM_TONE_QUANTILE,
) -> RoomToneProfile:
    """Estimate a scene root's acoustic room-tone spectral envelope via STFT minimum statistics.

    Tracks low-energy speech-pause frames while excluding digital-zero drop-outs, loud speech
    formant bursts, and narrowband tonal spikes (such as 440 Hz test/musical tones), using
    exact finite-sample Renyi Exponential order-statistic bias calibration so colored noise
    floors (`pink` -3 dB/oct HVAC vs `white` 0 dB/oct hiss) and true RMS power are recovered
    accurately.
    """
    sr = int(sample_rate)
    if sr <= 0:
        raise ValueError(f"H3 Audio Continuity: sample_rate must be > 0, got {sample_rate!r}")
    if not (0.01 <= float(quantile) <= 0.50):
        raise ValueError(f"H3 Audio Continuity: quantile must be in [0.01, 0.50], got {quantile!r}")

    w2d, _ = _to_2d_waveform(waveform, "waveform")
    channels, num_samples = int(w2d.shape[0]), int(w2d.shape[-1])
    eff_n_fft, eff_hop = _resolve_stft_grid(max(16, num_samples), n_fft, hop_length)
    f_bins = eff_n_fft // 2 + 1
    freqs = torch.linspace(0.0, 0.5 * float(sr), steps=f_bins, device=w2d.device, dtype=torch.float32)

    if num_samples < 4 or float(w2d.abs().max()) <= 1e-9:
        zero_psd = torch.zeros((channels, f_bins), device=w2d.device, dtype=torch.float32)
        zero_rms = torch.zeros((channels,), device=w2d.device, dtype=torch.float32)
        return RoomToneProfile(
            psd=zero_psd,
            magnitude_envelope=zero_psd.clone(),
            freqs=freqs,
            rms=zero_rms,
            rms_db=-180.0,
            spectral_tilt_db_per_oct=0.0,
            sample_rate=sr,
            n_fft=eff_n_fft,
            hop_length=eff_hop,
            pause_frame_ratio=1.0,
        )

    if num_samples < eff_n_fft:
        w_stft = F.pad(w2d, (0, eff_n_fft - num_samples), mode="reflect" if num_samples > 1 else "constant")
    else:
        w_stft = w2d

    win = torch.hann_window(eff_n_fft, periodic=True, device=w2d.device, dtype=torch.float32)
    u_win = float(win.pow(2).sum().clamp_min(1e-8))
    pad_mode = "reflect" if int(w_stft.shape[-1]) > eff_n_fft // 2 else "constant"
    stft_c = torch.stft(
        w_stft,
        n_fft=eff_n_fft,
        hop_length=eff_hop,
        win_length=eff_n_fft,
        window=win,
        center=True,
        pad_mode=pad_mode,
        return_complex=True,
    )
    if int(stft_c.shape[-1]) >= 5:
        stft_eval = stft_c[..., 1:-1]
    else:
        stft_eval = stft_c

    power = stft_eval.abs().pow(2)  # [C, F_bins, M]
    total_frames = int(power.shape[-1])

    # 1. Exclude dead digital-zero drop-out frames before tracking the acoustic noise floor.
    frame_mean = power.mean(dim=(0, 1))
    live_mask = frame_mean > (1e-12 * u_win)
    if not bool(live_mask.any()):
        zero_psd = torch.zeros((channels, f_bins), device=w2d.device, dtype=torch.float32)
        zero_rms = torch.zeros((channels,), device=w2d.device, dtype=torch.float32)
        return RoomToneProfile(
            psd=zero_psd,
            magnitude_envelope=zero_psd.clone(),
            freqs=freqs,
            rms=zero_rms,
            rms_db=-180.0,
            spectral_tilt_db_per_oct=0.0,
            sample_rate=sr,
            n_fft=eff_n_fft,
            hop_length=eff_hop,
            pause_frame_ratio=1.0,
        )

    p_live = power[:, :, live_mask]
    m_live = int(p_live.shape[-1])

    # 2. Speech-pause & tonal-burst rejection (combines broadband energy + peak bin energy).
    f_pow = p_live.mean(dim=(0, 1))
    f_peak = p_live[:, 1:-1, :].amax(dim=(0, 1)) if f_bins > 2 else f_pow
    active_score = f_pow + 0.03 * f_peak
    q_floor = min(0.20, max(0.05, float(quantile)))
    score_floor = torch.quantile(active_score, q_floor)
    pause_mask = active_score <= (score_floor * 4.5 + 1e-18)

    min_pause = min(m_live, max(3, int(round(0.08 * m_live))))
    if int(pause_mask.sum()) < min_pause:
        _, idx_low = torch.topk(active_score, k=min_pause, largest=False)
        pause_mask = torch.zeros(m_live, device=w2d.device, dtype=torch.bool)
        pause_mask[idx_low] = True

    p_pause = p_live[:, :, pause_mask]
    m_pause = int(p_pause.shape[-1])
    pause_ratio = float(m_pause) / float(max(1, total_frames))

    # 3. Minimum-statistics order-statistic L-estimator around `quantile` (`p15`) with exact Renyi bias correction.
    p_sorted, _ = torch.sort(p_pause, dim=-1)
    q_val = float(quantile)
    k_lo = max(0, int(math.floor(max(0.0, q_val - 0.10) * m_pause)))
    k_hi = max(k_lo, min(m_pause - 1, int(math.ceil(min(0.45, q_val + 0.15) * m_pause)) - 1))
    exp_bias = _exp_order_stat_bias(m_pause, k_lo, k_hi)
    psd = p_sorted[..., k_lo : k_hi + 1].mean(dim=-1) / (exp_bias * u_win)

    # 4. Reject narrowband stationary tonal spikes (e.g. continuous 440 Hz tone) via 17-bin spectral median clamp
    #    and apply gentle 3-bin spectral smoothing without altering broadband tilt.
    if f_bins > 4:
        interior = psd[:, 1:-1].clamp_min(1e-18)
        log_int = torch.log10(interior)
        notched_log = _notch_narrowband_tonal_spikes(log_int, freqs[1:-1])
        clamped_lin = torch.pow(10.0, notched_log)
        # Smooth in linear power space so Parseval energy is conserved without log-domain Jensen downward bias.
        pad_lin = _replicate_pad_last(clamped_lin, 1, 1)
        smooth_lin = 0.25 * pad_lin[:, :-2] + 0.50 * pad_lin[:, 1:-1] + 0.25 * pad_lin[:, 2:]
        psd = psd.clone()
        psd[:, 1:-1] = smooth_lin

    # Zero DC offset and match Nyquist bin smoothly.
    psd = psd.clone()
    psd[:, 0] = 0.0
    if f_bins >= 2:
        psd[:, -1] = psd[:, -2]

    mag_env = torch.sqrt(psd.clamp_min(0.0))
    if f_bins > 2:
        parseval_var = (2.0 * psd[:, 1:-1].sum(dim=-1) + psd[:, -1]).clamp_min(0.0) / float(eff_n_fft)
    else:
        parseval_var = psd.mean(dim=-1).clamp_min(0.0)
    rms = torch.sqrt(parseval_var)
    mean_rms = float(rms.mean().item())
    rms_db = 20.0 * math.log10(max(1e-9, mean_rms)) if mean_rms > 0.0 else -180.0
    tilt = _estimate_spectral_tilt_db_per_oct(psd, freqs, sr)

    return RoomToneProfile(
        psd=psd,
        magnitude_envelope=mag_env,
        freqs=freqs,
        rms=rms,
        rms_db=rms_db,
        spectral_tilt_db_per_oct=tilt,
        sample_rate=sr,
        n_fft=eff_n_fft,
        hop_length=eff_hop,
        pause_frame_ratio=pause_ratio,
    )


def _adapt_profile_channels(
    profile: RoomToneProfile,
    channels: int,
    n_fft: int,
    device: torch.device,
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    """Adapt `(psd, magnitude_envelope, rms)` of `profile` to `(channels, n_fft // 2 + 1)` on `device`."""
    psd = profile.psd.to(device=device, dtype=torch.float32)
    rms = profile.rms.to(device=device, dtype=torch.float32)
    p_ch = int(psd.shape[0])
    if p_ch != channels:
        if p_ch == 1:
            psd = psd.expand(channels, -1).clone()
            rms = rms.expand(channels).clone()
        elif channels == 1:
            psd = psd.mean(dim=0, keepdim=True)
            rms = rms.mean(dim=0, keepdim=True)
        else:
            reps = math.ceil(channels / p_ch)
            psd = psd.repeat(reps, 1)[:channels]
            rms = rms.repeat(reps)[:channels]

    want_bins = n_fft // 2 + 1
    if int(psd.shape[-1]) != want_bins:
        old_n_fft = max(2, (int(psd.shape[-1]) - 1) * 2)
        psd = F.interpolate(psd.unsqueeze(0), size=want_bins, mode="linear", align_corners=True).squeeze(0)
        psd = psd * (float(n_fft) / float(old_n_fft))
        psd[:, 0] = 0.0
    mag = torch.sqrt(psd.clamp_min(0.0))
    return psd, mag, rms


def synthesize_room_tone(
    profile: RoomToneProfile,
    num_samples: int,
    *,
    channels: int | None = None,
    seed: int = 0,
    device: torch.device | None = None,
) -> torch.Tensor:
    """Synthesize a phase-continuous stationary room-tone bed `[C, num_samples]` matching `profile`."""
    out_ch = int(channels if channels is not None else profile.psd.shape[0])
    dev = device if device is not None else profile.psd.device
    n_out = max(0, int(num_samples))
    if n_out == 0 or float(profile.rms.max()) <= 1e-9:
        return torch.zeros((out_ch, n_out), device=dev, dtype=torch.float32)

    n_fft = int(profile.n_fft)
    hop = int(profile.hop_length)
    _, mag_env, target_rms = _adapt_profile_channels(profile, out_ch, n_fft, dev)

    pad_len = n_fft
    total_len = n_out + 2 * pad_len
    gen = torch.Generator(device="cpu").manual_seed(int(seed) & 0x7FFFFFFF)
    white = torch.randn((out_ch, total_len), generator=gen, dtype=torch.float32).to(device=dev)

    win = torch.hann_window(n_fft, periodic=True, device=dev, dtype=torch.float32)
    z_stft = torch.stft(
        white,
        n_fft=n_fft,
        hop_length=hop,
        win_length=n_fft,
        window=win,
        center=True,
        pad_mode="reflect",
        return_complex=True,
    )
    shaped = z_stft * mag_env.unsqueeze(-1)
    bed_full = torch.istft(
        shaped,
        n_fft=n_fft,
        hop_length=hop,
        win_length=n_fft,
        window=win,
        center=True,
        length=total_len,
    )
    bed = bed_full[:, pad_len : pad_len + n_out]
    bed = bed - bed.mean(dim=-1, keepdim=True)
    cur_rms = bed.pow(2).mean(dim=-1, keepdim=True).sqrt().clamp_min(1e-9)
    return bed * (target_rms.unsqueeze(-1) / cur_rms)


def _soft_headroom_guard(out: torch.Tensor, ref_peak: float) -> torch.Tensor:
    """Prevent digital clipping (> 1.0) when input peak was within unit full-scale `[-1, 1]`."""
    if ref_peak > 1.0 + 1e-6:
        return out
    max_abs = float(out.abs().max().item()) if out.numel() > 0 else 0.0
    if max_abs <= 0.995:
        return out
    knee = 0.97
    headroom = 1.0 - knee
    abs_x = out.abs()
    compressed = knee + headroom * torch.tanh((abs_x - knee).clamp_min(0.0) / headroom)
    return torch.where(abs_x > knee, torch.sign(out) * compressed, out).clamp(-1.0, 1.0)


def _asymmetric_speech_envelope(raw_prob: torch.Tensor, release_alpha: float = 0.72) -> torch.Tensor:
    """1-frame pre-lookahead instant attack + smooth exponential release on `[M]` speech activity."""
    m = int(raw_prob.numel())
    if m <= 1:
        return raw_prob.clamp(0.0, 1.0)
    # Dilate by +/-1 frame (~8 ms lookahead) so consonant onset transients duck bed immediately.
    p_pad = F.pad(raw_prob.view(1, 1, m), (1, 1), mode="replicate")
    attacked = F.max_pool1d(p_pad, kernel_size=3, stride=1).view(m)
    vals = attacked.tolist()
    smoothed = [0.0] * m
    cur = 0.0
    a = float(release_alpha)
    for idx, v in enumerate(vals):
        cur = v if v >= cur else (a * cur + (1.0 - a) * v)
        smoothed[idx] = cur
    return torch.tensor(smoothed, device=raw_prob.device, dtype=torch.float32).clamp(0.0, 1.0)


def match_scene_room_tone(
    waveform: torch.Tensor | np.ndarray,
    root_profile: RoomToneProfile | torch.Tensor | np.ndarray,
    sample_rate: int = 32000,
    *,
    join: str = "cut",
    speech_duck: float = DEFAULT_SPEECH_DUCK,
    color_match_strength: float = DEFAULT_COLOR_MATCH_STRENGTH,
    seed: int = 0,
) -> torch.Tensor | np.ndarray:
    """Match a same-scene cut clip's background noise floor & fill dead digital-zero drop-outs.

    - No-op when `join == "new_scene"` so genuine scene cuts never inherit prior room tone.
    - Shapes non-zero quiet pause hiss toward `root_profile`'s spectral tilt without touching active
      speech waveforms (`speech_prob == 1.0` frames bypass STFT filtering completely).
    - Injects an energy-complementary continuous room-tone bed across dead digital-zero gaps with
      pre-lookahead envelope ducking under active speech transients and strict anti-clipping safety.
    """
    w2d, meta = _to_2d_waveform(waveform, "waveform")
    if str(join).strip().lower() == "new_scene":
        return _restore_waveform(w2d.clone(), meta)

    sr = int(sample_rate)
    profile = (
        root_profile
        if isinstance(root_profile, RoomToneProfile)
        else extract_room_tone_profile(root_profile, sr)
    )
    channels, num_samples = int(w2d.shape[0]), int(w2d.shape[-1])
    if num_samples < 16 or float(profile.rms.max()) <= 1e-8:
        return _restore_waveform(w2d.clone(), meta)

    ref_peak = float(w2d.abs().max().item())
    n_fft, hop = _resolve_stft_grid(num_samples, profile.n_fft, profile.hop_length)
    root_psd, _, root_rms = _adapt_profile_channels(profile, channels, n_fft, w2d.device)
    root_rms_mean = float(root_rms.mean().clamp_min(1e-8).item())

    win = torch.hann_window(n_fft, periodic=True, device=w2d.device, dtype=torch.float32)
    u_win = float(win.pow(2).sum().clamp_min(1e-8))
    pad_mode = "reflect" if num_samples > n_fft // 2 else "constant"
    x_stft = torch.stft(
        w2d,
        n_fft=n_fft,
        hop_length=hop,
        win_length=n_fft,
        window=win,
        center=True,
        pad_mode=pad_mode,
        return_complex=True,
    )
    power = x_stft.abs().pow(2)  # [C, F, M]
    m_frames = int(power.shape[-1])
    f_bins = int(power.shape[1])

    # Frame RMS & peak-boosted transient/speech detector.
    if f_bins > 2:
        frame_var = (2.0 * power[:, 1:-1, :].sum(dim=1) + power[:, -1, :]).clamp_min(0.0) / (float(n_fft) * u_win)
        frame_peak = (power[:, 1:-1, :].amax(dim=1) / u_win).clamp_min(0.0).sqrt()
    else:
        frame_var = (power.mean(dim=1) / u_win).clamp_min(0.0)
        frame_peak = frame_var.sqrt()
    frame_rms = frame_var.sqrt()  # [C, M]
    broad_rms = frame_rms.mean(dim=0)  # [M]
    broad_level = torch.maximum(broad_rms, 0.30 * frame_peak.mean(dim=0))

    live_frames = broad_rms[broad_rms > 0.20 * root_rms_mean]
    if live_frames.numel() >= 4:
        clip_floor = float(torch.quantile(live_frames, 0.20).item())
        ref_floor = max(root_rms_mean, min(clip_floor, 2.8 * root_rms_mean))
    else:
        ref_floor = root_rms_mean

    sp_lo = 2.2 * ref_floor
    sp_hi = 4.2 * ref_floor
    u_sp = ((broad_level - sp_lo) / max(1e-8, sp_hi - sp_lo)).clamp(0.0, 1.0)
    raw_speech_prob = 0.5 * (1.0 - torch.cos(math.pi * u_sp))
    speech_prob = _asymmetric_speech_envelope(raw_speech_prob)  # [M]

    # Optional gentle spectral-tilt EQ on non-zero quiet hiss pauses (bypassed 100% during speech).
    c_strength = max(0.0, min(1.0, float(color_match_strength)))
    hiss_pause_mask = (speech_prob < 0.25) & (broad_rms > 0.22 * root_rms_mean)
    if c_strength > 0.0 and int(hiss_pause_mask.sum()) >= 3 and f_bins > 4:
        pause_pow = power[:, :, hiss_pause_mask].mean(dim=-1) / u_win  # [C, F]
        k_smooth = min(15, f_bins if (f_bins % 2 == 1) else f_bins - 1)
        pad_s = k_smooth // 2
        sm_root = F.avg_pool1d(F.pad(root_psd.unsqueeze(1), (pad_s, pad_s), mode="replicate"), k_smooth, 1).squeeze(1)
        sm_clip = F.avg_pool1d(F.pad(pause_pow.unsqueeze(1), (pad_s, pad_s), mode="replicate"), k_smooth, 1).squeeze(1)
        eps_psd = (root_rms_mean ** 2) * 1e-3 + 1e-16
        g_eq = torch.sqrt((sm_root + eps_psd) / (sm_clip + eps_psd)).clamp(0.25, 4.0)
        g_eq[:, 0] = 0.0
        x_eq = torch.istft(
            x_stft * g_eq.unsqueeze(-1),
            n_fft=n_fft,
            hop_length=hop,
            win_length=n_fft,
            window=win,
            center=True,
            length=num_samples,
        )
        w_eq_frame = (c_strength * (1.0 - speech_prob)).view(1, 1, m_frames)
        w_eq_sample = F.interpolate(w_eq_frame, size=num_samples, mode="linear", align_corners=True).squeeze(0)
        x_base = (1.0 - w_eq_sample) * w2d + w_eq_sample * x_eq

        # Recompute post-EQ pause RMS for exact energy-complementary room-bed injection.
        x_base_stft = torch.stft(
            x_base,
            n_fft=n_fft,
            hop_length=hop,
            win_length=n_fft,
            window=win,
            center=True,
            pad_mode=pad_mode,
            return_complex=True,
        )
        p_base = x_base_stft.abs().pow(2)
        r_local = ((2.0 * p_base[:, 1:-1, :].sum(dim=1) + p_base[:, -1, :]).clamp_min(0.0) / (float(n_fft) * u_win)).sqrt()
    else:
        x_base = w2d
        r_local = frame_rms

    # Energy-complementary bed injection in silent gaps + envelope ducking under active speech transients.
    bed = synthesize_room_tone(profile, num_samples, channels=channels, seed=seed, device=w2d.device)
    ratio_sq = (r_local / root_rms.unsqueeze(-1).clamp_min(1e-8)).pow(2)
    deficit_gain = (1.0 - ratio_sq).clamp(0.0, 1.0).sqrt()  # [C, M]
    duck_gain = (1.0 - max(0.0, min(1.0, float(speech_duck))) * speech_prob).unsqueeze(0)  # [1, M]
    g_bed_frame = deficit_gain * duck_gain
    if m_frames >= 3:
        g_pad = F.pad(g_bed_frame.unsqueeze(1), (1, 1), mode="replicate").squeeze(1)
        g_bed_frame = 0.25 * g_pad[..., :-2] + 0.50 * g_pad[..., 1:-1] + 0.25 * g_pad[..., 2:]
    g_bed_sample = F.interpolate(
        g_bed_frame.unsqueeze(0), size=num_samples, mode="linear", align_corners=True
    ).squeeze(0)

    out = _soft_headroom_guard(x_base + g_bed_sample * bed, ref_peak)
    return _restore_waveform(out, meta)


def _align_bed_phase(
    ref_tail: torch.Tensor,
    bridge: torch.Tensor,
    left_len: int,
    right_len: int,
    max_shift: int = 16,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Return contiguous `(bed_left, bed_right)` avoiding tonal anti-phase cancellation without biasing uncorrelated noise."""
    base_left = bridge[:, :left_len]
    base_right = bridge[:, left_len : left_len + right_len]
    denom = float((ref_tail.norm() * base_left.norm()).clamp_min(1e-12).item())
    corr0 = float((ref_tail * base_left).sum().item()) / denom
    # Keep uncorrelated stochastic room tone untouched so E[(cos*a + sin*b)^2] == (cos^2 + sin^2)*sigma^2 == sigma^2.
    if corr0 >= -0.30:
        return base_left, base_right

    max_off = min(max(0, int(max_shift)), max(0, int(bridge.shape[-1]) - (left_len + right_len)))
    best_corr = corr0
    best_off = 0
    best_sign = 1.0
    for off in range(0, max_off + 1):
        cand = bridge[:, off : off + left_len]
        c_denom = float((ref_tail.norm() * cand.norm()).clamp_min(1e-12).item())
        c_val = float((ref_tail * cand).sum().item()) / c_denom
        if abs(c_val) > abs(best_corr) or c_val > best_corr:
            best_corr = abs(c_val)
            best_off = off
            best_sign = -1.0 if c_val < 0.0 else 1.0
    bed_left = best_sign * bridge[:, best_off : best_off + left_len]
    bed_right = best_sign * bridge[:, best_off + left_len : best_off + left_len + right_len]
    return bed_left, bed_right


def equal_power_crossfade(
    prev_waveform: torch.Tensor | np.ndarray,
    next_waveform: torch.Tensor | np.ndarray,
    fade_samples: int,
    *,
    phase_coherent: bool = False,
) -> torch.Tensor | np.ndarray:
    """Overlap equal-power (`cos`/`sin`, `cos^2 + sin^2 == 1.0`) cross-fade of two waveforms.

    Preserves exact constant RMS power across uncorrelated room-tone seams (eliminating the -3.01 dB
    midpoint dip of linear cross-fades) and returns `L_prev + L_next - eff_fade` samples.
    """
    prev_2d, meta = _to_2d_waveform(prev_waveform, "prev_waveform")
    next_2d, _ = _to_2d_waveform(next_waveform, "next_waveform")
    next_2d = next_2d.to(device=prev_2d.device, dtype=torch.float32)

    channels = int(prev_2d.shape[0])
    if int(next_2d.shape[0]) != channels:
        if int(next_2d.shape[0]) == 1:
            next_2d = next_2d.expand(channels, -1)
        elif channels == 1:
            next_2d = next_2d.mean(dim=0, keepdim=True)
        else:
            next_2d = next_2d.repeat(math.ceil(channels / int(next_2d.shape[0])), 1)[:channels]

    n_prev, n_next = int(prev_2d.shape[-1]), int(next_2d.shape[-1])
    f_len = min(max(0, int(fade_samples)), n_prev, n_next)
    if f_len <= 0:
        return _restore_waveform(torch.cat([prev_2d, next_2d], dim=-1), meta)

    theta = ((torch.arange(f_len, device=prev_2d.device, dtype=torch.float32) + 0.5) / float(f_len)) * (
        0.5 * math.pi
    )
    w_prev = torch.cos(theta).unsqueeze(0)
    w_next = torch.sin(theta).unsqueeze(0)

    a_seg = prev_2d[:, n_prev - f_len :]
    b_seg = next_2d[:, :f_len]
    if phase_coherent:
        denom = float((a_seg.norm() * b_seg.norm()).clamp_min(1e-12).item())
        corr = float((a_seg * b_seg).sum().item()) / denom
        # Only flip sign on strongly anti-phase tonal tails (`corr < -0.35`), keeping random room noise intact.
        if corr < -0.35:
            b_seg = -b_seg
            next_2d = -next_2d

    blended = w_prev * a_seg + w_next * b_seg
    ref_peak = max(float(prev_2d.abs().max().item()), float(next_2d.abs().max().item()))
    out = _soft_headroom_guard(
        torch.cat([prev_2d[:, : n_prev - f_len], blended, next_2d[:, f_len:]], dim=-1),
        ref_peak,
    )
    return _restore_waveform(out, meta)


def _micro_declick_seam(merged: torch.Tensor, cut_idx: int, sample_rate: int) -> None:
    """In-place +/-2.5 ms C1 symmetric step de-click across `cut_idx` without shifting sample count."""
    total = int(merged.shape[-1])
    if cut_idx <= 1 or cut_idx >= total - 1:
        return
    jump = merged[:, cut_idx : cut_idx + 1] - merged[:, cut_idx - 1 : cut_idx]
    if float(jump.abs().max().item()) <= 1e-4:
        return
    half = min(max(2, round(0.0025 * int(sample_rate))), cut_idx, total - cut_idx)
    t = (torch.arange(half, device=merged.device, dtype=torch.float32) + 0.5) / float(half)
    left_curve = 0.5 * (0.5 - 0.5 * torch.cos(math.pi * t)).unsqueeze(0)
    right_curve = -0.5 * (0.5 + 0.5 * torch.cos(math.pi * t)).unsqueeze(0)
    merged[:, cut_idx - half : cut_idx] += jump * left_curve
    merged[:, cut_idx : cut_idx + half] += jump * right_curve


def crossbed_same_scene_cut_audio(
    prev_waveform: torch.Tensor | np.ndarray,
    next_waveform: torch.Tensor | np.ndarray,
    sample_rate: int = 32000,
    *,
    root_profile: RoomToneProfile | torch.Tensor | np.ndarray | None = None,
    join: str = "cut",
    crossfade_seconds: float = DEFAULT_CUT_CROSSFADE_SECONDS,
    preserve_length: bool = True,
    match_room_tone: bool = True,
    speech_duck: float = DEFAULT_SPEECH_DUCK,
    seed: int = 0,
) -> torch.Tensor | np.ndarray:
    """Join two clip waveforms across a same-scene cut with continuous room-tone & equal-power cross-fading.

    - When `join == "new_scene"`, skips room-tone carry across scenes and performs only a clean +/-2.5 ms
      micro-declick (preserving exact `L_prev + L_next` A/V timeline sync).
    - Otherwise (`join != "new_scene"`):
      1. Extracts (or uses) `root_profile` and fills digital-zero drop-outs / matches shifted hiss color
         across `prev_waveform` and `next_waveform` with speech-transient envelope ducking.
      2. Cross-fades the cut boundary using phase-coherent equal-power (`sin`/`cos`, `sin^2 + cos^2 == 1.0`)
         weights — either timeline-length-preserving (`preserve_length=True`, `L_prev + L_next` samples via a
         continuous room-tone cross-bed that ducks under boundary speech plosives) or direct overlap
         (`preserve_length=False`, `L_prev + L_next - fade_samples` samples).
    """
    sr = int(sample_rate)
    if sr <= 0:
        raise ValueError(f"H3 Audio Continuity: sample_rate must be > 0, got {sample_rate!r}")

    prev_2d, meta = _to_2d_waveform(prev_waveform, "prev_waveform")
    next_2d, _ = _to_2d_waveform(next_waveform, "next_waveform")
    next_2d = next_2d.to(device=prev_2d.device, dtype=torch.float32)

    channels = int(prev_2d.shape[0])
    if int(next_2d.shape[0]) != channels:
        if int(next_2d.shape[0]) == 1:
            next_2d = next_2d.expand(channels, -1).clone()
        elif channels == 1:
            next_2d = next_2d.mean(dim=0, keepdim=True)
        else:
            next_2d = next_2d.repeat(math.ceil(channels / int(next_2d.shape[0])), 1)[:channels]

    n_prev, n_next = int(prev_2d.shape[-1]), int(next_2d.shape[-1])
    if n_prev == 0 or n_next == 0:
        return _restore_waveform(torch.cat([prev_2d, next_2d], dim=-1), meta)

    ref_peak = max(float(prev_2d.abs().max().item()), float(next_2d.abs().max().item()))
    is_new_scene = str(join).strip().lower() == "new_scene"
    if is_new_scene:
        if not preserve_length:
            f_short = min(round(0.005 * sr), n_prev // 4, n_next // 4)
            return equal_power_crossfade(prev_waveform, next_waveform, f_short, phase_coherent=False)
        merged_new = torch.cat([prev_2d, next_2d], dim=-1)
        _micro_declick_seam(merged_new, n_prev, sr)
        return _restore_waveform(_soft_headroom_guard(merged_new, ref_peak), meta)

    if root_profile is None:
        profile = extract_room_tone_profile(prev_2d, sr)
    elif isinstance(root_profile, RoomToneProfile):
        profile = root_profile
    else:
        profile = extract_room_tone_profile(root_profile, sr)

    if match_room_tone and float(profile.rms.max()) > 1e-8:
        prev_m = match_scene_room_tone(
            prev_2d, profile, sr, join=join, speech_duck=speech_duck, seed=int(seed) + 101
        )
        next_m = match_scene_room_tone(
            next_2d, profile, sr, join=join, speech_duck=speech_duck, seed=int(seed) + 202
        )
        assert isinstance(prev_m, torch.Tensor) and isinstance(next_m, torch.Tensor)
    else:
        prev_m, next_m = prev_2d.clone(), next_2d.clone()

    fade_samples = min(max(0, round(float(crossfade_seconds) * sr)), n_prev // 2, n_next // 2)
    if fade_samples < 2:
        merged_short = torch.cat([prev_m, next_m], dim=-1)
        _micro_declick_seam(merged_short, n_prev, sr)
        return _restore_waveform(_soft_headroom_guard(merged_short, ref_peak), meta)

    if not preserve_length:
        faded = equal_power_crossfade(prev_m, next_m, fade_samples, phase_coherent=True)
        assert isinstance(faded, torch.Tensor)
        return _restore_waveform(_soft_headroom_guard(faded, ref_peak), meta)

    # Timeline-length-preserving equal-power cross-bed (`L_prev + L_next` exact samples).
    if float(profile.rms.max()) <= 1e-8:
        merged_quiet = torch.cat([prev_m, next_m], dim=-1)
        _micro_declick_seam(merged_quiet, n_prev, sr)
        return _restore_waveform(_soft_headroom_guard(merged_quiet, ref_peak), meta)

    root_rms_mean = float(profile.rms.mean().clamp_min(1e-8).item())
    left_rms = float(prev_m[:, n_prev - fade_samples :].pow(2).mean().sqrt().item())
    right_rms = float(next_m[:, :fade_samples].pow(2).mean().sqrt().item())
    duck = max(0.0, min(1.0, float(speech_duck)))
    sp_left = max(0.0, min(1.0, (left_rms / root_rms_mean - 2.2) / 2.0))
    sp_right = max(0.0, min(1.0, (right_rms / root_rms_mean - 2.2) / 2.0))

    min_fade = min(fade_samples, max(2, round(0.003 * sr)))
    f_left = max(min_fade, round(fade_samples * (1.0 - duck * sp_left)))
    f_right = max(min_fade, round(fade_samples * (1.0 - duck * sp_right)))

    extra_shift = 16
    bridge = synthesize_room_tone(
        profile,
        f_left + f_right + extra_shift,
        channels=channels,
        seed=int(seed) + 303,
        device=prev_2d.device,
    )
    bed_left, bed_right = _align_bed_phase(
        prev_m[:, n_prev - f_left :],
        bridge,
        f_left,
        f_right,
        max_shift=extra_shift,
    )
    if sp_left == 0.0 and sp_right == 0.0:
        local_seam_rms = 0.5 * (
            prev_m[:, n_prev - f_left :].pow(2).mean(dim=-1, keepdim=True).sqrt()
            + next_m[:, :f_right].pow(2).mean(dim=-1, keepdim=True).sqrt()
        )
        prof_ch_rms = profile.rms.to(device=prev_2d.device, dtype=torch.float32)
        if int(prof_ch_rms.numel()) == 1 and channels > 1:
            prof_ch_rms = prof_ch_rms.expand(channels)
        prof_ch_rms = prof_ch_rms[:channels].unsqueeze(-1).clamp_min(1e-8)
        gain_match = (local_seam_rms / prof_ch_rms).clamp(0.75, 1.35)
        bed_left = bed_left * gain_match
        bed_right = bed_right * gain_match

    theta_l = ((torch.arange(f_left, device=prev_2d.device, dtype=torch.float32) + 0.5) / float(f_left)) * (
        0.5 * math.pi
    )
    theta_r = ((torch.arange(f_right, device=prev_2d.device, dtype=torch.float32) + 0.5) / float(f_right)) * (
        0.5 * math.pi
    )
    left_zone = torch.cos(theta_l).unsqueeze(0) * prev_m[:, n_prev - f_left :] + torch.sin(theta_l).unsqueeze(
        0
    ) * bed_left
    right_zone = torch.cos(theta_r).unsqueeze(0) * bed_right + torch.sin(theta_r).unsqueeze(0) * next_m[:, :f_right]

    merged = torch.cat([prev_m[:, : n_prev - f_left], left_zone, right_zone, next_m[:, f_right:]], dim=-1)
    _micro_declick_seam(merged, n_prev, sr)
    return _restore_waveform(_soft_headroom_guard(merged, ref_peak), meta)
