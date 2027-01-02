"""Pure-stdlib track-scoped chronological look, picture, window, and entity pin resolver.

Re-exported by `h3_continuity.story_bible` and imported directly by `h3_continuity.continuity_preflight`
so preflight stays 100% stdlib-only with zero `numpy`/`torch`/ComfyUI dependencies while sharing a single
source of truth with `story_bible`, `framepack_memory`, and `anchor_bank`.
"""

from __future__ import annotations

from typing import Any, Callable

_UNSET = object()


def _position_map(ids, position: dict[str, int] | None) -> dict[str, int]:
    if position is not None:
        return position
    return {box_id: idx for idx, box_id in enumerate(ids)}


def _valid_scope_index(scope: dict[str, Any], idx: int) -> bool:
    tracks = scope.get("track")
    starts = scope.get("start")
    return isinstance(tracks, list) and isinstance(starts, list) and 0 <= idx < len(tracks) and idx < len(starts)


def order_key(index: int, scope: dict[str, Any] | None = None) -> tuple[int, int]:
    """Chronological `(start, index)` order key for box `index` (`(index, index)` on flat timelines)."""
    if scope is None or not _valid_scope_index(scope, index):
        return (index, index)
    return (scope["start"][index], index)


def active_look_info(
    entity: Any,
    ids,
    index: int,
    *,
    position: dict[str, int] | None = None,
    scope: dict[str, Any] | None = None,
) -> tuple[int, int | None, dict[str, Any] | None]:
    """Return `(look_num, look_start, chosen_look)` for `entity` at box `index`.

    - `look_num` is `0` for the entity's base description, or `k` (`1..len(looks)`) for `looks[k - 1]`.
    - `look_start` is `None` when no look is active (never `0`), or the box index where `chosen_look` starts.
    - `chosen_look` is `None` when no look is active, else `looks[look_num - 1]`.

    When `scope` is `None` (flat single-track timeline), preserves exact legacy raw-index ordering.
    When `scope` is provided (multi-track timeline), considers only looks on `index`'s track ordered by
    chronological playhead start.
    """
    if not isinstance(entity, dict):
        return 0, None, None
    looks = entity.get("looks")
    if not isinstance(looks, list) or not looks:
        return 0, None, None
    pos = _position_map(ids, position)
    if scope is None:
        chosen_num, best_at, chosen_look = 0, -1, None
        for number, look in enumerate(looks, 1):
            if not isinstance(look, dict):
                continue
            from_id = look.get("from")
            if not isinstance(from_id, str):
                continue
            at = pos.get(from_id)
            if at is not None and best_at < at <= index:
                chosen_num, best_at, chosen_look = number, at, look
        if not chosen_num:
            return 0, None, None
        return chosen_num, best_at, chosen_look

    if not _valid_scope_index(scope, index):
        return 0, None, None
    target_track = scope["track"][index]
    target_start = scope["start"][index]
    chosen_num, best_start, best_at, chosen_look = 0, None, None, None
    for number, look in enumerate(looks, 1):
        if not isinstance(look, dict):
            continue
        from_id = look.get("from")
        if not isinstance(from_id, str):
            continue
        at = pos.get(from_id)
        if at is None or not _valid_scope_index(scope, at) or scope["track"][at] != target_track:
            continue
        look_start = scope["start"][at]
        if look_start <= target_start and (best_start is None or look_start > best_start):
            chosen_num, best_start, best_at, chosen_look = number, look_start, at, look
    if not chosen_num:
        return 0, None, None
    return chosen_num, best_at, chosen_look


def active_look_start(
    entity: Any,
    ids,
    index: int,
    *,
    position: dict[str, int] | None = None,
    scope: dict[str, Any] | None = None,
) -> int | None:
    """Box index where `entity`'s active look at `index` starts, or `None` when no look is active."""
    return active_look_info(entity, ids, index, position=position, scope=scope)[1]


def look_at(
    entity: Any,
    ids,
    index: int,
    *,
    position: dict[str, int] | None = None,
    scope: dict[str, Any] | None = None,
) -> int:
    """0 for the entity's description, or k for looks[k-1]: its latest look starting at or before box `index` of the
    box ids `ids`. A look whose box is missing has no effect. When `scope` is given for a multi-track timeline,
    only looks on the target clip's track are considered and ordered by chronological box start."""
    return active_look_info(entity, ids, index, position=position, scope=scope)[0]


def pictures_at(
    entity: Any,
    ids,
    index: int,
    *,
    position: dict[str, int] | None = None,
    scope: dict[str, Any] | None = None,
    picture_filter: Callable[[Any], bool] | None = None,
) -> list[str]:
    """The entity's pictures at box `index` of the box ids `ids`: those of its latest look starting at or before the
    box that has pictures, else its own. A look whose box is missing has no effect."""
    if not isinstance(entity, dict):
        return []
    raw_base = entity.get("pictures")
    base_pics = list(raw_base) if isinstance(raw_base, (list, tuple)) else []
    if picture_filter is not None:
        base_pics = [slot for slot in base_pics if picture_filter(slot)]
    looks = entity.get("looks")
    if not isinstance(looks, list) or not looks:
        return base_pics
    pos = _position_map(ids, position)
    if scope is None:
        chosen, start = base_pics, -1
        for look in looks:
            if not isinstance(look, dict):
                continue
            from_id = look.get("from")
            if not isinstance(from_id, str):
                continue
            raw_lpics = look.get("pictures")
            lpics = list(raw_lpics) if isinstance(raw_lpics, (list, tuple)) else []
            if picture_filter is not None:
                lpics = [slot for slot in lpics if picture_filter(slot)]
            at = pos.get(from_id)
            if lpics and at is not None and start < at <= index:
                chosen, start = lpics, at
        return list(chosen)

    if not _valid_scope_index(scope, index):
        return base_pics
    target_track = scope["track"][index]
    target_start = scope["start"][index]
    chosen, best_start = base_pics, None
    for look in looks:
        if not isinstance(look, dict):
            continue
        from_id = look.get("from")
        if not isinstance(from_id, str):
            continue
        raw_lpics = look.get("pictures")
        lpics = list(raw_lpics) if isinstance(raw_lpics, (list, tuple)) else []
        if picture_filter is not None:
            lpics = [slot for slot in lpics if picture_filter(slot)]
        at = pos.get(from_id)
        if not lpics or at is None or not _valid_scope_index(scope, at) or scope["track"][at] != target_track:
            continue
        look_start = scope["start"][at]
        if look_start <= target_start and (best_start is None or look_start > best_start):
            chosen, best_start = lpics, look_start
    return list(chosen)


def in_look_window(
    src_index: int,
    target_index: int,
    look_start: int | None,
    *,
    scope: dict[str, Any] | None = None,
) -> bool:
    """True when `src_index` is on `target_index`'s track, strictly before `target_index`, and within `[look_start, target)`.

    When `look_start` is `None`, no lower look boundary is enforced.
    """
    if src_index < 0 or target_index < 0 or src_index == target_index:
        return False
    if scope is None:
        if src_index >= target_index:
            return False
        if look_start is not None and src_index < look_start:
            return False
        return True
    if not _valid_scope_index(scope, src_index) or not _valid_scope_index(scope, target_index):
        return False
    if scope["track"][src_index] != scope["track"][target_index]:
        return False
    src_start = scope["start"][src_index]
    if src_start >= scope["start"][target_index]:
        return False
    if look_start is not None:
        if not _valid_scope_index(scope, look_start):
            return False
        if src_start < scope["start"][look_start]:
            return False
    return True


def valid_entity_pins(
    entity: Any,
    ids,
    index: int,
    *,
    position: dict[str, int] | None = None,
    scope: dict[str, Any] | None = None,
    look_start: Any = _UNSET,
    played_frames_fn: Callable[[int], int] | None = None,
) -> list[tuple[int, int, int, int]]:
    """Return valid track-scoped pins in `entity`'s active look window before box `index`.

    Each tuple is `(start_or_idx, box_index, order, frame)` suitable for chronological ranking via `max(...)`.
    """
    if not isinstance(entity, dict):
        return []
    raw_pins = entity.get("pins")
    if not isinstance(raw_pins, list) or not raw_pins:
        return []
    pos = _position_map(ids, position)
    if look_start is _UNSET:
        look_start = active_look_start(entity, ids, index, position=pos, scope=scope)
    valid: list[tuple[int, int, int, int]] = []
    for order, pin in enumerate(raw_pins):
        if not isinstance(pin, dict):
            continue
        box_id = pin.get("box")
        frame = pin.get("frame")
        if not isinstance(box_id, str) or type(frame) is not int or frame < 0:
            continue
        p_idx = pos.get(box_id)
        if p_idx is None:
            continue
        if not in_look_window(p_idx, index, look_start, scope=scope):
            continue
        if played_frames_fn is not None and frame >= played_frames_fn(p_idx):
            continue
        rank_start, rank_idx = order_key(p_idx, scope)
        valid.append((rank_start, rank_idx, order, frame))
    return valid
