"""Bridges: generated transition frames on a cut between two rendered boxes.

Supports three unified modes stored in `manifest["bridges"]` keyed by `before` box id:
- `insert`: T2VA latent-carry + freeze insertion bridge (`12`, `29`, or `46` frames).
- `flf2va`: FLF2VA endpoint-driven insertion bridge (`10..120`, presets `20/37/54/71/88`) trimmed 1f per end.
- `edit`: Zero-time in-place Ref2VA replace bridge (`left + right` in `10..120`, presets `12/29/46/63/80/97/114`
  on `17k + 12`). On `17k + 12` spans with `>= 5` surviving frames per side, freezes `5f` (`2` tokens) of
  surviving Clip A/B latents at each end (`noise_mask = 0.0`, zero `AddGuide`) plus `<Video 1>`/`<Video 2>`
  `5f` references so H3 generates a sharp uninterrupted camera move without `minimax_keyframes` blur collapse
  (`5 + N + 5 = 17k + 5`). Off-grid spans or `< 5f` surviving edges fall back cleanly to `2x5f` Ref2VA + outer
  `AddGuide` anchors trimmed 1f/end."""

import hashlib
import math
import os
import re
from dataclasses import dataclass, field

from . import prompt_spec, store, timing
from . import timeline as rules

EDGE_WINDOW = int(timing.CONTEXT_OPTIONS[-1])
EDIT_REF_FRAMES = 5    # minimal 2-token (17k+5) cut-free surviving clip per side for Ref2VA edit bridges
EDIT_CARRY_FRAMES = 5  # 2-token zero-VAE prefix/suffix latent carry per side for 17k+12 edit bridges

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


@dataclass
class State:
    bridge: dict
    index: int
    status: str
    note: str = ""
    entry: dict | None = None
    edited_edges: bool = False
    edge_stale: bool = False
    dialogue_warnings: list = field(default_factory=list)
    rendered: bool = False


def canon_floor(frames):
    """The longest 17k+5 length within `frames`, or None below 5."""
    return None if frames < 5 else rules.GRID * ((frames - 5) // rules.GRID) + 5


def flf2va_generated_frames(target_frames: int) -> int:
    """Minimum 17k+5 H3 run length >= MIN_FRESH_FRAMES that fits `target_frames + 2` endpoint frames."""
    needed = int(target_frames) + 2
    return max(rules.MIN_FRESH_FRAMES, rules.GRID * math.ceil(max(0, needed - 5) / rules.GRID) + 5)


def can_use_edit_latent_carry(target_frames: int, before_surviving: int, after_surviving: int) -> bool:
    """True when an `edit` bridge sits natively on `5 + (17k + 12) + 5 = 17(k+1) + 5` with >=5f surviving per side."""
    n = int(target_frames)
    return (
        n >= 12
        and (n - 12) % rules.GRID == 0
        and int(before_surviving) >= EDIT_CARRY_FRAMES
        and int(after_surviving) >= EDIT_CARRY_FRAMES
    )


@dataclass(frozen=True)
class EditSurvivingBounds:
    left_taken_a: int
    right_taken_b: int
    a_min: int
    a_max: int
    b_min: int
    b_max: int
    before_surviving: int
    after_surviving: int


def edit_surviving_bounds(timeline, bridge) -> EditSurvivingBounds | None:
    """True surviving visible-frame bounds `[a_min, a_max]` / `[b_min, b_max]` for an `edit` bridge
    after subtracting active neighboring `edit` bridge margins (`left_taken_a`, `right_taken_b`)."""
    if bridge_mode(bridge) != "edit":
        return None
    index = position(timeline, bridge)
    prev_idx = rules.previous_index(timeline, index)
    if prev_idx is None:
        return None
    v_a = rules.visible_frames(timeline, prev_idx)
    v_b = rules.visible_frames(timeline, index)
    left, right = int(bridge["left"]), int(bridge["right"])
    left_taken_a, _ = adjacent_edit_margins(timeline, prev_idx, exclude_before=bridge["before"])
    _, right_taken_b = adjacent_edit_margins(timeline, index, exclude_before=bridge["before"])
    a_min = left_taken_a
    a_max = v_a - left - 1
    b_min = right
    b_max = v_b - right_taken_b - 1
    return EditSurvivingBounds(
        left_taken_a=left_taken_a,
        right_taken_b=right_taken_b,
        a_min=a_min,
        a_max=a_max,
        b_min=b_min,
        b_max=b_max,
        before_surviving=max(0, a_max - a_min + 1),
        after_surviving=max(0, b_max - b_min + 1),
    )


def edit_carry_enabled(timeline, bridge) -> bool:
    """Whether `bridge` uses zero-VAE 5f prefix/suffix latent carry (no AddGuide) on `timeline`."""
    bounds = edit_surviving_bounds(timeline, bridge)
    if bounds is None:
        return False
    return can_use_edit_latent_carry(bridge_frames(bridge), bounds.before_surviving, bounds.after_surviving)


def edit_generated_frames(timeline, bridge) -> tuple[int, int, int]:
    """`(carried, frozen, generated)` for an `edit` bridge (`5, 5, N+10` with latent carry; `0, 0, flf2va_gen` fallback)."""
    target = bridge_frames(bridge)
    if edit_carry_enabled(timeline, bridge):
        return EDIT_CARRY_FRAMES, EDIT_CARRY_FRAMES, target + 2 * EDIT_CARRY_FRAMES
    return 0, 0, flf2va_generated_frames(target)


def bridge_mode(bridge) -> str:
    return bridge.get("mode", "insert")


def bridge_frames(bridge) -> int:
    if bridge_mode(bridge) in ("edit", "replace"):
        return int(bridge["left"]) + int(bridge["right"])
    return int(bridge["frames"])


def edge_window(bridge, side: str) -> int:
    mode = bridge_mode(bridge)
    if mode == "flf2va":
        return 1
    if mode == "edit":
        span = int(bridge["left"]) if side == "before" else int(bridge["right"])
        return max(EDGE_WINDOW, span + EDIT_REF_FRAMES)
    return EDGE_WINDOW


def stem(box_id):
    """The bridge's file stem. Sequence names never have `@`, and plain ids never have `_` or capitals, so no two
    stems, and no stem and full video, share a name or the start that moving a take matches, even ignoring case."""
    if re.fullmatch(r"[a-z0-9]{1,40}", box_id):
        return f"bridge@{box_id}"
    return "bridge@_" + hashlib.sha1(box_id.encode("utf-8")).hexdigest()[:12]


def position(timeline, bridge):
    """The index of the bridge's box, the one it leads into."""
    return next(index for index, box in enumerate(timeline.boxes) if box.id == bridge["before"])


def _strip_mentions(text: str, *, strip_video_tags: bool = False) -> str:
    part = (text or "").strip()
    if not part:
        return ""
    slots = [slot for _, slot in rules.mentions(part)]
    cleaned = rules.without_disabled_refs(part, slots).strip()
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
            result = rules.join_prompts(result, part) if result else part.strip()
    return result


def compile_bridge_prompt(timeline, bridge) -> str:
    """Compile the ready-to-render H3 prompt for `insert`, `flf2va`, or `edit` bridges.

    Preserves exact legacy output for `mode == 'insert'` without `camera` so existing saved bridges stay valid.
    """
    mode = bridge_mode(bridge)
    camera = bridge.get("camera")
    if mode == "insert" and not camera:
        parts = [part.strip() for part in (timeline.prompt, bridge["prompt"])]
        slots = [slot for part in parts for _, slot in rules.mentions(part)]
        return rules.join_prompts(*(rules.without_disabled_refs(part, slots) for part in parts))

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


def adjacent_edit_margins(timeline, clip_index: int, *, exclude_before: str | None = None) -> tuple[int, int]:
    """`(left_taken, right_taken)` frames consumed on `clip_index` by active (non-bypassed) `edit` bridges."""
    clip_id = timeline.boxes[clip_index].id
    left_taken = 0
    right_taken = 0
    for other in timeline.bridges:
        if other.get("mode", "insert") != "edit" or other.get("bypass") is True:
            continue
        if exclude_before is not None and other["before"] == exclude_before:
            continue
        other_idx = position(timeline, other)
        if other["before"] == clip_id:
            left_taken = max(left_taken, int(other["right"]))
        prev_of_other = rules.previous_index(timeline, other_idx)
        if prev_of_other == clip_index:
            right_taken = max(right_taken, int(other["left"]))
    return left_taken, right_taken


def _active_bridge_before(timeline, box_id: str, *, exclude_before: str | None = None):
    for other in timeline.bridges:
        if other.get("bypass") is True:
            continue
        if exclude_before is not None and other["before"] == exclude_before:
            continue
        if other["before"] == box_id:
            return other
    return None


def _active_bridge_after(timeline, clip_index: int, *, exclude_before: str | None = None):
    for other in timeline.bridges:
        if other.get("bypass") is True:
            continue
        if exclude_before is not None and other["before"] == exclude_before:
            continue
        other_idx = position(timeline, other)
        if rules.previous_index(timeline, other_idx) == clip_index:
            return other
    return None


def dialogue_warnings(timeline, bridge) -> list[dict]:
    """Non-blocking warnings when on_screen/unknown dialogue cues overlap an `edit` bridge window."""
    if bridge_mode(bridge) != "edit":
        return []
    from . import dialogue
    if not dialogue.cues(timeline):
        return []
    index = position(timeline, bridge)
    cut_frame = round(rules.box_start(timeline, index) * timing.FPS)
    win_start = cut_frame - int(bridge["left"])
    win_end = cut_frame + int(bridge["right"])
    overlaps = False
    for item in dialogue.projected(timeline):
        if not item.get("placed"):
            continue
        for seg_start, seg_end, portrayal in item.get("segments", ()):
            if portrayal in ("on_screen", "unknown") and seg_start < win_end and seg_end > win_start:
                overlaps = True
                break
        if overlaps:
            break
    if not overlaps:
        return []
    if bridge.get("audio_mode", "keep_original") == "regenerate":
        return [{
            "kind": "dialogue_regenerate",
            "message": (
                "Dialogue cue overlaps edit window with Regenerate audio — "
                "switch to Keep original audio to preserve spoken words."
            ),
        }]
    return [{
        "kind": "dialogue_keep_original",
        "message": (
            "On-screen dialogue in edit window — original audio is kept and pinned during generation; "
            "inspect lip-sync."
        ),
    }]


def pinned_audio_digest(timeline, bridge, manifest=None, *, pin_target_audio: bool = False) -> str | None:
    """Digest of the timeline audio track slice pinned during `edit` + `keep_original` sampling, or None.

    Non-None ONLY when Priority 1 (`pin_target_audio=True` lane) or Priority 2 (overlapping `locked: true`,
    `in_full_video: true` audio track) covers `[cut - left, cut + right)`. Non-locked BGM returns None so
    swapping BGM never invalidates visual bridges.
    """
    if bridge_mode(bridge) != "edit" or bridge.get("audio_mode", "keep_original") != "keep_original":
        return None
    if not timeline.audio_clips:
        return None
    from . import audio_windows, reference_replacements
    index = position(timeline, bridge)
    cut_frame = round(rules.box_start(timeline, index) * timing.FPS)
    left, right = int(bridge["left"]), int(bridge["right"])
    carried, _, gen_frames = edit_generated_frames(timeline, bridge)
    lead = carried if carried > 0 else 1
    win_start = (cut_frame - left) / timing.FPS
    win_end = (cut_frame + right) / timing.FPS
    run_start = (cut_frame - left - lead) / timing.FPS
    run_end = (cut_frame - left - lead + gen_frames) / timing.FPS
    spans = rules.audio_box_spans(timeline)

    def _clip_windows(clip_item):
        if "box_windows" in clip_item:
            return audio_windows.resolve(clip_item, spans)
        return [{"start": clip_item["start"], "source_start": clip_item["source_start"], "duration": clip_item["duration"]}]

    def _overlaps(windows):
        return any(w["start"] < win_end - 1e-6 and (w["start"] + w["duration"]) > win_start + 1e-6 for w in windows)

    enabled = [
        clip_item
        for clip_item in sorted(timeline.audio_clips, key=lambda c: rules.slot_number(c["slot"]))
        if clip_item["slot"] not in timeline.disabled_refs
        and not any(ref["slot"] == clip_item["slot"] and ref.get("strength", 1) > 0 for ref in timeline.refmods)
    ]

    priority = None
    matched = []
    if pin_target_audio:
        for clip_item in enabled:
            wins = _clip_windows(clip_item)
            if _overlaps(wins):
                priority = 1
                matched = [(clip_item, wins)]
                break
    if not matched:
        for clip_item in enabled:
            if clip_item.get("locked") is True and clip_item.get("in_full_video") is True:
                wins = _clip_windows(clip_item)
                if _overlaps(wins):
                    priority = 2
                    matched.append((clip_item, wins))
    if not matched:
        return None

    snapshots = (manifest or {}).get("reference_audio") or {}
    payload_clips = []
    for clip_item, wins in matched:
        slot = clip_item["slot"]
        file_ref = reference_replacements.file_for(timeline, slot)
        file_stamp = None
        if file_ref is not None:
            try:
                from . import audio_tracks
                path = audio_tracks.file_path(file_ref)
                st = os.stat(path)
                file_stamp = [st.st_mtime_ns, st.st_size]
            except (ValueError, OSError):
                file_stamp = None
        payload_clips.append({
            "slot": slot,
            "file": file_ref,
            "file_stamp": file_stamp,
            "snapshot": (snapshots.get(slot) or {}).get("digest") if file_ref is None else None,
            "windows": wins,
            "placement": (clip_item.get("box_windows") or {}).get("placement"),
        })
    return rules._digest({
        "priority": priority,
        "run": [round(run_start, 6), round(run_end, 6)],
        "clips": payload_clips,
    })


def problem(timeline, bridge):
    """Why the bridge can't render whatever is saved, or ""."""
    index = position(timeline, bridge)
    prev_idx = rules.previous_index(timeline, index)
    if prev_idx is None:
        return f"the bridge before box {index + 1} has no box before it"
    mode = bridge_mode(bridge)
    before_vis = rules.visible_frames(timeline, prev_idx)
    after_vis = rules.visible_frames(timeline, index)
    left_taken_a, _ = adjacent_edit_margins(timeline, prev_idx, exclude_before=bridge["before"])
    _, right_taken_b = adjacent_edit_margins(timeline, index, exclude_before=bridge["before"])

    if mode == "insert":
        if before_vis < 5:
            return (f"box {prev_idx + 1} plays only {before_vis} visible frame{'' if before_vis == 1 else 's'}; "
                    f"the bridge before box {index + 1} needs at least 5 frames before the cut")
        if before_vis - left_taken_a < 5:
            return (f"box {prev_idx + 1} leaves only {before_vis - left_taken_a} unreplaced frames after its leading "
                    f"edit bridge; the insert bridge before box {index + 1} needs at least 5 surviving frames")
        if after_vis < 5:
            return (f"box {index + 1} plays only {after_vis} visible frame{'' if after_vis == 1 else 's'}; "
                    f"the bridge before box {index + 1} needs at least 5 frames after the cut")
        if after_vis - right_taken_b < 5:
            return (f"box {index + 1} leaves only {after_vis - right_taken_b} unreplaced frames before its trailing "
                    f"edit bridge; the insert bridge before box {index + 1} needs at least 5 surviving frames")
    elif mode == "flf2va":
        if before_vis < 1:
            return f"box {prev_idx + 1} plays no visible frames; the FLF2VA bridge before box {index + 1} needs at least 1 frame"
        if before_vis - left_taken_a < 1:
            return (f"box {prev_idx + 1} has no surviving frame left after its leading edit bridge for the "
                    f"FLF2VA bridge before box {index + 1}")
        if after_vis < 1:
            return f"box {index + 1} plays no visible frames; the FLF2VA bridge before box {index + 1} needs at least 1 frame"
        if after_vis - right_taken_b < 1:
            return (f"box {index + 1} has no surviving frame left before its trailing edit bridge for the "
                    f"FLF2VA bridge before box {index + 1}")
    elif mode == "edit":
        left, right = int(bridge["left"]), int(bridge["right"])
        is_loop_tail = (index == rules.last_clip_index(timeline) and rules.is_loop_closing(timeline, index))
        min_after_surv = 2 if is_loop_tail else 1
        if before_vis - left < 1:
            return (f"box {prev_idx + 1} plays {before_vis} visible frames; replacing {left} frames before the cut "
                    "must leave at least 1 surviving frame")
        if after_vis - right < min_after_surv:
            if is_loop_tail:
                return (f"box {index + 1} loops to start and plays {after_vis} visible frames; replacing {right} frames "
                        "after the cut must leave at least 2 surviving frames for the loop wrap frame")
            return (f"box {index + 1} plays {after_vis} visible frames; replacing {right} frames after the cut "
                    "must leave at least 1 surviving frame")
        if left_taken_a and before_vis - left_taken_a - left < 1:
            return (f"edit bridges on both sides of box {prev_idx + 1} overlap; shorten left/right so at least 1 "
                    "frame of the clip survives between them")
        if right_taken_b and after_vis - right - right_taken_b < min_after_surv:
            return (f"edit bridges on both sides of box {index + 1} overlap; shorten left/right so at least "
                    f"{min_after_surv} frame{'' if min_after_surv == 1 else 's'} survive between them")
        prev_br = _active_bridge_before(timeline, timeline.boxes[prev_idx].id, exclude_before=bridge["before"])
        if prev_br is not None and bridge_mode(prev_br) == "insert" and before_vis - left < 5:
            return (f"box {prev_idx + 1} has an insert bridge before it and needs at least 5 surviving frames; "
                    f"replacing {left} frames leaves {before_vis - left}")
        next_br = _active_bridge_after(timeline, index, exclude_before=bridge["before"])
        if next_br is not None and bridge_mode(next_br) == "insert" and after_vis - right < 5:
            return (f"box {index + 1} has an insert bridge after it and needs at least 5 surviving frames; "
                    f"replacing {right} frames leaves {after_vis - right}")

    if not compile_bridge_prompt(timeline, bridge):
        return f"the bridge before box {index + 1} has no prompt"
    return ""


def layout(timeline, bridge):
    mode = bridge_mode(bridge)
    camera = bridge.get("camera")
    if mode == "insert" and not camera:
        return rules._digest({"prompt": prompt(timeline, bridge), "frames": bridge["frames"], "seed": bridge["seed"]})
    payload = {
        "mode": mode,
        "prompt": compile_bridge_prompt(timeline, bridge),
        "seed": bridge["seed"],
    }
    if mode == "edit":
        payload["left"] = int(bridge["left"])
        payload["right"] = int(bridge["right"])
        payload["seam_mode"] = bridge.get("seam_mode", "auto")
        payload["audio_mode"] = bridge.get("audio_mode", "keep_original")
        bounds = edit_surviving_bounds(timeline, bridge)
        if bounds is not None:
            if can_use_edit_latent_carry(bridge_frames(bridge), bounds.before_surviving, bounds.after_surviving):
                payload["carry"] = EDIT_CARRY_FRAMES
            ref_window = max(EDIT_CARRY_FRAMES, EDIT_REF_FRAMES)
            if bounds.left_taken_a > 0 and bounds.before_surviving < ref_window:
                payload["before_surviving"] = bounds.before_surviving
            if bounds.right_taken_b > 0 and bounds.after_surviving < ref_window:
                payload["after_surviving"] = bounds.after_surviving
    elif mode == "flf2va":
        payload["frames"] = int(bridge["frames"])
        payload["seam_mode"] = bridge.get("seam_mode", "auto")
    else:
        payload["frames"] = int(bridge["frames"])
    if camera:
        payload["camera"] = camera
    return rules._digest(payload)


def settings(width, height, context, carry_audio, *, audio_context_frames=0, trigger_words=""):
    """The node settings that change a bridge's render; None where they are unknown."""
    result = rules.box_settings(False, 't2va', width, height, context, carry_audio, None,
                                audio_context_frames=audio_context_frames, trigger_words=trigger_words)
    result.pop('ref_image_size')
    return result


def _source_settings(known, before):
    """A budget covering the bridge's entire bounded head is the default pin."""
    result = dict(known)
    budget, context = result.get('audio_context_frames', 0), result.get('context_frames')
    if budget is not None and context is not None:
        limit = min(context, before['frames']) if before is not None else context
        if budget >= limit:
            result.pop('audio_context_frames', None)
    return result


def _has_resolvable_footage(entry_dir, entry):
    if entry is None:
        return False
    if store.has_segment_latents(entry_dir, entry):
        return True
    video = entry.get("video")
    return bool(isinstance(video, dict) and video.get("file") and os.path.isfile(os.path.join(entry_dir, video["file"])))


def _resolve_side(folder, timeline, manifest, index, *, take_index=None):
    """Resolve `(entry_dir, entry)` for clip `index`'s bridge footage (native, `kept`/outdated, `source_take`, or `freeze`)."""
    from . import stacks
    resolved = stacks._resolve_base_entry(folder, timeline, manifest, index, take_index=take_index)
    if resolved is None:
        return None
    entry_dir, entry = resolved
    if not _has_resolvable_footage(entry_dir, entry):
        return None
    return entry_dir, entry


def _is_edited_side(folder, timeline, manifest, index, base_entry, *, take_index=None):
    from . import stacks
    if stacks.has_clip_edits(timeline, index):
        return True
    if rules.dropped_frames(timeline, index) > 0:
        return True
    clip_id = timeline.boxes[index].id
    if clip_id in timeline.layers and timeline.layers[clip_id]:
        return True
    if (
        manifest is not None
        and base_entry is not None
        and stacks._active_patches(folder, timeline, manifest, index, base_entry, take_index=take_index)
    ):
        return True
    return False


def edge_digest(folder, timeline, index, entry, side, manifest, *, window=EDGE_WINDOW, take_index=None):
    """Digest of clip `index`'s bridge-facing edge (`side` is `"before"` or `"after"`): backing take identity,
    visible frame span, freeze/source_take, layers, and any active patches touching the edge."""
    if side not in ("before", "after"):
        raise ValueError(f"bridge edge_digest side must be 'before' or 'after', got {side!r}")
    from . import layers as layers_mod, stacks
    if take_index is None and folder:
        take_index = stacks.TakeIndex(folder)
    has_pinned = (
        stacks._box_source_take(timeline, index) is not None
        or stacks._box_freeze(timeline, index) is not None
    )
    if has_pinned or entry is None:
        resolved = stacks._resolve_base_entry(folder, timeline, manifest, index, take_index=take_index)
    else:
        resolved = (folder, entry)
    base_dir, base_entry = resolved if resolved is not None else (folder, None)
    trim_in, trim_end, base_frames = stacks._box_trim(timeline, index)
    is_retimed = stacks._is_retimed(timeline, index)
    visible = rules.visible_frames(timeline, index) if is_retimed else max(0, trim_end - trim_in)
    win = max(1, int(window))
    if is_retimed:
        edge_start = trim_in
        edge_end = trim_end
    elif side == "before":
        edge_start = max(trim_in, trim_end - win)
        edge_end = trim_end
    else:
        edge_start = trim_in
        edge_end = min(trim_end, trim_in + win)
    base_lat_stamp = (
        store.latent_stamp(base_dir, base_entry)
        if (base_entry is not None and store.has_segment_latents(base_dir, base_entry))
        else None
    )
    base_video_stamp = None
    if base_lat_stamp is None and base_entry is not None and isinstance(base_entry.get("video"), dict) and base_entry["video"].get("file"):
        vpath = os.path.join(base_dir, base_entry["video"]["file"])
        if os.path.isfile(vpath):
            st = os.stat(vpath)
            base_video_stamp = [base_entry["video"]["file"], st.st_size, st.st_mtime_ns]
    active = (
        stacks._active_patches(folder, timeline, manifest, index, base_entry, take_index=take_index)
        if (manifest is not None and base_entry is not None)
        else []
    )
    edge_patches = []
    for p, _pdir, p_entry in active:
        if p["out_frame"] <= edge_start or p["in_frame"] >= edge_end:
            continue
        edge_patches.append(stacks.patch_digest_record(p, p_entry))
    clip_id = timeline.boxes[index].id
    layer_info = None
    if clip_id in timeline.layers and timeline.layers[clip_id]:
        sw = timeline.switches.get(clip_id)
        layer_takes = []
        for item in timeline.layers[clip_id]:
            l_entry = layers_mod.saved(manifest or {}, item["id"])
            layer_takes.append({
                "id": item["id"],
                "created": (l_entry or {}).get("created"),
                "stamp": (
                    store.latent_stamp(folder, l_entry)
                    if (l_entry is not None and store.has_segment_latents(folder, l_entry))
                    else None
                ),
            })
        layer_info = {"switch": sw, "takes": layer_takes}
    audio_source_take = stacks._box_audio_source_take(timeline, index)
    payload = {
        "side": side,
        "box": clip_id,
        "base_created": (base_entry or {}).get("created"),
        "base_stem": (base_entry or {}).get("stem"),
        "base_latent": base_lat_stamp,
        "base_video": base_video_stamp,
        "trim_in": int(trim_in),
        "trim_end": int(trim_end),
        "base_frames": int(base_frames),
        "visible": int(visible),
        "source_take": stacks._box_source_take(timeline, index),
        "freeze": stacks._box_freeze(timeline, index),
        "patches": edge_patches,
        "layers": layer_info,
    }
    if is_retimed:
        payload["speed"] = stacks._box_speed(timeline, index)
        payload["reverse"] = stacks._box_reverse(timeline, index)
        payload["audio_pitch_preserve"] = stacks._box_audio_pitch_preserve(timeline, index)
    if audio_source_take is not None:
        audio_pair = stacks._resolve_audio_base_entry(
            folder,
            timeline,
            manifest,
            index,
            base_pair=(base_dir, base_entry) if base_entry is not None else None,
            take_index=take_index,
        )
        audio_dir, audio_entry = audio_pair if audio_pair is not None else (folder, None)
        audio_lat_stamp = None
        if audio_entry is not None:
            try:
                audio_lat_stamp = store.latent_stamp(audio_dir, audio_entry)
            except OSError:
                audio_lat_stamp = None
        audio_video_stamp = None
        if (
            audio_lat_stamp is None
            and audio_entry is not None
            and isinstance(audio_entry.get("video"), dict)
            and audio_entry["video"].get("file")
        ):
            avpath = os.path.join(audio_dir, audio_entry["video"]["file"])
            if os.path.isfile(avpath):
                ast = os.stat(avpath)
                audio_video_stamp = [audio_entry["video"]["file"], ast.st_size, ast.st_mtime_ns]
        payload["audio_source_take"] = audio_source_take
        payload["audio_base"] = {
            "created": (audio_entry or {}).get("created"),
            "stem": (audio_entry or {}).get("stem"),
            "latent": audio_lat_stamp,
            "video": audio_video_stamp,
        }
    return rules._digest(payload)


def key(timeline, bridge, known, *, folder=None, manifest=None, pin_target_audio=False, take_index=None):
    """What a saved bridge must match: its layout, known node settings, endpoint edge digests, and optional pinned audio."""
    mode = bridge_mode(bridge)
    result = {
        "mode": mode,
        "layout": layout(timeline, bridge),
        "settings": {
            name: value
            for name, value in known.items()
            if name != "pin_target_audio" and (value is not None or name in ("audio_context_frames", "trigger_words"))
        },
    }
    if bridge.get("bypass") is True:
        result["bypass"] = True
    if mode == "edit":
        pad = pinned_audio_digest(timeline, bridge, manifest=manifest, pin_target_audio=pin_target_audio)
        if pad is not None:
            result["pinned_audio_digest"] = pad
    if folder is not None and manifest is not None:
        from . import stacks
        if take_index is None and folder:
            take_index = stacks.TakeIndex(folder)
        after_idx = position(timeline, bridge)
        before_idx = rules.previous_index(timeline, after_idx)
        if before_idx is not None:
            before_pair = _resolve_side(folder, timeline, manifest, before_idx, take_index=take_index)
            after_pair = _resolve_side(folder, timeline, manifest, after_idx, take_index=take_index)
            result["before_box"] = timeline.boxes[before_idx].id
            result["after_index"] = after_idx + 1
            if before_pair is not None:
                result["before_edge_digest"] = edge_digest(
                    folder, timeline, before_idx, before_pair[1], "before", manifest,
                    window=edge_window(bridge, "before"), take_index=take_index,
                )
                if (before_pair[0] != folder
                        or stacks._box_source_take(timeline, before_idx) is not None
                        or stacks._box_freeze(timeline, before_idx) is not None):
                    result["before_pinned"] = True
            if after_pair is not None:
                result["after_edge_digest"] = edge_digest(
                    folder, timeline, after_idx, after_pair[1], "after", manifest,
                    window=edge_window(bridge, "after"), take_index=take_index,
                )
                if (after_pair[0] != folder
                        or stacks._box_source_take(timeline, after_idx) is not None
                        or stacks._box_freeze(timeline, after_idx) is not None):
                    result["after_pinned"] = True
    return result


def splice(timeline, known, *, folder=None, manifest=None, pin_target_audio=False, take_index=None):
    """Every bridge's key by its box id, for H3 Save Segment (bypassed bridges stay in keys so takes are kept)."""
    if take_index is None and folder and manifest is not None and timeline.bridges:
        from . import stacks
        take_index = stacks.TakeIndex(folder)
    return {
        bridge["before"]: key(timeline, bridge, known, folder=folder, manifest=manifest,
                              pin_target_audio=pin_target_audio, take_index=take_index)
        for bridge in timeline.bridges
    }


def splicer(timeline, known, *, pin_target_audio=False):
    """Post-save `(folder, manifest) -> list[dict]` callback that recomputes bridge splice keys against the updated
    manifest and resolves `spliced(..., timeline=timeline)`."""
    def resolve(folder, manifest):
        take_index = None
        if folder and manifest is not None and timeline.bridges:
            from . import stacks
            take_index = stacks.TakeIndex(folder)
        keys = splice(timeline, known, folder=folder, manifest=manifest,
                      pin_target_audio=pin_target_audio, take_index=take_index)
        return spliced(folder, manifest, keys, timeline=timeline, take_index=take_index) if keys else []
    return resolve


def ends(context, before, after, *, before_frames=None, after_frames=None):
    """(C, E): frames carried from `before` and frozen from `after`, snapped down to 17k+5 >= 5."""
    b_avail = before["frames"] if before_frames is None else before_frames
    a_avail = after["frames"] if after_frames is None else after_frames
    b_floor = canon_floor(int(b_avail))
    a_floor = canon_floor(int(a_avail))
    if b_floor is None or a_floor is None:
        raise ValueError("bridge endpoints need at least 5 visible frames")
    return min(context, b_floor), min(context, a_floor)


def link(folder, entry, *, box_id=None):
    """The saved segment a bridge is rendered from: its box id and latent stamp, or None."""
    if entry is None:
        return None
    target_box = box_id if box_id is not None else (entry.get("timeline") or {}).get("box")
    if store.has_segment_latents(folder, entry):
        return {"box": target_box, "stamp": store.latent_stamp(folder, entry)}
    video = entry.get("video")
    if isinstance(video, dict) and video.get("file") and os.path.isfile(os.path.join(folder, video["file"])):
        return {"box": target_box, "created": entry.get("created")}
    return None


def record(folder, timeline, bridge, plan, before, after, known, manifest=None, *,
           before_index=None, after_index=None, before_dir=None, after_dir=None, used_edited_edge=False,
           trim_start_frames=0, pinned_audio_digest_value=None, pin_target_audio=False, take_index=None):
    """The `segment.timeline` metadata stored on a rendered bridge, including mode, trim_start_frames & edge digests."""
    if take_index is None and folder:
        from . import stacks
        take_index = stacks.TakeIndex(folder)
    after_idx = position(timeline, bridge) if after_index is None else after_index
    before_idx = rules.previous_index(timeline, after_idx) if before_index is None else before_index
    if manifest is None:
        manifest = store.load_manifest(folder) if folder and os.path.isdir(folder) else {"segments": [], "bridges": []}
    b_dir = before_dir or folder
    a_dir = after_dir or folder
    if timeline is not None and manifest is not None:
        from . import stacks
        if before_dir is None and before_idx is not None and (
            before is None
            or stacks._box_source_take(timeline, before_idx) is not None
            or stacks._box_freeze(timeline, before_idx) is not None
        ):
            pair = _resolve_side(folder, timeline, manifest, before_idx, take_index=take_index)
            if pair is not None:
                b_dir = pair[0]
                if before is None:
                    before = pair[1]
        if after_dir is None and after_idx is not None and (
            after is None
            or stacks._box_source_take(timeline, after_idx) is not None
            or stacks._box_freeze(timeline, after_idx) is not None
        ):
            pair = _resolve_side(folder, timeline, manifest, after_idx, take_index=take_index)
            if pair is not None:
                a_dir = pair[0]
                if after is None:
                    after = pair[1]
    before_box_id = timeline.boxes[before_idx].id
    after_box_id = timeline.boxes[after_idx].id
    mode = bridge_mode(bridge)
    played = bridge_frames(bridge)
    rec = {
        "bridge": bridge["before"],
        "mode": mode,
        "layout": plan.layout,
        "settings": plan.settings,
        "from": link(b_dir, before, box_id=before_box_id),
        "to": link(a_dir, after, box_id=after_box_id),
        "before_edge_digest": edge_digest(
            folder, timeline, before_idx, before, "before", manifest,
            window=edge_window(bridge, "before"), take_index=take_index,
        ),
        "after_edge_digest": edge_digest(
            folder, timeline, after_idx, after, "after", manifest,
            window=edge_window(bridge, "after"), take_index=take_index,
        ),
        "played": played,
        "splice": splice(timeline, known, folder=folder, manifest=manifest,
                         pin_target_audio=pin_target_audio, take_index=take_index),
        "seed": plan.box.seed,
    }
    if trim_start_frames:
        rec["trim_start_frames"] = int(trim_start_frames)
    if mode == "edit":
        rec["left"] = int(bridge["left"])
        rec["right"] = int(bridge["right"])
        rec["audio_mode"] = bridge.get("audio_mode", "keep_original")
        pad = (pinned_audio_digest_value if pinned_audio_digest_value is not None
               else pinned_audio_digest(timeline, bridge, manifest=manifest, pin_target_audio=pin_target_audio))
        if pad is not None:
            rec["pinned_audio_digest"] = pad
    if used_edited_edge:
        rec["edited_edge"] = True
    return rec


def saved(manifest, box_id):
    return next((entry for entry in manifest.get("bridges", []) if entry.get("box") == box_id), None)


def archive(folder, manifest, entry, now):
    """Moves saved bridge `entry` to takes/ and out of the manifest."""
    relative = store.move_take(folder, entry["stem"], now)
    manifest.setdefault("takes", []).append(
        {"bridge": entry["box"], "archived": now.isoformat(timespec="seconds"), "folder": relative})
    manifest["bridges"] = [other for other in manifest["bridges"] if other is not entry]


def keep(folder, manifest, ids, now):
    """Moves the saved bridges whose box isn't in `ids` to takes/; returns how many moved."""
    gone = [entry for entry in manifest.get("bridges", []) if entry["box"] not in ids]
    for entry in gone:
        archive(folder, manifest, entry, now)
    return len(gone)


def spliced(folder, manifest, keys, *, timeline=None, take_index=None):
    """The saved bridges the full video plays, in segment order: those whose box is in `keys`, not bypassed,
    between the two saved segments they were rendered from, and current."""
    if take_index is None and folder and timeline is not None:
        from . import stacks
        take_index = stacks.TakeIndex(folder)
    boxes = {(entry.get("timeline") or {}).get("box"): entry for entry in manifest["segments"]}
    by_before = {b["before"]: b for b in timeline.bridges} if timeline is not None else {}
    found = []
    for entry in manifest.get("bridges", []):
        if entry["box"] not in keys:
            continue
        wanted = keys[entry["box"]]
        if wanted.get("bypass"):
            continue
        br_spec = by_before.get(entry["box"])
        if br_spec is not None and br_spec.get("bypass") is True:
            continue
        after_idx = before_idx = None
        before_dir = after_dir = folder
        if timeline is not None:
            after_idx = next((i for i, b in enumerate(timeline.boxes) if b.id == entry["box"]), None)
            before_idx = rules.previous_index(timeline, after_idx) if after_idx is not None else None
            before_pair = _resolve_side(folder, timeline, manifest, before_idx, take_index=take_index) if before_idx is not None else None
            after_pair = _resolve_side(folder, timeline, manifest, after_idx, take_index=take_index) if after_idx is not None else None
            if before_pair is None or after_pair is None:
                continue
            before_dir, before = before_pair
            after_dir, after = after_pair
            order = (after_idx + 1) if after_idx is not None else 0
        else:
            after = None if wanted.get("after_pinned") else boxes.get(entry["box"])
            from_box = (entry.get("timeline") or {}).get("from", {}).get("box") or wanted.get("before_box")
            before = None if wanted.get("before_pinned") else (boxes.get(from_box) if from_box else None)
            order = after["index"] if after is not None else wanted.get("after_index", 0)
            if before is None and not (wanted.get("before_edge_digest") and (entry.get("timeline") or {}).get("before_edge_digest")):
                continue
            if after is None and not (wanted.get("after_edge_digest") and (entry.get("timeline") or {}).get("after_edge_digest")):
                continue
        if not reason(
            folder, entry, wanted, before, after,
            before_dir=before_dir, after_dir=after_dir,
            timeline=timeline, manifest=manifest,
            before_index=before_idx, after_index=after_idx,
            bridge=br_spec,
            take_index=take_index,
        ):
            found.append((order, entry))
    return [entry for _, entry in sorted(found, key=lambda item: item[0])]


def reason(folder, entry, wanted, before, after, files=None, *, before_dir=None, after_dir=None,
           timeline=None, manifest=None, before_index=None, after_index=None, bridge=None, take_index=None):
    """Why saved bridge `entry` needs a render, against `wanted` and the segments it joins, or "" when it is current.
    Its video and latent are looked for in `files`, or in `folder`."""
    rec = entry.get("timeline") or {}
    recorded = rec.get("settings") or {}
    if rec.get("layout") != wanted["layout"]:
        return "its prompt, length or seed changed"
    if wanted.get("mode", "insert") in ("flf2va", "edit"):
        # FLF2VA/edit bridges do not depend on context_frames or audio_context_frames; compare width/height/trigger_words
        for k in ("width", "height"):
            if wanted["settings"].get(k) is not None and recorded.get(k) != wanted["settings"].get(k):
                return "the node's width, height, context or audio changed"
        if not ("trigger_words" in wanted["settings"] and wanted["settings"]["trigger_words"] is None):
            if (rules.normalize_trigger_words(recorded.get("trigger_words")).casefold()
                    != rules.normalize_trigger_words(wanted["settings"].get("trigger_words")).casefold()):
                return "the node's trigger words changed"
    elif not rules.settings_match(_source_settings(recorded, before), _source_settings(wanted['settings'], before)):
        if rules.trigger_words_mismatch_only(_source_settings(recorded, before), _source_settings(wanted['settings'], before)):
            return "the node's trigger words changed"
        return "the node's width, height, context or audio changed"
    if wanted.get("pinned_audio_digest") != rec.get("pinned_audio_digest"):
        if wanted.get("pinned_audio_digest") is not None or rec.get("pinned_audio_digest") is not None:
            return "the pinned audio track changed"

    if take_index is None and folder and timeline is not None:
        from . import stacks
        take_index = stacks.TakeIndex(folder)

    b_dir = before_dir or folder
    a_dir = after_dir or folder
    if timeline is not None and after_index is None:
        after_index = next((i for i, b in enumerate(timeline.boxes) if b.id == entry.get("box")), None)
    if timeline is not None and after_index is not None and before_index is None:
        before_index = rules.previous_index(timeline, after_index)
    if timeline is not None and manifest is not None:
        from . import stacks
        if before_dir is None and before_index is not None and (
            before is None
            or stacks._box_source_take(timeline, before_index) is not None
            or stacks._box_freeze(timeline, before_index) is not None
        ):
            pair = _resolve_side(folder, timeline, manifest, before_index, take_index=take_index)
            if pair is not None:
                b_dir = pair[0]
                if before is None:
                    before = pair[1]
        if after_dir is None and after_index is not None and (
            after is None
            or stacks._box_source_take(timeline, after_index) is not None
            or stacks._box_freeze(timeline, after_index) is not None
        ):
            pair = _resolve_side(folder, timeline, manifest, after_index, take_index=take_index)
            if pair is not None:
                a_dir = pair[0]
                if after is None:
                    after = pair[1]

    before_box_id = timeline.boxes[before_index].id if (timeline is not None and before_index is not None) else None
    after_box_id = timeline.boxes[after_index].id if (timeline is not None and after_index is not None) else None
    before_num = (before_index + 1) if before_index is not None else (before["index"] if before and "index" in before else "?")
    after_num = (after_index + 1) if after_index is not None else (after["index"] if after and "index" in after else "?")

    want_before_digest = wanted.get("before_edge_digest")
    want_after_digest = wanted.get("after_edge_digest")
    br_for_win = bridge or (
        next((b for b in timeline.bridges if b["before"] == entry.get("box")), None) if timeline is not None else None
    )
    if timeline is not None and before_index is not None and want_before_digest is None:
        win_b = edge_window(br_for_win, "before") if br_for_win is not None else EDGE_WINDOW
        want_before_digest = edge_digest(
            folder, timeline, before_index, before, "before", manifest, window=win_b, take_index=take_index
        )
    if timeline is not None and after_index is not None and want_after_digest is None:
        win_a = edge_window(br_for_win, "after") if br_for_win is not None else EDGE_WINDOW
        want_after_digest = edge_digest(
            folder, timeline, after_index, after, "after", manifest, window=win_a, take_index=take_index
        )

    rec_before_digest = rec.get("before_edge_digest")
    rec_after_digest = rec.get("after_edge_digest")

    if before is not None:
        if rec.get("from") != link(b_dir, before, box_id=before_box_id):
            return f"box {before_num} rendered again"
    elif rec_before_digest is None or want_before_digest is None:
        return f"box {before_num} rendered again"

    if after is not None:
        if rec.get("to") != link(a_dir, after, box_id=after_box_id):
            return f"box {after_num} rendered again"
    elif rec_after_digest is None or want_after_digest is None:
        return f"box {after_num} rendered again"

    if want_before_digest is not None:
        if rec_before_digest is not None:
            if rec_before_digest != want_before_digest:
                return f"box {before_num}'s closing edge changed"
        elif timeline is not None and before_index is not None and _is_edited_side(
            folder, timeline, manifest, before_index, before, take_index=take_index
        ):
            return f"box {before_num}'s closing edge changed"

    if want_after_digest is not None:
        if rec_after_digest is not None:
            if rec_after_digest != want_after_digest:
                return f"box {after_num}'s opening edge changed"
        elif timeline is not None and after_index is not None and _is_edited_side(
            folder, timeline, manifest, after_index, after, take_index=take_index
        ):
            return f"box {after_num}'s opening edge changed"

    video, files = entry.get("video"), files or folder
    if not video or not os.path.isfile(os.path.join(files, video["file"])) or not store.has_segment_latents(files, entry):
        return "its saved files are missing"
    return ""


def states(folder, timeline, manifest, done, known, *, pin_target_audio=False, take_index=None):
    """Each bridge's State, in Timeline order; `done` holds the indices of the boxes that are done. Adjacent clips
    that are `kept` (outdated), split (`source_take`), or `freeze` with resolvable footage are accepted. The first
    non-bypassed pending bridge is next once every box has resolvable footage."""
    if take_index is None and folder:
        from . import stacks
        take_index = stacks.TakeIndex(folder)
    segments = {entry["index"]: entry for entry in manifest["segments"]}
    found = []
    for bridge in timeline.bridges:
        index = position(timeline, bridge)
        prev_idx = rules.previous_index(timeline, index)
        entry = saved(manifest, bridge["before"])
        trouble = problem(timeline, bridge)
        warns = dialogue_warnings(timeline, bridge)
        before_pair = _resolve_side(folder, timeline, manifest, prev_idx, take_index=take_index) if prev_idx is not None else None
        if before_pair is None and prev_idx is not None and prev_idx in done and (prev_idx + 1) in segments:
            before_pair = (folder, segments[prev_idx + 1])
        after_pair = _resolve_side(folder, timeline, manifest, index, take_index=take_index)
        if after_pair is None and index in done and (index + 1) in segments:
            after_pair = (folder, segments[index + 1])
        edited = (
            (prev_idx is not None and _is_edited_side(
                folder, timeline, manifest, prev_idx, before_pair[1] if before_pair else None, take_index=take_index
            ))
            or _is_edited_side(
                folder, timeline, manifest, index, after_pair[1] if after_pair else None, take_index=take_index
            )
            or bool(((entry or {}).get("timeline") or {}).get("edited_edge"))
        )
        waiting = []
        if prev_idx is not None and before_pair is None:
            waiting.append(prev_idx + 1)
        if after_pair is None:
            waiting.append(index + 1)
        endpoint_disabled = rules.clip_disabled(timeline, index) or (
            prev_idx is not None and rules.clip_disabled(timeline, prev_idx)
        )
        if trouble:
            found.append(State(bridge, index, "problem", trouble, entry, edited_edges=edited, dialogue_warnings=warns))
        elif endpoint_disabled:
            is_rendered = False
            edge_stale = False
            if not waiting and entry:
                before_dir, before_entry = before_pair
                after_dir, after_entry = after_pair
                wanted = key(
                    timeline, bridge, known, folder=folder, manifest=manifest,
                    pin_target_audio=pin_target_audio, take_index=take_index,
                )
                why = reason(
                    folder, entry, wanted, before_entry, after_entry,
                    before_dir=before_dir, after_dir=after_dir,
                    timeline=timeline, manifest=manifest,
                    before_index=prev_idx, after_index=index,
                    bridge=bridge,
                    take_index=take_index,
                )
                is_rendered = not why
                edge_stale = bool(why and "edge changed" in why)
            note = (
                f"Adjacent clip is disabled (render {' and '.join(f'box {n}' for n in waiting)} first)."
                if waiting
                else "Adjacent clip is disabled."
            )
            found.append(State(bridge, index, "disabled", note, entry, edited_edges=edited, edge_stale=edge_stale,
                               dialogue_warnings=warns, rendered=is_rendered))
        elif waiting:
            found.append(State(bridge, index, "waiting",
                               f"render {' and '.join(f'box {n}' for n in waiting)} first", entry,
                               edited_edges=edited, dialogue_warnings=warns))
        else:
            before_dir, before_entry = before_pair
            after_dir, after_entry = after_pair
            wanted = key(
                timeline, bridge, known, folder=folder, manifest=manifest,
                pin_target_audio=pin_target_audio, take_index=take_index,
            )
            why = reason(
                folder, entry, wanted, before_entry, after_entry,
                before_dir=before_dir, after_dir=after_dir,
                timeline=timeline, manifest=manifest,
                before_index=prev_idx, after_index=index,
                bridge=bridge,
                take_index=take_index,
            ) if entry else ""
            edge_stale = bool(entry and why and "edge changed" in why)
            found.append(State(bridge, index, "done" if entry and not why else "pending", why, entry,
                               edited_edges=edited, edge_stale=edge_stale, dialogue_warnings=warns))
    required = rules.required_box_indices(timeline, manifest=manifest)
    ready = {
        i for i in required
        if i in done or _resolve_side(folder, timeline, manifest, i, take_index=take_index) is not None
    }
    if required and len(ready) == len(required):
        upcoming = next(
            (state for state in found if state.status == "pending" and state.bridge.get("bypass") is not True),
            None,
        )
        if upcoming:
            upcoming.status = "next"
    return found


def plan(timeline, bridge, context, carry_audio, width, height, before, after, *,
         audio_context_frames=0, trigger_words=""):
    """The run that renders the bridge: T2VA for `insert`, FLF2VA (N + 2 -> trimmed 1f/end) for `flf2va`,
    or Ref2VA two-clip transition (`<Video 1>` + `<Video 2>` + endpoint guides, N + 2 -> trimmed 1f/end) for `edit`."""
    index = position(timeline, bridge)
    prev_idx = rules.previous_index(timeline, index)
    mode = bridge_mode(bridge)
    compiled_prompt = rules.inject_trigger_words(compile_bridge_prompt(timeline, bridge), trigger_words)
    if mode == "edit":
        target_frames = bridge_frames(bridge)
        carried, _, gen = edit_generated_frames(timeline, bridge)
        edit_settings = rules.box_settings(True, "ref2va", width, height, 0, carry_audio, None,
                                           audio_context_frames=0, trigger_words=trigger_words)
        edit_settings.pop("ref_image_size", None)
        if carried > 0:
            stand_in = rules.Box(bridge["before"], target_frames, bridge.get("prompt") or "", bridge["seed"], True, "", "")
            return rules.BoxPlan(
                index, stand_in, False, target_frames, carried, gen,
                rules.Slots("ref2va", ["video1", "video2"], [], "", "", {}),
                compiled_prompt, layout(timeline, bridge), edit_settings, [],
            )
        stand_in = rules.Box(bridge["before"], target_frames + 2, bridge.get("prompt") or "", bridge["seed"], True, "", "")
        return rules.BoxPlan(
            index, stand_in, True, target_frames + 2, 0, gen,
            rules.Slots("ref2va", ["video1", "video2"], [], "", "", {}),
            compiled_prompt, layout(timeline, bridge), edit_settings, [],
        )
    if mode == "flf2va":
        target_frames = bridge_frames(bridge)
        gen = flf2va_generated_frames(target_frames)
        stand_in = rules.Box(bridge["before"], target_frames + 2, bridge.get("prompt") or "", bridge["seed"], True, "", "")
        flf_settings = rules.box_settings(True, "flf2va", width, height, 0, carry_audio, None,
                                          audio_context_frames=0, trigger_words=trigger_words)
        flf_settings.pop("ref_image_size", None)
        return rules.BoxPlan(
            index, stand_in, True, target_frames + 2, 0, gen,
            rules.Slots("flf2va", [], [], "", "", {}),
            compiled_prompt, layout(timeline, bridge), flf_settings, [],
        )
    left_taken_a, _ = adjacent_edit_margins(timeline, prev_idx, exclude_before=bridge["before"])
    _, right_taken_b = adjacent_edit_margins(timeline, index, exclude_before=bridge["before"])
    carried, frozen = ends(
        context,
        before,
        after,
        before_frames=max(0, rules.visible_frames(timeline, prev_idx) - left_taken_a),
        after_frames=max(0, rules.visible_frames(timeline, index) - right_taken_b),
    )
    stand_in = rules.Box(bridge["before"], bridge["frames"], bridge["prompt"], bridge["seed"], True, "", "")
    return rules.BoxPlan(index, stand_in, False, bridge["frames"], carried,
                         carried + bridge["frames"] + frozen, rules.Slots("t2va", [], [], "", "", {}),
                         compiled_prompt, layout(timeline, bridge),
                         _source_settings(settings(width, height, context, carry_audio,
                                                   audio_context_frames=audio_context_frames,
                                                   trigger_words=trigger_words), before), [])
