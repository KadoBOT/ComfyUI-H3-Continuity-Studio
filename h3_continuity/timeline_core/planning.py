"""H3 Timeline submodule: planning."""

import math
import zlib
from .. import audio_windows, prompt_spec, scene_maps_schema as scene_maps, timed_text, tracks
from ..timing import FPS, effective_audio_context, seconds
from .constants import (
    MAX_FRAMES,
    MAX_REF_AUDIOS,
    MAX_REF_IMAGES,
    MAX_REF_VIDEOS,
    RAW_TAG,
    VIDEO_AUDIO_SLOTS,
    VIDEO_SLOTS,
    _digest,
    _error,
    slot_number,
)
from .schema import (
    BoxPlan,
    _cache,
    active_lora_overrides,
)
from .frame_grid import (
    active_audio_clips,
    base_start,
    box_length,
    box_start,
    continuation_chain,
    continuing_follower,
    dropped_frames,
    first_clip_index,
    is_fresh,
    is_loop_closing,
    is_loop_enabled,
    is_loop_tail_trimmed,
    last_clip_index,
    loop_ineligible_reason,
    played_frames,
    previous_index,
    resolved_audio,
    scene_sources,
    scene_tail_sources,
    visible_frames,
)
from .prompts import (
    effective_plates,
    guide_chain,
    mentions,
    resolved_previews,
    rewrite,
)
from .slots import (
    assemble_prompt,
    box_slots,
    text_chain,
    text_window,
)

def memory_sources(timeline, index):
    """Earlier delivered-frame moments as (source box index, frame after its replay, label); scene memory spans cuts
    and resets at new scenes and appearance changes, and Cast memory chooses them from the Story bible."""
    box = timeline.boxes[index]
    if box.memory == "off":
        return []
    cache = _cache(timeline)
    key = ("memory_sources", index)
    cached = cache.get(key)
    if cached is not None:
        return cached
    if box.memory == "cast":
        from .. import cast_memory
        result = cast_memory.windows(timeline, index)
    elif box.memory == "scene":
        result = scene_sources(timeline, index)
    elif box.memory == "scene_tail":
        result = scene_tail_sources(timeline, index)
    else:
        result = []
        for item in box.memories:
            candidates = [i for i, source in enumerate(timeline.boxes) if source.id == item.get("box")]
            if len(candidates) != 1 or (candidates[0] >= index if timeline.tracks is None else
                    box_start(timeline,candidates[0])*FPS + item["frame"] >= box_start(timeline,index)*FPS):
                raise _error(f"box {index + 1} memory must refer to a unique earlier box; choose its source again")
            source = candidates[0]
            played = played_frames(timeline, source)
            if item["frame"] >= played:
                # A remembered moment depends on its source; it never sets that box's length.
                raise _error(f"box {index + 1} remembers frame {item['frame']} of box {source + 1}, which plays "
                             f"{played} frames: choose a moment before frame {played}")
            result.append((source, item["frame"], item.get("label") or "visual continuity"))
    previous = previous_index(timeline,index,False)
    if replays_previous(timeline, index):
        # A capped trailing replay of the preceding shot covers its individual moments,
        # independently of Cast's picture/budget filters.
        final = [(previous, 0, "the previous shot before this cut"),
                 *(item for item in result if box.memory == "selected" or item[0] != previous)]
    elif previous is not None and box.cut and not box.new_scene:
        before = (previous, max(0, played_frames(timeline, previous) - 5), "the moment before this cut")
        final = result + [before] if not any(item[:2] == before[:2] for item in result) else result
    else:
        final = result
    cache[key] = final
    return final


def replays_previous(timeline, index):
    """Whether cut box `index`'s memory starts with a replay of the preceding shot.

    Only applies to same-scene silent cuts (`scene`, `cast`, `selected`). Disabled for `off`,
    `scene_tail` (which explicitly requests only the trailing 5-frame moment), `new_scene` cuts
    (which must not pull the old scene), and when either side of the cut speaks (H3 copies
    lip movement onto the new shot)."""
    from .. import dialogue
    box = timeline.boxes[index]
    previous = previous_index(timeline, index, False)
    return (previous is not None and box.cut
            and not box.new_scene
            and box.memory not in ("off", "scene_tail")
            and not (dialogue.speaks(timeline, index) or dialogue.speaks(timeline, previous)))


def plate_chain(timeline, index):
    if not timeline.plates:
        return ""
    cache = _cache(timeline)
    key = ("plate_chain", index)
    cached = cache.get(key)
    if cached is not None:
        return cached
    values = []
    for i in continuation_chain(timeline, index):
        slots = box_slots(timeline, i)
        used = set(slots.references) - {slots.first, slots.last}
        plates = [[slot, p["id"], p["image"]] for slot, p in sorted(effective_plates(timeline, i).items()) if slot in used]
        if plates:
            values.append([timeline.boxes[i].id, plates])
    result = _digest(values) if values else ""
    cache[key] = result
    return result


def total_timeline_frames(timeline):
    """Total visible movie frames before any loop wrap-frame trim."""
    if not timeline.boxes:
        return 0
    if timeline.tracks is not None:
        spans = tracks.output_spans(tracks.document(timeline))
        return spans[-1]["outputEnd"] if spans else 0
    return (
        sum(visible_frames(timeline, i) for i in range(len(timeline.boxes)))
        + sum(
            bridge["frames"]
            for bridge in timeline.bridges
            if bridge.get("mode", "insert") != "edit" and bridge.get("bypass") is not True
        )
    )


def is_loop_trim_active(timeline):
    """True when full-video assembly trims 1 duplicate wrap frame from the looped last clip."""
    last_idx = last_clip_index(timeline)
    if last_idx is None or not is_loop_closing(timeline, last_idx):
        return False
    if is_loop_tail_trimmed(timeline, last_idx):
        return False
    if visible_frames(timeline, last_idx) < 1:
        return False
    return total_timeline_frames(timeline) > 1


def plan_box(timeline, index, context, carry_audio, width, height, ref_image_size, images, audios, *, audio_context_frames=0):
    """What to render for box `index`, checked against the connected `images` / `audios` slot names."""
    n = index + 1
    box = timeline.boxes[index]
    fresh = is_fresh(timeline, index)
    frames, carried = box_length(timeline, index, context)
    text = assemble_prompt(timeline, index, context)
    if not text:
        raise _error(f"box {n} has no prompt")
    from .. import dialogue
    problem = dialogue.box_problem(timeline, index, context, text)
    if problem:
        raise _error(problem)
    assigned = {ref["slot"] for ref in timeline.refmods if ref.get("strength", 1) > 0}
    slots = box_slots(timeline, index, context)
    for kind, name in mentions(text):
        if ((kind == "video" and name not in VIDEO_SLOTS) or (kind == "video_audio" and name not in VIDEO_AUDIO_SLOTS)) and name not in timeline.reference_replacements and name.replace('video_audio', 'video') not in timeline.reference_replacements:
            raise _error(f"box {n} uses unsupported @{name}; video and video_audio slots run from 1 to 3")
        pool = images if kind in ("image", "video") else audios
        if (slots.mode != "ref2va" and kind == "image" and name in slots.tags
                and name not in (slots.first, slots.last) and name not in slots.references):
            continue
        if name not in pool and name not in assigned:
            listed = ", ".join(sorted(pool, key=slot_number)) or "none"
            raise _error(f"box {n} mentions @{name}, but {name} is not connected (connected {kind} slots: {listed})")
    for name in slots.video_inputs:
        if name not in images:
            raise _error(f"box {n} needs {name}, but {name} is not connected")
    if len(slots.video_inputs) > MAX_REF_VIDEOS:
        raise _error(f"box {n} mentions too many videos; H3 takes at most {MAX_REF_VIDEOS}")
    for change in box.plate_changes:
        if change['slot'] not in timeline.reference_replacements and change["frame"] > 0 and change["slot"] in slots.references and change["slot"] not in (slots.first, slots.last):
            raise _error(f"box {n} changes a plate inside one H3 generation. Split before that shot to use both appearances")
    for what, name in (("first frame", slots.first), ("last frame", slots.last)):
        if name in assigned:
            raise _error(f"box {n} uses RefMod {name} as its {what}; use an image input or a saved guide")
        if name and name not in images:
            raise _error(f"box {n} uses {name} as its {what}, but {name} is not connected")
    if len(slots.image_inputs) > MAX_REF_IMAGES and slots.mode == "ref2va":
        raise _error(f"box {n} mentions {len(slots.references)} images; H3 takes at most {MAX_REF_IMAGES} references")
    if len(slots.audio_inputs) > MAX_REF_AUDIOS:
        raise _error(f"box {n} mentions {len(slots.audios)} audios; H3 takes at most {MAX_REF_AUDIOS} references")
    last_idx = last_clip_index(timeline)
    first_idx = first_clip_index(timeline)
    looping = is_loop_closing(timeline, index)
    if box.loop_to_start and index == last_idx:
        ineligible = loop_ineligible_reason(timeline, index)
        if ineligible:
            raise _error(f"box {n}: {ineligible}")
    if looping and first_idx == index:
        if frames < 2:
            raise _error(f"box {n} needs at least 2 frames to loop to start")
        has_first_guide = any(
            item.get("guide") and item["frame"] == 0
            for item in resolved_previews(timeline, index, context)
        )
        has_first_slot = bool(box.first and box.first not in timeline.disabled_refs)
        if not has_first_guide and not has_first_slot:
            raise _error(
                f"box {n} needs a First frame (image slot or accepted First guide) to loop a 1-clip timeline"
            )
    notes = []
    dropped = dropped_frames(timeline, index)
    if dropped:
        notes.append(f"Box {n} plays {frames} frame{'' if frames == 1 else 's'}; H3 generates {frames + dropped} "
                     f"and drops the last {dropped}.")
    elif frames != box.frames:
        notes.append(f"Box {n}: {box.frames} frames is off the H3 grid, so it renders {frames}.")
    if frames + dropped + carried > MAX_FRAMES:
        notes.append(f"Box {n} generates {frames + dropped + carried} frames, more than H3 samples at once ({MAX_FRAMES}): "
                     "connect H3 Context Windows between the model and the sampler.")
    if box.first and not fresh:
        notes.append(f"Box {n} continues box {index}, so its first frame {box.first} is not used.")
    after = continuing_follower(timeline, index)
    if box.last and after is not None:
        notes.append(f"Box {n} continues into box {after + 1}, so its own last frame {box.last} is disabled; box {after + 1}'s first frame is used instead.")
    if box.last and looping and first_idx is not None:
        notes.append(f"Box {n} loops back to box {first_idx + 1}'s first frame, so its own last frame {box.last} is preserved but ignored.")
    if box.loop_to_start and index != last_idx:
        notes.append(f"Box {n} is not the last clip, so loop_to_start is ignored.")
    if slots.first and slots.last and frames == 1:
        notes.append(f"Box {n} plays 1 frame, so its last frame {slots.last} is not used.")
    if RAW_TAG.search(text):
        notes.append(f"Box {n} has a typed <Picture N>-style tag, sent as written; @image mentions are safer.")
    settings = box_settings(fresh, slots.mode, width, height, context, carry_audio, ref_image_size,
                            audio_context_frames=audio_context_frames)
    window = text_window(timeline, index, context)
    prompt = timed_prompt(timeline, index, context, rewrite(text, slots.tags), slots.mode, window)
    return BoxPlan(index, box, fresh, frames, carried, frames + dropped + carried, slots, prompt,
                   layout_key(timeline, index, context), settings, notes, window)


def timed_prompt(timeline, index, context, prose, mode, window):
    """`prose` with box `index`'s timed text and its recordings' dialogue, as H3 receives it."""
    from .. import dialogue
    prompt=prose
    for part in window.get("lanes", [window]):
        prompt=timed_text.insert(prompt,mode,part)
    return dialogue.insert(prompt, mode, dialogue.box_events(timeline, index, context))


def _layout_payload(timeline, index, context=39, *, round_audio_windows=True):
    """Build the layout fingerprint payload for box `index`."""
    box = timeline.boxes[index]
    fresh = is_fresh(timeline, index)
    slots = box_slots(timeline, index, context)
    value = {"prompt": assemble_prompt(timeline, index, context), "frames": played_frames(timeline, index),
             "seed": box.seed, "fresh": fresh, "first": slots.first, "last": slots.last}
    if timeline.tracks is not None and not fresh:
        # Only what differs from the sequential layout joins the key, so converting a project to tracks
        # does not make saved media read as outdated (B3: raw track start is excluded unless locked cues shift).
        before = previous_index(timeline, index)
        if before != (index - 1 if index else None):
            value["previous"] = timeline.boxes[before].id if before is not None else None
    if box.flf_refmods:
        value["flf_refmods"] = True
    if is_loop_closing(timeline, index):
        value["loop_to_start"] = True
    map_digest = scene_maps.digest(timeline, index)
    if map_digest:
        value["scene_map"] = map_digest
    if not fresh and timeline.continuation_guide is not True:
        value["continuation_guide"] = timeline.continuation_guide
    if not fresh and timeline.context_noise:
        value["context_noise"] = True
    if not fresh and timeline.audio_continuation != "freeze":
        value["audio_continuation"] = timeline.audio_continuation
    elif not fresh and timeline.audio_feather:
        value["audio_feather"] = timeline.audio_feather
    if timeline.reference_replacements:
        value['reference_replacements'] = timeline.reference_replacements
    dropped = dropped_frames(timeline, index)
    if dropped:
        value["generated"] = value["frames"] + dropped
    clips = active_audio_clips(timeline, index, context)
    if clips:
        clip_base_start = base_start(timeline, index)
        value['audio_clips'] = [{key: clip.get(key) for key in ('slot','file','start','source_start','duration')}
                               for clip in clips if 'box_windows' not in clip]
        if value['audio_clips']:
            value['audio_box_start'] = clip_base_start
        # The frames later this box hears a clip that plays through bridges without being locked to its boxes.
        later = {}
        for clip in clips:
            window = next((w for w in resolved_audio(timeline) if w['slot'] == clip['slot'] and w['box'] == box.id), None)
            if window and 'box_windows' not in clip:
                frames = round((window['source_start'] - clip['source_start'] - window['start'] + clip['start']) * FPS)
                if frames:
                    later[clip['slot']] = frames
        if later:
            value['audio_through_bridges'] = later
        origin = clip_base_start - box_length(timeline,index,context)[1] / FPS
        end = clip_base_start + played_frames(timeline,index) / FPS
        value['audio_windows'] = []
        min_span = 1e-9 if round_audio_windows else 0.0
        for clip in clips:
            if 'box_windows' not in clip: continue
            for window in audio_windows.coalesce(w for w in resolved_audio(timeline) if w['slot']==clip['slot']):
                left, right = max(origin,window['start']), min(end,window['start']+window['duration'])
                if right - left > min_span:
                    if round_audio_windows:
                        # Round to nanosecond (1e-9 s) precision so upstream non-dyadic 24 fps length edits
                        # never leak 1-ULP (~1e-14 s) IEEE-754 cancellation noise into downstream box_windows hashes.
                        win_offset = round(left - origin, 9)
                        win_source_start = round(window['source_start'] + (left - window['start']), 9)
                        win_duration = round(right - left, 9)
                    else:
                        win_offset = left - origin
                        win_source_start = window['source_start'] + left - window['start']
                        win_duration = right - left
                    value['audio_windows'].append(dict(slot=clip['slot'], file=clip.get('file'), source=clip['box_windows']['source'],
                        sample_origin={key:clip['box_windows']['placement'][key] for key in ('start','source_start')},
                        offset=win_offset, source_start=win_source_start, duration=win_duration))
        if not value['audio_windows']: value.pop('audio_windows')
        if not value['audio_clips']: value.pop('audio_clips')
    sliced_videos = [slot for slot in slots.video_inputs if slot in timeline.video_slices]
    if sliced_videos:
        value["video_slices"] = {"slots": sliced_videos, "start": round(base_start(timeline, index) * FPS)}
    from .. import studio_pictures, voice_clips
    pictures = studio_pictures.used(timeline, index)
    if pictures:
        value["studio_pictures"] = [{"slot": picture["slot"], "file": picture["file"]} for picture in pictures]
    voices = voice_clips.used(timeline, index)
    if voices:
        value["voice_clips"] = [{"slot": clip["slot"], "file": clip["file"]} for clip in voices]
    mods = slots.refmods
    if mods:
        value["refmods"] = [{key: ref.get(key) for key in ("slot", "name", "member", "kind", "strength", "stamp")} for ref in mods]
    chain = guide_chain(timeline, index, context)
    if chain:
        value["preview_guides"] = chain
    text = text_chain(timeline, index, context)
    if text:
        value["timed_text"] = text
    from .. import dialogue
    events = dialogue.box_events(timeline, index, context)
    if events:
        value["dialogue"] = dialogue.digest(events)
    plates = plate_chain(timeline, index)
    if plates:
        value["appearance_plates"] = plates
    if box.plate_changes:
        value["plate_changes"] = box.plate_changes
    sources = memory_sources(timeline, index)
    if sources:
        value["visual_memory"] = [[timeline.boxes[source].id, frame, label] for source, frame, label in sources]
    active_loras = active_lora_overrides(box.lora_overrides)
    if active_loras:
        value["lora_overrides"] = active_loras
    return value


def layout_key(timeline, index, context=39):
    """Fingerprint of what the timeline says about box `index`; its id is not part of it."""
    cache = _cache(timeline)
    key = ("layout_key", index, context)
    cached = cache.get(key)
    if cached is not None:
        return cached
    result = _digest(_layout_payload(timeline, index, context, round_audio_windows=True))
    cache[key] = result
    return result


def layout_keys(timeline, index, context=39):
    """Accepted layout digests for box `index`: canonical rounded digest plus legacy unrounded `audio_windows`
    digest when present so previously rendered box-bound audio clips stay current across the float-rounding fix."""
    cache = _cache(timeline)
    key = ("layout_keys", index, context)
    cached = cache.get(key)
    if cached is not None:
        return cached
    payload = _layout_payload(timeline, index, context, round_audio_windows=True)
    canonical = _digest(payload)
    cache[("layout_key", index, context)] = canonical
    if "audio_windows" in payload:
        legacy = _digest(_layout_payload(timeline, index, context, round_audio_windows=False))
        result = (canonical, legacy) if legacy != canonical else (canonical,)
    else:
        result = (canonical,)
    cache[key] = result
    return result


def box_settings(fresh, mode, width, height, context, carry_audio, ref_image_size, *,
                 audio_context_frames=0, pin_target_audio=None):
    """The node settings that change what H3 renders for a box; unknown (None) values stay None."""
    effective_carry = False if pin_target_audio else carry_audio
    result = {"width": width, "height": height, "context_frames": 0 if fresh else context,
              "carry_audio": False if fresh else effective_carry,
              "ref_image_size": ref_image_size if mode == "ref2va" else None}
    if pin_target_audio is not None:
        result["pin_target_audio"] = bool(pin_target_audio)
    if audio_context_frames is None:
        if not fresh:
            result['audio_context_frames'] = None
    elif context is not None and effective_carry is not None:
        audio = effective_audio_context(context, effective_carry and not fresh, audio_context_frames)
        if audio not in (0, context):
            result['audio_context_frames'] = audio
    elif audio_context_frames:
        result['audio_context_frames'] = None
    return result


def settings_match(saved, wanted):
    """Compare known render settings, including an omitted legacy follow-video audio budget."""
    if not all(key in saved and saved[key] == value for key, value in wanted.items()
               if key not in ('audio_context_frames', 'pin_target_audio') and value is not None):
        return False
    if 'pin_target_audio' in wanted and wanted['pin_target_audio'] is not None:
        if bool(saved.get('pin_target_audio', False)) != bool(wanted['pin_target_audio']):
            return False
    context, carry = wanted.get('context_frames'), wanted.get('carry_audio')
    requested = wanted.get('audio_context_frames', 0)
    if context is None or carry is None or requested is None:
        return True
    return (effective_audio_context(context, carry, requested)
            == effective_audio_context(context, carry, saved.get('audio_context_frames', 0)))


def segment_matches(entry, layout, settings, media=None):
    """Whether saved segment `entry` was rendered from this box: the same layout (or any accepted layout key),
    the given settings and, unless `media` is None, the same references."""
    record = entry.get("timeline") or {}
    saved = record.get("settings") or {}
    saved_layout = record.get("layout")
    layout_ok = (saved_layout in layout) if isinstance(layout, (tuple, list, set, frozenset)) else (saved_layout == layout)
    return (layout_ok
            and settings_match(saved, settings)
            and (media is None or record.get("media") == media))


def render_order(timeline):
    if timeline.tracks is None:
        return list(range(len(timeline.boxes)))
    order = sorted(range(len(timeline.boxes)), key=lambda i: (box_start(timeline, i), i))
    if is_loop_enabled(timeline):
        first_idx = first_clip_index(timeline)
        last_idx = last_clip_index(timeline)
        if first_idx is not None and last_idx is not None and first_idx != last_idx:
            if order.index(first_idx) > order.index(last_idx):
                order.remove(last_idx)
                order.insert(order.index(first_idx) + 1, last_idx)
    return order


def next_box(count, segments_by_index, is_done, order=None):
    """Index of the first of `count` boxes that is not done, or None. `is_done(index, entry)` judges
    box `index` against the segment saved at position index + 1."""
    for index in (range(count) if order is None else order):
        entry = segments_by_index.get(index + 1)
        if entry is None or not is_done(index, entry):
            return index
    return None


def status_payload(name, timeline, segments, next_index, thumb, full_video, movie_seconds, done_indices=None,
                   kept_indices=(), missing_indices=()):
    """What the editor shows; `thumb(entry)` returns a /view file dict or None. `segments` are numbered by box
    (store.align). A box in `kept_indices` has a saved take that is outdated: it keeps its picture and plays until it
    is regenerated. A box in `missing_indices` is an imported clip whose media file is missing on disk."""
    count = len(timeline.boxes)
    by_index = {entry["index"]: entry for entry in segments}
    done_indices = set(range(count if next_index is None else next_index)) if done_indices is None else done_indices
    missing_set = set(missing_indices or ())
    done = len(done_indices)
    boxes = []
    for index, box in enumerate(timeline.boxes):
        entry = by_index.get(index + 1)
        if index in done_indices or index in kept_indices:
            item = {"id": box.id, "status": "done" if index in done_indices else "outdated"}
            picture = thumb(entry)
            if picture:
                item["thumb"] = picture
        elif index in missing_set:
            item = {"id": box.id, "status": "missing"}
        else:
            item = {"id": box.id, "status": "next" if index == next_index else "pending"}
            if entry is not None:
                item["replaces"] = True
        boxes.append(item)
    trailing = [entry["index"] for entry in segments if entry["index"] > count]
    outdated = len([index for index in kept_indices if index not in done_indices])
    missing = len([index for index in missing_set if index not in done_indices and index not in kept_indices])
    if not count:
        message = "Draw a box to start."
    elif next_index is not None:
        message = f"Box {next_index + 1} is next."
    elif missing:
        message = (f"{missing} imported clip{' is' if missing == 1 else 's are'} missing media. "
                   "Relink or re-import the video to continue.")
    elif outdated:
        message = (f"Every box has a take; {outdated} {'is' if outdated == 1 else 'are'} outdated. Select an outdated "
                   "box and regenerate it to update it.")
    else:
        message = "The box is rendered." if count == 1 else f"All {count} boxes are rendered."
    return {"ok": True, "name": name, "next": None if next_index is None else next_index + 1, "done": done,
            "outdated": outdated, "missing": missing, "segments": len(segments), "trailing": len(trailing),
            "seconds": round(movie_seconds, 2), "full_video": full_video, "boxes": boxes, "message": message}

