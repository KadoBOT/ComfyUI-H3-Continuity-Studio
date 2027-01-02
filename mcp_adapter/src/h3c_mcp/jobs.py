"""One explicit native unit per submission; uncertain delivery is never retried."""
import copy
import hashlib
import json
import math
import re
import uuid
from urllib.parse import quote, urlencode

from .context import NativeContextHelper, parse_uint64_seed
from .receipts import ReceiptStore
from .transport import StudioError, encoded

_FPS = 24
_STILL_TERMINAL = frozenset({'complete', 'failed', 'cancelled'})
_STILL_SCOPES = frozenset({'missing', 'unaccepted', 'all', 'selected'})
_STILL_KINDS = frozenset({'first', 'last', 'shot'})
_ACTIVE_NATIVE_PROMPT_STATES = frozenset({'accepted', 'queued', 'running'})

STORY_ROUTES = {
    'outline': '/h3c/story/outline',
    'expand': '/h3c/story/expand',
    'ripple': '/h3c/story/ripple',
    'write': '/h3c/story/write',
    'cast': '/h3c/story/cast',
    'check': '/h3c/story/check',
    'still_prompts': '/h3c/still-prompts/prepare',
}
_STORY_RESERVED = {
    'name', 'sequence', 'snapshot', 'story', 'timeline', 'workflow',
    'project_id', 'client', 'timeline_node', 'timeline_id', 'prompt', 'prompt_id', 'request_id',
}
_TRANSIENT_RENDER_KEYS = (
    'render_box', 'render_bridge', 'render_layer', 'render_patch', 'render_flatten',
    'rebuild_continuity', 'defer_full_video', 'unfreeze_ending',
)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                                     separators=(',', ':')).encode()).hexdigest()


def settled(value):
    """`value` with whole-number floats as integers: ComfyUI rewrites an INT given for a FLOAT input as 24.0 (and the
    reverse) while validating, so a graph read back from its history differs from the one submitted only this way."""
    if isinstance(value, float) and value.is_integer() and abs(value) < 2 ** 53:
        return int(value)
    if isinstance(value, list):
        return [settled(item) for item in value]
    if isinstance(value, dict):
        return {key: settled(item) for key, item in value.items()}
    return value


def set_input(api, node, name, value):
    inputs = api[node]['inputs']
    previous = inputs.get(name)
    if isinstance(previous, list):
        source = api.get(str(previous[0]), {})
        if len(previous) != 2 or previous[1] != 0 or not source.get('class_type', '').startswith('Primitive'):
            raise StudioError(f'Recapture a snapshot with a literal or Primitive {name} input.', code='execution_snapshot_required')
        source['inputs']['value'] = value
    else:
        inputs[name] = value


def closure(api, outputs):
    result = {}

    def visit(identity):
        if identity in result:
            return
        if identity not in api:
            raise StudioError('Snapshot has a missing dependency.', code='execution_snapshot_required')
        result[identity] = api[identity]
        for value in api[identity].get('inputs', {}).values():
            if isinstance(value, list) and len(value) == 2:
                visit(str(value[0]))

    for identity in outputs:
        visit(identity)
    return result


def _is_finite_number(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(float(value))


def _snap_frames(raw_len, fresh):
    offset = 5 if fresh else 0
    return 17 * max(1, round((raw_len - offset) / 17)) + offset


def _box_base_frames(box, *, fresh=None):
    if not isinstance(box, dict):
        return None
    freeze = box.get('freeze')
    if isinstance(freeze, dict):
        freeze_frames = freeze.get('frames', 24)
        if type(freeze_frames) is int and freeze_frames >= 1:
            return freeze_frames
    raw_frames = box.get('frames')
    if _is_finite_number(raw_frames) and float(raw_frames) > 0:
        raw_len = round(float(raw_frames))
    else:
        raw_seconds = box.get('seconds')
        if _is_finite_number(raw_seconds) and float(raw_seconds) > 0:
            raw_len = round(float(raw_seconds) * _FPS)
        else:
            return None
    if bool(box.get('exact')) or bool(box.get('imported')):
        return raw_len
    if fresh is not None:
        return _snap_frames(raw_len, fresh)
    return raw_len


def _box_visible_frames(box, *, fresh=None):
    if not isinstance(box, dict):
        return 0
    freeze = box.get('freeze')
    is_freeze = isinstance(freeze, dict)
    base = _box_base_frames(box, fresh=fresh)
    rendered = base if base is not None else 0
    trim_in = box.get('trim_in') if type(box.get('trim_in')) is int and box.get('trim_in', 0) > 0 else 0
    trim_out = min(rendered, box['trim_out']) if type(box.get('trim_out')) is int else rendered
    trimmed = max(0, trim_out - trim_in)
    if is_freeze or trimmed <= 0:
        return trimmed
    raw_speed = box.get('speed')
    if type(raw_speed) is not bool and isinstance(raw_speed, (int, float)):
        speed = float(raw_speed)
        if math.isfinite(speed) and 0.25 <= speed <= 4.0 and speed != 1.0:
            return max(1, math.floor(trimmed / speed + 0.5))
    return trimmed


def _tracks_enabled(timeline):
    return isinstance(timeline.get('tracks'), list)


def _previous_index(timeline, index, adjacent=True):
    boxes = timeline.get('boxes') or []
    if not _tracks_enabled(timeline):
        return index - 1 if index > 0 else None
    if not 0 <= index < len(boxes):
        return None
    box = boxes[index]
    track = box.get('track')
    target_start = box.get('start', 0)
    before = None
    best_start = None
    for i, other in enumerate(boxes):
        if other.get('track') != track:
            continue
        start = other.get('start', 0)
        if start < target_start or (start == target_start and i < index):
            if best_start is None or start > best_start or (start == best_start and i > before):
                before = i
                best_start = start
    if before is None:
        return None
    if adjacent and boxes[before].get('start', 0) + _box_visible_frames(boxes[before], fresh=_is_fresh(timeline, before)) != target_start:
        return None
    return before


def _following_index(timeline, index):
    boxes = timeline.get('boxes') or []
    if not _tracks_enabled(timeline):
        return index + 1 if index + 1 < len(boxes) else None
    if not 0 <= index < len(boxes):
        return None
    box = boxes[index]
    track = box.get('track')
    target_start = box.get('start', 0)
    after = None
    best_start = None
    for i, other in enumerate(boxes):
        if other.get('track') != track:
            continue
        start = other.get('start', 0)
        if start > target_start or (start == target_start and i > index):
            if best_start is None or start < best_start or (start == best_start and i < after):
                after = i
                best_start = start
    if after is None:
        return None
    if target_start + _box_visible_frames(box, fresh=_is_fresh(timeline, index)) != boxes[after].get('start', 0):
        return None
    return after


def _is_fresh(timeline, index):
    boxes = timeline.get('boxes') or []
    if not 0 <= index < len(boxes):
        return True
    return bool(boxes[index].get('cut')) or _previous_index(timeline, index, adjacent=False) is None


def _continuing_follower(timeline, index):
    after = _following_index(timeline, index)
    if after is not None and not _is_fresh(timeline, after):
        return after
    return None


def _is_last_frame_disabled(timeline, index):
    return _continuing_follower(timeline, index) is not None or _is_loop_closing(timeline, index)


def _track_priority(timeline):
    tracks = timeline.get('tracks') or []
    return {t['id']: i for i, t in enumerate(tracks) if isinstance(t, dict) and isinstance(t.get('id'), str)}


def _first_clip_index(timeline):
    boxes = timeline.get('boxes') or []
    if not boxes:
        return None
    if not _tracks_enabled(timeline):
        return 0
    priority = _track_priority(timeline)
    spans = []
    for i, box in enumerate(boxes):
        if not isinstance(box, dict):
            continue
        start = box.get('start') if type(box.get('start')) is int else 0
        end = start + _box_visible_frames(box, fresh=_is_fresh(timeline, i))
        spans.append((i, start, end, priority.get(box.get('track'), -1)))
    if not spans:
        return None
    covering_zero = [s for s in spans if s[1] <= 0 < s[2]]
    if covering_zero:
        return max(covering_zero, key=lambda s: (s[3], s[0]))[0]
    min_start = min(s[1] for s in spans)
    earliest = [s for s in spans if s[1] == min_start]
    return max(earliest, key=lambda s: (s[3], s[0]))[0]


def _last_clip_index(timeline):
    boxes = timeline.get('boxes') or []
    if not boxes:
        return None
    if not _tracks_enabled(timeline):
        return len(boxes) - 1
    priority = _track_priority(timeline)
    spans = []
    for i, box in enumerate(boxes):
        if not isinstance(box, dict):
            continue
        start = box.get('start') if type(box.get('start')) is int else 0
        end = start + _box_visible_frames(box, fresh=_is_fresh(timeline, i))
        spans.append((i, start, end, priority.get(box.get('track'), -1)))
    if not spans:
        return None
    max_end = max(s[2] for s in spans)
    at_end = [s for s in spans if s[2] == max_end and _continuing_follower(timeline, s[0]) is None]
    if not at_end:
        return None
    return max(at_end, key=lambda s: (s[3], s[0]))[0]


def _is_loop_disallowed_box(box):
    if not isinstance(box, dict):
        return True
    return bool(box.get('imported') is True or box.get('freeze') or box.get('layers'))


def _is_loop_closing(timeline, index):
    boxes = timeline.get('boxes') or []
    if not 0 <= index < len(boxes):
        return False
    box = boxes[index]
    if not isinstance(box, dict) or box.get('loop_to_start') is not True:
        return False
    if _is_loop_disallowed_box(box):
        return False
    return index == _last_clip_index(timeline)


def _shot_frames(prompt, carried, last):
    text = prompt if isinstance(prompt, str) else ''
    dialogue = list(re.finditer(r'<d>[\s\S]*?(?:</d>|$)', text))
    base = ['integrated_multimodal_description', 'overall_soundscape', 'non_diegetic_music']
    ref = ['subject_definitions', 'summary', 'retention_analysis', 'detailed_description', *base[1:]]
    headers = [
        m for m in re.finditer(r'^[ \t]*(' + '|'.join(dict.fromkeys(base + ref)) + r'):', text, re.MULTILINE)
        if not any(d.start() <= m.start() < d.end() for d in dialogue)
    ]
    structured = [m[1] for m in headers] in (base, ref)
    start, end = 0, len(text)
    if structured:
        scene = next(i for i, m in enumerate(headers) if m[1] in ('detailed_description', base[0]))
        start, end = headers[scene].end(), headers[scene + 1].start()
    source = text[start:end]
    marked = source if structured else re.sub(r'<d>[\s\S]*?(?:</d>|$)', lambda m: ' ' * len(m[0]), source)
    flags = re.MULTILINE if structured else re.MULTILINE | re.IGNORECASE
    markers = [
        m for m in re.finditer(r'^[ \t]*\[Shot ([1-9]\d*)\](?=\s|$)', marked, flags)
        if not structured or not any(d.start() <= start + m.start() < d.end() for d in dialogue)
    ]
    numbers = [int(m[1]) for m in markers]
    frames = {}
    for i, marker in enumerate(markers):
        shot = int(marker[1])
        if numbers.count(shot) != 1:
            continue
        body = source[marker.end():markers[i + 1].start() if i + 1 < len(markers) else len(source)].strip()
        match = re.match(r'At (\d+):(\d+)\.(\d+),', body, re.IGNORECASE)
        generated = math.floor((int(match[1]) * 60 + int(match[2]) + int(match[3]) / 1000) * _FPS + 0.5) if match else 0
        frame = 0 if shot == 1 else max(0, generated - (carried - 1 if carried else 0)) if match else None
        if frame is not None and frame <= last:
            frames[shot] = frame
    return frames


def _canonical_still_target(raw):
    if raw is None:
        return {'kind': 'first'}
    if not isinstance(raw, dict):
        raise StudioError('frame_target must be an object with kind first, last, or shot.', code='invalid_arguments')
    kind = raw.get('kind')
    if kind == 'first':
        if set(raw) - {'kind'}:
            raise StudioError('first target accepts no extra fields.', code='invalid_arguments')
        return {'kind': 'first'}
    if kind == 'last':
        if set(raw) - {'kind'}:
            raise StudioError('last target accepts no extra fields.', code='invalid_arguments')
        return {'kind': 'last'}
    if kind == 'shot':
        shot = raw.get('shot')
        if type(shot) is not int or shot < 1 or (set(raw) - {'kind', 'shot'}):
            raise StudioError('shot target requires a positive integer shot number.', code='invalid_arguments')
        return {'kind': 'first'} if shot == 1 else {'kind': 'shot', 'shot': shot}
    raise StudioError('frame_target.kind must be first, last, or shot.', code='invalid_arguments')


def _still_target_key(target):
    norm = _canonical_still_target(target)
    return f"shot:{norm['shot']}" if norm['kind'] == 'shot' else norm['kind']


def _preview_target_key(item):
    if not isinstance(item, dict):
        return None
    if isinstance(item.get('target'), dict):
        try:
            return _still_target_key(item['target'])
        except StudioError:
            return None
    shot = item.get('shot')
    if type(shot) is int and shot >= 1:
        return 'first' if shot == 1 else f'shot:{shot}'
    return None


def _box_frame_targets(timeline, index, context_frames):
    boxes = timeline.get('boxes') or []
    box = boxes[index]
    fresh = _is_fresh(timeline, index)
    carried = 0 if fresh else context_frames
    frames = box.get('frames') if type(box.get('frames')) is int else _box_visible_frames(box, fresh=fresh)
    last = max(0, frames - (1 if fresh else 0))
    shot_map = _shot_frames(box.get('prompt', ''), carried, last)
    targets = [({'kind': 'first'}, 0)]
    for shot_num, frame in sorted(((n, f) for n, f in shot_map.items() if n != 1), key=lambda pair: (pair[1], pair[0])):
        targets.append(({'kind': 'shot', 'shot': shot_num}, frame))
    if last != 0:
        targets.append(({'kind': 'last'}, last))
    return targets


def _resolve_saved_still_prompt(timeline, box, target):
    tkey = _still_target_key(target)
    for item in box.get('previews') or ():
        if _preview_target_key(item) == tkey:
            text = item.get('still_prompt')
            if isinstance(text, str) and text.strip():
                return text, 'manual'
    prep = timeline.get('still_prompt_preparation')
    if isinstance(prep, dict):
        for record in prep.get('prompts') or ():
            if not isinstance(record, dict):
                continue
            for member in record.get('members') or ():
                if (isinstance(member, dict) and member.get('box') == box.get('id')
                        and isinstance(member.get('target'), dict)
                        and _preview_target_key({'target': member['target']}) == tkey):
                    text = record.get('prompt')
                    if isinstance(text, str) and text.strip():
                        return text, 'prepared'
    clip_prompt = box.get('prompt')
    if isinstance(clip_prompt, str) and clip_prompt.strip():
        return clip_prompt, 'clip'
    return '', 'none'


def _has_in_flight_still(timeline, box_id, tkey):
    for receipt in timeline.get('still_requests') or ():
        if not isinstance(receipt, dict) or receipt.get('historical'):
            continue
        if receipt.get('state') in _STILL_TERMINAL:
            continue
        if receipt.get('box') != box_id:
            continue
        target = receipt.get('target')
        if isinstance(target, dict) and target.get('kind') == 'patch_frame':
            continue
        if _preview_target_key({'target': target}) == tkey:
            return True
    return False


def _has_rendered_status(native_status, box_id):
    if not isinstance(native_status, dict):
        return False
    for row in native_status.get('boxes') or ():
        if isinstance(row, dict) and row.get('id', row.get('box')) == box_id:
            return row.get('status') in ('done', 'outdated') or bool((row.get('video') or {}).get('file'))
    return False


def _disabled_refs_set(timeline):
    raw = timeline.get('disabled_refs') or ()
    return {item for item in raw if isinstance(item, str)}


_STILL_PREPARE_BATCH_SIZE = 20
_STILL_PREPARE_BATCH_VL_SIZE = 8
_REQUIRED_PREPARED_STILL_KEYS = ('prompt_id', 'prompt', 'outputs', 'provenance')


def _validate_prepared_still(prepared):
    if not isinstance(prepared, dict):
        raise StudioError('Batch still prepare returned a malformed item.', code='invalid_response')
    missing = [key for key in _REQUIRED_PREPARED_STILL_KEYS if key not in prepared]
    if missing:
        raise StudioError(
            f"Batch still prepare item missing required field(s): {', '.join(missing)}.",
            code='invalid_response',
        )
    if not isinstance(prepared['prompt_id'], str) or not prepared['prompt_id'].strip():
        raise StudioError('Batch still prepare item has an invalid prompt_id.', code='invalid_response')
    if not isinstance(prepared['prompt'], dict):
        raise StudioError('Batch still prepare item has an invalid prompt graph.', code='invalid_response')
    if not isinstance(prepared['outputs'], list):
        raise StudioError('Batch still prepare item has an invalid outputs list.', code='invalid_response')
    if not isinstance(prepared['provenance'], dict):
        raise StudioError('Batch still prepare item has invalid provenance.', code='invalid_response')
    return prepared


def _workflow_has_continuity_vision(workflow_api):
    if not isinstance(workflow_api, dict):
        return False

    def _present(val):
        if isinstance(val, str):
            return bool(val.strip())
        # Wired link (e.g. PrimitiveString, StringConcatenate, CustomCombo): conservatively treat as configured.
        return isinstance(val, list) and len(val) == 2

    for node in workflow_api.values():
        if not isinstance(node, dict) or node.get('class_type') != 'H3C_Story':
            continue
        inputs = node.get('inputs')
        if not isinstance(inputs, dict):
            continue
        has_base = _present(inputs.get('base_url'))
        if _present(inputs.get('vision_model')) and (_present(inputs.get('vision_base_url')) or has_base):
            return True
        if inputs.get('pictures', True) is not False and _present(inputs.get('model')) and has_base:
            return True
    return False


def _timeline_has_continuity_sources(timeline, native_status):
    if isinstance(native_status, dict):
        for row in native_status.get('boxes') or ():
            if isinstance(row, dict) and (
                row.get('status') in ('done', 'outdated') or bool((row.get('video') or {}).get('file'))
            ):
                return True
    if isinstance(timeline, dict):
        for box in timeline.get('boxes') or ():
            if not isinstance(box, dict):
                continue
            for preview in box.get('previews') or ():
                if isinstance(preview, dict) and preview.get('guide'):
                    return True
    return False


class NativeJobs:
    def __init__(self, client, state_dir, context_helper=None):
        self.client = client
        self.store = ReceiptStore(state_dir, client.base_url)
        self.ctx = context_helper or NativeContextHelper(client)

    def _post(self, path, body, *, timeout=None):
        return self.client.json(path, method='POST', body=body, timeout=timeout)

    def _prepare(self, target, revision, selection, *, server_batch=False):
        plan, graph, ui, outputs, _, _ = self._prepare_impl(target, revision, selection, server_batch=server_batch)
        return plan, graph, ui, outputs

    def _prepare_impl(self, target, revision, selection, *, server_batch=False):
        if server_batch and (target.kind != 'native' or selection.get('kind', 'all') != 'all'):
            raise StudioError(
                'server_batch=True requires target.kind="native" and selection.kind="all".',
                code='unsupported_target_operation',
            )
        context = self.ctx.context(target, revision, 'video_plan')
        api = copy.deepcopy(context['workflow']['api'])
        node = target.timeline_node
        validation = copy.deepcopy(api)
        validation[node]['inputs'].update(name=context['name'], timeline=encoded(context['timeline']).decode())
        prepared = self._post('/h3c/timeline/prepare', dict(
            version=1, name=context['name'], timeline=context['timeline'],
            settings=context['settings'], workflow=dict(api=validation, timeline_node=node),
            assets=context.get('assets', []),
        ))
        line = copy.deepcopy(prepared['timeline'])
        base_timeline = copy.deepcopy(line)
        for transient in _TRANSIENT_RENDER_KEYS:
            base_timeline.pop(transient, None)
        kind = selection.get('kind', 'all')
        ids = selection.get('ids', [])
        if kind not in ('all', 'boxes', 'bridges', 'layers', 'patches', 'flatten') or not isinstance(ids, list) or any(not isinstance(v, str) for v in ids):
            raise StudioError('Use all, boxes, bridges, layers, patches, or flatten with string ids.', code='invalid_selection')
        boxes = line.get('boxes', [])
        known_boxes = {box['id'] for box in boxes}
        known_layers = {layer['id'] for box in boxes for layer in (box.get('layers') or []) if isinstance(layer, dict) and layer.get('id')}
        known_patches = {patch['id'] for box in boxes for patch in (box.get('patches') or []) if isinstance(patch, dict) and patch.get('id')}

        if kind in ('boxes', 'bridges', 'flatten') and (not ids or not set(ids) <= known_boxes):
            raise StudioError('Selection must identify existing boxes.', code='invalid_selection')
        if kind == 'layers' and (not ids or not set(ids) <= known_layers):
            raise StudioError('Selection must identify existing video layer ids.', code='invalid_selection')
        if kind == 'patches' and (not ids or not set(ids) <= known_patches):
            raise StudioError('Selection must identify existing patch ids.', code='invalid_selection')

        status = context.get('native_status', {})
        if status.get('ok') is False:
            raise StudioError(str(status.get('error')), code='invalid_native_state')
        by_id = {row.get('id', row.get('box')): row for row in status.get('boxes', [])}

        if selection.get('unfreeze_ending') and selection.get('rebuild_continuity') is not None:
            raise StudioError('unfreeze_ending cannot be combined with rebuild_continuity.', code='invalid_arguments')

        include_outdated = bool(selection.get('include_outdated'))
        rerender_all = kind == 'all' and bool(selection.get('rerender'))
        keep_seeds = bool(selection.get('keep_seeds'))
        unit = None
        batch_plan_summary = None
        use_unfreeze = False
        if kind == 'all' and (include_outdated or rerender_all or server_batch):
            bp_body = dict(
                name=context['name'], timeline=encoded(line).decode(),
                settings=context['settings'], workflow=api, timeline_node=node,
            )
            if rerender_all:
                bp_body['include_all'] = True
            elif not include_outdated:
                bp_body['selected_outdated'] = []
            bp = self._post('/h3c/timeline/batch-plan', bp_body)
            if not bp.get('ok'):
                raise StudioError(str(bp.get('error') or 'Batch plan failed.'), code='invalid_native_state')
            all_steps = [
                step for step in (bp.get('steps') or [])
                if not (step.get('kind') == 'bridge' and step.get('mode') not in ('insert', 'flf2va', 'edit'))
            ]
            steps = (
                all_steps
                if (include_outdated or rerender_all)
                else [step for step in all_steps if step.get('role') == 'unrendered']
            )
            if keep_seeds:
                steps = [
                    ({**step, 'keep_seed': True} if step.get('kind') in ('box', 'layer') else dict(step))
                    for step in steps
                ]
            first_step = steps[0] if steps else None
            if first_step is not None:
                step_kind = first_step.get('kind')
                step_id = first_step.get('id')
                if step_kind == 'box':
                    box_index = next((i + 1 for i, b in enumerate(boxes) if b.get('id') == step_id), first_step.get('number'))
                    unit = dict(kind='box', id=step_id, index=box_index)
                    use_unfreeze = bool((include_outdated or rerender_all) and first_step.get('unfreeze_ending'))
                elif step_kind == 'layer':
                    unit = dict(kind='layer', id=step_id)
                elif step_kind == 'bridge':
                    unit = dict(kind='bridge', id=step_id)
                else:
                    raise StudioError(f'Unsupported batch plan step kind: {step_kind!r}.', code='invalid_native_state')
            batch_plan_summary = dict(
                total_steps=len(steps),
                outdated_count=len(bp.get('outdated_items') or []),
                steps=steps,
                affected_replacements=bp.get('affected_replacements') or [],
                skip_outdated_blocked=bp.get('skip_outdated_blocked') or {'blocked': False, 'blockers': []},
            )
            if 'preflight_warnings' in bp:
                batch_plan_summary['preflight_warnings'] = bp.get('preflight_warnings') or []
            if 'preflight_summary' in bp:
                batch_plan_summary['preflight_summary'] = bp.get('preflight_summary')
            if rerender_all:
                batch_plan_summary['rendered_count'] = len(bp.get('rendered_items') or [])
        else:
            if kind == 'boxes' and selection.get('unfreeze_ending'):
                use_unfreeze = True
            disabled_ids = {
                b.get('id')
                for b in boxes
                if isinstance(b, dict) and b.get('disabled') is True and isinstance(b.get('id'), str)
            }
            box_by_id = {b['id']: b for b in boxes if isinstance(b, dict) and isinstance(b.get('id'), str)}

            def _box_visible_frames(b: dict) -> int:
                freeze_spec = b.get('freeze')
                if isinstance(freeze_spec, dict) and isinstance(freeze_spec.get('frames'), int):
                    return max(0, int(freeze_spec['frames']))
                raw_frames = int(b.get('frames') or 0)
                trim_in = int(b.get('trim_in') or 0)
                trim_out = b.get('trim_out')
                end_f = int(trim_out) if isinstance(trim_out, int) else raw_frames
                trimmed = max(0, end_f - trim_in)
                speed = b.get('speed')
                if isinstance(speed, (int, float)) and not isinstance(speed, bool) and float(speed) > 0 and float(speed) != 1.0:
                    return max(1, int(math.floor(trimmed / float(speed) + 0.5))) if trimmed > 0 else 0
                return trimmed

            pred_by_id: dict[str, str | None] = {}
            track_pred_by_id: dict[str, str | None] = {}
            first_clip_id: str | None = None
            last_clip_id: str | None = None
            if isinstance(line.get('tracks'), list) and line.get('tracks'):
                tracks_list = [t for t in line['tracks'] if isinstance(t, dict) and isinstance(t.get('id'), str)]
                track_priority = {t['id']: idx for idx, t in enumerate(tracks_list)}
                default_track = tracks_list[0]['id'] if tracks_list else ''
                by_track: dict[str, list[tuple[int, int, int, dict]]] = {}
                placed_items: list[tuple[str, str, int, int, int]] = []
                for i, b in enumerate(boxes):
                    if isinstance(b, dict) and isinstance(b.get('id'), str):
                        t_id = b.get('track') if isinstance(b.get('track'), str) and b.get('track') else default_track
                        start_f = int(b.get('start') or 0)
                        end_f = start_f + _box_visible_frames(b)
                        by_track.setdefault(t_id, []).append((start_f, end_f, i, b))
                        placed_items.append((b['id'], t_id, start_f, end_f, i))
                has_continuing_follower: set[str] = set()
                for items in by_track.values():
                    items.sort(key=lambda item: (item[0], item[2]))
                    for pos, (cur_start, _cur_end, _idx, b) in enumerate(items):
                        if pos > 0:
                            _prev_start, prev_end, _prev_idx, prev_box = items[pos - 1]
                            prev_id = prev_box['id']
                            track_pred_by_id[b['id']] = prev_id
                            if prev_end == cur_start:
                                pred_by_id[b['id']] = prev_id
                                if b.get('cut') is not True:
                                    has_continuing_follower.add(prev_id)
                            else:
                                pred_by_id[b['id']] = None
                        else:
                            track_pred_by_id[b['id']] = None
                            pred_by_id[b['id']] = None
                if placed_items:
                    covering = [item for item in placed_items if item[2] <= 0 < item[3]]
                    if covering:
                        first_clip_id = max(covering, key=lambda item: (track_priority.get(item[1], -1), item[4]))[0]
                    else:
                        min_start = min(item[2] for item in placed_items)
                        earliest = [item for item in placed_items if item[2] == min_start]
                        first_clip_id = max(earliest, key=lambda item: (track_priority.get(item[1], -1), item[4]))[0]
                    max_end = max(item[3] for item in placed_items)
                    last_candidates = [
                        item for item in placed_items
                        if item[3] == max_end and item[0] not in has_continuing_follower
                    ]
                    if last_candidates:
                        last_clip_id = max(last_candidates, key=lambda item: (track_priority.get(item[1], -1), item[4]))[0]
            else:
                for i, b in enumerate(boxes):
                    if isinstance(b, dict) and isinstance(b.get('id'), str):
                        prev_id = boxes[i - 1].get('id') if i > 0 and isinstance(boxes[i - 1], dict) else None
                        pred_by_id[b['id']] = prev_id
                        track_pred_by_id[b['id']] = prev_id
                if boxes and isinstance(boxes[0], dict) and isinstance(boxes[0].get('id'), str):
                    first_clip_id = boxes[0]['id']
                if boxes and isinstance(boxes[-1], dict) and isinstance(boxes[-1].get('id'), str):
                    last_clip_id = boxes[-1]['id']

            required_disabled_ids: set[str] = set()
            if disabled_ids:
                enabled_queue = [
                    b['id'] for b in boxes
                    if isinstance(b, dict) and isinstance(b.get('id'), str) and b['id'] not in disabled_ids
                ]
                seen_ids = set(enabled_queue)
                while enabled_queue:
                    cur_id = enabled_queue.pop(0)
                    cur_box = box_by_id.get(cur_id) or {}
                    deps: list[str] = []
                    if cur_box.get('cut') is not True:
                        p_id = pred_by_id.get(cur_id)
                        if isinstance(p_id, str):
                            deps.append(p_id)
                    mem_mode = cur_box.get('memory') or 'scene'
                    if mem_mode != 'off':
                        memories = cur_box.get('memories')
                        if isinstance(memories, list):
                            for mem_item in memories:
                                if isinstance(mem_item, dict) and isinstance(mem_item.get('box'), str):
                                    deps.append(mem_item['box'])
                        if cur_box.get('cut') is True and cur_box.get('new_scene') is not True:
                            prev_same_track = track_pred_by_id.get(cur_id)
                            if isinstance(prev_same_track, str):
                                deps.append(prev_same_track)
                    if cur_id not in disabled_ids:
                        for layer_item in (cur_box.get('layers') or []):
                            if isinstance(layer_item, dict) and (layer_item.get('memory') or 'off') != 'off':
                                layer_mems = layer_item.get('memories')
                                if isinstance(layer_mems, list):
                                    for mem_item in layer_mems:
                                        if isinstance(mem_item, dict) and isinstance(mem_item.get('box'), str):
                                            deps.append(mem_item['box'])
                                if cur_box.get('cut') is True and cur_box.get('new_scene') is not True:
                                    prev_same_track = track_pred_by_id.get(cur_id)
                                    if isinstance(prev_same_track, str):
                                        deps.append(prev_same_track)
                    if (
                        cur_box.get('loop_to_start') is True
                        and cur_id == last_clip_id
                        and isinstance(first_clip_id, str)
                        and first_clip_id != cur_id
                    ):
                        deps.append(first_clip_id)
                    for ref_key in ('source_take', 'audio_source_take'):
                        ref_val = cur_box.get(ref_key)
                        if isinstance(ref_val, str) and ref_val in box_by_id:
                            deps.append(ref_val)
                    freeze_spec = cur_box.get('freeze')
                    if isinstance(freeze_spec, dict):
                        f_ref = freeze_spec.get('source_take')
                        if isinstance(f_ref, str) and f_ref in box_by_id:
                            deps.append(f_ref)
                    for dep_id in deps:
                        if dep_id == cur_id or dep_id not in box_by_id:
                            continue
                        if dep_id in disabled_ids:
                            required_disabled_ids.add(dep_id)
                        if dep_id not in seen_ids:
                            seen_ids.add(dep_id)
                            enabled_queue.append(dep_id)

            if kind in ('all', 'boxes'):
                for index, box in enumerate(boxes):
                    box_id = box['id']
                    if kind == 'boxes' and box_id in ids:
                        unit = dict(kind='box', id=box_id, index=index + 1)
                        break
                    if kind == 'all':
                        row = by_id.get(box_id, {})
                        row_status = row.get('status')
                        is_disabled_skip = (
                            (row_status == 'disabled' and box_id not in required_disabled_ids)
                            or (
                                box_id in disabled_ids
                                and not row.get('disabled_prerequisite')
                                and box_id not in required_disabled_ids
                            )
                        )
                        if not is_disabled_skip and row_status not in ('done', 'outdated'):
                            unit = dict(kind='box', id=box_id, index=index + 1)
                            break
            if unit is None and kind in ('all', 'bridges'):
                bridge_by_before = {
                    b.get('before'): b
                    for b in (line.get('bridges') or [])
                    if isinstance(b, dict) and isinstance(b.get('before'), str)
                }
                for row in status.get('bridges', []):
                    identity = row.get('box', row.get('before'))
                    bridge_def = bridge_by_before.get(identity) or {}
                    mode = row.get('mode') or bridge_def.get('mode') or 'insert'
                    if mode not in ('insert', 'flf2va', 'edit'):
                        continue
                    is_bypassed = (
                        row.get('bypass') is True
                        or (row.get('bypass') is None and bridge_def.get('bypass') is True)
                        or row.get('status') == 'bypassed'
                    )
                    is_disabled_bridge = (
                        row.get('status') == 'disabled'
                        or identity in disabled_ids
                        or pred_by_id.get(identity) in disabled_ids
                    )
                    if kind == 'bridges' and identity in ids:
                        unit = dict(kind='bridge', id=identity)
                        break
                    if kind == 'all' and not is_bypassed and not is_disabled_bridge and row.get('status') != 'done':
                        unit = dict(kind='bridge', id=identity)
                        break
            if unit is None and kind == 'layers':
                unit = dict(kind='layer', id=ids[0])
            elif unit is None and kind == 'patches':
                unit = dict(kind='patch', id=ids[0])
            elif unit is None and kind == 'flatten':
                unit = dict(kind='flatten', id=ids[0])

        preflight = None
        if unit and unit['kind'] == 'box' and not use_unfreeze and not server_batch:
            preflight = self._post('/h3c/timeline/regeneration', dict(
                name=context['name'], timeline=encoded(line).decode(),
                settings=context['settings'], box=unit['id'], workflow=api, timeline_node=node,
            ))
        if server_batch and not include_outdated and not rerender_all and batch_plan_summary is not None:
            blocked = bool(batch_plan_summary['skip_outdated_blocked'].get('blocked'))
        else:
            blocked = bool(not use_unfreeze and preflight and preflight.get('needs_rebuild') and selection.get('rebuild_continuity') != preflight.get('receipt'))
        plan = dict(
            target=target.wire(), revision=revision, selection=selection, unit=unit,
            preparation_sha256=digest(prepared), authored_sha256=digest(context['timeline']),
            workflow_sha256=digest(api), preflight=preflight, blocked=blocked,
        )
        if server_batch:
            plan['server_batch'] = True
        if batch_plan_summary is not None:
            plan['batch_plan'] = batch_plan_summary
        for transient in _TRANSIENT_RENDER_KEYS:
            line.pop(transient, None)
        if unit:
            if unit['kind'] == 'box':
                line['render_box'] = unit['index']
                if use_unfreeze:
                    line['unfreeze_ending'] = True
            elif unit['kind'] == 'bridge':
                line['render_bridge'] = unit['id']
            elif unit['kind'] == 'layer':
                line['render_layer'] = unit['id']
            elif unit['kind'] == 'patch':
                line['render_patch'] = unit['id']
            elif unit['kind'] == 'flatten':
                line['render_flatten'] = unit['id']
            if preflight and preflight.get('needs_rebuild') and not blocked:
                line['rebuild_continuity'] = preflight['receipt']
        if selection.get('defer_full_video'):
            line['defer_full_video'] = True
        set_input(api, node, 'timeline', encoded(line).decode())
        return plan, closure(api, context['outputs']), context['workflow']['ui'], context['outputs'], context, base_timeline

    def prepare(self, target, revision, selection, *, server_batch=False):
        plan, _, _, _ = self._prepare(target, revision, selection, server_batch=server_batch)
        return dict(target=target.wire(), revision=revision, plan_sha256=digest(plan), plan=plan)

    def _find_server_batch(self, request_key):
        needle = request_key.strip()
        reply = self.client.json('/h3c/timeline/batches?include_finished=1')
        for item in reply.get('batches') or ():
            raw_key = item.get('request_key') if isinstance(item, dict) else None
            if isinstance(raw_key, str) and raw_key.strip() == needle:
                return item
        return None

    @staticmethod
    def _check_batch_replay_match(batch, target, sequence, expected_mode, request_key):
        batch_pid = batch.get('project_id')
        if (
            batch.get('mode') != expected_mode
            or (batch_pid and target.project_id and batch_pid != target.project_id)
            or batch.get('timeline_node') != target.timeline_node
            or (sequence and batch.get('sequence') != sequence)
        ):
            raise StudioError(
                f'Request key {request_key!r} already belongs to a different batch.',
                code='idempotency_conflict',
                status=409,
            )

    @staticmethod
    def _batch_result(record):
        batch = record.get('batch') if isinstance(record.get('batch'), dict) else record
        return dict(
            job=dict(kind='batch', id=record['id'], target=record['target'], request_key=record['request_key']),
            state=batch.get('state', record['state']),
            data=batch,
        )

    def _record_batch_receipt(self, request_key, request_hash, target, batch):
        record = dict(
            request_sha256=request_hash,
            state=batch['state'],
            kind='batch',
            id=batch['id'],
            target=target.wire(),
            request_key=request_key,
            batch=batch,
        )
        self.store.write(request_key, record)
        return self._batch_result(record)

    def submit_video(self, target, revision, selection, plan_sha256, request_key, *, takes_count=1, server_batch=False):
        if server_batch:
            if target.kind != 'native' or selection.get('kind', 'all') != 'all' or takes_count != 1:
                raise StudioError(
                    'server_batch=True requires target.kind="native", selection.kind="all", and takes_count=1.',
                    code='unsupported_target_operation',
                )
            if not isinstance(request_key, str) or not request_key.strip():
                raise StudioError('Submitting a server batch requires a non-empty request_key.', code='invalid_request_key')
            clean_key = request_key.strip()
            include_outdated = bool(selection.get('include_outdated'))
            rerender_all = bool(selection.get('rerender'))
            keep_seeds = bool(selection.get('keep_seeds'))
            expected_mode = 'steps' if (include_outdated or rerender_all) else 'unrendered'
            request_hash = digest(dict(
                kind='batch', target=target.wire(), revision=revision, selection=selection, plan_sha256=plan_sha256,
            ))
            with self.store.claim(clean_key, request_hash) as record:
                if record is not None:
                    return self._batch_result(record)

                existing_batch = self._find_server_batch(clean_key)
                if existing_batch is not None:
                    meta = self.client.json('/h3c/projects/' + quote(target.project_id, safe='') + '?meta=1')
                    self._check_batch_replay_match(
                        existing_batch, target, meta.get('sequence') or '', expected_mode, clean_key,
                    )
                    return self._record_batch_receipt(clean_key, request_hash, target, existing_batch)

                plan, _, ui, outputs, context, base_timeline = self._prepare_impl(
                    target, revision, selection, server_batch=True,
                )
                if digest(plan) != plan_sha256:
                    raise StudioError('Native plan changed; inspect a fresh plan.', code='plan_conflict')
                batch_summary = plan.get('batch_plan') or {}
                skip_blocked = batch_summary.get('skip_outdated_blocked') or {}
                if not include_outdated and not rerender_all and skip_blocked.get('blocked'):
                    blockers = skip_blocked.get('blockers') or []
                    reasons = [
                        str(item.get('message') or item.get('reason') or item.get('id') or 'outdated prerequisite')
                        for item in blockers if isinstance(item, dict)
                    ]
                    raise StudioError(
                        'Cannot skip outdated items: ' + ('; '.join(reasons) or 'required outdated prerequisite exists.'),
                        code='skip_outdated_blocked',
                        details=skip_blocked,
                    )
                bp_steps = batch_summary.get('steps') or []
                if not bp_steps:
                    raise StudioError('No eligible native batch steps remain.', code='nothing_to_render')
                if expected_mode == 'steps':
                    batch_steps = copy.deepcopy(bp_steps)
                else:
                    count = len(bp_steps)
                    batch_steps = [
                        {'kind': 'next', 'label': f'Run {i + 1}', 'defer_full_video': i < count - 1}
                        for i in range(count)
                    ]
                node = target.timeline_node
                clean_api = copy.deepcopy(context['workflow']['api'])
                clean_api[node]['inputs']['timeline'] = encoded(base_timeline).decode()
                clean_graph = closure(clean_api, outputs)
                raw_ctx = (context.get('settings') or {}).get('context_frames')
                context_frames = raw_ctx if type(raw_ctx) is int and raw_ctx >= 0 else None
                story = base_timeline.get('story')
                raw_title = story.get('title') if isinstance(story, dict) else None
                title = raw_title if isinstance(raw_title, str) and raw_title.strip() else context['name']
                body = dict(
                    sequence=context['name'],
                    project_id=target.project_id,
                    title=title,
                    mode=expected_mode,
                    steps=batch_steps,
                    timeline_node=node,
                    context_frames=context_frames,
                    prompt=clean_graph,
                    outputs=list(outputs),
                    workflow=ui if isinstance(ui, dict) else None,
                    base_timeline=base_timeline,
                    request_key=clean_key,
                )
                if keep_seeds:
                    body['keep_seeds'] = True
                reply = self.client.json('/h3c/timeline/batches', method='POST', body=body, key=clean_key)
                batch = reply.get('batch') if isinstance(reply.get('batch'), dict) else reply
                return self._record_batch_receipt(clean_key, request_hash, target, batch)

        if type(takes_count) is not int or not 1 <= takes_count <= 10:
            raise StudioError('takes_count must be an integer between 1 and 10.', code='invalid_arguments')
        if takes_count == 1:
            request_hash = digest(dict(target=target.wire(), revision=revision, selection=selection, plan_sha256=plan_sha256))
            with self.store.claim(request_key, request_hash) as record:
                if record is not None:
                    return self._result(record)
                plan, graph, ui, outputs = self._prepare(target, revision, selection)
                if digest(plan) != plan_sha256:
                    raise StudioError('Native plan changed; inspect a fresh plan.', code='plan_conflict')
                if plan['blocked']:
                    raise StudioError('Review continuity rebuild effects and supply its receipt in selection.rebuild_continuity.',
                                      code='continuity_consent_required', details=plan['preflight'])
                if plan['unit'] is None:
                    raise StudioError('No eligible native unit remains.', code='nothing_to_render')
                return self._submit_locked(request_key, request_hash, target, 'video', graph, ui, outputs)

        # Multiple takes: each take gets a deterministic child request_key so retries are idempotent per take.
        plan, graph, ui, outputs = self._prepare(target, revision, selection)
        if digest(plan) != plan_sha256:
            raise StudioError('Native plan changed; inspect a fresh plan.', code='plan_conflict')
        if plan['blocked']:
            raise StudioError('Review continuity rebuild effects and supply its receipt in selection.rebuild_continuity.',
                              code='continuity_consent_required', details=plan['preflight'])
        if plan['unit'] is None:
            raise StudioError('No eligible native unit remains.', code='nothing_to_render')
        jobs = []
        for idx in range(takes_count):
            take_key = f'{request_key}#take{idx + 1}'
            take_hash = digest(dict(target=target.wire(), revision=revision, selection=selection, plan_sha256=plan_sha256, take_index=idx + 1))
            with self.store.claim(take_key, take_hash) as record:
                if record is not None:
                    jobs.append(self._result(record))
                else:
                    jobs.append(self._submit_locked(take_key, take_hash, target, 'video', copy.deepcopy(graph), ui, outputs))
        primary = jobs[0]
        return {**primary, 'takes_count': takes_count, 'jobs': jobs}

    def submit_flatten(self, target, revision, box_id, request_key, *, defer_full_video=False):
        selection = {'kind': 'flatten', 'ids': [box_id]}
        if defer_full_video:
            selection['defer_full_video'] = True
        prepared = self.prepare(target, revision, selection)
        return self.submit_video(target, revision, selection, prepared['plan_sha256'], request_key)

    def _submit_locked(self, key, request_hash, target, kind, graph, ui, outputs, metadata=None, identity=None, result_receipt=None):
        identity = identity or str(uuid.uuid4())
        provenance = dict(request_id=identity, graph_sha256=digest(graph), target=target.wire())
        body = dict(prompt_id=identity, prompt=graph, client_id='h3c-mcp', partial_execution_targets=outputs,
                    extra_data=dict(extra_pnginfo={'workflow': ui}, h3c_agent=provenance, **(metadata or {})))
        record = dict(
            request_sha256=request_hash, state='submitting', kind=kind, id=identity, target=target.wire(),
            request_key=key, body=body, provenance=provenance,
            settled_prompt_sha256=digest(settled(graph)),
        )
        if result_receipt is not None:
            record['result_receipt'] = result_receipt
        self.store.write(key, record)
        try:
            reply = self._post('/prompt', body)
            if reply.get('prompt_id') != identity:
                raise StudioError('Host acknowledgement did not match the retained prompt id.')
            record['state'] = 'accepted'
        except StudioError as error:
            record.update(state='needs_reconciliation', delivery_error=error.result())
        self.store.write(key, record)
        return self._result(record)

    def _result(self, record, *, include_history=False):
        data = {key: value for key, value in record.items() if key not in ('body', 'history', 'settled_prompt_sha256')}
        history = record.get('history')
        if history is not None:
            status_obj = history.get('status', {}) if isinstance(history, dict) else {}
            outputs_obj = history.get('outputs', {}) if isinstance(history, dict) else {}
            data['history_summary'] = dict(
                status_str=status_obj.get('status_str'),
                completed=status_obj.get('completed'),
                output_nodes=sorted(outputs_obj.keys()) if isinstance(outputs_obj, dict) else [],
            )
            if include_history:
                data['history'] = history
        return dict(
            job={key: record[key] for key in ('kind', 'id', 'target', 'request_key')},
            state=record['state'],
            execution_completed=record.get('execution_completed', False),
            result_available=bool(record.get('result')),
            data=data,
        )

    def _owned(self, row, record):
        if not (isinstance(row, list) and len(row) >= 4 and row[1] == record['id']
                and isinstance(row[3], dict) and row[3].get('h3c_agent') == record['provenance']):
            return False
        expected = record.get('settled_prompt_sha256')
        if not isinstance(expected, str):
            expected = digest(settled(record['body']['prompt']))
        return digest(settled(row[2])) == expected

    def _update_record(self, key, record, **updates):
        changed = False
        for field, value in updates.items():
            if field not in record or record[field] != value:
                record[field] = value
                changed = True
        if changed:
            self.store.write(key, record)
        return changed

    def _queue_state(self, queue, record):
        for name, state in (('queue_running', 'running'), ('queue_pending', 'queued')):
            if any(self._owned(row, record) for row in queue.get(name, [])):
                return state
        return None

    def _history_updates(self, entry, record):
        if not (entry and self._owned(entry.get('prompt'), record)):
            return None
        status = entry.get('status', {})
        if status.get('completed') and status.get('status_str') == 'success':
            return dict(state='succeeded', execution_completed=True, history=entry)
        if status.get('status_str') == 'error':
            return dict(state='failed', history=entry)
        return dict(state='needs_reconciliation')

    def status(self, handle, *, include_history=False):
        if handle.kind == 'batch':
            reply = self.client.json('/h3c/timeline/batches/' + quote(handle.id, safe=''))
            batch = reply.get('batch') if isinstance(reply.get('batch'), dict) else reply
            state = batch['state']
            return dict(
                job=handle.model_dump(exclude_none=True),
                state=state,
                execution_completed=state == 'succeeded',
                result_available=state in ('succeeded', 'failed', 'cancelled'),
                data=batch,
            )
        if not handle.request_key:
            raise StudioError('Native status requires its retained request key.', code='receipt_required')
        expected_target = handle.target.wire() if handle.target else None
        with self.store.locked(handle.request_key) as record:
            if record is None or record['id'] != handle.id or record['kind'] != handle.kind or record['target'] != expected_target:
                raise StudioError('Job handle does not match its local receipt.', code='receipt_conflict')
            if record['kind'] == 'story':
                return self._story_status(record)
            if record['kind'] in ('still', 'reference'):
                if record.get('result') is None or record['state'] not in ('complete', 'failed', 'cancelled'):
                    path = '/h3c/reference-assets/result' if record['kind'] == 'reference' else '/h3c/stills/result'
                    result = self._post(path, record['result_receipt'])
                    self._update_record(handle.request_key, record, state=result['state'], result=result)
                return self._result(record, include_history=include_history)
            if record['state'] in ('succeeded', 'failed'):
                return self._result(record, include_history=include_history)
            if record['state'] in _ACTIVE_NATIVE_PROMPT_STATES:
                queue = self.client.json('/queue')
                queue_state = self._queue_state(queue, record)
                if queue_state is not None:
                    self._update_record(handle.request_key, record, state=queue_state)
                    return self._result(record, include_history=include_history)
                history = self.client.json('/history/' + quote(handle.id, safe=''))
                updates = self._history_updates(history.get(handle.id), record)
                if updates is not None:
                    self._update_record(handle.request_key, record, **updates)
                else:
                    self._update_record(handle.request_key, record, state='needs_reconciliation')
                return self._result(record, include_history=include_history)
            history = self.client.json('/history/' + quote(handle.id, safe=''))
            updates = self._history_updates(history.get(handle.id), record)
            if updates is not None:
                self._update_record(handle.request_key, record, **updates)
            else:
                queue = self.client.json('/queue')
                queue_state = self._queue_state(queue, record)
                self._update_record(handle.request_key, record, state=queue_state or 'needs_reconciliation')
            return self._result(record, include_history=include_history)

    def cancel(self, handle):
        if handle.kind == 'batch':
            return self._post('/h3c/timeline/batches/' + quote(handle.id, safe='') + '/cancel', {})
        if handle.kind == 'story':
            record = self.store.load(handle.request_key)
            if record and record['id'] == handle.id and record.get('remote_id'):
                return self._post('/h3c/story/cancel', {'job': record['remote_id']})
        raise StudioError('This host has no safely scoped native cancellation API; use Studio to stop the identified prompt.',
                          code='scoped_cancellation_unavailable')

    def resume(self, handle, *, skip_failed: bool = False):
        if handle.kind == 'batch':
            payload = {'skip_failed': True} if skip_failed else {}
            return self._post('/h3c/timeline/batches/' + quote(handle.id, safe='') + '/resume', payload)
        if skip_failed:
            raise StudioError(
                'skip_failed=True is only supported for batch job handles (kind="batch").',
                code='invalid_arguments',
            )
        return self.status(handle)

    def start_still(self, target, revision, args, key, reference=False):
        request_hash = digest(dict(kind='reference' if reference else 'still', target=target.wire(), revision=revision, args=args))
        with self.store.claim(key, request_hash) as record:
            if record is not None:
                return self._result(record)
            context, body = self.ctx.domain(target, revision, args, execution=True)
            body['request_id'] = str(uuid.uuid4())
            prepared = self._post('/h3c/reference-assets/prepare' if reference else '/h3c/stills/prepare',
                                  body, timeout=self.client.long_timeout)
            receipt = dict(request_id=body['request_id'], prompt_id=prepared['prompt_id'], provenance=prepared['provenance'])
            metadata = {**receipt, 'collector': 'h3c_still_output'}
            return self._submit_locked(
                key, request_hash, target, 'reference' if reference else 'still', prepared['prompt'],
                context['workflow']['ui'], prepared['outputs'], metadata={'h3c_still': metadata},
                identity=prepared['prompt_id'], result_receipt=receipt,
            )

    def start_still_batch(
        self,
        target,
        revision,
        recipe,
        request_key,
        *,
        scope='missing',
        targets=None,
        box_ids=None,
        kinds=None,
        size=None,
        continuity=None,
        dry_run=False,
    ):
        if scope not in _STILL_SCOPES:
            raise StudioError('scope must be missing, unaccepted, all, or selected.', code='invalid_arguments')
        if continuity is not None and continuity not in ('auto', 'off'):
            raise StudioError('continuity must be auto or off.', code='invalid_arguments')
        if not isinstance(recipe, dict) or not recipe:
            raise StudioError('Provide a still recipe object.', code='invalid_arguments')
        if not isinstance(request_key, str) or not request_key.strip() or len(request_key) > 200:
            raise StudioError('Use a nonempty request_key of at most 200 characters.', code='invalid_request_key')
        if kinds is None:
            kind_set = set(_STILL_KINDS)
        else:
            if not isinstance(kinds, (list, tuple)) or not kinds or any(k not in _STILL_KINDS for k in kinds):
                raise StudioError('kinds must be a nonempty list of first, last, or shot.', code='invalid_arguments')
            kind_set = set(kinds)
        if scope == 'selected':
            if not isinstance(targets, list) or not targets:
                raise StudioError('scope="selected" requires a nonempty targets list.', code='invalid_arguments')
        elif targets is not None:
            raise StudioError('targets may only be supplied when scope="selected".', code='invalid_arguments')

        context, base_body = self.ctx.domain(target, revision, {}, execution=not dry_run)
        timeline = context.get('timeline') if isinstance(context.get('timeline'), dict) else {}
        boxes = timeline.get('boxes') or []
        by_id = {box['id']: idx for idx, box in enumerate(boxes) if isinstance(box, dict) and isinstance(box.get('id'), str)}
        context_frames = int((context.get('settings') or {}).get('context_frames') or 39)
        native_status = context.get('native_status') if isinstance(context.get('native_status'), dict) else {}
        disabled_refs = _disabled_refs_set(timeline)

        box_filter = None
        if box_ids is not None:
            if not isinstance(box_ids, list) or not box_ids or any(not isinstance(b, str) or b not in by_id for b in box_ids):
                raise StudioError('box_ids must list existing box ids.', code='invalid_selection')
            box_filter = set(box_ids)

        selected_specs = None
        if scope == 'selected':
            selected_specs = {}
            for raw in targets:
                if not isinstance(raw, dict) or not isinstance(raw.get('box'), str) or raw['box'] not in by_id:
                    raise StudioError('Each selected target must identify an existing box.', code='invalid_selection')
                idx = by_id[raw['box']]
                norm_target = _canonical_still_target(raw.get('frame_target'))
                tkey = _still_target_key(norm_target)
                valid_keys = {_still_target_key(t) for t, _ in _box_frame_targets(timeline, idx, context_frames)}
                if tkey not in valid_keys:
                    raise StudioError(f"Target {tkey!r} does not exist on box {raw['box']!r}.", code='invalid_selection')
                item_cont = raw.get('continuity')
                if item_cont is not None and item_cont not in ('auto', 'off'):
                    raise StudioError('Target continuity override must be auto or off.', code='invalid_arguments')
                item_seed = parse_uint64_seed(raw['seed']) if raw.get('seed') is not None else None
                pair = (raw['box'], tkey)
                if pair not in selected_specs:
                    selected_specs[pair] = {'seed': item_seed, 'continuity': item_cont}

        planned = []
        skipped = []
        first_idx = _first_clip_index(timeline)
        for idx, box in enumerate(boxes):
            box_id = box['id']
            if box_filter is not None and box_id not in box_filter:
                continue
            imported = box.get('imported') is True
            follower = _continuing_follower(timeline, idx)
            last_disabled = follower is not None
            loop_closing = _is_loop_closing(timeline, idx)
            continuing = not _is_fresh(timeline, idx)
            prev_idx = _previous_index(timeline, idx, adjacent=True) if continuing else None
            prev_rendered = prev_idx is not None and _has_rendered_status(native_status, boxes[prev_idx]['id'])
            box_targets = _box_frame_targets(timeline, idx, context_frames)
            for frame_target, frame in box_targets:
                tkey = _still_target_key(frame_target)
                if scope == 'selected':
                    spec = selected_specs.get((box_id, tkey))
                    if spec is None:
                        continue
                else:
                    spec = None
                    if frame_target['kind'] not in kind_set:
                        continue

                def skip(reason, **extra):
                    entry = {'box': box_id, 'clip': idx + 1, 'target': copy.deepcopy(frame_target), 'reason': reason}
                    entry.update(extra)
                    skipped.append(entry)

                if frame_target['kind'] == 'last' and last_disabled:
                    skip('disabled_continuous_last', successor_box=boxes[follower]['id'], successor_clip=follower + 1)
                    continue
                if frame_target['kind'] == 'last' and loop_closing:
                    src_idx = first_idx if first_idx is not None else 0
                    skip('disabled_loop_last', loop_source_box=boxes[src_idx]['id'], loop_source_clip=src_idx + 1)
                    continue
                if imported:
                    skip('imported_clip')
                    continue
                if _has_in_flight_still(timeline, box_id, tkey):
                    skip('in_flight')
                    continue
                prompt_text, prompt_source = _resolve_saved_still_prompt(timeline, box, frame_target)
                if not prompt_text.strip():
                    skip('empty_prompt')
                    continue

                saved_preview = next((p for p in (box.get('previews') or ()) if _preview_target_key(p) == tkey), None)
                has_free_guide = frame_target['kind'] in ('first', 'last') and any(
                    isinstance(p, dict) and not p.get('target') and p.get('guide') and p.get('frame') == frame
                    for p in (box.get('previews') or ())
                )
                has_guide = bool((saved_preview and saved_preview.get('guide')) or has_free_guide)
                endpoint_slot = ''
                if frame_target['kind'] == 'first' and not continuing:
                    endpoint_slot = str(box.get('first') or '')
                elif frame_target['kind'] == 'last' and not last_disabled:
                    endpoint_slot = str(box.get('last') or '')
                has_endpoint_ref = bool(endpoint_slot and endpoint_slot not in disabled_refs)
                has_candidates = bool(saved_preview and ((saved_preview.get('images') or []) or saved_preview.get('image')))

                if scope in ('missing', 'unaccepted'):
                    if has_guide:
                        skip('has_guide')
                        continue
                    if has_endpoint_ref:
                        skip('has_endpoint_ref', slot=endpoint_slot)
                        continue
                    if scope == 'missing' and has_candidates:
                        skip('has_candidates')
                        continue
                    if frame_target['kind'] == 'first' and continuing and prev_rendered:
                        skip('predecessor_rendered', predecessor_box=boxes[prev_idx]['id'], predecessor_clip=prev_idx + 1)
                        continue

                item_seed = spec['seed'] if (spec and spec['seed'] is not None) else (
                    parse_uint64_seed(saved_preview['still_seed'])
                    if (saved_preview and saved_preview.get('still_seed') is not None)
                    else None
                )
                saved_cont = saved_preview.get('still_continuity') if isinstance(saved_preview, dict) else None
                eff_cont = (
                    spec['continuity'] if (spec and spec['continuity'] is not None)
                    else continuity if continuity is not None
                    else ('off' if saved_cont == 'off' else None)
                )

                child_key = f'{request_key}#{box_id}:{tkey}'
                if len(child_key) > 256:
                    raise StudioError('Derived still batch request key exceeds 256 characters; shorten request_key.',
                                      code='invalid_request_key')
                still_args = {
                    'box': box_id,
                    'target': copy.deepcopy(frame_target),
                    'recipe': copy.deepcopy(recipe),
                }
                if prompt_source in ('manual', 'prepared'):
                    still_args['prompt'] = prompt_text
                if item_seed is not None:
                    still_args['seed'] = item_seed
                if size is not None:
                    still_args['size'] = copy.deepcopy(size)
                if eff_cont is not None:
                    still_args['continuity'] = eff_cont

                planned.append({
                    'box': box_id,
                    'clip': idx + 1,
                    'target': copy.deepcopy(frame_target),
                    'target_key': tkey,
                    'frame': frame,
                    'request_key': child_key,
                    'prompt_source': prompt_source,
                    'seed': item_seed,
                    'continuity': eff_cont or 'auto',
                    'args': still_args,
                })

        if dry_run:
            return {
                'dry_run': True,
                'target': target.wire(),
                'revision': revision,
                'scope': scope,
                'total': len(planned),
                'submitted_count': 0,
                'planned': [
                    {k: v for k, v in item.items() if k not in ('args', 'target_key')}
                    for item in planned
                ],
                'skipped': skipped,
                'jobs': [],
            }

        # Phase 1: Verify idempotency hashes & prepare all unsubmitted items before queueing any /prompt job.
        prepared_entries = []
        to_prepare = []
        for item in planned:
            req_hash = digest(dict(kind='still', target=target.wire(), revision=revision, args=item['args']))
            existing = self.store.load(item['request_key'])
            if existing is not None:
                if existing.get('request_sha256') != req_hash:
                    raise StudioError('Request key already belongs to different content.', code='idempotency_conflict')
                prepared_entries.append([item, req_hash, None, None])
                continue
            request_id = str(uuid.uuid4())
            entry_idx = len(prepared_entries)
            prepared_entries.append([item, req_hash, request_id, None])
            to_prepare.append((entry_idx, item, request_id))

        if to_prepare:
            any_continuity = any(item['continuity'] != 'off' for _, item, _ in to_prepare)
            host_vl = context.get('has_continuity_vision')
            if isinstance(host_vl, bool):
                vl_active = host_vl and any_continuity
            else:
                vl_active = any_continuity and (
                    _workflow_has_continuity_vision(context['workflow']['api'])
                    or _timeline_has_continuity_sources(timeline, native_status)
                )
            chunk_size = _STILL_PREPARE_BATCH_VL_SIZE if vl_active else _STILL_PREPARE_BATCH_SIZE
            fallback_to_single = False
            for start in range(0, len(to_prepare), chunk_size):
                chunk = to_prepare[start:start + chunk_size]
                if fallback_to_single:
                    for entry_idx, item, request_id in chunk:
                        body = {**base_body, **item['args'], 'request_id': request_id}
                        prepared_entries[entry_idx][3] = _validate_prepared_still(
                            self._post('/h3c/stills/prepare', body, timeout=self.client.long_timeout)
                        )
                    continue
                batch_items = []
                for _, item, request_id in chunk:
                    item_payload = {
                        k: v for k, v in item['args'].items()
                        if k != 'recipe' and not (k == 'size' and size is not None and v == size)
                    }
                    item_payload['request_id'] = request_id
                    batch_items.append(item_payload)
                batch_body = {**base_body, 'recipe': recipe, 'items': batch_items}
                if size is not None:
                    batch_body['size'] = size
                try:
                    reply = self._post('/h3c/stills/prepare-batch', batch_body, timeout=self.client.long_timeout)
                except StudioError as error:
                    if error.status not in (404, 405):
                        raise
                    fallback_to_single = True
                    for entry_idx, item, request_id in chunk:
                        body = {**base_body, **item['args'], 'request_id': request_id}
                        prepared_entries[entry_idx][3] = _validate_prepared_still(
                            self._post('/h3c/stills/prepare', body, timeout=self.client.long_timeout)
                        )
                else:
                    prepared_list = reply.get('items') if isinstance(reply, dict) else None
                    if not isinstance(prepared_list, list) or len(prepared_list) != len(chunk):
                        raise StudioError('Batch still prepare returned an unexpected item count.', code='invalid_response')
                    for (entry_idx, _, _), prepared in zip(chunk, prepared_list):
                        prepared_entries[entry_idx][3] = _validate_prepared_still(prepared)

        # Phase 2: Claim per-key receipts and submit prepared graphs chronologically with durable per-item writes.
        jobs = []
        ui_workflow = context['workflow']['ui']
        for item, req_hash, request_id, prepared in prepared_entries:
            with self.store.claim(item['request_key'], req_hash) as record:
                if record is not None:
                    jobs.append(self._result(record))
                    continue
                if prepared is None:
                    request_id = str(uuid.uuid4())
                    body = {**base_body, **item['args'], 'request_id': request_id}
                    prepared = _validate_prepared_still(
                        self._post('/h3c/stills/prepare', body, timeout=self.client.long_timeout)
                    )
                receipt = dict(request_id=request_id, prompt_id=prepared['prompt_id'], provenance=prepared['provenance'])
                metadata = {**receipt, 'collector': 'h3c_still_output'}
                jobs.append(self._submit_locked(
                    item['request_key'], req_hash, target, 'still', prepared['prompt'],
                    ui_workflow, prepared['outputs'], metadata={'h3c_still': metadata},
                    identity=prepared['prompt_id'], result_receipt=receipt,
                ))

        return {
            'dry_run': False,
            'target': target.wire(),
            'revision': revision,
            'scope': scope,
            'total': len(planned),
            'submitted_count': len(jobs),
            'skipped': skipped,
            'jobs': jobs,
        }

    def start_story(self, target, revision, action, args, key):
        if target.kind != 'native':
            raise StudioError('Story execution requires a native project target.', code='unsupported_target_operation')
        if action not in STORY_ROUTES:
            raise StudioError('Unsupported or retired Story action.', code='unsupported_action')
        if _STORY_RESERVED & args.keys():
            raise StudioError('Project identity and saved context cannot be overridden.', code='invalid_arguments')
        if revision is None:
            raise StudioError('Read the current project revision first.', code='revision_conflict')
        request_hash = digest(dict(kind='story', target=target.wire(), revision=revision, action=action, args=args))
        with self.store.claim(key, request_hash) as record:
            if record is not None:
                return self._result(record)
            if action in ('check', 'still_prompts'):
                context = self.ctx.context(target, revision, 'domain')
            else:
                try:
                    context = self.ctx.context(target, revision, 'domain')
                except StudioError as error:
                    if error.code != 'execution_snapshot_required':
                        raise
                    context = self.ctx.context(target, revision, 'saved')
            identity = str(uuid.uuid4())
            if action in ('check', 'still_prompts'):
                body = dict(
                    prompt=context['prompt'],
                    timeline_id=target.timeline_node,
                    sequence=context['name'],
                    project_id=target.project_id,
                    client='h3c-mcp',
                    request_id=identity,
                    **args,
                )
            else:
                body = dict(
                    project_id=target.project_id,
                    timeline_id=target.timeline_node,
                    sequence=context['name'],
                    timeline=context['timeline'],
                    client='h3c-mcp',
                    request_id=identity,
                    **args,
                )
                if context.get('prompt'):
                    body['snapshot'] = context['prompt']
                if action in ('outline', 'write') and 'context_frames' not in body and isinstance(context.get('settings'), dict):
                    if context['settings'].get('context_frames') is not None:
                        body['context_frames'] = context['settings']['context_frames']
            record = dict(request_sha256=request_hash, state='submitting', kind='story', id=identity,
                          target=target.wire(), request_key=key, body=body)
            self.store.write(key, record)
            try:
                reply = self._post(STORY_ROUTES[action], body)
                remote_id = reply.get('job') or reply.get('job_id')
                if not remote_id:
                    raise StudioError('Story host acknowledgement did not include a job id.')
                record.update(state='accepted', remote_id=remote_id)
            except StudioError as error:
                record.update(state='needs_reconciliation', delivery_error=error.result())
            self.store.write(key, record)
            return self._result(record)

    def _story_status(self, record):
        updates = {}
        if not record.get('remote_id'):
            result = self.client.json('/h3c/story/job?' + urlencode({'request_id': record['id']}))
            if result.get('request_id') == record['id'] and result.get('id'):
                updates['remote_id'] = result['id']
                updates['state'] = result['state']
                if result['state'] not in ('running', 'unknown'):
                    updates['result'] = result
        elif record.get('result') is None:
            result = self.client.json('/h3c/story/job?' + urlencode({'id': record['remote_id']}))
            updates['state'] = result['state']
            if result['state'] not in ('running', 'unknown'):
                updates['result'] = result
        if updates:
            self._update_record(record['request_key'], record, **updates)
        return self._result(record)
