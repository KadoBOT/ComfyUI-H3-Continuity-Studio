"""Audio stem separation, BPM/beat analysis, disk caching (`mv_cache/stems/`), and Stereo-Stem packing for H3 AudioLock."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path

import torch

from .tiers import has_module


def _to_bct(audio: dict) -> tuple[torch.Tensor, int]:
    """Normalize ComfyUI AUDIO dict to float32 [1, C, N] CPU tensor and integer sample_rate."""
    if not isinstance(audio, dict) or "waveform" not in audio or "sample_rate" not in audio:
        raise ValueError("H3MV Audio: expected a ComfyUI AUDIO dict with 'waveform' and 'sample_rate'")
    wave = audio["waveform"]
    if wave.ndim == 1:
        wave = wave.unsqueeze(0).unsqueeze(0)
    elif wave.ndim == 2:
        wave = wave.unsqueeze(0)
    wave = wave[:1].detach().float().contiguous().cpu()
    rate = int(audio["sample_rate"])
    if rate <= 0:
        raise ValueError("H3MV Audio: sample_rate must be positive")
    return wave, rate


def _ensure_stereo(wave: torch.Tensor) -> torch.Tensor:
    if wave.shape[1] == 1:
        return wave.repeat(1, 2, 1)
    return wave[:, :2, :]


def _audio_digest(wave: torch.Tensor, rate: int, backend: str) -> str:
    h = hashlib.sha256(f"{rate}:{tuple(wave.shape)}:{backend}".encode("utf-8"))
    h.update(wave.numpy().tobytes())
    return h.hexdigest()


def _safe_sequence_name(name: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "default").strip()).strip("._")
    return clean or "default"


def default_cache_dir(sequence_name: str = "default") -> Path | None:
    try:
        import folder_paths
        root = Path(folder_paths.get_output_directory())
    except Exception:
        return None
    return root / "h3_sequences" / _safe_sequence_name(sequence_name) / "mv_cache" / "stems"


def estimate_bpm_and_beats(wave: torch.Tensor, rate: int) -> tuple[float, list[float]]:
    """Lightweight onset-autocorrelation tempo & beat estimator (pure PyTorch, optionally librosa)."""
    mono = wave[0].mean(dim=0)
    duration = float(mono.shape[-1]) / rate
    if mono.numel() < max(16, rate // 4):
        return 120.0, [0.0]

    # Try librosa if available for Tier-1 accuracy; fall back cleanly to built-in PyTorch estimator.
    if has_module("librosa"):
        try:
            import librosa
            tempo, beat_frames = librosa.beat.beat_track(y=mono.numpy(), sr=rate)
            bpm = float(tempo[0] if hasattr(tempo, "__len__") else tempo)
            if math.isfinite(bpm) and 40.0 <= bpm <= 240.0:
                times = [round(float(t), 4) for t in librosa.frames_to_time(beat_frames, sr=rate)]
                return round(bpm, 2), times or [0.0]
        except Exception:
            pass

    hop = max(1, int(round(rate / 100.0)))
    n_frames = mono.shape[-1] // hop
    if n_frames < 8:
        return 120.0, [0.0]
    trimmed = mono[: n_frames * hop].reshape(n_frames, hop)
    energy = (trimmed * trimmed).mean(dim=1)
    log_e = torch.log1p(1000.0 * energy)
    flux = torch.clamp(log_e[1:] - log_e[:-1], min=0.0)
    if float(flux.max().item()) <= 1e-8:
        period_s = 0.5
        return 120.0, [round(i * period_s, 4) for i in range(int(duration / period_s) + 1)]

    # Autocorrelation over [60..200 BPM] -> lags [30..100] at 100 Hz onset rate.
    onset_rate = rate / hop
    lo = max(1, int(round(onset_rate * 60.0 / 200.0)))
    hi = min(flux.numel() - 1, int(round(onset_rate * 60.0 / 60.0)))
    best_lag = max(lo, int(round(onset_rate * 0.5)))
    best_score = -1.0
    for lag in range(lo, hi + 1):
        corr = float((flux[lag:] * flux[:-lag]).mean().item())
        # Mild Gaussian prior centered around 120 BPM (lag = 0.5s)
        prior = math.exp(-0.5 * (math.log2(lag / (onset_rate * 0.5)) / 0.9) ** 2)
        score = corr * prior
        if score > best_score:
            best_score = score
            best_lag = lag
    bpm = round(60.0 * onset_rate / best_lag, 2)
    step = 60.0 / bpm
    beats = []
    t = 0.0
    while t <= duration + 1e-6:
        beats.append(round(t, 4))
        t += step
    return bpm, beats


def _separate_spectral(wave: torch.Tensor, rate: int) -> dict[str, torch.Tensor]:
    """Zero-weight deterministic PyTorch spectral + mid/side 4-stem separator (always available offline)."""
    stereo = _ensure_stereo(wave)
    n = stereo.shape[-1]
    spec = torch.fft.rfft(stereo, dim=-1)
    freqs = torch.fft.rfftfreq(n, d=1.0 / rate)

    mid = 0.5 * (spec[:, 0:1, :] + spec[:, 1:2, :])
    side = 0.5 * (spec[:, 0:1, :] - spec[:, 1:2, :])

    # Smooth frequency masks
    bass_mask = torch.sigmoid((150.0 - freqs) / 25.0).view(1, 1, -1)
    vocal_band = (torch.sigmoid((freqs - 240.0) / 40.0) * torch.sigmoid((3800.0 - freqs) / 300.0)).view(1, 1, -1)
    high_mask = torch.sigmoid((freqs - 3800.0) / 400.0).view(1, 1, -1)

    bass_spec = spec * bass_mask
    # Vocals live primarily in the center (mid) channel in 240-3800 Hz
    vocal_mono_spec = mid * vocal_band
    vocals_spec = vocal_mono_spec.repeat(1, 2, 1)

    # Residual minus bass & vocals split into transient/percussive drums vs harmonic other
    rem_spec = spec - bass_spec - vocals_spec
    drums_spec = rem_spec * (0.35 + 0.65 * high_mask) + torch.cat([side, -side], dim=1) * (0.15 * high_mask)
    other_spec = spec - bass_spec - vocals_spec - drums_spec

    def inv(s):
        return torch.fft.irfft(s, n=n, dim=-1).clamp(-1.0, 1.0)

    return {
        "vocals": inv(vocals_spec),
        "drums": inv(drums_spec),
        "bass": inv(bass_spec),
        "other": inv(other_spec),
    }


def _separate_demucs(wave: torch.Tensor, rate: int) -> dict[str, torch.Tensor]:
    """Tier-1 Demucs 4-stem separation (lazy-imported only when installed and requested)."""
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    model = get_model("htdemucs")
    model.eval()
    stereo = _ensure_stereo(wave)
    with torch.no_grad():
        estimates = apply_model(model, stereo, split=True, progress=False)[0]
    by_name = {name: estimates[idx : idx + 1].detach().float().cpu() for idx, name in enumerate(model.sources)}
    return {k: by_name[k] for k in ("vocals", "drums", "bass", "other")}


def separate_stems(
    audio: dict,
    *,
    backend: str = "auto",
    cache_dir: str | os.PathLike | None = None,
) -> dict:
    """Separate audio into vocals, drums, bass, other + BPM/beat analysis, with disk caching under `mv_cache/stems/`."""
    wave, rate = _to_bct(audio)
    resolved = backend
    if backend == "auto":
        resolved = "demucs" if has_module("demucs") else "spectral"
    elif backend == "demucs" and not has_module("demucs"):
        raise RuntimeError("H3MV AudioStemAnalyzer: backend='demucs' requires installing optional Tier-1 dependency `demucs`")
    elif backend not in ("spectral", "demucs"):
        raise ValueError(f"H3MV AudioStemAnalyzer: unsupported backend {backend!r}")

    digest = _audio_digest(wave, rate, resolved)
    cache_file = Path(cache_dir) / f"{digest}.pt" if cache_dir else None
    if cache_file is not None and cache_file.is_file():
        cached = torch.load(cache_file, map_location="cpu", weights_only=True)
        return {
            "vocals": {"waveform": cached["vocals"], "sample_rate": int(cached["sample_rate"])},
            "drums": {"waveform": cached["drums"], "sample_rate": int(cached["sample_rate"])},
            "bass": {"waveform": cached["bass"], "sample_rate": int(cached["sample_rate"])},
            "other": {"waveform": cached["other"], "sample_rate": int(cached["sample_rate"])},
            "bpm": float(cached["bpm"]),
            "beats": list(cached["beats"]),
            "backend": resolved,
            "cached": True,
            "digest": digest,
        }

    stems = _separate_demucs(wave, rate) if resolved == "demucs" else _separate_spectral(wave, rate)
    bpm, beats = estimate_bpm_and_beats(wave, rate)

    if cache_file is not None:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(".pt.tmp")
        torch.save({
            "vocals": stems["vocals"],
            "drums": stems["drums"],
            "bass": stems["bass"],
            "other": stems["other"],
            "sample_rate": rate,
            "bpm": bpm,
            "beats": beats,
        }, tmp)
        os.replace(tmp, cache_file)

    return {
        "vocals": {"waveform": stems["vocals"], "sample_rate": rate},
        "drums": {"waveform": stems["drums"], "sample_rate": rate},
        "bass": {"waveform": stems["bass"], "sample_rate": rate},
        "other": {"waveform": stems["other"], "sample_rate": rate},
        "bpm": bpm,
        "beats": beats,
        "backend": resolved,
        "cached": False,
        "digest": digest,
    }


def _mono(audio: dict) -> tuple[torch.Tensor, int]:
    wave, rate = _to_bct(audio)
    return wave[0].mean(dim=0), rate


def pack_stereo_stems(
    vocals: dict,
    drums: dict,
    bass: dict,
    other: dict,
    *,
    vocal_gate_db: float = -38.0,
    vocal_agc: bool = True,
    drums_weight: float = 0.7,
    bass_weight: float = 0.7,
    other_weight: float = 0.3,
    dither_amp: float = 1e-4,
) -> tuple[dict, dict]:
    """Pack CH-L = gated/AGC vocals and CH-R = weighted rhythm (`0.7*(drums+bass)+0.3*other` + dither)
    for H3C_Timeline `pin_target_audio=True` (Stereo-Stem AudioLock contract)."""
    v_mono, rate = _mono(vocals)
    d_mono, d_rate = _mono(drums)
    b_mono, b_rate = _mono(bass)
    o_mono, o_rate = _mono(other)
    if len({rate, d_rate, b_rate, o_rate}) != 1:
        raise ValueError("H3MV StereoStemPacker: all four stem inputs must share the same sample_rate")

    n = min(v_mono.numel(), d_mono.numel(), b_mono.numel(), o_mono.numel())
    v_mono, d_mono, b_mono, o_mono = v_mono[:n], d_mono[:n], b_mono[:n], o_mono[:n]

    # CH-L: RMS noise gate on short 25 ms windows + optional soft AGC so vocal pauses stay dead silent.
    win = max(1, int(round(rate * 0.025)))
    pad = (win - (n % win)) % win
    v_padded = torch.nn.functional.pad(v_mono, (0, pad))
    rms = v_padded.reshape(-1, win).pow(2).mean(dim=1).sqrt()
    threshold = 10.0 ** (float(vocal_gate_db) / 20.0)
    gate_frames = (rms >= threshold).float()
    gate = gate_frames.repeat_interleave(win)[:n]
    ch_l = v_mono * gate
    if vocal_agc:
        peak_l = float(ch_l.abs().max().item())
        if peak_l > 1e-6:
            ch_l = (ch_l * min(4.0, 0.9 / peak_l)).clamp(-1.0, 1.0)

    # CH-R: weighted rhythm + subtle deterministic dither so quiet passages stay numerically well-conditioned.
    ch_r = float(drums_weight) * d_mono + float(bass_weight) * b_mono + float(other_weight) * o_mono
    peak_r = float(ch_r.abs().max().item())
    if peak_r > 1e-6:
        ch_r = (ch_r * (0.9 / peak_r)).clamp(-1.0, 1.0)
    if dither_amp > 0:
        gen = torch.Generator().manual_seed(2026)
        dither = (torch.rand(n, generator=gen) * 2.0 - 1.0) * float(dither_amp)
        ch_r = (ch_r + dither).clamp(-1.0, 1.0)

    packed = torch.stack([ch_l, ch_r], dim=0).unsqueeze(0).contiguous()
    stats = {
        "sample_rate": rate,
        "samples": n,
        "duration_seconds": round(n / rate, 4),
        "vocal_active_ratio": round(float(gate.mean().item()), 4),
        "ch_l_peak": round(float(ch_l.abs().max().item()), 4),
        "ch_r_peak": round(float(ch_r.abs().max().item()), 4),
    }
    return {"waveform": packed, "sample_rate": rate}, stats
