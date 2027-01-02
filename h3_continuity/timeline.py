"""H3 Timeline rules: the timeline JSON, box lengths, reference mentions, H3 modes and slots, and
matching boxes with saved segments. Pure Python, no torch."""

import hashlib
import json
import math
import re
import zlib
from copy import copy as shallow_copy, deepcopy
from dataclasses import dataclass, field

from .timing import FPS, seconds, effective_audio_context
from . import tracks
from . import timed_text
from . import audio_windows
from . import layers
from . import patches
from . import prompt_spec
from . import scene_maps
from . import cut_transitions

MAX_FRAMES = 362
# A Timeline may raise its box limit to this with "max_frames"; boxes past MAX_FRAMES are sampled in context windows.
LONG_MAX_FRAMES = 991
# Hard safety ceiling (100 minutes at 24fps) for imported external videos (`imported-videos-1`).
IMPORTED_MAX_FRAMES = 144000
GRID = 17
MIN_FRESH_FRAMES = 22
MIN_CONTINUING_FRAMES = 17
MAX_REF_IMAGES = 9
MAX_REF_AUDIOS = 3
MAX_REF_VIDEOS = 3
VIDEO_SLOTS = [f"video{i}" for i in range(1, MAX_REF_VIDEOS + 1)]
VIDEO_AUDIO_SLOTS = [f"video_audio{i}" for i in range(1, MAX_REF_VIDEOS + 1)]
IMAGE_SLOTS = [f"image{i}" for i in range(1, 17)]
AUDIO_SLOTS = [f"audio{i}" for i in range(1, MAX_REF_AUDIOS + 1)]
MAX_SEED = 2**64 - 1
# A bridge's new frames: 17j - 5, so carried and frozen ends of 17k + 5 frames keep the run on H3's latent grid.
BRIDGE_FRAMES = (12, 29, 46)
# Grid-native interior presets: 17k + 3 for FLF2VA insert (generated = N + 2 on 17k + 5),
# and 17k + 12 for zero-time in-place edit bridges using 5f latent carry per side (generated = 5 + N + 5 on 17k + 5).
FLF2VA_BRIDGE_PRESETS = (20, 37, 54, 71, 88)
EDIT_BRIDGE_PRESETS = (12, 29, 46, 63, 80, 97, 114)
BRIDGE_MIN_FRAMES = 10
BRIDGE_MAX_FRAMES = 120
BRIDGE_MODES = ("insert", "flf2va", "edit", "replace")
BRIDGE_SEAM_MODES = ("auto", "motion_blur", "rack_focus", "foreground_pass")
BRIDGE_AUDIO_MODES = ("keep_original", "regenerate")
BRIDGE_CAMERA_KEYS = frozenset((
    "movement_id", "variant_id", "movement", "direction", "speed", "amplitude",
    "secondary_movement_id", "secondary_variant_id", "secondary_movement", "secondary_direction",
))
BRIDGE_CAMERA_SPEEDS = ("", "slow", "normal", "fast")
BRIDGE_CAMERA_AMPLITUDES = ("", "small", "normal", "large")
MENTION = re.compile(r"(?<![\w@])@(image|audio|video_audio|video)(\d+)(?!\w)", re.IGNORECASE)
CHUNK_MENTION = re.compile(r"(?<![\w@])@chunk(?!\w)", re.IGNORECASE)
RAW_TAG = re.compile(r"<(?:Picture|Audio|Video) \d+>")
IMAGE_SLOT = re.compile(r"@?image(\d+)", re.IGNORECASE)
MEMORY_MODES = ("off", "scene", "scene_tail", "selected", "cast", "framepack")
AUDIO_CONTINUATION_MODES = ("freeze", "guide")
CLIP_EDITS_FEATURE = patches.FEATURE
IMPORTED_VIDEOS_FEATURE = "imported-videos-1"
JOIN_BRIDGES_FEATURE = "join-bridges-1"
STRUCTURED_PROMPTS_FEATURE = prompt_spec.FEATURE
CUT_TRANSITIONS_FEATURE = cut_transitions.FEATURE
CLIP_LORAS_FEATURE = "clip-loras-1"
AUDIO_MIX_FEATURE = "audio-mix-1"
AUDIO_GAIN_MIN_DB = -60.0
AUDIO_GAIN_MAX_DB = 24.0
AUDIO_VOLUME_KEYFRAMES_MAX = 256
MIN_CLIP_SPEED = 0.25
MAX_CLIP_SPEED = 4.0
DEFAULT_CLIP_SPEED = 1.0
# Reader features a Timeline can name in "requires"; an editor writes them when the file depends on them.
REQUIRES = ("dialogue-cues-1", "replacement-bridges-1", audio_windows.FEATURE, audio_windows.THROUGH,
            layers.FEATURE, tracks.FEATURE, scene_maps.FEATURE, CLIP_EDITS_FEATURE, IMPORTED_VIDEOS_FEATURE,
            JOIN_BRIDGES_FEATURE, STRUCTURED_PROMPTS_FEATURE, CUT_TRANSITIONS_FEATURE, CLIP_LORAS_FEATURE,
            AUDIO_MIX_FEATURE)


def has_audio_mix(clip):
    """Whether an audio_clips entry uses any non-default per-clip gain, fade, keyframe, mute, or solo setting."""
    if not isinstance(clip, dict):
        return False
    gain_db = clip.get("gain_db", 0.0)
    fade_in = clip.get("fade_in_sec", 0.0)
    fade_out = clip.get("fade_out_sec", 0.0)
    kfs = clip.get("volume_keyframes")
    return (
        (isinstance(gain_db, (int, float)) and type(gain_db) is not bool and float(gain_db) != 0.0)
        or (isinstance(fade_in, (int, float)) and type(fade_in) is not bool and float(fade_in) > 0.0)
        or (isinstance(fade_out, (int, float)) and type(fade_out) is not bool and float(fade_out) > 0.0)
        or (isinstance(kfs, list) and len(kfs) > 0)
        or clip.get("muted") is True
        or clip.get("solo") is True
    )


_BOX_MUTATION_GEN = 0


@dataclass
class Box:
    id: str
    frames: int
    prompt: str
    seed: int
    cut: bool
    first: str
    last: str
    previews: list = field(default_factory=list)
    plate_changes: list = field(default_factory=list)
    memory: str = "off"
    memories: list = field(default_factory=list)
    new_scene: bool = False
    flf_refmods: bool = False
    beat: str = ""
    ending_summary: str = ""
    story_outdated: bool = False
    prompt_origin: str = "ai"
    loop_to_start: bool = False
    prompt_spec: dict | None = None
    lora_overrides: list = field(default_factory=list)
    color: str = ""

    def __post_init__(self):
        object.__setattr__(self, "_ready", True)

    def __setattr__(self, name, value):
        global _BOX_MUTATION_GEN
        if "_ready" in self.__dict__:
            _BOX_MUTATION_GEN += 1
        object.__setattr__(self, name, value)


@dataclass
class Timeline:
    prompt: str
    boxes: list
    render_box: int | None = None
    plates: list = field(default_factory=list)
    refmods: list = field(default_factory=list)
    disabled_refs: list = field(default_factory=list)
    audio_clips: list = field(default_factory=list)
    pictures: list = field(default_factory=list)
    voice_clips: list = field(default_factory=list)
    reference_descriptions: dict = field(default_factory=dict)
    reference_replacements: dict = field(default_factory=dict)
    timed_text: dict | None = None
    bible: dict | None = None
    # Each box's Story fields as saved: {"schedule", "source", "cast"}. Not on Box, whose every field a box plan records.
    story: list = field(default_factory=list)
    # Top-level living-beats Story metadata object: {title, premise, rules, format, template, idea_images, continuity_notes}.
    story_data: dict | None = None
    # Whether each box plays exactly its frames; empty without `parse`. Not on Box either.
    exact: list = field(default_factory=list)
    # The bridges on cuts that insert time, each {"before", "frames", "seed", "prompt"}; outside the boxes, which never
    # see them.
    bridges: list = field(default_factory=list)
    # The bridges that replace a reviewed region instead, each {"before", "mode": "replace", "left", "right", "seed",
    # "prompt"} with optional "review" and "selected"; see replacement.py.
    replacements: list = field(default_factory=list)
    # Both kinds in the Timeline's order, as the JSON keeps them.
    all_bridges: list = field(default_factory=list)
    render_bridge: str | None = None
    still_requests: list = field(default_factory=list)
    continuity: dict | None = None
    reference_preparation: dict | None = None
    still_prompt_preparation: dict | None = None
    # Most frames a box can generate: 362 unless the JSON asks for more (windowed sampling).
    max_frames: int = MAX_FRAMES
    # Cues bound to recordings and observed protections: {"version", "cues", "observed"}; see dialogue.py.
    dialogue: dict | None = None
    # Whether each box keeps its own typed dialogue instead of the cues; empty without `parse`. Not on Box either.
    manual_dialogue: list = field(default_factory=list)
    # Continuing boxes only: the guide at the first new frame (True, "auto", or False) and paired context noise.
    continuation_guide: bool | str = True
    context_noise: bool = False
    audio_feather: int = 0
    audio_continuation: str = "freeze"
    vae_calibrator_strength: float = 0.0
    # Reference video slots each box receives only its own time of, as audio clips are cut by Timeline time.
    video_slices: list = field(default_factory=list)
    # The other videos of the clips that hold several, and their switch plans, by clip id; see layers.py.
    layers: dict = field(default_factory=dict)
    switches: dict = field(default_factory=dict)
    render_layer: str | None = None
    tracks: list | None = None
    placements: dict = field(default_factory=dict)
    text_lanes: list = field(default_factory=list)
    overlap_switches: list = field(default_factory=list)
    # Each box's scene map as saved (see scene_maps.py), or None. Not on Box, whose every field a box plan records.
    scene_maps: list = field(default_factory=list)
    # {box index: Studio picture slot} of the boxes that send their map picture to H3.
    scene_map_slots: dict = field(default_factory=dict)
    # Non-destructive clip-edits-1 fields (parallel to boxes; excluded from Box so edits never alter layout_key).
    trim_in: list = field(default_factory=list)
    trim_out: list = field(default_factory=list)
    source_take: list = field(default_factory=list)
    audio_source_take: list = field(default_factory=list)
    source_box: list = field(default_factory=list)
    freeze: list = field(default_factory=list)
    speed: list = field(default_factory=list)
    reverse: list = field(default_factory=list)
    audio_pitch_preserve: list = field(default_factory=list)
    disabled: list = field(default_factory=list)
    crop_x: list = field(default_factory=list)
    generative_extend: list = field(default_factory=list)
    color_grade: list = field(default_factory=list)
    look_lut: dict | None = None
    patches: list = field(default_factory=list)
    markers: list = field(default_factory=list)
    # Imported video clips (`imported-videos-1`): parallel to boxes, excluded from Box so metadata never alters layout_key.
    imported: list = field(default_factory=list)
    import_name: list = field(default_factory=list)
    # Deterministic CPU cut transitions and J/L split edits (`cut-transitions-1`), keyed by incoming box id; excluded from Box.
    cut_transitions: list = field(default_factory=list)

    def __post_init__(self):
        object.__setattr__(self, "_cache", {})

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)
        if name != "_cache":
            cache = self.__dict__.get("_cache")
            if cache:
                cache.clear()

    def clear_cache(self):
        cache = self.__dict__.get("_cache")
        if cache is None:
            object.__setattr__(self, "_cache", {})
        else:
            cache.clear()

    def __copy__(self):
        result = self.__class__.__new__(self.__class__)
        for key, value in self.__dict__.items():
            if key != "_cache":
                object.__setattr__(result, key, value)
        object.__setattr__(result, "_cache", {})
        return result

    def __deepcopy__(self, memo):
        result = self.__class__.__new__(self.__class__)
        memo[id(self)] = result
        for key, value in self.__dict__.items():
            if key != "_cache":
                object.__setattr__(result, key, deepcopy(value, memo))
        object.__setattr__(result, "_cache", {})
        return result


def _cache(timeline):
    """Per-Timeline derivation cache, automatically invalidated if any Box is mutated in place."""
    cache = timeline.__dict__.get("_cache")
    if cache is None:
        cache = {}
        object.__setattr__(timeline, "_cache", cache)
    gen = _BOX_MUTATION_GEN
    if cache.get("_box_gen") != gen:
        cache.clear()
        cache["_box_gen"] = gen
    return cache


def with_box(timeline, index, box):
    """Shallow copy of `timeline` with `boxes[index]` replaced by `box` and a fresh derivation cache."""
    result = shallow_copy(timeline)
    boxes = list(timeline.boxes)
    boxes[index] = box
    object.__setattr__(result, "boxes", boxes)
    object.__setattr__(result, "_cache", {})
    return result


@dataclass
class Slots:
    mode: str
    references: list
    audios: list
    first: str
    last: str
    tags: dict
    refmods: list = field(default_factory=list)

    @property
    def image_inputs(self):
        return [name for name in self.references if name.startswith("image")
                and name not in {ref["slot"] for ref in self.refmods}]

    @property
    def audio_inputs(self):
        return [name for name in self.audios if name.startswith("audio")
                and name not in {ref["slot"] for ref in self.refmods}]

    @property
    def video_inputs(self):
        return [name for name in self.references if name.startswith('video')]

    @property
    def video_audio_inputs(self):
        return [name for name in self.audios if name.startswith('video_audio')]


def reference_disabled(name, disabled):
    return name in disabled or (name.startswith("video_audio") and name.replace("video_audio", "video") in disabled)


def _error(message):
    return ValueError(f"H3 Timeline: {message}")


class BridgeError(ValueError):
    """A bad entry in the Timeline's bridges; `index` counts from 0, so Prepare can name it."""

    def __init__(self, index, message):
        super().__init__(f"H3 Timeline: {message}")
        self.index = index


def slot_number(name):
    return int(re.sub(r"\D", "", name))


def is_picture_slot(name):
    return isinstance(name, str) and re.fullmatch(r"image[1-9]\d*", name) is not None


def is_studio_slot(name):
    """Pictures saved in the Timeline itself are numbered after the node's 16 wired inputs, with no last slot."""
    return is_picture_slot(name) and slot_number(name) > len(IMAGE_SLOTS)


def is_audio_slot(name):
    return isinstance(name, str) and re.fullmatch(r"audio[1-9]\d*", name) is not None


def is_voice_slot(name):
    """Voice clips saved in the Timeline are numbered after the node's 3 wired audio inputs."""
    return is_audio_slot(name) and slot_number(name) > MAX_REF_AUDIOS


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
    parsed.speed = [_speed(raw, n) for n, raw in enumerate(boxes, 1)]
    parsed.reverse = [_reverse(raw, n) for n, raw in enumerate(boxes, 1)]
    parsed.audio_pitch_preserve = [_audio_pitch_preserve(raw, n) for n, raw in enumerate(boxes, 1)]
    parsed.disabled = [_disabled(raw, n) for n, raw in enumerate(boxes, 1)]
    parsed.crop_x = [_crop_x(raw, n) for n, raw in enumerate(boxes, 1)]
    parsed.generative_extend = [_generative_extend(raw, n) for n, raw in enumerate(boxes, 1)]
    parsed.color_grade = [_color_grade(raw, n) for n, raw in enumerate(boxes, 1)]
    parsed.look_lut = _look_lut(data.get("look_lut"))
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
    from . import still_scene, reference_assets
    parsed.reference_preparation = reference_assets.validate(data["reference_preparation"]) if "reference_preparation" in data else None
    if "still_prompt_preparation" in data:
        from . import still_prompt_preparation
        parsed.still_prompt_preparation = still_prompt_preparation.validate(data["still_prompt_preparation"])
    parsed.continuity = still_scene.validate(data["continuity"]) if "continuity" in data else None
    parsed.still_requests = data.get("still_requests", [])
    if not isinstance(parsed.still_requests, list) or any(not isinstance(item, dict) for item in parsed.still_requests):
        raise _error("still_requests must be a list of request receipts")
    parsed.timed_text = timed_text.validate(data.get("timed_text"))
    for attachment in parsed.text_lanes:
        attachment["attachment"] = timed_text.validate(attachment.get("attachment"))
    from . import dialogue
    parsed.dialogue = dialogue.validate(data.get("dialogue"))
    parsed.bible = data.get("bible")
    parsed.story_data = _story_data(data.get("story"))
    parsed.story = [{"schedule": raw.get("schedule"), "source": raw.get("source"),
                     "cast": raw["cast"] if isinstance(raw.get("cast"), dict) else {}} for raw in boxes]
    for index, box in enumerate(parsed.boxes):
        if box.memory not in MEMORY_MODES:
            raise _error(f"box {index + 1} memory must be off, scene, scene_tail, selected, cast or framepack")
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
        if "gain_db" in clip:
            gain_db = _number(clip["gain_db"], "audio clip gain_db")
            if gain_db < AUDIO_GAIN_MIN_DB or gain_db > AUDIO_GAIN_MAX_DB:
                raise _error(f"audio clip gain_db must be between {AUDIO_GAIN_MIN_DB:g} and +{AUDIO_GAIN_MAX_DB:g} dB")
        fade_in_sec = 0.0
        if "fade_in_sec" in clip:
            fade_in_sec = _number(clip["fade_in_sec"], "audio clip fade_in_sec")
            if fade_in_sec < 0:
                raise _error("audio clip fade_in_sec must be nonnegative")
        fade_out_sec = 0.0
        if "fade_out_sec" in clip:
            fade_out_sec = _number(clip["fade_out_sec"], "audio clip fade_out_sec")
            if fade_out_sec < 0:
                raise _error("audio clip fade_out_sec must be nonnegative")
        if fade_in_sec + fade_out_sec > float(clip["duration"]) + 1e-6:
            raise _error("audio clip fade_in_sec + fade_out_sec must not exceed duration")
        if "volume_keyframes" in clip:
            kfs = clip["volume_keyframes"]
            if not isinstance(kfs, list):
                raise _error("audio clip volume_keyframes must be a list")
            if len(kfs) > AUDIO_VOLUME_KEYFRAMES_MAX:
                raise _error(f"audio clip volume_keyframes supports at most {AUDIO_VOLUME_KEYFRAMES_MAX} keyframes")
            clip_dur = float(clip["duration"])
            prev_t = None
            for kf in kfs:
                if not isinstance(kf, dict):
                    raise _error("audio clip volume_keyframes entries must be objects")
                t_sec = float(_number(kf.get("t_sec"), "audio clip volume_keyframes t_sec"))
                if t_sec < 0.0 or t_sec > clip_dur + 1e-6:
                    raise _error("audio clip volume_keyframes t_sec must be within [0, duration]")
                if prev_t is not None and t_sec < prev_t - 1e-9:
                    raise _error("audio clip volume_keyframes must be sorted by t_sec")
                kf_gain = float(_number(kf.get("gain_db"), "audio clip volume_keyframes gain_db"))
                if kf_gain < AUDIO_GAIN_MIN_DB or kf_gain > AUDIO_GAIN_MAX_DB:
                    raise _error(
                        f"audio clip volume_keyframes gain_db must be between {AUDIO_GAIN_MIN_DB:g} and +{AUDIO_GAIN_MAX_DB:g} dB"
                    )
                prev_t = t_sec
        if "muted" in clip and type(clip["muted"]) is not bool:
            raise _error("audio clip muted must be true or false")
        if "solo" in clip and type(clip["solo"]) is not bool:
            raise _error("audio clip solo must be true or false")
        if has_audio_mix(clip) and AUDIO_MIX_FEATURE not in requires:
            raise _error("audio clip mixing requires " + AUDIO_MIX_FEATURE)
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
    from . import reference_replacements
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
    raw_cal = data.get("vae_calibrator_strength", 0.0)
    if (type(raw_cal) is bool or not isinstance(raw_cal, (int, float))
            or not math.isfinite(float(raw_cal)) or not 0.0 <= float(raw_cal) <= 1.0):
        raise _error("vae_calibrator_strength must be a finite number from 0.0 to 1.0")
    parsed.vae_calibrator_strength = float(raw_cal)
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
    parsed.cut_transitions = cut_transitions.parse_cut_transitions(
        data.get("cut_transitions", []),
        parsed,
        requires,
        error_fn=_error,
        previous_index_fn=previous_index,
        is_fresh_fn=is_fresh,
    )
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
        from . import cast_memory
        cast_memory.check(parsed)
    scene_maps.attach(parsed)
    parsed.clear_cache()
    return parsed


def _text(value, what):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise _error(f"{what} must be text")
    return value


def _local_file(value):
    return (isinstance(value, dict) and value.get("type") in ("input", "output", "temp")
            and isinstance(value.get("filename"), str) and value["filename"] not in ("", ".", "..")
            and not re.search(r"[\\/:\x00]", value["filename"])
            and isinstance(value.get("subfolder", ""), str))


def audio_file(value):
    if not _local_file(value):
        raise _error("audio needs a local ComfyUI file")
    return value


def picture_file(value):
    if not _local_file(value):
        raise _error("a Studio picture needs a file in ComfyUI's input, output or temp folder")
    return value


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


def _rendered_frames(timeline, index):
    """Un-retimed base frame count for box `index`: freeze hold frames for freeze clips, else played_frames."""
    freeze = timeline.freeze[index] if index < len(getattr(timeline, "freeze", ())) else None
    if isinstance(freeze, dict) and type(freeze.get("frames")) is int:
        return freeze["frames"]
    return played_frames(timeline, index)


def _is_clip_retimed(timeline, index):
    return clip_speed(timeline, index) != DEFAULT_CLIP_SPEED or clip_reverse(timeline, index)


def bridge_adjacent_disabled(timeline, bridge, disabled_ids=None, index_by_id=None):
    """True when `bridge` targets a disabled clip or its adjacent track predecessor is disabled."""
    if disabled_ids is None:
        disabled_ids = {box.id for index, box in enumerate(timeline.boxes) if clip_disabled(timeline, index)}
    if not disabled_ids:
        return False
    bid = bridge["before"]
    if bid in disabled_ids:
        return True
    if index_by_id is None:
        index_by_id = {box.id: index for index, box in enumerate(timeline.boxes)}
    idx = index_by_id.get(bid)
    if idx is None:
        return False
    prev_idx = previous_index(timeline, idx)
    return prev_idx is not None and timeline.boxes[prev_idx].id in disabled_ids


def active_inserted_bridges(timeline):
    """Inserted (`insert` / `flf2va`) bridges that actually play, excluding zero-time, bypassed, and disabled-adjacent ones."""
    if not timeline.bridges:
        return []
    disabled_ids = {box.id for index, box in enumerate(timeline.boxes) if clip_disabled(timeline, index)}
    index_by_id = {box.id: index for index, box in enumerate(timeline.boxes)} if disabled_ids else {}
    return [
        bridge
        for bridge in timeline.bridges
        if bridge.get("mode", "insert") not in ("edit", "replace")
        and bridge.get("bypass") is not True
        and not bridge_adjacent_disabled(timeline, bridge, disabled_ids=disabled_ids, index_by_id=index_by_id)
    ]


def _attach_inserted_bridges(timeline, spans):
    active = active_inserted_bridges(timeline)
    if active:
        at = {box.id: round(box_start(timeline, index) * FPS) for index, box in enumerate(timeline.boxes)}
        bridges = [
            (at[bridge["before"]], bridge["frames"])
            for bridge in active
            if bridge["before"] in at
        ]
        for span in spans:
            frames = sum(count for start, count in bridges if start <= at[span["id"]])
            if frames:
                span["inserted"] = frames / FPS
    return spans


def base_audio_box_spans(timeline):
    """Un-retimed base-take spans `{id, start, duration[, inserted]}` in seconds for H3 generation callers."""
    cache = _cache(timeline)
    spans = cache.get("base_audio_box_spans")
    if spans is not None:
        return spans
    if timeline.tracks is not None:
        spans = [dict(id=box.id, start=base_start(timeline, index), duration=_rendered_frames(timeline, index) / FPS)
                 for index, box in enumerate(timeline.boxes)]
    else:
        start, spans = 0, []
        for index, box in enumerate(timeline.boxes):
            duration = _rendered_frames(timeline, index) / FPS
            spans.append(dict(id=box.id, start=start, duration=duration))
            start += visible_frames(timeline, index) / FPS
    _attach_inserted_bridges(timeline, spans)
    cache["base_audio_box_spans"] = spans
    return spans


def audio_box_spans(timeline):
    """Where each box hears the audio lanes: {id, start, duration} in seconds, and after an inserted bridge `inserted`,
    the seconds of bridge the full video plays before the box."""
    cache = _cache(timeline)
    spans = cache.get("audio_box_spans")
    if spans is not None:
        return spans
    if timeline.tracks is not None:
        spans = []
        for index, box in enumerate(timeline.boxes):
            rendered = _rendered_frames(timeline, index)
            if _is_clip_retimed(timeline, index):
                span_start = box_start(timeline, index)
                vis_frames = visible_frames(timeline, index)
                span = dict(id=box.id, start=span_start, duration=vis_frames / FPS)
                if rendered != vis_frames:
                    span["base_duration"] = rendered / FPS
            else:
                span_start = base_start(timeline, index)
                span = dict(id=box.id, start=span_start, duration=rendered / FPS)
            spans.append(span)
    else:
        start, spans = 0, []
        for index, box in enumerate(timeline.boxes):
            vis_frames = visible_frames(timeline, index)
            vis = vis_frames / FPS
            rendered = _rendered_frames(timeline, index)
            if _is_clip_retimed(timeline, index):
                span = dict(id=box.id, start=start, duration=vis)
                if rendered != vis_frames:
                    span["base_duration"] = rendered / FPS
            else:
                span = dict(id=box.id, start=start, duration=rendered / FPS)
            spans.append(span)
            start += vis
    _attach_inserted_bridges(timeline, spans)
    cache["audio_box_spans"] = spans
    return spans


def video_window(timeline, index, context):
    """(first frame, frames) of the Timeline's time box `index` generates: it starts the frames it carries before the
    box's own start, as timed audio clips do, and covers every frame H3 generates for it."""
    frames, carried = box_length(timeline, index, context)
    return round(base_start(timeline, index) * FPS) - carried, frames + carried + dropped_frames(timeline, index)


def _base_resolved_audio(timeline):
    cache = _cache(timeline)
    found = cache.get("base_resolved_audio")
    if found is not None:
        return found
    boxes = base_audio_box_spans(timeline)
    found = [dict(window, slot=clip['slot']) for clip in timeline.audio_clips
             if clip['slot'] not in timeline.disabled_refs for window in audio_windows.resolve(clip, boxes)]
    cache["base_resolved_audio"] = found
    return found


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
    windows = _base_resolved_audio(timeline)
    found = [clip for clip in timeline.audio_clips if clip['slot'] not in timeline.disabled_refs
             and any(window['slot'] == clip['slot'] and window['start'] < end
                     and window['start'] + window['duration'] > start - (replay if 'box_windows' in clip else 0)
                     for window in windows)]
    cache[key] = found
    return found


def _number(value, what):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise _error(f"{what} must be a number")
    return value


def _image_slot(value, what):
    value = _text(value, what).strip()
    if not value:
        return ""
    match = IMAGE_SLOT.fullmatch(value)
    if not match:
        raise _error(f"{what} is {value!r}; use an image slot such as image1")
    return f"image{int(match.group(1))}"


STORY_PACINGS = ("auto", "fast", "balanced", "slow")
STORY_DIALOGUE_MODES = ("auto", "none", "minimal", "dialogue")
STORY_PROMPT_DETAILS = ("standard", "advanced")


def _story_int_range(raw, what, lo, hi):
    if raw is None or raw == "":
        return 0
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise _error(f"{what} must be a whole number from {lo} to {hi}")
    if isinstance(raw, float):
        if not math.isfinite(raw):
            raise _error(f"{what} must be a whole number from {lo} to {hi}")
        value = round(raw)
    else:
        value = raw
    if not lo <= value <= hi:
        raise _error(f"{what} must be between {lo} and {hi}")
    return int(value)


def _story_choice(raw, what, allowed, default):
    if raw is None or raw == "":
        return default
    if not isinstance(raw, str):
        raise _error(f"{what} must be one of {', '.join(allowed)}")
    cleaned = raw.strip().lower()
    if not cleaned:
        return default
    if cleaned not in allowed:
        raise _error(f"{what} must be one of {', '.join(allowed)}")
    return cleaned


_DATA_IMAGE_URL_RE = re.compile(
    r"\Adata:image/(?:png|jpeg|jpg|webp);base64,[A-Za-z0-9+/]+={0,2}\Z",
    re.IGNORECASE,
)


def is_valid_data_image_url(value) -> bool:
    if not isinstance(value, str):
        return False
    cleaned = value.strip()
    return bool(cleaned and _DATA_IMAGE_URL_RE.match(cleaned))


def sanitize_idea_image(item: dict) -> dict:
    """Strip raw filesystem paths and non-data:image/ URLs from a caller-supplied idea_images entry."""
    cleaned = deepcopy(item)
    cleaned.pop("path", None)
    if "url" in cleaned:
        raw_url = cleaned.get("url")
        if is_valid_data_image_url(raw_url):
            cleaned["url"] = raw_url.strip()
        else:
            cleaned.pop("url", None)
    return cleaned


def _story_data(raw):
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise _error("story must be a JSON object")
    idea_images = raw.get("idea_images", [])
    if not isinstance(idea_images, list) or any(not isinstance(item, dict) for item in idea_images):
        raise _error("story idea_images must be a list of objects")
    return {
        "title": _text(raw.get("title"), "story title"),
        "premise": _text(raw.get("premise"), "story premise"),
        "rules": _text(raw.get("rules"), "story rules"),
        "format": _text(raw.get("format"), "story format"),
        "template": _text(raw.get("template"), "story template"),
        "idea_images": [sanitize_idea_image(item) for item in idea_images],
        "continuity_notes": _text(raw.get("continuity_notes"), "story continuity_notes"),
        "total_seconds": _story_int_range(raw.get("total_seconds"), "story total_seconds", 0, 600),
        "pacing": _story_choice(raw.get("pacing"), "story pacing", STORY_PACINGS, "auto"),
        "clip_count": _story_int_range(raw.get("clip_count"), "story clip_count", 0, 100),
        "dialogue_mode": _story_choice(raw.get("dialogue_mode"), "story dialogue_mode", STORY_DIALOGUE_MODES, "auto"),
        "dialogue_language": _text(raw.get("dialogue_language"), "story dialogue_language"),
        "audio_mood": _text(raw.get("audio_mood"), "story audio_mood"),
        "prompt_detail": _story_choice(raw.get("prompt_detail"), "story prompt_detail", STORY_PROMPT_DETAILS, "standard"),
    }


def _box(raw, n, requires=()):
    if not isinstance(raw, dict):
        raise _error(f"box {n} must be a JSON object")
    box_id = str(raw.get("id") or f"box{n}")
    if raw.get("frames") is not None:
        frames = round(_number(raw["frames"], f"box {n} frames"))
    elif raw.get("seconds") is not None:
        frames = round(_number(raw["seconds"], f"box {n} seconds") * FPS)
    else:
        raise _error(f"box {n} needs frames or seconds")
    seed = raw.get("seed")
    if seed is None:
        seed = zlib.crc32(box_id.encode("utf-8"))
    elif isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= MAX_SEED:
        raise _error(f"box {n} seed must be a whole number from 0 to {MAX_SEED}")
    beat = _text(raw.get("beat"), f"box {n} beat")
    ending_summary = _text(raw.get("ending_summary"), f"box {n} ending_summary")
    story_outdated = raw.get("story_outdated", False)
    if type(story_outdated) is not bool:
        raise _error(f"box {n} story_outdated must be true or false")
    prompt_origin = raw.get("prompt_origin")
    if prompt_origin is None or prompt_origin == "":
        prompt_origin = "ai"
    elif prompt_origin not in ("ai", "manual"):
        raise _error(f"box {n} prompt_origin must be 'ai' or 'manual'")
    loop_to_start = raw.get("loop_to_start", False)
    if type(loop_to_start) is not bool:
        raise _error(f"box {n} loop_to_start must be true or false")
    raw_spec = raw.get("prompt_spec")
    validated_spec = None
    if raw_spec is not None:
        if STRUCTURED_PROMPTS_FEATURE not in requires:
            raise _error(f"box {n} structured prompt requires {STRUCTURED_PROMPTS_FEATURE}")
        try:
            validated_spec = prompt_spec.validate_prompt_spec(raw_spec)
        except ValueError as err:
            raise _error(f"box {n}: {err}") from None
        box_prompt = prompt_spec.compile_prompt_spec(validated_spec)
    else:
        box_prompt = _text(raw.get("prompt"), f"box {n} prompt")
    lora_overrides = _lora_overrides(raw.get("lora_overrides"), n, requires)
    color = _box_color(raw.get("color"), n)
    return Box(box_id, frames, box_prompt, seed, bool(raw.get("cut")),
               _image_slot(raw.get("first"), f"box {n} first frame"),
               _image_slot(raw.get("last"), f"box {n} last frame"), _previews(raw.get("previews", []), n),
               _changes(raw.get("plate_changes", []), n), raw.get("memory", "off"), raw.get("memories", []),
               bool(raw.get("new_scene")), raw.get("flf_refmods") is True,
               beat, ending_summary, story_outdated, prompt_origin, loop_to_start, validated_spec,
               lora_overrides, color)


_BOX_COLOR_RE = re.compile(r"\A#[0-9A-Fa-f]{6}\Z")


def _box_color(raw, n):
    if raw is None or raw == "":
        return ""
    if not isinstance(raw, str):
        raise _error(f"box {n} color must be a #RRGGBB hex string")
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if not _BOX_COLOR_RE.match(cleaned):
        raise _error(f"box {n} color must be a #RRGGBB hex string")
    return cleaned.upper()


_LORA_OVERRIDE_KEYS = frozenset(("name", "strength_model", "strength_clip", "enabled"))


def normalize_lora_override(item, label="lora_override"):
    """Validate and normalize a single LoRA override dict."""
    if not isinstance(item, dict):
        raise ValueError(f"{label} must be an object")
    extra = sorted(set(item) - _LORA_OVERRIDE_KEYS)
    if extra:
        raise ValueError(f"{label} has unknown key(s): {', '.join(extra)}")
    name = item.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"{label}.name must be a non-empty string")
    cleaned = name.strip()
    if "\x00" in cleaned or cleaned.startswith(("/", "\\")) or ".." in cleaned.replace("\\", "/").split("/"):
        raise ValueError(f"{label}.name must be a safe relative LoRA filename")
    sm = item.get("strength_model", 1.0)
    if isinstance(sm, bool) or not isinstance(sm, (int, float)) or not math.isfinite(sm):
        raise ValueError(f"{label}.strength_model must be a finite number")
    sc = item.get("strength_clip")
    if sc is not None and (isinstance(sc, bool) or not isinstance(sc, (int, float)) or not math.isfinite(sc)):
        raise ValueError(f"{label}.strength_clip must be a finite number")
    enabled = item.get("enabled", True)
    if type(enabled) is not bool:
        raise ValueError(f"{label}.enabled must be true or false")
    out = {"name": cleaned, "strength_model": float(sm), "enabled": enabled}
    if sc is not None:
        out["strength_clip"] = float(sc)
    return out


def active_lora_overrides(overrides):
    """Return enabled LoRA overrides with at least one non-zero strength."""
    active = []
    for item in overrides or ():
        if not isinstance(item, dict) or not item.get("enabled", True):
            continue
        sm = float(item.get("strength_model", 1.0))
        sc = item.get("strength_clip")
        sc_val = None if sc is None else float(sc)
        if sm == 0.0 and (sc_val is None or sc_val == 0.0):
            continue
        entry = {"name": item["name"], "strength_model": sm, "enabled": True}
        if sc_val is not None:
            entry["strength_clip"] = sc_val
        active.append(entry)
    return active


def _lora_overrides(raw, n, requires=()):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise _error(f"box {n} lora_overrides must be a list")
    if not raw:
        return []
    if CLIP_LORAS_FEATURE not in requires:
        raise _error(f"box {n} lora_overrides requires {CLIP_LORAS_FEATURE}")
    result = []
    for index, item in enumerate(raw):
        try:
            result.append(normalize_lora_override(item, f"box {n} lora_overrides[{index}]"))
        except ValueError as err:
            raise _error(str(err)) from None
    return result


def _bridge_camera(raw, index):
    if raw is None:
        return None
    n = index + 1
    if not isinstance(raw, dict):
        raise BridgeError(index, f"bridge {n} camera must be an object")
    extra = sorted(set(raw) - BRIDGE_CAMERA_KEYS)
    if extra:
        raise BridgeError(index, f"bridge {n} camera has unknown key(s): {', '.join(extra)}")
    out = {}
    for key in ("movement_id", "variant_id", "movement", "direction", "speed", "amplitude"):
        if key in raw and raw[key] is not None:
            if not isinstance(raw[key], str):
                raise BridgeError(index, f"bridge {n} camera.{key} must be text")
            out[key] = raw[key].strip()
    for key in ("secondary_movement_id", "secondary_variant_id", "secondary_movement", "secondary_direction"):
        if key in raw and raw[key] is not None:
            if not isinstance(raw[key], str):
                raise BridgeError(index, f"bridge {n} camera.{key} must be text")
            val = raw[key].strip()
            if val:
                out[key] = val
    if out.get("speed", "") not in BRIDGE_CAMERA_SPEEDS:
        raise BridgeError(index, f"bridge {n} camera.speed must be slow, normal or fast")
    if out.get("amplitude", "") not in BRIDGE_CAMERA_AMPLITUDES:
        raise BridgeError(index, f"bridge {n} camera.amplitude must be small, normal or large")
    movement_id = out.get("movement_id") or ""
    variant_id = out.get("variant_id") or ""
    if variant_id and not movement_id:
        raise BridgeError(index, f"bridge {n} camera.variant_id requires camera.movement_id")
    sec_move_id = out.get("secondary_movement_id") or ""
    sec_var_id = out.get("secondary_variant_id") or ""
    sec_move = out.get("secondary_movement") or ""
    sec_dir = out.get("secondary_direction") or ""
    has_secondary = bool(sec_move_id or sec_var_id or sec_move or sec_dir)
    if sec_var_id and not sec_move_id:
        raise BridgeError(index, f"bridge {n} camera.secondary_variant_id requires camera.secondary_movement_id")
    if sec_dir and not (sec_move or sec_move_id):
        raise BridgeError(
            index,
            f"bridge {n} camera.secondary_direction requires camera.secondary_movement or camera.secondary_movement_id",
        )
    if has_secondary and not (out.get("movement") or movement_id):
        raise BridgeError(index, f"bridge {n} camera secondary movement requires a primary movement")
    movements = None
    if movement_id or sec_move_id:
        from . import camera_catalog
        movements = camera_catalog.load_camera_catalog().get("movements", [])
    if movement_id:
        move = next((m for m in movements if m.get("id") == movement_id), None)
        if move is None:
            raise BridgeError(index, f"bridge {n} camera.movement_id {movement_id!r} is not in the camera catalog")
        variants = move.get("variants") or []
        chosen_variant = None
        if variant_id:
            chosen_variant = next((v for v in variants if v.get("id") == variant_id), None)
            if chosen_variant is None:
                raise BridgeError(
                    index,
                    f"bridge {n} camera.variant_id {variant_id!r} does not belong to movement {movement_id!r}",
                )
        elif move.get("defaultVariant"):
            chosen_variant = next((v for v in variants if v.get("id") == move["defaultVariant"]), None)
        if chosen_variant is None and variants:
            chosen_variant = variants[0]
        cues = (chosen_variant or {}).get("cues") or {}
        if not out.get("movement"):
            out["movement"] = str(cues.get("camera_movement") or move.get("label") or "").strip()
        if not out.get("direction") and cues.get("camera_direction"):
            out["direction"] = str(cues["camera_direction"]).strip()
    if not out.get("movement"):
        raise BridgeError(index, f"bridge {n} camera needs a nonempty movement")
    if sec_move_id:
        sec_move_obj = next((m for m in movements if m.get("id") == sec_move_id), None)
        if sec_move_obj is None:
            raise BridgeError(
                index,
                f"bridge {n} camera.secondary_movement_id {sec_move_id!r} is not in the camera catalog",
            )
        sec_variants = sec_move_obj.get("variants") or []
        chosen_sec = None
        if sec_var_id:
            chosen_sec = next((v for v in sec_variants if v.get("id") == sec_var_id), None)
            if chosen_sec is None:
                raise BridgeError(
                    index,
                    f"bridge {n} camera.secondary_variant_id {sec_var_id!r} does not belong to movement {sec_move_id!r}",
                )
        elif sec_move_obj.get("defaultVariant"):
            chosen_sec = next((v for v in sec_variants if v.get("id") == sec_move_obj["defaultVariant"]), None)
        if chosen_sec is None and sec_variants:
            chosen_sec = sec_variants[0]
        sec_cues = (chosen_sec or {}).get("cues") or {}
        if not out.get("secondary_movement"):
            out["secondary_movement"] = str(sec_cues.get("camera_movement") or sec_move_obj.get("label") or "").strip()
        if not out.get("secondary_direction") and sec_cues.get("camera_direction"):
            out["secondary_direction"] = str(sec_cues["camera_direction"]).strip()
    if out.get("secondary_movement_id") or out.get("secondary_movement"):
        from . import camera_catalog
        ok, reason = camera_catalog.can_combine_movements(
            {"movement_id": out.get("movement_id") or "", "movement": out.get("movement") or ""},
            {"movement_id": out.get("secondary_movement_id") or "", "movement": out.get("secondary_movement") or ""},
        )
        if not ok:
            raise BridgeError(index, f"bridge {n} camera secondary movement conflicts with primary: {reason}")
    return out


def _bridges(raw, parsed):
    if not isinstance(raw, list):
        raise BridgeError(0, "bridges must be a list")
    positions = {box.id: index for index, box in enumerate(parsed.boxes)}
    bridges, taken = [], {}
    for index, item in enumerate(raw):
        n = index + 1
        before = item.get("before") if isinstance(item, dict) else None
        if not isinstance(before, str) or not before:
            raise BridgeError(index, f"bridge {n} needs the id of the box it leads into, as before")
        if before not in positions:
            raise BridgeError(index, f"bridge {n} leads into box {before!r}, which this Timeline doesn't have")
        position = positions[before]
        previous = previous_index(parsed, position)
        if previous is None:
            raise BridgeError(index, f"bridge {n} leads into box 1, which has no box before it")
        if not is_fresh(parsed, position):
            raise BridgeError(index, f"bridge {n} leads into box {position + 1}, which continues box {position}: "
                                     "a bridge needs a box that starts with Cut or New scene")
        if before in taken:
            raise BridgeError(index, f"bridges {taken[before] + 1} and {n} both lead into box {position + 1}")
        mode = item.get("mode", "insert")
        if mode not in BRIDGE_MODES:
            raise BridgeError(index, f"bridge {n} mode must be insert, flf2va, edit or replace")
        bypass = item.get("bypass", False)
        if type(bypass) is not bool:
            raise BridgeError(index, f"bridge {n} bypass must be true or false")
        if mode == "replace":
            if layers.stacked(parsed, position):
                raise BridgeError(index, f"bridge {n} leads into box {position + 1}, which has several videos")
            if layers.stacked(parsed, previous):
                raise BridgeError(index, f"bridge {n} leads out of box {position}, which has several videos")
            if "frames" in item:
                raise BridgeError(index, f"bridge {n} replaces footage, so it has left and right coverage, not frames")
            left, right = item.get("left"), item.get("right")
            if type(left) is not int or type(right) is not int or left < 0 or right < 0:
                raise BridgeError(index, f"bridge {n} left and right must be whole numbers of frames")
            if left + right not in BRIDGE_FRAMES:
                raise BridgeError(index, f"bridge {n} replaces {left + right} frames; a replacement covers 12, 29 or 46")
            for key in ("review", "selected"):
                if key in item and not isinstance(item[key], str):
                    raise BridgeError(index, f"bridge {n} {key} must be text")
        elif mode == "edit":
            if "frames" in item:
                raise BridgeError(index, f"bridge {n} replaces footage in-place, so it has left and right coverage, not frames")
            left, right = item.get("left"), item.get("right")
            if type(left) is not int or type(right) is not int or left < 1 or right < 1:
                raise BridgeError(index, f"bridge {n} left and right must each be at least 1 frame")
            total = left + right
            if not BRIDGE_MIN_FRAMES <= total <= BRIDGE_MAX_FRAMES:
                raise BridgeError(
                    index,
                    f"bridge {n} replaces {total} frames; an edit bridge covers {BRIDGE_MIN_FRAMES} to {BRIDGE_MAX_FRAMES} frames",
                )
            seam_mode = item.get("seam_mode", "auto")
            if seam_mode not in BRIDGE_SEAM_MODES:
                raise BridgeError(index, f"bridge {n} seam_mode must be auto, motion_blur, rack_focus or foreground_pass")
            audio_mode = item.get("audio_mode", "keep_original")
            if audio_mode not in BRIDGE_AUDIO_MODES:
                raise BridgeError(index, f"bridge {n} audio_mode must be keep_original or regenerate")
            camera = _bridge_camera(item.get("camera"), index)
        elif mode == "flf2va":
            if "left" in item or "right" in item:
                raise BridgeError(index, f"bridge {n} inserts frames, so it has frames, not left or right")
            frames = item.get("frames")
            if type(frames) is not int or not BRIDGE_MIN_FRAMES <= frames <= BRIDGE_MAX_FRAMES:
                raise BridgeError(
                    index,
                    f"bridge {n} frames must be a whole number from {BRIDGE_MIN_FRAMES} to {BRIDGE_MAX_FRAMES}",
                )
            seam_mode = item.get("seam_mode", "auto")
            if seam_mode not in BRIDGE_SEAM_MODES:
                raise BridgeError(index, f"bridge {n} seam_mode must be auto, motion_blur, rack_focus or foreground_pass")
            if "audio_mode" in item and item["audio_mode"] is not None and item["audio_mode"] != "regenerate":
                raise BridgeError(index, f"bridge {n} flf2va audio_mode can only be regenerate")
            camera = _bridge_camera(item.get("camera"), index)
        else:  # mode == "insert"
            if "left" in item or "right" in item:
                raise BridgeError(index, f"bridge {n} inserts frames, so it has frames, not left or right")
            if "seam_mode" in item and item["seam_mode"] is not None:
                raise BridgeError(index, f"bridge {n} insert mode does not support seam_mode; use flf2va or edit")
            if "audio_mode" in item and item["audio_mode"] is not None and item["audio_mode"] != "regenerate":
                raise BridgeError(index, f"bridge {n} insert audio_mode can only be regenerate")
            frames = item.get("frames")
            if type(frames) is not int:
                raise BridgeError(index, f"bridge {n} frames must be 12, 29 or 46")
            if frames not in BRIDGE_FRAMES:
                raise BridgeError(index, f"bridge {n} has {frames} frames; a bridge has 12, 29 or 46")
            camera = _bridge_camera(item.get("camera"), index)
        seed = item.get("seed")
        if seed is None:
            seed = zlib.crc32(f"bridge:{before}".encode("utf-8"))
        elif isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= MAX_SEED:
            raise BridgeError(index, f"bridge {n} seed must be a whole number from 0 to {MAX_SEED}")
        prompt = item.get("prompt")
        if prompt is not None and not isinstance(prompt, str):
            raise BridgeError(index, f"bridge {n} prompt must be text")
        taken[before] = index
        if mode == "replace":
            bridges.append({"before": before, "mode": "replace", "left": left, "right": right, "seed": seed,
                            "prompt": prompt or "", **{key: item[key] for key in ("review", "selected") if key in item}})
        elif mode == "edit":
            entry = {
                "before": before, "mode": "edit", "left": left, "right": right, "seed": seed,
                "prompt": prompt or "", "seam_mode": seam_mode, "audio_mode": audio_mode,
            }
            if camera is not None:
                entry["camera"] = camera
            if "bypass" in item or bypass:
                entry["bypass"] = bypass
            bridges.append(entry)
        elif mode == "flf2va":
            entry = {
                "before": before, "mode": "flf2va", "frames": frames, "seed": seed,
                "prompt": prompt or "", "seam_mode": seam_mode,
            }
            if camera is not None:
                entry["camera"] = camera
            if "bypass" in item or bypass:
                entry["bypass"] = bypass
            bridges.append(entry)
        else:
            entry = {"before": before, "frames": frames, "seed": seed, "prompt": prompt or ""}
            if "mode" in item:
                entry["mode"] = "insert"
            if camera is not None:
                entry["camera"] = camera
            if "bypass" in item or bypass:
                entry["bypass"] = bypass
            bridges.append(entry)
    return bridges


def _exact(raw, n, box):
    value = raw.get("exact", False)
    if type(value) is not bool:
        raise _error(f"box {n} exact must be true or false")
    if value and box.frames < 1:
        raise _error(f"box {n} plays at least 1 frame")
    return value


def _imported(raw, n, box):
    value = raw.get("imported", False)
    if type(value) is not bool:
        raise _error(f"box {n} imported must be true or false")
    if value and box.frames < 1:
        raise _error(f"box {n} plays at least 1 frame")
    return value


def _trim_in(raw, n):
    value = raw.get("trim_in")
    if value is None:
        return 0
    if type(value) is not int or value < 0:
        raise _error(f"box {n} trim_in must be a nonnegative whole number")
    return value


def _trim_out(raw, n, trim_in):
    value = raw.get("trim_out")
    if value is None:
        return None
    if type(value) is not int or value < 1:
        raise _error(f"box {n} trim_out must be a positive whole number")
    if value <= trim_in:
        raise _error(f"box {n} trim_out ({value}) must be greater than trim_in ({trim_in})")
    return value


def _optional_nonempty_str(raw, key, n):
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise _error(f"box {n} {key} must be a nonempty string")
    return value


def _freeze(raw, n):
    value = raw.get("freeze")
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _error(f"box {n} freeze must be a JSON object")
    source_take = value.get("source_take")
    if not isinstance(source_take, str) or not source_take.strip():
        raise _error(f"box {n} freeze needs a nonempty source_take")
    source_frame = value.get("source_frame")
    if type(source_frame) is not int or source_frame < 0:
        raise _error(f"box {n} freeze source_frame must be a nonnegative whole number")
    frames = value.get("frames", FPS)
    if type(frames) is not int or frames < 1:
        raise _error(f"box {n} freeze frames must be a positive whole number")
    return {"source_take": source_take, "source_frame": source_frame, "frames": frames}


def _speed(raw, n):
    value = raw.get("speed")
    if value is None:
        return DEFAULT_CLIP_SPEED
    if type(value) is bool or not isinstance(value, (int, float)):
        raise _error(f"box {n} speed must be a number between {MIN_CLIP_SPEED} and {MAX_CLIP_SPEED}")
    speed = float(value)
    if not math.isfinite(speed) or speed < MIN_CLIP_SPEED or speed > MAX_CLIP_SPEED:
        raise _error(f"box {n} speed ({value}) must be between {MIN_CLIP_SPEED} and {MAX_CLIP_SPEED}")
    return speed


def _reverse(raw, n):
    value = raw.get("reverse")
    if value is None:
        return False
    if type(value) is not bool:
        raise _error(f"box {n} reverse must be true or false")
    return value


def _audio_pitch_preserve(raw, n):
    value = raw.get("audio_pitch_preserve")
    if value is None:
        return True
    if type(value) is not bool:
        raise _error(f"box {n} audio_pitch_preserve must be true or false")
    return value


def _disabled(raw, n):
    value = raw.get("disabled")
    if value is None:
        return False
    if type(value) is not bool:
        raise _error(f"box {n} disabled must be true or false")
    return value


def _crop_x(raw, n):
    value = raw.get("crop_x")
    if value is None:
        return 0.0
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _error(f"box {n} crop_x must be a number between -1.0 and 1.0")
    val = float(value)
    if not math.isfinite(val) or val < -1.0 or val > 1.0:
        raise _error(f"box {n} crop_x must be between -1.0 and 1.0, got {value!r}")
    return 0.0 if abs(val) < 1e-6 else round(val, 4)


def _color_grade(raw, n):
    from . import clip_edits

    value = raw.get("color_grade")
    if value is None:
        return None
    try:
        return clip_edits.normalize_color_grade(value, label=f"box {n} color_grade")
    except ValueError as err:
        raise _error(str(err)) from None


def _look_lut(raw):
    from . import clip_edits

    if raw is None:
        return None
    try:
        return clip_edits.normalize_look_lut(raw, label="look_lut")
    except ValueError as err:
        raise _error(str(err)) from None


def _markers(raw):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise _error("markers must be a list")
    result, seen = [], set()
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise _error(f"marker {index} must be a JSON object")
        marker_id = item.get("id")
        if not isinstance(marker_id, str) or not marker_id.strip():
            raise _error(f"marker {index} needs a nonempty id")
        if marker_id in seen:
            raise _error(f"duplicate marker id {marker_id!r}")
        seen.add(marker_id)
        frame = item.get("frame")
        if type(frame) is not int or frame < 0:
            raise _error(f"marker {marker_id!r} frame must be a nonnegative whole number")
        label = _text(item.get("label"), f"marker {marker_id!r} label")
        color = _text(item.get("color"), f"marker {marker_id!r} color") or "#4EA1F3"
        notes = _text(item.get("notes"), f"marker {marker_id!r} notes").strip()
        entry = {"id": marker_id, "frame": frame, "label": label, "color": color}
        if notes:
            entry["notes"] = notes
        result.append(entry)
    return result


def _memory_video_budget(timeline, index):
    has_video_mod = any(ref.get("kind") == "video" for ref in timeline.refmods)
    box = timeline.boxes[index]
    has_video_text = "video" in (timeline.prompt or "").lower() or "video" in (box.prompt or "").lower()
    if not has_video_mod and not has_video_text:
        return MAX_REF_VIDEOS
    slots = box_slots(timeline, index)
    return max(0, MAX_REF_VIDEOS - len(slots.video_inputs) - sum(ref["kind"] == "video" for ref in slots.refmods))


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
    if box.memory == "framepack":
        from . import framepack_memory
        final = framepack_memory.plan_sources(timeline, index)
        cache[key] = final
        return final
    if box.memory == "cast":
        from . import cast_memory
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
            source_retimed = clip_speed(timeline, source) != DEFAULT_CLIP_SPEED or clip_reverse(timeline, source)
            played = visible_frames(timeline, source) if source_retimed else played_frames(timeline, source)
            if item["frame"] >= played:
                # A remembered moment depends on its source; it never sets that box's length.
                raise _error(f"box {index + 1} remembers frame {item['frame']} of box {source + 1}, which plays "
                             f"{played} frames: choose a moment before frame {played}")
            if clip_disabled(timeline, source):
                continue
            result.append((source, item["frame"], item.get("label") or "visual continuity"))
    previous = active_same_scene_previous(timeline, index)
    budget = _memory_video_budget(timeline, index)
    if budget <= 0:
        final = []
    elif replays_previous(timeline, index):
        # A capped trailing replay of the preceding shot covers its individual moments.
        final = [(previous, 0, "the previous shot before this cut"),
                 *(item for item in result if box.memory == "selected" or item[0] != previous)][:budget]
    elif box.memory != "cast" and previous is not None and box.cut and not box.new_scene:
        before = (previous, max(0, played_frames(timeline, previous) - 5), "the moment before this cut")
        trimmed = result[:budget]
        prev_retimed = (
            box.memory == "selected"
            and (clip_speed(timeline, previous) != DEFAULT_CLIP_SPEED or clip_reverse(timeline, previous))
        )
        if prev_retimed or not any(item[:2] == before[:2] for item in trimmed):
            final = trimmed[:budget - 1] + [before]
        else:
            final = trimmed
    else:
        final = result[:budget]
    cache[key] = final
    return final


def replays_previous(timeline, index):
    """Whether cut box `index`'s memory starts with a replay of the preceding shot.

    Only applies to same-scene silent cuts (`scene`, `cast`, `selected`). Disabled for `off`,
    `scene_tail` (which explicitly requests only the trailing 5-frame moment), `new_scene` cuts
    (which must not pull the old scene), Cast cuts that cross locations or have zero remaining
    window budget, and when either side of the cut speaks (H3 copies lip movement onto the new shot)."""
    from . import dialogue
    box = timeline.boxes[index]
    previous = active_same_scene_previous(timeline, index)
    if not (previous is not None and box.cut
            and not box.new_scene
            and box.memory not in ("off", "scene_tail", "framepack")
            and not (dialogue.speaks(timeline, index) or dialogue.speaks(timeline, previous))):
        return False
    if box.memory == "cast":
        from . import cast_memory
        return cast_memory.allows_predecessor_continuity(timeline, index) and cast_memory.window_budget(timeline, index) > 0
    return True


def _scene_cut_anchor(timeline, index, scene_boxes, start, tail_xy):
    if len(scene_boxes) <= 1 or scene_maps._map(timeline, index) is None:
        return (start, 0, "scene establishing view")
    start_score = scene_maps.frustum_similarity(
        timeline, index, start, target_phase="opening", source_phase="opening"
    )
    candidates = []
    for cand in reversed(scene_boxes):
        near_cand = max(0, played_frames(timeline, cand) - 5)
        if (cand, near_cand) != tail_xy:
            score_end = scene_maps.frustum_similarity(
                timeline, index, cand, target_phase="opening", source_phase="end"
            )
            if score_end is not None:
                candidates.append((cand, near_cand, score_end))
        score_open = scene_maps.frustum_similarity(
            timeline, index, cand, target_phase="opening", source_phase="opening"
        )
        if score_open is not None and (cand, 0) != tail_xy:
            candidates.append((cand, 0, score_open))
    if not candidates:
        return (start, 0, "scene establishing view")
    best_score = max(item[2] for item in candidates)
    base_score = start_score if start_score is not None else 0.0
    if best_score >= 0.30 and best_score >= base_score + 0.15:
        for cand_box, cand_frame, score in candidates:
            if score >= best_score - 0.08:
                if (cand_box, cand_frame) == (start, 0):
                    return (start, 0, "scene establishing view")
                return (cand_box, cand_frame, "matching camera angle in the current scene")
    return (start, 0, "scene establishing view")


def scene_sources(timeline, index):
    """Same scene's windows for box `index`: on continuations, the immediate outgoing state first plus the scene's
    environment/lighting anchor; on cuts, a frustum-matched earlier view (or scene establishing view) plus the moment
    before this cut."""
    box = timeline.boxes[index]
    start, earlier = active_scene_span(timeline, index)
    if not earlier:
        return []
    before = earlier[-1]
    previous = played_frames(timeline, before)
    near_before = max(0, previous - 5)
    if not box.cut:
        outgoing = (before, near_before, "outgoing state of the current scene")
        anchor = (start, 0, "scene environment and lighting anchor")
        return [outgoing] if outgoing[:2] == anchor[:2] else [outgoing, anchor]
    tail = (before, near_before, "the moment before this cut")
    anchor = _scene_cut_anchor(timeline, index, earlier, start, tail[:2])
    return [tail] if anchor[:2] == tail[:2] else [anchor, tail]


def scene_tail_sources(timeline, index):
    """Latest state in the current scene: 5 frames before the preceding clip's end (avoids pulling outdated
    scene-start frame 0 after posture or blocking changes across a continuation chain)."""
    box = timeline.boxes[index]
    _, earlier = active_scene_span(timeline, index)
    if not earlier:
        return []
    before = earlier[-1]
    previous = played_frames(timeline, before)
    label = "the moment before this cut" if box.cut else "latest state of the current scene"
    return [(before, max(0, previous - 5), label)]


def _changes(value, n):
    if not isinstance(value, list):
        raise _error(f"box {n} plate changes must be a list")
    return value


def effective_plates(timeline, index, frame=0):
    if not timeline.plates:
        return {}
    cache = _cache(timeline)
    key = ("effective_plates", index, frame)
    cached = cache.get(key)
    if cached is not None:
        return cached
    revisions = {p["id"]: p for p in timeline.plates}
    active = {}
    indices = track_indices(timeline, index)
    for i in indices[:indices.index(index) + 1]:
        box = timeline.boxes[i]
        for change in sorted(box.plate_changes, key=lambda c: c["frame"]):
            if change['slot'] in timeline.reference_replacements:
                continue
            if i == index and change["frame"] > frame:
                continue
            if change["revision"]:
                active[change["slot"]] = revisions[change["revision"]]
            else:
                active.pop(change["slot"], None)
    cache[key] = active
    return active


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


def _preview_target(value, n):
    if not isinstance(value, dict) or value.get('kind') not in ('first', 'last', 'shot'):
        raise _error(f"box {n} preview target must be first, last or a numbered shot")
    if value['kind'] == 'shot':
        if set(value) != {'kind', 'shot'} or type(value.get('shot')) is not int or value['shot'] < 1:
            raise _error(f"box {n} preview target needs a positive shot number")
        return dict(kind='first') if value['shot'] == 1 else dict(value)
    if set(value) != {'kind'}:
        raise _error(f"box {n} endpoint target must contain only kind")
    return dict(value)


def _previews(value, n):
    if not isinstance(value, list) or len(value) > LONG_MAX_FRAMES:
        raise _error(f"box {n} previews must be a list of at most {LONG_MAX_FRAMES} shots")
    shots, targets, previews = set(), {}, []
    for item in value:
        duplicate = False
        if not isinstance(item, dict):
            raise _error(f"box {n} previews must be objects")
        if 'target' in item:
            item['target'] = _preview_target(item['target'], n)
            key = (item['target']['kind'], item['target'].get('shot'))
        else:
            if type(item.get("shot")) is not int or item["shot"] < 1 or item["shot"] in shots:
                raise _error(f"box {n} previews need unique positive shot numbers")
            shots.add(item["shot"])
        if type(item.get("frame")) is not int or not 0 <= item["frame"] < LONG_MAX_FRAMES:
            raise _error(f"box {n} preview frame must be a whole number from 0 to {LONG_MAX_FRAMES - 1}")
        if item.get("guide"):
            preview_file(item["guide"])
        if 'still_continuity' in item and item['still_continuity'] != 'off':
            raise _error(f"box {n} preview still_continuity must be 'off'")
        if 'images' in item:
            if not isinstance(item['images'], list) or any(not isinstance(image, dict) for image in item['images']):
                raise _error(f"box {n} preview images must be a list of candidates")
            for image in item['images']:
                preview_file(image.get('file'))
        if 'target' in item:
            if key in targets and json.dumps(item, sort_keys=True) != json.dumps(targets[key], sort_keys=True):
                raise _error(f"box {n} previews need unique targets")
            duplicate = key in targets
            targets[key] = item
        if not duplicate:
            previews.append(item)
    return previews


def _shot_frames(prompt, carried, last):
    # Match promptShots: filter marker locations in dialogue, but retain original timestamp bodies.
    dialogue = list(re.finditer(r'<d>[\s\S]*?(?:</d>|$)', prompt))
    base = ['integrated_multimodal_description', 'overall_soundscape', 'non_diegetic_music']
    ref = ['subject_definitions', 'summary', 'retention_analysis', 'detailed_description', *base[1:]]
    headers = [m for m in re.finditer(r'^[ \t]*(' + '|'.join(dict.fromkeys(base + ref)) + r'):', prompt, re.MULTILINE)
               if not any(d.start() <= m.start() < d.end() for d in dialogue)]
    structured = [m[1] for m in headers] in (base, ref)
    start, end = 0, len(prompt)
    if structured:
        scene = next(i for i, m in enumerate(headers) if m[1] in ('detailed_description', base[0]))
        start, end = headers[scene].end(), headers[scene + 1].start()
    source = prompt[start:end]
    marked = source if structured else re.sub(r'<d>[\s\S]*?(?:</d>|$)', lambda m: ' ' * len(m[0]), source)
    flags = re.MULTILINE if structured else re.MULTILINE | re.IGNORECASE
    markers = [m for m in re.finditer(r'^[ \t]*\[Shot ([1-9]\d*)\](?=\s|$)', marked, flags)
               if not structured or not any(d.start() <= start + m.start() < d.end() for d in dialogue)]
    numbers = [int(m[1]) for m in markers]
    frames = {}
    for i, marker in enumerate(markers):
        shot = int(marker[1])
        if numbers.count(shot) != 1:
            continue
        body = source[marker.end():markers[i + 1].start() if i + 1 < len(markers) else len(source)].strip()
        match = re.match(r'At (\d+):(\d+)\.(\d+),', body, re.IGNORECASE)
        generated = math.floor((int(match[1]) * 60 + int(match[2]) + int(match[3]) / 1000) * FPS + .5) if match else 0
        frame = 0 if shot == 1 else max(0, generated - (carried - 1 if carried else 0)) if match else None
        if frame is not None and frame <= last:
            frames[shot] = frame
    return frames


def resolved_previews(timeline, index, context):
    """Active saved records; explicit targets own positions, legacy records keep their raw local frame."""
    saved_previews = timeline.boxes[index].previews
    if not saved_previews:
        return []
    cache = _cache(timeline)
    key = ("resolved_previews", index, context)
    cached = cache.get(key)
    if cached is not None:
        return cached
    if not any('target' in item for item in saved_previews):
        result = deepcopy(saved_previews)
        cache[key] = result
        return result
    frames, carried = box_length(timeline, index, context)
    last = frames - (0 if carried else 1)
    box = timeline.boxes[index]
    shot_prompt = (
        prompt_spec.compile_prompt_spec(box.prompt_spec, carry_ms=round(carried * 1000 / FPS))
        if box.prompt_spec is not None else box.prompt
    )
    shots = _shot_frames(shot_prompt, carried, last)
    result = []
    for saved in saved_previews:
        item = deepcopy(saved)
        target = item.get('target')
        if target is not None:
            target = item['target'] = _preview_target(target, index + 1)
            frame = 0 if target['kind'] == 'first' else last if target['kind'] == 'last' else shots.get(target['shot'])
            if frame is None:
                continue
            item['frame'] = frame
        result.append(item)
    if last == 0 and any(p.get('target', {}).get('kind') == 'first' and p.get('guide') for p in result):
        result = [p for p in result if p.get('target', {}).get('kind') != 'last']
    cache[key] = result
    return result


def accepted_endpoints(timeline, index, context):
    """Accepted PNGs at delivered endpoints; continuous and looped clips ignore their own Last guide."""
    frames, carried = box_length(timeline, index, context)
    after = continuing_follower(timeline, index)
    looping = is_loop_closing(timeline, index)
    positions = {'first': 0}
    if after is None and not looping:
        positions['last'] = frames - (0 if carried else 1)
    result = {}
    for item in resolved_previews(timeline, index, context):
        if item.get('guide'):
            for key, frame in positions.items():
                if item['frame'] == frame:
                    if key in result and result[key] != item['guide']:
                        raise _error(f"box {index + 1} has conflicting guides at its {key} endpoint")
                    result[key] = item['guide']
    if after is not None:
        for item in resolved_previews(timeline, after, context):
            if item['frame'] == 0 and item.get('guide'):
                if 'last' in result and result['last'] != item['guide']:
                    raise _error(f"box {after + 1} has conflicting guides at its first endpoint")
                result['last'] = item['guide']
    return result


def preview_file(image):
    """Only our immutable generated PNG assets can be loaded from timeline JSON."""
    if (not isinstance(image, dict) or image.get("type") != "output"
            or image.get("subfolder") != "h3_previews"
            or not re.fullmatch(r"[A-Za-z0-9_-]+\.png", str(image.get("filename", "")))):
        raise _error("a preview guide must be a generated PNG in output/h3_previews")
    if "visible_text" in image or "text_contract" in image:
        if (not isinstance(image.get("visible_text"), list)
                or any(not isinstance(text, str) for text in image["visible_text"])
                or not isinstance(image.get("text_contract"), str)
                or not re.fullmatch(r"[a-f0-9]{64}", image["text_contract"])):
            raise _error("a lettering image needs visible_text strings and a SHA-256 text_contract")
    return "h3_previews/" + image["filename"]


def frame_movie_time(timeline, index, frame, context):
    frames, carried = box_length(timeline, index, context)
    if type(frame) is not int or not 0 <= frame < frames + int(bool(carried)):
        raise _error(f"box {index + 1} preview frame is past its end")
    return base_start(timeline, index) + (frame - int(bool(carried))) / FPS


def frame_text(timeline, index, frame, context):
    if timeline.text_lanes:
        at=frame_movie_time(timeline,index,frame,context)
        parts=[timed_text.anchor_metadata(lane['attachment'],timeline.audio_clips,at,placements=_base_resolved_audio(timeline)) for lane in timeline.text_lanes]
        visible=[text for part in parts for text in part['visible_text']]
        return dict(visible_text=visible,text_contract=hashlib.sha256(json.dumps(parts,sort_keys=True).encode()).hexdigest())
    return timed_text.anchor_metadata(timeline.timed_text, timeline.audio_clips,
                                      frame_movie_time(timeline, index, frame, context), placements=_base_resolved_audio(timeline))


def frame_guides(timeline, index, context):
    """Generated-frame positions; local frame 0 is the shared boundary on continuing boxes."""
    frames, carried = box_length(timeline, index, context)
    end = frames + carried - 1
    after = continuing_follower(timeline, index)
    looping = is_loop_closing(timeline, index)
    guides = {}
    for item in resolved_previews(timeline, index, context):
        if not item.get("guide"):
            continue
        frame = item["frame"] + (carried - 1 if carried else 0)
        if frame >= frames + carried:
            raise _error(f"box {index + 1} has a saved guide past its end: move that guide earlier or remove it")
        # When the next connected clip continues this clip, or this last clip loops to start, this clip's own
        # last-frame guide is preserved on disk but ignored at render.
        if (after is not None or looping) and frame == end and not (carried == 0 and frame == 0):
            continue
        timed_text.check_anchor(item["guide"], frame_text(timeline, index, item["frame"], context),
                                f"box {index + 1} guide")
        if frame in guides and guides[frame] != item["guide"]:
            raise _error(f"box {index + 1} has two different preview guides at frame {item['frame']}")
        guides[frame] = item["guide"]
    if after is not None:
        for item in resolved_previews(timeline, after, context):
            if item["frame"] == 0 and item.get("guide"):
                timed_text.check_anchor(item["guide"], frame_text(timeline, after, 0, context),
                                        f"box {after + 1} guide")
                if end in guides and guides[end] != item["guide"]:
                    raise _error(f"box {after + 1} has conflicting guides at its first endpoint")
                guides[end] = item["guide"]
    return sorted(guides.items())


def guide_chain(timeline, index, context=39):
    """Guide edits invalidate dependent continuations, stopping at a cut. Empty preserves old manifests."""
    cache = _cache(timeline)
    key = ("guide_chain", index, context)
    cached = cache.get(key)
    if cached is not None:
        return cached
    values = []
    for i in continuation_chain(timeline, index):
        own = []
        after = continuing_follower(timeline, i)
        looping = is_loop_closing(timeline, i)
        if any(p.get("guide") for p in timeline.boxes[i].previews):
            frames, carried = box_length(timeline, i, context)
            last_local = frames - (0 if carried else 1)
            own = [
                [p["frame"], p["guide"]]
                for p in resolved_previews(timeline, i, context)
                if p.get("guide") and not ((after is not None or looping) and p["frame"] == last_local and not (carried == 0 and last_local == 0))
            ]
        if after is not None and any(p.get("guide") for p in timeline.boxes[after].previews):
            own += [["end", p["guide"]] for p in resolved_previews(timeline, after, context)
                    if p["frame"] == 0 and p.get("guide")]
        if own:
            values.append([timeline.boxes[i].id, own])
    result = _digest(values) if values else ""
    cache[key] = result
    return result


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


def active_track_indices(timeline, index):
    """Ordered box indices on `index`'s track excluding clips where `clip_disabled` is true."""
    cache = _cache(timeline)
    if timeline.tracks is None:
        key = "active_all_indices"
    else:
        key = ("active_track_indices", timeline.placements[timeline.boxes[index].id]["track"])
    indices = cache.get(key)
    if indices is None:
        indices = [i for i in track_indices(timeline, index) if not clip_disabled(timeline, i)]
        cache[key] = indices
    return indices


def active_previous_index(timeline, index, adjacent=True):
    """Nearest earlier non-disabled box index on `index`'s track (requiring physical adjacency when `adjacent=True`)."""
    if adjacent:
        previous = previous_index(timeline, index, adjacent=True)
        return previous if previous is not None and not clip_disabled(timeline, previous) else None
    indices = track_indices(timeline, index)
    position = indices.index(index)
    for pos in range(position - 1, -1, -1):
        candidate = indices[pos]
        if not clip_disabled(timeline, candidate):
            return candidate
    return None


def active_same_scene_previous(timeline, index):
    """Nearest earlier non-disabled box index on `index`'s track within the same scene (not crossing a `new_scene` cut)."""
    box = timeline.boxes[index]
    if box.cut and box.new_scene:
        return None
    indices = track_indices(timeline, index)
    position = indices.index(index)
    for pos in range(position - 1, -1, -1):
        candidate = indices[pos]
        if not clip_disabled(timeline, candidate):
            return candidate
        cand_box = timeline.boxes[candidate]
        if cand_box.cut and cand_box.new_scene:
            return None
    return None


def active_scene_span(timeline, index):
    """Return `(scene_start_index, earlier_active_indices)` for box `index` on its track.

    Preserves `new_scene` and `plate_changes` boundaries even when the boundary clip is disabled,
    then filters out disabled clips so the first active clip in the scene becomes the establishing anchor.
    """
    indices = track_indices(timeline, index)
    pos = indices.index(index)
    upto = indices[:pos + 1]
    boundary_pos = max(
        p
        for p, i in enumerate(upto)
        if p == 0 or (timeline.boxes[i].cut and timeline.boxes[i].new_scene) or timeline.boxes[i].plate_changes
    )
    earlier = [i for i in upto[boundary_pos:pos] if not clip_disabled(timeline, i)]
    start = earlier[0] if earlier else index
    return start, earlier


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
    if layers.stacked(timeline, index):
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


def total_timeline_frames(timeline):
    """Total visible movie frames before any loop wrap-frame trim."""
    if not timeline.boxes:
        return 0
    if timeline.tracks is not None or has_disabled_clips(timeline):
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
    if clip_reverse(timeline, last_idx):
        return False
    if clip_disabled(timeline, last_idx):
        return False
    if visible_frames(timeline, last_idx) < 1:
        return False
    return total_timeline_frames(timeline) > 1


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


def clip_speed(timeline, index):
    """Effective constant playback speed for box `index` (1.0 for freeze clips or unset)."""
    freeze = timeline.freeze[index] if index < len(getattr(timeline, "freeze", ())) else None
    if isinstance(freeze, dict):
        return DEFAULT_CLIP_SPEED
    speeds = getattr(timeline, "speed", ())
    if index < len(speeds) and speeds[index] is not None:
        return float(speeds[index])
    return DEFAULT_CLIP_SPEED


def clip_reverse(timeline, index):
    """Effective reverse flag for box `index` (False for freeze clips or unset)."""
    freeze = timeline.freeze[index] if index < len(getattr(timeline, "freeze", ())) else None
    if isinstance(freeze, dict):
        return False
    reverses = getattr(timeline, "reverse", ())
    return bool(reverses[index]) if index < len(reverses) else False


def clip_audio_pitch_preserve(timeline, index):
    """Whether box `index` preserves audio pitch when retimed (default True)."""
    flags = getattr(timeline, "audio_pitch_preserve", ())
    if index < len(flags) and flags[index] is not None:
        return bool(flags[index])
    return True


def clip_disabled(timeline, index):
    """Whether box `index` is non-destructively disabled (False when unset)."""
    flags = getattr(timeline, "disabled", ())
    return bool(flags[index]) if 0 <= index < len(flags) else False


def clip_crop_x(timeline, index):
    """Normalized horizontal pan anchor in [-1.0, 1.0] for box `index` (0.0 when unset)."""
    values = getattr(timeline, "crop_x", ())
    if 0 <= index < len(values) and values[index] is not None:
        return float(values[index])
    return 0.0


def _generative_extend(raw, n):
    spec = raw.get("generative_extend") if isinstance(raw, dict) else None
    if spec is None:
        return None
    if not isinstance(spec, dict):
        raise _error(f"box {n} generative_extend must be an object")
    direction = spec.get("direction")
    if direction not in ("head", "tail"):
        raise _error(f"box {n} generative_extend.direction must be 'head' or 'tail'")
    gen_new = spec.get("generated_new_frames")
    if type(gen_new) is not int or gen_new < 1:
        raise _error(f"box {n} generative_extend.generated_new_frames must be a positive integer")
    return deepcopy(spec)


def box_generative_extend(timeline, index):
    """Return pending `generative_extend` spec dict for box `index`, or None."""
    specs = getattr(timeline, "generative_extend", ())
    if 0 <= index < len(specs) and isinstance(specs[index], dict):
        return specs[index]
    return None


def has_disabled_clips(timeline):
    """Whether any box in `timeline` is non-destructively disabled."""
    return any(getattr(timeline, "disabled", ()) or ())


def clip_color_grade(timeline, index):
    """Return normalized per-clip `color_grade` dict for box `index`, or None."""
    grades = getattr(timeline, "color_grade", ())
    if 0 <= index < len(grades) and isinstance(grades[index], dict):
        return grades[index]
    return None


def timeline_look_lut(timeline):
    """Return normalized sequence-level `look_lut` dict on `timeline`, or None."""
    lut = getattr(timeline, "look_lut", None)
    return lut if isinstance(lut, dict) else None


def has_active_color_grades(timeline):
    """Return True when any clip has an active `color_grade` or the sequence has an active `look_lut`."""
    from . import clip_edits

    if clip_edits.is_look_lut_active(timeline_look_lut(timeline)):
        return True
    return any(
        clip_edits.is_color_grade_active(grade)
        for grade in (getattr(timeline, "color_grade", ()) or ())
    )


def _resolve_take_box_index(timeline, take_id, manifest=None, *, box_id_to_index=None, created_to_index=None):
    """Map a `source_take` / `freeze.source_take` identifier to a box index in `timeline`, or None."""
    if not isinstance(take_id, str) or not take_id:
        return None
    if created_to_index is not None and take_id in created_to_index:
        return created_to_index[take_id]
    if box_id_to_index is not None and take_id in box_id_to_index:
        return box_id_to_index[take_id]
    if manifest and created_to_index is None:
        id_map = box_id_to_index if box_id_to_index is not None else {b.id: i for i, b in enumerate(timeline.boxes)}
        for entry in (manifest.get("segments") or ()):
            if not isinstance(entry, dict) or entry.get("created") != take_id:
                continue
            box_id = (entry.get("timeline") or {}).get("box") or entry.get("box")
            if isinstance(box_id, str) and box_id in id_map:
                return id_map[box_id]
            elif not box_id:
                idx = entry.get("index")
                if isinstance(idx, int) and 1 <= idx <= len(timeline.boxes):
                    return idx - 1
    return None


def _compute_required_boxes(timeline, *, manifest=None, extra_indices=()):
    """Compute `(required_indices, disabled_prereq_reasons)` via transitive dependency closure from enabled clips."""
    count = len(timeline.boxes)
    if count == 0:
        return set(), {}
    extra = {i for i in (extra_indices or ()) if isinstance(i, int) and 0 <= i < count}
    if not has_disabled_clips(timeline):
        return set(range(count)), {}

    enabled = [i for i in range(count) if not clip_disabled(timeline, i)]
    seeds = list(dict.fromkeys([*enabled, *sorted(extra)]))
    required = set(seeds)
    prereq_reasons = {}
    worklist = list(seeds)

    box_id_to_index = {b.id: i for i, b in enumerate(timeline.boxes)}
    created_to_index = {}
    if isinstance(manifest, dict):
        for entry in (manifest.get("segments") or ()):
            if not isinstance(entry, dict):
                continue
            created = entry.get("created")
            if not isinstance(created, str) or not created or created in created_to_index:
                continue
            box_id = (entry.get("timeline") or {}).get("box") or entry.get("box")
            if isinstance(box_id, str) and box_id in box_id_to_index:
                created_to_index[created] = box_id_to_index[box_id]
            elif not box_id:
                idx = entry.get("index")
                if isinstance(idx, int) and 1 <= idx <= count:
                    created_to_index[created] = idx - 1

    first_idx = first_clip_index(timeline)
    source_takes = getattr(timeline, "source_take", None) or ()
    audio_source_takes = getattr(timeline, "audio_source_take", None) or ()
    freezes = getattr(timeline, "freeze", None) or ()
    timeline_layers = getattr(timeline, "layers", None) or {}

    def _add_dep(dep_idx, reason):
        if dep_idx is None or not (0 <= dep_idx < count):
            return
        if clip_disabled(timeline, dep_idx) and dep_idx not in extra and dep_idx not in prereq_reasons:
            prereq_reasons[dep_idx] = reason
        if dep_idx not in required:
            required.add(dep_idx)
            worklist.append(dep_idx)

    while worklist:
        idx = worklist.pop(0)
        clip_num = idx + 1

        # 1. `cut: false` continuation dependency
        if not is_fresh(timeline, idx):
            prev_idx = previous_index(timeline, idx)
            if prev_idx is not None and prev_idx != idx:
                _add_dep(prev_idx, f"Required as continuation prerequisite for Clip {clip_num}.")

        # 2. Visual memory dependencies (box and any layers on an enabled clip)
        try:
            mem_sources = memory_sources(timeline, idx)
        except ValueError:
            mem_sources = []
        for src_idx, _, _ in mem_sources:
            if src_idx != idx:
                _add_dep(src_idx, f"Required as visual memory source for Clip {clip_num}.")

        if not clip_disabled(timeline, idx):
            box_id = timeline.boxes[idx].id
            for layer_item in timeline_layers.get(box_id, ()):
                if isinstance(layer_item, dict) and layer_item.get("memory", "off") != "off":
                    try:
                        layer_mem = memory_sources(layers.view(timeline, idx, layer_item), idx)
                    except (ValueError, Exception):
                        layer_mem = []
                    for src_idx, _, _ in layer_mem:
                        if src_idx != idx:
                            _add_dep(src_idx, f"Required as visual memory source for Clip {clip_num}.")

        # 3. `loop_to_start` first-clip closure
        if first_idx is not None and first_idx != idx and is_loop_closing(timeline, idx):
            _add_dep(first_idx, f"Required for loop-to-start closure of Clip {clip_num}.")

        # 4. `source_take`, `audio_source_take`, and `freeze` base resolution
        freeze_spec = freezes[idx] if idx < len(freezes) else None
        if isinstance(freeze_spec, dict):
            base_idx = _resolve_take_box_index(
                timeline, freeze_spec.get("source_take"), manifest,
                box_id_to_index=box_id_to_index, created_to_index=created_to_index,
            )
            if base_idx is not None and base_idx != idx:
                _add_dep(base_idx, f"Required as freeze base for Clip {clip_num}.")

        src_take = source_takes[idx] if idx < len(source_takes) else None
        if src_take is not None:
            base_idx = _resolve_take_box_index(
                timeline, src_take, manifest,
                box_id_to_index=box_id_to_index, created_to_index=created_to_index,
            )
            if base_idx is not None and base_idx != idx:
                _add_dep(base_idx, f"Required as source_take base for Clip {clip_num}.")

        audio_src_take = audio_source_takes[idx] if idx < len(audio_source_takes) else None
        if audio_src_take is not None:
            base_idx = _resolve_take_box_index(
                timeline, audio_src_take, manifest,
                box_id_to_index=box_id_to_index, created_to_index=created_to_index,
            )
            if base_idx is not None and base_idx != idx:
                _add_dep(base_idx, f"Required as audio_source_take base for Clip {clip_num}.")

    return required, prereq_reasons


def disabled_prerequisite_reasons(timeline, *, manifest=None, extra_indices=()):
    """Map `{box_index: reason}` for disabled clips transitively required by enabled clips."""
    _, reasons = _compute_required_boxes(timeline, manifest=manifest, extra_indices=extra_indices)
    return reasons


def required_box_indices(timeline, *, manifest=None, extra_indices=()):
    """Set of box indices required for rendering: all enabled clips plus transitive disabled prerequisites."""
    required, _ = _compute_required_boxes(timeline, manifest=manifest, extra_indices=extra_indices)
    return required


def retimed_frames(trimmed_frames, speed):
    """Output frame count for `trimmed_frames` played at constant `speed` (half-up rounding matching JS Math.floor(x + 0.5))."""
    if trimmed_frames <= 0:
        return 0
    rate = float(speed)
    if rate == 1.0:
        return int(trimmed_frames)
    return max(1, math.floor(trimmed_frames / rate + 0.5))


def retimed_window_span(delivered, speed):
    """Source-frame span covered by `delivered` visible frames at `speed`."""
    return max(1, int(math.floor(max(0, int(delivered) - 1) * float(speed))) + 1)


TAIL_MEMORY_LABELS = (
    "the moment before this cut",
    "latest state of the current scene",
    "outgoing state of the current scene",
    "matching camera angle in the current scene",
)
_TAIL_MEMORY_LABEL_PREFIXES = (
    "showing ",
    "earlier landmark showing ",
)


def is_tail_memory_label(label):
    """True when `label` identifies a source-tail visual memory moment (`played - 5`)."""
    return label in TAIL_MEMORY_LABELS or (
        isinstance(label, str) and label.startswith(_TAIL_MEMORY_LABEL_PREFIXES)
    )


def map_retimed_playback_frame(vis_offset, trim_in, trim_end, speed, reverse, *, delivered=1, closing=False):
    """Map a visible-playback offset (or closing moment) into trimmed source coordinates `[trim_in, max(trim_in, trim_end - span)]`."""
    trim_in_i = int(trim_in)
    trim_end_i = int(trim_end)
    trimmed_frames = max(1, trim_end_i - trim_in_i)
    vis_frames = max(1, retimed_frames(trimmed_frames, speed))
    span = retimed_window_span(delivered, speed)
    upper = max(trim_in_i, trim_end_i - span)
    if closing:
        return trim_in_i if reverse else upper
    clamped_vis = max(0, min(int(vis_offset), max(0, vis_frames - int(delivered))))
    rate = float(speed)
    scaled = clamped_vis if rate == float(DEFAULT_CLIP_SPEED) else math.floor(clamped_vis * rate + 0.5)
    if reverse:
        mapped = trim_end_i - scaled - span
    else:
        mapped = trim_in_i + scaled
    return max(trim_in_i, min(mapped, upper))


def visible_frames(timeline, index):
    """The frames box `index` visibly plays after non-destructive trim_in/trim_out, speed retiming, or freeze hold."""
    freeze = timeline.freeze[index] if index < len(timeline.freeze) else None
    rendered = (freeze["frames"] if isinstance(freeze, dict) and type(freeze.get("frames")) is int
                else played_frames(timeline, index))
    trim_in = timeline.trim_in[index] if index < len(timeline.trim_in) else 0
    trim_out = timeline.trim_out[index] if index < len(timeline.trim_out) else None
    end = rendered if trim_out is None else min(rendered, trim_out)
    trimmed = max(0, end - trim_in)
    if isinstance(freeze, dict):
        return trimmed
    return retimed_frames(trimmed, clip_speed(timeline, index))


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


def assemble_prompt(timeline, index, context=0):
    cache = _cache(timeline)
    key = ("assemble_prompt", index, context)
    cached = cache.get(key)
    if cached is not None:
        return cached
    inactive = [clip["slot"] for clip in timeline.audio_clips if clip not in active_audio_clips(timeline, index)]
    from . import reference_assets
    box = timeline.boxes[index]
    if box.prompt_spec is not None:
        carry_ms = 0 if (not context or is_fresh(timeline, index)) else round(context * 1000 / FPS)
        box_prompt = prompt_spec.compile_prompt_spec(box.prompt_spec, carry_ms=carry_ms)
    else:
        box_prompt = box.prompt
    prompt = join_prompts(*(without_disabled_refs(part.strip(), timeline.disabled_refs + inactive)
                            for part in (timeline.prompt, box_prompt)))
    prompt = join_prompts(prompt, reference_assets.native_prompt(timeline, index))
    result = scene_maps.insert(prompt, scene_maps.video_parts(timeline, index))
    cache[key] = result
    return result


_DIALOGUE_TAG_RE = re.compile(r"<d>.*?</d>", re.DOTALL | re.IGNORECASE)
_SHOT_ONE_LINE_RE = re.compile(
    r"(?m)^[ \t]*(?:(?:detailed_description|integrated_multimodal_description):[ \t]*)?(\[Shot 1\])(?=\s|$)"
)
_VISUAL_SECTION_HEADER_RE = re.compile(
    r"(?m)^[ \t]*(?:detailed_description|integrated_multimodal_description):[ \t]*"
)
_VISUAL_SECTION_LINE_RE = re.compile(r"(?:detailed_description|integrated_multimodal_description):[ \t]*")
_PREAMBLE_SECTION_HEADER_RE = re.compile(r"^(?:subject_definitions|summary|retention_analysis):(?:\s|$)")
_ALIGNMENT_LINE_PREFIXES = ("For the target video,", "How the reference pictures align")


def split_trigger_words(value) -> list[str]:
    """Split comma/double-comma trigger words outside parentheses, trim, and deduplicate case-insensitively."""
    if not value or not isinstance(value, str):
        return []
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    escaped = False
    for ch in value:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\":
            buf.append(ch)
            escaped = True
            continue
        if ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")" and depth > 0:
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(buf))
            buf.clear()
        else:
            buf.append(ch)
    parts.append("".join(buf))
    seen: set[str] = set()
    result: list[str] = []
    for raw in parts:
        token = re.sub(r"\s+", " ", raw.strip())
        if not token:
            continue
        key = token.casefold()
        if key not in seen:
            seen.add(key)
            result.append(token)
    return result


def normalize_trigger_words(value) -> str:
    """Canonical comma-space-separated trigger words string (empty string when none)."""
    return ", ".join(split_trigger_words(value))


def _missing_triggers(line: str, triggers: list[str]) -> list[str]:
    missing: list[str] = []
    for trigger in triggers:
        start_bound = r"(?<!\w)" if re.match(r"^\w", trigger) else ""
        end_bound = r"(?!\w)" if re.search(r"\w$", trigger) else ""
        pattern = f"{start_bound}{re.escape(trigger)}{end_bound}"
        if not re.search(pattern, line, re.IGNORECASE):
            missing.append(trigger)
    return missing


def _skip_header_blocks(prompt: str, masked: str, start: int, end: int) -> int:
    """Advance `start` past leading blank lines, alignment paragraphs, and preamble/visual section headers."""
    pos = start
    while pos < end:
        ws = re.match(r"[ \t\r\n]*", masked[pos:end])
        pos += ws.end()
        if pos >= end:
            return end
        nl = prompt.find("\n", pos, end)
        line_end = end if nl == -1 else nl
        line = prompt[pos:line_end].strip()
        if line.startswith(_ALIGNMENT_LINE_PREFIXES) or _PREAMBLE_SECTION_HEADER_RE.match(line):
            para_break = re.search(r"\r?\n[ \t]*\r?\n", masked[pos:end])
            if para_break is None:
                return end
            pos += para_break.end()
            continue
        vis = _VISUAL_SECTION_LINE_RE.match(masked, pos, end)
        if vis is not None:
            pos = vis.end()
            continue
        break
    return pos


def inject_trigger_words(prompt: str, trigger_words) -> str:
    """Inject normalized trigger words onto the style line before `[Shot 1]`, or right after `[Shot 1] ` when none exists."""
    if not prompt:
        return prompt
    triggers = split_trigger_words(trigger_words)
    if not triggers:
        return prompt
    masked = _DIALOGUE_TAG_RE.sub(lambda m: " " * len(m.group(0)), prompt)
    shot_one = _SHOT_ONE_LINE_RE.search(masked)
    if shot_one is not None:
        shot_start = shot_one.start(1)
        visual_headers = list(_VISUAL_SECTION_HEADER_RE.finditer(masked, 0, shot_start))
        region_start = visual_headers[-1].end() if visual_headers else 0
        style_start = _skip_header_blocks(prompt, masked, region_start, shot_start)
        if style_start < shot_start:
            nl = prompt.find("\n", style_start, shot_start)
            line_end = shot_start if nl == -1 else nl
            if line_end > style_start and prompt[line_end - 1] == "\r":
                line_end -= 1
            line_text = prompt[style_start:line_end]
            missing = _missing_triggers(line_text, triggers)
            if not missing:
                return prompt
            indent = len(line_text) - len(line_text.lstrip(" \t"))
            insert_at = style_start + indent
            return prompt[:insert_at] + ", ".join(missing) + ", " + prompt[insert_at:]
        tag_end = shot_one.end(1)
        raw_nl = prompt.find("\n", tag_end)
        line_end = len(prompt) if raw_nl == -1 else raw_nl
        if line_end > tag_end and prompt[line_end - 1] == "\r":
            line_end -= 1
        rest = prompt[tag_end:line_end]
        missing = _missing_triggers(rest, triggers)
        if not missing:
            return prompt
        prefix = ", ".join(missing)
        trimmed_rest = rest.lstrip(" \t")
        if trimmed_rest:
            return prompt[:tag_end] + " " + prefix + ", " + trimmed_rest + prompt[line_end:]
        return prompt[:tag_end] + " " + prefix + prompt[line_end:]

    body_start = _skip_header_blocks(prompt, masked, 0, len(prompt))
    if body_start >= len(prompt):
        ws = re.match(r"[ \t\r\n]*", prompt)
        body_start = ws.end()
        if body_start >= len(prompt):
            return prompt
    raw_nl = prompt.find("\n", body_start)
    line_end = len(prompt) if raw_nl == -1 else raw_nl
    if line_end > body_start and prompt[line_end - 1] == "\r":
        line_end -= 1
    line_text = prompt[body_start:line_end]
    missing = _missing_triggers(line_text, triggers)
    if not missing:
        return prompt
    indent = len(line_text) - len(line_text.lstrip(" \t"))
    insert_at = body_start + indent
    return prompt[:insert_at] + ", ".join(missing) + ", " + prompt[insert_at:]


def join_prompts(shared, prompt):
    """Shared direction sits at clip-header scope (before [Shot 1]) inside a structured prompt, governing all shots."""
    if shared and (prompt.startswith(("integrated_multimodal_description:", "subject_definitions:",
                                      "summary:", "retention_analysis:", "detailed_description:",
                                      "For the target video,", "How the reference pictures align"))
                   and "\noverall_soundscape:" in prompt and "\nnon_diegetic_music:" in prompt):
        shot_one = re.search(r"(?m)(?:^|:)[ \t]*(\[Shot 1\])(?=\s|$)", prompt)
        if shot_one:
            return prompt[:shot_one.start(1)] + shared + "\n" + prompt[shot_one.start(1):]
    return "\n\n".join(part for part in (shared, prompt) if part)


def without_disabled_refs(text, disabled):
    return MENTION.sub(lambda match: ("the described sound" if match.group(1).lower() in ("audio", "video_audio") else "the described subject")
                       if reference_disabled(f"{match.group(1).lower()}{int(match.group(2))}", disabled) else match.group(0), text)


def mentions(text, *, include_chunk=False):
    """Distinct mentions in order of appearance, as (kind, slot) pairs such as ("image", "image3")."""
    if not include_chunk:
        found = []
        for match in MENTION.finditer(text):
            kind = match.group(1).lower()
            item = (kind, f"{kind}{int(match.group(2))}")
            if item not in found:
                found.append(item)
        return found
    events = [(match.start(), match.group(1).lower(), f"{match.group(1).lower()}{int(match.group(2))}")
              for match in MENTION.finditer(text)]
    events.extend((match.start(), "chunk", "chunk") for match in CHUNK_MENTION.finditer(text))
    events.sort(key=lambda entry: entry[0])
    found = []
    for _, kind, slot in events:
        item = (kind, slot)
        if item not in found:
            found.append(item)
    return found


def _strip_chunk_mention(text):
    stripped = CHUNK_MENTION.sub("", text)
    lines = []
    for line in stripped.splitlines():
        line = re.sub(r"[ \t]{2,}", " ", line)
        line = re.sub(r"[ \t]+([,;:.!?])", r"\1", line)
        lines.append(line.strip(" \t"))
    return "\n".join(lines)


def resolve_chunk_prompt(prompt: str, external_video_slots: list[str], loosen_ref: bool = False) -> tuple[str, dict[str, str]]:
    """Resolve `@chunk` and external `@videoN` mentions for a chunk patch prompt.

    When `loosen_ref=False` (default):
    - `@chunk` maps to `<Video 1>`, shifting external `@video1..2` to `<Video 2..3>`.
    - Using 3 external videos alongside `@chunk` raises a clear slot-cap `ValueError`.
    - When `external_video_slots` is empty, `@video1` silently aliases to `<Video 1>` (`@chunk`).

    When `loosen_ref=True`:
    - `@chunk` is omitted and no `<Video 1>` chunk reference is injected.
    - External `@video1..3` remain unshifted (`<Video 1..3>`), with no silent `@video1` alias.
    """
    text = str(prompt or "")
    connected = []
    for slot in (external_video_slots or ()):
        if not isinstance(slot, str):
            continue
        norm = slot.strip().lower()
        if not norm:
            continue
        if not re.fullmatch(r"video[1-9]\d*", norm):
            raise _error(f"invalid external video slot {slot!r}")
        if norm not in connected:
            connected.append(norm)
    connected.sort(key=slot_number)

    found = mentions(text)
    direct_videos = sorted({name for kind, name in found if kind == "video"}, key=slot_number)
    mentioned_video_audios = sorted([name for kind, name in found if kind == "video_audio"], key=slot_number)
    mentioned_videos = sorted(
        set(direct_videos + [name.replace("video_audio", "video") for name in mentioned_video_audios]),
        key=slot_number,
    )
    for name in mentioned_videos:
        if name not in VIDEO_SLOTS:
            raise _error(f"patch uses unsupported @{name}; video and video_audio slots run from 1 to {MAX_REF_VIDEOS}")

    if loosen_ref:
        rewritten = _strip_chunk_mention(text)
        used_external = [slot for slot in mentioned_videos if slot in connected]
        if len(used_external) > MAX_REF_VIDEOS:
            raise _error(
                f"chunk patch uses {len(used_external)} external videos; H3 takes at most {MAX_REF_VIDEOS}"
            )
        tags = {slot: f"<Video {num}>" for num, slot in enumerate(used_external, 1)}
        if tags:
            rewritten = MENTION.sub(
                lambda match: tags.get(f"{match.group(1).lower()}{int(match.group(2))}", match.group(0)),
                rewritten,
            )
            rewritten = re.sub(
                r"(?<![\w@])(video)(\d+)(?!\w)",
                lambda match: tags.get(f"{match.group(1).lower()}{int(match.group(2))}", match.group(0)),
                rewritten,
                flags=re.IGNORECASE,
            )
        return rewritten, tags

    tags = {"chunk": "<Video 1>"}
    can_alias_video1 = (
        not connected
        and "video1" in direct_videos
        and "video_audio1" not in mentioned_video_audios
    )
    if can_alias_video1:
        tags["video1"] = "<Video 1>"
        external_used = [slot for slot in mentioned_videos if slot != "video1"]
    else:
        external_used = list(mentioned_videos)

    max_external = MAX_REF_VIDEOS - 1
    if len(external_used) > max_external:
        listed = ", ".join(external_used)
        raise _error(
            f"chunk patch injects @chunk as <Video 1>, leaving at most {max_external} external reference "
            f"videos (H3 slot cap is {MAX_REF_VIDEOS}; got {len(external_used)}: {listed}); drop one external "
            "video or enable Loosen / drop @chunk ref"
        )

    for offset, slot in enumerate(external_used, 2):
        tags[slot] = f"<Video {offset}>"

    rewritten = CHUNK_MENTION.sub(lambda _: tags["chunk"], text)
    rewritten = MENTION.sub(
        lambda match: tags.get(f"{match.group(1).lower()}{int(match.group(2))}", match.group(0)),
        rewritten,
    )
    rewritten = re.sub(
        r"(?<![\w@])(video)(\d+)(?!\w)",
        lambda match: tags.get(f"{match.group(1).lower()}{int(match.group(2))}", match.group(0)),
        rewritten,
        flags=re.IGNORECASE,
    )
    return rewritten, tags


def rewrite(text, tags):
    """Replaces mentions and bare names of selected references with their H3 tags."""
    rewritten = CHUNK_MENTION.sub(lambda _: tags["chunk"], text) if "chunk" in tags else text
    rewritten = MENTION.sub(lambda match: tags[f"{match.group(1).lower()}{int(match.group(2))}"], rewritten)
    rewritten = re.sub(r"(?<![\w@])(image|audio|video_audio|video)(\d+)(?!\w)",
                       lambda match: tags.get(f"{match.group(1).lower()}{int(match.group(2))}", match.group(0)),
                       rewritten, flags=re.IGNORECASE)
    # MiniMax's FL2VA alignment sentence uses unbracketed Picture/Shot names.
    # The keyframe order is fixed even when both endpoints use the same image slot.
    if rewritten.startswith("How the reference pictures align with the target video — "):
        first, separator, rest = rewritten.partition("\n")
        if "(from Shot 1)" in first and "; " in first:
            pictures = re.findall(r"<Picture \d+>", first)
            ordinary_pair = pictures == ["<Picture 1>", "<Picture 2>"] and len(tags) == 2
            repeated_endpoint = pictures == ["<Picture 1>", "<Picture 1>"] and len(tags) == 1
            if ordinary_pair or repeated_endpoint:
                ordinal = iter(("Picture 1", "Picture 2"))
                first = re.sub(r"<Picture \d+>", lambda _: next(ordinal), first, count=2)
                rewritten = first + separator + rest
    return rewritten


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


@dataclass
class BoxPlan:
    index: int
    box: Box
    fresh: bool
    frames: int
    carried: int
    generated: int
    slots: Slots
    prompt: str
    layout: str
    settings: dict
    notes: list
    text_window: dict = field(default_factory=dict)


def plan_box(timeline, index, context, carry_audio, width, height, ref_image_size, images, audios, *,
             audio_context_frames=0, trigger_words=""):
    """What to render for box `index`, checked against the connected `images` / `audios` slot names."""
    n = index + 1
    box = timeline.boxes[index]
    fresh = is_fresh(timeline, index)
    frames, carried = box_length(timeline, index, context)
    text = assemble_prompt(timeline, index, context)
    if not text:
        raise _error(f"box {n} has no prompt")
    from . import dialogue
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
                            audio_context_frames=audio_context_frames, trigger_words=trigger_words)
    window = text_window(timeline, index, context)
    prose = inject_trigger_words(rewrite(text, slots.tags), trigger_words)
    prompt = timed_prompt(timeline, index, context, prose, slots.mode, window)
    return BoxPlan(index, box, fresh, frames, carried, frames + dropped + carried, slots, prompt,
                   layout_key(timeline, index, context), settings, notes, window)


def timed_prompt(timeline, index, context, prose, mode, window):
    """`prose` with box `index`'s timed text and its recordings' dialogue, as H3 receives it."""
    from . import dialogue
    prompt=prose
    for part in window.get("lanes", [window]):
        prompt=timed_text.insert(prompt,mode,part)
    return dialogue.insert(prompt, mode, dialogue.box_events(timeline, index, context))


def _digest(value):
    return hashlib.sha1(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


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
                                      placements=_base_resolved_audio(timeline)) for lane in timeline.text_lanes]
        merged = dict(windows[0], lanes=windows, cues=[], words=[], direction='\n'.join(w['direction'] for w in windows))
        for lane, window in zip(timeline.text_lanes, windows):
            for key_name in ('cues', 'words'):
                merged[key_name].extend(dict(cue, id=lane['track'] + ':' + cue['id']) for cue in window[key_name])
        cache[key] = merged
        return merged
    result = timed_text.project(timeline.timed_text, timeline.audio_clips, start, frames, carried,
                                placements=_base_resolved_audio(timeline))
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
    if timeline.vae_calibrator_strength > 0.0:
        value["vae_calibrator_strength"] = timeline.vae_calibrator_strength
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
            window = next((w for w in _base_resolved_audio(timeline) if w['slot'] == clip['slot'] and w['box'] == box.id), None)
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
            for window in audio_windows.coalesce(w for w in _base_resolved_audio(timeline) if w['slot']==clip['slot']):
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
    from . import studio_pictures, voice_clips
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
    from . import dialogue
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
                 audio_context_frames=0, pin_target_audio=None, trigger_words=""):
    """The node settings that change what H3 renders for a box; unknown (None) values stay None."""
    effective_carry = False if pin_target_audio else carry_audio
    result = {"width": width, "height": height, "context_frames": 0 if fresh else context,
              "carry_audio": False if fresh else effective_carry,
              "ref_image_size": ref_image_size if mode == "ref2va" else None}
    if pin_target_audio is not None:
        result["pin_target_audio"] = bool(pin_target_audio)
    if trigger_words is None:
        result["trigger_words"] = None
    else:
        normalized_triggers = normalize_trigger_words(trigger_words)
        if normalized_triggers:
            result["trigger_words"] = normalized_triggers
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
               if key not in ('audio_context_frames', 'pin_target_audio', 'trigger_words') and value is not None):
        return False
    if 'pin_target_audio' in wanted and wanted['pin_target_audio'] is not None:
        if bool(saved.get('pin_target_audio', False)) != bool(wanted['pin_target_audio']):
            return False
    if not ('trigger_words' in wanted and wanted['trigger_words'] is None):
        if (normalize_trigger_words(saved.get('trigger_words')).casefold()
                != normalize_trigger_words(wanted.get('trigger_words')).casefold()):
            return False
    context, carry = wanted.get('context_frames'), wanted.get('carry_audio')
    requested = wanted.get('audio_context_frames', 0)
    if context is None or carry is None or requested is None:
        return True
    return (effective_audio_context(context, carry, requested)
            == effective_audio_context(context, carry, saved.get('audio_context_frames', 0)))


def trigger_words_mismatch_only(saved, wanted):
    """Whether `settings_match(saved, wanted)` fails solely because `trigger_words` changed."""
    if settings_match(saved, wanted):
        return False
    return settings_match(saved, {**wanted, "trigger_words": None})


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
                   kept_indices=(), missing_indices=(), prerequisite_reasons=None, missing_audio_slots=()):
    """What the editor shows; `thumb(entry)` returns a /view file dict or None. `segments` are numbered by box
    (store.align). A box in `kept_indices` has a saved take that is outdated: it keeps its picture and plays until it
    is regenerated. A box in `missing_indices` is an imported clip whose media file is missing on disk. A slot in
    `missing_audio_slots` is an uploaded audio clip whose media file is missing on disk."""
    count = len(timeline.boxes)
    by_index = {entry["index"]: entry for entry in segments}
    done_indices = set(range(count if next_index is None else next_index)) if done_indices is None else done_indices
    missing_set = set(missing_indices or ())
    missing_audio_set = set(missing_audio_slots or ())
    if prerequisite_reasons is None:
        prereq_reasons = disabled_prerequisite_reasons(timeline) if has_disabled_clips(timeline) else {}
    else:
        prereq_reasons = dict(prerequisite_reasons)
    required_set = {i for i in range(count) if not clip_disabled(timeline, i)} | set(prereq_reasons)
    done = len(done_indices)
    boxes = []
    for index, box in enumerate(timeline.boxes):
        entry = by_index.get(index + 1)
        is_disabled = clip_disabled(timeline, index)
        prereq_reason = prereq_reasons.get(index)
        if is_disabled and not prereq_reason:
            item = {"id": box.id, "status": "disabled"}
            if index in done_indices:
                item["rendered"] = True
            if index in done_indices or index in kept_indices:
                picture = thumb(entry)
                if picture:
                    item["thumb"] = picture
        elif index in done_indices or index in kept_indices:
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
        entry_tl = entry.get("timeline") if isinstance(entry, dict) else None
        ge_done = (
            entry_tl.get("generative_extend_done")
            if isinstance(entry_tl, dict) and entry_tl.get("box") == box.id
            else None
        )
        if isinstance(ge_done, str) and ge_done:
            item["generative_extend_done"] = ge_done
        if is_disabled and prereq_reason:
            item["disabled_prerequisite"] = True
            item["prerequisite_reason"] = prereq_reason
        boxes.append(item)
    disabled_refs = set(getattr(timeline, "disabled_refs", None) or ())
    audio_clips = []
    for clip in getattr(timeline, "audio_clips", None) or ():
        if not isinstance(clip, dict):
            continue
        slot = clip.get("slot")
        if not slot:
            continue
        if slot in disabled_refs:
            audio_clips.append({"slot": slot, "status": "disabled"})
        elif slot in missing_audio_set:
            audio_item = {"slot": slot, "status": "missing"}
            file = clip.get("file")
            if isinstance(file, dict) and file.get("filename"):
                audio_item["filename"] = file["filename"]
            audio_clips.append(audio_item)
        else:
            audio_clips.append({"slot": slot, "status": "ok"})
    trailing = [entry["index"] for entry in segments if entry["index"] > count]
    outdated = len([index for index in kept_indices if index not in done_indices and index in required_set])
    missing = len([
        index for index in missing_set
        if index not in done_indices and index not in kept_indices and index in required_set
    ])
    missing_audio = sum(1 for item in audio_clips if item["status"] == "missing")
    if not count:
        message = "Draw a box to start."
    elif next_index is not None:
        message = f"Box {next_index + 1} is next."
    elif missing and missing_audio:
        message = (f"{missing} imported clip{' is' if missing == 1 else 's are'} missing video and "
                   f"{missing_audio} audio clip{' is' if missing_audio == 1 else 's are'} missing media. "
                   "Relink the missing files to continue.")
    elif missing:
        message = (f"{missing} imported clip{' is' if missing == 1 else 's are'} missing media. "
                   "Relink or re-import the video to continue.")
    elif missing_audio:
        message = (f"{missing_audio} audio clip{' is' if missing_audio == 1 else 's are'} missing media. "
                   f"Relink the audio {'file' if missing_audio == 1 else 'files'} to continue.")
    elif outdated:
        message = (f"Every box has a take; {outdated} {'is' if outdated == 1 else 'are'} outdated. Select an outdated "
                   "box and regenerate it to update it.")
    else:
        message = "The box is rendered." if count == 1 else f"All {count} boxes are rendered."
    return {"ok": True, "name": name, "next": None if next_index is None else next_index + 1, "done": done,
            "outdated": outdated, "missing": missing, "missing_audio": missing_audio, "segments": len(segments),
            "trailing": len(trailing), "seconds": round(movie_seconds, 2), "full_video": full_video, "boxes": boxes,
            "audio_clips": audio_clips, "message": message}
