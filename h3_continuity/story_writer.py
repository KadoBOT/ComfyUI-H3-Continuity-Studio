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
import sys
import time
import traceback

import av
import folder_paths
from PIL import Image

from . import (
    camera_catalog,
    entity_continuity,
    media,
    nodes,
    patches,
    project_store,
    prompt_fields,
    prompt_spec,
    stacks,
    still_prompt_preparation,
    store,
    story_backend,
    story_bible,
    story_check,
    story_templates,
    story_vram,
    timeline as rules,
    visual_boxes as visual_boxes_mod,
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
VALID_PACINGS = ("auto", "fast", "balanced", "slow")
VALID_DIALOGUE_MODES = ("auto", "none", "minimal", "dialogue")
VALID_PROMPT_DETAILS = ("standard", "advanced")
VALID_WRITE_SCOPES = ("full", "empty_prompts", "unrendered")
VALID_CAST_MODES = ("sync", "generate", "extract")
MAX_CONTEXT_REF_IMAGES = 8
PACING_GUIDANCE = {
    "fast": "Fast pacing: keep clips brisk and kinetic (typically 2–4 seconds per clip with punchy cuts).",
    "balanced": "Balanced pacing: steady narrative cadence (typically 4–6 seconds per clip).",
    "slow": "Slow / cinematic pacing: lingering, atmospheric holds and deliberate movement (typically 6–10 seconds per clip).",
}


def _strict_obj(properties: dict) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_CAST_LOOK_SCHEMA = _strict_obj({
    "from": {"type": "string"},
    "description": {"type": "string"},
    "pictures": {"type": "array", "items": {"type": "string"}},
})

_CAST_UPSERT_SCHEMA = _strict_obj({
    "id": {"type": "string"},
    "name": {"type": "string"},
    "kind": {"type": "string"},
    "description": {"type": "string"},
    "voice": {"type": "string"},
    "pictures": {"type": "array", "items": {"type": "string"}},
    "looks": {"type": "array", "items": _CAST_LOOK_SCHEMA},
})

_CAST_UPDATES_SCHEMA = _strict_obj({
    "upsert": {"type": "array", "items": _CAST_UPSERT_SCHEMA},
    "remove": {"type": "array", "items": {"type": "string"}},
    "style": {"type": "string"},
})

_SUGGESTION_SCHEMA = _strict_obj({
    "what": {"type": "string"},
    "why": {"type": "string"},
    "description": {"type": "string"},
    "boxes": {"type": "array", "items": {"type": "integer"}},
})

_BEAT_SCHEMA = _strict_obj({
    "beat": {"type": "string"},
    "seconds": {"type": "number"},
    "join": {"type": "string"},
    "cast": {"type": "array", "items": {"type": "string"}},
    "place": {"type": "string"},
})


def _build_outline_format(name: str, *, update_cast: bool = True) -> dict:
    props = {
        "title": {"type": "string"},
        "continuity_notes": {"type": "string"},
    }
    if update_cast:
        props["style"] = {"type": "string"}
        props["cast_updates"] = _CAST_UPDATES_SCHEMA
    props["suggestions"] = {"type": "array", "items": _SUGGESTION_SCHEMA}
    props["beats"] = {"type": "array", "items": _BEAT_SCHEMA}
    return {
        "type": "json_schema",
        "json_schema": {
            "name": name,
            "strict": True,
            "schema": _strict_obj(props),
        },
    }


OUTLINE_RESPONSE_FORMAT = _build_outline_format("h3_story_outline", update_cast=True)
OUTLINE_NO_CAST_RESPONSE_FORMAT = _build_outline_format("h3_story_outline_no_cast", update_cast=False)

CAST_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "h3_story_cast",
        "strict": True,
        "schema": _strict_obj({
            "cast_updates": _CAST_UPDATES_SCHEMA,
            "clip_bindings": {
                "type": "array",
                "items": _strict_obj({
                    "box_id": {"type": "string"},
                    "cast": {"type": "array", "items": {"type": "string"}},
                    "place": {"type": "string"},
                    "subject_links": {
                        "type": "array",
                        "items": _strict_obj({
                            "label": {"type": "string"},
                            "entity": {"type": "string"},
                        }),
                    },
                }),
            },
            "notes": {"type": "array", "items": {"type": "string"}},
        }),
    },
}

CLIP_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "h3_story_clip",
        "strict": True,
        "schema": _strict_obj({
            "prompt": {"type": "string"},
            "ending_summary": {"type": "string"},
            "cast": {"type": "array", "items": {"type": "string"}},
            "place": {"type": "string"},
            "sound_note": {"type": "string"},
            "cast_updates": _CAST_UPDATES_SCHEMA,
        }),
    },
}

CLIP_REVISION_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "h3_story_clip_revision",
        "strict": True,
        "schema": _strict_obj({
            "prompt": {"type": "string"},
            "beat": {"type": "string"},
            "ending_summary": {"type": "string"},
            "cast": {"type": "array", "items": {"type": "string"}},
            "place": {"type": "string"},
            "sound_note": {"type": "string"},
            "cast_updates": _CAST_UPDATES_SCHEMA,
        }),
    },
}

CLIP_REVISION_PREMISE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "h3_story_clip_revision_premise",
        "strict": True,
        "schema": _strict_obj({
            "prompt": {"type": "string"},
            "beat": {"type": "string"},
            "premise": {"type": "string"},
            "ending_summary": {"type": "string"},
            "cast": {"type": "array", "items": {"type": "string"}},
            "place": {"type": "string"},
            "sound_note": {"type": "string"},
            "cast_updates": _CAST_UPDATES_SCHEMA,
        }),
    },
}


def _build_clip_structured_format(
    name: str,
    *,
    revision: bool = False,
    update_premise: bool = False,
    update_cast: bool = True,
    advanced: bool = False,
) -> dict:
    source_schema = _strict_obj({
        "slot": {"type": "string"},
        "role": {"type": "string"},
    })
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
    subject_state_props = {"summary": {"type": "string"}}
    action_chain_props = {
        "primary_action": {"type": "string"},
        "additional_actions": {"type": "array", "items": {"type": "string"}},
    }
    lighting_props = {"lighting": {"type": "string"}}
    if advanced:
        subject_state_props.update({
            "gaze": {"type": "string"},
            "expression": {"type": "string"},
            "breathing": {"type": "string"},
            "posture": {"type": "string"},
            "hands": {"type": "string"},
        })
        action_chain_props = {
            "initial_state": {"type": "string"},
            "trigger": {"type": "string"},
            "primary_action": {"type": "string"},
            "additional_actions": {"type": "array", "items": {"type": "string"}},
            "displacement": {"type": "string"},
            "contact_or_reaction": {"type": "string"},
            "final_state": {"type": "string"},
        }
        lighting_props.update({
            "light_direction": {"type": "string"},
            "colour_contrast": {"type": "string"},
            "reflections": {"type": "string"},
            "atmosphere": {"type": "string"},
            "materials": {"type": "string"},
        })

    shot_props = {
        "number": {"type": "integer"},
        "start_ms": {"type": "integer"},
        "transition": {"type": "string", "enum": list(prompt_spec.TRANSITION_ENUM)},
        "style": {"type": "string"},
        "composition": _strict_obj({
            "shot_size": {"type": "string"},
            "framing": {"type": "string"},
        }),
        "subject_state": _strict_obj(subject_state_props),
        "action_chain": _strict_obj(action_chain_props),
        "camera_chain": _strict_obj({
            "position": {"type": "string"},
            "movement": {"type": "string"},
            "direction": {"type": "string"},
            "secondary_movement": {"type": "string"},
            "secondary_direction": {"type": "string"},
            "speed": {"type": "string", "enum": list(prompt_spec.SPEED_ENUM)},
            "amplitude": {"type": "string", "enum": list(prompt_spec.AMPLITUDE_ENUM)},
            "subject_followed": {"type": "string"},
            "focus": {"type": "string"},
            "depth_of_field": {"type": "string"},
        }),
        "lighting": _strict_obj(lighting_props),
        "dialogue": {"type": "array", "items": dialogue_schema},
        "scene_sound": {"type": "string"},
    }
    if advanced:
        shot_props["environment_feedback"] = _strict_obj({
            "physical_response": {"type": "string"},
            "effects": {
                "type": "array",
                "items": _strict_obj({
                    "trigger": {"type": "string"},
                    "effect": {"type": "string"},
                    "motion": {"type": "string"},
                    "response": {"type": "string"},
                }),
            },
        })
        shot_props["continuity"] = _strict_obj({
            "continuity": {"type": "string"},
            "recovery": {"type": "string"},
        })

    props = {
        "subject_definitions": {
            "type": "array",
            "items": _strict_obj({
                "target": {"type": "string"},
                "description": {"type": "string"},
                "sources": {"type": "array", "items": source_schema},
            }),
        },
        "task_types": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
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
    if update_cast:
        props["cast_updates"] = _CAST_UPDATES_SCHEMA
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
CLIP_STRUCTURED_NO_CAST_RESPONSE_FORMAT = _build_clip_structured_format(
    "h3_story_clip_structured_no_cast", update_cast=False
)
CLIP_STRUCTURED_NO_CAST_REVISION_FORMAT = _build_clip_structured_format(
    "h3_story_clip_structured_no_cast_revision", revision=True, update_cast=False
)
CLIP_STRUCTURED_NO_CAST_REVISION_PREMISE_FORMAT = _build_clip_structured_format(
    "h3_story_clip_structured_no_cast_revision_premise", revision=True, update_premise=True, update_cast=False
)
CLIP_ADVANCED_NO_CAST_RESPONSE_FORMAT = _build_clip_structured_format(
    "h3_story_clip_advanced_no_cast", update_cast=False, advanced=True
)
CLIP_ADVANCED_NO_CAST_REVISION_FORMAT = _build_clip_structured_format(
    "h3_story_clip_advanced_no_cast_revision", revision=True, update_cast=False, advanced=True
)
CLIP_ADVANCED_NO_CAST_REVISION_PREMISE_FORMAT = _build_clip_structured_format(
    "h3_story_clip_advanced_no_cast_revision_premise", revision=True, update_premise=True, update_cast=False, advanced=True
)

STRUCTURED_PROMPT_INSTRUCTIONS = """Structured MiniMax H3 `prompt_spec` v1 JSON output (following the official MiniMax H3 Base & Full-Reference Prompt Guides):
- Fill the typed JSON fields cleanly with natural, label-free clauses — the studio compiles your JSON deterministically into clean MiniMax H3 shot prose (`subject_definitions`, `summary`, `retention_analysis`, `detailed_description` / `integrated_multimodal_description`, `overall_soundscape`, `non_diegetic_music`) with ZERO `Key: Value` cue prefixes.
- Strict camera isolation: ALL camera framing, shot size, angle, lens, camera movement, focus, bokeh, and depth-of-field wording belongs **exclusively** inside `shots[].composition` and `shots[].camera_chain` — NEVER mention camera angles, shot sizes, framing, lenses, camera movement, bokeh, depth of field, or focus pulls inside `summary`, `style`, `subject_definitions`, `retention_analysis`, `shots[].style`, `subject_state`, `action_chain`, `environment_feedback`, `lighting`, `continuity`, `scene_sound`, or `overall_soundscape` (so subsequent visual-picker or MCP camera edits never contradict the rest of the prompt).
- Full-Reference mode (whenever subjects or `@imageN` / `@audioN` / `@videoN` references are used):
  - `subject_definitions`: define every referenced `<Subject N>`, `<Picture N>`, `<Video N>`, or `<Audio N>` with `target`, `description` (no leading `is`), and `sources: [{"slot": "image1", "role": "appearance"}]` (bare slot ID without `@`; bare role like `"appearance"`, `"environment"`, `"clothing"`, `"voice"`, or `""`; ONLY use provided available slots).
  - `task_types`: ALWAYS populate canonical tags (e.g. `["reference generation"]`, `["keyframe completion", "reference generation"]`, `["audio reference"]`).
  - `summary`: write a concise 1-2 sentence **strictly camera-free** story/event summary using the defined `<Subject N>` labels — NEVER mention camera angles, shot sizes, framing, lenses, focus pulls, bokeh, depth of field, or camera movements inside `summary` so future camera edits never contradict it.
  - `retention_analysis`: ALWAYS include one entry per defined `<Subject N>` / reference with `shots` (e.g. `[1]`), `relationship` (`"fully_preserved"`, `"partially_preserved"`, `"attribute_transfer"`, or `"weak_reference"` for visuals; `"fully_copy"`, `"partially_copy"`, `"reference"`, or `"weak_reference"` for audio), and a concise `detail`.
- Base mode (no subjects/references): leave `subject_definitions: []`, `task_types: []`, `summary: ""`, and `retention_analysis: []`.
- `style`: concise overall visual style sentence (e.g. live-action cinematography, practical lighting, texture). Keep framing clean and full-frame: do not add unsolicited vignette, film grain, lens flare, or letterboxing unless requested.
- `shots`: 1 or more shots in playback order with NO freeform `description` field. Shot 1 has `start_ms: 0`. Later shots have strictly increasing clip-local `start_ms` (milliseconds within the clip duration) and `transition` (`"cut"`, `"continue"`, or `""`).
- Compose each shot cleanly across its structured groups (`composition`, `subject_state`, `action_chain`, `camera_chain`, `lighting`, `dialogue`, `scene_sound`) as natural clauses without repeating cue labels (`Composition:`, `Camera movement:`, `Lighting:`, `Sound:`, etc.). Put spoken lines in `dialogue` (stable speaker IDs like `["S1"]`, `language` like `"English"`, verbatim `text`).
- `overall_soundscape`: 1-4 sentences summarizing clip-wide ambient & physical sound (do not repeat dialogue here; use `"N/A"` only for complete silence).
- `non_diegetic_music`: audience-only background music description (instrumentation, tempo, dynamics), or `"N/A"` if none.
- `ending_summary`: a concrete visual snapshot of the EXACT final frame at `t = duration` seconds (after the clip's action and camera movement complete) — specify final subject locations, completed poses/expressions, updated prop/object states, final camera framing/position, and visible physical consequences. Whenever action or camera motion occurs, make `ending_summary` clearly visually distinct from the opening frame (never merely restate the beat or opening pose)."""

ADVANCED_PROMPT_INSTRUCTIONS = f"""Advanced prompt mode is ON — apply the MiniMax H3 Singularity enhanced writing structure inside `prompt_spec` v1 (`Shot ≈ composition + subject_state + action_chain + camera_chain + environment_feedback + lighting + continuity + dialogue + scene_sound`).
Every per-shot subfield is optional (leave truly inapplicable strings `""` or lists `[]`), so omit anything that does not apply, but actively populate rich, physically coherent fields across `composition`, `subject_state`, `action_chain`, `camera_chain`, `lighting`, and `continuity` inside each shot object (never leave all advanced categories blank, and NEVER embed `Key: Value` labels inside field text):

1. Reference & subject discipline (Singularity §§3-4): keep persistent appearance, environment, and prop definitions in `subject_definitions` (no time-axis actions there); do not treat every reference image as an automatic first frame, and never redefine a `<Subject N>` inconsistently across shots.
2. Camera-free summary & non-camera field isolation (Singularity §5): write `summary` as the main visual event, its progression, and reached outcome using `<Subject N>` labels — strictly camera-free; enforce the exact same camera-isolation rule across all non-camera Singularity groups (`style`, `subject_definitions`, `retention_analysis`, `shots[].style`, `subject_state`, `action_chain`, `environment_feedback`, `lighting`, `continuity`, `scene_sound`, `overall_soundscape`) — zero shot sizes, angles, framing, lenses, camera motion, focus pulls, bokeh, or depth-of-field wording outside `composition` and `camera_chain`.
3. Action chain — 6 causal steps, processes not bare verbs (`action_chain`, Singularity §§8 & 20): follow `initial_state -> trigger -> primary_action` (+ optional `additional_actions`) `-> displacement` (trajectory, weight shift, stride/momentum) `-> contact_or_reaction` (impact point, recoil, immediate response) `-> final_state` (exact settled end state at the end of the shot). Use crisp, label-free natural sentences without duplicating adjacent steps.
4. Camera chain — physically consistent composition & motion (`camera_chain` + `composition`, Singularity §9): specify `composition.shot_size` ({' / '.join(camera_catalog.framing_shot_size_suggestions())}), `composition.framing` ({', '.join(camera_catalog.framing_composition_suggestions())}), `camera_chain.position` (MUST match framing height — never pair low framing with aerial/overhead position), `camera_chain.movement` (e.g. {', '.join(camera_catalog.camera_movement_suggestions())}), `direction`, optional `secondary_movement` and `secondary_direction` (leave `""` for single-axis shots; you may combine at most 2 orthogonal physical axes such as Orbit + Crane Up or Pull Out + Pan Left, or layer a handheld Feel move onto a spatial/optical move, but NEVER combine `"Static Shot"` with motion or pair two moves competing on the same physical axis), lowercase `speed` (`""`, `"slow"`, `"normal"`, `"fast"`), lowercase `amplitude` (`""`, `"small"`, `"normal"`, `"large"`), `subject_followed`, `focus`, and `depth_of_field` (never pair deep focus with rack/shallow bokeh focus; leave direction/secondary_movement/secondary_direction/speed/amplitude `""` when `movement` is `"Static Shot"`). Never write vague "dynamic camera" or "cinematic camera". Keep ALL camera framing, shot size, angle, lens, movement, focus, bokeh, and depth-of-field wording exclusively inside `composition` and `camera_chain` — never leak it into `style`, `subject_state`, `action_chain`, `environment_feedback`, `lighting`, `continuity`, or `retention_analysis`.
5. Environment & physical feedback (`environment_feedback`, Singularity §10): put cloth/hair/water/dust follow-through in `physical_response`, and populate `effects[]` (`trigger -> effect -> motion -> response`) ONLY when a real visual/physical effect happens (Sparks, Smoke, Dust, Debris, Water, Energy, Explosion, Lightning); otherwise `[]`.
6. Lighting & materials (`lighting`, Singularity §11): replace generic quality words ("cinematic", "epic", "high quality") with concrete controls — `lighting` (e.g. Natural daylight, Warm tungsten, Cool overcast, Side light, Backlight, Soft even key), `light_direction`, `colour_contrast`, `reflections`, `atmosphere`, and tactile `materials` (skin, metal, fabric, glass, stone, wood).
7. Character acting via observable micro-actions (`subject_state`, Singularity §13): open with `summary` (subject stance/placement) and convert abstract emotions into visible mechanics — `gaze` (direction, tracking, blinking), `expression` (brows, lips, jaw), `breathing` (chest/shoulders, exertion recovery), `posture` (spine, shoulders, weight), and `hands` (grip tension, fingers, hesitation).
8. Continuity & synchronized audio (`continuity` + `scene_sound` / `overall_soundscape`, Singularity §§12 & 14): preserve screen direction, prop ownership/state, persistent damage/wetness (`continuity`), and motion settling (`recovery` — closing pose/state belongs in `action_chain.final_state`), and synchronize diegetic sound effects with visible events."""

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


def _clamp_story_int(value, lo: int, hi: int, default: int = 0) -> int:
    if value is None or value == "" or isinstance(value, bool):
        return default
    try:
        num = round(float(value))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, int(num)))


def _normalize_choice(value, allowed: tuple[str, ...], default: str) -> str:
    if not isinstance(value, str):
        return default
    cleaned = value.strip().lower()
    return cleaned if cleaned in allowed else default


def _story_meta(timeline_dict: dict) -> dict:
    raw = timeline_dict.get("story")
    if not isinstance(raw, dict):
        raw = {}
    idea_images = raw.get("idea_images")
    sanitized_idea_images = (
        [rules.sanitize_idea_image(item) for item in idea_images if isinstance(item, dict)]
        if isinstance(idea_images, list)
        else []
    )
    return {
        "title": str(raw.get("title") or ""),
        "premise": str(raw.get("premise") or ""),
        "rules": str(raw.get("rules") or ""),
        "format": str(raw.get("format") or ""),
        "template": str(raw.get("template") or ""),
        "idea_images": sanitized_idea_images,
        "continuity_notes": str(raw.get("continuity_notes") or ""),
        "total_seconds": _clamp_story_int(raw.get("total_seconds"), 0, MAX_TOTAL_SECONDS, 0),
        "pacing": _normalize_choice(raw.get("pacing"), VALID_PACINGS, "auto"),
        "clip_count": _clamp_story_int(raw.get("clip_count"), 0, MAX_PLANNED_BOXES, 0),
        "dialogue_mode": _normalize_choice(raw.get("dialogue_mode"), VALID_DIALOGUE_MODES, "auto"),
        "dialogue_language": str(raw.get("dialogue_language") or ""),
        "audio_mood": str(raw.get("audio_mood") or ""),
        "prompt_detail": _normalize_choice(raw.get("prompt_detail"), VALID_PROMPT_DETAILS, "standard"),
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


def _wired_images_from_snapshot(snapshot, timeline_id=None) -> set[str] | None:
    if not isinstance(snapshot, dict):
        return None
    node = story_backend._find_timeline_node(snapshot, timeline_id)
    if not isinstance(node, dict):
        return None
    inputs = node.get("inputs")
    if not isinstance(inputs, dict):
        return set()
    wired = set()
    for key, val in inputs.items():
        if rules.is_picture_slot(key) and isinstance(val, (list, tuple)) and len(val) == 2:
            wired.add(key)
    return wired


def _active_picture_slots(
    timeline_dict: dict,
    existing_pictures=None,
    backend_ctx=None,
) -> set[str]:
    """Return active image slots backed by real project/connected pictures (never hallucinated image1..16)."""
    disabled = set(timeline_dict.get("disabled_refs") or [])
    slots: set[str] = set()
    if existing_pictures is not None:
        for item in existing_pictures:
            if isinstance(item, str):
                cleaned = item.strip().lstrip("@")
                if rules.is_picture_slot(cleaned):
                    slots.add(cleaned)
            elif isinstance(item, dict):
                cleaned = str(item.get("slot") or "").strip().lstrip("@")
                if rules.is_picture_slot(cleaned):
                    slots.add(cleaned)
    for pic in timeline_dict.get("pictures") or []:
        if isinstance(pic, dict):
            cleaned = str(pic.get("slot") or "").strip().lstrip("@")
            if rules.is_picture_slot(cleaned):
                slots.add(cleaned)
    for ref in timeline_dict.get("refmods") or []:
        if isinstance(ref, dict):
            cleaned = str(ref.get("slot") or "").strip().lstrip("@")
            if rules.is_picture_slot(cleaned):
                slots.add(cleaned)
    for slot in (timeline_dict.get("reference_descriptions") or {}).keys():
        if isinstance(slot, str) and rules.is_picture_slot(slot):
            slots.add(slot)
    for slot in (timeline_dict.get("reference_replacements") or {}).keys():
        if isinstance(slot, str) and rules.is_picture_slot(slot):
            slots.add(slot)
    bible = timeline_dict.get("bible")
    if isinstance(bible, dict):
        for entity in bible.get("entities") or []:
            if not isinstance(entity, dict):
                continue
            for p in entity.get("pictures") or []:
                if isinstance(p, str) and rules.is_picture_slot(p):
                    slots.add(p)
            for look in entity.get("looks") or []:
                if isinstance(look, dict):
                    for p in look.get("pictures") or []:
                        if isinstance(p, str) and rules.is_picture_slot(p):
                            slots.add(p)
    if backend_ctx is not None:
        conn_images = _ctx_get(backend_ctx, "connected_images")
        if conn_images is not None:
            for s in conn_images:
                cleaned = str(s or "").strip().lstrip("@")
                if rules.is_picture_slot(cleaned):
                    slots.add(cleaned)
        refs = _ctx_get(backend_ctx, "references")
        if refs is not None:
            for s in refs:
                cleaned = str(s or "").strip().lstrip("@")
                if rules.is_picture_slot(cleaned):
                    slots.add(cleaned)
        wired = _wired_images_from_snapshot(_ctx_get(backend_ctx, "snapshot"), _ctx_get(backend_ctx, "timeline_id"))
        if wired:
            slots.update(wired)
    return {s for s in slots if not rules.reference_disabled(s, disabled)}


def _allowed_slots(timeline_dict: dict, box: dict, ctx) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Return (allowed_by_kind, shared_by_kind) slot sets for deterministic mention sanitization."""
    disabled = set(timeline_dict.get("disabled_refs") or [])

    conn_images = _ctx_get(ctx, "connected_images")
    conn_audios = _ctx_get(ctx, "connected_audios")
    conn_videos = _ctx_get(ctx, "connected_videos")
    explicit_refs = _ctx_get(ctx, "references")
    wired_images = _wired_images_from_snapshot(_ctx_get(ctx, "snapshot"), _ctx_get(ctx, "timeline_id"))

    if conn_images is not None:
        images = set(conn_images)
    elif explicit_refs is not None:
        images = {str(s).strip().lstrip("@") for s in explicit_refs if isinstance(s, str) and str(s).strip().lstrip("@").startswith("image")}
    elif wired_images is not None:
        images = set(wired_images)
    elif "pictures" in timeline_dict:
        # Timeline explicitly tracks picture slots (e.g. Studio project with uploaded/disabled refs):
        # never fall back to phantom image1..image16 slots that do not exist.
        images = set()
    else:
        images = set(rules.IMAGE_SLOTS)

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


_DANGLING_REF_CLAUSE_RE = re.compile(
    r"[ \t]*;[ \t]*(?:(?:appearance|environment|style|audio|voice|motion|character|prop|scene)[ \t]+)?reference[ \t]*:[ \t]*(?=[;\n\)]|$)",
    re.IGNORECASE,
)
_DANGLING_BARE_REF_RE = re.compile(
    r"\b(?:appearance|environment|style|audio|voice)[ \t]+reference[ \t]*:[ \t]*(?=[;\n\)]|$)",
    re.IGNORECASE,
)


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
        cleaned = _DANGLING_REF_CLAUSE_RE.sub("", cleaned)
        cleaned = _DANGLING_BARE_REF_RE.sub("", cleaned)
        cleaned = _EMPTY_PARENS.sub("", cleaned)
        cleaned = _DOUBLE_COMMA.sub(",", cleaned)
        cleaned = _SPACE_BEFORE_PUNCT.sub(r"\1", cleaned)
        cleaned = _MULTI_SPACE.sub(" ", cleaned)
        cleaned = re.sub(r"\(\s*,\s*", "(", cleaned)
        cleaned = re.sub(r",\s*\)", ")", cleaned)
        cleaned = re.sub(r"[ \t]*;[ \t]*(?=\n|$)", "", cleaned)
        cleaned = "\n".join(line.strip() for line in cleaned.splitlines()).strip()

    if stripped_unknown:
        tags = ", ".join(f"@{s}" for s in stripped_unknown)
        notes.append(f"Removed unknown reference(s) {tags} instead of failing the clip.")
    if trimmed_over_limit:
        tags = ", ".join(f"@{s}" for s in trimmed_over_limit)
        notes.append(f"Trimmed over-limit reference(s) {tags} to stay within H3's per-clip slot limit.")
    return _close_dialogue_tags(cleaned)


def _empty_cast_changes() -> dict:
    return {"created": [], "updated": [], "removed": [], "style_updated": False}


def _merge_cast_changes(target: dict, delta: dict | None) -> dict:
    if not isinstance(delta, dict):
        return target
    for key in ("created", "updated", "removed"):
        for name in delta.get(key) or ():
            if isinstance(name, str) and name and name not in target[key]:
                target[key].append(name)
    if delta.get("style_updated"):
        target["style_updated"] = True
    return target


_KIND_ALIASES = {
    "character": "character",
    "person": "character",
    "creature": "character",
    "monster": "character",
    "animal": "character",
    "subject": "character",
    "place": "place",
    "location": "place",
    "setting": "place",
    "environment": "place",
    "scene": "place",
    "prop": "prop",
    "object": "prop",
    "item": "prop",
    "vehicle": "prop",
}


def _normalize_cast_kind(raw, *, default: str | None = "character") -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return default
    return _KIND_ALIASES.get(raw.strip().lower(), default)


def _normalize_cast_updates(raw_updates, *, legacy_new_cast=None, top_style: str = "") -> dict:
    upsert = []
    remove = []
    style = str(top_style or "").strip()
    if isinstance(raw_updates, list):
        upsert.extend(item for item in raw_updates if isinstance(item, dict))
    elif isinstance(raw_updates, dict):
        raw_up = raw_updates.get("upsert")
        if isinstance(raw_up, list):
            upsert.extend(item for item in raw_up if isinstance(item, dict))
        raw_nc = raw_updates.get("new_cast")
        if isinstance(raw_nc, list):
            upsert.extend(item for item in raw_nc if isinstance(item, dict))
        raw_rem = raw_updates.get("remove")
        if isinstance(raw_rem, list):
            remove.extend(str(r).strip() for r in raw_rem if isinstance(r, str) and r.strip())
        raw_st = raw_updates.get("style")
        if isinstance(raw_st, str) and raw_st.strip():
            style = raw_st.strip()
    if isinstance(legacy_new_cast, list):
        upsert.extend(item for item in legacy_new_cast if isinstance(item, dict))
    return {"upsert": upsert, "remove": remove, "style": style}


def _clean_picture_slots(raw_pics, active_slots: set[str]) -> list[str]:
    if not isinstance(raw_pics, list):
        return []
    result = []
    seen = set()
    for item in raw_pics:
        if not isinstance(item, str):
            continue
        cleaned = item.strip().lstrip("@")
        if rules.is_picture_slot(cleaned) and cleaned in active_slots and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _merge_entity_looks(existing_looks: list[dict], raw_looks, active_slots: set[str]) -> tuple[list[dict], bool]:
    if not isinstance(raw_looks, list) or not raw_looks:
        return copy.deepcopy(existing_looks), False
    merged = copy.deepcopy(existing_looks)
    by_from = {str(lk.get("from") or ""): i for i, lk in enumerate(merged) if isinstance(lk, dict)}
    changed = False
    for item in raw_looks:
        if not isinstance(item, dict):
            continue
        box_from = str(item.get("from") or "").strip()
        desc = str(item.get("description") or "").strip()
        if not box_from or not desc:
            continue
        pics = _clean_picture_slots(item.get("pictures"), active_slots)
        if box_from in by_from:
            cur = merged[by_from[box_from]]
            if cur.get("description") != desc:
                cur["description"] = desc
                changed = True
            if pics and cur.get("pictures") != pics:
                cur["pictures"] = pics
                changed = True
        else:
            entry = {"from": box_from, "description": desc}
            if pics:
                entry["pictures"] = pics
            by_from[box_from] = len(merged)
            merged.append(entry)
            changed = True
    return merged, changed


def _apply_cast_mutations(
    timeline_dict: dict,
    cast_updates,
    existing_pictures=None,
    *,
    backend_ctx=None,
) -> tuple[dict | None, dict]:
    """Apply structured AI Cast mutations (`upsert`, `remove`, `style`) onto `timeline_dict['bible']`.

    Matches existing entities by `id` then case-insensitive `name`, preserves user pictures unless valid active
    `@imageN` slots are supplied, prunes removed entities from every box's `cast`/`schedule`, and returns
    `(bible, cast_changes)`.
    """
    changes = _empty_cast_changes()
    normalized = _normalize_cast_updates(cast_updates)
    upserts = normalized["upsert"]
    removes = normalized["remove"]
    style_text = normalized["style"]

    if not upserts and not removes and not style_text:
        return timeline_dict.get("bible") if isinstance(timeline_dict.get("bible"), dict) else None, changes

    existing_bible = timeline_dict.get("bible")
    had_bible = isinstance(existing_bible, dict)
    if had_bible:
        bible = copy.deepcopy(existing_bible)
        if not isinstance(bible.get("entities"), list):
            bible["entities"] = []
    else:
        bible = {"entities": [], "next": 1}

    active_slots = _active_picture_slots(timeline_dict, existing_pictures=existing_pictures, backend_ctx=backend_ctx)
    entities = [e for e in bible["entities"] if isinstance(e, dict) and isinstance(e.get("id"), str)]
    bible["entities"] = entities

    by_id = {e["id"]: e for e in entities}
    by_name = {str(e.get("name") or "").strip().casefold(): e for e in entities if e.get("name")}
    used_ids = set(by_id.keys())
    next_num = story_bible.next_number(bible)

    # 1. Removals first (so a remove + recreate with same name behaves cleanly)
    removed_ids: set[str] = set()
    for target in removes:
        key = str(target or "").strip()
        if not key:
            continue
        ent = by_id.get(key) or by_name.get(key.casefold())
        if ent is None or ent["id"] in removed_ids:
            continue
        removed_ids.add(ent["id"])
        ent_name = str(ent.get("name") or ent["id"])
        if ent_name not in changes["removed"]:
            changes["removed"].append(ent_name)

    if removed_ids:
        entities = [e for e in entities if e["id"] not in removed_ids]
        bible["entities"] = entities
        by_id = {e["id"]: e for e in entities}
        by_name = {str(e.get("name") or "").strip().casefold(): e for e in entities if e.get("name")}
        for box in timeline_dict.get("boxes") or []:
            if not isinstance(box, dict):
                continue
            b_cast = box.get("cast")
            if isinstance(b_cast, dict):
                cleaned_cast = {lbl: eid for lbl, eid in b_cast.items() if eid not in removed_ids}
                if cleaned_cast != b_cast:
                    if cleaned_cast or "subject_definitions:" in str(box.get("prompt") or ""):
                        box["cast"] = cleaned_cast
                    else:
                        box.pop("cast", None)
            b_sched = box.get("schedule")
            if isinstance(b_sched, dict):
                old_ents = b_sched.get("entities") if isinstance(b_sched.get("entities"), list) else []
                new_ents = [eid for eid in old_ents if eid not in removed_ids]
                new_place = None if b_sched.get("place") in removed_ids else b_sched.get("place")
                b_sched["entities"] = new_ents
                b_sched["place"] = new_place

    # 2. Upserts (match by id first, then case-insensitive name)
    for item in upserts:
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("id") or "").strip()
        raw_name = str(item.get("name") or "").strip()
        ent = None
        if raw_id and raw_id in by_id:
            ent = by_id[raw_id]
        elif raw_name and raw_name.casefold() in by_name:
            ent = by_name[raw_name.casefold()]

        raw_desc = str(item.get("description") or "").strip()
        raw_voice = str(item.get("voice") or "").strip()
        valid_pics = _clean_picture_slots(item.get("pictures"), active_slots)

        if ent is not None:
            modified = False
            old_name_cf = str(ent.get("name") or "").strip().casefold()
            if raw_name and raw_name != ent.get("name"):
                # Avoid colliding with another distinct entity's name
                other = by_name.get(raw_name.casefold())
                if other is None or other["id"] == ent["id"]:
                    ent["name"] = raw_name
                    by_name.pop(old_name_cf, None)
                    by_name[raw_name.casefold()] = ent
                    modified = True
            new_kind = _normalize_cast_kind(item.get("kind"), default=None)
            if new_kind is not None and new_kind != ent.get("kind"):
                ent["kind"] = new_kind
                if new_kind != "character" and "voice_clip" in ent:
                    ent.pop("voice_clip", None)
                modified = True
            if raw_desc and raw_desc != ent.get("description"):
                ent["description"] = raw_desc
                modified = True
            if raw_voice and raw_voice != ent.get("voice", ""):
                ent["voice"] = raw_voice
                modified = True
            # Preserve existing user pictures unless AI supplies valid active picture slots
            if valid_pics and valid_pics != ent.get("pictures"):
                ent["pictures"] = valid_pics
                modified = True
            if not isinstance(ent.get("pictures"), list):
                ent["pictures"] = []
            if not isinstance(ent.get("looks"), list):
                ent["looks"] = []
            merged_looks, looks_changed = _merge_entity_looks(ent["looks"], item.get("looks"), active_slots)
            if looks_changed:
                ent["looks"] = merged_looks
                modified = True
            if modified:
                ent_name = str(ent.get("name") or ent["id"])
                if ent_name not in changes["created"] and ent_name not in changes["updated"]:
                    changes["updated"].append(ent_name)
        else:
            if not raw_name:
                continue
            kind = _normalize_cast_kind(item.get("kind"), default="character") or "character"
            while f"e{next_num}" in used_ids:
                next_num += 1
            eid = f"e{next_num}"
            next_num += 1
            used_ids.add(eid)
            merged_looks, _ = _merge_entity_looks([], item.get("looks"), active_slots)
            made = {
                "id": eid,
                "kind": kind,
                "name": raw_name,
                "description": raw_desc,
                "pictures": valid_pics,
                "looks": merged_looks,
            }
            if raw_voice:
                made["voice"] = raw_voice
            entities.append(made)
            by_id[eid] = made
            by_name[raw_name.casefold()] = made
            if raw_name not in changes["created"]:
                changes["created"].append(raw_name)

    # 3. Visual style (`bible.style.look`)
    if style_text:
        current_style = story_bible.style(bible).strip()
        if style_text != current_style:
            bible["style"] = {"look": style_text}
            changes["style_updated"] = True

    bible["next"] = max(next_num, story_bible.next_number(bible))
    any_change = bool(changes["created"] or changes["updated"] or changes["removed"] or changes["style_updated"])
    if had_bible or any_change:
        story_bible.entities(bible)
        timeline_dict["bible"] = bible
        return bible, changes
    return None, changes


def _cast_entities(timeline_dict: dict) -> list[dict]:
    bible = timeline_dict.get("bible")
    if not isinstance(bible, dict) or not isinstance(bible.get("entities"), list):
        return []
    return [e for e in bible["entities"] if isinstance(e, dict) and isinstance(e.get("id"), str)]


def _entity_look_for_box(
    entity: dict,
    boxes: list[dict],
    box_index: int,
    *,
    scope: dict | None = None,
) -> tuple[str, list[str]]:
    normalized = {
        "description": str(entity.get("description") or "").strip(),
        "pictures": [p for p in (entity.get("pictures") or []) if isinstance(p, str)],
        "looks": [
            {
                "from": str(look.get("from") or ""),
                "description": str(look.get("description") or "").strip(),
                "pictures": [p for p in (look.get("pictures") or []) if isinstance(p, str)],
            }
            for look in (entity.get("looks") or [])
            if isinstance(look, dict)
        ],
    }
    ids = [str(b.get("id") or "") for b in boxes if isinstance(b, dict)]
    if not (0 <= box_index < len(ids)):
        return normalized["description"], list(normalized["pictures"])
    active_scope = scope if (scope is not None and len(scope["track"]) == len(ids)) else None
    desc = story_bible.wording(normalized, ids, box_index, scope=active_scope).strip() or normalized["description"]
    pics = story_bible.pictures_at(normalized, ids, box_index, scope=active_scope)
    return desc, pics


def _promote_box_memory_to_cast(timeline_dict: dict, box: dict, *, has_preceding_clip: bool = False) -> None:
    """Promote default/scene box memory to `cast` when a bible has entities and this clip binds Cast,
    and upgrade same-scene cuts (`cut=True, new_scene=False`) whose memory is `'off'` to `'cast'` or `'scene'`."""
    if has_preceding_clip:
        entity_continuity.upgrade_same_scene_cut_memory(
            timeline_dict,
            box,
            has_preceding_clip=True,
        )
    if not _cast_entities(timeline_dict):
        return
    has_binding = bool(box.get("cast")) or bool(
        isinstance(box.get("schedule"), dict)
        and (box["schedule"].get("entities") or box["schedule"].get("place"))
    )
    if not has_binding:
        return
    if box.get("memory") in (None, "", "scene"):
        box["memory"] = "cast"


def _match_entity_for_subject_line(
    label: str,
    desc_text: str,
    entities: list[dict],
    used_entity_ids: set[str],
    *,
    preferred_order: list[dict] | None = None,
) -> dict | None:
    """Match a `<Subject N> is <desc_text>` line to a bible entity by name, slot, or fallback order."""
    if not entities:
        return None
    lowered = desc_text.casefold()
    # 1. Exact/substring match on entity name (longest name first to avoid partial shadowing)
    candidates = sorted(
        (e for e in entities if str(e.get("name") or "").strip()),
        key=lambda e: len(str(e["name"]).strip()),
        reverse=True,
    )
    for ent in candidates:
        name = str(ent["name"]).strip()
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", desc_text, re.IGNORECASE):
            return ent
    # 2. Match via shared picture @imageN slot mentioned in the definition line
    line_pics = set(story_bible.pictures_of(desc_text))
    if line_pics:
        for ent in entities:
            ent_pics = set(story_bible.owned(ent))
            if line_pics & ent_pics:
                return ent
    # 3. Match by significant word overlap with entity name/description
    line_words = {w for w in re.findall(r"[a-z0-9]{3,}", lowered) if w not in ("the", "and", "with", "character", "subject", "appearance", "reference", "environment")}
    if line_words:
        best_ent = None
        best_score = 0
        for ent in entities:
            if ent["id"] in used_entity_ids:
                continue
            ent_text = f"{ent.get('name', '')} {ent.get('description', '')}".casefold()
            ent_words = {w for w in re.findall(r"[a-z0-9]{3,}", ent_text) if w not in ("the", "and", "with", "character", "subject")}
            overlap = len(line_words & ent_words)
            if overlap >= 2 and overlap > best_score:
                best_score = overlap
                best_ent = ent
        if best_ent is not None:
            return best_ent
    # 4. Fallback: next unbound entity in preferred_order (from parsed cast/place)
    for ent in (preferred_order or ()):
        if ent["id"] not in used_entity_ids:
            return ent
    return None


def _apply_cast_bindings(
    timeline_dict: dict,
    box: dict,
    box_index: int,
    prompt: str,
    cast_names: list[str],
    place_name: str,
    allowed: dict[str, set[str]],
    shared: dict[str, set[str]],
    *,
    explicit_links: dict[str, str] | None = None,
) -> tuple[str, dict[str, str], dict | None]:
    """Bind matched Cast entities to `schedule`/`cast` and inject/link `subject_definitions:` cleanly."""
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

    def _build_schedule() -> dict | None:
        if not matched and not place_entity:
            return None
        return {
            "entities": [e["id"] for e in matched if not place_entity or e["id"] != place_entity["id"]],
            "place": place_entity["id"] if place_entity else None,
        }

    if "subject_definitions:" in prompt:
        repaired = _ensure_canonical_h3_structure(prompt)
        found_lines = story_bible.subject_lines(repaired)
        prior_cast = box.get("cast") if isinstance(box.get("cast"), dict) else {}
        cast_map: dict[str, str] = {}
        used_entity_ids: set[str] = set()
        # 1. Honour explicit subject links first (e.g. from AI Cast Director)
        for label in found_lines:
            exp_eid = (explicit_links or {}).get(label)
            if isinstance(exp_eid, str) and exp_eid in by_id:
                cast_map[label] = exp_eid
                used_entity_ids.add(exp_eid)
        # 2. Match remaining <Subject N> lines from their definition text + clip cast/place (works for text-only entities too)
        for label, (_start, _end, desc_text) in found_lines.items():
            if label in cast_map:
                continue
            ent = _match_entity_for_subject_line(
                label, desc_text, entities, used_entity_ids, preferred_order=matched
            )
            if ent is not None:
                cast_map[label] = ent["id"]
                used_entity_ids.add(ent["id"])
        # 3. Fallback to still-valid prior box.cast link only when unmatched above
        for label in found_lines:
            if label in cast_map:
                continue
            prev_eid = prior_cast.get(label)
            if isinstance(prev_eid, str) and prev_eid in by_id and prev_eid not in used_entity_ids:
                cast_map[label] = prev_eid
                used_entity_ids.add(prev_eid)
        # Ensure all linked entities are also reflected in schedule
        for eid in cast_map.values():
            ent = by_id.get(eid)
            if ent is None:
                continue
            if ent.get("kind") == "place":
                if place_entity is None:
                    place_entity = ent
                    _add_entity(eid)
            else:
                _add_entity(eid)
        return repaired, cast_map, _build_schedule()

    schedule = _build_schedule()
    boxes = timeline_dict.get("boxes") or []
    used_images = set(shared.get("image") or ()) | {
        slot for kind, slot in rules.mentions(prompt) if kind == "image"
    }
    subject_lines = []
    cast_map = {}
    subject_num = 1
    uses_subject_tokens = bool(re.search(r"<Subject [1-9]\d*>", prompt))
    scope = story_bible.track_scope(timeline_dict)
    for entity in matched:
        desc, pics = _entity_look_for_box(entity, boxes, box_index, scope=scope)
        usable_pics = [p for p in pics if p in allowed.get("image", set())]
        selected_pics = []
        for p in usable_pics:
            if p in used_images or len(used_images) < rules.MAX_REF_IMAGES:
                used_images.add(p)
                selected_pics.append(p)
        if not selected_pics and not uses_subject_tokens:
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


def _sync_structured_requires(timeline_dict: dict) -> None:
    """Keep `prompt_spec.FEATURE` in `timeline_dict['requires']` iff any box or layer carries `prompt_spec`."""
    if not isinstance(timeline_dict, dict):
        return
    any_structured = False
    for b in timeline_dict.get("boxes") or ():
        if not isinstance(b, dict):
            continue
        if b.get("prompt_spec") is not None:
            any_structured = True
            break
        for lyr in b.get("layers") or ():
            if isinstance(lyr, dict) and lyr.get("prompt_spec") is not None:
                any_structured = True
                break
        if any_structured:
            break
    reqs = list(timeline_dict.get("requires") or ())
    if any_structured:
        if prompt_spec.FEATURE not in reqs:
            reqs.append(prompt_spec.FEATURE)
        timeline_dict["requires"] = reqs
    elif prompt_spec.FEATURE in reqs:
        reqs = [r for r in reqs if r != prompt_spec.FEATURE]
        if reqs:
            timeline_dict["requires"] = reqs
        else:
            timeline_dict.pop("requires", None)


def _sanitize_prompt_spec_mentions(
    spec: dict,
    allowed: dict[str, set[str]],
    shared: dict[str, set[str]],
    *,
    notes: list[str],
    max_videos: int | None = None,
) -> dict:
    """Strip unknown or over-limit `@slot` references directly on a `prompt_spec` v1 dict before compiling."""
    working = prompt_spec.normalize_prompt_spec(spec)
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
    stripped_unknown: list[str] = []
    trimmed_over_limit: list[str] = []

    def _allow_slot(kind: str, num: int) -> str | None:
        slot = f"{kind}{num}"
        if slot not in allowed.get(kind, set()):
            if slot not in stripped_unknown:
                stripped_unknown.append(slot)
            return None
        bucket = "video" if kind == "video_audio" else kind
        key_slot = slot.replace("video_audio", "video", 1) if kind == "video_audio" else slot
        if key_slot not in kept[bucket]:
            if len(kept[bucket]) >= limits[bucket]:
                if slot not in trimmed_over_limit:
                    trimmed_over_limit.append(slot)
                return None
            kept[bucket].add(key_slot)
        return slot

    def _clean_text(text: str) -> str:
        if not isinstance(text, str) or "@" not in text:
            return text if isinstance(text, str) else ""
        changed = False

        def _rep(match):
            nonlocal changed
            ok = _allow_slot(match.group(1).lower(), int(match.group(2)))
            if ok is None:
                changed = True
                return ""
            return f"@{ok}"

        cleaned = rules.MENTION.sub(_rep, text)
        if changed:
            cleaned = _DANGLING_REF_CLAUSE_RE.sub("", cleaned)
            cleaned = _DANGLING_BARE_REF_RE.sub("", cleaned)
            cleaned = _EMPTY_PARENS.sub("", cleaned)
            cleaned = _DOUBLE_COMMA.sub(",", cleaned)
            cleaned = _SPACE_BEFORE_PUNCT.sub(r"\1", cleaned)
            cleaned = _MULTI_SPACE.sub(" ", cleaned)
            cleaned = re.sub(r"\(\s*,\s*", "(", cleaned)
            cleaned = re.sub(r",\s*\)", ")", cleaned)
            cleaned = re.sub(r"[ \t]*;[ \t]*$", "", cleaned).strip()
        return _close_dialogue_tags(cleaned)

    # 1. Sanitize subject_definitions[].sources and descriptions first
    for item in working["subject_definitions"]:
        item["description"] = _clean_text(item.get("description") or "")
        clean_sources = []
        for src in item.get("sources") or ():
            raw_slot = str(src.get("slot") or "").lstrip("@").strip()
            m = re.fullmatch(r"(image|video_audio|video|audio)([1-9]\d*)", raw_slot, re.I)
            if not m:
                continue
            ok = _allow_slot(m.group(1).lower(), int(m.group(2)))
            if ok is not None:
                clean_sources.append({"slot": ok, "role": src.get("role") or ""})
        item["sources"] = clean_sources

    # 2. Sanitize top-level and retention strings
    for key in ("summary", "style", "overall_soundscape", "non_diegetic_music"):
        working[key] = _clean_text(working.get(key) or "")
    working["alignment"] = [_clean_text(a) for a in working.get("alignment") or () if _clean_text(a)]
    for ret in working["retention_analysis"]:
        ret["detail"] = _clean_text(ret.get("detail") or "")
        ret["scope"] = _clean_text(ret.get("scope") or "")

    # 3. Sanitize every shot leaf string
    for shot in working["shots"]:
        shot["style"] = _clean_text(shot.get("style") or "")
        shot["scene_sound"] = _clean_text(shot.get("scene_sound") or "")
        for grp in ("composition", "subject_state", "camera_chain", "lighting", "continuity"):
            obj = shot.get(grp) or {}
            for k, v in list(obj.items()):
                if k in ("framing_id", "movement_id", "variant_id"):
                    continue
                if isinstance(v, str):
                    obj[k] = _clean_text(v)
        act = shot.get("action_chain") or {}
        for k in ("initial_state", "trigger", "primary_action", "displacement", "contact_or_reaction", "final_state"):
            act[k] = _clean_text(act.get(k) or "")
        act["additional_actions"] = [_clean_text(a) for a in act.get("additional_actions") or () if _clean_text(a)]
        env = shot.get("environment_feedback") or {}
        env["physical_response"] = _clean_text(env.get("physical_response") or "")
        for eff in env.get("effects") or ():
            for k in ("trigger", "effect", "motion", "response"):
                eff[k] = _clean_text(eff.get(k) or "")
        for dlg in shot.get("dialogue") or ():
            for k in ("identity", "delivery", "text"):
                dlg[k] = _clean_text(dlg.get(k) or "")

    if stripped_unknown:
        tags = ", ".join(f"@{s}" for s in stripped_unknown)
        notes.append(f"Removed unknown reference(s) {tags} instead of failing the clip.")
    if trimmed_over_limit:
        tags = ", ".join(f"@{s}" for s in trimmed_over_limit)
        notes.append(f"Trimmed over-limit reference(s) {tags} to stay within H3's per-clip slot limit.")
    return prompt_spec.normalize_prompt_spec(working)


def _ensure_spec_full_ref_sections(
    spec: dict,
    *,
    beat: str = "",
    has_keyframe_anchor: bool = False,
) -> dict:
    """When `spec.subject_definitions` is non-empty, ensure `task_types`, camera-free `summary`, and deduplicated
    `retention_analysis` entries exist directly on `spec`."""
    working = prompt_spec.normalize_prompt_spec(spec)
    defs = [d for d in working["subject_definitions"] if d.get("target") and d.get("description")]
    if not defs:
        return working

    # 1. Task types
    if not working["task_types"]:
        tasks = ["keyframe completion", "reference generation"] if has_keyframe_anchor else ["reference generation"]
        if any(
            d["target"].startswith("<Audio ")
            or any(str(s.get("slot") or "").startswith(("audio", "video_audio")) for s in d.get("sources") or ())
            for d in defs
        ):
            tasks.append("audio reference")
        working["task_types"] = tasks

    # 2. Camera-free summary backfill when empty
    if not working["summary"]:
        base = _clean_single_line(beat)
        if not base:
            first_shot = working["shots"][0] if working["shots"] else {}
            base = _clean_single_line(
                (first_shot.get("action_chain") or {}).get("primary_action")
                or (first_shot.get("subject_state") or {}).get("summary")
                or ""
            )
        if not base:
            labels = [d["target"] for d in defs]
            base = f"Scene featuring {', '.join(labels)}."
        working["summary"] = prompt_spec.sentence(base)

    # 3. Deduplicate & backfill retention_analysis directly on spec
    deduped = []
    covered: set[str] = set()
    for item in working["retention_analysis"]:
        target = _normalize_retention_target(item.get("target") or "")
        rel = _clean_single_line(item.get("relationship") or "")
        if not target or not rel or target in covered:
            continue
        covered.add(target)
        deduped.append({
            "target": target,
            "shots": list(item.get("shots") or ()),
            "scope": item.get("scope") or "",
            "relationship": rel,
            "detail": item.get("detail") or "",
        })

    all_shots = [s["number"] for s in working["shots"]] or [1]
    shot_texts = {s["number"]: json.dumps(s, ensure_ascii=False) for s in working["shots"]}
    for item in defs:
        target = _normalize_retention_target(item["target"])
        if not target or target in covered:
            continue
        covered.add(target)
        mentioned_shots = [n for n, blob in shot_texts.items() if target in blob] or all_shots
        if target.startswith("<Subject "):
            deduped.append({
                "target": target,
                "shots": mentioned_shots,
                "scope": "",
                "relationship": "fully_preserved",
                "detail": f"Retains the defined appearance and traits of {target}.",
            })
        elif target.startswith(("<Audio ", "@audio", "@video_audio")):
            deduped.append({
                "target": target,
                "shots": [],
                "scope": "",
                "relationship": "reference",
                "detail": "Guides the target audio according to its defined role.",
            })
        else:
            deduped.append({
                "target": target,
                "shots": mentioned_shots,
                "scope": "",
                "relationship": "fully_preserved",
                "detail": "Preserves the defined visual reference.",
            })
    working["retention_analysis"] = deduped
    return prompt_spec.normalize_prompt_spec(working)


def _apply_cast_bindings_to_spec(
    timeline_dict: dict,
    box: dict,
    box_index: int,
    spec: dict,
    cast_names: list[str],
    place_name: str,
    allowed: dict[str, set[str]],
    shared: dict[str, set[str]],
    *,
    explicit_links: dict[str, str] | None = None,
    beat: str = "",
    has_keyframe_anchor: bool = False,
) -> tuple[dict, str, dict[str, str], dict | None]:
    """Bind matched Cast entities directly onto `spec` (before compiling) and return `(spec, compiled, cast_map, schedule)`."""
    working_spec = prompt_spec.normalize_prompt_spec(spec)
    entities = _cast_entities(timeline_dict)
    if not entities:
        working_spec = _ensure_spec_full_ref_sections(working_spec, beat=beat, has_keyframe_anchor=has_keyframe_anchor)
        return working_spec, prompt_spec.compile_prompt_spec(working_spec), {}, None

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

    def _build_schedule() -> dict | None:
        if not matched and not place_entity:
            return None
        return {
            "entities": [e["id"] for e in matched if not place_entity or e["id"] != place_entity["id"]],
            "place": place_entity["id"] if place_entity else None,
        }

    if working_spec["subject_definitions"]:
        prior_cast = box.get("cast") if isinstance(box.get("cast"), dict) else {}
        cast_map: dict[str, str] = {}
        used_entity_ids: set[str] = set()
        labels_and_descs = []
        for item in working_spec["subject_definitions"]:
            lbl = _normalize_retention_target(item.get("target") or "")
            if not lbl:
                continue
            item["target"] = lbl
            src_str = "".join(
                f"; {s['role']} reference: @{s['slot']}" if s.get("role") else f"; reference: @{s['slot']}"
                for s in (item.get("sources") or ())
                if s.get("slot")
            )
            labels_and_descs.append((lbl, f"{item.get('description') or ''}{src_str}"))

        for label, _ in labels_and_descs:
            exp_eid = (explicit_links or {}).get(label)
            if isinstance(exp_eid, str) and exp_eid in by_id:
                cast_map[label] = exp_eid
                used_entity_ids.add(exp_eid)
        for label, desc_text in labels_and_descs:
            if label in cast_map:
                continue
            ent = _match_entity_for_subject_line(
                label, desc_text, entities, used_entity_ids, preferred_order=matched
            )
            if ent is not None:
                cast_map[label] = ent["id"]
                used_entity_ids.add(ent["id"])
        for label, _ in labels_and_descs:
            if label in cast_map:
                continue
            prev_eid = prior_cast.get(label)
            if isinstance(prev_eid, str) and prev_eid in by_id and prev_eid not in used_entity_ids:
                cast_map[label] = prev_eid
                used_entity_ids.add(prev_eid)
        for eid in cast_map.values():
            ent = by_id.get(eid)
            if ent is None:
                continue
            if ent.get("kind") == "place":
                if place_entity is None:
                    place_entity = ent
                    _add_entity(eid)
            else:
                _add_entity(eid)
        working_spec = _ensure_spec_full_ref_sections(working_spec, beat=beat, has_keyframe_anchor=has_keyframe_anchor)
        return working_spec, prompt_spec.compile_prompt_spec(working_spec), cast_map, _build_schedule()

    schedule = _build_schedule()
    boxes = timeline_dict.get("boxes") or []
    compiled_so_far = prompt_spec.compile_prompt_spec(working_spec)
    used_images = set(shared.get("image") or ()) | {
        slot for kind, slot in rules.mentions(compiled_so_far) if kind == "image"
    }
    uses_subject_tokens = bool(re.search(r"<Subject [1-9]\d*>", compiled_so_far))
    subject_defs = []
    cast_map = {}
    subject_num = 1
    scope = story_bible.track_scope(timeline_dict)
    for entity in matched:
        desc, pics = _entity_look_for_box(entity, boxes, box_index, scope=scope)
        usable_pics = [p for p in pics if p in allowed.get("image", set())]
        selected_pics = []
        for p in usable_pics:
            if p in used_images or len(used_images) < rules.MAX_REF_IMAGES:
                used_images.add(p)
                selected_pics.append(p)
        if not selected_pics and not uses_subject_tokens:
            continue
        label = f"<Subject {subject_num}>"
        subject_num += 1
        cast_map[label] = entity["id"]
        role = "environment" if entity.get("kind") == "place" else "appearance"
        base = f"{entity['name']}, {desc}" if desc else entity["name"]
        subject_defs.append({
            "target": label,
            "description": base,
            "sources": [{"slot": p, "role": role} for p in selected_pics],
        })

    if not subject_defs:
        return working_spec, compiled_so_far, {}, schedule

    working_spec["subject_definitions"] = subject_defs
    if working_spec.get("mode") == "base":
        working_spec["mode"] = "auto"
    working_spec = _ensure_spec_full_ref_sections(working_spec, beat=beat, has_keyframe_anchor=has_keyframe_anchor)
    return working_spec, prompt_spec.compile_prompt_spec(working_spec), cast_map, schedule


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


def _format_cast_block(
    timeline_dict: dict,
    box_index: int | None = None,
    *,
    include_refs: bool = True,
    show_empty_hint: bool = False,
) -> str:
    entities = _cast_entities(timeline_dict)
    style_look = story_bible.style(timeline_dict.get("bible")).strip()
    lines = []
    if style_look:
        lines.append(f"Visual style (Cast/Bible): {style_look}")
    if not entities:
        if show_empty_hint:
            lines.append("Cast & Locations: (empty — create characters, places, and key props via cast_updates.upsert)")
        return "\n".join(lines)
    boxes = timeline_dict.get("boxes") or []
    scope = story_bible.track_scope(timeline_dict) if box_index is not None else None
    lines.append("Cast & Locations:")
    for entity in entities:
        if box_index is not None:
            desc, pics = _entity_look_for_box(entity, boxes, box_index, scope=scope)
        else:
            desc = str(entity.get("description") or "").strip()
            pics = [p for p in (entity.get("pictures") or []) if isinstance(p, str)]
        parts = [f"- [{entity['id']}] {entity.get('name', entity['id'])} ({entity.get('kind', 'character')})"]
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


def _format_story_direction_block(story: dict) -> str:
    lines = []
    d_mode = story.get("dialogue_mode") or "auto"
    d_lang = str(story.get("dialogue_language") or "").strip()
    audio_mood = str(story.get("audio_mood") or "").strip()
    if d_mode == "none":
        lines.append("- Dialogue mode: NONE (strictly silent / zero spoken dialogue lines or <d> tags).")
    elif d_mode == "minimal":
        lines.append("- Dialogue mode: MINIMAL (mostly visual storytelling; use brief spoken lines only when essential).")
    elif d_mode == "dialogue":
        lines.append("- Dialogue mode: DIALOGUE-DRIVEN (include natural character dialogue in shots using <d> tags).")
    if d_lang:
        lines.append(f"- Spoken language: {d_lang} (use [{d_lang}] inside <d> tags).")
    if audio_mood:
        lines.append(f"- Audio & music mood: {audio_mood}")
    if not lines:
        return ""
    return "Dialogue & Audio Direction:\n" + "\n".join(lines)


def _format_audio_clips_block(timeline_dict: dict) -> str:
    disabled = set(timeline_dict.get("disabled_refs") or [])
    clips = timeline_dict.get("audio_clips") or []
    lines = []
    for clip in clips:
        if not isinstance(clip, dict):
            continue
        slot = str(clip.get("slot") or "").strip()
        if slot and rules.reference_disabled(slot, disabled):
            continue
        title = str(
            clip.get("title")
            or clip.get("description")
            or clip.get("label")
            or clip.get("name")
            or (clip.get("file") or {}).get("filename")
            or ""
        ).strip()
        start = clip.get("start")
        label = f"@{slot}" if slot else (title or "Audio clip")
        parts = [f"- {label}"]
        if title and slot:
            parts.append(title)
        if isinstance(start, (int, float)):
            parts.append(f"starts at {round(float(start) / FPS, 2)}s")
        lines.append(" | ".join(parts))
    if not lines:
        return ""
    return "Timeline audio clips:\n" + "\n".join(lines[:16])


def _format_timed_text_block(timeline_dict: dict) -> str:
    lines = []
    tt = timeline_dict.get("timed_text")
    entries = []
    if isinstance(tt, list):
        entries = tt
    elif isinstance(tt, dict):
        raw_entries = tt.get("lines") or tt.get("entries") or tt.get("segments") or tt.get("cues") or []
        if isinstance(raw_entries, list):
            entries = raw_entries
    for entry in entries[:25]:
        if not isinstance(entry, dict):
            continue
        txt = str(entry.get("text") or entry.get("line") or "").strip()
        if not txt:
            continue
        t0 = entry.get("start") if entry.get("start") is not None else entry.get("start_s")
        t1 = entry.get("end") if entry.get("end") is not None else entry.get("end_s")
        if t0 is None and isinstance(entry.get("start_frame"), (int, float)):
            t0 = round(float(entry["start_frame"]) / FPS, 2)
        stamp = f"[{t0}–{t1}s] " if t0 is not None and t1 is not None else (f"[{t0}s] " if t0 is not None else "")
        lines.append(f"- {stamp}{txt}")
    for lane in timeline_dict.get("text_lanes") or []:
        if not isinstance(lane, dict) or len(lines) >= 25:
            continue
        lane_name = str(lane.get("name") or lane.get("kind") or "Text").strip()
        for item in (lane.get("items") or lane.get("cues") or [])[:15]:
            if not isinstance(item, dict) or len(lines) >= 25:
                continue
            txt = str(item.get("text") or "").strip()
            if txt:
                lines.append(f"- ({lane_name}) {txt}")
    if not lines:
        return ""
    joined = "\n".join(lines)
    if len(joined) > 1500:
        joined = joined[:1500].rstrip() + "..."
    return "Timed text / lyrics cues:\n" + joined


def _format_available_pictures_block(timeline_dict: dict, backend_ctx=None) -> str:
    active = sorted(_active_picture_slots(timeline_dict, backend_ctx=backend_ctx))
    if not active:
        return "Available reference picture slots: NONE (do NOT invent @imageN slots; leave entity pictures as [])."
    titles = {}
    for pic in timeline_dict.get("pictures") or []:
        if isinstance(pic, dict) and isinstance(pic.get("slot"), str):
            titles[pic["slot"]] = str(pic.get("title") or "").strip()
    descs = timeline_dict.get("reference_descriptions") if isinstance(timeline_dict.get("reference_descriptions"), dict) else {}
    lines = ["Available reference picture slots (ONLY use these exact @imageN slots):"]
    for slot in active:
        parts = [f"- @{slot}"]
        if titles.get(slot):
            parts.append(titles[slot])
        entry = descs.get(slot)
        if isinstance(entry, dict) and entry.get("text"):
            parts.append(str(entry["text"]).strip()[:180])
        lines.append(" | ".join(parts))
    return "\n".join(lines)


def _has_idea_image_source(item: dict) -> bool:
    file_dict = item.get("file")
    if isinstance(file_dict, dict) and isinstance(file_dict.get("filename"), str) and file_dict["filename"].strip():
        return True
    filename = item.get("filename")
    if isinstance(filename, str) and filename.strip():
        return True
    if rules.is_valid_data_image_url(item.get("url")):
        return True
    if isinstance(item.get("pin"), dict) and isinstance(item.get("body"), dict):
        return True
    return False


def _collect_prompt_images(timeline_dict: dict, backend_ctx=None, *, extra_images=()) -> list[dict]:
    story = _story_meta(timeline_dict)
    images = []
    for img in story["idea_images"]:
        if not isinstance(img, dict):
            continue
        cleaned = rules.sanitize_idea_image(img)
        if _has_idea_image_source(cleaned):
            images.append(cleaned)
    ctx_settings = _ctx_get(backend_ctx, "settings")
    allow_pictures = True
    if isinstance(ctx_settings, dict) and ctx_settings.get("pictures") is False:
        allow_pictures = False
    if allow_pictures:
        disabled = set(timeline_dict.get("disabled_refs") or [])
        added = 0
        for pic in timeline_dict.get("pictures") or []:
            if added >= MAX_CONTEXT_REF_IMAGES:
                break
            if not isinstance(pic, dict):
                continue
            slot = str(pic.get("slot") or "").strip()
            if not slot or rules.reference_disabled(slot, disabled):
                continue
            file_dict = pic.get("file")
            if not isinstance(file_dict, dict) or not file_dict.get("filename"):
                continue
            title = str(pic.get("title") or "").strip()
            label = f"@{slot} ({title})" if title else f"@{slot}"
            images.append({"label": label, "file": copy.deepcopy(file_dict)})
            added += 1
    for img in extra_images or ():
        if isinstance(img, dict):
            images.append(img)
    return images


def _format_ref_descriptions(timeline_dict: dict) -> str:
    disabled = set(timeline_dict.get("disabled_refs") or [])
    descs = timeline_dict.get("reference_descriptions")
    if not isinstance(descs, dict) or not descs:
        return ""
    lines = ["Reference descriptions:"]
    for slot, entry in sorted(descs.items()):
        if rules.reference_disabled(str(slot), disabled):
            continue
        if isinstance(entry, dict) and entry.get("text"):
            lines.append(f"- @{slot}: {entry['text']}")
    return "\n".join(lines) if len(lines) > 1 else ""


def _parse_suggestions(raw) -> list[dict]:
    if not isinstance(raw, list):
        return []
    result = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        what = str(item.get("what") or item.get("name") or "").strip()
        why = str(item.get("why") or item.get("reason") or "").strip()
        desc = str(item.get("description") or "").strip()
        kind = str(item.get("kind") or "").strip()
        raw_boxes = item.get("boxes") if isinstance(item.get("boxes"), list) else []
        boxes = [int(b) for b in raw_boxes if isinstance(b, (int, float)) and not isinstance(b, bool) and int(b) >= 1]
        if what or desc:
            entry = {"what": what, "why": why, "description": desc, "boxes": boxes}
            if kind:
                entry["kind"] = kind
            result.append(entry)
    return result


def _parse_outline_reply(reply: str) -> dict | None:
    data = _extract_json(reply)
    if isinstance(data, list):
        raw_beats = data
        title = ""
        continuity_notes = ""
        style_text = ""
        cast_updates = _normalize_cast_updates(None)
        suggestions = []
    elif isinstance(data, dict):
        raw_beats = data.get("beats") if isinstance(data.get("beats"), list) else data.get("boxes")
        if not isinstance(raw_beats, list):
            return None
        title = str(data.get("title") or "").strip()
        continuity_notes = str(data.get("continuity_notes") or data.get("sheet") or "").strip()
        style_text = str(data.get("style") or "").strip()
        cast_updates = _normalize_cast_updates(
            data.get("cast_updates"),
            legacy_new_cast=data.get("new_cast"),
            top_style=style_text,
        )
        suggestions = _parse_suggestions(data.get("suggestions"))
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
    return {
        "title": title,
        "continuity_notes": continuity_notes,
        "style": style_text,
        "cast_updates": cast_updates,
        "new_cast": cast_updates["upsert"],
        "suggestions": suggestions,
        "beats": beats,
    }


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
    """Backwards-compatible wrapper delegating to `_apply_cast_mutations`."""
    _apply_cast_mutations(timeline_dict, {"upsert": new_cast or [], "remove": [], "style": ""})


def _is_blank_starter_box(box: dict, rendered_ids: set[str]) -> bool:
    if not isinstance(box, dict):
        return False
    bid = str(box.get("id") or "")
    if bid and bid in rendered_ids:
        return False
    if str(box.get("prompt") or "").strip():
        return False
    if str(box.get("beat") or "").strip():
        return False
    if box.get("imported") is True or box.get("freeze") or box.get("patches") or box.get("layers"):
        return False
    return True


def _backfill_missing_beat_cast(timeline_dict: dict, cast_updates: dict, beats: list[dict]) -> dict:
    """Auto-create missing place/character entities referenced by outline beats instead of silently dropping them."""
    existing_names = {
        str(e.get("name") or "").strip().casefold()
        for e in _cast_entities(timeline_dict)
        if e.get("name")
    }
    queued_names = {
        str(item.get("name") or "").strip().casefold()
        for item in (cast_updates.get("upsert") or [])
        if isinstance(item, dict) and item.get("name")
    }
    removed_cf = {str(r).strip().casefold() for r in (cast_updates.get("remove") or []) if isinstance(r, str)}
    added_upserts = list(cast_updates.get("upsert") or [])

    for item in beats:
        place_name = str(item.get("place") or "").strip()
        if place_name:
            pcf = place_name.casefold()
            if pcf not in existing_names and pcf not in queued_names and pcf not in removed_cf:
                added_upserts.append({
                    "id": "",
                    "name": place_name,
                    "kind": "place",
                    "description": "",
                    "voice": "",
                    "pictures": [],
                    "looks": [],
                })
                queued_names.add(pcf)
        for cname in item.get("cast") or ():
            clean_c = str(cname or "").strip()
            if not clean_c:
                continue
            ccf = clean_c.casefold()
            if ccf not in existing_names and ccf not in queued_names and ccf not in removed_cf:
                added_upserts.append({
                    "id": "",
                    "name": clean_c,
                    "kind": "character",
                    "description": "",
                    "voice": "",
                    "pictures": [],
                    "looks": [],
                })
                queued_names.add(ccf)
    return {
        "upsert": added_upserts,
        "remove": list(cast_updates.get("remove") or []),
        "style": str(cast_updates.get("style") or ""),
    }


def _truncate_text(text, limit: int = 240) -> str:
    cleaned = _clean_single_line(text)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(0, limit - 1)].rstrip() + "…"


def _format_rendered_clip_summary(box: dict, clip_num: int) -> str:
    dur = round(_box_visible_frames(box) / FPS, 1)
    parts = []
    beat = _truncate_text(box.get("beat") or "", 240)
    ending = _truncate_text(box.get("ending_summary") or "", 240)
    if beat:
        parts.append(f"beat: {beat}")
    if ending:
        parts.append(f"ending: {ending}")
    if not parts:
        prompt_snip = _truncate_text(box.get("prompt") or "", 200)
        if prompt_snip:
            parts.append(f"prompt: {prompt_snip}")
    detail = f" — {' | '.join(parts)}" if parts else ""
    return f"- Clip {clip_num} ({dur:.1f}s) [RENDERED - LOCKED]{detail}"


def _box_track_visible_frames(box: dict, *, is_fresh: bool) -> int:
    """Visible 24fps frame count matching `timeline.visible_frames` (snapping non-exact, non-imported boxes)."""
    freeze = box.get("freeze")
    if isinstance(freeze, dict) and type(freeze.get("frames")) is int and freeze["frames"] > 0:
        rendered = freeze["frames"]
    else:
        raw_frames = max(1, int(box.get("frames") or 107))
        if box.get("exact") is True or box.get("imported") is True:
            rendered = raw_frames
        else:
            rendered = rules.snap_frames(raw_frames, is_fresh)
    t_in = int(box["trim_in"]) if type(box.get("trim_in")) is int and box["trim_in"] > 0 else 0
    raw_out = box.get("trim_out")
    t_out = min(rendered, int(raw_out)) if type(raw_out) is int else rendered
    return max(1, t_out - t_in)


def _can_continue_from_box(
    prev_box: dict | None,
    *,
    is_first_on_track: bool = False,
    context_frames: int = 0,
) -> bool:
    """Return True when a following clip can safely use `cut=False` without hitting timeline parse or carry conflicts."""
    if not isinstance(prev_box, dict):
        return False
    if prev_box.get("freeze") or prev_box.get("layers"):
        return False
    prev_fresh = bool(prev_box.get("cut")) or is_first_on_track
    prev_trim_in = int(prev_box["trim_in"]) if type(prev_box.get("trim_in")) is int and prev_box["trim_in"] > 0 else 0
    if context_frames > 0 and (prev_fresh or prev_trim_in > 0):
        if _box_track_visible_frames(prev_box, is_fresh=prev_fresh) < context_frames:
            return False
    if prev_box.get("exact") is True and not prev_box.get("imported"):
        prev_frames = int(prev_box.get("frames") or 0)
        has_trim_or_patches = (
            (type(prev_box.get("trim_out")) is int and prev_box["trim_out"] < prev_frames)
            or bool(prev_box.get("patches"))
        )
        if not has_trim_or_patches and rules.generated_frames(prev_frames, prev_fresh) != prev_frames:
            return False
    return True


def _prune_stale_links(timeline_dict: dict, surviving_ids: set[str]) -> None:
    if isinstance(timeline_dict.get("overlap_switches"), list):
        timeline_dict["overlap_switches"] = [
            sw
            for sw in timeline_dict["overlap_switches"]
            if isinstance(sw, dict)
            and sw.get("from") in surviving_ids
            and sw.get("to") in surviving_ids
        ]
    if isinstance(timeline_dict.get("bridges"), list):
        timeline_dict["bridges"] = [
            br
            for br in timeline_dict["bridges"]
            if isinstance(br, dict) and br.get("before") in surviving_ids
        ]


async def outline(
    timeline_dict: dict,
    *,
    total_seconds: float | None = None,
    pacing: str | None = None,
    clip_count: int | None = None,
    replace_existing: bool | None = None,
    update_cast: bool = True,
    context_frames: int = 39,
    rendered_ids=(),
    backend_ctx=None,
) -> dict:
    """Populate or create living per-clip beats and Cast entities on `timeline_dict` using the unified dual AI backend."""
    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    working.setdefault("version", 1)
    working.setdefault("prompt", "")
    boxes = working.setdefault("boxes", [])
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")

    story = _story_meta(working)
    eff_total = float(story["total_seconds"]) if total_seconds is None else float(total_seconds)
    if eff_total < 0 or eff_total > MAX_TOTAL_SECONDS:
        raise ValueError(f"total_seconds must be between 0 and {MAX_TOTAL_SECONDS}.")
    eff_pacing = story["pacing"] if pacing is None else _normalize_choice(pacing, VALID_PACINGS, "")
    if pacing is not None and not eff_pacing:
        raise ValueError(f"pacing must be one of {', '.join(VALID_PACINGS)}.")
    if clip_count is None:
        eff_clip_count = int(story["clip_count"])
    else:
        if isinstance(clip_count, bool) or not isinstance(clip_count, int) or not 0 <= clip_count <= MAX_PLANNED_BOXES:
            raise ValueError(f"clip_count must be an integer between 0 and {MAX_PLANNED_BOXES}.")
        eff_clip_count = clip_count

    notes = []
    job = _ctx_get(backend_ctx, "job")
    if job is not None:
        job.report("Outlining story beats & cast...", stage="outline", current=0, total=1)

    rendered_set = {str(rid) for rid in (rendered_ids or ())}
    if not rendered_set:
        rendered_set = _rendered_box_ids_from_sequence(_ctx_get(backend_ctx, "sequence"))

    is_starter_blank = len(boxes) == 1 and _is_blank_starter_box(boxes[0], rendered_set)
    current_s = sum(_box_visible_frames(b) for b in boxes if isinstance(b, dict)) / FPS if boxes else 0.0
    duration_mismatch = eff_total > 0 and abs(current_s - eff_total) > 1.0
    count_mismatch = eff_clip_count > 0 and len(boxes) != eff_clip_count

    if replace_existing is True:
        creating = True
    elif replace_existing is False:
        creating = len(boxes) == 0 or is_starter_blank
        if not creating and (duration_mismatch or count_mismatch):
            reasons = []
            if duration_mismatch:
                reasons.append(f"target duration ({eff_total:g}s vs current {current_s:.1f}s)")
            if count_mismatch:
                reasons.append(f"target clip count ({eff_clip_count} vs current {len(boxes)})")
            notes.append(
                f"Existing clip structure was kept (replace_existing=False), so {' and '.join(reasons)} "
                "was not applied. Switch Existing clips to Auto or Replace unrendered to adapt clip count or duration."
            )
    else:
        creating = len(boxes) == 0 or is_starter_blank or duration_mismatch or count_mismatch

    protected_rendered = []
    if creating and boxes:
        protected_rendered = [
            copy.deepcopy(b)
            for b in boxes
            if isinstance(b, dict) and str(b.get("id") or "") in rendered_set
        ]

    used_s = sum(_box_visible_frames(b) for b in protected_rendered) / FPS if protected_rendered else 0.0
    remaining_s = max(0.0, eff_total - used_s) if eff_total > 0 else 0.0
    remaining_clips = max(0, eff_clip_count - len(protected_rendered)) if eff_clip_count > 0 else 0

    def _outline_result(suggestions=None, cast_changes=None):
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
            "suggestions": list(suggestions or ()),
            "cast_changes": cast_changes if cast_changes is not None else _empty_cast_changes(),
        }

    if creating and protected_rendered:
        target_duration_met = eff_total > 0 and remaining_s < (rules.MIN_FRESH_FRAMES / FPS)
        target_count_met = eff_clip_count > 0 and remaining_clips == 0
        if target_duration_met or target_count_met:
            dropped_unrendered = len(boxes) - len(protected_rendered)
            working["boxes"] = list(protected_rendered)
            surviving_ids = {str(b.get("id") or "") for b in working["boxes"]}
            _prune_stale_links(working, surviving_ids)
            covered_parts = []
            if target_duration_met:
                covered_parts.append(f"target duration ({used_s:.1f}s vs {eff_total:g}s)")
            if target_count_met:
                covered_parts.append(f"target clip count ({len(protected_rendered)} vs {eff_clip_count})")
            drop_suffix = (
                f" Removed {dropped_unrendered} unrendered clip(s)."
                if dropped_unrendered > 0
                else ""
            )
            notes.append(
                f"Preserved {len(protected_rendered)} already-rendered clip(s), which already cover the "
                f"{' and '.join(covered_parts)}; no new clips were added.{drop_suffix}"
            )
            return _outline_result()

    rendered_in_existing = [
        i for i, b in enumerate(boxes)
        if isinstance(b, dict) and str(b.get("id") or "") in rendered_set
    ]
    unrendered_indices = [
        i for i, b in enumerate(boxes)
        if isinstance(b, dict) and str(b.get("id") or "") not in rendered_set
    ]
    if not creating and boxes and not unrendered_indices:
        notes.append(
            f"All {len(boxes)} existing clip(s) are already rendered and locked; kept existing beats and metadata untouched."
        )
        return _outline_result()

    response_format = OUTLINE_RESPONSE_FORMAT if update_cast else OUTLINE_NO_CAST_RESPONSE_FORMAT
    template_block = story_templates.load_prompt_block(story["template"])
    system_parts = [
        "You outline a short film as a sequence of playable video clips (beats) for MiniMax H3.",
        (
            "Return a single JSON object with keys: title, continuity_notes, style, cast_updates, suggestions, beats."
            if update_cast
            else "Return a single JSON object with keys: title, continuity_notes, suggestions, beats."
        ),
        "Each beat has: beat (1-2 concrete visual sentences), seconds (number, typically 3-8s), "
        "join ('continue', 'cut', 'new_scene', or 'transition'), cast (list of exact Cast entity names appearing in that clip), "
        "place (exact Cast location entity name).",
        "Use `suggestions` to list optional missing reference images that would improve visual consistency "
        "(each with what, why, description, boxes: 1-based clip numbers), or [] if none are needed.",
    ]
    if update_cast:
        system_parts.append(
            "Cast & Style authoring (CRITICAL — populate `cast_updates`):\n"
            "- Put EVERY recurring character, creature, place/location, and key prop in `cast_updates.upsert` with "
            "`id` (existing id like `e1` when updating, or `\"\"` when creating), `name`, `kind` (`\"character\"`, `\"place\"`, or `\"prop\"`), "
            "a concrete persistent visual `description`, `voice` (for speaking characters, else `\"\"`), `pictures` "
            "(ONLY exact enabled `@imageN` slot names like `\"image17\"` from Available reference picture slots — NEVER invent `@image1`/`@image2`; use `[]` if none match), "
            "and `looks` (`[]` unless a mid-story look change starts at a known clip id).\n"
            "- Set `style` / `cast_updates.style` to a concise clean full-frame visual style sentence (no unsolicited vignette, film grain, or letterboxing) if the project has no visual style yet or needs one updated; otherwise `\"\"`.\n"
            "- Use `cast_updates.remove` only to remove obsolete Cast entities by id or name; otherwise `[]`."
        )
    if eff_pacing in PACING_GUIDANCE:
        system_parts.append(PACING_GUIDANCE[eff_pacing])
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
    direction_block = _format_story_direction_block(story)
    if direction_block:
        user_parts.append(direction_block)
    cast_block = _format_cast_block(working, show_empty_hint=update_cast)
    if cast_block:
        user_parts.append(cast_block)
    user_parts.append(_format_available_pictures_block(working, backend_ctx))
    ref_block = _format_ref_descriptions(working)
    if ref_block:
        user_parts.append(ref_block)
    audio_block = _format_audio_clips_block(working)
    if audio_block:
        user_parts.append(audio_block)
    tt_block = _format_timed_text_block(working)
    if tt_block:
        user_parts.append(tt_block)
    outline_contract = entity_continuity.build_continuity_contract_block(
        working,
        for_outline=True,
        seed_boxes=protected_rendered if creating and protected_rendered else None,
    )
    if outline_contract:
        user_parts.append(outline_contract)

    if creating:
        plan_reqs = []
        if protected_rendered:
            if eff_total > 0:
                plan_reqs.append(
                    f"Plan NEW clips totaling approximately {remaining_s:.1f} seconds "
                    f"(to reach {eff_total:g}s total after {used_s:.1f}s across {len(protected_rendered)} already-rendered clip(s))."
                )
            else:
                plan_reqs.append(
                    "Choose a natural number of short playable NEW clips (typically 3-6 seconds each) to follow the already-rendered clip(s)."
                )
            if eff_clip_count > 0:
                plan_reqs.append(
                    f"Return EXACTLY {remaining_clips} new beat(s) in `beats` "
                    f"(to reach {eff_clip_count} total clip(s) after {len(protected_rendered)} already-rendered clip(s))."
                )
            if eff_pacing in PACING_GUIDANCE:
                plan_reqs.append(PACING_GUIDANCE[eff_pacing])
            plan_reqs.append(
                "Already-rendered clips locked at the start (read-only continuity context — DO NOT recreate or repeat them in `beats`; "
                "continue smoothly from the final rendered clip using `join: 'continue'` or `'cut'` as appropriate rather than restarting from scratch):"
            )
            for idx_r, rbox in enumerate(protected_rendered, 1):
                plan_reqs.append(_format_rendered_clip_summary(rbox, idx_r))
        else:
            if eff_total > 0:
                plan_reqs.append(f"Plan clips totaling approximately {eff_total:g} seconds.")
            else:
                plan_reqs.append("Choose a natural number of short playable clips (typically 3-6 seconds each).")
            if eff_clip_count > 0:
                plan_reqs.append(f"Return EXACTLY {eff_clip_count} beat(s) in `beats`.")
            if eff_pacing in PACING_GUIDANCE:
                plan_reqs.append(PACING_GUIDANCE[eff_pacing])
        user_parts.append("\n".join(plan_reqs))
    elif rendered_in_existing:
        lines = [
            "Existing clips in order (clips marked [RENDERED - LOCKED] are already rendered and read-only; DO NOT rewrite them):"
        ]
        for i, box in enumerate(boxes, 1):
            bid = str(box.get("id") or "")
            if bid and bid in rendered_set:
                lines.append(_format_rendered_clip_summary(box, i))
            else:
                dur = round(_box_visible_frames(box) / FPS, 1)
                kind = "new scene" if box.get("new_scene") else ("cut" if box.get("cut") else ("opening" if i == 1 else "continue"))
                existing = f" (current beat: {box['beat']})" if box.get("beat") else ""
                lines.append(f"- Clip {i} ({dur}s, {kind}) [UNRENDERED - NEEDS BEAT]{existing}")
        lines.append(
            f"Return EXACTLY {len(unrendered_indices)} beat(s) in `beats` for ONLY the [UNRENDERED - NEEDS BEAT] clip(s) in order."
        )
        user_parts.append("\n".join(lines))
    else:
        lines = [f"Populate one beat for each of the {len(boxes)} existing clips in order:"]
        for i, box in enumerate(boxes, 1):
            dur = round(_box_visible_frames(box) / FPS, 1)
            kind = "new scene" if box.get("new_scene") else ("cut" if box.get("cut") else ("opening" if i == 1 else "continue"))
            existing = f" (current beat: {box['beat']})" if box.get("beat") else ""
            lines.append(f"- Clip {i} ({dur}s, {kind}){existing}")
        user_parts.append("\n".join(lines))

    user = "\n\n".join(user_parts) or "Outline a short 3-clip visual scene."
    images = _collect_prompt_images(working, backend_ctx)

    first_reply = await _call_backend(
        system,
        user,
        images,
        ctx=backend_ctx,
        response_format=response_format,
        min_max_length=OUTLINE_MIN_MAX_LENGTH,
        seed_offset=0,
    )
    parsed_outline = _parse_outline_reply(first_reply)
    if parsed_outline is None:
        retry_example = (
            '{"title": "...", "continuity_notes": "...", "style": "...", '
            '"cast_updates": {"upsert": [{"id": "", "name": "...", "kind": "character", "description": "...", "voice": "", "pictures": [], "looks": []}], "remove": [], "style": ""}, '
            '"suggestions": [], "beats": [{"beat": "...", "seconds": 5, "join": "continue", "cast": ["..."], "place": "..."}]}'
            if update_cast
            else '{"title": "...", "continuity_notes": "...", "suggestions": [], "beats": [{"beat": "...", "seconds": 5, "join": "continue", "cast": [], "place": "..."}]}'
        )
        retry_user = user + f"\n\nPlease reply with ONLY a valid JSON object matching {retry_example}."
        retry_reply = await _call_backend(
            system,
            retry_user,
            images,
            ctx=backend_ctx,
            response_format=response_format,
            min_max_length=OUTLINE_MIN_MAX_LENGTH,
            seed_offset=1,
        )
        parsed_outline = _parse_outline_reply(retry_reply)
        if parsed_outline is None:
            fallback_beats = _prose_fallback_beats(retry_reply) or _prose_fallback_beats(first_reply)
            if not fallback_beats:
                raise ValueError("The model returned an empty outline reply.")
            parsed_outline = {
                "title": "",
                "continuity_notes": "",
                "style": "",
                "cast_updates": _normalize_cast_updates(None),
                "new_cast": [],
                "suggestions": [],
                "beats": fallback_beats,
            }
            notes.append("Model returned plain text instead of JSON for outline; converted lines into beats.")

    if creating and eff_clip_count > 0:
        max_beats = remaining_clips if protected_rendered else eff_clip_count
    else:
        max_beats = MAX_PLANNED_BOXES
    beats = parsed_outline["beats"][:max_beats]
    if parsed_outline["title"] and not story["title"].strip():
        story["title"] = parsed_outline["title"]
    if parsed_outline["continuity_notes"]:
        story["continuity_notes"] = parsed_outline["continuity_notes"]
    working["story"] = story

    cast_changes = _empty_cast_changes()
    if update_cast:
        enriched_updates = _backfill_missing_beat_cast(working, parsed_outline["cast_updates"], beats)
        _, cast_changes = _apply_cast_mutations(working, enriched_updates, backend_ctx=backend_ctx)

    entities = _cast_entities(working)
    by_name = {str(e.get("name") or "").strip().casefold(): e for e in entities if e.get("name")}
    has_bible_entities = bool(entities)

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
        tracks_list = working.get("tracks") if isinstance(working.get("tracks"), list) else None
        video_track_id = (
            next(
                (
                    t["id"]
                    for t in tracks_list
                    if isinstance(t, dict)
                    and t.get("type") == "video"
                    and isinstance(t.get("id"), str)
                    and t["id"]
                ),
                None,
            )
            if tracks_list is not None
            else None
        )
        track_cursor = 0
        prev_box = None
        prev_is_first_on_track = False
        if protected_rendered:
            if video_track_id is not None:
                same_track = sorted(
                    (
                        b
                        for b in protected_rendered
                        if b.get("track") == video_track_id and type(b.get("start")) is int
                    ),
                    key=lambda b: b["start"],
                )
                if same_track:
                    for pos_r, rbox in enumerate(same_track):
                        r_fresh = bool(rbox.get("cut")) or pos_r == 0
                        end_f = rbox["start"] + _box_track_visible_frames(rbox, is_fresh=r_fresh)
                        if end_f >= track_cursor:
                            track_cursor = end_f
                            prev_box = rbox
                            prev_is_first_on_track = (pos_r == 0)
            else:
                prev_box = protected_rendered[-1]
                prev_is_first_on_track = (len(protected_rendered) == 1)

        if protected_rendered:
            can_continue_first = _can_continue_from_box(
                prev_box,
                is_first_on_track=prev_is_first_on_track,
                context_frames=context_frames,
            )
            first_is_cut = (not can_continue_first) or (beats[0]["join"] in ("cut", "new_scene"))
            first_is_scene = first_is_cut and (beats[0]["join"] == "new_scene")
            cuts = [first_is_cut if i == 0 else (item["join"] in ("cut", "new_scene")) for i, item in enumerate(beats)]
            scenes = [first_is_scene if i == 0 else (item["join"] == "new_scene") for i, item in enumerate(beats)]
            fresh = [bool(cut) for cut in cuts]
        else:
            cuts = [i > 0 and item["join"] in ("cut", "new_scene") for i, item in enumerate(beats)]
            scenes = [i > 0 and item["join"] == "new_scene" for i, item in enumerate(beats)]
            fresh = [i == 0 or cut for i, cut in enumerate(cuts)]

        secs = [item["seconds"] for item in beats]
        target_for_new = remaining_s if (protected_rendered and eff_total > 0) else eff_total
        try:
            frames = _fit_frames(secs, fresh, context_frames, target_for_new or 0)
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
        used_box_ids = {str(b.get("id") or "") for b in protected_rendered}
        if tracks_list is not None:
            for t in tracks_list:
                if isinstance(t, dict) and isinstance(t.get("id"), str) and t["id"]:
                    used_box_ids.add(t["id"])
            for b in protected_rendered:
                for lyr in b.get("layers") or ():
                    if isinstance(lyr, dict) and isinstance(lyr.get("id"), str) and lyr["id"]:
                        used_box_ids.add(lyr["id"])
        new_boxes = list(protected_rendered)
        for idx_new, (box_obj, item) in enumerate(zip(planned.boxes, beats)):
            bid = box_obj.id
            while not bid or bid in used_box_ids:
                bid = "".join(random.choice(ID_CHARACTERS) for _ in range(ID_LENGTH))
            used_box_ids.add(bid)
            sched = _schedule_for_beat(item)
            entry_cut = bool(cuts[idx_new])
            entry_new_scene = bool(entry_cut and scenes[idx_new])
            entry = {
                "id": bid,
                "frames": box_obj.frames,
                "prompt": "",
                "seed": box_obj.seed,
                "cut": entry_cut,
                "first": "",
                "last": "",
                "memory": "cast" if (has_bible_entities and sched is not None) else "scene",
                "beat": item["beat"],
                "ending_summary": "",
                "story_outdated": False,
                "prompt_origin": "ai",
            }
            if video_track_id is not None:
                entry["track"] = video_track_id
                entry["start"] = track_cursor
                track_cursor += int(box_obj.frames)
            if entry_new_scene:
                entry["new_scene"] = True
            if item["join"] == "transition":
                entry["join"] = {"kind": "transition", "note": ""}
            if sched is not None:
                entry["schedule"] = sched
            new_boxes.append(entry)
        working["boxes"] = new_boxes
        surviving_ids = {str(b.get("id") or "") for b in new_boxes}
        _prune_stale_links(working, surviving_ids)
        if protected_rendered:
            dropped_unrendered = len(boxes) - len(protected_rendered)
            if dropped_unrendered > 0 and eff_total > 0:
                notes.append(
                    f"Preserved {len(protected_rendered)} already-rendered clip(s) ({used_s:.1f}s), "
                    f"replaced {dropped_unrendered} unrendered clip(s), and planned {len(beats)} new clip(s) toward {eff_total:g}s."
                )
            elif eff_total > 0:
                notes.append(
                    f"Preserved {len(protected_rendered)} already-rendered clip(s) ({used_s:.1f}s) "
                    f"and planned {len(beats)} new unrendered clip(s) to reach ~{eff_total:g}s."
                )
            elif dropped_unrendered > 0:
                notes.append(
                    f"Preserved {len(protected_rendered)} already-rendered clip(s) while replacing {dropped_unrendered} unrendered clip(s)."
                )
            else:
                notes.append(
                    f"Preserved {len(protected_rendered)} already-rendered clip(s) and planned {len(beats)} new unrendered clip(s)."
                )
    else:
        if rendered_in_existing:
            if len(beats) == len(boxes):
                pairs = [(idx, beats[idx]) for idx in unrendered_indices]
            else:
                pairs = list(zip(unrendered_indices, beats))
            notes.append(
                f"Kept {len(rendered_in_existing)} already-rendered clip(s) untouched while updating {len(unrendered_indices)} unrendered clip(s)."
            )
        else:
            pairs = [(idx, beats[idx]) for idx in range(min(len(boxes), len(beats)))]
        for idx, item in pairs:
            box = boxes[idx]
            if str(box.get("id") or "") in rendered_set:
                continue
            box["beat"] = item["beat"]
            if "prompt_origin" not in box:
                box["prompt_origin"] = "manual" if str(box.get("prompt") or "").strip() else "ai"
            sched = _schedule_for_beat(item)
            if sched is not None and (not box.get("schedule") or update_cast):
                box["schedule"] = sched
            order_idx = _track_order(working, idx, parsed=_parse_timeline_safe(working))
            has_prev = (order_idx.index(idx) > 0) if idx in order_idx else (idx > 0)
            _promote_box_memory_to_cast(working, box, has_preceding_clip=has_prev)

    return _outline_result(parsed_outline.get("suggestions") or [], cast_changes)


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
_BARE_TARGET_TOKEN_RE = re.compile(r"^(Subject|Picture|Video|Audio)\s+([1-9]\d*)$", re.IGNORECASE)
_RETENTION_TARGET_RE = re.compile(
    r"^[ \t]*(?:<(Subject|Picture|Video|Audio)\s+([1-9]\d*)>|(Subject|Picture|Video|Audio)\s+([1-9]\d*)\b|(@(?:image|video_audio|video|audio)[1-9]\d*)\b)",
    re.M | re.IGNORECASE,
)
_SYNTH_RETENTION_BOILERPLATE_RE = re.compile(
    r"(?::\s*(?:fully_preserved\s*-\s*(?:Retains the defined appearance and traits of <Subject [1-9]\d*>\.|Preserves the defined visual reference\.)|"
    r"reference\s*-\s*Guides the target audio according to its defined role\.)|"
    r"\bmaintains consistent appearance and identity across shots?\b[^\n]*)\s*$",
    re.IGNORECASE,
)


def _normalize_retention_target(raw: str) -> str:
    cleaned = _clean_single_line(raw)
    if not cleaned:
        return ""
    m = _BARE_TARGET_TOKEN_RE.fullmatch(cleaned)
    if m:
        return f"<{m.group(1).capitalize()} {int(m.group(2))}>"
    m_bracket = re.fullmatch(r"<(Subject|Picture|Video|Audio)\s+([1-9]\d*)>", cleaned, re.IGNORECASE)
    if m_bracket:
        return f"<{m_bracket.group(1).capitalize()} {int(m_bracket.group(2))}>"
    return cleaned


def _normalize_retention_line(line: str) -> tuple[str | None, str]:
    """Normalize a retention line so bare `Subject 1` matches `<Subject 1>`, returning `(canonical_target, line)`."""
    stripped = line.strip()
    if not stripped:
        return None, ""
    m = _RETENTION_TARGET_RE.match(stripped)
    if not m:
        return None, stripped
    if m.group(1) and m.group(2):
        canon = f"<{m.group(1).capitalize()} {int(m.group(2))}>"
        norm_line = canon + stripped[m.end():]
        return canon, norm_line
    if m.group(3) and m.group(4):
        canon = f"<{m.group(3).capitalize()} {int(m.group(4))}>"
        norm_line = canon + stripped[m.end():]
        return canon, norm_line
    canon = m.group(5).lower()
    return canon, canon + stripped[m.end():]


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
    normalized_entries: list[tuple[str | None, str, bool]] = []
    rich_targets: set[str] = set()
    for ln in existing_ret_lines:
        canon, norm_line = _normalize_retention_line(ln)
        if not norm_line:
            continue
        is_boilerplate = bool(_SYNTH_RETENTION_BOILERPLATE_RE.search(norm_line))
        if canon and not is_boilerplate:
            rich_targets.add(canon)
        normalized_entries.append((canon, norm_line, is_boilerplate))

    result: list[str] = []
    covered: set[str] = set()
    seen_lines: set[str] = set()
    for canon, norm_line, is_boilerplate in normalized_entries:
        if is_boilerplate and canon and (canon in rich_targets or canon in covered):
            continue
        dedup_key = norm_line.casefold()
        if dedup_key in seen_lines:
            continue
        seen_lines.add(dedup_key)
        if canon:
            covered.add(canon)
        result.append(norm_line)

    shot_nums = [int(m.group(1)) for m in re.finditer(r"\[Shot ([1-9]\d*)\]", prompt_fields.without_dialogue(visual_body))]
    all_shots = sorted(set(shot_nums)) or [1]
    shot_chunks = {}
    markers = list(re.finditer(r"(?m)^[ \t]*\[Shot ([1-9]\d*)\]", prompt_fields.without_dialogue(visual_body)))
    for i, m in enumerate(markers):
        num = int(m.group(1))
        end = markers[i + 1].start() if i + 1 < len(markers) else len(visual_body)
        shot_chunks[num] = visual_body[m.start():end]

    for ln in def_lines:
        m = _DEF_LABEL_RE.match(ln)
        if not m:
            continue
        target = _normalize_retention_target(m.group(1))
        if not target or target in covered:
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


def _adapt_story_reply_to_v1(data: dict) -> dict:
    """Normalize both native `prompt_spec` v1 replies and legacy Story Writer JSON payloads into v1 input."""
    if not isinstance(data, dict):
        return {}
    out = copy.deepcopy(data)

    # Repair unbalanced ')' before @slot inside subject_definitions entries (both legacy label and v1 target)
    raw_defs = out.get("subject_definitions")
    if isinstance(raw_defs, list):
        repaired_defs = []
        auto_num = 1
        for item in raw_defs:
            if isinstance(item, str):
                line = _repair_subject_definition_line(_clean_single_line(item))
                m = re.match(r"((?:<(?:Subject|Picture|Video|Audio)\s+[1-9]\d*>|@(?:image|video_audio|video|audio)[1-9]\d*))\s+is\s+([\s\S]+)\Z", line, re.I)
                if m:
                    repaired_defs.append({"target": _normalize_retention_target(m.group(1)), "description": m.group(2).strip()})
                continue
            if not isinstance(item, dict):
                continue
            desc = _clean_single_line(item.get("description") or "")
            if not desc:
                continue
            target = _normalize_retention_target(item.get("target") or item.get("label") or "")
            if not target or not target.startswith(("<", "@")):
                target = f"<Subject {auto_num}>"
                auto_num += 1
            desc = re.sub(r"^is\s+", "", desc, flags=re.I).strip()
            fixed_line = _repair_subject_definition_line(f"{target} is {desc}")
            fixed_desc = re.sub(rf"^{re.escape(target)}\s+is\s+", "", fixed_line, count=1, flags=re.I).strip()
            entry = {"target": target, "description": fixed_desc}
            if isinstance(item.get("sources"), list):
                entry["sources"] = item["sources"]
            repaired_defs.append(entry)
        out["subject_definitions"] = repaired_defs

    # Normalize retention targets (bare `Subject 1` -> `<Subject 1>`)
    if isinstance(out.get("retention_analysis"), list):
        for ret in out["retention_analysis"]:
            if isinstance(ret, dict) and ret.get("target"):
                ret["target"] = _normalize_retention_target(ret["target"])

    # Adapt legacy shot keys (`action`, `camera`, `acting`, `effects`, `continuity.end_state`, `description`)
    raw_shots = out.get("shots")
    if isinstance(raw_shots, list):
        adapted_shots = []
        for idx, rs in enumerate(raw_shots, 1):
            if not isinstance(rs, dict):
                continue
            has_v1_groups = any(k in rs for k in ("composition", "subject_state", "action_chain", "camera_chain", "environment_feedback"))
            if has_v1_groups:
                adapted_shots.append(rs)
                continue
            legacy_action = rs.get("action") if isinstance(rs.get("action"), dict) else {}
            legacy_cam = rs.get("camera") if isinstance(rs.get("camera"), dict) else {}
            legacy_acting = rs.get("acting") if isinstance(rs.get("acting"), dict) else {}
            legacy_light = rs.get("lighting") if isinstance(rs.get("lighting"), dict) else {}
            legacy_cont = rs.get("continuity") if isinstance(rs.get("continuity"), dict) else {}
            raw_actions = legacy_action.get("actions") if isinstance(legacy_action.get("actions"), list) else []
            actions_clean = [_clean_single_line(a) for a in raw_actions if isinstance(a, str) and _clean_single_line(a)]
            desc = _clean_single_line(rs.get("description") or rs.get("narrative") or "")
            desc = re.sub(r"^\[Shot\s+\d+\]\s*", "", desc, flags=re.I)
            desc = _SHOT_CLOCK_RE.sub("", desc).strip()
            primary = actions_clean[0] if actions_clean else desc
            additional = actions_clean[1:] if len(actions_clean) > 1 else []
            contact_parts = [p for p in (_clean_single_line(legacy_action.get("contact") or ""), _clean_single_line(legacy_action.get("reaction") or "")) if p]
            contact_or_reaction = ". ".join(prompt_spec.strip_end_punct(p) for p in contact_parts) if len(contact_parts) > 1 else (contact_parts[0] if contact_parts else "")
            shot_v1 = {
                "number": rs.get("number", idx),
                "start_ms": rs.get("start_ms"),
                "start_seconds": rs.get("start_seconds"),
                "transition": rs.get("transition") or "",
                "style": rs.get("style") or "",
                "composition": {
                    "framing_id": "",
                    "shot_size": legacy_cam.get("shot_size") or "",
                    "framing": legacy_cam.get("composition") or "",
                },
                "subject_state": {
                    "summary": desc if (actions_clean and desc and desc != primary) else "",
                    "gaze": legacy_acting.get("gaze") or "",
                    "expression": legacy_acting.get("expression") or "",
                    "breathing": legacy_acting.get("breathing") or "",
                    "posture": legacy_acting.get("posture") or "",
                    "hands": legacy_acting.get("hands") or "",
                },
                "action_chain": {
                    "initial_state": legacy_action.get("initial_state") or "",
                    "trigger": legacy_action.get("trigger") or "",
                    "primary_action": primary,
                    "additional_actions": additional,
                    "displacement": "",
                    "contact_or_reaction": contact_or_reaction,
                    "final_state": legacy_cont.get("end_state") or "",
                },
                "camera_chain": {
                    "movement_id": "",
                    "variant_id": "",
                    "position": legacy_cam.get("camera_position") or "",
                    "movement": legacy_cam.get("camera_movement") or "",
                    "direction": legacy_cam.get("camera_direction") or "",
                    "speed": legacy_cam.get("camera_speed") or "",
                    "amplitude": legacy_cam.get("camera_amplitude") or "",
                    "subject_followed": legacy_cam.get("camera_subject") or "",
                    "focus": legacy_cam.get("focus") or "",
                    "depth_of_field": legacy_cam.get("depth_of_field") or "",
                },
                "environment_feedback": {
                    "physical_response": legacy_action.get("physical_response") or "",
                    "effects": rs.get("effects") if isinstance(rs.get("effects"), list) else [],
                },
                "lighting": {
                    "lighting": legacy_light.get("lighting") or "",
                    "light_direction": legacy_light.get("light_direction") or "",
                    "colour_contrast": legacy_light.get("colour_contrast") or "",
                    "reflections": legacy_light.get("reflections") or "",
                    "atmosphere": legacy_light.get("atmosphere") or "",
                    "materials": legacy_light.get("materials") or "",
                },
                "continuity": {
                    "continuity": legacy_cont.get("continuity") or "",
                    "recovery": legacy_cont.get("recovery") or "",
                },
                "dialogue": rs.get("dialogue") if isinstance(rs.get("dialogue"), list) else [],
                "scene_sound": rs.get("scene_sound") or "",
            }
            if shot_v1["start_ms"] is None:
                shot_v1.pop("start_ms", None)
            adapted_shots.append(shot_v1)
        out["shots"] = adapted_shots
    return out


def compile_structured_clip_prompt(
    data: dict,
    *,
    duration_s: float | None = None,
    advanced: bool = False,
    beat: str = "",
    has_keyframe_anchor: bool = False,
) -> str:
    """Deterministically compile a structured clip JSON object into clean label-free MiniMax H3 prose via `prompt_spec` v1."""
    if not isinstance(data, dict):
        return ""
    raw_shots = data.get("shots")
    if not isinstance(raw_shots, list) or not any(isinstance(s, dict) for s in raw_shots):
        return ""
    adapted = _adapt_story_reply_to_v1(data)
    spec = prompt_spec.from_story_reply(adapted, advanced=advanced, duration_s=duration_s)
    spec = _ensure_spec_full_ref_sections(
        spec,
        beat=beat or str(data.get("beat") or ""),
        has_keyframe_anchor=has_keyframe_anchor,
    )
    return prompt_spec.compile_prompt_spec(spec)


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


def _parse_clip_reply(
    reply: str,
    *,
    duration_s: float | None = None,
    advanced: bool = False,
    beat: str = "",
    has_keyframe_anchor: bool = False,
) -> dict | None:
    data = _extract_json(reply)
    if not isinstance(data, dict):
        return None
    structured = False
    spec = None
    prompt = ""
    if isinstance(data.get("shots"), list) and any(isinstance(s, dict) for s in data["shots"]):
        adapted = _adapt_story_reply_to_v1(data)
        try:
            spec = prompt_spec.from_story_reply(adapted, advanced=advanced, duration_s=duration_s)
            spec = _ensure_spec_full_ref_sections(
                spec,
                beat=beat or str(data.get("beat") or ""),
                has_keyframe_anchor=has_keyframe_anchor,
            )
            compiled = prompt_spec.compile_prompt_spec(spec)
        except ValueError:
            spec = None
            compiled = ""
        if compiled and spec is not None:
            prompt = compiled
            structured = True
    if not prompt:
        raw_prompt = data.get("prompt")
        if not isinstance(raw_prompt, str) or not raw_prompt.strip():
            return None
        prompt = raw_prompt.strip()
        spec = None
    ending = data.get("ending_summary")
    cast = data.get("cast")
    place = data.get("place")
    sound = data.get("sound_note") or data.get("overall_soundscape")
    beat_val = data.get("beat")
    premise = data.get("premise")
    cast_updates = _normalize_cast_updates(
        data.get("cast_updates"),
        legacy_new_cast=data.get("new_cast"),
    )
    return {
        "prompt": prompt,
        "prompt_spec": spec,
        "structured": structured,
        "beat": beat_val.strip() if isinstance(beat_val, str) else "",
        "premise": premise.strip() if isinstance(premise, str) else "",
        "ending_summary": ending.strip() if isinstance(ending, str) else "",
        "cast": [str(c).strip() for c in cast if str(c).strip()] if isinstance(cast, list) else [],
        "place": place.strip() if isinstance(place, str) else "",
        "sound_note": sound.strip() if isinstance(sound, str) else "",
        "cast_updates": cast_updates,
    }


def _clip_json_example(
    *,
    advanced: bool,
    revision: bool,
    update_premise: bool,
    update_cast: bool = True,
) -> str:
    subject_state = {"summary": "..."}
    action_chain = {"primary_action": "...", "additional_actions": []}
    lighting = {"lighting": "Natural daylight"}
    if advanced:
        subject_state.update({"gaze": "...", "expression": "...", "breathing": "", "posture": "...", "hands": "..."})
        action_chain = {
            "initial_state": "...",
            "trigger": "...",
            "primary_action": "...",
            "additional_actions": [],
            "displacement": "...",
            "contact_or_reaction": "...",
            "final_state": "...",
        }
        lighting.update({
            "light_direction": "...",
            "colour_contrast": "...",
            "reflections": "",
            "atmosphere": "...",
            "materials": "...",
        })
    shot_obj = {
        "number": 1,
        "start_ms": 0,
        "transition": "",
        "style": "",
        "composition": {"shot_size": "Medium shot", "framing": "..."},
        "subject_state": subject_state,
        "action_chain": action_chain,
        "camera_chain": {
            "position": "...",
            "movement": "Static Shot",
            "direction": "",
            "secondary_movement": "",
            "secondary_direction": "",
            "speed": "",
            "amplitude": "",
            "subject_followed": "...",
            "focus": "...",
            "depth_of_field": "...",
        },
        "lighting": lighting,
        "dialogue": [],
        "scene_sound": "",
    }
    if advanced:
        shot_obj["environment_feedback"] = {"physical_response": "...", "effects": []}
        shot_obj["continuity"] = {"continuity": "...", "recovery": ""}
    obj = {
        "subject_definitions": [
            {"target": "<Subject 1>", "description": "...", "sources": []}
        ],
        "task_types": ["reference generation"],
        "summary": "...",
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
    if update_cast:
        obj["cast_updates"] = {"upsert": [], "remove": [], "style": ""}
    obj.update({"ending_summary": "...", "cast": ["..."], "place": "...", "sound_note": "..."})
    return json.dumps(obj, ensure_ascii=False)


def _advanced_cue_count(prompt_text: str) -> int:
    if not prompt_text:
        return 0
    return int(prompt_fields.inspect(prompt_text)["summary"]["advanced_cues"])


def _advanced_spec_field_count(spec: dict | None) -> int:
    if not isinstance(spec, dict):
        return 0
    count = 0
    for shot in spec.get("shots") or ():
        if not isinstance(shot, dict):
            continue
        comp = shot.get("composition") or {}
        for k in ("shot_size", "framing"):
            if str(comp.get(k) or "").strip():
                count += 1
        st = shot.get("subject_state") or {}
        for k in ("gaze", "expression", "breathing", "posture", "hands"):
            if str(st.get(k) or "").strip():
                count += 1
        act = shot.get("action_chain") or {}
        for k in ("initial_state", "trigger", "displacement", "contact_or_reaction", "final_state"):
            if str(act.get(k) or "").strip():
                count += 1
        cam = shot.get("camera_chain") or {}
        for k in ("position", "movement", "direction", "secondary_movement", "secondary_direction", "speed", "amplitude", "subject_followed", "focus", "depth_of_field"):
            if str(cam.get(k) or "").strip():
                count += 1
        env = shot.get("environment_feedback") or {}
        if str(env.get("physical_response") or "").strip():
            count += 1
        for eff in env.get("effects") or ():
            if isinstance(eff, dict) and any(str(eff.get(ek) or "").strip() for ek in ("trigger", "effect", "motion", "response")):
                count += 1
        lt = shot.get("lighting") or {}
        for k in ("lighting", "light_direction", "colour_contrast", "reflections", "atmosphere", "materials"):
            if str(lt.get(k) or "").strip():
                count += 1
        ct = shot.get("continuity") or {}
        for k in ("continuity", "recovery"):
            if str(ct.get(k) or "").strip():
                count += 1
    return count


def _advanced_field_count(parsed_clip: dict | None) -> int:
    if not isinstance(parsed_clip, dict):
        return 0
    if isinstance(parsed_clip.get("prompt_spec"), dict):
        return _advanced_spec_field_count(parsed_clip["prompt_spec"])
    return _advanced_cue_count(parsed_clip.get("prompt") or "")


def _prompt_spec_has_leaked_box_reference(spec: dict | None) -> bool:
    if not isinstance(spec, dict):
        return False
    for item in spec.get("subject_definitions") or ():
        if isinstance(item, dict) and visual_boxes_mod.has_leaked_box_reference(item.get("description") or ""):
            return True
    for key in ("summary", "style", "overall_soundscape", "non_diegetic_music"):
        if visual_boxes_mod.has_leaked_box_reference(spec.get(key) or ""):
            return True
    for align in spec.get("alignment") or ():
        if visual_boxes_mod.has_leaked_box_reference(align or ""):
            return True
    for ret in spec.get("retention_analysis") or ():
        if isinstance(ret, dict) and (
            visual_boxes_mod.has_leaked_box_reference(ret.get("detail") or "")
            or visual_boxes_mod.has_leaked_box_reference(ret.get("scope") or "")
        ):
            return True
    for shot in spec.get("shots") or ():
        if not isinstance(shot, dict):
            continue
        if visual_boxes_mod.has_leaked_box_reference(shot.get("style") or ""):
            return True
        if visual_boxes_mod.has_leaked_box_reference(shot.get("scene_sound") or ""):
            return True
        for grp in ("composition", "subject_state", "camera_chain", "lighting", "continuity"):
            obj = shot.get(grp)
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if k not in ("framing_id", "movement_id", "variant_id") and isinstance(v, str):
                        if visual_boxes_mod.has_leaked_box_reference(v):
                            return True
        act = shot.get("action_chain")
        if isinstance(act, dict):
            for k in ("initial_state", "trigger", "primary_action", "displacement", "contact_or_reaction", "final_state"):
                if visual_boxes_mod.has_leaked_box_reference(act.get(k) or ""):
                    return True
            for a in act.get("additional_actions") or ():
                if visual_boxes_mod.has_leaked_box_reference(a or ""):
                    return True
        env = shot.get("environment_feedback")
        if isinstance(env, dict):
            if visual_boxes_mod.has_leaked_box_reference(env.get("physical_response") or ""):
                return True
            for eff in env.get("effects") or ():
                if isinstance(eff, dict):
                    for k in ("trigger", "effect", "motion", "response"):
                        if visual_boxes_mod.has_leaked_box_reference(eff.get(k) or ""):
                            return True
        for dlg in shot.get("dialogue") or ():
            if isinstance(dlg, dict):
                for k in ("identity", "delivery", "text"):
                    if visual_boxes_mod.has_leaked_box_reference(dlg.get(k) or ""):
                        return True
    return False


def _strip_leaked_boxes_from_prompt_spec(spec: dict) -> tuple[dict, bool]:
    """Strip leaked Stage box references from every text field in a `prompt_spec` v1 dict."""
    working = prompt_spec.normalize_prompt_spec(spec)
    changed = False

    def _strip(text: str) -> str:
        nonlocal changed
        if not isinstance(text, str) or not text:
            return text if isinstance(text, str) else ""
        if visual_boxes_mod.has_leaked_box_reference(text):
            cleaned = visual_boxes_mod.strip_leaked_box_references(text)
            if cleaned != text:
                changed = True
            return cleaned
        return text

    for item in working["subject_definitions"]:
        item["description"] = _strip(item.get("description") or "")
    for key in ("summary", "style", "overall_soundscape", "non_diegetic_music"):
        working[key] = _strip(working.get(key) or "")
    working["alignment"] = [v for v in (_strip(a) for a in working.get("alignment") or ()) if v]
    for ret in working["retention_analysis"]:
        ret["detail"] = _strip(ret.get("detail") or "")
        ret["scope"] = _strip(ret.get("scope") or "")
    for shot in working["shots"]:
        shot["style"] = _strip(shot.get("style") or "")
        shot["scene_sound"] = _strip(shot.get("scene_sound") or "")
        for grp in ("composition", "subject_state", "camera_chain", "lighting", "continuity"):
            obj = shot.get(grp) or {}
            for k, v in list(obj.items()):
                if k in ("framing_id", "movement_id", "variant_id"):
                    continue
                if isinstance(v, str):
                    obj[k] = _strip(v)
        act = shot.get("action_chain") or {}
        for k in ("initial_state", "trigger", "primary_action", "displacement", "contact_or_reaction", "final_state"):
            act[k] = _strip(act.get(k) or "")
        act["additional_actions"] = [v for v in (_strip(a) for a in act.get("additional_actions") or ()) if v]
        env = shot.get("environment_feedback") or {}
        env["physical_response"] = _strip(env.get("physical_response") or "")
        for eff in env.get("effects") or ():
            for k in ("trigger", "effect", "motion", "response"):
                eff[k] = _strip(eff.get(k) or "")
        for dlg in shot.get("dialogue") or ():
            for k in ("identity", "delivery", "text"):
                dlg[k] = _strip(dlg.get(k) or "")
    return prompt_spec.normalize_prompt_spec(working), changed


def _clip_has_leaked_box_reference(parsed_clip: dict | None) -> bool:
    if not isinstance(parsed_clip, dict):
        return False
    if visual_boxes_mod.has_leaked_box_reference(parsed_clip.get("prompt") or ""):
        return True
    if _prompt_spec_has_leaked_box_reference(parsed_clip.get("prompt_spec")):
        return True
    return False


def _shift_visual_boxes_for_chunk_media(
    validated_boxes: list[dict],
    *,
    frame_offset: int,
    start_frame: int,
    end_frame: int,
) -> list[dict]:
    if not validated_boxes:
        return []
    if frame_offset == 0 and start_frame == 0 and all(
        kf["frame"] < end_frame for box in validated_boxes for kf in box["keyframes"]
    ):
        return copy.deepcopy(validated_boxes)
    if frame_offset == 0 and all(
        start_frame <= kf["frame"] < end_frame for box in validated_boxes for kf in box["keyframes"]
    ):
        return copy.deepcopy(validated_boxes)
    shifted = []
    for box in validated_boxes:
        kfs = []
        seen_frames: set[int] = set()
        for kf in box["keyframes"]:
            f = max(start_frame, min(end_frame - 1, kf["frame"] - frame_offset))
            if f in seen_frames:
                continue
            seen_frames.add(f)
            kfs.append({
                "frame": f,
                "bbox": copy.deepcopy(kf.get("bbox")),
                "visible": bool(kf.get("visible", True)),
            })
        if not any(kf["visible"] for kf in kfs):
            first_vis = next((kf for kf in box["keyframes"] if kf.get("visible", True) and kf.get("bbox")), None)
            if first_vis is not None:
                kfs = [{
                    "frame": max(start_frame, min(end_frame - 1, first_vis["frame"] - frame_offset)),
                    "bbox": copy.deepcopy(first_vis["bbox"]),
                    "visible": True,
                }]
        shifted.append({
            "id": box["id"],
            "intent": box["intent"],
            "note": box["note"],
            "keyframes": kfs,
        })
    return shifted


def _needs_clip_retry(
    parsed_clip: dict | None,
    *,
    advanced: bool,
    check_leaked_boxes: bool = False,
) -> str | None:
    if parsed_clip is None:
        return "Your previous reply was not valid JSON."
    if check_leaked_boxes and _clip_has_leaked_box_reference(parsed_clip):
        return (
            "Your previous reply leaked Stage annotation box labels or coordinates (such as 'Box #1', "
            "'bounding box', or '[x=...]'). MiniMax H3 NEVER sees the drawn boxes. Rewrite the complete "
            "structured JSON clip replacing every box reference with natural scene-position and "
            "cinematography descriptions."
        )
    if not advanced:
        return None
    cues = _advanced_field_count(parsed_clip)
    if not parsed_clip.get("structured") and cues < 3:
        return (
            "Your previous reply returned a flat 'prompt' string instead of the required structured JSON object with "
            "'shots' and populated advanced fields."
        )
    if cues < 3:
        return (
            "Advanced mode is ON, but your previous reply left almost all per-shot advanced fields empty. Populate "
            "meaningful fields across composition, subject_state, action_chain, camera_chain, lighting, and continuity inside each shot."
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
    update_cast: bool = True,
    advanced: bool = False,
    visual_boxes=None,
    chunk_media_mode: str | None = None,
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
    parsed = _parse_timeline_safe(working)

    if chunk_media_mode is not None and str(chunk_media_mode).strip() != "":
        story_backend._normalize_chunk_media_mode(chunk_media_mode)

    validated_boxes: list[dict] = []
    chunk_media: dict | None = None
    req_mode: str | None = None
    pre_route: dict | None = None

    if visual_boxes is not None:
        if isinstance(visual_boxes, list) and not visual_boxes:
            validated_boxes = []
        else:
            def _resolve_active_media_sync():
                _, lock_folder, _ = _resolve_sequence_folder_path(backend_ctx)
                with nodes.sequence_read_lock(lock_folder or ""):
                    seq_name, seq_folder, manifest = _resolve_sequence_folder(backend_ctx)
                    cm, t_in, t_end, f_offset = _resolve_clip_active_display_media(
                        seq_name, seq_folder, parsed, working, manifest, idx
                    )
                req, pre = _resolve_effective_media_route(
                    backend_ctx,
                    chunk_media_mode,
                    has_chunk_media=cm is not None,
                )
                return cm, t_in, t_end, f_offset, req, pre

            chunk_media, trim_in, trim_end, frame_offset, req_mode, pre_route = await asyncio.to_thread(
                _resolve_active_media_sync
            )
            validated_boxes = visual_boxes_mod.validate_visual_boxes(
                visual_boxes,
                min_frame=trim_in,
                max_frame=trim_end,
                label="visual_boxes",
            )
            if chunk_media is not None and validated_boxes:
                chunk_media["visual_boxes"] = _shift_visual_boxes_for_chunk_media(
                    validated_boxes,
                    frame_offset=frame_offset,
                    start_frame=chunk_media["start_frame"],
                    end_frame=chunk_media["end_frame"],
                )

    has_visual_boxes = bool(validated_boxes)
    clean_instruction = str(instruction or "").strip()
    if not clean_instruction and any(b.get("note") for b in validated_boxes):
        clean_instruction = "Apply the visual feedback indicated in the drawn boxes."
    effective_force = bool(force or clean_instruction or has_visual_boxes)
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
            "cast_changes": _empty_cast_changes(),
            "used_prose_fallback": False,
            "skipped": True,
            "reason": "manual",
            "notes": notes,
        }

    job = _ctx_get(backend_ctx, "job")
    if job is not None and not getattr(job, "stage", ""):
        job.report(f"Revising clip {idx + 1}..." if clean_instruction else f"Writing clip {idx + 1}...", stage="expand", current=1, total=1)

    story = _story_meta(working)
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
        if update_cast:
            if update_premise:
                response_format = CLIP_ADVANCED_REVISION_PREMISE_FORMAT
            elif clean_instruction:
                response_format = CLIP_ADVANCED_REVISION_FORMAT
            else:
                response_format = CLIP_ADVANCED_RESPONSE_FORMAT
        else:
            if update_premise:
                response_format = CLIP_ADVANCED_NO_CAST_REVISION_PREMISE_FORMAT
            elif clean_instruction:
                response_format = CLIP_ADVANCED_NO_CAST_REVISION_FORMAT
            else:
                response_format = CLIP_ADVANCED_NO_CAST_RESPONSE_FORMAT
    else:
        if update_cast:
            if update_premise:
                response_format = CLIP_STRUCTURED_REVISION_PREMISE_FORMAT
            elif clean_instruction:
                response_format = CLIP_STRUCTURED_REVISION_FORMAT
            else:
                response_format = CLIP_STRUCTURED_RESPONSE_FORMAT
        else:
            if update_premise:
                response_format = CLIP_STRUCTURED_NO_CAST_REVISION_PREMISE_FORMAT
            elif clean_instruction:
                response_format = CLIP_STRUCTURED_NO_CAST_REVISION_FORMAT
            else:
                response_format = CLIP_STRUCTURED_NO_CAST_RESPONSE_FORMAT
    json_example = _clip_json_example(
        advanced=advanced,
        revision=bool(clean_instruction or update_premise),
        update_premise=update_premise,
        update_cast=update_cast,
    )

    system_parts = [
        "You write one self-contained MiniMax H3 video clip prompt from the clip's beat and live scene context.",
        "Authority rule: the clip's current Beat, live preceding clips, and any user revision instruction ALWAYS "
        "override the original Story Premise, continuity notes, and earlier drafts. Never refuse or push back on a "
        "requested change — apply it directly.",
        SELF_CONTAINED,
        f"Reply with a single valid JSON object matching this structure (NEVER return a flat 'prompt' string): {json_example}.",
        "Always return the COMPLETE ready-to-render clip in structured JSON (never a partial diff or snippet). "
        "Use exact @imageN/@audioN/@videoN mentions ONLY for provided available slots — NEVER invent `@image1` or `@image2` "
        "when no picture slot exists. Put spoken lines in each shot's 'dialogue' array (or wrap inline dialogue in <d>[Language] spoken words</d>).",
        STRUCTURED_PROMPT_INSTRUCTIONS,
    ]
    if update_cast:
        system_parts.append(
            "Cast & Visual Style permissions (`cast_updates`):\n"
            "- You HAVE full write access to the project's Cast registry (`timeline.bible`) via `cast_updates`.\n"
            "- Whenever the user asks to create, name, rename, update, or remove characters/places/props — OR whenever a "
            "new recurring character, creature, location, or key prop appears in this clip and is not yet in Cast — populate "
            "`cast_updates.upsert` with `{id (existing eN or \"\"), name, kind (\"character\"|\"place\"|\"prop\"), description, "
            "voice, pictures (ONLY valid enabled slot names like \"image17\" from Available reference picture slots, else []), looks: []}`.\n"
            "- Populate `cast_updates.remove` with entity ids or names only when removing obsolete Cast entities; otherwise `[]`.\n"
            "- Populate `cast_updates.style` to set/update the shared project visual style (`bible.style.look`) when requested or establishing style; otherwise `\"\"`.\n"
            "- List exact Cast entity names present in this clip in `cast` and the location name in `place` so the Studio binds `box.cast` and `box.schedule` cleanly."
        )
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
    if has_visual_boxes:
        system_parts.append(
            "Visual feedback boxes (`#1`, `#2`, ...) drawn on the attached clip media are director annotations ONLY. "
            "NEVER mention box numbers, 'Box #1', 'box 2', 'bounding box', 'red box', 'green box', or normalized "
            "`[x=..., y=...]` coordinates anywhere in `prompt_spec`, `shots`, `summary`, `subject_definitions`, or "
            "`prompt`. Always describe target regions in natural cinematography and scene-position terms."
        )
        system_parts.append(
            "Foreground-clone Cast unbinding: When visual feedback flags an unwanted close or midground duplicate of a "
            "character who is intended to appear only as a distant silhouette or background figure, omit that "
            "character's close-up `@imageN` reference from `subject_definitions[*].sources` (or omit them from "
            "`subject_definitions` and `cast`, describing only the small distant silhouette in `shots` without "
            "close-readable facial or wardrobe detail) so MiniMax H3 does not spawn a second foreground clone."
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
    direction_block = _format_story_direction_block(story)
    if direction_block:
        user_parts.append(direction_block)

    cast_block = _format_cast_block(working, box_index=idx, show_empty_hint=update_cast)
    if cast_block:
        user_parts.append(cast_block)
    user_parts.append(_format_available_pictures_block(working, backend_ctx))
    ref_block = _format_ref_descriptions(working)
    if ref_block:
        user_parts.append(ref_block)
    audio_block = _format_audio_clips_block(working)
    if audio_block:
        user_parts.append(audio_block)
    tt_block = _format_timed_text_block(working)
    if tt_block:
        user_parts.append(tt_block)

    if prev_indices:
        prev_lines = ["Live preceding clips (most recent last):"]
        for p_idx in prev_indices:
            p_box = boxes[p_idx]
            p_beat = str(p_box.get("beat") or "").strip()
            p_end = str(p_box.get("ending_summary") or "").strip()
            if not p_end:
                p_end, p_src = entity_continuity.synthesize_ending_state(p_box, timeline_dict=working)
                if p_src == "beat":
                    p_end = ""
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

    continuity_contract = entity_continuity.build_continuity_contract_block(working, box_index=idx)
    if continuity_contract:
        user_parts.append(continuity_contract)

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
    has_existing_entities = bool(_cast_entities(working))
    expects_full_ref = (
        "subject_definitions:" in current_prompt
        or has_existing_entities
        or bool(box.get("first") or box.get("last"))
        or bool(rules.mentions(current_prompt))
    )
    if expects_full_ref:
        clip_lines.append(
            "Full-Reference mode: this clip uses subjects/references — populate subject_definitions, summary "
            "(task_types + text), retention_analysis (one entry per defined subject/reference using exact `<Subject N>` targets), "
            "style, shots, overall_soundscape, and non_diegetic_music ('N/A' if none)."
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

    if has_visual_boxes:
        box_fps = int(chunk_media["fps"]) if isinstance(chunk_media, dict) and chunk_media.get("fps") else FPS
        prompt_boxes = (
            chunk_media["visual_boxes"]
            if isinstance(chunk_media, dict) and chunk_media.get("visual_boxes")
            else validated_boxes
        )
        box_block = visual_boxes_mod.format_visual_boxes_prompt_block(prompt_boxes, fps=box_fps)
        if box_block:
            user_parts.append(box_block)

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

    extra_imgs = []
    if immediate_prev_idx is not None:
        prev_frame = _previous_rendered_frame(str(boxes[immediate_prev_idx].get("id") or ""), backend_ctx)
        if prev_frame is not None:
            extra_imgs.append(prev_frame)
    images = _collect_prompt_images(working, backend_ctx, extra_images=extra_imgs)

    min_max_length = ADVANCED_CLIP_MIN_MAX_LENGTH if advanced else STRUCTURED_CLIP_MIN_MAX_LENGTH
    user = "\n\n".join(user_parts)
    media_route = {} if has_visual_boxes else None
    first_reply = await _call_backend(
        system,
        user,
        images,
        ctx=backend_ctx,
        response_format=response_format,
        min_max_length=min_max_length,
        seed_offset=0,
        chunk_media=chunk_media,
        chunk_media_mode=req_mode if has_visual_boxes else None,
        media_route_out=media_route,
    )
    has_keyframe_anchor = bool(box.get("first") or box.get("last"))
    parsed_clip = _parse_clip_reply(
        first_reply,
        duration_s=dur_s,
        advanced=advanced,
        beat=beat_text,
        has_keyframe_anchor=has_keyframe_anchor,
    )
    used_prose_fallback = False

    retry_reason = _needs_clip_retry(
        parsed_clip,
        advanced=advanced,
        check_leaked_boxes=has_visual_boxes,
    )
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
            chunk_media=chunk_media,
            chunk_media_mode=req_mode if has_visual_boxes else None,
            media_route_out=media_route,
        )
        second_clip = _parse_clip_reply(
            retry_reply,
            duration_s=dur_s,
            advanced=advanced,
            beat=beat_text,
            has_keyframe_anchor=has_keyframe_anchor,
        )

        def _clip_rank(clip: dict) -> tuple:
            clean = (not _clip_has_leaked_box_reference(clip)) if has_visual_boxes else True
            return (clean, clip["structured"], _advanced_field_count(clip))

        if second_clip is not None and (
            parsed_clip is None or _clip_rank(second_clip) >= _clip_rank(parsed_clip)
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
                "prompt_spec": None,
                "structured": False,
                "beat": "",
                "premise": "",
                "ending_summary": "",
                "cast": [],
                "place": "",
                "sound_note": "",
                "cast_updates": _normalize_cast_updates(None),
            }

    cast_changes = _empty_cast_changes()
    if update_cast:
        _, cast_changes = _apply_cast_mutations(
            working,
            parsed_clip.get("cast_updates"),
            backend_ctx=backend_ctx,
        )

    allowed, shared = _allowed_slots(working, box, backend_ctx)
    sound_note = _sanitize_mentions(parsed_clip["sound_note"], allowed, shared, notes=[]) if parsed_clip["sound_note"] else ""
    if has_visual_boxes and sound_note and visual_boxes_mod.has_leaked_box_reference(sound_note):
        sound_note = visual_boxes_mod.strip_leaked_box_references(sound_note)
    effective_beat = parsed_clip.get("beat") or beat_text
    if has_visual_boxes and effective_beat and visual_boxes_mod.has_leaked_box_reference(effective_beat):
        effective_beat = visual_boxes_mod.strip_leaked_box_references(effective_beat)
    final_spec = None
    stripped_box_leak = False

    if isinstance(parsed_clip.get("prompt_spec"), dict) and not used_prose_fallback:
        spec = _sanitize_prompt_spec_mentions(parsed_clip["prompt_spec"], allowed, shared, notes=notes)
        if not spec.get("overall_soundscape") and sound_note:
            spec["overall_soundscape"] = sound_note
        spec, final_prompt, cast_map, schedule = _apply_cast_bindings_to_spec(
            working,
            box,
            idx,
            spec,
            parsed_clip["cast"],
            parsed_clip["place"],
            allowed,
            shared,
            beat=effective_beat,
            has_keyframe_anchor=has_keyframe_anchor,
        )
        if has_visual_boxes:
            spec, stripped_box_leak = _strip_leaked_boxes_from_prompt_spec(spec)
        final_spec = prompt_spec.validate_prompt_spec(spec)
        final_prompt = prompt_spec.compile_prompt_spec(final_spec)
        if has_visual_boxes and visual_boxes_mod.has_leaked_box_reference(final_prompt):
            final_prompt = visual_boxes_mod.strip_leaked_box_references(final_prompt)
            stripped_box_leak = True
        box["prompt_spec"] = final_spec
    else:
        prompt_text = _sanitize_mentions(parsed_clip["prompt"], allowed, shared, notes=notes)
        if has_visual_boxes and visual_boxes_mod.has_leaked_box_reference(prompt_text):
            prompt_text = visual_boxes_mod.strip_leaked_box_references(prompt_text)
            stripped_box_leak = True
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
        final_prompt = _ensure_canonical_h3_structure(
            final_prompt,
            sound_note=sound_note,
            advanced=advanced,
            beat=effective_beat,
            has_keyframe_anchor=has_keyframe_anchor,
        )
        if has_visual_boxes and visual_boxes_mod.has_leaked_box_reference(final_prompt):
            final_prompt = visual_boxes_mod.strip_leaked_box_references(final_prompt)
            stripped_box_leak = True
        box.pop("prompt_spec", None)

    if stripped_box_leak:
        notes.append("Stripped residual Stage box reference(s) from the generated clip prompt.")

    _sync_structured_requires(working)

    ending_summary = parsed_clip["ending_summary"]
    if has_visual_boxes and ending_summary and visual_boxes_mod.has_leaked_box_reference(ending_summary):
        ending_summary = visual_boxes_mod.strip_leaked_box_references(ending_summary)
    box["prompt"] = final_prompt
    box["ending_summary"] = ending_summary
    box["story_outdated"] = False
    box["prompt_origin"] = "ai"
    if clean_instruction and parsed_clip.get("beat"):
        box["beat"] = effective_beat
    if update_premise and parsed_clip.get("premise"):
        story["premise"] = parsed_clip["premise"]
        working["story"] = story
    if cast_map:
        box["cast"] = cast_map
    elif "subject_definitions:" not in final_prompt:
        box.pop("cast", None)
    if schedule is not None:
        box["schedule"] = schedule
    _promote_box_memory_to_cast(
        working,
        box,
        has_preceding_clip=(immediate_prev_idx is not None),
    )

    result_payload = {
        "timeline": working,
        "box_id": box_id,
        "prompt": final_prompt,
        "beat": str(box.get("beat") or ""),
        "premise": str((working.get("story") or {}).get("premise") or ""),
        "ending_summary": ending_summary,
        "cast": parsed_clip["cast"],
        "place": parsed_clip["place"],
        "sound_note": sound_note,
        "cast_changes": cast_changes,
        "used_prose_fallback": used_prose_fallback,
        "skipped": False,
        "notes": notes,
    }
    if final_spec is not None:
        result_payload["prompt_spec"] = final_spec
    if has_visual_boxes:
        final_media_route = dict(media_route) if media_route else dict(pre_route or {})
        if chunk_media is None and pre_route is not None:
            final_media_route = dict(pre_route)
        result_payload["media_route"] = final_media_route
    return result_payload


async def ripple_downstream(
    timeline_dict: dict,
    from_box_id: str | None = None,
    *,
    rendered_ids=(),
    include_protected: bool = False,
    all_later: bool = False,
    advanced: bool | None = None,
    update_cast: bool = True,
    all_unexpanded: bool = False,
    backend_ctx=None,
) -> dict:
    """Rewrite eligible downstream `story_outdated` (or unexpanded) clips without cascade-blocking on single failures."""
    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    boxes = working.get("boxes")
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")

    clean_from = str(from_box_id or "").strip()
    if clean_from:
        if _box_index_by_id(working, clean_from) is None:
            raise ValueError(f"Clip {clean_from!r} was not found in the timeline.")
    elif not all_unexpanded:
        raise ValueError("from_box_id is required unless all_unexpanded is true.")

    story = _story_meta(working)
    eff_advanced = (story["prompt_detail"] == "advanced") if advanced is None else bool(advanced)
    rendered_set = {str(rid) for rid in (rendered_ids or ())}

    if all_unexpanded:
        if clean_from:
            start_idx = _box_index_by_id(working, clean_from)
            candidate_indices = ([start_idx] if start_idx is not None else []) + _downstream_indices(
                working, clean_from, all_later=True
            )
        else:
            candidate_indices = list(range(len(boxes)))
        target_indices = [
            idx for idx in candidate_indices
            if isinstance(boxes[idx], dict)
            and (not str(boxes[idx].get("prompt") or "").strip() or bool(boxes[idx].get("story_outdated")))
        ]
    else:
        downstream = _downstream_indices(working, clean_from, all_later=all_later)
        target_indices = [idx for idx in downstream if bool(boxes[idx].get("story_outdated"))]

    updated = []
    skipped = []
    failed = []
    notes = []
    cast_changes = _empty_cast_changes()
    job = _ctx_get(backend_ctx, "job")

    for step, idx in enumerate(target_indices, 1):
        box = working["boxes"][idx]
        bid = str(box.get("id") or f"box{idx + 1}")
        is_manual = box.get("prompt_origin") == "manual" and bool(str(box.get("prompt") or "").strip())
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
            job.report(
                f"Updating downstream clip {idx + 1} ({step} of {len(target_indices)})...",
                stage="ripple",
                current=step,
                total=len(target_indices),
            )

        if job is not None and story_vram.is_turn_interrupted(getattr(job, "turn", None)):
            if updated:
                job.result = {
                    "timeline": working,
                    "updated": updated,
                    "expanded_box_ids": list(updated),
                    "skipped": skipped,
                    "failed": failed,
                    "notes": notes,
                    "cast_changes": cast_changes,
                }
            raise story_vram.TurnInterruptedError()

        try:
            res = await expand_clip(
                working,
                bid,
                backend_ctx=backend_ctx,
                force=True,
                update_cast=update_cast,
                advanced=eff_advanced,
            )
            working = res["timeline"]
            updated.append(bid)
            _merge_cast_changes(cast_changes, res.get("cast_changes"))
            notes.extend(res.get("notes") or [])
        except story_vram.TurnInterruptedError:
            if job is not None and updated:
                job.result = {
                    "timeline": working,
                    "updated": updated,
                    "expanded_box_ids": list(updated),
                    "skipped": skipped,
                    "failed": failed,
                    "notes": notes,
                    "cast_changes": cast_changes,
                }
            raise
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
        "expanded_box_ids": list(updated),
        "skipped": skipped,
        "failed": failed,
        "notes": notes,
        "cast_changes": cast_changes,
    }


async def write_story(
    timeline_dict: dict,
    *,
    scope: str = "full",
    total_seconds: float | None = None,
    pacing: str | None = None,
    clip_count: int | None = None,
    replace_existing: bool | None = None,
    advanced: bool | None = None,
    update_cast: bool = True,
    context_frames: int = 39,
    rendered_ids=(),
    backend_ctx=None,
) -> dict:
    """One-click full story authoring: plan timed clips + Cast, then expand every target clip sequentially."""
    clean_scope = str(scope or "full").strip().lower()
    if clean_scope not in VALID_WRITE_SCOPES:
        raise ValueError(f"scope must be one of {', '.join(VALID_WRITE_SCOPES)}.")

    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    story = _story_meta(working)
    eff_advanced = (story["prompt_detail"] == "advanced") if advanced is None else bool(advanced)
    rendered_set = {str(rid) for rid in (rendered_ids or ())}
    if not rendered_set:
        rendered_set = _rendered_box_ids_from_sequence(_ctx_get(backend_ctx, "sequence"))

    notes: list[str] = []
    suggestions: list[dict] = []
    cast_changes = _empty_cast_changes()
    expanded_box_ids: list[str] = []
    failed: list[dict] = []
    job = _ctx_get(backend_ctx, "job")

    if clean_scope == "full":
        if job is not None:
            job.report("Planning outline & cast...", stage="outline", current=0, total=1)
        out_res = await outline(
            working,
            total_seconds=total_seconds,
            pacing=pacing,
            clip_count=clip_count,
            replace_existing=replace_existing,
            update_cast=update_cast,
            context_frames=context_frames,
            rendered_ids=rendered_set,
            backend_ctx=backend_ctx,
        )
        working = out_res["timeline"]
        notes.extend(out_res.get("notes") or [])
        suggestions.extend(out_res.get("suggestions") or [])
        _merge_cast_changes(cast_changes, out_res.get("cast_changes"))

    boxes = working.get("boxes") or []
    target_indices: list[int] = []
    for idx, box in enumerate(boxes):
        if not isinstance(box, dict):
            continue
        bid = str(box.get("id") or "")
        is_rendered = bool(bid and bid in rendered_set)
        has_prompt = bool(str(box.get("prompt") or "").strip())
        is_manual = has_prompt and box.get("prompt_origin") == "manual"
        if clean_scope == "empty_prompts":
            if not has_prompt:
                target_indices.append(idx)
        elif clean_scope == "unrendered":
            if not is_rendered:
                target_indices.append(idx)
        else:  # "full"
            if not is_rendered and (not has_prompt or not is_manual):
                target_indices.append(idx)

    total_targets = len(target_indices)
    for step, idx in enumerate(target_indices, 1):
        box = working["boxes"][idx]
        bid = str(box.get("id") or f"box{idx + 1}")
        if job is not None:
            job.report(
                f"Writing clip {step} of {total_targets}...",
                stage="expand",
                current=step,
                total=total_targets,
            )
        if job is not None and story_vram.is_turn_interrupted(getattr(job, "turn", None)):
            if expanded_box_ids or clean_scope == "full":
                job.result = {
                    "timeline": working,
                    "title": str((working.get("story") or {}).get("title") or ""),
                    "notes": notes,
                    "suggestions": suggestions,
                    "cast_changes": cast_changes,
                    "expanded_box_ids": expanded_box_ids,
                    "failed": failed,
                }
            raise story_vram.TurnInterruptedError()
        try:
            res = await expand_clip(
                working,
                bid,
                backend_ctx=backend_ctx,
                force=True,
                update_cast=update_cast,
                advanced=eff_advanced,
            )
            working = res["timeline"]
            expanded_box_ids.append(bid)
            _merge_cast_changes(cast_changes, res.get("cast_changes"))
            notes.extend(res.get("notes") or [])
        except story_vram.TurnInterruptedError:
            if job is not None and (expanded_box_ids or clean_scope == "full"):
                job.result = {
                    "timeline": working,
                    "title": str((working.get("story") or {}).get("title") or ""),
                    "notes": notes,
                    "suggestions": suggestions,
                    "cast_changes": cast_changes,
                    "expanded_box_ids": expanded_box_ids,
                    "failed": failed,
                }
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            failed.append({"box_id": bid, "error": str(exc)})
            notes.append(f"Clip {idx + 1} ({bid}): failed to write ({exc}); continued with remaining clips.")

    return {
        "timeline": working,
        "title": str((working.get("story") or {}).get("title") or ""),
        "notes": notes,
        "suggestions": suggestions,
        "cast_changes": cast_changes,
        "expanded_box_ids": expanded_box_ids,
        "failed": failed,
    }


def _parse_cast_reply(reply: str) -> dict | None:
    data = _extract_json(reply)
    if not isinstance(data, dict):
        return None
    if not any(k in data for k in ("cast_updates", "new_cast", "upsert", "entities", "clip_bindings")):
        return None
    raw_updates = data.get("cast_updates")
    if raw_updates is None and any(k in data for k in ("upsert", "remove", "style", "entities")):
        raw_updates = {
            "upsert": data.get("upsert") or data.get("entities") or [],
            "remove": data.get("remove") or [],
            "style": data.get("style") or "",
        }
    cast_updates = _normalize_cast_updates(
        raw_updates,
        legacy_new_cast=data.get("new_cast"),
        top_style=str(data.get("style") or ""),
    )
    raw_bindings = data.get("clip_bindings") if isinstance(data.get("clip_bindings"), list) else []
    bindings = []
    for item in raw_bindings:
        if not isinstance(item, dict):
            continue
        bid = str(item.get("box_id") or item.get("id") or "").strip()
        if not bid:
            continue
        cast_list = [str(c).strip() for c in (item.get("cast") or []) if str(c).strip()]
        place = str(item.get("place") or "").strip()
        subject_links = []
        for lk in item.get("subject_links") or []:
            if isinstance(lk, dict):
                lbl = str(lk.get("label") or "").strip()
                ent = str(lk.get("entity") or "").strip()
                if lbl and ent:
                    subject_links.append({"label": lbl, "entity": ent})
        bindings.append({
            "box_id": bid,
            "cast": cast_list,
            "place": place,
            "subject_links": subject_links,
        })
    raw_notes = data.get("notes") if isinstance(data.get("notes"), list) else []
    notes = [str(n).strip() for n in raw_notes if isinstance(n, str) and str(n).strip()]
    return {
        "cast_updates": cast_updates,
        "clip_bindings": bindings,
        "notes": notes,
    }


async def generate_cast(
    timeline_dict: dict,
    *,
    instruction: str = "",
    mode: str = "sync",
    bind_clips: bool = True,
    backend_ctx=None,
) -> dict:
    """Create/update Cast entities (`timeline.bible`) & visual style with AI, and bind clips cleanly."""
    clean_mode = str(mode or "sync").strip().lower()
    if clean_mode not in VALID_CAST_MODES:
        raise ValueError(f"mode must be one of {', '.join(VALID_CAST_MODES)}.")

    working = copy.deepcopy(timeline_dict if isinstance(timeline_dict, dict) else {"version": 1, "prompt": "", "boxes": []})
    working.setdefault("version", 1)
    working.setdefault("prompt", "")
    boxes = working.setdefault("boxes", [])
    if not isinstance(boxes, list):
        raise ValueError("timeline.boxes must be a list.")

    story = _story_meta(working)
    clean_instruction = str(instruction or "").strip()
    notes: list[str] = []
    job = _ctx_get(backend_ctx, "job")
    if job is not None:
        job.report("Generating & syncing Cast with AI...", stage="cast", current=0, total=1)

    mode_rules = {
        "sync": (
            "Mode: SYNC. Reconcile the Cast registry and visual style with the Story Brief, existing clips, "
            "existing Cast entries, and any user instruction. Create missing characters, places, and key props, "
            "update descriptions/voices/looks where improved, and remove entries only if explicitly requested."
        ),
        "generate": (
            "Mode: GENERATE. Create or expand a cohesive Cast (characters, places, key props) and shared visual style "
            "primarily from the Story Brief (premise, rules, format, idea images) and user instruction."
        ),
        "extract": (
            "Mode: EXTRACT. Extract characters, places, and key props directly from the existing clips' prompts, "
            "`subject_definitions:`, and beats (plus any user instruction) without inventing unrelated cast."
        ),
    }

    template_block = story_templates.load_prompt_block(story["template"])
    system_parts = [
        "You are MiniMax H3 Continuity Studio's AI Cast Director. You create, update, and organize the project's "
        "Cast registry (`timeline.bible.entities` + `bible.style.look`) and map Cast entities to timeline clips.",
        mode_rules[clean_mode],
        "Return a single valid JSON object with keys: `cast_updates` (`{upsert, remove, style}`), `clip_bindings`, and `notes`.",
        "Cast entity rules:\n"
        "- Each `cast_updates.upsert` item has: `id` (existing `eN` id when updating, or `\"\"` when creating), "
        "`name` (clear memorable name — replace generic placeholders like 'Character 1' when appropriate), "
        "`kind` (`\"character\"`, `\"place\"`, or `\"prop\"`), `description` (concrete time-invariant visual traits, "
        "silhouette, materials, wardrobe, or architecture; no clip-specific action), `voice` (vocal quality for speaking "
        "characters, else `\"\"`), `pictures` (ONLY exact enabled slot names like `\"image17\"` from Available reference "
        "picture slots — NEVER invent `@image1`/`@image2`; use `[]` when no matching image slot exists), and `looks` "
        "(`[]` unless a mid-story look change starts at a known clip id).\n"
        "- Set `cast_updates.style` to a clean full-frame shared visual style sentence (no unsolicited vignette, film grain, or letterboxing) if appropriate, else `\"\"`.\n"
        "- For each clip in `clip_bindings`, provide `{box_id, cast: [entity names], place: location_name_or_empty, "
        "subject_links: [{label: \"<Subject 1>\", entity: \"Entity Name\"}]}` linking every `<Subject N>` in that clip's `subject_definitions:` to its Cast entity name.",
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
    direction_block = _format_story_direction_block(story)
    if direction_block:
        user_parts.append(direction_block)
    cast_block = _format_cast_block(working, show_empty_hint=True)
    if cast_block:
        user_parts.append(cast_block)
    user_parts.append(_format_available_pictures_block(working, backend_ctx))
    ref_block = _format_ref_descriptions(working)
    if ref_block:
        user_parts.append(ref_block)

    if boxes:
        clip_lines = ["Timeline clips:"]
        for i, box in enumerate(boxes, 1):
            if not isinstance(box, dict):
                continue
            bid = str(box.get("id") or f"box{i}")
            beat = str(box.get("beat") or "").strip()
            prompt_str = str(box.get("prompt") or "").strip()
            subs = story_bible.subject_lines(prompt_str)
            parts = [f"- Clip {i} (box_id={bid})"]
            if beat:
                parts.append(f"beat: {beat}")
            if subs:
                sub_summary = "; ".join(f"{lbl}: {desc[:180]}" for lbl, (_, _, desc) in subs.items())
                parts.append(f"subject_definitions: {sub_summary}")
            elif prompt_str:
                parts.append(f"prompt: {prompt_str[:400]}")
            clip_lines.append(" | ".join(parts))
        user_parts.append("\n".join(clip_lines))

    if clean_instruction:
        user_parts.append(f"User Cast direction: {clean_instruction}")
    else:
        user_parts.append("Create or update all needed Cast entities (characters, places, props), visual style, and clip bindings.")

    user = "\n\n".join(user_parts)
    images = _collect_prompt_images(working, backend_ctx)

    first_reply = await _call_backend(
        system,
        user,
        images,
        ctx=backend_ctx,
        response_format=CAST_RESPONSE_FORMAT,
        min_max_length=OUTLINE_MIN_MAX_LENGTH,
        seed_offset=0,
    )
    parsed_cast = _parse_cast_reply(first_reply)
    if parsed_cast is None:
        retry_example = (
            '{"cast_updates": {"upsert": [{"id": "", "name": "...", "kind": "character", "description": "...", '
            '"voice": "", "pictures": [], "looks": []}], "remove": [], "style": ""}, '
            '"clip_bindings": [{"box_id": "...", "cast": ["..."], "place": "", "subject_links": []}], "notes": []}'
        )
        retry_reply = await _call_backend(
            system,
            user + f"\n\nPlease reply with ONLY a valid JSON object matching: {retry_example}.",
            images,
            ctx=backend_ctx,
            response_format=CAST_RESPONSE_FORMAT,
            min_max_length=OUTLINE_MIN_MAX_LENGTH,
            seed_offset=1,
        )
        parsed_cast = _parse_cast_reply(retry_reply)
        if parsed_cast is None:
            raise ValueError("The model returned an unusable Cast reply. Try again.")

    _, cast_changes = _apply_cast_mutations(working, parsed_cast["cast_updates"], backend_ctx=backend_ctx)
    notes.extend(parsed_cast.get("notes") or [])

    bound_box_ids: list[str] = []
    if bind_clips and boxes:
        entities = _cast_entities(working)
        by_id = {e["id"]: e for e in entities}
        by_name = {str(e.get("name") or "").strip().casefold(): e for e in entities if e.get("name")}
        bindings_by_id = {b["box_id"]: b for b in (parsed_cast.get("clip_bindings") or [])}

        for idx, box in enumerate(boxes):
            if not isinstance(box, dict):
                continue
            bid = str(box.get("id") or f"box{idx + 1}")
            before_box = copy.deepcopy(box)

            has_spec = isinstance(box.get("prompt_spec"), dict)
            prompt_str = str(box.get("prompt") or "")
            if has_spec:
                allowed, shared = _allowed_slots(working, box, backend_ctx)
                clean_spec = _sanitize_prompt_spec_mentions(box["prompt_spec"], allowed, shared, notes=notes)
                clean_spec = _ensure_spec_full_ref_sections(
                    clean_spec,
                    beat=str(box.get("beat") or ""),
                    has_keyframe_anchor=bool(box.get("first") or box.get("last")),
                )
                box["prompt_spec"] = prompt_spec.validate_prompt_spec(clean_spec)
                prompt_str = prompt_spec.compile_prompt_spec(box["prompt_spec"])
                box["prompt"] = prompt_str
            elif prompt_str:
                allowed, shared = _allowed_slots(working, box, backend_ctx)
                sanitized = _sanitize_mentions(prompt_str, allowed, shared, notes=notes)
                if "subject_definitions:" in sanitized:
                    sanitized = _ensure_canonical_h3_structure(
                        sanitized,
                        beat=str(box.get("beat") or ""),
                        has_keyframe_anchor=bool(box.get("first") or box.get("last")),
                    )
                box["prompt"] = sanitized
                prompt_str = sanitized

            if not entities:
                if has_spec:
                    _sync_structured_requires(working)
                if box != before_box and bid not in bound_box_ids:
                    bound_box_ids.append(bid)
                continue

            binding = bindings_by_id.get(bid)
            explicit_cast = list(binding["cast"]) if binding else []
            explicit_place = binding["place"] if binding else ""
            explicit_links = binding["subject_links"] if binding else []

            # Resolve explicit subject_links first if the clip has subject_definitions:
            found_lines = story_bible.subject_lines(prompt_str)
            resolved_explicit_links: dict[str, str] = {}
            for lk in explicit_links:
                lbl = _normalize_retention_target(lk["label"])
                if lbl not in found_lines:
                    continue
                target_key = lk["entity"]
                ent = by_id.get(target_key) or by_name.get(target_key.casefold())
                if ent is not None:
                    resolved_explicit_links[lbl] = ent["id"]

            allowed, shared = _allowed_slots(working, box, backend_ctx)

            # Infer entity mentions in prompt/beat if LLM didn't return an explicit clip_binding entry
            if not explicit_cast and not explicit_place and not found_lines:
                haystack = f"{box.get('beat') or ''}\n{prompt_str}"
                for ent in entities:
                    ename = str(ent.get("name") or "").strip()
                    if ename and re.search(rf"(?<!\w){re.escape(ename)}(?!\w)", haystack, re.IGNORECASE):
                        if ent.get("kind") == "place" and not explicit_place:
                            explicit_place = ename
                        else:
                            explicit_cast.append(ename)

            if found_lines or explicit_cast or explicit_place:
                if has_spec:
                    updated_spec, final_prompt, resolved_cast, resolved_sched = _apply_cast_bindings_to_spec(
                        working,
                        box,
                        idx,
                        box["prompt_spec"],
                        explicit_cast,
                        explicit_place,
                        allowed,
                        shared,
                        explicit_links=resolved_explicit_links,
                        beat=str(box.get("beat") or ""),
                        has_keyframe_anchor=bool(box.get("first") or box.get("last")),
                    )
                    box["prompt_spec"] = prompt_spec.validate_prompt_spec(updated_spec)
                    box["prompt"] = prompt_spec.compile_prompt_spec(box["prompt_spec"])
                    _sync_structured_requires(working)
                else:
                    final_prompt, resolved_cast, resolved_sched = _apply_cast_bindings(
                        working,
                        box,
                        idx,
                        prompt_str,
                        explicit_cast,
                        explicit_place,
                        allowed,
                        shared,
                        explicit_links=resolved_explicit_links,
                    )
                    if found_lines:
                        box["prompt"] = final_prompt
                if resolved_cast:
                    box["cast"] = resolved_cast
                if resolved_sched is not None:
                    box["schedule"] = resolved_sched
                _promote_box_memory_to_cast(working, box)

            if box != before_box and bid not in bound_box_ids:
                bound_box_ids.append(bid)

    if job is not None:
        job.report("Cast updated.", stage="cast", current=1, total=1)

    return {
        "timeline": working,
        "notes": notes,
        "cast_changes": cast_changes,
        "bound_box_ids": bound_box_ids,
    }


async def convert_prompt_with_ai(
    raw_text: str,
    *,
    advanced: bool | None = None,
    tags=(),
    carry_ms: int = 0,
    allowed_context: str = "",
    shared_prompt: str = "",
    backend_ctx=None,
) -> dict:
    """Decompose raw/pure-prose MiniMax H3 prompt text into validated `prompt_spec` v1 using the configured text LLM."""
    raw = str(raw_text or "").strip()
    if not raw:
        raise ValueError("prompt text is required for AI conversion.")

    baseline = prompt_spec.raw_to_prompt_spec(raw, advanced=advanced, tags=tags, carry_ms=carry_ms)
    eff_advanced = True if advanced is None else bool(advanced)
    schema = prompt_spec.prompt_spec_json_schema(advanced=eff_advanced, strict_llm=True)
    response_format = {
        "type": "json_schema",
        "json_schema": {
            "name": "h3_prompt_spec_convert",
            "strict": True,
            "schema": schema,
        },
    }

    preserved_slots = sorted({f"@{slot}" for _, slot in rules.mentions(raw)})
    preserved_subjects = sorted(set(re.findall(r"<Subject [1-9]\d*>", raw)))
    preserved_dialogues = re.findall(r"<d>[\s\S]*?</d>", raw)

    system_parts = [
        "You convert an existing MiniMax H3 clip prompt into a structured `prompt_spec` v1 JSON object.",
        "Return ONLY a single valid JSON object conforming strictly to the provided JSON schema.",
        "Decomposition rules:\n"
        "- Follow Shot = composition + subject_state + action_chain (initial_state -> trigger -> primary_action + additional_actions -> displacement -> contact_or_reaction -> final_state) + camera_chain (position -> movement + direction [+ secondary_movement + secondary_direction] -> speed -> amplitude -> subject_followed -> focus + depth_of_field) + environment_feedback + lighting + continuity + dialogue + scene_sound.\n"
        "- Strip ALL `Key: Value` cue prefixes from every string value; write clean natural clauses.\n"
        "- Strict camera isolation: strip ALL camera framing, shot size, angle, lens, camera movement, focus pull, bokeh, and depth-of-field phrasing out of `summary`, `style`, `subject_definitions`, `retention_analysis`, `shots[].style`, `subject_state`, `action_chain`, `lighting`, `environment_feedback`, `continuity`, `scene_sound`, and `overall_soundscape`, and relocate it cleanly into `shots[].composition` and `shots[].camera_chain` (so future visual-picker or MCP camera edits never contradict the rest of the prompt).\n"
        "- Preserve ALL existing `@imageN`, `@videoN`, `@audioN`, `<Subject N>`, and spoken dialogue lines verbatim (place dialogue lines inside `shots[].dialogue[]` with exact speakers, identity, language, delivery, and text).\n"
        "- Do NOT invent new subjects, events, or `@slot` mentions not present in the source prompt.\n"
        "- Leave inapplicable fields as `\"\"` or `[]`. Use lowercase `speed` (`\"\"`|`\"slow\"`|`\"normal\"`|`\"fast\"`) and `amplitude` (`\"\"`|`\"small\"`|`\"normal\"`|`\"large\"`).",
    ]
    if carry_ms > 0:
        system_parts.append(
            f"Clip-local timing: this clip has carry_ms={int(carry_ms)}ms; store Shot 2+ `start_ms` as clip-local milliseconds "
            f"(subtracting {int(carry_ms)}ms from any continuation `At MM:SS.mmm` clock; Shot 1 `start_ms` is always 0)."
        )
    system = "\n\n".join(system_parts)

    user_parts = [f"Source prompt to decompose into `prompt_spec` v1:\n{raw}"]
    preserve_lines = []
    if preserved_slots:
        preserve_lines.append("Reference slots to preserve verbatim: " + ", ".join(preserved_slots))
    if preserved_subjects:
        preserve_lines.append("Subject tags to preserve verbatim: " + ", ".join(preserved_subjects))
    if preserved_dialogues:
        preserve_lines.append("Dialogue tags to preserve verbatim in shots[].dialogue[]: " + " | ".join(preserved_dialogues))
    if tags:
        preserve_lines.append("Tag map: " + json.dumps(list(tags), ensure_ascii=False))
    if preserve_lines:
        user_parts.append("\n".join(preserve_lines))
    user = "\n\n".join(user_parts)

    min_max_length = ADVANCED_CLIP_MIN_MAX_LENGTH if eff_advanced else STRUCTURED_CLIP_MIN_MAX_LENGTH
    reply = await _call_backend(
        system,
        user,
        images=(),
        ctx=backend_ctx,
        response_format=response_format,
        min_max_length=min_max_length,
        seed_offset=0,
    )
    data = _extract_json(reply)
    if not isinstance(data, dict) or not isinstance(data.get("shots"), list) or not data["shots"]:
        retry_reply = await _call_backend(
            system,
            user + "\n\nYour previous reply was not valid `prompt_spec` v1 JSON with a non-empty `shots` list. Return ONLY the valid JSON object.",
            images=(),
            ctx=backend_ctx,
            response_format=response_format,
            min_max_length=min_max_length,
            seed_offset=1,
        )
        data = _extract_json(retry_reply)
        if not isinstance(data, dict) or not isinstance(data.get("shots"), list) or not data["shots"]:
            raise ValueError("The model returned an unusable prompt conversion reply. Try again.")

    adapted = _adapt_story_reply_to_v1(data)
    spec = prompt_spec.from_story_reply(adapted, advanced=eff_advanced)
    if not spec["alignment"] and baseline["prompt_spec"]["alignment"]:
        spec["alignment"] = list(baseline["prompt_spec"]["alignment"])
    if not spec["subject_definitions"] and baseline["prompt_spec"]["subject_definitions"]:
        spec["subject_definitions"] = copy.deepcopy(baseline["prompt_spec"]["subject_definitions"])
    spec = prompt_spec.validate_prompt_spec(spec)
    compiled = prompt_spec.compile_prompt_spec(spec)
    warnings = prompt_spec.lint_prompt_spec(
        spec,
        allowed_context=allowed_context,
        shared_prompt=shared_prompt,
    )
    notes: list[str] = []
    for tok in preserved_slots + preserved_subjects:
        if tok not in compiled:
            notes.append(f"AI decomposition omitted source token {tok}; review before saving.")
    return {
        "ok": True,
        "mode": "ai",
        "prompt_spec": spec,
        "compiled_prompt": compiled,
        "warnings": warnings,
        "notes": notes,
        "dropped_narratives": [],
        "unparsed_prose_shots": [],
    }


def _resolve_sequence_folder_path(ctx) -> tuple[str | None, str | None, str | None]:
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
    raw_root = nodes.sequences_root()
    lock_folder = store.sequence_dir(raw_root, seq_name)
    seq_root = os.path.realpath(raw_root)
    folder = os.path.realpath(store.sequence_dir(seq_root, seq_name))
    if not folder_paths.is_within_directory(seq_root, folder):
        raise ValueError("H3 Sequence: sequence folder escapes sequences root.")
    return seq_name, lock_folder, folder


def _resolve_sequence_folder(ctx) -> tuple[str | None, str | None, dict | None]:
    seq_name, _, folder = _resolve_sequence_folder_path(ctx)
    if not seq_name or not folder:
        return None, None, None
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


def _resolve_clip_active_display_media(
    seq_name: str | None,
    seq_folder: str | None,
    parsed,
    working: dict,
    manifest: dict | None,
    idx: int,
) -> tuple[dict | None, int, int, int]:
    """Resolve active displayed media `(chunk_media, trim_in, trim_end, frame_offset)` for clip `idx`.

    Prefers the active stacked composite video (`stack@<box_id>.mp4`) when `stacks` has a current
    or buildable composite for `box_id`, and falls back to `_resolve_clip_base_entry`.
    Returns `(None, trim_in, trim_end, 0)` when the clip has no rendered video on disk.
    """
    base_resolved = _resolve_clip_base_entry(seq_folder, parsed, working, manifest, idx)
    base_entry = base_resolved[1] if base_resolved is not None else None
    trim_in, trim_end, _base_frames, freeze = _box_trim_bounds(parsed, working, idx, base_entry)
    if not seq_name or not seq_folder or base_resolved is None:
        return None, trim_in, trim_end, 0

    base_dir, main_entry = base_resolved
    stack_entry = None
    if parsed is not None and 0 <= idx < len(parsed.boxes):
        active = stacks._active_patches(seq_folder, parsed, manifest, idx, main_entry)
        has_visual_patches = any(
            p.get("kind") in ("ai_chunk", "keyframe_chunk", "take") and pe is not None
            for p, _, pe in active
        )
        clip_id = parsed.boxes[idx].id
        has_layers = clip_id in parsed.layers and bool(stacks._takes(seq_folder, parsed, manifest, clip_id)[0])
        if freeze is None or has_visual_patches or has_layers:
            stack_entry = stacks._compose_clip(
                seq_folder, parsed, manifest, idx, main_entry, base_dir, 16, True, make=False
            )
            if stack_entry is None and (has_visual_patches or has_layers):
                try:
                    built = stacks.ensure_clip_stack(seq_folder, parsed, manifest, idx, crf=16, partial=True)
                except av.error.FFmpegError:
                    built = None
                if isinstance(built, dict) and built.get("stack") == clip_id:
                    stack_entry = built

    if stack_entry is not None:
        vis = max(1, int(stack_entry.get("played") or stack_entry.get("frames") or max(1, trim_end - trim_in)))
        head_h = stacks.head_handle_frames(stack_entry)
        cm = _build_chunk_media_spec(seq_name, seq_folder, (seq_folder, stack_entry), head_h, head_h + vis)
        if cm is not None:
            return cm, trim_in, trim_end, trim_in

    if isinstance(freeze, dict) and freeze.get("source_frame") is not None:
        sf = max(0, int(freeze["source_frame"]))
        cm = _build_chunk_media_spec(seq_name, seq_folder, base_resolved, sf, sf + 1)
        return cm, trim_in, trim_end, 0

    video = main_entry.get("video") if isinstance(main_entry.get("video"), dict) else {}
    v_frames = video.get("frames")
    v_fps = float(video.get("fps") or FPS)
    max_24 = (
        max(1, round(int(v_frames) * FPS / v_fps))
        if type(v_frames) is int and v_frames > 0
        else trim_end
    )
    range_start = max(0, min(trim_in, max_24 - 1))
    range_end = max(range_start + 1, min(trim_end, max_24))
    cm = _build_chunk_media_spec(seq_name, seq_folder, base_resolved, range_start, range_end)
    return cm, range_start, range_end, 0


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
    bridge_mode: str = "insert",
    anchor_inset: int | None = None,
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
                head_h = stacks.head_handle_frames(stack_entry)
                range_start, range_end = head_h, head_h + max(1, vis)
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
    if bridge_mode == "edit" and anchor_inset is not None:
        inset = max(1, int(anchor_inset))
        if side == "before":
            anchor = max(range_start, range_end - inset - 1)
            cands = [max(range_start, anchor - offset) for offset in range(max(0, count - 1), -1, -1)]
        else:
            anchor = min(range_end - 1, range_start + inset)
            cands = [min(range_end - 1, anchor + offset) for offset in range(max(1, count))]
        local_indices = sorted(set(cands))
    elif bridge_mode == "flf2va":
        if side == "before":
            anchor = range_end - 1
            win_start = max(range_start, range_end - edge_window)
            local_indices = story_backend._keyframe_indices(win_start, range_end, count)
            if anchor not in local_indices:
                local_indices = sorted(set([*local_indices[: max(0, count - 1)], anchor]))
        else:
            anchor = range_start
            win_end = min(range_end, range_start + edge_window)
            local_indices = story_backend._keyframe_indices(range_start, win_end, count)
            if anchor not in local_indices:
                local_indices = sorted(set([anchor, *local_indices[1:count]]))
    elif side == "before":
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
    visual_boxes=None,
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

    if is_audio_patch:
        if visual_boxes is not None and visual_boxes != []:
            raise ValueError("visual_boxes are not supported on audio_patch.")
        validated_boxes: list[dict] = []
    else:
        raw_boxes = patch.get("visual_boxes") if (visual_boxes is None and patch is not None) else visual_boxes
        validated_boxes = (
            visual_boxes_mod.validate_visual_boxes(
                raw_boxes,
                min_frame=eff_in,
                max_frame=eff_out,
                label="visual_boxes",
            )
            if raw_boxes is not None
            else []
        )

    has_visual_boxes = bool(validated_boxes)
    has_box_notes = any(bool(b.get("note")) for b in validated_boxes)
    clean_instruction = str(instruction or "").strip()
    if not clean_instruction and not eff_history and not has_box_notes:
        raise ValueError("instruction is required.")
    if not clean_instruction and not eff_history and has_box_notes:
        clean_instruction = "Apply the visual feedback indicated in the drawn boxes."

    parsed = _parse_timeline_safe(working)

    def _resolve_media_sync():
        _, lock_folder, _ = _resolve_sequence_folder_path(backend_ctx)
        with nodes.sequence_read_lock(lock_folder or ""):
            seq_name, seq_folder, manifest = _resolve_sequence_folder(backend_ctx)
            base_res = _resolve_clip_base_entry(seq_folder, parsed, working, manifest, idx)
            base_ent = base_res[1] if base_res is not None else None
            cm = _build_chunk_media_spec(seq_name, seq_folder, base_res, eff_in, eff_out)
            if cm is not None and validated_boxes:
                cm["visual_boxes"] = copy.deepcopy(validated_boxes)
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
        if has_visual_boxes:
            system_parts.append(
                "Visual feedback boxes (`#1`, `#2`, ...) drawn on the attached chunk media are director annotations "
                "ONLY. NEVER mention box numbers, 'Box #1', 'box 2', 'bounding box', 'red box', 'green box', or "
                "normalized `[x=..., y=...]` coordinates in `prompt`. Always describe target regions in natural "
                "scene-position terms. When removing an unwanted object inside a red Change box, you may recommend in "
                "`note` (and set `loosen_ref: true`) locking pixels outside Change boxes and dropping `@chunk` so "
                "`<Video 1>` does not re-draw the removed object."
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

    if has_visual_boxes:
        box_fps = int(chunk_media["fps"]) if isinstance(chunk_media, dict) and chunk_media.get("fps") else FPS
        prompt_boxes = (
            chunk_media["visual_boxes"]
            if isinstance(chunk_media, dict) and chunk_media.get("visual_boxes")
            else validated_boxes
        )
        box_block = visual_boxes_mod.format_visual_boxes_prompt_block(prompt_boxes, fps=box_fps)
        if box_block:
            user_parts.append(box_block)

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
    leaked_first = bool(
        has_visual_boxes
        and parsed_edit is not None
        and visual_boxes_mod.has_leaked_box_reference(parsed_edit["prompt"])
    )

    if parsed_edit is None or leaked_first:
        if leaked_first:
            retry_user = (
                user
                + "\n\nYour previous reply leaked Stage annotation box labels or coordinates (such as 'Box #1', "
                "'bounding box', or '[x=...]'). MiniMax H3 NEVER sees the drawn boxes. Rewrite the JSON replacing "
                f"every box reference with natural scene-position descriptions: {json_example}."
            )
        else:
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
        second_edit = _parse_chunk_edit_reply(
            retry_reply,
            default_exit_mode=default_exit_mode,
            default_audio_mode=default_audio_mode,
            default_loosen_ref=default_loosen_ref,
        )
        if second_edit is not None:
            parsed_edit = second_edit
        elif parsed_edit is None:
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

    if has_visual_boxes and visual_boxes_mod.has_leaked_box_reference(parsed_edit["prompt"]):
        parsed_edit["prompt"] = visual_boxes_mod.strip_leaked_box_references(parsed_edit["prompt"])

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
    if has_visual_boxes and visual_boxes_mod.has_leaked_box_reference(final_prompt):
        final_prompt = visual_boxes_mod.strip_leaked_box_references(final_prompt)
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
    bridge_mode: str | None = None,
    left_frames: int | None = None,
    right_frames: int | None = None,
    camera: dict | None = None,
    seam_mode: str | None = None,
    audio_mode: str | None = None,
    backend_ctx=None,
) -> dict:
    """Draft a transition bridge prompt (`insert`, `flf2va`, or zero-time `edit`) from boundary keyframes via PyAV."""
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

    existing_bridge = next(
        (br for br in (working.get("bridges") or [])
         if isinstance(br, dict) and str(br.get("before") or "") == clean_after_id),
        None,
    )
    eff_mode = bridge_mode if bridge_mode is not None else (
        str(existing_bridge.get("mode") or "insert") if existing_bridge else "insert"
    )
    if eff_mode not in ("insert", "flf2va", "edit"):
        raise ValueError(f"bridge_mode must be 'insert', 'flf2va', or 'edit', got {eff_mode!r}.")

    eff_left = left_frames if left_frames is not None else (
        existing_bridge.get("left") if (existing_bridge and type(existing_bridge.get("left")) is int) else None
    )
    eff_right = right_frames if right_frames is not None else (
        existing_bridge.get("right") if (existing_bridge and type(existing_bridge.get("right")) is int) else None
    )
    if eff_mode == "edit":
        if eff_left is None or eff_right is None:
            eff_left = eff_left if eff_left is not None else 18
            eff_right = eff_right if eff_right is not None else 19
        if isinstance(eff_left, bool) or not isinstance(eff_left, int) or eff_left < 1:
            raise ValueError("left_frames must be a positive integer.")
        if isinstance(eff_right, bool) or not isinstance(eff_right, int) or eff_right < 1:
            raise ValueError("right_frames must be a positive integer.")

    eff_camera = camera if camera is not None else (
        existing_bridge.get("camera") if (existing_bridge and isinstance(existing_bridge.get("camera"), dict)) else None
    )
    if eff_camera is not None and not isinstance(eff_camera, dict):
        raise ValueError("camera must be a JSON object.")

    eff_seam_mode = seam_mode if seam_mode is not None else (
        str(existing_bridge.get("seam_mode") or "auto") if existing_bridge else "auto"
    )
    if eff_seam_mode not in rules.BRIDGE_SEAM_MODES:
        raise ValueError(f"seam_mode must be one of {rules.BRIDGE_SEAM_MODES}, got {eff_seam_mode!r}.")

    eff_audio_mode = audio_mode if audio_mode is not None else (
        str(existing_bridge.get("audio_mode") or "keep_original") if existing_bridge else "keep_original"
    )
    if eff_audio_mode not in rules.BRIDGE_AUDIO_MODES:
        raise ValueError(f"audio_mode must be one of {rules.BRIDGE_AUDIO_MODES}, got {eff_audio_mode!r}.")

    before_box = boxes[before_idx]
    after_box = boxes[after_idx]

    def _extract_edges_sync():
        _, lock_folder, _ = _resolve_sequence_folder_path(backend_ctx)
        with nodes.sequence_read_lock(lock_folder or ""):
            _, seq_folder, manifest = _resolve_sequence_folder(backend_ctx)
            b_imgs, b_src = _extract_bridge_edge_keyframes(
                seq_folder, manifest, parsed, working, before_idx, "before",
                bridge_mode=eff_mode, anchor_inset=eff_left if eff_mode == "edit" else None,
            )
            a_imgs, a_src = _extract_bridge_edge_keyframes(
                seq_folder, manifest, parsed, working, after_idx, "after",
                bridge_mode=eff_mode, anchor_inset=eff_right if eff_mode == "edit" else None,
            )
        return b_imgs, b_src, a_imgs, a_src

    before_imgs, before_src, after_imgs, after_src = await asyncio.to_thread(_extract_edges_sync)
    edge_images = [*before_imgs, *after_imgs]

    eff_bridge_frames = bridge_frames
    if eff_mode == "edit":
        eff_bridge_frames = int(eff_left) + int(eff_right)
    elif eff_bridge_frames is None and existing_bridge and type(existing_bridge.get("frames")) is int:
        eff_bridge_frames = existing_bridge["frames"]

    story = _story_meta(working)
    template_block = story_templates.load_prompt_block(story["template"])
    json_example = '{"prompt": "...", "note": "..."}'
    if eff_mode == "edit":
        system_parts = [
            "You write one concise MiniMax H3 zero-time in-place Ref2VA transition bridge that moves seamlessly "
            "from the outgoing shot into the incoming shot in one continuous single-take camera shot with zero hard cuts.",
            "Write natural visual transition prose describing the continuous camera move, lighting shift, and "
            "subjects sweeping smoothly from the outgoing anchor into the incoming anchor. Honor any requested "
            "camera movement and seam_mode.",
            "STRICT RULES: Do NOT include `@imageN`, `@videoN`, `@audioN`, `@chunk`, `<Video 1>`, or `<Video 2>` tags "
            "(the studio supplies the `<Video 1>`/`<Video 2>` transition header automatically). "
            "Do NOT use screen-FX or film-artifact words (`lens flare`, `light leak`, `flicker`, `overlay`, "
            "`vignette`, `grain`, `35mm`, `16mm`, `anamorphic`, `vintage`, `analog`, `scratches`, `letterbox`, `VHS`, `CRT`).",
            f"Reply with a single flat JSON object: {json_example}.",
            "Put the ready-to-render bridge transition prose in `prompt`, and a concise 1-sentence director's note in `note`.",
        ]
    elif eff_mode == "flf2va":
        system_parts = [
            "You write one concise MiniMax H3 FL2VA insertion bridge connecting Picture 1 (final frame of BEFORE) "
            "into Picture 2 (first frame of AFTER).",
            "Write natural visual transition prose describing the continuous camera move, lighting shift, and "
            "subjects connecting Picture 1 into Picture 2. Honor any requested camera movement and seam_mode.",
            "STRICT RULES: Do NOT include `@imageN`, `@videoN`, `@audioN`, `@chunk`, or `<Video 1>` tags. "
            "Do NOT use screen-FX or film-artifact words (`lens flare`, `light leak`, `flicker`, `overlay`, "
            "`vignette`, `grain`, `35mm`, `16mm`, `anamorphic`, `vintage`, `analog`, `scratches`, `letterbox`, `VHS`, `CRT`).",
            f"Reply with a single flat JSON object: {json_example}.",
            "Put the ready-to-render bridge transition prose in `prompt`, and a concise 1-sentence director's note in `note`.",
        ]
    else:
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

    if eff_mode == "edit":
        user_parts.append(
            f"Bridge mode: edit (zero-time in-place Ref2VA two-clip transition across {eff_left} frames "
            f"before cut + {eff_right} frames after cut = {eff_bridge_frames} frames, {eff_bridge_frames / FPS:.2f}s)."
        )
        user_parts.append(
            f"Audio mode: {eff_audio_mode} "
            + ("(original untouched audio is kept and pinned during generation)."
               if eff_audio_mode == "keep_original"
               else "(fresh synchronized transition audio will be generated).")
        )
    elif eff_mode == "flf2va":
        if eff_bridge_frames:
            user_parts.append(f"Bridge mode: flf2va insert, {eff_bridge_frames} frames ({eff_bridge_frames / FPS:.2f}s).")
        else:
            user_parts.append("Bridge mode: flf2va insert.")
    elif eff_bridge_frames:
        user_parts.append(f"Bridge length: {eff_bridge_frames} frames ({eff_bridge_frames / FPS:.2f}s).")

    if eff_camera:
        cam_bits = [
            f"{k}={eff_camera[k]}"
            for k in (
                "movement", "direction",
                "secondary_movement", "secondary_direction",
                "speed", "amplitude",
                "movement_id", "variant_id",
                "secondary_movement_id", "secondary_variant_id",
            )
            if eff_camera.get(k)
        ]
        if cam_bits:
            user_parts.append("Requested camera movement: " + ", ".join(cam_bits))
    if eff_mode in ("flf2va", "edit"):
        user_parts.append(f"Seam handling (seam_mode): {eff_seam_mode}")

    before_lines = [f"BEFORE clip: Clip {before_idx + 1} ({clean_before_id})"]
    if before_src:
        anchor_lbl = (
            "anchor keyframe(s) ending at the outgoing anchor"
            if eff_mode == "edit"
            else ("anchor keyframe(s) ending at outgoing Picture 1" if eff_mode == "flf2va" else "closing keyframe(s)")
        )
        before_lines.append(f"Visual source: {before_src} ({len(before_imgs)} {anchor_lbl} attached)")
    if str(before_box.get("beat") or "").strip():
        before_lines.append(f"Beat: {str(before_box['beat']).strip()}")
    if str(before_box.get("prompt") or "").strip():
        before_lines.append(f"Prompt: {str(before_box['prompt']).strip()}")
    if str(before_box.get("ending_summary") or "").strip():
        before_lines.append(f"Ending summary: {str(before_box['ending_summary']).strip()}")
    user_parts.append("\n".join(before_lines))

    after_lines = [f"AFTER clip: Clip {after_idx + 1} ({clean_after_id})"]
    if after_src:
        anchor_lbl = (
            "anchor keyframe(s) starting at the incoming anchor"
            if eff_mode == "edit"
            else ("anchor keyframe(s) starting at incoming Picture 2" if eff_mode == "flf2va" else "opening keyframe(s)")
        )
        after_lines.append(f"Visual source: {after_src} ({len(after_imgs)} {anchor_lbl} attached)")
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
    stripped_bridge = re.sub(r"<Video \d+>\s*", "", stripped_bridge, flags=re.IGNORECASE)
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
    """One background Story job (`outline`, `expand`, `ripple`, `write`, `cast`, or `still_prompts`)."""

    def __init__(self, kind: str, project_id: str = "", request_id: str | None = None, client: str = ""):
        self.id = secrets.token_urlsafe(12)
        self.kind = kind
        self.project_id = project_id
        self.request_id = str(request_id).strip() if request_id else ""
        self.client = str(client or "")
        self.state = "running"
        self.progress = f"Starting {kind}..."
        self.stage = ""
        self.current = 0
        self.total = 0
        self.message = self.progress
        self.notes = []
        self.result = None
        self.error = None
        self.task = None
        self.ended = None
        self.ctx = None
        self.comfy = None
        self.still_plan = None

    def report(
        self,
        message: str,
        *,
        stage: str | None = None,
        current: int | None = None,
        total: int | None = None,
    ):
        text = str(message)
        self.progress = text
        self.message = text
        if stage is not None:
            self.stage = str(stage)
        if current is not None:
            self.current = int(current)
        if total is not None:
            self.total = int(total)

    def view(self) -> dict:
        payload = {
            "id": self.id,
            "kind": self.kind,
            "state": self.state,
            "progress": self.progress,
            "stage": self.stage,
            "current": self.current,
            "total": self.total,
            "message": self.message,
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
    """Manages active & recent Story jobs (`outline`, `expand`, `ripple`, `write`, `cast`, `check`, `still_prompts`)."""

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
        field_assist = sys.modules.get(f"{__package__}.field_assist") if __package__ else None
        if field_assist is not None and field_assist.FIELD_ASSIST_LOCK.locked():
            return {"ok": False, "error": field_assist.BUSY_MESSAGE}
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
                done_msg = "Done with warnings." if partial else "Done."
                job.progress = done_msg
                job.message = done_msg
            except asyncio.CancelledError:
                job.state = "cancelled"
                job.progress = "Cancelled."
                job.message = "Cancelled."
            except story_vram.TurnInterruptedError:
                job.state = "failed"
                job.error = story_vram.ENDED
                job.progress = "Stopped."
                job.message = story_vram.ENDED
            except ValueError as err:
                job.state = "failed"
                job.error = str(err)
                job.progress = "Failed."
                job.message = "Failed."
            except Exception:
                logging.error("H3 Story writer (%s) failed.\n%s", kind, traceback.format_exc())
                job.state = "failed"
                job.error = "Story writer failed unexpectedly; check the ComfyUI console for details."
                job.progress = "Failed."
                job.message = "Failed."
            finally:
                job.ended = time.monotonic()
                self.updated(job)

        job.task = asyncio.get_running_loop().create_task(_runner())

        def _on_done(task):
            if task.cancelled() and job.state == "running":
                job.state = "cancelled"
                job.progress = "Cancelled."
                job.message = "Cancelled."
                job.ended = time.monotonic()
                self.updated(job)

        job.task.add_done_callback(_on_done)
        return {"ok": True, "job": job.id, "job_id": job.id, "kind": kind, "status": "running"}

    def start_outline(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The outline request must be a JSON object.")
            tl, sequence = _resolve_timeline_from_body(body)
            raw_total = body.get("total_seconds")
            total_seconds = None if raw_total is None else float(raw_total)
            if total_seconds is not None and (total_seconds < 0 or total_seconds > MAX_TOTAL_SECONDS):
                raise ValueError(f"total_seconds must be between 0 and {MAX_TOTAL_SECONDS}.")
            raw_pacing = body.get("pacing")
            pacing = None if raw_pacing is None or raw_pacing == "" else str(raw_pacing).strip().lower()
            if pacing is not None and pacing not in VALID_PACINGS:
                raise ValueError(f"pacing must be one of {', '.join(VALID_PACINGS)}.")
            raw_cc = body.get("clip_count")
            if raw_cc is None or raw_cc == "":
                clip_count = None
            elif isinstance(raw_cc, bool):
                raise ValueError(f"clip_count must be an integer between 0 and {MAX_PLANNED_BOXES}.")
            else:
                clip_count = int(raw_cc)
                if not 0 <= clip_count <= MAX_PLANNED_BOXES:
                    raise ValueError(f"clip_count must be an integer between 0 and {MAX_PLANNED_BOXES}.")
            raw_replace = body.get("replace_existing")
            replace_existing = None if raw_replace is None else bool(raw_replace)
            update_cast = bool(True if body.get("update_cast") is None else body.get("update_cast"))
            context_frames = int(39 if body.get("context_frames") is None else body.get("context_frames"))
            if context_frames < 0:
                raise ValueError("context_frames must be non-negative.")
            raw_rendered = body.get("rendered_ids")
            rendered_ids = set(str(r) for r in raw_rendered) if isinstance(raw_rendered, (list, tuple, set)) else set()
            rendered_ids |= _rendered_box_ids_from_sequence(sequence)
        except (ValueError, TypeError) as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()
        return self._launch(
            "outline",
            project_id,
            lambda job: outline(
                tl,
                total_seconds=total_seconds,
                pacing=pacing,
                clip_count=clip_count,
                replace_existing=replace_existing,
                update_cast=update_cast,
                context_frames=context_frames,
                rendered_ids=rendered_ids,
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
            update_cast = bool(True if body.get("update_cast") is None else body.get("update_cast"))
            advanced = bool(body.get("advanced", False))
            raw_visual_boxes = body.get("visual_boxes")
            if raw_visual_boxes is not None:
                if not isinstance(raw_visual_boxes, list):
                    raise ValueError("visual_boxes must be a list")
                if raw_visual_boxes:
                    visual_boxes_mod.validate_visual_boxes(raw_visual_boxes, min_frame=0, label="visual_boxes")
            raw_chunk_media_mode = body.get("chunk_media_mode")
            if raw_chunk_media_mode is not None and str(raw_chunk_media_mode).strip() != "":
                chunk_media_mode = story_backend._normalize_chunk_media_mode(raw_chunk_media_mode)
            else:
                chunk_media_mode = None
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
                update_cast=update_cast,
                advanced=advanced,
                visual_boxes=raw_visual_boxes,
                chunk_media_mode=chunk_media_mode,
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
            all_unexpanded = bool(body.get("all_unexpanded", False))
            from_box_id = str(body.get("from_box_id") or "").strip() or None
            if not from_box_id and not all_unexpanded:
                raise ValueError("from_box_id is required.")
            include_protected = bool(body.get("include_protected", False))
            all_later = bool(body.get("all_later", False))
            raw_adv = body.get("advanced")
            advanced = None if raw_adv is None else bool(raw_adv)
            update_cast = bool(True if body.get("update_cast") is None else body.get("update_cast"))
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
                advanced=advanced,
                update_cast=update_cast,
                all_unexpanded=all_unexpanded,
                backend_ctx=self._build_ctx(body, job, sequence),
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )

    def start_write(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The write story request must be a JSON object.")
            tl, sequence = _resolve_timeline_from_body(body)
            scope = str(body.get("scope") or "full").strip().lower()
            if scope not in VALID_WRITE_SCOPES:
                raise ValueError(f"scope must be one of {', '.join(VALID_WRITE_SCOPES)}.")
            raw_total = body.get("total_seconds")
            total_seconds = None if raw_total is None else float(raw_total)
            if total_seconds is not None and (total_seconds < 0 or total_seconds > MAX_TOTAL_SECONDS):
                raise ValueError(f"total_seconds must be between 0 and {MAX_TOTAL_SECONDS}.")
            raw_pacing = body.get("pacing")
            pacing = None if raw_pacing is None or raw_pacing == "" else str(raw_pacing).strip().lower()
            if pacing is not None and pacing not in VALID_PACINGS:
                raise ValueError(f"pacing must be one of {', '.join(VALID_PACINGS)}.")
            raw_cc = body.get("clip_count")
            if raw_cc is None or raw_cc == "":
                clip_count = None
            elif isinstance(raw_cc, bool):
                raise ValueError(f"clip_count must be an integer between 0 and {MAX_PLANNED_BOXES}.")
            else:
                clip_count = int(raw_cc)
                if not 0 <= clip_count <= MAX_PLANNED_BOXES:
                    raise ValueError(f"clip_count must be an integer between 0 and {MAX_PLANNED_BOXES}.")
            raw_replace = body.get("replace_existing")
            replace_existing = None if raw_replace is None else bool(raw_replace)
            raw_adv = body.get("advanced")
            advanced = None if raw_adv is None else bool(raw_adv)
            update_cast = bool(True if body.get("update_cast") is None else body.get("update_cast"))
            context_frames = int(39 if body.get("context_frames") is None else body.get("context_frames"))
            if context_frames < 0:
                raise ValueError("context_frames must be non-negative.")
            raw_rendered = body.get("rendered_ids")
            rendered_ids = set(str(r) for r in raw_rendered) if isinstance(raw_rendered, (list, tuple, set)) else set()
            rendered_ids |= _rendered_box_ids_from_sequence(sequence)
        except (ValueError, TypeError) as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()
        return self._launch(
            "write",
            project_id,
            lambda job: write_story(
                tl,
                scope=scope,
                total_seconds=total_seconds,
                pacing=pacing,
                clip_count=clip_count,
                replace_existing=replace_existing,
                advanced=advanced,
                update_cast=update_cast,
                context_frames=context_frames,
                rendered_ids=rendered_ids,
                backend_ctx=self._build_ctx(body, job, sequence),
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )

    def start_cast(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The cast request must be a JSON object.")
            tl, sequence = _resolve_timeline_from_body(body)
            instruction = str(body.get("instruction") or "").strip()
            mode = str(body.get("mode") or "sync").strip().lower()
            if mode not in VALID_CAST_MODES:
                raise ValueError(f"mode must be one of {', '.join(VALID_CAST_MODES)}.")
            bind_clips = bool(True if body.get("bind_clips") is None else body.get("bind_clips"))
        except (ValueError, TypeError) as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()
        return self._launch(
            "cast",
            project_id,
            lambda job: generate_cast(
                tl,
                instruction=instruction,
                mode=mode,
                bind_clips=bind_clips,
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
