import copy
import json
import tempfile
import unittest
from pathlib import Path

from h3c_mcp.tools import StudioTools, Target, TimelineOperation
from h3c_mcp.transport import StudioClient, StudioError
from tests.support import FixtureStudio


class TimelineEditTest(unittest.TestCase):
    def setUp(self):
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.client = StudioClient(self.host.url, roots=[Path(self.temp.name)])
        self.addCleanup(self.client.close)
        self.tools = StudioTools(self.client, None, Path(self.temp.name))
        self.target = Target(kind='native', project_id='p1', timeline_node='2')
        self.rev = {'project': 1, 'snapshot': 1}
        self.doc = {
            'title': 'Rain',
            'sequence': 'rain_seq',
            'settings': {'width': 768, 'height': 448},
            'timeline': {
                'version': 1,
                'opaque_meta': {'keep': True},
                'boxes': [
                    {'id': 'b1', 'frames': 90, 'seed': 18446744073709551615, 'prompt': 'Opening'},
                ],
                'bridges': [],
            },
            'extra_widgets': {},
        }
        self.host.routes[('POST', '/h3c/agent/projects/read')] = lambda r: (200, {
            'target': self.target.wire(),
            'revision': copy.deepcopy(self.rev),
            'document_json': json.dumps(self.doc),
        })

        def save(request):
            body = json.loads(request['body'])
            if body['expected_revision'] != self.rev:
                return 409, {'error': {'code': 'revision_conflict', 'message': 'Stale revision'}}
            self.doc = body['document']
            self.rev['project'] += 1
            return 200, {
                'target': self.target.wire(),
                'revision': copy.deepcopy(self.rev),
                'document_json': json.dumps(self.doc),
            }

        self.host.routes[('POST', '/h3c/agent/projects/save')] = save

    def test_all_16_nle_operations_preserve_uint64_and_opaque_fields(self):
        ops = [
            TimelineOperation(op='set_settings', settings={'pin_target_audio': True, 'context_frames': 90}),
            TimelineOperation(op='upsert_box', box_id='b2', seed='18446744073709551614', box={'frames': 68, 'prompt': 'Second'}),
            TimelineOperation(op='trim_box', box_id='b1', trim_in=5, trim_out=85),
            TimelineOperation(op='split_box', box_id='b1', new_box_id='b1_right', frame=40, source_take='2026-11-08T10:00:00'),
            TimelineOperation(op='freeze_frame', box_id='b2', freeze={'source_take': '2026-11-08T10:00:00', 'source_frame': 10, 'frames': 24}),
            TimelineOperation(op='add_patch', box_id='b1', patch={'id': 'p1', 'kind': 'ai_chunk', 'in_frame': 0, 'out_frame': 17, 'seed': '18446744073709551613'}),
            TimelineOperation(op='update_patch', box_id='b1', patch_id='p1', patch={'prompt': 'Fix hand'}),
            TimelineOperation(op='add_marker', marker={'id': 'm1', 'frame': 12, 'label': 'Beat 1'}),
            TimelineOperation(op='upsert_layer', box_id='b2', layer_id='l2', seed='18446744073709551612',
                              layer={'prompt': 'Alt angle'}, switch={'cuts': [{'frame': 0, 'layer': 'l2'}]}),
            TimelineOperation(op='upsert_audio_clip', audio_clip={'id': 'ac1', 'slot': 'audio1', 'start': 0, 'duration': 5}),
            TimelineOperation(op='set_scene_map', box_id='b2', scene_map={'backdrop': 'bg.png', 'sprites': []}),
        ]
        res = self.tools.h3_timeline_edit(self.target, {'project': 1, 'snapshot': 1}, ops)
        self.assertEqual(res['revision']['project'], 2)
        self.assertEqual(len(res['applied_operations']), len(ops))

        saved_doc = json.loads(res['document_json'])
        self.assertTrue(saved_doc['settings']['pin_target_audio'])
        self.assertEqual(saved_doc['timeline']['opaque_meta'], {'keep': True})
        self.assertIn('clip-edits-1', saved_doc['timeline']['requires'])
        self.assertIn('video-layers-1', saved_doc['timeline']['requires'])
        self.assertIn('scene-map-1', saved_doc['timeline']['requires'])

        boxes = {b['id']: b for b in saved_doc['timeline']['boxes']}
        self.assertEqual(boxes['b1']['seed'], 18446744073709551615)
        self.assertEqual(boxes['b1']['trim_out'], 45)
        self.assertEqual(boxes['b1_right']['trim_in'], 45)
        self.assertEqual(boxes['b1_right']['trim_out'], 85)
        self.assertEqual(boxes['b2']['seed'], 18446744073709551614)
        self.assertEqual(boxes['b1']['patches'][0]['seed'], 18446744073709551613)
        self.assertEqual(boxes['b1']['patches'][0]['prompt'], 'Fix hand')
        self.assertEqual(boxes['b2']['layers'][0]['seed'], 18446744073709551612)
        self.assertEqual(saved_doc['timeline']['markers'][0]['id'], 'm1')
        self.assertEqual(saved_doc['timeline']['audio_clips'][0]['id'], 'ac1')

        # Now exercise the remaining removal operations.
        cleanup = [
            TimelineOperation(op='remove_patch', box_id='b1', patch_id='p1'),
            TimelineOperation(op='remove_marker', marker_id='m1'),
            TimelineOperation(op='remove_layer', box_id='b2', layer_id='l2'),
            TimelineOperation(op='remove_audio_clip', audio_clip_id='ac1'),
            TimelineOperation(op='set_scene_map', box_id='b2', scene_map=None),
            TimelineOperation(op='delete_box', box_id='b1_right'),
        ]
        res2 = self.tools.h3_timeline_edit(self.target, {'project': 2, 'snapshot': 1}, cleanup)
        saved2 = json.loads(res2['document_json'])
        boxes2 = {b['id']: b for b in saved2['timeline']['boxes']}
        self.assertNotIn('b1_right', boxes2)
        self.assertNotIn('patches', boxes2['b1'])
        self.assertNotIn('layers', boxes2['b2'])
        self.assertNotIn('switch', boxes2['b2'])
        self.assertNotIn('scene_map', boxes2['b2'])
        self.assertEqual(saved2['timeline']['markers'], [])
        self.assertEqual(saved2['timeline']['audio_clips'], [])

    def test_stale_revision_is_rejected_before_saving(self):
        with self.assertRaises(StudioError) as raised:
            self.tools.h3_timeline_edit(
                self.target, {'project': 99, 'snapshot': 1},
                [TimelineOperation(op='set_settings', settings={'width': 1024})],
            )
        self.assertEqual(raised.exception.code, 'revision_conflict')

    def test_upsert_audio_clip_uploaded_auto_allocates_audio4_and_rejects_wired_slots(self):
        file_ref = {'filename': 'song.wav', 'subfolder': 'h3_api/audio', 'type': 'input'}
        # Seed timeline with used audio4..audio6 across different fields so auto-allocation picks audio7.
        self.doc['timeline']['voice_clips'] = [{'slot': 'audio4', 'file': file_ref}]
        self.doc['timeline']['disabled_refs'] = ['audio5']
        self.doc['timeline']['boxes'][0]['prompt'] = 'Hear @audio6.'

        res = self.tools.h3_timeline_edit(
            self.target, {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='upsert_audio_clip', audio_clip={'file': file_ref, 'start': 0, 'source_start': 0, 'duration': 8})],
        )
        saved = json.loads(res['document_json'])
        self.assertEqual(saved['timeline']['audio_clips'][0]['slot'], 'audio7')
        self.assertEqual(res['applied_operations'], ['upsert_audio_clip:audio7'])

        # Attempting to add a NEW uploaded audio clip on wired audio1..3 is rejected.
        for wired in ('audio1', 'audio2', 'audio3'):
            with self.assertRaises(StudioError) as raised:
                self.tools.h3_timeline_edit(
                    self.target, {'project': 2, 'snapshot': 1},
                    [TimelineOperation(op='upsert_audio_clip', audio_clip={'slot': wired, 'file': file_ref, 'start': 0, 'duration': 5})],
                )
            self.assertEqual(raised.exception.code, 'invalid_arguments')
            self.assertIn('@audio4+', str(raised.exception))

        # Updating an existing legacy audio1 clip in place remains allowed.
        self.doc['timeline']['audio_clips'].append({'slot': 'audio1', 'file': file_ref, 'start': 0, 'duration': 5})
        res_legacy = self.tools.h3_timeline_edit(
            self.target, {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='upsert_audio_clip', audio_slot='audio1', audio_clip={'slot': 'audio1', 'file': file_ref, 'start': 1, 'duration': 5})],
        )
        saved_legacy = json.loads(res_legacy['document_json'])
        legacy = next(c for c in saved_legacy['timeline']['audio_clips'] if c['slot'] == 'audio1')
        self.assertEqual(legacy['start'], 1)
