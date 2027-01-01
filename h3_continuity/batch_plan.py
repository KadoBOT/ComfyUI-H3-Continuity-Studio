"""Read-only batch render preflight planner and bidirectional prerequisite closure."""

import dataclasses

from safetensors import SafetensorError

from . import (
    bridges,
    continuity_preflight,
    layers,
    regeneration,
    replacement,
    replacement_candidates,
    stacks,
    store,
    timeline as rules,
    timing,
)

_REQUIRED_SETTINGS = ("width", "height", "context_frames", "carry_audio", "ref_image_size")
_AUTO_LAYER_STATUSES = frozenset(("pending", "waiting", "next"))


def _is_excluded(parsed, index: int, *, required_indices: set[int] | None = None) -> bool:
    if rules.clip_disabled(parsed, index) and (required_indices is None or index not in required_indices):
        return True
    return (
        rules.is_imported(parsed, index)
        or stacks._box_source_take(parsed, index) is not None
        or stacks._box_freeze(parsed, index) is not None
    )


def _snap_frames_within(frames: int, fresh: bool, context: int, limit: int) -> int:
    offset = 5 if fresh else 0
    low, high = rules.frame_limits(fresh, context, limit)
    steps = max(1, round((frames - offset) / rules.GRID))
    most_steps = (high - offset) // rules.GRID
    return max(low, rules.GRID * min(steps, most_steps) + offset)


def _simulate_post_commit_parsed(parsed, index: int, context: int):
    """Return a cloned Timeline with non-destructive trim_in/trim_out/retiming baked onto box `index`.

    Mirrors web/h3c_timeline_model.mjs commitClipEditsForRender() so regeneration._reason
    evaluates the clip's post-commit frame count before the UI mutates any clip edits.
    """
    rendered = rules.played_frames(parsed, index)
    ti_list = getattr(parsed, "trim_in", None) or []
    to_list = getattr(parsed, "trim_out", None) or []
    speed_list = getattr(parsed, "speed", None) or []
    rev_list = getattr(parsed, "reverse", None) or []
    pitch_list = getattr(parsed, "audio_pitch_preserve", None) or []
    raw_in = ti_list[index] if index < len(ti_list) else 0
    raw_out = to_list[index] if index < len(to_list) else None
    t_in = int(raw_in) if raw_in and int(raw_in) > 0 else 0
    t_out = min(rendered, int(raw_out)) if raw_out is not None else rendered
    cur_speed = float(speed_list[index]) if index < len(speed_list) else rules.DEFAULT_CLIP_SPEED
    cur_rev = bool(rev_list[index]) if index < len(rev_list) else False
    is_retimed = abs(cur_speed - rules.DEFAULT_CLIP_SPEED) > 1e-6 or cur_rev
    if t_in == 0 and t_out >= rendered and not is_retimed:
        return parsed

    visible = max(1, rules.visible_frames(parsed, index))
    fresh = rules.is_fresh(parsed, index)
    most = parsed.max_frames
    low, high = rules.frame_limits(fresh, context, most)
    following = rules.following_index(parsed, index)
    has_continuing_follower = following is not None and not rules.is_fresh(parsed, following)

    next_frames = min(max(1, visible), high)
    next_exact = rules.is_exact(parsed, index)
    grid_len = rules.snap_frames(next_frames, fresh)
    if has_continuing_follower and next_frames != grid_len:
        snapped = _snap_frames_within(next_frames, fresh, context, most)
        if parsed.tracks is not None:
            box_start_f = parsed.placements[parsed.boxes[index].id]["start"]
            next_start_f = parsed.placements[parsed.boxes[following].id]["start"]
            while box_start_f + snapped > next_start_f and snapped - rules.GRID >= low:
                snapped -= rules.GRID
        next_frames = snapped
        next_exact = False
    elif next_frames != grid_len:
        next_exact = True
    else:
        next_exact = False

    new_box = dataclasses.replace(parsed.boxes[index], frames=next_frames)
    updated = rules.with_box(parsed, index, new_box)
    new_exact = list(parsed.exact)
    if len(new_exact) < len(parsed.boxes):
        new_exact.extend([False] * (len(parsed.boxes) - len(new_exact)))
    new_exact[index] = next_exact
    updated.exact = new_exact

    if index < len(ti_list):
        new_trim_in = list(ti_list)
        new_trim_in[index] = 0
        updated.trim_in = new_trim_in
    if index < len(to_list):
        new_trim_out = list(to_list)
        new_trim_out[index] = None
        updated.trim_out = new_trim_out
    if index < len(speed_list):
        new_speed = list(speed_list)
        new_speed[index] = rules.DEFAULT_CLIP_SPEED
        updated.speed = new_speed
    if index < len(rev_list):
        new_rev = list(rev_list)
        new_rev[index] = False
        updated.reverse = new_rev
    if index < len(pitch_list):
        new_pitch = list(pitch_list)
        new_pitch[index] = True
        updated.audio_pitch_preserve = new_pitch
    return updated


def _safe_chain(fn, *args, default=""):
    try:
        return fn(*args)
    except ValueError:
        return default


def _available_saved_frames(folder: str, parsed, prev_idx: int, prev_entry: dict) -> int:
    _, trim_end, base_frames = stacks._box_trim(parsed, prev_idx)
    base_ctx = int(prev_entry.get("context_frames") or 0)
    if trim_end < base_frames:
        return base_ctx + trim_end
    try:
        return timing.frames_for_tokens(store.video_tokens(folder, prev_entry))
    except (OSError, KeyError, ValueError, SafetensorError):
        return int(prev_entry.get("frames") or 0)


def _upstream_prerequisites(
    folder: str,
    parsed,
    idx: int,
    entries: dict,
    done: set[int],
    kept: set[int],
    eligible: set[int],
    known: dict,
    context: int | None,
    eff_ctx: int,
) -> list[dict]:
    prereqs: list[dict] = []
    seen: set[str] = set()
    width = known.get("width")
    height = known.get("height")
    res_known = width is not None and height is not None
    is_fresh = rules.is_fresh(parsed, idx)

    def add(prereq_idx: int, reason: str) -> None:
        prereq_id = parsed.boxes[prereq_idx].id
        if prereq_id in seen:
            return
        seen.add(prereq_id)
        prereqs.append({"id": prereq_id, "number": prereq_idx + 1, "reason": reason})

    if not is_fresh:
        prev_idx = rules.previous_index(parsed, idx)
        if prev_idx is not None and prev_idx in eligible and prev_idx in kept:
            prev_entry = entries.get(prev_idx + 1)
            if prev_entry is not None:
                prev_tl = prev_entry.get("timeline") or {}
                if res_known and (prev_entry.get("latent_width"), prev_entry.get("latent_height")) != (width, height):
                    add(prev_idx, "Resolution changed")
                guide = _safe_chain(rules.guide_chain, parsed, prev_idx, eff_ctx)
                if prev_tl.get("guide_chain", "") != guide or (guide and prev_idx not in done):
                    add(prev_idx, "Preview guides changed")
                plate = _safe_chain(rules.plate_chain, parsed, prev_idx)
                if prev_tl.get("plate_chain", "") != plate:
                    add(prev_idx, "Appearance plates changed")
                text = _safe_chain(rules.text_chain, parsed, prev_idx, eff_ctx)
                if prev_tl.get("text_chain", "") != text:
                    add(prev_idx, "Timed text changed")
                prev_mem = _safe_chain(rules.memory_sources, parsed, prev_idx, default=[])
                if prev_mem and prev_idx not in done:
                    add(prev_idx, "Visual memory changed")
                if context is not None and _available_saved_frames(folder, parsed, prev_idx, prev_entry) < context:
                    add(prev_idx, "Saved clip shorter than context frames")

    for src_idx, _, _ in _safe_chain(rules.memory_sources, parsed, idx, default=[]):
        if src_idx not in eligible or src_idx not in kept:
            continue
        src_entry = entries.get(src_idx + 1)
        if src_entry is None:
            continue
        if not is_fresh and src_idx not in done:
            add(src_idx, "Visual memory source is outdated")
        if res_known and (src_entry.get("latent_width"), src_entry.get("latent_height")) != (width, height):
            add(src_idx, "Visual memory source resolution changed")
    return prereqs


def _memory_loop_dependents(parsed, idx: int, entries: dict, saved_eligible: set[int]) -> list[dict]:
    box_id = parsed.boxes[idx].id
    dependents: list[dict] = []
    seen: set[str] = set()

    def add(other_idx: int, kind: str, reason: str) -> None:
        other_id = parsed.boxes[other_idx].id
        if other_id in seen:
            return
        seen.add(other_id)
        dependents.append({
            "id": other_id,
            "number": other_idx + 1,
            "kind": kind,
            "reason": reason,
        })

    if rules.first_clip_index(parsed) == idx:
        for other_idx in sorted(saved_eligible):
            if other_idx != idx and rules.is_loop_closing(parsed, other_idx):
                add(other_idx, "loop", f"Loops to Clip {idx + 1}")

    for other_idx in sorted(saved_eligible):
        if other_idx == idx:
            continue
        src_ids = {src_idx for src_idx, _, _ in _safe_chain(rules.memory_sources, parsed, other_idx, default=[])}
        saved_memories = ((entries.get(other_idx + 1) or {}).get("timeline") or {}).get("memories") or []
        saved_refs = {item.get("box") for item in saved_memories if isinstance(item, dict)}
        if idx in src_ids or box_id in saved_refs:
            add(other_idx, "memory", f"Uses visual memory from Clip {idx + 1}")
    return dependents


def resolve_steps(
    order: list[str],
    box_meta: dict[str, dict],
    layers_meta: list[dict],
    bridges_meta: list[dict],
    selected_outdated,
    *,
    selectable_done: bool = False,
    include_rendered_bridges: bool = False,
) -> dict:
    """Compute bidirectional prerequisite closure, checkbox lock state, and ordered steps."""
    selected = set(selected_outdated or ())

    def expand(seed_boxes: set[str], *, include_soft: bool = True):
        included = set(seed_boxes)
        hard_reasons: dict[str, dict] = {}
        auto_deps: dict[str, dict] = {}
        changed = True
        while changed:
            changed = False
            for box_id in order:
                if box_id not in included:
                    continue
                meta = box_meta.get(box_id)
                if not meta:
                    continue
                if meta.get("incompatible_rebuild"):
                    for dep_id in meta.get("required_continuations", ()):
                        if dep_id not in box_meta:
                            continue
                        hard_reasons.setdefault(dep_id, {
                            "direction": "downstream",
                            "caused_by_id": box_id,
                            "caused_by_number": meta["number"],
                            "reason": meta.get("incompatible_reason", ""),
                        })
                        if dep_id not in included:
                            included.add(dep_id)
                            changed = True
                for pre in meta.get("upstream_prerequisites", ()):
                    pre_id = pre["id"]
                    if pre_id not in box_meta:
                        continue
                    hard_reasons.setdefault(pre_id, {
                        "direction": "upstream",
                        "caused_by_id": box_id,
                        "caused_by_number": meta["number"],
                        "reason": pre.get("reason", ""),
                    })
                    if pre_id not in included:
                        included.add(pre_id)
                        changed = True
                if include_soft and not selectable_done:
                    for dep in meta.get("memory_loop_dependents", ()):
                        dep_id = dep["id"]
                        dep_meta = box_meta.get(dep_id)
                        if not dep_meta or dep_meta.get("status") != "done":
                            continue
                        auto_deps.setdefault(dep_id, {
                            "caused_by_id": box_id,
                            "caused_by_number": meta["number"],
                            "kind": dep.get("kind", ""),
                            "reason": dep.get("reason", ""),
                        })
                        if dep_id not in included:
                            included.add(dep_id)
                            changed = True
        return included, hard_reasons, auto_deps

    unrendered_seeds = {box_id for box_id, meta in box_meta.items() if meta.get("status") == "pending"}
    user_selected_boxes = {
        box_id for box_id, meta in box_meta.items()
        if meta.get("status") in ("outdated", "done") and f"box:{box_id}" in selected
    }
    included_boxes, full_hard, full_auto = expand(unrendered_seeds | user_selected_boxes)
    unrendered_inc, _, _ = expand(unrendered_seeds, include_soft=True)
    reach: dict[str, set[str]] = {}

    def mutual_group_for(box_id: str) -> list[str]:
        if box_id not in user_selected_boxes:
            return []
        if not reach:
            for sid in user_selected_boxes:
                reach[sid], _, _ = expand({sid}, include_soft=True)
        group = [
            other_id for other_id in order
            if other_id in user_selected_boxes
            and box_id in reach[other_id]
            and other_id in reach[box_id]
        ]
        return group if len(group) >= 2 else []

    locked_required: dict[str, dict] = {}
    for box_id in order:
        meta = box_meta.get(box_id)
        if not meta:
            continue
        reason_info = None
        is_selectable = meta.get("status") == "outdated" or (selectable_done and meta.get("status") == "done")
        if is_selectable:
            without_inc, without_hard, _ = expand(unrendered_seeds | (user_selected_boxes - {box_id}))
            if box_id in without_inc and box_id in without_hard:
                reason_info = without_hard[box_id]
        elif meta.get("status") == "done" and box_id in full_hard:
            reason_info = full_hard[box_id]
        if reason_info is not None:
            by_unrendered = box_id in unrendered_inc
            group = [] if by_unrendered else mutual_group_for(box_id)
            if group:
                group_set = set(group)
                outside_inc, outside_hard, _ = expand(
                    unrendered_seeds | (user_selected_boxes - group_set),
                    include_soft=True,
                )
                if box_id in outside_inc:
                    group = []
                    outside_reason = outside_hard.get(box_id)
                    if outside_reason is not None:
                        seen_cause = {box_id}
                        while (
                            outside_reason.get("caused_by_id") in group_set
                            and outside_reason["caused_by_id"] not in seen_cause
                        ):
                            nxt = outside_hard.get(outside_reason["caused_by_id"])
                            if nxt is None:
                                break
                            seen_cause.add(outside_reason["caused_by_id"])
                            outside_reason = nxt
                        reason_info = outside_reason
            locked_required[box_id] = {
                **reason_info,
                "by_unrendered": by_unrendered,
                "mutual_group": group,
            }

    auto_dependents = {
        box_id: info
        for box_id, info in full_auto.items()
        if box_id in included_boxes and box_id not in locked_required and box_meta[box_id].get("status") == "done"
    }

    skip_inc, skip_hard, _ = expand(unrendered_seeds, include_soft=False)
    blockers = []
    for box_id in order:
        if box_id in skip_inc and box_id not in unrendered_seeds and box_meta[box_id].get("status") == "outdated":
            info = skip_hard.get(box_id) or {}
            caused_n = info.get("caused_by_number")
            reason = info.get("reason") or box_meta[box_id].get("reason") or ""
            message = (
                f"Clip {caused_n} requires Clip {box_meta[box_id]['number']} to re-render first ({reason})"
                if caused_n is not None and reason
                else f"Clip {box_meta[box_id]['number']} must re-render first"
            )
            blockers.append({
                "id": box_id,
                "number": box_meta[box_id]["number"],
                "caused_by_id": info.get("caused_by_id"),
                "caused_by_number": caused_n,
                "reason": reason,
                "message": message,
            })

    layers_by_box: dict[str, list[dict]] = {}
    for layer in layers_meta:
        layers_by_box.setdefault(layer["box_id"], []).append(layer)

    steps = []
    for box_id in order:
        meta = box_meta[box_id]
        if box_id in included_boxes:
            unfreeze = bool(meta.get("following_id") and meta["following_id"] in included_boxes)
            status = meta["status"]
            if status == "pending":
                role = "unrendered"
                reason = ""
            elif status == "outdated":
                if box_id in locked_required:
                    role = "forced_outdated"
                    reason = locked_required[box_id].get("reason") or meta.get("reason", "")
                else:
                    role = "outdated"
                    reason = meta.get("reason", "")
            else:
                if box_id in user_selected_boxes and box_id not in locked_required:
                    role = "rerender"
                    reason = ""
                else:
                    role = "forced"
                    reason = (locked_required.get(box_id) or auto_dependents.get(box_id) or {}).get("reason", "")
            step_dict = {
                "kind": "box",
                "id": box_id,
                "number": meta["number"],
                "role": role,
                "reason": reason,
                "unfreeze_ending": unfreeze,
            }
            if meta.get("generative_extend"):
                step_dict["generative_extend"] = meta["generative_extend"]
            steps.append(step_dict)
        for layer in layers_by_box.get(box_id, ()):
            if layer["status"] in _AUTO_LAYER_STATUSES:
                if meta["status"] != "pending" or box_id in included_boxes:
                    steps.append({
                        "kind": "layer",
                        "id": layer["id"],
                        "box_id": box_id,
                        "box_number": meta["number"],
                        "label": layer["label"],
                        "role": "unrendered",
                    })
            elif layer["status"] == "outdated" and f"layer:{layer['id']}" in selected:
                steps.append({
                    "kind": "layer",
                    "id": layer["id"],
                    "box_id": box_id,
                    "box_number": meta["number"],
                    "label": layer["label"],
                    "role": "outdated",
                })
            elif layer["status"] == "done" and f"layer:{layer['id']}" in selected:
                steps.append({
                    "kind": "layer",
                    "id": layer["id"],
                    "box_id": box_id,
                    "box_number": meta["number"],
                    "label": layer["label"],
                    "role": "rerender",
                })

    affected_replacements = []
    for bridge in bridges_meta:
        touches_included = bridge["id"] in included_boxes or (
            bridge.get("prev_id") is not None and bridge["prev_id"] in included_boxes
        )
        if bridge.get("is_replacement"):
            if bridge.get("can_auto_render"):
                steps.append({
                    "kind": "bridge",
                    "id": bridge["id"],
                    "number": bridge["number"],
                    "mode": bridge["mode"],
                    "role": "unrendered",
                })
            elif touches_included and bridge.get("has_selected_candidate"):
                affected_replacements.append({
                    "id": bridge["id"],
                    "number": bridge["number"],
                    "mode": bridge["mode"],
                    "prev_id": bridge.get("prev_id"),
                })
        else:
            if bridge.get("can_auto_render"):
                steps.append({
                    "kind": "bridge",
                    "id": bridge["id"],
                    "number": bridge["number"],
                    "mode": bridge["mode"],
                    "role": "unrendered",
                })
            elif bridge.get("status") == "done" and touches_included:
                steps.append({
                    "kind": "bridge",
                    "id": bridge["id"],
                    "number": bridge["number"],
                    "mode": bridge["mode"],
                    "role": "affected",
                })
            elif include_rendered_bridges and bridge.get("status") == "done":
                steps.append({
                    "kind": "bridge",
                    "id": bridge["id"],
                    "number": bridge["number"],
                    "mode": bridge["mode"],
                    "role": "rerender",
                })

    last = len(steps) - 1
    for i, step in enumerate(steps):
        step["defer_full_video"] = i < last

    return {
        "steps": steps,
        "locked_required": locked_required,
        "auto_dependents": auto_dependents,
        "skip_outdated_blocked": {"blocked": bool(blockers), "blockers": blockers},
        "affected_replacements": affected_replacements,
    }


def inspect(
    folder: str,
    parsed,
    known: dict,
    *,
    selected_outdated=None,
    include_all: bool = False,
    pin_target_audio: bool = False,
) -> dict:
    """Read-only inspection of outdated items, prerequisites, and canonical render plan."""
    import os
    from . import timeline_node

    known = dict(known or {})
    raw_ctx = known.get("context_frames")
    context = None if raw_ctx in (None, "") else int(raw_ctx)
    known["context_frames"] = context
    raw_audio_ctx = known.get("audio_context_frames")
    audio_ctx = 0 if raw_audio_ctx in (None, "") else int(raw_audio_ctx)
    known["audio_context_frames"] = audio_ctx
    eff_ctx = context if context is not None else 39

    manifest = store.load_manifest(folder)
    store.align(manifest, [box.id for box in parsed.boxes])
    entries = {entry["index"]: entry for entry in manifest["segments"]}
    stale_cache = {}
    take_index = stacks.TakeIndex(folder) if folder else None
    is_done, reasons = timeline_node.status_test(
        parsed, folder, entries, known, context,
        stale_cache=stale_cache, manifest=manifest, take_index=take_index,
    )

    count = len(parsed.boxes)
    placed = store.placed(manifest, count)
    done = {entry["index"] - 1 for entry in placed if is_done(entry["index"] - 1, entry)}
    kept = {entry["index"] - 1 for entry in placed if store.has_segment_latents(folder, entry)} - done
    status_done = set(done)
    for i in range(count):
        if i in status_done or i in kept:
            continue
        if stacks._box_source_take(parsed, i) is not None or stacks._box_freeze(parsed, i) is not None:
            resolved_base = stacks._resolve_base_entry(folder, parsed, manifest, i, take_index=take_index)
            if (
                resolved_base is not None
                and resolved_base[1].get("video")
                and os.path.isfile(os.path.join(resolved_base[0], resolved_base[1]["video"]["file"]))
            ):
                status_done.add(i)
    taken = status_done | kept

    prereq_reasons = rules.disabled_prerequisite_reasons(parsed, manifest=manifest)
    required_indices = rules.required_box_indices(parsed, manifest=manifest)
    eligible = {i for i in range(count) if not _is_excluded(parsed, i, required_indices=required_indices)}
    canonical_order = [i for i in rules.render_order(parsed) if i in eligible]
    ordered_ids = [parsed.boxes[i].id for i in canonical_order]
    saved_eligible = eligible & (done | kept)

    settings_unresolved = any(known.get(key) is None for key in _REQUIRED_SETTINGS)
    resolved_known = None if settings_unresolved else regeneration._settings(known)

    box_meta: dict[str, dict] = {}
    for idx in canonical_order:
        box = parsed.boxes[idx]
        if idx in done:
            status = "done"
            reason = ""
        elif idx in kept:
            status = "outdated"
            reason = reasons.get(idx, "")
        else:
            status = "pending"
            reason = ""

        after = rules.following_index(parsed, idx)
        following_id = (
            parsed.boxes[after].id
            if after is not None and not rules.is_fresh(parsed, after) and after in saved_eligible
            else None
        )
        deferred = False
        incompatible_rebuild = False
        incompatible_reason = ""
        required_continuations: list[str] = []
        if following_id is not None:
            if settings_unresolved:
                deferred = True
            else:
                effective_parsed = _simulate_post_commit_parsed(parsed, idx, resolved_known["context_frames"])
                try:
                    incompat = regeneration._reason(folder, effective_parsed, resolved_known, idx, entries.get(after + 1))
                except ValueError as err:
                    incompat = str(err).removeprefix("H3 Timeline: ")
                if incompat:
                    incompatible_rebuild = True
                    incompatible_reason = incompat
                    required_continuations = [following_id]

        ge_spec = rules.box_generative_extend(parsed, idx)
        ge_meta = None
        if ge_spec is not None:
            from . import generative_extend
            ge_fp = generative_extend.spec_fingerprint(ge_spec)
            prior_entry = entries.get(idx + 1)
            done_ge = (
                prior_entry is not None
                and ge_fp is not None
                and (prior_entry.get("timeline") or {}).get("generative_extend_done") == ge_fp
            )
            if ge_fp is not None and not done_ge:
                width_k = known.get("width")
                height_k = known.get("height")
                res_ok = (
                    width_k is None
                    or height_k is None
                    or (prior_entry.get("latent_width"), prior_entry.get("latent_height")) == (width_k, height_k)
                ) if prior_entry is not None else False
                has_prior = bool(
                    prior_entry is not None
                    and (prior_entry.get("timeline") or {}).get("box") == box.id
                    and store.has_segment_latents(folder, prior_entry)
                    and res_ok
                )
                ge_dir = str(ge_spec["direction"])
                ge_added = int(ge_spec["generated_new_frames"])
                ge_meta = {
                    "direction": ge_dir,
                    "mode": str(ge_spec.get("mode") or ("head_precursor" if ge_dir == "head" else "tail_continuation")),
                    "generated_new_frames": ge_added,
                    "anchor_context_frames": int(ge_spec.get("anchor_context_frames") or eff_ctx),
                    "has_prior_latent": has_prior,
                    "fallback_full_render": not has_prior,
                }
                if status == "done":
                    status = "outdated"
                if not reason:
                    reason = (
                        f"Generative {ge_dir} extend (+{ge_added}f)"
                        if has_prior
                        else f"Generative {ge_dir} extend (+{ge_added}f; full render fallback)"
                    )

        box_meta[box.id] = {
            "id": box.id,
            "number": idx + 1,
            "frames": int(box.frames),
            "status": status,
            "reason": reason,
            "deferred": deferred,
            "following_id": following_id,
            "incompatible_rebuild": incompatible_rebuild,
            "incompatible_reason": incompatible_reason,
            "required_continuations": required_continuations,
            "upstream_prerequisites": _upstream_prerequisites(
                folder, parsed, idx, entries, done, kept, eligible, known, context, eff_ctx,
            ),
            "memory_loop_dependents": _memory_loop_dependents(parsed, idx, entries, saved_eligible),
        }
        if ge_meta is not None:
            box_meta[box.id]["generative_extend"] = ge_meta
        if idx in prereq_reasons:
            box_meta[box.id]["disabled_prerequisite"] = True
            box_meta[box.id]["prerequisite_reason"] = prereq_reasons[idx]
            if not box_meta[box.id]["reason"]:
                box_meta[box.id]["reason"] = prereq_reasons[idx]

    found_layers = layers.states(folder, parsed, manifest, taken, known, context, None) if parsed.layers else []
    raw_layers_by_idx: dict[int, list] = {}
    for state in found_layers:
        if state.index in eligible and not rules.clip_disabled(parsed, state.index):
            raw_layers_by_idx.setdefault(state.index, []).append(state)
    layers_meta = []
    for idx in canonical_order:
        box_id = parsed.boxes[idx].id
        for state in raw_layers_by_idx.get(idx, ()):
            layers_meta.append({
                "id": state.layer["id"],
                "box_id": box_id,
                "box_number": idx + 1,
                "label": layers.label(parsed, idx, state.layer["id"]),
                "status": state.status,
                "reason": state.note,
            })

    bridge_known = bridges.settings(
        known.get("width"), known.get("height"), context, known.get("carry_audio"),
        audio_context_frames=audio_ctx,
        trigger_words=known.get("trigger_words"),
    )
    found_bridges = (
        bridges.states(
            folder, parsed, manifest, taken, bridge_known,
            pin_target_audio=bool(pin_target_audio), take_index=take_index,
        )
        if parsed.bridges else []
    )
    bridge_by_id = {state.bridge["before"]: state for state in found_bridges}
    found_replacements = (
        replacement_candidates.states(folder, parsed, manifest, status_done, bridge_known, context)
        if parsed.replacements and context is not None else []
    )
    rep_by_id = {state.bridge["before"]: state for state in found_replacements}

    bridges_meta = []
    for bridge in parsed.all_bridges:
        if bridge.get("bypass") is True:
            continue
        bridge_id = bridge["before"]
        mode = bridges.bridge_mode(bridge)
        if mode == "replace":
            state = rep_by_id.get(bridge_id)
            if state is not None:
                index = state.index
                status = state.status
                can_auto_render = status in ("pending", "next")
                has_selected = state.selected != "none"
            else:
                index = replacement.position(parsed, bridge)
                status = "waiting"
                can_auto_render = False
                has_selected = bool(bridge.get("selected"))
            prev_idx = rules.previous_index(parsed, index)
            if rules.clip_disabled(parsed, index) or (prev_idx is not None and rules.clip_disabled(parsed, prev_idx)):
                continue
            bridges_meta.append({
                "id": bridge_id,
                "number": index + 1,
                "prev_id": parsed.boxes[prev_idx].id if prev_idx is not None else None,
                "mode": mode,
                "frames": bridges.bridge_frames(bridge),
                "status": status,
                "can_auto_render": can_auto_render,
                "is_replacement": True,
                "has_selected_candidate": has_selected,
            })
        else:
            state = bridge_by_id.get(bridge_id)
            if state is None:
                continue
            prev_idx = rules.previous_index(parsed, state.index)
            if rules.clip_disabled(parsed, state.index) or (
                prev_idx is not None and rules.clip_disabled(parsed, prev_idx)
            ):
                continue
            endpoints_ready = (prev_idx is None or prev_idx in taken or prev_idx in eligible) and (
                state.index in taken or state.index in eligible
            )
            can_auto_render = state.status in ("pending", "next") or (
                state.status == "waiting" and endpoints_ready
            )
            bridges_meta.append({
                "id": bridge_id,
                "number": state.index + 1,
                "prev_id": parsed.boxes[prev_idx].id if prev_idx is not None else None,
                "mode": mode,
                "frames": bridges.bridge_frames(bridge),
                "status": state.status,
                "can_auto_render": can_auto_render,
                "is_replacement": False,
                "has_selected_candidate": False,
            })

    layers_by_box: dict[str, list[dict]] = {}
    for layer in layers_meta:
        layers_by_box.setdefault(layer["box_id"], []).append(layer)

    outdated_items = []
    rendered_items = []
    for box_id in ordered_ids:
        meta = box_meta[box_id]
        if meta["status"] == "outdated":
            outdated_items.append({
                "key": f"box:{box_id}",
                "kind": "box",
                "id": box_id,
                "number": meta["number"],
                "label": f"Clip {meta['number']}",
                "reason": meta["reason"],
                "deferred": meta["deferred"],
            })
        elif meta["status"] == "done":
            rendered_items.append({
                "key": f"box:{box_id}",
                "kind": "box",
                "id": box_id,
                "number": meta["number"],
                "label": f"Clip {meta['number']}",
                "reason": "",
                "deferred": meta["deferred"],
            })
        for layer in layers_by_box.get(box_id, ()):
            if layer["status"] == "outdated":
                outdated_items.append({
                    "key": f"layer:{layer['id']}",
                    "kind": "layer",
                    "id": layer["id"],
                    "box_id": box_id,
                    "box_number": meta["number"],
                    "label": f"Clip {meta['number']} · Video {layer['label']}",
                    "reason": layer["reason"],
                    "deferred": False,
                })
            elif layer["status"] == "done":
                rendered_items.append({
                    "key": f"layer:{layer['id']}",
                    "kind": "layer",
                    "id": layer["id"],
                    "box_id": box_id,
                    "box_number": meta["number"],
                    "label": f"Clip {meta['number']} · Video {layer['label']}",
                    "reason": "",
                    "deferred": False,
                })

    unrendered_count = (
        sum(1 for meta in box_meta.values() if meta["status"] == "pending")
        + sum(1 for layer in layers_meta if layer["status"] in _AUTO_LAYER_STATUSES)
        + sum(1 for bridge in bridges_meta if bridge["can_auto_render"])
    )

    if selected_outdated is not None:
        effective_selected = set(selected_outdated)
    elif include_all:
        effective_selected = {item["key"] for item in outdated_items} | {item["key"] for item in rendered_items}
    else:
        effective_selected = {item["key"] for item in outdated_items}
    resolved = resolve_steps(
        ordered_ids,
        box_meta,
        layers_meta,
        bridges_meta,
        effective_selected,
        selectable_done=bool(include_all),
        include_rendered_bridges=bool(include_all),
    )
    preflight_snapshot = continuity_preflight.build_preflight_timeline_snapshot(
        parsed,
        context_frames=eff_ctx,
    )
    preflight_report = continuity_preflight.run_continuity_preflight(
        preflight_snapshot,
        plan={
            "order": ordered_ids,
            "box_meta": box_meta,
            "layers_meta": layers_meta,
            "bridges_meta": bridges_meta,
            **resolved,
        },
        steps=resolved["steps"],
        context_frames=eff_ctx,
    )

    return {
        "ok": True,
        "fps": timing.FPS,
        "order": ordered_ids,
        "unrendered_count": unrendered_count,
        "outdated_items": outdated_items,
        "rendered_items": rendered_items,
        "box_meta": box_meta,
        "layers_meta": layers_meta,
        "bridges_meta": bridges_meta,
        **resolved,
        "preflight_warnings": preflight_report["warnings"],
        "preflight_summary": preflight_report["summary"],
        "preflight_timeline": preflight_snapshot,
    }


def request(body: dict, *, cancelled=None) -> dict:
    """Thread-pool entry point for POST /h3c/timeline/batch-plan."""
    from . import nodes, takes, timeline_node, timeline_prepare

    try:
        takes._check_cancelled(cancelled)
        if not isinstance(body, dict):
            return {"ok": False, "error": "H3 Timeline: batch plan requires a JSON object"}
        parsed, folder, known, _ = timeline_node.read_request(body)
        takes._check_cancelled(cancelled)
        known = dict(known)
        raw_graph = body.get("workflow")
        if raw_graph is not None and not isinstance(raw_graph, dict):
            return {"ok": False, "error": "H3 Timeline: workflow must be a JSON object"}
        graph = raw_graph or {}
        node_entry = graph.get(str(body.get("timeline_node")))
        if node_entry is not None and not isinstance(node_entry, dict):
            return {"ok": False, "error": "H3 Timeline: workflow node must be a JSON object"}
        raw_inputs = node_entry.get("inputs") if node_entry is not None else None
        if raw_inputs is not None and not isinstance(raw_inputs, dict):
            return {"ok": False, "error": "H3 Timeline: workflow node inputs must be a JSON object"}
        inputs = raw_inputs or {}
        for key, value in list(known.items()):
            if value is None and key in inputs:
                try:
                    known[key], _ = timeline_prepare.scalar(inputs[key], graph, "settings." + key)
                except ValueError:
                    pass
        takes._check_cancelled(cancelled)
        selected_outdated = body.get("selected_outdated")
        if selected_outdated is not None and (
            not isinstance(selected_outdated, list) or not all(isinstance(k, str) for k in selected_outdated)
        ):
            return {"ok": False, "error": "H3 Timeline: selected_outdated must be a list of keys"}
        include_all = body.get("include_all", False)
        if type(include_all) is not bool:
            return {"ok": False, "error": "H3 Timeline: include_all must be true or false"}
        pin_target_audio = bool(known.get("pin_target_audio", False))
        with nodes.sequence_read_lock(folder):
            takes._check_cancelled(cancelled)
            return inspect(
                folder,
                parsed,
                known,
                selected_outdated=selected_outdated,
                include_all=include_all,
                pin_target_audio=pin_target_audio,
            )
    except (ValueError, OSError, TypeError) as error:
        return {"ok": False, "error": str(error)}
