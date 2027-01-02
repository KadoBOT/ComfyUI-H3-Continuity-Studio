"""Shared scene-boundary metadata normalization and join-mode resolution.

Pure-Python and dependency-free so every backend consumer (including read-only
`benchmark.py`, `export_seams.py`, `nodes.py`, `continuous_decode.py`,
`track_output.py`, `timeline_node.py`, and `flatten.py`) resolves `"new_scene"`,
`"cut"`, and `"continue"` identically.
"""

from __future__ import annotations

from typing import Any

VALID_JOINS: tuple[str, str, str] = ("new_scene", "cut", "continue")


def _normalize_join_str(value: Any) -> str | None:
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in VALID_JOINS:
            return norm
    return None


def normalize_join(cut: Any, new_scene: Any) -> str:
    """Normalize `(cut, new_scene)` flags to `'new_scene'`, `'cut'`, or `'continue'`.

    Follows Studio rules: a scene cut (`cut=True` and `new_scene=True`) maps to
    `'new_scene'`, a same-scene cut (`cut=True`, `new_scene=False`) maps to
    `'cut'`, and a continuing clip (`cut=False`) maps to `'continue'`.
    """
    is_cut = bool(cut)
    if not is_cut:
        return "continue"
    return "new_scene" if bool(new_scene) else "cut"


def box_boundary_metadata(box: Any) -> dict[str, Any]:
    """Return canonical persisted scene-boundary fields for a timeline `Box`."""
    cut = bool(getattr(box, "cut", False))
    new_scene = cut and bool(getattr(box, "new_scene", False))
    return {
        "cut": cut,
        "new_scene": new_scene,
        "join": normalize_join(cut, new_scene),
    }


def resolve_box_join(box: Any) -> str:
    """Resolve normalized join mode directly from a live timeline `Box`."""
    return normalize_join(getattr(box, "cut", False), getattr(box, "new_scene", False))


def _mapping_has_explicit_join(mapping: Any) -> bool:
    if not isinstance(mapping, dict):
        return False
    if _normalize_join_str(mapping.get("join")) is not None:
        return True
    if "cut" in mapping and mapping.get("cut") is not None:
        return True
    if "new_scene" in mapping and mapping.get("new_scene") is not None:
        return True
    return False


def has_explicit_join_metadata(entry: Any) -> bool:
    """Return True if `entry` or `entry['timeline']` carries explicit `cut`, `new_scene`, or `join`."""
    if not isinstance(entry, dict):
        return False
    return _mapping_has_explicit_join(entry.get("timeline")) or _mapping_has_explicit_join(entry)


def _join_from_mapping(mapping: Any) -> str | None:
    if not isinstance(mapping, dict):
        return None
    norm_join = _normalize_join_str(mapping.get("join"))
    if norm_join is not None:
        return norm_join
    has_cut = "cut" in mapping and mapping.get("cut") is not None
    has_new_scene = "new_scene" in mapping and mapping.get("new_scene") is not None
    if has_cut:
        return normalize_join(mapping.get("cut"), mapping.get("new_scene") if has_new_scene else False)
    if has_new_scene:
        return "new_scene" if bool(mapping.get("new_scene")) else "cut"
    return None


def resolve_entry_join(
    entry: Any = None,
    *,
    timeline: Any = None,
    box: Any = None,
    box_id: str | None = None,
    box_by_id: dict[str, Any] | None = None,
    default: str = "cut",
) -> str:
    """Resolve `'new_scene'`, `'cut'`, or `'continue'` for a manifest entry.

    Resolution order:
    1. Live `box` (passed directly, or looked up in `timeline` / `box_by_id`).
    2. Persisted `entry["timeline"]` keys (`join`, `cut`, `new_scene`).
    3. Top-level `entry` keys (`join`, `cut`, `new_scene`).
    4. `default` (defaults to `'cut'`) when no metadata exists.
    """
    tl_meta = entry.get("timeline") if isinstance(entry, dict) else None
    live_box = box
    if live_box is None and (timeline is not None or box_by_id is not None):
        target_id = box_id
        if target_id is None and isinstance(tl_meta, dict):
            raw_box_id = tl_meta.get("box")
            if isinstance(raw_box_id, str) and raw_box_id:
                target_id = raw_box_id
        boxes = getattr(timeline, "boxes", None) if timeline is not None else None
        if isinstance(target_id, str) and target_id:
            if box_by_id is not None and target_id in box_by_id:
                live_box = box_by_id[target_id]
            elif boxes:
                for candidate in boxes:
                    if getattr(candidate, "id", None) == target_id:
                        live_box = candidate
                        break
        elif live_box is None and boxes and isinstance(entry, dict) and "index" in entry:
            raw_entry_idx = entry["index"]
            if not isinstance(raw_entry_idx, bool):
                try:
                    raw_idx = int(raw_entry_idx) - 1
                except (TypeError, ValueError):
                    raw_idx = -1
                if 0 <= raw_idx < len(boxes):
                    live_box = boxes[raw_idx]
    if live_box is not None:
        return resolve_box_join(live_box)

    if isinstance(entry, dict):
        from_tl = _join_from_mapping(tl_meta)
        if from_tl is not None:
            return from_tl
        from_entry = _join_from_mapping(entry)
        if from_entry is not None:
            return from_entry
    return default
