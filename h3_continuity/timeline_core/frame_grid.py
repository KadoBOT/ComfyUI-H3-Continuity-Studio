"""H3 Timeline submodule: frame_grid."""

import math
from .. import audio_windows
from ..timing import FPS, effective_audio_context, seconds
from .constants import (
    GRID,
    IMPORTED_MAX_FRAMES,
    MAX_FRAMES,
    MIN_CONTINUING_FRAMES,
    MIN_FRESH_FRAMES,
    _error,
)
from .schema import (
    _cache,
)

def _box_trim_in(timeline, index):
    return timeline.trim_in[index] if index < len(timeline.trim_in) else 0


def base_start(timeline, index):
    """Timeline seconds where box `index`'s base take frame 0 sits (accounts for left-trim start advance in tracks mode)."""
    start = box_start(timeline, index)
    return start - _box_trim_in(timeline, index) / FPS if timeline.tracks is not None else start


def box_start(timeline, index):
    if timeline.tracks is not None:
        return timeline.placements[timeline.boxes[index].id]["start"] / FPS
    cache = _cache(timeline)
    starts = cache.get("box_starts")
    if starts is None:
        total, starts = 0, []
        for i in range(len(timeline.boxes)):
            starts.append(total)
            total += visible_frames(timeline, i)
        cache["box_starts"] = starts
    return starts[index] / FPS


def audio_box_spans(timeline):
    """Where each box hears the audio lanes: {id, start, duration} in seconds, and after an inserted bridge `inserted`,
    the seconds of bridge the full video plays before the box."""
    cache = _cache(timeline)
    spans = cache.get("audio_box_spans")
    if spans is not None:
        return spans
    if timeline.tracks is not None:
        spans = [dict(id=box.id, start=base_start(timeline, index), duration=played_frames(timeline, index) / FPS)
                 for index, box in enumerate(timeline.boxes)]
    else:
        start, spans = 0, []
        for index, box in enumerate(timeline.boxes):
            duration = played_frames(timeline, index) / FPS
            spans.append(dict(id=box.id, start=start, duration=duration))
            start += visible_frames(timeline, index) / FPS
    if timeline.bridges:
        at = {box.id: round(box_start(timeline, index) * FPS) for index, box in enumerate(timeline.boxes)}
        bridges = [
            (at[bridge["before"]], bridge["frames"])
            for bridge in timeline.bridges
            if bridge["before"] in at
            and bridge.get("mode", "insert") not in ("edit", "replace")
            and bridge.get("bypass") is not True
        ]
        for span in spans:
            frames = sum(count for start, count in bridges if start <= at[span["id"]])
            if frames:
                span["inserted"] = frames / FPS
    cache["audio_box_spans"] = spans
    return spans


def video_window(timeline, index, context):
    """(first frame, frames) of the Timeline's time box `index` generates: it starts the frames it carries before the
    box's own start, as timed audio clips do, and covers every frame H3 generates for it."""
    frames, carried = box_length(timeline, index, context)
    return round(base_start(timeline, index) * FPS) - carried, frames + carried + dropped_frames(timeline, index)


def resolved_audio(timeline):
    cache = _cache(timeline)
    found = cache.get("resolved_audio")
    if found is not None:
        return found
    boxes = audio_box_spans(timeline)
    found = [dict(window, slot=clip['slot']) for clip in timeline.audio_clips
             if clip['slot'] not in timeline.disabled_refs for window in audio_windows.resolve(clip, boxes)]
    cache["resolved_audio"] = found
    return found


def active_audio_clips(timeline, index, context=0):
    if not timeline.audio_clips:
        return []
    cache = _cache(timeline)
    key = ("active_audio_clips", index, context)
    found = cache.get(key)
    if found is not None:
        return found
    start = base_start(timeline, index)
    end = start + played_frames(timeline, index) / FPS
    replay = box_length(timeline, index, context)[1] / FPS if context else 0
    windows = resolved_audio(timeline)
    found = [clip for clip in timeline.audio_clips if clip['slot'] not in timeline.disabled_refs
             and any(window['slot'] == clip['slot'] and window['start'] < end
                     and window['start'] + window['duration'] > start - (replay if 'box_windows' in clip else 0)
                     for window in windows)]
    cache[key] = found
    return found


def scene_sources(timeline, index):
    """Same scene's windows for box `index`: the scene's first frame, then the moment before a cut or an earlier view
    of the current scene."""
    box = timeline.boxes[index]
    indices=track_indices(timeline,index); indices=indices[:indices.index(index)+1]
    position=max(p for p,i in enumerate(indices) if p==0 or (timeline.boxes[i].cut and timeline.boxes[i].new_scene) or timeline.boxes[i].plate_changes)
    start=indices[position]
    if start==index: return []
    before=indices[-2]; previous=played_frames(timeline,before)
    if box.cut:
        return [(start,0,"scene establishing view"),(before,max(0,previous-5),"the moment before this cut")]
    return [(start,0,"scene establishing view"),(before,max(0,(previous-5)//2),"earlier view of the current scene")]


def scene_tail_sources(timeline, index):
    """Latest state in the current scene: 5 frames before the preceding clip's end (avoids pulling outdated
    scene-start frame 0 after posture or blocking changes across a continuation chain)."""
    box = timeline.boxes[index]
    indices = track_indices(timeline, index)
    indices = indices[:indices.index(index) + 1]
    position = max(p for p, i in enumerate(indices)
                   if p == 0 or (timeline.boxes[i].cut and timeline.boxes[i].new_scene) or timeline.boxes[i].plate_changes)
    start = indices[position]
    if start == index:
        return []
    before = indices[-2]
    previous = played_frames(timeline, before)
    label = "the moment before this cut" if box.cut else "latest state of the current scene"
    return [(before, max(0, previous - 5), label)]


def track_indices(timeline, index):
    cache = _cache(timeline)
    if timeline.tracks is None:
        indices = cache.get("all_indices")
        if indices is None:
            indices = list(range(len(timeline.boxes)))
            cache["all_indices"] = indices
        return indices
    track = timeline.placements[timeline.boxes[index].id]['track']
    key = ("track_indices", track)
    indices = cache.get(key)
    if indices is None:
        indices = sorted((i for i, b in enumerate(timeline.boxes) if timeline.placements[b.id]['track'] == track),
                         key=lambda i: timeline.placements[timeline.boxes[i].id]['start'])
        cache[key] = indices
    return indices


def previous_index(timeline, index, adjacent=True):
    if timeline.tracks is None:
        return index-1 if index else None
    indices=track_indices(timeline,index); position=indices.index(index)
    if not position:
        return None
    previous=indices[position-1]
    return previous if not adjacent or timeline.placements[timeline.boxes[previous].id]["end"]==timeline.placements[timeline.boxes[index].id]["start"] else None


def following_index(timeline, index):
    if timeline.tracks is None:
        return index+1 if index+1<len(timeline.boxes) else None
    indices=track_indices(timeline,index); position=indices.index(index)
    if position+1==len(indices):
        return None
    after=indices[position+1]
    return after if timeline.placements[timeline.boxes[index].id]["end"]==timeline.placements[timeline.boxes[after].id]["start"] else None


def continuing_follower(timeline, index):
    """Index of the adjacent same-track clip that continues box `index`, or None."""
    after = following_index(timeline, index)
    return after if after is not None and not is_fresh(timeline, after) else None


def is_freeze(timeline, index):
    """True when box `index` is a non-destructive freeze-frame hold clip."""
    return 0 <= index < len(timeline.freeze) and isinstance(timeline.freeze[index], dict)


def first_clip_index(timeline):
    """Index of the clip providing timeline Frame 0 (or earliest placed clip in tracks mode), or None."""
    if not timeline.boxes:
        return None
    if timeline.tracks is None:
        return 0
    priority = {t["id"]: i for i, t in enumerate(timeline.tracks)}
    placed = [(i, timeline.placements[box.id]) for i, box in enumerate(timeline.boxes) if box.id in timeline.placements]
    if not placed:
        return 0
    covering = [(i, p) for i, p in placed if p["start"] <= 0 < p["end"]]
    if covering:
        return max(covering, key=lambda item: (priority.get(item[1]["track"], -1), item[0]))[0]
    min_start = min(p["start"] for _, p in placed)
    earliest = [(i, p) for i, p in placed if p["start"] == min_start]
    return max(earliest, key=lambda item: (priority.get(item[1]["track"], -1), item[0]))[0]


def last_clip_index(timeline):
    """Index of the clip ending the timeline (highest-priority clip at max(end) with no continuing follower), or None."""
    if not timeline.boxes:
        return None
    if timeline.tracks is None:
        return len(timeline.boxes) - 1
    priority = {t["id"]: i for i, t in enumerate(timeline.tracks)}
    placed = [(i, timeline.placements[box.id]) for i, box in enumerate(timeline.boxes) if box.id in timeline.placements]
    if not placed:
        return len(timeline.boxes) - 1
    max_end = max(p["end"] for _, p in placed)
    candidates = [
        (i, p) for i, p in placed
        if p["end"] == max_end and continuing_follower(timeline, i) is None
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda item: (priority.get(item[1]["track"], -1), item[0]))[0]


def loop_ineligible_reason(timeline, index):
    """Why box `index` cannot use Loop to start, or '' if eligible."""
    if not (0 <= index < len(timeline.boxes)):
        return "Clip is missing."
    if index != last_clip_index(timeline):
        return "Loop to start is only available on the last clip."
    if continuing_follower(timeline, index) is not None:
        return "Loop to start is unavailable because another clip continues this clip."
    if is_imported(timeline, index):
        return "Imported video clips cannot loop to start because they are not generated by H3."
    if is_freeze(timeline, index):
        return "Freeze-frame clips cannot loop to start."
    if bool(timeline.layers.get(timeline.boxes[index].id)):
        return "Multi-layer stacked clips cannot loop to start; flatten or remove extra layers first."
    return ""


def is_loop_closing(timeline, index):
    """True when box `index` is the eligible last clip with `loop_to_start` active."""
    if not (0 <= index < len(timeline.boxes)):
        return False
    if not timeline.boxes[index].loop_to_start:
        return False
    return not loop_ineligible_reason(timeline, index)


def is_loop_enabled(timeline):
    """True when the timeline's last clip has an eligible `loop_to_start` enabled."""
    last_idx = last_clip_index(timeline)
    return last_idx is not None and is_loop_closing(timeline, last_idx)


def is_loop_tail_trimmed(timeline, index):
    """True when `trim_out` cuts off the closing frame of box `index`."""
    if not (0 <= index < len(timeline.boxes)):
        return False
    trim_out = timeline.trim_out[index] if index < len(timeline.trim_out) else None
    return trim_out is not None and trim_out < played_frames(timeline, index)


def continuation_chain(timeline,index):
    chain=[index]
    while not is_fresh(timeline,chain[0]):
        previous=previous_index(timeline,chain[0])
        if previous is None: break
        chain.insert(0,previous)
    return chain


def is_fresh(timeline, index):
    """Box 1 and cut boxes carry no frames from the box before them."""
    return timeline.boxes[index].cut or (index == 0 if timeline.tracks is None else previous_index(timeline,index,False) is None)


def frame_limits(fresh, context, limit=MAX_FRAMES):
    """Fewest and most frames a box can add to the movie; `limit` is the Timeline's most generated frames."""
    return (MIN_FRESH_FRAMES, limit) if fresh else (MIN_CONTINUING_FRAMES, limit - context)


def snap_frames(frames, fresh):
    """Nearest length on the grid: 17k+5 frames for a fresh box, 17k for a continuing one, k >= 1."""
    offset = 5 if fresh else 0
    return GRID * max(1, round((frames - offset) / GRID)) + offset


def generated_frames(frames, fresh):
    """Smallest length on the grid that holds `frames`: 17k+5 frames for a fresh box, 17k for a continuing one."""
    offset = 5 if fresh else 0
    return GRID * max(1, math.ceil((frames - offset) / GRID)) + offset


def is_exact(timeline, index):
    return index < len(timeline.exact) and timeline.exact[index]


def is_imported(timeline, index):
    return index < len(timeline.imported) and bool(timeline.imported[index])


def played_frames(timeline, index):
    """The frames box `index` adds to the movie: its own for an exact or imported box, else the nearest length on the grid."""
    box = timeline.boxes[index]
    return (box.frames if (is_exact(timeline, index) or is_imported(timeline, index))
            else snap_frames(box.frames, is_fresh(timeline, index)))


def visible_frames(timeline, index):
    """The frames box `index` visibly plays after non-destructive trim_in/trim_out (or freeze hold)."""
    freeze = timeline.freeze[index] if index < len(timeline.freeze) else None
    rendered = (freeze["frames"] if isinstance(freeze, dict) and type(freeze.get("frames")) is int
                else played_frames(timeline, index))
    trim_in = timeline.trim_in[index] if index < len(timeline.trim_in) else 0
    trim_out = timeline.trim_out[index] if index < len(timeline.trim_out) else None
    end = rendered if trim_out is None else min(rendered, trim_out)
    return max(0, end - trim_in)


def _has_trim_out_or_patches(timeline, index):
    has_trim_out = (index < len(timeline.trim_out) and timeline.trim_out[index] is not None
                    and timeline.trim_out[index] < played_frames(timeline, index))
    has_patches = index < len(timeline.patches) and bool(timeline.patches[index])
    return has_trim_out or has_patches


def dropped_frames(timeline, index):
    """The generated frames an exact box drops after its last played one; 0 for imported and every other box."""
    if is_imported(timeline, index) or not is_exact(timeline, index):
        return 0
    frames = timeline.boxes[index].frames
    return generated_frames(frames, is_fresh(timeline, index)) - frames


def _drop_conflict(timeline, index, context):
    """The error for box `index`, which drops frames, and the next box, which would continue from them."""
    fresh = is_fresh(timeline, index)
    low, high = frame_limits(fresh, context, timeline.max_frames)
    above = generated_frames(timeline.boxes[index].frames, fresh)
    lengths = " or ".join(str(length) for length in (above - GRID, above) if low <= length <= high)
    n = index + 1
    return _error(f"box {n} drops {dropped_frames(timeline, index)} generated frames, so box {n + 1} can't continue "
                  f"it: make box {n + 1} a cut, or give box {n} a length on the grid ({lengths} frames), which moves "
                  "every later box")


def box_length(timeline, index, context):
    """(frames box `index` adds to the movie, frames it carries); raises when the box is too long, or when it or the
    box before it drops frames that the next one would continue from."""
    if timeline.tracks is not None and not timeline.boxes[index].cut and previous_index(timeline,index) is None:
        raise _error(f"box {index+1} must be adjacent to a preceding clip on its track to Continue; choose Cut or New scene")
    for source in (previous_index(timeline,index), index):
        after=following_index(timeline,source) if source is not None else None
        if (source is not None and after is not None and not is_fresh(timeline, after)
                and dropped_frames(timeline, source) and not _has_trim_out_or_patches(timeline, source)):
            raise _drop_conflict(timeline, source, context)
    fresh = is_fresh(timeline, index)
    frames = played_frames(timeline, index)
    if is_imported(timeline, index):
        if frames < 1:
            raise _error(f"box {index + 1} plays at least 1 frame")
        if frames > IMPORTED_MAX_FRAMES:
            raise _error(f"box {index + 1} is {seconds(frames):.2f} s ({frames} frames), which exceeds the "
                         f"{IMPORTED_MAX_FRAMES}-frame limit for imported videos")
        return frames, 0
    high = frame_limits(fresh, context, timeline.max_frames)[1]
    if frames > high:
        n = index + 1
        if fresh:
            raise _error(f"box {n} is {seconds(frames):.2f} s ({frames} frames), but H3 generates at most "
                         f"{seconds(timeline.max_frames):.2f} s ({timeline.max_frames} frames)")
        raise _error(f"box {n} adds {seconds(frames):.2f} s ({frames} frames), but a box that continues the "
                     f"previous one can add at most {seconds(high):.2f} s ({timeline.max_frames} frames minus {context} "
                     "carried)")
    return frames, 0 if fresh else context


def carry_conflict(timeline, index, context):
    """The problem when box `index` continues a box that plays fewer frames than it carries, or "". Only rendering
    refuses it; the Studio shows it on the box."""
    previous=previous_index(timeline,index)
    if is_fresh(timeline,index) or previous is None:
        return ""
    freeze = timeline.freeze[previous] if previous < len(getattr(timeline, "freeze", ())) else None
    trim_in = timeline.trim_in[previous] if previous < len(getattr(timeline, "trim_in", ())) else 0
    if not is_fresh(timeline, previous) and freeze is None and not trim_in:
        return ""
    before = visible_frames(timeline, previous)
    if before >= context:
        return ""
    return (f"box {index + 1} continues box {previous + 1}, which plays {before} frames, fewer than the {context} it carries: "
            f"make box {index + 1} a cut, or give box {previous + 1} at least {context} frames, which moves every later box")

