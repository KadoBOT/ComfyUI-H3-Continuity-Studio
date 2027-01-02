"""Unified read-only temporal stability evaluator, plugin registry, and arm comparison reporter.

Evaluates a saved H3 sequence folder (`manifest.json`) using all 10 diagnostic functions from
`h3_continuity.check_frames` and all 5 seam diagnostic functions from `h3_continuity.seam_checks`,
plus raw CIELAB (`L*`, `a*`, `b*`), `ΔE76`, mean HSV saturation, shadow crush (`crush16`),
per-segment linear drift slopes, and optional perceptual/identity metric plugins.

Strictly read-only: never modifies `manifest.json` or any saved media artifacts.
"""

from __future__ import annotations

import json
import math
import os
import threading
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import check_frames, media, timing
from .benchmark_gates import (
    _CLI_GATE_FLAGS,
    _finite_float,
    _parse_kv_gates,
    add_gate_arguments,
    parse_gate_arguments,
    sanitize_gate_limits,
)

try:
    from . import seam_checks
except ImportError:  # pragma: no cover - e.g., torch absent in minimal env
    seam_checks = None

try:
    from . import store
except ImportError:  # pragma: no cover - e.g., safetensors/torch absent in minimal env
    store = None

DEFAULT_EVERY = 8
SHADOW_CRUSH_THRESHOLD = 16.0
DEFAULT_THRESHOLDS: dict[str, float] = {}


# ---------------------------------------------------------------------------
# Color, saturation, shadow crush, and drift slope primitives
# ---------------------------------------------------------------------------

def delta_e76(lab: np.ndarray | list[float], anchor_lab: np.ndarray | list[float]) -> float:
    """CIE76 Euclidean color difference (ΔE76) between two CIELAB (L*, a*, b*) vectors."""
    a = np.asarray(lab, dtype=np.float64)
    b = np.asarray(anchor_lab, dtype=np.float64)
    return float(np.linalg.norm(a - b))


def saturation_score(frame: np.ndarray) -> float:
    """Mean HSV saturation `(max(R,G,B) - min(R,G,B)) / max(R,G,B)` in [0, 1] for an RGB frame."""
    rgb = np.asarray(frame, dtype=np.float64)[..., :3]
    if rgb.size == 0:
        return 0.0
    if rgb.max() > 1.0 + 1e-6:
        rgb = rgb / 255.0
    cmax = rgb.max(axis=-1)
    cmin = rgb.min(axis=-1)
    delta = cmax - cmin
    sat = np.divide(delta, cmax, out=np.zeros_like(delta), where=cmax > 1e-12)
    return float(sat.mean())


def saturation_mean(frames: list[np.ndarray]) -> float:
    """Mean HSV saturation across `frames`."""
    return float(np.mean([saturation_score(frame) for frame in frames])) if frames else 0.0


def shadow_crush_score(frame: np.ndarray, threshold: float = SHADOW_CRUSH_THRESHOLD) -> float:
    """Fraction of pixels whose Rec.709 luma (0..255 scale) is <= `threshold` (default 16 -> `crush16`)."""
    arr = np.asarray(frame, dtype=np.float64)[..., :3]
    if arr.size == 0:
        return 0.0
    if arr.max() <= 1.0 + 1e-6 and np.issubdtype(np.asarray(frame).dtype, np.floating):
        arr = arr * 255.0
    luma = arr @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float64)
    return float(np.mean(luma <= float(threshold)))


def shadow_crush_mean(frames: list[np.ndarray], threshold: float = SHADOW_CRUSH_THRESHOLD) -> float:
    """Mean shadow-crush fraction (`crush16`) across `frames`."""
    return float(np.mean([shadow_crush_score(frame, threshold) for frame in frames])) if frames else 0.0


def linear_slope(values: list[float | None]) -> float | None:
    """Ordinary least-squares slope per segment index (0, 1, 2, ...), or None if fewer than 2 finite points."""
    xs, ys = [], []
    for idx, val in enumerate(values):
        if val is not None and math.isfinite(float(val)):
            xs.append(float(idx))
            ys.append(float(val))
    if len(xs) < 2:
        return None
    x_arr = np.asarray(xs, dtype=np.float64)
    y_arr = np.asarray(ys, dtype=np.float64)
    x_centered = x_arr - x_arr.mean()
    denom = float(np.dot(x_centered, x_centered))
    if denom <= 0.0:
        return 0.0
    return float(np.dot(x_centered, y_arr - y_arr.mean()) / denom)


# ---------------------------------------------------------------------------
# Optional perceptual / identity metric plugin registry
# ---------------------------------------------------------------------------

_PLUGIN_REGISTRY: dict[str, dict[str, Any]] = {}
_PLUGIN_MODEL_CACHE: dict[str, Any] = {}
_PLUGIN_MODEL_LOCK = threading.Lock()


def clear_plugin_model_cache() -> None:
    """Release lazily cached optional plugin model instances."""
    with _PLUGIN_MODEL_LOCK:
        _PLUGIN_MODEL_CACHE.clear()


def _get_lpips_model(lpips_module: Any) -> Any:
    key = "lpips:alex"
    with _PLUGIN_MODEL_LOCK:
        model = _PLUGIN_MODEL_CACHE.get(key)
        if model is None:
            model = lpips_module.LPIPS(net="alex")
            if hasattr(model, "eval"):
                model.eval()
            _PLUGIN_MODEL_CACHE[key] = model
        return model


def _get_face_analysis_app(face_analysis_cls: Any) -> Any:
    key = "insightface:buffalo_l"
    with _PLUGIN_MODEL_LOCK:
        app = _PLUGIN_MODEL_CACHE.get(key)
        if app is None:
            app = face_analysis_cls(name="buffalo_l", providers=["CPUExecutionProvider"])
            app.prepare(ctx_id=-1, det_size=(320, 320))
            _PLUGIN_MODEL_CACHE[key] = app
        return app


def register_metric(
    name: str,
    fn: Callable[[list[np.ndarray], list[np.ndarray], dict[str, Any]], dict[str, Any]],
    *,
    description: str = "",
    overwrite: bool = True,
    higher_is_better: bool | None = None,
) -> None:
    """Register an optional metric plugin callable under `name`.

    The callable receives `(anchor_frames, segment_frames, context)` and returns a dict
    (e.g. `{"score": float, ...}` or `{"status": "unavailable", "reason": ...}`).
    """
    key = str(name).strip()
    if not key:
        raise ValueError("Metric plugin name must be non-empty.")
    if not callable(fn):
        raise TypeError(f"Metric plugin {key!r} must be callable.")
    if not overwrite and key in _PLUGIN_REGISTRY:
        raise ValueError(f"Metric plugin {key!r} is already registered.")
    _PLUGIN_REGISTRY[key] = {
        "fn": fn,
        "description": str(description),
        "higher_is_better": higher_is_better,
    }


def unregister_metric(name: str) -> bool:
    """Remove a registered metric plugin by name. Returns True if it existed."""
    return _PLUGIN_REGISTRY.pop(str(name).strip(), None) is not None


def list_metrics() -> dict[str, str]:
    """Return `{name: description}` for all registered optional metric plugins."""
    return {name: meta["description"] for name, meta in _PLUGIN_REGISTRY.items()}


def _aligned_frame_pairs(
    anchor_frames: list[np.ndarray],
    segment_frames: list[np.ndarray],
) -> list[tuple[np.ndarray, np.ndarray]]:
    if not anchor_frames or not segment_frames:
        return []
    count = min(len(anchor_frames), len(segment_frames))
    return [(anchor_frames[i], segment_frames[i]) for i in range(count)]


def _plugin_ssim(
    anchor_frames: list[np.ndarray],
    segment_frames: list[np.ndarray],
    _context: dict[str, Any],
) -> dict[str, Any]:
    pairs = _aligned_frame_pairs(anchor_frames, segment_frames)
    if not pairs:
        return {"status": "unavailable", "score": None, "reason": "No frames available for SSIM."}
    try:
        from skimage.metrics import structural_similarity as skimage_ssim
    except ImportError:
        skimage_ssim = None
    if skimage_ssim is not None:
        scores = []
        for a, b in pairs:
            if a.shape != b.shape:
                return {"status": "unavailable", "score": None, "reason": "Frame geometry differs for SSIM."}
            win = min(7, a.shape[0], a.shape[1])
            if win % 2 == 0:
                win = max(1, win - 1)
            scores.append(float(skimage_ssim(a, b, channel_axis=-1, data_range=255, win_size=win)))
        return {"status": "ok", "score": round(float(np.mean(scores)), 6), "pairs": len(scores)}
    try:
        import torch
        from torchmetrics.functional.image import structural_similarity_index_measure as tm_ssim
    except ImportError:
        return {
            "status": "unavailable",
            "score": None,
            "reason": "Optional dependency 'scikit-image' or 'torchmetrics' is not installed.",
        }
    scores = []
    for a, b in pairs:
        if a.shape != b.shape:
            return {"status": "unavailable", "score": None, "reason": "Frame geometry differs for SSIM."}
        ta = torch.from_numpy(np.asarray(a, dtype=np.float32)).permute(2, 0, 1).unsqueeze(0) / 255.0
        tb = torch.from_numpy(np.asarray(b, dtype=np.float32)).permute(2, 0, 1).unsqueeze(0) / 255.0
        scores.append(float(tm_ssim(tb, ta, data_range=1.0).item()))
    return {"status": "ok", "score": round(float(np.mean(scores)), 6), "pairs": len(scores)}


def _plugin_lpips(
    anchor_frames: list[np.ndarray],
    segment_frames: list[np.ndarray],
    _context: dict[str, Any],
) -> dict[str, Any]:
    pairs = _aligned_frame_pairs(anchor_frames, segment_frames)
    if not pairs:
        return {"status": "unavailable", "score": None, "reason": "No frames available for LPIPS."}
    try:
        import lpips
        import torch
    except ImportError:
        return {
            "status": "unavailable",
            "score": None,
            "reason": "Optional dependency 'lpips' (with 'torch') is not installed.",
        }
    loss_fn = _get_lpips_model(lpips)
    scores = []
    with torch.no_grad():
        for a, b in pairs:
            if a.shape != b.shape:
                return {"status": "unavailable", "score": None, "reason": "Frame geometry differs for LPIPS."}
            ta = torch.from_numpy(np.asarray(a, dtype=np.float32)).permute(2, 0, 1).unsqueeze(0) / 127.5 - 1.0
            tb = torch.from_numpy(np.asarray(b, dtype=np.float32)).permute(2, 0, 1).unsqueeze(0) / 127.5 - 1.0
            scores.append(float(loss_fn(ta, tb).item()))
    return {"status": "ok", "score": round(float(np.mean(scores)), 6), "pairs": len(scores)}


def _plugin_face_similarity(
    anchor_frames: list[np.ndarray],
    segment_frames: list[np.ndarray],
    _context: dict[str, Any],
) -> dict[str, Any]:
    pairs = _aligned_frame_pairs(anchor_frames, segment_frames)
    if not pairs:
        return {"status": "unavailable", "score": None, "reason": "No frames available for face similarity."}
    try:
        import insightface  # noqa: F401
        from insightface.app import FaceAnalysis
    except ImportError:
        return {
            "status": "unavailable",
            "score": None,
            "reason": "Optional dependency 'insightface' is not installed.",
        }
    app = _get_face_analysis_app(FaceAnalysis)
    sims = []
    for a, b in pairs:
        faces_a = app.get(a[..., ::-1])
        faces_b = app.get(b[..., ::-1])
        if not faces_a or not faces_b:
            continue
        emb_a = np.asarray(faces_a[0].normed_embedding, dtype=np.float64)
        emb_b = np.asarray(faces_b[0].normed_embedding, dtype=np.float64)
        sims.append(float(np.dot(emb_a, emb_b)))
    if not sims:
        return {"status": "unavailable", "score": None, "reason": "No faces detected in compared frames."}
    return {"status": "ok", "score": round(float(np.mean(sims)), 6), "pairs": len(sims)}


def _register_builtin_plugins() -> None:
    register_metric("ssim", _plugin_ssim, description="Structural Similarity Index (requires scikit-image or torchmetrics)")
    register_metric("lpips", _plugin_lpips, description="Learned Perceptual Image Patch Similarity (requires lpips)")
    register_metric("face_similarity", _plugin_face_similarity, description="Cosine face identity similarity (requires insightface)")


_register_builtin_plugins()


def _resolve_plugins(
    plugins: list[str] | tuple[str, ...] | dict[str, Callable] | None,
) -> dict[str, Callable | None]:
    if not plugins:
        return {}
    if isinstance(plugins, dict):
        return {str(name): fn for name, fn in plugins.items()}
    names: list[str] = []
    for item in plugins:
        key = str(item).strip()
        if not key:
            continue
        if key.lower() == "all":
            names.extend(_PLUGIN_REGISTRY.keys())
        else:
            names.append(key)
    resolved: dict[str, Callable | None] = {}
    for name in dict.fromkeys(names):
        entry = _PLUGIN_REGISTRY.get(name)
        resolved[name] = entry["fn"] if entry else None
    return resolved


def _run_plugins(
    resolved: dict[str, Callable | None],
    anchor_frames: list[np.ndarray],
    segment_frames: list[np.ndarray],
    context: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for name, fn in resolved.items():
        if fn is None:
            results[name] = {"status": "unavailable", "score": None, "reason": f"Metric plugin {name!r} is not registered."}
            continue
        try:
            raw = fn(anchor_frames, segment_frames, context)
        except ImportError as exc:
            results[name] = {"status": "unavailable", "score": None, "reason": str(exc)}
            continue
        except Exception as exc:  # pragma: no cover - defensive plugin isolation
            results[name] = {"status": "error", "score": None, "reason": f"{type(exc).__name__}: {exc}"}
            continue
        if isinstance(raw, dict):
            normalized = dict(raw)
            normalized.setdefault("status", "ok")
            results[name] = normalized
        elif isinstance(raw, (int, float)):
            results[name] = {"status": "ok", "score": float(raw)}
        else:
            results[name] = {"status": "ok", "value": raw}
    return results


# ---------------------------------------------------------------------------
# Audio and latent seam evaluation (read-only, memory-bounded)
# ---------------------------------------------------------------------------

def _unavailable_audio_join(reason: str) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "reason": reason,
        "before_rms": None,
        "after_rms": None,
        "rms_step_db": None,
        "sample_jump": None,
        "before_samples": 0,
        "after_samples": 0,
    }


def _unavailable_overlap_lag(reason: str) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "reason": reason,
        "delay_samples": None,
        "delay_ms": None,
        "correlation": None,
        "windows": 0,
    }


def _unavailable_phase_drift(reason: str) -> dict[str, Any]:
    return {"status": "unavailable", "pairs": [], "reason": reason}


def _unavailable_latent_overlap(reason: str, carried_tokens: int = 0) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "carried_tokens": int(carried_tokens),
        "overlap_mad": None,
        "overlap_max": None,
        "stale": False,
        "reason": reason,
    }


def _played_audio_bounds(total_samples: int, entry: dict[str, Any], sr: int) -> tuple[int, int]:
    """Return `(play_start, play_end)` sample bounds for a segment's played `[context_frames, context_frames + played)` window."""
    if total_samples <= 0:
        return 0, 0
    ctx = max(0, int(entry.get("context_frames") or 0))
    play_start = timing.sample_at_frame(ctx, sr) if ctx > 0 else 0
    if play_start >= total_samples:
        return 0, 0
    if entry.get("played") is not None:
        played_frames = int(entry["played"])
    elif entry.get("frames") is not None:
        played_frames = int(entry["frames"]) - ctx
    else:
        return play_start, total_samples
    if played_frames <= 0:
        return 0, 0
    play_end = min(total_samples, timing.sample_at_frame(ctx + played_frames, sr))
    if play_end <= play_start:
        return 0, 0
    return play_start, play_end


def _played_audio_slice(wave: np.ndarray, entry: dict[str, Any], sr: int) -> np.ndarray:
    """Slice a segment's saved waveform to its played `[context_frames, context_frames + played)` window."""
    play_start, play_end = _played_audio_bounds(wave.shape[-1], entry, sr)
    return wave[..., play_start:play_end]


def _evaluate_audio_seams(
    folder: str,
    prev_entry: dict[str, Any],
    entry: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    if seam_checks is None or store is None:
        reason = "Optional audio/latent runtime dependencies (torch/safetensors) are not installed."
        return _unavailable_audio_join(reason), _unavailable_overlap_lag(reason)

    prev_sr = prev_entry.get("audio_sample_rate")
    curr_sr = entry.get("audio_sample_rate")
    if not prev_sr or not curr_sr or int(prev_sr) <= 0 or int(curr_sr) <= 0:
        reason = "Audio sample rate is absent on one or both segments."
        return _unavailable_audio_join(reason), _unavailable_overlap_lag(reason)
    if int(prev_sr) != int(curr_sr):
        reason = f"Audio sample rate differs across seam ({prev_sr} vs {curr_sr})."
        return _unavailable_audio_join(reason), _unavailable_overlap_lag(reason)
    sr = int(curr_sr)

    prev_has = bool(prev_entry.get("stem")) and os.path.isfile(store._latent_path(folder, prev_entry))
    curr_has = bool(entry.get("stem")) and os.path.isfile(store._latent_path(folder, entry))
    if not prev_has or not curr_has:
        reason = "Saved segment safetensors artifact is absent on one or both sides."
        return _unavailable_audio_join(reason), _unavailable_overlap_lag(reason)

    try:
        prev_wave = store.load_waveform(folder, prev_entry)
        curr_wave = store.load_waveform(folder, entry)
    except (OSError, ValueError, RuntimeError) as exc:
        reason = f"Unable to read saved waveform: {exc}"
        return _unavailable_audio_join(reason), _unavailable_overlap_lag(reason)

    if prev_wave is None or curr_wave is None:
        reason = "Saved waveform tensor is absent on one or both segments."
        return _unavailable_audio_join(reason), _unavailable_overlap_lag(reason)

    prev_np = prev_wave.detach().cpu().numpy()
    curr_np = curr_wave.detach().cpu().numpy()
    if prev_np.ndim == 1:
        prev_np = prev_np[None, :]
    if curr_np.ndim == 1:
        curr_np = curr_np[None, :]

    curr_ctx = int(entry.get("context_frames") or 0)
    prev_play_start, prev_play_end = _played_audio_bounds(prev_np.shape[-1], prev_entry, sr)
    before_played = prev_np[..., prev_play_start:prev_play_end]
    after_played = _played_audio_slice(curr_np, entry, sr)

    aj = seam_checks.audio_join(before_played, after_played, sr)

    if curr_ctx <= 0 or entry.get("carried_audio") is False:
        ol = _unavailable_overlap_lag("Segment does not carry audio overlap from the previous segment.")
    elif before_played.shape[-1] == 0:
        ol = _unavailable_overlap_lag("Previous segment has no played audio overlap.")
    else:
        overlap_samples = timing.sample_at_frame(curr_ctx, sr)
        ref = prev_np[..., max(0, prev_play_end - overlap_samples):prev_play_end]
        rep = curr_np[..., :overlap_samples]
        ol = seam_checks.overlap_lag(ref, rep, sr)

    return aj, ol


def _safe_tokens_for_frames(frames: int) -> int | None:
    if frames <= 0:
        return 0
    try:
        return int(timing.tokens_for_frames(int(frames)))
    except ValueError:
        return None


def _evaluate_latent_seams(
    folder: str,
    prev_entry: dict[str, Any],
    entry: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    if seam_checks is None or store is None:
        reason = "Optional latent runtime dependencies (torch/safetensors) are not installed."
        return _unavailable_phase_drift(reason), _unavailable_latent_overlap(reason)

    if not store.has_segment_latents(folder, prev_entry) or not store.has_segment_latents(folder, entry):
        reason = "Video latent artifacts are absent on one or both segments."
        return _unavailable_phase_drift(reason), _unavailable_latent_overlap(reason)

    curr_ctx = int(entry.get("context_frames") or 0)
    carried_tokens = _safe_tokens_for_frames(curr_ctx)
    if carried_tokens is None:
        reason = f"context_frames={curr_ctx} is not on the H3 17k+5 frame grid."
        return _unavailable_phase_drift(reason), _unavailable_latent_overlap(reason)

    ending_frames = int((entry.get("timeline") or {}).get("ending_context_frames") or 0)
    ending_tokens = _safe_tokens_for_frames(ending_frames) or 0

    try:
        prev_total = store.video_tokens(folder, prev_entry)
        curr_total = store.video_tokens(folder, entry)
        # Preserve exact phase (token_index % 5) when slicing tail of previous latent.
        prev_start = max(0, ((prev_total - max(carried_tokens, 5)) // 5) * 5)
        prev_slice = store.load_video_window(folder, prev_entry, prev_start, prev_total - prev_start)
        curr_needed = min(curr_total, max(carried_tokens + 5, 5))
        curr_slice = store.load_video_window(folder, entry, 0, curr_needed)
    except (OSError, ValueError, RuntimeError) as exc:
        reason = f"Unable to read video latent slices: {exc}"
        return _unavailable_phase_drift(reason), _unavailable_latent_overlap(reason, carried_tokens)

    effective_ending = max(0, curr_needed - max(0, curr_total - ending_tokens))
    pd = seam_checks.phase_drift(prev_slice, curr_slice, carried_tokens, ending_tokens=effective_ending)
    lom = seam_checks.latent_overlap_mismatch(prev_slice, curr_slice, carried_tokens)
    return pd, lom


# ---------------------------------------------------------------------------
# Sequence evaluation entry point
# ---------------------------------------------------------------------------

def _is_new_scene(entry: dict[str, Any]) -> bool:
    tl = entry.get("timeline")
    if isinstance(tl, dict) and tl.get("new_scene"):
        return True
    return bool(entry.get("new_scene"))


def _frame_indices(entry: dict[str, Any]) -> list[int]:
    """Native video frame indices for `entry`'s played 24 fps timeline frames, clamped to the video's frame count."""
    video = entry["video"]
    video_frames = int(video.get("frames") or 0)
    if video_frames <= 0:
        return []
    fps = float(video.get("fps") or timing.FPS)
    if entry.get("played") is not None:
        count = int(entry["played"])
    elif entry.get("frames") is not None:
        count = int(entry["frames"]) - int(entry.get("context_frames") or 0)
    else:
        count = max(1, round(video_frames * timing.FPS / fps))
    if count <= 0:
        return []
    return [min(video_frames - 1, max(0, media.window_at_fps(i, 1, fps)[0])) for i in range(count)]


def _round_or_none(value: float | None, digits: int = 4) -> float | None:
    if value is None or not math.isfinite(float(value)):
        return None
    return round(float(value), digits)


def _unavailable_seam_block(reason: str) -> dict[str, Any]:
    return {
        "vignette_step": None,
        "adjacent_luma_step": None,
        "adjacent_chroma_step": None,
        "seam_freeze": None,
        "motion_speed_ratio": None,
        "post_guide_reset": None,
        "video_join": (
            seam_checks._unavailable_video(reason)
            if seam_checks is not None
            else {"status": "unavailable", "reason": reason}
        ),
        "audio_join": _unavailable_audio_join(reason),
        "overlap_lag": _unavailable_overlap_lag(reason),
        "phase_drift": _unavailable_phase_drift(reason),
        "latent_overlap_mismatch": _unavailable_latent_overlap(reason),
    }


def _summarize_segments(segments: list[dict[str, Any]], slopes: dict[str, float | None]) -> dict[str, Any]:
    if not segments:
        return {
            "segment_count": 0,
            "evaluated_seam_count": 0,
            "mean_delta_e76": None,
            "max_delta_e76": None,
            "mean_lightness": None,
            "mean_saturation": None,
            "mean_crush16": None,
            "mean_crackle": None,
            "mean_vignette": None,
            "total_holds": 0,
            "seam_freeze_count": None,
            "seam_flash_count": None,
            "stale_overlap_count": None,
            "max_boundary_frame_mae": None,
            "max_abs_luma_step": None,
            "max_overlap_mad": None,
            "max_chroma_step": None,
            "max_wb_shift": None,
            "seam_chroma_flag_count": None,
            "max_abs_vignette_step": None,
            "max_audio_rms_step_db": None,
            "max_audio_sample_jump": None,
            "max_audio_overlap_lag_ms": None,
            "min_audio_overlap_correlation": None,
            "max_phase_mean_delta": None,
            "max_phase_spread_delta": None,
            "max_motion_speed_ratio": None,
            "min_motion_speed_ratio": None,
            "motion_speed_flag_count": None,
            "post_guide_reset_count": None,
            "max_post_seam_jump_ratio": None,
            "localized_pop_count": None,
            "max_localized_pop_ratio": None,
            "slopes": slopes,
        }

    des = [s["delta_e76"] for s in segments]
    non_anchor_des = [s["delta_e76"] for s in segments if s["segment"] != s["anchor_segment"]]
    de_pool = non_anchor_des if non_anchor_des else des

    lumas = [s["lab"]["L"] for s in segments]
    sats = [s["saturation"] for s in segments]
    crushes = [s["crush16"] for s in segments]
    crackles = [s["crackle"] for s in segments]
    vignettes = [s["vignette"] for s in segments]

    total_holds = sum(len(s["holds"]) for s in segments)
    evaluated_seam_count = 0
    freeze_count = 0
    freeze_measured = 0
    flash_count = 0
    flash_measured = 0
    stale_count = 0
    stale_measured = 0
    chroma_flag_count = 0
    chroma_flag_measured = 0
    motion_flag_count = 0
    motion_flag_measured = 0
    post_guide_reset_count = 0
    post_guide_reset_measured = 0
    localized_pop_count = 0
    localized_pop_measured = 0
    bmaes: list[float] = []
    lsteps: list[float] = []
    mads: list[float] = []
    chroma_steps: list[float] = []
    wb_shifts: list[float] = []
    vsteps: list[float] = []
    audio_rms_steps: list[float] = []
    audio_sample_jumps: list[float] = []
    audio_lag_ms: list[float] = []
    audio_corrs: list[float] = []
    phase_mean_deltas: list[float] = []
    phase_spread_deltas: list[float] = []
    motion_ratios: list[float] = []
    post_seam_jump_ratios: list[float] = []
    localized_pop_ratios: list[float] = []

    for s in segments:
        if "joined" in s:
            is_joined = bool(s["joined"])
        else:
            is_joined = (not bool(s.get("new_scene"))) and (s.get("segment") != s.get("anchor_segment"))
        if not is_joined:
            continue
        evaluated_seam_count += 1
        seam = s.get("seam") or {}
        sf = seam.get("seam_freeze")
        vj = seam.get("video_join")
        vj_ok = isinstance(vj, dict) and vj.get("status") == "ok"
        sf_measured = isinstance(sf, dict) and isinstance(sf.get("frozen"), bool)
        if sf_measured or vj_ok:
            freeze_measured += 1
            if (sf_measured and sf["frozen"]) or (vj_ok and vj.get("seam_freeze")):
                freeze_count += 1
        if vj_ok:
            flash_measured += 1
            if vj.get("seam_flash"):
                flash_count += 1
            bmae = _finite_float(vj.get("boundary_frame_mae"))
            if bmae is not None:
                bmaes.append(bmae)
        pgr = seam.get("post_guide_reset")
        if isinstance(pgr, dict):
            pgr_flag = pgr.get("post_guide_reset")
            if isinstance(pgr_flag, bool):
                post_guide_reset_measured += 1
                if pgr_flag:
                    post_guide_reset_count += 1
            elif vj_ok:
                post_guide_reset_measured += 1
                if vj.get("post_guide_reset"):
                    post_guide_reset_count += 1
            jr = _finite_float(pgr.get("post_seam_jump_ratio"))
            if jr is not None:
                post_seam_jump_ratios.append(jr)
            pr = _finite_float(pgr.get("localized_pop_ratio"))
            if pr is not None:
                localized_pop_ratios.append(pr)
            if vj_ok or (pgr.get("source") == "video_join" and pr is not None):
                localized_pop_measured += 1
                pop_flag = pgr.get("localized_pop")
                if pop_flag if isinstance(pop_flag, bool) else (vj_ok and vj.get("localized_pop")):
                    localized_pop_count += 1
        elif vj_ok:
            post_guide_reset_measured += 1
            if vj.get("post_guide_reset"):
                post_guide_reset_count += 1
            jr = _finite_float(vj.get("post_seam_jump_ratio"))
            if jr is not None:
                post_seam_jump_ratios.append(jr)
            localized_pop_measured += 1
            if vj.get("localized_pop"):
                localized_pop_count += 1
            pr = _finite_float(vj.get("localized_pop_ratio"))
            if pr is not None:
                localized_pop_ratios.append(pr)
        adj = _finite_float(seam.get("adjacent_luma_step"))
        if adj is not None:
            lsteps.append(abs(adj))
        vstep = _finite_float(seam.get("vignette_step"))
        if vstep is not None:
            vsteps.append(abs(vstep))
        cstep = seam.get("adjacent_chroma_step")
        if isinstance(cstep, dict):
            dab = _finite_float(cstep.get("delta_ab"))
            if dab is not None:
                chroma_steps.append(dab)
            wbs = _finite_float(cstep.get("wb_shift"))
            if wbs is not None:
                wb_shifts.append(wbs)
            if isinstance(cstep.get("flagged"), bool):
                chroma_flag_measured += 1
                if cstep["flagged"]:
                    chroma_flag_count += 1
        mr = seam.get("motion_speed_ratio")
        if isinstance(mr, dict):
            ratio = _finite_float(mr.get("ratio"))
            if ratio is not None:
                motion_ratios.append(ratio)
            if ratio is not None and isinstance(mr.get("flagged"), bool):
                motion_flag_measured += 1
                if mr["flagged"]:
                    motion_flag_count += 1
        aj = seam.get("audio_join") or {}
        if aj.get("status") in ("ok", "partial"):
            rms_step = _finite_float(aj.get("rms_step_db"))
            if rms_step is not None:
                audio_rms_steps.append(abs(rms_step))
            sjump = _finite_float(aj.get("sample_jump"))
            if sjump is not None:
                audio_sample_jumps.append(sjump)
        ol = seam.get("overlap_lag") or {}
        if ol.get("status") == "ok":
            dms = _finite_float(ol.get("delay_ms"))
            if dms is not None:
                audio_lag_ms.append(abs(dms))
            corr = _finite_float(ol.get("correlation"))
            if corr is not None:
                audio_corrs.append(corr)
        pd = seam.get("phase_drift") or {}
        if pd.get("status") == "ok":
            for pair in pd.get("pairs") or []:
                if not isinstance(pair, dict):
                    continue
                md = _finite_float(pair.get("mean_delta"))
                if md is not None:
                    phase_mean_deltas.append(md)
                sd = _finite_float(pair.get("spread_delta"))
                if sd is not None:
                    phase_spread_deltas.append(sd)
        lom = seam.get("latent_overlap_mismatch")
        if isinstance(lom, dict) and lom.get("status") == "ok":
            stale_measured += 1
            if lom.get("stale"):
                stale_count += 1
            omad = _finite_float(lom.get("overlap_mad"))
            if omad is not None:
                mads.append(omad)

    return {
        "segment_count": len(segments),
        "evaluated_seam_count": int(evaluated_seam_count),
        "mean_delta_e76": round(float(np.mean(de_pool)), 4),
        "max_delta_e76": round(float(np.max(des)), 4),
        "mean_lightness": round(float(np.mean(lumas)), 4),
        "mean_saturation": round(float(np.mean(sats)), 4),
        "mean_crush16": round(float(np.mean(crushes)), 4),
        "mean_crackle": round(float(np.mean(crackles)), 6),
        "mean_vignette": round(float(np.mean(vignettes)), 4),
        "total_holds": int(total_holds),
        "seam_freeze_count": int(freeze_count) if freeze_measured > 0 else None,
        "seam_flash_count": int(flash_count) if flash_measured > 0 else None,
        "stale_overlap_count": int(stale_count) if stale_measured > 0 else None,
        "max_boundary_frame_mae": round(max(bmaes), 4) if bmaes else None,
        "max_abs_luma_step": round(max(lsteps), 4) if lsteps else None,
        "max_overlap_mad": round(max(mads), 6) if mads else None,
        "max_chroma_step": round(max(chroma_steps), 4) if chroma_steps else None,
        "max_wb_shift": round(max(wb_shifts), 4) if wb_shifts else None,
        "seam_chroma_flag_count": int(chroma_flag_count) if chroma_flag_measured > 0 else None,
        "max_abs_vignette_step": round(max(vsteps), 5) if vsteps else None,
        "max_audio_rms_step_db": round(max(audio_rms_steps), 4) if audio_rms_steps else None,
        "max_audio_sample_jump": round(max(audio_sample_jumps), 6) if audio_sample_jumps else None,
        "max_audio_overlap_lag_ms": round(max(audio_lag_ms), 4) if audio_lag_ms else None,
        "min_audio_overlap_correlation": round(min(audio_corrs), 4) if audio_corrs else None,
        "max_phase_mean_delta": round(max(phase_mean_deltas), 6) if phase_mean_deltas else None,
        "max_phase_spread_delta": round(max(phase_spread_deltas), 6) if phase_spread_deltas else None,
        "max_motion_speed_ratio": round(max(motion_ratios), 4) if motion_ratios else None,
        "min_motion_speed_ratio": round(min(motion_ratios), 4) if motion_ratios else None,
        "motion_speed_flag_count": int(motion_flag_count) if motion_flag_measured > 0 else None,
        "post_guide_reset_count": int(post_guide_reset_count) if post_guide_reset_measured > 0 else None,
        "max_post_seam_jump_ratio": round(max(post_seam_jump_ratios), 4) if post_seam_jump_ratios else None,
        "localized_pop_count": int(localized_pop_count) if localized_pop_measured > 0 else None,
        "max_localized_pop_ratio": round(max(localized_pop_ratios), 4) if localized_pop_ratios else None,
        "slopes": slopes,
    }


_SLOPE_METRICS: tuple[tuple[str, Callable[[dict[str, Any]], float | None], int], ...] = (
    ("delta_e76", lambda r: r["delta_e76"], 6),
    ("lightness", lambda r: r["lab"]["L"], 6),
    ("texture", lambda r: r["texture"][0], 6),
    ("crackle", lambda r: r["crackle"], 8),
    ("saturation", lambda r: r["saturation"], 6),
    ("crush16", lambda r: r["crush16"], 6),
)


def _partition_scenes(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group contiguous segment rows sharing the same `anchor_segment` into scenes."""
    scenes: list[list[dict[str, Any]]] = []
    for row in rows:
        if not scenes or row.get("anchor_segment") != scenes[-1][0].get("anchor_segment"):
            scenes.append([row])
        else:
            scenes[-1].append(row)
    return scenes


def _aggregate_scene_slopes(
    rows: list[dict[str, Any]],
) -> tuple[dict[str, float | None], list[dict[str, Any]]]:
    """Compute per-scene drift slopes, segment-weighted top-level slopes, and scene summaries."""
    scene_groups = _partition_scenes(rows)
    weighted_terms: dict[str, list[tuple[int, float]]] = {key: [] for key, _, _ in _SLOPE_METRICS}
    scene_summaries: list[dict[str, Any]] = []

    for scene_idx, scene_rows in enumerate(scene_groups, start=1):
        rounded_slopes: dict[str, float | None] = {}
        weight = len(scene_rows)
        for key, getter, digits in _SLOPE_METRICS:
            val = linear_slope([getter(r) for r in scene_rows]) if weight >= 2 else None
            rounded_slopes[key] = _round_or_none(val, digits)
            if weight >= 2 and val is not None and math.isfinite(float(val)):
                weighted_terms[key].append((weight, float(val)))

        scene_summaries.append({
            "scene": scene_idx,
            "anchor_segment": scene_rows[0]["anchor_segment"],
            "segments": [r["segment"] for r in scene_rows],
            "segment_count": weight,
            "slopes": rounded_slopes,
            "summary": _summarize_segments(scene_rows, rounded_slopes),
        })

    top_slopes: dict[str, float | None] = {}
    for key, _getter, digits in _SLOPE_METRICS:
        terms = weighted_terms[key]
        if terms:
            total_w = sum(w for w, _ in terms)
            top_slopes[key] = _round_or_none(sum(w * val for w, val in terms) / total_w, digits)
        else:
            top_slopes[key] = None

    return top_slopes, scene_summaries


def evaluate_sequence(
    folder: str | os.PathLike[str],
    *,
    every: int = DEFAULT_EVERY,
    plugins: list[str] | tuple[str, ...] | dict[str, Callable] | None = None,
) -> dict[str, Any]:
    """Evaluate a saved sequence directory (`manifest.json`) in strictly read-only mode.

    Executes all 10 `check_frames` diagnostics, all 5 `seam_checks` diagnostics, raw CIELAB,
    `ΔE76`, HSV saturation, `crush16`, per-segment linear drift slopes, and any requested
    optional metric plugins.
    """
    folder_path = str(folder)
    every = max(1, int(every))
    manifest_path = os.path.join(folder_path, "manifest.json")
    with open(manifest_path, encoding="utf-8") as handle:
        manifest = json.load(handle)

    raw_segments = manifest.get("segments", [])
    resolved_plugins = _resolve_plugins(plugins)

    rows: list[dict[str, Any]] = []
    anchor_index: int | None = None
    anchor_lab: np.ndarray | None = None
    anchor_tex: np.ndarray | None = None
    anchor_sample: list[np.ndarray] | None = None

    prev_entry: dict[str, Any] | None = None
    prev_tail: list[np.ndarray] | None = None
    prev_fps: float = float(timing.FPS)

    for entry in raw_segments:
        seg_idx = entry["index"]
        fps = float(entry["video"].get("fps") or timing.FPS)
        indices = _frame_indices(entry)
        if not indices:
            prev_entry = None
            prev_tail = None
            prev_fps = float(timing.FPS)
            continue
        count = len(indices)
        video_path = os.path.join(folder_path, entry["video"]["file"])
        found = media.read_frames(video_path, sorted(set(indices)))
        frames = [found[idx] for idx in indices]
        sample = frames[::every] if frames else []

        lab = check_frames.lab_mean(sample) if sample else np.zeros(3, dtype=np.float64)
        tex = check_frames.texture_mean(sample) if sample else np.zeros(len(check_frames.TEXTURE_BANDS), dtype=np.float64)
        vig = check_frames.vignette_mean(sample) if sample else 0.0
        crk = check_frames.crackle_mean(sample) if sample else 0.0
        sat = saturation_mean(sample) if sample else 0.0
        crush = shadow_crush_mean(sample) if sample else 0.0

        is_new_scene = _is_new_scene(entry)
        if anchor_lab is None or is_new_scene:
            anchor_index = seg_idx
            anchor_lab = lab
            anchor_tex = tex
            anchor_sample = list(sample)

        de = delta_e76(lab, anchor_lab)
        tex_ratio = [round(float(v / b), 3) if b > 0 else None for v, b in zip(tex, anchor_tex)]
        words = check_frames.drift_words(lab, anchor_lab, tex, anchor_tex)

        joined = (
            (not is_new_scene)
            and int(entry.get("context_frames") or 0) > 0
            and prev_entry is not None
            and prev_tail is not None
            and len(prev_tail) > 0
        )
        hold_frames = ([prev_tail[-1]] if joined else []) + frames
        found_holds = check_frames.holds(hold_frames) if hold_frames else []
        hold_recs = check_frames.hold_records(found_holds, joined)

        sampled_fps = float(timing.FPS)
        side_cap = max(12, round(4 * max(1.0, sampled_fps / timing.FPS)))
        curr_head = frames[:side_cap]
        curr_tail = frames[-side_cap:]

        if prev_entry is None or prev_tail is None:
            seam_block = _unavailable_seam_block("First segment has no predecessor.")
        elif is_new_scene:
            seam_block = _unavailable_seam_block(
                "Segment starts a new scene (intentional scene cut; cross-scene seam check skipped)."
            )
        elif not joined:
            seam_block = _unavailable_seam_block(
                "Segment is an unjoined hard cut (context_frames=0; seam check skipped)."
            )
        else:
            v_step = check_frames.vignette_step(prev_tail, curr_head)
            l_step = check_frames.adjacent_luma_step(prev_tail, curr_head, fps=sampled_fps)
            c_step = check_frames.adjacent_chroma_step(prev_tail, curr_head, fps=sampled_fps)
            s_freeze = check_frames.seam_freeze(prev_tail, curr_head, before_fps=prev_fps, after_fps=sampled_fps)
            m_ratio = check_frames.motion_speed_ratio(prev_tail, curr_head, before_fps=prev_fps, after_fps=sampled_fps)
            if seam_checks is not None:
                v_join = seam_checks.video_join(prev_tail, curr_head, fps=sampled_fps)
            else:
                v_join = {"status": "unavailable", "reason": "seam_checks module unavailable."}
            p_reset = check_frames.reconcile_post_guide_reset(
                v_join, prev_tail, curr_head, before_fps=prev_fps, after_fps=sampled_fps
            )
            a_join, o_lag = _evaluate_audio_seams(folder_path, prev_entry, entry)
            p_drift, l_mismatch = _evaluate_latent_seams(folder_path, prev_entry, entry)
            seam_block = {
                "vignette_step": round(float(v_step), 5),
                "adjacent_luma_step": round(float(l_step), 4),
                "adjacent_chroma_step": c_step,
                "seam_freeze": s_freeze,
                "motion_speed_ratio": m_ratio,
                "post_guide_reset": p_reset,
                "video_join": v_join,
                "audio_join": a_join,
                "overlap_lag": o_lag,
                "phase_drift": p_drift,
                "latent_overlap_mismatch": l_mismatch,
            }

        plugin_ctx = {
            "folder": folder_path,
            "segment": seg_idx,
            "anchor_segment": anchor_index,
            "entry": entry,
            "fps": fps,
        }
        plugin_results = _run_plugins(resolved_plugins, anchor_sample or [], sample, plugin_ctx) if resolved_plugins else {}

        row: dict[str, Any] = {
            "segment": seg_idx,
            "anchor_segment": anchor_index,
            "new_scene": bool(is_new_scene),
            "joined": bool(joined),
            "frames": count,
            "fps": fps,
            "lab": {"L": round(float(lab[0]), 4), "a": round(float(lab[1]), 4), "b": round(float(lab[2]), 4)},
            "delta_e76": round(float(de), 4),
            "saturation": round(float(sat), 4),
            "crush16": round(float(crush), 4),
            "vignette": round(float(vig), 5),
            "crackle": round(float(crk), 6),
            "texture": [round(float(v), 5) for v in tex],
            "texture_ratio": tex_ratio,
            "words": words,
            "holds": hold_recs,
            "seam": seam_block,
        }
        if resolved_plugins:
            row["plugins"] = plugin_results
        rows.append(row)

        prev_entry = entry
        prev_tail = curr_tail
        prev_fps = sampled_fps

    slopes, scene_summaries = _aggregate_scene_slopes(rows)

    plugin_summary: dict[str, dict[str, Any]] = {}
    if resolved_plugins:
        for name in resolved_plugins:
            statuses = [r["plugins"][name]["status"] for r in rows if "plugins" in r and name in r["plugins"]]
            scored_rows = [
                (r["segment"] != r["anchor_segment"], float(r["plugins"][name]["score"]))
                for r in rows
                if "plugins" in r
                and name in r["plugins"]
                and r["plugins"][name].get("status") == "ok"
                and isinstance(r["plugins"][name].get("score"), (int, float))
                and not isinstance(r["plugins"][name].get("score"), bool)
                and math.isfinite(float(r["plugins"][name]["score"]))
            ]
            non_anchor_scores = [score for is_non_anchor, score in scored_rows if is_non_anchor]
            score_pool = non_anchor_scores if non_anchor_scores else [score for _, score in scored_rows]
            if score_pool:
                plugin_summary[name] = {
                    "status": "ok",
                    "mean_score": round(float(np.mean(score_pool)), 6),
                    "min_score": round(float(np.min(score_pool)), 6),
                    "max_score": round(float(np.max(score_pool)), 6),
                }
            elif statuses:
                first_res = next(r["plugins"][name] for r in rows if "plugins" in r and name in r["plugins"])
                plugin_summary[name] = {
                    "status": first_res.get("status", "unavailable"),
                    "mean_score": None,
                    "reason": first_res.get("reason", "No plugin scores produced."),
                }
            else:
                plugin_summary[name] = {"status": "unavailable", "mean_score": None, "reason": "No segments evaluated."}

    report: dict[str, Any] = {
        "folder": folder_path,
        "name": manifest.get("name") or os.path.basename(os.path.normpath(folder_path)),
        "every": every,
        "segments": rows,
        "scenes": scene_summaries,
        "slopes": slopes,
        "summary": _summarize_segments(rows, slopes),
    }
    if resolved_plugins:
        report["plugins"] = plugin_summary
    return report


# ---------------------------------------------------------------------------
# Threshold & regression gates (fail-closed)
# ---------------------------------------------------------------------------

# (source, field, op, label, higher_is_better)
_ABSOLUTE_GATE_SPECS: dict[str, tuple[str, str, str, str, bool]] = {
    # Legacy & core upper-bound gates
    "max_delta_e": ("summary", "max_delta_e76", "<=", "Max ΔE76", False),
    "max_mean_delta_e": ("summary", "mean_delta_e76", "<=", "Mean ΔE76", False),
    "max_crackle": ("summary", "mean_crackle", "<=", "Mean crackle", False),
    "max_crush16": ("summary", "mean_crush16", "<=", "Mean crush16", False),
    "max_seam_luma_step": ("summary", "max_abs_luma_step", "<=", "Max |seam L* step|", False),
    "max_overlap_mad": ("summary", "max_overlap_mad", "<=", "Max latent overlap MAD", False),
    # Full seam & summary upper-bound gates
    "max_boundary_frame_mae": ("summary", "max_boundary_frame_mae", "<=", "Max boundary frame MAE", False),
    "max_chroma_step": ("summary", "max_chroma_step", "<=", "Max chroma step Δa*b*", False),
    "max_wb_shift": ("summary", "max_wb_shift", "<=", "Max WB shift", False),
    "max_seam_chroma_flags": ("summary", "seam_chroma_flag_count", "<=", "Seam chroma flags", False),
    "max_abs_vignette_step": ("summary", "max_abs_vignette_step", "<=", "Max |vignette step|", False),
    "max_audio_rms_step_db": ("summary", "max_audio_rms_step_db", "<=", "Max audio |RMS step| (dB)", False),
    "max_audio_sample_jump": ("summary", "max_audio_sample_jump", "<=", "Max audio sample jump", False),
    "max_audio_overlap_lag_ms": ("summary", "max_audio_overlap_lag_ms", "<=", "Max audio |overlap lag| (ms)", False),
    "max_phase_mean_delta": ("summary", "max_phase_mean_delta", "<=", "Max phase drift (mean)", False),
    "max_phase_spread_delta": ("summary", "max_phase_spread_delta", "<=", "Max phase drift (spread)", False),
    "max_motion_speed_ratio": ("summary", "max_motion_speed_ratio", "<=", "Max motion speed ratio", False),
    "max_motion_speed_flags": ("summary", "motion_speed_flag_count", "<=", "Motion speed flags", False),
    "max_total_holds": ("summary", "total_holds", "<=", "Total holds", False),
    "max_seam_freezes": ("summary", "seam_freeze_count", "<=", "Seam freezes", False),
    "max_seam_flashes": ("summary", "seam_flash_count", "<=", "Seam flashes", False),
    "max_post_guide_resets": ("summary", "post_guide_reset_count", "<=", "Post-guide resets", False),
    "max_post_seam_jump_ratio": ("summary", "max_post_seam_jump_ratio", "<=", "Max post-seam jump ratio", False),
    "max_localized_pops": ("summary", "localized_pop_count", "<=", "Localized pops", False),
    "max_localized_pop_ratio": ("summary", "max_localized_pop_ratio", "<=", "Max localized pop ratio", False),
    "max_stale_overlaps": ("summary", "stale_overlap_count", "<=", "Stale overlaps", False),
    "max_vignette": ("summary", "mean_vignette", "<=", "Mean vignette", False),
    # Core lower-bound gates
    "min_lightness": ("summary", "mean_lightness", ">=", "Mean L*", True),
    "min_saturation": ("summary", "mean_saturation", ">=", "Mean saturation", True),
    "min_audio_overlap_correlation": ("summary", "min_audio_overlap_correlation", ">=", "Min audio overlap correlation", True),
    "min_motion_speed_ratio": ("summary", "min_motion_speed_ratio", ">=", "Min motion speed ratio", True),
    # Built-in optional plugin aliases
    "min_ssim": ("plugin", "ssim", ">=", "Plugin 'ssim' mean score", True),
    "max_lpips": ("plugin", "lpips", "<=", "Plugin 'lpips' mean score", False),
    "min_face_similarity": ("plugin", "face_similarity", ">=", "Plugin 'face_similarity' mean score", True),
    # Drift slope gates (per segment)
    "max_delta_e_slope": ("slopes", "delta_e76", "<=", "ΔE76 slope", False),
    "max_crackle_slope": ("slopes", "crackle", "<=", "Crackle slope", False),
    "max_crush16_slope": ("slopes", "crush16", "<=", "Crush16 slope", False),
    "min_lightness_slope": ("slopes", "lightness", ">=", "Lightness (L*) slope", True),
    "min_saturation_slope": ("slopes", "saturation", ">=", "Saturation slope", True),
    "min_texture_slope": ("slopes", "texture", ">=", "Texture slope", True),
    "max_lightness_slope": ("slopes", "lightness", "<=", "Lightness (L*) slope", False),
    "max_saturation_slope": ("slopes", "saturation", "<=", "Saturation slope", False),
    "max_texture_slope": ("slopes", "texture", "<=", "Texture slope", False),
}

# Known summary metric keys for direct delta/regression lookups: field -> (label, higher_is_better)
_SUMMARY_METRIC_INFO: dict[str, tuple[str, bool]] = {
    "mean_delta_e76": ("Mean ΔE76", False),
    "max_delta_e76": ("Max ΔE76", False),
    "mean_lightness": ("Mean L*", True),
    "mean_saturation": ("Mean saturation", True),
    "mean_crush16": ("Mean crush16", False),
    "mean_crackle": ("Mean crackle", False),
    "mean_vignette": ("Mean vignette", False),
    "total_holds": ("Total holds", False),
    "seam_freeze_count": ("Seam freezes", False),
    "seam_flash_count": ("Seam flashes", False),
    "stale_overlap_count": ("Stale overlaps", False),
    "max_boundary_frame_mae": ("Max boundary frame MAE", False),
    "max_abs_luma_step": ("Max |seam L* step|", False),
    "max_overlap_mad": ("Max latent overlap MAD", False),
    "max_chroma_step": ("Max chroma step Δa*b*", False),
    "max_wb_shift": ("Max WB shift", False),
    "seam_chroma_flag_count": ("Seam chroma flags", False),
    "max_abs_vignette_step": ("Max |vignette step|", False),
    "max_audio_rms_step_db": ("Max audio |RMS step| (dB)", False),
    "max_audio_sample_jump": ("Max audio sample jump", False),
    "max_audio_overlap_lag_ms": ("Max audio |overlap lag| (ms)", False),
    "min_audio_overlap_correlation": ("Min audio overlap correlation", True),
    "max_phase_mean_delta": ("Max phase drift (mean)", False),
    "max_phase_spread_delta": ("Max phase drift (spread)", False),
    "max_motion_speed_ratio": ("Max motion speed ratio", False),
    "min_motion_speed_ratio": ("Min motion speed ratio", True),
    "motion_speed_flag_count": ("Motion speed flags", False),
    "post_guide_reset_count": ("Post-guide resets", False),
    "max_post_seam_jump_ratio": ("Max post-seam jump ratio", False),
    "localized_pop_count": ("Localized pops", False),
    "max_localized_pop_ratio": ("Max localized pop ratio", False),
}

# Known drift slope metric keys for direct delta/regression lookups: field -> (label, higher_is_better)
_SLOPE_METRIC_INFO: dict[str, tuple[str, bool]] = {
    "delta_e76": ("ΔE76 slope", False),
    "lightness": ("Lightness (L*) slope", True),
    "texture": ("Texture slope", True),
    "crackle": ("Crackle slope", False),
    "saturation": ("Saturation slope", True),
    "crush16": ("Crush16 slope", False),
}

_PLUGIN_HIGHER_IS_BETTER: dict[str, bool] = {
    "ssim": True,
    "face_similarity": True,
    "lpips": False,
}


def _gate_precision(source: str, field: str) -> int:
    """Return decimal precision for gate failure messages and Markdown tables."""
    if source == "slopes":
        return 8 if field == "crackle" else 6
    return 4


def _resolve_metric_target(metric_key: str) -> tuple[str, str, str, bool] | None:
    """Resolve a metric identifier to `(source, field, label, higher_is_better)` or `None` if unknown."""
    key = str(metric_key).strip()
    if not key:
        return None
    if key in _ABSOLUTE_GATE_SPECS:
        src, field, _op, label, higher = _ABSOLUTE_GATE_SPECS[key]
        return src, field, label, higher
    if key in _SUMMARY_METRIC_INFO:
        label, higher = _SUMMARY_METRIC_INFO[key]
        return "summary", key, label, higher
    if key.startswith("slope:"):
        sname = key[len("slope:"):].strip()
        if sname in _SLOPE_METRIC_INFO:
            label, higher = _SLOPE_METRIC_INFO[sname]
            return "slopes", sname, label, higher
        return None
    if key.endswith("_slope"):
        sname = key[:-len("_slope")].strip()
        if sname in _SLOPE_METRIC_INFO:
            label, higher = _SLOPE_METRIC_INFO[sname]
            return "slopes", sname, label, higher
        return None
    if key in _PLUGIN_HIGHER_IS_BETTER:
        return "plugin", key, f"Plugin '{key}' mean score", _PLUGIN_HIGHER_IS_BETTER[key]
    if key.startswith("plugin:"):
        pname = key[len("plugin:"):].strip()
        if pname:
            reg = _PLUGIN_REGISTRY.get(pname) or {}
            higher = reg.get("higher_is_better")
            if higher is None:
                higher = _PLUGIN_HIGHER_IS_BETTER.get(pname, False)
            return "plugin", pname, f"Plugin '{pname}' mean score", bool(higher)
    return None


def _resolve_gate_spec(key: str) -> tuple[str, str, str, str, str] | None:
    """Resolve a threshold gate key to `(mode, source, field, op, label)` or `None` if unknown.

    `mode` is `"absolute"` or `"delta"`.
    """
    raw = str(key).strip()
    if not raw:
        return None
    if raw in _ABSOLUTE_GATE_SPECS:
        src, field, op, label, _higher = _ABSOLUTE_GATE_SPECS[raw]
        return "absolute", src, field, op, label
    if raw.startswith("max_plugin:"):
        pname = raw[len("max_plugin:"):].strip()
        if pname:
            return "absolute", "plugin", pname, "<=", f"Plugin '{pname}' mean score"
        return None
    if raw.startswith("min_plugin:"):
        pname = raw[len("min_plugin:"):].strip()
        if pname:
            return "absolute", "plugin", pname, ">=", f"Plugin '{pname}' mean score"
        return None
    if raw.startswith("max_delta:"):
        target = _resolve_metric_target(raw[len("max_delta:"):])
        if target is None:
            return None
        src, field, label, _higher = target
        return "delta", src, field, "<=", f"Δ {label}"
    if raw.startswith("min_delta:"):
        target = _resolve_metric_target(raw[len("min_delta:"):])
        if target is None:
            return None
        src, field, label, _higher = target
        return "delta", src, field, ">=", f"Δ {label}"
    if raw.startswith("max_regression:"):
        target = _resolve_metric_target(raw[len("max_regression:"):])
        if target is None:
            return None
        src, field, label, higher = target
        op = ">=" if higher else "<="
        return "regression", src, field, op, f"Regression {label}"
    return None


def _extract_metric_value(report: dict[str, Any] | None, source: str, field: str) -> tuple[float | None, str, Any]:
    """Return `(finite_value, state, raw_value)` where `state` is `'ok'`, `'missing'`, or `'invalid'`."""
    if not isinstance(report, dict):
        return None, "missing", None
    if source == "summary":
        summary = report.get("summary")
        if not isinstance(summary, dict) or field not in summary or summary.get(field) is None:
            return None, "missing", None
        raw = summary.get(field)
        val = _finite_float(raw)
        if val is None:
            return None, "invalid", raw
        return val, "ok", raw
    if source == "slopes":
        slopes = report.get("slopes")
        if not isinstance(slopes, dict) or field not in slopes:
            summary = report.get("summary")
            summary_slopes = summary.get("slopes") if isinstance(summary, dict) else None
            if isinstance(summary_slopes, dict) and field in summary_slopes:
                slopes = summary_slopes
            else:
                return None, "missing", None
        raw = slopes.get(field)
        if raw is None:
            return None, "missing", None
        val = _finite_float(raw)
        if val is None:
            return None, "invalid", raw
        return val, "ok", raw
    if source == "plugin":
        plugins = report.get("plugins")
        entry = plugins.get(field) if isinstance(plugins, dict) else None
        if not isinstance(entry, dict) or entry.get("status") != "ok":
            return None, "missing", None
        if "mean_score" not in entry or entry.get("mean_score") is None:
            return None, "missing", None
        raw = entry.get("mean_score")
        val = _finite_float(raw)
        if val is None:
            return None, "invalid", raw
        return val, "ok", raw
    return None, "missing", None


def evaluate_gates(
    report: dict[str, Any] | None,
    thresholds: dict[str, float] | None,
    *,
    baseline: dict[str, Any] | None = None,
    regression_thresholds: dict[str, float] | None = None,
    allow_missing: bool = False,
) -> dict[str, Any]:
    """Evaluate scalar, plugin, and baseline-relative gates against a benchmark report (fail-closed).

    - Unknown or misspelled gate keys always fail closed.
    - Missing or unmeasured metrics fail closed unless `allow_missing=True`.
    - Baseline-relative gates (`max_delta:<metric>`, `min_delta:<metric>`, `max_regression:<metric>`,
      or entries in `regression_thresholds`) require a valid `baseline` report and fail closed if
      either side is missing.
    """
    active_thresholds = {k: v for k, v in (thresholds or {}).items() if v is not None}
    active_regressions = {k: v for k, v in (regression_thresholds or {}).items() if v is not None}
    if not active_thresholds and not active_regressions:
        return {"passed": True, "checks": [], "failures": []}

    if report is None:
        return {
            "passed": False,
            "checks": [],
            "failures": ["Benchmark report is missing or unmeasured."],
        }

    checks: list[dict[str, Any]] = []
    failures: list[str] = []

    gate_items: list[tuple[str, Any, tuple[str, str, str, str, str] | None]] = []
    for key, limit in active_thresholds.items():
        gate_items.append((str(key), limit, _resolve_gate_spec(str(key))))
    for key, limit in active_regressions.items():
        spec = _resolve_gate_spec(str(key))
        if spec is None:
            target = _resolve_metric_target(str(key))
            if target is not None:
                src, field, label, higher = target
                op = ">=" if higher else "<="
                spec = ("regression", src, field, op, f"Regression {label}")
        elif spec[0] == "absolute":
            # Convert an absolute gate key passed in regression_thresholds to a regression gate
            # preserving its direction (`>=` means higher is better, `<=` means lower is better).
            _mode, src, field, op, label = spec
            spec = ("regression", src, field, op, f"Regression {label}")
        gate_items.append((f"regression:{key}" if not str(key).startswith(("max_delta:", "min_delta:", "max_regression:")) else str(key), limit, spec))

    for gate_key, raw_limit, spec in gate_items:
        limit = _finite_float(raw_limit)
        if limit is None:
            label = spec[4] if spec is not None else gate_key
            reason = f"Gate limit for {gate_key!r} must be a finite number, got {raw_limit!r}."
            checks.append({
                "gate": gate_key,
                "label": label,
                "limit": None,
                "actual": None,
                "passed": False,
                "reason": reason,
            })
            failures.append(reason)
            continue

        if spec is None:
            reason = f"Unknown gate threshold key: {gate_key!r}"
            checks.append({
                "gate": gate_key,
                "label": gate_key,
                "limit": limit,
                "actual": None,
                "passed": False,
                "reason": reason,
            })
            failures.append(reason)
            continue

        mode, source, field, op, label = spec
        if mode == "regression" and limit < 0.0:
            reason = (
                f"Regression gate limit for {gate_key!r} must be >= 0 "
                f"(got {limit!r}); use max_delta: or min_delta: for signed deltas."
            )
            checks.append({
                "gate": gate_key,
                "label": label,
                "op": op,
                "limit": limit,
                "actual": None,
                "passed": False,
                "reason": reason,
            })
            failures.append(reason)
            continue

        cand_val, cand_state, cand_raw = _extract_metric_value(report, source, field)
        fmt_digits = _gate_precision(source, field)

        if mode == "absolute":
            if cand_state == "invalid":
                reason = f"{label} has invalid non-finite or non-numeric value {cand_raw!r}."
                checks.append({
                    "gate": gate_key,
                    "label": label,
                    "op": op,
                    "limit": limit,
                    "actual": None,
                    "passed": False,
                    "reason": reason,
                })
                failures.append(reason)
                continue
            if cand_val is None:
                if allow_missing:
                    checks.append({
                        "gate": gate_key,
                        "label": label,
                        "op": op,
                        "limit": limit,
                        "actual": None,
                        "passed": True,
                        "skipped": True,
                        "reason": f"{label} is unmeasured (skipped via allow_missing).",
                    })
                else:
                    reason = f"{label} is missing or unmeasured (required {op} {limit:.{fmt_digits}f})"
                    checks.append({
                        "gate": gate_key,
                        "label": label,
                        "op": op,
                        "limit": limit,
                        "actual": None,
                        "passed": False,
                        "reason": reason,
                    })
                    failures.append(reason)
                continue

            passed = (cand_val <= limit) if op == "<=" else (cand_val >= limit)
            check_rec: dict[str, Any] = {
                "gate": gate_key,
                "label": label,
                "op": op,
                "limit": limit,
                "actual": cand_val,
                "passed": passed,
            }
            if not passed:
                verb = "exceeded limit" if op == "<=" else "fell below limit"
                msg = f"{label} {cand_val:.{fmt_digits}f} {verb} {limit:.{fmt_digits}f}"
                check_rec["reason"] = msg
                failures.append(msg)
            checks.append(check_rec)
            continue

        # Baseline-relative delta or regression gate
        if baseline is None:
            reason = f"{label} requires a baseline report for comparison."
            checks.append({
                "gate": gate_key,
                "label": label,
                "op": op,
                "limit": limit,
                "actual": None,
                "baseline": None,
                "passed": False,
                "reason": reason,
            })
            failures.append(reason)
            continue

        base_val, base_state, base_raw = _extract_metric_value(baseline, source, field)
        if cand_state == "invalid" or base_state == "invalid":
            invalid_parts = []
            if cand_state == "invalid":
                invalid_parts.append(f"candidate ({cand_raw!r})")
            if base_state == "invalid":
                invalid_parts.append(f"baseline ({base_raw!r})")
            reason = f"{label} has invalid non-finite or non-numeric value in {' and '.join(invalid_parts)}."
            checks.append({
                "gate": gate_key,
                "label": label,
                "op": op,
                "limit": limit,
                "actual": None,
                "candidate": cand_val,
                "baseline": base_val,
                "passed": False,
                "reason": reason,
            })
            failures.append(reason)
            continue
        if cand_val is None or base_val is None:
            missing_side = (
                "candidate and baseline"
                if cand_val is None and base_val is None
                else ("candidate" if cand_val is None else "baseline")
            )
            if allow_missing:
                checks.append({
                    "gate": gate_key,
                    "label": label,
                    "op": op,
                    "limit": limit,
                    "actual": None,
                    "candidate": cand_val,
                    "baseline": base_val,
                    "passed": True,
                    "skipped": True,
                    "reason": f"{label} is unmeasured in {missing_side} (skipped via allow_missing).",
                })
            else:
                reason = f"{label} is missing or unmeasured in {missing_side}."
                checks.append({
                    "gate": gate_key,
                    "label": label,
                    "op": op,
                    "limit": limit,
                    "actual": None,
                    "candidate": cand_val,
                    "baseline": base_val,
                    "passed": False,
                    "reason": reason,
                })
                failures.append(reason)
            continue

        delta_digits = max(6, fmt_digits)
        delta = round(cand_val - base_val, delta_digits)
        if mode == "regression":
            effective_limit = (-limit if limit > 0.0 else 0.0) if op == ">=" else limit
        else:
            effective_limit = limit

        passed = (delta <= effective_limit) if op == "<=" else (delta >= effective_limit)
        check_rec = {
            "gate": gate_key,
            "label": label,
            "op": op,
            "limit": effective_limit,
            "actual": delta,
            "candidate": cand_val,
            "baseline": base_val,
            "passed": passed,
        }
        if not passed:
            verb = "exceeded max delta" if op == "<=" else "fell below min delta"
            msg = (
                f"{label} delta {delta:+.{fmt_digits}f} "
                f"(candidate {cand_val:.{fmt_digits}f} vs baseline {base_val:.{fmt_digits}f}) "
                f"{verb} {effective_limit:+.{fmt_digits}f}"
            )
            check_rec["reason"] = msg
            failures.append(msg)
        checks.append(check_rec)

    return {"passed": not failures, "checks": checks, "failures": failures}


# ---------------------------------------------------------------------------
# Arm-vs-arm comparison & Markdown report formatting
# ---------------------------------------------------------------------------

def _diff(a: float | None, b: float | None, digits: int = 4) -> float | None:
    if a is None or b is None:
        return None
    return round(float(b) - float(a), digits)


def compare_reports(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    baseline_name: str | None = None,
    candidate_name: str | None = None,
) -> dict[str, Any]:
    """Compute structured metric deltas (`candidate - baseline`) between two benchmark reports."""
    b_sum = baseline.get("summary") or {}
    c_sum = candidate.get("summary") or {}
    b_slopes = baseline.get("slopes") or {}
    c_slopes = candidate.get("slopes") or {}

    summary_keys = (
        "mean_delta_e76",
        "max_delta_e76",
        "mean_lightness",
        "mean_saturation",
        "mean_crush16",
        "mean_crackle",
        "mean_vignette",
        "total_holds",
        "seam_freeze_count",
        "seam_flash_count",
        "stale_overlap_count",
        "max_boundary_frame_mae",
        "max_abs_luma_step",
        "max_overlap_mad",
        "max_chroma_step",
        "max_wb_shift",
        "seam_chroma_flag_count",
        "max_abs_vignette_step",
        "max_audio_rms_step_db",
        "max_audio_sample_jump",
        "max_audio_overlap_lag_ms",
        "min_audio_overlap_correlation",
        "max_phase_mean_delta",
        "max_phase_spread_delta",
        "max_motion_speed_ratio",
        "min_motion_speed_ratio",
        "motion_speed_flag_count",
        "post_guide_reset_count",
        "max_post_seam_jump_ratio",
        "localized_pop_count",
        "max_localized_pop_ratio",
    )
    six_digit_keys = {"mean_crackle", "max_overlap_mad", "max_audio_sample_jump", "max_phase_mean_delta", "max_phase_spread_delta"}
    five_digit_keys = {"max_abs_vignette_step"}
    summary_deltas = {
        k: _diff(
            b_sum.get(k),
            c_sum.get(k),
            6 if k in six_digit_keys else (5 if k in five_digit_keys else 4),
        )
        for k in summary_keys
    }
    slope_deltas = {
        k: _diff(b_slopes.get(k), c_slopes.get(k), 8 if k == "crackle" else 6)
        for k in ("delta_e76", "lightness", "texture", "crackle", "saturation", "crush16")
    }

    b_plugins = baseline.get("plugins") or {}
    c_plugins = candidate.get("plugins") or {}
    plugin_deltas: dict[str, float | None] = {}
    for pname in dict.fromkeys(list(b_plugins.keys()) + list(c_plugins.keys())):
        b_score = (b_plugins.get(pname) or {}).get("mean_score") if isinstance(b_plugins.get(pname), dict) else None
        c_score = (c_plugins.get(pname) or {}).get("mean_score") if isinstance(c_plugins.get(pname), dict) else None
        plugin_deltas[pname] = _diff(b_score, c_score, 6)

    b_by_seg = {s["segment"]: s for s in baseline.get("segments", [])}
    seg_deltas = []
    for seg in candidate.get("segments", []):
        ref = b_by_seg.get(seg["segment"])
        if ref is None:
            continue
        seg_deltas.append({
            "segment": seg["segment"],
            "delta_e76": _diff(ref["delta_e76"], seg["delta_e76"]),
            "lightness": _diff(ref["lab"]["L"], seg["lab"]["L"]),
            "saturation": _diff(ref["saturation"], seg["saturation"]),
            "crush16": _diff(ref["crush16"], seg["crush16"]),
            "crackle": _diff(ref["crackle"], seg["crackle"], 6),
            "vignette": _diff(ref["vignette"], seg["vignette"], 5),
        })

    return {
        "baseline": baseline_name or baseline.get("name") or "baseline",
        "candidate": candidate_name or candidate.get("name") or "candidate",
        "summary_deltas": summary_deltas,
        "slope_deltas": slope_deltas,
        "plugin_deltas": plugin_deltas,
        "segment_deltas": seg_deltas,
    }


def _fmt(value: float | int | None, fmt: str = ".2f", suffix: str = "", signed: bool = False) -> str:
    if value is None:
        return "—"
    prefix = "+" if signed and float(value) > 0 else ""
    return f"{prefix}{value:{fmt}}{suffix}"


def _fmt_pct(value: float | None, signed: bool = False) -> str:
    if value is None:
        return "—"
    pct = float(value) * 100.0
    prefix = "+" if signed and pct > 0 else ""
    return f"{prefix}{pct:.1f}%"


def format_markdown(report: dict[str, Any], *, comparison: dict[str, Any] | None = None) -> str:
    """Format a single-sequence benchmark report (with optional baseline diff) as Markdown."""
    name = report.get("name") or Path(report.get("folder", "")).name or "sequence"
    summary = report.get("summary") or {}
    slopes = report.get("slopes") or {}
    segments = report.get("segments") or []

    lines = [
        f"# Temporal Stability Report: `{name}`",
        "",
        "## Sequence Summary",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Segments | {summary.get('segment_count', 0)} |",
        f"| Evaluated Seams | {summary.get('evaluated_seam_count', 0)} |",
        f"| Mean ΔE76 | {_fmt(summary.get('mean_delta_e76'), '.3f')} |",
        f"| Max ΔE76 | {_fmt(summary.get('max_delta_e76'), '.3f')} |",
        f"| Mean L* | {_fmt(summary.get('mean_lightness'), '.2f')} |",
        f"| Mean Saturation | {_fmt(summary.get('mean_saturation'), '.3f')} |",
        f"| Mean Crush16 | {_fmt_pct(summary.get('mean_crush16'))} |",
        f"| Mean Crackle (×10³) | {_fmt(summary['mean_crackle'] * 1000 if summary.get('mean_crackle') is not None else None, '.3f')} |",
        f"| Mean Vignette | {_fmt(summary.get('mean_vignette'), '.4f')} |",
        f"| Total Holds | {summary.get('total_holds', 0)} |",
        f"| Seam Freezes / Flashes | {_fmt(summary.get('seam_freeze_count'), '.0f')} / {_fmt(summary.get('seam_flash_count'), '.0f')} |",
        f"| Post-Guide Resets / Localized Pops | {_fmt(summary.get('post_guide_reset_count'), '.0f')} / {_fmt(summary.get('localized_pop_count'), '.0f')} |",
        f"| Max Post-Seam Jump Ratio | {_fmt(summary.get('max_post_seam_jump_ratio'), '.3f')} |",
        f"| Max Localized Pop Ratio | {_fmt(summary.get('max_localized_pop_ratio'), '.3f')} |",
        f"| Max Boundary MAE | {_fmt(summary.get('max_boundary_frame_mae'), '.2f')} |",
        f"| Max \\|Seam L* Step\\| | {_fmt(summary.get('max_abs_luma_step'), '.2f')} |",
        f"| Max Chroma Step (Δa*b*) | {_fmt(summary.get('max_chroma_step'), '.2f')} |",
        f"| Max WB Shift | {_fmt(summary.get('max_wb_shift'), '.4f')} |",
        f"| Max Latent Overlap MAD | {_fmt(summary.get('max_overlap_mad'), '.5f')} |",
        f"| Max Phase Drift (mean / spread) | {_fmt(summary.get('max_phase_mean_delta'), '.5f')} / {_fmt(summary.get('max_phase_spread_delta'), '.5f')} |",
        f"| Max Audio \\|RMS Step\\| (dB) | {_fmt(summary.get('max_audio_rms_step_db'), '.2f')} |",
        f"| Max Audio Sample Jump | {_fmt(summary.get('max_audio_sample_jump'), '.5f')} |",
        f"| Max Audio \\|Overlap Lag\\| (ms) | {_fmt(summary.get('max_audio_overlap_lag_ms'), '.2f')} |",
        f"| Min Audio Overlap Corr | {_fmt(summary.get('min_audio_overlap_correlation'), '.4f')} |",
        f"| Motion Speed Ratio (min / max) | {_fmt(summary.get('min_motion_speed_ratio'), '.3f')} / {_fmt(summary.get('max_motion_speed_ratio'), '.3f')} |",
        "",
        "## Linear Drift Slopes (per segment)",
        "",
        "| Metric | Slope / Segment |",
        "|---|---:|",
        f"| ΔE76 | {_fmt(slopes.get('delta_e76'), '.4f', signed=True)} |",
        f"| Lightness (L*) | {_fmt(slopes.get('lightness'), '.4f', signed=True)} |",
        f"| Texture (2–8px) | {_fmt(slopes.get('texture'), '.5f', signed=True)} |",
        f"| Crackle | {_fmt(slopes.get('crackle'), '.6f', signed=True)} |",
        f"| Saturation | {_fmt(slopes.get('saturation'), '.5f', signed=True)} |",
        f"| Crush16 | {_fmt(slopes.get('crush16'), '.5f', signed=True)} |",
        "",
        "## Per-Segment Breakdown",
        "",
        "| Seg | L* | a* | b* | ΔE76 | Sat | Crush16 | Crk×10³ | Vig | Tex Ratio | bMAE | L* Step | Holds | Audio | Latent |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|---|",
    ]

    for seg_pos, seg in enumerate(segments):
        lab = seg["lab"]
        seam = seg.get("seam") or {}
        vj = seam.get("video_join") or {}
        aj = seam.get("audio_join") or {}
        lom = seam.get("latent_overlap_mismatch") or {}
        is_scene_cut = bool(seg.get("new_scene")) and seg_pos > 0
        is_unjoined_cut = (not is_scene_cut) and (seg.get("joined") is False) and seg_pos > 0
        if is_scene_cut:
            seg_label = f"{seg['segment']} (new scene)"
        elif is_unjoined_cut:
            seg_label = f"{seg['segment']} (cut)"
        else:
            seg_label = str(seg["segment"])
        tex_str = " / ".join(f"{r:.2f}" if r is not None else "n/a" for r in seg.get("texture_ratio", []))
        bmae = vj.get("boundary_frame_mae") if vj.get("status") == "ok" else None
        lstep = seam.get("adjacent_luma_step")
        audio_status = aj.get("status", "unavailable")
        latent_status = lom.get("status", "unavailable")
        if is_scene_cut:
            if audio_status == "unavailable":
                audio_status = "scene cut"
            if latent_status == "unavailable":
                latent_status = "scene cut"
        elif is_unjoined_cut:
            if audio_status == "unavailable":
                audio_status = "cut"
            if latent_status == "unavailable":
                latent_status = "cut"
        lines.append(
            f"| {seg_label} | {lab['L']:.2f} | {lab['a']:+.2f} | {lab['b']:+.2f} "
            f"| {seg['delta_e76']:.3f} | {seg['saturation']:.3f} | {_fmt_pct(seg['crush16'])} "
            f"| {seg['crackle'] * 1000:.3f} | {seg['vignette']:.4f} | {tex_str} "
            f"| {_fmt(bmae, '.2f')} | {_fmt(lstep, '.2f', signed=True)} | {len(seg.get('holds', []))} "
            f"| {audio_status} | {latent_status} |"
        )

    plugins = report.get("plugins")
    if plugins:
        lines.extend(["", "## Optional Plugins", "", "| Plugin | Status | Mean Score | Notes |", "|---|---|---:|---|"])
        for pname, pval in plugins.items():
            lines.append(
                f"| `{pname}` | {pval.get('status', 'unavailable')} "
                f"| {_fmt(pval.get('mean_score'), '.4f')} | {pval.get('reason', '')} |"
            )

    if comparison is not None:
        sd = comparison.get("summary_deltas") or {}
        sld = comparison.get("slope_deltas") or {}
        pd = comparison.get("plugin_deltas") or {}
        lines.extend([
            "",
            f"## Comparison vs `{comparison.get('baseline', 'baseline')}` (`candidate - baseline`)",
            "",
            "| Metric | Delta |",
            "|---|---:|",
            f"| Mean ΔE76 | {_fmt(sd.get('mean_delta_e76'), '.3f', signed=True)} |",
            f"| Max ΔE76 | {_fmt(sd.get('max_delta_e76'), '.3f', signed=True)} |",
            f"| Mean L* | {_fmt(sd.get('mean_lightness'), '.2f', signed=True)} |",
            f"| Mean Saturation | {_fmt(sd.get('mean_saturation'), '.3f', signed=True)} |",
            f"| Mean Crush16 | {_fmt_pct(sd.get('mean_crush16'), signed=True)} |",
            f"| Mean Crackle (×10³) | {_fmt(sd['mean_crackle'] * 1000 if sd.get('mean_crackle') is not None else None, '.3f', signed=True)} |",
            f"| Max Chroma Step (Δa*b*) | {_fmt(sd.get('max_chroma_step'), '.2f', signed=True)} |",
            f"| Max WB Shift | {_fmt(sd.get('max_wb_shift'), '.4f', signed=True)} |",
            f"| Max Audio \\|RMS Step\\| (dB) | {_fmt(sd.get('max_audio_rms_step_db'), '.2f', signed=True)} |",
            f"| Max Audio \\|Overlap Lag\\| (ms) | {_fmt(sd.get('max_audio_overlap_lag_ms'), '.2f', signed=True)} |",
            f"| Max Phase Drift (mean) | {_fmt(sd.get('max_phase_mean_delta'), '.5f', signed=True)} |",
            f"| Max Motion Speed Ratio | {_fmt(sd.get('max_motion_speed_ratio'), '.3f', signed=True)} |",
            f"| Post-Guide Resets | {_fmt(sd.get('post_guide_reset_count'), '.0f', signed=True)} |",
            f"| Max Post-Seam Jump Ratio | {_fmt(sd.get('max_post_seam_jump_ratio'), '.3f', signed=True)} |",
            f"| Localized Pops | {_fmt(sd.get('localized_pop_count'), '.0f', signed=True)} |",
            f"| Max Localized Pop Ratio | {_fmt(sd.get('max_localized_pop_ratio'), '.3f', signed=True)} |",
            f"| ΔE76 Slope | {_fmt(sld.get('delta_e76'), '.4f', signed=True)} |",
            f"| L* Slope | {_fmt(sld.get('lightness'), '.4f', signed=True)} |",
            f"| Crackle Slope | {_fmt(sld.get('crackle'), '.6f', signed=True)} |",
        ])
        for pname, pdelta in pd.items():
            lines.append(f"| Plugin `{pname}` | {_fmt(pdelta, '.4f', signed=True)} |")

    gates = report.get("gates")
    if isinstance(gates, dict):
        status_word = "PASSED" if gates.get("passed") else "FAILED"
        lines.extend(["", f"## Gates ({status_word})", "", "| Gate | Actual | Limit | Status | Notes |", "|---|---:|---:|---|---|"])
        for chk in gates.get("checks") or []:
            chk_status = "SKIP" if chk.get("skipped") else ("PASS" if chk.get("passed") else "FAIL")
            op_str = f"{chk.get('op', '<=')} " if chk.get("op") else ""
            gate_name = str(chk.get("gate") or "")
            spec = _resolve_gate_spec(gate_name)
            if spec is None and gate_name.startswith("regression:"):
                raw_key = gate_name[len("regression:"):]
                spec = _resolve_gate_spec(raw_key)
                if spec is None:
                    target = _resolve_metric_target(raw_key)
                    val_fmt = f".{_gate_precision(target[0], target[1])}f" if target is not None else ".4f"
                else:
                    val_fmt = f".{_gate_precision(spec[1], spec[2])}f"
            elif spec is not None:
                val_fmt = f".{_gate_precision(spec[1], spec[2])}f"
            else:
                val_fmt = ".4f"
            lines.append(
                f"| `{gate_name}` | {_fmt(chk.get('actual'), val_fmt)} "
                f"| {op_str}{_fmt(chk.get('limit'), val_fmt)} | {chk_status} | {chk.get('reason', '')} |"
            )

    return "\n".join(lines) + "\n"


def format_arms_markdown(
    arm_reports: dict[str, dict[str, Any] | None],
    *,
    scenario: str | None = None,
    baseline: str | None = None,
    arm_meta: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Render a side-by-side Markdown comparison report across smoke arms with deltas vs baseline."""
    arm_names = list(arm_reports.keys())
    if not arm_names:
        return "# Smoke Benchmark Comparison\n\nNo arms evaluated.\n"

    base_name = baseline if baseline in arm_reports else arm_names[0]
    base_report = arm_reports.get(base_name)
    title = f"# Smoke Benchmark Comparison — `{scenario}`" if scenario else "# Smoke Benchmark Comparison"

    lines = [
        title,
        "",
        f"Baseline arm: `{base_name}`",
        "",
        "## Arm Summary",
        "",
        "| Arm | Mean ΔE76 | Max ΔE76 | Mean L* | Sat | Crush16 | Crk×10³ | ΔE76 Slope | L* Slope | Holds | Freezes | Resets | Max Jump | Pops | Max Pop | Max bMAE |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for name in arm_names:
        rep = arm_reports.get(name)
        if not rep:
            lines.append(f"| `{name}` | — | — | — | — | — | — | — | — | — | — | — | — | — | — | — |")
            continue
        s = rep.get("summary") or {}
        sl = rep.get("slopes") or {}
        crk = s["mean_crackle"] * 1000 if s.get("mean_crackle") is not None else None
        lines.append(
            f"| `{name}` | {_fmt(s.get('mean_delta_e76'), '.3f')} | {_fmt(s.get('max_delta_e76'), '.3f')} "
            f"| {_fmt(s.get('mean_lightness'), '.2f')} | {_fmt(s.get('mean_saturation'), '.3f')} "
            f"| {_fmt_pct(s.get('mean_crush16'))} | {_fmt(crk, '.3f')} "
            f"| {_fmt(sl.get('delta_e76'), '.4f', signed=True)} | {_fmt(sl.get('lightness'), '.4f', signed=True)} "
            f"| {s.get('total_holds', 0)} | {_fmt(s.get('seam_freeze_count'), '.0f')} "
            f"| {_fmt(s.get('post_guide_reset_count'), '.0f')} | {_fmt(s.get('max_post_seam_jump_ratio'), '.3f')} "
            f"| {_fmt(s.get('localized_pop_count'), '.0f')} | {_fmt(s.get('max_localized_pop_ratio'), '.3f')} "
            f"| {_fmt(s.get('max_boundary_frame_mae'), '.2f')} |"
        )

    if base_report is not None and len(arm_names) >= 2:
        lines.extend([
            "",
            f"## Deltas vs `{base_name}` (`arm - {base_name}`)",
            "",
            "| Arm | Δ Mean ΔE76 | Δ Max ΔE76 | Δ L* | Δ Sat | Δ Crush16 | Δ Crk×10³ | Δ ΔE76 Slope | Δ L* Slope | Δ Resets | Δ Max Jump | Δ Pops | Δ Max Pop |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])
        for name in arm_names:
            if name == base_name:
                continue
            rep = arm_reports.get(name)
            if not rep:
                lines.append(f"| `{name}` | — | — | — | — | — | — | — | — | — | — | — | — |")
                continue
            diff = compare_reports(base_report, rep, baseline_name=base_name, candidate_name=name)
            sd = diff["summary_deltas"]
            sld = diff["slope_deltas"]
            d_crk = sd["mean_crackle"] * 1000 if sd.get("mean_crackle") is not None else None
            lines.append(
                f"| `{name}` | {_fmt(sd.get('mean_delta_e76'), '.3f', signed=True)} "
                f"| {_fmt(sd.get('max_delta_e76'), '.3f', signed=True)} "
                f"| {_fmt(sd.get('mean_lightness'), '.2f', signed=True)} "
                f"| {_fmt(sd.get('mean_saturation'), '.3f', signed=True)} "
                f"| {_fmt_pct(sd.get('mean_crush16'), signed=True)} "
                f"| {_fmt(d_crk, '.3f', signed=True)} "
                f"| {_fmt(sld.get('delta_e76'), '.4f', signed=True)} "
                f"| {_fmt(sld.get('lightness'), '.4f', signed=True)} "
                f"| {_fmt(sd.get('post_guide_reset_count'), '.0f', signed=True)} "
                f"| {_fmt(sd.get('max_post_seam_jump_ratio'), '.3f', signed=True)} "
                f"| {_fmt(sd.get('localized_pop_count'), '.0f', signed=True)} "
                f"| {_fmt(sd.get('max_localized_pop_ratio'), '.3f', signed=True)} |"
            )

        all_plugins = list(
            dict.fromkeys(
                pname
                for rep in arm_reports.values()
                if isinstance(rep, dict)
                for pname in (rep.get("plugins") or {}).keys()
            )
        )
        if all_plugins:
            lines.extend([
                "",
                f"## Plugin Deltas vs `{base_name}` (`arm - {base_name}`)",
                "",
                "| Arm | " + " | ".join(f"Δ `{p}`" for p in all_plugins) + " |",
                "|---|" + "|".join("---:" for _ in all_plugins) + "|",
            ])
            for name in arm_names:
                if name == base_name:
                    continue
                rep = arm_reports.get(name)
                if not rep:
                    lines.append(f"| `{name}` | " + " | ".join("—" for _ in all_plugins) + " |")
                    continue
                diff = compare_reports(base_report, rep, baseline_name=base_name, candidate_name=name)
                pdeltas = diff.get("plugin_deltas") or {}
                lines.append(
                    f"| `{name}` | "
                    + " | ".join(_fmt(pdeltas.get(p), ".4f", signed=True) for p in all_plugins)
                    + " |"
                )

    if arm_meta:
        lines.extend([
            "",
            "## Run Timing & Media Metadata",
            "",
            "| Arm | Runs | Total Sec | Duration | Frames | Audio |",
            "|---|---:|---:|---:|---:|---|",
        ])
        for name in arm_names:
            meta = arm_meta.get(name) or {}
            runs = meta.get("runs") or []
            total_sec = sum(float(r.get("seconds") or 0.0) for r in runs)
            pr = meta.get("probe") or {}
            audio = "yes" if pr.get("audio") else ("no" if "audio" in pr else "—")
            lines.append(
                f"| `{name}` | {len(runs)} | {total_sec:.1f}s "
                f"| {_fmt(pr.get('duration'), '.2f', 's')} | {pr.get('frames', '—')} | {audio} |"
            )

    return "\n".join(lines) + "\n"
