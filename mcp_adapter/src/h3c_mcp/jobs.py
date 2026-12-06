"""One explicit native unit per submission; uncertain delivery is never retried."""
import copy
import hashlib
import json
import uuid
from urllib.parse import quote, urlencode

from .context import NativeContextHelper
from .receipts import ReceiptStore
from .transport import StudioError, encoded

STORY_ROUTES = {
    'outline': '/h3c/story/outline',
    'expand': '/h3c/story/expand',
    'ripple': '/h3c/story/ripple',
    'check': '/h3c/story/check',
    'still_prompts': '/h3c/still-prompts/prepare',
}
_STORY_RESERVED = {
    'name', 'sequence', 'snapshot', 'story', 'timeline', 'workflow',
    'project_id', 'client', 'timeline_node', 'timeline_id', 'prompt', 'prompt_id', 'request_id',
}
_TRANSIENT_RENDER_KEYS = (
    'render_box', 'render_bridge', 'render_layer', 'render_patch', 'render_flatten',
    'rebuild_continuity', 'defer_full_video',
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


class NativeJobs:
    def __init__(self, client, state_dir, context_helper=None):
        self.client = client
        self.store = ReceiptStore(state_dir, client.base_url)
        self.ctx = context_helper or NativeContextHelper(client)

    def _post(self, path, body, *, timeout=None):
        return self.client.json(path, method='POST', body=body, timeout=timeout)

    def _prepare(self, target, revision, selection):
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

        unit = None
        if kind in ('all', 'boxes'):
            for index, box in enumerate(boxes):
                if (kind == 'boxes' and box['id'] in ids) or (kind == 'all' and by_id.get(box['id'], {}).get('status') not in ('done', 'outdated')):
                    unit = dict(kind='box', id=box['id'], index=index + 1)
                    break
        if unit is None and kind in ('all', 'bridges'):
            for row in status.get('bridges', []):
                identity = row.get('box', row.get('before'))
                if row.get('mode', 'insert') == 'replace':
                    continue
                if (kind == 'bridges' and identity in ids) or (kind == 'all' and row.get('status') != 'done'):
                    unit = dict(kind='bridge', id=identity)
                    break
        if unit is None and kind == 'layers':
            unit = dict(kind='layer', id=ids[0])
        elif unit is None and kind == 'patches':
            unit = dict(kind='patch', id=ids[0])
        elif unit is None and kind == 'flatten':
            unit = dict(kind='flatten', id=ids[0])

        preflight = None
        if unit and unit['kind'] == 'box':
            preflight = self._post('/h3c/timeline/regeneration', dict(
                name=context['name'], timeline=encoded(line).decode(),
                settings=context['settings'], box=unit['id'], workflow=api, timeline_node=node,
            ))
        blocked = bool(preflight and preflight.get('needs_rebuild') and selection.get('rebuild_continuity') != preflight.get('receipt'))
        plan = dict(
            target=target.wire(), revision=revision, selection=selection, unit=unit,
            preparation_sha256=digest(prepared), authored_sha256=digest(context['timeline']),
            workflow_sha256=digest(api), preflight=preflight, blocked=blocked,
        )
        for transient in _TRANSIENT_RENDER_KEYS:
            line.pop(transient, None)
        if unit:
            if unit['kind'] == 'box':
                line['render_box'] = unit['index']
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
        return plan, closure(api, context['outputs']), context['workflow']['ui'], context['outputs']

    def prepare(self, target, revision, selection):
        plan, _, _, _ = self._prepare(target, revision, selection)
        return dict(target=target.wire(), revision=revision, plan_sha256=digest(plan), plan=plan)

    def submit_video(self, target, revision, selection, plan_sha256, request_key, *, takes_count=1):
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
        record = dict(request_sha256=request_hash, state='submitting', kind=kind, id=identity, target=target.wire(),
                      request_key=key, body=body, provenance=provenance)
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
        data = {key: value for key, value in record.items() if key not in ('body', 'history')}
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
        return (isinstance(row, list) and len(row) >= 4 and row[1] == record['id']
                and digest(settled(row[2])) == digest(settled(record['body']['prompt']))
                and isinstance(row[3], dict) and row[3].get('h3c_agent') == record['provenance'])

    def status(self, handle, *, include_history=False):
        if not handle.request_key:
            raise StudioError('Native status requires its retained request key.', code='receipt_required')
        old = self.store.load(handle.request_key)
        if old is None or old['id'] != handle.id or old['kind'] != handle.kind or old['target'] != (handle.target.wire() if handle.target else None):
            raise StudioError('Job handle does not match its local receipt.', code='receipt_conflict')
        with self.store.claim(handle.request_key, old['request_sha256']) as record:
            if record['kind'] == 'story':
                return self._story_status(record)
            if record['kind'] in ('still', 'reference'):
                if record.get('result') is None or record['state'] not in ('complete', 'failed', 'cancelled'):
                    path = '/h3c/reference-assets/result' if record['kind'] == 'reference' else '/h3c/stills/result'
                    result = self._post(path, record['result_receipt'])
                    record.update(state=result['state'], result=result)
                    self.store.write(handle.request_key, record)
                return self._result(record, include_history=include_history)
            if record['state'] in ('succeeded', 'failed'):
                return self._result(record, include_history=include_history)
            history = self.client.json('/history/' + quote(handle.id, safe=''))
            entry = history.get(handle.id)
            if entry and self._owned(entry.get('prompt'), record):
                status = entry.get('status', {})
                if status.get('completed') and status.get('status_str') == 'success':
                    record.update(state='succeeded', execution_completed=True, history=entry)
                elif status.get('status_str') == 'error':
                    record.update(state='failed', history=entry)
                else:
                    record['state'] = 'needs_reconciliation'
            else:
                queue = self.client.json('/queue')
                record['state'] = 'needs_reconciliation'
                for name, state in (('queue_pending', 'queued'), ('queue_running', 'running')):
                    if any(self._owned(row, record) for row in queue.get(name, [])):
                        record['state'] = state
            self.store.write(handle.request_key, record)
            return self._result(record, include_history=include_history)

    def cancel(self, handle):
        if handle.kind == 'story':
            record = self.store.load(handle.request_key)
            if record and record['id'] == handle.id and record.get('remote_id'):
                return self._post('/h3c/story/cancel', {'job': record['remote_id']})
        raise StudioError('This host has no safely scoped native cancellation API; use Studio to stop the identified prompt.',
                          code='scoped_cancellation_unavailable')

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
                if action == 'outline' and 'context_frames' not in body and isinstance(context.get('settings'), dict):
                    if context['settings'].get('context_frames') is not None:
                        body['context_frames'] = context['settings']['context_frames']
            record = dict(request_sha256=request_hash, state='submitting', kind='story', id=identity,
                          target=target.wire(), request_key=key, body=body)
            self.store.write(key, record)
            try:
                reply = self._post(STORY_ROUTES[action], body)
                record.update(state='accepted', remote_id=reply['job'])
            except StudioError as error:
                record.update(state='needs_reconciliation', delivery_error=error.result())
            self.store.write(key, record)
            return self._result(record)

    def _story_status(self, record):
        if not record.get('remote_id'):
            result = self.client.json('/h3c/story/job?' + urlencode({'request_id': record['id']}))
            if result.get('request_id') == record['id'] and result.get('id'):
                record['remote_id'] = result['id']
                record['state'] = result['state']
                if result['state'] not in ('running', 'unknown'):
                    record['result'] = result
        elif record.get('result') is None:
            result = self.client.json('/h3c/story/job?' + urlencode({'id': record['remote_id']}))
            record['state'] = result['state']
            if result['state'] not in ('running', 'unknown'):
                record['result'] = result
        self.store.write(record['request_key'], record)
        return self._result(record)
