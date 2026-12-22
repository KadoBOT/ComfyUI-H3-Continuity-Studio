"""Single-field MiniMax H3 prompt AI assist: 44-field catalog, context/prompt assembly, sanitizer, and locked runner."""

import asyncio
import re

from . import camera_catalog, h3_prompt_ir, llm, prompt_guidance, prompt_spec as prompt_spec_mod, story_backend, story_keys, story_writer

FIELD_ASSIST_LOCK = asyncio.Lock()
MAX_FEEDBACK_CHARS = 2000
MAX_BLOCK_FIELDS = 80
NON_CLEARABLE_FIELDS: frozenset[str] = frozenset({"subject_description", "shot_description", "dialogue_words"})
_CAMERA_FIELD_KEYS: frozenset[str] = frozenset({
    "shot_size",
    "composition",
    "camera_position",
    "camera_movement",
    "camera_direction",
    "camera_secondary_movement",
    "camera_secondary_direction",
    "camera_speed",
    "camera_amplitude",
    "camera_subject",
    "focus",
    "depth_of_field",
})
_NON_CAMERA_ISOLATION_RULE = (
    "Camera-isolation rule: Keep camera framing, shot size, camera angle, lens choice, camera movement, "
    "focus pulls, bokeh, and depth-of-field wording strictly out of this non-camera text — those controls "
    "live exclusively inside `shots[].composition` and `shots[].camera_chain` so future camera edits never contradict it."
)
BUSY_MESSAGE = "Another AI prompt request is already running. Wait or cancel it first."
EMPTY_OUTPUT_MESSAGE = "The AI returned an empty suggestion. Try again."
NO_BLOCK_CHANGES_MESSAGE = "The AI returned no usable changes for this block. Try again."

WRITING_STYLES: tuple[str, ...] = ("short", "detailed", "elaborate")
DEFAULT_WRITING_STYLE: str = "short"
FIELD_SCALES: tuple[str, ...] = ("token", "cue", "narrative")

COMPACT_H3_RULES = (
    "Write self-contained local scene phrasing for this clip alone—never point outside the clip or use words "
    "that assume an earlier moment ('continues', 'resumes', 'again', 'as before', 'previous', 'already').\n"
    "Describe concrete observable mechanics rather than vague adjectives or filler.\n"
    "Keep a clean full-frame image with even exposure; never add unsolicited vignette, film grain, lens flares, "
    "letterboxing, or overlays."
)

STYLE_SCALE_GUIDANCE: dict[str, dict[str, str]] = {
    "short": {
        "token": (
            "Short (token field): return 1 canonical H3 option or 1–3 words on a single line. "
            "Never write a full sentence or extra commentary."
        ),
        "cue": (
            "Short (cue field): return 1 concise phrase or short sentence (about 8–20 words). "
            "Include only the core observable cue with zero filler."
        ),
        "narrative": (
            "Short (narrative field): return 1–2 concise sentences (about 20–45 words). "
            "Cover only the essential who/what/where/action beat—no walls of text."
        ),
    },
    "detailed": {
        "token": (
            "Detailed (token field): return 1 tight single-line phrase (about 6–12 words) combining a canonical "
            "term with concise concrete qualification. Stay strictly faithful to the user's idea—never a paragraph."
        ),
        "cue": (
            "Detailed (cue field): return 1–2 concrete sentences (about 20–45 words) with fuller observable "
            "mechanics or texture. Stay strictly faithful to the user's idea without inventing contradicting beats."
        ),
        "narrative": (
            "Detailed (narrative field): return 2–4 crisp sentences (about 45–90 words) with concrete visual and "
            "physical mechanics, framing, motion, and timing. Stay strictly faithful to the user's stated idea."
        ),
    },
    "elaborate": {
        "token": (
            "Elaborate (token field): return 1 evocative single-line canonical + qualifier phrase (about 12–18 words) "
            "that strengthens this shot and resolves any mismatch with the surrounding shot context—never prose sentences."
        ),
        "cue": (
            "Elaborate (cue field): return 2–3 focused sentences (about 35–70 words) expanding the idea into a "
            "stronger, playable H3 cue. Actively resolve physical or continuity contradictions within this cue "
            "against the surrounding shot/clip context without spilling into sibling cues."
        ),
        "narrative": (
            "Elaborate (narrative field): return 3–5 focused sentences (about 70–130 words) expanding the idea into "
            "a vivid, physically coherent, playable H3 beat. Actively resolve impossible or contradictory details "
            "within this field against the surrounding shot/clip context while staying focused rather than rambling."
        ),
    },
}

_STYLE_TITLES = {"short": "Short", "detailed": "Detailed", "elaborate": "Elaborate"}


class FieldAssistBusyError(RuntimeError):
    """Raised when another AI prompt or Story Writer request is already running."""


class FieldAssistError(RuntimeError):
    """Raised on upstream model failures or empty/invalid generated field text."""


def _spec(
    label: str,
    prefix: str | None,
    guidance: str,
    suggestions: tuple[str, ...] = (),
    *,
    scale: str | None = None,
) -> dict:
    resolved_scale = scale or ("token" if suggestions else "cue")
    entry = {"label": label, "prefix": prefix, "guidance": guidance, "scale": resolved_scale}
    if suggestions:
        entry["suggestions"] = suggestions
    return entry


FIELD_INSTRUCTIONS: dict[str, dict] = {
    # Shot narrative
    "shot_description": _spec(
        "Shot description",
        None,
        "Write a concise, self-contained narrative of what happens in this shot: who acts, on what, where, visible "
        "mechanics, and timing within the shot. Preserve existing <Subject N> and @slot references. Do not repeat "
        "explicit cue prefixes (Lighting:, Camera movement:, etc.) or invent dialogue tags unless already integral.",
        scale="narrative",
    ),
    # Basic shot cues (7)
    "style": _spec(
        "Style",
        "Style",
        "Specify the visual rendering style of this shot as a short canonical label or tight phrase. Do not describe "
        "action, camera movement, or lighting.",
        (
            "Live-action",
            "Modern digital",
            "2D animation",
            "3D CG",
            "Claymation",
            "Watercolor",
            "Vintage film (stylized FX)",
        ),
    ),
    "composition": _spec(
        "Composition",
        "Composition",
        "State the shot framing scale and subject arrangement concisely, preferring a canonical H3 option or brief "
        "framing phrase without restating the full action.",
        camera_catalog.framing_composition_suggestions(),
    ),
    "action": _spec(
        "Action",
        "Action",
        "Describe this specific observable physical action beat (onset, motion mechanics, and reached motion) for the "
        "target shot without duplicating sibling Action lines or camera/lighting cues.",
    ),
    "camera_movement": _spec(
        "Camera movement",
        "Camera movement",
        "Specify how the camera moves or holds in this shot using a canonical H3 camera movement term or tight phrase. "
        "Do not write 'dynamic camera' or narrate subject action.",
        camera_catalog.camera_movement_suggestions(),
    ),
    "camera_speed": _spec(
        "Camera speed",
        "Camera speed",
        "State the camera movement pace concisely, preferring one of the canonical H3 speed options.",
        ("Slow", "Normal", "Fast"),
    ),
    "camera_amplitude": _spec(
        "Camera amplitude",
        "Camera amplitude",
        "State the magnitude/extent of the camera movement concisely, preferring one of the canonical H3 options.",
        ("Small", "Normal", "Large"),
    ),
    "scene_sound": _spec(
        "Scene sound",
        "Scene sound",
        "Describe only the diegetic on-screen foley and immediate environmental sounds heard during this shot. "
        "Exclude spoken dialogue lines and non-diegetic background music.",
    ),
    # Advanced — Action (5)
    "initial_state": _spec(
        "Initial state",
        "Initial state",
        "Describe the exact starting pose, placement, grip, and spatial arrangement at the first moment of this shot "
        "before the beat unfolds. Do not narrate later action.",
    ),
    "trigger": _spec(
        "Trigger",
        "Trigger",
        "Describe the immediate visible or audible cue that initiates the shot's action or reaction, without repeating "
        "the full reaction or outcome.",
    ),
    "contact": _spec(
        "Contact",
        "Contact",
        "Describe the exact point, surface, timing, and force of physical contact in this shot without narrating "
        "unrelated camera or lighting details.",
    ),
    "reaction": _spec(
        "Reaction",
        "Reaction",
        "Describe the immediate observable character or object response directly caused by the trigger or contact in "
        "this shot.",
    ),
    "physical_response": _spec(
        "Physical response",
        "Physical response",
        "Describe secondary physical follow-through (cloth, hair, dust, water droplets, recoil, momentum) reacting to "
        "the shot's forces without inventing unrelated events.",
    ),
    # Advanced — Camera (6)
    "shot_size": _spec(
        "Shot size",
        "Shot size",
        "State the shot framing scale concisely, preferring one of the canonical H3 shot-size options.",
        camera_catalog.framing_shot_size_suggestions(),
    ),
    "camera_position": _spec(
        "Camera position",
        "Camera position",
        "Specify concrete camera height, angle, distance, and placement relative to the subject and set (e.g. low "
        "eye-level beside the doorway), without narrating subject action.",
    ),
    "camera_direction": _spec(
        "Camera direction",
        "Camera direction",
        "Specify the concrete path or screen direction the camera travels or rotates toward during the shot.",
    ),
    "camera_subject": _spec(
        "Camera subject",
        "Camera subject",
        "State what subject, prop, or spatial reveal the camera stays locked onto, tracks, or uncovers in this shot.",
    ),
    "focus": _spec(
        "Focus",
        "Focus",
        "Describe focal plane placement or motivated focus pull (what starts sharp and what shifts into focus) "
        "without restating lighting or framing.",
    ),
    "depth_of_field": _spec(
        "Depth of field",
        "Depth of field",
        "Describe foreground/background focus falloff and sharpness plane concisely (e.g. shallow separation keeping "
        "foreground hands crisp while the corridor softens).",
    ),
    # Advanced — Effects (4)
    "effect_trigger": _spec(
        "Effect trigger",
        "Effect N trigger",
        "Describe the exact visible cause or initiation moment for this numbered effect, staying tightly aligned with "
        "its sibling Effect N fields.",
    ),
    "effect": _spec(
        "Effect",
        "Effect N",
        "Name the visual/physical effect element concisely (preferring a canonical option or brief concrete noun "
        "phrase), aligned with its sibling Effect N fields.",
        ("Sparks", "Smoke", "Dust", "Debris", "Water", "Energy", "Explosion", "Lightning"),
    ),
    "effect_motion": _spec(
        "Effect motion",
        "Effect N motion",
        "Describe the trajectory, speed, dispersion, and decay of this numbered effect, aligned with its sibling "
        "Effect N fields.",
    ),
    "effect_response": _spec(
        "Effect response",
        "Effect N response",
        "Describe how nearby surfaces, light, air, clothing, or characters physically respond to this numbered effect.",
    ),
    # Advanced — Lighting (6)
    "lighting": _spec(
        "Lighting",
        "Lighting",
        "Describe the primary light quality and motivation for this shot, preferring a canonical H3 option or concise "
        "physical lighting phrase. Avoid unsolicited vignette, film grain, or lens flare.",
        ("Natural daylight", "Warm tungsten", "Cool overcast", "Side light", "Backlight", "Soft even key"),
    ),
    "light_direction": _spec(
        "Light direction",
        "Light direction",
        "Specify the physical source position and angle of light across the subject and environment (key, rim, "
        "practical sources, shadow fall).",
    ),
    "colour_contrast": _spec(
        "Colour and contrast",
        "Colour and contrast",
        "Specify concrete color palette, color temperature contrast, and tonal separation across highlights and "
        "shadows while keeping clean, even full-frame exposure.",
    ),
    "reflections": _spec(
        "Reflections",
        "Reflections",
        "Describe specific specular highlights or reflected light/imagery on wet, glass, metallic, or glossy surfaces "
        "present in the shot.",
    ),
    "atmosphere": _spec(
        "Atmosphere",
        "Atmosphere",
        "Describe physical air quality and airborne depth cues (mist, rain spray, haze, steam, dust motes) motivated "
        "by the scene, without artificial film grain or overlays.",
    ),
    "materials": _spec(
        "Materials",
        "Materials",
        "Describe concrete surface textures and tactile material behavior (fabric weave, wet stone, brushed metal, "
        "weathered wood) visible under the shot's lighting.",
    ),
    # Advanced — Acting (5)
    "gaze": _spec(
        "Gaze",
        "Gaze",
        "Describe observable eye direction, eyeline shifts, focus target, and blinking for the subject in this shot.",
    ),
    "expression": _spec(
        "Expression",
        "Expression",
        "Describe concrete facial muscle cues (brow, mouth, jaw, eyes) showing emotion visibly rather than abstract "
        "mood labels.",
    ),
    "breathing": _spec(
        "Breathing",
        "Breathing",
        "Describe visible chest/shoulder rise, cadence, or held breath reflecting the character's physical state.",
    ),
    "posture": _spec(
        "Posture",
        "Posture",
        "Describe torso alignment, shoulder tension, weight distribution, and lean that communicate attitude and "
        "readiness.",
    ),
    "hands": _spec(
        "Hands",
        "Hands",
        "Describe concrete finger placement, grip pressure, hand gestures, or prop handling in this shot.",
    ),
    # Advanced — Continuity (3)
    "continuity": _spec(
        "Continuity",
        "Continuity",
        "State the concrete physical details preserved across this shot (screen direction, prop state, wardrobe/damage "
        "state, lighting level) using self-contained phrasing without referencing other clips.",
    ),
    "recovery": _spec(
        "Recovery",
        "Recovery",
        "Describe how the character or object regains balance, settles motion, or transitions out of peak action "
        "before the shot ends.",
    ),
    "end_state": _spec(
        "End state",
        "End state",
        "Describe the exact final pose, prop placement, and settled spatial state held at the end of this shot.",
    ),
    # Manual Dialogue (2)
    "dialogue_words": _spec(
        "Dialogue words",
        None,
        "Return ONLY the exact spoken or sung words for this dialogue line—no speaker label, no <d> or </d> tags, "
        "no [Language] tag, and no outer quotation marks. Match the speaker, language, shot duration, and tone.",
    ),
    "dialogue_delivery": _spec(
        "Dialogue delivery",
        None,
        "Return a vocal delivery phrase that fits '(<speakers>), <delivery>, says:', using a canonical H3 delivery "
        "cue or equivalent matching the writing style.",
        ("Quietly", "Whispering", "Shouting", "Breathless", "Measured"),
    ),
    # Clip-level sections (5)
    "subject_description": _spec(
        "Subject description",
        None,
        "Write concise visible traits for the target subject/reference consistent with assigned Cast info and the "
        "clip's shots. Do not repeat '<Subject N> is ' or '; reference: @...' clauses.",
        scale="narrative",
    ),
    "summary": _spec(
        "Summary",
        None,
        "Summarize the clip's overall event and visual arc in self-contained prose matching the writing style. "
        "Do not include '[task + type]' bracket prefixes.",
        scale="narrative",
    ),
    "retention_details": _spec(
        "Retention details",
        None,
        "Write a concise note stating which visual or audio traits of the target reference are preserved or adapted "
        "across the referenced shots, without repeating the '<Subject N> (...): relationship - ' prefix.",
    ),
    "overall_soundscape": _spec(
        "Soundscape",
        None,
        "Describe the clip-wide diegetic acoustic environment (room tone, weather, distant ambience) clearly distinct "
        "from non-diegetic background music.",
    ),
    "non_diegetic_music": _spec(
        "Background music",
        None,
        "Describe the clip-wide non-diegetic musical score (instrumentation, tempo, dynamics, harmonic mood) without "
        "including diegetic sound effects.",
    ),
    # Cast / Bible fields (4)
    "cast_description": _spec(
        "Cast description",
        None,
        "Write a concrete, reusable visual description for this Cast entity (appearance, build, wardrobe, materials, "
        "distinguishing details, or key spatial/architectural features for a place or prop). Describe persistent "
        "visual traits without narrating clip-specific action, dialogue, or camera moves, and do not invent @imageN slots.",
        scale="narrative",
    ),
    "cast_voice": _spec(
        "Cast voice",
        None,
        "Describe this character's vocal quality concisely (pitch, timbre, cadence, accent, age impression, baseline "
        "delivery) so dialogue stays consistent across clips. Do not write spoken lines or dialogue tags.",
        scale="cue",
    ),
    "cast_style": _spec(
        "Visual style",
        None,
        "Describe the shared visual style applied across the project (medium, lighting philosophy, palette, surface "
        "rendering, depth feel). Keep framing clean and full-frame; avoid unsolicited vignette, film grain, or letterboxing.",
        scale="cue",
    ),
    "cast_look": _spec(
        "Cast look",
        None,
        "Describe how this Cast entity's appearance changes starting at this clip (wardrobe change, weathering, wetness, "
        "damage, prop carried) while remaining clearly recognizable as the same entity. Do not invent @imageN slots.",
        scale="narrative",
    ),
}

# Additive structured prompt_spec v1 fields (kept separate from the 48 legacy FIELD_INSTRUCTIONS entries).
STRUCTURED_FIELD_INSTRUCTIONS: dict[str, dict] = {
    "subject_state_summary": _spec(
        "Subject / scene state",
        None,
        "Describe the subject's visible opening stance, posture, and placement in the scene at the start of this shot "
        "as a concise natural sentence or phrase without cue prefixes or later action progression.",
        scale="cue",
    ),
    "primary_action": _spec(
        "Primary action",
        None,
        "Describe this shot's main observable physical action beat (onset, mechanics, and motion) as a crisp natural "
        "sentence without duplicating initial_state, trigger, displacement, contact_or_reaction, final_state, or "
        "camera/lighting cues, and with zero 'Key: Value' prefix.",
        scale="cue",
    ),
    "displacement": _spec(
        "Displacement / momentum",
        None,
        "Describe spatial movement, trajectory, weight transfer, stride, and physical momentum carrying the primary "
        "action forward across the scene, without repeating trigger, contact, or final_state and with zero cue prefixes.",
        scale="cue",
    ),
    "contact_or_reaction": _spec(
        "Contact or reaction",
        None,
        "Describe physical contact, impact, or immediate observable character/object reaction caused by the action "
        "and momentum, as a clean natural sentence without cue prefixes or unrelated camera/lighting details.",
        scale="cue",
    ),
    "final_state": _spec(
        "Final state",
        None,
        "Describe the exact final pose, location, prop placement, and settled spatial state held at the end of this "
        "shot as a crisp natural sentence without cue prefixes.",
        scale="cue",
    ),
    "camera_secondary_movement": _spec(
        "Secondary movement",
        None,
        "Optionally specify a second camera movement on an orthogonal physical axis (or a handheld Feel texture) "
        "layered onto the primary camera movement, using a canonical H3 camera movement term or tight phrase. "
        "Never combine Static Shot with motion or choose a secondary move that conflicts with the primary move's "
        "physical axis; do not write 'dynamic camera' or narrate subject action.",
        tuple(
            s for s in camera_catalog.camera_movement_suggestions()
            if s.lower() not in prompt_spec_mod.STATIC_MOVEMENTS
        ),
    ),
    "camera_secondary_direction": _spec(
        "Secondary direction",
        None,
        "Specify the concrete secondary path, axis rotation, or handheld feel texture paired with the shot's "
        "secondary camera movement as a concise natural phrase without cue prefixes or duplicating the primary direction.",
        scale="cue",
    ),
}

# Leaf-name aliases used by prompt_spec v1 field paths and structured UI callers.
STRUCTURED_FIELD_ALIASES: dict[str, str] = {
    "framing": "composition",
    "position": "camera_position",
    "movement": "camera_movement",
    "direction": "camera_direction",
    "secondary_movement": "camera_secondary_movement",
    "secondary_direction": "camera_secondary_direction",
    "speed": "camera_speed",
    "amplitude": "camera_amplitude",
    "subject_followed": "camera_subject",
}

LEGACY_TO_STRUCTURED_PATH: dict[str, str] = {
    "action": "action_chain.primary_action",
    "primary_action": "action_chain.primary_action",
    "initial_state": "action_chain.initial_state",
    "trigger": "action_chain.trigger",
    "displacement": "action_chain.displacement",
    "contact": "action_chain.contact_or_reaction",
    "reaction": "action_chain.contact_or_reaction",
    "contact_or_reaction": "action_chain.contact_or_reaction",
    "end_state": "action_chain.final_state",
    "final_state": "action_chain.final_state",
    "composition": "composition.framing",
    "framing": "composition.framing",
    "shot_size": "composition.shot_size",
    "camera_position": "camera_chain.position",
    "position": "camera_chain.position",
    "camera_movement": "camera_chain.movement",
    "movement": "camera_chain.movement",
    "camera_direction": "camera_chain.direction",
    "direction": "camera_chain.direction",
    "camera_secondary_movement": "camera_chain.secondary_movement",
    "secondary_movement": "camera_chain.secondary_movement",
    "camera_secondary_direction": "camera_chain.secondary_direction",
    "secondary_direction": "camera_chain.secondary_direction",
    "camera_speed": "camera_chain.speed",
    "speed": "camera_chain.speed",
    "camera_amplitude": "camera_chain.amplitude",
    "amplitude": "camera_chain.amplitude",
    "camera_subject": "camera_chain.subject_followed",
    "subject_followed": "camera_chain.subject_followed",
    "focus": "camera_chain.focus",
    "depth_of_field": "camera_chain.depth_of_field",
    "subject_state_summary": "subject_state.summary",
    "gaze": "subject_state.gaze",
    "expression": "subject_state.expression",
    "breathing": "subject_state.breathing",
    "posture": "subject_state.posture",
    "hands": "subject_state.hands",
    "physical_response": "environment_feedback.physical_response",
    "lighting": "lighting.lighting",
    "light_direction": "lighting.light_direction",
    "colour_contrast": "lighting.colour_contrast",
    "reflections": "lighting.reflections",
    "atmosphere": "lighting.atmosphere",
    "materials": "lighting.materials",
    "continuity": "continuity.continuity",
    "recovery": "continuity.recovery",
    "scene_sound": "scene_sound",
    "style": "style",
}

_FIELD_PATH_SHOT_RE = re.compile(r"^shots\[(\d+)\]\.(.+)$")
_FIELD_PATH_EFFECT_RE = re.compile(r"^environment_feedback\.effects\[(\d+)\]\.(trigger|effect|motion|response)$")
_FIELD_PATH_DLG_RE = re.compile(r"^dialogue\[(\d+)\]\.(text|delivery)$")
_FIELD_PATH_ADD_ACT_RE = re.compile(r"^action_chain\.additional_actions\[(\d+)\]$")
_FIELD_PATH_SUBJ_RE = re.compile(r"^subject_definitions\[(\d+)\]\.description$")
_FIELD_PATH_RET_RE = re.compile(r"^retention_analysis\[(\d+)\]\.detail$")

_PATH_SUB_TO_FIELD_KEY: dict[str, str] = {
    "style": "style",
    "scene_sound": "scene_sound",
    "composition.shot_size": "shot_size",
    "composition.framing": "composition",
    "subject_state.summary": "subject_state_summary",
    "subject_state.gaze": "gaze",
    "subject_state.expression": "expression",
    "subject_state.breathing": "breathing",
    "subject_state.posture": "posture",
    "subject_state.hands": "hands",
    "action_chain.initial_state": "initial_state",
    "action_chain.trigger": "trigger",
    "action_chain.primary_action": "primary_action",
    "action_chain.displacement": "displacement",
    "action_chain.contact_or_reaction": "contact_or_reaction",
    "action_chain.final_state": "final_state",
    "camera_chain.position": "camera_position",
    "camera_chain.movement": "camera_movement",
    "camera_chain.direction": "camera_direction",
    "camera_chain.secondary_movement": "camera_secondary_movement",
    "camera_chain.secondary_direction": "camera_secondary_direction",
    "camera_chain.speed": "camera_speed",
    "camera_chain.amplitude": "camera_amplitude",
    "camera_chain.subject_followed": "camera_subject",
    "camera_chain.focus": "focus",
    "camera_chain.depth_of_field": "depth_of_field",
    "environment_feedback.physical_response": "physical_response",
    "lighting.lighting": "lighting",
    "lighting.light_direction": "light_direction",
    "lighting.colour_contrast": "colour_contrast",
    "lighting.reflections": "reflections",
    "lighting.atmosphere": "atmosphere",
    "lighting.materials": "materials",
    "continuity.continuity": "continuity",
    "continuity.recovery": "recovery",
}


def _resolve_field_key(field_key: str | None) -> str | None:
    if not isinstance(field_key, str):
        return None
    if field_key in FIELD_INSTRUCTIONS or field_key in STRUCTURED_FIELD_INSTRUCTIONS:
        return field_key
    mapped = STRUCTURED_FIELD_ALIASES.get(field_key)
    if mapped and (mapped in FIELD_INSTRUCTIONS or mapped in STRUCTURED_FIELD_INSTRUCTIONS):
        return mapped
    return None


def _get_field_spec(field_key: str) -> dict | None:
    resolved = _resolve_field_key(field_key)
    if resolved is None:
        return None
    return FIELD_INSTRUCTIONS.get(resolved) or STRUCTURED_FIELD_INSTRUCTIONS.get(resolved)


def _infer_from_field_path(field_path: str | None) -> tuple[str | None, int | None, int | None]:
    """Parse a `prompt_spec` v1 dotted field path into `(field_key, shot_number, item_index)`."""
    if not isinstance(field_path, str):
        return None, None, None
    fp = field_path.strip()
    if not fp:
        return None, None, None
    if fp in ("summary", "style", "overall_soundscape", "non_diegetic_music"):
        return fp, None, None
    sm = _FIELD_PATH_SUBJ_RE.match(fp)
    if sm:
        return "subject_description", None, int(sm.group(1)) + 1
    rm = _FIELD_PATH_RET_RE.match(fp)
    if rm:
        return "retention_details", None, int(rm.group(1)) + 1
    shot_m = _FIELD_PATH_SHOT_RE.match(fp)
    if not shot_m:
        return None, None, None
    shot_num = int(shot_m.group(1)) + 1
    sub = shot_m.group(2)
    if sub in _PATH_SUB_TO_FIELD_KEY:
        return _PATH_SUB_TO_FIELD_KEY[sub], shot_num, None
    em = _FIELD_PATH_EFFECT_RE.match(sub)
    if em:
        eff_key = {"trigger": "effect_trigger", "effect": "effect", "motion": "effect_motion", "response": "effect_response"}[em.group(2)]
        return eff_key, shot_num, int(em.group(1)) + 1
    dm = _FIELD_PATH_DLG_RE.match(sub)
    if dm:
        return ("dialogue_words" if dm.group(2) == "text" else "dialogue_delivery"), shot_num, int(dm.group(1)) + 1
    am = _FIELD_PATH_ADD_ACT_RE.match(sub)
    if am:
        return "action", shot_num, int(am.group(1)) + 2
    return None, shot_num, None


def _format_structured_chain_context(
    spec: dict,
    *,
    field_key: str = "",
    shot_number: int | None = None,
    field_path: str = "",
    block_key: str = "",
) -> str:
    """Build structured Action/Camera/Subject chain context for a `prompt_spec`-backed assist call."""
    norm = prompt_spec_mod.normalize_prompt_spec(spec)
    shots = norm.get("shots") or []
    target_shot = None
    if shot_number is not None and 1 <= shot_number <= len(shots):
        target_shot = shots[shot_number - 1]
    elif shots:
        target_shot = shots[0]

    sub_path = LEGACY_TO_STRUCTURED_PATH.get(field_key, "")
    if field_path:
        sm = _FIELD_PATH_SHOT_RE.match(field_path.strip())
        if sm:
            sub_path = sm.group(2)
            idx = int(sm.group(1))
            if 0 <= idx < len(shots):
                target_shot = shots[idx]

    sections: list[str] = []
    if target_shot is not None:
        snum = target_shot.get("number", shot_number or 1)
        group = sub_path.split(".", 1)[0] if "." in sub_path else ""

        if group == "action_chain" or block_key == "detail_action":
            act = target_shot.get("action_chain") or {}
            rows = [
                ("action_chain.initial_state", "1. Initial state", act.get("initial_state") or ""),
                ("action_chain.trigger", "2. Trigger", act.get("trigger") or ""),
                ("action_chain.primary_action", "3. Primary action", act.get("primary_action") or ""),
                ("action_chain.displacement", "4. Displacement / momentum", act.get("displacement") or ""),
                ("action_chain.contact_or_reaction", "5. Contact or reaction", act.get("contact_or_reaction") or ""),
                ("action_chain.final_state", "6. Final state", act.get("final_state") or ""),
            ]
            lines = []
            for pth, lbl, val in rows:
                mark = " <<< TARGET >>>" if sub_path == pth else ""
                lines.append(f"- {lbl}: {val or '(empty)'}{mark}")
            extra = act.get("additional_actions") or []
            if extra:
                lines.append("- Additional actions: " + " | ".join(extra))
            sections.append(f"## Structured Action Chain Context (Shot {snum})\n" + "\n".join(lines))

        if group in ("camera_chain", "composition") or block_key == "detail_camera":
            comp = target_shot.get("composition") or {}
            cam = target_shot.get("camera_chain") or {}
            rows = [
                ("composition.shot_size", "Shot size", comp.get("shot_size") or ""),
                ("composition.framing", "Framing", comp.get("framing") or ""),
                ("camera_chain.position", "1. Camera position", cam.get("position") or ""),
                ("camera_chain.movement", "2. Movement", cam.get("movement") or ""),
                ("camera_chain.direction", "3. Direction", cam.get("direction") or ""),
                ("camera_chain.secondary_movement", "4. Secondary movement", cam.get("secondary_movement") or ""),
                ("camera_chain.secondary_direction", "5. Secondary direction", cam.get("secondary_direction") or ""),
                ("camera_chain.speed", "6. Speed", cam.get("speed") or ""),
                ("camera_chain.amplitude", "7. Amplitude", cam.get("amplitude") or ""),
                ("camera_chain.subject_followed", "8. Subject followed", cam.get("subject_followed") or ""),
                ("camera_chain.focus", "9. Focus", cam.get("focus") or ""),
                ("camera_chain.depth_of_field", "10. Depth of field", cam.get("depth_of_field") or ""),
            ]
            lines = []
            for pth, lbl, val in rows:
                mark = " <<< TARGET >>>" if sub_path == pth else ""
                lines.append(f"- {lbl}: {val or '(empty)'}{mark}")
            sections.append(f"## Structured Camera Chain Context (Shot {snum})\n" + "\n".join(lines))

        if group == "subject_state" or block_key == "detail_acting":
            st = target_shot.get("subject_state") or {}
            rows = [
                ("subject_state.summary", "Subject / scene state", st.get("summary") or ""),
                ("subject_state.posture", "Posture", st.get("posture") or ""),
                ("subject_state.gaze", "Gaze", st.get("gaze") or ""),
                ("subject_state.expression", "Expression", st.get("expression") or ""),
                ("subject_state.hands", "Hands", st.get("hands") or ""),
                ("subject_state.breathing", "Breathing", st.get("breathing") or ""),
            ]
            lines = [f"- {lbl}: {val or '(empty)'}{' <<< TARGET >>>' if sub_path == pth else ''}" for pth, lbl, val in rows]
            sections.append(f"## Structured Subject State Context (Shot {snum})\n" + "\n".join(lines))

        if group == "lighting" or block_key == "detail_lighting":
            lt = target_shot.get("lighting") or {}
            rows = [
                ("lighting.lighting", "Lighting", lt.get("lighting") or ""),
                ("lighting.light_direction", "Light direction", lt.get("light_direction") or ""),
                ("lighting.colour_contrast", "Colour and contrast", lt.get("colour_contrast") or ""),
                ("lighting.reflections", "Reflections", lt.get("reflections") or ""),
                ("lighting.atmosphere", "Atmosphere", lt.get("atmosphere") or ""),
                ("lighting.materials", "Materials", lt.get("materials") or ""),
            ]
            lines = [f"- {lbl}: {val or '(empty)'}{' <<< TARGET >>>' if sub_path == pth else ''}" for pth, lbl, val in rows]
            sections.append(f"## Structured Lighting Context (Shot {snum})\n" + "\n".join(lines))

        if group == "continuity" or block_key == "detail_continuity":
            ct = target_shot.get("continuity") or {}
            act = target_shot.get("action_chain") or {}
            rows = [
                ("continuity.continuity", "Continuity", ct.get("continuity") or ""),
                ("continuity.recovery", "Recovery", ct.get("recovery") or ""),
                ("action_chain.final_state", "Final state (from Action Chain)", act.get("final_state") or ""),
            ]
            lines = [f"- {lbl}: {val or '(empty)'}{' <<< TARGET >>>' if sub_path == pth else ''}" for pth, lbl, val in rows]
            sections.append(f"## Structured Continuity Context (Shot {snum})\n" + "\n".join(lines))

    lint_warnings = prompt_spec_mod.lint_prompt_spec(norm)
    if lint_warnings:
        w_lines = [f"- [{w['code']}] {w['message']}" for w in lint_warnings[:5]]
        sections.append("## Active Contradiction Warnings\n" + "\n".join(w_lines))
    return "\n\n".join(sections)

_THINK_BLOCK_RE = re.compile(r"<think>[\s\S]*?</think>", re.IGNORECASE)
_ORPHAN_CLOSE_THINK_RE = re.compile(r"</think>", re.IGNORECASE)
_UNCLOSED_THINK_RE = re.compile(r"<think>[\s\S]*\Z", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```[^\n]*\n([\s\S]*?)\n?```\s*$")
_QUOTE_PAIRS = (('"', '"'), ("'", "'"), ("\u201c", "\u201d"))
_SHOT_DESC_PREFIX_RE = re.compile(r"^(?:\[Shot\s+\d+\]\s*|Shot\s+\d+(?:\s+description)?\s*:\s*)", re.IGNORECASE)
_SUBJECT_PREFIX_RE = re.compile(
    r"^(?:<(?:Subject|Picture|Video|Audio)\s+[1-9]\d*>|@(?:image|video_audio|video|audio)[1-9]\d*)\s+"
    r"(?:is\s+|description\s*:\s*)",
    re.IGNORECASE,
)
_DIALOGUE_OPEN_RE = re.compile(r"^<d>\s*", re.IGNORECASE)
_DIALOGUE_CLOSE_RE = re.compile(r"\s*</d>$", re.IGNORECASE)
_DIALOGUE_LANG_RE = re.compile(r"^\[[^\]\r\n]+\]\s*")
_DIALOGUE_CLOSER_RE = re.compile(r"</d>", re.IGNORECASE)


def _display_label(field_key: str, item_index: int | None = None) -> str:
    resolved = _resolve_field_key(field_key) or field_key
    entry = _get_field_spec(resolved)
    if entry is None:
        raise KeyError(field_key)
    prefix = entry.get("prefix")
    if prefix and " N" in prefix:
        return prefix.replace(" N", f" {item_index}" if item_index is not None else "", 1)
    if resolved == "action" and item_index is not None:
        return f"Action {item_index}"
    return entry["label"]


def _insert_target_marker(prompt_text: str, marker: str, shot_number: int | None) -> str:
    body = prompt_text.strip()
    if not body:
        return marker
    if shot_number is not None:
        pattern = re.compile(rf"(^[ \t]*\[Shot {shot_number}\](?=\s|$)[^\n]*)", re.M)
        if pattern.search(body):
            return pattern.sub(rf"\1\n{marker}", body, count=1)
    return f"{body}\n{marker}"


def build_prompts(
    field_key: str,
    mode: str,
    *,
    style: str = DEFAULT_WRITING_STYLE,
    current_value: str = "",
    feedback: str = "",
    shot_number: int | None = None,
    item_index: int | None = None,
    item_label: str = "",
    context: dict | None = None,
    prompt_spec: dict | None = None,
    field_path: str | None = None,
) -> tuple[str, str]:
    """Assemble (system_prompt, user_prompt) for generating or enhancing one H3 prompt field."""
    resolved_key = _resolve_field_key(field_key)
    if resolved_key is None:
        raise ValueError(f"Unknown prompt field '{field_key}'.")
    if mode not in ("generate", "enhance"):
        raise ValueError("mode must be 'generate' or 'enhance'.")
    if not isinstance(style, str) or style not in WRITING_STYLES:
        raise ValueError("style must be 'short', 'detailed', or 'elaborate'.")

    entry = _get_field_spec(resolved_key)
    scale = entry["scale"]
    label = _display_label(resolved_key, item_index)
    ctx = context if isinstance(context, dict) else {}
    effective_spec = prompt_spec if isinstance(prompt_spec, dict) else (ctx.get("prompt_spec") if isinstance(ctx.get("prompt_spec"), dict) else None)
    clean_fp = field_path.strip() if isinstance(field_path, str) else ""
    h3_rules = COMPACT_H3_RULES if style == "short" else prompt_guidance.H3_WRITING_RULES

    sys_parts = [
        "You are a concise MiniMax H3 single-field prompt assistant.",
        "Follow these core H3 authoring rules:\n" + h3_rules,
        f"Target field: {label} ({resolved_key})\nField guidance: {entry['guidance']}",
        f"Writing style: {_STYLE_TITLES[style]}\n{STYLE_SCALE_GUIDANCE[style][scale]}",
    ]
    if resolved_key == "summary" or clean_fp == "summary":
        sys_parts.append(
            "Summary rule: Keep summary strictly camera-free—describe story/subject intent and visual outcome only; "
            "never mention camera angles, shot sizes, framing, lenses, focus pulls, bokeh, depth of field, or camera "
            "movements so future camera edits never contradict it."
        )
    else:
        is_camera_field = (
            resolved_key in _CAMERA_FIELD_KEYS
            or ".composition." in clean_fp
            or ".camera_chain." in clean_fp
        )
        if (
            not is_camera_field
            and resolved_key not in ("dialogue_words", "dialogue_delivery")
            and (effective_spec is not None or resolved_key != "shot_description")
        ):
            sys_parts.append(_NON_CAMERA_ISOLATION_RULE)
    if effective_spec is not None:
        sys_parts.append(
            "Structured JSON prompt rule: This clip uses `prompt_spec` v1 compiled into clean natural prose. "
            "Write a crisp natural sentence or phrase with ZERO 'Key: Value' cue prefixes and without duplicating neighboring chain steps."
        )
    if resolved_key == "dialogue_words":
        sys_parts.append(
            "Duration limit: Playable shot duration strictly overrides and caps the writing style's word/sentence "
            "target—keep the spoken or sung line short enough to deliver naturally within the shot's playable duration "
            "(roughly ~2.5 spoken words per second when duration is given)."
        )
    if resolved_key == "action" and item_index is not None:
        sys_parts.append(
            f"Focus strictly on Action {item_index} as a distinct beat; do not duplicate sibling Action lines."
        )
    elif entry.get("prefix") and " N" in entry["prefix"] and item_index is not None:
        sys_parts.append(
            f"Coordinate tightly with the other Effect {item_index} fields in this shot."
        )
    if item_label:
        sys_parts.append(f"Target subject/reference item: {item_label}")
    suggestions = entry.get("suggestions")
    if suggestions:
        if style == "short":
            opt_lead = "Canonical H3 options (prefer one verbatim, or a tight 1–3 word phrase in the same vocabulary—never prose sentences): "
        else:
            opt_lead = "Canonical H3 options (use one as the base term and qualify it concisely per the writing style—never prose sentences): "
        sys_parts.append(opt_lead + ", ".join(suggestions))
    sys_parts.append(
        "Output contract: Return ONLY the plain text value for this single field. "
        "No markdown, no code fences, no explanations, no surrounding quotation marks, and no echoed field prefix "
        "(such as 'Lighting:', 'Shot 1:', '<Subject 1> is ', or 'Summary:')."
    )
    system_prompt = "\n\n".join(sys_parts)

    sections = []

    target_lines = [f"- Field: {label} ({resolved_key})"]
    if clean_fp:
        target_lines.append(f"- Field path: {clean_fp}")
    if shot_number is not None:
        target_lines.append(f"- Shot: Shot {shot_number}")
    if item_index is not None:
        target_lines.append(f"- Item index: {item_index}")
    if item_label:
        target_lines.append(f"- Item: {item_label}")
    dialogue_meta = ctx.get("dialogue_meta")
    if isinstance(dialogue_meta, dict) and resolved_key in ("dialogue_words", "dialogue_delivery"):
        speakers = dialogue_meta.get("speakers")
        if isinstance(speakers, list) and speakers:
            target_lines.append(f"- Speakers: {', '.join(str(s) for s in speakers if s)}")
        identity = str(dialogue_meta.get("identity") or "").strip()
        if identity:
            target_lines.append(f"- Speaker identity: {identity}")
        language = str(dialogue_meta.get("language") or "").strip()
        if language:
            target_lines.append(f"- Language: {language}")
        if dialogue_meta.get("voiceover"):
            target_lines.append("- Mode: Off-screen voiceover")
        elif dialogue_meta.get("singing"):
            target_lines.append("- Mode: Singing")
    sections.append("## Target\n" + "\n".join(target_lines))

    timing_lines = []
    clip_duration = ctx.get("clip_duration")
    if clip_duration is not None and not isinstance(clip_duration, bool):
        timing_lines.append(f"- Clip duration: {clip_duration}s")
    carry_frames = ctx.get("carry_frames")
    if isinstance(carry_frames, (int, float)) and not isinstance(carry_frames, bool) and carry_frames > 0:
        timing_lines.append(f"- Replay carry frames: {int(carry_frames)}")
    if ctx.get("loop_to_start") is True:
        timing_lines.append(
            "- Loop to start: this final clip transitions seamlessly back into Clip 1's opening frame; "
            "guide closing motion, camera framing, and lighting smoothly back toward that opening state."
        )
    shot_timing = ctx.get("shot_timing")
    if isinstance(shot_timing, dict):
        st_parts = []
        if shot_timing.get("number") is not None:
            st_parts.append(f"Shot {shot_timing['number']}")
        if shot_timing.get("seconds") is not None:
            st_parts.append(f"starts at {shot_timing['seconds']}s")
        if shot_timing.get("duration") is not None:
            st_parts.append(f"duration ~{shot_timing['duration']}s")
        if "cut" in shot_timing:
            st_parts.append("hard cut" if shot_timing["cut"] else "continuous")
        if st_parts:
            timing_lines.append("- Shot timing: " + ", ".join(st_parts))
    if timing_lines:
        sections.append("## Clip & Shot Timing\n" + "\n".join(timing_lines))

    shared_prompt = str(ctx.get("shared_prompt") or "").strip()
    if shared_prompt:
        sections.append(f"## Shared Prompt\n{shared_prompt}")

    story_ctx = ctx.get("story") if isinstance(ctx.get("story"), dict) else {}
    bible_ctx = ctx.get("bible") if isinstance(ctx.get("bible"), dict) else {}
    bible_style_obj = bible_ctx.get("style") if isinstance(bible_ctx.get("style"), dict) else {}
    fallback_style = str(
        story_ctx.get("style")
        or ctx.get("style")
        or bible_style_obj.get("look")
        or ""
    ).strip()
    story_lines = []
    for s_key, s_label in (
        ("title", "Title"),
        ("premise", "Premise"),
        ("format", "Format"),
        ("rules", "Rules"),
        ("style", "Visual style"),
        ("audio_mood", "Audio mood"),
        ("continuity_notes", "Continuity notes"),
    ):
        s_val = fallback_style if s_key == "style" else str(story_ctx.get(s_key) or "").strip()
        if s_val:
            story_lines.append(f"- {s_label}: {s_val}")
    if story_lines:
        sections.append("## Story Context\n" + "\n".join(story_lines))

    entity_ctx = ctx.get("entity")
    if isinstance(entity_ctx, dict):
        ent_lines = []
        for e_key, e_label in (
            ("name", "Name"),
            ("kind", "Kind"),
            ("description", "Base description"),
            ("voice", "Voice"),
            ("look", "Current look"),
        ):
            e_val = str(entity_ctx.get(e_key) or "").strip()
            if e_val:
                ent_lines.append(f"- {e_label}: {e_val}")
        if ent_lines:
            sections.append("## Target Cast Entity\n" + "\n".join(ent_lines))

    cast = ctx.get("cast")
    if isinstance(cast, list):
        cast_lines = []
        for item in cast:
            if not isinstance(item, dict):
                continue
            c_label = str(item.get("label") or "").strip()
            c_name = str(item.get("name") or "").strip()
            c_kind = str(item.get("kind") or "").strip()
            c_desc = str(item.get("description") or "").strip()
            c_look = str(item.get("look") or "").strip()
            head = " — ".join(p for p in (c_label, c_name) if p) or "Entity"
            if c_kind:
                head += f" ({c_kind})"
            detail = c_look if c_look else c_desc
            if c_look and c_desc and c_look != c_desc:
                detail = f"{c_look} (Base: {c_desc})"
            cast_lines.append(f"- {head}: {detail}" if detail else f"- {head}")
        if cast_lines:
            sections.append("## Assigned Cast\n" + "\n".join(cast_lines))

    clip_beat = str(ctx.get("clip_beat") or "").strip()
    if clip_beat:
        sections.append(f"## Target Clip Beat\n{clip_beat}")

    if shot_number is not None:
        marker = f"<<< TARGET: Shot {shot_number} — {label} >>>"
    elif item_label:
        marker = f"<<< TARGET: {label} ({item_label}) >>>"
    else:
        marker = f"<<< TARGET: {label} >>>"
    prompt_body = str(ctx.get("prompt") or "")
    if not prompt_body.strip() and effective_spec is not None:
        prompt_body = prompt_spec_mod.compile_prompt_spec(effective_spec)
    marked_prompt = _insert_target_marker(prompt_body, marker, shot_number)
    sections.append(f"## Current Clip Prompt\n{marked_prompt}")

    if effective_spec is not None:
        chain_ctx = _format_structured_chain_context(
            effective_spec,
            field_key=resolved_key,
            shot_number=shot_number,
            field_path=clean_fp,
        )
        if chain_ctx:
            sections.append(chain_ctx)

    if mode == "enhance":
        sections.append(f"## Current Field Value\n{current_value.strip()}")

    clean_feedback = feedback.strip()
    if clean_feedback:
        sections.append(f"## User Steering Feedback\n{clean_feedback}")

    if mode == "generate":
        if style == "short":
            task = f"Write a concise Short value for {label} that fits this shot and clip."
        elif style == "detailed":
            task = f"Write a Detailed value for {label} with concrete visible mechanics that fits this shot and clip."
        else:
            task = (
                f"Write an Elaborate value for {label} that expands the scene idea into a strong, playable H3 beat "
                "and resolves any physical or continuity contradictions within this field against the shot and clip."
            )
        if clean_feedback:
            task += " Incorporate the user feedback."
    else:
        if style == "short":
            task = (
                f"Enhance and tighten the current value of {label} into a concise Short version while preserving its "
                "core intent and fitting this shot and clip."
            )
        elif style == "detailed":
            task = (
                f"Enhance the current value of {label} into a Detailed version with fuller concrete mechanics while "
                "staying strictly faithful to its core intent and fitting this shot and clip."
            )
        else:
            task = (
                f"Enhance and expand the current value of {label} into an Elaborate, playable H3 version, resolving "
                "any impossible or contradictory details within this field against this shot and clip."
            )
        if clean_feedback:
            task += " Apply the user feedback."
    sections.append(f"## Task\n{task}")

    return system_prompt, "\n\n".join(sections)


def _unwrap_outer_quotes(text: str) -> str:
    for open_q, close_q in _QUOTE_PAIRS:
        if len(text) >= 2 and text[0] == open_q and text[-1] == close_q:
            inner = text[1:-1]
            if close_q not in inner:
                return inner.strip()
    return text


def _strip_echoed_prefix(text: str, field_key: str, *, item_index: int | None = None, item_label: str = "") -> str:
    resolved = _resolve_field_key(field_key) or field_key
    entry = _get_field_spec(resolved) or {}
    patterns: list[re.Pattern] = []

    prefix = entry.get("prefix")
    if prefix:
        if " N" in prefix:
            numbered = re.escape(prefix).replace(r"\ N", r"(?:\s+[1-9]\d*)?", 1)
            patterns.append(re.compile(rf"^{numbered}\s*:\s*", re.IGNORECASE))
        else:
            patterns.append(re.compile(rf"^{re.escape(prefix)}(?:\s+[1-9]\d*)?\s*:\s*", re.IGNORECASE))

    label = entry.get("label")
    if label:
        patterns.append(re.compile(rf"^{re.escape(label)}\s*:\s*", re.IGNORECASE))

    if resolved == "shot_description":
        patterns.append(_SHOT_DESC_PREFIX_RE)
    elif resolved == "subject_description":
        if item_label:
            patterns.append(re.compile(rf"^{re.escape(item_label)}\s+(?:is\s+|description\s*:\s*)", re.IGNORECASE))
        patterns.append(_SUBJECT_PREFIX_RE)
    elif resolved == "subject_state_summary":
        patterns.append(re.compile(r"^(?:subject\s*/\s*scene(?:\s+state)?|subject\s+state(?:\s+summary)?)\s*:\s*", re.IGNORECASE))
    elif resolved == "primary_action":
        patterns.append(re.compile(r"^(?:primary\s+action|action(?:\s+[1-9]\d*)?)\s*:\s*", re.IGNORECASE))
    elif resolved == "displacement":
        patterns.append(re.compile(r"^(?:displacement(?:\s*/\s*momentum)?|momentum)\s*:\s*", re.IGNORECASE))
    elif resolved == "contact_or_reaction":
        patterns.append(re.compile(r"^(?:contact\s*(?:or|/)\s*reaction|contact|reaction)\s*:\s*", re.IGNORECASE))
    elif resolved == "final_state":
        patterns.append(re.compile(r"^(?:final\s+state|end\s+state)\s*:\s*", re.IGNORECASE))
    elif resolved == "camera_secondary_movement":
        patterns.append(re.compile(r"^(?:(?:camera\s+)?secondary\s+movement|2nd\s+(?:camera\s+)?movement)\s*:\s*", re.IGNORECASE))
    elif resolved == "camera_secondary_direction":
        patterns.append(re.compile(r"^(?:(?:camera\s+)?secondary\s+direction|2nd\s+(?:camera\s+)?direction)\s*:\s*", re.IGNORECASE))
    elif resolved == "composition":
        patterns.append(re.compile(r"^framing\s*:\s*", re.IGNORECASE))
    elif resolved == "overall_soundscape":
        patterns.append(re.compile(r"^(?:overall_soundscape|overall\s+soundscape|soundscape)\s*:\s*", re.IGNORECASE))
    elif resolved == "non_diegetic_music":
        patterns.append(re.compile(r"^(?:non_diegetic_music|non-diegetic\s+music|background\s+music|music)\s*:\s*", re.IGNORECASE))
    elif resolved == "retention_details":
        if item_label:
            patterns.append(re.compile(rf"^{re.escape(item_label)}(?:\s*\([^)]*\))?\s*:\s*[^\n]*?\s*-\s*", re.IGNORECASE))
        patterns.append(re.compile(r"^(?:retention\s+details?|details?)\s*:\s*", re.IGNORECASE))
    elif resolved == "cast_description":
        patterns.append(re.compile(r"^(?:visual\s+description|cast\s+description|entity\s+description|description)\s*:\s*", re.IGNORECASE))
    elif resolved == "cast_voice":
        patterns.append(re.compile(r"^(?:cast\s+voice|voice)\s*:\s*", re.IGNORECASE))
    elif resolved == "cast_style":
        patterns.append(re.compile(r"^(?:visual\s+style|cast\s+style|bible\s+style|style)\s*:\s*", re.IGNORECASE))
    elif resolved == "cast_look":
        patterns.append(re.compile(r"^(?:cast\s+look|look(?:\s+description)?)\s*:\s*", re.IGNORECASE))

    for pat in patterns:
        updated = pat.sub("", text, count=1)
        if updated != text:
            return updated.strip()
    return text


def clean_field_output(
    raw: str,
    field_key: str,
    *,
    item_index: int | None = None,
    item_label: str = "",
) -> str:
    """Deterministically strip thinking tags, fences, outer quotes, and echoed prefixes from raw LLM output."""
    text = str(raw or "").replace("\r\n", "\n").replace("\r", "\n")

    # 1. Strip <think>...</think> blocks, orphan </think>, and unclosed trailing <think>.
    text = _THINK_BLOCK_RE.sub("", text)
    if _ORPHAN_CLOSE_THINK_RE.search(text):
        text = _ORPHAN_CLOSE_THINK_RE.split(text)[-1]
    text = _UNCLOSED_THINK_RE.sub("", text)
    text = text.strip()

    # 2. Unwrap single markdown fenced code block.
    fence = _CODE_FENCE_RE.match(text)
    if fence:
        text = fence.group(1).strip()

    # 3. Unwrap matching outer quotes (preserving internal quotes).
    text = _unwrap_outer_quotes(text)

    # 4. Strip accidental echoed label/cue prefix, then re-check outer quotes once.
    stripped = _strip_echoed_prefix(text, field_key, item_index=item_index, item_label=item_label)
    if stripped != text:
        text = _unwrap_outer_quotes(stripped)

    # 5. Dialogue words cleanup & literal </d> safety check.
    if field_key == "dialogue_words":
        before = text
        text = _DIALOGUE_OPEN_RE.sub("", text)
        text = _DIALOGUE_CLOSE_RE.sub("", text)
        text = _DIALOGUE_LANG_RE.sub("", text).strip()
        if text != before:
            text = _unwrap_outer_quotes(text)
        if _DIALOGUE_CLOSER_RE.search(text):
            raise FieldAssistError("The AI returned invalid dialogue delimiter text. Try again.")

    # 6. Single-line normalization for suggestion-backed fields.
    entry = _get_field_spec(field_key) or {}
    if entry.get("suggestions"):
        text = re.sub(r"\s*\n+\s*", " ", text)

    text = text.strip()
    if not text:
        raise FieldAssistError(EMPTY_OUTPUT_MESSAGE)
    return text


def _validate_positive_int(value, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer.")
    return value


def _safe_key_for(settings: dict) -> str:
    base_url = str((settings or {}).get("base_url") or "").strip()
    if not base_url:
        return ""
    try:
        return story_keys.key_for(base_url) or ""
    except (ValueError, OSError):
        return ""


async def assist_field(body: dict, *, comfy=None) -> dict:
    """Validate request, guard concurrency, invoke story_backend.generate_text, and return cleaned field text."""
    if not isinstance(body, dict):
        raise ValueError("The field assist request is not a JSON object.")

    raw_field_path = body.get("field_path")
    if raw_field_path is None:
        field_path = None
    elif isinstance(raw_field_path, str):
        field_path = raw_field_path.strip() or None
    else:
        raise ValueError("field_path must be a string.")

    inferred_key, inferred_shot, inferred_item = _infer_from_field_path(field_path)
    raw_field_key = body.get("field_key")
    if raw_field_key is None and inferred_key is not None:
        raw_field_key = inferred_key
    field_key = _resolve_field_key(raw_field_key)
    if field_key is None:
        raise ValueError(f"Unknown prompt field '{raw_field_key}'.")

    mode = body.get("mode")
    if mode not in ("generate", "enhance"):
        raise ValueError("mode must be 'generate' or 'enhance'.")

    raw_style = body.get("style", DEFAULT_WRITING_STYLE)
    if raw_style is None:
        style = DEFAULT_WRITING_STYLE
    elif isinstance(raw_style, str) and raw_style in WRITING_STYLES:
        style = raw_style
    else:
        raise ValueError("style must be 'short', 'detailed', or 'elaborate'.")

    raw_current = body.get("current_value", "")
    if raw_current is None:
        current_value = ""
    elif isinstance(raw_current, str):
        current_value = raw_current
    else:
        raise ValueError("current_value must be a string.")
    if mode == "enhance" and not current_value.strip():
        raise ValueError("current_value is required when mode is 'enhance'.")

    raw_feedback = body.get("feedback", "")
    if raw_feedback is None:
        feedback = ""
    elif isinstance(raw_feedback, str):
        feedback = raw_feedback.strip()[:MAX_FEEDBACK_CHARS]
    else:
        raise ValueError("feedback must be a string.")

    raw_attempt = body.get("attempt", 0)
    if raw_attempt is None:
        attempt = 0
    elif isinstance(raw_attempt, bool) or not isinstance(raw_attempt, int) or raw_attempt < 0:
        raise ValueError("attempt must be a non-negative integer.")
    else:
        attempt = raw_attempt

    shot_number = _validate_positive_int(body.get("shot_number"), "shot_number")
    if shot_number is None and inferred_shot is not None:
        shot_number = inferred_shot
    item_index = _validate_positive_int(body.get("item_index"), "item_index")
    if item_index is None and inferred_item is not None:
        item_index = inferred_item

    raw_item_label = body.get("item_label", "")
    if raw_item_label is None:
        item_label = ""
    elif isinstance(raw_item_label, str):
        item_label = raw_item_label.strip()
    else:
        raise ValueError("item_label must be a string.")

    raw_spec = body.get("prompt_spec")
    if raw_spec is not None and not isinstance(raw_spec, dict):
        raise ValueError("prompt_spec must be a JSON object.")

    context = body.get("context")
    if context is None and (raw_spec is not None or field_path is not None):
        context = {}
    if not isinstance(context, dict):
        raise ValueError("context must be a JSON object.")
    if "prompt" in context and context["prompt"] is not None and not isinstance(context["prompt"], str):
        raise ValueError("context.prompt must be a string.")
    if raw_spec is None and isinstance(context.get("prompt_spec"), dict):
        raw_spec = context["prompt_spec"]

    if story_writer.WRITER_JOBS.busy() or FIELD_ASSIST_LOCK.locked():
        raise FieldAssistBusyError(BUSY_MESSAGE)

    timeline_id = body.get("timeline_id")
    snapshot = await asyncio.to_thread(story_writer._resolve_snapshot_from_body, body)
    effective_settings = await asyncio.to_thread(story_backend.load_ai_settings)
    backend = story_backend.resolve_backend(snapshot, timeline_id, effective_settings)

    system_prompt, user_prompt = build_prompts(
        field_key,
        mode,
        style=style,
        current_value=current_value,
        feedback=feedback,
        shot_number=shot_number,
        item_index=item_index,
        item_label=item_label,
        context=context,
        prompt_spec=raw_spec,
        field_path=field_path,
    )

    # Re-check immediately before lock acquisition (no awaits in between) so we never queue.
    if story_writer.WRITER_JOBS.busy() or FIELD_ASSIST_LOCK.locked():
        raise FieldAssistBusyError(BUSY_MESSAGE)

    async with FIELD_ASSIST_LOCK:
        try:
            raw = await story_backend.generate_text(
                system_prompt,
                user_prompt,
                images=(),
                snapshot=snapshot,
                timeline_id=timeline_id,
                settings=effective_settings,
                comfy=comfy,
                job=None,
                response_format=None,
                min_max_length=1024,
                seed_offset=attempt,
                require_vision=False,
                chunk_media=None,
            )
        except llm.ChatError as err:
            scrubbed = llm.scrub(str(err), _safe_key_for(effective_settings))
            raise FieldAssistError(f"Could not generate suggestion: {scrubbed}") from err
        except (OSError, RuntimeError) as err:
            scrubbed = llm.scrub(str(err), _safe_key_for(effective_settings))
            raise FieldAssistError(f"Could not generate suggestion: {scrubbed}") from err
        except ValueError as err:
            if backend == "comfy_node":
                scrubbed = llm.scrub(str(err), _safe_key_for(effective_settings))
                raise FieldAssistError(f"Could not generate suggestion: {scrubbed}") from err
            raise

    cleaned = clean_field_output(raw, field_key, item_index=item_index, item_label=item_label)
    if raw_spec is not None or field_path:
        if field_key == "camera_speed" and cleaned.lower() in prompt_spec_mod.SPEED_ENUM:
            cleaned = cleaned.lower()
        elif field_key == "camera_amplitude" and cleaned.lower() in prompt_spec_mod.AMPLITUDE_ENUM:
            cleaned = cleaned.lower()
    out = {"ok": True, "text": cleaned, "backend": backend}
    if field_path:
        out["field_path"] = field_path
    return out


BLOCK_INSTRUCTIONS: dict[str, dict] = {
    "subject_definitions": {
        "label": "Subjects & references",
        "guidance": (
            "Rewrite the listed subject and reference descriptions so wardrobe, visual traits, scale, and tone stay "
            "internally consistent across the clip without duplicating details across subjects or echoing '<Subject N> is '."
        ),
    },
    "retention_analysis": {
        "label": "Reference retention",
        "guidance": (
            "Coordinate the listed retention detail notes so preserved and adapted visual/audio traits align cleanly "
            "across the referenced shots without contradicting each other."
        ),
    },
    "shots": {
        "label": "Shots",
        "guidance": (
            "Coordinate shot narratives, visual styles, and dialogue lines so pacing, physical continuity, and tone "
            "flow naturally across the targeted shot(s). Preserve existing <Subject N> and @slot references."
        ),
    },
    "detail_action": {
        "label": "Action",
        "guidance": (
            "Coordinate initial state, trigger, action beat(s), contact, reaction, and physical follow-through into "
            "one physically causal, playable sequence."
        ),
    },
    "detail_camera": {
        "label": "Camera",
        "guidance": (
            "Coordinate framing/shot size, camera position, primary movement/direction, optional orthogonal secondary "
            "movement/direction (never conflicting on the same physical axis), speed, amplitude, tracked subject, "
            "focus, and depth of field into one physically coherent camera setup (clear conflicting cues such as "
            "speed/direction/amplitude and secondary movement if switching to a Static Shot)."
        ),
    },
    "detail_effects": {
        "label": "Effects",
        "guidance": (
            "Coordinate each numbered effect's trigger, element, motion trajectory, and environmental/character "
            "response into one cohesive physical effect chain."
        ),
    },
    "detail_lighting": {
        "label": "Lighting",
        "guidance": (
            "Coordinate primary light quality, source direction, colour/contrast, specular reflections, atmosphere, "
            "and material texture response under one consistent lighting setup."
        ),
    },
    "detail_acting": {
        "label": "Acting",
        "guidance": (
            "Coordinate gaze, facial expression, breathing, posture, and hand behavior into one unified, observable "
            "performance beat."
        ),
    },
    "detail_continuity": {
        "label": "Continuity",
        "guidance": (
            "Coordinate preserved continuity details, recovery out of peak action, and settled end state into one "
            "consistent end-of-shot trajectory."
        ),
    },
    "overall_soundscape": {
        "label": "Soundscape",
        "guidance": (
            "Coordinate the clip-wide diegetic ambient soundscape with per-shot scene sounds so room tone and foley "
            "belong to the same physical acoustic space without adding non-diegetic music or spoken dialogue."
        ),
    },
}


def _slot_base_key(item: dict, *, scope: str) -> str:
    field_key = item["field_key"]
    if field_key == "subject_description":
        base = "subject"
    elif field_key == "retention_details":
        base = "retention"
    elif field_key == "overall_soundscape":
        base = "soundscape"
    else:
        base = field_key
    item_index = item.get("item_index")
    if item_index is not None:
        base = f"{base}_{item_index}"
    shot_number = item.get("shot_number")
    if scope == "tab" and shot_number is not None:
        base = f"shot_{shot_number}_{base}"
    return base


def _assign_slot_keys(fields: list[dict], *, scope: str) -> list[tuple[str, dict]]:
    bases = [_slot_base_key(item, scope=scope) for item in fields]
    counts: dict[str, int] = {}
    for b in bases:
        counts[b] = counts.get(b, 0) + 1
    seen: dict[str, int] = {}
    used: set[str] = set()
    slots: list[tuple[str, dict]] = []
    for base, item in zip(bases, fields):
        if counts[base] > 1 or base in used:
            n = seen.get(base, 0) + 1
            while f"{base}_{n}" in used:
                n += 1
            seen[base] = n
            key = f"{base}_{n}"
        else:
            key = base
        used.add(key)
        slots.append((key, item))
    return slots


def _normalize_block_fields(raw_fields) -> list[dict]:
    if not isinstance(raw_fields, list) or not raw_fields:
        raise ValueError("fields must be a non-empty list.")
    if len(raw_fields) > MAX_BLOCK_FIELDS:
        raise ValueError(f"fields cannot exceed {MAX_BLOCK_FIELDS} items.")
    seen_ids: set[str] = set()
    normalized: list[dict] = []
    for raw in raw_fields:
        if not isinstance(raw, dict):
            raise ValueError("Each entry in fields must be a JSON object.")
        fid = raw.get("id")
        if not isinstance(fid, str) or not fid.strip():
            raise ValueError("Each field entry requires a non-empty string id.")
        if fid in seen_ids:
            raise ValueError(f"Duplicate field id '{fid}'.")
        seen_ids.add(fid)

        raw_fp = raw.get("field_path")
        if raw_fp is None:
            field_path = None
        elif isinstance(raw_fp, str):
            field_path = raw_fp.strip() or None
        else:
            raise ValueError("field.field_path must be a string.")

        inf_key, inf_shot, inf_item = _infer_from_field_path(field_path)
        raw_fk = raw.get("field_key")
        if raw_fk is None and inf_key is not None:
            raw_fk = inf_key
        field_key = _resolve_field_key(raw_fk)
        if field_key is None:
            raise ValueError(f"Unknown prompt field '{raw_fk}'.")

        shot_number = _validate_positive_int(raw.get("shot_number"), "field.shot_number")
        if shot_number is None and inf_shot is not None:
            shot_number = inf_shot
        item_index = _validate_positive_int(raw.get("item_index"), "field.item_index")
        if item_index is None and inf_item is not None:
            item_index = inf_item

        raw_item_label = raw.get("item_label", "")
        if raw_item_label is None:
            item_label = ""
        elif isinstance(raw_item_label, str):
            item_label = raw_item_label.strip()
        else:
            raise ValueError("field.item_label must be a string.")

        raw_label = raw.get("label")
        if raw_label is None or (isinstance(raw_label, str) and not raw_label.strip()):
            label = _display_label(field_key, item_index)
        elif isinstance(raw_label, str):
            label = raw_label.strip()
        else:
            raise ValueError("field.label must be a string.")

        raw_current = raw.get("current_value", "")
        if raw_current is None:
            current_value = ""
        elif isinstance(raw_current, str):
            current_value = raw_current
        else:
            raise ValueError("field.current_value must be a string.")

        raw_clearable = raw.get("clearable")
        if raw_clearable is None:
            clearable = field_key not in NON_CLEARABLE_FIELDS
        elif isinstance(raw_clearable, bool):
            clearable = False if field_key in NON_CLEARABLE_FIELDS else raw_clearable
        else:
            raise ValueError("field.clearable must be a boolean.")

        entry = {
            "id": fid,
            "field_key": field_key,
            "label": label,
            "shot_number": shot_number,
            "item_index": item_index,
            "item_label": item_label,
            "current_value": current_value,
            "clearable": clearable,
        }
        if field_path:
            entry["field_path"] = field_path
        dialogue_meta = raw.get("dialogue_meta")
        if isinstance(dialogue_meta, dict):
            entry["dialogue_meta"] = dialogue_meta
        normalized.append(entry)
    return normalized


def build_block_response_format(slot_entries: list[tuple[str, dict]]) -> dict:
    slot_keys = [key for key, _ in slot_entries]
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "h3_prompt_block_assist",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {
                    "fields": {
                        "type": "object",
                        "properties": {k: {"type": "string"} for k in slot_keys},
                        "required": slot_keys,
                        "additionalProperties": False,
                    }
                },
                "required": ["fields"],
                "additionalProperties": False,
            },
        },
    }


def _format_timing_lines(ctx: dict) -> list[str]:
    timing_lines: list[str] = []
    clip_duration = ctx.get("clip_duration")
    if clip_duration is not None and not isinstance(clip_duration, bool):
        timing_lines.append(f"- Clip duration: {clip_duration}s")
    carry_frames = ctx.get("carry_frames")
    if isinstance(carry_frames, (int, float)) and not isinstance(carry_frames, bool) and carry_frames > 0:
        timing_lines.append(f"- Replay carry frames: {int(carry_frames)}")
    if ctx.get("loop_to_start") is True:
        timing_lines.append(
            "- Loop to start: this final clip transitions seamlessly back into Clip 1's opening frame; "
            "guide closing motion, camera framing, and lighting smoothly back toward that opening state."
        )
    shots_timing = ctx.get("shots_timing")
    if isinstance(shots_timing, list) and shots_timing:
        for st in shots_timing:
            if not isinstance(st, dict):
                continue
            st_parts = []
            if st.get("number") is not None:
                st_parts.append(f"Shot {st['number']}")
            if st.get("seconds") is not None:
                st_parts.append(f"starts at {st['seconds']}s")
            if st.get("duration") is not None:
                st_parts.append(f"duration ~{st['duration']}s")
            if "cut" in st:
                st_parts.append("hard cut" if st["cut"] else "continuous")
            if st_parts:
                timing_lines.append("- " + ", ".join(st_parts))
    else:
        shot_timing = ctx.get("shot_timing")
        if isinstance(shot_timing, dict):
            st_parts = []
            if shot_timing.get("number") is not None:
                st_parts.append(f"Shot {shot_timing['number']}")
            if shot_timing.get("seconds") is not None:
                st_parts.append(f"starts at {shot_timing['seconds']}s")
            if shot_timing.get("duration") is not None:
                st_parts.append(f"duration ~{shot_timing['duration']}s")
            if "cut" in shot_timing:
                st_parts.append("hard cut" if shot_timing["cut"] else "continuous")
            if st_parts:
                timing_lines.append("- Shot timing: " + ", ".join(st_parts))
    return timing_lines


def _format_cast_lines(ctx: dict) -> list[str]:
    cast = ctx.get("cast")
    if not isinstance(cast, list):
        return []
    cast_lines: list[str] = []
    for item in cast:
        if not isinstance(item, dict):
            continue
        c_label = str(item.get("label") or "").strip()
        c_name = str(item.get("name") or "").strip()
        c_kind = str(item.get("kind") or "").strip()
        c_desc = str(item.get("description") or "").strip()
        c_look = str(item.get("look") or "").strip()
        head = " — ".join(p for p in (c_label, c_name) if p) or "Entity"
        if c_kind:
            head += f" ({c_kind})"
        detail = c_look if c_look else c_desc
        if c_look and c_desc and c_look != c_desc:
            detail = f"{c_look} (Base: {c_desc})"
        cast_lines.append(f"- {head}: {detail}" if detail else f"- {head}")
    return cast_lines


def build_block_prompts(
    block_key: str,
    scope: str,
    mode: str,
    fields: list[dict],
    *,
    style: str = DEFAULT_WRITING_STYLE,
    feedback: str = "",
    shot_number: int | None = None,
    context: dict | None = None,
    prompt_spec: dict | None = None,
) -> tuple[str, str, list[tuple[str, dict]], dict]:
    """Assemble (system_prompt, user_prompt, slot_entries, response_format) for a multi-field H3 block."""
    if not isinstance(block_key, str) or block_key not in BLOCK_INSTRUCTIONS:
        raise ValueError(f"Unknown prompt block '{block_key}'.")
    if scope not in ("shot", "tab"):
        raise ValueError("scope must be 'shot' or 'tab'.")
    if scope == "shot":
        shot_number = _validate_positive_int(shot_number, "shot_number")
        if shot_number is None:
            raise ValueError("shot_number is required when scope is 'shot'.")
    else:
        shot_number = _validate_positive_int(shot_number, "shot_number")
    if mode not in ("generate", "enhance"):
        raise ValueError("mode must be 'generate' or 'enhance'.")
    if not isinstance(style, str) or style not in WRITING_STYLES:
        raise ValueError("style must be 'short', 'detailed', or 'elaborate'.")

    normalized = _normalize_block_fields(fields)
    slot_entries = _assign_slot_keys(normalized, scope=scope)
    response_format = build_block_response_format(slot_entries)
    block_spec = BLOCK_INSTRUCTIONS[block_key]
    block_label = block_spec["label"]
    ctx = context if isinstance(context, dict) else {}
    effective_spec = prompt_spec if isinstance(prompt_spec, dict) else (ctx.get("prompt_spec") if isinstance(ctx.get("prompt_spec"), dict) else None)
    is_structured = effective_spec is not None or any(item.get("field_path") for _, item in slot_entries)
    h3_rules = COMPACT_H3_RULES if style == "short" else prompt_guidance.H3_WRITING_RULES

    present_scales: list[str] = []
    distinct_keys: list[str] = []
    for _, item in slot_entries:
        fk = item["field_key"]
        if fk not in distinct_keys:
            distinct_keys.append(fk)
        sc = _get_field_spec(fk)["scale"]
        if sc not in present_scales:
            present_scales.append(sc)

    scale_lines = [STYLE_SCALE_GUIDANCE[style][sc] for sc in present_scales]
    field_guide_lines: list[str] = []
    for fk in distinct_keys:
        spec = _get_field_spec(fk)
        line = f"- {fk} ({spec['label']}): {spec['guidance']}"
        suggestions = spec.get("suggestions")
        if suggestions:
            if is_structured and fk in ("camera_speed", "camera_amplitude"):
                suggestions = tuple(s.lower() for s in suggestions)
            line += f" Canonical options: {', '.join(suggestions)}."
        field_guide_lines.append(line)

    sys_parts = [
        f"You are a concise MiniMax H3 prompt block assistant rewriting the '{block_label}' block into one internally consistent set of fields.",
        "Follow these core H3 authoring rules:\n" + h3_rules,
        f"Block cohesion guidance ({block_label}):\n{block_spec['guidance']}",
        f"Writing style: {_STYLE_TITLES[style]}\n" + "\n".join(scale_lines),
    ]
    if is_structured:
        sys_parts.append(
            "Structured JSON prompt rule: This clip uses `prompt_spec` v1 compiled into clean natural prose. "
            "Write crisp natural sentences or phrases with ZERO 'Key: Value' cue prefixes and without duplicating "
            "neighboring chain steps. Use canonical lowercase enum tokens for camera_speed (slow, normal, fast) "
            "and camera_amplitude (small, normal, large)."
        )
    has_non_camera_slots = any(
        item["field_key"] not in _CAMERA_FIELD_KEYS
        and item["field_key"] not in ("dialogue_words", "dialogue_delivery")
        and (is_structured or item["field_key"] != "shot_description")
        for _, item in slot_entries
    )
    if block_key != "detail_camera" and has_non_camera_slots:
        sys_parts.append(_NON_CAMERA_ISOLATION_RULE)
    if "dialogue_words" in distinct_keys:
        sys_parts.append(
            "Duration limit: Playable shot duration strictly overrides and caps the writing style's word/sentence "
            "target for dialogue_words—keep spoken or sung lines short enough to deliver naturally within the shot's "
            "playable duration (roughly ~2.5 spoken words per second when duration is given)."
        )
    sys_parts.append("Per-field authoring guidance:\n" + "\n".join(field_guide_lines))
    sys_parts.append(
        "Consistency & clearing rules:\n"
        "- Make all fields in the block mutually consistent with the clip and user direction.\n"
        "- Populate only fields that genuinely serve the direction/scene; leave unneeded optional cues as empty string \"\".\n"
        "- Set any existing optional/clearable cue that conflicts with the new direction to \"\" so stale cues are cleared.\n"
        "- Never return \"\" for fields marked required; keep them populated.\n"
        "- For each field value, return plain text only—no markdown, no echoed cue prefix (such as 'Camera movement:'), "
        "no surrounding quotes, and no dialogue <d>/[Language] wrappers."
    )
    sys_parts.append(
        'Output contract: Return ONLY a single valid JSON object of the form {"fields": {<slot_key>: "<value>", ...}} '
        "using the exact slot keys listed in Target Block. No prose or explanations outside the JSON object."
    )
    system_prompt = "\n\n".join(sys_parts)

    sections: list[str] = []
    scope_desc = f"Shot {shot_number}" if scope == "shot" else ("All shots" if any(i["shot_number"] is not None for _, i in slot_entries) else "Clip-wide")
    target_lines = [
        f"- Block: {block_label} ({block_key})",
        f"- Scope: {scope_desc}",
        "- Target slots:",
    ]
    for slot_key, item in slot_entries:
        flags = ["optional/clearable" if item["clearable"] else "required"]
        if item["item_label"]:
            flags.append(f"item={item['item_label']}")
        dm = item.get("dialogue_meta")
        if isinstance(dm, dict) and item["field_key"] in ("dialogue_words", "dialogue_delivery"):
            sp = dm.get("speakers")
            if isinstance(sp, list) and sp:
                flags.append("speakers=" + ",".join(str(s) for s in sp if s))
            if dm.get("identity"):
                flags.append(f"identity={str(dm['identity']).strip()}")
            if dm.get("language"):
                flags.append(f"language={str(dm['language']).strip()}")
            if dm.get("voiceover"):
                flags.append("voiceover")
            elif dm.get("singing"):
                flags.append("singing")
        cur_val = item["current_value"].strip() or "(empty)"
        target_lines.append(f"  - {slot_key} ({item['label']}; {', '.join(flags)}): {cur_val}")
    sections.append("## Target Block\n" + "\n".join(target_lines))

    timing_lines = _format_timing_lines(ctx)
    if timing_lines:
        sections.append("## Clip & Shot Timing\n" + "\n".join(timing_lines))

    shared_prompt = str(ctx.get("shared_prompt") or "").strip()
    if shared_prompt:
        sections.append(f"## Shared Prompt\n{shared_prompt}")

    cast_lines = _format_cast_lines(ctx)
    if cast_lines:
        sections.append("## Assigned Cast\n" + "\n".join(cast_lines))

    if scope == "shot" and shot_number is not None:
        marker = f"<<< TARGET BLOCK: Shot {shot_number} — {block_label} >>>"
    elif scope_desc == "All shots":
        marker = f"<<< TARGET BLOCK: {block_label} (All shots) >>>"
    else:
        marker = f"<<< TARGET BLOCK: {block_label} >>>"
    prompt_body = str(ctx.get("prompt") or "")
    if not prompt_body.strip() and effective_spec is not None:
        prompt_body = prompt_spec_mod.compile_prompt_spec(effective_spec)
    marked_prompt = _insert_target_marker(prompt_body, marker, shot_number if scope == "shot" else None)
    sections.append(f"## Current Clip Prompt\n{marked_prompt}")

    if effective_spec is not None:
        chain_ctx = _format_structured_chain_context(
            effective_spec,
            shot_number=shot_number,
            block_key=block_key,
        )
        if chain_ctx:
            sections.append(chain_ctx)

    clean_feedback = feedback.strip()
    if clean_feedback:
        sections.append(f"## User Steering Feedback\n{clean_feedback}")

    if mode == "generate":
        if style == "short":
            task = f"Generate a cohesive, concise Short set of values for {block_label} ({scope_desc}) that fits this clip."
        elif style == "detailed":
            task = f"Generate a cohesive Detailed set of values for {block_label} ({scope_desc}) with concrete visible mechanics."
        else:
            task = f"Generate a cohesive Elaborate set of values for {block_label} ({scope_desc}) expanding into a strong, playable H3 setup."
        if clean_feedback:
            task += " Incorporate the user feedback."
    else:
        if style == "short":
            task = f"Enhance and align {block_label} ({scope_desc}) into a concise, consistent Short set of fields, clearing any conflicting optional cues."
        elif style == "detailed":
            task = f"Enhance and align {block_label} ({scope_desc}) into a Detailed, consistent set of fields with fuller concrete mechanics, clearing any conflicting optional cues."
        else:
            task = f"Enhance and expand {block_label} ({scope_desc}) into an Elaborate, physically coherent H3 setup, resolving contradictions and clearing conflicting optional cues."
        if clean_feedback:
            task += " Apply the user feedback."
    sections.append(f"## Task\n{task}")

    return system_prompt, "\n\n".join(sections), slot_entries, response_format


def clean_block_output(
    raw: str,
    slot_entries: list[tuple[str, dict]],
    *,
    mode: str,
    structured: bool = False,
) -> dict[str, str]:
    """Parse JSON block reply, sanitize each field via clean_field_output, and enforce clearable rules."""
    try:
        parsed = h3_prompt_ir.parse_json(str(raw or ""))
    except ValueError as err:
        raise FieldAssistError("The AI did not return a valid JSON block response. Try again.") from err

    if not isinstance(parsed, dict):
        raise FieldAssistError("The AI did not return a valid JSON block response. Try again.")

    if isinstance(parsed.get("fields"), dict):
        raw_map = parsed["fields"]
    else:
        raw_map = parsed

    known_slots = {slot_key for slot_key, _ in slot_entries}
    matched_keys = [k for k in raw_map.keys() if k in known_slots]
    if not matched_keys:
        raise FieldAssistError(NO_BLOCK_CHANGES_MESSAGE)

    result: dict[str, str] = {}
    any_non_empty = False
    any_changed = False

    for slot_key, item in slot_entries:
        fid = item["id"]
        current = item["current_value"]
        clearable = bool(item["clearable"]) and item["field_key"] not in NON_CLEARABLE_FIELDS

        if slot_key not in raw_map:
            cleaned = current
        else:
            raw_val = raw_map[slot_key]
            if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip()):
                cleaned = "" if clearable else current
            else:
                if isinstance(raw_val, (dict, list, bool)):
                    raise FieldAssistError(f"The AI returned an invalid value for '{slot_key}'. Try again.")
                text_val = str(raw_val)
                try:
                    cleaned = clean_field_output(
                        text_val,
                        item["field_key"],
                        item_index=item.get("item_index"),
                        item_label=item.get("item_label", ""),
                    )
                except FieldAssistError as err:
                    if str(err) == EMPTY_OUTPUT_MESSAGE:
                        cleaned = "" if clearable else current
                    else:
                        raise
                if structured or item.get("field_path"):
                    if item["field_key"] == "camera_speed" and cleaned.lower() in prompt_spec_mod.SPEED_ENUM:
                        cleaned = cleaned.lower()
                    elif item["field_key"] == "camera_amplitude" and cleaned.lower() in prompt_spec_mod.AMPLITUDE_ENUM:
                        cleaned = cleaned.lower()

        result[fid] = cleaned
        if cleaned.strip():
            any_non_empty = True
        if cleaned != current:
            any_changed = True

    if mode == "generate" and not any_non_empty:
        raise FieldAssistError(NO_BLOCK_CHANGES_MESSAGE)
    if mode == "enhance" and not any_changed:
        raise FieldAssistError(NO_BLOCK_CHANGES_MESSAGE)
    return result


async def assist_block(body: dict, *, comfy=None) -> dict:
    """Validate block assist request, guard concurrency, invoke story_backend.generate_text, and return cleaned field map."""
    if not isinstance(body, dict):
        raise ValueError("The block assist request is not a JSON object.")

    block_key = body.get("block_key")
    if not isinstance(block_key, str) or block_key not in BLOCK_INSTRUCTIONS:
        raise ValueError(f"Unknown prompt block '{block_key}'.")

    scope = body.get("scope")
    if scope not in ("shot", "tab"):
        raise ValueError("scope must be 'shot' or 'tab'.")

    shot_number = _validate_positive_int(body.get("shot_number"), "shot_number")
    if scope == "shot" and shot_number is None:
        raise ValueError("shot_number is required when scope is 'shot'.")

    mode = body.get("mode")
    if mode not in ("generate", "enhance"):
        raise ValueError("mode must be 'generate' or 'enhance'.")

    raw_style = body.get("style", DEFAULT_WRITING_STYLE)
    if raw_style is None:
        style = DEFAULT_WRITING_STYLE
    elif isinstance(raw_style, str) and raw_style in WRITING_STYLES:
        style = raw_style
    else:
        raise ValueError("style must be 'short', 'detailed', or 'elaborate'.")

    raw_feedback = body.get("feedback", "")
    if raw_feedback is None:
        feedback = ""
    elif isinstance(raw_feedback, str):
        feedback = raw_feedback.strip()[:MAX_FEEDBACK_CHARS]
    else:
        raise ValueError("feedback must be a string.")

    raw_attempt = body.get("attempt", 0)
    if raw_attempt is None:
        attempt = 0
    elif isinstance(raw_attempt, bool) or not isinstance(raw_attempt, int) or raw_attempt < 0:
        raise ValueError("attempt must be a non-negative integer.")
    else:
        attempt = raw_attempt

    fields = _normalize_block_fields(body.get("fields"))
    if mode == "enhance" and not any(item["current_value"].strip() for item in fields):
        raise ValueError("At least one field must have a current_value when mode is 'enhance'.")

    raw_spec = body.get("prompt_spec")
    if raw_spec is not None and not isinstance(raw_spec, dict):
        raise ValueError("prompt_spec must be a JSON object.")

    context = body.get("context")
    if context is None and (raw_spec is not None or any(item.get("field_path") for item in fields)):
        context = {}
    if not isinstance(context, dict):
        raise ValueError("context must be a JSON object.")
    if "prompt" in context and context["prompt"] is not None and not isinstance(context["prompt"], str):
        raise ValueError("context.prompt must be a string.")
    if raw_spec is None and isinstance(context.get("prompt_spec"), dict):
        raw_spec = context["prompt_spec"]

    if story_writer.WRITER_JOBS.busy() or FIELD_ASSIST_LOCK.locked():
        raise FieldAssistBusyError(BUSY_MESSAGE)

    timeline_id = body.get("timeline_id")
    snapshot = await asyncio.to_thread(story_writer._resolve_snapshot_from_body, body)
    effective_settings = await asyncio.to_thread(story_backend.load_ai_settings)
    backend = story_backend.resolve_backend(snapshot, timeline_id, effective_settings)

    system_prompt, user_prompt, slot_entries, response_format = build_block_prompts(
        block_key,
        scope,
        mode,
        fields,
        style=style,
        feedback=feedback,
        shot_number=shot_number,
        context=context,
        prompt_spec=raw_spec,
    )
    min_max_length = min(4096, max(1536, 1024 + 128 * len(fields)))

    # Re-check immediately before lock acquisition (no awaits in between) so we never queue.
    if story_writer.WRITER_JOBS.busy() or FIELD_ASSIST_LOCK.locked():
        raise FieldAssistBusyError(BUSY_MESSAGE)

    async with FIELD_ASSIST_LOCK:
        try:
            raw = await story_backend.generate_text(
                system_prompt,
                user_prompt,
                images=(),
                snapshot=snapshot,
                timeline_id=timeline_id,
                settings=effective_settings,
                comfy=comfy,
                job=None,
                response_format=response_format,
                min_max_length=min_max_length,
                seed_offset=attempt,
                require_vision=False,
                chunk_media=None,
            )
        except llm.ChatError as err:
            scrubbed = llm.scrub(str(err), _safe_key_for(effective_settings))
            raise FieldAssistError(f"Could not generate suggestion: {scrubbed}") from err
        except (OSError, RuntimeError) as err:
            scrubbed = llm.scrub(str(err), _safe_key_for(effective_settings))
            raise FieldAssistError(f"Could not generate suggestion: {scrubbed}") from err
        except ValueError as err:
            if backend == "comfy_node":
                scrubbed = llm.scrub(str(err), _safe_key_for(effective_settings))
                raise FieldAssistError(f"Could not generate suggestion: {scrubbed}") from err
            raise

    is_structured_block = raw_spec is not None or any(item.get("field_path") for item in fields)
    cleaned = clean_block_output(raw, slot_entries, mode=mode, structured=is_structured_block)
    return {"ok": True, "fields": cleaned, "backend": backend}
