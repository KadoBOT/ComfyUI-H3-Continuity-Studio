"""Batch step timeline preparation, clip edit commits, and project merge."""

from typing import Any, Callable
import copy
import math
from .. import project_store
from .. import timeline as rules
from .store import (
    BatchError,
    SERVER_BATCH_CLIENT_ID,
    _MERGE_MAX_RETRIES,
    _default_next_seed,
    _is_finite_number,
    _is_int,
    _js_round,
    logger,
)

def _tracks_enabled(state: dict[str, Any]) -> bool:
    return isinstance(state.get("tracks"), list)


def _is_batch_eligible(box: Any) -> bool:
    if not isinstance(box, dict) or box.get("imported") is True:
        return False
    source_take = box.get("source_take")
    if isinstance(source_take, str) and source_take.strip():
        return False
    if not isinstance(source_take, str) and source_take:
        return False
    if box.get("freeze"):
        return False
    return True


def _max_frames(state: dict[str, Any]) -> int:
    mf = state.get("max_frames")
    return mf if _is_int(mf) else rules.MAX_FRAMES


def _visible_length_raw(box: dict[str, Any]) -> int:
    freeze = box.get("freeze")
    if isinstance(freeze, dict) and _is_int(freeze.get("frames")):
        rendered = freeze["frames"]
    else:
        raw_frames = box.get("frames")
        rendered = int(raw_frames) if _is_finite_number(raw_frames) else 0
    trim_in = box.get("trim_in")
    t_in = trim_in if _is_int(trim_in) and trim_in > 0 else 0
    trim_out = box.get("trim_out")
    t_out = min(rendered, trim_out) if _is_int(trim_out) else rendered
    return max(0, t_out - t_in)


def _tracks_previous_index(state: dict[str, Any], index: int, *, adjacent: bool = True) -> int | None:
    boxes = state["boxes"]
    if not _tracks_enabled(state):
        return index - 1 if index > 0 else None
    box = boxes[index]
    track = box.get("track")
    target_start = box.get("start")
    before = -1
    best_start = -math.inf
    for i, other in enumerate(boxes):
        if other.get("track") != track:
            continue
        s = other.get("start")
        if s < target_start or (s == target_start and i < index):
            if s > best_start or (s == best_start and i > before):
                before = i
                best_start = s
    if before < 0:
        return None
    if not adjacent:
        return before
    return before if boxes[before].get("start") + _visible_length_raw(boxes[before]) == target_start else None


def _tracks_following_index(state: dict[str, Any], index: int) -> int | None:
    boxes = state["boxes"]
    if not _tracks_enabled(state):
        return index + 1 if index + 1 < len(boxes) else None
    box = boxes[index]
    track = box.get("track")
    target_start = box.get("start")
    after = -1
    best_start = math.inf
    for i, other in enumerate(boxes):
        if other.get("track") != track:
            continue
        s = other.get("start")
        if s > target_start or (s == target_start and i > index):
            if s < best_start or (s == best_start and i < after):
                after = i
                best_start = s
    if after < 0:
        return None
    return after if target_start + _visible_length_raw(box) == boxes[after].get("start") else None


def _is_fresh(state: dict[str, Any], index: int) -> bool:
    box = state["boxes"][index]
    if box.get("cut"):
        return True
    if _tracks_enabled(state):
        return _tracks_previous_index(state, index, adjacent=False) is None
    return index == 0


def _played_frames_value(frames: Any, exact: bool, fresh: bool) -> int:
    if exact:
        return max(1, _js_round(float(frames)) if _is_finite_number(frames) else 0)
    offset = 5 if fresh else 0
    val = float(frames) if _is_finite_number(frames) else math.nan
    steps = max(1, _js_round((val - offset) / rules.GRID)) if math.isfinite(val) else 1
    return rules.GRID * steps + offset


def _rendered_frames(state: dict[str, Any], index: int) -> int:
    box = state["boxes"][index]
    freeze = box.get("freeze")
    if isinstance(freeze, dict) and _is_int(freeze.get("frames")) and freeze["frames"] > 0:
        return freeze["frames"]
    if not _is_finite_number(box.get("frames")):
        return 0
    return _played_frames_value(
        box["frames"],
        bool(box.get("exact")) or box.get("imported") is True,
        _is_fresh(state, index),
    )


def _fit_exact(frames: Any, fresh: bool, context: int, limit: int) -> int:
    _, high = rules.frame_limits(fresh, context, limit)
    n = _js_round(float(frames)) if _is_finite_number(frames) else 0
    return min(max(1, n), high)


def _snap_frames_within(frames: Any, fresh: bool, context: int, limit: int) -> int:
    offset = 5 if fresh else 0
    _, high = rules.frame_limits(fresh, context, limit)
    val = float(frames) if _is_finite_number(frames) else 192.0
    most_steps = (high - offset) // rules.GRID
    snapped = rules.snap_frames(_js_round(val), fresh)
    if most_steps >= 1:
        max_snapped = rules.GRID * most_steps + offset
        if snapped > max_snapped:
            snapped = max_snapped
    return snapped


def _has_renderable_clip_edits(state: dict[str, Any], index: int) -> bool:
    box = state["boxes"][index]
    if box.get("imported") is True:
        return True
    if box.get("freeze"):
        return True
    source_take = box.get("source_take")
    if isinstance(source_take, str) and source_take.strip():
        return True
    audio_source_take = box.get("audio_source_take")
    if isinstance(audio_source_take, str) and audio_source_take.strip():
        return True
    rendered = _rendered_frames(state, index)
    trim_in = box.get("trim_in")
    trim_out = box.get("trim_out")
    has_trim_in = _is_int(trim_in) and trim_in > 0
    has_trim_out = _is_int(trim_out) and trim_out < rendered
    return has_trim_in or has_trim_out


def _rebase_after_length_change(box: dict[str, Any], t_in: int, new_frames: int, fresh: bool) -> None:
    max_local = max(0, new_frames - (1 if fresh else 0))

    if isinstance(box.get("patches"), list):
        kept_patches = []
        for raw in box["patches"]:
            if not isinstance(raw, dict) or raw.get("kind") == "take":
                continue
            in_f = max(0, raw["in_frame"] - t_in)
            out_f = min(new_frames, raw["out_frame"] - t_in)
            if in_f >= out_f:
                continue
            copied = {**raw, "in_frame": in_f, "out_frame": out_f, "snapped_start": None, "snapped_end": None}
            if isinstance(copied.get("keyframe_guides"), list):
                kept_guides = []
                for entry in copied["keyframe_guides"]:
                    if not isinstance(entry, dict) or not _is_int(entry.get("frame")):
                        continue
                    gf = entry["frame"] - t_in
                    if in_f <= gf < out_f:
                        kept_guides.append({**entry, "frame": gf})
                kept_guides.sort(key=lambda g: g["frame"])
                copied["keyframe_guides"] = kept_guides
                if kept_guides:
                    copied["guide_frame"] = kept_guides[0]["frame"]
                    copied["keyframe_image"] = copy.deepcopy(kept_guides[0].get("image"))
                else:
                    copied.pop("guide_frame", None)
                    copied["keyframe_image"] = None
            elif copied.get("guide_frame") is not None:
                gf = copied["guide_frame"] - t_in
                if in_f <= gf < out_f:
                    copied["guide_frame"] = gf
                else:
                    copied.pop("guide_frame", None)
            kept_patches.append(copied)
        if kept_patches:
            box["patches"] = kept_patches
        else:
            box.pop("patches", None)

    if isinstance(box.get("previews"), list):
        kept_previews = []
        for item in box["previews"]:
            if isinstance(item, dict) and _is_finite_number(item.get("frame")):
                next_frame = item["frame"] - t_in
                if next_frame < 0 or next_frame > max_local:
                    continue
                kept_previews.append({**item, "frame": next_frame})
            else:
                kept_previews.append(item)
        if kept_previews:
            box["previews"] = kept_previews
        else:
            box.pop("previews", None)

    if isinstance(box.get("plate_changes"), list):
        at_zero: dict[Any, dict[str, Any]] = {}
        later: list[dict[str, Any]] = []
        for change in sorted(box["plate_changes"], key=lambda item: item["frame"]):
            next_frame = change["frame"] - t_in
            if next_frame <= 0:
                at_zero[change["slot"]] = {**change, "frame": 0}
            elif next_frame <= max_local:
                later.append({**change, "frame": next_frame})
        kept_changes = sorted([*at_zero.values(), *later], key=lambda item: item["frame"])
        if kept_changes:
            box["plate_changes"] = kept_changes
        else:
            box.pop("plate_changes", None)

    switch = box.get("switch")
    if isinstance(switch, dict) and isinstance(switch.get("cuts"), list):
        switch["cuts"] = [
            {**cut, "at": cut["at"] - t_in}
            for cut in switch["cuts"]
            if 0 < cut["at"] - t_in < new_frames
        ]


def _commit_clip_edits_for_render(state: dict[str, Any], index: int, context: int) -> bool:
    if not _has_renderable_clip_edits(state, index):
        return False
    box = state["boxes"][index]
    rendered = _rendered_frames(state, index)
    trim_in = box.get("trim_in")
    trim_out = box.get("trim_out")
    t_in = trim_in if _is_int(trim_in) and trim_in > 0 else 0
    t_out = min(rendered, trim_out) if _is_int(trim_out) else rendered
    visible = max(1, t_out - t_in)
    fresh = _is_fresh(state, index)
    most = _max_frames(state)
    was_imported = box.get("imported") is True
    was_trimmed = t_in > 0 or t_out < rendered or bool(box.get("freeze"))
    following = _tracks_following_index(state, index)
    has_continuing_follower = following is not None and not _is_fresh(state, following)

    next_frames = _fit_exact(visible, fresh, context, most)
    if has_continuing_follower and next_frames != _played_frames_value(next_frames, False, fresh):
        snapped = _snap_frames_within(next_frames, fresh, context, most)
        low, _ = rules.frame_limits(fresh, context, most)
        if _tracks_enabled(state):
            next_box = state["boxes"][following]
            while box["start"] + snapped > next_box["start"] and snapped - rules.GRID >= low:
                snapped -= rules.GRID
        next_frames = snapped
        box.pop("exact", None)
    elif next_frames != _played_frames_value(next_frames, False, fresh):
        box["exact"] = True
    elif was_trimmed or was_imported:
        box.pop("exact", None)

    box["frames"] = next_frames
    for key in ("trim_in", "trim_out", "source_take", "audio_source_take", "source_box", "freeze", "imported", "import_name"):
        box.pop(key, None)
    if was_trimmed or next_frames != rendered:
        _rebase_after_length_change(box, t_in, next_frames, fresh)
    if _tracks_enabled(state) and next_frames > visible:
        track_id = box.get("track")
        items = [
            (i, item)
            for i, item in enumerate(state.get("boxes") or [])
            if isinstance(item, dict) and item.get("track") == track_id and _is_int(item.get("start")) and item["start"] >= 0
        ]
        items.sort(key=lambda pair: (pair[1]["start"], pair[0]))
        cursor = 0
        for _, item in items:
            if item["start"] < cursor:
                item["start"] = cursor
            cursor = item["start"] + max(0, _visible_length_raw(item))
    return True


def _kept_bridges(state: dict[str, Any]) -> list[dict[str, Any]]:
    boxes = state.get("boxes") or []
    seen: set[str] = set()
    kept: list[dict[str, Any]] = []
    for bridge in state.get("bridges") or []:
        if not isinstance(bridge, dict):
            continue
        before_id = bridge.get("before")
        idx = next((i for i, box in enumerate(boxes) if isinstance(box, dict) and box.get("id") == before_id), -1)
        prev_idx = (
            None
            if idx < 0
            else (_tracks_previous_index(state, idx, adjacent=True) if _tracks_enabled(state) else (idx - 1 if idx > 0 else None))
        )
        if prev_idx is None or not boxes[idx].get("cut") or before_id in seen:
            continue
        if bridge.get("mode") == "replace" and (boxes[idx].get("layers") or boxes[prev_idx].get("layers")):
            continue
        seen.add(before_id)
        kept.append(bridge)
    return kept


def _roll_distinct_seed(prev: Any, seed_fn: Callable[[], int]) -> int:
    while True:
        candidate = int(seed_fn())
        if candidate != prev:
            return candidate


def prepare_batch_step(
    timeline_doc: dict[str, Any],
    step: dict[str, Any],
    *,
    context_frames: int = 39,
    next_seed: Callable[[], int] | None = None,
    defer_full_video: bool | None = None,
    keep_seeds: bool = False,
) -> dict[str, Any]:
    """Lazily prepare one batch step on a deep copy of `timeline_doc`.

    Mirrors `web/h3c_timeline_editor.mjs:prepareBatchStep` and
    `web/h3c_timeline_model.mjs:commitClipEditsForRender`.
    """
    if not isinstance(step, dict) or not isinstance(timeline_doc, dict) or not isinstance(timeline_doc.get("boxes"), list):
        raise BatchError("invalid_batch_step", "Batch step is missing.", status=400)

    state = copy.deepcopy(timeline_doc)
    boxes = state["boxes"]
    seed_fn = next_seed if next_seed is not None else _default_next_seed
    effective_defer = bool(step.get("defer_full_video", False)) if defer_full_video is None else bool(defer_full_video)
    keep_seed = bool(keep_seeds or step.get("keep_seed", False))
    kind = step.get("kind")

    if kind == "box":
        step_id = step.get("id")
        idx = next((i for i, item in enumerate(boxes) if isinstance(item, dict) and item.get("id") == step_id), -1)
        if idx < 0:
            raise BatchError(
                "invalid_batch_step",
                f"Clip {step.get('number') or step_id} ({step_id}) was removed before it could be rendered.",
                status=400,
            )
        box = boxes[idx]
        if not _is_batch_eligible(box):
            raise BatchError(
                "invalid_batch_step",
                f"Clip {step.get('number') or idx + 1} ({step_id}) is no longer eligible for batch rendering.",
                status=400,
            )
        before_box = copy.deepcopy(box)
        changed = False
        set_fields: dict[str, Any] = {}
        delete_fields: list[str] = []
        box_starts: dict[str, int] = {}

        if _has_renderable_clip_edits(state, idx):
            before_starts = {
                item["id"]: item["start"]
                for item in boxes
                if isinstance(item, dict) and isinstance(item.get("id"), str) and _is_int(item.get("start"))
            }
            _commit_clip_edits_for_render(state, idx, context_frames)
            changed = True
            set_fields["frames"] = box["frames"]
            if "exact" in box:
                set_fields["exact"] = box["exact"]
            else:
                delete_fields.append("exact")
            for key in ("trim_in", "trim_out", "source_take", "audio_source_take", "source_box", "freeze", "imported", "import_name"):
                delete_fields.append(key)
            for key in ("patches", "previews", "plate_changes"):
                if key in before_box and box.get(key) != before_box.get(key):
                    if key in box:
                        set_fields[key] = copy.deepcopy(box[key])
                    else:
                        delete_fields.append(key)
            if (
                isinstance(before_box.get("switch"), dict)
                and isinstance(box.get("switch"), dict)
                and box["switch"].get("cuts") != before_box["switch"].get("cuts")
            ):
                set_fields["switch_cuts"] = copy.deepcopy(box["switch"]["cuts"])
            for item in boxes:
                if not isinstance(item, dict):
                    continue
                item_id = item.get("id")
                item_start = item.get("start")
                if (
                    isinstance(item_id, str)
                    and _is_int(item_start)
                    and item_id in before_starts
                    and item_start != before_starts[item_id]
                ):
                    box_starts[item_id] = item_start

        if (not keep_seed and box.get("seed_mode") == "randomize") or box.get("seed") is None:
            box["seed"] = _roll_distinct_seed(box.get("seed"), seed_fn)
            set_fields["seed"] = box["seed"]
            changed = True

        request: dict[str, Any] = {"render_box": idx + 1}
        if step.get("unfreeze_ending"):
            request["unfreeze_ending"] = True
        if effective_defer:
            request["defer_full_video"] = True

        if changed:
            mutation: dict[str, Any] | None = {
                "kind": "box",
                "box_id": box["id"],
                "set": set_fields,
                "delete": delete_fields,
            }
            if box_starts:
                mutation["box_starts"] = box_starts
        else:
            mutation = None
        return {
            "timeline": state,
            "request": request,
            "changed": changed,
            "mutation": mutation,
            "display_label": str(step.get("label") or f"Clip {idx + 1}"),
        }

    if kind == "layer":
        box_id = step.get("box_id")
        layer_id = step.get("id")
        idx = next((i for i, item in enumerate(boxes) if isinstance(item, dict) and item.get("id") == box_id), -1)
        if idx < 0:
            raise BatchError(
                "invalid_batch_step",
                f"Clip {step.get('box_number') or box_id} ({box_id}) was removed before video {step.get('label') or layer_id} could be rendered.",
                status=400,
            )
        box = boxes[idx]
        if not _is_batch_eligible(box):
            raise BatchError(
                "invalid_batch_step",
                f"Clip {step.get('box_number') or idx + 1} ({box_id}) is no longer eligible for batch rendering video {step.get('label') or layer_id}.",
                status=400,
            )
        layer = next((item for item in (box.get("layers") or []) if isinstance(item, dict) and item.get("id") == layer_id), None)
        if layer is None:
            raise BatchError(
                "invalid_batch_step",
                f"Video {step.get('label') or layer_id} ({layer_id}) was removed from Clip {idx + 1} before it could be rendered.",
                status=400,
            )
        seed_mode = layer.get("seed_mode") if layer.get("seed_mode") is not None else (box.get("seed_mode") if box.get("seed_mode") is not None else "fixed")
        changed = False
        mutation = None
        if (not keep_seed and seed_mode == "randomize") or layer.get("seed") is None:
            layer["seed"] = _roll_distinct_seed(layer.get("seed"), seed_fn)
            changed = True
            mutation = {
                "kind": "layer",
                "box_id": box["id"],
                "layer_id": layer["id"],
                "set": {"seed": layer["seed"]},
                "delete": [],
            }

        request = {"render_layer": layer["id"]}
        if effective_defer:
            request["defer_full_video"] = True
        return {
            "timeline": state,
            "request": request,
            "changed": changed,
            "mutation": mutation,
            "display_label": str(step.get("label") or layer.get("label") or f"Clip {idx + 1} · {layer['id']}"),
        }

    if kind == "bridge":
        bridge_id = step.get("id")
        bridge = next(
            (item for item in _kept_bridges(state) if item.get("before") == bridge_id and item.get("bypass") is not True),
            None,
        )
        if bridge is None:
            raise BatchError(
                "invalid_batch_step",
                f"Bridge before Clip {step.get('number') or bridge_id} ({bridge_id}) was removed or bypassed before it could be rendered.",
                status=400,
            )
        request = {"render_bridge": bridge_id}
        if effective_defer:
            request["defer_full_video"] = True
        return {
            "timeline": state,
            "request": request,
            "changed": False,
            "mutation": None,
            "display_label": str(step.get("label") or f"Bridge before Clip {step.get('number') or bridge_id}"),
        }

    raise BatchError("invalid_batch_step", f"Unsupported batch step kind: {kind!r}.", status=400)


def merge_step_mutation_to_project(project_id: str, sequence: str, mutation: dict[str, Any]) -> bool:
    """Apply a single box/layer step mutation onto the latest saved project timeline.

    Retries up to 2 times on concurrent revision conflicts and never clobbers unrelated clips or fields.
    """
    if not project_id or not isinstance(mutation, dict):
        return False
    set_fields = mutation.get("set") or {}
    delete_fields = mutation.get("delete") or ()
    kind = mutation.get("kind")
    raw_box_starts = mutation.get("box_starts") if kind == "box" else None
    box_starts = raw_box_starts if isinstance(raw_box_starts, dict) else {}
    if not set_fields and not delete_fields and not box_starts:
        return False

    box_id = mutation.get("box_id")
    layer_id = mutation.get("layer_id")

    for attempt in range(_MERGE_MAX_RETRIES + 1):
        latest = project_store.load_current(project_id)
        if latest is None:
            return False
        if (latest.get("sequence") or "") != sequence:
            logger.warning(
                "studio_batches: skipping write-back for %s (project sequence %r != batch sequence %r)",
                project_id,
                latest.get("sequence"),
                sequence,
            )
            return False

        tl = copy.deepcopy(latest.get("timeline") or {})
        boxes = tl.get("boxes")
        if not isinstance(boxes, list):
            logger.warning("studio_batches: skipping write-back for %s (missing boxes list)", project_id)
            return False

        box = next((b for b in boxes if isinstance(b, dict) and b.get("id") == box_id), None)
        if box is None:
            logger.warning("studio_batches: box %r missing during write-back for %s", box_id, project_id)
            return False

        if kind == "box":
            target = box
        elif kind == "layer":
            target = next(
                (l for l in (box.get("layers") or []) if isinstance(l, dict) and l.get("id") == layer_id),
                None,
            )
            if target is None:
                logger.warning(
                    "studio_batches: layer %r on box %r missing during write-back for %s",
                    layer_id,
                    box_id,
                    project_id,
                )
                return False
        else:
            return False

        for key, value in set_fields.items():
            if key == "switch_cuts":
                if isinstance(target.get("switch"), dict):
                    target["switch"]["cuts"] = copy.deepcopy(value)
            else:
                target[key] = copy.deepcopy(value)
        for key in delete_fields:
            target.pop(key, None)

        if kind == "box" and box_starts:
            boxes_by_id = {
                b["id"]: b
                for b in boxes
                if isinstance(b, dict) and isinstance(b.get("id"), str)
            }
            for shifted_id, shifted_start in box_starts.items():
                if not _is_int(shifted_start) or shifted_start < 0:
                    continue
                shifted_box = boxes_by_id.get(shifted_id)
                if shifted_box is None:
                    continue
                current_start = shifted_box.get("start")
                if _is_int(current_start) and current_start >= shifted_start:
                    continue
                shifted_box["start"] = shifted_start

        res = project_store.save_current(
            project_id,
            title=None,
            sequence=latest["sequence"],
            timeline=tl,
            story_settings=None,
            expected_revision=latest["revision"],
            client_id=SERVER_BATCH_CLIENT_ID,
            _notify=True,
        )
        if not res.get("conflict"):
            return True
        if attempt < _MERGE_MAX_RETRIES:
            logger.debug(
                "studio_batches: revision conflict merging %s onto %s (attempt %d/%d); retrying",
                kind,
                project_id,
                attempt + 1,
                _MERGE_MAX_RETRIES + 1,
            )

    logger.warning(
        "studio_batches: exhausted retries merging %s onto %s for sequence %r",
        kind,
        project_id,
        sequence,
    )
    return False

