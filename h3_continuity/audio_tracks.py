"""Local Timeline audio files, sample-accurate reference windows, and the soundtrack the full video plays instead of
H3's audio."""

import hashlib
import math
import os

import av
import folder_paths
import torch
import torch.nn.functional as F
from comfy_extras.nodes_audio import load as load_audio
from comfy_api.latest import io, ui

from . import timeline as rules
from . import reference_replacements
from . import audio_windows
from . import delivery
from .timing import FPS, sample_at_frame

MIX_KEYS = ("gain_db", "fade_in_sec", "fade_out_sec", "muted", "solo", "volume_keyframes")
SOUNDTRACK_KEYS = ("slot", "file", "start", "source_start", "duration", *MIX_KEYS)


def _mix_fields(clip):
    """Extract only non-default per-clip mixing fields so unmodified timelines keep identical dicts."""
    out = {}
    gain_db = clip.get("gain_db", 0.0)
    if isinstance(gain_db, (int, float)) and type(gain_db) is not bool and float(gain_db) != 0.0:
        out["gain_db"] = float(gain_db)
    fade_in = clip.get("fade_in_sec", 0.0)
    if isinstance(fade_in, (int, float)) and type(fade_in) is not bool and float(fade_in) > 0.0:
        out["fade_in_sec"] = float(fade_in)
    fade_out = clip.get("fade_out_sec", 0.0)
    if isinstance(fade_out, (int, float)) and type(fade_out) is not bool and float(fade_out) > 0.0:
        out["fade_out_sec"] = float(fade_out)
    kfs = clip.get("volume_keyframes")
    if isinstance(kfs, list) and len(kfs) > 0:
        cleaned = []
        for kf in kfs:
            if not isinstance(kf, dict):
                continue
            t_val = kf.get("t_sec")
            g_val = kf.get("gain_db")
            if (
                isinstance(t_val, (int, float))
                and type(t_val) is not bool
                and isinstance(g_val, (int, float))
                and type(g_val) is not bool
                and math.isfinite(float(t_val))
                and math.isfinite(float(g_val))
            ):
                cleaned.append({"t_sec": float(t_val), "gain_db": float(g_val)})
        if cleaned:
            out["volume_keyframes"] = cleaned
    if clip.get("muted") is True:
        out["muted"] = True
    if clip.get("solo") is True:
        out["solo"] = True
    return out


def _heard(clip, windows):
    """What a soundtrack clip carries of how its boxes hear it: their `windows` and sample clock when it has a window
    per box, and that it plays through bridges."""
    found = audio_windows.clock(clip, windows)
    return {**({'windows': windows, 'sample_clock': found} if found else {}),
            **({'box_locked': True} if 'box_windows' in clip else {}),
            **({'through_bridges': True} if clip.get('through_bridges') is True else {})}


def file_path(file):
    rules.audio_file(file)
    root = folder_paths.get_directory_by_type(file["type"])
    path = os.path.realpath(os.path.join(root, file.get("subfolder", ""), file["filename"]))
    if not folder_paths.is_within_directory(os.path.realpath(root), path):
        raise ValueError("H3 Timeline: audio must stay inside its ComfyUI folder")
    if not os.path.isfile(path):
        raise ValueError(f"H3 Timeline: audio file is missing: {file['filename']}")
    return path


def missing_slots(timeline):
    """Slots of uploaded audio_clips whose files are missing on disk (non-throwing)."""
    missing = []
    replacements = getattr(timeline, "reference_replacements", None) or {}
    disabled_refs = set(getattr(timeline, "disabled_refs", None) or ())
    for clip in getattr(timeline, "audio_clips", None) or ():
        if not isinstance(clip, dict) or not clip.get("file"):
            continue
        slot = clip.get("slot")
        if not slot or slot in replacements or slot in disabled_refs:
            continue
        try:
            file_path(clip["file"])
        except (ValueError, OSError):
            missing.append(slot)
    return missing


def read(file):
    try:
        waveform, sample_rate = load_audio(file_path(file))
    except (av.error.FFmpegError, ValueError, OSError) as error:
        raise ValueError(f"H3 Timeline: could not read audio: {error}") from None
    return {"waveform": waveform.unsqueeze(0), "sample_rate": sample_rate}


def metadata(file):
    audio = read(file)
    wave = audio["waveform"]
    envelope = wave.abs().amax(dim=1)
    peaks = F.adaptive_max_pool1d(envelope, min(256, wave.shape[-1]))[0].tolist()
    return {"duration": wave.shape[-1] / audio["sample_rate"], "sample_rate": audio["sample_rate"], "peaks": peaks}


def load_sources(timeline, audios):
    sources = dict(audios)
    for clip in timeline.audio_clips:
        slot = clip["slot"]
        if slot in timeline.reference_replacements:
            continue
        if slot in timeline.disabled_refs:
            continue
        if "file" in clip:
            if slot in sources:
                raise ValueError(f"H3 Timeline: {slot} has both an uploaded clip and a connected audio input")
            sources[slot] = read(clip["file"])
        elif slot not in sources:
            raise ValueError(f"H3 Timeline: connect {slot} again or remove its audio clip")
    return sources


def for_box(timeline, index, context, sources):
    if not timeline.audio_clips:
        return dict(sources)
    timed = {clip["slot"] for clip in timeline.audio_clips}
    result = {slot: audio for slot, audio in sources.items() if slot not in timed}
    frames, carried = rules.box_length(timeline, index, context)
    start = rules.base_start(timeline, index) - carried / FPS
    end = start + (frames + carried) / FPS
    for clip in rules.active_audio_clips(timeline, index, context):
        if any(ref['slot'] == clip['slot'] and ref.get('strength', 1) > 0 for ref in timeline.refmods):
            continue
        source = sources[clip["slot"]]
        rate, wave = source["sample_rate"], source["waveform"]
        # Absolute endpoints keep adjacent boxes on the same sample clock, including non-24-divisible rates.
        first, last = round(start * rate), round(end * rate)
        windows = audio_windows.resolve(clip, rules.base_audio_box_spans(timeline))
        chunk = samples(source, windows, first, last, audio_windows.clock(clip, windows))
        result[clip["slot"]] = {"waveform": chunk, "sample_rate": rate}
    return result


def slice_window(timeline, slot, start_sec, end_sec, sources):
    """Slice `slot` from `sources` over window `[start_sec, end_sec)`.

    Timed `timeline.audio_clips` are sampled on the timeline clock via `samples` (matching `for_box`).
    Raw wired inputs (`audio1`..`audio3` without a timed audio clip) are sliced directly in clip-local
    waveform seconds `[start_sec, end_sec)` with zero-padding for out-of-range samples.
    """
    source = sources.get(slot)
    if source is None:
        return None
    rate = int(source["sample_rate"])
    first, last = round(start_sec * rate), round(end_sec * rate)
    if last < first:
        last = first
    clip = next((item for item in timeline.audio_clips if item["slot"] == slot), None)
    if clip is not None:
        windows = audio_windows.resolve(clip, rules.base_audio_box_spans(timeline))
        chunk = samples(source, windows, first, last, audio_windows.clock(clip, windows))
        return {"waveform": chunk, "sample_rate": rate}
    wave = source["waveform"]
    if wave.ndim == 2:
        wave = wave.unsqueeze(0)
    elif wave.ndim == 1:
        wave = wave.unsqueeze(0).unsqueeze(0)
    chunk = wave.new_zeros((*wave.shape[:-1], last - first))
    lo = max(0, first)
    hi = min(wave.shape[-1], last)
    if hi > lo:
        chunk[..., lo - first : hi - first] = wave[..., lo:hi]
    return {"waveform": chunk, "sample_rate": rate}


def samples(source, windows, first, last, placement=None):
    """Sample mapped windows on one absolute clock, retaining the captured source rounding phase."""
    rate, wave = source['sample_rate'], source['waveform']
    chunk = wave.new_zeros((*wave.shape[:-1], last-first))
    for window in windows:
        raw_speed = window.get('speed', 1.0)
        win_speed = (
            max(0.25, min(4.0, float(raw_speed)))
            if isinstance(raw_speed, (int, float))
            and not isinstance(raw_speed, bool)
            and math.isfinite(raw_speed)
            and float(raw_speed) > 0.0
            else 1.0
        )
        is_rev = bool(window.get('reverse'))
        win_start = round(window['start']*rate)
        win_end = round((window['start']+window['duration'])*rate)
        if is_rev or abs(win_speed - 1.0) > 1e-9:
            out_left = max(first, win_start)
            out_right = min(last, win_end)
            win_target_samples = win_end - win_start
            if out_right <= out_left or win_target_samples <= 0:
                continue
            src_dur = float(window.get('source_duration', window['duration'] * win_speed))
            if placement:
                original = placement['start'] + window['source_start'] - placement['source_start']
                base = round(placement['source_start']*rate) - round(placement['start']*rate)
                source_first = round(original*rate) + base
                source_last = round((original+src_dur)*rate) + base
            else:
                source_first = round(window['source_start']*rate)
                source_last = round((window['source_start']+src_dur)*rate)
            src_len = max(0, source_last - source_first)
            if src_len <= 0:
                continue
            src_slice = wave.new_zeros((*wave.shape[:-1], src_len))
            valid_lo = max(0, source_first)
            valid_hi = min(wave.shape[-1], source_last)
            if valid_hi > valid_lo:
                src_slice[..., valid_lo - source_first:valid_hi - source_first] = wave[..., valid_lo:valid_hi]
            from . import audio_retime
            retimed = audio_retime.retime_waveform(
                src_slice.reshape(-1, src_len),
                int(rate),
                speed=win_speed,
                reverse=is_rev,
                pitch_preserve=True,
                target_samples=win_target_samples,
            ).to(device=wave.device, dtype=wave.dtype).reshape(*wave.shape[:-1], -1)
            rel_start = out_left - win_start
            copy_len = min(out_right - out_left, max(0, retimed.shape[-1] - rel_start))
            if copy_len > 0:
                chunk[..., out_left - first:out_left - first + copy_len] = retimed[..., rel_start:rel_start + copy_len]
            continue
        if placement:
            original = placement['start'] + window['source_start'] - placement['source_start']
            base = round(placement['source_start']*rate) - round(placement['start']*rate)
            source_first = round(original*rate) + base
            source_last = round((original+window['duration'])*rate) + base
            # Round the clock displacement once, so adjacent owners share the same source/output clock.
            offset = base + round(round((original-window['start'])*rate,8))
        else:
            source_first = round(window['source_start']*rate)
            offset = source_first-round(window['start']*rate)
            source_last = round((window['start']+window['duration'])*rate)+offset
        # A quantized destination can be one sample longer: pad, never borrow the next owner's sample.
        left = max(first, win_start, source_first-offset, -offset)
        right = min(last, win_end, source_last-offset, wave.shape[-1]-offset)
        if right > left:
            chunk[...,left-first:right-first] = wave[...,left+offset:right+offset]
    return chunk


def fingerprint(timeline):
    files = [file_path(file) for clip in timeline.audio_clips if clip['slot'] not in timeline.disabled_refs
             if (file := reference_replacements.file_for(timeline, clip['slot']))]
    return [(path, os.stat(path).st_mtime_ns, os.stat(path).st_size) for path in files]


def marked(timeline, snapshots=None):
    """The clips the full video plays instead of H3's audio, as placed, in slot order."""
    clips = []
    for clip in sorted(timeline.audio_clips, key=lambda clip: rules.slot_number(clip['slot'])):
        if clip.get('in_full_video') is not True:
            continue
        file = reference_replacements.file_for(timeline, clip['slot'])
        if file is None:
            record = (snapshots or {}).get(clip['slot'], {})
            source = reference_replacements.origin(clip['slot'], reference_replacements.effective(timeline))
            if record.get('replacement') == source and not any(
                    ref['slot'] == clip['slot'] and ref.get('strength', 1) > 0 for ref in timeline.refmods):
                file = record['file']
        if file is None:
            raise ValueError(f"H3 Timeline: {clip['slot']}'s full-video soundtrack replacement needs an uploaded audio file")
        base_keys = ("slot", "start", "source_start", "duration")
        clips.append({**{key: clip[key] for key in base_keys}, 'file': file,
                      **_mix_fields(clip),
                      **_heard(clip, audio_windows.resolve(clip, rules.audio_box_spans(timeline)))})
    return clips


def snapshot_replacements(timeline, sources, name, records):
    """Save resolved wired soundtrack audio using native FLAC saving, once per waveform, for later export/status."""
    changed = False
    replacements = reference_replacements.effective(timeline)
    for clip in timeline.audio_clips:
        slot = clip['slot']
        if clip.get('in_full_video') is not True or reference_replacements.file_for(timeline, slot) is not None:
            continue
        source = reference_replacements.origin(slot, replacements)
        audio = sources.get(slot) or sources.get(source.get('source'))
        if audio is None:
            continue
        wave = audio['waveform'].detach().float().contiguous().cpu()
        digest = hashlib.sha256(str((audio['sample_rate'], tuple(wave.shape))).encode())
        digest.update(wave.numpy().tobytes())
        digest = digest.hexdigest()
        record = records.get(slot, {})
        if record.get('replacement') == source and record.get('digest') == digest:
            from . import studio_pictures
            found = studio_pictures.path(record['file'])
            if found and record.get('stamp') == [os.stat(found).st_mtime_ns, os.stat(found).st_size]:
                continue
        saved = ui.AudioSaveHelper.save_audio(audio, f'h3_sequences/{name}/reference_audio_{digest}',
                                              io.FolderType.output, None)[0]
        file = dict(saved)
        path = file_path(file)
        stat = os.stat(path)
        records[slot] = dict(replacement=source, digest=digest, file=file, stamp=[stat.st_mtime_ns, stat.st_size])
        changed = True
    return changed


def soundtrack_sources(clips):
    sources = []
    for clip in clips:
        path = file_path(clip["file"])
        stat = os.stat(path)
        sources.append([clip, path, stat.st_mtime_ns, stat.st_size])
    return sources


def _unsliced_clip_span(clip, resolved, windows, *, is_full_output=False):
    """Project `clip`'s unsliced timeline span `(clip_start_sec, clip_end_sec)` into the output range frame.

    `windows` are the output windows produced by `audio_windows.on_output`. When `is_full_output=True`,
    `windows` already span the entire unsliced output timeline (including any inserted bridges and box trims),
    so box-bound clips use their exact full-output span directly without trim-offset drift.
    """
    first_w = min(windows, key=lambda w: float(w["start"]))
    last_w = max(windows, key=lambda w: float(w["start"]) + float(w["duration"]))
    last_w_end = float(last_w["start"]) + float(last_w["duration"])
    first_raw_speed = first_w.get("speed", 1.0)
    first_speed = (
        float(first_raw_speed)
        if isinstance(first_raw_speed, (int, float))
        and not isinstance(first_raw_speed, bool)
        and math.isfinite(first_raw_speed)
        and float(first_raw_speed) > 0.0
        else 1.0
    )
    last_raw_speed = last_w.get("speed", 1.0)
    last_speed = (
        float(last_raw_speed)
        if isinstance(last_raw_speed, (int, float))
        and not isinstance(last_raw_speed, bool)
        and math.isfinite(last_raw_speed)
        and float(last_raw_speed) > 0.0
        else 1.0
    )
    first_src_dur = float(first_w.get("source_duration", float(first_w["duration"]) * first_speed))
    last_src_dur = float(last_w.get("source_duration", float(last_w["duration"]) * last_speed))
    box_resolved = [w for w in (resolved or ()) if w.get("box") is not None]
    if box_resolved:
        if is_full_output:
            return float(first_w["start"]), last_w_end
        by_box = {w["box"]: w for w in box_resolved}
        res_start = min(float(w["start"]) for w in box_resolved)
        r_first = by_box.get(first_w.get("box"))
        if r_first is not None:
            earlier_boxes = max(0.0, float(r_first["start"]) - res_start)
            if first_w.get("reverse"):
                r_first_end_off = float(r_first["offset"]) + float(r_first["duration"])
                w_first_end_off = float(first_w["offset"]) + first_src_dur
                head_in_box_src = r_first_end_off - w_first_end_off
            else:
                head_in_box_src = float(first_w["offset"]) - float(r_first["offset"])
            span_start = float(first_w["start"]) - earlier_boxes - (head_in_box_src / first_speed)
        else:
            res_src_start = min(float(w["source_start"]) for w in box_resolved)
            span_start = float(first_w["start"]) - ((float(first_w["source_start"]) - res_src_start) / first_speed)
        r_last = by_box.get(last_w.get("box"))
        if r_last is not None:
            if last_w.get("reverse"):
                tail_in_box_src = float(last_w["offset"]) - float(r_last["offset"])
            else:
                r_last_end_off = float(r_last["offset"]) + float(r_last["duration"])
                w_last_end_off = float(last_w["offset"]) + last_src_dur
                tail_in_box_src = r_last_end_off - w_last_end_off
            later_boxes = [w for w in box_resolved if float(w["start"]) > float(r_last["start"]) + 1e-9]
            if later_boxes:
                later_start = min(float(w["start"]) for w in later_boxes)
                later_end = max(float(w["start"]) + float(w["duration"]) for w in later_boxes)
                later_sec = max(0.0, later_end - later_start)
            else:
                later_sec = 0.0
            span_end = last_w_end + (tail_in_box_src / last_speed) + later_sec
        else:
            res_src_end = max(float(w["source_start"]) + float(w["duration"]) for w in box_resolved)
            span_end = last_w_end + ((res_src_end - (float(last_w["source_start"]) + last_src_dur)) / last_speed)
        return span_start, span_end

    clip_src_start = float(clip["source_start"])
    clip_src_end = clip_src_start + float(clip["duration"])
    elapsed_before = (float(first_w["source_start"]) - clip_src_start) / first_speed
    remaining_after = (clip_src_end - (float(last_w["source_start"]) + last_src_dur)) / last_speed
    span_start = float(first_w["start"]) - elapsed_before
    span_end = last_w_end + remaining_after
    return span_start, span_end


def clip_spans_on_output(clips, full_parts, *, output_offset_sec=0.0):
    """Compute `{slot: (span_start_sec, span_end_sec)}` for `clips` on the full output timeline,
    shifted by `-output_offset_sec` into a marked In/Out range's coordinate frame."""
    spans = {}
    offset = float(output_offset_sec or 0.0)
    for clip in clips:
        if not isinstance(clip, dict) or "slot" not in clip:
            continue
        resolved = clip.get('windows', audio_windows.resolve(clip, []))
        full_windows = audio_windows.on_output(clip, resolved, full_parts, movie_offset=0)
        if not full_windows:
            continue
        span_start, span_end = _unsliced_clip_span(clip, resolved, full_windows, is_full_output=True)
        spans[clip["slot"]] = (span_start - offset, span_end - offset)
    return spans


def _render_clip_windows(wave, rate, clip, windows, range_first, range_last, span_start, span_end, target):
    """Sample each output window and apply its clip mix envelope in clip-elapsed source time."""
    active = []
    for window in windows:
        win_start_sample = round(window['start'] * rate)
        win_end_sample = round((window['start'] + window['duration']) * rate)
        seg_first = max(range_first, win_start_sample)
        seg_last = min(range_last, win_end_sample)
        if seg_last > seg_first:
            active.append((window, seg_first, seg_last))
    if not active:
        return

    clip_src_start = float(clip.get('source_start', 0.0) or 0.0)
    raw_dur = clip.get('duration')
    clip_dur = float(raw_dur) if isinstance(raw_dur, (int, float)) and type(raw_dur) is not bool and float(raw_dur) > 0.0 else None
    gain_db = float(clip.get('gain_db', 0.0) or 0.0)
    fade_in_sec = float(clip.get('fade_in_sec', 0.0) or 0.0)
    fade_out_sec = float(clip.get('fade_out_sec', 0.0) or 0.0)
    volume_keyframes = clip.get('volume_keyframes')
    placement = clip.get('sample_clock')
    src = dict(waveform=wave, sample_rate=rate)

    def _render_window(window, seg_first, seg_last):
        win_chunk = samples(src, [window], seg_first, seg_last, placement)
        win_src_elapsed = float(window['source_start']) - clip_src_start
        raw_win_speed = window.get('speed', 1.0)
        win_speed = (
            float(raw_win_speed)
            if isinstance(raw_win_speed, (int, float))
            and not isinstance(raw_win_speed, bool)
            and math.isfinite(raw_win_speed)
            and float(raw_win_speed) > 0.0
            else 1.0
        )
        is_rev = bool(window.get('reverse'))
        if is_rev:
            source_offset_sec = win_src_elapsed + (float(window['start']) + float(window['duration']) - span_end) * win_speed
        else:
            source_offset_sec = win_src_elapsed - (float(window['start']) - span_start) * win_speed
        return delivery.apply_clip_mix_envelope(
            win_chunk,
            rate,
            window_start_sec=seg_first / float(rate),
            clip_start_sec=span_start,
            clip_end_sec=span_end,
            gain_db=gain_db,
            fade_in_sec=fade_in_sec,
            fade_out_sec=fade_out_sec,
            volume_keyframes=volume_keyframes,
            source_offset_sec=source_offset_sec,
            reverse=is_rev,
            keyframe_duration_sec=clip_dur,
            speed=win_speed,
        )

    if len(active) == 1:
        window, seg_first, seg_last = active[0]
        target[:, seg_first - range_first : seg_last - range_first] += _render_window(window, seg_first, seg_last)
        return

    buf_first = min(seg_first for _, seg_first, _ in active)
    buf_last = max(seg_last for _, _, seg_last in active)
    clip_buf = target.new_zeros((target.shape[0], buf_last - buf_first))
    for window, seg_first, seg_last in active:
        clip_buf[:, seg_first - buf_first : seg_last - buf_first] = _render_window(window, seg_first, seg_last)
    target[:, buf_first - range_first : buf_last - range_first] += clip_buf


def place(clips, sources, parts, *, loop_wrap=False, movie_offset=0, clip_spans=None):
    """The full video's audio: `clips` from their decoded `sources` by slot, on the full video's clock.

    `parts` holds {frames, coverage} for the full video's boxes and inserted bridges (no coverage) in order, as
    `audio_windows.on_output` reads them. A clip plays over the Timeline time it lies over, so an inserted bridge
    pushes it: it stops where the bridge plays and goes on after it from where it stopped; it is cut at the end. A
    bridge part's `own` (waveform [C, S], sample_rate), the audio of its frames, plays over it, and the step where it
    meets the clips is smoothed. A clip that plays through bridges plays on over the bridge instead, and the bridge's
    own audio stays out.
    Overlapping clips sum in floating-point headroom (deferred to downstream bus mastering / clip protection). When
    `loop_wrap=True`, cyclically crossfades the loop wrap boundary using any extra soundtrack samples past the trimmed
    final frame. Returns (waveform [C, S], sample_rate)."""
    rate = sources[clips[0]["slot"]]["sample_rate"]
    waves = {}
    for clip in clips:
        source = sources[clip["slot"]]
        wave = source["waveform"][0].float().cpu()
        if source["sample_rate"] != rate:
            import comfy.audio
            wave = comfy.audio.resample(wave, source["sample_rate"], rate)
        waves[clip["slot"]] = wave
    channels = 2 if any(wave.shape[0] >= 2 for wave in waves.values()) else 1
    total_frames = sum(part['frames'] for part in parts)
    total_samples = sample_at_frame(total_frames, rate)
    out = torch.zeros(channels, total_samples)
    played = []
    for clip in clips:
        if not delivery.is_audio_clip_audible(clip, clips):
            continue
        wave = waves[clip["slot"]]
        wave = wave[:channels] if wave.shape[0] >= channels else wave.repeat(channels, 1)
        resolved = clip.get('windows', audio_windows.resolve(clip, []))
        windows = audio_windows.on_output(clip, resolved, parts, movie_offset=movie_offset)
        if not windows:
            continue
        played += windows
        if clip_spans and clip["slot"] in clip_spans:
            span_start, span_end = clip_spans[clip["slot"]]
        else:
            span_start, span_end = _unsliced_clip_span(clip, resolved, windows)
        _render_clip_windows(wave, rate, clip, windows, 0, out.shape[-1], span_start, span_end, out)
    joins, position = [], 0
    for part in parts:
        begin, end = position / FPS, (position + part['frames']) / FPS
        first, last = sample_at_frame(position, rate), sample_at_frame(position + part['frames'], rate)
        position += part['frames']
        if part.get('own') is None or last <= first:
            continue
        # A clip playing through the bridge is its sound.
        if any(window['start'] < end - 1e-9 and window['start'] + window['duration'] > begin + 1e-9 for window in played):
            continue
        wave, own_rate = part['own']
        wave = wave.float().cpu()
        if own_rate != rate:
            import comfy.audio
            wave = comfy.audio.resample(wave, own_rate, rate)
        wave = (wave[:channels] if wave.shape[0] >= channels else wave.repeat(channels, 1))[:, :last - first]
        out[:, first:first + wave.shape[-1]] += wave
        joins += [(first, last), (last, total_samples)]
    if joins:
        from . import media
        for cut, end in joins:
            media._declick_cut(out, cut, end - cut, end, rate)
    if loop_wrap and parts and total_samples > 0:
        from . import media
        last_part = dict(parts[-1])
        last_part['frames'] = last_part['frames'] + 1
        if last_part.get('coverage'):
            cov = [dict(span) for span in last_part['coverage']]
            cov[-1]['frames'] = cov[-1]['frames'] + 1
            last_part['coverage'] = cov
        extended_parts = [*parts[:-1], last_part]
        tail_end = sample_at_frame(total_frames + 1, rate)
        tail_len = max(0, tail_end - total_samples)
        extra_tail = None
        if tail_len >= 2:
            tail = torch.zeros(channels, tail_len)
            has_tail_coverage = False
            boundary_sec = total_frames / FPS
            for clip in clips:
                if not delivery.is_audio_clip_audible(clip, clips):
                    continue
                wave = waves[clip["slot"]]
                wave = wave[:channels] if wave.shape[0] >= channels else wave.repeat(channels, 1)
                resolved = clip.get('windows', audio_windows.resolve(clip, []))
                ext_windows = audio_windows.on_output(clip, resolved, extended_parts, movie_offset=movie_offset)
                if any(w['start'] + w['duration'] > boundary_sec + 1e-9 for w in ext_windows):
                    has_tail_coverage = True
                    if clip_spans and clip["slot"] in clip_spans:
                        span_start, span_end = clip_spans[clip["slot"]]
                    else:
                        span_start, span_end = _unsliced_clip_span(clip, resolved, ext_windows)
                    _render_clip_windows(wave, rate, clip, ext_windows, total_samples, tail_end, span_start, span_end, tail)
            if has_tail_coverage:
                extra_tail = tail
        out = media.apply_loop_audio_crossfade(out, rate, extra_tail=extra_tail)
    return out, rate


def soundtrack_audio(clips, parts, *, loop_wrap=False, movie_offset=0, clip_spans=None):
    return place(
        clips,
        {clip["slot"]: read(clip["file"]) for clip in clips},
        parts,
        loop_wrap=loop_wrap,
        movie_offset=movie_offset,
        clip_spans=clip_spans,
    )


def soundtrack_slot_audios(clips, parts, *, loop_wrap=False, movie_offset=0, clip_protect=True, clip_spans=None):
    """Return `{slot: (waveform, sample_rate)}` for each active soundtrack clip on the output clock."""
    if not clips:
        return {}
    sources = {clip["slot"]: read(clip["file"]) for clip in clips}
    result = {}
    for clip in clips:
        slot = clip["slot"]
        # Strip bridge `own` audio when rendering isolated soundtrack slot stems.
        slot_parts = [{k: v for k, v in p.items() if k != "own"} for p in parts]
        slot_clip = clip if delivery.is_audio_clip_audible(clip, clips) else {**clip, "muted": True}
        wave, rate = place(
            [slot_clip],
            {slot: sources[slot]},
            slot_parts,
            loop_wrap=loop_wrap,
            movie_offset=movie_offset,
            clip_spans=clip_spans,
        )
        if clip_protect:
            wave = delivery._apply_clip_protection_tensor(wave)
        result[slot] = (wave, rate)
    return result


def named(clips):
    """'@audio1', '@audio1 and @audio2' or '@audio1, @audio2 and @audio3'."""
    slots = [f"@{clip['slot']}" for clip in clips]
    return slots[0] if len(slots) == 1 else ", ".join(slots[:-1]) + " and " + slots[-1]
