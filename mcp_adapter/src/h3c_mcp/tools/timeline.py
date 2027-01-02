"""Timeline status, regeneration preflight, high-level NLE/document edit, video plan/render, build, and flatten."""
import copy
import hashlib
import json
import math
import re
import secrets
from collections.abc import Callable
from typing import Annotated, Any, Literal
from urllib.parse import quote, urlencode

from pydantic import BaseModel, ConfigDict, Field, StrictInt

from ..context import (
    Target,
    VideoSelection,
    managed_project_path,
    managed_revision,
    managed_view,
    parse_json_object,
    parse_uint64_seed,
)
from ..jobs import (
    _box_base_frames,
    _box_visible_frames,
    _is_finite_number,
    _is_fresh,
    _is_loop_closing,
    _is_loop_disallowed_box,
    _last_clip_index,
    _previous_index,
    _snap_frames,
    _tracks_enabled,
)
from ..transport import StudioError, encoded
from ..visual_boxes import has_change_box, rebase_visual_boxes_for_range, validate_visual_boxes
from .registry import ToolGroup, studio_tool

_BOX_COLOR_RE = re.compile(r'^#[0-9A-Fa-f]{6}\Z')


def _normalize_box_color(raw: Any, label: str) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise StudioError(f'{label} color must be a #RRGGBB hex string (or empty/null to clear).', code='invalid_arguments')
    cleaned = raw.strip()
    if not cleaned:
        return None
    if not _BOX_COLOR_RE.match(cleaned):
        raise StudioError(f'{label} color must be a #RRGGBB hex string (or empty/null to clear).', code='invalid_arguments')
    return cleaned.upper()


class TimelineOperation(BaseModel):
    model_config = ConfigDict(extra='forbid')

    op: Literal[
        'set_settings',
        'set_chain_settings',
        'set_loop',
        'upsert_box',
        'delete_box',
        'trim_box',
        'extend_clip',
        'retime_box',
        'reframe_box',
        'split_box',
        'freeze_frame',
        'add_patch',
        'update_patch',
        'remove_patch',
        'add_marker',
        'remove_marker',
        'upsert_layer',
        'remove_layer',
        'upsert_audio_clip',
        'remove_audio_clip',
        'set_scene_map',
        'upsert_cast_entity',
        'remove_cast_entity',
        'set_bible_style',
        'set_box_cast',
        'set_box_schedule',
        'set_story',
        'upsert_bridge',
        'remove_bridge',
        'upsert_cut_transition',
        'remove_cut_transition',
        'set_prompt_spec',
        'patch_prompt_spec',
        'detach_prompt_spec',
        'set_box_loras',
        'set_track_lock',
    ]
    # Common targeting fields
    box_id: str | None = None
    index: int | None = None
    box_index: int | None = None
    # set_track_lock
    track_id: str | None = None
    locked: bool | None = None
    # set_settings / set_chain_settings
    settings: dict[str, Any] | None = None
    chain_settings: dict[str, Any] | None = None
    # set_loop
    loop: bool | None = None
    # upsert_box / split_box
    box: dict[str, Any] | None = None
    seed: int | str | None = None
    new_box_id: str | None = None
    frame: int | None = None
    source_take: str | None = None
    # trim_box / extend_clip
    trim_in: int | None = None
    trim_out: int | None = None
    clear_trim_out: bool = False
    direction: Literal['head', 'tail'] | None = None
    delta_frames: StrictInt | None = None
    snap_mode: Literal['grid', 'exact'] | None = None
    context_frames: StrictInt | None = None
    ripple: bool | None = None
    carry_audio: bool | None = None
    audio_continuation: Literal['freeze', 'guide'] | None = None
    audio_feather: StrictInt | None = None
    halo_ticks: StrictInt | None = None
    extend_prompt: str | None = None
    # retime_box
    speed: float | None = None
    reverse: bool | None = None
    audio_pitch_preserve: bool | None = None
    reset_retime: bool = False
    # reframe_box
    crop_x: float | None = None
    # freeze_frame
    freeze: dict[str, Any] | None = None
    # patches
    patch_id: str | None = None
    patch: dict[str, Any] | None = None
    # markers
    marker_id: str | None = None
    marker: dict[str, Any] | None = None
    # layers
    layer_id: str | None = None
    layer: dict[str, Any] | None = None
    switch: dict[str, Any] | None = None
    # audio clips
    audio_clip: dict[str, Any] | None = None
    audio_clip_id: str | None = None
    audio_slot: str | None = None
    # scene map
    scene_map: dict[str, Any] | None = None
    # cast / bible
    entity_id: str | None = None
    name: str | None = None
    kind: Literal['character', 'place', 'prop'] | None = None
    description: str | None = None
    voice: str | None = None
    pictures: list[str] | None = None
    looks: list[dict[str, Any]] | None = None
    style_look: str | None = None
    cast: dict[str, str] | None = None
    merge: bool = False
    promote_memory: bool = True
    schedule: dict[str, Any] | None = None
    # story
    story_patch: dict[str, Any] | None = None
    # bridges
    bridge: dict[str, Any] | None = None
    bridge_mode: Literal['insert', 'flf2va', 'edit'] | None = None
    bridge_frames: StrictInt | None = None
    left_frames: StrictInt | None = None
    right_frames: StrictInt | None = None
    bridge_prompt: str | None = None
    bridge_camera: dict[str, Any] | None = None
    seam_mode: Literal['auto', 'motion_blur', 'rack_focus', 'foreground_pass'] | None = None
    bridge_audio_mode: Literal['keep_original', 'regenerate'] | None = None
    bypass: bool | None = None
    # cut transitions & J/L split edits
    cut_transition: dict[str, Any] | None = None
    transition_type: Literal['none', 'cross_dissolve', 'dip_to_black', 'dip_to_white', 'wipe'] | None = None
    transition_frames: StrictInt | None = None
    wipe_direction: Literal['left', 'right', 'up', 'down'] | None = None
    audio_offset: StrictInt | None = None
    audio_crossfade: StrictInt | None = None
    # structured prompt_spec
    prompt_spec: dict[str, Any] | None = None
    prompt_spec_patch: dict[str, Any] | None = None
    carry_ms: StrictInt | None = None
    # per-clip LoRA overrides
    lora_overrides: list[dict[str, Any]] | None = None


_AUDIO_MENTION_RE = re.compile(r'(?<![\w@])@(audio\d+)(?!\w)', re.IGNORECASE)
_WIRED_AUDIO_SLOTS = frozenset({'audio1', 'audio2', 'audio3'})
_ENTITY_ID_RE = re.compile(r'^e[1-9]\d*$')
_PICTURE_SLOT_RE = re.compile(r'^image[1-9]\d*$')
_SHOT_CLOCK_RE = re.compile(r'(?m)^([ \t]*\[Shot\s+(?:[2-9]|[1-9]\d+)\]\s+At\s+)(\d{2,}):(\d{2})\.(\d{3})(,)')
_STORY_PATCH_STR_FIELDS = frozenset({
    'title',
    'premise',
    'rules',
    'format',
    'template',
    'dialogue_language',
    'audio_mood',
    'continuity_notes',
})
_STORY_PACING = frozenset({'auto', 'fast', 'balanced', 'slow'})
_STORY_DIALOGUE_MODES = frozenset({'auto', 'none', 'minimal', 'dialogue'})
_STORY_PROMPT_DETAILS = frozenset({'standard', 'advanced'})
_STORY_PATCH_FIELDS = _STORY_PATCH_STR_FIELDS | frozenset({
    'total_seconds',
    'pacing',
    'clip_count',
    'dialogue_mode',
    'prompt_detail',
    'idea_images',
})
_BRIDGE_MODES = frozenset({'insert', 'flf2va', 'edit'})
_INSERT_BRIDGE_FRAMES = frozenset({12, 29, 46})
_BRIDGE_MIN_FRAMES = 10
_BRIDGE_MAX_FRAMES = 120
_BRIDGE_SEAM_MODES = frozenset({'auto', 'motion_blur', 'rack_focus', 'foreground_pass'})
_BRIDGE_AUDIO_MODES = frozenset({'keep_original', 'regenerate'})
_CUT_TRANSITION_TYPES = frozenset({'none', 'cross_dissolve', 'dip_to_black', 'dip_to_white', 'wipe'})
_WIPE_DIRECTIONS = frozenset({'left', 'right', 'up', 'down'})
_CUT_TRANSITION_MIN_FRAMES = 0
_CUT_TRANSITION_MAX_FRAMES = 72
_CUT_AUDIO_OFFSET_MIN = -72
_CUT_AUDIO_OFFSET_MAX = 72
_CUT_AUDIO_CROSSFADE_MIN = 0
_CUT_AUDIO_CROSSFADE_MAX = 72
_CUT_TRANSITION_FIELDS = frozenset({
    'before', 'type', 'frames', 'direction', 'audio_offset', 'audio_crossfade', 'bypass',
})
_CUT_TRANSITIONS_FEATURE = 'cut-transitions-1'
_BRIDGE_FIELDS = frozenset({
    'before', 'mode', 'frames', 'left', 'right', 'seed', 'prompt',
    'camera', 'seam_mode', 'audio_mode', 'bypass',
})
_BRIDGE_CAMERA_FIELDS = frozenset({
    'movement_id', 'variant_id', 'movement', 'direction', 'speed', 'amplitude',
    'secondary_movement_id', 'secondary_variant_id', 'secondary_movement', 'secondary_direction',
})
_BRIDGE_CAMERA_SECONDARY_FIELDS = frozenset({
    'secondary_movement_id', 'secondary_variant_id', 'secondary_movement', 'secondary_direction',
})
_BRIDGE_CAMERA_SPEEDS = frozenset({'', 'slow', 'normal', 'fast'})
_BRIDGE_CAMERA_AMPLITUDES = frozenset({'', 'small', 'normal', 'large'})
# Isolated 1-to-1 mirror of web/h3c_camera_catalog.mjs movements[].axes (zero h3_continuity imports).
_MOVEMENT_AXES: dict[str, tuple[str, ...]] = {
    'move-static': ('lock',),
    'move-push-pull': ('z_depth',),
    'move-backward-track': ('z_depth',),
    'move-ground-skim': ('z_depth',),
    'move-push-past': ('z_depth',),
    'move-side-track': ('x_lateral',),
    'move-lateral-reveal': ('x_lateral',),
    'move-counter-motion': ('x_lateral', 'z_depth'),
    'move-pedestal': ('y_vertical',),
    'move-crane': ('y_vertical',),
    'move-vertical-arc': ('y_vertical', 'pitch'),
    'move-dive-swoop': ('y_vertical', 'z_depth'),
    'move-drone': ('x_lateral', 'y_vertical', 'z_depth'),
    'move-fpv': ('x_lateral', 'y_vertical', 'z_depth'),
    'move-arc-180': ('x_lateral', 'yaw'),
    'move-orbit-360': ('x_lateral', 'yaw'),
    'move-bullet-time': ('x_lateral', 'yaw'),
    'move-s-curve': ('x_lateral', 'z_depth'),
    'move-pendulum': ('x_lateral', 'y_vertical'),
    'move-low-chase': ('x_lateral', 'z_depth'),
    'move-pan': ('yaw',),
    'move-whip-pan': ('yaw',),
    'move-tilt': ('pitch',),
    'move-roll': ('roll',),
    'move-zoom': ('zoom',),
    'move-dolly-zoom': ('z_depth', 'zoom'),
    'move-handheld': ('feel',),
    'move-pov': ('rig_attached',),
    'move-selfie': ('rig_attached', 'feel'),
    'move-mount-rig': ('rig_attached',),
}
_MOVEMENT_NAME_TO_ID: dict[str, str] = {
    'static': 'move-static',
    'static shot': 'move-static',
    'fixed': 'move-static',
    'locked-off': 'move-static',
    'locked off': 'move-static',
    'push in': 'move-push-pull',
    'pull out': 'move-push-pull',
    'dolly in': 'move-push-pull',
    'dolly out': 'move-push-pull',
    'backward tracking': 'move-backward-track',
    'follow tracking': 'move-backward-track',
    'ground skim forward': 'move-ground-skim',
    'ground skim backward': 'move-ground-skim',
    'push past': 'move-push-past',
    'push through': 'move-push-past',
    'side tracking': 'move-side-track',
    'truck left': 'move-side-track',
    'truck right': 'move-side-track',
    'tracking shot': 'move-side-track',
    'lateral reveal left': 'move-lateral-reveal',
    'lateral reveal right': 'move-lateral-reveal',
    'counter-motion': 'move-counter-motion',
    'pedestal up': 'move-pedestal',
    'pedestal down': 'move-pedestal',
    'crane down': 'move-crane',
    'crane up': 'move-crane',
    'vertical arc': 'move-vertical-arc',
    'swoop': 'move-dive-swoop',
    'dive': 'move-dive-swoop',
    'drone aerial': 'move-drone',
    'fpv flythrough': 'move-fpv',
    '180° arc': 'move-arc-180',
    'arc shot': 'move-arc-180',
    'orbit': 'move-orbit-360',
    'reverse orbit': 'move-orbit-360',
    'bullet time': 'move-bullet-time',
    's-curve glide': 'move-s-curve',
    'pendulum swing': 'move-pendulum',
    'low-angle chase': 'move-low-chase',
    'pan left': 'move-pan',
    'pan right': 'move-pan',
    'whip-pan': 'move-whip-pan',
    'tilt up': 'move-tilt',
    'tilt down': 'move-tilt',
    'roll clockwise': 'move-roll',
    'roll counterclockwise': 'move-roll',
    'barrel roll': 'move-roll',
    'zoom in': 'move-zoom',
    'zoom out': 'move-zoom',
    'crash zoom': 'move-zoom',
    'snap zoom': 'move-zoom',
    'dolly zoom': 'move-dolly-zoom',
    'handheld': 'move-handheld',
    'shake slightly': 'move-handheld',
    'shake strongly': 'move-handheld',
    'pov': 'move-pov',
    'selfie handheld': 'move-selfie',
    'wide selfie handheld': 'move-selfie',
    'mount rig': 'move-mount-rig',
}
_TRANSLATION_AXES = frozenset({'z_depth', 'x_lateral', 'y_vertical'})
_AXIS_CLASH_REASONS = (
    ('z_depth', 'Both moves travel forward/back'),
    ('x_lateral', 'Both moves slide or orbit laterally'),
    ('y_vertical', 'Both moves change camera height'),
    ('yaw', 'Both moves rotate horizontally'),
    ('pitch', 'Both moves tilt up/down'),
    ('roll', 'Both moves roll the horizon'),
    ('zoom', 'Both moves change optical zoom'),
    ('feel', 'Already has handheld camera feel'),
)
_JOIN_BRIDGES_FEATURE = 'join-bridges-1'
_STRUCTURED_PROMPTS_FEATURE = 'structured-prompts-1'
_PROMPT_SPEC_TOP_PATCH_KEYS = frozenset({
    'advanced', 'mode', 'task_types', 'subject_definitions', 'summary',
    'retention_analysis', 'alignment', 'style', 'overall_soundscape', 'non_diegetic_music',
})
_PROMPT_SPEC_SHOT_SCALARS = frozenset({'start_ms', 'transition', 'style', 'scene_sound', 'dialogue'})
_PROMPT_SPEC_SHOT_NESTED = frozenset({
    'composition', 'subject_state', 'action_chain', 'camera_chain',
    'environment_feedback', 'lighting', 'continuity',
})
_PROMPT_SPEC_SHOT_KEYS = frozenset({'number'}) | _PROMPT_SPEC_SHOT_SCALARS | _PROMPT_SPEC_SHOT_NESTED
_CHAIN_SETTINGS_FIELDS = frozenset({
    'context_noise',
    'continuation_guide',
    'audio_feather',
    'audio_continuation',
    'vae_calibrator_strength',
    'video_slices',
})
_VIDEO_SLOT_RE = re.compile(r'^video([1-9]\d*)$')


def _free_audio_slot(tl: dict[str, Any]) -> str:
    """Return the first unused canonical slot from audio4 upward, mirroring web/h3c_voices.mjs:freeAudioSlot."""
    used: set[str] = set()
    for key in ('audio_clips', 'voice_clips', 'refmods'):
        for entry in tl.get(key) or []:
            if isinstance(entry, dict) and isinstance(entry.get('slot'), str):
                used.add(entry['slot'])
    for name in tl.get('disabled_refs') or []:
        if isinstance(name, str):
            used.add(name)
    repls = tl.get('reference_replacements')
    if isinstance(repls, dict):
        for k, v in repls.items():
            if isinstance(k, str):
                used.add(k)
            if isinstance(v, dict) and isinstance(v.get('source'), str):
                used.add(v['source'])
    texts = [tl.get('prompt')]
    for box in tl.get('boxes') or []:
        if isinstance(box, dict):
            texts.append(box.get('prompt'))
    for bridge in tl.get('bridges') or []:
        if isinstance(bridge, dict):
            texts.append(bridge.get('prompt'))
    for text in texts:
        if isinstance(text, str):
            for match in _AUDIO_MENTION_RE.finditer(text):
                used.add(match.group(1).lower())
    bible = tl.get('bible')
    if isinstance(bible, dict):
        for entity in bible.get('entities') or []:
            if isinstance(entity, dict) and isinstance(entity.get('voice_clip'), str):
                used.add(entity['voice_clip'])
    timed_text = tl.get('timed_text')
    if isinstance(timed_text, dict) and isinstance(timed_text.get('audio_slot'), str):
        used.add(timed_text['audio_slot'])
    for lane in tl.get('text_lanes') or []:
        if isinstance(lane, dict):
            att = lane.get('attachment')
            if isinstance(att, dict) and isinstance(att.get('audio_slot'), str):
                used.add(att['audio_slot'])
    dialogue = tl.get('dialogue')
    if isinstance(dialogue, dict):
        for cue in dialogue.get('cues') or []:
            if isinstance(cue, dict):
                rec = cue.get('recording')
                if isinstance(rec, dict) and isinstance(rec.get('slot'), str):
                    used.add(rec['slot'])
    number = 4
    while f'audio{number}' in used:
        number += 1
    return f'audio{number}'


def _ensure_requires(tl: dict[str, Any], feature: str) -> None:
    reqs = tl.setdefault('requires', [])
    if not isinstance(reqs, list):
        reqs = []
        tl['requires'] = reqs
    if feature not in reqs:
        reqs.append(feature)


def _find_box(tl: dict[str, Any], box_id: str) -> tuple[int, dict[str, Any]]:
    boxes = tl.setdefault('boxes', [])
    for idx, box in enumerate(boxes):
        if isinstance(box, dict) and box.get('id') == box_id:
            return idx, box
    raise StudioError(f'Timeline box {box_id!r} not found.', code='invalid_arguments')


def _normalize_seed_in_dict(obj: dict[str, Any]) -> None:
    if 'seed' in obj and obj['seed'] is not None:
        obj['seed'] = parse_uint64_seed(obj['seed'])


_PATCH_KINDS = ('ai_chunk', 'take', 'audio_patch', 'keyframe_chunk')
_PREVIEW_PNG_RE = re.compile(r'^[A-Za-z0-9_-]+\.png$')
_SHA256_HEX_RE = re.compile(r'^[a-f0-9]{64}$')
_UNSAFE_FILENAME_RE = re.compile(r'[\\/:\x00]')


def _box_is_fresh_with_candidate(
    tl: dict[str, Any],
    index: int | None,
    candidate: dict[str, Any],
    *,
    replacing: bool = True,
) -> bool:
    if bool(candidate.get('cut')):
        return True
    boxes = list(tl.get('boxes') or [])
    if replacing and index is not None and 0 <= index < len(boxes):
        boxes[index] = candidate
        probe_idx = index
    else:
        insert_at = index if index is not None and 0 <= index <= len(boxes) else len(boxes)
        boxes.insert(insert_at, candidate)
        probe_idx = insert_at
    probe_tl = {**tl, 'boxes': boxes}
    return _is_fresh(probe_tl, probe_idx)


def _validate_spatial_mask_file(file_desc: Any, label: str = 'spatial_mask.file') -> None:
    if not isinstance(file_desc, dict) or not isinstance(file_desc.get('filename'), str) or not file_desc['filename'].strip():
        raise StudioError(f'{label} must be a PNG file descriptor object.', code='invalid_arguments')
    filename = file_desc['filename'].strip()
    raw_subfolder = file_desc.get('subfolder', '')
    if raw_subfolder is not None and not isinstance(raw_subfolder, str):
        raise StudioError(f'{label} subfolder must be a string.', code='invalid_arguments')
    subfolder = raw_subfolder or ''
    file_type = file_desc.get('type')
    if (
        not filename.lower().endswith('.png')
        or _UNSAFE_FILENAME_RE.search(filename)
        or '..' in filename
        or subfolder.startswith(('/', '\\'))
        or ':' in subfolder
        or '\x00' in subfolder
        or '..' in re.split(r'[\\/]', subfolder)
        or file_type not in ('output', 'input', 'temp')
    ):
        raise StudioError(f'{label} must be a safe PNG inside a ComfyUI folder.', code='invalid_arguments')
    if file_type == 'output' and subfolder.strip('/\\') == 'h3_previews':
        if not _PREVIEW_PNG_RE.fullmatch(filename):
            raise StudioError(f'{label} in output/h3_previews must be a generated PNG filename.', code='invalid_arguments')


def _validate_patch_spatial_mask(
    kind: str | None,
    mask: Any,
    *,
    in_frame: int | None = None,
    out_frame: int | None = None,
    limit: int | None = None,
) -> None:
    if mask is None:
        return
    if kind is not None and kind not in ('ai_chunk', 'keyframe_chunk'):
        raise StudioError('spatial_mask is only supported on ai_chunk and keyframe_chunk patches.', code='invalid_arguments')
    if not isinstance(mask, dict):
        raise StudioError('spatial_mask must be a JSON object or null.', code='invalid_arguments')
    _validate_spatial_mask_file(mask.get('file'), 'spatial_mask.file')
    feather = mask.get('feather_px', 0)
    if feather is not None:
        if not _is_finite_number(feather) or not 0.0 <= float(feather) <= 128.0:
            raise StudioError('spatial_mask.feather_px must be a finite number between 0 and 128.', code='invalid_arguments')
    dilation = mask.get('dilation_px')
    if dilation is not None:
        if not _is_finite_number(dilation) or not 0.0 <= float(dilation) <= 128.0:
            raise StudioError('spatial_mask.dilation_px must be a finite number between 0 and 128.', code='invalid_arguments')
    invert = mask.get('invert', False)
    if invert is not None and type(invert) is not bool:
        raise StudioError('spatial_mask.invert must be a boolean.', code='invalid_arguments')
    bbox = mask.get('bbox')
    if bbox is not None:
        if (
            not isinstance(bbox, (list, tuple))
            or len(bbox) != 4
            or any(not _is_finite_number(v) for v in bbox)
        ):
            raise StudioError('spatial_mask.bbox must be a 4-element normalized [x, y, w, h] list.', code='invalid_arguments')
        bx, by, bw, bh = (float(v) for v in bbox)
        if not (0.0 <= bx <= 1.0 and 0.0 <= by <= 1.0 and bw > 0.0 and bh > 0.0 and bx + bw <= 1.0 + 1e-6 and by + bh <= 1.0 + 1e-6):
            raise StudioError('spatial_mask.bbox must stay normalized within [0, 1].', code='invalid_arguments')
    raw_keyframes = mask.get('keyframes')
    if raw_keyframes is not None:
        if not isinstance(raw_keyframes, list):
            raise StudioError('spatial_mask.keyframes must be a list.', code='invalid_arguments')
        seen_frames: set[int] = set()
        for idx, entry in enumerate(raw_keyframes):
            if not isinstance(entry, dict):
                raise StudioError(f'spatial_mask.keyframes[{idx}] must be an object.', code='invalid_arguments')
            kf_frame = entry.get('frame')
            if type(kf_frame) is not int:
                raise StudioError(f'spatial_mask.keyframes[{idx}].frame must be a whole number.', code='invalid_arguments')
            if kf_frame < 0:
                raise StudioError(f'spatial_mask.keyframes[{idx}].frame ({kf_frame}) must be >= 0.', code='invalid_arguments')
            if in_frame is not None and out_frame is not None and not (in_frame <= kf_frame < out_frame):
                raise StudioError(
                    f'spatial_mask.keyframes[{idx}].frame ({kf_frame}) must be within [{in_frame}, {out_frame}).',
                    code='invalid_arguments',
                )
            if limit is not None and kf_frame >= limit:
                raise StudioError(
                    f'spatial_mask.keyframes[{idx}].frame ({kf_frame}) exceeds clip frames ({limit}).',
                    code='invalid_arguments',
                )
            if kf_frame in seen_frames:
                raise StudioError(f'spatial_mask.keyframes contains duplicate frame {kf_frame}.', code='invalid_arguments')
            seen_frames.add(kf_frame)
            for field, positive_only in (
                ('tx', False),
                ('ty', False),
                ('sx', True),
                ('sy', True),
                ('rot_deg', False),
            ):
                raw_val = entry.get(field)
                if raw_val is not None:
                    if not _is_finite_number(raw_val):
                        raise StudioError(
                            f'spatial_mask.keyframes[{idx}].{field} must be a finite number.',
                            code='invalid_arguments',
                        )
                    if positive_only and float(raw_val) <= 0.0:
                        raise StudioError(
                            f'spatial_mask.keyframes[{idx}].{field} must be > 0.',
                            code='invalid_arguments',
                        )
            raw_kf_file = entry.get('file')
            if raw_kf_file is not None:
                _validate_spatial_mask_file(raw_kf_file, f'spatial_mask.keyframes[{idx}].file')


def _validate_keyframe_image(image: Any, label: str = 'keyframe_image') -> None:
    if not isinstance(image, dict):
        raise StudioError(f'{label} must be an object.', code='invalid_arguments')
    file_type = image.get('type')
    filename = image.get('filename')
    raw_subfolder = image.get('subfolder', '')
    if (
        file_type not in ('input', 'output', 'temp')
        or not isinstance(filename, str)
        or filename in ('', '.', '..')
        or _UNSAFE_FILENAME_RE.search(filename)
        or (raw_subfolder is not None and not isinstance(raw_subfolder, str))
    ):
        raise StudioError(f'{label} must be a safe file descriptor in ComfyUI input, output, or temp.', code='invalid_arguments')
    subfolder = raw_subfolder or ''
    if (
        subfolder.startswith(('/', '\\'))
        or ':' in subfolder
        or '\x00' in subfolder
        or '..' in re.split(r'[\\/]', subfolder)
    ):
        raise StudioError(f'{label} subfolder must stay inside its ComfyUI folder.', code='invalid_arguments')
    if file_type == 'output' and subfolder.strip('/\\') == 'h3_previews':
        if not _PREVIEW_PNG_RE.fullmatch(filename):
            raise StudioError(f'{label} in output/h3_previews must be a generated PNG filename.', code='invalid_arguments')
        if 'visible_text' in image or 'text_contract' in image:
            vt = image.get('visible_text')
            tc = image.get('text_contract')
            if (
                not isinstance(vt, list)
                or any(not isinstance(text, str) for text in vt)
                or not isinstance(tc, str)
                or not _SHA256_HEX_RE.fullmatch(tc)
            ):
                raise StudioError(f'{label} lettering metadata requires visible_text strings and a SHA-256 text_contract.', code='invalid_arguments')


def _validate_patch_guides(
    patch: dict[str, Any],
    *,
    in_frame: int | None = None,
    out_frame: int | None = None,
) -> None:
    kind = patch.get('kind')
    if kind == 'audio_patch':
        return
    if kind == 'keyframe_chunk':
        raw_guides = patch.get('keyframe_guides')
        if raw_guides is not None:
            if not isinstance(raw_guides, list):
                raise StudioError('keyframe_guides must be a list.', code='invalid_arguments')
            seen_frames: set[int] = set()
            for idx, entry in enumerate(raw_guides):
                if not isinstance(entry, dict):
                    raise StudioError(f'keyframe_guides[{idx}] must be an object.', code='invalid_arguments')
                frame = entry.get('frame')
                if type(frame) is not int:
                    raise StudioError(f'keyframe_guides[{idx}].frame must be a whole number.', code='invalid_arguments')
                if frame < 0:
                    raise StudioError(f'keyframe_guides[{idx}].frame ({frame}) must be >= 0.', code='invalid_arguments')
                if in_frame is not None and out_frame is not None and not (in_frame <= frame < out_frame):
                    raise StudioError(
                        f'keyframe_guides[{idx}].frame ({frame}) must be within [{in_frame}, {out_frame}).',
                        code='invalid_arguments',
                    )
                if frame in seen_frames:
                    raise StudioError(f'keyframe_guides contains duplicate frame {frame}.', code='invalid_arguments')
                seen_frames.add(frame)
                raw_img = entry.get('image')
                if raw_img is not None:
                    _validate_keyframe_image(raw_img, f'keyframe_guides[{idx}].image')
                raw_prompt = entry.get('retouch_prompt')
                if raw_prompt is not None and not isinstance(raw_prompt, str):
                    raise StudioError(f'keyframe_guides[{idx}].retouch_prompt must be text.', code='invalid_arguments')
            return
        raw_image = patch.get('keyframe_image')
        if raw_image is None:
            raw_image = patch.get('guide_image')
        if raw_image is not None:
            _validate_keyframe_image(raw_image, 'keyframe_image')
        raw_guide_frame = patch.get('guide_frame')
        if raw_guide_frame is not None:
            if type(raw_guide_frame) is not int:
                raise StudioError('guide_frame must be a whole number.', code='invalid_arguments')
            if raw_guide_frame < 0:
                raise StudioError(f'guide_frame ({raw_guide_frame}) must be >= 0.', code='invalid_arguments')
            if in_frame is not None and out_frame is not None and not (in_frame <= raw_guide_frame < out_frame):
                raise StudioError(
                    f'guide_frame ({raw_guide_frame}) must be within [{in_frame}, {out_frame}).',
                    code='invalid_arguments',
                )
        raw_retouch = patch.get('retouch_prompt')
        if raw_retouch is not None and not isinstance(raw_retouch, str):
            raise StudioError('retouch_prompt must be text.', code='invalid_arguments')
        return
    raw_image = patch.get('keyframe_image')
    if raw_image is not None:
        _validate_keyframe_image(raw_image, 'keyframe_image')


def _validate_patch_object(
    patch: Any,
    *,
    limit: int | None = None,
    require_bounds: bool = True,
    skip_spatial_mask: bool = False,
) -> None:
    if not isinstance(patch, dict):
        raise StudioError('Patch must be a JSON object.', code='invalid_arguments')
    patch_id = patch.get('id')
    if not isinstance(patch_id, str) or not patch_id.strip():
        raise StudioError('Patch requires a non-empty string id.', code='invalid_arguments')
    kind = patch.get('kind')
    if kind is not None and kind not in _PATCH_KINDS:
        raise StudioError(f'Patch {patch_id!r} kind must be one of {_PATCH_KINDS!r}.', code='invalid_arguments')
    if require_bounds and kind is None:
        raise StudioError(f'Patch {patch_id!r} requires a valid kind.', code='invalid_arguments')
    in_frame = patch.get('in_frame')
    out_frame = patch.get('out_frame')
    has_bounds = in_frame is not None or out_frame is not None
    if require_bounds or has_bounds:
        if type(in_frame) is not int or type(out_frame) is not int:
            raise StudioError(f'Patch {patch_id!r} in_frame and out_frame must be whole numbers.', code='invalid_arguments')
        if in_frame < 0 or out_frame <= in_frame:
            raise StudioError(f'Patch {patch_id!r} range [{in_frame}, {out_frame}) is invalid.', code='invalid_arguments')
        if limit is not None and out_frame > limit:
            raise StudioError(f'Patch {patch_id!r} out_frame ({out_frame}) exceeds clip frames ({limit}).', code='invalid_arguments')
    else:
        in_frame = None
        out_frame = None
    if not skip_spatial_mask and 'spatial_mask' in patch:
        _validate_patch_spatial_mask(kind, patch.get('spatial_mask'), in_frame=in_frame, out_frame=out_frame, limit=limit)
    _validate_patch_guides(patch, in_frame=in_frame, out_frame=out_frame)


def _validate_box_freeze_and_trims(box: dict[str, Any], label: str, *, fresh: bool | None = None) -> None:
    freeze = box.get('freeze')
    if freeze is not None:
        if not isinstance(freeze, dict):
            raise StudioError(f'{label} freeze must be a JSON object.', code='invalid_arguments')
        source_take = freeze.get('source_take')
        if not isinstance(source_take, str) or not source_take.strip():
            raise StudioError(f'{label} freeze needs a non-empty source_take.', code='invalid_arguments')
        source_frame = freeze.get('source_frame')
        if type(source_frame) is not int or source_frame < 0:
            raise StudioError(f'{label} freeze source_frame must be a non-negative integer.', code='invalid_arguments')
        freeze_frames = freeze.get('frames', 24)
        if type(freeze_frames) is not int or freeze_frames < 1:
            raise StudioError(f'{label} freeze frames must be a positive integer.', code='invalid_arguments')

    base_frames = _box_base_frames(box, fresh=fresh)
    trim_in = box.get('trim_in')
    if trim_in is not None:
        if type(trim_in) is not int or trim_in < 0:
            raise StudioError(f'{label} trim_in must be a non-negative integer.', code='invalid_arguments')
        if base_frames is not None and trim_in >= base_frames:
            raise StudioError(f'{label} trim_in ({trim_in}) must be less than clip frames ({base_frames}).', code='invalid_arguments')

    trim_out = box.get('trim_out')
    if trim_out is not None:
        if type(trim_out) is not int or trim_out < 1:
            raise StudioError(f'{label} trim_out must be a positive integer.', code='invalid_arguments')
        effective_trim_in = trim_in if trim_in is not None else 0
        if trim_out <= effective_trim_in:
            raise StudioError(f'{label} trim_out ({trim_out}) must be greater than trim_in ({effective_trim_in}).', code='invalid_arguments')
        if base_frames is not None and trim_out > base_frames:
            raise StudioError(f'{label} trim_out ({trim_out}) exceeds clip frames ({base_frames}).', code='invalid_arguments')

    speed = box.get('speed')
    if speed is not None:
        if type(speed) is bool or not isinstance(speed, (int, float)) or not math.isfinite(float(speed)):
            raise StudioError(f'{label} speed must be a finite number between 0.25 and 4.0.', code='invalid_arguments')
        spd = float(speed)
        if spd < 0.25 or spd > 4.0:
            raise StudioError(f'{label} speed ({spd}) must be between 0.25 and 4.0.', code='invalid_arguments')
        if freeze is not None and abs(spd - 1.0) > 1e-6:
            raise StudioError(f'{label} cannot combine freeze with speed retiming.', code='invalid_arguments')

    reverse = box.get('reverse')
    if reverse is not None:
        if type(reverse) is not bool:
            raise StudioError(f'{label} reverse must be a boolean.', code='invalid_arguments')
        if freeze is not None and reverse is True:
            raise StudioError(f'{label} cannot combine freeze with reverse retiming.', code='invalid_arguments')

    pitch_preserve = box.get('audio_pitch_preserve')
    if pitch_preserve is not None:
        if type(pitch_preserve) is not bool:
            raise StudioError(f'{label} audio_pitch_preserve must be a boolean.', code='invalid_arguments')
        if freeze is not None and pitch_preserve is False:
            raise StudioError(f'{label} cannot combine freeze with audio_pitch_preserve=False.', code='invalid_arguments')

    disabled = box.get('disabled')
    if disabled is not None and type(disabled) is not bool:
        raise StudioError(f'{label} disabled must be a boolean.', code='invalid_arguments')


def _box_has_clip_edits(box: dict[str, Any]) -> bool:
    patches = box.get('patches')
    spd = box.get('speed')
    is_retimed = (
        (isinstance(spd, (int, float)) and type(spd) is not bool and abs(float(spd) - 1.0) > 1e-6)
        or box.get('reverse') is True
        or box.get('audio_pitch_preserve') is False
    )
    crop_x = box.get('crop_x')
    has_crop_x = isinstance(crop_x, (int, float)) and type(crop_x) is not bool and abs(float(crop_x)) > 1e-6
    return bool(
        (isinstance(patches, list) and len(patches) > 0)
        or box.get('trim_in') is not None
        or box.get('trim_out') is not None
        or box.get('freeze') is not None
        or box.get('generative_extend') is not None
        or box.get('source_take') is not None
        or box.get('audio_source_take') is not None
        or box.get('disabled') is True
        or is_retimed
        or has_crop_x
    )


def _sync_clip_edits_requires(tl: dict[str, Any]) -> None:
    boxes = tl.get('boxes') or []
    markers = tl.get('markers') or []
    has_any = bool(markers) or any(isinstance(b, dict) and _box_has_clip_edits(b) for b in boxes)
    if has_any:
        _ensure_requires(tl, 'clip-edits-1')
        return
    reqs = tl.get('requires')
    if isinstance(reqs, list) and 'clip-edits-1' in reqs:
        reqs[:] = [r for r in reqs if r != 'clip-edits-1']
        if not reqs:
            tl.pop('requires', None)


def _reconcile_overlap_switches(tl: dict[str, Any]) -> dict[str, list[str]]:
    """Pure-Python mirror of h3_continuity/tracks.py:reconcile_overlap_switches (zero host imports)."""
    if (
        not isinstance(tl, dict)
        or not isinstance(tl.get('tracks'), list)
        or not isinstance(tl.get('overlap_switches'), list)
        or not tl['overlap_switches']
    ):
        return {'clamped': [], 'dropped': []}

    by_id: dict[str, dict[str, Any]] = {}
    used_ids: set[str] = set()
    for track in tl.get('tracks') or []:
        if isinstance(track, dict) and isinstance(track.get('id'), str) and track['id']:
            used_ids.add(track['id'])
    for idx, box in enumerate(tl.get('boxes') or []):
        if not isinstance(box, dict):
            continue
        bid = box.get('id')
        if isinstance(bid, str) and bid:
            used_ids.add(bid)
            if type(box.get('start')) is int:
                start = box['start']
                by_id[bid] = {
                    'id': bid,
                    'track': box.get('track'),
                    'start': start,
                    'end': start + _box_visible_frames(box, fresh=_is_fresh(tl, idx)),
                }
        for layer in box.get('layers') or []:
            if isinstance(layer, dict) and isinstance(layer.get('id'), str) and layer['id']:
                used_ids.add(layer['id'])

    windows: list[tuple[int, int, set[str]]] = []
    kept: list[dict[str, Any]] = []
    clamped: list[str] = []
    dropped: list[str] = []
    for sw_idx, sw in enumerate(tl['overlap_switches']):
        sw_label = sw.get('id') if isinstance(sw, dict) and isinstance(sw.get('id'), str) and sw['id'] else f'index:{sw_idx}'
        if not isinstance(sw, dict) or not isinstance(sw.get('id'), str) or not sw['id'] or sw['id'] in used_ids:
            dropped.append(sw_label)
            continue
        sw_from = sw.get('from')
        sw_to = sw.get('to')
        a = by_id.get(sw_from) if isinstance(sw_from, str) else None
        b = by_id.get(sw_to) if isinstance(sw_to, str) else None
        if not a or not b or a['track'] == b['track']:
            dropped.append(sw_label)
            continue
        start, end = max(a['start'], b['start']), min(a['end'], b['end'])
        if end - start < 2:
            dropped.append(sw_label)
            continue
        pair = {sw_from, sw_to}
        if any(s < end and start < e and (pair & existing) for s, e, existing in windows):
            dropped.append(sw_label)
            continue

        prev_fade = sw.get('fade')
        prev_at = sw.get('at')
        prev_sound = sw.get('sound')
        fade = max(0, min(12, prev_fade if type(prev_fade) is int else 0))
        min_at, max_at = start + 1, end - 1
        while fade >= 0:
            min_at = max(start + 1, start + fade // 2)
            max_at = min(end - 1, end - (fade + 1) // 2)
            if min_at <= max_at:
                break
            fade -= 1
        if fade < 0 or min_at > max_at:
            dropped.append(sw_label)
            continue
        base_at = prev_at if type(prev_at) is int else (start + end) // 2
        next_at = max(min_at, min(max_at, base_at))
        next_sound = prev_sound if prev_sound in ('screen', sw_from, sw_to) else 'screen'
        if (
            type(prev_fade) is not int or fade != prev_fade
            or type(prev_at) is not int or next_at != prev_at
            or next_sound != prev_sound
        ):
            clamped.append(sw['id'])
        sw['fade'] = fade
        sw['at'] = next_at
        sw['sound'] = next_sound
        used_ids.add(sw['id'])
        windows.append((start, end, pair))
        kept.append(sw)

    tl['overlap_switches'] = kept
    return {'clamped': clamped, 'dropped': dropped}


def _retarget_split_overlap_switches(
    tl: dict[str, Any],
    original_id: str,
    target_ids: list[str],
) -> int:
    """Pure-Python mirror of web/h3c_tracks.mjs:retargetSplitOverlapSwitches (zero host imports)."""
    if (
        not _tracks_enabled(tl)
        or not isinstance(tl.get('overlap_switches'), list)
        or not tl['overlap_switches']
        or not isinstance(original_id, str)
        or not original_id
    ):
        return 0

    by_id: dict[str, dict[str, Any]] = {}
    for i, box in enumerate(tl.get('boxes') or []):
        if not isinstance(box, dict):
            continue
        bid = box.get('id')
        if isinstance(bid, str) and bid and type(box.get('start')) is int:
            start = box['start']
            by_id[bid] = {
                'id': bid,
                'track': box.get('track'),
                'start': start,
                'end': start + _box_visible_frames(box, fresh=_is_fresh(tl, i)),
            }

    seen: set[str] = set()
    candidates: list[dict[str, Any]] = []
    for cid in target_ids:
        if not isinstance(cid, str) or not cid or cid in seen:
            continue
        seen.add(cid)
        span = by_id.get(cid)
        if span is not None:
            candidates.append({'id': cid, 'span': span})

    if not candidates or all(c['id'] == original_id for c in candidates):
        return 0
    candidates.sort(key=lambda c: c['span']['start'])

    retargeted = 0
    for sw in tl['overlap_switches']:
        if not isinstance(sw, dict):
            continue
        sw_from = sw.get('from')
        sw_to = sw.get('to')
        if sw_from != original_id and sw_to != original_id:
            continue
        partner_id = sw_to if sw_from == original_id else sw_from
        partner = by_id.get(partner_id) if isinstance(partner_id, str) else None
        if not partner:
            continue
        valid = [
            c for c in candidates
            if c['span']['track'] != partner['track']
            and min(c['span']['end'], partner['end']) - max(c['span']['start'], partner['start']) >= 2
        ]
        if not valid:
            continue
        target = valid[0]
        sw_at = sw.get('at')
        if type(sw_at) is int:
            for c in valid:
                if sw_at >= c['span']['start']:
                    target = c
        if target['id'] != original_id:
            if sw_from == original_id:
                sw['from'] = target['id']
            if sw_to == original_id:
                sw['to'] = target['id']
            if sw.get('sound') == original_id:
                sw['sound'] = target['id']
            retargeted += 1
    return retargeted


def _split_audio_windows(
    tl: dict[str, Any],
    old_id: str,
    left_id: str | None,
    right_id: str | None,
    cut_seconds: float,
    *,
    preserve_offset: bool = False,
) -> None:
    """Pure-Python mirror of web/h3c_audio_windows.mjs:splitWindows."""
    audio_clips = tl.get('audio_clips')
    if not isinstance(audio_clips, list):
        return
    for clip in audio_clips:
        if not isinstance(clip, dict):
            continue
        bw = clip.get('box_windows')
        if not isinstance(bw, dict):
            continue
        by_box = bw.get('by_box')
        if not isinstance(by_box, dict) or old_id not in by_box:
            continue
        window = by_box.get(old_id)
        if not isinstance(window, dict):
            continue
        w_offset = window.get('offset')
        w_src_start = window.get('source_start')
        w_dur = window.get('duration')
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (w_offset, w_src_start, w_dur)):
            continue
        trim = max(0.0, float(cut_seconds) - float(w_offset))
        left_dur = min(float(w_dur), trim)
        right_dur = float(w_dur) - trim
        right_offset = max(float(w_offset), float(cut_seconds)) if preserve_offset else max(0.0, float(w_offset) - float(cut_seconds))
        next_map = {k: v for k, v in by_box.items() if k != old_id}
        if left_id and left_dur > 0:
            left_win = copy.deepcopy(window)
            left_win['duration'] = left_dur
            next_map[left_id] = left_win
        if right_id and right_dur > 0:
            next_map[right_id] = {
                'offset': right_offset,
                'source_start': float(w_src_start) + trim,
                'duration': right_dur,
            }
        bw['by_box'] = next_map


_BOX_AUDIO_WINDOWS_FEATURE = 'box-audio-windows-1'
_AUDIO_WINDOW_PLACEMENT_KEYS = ('start', 'source_start', 'duration')
_AUDIO_LOCK_SENSITIVE_FIELDS = ('start', 'source_start', 'duration', 'file', 'slot')


def _prune_audio_windows(tl: dict[str, Any]) -> list[str]:
    """Pure-Python mirror of web/h3c_audio_windows.mjs:pruneWindows."""
    audio_clips = tl.get('audio_clips')
    if not isinstance(audio_clips, list):
        return []
    valid_ids = {
        b['id']
        for b in (tl.get('boxes') or [])
        if isinstance(b, dict) and isinstance(b.get('id'), str)
    }
    pruned_ids: list[str] = []
    for clip in audio_clips:
        if not isinstance(clip, dict):
            continue
        bw = clip.get('box_windows')
        if not isinstance(bw, dict):
            continue
        by_box = bw.get('by_box')
        if not isinstance(by_box, dict):
            continue
        dropped = [box_id for box_id in by_box if box_id not in valid_ids]
        if dropped:
            bw['by_box'] = {k: v for k, v in by_box.items() if k in valid_ids}
            for box_id in dropped:
                if box_id not in pruned_ids:
                    pruned_ids.append(box_id)
    return pruned_ids


def _audio_clip_source_origin(
    tl: dict[str, Any],
    clip: dict[str, Any],
    *,
    replacing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pure-Python mirror of web/h3c_audio_windows.mjs:sourceOrigin and reference_replacements."""
    raw_repl = tl.get('reference_replacements')
    replacements: dict[str, Any] = dict(raw_repl) if isinstance(raw_repl, dict) else {}
    for target, replacement in list(replacements.items()):
        if isinstance(target, str) and re.fullmatch(r'video[1-9]\d*', target) and isinstance(replacement, dict):
            soundtrack = target.replace('video', 'video_audio', 1)
            if soundtrack not in replacements:
                if 'file' in replacement:
                    replacements[soundtrack] = {'file': replacement['file']}
                elif isinstance(replacement.get('source'), str):
                    replacements[soundtrack] = {'source': replacement['source'].replace('video', 'video_audio', 1)}
    slot = clip.get('slot')
    seen: set[str] = set()
    while isinstance(slot, str) and slot in replacements:
        if slot in seen:
            raise StudioError(f'Audio reference replacement cycle at {slot!r}.', code='invalid_arguments')
        seen.add(slot)
        replacement = replacements[slot]
        if not isinstance(replacement, dict):
            break
        if replacement.get('file') is not None:
            return {'file': copy.deepcopy(replacement['file'])}
        next_slot = replacement.get('source')
        if not isinstance(next_slot, str):
            break
        slot = next_slot

    if isinstance(slot, str):
        if clip.get('slot') == slot and clip.get('file') is not None:
            return {'file': copy.deepcopy(clip['file'])}
        for collection_key in ('audio_clips', 'voice_clips', 'pictures'):
            for entry in tl.get(collection_key) or []:
                if entry is replacing or not isinstance(entry, dict):
                    continue
                if entry.get('slot') == slot and entry.get('file') is not None:
                    return {'file': copy.deepcopy(entry['file'])}
    return {'source': slot}


def _validate_audio_window_number(value: Any, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise StudioError(
            'box_windows requires finite nonnegative times and positive durations.',
            code='invalid_arguments',
        )
    return float(value)


def _validate_audio_box_windows(
    tl: dict[str, Any],
    clip: dict[str, Any],
    *,
    replacing: dict[str, Any] | None = None,
) -> None:
    """Pure-Python mirror of h3_continuity/audio_windows.py:validate and web/h3c_audio_windows.mjs:validateWindows."""
    if 'box_windows' not in clip:
        return
    saved = clip['box_windows']
    if not isinstance(saved, dict) or type(saved.get('version')) is not int or saved['version'] != 1:
        raise StudioError('Unsupported audio box_windows version; expected version 1.', code='invalid_arguments')

    expected_placement: dict[str, int | float] = {}
    for key in _AUDIO_WINDOW_PLACEMENT_KEYS:
        val = clip.get(key)
        _validate_audio_window_number(val, positive=(key == 'duration'))
        expected_placement[key] = val

    saved_placement = saved.get('placement')
    if not isinstance(saved_placement, dict) or set(saved_placement) != set(_AUDIO_WINDOW_PLACEMENT_KEYS):
        raise StudioError(
            'box_windows.placement must match audio clip start, source_start, and duration.',
            code='invalid_arguments',
        )
    for key in _AUDIO_WINDOW_PLACEMENT_KEYS:
        _validate_audio_window_number(saved_placement.get(key), positive=(key == 'duration'))
        if saved_placement[key] != expected_placement[key]:
            raise StudioError(
                f'box_windows.placement.{key} does not match audio clip {key}.',
                code='invalid_arguments',
            )

    origin = _audio_clip_source_origin(tl, clip, replacing=replacing)
    if saved.get('source') != origin:
        raise StudioError(
            'box_windows.source does not match audio clip source.',
            code='invalid_arguments',
        )

    bindings = saved.get('by_box')
    if not isinstance(bindings, dict):
        raise StudioError('box_windows.by_box must be an object mapping box IDs to windows.', code='invalid_arguments')

    box_ids = {
        b['id']
        for b in (tl.get('boxes') or [])
        if isinstance(b, dict) and isinstance(b.get('id'), str)
    }
    clip_src_start = float(clip['source_start'])
    clip_src_end = clip_src_start + float(clip['duration'])
    for box_id, window in bindings.items():
        if box_id not in box_ids or not isinstance(window, dict):
            raise StudioError(
                f'box_windows.by_box refers to unknown box {box_id!r}.',
                code='invalid_arguments',
            )
        _validate_audio_window_number(window.get('offset'), positive=False)
        win_src_start = _validate_audio_window_number(window.get('source_start'), positive=False)
        win_dur = _validate_audio_window_number(window.get('duration'), positive=True)
        if win_src_start < clip_src_start - 1e-9 or win_src_start + win_dur > clip_src_end + 1e-9:
            raise StudioError(
                f'box_windows.by_box[{box_id!r}] is outside the audio clip source selection.',
                code='invalid_arguments',
            )


def _next_box_after_delete(tl: dict[str, Any], idx: int) -> dict[str, Any] | None:
    """Compute the next box after deleting `idx`, matching web/h3c_timeline_model.mjs:removeBox."""
    boxes = tl.get('boxes') or []
    if idx < 0 or idx >= len(boxes):
        return None
    if _tracks_enabled(tl):
        target_box = boxes[idx]
        target_track = target_box.get('track') if isinstance(target_box, dict) and target_box.get('track') is not None else 'legacy'
        group = [
            i
            for i, b in enumerate(boxes)
            if isinstance(b, dict) and (b.get('track') if b.get('track') is not None else 'legacy') == target_track
        ]
        group.sort(
            key=lambda i: (
                boxes[i]['start']
                if isinstance(boxes[i].get('start'), (int, float)) and not isinstance(boxes[i].get('start'), bool)
                else 0
            )
        )
        try:
            pos = group.index(idx)
        except ValueError:
            return None
        next_idx = group[pos + 1] if pos + 1 < len(group) else None
        return boxes[next_idx] if next_idx is not None and isinstance(boxes[next_idx], dict) else None
    return boxes[idx + 1] if idx + 1 < len(boxes) and isinstance(boxes[idx + 1], dict) else None


def _reconcile_cast_memory_on_delete(
    tl: dict[str, Any],
    removed_id: str,
    next_id: str | None,
) -> dict[str, list[dict[str, str]]]:
    """Mirror web/h3c_timeline_model.mjs:removeBox Cast Memory pin/look reconciliation."""
    pins_removed: list[dict[str, str]] = []
    looks_rebased: list[dict[str, str]] = []
    looks_dropped: list[dict[str, str]] = []
    bible = tl.get('bible')
    if not isinstance(bible, dict):
        return {
            'pins_removed': pins_removed,
            'looks_rebased': looks_rebased,
            'looks_dropped': looks_dropped,
        }
    entities = bible.get('entities')
    if not isinstance(entities, list):
        return {
            'pins_removed': pins_removed,
            'looks_rebased': looks_rebased,
            'looks_dropped': looks_dropped,
        }
    for e_idx, entity in enumerate(entities):
        if not isinstance(entity, dict):
            continue
        eid = entity.get('id') if isinstance(entity.get('id'), str) and entity['id'] else f'entity:{e_idx}'
        if isinstance(entity.get('pins'), list):
            kept_pins = []
            removed_any = False
            for pin in entity['pins']:
                if isinstance(pin, dict) and pin.get('box') == removed_id:
                    removed_any = True
                else:
                    kept_pins.append(pin)
            if removed_any:
                entity['pins'] = kept_pins
                pins_removed.append({'entity': eid, 'box': removed_id})
        if isinstance(entity.get('looks'), list):
            taken = (
                next_id is None
                or any(isinstance(look, dict) and look.get('from') == next_id for look in entity['looks'])
            )
            new_looks = []
            changed = False
            for look in entity['looks']:
                if not (isinstance(look, dict) and look.get('from') == removed_id):
                    new_looks.append(look)
                    continue
                changed = True
                if taken:
                    looks_dropped.append({'entity': eid, 'from': removed_id})
                else:
                    assert next_id is not None
                    new_looks.append({**look, 'from': next_id})
                    looks_rebased.append({'entity': eid, 'from': removed_id, 'to': next_id})
            if changed:
                entity['looks'] = new_looks
    return {
        'pins_removed': pins_removed,
        'looks_rebased': looks_rebased,
        'looks_dropped': looks_dropped,
    }


_PATCH_ID_ALPHABET = 'abcdefghijklmnopqrstuvwxyz0123456789'


def _used_timeline_ids(tl: dict[str, Any], extra: set[str] | None = None) -> set[str]:
    used: set[str] = set()
    for box in tl.get('boxes') or []:
        if not isinstance(box, dict):
            continue
        if isinstance(box.get('id'), str) and box['id']:
            used.add(box['id'])
        for layer in box.get('layers') or []:
            if isinstance(layer, dict) and isinstance(layer.get('id'), str) and layer['id']:
                used.add(layer['id'])
        for patch in box.get('patches') or []:
            if isinstance(patch, dict) and isinstance(patch.get('id'), str) and patch['id']:
                used.add(patch['id'])
    for track in tl.get('tracks') or []:
        if isinstance(track, dict) and isinstance(track.get('id'), str) and track['id']:
            used.add(track['id'])
    for sw in tl.get('overlap_switches') or []:
        if isinstance(sw, dict) and isinstance(sw.get('id'), str) and sw['id']:
            used.add(sw['id'])
    for marker in tl.get('markers') or []:
        if isinstance(marker, dict) and isinstance(marker.get('id'), str) and marker['id']:
            used.add(marker['id'])
    if extra:
        used.update(extra)
    return used


def _new_patch_id(tl: dict[str, Any], allocated: set[str] | None = None) -> str:
    used = _used_timeline_ids(tl, allocated)
    while True:
        candidate = 'p_' + ''.join(secrets.choice(_PATCH_ID_ALPHABET) for _ in range(6))
        if candidate not in used:
            return candidate


def _rebase_keyframe_guides(
    patch_copy: dict[str, Any],
    keep_in: int,
    keep_out: int,
    shift: int = 0,
    *,
    downgrade_if_empty: bool = False,
    fallback_guide_frame: int | None = None,
) -> None:
    """Pure-Python mirror of web/h3c_timeline_model.mjs:rebaseKeyframeGuides."""
    def downgrade_to_ai_chunk() -> None:
        patch_copy['kind'] = 'ai_chunk'
        patch_copy['keyframe_image'] = None
        patch_copy.pop('guide_frame', None)
        patch_copy.pop('guide_image', None)
        if isinstance(patch_copy.get('keyframe_guides'), list):
            patch_copy['keyframe_guides'] = []

    if isinstance(patch_copy.get('keyframe_guides'), list):
        kept: list[dict[str, Any]] = []
        seen: set[int] = set()
        for entry in patch_copy['keyframe_guides']:
            if not isinstance(entry, dict) or type(entry.get('frame')) is not int:
                continue
            frame = entry['frame']
            if keep_in <= frame < keep_out:
                next_frame = frame - shift
                if next_frame in seen:
                    continue
                seen.add(next_frame)
                cloned = copy.deepcopy(entry)
                cloned['frame'] = next_frame
                kept.append(cloned)
        kept.sort(key=lambda item: item['frame'])
        patch_copy['keyframe_guides'] = kept
        if kept:
            patch_copy['guide_frame'] = kept[0]['frame']
            patch_copy['keyframe_image'] = copy.deepcopy(kept[0]['image']) if kept[0].get('image') else None
        elif downgrade_if_empty and patch_copy.get('kind') == 'keyframe_chunk':
            downgrade_to_ai_chunk()
        else:
            patch_copy.pop('guide_frame', None)
            patch_copy['keyframe_image'] = None
    elif patch_copy.get('kind') == 'keyframe_chunk':
        effective_guide = patch_copy.get('guide_frame')
        if effective_guide is None:
            effective_guide = fallback_guide_frame if fallback_guide_frame is not None else patch_copy.get('in_frame')
        if type(effective_guide) is int and keep_in <= effective_guide < keep_out:
            patch_copy['guide_frame'] = effective_guide - shift
        elif downgrade_if_empty:
            downgrade_to_ai_chunk()
        else:
            patch_copy.pop('guide_frame', None)
            patch_copy['keyframe_image'] = None
    elif patch_copy.get('guide_frame') is not None:
        gf = patch_copy.get('guide_frame')
        if type(gf) is int and keep_in <= gf < keep_out:
            patch_copy['guide_frame'] = gf - shift
        else:
            patch_copy.pop('guide_frame', None)


def _same_spatial_mask_file(a: Any, b: Any) -> bool:
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    return (
        a.get('filename') == b.get('filename')
        and (a.get('subfolder') if a.get('subfolder') is not None else '') == (b.get('subfolder') if b.get('subfolder') is not None else '')
        and (a.get('type') if a.get('type') is not None else 'output') == (b.get('type') if b.get('type') is not None else 'output')
    )


def _resolve_spatial_mask_at_frame(spatial_mask: Any, frame: int | float) -> dict[str, Any] | None:
    """Pure-Python mirror of web/h3c_timeline_model.mjs:resolveSpatialMaskAtFrame."""
    if not isinstance(spatial_mask, dict) or not isinstance(spatial_mask.get('file'), dict):
        return None
    base = copy.deepcopy(spatial_mask)
    raw_kfs = base.get('keyframes')
    kfs = sorted(raw_kfs, key=lambda kf: kf['frame']) if isinstance(raw_kfs, list) and raw_kfs else None
    if not kfs:
        return base

    f = float(frame) if not isinstance(frame, bool) and isinstance(frame, (int, float)) and math.isfinite(float(frame)) else float(kfs[0]['frame'])

    def active_file_up_to(idx: int) -> dict[str, Any]:
        for i in range(idx, -1, -1):
            if isinstance(kfs[i].get('file'), dict):
                return copy.deepcopy(kfs[i]['file'])
        return copy.deepcopy(base['file'])

    resolved_file: dict[str, Any] = copy.deepcopy(base['file'])
    tx, ty, sx, sy, rot_deg = 0.0, 0.0, 1.0, 1.0, 0.0

    def _num(val: Any, default: float) -> float:
        return float(default) if val is None else float(val)

    if f <= float(kfs[0]['frame']):
        kf = kfs[0]
        resolved_file = active_file_up_to(0)
        tx = _num(kf.get('tx'), 0.0)
        ty = _num(kf.get('ty'), 0.0)
        sx = _num(kf.get('sx'), 1.0)
        sy = _num(kf.get('sy'), 1.0)
        rot_deg = _num(kf.get('rot_deg'), 0.0)
    elif f >= float(kfs[-1]['frame']):
        last_idx = len(kfs) - 1
        kf = kfs[last_idx]
        resolved_file = active_file_up_to(last_idx)
        tx = _num(kf.get('tx'), 0.0)
        ty = _num(kf.get('ty'), 0.0)
        sx = _num(kf.get('sx'), 1.0)
        sy = _num(kf.get('sy'), 1.0)
        rot_deg = _num(kf.get('rot_deg'), 0.0)
    else:
        for i in range(len(kfs) - 1):
            a = kfs[i]
            b = kfs[i + 1]
            af = float(a['frame'])
            bf = float(b['frame'])
            if af <= f <= bf:
                if f == bf:
                    resolved_file = active_file_up_to(i + 1)
                    tx = _num(b.get('tx'), 0.0)
                    ty = _num(b.get('ty'), 0.0)
                    sx = _num(b.get('sx'), 1.0)
                    sy = _num(b.get('sy'), 1.0)
                    rot_deg = _num(b.get('rot_deg'), 0.0)
                else:
                    span = bf - af
                    t = (f - af) / span if span > 0 else 0.0
                    resolved_file = active_file_up_to(i)
                    tx = _num(a.get('tx'), 0.0) + t * (_num(b.get('tx'), 0.0) - _num(a.get('tx'), 0.0))
                    ty = _num(a.get('ty'), 0.0) + t * (_num(b.get('ty'), 0.0) - _num(a.get('ty'), 0.0))
                    sx = _num(a.get('sx'), 1.0) + t * (_num(b.get('sx'), 1.0) - _num(a.get('sx'), 1.0))
                    sy = _num(a.get('sy'), 1.0) + t * (_num(b.get('sy'), 1.0) - _num(a.get('sy'), 1.0))
                    rot_deg = _num(a.get('rot_deg'), 0.0) + t * (_num(b.get('rot_deg'), 0.0) - _num(a.get('rot_deg'), 0.0))
                break

    return {
        **base,
        'file': resolved_file,
        'keyframes': [{'frame': round(f), 'tx': tx, 'ty': ty, 'sx': sx, 'sy': sy, 'rot_deg': rot_deg}],
    }


def _rebase_spatial_mask_keyframes(
    patch_copy: dict[str, Any],
    keep_in: int,
    keep_out: int,
    shift: int = 0,
) -> None:
    """Pure-Python mirror of web/h3c_timeline_model.mjs:rebaseSpatialMaskKeyframes."""
    mask = patch_copy.get('spatial_mask')
    if not isinstance(mask, dict):
        return
    raw_kfs = mask.get('keyframes')
    if not isinstance(raw_kfs, list) or not raw_kfs:
        return
    if type(keep_in) is not int or type(keep_out) is not int or keep_out <= keep_in:
        return

    orig_kfs = sorted(
        (kf for kf in raw_kfs if isinstance(kf, dict) and type(kf.get('frame')) is int),
        key=lambda kf: kf['frame'],
    )
    next_mask = copy.deepcopy(mask)
    if not orig_kfs:
        next_mask.pop('keyframes', None)
        patch_copy['spatial_mask'] = next_mask
        return

    last_keep_frame = keep_out - 1
    has_before = any(kf['frame'] < keep_in for kf in orig_kfs)
    has_after = any(kf['frame'] >= keep_out for kf in orig_kfs)

    kept_by_frame: dict[int, dict[str, Any]] = {}
    for kf in orig_kfs:
        f = kf['frame']
        if keep_in <= f < keep_out and f not in kept_by_frame:
            kept_by_frame[f] = copy.deepcopy(kf)

    if has_before:
        resolved_start = _resolve_spatial_mask_at_frame({**mask, 'keyframes': orig_kfs}, keep_in)
        start_kf = resolved_start['keyframes'][0] if resolved_start and resolved_start.get('keyframes') else None
        if start_kf is not None:
            existing = kept_by_frame.get(keep_in)
            if existing is not None:
                if (
                    not isinstance(existing.get('file'), dict)
                    and isinstance(resolved_start.get('file'), dict)
                    and not _same_spatial_mask_file(resolved_start['file'], mask.get('file'))
                ):
                    existing['file'] = copy.deepcopy(resolved_start['file'])
            else:
                entry: dict[str, Any] = {
                    'frame': keep_in,
                    'tx': start_kf['tx'],
                    'ty': start_kf['ty'],
                    'sx': start_kf['sx'],
                    'sy': start_kf['sy'],
                    'rot_deg': start_kf['rot_deg'],
                }
                if (
                    isinstance(resolved_start.get('file'), dict)
                    and not _same_spatial_mask_file(resolved_start['file'], mask.get('file'))
                ):
                    entry['file'] = copy.deepcopy(resolved_start['file'])
                kept_by_frame[keep_in] = entry

    if has_after and last_keep_frame not in kept_by_frame:
        resolved_end = _resolve_spatial_mask_at_frame({**mask, 'keyframes': orig_kfs}, last_keep_frame)
        end_kf = resolved_end['keyframes'][0] if resolved_end and resolved_end.get('keyframes') else None
        if end_kf is not None:
            had_earlier = bool(kept_by_frame)
            entry = {
                'frame': last_keep_frame,
                'tx': end_kf['tx'],
                'ty': end_kf['ty'],
                'sx': end_kf['sx'],
                'sy': end_kf['sy'],
                'rot_deg': end_kf['rot_deg'],
            }
            if (
                not had_earlier
                and isinstance(resolved_end.get('file'), dict)
                and not _same_spatial_mask_file(resolved_end['file'], mask.get('file'))
            ):
                entry['file'] = copy.deepcopy(resolved_end['file'])
            kept_by_frame[last_keep_frame] = entry

    rebased = [
        {**kf, 'frame': kf['frame'] - shift}
        for kf in sorted(kept_by_frame.values(), key=lambda item: item['frame'])
    ]
    if rebased:
        next_mask['keyframes'] = rebased
    else:
        next_mask.pop('keyframes', None)
    patch_copy['spatial_mask'] = next_mask


def _rebase_visual_boxes(
    patch_copy: dict[str, Any],
    keep_in: int,
    keep_out: int,
    shift: int = 0,
) -> None:
    """Pure-Python mirror of web/h3c_timeline_model.mjs:rebaseVisualBoxes."""
    if not isinstance(patch_copy, dict):
        return
    vb = patch_copy.get('visual_boxes')
    if not isinstance(vb, list) or not vb:
        return
    if type(keep_in) is not int or type(keep_out) is not int or keep_out <= keep_in:
        return
    patch_copy['visual_boxes'] = rebase_visual_boxes_for_range(vb, keep_in, keep_out, shift=shift)
    if not has_change_box(patch_copy['visual_boxes']) and patch_copy.get('lock_to_boxes'):
        patch_copy['lock_to_boxes'] = False


def _split_patches_at(
    tl: dict[str, Any],
    patches: list[dict[str, Any]] | None,
    cut_frame: int,
    allocated: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Pure-Python mirror of web/h3c_timeline_model.mjs:splitPatchesAt."""
    left: list[dict[str, Any]] = []
    right: list[dict[str, Any]] = []
    if not isinstance(patches, list):
        return left, right
    alloc = allocated if allocated is not None else set()

    for raw in patches:
        if not isinstance(raw, dict):
            continue
        patch = copy.deepcopy(raw)
        patch.pop('active_take', None)
        p_in = patch.get('in_frame')
        p_out = patch.get('out_frame')
        if type(p_in) is not int or type(p_out) is not int:
            continue
        if p_out <= cut_frame:
            left.append(patch)
        elif p_in >= cut_frame:
            right.append(patch)
        else:
            effective_guide = (
                patch.get('guide_frame') if patch.get('guide_frame') is not None else p_in
            ) if patch.get('kind') == 'keyframe_chunk' else patch.get('guide_frame')

            left_copy = copy.deepcopy(patch)
            left_copy['out_frame'] = cut_frame
            left_copy['fade_out'] = 0
            _rebase_keyframe_guides(
                left_copy,
                left_copy['in_frame'],
                cut_frame,
                0,
                downgrade_if_empty=True,
                fallback_guide_frame=effective_guide,
            )
            _rebase_spatial_mask_keyframes(left_copy, left_copy['in_frame'], cut_frame, 0)
            _rebase_visual_boxes(left_copy, left_copy['in_frame'], cut_frame, 0)
            left_copy.pop('active_take', None)
            left.append(left_copy)

            right_copy = copy.deepcopy(patch)
            next_id = _new_patch_id(tl, alloc)
            alloc.add(next_id)
            right_copy['id'] = next_id
            right_copy['in_frame'] = cut_frame
            right_copy['fade_in'] = 0
            _rebase_keyframe_guides(
                right_copy,
                cut_frame,
                right_copy['out_frame'],
                0,
                downgrade_if_empty=True,
                fallback_guide_frame=effective_guide,
            )
            _rebase_spatial_mask_keyframes(right_copy, cut_frame, right_copy['out_frame'], 0)
            _rebase_visual_boxes(right_copy, cut_frame, right_copy['out_frame'], 0)
            right_copy.pop('active_take', None)
            right.append(right_copy)

    return left, right


def _resolve_track_overlaps(
    tl: dict[str, Any],
    track_id: str | None,
    *,
    reconcile_switches: bool = True,
) -> dict[str, list[str]]:
    if not _tracks_enabled(tl) or not track_id:
        return {'clamped': [], 'dropped': []}
    track_boxes = [
        (idx, b) for idx, b in enumerate(tl.get('boxes') or [])
        if isinstance(b, dict) and b.get('track') == track_id and type(b.get('start')) is int
    ]
    track_boxes.sort(key=lambda pair: pair[1]['start'])
    cursor = 0
    for idx, b in track_boxes:
        if b['start'] < cursor:
            b['start'] = cursor
        cursor = b['start'] + _box_visible_frames(b, fresh=_is_fresh(tl, idx))
    if reconcile_switches:
        return _reconcile_overlap_switches(tl)
    return {'clamped': [], 'dropped': []}


def _reconcile_bridges_and_cut_transitions(tl: dict[str, Any]) -> dict[str, list[str]]:
    """Prune bridges and cut_transitions whose `before` clip is missing, non-adjacent, or non-fresh."""
    box_idx_by_id = {
        b['id']: i
        for i, b in enumerate(tl.get('boxes') or [])
        if isinstance(b, dict) and isinstance(b.get('id'), str)
    }
    bridges_dropped: list[str] = []
    if isinstance(tl.get('bridges'), list):
        kept_bridges = []
        for idx, br in enumerate(tl['bridges']):
            if not isinstance(br, dict):
                kept_bridges.append(br)
                continue
            before_id = br.get('before')
            b_idx = box_idx_by_id.get(before_id) if isinstance(before_id, str) else None
            if (
                b_idx is not None
                and _previous_index(tl, b_idx, adjacent=True) is not None
                and _is_fresh(tl, b_idx)
            ):
                kept_bridges.append(br)
            else:
                bridges_dropped.append(before_id if isinstance(before_id, str) and before_id else f'index:{idx}')
        tl['bridges'] = kept_bridges

    cut_transitions_dropped: list[str] = []
    if isinstance(tl.get('cut_transitions'), list):
        kept_transitions = []
        for idx, tr in enumerate(tl['cut_transitions']):
            if not isinstance(tr, dict):
                kept_transitions.append(tr)
                continue
            before_id = tr.get('before')
            b_idx = box_idx_by_id.get(before_id) if isinstance(before_id, str) else None
            if (
                b_idx is not None
                and _previous_index(tl, b_idx, adjacent=True) is not None
                and _is_fresh(tl, b_idx)
            ):
                kept_transitions.append(tr)
            else:
                cut_transitions_dropped.append(before_id if isinstance(before_id, str) and before_id else f'index:{idx}')
        tl['cut_transitions'] = kept_transitions

    return {
        'bridges_dropped': bridges_dropped,
        'cut_transitions_dropped': cut_transitions_dropped,
    }


def _merge_reconciliation_summary(target: dict[str, Any], step: dict[str, list[str]]) -> None:
    """Merge per-step reconciliation counts/IDs into a concise cumulative summary dict."""
    sw_clamped = step.get('overlap_switches_clamped') or []
    sw_dropped = step.get('overlap_switches_dropped') or []
    if sw_clamped or sw_dropped:
        sw_entry = target.setdefault('overlap_switches', {})
        clamped_list = list(sw_entry.get('clamped') or [])
        dropped_list = list(sw_entry.get('dropped') or [])
        for sid in sw_clamped:
            if sid not in dropped_list and sid not in clamped_list:
                clamped_list.append(sid)
        for sid in sw_dropped:
            if sid in clamped_list:
                clamped_list.remove(sid)
            if sid not in dropped_list:
                dropped_list.append(sid)
        if clamped_list:
            sw_entry['clamped'] = clamped_list
        else:
            sw_entry.pop('clamped', None)
        if dropped_list:
            sw_entry['dropped'] = dropped_list
        else:
            sw_entry.pop('dropped', None)
        if not sw_entry:
            target.pop('overlap_switches', None)

    br_dropped = step.get('bridges_dropped') or []
    if br_dropped:
        br_entry = target.setdefault('bridges', {})
        dropped_list = list(br_entry.get('dropped') or [])
        for bid in br_dropped:
            if bid not in dropped_list:
                dropped_list.append(bid)
        br_entry['dropped'] = dropped_list

    tr_dropped = step.get('cut_transitions_dropped') or []
    if tr_dropped:
        tr_entry = target.setdefault('cut_transitions', {})
        dropped_list = list(tr_entry.get('dropped') or [])
        for tid in tr_dropped:
            if tid not in dropped_list:
                dropped_list.append(tid)
        tr_entry['dropped'] = dropped_list

    aw_pruned = step.get('audio_windows_pruned_boxes') or []
    aw_unlocked = step.get('audio_windows_unlocked') or []
    if aw_pruned or aw_unlocked:
        aw_entry = target.setdefault('audio_windows', {})
        if aw_pruned:
            pruned_list = list(aw_entry.get('pruned_boxes') or [])
            for bid in aw_pruned:
                if bid not in pruned_list:
                    pruned_list.append(bid)
            aw_entry['pruned_boxes'] = pruned_list
        if aw_unlocked:
            unlocked_list = list(aw_entry.get('unlocked') or [])
            for cid in aw_unlocked:
                if cid not in unlocked_list:
                    unlocked_list.append(cid)
            aw_entry['unlocked'] = unlocked_list

    cm_pins = step.get('cast_memory_pins_removed') or []
    cm_rebased = step.get('cast_memory_looks_rebased') or []
    cm_dropped = step.get('cast_memory_looks_dropped') or []
    if cm_pins or cm_rebased or cm_dropped:
        cm_entry = target.setdefault('cast_memory', {})
        if cm_pins:
            pins_list = list(cm_entry.get('pins_removed') or [])
            for rec in cm_pins:
                if rec not in pins_list:
                    pins_list.append(rec)
            cm_entry['pins_removed'] = pins_list
        if cm_rebased:
            rebased_list = list(cm_entry.get('looks_rebased') or [])
            for rec in cm_rebased:
                if rec not in rebased_list:
                    rebased_list.append(rec)
            cm_entry['looks_rebased'] = rebased_list
        if cm_dropped:
            dropped_list = list(cm_entry.get('looks_dropped') or [])
            for rec in cm_dropped:
                if rec not in dropped_list:
                    dropped_list.append(rec)
            cm_entry['looks_dropped'] = dropped_list


def _reconcile_after_clip_op(
    tl: dict[str, Any],
    *,
    affected_tracks: tuple[str | None, ...] | list[str | None] | None = None,
    validate_loop_idx: int | None = None,
    summary: dict[str, Any] | None = None,
) -> dict[str, list[Any]]:
    """Unified post-mutation reconciliation pass for structural clip operations."""
    if _tracks_enabled(tl):
        if affected_tracks is None:
            track_ids = [
                t['id']
                for t in (tl.get('tracks') or [])
                if isinstance(t, dict) and t.get('type') == 'video' and isinstance(t.get('id'), str) and t['id']
            ]
        else:
            track_ids = list(dict.fromkeys(
                tid for tid in affected_tracks if isinstance(tid, str) and tid
            ))
        for track_id in track_ids:
            _resolve_track_overlaps(tl, track_id, reconcile_switches=False)

    sw_result = _reconcile_overlap_switches(tl)
    join_result = _reconcile_bridges_and_cut_transitions(tl)
    pruned_audio_boxes = _prune_audio_windows(tl)

    if validate_loop_idx is not None:
        _validate_loop_target(tl, validate_loop_idx)
    _cleanup_loop_flags(tl)

    _sync_join_bridges_requires(tl)
    _sync_cut_transitions_requires(tl)
    _sync_clip_edits_requires(tl)
    _sync_structured_prompts_requires(tl)
    _sync_clip_loras_requires(tl)
    _sync_box_audio_windows_requires(tl)

    step: dict[str, list[Any]] = {
        'overlap_switches_clamped': sw_result['clamped'],
        'overlap_switches_dropped': sw_result['dropped'],
        'bridges_dropped': join_result['bridges_dropped'],
        'cut_transitions_dropped': join_result['cut_transitions_dropped'],
        'audio_windows_pruned_boxes': pruned_audio_boxes,
    }
    if summary is not None:
        _merge_reconciliation_summary(summary, step)
    return step


_VISUAL_BOX_PATCH_KINDS = frozenset({'ai_chunk', 'keyframe_chunk'})
_DEFAULT_MASK_WIDTH = 768
_DEFAULT_MASK_HEIGHT = 448


def _patch_frame_bounds(patch: dict[str, Any], box: dict[str, Any] | None = None) -> tuple[int, int | None]:
    raw_in = patch.get('in_frame')
    raw_out = patch.get('out_frame')
    min_f = raw_in if type(raw_in) is int and raw_in >= 0 else 0
    max_f = raw_out if type(raw_out) is int and raw_out > min_f else None
    if max_f is None and isinstance(box, dict):
        frames = box.get('frames')
        if type(frames) is int and frames > min_f:
            max_f = frames
    return min_f, max_f


def _validate_patch_visual_boxes_and_lock(
    kind: str | None,
    patch: dict[str, Any],
    *,
    box: dict[str, Any] | None = None,
    updates: dict[str, Any] | None = None,
) -> None:
    """Validate and normalize `visual_boxes` and `lock_to_boxes` on a patch."""
    source = updates if updates is not None else patch
    has_vb_in_source = 'visual_boxes' in source
    has_lock_in_source = 'lock_to_boxes' in source

    if kind is not None and kind not in _VISUAL_BOX_PATCH_KINDS:
        if has_vb_in_source and source.get('visual_boxes') is not None:
            raise StudioError(
                'visual_boxes is only supported on ai_chunk and keyframe_chunk patches.',
                code='invalid_arguments',
            )
        if has_lock_in_source:
            raw_lock = source.get('lock_to_boxes')
            if raw_lock is not None and type(raw_lock) is not bool:
                raise StudioError('lock_to_boxes must be a boolean.', code='invalid_arguments')
            if raw_lock is True:
                raise StudioError(
                    'lock_to_boxes is only supported on ai_chunk and keyframe_chunk patches.',
                    code='invalid_arguments',
                )
        patch.pop('visual_boxes', None)
        patch.pop('lock_to_boxes', None)
        return

    if has_lock_in_source:
        raw_lock = source.get('lock_to_boxes')
        if raw_lock is not None and type(raw_lock) is not bool:
            raise StudioError('lock_to_boxes must be a boolean.', code='invalid_arguments')
        patch['lock_to_boxes'] = bool(raw_lock) if raw_lock is not None else False

    min_f, max_f = _patch_frame_bounds(patch, box)
    if has_vb_in_source:
        raw_vb = source.get('visual_boxes')
        if raw_vb is None:
            patch['visual_boxes'] = None
        else:
            validated = validate_visual_boxes(
                raw_vb,
                min_frame=min_f,
                max_frame=max_f,
                label='visual_boxes',
            )
            patch['visual_boxes'] = validated if validated else None
    elif patch.get('visual_boxes') is not None and (
        updates is not None and ('in_frame' in updates or 'out_frame' in updates)
    ):
        patch['visual_boxes'] = validate_visual_boxes(
            patch['visual_boxes'],
            min_frame=min_f,
            max_frame=max_f,
            label='visual_boxes',
        )

    if patch.get('lock_to_boxes') is True and not has_change_box(patch.get('visual_boxes')):
        raise StudioError(
            'lock_to_boxes=True requires at least one visual box with intent="change".',
            code='invalid_arguments',
        )


def _validate_loop_target(tl: dict[str, Any], idx: int) -> None:
    boxes = tl.get('boxes') or []
    last_idx = _last_clip_index(tl)
    if last_idx is None or idx != last_idx:
        raise StudioError('loop_to_start is only allowed on the last clip.', code='invalid_arguments')
    box = boxes[idx]
    if not isinstance(box, dict):
        raise StudioError('Loop target clip must be a JSON object.', code='invalid_arguments')
    if box.get('imported') is True:
        raise StudioError('loop_to_start is not allowed on an imported last clip.', code='invalid_arguments')
    if box.get('freeze'):
        raise StudioError('loop_to_start is not allowed on a freeze-frame last clip.', code='invalid_arguments')
    if box.get('layers'):
        raise StudioError('loop_to_start is not allowed on a multi-layer last clip.', code='invalid_arguments')


def _cleanup_loop_flags(tl: dict[str, Any]) -> None:
    boxes = tl.get('boxes') or []
    last_idx = _last_clip_index(tl)
    for idx, box in enumerate(boxes):
        if not isinstance(box, dict):
            continue
        if idx != last_idx or box.get('loop_to_start') is not True or _is_loop_disallowed_box(box):
            box.pop('loop_to_start', None)


def _ensure_bible(tl: dict[str, Any]) -> dict[str, Any]:
    bible = tl.get('bible')
    if not isinstance(bible, dict):
        bible = {'entities': [], 'next': 1}
        tl['bible'] = bible
    entities = bible.get('entities')
    if not isinstance(entities, list):
        entities = []
        bible['entities'] = entities
    highest = max(
        (int(item['id'][1:]) for item in entities if isinstance(item, dict) and isinstance(item.get('id'), str) and _ENTITY_ID_RE.fullmatch(item['id'])),
        default=0,
    )
    raw_next = bible.get('next')
    current_next = raw_next if type(raw_next) is int and raw_next >= 1 else 1
    bible['next'] = max(current_next, highest + 1)
    return bible


def _known_entity_ids(tl: dict[str, Any]) -> set[str]:
    bible = tl.get('bible')
    if not isinstance(bible, dict):
        return set()
    return {
        item['id']
        for item in (bible.get('entities') or [])
        if isinstance(item, dict) and isinstance(item.get('id'), str) and _ENTITY_ID_RE.fullmatch(item['id'])
    }


def _validate_picture_slots(pictures: list[str], label: str) -> list[str]:
    if not isinstance(pictures, list) or any(not isinstance(slot, str) or not _PICTURE_SLOT_RE.fullmatch(slot) for slot in pictures):
        raise StudioError(f'{label} must be a list of image slots like image1.', code='invalid_arguments')
    return list(dict.fromkeys(pictures))


def _validate_looks(looks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(looks, list):
        raise StudioError('looks must be a list of {from, description, pictures?} objects.', code='invalid_arguments')
    seen_from: set[str] = set()
    cleaned: list[dict[str, Any]] = []
    for raw in looks:
        if not isinstance(raw, dict):
            raise StudioError('Each look must be a JSON object.', code='invalid_arguments')
        from_box = raw.get('from')
        desc = raw.get('description')
        if not isinstance(from_box, str) or not from_box.strip():
            raise StudioError('Each look requires a non-empty string "from" box id.', code='invalid_arguments')
        if not isinstance(desc, str):
            raise StudioError('Each look requires a string "description".', code='invalid_arguments')
        if from_box in seen_from:
            raise StudioError(f'Duplicate look starting at box {from_box!r}.', code='invalid_arguments')
        seen_from.add(from_box)
        entry = copy.deepcopy(raw)
        if 'pictures' in entry and entry['pictures'] is not None:
            entry['pictures'] = _validate_picture_slots(entry['pictures'], 'look pictures')
        cleaned.append(entry)
    return cleaned


def _promote_cast_memory(box: dict[str, Any]) -> None:
    if box.get('memory') in (None, '', 'scene'):
        box['memory'] = 'cast'


def _validate_story_patch(patch: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(patch, dict) or not patch:
        raise StudioError('set_story requires a non-empty story_patch object.', code='invalid_arguments')
    unknown = sorted(set(patch.keys()) - _STORY_PATCH_FIELDS)
    if unknown:
        raise StudioError(f"Unknown timeline.story field(s): {', '.join(unknown)}.", code='invalid_arguments')
    cleaned: dict[str, Any] = {}
    for key, value in patch.items():
        if key in _STORY_PATCH_STR_FIELDS:
            if not isinstance(value, str):
                raise StudioError(f'story.{key} must be a string.', code='invalid_arguments')
            cleaned[key] = value
        elif key == 'total_seconds':
            if type(value) is not int or not 0 <= value <= 600:
                raise StudioError('story.total_seconds must be an integer between 0 and 600.', code='invalid_arguments')
            cleaned[key] = value
        elif key == 'pacing':
            if not isinstance(value, str) or value not in _STORY_PACING:
                raise StudioError('story.pacing must be one of auto, fast, balanced, slow.', code='invalid_arguments')
            cleaned[key] = value
        elif key == 'clip_count':
            if type(value) is not int or not 0 <= value <= 100:
                raise StudioError('story.clip_count must be an integer between 0 and 100.', code='invalid_arguments')
            cleaned[key] = value
        elif key == 'dialogue_mode':
            if not isinstance(value, str) or value not in _STORY_DIALOGUE_MODES:
                raise StudioError('story.dialogue_mode must be one of auto, none, minimal, dialogue.', code='invalid_arguments')
            cleaned[key] = value
        elif key == 'prompt_detail':
            if not isinstance(value, str) or value not in _STORY_PROMPT_DETAILS:
                raise StudioError('story.prompt_detail must be standard or advanced.', code='invalid_arguments')
            cleaned[key] = value
        elif key == 'idea_images':
            if not isinstance(value, list) or any(not isinstance(entry, dict) for entry in value):
                raise StudioError('story.idea_images must be a list of JSON objects.', code='invalid_arguments')
            cleaned[key] = copy.deepcopy(value)
    return cleaned


def _resolve_movement_id(move: Any) -> str:
    if isinstance(move, dict):
        mid = str(move.get('id') or move.get('movement_id') or '').strip()
        if mid:
            return mid
        move = move.get('movement') or ''
    text = str(move or '').strip()
    if not text:
        return ''
    if text in _MOVEMENT_AXES:
        return text
    return _MOVEMENT_NAME_TO_ID.get(text.lower(), '')


def _can_combine_movements(move_a: Any, move_b: Any) -> tuple[bool, str]:
    id_a = _resolve_movement_id(move_a)
    id_b = _resolve_movement_id(move_b)
    if id_a and id_b and id_a == id_b:
        return False, 'Already selected as primary move'
    axes_a = set(_MOVEMENT_AXES.get(id_a, ()))
    axes_b = set(_MOVEMENT_AXES.get(id_b, ()))
    if not axes_a or not axes_b:
        return True, ''
    if 'lock' in axes_a or 'lock' in axes_b:
        return False, 'Static lock cannot combine with motion'
    if 'rig_attached' in axes_a and 'rig_attached' in axes_b:
        return False, 'Only one body-mounted rig allowed'
    if ('rig_attached' in axes_a and (axes_b & _TRANSLATION_AXES)) or (
        'rig_attached' in axes_b and (axes_a & _TRANSLATION_AXES)
    ):
        return False, 'Attached rig cannot fly independently'
    shared = axes_a & axes_b
    for axis, reason in _AXIS_CLASH_REASONS:
        if axis in shared:
            return False, reason
    return True, ''


def _validate_bridge_camera(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise StudioError('bridge_camera must be a JSON object.', code='invalid_arguments')
    unknown = sorted(set(raw.keys()) - _BRIDGE_CAMERA_FIELDS)
    if unknown:
        raise StudioError(f"Unknown bridge camera field(s): {', '.join(unknown)}.", code='invalid_arguments')
    cleaned: dict[str, str] = {}
    for key, value in raw.items():
        if value is None:
            continue
        if not isinstance(value, str):
            raise StudioError(f'bridge camera.{key} must be a string.', code='invalid_arguments')
        trimmed = value.strip()
        if key in _BRIDGE_CAMERA_SECONDARY_FIELDS and not trimmed:
            continue
        cleaned[key] = trimmed
    speed = cleaned.get('speed', '')
    if speed not in _BRIDGE_CAMERA_SPEEDS:
        raise StudioError('bridge camera.speed must be "", "slow", "normal", or "fast".', code='invalid_arguments')
    amplitude = cleaned.get('amplitude', '')
    if amplitude not in _BRIDGE_CAMERA_AMPLITUDES:
        raise StudioError('bridge camera.amplitude must be "", "small", "normal", or "large".', code='invalid_arguments')
    if cleaned.get('variant_id') and not cleaned.get('movement_id'):
        raise StudioError('bridge camera.variant_id requires camera.movement_id.', code='invalid_arguments')
    if not cleaned.get('movement') and not cleaned.get('movement_id'):
        raise StudioError('bridge_camera requires a non-empty movement or movement_id.', code='invalid_arguments')
    if cleaned.get('secondary_variant_id') and not cleaned.get('secondary_movement_id'):
        raise StudioError('bridge camera.secondary_variant_id requires camera.secondary_movement_id.', code='invalid_arguments')
    if cleaned.get('secondary_direction') and not (cleaned.get('secondary_movement') or cleaned.get('secondary_movement_id')):
        raise StudioError(
            'bridge camera.secondary_direction requires camera.secondary_movement or camera.secondary_movement_id.',
            code='invalid_arguments',
        )
    if cleaned.get('secondary_movement_id') or cleaned.get('secondary_movement'):
        ok, reason = _can_combine_movements(
            {'movement_id': cleaned.get('movement_id', ''), 'movement': cleaned.get('movement', '')},
            {'movement_id': cleaned.get('secondary_movement_id', ''), 'movement': cleaned.get('secondary_movement', '')},
        )
        if not ok:
            raise StudioError(
                f'bridge camera secondary movement conflicts with primary: {reason}.',
                code='invalid_arguments',
            )
    return cleaned


def _bridge_needs_join_bridges_feature(bridge: dict[str, Any]) -> bool:
    if not isinstance(bridge, dict):
        return False
    mode = bridge.get('mode', 'insert')
    if mode in ('flf2va', 'edit'):
        return True
    return bool(
        bridge.get('camera')
        or bridge.get('bypass') is True
        or 'seam_mode' in bridge
        or 'audio_mode' in bridge
    )


def _sync_join_bridges_requires(tl: dict[str, Any]) -> None:
    bridges = tl.get('bridges') or []
    needed = any(_bridge_needs_join_bridges_feature(b) for b in bridges)
    if needed:
        _ensure_requires(tl, _JOIN_BRIDGES_FEATURE)
    else:
        reqs = tl.get('requires')
        if isinstance(reqs, list) and _JOIN_BRIDGES_FEATURE in reqs:
            reqs[:] = [r for r in reqs if r != _JOIN_BRIDGES_FEATURE]
            if not reqs:
                tl.pop('requires', None)


def _cut_transition_visual_active(tr: dict[str, Any] | None) -> bool:
    if not isinstance(tr, dict) or tr.get('bypass') is True:
        return False
    return tr.get('type', 'none') != 'none' and int(tr.get('frames') or 0) > 0


def _sync_cut_transitions_requires(tl: dict[str, Any]) -> None:
    transitions = tl.get('cut_transitions') or []
    if transitions:
        _ensure_requires(tl, _CUT_TRANSITIONS_FEATURE)
    else:
        tl.pop('cut_transitions', None)
        reqs = tl.get('requires')
        if isinstance(reqs, list) and _CUT_TRANSITIONS_FEATURE in reqs:
            reqs[:] = [r for r in reqs if r != _CUT_TRANSITIONS_FEATURE]
            if not reqs:
                tl.pop('requires', None)


def _resolve_bridge_target(tl: dict[str, Any], item: TimelineOperation, payload_before: Any = None) -> tuple[int, dict[str, Any]]:
    boxes = tl.get('boxes') or []
    if payload_before is not None and (not isinstance(payload_before, str) or not payload_before.strip()):
        raise StudioError('bridge.before must be a non-empty box id string.', code='invalid_arguments')
    if item.box_id is not None:
        if not isinstance(item.box_id, str) or not item.box_id.strip():
            raise StudioError('box_id must be a non-empty string.', code='invalid_arguments')
        if payload_before is not None and payload_before != item.box_id:
            raise StudioError('box_id and bridge.before must match when both are provided.', code='invalid_arguments')
        return _find_box(tl, item.box_id)
    if payload_before is not None:
        return _find_box(tl, payload_before)
    explicit_idx = item.box_index if item.box_index is not None else item.index
    if explicit_idx is not None:
        if type(explicit_idx) is not int or not 0 <= explicit_idx < len(boxes):
            raise StudioError(f'Timeline box index {explicit_idx!r} out of range.', code='invalid_arguments')
        box = boxes[explicit_idx]
        if not isinstance(box, dict) or not isinstance(box.get('id'), str) or not box['id']:
            raise StudioError(f'Timeline box at index {explicit_idx} has no valid id.', code='invalid_arguments')
        return explicit_idx, box
    raise StudioError('upsert_bridge requires box_id, box_index, or bridge.before.', code='invalid_arguments')


def _sync_structured_prompts_requires(tl: dict[str, Any]) -> None:
    any_structured = False
    for box in tl.get('boxes') or ():
        if not isinstance(box, dict):
            continue
        if box.get('prompt_spec') is not None:
            any_structured = True
            break
        for layer in box.get('layers') or ():
            if isinstance(layer, dict) and layer.get('prompt_spec') is not None:
                any_structured = True
                break
        if any_structured:
            break
    if any_structured:
        _ensure_requires(tl, _STRUCTURED_PROMPTS_FEATURE)
    else:
        reqs = tl.get('requires')
        if isinstance(reqs, list) and _STRUCTURED_PROMPTS_FEATURE in reqs:
            reqs[:] = [r for r in reqs if r != _STRUCTURED_PROMPTS_FEATURE]
            if not reqs:
                tl.pop('requires', None)


def _shift_shot_clocks_ms(prompt: str, carry_ms: int) -> str:
    if not prompt or carry_ms <= 0:
        return prompt

    def _replace(match: re.Match[str]) -> str:
        prefix, minutes, seconds, millis, comma = match.groups()
        total_ms = int(minutes) * 60000 + int(seconds) * 1000 + int(millis) + carry_ms
        return f'{prefix}{total_ms // 60000:02d}:{(total_ms // 1000) % 60:02d}.{total_ms % 1000:03d}{comma}'

    return _SHOT_CLOCK_RE.sub(_replace, prompt)


def _resolve_prompt_spec_target(
    tl: dict[str, Any],
    box_id: str | None,
    layer_id: str | None,
    op_name: str,
) -> tuple[dict[str, Any], str]:
    if not isinstance(box_id, str) or not box_id.strip():
        raise StudioError(f'{op_name} requires box_id.', code='invalid_arguments', status=400)
    _, box = _find_box(tl, box_id)
    if layer_id is None:
        return box, box_id
    if not isinstance(layer_id, str) or not layer_id.strip():
        raise StudioError(f'{op_name} layer_id must be a non-empty string when provided.', code='invalid_arguments', status=400)
    layers = box.get('layers') or []
    layer = next((l for l in layers if isinstance(l, dict) and l.get('id') == layer_id), None)
    if layer is None:
        raise StudioError(f'Layer {layer_id!r} not found on box {box_id!r}.', code='invalid_arguments', status=400)
    return layer, f'{box_id}/{layer_id}'


def _validate_basic_prompt_spec(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise StudioError('prompt_spec must be a JSON object.', code='invalid_arguments', status=400)
    version = raw.get('version')
    if type(version) is not int or version != 1:
        raise StudioError('prompt_spec.version must be integer 1.', code='invalid_arguments', status=400)
    shots = raw.get('shots')
    if not isinstance(shots, list) or not shots:
        raise StudioError('prompt_spec.shots must be a non-empty list.', code='invalid_arguments', status=400)
    return copy.deepcopy(raw)


def _merge_prompt_spec_patch(existing: dict[str, Any], patch: Any) -> dict[str, Any]:
    if not isinstance(patch, dict) or not patch:
        raise StudioError('patch_prompt_spec requires a non-empty prompt_spec_patch object.', code='invalid_arguments', status=400)
    unknown_top = sorted(set(patch.keys()) - (_PROMPT_SPEC_TOP_PATCH_KEYS | {'shots'}))
    if unknown_top:
        raise StudioError(f"Unknown prompt_spec_patch field(s): {', '.join(unknown_top)}.", code='invalid_arguments', status=400)
    working = copy.deepcopy(existing)
    for key in _PROMPT_SPEC_TOP_PATCH_KEYS:
        if key in patch:
            working[key] = copy.deepcopy(patch[key])
    if 'shots' in patch:
        raw_shots = patch['shots']
        if not isinstance(raw_shots, list):
            raise StudioError('prompt_spec_patch.shots must be a list.', code='invalid_arguments', status=400)
        shots = working.get('shots')
        if not isinstance(shots, list):
            shots = []
            working['shots'] = shots
        by_num = {s['number']: s for s in shots if isinstance(s, dict) and type(s.get('number')) is int}
        for sp in raw_shots:
            if not isinstance(sp, dict):
                raise StudioError('Each shot patch must be a JSON object.', code='invalid_arguments', status=400)
            unknown_shot = sorted(set(sp.keys()) - _PROMPT_SPEC_SHOT_KEYS)
            if unknown_shot:
                raise StudioError(f"Unknown shot patch field(s): {', '.join(unknown_shot)}.", code='invalid_arguments', status=400)
            num = sp.get('number')
            if type(num) is not int or num < 1:
                raise StudioError("Each shot patch requires a positive integer 'number'.", code='invalid_arguments', status=400)
            target = by_num.get(num)
            if target is None:
                target = {'number': num}
                shots.append(target)
                by_num[num] = target
            for scalar in _PROMPT_SPEC_SHOT_SCALARS:
                if scalar in sp:
                    target[scalar] = copy.deepcopy(sp[scalar])
            for nested in _PROMPT_SPEC_SHOT_NESTED:
                if nested in sp:
                    if not isinstance(sp[nested], dict):
                        raise StudioError(f'Shot {num} {nested} patch must be a JSON object.', code='invalid_arguments', status=400)
                    sub = target.get(nested)
                    if not isinstance(sub, dict):
                        sub = {}
                        target[nested] = sub
                    for sub_k, sub_v in sp[nested].items():
                        sub[sub_k] = copy.deepcopy(sub_v)
        shots.sort(key=lambda s: s.get('number', 0) if isinstance(s, dict) else 0)
    return _validate_basic_prompt_spec(working)


def _check_prompt_spec_write_conflict(existing: dict[str, Any], payload: dict[str, Any], target_label: str) -> None:
    """Reject raw `prompt` overwrite on a `prompt_spec`-governed box/layer unless `prompt_spec` changes or detaches."""
    existing_spec = existing.get('prompt_spec')
    if existing_spec is None:
        return
    if 'prompt_spec' in payload:
        incoming_spec = payload['prompt_spec']
        if incoming_spec is None:
            return
        if incoming_spec != existing_spec:
            return
    if 'prompt' in payload and isinstance(payload['prompt'], str) and payload['prompt'] != existing.get('prompt'):
        raise StudioError(
            f'Target {target_label!r} is governed by prompt_spec; refusing raw prompt overwrite. '
            'Use set_prompt_spec, patch_prompt_spec, or detach_prompt_spec instead.',
            code='invalid_arguments',
            status=400,
        )


_EXTEND_GRID_BASE = 5
_EXTEND_GRID_STEP = 17
_EXTEND_MAX_FRAMES = 362
_EXTEND_DEFAULT_CONTEXT = 39
_EXTEND_DEFAULT_HALO_TICKS = 40


def _snap_h3_frames(frames: int, fresh: bool) -> int:
    offset = _EXTEND_GRID_BASE if fresh else 0
    return _EXTEND_GRID_STEP * max(1, round((frames - offset) / _EXTEND_GRID_STEP)) + offset


def _ceil_h3_frames(frames: int, fresh: bool) -> int:
    offset = _EXTEND_GRID_BASE if fresh else 0
    return _EXTEND_GRID_STEP * max(1, math.ceil((frames - offset) / _EXTEND_GRID_STEP)) + offset


def _tokens_for_grid_frames(frames: int) -> int:
    return (frames - _EXTEND_GRID_BASE) // _EXTEND_GRID_STEP * 5 + 2


def _ticks_for_h3_frames(frames: int) -> int:
    return round(frames * 40 / 24)


def _raw_box_frame_count(box: dict[str, Any]) -> int:
    if box.get('frames') is not None:
        raw = box['frames']
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
            raise StudioError('Box frames must be a finite number.', code='invalid_arguments')
        val = round(raw)
    elif box.get('seconds') is not None:
        raw = box['seconds']
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
            raise StudioError('Box seconds must be a finite number.', code='invalid_arguments')
        val = round(raw * 24)
    else:
        raise StudioError(f"Box {box.get('id')!r} requires frames or seconds.", code='invalid_arguments')
    if val < 1:
        raise StudioError(f"Box {box.get('id')!r} must have at least 1 frame.", code='invalid_arguments')
    return int(val)


def _retimed_visible_frames(trimmed: int, box: dict[str, Any]) -> int:
    """Retimed visible frame count matching `_box_visible_frames` in `jobs.py`."""
    if trimmed <= 0:
        return 0
    if isinstance(box.get('freeze'), dict):
        return trimmed
    raw_speed = box.get('speed')
    if type(raw_speed) is not bool and isinstance(raw_speed, (int, float)):
        speed = float(raw_speed)
        if math.isfinite(speed) and 0.25 <= speed <= 4.0 and speed != 1.0:
            return max(1, math.floor(trimmed / speed + 0.5))
    return trimmed


def _extend_box_geometry(tl: dict[str, Any], index: int) -> tuple[int, int, int | None, int, bool]:
    box = tl['boxes'][index]
    fresh = _is_fresh(tl, index)
    freeze = box.get('freeze')
    is_freeze = isinstance(freeze, dict)
    if is_freeze and type(freeze.get('frames')) is int:
        rendered = freeze['frames']
    else:
        raw_f = _raw_box_frame_count(box)
        if box.get('exact') is True or box.get('imported') is True:
            rendered = raw_f
        else:
            rendered = _snap_h3_frames(raw_f, fresh)
    raw_ti = box.get('trim_in')
    if raw_ti is None:
        ti = 0
    elif type(raw_ti) is int and 0 <= raw_ti < rendered:
        ti = raw_ti
    else:
        raise StudioError(f"Box {box.get('id')!r} trim_in ({raw_ti!r}) is out of range.", code='invalid_arguments')
    raw_to = box.get('trim_out')
    if raw_to is not None and (type(raw_to) is not int or not ti < raw_to <= rendered):
        raise StudioError(f"Box {box.get('id')!r} trim_out ({raw_to!r}) is out of range.", code='invalid_arguments')
    eff_to = rendered if raw_to is None else raw_to
    trimmed = max(0, eff_to - ti)
    visible = trimmed if (is_freeze or trimmed <= 0) else _retimed_visible_frames(trimmed, box)
    return rendered, ti, raw_to, visible, fresh


def _resolve_extend_anchor(req_ctx: int, avail_latent: int, gen_new: int, max_frames: int) -> int:
    if type(req_ctx) is not int or req_ctx < _EXTEND_GRID_BASE or (req_ctx - _EXTEND_GRID_BASE) % _EXTEND_GRID_STEP != 0:
        raise StudioError(
            f'context_frames ({req_ctx!r}) must be on the H3 17k+5 grid (>= 5, e.g. 22 or 39).',
            code='invalid_arguments',
        )
    if avail_latent < _EXTEND_GRID_BASE:
        raise StudioError(f'Source clip latent ({avail_latent}f) must be at least 5 frames.', code='invalid_arguments')
    max_avail = _EXTEND_GRID_BASE + _EXTEND_GRID_STEP * ((avail_latent - _EXTEND_GRID_BASE) // _EXTEND_GRID_STEP)
    anchor = min(req_ctx, max_avail)
    while anchor + gen_new > max_frames and anchor >= _EXTEND_GRID_BASE + _EXTEND_GRID_STEP:
        anchor -= _EXTEND_GRID_STEP
    if anchor + gen_new > max_frames:
        raise StudioError(
            f'Generative extend run ({anchor + gen_new} frames) exceeds max_frames ({max_frames}).',
            code='invalid_arguments',
        )
    return anchor


def _shift_non_first_previews(previews: Any, shift: int) -> None:
    for preview in previews or ():
        if not isinstance(preview, dict) or type(preview.get('frame')) is not int:
            continue
        target = preview.get('target') if isinstance(preview.get('target'), dict) else None
        is_first = (target is not None and target.get('kind') == 'first') or (target is None and preview.get('shot') == 1)
        if not is_first:
            preview['frame'] += shift


def _shift_head_extend_coords(tl: dict[str, Any], box: dict[str, Any], shift: int) -> None:
    if type(shift) is not int or shift <= 0 or not isinstance(box, dict):
        return
    for patch in box.get('patches') or ():
        if not isinstance(patch, dict):
            continue
        for key in ('in_frame', 'out_frame', 'snapped_start', 'snapped_end', 'guide_frame'):
            if type(patch.get(key)) is int:
                patch[key] += shift
        raw_guides = patch.get('keyframe_guides')
        if isinstance(raw_guides, list):
            for guide in raw_guides:
                if isinstance(guide, dict) and type(guide.get('frame')) is int:
                    guide['frame'] += shift
        spatial_mask = patch.get('spatial_mask')
        if isinstance(spatial_mask, dict) and isinstance(spatial_mask.get('keyframes'), list):
            for kf in spatial_mask['keyframes']:
                if isinstance(kf, dict) and type(kf.get('frame')) is int:
                    kf['frame'] += shift
        raw_vboxes = patch.get('visual_boxes')
        if isinstance(raw_vboxes, list):
            for vbox in raw_vboxes:
                if isinstance(vbox, dict) and isinstance(vbox.get('keyframes'), list):
                    for kf in vbox['keyframes']:
                        if isinstance(kf, dict) and type(kf.get('frame')) is int:
                            kf['frame'] += shift
    switch = box.get('switch')
    if isinstance(switch, dict) and isinstance(switch.get('cuts'), list):
        for cut in switch['cuts']:
            if isinstance(cut, dict) and type(cut.get('at')) is int:
                cut['at'] += shift
    for change in box.get('plate_changes') or ():
        if isinstance(change, dict) and type(change.get('frame')) is int:
            change['frame'] += shift
    _shift_non_first_previews(box.get('previews'), shift)
    for layer in box.get('layers') or ():
        if isinstance(layer, dict):
            _shift_non_first_previews(layer.get('previews'), shift)
    box_id = box.get('id')
    if isinstance(box_id, str) and box_id and isinstance(tl, dict):
        for other in tl.get('boxes') or ():
            if not isinstance(other, dict):
                continue
            for mem in other.get('memories') or ():
                if isinstance(mem, dict) and mem.get('box') == box_id and type(mem.get('frame')) is int:
                    mem['frame'] += shift
            for layer in other.get('layers') or ():
                if not isinstance(layer, dict):
                    continue
                for mem in layer.get('memories') or ():
                    if isinstance(mem, dict) and mem.get('box') == box_id and type(mem.get('frame')) is int:
                        mem['frame'] += shift
        bible = tl.get('bible')
        if isinstance(bible, dict):
            for entity in bible.get('entities') or ():
                if not isinstance(entity, dict):
                    continue
                for pin in entity.get('pins') or ():
                    if isinstance(pin, dict) and pin.get('box') == box_id and type(pin.get('frame')) is int:
                        pin['frame'] += shift


def _extend_spec_fingerprint(spec: dict[str, Any] | None) -> str | None:
    """Deterministic fingerprint matching h3_continuity.generative_extend.spec_fingerprint."""
    if not isinstance(spec, dict):
        return None
    direction = spec.get('direction')
    gen_new = spec.get('generated_new_frames')
    if direction not in ('head', 'tail') or type(gen_new) is not int or gen_new < 1:
        return None
    canonical = {
        'direction': direction,
        'mode': spec.get('mode') or ('head_precursor' if direction == 'head' else 'tail_continuation'),
        'generated_new_frames': int(gen_new),
        'anchor_context_frames': int(spec.get('anchor_context_frames') or _EXTEND_DEFAULT_CONTEXT),
        'previous_rendered_frames': int(spec.get('previous_rendered_frames') or 0),
        'head_frame_shift': int(spec.get('head_frame_shift') or 0),
        'carry_audio': bool(spec.get('carry_audio', True)),
        'audio_continuation': str(spec.get('audio_continuation') or 'freeze'),
        'audio_feather': int(spec.get('audio_feather') or 0),
        'prompt': str(spec.get('prompt') or ''),
        'seed': spec.get('seed'),
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()[:16]


def _rendered_extend_done_map(source: dict[str, Any] | None) -> dict[str, str]:
    """Extract {box_id: generative_extend_done} from a project/view/document dict containing rendered_extend_done or status.boxes."""
    if not isinstance(source, dict):
        return {}
    result: dict[str, str] = {}
    direct = source.get('rendered_extend_done')
    if isinstance(direct, dict):
        for bid, ge_done in direct.items():
            if isinstance(bid, str) and bid and isinstance(ge_done, str) and ge_done:
                result[bid] = ge_done
    status = source.get('status') if isinstance(source.get('status'), dict) else None
    if isinstance(status, dict):
        for item in status.get('boxes') or ():
            if isinstance(item, dict):
                bid = item.get('id')
                ge_done = item.get('generative_extend_done')
                if isinstance(bid, str) and bid and isinstance(ge_done, str) and ge_done:
                    result[bid] = ge_done
    return result


def _apply_extend_clip_op(
    document: dict[str, Any],
    tl: dict[str, Any],
    item: TimelineOperation,
    *,
    reconciliation_summary: dict[str, Any] | None = None,
    rendered_extend_done: dict[str, str] | None = None,
) -> str:
    boxes = tl.get('boxes') or []
    if not boxes:
        raise StudioError('Timeline has no clips to extend.', code='invalid_arguments')
    if item.box_id is not None:
        if not isinstance(item.box_id, str) or not item.box_id.strip():
            raise StudioError('box_id must be a non-empty string.', code='invalid_arguments')
        idx, box = _find_box(tl, item.box_id)
    else:
        explicit_idx = item.box_index if item.box_index is not None else item.index
        if explicit_idx is None:
            raise StudioError('extend_clip requires box_id or box_index.', code='invalid_arguments')
        if type(explicit_idx) is not int or not 0 <= explicit_idx < len(boxes):
            raise StudioError(f'Timeline box index {explicit_idx!r} out of range.', code='invalid_arguments')
        idx = explicit_idx
        box = boxes[idx]
        if not isinstance(box, dict) or not isinstance(box.get('id'), str) or not box['id']:
            raise StudioError(f'Timeline box at index {idx} has no valid id.', code='invalid_arguments')

    direction = item.direction
    if direction not in ('head', 'tail'):
        raise StudioError("extend_clip requires direction ('head' or 'tail').", code='invalid_arguments')
    delta_frames = item.delta_frames
    if type(delta_frames) is not int or delta_frames < 1:
        raise StudioError('extend_clip requires a positive integer delta_frames (>= 1).', code='invalid_arguments')
    snap_mode = 'grid' if item.snap_mode is None else item.snap_mode
    if snap_mode not in ('grid', 'exact'):
        raise StudioError("extend_clip snap_mode must be 'grid' or 'exact'.", code='invalid_arguments')
    ripple = True if item.ripple is None else item.ripple
    if type(ripple) is not bool:
        raise StudioError('extend_clip ripple must be a boolean.', code='invalid_arguments')

    doc_settings = document.get('settings') if isinstance(document.get('settings'), dict) else {}
    raw_tl_ctx = doc_settings.get('context_frames', _EXTEND_DEFAULT_CONTEXT)
    tl_ctx = (
        raw_tl_ctx
        if type(raw_tl_ctx) is int and raw_tl_ctx >= _EXTEND_GRID_BASE and (raw_tl_ctx - _EXTEND_GRID_BASE) % _EXTEND_GRID_STEP == 0
        else _EXTEND_DEFAULT_CONTEXT
    )
    eff_ctx = tl_ctx if item.context_frames is None else item.context_frames
    if type(eff_ctx) is not int or eff_ctx < _EXTEND_GRID_BASE or (eff_ctx - _EXTEND_GRID_BASE) % _EXTEND_GRID_STEP != 0:
        raise StudioError(
            f'extend_clip context_frames ({eff_ctx!r}) must be on the H3 17k+5 grid (>= 5, e.g. 22 or 39).',
            code='invalid_arguments',
        )
    carry_audio = bool(doc_settings.get('carry_audio', True)) if item.carry_audio is None else item.carry_audio
    if type(carry_audio) is not bool:
        raise StudioError('extend_clip carry_audio must be a boolean.', code='invalid_arguments')
    audio_cont = tl.get('audio_continuation', 'freeze') if item.audio_continuation is None else item.audio_continuation
    if audio_cont not in ('freeze', 'guide'):
        raise StudioError("extend_clip audio_continuation must be 'freeze' or 'guide'.", code='invalid_arguments')
    audio_feather = tl.get('audio_feather', 0) if item.audio_feather is None else item.audio_feather
    if type(audio_feather) is not int or not 0 <= audio_feather <= 16:
        raise StudioError('extend_clip audio_feather must be an integer from 0 to 16.', code='invalid_arguments')
    halo_ticks = _EXTEND_DEFAULT_HALO_TICKS if item.halo_ticks is None else item.halo_ticks
    if type(halo_ticks) is not int or not 0 <= halo_ticks <= 128:
        raise StudioError('extend_clip halo_ticks must be an integer from 0 to 128.', code='invalid_arguments')
    extend_prompt = '' if item.extend_prompt is None else item.extend_prompt
    if not isinstance(extend_prompt, str):
        raise StudioError('extend_clip extend_prompt must be a string.', code='invalid_arguments')
    ext_seed = parse_uint64_seed(item.seed) if item.seed is not None else None

    max_frames = tl.get('max_frames', _EXTEND_MAX_FRAMES) if type(tl.get('max_frames')) is int else _EXTEND_MAX_FRAMES
    rendered, trim_in, raw_trim_out, visible_before, fresh = _extend_box_geometry(tl, idx)
    eff_trim_out = rendered if raw_trim_out is None else raw_trim_out
    has_freeze = isinstance(box.get('freeze'), dict)
    imported = box.get('imported') is True

    if _tracks_enabled(tl):
        clip_start_before = int(box.get('start', 0))
    else:
        clip_start_before = sum(_extend_box_geometry(tl, i)[3] for i in range(idx))
    clip_end_before = clip_start_before + visible_before

    existing_spec = box.get('generative_extend')
    existing_fp = _extend_spec_fingerprint(existing_spec)
    done_fp = (rendered_extend_done or {}).get(box['id']) if rendered_extend_done is not None else _rendered_extend_done_map(document).get(box['id'])
    has_pending = existing_fp is not None and existing_fp != done_fp

    needs_generation = False
    coalescing = False
    mode = 'handle_reveal'
    head_shift = 0
    coord_shift = 0
    gen_new_frames = 0
    gen_new_tokens = 0
    anchor_ctx = 0
    anchor_toks = 0
    run_total = 0
    run_toks = 0
    run_ticks = 0
    prev_rendered_for_spec = rendered
    merged_prompt = extend_prompt
    merged_seed = ext_seed
    new_box_frames = rendered if has_freeze else _raw_box_frame_count(box)

    trimmed_before = max(0, eff_trim_out - trim_in)
    if direction == 'tail':
        avail_tail = max(0, rendered - eff_trim_out)
        revealed = min(delta_frames, avail_tail)
        rem = delta_frames - revealed
        if rem == 0:
            uncovered_end = eff_trim_out + revealed
            new_trim_out = None if uncovered_end >= rendered else uncovered_end
            new_trim_in = trim_in
            trimmed_after = max(0, uncovered_end - new_trim_in)
            source_added = revealed
            visible_after = _retimed_visible_frames(trimmed_after, box)
            added = visible_after - visible_before
        else:
            if imported or has_freeze:
                raise StudioError(
                    'Cannot generatively extend an imported or freeze-frame clip beyond its rendered media handle.',
                    code='invalid_arguments',
                )
            if has_pending:
                existing_dir = existing_spec.get('direction')
                if existing_dir != 'tail':
                    raise StudioError(
                        f"Cannot generatively extend box {box['id']!r} on 'tail' while a pending "
                        f"{existing_dir!r} generative_extend is unrendered; render the pending {existing_dir} extend first.",
                        code='invalid_arguments',
                    )
                existing_prompt = str(existing_spec.get('prompt') or '')
                if existing_prompt and extend_prompt and extend_prompt != existing_prompt:
                    raise StudioError(
                        f"Conflicting extend_prompt for pending 'tail' extend on box {box['id']!r}; "
                        'render the pending extend first or omit the conflicting prompt override.',
                        code='invalid_arguments',
                    )
                merged_prompt = extend_prompt or existing_prompt
                existing_seed = existing_spec.get('seed')
                if existing_seed is not None and ext_seed is not None and ext_seed != existing_seed:
                    raise StudioError(
                        f"Conflicting seed ({ext_seed} != {existing_seed}) for pending 'tail' extend on box {box['id']!r}; "
                        'render the pending extend first or omit the conflicting seed override.',
                        code='invalid_arguments',
                    )
                merged_seed = existing_seed if ext_seed is None else ext_seed
                prev_rendered = existing_spec.get('previous_rendered_frames')
                if type(prev_rendered) is not int or prev_rendered < 1:
                    raise StudioError(
                        f"Pending generative_extend on box {box['id']!r} is missing valid previous_rendered_frames; "
                        'render or clear the pending extend first.',
                        code='invalid_arguments',
                    )
                coalescing = True
                prev_rendered_for_spec = prev_rendered
            needs_generation = True
            mode = 'tail_continuation'
            target_raw = rendered + rem
            cur_grid = _ceil_h3_frames(rendered, fresh)
            grid_target = max(_ceil_h3_frames(target_raw, fresh), cur_grid + _EXTEND_GRID_STEP)
            max_box_frames = max_frames if fresh else (max_frames - tl_ctx)
            if grid_target > max_box_frames:
                raise StudioError(
                    f'Tail-extended clip length ({grid_target} frames) exceeds H3 box limit ({max_box_frames} frames).',
                    code='invalid_arguments',
                )
            anchor_base_grid = _ceil_h3_frames(prev_rendered_for_spec, fresh)
            gen_new_frames = grid_target - anchor_base_grid
            if gen_new_frames < _EXTEND_GRID_STEP or gen_new_frames % _EXTEND_GRID_STEP != 0:
                raise StudioError(
                    f"Pending tail extend on box {box['id']!r} cannot coalesce from "
                    f'previous_rendered_frames={prev_rendered_for_spec} to {grid_target}; render the pending extend first.',
                    code='invalid_arguments',
                )
            gen_new_tokens = (gen_new_frames // _EXTEND_GRID_STEP) * 5
            avail_latent = anchor_base_grid if fresh else (tl_ctx + anchor_base_grid)
            anchor_ctx = _resolve_extend_anchor(eff_ctx, avail_latent, gen_new_frames, max_frames)
            anchor_toks = _tokens_for_grid_frames(anchor_ctx)
            run_total = anchor_ctx + gen_new_frames
            run_toks = _tokens_for_grid_frames(run_total)
            run_ticks = _ticks_for_h3_frames(run_total)
            new_box_frames = grid_target
            new_trim_in = trim_in
            new_trim_out = target_raw if (snap_mode == 'exact' and target_raw < grid_target) else None
            trimmed_after = max(0, (grid_target if new_trim_out is None else new_trim_out) - new_trim_in)
            source_added = trimmed_after - trimmed_before
            visible_after = _retimed_visible_frames(trimmed_after, box)
            added = visible_after - visible_before
    else:
        avail_head = max(0, trim_in)
        revealed = min(delta_frames, avail_head)
        rem = delta_frames - revealed
        if rem == 0:
            new_trim_in = trim_in - revealed
            new_trim_out = raw_trim_out
            trimmed_after = max(0, eff_trim_out - new_trim_in)
            source_added = revealed
            visible_after = _retimed_visible_frames(trimmed_after, box)
            added = visible_after - visible_before
        else:
            if imported or has_freeze:
                raise StudioError(
                    'Cannot generatively pre-extend an imported or freeze-frame clip before frame 0.',
                    code='invalid_arguments',
                )
            if not fresh:
                raise StudioError(
                    'Generative head pre-extend before frame 0 requires a fresh clip (first clip or cut=True); '
                    'reveal within trim_in or extend the preceding clip tail instead.',
                    code='invalid_arguments',
                )
            prev_head_shift = 0
            if has_pending:
                existing_dir = existing_spec.get('direction')
                if existing_dir != 'head':
                    raise StudioError(
                        f"Cannot generatively extend box {box['id']!r} on 'head' while a pending "
                        f"{existing_dir!r} generative_extend is unrendered; render the pending {existing_dir} extend first.",
                        code='invalid_arguments',
                    )
                existing_prompt = str(existing_spec.get('prompt') or '')
                if existing_prompt and extend_prompt and extend_prompt != existing_prompt:
                    raise StudioError(
                        f"Conflicting extend_prompt for pending 'head' extend on box {box['id']!r}; "
                        'render the pending extend first or omit the conflicting prompt override.',
                        code='invalid_arguments',
                    )
                merged_prompt = extend_prompt or existing_prompt
                existing_seed = existing_spec.get('seed')
                if existing_seed is not None and ext_seed is not None and ext_seed != existing_seed:
                    raise StudioError(
                        f"Conflicting seed ({ext_seed} != {existing_seed}) for pending 'head' extend on box {box['id']!r}; "
                        'render the pending extend first or omit the conflicting seed override.',
                        code='invalid_arguments',
                    )
                merged_seed = existing_seed if ext_seed is None else ext_seed
                prev_rendered = existing_spec.get('previous_rendered_frames')
                if type(prev_rendered) is not int or prev_rendered < 1:
                    raise StudioError(
                        f"Pending generative_extend on box {box['id']!r} is missing valid previous_rendered_frames; "
                        'render or clear the pending extend first.',
                        code='invalid_arguments',
                    )
                coalescing = True
                prev_rendered_for_spec = prev_rendered
                prev_head_shift = int(existing_spec.get('head_frame_shift') or 0)
            needs_generation = True
            mode = 'head_precursor'
            additional_gen = _EXTEND_GRID_STEP * max(1, math.ceil(rem / _EXTEND_GRID_STEP))
            cur_grid = _ceil_h3_frames(rendered, True)
            new_box_frames = additional_gen + cur_grid
            if new_box_frames > max_frames:
                raise StudioError(
                    f'Head-extended clip length ({new_box_frames} frames) exceeds H3 box limit ({max_frames} frames).',
                    code='invalid_arguments',
                )
            anchor_base_grid = _ceil_h3_frames(prev_rendered_for_spec, True)
            gen_new_frames = new_box_frames - anchor_base_grid
            if gen_new_frames < _EXTEND_GRID_STEP or gen_new_frames % _EXTEND_GRID_STEP != 0:
                raise StudioError(
                    f"Pending head extend on box {box['id']!r} cannot coalesce from "
                    f'previous_rendered_frames={prev_rendered_for_spec} to {new_box_frames}; render the pending extend first.',
                    code='invalid_arguments',
                )
            gen_new_tokens = (gen_new_frames // _EXTEND_GRID_STEP) * 5
            anchor_ctx = _resolve_extend_anchor(eff_ctx, anchor_base_grid, gen_new_frames, max_frames)
            anchor_toks = _tokens_for_grid_frames(anchor_ctx)
            run_total = anchor_ctx + gen_new_frames
            run_toks = _tokens_for_grid_frames(run_total)
            run_ticks = _ticks_for_h3_frames(run_total)
            coord_shift = additional_gen
            head_shift = prev_head_shift + additional_gen
            shifted_end = eff_trim_out + coord_shift
            new_trim_out = None if shifted_end >= new_box_frames else shifted_end
            new_trim_in = (additional_gen - rem) if snap_mode == 'exact' else 0
            trimmed_after = max(0, (new_box_frames if new_trim_out is None else new_trim_out) - new_trim_in)
            source_added = trimmed_after - trimmed_before
            visible_after = _retimed_visible_frames(trimmed_after, box)
            added = visible_after - visible_before

    if _tracks_enabled(tl):
        track_id = box.get('track')
        if not ripple:
            if direction == 'tail':
                next_starts = [
                    int(other.get('start', 0))
                    for i, other in enumerate(boxes)
                    if i != idx and isinstance(other, dict) and other.get('track') == track_id
                    and int(other.get('start', 0)) >= clip_end_before
                ]
                if next_starts and clip_end_before + added > min(next_starts):
                    raise StudioError(
                        f"Tail extend of {box['id']!r} by {added} frames overlaps clip starting at frame "
                        f'{min(next_starts)} on track {track_id!r}; set ripple=True or shorten delta_frames.',
                        code='invalid_arguments',
                    )
            else:
                new_start = clip_start_before - added
                if new_start < 0:
                    raise StudioError(
                        f"Head extend of {box['id']!r} by {added} frames with ripple=False would place start "
                        f'at {new_start} (< 0); set ripple=True.',
                        code='invalid_arguments',
                    )
                prev_ends = [
                    int(other.get('start', 0)) + _extend_box_geometry(tl, i)[3]
                    for i, other in enumerate(boxes)
                    if i != idx and isinstance(other, dict) and other.get('track') == track_id
                    and int(other.get('start', 0)) < clip_start_before
                ]
                if prev_ends and new_start < max(prev_ends):
                    raise StudioError(
                        f"Head extend of {box['id']!r} by {added} frames with ripple=False overlaps preceding "
                        f'clip ending at frame {max(prev_ends)} on track {track_id!r}; set ripple=True.',
                        code='invalid_arguments',
                    )

    if needs_generation:
        box['frames'] = new_box_frames
        box.pop('seconds', None)
        box.pop('exact', None)
    if new_trim_in > 0:
        box['trim_in'] = new_trim_in
    else:
        box.pop('trim_in', None)
    if new_trim_out is not None:
        box['trim_out'] = new_trim_out
    else:
        box.pop('trim_out', None)

    if coord_shift > 0:
        _shift_head_extend_coords(tl, box, coord_shift)

    if needs_generation:
        req_delta_spec = delta_frames
        eff_added_spec = source_added
        rev_spec = revealed
        if coalescing and isinstance(existing_spec, dict):
            prev_req = existing_spec.get('requested_delta_frames')
            prev_eff = existing_spec.get('effective_added_frames')
            prev_rev = existing_spec.get('revealed_handle_frames')
            if type(prev_req) is int and prev_req > 0:
                req_delta_spec = prev_req + delta_frames
            if type(prev_eff) is int and prev_eff > 0:
                eff_added_spec = prev_eff + source_added
            if type(prev_rev) is int and prev_rev >= 0:
                rev_spec = prev_rev + revealed
        spec: dict[str, Any] = {
            'direction': direction,
            'mode': mode,
            'snap_mode': snap_mode,
            'requested_delta_frames': req_delta_spec,
            'effective_added_frames': eff_added_spec,
            'revealed_handle_frames': rev_spec,
            'generated_new_frames': gen_new_frames,
            'generated_new_tokens': gen_new_tokens,
            'anchor_context_frames': anchor_ctx,
            'anchor_tokens': anchor_toks,
            'run_total_frames': run_total,
            'run_total_tokens': run_toks,
            'run_audio_ticks': run_ticks,
            'previous_rendered_frames': prev_rendered_for_spec,
            'head_frame_shift': head_shift,
            'carry_audio': carry_audio,
            'audio_continuation': audio_cont,
            'audio_feather': audio_feather,
            'halo_ticks': halo_ticks,
        }
        if merged_prompt:
            spec['prompt'] = merged_prompt
        if merged_seed is not None:
            spec['seed'] = merged_seed
        box['generative_extend'] = spec

    if _tracks_enabled(tl):
        track_id = box.get('track')
        if ripple:
            for i, other in enumerate(boxes):
                if i == idx or not isinstance(other, dict) or other.get('track') != track_id:
                    continue
                if int(other.get('start', 0)) >= clip_end_before:
                    other['start'] = int(other.get('start', 0)) + added
        elif direction == 'head':
            box['start'] = clip_start_before - added

    _reconcile_after_clip_op(
        tl,
        affected_tracks=(box.get('track'),),
        summary=reconciliation_summary,
    )

    if ripple:
        marker_origin = clip_start_before if direction == 'head' else clip_end_before
        for marker in tl.get('markers') or ():
            if isinstance(marker, dict) and type(marker.get('frame')) is int and marker['frame'] >= marker_origin:
                marker['frame'] += added

    return f"extend_clip:{box['id']}:{direction}+{added}"


def _patch_channels(patch: dict[str, Any]) -> frozenset[str]:
    """Return the set of channels ('video', 'audio') modified by a patch dict."""
    kind = patch.get('kind') or 'ai_chunk'
    raw_audio_mode = patch.get('audio_mode')
    if raw_audio_mode == 'preserve_source':
        audio_mode = 'keep_original'
    elif raw_audio_mode is None:
        if kind == 'take':
            audio_mode = 'regenerate'
        elif kind == 'audio_patch':
            audio_mode = 'mute'
        else:
            audio_mode = 'keep_original'
    else:
        audio_mode = raw_audio_mode

    channels: set[str] = set()
    if kind != 'audio_patch':
        channels.add('video')
    if kind == 'audio_patch' or audio_mode == 'regenerate':
        channels.add('audio')
    return frozenset(channels)


def _validate_box_patch_channels(box: dict[str, Any]) -> None:
    """Enforce per-channel non-overlapping active patches on a box (video and audio validated independently).

    Active video patches that both define a non-null `spatial_mask` may temporally overlap and composite in
    `box.patches` order; full-frame video patches and all audio-channel patches remain strictly non-overlapping.
    """
    raw_patches = box.get('patches')
    if not isinstance(raw_patches, list):
        return
    active = [
        p for p in raw_patches
        if isinstance(p, dict)
        and not p.get('bypass', False)
        and type(p.get('in_frame')) is int
        and type(p.get('out_frame')) is int
        and p['out_frame'] > p['in_frame']
    ]
    for channel in ('video', 'audio'):
        lane = [p for p in active if channel in _patch_channels(p)]
        lane.sort(key=lambda p: (p['in_frame'], p['out_frame']))
        if channel == 'video':
            max_any: dict[str, Any] | None = None
            max_unmasked: dict[str, Any] | None = None
            for curr in lane:
                curr_masked = curr.get('kind') in ('ai_chunk', 'keyframe_chunk', None) and curr.get('spatial_mask') is not None
                conflict_prev = max_unmasked if curr_masked else max_any
                if conflict_prev is not None and curr['in_frame'] < conflict_prev['out_frame']:
                    raise StudioError(
                        f"Active patches {conflict_prev.get('id')!r} [{conflict_prev['in_frame']}, {conflict_prev['out_frame']}) "
                        f"and {curr.get('id')!r} [{curr['in_frame']}, {curr['out_frame']}) overlap on the {channel} channel.",
                        code='invalid_arguments',
                        status=400,
                    )
                if max_any is None or curr['out_frame'] > max_any['out_frame']:
                    max_any = curr
                if not curr_masked and (max_unmasked is None or curr['out_frame'] > max_unmasked['out_frame']):
                    max_unmasked = curr
        else:
            for prev, curr in zip(lane, lane[1:]):
                if curr['in_frame'] < prev['out_frame']:
                    raise StudioError(
                        f"Active patches {prev.get('id')!r} [{prev['in_frame']}, {prev['out_frame']}) "
                        f"and {curr.get('id')!r} [{curr['in_frame']}, {curr['out_frame']}) overlap on the {channel} channel.",
                        code='invalid_arguments',
                        status=400,
                    )


def _snapshot_clip_placements(tl: dict[str, Any]) -> dict[str, Any]:
    boxes = tl.get('boxes') or []
    is_tracks = _tracks_enabled(tl)
    placements: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    cursor = 0
    for idx, box in enumerate(boxes):
        if not isinstance(box, dict) or not isinstance(box.get('id'), str):
            continue
        fresh = _is_fresh(tl, idx)
        vis = max(0, int(_box_visible_frames(box, fresh=fresh)))
        start = int(box['start']) if is_tracks and type(box.get('start')) is int else cursor
        end = start + vis
        cursor = end
        raw_in = box.get('trim_in')
        trim_in = raw_in if type(raw_in) is int and raw_in > 0 else 0
        rendered = _box_base_frames(box, fresh=fresh) or int(box.get('frames') or 0)
        raw_out = box.get('trim_out')
        trim_out = min(rendered, raw_out) if type(raw_out) is int else rendered
        is_freeze = box.get('freeze') is not None
        speed = 1.0 if is_freeze else float(box.get('speed', 1.0) or 1.0)
        reverse = False if is_freeze else (box.get('reverse') is True)
        item = {
            'id': box['id'],
            'track': box.get('track') or 'legacy',
            'start': start,
            'end': end,
            'visible': vis,
            'trim_in': trim_in,
            'trim_out': trim_out,
            'speed': speed,
            'reverse': reverse,
            'index': idx,
        }
        placements.append(item)
        by_id[item['id']] = item
    track_priority = (
        {
            t['id']: i
            for i, t in enumerate(tl.get('tracks') or [])
            if isinstance(t, dict) and isinstance(t.get('id'), str)
        }
        if is_tracks
        else {}
    )
    switches = [s for s in (tl.get('overlap_switches') or []) if isinstance(s, dict)] if is_tracks else []
    total = max((p['end'] for p in placements), default=0)
    return {
        'placements': placements,
        'by_id': by_id,
        'is_tracks': is_tracks,
        'track_priority': track_priority,
        'switches': switches,
        'total': total,
    }


def _reconcile_markers(
    tl: dict[str, Any],
    before_snapshot: dict[str, Any] | None,
    *,
    ripple: bool = True,
    split_ranges: dict[str, list[dict[str, Any]]] | None = None,
) -> None:
    markers = tl.get('markers')
    if not isinstance(markers, list) or not markers:
        return
    after = _snapshot_clip_placements(tl)
    max_frame = max(0, after['total'] - 1)
    if not ripple or not before_snapshot:
        for marker in markers:
            if not isinstance(marker, dict):
                continue
            raw = marker.get('frame', 0)
            f = round(float(raw)) if _is_finite_number(raw) else 0
            marker['frame'] = max(0, min(max_frame, f))
        markers.sort(key=lambda m: int(m.get('frame', 0)) if isinstance(m, dict) else 0)
        return

    def owner_at(frame: int) -> dict[str, Any] | None:
        if before_snapshot['is_tracks']:
            active = [p for p in before_snapshot['placements'] if p['start'] <= frame < p['end']]
            if not active:
                return None
            priority = before_snapshot['track_priority']
            active.sort(key=lambda p: priority.get(p['track'], -1))
            top = active[-1]
            active_ids = {p['id'] for p in active}
            for sw in before_snapshot['switches']:
                sw_from, sw_to, sw_at = sw.get('from'), sw.get('to'), sw.get('at')
                if (
                    top['id'] in (sw_from, sw_to)
                    and sw_from in active_ids
                    and sw_to in active_ids
                    and _is_finite_number(sw_at)
                ):
                    chosen_id = sw_from if frame < float(sw_at) else sw_to
                    top = next((p for p in active if p['id'] == chosen_id), top)
            return top
        return next((p for p in before_snapshot['placements'] if p['start'] <= frame < p['end']), None)

    def placement_offset_to_media(p: dict[str, Any], offset: int) -> int:
        spd = float(p.get('speed') or 1.0)
        src_off = offset if spd == 1.0 else math.floor(offset * spd + 0.5)
        return (int(p['trim_out']) - 1 - src_off) if p.get('reverse') else (int(p['trim_in']) + src_off)

    def media_to_placement_offset(
        p: dict[str, Any],
        media: int,
        media_in: int | None = None,
        media_out: int | None = None,
    ) -> int:
        spd = float(p.get('speed') or 1.0)
        m_in = int(p['trim_in']) if media_in is None else media_in
        m_out = int(p['trim_out']) if media_out is None else media_out
        src_dist = (m_out - 1 - media) if p.get('reverse') else (media - m_in)
        return src_dist if spd == 1.0 else math.floor(src_dist / spd + 0.5)

    def pick_split_seg(segs: list[dict[str, Any]], media: int) -> dict[str, Any]:
        for s in segs:
            if s['media_in'] <= media < s['media_out']:
                return s
        return min(
            segs,
            key=lambda s: (s['media_in'] - media) if media < s['media_in'] else (media - (s['media_out'] - 1)),
        )

    next_markers: list[dict[str, Any]] = []
    for marker in markers:
        if not isinstance(marker, dict):
            continue
        raw = marker.get('frame', 0)
        f = max(0, round(float(raw))) if _is_finite_number(raw) else 0
        old_p = owner_at(f)
        if old_p is None:
            marker['frame'] = max(0, min(max_frame, f))
            next_markers.append(marker)
            continue

        local_offset = f - old_p['start']
        local_media = placement_offset_to_media(old_p, local_offset)

        split_segs = split_ranges.get(old_p['id']) if split_ranges else None
        if split_segs:
            seg = pick_split_seg(split_segs, local_media)
            child_p = after['by_id'].get(seg['id'])
            if child_p is not None:
                target_off = media_to_placement_offset(child_p, local_media, seg['media_in'], seg['media_out'])
                clamped_off = max(0, min(child_p['visible'] - 1, target_off)) if child_p['visible'] > 0 else 0
                marker['frame'] = max(0, min(max_frame, child_p['start'] + clamped_off))
                next_markers.append(marker)
            continue

        anchor_old = old_p
        new_p = after['by_id'].get(old_p['id'])
        if new_p is None and before_snapshot['is_tracks']:
            priority = before_snapshot['track_priority']
            best = None
            best_pri = -10**9
            for cand in before_snapshot['placements']:
                if cand['id'] == old_p['id']:
                    continue
                if not (cand['start'] <= f < cand['end']):
                    continue
                if cand['id'] not in after['by_id']:
                    continue
                pri = priority.get(cand['track'], -1)
                if pri >= best_pri:
                    best_pri = pri
                    best = cand
            if best is not None:
                anchor_old = best
                new_p = after['by_id'].get(best['id'])

        if new_p is None:
            continue

        anchor_media = placement_offset_to_media(anchor_old, f - anchor_old['start'])
        target_offset = media_to_placement_offset(new_p, anchor_media)
        clamped_off = max(0, min(new_p['visible'] - 1, target_offset)) if new_p['visible'] > 0 else 0
        marker['frame'] = max(0, min(max_frame, new_p['start'] + clamped_off))
        next_markers.append(marker)

    next_markers.sort(key=lambda m: int(m.get('frame', 0)))
    if next_markers:
        tl['markers'] = next_markers
    else:
        tl.pop('markers', None)
    _sync_clip_edits_requires(tl)


_BOX_TRACK_LOCK_OPS = frozenset({
    'delete_box',
    'trim_box',
    'extend_clip',
    'retime_box',
    'reframe_box',
    'split_box',
    'freeze_frame',
    'add_patch',
    'update_patch',
    'remove_patch',
    'upsert_layer',
    'remove_layer',
    'set_scene_map',
    'set_box_cast',
    'set_box_schedule',
    'upsert_bridge',
    'remove_bridge',
    'upsert_cut_transition',
    'remove_cut_transition',
    'set_prompt_spec',
    'patch_prompt_spec',
    'detach_prompt_spec',
    'set_box_loras',
    'set_loop',
})


def _find_track(tl: dict[str, Any], track_id: str | None) -> dict[str, Any] | None:
    if not track_id or not isinstance(tl.get('tracks'), list):
        return None
    return next((t for t in tl['tracks'] if isinstance(t, dict) and t.get('id') == track_id), None)


def _assert_track_unlocked(tl: dict[str, Any], track_id: str | None) -> None:
    track = _find_track(tl, track_id)
    if track is not None and track.get('locked') is True:
        name = track.get('name') or track_id
        raise StudioError(
            f"Track '{name}' ({track_id}) is locked. Unlock it with set_track_lock first.",
            code='track_locked',
            status=409,
            details={'track_id': track_id, 'track_name': name},
        )


def _guard_locked_tracks_for_op(tl: dict[str, Any], item: TimelineOperation) -> None:
    tracks_list = tl.get('tracks')
    if not isinstance(tracks_list, list) or not any(isinstance(t, dict) and t.get('locked') is True for t in tracks_list):
        return
    op = item.op
    if op == 'set_track_lock':
        return
    if op == 'upsert_box':
        payload = item.box if isinstance(item.box, dict) else {}
        box_id = item.box_id or payload.get('id')
        if isinstance(box_id, str) and box_id:
            existing = next((b for b in (tl.get('boxes') or []) if isinstance(b, dict) and b.get('id') == box_id), None)
            if existing is not None:
                _assert_track_unlocked(tl, existing.get('track'))
        if isinstance(payload.get('track'), str):
            _assert_track_unlocked(tl, payload.get('track'))
        return
    if op == 'upsert_bridge':
        raw_bridge = item.bridge if isinstance(item.bridge, dict) else {}
        _, target_box = _resolve_bridge_target(tl, item, raw_bridge.get('before'))
        _assert_track_unlocked(tl, target_box.get('track'))
        return
    if op == 'upsert_cut_transition':
        raw_tr = item.cut_transition if isinstance(item.cut_transition, dict) else {}
        _, target_box = _resolve_bridge_target(tl, item, raw_tr.get('before'))
        _assert_track_unlocked(tl, target_box.get('track'))
        return
    if op == 'remove_cast_entity':
        bible = tl.get('bible')
        entities = bible.get('entities') if isinstance(bible, dict) and isinstance(bible.get('entities'), list) else []
        target_entity = None
        if item.entity_id:
            target_entity = next((e for e in entities if isinstance(e, dict) and e.get('id') == item.entity_id), None)
        elif isinstance(item.name, str) and item.name.strip():
            target_name = item.name.strip().lower()
            target_entity = next(
                (e for e in entities if isinstance(e, dict) and isinstance(e.get('name'), str) and e['name'].strip().lower() == target_name),
                None,
            )
        removed_id = target_entity.get('id') if isinstance(target_entity, dict) else None
        if isinstance(removed_id, str) and removed_id:
            for box in (tl.get('boxes') or []):
                if not isinstance(box, dict):
                    continue
                box_cast = box.get('cast')
                cast_hit = isinstance(box_cast, dict) and any(target == removed_id for target in box_cast.values())
                box_sched = box.get('schedule')
                sched_hit = isinstance(box_sched, dict) and (
                    (isinstance(box_sched.get('entities'), list) and removed_id in box_sched['entities'])
                    or box_sched.get('place') == removed_id
                )
                if cast_hit or sched_hit:
                    _assert_track_unlocked(tl, box.get('track'))
        return
    if op in _BOX_TRACK_LOCK_OPS:
        boxes = tl.get('boxes') or []
        target_box = None
        if isinstance(item.box_id, str) and item.box_id:
            target_box = next((b for b in boxes if isinstance(b, dict) and b.get('id') == item.box_id), None)
        elif item.box_index is not None and 0 <= item.box_index < len(boxes):
            target_box = boxes[item.box_index]
        elif item.index is not None and 0 <= item.index < len(boxes):
            target_box = boxes[item.index]
        elif op == 'set_loop' and boxes:
            last_idx = _last_clip_index(tl)
            if last_idx is not None and 0 <= last_idx < len(boxes):
                target_box = boxes[last_idx]
        if isinstance(target_box, dict):
            _assert_track_unlocked(tl, target_box.get('track'))
        if op == 'set_loop' and item.loop is True:
            for other in boxes:
                if isinstance(other, dict) and other is not target_box and 'loop_to_start' in other:
                    _assert_track_unlocked(tl, other.get('track'))
        return
    if op == 'upsert_audio_clip' and isinstance(item.audio_clip, dict):
        clip = item.audio_clip
        clips = tl.get('audio_clips') or []
        clip_id = item.audio_clip_id or clip.get('id')
        slot = item.audio_slot or clip.get('slot')
        existing = None
        if clip_id:
            existing = next((c for c in clips if isinstance(c, dict) and c.get('id') == clip_id), None)
        elif slot:
            existing = next((c for c in clips if isinstance(c, dict) and c.get('slot') == slot), None)
        audition_only = (
            existing is not None
            and set(clip.keys()) <= {'id', 'slot', 'track', 'muted', 'solo'}
            and ('track' not in clip or clip.get('track') == existing.get('track'))
        )
        if not audition_only:
            if existing is not None:
                _assert_track_unlocked(tl, existing.get('track'))
            if isinstance(clip.get('track'), str):
                _assert_track_unlocked(tl, clip.get('track'))
        return
    if op == 'remove_audio_clip':
        clips = tl.get('audio_clips') or []
        for c in clips:
            if not isinstance(c, dict):
                continue
            if (item.audio_clip_id and c.get('id') == item.audio_clip_id) or (item.audio_slot and c.get('slot') == item.audio_slot):
                _assert_track_unlocked(tl, c.get('track'))


def apply_timeline_operations(
    document: dict[str, Any],
    operations: list[TimelineOperation],
    *,
    compile_mask: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ripple_markers: bool = True,
    reconciliation_summary: dict[str, Any] | None = None,
    rendered_extend_done: dict[str, str] | None = None,
) -> list[str]:
    """Apply typed NLE/settings edits to an authored document dict in-place, preserving uint64 seeds & opaque fields."""
    if not operations:
        raise StudioError('Provide at least one timeline operation.', code='invalid_arguments')
    tl = document.setdefault('timeline', {'version': 1, 'boxes': []})
    if not isinstance(tl, dict):
        raise StudioError('Document timeline must be a JSON object.', code='invalid_document')
    tl.setdefault('boxes', [])
    applied: list[str] = []
    clip_op_ran = False
    patch_touched_box_ids: set[str] = set()
    box_mask_compile_targets: dict[tuple[str, str], tuple[dict[str, Any], dict[str, Any]]] = {}

    for item in operations:
        op = item.op
        _guard_locked_tracks_for_op(tl, item)
        if op == 'set_settings':
            if not isinstance(item.settings, dict) or not item.settings:
                raise StudioError('set_settings requires a non-empty settings object.', code='invalid_arguments')
            doc_settings = document.setdefault('settings', {})
            if not isinstance(doc_settings, dict):
                doc_settings = {}
                document['settings'] = doc_settings
            doc_settings.update(item.settings)
            applied.append('set_settings')

        elif op == 'set_chain_settings':
            if not isinstance(item.chain_settings, dict) or not item.chain_settings:
                raise StudioError('set_chain_settings requires a non-empty chain_settings object.', code='invalid_arguments')
            unknown = sorted(set(item.chain_settings.keys()) - _CHAIN_SETTINGS_FIELDS)
            if unknown:
                raise StudioError(f"Unknown chain_settings field(s): {', '.join(unknown)}.", code='invalid_arguments')
            for key, value in item.chain_settings.items():
                if key == 'context_noise':
                    if value is None or value is False:
                        tl.pop('context_noise', None)
                    elif value is True:
                        tl['context_noise'] = True
                    else:
                        raise StudioError('chain_settings.context_noise must be a boolean.', code='invalid_arguments')
                elif key == 'continuation_guide':
                    if value is None or value is True:
                        tl.pop('continuation_guide', None)
                    elif value is False or value == 'auto':
                        tl['continuation_guide'] = value
                    else:
                        raise StudioError("chain_settings.continuation_guide must be true, false, or 'auto'.", code='invalid_arguments')
                elif key == 'audio_feather':
                    if value is None or (type(value) is int and value == 0):
                        tl.pop('audio_feather', None)
                    elif type(value) is int and 0 < value <= 16:
                        tl['audio_feather'] = value
                    else:
                        raise StudioError('chain_settings.audio_feather must be an integer from 0 to 16.', code='invalid_arguments')
                elif key == 'audio_continuation':
                    if value is None or value == 'freeze':
                        tl.pop('audio_continuation', None)
                    elif value == 'guide':
                        tl['audio_continuation'] = 'guide'
                    else:
                        raise StudioError("chain_settings.audio_continuation must be 'freeze' or 'guide'.", code='invalid_arguments')
                elif key == 'vae_calibrator_strength':
                    if value is None:
                        tl.pop('vae_calibrator_strength', None)
                    elif (type(value) is not bool and isinstance(value, (int, float))
                          and math.isfinite(float(value)) and 0.0 <= float(value) <= 1.0):
                        strength = float(value)
                        if strength == 0.0:
                            tl.pop('vae_calibrator_strength', None)
                        else:
                            tl['vae_calibrator_strength'] = strength
                    else:
                        raise StudioError(
                            'chain_settings.vae_calibrator_strength must be a finite number from 0.0 to 1.0.',
                            code='invalid_arguments',
                        )
                elif key == 'video_slices':
                    if value is None or value == []:
                        tl.pop('video_slices', None)
                    elif isinstance(value, list) and all(isinstance(s, str) and _VIDEO_SLOT_RE.fullmatch(s) for s in value):
                        deduped = sorted(set(value), key=lambda s: int(s[len('video'):]))
                        tl['video_slices'] = deduped
                    else:
                        raise StudioError('chain_settings.video_slices must be a list of video slots like video1.', code='invalid_arguments')
            applied.append('set_chain_settings')

        elif op == 'set_loop':
            if not isinstance(item.loop, bool):
                raise StudioError('set_loop requires a boolean loop value.', code='invalid_arguments')
            boxes = tl['boxes']
            if not boxes:
                raise StudioError('Timeline has no clips to configure loop_to_start.', code='invalid_arguments')
            if item.box_id is not None:
                idx, box = _find_box(tl, item.box_id)
            else:
                explicit_idx = item.box_index if item.box_index is not None else item.index
                if explicit_idx is not None:
                    if not isinstance(explicit_idx, int) or isinstance(explicit_idx, bool) or not 0 <= explicit_idx < len(boxes):
                        raise StudioError(f'Timeline box index {explicit_idx!r} out of range.', code='invalid_arguments')
                    idx = explicit_idx
                    box = boxes[idx]
                else:
                    last_idx = _last_clip_index(tl)
                    if last_idx is None:
                        raise StudioError('Timeline has no clips to configure loop_to_start.', code='invalid_arguments')
                    idx = last_idx
                    box = boxes[idx]
            if item.loop:
                _validate_loop_target(tl, idx)
                for other in boxes:
                    if isinstance(other, dict):
                        other.pop('loop_to_start', None)
                box['loop_to_start'] = True
            else:
                box.pop('loop_to_start', None)
                _cleanup_loop_flags(tl)
            applied.append(f"set_loop:{box['id']}={'on' if item.loop else 'off'}")

        elif op == 'upsert_box':
            before_markers = _snapshot_clip_placements(tl) if ripple_markers and isinstance(tl.get('markers'), list) and tl['markers'] else None
            payload = copy.deepcopy(item.box or {})
            box_id = item.box_id or payload.get('id')
            if not isinstance(box_id, str) or not box_id.strip():
                raise StudioError('upsert_box requires box_id (or box.id).', code='invalid_arguments')
            payload['id'] = box_id
            requested_loop = None
            if 'loop_to_start' in payload:
                raw_loop = payload.pop('loop_to_start')
                if raw_loop is not None and not isinstance(raw_loop, bool):
                    raise StudioError('box.loop_to_start must be a boolean.', code='invalid_arguments')
                requested_loop = raw_loop
            has_color = 'color' in payload
            normalized_color = _normalize_box_color(payload.pop('color'), f'box:{box_id}') if has_color else None
            if item.seed is not None:
                payload['seed'] = parse_uint64_seed(item.seed)
            else:
                _normalize_seed_in_dict(payload)
            if 'patches' in payload and payload['patches'] is not None:
                if not isinstance(payload['patches'], list):
                    raise StudioError(f'box:{box_id} patches must be a list.', code='invalid_arguments')
                for patch_item in payload['patches']:
                    if isinstance(patch_item, dict):
                        _normalize_seed_in_dict(patch_item)
            boxes = tl['boxes']
            existing_idx = next((i for i, b in enumerate(boxes) if isinstance(b, dict) and b.get('id') == box_id), None)
            old_track = boxes[existing_idx].get('track') if existing_idx is not None else None
            if existing_idx is not None:
                existing = boxes[existing_idx]
                _check_prompt_spec_write_conflict(existing, payload, f'box:{box_id}')
                detaching_spec = 'prompt_spec' in payload and payload['prompt_spec'] is None
                if detaching_spec:
                    payload.pop('prompt_spec', None)
                elif 'prompt_spec' in payload:
                    payload['prompt_spec'] = _validate_basic_prompt_spec(payload['prompt_spec'])
                clearing_loras = 'lora_overrides' in payload and not payload['lora_overrides']
                if clearing_loras:
                    payload.pop('lora_overrides', None)
                elif 'lora_overrides' in payload:
                    payload['lora_overrides'] = _validate_lora_overrides(payload['lora_overrides'], f'box:{box_id}')
                candidate = copy.deepcopy(existing)
                candidate.update(payload)
                if detaching_spec:
                    candidate.pop('prompt_spec', None)
                if clearing_loras:
                    candidate.pop('lora_overrides', None)
                if requested_loop is False:
                    candidate.pop('loop_to_start', None)
                elif requested_loop is True:
                    candidate['loop_to_start'] = True
                if has_color:
                    if normalized_color is None:
                        candidate.pop('color', None)
                    else:
                        candidate['color'] = normalized_color
                if 'disabled' in payload and payload['disabled'] is False:
                    candidate.pop('disabled', None)
                elif 'disabled' in payload and payload['disabled'] is None:
                    candidate.pop('disabled', None)
                candidate_fresh = _box_is_fresh_with_candidate(tl, existing_idx, candidate, replacing=True)
                _validate_box_freeze_and_trims(candidate, f'box:{box_id}', fresh=candidate_fresh)
                if 'patches' in payload and payload['patches'] is not None:
                    seen_patch_ids: set[str] = set()
                    box_limit = _box_base_frames(candidate, fresh=candidate_fresh)
                    for patch_item in candidate['patches']:
                        _validate_patch_object(patch_item, limit=box_limit, require_bounds=True)
                        pid = patch_item['id']
                        if pid in seen_patch_ids:
                            raise StudioError(f'Duplicate patch id {pid!r} on box {box_id!r}.', code='invalid_arguments')
                        seen_patch_ids.add(pid)
                    _validate_box_patch_channels(candidate)
                    patch_touched_box_ids.add(box_id)
                existing.clear()
                existing.update(candidate)
                target_idx = existing_idx
            else:
                if 'prompt_spec' in payload:
                    if payload['prompt_spec'] is None:
                        payload.pop('prompt_spec', None)
                    else:
                        payload['prompt_spec'] = _validate_basic_prompt_spec(payload['prompt_spec'])
                if 'lora_overrides' in payload:
                    if not payload['lora_overrides']:
                        payload.pop('lora_overrides', None)
                    else:
                        payload['lora_overrides'] = _validate_lora_overrides(payload['lora_overrides'], f'box:{box_id}')
                if requested_loop is True:
                    payload['loop_to_start'] = True
                if has_color and normalized_color is not None:
                    payload['color'] = normalized_color
                if 'disabled' in payload and (payload['disabled'] is False or payload['disabled'] is None):
                    payload.pop('disabled', None)
                insert_idx = item.index if item.index is not None else item.box_index
                candidate_fresh = _box_is_fresh_with_candidate(tl, insert_idx, payload, replacing=False)
                _validate_box_freeze_and_trims(payload, f'box:{box_id}', fresh=candidate_fresh)
                if 'patches' in payload and payload['patches'] is not None:
                    seen_patch_ids: set[str] = set()
                    box_limit = _box_base_frames(payload, fresh=candidate_fresh)
                    for patch_item in payload['patches']:
                        _validate_patch_object(patch_item, limit=box_limit, require_bounds=True)
                        pid = patch_item['id']
                        if pid in seen_patch_ids:
                            raise StudioError(f'Duplicate patch id {pid!r} on box {box_id!r}.', code='invalid_arguments')
                        seen_patch_ids.add(pid)
                    _validate_box_patch_channels(payload)
                    patch_touched_box_ids.add(box_id)
                if insert_idx is not None and 0 <= insert_idx <= len(boxes):
                    boxes.insert(insert_idx, payload)
                    target_idx = insert_idx
                else:
                    boxes.append(payload)
                    target_idx = len(boxes) - 1
            new_track = tl['boxes'][target_idx].get('track') if 0 <= target_idx < len(tl['boxes']) else None
            _reconcile_after_clip_op(
                tl,
                affected_tracks=(old_track, new_track),
                validate_loop_idx=target_idx if requested_loop is True else None,
                summary=reconciliation_summary,
            )
            clip_op_ran = True
            if before_markers is not None:
                _reconcile_markers(tl, before_markers, ripple=True)
            applied.append(f'upsert_box:{box_id}')

        elif op == 'delete_box':
            if not item.box_id:
                raise StudioError('delete_box requires box_id.', code='invalid_arguments')
            before_markers = _snapshot_clip_placements(tl) if ripple_markers and isinstance(tl.get('markers'), list) and tl['markers'] else None
            idx, deleted_box = _find_box(tl, item.box_id)
            deleted_track = deleted_box.get('track')
            next_box = _next_box_after_delete(tl, idx)
            next_id = next_box.get('id') if isinstance(next_box, dict) and isinstance(next_box.get('id'), str) and next_box['id'] else None
            tl['boxes'].pop(idx)
            cast_result = _reconcile_cast_memory_on_delete(tl, item.box_id, next_id)
            if reconciliation_summary is not None:
                _merge_reconciliation_summary(
                    reconciliation_summary,
                    {
                        'cast_memory_pins_removed': cast_result['pins_removed'],
                        'cast_memory_looks_rebased': cast_result['looks_rebased'],
                        'cast_memory_looks_dropped': cast_result['looks_dropped'],
                    },
                )
            for key in [k for k in box_mask_compile_targets if k[0] == item.box_id]:
                box_mask_compile_targets.pop(key, None)
            _reconcile_after_clip_op(
                tl,
                affected_tracks=(deleted_track,),
                summary=reconciliation_summary,
            )
            clip_op_ran = True
            if before_markers is not None:
                _reconcile_markers(tl, before_markers, ripple=True)
            applied.append(f'delete_box:{item.box_id}')

        elif op == 'trim_box':
            if not item.box_id:
                raise StudioError('trim_box requires box_id.', code='invalid_arguments')
            before_markers = _snapshot_clip_placements(tl) if ripple_markers and isinstance(tl.get('markers'), list) and tl['markers'] else None
            idx, box = _find_box(tl, item.box_id)
            candidate = copy.deepcopy(box)
            if item.trim_in is not None:
                if item.trim_in < 0:
                    raise StudioError('trim_in must be >= 0.', code='invalid_arguments')
                candidate['trim_in'] = item.trim_in
            if item.clear_trim_out:
                candidate.pop('trim_out', None)
            elif item.trim_out is not None:
                if item.trim_out <= (candidate.get('trim_in') or 0):
                    raise StudioError('trim_out must exceed trim_in.', code='invalid_arguments')
                candidate['trim_out'] = item.trim_out
            _validate_box_freeze_and_trims(candidate, f'box:{item.box_id}', fresh=_is_fresh(tl, idx))
            box.clear()
            box.update(candidate)
            _reconcile_after_clip_op(
                tl,
                affected_tracks=(box.get('track'),),
                summary=reconciliation_summary,
            )
            clip_op_ran = True
            if before_markers is not None:
                _reconcile_markers(tl, before_markers, ripple=True)
            applied.append(f'trim_box:{item.box_id}')

        elif op == 'extend_clip':
            applied.append(
                _apply_extend_clip_op(
                    document,
                    tl,
                    item,
                    reconciliation_summary=reconciliation_summary,
                    rendered_extend_done=rendered_extend_done,
                )
            )
            clip_op_ran = True

        elif op == 'retime_box':
            if not item.box_id:
                raise StudioError('retime_box requires box_id.', code='invalid_arguments')
            _, box = _find_box(tl, item.box_id)
            if box.get('freeze') is not None:
                raise StudioError('retime_box is unavailable on freeze-frame clips.', code='invalid_arguments')
            before_markers = _snapshot_clip_placements(tl) if ripple_markers and isinstance(tl.get('markers'), list) and tl['markers'] else None
            if item.reset_retime:
                box.pop('speed', None)
                box.pop('reverse', None)
                box.pop('audio_pitch_preserve', None)
            else:
                if (
                    item.speed is None
                    and item.reverse is None
                    and item.audio_pitch_preserve is None
                ):
                    raise StudioError(
                        'retime_box requires at least one of speed, reverse, audio_pitch_preserve, or reset_retime=True.',
                        code='invalid_arguments',
                    )
                if item.speed is not None:
                    if type(item.speed) is bool or not math.isfinite(float(item.speed)):
                        raise StudioError('speed must be a finite number between 0.25 and 4.0.', code='invalid_arguments')
                    spd = float(item.speed)
                    if spd < 0.25 or spd > 4.0:
                        raise StudioError('speed must be between 0.25 and 4.0.', code='invalid_arguments')
                    if spd == 1.0:
                        box.pop('speed', None)
                    else:
                        box['speed'] = spd
                if item.reverse is not None:
                    if item.reverse:
                        box['reverse'] = True
                    else:
                        box.pop('reverse', None)
                if item.audio_pitch_preserve is not None:
                    eff_spd = float(box.get('speed', 1.0) or 1.0)
                    if item.audio_pitch_preserve is False and abs(eff_spd - 1.0) > 1e-6:
                        box['audio_pitch_preserve'] = False
                    else:
                        box.pop('audio_pitch_preserve', None)
                if abs(float(box.get('speed', 1.0) or 1.0) - 1.0) <= 1e-6:
                    box.pop('audio_pitch_preserve', None)
            _reconcile_after_clip_op(
                tl,
                affected_tracks=(box.get('track'),),
                summary=reconciliation_summary,
            )
            clip_op_ran = True
            if before_markers is not None:
                _reconcile_markers(tl, before_markers, ripple=True)
            applied.append(f'retime_box:{item.box_id}')

        elif op == 'reframe_box':
            if not item.box_id:
                raise StudioError('reframe_box requires box_id.', code='invalid_arguments')
            raw_cx = 0.0 if item.crop_x is None else item.crop_x
            if type(raw_cx) is bool or not math.isfinite(float(raw_cx)):
                raise StudioError('reframe_box requires crop_x as a finite number between -1.0 and 1.0.', code='invalid_arguments')
            cx = float(raw_cx)
            if cx < -1.0 or cx > 1.0:
                raise StudioError('crop_x must be between -1.0 and 1.0.', code='invalid_arguments')
            _, box = _find_box(tl, item.box_id)
            if abs(cx) < 1e-6:
                box.pop('crop_x', None)
            else:
                box['crop_x'] = round(cx, 4)
            _sync_clip_edits_requires(tl)
            applied.append(f'reframe_box:{item.box_id}')

        elif op == 'split_box':
            if not item.box_id or not item.new_box_id or item.frame is None or item.frame <= 0:
                raise StudioError('split_box requires box_id, new_box_id, and positive clip-local frame.', code='invalid_arguments')
            if item.new_box_id in _used_timeline_ids(tl):
                raise StudioError(f'Box id {item.new_box_id!r} already exists.', code='invalid_arguments')
            before_markers = _snapshot_clip_placements(tl) if ripple_markers and isinstance(tl.get('markers'), list) and tl['markers'] else None
            idx, left = _find_box(tl, item.box_id)
            was_loop_closing = bool(left.get('loop_to_start') is True) and idx == _last_clip_index(tl)
            old_trim_in = int(left.get('trim_in') or 0)
            rendered = _box_base_frames(left, fresh=_is_fresh(tl, idx)) or int(left.get('frames') or 0)
            old_trim_out = int(left['trim_out']) if left.get('trim_out') is not None else rendered
            is_freeze = left.get('freeze') is not None
            spd = 1.0 if is_freeze else float(left.get('speed', 1.0) or 1.0)
            rev = False if is_freeze else (left.get('reverse') is True)
            scaled_offset = item.frame if spd == 1.0 else math.floor(item.frame * spd + 0.5)
            split_at = (old_trim_out - scaled_offset) if rev else (old_trim_in + scaled_offset)
            if split_at <= old_trim_in or (old_trim_out > 0 and split_at >= old_trim_out):
                raise StudioError('split frame must lie strictly inside the clip visible range.', code='invalid_arguments')
            right = copy.deepcopy(left)
            right['id'] = item.new_box_id
            right['cut'] = True
            if rendered > 0:
                right['frames'] = rendered
                right.pop('seconds', None)
                if is_freeze or left.get('exact') or (not left.get('imported') and rendered != _snap_frames(rendered, True)):
                    right['exact'] = True
            right.pop('first', None)
            right.pop('generative_extend', None)
            right.pop('layers', None)
            right.pop('switch', None)
            if isinstance(left.get('patches'), list) and left['patches']:
                split_left_patches, split_right_patches = _split_patches_at(
                    tl,
                    left['patches'],
                    split_at,
                    allocated={item.new_box_id},
                )
                left_patches = split_right_patches if rev else split_left_patches
                right_patches = split_left_patches if rev else split_right_patches
                if left_patches:
                    left['patches'] = left_patches
                else:
                    left.pop('patches', None)
                if right_patches:
                    right['patches'] = right_patches
                else:
                    right.pop('patches', None)
            if rev:
                left['trim_in'] = split_at
                if left.get('trim_out') is not None:
                    left['trim_out'] = old_trim_out
                if old_trim_in > 0:
                    right['trim_in'] = old_trim_in
                else:
                    right.pop('trim_in', None)
                right['trim_out'] = split_at
                left_src_len = max(1, old_trim_out - split_at)
            else:
                left['trim_out'] = split_at
                right['trim_in'] = split_at
                if left.get('trim_out') is not None and old_trim_out != rendered:
                    right['trim_out'] = old_trim_out
                elif 'trim_out' in right and old_trim_out == rendered:
                    right.pop('trim_out', None)
                left_src_len = max(1, split_at - old_trim_in)
            left_vis = left_src_len if spd == 1.0 else max(1, math.floor(left_src_len / spd + 0.5))
            if _tracks_enabled(tl) and type(left.get('start')) is int:
                right['start'] = left['start'] + left_vis
            if item.seed is not None:
                right['seed'] = parse_uint64_seed(item.seed)
            if item.source_take:
                right['source_take'] = item.source_take
                left.setdefault('source_take', item.source_take)
            right.setdefault('source_box', left.get('source_box') or left['id'])
            left.pop('loop_to_start', None)
            if was_loop_closing and not _is_loop_disallowed_box(right):
                right['loop_to_start'] = True
            else:
                right.pop('loop_to_start', None)
            split_window_sec = (split_at if (not rev and spd == 1.0) else left_vis) / 24.0
            _split_audio_windows(tl, left['id'], left['id'], right['id'], split_window_sec, preserve_offset=True)
            tl['boxes'].insert(idx + 1, right)
            if _tracks_enabled(tl) and isinstance(left.get('track'), str):
                _retarget_split_overlap_switches(tl, left['id'], [left['id'], right['id']])
            _reconcile_after_clip_op(
                tl,
                affected_tracks=(left.get('track'),),
                summary=reconciliation_summary,
            )
            clip_op_ran = True
            if before_markers is not None:
                old_out_bound = int(old_trim_out) if old_trim_out is not None else max(split_at + 1, old_trim_in + _box_visible_frames(right, fresh=_is_fresh(tl, idx + 1)) + item.frame)
                _reconcile_markers(
                    tl,
                    before_markers,
                    ripple=True,
                    split_ranges={
                        item.box_id: (
                            [
                                {'id': item.box_id, 'media_in': split_at, 'media_out': old_out_bound},
                                {'id': item.new_box_id, 'media_in': old_trim_in, 'media_out': split_at},
                            ]
                            if rev
                            else [
                                {'id': item.box_id, 'media_in': old_trim_in, 'media_out': split_at},
                                {'id': item.new_box_id, 'media_in': split_at, 'media_out': old_out_bound},
                            ]
                        ),
                    },
                )
            applied.append(f'split_box:{item.box_id}->{item.new_box_id}')

        elif op == 'freeze_frame':
            if not item.box_id:
                raise StudioError('freeze_frame requires box_id.', code='invalid_arguments')
            before_markers = _snapshot_clip_placements(tl) if ripple_markers and isinstance(tl.get('markers'), list) and tl['markers'] else None
            idx, box = _find_box(tl, item.box_id)
            candidate = copy.deepcopy(box)
            if item.freeze is None:
                candidate.pop('freeze', None)
            else:
                candidate['freeze'] = copy.deepcopy(item.freeze)
                candidate.pop('loop_to_start', None)
            _validate_box_freeze_and_trims(candidate, f'box:{item.box_id}', fresh=_is_fresh(tl, idx))
            box.clear()
            box.update(candidate)
            _reconcile_after_clip_op(
                tl,
                affected_tracks=(box.get('track'),),
                summary=reconciliation_summary,
            )
            clip_op_ran = True
            if before_markers is not None:
                _reconcile_markers(tl, before_markers, ripple=True)
            applied.append(f'freeze_frame:{item.box_id}')

        elif op == 'add_patch':
            if not item.box_id or not isinstance(item.patch, dict) or not item.patch.get('id'):
                raise StudioError('add_patch requires box_id and patch object with id.', code='invalid_arguments')
            idx, box = _find_box(tl, item.box_id)
            patch = copy.deepcopy(item.patch)
            _normalize_seed_in_dict(patch)
            explicit_nonnull_mask = 'spatial_mask' in patch and patch.get('spatial_mask') is not None
            _validate_patch_object(patch, limit=_box_base_frames(box, fresh=_is_fresh(tl, idx)), require_bounds=True)
            _validate_patch_visual_boxes_and_lock(patch.get('kind'), patch, box=box)
            patches = box.setdefault('patches', [])
            if any(isinstance(p, dict) and p.get('id') == patch['id'] for p in patches):
                raise StudioError(f"Patch id {patch['id']!r} already exists on box {item.box_id!r}.", code='invalid_arguments')
            patches.append(patch)
            if patch.get('lock_to_boxes') is True and not explicit_nonnull_mask:
                box_mask_compile_targets[(item.box_id, patch['id'])] = (box, patch)
            patch_touched_box_ids.add(item.box_id)
            _ensure_requires(tl, 'clip-edits-1')
            applied.append(f"add_patch:{item.box_id}/{patch['id']}")

        elif op == 'update_patch':
            pid = item.patch_id or (item.patch or {}).get('id')
            if not item.box_id or not pid or not isinstance(item.patch, dict):
                raise StudioError('update_patch requires box_id, patch_id, and patch fields.', code='invalid_arguments')
            idx, box = _find_box(tl, item.box_id)
            patches = box.get('patches') or []
            target_patch = next((p for p in patches if isinstance(p, dict) and p.get('id') == pid), None)
            if target_patch is None:
                raise StudioError(f'Patch {pid!r} not found on box {item.box_id!r}.', code='invalid_arguments')
            updates = copy.deepcopy(item.patch)
            _normalize_seed_in_dict(updates)
            next_kind = updates.get('kind', target_patch.get('kind'))
            was_box_locked = target_patch.get('lock_to_boxes') is True
            explicit_mask_in_updates = 'spatial_mask' in updates
            explicit_nonnull_mask = explicit_mask_in_updates and updates.get('spatial_mask') is not None
            candidate = copy.deepcopy(target_patch)
            candidate.update(updates)
            if explicit_nonnull_mask and 'lock_to_boxes' not in updates and was_box_locked:
                candidate['lock_to_boxes'] = False
            if was_box_locked and updates.get('lock_to_boxes') is False and not explicit_mask_in_updates:
                candidate['spatial_mask'] = None
            will_recompile = (
                candidate.get('lock_to_boxes') is True
                and not explicit_nonnull_mask
                and (
                    not was_box_locked
                    or 'visual_boxes' in updates
                    or 'in_frame' in updates
                    or 'out_frame' in updates
                    or updates.get('lock_to_boxes') is True
                    or candidate.get('spatial_mask') is None
                )
            )
            _validate_patch_object(
                candidate,
                limit=_box_base_frames(box, fresh=_is_fresh(tl, idx)),
                require_bounds=False,
                skip_spatial_mask=will_recompile,
            )
            _validate_patch_visual_boxes_and_lock(next_kind, candidate, box=box, updates=updates)
            target_patch.clear()
            target_patch.update(candidate)
            if target_patch.get('lock_to_boxes') is True:
                if explicit_nonnull_mask:
                    box_mask_compile_targets.pop((item.box_id, pid), None)
                elif will_recompile:
                    box_mask_compile_targets[(item.box_id, pid)] = (box, target_patch)
            else:
                box_mask_compile_targets.pop((item.box_id, pid), None)
            patch_touched_box_ids.add(item.box_id)
            _ensure_requires(tl, 'clip-edits-1')
            applied.append(f'update_patch:{item.box_id}/{pid}')

        elif op == 'remove_patch':
            if not item.box_id or not item.patch_id:
                raise StudioError('remove_patch requires box_id and patch_id.', code='invalid_arguments')
            _, box = _find_box(tl, item.box_id)
            patches = box.get('patches') or []
            remaining = [p for p in patches if not (isinstance(p, dict) and p.get('id') == item.patch_id)]
            if len(remaining) == len(patches):
                raise StudioError(f'Patch {item.patch_id!r} not found on box {item.box_id!r}.', code='invalid_arguments')
            if remaining:
                box['patches'] = remaining
            else:
                box.pop('patches', None)
            box_mask_compile_targets.pop((item.box_id, item.patch_id), None)
            applied.append(f'remove_patch:{item.box_id}/{item.patch_id}')

        elif op == 'add_marker':
            if not isinstance(item.marker, dict) or not isinstance(item.marker.get('id'), str) or not item.marker['id'].strip():
                raise StudioError('add_marker requires marker object with id and frame.', code='invalid_arguments')
            frame = item.marker.get('frame')
            if type(frame) is not int or frame < 0:
                raise StudioError('add_marker requires marker.frame to be a non-negative integer.', code='invalid_arguments')
            markers = tl.setdefault('markers', [])
            marker = copy.deepcopy(item.marker)
            existing = next((m for m in markers if isinstance(m, dict) and m.get('id') == marker['id']), None)
            if existing is not None:
                existing.update(marker)
            else:
                markers.append(marker)
            _ensure_requires(tl, 'clip-edits-1')
            applied.append(f"add_marker:{marker['id']}")

        elif op == 'remove_marker':
            if not item.marker_id:
                raise StudioError('remove_marker requires marker_id.', code='invalid_arguments')
            markers = tl.get('markers') or []
            remaining = [m for m in markers if not (isinstance(m, dict) and m.get('id') == item.marker_id)]
            if len(remaining) == len(markers):
                raise StudioError(f'Marker {item.marker_id!r} not found.', code='invalid_arguments')
            tl['markers'] = remaining
            applied.append(f'remove_marker:{item.marker_id}')

        elif op == 'upsert_layer':
            if not item.box_id or not isinstance(item.layer, dict):
                raise StudioError('upsert_layer requires box_id and layer object.', code='invalid_arguments')
            _, box = _find_box(tl, item.box_id)
            layer = copy.deepcopy(item.layer)
            lid = item.layer_id or layer.get('id')
            if not isinstance(lid, str) or not lid.strip():
                raise StudioError('upsert_layer requires layer_id (or layer.id).', code='invalid_arguments')
            layer['id'] = lid
            if item.seed is not None:
                layer['seed'] = parse_uint64_seed(item.seed)
            else:
                _normalize_seed_in_dict(layer)
            layers = box.setdefault('layers', [])
            existing = next((l for l in layers if isinstance(l, dict) and l.get('id') == lid), None)
            if existing is not None:
                _check_prompt_spec_write_conflict(existing, layer, f'layer:{item.box_id}/{lid}')
                detaching_spec = 'prompt_spec' in layer and layer['prompt_spec'] is None
                if detaching_spec:
                    layer.pop('prompt_spec', None)
                elif 'prompt_spec' in layer:
                    layer['prompt_spec'] = _validate_basic_prompt_spec(layer['prompt_spec'])
                existing.update(layer)
                if detaching_spec:
                    existing.pop('prompt_spec', None)
            else:
                if 'prompt_spec' in layer:
                    if layer['prompt_spec'] is None:
                        layer.pop('prompt_spec', None)
                    else:
                        layer['prompt_spec'] = _validate_basic_prompt_spec(layer['prompt_spec'])
                layers.append(layer)
            if item.switch is not None:
                box['switch'] = copy.deepcopy(item.switch)
            box.pop('loop_to_start', None)
            _ensure_requires(tl, 'video-layers-1')
            _sync_structured_prompts_requires(tl)
            applied.append(f'upsert_layer:{item.box_id}/{lid}')

        elif op == 'remove_layer':
            if not item.box_id or not item.layer_id:
                raise StudioError('remove_layer requires box_id and layer_id.', code='invalid_arguments')
            _, box = _find_box(tl, item.box_id)
            layers = box.get('layers') or []
            remaining = [l for l in layers if not (isinstance(l, dict) and l.get('id') == item.layer_id)]
            if len(remaining) == len(layers):
                raise StudioError(f'Layer {item.layer_id!r} not found on box {item.box_id!r}.', code='invalid_arguments')
            if remaining:
                box['layers'] = remaining
            else:
                box.pop('layers', None)
                box.pop('switch', None)
            _sync_structured_prompts_requires(tl)
            applied.append(f'remove_layer:{item.box_id}/{item.layer_id}')

        elif op == 'upsert_audio_clip':
            if not isinstance(item.audio_clip, dict):
                raise StudioError('upsert_audio_clip requires audio_clip object.', code='invalid_arguments')
            clip = copy.deepcopy(item.audio_clip)
            clips = tl.setdefault('audio_clips', [])
            clip_id = item.audio_clip_id or clip.get('id')
            slot = item.audio_slot or clip.get('slot')
            existing = None
            if clip_id:
                existing = next((c for c in clips if isinstance(c, dict) and c.get('id') == clip_id), None)
            elif slot:
                existing = next((c for c in clips if isinstance(c, dict) and c.get('slot') == slot), None)
            had_box_windows = isinstance(existing, dict) and 'box_windows' in existing and existing['box_windows'] is not None
            supplied_box_windows = 'box_windows' in clip
            unlocked_clip_ref: str | None = None

            if existing is not None:
                if item.audio_slot and 'slot' not in clip:
                    clip['slot'] = item.audio_slot
                old_source_start = existing.get('source_start')
                explicit_kfs = 'volume_keyframes' in clip
                explicit_fades = 'fade_in_sec' in clip or 'fade_out_sec' in clip
                candidate = copy.deepcopy(existing)
                candidate.update(clip)
                slot = candidate.get('slot') or slot
                placement_or_source_changed = any(
                    candidate.get(k) != existing.get(k) for k in _AUDIO_LOCK_SENSITIVE_FIELDS
                )
                new_dur = candidate.get('duration')
                valid_dur = (
                    isinstance(new_dur, (int, float))
                    and type(new_dur) is not bool
                    and math.isfinite(float(new_dur))
                    and float(new_dur) > 0.0
                )
                if not explicit_fades and valid_dur:
                    cur_in = float(candidate.get('fade_in_sec', 0.0) or 0.0)
                    cur_out = float(candidate.get('fade_out_sec', 0.0) or 0.0)
                    total_fade = cur_in + cur_out
                    if total_fade > float(new_dur) + 1e-9 and total_fade > 0.0:
                        scale = float(new_dur) / total_fade
                        clamped_in = round(cur_in * scale, 4)
                        clamped_out = round(cur_out * scale, 4)
                        if clamped_in + clamped_out > float(new_dur):
                            clamped_out = max(0.0, round(float(new_dur) - clamped_in, 4))
                        if clamped_in > 0.0:
                            candidate['fade_in_sec'] = clamped_in
                        else:
                            candidate.pop('fade_in_sec', None)
                        if clamped_out > 0.0:
                            candidate['fade_out_sec'] = clamped_out
                        else:
                            candidate.pop('fade_out_sec', None)
                if not explicit_kfs and isinstance(candidate.get('volume_keyframes'), list) and len(candidate['volume_keyframes']) > 0:
                    new_source_start = candidate.get('source_start')
                    valid_old_src = (
                        isinstance(old_source_start, (int, float))
                        and type(old_source_start) is not bool
                        and math.isfinite(float(old_source_start))
                    )
                    valid_new_src = (
                        isinstance(new_source_start, (int, float))
                        and type(new_source_start) is not bool
                        and math.isfinite(float(new_source_start))
                    )
                    src_shift = (float(old_source_start) - float(new_source_start)) if (valid_old_src and valid_new_src) else 0.0
                    if abs(src_shift) > 1e-9 or 'duration' in clip:
                        kept_kfs: list[dict[str, float]] = []
                        for kf in candidate['volume_keyframes']:
                            if not isinstance(kf, dict):
                                continue
                            raw_t = kf.get('t_sec')
                            raw_db = kf.get('gain_db')
                            if (
                                type(raw_t) is bool
                                or not isinstance(raw_t, (int, float))
                                or not math.isfinite(float(raw_t))
                                or type(raw_db) is bool
                                or not isinstance(raw_db, (int, float))
                                or not math.isfinite(float(raw_db))
                            ):
                                continue
                            t_val = float(raw_t) + src_shift
                            if t_val < -1e-6 or (valid_dur and t_val > float(new_dur) + 1e-6):
                                continue
                            clamped_t = max(0.0, min(float(new_dur), t_val)) if valid_dur else max(0.0, t_val)
                            rounded_t = round(clamped_t, 4)
                            safe_t = min(float(new_dur), rounded_t) if valid_dur else rounded_t
                            kept_kfs.append({
                                't_sec': max(0.0, safe_t),
                                'gain_db': round(max(_AUDIO_GAIN_MIN_DB, min(_AUDIO_GAIN_MAX_DB, float(raw_db))), 3),
                            })
                        kept_kfs.sort(key=lambda item_kf: item_kf['t_sec'])
                        if len(kept_kfs) > _AUDIO_VOLUME_KEYFRAMES_MAX:
                            kept_kfs = kept_kfs[:_AUDIO_VOLUME_KEYFRAMES_MAX]
                        if kept_kfs:
                            candidate['volume_keyframes'] = kept_kfs
                        else:
                            candidate.pop('volume_keyframes', None)
            else:
                candidate = copy.deepcopy(clip)
                if candidate.get('file'):
                    if not slot:
                        slot = _free_audio_slot(tl)
                    elif slot in _WIRED_AUDIO_SLOTS:
                        raise StudioError(
                            f'Uploaded audio clip cannot use wired input slot {slot!r}; '
                            'use @audio4+ or omit slot to auto-allocate from @audio4+.',
                            code='invalid_arguments',
                        )
                    candidate['slot'] = slot
                elif item.audio_slot and 'slot' not in candidate:
                    candidate['slot'] = item.audio_slot
                placement_or_source_changed = False

            if supplied_box_windows:
                if candidate.get('box_windows') is None:
                    candidate.pop('box_windows', None)
                    if had_box_windows:
                        unlocked_clip_ref = str(candidate.get('id') or candidate.get('slot') or clip_id or slot or 'unknown')
                else:
                    _validate_audio_box_windows(tl, candidate, replacing=existing)
            elif had_box_windows and placement_or_source_changed:
                candidate.pop('box_windows', None)
                unlocked_clip_ref = str(candidate.get('id') or candidate.get('slot') or clip_id or slot or 'unknown')

            # Validate and normalize optional per-clip audio mixing fields (`audio-mix-1`).
            _validate_and_normalize_audio_clip_mix(candidate)
            if existing is not None:
                existing.clear()
                existing.update(candidate)
                target_clip = existing
            else:
                clips.append(candidate)
                target_clip = candidate
            # A recording that keeps playing while an inserted bridge plays needs a reader that knows the setting.
            if target_clip.get('through_bridges') is True:
                _ensure_requires(tl, 'audio-through-bridges-1')
            _sync_audio_mix_requires(tl)
            _sync_box_audio_windows_requires(tl)
            if unlocked_clip_ref is not None and reconciliation_summary is not None:
                _merge_reconciliation_summary(
                    reconciliation_summary,
                    {'audio_windows_unlocked': [unlocked_clip_ref]},
                )
            applied.append(f'upsert_audio_clip:{clip_id or slot or "new"}')

        elif op == 'remove_audio_clip':
            if not item.audio_clip_id and not item.audio_slot:
                raise StudioError('remove_audio_clip requires audio_clip_id or audio_slot.', code='invalid_arguments')
            clips = tl.get('audio_clips') or []
            if item.audio_clip_id:
                remaining = [c for c in clips if not (isinstance(c, dict) and c.get('id') == item.audio_clip_id)]
            else:
                remaining = [c for c in clips if not (isinstance(c, dict) and c.get('slot') == item.audio_slot)]
            if len(remaining) == len(clips):
                raise StudioError('Matching audio clip not found.', code='invalid_arguments')
            tl['audio_clips'] = remaining
            _sync_audio_mix_requires(tl)
            _sync_box_audio_windows_requires(tl)
            applied.append(f'remove_audio_clip:{item.audio_clip_id or item.audio_slot}')

        elif op == 'set_scene_map':
            if not item.box_id:
                raise StudioError('set_scene_map requires box_id.', code='invalid_arguments')
            _, box = _find_box(tl, item.box_id)
            if item.scene_map is None:
                box.pop('scene_map', None)
            else:
                box['scene_map'] = copy.deepcopy(item.scene_map)
                _ensure_requires(tl, 'scene-map-1')
            applied.append(f'set_scene_map:{item.box_id}')

        elif op == 'upsert_cast_entity':
            if not item.entity_id and not (isinstance(item.name, str) and item.name.strip()):
                raise StudioError('upsert_cast_entity requires entity_id or a non-empty name.', code='invalid_arguments')
            if item.entity_id is not None and not _ENTITY_ID_RE.fullmatch(item.entity_id):
                raise StudioError(f'Invalid entity_id {item.entity_id!r}; expected format like e1.', code='invalid_arguments')
            if item.name is not None and not item.name.strip():
                raise StudioError('Cast entity name must be non-empty.', code='invalid_arguments')
            validated_pictures = _validate_picture_slots(item.pictures, 'entity pictures') if item.pictures is not None else None
            validated_looks = _validate_looks(item.looks) if item.looks is not None else None

            bible = _ensure_bible(tl)
            entities = bible['entities']
            existing = None
            if item.entity_id:
                existing = next((e for e in entities if isinstance(e, dict) and e.get('id') == item.entity_id), None)
            elif item.name:
                target_name = item.name.strip().lower()
                existing = next(
                    (e for e in entities if isinstance(e, dict) and isinstance(e.get('name'), str) and e['name'].strip().lower() == target_name),
                    None,
                )

            if existing is not None:
                if item.name is not None:
                    existing['name'] = item.name.strip()
                if item.kind is not None:
                    existing['kind'] = item.kind
                    if item.kind != 'character':
                        existing.pop('voice_clip', None)
                if item.description is not None:
                    existing['description'] = item.description
                if item.voice is not None:
                    existing['voice'] = item.voice
                if validated_pictures is not None:
                    existing['pictures'] = validated_pictures
                if validated_looks is not None:
                    existing['looks'] = validated_looks
                existing.setdefault('pictures', [])
                existing.setdefault('looks', [])
                existing.setdefault('description', '')
                eid = existing['id']
            else:
                if not item.name or not item.name.strip():
                    raise StudioError('upsert_cast_entity requires a non-empty name when creating a new entity.', code='invalid_arguments')
                if item.entity_id:
                    eid = item.entity_id
                    bible['next'] = max(bible['next'], int(eid[1:]) + 1)
                else:
                    eid = f"e{bible['next']}"
                    bible['next'] = bible['next'] + 1
                new_entity: dict[str, Any] = {
                    'id': eid,
                    'kind': item.kind or 'character',
                    'name': item.name.strip(),
                    'pictures': validated_pictures if validated_pictures is not None else [],
                    'description': item.description if item.description is not None else '',
                    'looks': validated_looks if validated_looks is not None else [],
                }
                if item.voice is not None:
                    new_entity['voice'] = item.voice
                entities.append(new_entity)
            applied.append(f'upsert_cast_entity:{eid}')

        elif op == 'remove_cast_entity':
            if not item.entity_id and not (isinstance(item.name, str) and item.name.strip()):
                raise StudioError('remove_cast_entity requires entity_id or name.', code='invalid_arguments')
            bible = tl.get('bible')
            entities = bible.get('entities') if isinstance(bible, dict) and isinstance(bible.get('entities'), list) else []
            match_idx = None
            if item.entity_id:
                match_idx = next((i for i, e in enumerate(entities) if isinstance(e, dict) and e.get('id') == item.entity_id), None)
            elif item.name:
                target_name = item.name.strip().lower()
                match_idx = next(
                    (i for i, e in enumerate(entities) if isinstance(e, dict) and isinstance(e.get('name'), str) and e['name'].strip().lower() == target_name),
                    None,
                )
            if match_idx is None:
                raise StudioError(f'Cast entity {item.entity_id or item.name!r} not found.', code='invalid_arguments')
            removed = entities.pop(match_idx)
            removed_id = removed.get('id')
            if isinstance(removed_id, str):
                for box in tl['boxes']:
                    if not isinstance(box, dict):
                        continue
                    box_cast = box.get('cast')
                    if isinstance(box_cast, dict):
                        cleaned_cast = {label: target for label, target in box_cast.items() if target != removed_id}
                        if cleaned_cast != box_cast:
                            box['cast'] = cleaned_cast
                    box_sched = box.get('schedule')
                    if isinstance(box_sched, dict):
                        if isinstance(box_sched.get('entities'), list):
                            box_sched['entities'] = [eid for eid in box_sched['entities'] if eid != removed_id]
                        if box_sched.get('place') == removed_id:
                            box_sched['place'] = None
            applied.append(f'remove_cast_entity:{removed_id or item.name}')

        elif op == 'set_bible_style':
            if not isinstance(item.style_look, str):
                raise StudioError('set_bible_style requires style_look string.', code='invalid_arguments')
            bible = _ensure_bible(tl)
            bible['style'] = {'look': item.style_look}
            applied.append('set_bible_style')

        elif op == 'set_box_cast':
            if not item.box_id or not isinstance(item.cast, dict):
                raise StudioError('set_box_cast requires box_id and a cast mapping.', code='invalid_arguments')
            _, box = _find_box(tl, item.box_id)
            known_ids = _known_entity_ids(tl)
            validated_cast: dict[str, str] = {}
            for label, target_id in item.cast.items():
                if not isinstance(label, str) or not label.strip():
                    raise StudioError('Cast subject labels must be non-empty strings.', code='invalid_arguments')
                if not isinstance(target_id, str) or not _ENTITY_ID_RE.fullmatch(target_id):
                    raise StudioError(f'Invalid cast target entity id {target_id!r}; expected format like e1.', code='invalid_arguments')
                if target_id not in known_ids:
                    raise StudioError(
                        f'Cast entity {target_id!r} not found in timeline.bible; create it with upsert_cast_entity first.',
                        code='invalid_arguments',
                    )
                validated_cast[label] = target_id
            if item.merge:
                merged = dict(box.get('cast') or {})
                merged.update(validated_cast)
                box['cast'] = merged
            else:
                box['cast'] = validated_cast
            if box['cast'] and item.promote_memory:
                _promote_cast_memory(box)
            applied.append(f'set_box_cast:{item.box_id}')

        elif op == 'set_box_schedule':
            if not item.box_id:
                raise StudioError('set_box_schedule requires box_id.', code='invalid_arguments')
            _, box = _find_box(tl, item.box_id)
            if item.schedule is None:
                box.pop('schedule', None)
            else:
                if not isinstance(item.schedule, dict):
                    raise StudioError('schedule must be a JSON object with entities and optional place.', code='invalid_arguments')
                unknown = sorted(set(item.schedule.keys()) - {'entities', 'place'})
                if unknown:
                    raise StudioError(f"Unknown schedule field(s): {', '.join(unknown)}.", code='invalid_arguments')
                raw_entities = item.schedule.get('entities', [])
                if not isinstance(raw_entities, list):
                    raise StudioError('schedule.entities must be a list of entity ids.', code='invalid_arguments')
                known_ids = _known_entity_ids(tl)
                deduped_entities: list[str] = []
                for eid in raw_entities:
                    if not isinstance(eid, str) or not _ENTITY_ID_RE.fullmatch(eid):
                        raise StudioError(f'Invalid schedule entity id {eid!r}; expected format like e1.', code='invalid_arguments')
                    if eid not in known_ids:
                        raise StudioError(
                            f'Schedule entity {eid!r} not found in timeline.bible; create it with upsert_cast_entity first.',
                            code='invalid_arguments',
                        )
                    if eid not in deduped_entities:
                        deduped_entities.append(eid)
                raw_place = item.schedule.get('place')
                if raw_place is not None:
                    if not isinstance(raw_place, str) or not _ENTITY_ID_RE.fullmatch(raw_place):
                        raise StudioError(f'Invalid schedule place id {raw_place!r}; expected format like e1.', code='invalid_arguments')
                    if raw_place not in known_ids:
                        raise StudioError(
                            f'Schedule place {raw_place!r} not found in timeline.bible; create it with upsert_cast_entity first.',
                            code='invalid_arguments',
                        )
                box['schedule'] = {'entities': deduped_entities, 'place': raw_place}
                if (deduped_entities or raw_place) and item.promote_memory:
                    _promote_cast_memory(box)
            applied.append(f'set_box_schedule:{item.box_id}')

        elif op == 'set_story':
            validated_story = _validate_story_patch(item.story_patch)
            story = tl.get('story')
            if not isinstance(story, dict):
                story = {}
                tl['story'] = story
            story.update(validated_story)
            applied.append('set_story')

        elif op == 'upsert_bridge':
            raw_bridge: dict[str, Any] = {}
            if item.bridge is not None:
                if not isinstance(item.bridge, dict):
                    raise StudioError('bridge must be a JSON object.', code='invalid_arguments')
                unknown = sorted(set(item.bridge.keys()) - _BRIDGE_FIELDS)
                if unknown:
                    raise StudioError(f"Unknown bridge field(s): {', '.join(unknown)}.", code='invalid_arguments')
                raw_bridge = copy.deepcopy(item.bridge)
            idx, box = _resolve_bridge_target(tl, item, raw_bridge.get('before'))
            box_id = box['id']
            prev_idx = _previous_index(tl, idx, adjacent=True)
            if prev_idx is None:
                raise StudioError(
                    f'Bridge before box {box_id!r} requires an immediately preceding clip on the same track.',
                    code='invalid_arguments',
                )
            if not _is_fresh(tl, idx):
                raise StudioError(
                    f'Bridge before box {box_id!r} requires a clip starting with cut=True (not continuing the previous clip).',
                    code='invalid_arguments',
                )
            bridges = tl.get('bridges')
            if not isinstance(bridges, list):
                bridges = []
                tl['bridges'] = bridges
            existing_idx = next((i for i, b in enumerate(bridges) if isinstance(b, dict) and b.get('before') == box_id), None)
            existing = bridges[existing_idx] if existing_idx is not None else None
            existing_mode = existing.get('mode', 'insert') if existing is not None else None
            if item.bridge_mode is not None:
                mode = item.bridge_mode
            elif 'mode' in raw_bridge and raw_bridge['mode'] is not None:
                mode = raw_bridge['mode']
            elif existing_mode in _BRIDGE_MODES:
                mode = existing_mode
            else:
                mode = 'insert'
            if not isinstance(mode, str) or mode not in _BRIDGE_MODES:
                raise StudioError('bridge_mode must be insert, flf2va, or edit.', code='invalid_arguments')
            same_mode = existing is not None and existing_mode == mode

            entry: dict[str, Any] = {'before': box_id, 'mode': mode}
            if mode == 'edit':
                if item.bridge_frames is not None or 'frames' in raw_bridge:
                    raise StudioError(
                        'edit bridge uses left_frames/right_frames (left/right), not bridge_frames (frames).',
                        code='invalid_arguments',
                    )
                left = (
                    item.left_frames if item.left_frames is not None
                    else raw_bridge.get('left', existing.get('left') if same_mode else None)
                )
                right = (
                    item.right_frames if item.right_frames is not None
                    else raw_bridge.get('right', existing.get('right') if same_mode else None)
                )
                if left is None and right is None:
                    left, right = 14, 15
                elif left is None or right is None:
                    raise StudioError(
                        'edit bridge requires both left_frames and right_frames (or omit both to default to 14 and 15).',
                        code='invalid_arguments',
                    )
                if type(left) is not int or type(right) is not int:
                    raise StudioError('edit bridge left_frames and right_frames must be integers.', code='invalid_arguments')
                if left < 1 or right < 1:
                    raise StudioError('edit bridge left_frames and right_frames must each be >= 1.', code='invalid_arguments')
                total_edit = left + right
                if not _BRIDGE_MIN_FRAMES <= total_edit <= _BRIDGE_MAX_FRAMES:
                    raise StudioError(
                        f'edit bridge left_frames + right_frames must be between {_BRIDGE_MIN_FRAMES} and {_BRIDGE_MAX_FRAMES}.',
                        code='invalid_arguments',
                    )
                before_vis = _box_visible_frames(tl['boxes'][prev_idx], fresh=_is_fresh(tl, prev_idx))
                after_vis = _box_visible_frames(box, fresh=_is_fresh(tl, idx))
                if before_vis > 0 and before_vis - left < 1:
                    raise StudioError(
                        f'edit bridge left_frames ({left}) must leave at least 1 surviving frame in preceding box ({before_vis} visible).',
                        code='invalid_arguments',
                    )
                min_after = 2 if _is_loop_closing(tl, idx) else 1
                if after_vis > 0 and after_vis - right < min_after:
                    raise StudioError(
                        f'edit bridge right_frames ({right}) must leave at least {min_after} surviving frame(s) in box {box_id!r} ({after_vis} visible).',
                        code='invalid_arguments',
                    )
                entry['left'] = left
                entry['right'] = right
            else:
                if item.left_frames is not None or item.right_frames is not None or 'left' in raw_bridge or 'right' in raw_bridge:
                    raise StudioError(
                        f'{mode} bridge uses bridge_frames (frames), not left_frames/right_frames.',
                        code='invalid_arguments',
                    )
                frames = (
                    item.bridge_frames if item.bridge_frames is not None
                    else raw_bridge.get('frames', existing.get('frames') if same_mode else (29 if mode == 'insert' else 37))
                )
                if type(frames) is not int:
                    raise StudioError(f'{mode} bridge_frames must be an integer.', code='invalid_arguments')
                if mode == 'insert' and frames not in _INSERT_BRIDGE_FRAMES:
                    raise StudioError('insert bridge_frames must be 12, 29, or 46.', code='invalid_arguments')
                if mode == 'flf2va' and not _BRIDGE_MIN_FRAMES <= frames <= _BRIDGE_MAX_FRAMES:
                    raise StudioError(
                        f'flf2va bridge_frames must be between {_BRIDGE_MIN_FRAMES} and {_BRIDGE_MAX_FRAMES}.',
                        code='invalid_arguments',
                    )
                entry['frames'] = frames

            raw_seam = item.seam_mode if item.seam_mode is not None else raw_bridge.get('seam_mode')
            if mode == 'insert':
                if raw_seam is not None:
                    raise StudioError('seam_mode is only supported on flf2va and edit bridges, not insert.', code='invalid_arguments')
            else:
                seam = (
                    raw_seam if raw_seam is not None
                    else (existing.get('seam_mode') if existing and existing_mode in ('flf2va', 'edit') and existing.get('seam_mode') is not None else 'auto')
                )
                if not isinstance(seam, str) or seam not in _BRIDGE_SEAM_MODES:
                    raise StudioError('seam_mode must be auto, motion_blur, rack_focus, or foreground_pass.', code='invalid_arguments')
                entry['seam_mode'] = seam

            raw_audio = item.bridge_audio_mode if item.bridge_audio_mode is not None else raw_bridge.get('audio_mode')
            if mode == 'edit':
                audio_mode = (
                    raw_audio if raw_audio is not None
                    else (existing.get('audio_mode') if existing and existing_mode == 'edit' and existing.get('audio_mode') is not None else 'keep_original')
                )
                if not isinstance(audio_mode, str) or audio_mode not in _BRIDGE_AUDIO_MODES:
                    raise StudioError('bridge_audio_mode must be keep_original or regenerate.', code='invalid_arguments')
                entry['audio_mode'] = audio_mode
            else:
                if raw_audio is not None and raw_audio != 'regenerate':
                    raise StudioError(
                        f'bridge_audio_mode={raw_audio!r} is only supported on edit bridges; {mode} bridges always regenerate audio.',
                        code='invalid_arguments',
                    )

            raw_seed = (
                item.seed if item.seed is not None
                else (raw_bridge['seed'] if 'seed' in raw_bridge else (existing.get('seed') if existing else None))
            )
            if raw_seed is not None:
                entry['seed'] = parse_uint64_seed(raw_seed)

            raw_prompt = (
                item.bridge_prompt if item.bridge_prompt is not None
                else (raw_bridge['prompt'] if 'prompt' in raw_bridge else (existing.get('prompt', '') if existing else ''))
            )
            if raw_prompt is None:
                raw_prompt = ''
            if not isinstance(raw_prompt, str):
                raise StudioError('bridge_prompt must be a string.', code='invalid_arguments')
            entry['prompt'] = raw_prompt

            if item.bridge_camera is not None:
                entry['camera'] = _validate_bridge_camera(item.bridge_camera)
            elif 'camera' in raw_bridge:
                if raw_bridge['camera'] is not None:
                    entry['camera'] = _validate_bridge_camera(raw_bridge['camera'])
            elif existing and existing.get('camera') is not None:
                entry['camera'] = copy.deepcopy(existing['camera'])

            if item.bypass is not None:
                raw_bypass = item.bypass
            elif 'bypass' in raw_bridge:
                raw_bypass = raw_bridge['bypass']
            elif existing and 'bypass' in existing:
                raw_bypass = existing['bypass']
            else:
                raw_bypass = None
            if raw_bypass is not None:
                if not isinstance(raw_bypass, bool):
                    raise StudioError('bypass must be a boolean.', code='invalid_arguments')
                if raw_bypass is True:
                    entry['bypass'] = True
                elif mode in ('flf2va', 'edit'):
                    entry['bypass'] = False

            if entry.get('bypass') is not True:
                existing_tr = next(
                    (tr for tr in (tl.get('cut_transitions') or []) if isinstance(tr, dict) and tr.get('before') == box_id),
                    None,
                )
                if _cut_transition_visual_active(existing_tr):
                    raise StudioError(
                        f'Active AI bridge before box {box_id!r} conflicts with an active visual cut transition on the same cut: '
                        'bypass or remove the visual transition, or set bypass=true on the bridge.',
                        code='invalid_arguments',
                    )

            if existing_idx is not None:
                bridges[existing_idx] = entry
            else:
                bridges.append(entry)
            _sync_join_bridges_requires(tl)
            applied.append(f'upsert_bridge:{box_id}')

        elif op == 'remove_bridge':
            if item.box_id is not None:
                if not isinstance(item.box_id, str) or not item.box_id.strip():
                    raise StudioError('remove_bridge requires a non-empty box_id or box_index.', code='invalid_arguments')
                target_before = item.box_id
            else:
                explicit_idx = item.box_index if item.box_index is not None else item.index
                if explicit_idx is None:
                    raise StudioError('remove_bridge requires box_id or box_index.', code='invalid_arguments')
                boxes = tl.get('boxes') or []
                if type(explicit_idx) is not int or not 0 <= explicit_idx < len(boxes):
                    raise StudioError(f'Timeline box index {explicit_idx!r} out of range.', code='invalid_arguments')
                box_obj = boxes[explicit_idx]
                if not isinstance(box_obj, dict) or not isinstance(box_obj.get('id'), str) or not box_obj['id']:
                    raise StudioError(f'Timeline box at index {explicit_idx} has no valid id.', code='invalid_arguments')
                target_before = box_obj['id']
            bridges = tl.get('bridges') or []
            remaining = [b for b in bridges if not (isinstance(b, dict) and b.get('before') == target_before)]
            if len(remaining) == len(bridges):
                raise StudioError(f'Bridge before box {target_before!r} not found.', code='invalid_arguments')
            tl['bridges'] = remaining
            _sync_join_bridges_requires(tl)
            applied.append(f'remove_bridge:{target_before}')

        elif op == 'upsert_cut_transition':
            raw_tr = item.cut_transition
            if raw_tr is not None:
                if not isinstance(raw_tr, dict):
                    raise StudioError('cut_transition must be an object.', code='invalid_arguments')
                unknown = sorted(set(raw_tr) - _CUT_TRANSITION_FIELDS)
                if unknown:
                    raise StudioError(
                        f'Unknown cut_transition field(s): {", ".join(unknown)}.',
                        code='invalid_arguments',
                    )
            else:
                raw_tr = {}

            idx, box = _resolve_bridge_target(tl, item, raw_tr.get('before'))
            box_id = box['id']
            prev_idx = _previous_index(tl, idx, adjacent=True)
            if prev_idx is None:
                raise StudioError(
                    f'Cut transition into box {box_id!r} needs an abutting preceding clip on the same track.',
                    code='invalid_arguments',
                )
            if not _is_fresh(tl, idx):
                raise StudioError(
                    f'Cut transition into box {box_id!r} requires a box starting with cut=true.',
                    code='invalid_arguments',
                )

            transitions = tl.setdefault('cut_transitions', [])
            if not isinstance(transitions, list):
                raise StudioError('Timeline cut_transitions must be a list.', code='invalid_arguments')
            existing_idx = next(
                (i for i, t in enumerate(transitions) if isinstance(t, dict) and t.get('before') == box_id),
                None,
            )
            existing = transitions[existing_idx] if existing_idx is not None else None

            tr_type = item.transition_type
            if tr_type is None:
                tr_type = raw_tr.get('type')
            if tr_type is None:
                tr_type = existing.get('type', 'none') if existing else 'none'
            if tr_type not in _CUT_TRANSITION_TYPES:
                raise StudioError(
                    f'transition_type must be one of {", ".join(sorted(_CUT_TRANSITION_TYPES))}.',
                    code='invalid_arguments',
                )

            frames = item.transition_frames
            if frames is None and 'frames' in raw_tr:
                frames = raw_tr['frames']
            if frames is None:
                if tr_type == 'none':
                    frames = 0
                elif existing and existing.get('type') != 'none' and isinstance(existing.get('frames'), int):
                    frames = existing['frames']
                else:
                    frames = 12
            if type(frames) is not int or not _CUT_TRANSITION_MIN_FRAMES <= frames <= _CUT_TRANSITION_MAX_FRAMES:
                raise StudioError(
                    f'transition_frames must be an integer from {_CUT_TRANSITION_MIN_FRAMES} to {_CUT_TRANSITION_MAX_FRAMES}.',
                    code='invalid_arguments',
                )
            if tr_type == 'none' and frames != 0:
                raise StudioError('transition_frames must be 0 when transition_type is "none".', code='invalid_arguments')

            direction = item.wipe_direction
            if direction is None and 'direction' in raw_tr:
                direction = raw_tr['direction']
            if direction is None and existing and 'direction' in existing:
                direction = existing['direction']
            if direction is None:
                direction = 'left'
            if direction not in _WIPE_DIRECTIONS:
                raise StudioError(
                    f'wipe_direction must be one of {", ".join(sorted(_WIPE_DIRECTIONS))}.',
                    code='invalid_arguments',
                )

            audio_offset = item.audio_offset
            if audio_offset is None and 'audio_offset' in raw_tr:
                audio_offset = raw_tr['audio_offset']
            if audio_offset is None:
                audio_offset = existing.get('audio_offset', 0) if existing else 0
            if type(audio_offset) is not int or not _CUT_AUDIO_OFFSET_MIN <= audio_offset <= _CUT_AUDIO_OFFSET_MAX:
                raise StudioError(
                    f'audio_offset must be an integer from {_CUT_AUDIO_OFFSET_MIN} to {_CUT_AUDIO_OFFSET_MAX}.',
                    code='invalid_arguments',
                )

            audio_crossfade = item.audio_crossfade
            if audio_crossfade is None and 'audio_crossfade' in raw_tr:
                audio_crossfade = raw_tr['audio_crossfade']
            if audio_crossfade is None:
                audio_crossfade = existing.get('audio_crossfade', 0) if existing else 0
            if type(audio_crossfade) is not int or not _CUT_AUDIO_CROSSFADE_MIN <= audio_crossfade <= _CUT_AUDIO_CROSSFADE_MAX:
                raise StudioError(
                    f'audio_crossfade must be an integer from {_CUT_AUDIO_CROSSFADE_MIN} to {_CUT_AUDIO_CROSSFADE_MAX}.',
                    code='invalid_arguments',
                )

            if item.bypass is not None:
                bypass = item.bypass
            elif 'bypass' in raw_tr:
                bypass = raw_tr['bypass']
            elif existing and 'bypass' in existing:
                bypass = existing['bypass']
            else:
                bypass = False
            if not isinstance(bypass, bool):
                raise StudioError('bypass must be a boolean.', code='invalid_arguments')

            entry: dict[str, Any] = {
                'before': box_id,
                'type': tr_type,
                'frames': frames,
                'audio_offset': audio_offset,
                'audio_crossfade': audio_crossfade,
            }
            if tr_type == 'wipe':
                entry['direction'] = direction
            if bypass is True:
                entry['bypass'] = True

            if _cut_transition_visual_active(entry):
                active_bridge = next(
                    (
                        b for b in (tl.get('bridges') or [])
                        if isinstance(b, dict) and b.get('before') == box_id and b.get('bypass') is not True
                    ),
                    None,
                )
                if active_bridge is not None:
                    raise StudioError(
                        f'Active visual cut transition before box {box_id!r} conflicts with an active AI bridge on the same cut: '
                        'bypass or remove the AI bridge, or set bypass=true on the cut transition.',
                        code='invalid_arguments',
                    )

            if existing_idx is not None:
                transitions[existing_idx] = entry
            else:
                transitions.append(entry)
            _sync_cut_transitions_requires(tl)
            applied.append(f'upsert_cut_transition:{box_id}')

        elif op == 'remove_cut_transition':
            if item.box_id is not None:
                if not isinstance(item.box_id, str) or not item.box_id.strip():
                    raise StudioError('remove_cut_transition requires a non-empty box_id or box_index.', code='invalid_arguments')
                target_before = item.box_id
            else:
                explicit_idx = item.box_index if item.box_index is not None else item.index
                if explicit_idx is None:
                    raise StudioError('remove_cut_transition requires box_id or box_index.', code='invalid_arguments')
                boxes = tl.get('boxes') or []
                if type(explicit_idx) is not int or not 0 <= explicit_idx < len(boxes):
                    raise StudioError(f'Timeline box index {explicit_idx!r} out of range.', code='invalid_arguments')
                box_obj = boxes[explicit_idx]
                if not isinstance(box_obj, dict) or not isinstance(box_obj.get('id'), str) or not box_obj['id']:
                    raise StudioError(f'Timeline box at index {explicit_idx} has no valid id.', code='invalid_arguments')
                target_before = box_obj['id']
            transitions = tl.get('cut_transitions') or []
            remaining = [t for t in transitions if not (isinstance(t, dict) and t.get('before') == target_before)]
            if len(remaining) == len(transitions):
                raise StudioError(f'Cut transition before box {target_before!r} not found.', code='invalid_arguments')
            tl['cut_transitions'] = remaining
            _sync_cut_transitions_requires(tl)
            applied.append(f'remove_cut_transition:{target_before}')

        elif op == 'set_prompt_spec':
            target_video, label = _resolve_prompt_spec_target(tl, item.box_id, item.layer_id, 'set_prompt_spec')
            target_video['prompt_spec'] = _validate_basic_prompt_spec(item.prompt_spec)
            _sync_structured_prompts_requires(tl)
            applied.append(f'set_prompt_spec:{label}')

        elif op == 'patch_prompt_spec':
            target_video, label = _resolve_prompt_spec_target(tl, item.box_id, item.layer_id, 'patch_prompt_spec')
            existing_spec = target_video.get('prompt_spec')
            if existing_spec is None:
                raise StudioError(
                    f'Target {label!r} is raw-only (no prompt_spec); convert with h3_prompt_convert and save via set_prompt_spec first.',
                    code='invalid_arguments',
                    status=400,
                )
            target_video['prompt_spec'] = _merge_prompt_spec_patch(existing_spec, item.prompt_spec_patch)
            _sync_structured_prompts_requires(tl)
            applied.append(f'patch_prompt_spec:{label}')

        elif op == 'detach_prompt_spec':
            if item.carry_ms is not None and item.carry_ms < 0:
                raise StudioError('detach_prompt_spec carry_ms must be >= 0.', code='invalid_arguments', status=400)
            target_video, label = _resolve_prompt_spec_target(tl, item.box_id, item.layer_id, 'detach_prompt_spec')
            had_spec = target_video.pop('prompt_spec', None) is not None
            if had_spec and item.carry_ms and isinstance(target_video.get('prompt'), str):
                target_video['prompt'] = _shift_shot_clocks_ms(target_video['prompt'], int(item.carry_ms))
            _sync_structured_prompts_requires(tl)
            applied.append(f'detach_prompt_spec:{label}')

        elif op == 'set_box_loras':
            if not item.box_id:
                raise StudioError('set_box_loras requires box_id.', code='invalid_arguments', status=400)
            if item.lora_overrides is None:
                raise StudioError('set_box_loras requires lora_overrides (pass [] to clear).', code='invalid_arguments', status=400)
            _, box = _find_box(tl, item.box_id)
            validated = _validate_lora_overrides(item.lora_overrides, f'box:{item.box_id}')
            if validated:
                box['lora_overrides'] = validated
            else:
                box.pop('lora_overrides', None)
            _sync_clip_loras_requires(tl)
            applied.append(f"set_box_loras:{item.box_id}")

        elif op == 'set_track_lock':
            if not isinstance(item.track_id, str) or not item.track_id.strip():
                raise StudioError('set_track_lock requires a non-empty track_id.', code='invalid_arguments', status=400)
            if type(item.locked) is not bool:
                raise StudioError('set_track_lock requires a boolean locked value.', code='invalid_arguments', status=400)
            track = _find_track(tl, item.track_id)
            if track is None:
                raise StudioError(f'Track {item.track_id!r} not found.', code='invalid_arguments', status=400)
            if item.locked:
                track['locked'] = True
            else:
                track.pop('locked', None)
            applied.append(f"set_track_lock:{item.track_id}:{'locked' if item.locked else 'unlocked'}")

    if box_mask_compile_targets:
        doc_settings = document.get('settings') if isinstance(document.get('settings'), dict) else {}
        raw_w = doc_settings.get('width')
        raw_h = doc_settings.get('height')
        mask_width = raw_w if type(raw_w) is int and raw_w > 0 else _DEFAULT_MASK_WIDTH
        mask_height = raw_h if type(raw_h) is int and raw_h > 0 else _DEFAULT_MASK_HEIGHT
        for (compile_box_id, _), (box, patch) in box_mask_compile_targets.items():
            if patch.get('lock_to_boxes') is not True:
                continue
            boxes_list = patch.get('visual_boxes')
            if not has_change_box(boxes_list):
                raise StudioError(
                    'lock_to_boxes=True requires at least one visual box with intent="change".',
                    code='invalid_arguments',
                )
            if compile_mask is None:
                raise StudioError(
                    'Compiling spatial_mask from visual_boxes requires a Studio host connection.',
                    code='invalid_arguments',
                )
            in_f, out_f = _patch_frame_bounds(patch, box)
            if out_f is None:
                max_kf = max(kf['frame'] for b in boxes_list for kf in b['keyframes'])
                out_f = max(in_f + 1, max_kf + 1)
            prev_mask = patch.get('spatial_mask') if isinstance(patch.get('spatial_mask'), dict) else {}
            feather_px = prev_mask.get('feather_px', 16.0)
            invert = bool(prev_mask.get('invert', False))
            reply = compile_mask({
                'visual_boxes': boxes_list,
                'width': mask_width,
                'height': mask_height,
                'in_frame': in_f,
                'out_frame': out_f,
                'feather_px': feather_px,
                'invert': invert,
            })
            compiled = reply.get('spatial_mask') if isinstance(reply, dict) else None
            if not isinstance(compiled, dict):
                raise StudioError(
                    'Host /h3c/patches/mask-from-boxes response did not include spatial_mask.',
                    code='invalid_response',
                )
            compile_box_idx = next(
                (i for i, b in enumerate(tl.get('boxes') or []) if isinstance(b, dict) and b.get('id') == compile_box_id),
                None,
            )
            compile_limit = _box_base_frames(
                box,
                fresh=_is_fresh(tl, compile_box_idx) if compile_box_idx is not None else None,
            )
            _validate_patch_spatial_mask(
                patch.get('kind'),
                compiled,
                in_frame=in_f,
                out_frame=out_f,
                limit=compile_limit,
            )
            patch['spatial_mask'] = compiled

    if patch_touched_box_ids:
        for box in tl.get('boxes') or []:
            if isinstance(box, dict) and box.get('id') in patch_touched_box_ids:
                _validate_box_patch_channels(box)

    if not ripple_markers and clip_op_ran and isinstance(tl.get('markers'), list) and tl['markers']:
        _reconcile_markers(tl, None, ripple=False)

    return applied


_LORA_OVERRIDE_KEYS = frozenset({'name', 'strength_model', 'strength_clip', 'enabled'})


def _validate_lora_overrides(raw: Any, label: str) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise StudioError(f'{label} lora_overrides must be a list.', code='invalid_arguments', status=400)
    result: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise StudioError(f'{label} lora_overrides[{idx}] must be an object.', code='invalid_arguments', status=400)
        extra = sorted(set(entry) - _LORA_OVERRIDE_KEYS)
        if extra:
            raise StudioError(
                f"{label} lora_overrides[{idx}] has unknown key(s): {', '.join(extra)}.",
                code='invalid_arguments', status=400,
            )
        name = entry.get('name')
        if not isinstance(name, str) or not name.strip():
            raise StudioError(f'{label} lora_overrides[{idx}].name must be a non-empty string.', code='invalid_arguments', status=400)
        cleaned = name.strip()
        if '\x00' in cleaned or cleaned.startswith(('/', '\\')) or '..' in cleaned.replace('\\', '/').split('/'):
            raise StudioError(f'{label} lora_overrides[{idx}].name must be a safe relative LoRA filename.', code='invalid_arguments', status=400)
        sm = entry.get('strength_model', 1.0)
        if isinstance(sm, bool) or not isinstance(sm, (int, float)) or not math.isfinite(sm):
            raise StudioError(f'{label} lora_overrides[{idx}].strength_model must be a finite number.', code='invalid_arguments', status=400)
        sc = entry.get('strength_clip')
        if sc is not None and (isinstance(sc, bool) or not isinstance(sc, (int, float)) or not math.isfinite(sc)):
            raise StudioError(f'{label} lora_overrides[{idx}].strength_clip must be a finite number.', code='invalid_arguments', status=400)
        enabled = entry.get('enabled', True)
        if type(enabled) is not bool:
            raise StudioError(f'{label} lora_overrides[{idx}].enabled must be a boolean.', code='invalid_arguments', status=400)
        normalized: dict[str, Any] = {'name': cleaned, 'strength_model': float(sm), 'enabled': enabled}
        if sc is not None:
            normalized['strength_clip'] = float(sc)
        result.append(normalized)
    return result


_AUDIO_MIX_FEATURE = 'audio-mix-1'
_AUDIO_GAIN_MIN_DB = -60.0
_AUDIO_GAIN_MAX_DB = 24.0
_AUDIO_VOLUME_KEYFRAMES_MAX = 256


def _has_audio_clip_mix(clip: Any) -> bool:
    if not isinstance(clip, dict):
        return False
    gain_db = clip.get('gain_db', 0.0)
    fade_in = clip.get('fade_in_sec', 0.0)
    fade_out = clip.get('fade_out_sec', 0.0)
    kfs = clip.get('volume_keyframes')
    return (
        (isinstance(gain_db, (int, float)) and type(gain_db) is not bool and float(gain_db) != 0.0)
        or (isinstance(fade_in, (int, float)) and type(fade_in) is not bool and float(fade_in) > 0.0)
        or (isinstance(fade_out, (int, float)) and type(fade_out) is not bool and float(fade_out) > 0.0)
        or (isinstance(kfs, list) and len(kfs) > 0)
        or clip.get('muted') is True
        or clip.get('solo') is True
    )


def _validate_and_normalize_audio_clip_mix(clip: dict[str, Any]) -> None:
    if 'gain_db' in clip:
        raw = clip['gain_db']
        if raw is None:
            clip.pop('gain_db', None)
        else:
            if type(raw) is bool or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)):
                raise StudioError('audio_clip.gain_db must be a finite number between -60 and +24 dB.', code='invalid_arguments')
            val = float(raw)
            if val < _AUDIO_GAIN_MIN_DB or val > _AUDIO_GAIN_MAX_DB:
                raise StudioError('audio_clip.gain_db must be between -60 and +24 dB.', code='invalid_arguments')
            if val == 0.0:
                clip.pop('gain_db', None)
            else:
                clip['gain_db'] = round(val, 3)

    fade_in = 0.0
    if 'fade_in_sec' in clip:
        raw = clip['fade_in_sec']
        if raw is None:
            clip.pop('fade_in_sec', None)
        else:
            if type(raw) is bool or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)) or float(raw) < 0.0:
                raise StudioError('audio_clip.fade_in_sec must be a nonnegative finite number.', code='invalid_arguments')
            fade_in = float(raw)
            if fade_in == 0.0:
                clip.pop('fade_in_sec', None)
            else:
                clip['fade_in_sec'] = round(fade_in, 4)

    fade_out = 0.0
    if 'fade_out_sec' in clip:
        raw = clip['fade_out_sec']
        if raw is None:
            clip.pop('fade_out_sec', None)
        else:
            if type(raw) is bool or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)) or float(raw) < 0.0:
                raise StudioError('audio_clip.fade_out_sec must be a nonnegative finite number.', code='invalid_arguments')
            fade_out = float(raw)
            if fade_out == 0.0:
                clip.pop('fade_out_sec', None)
            else:
                clip['fade_out_sec'] = round(fade_out, 4)

    dur = clip.get('duration')
    valid_dur = isinstance(dur, (int, float)) and type(dur) is not bool and math.isfinite(float(dur)) and float(dur) > 0.0
    if valid_dur:
        cur_in = float(clip.get('fade_in_sec', 0.0) or 0.0)
        cur_out = float(clip.get('fade_out_sec', 0.0) or 0.0)
        if cur_in + cur_out > float(dur) + 1e-6:
            raise StudioError('audio_clip fade_in_sec + fade_out_sec must not exceed duration.', code='invalid_arguments')

    if 'volume_keyframes' in clip:
        raw_kfs = clip['volume_keyframes']
        if raw_kfs is None or raw_kfs == []:
            clip.pop('volume_keyframes', None)
        else:
            if not isinstance(raw_kfs, list):
                raise StudioError('audio_clip.volume_keyframes must be a list of {t_sec, gain_db} objects.', code='invalid_arguments')
            if len(raw_kfs) > _AUDIO_VOLUME_KEYFRAMES_MAX:
                raise StudioError(
                    f'audio_clip.volume_keyframes supports at most {_AUDIO_VOLUME_KEYFRAMES_MAX} keyframes.',
                    code='invalid_arguments',
                )
            normalized_kfs: list[dict[str, float]] = []
            for idx, kf in enumerate(raw_kfs):
                if not isinstance(kf, dict):
                    raise StudioError(f'audio_clip.volume_keyframes[{idx}] must be an object with t_sec and gain_db.', code='invalid_arguments')
                raw_t = kf.get('t_sec')
                raw_db = kf.get('gain_db')
                if type(raw_t) is bool or not isinstance(raw_t, (int, float)) or not math.isfinite(float(raw_t)):
                    raise StudioError(f'audio_clip.volume_keyframes[{idx}].t_sec must be a finite number.', code='invalid_arguments')
                t_val = float(raw_t)
                if t_val < 0.0 or (valid_dur and t_val > float(dur) + 1e-6):
                    raise StudioError(f'audio_clip.volume_keyframes[{idx}].t_sec must be within [0, duration].', code='invalid_arguments')
                if type(raw_db) is bool or not isinstance(raw_db, (int, float)) or not math.isfinite(float(raw_db)):
                    raise StudioError(f'audio_clip.volume_keyframes[{idx}].gain_db must be a finite number between -60 and +24 dB.', code='invalid_arguments')
                db_val = float(raw_db)
                if db_val < _AUDIO_GAIN_MIN_DB or db_val > _AUDIO_GAIN_MAX_DB:
                    raise StudioError(f'audio_clip.volume_keyframes[{idx}].gain_db must be between -60 and +24 dB.', code='invalid_arguments')
                clamped_t = min(t_val, float(dur)) if valid_dur else t_val
                rounded_t = round(clamped_t, 4)
                safe_t = min(float(dur), rounded_t) if valid_dur else rounded_t
                normalized_kfs.append({
                    't_sec': max(0.0, safe_t),
                    'gain_db': round(db_val, 3),
                })
            normalized_kfs.sort(key=lambda item: item['t_sec'])
            clip['volume_keyframes'] = normalized_kfs

    for flag in ('muted', 'solo'):
        if flag in clip:
            raw = clip[flag]
            if raw is None or raw is False:
                clip.pop(flag, None)
            elif raw is True:
                clip[flag] = True
            else:
                raise StudioError(f'audio_clip.{flag} must be a boolean.', code='invalid_arguments')


def _sync_audio_mix_requires(tl: dict[str, Any]) -> None:
    clips = tl.get('audio_clips') or []
    needed = any(_has_audio_clip_mix(c) for c in clips)
    if needed:
        _ensure_requires(tl, _AUDIO_MIX_FEATURE)
    elif isinstance(tl.get('requires'), list) and _AUDIO_MIX_FEATURE in tl['requires']:
        remaining = [r for r in tl['requires'] if r != _AUDIO_MIX_FEATURE]
        if remaining:
            tl['requires'] = remaining
        else:
            tl.pop('requires', None)


def _sync_box_audio_windows_requires(tl: dict[str, Any]) -> None:
    clips = tl.get('audio_clips') or []
    needed = any(isinstance(c, dict) and 'box_windows' in c and c['box_windows'] is not None for c in clips)
    if needed:
        _ensure_requires(tl, _BOX_AUDIO_WINDOWS_FEATURE)
    elif isinstance(tl.get('requires'), list) and _BOX_AUDIO_WINDOWS_FEATURE in tl['requires']:
        remaining = [r for r in tl['requires'] if r != _BOX_AUDIO_WINDOWS_FEATURE]
        if remaining:
            tl['requires'] = remaining
        else:
            tl.pop('requires', None)


def _sync_clip_loras_requires(tl: dict[str, Any]) -> None:
    has_any = any(
        isinstance(b, dict) and isinstance(b.get('lora_overrides'), list) and len(b['lora_overrides']) > 0
        for b in tl.get('boxes', [])
    )
    reqs = [r for r in tl.get('requires', []) if isinstance(r, str)]
    if has_any:
        if 'clip-loras-1' not in reqs:
            reqs.append('clip-loras-1')
        tl['requires'] = sorted(set(reqs))
    else:
        reqs = [r for r in reqs if r != 'clip-loras-1']
        if reqs:
            tl['requires'] = reqs
        else:
            tl.pop('requires', None)


class TimelineTools(ToolGroup):
    category = 'timeline'

    @studio_tool(
        'h3_timeline_status',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/timeline/status', 'GET /h3c/api/v1/projects/{project_id}'),
    )
    def h3_timeline_status(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt] | None = None,
    ) -> dict[str, Any]:
        """Inspect box/bridge/layer render status and media descriptors (consistent shape for managed and native)."""
        if target.kind == 'managed':
            project = self.client.json(managed_project_path(target))
            return dict(
                target=target.wire(),
                kind='managed',
                revision={'project': project['revision']},
                status=project.get('status', {}),
                active_job=project.get('active_job'),
            )
        _, body = self.ctx.domain(target, expected_revision, {})
        body['follow'] = False
        status = self.post('/h3c/timeline/status', body, timeout=self.client.long_timeout)
        return dict(target=target.wire(), kind='native', revision=expected_revision, status=status)

    @studio_tool(
        'h3_timeline_regeneration',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/timeline/regeneration',),
    )
    def h3_timeline_regeneration(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        box: str,
    ) -> dict[str, Any]:
        """Preflight continuity/overlap rebuild impact for regenerating one native box (returns rebuild receipt)."""
        if target.kind != 'native':
            raise StudioError('Use h3_plan_video for managed project regeneration preflight.', code='unsupported_target_operation')
        context, body = self.ctx.domain(target, expected_revision, {'box': box}, execution=True)
        body['workflow'] = context['workflow']['api']
        return self.post('/h3c/timeline/regeneration', body)

    @studio_tool(
        'h3_timeline_edit',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        routes=(
            'POST /h3c/agent/projects/read',
            'POST /h3c/agent/projects/save',
            'POST /h3c/patches/mask-from-boxes',
            'GET /h3c/api/v1/projects/{project_id}',
            'PUT /h3c/api/v1/projects/{project_id}',
            'POST /h3c/api/v1/projects/{project_id}/clips/{clip_id}/extend',
        ),
    )
    def h3_timeline_edit(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        operations: list[TimelineOperation],
        ripple_markers: bool = True,
    ) -> dict[str, Any]:
        """Revision-checked, uint64-safe NLE, Structured Prompt JSON (prompt_spec), Join Bridges, Cast/Bible & Story editor: boxes, track locking (set_track_lock), seamless loop, long-chain settings (set_chain_settings), trims, bidirectional generative extend (extend_clip head/tail), non-destructive retiming (retime_box), splits, freezes, patches (including `visual_boxes` and `lock_to_boxes`, which auto-compiles `spatial_mask` via `/h3c/patches/mask-from-boxes`), markers (with automatic `ripple_markers=True` marker rippling and sequence-bounds clamping across clip edits), layers, bridges (insert/flf2va/edit with 1- or 2-axis bridge_camera including optional secondary_movement_id/secondary_variant_id/secondary_movement/secondary_direction), prompt_spec (set/patch/detach incl. shots[].camera_chain secondary_* — default for new/advanced-mode clips; keep all camera/framing/lens/focus/bokeh strictly inside shots[].composition + shots[].camera_chain), audio (auto-unlocking `box_windows` when changing source/placement and validating explicit `box_windows`), scene maps, Cast entities/style/links/schedules, and timeline.story. Every structural clip operation (`upsert_box`, `delete_box`, `trim_box`, `extend_clip`, `retime_box`, `split_box`, `freeze_frame`) automatically runs a unified post-mutation reconciliation pass (resolving same-track overlaps, clamping/dropping invalid `overlap_switches`, pruning orphaned/non-fresh `bridges` and `cut_transitions`, pruning stale `audio_clips[].box_windows.by_box`, reconciling Cast Memory pins/looks on `delete_box`, cleaning `loop_to_start`, and syncing `requires` including `box-audio-windows-1`) and surfaces an optional `reconciliation` summary (`overlap_switches.{clamped,dropped}`, `bridges.dropped`, `cut_transitions.dropped`, `audio_windows.{pruned_boxes,unlocked}`, `cast_memory.{pins_removed,looks_rebased,looks_dropped}`) whenever entries are reconciled. Native saves also surface `prompt_warnings` whenever structured clips have lint warnings."""
        compile_mask = lambda payload: self.post('/h3c/patches/mask-from-boxes', payload)
        reconciliation: dict[str, Any] = {}
        if target.kind == 'managed':
            project = self.client.json(managed_project_path(target))
            expected_num = managed_revision(expected_revision)
            if project.get('revision') != expected_num:
                raise StudioError('Saved managed project revision changed; reread before retrying.',
                                  code='revision_conflict', status=409,
                                  details={'current_revision': {'project': project.get('revision')}})
            doc = {key: project[key] for key in ('name', 'timeline', 'settings', 'assets', 'consumer', 'semantic_boxes') if key in project}
            applied = apply_timeline_operations(
                doc,
                operations,
                compile_mask=compile_mask,
                ripple_markers=ripple_markers,
                reconciliation_summary=reconciliation,
                rendered_extend_done=_rendered_extend_done_map(project),
            )
            saved = self.client.json(
                managed_project_path(target),
                method='PUT',
                body={**doc, 'expected_revision': expected_num},
            )
            result = {**managed_view(saved), 'applied_operations': applied}
            if reconciliation:
                result['reconciliation'] = reconciliation
            return result

        view = self.post('/h3c/agent/projects/read', {'target': target.wire()})
        if view.get('revision') != expected_revision:
            raise StudioError('Saved native project revision changed; reread before retrying.',
                              code='revision_conflict', status=409,
                              details={'current_revision': view.get('revision')})
        doc = parse_json_object(view['document_json'])
        rendered_done = _rendered_extend_done_map(view) or _rendered_extend_done_map(doc)
        applied = apply_timeline_operations(
            doc,
            operations,
            compile_mask=compile_mask,
            ripple_markers=ripple_markers,
            reconciliation_summary=reconciliation,
            rendered_extend_done=rendered_done,
        )
        saved = self.post(
            '/h3c/agent/projects/save',
            dict(target=target.wire(), expected_revision=expected_revision, document=doc),
        )
        result = {**saved, 'applied_operations': applied}
        if reconciliation:
            result['reconciliation'] = reconciliation
        return result

    @studio_tool(
        'h3_plan_video',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=(
            'POST /h3c/api/v1/projects/{project_id}/plan',
            'POST /h3c/timeline/prepare',
            'POST /h3c/timeline/regeneration',
            'POST /h3c/timeline/batch-plan',
        ),
    )
    def h3_plan_video(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        selection: VideoSelection = Field(default_factory=VideoSelection),
        server_batch: bool = False,
    ) -> dict[str, Any]:
        """Inspect render dependencies, reuse, and continuity preflight without queueing work. Supports boxes, bridges, layers, patches, flatten, include_outdated (native kind="all"), rerender and keep_seeds (native kind="all" batch re-render preserving current seeds for 2nd-pass caching), unfreeze_ending (native kind="boxes"), and server_batch (native kind="all" via /h3c/timeline/batch-plan)."""
        if server_batch and (target.kind != 'native' or selection.kind != 'all'):
            raise StudioError(
                'server_batch=True requires target.kind="native" and selection.kind="all".',
                code='unsupported_target_operation',
            )
        if target.kind == 'native':
            return self.native_jobs.prepare(target, expected_revision, selection.wire_native(), server_batch=server_batch)
        if selection.kind in ('layers', 'patches', 'flatten'):
            raise StudioError(f'Managed projects do not support {selection.kind} selection; fork to native first.',
                              code='unsupported_target_operation')
        plan = self.post(
            managed_project_path(target, '/plan'),
            dict(expected_revision=managed_revision(expected_revision), selection=selection.wire_managed()),
        )
        return dict(plan_sha256=plan['plan_sha256'], plan=plan, target=target.wire(), revision=expected_revision)

    @studio_tool(
        'h3_render_video',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=(
            'POST /h3c/api/v1/projects/{project_id}/jobs',
            'GET /h3c/projects/{id}',
            'GET /h3c/timeline/batches',
            'POST /h3c/timeline/batches',
            'POST /prompt',
        ),
    )
    def h3_render_video(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        request_key: str,
        plan_sha256: str,
        selection: VideoSelection = Field(default_factory=VideoSelection),
        takes_count: int = Field(1, ge=1, le=10),
        server_batch: bool = False,
    ) -> dict[str, Any]:
        """Submit approved video render work under a permanent request_key. Supports layers, patches, flatten, rebuild_continuity, defer_full_video, include_outdated (native kind="all"), rerender and keep_seeds (native kind="all" batch re-render preserving current seeds for 2nd-pass caching), unfreeze_ending (native kind="boxes"), takes_count, and server_batch (native kind="all", takes_count=1 via POST /h3c/timeline/batches returning JobHandle(kind='batch'))."""
        if server_batch and (target.kind != 'native' or selection.kind != 'all' or takes_count != 1):
            raise StudioError(
                'server_batch=True requires target.kind="native", selection.kind="all", and takes_count=1.',
                code='unsupported_target_operation',
            )
        if target.kind == 'native':
            return self.native_jobs.submit_video(
                target, expected_revision, selection.wire_native(), plan_sha256, request_key,
                takes_count=takes_count, server_batch=server_batch,
            )
        if takes_count != 1:
            raise StudioError('Managed renders accept takes_count=1 only.', code='unsupported_target_operation')
        if selection.kind in ('layers', 'patches', 'flatten'):
            raise StudioError(f'Managed projects do not support {selection.kind} rendering.', code='unsupported_target_operation')
        data = self.post(
            managed_project_path(target, '/jobs'),
            dict(expected_revision=managed_revision(expected_revision),
                 selection=selection.wire_managed(), plan_sha256=plan_sha256),
            key=request_key,
        )
        return dict(
            job=dict(kind='managed', id=data['id'], target=target.wire(), request_key=request_key),
            state=data['state'],
            data=data,
        )

    @studio_tool(
        'h3_timeline_build_video',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/timeline/video/build', 'POST /h3c/api/v1/projects/{project_id}/export'),
    )
    def h3_timeline_build_video(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        quality: Literal['draft', 'master'] = 'draft',
        color_match: Literal['off', 'scene_lock', 'seam_grade'] = 'off',
        loudness_preset: Literal[
            'off', 'streaming_14', 'podcast_16', 'broadcast_24',
            'streaming_-14lufs', 'broadcast_-23lufs', 'cinema_-27lufs',
        ] = 'off',
        declick_seams: bool = False,
        balance_clips: bool = False,
        profile: Literal['h264_mp4', 'hevc_mp4', 'prores_422_mov', 'prores_422_hq_mov', 'dnxhr_mov', 'dnxhr_hq_mov', 'ffv1_mkv'] | None = None,
        container: Literal['mp4', 'mov', 'mkv'] | None = None,
        video_codec: Literal['h264', 'hevc', 'prores_422', 'prores_422_hq', 'dnxhr_hq', 'dnxhr_hqx', 'ffv1'] | None = None,
        crf: StrictInt | None = None,
        video_bitrate: StrictInt | None = None,
        audio_format: Literal['aac', 'pcm_s24le', 'pcm_s16le', 'flac'] | None = None,
        audio_bitrate: StrictInt | None = None,
        audio_routing: Literal['replace', 'mix', 'generated_only'] | None = None,
        generated_gain_db: float | None = None,
        soundtrack_gain_db: float | None = None,
        audio_clip_protection: bool | None = None,
        room_tone_matching: bool | None = None,
        loudness_target_lufs: Annotated[float | None, Field(ge=-36.0, le=-5.0)] = None,
        export_stems: bool = False,
        stem_format: Literal['wav', 'flac'] = 'wav',
        export_subtitles: bool = False,
        subtitle_format: Literal['srt', 'vtt', 'both'] = 'srt',
        subtitle_source: Literal['dialogue', 'timed_text', 'both'] = 'both',
        subtitle_include_speakers: bool = False,
        burn_in_captions: bool = False,
        in_frame: StrictInt | None = None,
        out_frame: StrictInt | None = None,
        aspect_preset: Literal['native', 'vertical_9_16', 'square_1_1', 'portrait_4_5', 'landscape_16_9'] | None = None,
        framing_mode: Literal['center_crop', 'fit_letterbox', 'fit_blur_bg'] | None = None,
    ) -> dict[str, Any]:
        """Trigger on-demand build of a timeline's draft preview, blended master MP4, or custom mezzanine/social delivery video (H.264, HEVC, ProRes 422/HQ, DNxHR, FFV1; optional 9:16/1:1/4:5/16:9 aspect presets with center_crop/fit_letterbox/fit_blur_bg reframing) with optional In/Out range bounds, CIELAB color matching, audio bus routing, audio clip protection, scene-scoped room-tone matching (default true; pass room_tone_matching=False for raw diagnostic exports), LUFS loudness mastering/normalization, lossless stems, subtitle sidecars (SRT/VTT), and open caption burn-in."""
        if quality not in ('draft', 'master'):
            raise StudioError("quality must be 'draft' or 'master'.", code='invalid_arguments')
        if color_match not in ('off', 'scene_lock', 'seam_grade'):
            raise StudioError(
                "color_match must be 'off', 'scene_lock', or 'seam_grade'.",
                code='invalid_arguments',
            )
        valid_loudness = (
            'off', 'streaming_14', 'podcast_16', 'broadcast_24',
            'streaming_-14lufs', 'broadcast_-23lufs', 'cinema_-27lufs',
        )
        if loudness_preset is not None and loudness_preset not in valid_loudness:
            raise StudioError(
                f"loudness_preset must be one of {', '.join(repr(v) for v in valid_loudness)}.",
                code='invalid_arguments',
            )
        if not isinstance(declick_seams, bool):
            raise StudioError('declick_seams must be a boolean.', code='invalid_arguments')
        if not isinstance(balance_clips, bool):
            raise StudioError('balance_clips must be a boolean.', code='invalid_arguments')
        extra: dict[str, Any] = {'quality': quality}
        if color_match != 'off':
            extra['color_match'] = color_match
        if loudness_preset is not None and loudness_preset != 'off':
            extra['loudness_preset'] = loudness_preset
        if declick_seams:
            extra['declick_seams'] = True
        if balance_clips:
            extra['balance_clips'] = True
        for key, value in (
            ('profile', profile),
            ('container', container),
            ('video_codec', video_codec),
            ('crf', crf),
            ('video_bitrate', video_bitrate),
            ('audio_format', audio_format),
            ('audio_bitrate', audio_bitrate),
            ('audio_routing', audio_routing),
            ('generated_gain_db', generated_gain_db),
            ('soundtrack_gain_db', soundtrack_gain_db),
            ('audio_clip_protection', audio_clip_protection),
            ('room_tone_matching', room_tone_matching),
            ('loudness_target_lufs', loudness_target_lufs),
            ('in_frame', in_frame),
            ('out_frame', out_frame),
            ('aspect_preset', aspect_preset),
            ('framing_mode', framing_mode),
        ):
            if value is not None:
                extra[key] = value
        if export_stems:
            extra['export_stems'] = True
            extra['stem_format'] = stem_format
        if export_subtitles:
            extra['export_subtitles'] = True
            extra['subtitle_format'] = subtitle_format
        if burn_in_captions:
            extra['burn_in_captions'] = True
        if export_subtitles or burn_in_captions:
            extra['subtitle_source'] = subtitle_source
            extra['subtitle_include_speakers'] = subtitle_include_speakers
        if target.kind == 'managed':
            return self.post(
                managed_project_path(target, '/export'),
                {'kind': 'video', 'expected_revision': managed_revision(expected_revision), **extra},
                timeout=self.client.long_timeout,
            )
        _, body = self.ctx.domain(target, expected_revision, extra)
        return self.post('/h3c/timeline/video/build', body, timeout=self.client.long_timeout)

    @studio_tool(
        'h3_delivery_queue',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        routes=(
            'POST /h3c/timeline/delivery-queue/jobs',
            'GET /h3c/timeline/delivery-queue/jobs',
            'POST /h3c/timeline/delivery-queue/start',
            'POST /h3c/timeline/delivery-queue/jobs/{id}/cancel',
            'POST /h3c/timeline/delivery-queue/jobs/{id}/retry',
        ),
    )
    def h3_delivery_queue(
        self,
        action: Literal['enqueue', 'list', 'start', 'cancel', 'retry'],
        target: Target | None = None,
        expected_revision: dict[str, StrictInt] | None = None,
        job_id: str | None = None,
        sequence: str | None = None,
        state: Literal['queued', 'running', 'succeeded', 'failed', 'cancelled'] | None = None,
        auto_start: bool = False,
        jobs: list[dict[str, Any]] | None = None,
        quality: Literal['draft', 'master'] = 'master',
        color_match: Literal['off', 'scene_lock', 'seam_grade'] = 'off',
        loudness_preset: Literal[
            'off', 'streaming_14', 'podcast_16', 'broadcast_24',
            'streaming_-14lufs', 'broadcast_-23lufs', 'cinema_-27lufs',
        ] = 'off',
        declick_seams: bool = False,
        balance_clips: bool = False,
        profile: Literal['h264_mp4', 'hevc_mp4', 'prores_422_mov', 'prores_422_hq_mov', 'dnxhr_mov', 'dnxhr_hq_mov', 'ffv1_mkv'] | None = None,
        container: Literal['mp4', 'mov', 'mkv'] | None = None,
        video_codec: Literal['h264', 'hevc', 'prores_422', 'prores_422_hq', 'dnxhr_hq', 'dnxhr_hqx', 'ffv1'] | None = None,
        crf: StrictInt | None = None,
        video_bitrate: StrictInt | None = None,
        audio_format: Literal['aac', 'pcm_s24le', 'pcm_s16le', 'flac'] | None = None,
        audio_bitrate: StrictInt | None = None,
        audio_routing: Literal['replace', 'mix', 'generated_only'] | None = None,
        generated_gain_db: float | None = None,
        soundtrack_gain_db: float | None = None,
        audio_clip_protection: bool | None = None,
        loudness_target_lufs: Annotated[float | None, Field(ge=-36.0, le=-5.0)] = None,
        export_stems: bool = False,
        stem_format: Literal['wav', 'flac'] = 'wav',
        export_subtitles: bool = False,
        subtitle_format: Literal['srt', 'vtt', 'both'] = 'srt',
        subtitle_source: Literal['dialogue', 'timed_text', 'both'] = 'both',
        subtitle_include_speakers: bool = False,
        burn_in_captions: bool = False,
        in_frame: StrictInt | None = None,
        out_frame: StrictInt | None = None,
        aspect_preset: Literal['native', 'vertical_9_16', 'square_1_1', 'portrait_4_5', 'landscape_16_9'] | None = None,
        framing_mode: Literal['center_crop', 'fit_letterbox', 'fit_blur_bg'] | None = None,
    ) -> dict[str, Any]:
        """Manage the persistent server-side sequential delivery render queue: enqueue one or more delivery presets (including social aspect_preset / framing_mode), list jobs and finished outputs, start sequential Render All processing, cancel a queued or active job, or retry a failed/cancelled job."""
        if action == 'list':
            params: dict[str, str] = {}
            if sequence:
                params['sequence'] = sequence
            if state:
                params['state'] = state
            path = '/h3c/timeline/delivery-queue/jobs' + (('?' + urlencode(params)) if params else '')
            return self.client.json(path)
        if action == 'start':
            payload: dict[str, Any] = {}
            if sequence:
                payload['sequence'] = sequence
            return self.post('/h3c/timeline/delivery-queue/start', payload)
        if action in ('cancel', 'retry'):
            ident = (job_id or '').strip() if isinstance(job_id, str) else ''
            if not ident:
                raise StudioError(f"job_id is required for h3_delivery_queue action={action!r}.", code='invalid_arguments')
            base = '/h3c/timeline/delivery-queue/jobs/' + quote(ident, safe='')
            if action == 'cancel':
                return self.post(base + '/cancel', {})
            return self.post(base + '/retry', {'start': bool(auto_start)})
        if action != 'enqueue':
            raise StudioError(f'Unsupported delivery queue action: {action!r}.', code='invalid_arguments')
        if target is None or expected_revision is None:
            raise StudioError(
                "target and expected_revision are required for h3_delivery_queue action='enqueue'.",
                code='invalid_arguments',
            )
        if target.kind == 'managed':
            raise StudioError(
                'Persistent delivery render queue is only supported on native Studio targets.',
                code='unsupported_target_operation',
            )
        extra: dict[str, Any] = {'quality': quality}
        if color_match != 'off':
            extra['color_match'] = color_match
        if loudness_preset is not None and loudness_preset != 'off':
            extra['loudness_preset'] = loudness_preset
        if declick_seams:
            extra['declick_seams'] = True
        if balance_clips:
            extra['balance_clips'] = True
        for key, value in (
            ('profile', profile),
            ('container', container),
            ('video_codec', video_codec),
            ('crf', crf),
            ('video_bitrate', video_bitrate),
            ('audio_format', audio_format),
            ('audio_bitrate', audio_bitrate),
            ('audio_routing', audio_routing),
            ('generated_gain_db', generated_gain_db),
            ('soundtrack_gain_db', soundtrack_gain_db),
            ('audio_clip_protection', audio_clip_protection),
            ('loudness_target_lufs', loudness_target_lufs),
            ('in_frame', in_frame),
            ('out_frame', out_frame),
            ('aspect_preset', aspect_preset),
            ('framing_mode', framing_mode),
        ):
            if value is not None:
                extra[key] = value
        if export_stems:
            extra['export_stems'] = True
            extra['stem_format'] = stem_format
        if export_subtitles:
            extra['export_subtitles'] = True
            extra['subtitle_format'] = subtitle_format
        if burn_in_captions:
            extra['burn_in_captions'] = True
        if export_subtitles or burn_in_captions:
            extra['subtitle_source'] = subtitle_source
            extra['subtitle_include_speakers'] = subtitle_include_speakers
        if jobs is not None:
            if not isinstance(jobs, list) or not jobs:
                raise StudioError("'jobs' must be a non-empty list of delivery job dicts.", code='invalid_arguments')
            extra['jobs'] = jobs
        if auto_start:
            extra['auto_start'] = True
        _, body = self.ctx.domain(target, expected_revision, extra)
        return self.post('/h3c/timeline/delivery-queue/jobs', body)

    @studio_tool(
        'h3_export_subtitles',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/timeline/export/subtitles', 'POST /h3c/api/v1/projects/{project_id}/export'),
    )
    def h3_export_subtitles(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        format: Literal['srt', 'vtt'] = 'srt',
        source: Literal['dialogue', 'timed_text', 'both'] = 'both',
        include_speakers: bool = False,
        in_frame: StrictInt | None = None,
        out_frame: StrictInt | None = None,
    ) -> dict[str, Any]:
        """Export sequence-aligned UTF-8 SRT or WebVTT sidecar subtitles from bound dialogue cues and/or enabled timed text without re-encoding video."""
        extra: dict[str, Any] = {
            'format': format,
            'source': source,
            'include_speakers': include_speakers,
        }
        if in_frame is not None:
            extra['in_frame'] = in_frame
        if out_frame is not None:
            extra['out_frame'] = out_frame
        if target.kind == 'managed':
            return self.post(
                managed_project_path(target, '/export'),
                {'kind': 'subtitles', 'expected_revision': managed_revision(expected_revision), **extra},
                timeout=self.client.long_timeout,
            )
        _, body = self.ctx.domain(target, expected_revision, extra)
        return self.post('/h3c/timeline/export/subtitles', body, timeout=self.client.long_timeout)

    @studio_tool(
        'h3_import_subtitles',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        routes=('POST /h3c/timeline/import/subtitles', 'POST /h3c/api/v1/assets'),
    )
    def h3_import_subtitles(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        content: str | None = None,
        path: str | None = None,
        filename: str | None = None,
        format: Literal['auto', 'srt', 'vtt', 'json'] = 'auto',
        target_type: Literal['timed_text', 'dialogue'] = 'timed_text',
        audio_slot: str = 'audio1',
        recording_file: dict[str, Any] | None = None,
        existing_ids: list[str] | None = None,
        upload_asset: bool = False,
    ) -> dict[str, Any]:
        """Parse and validate UTF-8 SRT, WebVTT, or Whisper JSON subtitles into timed_text or dialogue cues, optionally storing the file as a managed whisper asset."""
        max_subtitle_bytes = 10 * 1024 * 1024
        if (content is None and path is None) or (content is not None and path is not None):
            raise StudioError("Provide either 'content' or 'path' (not both) for h3_import_subtitles.", code='invalid_arguments')
        if upload_asset and target.kind != 'managed':
            raise StudioError("upload_asset=True is only supported for managed targets.", code='invalid_arguments')
        if target.kind == 'managed':
            managed_revision(expected_revision)

        resolved_content = content
        resolved_filename = filename
        local: Any = None
        if path is not None:
            local = self.client.local_path(path)
            if not local.is_file():
                raise StudioError(f'Subtitle path is not a readable file: {path}', code='invalid_arguments')
            try:
                file_size = local.stat().st_size
                if file_size > max_subtitle_bytes:
                    raise StudioError(
                        f'Subtitle file exceeds maximum size of {max_subtitle_bytes // (1024 * 1024)} MiB.',
                        code='invalid_arguments',
                    )
                raw = local.read_bytes()
                if len(raw) > max_subtitle_bytes:
                    raise StudioError(
                        f'Subtitle file exceeds maximum size of {max_subtitle_bytes // (1024 * 1024)} MiB.',
                        code='invalid_arguments',
                    )
                # Decode with plain 'utf-8' (not 'utf-8-sig' or read_text) so BOM and CRLF bytes
                # are preserved verbatim and source_sha256 matches the raw uploaded asset bytes.
                resolved_content = raw.decode('utf-8')
            except (OSError, UnicodeDecodeError) as error:
                raise StudioError(f'Subtitle file could not be read as UTF-8: {error}', code='invalid_arguments') from error
            if not resolved_filename:
                resolved_filename = local.name
        else:
            if target.kind == 'managed' and upload_asset:
                raise StudioError("upload_asset=True requires a local 'path' to upload original subtitle bytes.", code='invalid_arguments')
            if resolved_content is not None and len(resolved_content.encode('utf-8')) > max_subtitle_bytes:
                raise StudioError(
                    f'Subtitle content exceeds maximum size of {max_subtitle_bytes // (1024 * 1024)} MiB.',
                    code='invalid_arguments',
                )

        extra: dict[str, Any] = {
            'content': resolved_content,
            'format': format,
            'target_type': target_type,
            'audio_slot': audio_slot,
        }
        if resolved_filename:
            extra['filename'] = resolved_filename
        if recording_file is not None:
            extra['recording_file'] = recording_file
        if existing_ids is not None:
            extra['existing_ids'] = list(existing_ids)

        if target.kind == 'managed':
            result = self.post('/h3c/timeline/import/subtitles', extra, timeout=self.client.long_timeout)
            if upload_asset and local is not None:
                uploaded_asset = self.client.upload(str(local), 'whisper')
                result = {**result, 'asset': uploaded_asset}
            return result
        _, body = self.ctx.domain(target, expected_revision, extra)
        return self.post('/h3c/timeline/import/subtitles', body, timeout=self.client.long_timeout)

    @studio_tool(
        'h3_export_stems',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/timeline/export/stems', 'POST /h3c/api/v1/projects/{project_id}/export'),
    )
    def h3_export_stems(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        stem_format: Literal['wav', 'flac'] = 'wav',
        audio_routing: Literal['replace', 'mix', 'generated_only'] = 'mix',
        generated_gain_db: float = 0.0,
        soundtrack_gain_db: float = 0.0,
        audio_clip_protection: bool | None = None,
        room_tone_matching: bool | None = None,
        loudness_preset: Literal['off', 'streaming_14', 'podcast_16', 'broadcast_24'] | None = None,
        loudness_target_lufs: Annotated[float | None, Field(ge=-36.0, le=-5.0)] = None,
        in_frame: StrictInt | None = None,
        out_frame: StrictInt | None = None,
    ) -> dict[str, Any]:
        """Export standalone lossless 24-bit WAV or FLAC audio stems (generated clip bus, each soundtrack slot, and combined mix) with optional In/Out frame range slicing, audio clip protection, scene-scoped room-tone matching (default true; pass room_tone_matching=False for raw diagnostic exports), and LUFS loudness normalization on the combined mix stem (leaving generated and soundtrack stems un-normalized for DAW mixing)."""
        extra: dict[str, Any] = {
            'stem_format': stem_format,
            'audio_routing': audio_routing,
            'generated_gain_db': generated_gain_db,
            'soundtrack_gain_db': soundtrack_gain_db,
        }
        if audio_clip_protection is not None:
            extra['audio_clip_protection'] = audio_clip_protection
        if room_tone_matching is not None:
            extra['room_tone_matching'] = room_tone_matching
        if loudness_preset is not None:
            extra['loudness_preset'] = loudness_preset
        if loudness_target_lufs is not None:
            extra['loudness_target_lufs'] = loudness_target_lufs
        if in_frame is not None:
            extra['in_frame'] = in_frame
        if out_frame is not None:
            extra['out_frame'] = out_frame
        if target.kind == 'managed':
            return self.post(
                managed_project_path(target, '/export'),
                {'kind': 'stems', 'expected_revision': managed_revision(expected_revision), **extra},
                timeout=self.client.long_timeout,
            )
        _, body = self.ctx.domain(target, expected_revision, extra)
        return self.post('/h3c/timeline/export/stems', body, timeout=self.client.long_timeout)

    @studio_tool(
        'h3_export_interchange',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/timeline/export/interchange', 'POST /h3c/api/v1/projects/{project_id}/export'),
    )
    def h3_export_interchange(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        format: Literal['fcpxml', 'edl', 'otio', 'zip'] = 'fcpxml',
        output_fps: float | None = None,
        include_stems: bool = False,
        include_media: bool = False,
        start_tc_frames: int = 0,
        media_path_mode: Literal['absolute', 'relative'] = 'absolute',
        in_frame: StrictInt | None = None,
        out_frame: StrictInt | None = None,
        stem_format: Literal['wav', 'flac'] | None = None,
        audio_routing: Literal['replace', 'mix', 'generated_only'] | None = None,
        generated_gain_db: float | None = None,
        soundtrack_gain_db: float | None = None,
        audio_clip_protection: bool | None = None,
        room_tone_matching: bool | None = None,
        loudness_preset: Literal['off', 'streaming_14', 'podcast_16', 'broadcast_24'] | None = None,
        loudness_target_lufs: Annotated[float | None, Field(ge=-36.0, le=-5.0)] = None,
    ) -> dict[str, Any]:
        """Export an editable NLE timeline interchange file (FCPXML 1.11, CMX 3600 EDL, OpenTimelineIO `otio`, or portable `zip` bundle) with optional In/Out range slicing, bundled media (`include_media`), and stems (supporting `room_tone_matching`, default true) without re-encoding video."""
        extra: dict[str, Any] = {
            'format': format,
            'media_path_mode': media_path_mode,
        }
        if output_fps is not None:
            extra['output_fps'] = output_fps
        if include_media:
            extra['include_media'] = True
        if include_stems:
            extra['include_stems'] = True
            if stem_format is not None:
                extra['stem_format'] = stem_format
            if audio_routing is not None:
                extra['audio_routing'] = audio_routing
            if generated_gain_db is not None:
                extra['generated_gain_db'] = generated_gain_db
            if soundtrack_gain_db is not None:
                extra['soundtrack_gain_db'] = soundtrack_gain_db
            if audio_clip_protection is not None:
                extra['audio_clip_protection'] = audio_clip_protection
            if room_tone_matching is not None:
                extra['room_tone_matching'] = room_tone_matching
            if loudness_preset is not None:
                extra['loudness_preset'] = loudness_preset
            if loudness_target_lufs is not None:
                extra['loudness_target_lufs'] = loudness_target_lufs
        if start_tc_frames:
            extra['start_tc_frames'] = start_tc_frames
        if in_frame is not None:
            extra['in_frame'] = in_frame
        if out_frame is not None:
            extra['out_frame'] = out_frame
        if target.kind == 'managed':
            return self.post(
                managed_project_path(target, '/export'),
                {'kind': 'interchange', 'expected_revision': managed_revision(expected_revision), **extra},
                timeout=self.client.long_timeout,
            )
        _, body = self.ctx.domain(target, expected_revision, extra)
        return self.post('/h3c/timeline/export/interchange', body, timeout=self.client.long_timeout)

    @studio_tool(
        'h3_continuity_identity_matrix',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/timeline/identity-matrix',),
    )
    def h3_continuity_identity_matrix(
        self,
        project_id: str | None = None,
        target: Target | None = None,
        expected_revision: dict[str, StrictInt] | None = None,
        name: str | None = None,
        timeline: dict[str, Any] | str | None = None,
        settings: dict[str, Any] | None = None,
        context_frames: Annotated[int | None, Field(ge=5)] = None,
        cusum_allowance: Annotated[float, Field(ge=0.0)] = 0.075,
        cusum_threshold: Annotated[float, Field(gt=0.0)] = 0.18,
        include_recommendations: bool = True,
        apply_anchors: bool = False,
        only_drifted: bool = True,
    ) -> dict[str, Any]:
        """Compute cross-clip cast & location identity consistency matrix, CUSUM drift change-point onset, and optimal selected/framepack memory anchor recommendations (optionally returning an in-memory patched_timeline when apply_anchors=True without mutating saved project state)."""
        body: dict[str, Any] = {
            'cusum_allowance': cusum_allowance,
            'cusum_threshold': cusum_threshold,
            'include_recommendations': include_recommendations,
            'apply_anchors': apply_anchors,
            'only_drifted': only_drifted,
        }
        if context_frames is not None:
            body['context_frames'] = context_frames
        if target is not None:
            if target.kind != 'native':
                raise StudioError(
                    'h3_continuity_identity_matrix requires a native target, project_id, or explicit timeline.',
                    code='unsupported_target_operation',
                )
            if expected_revision is not None:
                context = self.ctx.context(target, expected_revision, 'saved')
                body['timeline'] = timeline if timeline is not None else context['timeline']
                body['name'] = name if name is not None else context['name']
                body['settings'] = settings if settings is not None else (context.get('settings') or {})
            else:
                body['project_id'] = target.project_id
                if name is not None:
                    body['name'] = name
                if timeline is not None:
                    body['timeline'] = timeline
                if settings is not None:
                    body['settings'] = settings
        else:
            if project_id is not None:
                if not project_id.strip():
                    raise StudioError('project_id must be non-empty when specified.', code='invalid_arguments')
                body['project_id'] = project_id.strip()
            if name is not None:
                body['name'] = name
            if timeline is not None:
                body['timeline'] = timeline
            if settings is not None:
                body['settings'] = settings

        if 'project_id' not in body and 'timeline' not in body:
            raise StudioError(
                'Provide project_id, target, or timeline for h3_continuity_identity_matrix.',
                code='invalid_arguments',
            )
        return self.post('/h3c/timeline/identity-matrix', body, timeout=self.client.long_timeout)

    @studio_tool(
        'h3_timeline_flatten',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        routes=('POST /h3c/timeline/flatten', 'POST /prompt'),
    )
    def h3_timeline_flatten(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        box: str,
        dry_run: bool = False,
        submit_gpu: bool = False,
        request_key: str | None = None,
        defer_full_video: bool = False,
    ) -> dict[str, Any]:
        """Flatten a clip's non-destructive comp/layers into a take (Tier 1 instant CPU stitch or Tier 2 GPU render_flatten job)."""
        _, body = self.ctx.domain(target, expected_revision, {'box': box, 'dry_run': dry_run})
        result = self.post('/h3c/timeline/flatten', body, timeout=self.client.long_timeout)
        if not dry_run and submit_gpu and result.get('mode') == 'gpu':
            if not request_key:
                raise StudioError('Submitting a GPU flatten job requires a durable request_key.', code='invalid_request_key')
            gpu_job = self.native_jobs.submit_flatten(
                target, expected_revision, box, request_key, defer_full_video=defer_full_video,
            )
            return {**result, 'gpu_job': gpu_job}
        return result

    @studio_tool(
        'h3_vram_estimate',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/timeline/vram/estimate',),
    )
    def h3_vram_estimate(
        self,
        prompt: dict[str, Any] | None = None,
        partial_execution_targets: list[str] | None = None,
        workload: dict[str, Any] | None = None,
        timing: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Estimate live GPU VRAM headroom, OOM risk tier, resident local LLM state, and pre-render duration without queueing GPU work."""
        body: dict[str, Any] = {}
        if prompt is not None:
            body['prompt'] = prompt
        if partial_execution_targets is not None:
            body['partial_execution_targets'] = partial_execution_targets
        if workload is not None:
            body['workload'] = workload
        if timing is not None:
            body['timing'] = timing
        return self.post('/h3c/timeline/vram/estimate', body)

