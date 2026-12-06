"""Procedural 3D 478-point MediaPipe-style Head + Face Expression Authoring feeding H3 `@video2`.

Uses the exact same anatomical landmark topology & color-coded rendering style as `face._draw_mediapipe_face_overlay`
(cyan oval, amber brows, emerald eyes, white irises/pupils, sky-blue nose, vivid magenta outer lips, pink inner lips)
and supports direct coupling to clip-local audio-synced lyric timestamps.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any

import numpy as np
import torch

from . import face as face_engine
from . import pose as pose_engine

FPS = 24.0

FACE_PRESETS: dict[str, dict[str, Any]] = {
    "intense_singing": {
        "label": "Intense Singing",
        "description": "High-emotion chorus belting with lifted inner brows, expressive head tilt, and dynamic jaw opening.",
        "yaw": 4.0, "pitch": -3.0, "roll": 3.0,
        "jaw_open": 0.58, "smile": 0.18, "brow_raise": 0.55, "brow_furrow": 0.35,
        "blink_rate": 0.25, "gaze_x": 0.0, "gaze_y": 0.05, "head_nod": 0.45,
    },
    "emotional_ballad": {
        "label": "Emotional Ballad",
        "description": "Soft vulnerable vocal delivery with raised inner brows, gentle head sway, and slow blinks.",
        "yaw": -8.0, "pitch": 4.0, "roll": -5.0,
        "jaw_open": 0.36, "smile": 0.10, "brow_raise": 0.65, "brow_furrow": 0.20,
        "blink_rate": 0.35, "gaze_x": -0.15, "gaze_y": -0.05, "head_nod": 0.20,
    },
    "confident_smirk": {
        "label": "Confident Smirk",
        "description": "Direct camera eye-contact with warm smirk, slight chin tilt, and rhythmic micro-nods.",
        "yaw": 10.0, "pitch": -4.0, "roll": 4.0,
        "jaw_open": 0.24, "smile": 0.68, "brow_raise": 0.28, "brow_furrow": 0.05,
        "blink_rate": 0.20, "gaze_x": 0.10, "gaze_y": 0.0, "head_nod": 0.30,
    },
    "fierce_rap": {
        "label": "Fierce Rap / Hook",
        "description": "Sharp rhythmic head bobs, furrowed brows, fast syllable lip articulation, intense gaze.",
        "yaw": -5.0, "pitch": -7.0, "roll": -3.0,
        "jaw_open": 0.50, "smile": 0.05, "brow_raise": 0.15, "brow_furrow": 0.78,
        "blink_rate": 0.15, "gaze_x": 0.0, "gaze_y": 0.08, "head_nod": 0.85,
    },
    "dreamy_gaze": {
        "label": "Dreamy Off-Camera Gaze",
        "description": "Relaxed side-glance performance with gentle breathing motion and soft lips.",
        "yaw": 18.0, "pitch": 5.0, "roll": 6.0,
        "jaw_open": 0.20, "smile": 0.28, "brow_raise": 0.22, "brow_furrow": 0.0,
        "blink_rate": 0.30, "gaze_x": 0.35, "gaze_y": 0.12, "head_nod": 0.15,
    },
    "neutral_closed": {
        "label": "Neutral Closed-Lip",
        "description": "Calm closed-lip listening/instrumental expression with natural blinks only.",
        "yaw": 0.0, "pitch": 0.0, "roll": 0.0,
        "jaw_open": 0.0, "smile": 0.08, "brow_raise": 0.05, "brow_furrow": 0.0,
        "blink_rate": 0.22, "gaze_x": 0.0, "gaze_y": 0.0, "head_nod": 0.10,
    },
}


def _rot_xyz(pitch_deg: float, yaw_deg: float, roll_deg: float) -> np.ndarray:
    px, py, pz = math.radians(pitch_deg), math.radians(yaw_deg), math.radians(roll_deg)
    cx, sx = math.cos(px), math.sin(px)
    cy, sy = math.cos(py), math.sin(py)
    cz, sz = math.cos(pz), math.sin(pz)
    rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]], dtype=np.float32)
    ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]], dtype=np.float32)
    rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]], dtype=np.float32)
    return (rz @ ry @ rx).astype(np.float32)


def _smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def _build_478_face_3d(params: dict[str, float]) -> np.ndarray:
    """Synthesize anatomically proportioned 3D coordinates `[478, 3]` matching MediaPipe FaceLandmarker indices."""
    pts = np.zeros((478, 3), dtype=np.float32)

    jaw = float(np.clip(params.get("jaw_open", 0.0), 0.0, 1.0))
    smile = float(np.clip(params.get("smile", 0.0), 0.0, 1.0))
    brow_up = float(np.clip(params.get("brow_raise", 0.0), 0.0, 1.0))
    brow_down = float(np.clip(params.get("brow_furrow", 0.0), 0.0, 1.0))
    blink = float(np.clip(params.get("blink", 0.0), 0.0, 1.0))
    gaze_x = float(np.clip(params.get("gaze_x", 0.0), -1.0, 1.0))
    gaze_y = float(np.clip(params.get("gaze_y", 0.0), -1.0, 1.0))
    scrunch = float(np.clip(params.get("nose_scrunch", 0.0), 0.0, 1.0))

    # Populate subtle 468-pt facial surface grid (ellipsoid front shell) first so all 468 cloud dots sit on the face!
    # Head normalized coordinates: x in [-0.75, 0.75], y in [-1.0, 1.0] (y down in screen space -> we use y-up then flip), z forward > 0
    rng = np.arange(468, dtype=np.float32)
    golden = (1.0 + math.sqrt(5.0)) * 0.5
    u = ((rng + 0.5) / 468.0) * 2.0 - 1.0  # -1..1 vertical
    theta = (rng * 2.0 * math.pi / golden) % (math.pi) - (math.pi * 0.5)  # front hemisphere -pi/2..pi/2
    r_lat = np.sqrt(np.clip(1.0 - u * u, 0.0, 1.0))
    pts[:468, 0] = np.sin(theta) * r_lat * 0.68
    pts[:468, 1] = -u * 0.90
    pts[:468, 2] = np.cos(theta) * r_lat * 0.55
    # Jaw drop stretches lower hemisphere points smoothly
    lower_mask = pts[:468, 1] < -0.20
    pts[:468, 1][lower_mask] -= jaw * 0.16 * np.clip((-pts[:468, 1][lower_mask] - 0.20) / 0.70, 0.0, 1.0)

    def place_chain(indices: list[int], coords: list[tuple[float, float, float]]):
        for idx, xyz in zip(indices, coords):
            if idx < 478:
                pts[idx] = xyz

    # 1. Face oval (36 unique points around jawline + forehead; index 10 = top forehead, 152 = chin)
    oval = face_engine._FACE_OVAL[:-1]
    n_oval = len(oval)
    oval_coords = []
    for i in range(n_oval):
        ang = (i / float(n_oval)) * 2.0 * math.pi  # 0 = top forehead, pi = chin
        x = math.sin(ang) * 0.70 * (0.92 if math.cos(ang) < 0 else 1.0)
        y = math.cos(ang) * 0.92
        if y < -0.25:
            y -= jaw * 0.16 * min(1.0, (-y - 0.25) / 0.67)
        z = math.sqrt(max(0.02, 1.0 - min(0.95, (x / 0.74) ** 2 + (y / 0.98) ** 2))) * 0.35
        oval_coords.append((x, y, z))
    place_chain(oval, oval_coords)

    # 2. Eyebrows (10 points each: outer -> inner)
    for side, indices in ((1.0, face_engine._LEFT_EYEBROW), (-1.0, face_engine._RIGHT_EYEBROW)):
        coords = []
        for i in range(len(indices)):
            t = i / max(1.0, len(indices) - 1.0)  # 0 = outer, 1 = inner
            x = side * (0.50 - 0.36 * t) - side * 0.03 * brow_down * t
            arch = math.sin(t * math.pi) * 0.065
            y = 0.30 + arch + 0.095 * brow_up * (0.5 + 0.5 * t) - 0.075 * brow_down * t
            z = 0.44 + 0.08 * t
            coords.append((x, y, z))
        place_chain(indices, coords)

    # 3. Eyes (16-pt closed loop; upper lid & lower lid close smoothly with `blink`)
    for side, indices in ((1.0, face_engine._LEFT_EYE), (-1.0, face_engine._RIGHT_EYE)):
        loop = indices[:-1]
        cx, cy = side * 0.29, 0.14
        rx = 0.145
        ry_open = 0.056 * (1.0 - 0.92 * blink)
        coords = []
        for i in range(len(loop)):
            ang = (i / float(len(loop))) * 2.0 * math.pi
            x = cx + side * math.cos(ang) * rx
            y = cy - math.sin(ang) * ry_open
            z = 0.48 - 0.04 * abs(math.cos(ang))
            coords.append((x, y, z))
        place_chain(loop, coords)

    # 4. Irises & Pupils (468 = right pupil, 469..472 = right iris; 473 = left pupil, 474..477 = left iris)
    iris_r = 0.038 * (1.0 - 0.65 * blink)
    for side, pupil_idx, ring_indices in (
        (1.0, 473, face_engine._LEFT_IRIS[:-1]),
        (-1.0, 468, face_engine._RIGHT_IRIS[:-1]),
    ):
        px = side * 0.29 + gaze_x * 0.055
        py = 0.14 + gaze_y * 0.025
        pz = 0.50
        pts[pupil_idx] = (px, py, pz)
        for k, r_idx in enumerate(ring_indices):
            ang = (k / float(len(ring_indices))) * 2.0 * math.pi
            pts[r_idx] = (px + math.cos(ang) * iris_r, py + math.sin(ang) * iris_r, pz)

    # 5. Nose bridge & nostrils
    bridge_coords = []
    for i in range(len(face_engine._NOSE_BRIDGE)):
        t = i / max(1.0, len(face_engine._NOSE_BRIDGE) - 1.0)
        y = 0.18 - 0.36 * t + 0.03 * scrunch * t
        z = 0.50 + 0.22 * (t ** 0.85)
        bridge_coords.append((0.0, y, z))
    place_chain(face_engine._NOSE_BRIDGE, bridge_coords)

    nostril_coords = [
        (-0.125, -0.21 + 0.03 * scrunch, 0.58),
        (-0.065, -0.23 + 0.03 * scrunch, 0.64),
        (0.0, -0.24 + 0.02 * scrunch, 0.66),
        (0.065, -0.23 + 0.03 * scrunch, 0.64),
        (0.125, -0.21 + 0.03 * scrunch, 0.58),
    ]
    place_chain(face_engine._NOSTRILS, nostril_coords)

    # 6. Outer lips (20 unique points around mouth) & Inner lips (20 unique points)
    outer_loop = face_engine._OUTER_LIPS[:-1]
    inner_loop = face_engine._INNER_LIPS[:-1]
    mouth_cy = -0.45 - 0.06 * jaw
    mouth_w = 0.24 + 0.065 * smile - 0.035 * jaw
    upper_lip_h = 0.058 + 0.025 * jaw
    lower_lip_h = 0.065 + 0.175 * jaw

    outer_coords = []
    inner_coords = []
    n_lip = len(outer_loop)
    for i in range(n_lip):
        # i=0 is right corner (-mouth_w), i=n/2 is left corner (+mouth_w); top half i in 0..10, bottom half 10..20
        ang = math.pi - (i / float(n_lip)) * 2.0 * math.pi  # pi -> 0 (upper), 0 -> -pi (lower)
        ca, sa = math.cos(ang), math.sin(ang)
        corner_lift = (abs(ca) ** 1.6) * 0.065 * smile
        x = ca * mouth_w
        if sa >= 0:
            cupid = 1.0 - 0.14 * math.exp(-((ca * 4.0) ** 2))
            y = mouth_cy + sa * upper_lip_h * cupid + corner_lift + 0.02 * jaw
            iy = mouth_cy + sa * max(0.004, upper_lip_h * 0.35 + 0.05 * jaw) + corner_lift
        else:
            y = mouth_cy + sa * lower_lip_h + corner_lift
            iy = mouth_cy + sa * max(0.004, lower_lip_h * (0.20 + 0.62 * jaw)) + corner_lift
        z = 0.56 - 0.10 * (ca ** 2)
        outer_coords.append((x, y, z))
        inner_coords.append((x * 0.80, iy, z - 0.01))
    place_chain(outer_loop, outer_coords)
    place_chain(inner_loop, inner_coords)

    return pts


def _lyric_jaw_envelope(frame_idx: int, lyric_cues: list[dict[str, Any]], base_jaw: float) -> tuple[float, bool]:
    """Compute natural syllable-articulated jaw opening from clip-local lyric cues (`[{start_ms, end_ms, text}]`)."""
    if not lyric_cues:
        return base_jaw, False
    t_ms = (frame_idx / FPS) * 1000.0
    for cue in lyric_cues:
        s_ms = float(cue.get("clip_start_ms", cue.get("start_ms", 0.0)))
        e_ms = float(cue.get("clip_end_ms", cue.get("end_ms", 0.0)))
        if s_ms <= t_ms <= e_ms and e_ms > s_ms:
            text = str(cue.get("text") or "").strip()
            syllables = max(1, len(text.split()) * 2)
            u = (t_ms - s_ms) / max(1.0, e_ms - s_ms)
            # Smooth syllable oscillation bounded cleanly by start/end fade-in/out
            env = math.sin(min(1.0, u / 0.12) * math.pi * 0.5) * math.sin(min(1.0, (1.0 - u) / 0.12) * math.pi * 0.5)
            osc = 0.45 + 0.55 * abs(math.sin(u * syllables * math.pi))
            val = float(np.clip(max(0.22, base_jaw) * osc * env, 0.0, 1.0))
            return val, True
    # Outside any lyric span: cleanly close mouth so lips never flap during instrumental breaks!
    return 0.02, False


def _eval_face_params(spec: dict[str, Any], frame_idx: int, total_frames: int) -> dict[str, float]:
    preset_name = str(spec.get("preset") or "intense_singing")
    base = dict(FACE_PRESETS.get(preset_name, FACE_PRESETS["intense_singing"]))
    # Allow top-level overrides
    for key in ("yaw", "pitch", "roll", "jaw_open", "smile", "brow_raise", "brow_furrow",
                "blink_rate", "gaze_x", "gaze_y", "head_nod", "nose_scrunch"):
        if key in spec and spec[key] is not None:
            base[key] = float(spec[key])

    keyframes = spec.get("keyframes")
    if isinstance(keyframes, list) and keyframes:
        ordered = sorted(keyframes, key=lambda k: float(k.get("frame", 0)))
        if frame_idx <= float(ordered[0].get("frame", 0)):
            k0 = k1 = ordered[0]
            alpha = 0.0
        elif frame_idx >= float(ordered[-1].get("frame", 0)):
            k0 = k1 = ordered[-1]
            alpha = 0.0
        else:
            k0, k1 = ordered[0], ordered[-1]
            for a, b in zip(ordered, ordered[1:]):
                if float(a.get("frame", 0)) <= frame_idx <= float(b.get("frame", 0)):
                    k0, k1 = a, b
                    break
            span = max(1e-5, float(k1.get("frame", 0)) - float(k0.get("frame", 0)))
            alpha = _smoothstep((frame_idx - float(k0.get("frame", 0))) / span)
        for key in ("yaw", "pitch", "roll", "jaw_open", "smile", "brow_raise", "brow_furrow",
                    "blink", "gaze_x", "gaze_y", "nose_scrunch"):
            if key in k0 or key in k1:
                v0 = float(k0.get(key, base.get(key, 0.0)))
                v1 = float(k1.get(key, base.get(key, 0.0)))
                base[key] = v0 * (1.0 - alpha) + v1 * alpha

    bpm = float(spec.get("bpm") or 120.0)
    t_sec = frame_idx / FPS
    beat_phase = t_sec * (bpm / 60.0)
    nod = float(base.get("head_nod", 0.25))

    # Add natural organic micro-motion on the musical beat
    yaw = float(base["yaw"]) + math.sin(beat_phase * math.pi * 0.5) * 4.5 * nod
    pitch = float(base["pitch"]) + math.sin(beat_phase * math.pi * 2.0) * 3.8 * nod
    roll = float(base["roll"]) + math.cos(beat_phase * math.pi * 0.5) * 2.6 * nod

    # Periodic realistic eye blink (brief 5-frame closure)
    blink_rate = float(base.get("blink_rate", 0.25))
    blink = float(base.get("blink", 0.0))
    if blink <= 0.01 and blink_rate > 0.0:
        period = max(24, int(round(FPS / max(0.05, blink_rate))))
        phase_f = frame_idx % period
        if period - 5 <= phase_f < period:
            blink = math.sin(((phase_f - (period - 5)) / 4.0) * math.pi)

    lyric_cues = spec.get("lyric_cues") or []
    couple_lyrics = bool(spec.get("couple_lyrics", True)) and bool(lyric_cues)
    if couple_lyrics:
        jaw_open, active_lyric = _lyric_jaw_envelope(frame_idx, lyric_cues, float(base["jaw_open"]))
        brow_raise = float(base["brow_raise"]) * (1.0 if active_lyric else 0.45)
    else:
        jaw_mod = 0.65 + 0.35 * abs(math.sin(beat_phase * math.pi * 1.5))
        jaw_open = float(np.clip(float(base["jaw_open"]) * jaw_mod, 0.0, 1.0))
        brow_raise = float(base["brow_raise"])

    return {
        "yaw": yaw,
        "pitch": pitch,
        "roll": roll,
        "jaw_open": jaw_open,
        "smile": float(base.get("smile", 0.15)),
        "brow_raise": float(np.clip(brow_raise, 0.0, 1.0)),
        "brow_furrow": float(base.get("brow_furrow", 0.1)),
        "blink": float(np.clip(blink, 0.0, 1.0)),
        "gaze_x": float(base.get("gaze_x", 0.0)),
        "gaze_y": float(base.get("gaze_y", 0.0)),
        "nose_scrunch": float(base.get("nose_scrunch", 0.0)),
    }


def render_authored_face_sequence(spec: dict[str, Any] | None) -> dict[str, Any]:
    """Render an authored 24 fps 478-point color-coded MediaPipe face mesh video for H3 `@video2`."""
    raw = spec if isinstance(spec, dict) else {}
    frames = max(1, min(2400, int(raw.get("frames") or 73)))
    w = max(128, min(1920, int(round((int(raw.get("width") or 768)) / 32.0) * 32)))
    h = max(128, min(1920, int(round((int(raw.get("height") or 448)) / 32.0) * 32)))
    face_scale = float(np.clip(raw.get("face_scale", 0.36), 0.15, 0.55))
    center_x = float(np.clip(raw.get("center_x", 0.5), 0.15, 0.85)) * w
    center_y = float(np.clip(raw.get("center_y", 0.48), 0.15, 0.85)) * h
    scale_px = min(w, h) * face_scale

    blank = np.zeros((h, w, 3), dtype=np.float32)
    overlays = []
    frame_metrics = []
    cam_dist = 3.4

    for f_idx in range(frames):
        params = _eval_face_params(raw, f_idx, frames)
        pts3d = _build_478_face_3d(params)
        rot = _rot_xyz(params["pitch"], params["yaw"], params["roll"])
        rotated = pts3d @ rot.T

        # Perspective projection to 2D image pixels (y flipped to image-down)
        persp = cam_dist / np.clip(cam_dist - rotated[:, 2], 1.0, 10.0)
        pts_px = np.zeros((478, 2), dtype=np.float32)
        pts_px[:, 0] = center_x + rotated[:, 0] * scale_px * persp
        pts_px[:, 1] = center_y - rotated[:, 1] * scale_px * persp

        ov = face_engine._draw_mediapipe_face_overlay(blank, pts_px, overlay_alpha=1.0, dark_bg=True)
        overlays.append(ov)
        frame_metrics.append({
            "frame": f_idx,
            "face_detected": True,
            "mouth_open": round(params["jaw_open"], 4),
            "brow_height": round(params["brow_raise"], 4),
            "smile": round(params["smile"], 4),
            "blink": round(params["blink"], 4),
            "yaw": round(params["yaw"], 2),
            "pitch": round(params["pitch"], 2),
            "roll": round(params["roll"], 2),
        })

    tensor = torch.from_numpy(np.stack(overlays, axis=0)).float().contiguous()
    hint = face_engine.summarize_expression_prompts(frame_metrics)
    return {
        "face_images": tensor,
        "frames": frame_metrics,
        "expression_hint": hint,
        "metadata": {
            "backend": "authored_mediapipe_478",
            "preset": str(raw.get("preset") or "intense_singing"),
            "frame_count": frames,
            "width": w,
            "height": h,
            "fps": FPS,
            "coupled_lyrics": bool(raw.get("couple_lyrics", True) and raw.get("lyric_cues")),
        },
    }


def render_and_save_face_author(
    spec: dict[str, Any],
    *,
    sequence_name: str = "default",
    clip_name: str | None = None,
    output_dir: str | os.PathLike | None = None,
) -> dict[str, Any]:
    """Render authored 478-pt face expression video and save 24 fps CFR MP4 for H3 `@video2`."""
    res = render_authored_face_sequence(spec)
    norm_key = {k: v for k, v in (spec or {}).items() if k != "sequence_name"}
    digest = hashlib.sha256(json.dumps(norm_key, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:12]
    safe_seq = pose_engine._safe_name(sequence_name)
    base_dir = Path(output_dir) if output_dir else face_engine.face_cache_dir(safe_seq)
    if base_dir is None:
        raise RuntimeError("H3MV FaceAuthor: could not resolve output cache directory")
    base_dir.mkdir(parents=True, exist_ok=True)

    stem = pose_engine._safe_name(clip_name or f"face_{res['metadata']['preset']}")
    filename = f"{stem}_{digest}.mp4"
    mp4_path = base_dir / filename
    pose_engine.write_cfr_mp4(res["face_images"], mp4_path, fps=int(FPS))

    subfolder = f"h3_sequences/{safe_seq}/mv_cache/face"
    return {
        "file": {"type": "output", "subfolder": subfolder, "filename": filename},
        "path": str(mp4_path),
        "frames": res["metadata"]["frame_count"],
        "width": res["metadata"]["width"],
        "height": res["metadata"]["height"],
        "expression_hint": res["expression_hint"],
        "metadata": res["metadata"],
        "digest": digest,
    }


def face_preset_catalog() -> list[dict[str, Any]]:
    return [{"id": k, **v} for k, v in FACE_PRESETS.items()]
