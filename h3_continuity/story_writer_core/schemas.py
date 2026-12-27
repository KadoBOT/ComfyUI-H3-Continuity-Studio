"""Response JSON schemas, framing helpers, and prompt instructions for story writer."""

from ..timing import FPS
from .. import camera_catalog
from .. import patches
from .. import prompt_spec
import random
import re
from .. import timeline as rules
import string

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

