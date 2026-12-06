"""Real DWPose WholeBody ONNX (133 keypoints: body + hands + face), 16->24fps CFR normalization, 17f guides, and H3 @video reference export."""

from __future__ import annotations

import hashlib
import math
import os
import re
import tempfile
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image, ImageDraw

from .tiers import has_module

FPS = 24.0
GRID = 17

_DWPOSE_CACHE: dict[str, tuple] = {}

# Standard OpenPose 18-joint body limb pairs & RGB colors
_BODY_LIMBS = [
    (1, 2, (255, 0, 0)), (1, 5, (255, 85, 0)), (2, 3, (255, 170, 0)), (3, 4, (255, 255, 0)),
    (5, 6, (170, 255, 0)), (6, 7, (85, 255, 0)), (1, 8, (0, 255, 0)), (8, 9, (0, 255, 85)),
    (9, 10, (0, 255, 170)), (1, 11, (0, 255, 255)), (11, 12, (0, 170, 255)), (12, 13, (0, 85, 255)),
    (1, 0, (0, 0, 255)), (0, 14, (85, 0, 255)), (14, 16, (170, 0, 255)), (0, 15, (255, 0, 255)),
    (15, 17, (255, 0, 170)),
]

# 21-keypoint hand finger edges
_HAND_EDGES = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (0, 9), (9, 10), (10, 11), (11, 12),
    (0, 13), (13, 14), (14, 15), (15, 16),
    (0, 17), (17, 18), (18, 19), (19, 20),
]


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


def find_dwpose_onnx_models() -> tuple[Path, Path] | None:
    """Locate `yolox_l.onnx` and `dw-ll_ucoco_384.onnx` in ComfyUI models/onnx/dwpose."""
    candidates: list[Path] = []
    env_dir = os.environ.get("H3MV_DWPOSE_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    try:
        import folder_paths
        models_dir = Path(folder_paths.models_dir)
        candidates.append(models_dir / "onnx" / "dwpose")
        candidates.append(models_dir / "detection" / "dwpose")
    except Exception:
        pass
    for base in candidates:
        det = base / "yolox_l.onnx"
        pose = base / "dw-ll_ucoco_384.onnx"
        if det.is_file() and pose.is_file():
            return det, pose
    return None


def _snap32(v: int) -> int:
    return max(32, int(round(int(v) / 32.0)) * 32)


def normalize_fps_to_24(
    images: torch.Tensor,
    *,
    src_fps: float = 16.0,
    mode: str = "blend",
    align_32px: bool = True,
) -> tuple[torch.Tensor, dict]:
    """Convert `[T, H, W, C]` video frames from `src_fps` to 24 fps CFR."""
    if not isinstance(images, torch.Tensor) or images.ndim != 4:
        raise ValueError("H3MV FPSNormalize24: expected [T, H, W, C] image batch tensor")
    src_fps = float(src_fps)
    if not math.isfinite(src_fps) or src_fps <= 0:
        raise ValueError("H3MV FPSNormalize24: src_fps must be positive")
    if mode not in ("blend", "nearest"):
        raise ValueError("H3MV FPSNormalize24: mode must be 'blend' or 'nearest'")

    frames = images.detach().float().cpu().clamp(0.0, 1.0)
    t_in, h_in, w_in, _ = frames.shape
    if t_in == 0:
        raise ValueError("H3MV FPSNormalize24: image batch is empty")

    if abs(src_fps - FPS) < 1e-3 or t_in == 1:
        out = frames
    else:
        t_out = max(1, int(round(t_in * FPS / src_fps)))
        if t_out == 1:
            out = frames[:1]
        else:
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


# ---------------------------------------------------------------------------
# Real DWPose WholeBody ONNX (YOLOX-L + RTMPose/DWPose SimCC 133 keypoints)
# ---------------------------------------------------------------------------

def _get_dwpose_sessions(det_path: Path, pose_path: Path):
    key = f"{det_path}|{pose_path}"
    if key in _DWPOSE_CACHE:
        return _DWPOSE_CACHE[key]
    import onnxruntime as ort
    avail = ort.get_available_providers()
    providers = [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider") if p in avail] or ["CPUExecutionProvider"]
    det_sess = ort.InferenceSession(str(det_path), providers=providers)
    pose_sess = ort.InferenceSession(str(pose_path), providers=providers)
    _DWPOSE_CACHE[key] = (det_sess, pose_sess)
    return det_sess, pose_sess


def _nms_xyxy(boxes: np.ndarray, scores: np.ndarray, iou_thr: float = 0.45) -> list[int]:
    order = scores.argsort()[::-1]
    keep = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        xx1 = np.maximum(boxes[i, 0], boxes[order[1:], 0])
        yy1 = np.maximum(boxes[i, 1], boxes[order[1:], 1])
        xx2 = np.minimum(boxes[i, 2], boxes[order[1:], 2])
        yy2 = np.minimum(boxes[i, 3], boxes[order[1:], 3])
        w = np.maximum(0.0, xx2 - xx1)
        h = np.maximum(0.0, yy2 - yy1)
        inter = w * h
        area_i = (boxes[i, 2] - boxes[i, 0]) * (boxes[i, 3] - boxes[i, 1])
        area_o = (boxes[order[1:], 2] - boxes[order[1:], 0]) * (boxes[order[1:], 3] - boxes[order[1:], 1])
        iou = inter / np.maximum(1e-6, area_i + area_o - inter)
        order = order[1:][iou <= iou_thr]
    return keep


def _detect_persons_yolox(det_sess, bgr: np.ndarray, score_thr: float = 0.30, max_persons: int = 1) -> list[np.ndarray]:
    h, w = bgr.shape[:2]
    inp_size = (640, 640)
    r = min(inp_size[0] / h, inp_size[1] / w)
    rw, rh = int(w * r), int(h * r)
    resized = cv2.resize(bgr, (rw, rh), interpolation=cv2.INTER_LINEAR)
    padded = np.full((inp_size[0], inp_size[1], 3), 114.0, dtype=np.float32)
    padded[:rh, :rw, :] = resized.astype(np.float32)
    blob = np.ascontiguousarray(padded.transpose(2, 0, 1)[None, ...], dtype=np.float32)

    inp_name = det_sess.get_inputs()[0].name
    out = det_sess.run(None, {inp_name: blob})[0][0]  # [8400, 85]

    grids, strides = [], []
    for stride in (8, 16, 32):
        gh, gw = inp_size[0] // stride, inp_size[1] // stride
        yv, xv = np.meshgrid(np.arange(gh), np.arange(gw), indexing="ij")
        grid = np.stack((xv, yv), axis=2).reshape(-1, 2)
        grids.append(grid)
        strides.append(np.full((grid.shape[0], 1), stride, dtype=np.float32))
    grids = np.concatenate(grids, axis=0).astype(np.float32)
    strides = np.concatenate(strides, axis=0).astype(np.float32)

    preds = out.copy()
    preds[:, :2] = (preds[:, :2] + grids) * strides
    preds[:, 2:4] = np.exp(preds[:, 2:4]) * strides

    person_scores = preds[:, 4] * preds[:, 5]
    mask = person_scores >= score_thr
    if not np.any(mask):
        return [np.array([0.0, 0.0, float(w), float(h)], dtype=np.float32)]

    p = preds[mask]
    s = person_scores[mask]
    cx, cy, bw, bh = p[:, 0], p[:, 1], p[:, 2], p[:, 3]
    boxes = np.stack([cx - bw * 0.5, cy - bh * 0.5, cx + bw * 0.5, cy + bh * 0.5], axis=1) / r
    boxes[:, [0, 2]] = np.clip(boxes[:, [0, 2]], 0, w)
    boxes[:, [1, 3]] = np.clip(boxes[:, [1, 3]], 0, h)
    keep = _nms_xyxy(boxes, s, iou_thr=0.45)
    kept_boxes = [boxes[i] for i in keep]
    # Rank by foreground area * score so primary performer always wins when max_persons=1.
    kept_boxes.sort(key=lambda b: float((b[2] - b[0]) * (b[3] - b[1])), reverse=True)
    return kept_boxes[:max(1, int(max_persons))]


def _get_warp_matrix(center: np.ndarray, scale: np.ndarray, dst_w: int, dst_h: int) -> np.ndarray:
    src_w, src_h = float(scale[0]), float(scale[1])
    src = np.array([
        center,
        center + np.array([0.0, -src_h * 0.5], dtype=np.float32),
        center + np.array([src_w * 0.5, 0.0], dtype=np.float32),
    ], dtype=np.float32)
    dst = np.array([
        [dst_w * 0.5, dst_h * 0.5],
        [dst_w * 0.5, 0.0],
        [dst_w, dst_h * 0.5],
    ], dtype=np.float32)
    return cv2.getAffineTransform(src, dst)


def _infer_dwpose_person(pose_sess, bgr: np.ndarray, bbox: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Run SimCC WholeBody 133-keypoint pose on one person bbox, returning `(pts [133,2], scores [133])`."""
    inp_shape = pose_sess.get_inputs()[0].shape
    dst_h = int(inp_shape[2]) if isinstance(inp_shape[2], int) else 384
    dst_w = int(inp_shape[3]) if isinstance(inp_shape[3], int) else 288

    x0, y0, x1, y1 = [float(v) for v in bbox]
    center = np.array([(x0 + x1) * 0.5, (y0 + y1) * 0.5], dtype=np.float32)
    bw = max(16.0, (x1 - x0) * 1.25)
    bh = max(16.0, (y1 - y0) * 1.25)
    aspect = dst_w / float(dst_h)
    if bw > bh * aspect:
        bh = bw / aspect
    else:
        bw = bh * aspect
    scale = np.array([bw, bh], dtype=np.float32)

    warp = _get_warp_matrix(center, scale, dst_w, dst_h)
    crop = cv2.warpAffine(bgr, warp, (dst_w, dst_h), flags=cv2.INTER_LINEAR)
    mean = np.array([123.675, 116.28, 103.53], dtype=np.float32)
    std = np.array([58.395, 57.12, 57.375], dtype=np.float32)
    norm = (crop.astype(np.float32) - mean) / std
    blob = np.ascontiguousarray(norm.transpose(2, 0, 1)[None, ...], dtype=np.float32)

    inp_name = pose_sess.get_inputs()[0].name
    simcc_x, simcc_y = pose_sess.run(None, {inp_name: blob})
    x_idx = np.argmax(simcc_x[0], axis=-1).astype(np.float32)
    y_idx = np.argmax(simcc_y[0], axis=-1).astype(np.float32)
    x_val = np.max(simcc_x[0], axis=-1)
    y_val = np.max(simcc_y[0], axis=-1)
    scores = np.where(np.minimum(x_val, y_val) > 0, 0.5 * (x_val + y_val), 0.0)

    kpts = np.stack([x_idx / 2.0, y_idx / 2.0], axis=-1)  # in [dst_w, dst_h]
    # Map back from crop space -> original frame coordinates
    kpts[:, 0] = (kpts[:, 0] / dst_w - 0.5) * scale[0] + center[0]
    kpts[:, 1] = (kpts[:, 1] / dst_h - 0.5) * scale[1] + center[1]
    return kpts, scores


def _coco133_to_openpose_parts(kpts: np.ndarray, scores: np.ndarray) -> dict:
    """Convert 133 COCO-WholeBody keypoints to OpenPose 18 body + 2x21 hands + 68 face."""
    # COCO 17 body indices -> OpenPose 18 body (inserting neck at index 1)
    l_sh, r_sh = kpts[5], kpts[6]
    neck = 0.5 * (l_sh + r_sh)
    neck_score = min(float(scores[5]), float(scores[6]))
    # OpenPose order: 0:Nose, 1:Neck, 2:RSh, 3:RElb, 4:RWri, 5:LSh, 6:LElb, 7:LWri,
    # 8:RHip, 9:RKne, 10:RAnk, 11:LHip, 12:LKne, 13:LAnk, 14:REye, 15:LEye, 16:REar, 17:LEar
    coco_map = [0, -1, 6, 8, 10, 5, 7, 9, 12, 14, 16, 11, 13, 15, 2, 1, 4, 3]
    body_pts = np.zeros((18, 2), dtype=np.float32)
    body_sc = np.zeros((18,), dtype=np.float32)
    for out_i, src_i in enumerate(coco_map):
        if src_i == -1:
            body_pts[out_i] = neck
            body_sc[out_i] = neck_score
        else:
            body_pts[out_i] = kpts[src_i]
            body_sc[out_i] = scores[src_i]
    return {
        "body": (body_pts, body_sc),
        "face": (kpts[23:91], scores[23:91]),
        "left_hand": (kpts[91:112], scores[91:112]),
        "right_hand": (kpts[112:133], scores[112:133]),
    }


def _draw_dwpose_canvas(
    h: int,
    w: int,
    persons: list[dict],
    *,
    draw_body: bool = True,
    draw_hands: bool = True,
    draw_face: bool = True,
    score_thr: float = 0.30,
) -> np.ndarray:
    """Render authentic OpenPose/DWPose color-coded skeleton on crisp black canvas (`[H, W, 3]` float32)."""
    canvas = np.zeros((h, w, 3), dtype=np.uint8)
    stick = max(2, int(round(min(h, w) / 145)))
    joint_r = max(2, stick)

    for parts in persons:
        if draw_body:
            bpts, bsc = parts["body"]
            for a, b, rgb in _BODY_LIMBS:
                if bsc[a] >= score_thr and bsc[b] >= score_thr:
                    pa = (int(round(bpts[a, 0])), int(round(bpts[a, 1])))
                    pb = (int(round(bpts[b, 0])), int(round(bpts[b, 1])))
                    cv2.line(canvas, pa, pb, rgb, thickness=stick, lineType=cv2.LINE_AA)
            for idx in range(18):
                if bsc[idx] >= score_thr:
                    pt = (int(round(bpts[idx, 0])), int(round(bpts[idx, 1])))
                    cv2.circle(canvas, pt, joint_r, (255, 255, 255), -1, lineType=cv2.LINE_AA)

        if draw_hands:
            hand_thick = max(1, stick - 1)
            for hand_key in ("left_hand", "right_hand"):
                hpts, hsc = parts[hand_key]
                for e_idx, (a, b) in enumerate(_HAND_EDGES):
                    if hsc[a] >= score_thr and hsc[b] >= score_thr:
                        hue = int(round((e_idx / len(_HAND_EDGES)) * 179))
                        hsv = np.uint8([[[hue, 255, 255]]])
                        rgb = tuple(int(v) for v in cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)[0, 0])
                        pa = (int(round(hpts[a, 0])), int(round(hpts[a, 1])))
                        pb = (int(round(hpts[b, 0])), int(round(hpts[b, 1])))
                        cv2.line(canvas, pa, pb, rgb, thickness=hand_thick, lineType=cv2.LINE_AA)
                for idx in range(21):
                    if hsc[idx] >= score_thr:
                        pt = (int(round(hpts[idx, 0])), int(round(hpts[idx, 1])))
                        cv2.circle(canvas, pt, max(1, hand_thick), (0, 220, 255), -1, lineType=cv2.LINE_AA)

        if draw_face:
            fpts, fsc = parts["face"]
            fr = max(1, int(round(min(h, w) / 280)))
            for idx in range(len(fpts)):
                if fsc[idx] >= score_thr:
                    pt = (int(round(fpts[idx, 0])), int(round(fpts[idx, 1])))
                    cv2.circle(canvas, pt, fr, (240, 240, 255), -1, lineType=cv2.LINE_AA)

    return canvas.astype(np.float32) / 255.0


def _render_kinematic_skeleton(frame_np: np.ndarray) -> tuple[np.ndarray, dict]:
    """Explicit test-only kinematic fallback (never chosen when real DWPose ONNX weights are installed)."""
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
        "nose": (cx, y0 + bh * 0.10), "neck": (cx, y0 + bh * 0.22),
        "r_shoulder": (cx - shoulder_w, y0 + bh * 0.24), "l_shoulder": (cx + shoulder_w, y0 + bh * 0.24),
        "r_elbow": (cx - shoulder_w * 1.35, y0 + bh * 0.42), "l_elbow": (cx + shoulder_w * 1.35, y0 + bh * 0.42),
        "r_wrist": (cx - shoulder_w * 1.50, y0 + bh * 0.56), "l_wrist": (cx + shoulder_w * 1.50, y0 + bh * 0.56),
        "r_hip": (cx - hip_w, y0 + bh * 0.55), "l_hip": (cx + hip_w, y0 + bh * 0.55),
        "r_knee": (cx - hip_w * 1.05, y0 + bh * 0.76), "l_knee": (cx + hip_w * 1.05, y0 + bh * 0.76),
        "r_ankle": (cx - hip_w * 1.10, y0 + bh * 0.95), "l_ankle": (cx + hip_w * 1.10, y0 + bh * 0.95),
    }
    canvas = Image.new("RGB", (w, h), (0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    stroke = max(2, int(round(min(h, w) / 140)))
    for a, b, color in [
        ("nose", "neck", (255, 0, 85)), ("neck", "r_shoulder", (255, 85, 0)),
        ("r_shoulder", "r_elbow", (255, 170, 0)), ("r_elbow", "r_wrist", (255, 255, 0)),
        ("neck", "l_shoulder", (85, 255, 0)), ("l_shoulder", "l_elbow", (0, 255, 85)),
        ("l_elbow", "l_wrist", (0, 255, 170)), ("neck", "r_hip", (0, 170, 255)),
        ("r_hip", "r_knee", (0, 85, 255)), ("r_knee", "r_ankle", (85, 0, 255)),
        ("neck", "l_hip", (170, 0, 255)), ("l_hip", "l_knee", (255, 0, 255)),
        ("l_knee", "l_ankle", (255, 0, 170)),
    ]:
        draw.line([pts[a], pts[b]], fill=color, width=stroke)
    for px, py in pts.values():
        draw.ellipse([px - stroke, py - stroke, px + stroke, py + stroke], fill=(255, 255, 255))
    return np.asarray(canvas, dtype=np.float32) / 255.0, {"centroid_x": round(cx / max(1, w), 4), "joints": len(pts)}


def extract_pose_sequence(
    images: torch.Tensor,
    *,
    src_fps: float = 24.0,
    normalize_to_24fps: bool = True,
    keyframe_step: int = GRID,
    backend: str = "auto",
    cache_dir: str | os.PathLike | None = None,
    draw_hands: bool = True,
    draw_face: bool = False,
    max_persons: int = 1,
) -> dict:
    """Extract a 24 fps DWPose WholeBody skeleton reference video (`@video1`) and 17f-aligned keyframe stills."""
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

    onnx_models = find_dwpose_onnx_models()
    resolved = backend
    if backend == "auto":
        if onnx_models is not None and has_module("onnxruntime"):
            resolved = "dwpose_onnx"
        elif has_module("controlnet_aux"):
            resolved = "dwpose"
        else:
            raise RuntimeError(
                "H3MV DWPoseExtractor: real DWPose ONNX models not found. "
                "Place `yolox_l.onnx` and `dw-ll_ucoco_384.onnx` in `ComfyUI/models/onnx/dwpose/` "
                "(or install `controlnet_aux`)."
            )
    elif backend == "dwpose_onnx":
        if onnx_models is None or not has_module("onnxruntime"):
            raise RuntimeError("H3MV DWPoseExtractor: backend='dwpose_onnx' requires `onnxruntime` and models/onnx/dwpose/*.onnx")
    elif backend == "dwpose" and not has_module("controlnet_aux"):
        if onnx_models is not None and has_module("onnxruntime"):
            resolved = "dwpose_onnx"
        else:
            raise RuntimeError("H3MV DWPoseExtractor: backend='dwpose' requires `dwpose_onnx` models or `controlnet_aux`")
    elif backend not in ("dwpose_onnx", "dwpose", "kinematic_fallback"):
        raise ValueError(f"H3MV DWPoseExtractor: unsupported backend {backend!r}")

    t_count, height, width, _ = frames.shape
    keyframe_indices = select_keyframe_indices(t_count, step=keyframe_step)

    h = hashlib.sha256(f"v3:{tuple(frames.shape)}:{resolved}:{keyframe_step}:{draw_hands}:{draw_face}:{max_persons}".encode("utf-8"))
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
    detected_persons = 0
    if resolved == "dwpose_onnx":
        det_path, pose_path = onnx_models
        det_sess, pose_sess = _get_dwpose_sessions(det_path, pose_path)
        np_frames = frames.numpy()
        for idx in range(t_count):
            rgb_u8 = (np_frames[idx] * 255.0).round().clip(0, 255).astype(np.uint8)
            bgr = cv2.cvtColor(rgb_u8, cv2.COLOR_RGB2BGR)
            bboxes = _detect_persons_yolox(det_sess, bgr, score_thr=0.30, max_persons=max_persons)
            persons = []
            for box in bboxes:
                kpts, sc = _infer_dwpose_person(pose_sess, bgr, box)
                persons.append(_coco133_to_openpose_parts(kpts, sc))
            detected_persons += len(persons)
            rendered.append(_draw_dwpose_canvas(height, width, persons, draw_hands=draw_hands, draw_face=draw_face))
    elif resolved == "dwpose":
        from controlnet_aux import DWposeDetector
        detector = DWposeDetector()
        for idx in range(t_count):
            pil_in = Image.fromarray((frames[idx].numpy() * 255.0).clip(0, 255).astype(np.uint8))
            pil_out = detector(pil_in, output_type="pil").resize((width, height))
            rendered.append(np.asarray(pil_out, dtype=np.float32) / 255.0)
    else:
        np_frames = frames.numpy()
        for idx in range(t_count):
            skel, _ = _render_kinematic_skeleton(np_frames[idx])
            rendered.append(skel)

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
            "avg_persons_per_frame": round(detected_persons / max(1, t_count), 2),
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
    """Normalize an external video clip to 24 fps CFR 32px-aligned and ingest via `imported-videos-1`."""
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
