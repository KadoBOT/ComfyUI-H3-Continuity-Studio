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
    _PLUGIN_REGISTRY[key] = {"fn": fn, "description": str(description)}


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

    prev_ctx = int(prev_entry.get("context_frames") or 0)
    curr_ctx = int(entry.get("context_frames") or 0)
    prev_play_start = timing.sample_at_frame(prev_ctx, sr) if prev_ctx > 0 else 0
    curr_play_start = timing.sample_at_frame(curr_ctx, sr) if curr_ctx > 0 else 0
    before_played = prev_np[:, prev_play_start:] if prev_play_start < prev_np.shape[-1] else prev_np
    after_played = curr_np[:, curr_play_start:] if curr_play_start < curr_np.shape[-1] else curr_np

    aj = seam_checks.audio_join(before_played, after_played, sr)

    if curr_ctx <= 0 or entry.get("carried_audio") is False:
        ol = _unavailable_overlap_lag("Segment does not carry audio overlap from the previous segment.")
    else:
        overlap_samples = timing.sample_at_frame(curr_ctx, sr)
        ref = prev_np[:, max(0, prev_np.shape[-1] - overlap_samples):]
        rep = curr_np[:, :overlap_samples]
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


def _summarize_segments(segments: list[dict[str, Any]], slopes: dict[str, float | None]) -> dict[str, Any]:
    if not segments:
        return {
            "segment_count": 0,
            "mean_delta_e76": None,
            "max_delta_e76": None,
            "mean_lightness": None,
            "mean_saturation": None,
            "mean_crush16": None,
            "mean_crackle": None,
            "mean_vignette": None,
            "total_holds": 0,
            "seam_freeze_count": 0,
            "seam_flash_count": 0,
            "stale_overlap_count": 0,
            "max_boundary_frame_mae": None,
            "max_abs_luma_step": None,
            "max_overlap_mad": None,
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
    freeze_count = 0
    flash_count = 0
    stale_count = 0
    bmaes: list[float] = []
    lsteps: list[float] = []
    mads: list[float] = []

    for s in segments:
        seam = s.get("seam") or {}
        sf = seam.get("seam_freeze")
        vj = seam.get("video_join") or {}
        if (isinstance(sf, dict) and sf.get("frozen")) or vj.get("seam_freeze"):
            freeze_count += 1
        if vj.get("seam_flash"):
            flash_count += 1
        if vj.get("status") == "ok" and vj.get("boundary_frame_mae") is not None:
            bmaes.append(float(vj["boundary_frame_mae"]))
        adj = seam.get("adjacent_luma_step")
        if adj is not None:
            lsteps.append(abs(float(adj)))
        lom = seam.get("latent_overlap_mismatch") or {}
        if lom.get("stale"):
            stale_count += 1
        if lom.get("status") == "ok" and lom.get("overlap_mad") is not None:
            mads.append(float(lom["overlap_mad"]))

    return {
        "segment_count": len(segments),
        "mean_delta_e76": round(float(np.mean(de_pool)), 4),
        "max_delta_e76": round(float(np.max(des)), 4),
        "mean_lightness": round(float(np.mean(lumas)), 4),
        "mean_saturation": round(float(np.mean(sats)), 4),
        "mean_crush16": round(float(np.mean(crushes)), 4),
        "mean_crackle": round(float(np.mean(crackles)), 6),
        "mean_vignette": round(float(np.mean(vignettes)), 4),
        "total_holds": int(total_holds),
        "seam_freeze_count": int(freeze_count),
        "seam_flash_count": int(flash_count),
        "stale_overlap_count": int(stale_count),
        "max_boundary_frame_mae": round(max(bmaes), 4) if bmaes else None,
        "max_abs_luma_step": round(max(lsteps), 4) if lsteps else None,
        "max_overlap_mad": round(max(mads), 6) if mads else None,
        "slopes": slopes,
    }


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

        if anchor_lab is None or _is_new_scene(entry):
            anchor_index = seg_idx
            anchor_lab = lab
            anchor_tex = tex
            anchor_sample = list(sample)

        de = delta_e76(lab, anchor_lab)
        tex_ratio = [round(float(v / b), 3) if b > 0 else None for v, b in zip(tex, anchor_tex)]
        words = check_frames.drift_words(lab, anchor_lab, tex, anchor_tex)

        joined = bool(entry.get("context_frames")) and prev_tail is not None and len(prev_tail) > 0
        hold_frames = ([prev_tail[-1]] if joined else []) + frames
        found_holds = check_frames.holds(hold_frames) if hold_frames else []
        hold_recs = check_frames.hold_records(found_holds, joined)

        sampled_fps = float(timing.FPS)
        side_cap = max(12, round(4 * max(1.0, sampled_fps / timing.FPS)))
        curr_head = frames[:side_cap]
        curr_tail = frames[-side_cap:]

        if prev_entry is None or prev_tail is None:
            no_prev = "First segment has no predecessor."
            seam_block: dict[str, Any] = {
                "vignette_step": None,
                "adjacent_luma_step": None,
                "seam_freeze": None,
                "motion_speed_ratio": None,
                "video_join": (
                    seam_checks._unavailable_video(no_prev)
                    if seam_checks is not None
                    else {"status": "unavailable", "reason": no_prev}
                ),
                "audio_join": _unavailable_audio_join(no_prev),
                "overlap_lag": _unavailable_overlap_lag(no_prev),
                "phase_drift": _unavailable_phase_drift(no_prev),
                "latent_overlap_mismatch": _unavailable_latent_overlap(no_prev),
            }
        else:
            v_step = check_frames.vignette_step(prev_tail, curr_head)
            l_step = check_frames.adjacent_luma_step(prev_tail, curr_head, fps=sampled_fps)
            s_freeze = check_frames.seam_freeze(prev_tail, curr_head, before_fps=prev_fps, after_fps=sampled_fps)
            m_ratio = check_frames.motion_speed_ratio(prev_tail, curr_head, before_fps=prev_fps, after_fps=sampled_fps)
            if seam_checks is not None:
                v_join = seam_checks.video_join(prev_tail, curr_head, fps=sampled_fps)
            else:
                v_join = {"status": "unavailable", "reason": "seam_checks module unavailable."}
            a_join, o_lag = _evaluate_audio_seams(folder_path, prev_entry, entry)
            p_drift, l_mismatch = _evaluate_latent_seams(folder_path, prev_entry, entry)
            seam_block = {
                "vignette_step": round(float(v_step), 5),
                "adjacent_luma_step": round(float(l_step), 4),
                "seam_freeze": s_freeze,
                "motion_speed_ratio": m_ratio,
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

    slopes = {
        "delta_e76": _round_or_none(linear_slope([r["delta_e76"] for r in rows]), 6),
        "lightness": _round_or_none(linear_slope([r["lab"]["L"] for r in rows]), 6),
        "texture": _round_or_none(linear_slope([r["texture"][0] for r in rows]), 6),
        "crackle": _round_or_none(linear_slope([r["crackle"] for r in rows]), 8),
        "saturation": _round_or_none(linear_slope([r["saturation"] for r in rows]), 6),
        "crush16": _round_or_none(linear_slope([r["crush16"] for r in rows]), 6),
    }

    plugin_summary: dict[str, dict[str, Any]] = {}
    if resolved_plugins:
        for name in resolved_plugins:
            statuses = [r["plugins"][name]["status"] for r in rows if "plugins" in r and name in r["plugins"]]
            scores = [
                float(r["plugins"][name]["score"])
                for r in rows
                if "plugins" in r
                and name in r["plugins"]
                and r["plugins"][name].get("status") == "ok"
                and isinstance(r["plugins"][name].get("score"), (int, float))
            ]
            if scores:
                plugin_summary[name] = {
                    "status": "ok",
                    "mean_score": round(float(np.mean(scores)), 6),
                    "min_score": round(float(np.min(scores)), 6),
                    "max_score": round(float(np.max(scores)), 6),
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
        "slopes": slopes,
        "summary": _summarize_segments(rows, slopes),
    }
    if resolved_plugins:
        report["plugins"] = plugin_summary
    return report


# ---------------------------------------------------------------------------
# Threshold gates
# ---------------------------------------------------------------------------

def evaluate_gates(report: dict[str, Any], thresholds: dict[str, float] | None) -> dict[str, Any]:
    """Evaluate optional scalar threshold gates against a benchmark report."""
    if not thresholds:
        return {"passed": True, "checks": [], "failures": []}

    summary = report.get("summary") or {}
    mapping = {
        "max_delta_e": ("max_delta_e76", "Max ΔE76"),
        "max_mean_delta_e": ("mean_delta_e76", "Mean ΔE76"),
        "max_crackle": ("mean_crackle", "Mean crackle"),
        "max_crush16": ("mean_crush16", "Mean crush16"),
        "max_seam_luma_step": ("max_abs_luma_step", "Max |seam L* step|"),
        "max_overlap_mad": ("max_overlap_mad", "Max latent overlap MAD"),
    }

    checks: list[dict[str, Any]] = []
    failures: list[str] = []
    for key, limit in thresholds.items():
        if limit is None:
            continue
        summary_key, label = mapping.get(key, (key, key))
        actual = summary.get(summary_key)
        if actual is None:
            checks.append({"gate": key, "label": label, "limit": float(limit), "actual": None, "passed": True})
            continue
        passed = float(actual) <= float(limit)
        checks.append({
            "gate": key,
            "label": label,
            "limit": float(limit),
            "actual": float(actual),
            "passed": passed,
        })
        if not passed:
            failures.append(f"{label} {float(actual):.4f} exceeded limit {float(limit):.4f}")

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
    )
    summary_deltas = {k: _diff(b_sum.get(k), c_sum.get(k), 6 if "crackle" in k or "mad" in k else 4) for k in summary_keys}
    slope_deltas = {
        k: _diff(b_slopes.get(k), c_slopes.get(k), 8 if k == "crackle" else 6)
        for k in ("delta_e76", "lightness", "texture", "crackle", "saturation", "crush16")
    }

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
        f"| Mean ΔE76 | {_fmt(summary.get('mean_delta_e76'), '.3f')} |",
        f"| Max ΔE76 | {_fmt(summary.get('max_delta_e76'), '.3f')} |",
        f"| Mean L* | {_fmt(summary.get('mean_lightness'), '.2f')} |",
        f"| Mean Saturation | {_fmt(summary.get('mean_saturation'), '.3f')} |",
        f"| Mean Crush16 | {_fmt_pct(summary.get('mean_crush16'))} |",
        f"| Mean Crackle (×10³) | {_fmt(summary['mean_crackle'] * 1000 if summary.get('mean_crackle') is not None else None, '.3f')} |",
        f"| Mean Vignette | {_fmt(summary.get('mean_vignette'), '.4f')} |",
        f"| Total Holds | {summary.get('total_holds', 0)} |",
        f"| Seam Freezes / Flashes | {summary.get('seam_freeze_count', 0)} / {summary.get('seam_flash_count', 0)} |",
        f"| Max Boundary MAE | {_fmt(summary.get('max_boundary_frame_mae'), '.2f')} |",
        f"| Max \\|Seam L* Step\\| | {_fmt(summary.get('max_abs_luma_step'), '.2f')} |",
        f"| Max Latent Overlap MAD | {_fmt(summary.get('max_overlap_mad'), '.5f')} |",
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

    for seg in segments:
        lab = seg["lab"]
        seam = seg.get("seam") or {}
        vj = seam.get("video_join") or {}
        aj = seam.get("audio_join") or {}
        lom = seam.get("latent_overlap_mismatch") or {}
        tex_str = " / ".join(f"{r:.2f}" if r is not None else "n/a" for r in seg.get("texture_ratio", []))
        bmae = vj.get("boundary_frame_mae") if vj.get("status") == "ok" else None
        lstep = seam.get("adjacent_luma_step")
        audio_status = aj.get("status", "unavailable")
        latent_status = lom.get("status", "unavailable")
        lines.append(
            f"| {seg['segment']} | {lab['L']:.2f} | {lab['a']:+.2f} | {lab['b']:+.2f} "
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
            f"| ΔE76 Slope | {_fmt(sld.get('delta_e76'), '.4f', signed=True)} |",
            f"| L* Slope | {_fmt(sld.get('lightness'), '.4f', signed=True)} |",
            f"| Crackle Slope | {_fmt(sld.get('crackle'), '.6f', signed=True)} |",
        ])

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
        "| Arm | Mean ΔE76 | Max ΔE76 | Mean L* | Sat | Crush16 | Crk×10³ | ΔE76 Slope | L* Slope | Holds | Freezes | Max bMAE |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for name in arm_names:
        rep = arm_reports.get(name)
        if not rep:
            lines.append(f"| `{name}` | — | — | — | — | — | — | — | — | — | — | — |")
            continue
        s = rep.get("summary") or {}
        sl = rep.get("slopes") or {}
        crk = s["mean_crackle"] * 1000 if s.get("mean_crackle") is not None else None
        lines.append(
            f"| `{name}` | {_fmt(s.get('mean_delta_e76'), '.3f')} | {_fmt(s.get('max_delta_e76'), '.3f')} "
            f"| {_fmt(s.get('mean_lightness'), '.2f')} | {_fmt(s.get('mean_saturation'), '.3f')} "
            f"| {_fmt_pct(s.get('mean_crush16'))} | {_fmt(crk, '.3f')} "
            f"| {_fmt(sl.get('delta_e76'), '.4f', signed=True)} | {_fmt(sl.get('lightness'), '.4f', signed=True)} "
            f"| {s.get('total_holds', 0)} | {s.get('seam_freeze_count', 0)} "
            f"| {_fmt(s.get('max_boundary_frame_mae'), '.2f')} |"
        )

    if base_report is not None and len(arm_names) >= 2:
        lines.extend([
            "",
            f"## Deltas vs `{base_name}` (`arm - {base_name}`)",
            "",
            "| Arm | Δ Mean ΔE76 | Δ Max ΔE76 | Δ L* | Δ Sat | Δ Crush16 | Δ Crk×10³ | Δ ΔE76 Slope | Δ L* Slope |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])
        for name in arm_names:
            if name == base_name:
                continue
            rep = arm_reports.get(name)
            if not rep:
                lines.append(f"| `{name}` | — | — | — | — | — | — | — | — |")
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
                f"| {_fmt(sld.get('lightness'), '.4f', signed=True)} |"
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
