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

    def test_set_loop_and_structural_invariants_linear(self):
        # Single-clip timeline: set_loop defaults to last clip (b1) and omits requires flag.
        res1 = self.tools.h3_timeline_edit(
            self.target, {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='set_loop', loop=True)],
        )
        saved1 = json.loads(res1['document_json'])
        self.assertTrue(saved1['timeline']['boxes'][0]['loop_to_start'])
        self.assertNotIn('requires', saved1['timeline'])
        self.assertEqual(res1['applied_operations'], ['set_loop:b1=on'])

        # Appending a new last clip via upsert_box strips loop_to_start from former last clip b1.
        res2 = self.tools.h3_timeline_edit(
            self.target, {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='upsert_box', box_id='b2', box={'frames': 68, 'prompt': 'Second'})],
        )
        saved2 = json.loads(res2['document_json'])
        self.assertNotIn('loop_to_start', saved2['timeline']['boxes'][0])
        self.assertNotIn('loop_to_start', saved2['timeline']['boxes'][1])

        # Attempting to enable loop on non-last clip b1 (by box_id or box_index) is rejected.
        for bad_op in (
            TimelineOperation(op='set_loop', box_id='b1', loop=True),
            TimelineOperation(op='set_loop', box_index=0, loop=True),
            TimelineOperation(op='upsert_box', box_id='b1', box={'loop_to_start': True}),
        ):
            with self.assertRaises(StudioError) as err:
                self.tools.h3_timeline_edit(self.target, {'project': 3, 'snapshot': 1}, [bad_op])
            self.assertEqual(err.exception.code, 'invalid_arguments')

        # Enable loop on b2 via explicit box_index, then split b2 -> transfers loop_to_start to b2_right.
        res3 = self.tools.h3_timeline_edit(
            self.target, {'project': 3, 'snapshot': 1},
            [
                TimelineOperation(op='set_loop', box_index=1, loop=True),
                TimelineOperation(op='split_box', box_id='b2', new_box_id='b2_right', frame=30, source_take='2026-11-08T10:00:00'),
            ],
        )
        saved3 = json.loads(res3['document_json'])
        by_id3 = {b['id']: b for b in saved3['timeline']['boxes']}
        self.assertNotIn('loop_to_start', by_id3['b1'])
        self.assertNotIn('loop_to_start', by_id3['b2'])
        self.assertTrue(by_id3['b2_right']['loop_to_start'])

        # Deleting looped last clip leaves the new last clip unlooped.
        res4 = self.tools.h3_timeline_edit(
            self.target, {'project': 4, 'snapshot': 1},
            [TimelineOperation(op='delete_box', box_id='b2_right')],
        )
        saved4 = json.loads(res4['document_json'])
        self.assertTrue(all('loop_to_start' not in b for b in saved4['timeline']['boxes']))

        # Enable then disable loop: disabling omits loop_to_start cleanly.
        res5 = self.tools.h3_timeline_edit(
            self.target, {'project': 5, 'snapshot': 1},
            [
                TimelineOperation(op='set_loop', loop=True),
                TimelineOperation(op='set_loop', loop=False),
            ],
        )
        saved5 = json.loads(res5['document_json'])
        self.assertTrue(all('loop_to_start' not in b for b in saved5['timeline']['boxes']))
        self.assertEqual(res5['applied_operations'], ['set_loop:b2=on', 'set_loop:b2=off'])

    def test_set_loop_rejects_disallowed_last_clip_types(self):
        cases = [
            ('imported', {'id': 'imp', 'frames': 48, 'imported': True, 'prompt': ''}),
            ('freeze', {'id': 'frz', 'frames': 24, 'freeze': {'source_take': 't1', 'source_frame': 0, 'frames': 24}, 'prompt': ''}),
            ('layers', {'id': 'stk', 'frames': 68, 'layers': [{'id': 'l2', 'prompt': 'Alt'}], 'switch': {'cuts': []}, 'prompt': 'Main'}),
        ]
        for label, bad_box in cases:
            with self.subTest(kind=label):
                self.doc['timeline']['boxes'] = [
                    {'id': 'b1', 'frames': 90, 'seed': 1, 'prompt': 'Opening'},
                    copy.deepcopy(bad_box),
                ]
                with self.assertRaises(StudioError) as err:
                    self.tools.h3_timeline_edit(
                        self.target, copy.deepcopy(self.rev),
                        [TimelineOperation(op='set_loop', loop=True)],
                    )
                self.assertEqual(err.exception.code, 'invalid_arguments')

    def test_set_loop_tracks_mode_uses_highest_priority_latest_end_and_cleans_on_trim(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'Video 1'},
                {'id': 'v2', 'type': 'video', 'name': 'Video 2'},
            ],
            'boxes': [
                # v2 has higher priority than v1 and ends at 146, even though b_low is last in list!
                {'id': 'a1', 'track': 'v1', 'start': 0, 'frames': 73, 'cut': True, 'prompt': 'A1'},
                {'id': 'top_end', 'track': 'v2', 'start': 73, 'frames': 73, 'cut': True, 'prompt': 'Top end'},
                {'id': 'low_end', 'track': 'v1', 'start': 73, 'frames': 73, 'cut': False, 'prompt': 'Low end'},
            ],
        }
        # Reject enabling loop on lower-priority track clip when v2 also ends at max_end.
        with self.assertRaises(StudioError) as err:
            self.tools.h3_timeline_edit(
                self.target, copy.deepcopy(self.rev),
                [TimelineOperation(op='set_loop', box_id='low_end', loop=True)],
            )
        self.assertEqual(err.exception.code, 'invalid_arguments')

        # Default set_loop targets top_end (highest-priority clip ending at max_end = 146).
        res = self.tools.h3_timeline_edit(
            self.target, copy.deepcopy(self.rev),
            [TimelineOperation(op='set_loop', loop=True)],
        )
        saved = json.loads(res['document_json'])
        by_id = {b['id']: b for b in saved['timeline']['boxes']}
        self.assertTrue(by_id['top_end']['loop_to_start'])
        self.assertEqual(res['applied_operations'], ['set_loop:top_end=on'])

        # Trimming top_end shorter than low_end makes low_end the unique max_end clip -> strips loop_to_start from top_end.
        res2 = self.tools.h3_timeline_edit(
            self.target, copy.deepcopy(self.rev),
            [TimelineOperation(op='trim_box', box_id='top_end', trim_out=50)],
        )
        saved2 = json.loads(res2['document_json'])
        by_id2 = {b['id']: b for b in saved2['timeline']['boxes']}
        self.assertNotIn('loop_to_start', by_id2['top_end'])

    def test_freeze_frame_in_tracks_mode_cleans_loop_flag_when_max_end_changes(self):
        # Setting a longer freeze on another track extends max_end past the looped clip -> strips loop_to_start.
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'Video 1'},
                {'id': 'v2', 'type': 'video', 'name': 'Video 2'},
            ],
            'boxes': [
                {'id': 'a1', 'track': 'v1', 'start': 0, 'frames': 73, 'cut': True, 'prompt': 'A1'},
                {'id': 'loop_end', 'track': 'v2', 'start': 73, 'frames': 73, 'cut': True, 'loop_to_start': True, 'prompt': 'End'},
                {'id': 'other', 'track': 'v1', 'start': 73, 'frames': 48, 'cut': True, 'prompt': 'Other'},
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target, copy.deepcopy(self.rev),
            [TimelineOperation(op='freeze_frame', box_id='other', freeze={'source_take': 't1', 'source_frame': 0, 'frames': 120})],
        )
        saved = json.loads(res['document_json'])
        by_id = {b['id']: b for b in saved['timeline']['boxes']}
        self.assertNotIn('loop_to_start', by_id['loop_end'])

        # Clearing a short freeze on another track lets its full frames extend past the looped clip -> strips loop_to_start.
        self.doc['timeline']['boxes'] = [
            {'id': 'a1', 'track': 'v1', 'start': 0, 'frames': 73, 'cut': True, 'prompt': 'A1'},
            {'id': 'loop_end', 'track': 'v2', 'start': 73, 'frames': 73, 'cut': True, 'loop_to_start': True, 'prompt': 'End'},
            {
                'id': 'other', 'track': 'v1', 'start': 73, 'frames': 120, 'cut': True, 'prompt': 'Other',
                'freeze': {'source_take': 't1', 'source_frame': 0, 'frames': 24},
            },
        ]
        res2 = self.tools.h3_timeline_edit(
            self.target, copy.deepcopy(self.rev),
            [TimelineOperation(op='freeze_frame', box_id='other', freeze=None)],
        )
        saved2 = json.loads(res2['document_json'])
        by_id2 = {b['id']: b for b in saved2['timeline']['boxes']}
        self.assertNotIn('freeze', by_id2['other'])
        self.assertNotIn('loop_to_start', by_id2['loop_end'])
