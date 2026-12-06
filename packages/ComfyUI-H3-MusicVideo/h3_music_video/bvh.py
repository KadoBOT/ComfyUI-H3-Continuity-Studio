"""Pure-Python BVH / Mixamo motion-capture parser, FK solver, canonical humanoid mapper, and 24fps resampler."""

from __future__ import annotations

import math
import re
from typing import Any

import numpy as np

FPS = 24.0

# Canonical 19-joint humanoid skeleton shared between BVH, 3D Previz Mannequins, and Skeleton Lines.
CANONICAL_JOINTS = (
    "pelvis",      # 0
    "spine",       # 1
    "chest",       # 2
    "neck",        # 3
    "head",        # 4
    "l_shoulder",  # 5
    "l_elbow",     # 6
    "l_wrist",     # 7
    "r_shoulder",  # 8
    "r_elbow",     # 9
    "r_wrist",     # 10
    "l_hip",       # 11
    "l_knee",      # 12
    "l_ankle",     # 13
    "l_foot",      # 14
    "r_hip",       # 15
    "r_knee",      # 16
    "r_ankle",     # 17
    "r_foot",      # 18
)
JOINT_INDEX = {name: i for i, name in enumerate(CANONICAL_JOINTS)}

# Bone name patterns (case-insensitive, stripping Mixamo/namespace prefixes) -> canonical joint name.
_BONE_ALIASES: list[tuple[str, tuple[str, ...]]] = [
    ("pelvis", ("hips", "pelvis", "root", "hip")),
    ("chest", ("spine2", "spine3", "chest", "upperchest", "upperback", "torso")),
    ("spine", ("spine1", "spine", "abdomen", "lowerback", "waist")),
    ("neck", ("neck1", "neck")),
    ("head", ("head", "skull")),
    ("l_shoulder", ("leftarm", "lshoulder", "leftupperarm", "l_upperarm", "left_arm", "larm", "leftshoulder")),
    ("l_elbow", ("leftforearm", "lelbow", "leftlowerarm", "l_forearm", "left_forearm", "lforearm")),
    ("l_wrist", ("lefthand", "lwrist", "l_hand", "left_hand", "lhand")),
    ("r_shoulder", ("rightarm", "rshoulder", "rightupperarm", "r_upperarm", "right_arm", "rarm", "rightshoulder")),
    ("r_elbow", ("rightforearm", "relbow", "rightlowerarm", "r_forearm", "right_forearm", "rforearm")),
    ("r_wrist", ("righthand", "rwrist", "r_hand", "right_hand", "rhand")),
    ("l_hip", ("leftupleg", "lhip", "leftthigh", "l_thigh", "left_hip", "lthigh", "lefthip")),
    ("l_knee", ("leftleg", "lknee", "leftshin", "l_shin", "leftcalf", "left_knee", "lshin", "lleg")),
    ("l_ankle", ("leftfoot", "lankle", "l_foot", "left_foot", "lfoot")),
    ("l_foot", ("lefttoebase", "lefttoe", "ltoe", "leftfootend")),
    ("r_hip", ("rightupleg", "rhip", "rightthigh", "r_thigh", "right_hip", "rthigh", "righthip")),
    ("r_knee", ("rightleg", "rknee", "rightshin", "r_shin", "rightcalf", "right_knee", "rshin", "rleg")),
    ("r_ankle", ("rightfoot", "rankle", "r_foot", "right_foot", "rfoot")),
    ("r_foot", ("righttoebase", "righttoe", "rtoe", "rightfootend")),
]


def _normalize_bone_name(raw: str) -> str:
    s = raw.strip().lower()
    if ":" in s:
        s = s.rsplit(":", 1)[-1]
    return re.sub(r"[\s._-]+", "", s)


def map_bone_with_rank(raw: str) -> tuple[str, int] | None:
    norm = _normalize_bone_name(raw)
    if not norm:
        return None
    for canonical, aliases in _BONE_ALIASES:
        for rank, alias in enumerate(aliases):
            if norm == alias:
                return canonical, rank
    for canonical, aliases in _BONE_ALIASES:
        for rank, alias in enumerate(aliases):
            if norm.endswith(alias):
                return canonical, rank + 100
    return None


def map_bone_name(raw: str) -> str | None:
    hit = map_bone_with_rank(raw)
    return hit[0] if hit is not None else None


def _rot_x(deg: float) -> np.ndarray:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]], dtype=np.float64)


def _rot_y(deg: float) -> np.ndarray:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=np.float64)


def _rot_z(deg: float) -> np.ndarray:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


_AXIS_ROT = {"xrotation": _rot_x, "yrotation": _rot_y, "zrotation": _rot_z}


def parse_bvh(text: str) -> dict[str, Any]:
    """Parse ASCII BVH hierarchy and motion frames into a structured dict."""
    if not isinstance(text, str) or "HIERARCHY" not in text:
        raise ValueError("H3MV BVH: input is not a valid BVH file (missing HIERARCHY header)")

    lines = [ln.strip() for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]
    idx = 0
    nodes: list[dict[str, Any]] = []
    stack: list[int] = []
    channel_count = 0

    # Split hierarchy lines cleanly around inline `{` and `}` so single-line `End Site { OFFSET 0 10 0 }` or
    # `ROOT Hips {` never corrupt joint names or the hierarchy stack.
    hier_stmts: list[str] = []
    while idx < len(lines):
        line = lines[idx]
        idx += 1
        if line.upper() == "HIERARCHY":
            continue
        if line.upper() == "MOTION":
            break
        for seg in re.split(r"([{}])", line):
            s = seg.strip()
            if s:
                hier_stmts.append(s)

    for stmt in hier_stmts:
        parts = stmt.split()
        head = parts[0].upper()
        if head in ("ROOT", "JOINT"):
            name = " ".join(parts[1:]) if len(parts) > 1 else f"joint_{len(nodes)}"
            parent = stack[-1] if stack else -1
            node_idx = len(nodes)
            nodes.append({
                "name": name,
                "parent": parent,
                "offset": [0.0, 0.0, 0.0],
                "channels": [],
                "channel_start": channel_count,
                "is_end": False,
            })
            stack.append(node_idx)
        elif head == "END" and len(parts) >= 2 and parts[1].upper() == "SITE":
            parent = stack[-1] if stack else -1
            parent_name = nodes[parent]["name"] if parent >= 0 else "root"
            node_idx = len(nodes)
            nodes.append({
                "name": f"{parent_name}_End",
                "parent": parent,
                "offset": [0.0, 0.0, 0.0],
                "channels": [],
                "channel_start": channel_count,
                "is_end": True,
            })
            stack.append(node_idx)
        elif head == "OFFSET" and len(parts) >= 4 and stack:
            nodes[stack[-1]]["offset"] = [float(parts[1]), float(parts[2]), float(parts[3])]
        elif head == "CHANNELS" and len(parts) >= 2 and stack:
            n_ch = int(parts[1])
            chs = [c.lower() for c in parts[2:2 + n_ch]]
            nodes[stack[-1]]["channels"] = chs
            nodes[stack[-1]]["channel_start"] = channel_count
            channel_count += len(chs)
        elif head == "}":
            if stack:
                stack.pop()

    if not nodes:
        raise ValueError("H3MV BVH: hierarchy contains no joints")

    frame_count = 0
    frame_time = 1.0 / FPS
    motion_rows: list[list[float]] = []

    while idx < len(lines):
        line = lines[idx]
        idx += 1
        low = line.lower()
        if low.startswith("frames:"):
            frame_count = int(line.split(":", 1)[1].strip())
        elif low.startswith("frame time:"):
            frame_time = float(line.split(":", 1)[1].strip())
        else:
            vals = [float(v) for v in line.split()]
            if len(vals) >= channel_count and channel_count > 0:
                motion_rows.append(vals[:channel_count])

    if not motion_rows:
        motion_rows = [[0.0] * channel_count]
    if frame_time <= 1e-6:
        frame_time = 1.0 / FPS

    src_fps = round(1.0 / frame_time, 4)
    return {
        "nodes": nodes,
        "channel_count": channel_count,
        "frame_count": len(motion_rows),
        "declared_frames": frame_count or len(motion_rows),
        "frame_time": frame_time,
        "src_fps": src_fps,
        "motion": np.asarray(motion_rows, dtype=np.float64),
    }


def solve_fk(parsed: dict[str, Any]) -> np.ndarray:
    """Compute `[T, N_nodes, 3]` world-space 3D joint positions via exact BVH forward kinematics."""
    nodes = parsed["nodes"]
    motion = parsed["motion"]
    t_count = motion.shape[0]
    n_nodes = len(nodes)
    positions = np.zeros((t_count, n_nodes, 3), dtype=np.float64)

    for f_idx in range(t_count):
        row = motion[f_idx]
        world_rot: list[np.ndarray] = [np.eye(3, dtype=np.float64)] * n_nodes
        world_pos: list[np.ndarray] = [np.zeros(3, dtype=np.float64)] * n_nodes
        for i, node in enumerate(nodes):
            parent = node["parent"]
            offset = np.array(node["offset"], dtype=np.float64)
            chs = node["channels"]
            c0 = node["channel_start"]

            local_pos = offset.copy()
            local_rot = np.eye(3, dtype=np.float64)
            for k, ch in enumerate(chs):
                val = float(row[c0 + k])
                if ch == "xposition":
                    local_pos[0] = val if parent < 0 else offset[0] + val
                elif ch == "yposition":
                    local_pos[1] = val if parent < 0 else offset[1] + val
                elif ch == "zposition":
                    local_pos[2] = val if parent < 0 else offset[2] + val
                elif ch in _AXIS_ROT:
                    local_rot = local_rot @ _AXIS_ROT[ch](val)

            if parent < 0:
                world_pos[i] = local_pos
                world_rot[i] = local_rot
            else:
                world_pos[i] = world_pos[parent] + world_rot[parent] @ local_pos
                world_rot[i] = world_rot[parent] @ local_rot
            positions[f_idx, i] = world_pos[i]

    return positions


def _default_rest_pose() -> np.ndarray:
    """Standing neutral 1.72m humanoid canonical 19-joint rest coordinates (Y-up, facing +Z)."""
    pts = np.zeros((len(CANONICAL_JOINTS), 3), dtype=np.float32)
    coords = {
        "pelvis": (0.0, 0.94, 0.0),
        "spine": (0.0, 1.12, 0.0),
        "chest": (0.0, 1.32, 0.0),
        "neck": (0.0, 1.46, 0.0),
        "head": (0.0, 1.63, 0.02),
        "l_shoulder": (0.19, 1.40, 0.0),
        "l_elbow": (0.31, 1.14, 0.02),
        "l_wrist": (0.36, 0.88, 0.06),
        "r_shoulder": (-0.19, 1.40, 0.0),
        "r_elbow": (-0.31, 1.14, 0.02),
        "r_wrist": (-0.36, 0.88, 0.06),
        "l_hip": (0.11, 0.92, 0.0),
        "l_knee": (0.12, 0.50, 0.02),
        "l_ankle": (0.12, 0.08, 0.0),
        "l_foot": (0.12, 0.02, 0.12),
        "r_hip": (-0.11, 0.92, 0.0),
        "r_knee": (-0.12, 0.50, 0.02),
        "r_ankle": (-0.12, 0.08, 0.0),
        "r_foot": (-0.12, 0.02, 0.12),
    }
    for name, xyz in coords.items():
        pts[JOINT_INDEX[name]] = xyz
    return pts


def bvh_to_joint_frames(
    bvh_text: str,
    *,
    target_fps: float = FPS,
    max_frames: int | None = None,
    target_height: float = 1.72,
) -> dict[str, Any]:
    """Parse BVH -> FK -> canonical 19-joint `[T, 19, 3]` array normalized to ~1.72m Y-up at 24 fps CFR."""
    parsed = parse_bvh(bvh_text)
    raw_pos = solve_fk(parsed)  # [T_src, N_nodes, 3]
    nodes = parsed["nodes"]

    mapping: dict[str, int] = {}
    mapping_rank: dict[str, int] = {}
    for i, node in enumerate(nodes):
        if node["is_end"]:
            continue
        hit = map_bone_with_rank(node["name"])
        if hit is not None:
            mapped, rank = hit
            if mapped not in mapping or rank < mapping_rank[mapped]:
                mapping[mapped] = i
                mapping_rank[mapped] = rank
    # Use head End Site if present and no head joint was mapped directly.
    for i, node in enumerate(nodes):
        if node["is_end"] and node["parent"] >= 0:
            p_mapped = map_bone_name(nodes[node["parent"]]["name"])
            if p_mapped == "head" and "head" not in mapping:
                mapping["head"] = i

    t_src = raw_pos.shape[0]
    if abs(parsed["src_fps"] - target_fps) > 1e-2 and t_src > 1:
        t_out = max(1, int(round(t_src * target_fps / parsed["src_fps"])))
        pos = np.linspace(0.0, float(t_src - 1), num=t_out)
        lo = np.floor(pos).astype(np.int64)
        hi = np.clip(lo + 1, 0, t_src - 1)
        alpha = (pos - lo)[:, None, None]
        resampled = raw_pos[lo] * (1.0 - alpha) + raw_pos[hi] * alpha
    else:
        resampled = raw_pos

    if max_frames is not None and resampled.shape[0] > max_frames:
        resampled = resampled[:max_frames]

    t_count = resampled.shape[0]
    # Normalize height using median per-frame vertical span (so jumps never shrink character height)
    # and ground floor using global minimum Y.
    y_min = float(resampled[:, :, 1].min())
    per_frame_spans = resampled[:, :, 1].max(axis=1) - resampled[:, :, 1].min(axis=1)
    raw_h = max(1e-3, float(np.median(per_frame_spans)))
    scale = float(target_height) / raw_h

    pelvis_idx = mapping.get("pelvis", 0)
    origin_xz = resampled[0, pelvis_idx, [0, 2]].copy()

    norm_raw = resampled.copy()
    norm_raw[:, :, 0] = (norm_raw[:, :, 0] - origin_xz[0]) * scale
    norm_raw[:, :, 1] = (norm_raw[:, :, 1] - y_min) * scale
    norm_raw[:, :, 2] = (norm_raw[:, :, 2] - origin_xz[1]) * scale

    rest = _default_rest_pose()
    out = np.broadcast_to(rest[None, :, :], (t_count, len(CANONICAL_JOINTS), 3)).copy()

    # Fill directly mapped joints.
    for joint_name, node_idx in mapping.items():
        out[:, JOINT_INDEX[joint_name]] = norm_raw[:, node_idx].astype(np.float32)

    # Synthesize any unmapped secondary joints smoothly from available neighbors.
    if "spine" not in mapping and "pelvis" in mapping and "chest" in mapping:
        out[:, JOINT_INDEX["spine"]] = 0.5 * (out[:, JOINT_INDEX["pelvis"]] + out[:, JOINT_INDEX["chest"]])
    if "chest" not in mapping and "pelvis" in mapping and "neck" in mapping:
        out[:, JOINT_INDEX["chest"]] = 0.35 * out[:, JOINT_INDEX["pelvis"]] + 0.65 * out[:, JOINT_INDEX["neck"]]
    if "neck" not in mapping and "chest" in mapping and "head" in mapping:
        out[:, JOINT_INDEX["neck"]] = 0.55 * out[:, JOINT_INDEX["chest"]] + 0.45 * out[:, JOINT_INDEX["head"]]
    if "l_foot" not in mapping and "l_ankle" in mapping:
        out[:, JOINT_INDEX["l_foot"]] = out[:, JOINT_INDEX["l_ankle"]] + np.array([0.0, -0.05, 0.11], dtype=np.float32)
    if "r_foot" not in mapping and "r_ankle" in mapping:
        out[:, JOINT_INDEX["r_foot"]] = out[:, JOINT_INDEX["r_ankle"]] + np.array([0.0, -0.05, 0.11], dtype=np.float32)
    # If only pelvis is mapped, translate the rest rig by pelvis delta so it still moves cleanly.
    if len(mapping) <= 2 and "pelvis" in mapping:
        delta = out[:, JOINT_INDEX["pelvis"], :] - rest[JOINT_INDEX["pelvis"]][None, :]
        for j_i in range(len(CANONICAL_JOINTS)):
            if CANONICAL_JOINTS[j_i] not in mapping:
                out[:, j_i, :] = rest[j_i][None, :] + delta

    return {
        "joint_frames": out,  # [T, 19, 3] float32
        "frames": int(t_count),
        "fps": float(target_fps),
        "src_fps": float(parsed["src_fps"]),
        "src_frames": int(parsed["frame_count"]),
        "mapped_joints": sorted(mapping.keys()),
        "total_bvh_nodes": len(nodes),
    }
