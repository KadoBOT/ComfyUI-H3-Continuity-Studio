"""H3 Timeline submodule: parse."""

import json
from .. import audio_windows, layers, patches, prompt_spec, reference_assets_schema as reference_assets, scene_maps_schema as scene_maps, still_prompt_schema as still_prompt_preparation, timed_text, tracks
from ..timing import FPS
from .constants import (
    AUDIO_CONTINUATION_MODES,
    AUDIO_SLOTS,
    GRID,
    LONG_MAX_FRAMES,
    MAX_FRAMES,
    MEMORY_MODES,
    REQUIRES,
    VIDEO_AUDIO_SLOTS,
    VIDEO_SLOTS,
    _error,
    is_audio_slot,
    is_picture_slot,
    is_studio_slot,
    is_voice_slot,
)
from .schema import (
    Timeline,
    _box,
    _exact,
    _freeze,
    _image_slot,
    _imported,
    _markers,
    _number,
    _optional_nonempty_str,
    _story_data,
    _text,
    _trim_in,
    _trim_out,
    audio_file,
    picture_file,
    preview_file,
)
from .frame_grid import (
    audio_box_spans,
    is_fresh,
    played_frames,
    visible_frames,
)
from .planning import (
    memory_sources,
)
from .slots import box_slots
from .bridges_parse import (
    _bridges,
)

def parse(text):
    """Timeline from the node's JSON; raises ValueError naming the problem."""
    try:
        data = json.loads(text or "{}")
    except json.JSONDecodeError as error:
        raise _error(f"the timeline is not valid JSON ({error.msg} at character {error.pos})") from None
    if not isinstance(data, dict):
        raise _error("the timeline must be a JSON object")
    if data.get("version", 1) != 1:
        raise _error(f"timeline version {data['version']!r} is not supported; this node reads version 1")
    requires = data.get("requires", [])
    if not isinstance(requires, list) or any(not isinstance(item, str) for item in requires):
        raise _error("requires must be a list of feature names")
    unknown = [item for item in requires if item not in REQUIRES]
    if unknown:
        raise _error(f"this Timeline needs a newer H3 Continuity ({', '.join(unknown)}); update the node pack")
    boxes = data.get("boxes") or []
    if not isinstance(boxes, list):
        raise _error("'boxes' must be a list")
    target = data.get("render_box")
    if target is not None and (type(target) is not int or not 1 <= target <= len(boxes)):
        raise _error("render_box must be the number of a box in this timeline")
    parsed = Timeline(_text(data.get("prompt"), "the shared prompt"), [_box(raw, n, requires) for n, raw in enumerate(boxes, 1)], target)
    parsed.exact = [_exact(raw, n, box) for n, (raw, box) in enumerate(zip(boxes, parsed.boxes), 1)]
    parsed.imported = [_imported(raw, n, box) for n, (raw, box) in enumerate(zip(boxes, parsed.boxes), 1)]
    parsed.import_name = [_text(raw.get("import_name"), f"box {n} import_name") for n, raw in enumerate(boxes, 1)]
    for n, raw in enumerate(boxes, 1):
        if raw.get("dialogue", "cues") not in ("cues", "manual"):
            raise _error(f"box {n} dialogue must be cues or manual")
    parsed.manual_dialogue = [raw.get("dialogue") == "manual" for raw in boxes]
    parsed.scene_maps = [scene_maps.validate(raw.get("scene_map"), n) for n, raw in enumerate(boxes, 1)]
    scene_maps.check(parsed, requires)
    parsed.trim_in = [_trim_in(raw, n) for n, raw in enumerate(boxes, 1)]
    parsed.trim_out = [_trim_out(raw, n, parsed.trim_in[n - 1]) for n, raw in enumerate(boxes, 1)]
    parsed.source_take = [_optional_nonempty_str(raw, "source_take", n) for n, raw in enumerate(boxes, 1)]
    parsed.audio_source_take = [_optional_nonempty_str(raw, "audio_source_take", n) for n, raw in enumerate(boxes, 1)]
    parsed.source_box = [_optional_nonempty_str(raw, "source_box", n) for n, raw in enumerate(boxes, 1)]
    parsed.freeze = [_freeze(raw, n) for n, raw in enumerate(boxes, 1)]
    parsed.markers = _markers(data.get("markers"))
    tracks.validate(parsed, data, lambda box, index: visible_frames(parsed, index))
    parsed.patches = []
    for index, raw in enumerate(boxes):
        n = index + 1
        freeze = parsed.freeze[index]
        base_frames = freeze["frames"] if freeze is not None else played_frames(parsed, index)
        if parsed.trim_in[index] >= base_frames:
            raise _error(f"box {n} trim_in ({parsed.trim_in[index]}) must be less than its {base_frames} frames")
        if parsed.trim_out[index] is not None and parsed.trim_out[index] > base_frames:
            raise _error(f"box {n} trim_out ({parsed.trim_out[index]}) exceeds its {base_frames} frames")
        try:
            box_patches = patches.parse_patches(raw, rendered_frames=base_frames)
            patches.validate_non_overlapping(box_patches)
        except ValueError as err:
            raise _error(f"box {n}: {err}") from None
        parsed.patches.append(box_patches)
    layers.validate(parsed, boxes, requires)
    from .. import still_files
    parsed.reference_preparation = reference_assets.validate(data["reference_preparation"]) if "reference_preparation" in data else None
    if "still_prompt_preparation" in data:
        parsed.still_prompt_preparation = still_prompt_preparation.validate(data["still_prompt_preparation"])
    parsed.continuity = still_files.validate_scene_anchors(data["continuity"]) if "continuity" in data else None
    parsed.still_requests = data.get("still_requests", [])
    if not isinstance(parsed.still_requests, list) or any(not isinstance(item, dict) for item in parsed.still_requests):
        raise _error("still_requests must be a list of request receipts")
    parsed.timed_text = timed_text.validate(data.get("timed_text"))
    for attachment in parsed.text_lanes:
        attachment["attachment"] = timed_text.validate(attachment.get("attachment"))
    from .. import dialogue
    parsed.dialogue = dialogue.validate(data.get("dialogue"))
    parsed.bible = data.get("bible")
    parsed.story_data = _story_data(data.get("story"))
    parsed.story = [{"schedule": raw.get("schedule"), "source": raw.get("source"),
                     "cast": raw["cast"] if isinstance(raw.get("cast"), dict) else {}} for raw in boxes]
    for index, box in enumerate(parsed.boxes):
        if box.memory not in MEMORY_MODES:
            raise _error(f"box {index + 1} memory must be off, scene, scene_tail, selected or cast")
        if not isinstance(box.memories, list) or len(box.memories) > 3:
            raise _error(f"box {index + 1} can remember at most 3 earlier moments")
        for item in box.memories:
            if not isinstance(item, dict) or type(item.get("frame")) is not int or item["frame"] < 0:
                raise _error(f"box {index + 1} memories need a source box and a nonnegative frame")
            _text(item.get("label"), "memory description")
    # A clip that plays through bridges is heard later after each inserted one, so the audio rules below already read
    # how long the bridges are; every bridge is checked in full further down.
    known, raw_bridges = {box.id for box in parsed.boxes}, data.get("bridges")
    parsed.bridges = [dict(before=item["before"], frames=item["frames"])
                      for item in (raw_bridges if isinstance(raw_bridges, list) else [])
                      if isinstance(item, dict) and item.get("mode", "insert") == "insert"
                      and isinstance(item.get("before"), str) and item["before"] in known
                      and type(item.get("frames")) is int]
    parsed.audio_clips = data.get("audio_clips", [])
    if not isinstance(parsed.audio_clips, list):
        raise _error("audio_clips must be a list")
    audio_slots = set()
    for clip in parsed.audio_clips:
        if not isinstance(clip, dict) or not is_audio_slot(clip.get("slot")) or clip["slot"] in audio_slots:
            raise _error("audio clips need unique audio slots")
        audio_slots.add(clip["slot"])
        if "file" in clip:
            audio_file(clip["file"])
        elif clip["slot"] not in AUDIO_SLOTS:
            raise _error(f"uploaded audio clip {clip['slot']} needs an audio file")
        for key in ("start", "source_start", "duration"):
            value = _number(clip.get(key), f"audio clip {key}")
            if value < 0 or (key == "duration" and value == 0):
                raise _error(f"audio clip {key} must be {'positive' if key == 'duration' else 'nonnegative'}")
        if "source_duration" in clip:
            value = _number(clip["source_duration"], "audio clip source_duration")
            if value <= 0:
                raise _error("audio clip source_duration must be positive")
        _text(clip.get("description"), "audio clip description")
        if clip.get("layer", "music") not in ("music", "soundscape", "shot"):
            raise _error("audio clip layer must be music, soundscape or shot")
        if "in_full_video" in clip:
            if type(clip["in_full_video"]) is not bool:
                raise _error("audio clip in_full_video must be true or false")
            if clip["in_full_video"] and "file" not in clip:
                raise _error("only an uploaded audio clip can play in the full video")
        if "locked" in clip:
            if type(clip["locked"]) is not bool:
                raise _error("audio clip locked must be true or false")
            if clip["locked"] and "file" not in clip:
                raise _error("only an uploaded audio clip can be locked to the sequence clock")
        if "through_bridges" in clip:
            if type(clip["through_bridges"]) is not bool:
                raise _error("audio clip through_bridges must be true or false")
            if clip["through_bridges"] and audio_windows.THROUGH not in requires:
                raise _error("audio that plays through bridges requires " + audio_windows.THROUGH)
    parsed.pictures = data.get("pictures", [])
    if not isinstance(parsed.pictures, list):
        raise _error("pictures must be a list")
    held = set()
    for picture in parsed.pictures:
        if not isinstance(picture, dict) or not is_studio_slot(picture.get("slot")) or picture["slot"] in held:
            raise _error("Studio pictures need unique slots from image17 up")
        held.add(picture["slot"])
        picture_file(picture.get("file"))
        _text(picture.get("title"), "Studio picture title")
    parsed.voice_clips = data.get("voice_clips", [])
    if not isinstance(parsed.voice_clips, list):
        raise _error("voice_clips must be a list")
    voiced = set()
    for clip in parsed.voice_clips:
        if not isinstance(clip, dict) or not is_voice_slot(clip.get("slot")) or clip["slot"] in voiced:
            raise _error("voice clips need unique slots from audio4 up")
        if clip["slot"] in audio_slots:
            raise _error(f"{clip['slot']} has both an audio clip and a voice clip")
        voiced.add(clip["slot"])
        audio_file(clip.get("file"))
    from .. import reference_replacements
    parsed.reference_replacements = reference_replacements.validate(data.get('reference_replacements', {}))
    reference_replacements.pairing(parsed)
    for clip in parsed.audio_clips:
        if 'box_windows' in clip:
            if audio_windows.FEATURE not in requires:
                raise _error('box-bound audio requires ' + audio_windows.FEATURE)
            origin = ({'file': reference_replacements.file_for(parsed, clip['slot'])}
                      if reference_replacements.file_for(parsed, clip['slot']) else
                      reference_replacements.origin(clip['slot'], reference_replacements.effective(parsed)))
            audio_windows.validate(clip, audio_box_spans(parsed), origin)
    parsed.reference_descriptions = data.get("reference_descriptions", {})
    if not isinstance(parsed.reference_descriptions, dict) or any(
            (not is_picture_slot(key) and key not in AUDIO_SLOTS and not is_voice_slot(key)
             and key not in VIDEO_SLOTS and key not in VIDEO_AUDIO_SLOTS)
            or not isinstance(value, dict)
            or not isinstance(value.get("text"), str) or not isinstance(value.get("source"), str)
            for key, value in parsed.reference_descriptions.items()):
        raise _error("reference_descriptions must map reference slots to text and source")
    parsed.disabled_refs = data.get("disabled_refs", [])
    if not isinstance(parsed.disabled_refs, list) or any(
            not is_picture_slot(name) and name not in AUDIO_SLOTS and not is_voice_slot(name)
            and name not in VIDEO_SLOTS and name not in VIDEO_AUDIO_SLOTS and not reference_replacements.kind(name)
            for name in parsed.disabled_refs):
        raise _error("disabled_refs must be a list of image, video, video_audio or audio slots")
    parsed.refmods = data.get("refmods", [])
    if not isinstance(parsed.refmods, list):
        raise _error("refmods must be a list")
    assigned = set()
    for ref in parsed.refmods:
        if not isinstance(ref, dict) or (not is_picture_slot(ref.get("slot")) and ref.get("slot") not in AUDIO_SLOTS):
            raise _error("a RefMod needs an image or audio slot")
        if ref["slot"] in assigned:
            raise _error(f"multiple RefMods use {ref['slot']}")
        assigned.add(ref["slot"])
        if ref["slot"] in audio_slots:
            raise _error(f"{ref['slot']} has both a Timeline audio clip and a RefMod")
        if ref["slot"] in held:
            raise _error(f"{ref['slot']} has both a Studio picture and a RefMod")
        if not isinstance(ref.get("name"), str) or not ref["name"]:
            raise _error("a RefMod needs a saved name")
        strength = _number(ref.get("strength", 1), "RefMod strength")
        if not 0 <= strength <= 1:
            raise _error("RefMod strength must be between 0 and 1")
        if type(ref.get("member", -1)) is not int or ref.get("member", -1) < -1:
            raise _error("a RefMod member must be a valid index")
        _text(ref.get("description"), "RefMod description")
        if ref.get("kind") not in ("image", "video", "audio"):
            raise _error("a RefMod needs its stored reference type; select it again")
        if (ref["kind"] == "audio") != ref["slot"].startswith("audio"):
            raise _error("audio RefMods need an audio slot; visual RefMods need an image slot")
    limit = data.get("max_frames", MAX_FRAMES)
    if type(limit) is not int or not MAX_FRAMES <= limit <= LONG_MAX_FRAMES or limit % GRID != 5:
        raise _error(f"max_frames must be a length on the 17k+5 grid from {MAX_FRAMES} to {LONG_MAX_FRAMES} frames")
    parsed.max_frames = limit
    parsed.continuation_guide = data.get("continuation_guide", True)
    if not (isinstance(parsed.continuation_guide, bool) or parsed.continuation_guide == "auto"):
        raise _error("continuation_guide must be true, 'auto' or false")
    parsed.context_noise = data.get("context_noise", False)
    if not isinstance(parsed.context_noise, bool):
        raise _error("context_noise must be true or false")
    parsed.audio_feather = data.get("audio_feather", 0)
    if type(parsed.audio_feather) is not int or not 0 <= parsed.audio_feather <= 16:
        raise _error("audio_feather must be a whole number of audio ticks from 0 to 16")
    parsed.audio_continuation = data.get("audio_continuation", "freeze")
    if not isinstance(parsed.audio_continuation, str) or parsed.audio_continuation not in AUDIO_CONTINUATION_MODES:
        raise _error("audio_continuation must be 'freeze' or 'guide'")
    parsed.video_slices = data.get("video_slices", [])
    if (not isinstance(parsed.video_slices, list) or len(set(map(str, parsed.video_slices))) != len(parsed.video_slices)
            or any(slot not in VIDEO_SLOTS for slot in parsed.video_slices)):
        raise _error(f"video_slices must list distinct reference video slots ({VIDEO_SLOTS[0]} to {VIDEO_SLOTS[-1]})")
    parsed.plates = data.get("plates", [])
    if not isinstance(parsed.plates, list):
        raise _error("plates must be a list")
    reference_replacements.validate_box_audio(parsed)
    revisions = {}
    for plate in parsed.plates:
        if not isinstance(plate, dict) or not isinstance(plate.get("id"), str) or not plate["id"] or plate["id"] in revisions:
            raise _error("plates need unique nonempty revision IDs")
        plate["slot"] = _image_slot(plate.get("slot"), "the plate slot")
        if not plate.get("slot"):
            raise _error("a plate needs its original image slot")
        if plate.get("image"):
            preview_file(plate["image"])
        revisions[plate["id"]] = plate
    for n, box in enumerate(parsed.boxes, 1):
        seen = set()
        for change in box.plate_changes:
            if (not isinstance(change, dict) or type(change.get("frame")) is not int
                    or not 0 <= change["frame"] < LONG_MAX_FRAMES):
                raise _error(f"box {n} plate changes need a valid local frame")
            slot = _image_slot(change.get("slot"), f"box {n} plate slot")
            change["slot"] = slot
            fresh = is_fresh(parsed, n - 1)
            if change["frame"] > played_frames(parsed, n - 1) - (1 if fresh else 0):
                raise _error(f"box {n} has a plate change at frame {change['frame']}, past its end at "
                             f"{played_frames(parsed, n - 1)} frames: move the change earlier or remove it")
            if not slot or (slot, change["frame"]) in seen:
                raise _error(f"box {n} has duplicate or empty plate changes")
            seen.add((slot, change["frame"]))
            revision = change.get("revision")
            if not isinstance(revision, str):
                raise _error(f"box {n} needs a plate revision or an empty string for the original")
            if revision and (revision not in revisions or revisions[revision]["slot"] != slot or not revisions[revision].get("image")):
                raise _error(f"box {n} has a missing accepted plate for {slot}")
    # After the audio lanes, disabled references and dialogue are parsed: whether a box speaks decides what it remembers.
    for index, box in enumerate(parsed.boxes):
        if box.memory != "cast":
            memory_sources(parsed, index)
    layers.check_memory(parsed)
    parsed.all_bridges = _bridges(data.get("bridges", []), parsed)
    parsed.bridges = [bridge for bridge in parsed.all_bridges if bridge.get("mode") != "replace"]
    parsed.replacements = [bridge for bridge in parsed.all_bridges if bridge.get("mode") == "replace"]
    target = data.get("render_bridge")
    if target is not None:
        if not isinstance(target, str) or target not in {bridge["before"] for bridge in parsed.all_bridges}:
            raise _error("render_bridge must be the box id of one of this Timeline's bridges")
        if parsed.render_box is not None:
            raise _error("a run renders one box or one bridge: drop render_box or render_bridge")
        parsed.render_bridge = target
    target = data.get("render_layer")
    if target is not None:
        if not isinstance(target, str) or layers.layer_of(parsed, target) is None:
            raise _error("render_layer must be the id of one of this Timeline's videos")
        if parsed.render_box is not None or parsed.render_bridge is not None:
            raise _error("a run renders one box, one bridge or one video")
        parsed.render_layer = target
    # The bible is checked whenever there is one: the reference catalog and Cast memory read it, and a bible they
    # can't read would otherwise be accepted here and fail later, hiding the Timeline's status and renders.
    if parsed.bible is not None or any(box.memory == "cast" for box in parsed.boxes):
        from .. import cast_memory
        cast_memory.check(parsed)
    scene_maps.attach(parsed, box_slots_fn=box_slots)
    parsed.clear_cache()
    return parsed

