"""H3 Timeline submodule: slots."""

import re
from .. import prompt_spec, reference_assets_schema as reference_assets, scene_maps_schema as scene_maps, timed_text
from ..timing import FPS
from .constants import (
    _digest,
    slot_number,
)
from .schema import (
    Slots,
    _cache,
)
from .frame_grid import (
    active_audio_clips,
    base_start,
    box_length,
    continuation_chain,
    continuing_follower,
    is_fresh,
    is_loop_closing,
    played_frames,
    resolved_audio,
)
from .prompts import (
    effective_plates,
    frame_guides,
    join_prompts,
    mentions,
    without_disabled_refs,
)

def assemble_prompt(timeline, index, context=0):
    cache = _cache(timeline)
    key = ("assemble_prompt", index, context)
    cached = cache.get(key)
    if cached is not None:
        return cached
    inactive = [clip["slot"] for clip in timeline.audio_clips if clip not in active_audio_clips(timeline, index)]
    box = timeline.boxes[index]
    if box.prompt_spec is not None:
        carry_ms = 0 if (not context or is_fresh(timeline, index)) else round(context * 1000 / FPS)
        box_prompt = prompt_spec.compile_prompt_spec(box.prompt_spec, carry_ms=carry_ms)
    else:
        box_prompt = box.prompt
    prompt = join_prompts(*(without_disabled_refs(part.strip(), timeline.disabled_refs + inactive)
                            for part in (timeline.prompt, box_prompt)))
    prompt = join_prompts(prompt, reference_assets.native_prompt(timeline, index))
    result = scene_maps.insert(
        prompt,
        scene_maps.video_parts(timeline, index, box_slots_fn=box_slots, assemble_prompt_fn=assemble_prompt),
    )
    cache[key] = result
    return result


def box_slots(timeline, index, context=39):
    """Mode, references and the H3 tag of each slot for box `index` (the spec's box rules)."""
    cache = _cache(timeline)
    key = ("box_slots", index, context)
    cached = cache.get(key)
    if cached is not None:
        return cached
    box = timeline.boxes[index]
    fresh = is_fresh(timeline, index)
    after = continuing_follower(timeline, index)
    looping = is_loop_closing(timeline, index)
    first = box.first if fresh and box.first not in timeline.disabled_refs else ""
    last = "" if (after is not None or looping) else (box.last if box.last not in timeline.disabled_refs else "")
    keyframes = [name for name in (first, last) if name]
    found = mentions(assemble_prompt(timeline, index))
    images = [name for kind, name in found if kind == "image"]
    audios = [name for kind, name in found if kind == "audio"]
    video_audios = sorted([name for kind, name in found if kind == "video_audio"], key=slot_number)
    videos = sorted(set([name for kind, name in found if kind == "video"] +
                        [name.replace("video_audio", "video") for name in video_audios]), key=slot_number)
    audios = list(dict.fromkeys(audios + [clip["slot"] for clip in active_audio_clips(timeline, index, context)]))
    assigned = {ref["slot"]: ref for ref in timeline.refmods if ref.get("strength", 1) > 0}
    plates = effective_plates(timeline, index) if assigned else {}
    mods = [assigned[name] for name in sorted(images + audios, key=lambda name: (name.startswith("audio"), slot_number(name)))
            if name in assigned and name not in plates]
    mod_slots = {ref["slot"] for ref in mods}
    images = [name for name in images if name not in mod_slots]
    audios = [name for name in audios if name not in mod_slots]
    endpoint_first = endpoint_last = False
    guide_boxes = [box, timeline.boxes[after]] if after is not None else [box]
    if any(p.get("guide") for b in guide_boxes for p in b.previews):
        frames, carried = box_length(timeline, index, context)
        guides = frame_guides(timeline, index, context)
        endpoint_first = fresh and any(frame == 0 for frame, _ in guides)
        endpoint_last = any(frame == frames + carried - 1 for frame, _ in guides)
    if looping:
        endpoint_last = True
    effective_first = "" if endpoint_first else first
    effective_last = "" if endpoint_last else last
    # Raw audio rides along as the same audio reference block REF2VA builds; raw video has no FLF2VA form.
    if box.flf_refmods and (not fresh or first or endpoint_first) and not videos:
        if endpoint_first and played_frames(timeline, index) == 1 and last in images:
            effective_last = last  # A referenced named Last remains a text-image source; First owns frame 0.
        last_present = bool((last or endpoint_last) and (not fresh or played_frames(timeline, index) > 1
                            or (effective_last and effective_last in images)))
        first_present = int(bool(first or endpoint_first))
        endpoint_count = first_present + int(last_present)
        tags = {first: "<Picture 1>"} if first else {}
        if last and last_present:
            tags.setdefault(last, f"<Picture {first_present + 1}>")
        images = sorted([name for name in images if name not in keyframes], key=slot_number)
        counters = {"image": endpoint_count * 2, "video": 0, "audio": 0}
        for name in images:
            counters["image"] += 1
            tags[name] = f"<Picture {counters['image']}>"
        audios = sorted(audios, key=slot_number)
        for name in audios:
            counters["audio"] += 1
            tags[name] = f"<Audio {counters['audio']}>"
        labels = {"image": "Picture", "video": "Video", "audio": "Audio"}
        for ref in mods:
            counters[ref["kind"]] += 1
            tags[ref["slot"]] = f"<{labels[ref['kind']]} {counters[ref['kind']]}>"
        result = Slots("flf2va", sorted(images + [ref["slot"] for ref in mods if ref["kind"] != "audio"], key=slot_number),
                       audios + [ref["slot"] for ref in mods if ref["kind"] == "audio"],
                       effective_first, effective_last if last_present else "", tags, mods)
        cache[key] = result
        return result
    if not mods and not audios and not videos and set(images) <= set(keyframes):
        if endpoint_first and played_frames(timeline, index) == 1 and last in images:
            effective_last = last  # A named Last remains a text-image source; First owns the only physical frame.
        tags = {}
        for number, name in enumerate(keyframes, 2 if endpoint_first and not first else 1):
            tags.setdefault(name, f"<Picture {number}>")
        result = Slots("flf2va" if keyframes or endpoint_first or endpoint_last else "t2va", [], [],
                       effective_first, effective_last, tags)
        cache[key] = result
        return result
    images.sort(key=slot_number)
    audios.sort(key=slot_number)
    tags = {name: f"<Picture {number}>" for number, name in enumerate(images, 1)}
    tags.update({name: f"<Video {number}>" for number, name in enumerate(videos, 1)})
    tags.update({name: f"<Audio {number}>" for number, name in enumerate(video_audios + audios, 1)})
    counters = {"image": len(images), "audio": len(video_audios) + len(audios), "video": len(videos)}
    labels = {"image": "Picture", "audio": "Audio", "video": "Video"}
    for ref in mods:
        counters[ref["kind"]] += 1
        tags[ref["slot"]] = f"<{labels[ref['kind']]} {counters[ref['kind']]}>"
    result = Slots("ref2va", sorted(images + [ref["slot"] for ref in mods if ref["kind"] != "audio"], key=slot_number) + videos,
                   video_audios + sorted(audios + [ref["slot"] for ref in mods if ref["kind"] == "audio"], key=slot_number),
                   effective_first, effective_last, tags, mods)
    cache[key] = result
    return result


def text_window(timeline, index, context):
    cache = _cache(timeline)
    key = ("text_window", index, context)
    cached = cache.get(key)
    if cached is not None:
        return cached
    frames, carried = box_length(timeline, index, context)
    start = base_start(timeline, index)
    if timeline.text_lanes:
        windows = [timed_text.project(lane['attachment'], timeline.audio_clips, start, frames, carried,
                                      placements=resolved_audio(timeline)) for lane in timeline.text_lanes]
        merged = dict(windows[0], lanes=windows, cues=[], words=[], direction='\n'.join(w['direction'] for w in windows))
        for lane, window in zip(timeline.text_lanes, windows):
            for key_name in ('cues', 'words'):
                merged[key_name].extend(dict(cue, id=lane['track'] + ':' + cue['id']) for cue in window[key_name])
        cache[key] = merged
        return merged
    result = timed_text.project(timeline.timed_text, timeline.audio_clips, start, frames, carried,
                                placements=resolved_audio(timeline))
    cache[key] = result
    return result


def text_chain(timeline, index, context):
    """Text edits invalidate carried lettering up to the next cut, without hashing unrelated cues."""
    if not timeline.text_lanes and (timeline.timed_text is None or not timeline.timed_text["enabled"]):
        return ""
    cache = _cache(timeline)
    key = ("text_chain", index, context)
    cached = cache.get(key)
    if cached is not None:
        return cached
    values = []
    for i in continuation_chain(timeline, index):
        contract = timed_text.render_contract(text_window(timeline, i, context))
        if contract:
            values.append([timeline.boxes[i].id, contract])
    result = _digest(values) if values else ""
    cache[key] = result
    return result

