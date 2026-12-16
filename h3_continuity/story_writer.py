"""Simplified Studio-native AI Story Writer: living per-clip beats, lenient JSON/prose fallback,
non-destructive downstream ripple, and lightweight background jobs."""

import asyncio
import copy
import hashlib
import io as stdlib_io
import json
import logging
import os
import random
import re
import secrets
import string
import time
import traceback

import av
import folder_paths
from PIL import Image

from . import (
    media,
    nodes,
    patches,
    project_store,
    prompt_fields,
    stacks,
    still_prompt_preparation,
    store,
    story_backend,
    story_check,
    story_templates,
    story_vram,
    timeline as rules,
)
from .prompt_guidance import SELF_CONTAINED
from .timing import FPS

OUTLINE_MIN_MAX_LENGTH = 2048
STRUCTURED_CLIP_MIN_MAX_LENGTH = 2048
ADVANCED_CLIP_MIN_MAX_LENGTH = 4096
KEEP_SECONDS = 600
BUSY = "A story writer job is already running. Cancel it or wait."

MAX_TOTAL_SECONDS = 600
AUTO_MAX_SECONDS = 60
MAX_PLANNED_BOXES = 100
SOFT_MAX_SECONDS = 10
SOFT_MAX_FRAMES = 243
SETTLE_FRAMES = 8
MAX_PLANNED_SEED = 2**32 - 1
ID_CHARACTERS = string.digits + string.ascii_lowercase
ID_LENGTH = 6


def _snapped(frames, fresh, context):
    return min(rules.snap_frames(frames, fresh), rules.frame_limits(fresh, context)[1])


def _fit_frames(seconds, fresh, context, total_seconds):
    frames = [_snapped(round(min(value, rules.MAX_FRAMES / FPS) * FPS), new, context)
              for value, new in zip(seconds, fresh)]
    total = sum(frames)
    if total_seconds:
        target = total_seconds * FPS
    elif total > AUTO_MAX_SECONDS * FPS:
        target = AUTO_MAX_SECONDS * FPS
    else:
        return frames
    frames = [_snapped(round(length * target / total), new, context) for length, new in zip(frames, fresh)]
    while abs(target - sum(frames)) > SETTLE_FRAMES:
        grow = sum(frames) < target
        step = rules.GRID if grow else -rules.GRID
        movable = [index for index, new in enumerate(fresh)
                   if rules.frame_limits(new, context)[0] <= frames[index] + step <= rules.frame_limits(new, context)[1]]
        if not movable:
            count = len(frames)
            label = "1 box" if count == 1 else f"{count} boxes"
            total_s = f"{target / FPS:g}"
            if grow:
                raise ValueError(
                    f"{label} can't add up to {total_s} s: a new shot adds at most {rules.MAX_FRAMES / FPS:.2f} s "
                    f"and a box that continues at most {(rules.MAX_FRAMES - context) / FPS:.2f} s; plan more boxes"
                )
            raise ValueError(
                f"{label} can't fit in {total_s} s: a new shot adds at least {rules.MIN_FRESH_FRAMES / FPS:.2f} s "
                f"and a box that continues at least {rules.MIN_CONTINUING_FRAMES / FPS:.2f} s; plan fewer boxes"
            )
        clip = {index: frames[index] + (0 if fresh[index] else context) for index in movable}
        index = min(movable, key=lambda i: (clip[i], i)) if grow else max(movable, key=lambda i: (clip[i], -i))
        frames[index] += step
    return frames


def _box_visible_frames(box: dict) -> int:
    """Visible 24fps frame count of a raw Timeline box dict, honoring freeze hold and trim_in/trim_out."""
    freeze = box.get("freeze")
    if isinstance(freeze, dict) and type(freeze.get("frames")) is int and freeze["frames"] > 0:
        rendered = freeze["frames"]
    else:
        rendered = max(1, int(box.get("frames") or 107))
    t_in = int(box["trim_in"]) if type(box.get("trim_in")) is int and box["trim_in"] > 0 else 0
    raw_out = box.get("trim_out")
    t_out = min(rendered, int(raw_out)) if type(raw_out) is int else rendered
    return max(1, t_out - t_in)


def _slow_note(frames, fresh, context):
    clips = (length + (0 if new else context) for length, new in zip(frames, fresh))
    slow = [(number, clip / FPS) for number, clip in enumerate(clips, 1) if clip > SOFT_MAX_FRAMES]
    if not slow:
        return None
    guideline = f"above the {SOFT_MAX_SECONDS} s render-cost preference (allowed when the scene needs it)"
    if len(slow) == 1:
        number, seconds = slow[0]
        return f"Box {number} generates {seconds:.1f} s, {guideline}, so it will render slowly."
    nums = [str(number) for number, _ in slow]
    lens = [f"{seconds:.1f} s" for _, seconds in slow]
    numbers = nums[0] if len(nums) == 1 else ", ".join(nums[:-1]) + " and " + nums[-1]
    lengths = lens[0] if len(lens) == 1 else ", ".join(lens[:-1]) + " and " + lens[-1]
    return f"Boxes {numbers} generate {lengths}, {guideline}, so they will render slowly."


def _planned_timeline(shared, frames, cuts, scenes, rng=random):
    boxes, used = [], set()
    for index, (length, cut, scene) in enumerate(zip(frames, cuts, scenes)):
        box_id = ""
        while not box_id or box_id in used:
            box_id = "".join(rng.choice(ID_CHARACTERS) for _ in range(ID_LENGTH))
        used.add(box_id)
        cut = bool(cut) and index > 0
        boxes.append(rules.Box(box_id, length, "", rng.randint(0, MAX_PLANNED_SEED), cut, "", "",
                               new_scene=cut and bool(scene)))
    return rules.Timeline(shared, boxes)

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_THINK_CLOSE = re.compile(r"</think>", re.IGNORECASE)
_FENCE = re.compile(r"^\s*```(?:json|text|markdown)?\s*\n?(.*?)\n?\s*```\s*$", re.IGNORECASE | re.DOTALL)
_BULLET_PREFIX = re.compile(r"^\s*(?:[-*•]+|\d+[.)]|(?:clip|box|shot|beat)\s*\d+[:.)-]*)\s+", re.IGNORECASE)
_EMPTY_PARENS = re.compile(r"\(\s*[,;/&\s]*\)")
_MULTI_SPACE = re.compile(r"[ \t]{2,}")
_SPACE_BEFORE_PUNCT = re.compile(r"[ \t]+([,.;:!?])")
_DOUBLE_COMMA = re.compile(r",\s*,+")
_VALID_JOINS = ("continue", "transition", "cut", "new_scene")

OUTLINE_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "h3_story_outline",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "continuity_notes": {"type": "string"},
                "new_cast": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "kind": {"type": "string"},
                            "description": {"type": "string"},
                        },
                        "required": ["name", "kind", "description"],
                        "additionalProperties": False,
                    },
                },
                "beats": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "beat": {"type": "string"},
                            "seconds": {"type": "number"},
                            "join": {"type": "string"},
                            "cast": {"type": "array", "items": {"type": "string"}},
                            "place": {"type": "string"},
                        },
                        "required": ["beat", "seconds", "join", "cast", "place"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["title", "continuity_notes", "new_cast", "beats"],
            "additionalProperties": False,
        },
    },
}

CLIP_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "h3_story_clip",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "ending_summary": {"type": "string"},
                "cast": {"type": "array", "items": {"type": "string"}},
                "place": {"type": "string"},
                "sound_note": {"type": "string"},
            },
            "required": ["prompt", "ending_summary", "cast", "place", "sound_note"],
            "additionalProperties": False,
        },
    },
}

CLIP_REVISION_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "h3_story_clip_revision",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "beat": {"type": "string"},
                "ending_summary": {"type": "string"},
                "cast": {"type": "array", "items": {"type": "string"}},
                "place": {"type": "string"},
                "sound_note": {"type": "string"},
            },
            "required": ["prompt", "beat", "ending_summary", "cast", "place", "sound_note"],
            "additionalProperties": False,
        },
    },
}

CLIP_REVISION_PREMISE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "h3_story_clip_revision_premise",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "beat": {"type": "string"},
                "premise": {"type": "string"},
                "ending_summary": {"type": "string"},
                "cast": {"type": "array", "items": {"type": "string"}},
                "place": {"type": "string"},
                "sound_note": {"type": "string"},
            },
            "required": ["prompt", "beat", "premise", "ending_summary", "cast", "place", "sound_note"],
            "additionalProperties": False,
        },
    },
}


def _strict_obj(properties: dict) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _build_clip_structured_format(
    name: str,
    *,
    revision: bool = False,
    update_premise: bool = False,
    advanced: bool = False,
) -> dict:
    dialogue_schema = _strict_obj({
        "speakers": {"type": "array", "items": {"type": "string"}},
        "identity": {"type": "string"},
        "language": {"type": "string"},
        "text": {"type": "string"},
        "delivery": {"type": "string"},
        "voiceover": {"type": "boolean"},
        "singing": {"type": "boolean"},
        "from_previous": {"type": "boolean"},
        "to_next": {"type": "boolean"},
        "cutoff": {"type": "boolean"},
    })
    shot_props = {
        "number": {"type": "integer"},
        "start_seconds": {"type": "number"},
        "transition": {"type": "string"},
        "description": {"type": "string"},
        "style": {"type": "string"},
        "dialogue": {"type": "array", "items": dialogue_schema},
        "scene_sound": {"type": "string"},
    }
    if advanced:
        shot_props.update({
            "action": _strict_obj({
                "initial_state": {"type": "string"},
                "trigger": {"type": "string"},
                "actions": {"type": "array", "items": {"type": "string"}},
                "contact": {"type": "string"},
                "reaction": {"type": "string"},
                "physical_response": {"type": "string"},
            }),
            "camera": _strict_obj({
                "composition": {"type": "string"},
                "shot_size": {"type": "string"},
                "camera_position": {"type": "string"},
                "camera_movement": {"type": "string"},
                "camera_direction": {"type": "string"},
                "camera_speed": {"type": "string"},
                "camera_amplitude": {"type": "string"},
                "camera_subject": {"type": "string"},
                "focus": {"type": "string"},
                "depth_of_field": {"type": "string"},
            }),
            "effects": {
                "type": "array",
                "items": _strict_obj({
                    "trigger": {"type": "string"},
                    "effect": {"type": "string"},
                    "motion": {"type": "string"},
                    "response": {"type": "string"},
                }),
            },
            "lighting": _strict_obj({
                "lighting": {"type": "string"},
                "light_direction": {"type": "string"},
                "colour_contrast": {"type": "string"},
                "reflections": {"type": "string"},
                "atmosphere": {"type": "string"},
                "materials": {"type": "string"},
            }),
            "acting": _strict_obj({
                "gaze": {"type": "string"},
                "expression": {"type": "string"},
                "breathing": {"type": "string"},
                "posture": {"type": "string"},
                "hands": {"type": "string"},
            }),
            "continuity": _strict_obj({
                "continuity": {"type": "string"},
                "recovery": {"type": "string"},
                "end_state": {"type": "string"},
            }),
        })
    props = {
        "subject_definitions": {
            "type": "array",
            "items": _strict_obj({
                "label": {"type": "string"},
                "description": {"type": "string"},
            }),
        },
        "summary": _strict_obj({
            "task_types": {"type": "array", "items": {"type": "string"}},
            "text": {"type": "string"},
        }),
        "retention_analysis": {
            "type": "array",
            "items": _strict_obj({
                "target": {"type": "string"},
                "shots": {"type": "array", "items": {"type": "integer"}},
                "scope": {"type": "string"},
                "relationship": {"type": "string"},
                "detail": {"type": "string"},
            }),
        },
        "style": {"type": "string"},
        "shots": {"type": "array", "items": _strict_obj(shot_props)},
        "overall_soundscape": {"type": "string"},
        "non_diegetic_music": {"type": "string"},
        "ending_summary": {"type": "string"},
        "cast": {"type": "array", "items": {"type": "string"}},
        "place": {"type": "string"},
        "sound_note": {"type": "string"},
    }
    if revision:
        props["beat"] = {"type": "string"}
    if update_premise:
        props["premise"] = {"type": "string"}
    return {
        "type": "json_schema",
        "json_schema": {
            "name": name,
            "strict": True,
            "schema": _strict_obj(props),
        },
    }


CLIP_STRUCTURED_RESPONSE_FORMAT = _build_clip_structured_format("h3_story_clip_structured")
CLIP_STRUCTURED_REVISION_FORMAT = _build_clip_structured_format("h3_story_clip_structured_revision", revision=True)
CLIP_STRUCTURED_REVISION_PREMISE_FORMAT = _build_clip_structured_format(
    "h3_story_clip_structured_revision_premise", revision=True, update_premise=True
)
CLIP_ADVANCED_RESPONSE_FORMAT = _build_clip_structured_format("h3_story_clip_advanced", advanced=True)
CLIP_ADVANCED_REVISION_FORMAT = _build_clip_structured_format(
    "h3_story_clip_advanced_revision", revision=True, advanced=True
)
CLIP_ADVANCED_REVISION_PREMISE_FORMAT = _build_clip_structured_format(
    "h3_story_clip_advanced_revision_premise", revision=True, update_premise=True, advanced=True
)

STRUCTURED_PROMPT_INSTRUCTIONS = """Structured MiniMax H3 JSON output (following the official MiniMax H3 Base & Full-Reference Prompt Guides):
- Fill the JSON fields cleanly — the studio compiles your JSON deterministically into canonical MiniMax H3 sections (`subject_definitions`, `summary`, `retention_analysis`, `detailed_description` / `integrated_multimodal_description`, `overall_soundscape`, `non_diegetic_music`).
- Full-Reference mode (whenever subjects or `@imageN` / `@audioN` / `@videoN` references are used):
  - `subject_definitions`: keep or define every referenced `<Subject N>`, `<Picture N>`, `<Video N>`, or `<Audio N>` cleanly with balanced parentheses or `; appearance reference: @imageN`.
  - `summary`: ALWAYS populate `task_types` (e.g. `["reference generation"]`, `["keyframe completion", "reference generation"]`, `"audio reference"`) and a concise 1-2 sentence `text` using the defined `<Subject N>` labels.
  - `retention_analysis`: ALWAYS include one entry per defined `<Subject N>` / reference with `shots` (e.g. `[1]`), `relationship` (`"fully_preserved"`, `"partially_preserved"`, `"attribute_transfer"`, or `"weak_reference"` for visuals; `"fully_copy"`, `"partially_copy"`, `"reference"`, or `"weak_reference"` for audio), and a concise `detail`.
- Base mode (no subjects/references): leave `subject_definitions: []`, `summary.text: ""`, and `retention_analysis: []`.
- `style`: concise overall visual style sentence (e.g. live-action cinematography, practical lighting, texture, depth of field). Keep framing clean and full-frame: do not add unsolicited vignette, film grain, lens flare, or letterboxing unless requested.
- `shots`: 1 or more shots in playback order. Shot 1 has `start_seconds: 0` (no timestamp). Later shots have strictly increasing `start_seconds` within the clip duration and `transition` (`"cut"`, `"continue"`, or `""`).
- Put each shot's main visual narrative in `description` (do NOT put `Sound:`, `Breathing:`, `Lighting:`, or other cue labels inside `description` — use the dedicated JSON fields). Put diegetic shot foley in `scene_sound`, and spoken lines in `dialogue` (with stable speaker IDs like `["S1"]`, `language` like `"English"`, verbatim `text`).
- `overall_soundscape`: 1-4 sentences summarizing clip-wide ambient & physical sound (do not repeat dialogue here; use `"N/A"` only for complete silence).
- `non_diegetic_music`: audience-only background music description (instrumentation, tempo, dynamics), or `"N/A"` if none.
- `ending_summary`: a concrete visual snapshot of the EXACT final frame at `t = duration` seconds (after the clip's action and camera movement complete) — specify final subject locations, completed poses/expressions, updated prop/object states, final camera framing/position, and visible physical consequences. Whenever action or camera motion occurs, make `ending_summary` clearly visually distinct from the opening frame (never merely restate the beat or opening pose)."""

ADVANCED_PROMPT_INSTRUCTIONS = """Advanced prompt mode is ON — apply the MiniMax H3 Singularity enhanced writing structure on top of the official MiniMax H3 sections.
Every per-shot field is optional (leave truly inapplicable fields as `""` or `[]`), so omit anything that does not apply to the shot, but actively populate many meaningful fields across `action`, `camera`, `lighting`, `acting`, and `continuity` inside each shot object (never leave all advanced categories blank):

1. Reference & subject discipline (Singularity §§3-4): keep persistent appearance, environment, and prop definitions in `subject_definitions` (no time-axis actions there); do not treat every reference image as an automatic first frame, and never redefine a `<Subject N>` inconsistently across shots.
2. Summary progression (Singularity §5): write `summary.text` as the main visual action, its progression, and the reached state — not merely a plot premise.
3. Shot narrative flow (Singularity §§7 & 20, in `shot.description`): open with framing/subject placement, move from starting state through continuous causal action and camera relationship to physical/lighting feedback and closing state using explicit temporal links (initially, then, as the action continues, at contact, finally). Do not pack too many simultaneous actions into one shot, and keep cue labels (`Lighting:`, `Breathing:`, `Sound:`, etc.) out of `description`.
4. Action chain — processes, not bare verbs (`action`, Singularity §§8 & 20): follow `initial_state -> trigger -> actions` (use mechanical verbs like shift weight, brace, draw back, accelerate, recoil, recover, settle; keep distant/background motion explicitly continuous) `-> contact -> reaction -> physical_response` (cloth, hair, dust, water, recoil, momentum).
5. Camera chain — 5 concrete elements bound to action (`camera`, Singularity §9): specify `composition` (Wide shot / Medium shot / Close-up / Extreme close-up), `shot_size` (Wide / Medium / Close-up / Extreme close-up), `camera_position`, `camera_movement` (e.g. Static Shot, Push In, Pull Out, Pan Left, Pan Right, Truck Left, Truck Right, Tilt Up, Tilt Down, Tracking Shot, Arc Shot, Orbit, Swoop, Whip-pan, Dive, Barrel roll, Handheld, POV, Shake Slightly), `camera_direction`, `camera_speed` (Slow / Normal / Fast), `camera_amplitude` (Small / Normal / Large), `camera_subject`, `focus`, and `depth_of_field`. Never write vague "dynamic camera" or "cinematic camera".
6. VFX & physical feedback (`effects`, Singularity §10): follow `trigger -> effect form -> motion/trajectory -> environmental/subject response` (Sparks, Smoke, Dust, Debris, Water, Energy, Explosion, Lightning). Include entries ONLY when a real visual/physical effect happens; otherwise `[]`.
7. Lighting & materials (`lighting`, Singularity §11): replace generic quality words ("cinematic", "epic", "high quality") with concrete controls — `lighting` (e.g. Natural daylight, Warm tungsten, Cool overcast, Side light, Backlight, Soft even key), `light_direction`, `colour_contrast`, `reflections`, `atmosphere`, and tactile `materials` (skin, metal, fabric, glass, stone, wood). Apply motion blur only when justified by rapid movement.
8. Character acting via observable micro-actions (`acting`, Singularity §13): convert abstract emotions into visible mechanics instead of emotion labels — `gaze` (direction, tracking, blinking), `expression` (brows, lips, jaw), `breathing` (chest/shoulders, exertion recovery), `posture` (spine, shoulders, weight), and `hands` (grip tension, fingers, hesitation).
9. Continuity & synchronized audio (`continuity` + `scene_sound` / `overall_soundscape`, Singularity §§12 & 14): preserve screen direction, prop ownership/state, persistent damage/wetness, `recovery`, and `end_state`, and synchronize diegetic sound effects with visible events."""

CHUNK_EDIT_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "h3_chunk_edit_draft",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "exit_mode": {"type": "string", "enum": list(patches.EXIT_MODES)},
                "audio_mode": {"type": "string", "enum": list(patches.VISUAL_AUDIO_MODES)},
                "loosen_ref": {"type": "boolean"},
                "note": {"type": "string"},
            },
            "required": ["prompt", "exit_mode", "audio_mode", "loosen_ref", "note"],
            "additionalProperties": False,
        },
    },
}

BRIDGE_DRAFT_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "h3_bridge_draft",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "note": {"type": "string"},
            },
            "required": ["prompt", "note"],
            "additionalProperties": False,
        },
    },
}

BRIDGE_EDGE_KEYFRAMES = 3


def _ctx_get(ctx, key, default=None):
    if ctx is None:
        return default
    if isinstance(ctx, dict):
        return ctx.get(key, default)
    return getattr(ctx, key, default)


def _story_meta(timeline_dict: dict) -> dict:
    raw = timeline_dict.get("story")
    if not isinstance(raw, dict):
        raw = {}
    idea_images = raw.get("idea_images")
    return {
        "title": str(raw.get("title") or ""),
        "premise": str(raw.get("premise") or ""),
        "rules": str(raw.get("rules") or ""),
        "format": str(raw.get("format") or ""),
        "template": str(raw.get("template") or ""),
        "idea_images": copy.deepcopy(idea_images) if isinstance(idea_images, list) else [],
        "continuity_notes": str(raw.get("continuity_notes") or ""),
    }


def _parse_timeline_safe(timeline_dict: dict):
    try:
        return rules.parse(json.dumps(timeline_dict))
    except Exception:
        return None


def _box_index_by_id(timeline_dict: dict, box_id: str) -> int | None:
    boxes = timeline_dict.get("boxes")
    if not isinstance(boxes, list):
        return None
    for index, box in enumerate(boxes):
        if isinstance(box, dict) and str(box.get("id") or "") == str(box_id):
            return index
    return None


def _track_order(timeline_dict: dict, box_index: int, parsed=None) -> list[int]:
    boxes = timeline_dict.get("boxes") or []
    if parsed is not None and box_index < len(parsed.boxes):
        try:
            return list(rules.track_indices(parsed, box_index))
        except Exception:
            pass
    return list(range(len(boxes)))


def _downstream_indices(timeline_dict: dict, changed_box_id: str, *, all_later: bool = False) -> list[int]:
    """Ordered box indices after `changed_box_id` on its track up to the next `new_scene` (or all later)."""
    boxes = timeline_dict.get("boxes")
    if not isinstance(boxes, list):
        return []
    start_idx = _box_index_by_id(timeline_dict, changed_box_id)
    if start_idx is None:
        return []
    parsed = _parse_timeline_safe(timeline_dict)
    order = _track_order(timeline_dict, start_idx, parsed=parsed)
    try:
        pos = order.index(start_idx)
    except ValueError:
        return []
    result = []
    for idx in order[pos + 1:]:
        box = boxes[idx]
        if not isinstance(box, dict):
            continue
        if not all_later and bool(box.get("new_scene")):
            break
        result.append(idx)
    return result


def mark_downstream_outdated(timeline_dict: dict, changed_box_id: str, *, all_later: bool = False) -> list[str]:
    """Flag downstream continuing clips after `changed_box_id` until next `new_scene`, returning flagged box IDs."""
    boxes = timeline_dict.get("boxes")
    if not isinstance(boxes, list):
        return []
    flagged = []
    for idx in _downstream_indices(timeline_dict, changed_box_id, all_later=all_later):
        box = boxes[idx]
        box["story_outdated"] = True
        flagged.append(str(box.get("id") or f"box{idx + 1}"))
    return flagged


def _strip_thinking(text: str) -> str:
    cleaned = _THINK_BLOCK.sub("", str(text or ""))
    if _THINK_CLOSE.search(cleaned):
        cleaned = _THINK_CLOSE.split(cleaned)[-1]
    return cleaned.strip()


def _clean_prose(text: str) -> str:
    cleaned = _strip_thinking(text)
    match = _FENCE.match(cleaned)
    if match:
        cleaned = match.group(1).strip()
    return cleaned.strip()


def _extract_json(text: str):
    cleaned = _clean_prose(text)
    if not cleaned:
        return None
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for index, ch in enumerate(cleaned):
        if ch not in "{[":
            continue
        try:
            value, _ = decoder.raw_decode(cleaned, index)
            return value
        except json.JSONDecodeError:
            continue
    return None


def _close_dialogue_tags(text: str) -> str:
    opens = len(re.findall(r"<d>", text, re.IGNORECASE))
    closes = len(re.findall(r"</d>", text, re.IGNORECASE))
    if opens > closes:
        text = text.rstrip() + ("</d>" * (opens - closes))
    return text


def _allowed_slots(timeline_dict: dict, box: dict, ctx) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Return (allowed_by_kind, shared_by_kind) slot sets for deterministic mention sanitization."""
    disabled = set(timeline_dict.get("disabled_refs") or [])

    conn_images = _ctx_get(ctx, "connected_images")
    conn_audios = _ctx_get(ctx, "connected_audios")
    conn_videos = _ctx_get(ctx, "connected_videos")

    images = set(conn_images) if conn_images is not None else set(rules.IMAGE_SLOTS)
    audios = set(conn_audios) if conn_audios is not None else set(rules.AUDIO_SLOTS)
    videos = set(conn_videos) if conn_videos is not None else set(rules.VIDEO_SLOTS)
    video_audios = {slot.replace("video", "video_audio", 1) for slot in videos if slot.startswith("video")}

    for pic in timeline_dict.get("pictures") or []:
        if isinstance(pic, dict) and isinstance(pic.get("slot"), str):
            images.add(pic["slot"])
    for vc in timeline_dict.get("voice_clips") or []:
        if isinstance(vc, dict) and isinstance(vc.get("slot"), str):
            audios.add(vc["slot"])
    for ac in timeline_dict.get("audio_clips") or []:
        if isinstance(ac, dict) and isinstance(ac.get("slot"), str):
            audios.add(ac["slot"])
    for ref in timeline_dict.get("refmods") or []:
        if isinstance(ref, dict) and isinstance(ref.get("slot"), str):
            slot = ref["slot"]
            if slot.startswith("image"):
                images.add(slot)
            elif slot.startswith("audio"):
                audios.add(slot)
    for slot in (timeline_dict.get("reference_descriptions") or {}).keys():
        if isinstance(slot, str) and slot.startswith("image"):
            images.add(slot)
    for slot in (timeline_dict.get("reference_replacements") or {}).keys():
        if isinstance(slot, str):
            if slot.startswith("image"):
                images.add(slot)
            elif slot.startswith("audio"):
                audios.add(slot)
            elif slot.startswith("video_audio"):
                video_audios.add(slot)
            elif slot.startswith("video"):
                videos.add(slot)

    bible = timeline_dict.get("bible")
    if isinstance(bible, dict):
        for entity in bible.get("entities") or []:
            if not isinstance(entity, dict):
                continue
            for pic in entity.get("pictures") or []:
                if isinstance(pic, str):
                    images.add(pic)
            for look in entity.get("looks") or []:
                if isinstance(look, dict):
                    for pic in look.get("pictures") or []:
                        if isinstance(pic, str):
                            images.add(pic)
            vc = entity.get("voice_clip")
            if isinstance(vc, str):
                audios.add(vc)

    for key in ("first", "last"):
        slot = str(box.get(key) or "").strip()
        if slot.startswith("image"):
            images.add(slot)

    shared_text = str(timeline_dict.get("prompt") or "")
    shared_by_kind = {"image": set(), "audio": set(), "video": set()}
    for kind, slot in rules.mentions(shared_text):
        if rules.reference_disabled(slot, disabled):
            continue
        if kind == "image":
            images.add(slot)
            shared_by_kind["image"].add(slot)
        elif kind == "audio":
            audios.add(slot)
            shared_by_kind["audio"].add(slot)
        elif kind == "video":
            videos.add(slot)
            shared_by_kind["video"].add(slot)
        elif kind == "video_audio":
            video_audios.add(slot)
            shared_by_kind["video"].add(slot.replace("video_audio", "video", 1))

    images = {s for s in images if not rules.reference_disabled(s, disabled)}
    audios = {s for s in audios if not rules.reference_disabled(s, disabled)}
    videos = {s for s in videos if not rules.reference_disabled(s, disabled)}
    video_audios = {s for s in video_audios if not rules.reference_disabled(s, disabled)}

    return {"image": images, "audio": audios, "video": videos, "video_audio": video_audios}, shared_by_kind


def _sanitize_mentions(
    text: str,
    allowed: dict[str, set[str]],
    shared: dict[str, set[str]],
    *,
    notes: list[str],
    max_videos: int | None = None,
) -> str:
    """Strip unknown @slots and trim over-limit image/audio/video refs cleanly with warning notes (never raises)."""
    kept = {
        "image": set(shared.get("image") or ()),
        "audio": set(shared.get("audio") or ()),
        "video": set(shared.get("video") or ()),
    }
    limits = {
        "image": rules.MAX_REF_IMAGES,
        "audio": rules.MAX_REF_AUDIOS,
        "video": rules.MAX_REF_VIDEOS if max_videos is None else max(0, int(max_videos)),
    }
    stripped_unknown = []
    trimmed_over_limit = []

    def _replace(match):
        kind = match.group(1).lower()
        slot = f"{kind}{int(match.group(2))}"
        if slot not in allowed.get(kind, set()):
            if slot not in stripped_unknown:
                stripped_unknown.append(slot)
            return ""
        bucket = "video" if kind == "video_audio" else kind
        key_slot = slot.replace("video_audio", "video", 1) if kind == "video_audio" else slot
        if key_slot not in kept[bucket]:
            if len(kept[bucket]) >= limits[bucket]:
                if slot not in trimmed_over_limit:
                    trimmed_over_limit.append(slot)
                return ""
            kept[bucket].add(key_slot)
        return f"@{slot}"

    cleaned = rules.MENTION.sub(_replace, text)
    if stripped_unknown or trimmed_over_limit:
        cleaned = _EMPTY_PARENS.sub("", cleaned)
        cleaned = _DOUBLE_COMMA.sub(",", cleaned)
        cleaned = _SPACE_BEFORE_PUNCT.sub(r"\1", cleaned)
        cleaned = _MULTI_SPACE.sub(" ", cleaned)
        cleaned = re.sub(r"\(\s*,\s*", "(", cleaned)
        cleaned = re.sub(r",\s*\)", ")", cleaned)
        cleaned = "\n".join(line.strip() for line in cleaned.splitlines()).strip()

    if stripped_unknown:
        tags = ", ".join(f"@{s}" for s in stripped_unknown)
        notes.append(f"Removed unknown reference(s) {tags} instead of failing the clip.")
    if trimmed_over_limit:
        tags = ", ".join(f"@{s}" for s in trimmed_over_limit)
        notes.append(f"Trimmed over-limit reference(s) {tags} to stay within H3's per-clip slot limit.")
    return _close_dialogue_tags(cleaned)


def _cast_entities(timeline_dict: dict) -> list[dict]:
    bible = timeline_dict.get("bible")
    if not isinstance(bible, dict) or not isinstance(bible.get("entities"), list):
        return []
    return [e for e in bible["entities"] if isinstance(e, dict) and isinstance(e.get("id"), str)]


def _entity_look_for_box(entity: dict, boxes: list[dict], box_index: int) -> tuple[str, list[str]]:
    desc = str(entity.get("description") or "").strip()
    pics = [p for p in (entity.get("pictures") or []) if isinstance(p, str)]
    pos_by_id = {str(b.get("id") or ""): i for i, b in enumerate(boxes) if isinstance(b, dict)}
    best_at = -1
    for look in entity.get("looks") or []:
        if not isinstance(look, dict):
            continue
        at = pos_by_id.get(str(look.get("from") or ""))
        if at is not None and best_at < at <= box_index:
            best_at = at
            if isinstance(look.get("description"), str) and look["description"].strip():
                desc = look["description"].strip()
            look_pics = [p for p in (look.get("pictures") or []) if isinstance(p, str)]
            if look_pics:
                pics = look_pics
    return desc, pics


def _apply_cast_bindings(
    timeline_dict: dict,
    box: dict,
    box_index: int,
    prompt: str,
    cast_names: list[str],
    place_name: str,
    allowed: dict[str, set[str]],
    shared: dict[str, set[str]],
) -> tuple[str, dict[str, str], dict | None]:
    """Bind matched Cast entities to `schedule`/`cast` and inject compact `subject_definitions:` when `@image` bindings apply."""
    entities = _cast_entities(timeline_dict)
    if not entities:
        return prompt, {}, None

    by_name = {str(e.get("name") or "").strip().casefold(): e for e in entities if e.get("name")}
    by_id = {e["id"]: e for e in entities}

    matched = []
    seen_ids = set()

    def _add_entity(raw):
        key = str(raw or "").strip()
        if not key:
            return None
        entity = by_id.get(key) or by_name.get(key.casefold())
        if entity and entity["id"] not in seen_ids:
            seen_ids.add(entity["id"])
            matched.append(entity)
        return entity

    for name in cast_names or ():
        _add_entity(name)

    place_entity = _add_entity(place_name)
    if place_entity and place_entity.get("kind") != "place":
        place_entity = None

    existing_schedule = box.get("schedule") if isinstance(box.get("schedule"), dict) else None
    if not matched and existing_schedule:
        for eid in existing_schedule.get("entities") or ():
            _add_entity(eid)
        if existing_schedule.get("place"):
            pe = _add_entity(existing_schedule["place"])
            if pe:
                place_entity = pe

    schedule = None
    if matched or place_entity:
        schedule = {
            "entities": [e["id"] for e in matched if not place_entity or e["id"] != place_entity["id"]],
            "place": place_entity["id"] if place_entity else None,
        }

    if "subject_definitions:" in prompt:
        repaired = _ensure_canonical_h3_structure(prompt)
        return repaired, dict(box.get("cast") or {}), schedule

    boxes = timeline_dict.get("boxes") or []
    used_images = set(shared.get("image") or ()) | {
        slot for kind, slot in rules.mentions(prompt) if kind == "image"
    }
    subject_lines = []
    cast_map = {}
    subject_num = 1
    for entity in matched:
        desc, pics = _entity_look_for_box(entity, boxes, box_index)
        usable_pics = [p for p in pics if p in allowed.get("image", set())]
        if not usable_pics:
            continue
        selected_pics = []
        for p in usable_pics:
            if p in used_images or len(used_images) < rules.MAX_REF_IMAGES:
                used_images.add(p)
                selected_pics.append(p)
        if not selected_pics:
            continue
        label = f"<Subject {subject_num}>"
        subject_num += 1
        cast_map[label] = entity["id"]
        role = "environment" if entity.get("kind") == "place" else "appearance"
        base = f"{entity['name']}, {desc}" if desc else entity["name"]
        refs = "".join(f"; {role} reference: @{p}" for p in selected_pics)
        subject_lines.append(f"{label} is {base}{refs}")

    if not subject_lines:
        return prompt, {}, schedule

    header = "subject_definitions:\n" + "\n".join(subject_lines)
    body = prompt.strip()
    if not body:
        return header, cast_map, schedule
    parsed_sections = prompt_fields.sections(body)
    if parsed_sections is None:
        return f"{header}\n\ndetailed_description:\n{body}", cast_map, schedule
    body = re.sub(
        r"(?m)^([ \t]*)integrated_multimodal_description([ \t]*:)",
        r"\1detailed_description\2",
        body,
        count=1,
    )
    return f"{header}\n\n{body}", cast_map, schedule


def _segment_box_id(seg: dict) -> str | None:
    bid = store.box_of(seg)
    if isinstance(bid, str) and bid:
        return bid
    fallback = (seg.get("timeline") or {}).get("box_id") or seg.get("box_id")
    return fallback if isinstance(fallback, str) and fallback else None


def _resolve_sequence_from_snapshot(snapshot: dict | None, timeline_id=None) -> str | None:
    if not isinstance(snapshot, dict):
        return None
    try:
        _, node = story_check._find_timeline_node(snapshot, timeline_id=timeline_id)
        tl_inputs = node.get("inputs") or {}
        name = story_check._resolve_static_text(snapshot, tl_inputs.get("name", ""), "Timeline name")
        cleaned = name.strip() if isinstance(name, str) else ""
        return cleaned or None
    except ValueError:
        return None


def _previous_rendered_frame(prev_box_id: str | None, ctx) -> dict | None:
    if not prev_box_id:
        return None
    rendered_frames = _ctx_get(ctx, "rendered_frames")
    if isinstance(rendered_frames, dict) and isinstance(rendered_frames.get(prev_box_id), dict):
        return rendered_frames[prev_box_id]
    sequence = _ctx_get(ctx, "sequence")
    if not isinstance(sequence, str) or not sequence.strip():
        sequence = _resolve_sequence_from_snapshot(_ctx_get(ctx, "snapshot"), _ctx_get(ctx, "timeline_id"))
    if not isinstance(sequence, str) or not sequence.strip():
        return None
    try:
        folder = store.sequence_dir(nodes.sequences_root(), sequence)
        manifest = store.load_manifest(folder)
        for seg in manifest.get("segments") or []:
            if not isinstance(seg, dict):
                continue
            if _segment_box_id(seg) == prev_box_id:
                stem = seg.get("stem")
                if stem:
                    candidate = os.path.join(folder, f"{stem}_last.png")
                    if os.path.isfile(candidate):
                        return {"label": f"Previous clip last frame ({prev_box_id})", "path": candidate}
    except (OSError, ValueError):
        return None
    return None


def _rendered_box_ids_from_sequence(sequence: str | None) -> set[str]:
    if not isinstance(sequence, str) or not sequence.strip():
        return set()
    try:
        folder = store.sequence_dir(nodes.sequences_root(), sequence)
        manifest = store.load_manifest(folder)
        found = set()
        for seg in manifest.get("segments") or []:
            if not isinstance(seg, dict):
                continue
            bid = _segment_box_id(seg)
            if bid:
                found.add(bid)
        return found
    except (OSError, ValueError):
        return set()


async def _call_backend(
    system: str,
    user: str,
    images=(),
    *,
    ctx=None,
    response_format=None,
    min_max_length: int | None = None,
    seed_offset: int = 0,
    chunk_media=None,
    chunk_media_mode=None,
    media_route_out=None,
) -> str:
    custom_fn = _ctx_get(ctx, "generate_text")
    fn = custom_fn if callable(custom_fn) else story_backend.generate_text
    kwargs = dict(
        snapshot=_ctx_get(ctx, "snapshot"),
        timeline_id=_ctx_get(ctx, "timeline_id"),
        settings=_ctx_get(ctx, "settings"),
        comfy=_ctx_get(ctx, "comfy"),
        job=_ctx_get(ctx, "job"),
        response_format=response_format,
        min_max_length=min_max_length,
        seed_offset=seed_offset,
    )
    if chunk_media is not None:
        kwargs["chunk_media"] = chunk_media
    if chunk_media_mode is not None:
        kwargs["chunk_media_mode"] = chunk_media_mode
    if media_route_out is not None:
        kwargs["media_route_out"] = media_route_out
    return await fn(system, user, images, **kwargs)


def _format_cast_block(timeline_dict: dict, box_index: int | None = None, *, include_refs: bool = True) -> str:
    entities = _cast_entities(timeline_dict)
    if not entities:
        return ""
    boxes = timeline_dict.get("boxes") or []
    lines = ["Cast & Locations:"]
    for entity in entities:
        if box_index is not None:
            desc, pics = _entity_look_for_box(entity, boxes, box_index)
        else:
            desc = str(entity.get("description") or "").strip()
            pics = [p for p in (entity.get("pictures") or []) if isinstance(p, str)]
        parts = [f"- {entity.get('name', entity['id'])} ({entity.get('kind', 'character')})"]
        if include_refs and pics:
            parts.append("refs: " + ", ".join(f"@{p}" for p in pics))
        if desc:
            parts.append(desc)
        if entity.get("voice"):
            parts.append(f"voice: {entity['voice']}")
        if include_refs and entity.get("voice_clip"):
            parts.append(f"voice clip: @{entity['voice_clip']}")
        lines.append(" | ".join(parts))
    return "\n".join(lines)


def _format_ref_descriptions(timeline_dict: dict) -> str:
    descs = timeline_dict.get("reference_descriptions")
    if not isinstance(descs, dict) or not descs:
        return ""
    lines = ["Reference descriptions:"]
    for slot, entry in sorted(descs.items()):
        if isinstance(entry, dict) and entry.get("text"):
            lines.append(f"- @{slot}: {entry['text']}")
    return "\n".join(lines) if len(lines) > 1 else ""


def _parse_outline_reply(reply: str) -> dict | None:
    data = _extract_json(reply)
    if isinstance(data, list):
        raw_beats = data
        title = ""
        continuity_notes = ""
        new_cast = []
    elif isinstance(data, dict):
        raw_beats = data.get("beats") if isinstance(data.get("beats"), list) else data.get("boxes")
        if not isinstance(raw_beats, list):
            return None
        title = str(data.get("title") or "").strip()
        continuity_notes = str(data.get("continuity_notes") or data.get("sheet") or "").strip()
        new_cast = data.get("new_cast") if isinstance(data.get("new_cast"), list) else []
    else:
        return None

    beats = []
    for item in raw_beats:
        if isinstance(item, str) and item.strip():
            beats.append({"beat": item.strip(), "seconds": 5.0, "join": "continue", "cast": [], "place": ""})
            continue
        if not isinstance(item, dict):
            continue
        beat_text = str(item.get("beat") or item.get("summary") or item.get("description") or "").strip()
        if not beat_text:
            continue
        raw_sec = item.get("seconds", 5.0)
        try:
            sec = float(raw_sec)
            if sec <= 0:
                sec = 5.0
        except (TypeError, ValueError):
            sec = 5.0
        raw_join = str(item.get("join") or "").strip().lower()
        if raw_join not in _VALID_JOINS:
            if item.get("new_scene"):
                raw_join = "new_scene"
            elif item.get("cut") or item.get("new_shot"):
                raw_join = "cut"
            else:
                raw_join = "continue"
        cast_list = [str(c).strip() for c in (item.get("cast") or item.get("on_screen") or []) if str(c).strip()]
        place = str(item.get("place") or "").strip()
        beats.append({
            "beat": beat_text,
            "seconds": sec,
            "join": raw_join,
            "cast": cast_list,
            "place": place,
        })
    if not beats:
        return None
    return {"title": title, "continuity_notes": continuity_notes, "new_cast": new_cast, "beats": beats}


def _prose_fallback_beats(reply: str) -> list[dict]:
    cleaned = _clean_prose(reply)
    if not cleaned:
        return []
    lines = [_BULLET_PREFIX.sub("", line).strip() for line in cleaned.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return []
    return [{"beat": line, "seconds": 5.0, "join": "new_scene" if i == 0 else "continue", "cast": [], "place": ""}
            for i, line in enumerate(lines[:MAX_PLANNED_BOXES])]


def _merge_new_cast(timeline_dict: dict, new_cast: list) -> None:
    if not new_cast or not isinstance(new_cast, list):
        return
    bible = timeline_dict.get("bible")
    if bible is None:
        bible = {"entities": [], "next": 1}
        timeline_dict["bible"] = bible
    if not isinstance(bible, dict) or not isinstance(bible.get("entities"), list):
        return
    existing_names = {str(e.get("name") or "").strip().casefold() for e in bible["entities"] if isinstance(e, dict)}
    used_ids = {str(e.get("id") or "") for e in bible["entities"] if isinstance(e, dict)}
    next_num = bible.get("next") if isinstance(bible.get("next"), int) and bible["next"] > 0 else 1
    for item in new_cast:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name or name.casefold() in existing_names:
            continue
        kind = str(item.get("kind") or "character").strip().lower()
        if kind not in ("character", "place", "prop"):
            kind = "character"
        while f"e{next_num}" in used_ids:
            next_num += 1
        eid = f"e{next_num}"
        next_num += 1
        used_ids.add(eid)
        existing_names.add(name.casefold())
        bible["entities"].append({
            "id": eid,
            "kind": kind,
            "name": name,
            "description": str(item.get("description") or "").strip(),
            "pictures": [],
            "looks": [],
        })
    bible["next"] = next_num


async def outline(
    timeline_dict: dict,
    *,
    total_seconds: float = 0,
    context_frames: int = 39,
    backend_ctx=None,
) -> dict:
    """Populate or create living per-clip beats on `timeline_dict` using the unified dual AI backend."""
    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    working.setdefault("version", 1)
    working.setdefault("prompt", "")
    boxes = working.setdefault("boxes", [])
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")

    story = _story_meta(working)
    notes = []
    job = _ctx_get(backend_ctx, "job")
    if job is not None:
        job.report("Outlining story beats...")

    template_block = story_templates.load_prompt_block(story["template"])
    system_parts = [
        "You outline a short film as a sequence of playable video clips (beats) for MiniMax H3.",
        "Return a single JSON object with keys: title, continuity_notes, new_cast, beats.",
        "Each beat has: beat (1-2 concrete visual sentences), seconds (number, typically 3-8s), "
        "join ('continue', 'cut', 'new_scene', or 'transition'), cast (list of names), place (location name).",
    ]
    if story["format"].strip():
        system_parts.append(f"Creative format / style guidance: {story['format'].strip()}")
    if story["rules"].strip():
        system_parts.append("Story Direction / Rules:\n" + story["rules"].strip())
    if template_block:
        system_parts.append(template_block)
    system = "\n\n".join(system_parts)

    user_parts = []
    if story["title"].strip():
        user_parts.append(f"Title: {story['title'].strip()}")
    if story["format"].strip():
        user_parts.append(f"Story format: {story['format'].strip()}")
    if story["premise"].strip():
        user_parts.append(f"Premise: {story['premise'].strip()}")
    if story["continuity_notes"].strip():
        user_parts.append(f"Continuity notes: {story['continuity_notes'].strip()}")
    if working.get("prompt"):
        user_parts.append(f"Shared style/direction: {working['prompt']}")
    cast_block = _format_cast_block(working)
    if cast_block:
        user_parts.append(cast_block)
    ref_block = _format_ref_descriptions(working)
    if ref_block:
        user_parts.append(ref_block)

    creating = len(boxes) == 0
    if creating:
        if total_seconds and total_seconds > 0:
            user_parts.append(f"Plan clips totaling approximately {total_seconds:g} seconds.")
        else:
            user_parts.append("Choose a natural number of short playable clips (typically 3-6 seconds each).")
    else:
        lines = [f"Populate one beat for each of the {len(boxes)} existing clips in order:"]
        for i, box in enumerate(boxes, 1):
            dur = round(_box_visible_frames(box) / FPS, 1)
            kind = "new scene" if box.get("new_scene") else ("cut" if box.get("cut") else ("opening" if i == 1 else "continue"))
            existing = f" (current beat: {box['beat']})" if box.get("beat") else ""
            lines.append(f"- Clip {i} ({dur}s, {kind}){existing}")
        user_parts.append("\n".join(lines))

    user = "\n\n".join(user_parts) or "Outline a short 3-clip visual scene."
    images = [img for img in story["idea_images"] if isinstance(img, dict)]

    first_reply = await _call_backend(
        system,
        user,
        images,
        ctx=backend_ctx,
        response_format=OUTLINE_RESPONSE_FORMAT,
        min_max_length=OUTLINE_MIN_MAX_LENGTH,
        seed_offset=0,
    )
    parsed_outline = _parse_outline_reply(first_reply)
    if parsed_outline is None:
        retry_user = (
            user
            + "\n\nPlease reply with ONLY a valid JSON object matching "
            '{"title": "...", "continuity_notes": "...", "new_cast": [], "beats": [{"beat": "...", "seconds": 5, "join": "continue", "cast": [], "place": "..."}]}.'
        )
        retry_reply = await _call_backend(
            system,
            retry_user,
            images,
            ctx=backend_ctx,
            response_format=OUTLINE_RESPONSE_FORMAT,
            min_max_length=OUTLINE_MIN_MAX_LENGTH,
            seed_offset=1,
        )
        parsed_outline = _parse_outline_reply(retry_reply)
        if parsed_outline is None:
            fallback_beats = _prose_fallback_beats(retry_reply) or _prose_fallback_beats(first_reply)
            if not fallback_beats:
                raise ValueError("The model returned an empty outline reply.")
            parsed_outline = {"title": "", "continuity_notes": "", "new_cast": [], "beats": fallback_beats}
            notes.append("Model returned plain text instead of JSON for outline; converted lines into beats.")

    beats = parsed_outline["beats"][:MAX_PLANNED_BOXES]
    if parsed_outline["title"] and not story["title"].strip():
        story["title"] = parsed_outline["title"]
    if parsed_outline["continuity_notes"]:
        story["continuity_notes"] = parsed_outline["continuity_notes"]
    working["story"] = story
    _merge_new_cast(working, parsed_outline["new_cast"])

    entities = _cast_entities(working)
    by_name = {str(e.get("name") or "").strip().casefold(): e for e in entities if e.get("name")}

    def _schedule_for_beat(item):
        ent_ids = []
        for cname in item.get("cast") or ():
            ent = by_name.get(cname.casefold())
            if ent and ent["id"] not in ent_ids:
                ent_ids.append(ent["id"])
        place_ent = by_name.get(str(item.get("place") or "").casefold())
        if place_ent and place_ent.get("kind") != "place":
            place_ent = None
        if not ent_ids and not place_ent:
            return None
        return {"entities": [eid for eid in ent_ids if not place_ent or eid != place_ent["id"]],
                "place": place_ent["id"] if place_ent else None}

    if creating:
        cuts = [i > 0 and item["join"] in ("cut", "new_scene") for i, item in enumerate(beats)]
        scenes = [i > 0 and item["join"] == "new_scene" for i, item in enumerate(beats)]
        fresh = [i == 0 or cut for i, cut in enumerate(cuts)]
        secs = [item["seconds"] for item in beats]
        try:
            frames = _fit_frames(secs, fresh, context_frames, total_seconds or 0)
        except ValueError as err:
            notes.append(f"Adjusted clip lengths individually because target total couldn't fit exactly: {err}")
            frames = [
                min(rules.snap_frames(round(s * FPS), is_new), rules.frame_limits(is_new, context_frames)[1])
                for s, is_new in zip(secs, fresh)
            ]
        slow = _slow_note(frames, fresh, context_frames)
        if slow:
            notes.append(slow)
        planned = _planned_timeline(working.get("prompt", ""), frames, cuts, scenes)
        new_boxes = []
        for box_obj, item in zip(planned.boxes, beats):
            entry = {
                "id": box_obj.id,
                "frames": box_obj.frames,
                "prompt": "",
                "seed": box_obj.seed,
                "cut": box_obj.cut,
                "first": "",
                "last": "",
                "memory": "scene",
                "beat": item["beat"],
                "ending_summary": "",
                "story_outdated": False,
                "prompt_origin": "ai",
            }
            if box_obj.new_scene:
                entry["new_scene"] = True
            if item["join"] == "transition":
                entry["join"] = {"kind": "transition", "note": ""}
            sched = _schedule_for_beat(item)
            if sched is not None:
                entry["schedule"] = sched
            new_boxes.append(entry)
        working["boxes"] = new_boxes
    else:
        for index, box in enumerate(boxes):
            if index >= len(beats):
                break
            item = beats[index]
            box["beat"] = item["beat"]
            if "prompt_origin" not in box:
                box["prompt_origin"] = "manual" if str(box.get("prompt") or "").strip() else "ai"
            sched = _schedule_for_beat(item)
            if sched is not None and not box.get("schedule"):
                box["schedule"] = sched

    return {
        "timeline": working,
        "title": story["title"],
        "beats": [
            {
                "box_id": b["id"],
                "beat": b.get("beat", ""),
                "frames": b.get("frames"),
                "cut": bool(b.get("cut")),
                "new_scene": bool(b.get("new_scene")),
            }
            for b in working["boxes"]
        ],
        "notes": notes,
    }


_SHOT_CLOCK_RE = re.compile(r"^At\s+\d+:[0-5]\d\.\d{3},\s*", re.IGNORECASE)
_SHOT_TRANSITION_RE = re.compile(
    r"^(?:the camera cuts to|the shot (?:cuts|transitions|changes|switches) to|the view continues without a cut\.)\s*",
    re.IGNORECASE,
)
_DEF_LINE_START_RE = re.compile(
    r"^[ \t]*(?:<(?:Subject|Picture|Video|Audio)\s+[1-9]\d*>|@(?:image|video_audio|video|audio)[1-9]\d*)\b"
)
_BARE_SOUND_BLOCK_RE = re.compile(
    r"(?m)(?:^|\n)[ \t]*Sound:[ \t]*([^\n]+(?:\n(?![A-Za-z_]+:|\[Shot \d+\]|[ \t]*Sound:|[ \t]*$)[^\n]+)*)"
)
_INLINE_CUE_PREFIX_RE = re.compile(
    r"(?<=[.!?])[ \t]+(?=(?:"
    + "|".join(
        re.escape(f["prefix"]).replace(r"\ N", r" [1-9]\d*") + (r"(?: [1-9]\d*)?" if f["repeatable"] else "")
        for f in prompt_fields.SHOT_FIELDS
    )
    + r"):[ \t]*)"
)
_DEF_LABEL_RE = re.compile(
    r"^[ \t]*(<(?:Subject|Picture|Video|Audio)\s+[1-9]\d*>|@(?:image|video_audio|video|audio)[1-9]\d*)\s+is\b",
    re.M,
)
_RETENTION_TARGET_RE = re.compile(
    r"^[ \t]*(<(?:Subject|Picture|Video|Audio)\s+[1-9]\d*>|@(?:image|video_audio|video|audio)[1-9]\d*)\b",
    re.M,
)


def _repair_subject_definition_line(line: str) -> str:
    """Fix unbalanced closing parenthesis before @slot (e.g. `Name @image36, desc).` -> `Name (@image36, desc).`)."""
    text = line.strip()
    if not text or text.count("(") >= text.count(")"):
        return text
    match = re.search(r"(?<=\s)(@(?:image|video_audio|video|audio)[1-9]\d*\b)", text)
    if match and ")" in text[match.end():]:
        return text[:match.start()] + "(" + text[match.start():]
    return text


def _synthesize_full_ref_summary(
    def_lines: list[str],
    visual_body: str,
    *,
    beat: str = "",
    has_keyframe_anchor: bool = False,
) -> str:
    task_types = []
    if has_keyframe_anchor:
        task_types.append("keyframe completion")
    task_types.append("reference generation")
    if any(re.search(r"<Audio \d+>|@(?:audio|video_audio)\d+", line) for line in def_lines):
        task_types.append("audio reference")
    base = _clean_single_line(beat)
    if not base:
        shot_line = next(
            (ln.strip() for ln in visual_body.splitlines() if prompt_fields.SHOT.match(ln)),
            "",
        )
        if shot_line:
            body = re.sub(r"^\[Shot \d+\]\s*", "", shot_line)
            body = _SHOT_CLOCK_RE.sub("", body)
            first_sent = re.split(r"(?<=[.!?])\s+", body, maxsplit=1)[0].strip()
            base = first_sent[:220].rstrip()
    if not base:
        labels = [m.group(1) for ln in def_lines for m in [_DEF_LABEL_RE.match(ln)] if m]
        base = f"Scene featuring {', '.join(labels)}." if labels else "Reference-guided video clip."
    if base[-1:] not in ".!?":
        base += "."
    return f"[{' + '.join(task_types)}] {base}"


def _synthesize_retention_lines(def_lines: list[str], existing_ret_lines: list[str], visual_body: str) -> list[str]:
    covered = set()
    for ln in existing_ret_lines:
        m = _RETENTION_TARGET_RE.match(ln)
        if m:
            covered.add(m.group(1))
    shot_nums = [int(m.group(1)) for m in re.finditer(r"\[Shot ([1-9]\d*)\]", prompt_fields.without_dialogue(visual_body))]
    all_shots = sorted(set(shot_nums)) or [1]
    shot_chunks = {}
    markers = list(re.finditer(r"(?m)^[ \t]*\[Shot ([1-9]\d*)\]", prompt_fields.without_dialogue(visual_body)))
    for i, m in enumerate(markers):
        num = int(m.group(1))
        end = markers[i + 1].start() if i + 1 < len(markers) else len(visual_body)
        shot_chunks[num] = visual_body[m.start():end]

    result = list(existing_ret_lines)
    for ln in def_lines:
        m = _DEF_LABEL_RE.match(ln)
        if not m:
            continue
        target = m.group(1)
        if target in covered:
            continue
        covered.add(target)
        mentioned_shots = [n for n, chunk in shot_chunks.items() if target in chunk] or all_shots
        shots_str = ", ".join(f"[Shot {n}]" for n in mentioned_shots)
        if target.startswith("<Subject "):
            result.append(f"{target} (appears in {shots_str}): fully_preserved - Retains the defined appearance and traits of {target}.")
        elif target.startswith(("<Audio ", "@audio", "@video_audio")):
            result.append(f"{target}: reference - Guides the target audio according to its defined role.")
        else:
            result.append(f"{target} ({shots_str}): fully_preserved - Preserves the defined visual reference.")
    return result


def _split_inline_cues(text: str) -> str:
    """Break canonical `SHOT_FIELDS` cue prefixes accidentally placed inline after sentence punctuation."""
    parts = re.split(r"(<d>[\s\S]*?(?:</d>|\Z))", text)
    return "".join(
        p if p.startswith("<d>") else _INLINE_CUE_PREFIX_RE.sub("\n", p)
        for p in parts
    )


def _extract_bare_sound_blocks(text: str) -> tuple[str, list[str]]:
    """Remove all standalone `Sound:` blocks outside dialogue and return `(cleaned_text, extracted_notes)`."""
    extracted = []
    parts = re.split(r"(<d>[\s\S]*?(?:</d>|\Z))", text)
    rebuilt = []
    for part in parts:
        if part.startswith("<d>"):
            rebuilt.append(part)
            continue

        def _take(match):
            val = _clean_single_line(match.group(1))
            if val and not any(val.casefold() in prev.casefold() for prev in extracted):
                extracted.append(val)
            return ""

        rebuilt.append(_BARE_SOUND_BLOCK_RE.sub(_take, part))
    cleaned = re.sub(r"\n{3,}", "\n\n", "".join(rebuilt)).strip()
    return cleaned, extracted


def _clean_single_line(text) -> str:
    if not isinstance(text, str):
        return ""
    return re.sub(r"\s+", " ", text).strip()


def _cue_indent(text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        return ""
    parts = re.split(r"(<d>[\s\S]*?(?:</d>|\Z))", cleaned)
    return "".join(
        p if p.startswith("<d>") else re.sub(r"\r?\n", "\n  ", p)
        for p in parts
    )


def _format_clock_ms(ms: int) -> str:
    ms = max(0, int(round(ms)))
    return f"{ms // 60000:02d}:{(ms // 1000) % 60:02d}.{ms % 1000:03d}"


def _format_dialogue_line(item: dict) -> str:
    if not isinstance(item, dict):
        return ""
    text = str(item.get("text") or "").strip()
    if not text:
        return ""
    raw_speakers = item.get("speakers")
    if isinstance(raw_speakers, str):
        raw_speakers = re.split(r"[,\s]+", raw_speakers.strip())
    speakers = [s.strip().upper() for s in (raw_speakers or []) if isinstance(s, str) and re.fullmatch(r"S[1-9]\d*", s.strip(), re.I)]
    if not speakers:
        speakers = ["S1"]
    language = re.sub(r"[\[\]\r\n<>]", "", str(item.get("language") or "English")).strip() or "English"
    identity = _clean_single_line(item.get("identity") or "")
    delivery = _clean_single_line(item.get("delivery") or "").rstrip(".")
    voiceover = bool(item.get("voiceover"))
    singing = bool(item.get("singing")) and not voiceover
    from_prev = bool(item.get("from_previous"))
    to_next = bool(item.get("to_next"))
    cutoff = bool(item.get("cutoff")) and not to_next
    words = text
    if from_prev and not words.startswith("<scenetrans>"):
        words = "<scenetrans>" + words
    if to_next and not words.endswith("<scenetrans>"):
        words += "<scenetrans>"
    elif cutoff and not words.endswith("<cutoff>"):
        words += "<cutoff>"
    action = "says in an off-screen voiceover" if voiceover else ("sings" if singing else "says")
    lead = f"{identity} " if identity else ""
    deliv = f", {delivery}," if delivery else ""
    spoken = f"{lead}({','.join(speakers)}){deliv} {action}: <d>[{language}] {words}</d>"
    if voiceover:
        spoken += " while the corresponding on-screen characters' lips remain completely closed."
    if from_prev or to_next:
        spoken += " The audio continues seamlessly across the cut."
    return spoken


def compile_structured_clip_prompt(data: dict, *, duration_s: float | None = None) -> str:
    """Deterministically compile a structured clip JSON object into canonical MiniMax H3 prompt text."""
    if not isinstance(data, dict):
        return ""

    # 1. subject_definitions
    def_lines = []
    raw_defs = data.get("subject_definitions")
    if isinstance(raw_defs, list):
        auto_num = 1
        for item in raw_defs:
            if isinstance(item, str):
                line = _repair_subject_definition_line(_clean_single_line(item))
                if line:
                    def_lines.append(line)
                continue
            if not isinstance(item, dict):
                continue
            desc = _clean_single_line(item.get("description") or "")
            if not desc:
                continue
            label = _clean_single_line(item.get("label") or "")
            if not label:
                label = f"<Subject {auto_num}>"
                auto_num += 1
            elif not (label.startswith("<") or label.startswith("@")):
                label = f"<Subject {auto_num}>"
                auto_num += 1
            desc = re.sub(r"^is\s+", "", desc, flags=re.IGNORECASE)
            def_lines.append(_repair_subject_definition_line(f"{label} is {desc}"))

    # 2. summary
    summary_text = ""
    raw_summary = data.get("summary")
    if isinstance(raw_summary, str):
        summary_text = _clean_single_line(raw_summary)
    elif isinstance(raw_summary, dict):
        stext = _clean_single_line(raw_summary.get("text") or "")
        if stext:
            raw_tasks = raw_summary.get("task_types")
            tasks = [_clean_single_line(t) for t in (raw_tasks or []) if isinstance(t, str) and _clean_single_line(t)]
            prefix = f"[{' + '.join(tasks)}] " if tasks else ""
            summary_text = f"{prefix}{stext}"

    # 3. retention_analysis
    ret_lines = []
    raw_ret = data.get("retention_analysis")
    if isinstance(raw_ret, list):
        for item in raw_ret:
            if not isinstance(item, dict):
                continue
            target = _clean_single_line(item.get("target") or "")
            rel = _clean_single_line(item.get("relationship") or "")
            if not target or not rel:
                continue
            raw_shots = item.get("shots") if isinstance(item.get("shots"), list) else []
            shot_nums = sorted({int(n) for n in raw_shots if isinstance(n, (int, float)) and int(n) >= 1})
            scope = _clean_single_line(item.get("scope") or "")
            detail = _clean_single_line(item.get("detail") or "")
            shots_str = ", ".join(f"[Shot {n}]" for n in shot_nums)
            if shots_str:
                where = f"{'appears in ' if target.startswith('<Subject ') else ''}{shots_str}{' ' + scope if scope else ''}".strip()
            else:
                where = scope
            where_part = f" ({where})" if where else ""
            detail_part = f" - {detail}" if detail else ""
            ret_lines.append(f"{target}{where_part}: {rel}{detail_part}")

    is_full_ref = bool(def_lines or summary_text or ret_lines)
    visual_key = "detailed_description" if is_full_ref else "integrated_multimodal_description"
    clip_style = _clean_single_line(data.get("style") or "")

    # 4. shots (detailed_description / integrated_multimodal_description)
    raw_shots = data.get("shots") if isinstance(data.get("shots"), list) else []
    shot_blocks = []
    prev_ms = 0
    for idx, raw_shot in enumerate(raw_shots, 1):
        if not isinstance(raw_shot, dict):
            continue
        desc = _clean_single_line(raw_shot.get("description") or raw_shot.get("narrative") or "")
        desc = re.sub(r"^\[Shot\s+\d+\]\s*", "", desc, flags=re.IGNORECASE)
        if idx == 1:
            desc = _SHOT_CLOCK_RE.sub("", desc)
            head = f"[Shot 1] {desc}".rstrip()
        else:
            start_val = raw_shot.get("start_seconds")
            try:
                sec = float(start_val) if start_val is not None else 0.0
            except (TypeError, ValueError):
                sec = 0.0
            ms = round(sec * 1000)
            if duration_s is not None and duration_s > 0:
                max_ms = max(prev_ms + 100, round(duration_s * 1000) - 100)
                if ms <= prev_ms:
                    ms = min(prev_ms + 1000, max_ms)
                elif ms >= round(duration_s * 1000):
                    ms = max_ms
            elif ms <= prev_ms:
                ms = prev_ms + 1000
            prev_ms = ms
            body = _SHOT_CLOCK_RE.sub("", desc)
            trans = _clean_single_line(raw_shot.get("transition") or "").lower()
            if trans == "cut" and not _SHOT_TRANSITION_RE.match(body):
                body = f"the camera cuts to a new shot. {body}".strip()
            elif trans == "continue" and not _SHOT_TRANSITION_RE.match(body):
                body = f"the view continues without a cut. {body}".strip()
            head = f"[Shot {idx}] At {_format_clock_ms(ms)}, {body}".rstrip()

        lines = [head]
        action_obj = raw_shot.get("action") if isinstance(raw_shot.get("action"), dict) else {}
        camera_obj = raw_shot.get("camera") if isinstance(raw_shot.get("camera"), dict) else {}
        lighting_obj = raw_shot.get("lighting") if isinstance(raw_shot.get("lighting"), dict) else {}
        acting_obj = raw_shot.get("acting") if isinstance(raw_shot.get("acting"), dict) else {}
        continuity_obj = raw_shot.get("continuity") if isinstance(raw_shot.get("continuity"), dict) else {}

        def _val(obj: dict, key: str) -> str:
            raw = obj.get(key) if isinstance(obj, dict) else None
            if raw is None:
                raw = raw_shot.get(key)
            return str(raw).strip() if isinstance(raw, str) else ""

        def _emit(prefix: str, text: str) -> None:
            indented = _cue_indent(text)
            if indented:
                lines.append(f"{prefix}: {indented}")

        # Emit per-shot cues in exact SHOT_FIELDS canonical rank order.
        shot_style = _val(raw_shot, "style")
        if not shot_style and idx == 1 and clip_style and not is_full_ref:
            shot_style = clip_style
        _emit("Style", shot_style)
        _emit("Composition", _val(camera_obj, "composition"))
        _emit("Initial state", _val(action_obj, "initial_state"))
        _emit("Trigger", _val(action_obj, "trigger"))

        raw_actions = action_obj.get("actions") if isinstance(action_obj.get("actions"), list) else raw_shot.get("actions")
        if isinstance(raw_actions, str) and raw_actions.strip():
            raw_actions = [raw_actions.strip()]
        actions_clean = [str(a).strip() for a in (raw_actions or []) if isinstance(a, str) and str(a).strip()]
        if len(actions_clean) == 1:
            _emit("Action", actions_clean[0])
        elif len(actions_clean) > 1:
            for a_idx, act in enumerate(actions_clean, 1):
                _emit(f"Action {a_idx}", act)

        _emit("Contact", _val(action_obj, "contact"))
        _emit("Reaction", _val(action_obj, "reaction"))
        _emit("Shot size", _val(camera_obj, "shot_size"))
        _emit("Camera position", _val(camera_obj, "camera_position"))
        _emit("Camera movement", _val(camera_obj, "camera_movement"))
        _emit("Camera direction", _val(camera_obj, "camera_direction"))
        _emit("Camera speed", _val(camera_obj, "camera_speed"))
        _emit("Camera amplitude", _val(camera_obj, "camera_amplitude"))
        _emit("Camera subject", _val(camera_obj, "camera_subject"))
        _emit("Focus", _val(camera_obj, "focus"))

        raw_effects = raw_shot.get("effects") if isinstance(raw_shot.get("effects"), list) else []
        eff_num = 1
        for eff in raw_effects:
            if not isinstance(eff, dict):
                continue
            trig = str(eff.get("trigger") or "").strip()
            name = str(eff.get("effect") or "").strip()
            mot = str(eff.get("motion") or "").strip()
            resp = str(eff.get("response") or "").strip()
            if not (trig or name or mot or resp):
                continue
            _emit(f"Effect {eff_num} trigger", trig)
            _emit(f"Effect {eff_num}", name)
            _emit(f"Effect {eff_num} motion", mot)
            _emit(f"Effect {eff_num} response", resp)
            eff_num += 1

        _emit("Physical response", _val(action_obj, "physical_response"))
        _emit("Lighting", _val(lighting_obj, "lighting"))
        _emit("Light direction", _val(lighting_obj, "light_direction"))
        _emit("Colour and contrast", _val(lighting_obj, "colour_contrast"))
        _emit("Reflections", _val(lighting_obj, "reflections"))
        _emit("Atmosphere", _val(lighting_obj, "atmosphere"))
        _emit("Materials", _val(lighting_obj, "materials"))
        _emit("Depth of field", _val(camera_obj, "depth_of_field"))
        _emit("Gaze", _val(acting_obj, "gaze"))
        _emit("Expression", _val(acting_obj, "expression"))
        _emit("Breathing", _val(acting_obj, "breathing"))
        _emit("Posture", _val(acting_obj, "posture"))
        _emit("Hands", _val(acting_obj, "hands"))
        _emit("Continuity", _val(continuity_obj, "continuity"))
        _emit("Recovery", _val(continuity_obj, "recovery"))
        _emit("End state", _val(continuity_obj, "end_state"))

        raw_dialogues = raw_shot.get("dialogue") if isinstance(raw_shot.get("dialogue"), list) else []
        dlg_lines = [line for line in (_format_dialogue_line(d) for d in raw_dialogues) if line]
        if len(dlg_lines) == 1:
            _emit("Dialogue", dlg_lines[0])
        elif len(dlg_lines) > 1:
            for d_idx, dl in enumerate(dlg_lines, 1):
                _emit(f"Dialogue {d_idx}", dl)

        _emit("Scene sound", _val(raw_shot, "scene_sound"))
        shot_blocks.append("\n".join(lines))

    if not shot_blocks:
        return ""

    visual_body_parts = []
    if is_full_ref and clip_style:
        visual_body_parts.append(clip_style)
    visual_body_parts.extend(shot_blocks)

    visual_body = "\n".join(visual_body_parts)
    if is_full_ref:
        if not summary_text:
            summary_text = _synthesize_full_ref_summary(def_lines, visual_body, beat=str(data.get("beat") or ""))
        elif not summary_text.startswith("["):
            summary_text = f"[reference generation] {summary_text}"
        ret_lines = _synthesize_retention_lines(def_lines, ret_lines, visual_body)

    sections = []
    if def_lines:
        sections.append("subject_definitions:\n" + "\n".join(def_lines))
    if summary_text:
        sections.append("summary:\n" + summary_text)
    if ret_lines:
        sections.append("retention_analysis:\n" + "\n".join(ret_lines))
    sections.append(f"{visual_key}:\n" + visual_body)

    soundscape = _clean_single_line(data.get("overall_soundscape") or "")
    if not soundscape:
        soundscape = _clean_single_line(data.get("sound_note") or "")
    sections.append("overall_soundscape:\n" + (soundscape or "N/A"))

    music = _clean_single_line(data.get("non_diegetic_music") or "")
    sections.append("non_diegetic_music:\n" + (music or "N/A"))

    return "\n\n".join(sections)


def _ensure_canonical_h3_structure(
    prompt: str,
    *,
    sound_note: str = "",
    advanced: bool = False,
    beat: str = "",
    has_keyframe_anchor: bool = False,
) -> str:
    """Guarantee structured prompts follow MiniMax H3 Base/Full-Reference sections with no bare Sound: or swallowed shots."""
    text = str(prompt or "").strip()
    if not text:
        return text

    parsed = prompt_fields.sections(text)

    # Repair malformed subject_definitions that swallowed prose or [Shot 1] without a visual section header.
    if parsed is not None:
        has_visual = any(s["key"] in prompt_fields.SHOTS for s in parsed)
        if not has_visual:
            sub_sec = next((s for s in parsed if s["key"] == "subject_definitions"), None)
            if sub_sec is not None:
                sec_body = text[sub_sec["bodyStart"]:sub_sec["end"]]
                split_match = re.search(
                    r"\n[ \t]*\n(?=[ \t]*(?!<(?:Subject|Picture|Video|Audio)\s+[1-9]\d*>|@(?:image|video_audio|video|audio)[1-9]\d*\s+is\b)\S)",
                    sec_body,
                )
                shot_match = prompt_fields.SHOT.search(prompt_fields.without_dialogue(sec_body))
                cut_at = None
                if split_match is not None and (shot_match is None or split_match.start() <= shot_match.start()):
                    cut_at = sub_sec["bodyStart"] + split_match.start()
                    body_start = sub_sec["bodyStart"] + split_match.end()
                elif shot_match is not None:
                    cut_at = sub_sec["bodyStart"] + shot_match.start()
                    body_start = cut_at
                if cut_at is not None:
                    before = text[:cut_at].rstrip()
                    after = text[body_start:].lstrip()
                    text = f"{before}\n\ndetailed_description:\n{after}"
                    parsed = prompt_fields.sections(text)

    # Advanced mode always produces canonical structured H3 sections (even on fallback prose).
    if parsed is None:
        if not advanced:
            clean_sound = str(sound_note or "").strip()
            if clean_sound and clean_sound.casefold() not in text.casefold():
                text = f"{text}\n\nSound: {clean_sound}"
            return text
        text, extracted_sounds = _extract_bare_sound_blocks(text)
        body = text if prompt_fields.SHOT.search(prompt_fields.without_dialogue(text)) else f"[Shot 1] {text}"
        body = _split_inline_cues(body)
        soundscape = extracted_sounds[0] if extracted_sounds else str(sound_note or "").strip()
        return "\n\n".join([
            f"integrated_multimodal_description:\n{body}",
            f"overall_soundscape:\n{soundscape or 'N/A'}",
            "non_diegetic_music:\nN/A",
        ])

    # Extract all bare `Sound:` blocks outside dialogue before assembling canonical sections.
    text, extracted_sounds = _extract_bare_sound_blocks(text)
    parsed = prompt_fields.sections(text) or []

    # Collect section bodies in order, preserving any alignment/other prefix sections.
    by_key: dict[str, list[str]] = {}
    prefix_blocks: list[str] = []
    extra_blocks: list[str] = []
    canonical_keys = (
        "subject_definitions",
        "summary",
        "retention_analysis",
        "detailed_description",
        "integrated_multimodal_description",
        "overall_soundscape",
        "non_diegetic_music",
    )
    for sec in parsed:
        key = sec["key"]
        body = text[sec["bodyStart"]:sec["end"]].strip()
        if key == "alignment":
            if body:
                prefix_blocks.append(body)
        elif key in canonical_keys:
            if body:
                by_key.setdefault(key, []).append(body)
        else:
            raw_block = text[sec["headerStart"]:sec["end"]].strip()
            if raw_block:
                extra_blocks.append(raw_block)

    def_lines = [
        _repair_subject_definition_line(ln)
        for chunk in by_key.get("subject_definitions", [])
        for ln in chunk.splitlines()
        if ln.strip()
    ]
    has_ref = bool(def_lines or by_key.get("summary") or by_key.get("retention_analysis"))
    visual_key = "detailed_description" if has_ref else "integrated_multimodal_description"
    visual_parts = by_key.get("detailed_description", []) + by_key.get("integrated_multimodal_description", [])
    visual_body = "\n".join(p for p in visual_parts if p).strip()
    if visual_body and not prompt_fields.SHOT.search(prompt_fields.without_dialogue(visual_body)):
        visual_body = f"[Shot 1] {visual_body}"
    if advanced and visual_body:
        visual_body = _split_inline_cues(visual_body)

    summary_text = "\n".join(by_key.get("summary", [])).strip()
    ret_lines = [
        ln.strip()
        for chunk in by_key.get("retention_analysis", [])
        for ln in chunk.splitlines()
        if ln.strip()
    ]
    if def_lines:
        if not summary_text:
            summary_text = _synthesize_full_ref_summary(
                def_lines,
                visual_body,
                beat=beat,
                has_keyframe_anchor=has_keyframe_anchor,
            )
        elif not summary_text.startswith("["):
            prefix_tasks = ["keyframe completion", "reference generation"] if has_keyframe_anchor else ["reference generation"]
            summary_text = f"[{' + '.join(prefix_tasks)}] {summary_text}"
        ret_lines = _synthesize_retention_lines(def_lines, ret_lines, visual_body)

    soundscape = "\n".join(by_key.get("overall_soundscape", [])).strip()
    if not soundscape:
        if extracted_sounds:
            soundscape = max(extracted_sounds, key=len)
        else:
            clean_sound = str(sound_note or "").strip()
            if clean_sound and clean_sound.casefold() not in visual_body.casefold():
                soundscape = clean_sound
            else:
                soundscape = "N/A"

    music = "\n".join(by_key.get("non_diegetic_music", [])).strip() or "N/A"

    out_sections = list(prefix_blocks)
    if def_lines:
        out_sections.append("subject_definitions:\n" + "\n".join(def_lines))
    if summary_text:
        out_sections.append("summary:\n" + summary_text)
    if ret_lines:
        out_sections.append("retention_analysis:\n" + "\n".join(ret_lines))
    if visual_body:
        out_sections.append(f"{visual_key}:\n{visual_body}")
    out_sections.append(f"overall_soundscape:\n{soundscape}")
    out_sections.append(f"non_diegetic_music:\n{music}")
    out_sections.extend(extra_blocks)
    return "\n\n".join(out_sections)


def _parse_clip_reply(reply: str, *, duration_s: float | None = None) -> dict | None:
    data = _extract_json(reply)
    if not isinstance(data, dict):
        return None
    structured = False
    prompt = ""
    if isinstance(data.get("shots"), list) and data["shots"]:
        compiled = compile_structured_clip_prompt(data, duration_s=duration_s)
        if compiled:
            prompt = compiled
            structured = True
    if not prompt:
        raw_prompt = data.get("prompt")
        if not isinstance(raw_prompt, str) or not raw_prompt.strip():
            return None
        prompt = raw_prompt.strip()
    ending = data.get("ending_summary")
    cast = data.get("cast")
    place = data.get("place")
    sound = data.get("sound_note") or data.get("overall_soundscape")
    beat = data.get("beat")
    premise = data.get("premise")
    return {
        "prompt": prompt,
        "structured": structured,
        "beat": beat.strip() if isinstance(beat, str) else "",
        "premise": premise.strip() if isinstance(premise, str) else "",
        "ending_summary": ending.strip() if isinstance(ending, str) else "",
        "cast": [str(c).strip() for c in cast if str(c).strip()] if isinstance(cast, list) else [],
        "place": place.strip() if isinstance(place, str) else "",
        "sound_note": sound.strip() if isinstance(sound, str) else "",
    }


def _clip_json_example(*, advanced: bool, revision: bool, update_premise: bool) -> str:
    shot_obj = {
        "number": 1,
        "start_seconds": 0,
        "transition": "",
        "description": "...",
        "style": "",
        "dialogue": [],
        "scene_sound": "",
    }
    if advanced:
        shot_obj.update({
            "action": {
                "initial_state": "...",
                "trigger": "...",
                "actions": ["..."],
                "contact": "",
                "reaction": "...",
                "physical_response": "...",
            },
            "camera": {
                "composition": "Medium shot",
                "shot_size": "Medium",
                "camera_position": "...",
                "camera_movement": "Static Shot",
                "camera_direction": "",
                "camera_speed": "",
                "camera_amplitude": "",
                "camera_subject": "...",
                "focus": "...",
                "depth_of_field": "...",
            },
            "effects": [],
            "lighting": {
                "lighting": "Natural daylight",
                "light_direction": "...",
                "colour_contrast": "...",
                "reflections": "",
                "atmosphere": "...",
                "materials": "...",
            },
            "acting": {
                "gaze": "...",
                "expression": "...",
                "breathing": "",
                "posture": "...",
                "hands": "...",
            },
            "continuity": {
                "continuity": "...",
                "recovery": "",
                "end_state": "...",
            },
        })
    obj = {
        "subject_definitions": [{"label": "<Subject 1>", "description": "..."}],
        "summary": {"task_types": ["reference generation"], "text": "..."},
        "retention_analysis": [
            {"target": "<Subject 1>", "shots": [1], "scope": "", "relationship": "fully_preserved", "detail": "..."}
        ],
        "style": "...",
        "shots": [shot_obj],
        "overall_soundscape": "...",
        "non_diegetic_music": "N/A",
    }
    if revision:
        obj["beat"] = "..."
    if update_premise:
        obj["premise"] = "..."
    obj.update({"ending_summary": "...", "cast": ["..."], "place": "...", "sound_note": "..."})
    return json.dumps(obj, ensure_ascii=False)


def _advanced_cue_count(prompt_text: str) -> int:
    if not prompt_text:
        return 0
    return int(prompt_fields.inspect(prompt_text)["summary"]["advanced_cues"])


def _needs_clip_retry(parsed_clip: dict | None, *, advanced: bool) -> str | None:
    if parsed_clip is None:
        return "Your previous reply was not valid JSON."
    if not advanced:
        return None
    cues = _advanced_cue_count(parsed_clip["prompt"])
    if not parsed_clip.get("structured") and cues < 3:
        return (
            "Your previous reply returned a flat 'prompt' string instead of the required structured JSON object with "
            "'shots' and populated advanced fields."
        )
    if cues < 3:
        return (
            "Advanced mode is ON, but your previous reply left almost all per-shot advanced fields empty. Populate "
            "meaningful fields across action, camera, lighting, acting, and continuity inside each shot."
        )
    return None


async def expand_clip(
    timeline_dict: dict,
    box_id: str,
    *,
    backend_ctx=None,
    force: bool = False,
    instruction: str = "",
    update_premise: bool = False,
    advanced: bool = False,
) -> dict:
    """Expand or revise a single clip into a complete, renderable MiniMax H3 prompt using live preceding track clips."""
    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    boxes = working.get("boxes")
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")
    idx = _box_index_by_id(working, box_id)
    if idx is None:
        raise ValueError(f"Clip {box_id!r} was not found in the timeline.")

    box = boxes[idx]
    notes = []
    clean_instruction = str(instruction or "").strip()
    effective_force = bool(force or clean_instruction)
    if not effective_force and box.get("prompt_origin") == "manual" and str(box.get("prompt") or "").strip():
        notes.append(f"Skipped clip {box_id} because its prompt was manually edited (pass force=True to overwrite).")
        return {
            "timeline": working,
            "box_id": box_id,
            "prompt": str(box.get("prompt") or ""),
            "beat": str(box.get("beat") or ""),
            "premise": str((working.get("story") or {}).get("premise") or ""),
            "ending_summary": str(box.get("ending_summary") or ""),
            "cast": [],
            "place": "",
            "sound_note": "",
            "used_prose_fallback": False,
            "skipped": True,
            "reason": "manual",
            "notes": notes,
        }

    job = _ctx_get(backend_ctx, "job")
    if job is not None:
        job.report(f"Revising clip {idx + 1}..." if clean_instruction else f"Writing clip {idx + 1}...")

    story = _story_meta(working)
    parsed = _parse_timeline_safe(working)
    order = _track_order(working, idx, parsed=parsed)
    pos = order.index(idx) if idx in order else idx

    prev_indices = order[max(0, pos - 4):pos]
    next_idx = order[pos + 1] if pos + 1 < len(order) else None
    immediate_prev_idx = prev_indices[-1] if prev_indices else None
    is_fresh = bool(box.get("cut")) or immediate_prev_idx is None
    if parsed is not None and idx < len(parsed.boxes):
        is_fresh = rules.is_fresh(parsed, idx)

    template_block = story_templates.load_prompt_block(story["template"])
    if advanced:
        if update_premise:
            response_format = CLIP_ADVANCED_REVISION_PREMISE_FORMAT
        elif clean_instruction:
            response_format = CLIP_ADVANCED_REVISION_FORMAT
        else:
            response_format = CLIP_ADVANCED_RESPONSE_FORMAT
    else:
        if update_premise:
            response_format = CLIP_STRUCTURED_REVISION_PREMISE_FORMAT
        elif clean_instruction:
            response_format = CLIP_STRUCTURED_REVISION_FORMAT
        else:
            response_format = CLIP_STRUCTURED_RESPONSE_FORMAT
    json_example = _clip_json_example(
        advanced=advanced,
        revision=bool(clean_instruction or update_premise),
        update_premise=update_premise,
    )

    system_parts = [
        "You write one self-contained MiniMax H3 video clip prompt from the clip's beat and live scene context.",
        "Authority rule: the clip's current Beat, live preceding clips, and any user revision instruction ALWAYS "
        "override the original Story Premise, continuity notes, and earlier drafts. Never refuse or push back on a "
        "requested change — apply it directly.",
        SELF_CONTAINED,
        f"Reply with a single valid JSON object matching this structure (NEVER return a flat 'prompt' string): {json_example}.",
        "Always return the COMPLETE ready-to-render clip in structured JSON (never a partial diff or snippet). "
        "Use exact @imageN/@audioN/@videoN mentions only for provided slots, and put spoken lines in each shot's "
        "'dialogue' array (or wrap inline dialogue in <d>[Language] spoken words</d>).",
        STRUCTURED_PROMPT_INSTRUCTIONS,
    ]
    if advanced:
        system_parts.append(ADVANCED_PROMPT_INSTRUCTIONS)
    if clean_instruction:
        system_parts.append(
            "In-place revision: integrate the user's requested change into the clip's current prompt, return the "
            "complete rewritten structured clip, and return an updated 1-line summary in 'beat'."
        )
    if update_premise:
        system_parts.append(
            "Also return an updated 'premise' string reflecting the revised story direction so the Story Premise "
            "stays aligned with the user's change."
        )
    if story["format"].strip():
        system_parts.append(f"Creative format / style guidance: {story['format'].strip()}")
    if story["rules"].strip():
        system_parts.append("Story Direction / Rules:\n" + story["rules"].strip())
    if template_block:
        system_parts.append(template_block)
    system = "\n\n".join(system_parts)

    user_parts = []
    if story["title"].strip():
        user_parts.append(f"Story title: {story['title'].strip()}")
    if story["format"].strip():
        user_parts.append(f"Story format: {story['format'].strip()}")
    if story["premise"].strip():
        user_parts.append(f"Premise: {story['premise'].strip()}")
    if story["continuity_notes"].strip():
        user_parts.append(f"Continuity notes: {story['continuity_notes'].strip()}")
    if working.get("prompt"):
        user_parts.append(f"Shared style/direction: {working['prompt']}")

    cast_block = _format_cast_block(working, box_index=idx)
    if cast_block:
        user_parts.append(cast_block)
    ref_block = _format_ref_descriptions(working)
    if ref_block:
        user_parts.append(ref_block)

    if prev_indices:
        prev_lines = ["Live preceding clips (most recent last):"]
        for p_idx in prev_indices:
            p_box = boxes[p_idx]
            p_beat = str(p_box.get("beat") or "").strip()
            p_end = str(p_box.get("ending_summary") or "").strip()
            p_prompt = str(p_box.get("prompt") or "").strip()
            if len(p_prompt) > 400:
                p_prompt = p_prompt[:400].rstrip() + "..."
            pieces = [f"- Clip {p_idx + 1} ({p_box.get('id')})"]
            if p_beat:
                pieces.append(f"beat: {p_beat}")
            if p_end:
                pieces.append(f"ending: {p_end}")
            if p_prompt:
                pieces.append(f"prompt: {p_prompt}")
            prev_lines.append(" | ".join(pieces))
        user_parts.append("\n".join(prev_lines))

    frames = _box_visible_frames(box)
    dur_s = round(frames / FPS, 2)
    transition_desc = (
        "Starts a new scene" if box.get("new_scene")
        else ("Starts with a camera cut within the same scene" if is_fresh and immediate_prev_idx is not None
              else ("Opening clip" if is_fresh else "Continues seamlessly from the immediately preceding clip"))
    )
    join_note = (box.get("join") or {}).get("note") if isinstance(box.get("join"), dict) else ""
    clip_lines = [
        f"Target clip: Clip {idx + 1} ({box_id}), {dur_s}s ({frames} frames). {transition_desc}.",
    ]
    if join_note:
        clip_lines.append(f"Join cue: {join_note}")
    beat_text = str(box.get("beat") or "").strip()
    if beat_text:
        clip_lines.append(f"Beat to expand: {beat_text}")
    else:
        clip_lines.append("Beat: (empty — propose the natural next beat from the premise and preceding clips)")
    current_prompt = str(box.get("prompt") or "").strip()
    if clean_instruction:
        if current_prompt:
            clip_lines.append(f"Current clip prompt:\n{current_prompt}")
        clip_lines.append(
            "User revision instruction (overrides original premise — apply directly and return the complete rewritten "
            f"clip in the required structured JSON schema with shots[], not a flat prompt string): {clean_instruction}"
        )
        if update_premise:
            clip_lines.append("Update the 'premise' field so the Story Premise matches this revised direction.")
    expects_full_ref = (
        "subject_definitions:" in current_prompt
        or bool(cast_block)
        or bool(box.get("first") or box.get("last"))
        or bool(rules.mentions(current_prompt))
    )
    if expects_full_ref:
        clip_lines.append(
            "Full-Reference mode: this clip uses subjects/references — populate subject_definitions, summary "
            "(task_types + text), retention_analysis (one entry per defined subject/reference), style, shots, "
            "overall_soundscape, and non_diegetic_music ('N/A' if none)."
        )
    if advanced:
        clip_lines.append(
            "Advanced mode is ON (Singularity enhanced structure): structure each shot as a causal progression "
            "(composition/initial state -> trigger -> continuous action -> camera bound to action -> physical/lighting "
            "feedback -> end state) and populate all meaningful optional per-shot fields across action, camera, "
            "effects (only when real FX occur), lighting, acting (observable micro-actions), and continuity."
        )
    if box.get("first"):
        clip_lines.append(f"First frame reference: @{box['first']}")
    if box.get("last"):
        clip_lines.append(f"Last frame reference: @{box['last']}")
    user_parts.append("\n".join(clip_lines))

    if next_idx is not None:
        next_box = boxes[next_idx]
        next_transition = (
            "starts a new scene" if next_box.get("new_scene")
            else ("starts with a camera cut" if next_box.get("cut") else "continues seamlessly from this clip's ending")
        )
        next_beat = str(next_box.get("beat") or "").strip()
        boundary_line = f"Following clip boundary: Clip {next_idx + 1} {next_transition}."
        if next_beat:
            boundary_line += f" Upcoming next clip beat (for smooth flow only; do not play it yet): {next_beat}"
        user_parts.append(boundary_line)
    else:
        if box.get("loop_to_start") is True:
            first_beat = str(boxes[0].get("beat") or "").strip() if boxes else ""
            loop_line = (
                "Following clip boundary: this final clip loops seamlessly back into Clip 1's opening frame "
                "(guide motion, camera framing, and lighting smoothly back toward Clip 1's opening state without a sudden snap)."
            )
            if first_beat:
                loop_line += f" Clip 1 opening beat: {first_beat}"
            user_parts.append(loop_line)
        else:
            user_parts.append("Following clip boundary: final clip of the sequence.")
    user_parts.append(
        f"For `ending_summary`, write a concrete visual snapshot of the exact final frame after {dur_s}s "
        "(final subject positions, completed poses/expressions, updated prop states, final camera framing, and physical consequences)."
    )

    images = [img for img in story["idea_images"] if isinstance(img, dict)]
    if immediate_prev_idx is not None:
        prev_frame = _previous_rendered_frame(str(boxes[immediate_prev_idx].get("id") or ""), backend_ctx)
        if prev_frame is not None:
            images.append(prev_frame)

    min_max_length = ADVANCED_CLIP_MIN_MAX_LENGTH if advanced else STRUCTURED_CLIP_MIN_MAX_LENGTH
    user = "\n\n".join(user_parts)
    first_reply = await _call_backend(
        system,
        user,
        images,
        ctx=backend_ctx,
        response_format=response_format,
        min_max_length=min_max_length,
        seed_offset=0,
    )
    parsed_clip = _parse_clip_reply(first_reply, duration_s=dur_s)
    used_prose_fallback = False

    retry_reason = _needs_clip_retry(parsed_clip, advanced=advanced)
    if retry_reason is not None:
        retry_user = (
            user
            + f"\n\n{retry_reason} Reply with ONLY a valid structured JSON object matching: {json_example}."
        )
        retry_reply = await _call_backend(
            system,
            retry_user,
            images,
            ctx=backend_ctx,
            response_format=response_format,
            min_max_length=min_max_length,
            seed_offset=1,
        )
        second_clip = _parse_clip_reply(retry_reply, duration_s=dur_s)
        if second_clip is not None and (
            parsed_clip is None
            or (second_clip["structured"], _advanced_cue_count(second_clip["prompt"]))
            >= (parsed_clip["structured"], _advanced_cue_count(parsed_clip["prompt"]))
        ):
            parsed_clip = second_clip
        if parsed_clip is None:
            prose = _clean_prose(retry_reply) or _clean_prose(first_reply)
            if not prose or (prose.lstrip().startswith(("{", "[")) and isinstance(_extract_json(prose), (dict, list))):
                raise ValueError(f"Model returned an unusable reply for clip {box_id}.")
            used_prose_fallback = True
            notes.append("Model returned plain prose after retry; accepted directly as clip prompt.")
            parsed_clip = {
                "prompt": prose,
                "structured": False,
                "beat": "",
                "premise": "",
                "ending_summary": "",
                "cast": [],
                "place": "",
                "sound_note": "",
            }

    allowed, shared = _allowed_slots(working, box, backend_ctx)
    sound_note = _sanitize_mentions(parsed_clip["sound_note"], allowed, shared, notes=[]) if parsed_clip["sound_note"] else ""
    prompt_text = _sanitize_mentions(parsed_clip["prompt"], allowed, shared, notes=notes)

    final_prompt, cast_map, schedule = _apply_cast_bindings(
        working,
        box,
        idx,
        prompt_text,
        parsed_clip["cast"],
        parsed_clip["place"],
        allowed,
        shared,
    )
    effective_beat = parsed_clip.get("beat") or beat_text
    final_prompt = _ensure_canonical_h3_structure(
        final_prompt,
        sound_note=sound_note,
        advanced=advanced,
        beat=effective_beat,
        has_keyframe_anchor=bool(box.get("first") or box.get("last")),
    )

    ending_summary = parsed_clip["ending_summary"]
    box["prompt"] = final_prompt
    box["ending_summary"] = ending_summary
    box["story_outdated"] = False
    box["prompt_origin"] = "ai"
    if clean_instruction and parsed_clip.get("beat"):
        box["beat"] = parsed_clip["beat"]
    if update_premise and parsed_clip.get("premise"):
        story["premise"] = parsed_clip["premise"]
        working["story"] = story
    if cast_map:
        box["cast"] = cast_map
    elif "subject_definitions:" not in final_prompt:
        box.pop("cast", None)
    if schedule is not None:
        box["schedule"] = schedule

    return {
        "timeline": working,
        "box_id": box_id,
        "prompt": final_prompt,
        "beat": str(box.get("beat") or ""),
        "premise": str((working.get("story") or {}).get("premise") or ""),
        "ending_summary": ending_summary,
        "cast": parsed_clip["cast"],
        "place": parsed_clip["place"],
        "sound_note": sound_note,
        "used_prose_fallback": used_prose_fallback,
        "skipped": False,
        "notes": notes,
    }


async def ripple_downstream(
    timeline_dict: dict,
    from_box_id: str,
    *,
    rendered_ids=(),
    include_protected: bool = False,
    all_later: bool = False,
    backend_ctx=None,
) -> dict:
    """Rewrite eligible downstream `story_outdated` clips without cascade-blocking on single failures."""
    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    boxes = working.get("boxes")
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")
    if _box_index_by_id(working, from_box_id) is None:
        raise ValueError(f"Clip {from_box_id!r} was not found in the timeline.")

    rendered_set = {str(rid) for rid in (rendered_ids or ())}
    downstream = _downstream_indices(working, from_box_id, all_later=all_later)
    target_indices = [idx for idx in downstream if bool(boxes[idx].get("story_outdated"))]

    updated = []
    skipped = []
    failed = []
    notes = []
    job = _ctx_get(backend_ctx, "job")

    for step, idx in enumerate(target_indices, 1):
        box = working["boxes"][idx]
        bid = str(box.get("id") or f"box{idx + 1}")
        is_manual = box.get("prompt_origin") == "manual"
        is_rendered = bid in rendered_set

        if not include_protected and (is_manual or is_rendered):
            reason = (
                "manual_and_rendered"
                if (is_manual and is_rendered)
                else ("manual" if is_manual else "rendered")
            )
            skipped.append({"box_id": bid, "reason": reason, "manual": is_manual, "rendered": is_rendered})
            notes.append(f"Skipped clip {idx + 1} ({bid}): protected ({reason}).")
            continue

        if job is not None:
            job.report(f"Updating downstream clip {idx + 1} ({step} of {len(target_indices)})...")

        try:
            res = await expand_clip(working, bid, backend_ctx=backend_ctx, force=True)
            working = res["timeline"]
            updated.append(bid)
            notes.extend(res.get("notes") or [])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            failed.append({"box_id": bid, "error": str(exc)})
            notes.append(
                f"Clip {idx + 1} ({bid}): failed to update ({exc}); kept existing prompt and continued with following clips."
            )

    return {
        "timeline": working,
        "updated": updated,
        "skipped": skipped,
        "failed": failed,
        "notes": notes,
    }


def _resolve_sequence_folder(ctx) -> tuple[str | None, str | None, dict | None]:
    raw_seq = _ctx_get(ctx, "sequence")
    if raw_seq is not None:
        if not isinstance(raw_seq, str):
            raise ValueError("sequence must be a string.")
        seq = raw_seq.strip() or None
    else:
        seq = None
    if not seq:
        seq = _resolve_sequence_from_snapshot(_ctx_get(ctx, "snapshot"), _ctx_get(ctx, "timeline_id"))
    if not seq:
        return None, None, None
    seq_name = store.validate_name(seq)
    seq_root = os.path.realpath(nodes.sequences_root())
    folder = os.path.realpath(store.sequence_dir(seq_root, seq_name))
    if not folder_paths.is_within_directory(seq_root, folder):
        raise ValueError("H3 Sequence: sequence folder escapes sequences root.")
    if not os.path.isdir(folder):
        return seq_name, None, None
    try:
        manifest = store.load_manifest(folder)
    except (OSError, ValueError):
        return seq_name, None, None
    return seq_name, folder, manifest


def _resolve_clip_base_entry(
    folder: str | None,
    parsed,
    working: dict,
    manifest: dict | None,
    idx: int,
) -> tuple[str, dict] | None:
    """Resolve `(base_dir, base_entry)` for clip `idx` across native segments, `source_take`, and `freeze`."""
    if not folder or manifest is None:
        return None
    if parsed is not None and 0 <= idx < len(parsed.boxes):
        resolved = stacks._resolve_base_entry(folder, parsed, manifest, idx)
        if resolved is not None:
            return resolved
    boxes = working.get("boxes") or []
    if not 0 <= idx < len(boxes) or not isinstance(boxes[idx], dict):
        return None
    box = boxes[idx]
    freeze = box.get("freeze")
    if isinstance(freeze, dict) and freeze.get("source_take"):
        return stacks._find_take_by_created(folder, manifest, str(freeze["source_take"]))
    raw_source = box.get("source_take")
    if isinstance(raw_source, str) and raw_source.strip():
        return stacks._find_take_by_created(folder, manifest, raw_source.strip())
    box_id = str(box.get("id") or "")
    segments = (manifest or {}).get("segments") or []
    found = next((e for e in segments if isinstance(e, dict) and store.box_of(e) == box_id), None)
    if found is not None:
        return folder, found
    fallback = next(
        (e for e in segments if isinstance(e, dict) and e.get("index") == idx + 1 and store.box_of(e) in (None, box_id)),
        None,
    )
    return (folder, fallback) if fallback is not None else None


def _relative_sequence_path(seq_folder: str, directory: str, filename: str) -> str | None:
    if not seq_folder or not directory or not filename:
        return None
    candidate = os.path.realpath(os.path.join(directory, filename))
    if not os.path.isfile(candidate):
        return None
    if not folder_paths.is_within_directory(seq_folder, candidate):
        return None
    return os.path.relpath(candidate, seq_folder).replace("\\", "/")


def _build_chunk_media_spec(
    sequence: str | None,
    seq_folder: str | None,
    base_resolved: tuple[str, dict] | None,
    in_frame: int,
    out_frame: int,
) -> dict | None:
    """Build a validated `chunk_media` dict for `[in_frame, out_frame)` from native or split `source_take` footage."""
    if not sequence or not seq_folder or base_resolved is None:
        return None
    base_dir, base_entry = base_resolved
    if not isinstance(base_entry, dict):
        return None
    video = base_entry.get("video")
    if not isinstance(video, dict) or not video.get("file"):
        return None
    rel_video = _relative_sequence_path(seq_folder, base_dir, str(video["file"]))
    if rel_video is None:
        return None
    raw_fps = video.get("fps") or FPS
    try:
        fps = max(1, int(round(float(raw_fps))))
    except (TypeError, ValueError):
        fps = FPS
    rel_audio = ""
    stem = str(base_entry.get("stem") or "").strip()
    if stem:
        rel_st = _relative_sequence_path(seq_folder, base_dir, f"{stem}.safetensors")
        if rel_st is not None:
            rel_audio = rel_st
    if not rel_audio:
        rel_audio = rel_video
    return {
        "sequence": sequence,
        "video_file": rel_video,
        "audio_file": rel_audio,
        "start_frame": int(in_frame),
        "end_frame": int(out_frame),
        "fps": fps,
    }


def _resolve_effective_media_route(
    backend_ctx,
    chunk_media_mode: str | None,
    *,
    has_chunk_media: bool,
) -> tuple[str, dict]:
    base_settings = story_backend.load_ai_settings()
    ctx_settings = _ctx_get(backend_ctx, "settings")
    effective_settings = (
        story_backend._normalize_settings(ctx_settings, base=base_settings)
        if isinstance(ctx_settings, dict)
        else base_settings
    )
    req_mode = (
        story_backend._normalize_chunk_media_mode(chunk_media_mode)
        if chunk_media_mode is not None and str(chunk_media_mode).strip() != ""
        else effective_settings.get("chunk_media_mode", "auto")
    )
    snapshot = _ctx_get(backend_ctx, "snapshot")
    timeline_id = _ctx_get(backend_ctx, "timeline_id")
    active_backend = story_backend.resolve_backend(snapshot, timeline_id, effective_settings)
    pre_route = story_backend.resolve_chunk_media_mode(
        snapshot if active_backend == "comfy_node" else None,
        timeline_id if active_backend == "comfy_node" else None,
        requested_mode=req_mode,
    )
    if not has_chunk_media:
        pre_route = {
            "mode": "none",
            "reason": "No rendered clip video found · text-only draft",
            "clip_name": pre_route.get("clip_name", ""),
        }
    return req_mode, pre_route


def _format_chunk_history(history: list | None) -> str:
    if not history:
        return ""
    lines = []
    for item in history[-20:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        content = str(item.get("content") or item.get("text") or "").strip()
        instruction_txt = str(item.get("instruction") or "").strip()
        prompt_txt = str(item.get("prompt") or "").strip()
        note_txt = str(item.get("note") or "").strip()
        if role in ("user", "human"):
            msg = content or instruction_txt
            if msg:
                lines.append(f"- User: {msg}")
        elif role in ("assistant", "ai", "model"):
            parts = []
            if prompt_txt:
                parts.append(f"prompt: {prompt_txt}")
            elif content:
                parts.append(content)
            meta = []
            if item.get("exit_mode"):
                meta.append(f"exit_mode={item['exit_mode']}")
            if item.get("audio_mode"):
                meta.append(f"audio_mode={item['audio_mode']}")
            if isinstance(item.get("loosen_ref"), bool):
                meta.append(f"loosen_ref={str(item['loosen_ref']).lower()}")
            if meta:
                parts.append(f"({', '.join(meta)})")
            if note_txt:
                parts.append(f"note: {note_txt}")
            if parts:
                lines.append("- Assistant: " + " | ".join(parts))
        else:
            if instruction_txt:
                lines.append(f"- User: {instruction_txt}")
            if prompt_txt or note_txt or content:
                parts = []
                if prompt_txt:
                    parts.append(f"prompt: {prompt_txt}")
                elif content:
                    parts.append(content)
                if note_txt:
                    parts.append(f"note: {note_txt}")
                lines.append("- Assistant: " + " | ".join(parts))
    if not lines:
        return ""
    return "Previous refinement turns:\n" + "\n".join(lines)


def _parse_bool_flag(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "yes", "1"):
            return True
        if lowered in ("false", "no", "0"):
            return False
    return default


def _parse_chunk_edit_reply(
    reply: str,
    *,
    default_exit_mode: str,
    default_audio_mode: str,
    default_loosen_ref: bool,
) -> dict | None:
    data = _extract_json(reply)
    if not isinstance(data, dict):
        return None
    prompt = data.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return None

    raw_exit = str(data.get("exit_mode") or "").strip().lower()
    exit_mode = raw_exit if raw_exit in patches.EXIT_MODES else default_exit_mode

    raw_audio = str(data.get("audio_mode") or "").strip().lower()
    if raw_audio == "preserve_source":
        raw_audio = "keep_original"
    audio_mode = raw_audio if raw_audio in patches.VISUAL_AUDIO_MODES else default_audio_mode

    if "loosen_ref" in data:
        loosen_ref = _parse_bool_flag(data.get("loosen_ref"), default_loosen_ref)
    elif isinstance(data.get("ref_mode"), str):
        rm = data["ref_mode"].strip().lower()
        loosen_ref = True if rm == "no_video_ref" else (False if rm == "video_ref" else default_loosen_ref)
    else:
        loosen_ref = default_loosen_ref

    note = str(data.get("note") or "").strip()
    return {
        "prompt": prompt.strip(),
        "exit_mode": exit_mode,
        "audio_mode": audio_mode,
        "loosen_ref": loosen_ref,
        "note": note,
    }


def _parse_bridge_reply(reply: str) -> dict | None:
    data = _extract_json(reply)
    if not isinstance(data, dict):
        return None
    prompt = data.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    note = str(data.get("note") or "").strip()
    return {"prompt": prompt.strip(), "note": note}


def _box_trim_bounds(parsed, working: dict, idx: int, base_entry: dict | None) -> tuple[int, int, int, dict | None]:
    """Return `(trim_in, trim_end, base_frames, freeze)` in clip-local 24fps coordinates."""
    if parsed is not None and 0 <= idx < len(parsed.boxes):
        trim_in, trim_end, base_frames = stacks._box_trim(parsed, idx)
        freeze = stacks._box_freeze(parsed, idx)
        return trim_in, trim_end, base_frames, freeze
    box = working["boxes"][idx]
    freeze = box.get("freeze") if isinstance(box.get("freeze"), dict) else None
    if freeze is not None and type(freeze.get("frames")) is int and freeze["frames"] > 0:
        base_frames = freeze["frames"]
    elif base_entry is not None and type(base_entry.get("played")) is int and base_entry["played"] > 0:
        base_frames = int(base_entry["played"])
    elif base_entry is not None and type(base_entry.get("frames")) is int:
        base_frames = max(1, int(base_entry["frames"]) - int(base_entry.get("context_frames") or 0))
    else:
        base_frames = max(1, int(box.get("frames") or 107))
    raw_in = box.get("trim_in")
    trim_in = int(raw_in) if type(raw_in) is int and raw_in >= 0 else 0
    raw_out = box.get("trim_out")
    trim_end = min(base_frames, int(raw_out)) if type(raw_out) is int and raw_out > trim_in else base_frames
    return trim_in, trim_end, base_frames, freeze


def _clip_rendered_frames_and_ctx(
    parsed,
    working: dict,
    idx: int,
    base_entry: dict | None,
    *,
    context_frames: int = 39,
) -> tuple[int, int]:
    """Compute `(rendered_frames, base_ctx)` matching `timeline_node._render_ai_chunk_patch`."""
    box = working["boxes"][idx]
    if base_entry is not None:
        base_ctx = int(base_entry.get("context_frames") or 0)
        if type(base_entry.get("frames")) is int and base_entry["frames"] > base_ctx:
            return int(base_entry["frames"]) - base_ctx, base_ctx
        if type(base_entry.get("played")) is int and base_entry["played"] > 0:
            return int(base_entry["played"]), base_ctx
        video = base_entry.get("video")
        if isinstance(video, dict) and type(video.get("frames")) is int and video["frames"] > 0:
            fps = float(video.get("fps") or FPS)
            return max(1, round(int(video["frames"]) * FPS / fps)), base_ctx
    is_fresh = rules.is_fresh(parsed, idx) if (parsed is not None and idx < len(parsed.boxes)) else (idx == 0 or bool(box.get("cut")))
    base_ctx = 0 if is_fresh else max(0, int(context_frames))
    rendered = rules.played_frames(parsed, idx) if (parsed is not None and idx < len(parsed.boxes)) else max(1, int(box.get("frames") or 107))
    return rendered, base_ctx


def _save_bridge_keyframe_png(rgb_array, timeline_idx: int, label: str, side: str) -> dict:
    temp_root = os.path.realpath(folder_paths.get_temp_directory())
    cache_dir = os.path.join(temp_root, "h3c_bridge_keyframes")
    os.makedirs(cache_dir, exist_ok=True)
    img = Image.fromarray(rgb_array, mode="RGB")
    buf = stdlib_io.BytesIO()
    img.save(buf, format="PNG")
    png_bytes = buf.getvalue()
    digest = hashlib.sha256(png_bytes).hexdigest()
    filename = f"bf_{digest[:24]}_f{timeline_idx}.png"
    dest = os.path.join(cache_dir, filename)
    if not os.path.isfile(dest):
        tmp_path = f"{dest}.{secrets.token_hex(4)}.tmp"
        try:
            with open(tmp_path, "wb") as handle:
                handle.write(png_bytes)
            os.replace(tmp_path, dest)
        except BaseException:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise
    return {
        "file": {"filename": filename, "subfolder": "h3c_bridge_keyframes", "type": "temp"},
        "path": dest,
        "sha256": digest,
        "label": label,
        "frame": int(timeline_idx),
        "side": side,
    }


def _extract_bridge_edge_keyframes(
    folder: str | None,
    manifest: dict | None,
    parsed,
    working: dict,
    idx: int,
    side: str,
    *,
    count: int = BRIDGE_EDGE_KEYFRAMES,
) -> tuple[list[dict], str]:
    """Extract closing (`side='before'`) or opening (`side='after'`) keyframes via pure PyAV,
    respecting `trim_in`, `trim_out`, `source_take`, `freeze`, and composited `stack@` videos."""
    if not folder or manifest is None:
        return [], ""
    box = working["boxes"][idx]
    box_id = str(box.get("id") or f"box{idx + 1}")
    base_resolved = _resolve_clip_base_entry(folder, parsed, working, manifest, idx)
    base_entry = base_resolved[1] if base_resolved is not None else None
    trim_in, trim_end, base_frames, freeze = _box_trim_bounds(parsed, working, idx, base_entry)

    video_path = None
    fps = float(FPS)
    range_start = 0
    range_end = 0
    used_stack = False
    source_note = ""

    if base_resolved is not None:
        base_dir, main_entry = base_resolved
        stack_entry = None
        if parsed is not None and 0 <= idx < len(parsed.boxes):
            active = stacks._active_patches(folder, parsed, manifest, idx, main_entry)
            has_visual_patches = any(
                p.get("kind") in ("ai_chunk", "keyframe_chunk", "take") and pe is not None
                for p, _, pe in active
            )
            clip_id = parsed.boxes[idx].id
            has_layers = clip_id in parsed.layers and bool(stacks._takes(folder, parsed, manifest, clip_id)[0])
            if freeze is None or has_visual_patches or has_layers:
                # Only reuse a stack whose source fingerprint matches the current timeline edits.
                stack_entry = stacks._compose_clip(folder, parsed, manifest, idx, main_entry, base_dir, 16, True, make=False)
                if stack_entry is None and (has_visual_patches or has_layers):
                    try:
                        built = stacks.ensure_clip_stack(folder, parsed, manifest, idx, crf=16, partial=True)
                    except av.error.FFmpegError as err:
                        raise ValueError(f"Could not composite clip {box_id!r} stack: {err}") from None
                    if isinstance(built, dict) and built.get("stack") == clip_id:
                        stack_entry = built

        if stack_entry is not None and isinstance(stack_entry.get("video"), dict) and stack_entry["video"].get("file"):
            cand = os.path.realpath(os.path.join(folder, stack_entry["video"]["file"]))
            if os.path.isfile(cand) and folder_paths.is_within_directory(folder, cand):
                video_path = cand
                fps = float(stack_entry["video"].get("fps") or FPS)
                vis = int(stack_entry.get("played") or stack_entry.get("frames") or max(1, trim_end - trim_in))
                range_start, range_end = 0, max(1, vis)
                used_stack = True
                source_note = "composited stack"

        if video_path is None and isinstance(main_entry.get("video"), dict) and main_entry["video"].get("file"):
            cand = os.path.realpath(os.path.join(base_dir, main_entry["video"]["file"]))
            if os.path.isfile(cand) and folder_paths.is_within_directory(folder, cand):
                video_path = cand
                fps = float(main_entry["video"].get("fps") or FPS)
                if isinstance(freeze, dict) and freeze.get("source_frame") is not None:
                    sf = max(0, int(freeze["source_frame"]))
                    range_start, range_end = sf, sf + 1
                    source_note = f"freeze frame {sf}"
                else:
                    v_frames = main_entry["video"].get("frames")
                    max_24 = max(1, round(int(v_frames) * FPS / fps)) if type(v_frames) is int and v_frames > 0 else trim_end
                    range_start = max(0, min(trim_in, max_24 - 1))
                    range_end = max(range_start + 1, min(trim_end, max_24))
                    if trim_in > 0 or trim_end < base_frames or box.get("source_take"):
                        source_note = f"trimmed/split take [{range_start}, {range_end})"
                    else:
                        source_note = "base segment"

    if video_path is None or range_end <= range_start:
        return [], ""

    span = range_end - range_start
    edge_window = min(span, FPS)
    if side == "before":
        win_start = max(range_start, range_end - edge_window)
        local_indices = story_backend._keyframe_indices(win_start, range_end, count)
    else:
        win_end = min(range_end, range_start + edge_window)
        local_indices = story_backend._keyframe_indices(range_start, win_end, count)

    video_indices = (
        local_indices
        if abs(fps - FPS) < 1e-3
        else [round(f * fps / FPS) for f in local_indices]
    )
    try:
        decoded = media.read_frames(video_path, video_indices)
    except av.error.FFmpegError as err:
        raise ValueError(f"Could not decode clip {box_id!r} video: {err}") from None

    side_title = "Before" if side == "before" else "After"
    edge_word = "closing" if side == "before" else "opening"
    items = []
    for local_idx, vid_idx in zip(local_indices, video_indices):
        display_frame = (trim_in + local_idx) if used_stack else local_idx
        label = f"{side_title} clip ({box_id}) {edge_word} frame {display_frame} ({display_frame / FPS:.2f}s)"
        items.append(_save_bridge_keyframe_png(decoded[vid_idx], display_frame, label, side))
    return items, source_note


async def draft_chunk_edit(
    timeline_dict: dict,
    box_id: str,
    patch_id: str | None = None,
    *,
    patch_kind: str | None = None,
    instruction: str = "",
    history: list | None = None,
    in_frame: int | None = None,
    out_frame: int | None = None,
    exit_mode: str | None = None,
    audio_mode: str | None = None,
    loosen_ref: bool | None = None,
    current_prompt: str | None = None,
    context_frames: int = 39,
    chunk_media_mode: str | None = None,
    backend_ctx=None,
) -> dict:
    """Multi-turn AI Assist for editing a `[in_frame, out_frame)` chunk patch. Never queues GPU video generation."""
    if not isinstance(timeline_dict, dict):
        raise ValueError("timeline must be a JSON object.")
    working = copy.deepcopy(timeline_dict)
    boxes = working.get("boxes")
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")
    clean_box_id = str(box_id or "").strip()
    if not clean_box_id:
        raise ValueError("box_id is required.")
    idx = _box_index_by_id(working, clean_box_id)
    if idx is None:
        raise ValueError(f"Clip {clean_box_id!r} was not found in the timeline.")
    box = boxes[idx]

    patch = None
    clean_patch_id = str(patch_id or "").strip() or None
    if clean_patch_id is not None:
        for item in box.get("patches") or []:
            if isinstance(item, dict) and str(item.get("id") or "") == clean_patch_id:
                patch = item
                break
        if patch is None and (in_frame is None or out_frame is None):
            raise ValueError(f"Patch {clean_patch_id!r} was not found on clip {clean_box_id!r}.")

    eff_in = patch.get("in_frame") if (in_frame is None and patch is not None) else in_frame
    eff_out = patch.get("out_frame") if (out_frame is None and patch is not None) else out_frame
    if type(eff_in) is not int or type(eff_out) is not int:
        raise ValueError("Chunk edit requires integer in_frame and out_frame (or an existing patch_id).")
    if eff_in < 0 or eff_out <= eff_in:
        raise ValueError(f"Chunk range [{eff_in}, {eff_out}) is invalid.")

    raw_kind = patch_kind if patch_kind is not None else ((patch.get("kind") if patch else None) or "ai_chunk")
    eff_kind = str(raw_kind or "ai_chunk").strip().lower()
    if eff_kind not in patches.PATCH_KINDS:
        raise ValueError(f"patch_kind must be one of {patches.PATCH_KINDS!r}.")
    is_audio_patch = eff_kind == "audio_patch"

    raw_exit = exit_mode if exit_mode is not None else (patch.get("exit_mode") if patch else "keep_ending")
    default_exit_mode = str(raw_exit or "keep_ending").strip().lower()
    if default_exit_mode not in patches.EXIT_MODES:
        raise ValueError(f"exit_mode must be one of {patches.EXIT_MODES!r}.")

    raw_audio = audio_mode if audio_mode is not None else (patch.get("audio_mode") if patch else ("regenerate" if is_audio_patch else "keep_original"))
    default_audio_mode = str(raw_audio or ("regenerate" if is_audio_patch else "keep_original")).strip().lower()
    if default_audio_mode == "preserve_source":
        default_audio_mode = "keep_original"
    if is_audio_patch and default_audio_mode in patches.AUDIO_PATCH_MODES:
        default_audio_mode = "regenerate"
    if default_audio_mode not in patches.VISUAL_AUDIO_MODES:
        raise ValueError(f"audio_mode must be one of {patches.VISUAL_AUDIO_MODES!r}.")

    if loosen_ref is not None:
        if not isinstance(loosen_ref, bool):
            raise ValueError("loosen_ref must be a boolean.")
        default_loosen_ref = loosen_ref
    elif patch is not None:
        default_loosen_ref = str(patch.get("ref_mode") or "video_ref").strip().lower() == "no_video_ref"
    else:
        default_loosen_ref = False

    eff_prompt = str(
        current_prompt if current_prompt is not None else ((patch.get("prompt") if patch else "") or "")
    ).strip()

    if history is None:
        eff_history = copy.deepcopy(patch.get("ai_history")) if (patch and isinstance(patch.get("ai_history"), list)) else []
    else:
        if not isinstance(history, list):
            raise ValueError("history must be a list of conversation turns.")
        eff_history = history

    clean_instruction = str(instruction or "").strip()
    if not clean_instruction and not eff_history:
        raise ValueError("instruction is required.")

    parsed = _parse_timeline_safe(working)

    def _resolve_media_sync():
        with nodes.SEQUENCE_LOCK:
            seq_name, seq_folder, manifest = _resolve_sequence_folder(backend_ctx)
            base_res = _resolve_clip_base_entry(seq_folder, parsed, working, manifest, idx)
            base_ent = base_res[1] if base_res is not None else None
            cm = _build_chunk_media_spec(seq_name, seq_folder, base_res, eff_in, eff_out)
        req, pre = _resolve_effective_media_route(
            backend_ctx,
            chunk_media_mode,
            has_chunk_media=cm is not None,
        )
        return base_ent, cm, req, pre

    base_entry, chunk_media, req_mode, pre_route = await asyncio.to_thread(_resolve_media_sync)

    rendered_frames, base_ctx = _clip_rendered_frames_and_ctx(
        parsed, working, idx, base_entry, context_frames=context_frames
    )
    max_limit = int(working.get("max_frames") or patches.MAX_FRAMES)
    try:
        window = patches.compute_window(
            rendered_frames=rendered_frames,
            context_frames=base_ctx,
            in_frame=eff_in,
            out_frame=eff_out,
            exit_mode=default_exit_mode,
            max_frames=patches.MAX_FRAMES,
            carry_budget=max(patches.GRID_BASE, int(context_frames)),
        )
    except ValueError:
        if max_limit > patches.MAX_FRAMES:
            window = patches.compute_window(
                rendered_frames=rendered_frames,
                context_frames=base_ctx,
                in_frame=eff_in,
                out_frame=eff_out,
                exit_mode=default_exit_mode,
                max_frames=max_limit,
                carry_budget=max(patches.GRID_BASE, int(context_frames)),
            )
        else:
            raise

    story = _story_meta(working)
    template_block = story_templates.load_prompt_block(story["template"])
    if is_audio_patch:
        json_example = (
            '{"prompt": "...", "exit_mode": "keep_ending", "audio_mode": "regenerate", '
            '"loosen_ref": true, "note": "..."}'
        )
        system_parts = [
            "You are MiniMax H3's Audio Patch AI Assistant. You draft a concise, ready-to-render AUDIO-ONLY prompt "
            "to re-synthesize ONLY the soundtrack over a selected sub-clip range `[in_frame, out_frame)` while the "
            "existing video frames remain completely frozen.",
            "Reference rule: NEVER write `@chunk`, `@imageN`, or `@videoN` — video tokens are frozen in audio-only "
            "mode. You may mention connected voice/audio reference slots (`@audio1`–`@audio3`) when appropriate.",
            "Prompt guidance: Focus strictly on sound design — spoken dialogue (wrapped in "
            "`<d>[Language] spoken words</d>`), vocal delivery/tone, room ambience, footsteps, foley, sound effects, "
            "and musical cues synced to the on-screen action. Avoid describing new visual blocking or camera moves.",
            "Always set `exit_mode` to `\"keep_ending\"`, `audio_mode` to `\"regenerate\"`, and `loosen_ref` to `true`.",
            f"Reply with a single flat JSON object: {json_example}.",
            "Put a brief 1-sentence explanation of your audio edit in `note`.",
        ]
    else:
        json_example = (
            '{"prompt": "...", "exit_mode": "keep_ending", "audio_mode": "keep_original", '
            '"loosen_ref": false, "note": "..."}'
        )
        system_parts = [
            "You are MiniMax H3's Chunk Edit AI Assistant. You draft a concise, ready-to-render prompt and render settings "
            "to re-render ONLY a selected sub-clip chunk `[in_frame, out_frame)` of an existing video clip.",
            "Reference rule: ALWAYS refer to the selected original video chunk as `@chunk` (NEVER write raw `@video1` — "
            "H3 maps `@chunk` to `<Video 1>` automatically and shifts any external `@videoN` references).",
            "If you set `loosen_ref` to `true`, omit `@chunk` so H3 generates fresh motion/lip-sync unconstrained by the "
            "original chunk video reference.",
            "Mode recommendation rules:\n"
            "- Set `exit_mode` to `\"continue_to_end\"` when the edit makes a major blocking, camera, staging, lighting, "
            "costume, or prop change that should carry forward to the end of the clip instead of snapping back to the "
            "original ending; otherwise use `\"keep_ending\"` for localized fixes that blend smoothly back into the tail.\n"
            "- Set `loosen_ref` to `true` (and `audio_mode` to `\"regenerate\"`) when changing spoken dialogue / lip-sync "
            "or replacing subject motion substantially so the original footage reference does not fight the new speech or "
            "blocking; otherwise keep `loosen_ref` `false`.\n"
            "- Set `audio_mode` to `\"keep_original\"` for visual-only edits, or `\"regenerate\"` when dialogue, voice, "
            "foley, or sound effects must change.",
            f"Reply with a single flat JSON object: {json_example}.",
            "Write natural visual prose in `prompt`, wrap any spoken dialogue in `<d>[Language] spoken words</d>`, "
            "and put a brief 1-sentence explanation of your edit and mode choices in `note`.",
        ]
    if story["format"].strip():
        system_parts.append(f"Creative format / style guidance: {story['format'].strip()}")
    if story["rules"].strip():
        system_parts.append("Story Direction / Rules:\n" + story["rules"].strip())
    if template_block:
        system_parts.append(template_block)
    system = "\n\n".join(system_parts)

    user_parts = []
    if story["title"].strip():
        user_parts.append(f"Story title: {story['title'].strip()}")
    if story["premise"].strip():
        user_parts.append(f"Premise: {story['premise'].strip()}")
    if story["continuity_notes"].strip():
        user_parts.append(f"Continuity notes: {story['continuity_notes'].strip()}")
    if working.get("prompt"):
        user_parts.append(f"Shared style/direction: {working['prompt']}")

    cast_block = _format_cast_block(working, box_index=idx)
    if cast_block:
        user_parts.append(cast_block)
    ref_block = _format_ref_descriptions(working)
    if ref_block:
        user_parts.append(ref_block)

    clip_dur_s = rendered_frames / FPS
    chunk_frames = eff_out - eff_in
    chunk_dur_s = chunk_frames / FPS
    snapped_dur_s = max(0, window.snapped_end - window.snapped_start) / FPS
    clip_lines = [
        f"Target clip: Clip {idx + 1} ({clean_box_id}), total duration {clip_dur_s:.2f}s ({rendered_frames} frames).",
        f"Selected chunk range: frames [{eff_in}, {eff_out}) ({eff_in / FPS:.2f}s–{eff_out / FPS:.2f}s, {chunk_dur_s:.2f}s / {chunk_frames} frames).",
        *(
            ["Patch kind: audio_patch (audio-only re-synthesis; video frames stay frozen)."]
            if is_audio_patch
            else [
                f"Snapped H3 17-frame patch window: frames [{window.snapped_start}, {window.snapped_end}) ({snapped_dur_s:.2f}s; "
                f"prefix_pin={window.has_prefix_pin}, suffix_pin={window.has_suffix_pin}, full_clip={window.is_full_clip})."
            ]
        ),
        f"Current patch settings: exit_mode={default_exit_mode}, audio_mode={default_audio_mode}, loosen_ref={str(default_loosen_ref).lower()}.",
    ]
    beat_text = str(box.get("beat") or "").strip()
    if beat_text:
        clip_lines.append(f"Clip beat: {beat_text}")
    box_prompt = str(box.get("prompt") or "").strip()
    if box_prompt:
        clip_lines.append(f"Clip prompt:\n{box_prompt}")
    ending_summary = str(box.get("ending_summary") or "").strip()
    if ending_summary:
        clip_lines.append(f"Clip ending summary: {ending_summary}")
    if eff_prompt:
        clip_lines.append(f"Current patch draft prompt:\n{eff_prompt}")
    user_parts.append("\n".join(clip_lines))

    history_block = _format_chunk_history(eff_history)
    if history_block:
        user_parts.append(history_block)

    if clean_instruction:
        user_parts.append(f"User edit instruction: {clean_instruction}")
    else:
        user_parts.append("Refine the patch prompt based on the conversation above.")

    user = "\n\n".join(user_parts)
    media_route = {}
    first_reply = await _call_backend(
        system,
        user,
        (),
        ctx=backend_ctx,
        response_format=CHUNK_EDIT_RESPONSE_FORMAT,
        seed_offset=0,
        chunk_media=chunk_media,
        chunk_media_mode=req_mode,
        media_route_out=media_route,
    )
    parsed_edit = _parse_chunk_edit_reply(
        first_reply,
        default_exit_mode=default_exit_mode,
        default_audio_mode=default_audio_mode,
        default_loosen_ref=default_loosen_ref,
    )
    used_prose_fallback = False

    if parsed_edit is None:
        retry_user = user + f"\n\nPlease reply with ONLY a valid JSON object: {json_example}."
        retry_reply = await _call_backend(
            system,
            retry_user,
            (),
            ctx=backend_ctx,
            response_format=CHUNK_EDIT_RESPONSE_FORMAT,
            seed_offset=1,
            chunk_media=chunk_media,
            chunk_media_mode=req_mode,
            media_route_out=media_route,
        )
        parsed_edit = _parse_chunk_edit_reply(
            retry_reply,
            default_exit_mode=default_exit_mode,
            default_audio_mode=default_audio_mode,
            default_loosen_ref=default_loosen_ref,
        )
        if parsed_edit is None:
            prose = _clean_prose(retry_reply) or _clean_prose(first_reply)
            if not prose or (prose.lstrip().startswith(("{", "[")) and isinstance(_extract_json(prose), (dict, list))):
                raise ValueError(f"Model returned an unusable chunk edit reply for clip {clean_box_id}.")
            used_prose_fallback = True
            parsed_edit = {
                "prompt": prose,
                "exit_mode": default_exit_mode,
                "audio_mode": default_audio_mode,
                "loosen_ref": default_loosen_ref,
                "note": "Model returned plain prose after retry; accepted directly as patch prompt.",
            }

    allowed, shared = _allowed_slots(working, box, backend_ctx)
    sanitize_notes = []
    max_ext_videos = rules.MAX_REF_VIDEOS if parsed_edit["loosen_ref"] else (rules.MAX_REF_VIDEOS - 1)
    final_prompt = _sanitize_mentions(
        parsed_edit["prompt"],
        allowed,
        shared,
        notes=sanitize_notes,
        max_videos=max_ext_videos,
    )
    note_parts = [parsed_edit["note"]] if parsed_edit["note"] else []
    note_parts.extend(sanitize_notes)
    final_note = " ".join(part for part in note_parts if part).strip()

    final_media_route = dict(media_route) if media_route else dict(pre_route)
    if chunk_media is None:
        final_media_route = dict(pre_route)

    return {
        "ok": True,
        "prompt": final_prompt,
        "exit_mode": parsed_edit["exit_mode"],
        "audio_mode": parsed_edit["audio_mode"],
        "loosen_ref": parsed_edit["loosen_ref"],
        "note": final_note,
        "media_route": final_media_route,
        "window": {
            "in_frame": eff_in,
            "out_frame": eff_out,
            "snapped_start": window.snapped_start,
            "snapped_end": window.snapped_end,
            "has_prefix_pin": window.has_prefix_pin,
            "has_suffix_pin": window.has_suffix_pin,
            "is_full_clip": window.is_full_clip,
        },
        "used_prose_fallback": used_prose_fallback,
    }


async def draft_bridge_prompt(
    timeline_dict: dict,
    before_box_id: str | None,
    after_box_id: str,
    *,
    instruction: str = "",
    bridge_frames: int | None = None,
    backend_ctx=None,
) -> dict:
    """Draft a transition bridge prompt from closing keyframes of `before` and opening keyframes of `after` via PyAV."""
    if not isinstance(timeline_dict, dict):
        raise ValueError("timeline must be a JSON object.")
    working = copy.deepcopy(timeline_dict)
    boxes = working.get("boxes")
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")

    clean_after_id = str(after_box_id or "").strip()
    if not clean_after_id:
        raise ValueError("after_box_id is required.")
    after_idx = _box_index_by_id(working, clean_after_id)
    if after_idx is None:
        raise ValueError(f"After clip {clean_after_id!r} was not found in the timeline.")

    parsed = _parse_timeline_safe(working)
    clean_before_id = str(before_box_id or "").strip()
    if not clean_before_id:
        prev_idx = rules.previous_index(parsed, after_idx) if (parsed is not None and after_idx < len(parsed.boxes)) else (after_idx - 1 if after_idx > 0 else None)
        if prev_idx is None:
            raise ValueError("before_box_id is required.")
        before_idx = prev_idx
        clean_before_id = str(boxes[before_idx].get("id") or "")
    else:
        before_idx = _box_index_by_id(working, clean_before_id)
        if before_idx is None:
            raise ValueError(f"Before clip {clean_before_id!r} was not found in the timeline.")

    if clean_before_id == clean_after_id:
        raise ValueError("before_box_id and after_box_id must be different clips.")

    before_box = boxes[before_idx]
    after_box = boxes[after_idx]

    def _extract_edges_sync():
        with nodes.SEQUENCE_LOCK:
            _, seq_folder, manifest = _resolve_sequence_folder(backend_ctx)
            b_imgs, b_src = _extract_bridge_edge_keyframes(seq_folder, manifest, parsed, working, before_idx, "before")
            a_imgs, a_src = _extract_bridge_edge_keyframes(seq_folder, manifest, parsed, working, after_idx, "after")
        return b_imgs, b_src, a_imgs, a_src

    before_imgs, before_src, after_imgs, after_src = await asyncio.to_thread(_extract_edges_sync)
    edge_images = [*before_imgs, *after_imgs]

    eff_bridge_frames = bridge_frames
    if eff_bridge_frames is None:
        for br in working.get("bridges") or []:
            if isinstance(br, dict) and str(br.get("before") or "") == clean_after_id and type(br.get("frames")) is int:
                eff_bridge_frames = br["frames"]
                break

    story = _story_meta(working)
    template_block = story_templates.load_prompt_block(story["template"])
    json_example = '{"prompt": "...", "note": "..."}'
    system_parts = [
        "You write one concise MiniMax H3 insertion-bridge prompt that connects the closing moments of the BEFORE clip "
        "smoothly into the opening moments of the AFTER clip.",
        "H3 insertion bridges render between the carried tail of BEFORE and the frozen opening of AFTER without external "
        "reference slots: describe subjects, clothing, setting, camera movement, lighting change, and continuous soundscape "
        "directly in natural visual prose. Do NOT include `@imageN`, `@videoN`, `@audioN`, or `@chunk` tags.",
        f"Reply with a single flat JSON object: {json_example}.",
        "Put the ready-to-render bridge transition prompt in `prompt`, and a concise 1-sentence director's note in `note`.",
    ]
    if story["format"].strip():
        system_parts.append(f"Creative format / style guidance: {story['format'].strip()}")
    if story["rules"].strip():
        system_parts.append("Story Direction / Rules:\n" + story["rules"].strip())
    if template_block:
        system_parts.append(template_block)
    system = "\n\n".join(system_parts)

    user_parts = []
    if story["title"].strip():
        user_parts.append(f"Story title: {story['title'].strip()}")
    if story["premise"].strip():
        user_parts.append(f"Premise: {story['premise'].strip()}")
    if story["continuity_notes"].strip():
        user_parts.append(f"Continuity notes: {story['continuity_notes'].strip()}")
    if working.get("prompt"):
        user_parts.append(f"Shared style/direction: {working['prompt']}")

    cast_block = _format_cast_block(working, include_refs=False)
    if cast_block:
        user_parts.append(cast_block)

    if eff_bridge_frames:
        user_parts.append(f"Bridge length: {eff_bridge_frames} frames ({eff_bridge_frames / FPS:.2f}s).")

    before_lines = [f"BEFORE clip: Clip {before_idx + 1} ({clean_before_id})"]
    if before_src:
        before_lines.append(f"Visual source: {before_src} ({len(before_imgs)} closing keyframe(s) attached)")
    if str(before_box.get("beat") or "").strip():
        before_lines.append(f"Beat: {str(before_box['beat']).strip()}")
    if str(before_box.get("prompt") or "").strip():
        before_lines.append(f"Prompt: {str(before_box['prompt']).strip()}")
    if str(before_box.get("ending_summary") or "").strip():
        before_lines.append(f"Ending summary: {str(before_box['ending_summary']).strip()}")
    user_parts.append("\n".join(before_lines))

    after_lines = [f"AFTER clip: Clip {after_idx + 1} ({clean_after_id})"]
    if after_src:
        after_lines.append(f"Visual source: {after_src} ({len(after_imgs)} opening keyframe(s) attached)")
    if str(after_box.get("beat") or "").strip():
        after_lines.append(f"Beat: {str(after_box['beat']).strip()}")
    if str(after_box.get("prompt") or "").strip():
        after_lines.append(f"Prompt: {str(after_box['prompt']).strip()}")
    join_note = (after_box.get("join") or {}).get("note") if isinstance(after_box.get("join"), dict) else ""
    if join_note:
        after_lines.append(f"Join cue: {join_note}")
    user_parts.append("\n".join(after_lines))

    clean_instruction = str(instruction or "").strip()
    if clean_instruction:
        user_parts.append(f"User bridge direction: {clean_instruction}")
    else:
        user_parts.append("Draft a seamless visual and audio transition prompt bridging BEFORE into AFTER.")

    user = "\n\n".join(user_parts)
    first_reply = await _call_backend(
        system,
        user,
        edge_images,
        ctx=backend_ctx,
        response_format=BRIDGE_DRAFT_RESPONSE_FORMAT,
        seed_offset=0,
    )
    parsed_bridge = _parse_bridge_reply(first_reply)
    used_prose_fallback = False

    if parsed_bridge is None:
        retry_user = user + f"\n\nPlease reply with ONLY a valid JSON object: {json_example}."
        retry_reply = await _call_backend(
            system,
            retry_user,
            edge_images,
            ctx=backend_ctx,
            response_format=BRIDGE_DRAFT_RESPONSE_FORMAT,
            seed_offset=1,
        )
        parsed_bridge = _parse_bridge_reply(retry_reply)
        if parsed_bridge is None:
            prose = _clean_prose(retry_reply) or _clean_prose(first_reply)
            if not prose or (prose.lstrip().startswith(("{", "[")) and isinstance(_extract_json(prose), (dict, list))):
                raise ValueError(f"Model returned an unusable bridge draft reply for {clean_before_id} -> {clean_after_id}.")
            used_prose_fallback = True
            parsed_bridge = {
                "prompt": prose,
                "note": "Model returned plain prose after retry; accepted directly as bridge prompt.",
            }

    stripped_bridge = rules._strip_chunk_mention(parsed_bridge["prompt"])
    no_refs = {"image": set(), "audio": set(), "video": set(), "video_audio": set()}
    no_shared = {"image": set(), "audio": set(), "video": set()}
    bridge_prompt = _sanitize_mentions(stripped_bridge, no_refs, no_shared, notes=[]).strip()
    return {
        "ok": True,
        "prompt": bridge_prompt,
        "note": parsed_bridge["note"],
        "before_box_id": clean_before_id,
        "after_box_id": clean_after_id,
        "keyframes": {
            "before": [im["frame"] for im in before_imgs],
            "after": [im["frame"] for im in after_imgs],
        },
        "used_prose_fallback": used_prose_fallback,
    }


def _resolve_timeline_from_body(body: dict) -> tuple[dict, str | None]:
    project_id = str(body.get("project_id") or "").strip()
    raw_timeline = body.get("timeline")
    raw_seq = body.get("sequence")
    sequence = raw_seq.strip() if isinstance(raw_seq, str) and raw_seq.strip() else None

    if raw_timeline is None and project_id:
        current = project_store.load_current(project_id)
        if current is None:
            raise ValueError(f"Project {project_id!r} not found.")
        raw_timeline = current.get("timeline")
        if sequence is None:
            cur_seq = current.get("sequence")
            sequence = cur_seq.strip() if isinstance(cur_seq, str) and cur_seq.strip() else None
    elif sequence is None and project_id:
        current = project_store.load_current(project_id)
        if isinstance(current, dict):
            cur_seq = current.get("sequence")
            sequence = cur_seq.strip() if isinstance(cur_seq, str) and cur_seq.strip() else None

    if sequence is None:
        snapshot = _resolve_snapshot_from_body(body)
        sequence = _resolve_sequence_from_snapshot(snapshot, body.get("timeline_id"))

    if isinstance(raw_timeline, str):
        try:
            raw_timeline = json.loads(raw_timeline)
        except json.JSONDecodeError as err:
            raise ValueError(f"timeline JSON could not be parsed: {err.msg}") from None
    if not isinstance(raw_timeline, dict):
        raise ValueError("Request needs a timeline JSON object (or a valid project_id).")
    return raw_timeline, sequence


def _resolve_snapshot_from_body(body: dict) -> dict | None:
    for key in ("snapshot", "prompt"):
        val = body.get(key)
        if isinstance(val, dict):
            return val
    workflow = body.get("workflow")
    if isinstance(workflow, dict):
        if isinstance(workflow.get("workflow_api"), dict):
            return workflow["workflow_api"]
        if any(isinstance(v, dict) and "class_type" in v for v in workflow.values()):
            return workflow
    project_id = str(body.get("project_id") or "").strip()
    if project_id:
        snap = project_store.load_workflow_snapshot(project_id)
        if isinstance(snap, dict) and isinstance(snap.get("workflow_api"), dict):
            return snap["workflow_api"]
    return None


class WriterJob:
    """One background Story job (`outline`, `expand`, `ripple`, or `still_prompts`)."""

    def __init__(self, kind: str, project_id: str = "", request_id: str | None = None, client: str = ""):
        self.id = secrets.token_urlsafe(12)
        self.kind = kind
        self.project_id = project_id
        self.request_id = str(request_id).strip() if request_id else ""
        self.client = str(client or "")
        self.state = "running"
        self.progress = f"Starting {kind}..."
        self.notes = []
        self.result = None
        self.error = None
        self.task = None
        self.ended = None
        self.ctx = None
        self.comfy = None
        self.still_plan = None

    def report(self, message: str):
        self.progress = str(message)

    def view(self) -> dict:
        payload = {
            "id": self.id,
            "kind": self.kind,
            "state": self.state,
            "progress": self.progress,
            "notes": list(self.notes),
        }
        if self.project_id:
            payload["project_id"] = self.project_id
        if self.request_id:
            payload["request_id"] = self.request_id
        if self.kind == "still_prompts" and isinstance(self.still_plan, dict) and "source" in self.still_plan:
            payload["source"] = copy.deepcopy(self.still_plan["source"])
        if self.result is not None:
            payload["result"] = self.result
        if self.error is not None:
            payload["error"] = self.error
        return payload


class WriterJobs:
    """Manages active & recent Story jobs (`outline`, `expand`, `ripple`, `check`, `still_prompts`)."""

    def __init__(self, keep: int = KEEP_SECONDS, comfy=None):
        self.keep = keep
        self.comfy = comfy or story_vram.Comfy()
        self.jobs: dict[str, object] = {}
        self.updated = lambda job: None

    def forget(self):
        now = time.monotonic()
        self.jobs = {
            jid: job for jid, job in self.jobs.items()
            if job.ended is None or now - job.ended < self.keep
        }

    def busy(self):
        running = next((job for job in self.jobs.values() if job.state == "running"), None)
        if running is not None:
            return {"ok": False, "error": BUSY}
        return None

    def _build_ctx(self, body: dict, job: WriterJob, sequence: str | None) -> dict:
        return {
            "snapshot": _resolve_snapshot_from_body(body),
            "timeline_id": body.get("timeline_id"),
            "settings": body.get("settings") if isinstance(body.get("settings"), dict) else None,
            "comfy": self.comfy,
            "job": job,
            "sequence": sequence,
            "connected_images": body.get("connected_images"),
            "connected_audios": body.get("connected_audios"),
            "connected_videos": body.get("connected_videos"),
        }

    def _launch(self, kind: str, project_id: str, coro_factory, *, request_id=None, client="", extra_setup=None):
        job = WriterJob(kind, project_id=project_id, request_id=request_id, client=client)
        job.comfy = self.comfy
        if callable(extra_setup):
            extra_setup(job)
        self.jobs[job.id] = job

        async def _runner():
            try:
                result = await coro_factory(job)
                if isinstance(result, dict):
                    for note in result.get("notes") or ():
                        if note not in job.notes:
                            job.notes.append(note)
                job.result = result
                partial = bool(isinstance(result, dict) and result.get("failed"))
                job.state = "partial" if partial else "done"
                job.progress = "Done with warnings." if partial else "Done."
            except asyncio.CancelledError:
                job.state = "cancelled"
                job.progress = "Cancelled."
            except ValueError as err:
                job.state = "failed"
                job.error = str(err)
                job.progress = "Failed."
            except Exception:
                logging.error("H3 Story writer (%s) failed.\n%s", kind, traceback.format_exc())
                job.state = "failed"
                job.error = "Story writer failed unexpectedly; check the ComfyUI console for details."
                job.progress = "Failed."
            finally:
                job.ended = time.monotonic()
                self.updated(job)

        job.task = asyncio.get_running_loop().create_task(_runner())
        return {"ok": True, "job": job.id, "kind": kind}

    def start_outline(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The outline request must be a JSON object.")
            tl, sequence = _resolve_timeline_from_body(body)
            total_seconds = float(0 if body.get("total_seconds") is None else body.get("total_seconds"))
            context_frames = int(39 if body.get("context_frames") is None else body.get("context_frames"))
            if total_seconds < 0:
                raise ValueError("total_seconds must be non-negative.")
            if context_frames < 0:
                raise ValueError("context_frames must be non-negative.")
        except (ValueError, TypeError) as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()
        return self._launch(
            "outline",
            project_id,
            lambda job: outline(
                tl,
                total_seconds=total_seconds,
                context_frames=context_frames,
                backend_ctx=self._build_ctx(body, job, sequence),
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )

    def start_expand(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The expand request must be a JSON object.")
            tl, sequence = _resolve_timeline_from_body(body)
            box_id = str(body.get("box_id") or "").strip()
            if not box_id:
                raise ValueError("box_id is required.")
            force = bool(body.get("force", False))
            instruction = str(body.get("instruction") or "").strip()
            update_premise = bool(body.get("update_premise", False))
            advanced = bool(body.get("advanced", False))
        except (ValueError, TypeError) as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()
        return self._launch(
            "expand",
            project_id,
            lambda job: expand_clip(
                tl,
                box_id,
                backend_ctx=self._build_ctx(body, job, sequence),
                force=force,
                instruction=instruction,
                update_premise=update_premise,
                advanced=advanced,
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )

    def start_ripple(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The ripple request must be a JSON object.")
            tl, sequence = _resolve_timeline_from_body(body)
            from_box_id = str(body.get("from_box_id") or "").strip()
            if not from_box_id:
                raise ValueError("from_box_id is required.")
            include_protected = bool(body.get("include_protected", False))
            all_later = bool(body.get("all_later", False))
            raw_rendered = body.get("rendered_ids")
            rendered_ids = set(str(r) for r in raw_rendered) if isinstance(raw_rendered, (list, tuple, set)) else set()
            rendered_ids |= _rendered_box_ids_from_sequence(sequence)
        except (ValueError, TypeError) as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()
        return self._launch(
            "ripple",
            project_id,
            lambda job: ripple_downstream(
                tl,
                from_box_id,
                rendered_ids=rendered_ids,
                include_protected=include_protected,
                all_later=all_later,
                backend_ctx=self._build_ctx(body, job, sequence),
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )

    def start_check(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        if self.comfy.busy():
            return {"ok": False, "error": story_check.RENDERING}
        try:
            if not isinstance(body, dict):
                raise ValueError("The check request must be a JSON object.")
            ctx = story_check.read(
                body.get("prompt"),
                body.get("story"),
                body.get("boxes"),
                timeline_id=body.get("timeline_id") or body.get("timeline"),
                settings=body.get("settings"),
                sequence=body.get("sequence"),
            )
        except ValueError as err:
            return {"ok": False, "error": str(err)}
        job = story_check.CheckJob(ctx, str(body.get("client") or ""), str(body.get("project_id") or body.get("graph") or ""))
        job.agent_request_id = str(body.get("request_id") or "").strip() or None
        job.updated = lambda item: self.updated(item)
        self.jobs[job.id] = job
        job.task = asyncio.get_running_loop().create_task(story_check.run(self, job))
        return {"ok": True, "job": job.id, "timeline": ctx.timeline_id, "kind": "check"}

    def start_still_prompts(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The still prompt request must be a JSON object.")
            ctx, prepared = still_prompt_preparation.read(body)
        except ValueError as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()

        def _setup(job):
            job.ctx = ctx
            job.still_plan = prepared
            job.report("Preparing still prompts...")

        started = self._launch(
            "still_prompts",
            project_id,
            lambda job: still_prompt_preparation.convert(job, ctx),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
            extra_setup=_setup,
        )
        started["timeline"] = ctx.timeline_id
        return started

    def poll(self, job_id: str, *, request_id: str | None = None) -> dict | None:
        self.forget()
        job = self.jobs.get(job_id) if job_id else None
        if job is None and request_id:
            target_req = str(request_id).strip()
            for candidate in reversed(list(self.jobs.values())):
                cand_req = getattr(candidate, "request_id", None) or getattr(candidate, "agent_request_id", None)
                if cand_req and cand_req == target_req:
                    job = candidate
                    break
        return job.view() if job is not None else None

    def cancel(self, job_id: str) -> dict | None:
        job = self.jobs.get(job_id)
        if job is None:
            return None
        if job.state != "running" or job.task is None or getattr(job, "releasing", False):
            return {"ok": False}
        job.task.cancel()
        return {"ok": True}


WRITER_JOBS = WriterJobs()
