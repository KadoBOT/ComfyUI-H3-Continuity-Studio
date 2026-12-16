"""Timeline status, regeneration preflight, high-level NLE/document edit, video plan/render, build, and flatten."""
import copy
import re
from typing import Any, Literal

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
    _is_loop_disallowed_box,
    _last_clip_index,
    _tracks_enabled,
)
from ..transport import StudioError, encoded
from .registry import ToolGroup, studio_tool


class TimelineOperation(BaseModel):
    model_config = ConfigDict(extra='forbid')

    op: Literal[
        'set_settings',
        'set_loop',
        'upsert_box',
        'delete_box',
        'trim_box',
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
    ]
    # Common targeting fields
    box_id: str | None = None
    index: int | None = None
    box_index: int | None = None
    # set_settings
    settings: dict[str, Any] | None = None
    # set_loop
    loop: bool | None = None
    # upsert_box / split_box
    box: dict[str, Any] | None = None
    seed: int | str | None = None
    new_box_id: str | None = None
    frame: int | None = None
    source_take: str | None = None
    # trim_box
    trim_in: int | None = None
    trim_out: int | None = None
    clear_trim_out: bool = False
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


_AUDIO_MENTION_RE = re.compile(r'(?<![\w@])@(audio\d+)(?!\w)', re.IGNORECASE)
_WIRED_AUDIO_SLOTS = frozenset({'audio1', 'audio2', 'audio3'})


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


def apply_timeline_operations(document: dict[str, Any], operations: list[TimelineOperation]) -> list[str]:
    """Apply typed NLE/settings edits to an authored document dict in-place, preserving uint64 seeds & opaque fields."""
    if not operations:
        raise StudioError('Provide at least one timeline operation.', code='invalid_arguments')
    tl = document.setdefault('timeline', {'version': 1, 'boxes': []})
    if not isinstance(tl, dict):
        raise StudioError('Document timeline must be a JSON object.', code='invalid_document')
    tl.setdefault('boxes', [])
    applied: list[str] = []

    for item in operations:
        op = item.op
        if op == 'set_settings':
            if not isinstance(item.settings, dict) or not item.settings:
                raise StudioError('set_settings requires a non-empty settings object.', code='invalid_arguments')
            doc_settings = document.setdefault('settings', {})
            if not isinstance(doc_settings, dict):
                doc_settings = {}
                document['settings'] = doc_settings
            doc_settings.update(item.settings)
            applied.append('set_settings')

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
            if item.seed is not None:
                payload['seed'] = parse_uint64_seed(item.seed)
            else:
                _normalize_seed_in_dict(payload)
            boxes = tl['boxes']
            existing_idx = next((i for i, b in enumerate(boxes) if isinstance(b, dict) and b.get('id') == box_id), None)
            if existing_idx is not None:
                existing = boxes[existing_idx]
                existing.update(payload)
                if requested_loop is False:
                    existing.pop('loop_to_start', None)
                elif requested_loop is True:
                    existing['loop_to_start'] = True
                target_idx = existing_idx
            else:
                if requested_loop is True:
                    payload['loop_to_start'] = True
                insert_idx = item.index if item.index is not None else item.box_index
                if insert_idx is not None and 0 <= insert_idx <= len(boxes):
                    boxes.insert(insert_idx, payload)
                    target_idx = insert_idx
                else:
                    boxes.append(payload)
                    target_idx = len(boxes) - 1
            if requested_loop is True:
                _validate_loop_target(tl, target_idx)
            _cleanup_loop_flags(tl)
            applied.append(f'upsert_box:{box_id}')

        elif op == 'delete_box':
            if not item.box_id:
                raise StudioError('delete_box requires box_id.', code='invalid_arguments')
            idx, _ = _find_box(tl, item.box_id)
            tl['boxes'].pop(idx)
            if isinstance(tl.get('bridges'), list):
                tl['bridges'] = [b for b in tl['bridges'] if not (isinstance(b, dict) and b.get('before') == item.box_id)]
            _cleanup_loop_flags(tl)
            applied.append(f'delete_box:{item.box_id}')

        elif op == 'trim_box':
            if not item.box_id:
                raise StudioError('trim_box requires box_id.', code='invalid_arguments')
            _, box = _find_box(tl, item.box_id)
            if item.trim_in is not None:
                if item.trim_in < 0:
                    raise StudioError('trim_in must be >= 0.', code='invalid_arguments')
                box['trim_in'] = item.trim_in
            if item.clear_trim_out:
                box.pop('trim_out', None)
            elif item.trim_out is not None:
                if item.trim_out <= (box.get('trim_in') or 0):
                    raise StudioError('trim_out must exceed trim_in.', code='invalid_arguments')
                box['trim_out'] = item.trim_out
            _cleanup_loop_flags(tl)
            _ensure_requires(tl, 'clip-edits-1')
            applied.append(f'trim_box:{item.box_id}')

        elif op == 'split_box':
            if not item.box_id or not item.new_box_id or item.frame is None or item.frame <= 0:
                raise StudioError('split_box requires box_id, new_box_id, and positive clip-local frame.', code='invalid_arguments')
            if any(isinstance(b, dict) and b.get('id') == item.new_box_id for b in tl['boxes']):
                raise StudioError(f'Box id {item.new_box_id!r} already exists.', code='invalid_arguments')
            idx, left = _find_box(tl, item.box_id)
            was_loop_closing = bool(left.get('loop_to_start') is True) and idx == _last_clip_index(tl)
            old_trim_in = int(left.get('trim_in') or 0)
            old_trim_out = left.get('trim_out')
            split_at = old_trim_in + item.frame
            if old_trim_out is not None and split_at >= int(old_trim_out):
                raise StudioError('split frame exceeds box trim_out.', code='invalid_arguments')
            right = copy.deepcopy(left)
            right['id'] = item.new_box_id
            right['trim_in'] = split_at
            if _tracks_enabled(tl) and type(left.get('start')) is int:
                right['start'] = left['start'] + item.frame
            if old_trim_out is not None:
                right['trim_out'] = old_trim_out
            else:
                right.pop('trim_out', None)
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
            left['trim_out'] = split_at
            tl['boxes'].insert(idx + 1, right)
            _cleanup_loop_flags(tl)
            _ensure_requires(tl, 'clip-edits-1')
            applied.append(f'split_box:{item.box_id}->{item.new_box_id}')

        elif op == 'freeze_frame':
            if not item.box_id:
                raise StudioError('freeze_frame requires box_id.', code='invalid_arguments')
            _, box = _find_box(tl, item.box_id)
            if item.freeze is None:
                box.pop('freeze', None)
            else:
                box['freeze'] = copy.deepcopy(item.freeze)
                box.pop('loop_to_start', None)
                _ensure_requires(tl, 'clip-edits-1')
            _cleanup_loop_flags(tl)
            applied.append(f'freeze_frame:{item.box_id}')

        elif op == 'add_patch':
            if not item.box_id or not isinstance(item.patch, dict) or not item.patch.get('id'):
                raise StudioError('add_patch requires box_id and patch object with id.', code='invalid_arguments')
            _, box = _find_box(tl, item.box_id)
            patch = copy.deepcopy(item.patch)
            _normalize_seed_in_dict(patch)
            patches = box.setdefault('patches', [])
            if any(isinstance(p, dict) and p.get('id') == patch['id'] for p in patches):
                raise StudioError(f"Patch id {patch['id']!r} already exists on box {item.box_id!r}.", code='invalid_arguments')
            patches.append(patch)
            _ensure_requires(tl, 'clip-edits-1')
            applied.append(f"add_patch:{item.box_id}/{patch['id']}")

        elif op == 'update_patch':
            pid = item.patch_id or (item.patch or {}).get('id')
            if not item.box_id or not pid or not isinstance(item.patch, dict):
                raise StudioError('update_patch requires box_id, patch_id, and patch fields.', code='invalid_arguments')
            _, box = _find_box(tl, item.box_id)
            patches = box.get('patches') or []
            target_patch = next((p for p in patches if isinstance(p, dict) and p.get('id') == pid), None)
            if target_patch is None:
                raise StudioError(f'Patch {pid!r} not found on box {item.box_id!r}.', code='invalid_arguments')
            updates = copy.deepcopy(item.patch)
            _normalize_seed_in_dict(updates)
            target_patch.update(updates)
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
            applied.append(f'remove_patch:{item.box_id}/{item.patch_id}')

        elif op == 'add_marker':
            if not isinstance(item.marker, dict) or not item.marker.get('id'):
                raise StudioError('add_marker requires marker object with id and frame.', code='invalid_arguments')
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
                existing.update(layer)
            else:
                layers.append(layer)
            if item.switch is not None:
                box['switch'] = copy.deepcopy(item.switch)
            box.pop('loop_to_start', None)
            _ensure_requires(tl, 'video-layers-1')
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
            if existing is not None:
                if item.audio_slot and 'slot' not in clip:
                    clip['slot'] = item.audio_slot
                existing.update(clip)
                slot = existing.get('slot') or slot
            else:
                if clip.get('file'):
                    if not slot:
                        slot = _free_audio_slot(tl)
                    elif slot in _WIRED_AUDIO_SLOTS:
                        raise StudioError(
                            f'Uploaded audio clip cannot use wired input slot {slot!r}; '
                            'use @audio4+ or omit slot to auto-allocate from @audio4+.',
                            code='invalid_arguments',
                        )
                    clip['slot'] = slot
                elif item.audio_slot and 'slot' not in clip:
                    clip['slot'] = item.audio_slot
                clips.append(clip)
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

    return applied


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
            'GET /h3c/api/v1/projects/{project_id}',
            'PUT /h3c/api/v1/projects/{project_id}',
        ),
    )
    def h3_timeline_edit(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        operations: list[TimelineOperation],
    ) -> dict[str, Any]:
        """Revision-checked, uint64-safe NLE & settings editor: boxes, seamless loop, trims, splits, freezes, patches, markers, layers, audio, scene maps."""
        if target.kind == 'managed':
            project = self.client.json(managed_project_path(target))
            expected_num = managed_revision(expected_revision)
            if project.get('revision') != expected_num:
                raise StudioError('Saved managed project revision changed; reread before retrying.',
                                  code='revision_conflict', status=409,
                                  details={'current_revision': {'project': project.get('revision')}})
            doc = {key: project[key] for key in ('name', 'timeline', 'settings', 'assets', 'consumer', 'semantic_boxes') if key in project}
            applied = apply_timeline_operations(doc, operations)
            saved = self.client.json(
                managed_project_path(target),
                method='PUT',
                body={**doc, 'expected_revision': expected_num},
            )
            return {**managed_view(saved), 'applied_operations': applied}

        view = self.post('/h3c/agent/projects/read', {'target': target.wire()})
        if view.get('revision') != expected_revision:
            raise StudioError('Saved native project revision changed; reread before retrying.',
                              code='revision_conflict', status=409,
                              details={'current_revision': view.get('revision')})
        doc = parse_json_object(view['document_json'])
        applied = apply_timeline_operations(doc, operations)
        saved = self.post(
            '/h3c/agent/projects/save',
            dict(target=target.wire(), expected_revision=expected_revision, document=doc),
        )
        return {**saved, 'applied_operations': applied}

    @studio_tool(
        'h3_plan_video',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/api/v1/projects/{project_id}/plan', 'POST /h3c/timeline/prepare', 'POST /h3c/timeline/regeneration'),
    )
    def h3_plan_video(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        selection: VideoSelection = Field(default_factory=VideoSelection),
    ) -> dict[str, Any]:
        """Inspect render dependencies, reuse, and continuity preflight without queueing work. Supports boxes, bridges, layers, patches, flatten."""
        if target.kind == 'native':
            return self.native_jobs.prepare(target, expected_revision, selection.wire_native())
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
        routes=('POST /h3c/api/v1/projects/{project_id}/jobs', 'POST /prompt'),
    )
    def h3_render_video(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        request_key: str,
        plan_sha256: str,
        selection: VideoSelection = Field(default_factory=VideoSelection),
        takes_count: int = Field(1, ge=1, le=10),
    ) -> dict[str, Any]:
        """Submit approved video render work under a permanent request_key. Supports layers, patches, flatten, rebuild_continuity, defer_full_video, and takes_count."""
        if target.kind == 'native':
            return self.native_jobs.submit_video(
                target, expected_revision, selection.wire_native(), plan_sha256, request_key, takes_count=takes_count,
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
        routes=('POST /h3c/timeline/video/build',),
    )
    def h3_timeline_build_video(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        quality: Literal['draft', 'master'] = 'draft',
    ) -> dict[str, Any]:
        """Trigger on-demand build of a native timeline's draft preview or final blended master full video."""
        _, body = self.ctx.domain(target, expected_revision, {'quality': quality})
        return self.post('/h3c/timeline/video/build', body, timeout=self.client.long_timeout)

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
