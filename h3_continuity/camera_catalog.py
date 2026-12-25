"""Single-source loader for web/h3c_camera_catalog.mjs (55 framing presets + 30 axis-tagged movement archetypes)."""

from functools import lru_cache
import json
from pathlib import Path

_CATALOG_PATH = Path(__file__).resolve().parent.parent / "web" / "h3c_camera_catalog.mjs"
_PREFIX = "export default "

_TRANSLATION_AXES = frozenset({"z_depth", "x_lateral", "y_vertical"})
_AXIS_CLASH_REASONS = (
    ("z_depth", "Both moves travel forward/back"),
    ("x_lateral", "Both moves slide or orbit laterally"),
    ("y_vertical", "Both moves change camera height"),
    ("yaw", "Both moves rotate horizontally"),
    ("pitch", "Both moves tilt up/down"),
    ("roll", "Both moves roll the horizon"),
    ("zoom", "Both moves change optical zoom"),
    ("feel", "Already has handheld camera feel"),
)
_STATIC_ALIASES = frozenset({"static", "static shot", "fixed", "locked-off", "locked off"})
_LEGACY_NAME_ALIASES = {"dolly in": "move-push-pull", "dolly out": "move-push-pull"}


def _unique_preserve(values):
    seen, out = set(), []
    for item in values:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return tuple(out)


@lru_cache(maxsize=1)
def load_camera_catalog() -> dict:
    raw = _CATALOG_PATH.read_text(encoding="utf-8").strip()
    if not raw.startswith(_PREFIX):
        raise ValueError(f"{_CATALOG_PATH} must start with {_PREFIX!r}")
    body = raw[len(_PREFIX):].rstrip()
    if body.endswith(";"):
        body = body[:-1].rstrip()
    return json.loads(body)


@lru_cache(maxsize=1)
def framing_shot_size_suggestions() -> tuple[str, ...]:
    cat = load_camera_catalog()
    return _unique_preserve(p["cues"]["shot_size"] for p in cat["framing"])


@lru_cache(maxsize=1)
def framing_composition_suggestions() -> tuple[str, ...]:
    cat = load_camera_catalog()
    return _unique_preserve(cat["compositionSuggestions"])


@lru_cache(maxsize=1)
def camera_movement_suggestions() -> tuple[str, ...]:
    cat = load_camera_catalog()
    return _unique_preserve(
        variant["cues"]["camera_movement"]
        for move in cat["movements"]
        for variant in move["variants"]
    )


@lru_cache(maxsize=1)
def combo_recipes() -> tuple[dict, ...]:
    cat = load_camera_catalog()
    return tuple(cat.get("comboRecipes") or ())


@lru_cache(maxsize=1)
def movement_axes_map() -> dict[str, tuple[str, ...]]:
    cat = load_camera_catalog()
    return {m["id"]: tuple(m.get("axes") or ()) for m in cat["movements"]}


@lru_cache(maxsize=1)
def _movement_name_to_id() -> dict[str, str]:
    cat = load_camera_catalog()
    mapping = dict(_LEGACY_NAME_ALIASES)
    for alias in _STATIC_ALIASES:
        mapping[alias] = "move-static"
    for move in cat["movements"]:
        mid = move["id"]
        for variant in move.get("variants") or ():
            name = (variant.get("cues") or {}).get("camera_movement") or ""
            if name:
                mapping.setdefault(name.strip().lower(), mid)
    return mapping


def _resolve_movement_id(move) -> str:
    if isinstance(move, dict):
        mid = str(move.get("id") or move.get("movement_id") or "").strip()
        if mid:
            return mid
        move = move.get("movement") or ""
    text = str(move or "").strip()
    if not text:
        return ""
    axes_map = movement_axes_map()
    if text in axes_map:
        return text
    return _movement_name_to_id().get(text.lower(), "")


def can_combine_movements(move_a, move_b) -> tuple[bool, str]:
    """Pure 2-axis physical compatibility check backed by web/h3c_camera_catalog.mjs."""
    id_a = _resolve_movement_id(move_a)
    id_b = _resolve_movement_id(move_b)
    if id_a and id_b and id_a == id_b:
        return False, "Already selected as primary move"
    axes_map = movement_axes_map()
    axes_a = set(axes_map.get(id_a, ()))
    axes_b = set(axes_map.get(id_b, ()))
    if not axes_a or not axes_b:
        return True, ""
    if "lock" in axes_a or "lock" in axes_b:
        return False, "Static lock cannot combine with motion"
    if "rig_attached" in axes_a and "rig_attached" in axes_b:
        return False, "Only one body-mounted rig allowed"
    if ("rig_attached" in axes_a and (axes_b & _TRANSLATION_AXES)) or (
        "rig_attached" in axes_b and (axes_a & _TRANSLATION_AXES)
    ):
        return False, "Attached rig cannot fly independently"
    shared = axes_a & axes_b
    for axis, reason in _AXIS_CLASH_REASONS:
        if axis in shared:
            return False, reason
    return True, ""
