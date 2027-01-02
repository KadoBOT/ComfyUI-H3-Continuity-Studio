"""Saved native project access backed by project_store (current.json + workflow_snapshot.json)."""
import base64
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
        if not isinstance(node, dict) or node.get('type') not in ('H3C_Timeline', 'H3C_Story'):
            continue
        ports = [port for port in node.get('inputs', []) if isinstance(port, dict) and port.get('widget')]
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


def _index_ui_graph(ui):
    """Build O(1) link and primitive-node lookup maps once per workflow UI."""
    links_by_id = {}
    for row in ui.get('links', []):
        if isinstance(row, list) and len(row) == 6:
            link_id = row[0]
            try:
                if link_id in links_by_id:
                    links_by_id[link_id] = None
                else:
                    links_by_id[link_id] = row
            except TypeError:
                continue
    primitives_by_id = {}
    for node in ui.get('nodes', []):
        if isinstance(node, dict) and node.get('type') in PRIMITIVES and 'id' in node:
            node_id = str(node['id'])
            if node_id in primitives_by_id:
                primitives_by_id[node_id] = None
            else:
                primitives_by_id[node_id] = node
    return links_by_id, primitives_by_id


def _primitive_widget_overrides(ui, ui_index=None):
    """Resolve linked Primitive scalar values without mutating or copying workflow UI."""
    links_by_id, primitives_by_id = ui_index if ui_index is not None else _index_ui_graph(ui)
    overrides = {}
    for node in ui.get('nodes', []):
        if not isinstance(node, dict) or node.get('type') not in ('H3C_Timeline', 'H3C_Story'):
            continue
        ports = [port for port in node.get('inputs', []) if isinstance(port, dict) and port.get('widget')]
        values = node.get('widgets_values', [])
        limit = min(len(ports), len(values))
        for index in range(limit):
            port = ports[index]
            pointer = port.get('link')
            if pointer is None:
                continue
            try:
                link = links_by_id.get(pointer)
            except TypeError:
                continue
            if link is None or link[2] != 0:
                continue
            source = primitives_by_id.get(str(link[1]))
            if source is None or not source.get('widgets_values'):
                continue
            controls = [p for p in source.get('inputs', []) if isinstance(p, dict) and p.get('widget')]
            selected = next((i for i, p in enumerate(controls) if p['widget']['name'] == 'value'), 0)
            name = port['widget']['name']
            overrides[f"{node['id']}/{node['type']}/{name}"] = source['widgets_values'][selected]
    return overrides


def _effective_controls(ui):
    """Read supported connected UI scalars without executing or compiling a graph."""
    ui = copy.deepcopy(ui)
    overrides = _primitive_widget_overrides(ui)
    if not overrides:
        return ui
    for node, index, name in _node_widgets(ui):
        key = f"{node['id']}/{node['type']}/{name}"
        if key in overrides:
            node['widgets_values'][index] = overrides[key]
            if 'widgets_values_named' in node:
                node['widgets_values_named'][name] = overrides[key]
    return ui


def _guard_sequence(name):
    if isinstance(name, str) and name.startswith('api_'):
        raise APIError('managed_target', 'Managed sequence names cannot use native project operations.', status=409)
    return store.validate_name(name) if name else None


def _guard(target, ui, widget_overrides=None):
    if not isinstance(ui, dict) or not isinstance(ui.get('nodes'), list) or not isinstance(ui.get('links'), list):
        raise APIError('invalid_workflow', 'Workflow must be a valid ComfyUI graph object.')
    tid = target['timeline_node']
    matches = [n for n in ui['nodes'] if isinstance(n, dict) and str(n.get('id')) == tid and n.get('type') == 'H3C_Timeline']
    if len(matches) != 1:
        raise APIError('invalid_target', 'Timeline node is missing or ambiguous in this saved workflow.')
    node = matches[0]
    if node.get('properties', {}).get('h3c_project', {}).get('mode') == 'attached':
        raise APIError('managed_target', 'Use the managed project API for this attached workflow.', status=409)
    name_key = f'{tid}/H3C_Timeline/name'
    if widget_overrides is not None and name_key in widget_overrides:
        name = widget_overrides[name_key]
    else:
        name = ''
        ports = [port for port in node.get('inputs', []) if isinstance(port, dict) and port.get('widget')]
        values = node.get('widgets_values', [])
        for index, port in enumerate(ports):
            if index < len(values) and port['widget']['name'] == 'name':
                name = values[index]
    return _guard_sequence(name)


def _current_widget_overrides(target, ui, current, widgets=None):
    if ui is None or current is None:
        return {}
    tid = target['timeline_node']
    changes = {}
    widgets = widgets if widgets is not None else _widgets(ui)
    tl_key = f'{tid}/H3C_Timeline/timeline'
    if tl_key in widgets:
        if isinstance(current.get('timeline_json'), str):
            changes[tl_key] = current['timeline_json'] or '{}'
        elif isinstance(current.get('timeline'), dict):
            changes[tl_key] = _json(current['timeline'])
    name_key = f'{tid}/H3C_Timeline/name'
    if name_key in widgets and current.get('sequence'):
        changes[name_key] = current['sequence']
    pid_key = f'{tid}/H3C_Timeline/project_id'
    if pid_key in widgets:
        changes[pid_key] = target['project_id']
    return changes


def _apply_current_to_ui(target, ui, current):
    if ui is None or current is None:
        return copy.deepcopy(ui) if ui is not None else None
    changes = _current_widget_overrides(target, ui, current)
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


def _execution(snapshot, ui, *, materialize=True, widget_overrides=None):
    if not isinstance(snapshot, dict) or not snapshot.get('workflow_api') or not isinstance(snapshot.get('workflow_ui'), dict):
        return None, 'This saved project needs an execution snapshot; render/save in Studio or register an API export.'
    if snapshot.get('execution_error'):
        return None, snapshot['execution_error']
    if ui is None:
        return None, 'This saved project needs an execution snapshot; render/save in Studio or register an API export.'
    snapshot_ui = snapshot['workflow_ui']
    if ui is not snapshot_ui and _wiring(ui) != _wiring(snapshot_ui):
        return None, 'Workflow wiring changed; capture a fresh execution snapshot.'
    if ui.get('definitions', {}).get('subgraphs'):
        return None, 'Subgraphs require an explicitly supported execution snapshot; use root-level H3 nodes.'
    api = copy.deepcopy(snapshot['workflow_api']) if materialize else snapshot['workflow_api']
    overrides = widget_overrides or {}
    try:
        if ui is snapshot_ui:
            for node, index, name in _node_widgets(ui):
                key = f"{node['id']}/{node['type']}/{name}"
                old_value = node['widgets_values'][index]
                value = overrides[key] if key in overrides else old_value
                if value == old_value:
                    continue
                identity, port = _binding(api, str(node['id']), name)
                if materialize:
                    api[identity]['inputs'][port] = value
        else:
            before = _widgets(snapshot_ui)
            for key, (node, index, name) in _widgets(ui).items():
                if key not in before:
                    raise ValueError('Widget bindings changed')
                old_node, old_index, _ = before[key]
                value = overrides[key] if key in overrides else node['widgets_values'][index]
                if value == old_node['widgets_values'][old_index]:
                    continue
                identity, port = _binding(api, str(node['id']), name)
                if materialize:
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


def _rendered_extend_done_for_sequence(sequence, line):
    if not isinstance(sequence, str) or not sequence.strip():
        return {}
    try:
        seq = store.validate_name(sequence)
    except ValueError:
        return {}
    boxes = line.get('boxes') if isinstance(line, dict) else None
    box_ids = [
        b.get('id')
        for b in (boxes or ())
        if isinstance(b, dict) and isinstance(b.get('id'), str) and b.get('id')
    ]
    if not box_ids:
        return {}
    try:
        folder = os.path.abspath(store.sequence_dir(nodes.sequences_root(), seq))
        with nodes.sequence_read_lock(folder):
            manifest = store.load_manifest(folder)
    except Exception:
        return {}
    return store.rendered_extend_done_map(manifest, box_ids=box_ids)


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
    rendered_extend_done = _rendered_extend_done_for_sequence(document.get('sequence'), document.get('timeline'))
    return dict(
        target=target,
        revision=revision,
        document_json=_json(document),
        rendered_extend_done=rendered_extend_done,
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
    while True:
        peek_name = _guard(target, workflow_ui)
        peek_seq = peek_name
        if not peek_seq:
            with project_store.LOCK:
                peek_current = project_store.load_current(pid)
            if isinstance(peek_current, dict):
                peek_seq = _guard_sequence(peek_current.get('sequence') or '')
        seq_folder = store.sequence_dir(nodes.sequences_root(), peek_seq) if peek_seq else ''
        with nodes.sequence_lock(seq_folder), project_store.LOCK:
            name = _guard(target, workflow_ui)
            existing_current = project_store.load_current(pid)
            resolved_seq = name or (
                _guard_sequence(existing_current.get('sequence') or '')
                if isinstance(existing_current, dict)
                else None
            )
            if resolved_seq != peek_seq:
                continue
            if name and takes.busy(seq_folder):
                raise APIError('project_busy', 'Native sequence is busy; finish rendering before replacing its snapshot.', status=409)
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
    while True:
        with project_store.LOCK:
            peek_target, peek_current, _, peek_ui, _ = _current(target)
            peek_seq = _guard(peek_target, peek_ui) if peek_ui is not None else _guard_sequence((peek_current or {}).get('sequence') or '')
        seq_folder = store.sequence_dir(nodes.sequences_root(), peek_seq) if peek_seq else ''
        with nodes.sequence_lock(seq_folder), project_store.LOCK:
            target, current, snapshot, ui, revision = _current(target)
            existing_seq = _guard(target, ui) if ui is not None else _guard_sequence((current or {}).get('sequence') or '')
            if existing_seq != peek_seq:
                continue
            _check_revision(expected_revision, revision)
            pid = target['project_id']
            tid = target['timeline_node']
            if existing_seq and takes.busy(seq_folder):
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
    with project_store.LOCK:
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
    from .. import image_descriptions
    result['has_continuity_vision'] = bool(image_descriptions.has_continuity_vision(result['workflow']))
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


_CURSOR_PREFIX = 'k1_'
_MAX_CURSOR_LENGTH = 1024


def _encode_cursor(project_id, timeline_node):
    raw = json.dumps([project_id, timeline_node], ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    token = base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')
    return _CURSOR_PREFIX + token


def _parse_cursor(cursor):
    if cursor is None or cursor == '':
        return 'keyset', None, None
    if isinstance(cursor, str):
        if len(cursor) > _MAX_CURSOR_LENGTH:
            raise APIError('invalid_request', 'Invalid native project cursor.')
        if cursor.startswith(_CURSOR_PREFIX):
            token = cursor[len(_CURSOR_PREFIX):]
            if not token or '=' in token:
                raise APIError('invalid_request', 'Invalid native project cursor.')
            try:
                padded = token + '=' * ((-len(token)) % 4)
                decoded = json.loads(
                    base64.b64decode(padded.encode('ascii'), altchars=b'-_', validate=True).decode('utf-8')
                )
            except (ValueError, UnicodeDecodeError) as error:
                raise APIError('invalid_request', 'Invalid native project cursor.') from error
            if (not isinstance(decoded, list) or len(decoded) != 2
                    or not isinstance(decoded[0], str) or not decoded[0]
                    or not isinstance(decoded[1], str) or not decoded[1]):
                raise APIError('invalid_request', 'Invalid native project cursor.')
            return 'keyset', decoded[0], decoded[1]
        if cursor.isascii() and cursor.isdigit():
            offset = int(cursor)
            if offset == 0:
                return 'keyset', None, None
            return 'offset', offset, None
        raise APIError('invalid_request', 'Invalid native project cursor.')
    if type(cursor) is int and cursor >= 0:
        if cursor == 0:
            return 'keyset', None, None
        return 'offset', cursor, None
    raise APIError('invalid_request', 'Invalid native project cursor.')


def _fetch_saved_project_rows(after_id=None, *, inclusive=False, batch_size=50):
    base_select = """
            SELECT p.id, p.title, p.sequence, p.revision, p.box_count,
                   p.timeline_json, p.workflow_snapshot_json,
                   (SELECT COUNT(*) FROM project_checkpoints c WHERE c.project_id = p.id) AS checkpoints
            FROM projects p
            WHERE p.revision > 0
            """
    with studio_db.connect() as db:
        if after_id is None:
            return db.execute(
                base_select + "ORDER BY p.id ASC LIMIT ?",
                (batch_size,),
            ).fetchall()
        comparator = ">=" if inclusive else ">"
        return db.execute(
            base_select + f"AND p.id {comparator} ? ORDER BY p.id ASC LIMIT ?",
            (after_id, batch_size),
        ).fetchall()


def _parse_workflow_snapshot(raw_snapshot):
    if not raw_snapshot:
        return None
    try:
        parsed = json.loads(raw_snapshot)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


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


def _prepare_ui_readiness_context(ui_raw):
    if not isinstance(ui_raw.get('nodes'), list) or not isinstance(ui_raw.get('links'), list):
        raise APIError('invalid_workflow', 'Workflow must be a valid ComfyUI graph object.')
    try:
        widgets = _widgets(ui_raw)
        primitive_overrides = _primitive_widget_overrides(ui_raw)
    except (KeyError, TypeError, AttributeError, IndexError) as error:
        raise APIError('invalid_workflow', 'Workflow must be a valid ComfyUI graph object.') from error
    return widgets, primitive_overrides


def _summarize_target(target, project_revision, sequence, snapshot, current, *, ui_context=None):
    target = _target(target)
    if isinstance(snapshot, dict) and isinstance(snapshot.get('workflow_ui'), dict):
        ui_raw = snapshot['workflow_ui']
        if ui_context is None:
            widgets, primitive_overrides = _prepare_ui_readiness_context(ui_raw)
        else:
            widgets, primitive_overrides = ui_context
        overrides = _current_widget_overrides(target, ui_raw, current, widgets=widgets) if current is not None else {}
        if primitive_overrides:
            overrides.update(primitive_overrides)
        _guard(target, ui_raw, widget_overrides=overrides)
        api, _ = _execution(snapshot, ui_raw, materialize=False, widget_overrides=overrides)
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
    mode, cursor_a, cursor_b = _parse_cursor(cursor)

    after_pid = cursor_a if mode == 'keyset' else None
    after_tnode = cursor_b if mode == 'keyset' else None
    skip_remaining = cursor_a if mode == 'offset' else 0
    needed = limit + 1

    rows = []
    fetch_after_id = after_pid
    inclusive = after_pid is not None

    while len(rows) < needed:
        if mode == 'offset' and skip_remaining > 0:
            batch_size = min(max(skip_remaining + (needed - len(rows)), 8), 100)
        else:
            extra = 1 if inclusive else 0
            batch_size = max((needed - len(rows)) + extra, 8)
        db_rows = _fetch_saved_project_rows(
            after_id=fetch_after_id,
            inclusive=inclusive,
            batch_size=batch_size,
        )
        if not db_rows:
            break

        for row in db_rows:
            if len(rows) >= needed:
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

            if after_pid is not None and pid == after_pid:
                timeline_nodes = [tnode for tnode in timeline_nodes if tnode > after_tnode]
                if not timeline_nodes:
                    continue

            current = None
            ui_context = None
            if isinstance(snapshot, dict) and isinstance(snapshot.get('workflow_ui'), dict):
                current = {
                    'sequence': sequence,
                    'timeline_json': row['timeline_json'] or '{}',
                    'revision': project_revision,
                }
                ui_raw = snapshot['workflow_ui']
                if isinstance(ui_raw.get('nodes'), list) and isinstance(ui_raw.get('links'), list):
                    try:
                        ui_context = _prepare_ui_readiness_context(ui_raw)
                    except APIError as error:
                        logging.warning(
                            "Skipping unreadable native project %s: %s",
                            pid,
                            error,
                        )
                        continue

            for tnode in timeline_nodes:
                target = {'kind': 'native', 'project_id': pid, 'timeline_node': tnode}
                try:
                    revision, execution_ready = _summarize_target(
                        target,
                        project_revision,
                        sequence,
                        snapshot,
                        current,
                        ui_context=ui_context,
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
                if skip_remaining > 0:
                    skip_remaining -= 1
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
                if len(rows) >= needed:
                    break

        if len(db_rows) < batch_size:
            break
        fetch_after_id = db_rows[-1]['id']
        inclusive = False

    page = rows[:limit]
    has_more = len(rows) > limit
    next_cursor = None
    if has_more and page:
        last_target = page[-1]['target']
        next_cursor = _encode_cursor(last_target['project_id'], last_target['timeline_node'])
    return dict(
        projects=page,
        next_cursor=next_cursor,
    )
