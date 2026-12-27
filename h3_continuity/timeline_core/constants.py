"""Leaf constants, regexes, feature flags, and error constructors for H3 Timeline."""

import hashlib
import json
import re

from .. import audio_windows, prompt_spec
from ..timing import FPS, effective_audio_context, seconds

MAX_FRAMES = 362


LONG_MAX_FRAMES = 991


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


BRIDGE_FRAMES = (12, 29, 46)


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


MEMORY_MODES = ("off", "scene", "scene_tail", "selected", "cast")


AUDIO_CONTINUATION_MODES = ("freeze", "guide")


VIDEO_LAYERS_FEATURE = "video-layers-1"
CLIP_EDITS_FEATURE = "clip-edits-1"
TRACKS_FEATURE = "timeline-tracks-1"
SCENE_MAPS_FEATURE = "scene-map-1"

IMPORTED_VIDEOS_FEATURE = "imported-videos-1"


JOIN_BRIDGES_FEATURE = "join-bridges-1"


STRUCTURED_PROMPTS_FEATURE = prompt_spec.FEATURE
CLIP_LORAS_FEATURE = "clip-loras-1"


REQUIRES = ("dialogue-cues-1", "replacement-bridges-1", audio_windows.FEATURE, audio_windows.THROUGH,
            VIDEO_LAYERS_FEATURE, TRACKS_FEATURE, SCENE_MAPS_FEATURE, CLIP_EDITS_FEATURE, IMPORTED_VIDEOS_FEATURE,
            JOIN_BRIDGES_FEATURE, STRUCTURED_PROMPTS_FEATURE, CLIP_LORAS_FEATURE)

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


STORY_PACINGS = ("auto", "fast", "balanced", "slow")


STORY_DIALOGUE_MODES = ("auto", "none", "minimal", "dialogue")


STORY_PROMPT_DETAILS = ("standard", "advanced")


def _digest(value):
    return hashlib.sha1(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

