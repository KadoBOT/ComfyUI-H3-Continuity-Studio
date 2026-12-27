"""Pure bridge prompt compilation and mode/frame helpers.

Extracted from ``bridges.py`` so ``replacement.py`` can compile bridge prompts
without creating a cycle with ``bridges.py``.
"""

import re

from . import prompt_spec, timing
from .timeline_core import prompts as prompt_rules

SEAM_MODE_CUES = {
    "auto": "",
    "motion_blur": (
        "Use brief kinetic motion blur at the peak of the camera movement so differing background and foreground "
        "elements sweep cleanly out and in."
    ),
    "rack_focus": (
        "Briefly rack focus into a soft optical defocus through the midpoint of the move, then sharpen cleanly onto "
        "Picture 2."
    ),
    "foreground_pass": (
        "Pass briefly behind a natural foreground silhouette or architectural edge at the midpoint to motivate a "
        "clean visual wipe into Picture 2."
    ),
}

EDIT_SEAM_MODE_CUES = {
    "auto": "",
    "motion_blur": SEAM_MODE_CUES["motion_blur"],
    "rack_focus": (
        "Briefly rack focus into a soft optical defocus through the midpoint of the move, then sharpen cleanly onto "
        "the incoming shot."
    ),
    "foreground_pass": (
        "Pass briefly behind a natural foreground silhouette or architectural edge at the midpoint to motivate a "
        "clean visual wipe into the incoming shot."
    ),
}

_FL2VA_HEADER_MARKER = "aligns with the 0.00-second mark"
_EDIT_VIDEO_HEADER_MARKER = "shows the outgoing shot leading directly into"
_VIDEO_TAG_RE = re.compile(r"<Video \d+>\s*", re.IGNORECASE)


def bridge_mode(bridge) -> str:
    return bridge.get("mode", "insert")


def bridge_frames(bridge) -> int:
    if bridge_mode(bridge) in ("edit", "replace"):
        return int(bridge["left"]) + int(bridge["right"])
    return int(bridge["frames"])


def _strip_mentions(text: str, *, strip_video_tags: bool = False) -> str:
    part = (text or "").strip()
    if not part:
        return ""
    slots = [slot for _, slot in prompt_rules.mentions(part)]
    cleaned = prompt_rules.without_disabled_refs(part, slots).strip()
    if strip_video_tags:
        cleaned = _VIDEO_TAG_RE.sub("", cleaned).strip()
    return cleaned


def _camera_clause(camera) -> str:
    if not isinstance(camera, dict):
        return ""
    movement = str(camera.get("movement") or "").strip()
    if not movement:
        return ""
    direction = str(camera.get("direction") or "").strip()
    speed = str(camera.get("speed") or "").strip()
    amplitude = str(camera.get("amplitude") or "").strip()
    sec_move = str(camera.get("secondary_movement") or "").strip()
    sec_dir = str(camera.get("secondary_direction") or "").strip()

    sec_lc = sec_move.lower()
    if not sec_move or sec_lc in prompt_spec.STATIC_MOVEMENTS or movement.lower() in prompt_spec.STATIC_MOVEMENTS:
        sec_move, sec_dir, sec_lc = "", "", ""

    # Feel-as-Primary + Spatial/Optical-as-Secondary auto-canonicalization (matches prompt_spec Rule 4)
    if sec_move and movement.lower() in prompt_spec.FEEL_MOVEMENTS and sec_lc not in prompt_spec.FEEL_MOVEMENTS:
        movement, direction, sec_move, sec_dir = sec_move, sec_dir, movement, direction
        sec_lc = sec_move.lower()

    mods = []
    if speed and speed != "normal":
        mods.append(speed)
    if amplitude and amplitude != "normal":
        mods.append(f"{amplitude}-amplitude")
    move_desc = movement.lower()
    if direction:
        dir_low = direction.lower()
        if move_desc in dir_low:
            move_desc = dir_low
        elif dir_low not in move_desc:
            move_desc = f"{move_desc} moving {dir_low}"
    prefix = ", ".join(mods)
    phrase = f"{prefix} {move_desc}".strip() if prefix else move_desc
    article = "an" if phrase[:1] in "aeiou" else "a"

    if not sec_move:
        return f"Execute {article} {phrase} across the transition."

    sec_dir_low = prompt_spec.strip_end_punct(sec_dir).lower() if sec_dir else ""
    if sec_lc in prompt_spec.FEEL_MOVEMENTS:
        participle = prompt_spec.CAMERA_PARTICIPLE_MAP.get(sec_lc, f"with {sec_lc}")
        feel_body = participle[5:] if participle.startswith("with ") else participle
        return f"Execute {article} {phrase} across the transition, with {sec_dir_low or feel_body}."

    sec_participle = prompt_spec.CAMERA_PARTICIPLE_MAP.get(sec_lc) or f"while adding {sec_lc}"
    if sec_dir_low:
        return f"Execute {article} {phrase} {sec_participle}, {sec_dir_low} across the transition."
    return f"Execute {article} {phrase} {sec_participle} across the transition."


def _join_many(*parts: str) -> str:
    result = ""
    for part in parts:
        if part and part.strip():
            result = prompt_rules.join_prompts(result, part) if result else part.strip()
    return result


def compile_bridge_prompt(timeline, bridge) -> str:
    """Compile the ready-to-render H3 prompt for `insert`, `flf2va`, or `edit` bridges.

    Preserves exact legacy output for `mode == 'insert'` without `camera` so existing saved bridges stay valid.
    """
    mode = bridge_mode(bridge)
    camera = bridge.get("camera")
    if mode == "insert" and not camera:
        parts = [part.strip() for part in (timeline.prompt, bridge["prompt"])]
        slots = [slot for part in parts for _, slot in prompt_rules.mentions(part)]
        return prompt_rules.join_prompts(*(prompt_rules.without_disabled_refs(part, slots) for part in parts))

    if mode == "insert":
        shared = _strip_mentions(timeline.prompt)
        user_text = _strip_mentions(bridge.get("prompt") or "")
        cam = _camera_clause(camera)
        return _join_many(shared, cam, user_text)

    # FLF2VA insert & Ref2VA zero-time video edit
    shared = _strip_mentions(timeline.prompt, strip_video_tags=True)
    user_text = _strip_mentions(bridge.get("prompt") or "", strip_video_tags=True)
    cam = _camera_clause(camera)
    seam_mode = bridge.get("seam_mode", "auto")
    seam_cues = EDIT_SEAM_MODE_CUES if mode == "edit" else SEAM_MODE_CUES
    seam_cue = seam_cues.get(seam_mode, "")
    if seam_cue and user_text and seam_cue.lower() in user_text.lower():
        seam_cue = ""

    # Require at least one directive (shared timeline prompt, user bridge text, camera move, or non-auto seam cue)
    if not shared and not user_text and not cam and not seam_cue:
        return ""

    parts = []
    if mode == "edit":
        header = (
            "subject_definitions:\n"
            "<Video 1> shows the outgoing shot leading directly into the start of the camera transition.\n"
            "<Video 2> shows the incoming shot immediately following the end of the camera transition.\n\n"
            "Generate one continuous, unbroken single-take camera shot that begins directly from the exact "
            "framing, lighting, character appearance, and visual style of <Video 1> and moves smoothly in one "
            "uninterrupted physical camera motion directly into the exact framing, lighting, and visual style "
            "of <Video 2>, with zero hard cuts or abrupt scene switches."
        )
        if _EDIT_VIDEO_HEADER_MARKER not in user_text.lower():
            parts.append(header)
    else:
        n_frames = bridge_frames(bridge)
        duration = (n_frames + 2) / timing.FPS
        header = (
            f"How the reference pictures align with the target video — "
            f"Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; "
            f"Picture 2 (from Shot 1) aligns with the {duration:.2f}-second mark of the target video."
        )
        if _FL2VA_HEADER_MARKER not in user_text.lower():
            parts.append(header)
    for part in (shared, user_text, cam, seam_cue):
        if part:
            parts.append(part)
    return _join_many(*parts)


def prompt(timeline, bridge):
    """The prompt H3 gets for `bridge`."""
    return compile_bridge_prompt(timeline, bridge)
