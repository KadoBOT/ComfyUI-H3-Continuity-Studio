"""Bridges: a few generated frames on a cut between two rendered boxes, outside the boxes' Timeline time.

A bridge carries the end of the box before it and freezes the start of its own box, so H3 generates only the move
between them. It is saved beside the boxes and spliced into the full video; no box, segment or box time changes."""

import hashlib
import os
import re
from dataclasses import dataclass

from . import store, timing
from . import timeline as rules

EDGE_WINDOW = int(timing.CONTEXT_OPTIONS[-1])


@dataclass
class State:
    bridge: dict
    index: int
    status: str
    note: str = ""
    entry: dict | None = None
    edited_edges: bool = False
    edge_stale: bool = False


def canon_floor(frames):
    """The longest 17k+5 length within `frames`, or None below 5."""
    return None if frames < 5 else rules.GRID * ((frames - 5) // rules.GRID) + 5


def stem(box_id):
    """The bridge's file stem. Sequence names never have `@`, and plain ids never have `_` or capitals, so no two
    stems, and no stem and full video, share a name or the start that moving a take matches, even ignoring case."""
    if re.fullmatch(r"[a-z0-9]{1,40}", box_id):
        return f"bridge@{box_id}"
    return "bridge@_" + hashlib.sha1(box_id.encode("utf-8")).hexdigest()[:12]


def position(timeline, bridge):
    """The index of the bridge's box, the one it leads into."""
    return next(index for index, box in enumerate(timeline.boxes) if box.id == bridge["before"])


def prompt(timeline, bridge):
    """The prompt H3 gets. A bridge sends no reference, so every mention reads as the described subject or sound."""
    parts = [part.strip() for part in (timeline.prompt, bridge["prompt"])]
    slots = [slot for part in parts for _, slot in rules.mentions(part)]
    return rules.join_prompts(*(rules.without_disabled_refs(part, slots) for part in parts))


def problem(timeline, bridge):
    """Why the bridge can't render whatever is saved, or ""."""
    index = position(timeline, bridge)
    prev_idx = rules.previous_index(timeline, index)
    if prev_idx is None:
        return f"the bridge before box {index + 1} has no box before it"
    before_vis = rules.visible_frames(timeline, prev_idx)
    if before_vis < 5:
        return (f"box {prev_idx + 1} plays only {before_vis} visible frame{'' if before_vis == 1 else 's'}; "
                f"the bridge before box {index + 1} needs at least 5 frames before the cut")
    after_vis = rules.visible_frames(timeline, index)
    if after_vis < 5:
        return (f"box {index + 1} plays only {after_vis} visible frame{'' if after_vis == 1 else 's'}; "
                f"the bridge before box {index + 1} needs at least 5 frames after the cut")
    if not prompt(timeline, bridge):
        return f"the bridge before box {index + 1} has no prompt"
    return ""


def layout(timeline, bridge):
    return rules._digest({"prompt": prompt(timeline, bridge), "frames": bridge["frames"], "seed": bridge["seed"]})


def settings(width, height, context, carry_audio, *, audio_context_frames=0):
    """The node settings that change a bridge's render; None where they are unknown."""
    result = rules.box_settings(False, 't2va', width, height, context, carry_audio, None,
                                audio_context_frames=audio_context_frames)
    result.pop('ref_image_size')
    return result


def _source_settings(known, before):
    """A budget covering the bridge's entire bounded head is the default pin."""
    result = dict(known)
    budget, context = result.get('audio_context_frames', 0), result.get('context_frames')
    if budget is not None and context is not None:
        limit = min(context, before['frames']) if before is not None else context
        if budget >= limit:
            result.pop('audio_context_frames', None)
    return result


def _has_resolvable_footage(entry_dir, entry):
    if entry is None:
        return False
    if store.has_segment_latents(entry_dir, entry):
        return True
    video = entry.get("video")
    return bool(isinstance(video, dict) and video.get("file") and os.path.isfile(os.path.join(entry_dir, video["file"])))


def _resolve_side(folder, timeline, manifest, index):
    """Resolve `(entry_dir, entry)` for clip `index`'s bridge footage (native, `kept`/outdated, `source_take`, or `freeze`)."""
    from . import stacks
    resolved = stacks._resolve_base_entry(folder, timeline, manifest, index)
    if resolved is None:
        return None
    entry_dir, entry = resolved
    if not _has_resolvable_footage(entry_dir, entry):
        return None
    return entry_dir, entry


def _is_edited_side(folder, timeline, manifest, index, base_entry):
    from . import stacks
    if stacks.has_clip_edits(timeline, index):
        return True
    if rules.dropped_frames(timeline, index) > 0:
        return True
    clip_id = timeline.boxes[index].id
    if clip_id in timeline.layers and timeline.layers[clip_id]:
        return True
    if manifest is not None and base_entry is not None and stacks._active_patches(folder, timeline, manifest, index, base_entry):
        return True
    return False


def edge_digest(folder, timeline, index, entry, side, manifest):
    """Digest of clip `index`'s bridge-facing edge (`side` is `"before"` or `"after"`): backing take identity,
    visible frame span, freeze/source_take, layers, and any active patches touching the edge."""
    if side not in ("before", "after"):
        raise ValueError(f"bridge edge_digest side must be 'before' or 'after', got {side!r}")
    from . import layers as layers_mod, stacks
    has_pinned = (
        stacks._box_source_take(timeline, index) is not None
        or stacks._box_freeze(timeline, index) is not None
    )
    if has_pinned or entry is None:
        resolved = stacks._resolve_base_entry(folder, timeline, manifest, index)
    else:
        resolved = (folder, entry)
    base_dir, base_entry = resolved if resolved is not None else (folder, None)
    trim_in, trim_end, base_frames = stacks._box_trim(timeline, index)
    visible = max(0, trim_end - trim_in)
    if side == "before":
        edge_start = max(trim_in, trim_end - EDGE_WINDOW)
        edge_end = trim_end
    else:
        edge_start = trim_in
        edge_end = min(trim_end, trim_in + EDGE_WINDOW)
    base_lat_stamp = (
        store.latent_stamp(base_dir, base_entry)
        if (base_entry is not None and store.has_segment_latents(base_dir, base_entry))
        else None
    )
    base_video_stamp = None
    if base_lat_stamp is None and base_entry is not None and isinstance(base_entry.get("video"), dict) and base_entry["video"].get("file"):
        vpath = os.path.join(base_dir, base_entry["video"]["file"])
        if os.path.isfile(vpath):
            st = os.stat(vpath)
            base_video_stamp = [base_entry["video"]["file"], st.st_size, st.st_mtime_ns]
    active = (
        stacks._active_patches(folder, timeline, manifest, index, base_entry)
        if (manifest is not None and base_entry is not None)
        else []
    )
    edge_patches = []
    for p, _pdir, p_entry in active:
        if p["out_frame"] <= edge_start or p["in_frame"] >= edge_end:
            continue
        edge_patches.append({
            "id": p.get("id"),
            "kind": p.get("kind"),
            "in_frame": p["in_frame"],
            "out_frame": p["out_frame"],
            "fade_in": int(p.get("fade_in") or 0),
            "fade_out": int(p.get("fade_out") or 0),
            "audio_mode": stacks.normalize_audio_mode(p.get("audio_mode")),
            "gain_db": p.get("gain_db"),
            "source_take": p.get("source_take"),
            "created": (p_entry or {}).get("created"),
        })
    clip_id = timeline.boxes[index].id
    layer_info = None
    if clip_id in timeline.layers and timeline.layers[clip_id]:
        sw = timeline.switches.get(clip_id)
        layer_takes = []
        for item in timeline.layers[clip_id]:
            l_entry = layers_mod.saved(manifest or {}, item["id"])
            layer_takes.append({
                "id": item["id"],
                "created": (l_entry or {}).get("created"),
                "stamp": (
                    store.latent_stamp(folder, l_entry)
                    if (l_entry is not None and store.has_segment_latents(folder, l_entry))
                    else None
                ),
            })
        layer_info = {"switch": sw, "takes": layer_takes}
    return rules._digest({
        "side": side,
        "box": clip_id,
        "base_created": (base_entry or {}).get("created"),
        "base_stem": (base_entry or {}).get("stem"),
        "base_latent": base_lat_stamp,
        "base_video": base_video_stamp,
        "trim_in": int(trim_in),
        "trim_end": int(trim_end),
        "base_frames": int(base_frames),
        "visible": int(visible),
        "source_take": stacks._box_source_take(timeline, index),
        "freeze": stacks._box_freeze(timeline, index),
        "patches": edge_patches,
        "layers": layer_info,
    })


def key(timeline, bridge, known, *, folder=None, manifest=None):
    """What a saved bridge must match: its layout, known node settings, and (when available) endpoint edge digests."""
    result = {
        "layout": layout(timeline, bridge),
        "settings": {name: value for name, value in known.items() if value is not None or name == 'audio_context_frames'},
    }
    if folder is not None and manifest is not None:
        from . import stacks
        after_idx = position(timeline, bridge)
        before_idx = rules.previous_index(timeline, after_idx)
        if before_idx is not None:
            before_pair = _resolve_side(folder, timeline, manifest, before_idx)
            after_pair = _resolve_side(folder, timeline, manifest, after_idx)
            result["before_box"] = timeline.boxes[before_idx].id
            result["after_index"] = after_idx + 1
            if before_pair is not None:
                result["before_edge_digest"] = edge_digest(folder, timeline, before_idx, before_pair[1], "before", manifest)
                if (before_pair[0] != folder
                        or stacks._box_source_take(timeline, before_idx) is not None
                        or stacks._box_freeze(timeline, before_idx) is not None):
                    result["before_pinned"] = True
            if after_pair is not None:
                result["after_edge_digest"] = edge_digest(folder, timeline, after_idx, after_pair[1], "after", manifest)
                if (after_pair[0] != folder
                        or stacks._box_source_take(timeline, after_idx) is not None
                        or stacks._box_freeze(timeline, after_idx) is not None):
                    result["after_pinned"] = True
    return result


def splice(timeline, known, *, folder=None, manifest=None):
    """Every bridge's key by its box id, for H3 Save Segment."""
    return {bridge["before"]: key(timeline, bridge, known, folder=folder, manifest=manifest) for bridge in timeline.bridges}


def splicer(timeline, known):
    """Post-save `(folder, manifest) -> list[dict]` callback that recomputes bridge splice keys against the updated
    manifest and resolves `spliced(..., timeline=timeline)`."""
    def resolve(folder, manifest):
        keys = splice(timeline, known, folder=folder, manifest=manifest)
        return spliced(folder, manifest, keys, timeline=timeline) if keys else []
    return resolve


def ends(context, before, after, *, before_frames=None, after_frames=None):
    """(C, E): frames carried from `before` and frozen from `after`, snapped down to 17k+5 >= 5."""
    b_avail = before["frames"] if before_frames is None else before_frames
    a_avail = after["frames"] if after_frames is None else after_frames
    b_floor = canon_floor(int(b_avail))
    a_floor = canon_floor(int(a_avail))
    if b_floor is None or a_floor is None:
        raise ValueError("bridge endpoints need at least 5 visible frames")
    return min(context, b_floor), min(context, a_floor)


def link(folder, entry, *, box_id=None):
    """The saved segment a bridge is rendered from: its box id and latent stamp, or None."""
    if entry is None:
        return None
    target_box = box_id if box_id is not None else (entry.get("timeline") or {}).get("box")
    if store.has_segment_latents(folder, entry):
        return {"box": target_box, "stamp": store.latent_stamp(folder, entry)}
    video = entry.get("video")
    if isinstance(video, dict) and video.get("file") and os.path.isfile(os.path.join(folder, video["file"])):
        return {"box": target_box, "created": entry.get("created")}
    return None


def record(folder, timeline, bridge, plan, before, after, known, manifest=None, *,
           before_index=None, after_index=None, before_dir=None, after_dir=None, used_edited_edge=False):
    """The `segment.timeline` metadata stored on a rendered insertion bridge, including endpoint edge digests."""
    after_idx = position(timeline, bridge) if after_index is None else after_index
    before_idx = rules.previous_index(timeline, after_idx) if before_index is None else before_index
    if manifest is None:
        manifest = store.load_manifest(folder) if folder and os.path.isdir(folder) else {"segments": [], "bridges": []}
    b_dir = before_dir or folder
    a_dir = after_dir or folder
    if timeline is not None and manifest is not None:
        from . import stacks
        if before_dir is None and before_idx is not None and (
            before is None
            or stacks._box_source_take(timeline, before_idx) is not None
            or stacks._box_freeze(timeline, before_idx) is not None
        ):
            pair = _resolve_side(folder, timeline, manifest, before_idx)
            if pair is not None:
                b_dir = pair[0]
                if before is None:
                    before = pair[1]
        if after_dir is None and after_idx is not None and (
            after is None
            or stacks._box_source_take(timeline, after_idx) is not None
            or stacks._box_freeze(timeline, after_idx) is not None
        ):
            pair = _resolve_side(folder, timeline, manifest, after_idx)
            if pair is not None:
                a_dir = pair[0]
                if after is None:
                    after = pair[1]
    before_box_id = timeline.boxes[before_idx].id
    after_box_id = timeline.boxes[after_idx].id
    rec = {
        "bridge": bridge["before"],
        "layout": plan.layout,
        "settings": plan.settings,
        "from": link(b_dir, before, box_id=before_box_id),
        "to": link(a_dir, after, box_id=after_box_id),
        "before_edge_digest": edge_digest(folder, timeline, before_idx, before, "before", manifest),
        "after_edge_digest": edge_digest(folder, timeline, after_idx, after, "after", manifest),
        "played": plan.frames,
        "splice": splice(timeline, known, folder=folder, manifest=manifest),
        "seed": plan.box.seed,
    }
    if used_edited_edge:
        rec["edited_edge"] = True
    return rec


def saved(manifest, box_id):
    return next((entry for entry in manifest.get("bridges", []) if entry.get("box") == box_id), None)


def archive(folder, manifest, entry, now):
    """Moves saved bridge `entry` to takes/ and out of the manifest."""
    relative = store.move_take(folder, entry["stem"], now)
    manifest.setdefault("takes", []).append(
        {"bridge": entry["box"], "archived": now.isoformat(timespec="seconds"), "folder": relative})
    manifest["bridges"] = [other for other in manifest["bridges"] if other is not entry]


def keep(folder, manifest, ids, now):
    """Moves the saved bridges whose box isn't in `ids` to takes/; returns how many moved."""
    gone = [entry for entry in manifest.get("bridges", []) if entry["box"] not in ids]
    for entry in gone:
        archive(folder, manifest, entry, now)
    return len(gone)


def spliced(folder, manifest, keys, *, timeline=None):
    """The saved bridges the full video plays, in segment order: those whose box is in `keys`, between the two
    saved segments they were rendered from, and current."""
    boxes = {(entry.get("timeline") or {}).get("box"): entry for entry in manifest["segments"]}
    found = []
    for entry in manifest.get("bridges", []):
        if entry["box"] not in keys:
            continue
        wanted = keys[entry["box"]]
        after_idx = before_idx = None
        before_dir = after_dir = folder
        if timeline is not None:
            after_idx = next((i for i, b in enumerate(timeline.boxes) if b.id == entry["box"]), None)
            before_idx = rules.previous_index(timeline, after_idx) if after_idx is not None else None
            before_pair = _resolve_side(folder, timeline, manifest, before_idx) if before_idx is not None else None
            after_pair = _resolve_side(folder, timeline, manifest, after_idx) if after_idx is not None else None
            if before_pair is None or after_pair is None:
                continue
            before_dir, before = before_pair
            after_dir, after = after_pair
            order = (after_idx + 1) if after_idx is not None else 0
        else:
            after = None if wanted.get("after_pinned") else boxes.get(entry["box"])
            from_box = (entry.get("timeline") or {}).get("from", {}).get("box") or wanted.get("before_box")
            before = None if wanted.get("before_pinned") else (boxes.get(from_box) if from_box else None)
            order = after["index"] if after is not None else wanted.get("after_index", 0)
            if before is None and not (wanted.get("before_edge_digest") and (entry.get("timeline") or {}).get("before_edge_digest")):
                continue
            if after is None and not (wanted.get("after_edge_digest") and (entry.get("timeline") or {}).get("after_edge_digest")):
                continue
        if not reason(
            folder, entry, wanted, before, after,
            before_dir=before_dir, after_dir=after_dir,
            timeline=timeline, manifest=manifest,
            before_index=before_idx, after_index=after_idx,
        ):
            found.append((order, entry))
    return [entry for _, entry in sorted(found, key=lambda item: item[0])]


def reason(folder, entry, wanted, before, after, files=None, *, before_dir=None, after_dir=None,
           timeline=None, manifest=None, before_index=None, after_index=None):
    """Why saved bridge `entry` needs a render, against `wanted` and the segments it joins, or "" when it is current.
    Its video and latent are looked for in `files`, or in `folder`."""
    rec = entry.get("timeline") or {}
    recorded = rec.get("settings") or {}
    if rec.get("layout") != wanted["layout"]:
        return "its prompt, length or seed changed"
    if not rules.settings_match(_source_settings(recorded, before), _source_settings(wanted['settings'], before)):
        return "the node's width, height, context or audio changed"

    b_dir = before_dir or folder
    a_dir = after_dir or folder
    if timeline is not None and after_index is None:
        after_index = next((i for i, b in enumerate(timeline.boxes) if b.id == entry.get("box")), None)
    if timeline is not None and after_index is not None and before_index is None:
        before_index = rules.previous_index(timeline, after_index)
    if timeline is not None and manifest is not None:
        from . import stacks
        if before_dir is None and before_index is not None and (
            before is None
            or stacks._box_source_take(timeline, before_index) is not None
            or stacks._box_freeze(timeline, before_index) is not None
        ):
            pair = _resolve_side(folder, timeline, manifest, before_index)
            if pair is not None:
                b_dir = pair[0]
                if before is None:
                    before = pair[1]
        if after_dir is None and after_index is not None and (
            after is None
            or stacks._box_source_take(timeline, after_index) is not None
            or stacks._box_freeze(timeline, after_index) is not None
        ):
            pair = _resolve_side(folder, timeline, manifest, after_index)
            if pair is not None:
                a_dir = pair[0]
                if after is None:
                    after = pair[1]

    before_box_id = timeline.boxes[before_index].id if (timeline is not None and before_index is not None) else None
    after_box_id = timeline.boxes[after_index].id if (timeline is not None and after_index is not None) else None
    before_num = (before_index + 1) if before_index is not None else (before["index"] if before and "index" in before else "?")
    after_num = (after_index + 1) if after_index is not None else (after["index"] if after and "index" in after else "?")

    want_before_digest = wanted.get("before_edge_digest")
    want_after_digest = wanted.get("after_edge_digest")
    if timeline is not None and before_index is not None and want_before_digest is None:
        want_before_digest = edge_digest(folder, timeline, before_index, before, "before", manifest)
    if timeline is not None and after_index is not None and want_after_digest is None:
        want_after_digest = edge_digest(folder, timeline, after_index, after, "after", manifest)

    rec_before_digest = rec.get("before_edge_digest")
    rec_after_digest = rec.get("after_edge_digest")

    if before is not None:
        if rec.get("from") != link(b_dir, before, box_id=before_box_id):
            return f"box {before_num} rendered again"
    elif rec_before_digest is None or want_before_digest is None:
        return f"box {before_num} rendered again"

    if after is not None:
        if rec.get("to") != link(a_dir, after, box_id=after_box_id):
            return f"box {after_num} rendered again"
    elif rec_after_digest is None or want_after_digest is None:
        return f"box {after_num} rendered again"

    if want_before_digest is not None:
        if rec_before_digest is not None:
            if rec_before_digest != want_before_digest:
                return f"box {before_num}'s closing edge changed"
        elif timeline is not None and before_index is not None and _is_edited_side(folder, timeline, manifest, before_index, before):
            return f"box {before_num}'s closing edge changed"

    if want_after_digest is not None:
        if rec_after_digest is not None:
            if rec_after_digest != want_after_digest:
                return f"box {after_num}'s opening edge changed"
        elif timeline is not None and after_index is not None and _is_edited_side(folder, timeline, manifest, after_index, after):
            return f"box {after_num}'s opening edge changed"

    video, files = entry.get("video"), files or folder
    if not video or not os.path.isfile(os.path.join(files, video["file"])) or not store.has_segment_latents(files, entry):
        return "its saved files are missing"
    return ""


def states(folder, timeline, manifest, done, known):
    """Each bridge's State, in Timeline order; `done` holds the indices of the boxes that are done. Adjacent clips
    that are `kept` (outdated), split (`source_take`), or `freeze` with resolvable footage are accepted. The first
    pending bridge is next once every box has resolvable footage."""
    segments = {entry["index"]: entry for entry in manifest["segments"]}
    found = []
    for bridge in timeline.bridges:
        index = position(timeline, bridge)
        prev_idx = rules.previous_index(timeline, index)
        entry = saved(manifest, bridge["before"])
        trouble = problem(timeline, bridge)
        before_pair = _resolve_side(folder, timeline, manifest, prev_idx) if prev_idx is not None else None
        if before_pair is None and prev_idx is not None and prev_idx in done and (prev_idx + 1) in segments:
            before_pair = (folder, segments[prev_idx + 1])
        after_pair = _resolve_side(folder, timeline, manifest, index)
        if after_pair is None and index in done and (index + 1) in segments:
            after_pair = (folder, segments[index + 1])
        edited = (
            (prev_idx is not None and _is_edited_side(folder, timeline, manifest, prev_idx, before_pair[1] if before_pair else None))
            or _is_edited_side(folder, timeline, manifest, index, after_pair[1] if after_pair else None)
            or bool(((entry or {}).get("timeline") or {}).get("edited_edge"))
        )
        waiting = []
        if prev_idx is not None and before_pair is None:
            waiting.append(prev_idx + 1)
        if after_pair is None:
            waiting.append(index + 1)
        if trouble:
            found.append(State(bridge, index, "problem", trouble, entry, edited_edges=edited))
        elif waiting:
            found.append(State(bridge, index, "waiting",
                               f"render {' and '.join(f'box {n}' for n in waiting)} first", entry, edited_edges=edited))
        else:
            before_dir, before_entry = before_pair
            after_dir, after_entry = after_pair
            wanted = key(timeline, bridge, known, folder=folder, manifest=manifest)
            why = reason(
                folder, entry, wanted, before_entry, after_entry,
                before_dir=before_dir, after_dir=after_dir,
                timeline=timeline, manifest=manifest,
                before_index=prev_idx, after_index=index,
            ) if entry else ""
            edge_stale = bool(entry and why and "edge changed" in why)
            found.append(State(bridge, index, "done" if entry and not why else "pending", why, entry,
                               edited_edges=edited, edge_stale=edge_stale))
    ready = {
        i for i in range(len(timeline.boxes))
        if i in done or _resolve_side(folder, timeline, manifest, i) is not None
    }
    if len(ready) == len(timeline.boxes):
        upcoming = next((state for state in found if state.status == "pending"), None)
        if upcoming:
            upcoming.status = "next"
    return found


def plan(timeline, bridge, context, carry_audio, width, height, before, after, *, audio_context_frames=0):
    """The run that renders the bridge: T2VA without references, between C carried and E frozen frames."""
    index = position(timeline, bridge)
    prev_idx = rules.previous_index(timeline, index)
    carried, frozen = ends(
        context,
        before,
        after,
        before_frames=rules.visible_frames(timeline, prev_idx),
        after_frames=rules.visible_frames(timeline, index),
    )
    stand_in = rules.Box(bridge["before"], bridge["frames"], bridge["prompt"], bridge["seed"], True, "", "")
    return rules.BoxPlan(index, stand_in, False, bridge["frames"], carried,
                         carried + bridge["frames"] + frozen, rules.Slots("t2va", [], [], "", "", {}),
                         prompt(timeline, bridge), layout(timeline, bridge),
                         _source_settings(settings(width, height, context, carry_audio,
                                                   audio_context_frames=audio_context_frames), before), [])
