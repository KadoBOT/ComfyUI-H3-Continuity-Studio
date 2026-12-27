"""Saved native project access backed by project_store (current.json + workflow_snapshot.json)."""
import copy
import hashlib
import json
import logging
import os
import posixpath

from .. import nodes, project_store, prompt_spec, store, studio_db, takes, timeline
from ..timeline_api.contracts import APIError

SETTINGS = ('width', 'height', 'context_frames', 'carry_audio', 'ref_image_size', 'audio_context_frames', 'pin_target_audio')
PRIMITIVES = {'PrimitiveString', 'PrimitiveStringMultiline', 'PrimitiveInt', 'PrimitiveFloat', 'PrimitiveBoolean'}
_DOCUMENT_KNOWN = {'title', 'sequence', 'timeline', 'settings', 'story_settings', 'extra_widgets'}


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def _target(target):
    if (not isinstance(target, dict) or target.get('kind') != 'native'
            or not isinstance(target.get('project_id'), str) or not target['project_id']
            or not isinstance(target.get('timeline_node'), str) or not target['timeline_node']):
        raise APIError('invalid_target', 'Choose an explicit saved native project_id and Timeline node.')
    if 'story_node' in target:
        raise APIError('invalid_target', 'story_node is retired; native targets use {kind, project_id, timeline_node}.')
    try:
        project_store._validate_id(target['project_id'], 'project_id')
    except ValueError as error:
        raise APIError('invalid_target', str(error)) from error
    return {'kind': 'native', 'project_id': target['project_id'], 'timeline_node': target['timeline_node']}


def _node_widgets(ui):
    for node in ui.get('nodes', []):
        if node.get('type') not in ('H3C_Timeline', 'H3C_Story'):
            continue
        ports = [port for port in node.get('inputs', []) if port.get('widget')]
        values = node.get('widgets_values', [])
        for index, port in enumerate(ports):
            if index < len(values):
                yield node, index, port['widget']['name']


def _widgets(ui):
    return {f"{node['id']}/{node['type']}/{name}": (node, index, name)
            for node, index, name in _node_widgets(ui)}


def _overlay(ui, fields):
    value = copy.deepcopy(ui)
    for node, index, name in _node_widgets(value):
        key = f"{node['id']}/{node['type']}/{name}"
        if key in fields:
            node['widgets_values'][index] = fields[key]
            if 'widgets_values_named' in node:
                node['widgets_values_named'][name] = fields[key]
    return value


def _fields(ui):
    result = {}
    for node, index, name in _node_widgets(ui):
        value = node['widgets_values'][index]
        if name in ('state', 'timeline'):
            value = json.loads(value or '{}')
        result[(str(node['id']), name)] = value
    return result


def _wiring(ui):
    value = copy.deepcopy(ui)
    value.pop('id', None)
    value.get('extra', {}).pop('h3c_story_id', None)
    graphs = [value]
    while graphs:
        graph = graphs.pop()
        graphs.extend(graph.get('definitions', {}).get('subgraphs', []))
        graph.get('extra', {}).pop('ds', None)
        if not graph.get('extra'):
            graph.pop('extra', None)
        for node in graph.get('nodes', []):
            for key in ('pos', 'size', 'showAdvanced'):
                node.pop(key, None)
            if graph is value and node.get('type') in ('H3C_Timeline', 'H3C_Story'):
                node.pop('widgets_values', None)
                node.pop('widgets_values_named', None)
            node.get('properties', {}).pop('h3c_library_revision', None)
            if not node.get('properties'):
                node.pop('properties', None)
        for port in graph.get('inputs', []) + graph.get('outputs', []):
            port.pop('pos', None)
        for group in graph.get('groups', []):
            group.pop('bounding', None)
        for key in ('inputNode', 'outputNode'):
            graph.get(key, {}).pop('bounding', None)
    return value


def _effective_controls(ui):
    """Read supported connected UI scalars without executing or compiling a graph."""
    ui = copy.deepcopy(ui)
    for node, index, name in _node_widgets(ui):
        ports = [port for port in node.get('inputs', []) if port.get('widget')]
        pointer = ports[index].get('link')
        if pointer is None:
            continue
        links = [row for row in ui['links'] if isinstance(row, list) and len(row) == 6 and row[0] == pointer]
        if len(links) != 1 or links[0][2] != 0:
            continue
        sources = [source for source in ui['nodes'] if str(source['id']) == str(links[0][1]) and source.get('type') in PRIMITIVES]
        if len(sources) != 1 or not sources[0].get('widgets_values'):
            continue
        source = sources[0]
        controls = [port for port in source.get('inputs', []) if port.get('widget')]
        selected = next((i for i, port in enumerate(controls) if port['widget']['name'] == 'value'), 0)
        node['widgets_values'][index] = source['widgets_values'][selected]
        if 'widgets_values_named' in node:
            node['widgets_values_named'][name] = node['widgets_values'][index]
    return ui


def _guard_sequence(name):
    if isinstance(name, str) and name.startswith('api_'):
        raise APIError('managed_target', 'Managed sequence names cannot use native project operations.', status=409)
    return store.validate_name(name) if name else None


def _guard(target, ui):
    if not isinstance(ui, dict) or not isinstance(ui.get('nodes'), list) or not isinstance(ui.get('links'), list):
        raise APIError('invalid_workflow', 'Workflow must be a valid ComfyUI graph object.')
    matches = [n for n in ui['nodes'] if str(n.get('id')) == target['timeline_node'] and n.get('type') == 'H3C_Timeline']
    if len(matches) != 1:
        raise APIError('invalid_target', 'Timeline node is missing or ambiguous in this saved workflow.')
    if matches[0].get('properties', {}).get('h3c_project', {}).get('mode') == 'attached':
        raise APIError('managed_target', 'Use the managed project API for this attached workflow.', status=409)
    fields = _fields(ui)
    name = fields.get((target['timeline_node'], 'name'), '')
    return _guard_sequence(name)


def _apply_current_to_ui(target, ui, current):
    if ui is None or current is None:
        return copy.deepcopy(ui) if ui is not None else None
    tid = target['timeline_node']
    changes = {}
    widgets = _widgets(ui)
    tl_key = f'{tid}/H3C_Timeline/timeline'
    if tl_key in widgets and isinstance(current.get('timeline'), dict):
        changes[tl_key] = _json(current['timeline'])
    name_key = f'{tid}/H3C_Timeline/name'
    if name_key in widgets and current.get('sequence'):
        changes[name_key] = current['sequence']
    pid_key = f'{tid}/H3C_Timeline/project_id'
    if pid_key in widgets:
        changes[pid_key] = target['project_id']
    return _overlay(ui, changes) if changes else copy.deepcopy(ui)


def _current(target):
    target = _target(target)
    pid = target['project_id']
    current = project_store.load_current(pid)
    snapshot = project_store.load_workflow_snapshot(pid)
    if current is None and snapshot is None:
        raise APIError('project_not_found', 'Native project is not saved or registered.', status=404)
    ui = None
    if isinstance(snapshot, dict) and isinstance(snapshot.get('workflow_ui'), dict):
        ui = _apply_current_to_ui(target, snapshot['workflow_ui'], current)
        ui = _effective_controls(ui)
        _guard(target, ui)
    elif current is not None:
        _guard_sequence(current.get('sequence') or '')
    revision = {
        'project': current.get('revision', 0) if isinstance(current, dict) else 0,
        'snapshot': snapshot.get('revision', 0) if isinstance(snapshot, dict) else 0,
    }
    return target, current, snapshot, ui, revision


def _check_revision(expected, actual):
    if (not isinstance(expected, dict) or expected != actual
            or any(type(number) is not int for number in expected.values())):
        raise APIError('revision_conflict', 'Saved native project revision changed; reread before retrying.',
                       status=409, details={'current_revision': actual})


def _binding(api, identity, name):
    seen = set()
    while True:
        if (identity, name) in seen:
            raise ValueError('Cyclic primitive binding')
        seen.add((identity, name))
        node = api.get(identity, {})
        if name not in node.get('inputs', {}):
            raise ValueError('Captured input is missing')
        value = node['inputs'][name]
        if not (isinstance(value, list) and len(value) == 2):
            return identity, name
        identity = str(value[0])
        if value[1] != 0 or api.get(identity, {}).get('class_type') not in PRIMITIVES:
            raise ValueError('Computed input needs a fresh execution snapshot')
        name = 'value'


def _execution(snapshot, ui):
    if not isinstance(snapshot, dict) or not snapshot.get('workflow_api') or not isinstance(snapshot.get('workflow_ui'), dict):
        return None, 'This saved project needs an execution snapshot; render/save in Studio or register an API export.'
    if snapshot.get('execution_error'):
        return None, snapshot['execution_error']
    if ui is None:
        return None, 'This saved project needs an execution snapshot; render/save in Studio or register an API export.'
    if _wiring(ui) != _wiring(snapshot['workflow_ui']):
        return None, 'Workflow wiring changed; capture a fresh execution snapshot.'
    if ui.get('definitions', {}).get('subgraphs'):
        return None, 'Subgraphs require an explicitly supported execution snapshot; use root-level H3 nodes.'
    api = copy.deepcopy(snapshot['workflow_api'])
    before = _widgets(snapshot['workflow_ui'])
    try:
        for key, (node, index, name) in _widgets(ui).items():
            if key not in before:
                raise ValueError('Widget bindings changed')
            old_node, old_index, _ = before[key]
            value = node['widgets_values'][index]
            if value == old_node['widgets_values'][old_index]:
                continue
            identity, port = _binding(api, str(node['id']), name)
            api[identity]['inputs'][port] = value
    except (ValueError, KeyError, TypeError) as error:
        return None, f'Execution snapshot needs recapture: {error}'
    return api, None


def _document(target, current, ui, snapshot):
    tid = target['timeline_node']
    if ui is not None:
        fields = _fields(ui)
        line = copy.deepcopy(current['timeline']) if isinstance(current, dict) and isinstance(current.get('timeline'), dict) else fields.get((tid, 'timeline'), {})
        settings = {name: fields[(tid, name)] for name in SETTINGS if (tid, name) in fields}
        extras = {
            key: node['widgets_values'][index]
            for key, (node, index, name) in _widgets(ui).items()
            if not (str(node['id']) == tid and (name in ('timeline', 'name', 'project_id') or name in SETTINGS))
        }
        sequence = (current.get('sequence') if isinstance(current, dict) and current.get('sequence') else fields.get((tid, 'name'), ''))
    else:
        line = copy.deepcopy(current.get('timeline') or {}) if isinstance(current, dict) else {}
        settings = {}
        extras = {}
        sequence = (current.get('sequence') or '') if isinstance(current, dict) else ''
    title = (
        (current.get('title') if isinstance(current, dict) and current.get('title') else None)
        or (line.get('story') or {}).get('title')
        or sequence
        or 'Untitled project'
    )
    story_settings = copy.deepcopy((current or {}).get('story_settings') or {})
    doc_extra = copy.deepcopy((snapshot or {}).get('document_extra') or {})
    return {
        **doc_extra,
        'title': title,
        'sequence': sequence,
        'timeline': line,
        'settings': settings,
        'story_settings': story_settings,
        'extra_widgets': extras,
    }


def unsupported_features(line):
    requires = line.get('requires') if isinstance(line, dict) else None
    return [item for item in requires if item not in timeline.REQUIRES] if isinstance(requires, list) else []


def read(target):
    with project_store.LOCK:
        target, current, snapshot, ui, revision = _current(target)
        api, reason = _execution(snapshot, ui)
        document = _document(target, current, ui, snapshot)
        checkpoints = [
            {
                'id': cp['id'],
                'name': cp['name'],
                'created': cp['created'],
                'sequence': cp['sequence'],
                'boxes': cp['boxes'],
            }
            for cp in project_store.list_checkpoints(target['project_id'])
        ]
        return dict(
            target=target,
            revision=revision,
            document_json=_json(document),
            checkpoints=checkpoints,
            execution_ready=api is not None,
            execution_error=reason,
            unsupported_features=unsupported_features(document['timeline']),
            capabilities={'saved_edit': True, 'execution': api is not None},
        )


def _capture(target, ui, api):
    ui = _effective_controls(ui)
    name = _guard(target, ui)
    if api is not None:
        if (not isinstance(api, dict) or api.get(target['timeline_node'], {}).get('class_type') != 'H3C_Timeline'
                or any(not isinstance(n, dict) or not isinstance(n.get('inputs'), dict) or not isinstance(n.get('class_type'), str) for n in api.values())):
            raise APIError('invalid_snapshot', 'API snapshot does not match the selected native Timeline.')
        for _, (node, index, field) in _widgets(ui).items():
            if field not in api.get(str(node['id']), {}).get('inputs', {}):
                continue
            from ..timeline_prepare import ui_connections
            try:
                ui_connections(ui, node, api, [field])
            except ValueError as error:
                raise APIError('invalid_snapshot', f'Captured API/UI connection differs: {error}') from error
            try:
                identity, port = _binding(api, str(node['id']), field)
            except ValueError:
                continue  # Computed inputs are recaptured rather than rebound when edited.
            if _json(api[identity]['inputs'][port]) != _json(node['widgets_values'][index]):
                raise APIError('invalid_snapshot', f'Captured API input does not match saved widget {node["id"]}/{field}.')
    return ui, copy.deepcopy(api), name


def register(target, workflow_ui, workflow_api, expected_revision=None):
    target = _target(target)
    pid = target['project_id']
    tid = target['timeline_node']
    with nodes.SEQUENCE_LOCK, project_store.LOCK:
        name = _guard(target, workflow_ui)
        if name and takes.busy(os.path.join(nodes.sequences_root(), name)):
            raise APIError('project_busy', 'Native sequence is busy; finish rendering before replacing its snapshot.', status=409)
        existing_current = project_store.load_current(pid)
        existing_snapshot = project_store.load_workflow_snapshot(pid)
        if existing_current is not None or existing_snapshot is not None:
            current_view = read(target)
            _check_revision(expected_revision, current_view['revision'])
        captured_ui, captured_api, name = _capture(target, workflow_ui, workflow_api)
        fields = _fields(captured_ui)
        tl = fields.get((tid, 'timeline'), {})
        if not isinstance(tl, dict):
            tl = {}
        seq = name or (existing_current.get('sequence') if isinstance(existing_current, dict) else None) or 'timeline'
        title = (
            (tl.get('story') or {}).get('title')
            or (existing_current.get('title') if isinstance(existing_current, dict) else None)
            or seq
        )
        story_settings = (existing_current.get('story_settings') if isinstance(existing_current, dict) else None) or {}
        project_store.save_current(pid, title=title, sequence=seq, timeline=tl, story_settings=story_settings)
        snap_extra = {'timeline_node': tid}
        if isinstance(existing_snapshot, dict) and existing_snapshot.get('document_extra'):
            snap_extra['document_extra'] = existing_snapshot['document_extra']
        project_store.save_workflow_snapshot(pid, captured_ui, captured_api, extra=snap_extra)
        return read(target)


def _sync_controls(snapshot, ui, api):
    """Persist editable Primitive sources as well as their connected H3 widgets."""
    before = (snapshot or {}).get('workflow_api') or {}
    widgets = _widgets(ui)
    changed = {}
    owned = {(str(node['id']), name): node['widgets_values'][index] for node, index, name in widgets.values()}
    for (identity, name), value in owned.items():
        try:
            source, port = _binding(api, identity, name)
        except ValueError:
            continue
        if source == identity or api[source]['inputs'][port] == before.get(source, {}).get('inputs', {}).get(port):
            continue
        changed[(source, port)] = api[source]['inputs'][port]
    for (source, port), value in changed.items():
        for identity, node in api.items():
            for name in node.get('inputs', {}):
                try:
                    binding = _binding(api, identity, name)
                except ValueError:
                    continue
                if binding != (source, port) or identity == source:
                    continue
                if (identity, name) not in owned or owned[(identity, name)] != value:
                    raise APIError('shared_control', 'A shared Primitive would change another consumer; edit all bound controls consistently or recapture separate controls.')
        matches = [node for node in ui['nodes'] if str(node['id']) == source and node.get('type') in PRIMITIVES]
        if len(matches) != 1 or not isinstance(matches[0].get('widgets_values'), list) or not matches[0]['widgets_values']:
            raise APIError('execution_snapshot_required', 'The linked Primitive needs its matching editable UI control.')
        node = matches[0]
        ports = [p for p in node.get('inputs', []) if p.get('widget')]
        index = next((i for i, p in enumerate(ports) if p['widget']['name'] == port), 0)
        node['widgets_values'][index] = value
        if 'widgets_values_named' in node:
            node['widgets_values_named'][port] = value


def _lint_timeline_prompt_specs(line):
    if not isinstance(line, dict):
        return []
    shared_prompt = line.get('prompt') if isinstance(line.get('prompt'), str) else ''
    bible = line.get('bible') if isinstance(line.get('bible'), dict) else {}
    bible_style = bible.get('style')
    if isinstance(bible_style, dict):
        look = bible_style.get('look') if isinstance(bible_style.get('look'), str) else ''
    elif isinstance(bible_style, str):
        look = bible_style
    else:
        look = ''
    allowed_context = '\n'.join(part for part in (shared_prompt, look) if part)
    warnings = []
    for box in line.get('boxes') or ():
        if not isinstance(box, dict):
            continue
        box_id = box.get('id')
        if box.get('prompt_spec') is not None:
            for item in prompt_spec.lint_prompt_spec(
                box['prompt_spec'],
                allowed_context=allowed_context,
                shared_prompt=shared_prompt,
            ):
                warnings.append({
                    'box_id': box_id,
                    'code': item['code'],
                    'severity': item['severity'],
                    'shot': item['shot'],
                    'path': item['path'],
                    'message': item['message'],
                })
        for layer in box.get('layers') or ():
            if not isinstance(layer, dict) or layer.get('prompt_spec') is None:
                continue
            layer_id = layer.get('id')
            for item in prompt_spec.lint_prompt_spec(
                layer['prompt_spec'],
                allowed_context=allowed_context,
                shared_prompt=shared_prompt,
            ):
                warnings.append({
                    'box_id': box_id,
                    'layer_id': layer_id,
                    'code': item['code'],
                    'severity': item['severity'],
                    'shot': item['shot'],
                    'path': item['path'],
                    'message': item['message'],
                })
    return warnings


def save(target, expected_revision, document, folder=None):
    with nodes.SEQUENCE_LOCK, project_store.LOCK:
        target, current, snapshot, ui, revision = _current(target)
        _check_revision(expected_revision, revision)
        pid = target['project_id']
        tid = target['timeline_node']
        existing_seq = _guard(target, ui) if ui is not None else _guard_sequence((current or {}).get('sequence') or '')
        if existing_seq and takes.busy(os.path.join(nodes.sequences_root(), existing_seq)):
            raise APIError('project_busy', 'Native sequence is busy; finish rendering before saving.', status=409)
        _json(document)
        if not isinstance(document, dict) or not isinstance(document.get('timeline'), dict):
            raise APIError('invalid_document', 'Provide the complete authored native document.')
        if folder is not None:
            try:
                folder = studio_db._validate_mandatory_folder(folder)
            except ValueError as error:
                raise APIError('invalid_arguments', str(error), status=400) from error
        try:
            prompt_spec.sync_timeline_prompts(document['timeline'])
        except ValueError as error:
            raise APIError('invalid_document', str(error), status=400) from error
        timeline.parse(_json(document['timeline']))
        prompt_warnings = _lint_timeline_prompt_specs(document['timeline'])
        title = document.get('title') if isinstance(document.get('title'), str) else ((current or {}).get('title') or 'Untitled project')
        sequence = document.get('sequence') if isinstance(document.get('sequence'), str) and document['sequence'].strip() else (existing_seq or 'timeline')
        sequence = _guard_sequence(sequence) or 'timeline'
        story_settings = document.get('story_settings') if isinstance(document.get('story_settings'), dict) else ((current or {}).get('story_settings') or {})
        doc_extra = {key: value for key, value in document.items() if key not in _DOCUMENT_KNOWN}

        if ui is not None:
            changes = dict(document.get('extra_widgets') or {})
            widgets = _widgets(ui)
            for key, (_, _, field) in widgets.items():
                identity = key.split('/', 1)[0]
                if identity == tid:
                    if field == 'timeline':
                        changes[key] = _json(document['timeline'])
                    elif field == 'name':
                        changes[key] = sequence
                    elif field == 'project_id':
                        changes[key] = pid
                    elif field in SETTINGS and field in (document.get('settings') or {}):
                        changes[key] = document['settings'][field]
            if any(key not in widgets or not isinstance(value, (str, int, float, bool, type(None))) for key, value in changes.items()):
                raise APIError('invalid_document', 'Native document widget bindings must remain valid scalar values.')
            updated_ui = _overlay(ui, changes)
            sequence = _guard(target, updated_ui) or sequence
            api, reason = _execution(snapshot, updated_ui)
            if api is not None:
                _sync_controls(snapshot, updated_ui, api)
            project_store.save_current(pid, title=title, sequence=sequence, timeline=document['timeline'], story_settings=story_settings, folder=folder)
            extra = {'timeline_node': tid, 'document_extra': doc_extra}
            if reason:
                extra['execution_error'] = reason
            project_store.save_workflow_snapshot(pid, updated_ui, api, extra=extra)
        else:
            project_store.save_current(pid, title=title, sequence=sequence, timeline=document['timeline'], story_settings=story_settings, folder=folder)
        result = read(target)
        if prompt_warnings:
            result['prompt_warnings'] = prompt_warnings
        return result


def context(target, expected_revision, operation):
    with nodes.SEQUENCE_LOCK, project_store.LOCK:
        target, current, snapshot, ui, revision = _current(target)
        _check_revision(expected_revision, revision)
        pid = target['project_id']
        tid = target['timeline_node']
        document = _document(target, current, ui, snapshot)
        name = _guard(target, ui) if ui is not None else _guard_sequence(document['sequence'])
        fields_map = {f'{node}/{key}': value for (node, key), value in _fields(ui).items()} if ui is not None else {}
        if operation == 'saved':
            return dict(
                target=target,
                revision=revision,
                project_id=pid,
                name=name,
                timeline=document['timeline'],
                settings=document['settings'],
                story_settings=document['story_settings'],
                timeline_node=tid,
                workflow={'ui': ui} if ui is not None else {},
                fields=fields_map,
            )
        api, reason = _execution(snapshot, ui)
        if api is None:
            raise APIError('execution_snapshot_required', reason, status=409)
        outputs = []

        def depends(identity, seen=None):
            seen = set() if seen is None else seen
            if identity == tid:
                return True
            if identity in seen:
                return False
            seen.add(identity)
            return any(depends(str(v[0]), seen) for v in api.get(identity, {}).get('inputs', {}).values()
                       if isinstance(v, list) and len(v) == 2)

        for identity, node in api.items():
            if node['class_type'] == 'H3C_SaveSegment' and depends(identity):
                outputs.append(identity)
        if operation in ('video', 'video_plan') and len(outputs) != 1:
            raise APIError('execution_snapshot_required', 'Video snapshot needs one unambiguous native Save Segment output.', status=409)
        result = dict(
            target=target,
            revision=revision,
            project_id=pid,
            name=name,
            timeline=document['timeline'],
            settings=document['settings'],
            story_settings=document['story_settings'],
            timeline_node=tid,
            workflow={'ui': ui, 'api': api, 'timeline_node': tid},
            prompt=api,
            outputs=outputs,
            fields=fields_map,
        )
        if operation == 'video_plan':
            from ..timeline_node import request_status
            result['assets'] = _text_audio_assets(document['timeline'], api, tid)
            result['native_status'] = request_status(
                dict(name=result['name'], timeline=json.dumps(document['timeline']), settings=document['settings']),
                materialize=False,
            )
        return result


def _text_audio_assets(line, api, timeline_node):
    """Pin the actual saved timed-text audio source using preparation's existing byte verifier."""
    from .. import timeline_prepare
    attachment = line.get('timed_text') or {}
    if 'audio_sha256' not in attachment:
        return []
    slot = attachment['audio_slot']
    clip = next((clip for clip in line.get('audio_clips', []) if clip['slot'] == slot), {})
    if clip.get('file'):
        file = copy.deepcopy(clip['file'])
        binding = dict(kind='audio_clip', slot=slot)
    else:
        link = api[timeline_node]['inputs'].get('audios.' + slot)
        source = api.get(str(link[0]), {}) if isinstance(link, list) and len(link) == 2 and link[1] == 0 else {}
        name = source.get('inputs', {}).get('audio')
        if source.get('class_type') != 'LoadAudio' or not isinstance(name, str):
            raise APIError('unverified_audio_source', 'Timed text needs a file-backed audio clip or direct literal LoadAudio source for byte verification.', status=422)
        kind = 'input'
        for candidate in ('input', 'output', 'temp'):
            if name.endswith('[' + candidate + ']'):
                kind, name = candidate, name[:-(len(candidate) + 2)].rstrip()
                break
        subfolder, filename = posixpath.split(name.replace('\\', '/'))
        file = dict(filename=filename, subfolder=subfolder, type=kind)
        binding = dict(kind='loader', node=str(link[0]), input='audio', slot=slot)
    try:
        path = timeline_prepare.descriptor(file, 'timeline.timed_text.audio_sha256')
        with open(path, 'rb') as stream:
            checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
    except (ValueError, OSError) as error:
        raise APIError('unverified_audio_source', str(error), status=422) from error
    return [dict(file=file, sha256=checksum, bindings=[binding])]


def _fetch_saved_project_rows():
    with studio_db.connect() as db:
        return db.execute(
            """
            SELECT p.id, p.title, p.sequence, p.revision, p.box_count,
                   p.timeline_json, p.workflow_snapshot_json,
                   (SELECT COUNT(*) FROM project_checkpoints c WHERE c.project_id = p.id) AS checkpoints
            FROM projects p
            WHERE p.revision > 0
            ORDER BY p.id ASC
            """
        ).fetchall()


def _parse_workflow_snapshot(raw_snapshot):
    if not raw_snapshot:
        return None
    try:
        parsed = json.loads(raw_snapshot)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _parse_timeline_json(raw_timeline):
    try:
        parsed = json.loads(raw_timeline or '{}')
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _discover_timeline_nodes(snapshot):
    timeline_nodes = []
    if isinstance(snapshot, dict):
        ui = snapshot.get('workflow_ui')
        if isinstance(ui, dict) and isinstance(ui.get('nodes'), list):
            timeline_nodes = [
                str(n['id'])
                for n in ui['nodes']
                if isinstance(n, dict) and n.get('type') == 'H3C_Timeline' and 'id' in n
            ]
        if not timeline_nodes and snapshot.get('timeline_node'):
            timeline_nodes = [str(snapshot['timeline_node'])]
    if not timeline_nodes:
        timeline_nodes = ['1']
    timeline_nodes.sort()
    return timeline_nodes


def _summarize_target(target, project_revision, sequence, snapshot, current):
    target = _target(target)
    if isinstance(snapshot, dict) and isinstance(snapshot.get('workflow_ui'), dict):
        ui_raw = snapshot['workflow_ui']
        if not isinstance(ui_raw.get('nodes'), list) or not isinstance(ui_raw.get('links'), list):
            raise APIError('invalid_workflow', 'Workflow must be a valid ComfyUI graph object.')
        ui = _apply_current_to_ui(target, ui_raw, current)
        ui = _effective_controls(ui)
        _guard(target, ui)
        api, _ = _execution(snapshot, ui)
        execution_ready = api is not None
    else:
        _guard_sequence(sequence)
        execution_ready = False
    revision = {
        'project': project_revision,
        'snapshot': snapshot.get('revision', 0) if isinstance(snapshot, dict) else 0,
    }
    return revision, execution_ready


def list_projects(cursor=None, limit=50):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise APIError('invalid_request', 'Native page size must be 1..100.')
    offset = int(cursor or 0)
    if offset < 0:
        raise APIError('invalid_request', 'Invalid native project cursor.')

    db_rows = _fetch_saved_project_rows()
    target_count = offset + limit + 1
    rows = []

    for row in db_rows:
        if len(rows) >= target_count:
            break
        pid = row['id']
        title = row['title'] or 'Untitled project'
        sequence = row['sequence'] or ''
        project_revision = int(row['revision'])
        boxes = int(row['box_count'])
        checkpoints = int(row['checkpoints'])

        raw_snapshot = row['workflow_snapshot_json']
        snapshot = _parse_workflow_snapshot(raw_snapshot) if raw_snapshot else None
        timeline_nodes = _discover_timeline_nodes(snapshot)

        current = None
        if isinstance(snapshot, dict) and isinstance(snapshot.get('workflow_ui'), dict):
            current = {
                'sequence': sequence,
                'timeline': _parse_timeline_json(row['timeline_json']),
                'revision': project_revision,
            }

        for tnode in timeline_nodes:
            target = {'kind': 'native', 'project_id': pid, 'timeline_node': tnode}
            try:
                revision, execution_ready = _summarize_target(
                    target, project_revision, sequence, snapshot, current
                )
            except APIError as error:
                if error.code != 'managed_target':
                    logging.warning(
                        "Skipping unreadable native project %s (timeline node %s): %s",
                        pid,
                        tnode,
                        error,
                    )
                continue
            rows.append({
                'target': target,
                'revision': revision,
                'execution_ready': execution_ready,
                'title': title,
                'sequence': sequence,
                'boxes': boxes,
                'checkpoints': checkpoints,
            })
            if len(rows) >= target_count:
                break

    return dict(
        projects=rows[offset:offset + limit],
        next_cursor=str(offset + limit) if len(rows) > offset + limit else None,
    )
