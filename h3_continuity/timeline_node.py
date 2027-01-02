"""H3 Timeline: renders the next or selected box, carrying continuity from its saved neighbors."""

import copy
import datetime
import hashlib
import json
import logging
import math
import os
import re

from comfy_api.latest import io
from comfy_execution.graph_utils import ExecutionBlocker

from . import conditioning, latents, media, store, timing, shot_preview, refmods, audio_tracks, visual_memory, trajectory_carry
from . import box_checks, bridges, dialogue, studio_pictures, voice_clips, reference_replacements, replacement_candidates
from . import partial_video, patches, replacement, regeneration, layers, stacks, stills, track_output, tracks, imported_videos, sequence_mastering
from . import continuity_resolution, disk_cache, scene_join
from . import nodes as continuity
from . import timeline as rules
from . import validation
from .interrupt import check_interrupted
from .story_node import StoryType
from .still_nodes import StillRecipeType

_LOGGER = logging.getLogger(__name__)
IMAGE_SLOTS = rules.IMAGE_SLOTS
AUDIO_SLOTS = [f"audio{i}" for i in range(1, rules.MAX_REF_AUDIOS + 1)]
EMPTY_TIMELINE = '{"version": 1, "prompt": "", "boxes": []}'
FULL_VIDEO_CRF = 16
MAX_RESOLUTION = 16384


class MediaHashes:
    """SHA-1 of the references and keyframes a box uses; each input is hashed once per run."""

    def __init__(self, images, audios):
        self.images, self.audios, self.digests = images, audios, {}

    def digest(self, name):
        if name not in self.digests:
            digest = hashlib.sha1(name.encode("utf-8"))
            if name in self.images:
                data = self.images[name] if name.startswith('video') else self.images[name][:1]
            else:
                audio = self.audios[name]
                digest.update(str(int(audio["sample_rate"])).encode("utf-8"))
                data = audio["waveform"]
            digest.update(str(tuple(data.shape)).encode("utf-8"))
            # Avoid a second full-video copy while hashing every frame in presentation order.
            for chunk in data if name.startswith('video') else (data,):
                chunk = chunk.detach().float().contiguous().cpu()
                digest.update(chunk.numpy().tobytes())
            self.digests[name] = digest.hexdigest()
        return self.digests[name]

    def of(self, slots, keyframes=True):
        def pick(names):
            return [[name, self.digest(name)] for name in names if name]

        value = {"references": pick(slots.image_inputs), "audios": pick(slots.audio_inputs)}
        if slots.video_inputs:
            value.update(videos=pick(slots.video_inputs), video_audios=pick(slots.video_audio_inputs))
        if keyframes:
            value.update(first=pick([slots.first]), last=pick([slots.last]))
        if slots.refmods:
            value["refmods"] = [{key: ref.get(key) for key in ("slot", "name", "member", "kind", "strength", "stamp")}
                                for ref in slots.refmods]
        return hashlib.sha1(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def _is_imported_entry(entry):
    return isinstance(entry, dict) and bool(entry.get("imported") or (entry.get("timeline") or {}).get("imported"))


def _missing_media_error(parsed, missing):
    labels = []
    for i in sorted(missing):
        src = parsed.import_name[i] if i < len(getattr(parsed, "import_name", ())) else ""
        labels.append(f"clip {i + 1} ({src})" if src else f"clip {i + 1}")
    noun = "clip" if len(labels) == 1 else "clips"
    return f"Cannot export full video: missing imported {noun} {', '.join(labels)} — relink or re-import video."


_MISSING_IMPORTED_REASON = "Imported video file is missing — relink or re-import video."


def _view(name, filename, version):
    return {"filename": filename, "subfolder": f"h3_sequences/{name}", "type": "output", "v": version}


def replacement_states(folder, parsed, manifest, done, known, *, current_takes=None):
    """(each replacement's State, or None while context_frames is unknown; the candidates the full video plays;
    why the full video can't be checked, or "")."""
    if not parsed.replacements:
        return [], [], ""
    context = known.get("context_frames")
    if context is None:
        note = ("Full video not rebuilt: the node's context_frames is unknown, so the selected replacements can't be "
                "checked." if any(item.get("selected") for item in parsed.replacements) else "")
        return None, [], note
    found = replacement_candidates.states(folder, parsed, manifest, done, known, context, current_takes=current_takes)
    return found, list(replacement_candidates.active(found).values()), ""


def selections(folder, parsed, manifest, by_index, is_done, known):
    """{box id, candidate} of each selected candidate the full video plays now, for H3 Save Segment to check again."""
    done = {i for i in range(len(parsed.boxes)) if i + 1 in by_index and is_done(i, by_index[i + 1])}
    _, replaced, _ = replacement_states(folder, parsed, manifest, done, known)
    return [{"box": entry["box"], "candidate": entry["candidate"]} for entry in replaced]


def video_clock(parsed, ordered):
    """Where the full video's (or the video so far's) frames sit on the Timeline, for the Studio's playhead:
    [[first video frame, frames, first Timeline frame, 1 when the Timeline advances with it or 0 while a bridge
    inserts time]] for each of `ordered`'s parts (nodes.ordered_parts), on the 24 fps clock."""
    starts, position = {}, 0
    trim_by_box = {}
    ti_list = getattr(parsed, "trim_in", None) or []
    for index, box in enumerate(parsed.boxes):
        starts[box.id] = position
        if index < len(ti_list) and ti_list[index]:
            trim_by_box[box.id] = int(ti_list[index])
        position += rules.visible_frames(parsed, index)
    clock, video = [], 0
    for entry, first, count, inserted in ordered:
        if "box" not in entry:  # a saved segment names its box in its record; bridges and candidates at the top
            box_id = (entry.get("timeline") or {}).get("box")
            trim_off = max(0, int(entry.get("trim_head_handle") or 0)) if "stack" in entry else trim_by_box.get(box_id, 0)
            at, moves = starts.get(box_id, 0) + max(0, first - trim_off), 1
        elif inserted:
            at, moves = starts.get(entry.get("box"), 0), 0
        else:
            at, moves = starts.get(entry.get("box"), 0) - (entry.get("timeline") or {}).get("left", 0), 1
        clock.append([video, count, at, moves])
        video += count
    return clock


def _clock(parsed, joined, bridges_played, replaced, *, loop_trim=False):
    try:
        return video_clock(parsed, continuity.ordered_parts(joined, bridges_played, replaced, timeline=parsed, loop_trim=loop_trim))
    except (ValueError, KeyError):
        return None


def _manifest_needs_master(folder, parsed, joined, spliced, replaced, track_mode, has_draft, *, loop_trim=False):
    """Manifest-only check (never opens videos with PyAV) for whether a complete timeline needs a master export."""
    from . import cut_transitions as ct
    if has_draft or track_mode or replaced:
        return True
    if any(ct.is_visual_active(tr) for tr in getattr(parsed, "cut_transitions", None) or ()):
        return True
    try:
        ordered = continuity.ordered_parts(joined, spliced, replaced, timeline=parsed, loop_trim=loop_trim)
    except ValueError:
        return True
    if any(item is not None for item in continuity._video_seams(folder, ordered)):
        return True
    specs = set()
    for entry in [*joined["segments"], *spliced]:
        video = entry.get("video") or {}
        specs.add((
            video.get("width"),
            video.get("height"),
            float(video.get("fps") or 24.0),
            video.get("color_space") or "sRGB",
            video.get("codec") or "H.264",
        ))
    return len(specs) > 1


def video_so_far(name, folder, parsed, manifest, playable, spliced, replaced, soundtrack, managed_owner=None,
                 restack=None, *, make=True, mastering=None, check_cancel=None):
    """The video so far: the boxes from the first up to the first one without a take, with their bridges and selected
    replacements, and the marked soundtrack (or their own audio), so timing can be checked before every box renders.
    A stacked clip plays the stack of the videos with takes; with every box rendered, it plays until the other
    videos are too. `manifest` holds the stacks in place (stacks.substitute) and `restack` rechecks them.
    With `make=False`, only reads cached preview or active build state without starting an encode.
    Returns ({"record", "boxes", "clock"} or None, building, why it could not be built or "")."""
    count = next((i for i in range(len(parsed.boxes)) if i not in playable), len(parsed.boxes))
    waiting = " ".join(stacks.waiting(folder, parsed, manifest, count)) if parsed.layers else ""
    if count < 1 or (count == len(parsed.boxes) and not waiting) or soundtrack is None:
        return None, False, ""
    indices = {box.id: index for index, box in enumerate(parsed.boxes)}
    joined = {**manifest, "segments": [entry for entry in store.placed(manifest, count)]}
    if len(joined["segments"]) != count or not all(entry.get("video") for entry in joined["segments"]):
        return None, False, ""
    inside = [entry for entry in spliced if indices.get(entry.get("box"), count) < count]
    kept = [entry for entry in replaced if indices.get(entry.get("box"), count) < count]
    try:
        sources = audio_tracks.soundtrack_sources(soundtrack)
    except ValueError:
        return None, False, ""
    from . import cut_transitions as ct
    ct_fp = ct.fingerprint_payload(getattr(parsed, "cut_transitions", None))
    cg_fp = sequence_mastering.grade_fingerprint(parsed)
    record = store.current_full_video(folder, joined, [*inside, *kept], sources, key="preview_video",
                                      blend_seams=False, mastering=mastering, cut_transitions=ct_fp,
                                      color_grade_hash=cg_fp)
    state = continuity.full_video_state(folder, "preview")
    note, building = "", bool(state["building"])
    if record is None and make:
        try:
            note = continuity.rebuild_full_video(folder, name, joined, FULL_VIDEO_CRF, inside, soundtrack,
                                                 managed_owner=managed_owner, replaced=kept, background=True,
                                                 kind="preview", restack=restack, timeline=parsed,
                                                 mastering=mastering, check_cancel=check_cancel)
        except (OSError, ValueError) as error:
            note = f"Video so far could not be saved: {error}"
        building = continuity.full_video_state(folder, "preview")["building"]
        record = store.current_full_video(folder, joined, [*inside, *kept], sources, key="preview_video",
                                          blend_seams=False, mastering=mastering, cut_transitions=ct_fp,
                                          color_grade_hash=cg_fp)
        if building or note == continuity.BUILDING:
            note = ""
        else:
            note = note.replace("Full video", "Video so far", 1)
    elif record is None and not make:
        fp = store.full_video_fingerprint(folder, joined, [*inside, *kept], sources, blend_seams=False,
                                          cut_transitions=ct_fp, color_grade_hash=cg_fp)
        if not building and state.get("error") and state.get("fingerprint") == fp:
            note = state["error"].replace("Full video", "Video so far", 1)
    if record is None and (building or (make and note == "")):
        # While the next one builds, the last one keeps playing, so the Studio can swap it in at the same moment.
        earlier = manifest.get("preview_video") or {}
        file, shown = earlier.get("file"), min(int(earlier.get("boxes") or 0), count)
        if shown and file == os.path.basename(file) and os.path.isfile(os.path.join(folder, file)):
            older = {**manifest, "segments": store.placed(manifest, shown)}
            within = [entry for entry in inside if indices.get(entry.get("box"), shown) < shown]
            replacing = [entry for entry in kept if indices.get(entry.get("box"), shown) < shown]
            return {"record": earlier, "boxes": shown, "clock": _clock(parsed, older, within, replacing)}, True, waiting
    if record is None:
        return None, building, note
    return {"record": record, "boxes": count, "clock": _clock(parsed, joined, inside, kept)}, building, waiting


def _check_cancelled(cancelled):
    if cancelled is not None and cancelled.is_set():
        from .takes import RequestCancelled
        raise RequestCancelled()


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
        prereq_reasons = rules.disabled_prerequisite_reasons(parsed, manifest=manifest)
        required_indices = rules.required_box_indices(parsed, manifest=manifest)
        required_missing = missing & required_indices
        next_index = next(
            (i for i in rules.render_order(parsed) if i in required_indices and i not in done and i not in kept and i not in required_missing),
            None,
        )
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
        enabled_indices = {i for i in range(count) if not rules.clip_disabled(parsed, i)}
        complete = bool(enabled_indices) and required_indices.issubset(done | kept) and not required_missing and next_index is None
        track_mode = parsed.tracks is not None or rules.has_disabled_clips(parsed)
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
        if required_missing and not export_error:
            export_error = _missing_media_error(parsed, required_missing)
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
                from . import cut_transitions as ct
                ct_fp = ct.fingerprint_payload(getattr(parsed, "cut_transitions", None))
                cg_fp = sequence_mastering.grade_fingerprint(parsed)
                can_build = bool(all_have_video and sources is not None)
                saved_master = (store.current_full_video(folder, joined, [*spliced, *replaced], sources,
                                                         key="full_video", blend_seams=True, loop_trim=loop_trim,
                                                         cut_transitions=ct_fp, color_grade_hash=cg_fp)
                                if can_build else None)
                saved_draft = (None if saved_master is not None else
                               (store.current_full_video(folder, joined, [*spliced, *replaced], sources,
                                                         key="draft_video", blend_seams=False, loop_trim=loop_trim,
                                                         cut_transitions=ct_fp, color_grade_hash=cg_fp)
                                if can_build else None))
                if do_video and saved_master is None and soundtrack is not None:
                    from .timeline_api.service import authorize_sequence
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
                                                            key="full_video", blend_seams=True, loop_trim=loop_trim,
                                                            cut_transitions=ct_fp, color_grade_hash=cg_fp)
                master_state = continuity.full_video_state(folder, "full")
                draft_state = continuity.full_video_state(folder, "draft")
                master_building = bool(master_state["building"])
                draft_building = bool(draft_state["building"])
                record = saved_master or saved_draft
                if record:
                    full_video = _view(name, record["file"],
                                       sequence_mastering.cache_tag(record["sources"], record.get("mastering")))
                master_ready = saved_master is not None
                quality = "master" if master_ready else ("draft" if saved_draft is not None else None)
                building = master_building or (draft_building and not master_ready)
                building_quality = "master" if master_building else ("draft" if draft_building and not master_ready else None)
                if not export_error and can_build:
                    if not master_building and master_state.get("error"):
                        fp_m = store.full_video_fingerprint(folder, joined, [*spliced, *replaced], sources,
                                                            blend_seams=True, loop_trim=loop_trim,
                                                            cut_transitions=ct_fp, color_grade_hash=cg_fp)
                        if master_state.get("fingerprint") == fp_m:
                            export_error = master_state["error"]
                    elif not draft_building and draft_state.get("error") and record is None:
                        fp_d = store.full_video_fingerprint(folder, joined, [*spliced, *replaced], sources,
                                                            blend_seams=False, loop_trim=loop_trim,
                                                            cut_transitions=ct_fp, color_grade_hash=cg_fp)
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
                if record and record.get("mastering"):
                    video_export["mastering"] = record["mastering"]
            elif not current and parsed.video_slices and manifest.get("source") and soundtrack is not None:
                _, _, rendered_count, prep_fp, prep_note = partial_video._prepare(
                    folder, parsed, view, playable, soundtrack, blend_seams=False)
                pstate = partial_video.state(folder)
                partial_building = bool(pstate["building"])
                partial = (partial_video.current(folder, parsed, view, playable, soundtrack, blend_seams=False)
                           or partial_video.current(folder, parsed, view, playable, soundtrack, blend_seams=True))
                if do_video and partial is None:
                    from .timeline_api.service import authorize_sequence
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
                    if partial and partial.get("mastering"):
                        video_export["mastering"] = partial["mastering"]
                elif export_error and not video_export.get("error"):
                    video_export["error"] = export_error
            if not current and not unchecked and soundtrack is not None and video_export["mode"] == "none":
                so_far_placed = store.placed(view, so_far_count) if so_far_count >= 1 else []
                can_build_sf = (so_far_count >= 1 and len(so_far_placed) == so_far_count
                                and all(entry.get("video") for entry in so_far_placed))
                if do_video and can_build_sf:
                    from .timeline_api.service import authorize_sequence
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
        missing_audio = audio_tracks.missing_slots(parsed)
        status = rules.status_payload(name, parsed, segments, next_index, thumb, full_video,
                                      movie_seconds, done, kept,
                                      missing_indices=missing,
                                      prerequisite_reasons=prereq_reasons,
                                      missing_audio_slots=missing_audio)
        status["complete"] = bool(complete)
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
            sf_rec = so_far["record"]
            status["preview_video"] = {
                "file": _view(name, sf_rec["file"], sequence_mastering.cache_tag(sf_rec["sources"], sf_rec.get("mastering"))),
                "boxes": so_far["boxes"], "total": count, "clock": so_far["clock"],
            }
        if so_far_building or partial_building:
            status["preview_video_building"] = True
        if so_far_note:
            status["preview_error"] = so_far_note
        if partial:
            status["partial_video"] = {
                "file": _view(name, partial["file"], sequence_mastering.cache_tag(partial["sources"], partial.get("mastering"))),
                "rendered": partial["rendered"], "boxes": partial["boxes"],
            }
            if parsed.all_bridges:
                status["partial_video"]["note"] = "Bridges and replacements are left out."
        if track_mode:
            active_bridge_ids = {e['box'] for e in spliced}
            span_bridges = _track_inserting_bridges(parsed, manifest, active_bridge_ids)
            spans = tracks.output_spans(tracks.document(parsed), active_bridges=span_bridges)
            total_track_frames = spans[-1]['outputEnd'] if spans else 0
            if loop_trim and total_track_frames > 1:
                total_track_frames -= 1
            status['seconds'] = total_track_frames / 24
            if include_cached_videos:
                mode = 'full' if complete and not waiting else ('partial' if parsed.video_slices else 'so_far')
                if do_video:
                    from .timeline_api.service import authorize_sequence
                    authorize_sequence(name, managed_owner, 'full_video')
                _check_cancelled(cancelled)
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
                        status['full_video'] = _view(
                            name, record['file'], sequence_mastering.cache_tag(record['sources'], record.get('mastering'))
                        )
                        status['full_video_clock'] = record['clock']
                    if t_building:
                        status['full_video_building'] = True
                    if note:
                        status['export_error'] = note
                    video_export = {
                        'mode': 'full', 'can_build': bool(complete and not waiting),
                        'boxes': len(enabled_indices), 'total': len(enabled_indices), 'ready': record is not None,
                        'quality': t_quality, 'master_ready': master_rec is not None,
                        'needs_master': bool(complete and not waiting and master_rec is None),
                        'building': t_building, 'building_quality': t_bld_q,
                        'error': note if not t_building else '',
                    }
                    if record and record.get('mastering'):
                        video_export['mastering'] = record['mastering']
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
                                                           rendered=len((done | kept) & enabled_indices), boxes=len(enabled_indices), note=note, clock=record['clock'])
                        else:
                            status['preview_video'] = dict(file=_view(name, record['file'], record['sources']),
                                                           boxes=len((done | kept) & enabled_indices), total=len(enabled_indices), clock=record['clock'])
                    if t_building:
                        status['preview_video_building'] = True
                    if note:
                        status['preview_error'] = note
                    can_build_t = len((done | kept) & enabled_indices) >= 1 or (mode == 'partial' and bool(manifest.get('source')))
                    video_export = {
                        'mode': mode if can_build_t else 'none', 'can_build': can_build_t,
                        'boxes': len((done | kept) & enabled_indices), 'total': len(enabled_indices), 'ready': record is not None,
                        'quality': 'draft' if record is not None else None,
                        'master_ready': False, 'needs_master': False,
                        'building': t_building, 'building_quality': 'draft' if t_building else None,
                        'error': note if not t_building else '',
                    }
        if include_cached_videos and video_export is not None:
            status["video_export"] = video_export
        from . import delivery as _delivery, subtitles as _subtitles
        status["delivery_capabilities"] = _delivery.probe_capabilities()
        status["subtitle_cues"] = _subtitles.count_cues(
            parsed,
            active_bridges=_track_inserting_bridges(
                parsed,
                manifest,
                {e["box"] for e in spliced if isinstance(e, dict) and e.get("box")},
            ),
        )
        delivery_rec = manifest.get("track_delivery" if track_mode else "delivery_video")
        delivery_state = continuity.full_video_state(folder, "delivery")
        if track_mode and not delivery_state.get("building"):
            track_delivery_state = track_output.delivery_state(folder)
            if track_delivery_state.get("building") or (track_delivery_state.get("error") and not delivery_state.get("error")):
                delivery_state = track_delivery_state
        delivery_building = bool(delivery_state.get("building"))
        delivery_error = delivery_state.get("error") or ""
        has_delivery_file = (
            isinstance(delivery_rec, dict) and bool(delivery_rec.get("file"))
            and os.path.isfile(os.path.join(folder, delivery_rec["file"]))
        )
        if has_delivery_file or delivery_building or delivery_error:
            delivery_payload = {"building": delivery_building}
            if delivery_error and not delivery_building:
                delivery_payload["error"] = delivery_error
            if has_delivery_file:
                delivery_payload["file"] = _view(name, delivery_rec["file"], delivery_rec.get("sources", ""))
                delivery_payload["delivery"] = delivery_rec.get("delivery")
                if delivery_rec.get("loudness"):
                    delivery_payload["loudness"] = delivery_rec.get("loudness")
                delivery_payload["stems"] = [
                    {**s, "view": _view(name, s["file"], delivery_rec.get("sources", ""))}
                    for s in (delivery_rec.get("stems") or [])
                    if isinstance(s, dict) and s.get("file") and os.path.isfile(os.path.join(folder, s["file"]))
                ]
                delivery_payload["subtitles"] = [
                    {**s, "view": _view(name, s["file"], delivery_rec.get("sources", ""))}
                    for s in (delivery_rec.get("subtitles") or [])
                    if isinstance(s, dict) and s.get("file") and os.path.isfile(os.path.join(folder, s["file"]))
                ]
            status["delivery_video"] = delivery_payload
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
            status["layers_remaining"] = sum(
                state.entry is None and state.status != "disabled" for state in found_layers
            )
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
            prev_trim_in, prev_trim_end, _ = stacks._box_trim(parsed, prev_idx)
            prev_tail_start = max(prev_trim_in, prev_trim_end - carried_c)
            prev_tail_layers = _layers_affect_tail(
                parsed, prev_idx, prev_tail_start, prev_trim_end, carry_audio=carried_audio_flag
            )
            default_tail = _default_tail_digest(prev_base, carried_c, has_layers=prev_tail_layers)
            expected_tail = recorded_tail if recorded_tail is not None else default_tail
            if recorded_tail is not None and current_tail is not None and current_tail == default_tail:
                entry_cf = entry.get("carried_from")
                video_alias_match = bool(
                    entry_cf
                    and prev_base.get("created") != entry_cf
                    and store.matches_lineage(prev_base, entry_cf, channel="video")
                )
                entry_audio_cf = entry.get("audio_carried_from") or entry_cf
                audio_alias_match = (
                    not carried_audio_flag
                    or bool(entry_audio_cf and store.matches_lineage(prev_base, entry_audio_cf, channel="audio"))
                )
                if video_alias_match and audio_alias_match:
                    expected_tail = default_tail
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
                saved_tw = ((entry.get("timeline") or {}).get("settings") or {}).get("trigger_words")
                if isinstance(saved_tw, str) and saved_tw.strip():
                    item["trigger_words"] = saved_tw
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
                item["stack"] = {
                    "file": _view(name, stack["video"]["file"], stack["created"]),
                    "frames": stack["video"]["frames"],
                    "fps": stack["video"]["fps"],
                    "head_handle_frames": max(0, int(stack.get("trim_head_handle") or 0)),
                    "tail_handle_frames": max(0, int(stack.get("trim_tail_handle") or 0)),
                }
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
        from . import takes as takes_mod
        status["active_takes"] = takes_mod.active_takes_map(manifest, parsed)
        return status


def _bridge_item(name, state, folder=None):
    mode = bridges.bridge_mode(state.bridge)
    item = {"box": state.bridge["before"], "mode": mode, "status": state.status}
    if state.bridge.get("bypass") is True:
        item["bypass"] = True
    if mode == "edit":
        item["left"] = int(state.bridge["left"])
        item["right"] = int(state.bridge["right"])
        item["audio_mode"] = state.bridge.get("audio_mode", "keep_original")
    if state.dialogue_warnings:
        item["dialogue_warnings"] = list(state.dialogue_warnings)
    if state.note:
        item["note"] = state.note
    if state.edited_edges:
        item["edited_edges"] = True
    if state.edge_stale:
        item["edge_stale"] = True
    if state.rendered and state.status == "disabled":
        item["rendered"] = True
    entry = state.entry
    if entry and folder:
        stem = entry.get("stem")
        if stem:
            created = entry.get("created", "")
            last_png = stem + "_last.png"
            if os.path.exists(os.path.join(folder, last_png)):
                item["thumb"] = _view(name, last_png, created)
            first_png = stem + "_first.png"
            if os.path.exists(os.path.join(folder, first_png)):
                item["first_thumb"] = _view(name, first_png, created)
    video = (entry or {}).get("video")
    if video:
        item["video"] = {"file": _view(name, video["file"], entry.get("created", "")),
                         "frames": video["frames"], "fps": video["fps"]}
    return item


def slice_videos(images, audios, slots, start, count, label):
    """`images` and `audios` with each slot in `slots` (and its same-numbered soundtrack) cut to frames
    start..start + count at 24 fps."""
    start = max(0, int(start))
    images, audios = dict(images), dict(audios)
    for slot in slots:
        if slot not in images:
            continue
        frames = images[slot]
        if frames.shape[0] < start + count:
            raise ValueError(f"H3 Timeline: {slot} has {frames.shape[0]} frames, but {label} needs frames {start} to "
                             f"{start + count - 1} of it; connect a longer video or remove {slot} from video_slices")
        images[slot] = frames[start:start + count]
        sound = audios.get(slot.replace("video", "video_audio"))
        if sound is not None:
            rate = sound["sample_rate"]
            first, last = timing.sample_at_frame(start, rate), timing.sample_at_frame(start + count, rate)
            audios[slot.replace("video", "video_audio")] = {**sound, "waveform": sound["waveform"][..., first:last]}
    return images, audios


def box_media(parsed, index, context, images, audios, loaded, voices):
    """(images, audios) box `index` of `parsed` receives: the connected ones with its Timeline audio, voices, Studio
    pictures, sliced videos and appearance plates."""
    box_audios = audio_tracks.for_box(parsed, index, context, audios)
    if parsed.voice_clips:
        box_audios.update(voice_clips.load(parsed, index, voices))
    box_images = {**images, **studio_pictures.load(parsed, index, loaded)} if parsed.pictures else images
    if parsed.video_slices:
        box_images, box_audios = slice_videos(box_images, box_audios, parsed.video_slices,
                                              *rules.video_window(parsed, index, context), f"box {index + 1}")
    return shot_preview.plate_images(parsed, index, box_images, context=context), box_audios


def layers_taken(folder, parsed, manifest, but=None):
    """Whether every enabled clip's layer of `parsed` other than `but` has a saved take."""
    for index, box in enumerate(parsed.boxes):
        if rules.clip_disabled(parsed, index):
            continue
        for item in parsed.layers.get(box.id, []):
            layer_id = item["id"]
            if layer_id == but:
                continue
            entry = layers.saved(manifest, layer_id)
            if entry is None or not store.has_segment_latents(folder, entry):
                return False
    return True


def read_request(body):
    """(parsed Timeline, sequence folder, known settings, context frames or None) from a status-style request."""
    parsed = rules.parse(body.get("timeline") or EMPTY_TIMELINE)
    reference_replacements.refmods(parsed)
    refmods.resolve(parsed)
    folder = store.sequence_dir(continuity.sequences_root(), body.get("name") or "")
    known = body.get("settings") or {}
    context = known.get("context_frames")
    return parsed, folder, known, None if context in (None, "") else int(context)


def _layer_entries(manifest):
    return {entry["layer"]: entry for entry in (manifest or {}).get("layers", []) if entry.get("layer")}


def saved_manifest(folder, parsed, persist=False):
    """The sequence's manifest with every saved segment numbered by its box's place in `parsed` (store.align), so a
    box that moved keeps its take. With `persist`, a changed numbering is written back."""
    lock = continuity.sequence_lock(folder) if persist else continuity.sequence_read_lock(folder)
    with lock:
        manifest = store.load_manifest(folder)
        if store.align(manifest, [box.id for box in parsed.boxes]) and persist and os.path.isdir(folder):
            store.write_manifest(folder, manifest)
        return manifest


def box_problem(parsed, index, entry, folder, entries, known, context, is_done, files=None, *,
                stale_cache=None, manifest=None, take_index=None):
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
                                  pin_target_audio=known.get("pin_target_audio"),
                                  trigger_words=known.get("trigger_words"))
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
            parsed, index, folder, entries, is_done, known.get("width"), known.get("height"), layer_entries,
            manifest=layer_manifest, take_index=take_index,
        )
    except ValueError as error:
        reason = str(error).removeprefix("H3 Timeline: ")
        return "memory", reason[:1].upper() + reason[1:] + "."
    if not store.has_segment_latents(files or folder, entry):
        return "files", "Its saved latents are missing."
    if ([[item["box"], item["frame"], item["label"], item.get("tokens", 2), item.get("frames"),
          item.get("new_scene", False), item.get("layer"),
          item.get("speed"), item.get("reverse", False), item.get("trim_in"), item.get("trim_end")] for item in saved]
            != [[item["box"], item["frame"], item["label"], item.get("tokens", 2), item.get("frames"),
                 item.get("new_scene", False), item.get("layer"),
                 item.get("speed"), item.get("reverse", False), item.get("trim_in"), item.get("trim_end")] for item in memories]):
        return "sources", "Its visual memory sources changed."
    if record.get("layout") not in accepted_layouts:
        return "layout", "Its prompt or box settings changed since it was rendered."
    if not rules.segment_matches(entry, accepted_layouts, settings):
        if rules.trigger_words_mismatch_only(record.get("settings") or {}, settings):
            return "settings", "The node's trigger words changed since it was rendered."
        return "settings", "The node's width, height, context, audio or reference size changed since it was rendered."
    if saved != memories:
        source = next(item["index"] for old, item in zip(saved, memories) if old != item)
        return "remembered", f"Box {source}, which it remembers, was rendered again."
    ge_spec = rules.box_generative_extend(parsed, index)
    if ge_spec is not None:
        from . import generative_extend
        ge_fp = generative_extend.spec_fingerprint(ge_spec)
        if ge_fp and record.get("generative_extend_done") != ge_fp:
            direction = ge_spec.get("direction", "tail")
            added = int(ge_spec.get("generated_new_frames") or 0)
            return "generative_extend", f"Generative {direction} extend (+{added}f) is pending."
    if rules.is_loop_closing(parsed, index):
        manifest_view = manifest if manifest is not None else {"segments": list(entries.values())}
        loop_info = _resolve_loop_source(folder, os.path.basename(folder), parsed, manifest_view,
                                         context=eff_context, take_index=take_index)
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


def resolve_continuation_guide(mode, folder, previous, *, box_mode=None, carried_video=None):
    """Decide whether to pin the first generated frame of a continuation to `previous`'s last frame.
    Returns (use_guide: bool, note: str | None)."""
    import torch
    from . import media as segment_media

    if mode is False:
        return False, None
    exit_motion = previous.get("exit_motion") if isinstance(previous, dict) else None
    if mode is True:
        if carried_video is not None and isinstance(carried_video, torch.Tensor):
            est = trajectory_carry.estimate_trailing_trajectory(carried_video, exit_motion=exit_motion)
            if est.is_moving:
                return True, (
                    f"Continuation guide: kinematic velocity handover "
                    f"({est.flow_speed * 16.0:.1f} px/frame)."
                )
        return True, None
    if exit_motion is None:
        exit_motion = segment_media.read_tail_exit_motion(folder, previous)
    est = (
        trajectory_carry.estimate_trailing_trajectory(carried_video, exit_motion=exit_motion)
        if carried_video is not None and isinstance(carried_video, torch.Tensor)
        else None
    )
    if box_mode == "t2va":
        if est is not None and est.is_moving:
            return True, (
                f"Continuation guide: auto-enabled for t2va continuation with kinematic velocity handover "
                f"({est.flow_speed * 16.0:.1f} px/frame)."
            )
        return True, "Continuation guide: auto-enabled for t2va continuation (preserves visual anchor)."
    if exit_motion is not None and float(exit_motion) >= segment_media.EXIT_MOTION_THRESHOLD:
        if est is not None and est.is_moving:
            return False, (
                f"Continuation guide: auto-disabled static frame (previous box exit motion {float(exit_motion):.2f} >= "
                f"{segment_media.EXIT_MOTION_THRESHOLD:.1f}); using zero-VAE kinematic latent handover."
            )
        return False, (f"Continuation guide: auto-disabled (previous box exit motion {float(exit_motion):.2f} >= "
                       f"{segment_media.EXIT_MOTION_THRESHOLD:.1f}).")
    if est is not None and est.is_moving:
        return False, (
            f"Continuation guide: auto-disabled static frame (latent exit flow {est.flow_speed * 16.0:.1f} px/frame); "
            f"using zero-VAE kinematic latent handover."
        )
    if exit_motion is not None:
        return True, (f"Continuation guide: auto-enabled for static exit (previous box exit motion "
                      f"{float(exit_motion):.2f} < {segment_media.EXIT_MOTION_THRESHOLD:.1f}).")
    return True, None


def _read_video_frame_at_24fps(entry_dir, entry, clip_frame, *, origin_frame=0):
    """Extract clip-local 24fps frame `clip_frame` from `entry`'s saved video as `[1, H, W, 3]` float32 in `[0, 1]`."""
    import torch
    from . import media as media_mod

    video = (entry or {}).get("video")
    if not isinstance(video, dict) or not video.get("file"):
        return None
    path = os.path.join(entry_dir, video["file"])
    if not os.path.isfile(path):
        return None
    fps = float(video.get("fps") or timing.FPS)
    local_frame = max(0, int(clip_frame) - int(origin_frame))
    file_idx = media_mod.window_at_fps(local_frame, 1, fps)[0]
    frame_u8 = media_mod.read_frames(path, [file_idx])[file_idx]
    return torch.from_numpy(frame_u8.astype("float32") / 255.0).unsqueeze(0)


def _read_video_frame_srgb(entry_dir, entry, clip_frame, *, origin_frame=0):
    """Extract clip-local 24fps frame `clip_frame` from `entry` as sRGB `[1, H, W, 3]` float32 in `[0, 1]`,
    converting HDR sources through `color.convert`."""
    import av
    import numpy as np
    import torch
    from . import color as color_mod, media as media_mod

    video = (entry or {}).get("video")
    if not isinstance(video, dict) or not video.get("file"):
        return None
    color_space = video.get("color_space") or "sRGB"
    if color_space not in color_mod.HDR_SPACES:
        return _read_video_frame_at_24fps(entry_dir, entry, clip_frame, origin_frame=origin_frame)
    path = os.path.join(entry_dir, video["file"])
    if not os.path.isfile(path):
        return None
    fps = float(video.get("fps") or timing.FPS)
    local_frame = max(0, int(clip_frame) - int(origin_frame))
    file_idx = media_mod.window_at_fps(local_frame, 1, fps)[0]
    chosen = None
    with av.open(path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            chosen = frame
            if number >= file_idx:
                break
    if chosen is None:
        return None
    arr = chosen.reformat(format="rgb48le", src_colorspace="bt2020").to_ndarray()
    rgb = color_mod.convert(torch.from_numpy(arr.astype(np.float32) / 65535.0), color_space, "sRGB")
    return rgb.clamp(0.0, 1.0).unsqueeze(0)


def _resize_to_canvas(image, width, height, *, crop="disabled"):
    """Resize `[1, H, W, 3]` image to `(height, width)` matching MiniMax H3's `nodes_minimax_h3._resize`
    (`lanczos` + `crop='disabled'` for ImageToVideo `first_frame`, or `crop='center'` for AddGuide in `ref2va`)."""
    import comfy.utils
    img = image[:1, ..., :3].float().cpu()
    if img.shape[1] == height and img.shape[2] == width:
        return img
    resized = comfy.utils.common_upscale(img.movedim(-1, 1), int(width), int(height), "lanczos", crop)
    return resized.movedim(1, -1).contiguous()


def _resize_stretch_to_canvas(image, width, height):
    """Stretch `[1, H, W, 3]` image to `(height, width)` with `crop='disabled'`."""
    return _resize_to_canvas(image, width, height, crop="disabled")


def _resolve_loop_source(folder, name, parsed, manifest, *, context=39, take_index=None):
    """Metadata-only (zero PyAV decode) descriptor of the timeline's Loop-to-start source and readiness."""
    first_idx = rules.first_clip_index(parsed)
    last_idx = rules.last_clip_index(parsed)
    if first_idx is None or last_idx is None:
        return None
    first_box = parsed.boxes[first_idx]
    last_box = parsed.boxes[last_idx]
    is_single = (first_idx == last_idx)
    ineligible = rules.loop_ineligible_reason(parsed, last_idx)
    enabled = bool(last_box.loop_to_start) and not ineligible

    source_kind = "missing"
    source_record = None
    preview = None
    ready = False
    reason = ""
    base_dir = base_entry = None
    trim_in = 0
    freeze = None
    patches_at_start = []
    has_layers = False
    guide_file = None
    slot = ""

    # Priority 1 (multi-clip only): active rendered/imported/pinned/frozen Clip 1 visible Frame 0.
    if not is_single:
        resolved = stacks._resolve_base_entry(folder, parsed, manifest, first_idx, take_index=take_index)
        if resolved is not None:
            cand_dir, cand_entry = resolved
            vid = cand_entry.get("video") if isinstance(cand_entry, dict) else None
            if isinstance(vid, dict) and vid.get("file") and os.path.isfile(os.path.join(cand_dir, vid["file"])):
                base_dir, base_entry = cand_dir, cand_entry
                trim_in, trim_end, _ = stacks._box_trim(parsed, first_idx)
                freeze = stacks._box_freeze(parsed, first_idx)
                is_retimed = stacks._is_retimed(parsed, first_idx)
                is_reversed = stacks._box_reverse(parsed, first_idx)
                start_src_frame = max(trim_in, trim_end - 1) if is_reversed else trim_in
                active_patches = stacks._active_patches(
                    folder, parsed, manifest, first_idx, base_entry, take_index=take_index
                )
                patches_at_start = [
                    (p, p_dir, p_entry)
                    for (p, p_dir, p_entry) in active_patches
                    if p.get("kind") != "audio_patch" and p["in_frame"] <= start_src_frame < p["out_frame"]
                ]
                has_layers = bool(first_box.id in parsed.layers and parsed.layers[first_box.id])
                layer_info = None
                if has_layers:
                    sw = parsed.switches.get(first_box.id)
                    layer_entries = {
                        item.get("layer"): item.get("created")
                        for item in manifest.get("layers", [])
                        if item.get("box") == first_box.id
                    }
                    layer_info = {"switch": sw, "created": layer_entries}
                source_kind = "segment"
                ready = True
                source_record = {
                    "kind": "segment",
                    "box": first_box.id,
                    "created": base_entry.get("created"),
                    "stem": base_entry.get("stem"),
                    "trim_in": int(trim_in),
                    "freeze_frame": freeze.get("source_frame") if isinstance(freeze, dict) else None,
                    "patches": [
                        {"id": p.get("id"), "created": (pe or {}).get("created"), "in": p["in_frame"], "out": p["out_frame"]}
                        for p, _pd, pe in patches_at_start
                    ],
                    "layers": layer_info,
                }
                if is_retimed:
                    source_record["trim_end"] = int(trim_end)
                    source_record["speed"] = stacks._box_speed(parsed, first_idx)
                    source_record["reverse"] = is_reversed
                    source_record["visible"] = int(rules.visible_frames(parsed, first_idx))
                if trim_in == 0 and freeze is None and not is_retimed and not patches_at_start and not has_layers and base_dir == folder:
                    first_png = base_entry["stem"] + "_first.png"
                    first_guide = base_entry["stem"] + "_first_guide.png"
                    if os.path.isfile(os.path.join(folder, first_png)):
                        preview = _view(name, first_png, base_entry.get("created", ""))
                    elif os.path.isfile(os.path.join(folder, first_guide)):
                        preview = _view(name, first_guide, base_entry.get("created", ""))

    # Priority 2: Clip 1 accepted `first` preview guide.
    if source_kind == "missing":
        eff_ctx = int(context) if context is not None else 39
        try:
            first_previews = rules.resolved_previews(parsed, first_idx, eff_ctx)
        except ValueError:
            first_previews = []
        for item in first_previews:
            if item.get("frame") == 0 and item.get("guide"):
                guide_file = item["guide"]
                source_kind = "guide"
                ready = True
                clean_file = {
                    "filename": guide_file["filename"],
                    "subfolder": guide_file.get("subfolder", ""),
                    "type": guide_file.get("type", "output"),
                }
                source_record = {"kind": "guide", "box": first_box.id, "file": clean_file}
                preview = dict(clean_file)
                break

    # Priority 3: Clip 1 active `first` image slot (not disabled, not RefMod).
    if source_kind == "missing" and first_box.first and first_box.first not in parsed.disabled_refs:
        cand_slot = first_box.first
        active_refmods = {r["slot"] for r in parsed.refmods if r.get("strength", 1) > 0}
        if cand_slot not in active_refmods:
            slot = cand_slot
            source_kind = "slot"
            ready = True
            origin = reference_replacements.origin(slot, reference_replacements.effective(parsed))
            slot_file = origin.get("file") or next(
                (p["file"] for p in parsed.pictures if p["slot"] == origin.get("source")), None
            )
            source_record = {"kind": "slot", "box": first_box.id, "slot": slot}
            if isinstance(slot_file, dict) and slot_file.get("filename"):
                clean_file = {
                    "filename": slot_file["filename"],
                    "subfolder": slot_file.get("subfolder", ""),
                    "type": slot_file.get("type", "input"),
                }
                source_record["file"] = clean_file
                preview = dict(clean_file)

    if source_kind == "missing":
        ready = False
        if is_single:
            reason = f"Add a First frame (image slot or accepted First guide) on Box {first_idx + 1} to loop a 1-clip timeline."
        else:
            reason = f"Render Box {first_idx + 1} first or set Box {first_idx + 1}'s First frame so the loop has a target frame."

    if is_single and rules.played_frames(parsed, last_idx) < 2:
        ready = False
        reason = f"Box {last_idx + 1} needs at least 2 frames to loop to start."

    if last_box.loop_to_start and ineligible:
        ready = False
        reason = ineligible

    return {
        "enabled": enabled,
        "box_index": last_idx,
        "box_id": last_box.id,
        "source_box_index": first_idx,
        "source_box_id": first_box.id,
        "source_kind": source_kind,
        "ready": ready,
        "reason": reason,
        "preview": preview,
        "source_record": source_record,
        "base_dir": base_dir,
        "base_entry": base_entry,
        "trim_in": trim_in,
        "freeze": freeze,
        "patches_at_start": patches_at_start,
        "has_layers": has_layers,
        "guide_file": guide_file,
        "slot": slot,
    }


def _load_loop_target_image(folder, parsed, manifest, loop_info, images, loaded, width, height, vae=None, *, context=39):
    """Load the `[1, H, W, 3]` float32 RGB image tensor for the looped last clip's closing guide.

    Pre-resizes unrendered Clip 1 `first` images (`guide` / `slot`) using the same `lanczos` + crop mode
    that MiniMax H3 applies to Clip 1's Frame 0 (`crop='center'` when Clip 1 runs in `ref2va`, else
    `crop='disabled'` for `flf2va`/`t2va`) so Frame 0 and Frame `end` have identical framing.
    """
    kind = loop_info["source_kind"]
    first_idx = loop_info["source_box_index"]
    if kind == "segment":
        base_dir = loop_info["base_dir"]
        base_entry = loop_info["base_entry"]
        trim_in = int(loop_info["trim_in"] or 0)
        freeze = loop_info["freeze"]
        patches_at_start = loop_info["patches_at_start"]
        has_layers = bool(loop_info["has_layers"])
        is_retimed = stacks._is_retimed(parsed, first_idx)
        img = None
        if trim_in == 0 and freeze is None and not patches_at_start and not has_layers and not is_retimed:
            ctx = int(base_entry.get("context_frames") or 0)
            if ctx == 0:
                img = store.load_first_guide_frame(base_dir, base_entry)
            if img is None:
                mem = store.load_memory_frames(base_dir, base_entry, [ctx])
                if mem is not None and mem.shape[0] > 0:
                    img = mem[:1]
            if img is None:
                img = store.load_first_frame(base_dir, base_entry)
            if img is None:
                img = _read_video_frame_srgb(base_dir, base_entry, 0)
        elif freeze is not None and not patches_at_start and not has_layers:
            source_frame = int(freeze.get("source_frame") or 0)
            img = _read_video_frame_srgb(base_dir, base_entry, source_frame)
        elif trim_in > 0 and not patches_at_start and not has_layers and not is_retimed:
            ctx = int(base_entry.get("context_frames") or 0)
            mem = store.load_memory_frames(base_dir, base_entry, [ctx + trim_in])
            if mem is not None and mem.shape[0] > 0:
                img = mem[:1]
            if img is None:
                img = _read_video_frame_srgb(base_dir, base_entry, trim_in)
        else:
            stack_entry = stacks.ensure_clip_stack(folder, parsed, manifest, first_idx, crf=FULL_VIDEO_CRF)
            if stack_entry is not None:
                img = _read_video_frame_srgb(folder, stack_entry, stacks.head_handle_frames(stack_entry))
            if img is None:
                if stacks._box_reverse(parsed, first_idx) and freeze is None:
                    _, trim_end, _ = stacks._box_trim(parsed, first_idx)
                    fallback_frame = max(trim_in, trim_end - 1)
                else:
                    fallback_frame = trim_in
                img = _read_video_frame_srgb(base_dir, base_entry, fallback_frame)
        if img is None:
            raise ValueError(f"H3 Timeline: could not read box {first_idx + 1}'s opening frame for Loop to start")
        return img[:1, ..., :3].float().cpu()
    if kind in ("guide", "slot"):
        first_mode = rules.box_slots(parsed, first_idx, context).mode
        crop_mode = "center" if first_mode == "ref2va" else "disabled"
        if kind == "guide":
            img = shot_preview.load_image(loop_info["guide_file"])
            return _resize_to_canvas(img, width, height, crop=crop_mode)
        slot = loop_info["slot"]
        img = images.get(slot)
        if img is None:
            loaded_slots = studio_pictures.load_slots(parsed, [slot], loaded, label=f"box {first_idx + 1} loop target")
            img = loaded_slots.get(slot)
        if img is None:
            raise ValueError(f"H3 Timeline: loop target uses {slot} from box {first_idx + 1}, but {slot} is not connected")
        return _resize_to_canvas(img, width, height, crop=crop_mode)
    raise ValueError(f"H3 Timeline: {loop_info.get('reason') or 'Loop target frame is missing.'}")


def _slice_audio_ticks(audio_latent, start_l, frames):
    """Slice exact 40Hz audio latent ticks for `[start_l, start_l + frames)` without requiring video VAE."""
    ticks = timing.ticks_for_frames(frames)
    if audio_latent.shape[-1] < ticks:
        raise ValueError(
            f"H3 Timeline: the saved run has {audio_latent.shape[-1]} audio ticks, fewer than the {ticks} needed"
        )
    tick = max(0, min(round(start_l * timing.AUDIO_TICKS_PER_SECOND / timing.FPS), audio_latent.shape[-1] - ticks))
    return audio_latent[:1, ..., tick:tick + ticks]


def _layers_affect_tail(parsed, index, tail_start_clip, trim_end, *, carry_audio=True):
    """True when clip `index` has video layers whose visual crossfade or sound affects `[tail_start_clip, trim_end)`."""
    clip_id = parsed.boxes[index].id
    if not (clip_id in parsed.layers and parsed.layers[clip_id]):
        return False
    switch = parsed.switches.get(clip_id)
    if not isinstance(switch, dict):
        return False
    if layers.closing(parsed, index) != clip_id:
        return True
    fade = int(switch.get("fade") or 0)
    after = (fade + 1) // 2
    for cut in switch.get("cuts") or ():
        if int(cut["at"]) + after > tail_start_clip:
            return True
    if carry_audio and switch.get("sound", "screen") not in (clip_id, "screen"):
        return True
    return False


def _audio_entry_start_l(audio_entry: dict | None, clip_start_frame: int) -> int | None:
    """Map clip-local `clip_start_frame` to latent frame index inside `audio_entry`, or None if out of range."""
    if not isinstance(audio_entry, dict):
        return None
    audio_ctx = int(audio_entry.get("context_frames") or 0)
    audio_origin = 0 if audio_entry.get("latent_is_full_clip") else stacks._patch_origin_frame(audio_entry)
    if audio_origin > 0 and clip_start_frame < audio_origin:
        return None
    start_l = audio_ctx + (clip_start_frame - audio_origin)
    return start_l if start_l >= 0 else None


def _slice_audio_from_entry(audio_dir, audio_entry, clip_start_frame: int, frames: int):
    """Slice exact 40Hz audio ticks for clip-local `[clip_start_frame, clip_start_frame + frames)` from `audio_entry`,
    or return `None` when `audio_entry` lacks `.safetensors` latents or does not cover the requested window."""
    if audio_entry is None or not store.has_segment_latents(audio_dir, audio_entry):
        return None
    audio_start_l = _audio_entry_start_l(audio_entry, clip_start_frame)
    if audio_start_l is None:
        return None
    _, audio_lat = store.load_segment_latents(audio_dir, audio_entry)
    needed_ticks = timing.ticks_for_frames(frames)
    needed_end_ticks = timing.ticks_for_frames(audio_start_l + frames)
    if audio_lat.shape[-1] < needed_ticks or audio_lat.shape[-1] < needed_end_ticks:
        return None
    return _slice_audio_ticks(audio_lat, audio_start_l, frames)


def _fit_audio_latent_ticks(audio_latent, expected_ticks: int):
    """Pad or trim a `(B, C, 2, T)` audio latent along the tick axis to `expected_ticks`."""
    import torch
    cur = int(audio_latent.shape[-1])
    if cur < expected_ticks:
        return torch.nn.functional.pad(audio_latent, (0, expected_ticks - cur))
    if cur > expected_ticks:
        return audio_latent[..., :expected_ticks]
    return audio_latent


def _resolve_patch_audio_window(
    audio_dir,
    audio_entry,
    clip_start_frame: int,
    frames: int,
    *,
    expected_ticks: int,
    audio_vae,
    ref_tensor,
    patch_id: str,
):
    """Resolve `(1, C, S, expected_ticks)` audio latents for clip-local `[clip_start_frame, clip_start_frame + frames)`
    from `audio_entry`. Preserves zero-VAE-reencode slicing whenever saved `.safetensors` latents exist (including
    partial head/tail coverage, non-zero `audio_origin`, and differing `context_frames`), falling back to `audio_vae`
    encoding for imported or latent-less takes."""
    import torch

    ref_c = int(ref_tensor.shape[1])
    ref_s = int(ref_tensor.shape[2])
    clip_start = int(clip_start_frame)
    clip_end = clip_start + int(frames)

    audio_ctx = int((audio_entry or {}).get("context_frames") or 0)
    audio_origin = 0 if (audio_entry or {}).get("latent_is_full_clip") else stacks._patch_origin_frame(audio_entry or {})
    entry_min_clip = audio_origin if audio_origin > 0 else -audio_ctx
    avail_start = max(clip_start, entry_min_clip)

    if audio_entry is not None and store.has_segment_latents(audio_dir, audio_entry):
        _, audio_lat = store.load_segment_latents(audio_dir, audio_entry)
        out_c = int(audio_lat.shape[1])
        out_s = int(audio_lat.shape[2])
        total_src_ticks = int(audio_lat.shape[-1])
        if avail_start >= clip_end or total_src_ticks <= 0:
            return torch.zeros((1, out_c, out_s, expected_ticks), dtype=ref_tensor.dtype, device=ref_tensor.device)
        cover_frames = clip_end - avail_start
        pad_ticks = (
            max(0, round((avail_start - clip_start) * timing.AUDIO_TICKS_PER_SECOND / timing.FPS))
            if avail_start > clip_start
            else 0
        )
        src_start_l = audio_ctx + (avail_start - audio_origin)
        src_t0 = max(0, round(src_start_l * timing.AUDIO_TICKS_PER_SECOND / timing.FPS))
        want_ticks = timing.ticks_for_frames(cover_frames)
        src_t1 = min(total_src_ticks, src_t0 + want_ticks)
        copy_ticks = min(max(0, src_t1 - src_t0), max(0, expected_ticks - pad_ticks))
        if pad_ticks == 0 and copy_ticks == expected_ticks:
            return audio_lat[:1, ..., src_t0:src_t0 + expected_ticks].to(
                device=ref_tensor.device, dtype=ref_tensor.dtype
            )
        out = torch.zeros(
            (1, out_c, out_s, expected_ticks),
            dtype=ref_tensor.dtype,
            device=ref_tensor.device,
        )
        if copy_ticks > 0:
            out[..., pad_ticks:pad_ticks + copy_ticks] = audio_lat[:1, ..., src_t0:src_t0 + copy_ticks].to(
                device=ref_tensor.device, dtype=ref_tensor.dtype
            )
        return out

    if avail_start >= clip_end:
        return torch.zeros((1, ref_c, ref_s, expected_ticks), dtype=ref_tensor.dtype, device=ref_tensor.device)

    cover_frames = clip_end - avail_start
    pad_ticks = (
        max(0, round((avail_start - clip_start) * timing.AUDIO_TICKS_PER_SECOND / timing.FPS))
        if avail_start > clip_start
        else 0
    )

    audio_sr = (audio_entry or {}).get("audio_sample_rate")
    wave = store.load_waveform(audio_dir, audio_entry) if (audio_entry is not None and audio_sr) else None
    if wave is None or not audio_sr:
        return torch.zeros((1, ref_c, ref_s, expected_ticks), dtype=ref_tensor.dtype, device=ref_tensor.device)

    if audio_vae is None:
        raise ValueError(
            f"H3 Timeline: connect audio_vae to render patch {patch_id!r} with imported or latent-less audio_source_take"
        )
    src_sr = int(audio_sr)
    audio_start_l = audio_ctx + (avail_start - audio_origin)
    w = wave.float().cpu()
    if w.ndim == 1:
        w = w.unsqueeze(0)
    s0 = timing.sample_at_frame(audio_start_l, src_sr)
    s1 = timing.sample_at_frame(audio_start_l + cover_frames, src_sr)
    w = w[:, s0:s1]
    want_src = max(0, s1 - s0)
    if w.shape[1] < want_src:
        w = torch.nn.functional.pad(w, (0, want_src - w.shape[1]))
    vae_sr = int(getattr(audio_vae, "audio_sample_rate", 32000))
    if src_sr != vae_sr and w.shape[0] > 0 and w.shape[1] > 0:
        import comfy.audio
        w = comfy.audio.resample(w, src_sr, vae_sr)
    w = w[:2] if w.shape[0] >= 2 else w.repeat(2, 1)
    want_samples = timing.sample_at_frame(cover_frames, vae_sr)
    if w.shape[1] < want_samples:
        w = torch.nn.functional.pad(w, (0, want_samples - w.shape[1]))
    elif w.shape[1] > want_samples:
        w = w[:, :want_samples]
    encoded = audio_vae.encode(w.unsqueeze(0).movedim(1, -1))[:1]
    cover_ticks = timing.ticks_for_frames(cover_frames)
    encoded = _fit_audio_latent_ticks(encoded, cover_ticks)
    if pad_ticks == 0:
        return _fit_audio_latent_ticks(encoded, expected_ticks).to(device=ref_tensor.device, dtype=ref_tensor.dtype)
    out = torch.zeros(
        (1, encoded.shape[1], encoded.shape[2], expected_ticks),
        dtype=ref_tensor.dtype,
        device=ref_tensor.device,
    )
    end_tick = min(expected_ticks, pad_ticks + int(encoded.shape[-1]))
    if end_tick > pad_ticks:
        out[..., pad_ticks:end_tick] = encoded[..., :end_tick - pad_ticks].to(
            device=ref_tensor.device, dtype=ref_tensor.dtype
        )
    return out


def _default_tail_digest(base_entry, context, *, has_layers=False):
    """Digest representing an unedited clip's closing `context` frames at its full played end."""
    if not isinstance(base_entry, dict):
        return None
    return rules._digest({
        "base": base_entry.get("created"),
        "end": store.played_frames(base_entry),
        "context": int(context),
        "freeze": None,
        "layers": bool(has_layers),
        "patches": [],
    })


def _tail_carry_digest(folder, parsed, prev_index, prev_entry, manifest, context, *, carried_audio=True, take_index=None):
    """Fingerprint of clip `prev_index`'s effective closing `context` frames (trim_out, freeze, layers, active patches)."""
    has_pinned = (
        stacks._box_source_take(parsed, prev_index) is not None
        or stacks._box_freeze(parsed, prev_index) is not None
    )
    base_pair = (
        stacks._resolve_base_entry(folder, parsed, manifest, prev_index, take_index=take_index)
        if (has_pinned or prev_entry is None)
        else (folder, prev_entry)
    )
    if base_pair is None:
        return None
    _, base_entry = base_pair
    trim_in, trim_end, _ = stacks._box_trim(parsed, prev_index)
    freeze = stacks._box_freeze(parsed, prev_index)
    is_retimed = stacks._is_retimed(parsed, prev_index)
    tail_start = trim_in if is_retimed else max(trim_in, trim_end - int(context))
    active = stacks._active_patches(folder, parsed, manifest, prev_index, base_entry, take_index=take_index)
    tail_patches = []
    for p, _pdir, p_entry in active:
        if p["out_frame"] <= tail_start or p["in_frame"] >= trim_end:
            continue
        if p.get("kind") == "audio_patch" and not carried_audio:
            continue
        tail_patches.append(
            stacks.patch_digest_record(
                p,
                p_entry,
                bound_keys=("in", "out"),
                include_source_take=False,
            )
        )
    has_layers = _layers_affect_tail(
        parsed, prev_index, tail_start, trim_end, carry_audio=carried_audio
    )
    payload = {
        "base": base_entry.get("created"),
        "end": int(trim_end),
        "context": int(context),
        "freeze": freeze,
        "layers": has_layers,
        "patches": tail_patches,
    }
    if is_retimed:
        payload["trim_in"] = int(trim_in)
        payload["speed"] = stacks._box_speed(parsed, prev_index)
        payload["reverse"] = stacks._box_reverse(parsed, prev_index)
        payload["visible"] = int(rules.visible_frames(parsed, prev_index))
        if carried_audio:
            payload["audio_pitch_preserve"] = stacks._box_audio_pitch_preserve(parsed, prev_index)
    if carried_audio:
        audio_source_take = stacks._box_audio_source_take(parsed, prev_index)
        if audio_source_take is not None:
            payload["audio_source_take"] = audio_source_take
    return rules._digest(payload)


def _resolve_tail_carry(folder, parsed, previous_index, previous_entry, context, carry_audio, vae, audio_vae, *, width=None, height=None):
    """Resolve `(video_latent, audio_latent, guide_image)` for continuing from clip `previous_index`'s
    effective visible tail (`trim_out`, active tail patches, layers, or freeze hold).

    Preserves exact zero-VAE-reencode slicing whenever the closing `context` frames align on the 17-frame grid
    inside the base segment or a single unfaded AI tail patch, falling back to `latents.window(..., vae=vae)` or
    `stacks.ensure_clip_stack` + VAE encoding only when off-grid or composited.
    """
    from fractions import Fraction
    import av
    import numpy as np
    import torch
    from . import color as color_mod, media as media_mod

    manifest = store.load_manifest(folder)
    has_pinned = (
        stacks._box_source_take(parsed, previous_index) is not None
        or stacks._box_freeze(parsed, previous_index) is not None
    )
    if not has_pinned and previous_entry is not None and store.has_segment_media(folder, previous_entry):
        base_dir, base_entry = folder, previous_entry
    else:
        resolved = stacks._resolve_base_entry(folder, parsed, manifest, previous_index)
        if resolved is None:
            raise ValueError(f"H3 Timeline: box {previous_index + 1} has no rendered take to continue from")
        base_dir, base_entry = resolved

    context = int(context)
    trim_in, trim_end, _base_frames = stacks._box_trim(parsed, previous_index)
    is_retimed = stacks._is_retimed(parsed, previous_index)
    freeze = stacks._box_freeze(parsed, previous_index)
    base_played = store.played_frames(base_entry)
    if freeze is None and base_played > 0 and trim_end > base_played:
        trim_end = base_played
    visible = rules.visible_frames(parsed, previous_index) if is_retimed else max(0, trim_end - trim_in)
    active_patches = stacks._active_patches(folder, parsed, manifest, previous_index, base_entry)

    if (trim_in > 0 or is_retimed) and visible < context:
        raise ValueError(
            f"H3 Timeline: box {previous_index + 1} has only {visible} visible frames after trimming/retiming, "
            f"fewer than the {context} carried"
        )
    if freeze is not None and visible < context:
        raise ValueError(
            f"H3 Timeline: freeze clip {previous_index + 1} plays {visible} frames, fewer than the {context} carried"
        )

    tail_start_clip = max(trim_in, trim_end - context)
    has_layers = _layers_affect_tail(
        parsed, previous_index, tail_start_clip, trim_end, carry_audio=carry_audio
    )
    tail_patches = [
        (p, p_dir, p_entry)
        for (p, p_dir, p_entry) in active_patches
        if p["out_frame"] > tail_start_clip and p["in_frame"] < trim_end
    ]

    audio_pair = stacks._resolve_audio_base_entry(
        folder, parsed, manifest, previous_index, base_pair=(base_dir, base_entry)
    )
    audio_dir, audio_entry = audio_pair if audio_pair is not None else (base_dir, base_entry)
    has_audio_override = audio_entry is not base_entry or audio_dir != base_dir

    base_has_latents = store.has_segment_latents(base_dir, base_entry)
    base_ctx = int(base_entry.get("context_frames") or 0)
    effective_end_l = base_ctx + trim_end
    start_l = effective_end_l - context
    tail_window_start_clip = trim_end - context

    # Fast path 1 & 2: unedited or unpatched trimmed tail directly from base segment latents.
    if freeze is None and not is_retimed and not has_layers and not tail_patches and base_has_latents:
        base_v, base_a = store.load_segment_latents(base_dir, base_entry)
        total_l = timing.frames_for_tokens(base_v.shape[2])
        if start_l < 0:
            raise ValueError(
                f"H3 Timeline: box {previous_index + 1} has only {effective_end_l} frames up to trim_out, "
                f"fewer than the {context} carried"
            )
        if not has_audio_override:
            if effective_end_l == total_l and trim_end == store.played_frames(base_entry):
                return base_v, base_a, store.load_continuation_frame(base_dir, base_entry)
            tail_v, tail_a = latents.window(base_v, base_a, start_l, context, vae=vae)
            guide = _read_video_frame_at_24fps(base_dir, base_entry, trim_end - 1)
            if guide is None and vae is not None:
                decoded = vae.decode(tail_v)
                guide = decoded.reshape(-1, *decoded.shape[-3:])[-1:, ..., :3].float().cpu()
            return tail_v, tail_a, guide
        override_a = (
            _slice_audio_from_entry(audio_dir, audio_entry, tail_window_start_clip, context)
            if carry_audio
            else torch.zeros((1, 32, 2, timing.ticks_for_frames(context)), dtype=base_v.dtype, device=base_v.device)
        )
        if override_a is not None:
            if effective_end_l == total_l and trim_end == store.played_frames(base_entry):
                tail_v, _ = latents.window(base_v, base_a, start_l, context, vae=vae)
                return tail_v, override_a, store.load_continuation_frame(base_dir, base_entry)
            tail_v, _ = latents.window(base_v, base_a, start_l, context, vae=vae)
            guide = _read_video_frame_at_24fps(base_dir, base_entry, trim_end - 1)
            if guide is None and vae is not None:
                decoded = vae.decode(tail_v)
                guide = decoded.reshape(-1, *decoded.shape[-3:])[-1:, ..., :3].float().cpu()
            return tail_v, override_a, guide

    # Fast path 3: single unfaded active AI patch covering the entire closing `context` frames.
    if freeze is None and not is_retimed and not has_layers and len(tail_patches) == 1 and start_l >= 0:
        p, p_dir, p_entry = tail_patches[0]
        if (
            stacks.patch_raw_latent_eligible(p, tail_start_clip, trim_end)
            and p_entry is not None
            and store.has_segment_latents(p_dir, p_entry)
        ):
            patch_v, patch_a = store.load_segment_latents(p_dir, p_entry)
            is_full = bool(
                p_entry.get("latent_is_full_clip")
                or (p_entry.get("patch_window") or {}).get("is_full_clip", True)
            )
            out_start_l = 0 if is_full else int((p_entry.get("patch_window") or {}).get("output_start_l") or 0)
            patch_start_l = start_l - out_start_l
            patch_total = timing.frames_for_tokens(patch_v.shape[2])
            if 0 <= patch_start_l and patch_start_l + context <= patch_total:
                tail_v, patch_tail_a = latents.window(patch_v, patch_a, patch_start_l, context, vae=vae)
                audio_mode = stacks.normalize_audio_mode(p.get("audio_mode"))
                if audio_mode == "keep_original":
                    if not carry_audio:
                        tail_a = torch.zeros(
                            (1, 32, 2, timing.ticks_for_frames(context)), dtype=tail_v.dtype, device=tail_v.device
                        )
                    else:
                        tail_a = _slice_audio_from_entry(audio_dir, audio_entry, tail_window_start_clip, context)
                else:
                    tail_a = patch_tail_a
                if tail_a is not None:
                    origin = stacks._patch_origin_frame(p_entry)
                    guide = _read_video_frame_at_24fps(p_dir, p_entry, trim_end - 1, origin_frame=origin)
                    if guide is None and vae is not None:
                        decoded = vae.decode(tail_v)
                        guide = decoded.reshape(-1, *decoded.shape[-3:])[-1:, ..., :3].float().cpu()
                    return tail_v, tail_a, guide

    # Fast path 3b: unedited imported clip -> encode ONLY the closing `context` frames directly (no stack@ build).
    if freeze is None and not is_retimed and not has_layers and not tail_patches and not base_has_latents and store.has_segment_media(base_dir, base_entry):
        override_a = (
            _slice_audio_from_entry(audio_dir, audio_entry, tail_window_start_clip, context)
            if (has_audio_override and carry_audio)
            else None
        )
        if not has_audio_override or not carry_audio or override_a is not None:
            if vae is None:
                raise ValueError(f"H3 Timeline: connect vae to continue from imported clip {previous_index + 1}")
            if trim_end < context:
                raise ValueError(
                    f"H3 Timeline: box {previous_index + 1} has only {trim_end} frames up to trim_out, "
                    f"fewer than the {context} carried"
                )
            vid_meta = base_entry.get("video") or {}
            target_w = int(width or base_entry.get("latent_width") or vid_meta.get("width") or 0)
            target_h = int(height or base_entry.get("latent_height") or vid_meta.get("height") or 0)
            tail_v, tail_a, _, frames_t = imported_videos.encode_clip_window(
                base_dir, base_entry, trim_end - context, context, target_w, target_h, vae, audio_vae,
                carry_audio=(carry_audio and not has_audio_override), return_frames=True,
            )
            if override_a is not None:
                tail_a = override_a
            return tail_v, tail_a, frames_t[-1:].clone()

    # General path 4: composited tail from `stack@<clip_id>.mp4` encoded via optional `vae` / `audio_vae`.
    if vae is None:
        raise ValueError(f"H3 Timeline: connect vae to continue from composited clip {previous_index + 1}")
    stack_entry = stacks.ensure_clip_stack(folder, parsed, manifest, previous_index, crf=FULL_VIDEO_CRF)
    if stack_entry is None or not stack_entry.get("video"):
        raise ValueError(f"H3 Timeline: clip {previous_index + 1} has no composited video to continue from")
    video_path = os.path.join(folder, stack_entry["video"]["file"])
    _, _, _, _, src_rate, src_space = media_mod._signature(video_path)
    src_count = media_mod._source_frames(video_path, 0, None)
    picks, _ = media_mod._picks(0, src_count, src_rate, Fraction(timing.FPS), Fraction(0))
    if not picks:
        raise ValueError(f"H3 Timeline: {os.path.basename(video_path)} has no frames to continue from")
    head_h = stacks.head_handle_frames(stack_entry)
    vis_len = max(1, visible)
    picks = picks[head_h:] if head_h < len(picks) else picks[-1:]
    picks = (picks + picks[-1:] * vis_len)[:vis_len]
    if len(picks) < context:
        raise ValueError(
            f"H3 Timeline: clip {previous_index + 1} plays only {len(picks)} visible frames, "
            f"fewer than the {context} carried"
        )
    tail_picks = picks[-context:]
    target_w = int(width or base_entry.get("latent_width") or stack_entry["video"]["width"])
    target_h = int(height or base_entry.get("latent_height") or stack_entry["video"]["height"])
    decoded = []
    pos, last_rgb = 0, None
    with av.open(video_path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            if pos >= len(tail_picks):
                break
            if number < tail_picks[pos]:
                continue
            last_rgb = media_mod._frame_to_rgb(frame, src_space, "sRGB", target_w, target_h, color_mod)
            while pos < len(tail_picks) and tail_picks[pos] == number:
                decoded.append(last_rgb)
                pos += 1
    while pos < len(tail_picks) and last_rgb is not None:
        decoded.append(last_rgb)
        pos += 1
    frames_t = torch.from_numpy(np.stack(decoded, axis=0)).float()
    tail_v = vae.encode(frames_t)
    if tail_v.ndim == 4:
        tail_v = tail_v.unsqueeze(0)
    tail_v = tail_v[:1]
    expected_tokens = timing.tokens_for_frames(context)
    if tail_v.ndim != 5 or tail_v.shape[1] != 24 or tail_v.shape[2] != expected_tokens:
        raise ValueError(
            f"H3 Timeline: VAE encoded composited tail as {tuple(tail_v.shape)}, "
            f"expected (1, 24, {expected_tokens}, H/16, W/16)"
        )
    guide = frames_t[-1:].clone()

    expected_ticks = timing.ticks_for_frames(context)
    audio_changed = (
        freeze is not None
        or is_retimed
        or has_layers
        or any(
            stacks.normalize_audio_mode(p.get("audio_mode")) != "keep_original"
            for p, _, _ in tail_patches
        )
    )
    if not carry_audio:
        tail_a = torch.zeros((1, 32, 2, expected_ticks), dtype=tail_v.dtype, device=tail_v.device)
    else:
        native_tail_a = (
            _slice_audio_from_entry(audio_dir, audio_entry, tail_window_start_clip, context)
            if not audio_changed
            else None
        )
        if native_tail_a is not None:
            tail_a = native_tail_a
        else:
            stack_sr = stack_entry.get("audio_sample_rate")
            stack_wave = store.load_waveform(folder, stack_entry) if stack_sr else None
            if stack_wave is not None and stack_sr:
                if audio_vae is None:
                    raise ValueError(
                        f"H3 Timeline: connect audio_vae to carry composited tail audio from clip {previous_index + 1}"
                    )
                from . import chunked_encode

                wave = stack_wave.float().cpu()
                s_ctx = int(stack_entry.get("context_frames") or 0)
                s_head = stacks.head_handle_frames(stack_entry)
                s_tail = stacks.tail_handle_frames(stack_entry)
                if not stack_entry.get("stack"):
                    p0 = timing.sample_at_frame(s_ctx + trim_in, int(stack_sr))
                    want_vis = timing.sample_at_frame(vis_len, int(stack_sr))
                    wave = wave[:, p0:p0 + want_vis]
                elif s_ctx > 0 or s_head > 0 or s_tail > 0:
                    p0 = timing.sample_at_frame(s_ctx + s_head, int(stack_sr))
                    want_vis = timing.sample_at_frame(vis_len, int(stack_sr))
                    wave = wave[:, p0:p0 + want_vis]
                want_src = math.ceil(expected_ticks * int(stack_sr) / timing.AUDIO_TICKS_PER_SECOND)
                if wave.shape[1] >= want_src:
                    wave = wave[:, -want_src:]
                tail_a = chunked_encode.encode_audio_chunked(
                    audio_vae, wave, int(stack_sr), context, align="end"
                )
            else:
                tail_a = torch.zeros((1, 32, 2, expected_ticks), dtype=tail_v.dtype, device=tail_v.device)
    return tail_v, tail_a, guide


def _resolve_bridge_edge(
    folder,
    parsed,
    manifest,
    index,
    edge_frames,
    side,
    width,
    height,
    carry_audio,
    vae,
    audio_vae,
):
    """Extract `(edge_video, edge_audio, used_edited_edge)` for one side (`"before"` or `"after"`) of an insertion
    bridge.

    Fast-paths exact on-grid `.safetensors` slicing from the intact base take or a single active unfaded AI patch
    (zero VAE re-encode), and decodes + VAE-encodes from `stack@<clip_id>.mp4` via `stacks.ensure_clip_stack` when
    off-grid, faded-patched, frozen, or layered.
    """
    from fractions import Fraction
    import av
    import numpy as np
    import torch
    from . import color as color_mod, media as media_mod

    if side not in ("before", "after"):
        raise ValueError(f"H3 Timeline: bridge edge side must be 'before' or 'after', got {side!r}")
    resolved = stacks._resolve_base_entry(folder, parsed, manifest, index)
    if resolved is None:
        raise ValueError(f"H3 Timeline: box {index + 1} has no rendered take for bridge")
    base_dir, base_entry = resolved

    edge_frames = int(edge_frames)
    trim_in, trim_end, _base_frames = stacks._box_trim(parsed, index)
    is_retimed = stacks._is_retimed(parsed, index)
    visible = rules.visible_frames(parsed, index) if is_retimed else max(0, trim_end - trim_in)
    if visible < edge_frames:
        raise ValueError(
            f"H3 Timeline: box {index + 1} plays only {visible} visible frames, fewer than the {edge_frames} needed"
        )
    if side == "before":
        edge_start_clip = trim_end - edge_frames
        edge_end_clip = trim_end
    else:
        edge_start_clip = trim_in
        edge_end_clip = trim_in + edge_frames

    freeze = stacks._box_freeze(parsed, index)
    clip_id = parsed.boxes[index].id
    has_layers = bool(clip_id in parsed.layers and parsed.layers[clip_id])
    active_patches = stacks._active_patches(folder, parsed, manifest, index, base_entry)
    edge_patches = [
        (p, p_dir, p_entry)
        for (p, p_dir, p_entry) in active_patches
        if p["out_frame"] > edge_start_clip and p["in_frame"] < edge_end_clip
    ]
    audio_pair = stacks._resolve_audio_base_entry(
        folder, parsed, manifest, index, base_pair=(base_dir, base_entry)
    )
    audio_dir, audio_entry = audio_pair if audio_pair is not None else (base_dir, base_entry)
    has_audio_override = audio_entry is not base_entry or audio_dir != base_dir

    base_has_latents = store.has_segment_latents(base_dir, base_entry)
    base_ctx = int(base_entry.get("context_frames") or 0)
    start_l = base_ctx + edge_start_clip
    used_edited = (
        stacks.has_clip_edits(parsed, index)
        or has_layers
        or rules.dropped_frames(parsed, index) > 0
        or bool(edge_patches)
    )

    # Fast path 1: exact on-grid unpatched/unlayered/non-freeze edge directly from base `.safetensors` (zero VAE).
    if freeze is None and not is_retimed and not has_layers and not edge_patches and base_has_latents and start_l >= 0 and start_l % timing.GRID_STEP == 0:
        base_v, base_a = store.load_segment_latents(base_dir, base_entry)
        if start_l + edge_frames <= timing.frames_for_tokens(base_v.shape[2]):
            if not has_audio_override:
                edge_v, edge_a = latents.window(base_v, base_a, start_l, edge_frames)
                return edge_v, edge_a, used_edited
            override_a = (
                _slice_audio_from_entry(audio_dir, audio_entry, edge_start_clip, edge_frames)
                if carry_audio
                else torch.zeros((1, 32, 2, timing.ticks_for_frames(edge_frames)), dtype=base_v.dtype, device=base_v.device)
            )
            if override_a is not None:
                edge_v, _ = latents.window(base_v, base_a, start_l, edge_frames)
                return edge_v, override_a, used_edited

    # Fast path 2: single active unfaded AI patch covering the entire edge on the 17-frame grid (zero VAE).
    if freeze is None and not is_retimed and not has_layers and len(edge_patches) == 1 and start_l >= 0:
        p, p_dir, p_entry = edge_patches[0]
        audio_mode = stacks.normalize_audio_mode(p.get("audio_mode"))
        if (
            stacks.patch_raw_latent_eligible(
                p,
                edge_start_clip,
                edge_end_clip,
                allowed_audio_modes=("keep_original", "regenerate"),
            )
            and p_entry is not None
            and store.has_segment_latents(p_dir, p_entry)
        ):
            patch_v, patch_a = store.load_segment_latents(p_dir, p_entry)
            patch_win = p_entry.get("patch_window") or (p_entry.get("timeline") or {}).get("patch_window") or {}
            is_full = bool(p_entry.get("latent_is_full_clip") or patch_win.get("is_full_clip", True))
            out_start_l = 0 if is_full else int(patch_win.get("output_start_l") or 0)
            patch_start_l = start_l - out_start_l
            patch_total = timing.frames_for_tokens(patch_v.shape[2])
            if 0 <= patch_start_l and patch_start_l % timing.GRID_STEP == 0 and patch_start_l + edge_frames <= patch_total:
                edge_v, patch_edge_a = latents.window(patch_v, patch_a, patch_start_l, edge_frames)
                if audio_mode == "keep_original":
                    if not carry_audio:
                        edge_a = torch.zeros(
                            (1, 32, 2, timing.ticks_for_frames(edge_frames)), dtype=edge_v.dtype, device=edge_v.device
                        )
                    else:
                        edge_a = _slice_audio_from_entry(audio_dir, audio_entry, edge_start_clip, edge_frames)
                else:
                    edge_a = patch_edge_a
                if edge_a is not None:
                    return edge_v, edge_a, True

    # Fast path 2b: unedited imported clip -> encode ONLY the `edge_frames` edge window directly (no stack@ build).
    if freeze is None and not is_retimed and not has_layers and not edge_patches and not base_has_latents and store.has_segment_media(base_dir, base_entry):
        override_a = (
            _slice_audio_from_entry(audio_dir, audio_entry, edge_start_clip, edge_frames)
            if (has_audio_override and carry_audio)
            else None
        )
        if not has_audio_override or not carry_audio or override_a is not None:
            if vae is None:
                raise ValueError(f"H3 Timeline: connect vae to extract bridge edge from imported clip {index + 1}")
            edge_v, edge_a, _ = imported_videos.encode_clip_window(
                base_dir, base_entry, edge_start_clip, edge_frames, width, height, vae, audio_vae,
                carry_audio=(carry_audio and not has_audio_override),
            )
            if override_a is not None:
                edge_a = override_a
            return edge_v, edge_a, used_edited

    # General path 3: off-grid or composited edge from `stack@<clip_id>.mp4` encoded via `vae` (+ optional `audio_vae`).
    if vae is None:
        raise ValueError(
            f"H3 Timeline: connect vae to extract off-grid or composited bridge edge from clip {index + 1}"
        )
    stack_entry = stacks.ensure_clip_stack(folder, parsed, manifest, index, crf=FULL_VIDEO_CRF)
    if stack_entry is None or not stack_entry.get("video"):
        if freeze is None and not is_retimed and not has_layers and not edge_patches and base_has_latents and start_l >= 0:
            base_v, base_a = store.load_segment_latents(base_dir, base_entry)
            edge_v, edge_a = latents.window(base_v, base_a, start_l, edge_frames, vae=vae)
            if has_audio_override and carry_audio:
                override_a = _slice_audio_from_entry(audio_dir, audio_entry, edge_start_clip, edge_frames)
                if override_a is not None:
                    edge_a = override_a
            return edge_v, edge_a, used_edited
        raise ValueError(f"H3 Timeline: clip {index + 1} has no composited video for bridge")

    video_path = os.path.join(folder, stack_entry["video"]["file"])
    _, _, _, _, src_rate, src_space = media_mod._signature(video_path)
    src_count = media_mod._source_frames(video_path, 0, None)
    picks, _ = media_mod._picks(0, src_count, src_rate, Fraction(timing.FPS), Fraction(0))
    if not picks:
        raise ValueError(f"H3 Timeline: {os.path.basename(video_path)} has no frames for bridge")
    head_h = stacks.head_handle_frames(stack_entry)
    vis_len = max(1, visible)
    picks = picks[head_h:] if head_h < len(picks) else picks[-1:]
    picks = (picks + picks[-1:] * vis_len)[:vis_len]
    if len(picks) < edge_frames:
        raise ValueError(
            f"H3 Timeline: clip {index + 1} plays only {len(picks)} visible frames, fewer than the {edge_frames} needed"
        )
    edge_picks = picks[-edge_frames:] if side == "before" else picks[:edge_frames]
    decoded = []
    pos, last_rgb = 0, None
    with av.open(video_path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            if pos >= len(edge_picks):
                break
            if number < edge_picks[pos]:
                continue
            last_rgb = media_mod._frame_to_rgb(frame, src_space, "sRGB", width, height, color_mod)
            while pos < len(edge_picks) and edge_picks[pos] == number:
                decoded.append(last_rgb)
                pos += 1
    while pos < len(edge_picks) and last_rgb is not None:
        decoded.append(last_rgb)
        pos += 1
    frames_t = torch.from_numpy(np.stack(decoded, axis=0)).float()
    edge_v = vae.encode(frames_t)
    if edge_v.ndim == 4:
        edge_v = edge_v.unsqueeze(0)
    edge_v = edge_v[:1]
    expected_tokens = timing.tokens_for_frames(edge_frames)
    if edge_v.ndim != 5 or edge_v.shape[1] != 24 or edge_v.shape[2] != expected_tokens:
        raise ValueError(
            f"H3 Timeline: VAE encoded bridge edge as {tuple(edge_v.shape)}, "
            f"expected (1, 24, {expected_tokens}, H/16, W/16)"
        )

    expected_ticks = timing.ticks_for_frames(edge_frames)
    audio_changed = (
        freeze is not None
        or is_retimed
        or has_layers
        or any(
            stacks.normalize_audio_mode(p.get("audio_mode")) != "keep_original"
            for p, _, _ in edge_patches
        )
    )
    if not carry_audio:
        edge_a = torch.zeros((1, 32, 2, expected_ticks), dtype=edge_v.dtype, device=edge_v.device)
    else:
        native_edge_a = (
            _slice_audio_from_entry(audio_dir, audio_entry, edge_start_clip, edge_frames)
            if not audio_changed
            else None
        )
        if native_edge_a is not None:
            edge_a = native_edge_a
        else:
            stack_sr = stack_entry.get("audio_sample_rate")
            stack_wave = store.load_waveform(folder, stack_entry) if stack_sr else None
            if stack_wave is not None and stack_sr:
                if audio_vae is None:
                    raise ValueError(
                        f"H3 Timeline: connect audio_vae to carry composited bridge audio from clip {index + 1}"
                    )
                vae_sr = int(getattr(audio_vae, "audio_sample_rate", 32000))
                wave = stack_wave.float().cpu()
                s_ctx = int(stack_entry.get("context_frames") or 0)
                s_head = stacks.head_handle_frames(stack_entry)
                s_tail = stacks.tail_handle_frames(stack_entry)
                if not stack_entry.get("stack"):
                    p0 = timing.sample_at_frame(s_ctx + trim_in, int(stack_sr))
                    want_vis = timing.sample_at_frame(vis_len, int(stack_sr))
                    wave = wave[:, p0:p0 + want_vis]
                elif s_ctx > 0 or s_head > 0 or s_tail > 0:
                    p0 = timing.sample_at_frame(s_ctx + s_head, int(stack_sr))
                    want_vis = timing.sample_at_frame(vis_len, int(stack_sr))
                    wave = wave[:, p0:p0 + want_vis]
                want_src = timing.sample_at_frame(edge_frames, int(stack_sr))
                if wave.shape[1] >= want_src:
                    wave = wave[:, -want_src:] if side == "before" else wave[:, :want_src]
                if int(stack_sr) != vae_sr:
                    import comfy.audio
                    wave = comfy.audio.resample(wave, int(stack_sr), vae_sr)
                wave = wave[:2] if wave.shape[0] >= 2 else wave.repeat(2, 1)
                want_samples = timing.sample_at_frame(edge_frames, vae_sr)
                if wave.shape[1] < want_samples:
                    wave = torch.nn.functional.pad(wave, (0, want_samples - wave.shape[1]))
                elif wave.shape[1] > want_samples:
                    wave = wave[:, -want_samples:] if side == "before" else wave[:, :want_samples]
                edge_a = audio_vae.encode(wave.unsqueeze(0).movedim(1, -1))[:1]
                if edge_a.shape[-1] < expected_ticks:
                    edge_a = torch.nn.functional.pad(edge_a, (0, expected_ticks - edge_a.shape[-1]))
                elif edge_a.shape[-1] > expected_ticks:
                    edge_a = edge_a[..., -expected_ticks:] if side == "before" else edge_a[..., :expected_ticks]
            else:
                edge_a = torch.zeros((1, 32, 2, expected_ticks), dtype=edge_v.dtype, device=edge_v.device)
    return edge_v, edge_a, True


def _resize_frames_srgb(frames, width, height):
    """Resize `[N, H, W, 3]` float32 sRGB tensor to `(width, height)` with `crop='disabled'` bilinear stretch."""
    import torch
    frames = frames[..., :3].float().cpu()
    if frames.ndim == 3:
        frames = frames.unsqueeze(0)
    if (frames.shape[2], frames.shape[1]) != (width, height):
        frames = torch.nn.functional.interpolate(
            frames.permute(0, 3, 1, 2), size=(height, width), mode="bilinear", align_corners=False
        ).permute(0, 2, 3, 1)
    return frames.clamp(0.0, 1.0)


def _extract_visible_frames_srgb(folder, parsed, manifest, clip_index, visible_indices, width, height, *, vae=None):
    """Extract clip `clip_index`'s visible frames `visible_indices` (24 fps timeline clock) as `[N, H, W, 3]`
    float32 sRGB `[0, 1]`, stretched (`crop='disabled'`) to `(width, height)`.

    For unedited native H3 clips, decodes raw ungraded Pass-1 frames directly from the saved `.safetensors` latent
    (or raw `_guide.png` / `_first_guide.png` for single endpoints) so bridges never suffer double-grading or
    HDR->SDR clipping from finished post-processed MP4s. Falls back to single-pass PyAV MP4 decoding (with
    highlight-preserving HDR->sRGB tone-mapping) for imported, layered, patched, or frozen clips."""
    from fractions import Fraction
    import av
    import numpy as np
    import torch
    from . import color as color_mod, media as media_mod

    if not visible_indices:
        raise ValueError(f"H3 Timeline: clip {clip_index + 1} bridge frame extraction requires at least one frame")
    clip_id = parsed.boxes[clip_index].id
    base_pair = bridges._resolve_side(folder, parsed, manifest, clip_index)
    if base_pair is None:
        raise ValueError(f"H3 Timeline: clip {clip_index + 1} has no resolvable footage for bridge endpoint")
    base_dir, base_entry = base_pair
    trim_in, trim_end, _ = stacks._box_trim(parsed, clip_index)
    is_retimed = stacks._is_retimed(parsed, clip_index)
    visible = max(1, rules.visible_frames(parsed, clip_index) if is_retimed else (trim_end - trim_in))
    clamped_vis = [max(0, min(visible - 1, int(idx))) for idx in visible_indices]

    has_layers = bool(clip_id in parsed.layers and parsed.layers[clip_id])
    freeze = stacks._box_freeze(parsed, clip_index)
    active_patches = stacks._active_patches(folder, parsed, manifest, clip_index, base_entry)
    has_visual_patches = any(
        p.get("kind") in ("ai_chunk", "keyframe_chunk", "take") and pe is not None
        for p, _, pe in active_patches
    )
    is_unedited_native = (
        not has_layers
        and freeze is None
        and not is_retimed
        and not has_visual_patches
        and not base_entry.get("stack")
        and store.has_segment_latents(base_dir, base_entry)
    )

    if is_unedited_native:
        base_ctx = int(base_entry.get("context_frames") or 0)
        trim_start = int(base_entry.get("trim_start_frames") or 0)
        front = base_ctx + trim_start

        # Fast path A: saved raw Pass-1 endpoint PNGs (zero VAE decode for single-frame endpoints).
        if len(clamped_vis) == 1:
            vis_idx = clamped_vis[0]
            if trim_in == 0 and vis_idx == 0 and front == 0 and store.has_first_guide_frame(base_dir, base_entry):
                first_raw = store.load_first_guide_frame(base_dir, base_entry)
                if first_raw is not None:
                    return _resize_frames_srgb(first_raw, width, height)
            if (vis_idx == visible - 1 and trim_end == store.played_frames(base_entry)
                    and store.has_guide_frame(base_dir, base_entry)):
                guide_raw = store._load_frame(os.path.join(base_dir, base_entry["stem"] + "_guide.png"))
                if guide_raw is not None:
                    return _resize_frames_srgb(guide_raw, width, height)

        # Fast path B: decode minimal covering 17-frame chunks directly from raw Pass-1 `.safetensors`.
        if vae is not None and callable(getattr(vae, "decode", None)):
            l_indices = [front + trim_in + v for v in clamped_vis]
            lo, hi = min(l_indices), max(l_indices) + 1
            total_tokens = store.video_tokens(base_dir, base_entry)
            total_latent_frames = timing.frames_for_tokens(total_tokens)
            if total_tokens >= 2 and 0 <= lo and hi <= total_latent_frames:
                chunk = lo // timing.GRID_STEP
                spans = max(0, -(-(hi - chunk * timing.GRID_STEP - 5) // timing.GRID_STEP))
                start_tok = chunk * 5
                num_tok = spans * 5 + 2
                if start_tok + num_tok <= total_tokens:
                    covering = store.load_video_window(base_dir, base_entry, start_tok, num_tok)
                    pixels = vae.decode(covering)
                    pixels = pixels.reshape(-1, *pixels.shape[-3:])[..., :3].float().cpu()
                    base_f = chunk * timing.GRID_STEP
                    rel = [idx - base_f for idx in l_indices]
                    if all(0 <= r < pixels.shape[0] for r in rel):
                        return _resize_frames_srgb(pixels[rel], width, height)

    # Fallback path C: single-pass PyAV MP4 decode (imported, layered, patched, frozen, retimed, or no live VAE).
    video_path = None
    target_offset = trim_in
    if has_layers or freeze is not None or has_visual_patches or is_retimed:
        stack_entry = stacks.ensure_clip_stack(folder, parsed, manifest, clip_index, crf=FULL_VIDEO_CRF)
        if stack_entry is not None and isinstance(stack_entry.get("video"), dict) and stack_entry["video"].get("file"):
            cand = os.path.join(folder, stack_entry["video"]["file"])
            if os.path.isfile(cand):
                video_path = cand
                target_offset = stacks.head_handle_frames(stack_entry)

    if video_path is None:
        video_meta = base_entry.get("video") if isinstance(base_entry, dict) else None
        if not isinstance(video_meta, dict) or not video_meta.get("file"):
            raise ValueError(f"H3 Timeline: clip {clip_index + 1} has no video file for bridge endpoint")
        video_path = os.path.join(base_dir, video_meta["file"])
        if not os.path.isfile(video_path):
            raise ValueError(f"H3 Timeline: clip {clip_index + 1} video file is missing for bridge endpoint")

    _, _, _, _, src_rate, src_space = media_mod._signature(video_path)
    src_count = media_mod._source_frames(video_path, 0, None)
    picks, _ = media_mod._picks(0, src_count, src_rate, Fraction(timing.FPS), Fraction(0))
    if not picks:
        raise ValueError(f"H3 Timeline: {os.path.basename(video_path)} has no decodable frames for bridge")

    wanted_picks = [picks[min(target_offset + v, len(picks) - 1)] for v in clamped_vis]
    need = set(wanted_picks)
    max_pick = max(need)
    decoded = {}
    with av.open(video_path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            if number in need:
                decoded[number] = media_mod._frame_to_rgb(frame, src_space, "sRGB", width, height, color_mod)
            if number >= max_pick:
                break
    missing = [p for p in wanted_picks if p not in decoded]
    if missing:
        raise ValueError(f"H3 Timeline: could not decode frame {missing[0]} from {os.path.basename(video_path)}")
    return torch.from_numpy(np.stack([decoded[p] for p in wanted_picks], axis=0)).float().clamp(0.0, 1.0)


def _extract_visible_frame_srgb(folder, parsed, manifest, clip_index, visible_frame_index, width, height, *, vae=None):
    """Extract clip `clip_index`'s visible frame `visible_frame_index` (24 fps timeline clock) as `[1, H, W, 3]`
    float32 sRGB `[0, 1]`, stretched (`crop='disabled'`) to match full-video exports."""
    return _extract_visible_frames_srgb(folder, parsed, manifest, clip_index, [visible_frame_index], width, height, vae=vae)


def _extract_edit_carry_clip(folder, parsed, manifest, clip_index, start_vis, width, height, vae):
    """Extract `(clip_srgb [5, H, W, 3], clip_latent [1, 24, 2, H/16, W/16])` for an `edit` bridge's 5-frame
    surviving carry window `[start_vis .. start_vis + 4]` (24 fps visible clock).

    Zero-VAE path: when `clip_index` is an unedited native H3 clip at matching `(width, height)` and the window
    starts on an exact 17-frame latent boundary, slices the 2 latent tokens straight from `.safetensors` without
    VAE re-encoding and decodes only those 2 tokens for `<Video 1>`/`<Video 2>` sRGB reference frames. Otherwise
    decodes raw Pass-1 frames (or HDR-tonemapped MP4 for edited/imported clips) and encodes the 5f clip once."""
    ref_n = bridges.EDIT_CARRY_FRAMES
    clip_id = parsed.boxes[clip_index].id
    base_pair = bridges._resolve_side(folder, parsed, manifest, clip_index)
    if base_pair is None:
        raise ValueError(f"H3 Timeline: clip {clip_index + 1} has no resolvable footage for bridge carry")
    base_dir, base_entry = base_pair
    trim_in, trim_end, _ = stacks._box_trim(parsed, clip_index)
    is_retimed = stacks._is_retimed(parsed, clip_index)
    visible = max(1, rules.visible_frames(parsed, clip_index) if is_retimed else (trim_end - trim_in))
    indices = [max(0, min(visible - 1, int(start_vis) + i)) for i in range(ref_n)]

    has_layers = bool(clip_id in parsed.layers and parsed.layers[clip_id])
    freeze = stacks._box_freeze(parsed, clip_index)
    active_patches = stacks._active_patches(folder, parsed, manifest, clip_index, base_entry)
    has_visual_patches = any(
        p.get("kind") in ("ai_chunk", "keyframe_chunk", "take") and pe is not None
        for p, _, pe in active_patches
    )
    is_unedited_native = (
        not has_layers
        and freeze is None
        and not is_retimed
        and not has_visual_patches
        and not base_entry.get("stack")
        and store.has_segment_latents(base_dir, base_entry)
    )
    want_toks = timing.tokens_for_frames(ref_n)
    if is_unedited_native and indices == list(range(indices[0], indices[0] + ref_n)):
        base_ctx = int(base_entry.get("context_frames") or 0)
        trim_start = int(base_entry.get("trim_start_frames") or 0)
        start_l = base_ctx + trim_start + trim_in + indices[0]
        total_tokens = store.video_tokens(base_dir, base_entry)
        if start_l % timing.GRID_STEP == 0:
            start_tok = (start_l // timing.GRID_STEP) * 5
            if start_tok + want_toks <= total_tokens:
                clip_v = store.load_video_window(base_dir, base_entry, start_tok, want_toks)
                if latents.pixel_size(clip_v) == (width, height):
                    if vae is not None and callable(getattr(vae, "decode", None)):
                        pixels = vae.decode(clip_v)
                        pixels = pixels.reshape(-1, *pixels.shape[-3:])[:ref_n, ..., :3].float().cpu()
                        clip_srgb = _resize_frames_srgb(pixels, width, height)
                    else:
                        clip_srgb = _extract_visible_frames_srgb(
                            folder, parsed, manifest, clip_index, indices, width, height, vae=vae
                        )
                    return clip_srgb, clip_v[:1]

    clip_srgb = _extract_visible_frames_srgb(folder, parsed, manifest, clip_index, indices, width, height, vae=vae)
    if vae is None or not callable(getattr(vae, "encode", None)):
        raise ValueError(f"H3 Timeline: connect vae to encode 5-frame carry clip from box {clip_index + 1}")
    clip_v = vae.encode(clip_srgb)
    if clip_v.ndim == 4:
        clip_v = clip_v.unsqueeze(0)
    clip_v = clip_v[:1]
    if clip_v.ndim != 5 or clip_v.shape[1] != 24 or clip_v.shape[2] != want_toks:
        raise ValueError(
            f"H3 Timeline: VAE encoded bridge carry clip as {tuple(clip_v.shape)}, "
            f"expected (1, 24, {want_toks}, H/16, W/16)"
        )
    return clip_srgb, clip_v


def _resolve_edit_audio_pin(folder, parsed, manifest, bridge, before_idx, after_idx, generated_frames, audios=None, *,
                            pin_target_audio=False, lead_frames=1):
    """Resolve `({"waveform": [1, 2, S], "sample_rate": sr}, pinned_audio_digest)` for `edit` + `keep_original`
    over `[cut - left - lead_frames, cut - left - lead_frames + generated_frames)` using strict 3-tier precedence:
      1) Active `pin_target_audio=True` lane / wired `audio1..3`
      2) Overlapping `locked: true, in_full_video: true` audio track(s)
      3) Fallback spliced `A`/`B` clip waveforms (only when overlapping dialogue/speech needs lip-sync; digest=None)."""
    import torch
    from . import audio_windows, media as media_mod

    cut_frame = round(rules.box_start(parsed, after_idx) * timing.FPS)
    left = int(bridge["left"])
    right = int(bridge["right"])
    lead = max(1, int(lead_frames))
    run_start_frame = cut_frame - left - lead
    win_start = (cut_frame - left) / timing.FPS
    win_end = (cut_frame + right) / timing.FPS
    run_start_sec = run_start_frame / timing.FPS
    run_end_sec = (run_start_frame + int(generated_frames)) / timing.FPS
    spans = rules.audio_box_spans(parsed)
    audios = audios or {}

    def _clip_windows(clip_item):
        if "box_windows" in clip_item:
            return audio_windows.resolve(clip_item, spans)
        return [{"start": clip_item["start"], "source_start": clip_item["source_start"], "duration": clip_item["duration"]}]

    def _overlaps(windows):
        return any(w["start"] < win_end - 1e-6 and (w["start"] + w["duration"]) > win_start + 1e-6 for w in windows)

    def _load_clip_source(clip_item):
        slot = clip_item["slot"]
        if slot in audios:
            return audios[slot]
        file_ref = reference_replacements.file_for(parsed, slot)
        if file_ref is None:
            file_ref = clip_item.get("file")
        if file_ref is None:
            snap = ((manifest or {}).get("reference_audio") or {}).get(slot) or {}
            file_ref = snap.get("file")
        if file_ref is not None:
            return audio_tracks.read(file_ref)
        return None

    enabled = [
        clip_item
        for clip_item in sorted(parsed.audio_clips, key=lambda c: rules.slot_number(c["slot"]))
        if clip_item["slot"] not in parsed.disabled_refs
        and not any(ref["slot"] == clip_item["slot"] and ref.get("strength", 1) > 0 for ref in parsed.refmods)
    ]

    # Priority 1: Active pin_target_audio lane or wired audio1..3
    if pin_target_audio:
        for clip_item in enabled:
            wins = _clip_windows(clip_item)
            if _overlaps(wins):
                src = _load_clip_source(clip_item)
                if src is not None:
                    sr = int(src["sample_rate"])
                    first_s, last_s = round(run_start_sec * sr), round(run_end_sec * sr)
                    chunk = audio_tracks.samples(src, wins, first_s, last_s,
                                                 (clip_item.get("box_windows") or {}).get("placement"))
                    digest = bridges.pinned_audio_digest(parsed, bridge, manifest=manifest, pin_target_audio=True)
                    return {"waveform": chunk, "sample_rate": sr}, digest
        for slot in ("audio1", "audio2", "audio3"):
            if slot in audios:
                src = audios[slot]
                sr = int(src["sample_rate"])
                first_s, last_s = round(run_start_sec * sr), round(run_end_sec * sr)
                wave = src["waveform"].detach().float().cpu()
                if wave.ndim == 2:
                    wave = wave.unsqueeze(0)
                want = max(1, last_s - first_s)
                chunk = wave.new_zeros((*wave.shape[:-1], want))
                lo = max(0, first_s)
                hi = min(wave.shape[-1], last_s)
                if hi > lo:
                    chunk[..., lo - first_s : hi - first_s] = wave[..., lo:hi]
                digest = bridges.pinned_audio_digest(parsed, bridge, manifest=manifest, pin_target_audio=True)
                return {"waveform": chunk, "sample_rate": sr}, digest

    # Priority 2: Overlapping locked in_full_video audio tracks
    locked_matches = []
    for clip_item in enabled:
        if clip_item.get("locked") is True and clip_item.get("in_full_video") is True:
            wins = _clip_windows(clip_item)
            if _overlaps(wins):
                src = _load_clip_source(clip_item)
                if src is not None:
                    locked_matches.append((clip_item, wins, src))
    if locked_matches:
        out_sr = max(int(src["sample_rate"]) for _, _, src in locked_matches)
        first_s, last_s = round(run_start_sec * out_sr), round(run_end_sec * out_sr)
        want = max(1, last_s - first_s)
        mixed = None
        for clip_item, wins, src in locked_matches:
            sr = int(src["sample_rate"])
            c_first, c_last = round(run_start_sec * sr), round(run_end_sec * sr)
            chunk = audio_tracks.samples(src, wins, c_first, c_last,
                                         (clip_item.get("box_windows") or {}).get("placement")).detach().float().cpu()
            if chunk.ndim == 3:
                chunk = chunk[0]
            if sr != out_sr:
                import comfy.audio
                chunk = comfy.audio.resample(chunk, sr, out_sr)
            chunk = chunk[:2] if chunk.shape[0] >= 2 else chunk.repeat(2, 1)
            if chunk.shape[1] < want:
                chunk = torch.nn.functional.pad(chunk, (0, want - chunk.shape[1]))
            elif chunk.shape[1] > want:
                chunk = chunk[:, :want]
            mixed = chunk if mixed is None else (mixed + chunk)
        digest = bridges.pinned_audio_digest(parsed, bridge, manifest=manifest, pin_target_audio=False)
        return {"waveform": mixed.unsqueeze(0), "sample_rate": out_sr}, digest

    # Priority 3: Spliced A/B clip waveforms ONLY when overlapping dialogue/speech needs lip-sync.
    # Without overlapping speech, freezing a discontinuous `seg_A | seg_B` splice at frame `left + 1` into
    # `audio_mask = 0` cues joint AV diffusion (and AudioLock) to cut the video at the midpoint; `keep_original`
    # still restores the untouched original audio losslessly on export.
    has_speech = bool(bridges.dialogue_warnings(parsed, bridge)) or any(
        "<d>" in (parsed.boxes[i].prompt or "").lower() for i in (before_idx, after_idx)
    )
    if not has_speech:
        return None, None

    def _resolve_clip_audio(c_idx):
        pair = bridges._resolve_side(folder, parsed, manifest, c_idx)
        if pair is None:
            return None, None, None, 0
        c_dir, c_entry = pair
        c_id = parsed.boxes[c_idx].id
        t_in, t_end, base_frames = stacks._box_trim(parsed, c_idx)
        vis = max(1, rules.visible_frames(parsed, c_idx))
        active_p = stacks._active_patches(folder, parsed, manifest, c_idx, c_entry)
        has_layers = c_id in parsed.layers and bool(parsed.layers[c_id])
        has_freeze = stacks._box_freeze(parsed, c_idx) is not None
        has_patch_audio = any(
            stacks.normalize_audio_mode(p.get("audio_mode")) != "keep_original" for p, _, _ in active_p
        )
        is_retimed = stacks._is_retimed(parsed, c_idx)
        has_audio_take = stacks._box_audio_source_take(parsed, c_idx) is not None
        has_audio_edits = (
            has_layers
            or has_freeze
            or has_patch_audio
            or is_retimed
            or has_audio_take
        )
        if has_audio_edits:
            if has_layers or has_freeze:
                st = stacks.ensure_clip_stack(folder, parsed, manifest, c_idx, crf=FULL_VIDEO_CRF)
                if st is not None and st.get("audio_sample_rate"):
                    w = store.load_waveform(folder, st)
                    if w is not None:
                        return st, w, int(st["audio_sample_rate"]), stacks.head_handle_frames(st)
            else:
                patch_spans = [{"patch": p, "entry": pe, "dir": pd} for p, pd, pe in active_p]
                audio_pair = stacks._resolve_audio_base_entry(
                    folder, parsed, manifest, c_idx, base_pair=(c_dir, c_entry)
                )
                audio_override = (
                    audio_pair
                    if audio_pair is not None and (audio_pair[1] is not c_entry or audio_pair[0] != c_dir)
                    else None
                )
                sound = stacks._sound(
                    folder,
                    c_id,
                    None,
                    {c_id: c_entry},
                    base_frames,
                    patch_spans=patch_spans,
                    trim=(t_in, t_end),
                    entry_dirs={c_id: c_dir},
                    audio_base=audio_override,
                    keep_context=False,
                    speed=stacks._box_speed(parsed, c_idx),
                    reverse=stacks._box_reverse(parsed, c_idx),
                    pitch_preserve=stacks._box_audio_pitch_preserve(parsed, c_idx),
                    target_frames=vis if is_retimed else None,
                )
                if sound is not None:
                    w, sound_sr = sound
                    synth_entry = {
                        "stack": c_id,
                        "frames": vis,
                        "context_frames": 0,
                        "played": vis,
                        "audio_sample_rate": int(sound_sr),
                    }
                    return synth_entry, w, int(sound_sr), 0
                return c_entry, None, None, 0
        sr = c_entry.get("audio_sample_rate")
        w = store.load_waveform(c_dir, c_entry) if sr else None
        if w is not None and sr:
            return c_entry, w, int(sr), (max(0, int(c_entry.get("trim_head_handle") or 0)) if "stack" in c_entry else t_in)
        return c_entry, None, None, 0

    v_a = rules.visible_frames(parsed, before_idx)
    v_b = rules.visible_frames(parsed, after_idx)
    a_entry, a_wave, a_sr, a_base = _resolve_clip_audio(before_idx)
    b_entry, b_wave, b_sr, b_base = _resolve_clip_audio(after_idx)
    if a_wave is None and b_wave is None:
        return None, None

    a_count = left + lead
    a_first = a_base + max(0, v_a - a_count)
    b_want = max(0, int(generated_frames) - a_count)
    b_count = min(v_b, b_want)
    items = []
    if a_count > 0:
        items.append((a_entry, a_first, a_count, store.played_frames(a_entry) if a_entry else a_count, a_wave, a_sr, False, False))
    if b_count > 0:
        items.append((b_entry, b_base, b_count, store.played_frames(b_entry) if b_entry else b_count, b_wave, b_sr, False, False))
    assembled = media_mod.assemble_entry_audio(items)
    if assembled is None:
        return None, None
    wave, out_sr = assembled
    want_samples = timing.sample_at_frame(int(generated_frames), out_sr)
    if wave.shape[1] < want_samples:
        wave = torch.nn.functional.pad(wave, (0, want_samples - wave.shape[1]))
    elif wave.shape[1] > want_samples:
        wave = wave[:, :want_samples]
    return {"waveform": wave.unsqueeze(0), "sample_rate": out_sr}, None


def _is_calibrated_vae_wrapper(vae) -> bool:
    """Return True when `vae` is a CalibratedVAEWrapper proxy around a Video VAE."""
    return vae is not None and type(vae).__name__ == "CalibratedVAEWrapper" and hasattr(vae, "_vae")


def _unwrap_vae(vae):
    """Return the underlying raw Video VAE if `vae` is a CalibratedVAEWrapper."""
    while _is_calibrated_vae_wrapper(vae):
        vae = vae._vae
    return vae


def _render_flf2va_bridge(state, parsed, name, folder, manifest, by_index, is_done, known, complete,
                          clip, vae, audio_vae, ref_image_size, negative, *,
                          before_idx, after_idx, before_dir, before, after_dir, after,
                          bridge_spec, plan, effective_seed, audios=None, pin_target_audio=False,
                          defer_full_video=False, cal_vae=None):
    """Bridge engine for `mode == 'flf2va'` (FLF2VA Insert) and `mode == 'edit'` (Ref2VA Zero-Time Replace)."""
    import torch
    reencode_vae = cal_vae if cal_vae is not None else vae
    width, height = known["width"], known["height"]
    mode = bridges.bridge_mode(bridge_spec)
    target_frames = bridges.bridge_frames(bridge_spec)
    v_a = rules.visible_frames(parsed, before_idx)

    use_carry = (mode == "edit" and plan.carried == bridges.EDIT_CARRY_FRAMES)
    carried_video = ending_video = None
    context_frames = 0
    trim_start_frames = 1

    if mode == "flf2va":
        first_vis_idx = v_a - 1
        last_vis_idx = 0
        audio_pin, pin_digest = None, None
        first_srgb = _extract_visible_frame_srgb(folder, parsed, manifest, before_idx, first_vis_idx, width, height, vae=vae)
        last_srgb = _extract_visible_frame_srgb(folder, parsed, manifest, after_idx, last_vis_idx, width, height, vae=vae)
        images_arg = {}
        endpoint_images = {"first": first_srgb, "last": last_srgb}
    elif use_carry:
        left = int(bridge_spec["left"])
        right = int(bridge_spec["right"])
        carry_n = bridges.EDIT_CARRY_FRAMES
        start_vis_a = v_a - left - carry_n
        start_vis_b = right
        # Zero-VAE 5f prefix/suffix latent carry (`noise_mask = 0.0`) + two cut-free 5f Ref2VA video references,
        # with NO `AddGuide` (`minimax_keyframes`) so ref2va checkpoints preserve native clip sharpness without
        # mid-transition blur/cross-dissolve collapse.
        a_ref_srgb, prefix_v = _extract_edit_carry_clip(
            folder, parsed, manifest, before_idx, start_vis_a, width, height, reencode_vae
        )
        b_ref_srgb, suffix_v = _extract_edit_carry_clip(
            folder, parsed, manifest, after_idx, start_vis_b, width, height, reencode_vae
        )
        images_arg = {"video1": a_ref_srgb, "video2": b_ref_srgb}
        endpoint_images = None
        context_frames = carry_n
        trim_start_frames = 0
        if bridge_spec.get("audio_mode", "keep_original") == "keep_original":
            audio_pin, pin_digest = _resolve_edit_audio_pin(
                folder, parsed, manifest, bridge_spec, before_idx, after_idx, plan.generated,
                audios=audios, pin_target_audio=pin_target_audio, lead_frames=carry_n,
            )
        else:
            audio_pin, pin_digest = None, None
    else:
        left = int(bridge_spec["left"])
        right = int(bridge_spec["right"])
        ref_n = bridges.EDIT_REF_FRAMES
        bounds = bridges.edit_surviving_bounds(parsed, bridge_spec)
        if bounds is not None:
            a_min, anchor_a = bounds.a_min, bounds.a_max
            anchor_b, b_max = bounds.b_min, bounds.b_max
        else:
            v_b = rules.visible_frames(parsed, after_idx)
            a_min, anchor_a = 0, v_a - left - 1
            anchor_b, b_max = right, v_b - 1
        # Off-grid / <5f-surviving fallback: two separate cut-free 5f surviving reference clips + outer AddGuide.
        a_indices = [max(a_min, anchor_a - (ref_n - 1) + i) for i in range(ref_n)]
        b_indices = [min(b_max, anchor_b + i) for i in range(ref_n)]
        a_ref_srgb = _extract_visible_frames_srgb(folder, parsed, manifest, before_idx, a_indices, width, height, vae=vae)
        b_ref_srgb = _extract_visible_frames_srgb(folder, parsed, manifest, after_idx, b_indices, width, height, vae=vae)
        images_arg = {"video1": a_ref_srgb, "video2": b_ref_srgb}
        endpoint_images = {"first": a_ref_srgb[-1:], "last": b_ref_srgb[:1]}
        if bridge_spec.get("audio_mode", "keep_original") == "keep_original":
            audio_pin, pin_digest = _resolve_edit_audio_pin(
                folder, parsed, manifest, bridge_spec, before_idx, after_idx, plan.generated,
                audios=audios, pin_target_audio=pin_target_audio, lead_frames=1,
            )
        else:
            audio_pin, pin_digest = None, None

    positive, latent = conditioning.encode(
        plan, clip, vae, audio_vae, width, height, ref_image_size, images_arg, {},
        endpoint_images=endpoint_images,
    )
    if use_carry:
        carry_n = bridges.EDIT_CARRY_FRAMES
        latent, carried_video, _, _ = latents.build_continuation(
            latent, prefix_v, None, carry_n, False, node="H3 Timeline"
        )
        latent, ending_video, _ = latents.build_ending(
            latent, suffix_v, None, carry_n, False, start_frames=carry_n
        )
    if audio_pin is not None and audio_vae is not None:
        latent = latents.pin_target_audio(latent, audio_pin, audio_vae, node="H3 Timeline")

    run_video, _ = latents.split_h3_latent(latent, "H3 Timeline")
    before_edited = bridges._is_edited_side(folder, parsed, manifest, before_idx, before)
    after_edited = bridges._is_edited_side(folder, parsed, manifest, after_idx, after)
    sequence = continuity.SequenceRef(name, folder, state.index + 1, before, None, None)
    segment = continuity.SegmentPlan(
        sequence=sequence,
        context_frames=context_frames,
        carried_ticks=0,
        frames=plan.generated,
        latent_size=tuple(run_video.shape[3:]),
        carried_video=carried_video,
        carried_audio=None,
        description=plan.prompt,
        preserve_following=True,
        ending_video=ending_video,
        ending_audio=None,
        timeline_complete=complete,
        carried_audio_start=0,
        box_order=[item.id for item in parsed.boxes],
        restack=(stacks.restacker(parsed, len(parsed.boxes))
                 if (parsed.layers or parsed.tracks is not None or rules.has_disabled_clips(parsed)
                     or any(stacks.has_clip_edits(parsed, i) for i in range(len(parsed.boxes))))
                 else None),
        audio_vae=audio_vae,
    )
    segment.timeline = bridges.record(
        folder, parsed, bridge_spec, plan, before, after, known, manifest=manifest,
        before_index=before_idx, after_index=after_idx,
        before_dir=before_dir, after_dir=after_dir,
        used_edited_edge=before_edited or after_edited,
        trim_start_frames=trim_start_frames,
        pinned_audio_digest_value=pin_digest,
        pin_target_audio=pin_target_audio,
    )
    segment.bridge_splicer = bridges.splicer(parsed, known, pin_target_audio=pin_target_audio)
    if defer_full_video:
        segment.timeline["defer_full_video"] = True
    if parsed.replacements:
        segment.timeline["replace"] = selections(folder, parsed, manifest, by_index, is_done, known)
    attach_soundtrack(segment.timeline, parsed, manifest)

    n = after_idx + 1
    prev_n = before_idx + 1
    if mode == "edit" and use_carry:
        info = (f"In-place edit bridge before box {n}: {target_frames} frames ({bridge_spec['left']}f before + "
                f"{bridge_spec['right']}f after, 0s delta) via Ref2VA + {bridges.EDIT_CARRY_FRAMES}f latent carry "
                f"({plan.generated}f, 2x{bridges.EDIT_REF_FRAMES}f refs, no AddGuide). Seed {effective_seed}.")
    elif mode == "edit":
        info = (f"In-place edit bridge before box {n}: {target_frames} frames ({bridge_spec['left']}f before + "
                f"{bridge_spec['right']}f after, 0s delta) via Ref2VA ({plan.generated}f, 2x{bridges.EDIT_REF_FRAMES}f "
                f"refs, trimmed 1f/end). Seed {effective_seed}.")
    else:
        info = (f"FLF2VA bridge before box {n}: {target_frames} inserted frames from box {prev_n}'s last frame to "
                f"box {n}'s first frame ({plan.generated}f trimmed 1f/end). Seed {effective_seed}.")
    if state.entry is not None:
        info += " Saving it moves its earlier take to takes/."
    status = _status(name, folder, parsed, manifest, is_done, known=known, pin_target_audio=pin_target_audio)
    status["rendering"] = {"kind": "bridge", "id": bridge_spec["before"], "index": after_idx + 1, "mode": mode}
    return io.NodeOutput(positive, negative, latent, segment, effective_seed, plan.prompt, info,
                         ui={"h3c_timeline": [status]})


def status_test(parsed, folder, entries, known, context, *, stale_cache=None, manifest=None, take_index=None):
    """(is_done(index, entry), reasons): the status's test for a saved box, kept per index, and why each isn't done."""
    checked, reasons = {}, {}
    if take_index is None:
        take_index = stacks.TakeIndex(folder)

    def is_done(index, entry):
        if index not in checked:
            problem = box_problem(parsed, index, entry, folder, entries, known, context, is_done,
                                  stale_cache=stale_cache, manifest=manifest, take_index=take_index)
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
    if parsed.tracks is not None or rules.has_disabled_clips(parsed):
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
    from . import cut_transitions as ct
    ct_fp = ct.fingerprint_payload(getattr(parsed, "cut_transitions", None))
    cg_fp = sequence_mastering.grade_fingerprint(parsed)
    if complete and not waiting:
        joined = {**view, "segments": store.placed(view, count)}
        needs_video = store.current_full_video(folder, joined, [*spliced, *replaced], sources,
                                               loop_trim=rules.is_loop_trim_active(parsed),
                                               cut_transitions=ct_fp, color_grade_hash=cg_fp) is None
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
                                           key="preview_video", blend_seams=False,
                                           cut_transitions=ct_fp, color_grade_hash=cg_fp) is None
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
                             background_video=True, preloaded_take_index=None):
    """Build status from already-parsed Timeline. Uses shared read lock unless manifest/video writes are needed."""
    _check_cancelled(cancelled)
    do_video = materialize if materialize_video is None else materialize_video
    if do_video:
        from .timeline_api.service import authorize_sequence
        authorize_sequence(body_name, managed_owner, "full_video")
    name = os.path.basename(folder)
    pin_audio = bool(known.get("pin_target_audio"))
    bridge_known = bridges.settings(known.get("width"), known.get("height"), context,
                                    known.get("carry_audio"), audio_context_frames=known.get('audio_context_frames', 0),
                                    trigger_words=known.get("trigger_words"))
    if not materialize and not do_video:
        with continuity.sequence_read_lock(folder):
            _check_cancelled(cancelled)
            use_preloaded = False
            if preloaded is not None:
                manifest, is_done, reasons, stale_cache, _aligned, stamp = preloaded
                use_preloaded = (store.manifest_stamp(folder) == stamp)
            take_index = (preloaded_take_index if (use_preloaded and preloaded_take_index is not None)
                          else stacks.TakeIndex(folder, cancelled=cancelled))
            if not use_preloaded:
                manifest = store.load_manifest(folder)
                store.align(manifest, [box.id for box in parsed.boxes])
                entries = {entry["index"]: entry for entry in manifest["segments"]}
                stale_cache = {}
                is_done, reasons = status_test(parsed, folder, entries, known, context, stale_cache=stale_cache,
                                               manifest=manifest, take_index=take_index)
            status = _status(name, folder, parsed, manifest, is_done, reasons, materialize=False,
                             managed_owner=managed_owner, known=bridge_known, stale_cache=stale_cache,
                             cancelled=cancelled, _lock_held=True, materialize_video=False,
                             include_cached_videos=include_cached_videos, background_video=background_video,
                             pin_target_audio=pin_audio, take_index=take_index)
        return _finish_status_timed_text(status, parsed, context)

    # Optimistic shared read-lock path for materializing status when nothing needs writing/building.
    need_write = False
    with continuity.sequence_read_lock(folder):
        _check_cancelled(cancelled)
        use_preloaded = False
        if preloaded is not None:
            manifest, is_done, reasons, stale_cache, aligned, stamp = preloaded
            use_preloaded = (store.manifest_stamp(folder) == stamp)
        take_index = (preloaded_take_index if (use_preloaded and preloaded_take_index is not None)
                      else stacks.TakeIndex(folder, cancelled=cancelled))
        if not use_preloaded:
            manifest = store.load_manifest(folder)
            aligned = store.align(manifest, [box.id for box in parsed.boxes])
            entries = {entry["index"]: entry for entry in manifest["segments"]}
            stale_cache = {}
            is_done, reasons = status_test(parsed, folder, entries, known, context, stale_cache=stale_cache,
                                           manifest=manifest, take_index=take_index)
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
        write_take_index = stacks.TakeIndex(folder, cancelled=cancelled)
        is_done, reasons = status_test(parsed, folder, entries, known, context, stale_cache=stale_cache,
                                       manifest=manifest, take_index=write_take_index)
        status = _status(name, folder, parsed, manifest, is_done, reasons, materialize=materialize,
                         managed_owner=managed_owner, known=bridge_known, stale_cache=stale_cache,
                         cancelled=cancelled, _lock_held=True, materialize_video=do_video,
                         include_cached_videos=include_cached_videos, background_video=background_video,
                         pin_target_audio=pin_audio, take_index=write_take_index)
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


def _track_inserting_bridges(parsed, manifest, active_bridge_ids):
    """Return validated, non-occluded inserting bridge IDs for multi-track spans and subtitles."""
    if (
        (parsed.tracks is not None or rules.has_disabled_clips(parsed))
        and hasattr(track_output, "_active_inserting_bridges")
        and hasattr(track_output, "_entries")
    ):
        t_entries = track_output._entries(manifest) if isinstance(manifest, dict) and "segments" in manifest else {}
        return track_output._active_inserting_bridges(parsed, t_entries, active_bridges=active_bridge_ids)
    return active_bridge_ids


def _range_scope(parsed, manifest, spliced, replaced, in_frame, out_frame):
    """Compute `(total_frames, box_indices, range_spliced, range_replaced)` overlapping `[in_frame, out_frame)`."""
    box_idx_by_id = {box.id: idx for idx, box in enumerate(parsed.boxes)}
    if parsed.tracks is not None or rules.has_disabled_clips(parsed):
        from . import tracks as _tracks
        active_bridge_ids = {e["box"] for e in spliced}
        span_bridges = _track_inserting_bridges(parsed, manifest, active_bridge_ids)
        spans = _tracks.output_spans(_tracks.document(parsed), active_bridges=span_bridges)
        total_frames = spans[-1]["outputEnd"] if spans else 0
        if out_frame > total_frames:
            return total_frames, set(), [], []
        rows = track_output.edit_list(
            parsed, manifest, loop_trim=False, active_bridges=active_bridge_ids,
            in_frame=in_frame, out_frame=out_frame,
        )
        range_boxes = set()
        used_bridges = set()
        for row in rows:
            for src in row["sources"]:
                sid = src["id"]
                if sid in box_idx_by_id:
                    range_boxes.add(box_idx_by_id[sid])
                elif isinstance(sid, str) and sid.startswith("bridge:"):
                    used_bridges.add(sid.removeprefix("bridge:"))
            snd = row.get("sound")
            if snd in box_idx_by_id:
                range_boxes.add(box_idx_by_id[snd])
            elif isinstance(snd, str) and snd.startswith("bridge:"):
                used_bridges.add(snd.removeprefix("bridge:"))
            if row.get("bridgeId"):
                used_bridges.add(row["bridgeId"])
        range_spliced = [e for e in spliced if e.get("box") in used_bridges]
        return total_frames, range_boxes, range_spliced, []

    inserting = {e["box"]: e for e in spliced if (e.get("timeline") or {}).get("mode", "insert") != "edit"}
    editing = {e["box"]: e for e in spliced if (e.get("timeline") or {}).get("mode") == "edit"}
    replaced_map = {e["box"]: e for e in replaced}
    box_spans = {}
    cursor = 0
    range_boxes = set()
    used_spliced_ids = set()
    used_replaced_ids = set()
    for idx, box in enumerate(parsed.boxes):
        bid = box.id
        if bid in inserting:
            b_len = store.played_frames(inserting[bid])
            if cursor < out_frame and cursor + b_len > in_frame:
                used_spliced_ids.add(bid)
            cursor += b_len
        vis = rules.visible_frames(parsed, idx)
        box_spans[idx] = (cursor, cursor + vis)
        if cursor < out_frame and cursor + vis > in_frame:
            range_boxes.add(idx)
        cursor += vis
    total_frames = cursor
    if out_frame > total_frames:
        return total_frames, set(), [], []
    for bid, entry in [*editing.items(), *replaced_map.items()]:
        after_idx = box_idx_by_id.get(bid)
        if after_idx is None:
            continue
        before_idx = rules.previous_index(parsed, after_idx)
        if before_idx is None:
            continue
        cut = box_spans[after_idx][0]
        rec = entry.get("timeline") or {}
        left_n = int(rec.get("left") or 0)
        right_n = int(rec.get("right") or 0)
        if cut - left_n < out_frame and cut + right_n > in_frame:
            range_boxes.add(before_idx)
            range_boxes.add(after_idx)
            if bid in editing:
                used_spliced_ids.add(bid)
            if bid in replaced_map:
                used_replaced_ids.add(bid)
    range_spliced = [e for e in spliced if e.get("box") in used_spliced_ids]
    range_replaced = [e for e in replaced if e.get("box") in used_replaced_ids]
    return total_frames, range_boxes, range_spliced, range_replaced


def _single_track_range_inputs(
    folder, parsed, view, count, spliced, replaced, in_frame, out_frame,
    *, total_frames=None, range_boxes=None, range_spliced=None, range_replaced=None,
):
    """Build `(joined, use_spliced, use_replaced)` for a single-track range export.

    Includes all clips/bridges overlapping `[in_frame, out_frame)`, plus any rendered neighbor
    clips/bridges inside the bounded padded audio window `[pad_in, pad_out)` whose media files
    exist on disk so `_plan_full_video` can assemble cross-boundary J/L audio without blocking
    on unrendered out-of-range neighbors.
    """
    if range_boxes is None:
        total_frames, range_boxes, range_spliced, range_replaced = _range_scope(
            parsed, view, spliced, replaced, in_frame, out_frame
        )
    wanted_indices = {i + 1 for i in range_boxes}
    from . import cut_transitions as _ct
    audio_pad_fn = getattr(_ct, "audio_range_pad", None)
    audio_pad = audio_pad_fn(getattr(parsed, "cut_transitions", None)) if callable(audio_pad_fn) else 0
    visual_pad_fn = getattr(_ct, "visual_range_pad", None)
    visual_pad = visual_pad_fn(getattr(parsed, "cut_transitions", None)) if callable(visual_pad_fn) else 0
    if (audio_pad > 0 or visual_pad > 0) and total_frames:
        a_in, a_out = (
            _ct.padded_audio_range(in_frame, out_frame, total_frames, pad=audio_pad)
            if audio_pad > 0
            else (in_frame, out_frame)
        )
        v_in, v_out = (
            _ct.padded_visual_range(in_frame, out_frame, total_frames, pad=visual_pad)
            if visual_pad > 0
            else (in_frame, out_frame)
        )
        pad_in = min(a_in, v_in)
        pad_out = max(a_out, v_out)
        _, pad_boxes, pad_spliced, pad_replaced = _range_scope(
            parsed, view, spliced, replaced, pad_in, pad_out
        )
        pad_only_indices = {i + 1 for i in pad_boxes} - wanted_indices

        def _entry_media_present(entry):
            if not isinstance(entry, dict) or not isinstance(entry.get("video"), dict):
                return False
            video_file = entry["video"].get("file")
            if not video_file or not os.path.isfile(os.path.join(folder, video_file)):
                return False
            if entry.get("audio_sample_rate"):
                stem = entry.get("stem")
                if not stem or not os.path.isfile(os.path.join(folder, stem + ".safetensors")):
                    return False
            return True

        segments = [
            e for e in store.placed(view, count)
            if e["index"] in wanted_indices or (e["index"] in pad_only_indices and _entry_media_present(e))
        ]
        range_spliced_ids = {id(e) for e in range_spliced}
        use_spliced = [
            e for e in pad_spliced
            if id(e) in range_spliced_ids or _entry_media_present(e)
        ]
        range_replaced_ids = {id(e) for e in range_replaced}
        use_replaced = [
            e for e in pad_replaced
            if id(e) in range_replaced_ids or _entry_media_present(e)
        ]
    else:
        segments = [e for e in store.placed(view, count) if e["index"] in wanted_indices]
        use_spliced, use_replaced = range_spliced, range_replaced
    return {**view, "segments": segments}, use_spliced, use_replaced


def expected_video_export(body, manifest, delivery_spec):
    """Return `(track_mode, [(manifest_key, expected_fingerprint), ...])` for a video export request."""
    quality = body.get("quality", "draft")
    parsed, folder, known, context = read_request(body)
    effective_crf = delivery_spec["crf"] if delivery_spec.get("crf") is not None else FULL_VIDEO_CRF
    is_default_mp4 = bool(delivery_spec.get("is_default_mp4", True))
    in_frame = delivery_spec.get("in_frame")
    out_frame = delivery_spec.get("out_frame")
    has_range = in_frame is not None and out_frame is not None
    pin_audio = bool(known.get("pin_target_audio"))
    bridge_known = bridges.settings(
        known.get("width"), known.get("height"), context,
        known.get("carry_audio"), audio_context_frames=known.get("audio_context_frames", 0),
        trigger_words=known.get("trigger_words"),
    )
    keys = bridges.splice(parsed, bridge_known, folder=folder, manifest=manifest, pin_target_audio=pin_audio)
    spliced = bridges.spliced(folder, manifest, keys, timeline=parsed) if keys else []
    track_mode = parsed.tracks is not None or rules.has_disabled_clips(parsed)
    if track_mode:
        active_bridge_ids = {e["box"] for e in spliced}
        if not is_default_mp4:
            fp = track_output.fingerprint(
                folder, parsed, manifest, "full", effective_crf, quality=quality,
                active_bridges=active_bridge_ids, delivery=delivery_spec,
            )
            return True, [("track_delivery", fp)]
        master_fp = track_output.fingerprint(
            folder, parsed, manifest, "full", effective_crf, quality="master",
            active_bridges=active_bridge_ids, delivery=delivery_spec,
        )
        if quality == "master":
            return True, [("track_full", master_fp)]
        draft_fp = track_output.fingerprint(
            folder, parsed, manifest, "full", effective_crf, quality="draft",
            active_bridges=active_bridge_ids, delivery=delivery_spec,
        )
        return True, [("track_full", master_fp), ("track_draft", draft_fp)]

    count = len(parsed.boxes)
    has_edits = any(stacks.has_clip_edits(parsed, i) for i in range(count))
    view = manifest
    if parsed.layers or has_edits:
        view, _ = stacks.substitute(folder, parsed, manifest, count, effective_crf, partial=True, make=False)
    current_takes = replacement_candidates.takes(folder, parsed, manifest) if parsed.replacements else None
    _, replaced, _ = replacement_states(
        folder, parsed, manifest, set(range(count)), bridge_known, current_takes=current_takes,
    )
    if has_range:
        joined, use_spliced, use_replaced = _single_track_range_inputs(
            folder, parsed, view, count, spliced, replaced, in_frame, out_frame
        )
    else:
        use_spliced, use_replaced = spliced, replaced
        joined = {**view, "segments": store.placed(view, count)}
    soundtrack = audio_tracks.marked(parsed, manifest.get("reference_audio"))
    sources = audio_tracks.soundtrack_sources(soundtrack)
    loop_trim = False if has_range else rules.is_loop_trim_active(parsed)
    from . import cut_transitions as ct, subtitles as _subtitles
    ct_fp = ct.fingerprint_payload(getattr(parsed, "cut_transitions", None))
    cg_fp = sequence_mastering.grade_fingerprint(parsed)
    active_bridge_ids = {e["box"] for e in spliced if isinstance(e, dict) and e.get("box")}
    delivery_spec = _subtitles.attach_subtitle_digest(
        delivery_spec, parsed, active_bridges=active_bridge_ids
    )
    delivery_spec = media.attach_reframing_digest(delivery_spec, parsed)
    dkey = media.delivery_fingerprint_key(delivery_spec)
    if not is_default_mp4:
        fp = store.full_video_fingerprint(
            folder, joined, [*use_spliced, *use_replaced], sources,
            blend_seams=(quality == "master"), loop_trim=loop_trim,
            cut_transitions=ct_fp, delivery_key=dkey, color_grade_hash=cg_fp,
        )
        return False, [("delivery_video", fp)]
    master_fp = store.full_video_fingerprint(
        folder, joined, [*use_spliced, *use_replaced], sources,
        blend_seams=True, loop_trim=loop_trim, cut_transitions=ct_fp, color_grade_hash=cg_fp,
    )
    if quality == "master":
        return False, [("full_video", master_fp)]
    draft_fp = store.full_video_fingerprint(
        folder, joined, [*use_spliced, *use_replaced], sources,
        blend_seams=False, loop_trim=loop_trim, cut_transitions=ct_fp, color_grade_hash=cg_fp,
    )
    return False, [("full_video", master_fp), ("draft_video", draft_fp)]


def _make_check_cancel(build_cancel):
    """Build a cooperative zero-arg cancel callback from an Event or callable, or None."""
    if build_cancel is None:
        return None
    if callable(build_cancel):
        return build_cancel
    return lambda: _check_cancelled(build_cancel)


def request_video_build(body, *, managed_owner=None, cancelled=None, build_cancel=None, unique_filename=False):
    """Explicitly trigger an on-demand background build of the draft preview, video so far, partial video, master,
    or custom mezzanine/delivery export.

    `cancelled` is used for synchronous HTTP request disconnect checks only and is intentionally NOT forwarded
    into background encode threads. Pass `build_cancel` (a `threading.Event` or zero-arg cancel callback) to
    enable cooperative cancellation of background encodes (e.g. from the delivery render queue).
    """
    if not isinstance(body, dict):
        return {"ok": False, "error": "H3 Timeline: the video build request must be a JSON object"}
    quality = body.get("quality", "draft")
    if quality not in ("draft", "master"):
        return {"ok": False, "error": "H3 Timeline: quality must be 'draft' or 'master'"}
    build_check_cancel = _make_check_cancel(build_cancel)
    try:
        from . import delivery as _delivery, sequence_mastering, subtitles as _subtitles
        mastering_opts = sequence_mastering.normalize_options(body)
        delivery_spec = _delivery.resolve_delivery_spec(body, default_crf=FULL_VIDEO_CRF, check_available=True)
        _check_cancelled(cancelled)
        parsed, folder, known, context = read_request(body)
        from .timeline_api.service import authorize_sequence
        authorize_sequence(body.get("name"), managed_owner, "full_video")
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}
    name = os.path.basename(folder)
    pin_audio = bool(known.get("pin_target_audio"))
    bridge_known = bridges.settings(known.get("width"), known.get("height"), context,
                                    known.get("carry_audio"), audio_context_frames=known.get('audio_context_frames', 0),
                                    trigger_words=known.get("trigger_words"))
    effective_crf = delivery_spec["crf"] if delivery_spec.get("crf") is not None else FULL_VIDEO_CRF
    is_default_mp4 = bool(delivery_spec.get("is_default_mp4", True))
    in_frame = delivery_spec.get("in_frame")
    out_frame = delivery_spec.get("out_frame")
    has_range = in_frame is not None and out_frame is not None
    range_boxes = set()
    range_spliced = []
    range_replaced = []
    build_request_key = None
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
            enabled_indices = {i for i in range(count) if not rules.clip_disabled(parsed, i)}
            enabled_missing = missing & enabled_indices
            enabled_next = next((i for i in rules.render_order(parsed) if i in enabled_indices and i not in done and i not in kept and i not in enabled_missing), None)
            complete = bool(enabled_indices) and enabled_indices.issubset(done | kept) and not enabled_missing and enabled_next is None
            track_mode = parsed.tracks is not None or rules.has_disabled_clips(parsed)
            soundtrack = audio_tracks.marked(parsed, manifest.get('reference_audio'))
            if unchecked:
                return {"ok": False, "error": unchecked}
            if has_range:
                total_frames, range_boxes, range_spliced, range_replaced = _range_scope(
                    parsed, view, spliced, replaced, in_frame, out_frame
                )
                if out_frame > total_frames:
                    return {
                        "ok": False,
                        "error": f"Export range out_frame ({out_frame}) exceeds timeline length ({total_frames} frames).",
                    }
                range_missing = enabled_missing & range_boxes
                if range_missing:
                    return {"ok": False, "error": _missing_media_error(parsed, range_missing)}
                range_unrendered = sorted(
                    i for i in range_boxes if i in enabled_indices and i not in done and i not in kept and i not in missing
                )
                if range_unrendered:
                    labels = [f"clip {i + 1} ({parsed.boxes[i].id})" for i in range_unrendered]
                    noun = "clip" if len(labels) == 1 else "clips"
                    return {
                        "ok": False,
                        "error": f"Cannot export range [{in_frame}, {out_frame}): render {noun} {', '.join(labels)} first.",
                    }
                range_waiting = (
                    stacks.waiting(folder, parsed, manifest, count, indices=range_boxes & enabled_indices)
                    if parsed.layers else []
                )
                if range_waiting:
                    return {"ok": False, "error": " ".join(range_waiting)}
            elif quality == "master" or not is_default_mp4:
                if not enabled_indices:
                    return {"ok": False, "error": "All clips are disabled."}
                if enabled_missing:
                    return {"ok": False, "error": _missing_media_error(parsed, enabled_missing)}
                if not complete:
                    return {"ok": False, "error": "Render every clip before exporting the master full video."}
                if waiting:
                    return {"ok": False, "error": " ".join(waiting)}
            build_request_key = continuity._begin_video_build_request(folder)

        # sequence_lock is released BEFORE any CPU compositing (stacks.substitute make=True) or background export spawn.
        _check_cancelled(cancelled)
        active_bridge_ids = {e["box"] for e in spliced if isinstance(e, dict) and e.get("box")}
        subtitle_bridge_ids = _track_inserting_bridges(parsed, manifest, active_bridge_ids)
        delivery_spec = _subtitles.attach_subtitle_digest(
            delivery_spec, parsed, active_bridges=subtitle_bridge_ids
        )
        delivery_spec = _delivery.attach_reframing_digest(delivery_spec, parsed)
        sync_error = ""
        if track_mode:
            mode = 'full' if (has_range or (complete and not waiting)) else ('partial' if parsed.video_slices else 'so_far')
            build_q = quality if mode == 'full' else 'draft'
            if mode == 'full' and build_q == 'draft' and is_default_mp4:
                m_rec, _, _ = track_output.ensure(folder, name, parsed, manifest, effective_crf, 'full', make=False, quality='master',
                                                  active_bridges=active_bridge_ids, mastering=mastering_opts, delivery=delivery_spec,
                                                  check_cancel=build_check_cancel)
                if m_rec is None:
                    rec, bld, note = track_output.ensure(folder, name, parsed, manifest, effective_crf, 'full', make=True, quality='draft',
                                                         active_bridges=active_bridge_ids, mastering=mastering_opts, delivery=delivery_spec,
                                                         check_cancel=build_check_cancel)
                    if rec is None and not bld and note:
                        sync_error = note
            else:
                rec, bld, note = track_output.ensure(folder, name, parsed, manifest, effective_crf, mode, make=True, quality=build_q,
                                                     active_bridges=active_bridge_ids, mastering=mastering_opts, delivery=delivery_spec,
                                                     check_cancel=build_check_cancel)
                if rec is None and not bld and note:
                    sync_error = note
        else:
            if parsed.layers or has_edits:
                view, waiting = stacks.substitute(folder, parsed, manifest, count, effective_crf, partial=True, make=True)
            if has_range or (complete and not waiting):
                if has_range:
                    joined, use_spliced, use_replaced = _single_track_range_inputs(
                        folder, parsed, view, count, spliced, replaced, in_frame, out_frame,
                        total_frames=total_frames, range_boxes=range_boxes,
                        range_spliced=range_spliced, range_replaced=range_replaced,
                    )
                else:
                    joined = {**view, "segments": store.placed(view, count)}
                    use_spliced, use_replaced = spliced, replaced
                sources = audio_tracks.soundtrack_sources(soundtrack)
                loop_trim = False if has_range else rules.is_loop_trim_active(parsed)
                from . import cut_transitions as ct
                ct_fp = ct.fingerprint_payload(getattr(parsed, "cut_transitions", None))
                cg_fp = sequence_mastering.grade_fingerprint(parsed)
                dkey = _delivery.delivery_fingerprint_key(delivery_spec)
                if is_default_mp4:
                    saved_master = store.current_full_video(folder, joined, [*use_spliced, *use_replaced], sources,
                                                            key="full_video", blend_seams=True, loop_trim=loop_trim,
                                                            mastering=mastering_opts, cut_transitions=ct_fp,
                                                            color_grade_hash=cg_fp)
                    if unique_filename and saved_master is not None and saved_master.get("file") == f"{name}{continuity.VIDEO_KINDS['full'][1]}":
                        saved_master = None
                else:
                    saved_master = store.current_full_video(folder, joined, [*use_spliced, *use_replaced], sources,
                                                            key="delivery_video", blend_seams=(quality == "master"),
                                                            loop_trim=loop_trim, mastering=mastering_opts,
                                                            cut_transitions=ct_fp, delivery_key=dkey,
                                                            color_grade_hash=cg_fp)
                if saved_master is None:
                    kind = "full" if quality == "master" else "draft"
                    saved_target = (None if (kind == "full" or not is_default_mp4) else
                                    store.current_full_video(folder, joined, [*use_spliced, *use_replaced], sources,
                                                             key="draft_video", blend_seams=False, loop_trim=loop_trim,
                                                             mastering=mastering_opts, cut_transitions=ct_fp,
                                                             color_grade_hash=cg_fp))
                    if unique_filename and saved_target is not None and saved_target.get("file") == f"{name}{continuity.VIDEO_KINDS['draft'][1]}":
                        saved_target = None
                    if saved_target is None:
                        note = continuity.rebuild_full_video(folder, name, joined, effective_crf, use_spliced, soundtrack,
                                                             managed_owner=managed_owner, replaced=use_replaced, background=True,
                                                             kind=kind, restack=restack, loop_trim=loop_trim, timeline=parsed,
                                                             mastering=mastering_opts, delivery=delivery_spec,
                                                             check_cancel=build_check_cancel,
                                                             layout_spliced=spliced if has_range else None,
                                                             unique_filename=unique_filename)
                        check_kind = kind if is_default_mp4 else "delivery"
                        if not continuity.full_video_state(folder, check_kind)["building"] and note != continuity.BUILDING and not note.startswith("Full video:"):
                            sync_error = note
            elif parsed.video_slices and manifest.get("source"):
                rec, bld, note = partial_video.start_build(folder, name, parsed, view, done | kept, soundtrack, effective_crf,
                                                           blend_seams=False, preset="veryfast", restack=restack,
                                                           mastering=mastering_opts)
                if rec is None and not bld and note:
                    sync_error = note
            else:
                sf_rec, sf_bld, sf_note = video_so_far(
                    name, folder, parsed, view, done | kept, spliced, replaced, soundtrack,
                    managed_owner, restack, make=True, mastering=mastering_opts,
                    check_cancel=build_check_cancel,
                )
                if sf_rec is None and not sf_bld and sf_note:
                    sync_error = sf_note

        if sync_error:
            return {"ok": False, "error": sync_error}
        if "_invalidate_disk_bytes_cache" in globals():
            _invalidate_disk_bytes_cache(folder)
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
    finally:
        continuity._end_video_build_request(build_request_key)


def _invalidate_disk_bytes_cache(folder):
    try:
        from . import library_service
        library_service.invalidate_disk_bytes_cache(folder)
    except Exception:
        pass


def _prune_standalone_stems(folder, name, keep_files=()):
    """Remove superseded standalone `{name}_stem_*.wav`/`.flac` files except `keep_files`."""
    prefix = f"{name}_stem_"
    keep = set(keep_files)
    try:
        entries = os.listdir(folder)
    except OSError:
        return
    for file in entries:
        if file.startswith(prefix) and file.endswith((".wav", ".flac")) and file not in keep:
            try:
                os.remove(os.path.join(folder, file))
            except OSError:
                pass


def request_export_stems(body, *, managed_owner=None, cancelled=None):
    """Export standalone lossless 24-bit WAV or FLAC audio stems (generated, soundtrack slots, combined mix)."""
    if not isinstance(body, dict):
        return {"ok": False, "error": "H3 Timeline: the stem export request must be a JSON object"}
    try:
        from . import delivery as _delivery
        spec = _delivery.resolve_delivery_spec(
            {**body, "export_stems": True},
            default_crf=FULL_VIDEO_CRF,
            check_available=True,
        )
        _check_cancelled(cancelled)
        parsed, folder, known, context = read_request(body)
        from .timeline_api.service import authorize_sequence
        authorize_sequence(body.get("name"), managed_owner, "full_video")
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}
    name = os.path.basename(folder)
    pin_audio = bool(known.get("pin_target_audio"))
    bridge_known = bridges.settings(known.get("width"), known.get("height"), context,
                                    known.get("carry_audio"), audio_context_frames=known.get('audio_context_frames', 0),
                                    trigger_words=known.get("trigger_words"))
    try:
        with continuity.sequence_read_lock(folder):
            _check_cancelled(cancelled)
            manifest = copy.deepcopy(store.load_manifest(folder))
            store.align(manifest, [box.id for box in parsed.boxes])
            entries = {entry["index"]: entry for entry in manifest["segments"]}
            stale_cache = {}
            is_done, _reasons = status_test(parsed, folder, entries, known, context, stale_cache=stale_cache, manifest=manifest)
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
            keys = bridges.splice(parsed, bridge_known, folder=folder, manifest=manifest, pin_target_audio=pin_audio)
            spliced = bridges.spliced(folder, manifest, keys, timeline=parsed) if keys else []
            current_takes = replacement_candidates.takes(folder, parsed, manifest) if parsed.replacements else None
            _, replaced, unchecked = replacement_states(folder, parsed, manifest, done, bridge_known, current_takes=current_takes)
            has_edits = any(stacks.has_clip_edits(parsed, i) for i in range(count))
            in_frame = spec.get("in_frame")
            out_frame = spec.get("out_frame")
            has_range = in_frame is not None and out_frame is not None
            waiting = []
            if not has_range and (parsed.layers or has_edits):
                _, waiting = stacks.substitute(
                    folder, parsed, manifest, count, FULL_VIDEO_CRF, partial=False, make=False
                )
            track_mode = parsed.tracks is not None or rules.has_disabled_clips(parsed)
            soundtrack = audio_tracks.marked(parsed, manifest.get('reference_audio'))
            loop_trim = False if has_range else rules.is_loop_trim_active(parsed)
            if unchecked:
                return {"ok": False, "error": unchecked}
            if has_range:
                total_frames, range_boxes, _range_spliced, _range_replaced = _range_scope(
                    parsed, manifest, spliced, replaced, in_frame, out_frame
                )
                if out_frame > total_frames:
                    return {
                        "ok": False,
                        "error": f"Export range out_frame ({out_frame}) exceeds timeline length ({total_frames} frames).",
                    }
                if parsed.layers:
                    waiting = stacks.waiting(folder, parsed, manifest, count, indices=range_boxes)
                else:
                    waiting = []
            if waiting:
                return {"ok": False, "error": " ".join(waiting)}

        # Run stacks.substitute(..., make=True) and audio encoding outside sequence_lock
        _check_cancelled(cancelled)
        loudness_report = {}
        if track_mode:
            active_bridge_ids = {e["box"] for e in spliced}
            final_audio, gen_audio, slot_audios = track_output.assemble_audio(
                folder,
                name,
                parsed,
                manifest,
                FULL_VIDEO_CRF,
                mode="full",
                active_bridges=active_bridge_ids,
                delivery=spec,
                loudness_report=loudness_report,
            )
        else:
            view = manifest
            if parsed.layers or has_edits:
                view, waiting = stacks.substitute(
                    folder, parsed, manifest, count, FULL_VIDEO_CRF, partial=has_range, make=True
                )
                if not has_range and waiting:
                    return {"ok": False, "error": " ".join(waiting)}
            joined = {**view, "segments": store.placed(view, count)}
            if has_range:
                virtual_parts = continuity._virtual_parts_for_range(
                    joined, spliced, replaced, timeline=parsed
                )
                ordered = continuity._slice_parts_to_range(virtual_parts, in_frame, out_frame)
                movie_offset = continuity._leading_movie_frames(virtual_parts, in_frame)
                from . import cut_transitions as _ct
                audio_pad = _ct.audio_range_pad(getattr(parsed, "cut_transitions", None))
                if audio_pad > 0:
                    total_vframes = sum(p[2] for p in virtual_parts)
                    pad_in, pad_out = _ct.padded_audio_range(in_frame, out_frame, total_vframes, pad=audio_pad)
                    audio_ordered = continuity._slice_parts_to_range(
                        virtual_parts, pad_in, pad_out, allow_missing=True
                    )
                    audio_trim = (in_frame - pad_in, out_frame - in_frame)
                else:
                    audio_ordered = None
                    audio_trim = None
            else:
                ordered = continuity.ordered_parts(joined, spliced, replaced, timeline=parsed, loop_trim=loop_trim)
                movie_offset = 0
                audio_ordered = None
                audio_trim = None
            parts_for_st = continuity.audio_parts(joined, ordered, timeline=parsed) if soundtrack else None
            if soundtrack and parts_for_st is not None:
                if has_range:
                    full_st_parts = continuity._virtual_audio_parts(joined, virtual_parts, timeline=parsed)
                elif len(joined["segments"]) < len(parsed.boxes):
                    full_virtual = continuity._virtual_parts_for_range(
                        joined, spliced, replaced, timeline=parsed
                    )
                    full_st_parts = continuity._virtual_audio_parts(joined, full_virtual, timeline=parsed)
                else:
                    full_st_parts = parts_for_st
                clip_spans = audio_tracks.clip_spans_on_output(
                    soundtrack,
                    full_st_parts,
                    output_offset_sec=(float(in_frame) / timing.FPS) if has_range else 0.0,
                )
            else:
                clip_spans = None
            final_audio, gen_audio, slot_audios = continuity._assemble_routed_audio(
                folder,
                soundtrack,
                parts_for_st,
                ordered,
                loop_wrap=loop_trim,
                manifest=joined,
                timeline=parsed,
                delivery=spec,
                movie_offset=movie_offset,
                loudness_report=loudness_report,
                clip_spans=clip_spans,
                audio_ordered=audio_ordered,
                audio_trim=audio_trim,
            )
        stems = _delivery.export_audio_stems(
            folder,
            name,
            generated=gen_audio,
            soundtrack_slots=slot_audios,
            mixed=final_audio,
            stem_format=spec["stem_format"],
        )
        written_files = {s["file"] for s in stems if isinstance(s, dict) and s.get("file")}
        _prune_standalone_stems(folder, name, keep_files=written_files)
        if "_invalidate_disk_bytes_cache" in globals():
            _invalidate_disk_bytes_cache(folder)
        items = [
            {
                **{k: v for k, v in s.items() if k != "path"},
                "view": _view(name, s["file"], str(s.get("samples", 0))),
            }
            for s in stems
        ]
        out = {
            "ok": True,
            "format": spec["stem_format"],
            "audio_routing": spec["audio_routing"],
            "stems": items,
            "in_frame": in_frame,
            "out_frame": out_frame,
        }
        if loudness_report:
            out["loudness"] = loudness_report
        return out
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}


def request_export_interchange(body, *, managed_owner=None, cancelled=None):
    """Export an editable NLE timeline interchange file (FCPXML 1.11, CMX 3600 EDL, OTIO, or ZIP) without re-encoding video."""
    if not isinstance(body, dict):
        return {"ok": False, "error": "H3 Timeline: the interchange export request must be a JSON object"}
    try:
        from . import nle_interchange
        fmt = nle_interchange.normalize_format(body.get("format"))
        include_media = body.get("include_media", False)
        if not isinstance(include_media, bool):
            raise ValueError("H3 Interchange: include_media must be a boolean.")
        media_path_mode = str(body.get("media_path_mode") or "absolute").strip().lower()
        if media_path_mode not in ("absolute", "relative"):
            raise ValueError(f"H3 Interchange: media_path_mode must be 'absolute' or 'relative', got {media_path_mode!r}.")
        in_frame, out_frame = nle_interchange.resolve_range_bounds(
            body.get("in_frame"), body.get("out_frame")
        )
        raw_tc = body.get("start_tc_frames")
        if isinstance(raw_tc, bool):
            raise ValueError("H3 Interchange: start_tc_frames must be an integer.")
        start_tc_frames = int(raw_tc or 0)
        _check_cancelled(cancelled)
        parsed, folder, known, context = read_request(body)
        from .timeline_api.service import authorize_sequence
        authorize_sequence(body.get("name"), managed_owner, "full_video")
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}
    name = os.path.basename(folder)
    pin_audio = bool(known.get("pin_target_audio"))
    bridge_known = bridges.settings(known.get("width"), known.get("height"), context,
                                    known.get("carry_audio"), audio_context_frames=known.get('audio_context_frames', 0),
                                    trigger_words=known.get("trigger_words"))
    try:
        with continuity.sequence_read_lock(folder):
            _check_cancelled(cancelled)
            manifest = copy.deepcopy(store.load_manifest(folder))
            store.align(manifest, [box.id for box in parsed.boxes])
            keys = bridges.splice(parsed, bridge_known, folder=folder, manifest=manifest, pin_target_audio=pin_audio)
            spliced = bridges.spliced(folder, manifest, keys, timeline=parsed) if keys else []
            soundtrack = audio_tracks.marked(parsed, manifest.get('reference_audio'))
        _check_cancelled(cancelled)
        count = len(parsed.boxes)
        active_bridge_ids = {e["box"] for e in spliced} if spliced else set()
        has_range = in_frame is not None and out_frame is not None
        range_boxes = None
        if has_range:
            if parsed.tracks is not None:
                total_frames, range_boxes = nle_interchange.multitrack_range_scope(
                    parsed, manifest, active_bridge_ids, in_frame, out_frame
                )
            else:
                total_frames, range_boxes, _range_spliced, _range_replaced = _range_scope(
                    parsed, manifest, spliced, [], in_frame, out_frame
                )
            if out_frame > total_frames:
                return {
                    "ok": False,
                    "error": f"H3 Interchange: export range out_frame ({out_frame}) exceeds timeline length ({total_frames} frames).",
                }
        take_index = stacks.TakeIndex(folder, cancelled=cancelled)
        waiting = (
            stacks.waiting(folder, parsed, manifest, count, indices=range_boxes)
            if has_range
            else stacks.waiting(folder, parsed, manifest, count)
        )
        if waiting:
            return {"ok": False, "error": " ".join(waiting)}
        layers_map = getattr(parsed, "layers", None) or {}
        disabled_list = getattr(parsed, "disabled", None) or ()
        stacked_indices = set()
        candidate_indices = range_boxes if has_range else range(count)
        for i in candidate_indices:
            if i < len(disabled_list) and disabled_list[i]:
                continue
            box = parsed.boxes[i]
            if (
                bool(layers_map.get(box.id))
                or stacks._box_freeze(parsed, i) is not None
                or stacks._box_source_take(parsed, i) is not None
                or stacks._box_audio_source_take(parsed, i) is not None
            ):
                stacked_indices.add(i)
                continue
            if stacks._box_patches(parsed, i):
                resolved = stacks._resolve_base_entry(folder, parsed, manifest, i, take_index=take_index)
                main_entry = resolved[1] if resolved is not None else None
                if stacks._active_patches(folder, parsed, manifest, i, main_entry, take_index=take_index):
                    stacked_indices.add(i)
        if stacked_indices:
            stack_parsed = copy.copy(parsed)
            orig_ti = list(getattr(parsed, "trim_in", None) or ())
            orig_to = list(getattr(parsed, "trim_out", None) or ())
            orig_spd = list(getattr(parsed, "speed", None) or ())
            orig_rev = list(getattr(parsed, "reverse", None) or ())
            orig_pitch = list(getattr(parsed, "audio_pitch_preserve", None) or ())
            stack_parsed.trim_in = [
                orig_ti[i] if (i in stacked_indices and i < len(orig_ti)) else 0
                for i in range(count)
            ]
            stack_parsed.trim_out = [
                orig_to[i] if (i in stacked_indices and i < len(orig_to)) else None
                for i in range(count)
            ]
            stack_parsed.speed = [
                orig_spd[i] if (i in stacked_indices and i < len(orig_spd)) else 1.0
                for i in range(count)
            ]
            stack_parsed.reverse = [
                orig_rev[i] if (i in stacked_indices and i < len(orig_rev)) else False
                for i in range(count)
            ]
            stack_parsed.audio_pitch_preserve = [
                orig_pitch[i] if (i in stacked_indices and i < len(orig_pitch)) else True
                for i in range(count)
            ]
            sub_kwargs = {
                "partial": has_range,
                "make": True,
                "take_index": take_index,
            }
            if has_range:
                sub_kwargs["indices"] = stacked_indices
            manifest, sub_waiting = stacks.substitute(
                folder,
                stack_parsed,
                manifest,
                count,
                FULL_VIDEO_CRF,
                **sub_kwargs,
            )
            if not has_range and sub_waiting:
                return {"ok": False, "error": " ".join(sub_waiting)}
            _check_cancelled(cancelled)
        soundtrack_clips = []
        for sc in soundtrack or ():
            sc_file = sc.get("file")
            if sc_file is not None:
                sc_path = audio_tracks.file_path(sc_file)
                sc_entry = {
                    "slot": sc.get("slot"),
                    "path": sc_path,
                    "start": sc.get("start", 0.0),
                    "source_start": sc.get("source_start", 0.0),
                    "duration": sc.get("duration"),
                    "role": "music",
                }
                for key in (*audio_tracks.MIX_KEYS, "through_bridges", "windows"):
                    if key in sc:
                        sc_entry[key] = sc[key]
                soundtrack_clips.append(sc_entry)
        placed_manifest = {**manifest, "segments": store.placed(manifest, count)}
        stems_list = None
        if body.get("include_stems") and fmt in ("fcpxml", "otio", "zip"):
            # Validate range/media readiness before writing or pruning any audio stem files on disk
            nle_interchange._collect_interchange_model(
                folder,
                name,
                parsed,
                placed_manifest,
                output_fps=body.get("output_fps"),
                width=known.get("width"),
                height=known.get("height"),
                active_bridges=active_bridge_ids,
                soundtrack_clips=soundtrack_clips,
                stems=None,
                media_path_mode=media_path_mode,
                in_frame=in_frame,
                out_frame=out_frame,
            )
            stem_body = {k: v for k, v in body.items() if k not in ("in_frame", "out_frame")}
            if has_range:
                stem_body["in_frame"] = in_frame
                stem_body["out_frame"] = out_frame
            stem_res = request_export_stems(stem_body, managed_owner=managed_owner, cancelled=cancelled)
            if not stem_res.get("ok"):
                return {"ok": False, "error": stem_res.get("error", "Stem export failed.")}
            stems_list = stem_res.get("stems") or []
        result = nle_interchange.export_interchange(
            folder,
            name,
            parsed,
            placed_manifest,
            fmt=fmt,
            output_fps=body.get("output_fps"),
            width=known.get("width"),
            height=known.get("height"),
            active_bridges=active_bridge_ids,
            soundtrack_clips=soundtrack_clips,
            stems=stems_list,
            start_tc_frames=start_tc_frames,
            media_path_mode=media_path_mode,
            in_frame=in_frame,
            out_frame=out_frame,
            include_media=include_media,
        )
        if "_invalidate_disk_bytes_cache" in globals():
            _invalidate_disk_bytes_cache(folder)
        out_payload = {
            "ok": True,
            "format": result["format"],
            "version": result["version"],
            "filename": result["filename"],
            "extension": result["extension"],
            "mime_type": result["mime_type"],
            "fps": result["fps"],
            "clips": result["clips"],
            "tracks": result["tracks"],
            "transitions": result["transitions"],
            "size": result["size"],
            "in_frame": result.get("in_frame"),
            "out_frame": result.get("out_frame"),
            "view": _view(name, result["filename"], str(result["size"])),
        }
        if "bundled_media_files" in result:
            out_payload["bundled_media_files"] = result["bundled_media_files"]
        if "archive_files" in result:
            out_payload["archive_files"] = result["archive_files"]
        return out_payload
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}


def request_export_subtitles(body, *, managed_owner=None, cancelled=None):
    """Export sequence-aligned SRT or WebVTT sidecar subtitles without re-encoding video."""
    if not isinstance(body, dict):
        return {"ok": False, "error": "H3 Timeline: the subtitle export request must be a JSON object"}
    try:
        from . import subtitles as _subtitles
        fmt = _subtitles.normalize_format(body.get("format"))
        source = _subtitles.normalize_source(body.get("source"))
        include_speakers = bool(body.get("include_speakers", False))
        in_frame = body.get("in_frame")
        out_frame = body.get("out_frame")
        _check_cancelled(cancelled)
        parsed, folder, known, context = read_request(body)
        from .timeline_api.service import authorize_sequence
        authorize_sequence(body.get("name"), managed_owner, "full_video")
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}
    name = os.path.basename(folder)
    pin_audio = bool(known.get("pin_target_audio"))
    bridge_known = bridges.settings(known.get("width"), known.get("height"), context,
                                    known.get("carry_audio"), audio_context_frames=known.get('audio_context_frames', 0),
                                    trigger_words=known.get("trigger_words"))
    try:
        with continuity.sequence_read_lock(folder):
            _check_cancelled(cancelled)
            manifest = copy.deepcopy(store.load_manifest(folder))
            store.align(manifest, [box.id for box in parsed.boxes])
            keys = bridges.splice(parsed, bridge_known, folder=folder, manifest=manifest, pin_target_audio=pin_audio)
            spliced = bridges.spliced(folder, manifest, keys, timeline=parsed) if keys else []
        active_bridge_ids = {e["box"] for e in spliced if isinstance(e, dict) and e.get("box")}
        subtitle_bridge_ids = _track_inserting_bridges(parsed, manifest, active_bridge_ids)
        _check_cancelled(cancelled)
        os.makedirs(folder, exist_ok=True)
        result = _subtitles.export_subtitles(
            folder,
            name,
            parsed,
            fmt=fmt,
            source=source,
            include_speakers=include_speakers,
            in_frame=in_frame,
            out_frame=out_frame,
            active_bridges=subtitle_bridge_ids,
        )
        return {
            "ok": True,
            "format": result["format"],
            "source": result["source"],
            "filename": result["filename"],
            "extension": result["extension"],
            "mime_type": result["mime_type"],
            "cues": result["cues"],
            "size": result["size"],
            "include_speakers": result["include_speakers"],
            "in_frame": result["in_frame"],
            "out_frame": result["out_frame"],
            "view": _view(name, result["filename"], result["digest"]),
        }
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}


def request_import_subtitles(body, *, managed_owner=None, cancelled=None):
    """Parse and validate UTF-8 SRT, WebVTT, or Whisper JSON subtitles into timed_text or dialogue cues."""
    from . import subtitles as _subtitles

    return _subtitles.import_subtitles_request(
        body,
        check_cancelled=lambda: _check_cancelled(cancelled),
    )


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


def _guide_file_stamp(image, *, preview_only: bool = False):
    """Return `(resolved_path, size, mtime_ns)` for a guide still descriptor, or `(None, None, None)` if missing."""
    if not isinstance(image, dict):
        return (None, None, None)
    try:
        path = stills.file_path(image) if preview_only else shot_preview.resolve_patch_guide_path(image)
        st = os.stat(path)
        return (path, st.st_size, st.st_mtime_ns)
    except (OSError, ValueError):
        return (None, None, None)


class H3C_Timeline(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_Timeline",
            hidden=[io.Hidden.extra_pnginfo],
            display_name="H3 Timeline",
            category=continuity.CATEGORY,
            description="Draw the video as boxes, one H3 generation each, and mention the connected references in "
                        "the prompts as @image1, @video1, @video_audio1 or @audio1. Every queued run renders the next box that needs it, "
                        "or use the selected box's Generate/Regenerate button to render it alone. Saved neighbors "
                        "anchor its beginning and ending. Takes the place of H3 Sequence, the H3 Image to Video or "
                        "Reference to Video node and H3 Continue; connect segment to H3 Save Segment.",
            inputs=[
                io.Clip.Input("clip", optional=True,
                              tooltip="MiniMax H3 text encoder used to encode each clip's prompt."),
                io.Vae.Input("vae", optional=True,
                             tooltip="MiniMax H3 video VAE used for clip continuity and frame guides."),
                io.Vae.Input("audio_vae", optional=True,
                             tooltip="MiniMax H3 audio VAE for carried clip audio and @audio references. "
                                     "Without it, @audio mentions only guide the prompt."),
                io.Conditioning.Input("negative", optional=True,
                                      tooltip="Optional negative conditioning shared across clips."),
                io.String.Input("name", default="timeline",
                                tooltip="Sequence folder name under output/h3_sequences. Use a unique name per project."),
                io.Int.Input("width", default=1344, min=32, max=MAX_RESOLUTION, step=32,
                             tooltip="Output video width in pixels (multiple of 32)."),
                io.Int.Input("height", default=768, min=32, max=MAX_RESOLUTION, step=32,
                             tooltip="Output video height in pixels (multiple of 32)."),
                io.Combo.Input("context_frames", options=list(timing.CONTEXT_OPTIONS), default="39",
                               tooltip="Video frames each continuing clip carries from the previous clip to keep motion "
                                       "and lighting continuous (22 = 0.9 s, 39 = 1.6 s, 90 = 3.75 s, 141 = 5.9 s)."),
                io.Boolean.Input("carry_audio", default=True,
                                 tooltip="Carry the matching tail of the previous clip's soundtrack into the next "
                                         "continuing clip so voices and ambience stay continuous across the join."),
                io.Combo.Input("ref_image_size", options=["match", "max"], default="match", advanced=True,
                               tooltip="How connected reference images are sized for H3: 'match' fits them to the clip "
                                       "resolution, 'max' preserves higher source detail."),
                io.String.Input("timeline", default=EMPTY_TIMELINE, multiline=True,
                                tooltip="Timeline clip sequence data managed automatically by the Studio editor."),
                io.Autogrow.Input("images", optional=True, template=io.Autogrow.TemplateNames(
                    io.Image.Input("image", lazy=True,
                                   tooltip="Optional reference image for @image mentions in clip prompts."),
                    names=IMAGE_SLOTS, min=0)),
                io.Autogrow.Input("audios", optional=True, template=io.Autogrow.TemplateNames(
                    io.Audio.Input("audio", lazy=True,
                                   tooltip="Optional reference audio for @audio mentions or locked soundtrack timing."),
                    names=AUDIO_SLOTS, min=0)),
                io.Autogrow.Input("videos", optional=True, template=io.Autogrow.TemplateNames(
                    io.Image.Input("video", lazy=True,
                                   tooltip="Optional reference video frames at 24 fps for @video mentions."),
                    names=rules.VIDEO_SLOTS, min=0)),
                io.Autogrow.Input("video_audios", optional=True, template=io.Autogrow.TemplateNames(
                    io.Audio.Input("video_audio", lazy=True,
                                   tooltip="Optional soundtrack paired with the matching @video input. "
                                           "Mention @video_audio1 to use video1's soundtrack; @audio inputs are standalone."),
                    names=rules.VIDEO_AUDIO_SLOTS, min=0)),
                StillRecipeType.Input("still_recipe", optional=True, raw_link=True, lazy=True,
                                      tooltip="Optional H3 Still Recipe used inside Studio to generate frame guides and "
                                              "cast stills. Video rendering never runs it."),
                io.Image.Input("still_image", optional=True, raw_link=True, lazy=True,
                               tooltip="Optional IMAGE output from a custom still-image workflow (with prompt and seed "
                                       "inputs) so Studio can generate stills through it. Video rendering never runs it."),
                StoryType.Input("story", optional=True, lazy=True,
                                tooltip="Optional legacy H3 Story node for AI prompt writing. Video rendering never waits for it."),
                io.Int.Input('audio_context_frames', optional=True, default=0, min=0, advanced=True,
                             tooltip='How many 24 fps frames of audio to carry from the previous clip. '
                                     'Set to 0 to match context_frames (capped at the video context length).'),
                io.String.Input("project_id", default="", optional=True, advanced=True,
                                tooltip="Saved Studio project ID linking this node to its project folder under "
                                        "user/__system/h3c_projects."),
                io.String.Input(
                    "text_generator",
                    optional=True,
                    force_input=True,
                    raw_link=True,
                    lazy=True,
                    tooltip="Optional ComfyUI Generate Text or LLM node for Studio Story writing and AI prompt assist. "
                            "Video rendering never runs it. Wire a generative text model (such as Qwen or Gemma) into "
                            "Generate Text rather than MiniMax H3's video CLIP.",
                ),
                io.Boolean.Input(
                    "pin_target_audio",
                    default=False,
                    optional=True,
                    advanced=True,
                    tooltip="Lock the active audio track directly as each clip's soundtrack so H3 preserves your source "
                            "audio intact and synchronizes video motion to it, instead of using the audio only as a "
                            "loose style reference.",
                ),
                io.String.Input(
                    "trigger_words",
                    default="",
                    optional=True,
                    force_input=True,
                    tooltip="Optional comma-separated LoRA trigger words (for example from Lora Loader (LoraManager), "
                            "TriggerWord Toggle, or a text node). Injected onto the style line before [Shot 1] "
                            "(or right after [Shot 1] when no separate style line exists) without modifying saved "
                            "Timeline JSON.",
                ),
            ],
            outputs=[
                io.Conditioning.Output(display_name="positive"),
                io.Conditioning.Output(display_name="negative"),
                io.Latent.Output(display_name="latent"),
                continuity.SegmentType.Output(display_name="segment"),
                io.Int.Output(display_name="seed"),
                io.String.Output(display_name="prompt"),
                io.String.Output(display_name="info"),
            ],
        )

    @classmethod
    def fingerprint_inputs(cls, name=None, **kwargs):
        if not isinstance(name, str) or "timeline" not in kwargs or kwargs.get("timeline") is None:
            return float("nan")
        raw_tl = kwargs.get("timeline")
        if isinstance(raw_tl, str) and "render_continuous_export" in raw_tl:
            try:
                loaded_tl = json.loads(raw_tl or "{}")
                if isinstance(loaded_tl, dict) and loaded_tl.get("render_continuous_export"):
                    return float("nan")
            except ValueError:
                pass
        def _compute():
            folder = store.sequence_dir(continuity.sequences_root(), name)
            parsed = rules.parse(kwargs.get("timeline") or EMPTY_TIMELINE)
            reference_replacements.refmods(parsed)
            refmods.resolve(parsed)
            value = (store.manifest_fingerprint(folder), [ref.get("stamp") for ref in parsed.refmods])
            sources = {source + 1 for index in range(len(parsed.boxes)) for source, _, _ in rules.memory_sources(parsed, index)}
            if any(box.memory == "framepack" for box in parsed.boxes):
                from . import framepack_memory
                for index, box in enumerate(parsed.boxes):
                    if box.memory == "framepack":
                        sources.update(src + 1 for src in framepack_memory.potential_sources(parsed, index))
            if sources:
                entries = {entry["index"]: entry for entry in saved_manifest(folder, parsed)["segments"]}
                stamps = []
                for index in sorted(sources):
                    entry = entries.get(index)
                    if entry and (store.has_segment_latents(folder, entry) or store.has_segment_media(folder, entry)):
                        stamps.append((index, *store.latent_stamp(folder, entry)))
                    else:
                        stamps.append((index, None))
                value += (stamps,)
            if parsed.audio_clips:
                value += (audio_tracks.fingerprint(parsed),)
            if parsed.pictures:
                value += (studio_pictures.fingerprint(parsed),)
            if parsed.reference_replacements:
                value += (reference_replacements.fingerprint(parsed),)
            patch_mask_stamps = []
            patch_guide_stamps = []
            for box_index, box_patches in enumerate(parsed.patches):
                for patch in box_patches:
                    if not isinstance(patch, dict):
                        continue
                    patch_id = patch.get("id")
                    spatial_mask = patch.get("spatial_mask")
                    if isinstance(spatial_mask, dict):
                        patch_mask_stamps.append((box_index, patch_id, stacks._spatial_mask_stamp(spatial_mask)))
                    raw_guides = patch.get("keyframe_guides")
                    stamped_guide_images = []
                    if isinstance(raw_guides, list):
                        for entry in raw_guides:
                            if not isinstance(entry, dict):
                                continue
                            img = entry.get("image")
                            if isinstance(img, dict):
                                stamped_guide_images.append(img)
                                patch_guide_stamps.append((box_index, patch_id, entry.get("frame"), _guide_file_stamp(img)))
                    legacy_img = patch.get("keyframe_image")
                    if isinstance(legacy_img, dict) and legacy_img not in stamped_guide_images:
                        patch_guide_stamps.append((box_index, patch_id, patch.get("guide_frame"), _guide_file_stamp(legacy_img)))
            if patch_mask_stamps:
                value += (("patch_masks", patch_mask_stamps),)
            if patch_guide_stamps:
                value += (("patch_guides", patch_guide_stamps),)
            if any(box.previews for box in parsed.boxes):
                guide_context = int(kwargs.get("context_frames", 39))
                frame_guide_stamps = []
                for index in range(len(parsed.boxes)):
                    for frame, image in rules.frame_guides(parsed, index, guide_context):
                        frame_guide_stamps.append((index, frame, _guide_file_stamp(image, preview_only=True)))
                if frame_guide_stamps:
                    value += (("frame_guides", frame_guide_stamps),)
            lora_stamps = []
            seen_loras = set()
            for box in parsed.boxes:
                for override in rules.active_lora_overrides(box.lora_overrides):
                    lora_name = override["name"]
                    if lora_name in seen_loras:
                        continue
                    seen_loras.add(lora_name)
                    lora_stamps.append((lora_name, disk_cache.weight_fingerprint(lora_name, ("loras",))))
            if lora_stamps:
                value += (("clip_loras", lora_stamps),)
            vae_in = kwargs.get("vae")
            if _is_calibrated_vae_wrapper(vae_in):
                if parsed.vae_calibrator_strength > 0.0:
                    eff_strength = parsed.vae_calibrator_strength
                else:
                    raw_in_strength = getattr(vae_in, "strength", 0.0)
                    if isinstance(raw_in_strength, bool):
                        return float("nan")
                    eff_strength = float(raw_in_strength or 0.0)
                    if not math.isfinite(eff_strength):
                        return float("nan")
                if eff_strength > 0.0:
                    in_offset = int(getattr(vae_in, "abs_offset", 0) or 0)
                    w_path = getattr(vae_in, "weight_path", None)
                    w_name = getattr(vae_in, "weight_name", None)
                    if w_path is not None:
                        w_path_str = str(w_path)
                        w_label = str(w_name) if w_name is not None else os.path.basename(w_path_str)
                        w_fp = disk_cache.weight_fingerprint_for_path(w_path)
                        cal_fp = ("vae_calibrator_wired", w_label, w_path_str, w_fp, eff_strength, in_offset)
                    elif getattr(vae_in, "_calibrator", None) is not None:
                        cal_fp = ("vae_calibrator_wired", w_name, id(vae_in._calibrator), eff_strength, in_offset)
                    else:
                        bundled_fp = disk_cache.bundled_weight_fingerprint(
                            "vae_calibrator",
                            continuity_resolution.vae_calibrator_path,
                            continuity_resolution.vae_calibrator_filename,
                            eff_strength,
                        )
                        if disk_cache._is_nan(bundled_fp):
                            return float("nan")
                        cal_fp = (bundled_fp, eff_strength, in_offset)
                    if disk_cache._is_nan(cal_fp):
                        return float("nan")
                    value += (cal_fp,)
            elif parsed.vae_calibrator_strength > 0.0:
                cal_fp = disk_cache.bundled_weight_fingerprint(
                    "vae_calibrator",
                    continuity_resolution.vae_calibrator_path,
                    continuity_resolution.vae_calibrator_filename,
                    parsed.vae_calibrator_strength,
                )
                if disk_cache._is_nan(cal_fp):
                    return float("nan")
                value += (cal_fp,)
            if rules.is_loop_enabled(parsed):
                fp_manifest = saved_manifest(folder, parsed)
                loop_info = _resolve_loop_source(
                    folder, os.path.basename(folder), parsed, fp_manifest,
                    context=int(kwargs.get("context_frames", 39)),
                )
                loop_guide = loop_info.get("guide_file") if loop_info else None
                loop_guide_stamp = _guide_file_stamp(loop_guide, preview_only=True) if loop_guide else None
                value += (("loop", loop_info["source_record"] if loop_info else None, loop_guide_stamp),)
            return (*value, voice_clips.fingerprint(parsed)) if parsed.voice_clips else value

        return validation.safe_fingerprint(_compute)

    @classmethod
    def validate_inputs(
        cls,
        name=None,
        width=None,
        height=None,
        context_frames=None,
        ref_image_size=None,
        timeline=None,
        audio_context_frames=None,
        trigger_words=None,
        **kwargs,
    ):
        checks = [
            validation.validate_dimension(width, label="width", min_value=32, max_value=MAX_RESOLUTION,
                                          multiple=32, node="H3 Timeline"),
            validation.validate_dimension(height, label="height", min_value=32, max_value=MAX_RESOLUTION,
                                          multiple=32, node="H3 Timeline"),
            validation.validate_context_frames(context_frames, timing.CONTEXT_OPTIONS, node="H3 Timeline"),
            validation.validate_choice(ref_image_size, ("match", "max"), label="ref_image_size", node="H3 Timeline"),
            validation.validate_int_range(audio_context_frames, label="audio_context_frames", min_value=0,
                                          node="H3 Timeline"),
        ]
        if trigger_words is not None and not isinstance(trigger_words, str):
            checks.append("H3 Timeline: trigger_words must be a string.")
        if name is not None:
            if not isinstance(name, str):
                checks.append("H3 Timeline: name must be a string.")
            else:
                checks.append(validation.validate_callable(store.validate_name, name))
        if timeline is not None:
            tl_err = validation.validate_timeline_json(timeline, rules.parse, node="H3 Timeline")
            checks.append(tl_err)
            if tl_err is None:
                raw = json.loads(timeline or "{}")
                if isinstance(raw, dict):
                    render_seed = raw.get("render_seed")
                    if render_seed is not None and (type(render_seed) is not int or not 0 <= render_seed <= rules.MAX_SEED):
                        checks.append(f"H3 Timeline: render_seed must be a whole number from 0 to {rules.MAX_SEED}")
                    unfreeze_ending = raw.get("unfreeze_ending", False)
                    if type(unfreeze_ending) is not bool:
                        checks.append("H3 Timeline: unfreeze_ending must be true or false")
                    elif unfreeze_ending and raw.get("render_box") is None:
                        checks.append("H3 Timeline: unfreeze_ending requires render_box")
                    elif unfreeze_ending and raw.get("rebuild_continuity") is not None:
                        checks.append("H3 Timeline: unfreeze_ending cannot be combined with rebuild_continuity")
        return validation.first_error(*checks)

    @classmethod
    def check_lazy_status(cls, timeline="{}", images=None, audios=None, videos=None, video_audios=None, **kwargs):
        if timeline is None:
            return []
        raw = None
        try:
            if isinstance(timeline, str):
                loaded_raw = json.loads(timeline or "{}")
                if isinstance(loaded_raw, dict):
                    raw = loaded_raw
        except ValueError:
            pass
        if raw is not None and (raw.get("render_flatten") is not None or raw.get("render_continuous_export")):
            return []
        parsed = rules.parse(timeline)
        disabled = parsed.disabled_refs
        replacements = reference_replacements.effective(parsed)
        raw_context = kwargs.get("context_frames")
        context = 39 if raw_context is None else int(raw_context)
        if raw is not None and raw.get("render_patch") is not None:
            patch_id = raw.get("render_patch")
            found_patch = next(
                (p for box_patches in getattr(parsed, "patches", ()) for p in box_patches if p.get("id") == patch_id),
                None,
            )
            if found_patch is None:
                return []
            if found_patch.get("kind") == "audio_patch":
                if (found_patch.get("audio_mode") or "mute") in ("mute", "duck"):
                    return []
                mentioned = {name for kind, name in rules.mentions(found_patch.get("prompt") or "") if kind == "audio"}
                pools = (audios,)
            else:
                mentioned = {name for _, name in rules.mentions(found_patch.get("prompt") or "")}
                mentioned |= {
                    name.replace("video_audio", "video")
                    for name in list(mentioned)
                    if name.startswith("video_audio")
                }
                pools = (images, audios, videos, video_audios)
            required = {
                reference_replacements.origin(slot, replacements).get("source")
                for slot in mentioned
                if slot in replacements and not rules.reference_disabled(slot, disabled)
            }
            return [
                key
                for pool in pools
                if isinstance(pool, dict)
                for slot, (value, key) in pool.items()
                if value is None and (
                    slot in required
                    or (slot in mentioned and slot not in replacements and not rules.reference_disabled(slot, disabled))
                )
            ]
        slots = [rules.box_slots(parsed, index, context) for index in range(len(parsed.boxes))]
        used = {name for item in slots for name in (*item.references, *item.audios, item.first, item.last) if name}
        overridden = {name for index, box in enumerate(parsed.boxes)
                      for name, effective in ((box.first if rules.is_fresh(parsed, index) else "", slots[index].first),
                                              (box.last, slots[index].last)) if name and not effective}
        required = {reference_replacements.origin(slot, replacements).get('source') for slot in replacements
                    if not rules.reference_disabled(slot, disabled)}
        unused_endpoints = overridden - used - required
        # Empty autogrow groups arrive as ({}, group_name); populated groups map slots to (value, key).
        # Never request the Story, text_generator, or still recipe links, or disabled reference branches.
        return [key for pool in (images, audios, videos, video_audios) if isinstance(pool, dict)
                for slot, (value, key) in pool.items()
                if value is None and slot not in unused_endpoints and (slot in required or (slot not in replacements
                                      and not rules.reference_disabled(slot, disabled)))]

    @classmethod
    def execute(cls, clip=None, vae=None, name="h3_story", width=1024, height=576, context_frames=39, carry_audio=True, ref_image_size="match", timeline="{}",
                audio_vae=None, images=None, audios=None, negative=None, story=None, videos=None, video_audios=None, still_recipe=None, audio_context_frames=0, still_image=None, project_id="", text_generator=None, pin_target_audio=False, trigger_words="") -> io.NodeOutput:
        from .timeline_api import service as _tl_service
        _seq_owner = getattr(_tl_service, "sequence_owner", lambda _c: None)
        owner_job = _tl_service.authorize_sequence(name, _seq_owner(cls), "conditioning")
        norm_triggers = rules.normalize_trigger_words(trigger_words)
        parsed = rules.parse(timeline)
        raw_vae = _unwrap_vae(vae)
        _cal_vae_cache = None

        def _resolve_cal_vae():
            nonlocal _cal_vae_cache
            if _cal_vae_cache is not None:
                return _cal_vae_cache
            if raw_vae is None:
                _cal_vae_cache = None
                return _cal_vae_cache
            if _is_calibrated_vae_wrapper(vae):
                in_strength = float(getattr(vae, "strength", 0.0) or 0.0)
                in_offset = int(getattr(vae, "abs_offset", 0) or 0)
                in_calibrator = getattr(vae, "_calibrator", None)
                in_weight_path = getattr(vae, "weight_path", None)
                in_weight_name = getattr(vae, "weight_name", None)
                if parsed.vae_calibrator_strength <= 0.0:
                    _cal_vae_cache = vae if in_strength > 0.0 else raw_vae
                    return _cal_vae_cache
                if in_calibrator is not None:
                    if in_strength == parsed.vae_calibrator_strength and vae._vae is raw_vae:
                        _cal_vae_cache = vae
                        return _cal_vae_cache
                    import sys as _sys
                    lc_mod = _sys.modules.get("h3_continuity.learned_continuity")
                    if lc_mod is None:
                        from . import learned_continuity as lc_mod
                    _cal_vae_cache = lc_mod.CalibratedVAEWrapper(
                        raw_vae,
                        in_calibrator,
                        strength=parsed.vae_calibrator_strength,
                        abs_offset=in_offset,
                        weight_path=in_weight_path,
                        weight_name=in_weight_name,
                    )
                    return _cal_vae_cache
                import sys as _sys
                lc_mod = _sys.modules.get("h3_continuity.learned_continuity")
                if lc_mod is None:
                    from . import learned_continuity as lc_mod
                _cal_vae_cache = lc_mod.wrap_vae_with_calibrator(
                    raw_vae,
                    strength=parsed.vae_calibrator_strength,
                    abs_offset=in_offset,
                    path=in_weight_path,
                )
                return _cal_vae_cache
            if parsed.vae_calibrator_strength <= 0.0:
                _cal_vae_cache = raw_vae
                return _cal_vae_cache
            import sys as _sys
            lc_mod = _sys.modules.get("h3_continuity.learned_continuity")
            if lc_mod is None:
                from . import learned_continuity as lc_mod
            _cal_vae_cache = lc_mod.wrap_vae_with_calibrator(
                raw_vae, strength=parsed.vae_calibrator_strength
            )
            return _cal_vae_cache
        raw_timeline = json.loads(timeline or "{}")
        if not isinstance(raw_timeline, dict):
            raw_timeline = {}
        render_flatten = raw_timeline.get("render_flatten")
        render_continuous_export = raw_timeline.get("render_continuous_export")
        render_patch = raw_timeline.get("render_patch")
        render_seed = raw_timeline.get("render_seed")
        if render_seed is not None and (type(render_seed) is not int or not 0 <= render_seed <= rules.MAX_SEED):
            raise ValueError(f"H3 Timeline: render_seed must be a whole number from 0 to {rules.MAX_SEED}")
        defer_full_video = bool(raw_timeline.get("defer_full_video", False))
        unfreeze_ending = raw_timeline.get("unfreeze_ending", False)
        receipt = raw_timeline.get("rebuild_continuity")
        if type(unfreeze_ending) is not bool:
            raise ValueError("H3 Timeline: unfreeze_ending must be true or false")
        if unfreeze_ending and parsed.render_box is None:
            raise ValueError("H3 Timeline: unfreeze_ending requires render_box")
        if unfreeze_ending and receipt is not None:
            raise ValueError("H3 Timeline: unfreeze_ending cannot be combined with rebuild_continuity")
        if render_continuous_export:
            if raw_vae is None:
                raise ValueError("H3 Timeline: Continuous Export requires an H3 VAE")
            from . import continuous_decode
            opts = render_continuous_export if isinstance(render_continuous_export, dict) else {}
            folder = store.sequence_dir(continuity.sequences_root(), name)
            seq_name = os.path.basename(folder)

            def _opt_delivery_str(key: str):
                val = opts.get(key)
                if val is None:
                    return None
                text = str(val).strip()
                return None if text.lower() in ("", "auto") else text

            def _opt_delivery_int(key: str):
                val = opts.get(key)
                if val is None or val == "":
                    return None
                if isinstance(val, str) and val.strip().lower() == "auto":
                    return None
                if isinstance(val, bool):
                    raise ValueError(f"H3 Export Continuous Latent: {key} must be a positive integer.")
                return int(val)

            opt_profile = _opt_delivery_str("profile")
            opt_codec = _opt_delivery_str("codec") or _opt_delivery_str("video_codec")
            raw_export_cal = opts.get("vae_calibrator_strength")
            if raw_export_cal not in (None, ""):
                if (isinstance(raw_export_cal, bool) or not isinstance(raw_export_cal, (int, float))
                        or not math.isfinite(float(raw_export_cal))
                        or not 0.0 <= float(raw_export_cal) <= 1.0):
                    raise ValueError(
                        "H3 Export Continuous Latent: vae_calibrator_strength must be a finite number from 0.0 to 1.0."
                    )
                if float(raw_export_cal) > 0.0:
                    _LOGGER.warning(
                        "H3 Timeline: render_continuous_export.vae_calibrator_strength=%.2f is deprecated and ignored; "
                        "VAE calibration runs strictly at encode time.",
                        float(raw_export_cal),
                    )

            def _opt_delivery_float(key: str, default=None):
                val = opts.get(key)
                if val is None or val == "":
                    return default
                if isinstance(val, bool):
                    raise ValueError(f"H3 Export Continuous Latent: {key} must be a number.")
                return float(val)

            def _opt_delivery_bool(key: str, default: bool) -> bool:
                val = opts.get(key)
                if val is None:
                    return default
                if not isinstance(val, bool):
                    raise ValueError(f"H3 Export Continuous Latent: {key} must be a boolean.")
                return val

            export_artifacts = {}
            video_path, info = continuous_decode.export_continuous_latent(
                folder,
                seq_name,
                raw_vae,
                audio_vae=audio_vae,
                crf=int(opts["crf"]) if opts.get("crf") is not None else 16,
                codec=opt_codec,
                profile=opt_profile,
                audio_normalize=str(opts["audio_normalize"]) if opts.get("audio_normalize") is not None else "raw",
                first_segment=int(opts["first_segment"]) if opts.get("first_segment") is not None else 1,
                last_segment=int(opts["last_segment"]) if opts.get("last_segment") is not None else 0,
                output_suffix=str(opts["output_suffix"]) if opts.get("output_suffix") not in (None, "") else "_continuous",
                loop_trim=_opt_delivery_bool("loop_trim", rules.is_loop_trim_active(parsed)),
                container=_opt_delivery_str("container"),
                audio_format=_opt_delivery_str("audio_format"),
                video_bitrate=_opt_delivery_int("video_bitrate"),
                audio_bitrate=_opt_delivery_int("audio_bitrate"),
                audio_routing=str(opts["audio_routing"]) if opts.get("audio_routing") not in (None, "") else "replace",
                generated_gain_db=_opt_delivery_float("generated_gain_db", 0.0),
                soundtrack_gain_db=_opt_delivery_float("soundtrack_gain_db", 0.0),
                audio_clip_protection=_opt_delivery_bool("audio_clip_protection", True),
                room_tone_matching=_opt_delivery_bool("room_tone_matching", True),
                loudness_preset=str(opts["loudness_preset"]) if opts.get("loudness_preset") not in (None, "") else "off",
                loudness_target_lufs=_opt_delivery_float("loudness_target_lufs", None),
                export_stems=_opt_delivery_bool("export_stems", False),
                stem_format=str(opts["stem_format"]) if opts.get("stem_format") not in (None, "") else "wav",
                export_subtitles=_opt_delivery_bool("export_subtitles", False),
                subtitle_format=str(opts["subtitle_format"]) if opts.get("subtitle_format") not in (None, "") else "srt",
                subtitle_source=str(opts["subtitle_source"]) if opts.get("subtitle_source") not in (None, "") else "both",
                subtitle_include_speakers=_opt_delivery_bool("subtitle_include_speakers", False),
                burn_in_captions=_opt_delivery_bool("burn_in_captions", False),
                in_frame=_opt_delivery_int("in_frame"),
                out_frame=_opt_delivery_int("out_frame"),
                timeline=parsed,
                allow_ignored_edits=_opt_delivery_bool("allow_ignored_edits", False),
                vae_calibrator_strength=0.0,
                artifacts=export_artifacts,
                check_cancel=check_interrupted,
            )
            filename = os.path.basename(video_path)
            try:
                import folder_paths
                subfolder = os.path.relpath(os.path.dirname(video_path), folder_paths.get_output_directory()).replace("\\", "/")
            except Exception:
                subfolder = f"h3_sequences/{seq_name}"
            if subfolder == ".":
                subfolder = ""
            blocked = ExecutionBlocker(None)
            payload = {
                "ok": True,
                "name": seq_name,
                "video_path": video_path,
                "info": info,
                "file": {"filename": filename, "subfolder": subfolder, "type": "output"},
            }
            if export_artifacts.get("stems"):
                payload["stems"] = [
                    {
                        "role": s["role"],
                        "format": s["format"],
                        "path": s["path"],
                        "file": {"filename": s["file"], "subfolder": subfolder, "type": "output"},
                    }
                    for s in export_artifacts["stems"]
                ]
            if export_artifacts.get("subtitles"):
                payload["subtitles"] = [
                    {
                        "format": sub["format"],
                        "source": sub.get("source"),
                        "cues": sub.get("cues"),
                        "path": sub["path"],
                        "file": {"filename": sub["file"], "subfolder": subfolder, "type": "output"},
                    }
                    for sub in export_artifacts["subtitles"]
                ]
            if export_artifacts.get("loudness"):
                payload["loudness"] = export_artifacts["loudness"]
            return io.NodeOutput(blocked, blocked, blocked, blocked, blocked, blocked, info, ui={"h3c_continuous_export": [payload]})
        if render_flatten is not None:
            if raw_vae is None:
                raise ValueError("H3 Timeline: GPU flatten requires an H3 VAE")
            reference_replacements.refmods(parsed)
            folder = store.sequence_dir(continuity.sequences_root(), name)
            name = os.path.basename(folder)
            manifest = saved_manifest(folder, parsed)
            index = next((i for i, b in enumerate(parsed.boxes) if b.id == render_flatten), None)
            if index is None:
                raise ValueError(f"H3 Timeline: render_flatten box {render_flatten!r} is not in this timeline")
            return cls.flatten(index, parsed, name, folder, manifest, width, height, int(context_frames), carry_audio,
                               ref_image_size, audio_context_frames, clip, _resolve_cal_vae(), audio_vae, negative,
                               defer_full_video=defer_full_video, pin_target_audio=bool(pin_target_audio),
                               trigger_words=norm_triggers)
        if clip is None or raw_vae is None:
            raise ValueError("H3 Timeline video generation requires an H3 CLIP and VAE")
        reference_replacements.refmods(parsed)
        if not parsed.boxes:
            raise ValueError("H3 Timeline: the timeline has no boxes; draw one in the editor")
        context = int(context_frames)
        pin_target_audio = bool(pin_target_audio)
        effective_carry_audio = False if pin_target_audio else carry_audio
        timing.effective_audio_context(context, effective_carry_audio, audio_context_frames)
        images = {key: value for key, value in (images or {}).items() if value is not None}
        audios = {key: value for key, value in (audios or {}).items() if value is not None}
        images.update({key: value for key, value in (videos or {}).items()
                       if value is not None})
        audios.update({key: value for key, value in (video_audios or {}).items()
                       if value is not None})
        audios = audio_tracks.load_sources(parsed, audios)
        if audio_vae is None and any(rules.active_audio_clips(parsed, i) for i in range(len(parsed.boxes))):
            raise ValueError("H3 Timeline: connect an audio VAE to use Timeline audio clips as H3 references")
        if audio_vae is None and parsed.voice_clips:
            for index in range(len(parsed.boxes)):
                sent = voice_clips.used(parsed, index)
                if sent:
                    raise ValueError(f"H3 Timeline: box {index + 1} sends {voice_clips.title(parsed, sent[0]['slot'])}, "
                                     "so connect an audio VAE to Timeline")
        replaced = reference_replacements.effective(parsed)
        refmods.resolve(parsed, set(images) - replaced.keys(), set(audios) - replaced.keys())
        loaded = {}
        source_audios = audios
        images, audios = reference_replacements.media(parsed, images, audios, loaded)
        folder = store.sequence_dir(continuity.sequences_root(), name)
        name = os.path.basename(folder)
        manifest = saved_manifest(folder, parsed)
        recovery = None
        scheduled_following = rules.following_index(parsed, parsed.render_box - 1) if parsed.render_box is not None else None
        scheduled_next = bool(unfreeze_ending) or bool(
            owner_job and scheduled_following is not None
            and any(attempt["unit_id"] == "box:" + parsed.boxes[scheduled_following].id
                    and attempt["state"] == "pending" for attempt in owner_job["attempts"]))
        if render_patch is None and parsed.render_box is not None and (receipt is not None or not scheduled_next):
            known = dict(width=width, height=height, context_frames=context, carry_audio=carry_audio,
                         ref_image_size=ref_image_size, audio_context_frames=audio_context_frames)
            box_id = parsed.boxes[parsed.render_box - 1].id
            with continuity.sequence_read_lock(folder):
                check = (regeneration.validate(folder, parsed, known, box_id, receipt) if receipt is not None
                         else regeneration.inspect(folder, parsed, known, box_id))
            if check["needs_rebuild"]:
                if receipt is None:
                    raise ValueError(f"H3 Timeline: {check['reason']} Regenerate this clip in the Studio and "
                                     "confirm rebuilding the affected clips.")
                recovery = dict(timeline=raw_timeline, settings=known, box=box_id, receipt=receipt)
        elif render_patch is None and parsed.render_box is None and receipt is not None:
            raise ValueError("H3 Timeline: continuity recovery requires a selected clip")
        with continuity.sequence_lock(folder):
            records = manifest.get('reference_audio', {})
            if audio_tracks.snapshot_replacements(parsed, {**source_audios, **audios}, name,
                                                  records):
                manifest['reference_audio'] = records
                store.write_manifest(folder, manifest)
        effective_images = {}
        effective_audios = {}
        hashes = {}
        plans = {}
        checked = {}
        by_index = {entry["index"]: entry for entry in manifest["segments"]}
        layer_entries = _layer_entries(manifest)
        take_index = stacks.TakeIndex(folder)
        voices = {}

        def media(target, index):
            return box_media(target, index, context, images, audios, loaded, voices)

        def refs(index):
            if index not in effective_images:
                effective_images[index], effective_audios[index] = media(parsed, index)
                hashes[index] = MediaHashes(effective_images[index], effective_audios[index])
            return effective_images[index]

        def plan(index):
            if index not in plans:
                planned = rules.plan_box(parsed, index, context, effective_carry_audio, width, height, ref_image_size,
                                         refs(index), effective_audios[index], audio_context_frames=audio_context_frames,
                                         trigger_words=norm_triggers)
                if pin_target_audio:
                    planned.settings["pin_target_audio"] = True
                plans[index] = planned
            return plans[index]

        def _has_pending_generative_extend(index, entry):
            ge_spec = rules.box_generative_extend(parsed, index)
            if ge_spec is None:
                return False
            from . import generative_extend
            ge_fp = generative_extend.spec_fingerprint(ge_spec)
            if not ge_fp:
                return False
            return (entry.get("timeline") or {}).get("generative_extend_done") != ge_fp

        def is_done(index, entry):
            if index in checked:
                return checked[index]
            if _is_imported_entry(entry):
                checked[index] = store.has_segment_media(folder, entry)
                return checked[index]
            if _has_pending_generative_extend(index, entry):
                checked[index] = False
                return False
            try:
                box = plan(index)
                memories = visual_memory.records(
                    parsed, index, folder, by_index, is_done, width, height, layer_entries,
                    manifest=manifest, take_index=take_index,
                )
            except ValueError:
                checked[index] = False
                return False
            checked[index] = (store.has_segment_latents(folder, entry)
                              and rules.segment_matches(entry, rules.layout_keys(parsed, index, context),
                                                        {**box.settings, "pin_target_audio": pin_target_audio},
                                                        hashes[index].of(box.slots))
                              and (entry.get("timeline") or {}).get("memories", []) == memories)
            if checked[index] and rules.is_loop_closing(parsed, index):
                loop_info = _resolve_loop_source(folder, name, parsed, manifest, context=context, take_index=take_index)
                saved_loop = (entry.get("timeline") or {}).get("loop_source")
                if loop_info is None or not loop_info["ready"] or saved_loop != loop_info["source_record"]:
                    checked[index] = False
                elif loop_info["source_kind"] == "slot":
                    saved_lm = (entry.get("timeline") or {}).get("loop_media")
                    try:
                        loop_img = _load_loop_target_image(
                            folder, parsed, manifest, loop_info, images, loaded, width, height, raw_vae, context=context
                        )
                        cur_lm = MediaHashes({loop_info["slot"]: loop_img}, {}).digest(loop_info["slot"])
                        if saved_lm != cur_lm:
                            checked[index] = False
                    except ValueError:
                        checked[index] = False
            return checked[index]

        def references_match(index, entry):
            try:
                box = plan(index)
            except ValueError:
                return False
            record = entry.get("timeline") or {}
            if "references" in record:
                return record["references"] == hashes[index].of(box.slots, keyframes=False)
            return ((record.get("mode") == box.slots.mode and record.get("media") == hashes[index].of(box.slots))
                    or (record.get("mode") != "ref2va" and box.slots.mode != "ref2va"))

        # Render renders the boxes without a saved take; an outdated box is rendered again only when selected.
        known = bridges.settings(width, height, context, carry_audio, audio_context_frames=audio_context_frames,
                                 trigger_words=norm_triggers)
        taken = {
            i for i in range(len(parsed.boxes))
            if i + 1 in by_index
            and not _has_pending_generative_extend(i, by_index[i + 1])
            and (
                store.has_segment_latents(folder, by_index[i + 1])
                or (_is_imported_entry(by_index[i + 1]) and store.has_segment_media(folder, by_index[i + 1]))
            )
        }
        for i in range(len(parsed.boxes)):
            if i not in taken and (stacks._box_source_take(parsed, i) is not None
                                   or stacks._box_freeze(parsed, i) is not None):
                res = stacks._resolve_base_entry(folder, parsed, manifest, i, take_index=take_index)
                if res is not None and res[1].get("video") and os.path.isfile(os.path.join(res[0], res[1]["video"]["file"])):
                    taken.add(i)
        missing = {i for i in range(len(parsed.boxes)) if rules.is_imported(parsed, i) and i not in taken}
        required_indices = rules.required_box_indices(parsed, manifest=manifest)
        required_missing = missing & required_indices
        next_index = (
            parsed.render_box - 1
            if parsed.render_box is not None
            else next(
                (i for i in rules.render_order(parsed) if i in required_indices and i not in taken and i not in required_missing),
                None,
            )
        )
        if render_patch is None and parsed.render_box is not None and next_index in missing:
            raise ValueError(
                f"H3 Timeline: clip {next_index + 1} is an imported video whose file is missing; "
                "relink the video or clear/regenerate it."
            )
        if render_patch is not None:
            if not isinstance(render_patch, str) or not render_patch.strip():
                raise ValueError("H3 Timeline: render_patch must be a nonempty patch id")
            complete = required_indices.issubset(taken) and layers_taken(folder, parsed, manifest)
            # Include all wired autogrow `videos` keys (even lazy-unevaluated None slots) so another wired video
            # can never leak into silent `@video1` aliasing.
            connected_videos = sorted(
                {k for k in (videos or {}) if k in rules.VIDEO_SLOTS}
                | {k for k in images if k in rules.VIDEO_SLOTS},
                key=rules.slot_number,
            )
            return cls.patch(
                parsed,
                render_patch,
                name=name,
                folder=folder,
                manifest=manifest,
                by_index=by_index,
                is_done=is_done,
                known=known,
                ref_image_size=ref_image_size,
                complete=complete,
                media=media,
                clip=clip,
                vae=raw_vae,
                cal_vae=_resolve_cal_vae(),
                audio_vae=audio_vae,
                negative=negative,
                connected_videos=connected_videos,
                render_seed=render_seed,
                defer_full_video=defer_full_video,
                pin_target_audio=pin_target_audio,
                trigger_words=norm_triggers,
            )
        # A clip's other videos render right after its main video, before the next box, bridges and replacements.
        if parsed.layers and parsed.render_box is None and parsed.render_bridge is None:
            box_known = dict(width=width, height=height, context_frames=context, carry_audio=carry_audio,
                             ref_image_size=ref_image_size, audio_context_frames=audio_context_frames,
                             trigger_words=norm_triggers)
            found = layers.states(folder, parsed, manifest, taken, box_known, context, next_index)
            if parsed.render_layer is not None:
                chosen = next(state for state in found if state.layer["id"] == parsed.render_layer)
                if chosen.status == "waiting" or chosen.index not in taken:
                    raise ValueError(f"H3 Timeline: {chosen.note}")
            else:
                chosen = next((state for state in found if state.status == "next"), None)
            if chosen is not None:
                complete = (required_indices.issubset(taken)
                            and layers_taken(folder, parsed, manifest, but=chosen.layer["id"]))
                return cls.layer(chosen, parsed, name, folder, manifest, by_index, is_done, box_known, known, complete,
                                 media, clip, raw_vae, audio_vae, negative,
                                 render_seed=render_seed, defer_full_video=defer_full_video,
                                 pin_target_audio=pin_target_audio, trigger_words=norm_triggers,
                                 cal_vae=_resolve_cal_vae(), take_index=take_index)
        replacing = parsed.render_bridge in {item["before"] for item in parsed.replacements}
        if (parsed.render_bridge is not None and not replacing) or (next_index is None and parsed.bridges):
            done = {i for i in range(len(parsed.boxes)) if i + 1 in by_index and is_done(i, by_index[i + 1])}
            found = bridges.states(folder, parsed, manifest, done | taken, known, pin_target_audio=pin_target_audio)
            if parsed.render_bridge is not None:
                chosen = next(state for state in found if state.bridge["before"] == parsed.render_bridge)
                if chosen.status in ("problem", "waiting") or (
                    chosen.status == "disabled" and "render box " in (chosen.note or "")
                ):
                    raise ValueError(f"H3 Timeline: {chosen.note}")
            else:
                chosen = next((state for state in found if state.status == "next"), None)
            if chosen is not None:
                complete = required_indices.issubset(taken) and layers_taken(folder, parsed, manifest)
                return cls.bridge(chosen, parsed, name, folder, manifest, by_index, is_done, known, complete,
                                  clip, raw_vae, audio_vae, ref_image_size, negative,
                                  render_seed=render_seed, defer_full_video=defer_full_video,
                                  audios={**source_audios, **audios}, pin_target_audio=pin_target_audio,
                                  trigger_words=norm_triggers, cal_vae=_resolve_cal_vae())
        if replacing or (next_index is None and parsed.replacements):
            done = {i for i in range(len(parsed.boxes)) if i + 1 in by_index and is_done(i, by_index[i + 1])}
            found = replacement_candidates.states(folder, parsed, manifest, done, known, context)
            if replacing:
                chosen = next(state for state in found if state.bridge["before"] == parsed.render_bridge)
                if chosen.status in ("unavailable", "problem", "waiting", "review"):
                    raise ValueError(f"H3 Timeline: the replacement before box {chosen.index + 1}: {chosen.note}")
            else:
                chosen = next((state for state in found if state.status == "next"), None)
            if chosen is not None:
                return cls.replace(chosen, parsed, name, folder, manifest, by_index, is_done, known,
                                   clip, raw_vae, audio_vae, ref_image_size, negative,
                                   pin_target_audio=pin_target_audio, trigger_words=norm_triggers,
                                   cal_vae=_resolve_cal_vae())
        if next_index is None:
            finish_kw = {}
            if required_missing:
                finish_kw["missing"] = required_missing
            if pin_target_audio:
                finish_kw["pin_target_audio"] = True
            return cls.finish(name, folder, parsed, manifest, is_done, known, **finish_kw)
        if parsed.render_box is None:
            auto_following = rules.following_index(parsed, next_index)
            auto_ignored_disabled = (
                auto_following is not None
                and rules.clip_disabled(parsed, auto_following)
                and auto_following not in required_indices
            )
            if (
                auto_following is not None
                and not auto_ignored_disabled
                and not rules.is_fresh(parsed, auto_following)
                and by_index.get(auto_following + 1) is not None
                and regeneration._pending_tail_extend(parsed, next_index, by_index.get(next_index + 1)) is not None
            ):
                auto_scheduled_next = bool(
                    owner_job
                    and any(
                        attempt["unit_id"] == "box:" + parsed.boxes[auto_following].id
                        and attempt["state"] == "pending"
                        for attempt in owner_job["attempts"]
                    )
                )
                if not auto_scheduled_next:
                    raise ValueError(
                        f"H3 Timeline: {regeneration._tail_extend_reason(next_index, auto_following)} "
                        "Regenerate this clip in the Studio and confirm rebuilding the affected clips."
                    )
        if parsed.video_slices and parsed.video_slices[0] in images:
            partial_video.keep_source(folder, name, parsed.video_slices[0], images, audios, width, height,
                                      MediaHashes(images, audios).digest)
        box = plan(next_index)
        conflict = rules.carry_conflict(parsed, next_index, context)
        if conflict:
            raise ValueError(f"H3 Timeline: {conflict}")
        previous_index = rules.previous_index(parsed,next_index)
        previous = by_index.get(previous_index+1) if previous_index is not None else None
        video = audio = tail_guide = None
        carried_tail_digest = None
        prev_resolved = None
        prev_is_imported = False
        if not box.fresh:
            if previous_index is not None and (
                stacks._box_source_take(parsed, previous_index) is not None
                or stacks._box_freeze(parsed, previous_index) is not None
            ):
                prev_resolved = stacks._resolve_base_entry(folder, parsed, manifest, previous_index,
                                                           take_index=take_index)
                previous = prev_resolved[1] if prev_resolved is not None else None
            prev_is_imported = (
                previous is not None
                and _is_imported_entry(previous)
                and store.has_segment_media(folder, previous)
                and (previous.get("timeline") or {}).get("box") == parsed.boxes[previous_index].id
            )
            if (previous is None
                    or (prev_resolved is None and not prev_is_imported
                        and (not store.has_segment_latents(folder, previous)
                             or (previous.get("timeline") or {}).get("box") != parsed.boxes[previous_index].id))):
                raise ValueError(f"H3 Timeline: render box {next_index} first, or enable Cut on box {next_index + 1}")
            if prev_resolved is None and not prev_is_imported:
                if ((previous.get("timeline") or {}).get("guide_chain", "") != rules.guide_chain(parsed, previous_index, context)
                        or (rules.guide_chain(parsed, previous_index, context) and not is_done(previous_index, previous))):
                    raise ValueError(f"H3 Timeline: preview guides changed; render box {next_index} first to rebuild continuity")
                if (previous.get("timeline") or {}).get("plate_chain", "") != rules.plate_chain(parsed, previous_index):
                    raise ValueError(f"H3 Timeline: appearance plates changed; render box {next_index} first to rebuild continuity")
                if (previous.get("timeline") or {}).get("text_chain", "") != rules.text_chain(parsed, previous_index, context):
                    raise ValueError(f"H3 Timeline: timed text changed; render box {next_index} first to rebuild continuity")
                if rules.memory_sources(parsed, previous_index) and not is_done(previous_index, previous):
                    raise ValueError(f"H3 Timeline: visual memory changed; render box {next_index} first to rebuild continuity")
                if not references_match(previous_index, previous):
                    raise ValueError(f"H3 Timeline: references changed; render box {next_index} first, "
                                     f"or enable Cut on box {next_index + 1}")
            video, audio, tail_guide = _resolve_tail_carry(
                folder, parsed, previous_index, previous if prev_resolved is None else None,
                context, effective_carry_audio, _resolve_cal_vae(), audio_vae, width=width, height=height,
            )
            carried_tail_digest = _tail_carry_digest(
                folder, parsed, previous_index, previous if prev_resolved is None else None,
                manifest, context, carried_audio=effective_carry_audio, take_index=take_index,
            )
        intact_base_carry = False
        if (
            previous is not None
            and video is not None
            and previous_index is not None
            and prev_resolved is None
            and not prev_is_imported
            and timing.frames_for_tokens(video.shape[2]) == int(previous.get("frames") or 0)
            and stacks.clip_edits_preserve_audio_tail(
                parsed,
                previous_index,
                context,
                expected_played_frames=store.played_frames(previous),
            )
        ):
            trim_in, trim_end, _ = stacks._box_trim(parsed, previous_index)
            tail_start_clip = max(trim_in, trim_end - context)
            if not _layers_affect_tail(
                parsed, previous_index, tail_start_clip, trim_end, carry_audio=effective_carry_audio
            ):
                intact_base_carry = True
        cum_frames = (
            store.scene_cumulative_frames(manifest, previous)
            if intact_base_carry
            else 0
        )
        sequence = continuity.SequenceRef(
            name, folder, next_index + 1, previous, video, audio, cumulative_frames=cum_frames
        )
        memories = visual_memory.records(
            parsed, next_index, folder, by_index, is_done, width, height, layer_entries,
            manifest=manifest, take_index=take_index,
        )
        memory_args = {}
        prev_continuation_notes = []
        if video is not None:
            carry_tok = timing.tokens_for_frames(context) if (context >= 5 and context % 17 == 5) else int(video.shape[2])
            tail_window = max(carry_tok, min(12, int(video.shape[2])))
            tail_start = max(0, int(video.shape[2]) - tail_window)
            carried_tail_video = video[:1, :, tail_start:] if tail_start % 5 == 0 else video[:1, :, -min(carry_tok, int(video.shape[2])):]
            use_guide, guide_note = resolve_continuation_guide(
                parsed.continuation_guide, folder, previous, box_mode=box.slots.mode, carried_video=carried_tail_video
            )
            if guide_note:
                prev_continuation_notes.append(guide_note)
            if parsed.continuation_guide is not False:
                memory_args["carried_video"] = carried_tail_video
                if isinstance(previous, dict) and previous.get("exit_motion") is not None:
                    memory_args["exit_motion"] = previous.get("exit_motion")
            if use_guide:
                memory_args['continuation_image'] = (
                    tail_guide if tail_guide is not None else store.load_continuation_frame(folder, previous)
                )
                if (not stacks.has_clip_edits(parsed, previous_index)
                        and box_checks.is_post_processed_video(previous)
                        and not store.has_guide_frame(folder, previous)):
                    prev_continuation_notes.append(
                        f"Warning: box {previous_index + 1} has no saved guide_frames on a post-processed/interpolated "
                        "video; falling back to finished _last.png, which may mismatch carried latents."
                    )
        if memories:
            memory_args["memories"] = visual_memory.load(
                folder, by_index, memories, layer_entries, vae=_resolve_cal_vae(), width=width, height=height,
                manifest=manifest, take_index=take_index, timeline=parsed,
            )
            memory_args["memory_frames"] = [item.get("frames") for item in memories]
            memory_args["memory_pixels"] = visual_memory.load_pixels(
                folder, by_index, memories, layer_entries, manifest=manifest, take_index=take_index, timeline=parsed,
            )
            box.prompt = visual_memory.box_prompt(parsed, next_index, context, box, memories,
                                                  trigger_words=norm_triggers)
            sources = list(dict.fromkeys(str(item["index"]) for item in memories))
            if any("framepack_tier" in item for item in memories):
                views = "FramePack pyramid views"
            elif any(item.get("whole") for item in memories):
                views = "video references (preceding clip tail included)"
            else:
                views = "earlier 5-frame views"
            box.notes.append(f"Visual memory: {len(memories)} {views} from box{'es' if len(sources) > 1 else ''} "
                             f"{', '.join(sources)}.")
        guides = rules.frame_guides(parsed, next_index, context)
        end = box.carried + box.frames - 1
        endpoint_files = {}
        for frame, file in guides:
            if frame == 0 and box.fresh:
                endpoint_files["first"] = file
            elif frame == end:
                endpoint_files["last"] = file
        if endpoint_files:
            memory_args["endpoint_images"] = {key: shot_preview.load_image(file) for key, file in endpoint_files.items()}
        loop_source_record = None
        loop_media_hash = None
        loop_note = None
        if rules.is_loop_closing(parsed, next_index):
            loop_info = _resolve_loop_source(folder, name, parsed, manifest, context=context)
            if loop_info is None or not loop_info["ready"]:
                raise ValueError(f"H3 Timeline: {(loop_info or {}).get('reason') or 'Loop target frame is not ready.'}")
            loop_img = _load_loop_target_image(
                folder, parsed, manifest, loop_info, images, loaded, width, height, raw_vae, context=context
            )
            ep = dict(memory_args.get("endpoint_images") or {})
            ep["last"] = loop_img
            memory_args["endpoint_images"] = ep
            loop_source_record = loop_info["source_record"]
            if loop_info["source_kind"] == "slot":
                loop_media_hash = MediaHashes({loop_info["slot"]: loop_img}, {}).digest(loop_info["slot"])
            src_n = loop_info["source_box_index"] + 1
            loop_note = (
                f"Loop to start: closing frame guided to box {src_n}'s opening frame ({loop_info['source_kind']})."
            )
        pin_slot = None
        if pin_target_audio:
            box_audios = effective_audios[next_index]
            pin_slot = next(
                (clip_item["slot"] for clip_item in rules.active_audio_clips(parsed, next_index, context)
                 if clip_item["slot"] in box_audios),
                next((slot for slot in ("audio1", "audio2", "audio3") if slot in box_audios), None),
            )
            if pin_slot is None:
                raise ValueError("H3 Timeline: pin_target_audio is enabled, but no active audio input or lane covers this clip")
        active_loras = rules.active_lora_overrides(box.box.lora_overrides)
        eff_clip = continuity.apply_clip_loras_to_clip(clip, active_loras)
        ge_spec = rules.box_generative_extend(parsed, next_index)
        ge_fp = None
        ge_stitch_meta = None
        ge_active = False
        ge_played_frames = None
        ge_fallback_note = None
        prior_entry = None
        ge_dir = None
        if ge_spec is not None:
            from . import generative_extend
            ge_fp = generative_extend.spec_fingerprint(ge_spec)
            prior_entry = by_index.get(next_index + 1)
            ge_new_frames = int(ge_spec["generated_new_frames"])
            ge_prev_rendered = ge_spec.get("previous_rendered_frames")
            ge_dir_check = str(ge_spec.get("direction") or "")
            prior_played = store.played_frames(prior_entry) if prior_entry is not None else None
            prior_base_ctx_check = int(prior_entry.get("context_frames") or 0) if prior_entry is not None else 0
            expected_base_frames = (
                generative_extend.ceiling_grid_frames(prior_played, True)
                if prior_played is not None and ge_dir_check == "head" and prior_base_ctx_check > 0
                else prior_played
            )
            can_stitch_prior = (
                ge_fp is not None
                and prior_entry is not None
                and (prior_entry.get("timeline") or {}).get("box") == box.box.id
                and (prior_entry.get("timeline") or {}).get("generative_extend_done") != ge_fp
                and store.has_segment_latents(folder, prior_entry)
                and prior_entry.get("latent_width") == width
                and prior_entry.get("latent_height") == height
                and type(ge_prev_rendered) is int
                and expected_base_frames is not None
                and int(ge_prev_rendered) in (prior_played, expected_base_frames)
                and expected_base_frames + ge_new_frames == int(box.frames)
                and prior_played == int(prior_entry.get("frames") or 0) - prior_base_ctx_check
            )
            if can_stitch_prior:
                prior_video, prior_audio = store.load_segment_latents(folder, prior_entry)
                ge_dir = str(ge_spec["direction"])
                ge_anchor_ctx = int(ge_spec.get("anchor_context_frames") or context)
                ge_carry_audio = False if pin_target_audio else bool(ge_spec.get("carry_audio", effective_carry_audio))
                ge_audio_cont = str(ge_spec.get("audio_continuation") or parsed.audio_continuation)
                ge_audio_feather = int(ge_spec.get("audio_feather", parsed.audio_feather) or 0)
                ge_halo_ticks = int(ge_spec.get("halo_ticks", generative_extend.DEFAULT_HALO_TICKS) or generative_extend.DEFAULT_HALO_TICKS)
                prior_total_frames = timing.frames_for_tokens(int(prior_video.shape[2]))
                prior_base_ctx = int(prior_entry.get("context_frames") or 0)
                prior_played = store.played_frames(prior_entry)
                base_valid = (
                    prior_audio is not None
                    and prior_played == prior_total_frames - prior_base_ctx
                    and expected_base_frames is not None
                    and int(ge_prev_rendered) in (prior_played, expected_base_frames)
                    and expected_base_frames + ge_new_frames == int(box.frames)
                )
                eff_anchor_ctx = ge_anchor_ctx
                base_video = prior_video
                base_audio = prior_audio
                base_grid = prior_total_frames
                stripped_base = False
                if base_valid and ge_dir == "head":
                    _, target_trim_end, _ = stacks._box_trim(parsed, next_index)
                    if prior_played < generative_extend.GRID_BASE:
                        base_valid = False
                        ge_fallback_note = (
                            f"Generative head extend fallback: prior take has only {prior_played} played frames "
                            f"after stripping {prior_base_ctx}f carried context (minimum {generative_extend.GRID_BASE} required); "
                            "rendering full clip (shifted clip coordinates preserved)."
                        )
                    elif target_trim_end > ge_new_frames + prior_played:
                        base_valid = False
                        ge_fallback_note = (
                            f"Generative head extend fallback: clip requires {target_trim_end} visible frames up to trim_out, "
                            f"exceeding {ge_new_frames + prior_played} played frames available from stitching "
                            f"{ge_new_frames}f onto {prior_played}f prior played frames; "
                            "rendering full clip (shifted clip coordinates preserved)."
                        )
                    else:
                        try:
                            eff_anchor_ctx = generative_extend._resolve_anchor_context(
                                ge_anchor_ctx, prior_played, ge_new_frames, parsed.max_frames
                            )
                        except ValueError:
                            base_valid = False
                            ge_fallback_note = (
                                f"Generative head extend fallback: cannot fit a valid 17k+5 anchor within "
                                f"{prior_played} played frames and max_frames={parsed.max_frames}; "
                                "rendering full clip (shifted clip coordinates preserved)."
                            )
                    if base_valid and prior_base_ctx > 0:
                        has_usable_vae = (
                            raw_vae is not None
                            and callable(getattr(raw_vae, "decode", None))
                            and callable(getattr(raw_vae, "encode", None))
                        )
                        strip_tick = timing.ticks_for_frames(prior_base_ctx)
                        if not has_usable_vae:
                            base_valid = False
                            ge_fallback_note = (
                                f"Generative head extend fallback: VAE is unavailable to strip {prior_base_ctx}f "
                                "carried context from prior take; rendering full clip (shifted clip coordinates preserved)."
                            )
                        elif int(prior_audio.shape[-1]) <= strip_tick:
                            base_valid = False
                            ge_fallback_note = (
                                f"Generative head extend fallback: prior audio has only {int(prior_audio.shape[-1])} ticks "
                                f"for {prior_base_ctx}f carried context; rendering full clip (shifted clip coordinates preserved)."
                            )
                        else:
                            import torch
                            from . import latent_handover
                            base_grid = timing.GRID_STEP * max(
                                0, math.ceil((prior_played - generative_extend.GRID_BASE) / timing.GRID_STEP)
                            ) + generative_extend.GRID_BASE
                            strip_src_video = prior_video
                            if prior_base_ctx + base_grid > prior_total_frames:
                                pad_chunk = (
                                    prior_video[:1, :, -5:]
                                    if int(prior_video.shape[2]) >= 5
                                    else prior_video[:1, :, -1:].expand(-1, -1, 5, -1, -1)
                                )
                                strip_src_video = torch.cat([prior_video[:1], pad_chunk], dim=2)
                            base_video = latent_handover.offgrid_window_video(
                                strip_src_video,
                                prior_base_ctx,
                                base_grid,
                                _resolve_cal_vae(),
                                warm_halo=True,
                                bias_cancel=True,
                            )
                            base_audio = prior_audio[:1, ..., strip_tick:].clone()
                            target_base_ticks = timing.ticks_for_frames(base_grid)
                            if int(base_audio.shape[-1]) < target_base_ticks:
                                pad_ticks = target_base_ticks - int(base_audio.shape[-1])
                                base_audio = torch.cat(
                                    [base_audio, base_audio[..., -1:].expand(-1, -1, -1, pad_ticks)],
                                    dim=-1,
                                )
                            elif int(base_audio.shape[-1]) > target_base_ticks:
                                base_audio = base_audio[..., :target_base_ticks]
                            stripped_base = True
                elif base_valid:
                    base_valid = prior_total_frames >= ge_anchor_ctx
                if base_valid:
                    run_total = eff_anchor_ctx + ge_new_frames
                    ext_prompt = str(ge_spec.get("prompt") or "").strip() or box.prompt
                    ext_box = copy.copy(box)
                    ext_box.prompt = ext_prompt
                    ext_box.slots = copy.copy(box.slots)
                    ext_memory_args = {
                        k: memory_args[k]
                        for k in ("memories", "memory_frames", "memory_pixels")
                        if k in memory_args
                    }
                    if ge_dir == "head":
                        ext_box.frames = run_total
                        ext_box.carried = 0
                        ext_box.generated = run_total
                        ext_box.fresh = True
                        ext_box.slots.first = None
                        ext_box.slots.last = None
                    else:
                        ext_box.frames = ge_new_frames
                        ext_box.carried = eff_anchor_ctx
                        ext_box.generated = run_total
                        ext_box.fresh = False
                        ext_box.slots.first = None
                        tail_endpoints = {}
                        if "endpoint_images" in memory_args:
                            tail_endpoints = {
                                k: v for k, v in memory_args["endpoint_images"].items() if k != "first"
                            }
                            if tail_endpoints:
                                ext_memory_args["endpoint_images"] = tail_endpoints
                        if (
                            ext_box.slots.mode == "flf2va"
                            and not ext_box.slots.last
                            and not tail_endpoints
                            and not ext_box.slots.references
                            and not ext_box.slots.audios
                            and not ext_box.slots.refmods
                        ):
                            ext_box.slots.mode = "t2va"
                        ext_carry_tok = (
                            timing.tokens_for_frames(eff_anchor_ctx)
                            if (eff_anchor_ctx >= 5 and eff_anchor_ctx % 17 == 5)
                            else int(prior_video.shape[2])
                        )
                        ext_tail_window = max(ext_carry_tok, min(12, int(prior_video.shape[2])))
                        ext_tail_start = max(0, int(prior_video.shape[2]) - ext_tail_window)
                        ext_carried_tail_video = (
                            prior_video[:1, :, ext_tail_start:]
                            if ext_tail_start % 5 == 0
                            else prior_video[:1, :, -min(ext_carry_tok, int(prior_video.shape[2])):]
                        )
                        ext_use_guide, ext_guide_note = resolve_continuation_guide(
                            parsed.continuation_guide,
                            folder,
                            prior_entry,
                            box_mode=ext_box.slots.mode,
                            carried_video=ext_carried_tail_video,
                        )
                        if ext_guide_note:
                            box.notes.append(ext_guide_note)
                        if parsed.continuation_guide is not False:
                            ext_memory_args["carried_video"] = ext_carried_tail_video
                            if isinstance(prior_entry, dict) and prior_entry.get("exit_motion") is not None:
                                ext_memory_args["exit_motion"] = prior_entry.get("exit_motion")
                        if ext_use_guide:
                            ext_memory_args["continuation_image"] = store.load_continuation_frame(folder, prior_entry)
                            if (box_checks.is_post_processed_video(prior_entry)
                                    and not store.has_guide_frame(folder, prior_entry)):
                                box.notes.append(
                                    f"Warning: box {next_index + 1} has no saved guide_frames on a post-processed/interpolated "
                                    "video; falling back to finished _last.png, which may mismatch carried latents."
                                )
                    positive, latent = conditioning.encode(
                        ext_box, eff_clip, raw_vae, audio_vae, width, height, ref_image_size,
                        refs(next_index), effective_audios[next_index],
                        skip_ref_audios=(pin_slot,) if pin_slot else (), **ext_memory_args,
                    )
                    if ge_dir == "head":
                        ext = generative_extend.build_head_precursor_latent(
                            base_video,
                            base_audio,
                            ge_new_frames,
                            context_frames=eff_anchor_ctx,
                            max_frames=parsed.max_frames,
                            carry_audio=ge_carry_audio,
                            audio_continuation=ge_audio_cont,
                            positive=positive,
                            halo_ticks=ge_halo_ticks,
                            latent=latent,
                        )
                        if ext.get("positive") is not None:
                            positive = ext["positive"]
                        latent = {"samples": ext["samples"], "noise_mask": ext["noise_mask"]}
                        segment = continuity.SegmentPlan(
                            sequence=sequence,
                            context_frames=0,
                            carried_ticks=0,
                            frames=ext["run_total_frames"],
                            latent_size=tuple(base_video.shape[3:]),
                            carried_video=None,
                            carried_audio=None,
                            ending_video=ext["ending_video"],
                            ending_audio=ext["ending_audio"],
                            audio_continuation=ge_audio_cont if ge_carry_audio else "freeze",
                            ge_base_video=base_video if stripped_base else None,
                            ge_base_audio=base_audio if stripped_base else None,
                        )
                    else:
                        ext = generative_extend.build_tail_extension_latent(
                            prior_video,
                            prior_audio,
                            ge_new_frames,
                            context_frames=eff_anchor_ctx,
                            max_frames=parsed.max_frames,
                            carry_audio=ge_carry_audio,
                            audio_continuation=ge_audio_cont,
                            audio_context_frames=audio_context_frames,
                            audio_feather=ge_audio_feather,
                            noise_vae=raw_vae if parsed.context_noise else None,
                            positive=positive,
                            halo_ticks=ge_halo_ticks,
                            latent=latent,
                        )
                        if ext.get("positive") is not None:
                            positive = ext["positive"]
                        latent = {"samples": ext["samples"], "noise_mask": ext["noise_mask"]}
                        c_ticks = int(ext.get("carried_ticks") or 0)
                        segment = continuity.SegmentPlan(
                            sequence=sequence,
                            context_frames=ext["anchor_context_frames"],
                            carried_ticks=c_ticks,
                            frames=ext["run_total_frames"],
                            latent_size=tuple(prior_video.shape[3:]),
                            carried_video=ext["carried_video"],
                            carried_audio=ext["carried_audio"],
                            audio_continuation=ge_audio_cont if ge_carry_audio else "freeze",
                            carried_audio_start=(timing.ticks_for_frames(ext["anchor_context_frames"]) - c_ticks) if c_ticks else 0,
                        )
                    if stripped_base and base_grid > prior_played:
                        ge_played_frames = int(ext["generated_new_frames"]) + prior_played
                    ge_stitch_meta = {
                        "direction": ge_dir,
                        "anchor_context_frames": int(ext["anchor_context_frames"]),
                        "generated_new_frames": int(ext["generated_new_frames"]),
                        "base_stem": prior_entry["stem"],
                        "base_context_frames": 0 if stripped_base else int(prior_entry.get("context_frames") or 0),
                        "base_strip_context_frames": prior_base_ctx if stripped_base else 0,
                        "base_frames": base_grid if stripped_base else int(prior_entry.get("frames") or prior_total_frames),
                        "base_played": prior_played,
                        "base_carried_audio": False if stripped_base else bool(prior_entry.get("carried_audio")),
                        "base_audio_pin": None if stripped_base else copy.deepcopy(prior_entry.get("audio_pin")),
                        "base_carried_from": None if stripped_base else prior_entry.get("carried_from"),
                        "base_video_file": (prior_entry.get("video") or {}).get("file"),
                        "base_audio_sample_rate": prior_entry.get("audio_sample_rate"),
                        "base_overlap": None if stripped_base else copy.deepcopy((prior_entry.get("video") or {}).get("overlap")),
                        "head_frame_shift": int(ge_spec.get("head_frame_shift") or 0),
                        "target_box_frames": int(box.frames),
                    }
                    ge_active = True
                    strip_note = (
                        f" (stripped {prior_base_ctx}f carried context to clean fresh base)"
                        if stripped_base
                        else ""
                    )
                    shrink_note = (
                        f" (anchor context shrunk from {ge_anchor_ctx}f to {ext['anchor_context_frames']}f to fit {prior_played}f played)"
                        if int(ext["anchor_context_frames"]) < ge_anchor_ctx
                        else ""
                    )
                    box.notes.append(
                        f"Generative {ge_dir} extend: synthesizing {ge_new_frames} new frames "
                        f"anchored to {ext['anchor_context_frames']}f of saved take '{prior_entry['stem']}'{strip_note}{shrink_note}."
                    )
            if not ge_active and ge_fp is not None:
                box.notes.append(
                    ge_fallback_note
                    or "Generative extend fallback: no compatible prior latent on disk; rendering full clip "
                       "(shifted clip coordinates preserved)."
                )

        if loop_note and not (ge_active and ge_dir == "head"):
            box.notes.append(loop_note)
        if not ge_active:
            box.notes.extend(prev_continuation_notes)
            positive, latent = conditioning.encode(box, eff_clip, raw_vae, audio_vae, width, height, ref_image_size,
                                                   refs(next_index), effective_audios[next_index],
                                                   skip_ref_audios=(pin_slot,) if pin_slot else (), **memory_args)
            internal_guides = [(frame, file) for frame, file in guides
                               if frame >= box.carried and frame != end and not (box.fresh and frame == 0)]
            positive = shot_preview.add_guides(positive, latent, raw_vae, internal_guides)
            latent, positive, negative, segment, _ = continuity.prepare_segment(
                sequence, latent, context, effective_carry_audio, positive, negative, node="H3 Timeline", audio_context_frames=audio_context_frames,
                noise_vae=raw_vae if parsed.context_noise else None, audio_feather=parsed.audio_feather,
                audio_continuation=parsed.audio_continuation)
        segment.preserve_following = True
        segment.regeneration = recovery
        segment.lora_overrides = active_loras
        following_index = rules.following_index(parsed,next_index)
        following = by_index.get(following_index+1) if following_index is not None else None
        ending = 0
        if following is not None and not ge_active:
            same_box = (following.get("timeline") or {}).get("box") == parsed.boxes[following_index].id
            cut = rules.is_fresh(parsed, following_index)
            saved = by_index.get(next_index+1)
            references_changed = (saved is not None and (saved.get("timeline") or {}).get("box") == box.box.id
                                  and not references_match(next_index, saved))
            guides_changed = ((following.get("timeline") or {}).get("guide_chain", "")
                              != rules.guide_chain(parsed, following_index, context))
            guides_changed |= ((following.get("timeline") or {}).get("plate_chain", "")
                               != rules.plate_chain(parsed, following_index))
            compatible = (same_box and store.has_segment_latents(folder, following)
                          and following.get("latent_width") == width and following.get("latent_height") == height
                          and following.get("context_frames", 0) > 0)
            text_changed = ((following.get("timeline") or {}).get("text_chain", "")
                            != rules.text_chain(parsed, following_index, context))
            rebuilding_next_job = bool(owner_job and any(
                attempt["unit_id"] == "box:" + parsed.boxes[following_index].id
                and attempt["state"] == "pending" for attempt in owner_job["attempts"]))
            rebuilding_next = bool(unfreeze_ending) or rebuilding_next_job
            if recovery:
                box.notes.append("Affected clips will move to Takes only after this render saves successfully.")
            elif rebuilding_next and not cut:
                # The durable API plan or ordered batch owns this continuation's replacement.
                # Retain its old bytes as a take, but generate an unfrozen end.
                box.notes.append("Following continuation is scheduled for rebuilding in this batch."
                                 if unfreeze_ending else
                                 "Following continuation is scheduled for rebuilding by the project job.")
            elif text_changed and not cut:
                box.notes.append("Timed text changed; rebuild following continuations up to the next cut.")
            elif guides_changed and not cut:
                # Rebuild this end from the accepted guide, not the obsolete neighbor's frozen overlap.
                segment.preserve_following = True
            elif same_box and not cut and (references_changed or not references_match(following_index, following)):
                box.notes.append("References changed; the boxes that continue this one are outdated until you "
                                 "regenerate them.")
            elif compatible and not cut:
                ending = following["context_frames"]
                next_video, next_audio = store.load_segment_latents(folder, following)
                latent, segment.ending_video, segment.ending_audio = latents.build_ending(
                    latent, next_video, next_audio, ending, effective_carry_audio, segment.context_frames,
                    audio_continuation=parsed.audio_continuation)
                end_frame = segment.frames - ending
                positive, _ = latents.drop_guides_before(positive, 0, end_frame)
                negative, _ = latents.drop_guides_before(negative, 0, end_frame)
                if effective_carry_audio and parsed.audio_continuation == "guide" and next_audio is not None:
                    _, cur_audio = latents.split_h3_latent(latent, "H3 Timeline")
                    end_ticks = timing.ticks_for_frames(ending)
                    if next_audio.shape[-1] < end_ticks:
                        raise ValueError(
                            f"H3 Timeline: following clip audio is shorter than the {ending}-frame overlap."
                        )
                    end_start = timing.audio_tail_start(segment.frames, int(cur_audio.shape[-1]), ending)
                    if end_start >= timing.ticks_for_frames(segment.context_frames):
                        positive = latents.inject_audio_guide(
                            positive, next_audio[:1, ..., :end_ticks], end_start, max_ticks=int(cur_audio.shape[-1])
                        )
                segment.preserve_following = True
            elif same_box and cut:
                segment.preserve_following = True
            elif parsed.render_box is not None and same_box and not cut:
                raise ValueError(f"H3 Timeline: box {next_index + 2} has no compatible saved overlap; "
                                 "render the remaining boxes to rebuild continuity")
        elif following is not None and ge_active and ge_dir == "tail":
            same_box = (following.get("timeline") or {}).get("box") == parsed.boxes[following_index].id
            cut = rules.is_fresh(parsed, following_index)
            ignored_disabled = (
                rules.clip_disabled(parsed, following_index)
                and following_index not in required_indices
            )
            rebuilding_next_job = bool(owner_job and any(
                attempt["unit_id"] == "box:" + parsed.boxes[following_index].id
                and attempt["state"] == "pending" for attempt in owner_job["attempts"]))
            rebuilding_next = bool(unfreeze_ending) or rebuilding_next_job
            if recovery:
                box.notes.append("Affected clips will move to Takes only after this render saves successfully.")
            elif rebuilding_next and not cut:
                box.notes.append("Following continuation is scheduled for rebuilding in this batch."
                                 if unfreeze_ending else
                                 "Following continuation is scheduled for rebuilding by the project job.")
            elif same_box and not cut and not ignored_disabled:
                raise ValueError(
                    f"H3 Timeline: {regeneration._tail_extend_reason(next_index, following_index)} "
                    "Regenerate this clip in the Studio and confirm rebuilding the affected clips."
                )
        if pin_slot is not None:
            pin_audio = effective_audios[next_index][pin_slot]
            if ge_active and ge_stitch_meta is not None:
                ext_anchor_ctx = int(ge_stitch_meta["anchor_context_frames"])
                ext_new_frames = int(ge_stitch_meta["generated_new_frames"])
                ext_base_played = int(ge_stitch_meta["base_played"])
                is_timed_pin = any(clip["slot"] == pin_slot for clip in parsed.audio_clips)
                if is_timed_pin:
                    base_start = rules.base_start(parsed, next_index)
                    if ge_dir == "head":
                        pin_start_sec = base_start
                        pin_end_sec = base_start + (ext_new_frames + ext_anchor_ctx) / timing.FPS
                    else:
                        pin_start_sec = base_start + (ext_base_played - ext_anchor_ctx) / timing.FPS
                        pin_end_sec = base_start + (ext_base_played + ext_new_frames) / timing.FPS
                else:
                    # Raw wired audio1..3 inputs are returned unsliced from sample 0 by audio_tracks.for_box,
                    # so the prior base take pinned [0, (prior_base_ctx + ext_base_played) / FPS).
                    prior_base_ctx = (
                        int(ge_stitch_meta.get("base_context_frames") or 0)
                        + int(ge_stitch_meta.get("base_strip_context_frames") or 0)
                    )
                    if ge_dir == "head":
                        pin_start_sec = (prior_base_ctx - ext_new_frames) / timing.FPS
                        pin_end_sec = (prior_base_ctx + ext_anchor_ctx) / timing.FPS
                    else:
                        pin_start_sec = (prior_base_ctx + ext_base_played - ext_anchor_ctx) / timing.FPS
                        pin_end_sec = (prior_base_ctx + ext_base_played + ext_new_frames) / timing.FPS
                sliced_pin = audio_tracks.slice_window(parsed, pin_slot, pin_start_sec, pin_end_sec, audios)
                if sliced_pin is not None:
                    pin_audio = sliced_pin
            latent = latents.pin_target_audio(latent, pin_audio, audio_vae, node="H3 Timeline")
            box.notes.append(f"Target audio pinned from {pin_slot} (audio_noise_mask = 0.0).")
        from . import protection, scene_lora
        base_protection = protection.source_info(
            parsed, next_index, by_index, is_done, guides, ending, folder=folder, manifest=manifest
        )
        if ge_active:
            segment.protection_source = protection.generative_extend_source_info(
                parsed, next_index, prior_entry, ge_dir, base_protection, folder=folder
            )
        else:
            segment.protection_source = base_protection
        segment.scene_lora_source = scene_lora.source_info(
            parsed, next_index, by_index, is_done, folder=folder, manifest=manifest
        )
        segment.box_order = [item.id for item in parsed.boxes]
        has_edits = any(stacks.has_clip_edits(parsed, i) for i in range(len(parsed.boxes)))
        segment.restack = stacks.restacker(parsed, len(parsed.boxes)) if parsed.layers or parsed.tracks is not None or rules.has_disabled_clips(parsed) or has_edits else None
        segment.description = box.prompt
        effective_seed = (
            render_seed
            if render_seed is not None
            else (ge_spec.get("seed") if (ge_active and ge_spec and ge_spec.get("seed") is not None) else box.box.seed)
        )
        box_layout = box.layout
        if effective_seed != box.box.seed and not ge_active:
            seeded_timeline = copy.deepcopy(parsed)
            seeded_timeline.boxes[next_index].seed = effective_seed
            box_layout = rules.layout_key(seeded_timeline, next_index, context)
        segment.timeline = {"box": box.box.id, "layout": box_layout, "mode": box.slots.mode,
                            "settings": box.settings, "media": hashes[next_index].of(box.slots),
                            "references": hashes[next_index].of(box.slots, keyframes=False),
                            "guide_chain": rules.guide_chain(parsed, next_index, context), "seed": effective_seed,
                            **scene_join.box_boundary_metadata(box.box)}
        if ge_fp is not None:
            segment.timeline["generative_extend_done"] = ge_fp
        if ge_stitch_meta is not None:
            segment.timeline["generative_extend_stitch"] = ge_stitch_meta
        if carried_tail_digest is not None:
            segment.timeline["carried_tail"] = carried_tail_digest
        if loop_source_record is not None:
            segment.timeline["loop_source"] = loop_source_record
        if loop_media_hash is not None:
            segment.timeline["loop_media"] = loop_media_hash
        if defer_full_video:
            segment.timeline["defer_full_video"] = True
        if ge_played_frames is not None:
            segment.timeline["played"] = min(ge_played_frames, int(box.frames))
        elif box.generated > box.frames + box.carried:
            segment.timeline["played"] = box.frames
        if rules.text_chain(parsed, next_index, context):
            segment.timeline["text_chain"] = rules.text_chain(parsed, next_index, context)
        # Saving the last box without a take starts the full video; outdated boxes play in it until regenerated.
        segment.timeline_complete = (recovery is None and all(i == next_index or i in taken for i in required_indices)
                                     and layers_taken(folder, parsed, manifest))
        if rules.plate_chain(parsed, next_index):
            segment.timeline["plate_chain"] = rules.plate_chain(parsed, next_index)
        if memories:
            segment.timeline["memories"] = memories
        if ending:
            segment.timeline["ending_context_frames"] = ending
        if parsed.bridges:
            segment.timeline["splice"] = bridges.splice(parsed, known, folder=folder, manifest=manifest,
                                                        pin_target_audio=pin_target_audio)
            segment.bridge_splicer = bridges.splicer(parsed, known, pin_target_audio=pin_target_audio)
        if parsed.replacements:
            segment.timeline["replace"] = selections(folder, parsed, manifest, by_index, is_done, known)
        attach_soundtrack(segment.timeline, parsed, manifest)
        saved = next_index + 1 if next_index + 1 in by_index else 0
        info = describe(box, len(parsed.boxes), saved, segment.preserve_following)
        if ending:
            info += f" Ending frozen to the first {ending} frames of box {next_index + 2}; later boxes are kept."
        status = _status(name, folder, parsed, manifest, is_done, known=known, pin_target_audio=pin_target_audio)
        status["rendering"] = {"kind": "box", "id": box.box.id, "index": next_index + 1}
        return io.NodeOutput(positive, negative, latent, segment, effective_seed, box.prompt, info,
                             ui={"h3c_timeline": [status]})

    @classmethod
    def patch(cls, parsed, patch_id, *, name, folder, manifest, by_index, is_done, known, ref_image_size,
              complete, media, clip, vae, audio_vae, negative, connected_videos=(), render_seed=None,
              defer_full_video=False, pin_target_audio=False, trigger_words="", cal_vae=None):
        """Dispatch a `render_patch` run by `patch['kind']` using extensible `cls.PATCH_HANDLERS`."""
        found = None
        for idx, box_patches in enumerate(getattr(parsed, "patches", ())):
            for item in box_patches:
                if item.get("id") == patch_id:
                    found = (idx, item)
                    break
            if found is not None:
                break
        if found is None:
            raise ValueError(f"H3 Timeline: render_patch {patch_id!r} is not in this timeline")
        index, patch = found
        kind = patch.get("kind")
        handler = cls.PATCH_HANDLERS.get(kind)
        if handler is None:
            raise ValueError(f"H3 Timeline: patch {patch_id!r} of kind {kind!r} cannot be rendered on GPU")
        if isinstance(handler, classmethod):
            handler = handler.__get__(None, cls)
        return handler(
            index,
            patch,
            parsed,
            name=name,
            folder=folder,
            manifest=manifest,
            by_index=by_index,
            is_done=is_done,
            known=known,
            ref_image_size=ref_image_size,
            complete=complete,
            media=media,
            clip=clip,
            vae=vae,
            audio_vae=audio_vae,
            negative=negative,
            connected_videos=connected_videos,
            render_seed=render_seed,
            defer_full_video=defer_full_video,
            pin_target_audio=pin_target_audio,
            trigger_words=trigger_words,
            cal_vae=cal_vae,
        )

    @classmethod
    def _render_ai_chunk_patch(cls, index, patch, parsed, *, name, folder, manifest, by_index, is_done, known,
                               ref_image_size, complete, media, clip, vae, audio_vae, negative,
                               connected_videos=(), render_seed=None, defer_full_video=False,
                               pin_target_audio=False, trigger_words="", cal_vae=None):
        """Arm A visual chunk edit engine: REF2VA + `@chunk` `<Video 1>` + exact 17f binary pins (`0.0`/`1.0`)
        + `H3C_ContinuityProtection` rooted at host clip + drop-in full-clip (<=362f) or windowed (>362f) latent."""
        from dataclasses import asdict
        from . import protection, scene_lora

        reencode_vae = cal_vae if cal_vae is not None else vae

        box = parsed.boxes[index]
        patch_id = patch["id"]
        base_resolved = stacks._resolve_base_entry(folder, parsed, manifest, index)
        if base_resolved is None:
            raise ValueError(f"H3 Timeline: render clip {index + 1} before rendering patch {patch_id!r}")
        base_dir, base_entry = base_resolved
        audio_resolved = stacks._resolve_audio_base_entry(
            folder, parsed, manifest, index, base_pair=(base_dir, base_entry)
        )
        audio_dir, audio_entry = audio_resolved if audio_resolved is not None else (base_dir, base_entry)
        has_audio_override = audio_entry is not base_entry or audio_dir != base_dir
        base_is_imported = _is_imported_entry(base_entry) or not store.has_segment_latents(base_dir, base_entry)
        if base_is_imported:
            if not store.has_segment_media(base_dir, base_entry):
                raise ValueError(
                    f"H3 Timeline: clip {index + 1} is missing imported media required to render patch {patch_id!r}"
                )
        elif not store.has_segment_latents(base_dir, base_entry):
            raise ValueError(f"H3 Timeline: clip {index + 1} is missing saved latents required to render patch {patch_id!r}")

        raw_prompt = (patch.get("prompt") or "").strip()
        if not raw_prompt:
            raise ValueError(f"H3 Timeline: patch {patch_id!r} has no prompt")

        width, height, context, carry_audio = (
            known["width"], known["height"], known["context_frames"], known["carry_audio"]
        )
        base_ctx = int(base_entry.get("context_frames") or 0)
        base_take = base_entry.get("created")
        base_played = int(store.played_frames(base_entry))
        exit_mode = patch.get("exit_mode") or "keep_ending"

        if base_is_imported:
            base_video, base_audio, window, _ = imported_videos.resolve_visual_patch_latents(
                folder,
                base_dir,
                base_entry,
                width,
                height,
                reencode_vae,
                audio_vae,
                in_frame=patch["in_frame"],
                out_frame=patch["out_frame"],
                exit_mode=exit_mode,
                carry_budget=context,
                max_frames=parsed.max_frames,
                carry_audio=(carry_audio and not has_audio_override),
            )
            latents_origin_l = 0 if window.is_full_clip else window.output_start_l
        else:
            base_video, base_audio = store.load_segment_latents(base_dir, base_entry)
            base_w, base_h = latents.pixel_size(base_video)
            if (base_w, base_h) != (width, height):
                raise ValueError(
                    f"H3 Timeline: clip {index + 1} was rendered at {base_w}x{base_h}, not {width}x{height}; "
                    "match Timeline resolution to patch it"
                )
            total_l = timing.frames_for_tokens(base_video.shape[2])
            rendered_frames = total_l - base_ctx
            # Single-pass full-clip threshold is native MAX_FRAMES (362); only fall back to parsed.max_frames if a huge
            # edit span exceeds 362 even with minimal pins.
            try:
                window = patches.compute_window(
                    rendered_frames=rendered_frames,
                    context_frames=base_ctx,
                    in_frame=patch["in_frame"],
                    out_frame=patch["out_frame"],
                    exit_mode=exit_mode,
                    max_frames=patches.MAX_FRAMES,
                    carry_budget=context,
                )
            except ValueError:
                if parsed.max_frames > patches.MAX_FRAMES:
                    window = patches.compute_window(
                        rendered_frames=rendered_frames,
                        context_frames=base_ctx,
                        in_frame=patch["in_frame"],
                        out_frame=patch["out_frame"],
                        exit_mode=exit_mode,
                        max_frames=parsed.max_frames,
                        carry_budget=context,
                    )
                else:
                    raise
            latents_origin_l = 0
        run_frames = window.output_end_l - window.output_start_l

        box_images, box_audios = media(parsed, index)
        loosen_ref = (patch.get("ref_mode") or "video_ref") == "no_video_ref"
        clean_prompt = rules.without_disabled_refs(raw_prompt, parsed.disabled_refs)
        ext_connected = sorted(
            {s for s in connected_videos if not rules.reference_disabled(s, parsed.disabled_refs)}
            | {k for k in box_images if k in rules.VIDEO_SLOTS and not rules.reference_disabled(k, parsed.disabled_refs)},
            key=rules.slot_number,
        )
        chunk_prompt, video_tags = rules.resolve_chunk_prompt(clean_prompt, ext_connected, loosen_ref=loosen_ref)
        used_chunk_ref = (not loosen_ref) and ("chunk" in video_tags)
        silent_video1_alias = used_chunk_ref and (not ext_connected) and (video_tags.get("video1") == "<Video 1>")

        found = rules.mentions(clean_prompt)
        img_slots = sorted({slot for kind, slot in found if kind == "image"}, key=rules.slot_number)
        aud_slots = sorted({slot for kind, slot in found if kind == "audio"}, key=rules.slot_number)
        vid_aud_slots = sorted({slot for kind, slot in found if kind == "video_audio"}, key=rules.slot_number)
        ext_vid_slots = sorted(
            [
                slot for slot, tag in video_tags.items()
                if slot != "chunk" and not (silent_video1_alias and slot == "video1" and tag == "<Video 1>")
            ],
            key=rules.slot_number,
        )
        assigned = {ref["slot"]: ref for ref in parsed.refmods if ref.get("strength", 1) > 0}
        mods = [
            assigned[slot]
            for slot in sorted(img_slots + aud_slots, key=lambda n: (n.startswith("audio"), rules.slot_number(n)))
            if slot in assigned
        ]
        mod_slots = {ref["slot"] for ref in mods}
        img_slots = [slot for slot in img_slots if slot not in mod_slots]
        aud_slots = [slot for slot in aud_slots if slot not in mod_slots]

        if parsed.pictures and img_slots:
            missing_imgs = [slot for slot in img_slots if slot not in box_images]
            if missing_imgs:
                extra_imgs = studio_pictures.load_slots(parsed, missing_imgs, {}, label=f"patch {patch_id!r}")
                if extra_imgs:
                    box_images = {**box_images, **extra_imgs}
        if parsed.voice_clips and aud_slots:
            sent_voices = sorted(
                (
                    clip["slot"] for clip in parsed.voice_clips
                    if clip["slot"] in aud_slots
                    and not rules.reference_disabled(clip["slot"], parsed.disabled_refs)
                    and clip["slot"] not in parsed.reference_replacements
                ),
                key=rules.slot_number,
            )
            if sent_voices and audio_vae is None:
                raise ValueError(
                    f"H3 Timeline: patch {patch_id!r} sends {voice_clips.title(parsed, sent_voices[0])}, "
                    "so connect an audio VAE to Timeline"
                )
            missing_auds = [slot for slot in sent_voices if slot not in box_audios]
            if missing_auds:
                extra_auds = voice_clips.load_slots(parsed, missing_auds, {}, label=f"patch {patch_id!r}")
                if extra_auds:
                    box_audios = {**box_audios, **extra_auds}

        for kind, slot in found:
            if silent_video1_alias and kind == "video" and slot == "video1":
                continue
            pool = box_images if kind in ("image", "video") else box_audios
            if slot not in pool and slot not in assigned:
                listed = ", ".join(sorted(pool, key=rules.slot_number)) or "none"
                raise ValueError(
                    f"H3 Timeline: patch {patch_id!r} mentions @{slot}, but {slot} is not connected "
                    f"(connected {kind} slots: {listed})"
                )
        for slot in ext_vid_slots:
            if slot not in box_images:
                raise ValueError(f"H3 Timeline: patch {patch_id!r} needs {slot}, but {slot} is not connected")
        if len(img_slots) > rules.MAX_REF_IMAGES:
            raise ValueError(f"H3 Timeline: patch {patch_id!r} mentions {len(img_slots)} images; H3 takes at most {rules.MAX_REF_IMAGES}")
        if len(aud_slots) > rules.MAX_REF_AUDIOS:
            raise ValueError(f"H3 Timeline: patch {patch_id!r} mentions {len(aud_slots)} audios; H3 takes at most {rules.MAX_REF_AUDIOS}")

        other_tags = {slot: f"<Picture {num}>" for num, slot in enumerate(img_slots, 1)}
        other_tags.update({slot: f"<Audio {num}>" for num, slot in enumerate(vid_aud_slots + aud_slots, 1)})
        counters = {
            "image": len(img_slots),
            "audio": len(vid_aud_slots) + len(aud_slots),
            "video": (1 if used_chunk_ref else 0) + len(ext_vid_slots),
        }
        labels = {"image": "Picture", "audio": "Audio", "video": "Video"}
        for ref in mods:
            counters[ref["kind"]] += 1
            other_tags[ref["slot"]] = f"<{labels[ref['kind']]} {counters[ref['kind']]}>"
        all_tags = {**video_tags, **other_tags}
        final_prompt = rules.rewrite(chunk_prompt, all_tags) if other_tags else chunk_prompt
        norm_triggers = rules.normalize_trigger_words(trigger_words)
        final_prompt = rules.inject_trigger_words(final_prompt, norm_triggers)

        has_refs = used_chunk_ref or bool(img_slots or ext_vid_slots or aud_slots or vid_aud_slots or mods)
        patch_slots = rules.Slots(
            "ref2va" if has_refs else "t2va",
            sorted(img_slots + [ref["slot"] for ref in mods if ref["kind"] != "audio"], key=rules.slot_number) + ext_vid_slots,
            vid_aud_slots + sorted(aud_slots + [ref["slot"] for ref in mods if ref["kind"] == "audio"], key=rules.slot_number),
            "",
            "",
            all_tags,
            mods,
        )

        if used_chunk_ref:
            if base_is_imported:
                chunk_ref = imported_videos.build_chunk_reference(
                    base_dir, base_entry, window, width, height, reencode_vae,
                    src_video=base_video, src_origin_l=latents_origin_l,
                )
            else:
                chunk_ref = conditioning.load_chunk_reference(base_dir, base_entry, window, reencode_vae)
        else:
            chunk_ref = None
        active_loras = rules.active_lora_overrides(box.lora_overrides)
        eff_clip = continuity.apply_clip_loras_to_clip(clip, active_loras)
        positive, latent = conditioning.encode_chunk(
            final_prompt,
            run_frames,
            patch_slots,
            eff_clip,
            vae,
            audio_vae,
            width,
            height,
            ref_image_size,
            box_images,
            box_audios,
            chunk_ref=chunk_ref,
        )

        # Build exact zero-VAE-reencode prefix/suffix pins with strictly binary masks (0.0 frozen, 1.0 active;
        # NEVER fractional < 1.0 per Arm B2 GPU spike proof).
        eff_base_ctx = 0 if base_is_imported else base_ctx
        carried_video = carried_audio = None
        carried_ticks = 0
        prefix_frames = 0
        if window.has_prefix_pin:
            prefix_frames = window.edit_start_l - window.output_start_l
            prefix_v, prefix_a = latents.window(
                base_video, base_audio, window.output_start_l - latents_origin_l, prefix_frames
            )
            if has_audio_override and carry_audio:
                prefix_a = _resolve_patch_audio_window(
                    audio_dir,
                    audio_entry,
                    window.output_start_l - eff_base_ctx,
                    prefix_frames,
                    expected_ticks=int(prefix_a.shape[-1]),
                    audio_vae=audio_vae,
                    ref_tensor=prefix_a,
                    patch_id=patch_id,
                )
            latent, carried_video, carried_audio, carried_ticks = latents.build_continuation(
                latent,
                prefix_v,
                prefix_a,
                prefix_frames,
                carry_audio,
                node="H3 Timeline",
                audio_context_frames=0,
                audio_feather=0,
            )
            positive, _ = latents.drop_guides_before(positive, prefix_frames)
            negative, _ = latents.drop_guides_before(negative, prefix_frames)

        ending_video = ending_audio = None
        if window.has_suffix_pin:
            suffix_frames = window.output_end_l - window.edit_end_l
            suffix_v, suffix_a = latents.window(
                base_video, base_audio, window.edit_end_l - latents_origin_l, suffix_frames
            )
            if has_audio_override and carry_audio:
                suffix_a = _resolve_patch_audio_window(
                    audio_dir,
                    audio_entry,
                    window.edit_end_l - eff_base_ctx,
                    suffix_frames,
                    expected_ticks=int(suffix_a.shape[-1]),
                    audio_vae=audio_vae,
                    ref_tensor=suffix_a,
                    patch_id=patch_id,
                )
            latent, ending_video, ending_audio = latents.build_ending(
                latent,
                suffix_v,
                suffix_a,
                suffix_frames,
                carry_audio,
                start_frames=prefix_frames,
            )
            end_frame = run_frames - suffix_frames
            positive, _ = latents.drop_guides_before(positive, 0, end_frame)
            negative, _ = latents.drop_guides_before(negative, 0, end_frame)

        spatial_mask = patch.get("spatial_mask")
        has_spatial_mask = spatial_mask is not None
        if has_spatial_mask:
            base_run_v, _ = latents.window(
                base_video, base_audio, window.output_start_l - latents_origin_l, run_frames
            )
            edit_start_token = timing.tokens_for_frames(prefix_frames) if window.has_prefix_pin else 0
            suffix_tokens = timing.tokens_for_frames(window.output_end_l - window.edit_end_l) if window.has_suffix_pin else 0
            edit_end_token = int(base_run_v.shape[2]) - suffix_tokens
            spatial_video_mask = latents.project_spatial_mask_to_latent(
                spatial_mask,
                width,
                height,
                run_frames,
                start_clip_frame=window.output_start_l - eff_base_ctx,
            )
            latent = latents.apply_spatial_mask(
                latent,
                base_run_v,
                spatial_video_mask,
                edit_start_token=edit_start_token,
                edit_end_token=edit_end_token,
                node="H3 Timeline",
            )

        patch_window_dict = asdict(window)
        effective_seed = (
            render_seed if render_seed is not None
            else (patch["seed"] if patch.get("seed") is not None else box.seed)
        )
        run_video, _ = latents.split_h3_latent(latent, "H3 Timeline")
        seg_context = eff_base_ctx if window.is_full_clip else max(0, eff_base_ctx - window.output_start_l)
        sequence = continuity.SequenceRef(name, folder, index + 1, base_entry, None, None)
        segment = continuity.SegmentPlan(
            sequence=sequence,
            context_frames=seg_context,
            carried_ticks=carried_ticks,
            frames=run_frames,
            latent_size=tuple(run_video.shape[3:]),
            carried_video=carried_video,
            carried_audio=carried_audio,
            description=final_prompt,
            preserve_following=True,
            ending_video=ending_video,
            ending_audio=ending_audio,
            timeline_complete=complete,
            carried_audio_start=0,
            box_order=[b.id for b in parsed.boxes],
            restack=stacks.restacker(parsed, len(parsed.boxes)),
            protection_source=protection.patch_source_info(
                parsed,
                index,
                base_entry,
                base_dir=base_dir,
                folder=folder,
                has_prefix_pin=window.has_prefix_pin,
                has_suffix_pin=window.has_suffix_pin,
                has_spatial_mask=has_spatial_mask,
            ),
            scene_lora_source=scene_lora.patch_source_info(
                parsed,
                index,
                by_index,
                base_entry,
                base_dir=base_dir,
                folder=folder,
                manifest=manifest,
            ),
            audio_vae=audio_vae,
            patch_meta={
                "patch": patch_id,
                "box": box.id,
                "patch_kind": patch["kind"],
                "base_take": base_take,
                "base_played": base_played,
                "patch_window": patch_window_dict,
            },
            lora_overrides=active_loras,
        )
        segment.timeline = {
            "patch": patch_id,
            "box": box.id,
            "patch_kind": patch["kind"],
            "exit_mode": exit_mode,
            "audio_mode": stacks.normalize_audio_mode(patch.get("audio_mode")),
            "ref_mode": patch.get("ref_mode") or "video_ref",
            "in_frame": patch["in_frame"],
            "out_frame": patch["out_frame"],
            "base_take": base_take,
            "patch_window": patch_window_dict,
            "mode": patch_slots.mode,
            "seed": effective_seed,
        }
        if has_spatial_mask:
            segment.timeline["has_spatial_mask"] = True
        if norm_triggers:
            segment.timeline["trigger_words"] = norm_triggers
        if defer_full_video:
            segment.timeline["defer_full_video"] = True
        if window.is_full_clip:
            if "played" in base_entry:
                segment.timeline["played"] = base_entry["played"]
            if base_is_imported:
                segment.timeline["base_played"] = base_played
        if parsed.bridges:
            segment.timeline["splice"] = bridges.splice(parsed, known, folder=folder, manifest=manifest,
                                                        pin_target_audio=pin_target_audio)
            segment.bridge_splicer = bridges.splicer(parsed, known, pin_target_audio=pin_target_audio)
        if parsed.replacements:
            segment.timeline["replace"] = selections(folder, parsed, manifest, by_index, is_done, known)
        attach_soundtrack(segment.timeline, parsed, manifest)

        mode_label = "full-clip single-pass" if window.is_full_clip else f"windowed {run_frames}f"
        info = (
            f"Patch {patch_id} on clip {index + 1} ({box.id}): {patch_slots.mode.upper()}, {mode_label}, "
            f"snapped [{window.snapped_start}, {window.snapped_end}), exit={exit_mode}. Seed {effective_seed}."
        )
        status = _status(name, folder, parsed, manifest, is_done, known=known, pin_target_audio=pin_target_audio)
        status["rendering"] = {"kind": "patch", "id": patch_id, "box_id": box.id, "index": index + 1}
        return io.NodeOutput(positive, negative, latent, segment, effective_seed, final_prompt, info,
                             ui={"h3c_timeline": [status]})

    @classmethod
    def _render_keyframe_chunk_patch(cls, index, patch, parsed, *, name, folder, manifest, by_index, is_done, known,
                                     ref_image_size, complete, media, clip, vae, audio_vae, negative,
                                     connected_videos=(), render_seed=None, defer_full_video=False,
                                     pin_target_audio=False, trigger_words="", cal_vae=None):
        """Keyframe-first surgical still engine: Arm A visual chunk patch + `MiniMaxH3AddGuide` pinned at
        sampler-local `(context_frames + guide_frame) - window.output_start_l` for each anchor in
        `keyframe_guides` (ascending frame order) after prefix/suffix guide drops."""
        patch_id = patch["id"]
        in_frame, out_frame = patch["in_frame"], patch["out_frame"]

        raw_guides = patch.get("keyframe_guides")
        if isinstance(raw_guides, list):
            guides = raw_guides
        else:
            guides = [{"frame": patch.get("guide_frame"), "image": patch.get("keyframe_image")}]

        active_guides = []
        seen_frames = set()
        for entry in guides:
            if not isinstance(entry, dict):
                raise ValueError(f"H3 Timeline: keyframe patch {patch_id!r} guide entry must be an object")
            gf = entry.get("frame")
            if type(gf) is not int or not (in_frame <= gf < out_frame):
                raise ValueError(
                    f"H3 Timeline: keyframe patch {patch_id!r} guide_frame ({gf!r}) "
                    f"must be within [{in_frame}, {out_frame})"
                )
            if gf in seen_frames:
                raise ValueError(f"H3 Timeline: keyframe patch {patch_id!r} contains duplicate guide frame {gf}")
            seen_frames.add(gf)
            img = entry.get("image")
            if img:
                active_guides.append((gf, img))

        if not active_guides:
            raise ValueError(
                "H3 Timeline: generate or upload a guide still image before rendering this keyframe patch."
            )

        active_guides.sort(key=lambda pair: pair[0])
        loaded_guides = [(gf, shot_preview.load_patch_guide_image(img)[:1]) for gf, img in active_guides]

        base_out = cls._render_ai_chunk_patch(
            index,
            patch,
            parsed,
            name=name,
            folder=folder,
            manifest=manifest,
            by_index=by_index,
            is_done=is_done,
            known=known,
            ref_image_size=ref_image_size,
            complete=complete,
            media=media,
            clip=clip,
            vae=vae,
            audio_vae=audio_vae,
            negative=negative,
            connected_videos=connected_videos,
            render_seed=render_seed,
            defer_full_video=defer_full_video,
            pin_target_audio=pin_target_audio,
            trigger_words=trigger_words,
            cal_vae=cal_vae,
        )
        positive, neg_out, latent, segment, effective_seed, final_prompt, info = base_out.args
        window = patches.PatchWindow(**segment.timeline["patch_window"])
        resolved_guides = [
            (gf, patches.compute_keyframe_guide_index(window.context_frames, gf, window), pixels)
            for gf, pixels in loaded_guides
        ]
        target_indices = {frame_idx for _, frame_idx, _ in resolved_guides}
        positive = [
            [
                embedding,
                {
                    **meta,
                    "minimax_keyframes": [
                        kf
                        for kf in meta.get("minimax_keyframes", [])
                        if kf.get("resolved_frame_index") not in target_indices
                    ],
                },
            ]
            for embedding, meta in positive
        ]
        for _gf, frame_idx, pixels in resolved_guides:
            positive = conditioning._core().MiniMaxH3AddGuide.execute(
                positive, latent, frame_idx, vae=vae, image=pixels
            ).args[0]
        if isinstance(segment.protection_source, dict) and segment.protection_source.get("status") == "ready":
            segment.protection_source["capstone_suppressed"] = "Patch keyframe guide owns the target pose."
        guide_frames = [gf for gf, _, _ in resolved_guides]
        segment.timeline["patch_kind"] = "keyframe_chunk"
        segment.timeline["guide_frame"] = guide_frames[0]
        segment.timeline["guide_frames"] = guide_frames
        if isinstance(segment.patch_meta, dict):
            segment.patch_meta["patch_kind"] = "keyframe_chunk"
            segment.patch_meta["guide_frame"] = guide_frames[0]
            segment.patch_meta["guide_frames"] = guide_frames
        if len(resolved_guides) == 1:
            info = f"{info} Guide frame {guide_frames[0]} (index {resolved_guides[0][1]})."
        else:
            summary = ", ".join(f"{gf} (index {idx})" for gf, idx, _ in resolved_guides)
            info = f"{info} Guide frames {summary}."
        return io.NodeOutput(
            positive, neg_out, latent, segment, effective_seed, final_prompt, info,
            ui=base_out.ui,
        )

    @classmethod
    def _render_audio_patch(cls, index, patch, parsed, *, name, folder, manifest, by_index, is_done, known,
                            ref_image_size, complete, media, clip, vae, audio_vae, negative,
                            connected_videos=(), render_seed=None, defer_full_video=False,
                            pin_target_audio=False, trigger_words="", cal_vae=None):
        """Arm D audio-only patch engine: video locked (`video_mask = 0`), exact 40 Hz audio ticks unmasked
        (`audio_mask = 1.0` strictly on `[rel_in_tick:rel_out_tick]`), T2VA by default (zero `<Video 1>` ref),
        `H3C_ContinuityProtection` passthrough, and lazy video/audio decode flags for `H3C_SaveSegment`."""
        from dataclasses import asdict

        reencode_vae = cal_vae if cal_vae is not None else vae

        box = parsed.boxes[index]
        patch_id = patch["id"]
        audio_mode = patch.get("audio_mode") or "mute"
        if audio_mode in ("mute", "duck"):
            raise ValueError(
                f"H3 Timeline: audio patch {patch_id!r} uses CPU mode {audio_mode!r} "
                "and does not require GPU rendering"
            )
        if audio_mode != "ai_audio_only":
            raise ValueError(
                f"H3 Timeline: audio patch {patch_id!r} has unsupported audio_mode {audio_mode!r}"
            )
        raw_prompt = (patch.get("prompt") or "").strip()
        if not raw_prompt:
            raise ValueError(f"H3 Timeline: audio patch {patch_id!r} requires a non-empty prompt")

        base_resolved = stacks._resolve_base_entry(folder, parsed, manifest, index)
        if base_resolved is None:
            raise ValueError(f"H3 Timeline: render clip {index + 1} before rendering patch {patch_id!r}")
        base_dir, base_entry = base_resolved
        audio_resolved = stacks._resolve_audio_base_entry(
            folder, parsed, manifest, index, base_pair=(base_dir, base_entry)
        )
        audio_dir, audio_entry = audio_resolved if audio_resolved is not None else (base_dir, base_entry)
        has_audio_override = audio_entry is not base_entry or audio_dir != base_dir
        width, height = known["width"], known["height"]
        base_ctx = int(base_entry.get("context_frames") or 0)
        base_take = base_entry.get("created")
        base_is_imported = _is_imported_entry(base_entry) or not store.has_segment_latents(base_dir, base_entry)
        eff_base_ctx = 0 if base_is_imported else base_ctx
        if base_is_imported:
            if not store.has_segment_media(base_dir, base_entry):
                raise ValueError(
                    f"H3 Timeline: clip {index + 1} is missing imported media required to render patch {patch_id!r}"
                )
            run_video, run_audio, win, _ = imported_videos.resolve_audio_patch_latents(
                folder,
                base_dir,
                base_entry,
                width,
                height,
                reencode_vae,
                audio_vae,
                in_frame=patch["in_frame"],
                out_frame=patch["out_frame"],
                max_frames=parsed.max_frames,
                carry_audio=(not has_audio_override),
            )
        else:
            if not store.has_segment_latents(base_dir, base_entry):
                raise ValueError(f"H3 Timeline: clip {index + 1} is missing saved latents required to render patch {patch_id!r}")
            src_video, src_audio = store.load_segment_latents(base_dir, base_entry)
            base_w, base_h = latents.pixel_size(src_video)
            if (base_w, base_h) != (width, height):
                raise ValueError(
                    f"H3 Timeline: clip {index + 1} was rendered at {base_w}x{base_h}, not {width}x{height}; "
                    "match Timeline resolution to patch it"
                )
            total_l = timing.frames_for_tokens(src_video.shape[2])
            rendered_frames = total_l - base_ctx
            try:
                win = patches.compute_audio_tick_window(
                    rendered_frames=rendered_frames,
                    context_frames=base_ctx,
                    in_frame=patch["in_frame"],
                    out_frame=patch["out_frame"],
                    total_audio_ticks=int(src_audio.shape[-1]),
                    max_frames=patches.MAX_FRAMES,
                )
            except ValueError:
                if parsed.max_frames > patches.MAX_FRAMES:
                    win = patches.compute_audio_tick_window(
                        rendered_frames=rendered_frames,
                        context_frames=base_ctx,
                        in_frame=patch["in_frame"],
                        out_frame=patch["out_frame"],
                        total_audio_ticks=int(src_audio.shape[-1]),
                        max_frames=parsed.max_frames,
                    )
                else:
                    raise

            if win.is_full_clip:
                run_video, run_audio = src_video[:1], src_audio[:1]
            else:
                run_video, run_audio = latents.window(src_video, src_audio, win.output_start_l, win.run_frames)

        if has_audio_override:
            run_audio = _resolve_patch_audio_window(
                audio_dir,
                audio_entry,
                win.output_start_l - eff_base_ctx,
                win.run_frames,
                expected_ticks=int(run_audio.shape[-1]),
                audio_vae=audio_vae,
                ref_tensor=run_audio,
                patch_id=patch_id,
            )

        clean_prompt = rules.without_disabled_refs(raw_prompt, parsed.disabled_refs)
        aud_slots = sorted(
            {slot for kind, slot in rules.mentions(clean_prompt) if kind == "audio"},
            key=rules.slot_number,
        )
        core = conditioning._core()
        if aud_slots:
            _, box_audios = media(parsed, index)
            assigned = {
                ref["slot"]: ref
                for ref in parsed.refmods
                if ref.get("strength", 1) > 0 and ref.get("kind") == "audio"
            }
            mods = [assigned[slot] for slot in aud_slots if slot in assigned]
            mod_slots = {ref["slot"] for ref in mods}
            raw_aud_slots = [slot for slot in aud_slots if slot not in mod_slots]
            if parsed.voice_clips and raw_aud_slots:
                sent_voices = sorted(
                    (
                        clip["slot"] for clip in parsed.voice_clips
                        if clip["slot"] in raw_aud_slots
                        and not rules.reference_disabled(clip["slot"], parsed.disabled_refs)
                        and clip["slot"] not in parsed.reference_replacements
                    ),
                    key=rules.slot_number,
                )
                if sent_voices and audio_vae is None:
                    raise ValueError(
                        f"H3 Timeline: patch {patch_id!r} sends {voice_clips.title(parsed, sent_voices[0])}, "
                        "so connect an audio VAE to Timeline"
                    )
                missing_auds = [slot for slot in sent_voices if slot not in box_audios]
                if missing_auds:
                    extra_auds = voice_clips.load_slots(parsed, missing_auds, {}, label=f"patch {patch_id!r}")
                    if extra_auds:
                        box_audios = {**box_audios, **extra_auds}
            for slot in aud_slots:
                if slot not in box_audios and slot not in assigned:
                    listed = ", ".join(sorted(box_audios, key=rules.slot_number)) or "none"
                    raise ValueError(
                        f"H3 Timeline: patch {patch_id!r} mentions @{slot}, but {slot} is not connected "
                        f"(connected audio slots: {listed})"
                    )
            if len(raw_aud_slots) > rules.MAX_REF_AUDIOS:
                raise ValueError(
                    f"H3 Timeline: patch {patch_id!r} mentions {len(raw_aud_slots)} audios; "
                    f"H3 takes at most {rules.MAX_REF_AUDIOS}"
                )
            audio_tags = {slot: f"<Audio {num}>" for num, slot in enumerate(raw_aud_slots, 1)}
            for offset, ref in enumerate(mods, len(raw_aud_slots) + 1):
                audio_tags[ref["slot"]] = f"<Audio {offset}>"
            final_prompt = rules.MENTION.sub(
                lambda m: audio_tags.get(f"{m.group(1).lower()}{int(m.group(2))}", m.group(0)),
                clean_prompt,
            )
            final_prompt = re.sub(
                r"(?<![\w@])(audio)(\d+)(?!\w)",
                lambda m: audio_tags.get(f"{m.group(1).lower()}{int(m.group(2))}", m.group(0)),
                final_prompt,
                flags=re.IGNORECASE,
            )
            active_loras = rules.active_lora_overrides(box.lora_overrides)
            patched_clip = continuity.apply_clip_loras_to_clip(clip, active_loras)
            eff_clip, mod_blocks = refmods.prepare(patched_clip, vae, mods) if mods else (patched_clip, [])
            positive, _ = core.MiniMaxH3ReferenceToVideo.execute(
                eff_clip,
                final_prompt,
                width,
                height,
                win.run_frames,
                ref_image_size=ref_image_size,
                vae=vae,
                audio_vae=audio_vae,
                ref_images=None,
                ref_videos=None,
                ref_video_audios=None,
                ref_audios={f"ref_audio_{i}": box_audios[slot] for i, slot in enumerate(raw_aud_slots, 1)} or None,
            ).args
            if mod_blocks:
                positive = [
                    [embedding, {**meta, "minimax_refs": list(meta.get("minimax_refs", [])) + mod_blocks}]
                    for embedding, meta in positive
                ]
            mode = "ref2va"
        else:
            active_loras = rules.active_lora_overrides(box.lora_overrides)
            patched_clip = continuity.apply_clip_loras_to_clip(clip, active_loras)
            final_prompt = clean_prompt
            positive, _ = core.MiniMaxH3ImageToVideo.execute(
                patched_clip, vae, final_prompt, width, height, win.run_frames
            ).args
            mode = "t2va"

        latent = latents.build_audio_patch(run_video, run_audio, win.rel_in_tick, win.rel_out_tick)
        audio_window_dict = asdict(win)
        audio_window_dict["context_frames"] = base_ctx
        effective_seed = (
            render_seed if render_seed is not None
            else (patch["seed"] if patch.get("seed") is not None else box.seed)
        )
        sequence = continuity.SequenceRef(name, folder, index + 1, base_entry, None, None)
        segment = continuity.SegmentPlan(
            sequence=sequence,
            context_frames=base_ctx,
            carried_ticks=0,
            frames=win.run_frames,
            latent_size=tuple(run_video.shape[3:]),
            carried_video=run_video,
            carried_audio=None,
            description=final_prompt,
            preserve_following=True,
            timeline_complete=complete,
            carried_audio_start=0,
            box_order=[b.id for b in parsed.boxes],
            restack=stacks.restacker(parsed, len(parsed.boxes)),
            protection_source={"status": "skip", "reason": "Audio-only patch"},
            scene_lora_source={"status": "skip", "reason": "Audio-only patch"},
            audio_vae=audio_vae,
            patch_meta={
                "patch": patch_id,
                "box": box.id,
                "patch_kind": "audio_patch",
                "base_take": base_take,
                "audio_window": audio_window_dict,
            },
            lora_overrides=active_loras,
        )
        segment.timeline = {
            "patch": patch_id,
            "box": box.id,
            "patch_kind": "audio_patch",
            "audio_mode": "ai_audio_only",
            "base_take": base_take,
            "in_frame": patch["in_frame"],
            "out_frame": patch["out_frame"],
            "in_tick": win.in_tick,
            "out_tick": win.out_tick,
            "rel_in_tick": win.rel_in_tick,
            "rel_out_tick": win.rel_out_tick,
            "output_start_l": win.output_start_l,
            "audio_window": audio_window_dict,
            "mode": mode,
            "skip_video_decode": True,
            "use_raw_audio_vae": (audio_vae is not None),
            "audio_only": True,
            "seed": effective_seed,
        }
        if defer_full_video:
            segment.timeline["defer_full_video"] = True
        if "played" in base_entry:
            segment.timeline["played"] = base_entry["played"]
        if parsed.bridges:
            segment.timeline["splice"] = bridges.splice(parsed, known, folder=folder, manifest=manifest,
                                                        pin_target_audio=pin_target_audio)
            segment.bridge_splicer = bridges.splicer(parsed, known, pin_target_audio=pin_target_audio)
        if parsed.replacements:
            segment.timeline["replace"] = selections(folder, parsed, manifest, by_index, is_done, known)
        attach_soundtrack(segment.timeline, parsed, manifest)

        mode_label = "full-clip" if win.is_full_clip else f"windowed {win.run_frames}f"
        info = (
            f"Audio patch {patch_id} on clip {index + 1} ({box.id}): {mode.upper()} (video locked), {mode_label}, "
            f"frames [{patch['in_frame']}, {patch['out_frame']}) -> ticks [{win.in_tick}:{win.out_tick}]. "
            f"Seed {effective_seed}."
        )
        status = _status(name, folder, parsed, manifest, is_done, known=known, pin_target_audio=pin_target_audio)
        status["rendering"] = {"kind": "patch", "id": patch_id, "box_id": box.id, "index": index + 1}
        return io.NodeOutput(positive, negative, latent, segment, effective_seed, final_prompt, info,
                             ui={"h3c_timeline": [status]})

    @classmethod
    def layer(cls, state, parsed, name, folder, manifest, by_index, is_done, known, bridge_known, complete, media,
              clip, vae, audio_vae, negative, *, render_seed=None, defer_full_video=False, pin_target_audio=False,
              trigger_words="", cal_vae=None, take_index=None):
        """Renders the video of `state` as a fresh generation of its clip's time, planned on the layer view."""
        reencode_vae = cal_vae if cal_vae is not None else vae
        index, item = state.index, state.layer
        width, height, context, carry_audio, ref_image_size, audio_context_frames = (known[key] for key in (
            "width", "height", "context_frames", "carry_audio", "ref_image_size", "audio_context_frames"))
        view = layers.view(parsed, index, item)
        images, audios = media(view, index)
        plan = layers.plan(parsed, index, item, context, carry_audio, width, height, ref_image_size, images, audios,
                           audio_context_frames=audio_context_frames, trigger_words=trigger_words)
        hashes = MediaHashes(images, audios)
        layer_entries = _layer_entries(manifest)
        if take_index is None:
            take_index = stacks.TakeIndex(folder)
        memories = visual_memory.records(
            view, index, folder, by_index, is_done, width, height, layer_entries,
            manifest=manifest, take_index=take_index,
        )
        memory_args = {}
        if memories:
            memory_args["memories"] = visual_memory.load(
                folder, by_index, memories, layer_entries, vae=reencode_vae, width=width, height=height,
                manifest=manifest, take_index=take_index, timeline=view,
            )
            memory_args["memory_frames"] = [record.get("frames") for record in memories]
            memory_args["memory_pixels"] = visual_memory.load_pixels(
                folder, by_index, memories, layer_entries, manifest=manifest, take_index=take_index, timeline=view,
            )
            plan.prompt = visual_memory.box_prompt(view, index, context, plan, memories,
                                                   trigger_words=trigger_words)
        guides = rules.frame_guides(view, index, context)
        end = plan.frames - 1
        endpoint_files = {("first" if frame == 0 else "last"): file for frame, file in guides if frame in (0, end)}
        if endpoint_files:
            memory_args["endpoint_images"] = {key: shot_preview.load_image(file) for key, file in endpoint_files.items()}
        active_loras = rules.active_lora_overrides(parsed.boxes[index].lora_overrides)
        eff_clip = continuity.apply_clip_loras_to_clip(clip, active_loras)
        positive, latent = conditioning.encode(plan, eff_clip, vae, audio_vae, width, height, ref_image_size, images, audios,
                                               **memory_args)
        positive = shot_preview.add_guides(positive, latent, vae, [(frame, file) for frame, file in guides
                                                                   if frame not in (0, end)])
        sequence = continuity.SequenceRef(name, folder, index + 1, None, None, None)
        latent, positive, negative, segment, _ = continuity.prepare_segment(
            sequence, latent, context, carry_audio, positive, negative, node="H3 Timeline",
            audio_context_frames=audio_context_frames, audio_feather=parsed.audio_feather)
        from . import scene_lora
        segment.scene_lora_source = scene_lora.layer_source_info(
            parsed, index, by_index, is_done, folder=folder, manifest=manifest, take_index=take_index
        )
        segment.preserve_following = True
        segment.box_order = [box.id for box in parsed.boxes]
        segment.restack = stacks.restacker(parsed, len(parsed.boxes))
        segment.description = plan.prompt
        segment.lora_overrides = active_loras
        effective_seed = render_seed if render_seed is not None else item["seed"]
        seeded_item = item if effective_seed == item["seed"] else {**item, "seed": effective_seed}
        segment.timeline = {"layer": item["id"], "box": parsed.boxes[index].id,
                            "layout": layers.layer_key(parsed, index, seeded_item, context), "mode": plan.slots.mode,
                            "settings": plan.settings, "media": hashes.of(plan.slots),
                            "references": hashes.of(plan.slots, keyframes=False), "seed": effective_seed,
                            "layer_ids": layers.ids(parsed)}
        if defer_full_video:
            segment.timeline["defer_full_video"] = True
        if plan.generated > plan.frames:
            segment.timeline["played"] = plan.frames
        if memories:
            segment.timeline["memories"] = memories
        if parsed.bridges:
            segment.timeline["splice"] = bridges.splice(parsed, bridge_known, folder=folder, manifest=manifest,
                                                        pin_target_audio=pin_target_audio)
            segment.bridge_splicer = bridges.splicer(parsed, bridge_known, pin_target_audio=pin_target_audio)
        if parsed.replacements:
            segment.timeline["replace"] = selections(folder, parsed, manifest, by_index, is_done, bridge_known)
        attach_soundtrack(segment.timeline, parsed, manifest)
        segment.timeline_complete = complete
        label = layers.label(parsed, index, item["id"])
        info = (f"Clip {index + 1} video {label}: {plan.slots.mode.upper()}, a fresh generation of the clip's "
                f"{plan.frames} frames ({timing.seconds(plan.frames):.2f} s). Seed {effective_seed}.")
        if state.entry is not None:
            info += " Saving it moves its earlier take to takes/."
        info = " ".join([info, *plan.notes])
        status = _status(name, folder, parsed, manifest, is_done, known=bridge_known, pin_target_audio=pin_target_audio)
        status["rendering"] = {"kind": "layer", "id": item["id"], "box_id": parsed.boxes[index].id, "index": index + 1}
        return io.NodeOutput(positive, negative, latent, segment, effective_seed, plan.prompt, info,
                             ui={"h3c_timeline": [status]})

    @classmethod
    def bridge(cls, state, parsed, name, folder, manifest, by_index, is_done, known, complete,
               clip, vae, audio_vae, ref_image_size, negative, *, render_seed=None, defer_full_video=False,
               audios=None, pin_target_audio=False, trigger_words="", cal_vae=None):
        """Renders the bridge of `state` between the effective visible edges of its two boxes."""
        reencode_vae = cal_vae if cal_vae is not None else vae
        before_idx = rules.previous_index(parsed, state.index)
        after_idx = state.index
        before_pair = stacks._resolve_base_entry(folder, parsed, manifest, before_idx)
        after_pair = stacks._resolve_base_entry(folder, parsed, manifest, after_idx)
        before_dir, before = before_pair if before_pair is not None else (folder, by_index[before_idx + 1])
        after_dir, after = after_pair if after_pair is not None else (folder, by_index[after_idx + 1])
        width, height, context, carry_audio = (known[key] for key in ("width", "height", "context_frames", "carry_audio"))
        audio_context_frames = known.get('audio_context_frames', 0)
        effective_seed = render_seed if render_seed is not None else state.bridge["seed"]
        bridge_spec = state.bridge if effective_seed == state.bridge["seed"] else {**state.bridge, "seed": effective_seed}
        plan = bridges.plan(parsed, bridge_spec, context, carry_audio, width, height, before, after,
                            audio_context_frames=audio_context_frames, trigger_words=trigger_words)
        if bridges.bridge_mode(bridge_spec) in ("flf2va", "edit"):
            return _render_flf2va_bridge(
                state, parsed, name, folder, manifest, by_index, is_done, known, complete,
                clip, vae, audio_vae, ref_image_size, negative,
                before_idx=before_idx, after_idx=after_idx,
                before_dir=before_dir, before=before, after_dir=after_dir, after=after,
                bridge_spec=bridge_spec, plan=plan, effective_seed=effective_seed,
                audios=audios, pin_target_audio=pin_target_audio, defer_full_video=defer_full_video,
                cal_vae=reencode_vae,
            )
        c_frames = plan.carried
        e_frames = plan.generated - plan.carried - plan.frames
        video, audio, before_edited = _resolve_bridge_edge(
            folder, parsed, manifest, before_idx, c_frames, "before", width, height, carry_audio, reencode_vae, audio_vae,
        )
        next_video, next_audio, after_edited = _resolve_bridge_edge(
            folder, parsed, manifest, after_idx, e_frames, "after", width, height, carry_audio, reencode_vae, audio_vae,
        )
        positive, latent = conditioning.encode(plan, clip, vae, audio_vae, width, height, ref_image_size, {}, {})
        sequence = continuity.SequenceRef(name, folder, state.index + 1, before, video, audio)
        latent, positive, negative, segment, _ = continuity.prepare_segment(
            sequence, latent, c_frames, carry_audio, positive, negative, node="H3 Timeline",
            audio_context_frames=audio_context_frames,
        )
        latent, segment.ending_video, segment.ending_audio = latents.build_ending(
            latent, next_video, next_audio, e_frames, carry_audio, segment.context_frames,
        )
        segment.preserve_following = True
        segment.box_order = [item.id for item in parsed.boxes]
        has_edits = any(stacks.has_clip_edits(parsed, i) for i in range(len(parsed.boxes)))
        segment.restack = stacks.restacker(parsed, len(parsed.boxes)) if parsed.layers or parsed.tracks is not None or rules.has_disabled_clips(parsed) or has_edits else None
        segment.description = plan.prompt
        segment.timeline = bridges.record(
            folder, parsed, bridge_spec, plan, before, after, known, manifest=manifest,
            before_index=before_idx, after_index=after_idx,
            before_dir=before_dir, after_dir=after_dir,
            used_edited_edge=before_edited or after_edited,
            pin_target_audio=pin_target_audio,
        )
        segment.bridge_splicer = bridges.splicer(parsed, known, pin_target_audio=pin_target_audio)
        if defer_full_video:
            segment.timeline["defer_full_video"] = True
        if parsed.replacements:
            segment.timeline["replace"] = selections(folder, parsed, manifest, by_index, is_done, known)
        attach_soundtrack(segment.timeline, parsed, manifest)
        segment.timeline_complete = complete
        n = after_idx + 1
        prev_n = before_idx + 1
        info = (f"Bridge before box {n}: {plan.frames} new frames, from box {prev_n}'s last {c_frames} frames "
                f"to box {n}'s first {e_frames}. Seed {effective_seed}.")
        if state.entry is not None:
            info += " Saving it moves its earlier take to takes/."
        status = _status(name, folder, parsed, manifest, is_done, known=known, pin_target_audio=pin_target_audio)
        status["rendering"] = {
            "kind": "bridge",
            "id": state.bridge["before"],
            "index": after_idx + 1,
            "mode": bridges.bridge_mode(bridge_spec),
        }
        return io.NodeOutput(positive, negative, latent, segment, effective_seed, plan.prompt, info,
                             ui={"h3c_timeline": [status]})

    @classmethod
    def replace(cls, state, parsed, name, folder, manifest, by_index, is_done, known,
                clip, vae, audio_vae, ref_image_size, negative, *, pin_target_audio=False, trigger_words="",
                cal_vae=None):
        """Renders a candidate for the reviewed replacement of `state` from the footage that survives around it."""
        reencode_vae = cal_vae if cal_vae is not None else vae
        before, after = by_index[rules.previous_index(parsed,state.index)+1], by_index[state.index + 1]
        width, height, context, carry_audio = (known[key] for key in ("width", "height", "context_frames", "carry_audio"))
        audio_context_frames = known.get('audio_context_frames', 0)
        plan = replacement_candidates.plan(parsed, state, width, height, context, carry_audio,
                                           audio_context_frames=audio_context_frames, trigger_words=trigger_words)
        positive, latent = conditioning.encode(plan, clip, vae, audio_vae, width, height, ref_image_size, {}, {})
        latent, positive, negative, segment = replacement_candidates.prepare(
            state, latent, positive, negative, (name, folder, state.index + 1, before),
            store.load_segment_latents(folder, before), store.load_segment_latents(folder, after), reencode_vae, carry_audio,
            audio_context_frames=audio_context_frames)
        shape, bridge = state.geometry, state.bridge
        segment.description = plan.prompt
        segment.timeline = {"replacement": bridge["before"], "region": state.region, "recipe": state.recipe,
                            "settings": plan.settings, "from": bridges.link(folder, before),
                            "to": bridges.link(folder, after), "left": shape.left, "right": shape.right,
                            "windows": [list(shape.left_window), list(shape.right_window)],
                            "played": shape.frames, "seed": bridge["seed"]}
        if parsed.bridges:
            segment.timeline["splice"] = bridges.splice(parsed, known, folder=folder, manifest=manifest,
                                                        pin_target_audio=pin_target_audio)
        attach_soundtrack(segment.timeline, parsed, manifest)
        n = state.index + 1
        info = (f"Replacement candidate before box {n}: {shape.frames} frames in place of the last {shape.left} of box "
                f"{n - 1} and the first {shape.right} of box {n}, from box {n - 1}'s surviving {shape.context_frames} "
                f"frames to box {n}'s next {shape.ending_frames}. Seed {bridge['seed']}. It plays in the full video "
                "only once you select it.")
        status = _status(name, folder, parsed, manifest, is_done, known=known, pin_target_audio=pin_target_audio)
        status["rendering"] = {"kind": "replacement", "id": bridge["before"], "index": state.index + 1}
        return io.NodeOutput(positive, negative, latent, segment, bridge["seed"], plan.prompt, info,
                             ui={"h3c_timeline": [status]})

    @staticmethod
    def _load_gpu_flatten_context_frames(
        folder, parsed, manifest, index, base_entry, base_video, out_ctx, width, height, vae
    ):
        """Return `(out_ctx, height, width, 3)` float RGB context frames from `vae.decode(base_video)` or clean predecessor tail, or None."""
        from fractions import Fraction
        import av
        import numpy as np
        import torch
        from . import color as color_mod, media as media_mod

        if out_ctx <= 0:
            return None

        raw_vae = _unwrap_vae(vae)
        if base_video is not None and raw_vae is not None and callable(getattr(raw_vae, "decode", None)):
            ctx_tokens = timing.tokens_for_frames(out_ctx)
            if base_video.ndim == 5 and base_video.shape[2] >= ctx_tokens:
                try:
                    from comfy import model_management
                    interrupt_exc = getattr(model_management, "InterruptProcessingException", None)
                    if not (isinstance(interrupt_exc, type) and issubclass(interrupt_exc, BaseException)):
                        interrupt_exc = ()
                except ImportError:
                    interrupt_exc = ()
                decoded_px = None
                try:
                    with torch.no_grad():
                        decoded_px = raw_vae.decode(base_video[:1, :, :ctx_tokens])
                except interrupt_exc:
                    raise
                except Exception as exc:
                    _LOGGER.warning(
                        "H3 Timeline: GPU Flatten context vae.decode failed (%s); falling back to predecessor MP4.",
                        exc,
                    )
                if decoded_px is not None:
                    ctx_t = decoded_px.reshape(-1, *decoded_px.shape[-3:])[..., :3].detach().float().cpu().clamp(0.0, 1.0)
                    if ctx_t.shape[0] > 0:
                        if ctx_t.shape[1] != height or ctx_t.shape[2] != width:
                            ctx_t = torch.nn.functional.interpolate(
                                ctx_t.movedim(-1, 1), size=(height, width), mode="bilinear", align_corners=False
                            ).movedim(1, -1)
                        return media_mod.fit_frame_count(ctx_t, out_ctx)

        carried_from = base_entry.get("carried_from") if isinstance(base_entry, dict) else None
        pred_dir, pred = None, None
        if carried_from:
            found = stacks._find_take_by_created(folder, manifest, carried_from)
            if found is not None:
                pred_dir, pred = found
        elif parsed is not None:
            prev_idx = rules.previous_index(parsed, index, adjacent=True)
            if prev_idx is not None:
                found = stacks._resolve_base_entry(folder, parsed, manifest, prev_idx)
                if found is not None:
                    pred_dir, pred = found

        if (
            pred_dir
            and isinstance(pred, dict)
            and isinstance(pred.get("video"), dict)
            and pred["video"].get("file")
            and not box_checks.is_post_processed_video(pred)
        ):
            pred_path = os.path.join(pred_dir, pred["video"]["file"])
            if os.path.isfile(pred_path):
                _, _, _, _, pred_rate, pred_space = media_mod._signature(pred_path)
                pred_count = media_mod._source_frames(pred_path, 0, None)
                pred_picks, _ = media_mod._picks(0, pred_count, pred_rate, Fraction(timing.FPS), Fraction(0))
                if pred_picks:
                    if len(pred_picks) >= out_ctx:
                        tail_picks = pred_picks[-out_ctx:]
                    else:
                        tail_picks = pred_picks[:1] * (out_ctx - len(pred_picks)) + pred_picks
                    decoded_ctx = []
                    pos, last_rgb = 0, None
                    with av.open(pred_path) as container:
                        for number, frame in enumerate(container.decode(video=0)):
                            if pos >= len(tail_picks):
                                break
                            if number < tail_picks[pos]:
                                continue
                            last_rgb = media_mod._frame_to_rgb(frame, pred_space, "sRGB", width, height, color_mod)
                            while pos < len(tail_picks) and tail_picks[pos] == number:
                                decoded_ctx.append(last_rgb)
                                pos += 1
                    while pos < len(tail_picks) and last_rgb is not None:
                        decoded_ctx.append(last_rgb)
                        pos += 1
                    if len(decoded_ctx) == out_ctx:
                        return torch.from_numpy(np.stack(decoded_ctx, axis=0)).float()
        return None

    @classmethod
    def flatten(cls, index, parsed, name, folder, manifest, width, height, context, carry_audio, ref_image_size,
                audio_context_frames, clip, vae, audio_vae, negative, *, defer_full_video=False,
                pin_target_audio=False, trigger_words=""):
        """GPU Flatten (Tier 2): encode clip `index`'s composited `stack@<clip_id>.mp4` + waveform through Video VAE
        and Audio VAE into real H3 latents with all-zero noise_mask and lazy video/audio skip flags."""
        import copy
        import torch
        import comfy.nested_tensor
        from . import chunked_encode, flatten as flatten_mod

        box = parsed.boxes[index]
        plan = flatten_mod.build_gpu_flatten_plan(folder, parsed, manifest, index)
        base_pair = stacks._resolve_base_entry(folder, parsed, manifest, index)
        base_dir, base_entry = base_pair if base_pair is not None else (folder, None)
        audio_pair = stacks._resolve_audio_base_entry(folder, parsed, manifest, index, base_pair=base_pair)
        audio_dir, audio_entry = audio_pair if audio_pair is not None else (base_dir, base_entry)
        trim_in, trim_end, base_played = stacks._box_trim(parsed, index)
        active = stacks._active_patches(folder, parsed, manifest, index, base_entry) if base_entry is not None else []
        cont = flatten_mod.resolve_flatten_continuity(
            base_dir,
            base_entry,
            audio_entry,
            trim_in,
            active,
            freeze=stacks._box_freeze(parsed, index),
            retimed=stacks._is_retimed(parsed, index),
            switch=stacks._switch(parsed, index, None),
            clip_id=box.id,
            require_base_latents=True,
            require_overlap=True,
        )

        stack_entry = stacks.ensure_clip_stack(folder, parsed, manifest, index, crf=FULL_VIDEO_CRF)
        if stack_entry is None or not stack_entry.get("video"):
            raise ValueError(f"H3 Timeline: clip {index + 1} has no composited video to flatten")
        stack_dir = folder if stack_entry is not base_entry else base_dir

        visible = plan["visible_frames"]
        out_ctx = cont.out_ctx
        incoming_video_intact = cont.incoming_video_intact
        incoming_audio_intact = cont.incoming_audio_intact
        carried_from = cont.carried_from
        audio_carried_from = cont.audio_carried_from
        audio_pin = cont.audio_pin
        overlap_source = cont.overlap_source
        overlap_meta = cont.overlap_meta
        base_ctx = int(base_entry.get("context_frames") or 0) if isinstance(base_entry, dict) else 0

        cal_wrapper = vae if _is_calibrated_vae_wrapper(vae) else None
        raw_vae = _unwrap_vae(vae)

        base_video = None
        ctx_frames_t = None
        ctx_tokens = 0
        if out_ctx > 0 and incoming_video_intact and base_entry is not None:
            ctx_tokens = timing.tokens_for_frames(out_ctx)
            loaded_v, _ = store.load_segment_latents(base_dir, base_entry)
            if (
                loaded_v is not None
                and loaded_v.ndim == 5
                and loaded_v.shape[2] >= ctx_tokens
                and tuple(loaded_v.shape[3:]) == (height // 16, width // 16)
            ):
                base_video = loaded_v[:1]
                ctx_frames_t = cls._load_gpu_flatten_context_frames(
                    folder, parsed, manifest, index, base_entry, base_video, out_ctx, width, height, raw_vae
                )
            if base_video is None or ctx_frames_t is None:
                out_ctx = 0
                ctx_tokens = 0
                incoming_video_intact = False
                incoming_audio_intact = False
                carried_from = None
                audio_carried_from = None
                audio_pin = None
                overlap_source = None
                overlap_meta = None
                base_video = None
                ctx_frames_t = None

        grid_frames = flatten_mod._grid_frames_for(out_ctx + visible)
        video_aliases, audio_aliases = flatten_mod.resolve_flatten_outgoing_lineage(
            base_entry,
            audio_entry,
            base_played,
            trim_in,
            trim_end,
            out_ctx,
            active,
            freeze=stacks._box_freeze(parsed, index),
            retimed=stacks._is_retimed(parsed, index),
            switch=stacks._switch(parsed, index, None),
            clip_id=box.id,
        )

        video_path = os.path.join(stack_dir, stack_entry["video"]["file"])
        video_latent, _ = chunked_encode.encode_video_file(
            video_path,
            start_frame=stacks.head_handle_frames(stack_entry),
            frame_count=visible,
            grid_frames=grid_frames,
            width=width,
            height=height,
            vae=raw_vae,
            prefix_frames=ctx_frames_t,
            return_frames=False,
            check_cancel=check_interrupted,
            error_context="flattened clip",
        )
        preserve_prefix = 0
        if (
            out_ctx > 0
            and base_video is not None
            and base_video.shape[2] >= ctx_tokens
            and base_video.shape[3:] == video_latent.shape[3:]
        ):
            video_latent = video_latent.clone()
            video_latent[:, :, :ctx_tokens] = base_video[:1, :, :ctx_tokens].to(
                device=video_latent.device, dtype=video_latent.dtype
            )
            preserve_prefix = ctx_tokens
        if cal_wrapper is not None and float(getattr(cal_wrapper, "strength", 0.0)) > 0.0:
            if hasattr(cal_wrapper, "calibrate") and callable(cal_wrapper.calibrate):
                video_latent = cal_wrapper.calibrate(video_latent, preserve_prefix_tokens=preserve_prefix)
            elif getattr(cal_wrapper, "_calibrator", None) is not None:
                with torch.no_grad():
                    video_latent = cal_wrapper._calibrator(
                        video_latent,
                        abs_offset=int(getattr(cal_wrapper, "abs_offset", 0)),
                        strength=float(cal_wrapper.strength),
                        preserve_prefix_tokens=preserve_prefix,
                    )

        expected_ticks = timing.ticks_for_frames(grid_frames)
        stack_sr = stack_entry.get("audio_sample_rate")
        stack_wave = store.load_waveform(stack_dir, stack_entry) if stack_sr else None
        if stack_wave is not None and stack_sr:
            if plan["needs_audio_vae"]:
                if audio_vae is None:
                    raise ValueError("H3 Timeline: connect audio_vae to GPU-flatten composited audio")
                wave, wave_sr = flatten_mod._build_flattened_waveform(
                    folder, stack_dir, stack_entry, audio_dir, audio_entry or {}, out_ctx, visible
                )
                if wave is None or not wave_sr:
                    wave, wave_sr = stack_wave.float().cpu(), int(stack_sr)
                audio_latent = chunked_encode.encode_audio_chunked(
                    audio_vae,
                    wave,
                    int(wave_sr),
                    grid_frames,
                    check_cancel=check_interrupted,
                )
                if (
                    out_ctx > 0
                    and incoming_audio_intact
                    and audio_entry is not None
                    and store.has_segment_latents(audio_dir, audio_entry)
                ):
                    _, base_audio_raw = store.load_segment_latents(audio_dir, audio_entry)
                    ctx_ticks = timing.ticks_for_frames(out_ctx)
                    base_prefix = flatten_mod.slice_audio_latent_window(
                        base_audio_raw,
                        audio_entry,
                        0,
                        out_ctx,
                        out_ctx,
                        base_context_frames=base_ctx,
                        strict=False,
                    )
                    if base_prefix.shape[-1] >= ctx_ticks and audio_latent.shape[-1] >= ctx_ticks:
                        audio_latent = audio_latent.clone()
                        audio_latent[..., :ctx_ticks] = base_prefix[..., :ctx_ticks].to(
                            device=audio_latent.device, dtype=audio_latent.dtype
                        )
            else:
                if audio_entry is not None and store.has_segment_latents(audio_dir, audio_entry):
                    _, base_audio = store.load_segment_latents(audio_dir, audio_entry)
                    audio_latent = flatten_mod.slice_audio_latent_window(
                        base_audio,
                        audio_entry,
                        trim_in,
                        out_ctx,
                        out_ctx + visible,
                        base_context_frames=base_ctx,
                        strict=False,
                    )
                    if audio_latent.shape[-1] < expected_ticks:
                        audio_latent = torch.nn.functional.pad(
                            audio_latent, (0, expected_ticks - audio_latent.shape[-1])
                        )
                    elif audio_latent.shape[-1] > expected_ticks:
                        audio_latent = audio_latent[..., :expected_ticks]
                else:
                    audio_latent = torch.zeros((1, 32, 2, expected_ticks), dtype=video_latent.dtype, device=video_latent.device)
        else:
            audio_latent = torch.zeros((1, 32, 2, expected_ticks), dtype=video_latent.dtype, device=video_latent.device)

        video_mask = torch.zeros((1, 1) + tuple(video_latent.shape[2:]), device=video_latent.device)
        audio_mask = torch.zeros((1, 1) + tuple(audio_latent.shape[2:]), device=audio_latent.device)
        latent = {
            "samples": comfy.nested_tensor.NestedTensor((video_latent, audio_latent)),
            "noise_mask": comfy.nested_tensor.NestedTensor((video_mask, audio_mask)),
        }

        # Build post-flatten timeline view with box `index`'s edits and legacy layers cleared so restacking and
        # layout/settings match the saved native flattened clip cleanly.
        parsed_after = copy.deepcopy(parsed)
        flatten_mod._apply_flattened_box_state(parsed_after, index, visible, out_ctx=out_ctx)

        base_tl = {
            k: v
            for k, v in ((base_entry.get("timeline") if base_entry else None) or {}).items()
            if k not in continuity.UNSAVED
        }
        slots_after = rules.box_slots(parsed_after, index, context)
        flat_layout = rules.layout_key(parsed_after, index, context)
        flat_settings = rules.box_settings(
            rules.is_fresh(parsed_after, index),
            slots_after.mode,
            width,
            height,
            context,
            False if pin_target_audio else carry_audio,
            ref_image_size,
            audio_context_frames=audio_context_frames,
            trigger_words=trigger_words,
        )
        if pin_target_audio:
            flat_settings["pin_target_audio"] = True
        has_edits_after = any(stacks.has_clip_edits(parsed_after, i) for i in range(len(parsed_after.boxes)))
        restack_after = (
            stacks.restacker(parsed_after, len(parsed_after.boxes))
            if parsed_after.layers or parsed_after.tracks is not None or rules.has_disabled_clips(parsed_after) or has_edits_after
            else None
        )

        sequence = continuity.SequenceRef(name, folder, index + 1, None, None, None)
        segment = continuity.SegmentPlan(
            sequence=sequence,
            context_frames=out_ctx,
            carried_ticks=audio_latent.shape[-1],
            frames=grid_frames,
            latent_size=tuple(video_latent.shape[3:]),
            carried_video=video_latent,
            carried_audio=audio_latent,
            description=box.prompt,
            preserve_following=True,
            box_order=[b.id for b in parsed_after.boxes],
            restack=restack_after,
            protection_source={"status": "skip", "reason": "GPU flatten"},
            scene_lora_source={"status": "skip", "reason": "GPU flatten"},
            timeline={
                **base_tl,
                "flatten": box.id,
                "render_flatten": box.id,
                "box": box.id,
                "layout": flat_layout,
                "mode": slots_after.mode,
                "settings": flat_settings,
                "seed": box.seed,
                "played": visible,
                "stack_stem": stack_entry["stem"],
                "stack_video": copy.deepcopy(stack_entry["video"]),
                "patch_ids": [p["id"] for p in stacks._box_patches(parsed, index)],
                "flatten_meta": {
                    "context_frames": out_ctx,
                    "carried_audio": bool(out_ctx > 0 and incoming_audio_intact),
                    "carried_from": carried_from,
                    "audio_carried_from": audio_carried_from,
                    "audio_pin": copy.deepcopy(audio_pin) if audio_pin is not None else None,
                    "overlap_source": overlap_source,
                    "overlap_meta": copy.deepcopy(overlap_meta) if isinstance(overlap_meta, dict) else None,
                    "stack_dir": stack_dir,
                    "audio_dir": audio_dir,
                    "audio_entry": copy.deepcopy(audio_entry) if isinstance(audio_entry, dict) else None,
                    "lineage_aliases": video_aliases,
                    "audio_lineage_aliases": audio_aliases,
                },
                "skip_video_decode": True,
                "use_raw_audio_vae": True,
                "defer_full_video": defer_full_video,
                "flattened": True,
                **scene_join.box_boundary_metadata(parsed_after.boxes[index]),
            },
        )
        known = bridges.settings(width, height, context, carry_audio, audio_context_frames=audio_context_frames,
                                 trigger_words=trigger_words)
        by_index = {entry["index"]: entry for entry in manifest["segments"]}
        taken = {
            i for i in range(len(parsed_after.boxes))
            if i + 1 in by_index and (
                store.has_segment_latents(folder, by_index[i + 1])
                or (_is_imported_entry(by_index[i + 1]) and store.has_segment_media(folder, by_index[i + 1]))
            )
        }
        for i in range(len(parsed_after.boxes)):
            if i not in taken and (stacks._box_source_take(parsed_after, i) is not None
                                   or stacks._box_freeze(parsed_after, i) is not None):
                res = stacks._resolve_base_entry(folder, parsed_after, manifest, i)
                if res is not None and res[1].get("video") and os.path.isfile(os.path.join(res[0], res[1]["video"]["file"])):
                    taken.add(i)
        required_after = rules.required_box_indices(parsed_after, manifest=manifest)
        segment.timeline_complete = (
            all(i == index or i in taken for i in required_after)
            and layers_taken(folder, parsed_after, manifest)
        )
        if parsed_after.bridges:
            segment.timeline["splice"] = bridges.splice(parsed_after, known, folder=folder, manifest=manifest,
                                                        pin_target_audio=pin_target_audio)
            segment.bridge_splicer = bridges.splicer(parsed_after, known, pin_target_audio=pin_target_audio)
        attach_soundtrack(segment.timeline, parsed_after, manifest)
        # Empty positive/negative conditionings skip DiT sampling (0 steps) even when `negative` is wired.
        positive = []
        neg_out = []
        info = f"GPU Flatten clip {index + 1} ({box.id}): {visible} visible frames encoded to {grid_frames}-frame H3 latents."
        return io.NodeOutput(positive, neg_out, latent, segment, box.seed, box.prompt, info)

    @classmethod
    def finish(cls, name, folder, parsed, manifest, is_done, known=None, *, missing=(), pin_target_audio=False):
        """Every box has a saved take: move bridges the Timeline no longer has to takes/, start the full video in the
        background and block the sampling nodes. Takes of boxes the Timeline no longer has stay where they are, so
        the box finds its take again when it comes back."""
        with continuity.sequence_lock(folder):
            from .timeline_api import service as _tl_service
            _seq_owner = getattr(_tl_service, "sequence_owner", lambda _c: None)
            _tl_service.authorize_sequence(name, _seq_owner(cls), "conditioning")
            latest = store.load_manifest(folder)
            aligned = store.align(latest, [box.id for box in parsed.boxes])
            if latest["segments"] != manifest["segments"]:
                raise ValueError("H3 Timeline: saved boxes changed during completion; queue again to use their current versions")
            manifest = latest
            count = len(parsed.boxes)
            if missing:
                info = _missing_media_error(parsed, missing)
            else:
                info = ("The box" if count == 1 else f"All {count} boxes") + f" of '{name}' {'is' if count == 1 else 'are'} rendered"
            now = datetime.datetime.now()
            moved = bridges.keep(folder, manifest, {bridge["before"] for bridge in parsed.bridges}, now)
            moved_layers = layers.keep(folder, manifest, set(layers.ids(parsed)), now)
            if moved or moved_layers or aligned:
                store.write_manifest(folder, manifest)
            if moved:
                info += f"; moved {moved} bridge{'s' if moved > 1 else ''} the Timeline no longer has to takes/"
            if moved_layers:
                info += f"; moved {moved_layers} video{'s' if moved_layers > 1 else ''} the Timeline no longer has to takes/"
            keys = bridges.splice(parsed, known or {}, folder=folder, manifest=manifest, pin_target_audio=pin_target_audio)
            spliced = bridges.spliced(folder, manifest, keys, timeline=parsed) if keys else []
            joined = {**manifest, "segments": store.placed(manifest, count)}
            finish_seconds = store.sequence_seconds(joined, spliced)
            if rules.is_loop_trim_active(parsed) and finish_seconds > 1 / timing.FPS:
                finish_seconds -= 1 / timing.FPS
            info += f" ({finish_seconds:.1f} s). Nothing to generate."
            blocked = ExecutionBlocker(None)
            status = _status(name, folder, parsed, manifest, is_done, materialize=False, known=known,
                             managed_owner=_seq_owner(cls), _lock_held=True, pin_target_audio=pin_target_audio)
            return io.NodeOutput(blocked, blocked, blocked, blocked, blocked, blocked, info, ui={"h3c_timeline": [status]})


H3C_Timeline.PATCH_HANDLERS = {
    "ai_chunk": H3C_Timeline._render_ai_chunk_patch,
    "audio_patch": H3C_Timeline._render_audio_patch,
    "keyframe_chunk": H3C_Timeline._render_keyframe_chunk_patch,
}


def attach_soundtrack(record, parsed, manifest):
    if rules.is_loop_trim_active(parsed):
        record["loop_trim"] = True
    try:
        soundtrack = audio_tracks.marked(parsed, manifest.get('reference_audio'))
    except ValueError as error:
        record['export_error'] = str(error)
    else:
        if soundtrack:
            record['soundtrack'] = soundtrack
