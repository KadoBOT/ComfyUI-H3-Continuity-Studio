"""CPU audio time-stretching and reversal using PyAV's libavfilter (`atempo`, `areverse`, `asetrate`/`aresample`).

Kept free of ComfyUI/PyTorch imports at module load time so it can be unit-tested standalone with PyAV.
"""

from __future__ import annotations

import math
from array import array
from collections.abc import Sequence
from fractions import Fraction

import av

MIN_SPEED = 0.25
MAX_SPEED = 4.0
_ATEMPO_MIN = 0.5
_ATEMPO_MAX = 2.0
_CHUNK_SAMPLES = 4096


def atempo_chain(speed: float) -> list[float]:
    """Decompose `speed` in [0.25, 4.0] into a chain of FFmpeg `atempo` factors in [0.5, 2.0]."""
    if isinstance(speed, bool):
        raise TypeError(f"speed ({speed!r}) must be a finite number between {MIN_SPEED} and {MAX_SPEED}")
    rate = float(speed)
    if not math.isfinite(rate) or rate < MIN_SPEED or rate > MAX_SPEED:
        raise ValueError(f"speed ({speed!r}) must be between {MIN_SPEED} and {MAX_SPEED}")
    if abs(rate - 1.0) <= 1e-6:
        return []
    factors: list[float] = []
    rem = rate
    while rem < _ATEMPO_MIN - 1e-9:
        factors.append(_ATEMPO_MIN)
        rem /= _ATEMPO_MIN
    while rem > _ATEMPO_MAX + 1e-9:
        factors.append(_ATEMPO_MAX)
        rem /= _ATEMPO_MAX
    if abs(rem - 1.0) > 1e-6:
        factors.append(round(rem, 6))
    return factors


def _layout_for_channels(channels: int) -> str:
    if channels == 1:
        return "mono"
    if channels == 2:
        return "stereo"
    return f"{channels}c"


def _fit_channel_bytes(channel_bytes: list[bytes], target_samples: int) -> list[bytes]:
    want_bytes = max(0, int(target_samples)) * 4
    out: list[bytes] = []
    for raw in channel_bytes:
        if len(raw) > want_bytes:
            out.append(raw[:want_bytes])
        elif len(raw) < want_bytes:
            out.append(raw + b"\x00" * (want_bytes - len(raw)))
        else:
            out.append(raw)
    return out


def retime_pcm_planes(
    planes: Sequence[bytes],
    sample_rate: int,
    *,
    speed: float = 1.0,
    reverse: bool = False,
    pitch_preserve: bool = True,
    target_samples: int | None = None,
) -> list[bytes]:
    """Retime planar float32 PCM byte buffers (`[ch0_bytes, ch1_bytes, ...]`) via PyAV libavfilter.

    When `pitch_preserve=True`, chains FFmpeg `atempo` filters (preserving pitch) with optional `areverse`.
    When `pitch_preserve=False`, uses `asetrate` + `aresample` (varispeed) with optional `areverse`.
    If `target_samples` is provided, trims or zero-pads each output channel to exactly `target_samples`.
    """
    channels = len(planes)
    if channels == 0:
        return []
    sr = int(sample_rate)
    if isinstance(sample_rate, bool) or sr <= 0:
        raise ValueError(f"sample_rate ({sample_rate!r}) must be positive")
    if isinstance(speed, bool):
        raise TypeError(f"speed ({speed!r}) must be a finite number between {MIN_SPEED} and {MAX_SPEED}")
    rate = float(speed)
    if not math.isfinite(rate) or rate < MIN_SPEED or rate > MAX_SPEED:
        raise ValueError(f"speed ({speed!r}) must be between {MIN_SPEED} and {MAX_SPEED}")
    plane_len = len(planes[0])
    if plane_len % 4 != 0:
        raise ValueError(f"PCM plane byte length ({plane_len}) must be a multiple of 4 (float32)")
    for ch_idx, p in enumerate(planes[1:], start=1):
        if len(p) != plane_len:
            raise ValueError(f"PCM plane {ch_idx} byte length ({len(p)}) does not match plane 0 ({plane_len})")
    total_samples = plane_len // 4
    if total_samples == 0:
        want = 0 if target_samples is None else max(0, int(target_samples))
        return [b"\x00" * (want * 4) for _ in range(channels)]
    if abs(rate - 1.0) <= 1e-6 and not reverse:
        out = [bytes(p) for p in planes]
        return _fit_channel_bytes(out, target_samples) if target_samples is not None else out

    layout = _layout_for_channels(channels)
    graph = av.filter.Graph()
    abuf = graph.add_abuffer(
        sample_rate=sr,
        format="fltp",
        layout=layout,
        time_base=Fraction(1, sr),
    )
    node = abuf

    if abs(rate - 1.0) > 1e-6:
        if pitch_preserve:
            for factor in atempo_chain(rate):
                nxt = graph.add("atempo", f"{factor:.6f}")
                node.link_to(nxt)
                node = nxt
        else:
            scaled_sr = max(1, round(sr * rate))
            asetrate = graph.add("asetrate", f"r={scaled_sr}")
            aresample = graph.add("aresample", str(sr))
            node.link_to(asetrate)
            asetrate.link_to(aresample)
            node = aresample

    if reverse:
        arev = graph.add("areverse")
        node.link_to(arev)
        node = arev

    aformat = graph.add("aformat", f"sample_fmts=fltp:sample_rates={sr}:channel_layouts={layout}")
    node.link_to(aformat)
    sink = graph.add("abuffersink")
    aformat.link_to(sink)
    graph.configure()

    out_chunks: list[list[bytes]] = [[] for _ in range(channels)]

    def _drain() -> None:
        while True:
            try:
                out_frame = sink.pull()
            except (av.BlockingIOError, av.EOFError):
                break
            n_bytes = out_frame.samples * 4
            for ch in range(channels):
                out_chunks[ch].append(bytes(out_frame.planes[ch])[:n_bytes])

    pts = 0
    for offset in range(0, total_samples, _CHUNK_SAMPLES):
        chunk_n = min(_CHUNK_SAMPLES, total_samples - offset)
        frame = av.AudioFrame(format="fltp", layout=layout, samples=chunk_n)
        frame.sample_rate = sr
        frame.time_base = Fraction(1, sr)
        frame.pts = pts
        b0 = offset * 4
        b1 = (offset + chunk_n) * 4
        for ch in range(channels):
            frame.planes[ch].update(planes[ch][b0:b1])
        abuf.push(frame)
        pts += chunk_n
        _drain()

    abuf.push(None)
    _drain()

    merged = [b"".join(chunks) for chunks in out_chunks]
    if target_samples is not None:
        merged = _fit_channel_bytes(merged, target_samples)
    return merged


def retime_float_channels(
    channels: Sequence[Sequence[float]],
    sample_rate: int,
    *,
    speed: float = 1.0,
    reverse: bool = False,
    pitch_preserve: bool = True,
    target_samples: int | None = None,
) -> list[list[float]]:
    """Convenience wrapper over `retime_pcm_planes` accepting and returning Python float lists."""
    planes = [array("f", ch).tobytes() for ch in channels]
    out_planes = retime_pcm_planes(
        planes,
        sample_rate,
        speed=speed,
        reverse=reverse,
        pitch_preserve=pitch_preserve,
        target_samples=target_samples,
    )
    result: list[list[float]] = []
    for raw in out_planes:
        buf = array("f")
        buf.frombytes(raw)
        result.append(buf.tolist())
    return result


def retime_waveform(
    waveform,
    sample_rate: int,
    *,
    speed: float = 1.0,
    reverse: bool = False,
    pitch_preserve: bool = True,
    target_samples: int | None = None,
):
    """Retime a PyTorch `[C, S]` float32 waveform tensor using PyAV libavfilter."""
    import numpy as np
    import torch

    wave = waveform.detach().float().cpu().contiguous()
    if wave.ndim != 2:
        raise ValueError(f"Expected 2D [C, S] waveform, got shape {tuple(wave.shape)}")
    channels = wave.shape[0]
    planes = [wave[ch].numpy().astype(np.float32, copy=False).tobytes() for ch in range(channels)]
    out_planes = retime_pcm_planes(
        planes,
        sample_rate,
        speed=speed,
        reverse=reverse,
        pitch_preserve=pitch_preserve,
        target_samples=target_samples,
    )
    if not out_planes:
        return wave
    out_arrays = [np.frombuffer(raw, dtype=np.float32).copy() for raw in out_planes]
    return torch.from_numpy(np.stack(out_arrays, axis=0))
