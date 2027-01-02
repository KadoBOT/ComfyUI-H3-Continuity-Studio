"""Compose independent tracks on their shared clock. Native generation and legacy sequence output stay separate."""
import copy
import math
import os
import re
import threading
from fractions import Fraction

import av
import numpy as np
import torch
from PIL import Image, ImageDraw

from . import tracks, timeline as rules, media, store, stacks, audio_tracks, bridges, color, cut_transitions, scene_join, sequence_mastering
from .timing import FPS

_LOCK = threading.RLock()
_JOBS = {}
_TRACK_STEM_RE = re.compile(r'_tracks_[0-9a-f]{8}_stem_')
_TRACK_SUBTITLE_RE = re.compile(r'_tracks_[0-9a-f]{8}\.(?:srt|vtt)$')


def _trim_offset(parsed, entries, box_id, box_idx_by_id=None):
    """Base-clip trim_in offset for unstacked entries; baked `trim_head_handle` for stacks."""
    entry = (entries or {}).get(box_id)
    if entry is not None and 'stack' in entry:
        return max(0, int(entry.get('trim_head_handle') or 0))
    ti_list = getattr(parsed, 'trim_in', None) or []
    if box_idx_by_id is not None:
        idx = box_idx_by_id.get(box_id)
        return int(ti_list[idx] or 0) if idx is not None and idx < len(ti_list) else 0
    for idx, b in enumerate(parsed.boxes):
        if b.id == box_id:
            return int(ti_list[idx] or 0) if idx < len(ti_list) else 0
    return 0


def _clip_disabled(parsed, index):
    fn = getattr(rules, "clip_disabled", None)
    if callable(fn):
        return bool(fn(parsed, index))
    flags = getattr(parsed, "disabled", None) or ()
    return bool(flags[index]) if 0 <= index < len(flags) else False


def _placements_by_id(parsed):
    if parsed.placements:
        return parsed.placements
    return {p['id']: p for p in tracks.placements(tracks.document(parsed))}


def _active_inserting_bridges(parsed, entries, active_bridges=None, *, data=None, placements=None, placement_by_id=None, priority=None):
    """Return validated, non-occluded `insert`/`flf2va` bridge IDs for multi-track output."""
    if data is None:
        data = tracks.document(parsed)
    if placements is None:
        placements = tracks.placements(data)
    if placement_by_id is None:
        placement_by_id = {p['id']: p for p in placements}
    if priority is None:
        priority = {t['id']: i for i, t in enumerate(data['tracks'])}
    disabled_ids = {b['id'] for b in data.get('boxes', []) if b.get('disabled') is True}
    active_set = set(active_bridges) if active_bridges is not None else None
    result = set()
    for br in parsed.bridges:
        mode = br.get('mode', 'insert')
        if mode not in ('insert', 'flf2va') or br.get('bypass') is True:
            continue
        bid = br['before']
        if active_set is not None and bid not in active_set:
            continue
        if disabled_ids and (bid in disabled_ids or tracks.predecessor(data, bid) in disabled_ids):
            continue
        b_entry = entries.get('bridge:' + bid)
        if b_entry is None:
            continue
        b_rec = b_entry.get('timeline') or {}
        if b_rec.get('mode', 'insert') != mode:
            continue
        frames = int(br.get('frames') or 0)
        if frames <= 0 or store.played_frames(b_entry) != frames:
            continue
        if b_rec.get('layout') is not None and b_rec.get('layout') != bridges.layout(parsed, br):
            continue
        after_p = placement_by_id.get(bid)
        if after_p is None:
            continue
        if tracks.bridge_occluded(
            data,
            bid,
            spans=placements,
            placement_by_id=placement_by_id,
            disabled_ids=disabled_ids,
            priority=priority,
        ):
            continue
        result.add(bid)
    return result


def edit_list(parsed, manifest, available=None, *, loop_trim=False, active_bridges=None, in_frame=None, out_frame=None):
    data = tracks.document(parsed)
    placements = tracks.placements(data)
    placement_by_id = {p['id']: p for p in placements}
    box_idx_by_id = {b.id: i for i, b in enumerate(parsed.boxes)}
    entries = _entries(manifest) if isinstance(manifest, dict) and 'segments' in manifest else {}
    trim_offset_by_id = {b.id: _trim_offset(parsed, entries, b.id, box_idx_by_id) for b in parsed.boxes}
    priority = {t['id']: i for i, t in enumerate(data['tracks'])}
    edit_bridges = []
    for br in parsed.bridges:
        if br.get('mode', 'insert') != 'edit' or br.get('bypass') is True:
            continue
        bid = br['before']
        if active_bridges is not None and bid not in active_bridges:
            continue
        b_entry = entries.get('bridge:' + bid)
        if b_entry is None:
            continue
        b_rec = b_entry.get('timeline') or {}
        left_n, right_n = int(br['left']), int(br['right'])
        if b_rec.get('mode') != 'edit':
            continue
        if store.played_frames(b_entry) != left_n + right_n:
            continue
        if int(b_rec.get('left') or 0) != left_n or int(b_rec.get('right') or 0) != right_n:
            continue
        if b_rec.get('layout') is not None and b_rec.get('layout') != bridges.layout(parsed, br):
            continue
        after_p = placement_by_id.get(bid)
        after_idx = box_idx_by_id.get(bid)
        before_idx = rules.previous_index(parsed, after_idx) if after_idx is not None else None
        if after_p is None or before_idx is None:
            continue
        if _clip_disabled(parsed, after_idx) or _clip_disabled(parsed, before_idx):
            continue
        before_id = parsed.boxes[before_idx].id
        cut = after_p['start']
        edit_bridges.append((
            after_p['track'],
            before_id,
            bid,
            cut - left_n,
            cut + right_n,
            br.get('audio_mode', 'keep_original'),
        ))
    result = []

    def append(start, end, output, sources, sound=None, bridge=None):
        row = dict(start=start, end=end, outputStart=output, outputEnd=output+end-start,
                   sources=sources, sound=sound, bridgeId=bridge)
        if result:
            last = result[-1]
            n = last['outputEnd']-last['outputStart']
            same = (last['outputEnd'] == output and last['sound'] == sound and last['bridgeId'] == bridge
                    and len(last['sources']) == len(sources)
                    and all(a['id'] == b['id'] and a['weight'] == b['weight'] and a['first']+n == b['first']
                            for a, b in zip(last['sources'], sources)))
            if same:
                last['end'] = end; last['outputEnd'] = row['outputEnd']
                return
        result.append(row)

    sorted_placements = [
        p for p in sorted(placements, key=lambda p: priority[p['track']])
        if p['end'] > p['start']
        and not (p['id'] in box_idx_by_id and _clip_disabled(parsed, box_idx_by_id[p['id']]))
    ]
    n_placements = len(sorted_placements)
    by_start = sorted(range(n_placements), key=lambda i: sorted_placements[i]['start'])
    by_end = sorted(range(n_placements), key=lambda i: sorted_placements[i]['end'])

    switches_by_box = {}
    boundary_set = set()
    for p in sorted_placements:
        boundary_set.add(p['start'])
        boundary_set.add(p['end'])
    for switch in parsed.overlap_switches:
        sw_from = switch['from']
        sw_to = switch['to']
        switches_by_box.setdefault(sw_from, []).append(switch)
        if sw_to != sw_from:
            switches_by_box.setdefault(sw_to, []).append(switch)
        sw_at = switch['at']
        boundary_set.add(sw_at)
        sw_fade = switch.get('fade') or 0
        if sw_fade > 0:
            fade_start = sw_at - sw_fade // 2
            boundary_set.add(fade_start)
            boundary_set.add(fade_start + sw_fade)

    edit_bridges_by_box = {}
    for eb in edit_bridges:
        _, eb_before, eb_after, eb_start, eb_end, _ = eb
        edit_bridges_by_box.setdefault(eb_before, []).append(eb)
        if eb_after != eb_before:
            edit_bridges_by_box.setdefault(eb_after, []).append(eb)
        boundary_set.add(eb_start)
        boundary_set.add(eb_end)

    all_boundaries = sorted(boundary_set)
    n_boundaries = len(all_boundaries)
    active_ranks = set()
    active_by_id = {}
    s_ptr = 0
    e_ptr = 0
    b_ptr = 0
    prev_span_end = None

    active_inserting = _active_inserting_bridges(
        parsed,
        entries,
        active_bridges=active_bridges,
        data=data,
        placements=placements,
        placement_by_id=placement_by_id,
        priority=priority,
    )
    for span in tracks.output_spans(data, active_bridges=active_inserting):
        if span['bridgeId']:
            count = span['outputEnd']-span['outputStart']
            append(span['start'], span['start']+count, span['outputStart'],
                   [dict(id='bridge:'+span['bridgeId'], first=0, weight=1)], 'bridge:'+span['bridgeId'], span['bridgeId'])
            continue
        span_start = span['start']
        span_end = span['end']
        if span_start >= span_end:
            continue
        if prev_span_end is not None and span_start < prev_span_end:
            active_ranks.clear()
            active_by_id.clear()
            s_ptr = 0
            e_ptr = 0
            b_ptr = 0
        prev_span_end = span_end
        span_out_offset = span['outputStart'] - span_start

        while b_ptr < n_boundaries and all_boundaries[b_ptr] <= span_start:
            b_ptr += 1
        points = [span_start]
        while b_ptr < n_boundaries and all_boundaries[b_ptr] < span_end:
            points.append(all_boundaries[b_ptr])
            b_ptr += 1
        points.append(span_end)

        for idx_pt in range(len(points) - 1):
            seg_start = points[idx_pt]
            seg_end = points[idx_pt + 1]
            while s_ptr < n_placements and sorted_placements[by_start[s_ptr]]['start'] <= seg_start:
                rank = by_start[s_ptr]
                p = sorted_placements[rank]
                active_ranks.add(rank)
                active_by_id[p['id']] = p
                s_ptr += 1
            while e_ptr < n_placements and sorted_placements[by_end[e_ptr]]['end'] <= seg_start:
                rank = by_end[e_ptr]
                p = sorted_placements[rank]
                active_ranks.discard(rank)
                active_by_id.pop(p['id'], None)
                e_ptr += 1

            if not active_ranks:
                append(seg_start, seg_end, span_out_offset + seg_start, [], None, None)
                continue

            top = sorted_placements[max(active_ranks)]
            top_id = top['id']

            matched_switch = None
            sw_a = None
            sw_b = None
            for switch in switches_by_box.get(top_id, ()):
                a = active_by_id.get(switch['from'])
                b = active_by_id.get(switch['to'])
                if a is not None and b is not None:
                    matched_switch = switch
                    sw_a = a
                    sw_b = b
                    break

            if matched_switch is not None:
                sw_at = matched_switch['at']
                sw_fade = matched_switch.get('fade') or 0
                sw_sound = matched_switch['sound']
                sw_meta = dict(at=sw_at)
                a_id = sw_a['id']
                b_id = sw_b['id']
                a_base = trim_offset_by_id.get(a_id, 0) - sw_a['start']
                b_base = trim_offset_by_id.get(b_id, 0) - sw_b['start']
                if sw_fade > 0:
                    fade_start = sw_at - sw_fade // 2
                    fade_end = fade_start + sw_fade
                    if fade_start <= seg_start < fade_end:
                        for frame in range(seg_start, seg_end):
                            weight = rules.layers.weight(matched_switch, sw_meta, frame)
                            sources = [
                                dict(id=a_id, first=a_base + frame, weight=1 - weight),
                                dict(id=b_id, first=b_base + frame, weight=weight),
                            ]
                            sources = [s for s in sources if s['weight'] > 0]
                            sound = sw_sound if sw_sound != 'screen' else (b_id if frame >= sw_at else a_id)
                            append(frame, frame + 1, span_out_offset + frame, sources, sound, None)
                        continue
                weight = rules.layers.weight(matched_switch, sw_meta, seg_start)
                sources = [
                    dict(id=a_id, first=a_base + seg_start, weight=1 - weight),
                    dict(id=b_id, first=b_base + seg_start, weight=weight),
                ]
                sources = [s for s in sources if s['weight'] > 0]
                sound = sw_sound if sw_sound != 'screen' else (b_id if seg_start >= sw_at else a_id)
                append(seg_start, seg_end, span_out_offset + seg_start, sources, sound, None)
                continue

            matched_eb = None
            for eb in edit_bridges_by_box.get(top_id, ()):
                if top['track'] == eb[0] and eb[3] <= seg_start < eb[4]:
                    matched_eb = eb
                    break
            if matched_eb is not None:
                _, _, eb_after, eb_start, _, eb_audio_mode = matched_eb
                sources = [dict(id='bridge:' + eb_after, first=seg_start - eb_start, weight=1)]
                sound = ('bridge:' + eb_after) if eb_audio_mode == 'regenerate' else top_id
                append(seg_start, seg_end, span_out_offset + seg_start, sources, sound, eb_after)
                continue

            sources = [dict(id=top_id, first=trim_offset_by_id.get(top_id, 0) + seg_start - top['start'], weight=1)]
            append(seg_start, seg_end, span_out_offset + seg_start, sources, top_id, None)
    has_range = in_frame is not None and out_frame is not None
    if has_range:
        total_frames = result[-1]['outputEnd'] if result else 0
        if out_frame > total_frames:
            raise ValueError(
                f'Export range out_frame ({out_frame}) exceeds timeline length ({total_frames} frames).'
            )
        sliced = []
        for row in result:
            lo = max(in_frame, row['outputStart'])
            hi = min(out_frame, row['outputEnd'])
            if hi <= lo:
                continue
            delta = lo - row['outputStart']
            new_len = hi - lo
            sliced.append(dict(
                start=row['start'] + delta,
                end=row['start'] + delta + new_len,
                outputStart=lo - in_frame,
                outputEnd=hi - in_frame,
                sources=[{**s, 'first': s['first'] + delta} for s in row['sources']],
                sound=row['sound'],
                bridgeId=row['bridgeId'],
            ))
        return sliced
    if loop_trim and result:
        last = result[-1]
        span_len = last['outputEnd'] - last['outputStart']
        if span_len > 1:
            last['end'] -= 1
            last['outputEnd'] -= 1
        elif len(result) > 1 and span_len == 1:
            result.pop()
    return result


def _entries(manifest):
    found = {store.box_of(e): e for e in manifest['segments']}
    found.update({'bridge:'+e['box']: e for e in manifest.get('bridges', [])})
    return found


def _stamp_entry_files(folder, entry_dir, entry, stamps, *, include_overlap):
    video = entry.get('video') or {}
    files = [video.get('file')]
    if include_overlap:
        overlap_file = (video.get('overlap') or {}).get('file')
        if overlap_file:
            files.append(overlap_file)
    has_latents_fn = getattr(store, 'has_segment_latents', None)
    if entry.get('audio_sample_rate') or (has_latents_fn is not None and has_latents_fn(entry_dir, entry)):
        stem = entry.get('stem')
        if stem:
            files.append(stem + '.safetensors')
    for file in files:
        if not file:
            continue
        full_path = os.path.join(entry_dir, file)
        label = file if entry_dir == folder else os.path.relpath(full_path, folder)
        try:
            stat = os.stat(full_path)
            stamps.append([label, stat.st_size, stat.st_mtime_ns])
        except OSError:
            stamps.append([label, None])


def fingerprint(folder, parsed, manifest, mode, crf=16, quality='master', *, active_bridges=None, delivery=None):
    stamps = []
    include_overlap = (quality != 'draft')
    entries = [*manifest['segments'], *manifest.get('layers', []), *manifest.get('patches', []), *manifest.get('bridges', [])]
    seen_entries = set()
    for entry in entries:
        if isinstance(entry, dict):
            seen_entries.add((os.path.normpath(folder), entry.get('stem'), entry.get('created')))
        _stamp_entry_files(folder, folder, entry, stamps, include_overlap=include_overlap)

    take_index = None
    for i, box in enumerate(parsed.boxes):
        if not ((parsed.layers and parsed.layers.get(box.id)) or stacks.has_clip_edits(parsed, i)):
            continue
        if take_index is None:
            take_index = stacks.TakeIndex(folder)
        base_pair = stacks._resolve_base_entry(folder, parsed, manifest, i, take_index=take_index)
        audio_pair = stacks._resolve_audio_base_entry(
            folder, parsed, manifest, i, base_pair=base_pair, take_index=take_index
        )
        for pair in (base_pair, audio_pair):
            if pair is None:
                continue
            p_dir, p_entry = pair
            if not isinstance(p_entry, dict):
                continue
            ekey = (os.path.normpath(p_dir), p_entry.get('stem'), p_entry.get('created'))
            if ekey not in seen_entries:
                seen_entries.add(ekey)
                _stamp_entry_files(folder, p_dir, p_entry, stamps, include_overlap=include_overlap)
        base_entry = base_pair[1] if base_pair is not None else None
        if base_entry is not None:
            for patch, p_dir, p_entry in stacks._active_patches(
                folder, parsed, manifest, i, base_entry, take_index=take_index
            ):
                if isinstance(p_entry, dict):
                    resolved_dir = p_dir or folder
                    ekey = (os.path.normpath(resolved_dir), p_entry.get('stem'), p_entry.get('created'))
                    if ekey not in seen_entries:
                        seen_entries.add(ekey)
                        _stamp_entry_files(folder, resolved_dir, p_entry, stamps, include_overlap=include_overlap)
                if patch.get('spatial_mask') is not None:
                    stamps.append([
                        'spatial_mask',
                        box.id,
                        patch.get('id'),
                        stacks._spatial_mask_stamp(patch.get('spatial_mask')),
                    ])
    source=manifest.get('source') or {}
    for file in [source.get('file'),source.get('audio')]:
        if not file: continue
        try:
            stat=os.stat(os.path.join(folder,file));stamps.append([file,stat.st_size,stat.st_mtime_ns])
        except OSError: stamps.append([file,None])
    soundtrack = audio_tracks.marked(parsed, manifest.get('reference_audio'))
    payload = dict(layout=tracks.document(parsed), layers=parsed.layers, switches=parsed.switches,
                   stamps=stamps, soundtrack=audio_tracks.soundtrack_sources(soundtrack), mode=mode, crf=crf)
    if any(stacks.has_clip_edits(parsed, i) for i in range(len(parsed.boxes))):
        payload['clip_edits'] = dict(trim_in=parsed.trim_in, trim_out=parsed.trim_out,
                                     source_take=parsed.source_take,
                                     audio_source_take=getattr(parsed, 'audio_source_take', ()),
                                     freeze=parsed.freeze, patches=parsed.patches,
                                     speed=getattr(parsed, 'speed', ()),
                                     reverse=getattr(parsed, 'reverse', ()),
                                     audio_pitch_preserve=getattr(parsed, 'audio_pitch_preserve', ()))
    disabled_flags = [_clip_disabled(parsed, i) for i in range(len(parsed.boxes))]
    if any(disabled_flags):
        payload['disabled'] = disabled_flags
    if quality != 'master':
        payload['quality'] = quality
    if soundtrack and parsed.bridges:
        payload['bridge_sound'] = store.BRIDGE_SOUND
    if mode == 'full' and rules.is_loop_trim_active(parsed):
        payload['loop_trim'] = True
    if active_bridges is not None:
        payload['active_bridges'] = sorted(active_bridges)
    ct_fp = cut_transitions.fingerprint_payload(getattr(parsed, 'cut_transitions', None))
    if ct_fp:
        payload['cut_transitions'] = ct_fp
    cg_fp = sequence_mastering.grade_fingerprint(parsed)
    if cg_fp:
        payload['color_grade'] = cg_fp
    from . import subtitles as _subtitles
    fp_entries = _entries(manifest) if isinstance(manifest, dict) and 'segments' in manifest else {}
    active_inserting = _active_inserting_bridges(parsed, fp_entries, active_bridges=active_bridges)
    effective_delivery = (
        _subtitles.attach_subtitle_digest(delivery, parsed, active_bridges=active_inserting)
        if delivery else delivery
    )
    effective_delivery = media.attach_reframing_digest(effective_delivery, parsed) if effective_delivery else effective_delivery
    dkey = media.delivery_fingerprint_key(effective_delivery)
    if dkey is not None:
        payload['delivery'] = dkey
    return rules._digest(payload)


def _missing(folder, parsed, row, entries):
    needs = [(s['id'], s['first']) for s in row['sources']]
    if row['sound'] and row['sound'] not in [n for n, _ in needs]:
        p = _placements_by_id(parsed).get(row['sound'])
        needs.append((row['sound'], _trim_offset(parsed, entries, row['sound'])+row['start']-p['start'] if p else 0))
    count = row['outputEnd']-row['outputStart']
    for identity, first in needs:
        entry = entries.get(identity)
        if not entry or not entry.get('video') or not os.path.isfile(os.path.join(folder, entry['video']['file'])):
            return identity
        head_handle = max(0, int(entry.get('trim_head_handle') or 0)) if 'stack' in entry else 0
        if first + count > head_handle + store.played_frames(entry):
            return identity
    return None


def _track_frames(path, picks, size, source_space, target_space='sRGB', *, check_cancel=None,
                  framing_mode='center_crop', crop_x=0.0, reframe=False):
    """Decode picked frames of `path` to float32 [H, W, 3] in [0, 1] in `target_space` at `size`."""
    if not picks:
        return
    width, height = size
    position, last = 0, None
    with av.open(path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            if check_cancel is not None and (number % media._CANCEL_CHECK_INTERVAL == 0):
                check_cancel()
            if position >= len(picks):
                break
            if number < picks[position]:
                continue
            last = media._frame_to_rgb(
                frame, source_space, target_space, width, height, color,
                framing_mode=framing_mode, crop_x=crop_x, reframe=reframe,
            )
            while position < len(picks) and picks[position] == number:
                yield last
                position += 1
    if last is None:
        raise ValueError(f'{os.path.basename(path)} has no frames')
    for _ in range(position, len(picks)):
        yield last


def _prepare_rows(folder, name, parsed, manifest, crf, mode='full', *, active_bridges=None, delivery=None):
    """Prepare substituted entries, edit-list rows, and loop-trim state without decoding any video frames."""
    spec = delivery or {}
    in_frame = spec.get('in_frame')
    out_frame = spec.get('out_frame')
    has_range = in_frame is not None and out_frame is not None
    view = manifest
    waiting_all = []
    if parsed.layers or any(stacks.has_clip_edits(parsed, i) for i in range(len(parsed.boxes))):
        view, waiting_all = stacks.substitute(
            folder, parsed, manifest, len(parsed.boxes), crf, partial=(mode != 'full' or has_range)
        )
        if waiting_all and mode == 'full' and not has_range:
            return None, None, None, False, ' '.join(waiting_all)
    entries = _entries(view)
    source = manifest.get('source')
    if mode == 'partial' and source:
        entries['source'] = dict(stem=name+'_source', frames=source['frames'], context_frames=0,
                                 video=dict(file=source['file'], fps=24), audio_sample_rate=None)
    loop_trim = (mode == 'full' and not has_range and rules.is_loop_trim_active(parsed))
    try:
        spans = edit_list(
            parsed, view, loop_trim=loop_trim, active_bridges=active_bridges,
            in_frame=in_frame, out_frame=out_frame,
        )
    except ValueError as error:
        return None, None, None, False, str(error)
    if has_range and mode == 'full' and waiting_all:
        box_index = {box.id: idx for idx, box in enumerate(parsed.boxes)}
        used_indices = set()
        for row in spans:
            for s in row['sources']:
                if s['id'] in box_index:
                    used_indices.add(box_index[s['id']])
            if row['sound'] in box_index:
                used_indices.add(box_index[row['sound']])
        range_waiting = stacks.waiting(folder, parsed, manifest, len(parsed.boxes), indices=used_indices)
        if range_waiting:
            return None, None, None, False, ' '.join(range_waiting)
    rows = []
    note = ''
    for row in spans:
        missing = _missing(folder, parsed, row, entries)
        if missing:
            note = f'Missing footage for clip {missing} at {row["start"]/FPS:.2f} s.'
            if mode == 'full':
                return None, None, None, False, note
            if mode == 'so_far':
                break
            if source and row['end'] <= source['frames'] and os.path.isfile(os.path.join(folder, source['file'])):
                row = {**row, 'sources': [dict(id='source', first=row['start'], weight=1)], 'sound': 'source'}
            else:
                row = {**row, 'sources': [], 'sound': None, 'missing': missing}
        rows.append(row)
    if not rows:
        return None, None, None, False, note or 'No visible footage is ready.'
    return view, entries, rows, loop_trim, note


def _assemble_rows_audio(folder, parsed, manifest, entries, rows, *, loop_trim=False, spec=None, source=None,
                         box_index=None, tr_by_box=None, loudness_report=None, view=None, active_bridges=None):
    """Assemble multi-track generated, soundtrack, routed mix, and per-slot stem audio without decoding video frames."""
    spec = spec or {}
    if box_index is None:
        box_index = {box.id: idx for idx, box in enumerate(parsed.boxes)}
    if tr_by_box is None:
        tr_by_box = cut_transitions.by_before(getattr(parsed, 'cut_transitions', None))
    source_sound = None
    if source and source.get('audio'):
        from safetensors import safe_open
        with safe_open(os.path.join(folder, source['audio']), framework='pt') as stream:
            source_sound = (stream.get_tensor('waveform'), int(stream.metadata()['sample_rate']))
    in_frame = spec.get('in_frame')
    out_frame = spec.get('out_frame')
    has_range = in_frame is not None and out_frame is not None
    pad_fn = getattr(cut_transitions, 'audio_range_pad', None)
    audio_pad = pad_fn(getattr(parsed, 'cut_transitions', None)) if callable(pad_fn) else 0
    full_row_list = None
    audio_trim = None
    if has_range and audio_pad > 0:
        full_row_list = edit_list(
            parsed, view if view is not None else manifest, loop_trim=loop_trim, active_bridges=active_bridges
        )
        total_frames = full_row_list[-1]['outputEnd'] if full_row_list else 0
        pad_in, pad_out = cut_transitions.padded_audio_range(in_frame, out_frame, total_frames, pad=audio_pad)
        gen_rows = edit_list(
            parsed,
            view if view is not None else manifest,
            loop_trim=loop_trim,
            active_bridges=active_bridges,
            in_frame=pad_in,
            out_frame=pad_out,
        )
        audio_trim = (in_frame - pad_in, out_frame - in_frame)
    else:
        gen_rows = rows
    trim_lo = audio_trim[0] if audio_trim is not None else None
    trim_hi = (audio_trim[0] + audio_trim[1]) if audio_trim is not None else None
    sound_items, own_sound, sound_cut_audio, sound_joins = [], [], [], []
    prev_sound_id = None
    prev_was_bridge = False
    active_bridge_boxes = {
        bridge['before']
        for bridge in getattr(parsed, 'all_bridges', ()) or ()
        if isinstance(bridge, dict) and bridge.get('bypass') is not True
    }
    waveform_cache = {}
    missing_wave_errors = {}
    placements_by_id = _placements_by_id(parsed)

    def _load_row_wave(sound_id, entry, allow_missing_file):
        if not (entry and entry.get('audio_sample_rate')):
            return None
        if sound_id in missing_wave_errors:
            if allow_missing_file:
                return None
            raise missing_wave_errors[sound_id]
        if sound_id not in waveform_cache:
            try:
                waveform_cache[sound_id] = store.load_waveform(folder, entry)
            except (FileNotFoundError, OSError) as exc:
                missing_wave_errors[sound_id] = exc
                if allow_missing_file:
                    return None
                raise
        return waveform_cache[sound_id]

    for row in gen_rows:
        count = row['outputEnd'] - row['outputStart']
        sound_id = row['sound']
        if sound_id in box_index and _clip_disabled(parsed, box_index[sound_id]):
            sound_id = None
        entry = entries.get(sound_id)
        in_pad_margin = (
            trim_lo is not None and (row['outputEnd'] <= trim_lo or row['outputStart'] >= trim_hi)
        )
        wave = _load_row_wave(sound_id, entry, in_pad_margin)
        p = placements_by_id.get(sound_id)
        if p:
            first = _trim_offset(parsed, entries, sound_id) + row['start'] - p['start']
        elif row['sources'] and row['sources'][0]['id'] == sound_id:
            first = row['sources'][0]['first']
        else:
            first = 0
        rate = entry.get('audio_sample_rate') if wave is not None else None
        is_source = sound_id == 'source' and source_sound
        if is_source:
            wave, rate = source_sound
            first = row['start']
        is_bridge_sound = bool(sound_id and str(sound_id).startswith('bridge:'))
        is_bridge_row = bool(row.get('bridgeId') or is_bridge_sound)
        break_seam = bool(is_bridge_sound or is_source or entry is None)
        continues_prev = (not break_seam and prev_sound_id in box_index and sound_id in box_index
                          and not parsed.boxes[box_index[sound_id]].cut
                          and rules.previous_index(parsed, box_index[sound_id]) == box_index[prev_sound_id])
        played = store.played_frames(entry) if entry is not None and not break_seam else None
        ca = None
        if (not is_bridge_row and not prev_was_bridge and not is_source
                and prev_sound_id in box_index and sound_id in box_index
                and sound_id not in active_bridge_boxes
                and rules.previous_index(parsed, box_index[sound_id]) == box_index[prev_sound_id]):
            tr = tr_by_box.get(sound_id)
            if cut_transitions.is_audio_active(tr):
                ca = {
                    'offset_frames': int(tr.get('audio_offset') or 0),
                    'crossfade_frames': int(tr.get('audio_crossfade') or 0),
                }
        sound_items.append((None if is_source else entry, first, count, played, wave, rate, break_seam, continues_prev))
        sound_cut_audio.append(ca)
        if sound_id in box_index:
            row_join = scene_join.resolve_entry_join(entry, box=parsed.boxes[box_index[sound_id]])
        elif is_source or entry is None:
            row_join = 'new_scene'
        else:
            row_join = scene_join.resolve_entry_join(entry)
        sound_joins.append(row_join)
        prev_sound_id = None if (is_bridge_sound or is_source) else sound_id
        prev_was_bridge = is_bridge_row
    for row in rows:
        count = row['outputEnd'] - row['outputStart']
        sound_id = row['sound']
        if sound_id in box_index and _clip_disabled(parsed, box_index[sound_id]):
            sound_id = None
        entry = entries.get(sound_id)
        if row.get('bridgeId') and entry:
            wave = _load_row_wave(sound_id, entry, False)
            rate = entry.get('audio_sample_rate') if wave is not None else None
            p = placements_by_id.get(sound_id)
            if p:
                first = _trim_offset(parsed, entries, sound_id) + row['start'] - p['start']
            elif row['sources'] and row['sources'][0]['id'] == sound_id:
                first = row['sources'][0]['first']
            else:
                first = 0
            # Under a soundtrack, an inserted bridge still plays its own audio.
            own_sound.append(media.entry_audio_window(entry, first, count, wave, rate))
        else:
            own_sound.append(None)
    assemble_kwargs = {
        'loop_wrap': bool(loop_trim and not has_range),
        'cut_audio': sound_cut_audio if any(sound_cut_audio) else None,
    }
    if any(j == 'new_scene' for j in sound_joins):
        assemble_kwargs['joins'] = sound_joins
    if not bool(spec.get('room_tone_matching', True)):
        assemble_kwargs['room_tone_matching'] = False
    generated_sound = media.assemble_entry_audio(sound_items, **assemble_kwargs)
    if audio_trim is not None:
        generated_sound = media.slice_audio_frames(generated_sound, audio_trim[0], audio_trim[1])
    soundtrack = audio_tracks.marked(parsed, manifest.get('reference_audio'))
    soundtrack_sound = None
    coverage = []
    movie_offset = 0
    clip_spans = None
    if soundtrack:
        doc = tracks.document(parsed)
        active_inserting = _active_inserting_bridges(parsed, entries, active_bridges=active_bridges, data=doc)
        inserting_bridges = {s['bridgeId'] for s in tracks.output_spans(doc, active_bridges=active_inserting) if s['bridgeId']}
        if has_range:
            movie_offset = tracks.timeline_frame(doc, in_frame, active_bridges=active_inserting)['frame']
        priority = {t['id']: i for i, t in enumerate(doc['tracks'])}

        def _cover_for_box(box_id, raw_first, cnt, *, is_stacked=False):
            idx = box_index.get(box_id)
            if idx is not None:
                spd = rules.clip_speed(parsed, idx)
                rev = rules.clip_reverse(parsed, idx)
                if spd != 1.0 or rev:
                    t_in = int((getattr(parsed, 'trim_in', ()) or ())[idx] or 0) if idx < len(getattr(parsed, 'trim_in', ()) or ()) else 0
                    t_out_list = getattr(parsed, 'trim_out', ()) or ()
                    t_out = t_out_list[idx] if idx < len(t_out_list) else None
                    played = rules._rendered_frames(parsed, idx)
                    src_end = played if t_out is None else min(played, int(t_out))
                    vis = rules.visible_frames(parsed, idx)
                    return dict(
                        box=box_id,
                        first=raw_first,
                        frames=cnt,
                        speed=spd,
                        reverse=rev,
                        source_start=t_in,
                        source_end=src_end,
                        visible_frames=vis,
                    )
            st_entry = entries.get(box_id) or {}
            extra_trim = (
                max(0, int(st_entry.get('trim_in') or 0) - max(0, int(st_entry.get('trim_head_handle') or 0)))
                if is_stacked
                else 0
            )
            return dict(box=box_id, first=raw_first + extra_trim, frames=cnt)

        def _rows_to_coverage(row_list, own_list=None):
            cov_parts = []
            for idx_r, row in enumerate(row_list):
                own = own_list[idx_r] if own_list is not None else None
                cnt = row['outputEnd'] - row['outputStart']
                is_inserting = row['bridgeId'] in inserting_bridges
                if is_inserting:
                    cov = []
                elif row['bridgeId']:
                    owner_id = row['sound'] if row['sound'] in placements_by_id else None
                    if owner_id is None:
                        active_p = sorted(
                            (pl for pl in placements_by_id.values() if pl['start'] <= row['start'] < pl['end']),
                            key=lambda pl: priority[pl['track']],
                        )
                        owner_id = active_p[-1]['id'] if active_p else None
                    owner_p = placements_by_id.get(owner_id) if owner_id else None
                    if owner_p is not None:
                        owner_entry = entries.get(owner_id) or {}
                        owner_idx = box_index.get(owner_id)
                        owner_retimed = (
                            owner_idx is not None
                            and (rules.clip_speed(parsed, owner_idx) != 1.0 or rules.clip_reverse(parsed, owner_idx))
                        )
                        if owner_retimed:
                            cov = [_cover_for_box(owner_id, row['start'] - owner_p['start'], cnt, is_stacked=False)]
                        else:
                            owner_trim = int(owner_entry.get('trim_in') or 0) if 'stack' in owner_entry else _trim_offset(parsed, entries, owner_id)
                            cov = [dict(box=owner_id, first=owner_trim + row['start'] - owner_p['start'], frames=cnt)]
                    else:
                        cov = []
                else:
                    cov = []
                    for s in row['sources'][:1]:
                        s_id = s['id']
                        s_idx = box_index.get(s_id)
                        s_retimed = (
                            s_idx is not None
                            and (rules.clip_speed(parsed, s_idx) != 1.0 or rules.clip_reverse(parsed, s_idx))
                        )
                        s_p = placements_by_id.get(s_id) if s_retimed else None
                        raw_first = (row['start'] - s_p['start']) if s_p is not None else s['first']
                        cov.append(
                            _cover_for_box(
                                s_id,
                                raw_first,
                                cnt,
                                is_stacked='stack' in (entries.get(s_id) or {}),
                            )
                        )
                entry_cov = dict(frames=cnt, coverage=cov, inserted=is_inserting)
                if is_inserting and own:
                    entry_cov['own'] = own
                cov_parts.append(entry_cov)
            return cov_parts

        coverage = _rows_to_coverage(rows, own_sound)
        if hasattr(audio_tracks, 'clip_spans_on_output'):
            if full_row_list is None:
                full_row_list = edit_list(
                    parsed, view if view is not None else manifest, loop_trim=loop_trim, active_bridges=active_bridges
                )
            full_cov = _rows_to_coverage(full_row_list)
            clip_spans = audio_tracks.clip_spans_on_output(
                soundtrack, full_cov, output_offset_sec=float(in_frame) / 24.0 if has_range else 0.0
            )
        if spec.get('audio_routing', 'replace') != 'generated_only':
            st_kwargs = dict(loop_wrap=loop_trim, movie_offset=movie_offset)
            if clip_spans is not None:
                st_kwargs['clip_spans'] = clip_spans
            soundtrack_sound = audio_tracks.soundtrack_audio(soundtrack, coverage, **st_kwargs)
    sound = media.mix_audio_buses(
        generated_sound,
        soundtrack_sound,
        mode=spec.get('audio_routing', 'replace'),
        generated_gain_db=spec.get('generated_gain_db', 0.0),
        soundtrack_gain_db=spec.get('soundtrack_gain_db', 0.0),
        clip_protect=bool(spec.get('audio_clip_protection', True)),
        loudness_target_lufs=spec.get('loudness_target_lufs'),
        loudness_preset=spec.get('loudness_preset', 'off'),
        loudness_report=loudness_report,
    )
    slot_kwargs = dict(
        loop_wrap=loop_trim,
        movie_offset=movie_offset,
        clip_protect=bool(spec.get('audio_clip_protection', True)),
    )
    if clip_spans is not None:
        slot_kwargs['clip_spans'] = clip_spans
    slot_audios = (
        audio_tracks.soundtrack_slot_audios(soundtrack, coverage, **slot_kwargs)
        if (soundtrack and spec.get('export_stems'))
        else {}
    )
    return sound, generated_sound, slot_audios


def assemble_audio(folder, name, parsed, manifest, crf, mode='full', *, active_bridges=None, delivery=None,
                   loudness_report=None):
    """Assemble multi-track routed mix, generated bus, and soundtrack slot stems without decoding video frames."""
    spec = delivery or media.resolve_delivery_spec(None, default_crf=crf, check_available=False)
    view, entries, rows, loop_trim, note = _prepare_rows(
        folder, name, parsed, manifest, crf, mode=mode, active_bridges=active_bridges, delivery=spec
    )
    if rows is None:
        raise ValueError(note)
    return _assemble_rows_audio(
        folder,
        parsed,
        manifest,
        entries,
        rows,
        loop_trim=loop_trim,
        spec=spec,
        source=manifest.get('source'),
        loudness_report=loudness_report,
        view=view,
        active_bridges=active_bridges,
    )


def build(folder, name, parsed, manifest, crf, mode='full', quality='master', *, active_bridges=None, mastering=None,
          delivery=None, check_cancel=None):
    """Write a CPU-composed movie, return its record and a user-facing note. Does not mutate the manifest."""
    if check_cancel is not None:
        check_cancel()
    opts = sequence_mastering.normalize_options(mastering)
    from . import subtitles as _subtitles
    raw_entries = _entries(manifest) if isinstance(manifest, dict) and 'segments' in manifest else {}
    raw_active_inserting = _active_inserting_bridges(parsed, raw_entries, active_bridges=active_bridges)
    spec = delivery or media.resolve_delivery_spec(None, default_crf=crf, check_available=False)
    spec = _subtitles.attach_subtitle_digest(spec, parsed, active_bridges=raw_active_inserting)
    effective_crf = spec['crf'] if spec.get('crf') is not None else crf
    key = fingerprint(folder, parsed, manifest, mode, effective_crf, quality=quality,
                      active_bridges=active_bridges, delivery=spec)
    view, entries, rows, loop_trim, note = _prepare_rows(
        folder, name, parsed, manifest, crf, mode=mode, active_bridges=active_bridges, delivery=spec
    )
    if rows is None:
        return None, note
    active_inserting = _active_inserting_bridges(parsed, entries, active_bridges=active_bridges)
    caption_renderer = _subtitles.make_burn_in_renderer(parsed, spec, active_bridges=active_inserting)
    source = manifest.get('source')
    box_index = {box.id: idx for idx, box in enumerate(parsed.boxes)}
    tr_by_box = cut_transitions.by_before(getattr(parsed, 'cut_transitions', None))

    def _same_track_transition(prev_row, curr_row):
        if not prev_row or not curr_row or prev_row['bridgeId'] or curr_row['bridgeId']:
            return None
        if len(prev_row['sources']) != 1 or len(curr_row['sources']) != 1:
            return None
        psrc, csrc = prev_row['sources'][0], curr_row['sources'][0]
        if psrc['weight'] != 1 or csrc['weight'] != 1:
            return None
        pidx, cidx = box_index.get(psrc['id']), box_index.get(csrc['id'])
        if pidx is None or cidx is None or rules.previous_index(parsed, cidx) != pidx:
            return None
        tr = tr_by_box.get(csrc['id'])
        return tr if cut_transitions.is_visual_active(tr) else None

    in_frame = spec.get('in_frame')
    out_frame = spec.get('out_frame')
    has_range = in_frame is not None and out_frame is not None
    video_rows = rows
    video_pad_in = 0
    use_video_trim = False
    visual_pad_fn = getattr(cut_transitions, 'visual_range_pad', None)
    visual_pad = visual_pad_fn(getattr(parsed, 'cut_transitions', None)) if (has_range and callable(visual_pad_fn)) else 0
    if has_range and visual_pad > 0:
        full_row_list = edit_list(parsed, view, loop_trim=loop_trim, active_bridges=active_bridges)
        total_frames = full_row_list[-1]['outputEnd'] if full_row_list else 0
        vpad_in, vpad_out = cut_transitions.padded_visual_range(in_frame, out_frame, total_frames, pad=visual_pad)
        raw_pad_rows = edit_list(
            parsed,
            view,
            loop_trim=loop_trim,
            active_bridges=active_bridges,
            in_frame=vpad_in,
            out_frame=vpad_out,
        )

        def _missing_video(row):
            count = row['outputEnd'] - row['outputStart']
            for src in row['sources']:
                entry = entries.get(src['id'])
                if not entry or not entry.get('video') or not os.path.isfile(os.path.join(folder, entry['video']['file'])):
                    return src['id']
                head_handle = stacks.head_handle_frames(entry)
                if src['first'] + count > head_handle + store.played_frames(entry):
                    return src['id']
            return None

        in_range_idxs = [
            i for i, r in enumerate(raw_pad_rows)
            if vpad_in + r['outputEnd'] > in_frame and vpad_in + r['outputStart'] < out_frame
        ]
        if in_range_idxs and all(_missing_video(raw_pad_rows[i]) is None for i in in_range_idxs):
            lo_idx = in_range_idxs[0]
            while lo_idx > 0 and _missing_video(raw_pad_rows[lo_idx - 1]) is None:
                lo_idx -= 1
            hi_idx = in_range_idxs[-1]
            while hi_idx + 1 < len(raw_pad_rows) and _missing_video(raw_pad_rows[hi_idx + 1]) is None:
                hi_idx += 1
            cand_rows = raw_pad_rows[lo_idx:hi_idx + 1]
            shift = cand_rows[0]['outputStart']
            eff_pad_in = vpad_in + shift
            eff_pad_out = vpad_in + cand_rows[-1]['outputEnd']
            rebased_rows = [
                {**r, 'outputStart': r['outputStart'] - shift, 'outputEnd': r['outputEnd'] - shift}
                for r in cand_rows
            ]
            if (eff_pad_in < in_frame or eff_pad_out > out_frame) and any(
                _same_track_transition(rebased_rows[i], rebased_rows[i + 1]) is not None
                for i in range(len(rebased_rows) - 1)
            ):
                video_rows = rebased_rows
                video_pad_in = eff_pad_in
                use_video_trim = True

    used = list(dict.fromkeys(s['id'] for row in video_rows for s in row['sources']))
    if not used and parsed.boxes and all(_clip_disabled(parsed, i) for i in range(len(parsed.boxes))):
        return None, 'All clips are disabled.'
    sig_by_id = {identity: media._signature(os.path.join(folder, entries[identity]['video']['file'])) for identity in used}
    fallback_sigs = []
    if not sig_by_id:
        for entry in entries.values():
            vfile = (entry.get('video') or {}).get('file') if isinstance(entry, dict) else None
            if vfile and os.path.isfile(os.path.join(folder, vfile)):
                try:
                    fallback_sigs.append(media._signature(os.path.join(folder, vfile)))
                except (OSError, ValueError):
                    pass
        if not fallback_sigs and isinstance(source, dict) and source.get('file'):
            spath = os.path.join(folder, source['file'])
            if os.path.isfile(spath):
                try:
                    fallback_sigs.append(media._signature(spath))
                except (OSError, ValueError):
                    pass
    all_sigs = list(sig_by_id.values()) or fallback_sigs
    target_space = color.target_space([s[5] for s in all_sigs]) if all_sigs else color.target_space([])
    hdr = target_space in color.HDR_SPACES
    codec = media.CODEC_OF_STREAM.get(all_sigs[0][0], 'H.264') if all_sigs else 'H.264'
    width, height = min((s[2:4] for s in all_sigs), key=lambda p: p[0] * p[1], default=(256, 144))
    has_social_reframe = bool(spec.get('target_width') and spec.get('target_height'))
    framing_mode = spec.get('framing_mode', 'center_crop')
    if has_social_reframe:
        width = max(2, int(spec['target_width']) - (int(spec['target_width']) % 2))
        height = max(2, int(spec['target_height']) - (int(spec['target_height']) % 2))
    out_fps = max((float((entries[s].get('video') or {}).get('fps') or FPS)
                   for s in used if s in entries and entries[s].get('video')), default=0.0)
    if out_fps <= 0:
        out_fps = max((float((entry.get('video') or {}).get('fps') or FPS)
                       for entry in entries.values() if isinstance(entry, dict) and entry.get('video')),
                      default=float(FPS))
    out_rate = Fraction(FPS) if abs(out_fps - FPS) < 1e-3 else Fraction(str(round(out_fps, 6)))
    k_mult = media._fps_multiplier(out_fps)
    decay_len = max(1, round(media.OVERLAP_EXPOSURE_DECAY_SECONDS * out_fps))
    if use_video_trim:
        pad_out_origin = round(video_pad_in * out_fps / float(FPS))
        row_out_windows = []
        for row in video_rows:
            abs_start, count = media.window_at_fps(
                video_pad_in + row['outputStart'],
                row['outputEnd'] - row['outputStart'],
                out_fps,
            )
            row_out_windows.append((abs_start - pad_out_origin, count))
        in_out = round(in_frame * out_fps / float(FPS))
        out_out = round(out_frame * out_fps / float(FPS))
        video_trim_range = (max(0, in_out - pad_out_origin), max(0, out_out - pad_out_origin))
        unpadded_row_out_counts = [
            media.window_at_fps(in_frame + row['outputStart'], row['outputEnd'] - row['outputStart'], out_fps)[1]
            for row in rows
        ]
    else:
        pad_out_origin = 0
        row_out_windows = [
            media.window_at_fps(row['outputStart'], row['outputEnd'] - row['outputStart'], out_fps)
            for row in video_rows
        ]
        video_trim_range = None
        unpadded_row_out_counts = [out_count for _, out_count in row_out_windows]
    row_out_counts = [out_count for _, out_count in row_out_windows]
    row_next_cut = [None] * len(video_rows)
    for row_idx in range(len(video_rows) - 1):
        cut_tr = _same_track_transition(video_rows[row_idx], video_rows[row_idx + 1])
        out_count = row_out_counts[row_idx]
        next_out_count = row_out_counts[row_idx + 1]
        if cut_tr is not None and out_count > 0 and next_out_count > 0:
            tr_out = max(1, round(int(cut_tr['frames']) * out_fps / float(FPS)))
            span = cut_transitions.transition_span(tr_out, out_count, next_out_count)
            if span[0] + span[1] > 0:
                row_next_cut[row_idx] = (cut_tr, span[0], span[1])

    def _source_pick(row, src, out_start, out_f):
        fps = entries[src['id']]['video'].get('fps') or FPS
        fps_frac = Fraction(str(round(float(fps), 6)))
        total_src = max(1, int(entries[src['id']]['video'].get('frames') or 0) or 10**9)
        tl_offset = (
            (Fraction(pad_out_origin + out_start + out_f) + Fraction(1, 2)) * Fraction(FPS) / out_rate
            - Fraction(video_pad_in + row['outputStart'])
        )
        raw_idx = math.floor((Fraction(src['first']) + tl_offset) * fps_frac / Fraction(FPS))
        return min(total_src - 1, max(0, raw_idx))

    picks = {identity: [] for identity in used}
    for row_idx, (row, (out_start, out_count)) in enumerate(zip(video_rows, row_out_windows)):
        prev_cut = row_next_cut[row_idx - 1] if row_idx > 0 else None
        if prev_cut is not None and prev_cut[1] > 0:
            b_src = row['sources'][0]
            for out_f in range(-prev_cut[1], 0):
                picks[b_src['id']].append(_source_pick(row, b_src, out_start, out_f))
        for source in row['sources']:
            for out_f in range(out_count):
                picks[source['id']].append(_source_pick(row, source, out_start, out_f))
        next_cut = row_next_cut[row_idx]
        if next_cut is not None and next_cut[2] > 0:
            a_src = row['sources'][0]
            for out_f in range(out_count, out_count + next_cut[2]):
                picks[a_src['id']].append(_source_pick(row, a_src, out_start, out_f))
    def _identity_crop_x(identity):
        if identity in box_index:
            return rules.clip_crop_x(parsed, box_index[identity])
        if isinstance(identity, str) and identity.startswith('bridge:'):
            target_id = identity[7:]
            if target_id in box_index:
                return rules.clip_crop_x(parsed, box_index[target_id])
        return 0.0

    streams = {
        identity: _track_frames(
            os.path.join(folder, entries[identity]['video']['file']), frames,
            (width, height), sig_by_id[identity][5], target_space,
            check_cancel=check_cancel,
            framing_mode=framing_mode,
            crop_x=_identity_crop_x(identity),
            reframe=has_social_reframe,
        )
        for identity, frames in picks.items()
    }
    loudness_report = {}
    sound, generated_sound, slot_audios = _assemble_rows_audio(
        folder,
        parsed,
        manifest,
        entries,
        rows,
        loop_trim=loop_trim,
        spec=spec,
        source=manifest.get('source'),
        box_index=box_index,
        tr_by_box=tr_by_box,
        loudness_report=loudness_report,
        view=view,
        active_bridges=active_bridges,
    )
    if sound is not None and sequence_mastering.is_audio_active(opts):
        has_soundtrack = bool(audio_tracks.marked(parsed, manifest.get('reference_audio')))
        seam_samples, clip_spans = sequence_mastering.audio_layout_for_track_rows(
            rows, entries, sound[1], parsed=parsed, has_soundtrack=has_soundtrack
        )
        sound, _ = sequence_mastering.master_audio(
            sound,
            loudness_preset=opts['loudness_preset'],
            declick_seams=opts['declick_seams'],
            balance_clips=opts['balance_clips'] and not has_soundtrack,
            seam_samples=seam_samples,
            clip_spans=clip_spans,
        )
    if check_cancel is not None:
        check_cancel()
    stems = []
    if spec.get('export_stems'):
        if check_cancel is not None:
            check_cancel()
        stems = media.export_audio_stems(
            folder,
            f'{name}_tracks_{key[:8]}',
            generated=generated_sound,
            soundtrack_slots=slot_audios,
            mixed=sound,
            stem_format=spec.get('stem_format', 'wav'),
        )
    has_grades = rules.has_active_color_grades(parsed) if parsed is not None else False
    row_graders = (
        sequence_mastering.prepare_track_row_graders(
            folder, video_rows, entries, sig_by_id, width, height, color, parsed=parsed, color_match=opts['color_match']
        )
        if (sequence_mastering.is_video_active(opts) or has_grades)
        else None
    )
    source_graders = (
        sequence_mastering.prepare_track_source_graders(parsed)
        if has_grades
        else {}
    )
    ext = spec.get('extension', '.mp4')
    file_key = sequence_mastering.cache_tag(key, opts, timeline=parsed)
    filename = f'tracks@{file_key}{ext}'
    path = os.path.join(folder, filename)
    temporary = path+f'.{threading.get_ident()}.tmp{ext}'
    def _continuing_pair(prev_row, curr_row):
        if not prev_row or prev_row['bridgeId'] or curr_row['bridgeId']:
            return None
        if len(prev_row['sources']) != 1 or len(curr_row['sources']) != 1:
            return None
        psrc, csrc = prev_row['sources'][0], curr_row['sources'][0]
        if psrc['weight'] != 1 or csrc['weight'] != 1 or csrc['first'] != 0:
            return None
        pentry, centry = entries.get(psrc['id']), entries.get(csrc['id'])
        pidx, cidx = box_index.get(psrc['id']), box_index.get(csrc['id'])
        if not pentry or not centry or pidx is None or cidx is None:
            return None
        if rules.previous_index(parsed, cidx) != pidx or parsed.boxes[cidx].cut:
            return None
        if not media.continuation_seam_eligible(pentry, centry):
            return None
        prev_head = stacks.head_handle_frames(pentry)
        if psrc['first'] + (prev_row['outputEnd'] - prev_row['outputStart']) != prev_head + store.played_frames(pentry):
            return None
        return centry if store.has_overlap_video(folder, centry) else None

    preset = 'veryfast' if quality == 'draft' else 'medium'
    blend_seams = (quality != 'draft')
    target_codec = codec if spec.get('is_default_mp4', True) else spec.get('video_codec', codec)
    target_audio_fmt = spec.get('audio_format', 'aac')
    black_rgb = np.zeros((height, width, 3), dtype=np.float32)
    rendered_frames = 0
    encoded_frames = 0
    out_rate_float = float(out_rate)
    subtitles_out = []
    replaced_path = False
    build_completed = False
    try:
        with av.open(temporary, mode='w') as container:
            video = media._add_video_stream(container, out_rate, width, height, effective_crf, target_space, target_codec,
                                            preset=preset, threads=media._export_encoder_threads(),
                                            video_bitrate=spec.get('video_bitrate'))
            audio = (media._add_audio_stream(container, *sound, audio_format=target_audio_fmt,
                                             audio_bitrate=spec.get('audio_bitrate'))
                     if sound is not None else None)

            def _emit_rgb(rgb_arr):
                nonlocal rendered_frames, encoded_frames
                frame_idx = rendered_frames
                rendered_frames += 1
                if video_trim_range is not None and not (video_trim_range[0] <= frame_idx < video_trim_range[1]):
                    return
                if caption_renderer is not None:
                    rgb_arr = caption_renderer.apply(rgb_arr, encoded_frames / out_rate_float, target_space=target_space)
                container.mux(video.encode(media._rgb_to_frame(rgb_arr, video, target_space, hdr)))
                encoded_frames += 1
            decay_box_id = None
            incoming_gain, decay_pos = 1.0, 0
            pending_cut = None  # (cut_tr, left, right, a_tail, a_post_handles, a_edge)
            for row_idx, (row, out_count) in enumerate(zip(video_rows, row_out_counts)):
                if check_cancel is not None:
                    check_cancel()
                row_grader = row_graders[row_idx] if row_graders is not None else None
                curr_id = row['sources'][0]['id'] if (not row['bridgeId'] and len(row['sources']) == 1 and row['sources'][0]['weight'] == 1) else None
                if curr_id != decay_box_id:
                    incoming_gain, decay_pos, decay_box_id = 1.0, 0, None
                active_cut = pending_cut
                pending_cut = None
                next_row = video_rows[row_idx + 1] if row_idx + 1 < len(video_rows) else None
                next_cut = row_next_cut[row_idx]
                next_cut_tr = next_cut[0] if next_cut is not None else None
                next_cut_span = (next_cut[1], next_cut[2]) if next_cut is not None else (0, 0)
                has_next_cut = next_cut is not None
                next_overlap = _continuing_pair(row, next_row) if (blend_seams and next_row is not None and not has_next_cut) else None
                if has_next_cut:
                    tail_keep = next_cut_span[0]
                elif next_overlap is not None:
                    tail_keep = min(out_count, 3 * k_mult + max(0, k_mult - 1))
                else:
                    tail_keep = 0
                tail_start = out_count - tail_keep
                tail_buf = []
                last_rgb = None
                slate_rgb = None
                if row.get('missing'):
                    slate = Image.new('RGB', (width, height), '#252933')
                    ImageDraw.Draw(slate).text((12, 12), f'Missing clip {row["missing"]}', fill='white')
                    slate_rgb = np.asarray(slate, dtype=np.float32) / 255.0
                    if target_space != 'sRGB':
                        slate_rgb = color.convert(torch.from_numpy(slate_rgb), 'sRGB', target_space).clamp(0.0, 1.0).numpy()
                b_pre_handles = (
                    [next(streams[curr_id]) for _ in range(active_cut[1])]
                    if (active_cut is not None and active_cut[1] > 0 and curr_id is not None)
                    else []
                )
                if b_pre_handles and row_grader is not None and (not row_grader.is_identity or row_grader.has_user_grade):
                    b_pre_handles = [
                        row_grader.grade_in_space(h_rgb, target_space, color, frame_idx=0, total_frames=out_count)
                        for h_rgb in b_pre_handles
                    ]
                for pos in range(out_count):
                    if check_cancel is not None and (pos % media._CANCEL_CHECK_INTERVAL == 0):
                        check_cancel()
                    if slate_rgb is not None:
                        rgb = slate_rgb
                    elif row['sources']:
                        if len(row['sources']) == 1 and row['sources'][0]['weight'] == 1:
                            rgb = next(streams[row['sources'][0]['id']])
                        else:
                            blended_parts = []
                            for s in row['sources']:
                                s_rgb = next(streams[s['id']])
                                s_grader = source_graders.get(s['id'])
                                if s_grader is not None and s_grader.has_user_grade:
                                    s_rgb = s_grader.grade_in_space(s_rgb, target_space, color, frame_idx=pos, total_frames=out_count)
                                blended_parts.append(s_rgb * np.float32(s['weight']))
                            rgb = sum(blended_parts)
                        if row_grader is not None and (not row_grader.is_identity or row_grader.has_user_grade or (row_grader.boundary_ramp_frames > 0 and pos < row_grader.boundary_ramp_frames)):
                            rgb = row_grader.grade_in_space(rgb, target_space, color, frame_idx=pos, total_frames=out_count)
                        if incoming_gain != 1.0 and decay_pos < decay_len:
                            w_decay = 0.5 * (1.0 + math.cos(math.pi * (decay_pos + 1) / (decay_len + 1)))
                            frame_gain = 1.0 + (incoming_gain - 1.0) * w_decay
                            rgb = media._apply_exposure_gain(rgb, frame_gain, target_space, color)
                            decay_pos += 1
                            if decay_pos >= decay_len:
                                incoming_gain, decay_box_id = 1.0, None
                        rgb = np.clip(rgb, 0.0, 1.0)
                    else:
                        rgb = black_rgb
                    if active_cut is not None:
                        cut_tr, cut_left, cut_right, a_tail, a_post_handles, a_edge = active_cut
                        total_tr = cut_left + cut_right
                        tr_type = cut_tr['type']
                        tr_dir = cut_tr.get('direction', 'left')
                        if pos == 0 and a_tail:
                            b_edge = rgb
                            for k, a_rgb in enumerate(a_tail):
                                if check_cancel is not None and (k % media._CANCEL_CHECK_INTERVAL == 0):
                                    check_cancel()
                                prog = (k + 0.5) / total_tr
                                b_ref = b_pre_handles[k] if k < len(b_pre_handles) else b_edge
                                blended = cut_transitions.blend_frame(
                                    a_rgb, b_ref, tr_type, prog, tr_dir, space=target_space
                                )
                                _emit_rgb(blended)
                            active_cut = (cut_tr, cut_left, cut_right, [], a_post_handles, a_edge)
                        if pos < cut_right:
                            a_ref = a_post_handles[pos] if pos < len(a_post_handles) else a_edge
                            if a_ref is not None:
                                prog = (cut_left + pos + 0.5) / total_tr
                                rgb = cut_transitions.blend_frame(
                                    a_ref, rgb, tr_type, prog, tr_dir, space=target_space
                                )
                        if pos + 1 >= cut_right:
                            active_cut = None
                    if tail_keep > 0 and pos >= tail_start:
                        tail_buf.append(rgb.copy())
                    else:
                        _emit_rgb(rgb)
                    if has_next_cut and pos == out_count - 1:
                        last_rgb = rgb.copy()
                if active_cut is not None and active_cut[3]:
                    for a_idx, a_rgb in enumerate(active_cut[3]):
                        if check_cancel is not None and (a_idx % media._CANCEL_CHECK_INTERVAL == 0):
                            check_cancel()
                        _emit_rgb(a_rgb)
                if has_next_cut:
                    a_post_handles = (
                        [next(streams[curr_id]) for _ in range(next_cut_span[1])]
                        if (next_cut_span[1] > 0 and curr_id is not None)
                        else []
                    )
                    if a_post_handles and row_grader is not None and (not row_grader.is_identity or row_grader.has_user_grade):
                        a_post_handles = [
                            row_grader.grade_in_space(
                                h_rgb, target_space, color, frame_idx=max(0, out_count - 1), total_frames=out_count
                            )
                            for h_rgb in a_post_handles
                        ]
                    a_edge = tail_buf[-1] if tail_buf else last_rgb
                    pending_cut = (next_cut_tr, next_cut_span[0], next_cut_span[1], tail_buf, a_post_handles, a_edge)
                elif next_overlap is not None and tail_buf:
                    overlap_rgb = media._decode_overlap(store.overlap_video_path(folder, next_overlap),
                                                        target_space, width, height, out_rate, color)
                    next_grader = (row_graders[row_idx + 1]
                                   if (row_graders is not None and row_idx + 1 < len(row_graders)) else None)
                    next_out_count = row_out_counts[row_idx + 1] if row_idx + 1 < len(row_out_counts) else 1
                    overlap_rgb = media._grade_overlap_frames(
                        overlap_rgb, next_grader, target_space, color, total_frames=next_out_count
                    )
                    blended, gain_delta, applied = media._blend_continuation_seam(
                        tail_buf, overlap_rgb, k_mult, hdr, space=target_space, color_mod=color
                    )
                    for b_idx, rgb in enumerate(blended):
                        if check_cancel is not None and (b_idx % media._CANCEL_CHECK_INTERVAL == 0):
                            check_cancel()
                        _emit_rgb(rgb)
                    if applied:
                        incoming_gain, decay_pos = gain_delta, 0
                        decay_box_id = next_row['sources'][0]['id']
            if pending_cut is not None and pending_cut[3]:
                for a_rgb in pending_cut[3]:
                    _emit_rgb(a_rgb)
            if check_cancel is not None:
                check_cancel()
            container.mux(video.encode(None))
            if audio is not None:
                if check_cancel is not None:
                    check_cancel()
                media._mux_audio(container,audio,*sound,audio_format=target_audio_fmt)
        if check_cancel is not None:
            check_cancel()
        if spec.get('export_subtitles'):
            subtitles_out = _subtitles.export_delivery_subtitles(
                folder,
                f'{name}_tracks_{key[:8]}',
                parsed,
                spec,
                active_bridges=active_inserting,
            )
        if check_cancel is not None:
            check_cancel()
        os.replace(temporary,path)
        replaced_path = True
        build_completed = True
    finally:
        for stream in streams.values(): stream.close()
        if os.path.exists(temporary):
            try:
                os.remove(temporary)
            except OSError:
                pass
        if not build_completed:
            _cleanup_unrecorded_outputs(
                folder,
                name,
                video_file=filename if replaced_path else None,
                stems=stems,
                subtitles=subtitles_out,
            )
    try:
        from . import export_seams
        seam_boundaries = export_seams.boundaries_from_track_rows(
            rows,
            unpadded_row_out_counts,
            parsed,
            out_fps=out_fps,
            tr_by_box=tr_by_box,
        )
        if seam_boundaries:
            if check_cancel is not None:
                check_cancel()
            entries_by_box = {box.id: entries[box.id] for box in parsed.boxes if box.id in entries}
            export_seams.verify_and_save(
                folder,
                path,
                seam_boundaries,
                export_kind=_record_key(mode, quality),
                entries_by_box=entries_by_box,
                out_fps=out_fps,
            )
    except BaseException:
        _cleanup_unrecorded_outputs(
            folder,
            name,
            video_file=filename,
            stems=stems,
            subtitles=subtitles_out,
        )
        raise
    frames = rows[-1]['outputEnd']
    in_frame = spec.get('in_frame')
    out_frame = spec.get('out_frame')
    clock_spans = tracks.output_spans(tracks.document(parsed), active_bridges=active_inserting)
    if in_frame is not None and out_frame is not None:
        clock = [
            [
                max(in_frame, s['outputStart']) - in_frame,
                min(out_frame, s['outputEnd']) - max(in_frame, s['outputStart']),
                s['start'] + (0 if s['bridgeId'] else max(in_frame, s['outputStart']) - s['outputStart']),
                0 if s['bridgeId'] else 1,
            ]
            for s in clock_spans
            if s['outputEnd'] > in_frame and s['outputStart'] < out_frame
        ]
    else:
        clock = [[s['outputStart'], min(s['outputEnd'],frames)-s['outputStart'],s['start'],0 if s['bridgeId'] else 1]
                 for s in clock_spans if s['outputStart']<frames]
    record = dict(file=filename,sources=key,frames=frames,output_frames=encoded_frames,
                  fps=round(out_fps, 3) if abs(out_fps - FPS) >= 1e-3 else FPS,
                  clock=clock,mode=mode,note=note)
    if sequence_mastering.is_active(opts):
        record['mastering'] = opts
    if not spec.get('is_default_mp4'):
        record['delivery'] = {k: v for k, v in spec.items() if k != 'is_default_mp4'}
    if loudness_report:
        record['loudness'] = dict(loudness_report)
    if stems:
        record['stems'] = [{k: v for k, v in s.items() if k != 'path'} for s in stems]
    if subtitles_out:
        record['subtitles'] = [{k: v for k, v in s.items() if k != 'path'} for s in subtitles_out]
    return record, note


def _record_key(mode, quality):
    return 'track_draft' if mode == 'full' and quality == 'draft' else f'track_{mode}'


def state(folder, mode, quality='master'):
    """{"building": bool, "key": str or None, "error": str or None} for `folder`'s track output."""
    with _LOCK:
        job = _JOBS.get((os.path.normcase(folder), mode, quality)) or {}
        thread = job.get('thread')
        return {'building': bool(thread and thread.is_alive()), 'key': job.get('key'), 'error': job.get('error')}


def delivery_state(folder):
    """{"building": bool, "error": str or None} for any track delivery job in `folder`."""
    norm = os.path.normcase(folder)
    with _LOCK:
        error = None
        for (job_folder, _mode, quality), job in _JOBS.items():
            if job_folder != norm or not isinstance(quality, str) or not quality.startswith('delivery:'):
                continue
            thread = job.get('thread')
            if thread and thread.is_alive():
                return {'building': True, 'error': None}
            if job.get('error'):
                error = job['error']
        return {'building': False, 'error': error}


def clear_errors(folder):
    """Clear cached non-running track output error entries for `folder` so retries run a fresh encode."""
    if not isinstance(folder, str) or not folder.strip():
        return 0
    norm = os.path.normcase(os.path.normpath(folder))
    try:
        real = os.path.normcase(os.path.realpath(folder))
    except OSError:
        real = norm
    cleared = 0
    with _LOCK:
        to_delete = []
        for key, job in _JOBS.items():
            if not isinstance(job, dict):
                continue
            thread = job.get('thread')
            if thread is not None and thread.is_alive():
                continue
            if not job.get('error'):
                continue
            job_folder = key[0] if isinstance(key, tuple) and key else key
            if not isinstance(job_folder, str):
                continue
            if os.path.normcase(os.path.normpath(job_folder)) == norm:
                to_delete.append(key)
            else:
                try:
                    if os.path.normcase(os.path.realpath(job_folder)) == real:
                        to_delete.append(key)
                except OSError:
                    pass
        for key in to_delete:
            _JOBS.pop(key, None)
            cleared += 1
    return cleared


def _queue_pinned_files(sequence):
    if not isinstance(sequence, str) or not sequence.strip():
        return set()
    try:
        from . import delivery_queue
        return delivery_queue.pinned_output_files(sequence)
    except Exception:
        return set()


def _is_request_cancelled(exc):
    try:
        from .takes import RequestCancelled
        if isinstance(exc, RequestCancelled):
            return True
    except Exception:
        pass
    return type(exc).__name__ == 'RequestCancelled'


def ensure(folder, name, parsed, manifest, crf, mode='full', make=True, quality='master', *, active_bridges=None,
           mastering=None, delivery=None, check_cancel=None):
    """Nonblocking status/save integration, with immutable content-addressed movie files."""
    if check_cancel is not None:
        check_cancel()
    spec = delivery or media.resolve_delivery_spec(None, default_crf=crf, check_available=False)
    effective_crf = spec['crf'] if spec.get('crf') is not None else crf
    try:
        key = fingerprint(folder, parsed, manifest, mode, effective_crf, quality=quality,
                          active_bridges=active_bridges, delivery=spec)
    except ValueError as error:
        return None, False, str(error)
    record_key = _record_key(mode, quality) if spec.get('is_default_mp4', True) else 'track_delivery'
    saved = manifest.get(record_key)
    if (saved and saved.get('sources') == key and os.path.isfile(os.path.join(folder, saved['file']))
            and sequence_mastering.options_match(saved.get('mastering'), mastering)):
        return saved, False, saved.get('note', '')
    opts = sequence_mastering.normalize_options(mastering)
    build_key = sequence_mastering.cache_tag(key, opts, timeline=parsed)
    job_key = (os.path.normcase(folder), mode, quality if spec.get('is_default_mp4', True) else f'delivery:{key[:12]}')
    with _LOCK:
        job = _JOBS.get(job_key) or {}
        if job.get('thread') and job['thread'].is_alive(): return None, True, ''
        if job.get('key') == build_key and job.get('error'): return None, False, job['error']
        if not make: return None, False, ''
        snapshot = copy.deepcopy(manifest)

        def run():
            error = ''
            cancelled_exc = False
            record = None
            committed = False
            try:
                record, error = build(folder, name, parsed, snapshot, effective_crf, mode, quality=quality,
                                      active_bridges=active_bridges, mastering=opts, delivery=spec,
                                      check_cancel=check_cancel)
                if check_cancel is not None:
                    check_cancel()
                if record:
                    from .nodes import sequence_lock
                    pinned = _queue_pinned_files(name)
                    discard_file = None
                    discard_stems = []
                    discard_subtitles = []
                    aborted_after_build = False
                    if check_cancel is not None:
                        try:
                            check_cancel()
                        except Exception as cancel_failure:
                            if _is_request_cancelled(cancel_failure):
                                aborted_after_build = True
                            else:
                                raise
                    with sequence_lock(folder):
                        latest = store.load_manifest(folder)
                        if not aborted_after_build and check_cancel is not None:
                            try:
                                check_cancel()
                            except Exception as cancel_failure:
                                if _is_request_cancelled(cancel_failure):
                                    aborted_after_build = True
                                else:
                                    raise
                        if not aborted_after_build and fingerprint(folder, parsed, latest, mode, effective_crf, quality=quality,
                                       active_bridges=active_bridges, delivery=spec) == key:
                            master_current = False
                            if record_key == 'track_draft':
                                m_rec = latest.get('track_full')
                                m_key = fingerprint(folder, parsed, latest, mode, crf, quality='master',
                                                    active_bridges=active_bridges)
                                master_current = bool(
                                    m_rec and m_rec.get('sources') == m_key
                                    and sequence_mastering.options_match(m_rec.get('mastering'), opts)
                                    and os.path.isfile(os.path.join(folder, m_rec.get('file', '')))
                                )
                            if master_current:
                                kept_videos = _kept_video_files(latest) | pinned
                                if record.get('file') and record['file'] not in kept_videos:
                                    discard_file = os.path.join(folder, record['file'])
                                kept_stems = _kept_stem_files(latest) | pinned
                                kept_subtitles = _kept_subtitle_files(latest) | pinned
                                discard_stems = [
                                    os.path.join(folder, s['file'])
                                    for s in (record.get('stems') or ())
                                    if isinstance(s, dict) and s.get('file') and s['file'] not in kept_stems
                                ]
                                discard_subtitles = [
                                    os.path.join(folder, s['file'])
                                    for s in (record.get('subtitles') or ())
                                    if isinstance(s, dict) and s.get('file') and s['file'] not in kept_subtitles
                                ]
                                committed = True
                            else:
                                latest[record_key] = record
                                if record_key == 'track_full':
                                    latest.pop('track_draft', None)
                                elif record_key == 'track_draft' and isinstance(latest.get('track_full'), dict):
                                    if not sequence_mastering.options_match(latest['track_full'].get('mastering'), opts):
                                        latest.pop('track_full', None)
                                store.write_manifest(folder, latest)
                                committed = True
                                discard_superseded(folder, latest, pinned_files=pinned)
                        else:
                            kept_videos = _kept_video_files(latest) | pinned
                            if record.get('file') and record['file'] not in kept_videos:
                                discard_file = os.path.join(folder, record['file'])
                            kept_stems = _kept_stem_files(latest) | pinned
                            kept_subtitles = _kept_subtitle_files(latest) | pinned
                            discard_stems = [
                                os.path.join(folder, s['file'])
                                for s in (record.get('stems') or ())
                                if isinstance(s, dict) and s.get('file') and s['file'] not in kept_stems
                            ]
                            discard_subtitles = [
                                os.path.join(folder, s['file'])
                                for s in (record.get('subtitles') or ())
                                if isinstance(s, dict) and s.get('file') and s['file'] not in kept_subtitles
                            ]
                            committed = True
                    if discard_file:
                        try:
                            os.remove(discard_file)
                        except OSError:
                            pass
                    for stem_path in (*discard_stems, *discard_subtitles):
                        try:
                            os.remove(stem_path)
                        except OSError:
                            pass
                    if aborted_after_build:
                        cancelled_exc = True
                        error = ''
            except Exception as failure:
                if record and not committed:
                    _cleanup_unrecorded_outputs(
                        folder,
                        name,
                        video_file=record.get('file'),
                        stems=record.get('stems'),
                        subtitles=record.get('subtitles'),
                    )
                if _is_request_cancelled(failure):
                    cancelled_exc = True
                else:
                    error = f'Track output could not be built: {failure}'
            with _LOCK:
                if cancelled_exc:
                    if (_JOBS.get(job_key) or {}).get('thread') is thread:
                        _JOBS.pop(job_key, None)
                else:
                    _JOBS[job_key] = dict(key=build_key, error=error)
            from .nodes import _notify
            _notify(name)

        thread = threading.Thread(target=run, name=f'h3c-tracks-output-{quality}', daemon=True)
        _JOBS[job_key] = dict(key=build_key, thread=thread)
        thread.start()
        return None, True, ''


def _kept_video_files(manifest):
    return {
        record['file'] for key, record in (manifest or {}).items()
        if key.startswith('track_') and isinstance(record, dict) and record.get('file')
    }


def _kept_stem_files(manifest):
    kept = set()
    for record in (manifest or {}).values():
        if isinstance(record, dict):
            for item in record.get('stems') or ():
                if isinstance(item, dict) and item.get('file'):
                    kept.add(item['file'])
    return kept


def _kept_subtitle_files(manifest):
    kept = set()
    for record in (manifest or {}).values():
        if isinstance(record, dict):
            for item in record.get('subtitles') or ():
                if isinstance(item, dict) and item.get('file'):
                    kept.add(item['file'])
    return kept


def _cleanup_unrecorded_outputs(folder, name, *, video_file=None, stems=(), subtitles=(), pinned=None):
    if not video_file and not stems and not subtitles:
        return
    if pinned is None:
        pinned = _queue_pinned_files(name)
    try:
        from .nodes import sequence_lock
        with sequence_lock(folder):
            latest = store.load_manifest(folder)
            kept_videos = _kept_video_files(latest) | pinned
            kept_stems = _kept_stem_files(latest) | pinned
            kept_subtitles = _kept_subtitle_files(latest) | pinned
    except Exception:
        kept_videos = set(pinned)
        kept_stems = set(pinned)
        kept_subtitles = set(pinned)
    discard_paths = []
    if video_file and video_file not in kept_videos:
        discard_paths.append(os.path.join(folder, video_file))
    for item in stems or ():
        if isinstance(item, dict) and item.get('file') and item['file'] not in kept_stems:
            discard_paths.append(os.path.join(folder, item['file']))
    for item in subtitles or ():
        if isinstance(item, dict) and item.get('file') and item['file'] not in kept_subtitles:
            discard_paths.append(os.path.join(folder, item['file']))
    for discard_path in discard_paths:
        try:
            os.remove(discard_path)
        except OSError:
            pass


def discard_superseded(folder, manifest, *, pinned_files=None):
    """Outputs are named by content, so every edit writes a new file; only the recorded ones are kept. A file a
    player still holds (Windows) stays until a later edit."""
    kept = _kept_video_files(manifest)
    kept.update(_kept_stem_files(manifest))
    kept.update(_kept_subtitle_files(manifest))
    if pinned_files is None:
        pinned_files = _queue_pinned_files(os.path.basename(os.path.normpath(folder)))
    if pinned_files:
        kept.update(pinned_files)
    try:
        entries = os.listdir(folder)
    except OSError:
        return
    for file in entries:
        is_video = file.startswith('tracks@') and file.endswith(('.mp4', '.mov', '.mkv'))
        is_stem = file.endswith(('.wav', '.flac')) and bool(_TRACK_STEM_RE.search(file))
        is_subtitle = bool(_TRACK_SUBTITLE_RE.search(file))
        if (is_video or is_stem or is_subtitle) and file not in kept:
            try:
                os.remove(os.path.join(folder, file))
            except OSError:
                pass


def restacker(parsed):
    # Existing save hooks pass this view into rebuild_full_video, which delegates to ensure.
    return lambda folder,manifest,crf,make=True: {**manifest,'_track_timeline':parsed}
