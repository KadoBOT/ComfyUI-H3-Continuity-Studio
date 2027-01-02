import copy
import hashlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.continuity_support import enable_comfy_cpu
enable_comfy_cpu()
from h3_continuity import project_store
from h3_continuity.agent_api import projects


def fixture(project_id='proj-a'):
    line = {
        'version': 1,
        'story': {'title': 'A study in rain', 'premise': 'Rain on neon.', 'rules': '', 'template': '', 'idea_images': []},
        'boxes': [{'id': 'a', 'frames': 22, 'prompt': 'Old', 'seed': 18446744073709551615}],
        'opaque': {'keep': True},
    }
    fields = {
        'name': 'native-study',
        'project_id': project_id,
        'timeline': json.dumps(line),
        'width': 768,
        'height': 448,
        'context_frames': 39,
        'carry_audio': True,
        'ref_image_size': 'match',
        'audio_context_frames': 0,
        'pin_target_audio': False,
    }
    def node(identity, kind, values):
        return dict(
            id=identity,
            type=kind,
            inputs=[dict(name=name, widget={'name': name}) for name in values],
            widgets_values=list(values.values()),
        )
    ui = dict(id='graph-a', nodes=[node(2, 'H3C_Timeline', fields)], links=[])
    api = {
        '2': {'class_type': 'H3C_Timeline', 'inputs': copy.deepcopy(fields)},
        '9': {'class_type': 'H3C_SaveSegment', 'inputs': {'segment': ['2', 3]}},
    }
    return ui, api


class NativeProjectsTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.addCleanup(mock.patch.stopall)
        mock.patch('folder_paths.get_system_user_directory', side_effect=lambda name: str(root / name)).start()
        mock.patch('folder_paths.get_user_directory', return_value=str(root / 'user')).start()
        mock.patch('folder_paths.get_output_directory', return_value=str(root / 'output')).start()
        mock.patch('h3_continuity.nodes.sequences_root', return_value=str(root / 'output' / 'h3_sequences')).start()
        self.ui, self.api = fixture('proj-a')
        self.target = dict(kind='native', project_id='proj-a', timeline_node='2')

    def registered(self):
        return projects.register(self.target, self.ui, self.api)

    def test_story_node_target_is_rejected(self):
        bad = dict(kind='native', project_id='proj-a', timeline_node='2', story_node='1')
        with self.assertRaisesRegex(ValueError, 'story_node|target'):
            projects.register(bad, self.ui, self.api)

    def test_project_without_execution_snapshot_is_editable(self):
        line = json.loads(self.api['2']['inputs']['timeline'])
        project_store.save_current('proj-a', title='A study in rain', sequence='native-study', timeline=line)
        before = projects.read(self.target)
        self.assertFalse(before['execution_ready'])
        document = json.loads(before['document_json'])
        self.assertEqual(document['timeline']['boxes'][0]['seed'], 18446744073709551615)
        document['timeline']['boxes'][0]['prompt'] = 'Changed'
        after = projects.save(self.target, before['revision'], document)
        self.assertEqual(json.loads(after['document_json'])['timeline']['boxes'][0]['prompt'], 'Changed')
        context = projects.context(self.target, after['revision'], 'saved')
        self.assertEqual(context['name'], 'native-study')
        self.assertEqual(context['project_id'], 'proj-a')

    def test_read_reports_timeline_features_this_host_cannot_read(self):
        line = json.loads(self.api['2']['inputs']['timeline'])
        project_store.save_current('proj-a', title='Study', sequence='native-study', timeline=line)
        self.assertEqual(projects.read(self.target)['unsupported_features'], [])
        line['requires'] = ['future-feature-9', 'timeline-tracks-1']
        project_store.save_current('proj-a', title='Study', sequence='native-study', timeline=line)
        self.assertEqual(projects.read(self.target)['unsupported_features'], ['future-feature-9'])

    def test_listed_projects_carry_title_sequence_and_clean_target(self):
        self.registered()
        rows = projects.list_projects()['projects']
        row = next(r for r in rows if r['target']['project_id'] == 'proj-a')
        self.assertEqual(row['target'], {'kind': 'native', 'project_id': 'proj-a', 'timeline_node': '2'})
        self.assertEqual((row['title'], row['sequence']), ('A study in rain', 'native-study'))
        self.assertNotIn('story_node', row['target'])
        self.assertNotIn('graph', row['target'])

    def test_registration_and_edits_update_execution_inputs(self):
        before = self.registered()
        self.assertTrue(before['execution_ready'])
        document = json.loads(before['document_json'])
        document['timeline']['boxes'][0]['prompt'] = 'Changed'
        after = projects.save(self.target, before['revision'], document)
        context = projects.context(self.target, after['revision'], 'video')
        self.assertEqual(json.loads(context['workflow']['api']['2']['inputs']['timeline'])['boxes'][0]['prompt'], 'Changed')
        self.assertEqual(context['workflow']['ui']['id'], 'graph-a')
        self.assertEqual(context['outputs'], ['9'])
        self.assertIsInstance(context['has_continuity_vision'], bool)
        self.assertEqual(project_store.load_current('proj-a')['timeline']['boxes'][0]['prompt'], 'Changed')

    def test_sequence_edit_round_trips_with_snapshot_and_rejects_managed_prefix(self):
        before = self.registered()
        document = json.loads(before['document_json'])
        self.assertNotIn('2/H3C_Timeline/name', document['extra_widgets'])
        self.assertNotIn('2/H3C_Timeline/project_id', document['extra_widgets'])
        document['sequence'] = 'renamed-study'
        after = projects.save(self.target, before['revision'], document)
        self.assertEqual(json.loads(after['document_json'])['sequence'], 'renamed-study')
        self.assertEqual(project_store.load_current('proj-a')['sequence'], 'renamed-study')
        context = projects.context(self.target, after['revision'], 'video')
        self.assertEqual(context['name'], 'renamed-study')
        self.assertEqual(context['workflow']['api']['2']['inputs']['name'], 'renamed-study')

        bad = json.loads(after['document_json'])
        bad['sequence'] = 'api_managed'
        with self.assertRaisesRegex(ValueError, 'Managed sequence'):
            projects.save(self.target, after['revision'], bad)

        # Even if a workflow UI snapshot lacks a `name` widget, api_* must still be rejected.
        snap = project_store.load_workflow_snapshot('proj-a')
        ui_no_name = copy.deepcopy(snap['workflow_ui'])
        node = ui_no_name['nodes'][0]
        name_idx = next(i for i, p in enumerate(node['inputs']) if p['name'] == 'name')
        node['inputs'].pop(name_idx)
        node['widgets_values'].pop(name_idx)
        project_store.save_workflow_snapshot('proj-a', ui_no_name, snap['workflow_api'], extra={'timeline_node': '2'})
        current_view = projects.read(self.target)
        bad_no_name = json.loads(current_view['document_json'])
        bad_no_name['sequence'] = 'api_managed'
        with self.assertRaisesRegex(ValueError, 'Managed sequence'):
            projects.save(self.target, current_view['revision'], bad_no_name)

    def test_video_plan_status_never_materializes_media(self):
        before = self.registered()
        with mock.patch('h3_continuity.timeline_node.request_status', return_value={'boxes': []}) as status:
            context = projects.context(self.target, before['revision'], 'video_plan')
            self.assertEqual(context['native_status'], {'boxes': []})
            self.assertFalse(status.call_args.kwargs['materialize'])

    def test_stale_save_preserves_newer_seed_and_metadata(self):
        before = self.registered()
        document = json.loads(before['document_json'])
        document['timeline']['boxes'][0]['prompt'] = 'Accepted'
        accepted = projects.save(self.target, before['revision'], document)
        with self.assertRaisesRegex(ValueError, 'revision'):
            projects.save(self.target, before['revision'], document)
        self.assertEqual(projects.read(self.target)['document_json'], accepted['document_json'])
        self.assertEqual(json.loads(accepted['document_json'])['timeline']['opaque'], {'keep': True})

    def test_primitive_binding_is_updated_without_changing_link(self):
        self.linked()
        before = self.registered()
        document = json.loads(before['document_json'])
        document['settings']['width'] = 1024
        after = projects.save(self.target, before['revision'], document)
        api = projects.context(self.target, after['revision'], 'video')['workflow']['api']
        self.assertEqual(api['source']['inputs']['value'], 1024)
        self.assertEqual(api['2']['inputs']['width'], ['source', 0])

    def test_computed_binding_remains_editable_but_requires_recapture(self):
        self.linked(kind='SomeComputedWidth')
        before = self.registered()
        document = json.loads(before['document_json'])
        document['settings']['width'] = 1024
        after = projects.save(self.target, before['revision'], document)
        self.assertFalse(after['execution_ready'])
        with self.assertRaisesRegex(ValueError, 'snapshot'):
            projects.context(self.target, after['revision'], 'video')

    def test_project_store_save_updates_revision_and_execution_context(self):
        before = self.registered()
        line = project_store.load_current('proj-a')['timeline']
        line['boxes'][0]['prompt'] = 'Studio autosave edit'
        project_store.save_current('proj-a', title='A study in rain', sequence='native-study', timeline=line)
        after = projects.read(self.target)
        self.assertNotEqual(after['revision'], before['revision'])
        context = projects.context(self.target, after['revision'], 'video')
        self.assertEqual(json.loads(context['workflow']['api']['2']['inputs']['timeline'])['boxes'][0]['prompt'], 'Studio autosave edit')

    def test_snapshot_cannot_replace_registered_identity_without_revision(self):
        self.registered()
        with self.assertRaisesRegex(ValueError, 'revision'):
            projects.register(self.target, self.ui, self.api)

    def test_wiring_change_invalidates_execution_when_snapshot_ui_only_changes(self):
        self.registered()
        changed = copy.deepcopy(self.ui)
        changed['nodes'].append(dict(id=4, type='Other', inputs=[], widgets_values=[]))
        project_store.save_workflow_snapshot('proj-a', changed, None)
        self.assertFalse(projects.read(self.target)['execution_ready'])

    def test_managed_sequence_is_rejected(self):
        self.ui['nodes'][0]['properties'] = {'h3c_project': {'mode': 'attached', 'id': 'managed'}}
        with self.assertRaisesRegex(ValueError, 'managed'):
            self.registered()

    def test_busy_native_sequence_cannot_be_saved(self):
        before = self.registered()
        with mock.patch('h3_continuity.takes.busy', return_value=True), self.assertRaisesRegex(ValueError, 'busy'):
            projects.save(self.target, before['revision'], json.loads(before['document_json']))

    def test_captured_api_must_match_authored_literal_widgets(self):
        self.api['2']['inputs']['timeline'] = '{"boxes":[]}'
        with self.assertRaisesRegex(ValueError, 'match'):
            self.registered()

    def test_busy_native_sequence_cannot_replace_snapshot(self):
        before = self.registered()
        with mock.patch('h3_continuity.takes.busy', return_value=True), self.assertRaisesRegex(ValueError, 'busy'):
            projects.register(self.target, self.ui, self.api, before['revision'])

    def test_failure_after_current_save_never_executes_old_authored_inputs(self):
        before = self.registered()
        document = json.loads(before['document_json'])
        document['timeline']['boxes'][0]['prompt'] = 'Saved before interruption'
        with mock.patch.object(project_store, 'save_workflow_snapshot', side_effect=OSError('disk unavailable')), self.assertRaises(OSError):
            projects.save(self.target, before['revision'], document)
        after = projects.read(self.target)
        self.assertEqual(json.loads(after['document_json'])['timeline']['boxes'][0]['prompt'], 'Saved before interruption')
        context = projects.context(self.target, after['revision'], 'video')
        self.assertEqual(json.loads(context['workflow']['api']['2']['inputs']['timeline'])['boxes'][0]['prompt'], 'Saved before interruption')

    def test_wrong_timeline_identity_is_rejected(self):
        self.target['timeline_node'] = 'unrelated'
        with self.assertRaisesRegex(ValueError, 'Timeline'):
            self.registered()

    def test_recapture_replaces_authoritative_snapshot_and_values(self):
        before = self.registered()
        document = json.loads(before['document_json'])
        document['settings']['width'] = 1024
        before = projects.save(self.target, before['revision'], document)
        ui, api = fixture('proj-a')
        ui['nodes'].append(dict(id=10, type='NewNode', inputs=[], widgets_values=[]))
        api['10'] = dict(class_type='NewNode', inputs={})
        after = projects.register(self.target, ui, api, before['revision'])
        self.assertTrue(after['execution_ready'])
        context = projects.context(self.target, after['revision'], 'video')
        self.assertEqual(context['settings']['width'], 768)
        self.assertIn('10', context['workflow']['api'])
        self.assertGreater(after['revision']['snapshot'], before['revision']['snapshot'])

    def linked(self, widget='width', value=768, kind='PrimitiveInt'):
        node = self.ui['nodes'][0]
        index = next(i for i, port in enumerate(node['inputs']) if port['name'] == widget)
        node['inputs'][index]['link'] = 1
        self.ui['links'].append([1, 'source', 0, node['id'], index, 'INT' if kind == 'PrimitiveInt' else 'STRING'])
        self.ui['nodes'].append(dict(id='source', type=kind, inputs=[], outputs=[{'links': [1]}], widgets_values=[value], widgets_values_named={'value': value}))
        self.api['source'] = dict(class_type=kind, inputs={'value': value})
        self.api[str(node['id'])]['inputs'][widget] = ['source', 0]

    def test_linked_controls_survive_reopen_and_recapture(self):
        self.linked('width', 768, 'PrimitiveInt')
        node = self.ui['nodes'][0]
        node['widgets_values_named'] = {port['widget']['name']: value for port, value in zip(node['inputs'], node['widgets_values'])}
        before = self.registered()
        document = json.loads(before['document_json'])
        document['settings']['width'] = 1024
        after = projects.save(self.target, before['revision'], document)
        context = projects.context(self.target, after['revision'], 'video')
        source = next(n for n in context['workflow']['ui']['nodes'] if n['id'] == 'source')
        self.assertEqual(source['widgets_values'][0], 1024)
        self.assertEqual(source['widgets_values_named']['value'], 1024)
        self.assertEqual(context['workflow']['api']['source']['inputs']['value'], 1024)
        owner = context['workflow']['ui']['nodes'][0]
        self.assertEqual(owner['widgets_values_named']['width'], 1024)
        recaptured = projects.register(self.target, context['workflow']['ui'], context['workflow']['api'], after['revision'])
        self.assertTrue(recaptured['execution_ready'])

    def test_capture_reads_effective_primitive_control_instead_of_stale_h3_widget(self):
        self.linked()
        self.ui['nodes'][-1]['widgets_values'][0] = 1024
        self.api['source']['inputs']['value'] = 1024
        before = self.registered()
        self.assertTrue(before['execution_ready'])
        self.assertEqual(json.loads(before['document_json'])['settings']['width'], 1024)

    def test_capture_rejects_ui_and_api_binding_disagreement(self):
        self.linked()
        self.api['2']['inputs']['width'] = 768
        with self.assertRaisesRegex(ValueError, 'connection'):
            self.registered()

    def test_shared_primitive_cannot_silently_change_an_unedited_consumer(self):
        self.linked()
        self.api['shared'] = dict(class_type='OtherNode', inputs={'setting': ['source', 0]})
        before = self.registered()
        document = json.loads(before['document_json'])
        document['settings']['width'] = 1024
        with self.assertRaisesRegex(ValueError, 'shared'):
            projects.save(self.target, before['revision'], document)
        self.assertEqual(projects.read(self.target)['revision'], before['revision'])

    def test_native_operations_never_hold_store_lock_while_waiting_for_render_lock(self):
        self.registered()
        sequence_folder = str(Path(projects.nodes.sequences_root()) / 'native-study')
        sequence_lock = projects.nodes.sequence_lock
        real_sequence = sequence_lock(sequence_folder)
        attempted = threading.Event()

        class ObservedLock:
            def __init__(self, folder):
                self.lock = sequence_lock(folder)

            def __enter__(self):
                attempted.set()
                return self.lock.__enter__()

            def __exit__(self, *args):
                return self.lock.__exit__(*args)

        def make_operations():
            current = projects.read(self.target)
            rev = current['revision']
            doc = json.loads(current['document_json'])
            return [
                lambda rev=rev, doc=doc: projects.save(self.target, rev, doc),
                lambda rev=rev: projects.register(self.target, self.ui, self.api, rev),
            ]

        for idx in range(2):
            operation = make_operations()[idx]
            errors = []
            def run():
                try:
                    operation()
                except Exception as error:
                    errors.append(error)
            attempted.clear()
            real_sequence.acquire_write()
            with mock.patch.object(projects.nodes, 'sequence_lock', side_effect=ObservedLock) as observed:
                worker = threading.Thread(target=run, daemon=True)
                worker.start()
                try:
                    self.assertTrue(attempted.wait(2), 'operation must reach the render lock')
                    observed.assert_called_once_with(sequence_folder)
                    acquired = project_store.LOCK.acquire(blocking=False)
                    if acquired:
                        project_store.LOCK.release()
                    self.assertTrue(acquired, 'render completion must be able to take project_store.LOCK')
                finally:
                    real_sequence.release_write()
                    worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])

    def test_video_context_verifies_timed_text_audio_against_real_preparation(self):
        from h3_continuity import timed_text, timeline_prepare
        root = Path(self.directory.name) / 'input'
        root.mkdir()
        audio = root / 'recording.wav'
        audio.write_bytes(b'original recording bytes')
        checksum = hashlib.sha256(audio.read_bytes()).hexdigest()
        mock.patch('folder_paths.get_directory_by_type', return_value=str(root)).start()
        for file_backed in (False, True):
            with self.subTest(file_backed=file_backed):
                pid = f'audio-{file_backed}'
                self.ui, self.api = fixture(pid)
                self.target = dict(kind='native', project_id=pid, timeline_node='2')
                line = json.loads(self.api['2']['inputs']['timeline'])
                text = timed_text.import_whisper([dict(start=0, end=.2, text=' exact words')], 'words.json', 'b' * 64)
                text['audio_sha256'] = checksum
                line['timed_text'] = text
                if file_backed:
                    line['audio_clips'] = [dict(slot='audio1', start=0, source_start=0, duration=1,
                                                file=dict(filename=audio.name, subfolder='', type='input'))]
                else:
                    self.api['audio'] = dict(class_type='LoadAudio', inputs={'audio': audio.name})
                    self.api['2']['inputs']['audios.audio1'] = ['audio', 0]
                self.api['2']['inputs']['timeline'] = json.dumps(line)
                tl_idx = next(i for i, p in enumerate(self.ui['nodes'][0]['inputs']) if p['name'] == 'timeline')
                self.ui['nodes'][0]['widgets_values'][tl_idx] = json.dumps(line)
                view = self.registered()
                context = projects.context(self.target, view['revision'], 'video_plan')
                self.assertEqual(context['assets'][0]['sha256'], checksum)
                prepared = timeline_prepare.prepare(dict(version=1, name=context['name'], timeline=context['timeline'],
                    settings=context['settings'], workflow=dict(api=context['workflow']['api'], timeline_node='2'), assets=context['assets']))
                self.assertTrue(prepared['ok'], prepared)
                bad = copy.deepcopy(context['assets'])
                bad[0]['sha256'] = 'c' * 64
                rejected = timeline_prepare.prepare(dict(version=1, name=context['name'], timeline=context['timeline'],
                    settings=context['settings'], workflow=dict(api=context['workflow']['api'], timeline_node='2'), assets=bad))
                self.assertFalse(rejected['ok'])

    def test_pin_target_audio_round_trips_in_native_and_managed_contracts(self):
        from h3_continuity.timeline_api import contracts
        before = self.registered()
        document = json.loads(before['document_json'])
        self.assertIn('pin_target_audio', document['settings'])
        self.assertFalse(document['settings']['pin_target_audio'])
        self.assertNotIn('2/H3C_Timeline/pin_target_audio', document['extra_widgets'])
        document['settings']['pin_target_audio'] = True
        after = projects.save(self.target, before['revision'], document)
        self.assertTrue(json.loads(after['document_json'])['settings']['pin_target_audio'])
        context = projects.context(self.target, after['revision'], 'video')
        self.assertTrue(context['settings']['pin_target_audio'])
        self.assertTrue(context['workflow']['api']['2']['inputs']['pin_target_audio'])

        from h3_continuity import timeline_prepare
        prepared = timeline_prepare.prepare(dict(
            version=1,
            name=context['name'],
            timeline=context['timeline'],
            settings=context['settings'],
            workflow=dict(api=context['workflow']['api'], timeline_node='2'),
        ))
        self.assertTrue(prepared['ok'], prepared)
        self.assertTrue(prepared['settings']['pin_target_audio'])
        self.assertTrue(prepared['workflow']['api']['2']['inputs']['pin_target_audio'])

        base_body = {
            'name': 'Pin Audio Study',
            'profile': 'native-turbo4',
            'timeline': {'version': 1, 'boxes': [{'id': 'a', 'frames': 22, 'prompt': 'Scene'}]},
            'settings': {'pin_target_audio': True},
        }
        validated = contracts.validate('project_create', base_body)
        self.assertTrue(validated['settings']['pin_target_audio'])
        contracts.validate('project_create', {**base_body, 'settings': {'pin_target_audio': False}})
        contracts.validate('project_create', {**base_body, 'settings': {}})
        with self.assertRaises(contracts.APIError):
            contracts.validate('project_create', {**base_body, 'settings': {'pin_target_audio': 'yes'}})

    def test_read_includes_lightweight_checkpoints_summary(self):
        before = self.registered()
        self.assertEqual(before['checkpoints'], [])
        line = json.loads(before['document_json'])['timeline']
        saved_cp = project_store.save_checkpoint('proj-a', 'Before act two', timeline=line, sequence='native-study')
        after = projects.read(self.target)
        self.assertEqual(len(after['checkpoints']), 1)
        summary = after['checkpoints'][0]
        self.assertEqual(set(summary.keys()), {'id', 'name', 'created', 'sequence', 'boxes'})
        self.assertEqual(summary['id'], saved_cp['id'])
        self.assertEqual(summary['name'], 'Before act two')
        self.assertEqual(summary['sequence'], 'native-study')
        self.assertEqual(summary['boxes'], 1)
        self.assertNotIn('active_takes', summary)

    def test_save_surfaces_prompt_warnings_for_structured_box_and_layer_and_omits_when_clean(self):
        from h3_continuity import prompt_spec

        before = self.registered()
        document = json.loads(before['document_json'])
        # Clean structured box using shared_prompt subject + bible.style.look screen-FX allowance
        document['timeline']['prompt'] = '<Subject 1> is Nadia in a dark coat.'
        document['timeline']['bible'] = {'entities': [], 'style': {'look': '35mm film aesthetic'}}
        clean_spec = prompt_spec.create_empty_prompt_spec(advanced=True)
        clean_spec['style'] = '35mm film natural lighting'
        clean_spec['shots'][0]['action_chain']['primary_action'] = '<Subject 1> opens the iron gate'
        document['timeline']['boxes'][0]['prompt_spec'] = clean_spec

        clean_saved = projects.save(self.target, before['revision'], document)
        self.assertNotIn('prompt_warnings', clean_saved)

        # Introduce non_camera_field_camera_leak on box and summary_camera_leak on layer
        leaky_doc = json.loads(clean_saved['document_json'])
        leaky_doc['timeline']['requires'] = list(set(leaky_doc['timeline'].get('requires') or []) | {'video-layers-1'})
        leaky_doc['timeline']['boxes'][0]['prompt_spec']['shots'][0]['lighting']['atmosphere'] = 'Rain turns streetlights into heavy bokeh'
        layer_spec = prompt_spec.create_empty_prompt_spec(advanced=False)
        layer_spec['summary'] = 'A low-angle dolly zoom follows <Subject 1>.'
        layer_spec['shots'][0]['action_chain']['primary_action'] = '<Subject 1> crosses the courtyard'
        leaky_doc['timeline']['boxes'][0]['layers'] = [{
            'id': 'lyr1',
            'prompt': '',
            'prompt_spec': layer_spec,
        }]
        leaky_doc['timeline']['boxes'][0]['switch'] = {
            'cuts': [{'at': 11, 'to': 'lyr1'}],
            'fade': 0,
            'sound': 'screen',
        }

        leaky_saved = projects.save(self.target, clean_saved['revision'], leaky_doc)
        self.assertIn('prompt_warnings', leaky_saved)
        warnings = leaky_saved['prompt_warnings']
        box_warn = next((w for w in warnings if w.get('box_id') == 'a' and 'layer_id' not in w and w['code'] == 'non_camera_field_camera_leak'), None)
        layer_warn = next((w for w in warnings if w.get('box_id') == 'a' and w.get('layer_id') == 'lyr1' and w['code'] == 'summary_camera_leak'), None)
        self.assertIsNotNone(box_warn, warnings)
        self.assertEqual(set(box_warn.keys()), {'box_id', 'code', 'severity', 'shot', 'path', 'message'})
        self.assertEqual(box_warn['shot'], 1)
        self.assertEqual(box_warn['path'], 'shots[0].lighting.atmosphere')
        self.assertIsNotNone(layer_warn, warnings)
        self.assertEqual(set(layer_warn.keys()), {'box_id', 'layer_id', 'code', 'severity', 'shot', 'path', 'message'})
        self.assertIsNone(layer_warn['shot'])
        self.assertEqual(layer_warn['path'], 'summary')

    def test_list_projects_uses_single_connection_and_matches_read_across_mixed_projects(self):
        from h3_continuity import studio_db

        # 1. Single-node execution-ready project with checkpoint
        ui_a, api_a = fixture('proj-01-ready')
        line_a = json.loads(api_a['2']['inputs']['timeline'])
        projects.register({'kind': 'native', 'project_id': 'proj-01-ready', 'timeline_node': '2'}, ui_a, api_a)
        project_store.save_checkpoint('proj-01-ready', 'v1', timeline=line_a, sequence='native-study')

        # 2. Multi-node project with unsorted numeric node IDs ('2' and '10') + an attached node ('5')
        ui_m, api_m = fixture('proj-02-multi')
        node_10 = copy.deepcopy(ui_m['nodes'][0])
        node_10['id'] = 10
        node_5 = copy.deepcopy(ui_m['nodes'][0])
        node_5['id'] = 5
        node_5['properties'] = {'h3c_project': {'mode': 'attached', 'id': 'managed-5'}}
        ui_m['nodes'] = [ui_m['nodes'][0], node_10, node_5]
        api_m['10'] = copy.deepcopy(api_m['2'])
        project_store.save_current(
            'proj-02-multi',
            title='Multi Node',
            sequence='multi-seq',
            timeline=json.loads(api_m['2']['inputs']['timeline']),
        )
        project_store.save_workflow_snapshot('proj-02-multi', ui_m, api_m)

        # 3. Snapshotless project
        project_store.save_current(
            'proj-03-nosnap',
            title='No Snapshot',
            sequence='nosnap-seq',
            timeline={'version': 1, 'prompt': '', 'boxes': [{'id': 'b1', 'frames': 22, 'prompt': 'Hi', 'seed': 1}]},
        )

        # 4. Managed api_ sequence project (must be skipped silently)
        project_store.save_current(
            'proj-04-managed',
            title='Managed API',
            sequence='api_managed_seq',
            timeline={'version': 1, 'prompt': '', 'boxes': []},
        )

        # 5. Malformed workflow snapshot project (must be skipped with warning)
        project_store.save_current(
            'proj-05-malformed',
            title='Malformed',
            sequence='malformed-seq',
            timeline={'version': 1, 'prompt': '', 'boxes': []},
        )
        project_store.save_workflow_snapshot('proj-05-malformed', {'nodes': [], 'links': []}, None)

        connect_calls = []
        orig_connect = studio_db.connect

        def counting_connect(*args, **kwargs):
            connect_calls.append(1)
            return orig_connect(*args, **kwargs)

        with mock.patch.object(studio_db, 'connect', side_effect=counting_connect), \
             mock.patch.object(projects, 'read', side_effect=AssertionError('list_projects must not call read()')):
            page1 = projects.list_projects(cursor=None, limit=2)
            page2 = projects.list_projects(cursor=page1['next_cursor'], limit=2)

        # Exactly 1 connection per list_projects call
        self.assertEqual(len(connect_calls), 2)
        self.assertEqual(page1['next_cursor'], projects._encode_cursor('proj-02-multi', '10'))
        self.assertIsNone(page2['next_cursor'])

        combined = page1['projects'] + page2['projects']
        ordered_keys = [(row['target']['project_id'], row['target']['timeline_node']) for row in combined]
        self.assertEqual(
            ordered_keys,
            [
                ('proj-01-ready', '2'),
                ('proj-02-multi', '10'),
                ('proj-02-multi', '2'),
                ('proj-03-nosnap', '1'),
            ],
        )

        # Verify 100% parity with read() for every listed item
        for row in combined:
            view = projects.read(row['target'])
            self.assertEqual(row['revision'], view['revision'])
            self.assertEqual(row['execution_ready'], view['execution_ready'])

        self.assertEqual(combined[0]['checkpoints'], 1)
        self.assertEqual(combined[0]['boxes'], 1)
        self.assertFalse(combined[3]['execution_ready'])
        self.assertEqual(combined[3]['revision']['snapshot'], 0)

    def test_list_projects_stops_early_after_page_and_skips_json_for_snapshotless(self):
        for i in range(15):
            pid = f'proj-{i:03d}'
            ui, api = fixture(pid)
            line = json.loads(api['2']['inputs']['timeline'])
            ui['nodes'][0]['widgets_values'][0] = f'seq-{i}'
            api['2']['inputs']['name'] = f'seq-{i}'
            project_store.save_current(pid, title=f'P{i}', sequence=f'seq-{i}', timeline=line)
            project_store.save_workflow_snapshot(pid, ui, api, extra={'timeline_node': '2'})

        exec_calls = []
        orig_execution = projects._execution

        def counting_execution(*args, **kwargs):
            exec_calls.append(1)
            return orig_execution(*args, **kwargs)

        with mock.patch.object(projects, '_execution', side_effect=counting_execution):
            page = projects.list_projects(cursor=None, limit=4)

        self.assertEqual(len(page['projects']), 4)
        self.assertEqual(page['next_cursor'], projects._encode_cursor('proj-003', '2'))
        # Early pagination stops at offset + limit + 1 = 5 evaluations instead of all 15
        self.assertEqual(len(exec_calls), 5)

        # Snapshotless projects should not invoke json.loads at all
        with tempfile.TemporaryDirectory() as other_dir:
            other_root = Path(other_dir)
            with mock.patch('folder_paths.get_system_user_directory', side_effect=lambda name='system': str(other_root / name)):
                for i in range(3):
                    project_store.save_current(
                        f'snapless-{i}',
                        title=f'Snapless {i}',
                        sequence=f'snapless_seq_{i}',
                        timeline={'version': 1, 'prompt': '', 'boxes': []},
                    )
                with mock.patch.object(projects.json, 'loads', side_effect=AssertionError('json.loads must not run for snapshotless projects')):
                    res = projects.list_projects(cursor=None, limit=10)
                self.assertEqual(len(res['projects']), 3)
                self.assertIsNone(res['next_cursor'])

    def test_list_projects_does_not_hold_project_store_lock_during_evaluation(self):
        self.registered()
        entered_eval = threading.Event()
        allow_finish = threading.Event()
        save_completed = threading.Event()
        errors = []

        orig_execution = projects._execution

        def blocking_execution(*args, **kwargs):
            entered_eval.set()
            if not allow_finish.wait(timeout=3.0):
                raise TimeoutError('Timed out waiting for concurrent save_current')
            return orig_execution(*args, **kwargs)

        def run_list():
            try:
                with mock.patch.object(projects, '_execution', side_effect=blocking_execution):
                    projects.list_projects(cursor=None, limit=10)
            except BaseException as exc:
                errors.append(exc)

        worker = threading.Thread(target=run_list)
        worker.start()
        self.assertTrue(entered_eval.wait(timeout=3.0), 'list_projects did not reach _execution')

        # While list_projects is paused inside _execution, save_current (which acquires project_store.LOCK)
        # must succeed immediately without blocking on list_projects.
        def run_save():
            try:
                project_store.save_current(
                    'proj-concurrent',
                    title='Concurrent Save',
                    sequence='concurrent_seq',
                    timeline={'version': 1, 'prompt': '', 'boxes': []},
                )
                save_completed.set()
            except BaseException as exc:
                errors.append(exc)

        saver = threading.Thread(target=run_save)
        saver.start()
        self.assertTrue(save_completed.wait(timeout=2.0), 'save_current blocked on project_store.LOCK during list_projects')
        allow_finish.set()
        worker.join(timeout=3.0)
        saver.join(timeout=3.0)
        self.assertEqual(errors, [])

    def test_context_video_plan_does_not_hold_global_locks_during_audio_hash_or_status_scan(self):
        from h3_continuity import timeline_node
        reg = self.registered()
        rev = reg['revision']

        # projects.context must never acquire nodes.SEQUENCE_LOCK: it should complete
        # while another thread holds SEQUENCE_LOCK across all operation modes.
        seq_held = threading.Event()
        release_seq = threading.Event()
        holder_errors = []

        def hold_sequence_lock():
            try:
                with projects.nodes.SEQUENCE_LOCK:
                    seq_held.set()
                    if not release_seq.wait(timeout=5.0):
                        raise TimeoutError('Timed out waiting to release SEQUENCE_LOCK')
            except BaseException as exc:
                holder_errors.append(exc)

        holder = threading.Thread(target=hold_sequence_lock, daemon=True)
        holder.start()
        try:
            self.assertTrue(seq_held.wait(timeout=2.0), 'holder thread did not acquire SEQUENCE_LOCK')
            for op in ('saved', 'domain', 'video', 'video_plan'):
                with self.subTest(while_sequence_locked=op):
                    ctx = projects.context(self.target, rev, op)
                    self.assertEqual(ctx['revision'], rev)
                    self.assertEqual(ctx['project_id'], 'proj-a')
                    if op == 'video_plan':
                        self.assertIn('assets', ctx)
                        self.assertIn('native_status', ctx)
        finally:
            release_seq.set()
            holder.join(timeout=3.0)
        self.assertEqual(holder_errors, [])

        # While projects.context(..., 'video_plan') is paused inside _text_audio_assets or
        # timeline_node.request_status, concurrent project_store.save_current and
        # nodes.SEQUENCE_LOCK acquisitions must succeed immediately without blocking.
        orig_text_audio_assets = projects._text_audio_assets
        orig_request_status = timeline_node.request_status

        for phase in ('_text_audio_assets', 'request_status'):
            with self.subTest(phase=phase):
                entered_phase = threading.Event()
                allow_finish = threading.Event()
                save_completed = threading.Event()
                seq_acquired = threading.Event()
                errors = []
                context_result = []

                def make_blocking(orig):
                    def blocking(*args, **kwargs):
                        entered_phase.set()
                        if not allow_finish.wait(timeout=3.0):
                            raise TimeoutError(f'Timed out waiting inside {phase}')
                        return orig(*args, **kwargs)
                    return blocking

                def run_context():
                    try:
                        if phase == '_text_audio_assets':
                            patcher = mock.patch.object(projects, '_text_audio_assets', side_effect=make_blocking(orig_text_audio_assets))
                        else:
                            patcher = mock.patch.object(timeline_node, 'request_status', side_effect=make_blocking(orig_request_status))
                        with patcher:
                            context_result.append(projects.context(self.target, rev, 'video_plan'))
                    except BaseException as exc:
                        errors.append(exc)

                worker = threading.Thread(target=run_context, daemon=True)
                worker.start()
                self.assertTrue(entered_phase.wait(timeout=3.0), f'projects.context did not reach {phase}')

                def run_save():
                    try:
                        project_store.save_current(
                            f'proj-concurrent-{phase}',
                            title='Concurrent Save',
                            sequence=f'concurrent_seq_{phase}',
                            timeline={'version': 1, 'prompt': '', 'boxes': []},
                        )
                        save_completed.set()
                    except BaseException as exc:
                        errors.append(exc)

                def run_seq_lock():
                    try:
                        with projects.nodes.SEQUENCE_LOCK:
                            seq_acquired.set()
                    except BaseException as exc:
                        errors.append(exc)

                saver = threading.Thread(target=run_save, daemon=True)
                seq_probe = threading.Thread(target=run_seq_lock, daemon=True)
                saver.start()
                seq_probe.start()
                try:
                    self.assertTrue(
                        save_completed.wait(timeout=2.0),
                        f'project_store.save_current blocked on project_store.LOCK during {phase}',
                    )
                    self.assertTrue(
                        seq_acquired.wait(timeout=2.0),
                        f'nodes.SEQUENCE_LOCK acquisition blocked during {phase}',
                    )
                finally:
                    allow_finish.set()
                    worker.join(timeout=3.0)
                    saver.join(timeout=3.0)
                    seq_probe.join(timeout=3.0)

                self.assertFalse(worker.is_alive())
                self.assertEqual(errors, [])
                self.assertEqual(len(context_result), 1)
                self.assertIn('assets', context_result[0])
                self.assertIn('native_status', context_result[0])

    def test_list_projects_zero_deepcopy_and_bounded_sqlite_fetches_on_200_projects(self):
        for i in range(200):
            pid = f'proj-{i:04d}'
            ui, api = fixture(pid)
            line = json.loads(api['2']['inputs']['timeline'])
            ui['nodes'][0]['widgets_values'][0] = f'seq_{i:04d}'
            api['2']['inputs']['name'] = f'seq_{i:04d}'
            project_store.save_current(pid, title=f'Project {i:04d}', sequence=f'seq_{i:04d}', timeline=line)
            project_store.save_workflow_snapshot(pid, ui, api, extra={'timeline_node': '2'})

        def run_instrumented(cursor, limit=50):
            deepcopy_calls = 0
            orig_deepcopy = copy.deepcopy

            def counting_deepcopy(*args, **kwargs):
                nonlocal deepcopy_calls
                deepcopy_calls += 1
                return orig_deepcopy(*args, **kwargs)

            fetched_rows = 0
            orig_fetch = projects._fetch_saved_project_rows

            def counting_fetch(*args, **kwargs):
                nonlocal fetched_rows
                rows = orig_fetch(*args, **kwargs)
                fetched_rows += len(rows)
                return rows

            with mock.patch.object(copy, 'deepcopy', side_effect=counting_deepcopy), \
                 mock.patch.object(projects, '_fetch_saved_project_rows', side_effect=counting_fetch):
                res = projects.list_projects(cursor=cursor, limit=limit)
            return res, deepcopy_calls, fetched_rows

        page1, dc1, rows1 = run_instrumented(cursor=None, limit=50)
        page2, dc2, rows2 = run_instrumented(cursor=page1['next_cursor'], limit=50)
        page3, dc3, rows3 = run_instrumented(cursor=page2['next_cursor'], limit=50)

        self.assertEqual(dc1, 0, 'Page 1 list_projects must not call copy.deepcopy')
        self.assertEqual(dc2, 0, 'Page 2 list_projects must not call copy.deepcopy')
        self.assertEqual(dc3, 0, 'Page 3 list_projects must not call copy.deepcopy')

        self.assertLessEqual(rows1, 52, f'Page 1 fetched {rows1} SQLite rows; expected bounded window')
        self.assertLessEqual(rows2, 52, f'Page 2 fetched {rows2} SQLite rows; expected bounded window')
        self.assertLessEqual(rows3, 52, f'Page 3 fetched {rows3} SQLite rows; expected bounded window')

        self.assertEqual([r['target']['project_id'] for r in page1['projects']], [f'proj-{i:04d}' for i in range(0, 50)])
        self.assertEqual([r['target']['project_id'] for r in page2['projects']], [f'proj-{i:04d}' for i in range(50, 100)])
        self.assertEqual([r['target']['project_id'] for r in page3['projects']], [f'proj-{i:04d}' for i in range(100, 150)])
        self.assertEqual(page1['next_cursor'], projects._encode_cursor('proj-0049', '2'))
        self.assertEqual(page2['next_cursor'], projects._encode_cursor('proj-0099', '2'))
        self.assertEqual(page3['next_cursor'], projects._encode_cursor('proj-0149', '2'))

    def test_list_projects_keyset_multi_timeline_and_legacy_numeric_cursors(self):
        # Multi-timeline project with 3 valid nodes ('10', '2', '30') and 1 attached ('5')
        ui_m, api_m = fixture('proj-a')
        for nid in (10, 30, 5):
            node = copy.deepcopy(ui_m['nodes'][0])
            node['id'] = nid
            if nid == 5:
                node['properties'] = {'h3c_project': {'mode': 'attached', 'id': 'managed-5'}}
            ui_m['nodes'].append(node)
            api_m[str(nid)] = copy.deepcopy(api_m['2'])
        project_store.save_current('proj-a', title='Multi A', sequence='seq_a', timeline=json.loads(api_m['2']['inputs']['timeline']))
        project_store.save_workflow_snapshot('proj-a', ui_m, api_m)

        project_store.save_current('proj-b', title='Snapless B', sequence='seq_b', timeline={'version': 1, 'prompt': '', 'boxes': []})

        # Paginate with limit=1 across every boundary using keyset cursors
        collected = []
        cursor = None
        for _ in range(10):
            page = projects.list_projects(cursor=cursor, limit=1)
            collected.extend((r['target']['project_id'], r['target']['timeline_node']) for r in page['projects'])
            cursor = page['next_cursor']
            if cursor is None:
                break
        self.assertIsNone(cursor)
        self.assertEqual(collected, [('proj-a', '10'), ('proj-a', '2'), ('proj-a', '30'), ('proj-b', '1')])

        # Backward compatibility with legacy numeric offset cursors
        legacy_0 = projects.list_projects(cursor='0', limit=2)
        legacy_2 = projects.list_projects(cursor='2', limit=2)
        self.assertEqual([(r['target']['project_id'], r['target']['timeline_node']) for r in legacy_0['projects']], [('proj-a', '10'), ('proj-a', '2')])
        self.assertEqual(legacy_0['next_cursor'], projects._encode_cursor('proj-a', '2'))
        self.assertEqual([(r['target']['project_id'], r['target']['timeline_node']) for r in legacy_2['projects']], [('proj-a', '30'), ('proj-b', '1')])
        self.assertIsNone(legacy_2['next_cursor'])

        # Invalid cursors are rejected cleanly
        valid_cursor = projects._encode_cursor('proj-a', '10')
        tampered_cursor = valid_cursor[:7] + '!!!@@@' + valid_cursor[7:] + '$%^'
        for bad in (
            '-1',
            -1,
            'not-a-cursor',
            'k1_',
            'k1_!!!',
            tampered_cursor,
            valid_cursor + '=',
            'k1_' + 'A' * 1024,
            '1' * 1025,
            1.9,
            0.0,
            '1_0',
            '+1',
            ' 1',
            '1 ',
            '²',
            True,
            False,
        ):
            with self.subTest(bad_cursor=bad), self.assertRaises(projects.APIError) as ctx:
                projects.list_projects(cursor=bad, limit=2)
            self.assertEqual(ctx.exception.code, 'invalid_request')

        # Valid non-negative int cursors remain supported
        self.assertEqual(
            [(r['target']['project_id'], r['target']['timeline_node']) for r in projects.list_projects(cursor=2, limit=2)['projects']],
            [('proj-a', '30'), ('proj-b', '1')],
        )

    def test_list_projects_handles_unhashable_links_and_malformed_ui_per_project(self):
        # 1. Unhashable link ID in links list and unhashable link pointer on widget port
        ui_unhashable, api_unhashable = fixture('p01-unhashable')
        ui_unhashable['links'] = [[['bad-link-id'], 99, 0, 2, 0, 'INT']]
        ui_unhashable['nodes'][0]['inputs'][0]['link'] = {'nested': 'pointer'}
        project_store.save_current(
            'p01-unhashable',
            title='Unhashable Link',
            sequence='seq_p01',
            timeline=json.loads(api_unhashable['2']['inputs']['timeline']),
        )
        project_store.save_workflow_snapshot('p01-unhashable', ui_unhashable, api_unhashable, extra={'timeline_node': '2'})

        # 2. Malformed UI structure that fails _prepare_ui_readiness_context (e.g. non-list inputs on timeline node)
        ui_malformed, api_malformed = fixture('p02-malformed')
        ui_malformed['nodes'][0]['inputs'] = None
        project_store.save_current(
            'p02-malformed',
            title='Malformed UI',
            sequence='seq_p02',
            timeline=json.loads(api_malformed['2']['inputs']['timeline']),
        )
        project_store.save_workflow_snapshot('p02-malformed', ui_malformed, api_malformed, extra={'timeline_node': '2'})

        # 3. Valid project after malformed ones should still be returned cleanly
        ui_valid, api_valid = fixture('p03-valid')
        projects.register({'kind': 'native', 'project_id': 'p03-valid', 'timeline_node': '2'}, ui_valid, api_valid)

        listed = projects.list_projects(cursor=None, limit=50)['projects']
        ids = [row['target']['project_id'] for row in listed]
        self.assertEqual(ids, ['p01-unhashable', 'p03-valid'])

    def test_list_projects_execution_ready_equivalence_across_workflow_variants(self):
        # 1. Single-node execution-ready
        ui1, api1 = fixture('p01-single')
        projects.register({'kind': 'native', 'project_id': 'p01-single', 'timeline_node': '2'}, ui1, api1)

        # 2. Multi-node (H3C_Timeline x2 + H3C_Story)
        ui2, api2 = fixture('p02-multi')
        node_10 = copy.deepcopy(ui2['nodes'][0])
        node_10['id'] = 10
        story_node = {
            'id': 3,
            'type': 'H3C_Story',
            'inputs': [{'name': 'state', 'widget': {'name': 'state'}}],
            'widgets_values': ['{}'],
        }
        ui2['nodes'].extend([node_10, story_node])
        api2['10'] = copy.deepcopy(api2['2'])
        api2['3'] = {'class_type': 'H3C_Story', 'inputs': {'state': '{}'}}
        project_store.save_current('p02-multi', title='Multi', sequence='seq_p02', timeline=json.loads(api2['2']['inputs']['timeline']))
        project_store.save_workflow_snapshot('p02-multi', ui2, api2)

        # 3. Primitive-linked (ready)
        self.ui, self.api = fixture('p03-prim')
        self.target = {'kind': 'native', 'project_id': 'p03-prim', 'timeline_node': '2'}
        self.linked('width', 768, 'PrimitiveInt')
        self.registered()

        # 4. Computed-linked after edit (not ready)
        self.ui, self.api = fixture('p04-computed')
        self.target = {'kind': 'native', 'project_id': 'p04-computed', 'timeline_node': '2'}
        self.linked('width', 768, 'SomeComputedWidth')
        before_comp = self.registered()
        doc_comp = json.loads(before_comp['document_json'])
        doc_comp['settings']['width'] = 1024
        projects.save(self.target, before_comp['revision'], doc_comp)

        # 5. Subgraph workflow (not ready)
        ui5, api5 = fixture('p05-subgraph')
        ui5['definitions'] = {'subgraphs': [{'id': 'sub-1', 'nodes': [], 'links': []}]}
        project_store.save_current('p05-subgraph', title='Subgraph', sequence='seq_p05', timeline=json.loads(api5['2']['inputs']['timeline']))
        project_store.save_workflow_snapshot('p05-subgraph', ui5, api5, extra={'timeline_node': '2'})

        # 6. Attached workflow (skipped silently)
        ui6, api6 = fixture('p06-attached')
        ui6['nodes'][0]['properties'] = {'h3c_project': {'mode': 'attached', 'id': 'managed-6'}}
        project_store.save_current('p06-attached', title='Attached', sequence='seq_p06', timeline=json.loads(api6['2']['inputs']['timeline']))
        project_store.save_workflow_snapshot('p06-attached', ui6, api6, extra={'timeline_node': '2'})

        # 7. Snapshotless workflow (not ready)
        project_store.save_current('p07-nosnap', title='NoSnap', sequence='seq_p07', timeline={'version': 1, 'prompt': '', 'boxes': []})

        listed = projects.list_projects(cursor=None, limit=50)['projects']
        keys = [(r['target']['project_id'], r['target']['timeline_node']) for r in listed]
        self.assertEqual(
            keys,
            [
                ('p01-single', '2'),
                ('p02-multi', '10'),
                ('p02-multi', '2'),
                ('p03-prim', '2'),
                ('p04-computed', '2'),
                ('p05-subgraph', '2'),
                ('p07-nosnap', '1'),
            ],
        )
        expected_ready = {
            ('p01-single', '2'): True,
            ('p02-multi', '10'): True,
            ('p02-multi', '2'): True,
            ('p03-prim', '2'): True,
            ('p04-computed', '2'): False,
            ('p05-subgraph', '2'): False,
            ('p07-nosnap', '1'): False,
        }
        for row in listed:
            key = (row['target']['project_id'], row['target']['timeline_node'])
            view = projects.read(row['target'])
            self.assertEqual(row['execution_ready'], expected_ready[key], key)
            self.assertEqual(row['execution_ready'], view['execution_ready'], key)
            self.assertEqual(row['revision'], view['revision'], key)

        # Verify _summarize_target does not mutate workflow_ui or workflow_api in place
        snap = project_store.load_workflow_snapshot('p03-prim')
        snap_before = json.dumps(snap, sort_keys=True)
        current = {'sequence': 'renamed_in_memory', 'timeline_json': '{"version":1,"boxes":[]}', 'revision': 99}
        projects._summarize_target({'kind': 'native', 'project_id': 'p03-prim', 'timeline_node': '2'}, 99, 'renamed_in_memory', snap, current)
        self.assertEqual(json.dumps(snap, sort_keys=True), snap_before)


if __name__ == '__main__':
    unittest.main()
