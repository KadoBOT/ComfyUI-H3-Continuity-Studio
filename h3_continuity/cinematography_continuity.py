"""180-degree Line-of-Action, Frustum Visibility, Screen-Direction & Eyeline-Match Cinematography Engine.

Pure Python (no torch/ComfyUI runtime imports), mirroring `web/h3c_eyeline_axis.mjs` 1:1.

Coordinate convention (matches `h3_continuity/scene_map.py` and `web/h3c_scene_map_model.mjs`):
- Normalized map coordinates `(x, y)` in `[0, 1]`, scaled by `(width, height)` in pixels.
- `+x` points right on the top-down map; `+y` points down.
- Camera heading `psi = atan2((ty - y) * height, (tx - x) * width)`.
- Camera-space azimuth `phi = wrap(atan2(ym - yc, xm - xc) - psi)` in `(-pi, pi]`:
  - `phi < 0` => screen-left
  - `phi == 0` => screen-center
  - `phi > 0` => screen-right (clockwise turn in `+y`-down coordinates)
- Signed 180-degree Line-of-Action cross product for ordered primary pair `(A, B)`:
  `cross = (B - A) x (Cam - A) = (xb - xa)*(yc - ya) - (yb - ya)*(xc - xa)`
  By projective identity `(A - Cam) x (B - Cam) == (B - A) x (Cam - A)`:
  - `side == +1` (`cross > 0`): Subject A always faces/looks `screen-right` toward B; Subject B faces/looks `screen-left` toward A.
  - `side == -1` (`cross < 0`): Subject A always faces/looks `screen-left` toward B; Subject B faces/looks `screen-right` toward A.
  - `side == 0` (neutral on-axis): camera lies on line AB within `ON_AXIS_SIN_THRESHOLD`.
"""

from __future__ import annotations

import copy
import math
import re
from typing import Any

DEFAULT_WIDTH = 1600
DEFAULT_HEIGHT = 900
DEFAULT_FOV = 55.0
DEFAULT_CAMERA_HEIGHT = 1.5
ON_AXIS_SIN_THRESHOLD = 0.05
CENTER_OFFSET_THRESHOLD = 0.20
DEFAULT_OTS_ANGLE_DEG = 35.0
MIN_OTS_ANGLE_DEG = 30.0
MAX_OTS_ANGLE_DEG = 45.0
DEFAULT_OTS_DISTANCE_RATIO = 0.42
TWO_SHOT_FRUSTUM_FILL = 0.62
CANVAS_MARGIN = 0.02

CAMERA_PRESETS = (
    "reverse_ots",
    "ots_a_to_b",
    "ots_b_to_a",
    "two_shot_master",
    "keep_safe_side",
)

MOTIVATING_BRIDGE_MOVEMENTS = frozenset({
    "180° arc",
    "arc shot",
    "orbit",
    "reverse orbit",
    "bullet time",
    "fpv flythrough",
    "move-arc-180",
    "move-orbit-360",
    "move-fpv",
})

_HEADER_RE = re.compile(r"^(\w+):[ \t]*$", re.M)
_SHOT_ONE_RE = re.compile(r"^\[Shot 1\][^\n]*", re.M)
_DESCRIPTIONS = ("detailed_description", "integrated_multimodal_description")
_EYELINE_CLAUSE_RE = re.compile(
    r"(?:Over [^\n.]+? in the screen-(?:left|center|right) foreground, [^\n.]+? positioned screen-(?:left|center|right) facing [^\n.]+?\."
    r"|[^\n.;]+? positioned screen-(?:left|center|right) facing (?:screen-(?:left|right)|toward camera|away from camera)"
    r"(?: toward [^\n.,;]+?)?(?:, (?:while [^\n.]+? stands screen-(?:left|center|right) facing [^\n.]+?|looking [^\n.]+?|facing [^\n.]+?))?\.)"
)


def _clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def _finite_number(value: Any, fallback: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        return fallback
    return float(value)


def _wrap_angle(angle: float) -> float:
    return math.atan2(math.sin(angle), math.cos(angle))


def _dimensions(layout: dict[str, Any] | None, width: float | None = None, height: float | None = None) -> tuple[float, float]:
    raw_w = width if width is not None else (layout or {}).get("width")
    raw_h = height if height is not None else (layout or {}).get("height")
    w = _finite_number(raw_w, DEFAULT_WIDTH)
    h = _finite_number(raw_h, DEFAULT_HEIGHT)
    return (w if w > 0 else float(DEFAULT_WIDTH)), (h if h > 0 else float(DEFAULT_HEIGHT))


def _camera_of(layout: dict[str, Any] | None) -> dict[str, Any] | None:
    cam = (layout or {}).get("camera")
    if not isinstance(cam, dict):
        return None
    x = _clamp(_finite_number(cam.get("x"), 0.5), 0.0, 1.0)
    y = _clamp(_finite_number(cam.get("y"), 0.8), 0.0, 1.0)
    tx = _clamp(_finite_number(cam.get("tx"), 0.5), 0.0, 1.0)
    ty = _clamp(_finite_number(cam.get("ty"), 0.4), 0.0, 1.0)
    if x == tx and y == ty:
        ty = max(0.0, y - 0.1) if y > 0.0 else 0.1
    return {
        "x": x,
        "y": y,
        "tx": tx,
        "ty": ty,
        "fov": _clamp(_finite_number(cam.get("fov"), DEFAULT_FOV), 5.0, 170.0),
        "height": _clamp(_finite_number(cam.get("height"), DEFAULT_CAMERA_HEIGHT), 0.0, 10000.0),
        "label": str(cam.get("label") or "CAMERA").strip()[:40] or "CAMERA",
        "color": str(cam.get("color") or "#ffffff").strip().lower()
        if isinstance(cam.get("color"), str) and re.match(r"^#[0-9a-fA-F]{6}$", cam.get("color", ""))
        else "#ffffff",
    }


def _markers_of(layout: dict[str, Any] | None) -> list[dict[str, Any]]:
    raw = (layout or {}).get("markers")
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        marker_id = str(item.get("id") or f"m{idx + 1}").strip()[:40] or f"m{idx + 1}"
        entry: dict[str, Any] = {
            "id": marker_id,
            "x": _clamp(_finite_number(item.get("x"), 0.5), 0.0, 1.0),
            "y": _clamp(_finite_number(item.get("y"), 0.5), 0.0, 1.0),
            "label": str(item.get("label") or "").strip()[:60],
            "text": str(item.get("text") or "").strip()[:3],
            "icon": str(item.get("icon") or "dot"),
        }
        entity = item.get("entity")
        if isinstance(entity, str) and entity.strip():
            entry["entity"] = entity.strip()
        out.append(entry)
    return out


def _entity_map(bible: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    entities = (bible or {}).get("entities") if isinstance(bible, dict) else None
    if not isinstance(entities, list):
        return {}
    return {
        str(item["id"]): item
        for item in entities
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
    }


def _marker_in_frustum(marker: dict[str, Any], camera: dict[str, Any] | None, width: float, height: float) -> bool:
    if not camera:
        return False
    px, py = camera["x"] * width, camera["y"] * height
    heading = math.atan2(camera["ty"] * height - py, camera["tx"] * width - px)
    half = math.radians(camera["fov"]) / 2.0
    dx, dy = marker["x"] * width - px, marker["y"] * height - py
    dist = math.hypot(dx, dy)
    if dist <= 1e-6:
        return False
    angle = _wrap_angle(math.atan2(dy, dx) - heading)
    return abs(angle) <= half


def select_primary_subjects(
    layout: dict[str, Any] | None,
    *,
    subject_a_id: str | None = None,
    subject_b_id: str | None = None,
    bible: dict[str, Any] | None = None,
    cast: dict[str, str] | None = None,
    width: float | None = None,
    height: float | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Select the two primary on-set subjects `(A, B)` from `layout` deterministically."""
    markers = _markers_of(layout)
    if len(markers) < 2:
        return (markers[0] if markers else None), None

    by_id = {m["id"]: m for m in markers}
    if (
        subject_a_id
        and subject_b_id
        and subject_a_id != subject_b_id
        and subject_a_id in by_id
        and subject_b_id in by_id
    ):
        return by_id[subject_a_id], by_id[subject_b_id]

    w, h = _dimensions(layout, width, height)
    camera = _camera_of(layout)
    entities = _entity_map(bible)
    cast_entities = set((cast or {}).values()) if isinstance(cast, dict) else set()

    def score(idx_marker: tuple[int, dict[str, Any]]) -> tuple[int, int]:
        idx, m = idx_marker
        pts = 0
        ent_id = m.get("entity")
        if ent_id:
            ent = entities.get(ent_id)
            if ent is None or ent.get("kind", "character") == "character":
                pts += 40
            else:
                pts += 25
            if ent_id in cast_entities:
                pts += 10
        if m.get("icon") in ("person", "paw"):
            pts += 15
        if _marker_in_frustum(m, camera, w, h):
            pts += 8
        if m.get("label"):
            pts += 4
        return (-pts, idx)

    if subject_a_id and subject_a_id in by_id:
        rest = [(i, m) for i, m in enumerate(markers) if m["id"] != subject_a_id]
        rest.sort(key=score)
        return by_id[subject_a_id], rest[0][1]

    if subject_b_id and subject_b_id in by_id:
        rest = [(i, m) for i, m in enumerate(markers) if m["id"] != subject_b_id]
        rest.sort(key=score)
        return rest[0][1], by_id[subject_b_id]

    ranked = sorted(enumerate(markers), key=score)[:2]
    # Keep relative marker-list order among the chosen top 2 for stable A/B ordering.
    ranked.sort(key=lambda pair: pair[0])
    return ranked[0][1], ranked[1][1]


def resolve_subject_name(
    marker: dict[str, Any],
    *,
    cast: dict[str, str] | None = None,
    bible: dict[str, Any] | None = None,
    prompt: str = "",
) -> str:
    """Resolve a marker's prompt-ready display/tag name (`<Subject N>`, Cast entity name, or marker label)."""
    entity_id = marker.get("entity")
    if isinstance(entity_id, str) and entity_id:
        if isinstance(cast, dict):
            in_prompt = next(
                (tag for tag, target in cast.items() if target == entity_id and prompt and tag in prompt),
                None,
            )
            if in_prompt:
                return in_prompt
            any_tag = next((tag for tag, target in cast.items() if target == entity_id), None)
            if any_tag:
                return any_tag
        ent = _entity_map(bible).get(entity_id)
        if ent and isinstance(ent.get("name"), str) and ent["name"].strip():
            return ent["name"].strip()
    if marker.get("label"):
        return str(marker["label"]).strip()
    if marker.get("text"):
        return str(marker["text"]).strip()
    return str(marker.get("id") or "Subject")


def match_subject_in_layout(
    subject: dict[str, Any],
    other_layout: dict[str, Any] | None,
    *,
    exclude_ids: set[str] | None = None,
) -> dict[str, Any] | None:
    """Find `subject`'s corresponding marker in `other_layout` by `entity`, then `id`, then case-insensitive `label`."""
    candidates = [
        m for m in _markers_of(other_layout)
        if not exclude_ids or m["id"] not in exclude_ids
    ]
    if not candidates:
        return None
    ent = subject.get("entity")
    if isinstance(ent, str) and ent:
        hit = next((m for m in candidates if m.get("entity") == ent), None)
        if hit is not None:
            return hit
    sid = subject.get("id")
    if isinstance(sid, str) and sid:
        hit = next((m for m in candidates if m.get("id") == sid), None)
        if hit is not None:
            return hit
    label = str(subject.get("label") or "").strip().lower()
    if label:
        hit = next((m for m in candidates if str(m.get("label") or "").strip().lower() == label), None)
        if hit is not None:
            return hit
    return None


def compute_axis_side(
    point_a: dict[str, Any],
    point_b: dict[str, Any],
    point_cam: dict[str, Any],
    width: float = DEFAULT_WIDTH,
    height: float = DEFAULT_HEIGHT,
    *,
    on_axis_sin_threshold: float = ON_AXIS_SIN_THRESHOLD,
) -> dict[str, Any]:
    """Compute signed 180-degree Line-of-Action side `sign((p_B - p_A) x (p_cam - p_A))` in pixel space."""
    w = width if width > 0 else float(DEFAULT_WIDTH)
    h = height if height > 0 else float(DEFAULT_HEIGHT)
    ax, ay = _finite_number(point_a.get("x"), 0.5) * w, _finite_number(point_a.get("y"), 0.5) * h
    bx, by = _finite_number(point_b.get("x"), 0.5) * w, _finite_number(point_b.get("y"), 0.5) * h
    cx, cy = _finite_number(point_cam.get("x"), 0.5) * w, _finite_number(point_cam.get("y"), 0.5) * h

    abx, aby = bx - ax, by - ay
    axis_length = math.hypot(abx, aby)
    if axis_length <= 1e-6:
        return {
            "side": 0,
            "cross": 0.0,
            "perp_distance": 0.0,
            "sin_elevation": 0.0,
            "axis_length": 0.0,
            "degenerate": True,
        }

    cross = abx * (cy - ay) - aby * (cx - ax)
    perp_distance = cross / axis_length
    mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
    mid_distance = math.hypot(cx - mx, cy - my)
    sin_elevation = abs(perp_distance) / max(axis_length, mid_distance, 1e-6)

    if sin_elevation <= on_axis_sin_threshold:
        side = 0
    else:
        side = 1 if cross > 0 else -1

    return {
        "side": side,
        "cross": cross,
        "perp_distance": perp_distance,
        "sin_elevation": sin_elevation,
        "axis_length": axis_length,
        "degenerate": False,
    }


def choose_default_safe_side(
    point_a: dict[str, Any],
    point_b: dict[str, Any],
    camera: dict[str, Any] | None = None,
    width: float = DEFAULT_WIDTH,
    height: float = DEFAULT_HEIGHT,
) -> int:
    """Pick `+1` or `-1` when no prior shot established the 180-degree side."""
    if camera is not None:
        info = compute_axis_side(point_a, point_b, camera, width, height)
        if info["side"] in (-1, 1):
            return int(info["side"])

    w = width if width > 0 else float(DEFAULT_WIDTH)
    h = height if height > 0 else float(DEFAULT_HEIGHT)
    ax, ay = _finite_number(point_a.get("x"), 0.5) * w, _finite_number(point_a.get("y"), 0.5) * h
    bx, by = _finite_number(point_b.get("x"), 0.5) * w, _finite_number(point_b.get("y"), 0.5) * h
    abx, aby = bx - ax, by - ay
    length = math.hypot(abx, aby)
    if length <= 1e-6:
        return 1
    ux, uy = abx / length, aby / length
    # n_+ = (-uy, ux) has `(B - A) x n_+ > 0` (`side = +1`).
    nx, ny = -uy, ux
    mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
    # Prefer the half-plane whose normal points closer to the map centre `(w/2, h/2)` so there is room for the camera.
    to_center_dot = (0.5 * w - mx) * nx + (0.5 * h - my) * ny
    return 1 if to_center_dot >= -1e-6 else -1


def _subject_metrics(
    subject: dict[str, Any],
    partner: dict[str, Any],
    name: str,
    partner_name: str,
    is_subject_a: bool,
    camera: dict[str, Any],
    axis_side: int,
    width: float,
    height: float,
) -> dict[str, Any]:
    cx, cy = camera["x"] * width, camera["y"] * height
    heading = math.atan2(camera["ty"] * height - cy, camera["tx"] * width - cx)
    half_fov = math.radians(camera["fov"]) / 2.0

    sx, sy = subject["x"] * width, subject["y"] * height
    px, py = partner["x"] * width, partner["y"] * height

    dx, dy = sx - cx, sy - cy
    distance = math.hypot(dx, dy)
    azimuth_rad = _wrap_angle(math.atan2(dy, dx) - heading) if distance > 1e-6 else 0.0
    azimuth_deg = math.degrees(azimuth_rad)
    frustum_offset = azimuth_rad / half_fov if half_fov > 1e-6 else 0.0
    in_frustum = bool(distance > 1e-6 and abs(azimuth_rad) <= half_fov)

    if in_frustum:
        if abs(frustum_offset) <= CENTER_OFFSET_THRESHOLD:
            screen_position = "screen-center"
        elif frustum_offset < 0:
            screen_position = "screen-left"
        else:
            screen_position = "screen-right"
    else:
        screen_position = "off-screen-left" if azimuth_rad < 0 else "off-screen-right"

    # By projective identity `(A - C) x (B - C) == (B - A) x (C - A)`:
    # On `axis_side == +1`, A's gaze toward B projects to screen-right and B's gaze toward A projects to screen-left.
    effective_gaze_sign = axis_side if is_subject_a else -axis_side
    if effective_gaze_sign > 0:
        facing_dir = "screen-right"
        eyeline = "looking screen-right"
    elif effective_gaze_sign < 0:
        facing_dir = "screen-left"
        eyeline = "looking screen-left"
    else:
        gaze_to_cam_dot = (px - sx) * (cx - sx) + (py - sy) * (cy - sy)
        if gaze_to_cam_dot >= 0:
            facing_dir = "toward camera"
            eyeline = "looking toward camera"
        else:
            facing_dir = "away from camera"
            eyeline = "facing away toward background"

    partner_in_frustum = _marker_in_frustum(partner, camera, width, height)
    if in_frustum and partner_in_frustum and effective_gaze_sign != 0:
        clause = f"{name} positioned {screen_position} facing {facing_dir} toward {partner_name}"
    elif in_frustum:
        clause = f"{name} positioned {screen_position} facing {facing_dir}"
    else:
        clause = ""

    return {
        "id": subject["id"],
        "name": name,
        "label": subject.get("label", ""),
        "entity": subject.get("entity", ""),
        "x": subject["x"],
        "y": subject["y"],
        "azimuth_rad": azimuth_rad,
        "azimuth_deg": round(azimuth_deg, 3),
        "frustum_offset": round(frustum_offset, 4),
        "distance": distance,
        "in_frustum": in_frustum,
        "screen_position": screen_position,
        "facing_dir": facing_dir,
        "eyeline": eyeline,
        "clause": clause,
    }


def _compose_shot_clause(sub_a: dict[str, Any], sub_b: dict[str, Any], framing_kind: str) -> str:
    if framing_kind == "ots_a_to_b" and sub_a["in_frustum"] and sub_b["in_frustum"]:
        return (
            f"Over {sub_a['name']} in the {sub_a['screen_position']} foreground, "
            f"{sub_b['name']} positioned {sub_b['screen_position']} facing {sub_b['facing_dir']} toward {sub_a['name']}."
        )
    if framing_kind == "ots_b_to_a" and sub_a["in_frustum"] and sub_b["in_frustum"]:
        return (
            f"Over {sub_b['name']} in the {sub_b['screen_position']} foreground, "
            f"{sub_a['name']} positioned {sub_a['screen_position']} facing {sub_a['facing_dir']} toward {sub_b['name']}."
        )
    if sub_a["in_frustum"] and sub_b["in_frustum"]:
        first, second = (sub_a, sub_b) if sub_a["azimuth_rad"] <= sub_b["azimuth_rad"] else (sub_b, sub_a)
        return (
            f"{first['name']} positioned {first['screen_position']} facing {first['facing_dir']} toward {second['name']}, "
            f"while {second['name']} stands {second['screen_position']} facing {second['facing_dir']} toward {first['name']}."
        )
    if sub_a["in_frustum"]:
        return f"{sub_a['name']} positioned {sub_a['screen_position']} facing {sub_a['facing_dir']}, {sub_a['eyeline']}."
    if sub_b["in_frustum"]:
        return f"{sub_b['name']} positioned {sub_b['screen_position']} facing {sub_b['facing_dir']}, {sub_b['eyeline']}."
    return ""


def analyze_layout(
    layout: dict[str, Any] | None,
    *,
    width: float | None = None,
    height: float | None = None,
    subject_a_id: str | None = None,
    subject_b_id: str | None = None,
    cast: dict[str, str] | None = None,
    bible: dict[str, Any] | None = None,
    prompt: str = "",
) -> dict[str, Any]:
    """Analyze 180-degree Line-of-Action side, frustum visibility, screen direction & eyelines for one layout."""
    w, h = _dimensions(layout, width, height)
    marker_a, marker_b = select_primary_subjects(
        layout,
        subject_a_id=subject_a_id,
        subject_b_id=subject_b_id,
        bible=bible,
        cast=cast,
        width=w,
        height=h,
    )
    camera = _camera_of(layout)
    if marker_a is None or marker_b is None:
        return {
            "has_pair": False,
            "has_camera": camera is not None,
            "width": w,
            "height": h,
            "axis": None,
            "subjects": [],
            "framing_kind": "insufficient_subjects",
            "eyelines_reciprocal": False,
            "clause": "",
        }

    name_a = resolve_subject_name(marker_a, cast=cast, bible=bible, prompt=prompt)
    name_b = resolve_subject_name(marker_b, cast=cast, bible=bible, prompt=prompt)
    if name_a == name_b:
        name_a = f"{name_a} ({marker_a['id']})"
        name_b = f"{name_b} ({marker_b['id']})"

    if camera is None:
        return {
            "has_pair": True,
            "has_camera": False,
            "width": w,
            "height": h,
            "axis": None,
            "subjects": [
                {"id": marker_a["id"], "name": name_a, "label": marker_a.get("label", ""), "x": marker_a["x"], "y": marker_a["y"]},
                {"id": marker_b["id"], "name": name_b, "label": marker_b.get("label", ""), "x": marker_b["x"], "y": marker_b["y"]},
            ],
            "framing_kind": "no_camera",
            "eyelines_reciprocal": False,
            "clause": "",
        }

    axis = compute_axis_side(marker_a, marker_b, camera, w, h)
    sub_a = _subject_metrics(marker_a, marker_b, name_a, name_b, True, camera, axis["side"], w, h)
    sub_b = _subject_metrics(marker_b, marker_a, name_b, name_a, False, camera, axis["side"], w, h)

    if sub_a["in_frustum"] and sub_b["in_frustum"]:
        if sub_a["distance"] < 0.72 * sub_b["distance"] and abs(sub_b["azimuth_rad"]) <= abs(sub_a["azimuth_rad"]) + 0.05:
            framing_kind = "ots_a_to_b"
        elif sub_b["distance"] < 0.72 * sub_a["distance"] and abs(sub_a["azimuth_rad"]) <= abs(sub_b["azimuth_rad"]) + 0.05:
            framing_kind = "ots_b_to_a"
        else:
            framing_kind = "two_shot"
    elif sub_a["in_frustum"]:
        framing_kind = "single_a"
    elif sub_b["in_frustum"]:
        framing_kind = "single_b"
    else:
        framing_kind = "off_frame"

    reciprocal = (
        (sub_a["eyeline"] == "looking screen-right" and sub_b["eyeline"] == "looking screen-left")
        or (sub_a["eyeline"] == "looking screen-left" and sub_b["eyeline"] == "looking screen-right")
    )
    clause = _compose_shot_clause(sub_a, sub_b, framing_kind)

    return {
        "has_pair": True,
        "has_camera": True,
        "width": w,
        "height": h,
        "axis": axis,
        "subjects": [sub_a, sub_b],
        "framing_kind": framing_kind,
        "eyelines_reciprocal": reciprocal,
        "clause": clause,
    }


def _clamp_ray_to_canvas(
    origin_x: float,
    origin_y: float,
    target_x: float,
    target_y: float,
    width: float,
    height: float,
    margin: float = CANVAS_MARGIN,
) -> tuple[float, float]:
    """Clamp `target` along ray `origin -> target` into the canvas box so camera angle & safe side are preserved."""
    for pad in (margin, 0.002, 0.0):
        min_x, max_x = pad * width, (1.0 - pad) * width
        min_y, max_y = pad * height, (1.0 - pad) * height
        if min_x <= origin_x <= max_x and min_y <= origin_y <= max_y:
            dx, dy = target_x - origin_x, target_y - origin_y
            t = 1.0
            if dx > 1e-9:
                t = min(t, (max_x - origin_x) / dx)
            elif dx < -1e-9:
                t = min(t, (min_x - origin_x) / dx)
            if dy > 1e-9:
                t = min(t, (max_y - origin_y) / dy)
            elif dy < -1e-9:
                t = min(t, (min_y - origin_y) / dy)
            t = _clamp(t, 0.0, 1.0)
            return (
                _clamp(origin_x + t * dx, 0.0, width),
                _clamp(origin_y + t * dy, 0.0, height),
            )
    return _clamp(target_x, 0.0, width), _clamp(target_y, 0.0, height)


def _finalize_camera(
    base_camera: dict[str, Any] | None,
    cx: float,
    cy: float,
    tx: float,
    ty: float,
    width: float,
    height: float,
) -> dict[str, Any]:
    look = base_camera or {
        "fov": DEFAULT_FOV,
        "height": DEFAULT_CAMERA_HEIGHT,
        "label": "CAMERA",
        "color": "#ffffff",
    }
    nx = _clamp(cx / width, 0.0, 1.0)
    ny = _clamp(cy / height, 0.0, 1.0)
    ntx = _clamp(tx / width, 0.0, 1.0)
    nty = _clamp(ty / height, 0.0, 1.0)
    if math.hypot(ntx - nx, nty - ny) < 1e-4:
        nty = _clamp(ny - 0.1 if ny > 0.1 else ny + 0.1, 0.0, 1.0)
    return {
        "fov": look["fov"],
        "height": look["height"],
        "label": look["label"],
        "color": look["color"],
        "x": round(nx, 6),
        "y": round(ny, 6),
        "tx": round(ntx, 6),
        "ty": round(nty, 6),
    }


def _camera_direction_preference(
    marker_a: dict[str, Any],
    marker_b: dict[str, Any],
    cam: dict[str, Any],
    width: float,
    height: float,
) -> str | None:
    cx, cy = cam["x"] * width, cam["y"] * height
    ax, ay = marker_a["x"] * width, marker_a["y"] * height
    bx, by = marker_b["x"] * width, marker_b["y"] * height
    dist_a = math.hypot(ax - cx, ay - cy)
    dist_b = math.hypot(bx - cx, by - cy)
    if abs(dist_a - dist_b) > 0.04 * max(dist_a, dist_b, 1.0):
        # If standing near A (OTS A -> B), reverse is OTS B -> A; if near B (OTS B -> A), reverse is OTS A -> B.
        return "ots_b_to_a" if dist_a < dist_b else "ots_a_to_b"
    tx, ty = cam["tx"] * width, cam["ty"] * height
    aim_a = math.hypot(ax - tx, ay - ty)
    aim_b = math.hypot(bx - tx, by - ty)
    if abs(aim_a - aim_b) > 1e-3:
        return "ots_b_to_a" if aim_b < aim_a else "ots_a_to_b"
    return None


def _resolve_reverse_ots_direction(
    marker_a: dict[str, Any],
    marker_b: dict[str, Any],
    current_camera: dict[str, Any] | None,
    previous_layout: dict[str, Any] | None,
    width: float,
    height: float,
) -> str:
    """Choose `'ots_b_to_a'` if current/previous camera favors A->B, else `'ots_a_to_b'`."""
    if current_camera is not None:
        pref = _camera_direction_preference(marker_a, marker_b, current_camera, width, height)
        if pref is not None:
            return pref

    if previous_layout is not None:
        prev_cam = _camera_of(previous_layout)
        pa = match_subject_in_layout(marker_a, previous_layout)
        pb = match_subject_in_layout(marker_b, previous_layout, exclude_ids={pa["id"]} if pa else None)
        if prev_cam is not None and pa is not None and pb is not None:
            pw, ph = _dimensions(previous_layout)
            pref = _camera_direction_preference(pa, pb, prev_cam, pw, ph)
            if pref is not None:
                return pref

    return "ots_a_to_b"


def build_camera_preset(
    layout: dict[str, Any],
    preset: str,
    *,
    safe_side: int | None = None,
    subject_a_id: str | None = None,
    subject_b_id: str | None = None,
    ots_angle_deg: float = DEFAULT_OTS_ANGLE_DEG,
    previous_layout: dict[str, Any] | None = None,
    bible: dict[str, Any] | None = None,
    cast: dict[str, str] | None = None,
    width: float | None = None,
    height: float | None = None,
) -> dict[str, Any]:
    """Compute a 1-click Cinematography Camera Rig preset respecting `safe_side` of the 180-degree Line-of-Action.

    Returns `{"changed": bool, "preset": resolved_preset, "safe_side": int, "camera": dict, "layout": dict}`.
    """
    if preset not in CAMERA_PRESETS:
        raise ValueError(f"Unknown cinematography camera preset {preset!r}; expected one of {CAMERA_PRESETS}")

    w, h = _dimensions(layout, width, height)
    marker_a, marker_b = select_primary_subjects(
        layout,
        subject_a_id=subject_a_id,
        subject_b_id=subject_b_id,
        bible=bible,
        cast=cast,
        width=w,
        height=h,
    )
    current_cam = _camera_of(layout)
    if marker_a is None or marker_b is None:
        return {
            "changed": False,
            "preset": preset,
            "safe_side": 0,
            "camera": current_cam,
            "layout": copy.deepcopy(layout),
        }

    target_side = (
        int(safe_side)
        if safe_side in (-1, 1)
        else choose_default_safe_side(marker_a, marker_b, current_cam, w, h)
    )

    ax, ay = marker_a["x"] * w, marker_a["y"] * h
    bx, by = marker_b["x"] * w, marker_b["y"] * h
    abx, aby = bx - ax, by - ay
    length = math.hypot(abx, aby)
    if length <= 1e-6:
        return {
            "changed": False,
            "preset": preset,
            "safe_side": 0,
            "camera": current_cam,
            "layout": copy.deepcopy(layout),
        }

    ux, uy = abx / length, aby / length
    # Unit normal into `target_side` half-plane: `(B - A) x n_s = target_side * length`.
    nx, ny = target_side * (-uy), target_side * ux
    mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
    fov = current_cam["fov"] if current_cam else DEFAULT_FOV
    half_fov = math.radians(fov) / 2.0

    resolved_preset = (
        _resolve_reverse_ots_direction(marker_a, marker_b, current_cam, previous_layout, w, h)
        if preset == "reverse_ots"
        else preset
    )

    if resolved_preset in ("ots_a_to_b", "ots_b_to_a"):
        theta = math.radians(_clamp(_finite_number(ots_angle_deg, DEFAULT_OTS_ANGLE_DEG), MIN_OTS_ANGLE_DEG, MAX_OTS_ANGLE_DEG))
        if resolved_preset == "ots_a_to_b":
            sx, sy, tx_act, ty_act = ax, ay, bx, by
            back_x, back_y = -ux, -uy
        else:
            sx, sy, tx_act, ty_act = bx, by, ax, ay
            back_x, back_y = ux, uy

        dist = max(0.06 * min(w, h), DEFAULT_OTS_DISTANCE_RATIO * length)
        raw_cx = sx + dist * (math.cos(theta) * back_x + math.sin(theta) * nx)
        raw_cy = sy + dist * (math.cos(theta) * back_y + math.sin(theta) * ny)
        cx, cy = _clamp_ray_to_canvas(sx, sy, raw_cx, raw_cy, w, h)

        # Aim between focal actor `T` and foreground shoulder `S`, capped to `0.35 * half_fov` from `T`
        # so `T` always stays comfortably inside the frustum even on tight telephoto lenses.
        ang_t = math.atan2(ty_act - cy, tx_act - cx)
        ang_s = math.atan2(sy - cy, sx - cx)
        delta_ts = _wrap_angle(ang_s - ang_t)
        aim_shift = math.copysign(min(abs(delta_ts) * 0.36, half_fov * 0.35), delta_ts)
        aim_angle = ang_t + aim_shift
        aim_len = max(0.15 * min(w, h), 0.85 * math.hypot(tx_act - cx, ty_act - cy))
        aim_x, aim_y = _clamp_ray_to_canvas(cx, cy, cx + aim_len * math.cos(aim_angle), cy + aim_len * math.sin(aim_angle), w, h, margin=0.005)
        next_cam = _finalize_camera(current_cam, cx, cy, aim_x, aim_y, w, h)

    elif resolved_preset == "two_shot_master":
        tan_fill = math.tan(max(math.radians(4.0), min(math.radians(72.0), TWO_SHOT_FRUSTUM_FILL * half_fov)))
        master_dist = max(0.35 * length, (0.5 * length) / max(tan_fill, 0.12))
        raw_cx = mx + master_dist * nx
        raw_cy = my + master_dist * ny
        cx, cy = _clamp_ray_to_canvas(mx, my, raw_cx, raw_cy, w, h)
        actual_dist = math.hypot(cx - mx, cy - my)
        needed_half = math.atan2(0.5 * length, max(actual_dist, 1e-6))
        cam_base = dict(current_cam) if current_cam else {
            "fov": DEFAULT_FOV,
            "height": DEFAULT_CAMERA_HEIGHT,
            "label": "CAMERA",
            "color": "#ffffff",
        }
        if needed_half > 0.85 * half_fov:
            widened_fov = min(130.0, max(fov, float(math.ceil(math.degrees(2.0 * needed_half / 0.78)))))
            cam_base["fov"] = widened_fov
        next_cam = _finalize_camera(cam_base, cx, cy, mx, my, w, h)

    else:  # keep_safe_side
        if current_cam is None:
            return build_camera_preset(
                layout,
                "two_shot_master",
                safe_side=target_side,
                subject_a_id=marker_a["id"],
                subject_b_id=marker_b["id"],
                bible=bible,
                cast=cast,
                width=w,
                height=h,
            )
        axis_now = compute_axis_side(marker_a, marker_b, current_cam, w, h)
        if axis_now["side"] == target_side:
            return {
                "changed": False,
                "preset": resolved_preset,
                "safe_side": target_side,
                "camera": current_cam,
                "layout": copy.deepcopy(layout),
            }
        cx0, cy0 = current_cam["x"] * w, current_cam["y"] * h
        tx0, ty0 = current_cam["tx"] * w, current_cam["ty"] * h
        # Orthonormal basis `(u, n_+)` around `A`: `Q - A = alpha * u + beta * n_+`.
        n_plus_x, n_plus_y = -uy, ux
        alpha_c = (cx0 - ax) * ux + (cy0 - ay) * uy
        beta_c = (cx0 - ax) * n_plus_x + (cy0 - ay) * n_plus_y
        alpha_t = (tx0 - ax) * ux + (ty0 - ay) * uy
        beta_t = (tx0 - ax) * n_plus_x + (ty0 - ay) * n_plus_y

        if axis_now["side"] == -target_side:
            # Exact Euclidean reflection across line AB: negate perpendicular coordinate `beta`.
            ref_cx = ax + alpha_c * ux - beta_c * n_plus_x
            ref_cy = ay + alpha_c * uy - beta_c * n_plus_y
            ref_tx = ax + alpha_t * ux - beta_t * n_plus_x
            ref_ty = ay + alpha_t * uy - beta_t * n_plus_y
        else:
            # Neutral on-axis camera (`side == 0`): nudge onto `target_side` while preserving focal framing.
            nudge = max(0.25 * length, 0.08 * min(w, h))
            ref_cx = ax + alpha_c * ux + nudge * nx
            ref_cy = ay + alpha_c * uy + nudge * ny
            ref_tx, ref_ty = tx0, ty0

        foot_x = _clamp(ax + _clamp(alpha_c, 0.0, length) * ux, 0.0, w)
        foot_y = _clamp(ay + _clamp(alpha_c, 0.0, length) * uy, 0.0, h)
        cx, cy = _clamp_ray_to_canvas(foot_x, foot_y, ref_cx, ref_cy, w, h)
        aim_x, aim_y = _clamp_ray_to_canvas(cx, cy, ref_tx, ref_ty, w, h, margin=0.005)
        next_cam = _finalize_camera(current_cam, cx, cy, aim_x, aim_y, w, h)

    next_layout = copy.deepcopy(layout)
    next_layout["camera"] = next_cam
    changed = current_cam is None or any(
        abs(next_cam[k] - current_cam[k]) > 1e-6 for k in ("x", "y", "tx", "ty", "fov")
    )
    return {
        "changed": changed,
        "preset": resolved_preset,
        "safe_side": target_side,
        "camera": next_cam,
        "layout": next_layout,
    }


def _has_motivating_bridge(timeline: Any, box_id: str) -> bool:
    bridges = getattr(timeline, "all_bridges", None)
    if bridges is None and isinstance(timeline, dict):
        bridges = timeline.get("bridges") or []
    for bridge in bridges or []:
        if not isinstance(bridge, dict) or bridge.get("before") != box_id or bridge.get("bypass") is True:
            continue
        cam = bridge.get("camera")
        if isinstance(cam, dict):
            for key in ("movement_id", "movement", "secondary_movement_id", "secondary_movement"):
                val = str(cam.get(key) or "").strip().lower()
                if val in MOTIVATING_BRIDGE_MOVEMENTS:
                    return True
    return False


def analyze_clip_continuity(
    timeline: Any,
    index: int,
    *,
    phase: str = "opening",
    subject_a_id: str | None = None,
    subject_b_id: str | None = None,
    layout_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate 180-degree Line-of-Action & screen-direction continuity for clip `index` (`'opening'` or `'end'`)."""
    from . import scene_maps, timeline as rules

    parsed = rules.parse(timeline) if isinstance(timeline, str) else timeline
    if index < 0 or index >= len(parsed.boxes):
        raise IndexError(f"Clip index {index} out of range for timeline with {len(parsed.boxes)} boxes")

    box = parsed.boxes[index]
    resolved = scene_maps.resolve(parsed, index)
    track_indices = rules.track_indices(parsed, index)
    pos = track_indices.index(index) if index in track_indices else 0
    if pos == 0:
        join = "first"
    elif (box.cut and box.new_scene) or bool(box.plate_changes):
        join = "new_scene"
    elif box.cut or rules.previous_index(parsed, index) is None:
        join = "cut"
    else:
        join = "continue"

    if resolved is None and layout_override is None:
        return {
            "index": index,
            "box_id": box.id,
            "phase": phase,
            "map_on": False,
            "join": join,
            "status": "map_off",
            "axis_crossed": False,
            "motivated_by": "",
            "reference_side": None,
            "reference_clip_index": None,
            "safe_side": None,
            "current_side": None,
            "warning": "",
            "shot": None,
        }

    layout = layout_override if layout_override is not None else resolved["end" if phase == "end" else "opening"]
    w = (layout.get("width") if isinstance(layout, dict) else None) or (resolved["width"] if resolved else None) or DEFAULT_WIDTH
    h = (layout.get("height") if isinstance(layout, dict) else None) or (resolved["height"] if resolved else None) or DEFAULT_HEIGHT
    cast = parsed.story[index].get("cast", {}) if index < len(parsed.story) and isinstance(parsed.story[index], dict) else {}
    try:
        prompt_text = rules.assemble_prompt(parsed, index)
    except Exception:
        prompt_text = box.prompt or ""

    shot = analyze_layout(
        layout,
        width=w,
        height=h,
        subject_a_id=subject_a_id,
        subject_b_id=subject_b_id,
        cast=cast,
        bible=parsed.bible,
        prompt=prompt_text,
    )

    if not shot["has_pair"]:
        return {
            "index": index,
            "box_id": box.id,
            "phase": phase,
            "map_on": True,
            "join": join,
            "status": "insufficient_subjects",
            "axis_crossed": False,
            "motivated_by": "",
            "reference_side": None,
            "reference_clip_index": None,
            "safe_side": None,
            "current_side": None,
            "warning": "",
            "shot": shot,
        }

    marker_a, marker_b = select_primary_subjects(
        layout,
        subject_a_id=subject_a_id,
        subject_b_id=subject_b_id,
        bible=parsed.bible,
        cast=cast,
        width=w,
        height=h,
    )
    current_side = shot["axis"]["side"] if shot["has_camera"] and shot["axis"] else None

    reference_side: int | None = None
    reference_clip_index: int | None = None
    motivated_by = ""

    # Walk backward inside the same scene (`join !== 'new_scene'`) to find the established 180-degree side.
    if join not in ("first", "new_scene") and marker_a is not None and marker_b is not None:
        for p in range(pos - 1, -1, -1):
            prev_idx = track_indices[p]
            prev_res = scene_maps.resolve(parsed, prev_idx)
            if prev_res is not None:
                prev_end = prev_res["end"]
                prev_cam = _camera_of(prev_end)
                pa = match_subject_in_layout(marker_a, prev_end)
                pb = match_subject_in_layout(marker_b, prev_end, exclude_ids={pa["id"]} if pa else None)
                if prev_cam is not None and pa is not None and pb is not None:
                    pw, ph = _dimensions(prev_end, prev_res.get("width"), prev_res.get("height"))
                    if subject_a_id is None and subject_b_id is None:
                        prev_a, prev_b = select_primary_subjects(prev_end, bible=parsed.bible, width=pw, height=ph)
                        if prev_a and prev_b and pa["id"] == prev_b["id"] and pb["id"] == prev_a["id"]:
                            marker_a, marker_b = marker_b, marker_a
                            pa, pb = pb, pa
                            shot = analyze_layout(
                                layout,
                                width=w,
                                height=h,
                                subject_a_id=marker_a["id"],
                                subject_b_id=marker_b["id"],
                                cast=cast,
                                bible=parsed.bible,
                                prompt=prompt_text,
                            )
                            current_side = shot["axis"]["side"] if shot["has_camera"] and shot["axis"] else None
                    prev_axis = compute_axis_side(pa, pb, prev_cam, pw, ph)
                    if prev_axis["side"] == 0:
                        reference_side = 0
                        reference_clip_index = prev_idx
                        motivated_by = "neutral_on_axis_bridge"
                    else:
                        reference_side = int(prev_axis["side"])
                        reference_clip_index = prev_idx
                    break
            prev_box = parsed.boxes[prev_idx]
            if (prev_box.cut and prev_box.new_scene) or bool(prev_box.plate_changes):
                break

    # Check within-shot continuous camera arc (`opening` -> `end`) or motivating bridge move.
    if phase == "end" and resolved is not None and marker_a is not None and marker_b is not None:
        open_layout = resolved["opening"]
        open_cam = _camera_of(open_layout)
        oa = match_subject_in_layout(marker_a, open_layout)
        ob = match_subject_in_layout(marker_b, open_layout, exclude_ids={oa["id"]} if oa else None)
        if open_cam is not None and oa is not None and ob is not None:
            open_axis = compute_axis_side(oa, ob, open_cam, w, h)
            if open_axis["side"] in (-1, 1) and current_side in (-1, 1) and open_axis["side"] == -current_side:
                motivated_by = "within_shot_camera_move"

    if not motivated_by and join == "cut" and _has_motivating_bridge(parsed, box.id):
        motivated_by = "bridge_camera_move"

    if not shot["has_camera"] or current_side is None:
        status = "no_camera"
        axis_crossed = False
        safe_side = (
            reference_side
            if reference_side in (-1, 1)
            else choose_default_safe_side(marker_a, marker_b, None, w, h)
        )
        warning = ""
    elif current_side == 0:
        status = "on_axis"
        axis_crossed = False
        safe_side = (
            reference_side
            if reference_side in (-1, 1)
            else choose_default_safe_side(marker_a, marker_b, _camera_of(layout), w, h)
        )
        warning = ""
    elif motivated_by == "within_shot_camera_move":
        status = "motivated_crossing"
        axis_crossed = False
        safe_side = int(current_side)
        warning = ""
    elif join in ("first", "new_scene") or reference_side in (None, 0):
        status = "established"
        axis_crossed = False
        safe_side = int(current_side)
        warning = ""
    elif current_side == reference_side:
        status = "safe"
        axis_crossed = False
        safe_side = int(reference_side)
        warning = ""
    elif motivated_by:
        status = "motivated_crossing"
        axis_crossed = False
        safe_side = int(current_side)
        warning = ""
    else:
        status = "crossed"
        axis_crossed = True
        safe_side = int(reference_side)
        sub_names = f"{shot['subjects'][0]['name']}–{shot['subjects'][1]['name']}"
        ref_num = (reference_clip_index + 1) if reference_clip_index is not None else index
        warning = (
            f"180° axis crossed from Clip {ref_num}: camera jumped across the {sub_names} "
            "line of action on a same-scene cut, flipping screen directions and eyelines."
        )

    return {
        "index": index,
        "box_id": box.id,
        "phase": phase,
        "map_on": True,
        "join": join,
        "status": status,
        "axis_crossed": axis_crossed,
        "motivated_by": motivated_by,
        "reference_side": reference_side,
        "reference_clip_index": reference_clip_index,
        "safe_side": safe_side,
        "current_side": current_side,
        "warning": warning,
        "shot": shot,
    }


def analyze_timeline_continuity(timeline: Any) -> list[dict[str, Any]]:
    """Analyze 180-degree Line-of-Action & eyeline continuity across every clip in `timeline`."""
    from . import timeline as rules

    parsed = rules.parse(timeline) if isinstance(timeline, str) else timeline
    return [analyze_clip_continuity(parsed, idx, phase="opening") for idx in range(len(parsed.boxes))]


def _sections(prompt: str) -> dict[str, tuple[int, int]]:
    headers = list(_HEADER_RE.finditer(prompt))
    found: dict[str, tuple[int, int]] = {}
    for num, header in enumerate(headers):
        start = header.end()
        end = headers[num + 1].start() if num + 1 < len(headers) else len(prompt)
        while end > start and prompt[end - 1] in " \t\r\n":
            end -= 1
        found.setdefault(header.group(1), (start, end))
    return found


def _append_or_replace_clause_in_line(line: str, clause: str) -> str:
    clean = clause.strip()
    if not clean:
        return line
    if clean in line:
        return line
    existing = list(_EYELINE_CLAUSE_RE.finditer(line))
    if existing:
        last = existing[-1]
        return line[: last.start()].rstrip() + (" " if last.start() > 0 else "") + clean + line[last.end() :]
    base = line.rstrip()
    if not base:
        return clean
    sep = " " if base[-1] in ".!?;:" else ". "
    return base + sep + clean


def insert_eyeline_clause(prompt: str, clause: str) -> str:
    """Insert or update a CFG=1 Positive Screen-Direction & Eyeline Clause cleanly on `[Shot 1]` or prompt body."""
    clean = (clause or "").strip()
    if not clean:
        return prompt
    if not clean.endswith((".", "!", "?")):
        clean += "."
    text = prompt or ""
    if clean in text:
        return text

    sections = _sections(text)
    desc_name = next((name for name in _DESCRIPTIONS if name in sections), None)
    if desc_name is not None:
        sec_start, sec_end = sections[desc_name]
        shot = _SHOT_ONE_RE.search(text, sec_start, sec_end)
        if shot:
            updated = _append_or_replace_clause_in_line(shot.group(0), clean)
            return text[: shot.start()] + updated + text[shot.end() :]
        body = text[sec_start:sec_end]
        updated_body = _append_or_replace_clause_in_line(body, clean)
        return text[:sec_start] + updated_body + text[sec_end:]

    shot = _SHOT_ONE_RE.search(text)
    if shot:
        updated = _append_or_replace_clause_in_line(shot.group(0), clean)
        return text[: shot.start()] + updated + text[shot.end() :]

    return _append_or_replace_clause_in_line(text, clean)
