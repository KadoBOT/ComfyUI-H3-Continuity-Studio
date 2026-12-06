"""Body & dance pose extraction (DWPose / fallback), 16->24fps CFR normalization, 17f guide selection, and imported-videos-1 ingest."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image, ImageDraw

from .tiers import has_module

FPS = 24.0
GRID = 17


def _safe_name(name: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "default").strip()).strip("._")
    return clean or "default"


def pose_cache_dir(sequence_name: str = "default") -> Path | None:
    try:
        import folder_paths
        root = Path(folder_paths.get_output_directory())
    except Exception:
        return None
    return root / "h3_sequences" / _safe_name(sequence_name) / "mv_cache" / "pose"


def previews_dir() -> Path | None:
    try:
        import folder_paths
        root = Path(folder_paths.get_output_directory())
    except Exception:
        return None
    return root / "h3_previews"


def _snap32(v: int) -> int:
    return max(32, int(round(int(v) / 32.0)) * 32)


def normalize_fps_to_24(
    images: torch.Tensor,
    *,
    src_fps: float = 16.0,
    mode: str = "blend",
    align_32px: bool = True,
) -> tuple[torch.Tensor, dict]:
    """Convert `[T, H, W, C]` video frames from `src_fps` (e.g. 16 fps Wan-Animate) to 24 fps CFR.

    `mode='blend'` performs smooth linear phase interpolation (eliminating 2:3 frame-duplication judder);
    `mode='nearest'` uses nearest-neighbor resampling.
    """
    if not isinstance(images, torch.Tensor) or images.ndim != 4:
        raise ValueError("H3MV FPSNormalize24: expected [T, H, W, C] image batch tensor")
    src_fps = float(src_fps)
    if not math.isfinite(src_fps) or src_fps <= 0:
        raise ValueError("H3MV FPSNormalize24: src_fps must be positive")
    if mode not in ("blend", "nearest"):
        raise ValueError("H3MV FPSNormalize24: mode must be 'blend' or 'nearest'")

    frames = images.detach().float().cpu().clamp(0.0, 1.0)
    t_in, h_in, w_in, c = frames.shape
    if t_in == 0:
        raise ValueError("H3MV FPSNormalize24: image batch is empty")

    if abs(src_fps - FPS) < 1e-3 or t_in == 1:
        out = frames
    else:
        t_out = max(1, int(round(t_in * FPS / src_fps)))
        if t_out == 1:
            out = frames[:1]
        else:
            # Map output frame timestamps cleanly across [0, t_in - 1]
            positions = torch.linspace(0.0, float(t_in - 1), steps=t_out, dtype=torch.float32)
            if mode == "nearest":
                idx = positions.round().long().clamp(0, t_in - 1)
                out = frames[idx]
            else:
                lo = positions.floor().long().clamp(0, t_in - 1)
                hi = (lo + 1).clamp(0, t_in - 1)
                alpha = (positions - lo.float()).view(t_out, 1, 1, 1)
                out = frames[lo] * (1.0 - alpha) + frames[hi] * alpha

    h_out, w_out = h_in, w_in
    if align_32px and (h_in % 32 != 0 or w_in % 32 != 0):
        h_out, w_out = _snap32(h_in), _snap32(w_in)
        nchw = out.permute(0, 3, 1, 2)
        nchw = F.interpolate(nchw, size=(h_out, w_out), mode="bilinear", align_corners=False)
        out = nchw.permute(0, 2, 3, 1).clamp(0.0, 1.0)

    info = {
        "src_fps": src_fps,
        "target_fps": FPS,
        "input_frames": int(t_in),
        "output_frames": int(out.shape[0]),
        "width": int(w_out),
        "height": int(h_out),
        "mode": mode,
        "aligned_32px": bool(w_out % 32 == 0 and h_out % 32 == 0),
    }
    return out.contiguous(), info


def select_keyframe_indices(frame_count: int, step: int = GRID) -> list[int]:
    """Select H3 17-frame-grid-aligned keyframe indices `[0, 17, 34, ..., last]`."""
    n = max(1, int(frame_count))
    step = max(1, int(step))
    indices = list(range(0, n, step))
    if indices[-1] != n - 1:
        indices.append(n - 1)
    return indices


def _render_kinematic_skeleton(frame_np: np.ndarray) -> tuple[np.ndarray, dict]:
    """Zero-weight deterministic OpenPose/DWPose-style skeleton extraction from foreground subject geometry."""
    h, w = frame_np.shape[:2]
    gray = frame_np.mean(axis=-1)
    bg = float(np.median(np.concatenate([gray[0, :], gray[-1, :], gray[:, 0], gray[:, -1]])))
    diff = np.abs(gray - bg)
    thresh = max(0.06, float(diff.max()) * 0.25)
    ys, xs = np.where(diff >= thresh)

    if len(xs) >= 16:
        x0, x1 = int(xs.min()), int(xs.max())
        y0, y1 = int(ys.min()), int(ys.max())
        cx = float(xs.mean())
    else:
        x0, x1 = int(w * 0.35), int(w * 0.65)
        y0, y1 = int(h * 0.15), int(h * 0.90)
        cx = w * 0.5

    bh = max(16.0, float(y1 - y0))
    bw = max(12.0, float(x1 - x0))
    shoulder_w = min(bw * 0.42, bh * 0.22)
    hip_w = shoulder_w * 0.72

    pts = {
        "nose": (cx, y0 + bh * 0.10),
        "neck": (cx, y0 + bh * 0.22),
        "r_shoulder": (cx - shoulder_w, y0 + bh * 0.24),
        "l_shoulder": (cx + shoulder_w, y0 + bh * 0.24),
        "r_elbow": (cx - shoulder_w * 1.35, y0 + bh * 0.42),
        "l_elbow": (cx + shoulder_w * 1.35, y0 + bh * 0.42),
        "r_wrist": (cx - shoulder_w * 1.50, y0 + bh * 0.56),
        "l_wrist": (cx + shoulder_w * 1.50, y0 + bh * 0.56),
        "r_hip": (cx - hip_w, y0 + bh * 0.55),
        "l_hip": (cx + hip_w, y0 + bh * 0.55),
        "r_knee": (cx - hip_w * 1.05, y0 + bh * 0.76),
        "l_knee": (cx + hip_w * 1.05, y0 + bh * 0.76),
        "r_ankle": (cx - hip_w * 1.10, y0 + bh * 0.95),
        "l_ankle": (cx + hip_w * 1.10, y0 + bh * 0.95),
    }

    canvas = Image.new("RGB", (w, h), (0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    stroke = max(2, int(round(min(h, w) / 140)))
    limbs = [
        ("nose", "neck", (255, 0, 85)),
        ("neck", "r_shoulder", (255, 85, 0)),
        ("r_shoulder", "r_elbow", (255, 170, 0)),
        ("r_elbow", "r_wrist", (255, 255, 0)),
        ("neck", "l_shoulder", (85, 255, 0)),
        ("l_shoulder", "l_elbow", (0, 255, 85)),
        ("l_elbow", "l_wrist", (0, 255, 170)),
        ("neck", "r_hip", (0, 170, 255)),
        ("r_hip", "r_knee", (0, 85, 255)),
        ("r_knee", "r_ankle", (85, 0, 255)),
        ("neck", "l_hip", (170, 0, 255)),
        ("l_hip", "l_knee", (255, 0, 255)),
        ("l_knee", "l_ankle", (255, 0, 170)),
    ]
    for a, b, color in limbs:
        draw.line([pts[a], pts[b]], fill=color, width=stroke)
    r = max(2, stroke)
    for px, py in pts.values():
        draw.ellipse([px - r, py - r, px + r, py + r], fill=(255, 255, 255))

    arr = np.asarray(canvas, dtype=np.float32) / 255.0
    summary = {"centroid_x": round(cx / max(1, w), 4), "bbox": [x0, y0, x1, y1], "joints": len(pts)}
    return arr, summary


def extract_pose_sequence(
    images: torch.Tensor,
    *,
    src_fps: float = 24.0,
    normalize_to_24fps: bool = True,
    keyframe_step: int = GRID,
    backend: str = "auto",
    cache_dir: str | os.PathLike | None = None,
) -> dict:
    """Extract a 24 fps pose skeleton sequence and 17f-aligned keyframe stills."""
    if normalize_to_24fps:
        frames, norm_info = normalize_fps_to_24(images, src_fps=src_fps, mode="blend", align_32px=True)
    else:
        frames = images.detach().float().cpu().clamp(0.0, 1.0)
        norm_info = {
            "src_fps": float(src_fps),
            "target_fps": float(src_fps),
            "input_frames": int(frames.shape[0]),
            "output_frames": int(frames.shape[0]),
            "width": int(frames.shape[2]),
            "height": int(frames.shape[1]),
            "mode": "passthrough",
            "aligned_32px": bool(frames.shape[2] % 32 == 0 and frames.shape[1] % 32 == 0),
        }

    resolved = backend
    if backend == "auto":
        resolved = "dwpose" if has_module("controlnet_aux") else "kinematic_fallback"
    elif backend == "dwpose" and not has_module("controlnet_aux"):
        raise RuntimeError("H3MV DWPoseExtractor: backend='dwpose' requires installing `controlnet_aux`")
    elif backend not in ("dwpose", "kinematic_fallback"):
        raise ValueError(f"H3MV DWPoseExtractor: unsupported backend {backend!r}")

    t_count, height, width, _ = frames.shape
    keyframe_indices = select_keyframe_indices(t_count, step=keyframe_step)

    h = hashlib.sha256(f"{tuple(frames.shape)}:{resolved}:{keyframe_step}".encode("utf-8"))
    h.update(frames.numpy().tobytes())
    digest = h.hexdigest()

    cache_file = Path(cache_dir) / f"pose_{digest}.pt" if cache_dir else None
    if cache_file is not None and cache_file.is_file():
        cached = torch.load(cache_file, map_location="cpu", weights_only=True)
        pose_tensor = cached["pose_images"]
        return {
            "pose_images": pose_tensor,
            "keyframe_poses": pose_tensor[keyframe_indices],
            "keyframe_indices": keyframe_indices,
            "metadata": {
                **norm_info,
                "backend": resolved,
                "keyframe_indices": keyframe_indices,
                "digest": digest,
                "cached": True,
            },
        }

    rendered = []
    summaries = []
    if resolved == "dwpose":
        from controlnet_aux import DWposeDetector
        detector = DWposeDetector()
        for idx in range(t_count):
            pil_in = Image.fromarray((frames[idx].numpy() * 255.0).clip(0, 255).astype(np.uint8))
            pil_out = detector(pil_in, output_type="pil").resize((width, height))
            rendered.append(np.asarray(pil_out, dtype=np.float32) / 255.0)
            summaries.append({"frame": idx, "backend": "dwpose"})
    else:
        np_frames = frames.numpy()
        for idx in range(t_count):
            skel, summary = _render_kinematic_skeleton(np_frames[idx])
            rendered.append(skel)
            summaries.append({"frame": idx, **summary})

    pose_tensor = torch.from_numpy(np.stack(rendered, axis=0)).float().contiguous()
    if cache_file is not None:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(".pt.tmp")
        torch.save({"pose_images": pose_tensor, "keyframe_indices": keyframe_indices}, tmp)
        os.replace(tmp, cache_file)

    return {
        "pose_images": pose_tensor,
        "keyframe_poses": pose_tensor[keyframe_indices],
        "keyframe_indices": keyframe_indices,
        "metadata": {
            **norm_info,
            "backend": resolved,
            "keyframe_indices": keyframe_indices,
            "digest": digest,
            "cached": False,
            "frames_summary_count": len(summaries),
        },
    }


def write_cfr_mp4(images: torch.Tensor, output_path: str | os.PathLike, fps: int = 24) -> str:
    """Write float32 `[T, H, W, 3]` tensor to a clean CFR H.264 MP4 via PyAV."""
    frames = images.detach().float().cpu().clamp(0.0, 1.0)
    t_count, h, w, _ = frames.shape
    out = str(output_path)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with av.open(out, mode="w") as container:
        stream = container.add_stream("libx264", rate=int(fps))
        stream.width = int(w)
        stream.height = int(h)
        stream.pix_fmt = "yuv420p"
        stream.options = {"crf": "16", "preset": "fast", "bf": "0"}
        for idx in range(t_count):
            rgb = (frames[idx].numpy() * 255.0).round().clip(0, 255).astype(np.uint8)
            frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            frame.pts = idx
            frame.time_base = Fraction(1, int(fps))
            for pkt in stream.encode(frame):
                container.mux(pkt)
        for pkt in stream.encode():
            container.mux(pkt)
    return out


def export_pose_guides(
    keyframe_poses: torch.Tensor,
    keyframe_indices: list[int],
    *,
    box_id: str = "b001",
    output_dir: str | os.PathLike | None = None,
) -> dict:
    """Save 17f-aligned pose keyframe PNGs into `output/h3_previews/` for `H3C_Timeline` AddGuide / First / Last wiring."""
    target_dir = Path(output_dir) if output_dir else previews_dir()
    if target_dir is None:
        raise RuntimeError("H3MV PoseGuideExport: could not resolve output/h3_previews directory")
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_box = _safe_name(box_id)
    frames = keyframe_poses.detach().float().cpu().clamp(0.0, 1.0)
    guides = []
    for pos, frame_idx in enumerate(keyframe_indices):
        if pos >= frames.shape[0]:
            break
        rgb = (frames[pos].numpy() * 255.0).round().clip(0, 255).astype(np.uint8)
        digest = hashlib.sha1(rgb.tobytes()).hexdigest()[:12]
        filename = f"h3mv_pose_{safe_box}_f{int(frame_idx):04d}_{digest}.png"
        Image.fromarray(rgb).save(target_dir / filename)
        guides.append({
            "frame": int(frame_idx),
            "guide": {"type": "output", "subfolder": "h3_previews", "filename": filename},
        })
    return {
        "box_id": box_id,
        "guides": guides,
        "count": len(guides),
    }


def ingest_pose_rendered_clip(
    sequence_folder: str | os.PathLike,
    images: torch.Tensor,
    *,
    box_id: str,
    clip_name: str = "pose_dance",
    src_fps: float = 16.0,
    vfi_mode: str = "blend",
    has_native_scene_root: bool = True,
) -> dict:
    """Normalize an external pose-locked video render (e.g. 16 fps Wan-Animate/VACE) to 24 fps CFR 32px-aligned
    and ingest it into `H3C_Timeline` via `h3_continuity.imported_videos.ingest_video`."""
    from h3_continuity import imported_videos

    frames_24, norm_info = normalize_fps_to_24(images, src_fps=src_fps, mode=vfi_mode, align_32px=True)
    folder = str(sequence_folder)
    os.makedirs(folder, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        mp4_path = os.path.join(tmp, f"{_safe_name(clip_name)}.mp4")
        write_cfr_mp4(frames_24, mp4_path, fps=24)
        ingested = imported_videos.ingest_video(
            folder,
            mp4_path,
            box_id=box_id,
            source_name=f"{_safe_name(clip_name)}.mp4",
        )

    entry = ingested["entry"]
    advisory = ""
    if not has_native_scene_root:
        advisory = (
            "Scene root is an imported clip: H3C_ContinuityProtection skips latentless imported roots. "
            "Prepend a native H3 establishing shot in the same scene if you want statistical continuity protection."
        )
    timeline_box = {
        "id": box_id,
        "frames": int(entry["frames"]),
        "exact": True,
        "prompt": "",
        "seed": 1001,
        "cut": True,
        "first": "",
        "last": "",
        "memory": "cast",
        "imported": True,
        "import_name": f"{_safe_name(clip_name)}.mp4",
    }
    return {
        "entry": entry,
        "timeline_box": timeline_box,
        "normalization": norm_info,
        "advisory": advisory,
    }
