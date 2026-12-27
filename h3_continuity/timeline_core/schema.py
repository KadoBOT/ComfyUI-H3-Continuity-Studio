"""H3 Timeline submodule: schema."""

import json
import math
import re
import zlib
from copy import copy as shallow_copy, deepcopy
from dataclasses import dataclass, field
from .. import prompt_spec
from ..timing import FPS
from .constants import (
    CLIP_LORAS_FEATURE,
    IMAGE_SLOT,
    LONG_MAX_FRAMES,
    MAX_FRAMES,
    MAX_SEED,
    STORY_DIALOGUE_MODES,
    STORY_PACINGS,
    STORY_PROMPT_DETAILS,
    STRUCTURED_PROMPTS_FEATURE,
    _error,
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
    patches: list = field(default_factory=list)
    markers: list = field(default_factory=list)
    # Imported video clips (`imported-videos-1`): parallel to boxes, excluded from Box so metadata never alters layout_key.
    imported: list = field(default_factory=list)
    import_name: list = field(default_factory=list)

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
    return Box(box_id, frames, box_prompt, seed, bool(raw.get("cut")),
               _image_slot(raw.get("first"), f"box {n} first frame"),
               _image_slot(raw.get("last"), f"box {n} last frame"), _previews(raw.get("previews", []), n),
               _changes(raw.get("plate_changes", []), n), raw.get("memory", "off"), raw.get("memories", []),
               bool(raw.get("new_scene")), raw.get("flf_refmods") is True,
               beat, ending_summary, story_outdated, prompt_origin, loop_to_start, validated_spec,
               lora_overrides)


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
        result.append({"id": marker_id, "frame": frame, "label": label, "color": color})
    return result


def _changes(value, n):
    if not isinstance(value, list):
        raise _error(f"box {n} plate changes must be a list")
    return value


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

