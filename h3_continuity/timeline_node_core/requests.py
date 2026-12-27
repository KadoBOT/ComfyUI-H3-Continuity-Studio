"""Timeline HTTP status/video request handlers."""

import copy
import os

from .. import audio_tracks
from .. import bridges
from .. import media
from .. import nodes as continuity
from .. import partial_video
from .. import replacement_candidates
from .. import timeline as rules
from .. import stacks
from .. import store
from .. import timing
from .. import track_output
from .helpers import (
    FULL_VIDEO_CRF,
    _check_cancelled,
    _missing_media_error,
    _view,
    read_request,
    replacement_states,
    video_so_far,
)
from .status import (
    _status,
    box_problem,
)

def status_test(parsed, folder, entries, known, context, *, stale_cache=None, manifest=None):
    """(is_done(index, entry), reasons): the status's test for a saved box, kept per index, and why each isn't done."""
    checked, reasons = {}, {}

    def is_done(index, entry):
        if index not in checked:
            problem = box_problem(parsed, index, entry, folder, entries, known, context, is_done,
                                  stale_cache=stale_cache, manifest=manifest)
            if problem:
                reasons[index] = problem[1]
            checked[index] = problem is None
        return checked[index]
    return is_done, reasons


def _inspect_materialize_write(folder, parsed, manifest, aligned, is_done, bridge_known, *, materialize_video=True,
                               pin_target_audio=False, take_index=None):
    """Check (read-only) whether a materializing status needs to write manifest.json or build stacks/videos.

    Returns `(needs_write, precomputed_stacks)` where `precomputed_stacks` is `(view, waiting)` when stacks were
    inspected and all fresh, or `None` otherwise.
    """
    if aligned and os.path.isdir(folder):
        return True, None
    count = len(parsed.boxes)
    view, waiting, precomputed_stacks = manifest, [], None
    if parsed.layers or any(stacks.has_clip_edits(parsed, i) for i in range(count)):
        view, waiting, needs_stack_build = stacks.inspect(
            folder, parsed, manifest, count, partial=True, take_index=take_index
        )
        if needs_stack_build:
            return True, None
        precomputed_stacks = (view, waiting)
    if not materialize_video:
        return False, precomputed_stacks
    if parsed.tracks is not None:
        return True, None
    if not count:
        return False, precomputed_stacks
    placed = store.placed(manifest, count)
    done = {entry["index"] - 1 for entry in placed if is_done(entry["index"] - 1, entry)}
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
    complete = bool(count) and len(done | kept) == count and not missing and next_index is None
    keys = bridges.splice(parsed, bridge_known, folder=folder, manifest=manifest, pin_target_audio=pin_target_audio)
    spliced = bridges.spliced(folder, manifest, keys, timeline=parsed) if keys else []
    _, replaced, unchecked = replacement_states(folder, parsed, manifest, done, bridge_known)
    if unchecked:
        return False, precomputed_stacks
    try:
        soundtrack = audio_tracks.marked(parsed, manifest.get("reference_audio"))
        sources = audio_tracks.soundtrack_sources(soundtrack)
    except ValueError:
        return False, precomputed_stacks
    if complete and not waiting:
        joined = {**view, "segments": store.placed(view, count)}
        needs_video = store.current_full_video(folder, joined, [*spliced, *replaced], sources,
                                               loop_trim=rules.is_loop_trim_active(parsed)) is None
        return needs_video, None if needs_video else precomputed_stacks
    if parsed.video_slices and manifest.get("source"):
        return True, None
    playable = done | kept
    so_far_count = next((i for i in range(count) if i not in playable), count)
    if so_far_count < 1 or (so_far_count == count and not waiting):
        return False, precomputed_stacks
    joined = {**view, "segments": store.placed(view, so_far_count)}
    if len(joined["segments"]) != so_far_count or not all(entry.get("video") for entry in joined["segments"]):
        return False, precomputed_stacks
    indices = {box.id: index for index, box in enumerate(parsed.boxes)}
    inside = [entry for entry in spliced if indices.get(entry.get("box"), so_far_count) < so_far_count]
    kept_r = [entry for entry in replaced if indices.get(entry.get("box"), so_far_count) < so_far_count]
    needs_video = store.current_full_video(folder, joined, [*inside, *kept_r], sources,
                                           key="preview_video", blend_seams=False) is None
    return needs_video, None if needs_video else precomputed_stacks


def _needs_materialize_write(folder, parsed, manifest, aligned, is_done, bridge_known, *, materialize_video=True,
                             pin_target_audio=False):
    """Check (read-only) whether a materializing status actually needs to write manifest.json or start a build."""
    return _inspect_materialize_write(folder, parsed, manifest, aligned, is_done, bridge_known,
                                      materialize_video=materialize_video, pin_target_audio=pin_target_audio)[0]


def _finish_status_timed_text(status, parsed, context):
    if parsed.timed_text is not None:
        for index, item in enumerate(status["boxes"]):
            item.update(text_window=None, effective_prompt=None)
            if context is None:
                item["text_note"] = "Current context_frames is unresolved; effective timed text cannot be projected."
                continue
            try:
                window = rules.text_window(parsed, index, context)
                slots = rules.box_slots(parsed, index, context)
                prompt = rules.rewrite(rules.assemble_prompt(parsed, index, context), slots.tags)
                item.update(text_window=window,
                            effective_prompt=rules.timed_prompt(parsed, index, context, prompt, slots.mode, window))
            except ValueError as error:
                item["text_note"] = str(error)
    return status


def _request_status_prepared(body_name, parsed, folder, known, context, *, materialize=True, managed_owner=None,
                             cancelled=None, preloaded=None, materialize_video=None, include_cached_videos=True,
                             background_video=True):
    """Build status from already-parsed Timeline. Uses shared read lock unless manifest/video writes are needed."""
    _check_cancelled(cancelled)
    do_video = materialize if materialize_video is None else materialize_video
    if do_video:
        from ..sequence_auth import authorize_sequence
        authorize_sequence(body_name, managed_owner, "full_video")
    name = os.path.basename(folder)
    pin_audio = bool(known.get("pin_target_audio"))
    bridge_known = bridges.settings(known.get("width"), known.get("height"), context,
                                    known.get("carry_audio"), audio_context_frames=known.get('audio_context_frames', 0))
    if not materialize and not do_video:
        with continuity.sequence_read_lock(folder):
            _check_cancelled(cancelled)
            use_preloaded = False
            if preloaded is not None:
                manifest, is_done, reasons, stale_cache, _aligned, stamp = preloaded
                use_preloaded = (store.manifest_stamp(folder) == stamp)
            if not use_preloaded:
                manifest = store.load_manifest(folder)
                store.align(manifest, [box.id for box in parsed.boxes])
                entries = {entry["index"]: entry for entry in manifest["segments"]}
                stale_cache = {}
                is_done, reasons = status_test(parsed, folder, entries, known, context, stale_cache=stale_cache, manifest=manifest)
            status = _status(name, folder, parsed, manifest, is_done, reasons, materialize=False,
                             managed_owner=managed_owner, known=bridge_known, stale_cache=stale_cache,
                             cancelled=cancelled, _lock_held=True, materialize_video=False,
                             include_cached_videos=include_cached_videos, background_video=background_video,
                             pin_target_audio=pin_audio)
        return _finish_status_timed_text(status, parsed, context)

    # Optimistic shared read-lock path for materializing status when nothing needs writing/building.
    need_write = False
    with continuity.sequence_read_lock(folder):
        _check_cancelled(cancelled)
        use_preloaded = False
        if preloaded is not None:
            manifest, is_done, reasons, stale_cache, aligned, stamp = preloaded
            use_preloaded = (store.manifest_stamp(folder) == stamp)
        if not use_preloaded:
            manifest = store.load_manifest(folder)
            aligned = store.align(manifest, [box.id for box in parsed.boxes])
            entries = {entry["index"]: entry for entry in manifest["segments"]}
            stale_cache = {}
            is_done, reasons = status_test(parsed, folder, entries, known, context, stale_cache=stale_cache, manifest=manifest)
        take_index = stacks.TakeIndex(folder, cancelled=cancelled)
        need_write, precomputed_stacks = _inspect_materialize_write(
            folder, parsed, manifest, aligned, is_done, bridge_known,
            materialize_video=do_video, pin_target_audio=pin_audio, take_index=take_index)
        if not need_write:
            status = _status(name, folder, parsed, manifest, is_done, reasons, materialize=False,
                             managed_owner=managed_owner, known=bridge_known, stale_cache=stale_cache,
                             cancelled=cancelled, _lock_held=True, materialize_video=False,
                             include_cached_videos=include_cached_videos, background_video=background_video,
                             pin_target_audio=pin_audio, precomputed_stacks=precomputed_stacks,
                             take_index=take_index)
            return _finish_status_timed_text(status, parsed, context)

    # Exclusive per-sequence write lock only when manifest persistence or video/stack materialization is required.
    with continuity.sequence_lock(folder):
        _check_cancelled(cancelled)
        manifest = store.load_manifest(folder)
        if store.align(manifest, [box.id for box in parsed.boxes]) and os.path.isdir(folder):
            store.write_manifest(folder, manifest)
        entries = {entry["index"]: entry for entry in manifest["segments"]}
        stale_cache = {}
        is_done, reasons = status_test(parsed, folder, entries, known, context, stale_cache=stale_cache, manifest=manifest)
        status = _status(name, folder, parsed, manifest, is_done, reasons, materialize=materialize,
                         managed_owner=managed_owner, known=bridge_known, stale_cache=stale_cache,
                         cancelled=cancelled, _lock_held=True, materialize_video=do_video,
                         include_cached_videos=include_cached_videos, background_video=background_video,
                         pin_target_audio=pin_audio)
    return _finish_status_timed_text(status, parsed, context)


def request_status(body, *, materialize=False, materialize_video=None, include_cached_videos=True,
                   managed_owner=None, cancelled=None, background_video=True):
    """Status for the editor from {"name", "timeline", "settings"}. Settings it could not read are None
    and not compared; the references are never compared."""
    if not isinstance(body, dict):
        return {"ok": False, "error": "H3 Timeline: the status request is not JSON object"}
    try:
        _check_cancelled(cancelled)
        parsed, folder, known, context = read_request(body)
        return _request_status_prepared(body.get("name"), parsed, folder, known, context,
                                        materialize=materialize, managed_owner=managed_owner, cancelled=cancelled,
                                        materialize_video=materialize_video, include_cached_videos=include_cached_videos,
                                        background_video=background_video)
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}


def request_video_build(body, *, managed_owner=None, cancelled=None):
    """Explicitly trigger an on-demand background build of the draft preview, video so far, partial video, master,
    or custom mezzanine/delivery export."""
    if not isinstance(body, dict):
        return {"ok": False, "error": "H3 Timeline: the video build request must be a JSON object"}
    quality = body.get("quality", "draft")
    if quality not in ("draft", "master"):
        return {"ok": False, "error": "H3 Timeline: quality must be 'draft' or 'master'"}
    try:
        from .. import delivery as _delivery
        delivery_spec = _delivery.resolve_delivery_spec(body, default_crf=FULL_VIDEO_CRF, check_available=True)
        _check_cancelled(cancelled)
        parsed, folder, known, context = read_request(body)
        from ..sequence_auth import authorize_sequence
        authorize_sequence(body.get("name"), managed_owner, "full_video")
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}
    name = os.path.basename(folder)
    pin_audio = bool(known.get("pin_target_audio"))
    bridge_known = bridges.settings(known.get("width"), known.get("height"), context,
                                    known.get("carry_audio"), audio_context_frames=known.get('audio_context_frames', 0))
    effective_crf = delivery_spec["crf"] if delivery_spec.get("crf") is not None else FULL_VIDEO_CRF
    is_default_mp4 = bool(delivery_spec.get("is_default_mp4", True))
    try:
        # Hold sequence_lock ONLY for loading/aligning manifest and eligibility validation (make=False).
        with continuity.sequence_lock(folder):
            _check_cancelled(cancelled)
            manifest = store.load_manifest(folder)
            if store.align(manifest, [box.id for box in parsed.boxes]) and os.path.isdir(folder):
                store.write_manifest(folder, manifest)
            entries = {entry["index"]: entry for entry in manifest["segments"]}
            stale_cache = {}
            is_done, reasons = status_test(parsed, folder, entries, known, context, stale_cache=stale_cache, manifest=manifest)
            count = len(parsed.boxes)
            placed = store.placed(manifest, count)
            done = {entry["index"] - 1 for entry in placed if is_done(entry["index"] - 1, entry)}
            kept = {entry["index"] - 1 for entry in placed if store.has_segment_latents(folder, entry)} - done
            for i in range(count):
                if i in done or i in kept:
                    continue
                if stacks._box_source_take(parsed, i) is not None or stacks._box_freeze(parsed, i) is not None:
                    resolved = stacks._resolve_base_entry(folder, parsed, manifest, i)
                    if (resolved is not None and resolved[1].get("video")
                            and os.path.isfile(os.path.join(resolved[0], resolved[1]["video"]["file"]))):
                        done.add(i)
            missing = {i for i in range(count) if rules.is_imported(parsed, i) and i not in done and i not in kept}
            next_index = next((i for i in rules.render_order(parsed) if i not in done and i not in kept and i not in missing), None)
            keys = bridges.splice(parsed, bridge_known, folder=folder, manifest=manifest, pin_target_audio=pin_audio)
            spliced = bridges.spliced(folder, manifest, keys, timeline=parsed) if keys else []
            current_takes = replacement_candidates.takes(folder, parsed, manifest) if parsed.replacements else None
            _, replaced, unchecked = replacement_states(folder, parsed, manifest, done, bridge_known, current_takes=current_takes)
            view, restack, waiting = manifest, None, []
            has_edits = any(stacks.has_clip_edits(parsed, i) for i in range(count))
            if parsed.layers or has_edits:
                restack = stacks.restacker(parsed, count, partial=True)
                view, waiting = stacks.substitute(folder, parsed, manifest, count, effective_crf, partial=True, make=False)
            complete = bool(count) and len(done | kept) == count and not missing and next_index is None
            track_mode = parsed.tracks is not None
            soundtrack = audio_tracks.marked(parsed, manifest.get('reference_audio'))
            if unchecked:
                return {"ok": False, "error": unchecked}
            if quality == "master" or not is_default_mp4:
                if missing:
                    return {"ok": False, "error": _missing_media_error(parsed, missing)}
                if not complete:
                    return {"ok": False, "error": "Render every clip before exporting the master full video."}
                if waiting:
                    return {"ok": False, "error": " ".join(waiting)}

        # sequence_lock is released BEFORE any CPU compositing (stacks.substitute make=True) or background export spawn.
        _check_cancelled(cancelled)
        sync_error = ""
        if track_mode:
            active_bridge_ids = {e['box'] for e in spliced}
            mode = 'full' if complete and not waiting else ('partial' if parsed.video_slices else 'so_far')
            build_q = quality if mode == 'full' else 'draft'
            if mode == 'full' and build_q == 'draft' and is_default_mp4:
                m_rec, _, _ = track_output.ensure(folder, name, parsed, manifest, effective_crf, 'full', make=False, quality='master',
                                                  active_bridges=active_bridge_ids, delivery=delivery_spec)
                if m_rec is None:
                    rec, bld, note = track_output.ensure(folder, name, parsed, manifest, effective_crf, 'full', make=True, quality='draft',
                                                         active_bridges=active_bridge_ids, delivery=delivery_spec)
                    if rec is None and not bld and note:
                        sync_error = note
            else:
                rec, bld, note = track_output.ensure(folder, name, parsed, manifest, effective_crf, mode, make=True, quality=build_q,
                                                     active_bridges=active_bridge_ids, delivery=delivery_spec)
                if rec is None and not bld and note:
                    sync_error = note
        else:
            if parsed.layers or has_edits:
                view, waiting = stacks.substitute(folder, parsed, manifest, count, effective_crf, partial=True, make=True)
            if complete and not waiting:
                joined = {**view, "segments": store.placed(view, count)}
                sources = audio_tracks.soundtrack_sources(soundtrack)
                loop_trim = rules.is_loop_trim_active(parsed)
                dkey = media.delivery_fingerprint_key(delivery_spec)
                if is_default_mp4:
                    saved_master = store.current_full_video(folder, joined, [*spliced, *replaced], sources,
                                                            key="full_video", blend_seams=True, loop_trim=loop_trim)
                else:
                    saved_master = store.current_full_video(folder, joined, [*spliced, *replaced], sources,
                                                            key="delivery_video", blend_seams=(quality == "master"),
                                                            loop_trim=loop_trim, delivery_key=dkey)
                if saved_master is None:
                    kind = "full" if quality == "master" else "draft"
                    saved_target = (None if (kind == "full" or not is_default_mp4) else
                                    store.current_full_video(folder, joined, [*spliced, *replaced], sources,
                                                             key="draft_video", blend_seams=False, loop_trim=loop_trim))
                    if saved_target is None:
                        note = continuity.rebuild_full_video(folder, name, joined, effective_crf, spliced, soundtrack,
                                                             managed_owner=managed_owner, replaced=replaced, background=True,
                                                             kind=kind, restack=restack, loop_trim=loop_trim, timeline=parsed,
                                                             delivery=delivery_spec)
                        check_kind = kind if is_default_mp4 else "delivery"
                        if not continuity.full_video_state(folder, check_kind)["building"] and note != continuity.BUILDING and not note.startswith("Full video:"):
                            sync_error = note
            elif parsed.video_slices and manifest.get("source"):
                rec, bld, note = partial_video.start_build(folder, name, parsed, view, done | kept, soundtrack, effective_crf,
                                                           blend_seams=False, preset="veryfast", restack=restack)
                if rec is None and not bld and note:
                    sync_error = note
            else:
                sf_rec, sf_bld, sf_note = video_so_far(name, folder, parsed, view, done | kept, spliced, replaced, soundtrack,
                                                       managed_owner, restack, make=True)
                if sf_rec is None and not sf_bld and sf_note:
                    sync_error = sf_note

        if sync_error:
            return {"ok": False, "error": sync_error}
        with continuity.sequence_read_lock(folder):
            _check_cancelled(cancelled)
            latest_manifest = store.load_manifest(folder)
            store.align(latest_manifest, [box.id for box in parsed.boxes])
            latest_entries = {entry["index"]: entry for entry in latest_manifest["segments"]}
            latest_stale = {}
            latest_done, latest_reasons = status_test(parsed, folder, latest_entries, known, context,
                                                      stale_cache=latest_stale, manifest=latest_manifest)
            status = _status(name, folder, parsed, latest_manifest, latest_done, latest_reasons, materialize=False,
                             managed_owner=managed_owner, known=bridge_known, stale_cache=latest_stale,
                             cancelled=cancelled, _lock_held=True, materialize_video=False,
                             include_cached_videos=True, pin_target_audio=pin_audio)
        return _finish_status_timed_text(status, parsed, context)
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}


def request_export_stems(body, *, managed_owner=None, cancelled=None):
    """Export standalone lossless 24-bit WAV or FLAC audio stems (generated, soundtrack slots, combined mix)."""
    if not isinstance(body, dict):
        return {"ok": False, "error": "H3 Timeline: the stem export request must be a JSON object"}
    try:
        from .. import delivery as _delivery
        spec = _delivery.resolve_delivery_spec(
            {**body, "export_stems": True},
            default_crf=FULL_VIDEO_CRF,
            check_available=True,
        )
        _check_cancelled(cancelled)
        parsed, folder, known, context = read_request(body)
        from ..sequence_auth import authorize_sequence
        authorize_sequence(body.get("name"), managed_owner, "full_video")
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}
    name = os.path.basename(folder)
    pin_audio = bool(known.get("pin_target_audio"))
    bridge_known = bridges.settings(known.get("width"), known.get("height"), context,
                                    known.get("carry_audio"), audio_context_frames=known.get('audio_context_frames', 0))
    try:
        with continuity.sequence_read_lock(folder):
            _check_cancelled(cancelled)
            manifest = copy.deepcopy(store.load_manifest(folder))
            store.align(manifest, [box.id for box in parsed.boxes])
            count = len(parsed.boxes)
            keys = bridges.splice(parsed, bridge_known, folder=folder, manifest=manifest, pin_target_audio=pin_audio)
            spliced = bridges.spliced(folder, manifest, keys, timeline=parsed) if keys else []
            soundtrack = audio_tracks.marked(parsed, manifest.get('reference_audio'))
            loop_trim = rules.is_loop_trim_active(parsed)
        # Encode stems outside sequence_lock
        _check_cancelled(cancelled)
        joined = {**manifest, "segments": store.placed(manifest, count)}
        ordered = continuity.ordered_parts(joined, spliced, (), timeline=parsed, loop_trim=loop_trim)
        parts_for_st = continuity.audio_parts(joined, ordered, timeline=parsed) if soundtrack else None
        final_audio, gen_audio, slot_audios = continuity._assemble_routed_audio(
            folder,
            soundtrack,
            parts_for_st,
            ordered,
            loop_wrap=loop_trim,
            manifest=joined,
            timeline=parsed,
            delivery=spec,
        )
        stems = media.export_audio_stems(
            folder,
            name,
            generated=gen_audio,
            soundtrack_slots=slot_audios,
            mixed=final_audio,
            stem_format=spec["stem_format"],
        )
        items = [
            {
                **{k: v for k, v in s.items() if k != "path"},
                "view": _view(name, s["file"], str(s.get("samples", 0))),
            }
            for s in stems
        ]
        return {"ok": True, "format": spec["stem_format"], "audio_routing": spec["audio_routing"], "stems": items}
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}


def describe(plan, count, saved, preserve_following=False):
    """Info text for the box about to render; `saved` is the number of saved segments."""
    n = plan.index + 1
    slots = plan.slots
    mode = "FLF2VA + RefMods" if plan.box.flf_refmods and slots.mode == "flf2va" else slots.mode.upper()
    parts = [f"Box {n} of {count} (segment {n}): {mode}."]
    if plan.carried:
        parts.append(f"{plan.frames} new frames ({timing.seconds(plan.frames):.2f} s) after {plan.carried} carried "
                     f"from box {n - 1}, {plan.generated} frames generated.")
    else:
        parts.append(f"{'Cut: no frames' if plan.index else 'Nothing'} carried; {plan.frames} frames "
                     f"({timing.seconds(plan.frames):.2f} s).")
    if slots.tags:
        parts.append(", ".join(f"{tag} = {name}" for name, tag in slots.tags.items()) + ".")
    if slots.first:
        parts.append(f"First frame {slots.first}.")
    if slots.last:
        parts.append(f"Last frame {slots.last}.")
    parts.append(f"Seed {plan.box.seed}.")
    if saved >= n:
        parts.append(f"Saving it moves {f'segments {n}-{saved}' if saved > n and not preserve_following else f'segment {n}'} to takes/.")
    return " ".join(parts + plan.notes)

