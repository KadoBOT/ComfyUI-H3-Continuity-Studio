"""Single-field MiniMax H3 prompt AI assist: 44-field catalog, context/prompt assembly, sanitizer, and locked runner."""

import asyncio
import re

from . import llm, prompt_guidance, story_backend, story_keys, story_writer

FIELD_ASSIST_LOCK = asyncio.Lock()
MAX_FEEDBACK_CHARS = 2000
BUSY_MESSAGE = "Another AI prompt request is already running. Wait or cancel it first."
EMPTY_OUTPUT_MESSAGE = "The AI returned an empty suggestion. Try again."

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
        ("Wide shot", "Medium shot", "Close-up", "Extreme close-up"),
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
        (
            "Zoom In",
            "Zoom Out",
            "Push In",
            "Pull Out",
            "Pan Left",
            "Pan Right",
            "Truck Left",
            "Truck Right",
            "Tilt Up",
            "Tilt Down",
            "Pedestal Up",
            "Pedestal Down",
            "Arc Shot",
            "Tracking Shot",
            "Static Shot",
            "Shake Slightly",
            "Shake Strongly",
            "POV",
            "Roll Clockwise",
            "Roll Counterclockwise",
            "Orbit",
            "Swoop",
            "Whip-pan",
            "Dive",
            "Barrel roll",
            "Handheld",
        ),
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
        ("Wide", "Medium", "Close-up", "Extreme close-up"),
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
}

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
    entry = FIELD_INSTRUCTIONS[field_key]
    prefix = entry.get("prefix")
    if prefix and " N" in prefix:
        return prefix.replace(" N", f" {item_index}" if item_index is not None else "", 1)
    if field_key == "action" and item_index is not None:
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
) -> tuple[str, str]:
    """Assemble (system_prompt, user_prompt) for generating or enhancing one H3 prompt field."""
    if not isinstance(field_key, str) or field_key not in FIELD_INSTRUCTIONS:
        raise ValueError(f"Unknown prompt field '{field_key}'.")
    if mode not in ("generate", "enhance"):
        raise ValueError("mode must be 'generate' or 'enhance'.")
    if not isinstance(style, str) or style not in WRITING_STYLES:
        raise ValueError("style must be 'short', 'detailed', or 'elaborate'.")

    entry = FIELD_INSTRUCTIONS[field_key]
    scale = entry["scale"]
    label = _display_label(field_key, item_index)
    ctx = context if isinstance(context, dict) else {}
    h3_rules = COMPACT_H3_RULES if style == "short" else prompt_guidance.H3_WRITING_RULES

    sys_parts = [
        "You are a concise MiniMax H3 single-field prompt assistant.",
        "Follow these core H3 authoring rules:\n" + h3_rules,
        f"Target field: {label} ({field_key})\nField guidance: {entry['guidance']}",
        f"Writing style: {_STYLE_TITLES[style]}\n{STYLE_SCALE_GUIDANCE[style][scale]}",
    ]
    if field_key == "dialogue_words":
        sys_parts.append(
            "Duration limit: Playable shot duration strictly overrides and caps the writing style's word/sentence "
            "target—keep the spoken or sung line short enough to deliver naturally within the shot's playable duration "
            "(roughly ~2.5 spoken words per second when duration is given)."
        )
    if field_key == "action" and item_index is not None:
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

    target_lines = [f"- Field: {label} ({field_key})"]
    if shot_number is not None:
        target_lines.append(f"- Shot: Shot {shot_number}")
    if item_index is not None:
        target_lines.append(f"- Item index: {item_index}")
    if item_label:
        target_lines.append(f"- Item: {item_label}")
    dialogue_meta = ctx.get("dialogue_meta")
    if isinstance(dialogue_meta, dict) and field_key in ("dialogue_words", "dialogue_delivery"):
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

    if shot_number is not None:
        marker = f"<<< TARGET: Shot {shot_number} — {label} >>>"
    elif item_label:
        marker = f"<<< TARGET: {label} ({item_label}) >>>"
    else:
        marker = f"<<< TARGET: {label} >>>"
    prompt_body = str(ctx.get("prompt") or "")
    marked_prompt = _insert_target_marker(prompt_body, marker, shot_number)
    sections.append(f"## Current Clip Prompt\n{marked_prompt}")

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
    entry = FIELD_INSTRUCTIONS.get(field_key, {})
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

    if field_key == "shot_description":
        patterns.append(_SHOT_DESC_PREFIX_RE)
    elif field_key == "subject_description":
        if item_label:
            patterns.append(re.compile(rf"^{re.escape(item_label)}\s+(?:is\s+|description\s*:\s*)", re.IGNORECASE))
        patterns.append(_SUBJECT_PREFIX_RE)
    elif field_key == "overall_soundscape":
        patterns.append(re.compile(r"^(?:overall_soundscape|overall\s+soundscape|soundscape)\s*:\s*", re.IGNORECASE))
    elif field_key == "non_diegetic_music":
        patterns.append(re.compile(r"^(?:non_diegetic_music|non-diegetic\s+music|background\s+music|music)\s*:\s*", re.IGNORECASE))
    elif field_key == "retention_details":
        if item_label:
            patterns.append(re.compile(rf"^{re.escape(item_label)}(?:\s*\([^)]*\))?\s*:\s*[^\n]*?\s*-\s*", re.IGNORECASE))
        patterns.append(re.compile(r"^(?:retention\s+details?|details?)\s*:\s*", re.IGNORECASE))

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
    entry = FIELD_INSTRUCTIONS.get(field_key, {})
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

    field_key = body.get("field_key")
    if not isinstance(field_key, str) or field_key not in FIELD_INSTRUCTIONS:
        raise ValueError(f"Unknown prompt field '{field_key}'.")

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
    item_index = _validate_positive_int(body.get("item_index"), "item_index")

    raw_item_label = body.get("item_label", "")
    if raw_item_label is None:
        item_label = ""
    elif isinstance(raw_item_label, str):
        item_label = raw_item_label.strip()
    else:
        raise ValueError("item_label must be a string.")

    context = body.get("context")
    if not isinstance(context, dict):
        raise ValueError("context must be a JSON object.")
    if "prompt" in context and context["prompt"] is not None and not isinstance(context["prompt"], str):
        raise ValueError("context.prompt must be a string.")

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
    return {"ok": True, "text": cleaned, "backend": backend}
