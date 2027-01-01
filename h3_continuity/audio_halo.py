"""Chunked overlap-discard BigVGAN Halo audio decoding and A/V sample rate matching.

The overlap-discard BigVGAN halo technique follows public ideas from sfumato-ai/tela (MIT)
and ComfyUI-MiniMaxH3-PrefixStream (MIT).
"""

from __future__ import annotations

import math
from typing import Callable

import torch

from . import media
from .timing import AUDIO_TICKS_PER_SECOND

DEFAULT_CORE_TICKS = 256  # 6.4 s core per BigVGAN decode pass
DEFAULT_HALO_TICKS = 40   # 1.0 s context halo per side (~10-tick margin past BigVGAN's ~30.5-tick half-RF)
AUDIO_NORMALIZE_MODES = ("raw", "std5")
_SINC_BLOCK_SAMPLES = 65536
_SINC_HALF_WIDTH = 12     # 24-tap Kaiser-windowed sinc (>95 dB SNR)
_SINC_KAISER_BETA = 9.0
_MAX_DEFICIT_STRETCH = 0.02  # 2% (~0.34 semitones) max pitch shift for deficit rate-matching


def _resolve_sample_rate(audio_vae) -> int:
    for attr in ("audio_sample_rate_output", "audio_sample_rate", "output_sample_rate", "sample_rate"):
        raw = getattr(audio_vae, attr, None)
        if raw:
            return int(raw)
    fsm = getattr(audio_vae, "first_stage_model", None)
    if fsm is not None:
        for attr in ("output_sample_rate", "sample_rate"):
            raw = getattr(fsm, attr, None)
            if raw:
                return int(raw)
    return 32000


def _resolve_hop(audio_vae, sample_rate: int) -> int:
    raw = getattr(audio_vae, "upscale_ratio", None)
    if isinstance(raw, int) and raw > 0:
        return raw
    fsm = getattr(audio_vae, "first_stage_model", None)
    if fsm is not None:
        for attr in ("hop_length", "samples_per_latent"):
            val = getattr(fsm, attr, None)
            if isinstance(val, int) and val > 0:
                return val
    return max(1, round(sample_rate / AUDIO_TICKS_PER_SECOND))


def _normalize_decoded_chunk(decoded: torch.Tensor, expected_samples: int) -> torch.Tensor:
    """Convert `[B, L, C]` (ComfyUI VAE.decode) or `[B, C, L]` (raw AudioVAE) into float32 CPU `[C, L]`."""
    t = decoded.detach().float().cpu()
    if t.ndim == 2:
        # [L, C] vs [C, L]
        if t.shape[-1] in (1, 2) and (t.shape[0] == expected_samples or t.shape[0] > t.shape[-1]):
            return t.movedim(-1, 0)[:2].contiguous()
        return t[:2].contiguous()
    if t.ndim != 3:
        raise ValueError(f"H3 Audio Halo: unexpected decoded waveform shape {tuple(t.shape)}")
    t = t[:1]
    # ComfyUI VAE.decode returns [B, L, C]; raw MiniMaxH3AudioVAE.decode returns [B, C, L].
    if t.shape[-1] in (1, 2) and (t.shape[1] == expected_samples or t.shape[1] > t.shape[-1]):
        return t.movedim(-1, 1)[0, :2].contiguous()
    return t[0, :2].contiguous()


def apply_std5_normalization(waveform: torch.Tensor) -> torch.Tensor:
    """Apply ComfyUI `VAEDecodeAudio`'s `max(1.0, std * 5.0)` scaling once over the full waveform."""
    out = waveform.detach().float().cpu()
    if out.numel() <= 1:
        return out.clone()
    scale = max(1.0, float(out.std()) * 5.0)
    return out / scale


def decode_audio_halo(
    audio_vae,
    audio_latent: torch.Tensor,
    *,
    core_ticks: int = DEFAULT_CORE_TICKS,
    halo_ticks: int = DEFAULT_HALO_TICKS,
    prepend_latent: torch.Tensor | None = None,
    append_latent: torch.Tensor | None = None,
    normalize: str = "raw",
    root_audio_latent: torch.Tensor | None = None,
    stabilize_strength: float = 0.0,
    stabilize_ctx_ticks: int = 0,
    stabilize_end_ticks: int = 0,
    room_tone_profile=None,
    room_tone_join: str = "continue",
    check_cancel: Callable[[], None] | None = None,
) -> tuple[torch.Tensor, int]:
    """Decode an H3 audio latent `[B, C, S, T]` via overlap-discard halo chunking.

    Returns `(waveform [C_out, T * hop], sample_rate)` on CPU as float32.
    - `normalize="raw"` preserves BigVGAN's native `[-1, 1]` gain (zero clip-to-clip loudness drift).
    - `normalize="std5"` applies ComfyUI `VAEDecodeAudio`'s `max(1.0, std * 5.0)` scaling once.
    - Optional opt-in `root_audio_latent` + `stabilize_strength > 0` runs 40 Hz BigVGAN multi-hop
      drift/hiss stabilization before decoding (default `0.0` = disabled, 100% existing behavior).
    - Optional opt-in `room_tone_profile` fills same-scene cut drop-outs and matches background
      room-tone color when `room_tone_join != "new_scene"` (default `None` = disabled).
    """
    if audio_vae is None or not hasattr(audio_vae, "decode"):
        raise ValueError("H3 Audio Halo: audio_vae with decode() is required.")
    if not isinstance(audio_latent, torch.Tensor) or audio_latent.ndim != 4 or audio_latent.shape[0] < 1 or audio_latent.shape[-1] < 1:
        raise ValueError(f"H3 Audio Halo: expected 4D audio latent [B, C, S, T], got {getattr(audio_latent, 'shape', None)}")
    if isinstance(core_ticks, bool) or not isinstance(core_ticks, int) or core_ticks < 1:
        raise ValueError(f"H3 Audio Halo: core_ticks must be an integer >= 1, got {core_ticks!r}")
    if isinstance(halo_ticks, bool) or not isinstance(halo_ticks, int) or halo_ticks < 0:
        raise ValueError(f"H3 Audio Halo: halo_ticks must be an integer >= 0, got {halo_ticks!r}")
    if normalize not in AUDIO_NORMALIZE_MODES:
        raise ValueError(f"H3 Audio Halo: normalize must be one of {AUDIO_NORMALIZE_MODES}, got {normalize!r}")

    sr = _resolve_sample_rate(audio_vae)
    hop = _resolve_hop(audio_vae, sr)

    core = audio_latent[:1]
    if root_audio_latent is not None and float(stabilize_strength) > 0.0:
        from . import audio_continuity

        core = audio_continuity.stabilize_audio_latent_continuity(
            core,
            root_audio_latent,
            ctx_ticks=int(stabilize_ctx_ticks),
            end_ticks=int(stabilize_end_ticks),
            strength=float(stabilize_strength),
        )
    total_core = int(core.shape[-1])
    parts: list[torch.Tensor] = []
    pre_ticks = 0
    if prepend_latent is not None and halo_ticks > 0 and isinstance(prepend_latent, torch.Tensor) and prepend_latent.shape[-1] > 0:
        if prepend_latent.ndim == 4 and prepend_latent.shape[1:3] == core.shape[1:3]:
            pre_ticks = min(halo_ticks, int(prepend_latent.shape[-1]))
            parts.append(prepend_latent[:1, ..., -pre_ticks:].to(device=core.device, dtype=core.dtype))
    parts.append(core)
    if append_latent is not None and halo_ticks > 0 and isinstance(append_latent, torch.Tensor) and append_latent.shape[-1] > 0:
        if append_latent.ndim == 4 and append_latent.shape[1:3] == core.shape[1:3]:
            app_ticks = min(halo_ticks, int(append_latent.shape[-1]))
            parts.append(append_latent[:1, ..., :app_ticks].to(device=core.device, dtype=core.dtype))

    full = torch.cat(parts, dim=-1) if len(parts) > 1 else core
    full_ticks = int(full.shape[-1])
    core_start = pre_ticks
    core_end = pre_ticks + total_core

    # Single-chunk fast path with no external halo: preserve exact decoded length directly.
    if pre_ticks == 0 and full_ticks == total_core and total_core <= core_ticks:
        if check_cancel is not None:
            check_cancel()
        with torch.no_grad():
            decoded = audio_vae.decode(core)
        out = _normalize_decoded_chunk(decoded, total_core * hop)
        if room_tone_profile is not None and str(room_tone_join).strip().lower() != "new_scene":
            from . import audio_continuity

            matched = audio_continuity.match_scene_room_tone(out, room_tone_profile, sr, join=room_tone_join)
            assert isinstance(matched, torch.Tensor)
            out = matched
        if normalize == "std5":
            out = apply_std5_normalization(out)
        return out, sr

    out: torch.Tensor | None = None
    with torch.no_grad():
        c0 = core_start
        while c0 < core_end:
            if check_cancel is not None:
                check_cancel()
            c1 = min(core_end, c0 + core_ticks)
            s0 = max(0, c0 - halo_ticks)
            s1 = min(full_ticks, c1 + halo_ticks)
            chunk_z = full[..., s0:s1]
            chunk_ticks = s1 - s0
            decoded = audio_vae.decode(chunk_z)
            wave = _normalize_decoded_chunk(decoded, chunk_ticks * hop)
            # Derive actual hop from the first decoded chunk if a custom VAE differs from metadata
            if chunk_ticks > 0 and wave.shape[-1] != chunk_ticks * hop and wave.shape[-1] % chunk_ticks == 0:
                hop = wave.shape[-1] // chunk_ticks
            if out is None:
                out = torch.zeros((wave.shape[0], total_core * hop), dtype=torch.float32)

            src_a = (c0 - s0) * hop
            src_b = (c1 - s0) * hop
            dst_a = (c0 - core_start) * hop
            dst_b = (c1 - core_start) * hop
            sliced = wave[:, src_a:src_b]
            copy_n = min(sliced.shape[-1], dst_b - dst_a)
            if copy_n > 0:
                out[:, dst_a:dst_a + copy_n].copy_(sliced[:, :copy_n])
            del chunk_z, decoded, wave, sliced
            c0 = c1

    assert out is not None
    if room_tone_profile is not None and str(room_tone_join).strip().lower() != "new_scene":
        from . import audio_continuity

        matched = audio_continuity.match_scene_room_tone(out, room_tone_profile, sr, join=room_tone_join)
        assert isinstance(matched, torch.Tensor)
        out = matched
    if normalize == "std5":
        out = apply_std5_normalization(out)
    return out, sr


def _sinc_resample(
    src: torch.Tensor,
    n_out: int,
    *,
    check_cancel: Callable[[], None] | None = None,
) -> torch.Tensor:
    """Chunked 24-tap Kaiser-windowed sinc resampling in O(1) RAM for `[C, L]` float32 CPU waveforms."""
    channels, n_in = int(src.shape[0]), int(src.shape[-1])
    half_w = _SINC_HALF_WIDTH
    ratio = (n_in - 1) / (n_out - 1)
    cutoff = min(1.0, 1.0 / ratio)
    offsets = torch.arange(-half_w + 1, half_w + 1, dtype=torch.long)  # [24]
    beta = torch.tensor(_SINC_KAISER_BETA, dtype=torch.float64)
    i0_beta = torch.i0(beta)
    out = torch.empty((channels, n_out), dtype=torch.float32)

    for b0 in range(0, n_out, _SINC_BLOCK_SAMPLES):
        if check_cancel is not None:
            check_cancel()
        b1 = min(n_out, b0 + _SINC_BLOCK_SAMPLES)
        pos = torch.arange(b0, b1, dtype=torch.float64) * ratio
        center = torch.floor(pos).to(torch.long)
        idx = center.unsqueeze(1) + offsets.unsqueeze(0)  # [B, 24]
        delta = pos.unsqueeze(1) - idx.to(torch.float64)
        u = delta * cutoff
        sinc = torch.where(u == 0.0, torch.ones_like(u), torch.sin(math.pi * u) / (math.pi * u))
        norm = (delta / half_w).clamp(-1.0, 1.0)
        in_win = delta.abs() < half_w
        win = torch.where(in_win, torch.i0(beta * torch.sqrt((1.0 - norm * norm).clamp_min(0.0))) / i0_beta, torch.zeros_like(delta))
        weights = (sinc * win * cutoff).to(torch.float32)
        weights = weights / weights.sum(dim=1, keepdim=True).clamp_min(1e-8)
        idx_clamped = idx.clamp(0, n_in - 1)
        gathered = src[:, idx_clamped]  # [C, B, 24]
        out[:, b0:b1] = (gathered * weights.unsqueeze(0)).sum(dim=-1)

    return out


def _adapt_wave_channels(wave: torch.Tensor, channels: int) -> torch.Tensor:
    cur_ch = int(wave.shape[0])
    if cur_ch == channels:
        return wave
    if cur_ch == 1:
        return wave.expand(channels, -1).clone()
    if channels == 1:
        return wave.mean(dim=0, keepdim=True)
    return wave.repeat(math.ceil(channels / cur_ch), 1)[:channels].contiguous()


def crossbed_cut_audio_waveforms(
    waveforms: list[torch.Tensor],
    sample_rate: int,
    *,
    joins: list[str] | tuple[str, ...] | None = None,
    root_profile=None,
    crossfade_seconds: float = 0.035,
    preserve_length: bool = True,
    seed: int = 0,
) -> torch.Tensor:
    """Join `[C, L]` clip waveforms across cuts in O(N) time with scene-scoped room-tone cross-bedding.

    - Partitions clips at `join == "new_scene"` boundaries so each scene maintains an independent
      buffer and `RoomToneProfile` (later scenes never contaminate earlier scenes).
    - Within each multi-clip scene, runs `match_scene_room_tone` at most once per clip against the
      active scene profile, then calls `crossbed_same_scene_cut_audio(..., match_room_tone=False)`
      only on the local boundary slices around each cut.
    - Joins finalized scene buffers across `new_scene` boundaries with boundary-only micro-declick
      (preserving exact `sum(L_i)` sample counts when `preserve_length=True`).
    """
    if not waveforms:
        return torch.zeros((2, 0), dtype=torch.float32)
    if len(waveforms) == 1:
        w0 = waveforms[0].detach().float().cpu()
        return w0.unsqueeze(0) if w0.ndim == 1 else w0.clone()

    from . import audio_continuity

    sr = int(sample_rate)
    if sr <= 0:
        raise ValueError(f"H3 Audio Halo: sample_rate must be > 0, got {sample_rate!r}")

    norm_waves: list[torch.Tensor] = []
    target_channels: int | None = None
    for raw_w in waveforms:
        w = raw_w.detach().float().cpu()
        if w.ndim == 1:
            w = w.unsqueeze(0)
        if target_channels is None:
            target_channels = int(w.shape[0])
        else:
            w = _adapt_wave_channels(w, target_channels)
        norm_waves.append(w.clone())

    # Partition clips into independent scenes at every `join == "new_scene"` boundary (idx >= 1).
    scenes: list[list[tuple[int, torch.Tensor, str]]] = []
    for idx, w in enumerate(norm_waves):
        join_mode = joins[idx] if (joins is not None and idx < len(joins)) else "cut"
        is_new_scene = idx > 0 and str(join_mode).strip().lower() == "new_scene"
        if not scenes or is_new_scene:
            scenes.append([(idx, w, str(join_mode))])
        else:
            scenes[-1].append((idx, w, str(join_mode)))

    target_fade = max(0, round(float(crossfade_seconds) * sr))
    min_margin = max(2 * target_fade, 2 * max(2, round(0.005 * sr)), 64)

    def _join_boundary(
        prev_buf: torch.Tensor,
        next_buf: torch.Tensor,
        *,
        profile,
        join_mode: str,
        seam_seed: int,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        n_prev = int(prev_buf.shape[-1])
        n_next = int(next_buf.shape[-1])
        if n_prev == 0 or n_next == 0:
            return prev_buf, next_buf
        tail_n = min(n_prev, min_margin)
        head_n = min(n_next, min_margin)
        seam = audio_continuity.crossbed_same_scene_cut_audio(
            prev_buf[:, n_prev - tail_n :],
            next_buf[:, :head_n],
            sr,
            root_profile=profile,
            join=join_mode,
            crossfade_seconds=float(crossfade_seconds),
            preserve_length=bool(preserve_length),
            match_room_tone=False,
            seed=seam_seed,
        )
        assert isinstance(seam, torch.Tensor)
        if preserve_length:
            prev_buf[:, n_prev - tail_n :] = seam[:, :tail_n]
            next_buf[:, :head_n] = seam[:, tail_n:]
            return prev_buf, next_buf
        # Overlap mode (`preserve_length=False`): `seam` has length `tail_n + head_n - eff_fade >= tail_n`.
        prev_buf[:, n_prev - tail_n :] = seam[:, :tail_n]
        next_rem = torch.cat([seam[:, tail_n:], next_buf[:, head_n:]], dim=-1)
        return prev_buf, next_rem

    scene_buffers: list[torch.Tensor] = []
    for scene_idx, items in enumerate(scenes):
        if len(items) == 1:
            scene_buffers.append(items[0][1])
            continue

        # Resolve the active scene's RoomToneProfile once from its first non-empty clip
        # (or the caller-supplied `root_profile` for the initial scene).
        if scene_idx == 0 and root_profile is not None:
            if isinstance(root_profile, audio_continuity.RoomToneProfile):
                scene_profile = root_profile
            else:
                scene_profile = audio_continuity.extract_room_tone_profile(root_profile, sr)
        else:
            root_clip = next((w for _, w, _ in items if int(w.shape[-1]) > 0), items[0][1])
            scene_profile = audio_continuity.extract_room_tone_profile(root_clip, sr)

        has_room_tone = float(scene_profile.rms.max()) > 1e-8
        matched_clips: list[torch.Tensor] = []
        for orig_idx, clip_w, clip_join in items:
            if has_room_tone and int(clip_w.shape[-1]) >= 16:
                match_join = "cut" if str(clip_join).strip().lower() == "new_scene" else clip_join
                matched = audio_continuity.match_scene_room_tone(
                    clip_w,
                    scene_profile,
                    sr,
                    join=match_join,
                    seed=int(seed) + orig_idx * 97 + 101,
                )
                assert isinstance(matched, torch.Tensor)
                matched_clips.append(matched)
            else:
                matched_clips.append(clip_w)

        for k in range(1, len(matched_clips)):
            orig_idx, _, clip_join = items[k]
            prev_out, next_out = _join_boundary(
                matched_clips[k - 1],
                matched_clips[k],
                profile=scene_profile,
                join_mode=clip_join,
                seam_seed=int(seed) + orig_idx * 97,
            )
            matched_clips[k - 1] = prev_out
            matched_clips[k] = next_out

        scene_buffers.append(torch.cat(matched_clips, dim=-1))

    # Join finalized scene buffers across `new_scene` boundaries (boundary-only micro-declick, zero cross-scene bleed).
    for s_idx in range(1, len(scene_buffers)):
        orig_idx = scenes[s_idx][0][0]
        prev_s, next_s = _join_boundary(
            scene_buffers[s_idx - 1],
            scene_buffers[s_idx],
            profile=None,
            join_mode="new_scene",
            seam_seed=int(seed) + orig_idx * 97,
        )
        scene_buffers[s_idx - 1] = prev_s
        scene_buffers[s_idx] = next_s

    return scene_buffers[0] if len(scene_buffers) == 1 else torch.cat(scene_buffers, dim=-1)


def fit_audio_samples(
    waveform: torch.Tensor,
    target_samples: int,
    sample_rate: int,
    *,
    tolerance_samples: int = 800,
    check_cancel: Callable[[], None] | None = None,
) -> torch.Tensor:
    """Match `[C, L]` waveform to `target_samples` with exact trim inside tolerance and chunked sinc rate-matching."""
    if check_cancel is not None:
        check_cancel()
    src = waveform.detach().float().cpu()
    if src.ndim == 1:
        src = src.unsqueeze(0)
    channels, n_in = int(src.shape[0]), int(src.shape[-1])
    n_out = max(0, int(target_samples))
    if n_out == 0:
        return torch.zeros((channels, 0), dtype=torch.float32)
    if n_in == 0:
        return torch.zeros((channels, n_out), dtype=torch.float32)
    if n_in == n_out:
        return src.clone()

    tol = max(0, int(tolerance_samples))
    if n_in > n_out:
        if n_in - n_out <= tol or n_out == 1:
            return src[:, :n_out].clone()
    elif n_in <= 1 or (n_out - n_in) > n_in * _MAX_DEFICIT_STRETCH:
        out = torch.zeros((channels, n_out), dtype=torch.float32)
        out[:, :n_in].copy_(src)
        media._taper_tail(out, n_in, max(1, int(sample_rate)))
        return out

    # Chunked 24-tap Kaiser-windowed sinc resampling in O(1) RAM to eliminate multi-clip A/V clock drift and deficit gaps.
    return _sinc_resample(src, n_out, check_cancel=check_cancel)
