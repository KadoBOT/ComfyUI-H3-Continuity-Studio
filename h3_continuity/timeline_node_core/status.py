"""Timeline status evaluation and per-box problem diagnostics."""

from .. import audio_tracks
from .. import box_checks
from .. import bridges
from .. import nodes as continuity
from .. import dialogue
from .. import imported_videos
from .. import layers
import os
from .. import partial_video
from .. import patches
from .. import replacement
from .. import replacement_candidates
from .. import timeline as rules
from .. import stacks
from .. import store
from .. import timing
from .. import track_output
from .. import tracks
from .. import visual_memory
from .helpers import (
    FULL_VIDEO_CRF,
    _MISSING_IMPORTED_REASON,
    _bridge_item,
    _check_cancelled,
    _clock,
    _is_imported_entry,
    _layer_entries,
    _manifest_needs_master,
    _missing_media_error,
    _view,
    replacement_states,
    video_so_far,
)
from .media_frames import (
    _default_tail_digest,
    _resolve_loop_source,
    _tail_carry_digest,
)

def _status(name, folder, parsed, manifest, is_done, reasons=None, materialize=False, known=None, managed_owner=None,
            *, stale_cache=None, cancelled=None, _lock_held=False, materialize_video=None, include_cached_videos=True,
            background_video=True, pin_target_audio=False, precomputed_stacks=None, take_index=None):
    """`known` holds the node settings a bridge compares, None where they are unknown."""
    from contextlib import nullcontext
    do_video = materialize if materialize_video is None else materialize_video
    lock_ctx = nullcontext() if _lock_held else (
        continuity.sequence_lock(folder) if (materialize or do_video) else continuity.sequence_read_lock(folder))
    with lock_ctx:
        _check_cancelled(cancelled)
        if take_index is None:
            take_index = stacks.TakeIndex(folder, cancelled=cancelled)
        segments = manifest["segments"]
        count = len(parsed.boxes)
        placed = store.placed(manifest, count)
        done = set()
        for entry in placed:
            _check_cancelled(cancelled)
            idx = entry["index"] - 1
            if is_done(idx, entry):
                done.add(idx)
        # A box with a saved take keeps it in the Timeline and the full video even when it is outdated; Render only
        # renders the boxes that have none.
        kept = {entry["index"] - 1 for entry in placed if store.has_segment_latents(folder, entry)} - done
        for i in range(count):
            if i in done or i in kept:
                continue
            if stacks._box_source_take(parsed, i) is not None or stacks._box_freeze(parsed, i) is not None:
                resolved = stacks._resolve_base_entry(folder, parsed, manifest, i, take_index=take_index)
                if (resolved is not None and resolved[1].get("video")
                        and os.path.isfile(os.path.join(resolved[0], resolved[1]["video"]["file"]))):
                    done.add(i)
        missing = {i for i in range(count) if rules.is_imported(parsed, i) and i not in done and i not in kept}
        next_index = next((i for i in rules.render_order(parsed) if i not in done and i not in kept and i not in missing), None)
        known = known or {}
        keys = bridges.splice(parsed, known, folder=folder, manifest=manifest, pin_target_audio=pin_target_audio)
        spliced = bridges.spliced(folder, manifest, keys, timeline=parsed) if keys else []
        current_takes = replacement_candidates.takes(folder, parsed, manifest) if parsed.replacements else None
        found_replacements, replaced, unchecked = replacement_states(
            folder, parsed, manifest, done, known, current_takes=current_takes)

        def thumb(entry):
            if not entry:
                return None
            filename = entry["stem"] + "_last.png"
            if not os.path.exists(os.path.join(folder, filename)):
                return None
            return _view(name, filename, entry.get("created", ""))

        # A stacked or clip-edited clip plays its stack; one is built only by a materializing status.
        view, restack, waiting = manifest, None, []
        has_edits = any(stacks.has_clip_edits(parsed, i) for i in range(count))
        if parsed.layers or has_edits:
            restack = stacks.restacker(parsed, count, partial=True)
            if precomputed_stacks is not None:
                view, waiting = precomputed_stacks
            else:
                view, waiting = stacks.substitute(folder, parsed, manifest, count, FULL_VIDEO_CRF, partial=True,
                                                  make=materialize, take_index=take_index)
        complete = bool(count) and len(done | kept) == count and not missing and next_index is None
        track_mode = parsed.tracks is not None
        loop_trim = rules.is_loop_trim_active(parsed)
        current = complete and not waiting and not track_mode
        joined = {**view, "segments": store.placed(view, count)}
        full_video = None
        building = False
        export_error = ""
        try:
            soundtrack = audio_tracks.marked(parsed, manifest.get('reference_audio'))
        except ValueError as error:
            export_error = str(error)
            soundtrack = None
        if unchecked and not export_error:
            export_error = unchecked
        if missing and not export_error:
            export_error = _missing_media_error(parsed, missing)
        if complete and waiting and not export_error:
            export_error = " ".join(waiting)

        video_export = None
        partial = None
        partial_building = False
        so_far, so_far_building, so_far_note = None, False, ""

        if include_cached_videos and not track_mode:
            playable = done | kept
            so_far_count = next((i for i in range(count) if i not in playable), count)
            video_export = {
                "mode": "none", "can_build": False, "boxes": 0, "total": count,
                "ready": False, "quality": None, "master_ready": False, "needs_master": False,
                "building": False, "building_quality": None, "error": export_error,
            }
            if current and not unchecked:
                all_have_video = len(joined["segments"]) == count and all(entry.get("video") for entry in joined["segments"])
                sources = None
                if soundtrack is not None:
                    try:
                        sources = audio_tracks.soundtrack_sources(soundtrack)
                    except ValueError as error:
                        export_error = export_error or str(error)
                can_build = bool(all_have_video and sources is not None)
                saved_master = (store.current_full_video(folder, joined, [*spliced, *replaced], sources,
                                                         key="full_video", blend_seams=True, loop_trim=loop_trim)
                                if can_build else None)
                saved_draft = (None if saved_master is not None else
                               (store.current_full_video(folder, joined, [*spliced, *replaced], sources,
                                                         key="draft_video", blend_seams=False, loop_trim=loop_trim)
                                if can_build else None))
                if do_video and saved_master is None and soundtrack is not None:
                    from ..sequence_auth import authorize_sequence
                    authorize_sequence(name, managed_owner, "full_video")
                    try:
                        note = continuity.rebuild_full_video(folder, name, joined, FULL_VIDEO_CRF, spliced, soundtrack,
                                                             managed_owner=managed_owner, replaced=replaced,
                                                             background=background_video, kind="full", restack=restack,
                                                             loop_trim=loop_trim, timeline=parsed)
                    except (OSError, ValueError) as error:
                        note = f"Full video could not be saved: {error}"
                    if not continuity.full_video_state(folder, "full")["building"] and note != continuity.BUILDING:
                        export_error = note
                    saved_master = store.current_full_video(folder, joined, [*spliced, *replaced], sources,
                                                            key="full_video", blend_seams=True, loop_trim=loop_trim)
                master_state = continuity.full_video_state(folder, "full")
                draft_state = continuity.full_video_state(folder, "draft")
                master_building = bool(master_state["building"])
                draft_building = bool(draft_state["building"])
                record = saved_master or saved_draft
                if record:
                    full_video = _view(name, record["file"], record["sources"])
                master_ready = saved_master is not None
                quality = "master" if master_ready else ("draft" if saved_draft is not None else None)
                building = master_building or (draft_building and not master_ready)
                building_quality = "master" if master_building else ("draft" if draft_building and not master_ready else None)
                if not export_error and can_build:
                    if not master_building and master_state.get("error"):
                        fp_m = store.full_video_fingerprint(folder, joined, [*spliced, *replaced], sources,
                                                            blend_seams=True, loop_trim=loop_trim)
                        if master_state.get("fingerprint") == fp_m:
                            export_error = master_state["error"]
                    elif not draft_building and draft_state.get("error") and record is None:
                        fp_d = store.full_video_fingerprint(folder, joined, [*spliced, *replaced], sources,
                                                            blend_seams=False, loop_trim=loop_trim)
                        if draft_state.get("fingerprint") == fp_d:
                            export_error = draft_state["error"]
                needs_master = (can_build and not master_ready
                                and _manifest_needs_master(folder, parsed, joined, spliced, replaced,
                                                           False, saved_draft is not None, loop_trim=loop_trim))
                video_export.update({
                    "mode": "full", "can_build": can_build, "boxes": count, "total": count,
                    "ready": record is not None, "quality": quality, "master_ready": master_ready,
                    "needs_master": needs_master, "building": building, "building_quality": building_quality,
                    "error": export_error if not building else "",
                })
            elif not current and parsed.video_slices and manifest.get("source") and soundtrack is not None:
                _, _, rendered_count, prep_fp, prep_note = partial_video._prepare(
                    folder, parsed, view, playable, soundtrack, blend_seams=False)
                pstate = partial_video.state(folder)
                partial_building = bool(pstate["building"])
                partial = (partial_video.current(folder, parsed, view, playable, soundtrack, blend_seams=False)
                           or partial_video.current(folder, parsed, view, playable, soundtrack, blend_seams=True))
                if do_video and partial is None:
                    from ..sequence_auth import authorize_sequence
                    authorize_sequence(name, managed_owner, "full_video")
                    try:
                        partial, note = partial_video.build(folder, name, parsed, view, playable, soundtrack, FULL_VIDEO_CRF)
                    except (OSError, ValueError, RuntimeError) as error:
                        note = f"Partial video could not be saved: {error}"
                    export_error = export_error or note
                elif not export_error and not partial_building and pstate.get("error") and pstate.get("fingerprint") == prep_fp:
                    export_error = pstate["error"]
                elif prep_note and not export_error:
                    export_error = prep_note
                can_build = bool(prep_fp)
                if can_build or partial is not None or partial_building:
                    video_export.update({
                        "mode": "partial", "can_build": can_build,
                        "boxes": partial["rendered"] if partial else rendered_count, "total": count,
                        "ready": partial is not None, "quality": "draft" if partial is not None else None,
                        "master_ready": False, "needs_master": False,
                        "building": partial_building, "building_quality": "draft" if partial_building else None,
                        "error": export_error if not partial_building else "",
                    })
            if not current and not unchecked and soundtrack is not None and video_export["mode"] == "none":
                so_far_placed = store.placed(view, so_far_count) if so_far_count >= 1 else []
                can_build_sf = (so_far_count >= 1 and len(so_far_placed) == so_far_count
                                and all(entry.get("video") for entry in so_far_placed))
                if do_video and can_build_sf:
                    from ..sequence_auth import authorize_sequence
                    authorize_sequence(name, managed_owner, "full_video")
                if can_build_sf:
                    so_far, so_far_building, so_far_note = video_so_far(
                        name, folder, parsed, view, playable, spliced, replaced, soundtrack,
                        managed_owner, restack, make=do_video)
                    video_export.update({
                        "mode": "so_far", "can_build": True,
                        "boxes": so_far_count, "total": count,
                        "ready": so_far is not None and not so_far_building and so_far["boxes"] == so_far_count,
                        "quality": "draft" if so_far is not None else None,
                        "master_ready": False, "needs_master": False,
                        "building": bool(so_far_building), "building_quality": "draft" if so_far_building else None,
                        "error": so_far_note if not so_far_building else "",
                    })
        movie_seconds = store.sequence_seconds(joined, spliced)
        if loop_trim and complete and movie_seconds > 1 / timing.FPS:
            movie_seconds -= 1 / timing.FPS
        status = rules.status_payload(name, parsed, segments, next_index, thumb, full_video,
                                      movie_seconds, done, kept,
                                      missing_indices=missing)
        if building and (full_video is None or (video_export and video_export.get("building_quality") == "master")):
            status["full_video_building"] = True
        if partial_building:
            status["partial_video_building"] = True
        if export_error and full_video is None and partial is None:
            status["export_error"] = export_error
        if full_video is not None:
            clock = _clock(parsed, joined, spliced, replaced, loop_trim=loop_trim)
            if clock is not None:
                status["full_video_clock"] = clock
        if so_far:
            status["preview_video"] = {"file": _view(name, so_far["record"]["file"], so_far["record"]["sources"]),
                                       "boxes": so_far["boxes"], "total": count, "clock": so_far["clock"]}
        if so_far_building or partial_building:
            status["preview_video_building"] = True
        if so_far_note:
            status["preview_error"] = so_far_note
        if partial:
            status["partial_video"] = {"file": _view(name, partial["file"], partial["sources"]),
                                       "rendered": partial["rendered"], "boxes": partial["boxes"]}
            if parsed.all_bridges:
                status["partial_video"]["note"] = "Bridges and replacements are left out."
        if track_mode:
            spans = tracks.output_spans(tracks.document(parsed))
            total_track_frames = spans[-1]['outputEnd'] if spans else 0
            if loop_trim and total_track_frames > 1:
                total_track_frames -= 1
            status['seconds'] = total_track_frames / 24
            if include_cached_videos:
                mode = 'full' if complete and not waiting else ('partial' if parsed.video_slices else 'so_far')
                if do_video:
                    from ..sequence_auth import authorize_sequence
                    authorize_sequence(name, managed_owner, 'full_video')
                active_bridge_ids = {e['box'] for e in spliced}
                if mode == 'full':
                    master_rec, master_bld, master_note = track_output.ensure(
                        folder, name, parsed, manifest, FULL_VIDEO_CRF, 'full', make=do_video, quality='master',
                        active_bridges=active_bridge_ids)
                    draft_rec, draft_bld, draft_note = (
                        (None, False, '') if master_rec is not None
                        else track_output.ensure(folder, name, parsed, manifest, FULL_VIDEO_CRF, 'full',
                                                 make=False, quality='draft', active_bridges=active_bridge_ids)
                    )
                    record = master_rec or draft_rec
                    t_building = master_bld or (draft_bld and master_rec is None)
                    t_quality = 'master' if master_rec is not None else ('draft' if draft_rec is not None else None)
                    t_bld_q = 'master' if master_bld else ('draft' if draft_bld and master_rec is None else None)
                    note = master_note or (draft_note if record is None else '')
                    if record:
                        status['full_video'] = _view(name, record['file'], record['sources'])
                        status['full_video_clock'] = record['clock']
                    if t_building:
                        status['full_video_building'] = True
                    if note:
                        status['export_error'] = note
                    video_export = {
                        'mode': 'full', 'can_build': bool(complete and not waiting),
                        'boxes': count, 'total': count, 'ready': record is not None,
                        'quality': t_quality, 'master_ready': master_rec is not None,
                        'needs_master': bool(complete and not waiting and master_rec is None),
                        'building': t_building, 'building_quality': t_bld_q,
                        'error': note if not t_building else '',
                    }
                else:
                    record, t_building, note = track_output.ensure(
                        folder, name, parsed, manifest, FULL_VIDEO_CRF, mode, make=do_video, quality='draft',
                        active_bridges=active_bridge_ids)
                    if record is None and not t_building:
                        m_rec, _, _ = track_output.ensure(
                            folder, name, parsed, manifest, FULL_VIDEO_CRF, mode, make=False, quality='master',
                            active_bridges=active_bridge_ids)
                        if m_rec is not None:
                            record = m_rec
                    if record:
                        if mode == 'partial':
                            status['partial_video'] = dict(file=_view(name, record['file'], record['sources']),
                                                           rendered=len(done | kept), boxes=count, note=note, clock=record['clock'])
                        else:
                            status['preview_video'] = dict(file=_view(name, record['file'], record['sources']),
                                                           boxes=len(done | kept), total=count, clock=record['clock'])
                    if t_building:
                        status['preview_video_building'] = True
                    if note:
                        status['preview_error'] = note
                    can_build_t = len(done | kept) >= 1 or (mode == 'partial' and bool(manifest.get('source')))
                    video_export = {
                        'mode': mode if can_build_t else 'none', 'can_build': can_build_t,
                        'boxes': len(done | kept), 'total': count, 'ready': record is not None,
                        'quality': 'draft' if record is not None else None,
                        'master_ready': False, 'needs_master': False,
                        'building': t_building, 'building_quality': 'draft' if t_building else None,
                        'error': note if not t_building else '',
                    }
        if include_cached_videos and video_export is not None:
            status["video_export"] = video_export
        from .. import delivery as _delivery
        status["delivery_capabilities"] = _delivery.probe_capabilities()
        delivery_rec = manifest.get("track_delivery" if track_mode else "delivery_video")
        if (isinstance(delivery_rec, dict) and delivery_rec.get("file")
                and os.path.isfile(os.path.join(folder, delivery_rec["file"]))):
            status["delivery_video"] = {
                "file": _view(name, delivery_rec["file"], delivery_rec.get("sources", "")),
                "delivery": delivery_rec.get("delivery"),
                "stems": [
                    {**s, "view": _view(name, s["file"], delivery_rec.get("sources", ""))}
                    for s in (delivery_rec.get("stems") or [])
                    if isinstance(s, dict) and s.get("file") and os.path.isfile(os.path.join(folder, s["file"]))
                ],
            }
        if soundtrack:
            soundtrack_files = {
                clip["slot"]: dict(clip["file"])
                for clip in soundtrack
                if isinstance(clip, dict) and clip.get("slot") and isinstance(clip.get("file"), dict)
            }
            if soundtrack_files:
                status["soundtrack_files"] = soundtrack_files
        if parsed.layers:
            found_layers = layers.states(folder, parsed, manifest, done | kept, known, known.get("context_frames"),
                                         next_index)
            for state in found_layers:
                item = {"id": state.layer["id"], "status": state.status}
                if state.note:
                    item["reason"] = state.note
                if state.entry:
                    stem = state.entry.get("stem")
                    if stem:
                        created = state.entry.get("created", "")
                        last_png = stem + "_last.png"
                        if os.path.exists(os.path.join(folder, last_png)):
                            item["thumb"] = _view(name, last_png, created)
                        first_png = stem + "_first.png"
                        if os.path.exists(os.path.join(folder, first_png)):
                            item["first_thumb"] = _view(name, first_png, created)
                video = (state.entry or {}).get("video")
                if video:
                    item["video"] = {"file": _view(name, video["file"], state.entry.get("created", "")),
                                     "frames": video["frames"], "fps": video["fps"]}
                status["boxes"][state.index].setdefault("videos", []).append(item)
            status["done_layers"] = [state.layer["id"] for state in found_layers if state.status == "done"]
            status["layers_remaining"] = sum(state.entry is None for state in found_layers)
            upcoming = next((state for state in found_layers if state.status == "next"), None)
            if upcoming is not None:
                status["message"] = (f"Clip {upcoming.index + 1}'s video "
                                     f"{layers.label(parsed, upcoming.index, upcoming.layer['id'])} is next.")
        if parsed.all_bridges:
            items = {}
            found = bridges.states(folder, parsed, manifest, done | kept, known, pin_target_audio=pin_target_audio)
            items.update((state.bridge["before"], _bridge_item(name, state, folder=folder)) for state in found)
            upcoming = next((state for state in found if state.status == "next"), None)
            if upcoming is not None:
                status["message"] += f" The bridge before box {upcoming.index + 1} is next."
            elif found_replacements:
                upcoming = next((state for state in found_replacements if state.status == "next"), None)
                if upcoming is not None:
                    status["message"] += f" The replacement candidate before box {upcoming.index + 1} is next."
            if found_replacements is None:
                items.update((bridge["before"], {"box": bridge["before"], "mode": "replace", "status": "waiting",
                                                 "note": "the node's context_frames is unknown, so the region can't "
                                                         "be planned"}) for bridge in parsed.replacements)
            else:
                if current_takes is None:
                    current_takes = replacement_candidates.takes(folder, parsed, manifest)
                projected = dialogue.projected(parsed) if found_replacements else None
                items.update((state.bridge["before"], replacement_candidates.item(
                    state, parsed, known["context_frames"], lambda file, version: _view(name, file, version),
                    current_takes, projected=projected)) for state in found_replacements)
            status["bridges"] = [items[bridge["before"]] for bridge in parsed.all_bridges]
        if parsed.dialogue is not None:
            status["dialogue"] = {"cues": dialogue.summary(parsed)}
        status["timing_conflicts"] = dialogue.lock_conflicts(parsed)
        if replacement.UNAVAILABLE:
            status["replacement_unavailable"] = replacement.UNAVAILABLE
        context = known.get("context_frames")
        checks = box_checks.load(folder)
        placed = {entry["index"]: entry for entry in store.placed(manifest, len(parsed.boxes))}
        shown = {entry["index"]: entry for entry in joined["segments"] if "stack" in entry}
        seam_warns = box_checks.seam_warnings(folder, parsed, placed, stale_cache=stale_cache)
        # B2 soft seam_warnings: flag continuing clips whose preceding clip's closing C frames changed via trim/patch
        # without ever mutating box.cut or discarding rendered video (fully reversible on undo/bypass).
        for index in range(len(parsed.boxes)):
            if rules.is_fresh(parsed, index):
                continue
            entry = placed.get(index + 1)
            if entry is None:
                continue
            if any(w.get("kind") == "stale_continuation" for w in seam_warns.get(index, ())):
                continue
            prev_idx = rules.previous_index(parsed, index)
            if prev_idx is None:
                continue
            has_pinned = (
                stacks._box_source_take(parsed, prev_idx) is not None
                or stacks._box_freeze(parsed, prev_idx) is not None
            )
            prev_entry = None if has_pinned else placed.get(prev_idx + 1)
            prev_pair = (
                (folder, prev_entry)
                if prev_entry is not None
                else stacks._resolve_base_entry(folder, parsed, manifest, prev_idx, take_index=take_index)
            )
            if prev_pair is None:
                continue
            prev_base = prev_pair[1]
            carried_c = int(entry.get("context_frames") or context or 39)
            if carried_c <= 0:
                continue
            carried_audio_flag = bool(entry.get("carried_audio", True))
            current_tail = _tail_carry_digest(
                folder, parsed, prev_idx, prev_entry, manifest, carried_c,
                carried_audio=carried_audio_flag, take_index=take_index,
            )
            recorded_tail = (entry.get("timeline") or {}).get("carried_tail")
            prev_has_layers = bool(parsed.boxes[prev_idx].id in parsed.layers and parsed.layers[parsed.boxes[prev_idx].id])
            expected_tail = (
                recorded_tail
                if recorded_tail is not None
                else _default_tail_digest(prev_base, carried_c, has_layers=prev_has_layers)
            )
            if current_tail is not None and expected_tail is not None and current_tail != expected_tail:
                seam_warns.setdefault(index, []).append({
                    "kind": "tail_changed",
                    "previous": parsed.boxes[prev_idx].id,
                    "previous_index": prev_idx + 1,
                    "reversible": True,
                    "actions": ["keep_as_cut", "insert_bridge", "rerender_from_here"],
                    "message": (
                        f"Box {prev_idx + 1}'s closing footage changed (trim or tail patch) since box {index + 1} "
                        f"continued it; keep as Cut, insert a Bridge, or re-render from box {index + 1}."
                    ),
                })
        last_idx = rules.last_clip_index(parsed)
        loop_info = _resolve_loop_source(
            folder, name, parsed, manifest, context=context if context is not None else 39, take_index=take_index
        ) if count else None
        if loop_info is not None:
            loop_box_idx = loop_info["box_index"]
            loop_entry = placed.get(loop_box_idx + 1)
            saved_loop = (loop_entry.get("timeline") or {}).get("loop_source") if loop_entry else None
            loop_stale = bool(
                loop_info["enabled"]
                and loop_entry is not None
                and saved_loop is not None
                and saved_loop != loop_info["source_record"]
            )
            if loop_stale:
                src_n = loop_info["source_box_index"] + 1
                seam_warns.setdefault(loop_box_idx, []).append({
                    "kind": "stale_loop",
                    "source": loop_info["source_box_id"],
                    "source_index": src_n,
                    "reversible": True,
                    "actions": ["rerender_clip"],
                    "message": f"Box {src_n}'s first frame changed since this looped clip was rendered.",
                })
            if loop_info["enabled"] and rules.is_loop_tail_trimmed(parsed, loop_box_idx):
                seam_warns.setdefault(loop_box_idx, []).append({
                    "kind": "loop_tail_trimmed",
                    "source": loop_info["source_box_id"],
                    "source_index": loop_info["source_box_index"] + 1,
                    "reversible": True,
                    "message": (
                        f"Box {loop_box_idx + 1}'s end is trimmed, cutting off its looped closing frame; "
                        "clear trim_out or disable Loop to start."
                    ),
                })
            status["loop"] = {
                "enabled": bool(loop_info["enabled"]),
                "box_index": int(loop_info["box_index"]),
                "box_id": loop_info["box_id"],
                "source_box_index": int(loop_info["source_box_index"]),
                "source_box_id": loop_info["source_box_id"],
                "source_kind": loop_info["source_kind"],
                "ready": bool(loop_info["ready"]),
                "stale": bool(loop_stale),
                "trim_active": bool(loop_trim),
                "reason": loop_info["reason"],
                "preview": loop_info["preview"],
            }
        all_seam_warns = []
        for index, (item, box) in enumerate(zip(status["boxes"], parsed.boxes)):
            entry = placed.get(index + 1)
            if index == last_idx:
                item["loop_to_start"] = bool(rules.is_loop_closing(parsed, index))
            if entry:
                first_png = entry["stem"] + "_first.png"
                if os.path.exists(os.path.join(folder, first_png)):
                    item["first_thumb"] = _view(name, first_png, entry.get("created", ""))
            if entry and entry.get("video"):
                video = entry["video"]
                vid_info = {"file": _view(name, video["file"], entry.get("created", "")),
                            "frames": video["frames"], "fps": video["fps"]}
                if video.get("width") and video.get("height"):
                    vid_info["width"] = video["width"]
                    vid_info["height"] = video["height"]
                item["video"] = vid_info
            if rules.is_imported(parsed, index) or _is_imported_entry(entry):
                item["imported"] = True
                src_name = (
                    parsed.import_name[index]
                    if index < len(getattr(parsed, "import_name", ())) and parsed.import_name[index]
                    else ((entry or {}).get("source_name") or "")
                )
                if src_name:
                    item["source_name"] = src_name
                vid_entry = entry
                if vid_entry is None and stacks._box_source_take(parsed, index) is not None:
                    res_imp = stacks._resolve_base_entry(folder, parsed, manifest, index, take_index=take_index)
                    vid_entry = res_imp[1] if res_imp is not None else None
                imp_vid = (vid_entry or {}).get("video") if isinstance(vid_entry, dict) else None
                if isinstance(imp_vid, dict) and imp_vid.get("width") and imp_vid.get("height"):
                    item["recommended_size"] = list(
                        imported_videos.recommended_timeline_size(imp_vid["width"], imp_vid["height"])
                    )
            if index in missing:
                item["reason"] = _MISSING_IMPORTED_REASON
            if entry and (entry.get("timeline") or {}).get("flattened") is True:
                item["flattened"] = {
                    "created": entry.get("created"),
                    "played": int(entry.get("played") or store.played_frames(entry)),
                }
            stack = shown.get(index + 1)
            if stack is not None:
                item["stack"] = {"file": _view(name, stack["video"]["file"], stack["created"]),
                                 "frames": stack["video"]["frames"], "fps": stack["video"]["fps"]}
            box_patches = parsed.patches[index] if index < len(getattr(parsed, "patches", ())) else []
            has_box_layers = bool(box.id in parsed.layers and parsed.layers[box.id])
            if box_patches:
                base_res = stacks._resolve_base_entry(folder, parsed, manifest, index, take_index=take_index)
                active_base = base_res[1].get("created") if base_res is not None else stacks._box_source_take(parsed, index)
                patch_items = []
                for patch in box_patches:
                    p_kind = patch.get("kind")
                    p_audio_mode = stacks.normalize_audio_mode(patch.get("audio_mode"))
                    is_cpu_audio = p_kind == "audio_patch" and p_audio_mode in ("mute", "duck")
                    resolved_patch = (
                        None if is_cpu_audio else stacks._resolve_patch_entry(folder, manifest, patch, take_index=take_index)
                    )
                    p_entry = resolved_patch[1] if resolved_patch is not None else None
                    is_stale = patches.is_stale_ai_patch(patch, p_entry, active_base)
                    if is_stale:
                        p_status = "stale"
                    elif is_cpu_audio or p_entry is not None:
                        p_status = "done"
                    else:
                        p_status = "pending"
                    p_item = {
                        "id": patch["id"],
                        "kind": p_kind,
                        "status": p_status,
                        "stale": bool(is_stale),
                    }
                    if p_entry is not None:
                        if p_entry.get("created"):
                            p_item["created"] = p_entry["created"]
                        if p_entry.get("base_take"):
                            p_item["base_take"] = p_entry["base_take"]
                        p_vid = p_entry.get("video")
                        if p_vid and resolved_patch is not None and resolved_patch[0] == folder:
                            p_item["video"] = {
                                "file": _view(name, p_vid["file"], p_entry.get("created", "")),
                                "frames": p_vid["frames"],
                                "fps": p_vid["fps"],
                            }
                    elif p_kind == "take" and patch.get("source_take"):
                        p_item["created"] = patch["source_take"]
                    if active_base:
                        p_item["active_base_take"] = active_base
                    if is_stale:
                        p_item["reason"] = "The clip's base take changed since this patch was rendered."
                    patch_items.append(p_item)
                item["patches"] = patch_items
            if box_patches or has_box_layers or stacks.has_clip_edits(parsed, index):
                elig = patches.check_flatten_eligibility(parsed, index, folder, manifest, take_index=take_index)
                item["flatten"] = {
                    "mode": elig.mode,
                    "reason": elig.reason,
                    "needs_audio_vae": bool(elig.needs_audio_vae),
                    **({"blocked": True} if elig.blocked else {}),
                }
            check = box_checks.status(checks.get(box.id), entry)
            if check is not None:
                item["check"] = check
            if reasons and index in reasons:
                item["reason"] = reasons[index]
            if index in seam_warns:
                item["seam_warnings"] = seam_warns[index]
                all_seam_warns.extend({"box": box.id, "index": index + 1, **warning} for warning in seam_warns[index])
            if parsed.dialogue is not None and context is not None:
                try:
                    problem = dialogue.box_problem(parsed, index, context, rules.assemble_prompt(parsed, index, context))
                except ValueError as error:
                    problem = str(error).removeprefix("H3 Timeline: ")
                if problem:
                    item["dialogue_problem"] = problem
        if all_seam_warns:
            status["seam_warnings"] = all_seam_warns
        from .. import takes_index as takes_mod
        status["active_takes"] = takes_mod.active_takes_map(manifest, parsed)
        return status


def box_problem(parsed, index, entry, folder, entries, known, context, is_done, files=None, *, stale_cache=None, manifest=None):
    """Why saved box `entry` isn't box `index` of `parsed` now, as (kind, sentence), or None. The kinds are
    "length", "context", "memory", "files", "sources", "layout", "settings", "remembered",
    "stale_loop" and "stale_continuation", in the order they are checked. The latent is looked for in `files`, or in `folder`."""
    if _is_imported_entry(entry):
        if store.has_segment_media(files or folder, entry):
            return None
        return "files", _MISSING_IMPORTED_REASON
    eff_context = context if context is not None else 39
    try:
        slots = rules.box_slots(parsed, index, eff_context)
    except ValueError as error:
        reason = str(error).removeprefix("H3 Timeline: ")
        return "length", reason[:1].upper() + reason[1:] + ("" if reason.endswith(".") else ".")
    last_idx = rules.last_clip_index(parsed)
    if parsed.boxes[index].loop_to_start and index == last_idx:
        ineligible = rules.loop_ineligible_reason(parsed, index)
        if ineligible:
            return "length", ineligible
    if rules.is_loop_closing(parsed, index) and rules.first_clip_index(parsed) == index:
        if rules.played_frames(parsed, index) < 2:
            return "length", f"Box {index + 1} needs at least 2 frames to loop to start."
        has_first_guide = any(
            item.get("guide") and item["frame"] == 0
            for item in rules.resolved_previews(parsed, index, eff_context)
        )
        has_first_slot = bool(parsed.boxes[index].first and parsed.boxes[index].first not in parsed.disabled_refs)
        if not has_first_guide and not has_first_slot:
            return "length", f"Box {index + 1} needs a First frame (image slot or accepted First guide) to loop a 1-clip timeline."
    settings = rules.box_settings(rules.is_fresh(parsed, index), slots.mode,
                                  known.get("width"), known.get("height"), context,
                                  known.get("carry_audio"), known.get("ref_image_size"),
                                  audio_context_frames=known.get('audio_context_frames', 0),
                                  pin_target_audio=known.get("pin_target_audio"))
    record = entry.get("timeline") or {}
    if context is None and (record.get("text_chain") or (parsed.timed_text and parsed.timed_text["enabled"])):
        return "context", "Current context_frames is unresolved; timed text continuity cannot be verified."
    try:
        if context is not None:
            rules.box_length(parsed, index, context)
        accepted_layouts = rules.layout_keys(parsed, index, eff_context)
    except ValueError as error:
        reason = str(error).removeprefix("H3 Timeline: ")
        return "length", reason[:1].upper() + reason[1:] + ("" if reason.endswith(".") else ".")
    saved = record.get("memories", [])
    layer_manifest = manifest if manifest is not None else (store.load_manifest(folder) if parsed.layers else None)
    layer_entries = _layer_entries(layer_manifest)
    try:
        memories = visual_memory.records(
            parsed, index, folder, entries, is_done, known.get("width"), known.get("height"), layer_entries
        )
    except ValueError as error:
        reason = str(error).removeprefix("H3 Timeline: ")
        return "memory", reason[:1].upper() + reason[1:] + "."
    if not store.has_segment_latents(files or folder, entry):
        return "files", "Its saved latents are missing."
    if ([[item["box"], item["frame"], item["label"], item.get("tokens", 2), item.get("frames"),
          item.get("new_scene", False), item.get("layer")] for item in saved]
            != [[item["box"], item["frame"], item["label"], item.get("tokens", 2), item.get("frames"),
                 item.get("new_scene", False), item.get("layer")] for item in memories]):
        return "sources", "Its visual memory sources changed."
    if record.get("layout") not in accepted_layouts:
        return "layout", "Its prompt or box settings changed since it was rendered."
    if not rules.segment_matches(entry, accepted_layouts, settings):
        return "settings", "The node's width, height, context, audio or reference size changed since it was rendered."
    if saved != memories:
        source = next(item["index"] for old, item in zip(saved, memories) if old != item)
        return "remembered", f"Box {source}, which it remembers, was rendered again."
    if rules.is_loop_closing(parsed, index):
        manifest_view = manifest if manifest is not None else {"segments": list(entries.values())}
        loop_info = _resolve_loop_source(folder, os.path.basename(folder), parsed, manifest_view, context=eff_context)
        saved_loop = record.get("loop_source")
        if loop_info is None or not loop_info["ready"] or saved_loop != loop_info["source_record"]:
            src_n = (loop_info["source_box_index"] + 1) if loop_info is not None else 1
            return "stale_loop", f"Box {src_n}'s first frame changed since this looped clip was rendered."
    stale = box_checks.stale_continuation_problem(folder, parsed, index, entry, entries, files=files)
    if stale_cache is not None and files is None:
        stale_cache[index] = stale
    if stale is not None:
        return "stale_continuation", stale["message"]
    return None

