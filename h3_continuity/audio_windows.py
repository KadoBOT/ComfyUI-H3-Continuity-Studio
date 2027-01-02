"""Non-destructive source windows owned by stable box IDs. Times are half-open seconds."""

import copy
import math

FEATURE = 'box-audio-windows-1'
# A clip with "through_bridges" keeps running while an inserted bridge plays.
THROUGH = 'audio-through-bridges-1'
KEYS = ('start', 'source_start', 'duration')


def _number(value, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError('H3 Timeline: audio windows need finite nonnegative times and positive durations')


def validate(clip, boxes, origin):
    if 'box_windows' not in clip:
        return
    saved = clip['box_windows']
    if not isinstance(saved, dict) or type(saved.get('version')) is not int or saved['version'] != 1:
        raise ValueError('H3 Timeline: unsupported audio windows version')
    if saved.get('source') != origin or saved.get('placement') != {key: clip[key] for key in KEYS}:
        raise ValueError('H3 Timeline: unlock audio windows before changing the source or placement')
    for key in KEYS: _number(saved['placement'][key], key=='duration')
    bindings = saved.get('by_box')
    if not isinstance(bindings, dict):
        raise ValueError('H3 Timeline: audio windows need a box mapping')
    ids = {box['id'] for box in boxes}
    for box_id, window in bindings.items():
        if box_id not in ids or not isinstance(window, dict):
            raise ValueError('H3 Timeline: audio window refers to an unknown box')
        for key in ('offset', 'source_start', 'duration'):
            _number(window.get(key), key == 'duration')
        if window['source_start'] < clip['source_start'] - 1e-9 or window['source_start'] + window['duration'] > clip['source_start'] + clip['duration'] + 1e-9:
            raise ValueError('H3 Timeline: audio window is outside its captured source selection')


def capture(clip, boxes, origin):
    bindings = {}
    for box in boxes:
        first, last = max(box['start'], clip['start']), min(box['start'] + box['duration'], clip['start'] + clip['duration'])
        if last > first:
            bindings[box['id']] = dict(offset=first - box['start'], source_start=clip['source_start'] + first - clip['start'], duration=last-first)
    return dict(version=1, source=copy.deepcopy(origin), placement={key: clip[key] for key in KEYS}, by_box=bindings)


def resolve(clip, boxes):
    """What each of `boxes` ({id, start, duration[, inserted]}) hears of `clip`. A clip that plays through bridges runs
    on while an inserted bridge plays, so a box hears it later by the bridge time `inserted` since the clip began; such
    a clip has a window per box even when it is not locked to its boxes."""
    through = clip.get('through_bridges') is True and any(box.get('inserted') for box in boxes)
    if 'box_windows' in clip:
        bindings = clip['box_windows']['by_box']
    elif through:
        bindings = capture(clip, boxes, None)['by_box']
    else:
        return [dict(box=None, offset=0, **{key: clip[key] for key in KEYS})]
    locked = 'box_windows' in clip
    result = []
    for box in boxes:
        window = bindings.get(box['id'])
        if window:
            box_dur = box.get('base_duration', box['duration']) if locked else box['duration']
            duration = min(window['duration'], box_dur - window['offset'])
            if duration > 0:
                result.append({**window, 'box': box['id'], 'start': box['start'] + window['offset'], 'duration': duration})
    if through and result:
        inserted = {box['id']: box.get('inserted', 0) for box in boxes}
        began = inserted[min(result, key=lambda window: window['start'])['box']]
        for window in result:
            window['source_start'] += inserted[window['box']] - began
    return result


def clock(clip, windows):
    """The placement whose sample rounding `windows` of `clip` keep, None for a clip heard as one window."""
    if 'box_windows' in clip:
        return clip['box_windows']['placement']
    return {key: clip[key] for key in KEYS} if any(window['box'] is not None for window in windows) else None


def coalesce(windows):
    """Adjacent source-continuous windows are one clock for cues crossing a box edge."""
    result = []
    for window in sorted(windows, key=lambda w: w['start']):
        if result:
            prev = result[-1]
            prev_speed = prev.get('speed', 1.0)
            cur_speed = window.get('speed', 1.0)
            prev_src_dur = prev.get('source_duration', prev['duration'])
            if (prev.get('slot') == window.get('slot')
                    and not prev.get('reverse') and not window.get('reverse')
                    and abs(prev_speed - cur_speed) < 1e-9
                    and abs(prev['start'] + prev['duration'] - window['start']) < 1e-9
                    and abs(prev['source_start'] + prev_src_dur - window['source_start']) < 1e-9):
                prev['duration'] += window['duration']
                if 'source_duration' in prev or 'source_duration' in window:
                    prev['source_duration'] = prev_src_dur + window.get('source_duration', window['duration'])
                continue
        result.append(dict(window))
    return result


def _cover_visible_frames(cover, speed):
    vis_frames = cover.get('visible_frames')
    if isinstance(vis_frames, (int, float)) and not isinstance(vis_frames, bool) and vis_frames >= 0:
        return vis_frames
    src_s = cover.get('source_start')
    src_e = cover.get('source_end')
    if (isinstance(src_s, (int, float)) and not isinstance(src_s, bool)
            and isinstance(src_e, (int, float)) and not isinstance(src_e, bool)):
        trimmed = max(0, src_e - src_s)
        if trimmed <= 0:
            return 0
        return trimmed if speed == 1.0 else max(1, math.floor(trimmed / speed + 0.5))
    return cover['first'] + cover['frames']


def on_output(clip, windows, parts, *, movie_offset=0):
    """Where `clip` plays in the full video, whose `parts` ({frames, coverage[, inserted]}) are its boxes and inserted
    bridges in order. A part with no coverage is an inserted bridge, unless `inserted` says it is Timeline time with
    no picture. A clip plays over the Timeline time it lies over: it stops where an inserted bridge plays and goes on
    after it from where it stopped, and it is cut at the last frame. A clip that plays through bridges plays on over a
    part with no coverage it plays on both sides of, with the source that leads into what it plays next.
    `movie_offset` is the count of non-inserted Timeline frames strictly preceding `parts[0]` (for In/Out range exports)."""
    if 'box_windows' not in clip and 'windows' not in clip and all(window['box'] is None for window in windows):
        # `movie` counts the Timeline's frames, `output` the bridges' as well. `began` is where in the clip the window
        # still playing started, None once a bridge has stopped it.
        result, movie, output, began = [], movie_offset, 0, None
        for part in parts:
            frames = part['frames']
            if not part.get('inserted', not part['coverage']):
                begin, stop = max(0, movie/24-clip['start']), min(clip['duration'], (movie+frames)/24-clip['start'])
                if stop > begin and began is None:
                    began = begin
                    result.append(dict(box=None,offset=0,start=output/24 if begin else clip['start']+(output-movie)/24,
                                       source_start=clip['source_start']+begin,duration=stop-begin))
                elif stop > begin:
                    result[-1]['duration'] = stop-began
                movie += frames
            elif frames:
                began = None
            output += frames
        return result
    is_locked = (
        'box_windows' in clip
        or clip.get('box_locked') is True
        or ('windows' in clip and clip.get('through_bridges') is not True)
    )
    result, output, empty = [], 0, []
    for part in parts:
        cursor = 0
        for cover in part['coverage']:
            raw_speed = cover.get('speed', 1.0)
            speed = float(raw_speed) if isinstance(raw_speed, (int, float)) and not isinstance(raw_speed, bool) and math.isfinite(raw_speed) and raw_speed > 0 else 1.0
            reverse = cover.get('reverse') is True
            first, last = cover['first']/24, (cover['first']+cover['frames'])/24
            if is_locked and (reverse or speed != 1.0):
                src_s = cover.get('source_start')
                src_e = cover.get('source_end')
                has_src_s = isinstance(src_s, (int, float)) and not isinstance(src_s, bool) and math.isfinite(src_s)
                has_src_e = isinstance(src_e, (int, float)) and not isinstance(src_e, bool) and math.isfinite(src_e)
                src_start_sec = src_s / 24 if has_src_s else 0.0
                src_end_sec = src_e / 24 if has_src_e else src_start_sec + (_cover_visible_frames(cover, speed) / 24) * speed
                if reverse:
                    base_first = max(src_start_sec, src_end_sec - last * speed)
                    base_last = max(src_start_sec, src_end_sec - first * speed)
                else:
                    base_first = min(src_end_sec, src_start_sec + first * speed)
                    base_last = min(src_end_sec, src_start_sec + last * speed)
                for window in windows:
                    if window['box'] != cover['box']: continue
                    left, right = max(base_first, window['offset']), min(base_last, window['offset'] + window['duration'])
                    if right > left:
                        src_dur = right - left
                        out_dur = src_dur / speed
                        out_start = output + cursor/24 + ((base_last - right) if reverse else (left - base_first)) / speed
                        entry = dict(box=window['box'], offset=left, start=out_start,
                                     source_start=window['source_start'] + left - window['offset'],
                                     duration=out_dur)
                        if speed != 1.0:
                            entry['source_duration'] = src_dur
                            entry['speed'] = speed
                        if reverse:
                            entry['reverse'] = True
                        result.append(entry)
            else:
                for window in windows:
                    if window['box'] != cover['box']: continue
                    left, right = max(first,window['offset']),min(last,window['offset']+window['duration'])
                    if right > left:
                        result.append(dict(box=window['box'],offset=left,start=output+cursor/24+left-first,
                                           source_start=window['source_start']+left-window['offset'],duration=right-left))
            cursor += cover['frames']
        if not part['coverage'] and part['frames'] and part.get('inserted', True):
            empty.append((output, part['frames']/24))
        output += part['frames']/24
    if clip.get('through_bridges') is True:
        for start, duration in empty:
            after = next((w for w in result if abs(w['start']-start-duration) < 1e-9), None)
            if after and any(abs(w['start']+w['duration']-start) < 1e-9 for w in result):
                result.append(dict(box=None,offset=0,start=start,source_start=after['source_start']-duration,duration=duration))
        result.sort(key=lambda window: window['start'])
    return result


def equivalent(left, right):
    left, right = coalesce(left), coalesce(right)
    return len(left)==len(right) and all(
        all(abs(a[key]-b[key]) < 1e-9 for key in KEYS)
        and abs(a.get('speed', 1.0) - b.get('speed', 1.0)) < 1e-9
        and bool(a.get('reverse')) == bool(b.get('reverse'))
        and abs(a.get('source_duration', a['duration']) - b.get('source_duration', b['duration'])) < 1e-9
        for a,b in zip(left,right)
    )
